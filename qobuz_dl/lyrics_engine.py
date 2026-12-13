# ============================================================================
# lyrics_engine.py -- busca, normalizacao, fallback e gravacao de letras.
# Fluxo principal: LyricsEngine.fetch_and_inject() percorre as FONTES listadas
# em LyricsEngine.PROVIDERS e grava
# a primeira letra SINCRONIZADA encontrada. Letra plana (sem timestamps) e'
# sempre descartada: nenhuma fonte a devolve e as rotinas de persistencia
# (_save_lrc_file() e _inject_metadata()) se recusam a grava-la.
#
# COMO ADICIONAR UMA FONTE NOVA
#   1. Escreva um metodo `_provider_<nome>(self, query)` que devolva um
#      LyricsCandidate sincronizado (ou None se nao achou nada, se a fonte
#      so tem letra plana ou se ela nao serve).
#   2. Inclua o nome do metodo em LyricsEngine.PROVIDERS; a posicao na tupla
#      e a prioridade. Pronto: pausas instrumentais, gravacao, mensagens e
#      tratamento de erro sao feitos por fetch_and_inject().
# ============================================================================
import contextlib
import logging
import os
import re
import threading
from dataclasses import dataclass
from typing import Any, TypedDict

from mutagen.flac import FLAC
from mutagen.id3 import COMM, ID3, TXXX, USLT, ID3NoHeaderError
from tqdm import tqdm

from qobuz_dl import __version__, binilyrics, lyrics_comment, mxm_traducao
from qobuz_dl import ui as _ui_padrao
from qobuz_dl.http_download import make_sync_client
from qobuz_dl.idiomas import uslt_lang
from qobuz_dl.lyrics_providers_extra import ExtraLyricsProviders
from qobuz_dl.resilient_http import HttpBudgetExceeded, http_budget, request_sync
from qobuz_dl.provedores_letra import OpcoesLetra

logger = logging.getLogger(__name__)

# Identificação HTTP padrão da pilha de letras. Quem chama pode injetar a
# sua (user_agent=...) para se apresentar com o próprio nome e versão.
USER_AGENT_PADRAO = (
    f"qobuz-dl-ultra/{__version__} (https://github.com/kaduvercosa/qobuz-dl-ultra)"
)

# Orcamento de espera por fonte de letra durante o DOWNLOAD (ver `network_budget`
# em fetch_and_inject): ate' quanto uma fonte pode esperar cooldown/retries antes
# de ser pulada, e a maior pausa de cooldown (429) que vale a pena esperar.
LYRICS_NETWORK_BUDGET = 15.0
# `QOBUZ_DL_MXM_TRADUCAO=off` desliga a traducao do Musixmatch (a letra sincronizada
# dele continua valendo, so' sem a traducao).
ENV_MXM_TRADUCAO = "QOBUZ_DL_MXM_TRADUCAO"
# `QOBUZ_DL_MXM_ISRC=off` nao envia o ISRC ao Musixmatch (so nome, album e duracao).
ENV_MXM_ISRC = "QOBUZ_DL_MXM_ISRC"
LYRICS_MAX_COOLDOWN_WAIT = 5.0
# Uma pausa explícita do Qobuz só vira símbolo visível se o intervalo real
# entre o fim de um verso e o início do próximo tiver ao menos 3 s. O símbolo
# entra no instante em que o verso termina (o "end" dele) e fica na tela
# durante todo o silêncio; abaixo de 3 s o player só o piscaria. Para mudar a
# sensibilidade, ajuste só esta constante (em milissegundos).
MIN_PAUSE_DURATION_MS = 3000

# Marca de tempo LRC ([mm:ss.xx] / [mm:ss.mmm]). Sem ao menos uma, o texto e'
# letra plana e nunca pode ser salvo nem injetado.
_LRC_TIMESTAMP_RE = re.compile(r"\[\d{2,}:\d{2}(?:\.\d+)?\]")


def has_lrc_timestamps(text: Any) -> bool:
    """True se `text` tem pelo menos uma marca de tempo LRC."""
    return bool(text) and bool(_LRC_TIMESTAMP_RE.search(text))


# ---------------------------------------------------------------------------
# Prioridade das letras (1 = melhor). Vale no download e no comando `lyrics`.
# So letra SINCRONIZADA e' aceita, em qualquer posicao.
#   1. Qobuz bilingue (original + traducao sincronizadas)
#   2. Qobuz sincronizada
#   3. Provedores TTML sincronizados (ou Musixmatch bilingue, com tradução verificada)
#   4. Musixmatch sincronizada
#   5. LRCLIB e fontes sincronizadas de reserva
# ---------------------------------------------------------------------------
RANK_QOBUZ_BILINGUAL = 1
RANK_QOBUZ_SYNCED = 2
RANK_BINILYRICS = 3
RANK_MUSIXMATCH = 4
RANK_LRCLIB = 5
RANK_PLAIN = 99  # letra sem marcas de tempo: pior que qualquer sincronizada


def lyrics_source_rank(source: Any, bilingual: bool = False) -> Any:
    """Prioridade (1 a 5) de uma letra sincronizada, pelo nome da fonte.

    None quando a fonte e' desconhecida/nao registrada (arquivos antigos).
    """
    nome = str(source or "").strip().lower()
    if not nome:
        return None
    if "qobuz" in nome:
        return RANK_QOBUZ_BILINGUAL if bilingual else RANK_QOBUZ_SYNCED
    if "binilyrics" in nome:
        return RANK_BINILYRICS
    if any(provider in nome for provider in ("lrcred", "lrc.red", "betterlyrics")):
        return RANK_BINILYRICS
    if "unison" in nome:
        return RANK_BINILYRICS if bilingual else RANK_LRCLIB
    if any(provider in nome for provider in ("lyricsplus", "simpmusic")):
        return RANK_BINILYRICS
    if "musixmatch" in nome or "musicmatch" in nome:
        # Musixmatch COM traducao verificada vale como o BiniLyrics: assim o
        # `lyrics` nao troca uma letra bilingue dele por uma sem traducao.
        return RANK_BINILYRICS if bilingual else RANK_MUSIXMATCH
    if "lrclib" in nome:
        return RANK_LRCLIB
    if any(provider in nome for provider in ("kugou", "megalobiz")):
        return RANK_LRCLIB
    return None


# Separadores de artistas (so servem para achar o artista principal).
_ARTIST_SPLIT_RE = re.compile(
    r"\s*(?:,|;|&|\bfeat\.?|\bft\.?|\bfeaturing\b|\bwith\b)\s+",
    re.IGNORECASE,
)
# "(feat. X)", "[with Y]" no titulo.
_TITLE_FEAT_RE = re.compile(
    r"\s*[\(\[]\s*(?:feat\.?|ft\.?|featuring|with)\b[^\)\]]*[\)\]]",
    re.IGNORECASE,
)
# "- Remastered 2011", "- 2009 Remaster", "- Mono", "- Bonus Track"...
_TITLE_VERSION_RE = re.compile(
    r"\s+[-\u2013]\s+(?:\d{4}\s+)?(?:remaster(?:ed)?|mono|stereo|deluxe|bonus track"
    r"|single version|album version)\b.*$",
    re.IGNORECASE,
)
_TITLE_VERSION_PAREN_RE = re.compile(
    r"\s*[\(\[]\s*(?:\d{4}\s+)?(?:remaster(?:ed)?|mono|stereo|deluxe|bonus track"
    r"|single version|album version)\b[^\)\]]*[\)\]]",
    re.IGNORECASE,
)
_LRC_TS_CAPTURE_RE = re.compile(r"\[(\d{2,}):(\d{2})(?:\.(\d+))?\]")
# Folga entre o ultimo verso e a duracao da faixa (arredondamentos, silencio).
_LAST_LINE_SLACK_S = 5
MAX_QUERY_VARIANTS = (
    5  # as 4 de sempre + a variante "A & B" (so' p/ listas com virgula)
)


def artist_variants(artist: Any) -> list[str]:
    """Artista exato primeiro; depois o artista principal (sem feat./lista)."""
    artist = (artist or "").strip()
    out = [artist] if artist else []
    if artist:
        main = _ARTIST_SPLIT_RE.split(artist, maxsplit=1)[0].strip()
        if main and main.casefold() not in {a.casefold() for a in out}:
            out.append(main)
    return out


def title_variants(track: Any) -> list[str]:
    """Titulo exato primeiro; depois sem (feat. ...) e sem sufixo de remaster."""
    track = (track or "").strip()
    out = [track] if track else []
    if not track:
        return out
    no_feat = _TITLE_FEAT_RE.sub("", track).strip()
    no_version = _TITLE_VERSION_PAREN_RE.sub("", _TITLE_VERSION_RE.sub("", track))
    clean = _TITLE_VERSION_PAREN_RE.sub("", _TITLE_VERSION_RE.sub("", no_feat)).strip()
    for cand in (no_feat, no_version.strip(), clean):
        if cand and cand.casefold() not in {t.casefold() for t in out}:
            out.append(cand)
    return out


def query_variants(artist: Any, track: Any) -> Any:
    """Pares (artista, titulo) a tentar, do mais exato ao mais tolerante."""
    pairs = []
    for t in title_variants(track):
        for a in artist_variants(artist):
            if (a, t) not in pairs:
                pairs.append((a, t))
    # "A, B" -> "A & B": e' como o Musixmatch costuma cadastrar faixas com convidado
    # (ex.: "Kendrick Lamar & SZA"); com virgula ele nao acha. Entra logo depois da
    # tentativa exata e so' com o titulo exato; as demais variantes seguem como antes.
    e_comercial = _artist_with_ampersand(artist)
    if e_comercial and pairs:
        par = (e_comercial, pairs[0][1])
        if par not in pairs:
            pairs.insert(1, par)
    # Ordem: exato, "A & B", so artista limpo, so titulo limpo, ambos.
    return pairs[:MAX_QUERY_VARIANTS]


def _artist_with_ampersand(artist: Any) -> str:
    """ "A, B" -> "A & B" e "A, B, C" -> "A, B & C"; '' se nao for lista com virgula."""
    artist = (artist or "").strip()
    partes = [p.strip() for p in artist.split(",")]
    if len(partes) < 2 or not all(partes) or re.search(r"[;&]", artist):
        return ""
    return ", ".join(partes[:-1]) + " & " + partes[-1]


def lrc_fits_duration(text: Any, duration: Any) -> bool:
    """False se o ultimo verso comeca DEPOIS do fim da faixa (versao errada).

    Sem duracao conhecida ou sem timestamps, nao ha o que checar: True.
    """
    try:
        duration = float(duration)
    except (TypeError, ValueError):
        return True
    if duration <= 0:
        return True
    last = None
    for m in _LRC_TS_CAPTURE_RE.finditer(text or ""):
        frac = (m.group(3) or "0").ljust(3, "0")[:3]
        secs = int(m.group(1)) * 60 + int(m.group(2)) + int(frac) / 1000
        last = secs if last is None else max(last, secs)
    return last is None or last <= duration + _LAST_LINE_SLACK_S


try:
    import lyricsgenius
except ImportError:
    lyricsgenius = None


# Símbolo gravado nas pausas instrumentais e leitura dos tempos dele numa letra.
PAUSE_SYMBOL = "♪ ♪ ♪"
_PAUSE_LINE_RE = re.compile(
    r"\[(\d{1,}):(\d{2})\.(\d{1,3})\]\s*" + re.escape(PAUSE_SYMBOL)
)


def _fim_confiavel(start: Any, end: Any) -> Any:
    """Devolve o `end` de uma linha do Qobuz, ou None se não dá para confiar.

    Ausente ou não maior que o `start` (verso de duração zero ou negativa) não
    diz onde a voz parou, então não serve para medir uma pausa.
    """
    if end is not None and start is not None and end > start:
        return end
    return None


def pause_marks(lrc_text: Any) -> list[int]:
    """Tempos (ms, em ordem) das linhas `♪ ♪ ♪` de uma letra LRC.

    Serve para comparar as pausas de uma letra já gravada com as que a regra
    atual geraria (`lyrics --refazer-pausas`). Texto vazio devolve lista vazia.
    """
    marks: list[int] = []
    for m in _PAUSE_LINE_RE.finditer(str(lrc_text or "")):
        minutos, segundos, fracao = m.groups()
        marks.append(
            int(minutos) * 60000 + int(segundos) * 1000 + int(fracao.ljust(3, "0")[:3])
        )
    return sorted(marks)


@dataclass
class LyricsQuery:
    """O que uma fonte precisa saber para procurar a letra de uma faixa."""

    artist: str
    track: str
    album: str
    qobuz_lyrics_response: object = None
    qobuz_translation_response: object = None
    isrc: str | None = None
    duration: int | None = None  # segundos
    upc: str | None = None  # codigo de barras do album (BiniLyrics: ISRC ou UPC)
    video_id: str | None = None  # ID do YouTube, apenas para SimpMusic


@dataclass
class LyricsCandidate:
    """Letra encontrada por uma fonte, pronta para ser gravada."""

    text: str
    source: str
    synchronized: bool
    language: str = "unknown"
    bilingual: bool = False


class LyricsResult(TypedDict):
    """Status devolvido por ``LyricsEngine.fetch_and_save`` ao chamador."""

    success: bool
    source: str | None
    language: str | None
    synchronized: bool
    bilingual: bool
    embedded: bool
    saved_external: bool
    error: str | None


class LyricsEngine:
    """
    Responsavel por transformar letras da API em LRC/texto e grava-las
    em arquivos auxiliares e metadados FLAC/MP3.
    """

    # Fontes em ordem de prioridade. Cada nome e um metodo
    # `_provider_*(query) -> LyricsCandidate | None` desta classe.
    PROVIDERS = (
        "_provider_qobuz",
        "_provider_lrcred",
        "_provider_betterlyrics",
        "_provider_binilyrics",
        "_provider_musixmatch",
        "_provider_unison",
        "_provider_lyricsplus",
        "_provider_simpmusic",
        "_provider_lrclib",
        "_provider_kugou",
        "_provider_megalobiz",
    )
    # Prioridade de cada fonte (a mesma ordem de PROVIDERS). Fonte nova sem
    # entrada aqui conta como a pior e fica de fora quando `better_than` e' usado.
    PROVIDER_RANKS = {
        "_provider_qobuz": RANK_QOBUZ_SYNCED,
        "_provider_lrcred": RANK_BINILYRICS,
        "_provider_betterlyrics": RANK_BINILYRICS,
        "_provider_binilyrics": RANK_BINILYRICS,
        "_provider_lyricsplus": RANK_BINILYRICS,
        "_provider_simpmusic": RANK_BINILYRICS,
        "_provider_musixmatch": RANK_MUSIXMATCH,
        "_provider_lrclib": RANK_LRCLIB,
        # Pode vir bilíngue (TTML) ou apenas sincronizado (LRC); o ranking
        # definitivo é conferido na candidata, depois da consulta.
        "_provider_unison": RANK_BINILYRICS,
        "_provider_kugou": RANK_LRCLIB,
        "_provider_megalobiz": RANK_LRCLIB,
    }
    # Varias faixas buscam letra ao mesmo tempo (modo paralelo): sem este lock,
    # cada thread pediria o seu proprio token ao Musixmatch de uma so' vez. Fica
    # na classe (e nao em __init__) para valer tambem em instancias criadas sem
    # __init__; so' serializa a obtencao do token, que acontece uma vez.
    _mxm_lock = threading.Lock()
    # Dados da ULTIMA consulta de letra do Musixmatch FEITA POR ESTA THREAD (id da
    # faixa e status das traducoes). Por thread porque varias faixas buscam
    # letra ao mesmo tempo; `_fetch_musixmatch_lyrics` continua devolvendo so' o
    # texto da letra.
    _mxm_local = threading.local()

    # Fontes que podem devolver letra BILINGUE e as que, ao devolver letra sem
    # traducao, deixam a busca continuar nelas (so' quando o usuario pediu
    # traducao): a letra sem traducao fica de reserva ate' ver se uma fonte
    # seguinte tem a bilingue. Ver `_fetch_and_inject`.
    TRANSLATING_PROVIDERS = (
        "_provider_qobuz",
        "_provider_lrcred",
        "_provider_betterlyrics",
        "_provider_binilyrics",
        "_provider_musixmatch",
        "_provider_unison",
    )
    TRANSLATION_SEEKERS = (
        "_provider_qobuz",
        "_provider_lrcred",
        "_provider_betterlyrics",
        "_provider_binilyrics",
        "_provider_musixmatch",
        "_provider_unison",
    )

    # Nome mostrado ao usuario quando uma fonte e' pulada por limite de requisicoes.
    PROVIDER_LABELS = {
        "_provider_qobuz": "Qobuz",
        "_provider_lrcred": "LrcRed",
        "_provider_betterlyrics": "BetterLyrics",
        "_provider_binilyrics": "BiniLyrics",
        "_provider_lyricsplus": "LyricsPlus",
        "_provider_simpmusic": "SimpMusic",
        "_provider_musixmatch": "Musixmatch",
        "_provider_lrclib": "LRCLIB",
        "_provider_unison": "Unison",
        "_provider_kugou": "KuGou",
        "_provider_megalobiz": "Megalobiz",
    }

    def __init__(
        self,
        genius_token: Any = None,
        session: Any = None,
        settings: Any = None,
        user_agent: Any = None,
        terminal: Any = None,
    ) -> None:
        """Motor de letras com dependências injetáveis.

        `settings` é duck-typed: basta ter `lyrics_providers`,
        `lyrics_word_sync` e `lyrics_translation_lang` (ver
        `provedores_letra.OpcoesLetra`); sem ele, valem os padrões de
        `OpcoesLetra`. `user_agent` troca a identificação HTTP e
        `terminal` troca o módulo de UI (precisa de `tree_last`,
        `tree_mid`, `tail`, `join_meta`, `tagged_lines` e `print_lock`).
        """
        self.genius_token = genius_token
        self.genius = None
        self.settings = settings or OpcoesLetra()
        self.user_agent = user_agent or USER_AGENT_PADRAO
        self.terminal = terminal or _ui_padrao
        self._mxm_token: Any = None

        if self.genius_token and lyricsgenius:
            self.genius = lyricsgenius.Genius(
                self.genius_token, remove_section_headers=True
            )
            self.genius.verbose = False

        # Sessao HTTP sincrona separada (AsyncClient do downloader nao e' compativel)
        if session is None:
            self.session = make_sync_client(follow_redirects=True)
            self._owns_session = True
        else:
            self.session = session
            self._owns_session = False
        self._extra_providers = ExtraLyricsProviders(
            self.session,
            self.settings,
            LyricsCandidate,
            self._build_bilingual_lrc,
            user_agent=self.user_agent,
        )

    def close(self) -> None:
        """
        Fecha somente a sessao criada por esta classe; sessoes externas
        continuam vivas.
        """
        if self._owns_session:
            try:
                self.session.close()
            except Exception as e:
                logger.debug(f"Falha ao fechar sessao HTTP do LyricsEngine: {e}")

    @staticmethod
    def _ms_to_lrc_timestamp(ms: Any) -> str:
        """Converte milissegundos para o formato LRC [MM:SS.mmm]."""
        minutes = ms // 60000
        seconds = (ms % 60000) / 1000.0
        return f"[{minutes:02d}:{seconds:06.3f}]"

    def _qobuz_lines_to_lrc(self, lines: Any) -> Any:
        """Converte linhas sincronizadas do Qobuz para LRC canonico.

        Linhas vazias ({"line": ""}) sao marcadores de pausa enviados pela
        propria Qobuz. O simbolo "♪ ♪ ♪" so e' emitido quando a duracao real
        entre o fim da linha anterior e o inicio da seguinte e' de pelo menos
        MIN_PAUSE_DURATION_MS, e ENTRA NO FIM da linha anterior (o "end" dela):
        assim ele aparece assim que a voz para e cobre o silencio inteiro.

        O fim da linha anterior precisa ser conhecido ("end" presente e maior
        que o "start"). Sem ele nao da' para saber onde a pausa comeca: usar
        o "start" como fim contaria a propria duracao do verso cantado como
        se fosse silencio. Nesse caso nenhum simbolo e' emitido.
        """
        lrc_rows = []
        prev_end = None
        pausa_pendente = False

        for entry in lines:
            start = entry.get("start")
            text = (entry.get("line") or "").strip()
            end = entry.get("end")

            # Linha vazia = marcador de pausa da Qobuz
            if start is None and not text:
                if prev_end is not None:
                    pausa_pendente = True
                continue

            if start is None:
                continue

            if pausa_pendente:
                # A linha vazia do Qobuz é necessária, mas não suficiente:
                # pausas curtas demais não justificam um símbolo no player.
                if prev_end is not None:
                    intervalo_ms = start - prev_end
                    if intervalo_ms >= MIN_PAUSE_DURATION_MS:
                        marca = self._ms_to_lrc_timestamp(prev_end)
                        lrc_rows.append(f"{marca} ♪ ♪ ♪")

                pausa_pendente = False

            if text:
                lrc_rows.append(f"{self._ms_to_lrc_timestamp(start)}{text}")

            fim = _fim_confiavel(start, end)
            if fim is not None:
                prev_end = fim
            elif text:
                # Fim desconhecido ou invalido: sem como medir a pausa depois
                # desta linha, entao nenhuma pausa e' inferida a partir dela.
                prev_end = None

        return "\n".join(lrc_rows) if lrc_rows else None

    def _normalize_lrc(self, lrc_text: Any) -> str:
        """Normaliza uma letra LRC para o formato canonico do projeto."""
        if not lrc_text:
            return lrc_text

        timestamp_re = re.compile(r"\[(\d{2,}):(\d{2})\.(\d{1,3})\]")
        normalized = []

        for raw_line in lrc_text.splitlines():
            line = raw_line.rstrip()
            matches = list(timestamp_re.finditer(line))
            if not matches:
                normalized.append(line)
                continue

            # Mantem tags de tempo multiplas, mas normaliza todas para mm:ss.mmm.
            timestamps = []
            for match in matches:
                minutes = int(match.group(1))
                seconds = int(match.group(2))
                millis = int(match.group(3).ljust(3, "0")[:3])
                timestamps.append(
                    self._ms_to_lrc_timestamp(minutes * 60000 + seconds * 1000 + millis)
                )

            text = timestamp_re.sub("", line).lstrip()
            normalized.append("".join(timestamps) + text)

        return "\n".join(normalized)

    @staticmethod
    def _qobuz_lines_to_plain(lines: Any) -> Any:
        """Converte linhas sincronizadas para texto simples, uma linha por verso."""
        plain_rows = [(entry.get("line") or "").strip() for entry in lines]
        text = "\n".join(plain_rows).strip("\n")
        return text if text else None

    def extract_qobuz_lyrics(
        self, lyrics_response: Any, translation_response: Any = None
    ) -> Any:
        """
        Normaliza letra original e traducao do Qobuz em um formato interno.
        O resultado separa conteudo sincronizado, texto simples e idiomas.
        """
        if not lyrics_response or not isinstance(lyrics_response, dict):
            return None

        original = lyrics_response.get("original")
        if not original or not isinstance(original, dict):
            return None

        lines = original.get("lines") or []
        if not lines:
            return None

        synced = self._qobuz_lines_to_lrc(lines)
        plain = self._qobuz_lines_to_plain(lines)

        if not synced and not plain:
            return None

        result = {
            "synced": synced,
            "plain": plain,
            "source": "qobuz",
            "lang": original.get("lang", "en"),
            "translation_langs": lyrics_response.get("translation_langs", []),
            "translations": [],
        }

        if translation_response and isinstance(translation_response, dict):
            t_lines = translation_response.get("lines") or []
            if t_lines:
                t_synced = self._qobuz_lines_to_lrc(t_lines)
                t_plain = self._qobuz_lines_to_plain(t_lines)
                if t_synced or t_plain:
                    result["translations"].append(
                        {
                            "language": translation_response.get("lang", "translated"),
                            "plain": t_plain,
                            "synced": t_synced,
                        }
                    )

        return result

    def _build_bilingual_lrc(self, original_lrc: str, translated_lrc: str) -> str:
        """Combina letras originais e traduzidas com o mesmo timestamp."""
        if not original_lrc:
            return translated_lrc or ""
        if not translated_lrc:
            return original_lrc

        tags_re = re.compile(r"\[\d{2,}:\d{2}\.\d{2,3}\]")

        def parse_lrc(lrc_text: Any, is_translation: bool = False) -> Any:
            # Só entram linhas com timestamp e texto: metadados LRC ([ti:],
            # [ar:]...) e linhas vazias são descartados, já que o cabeçalho é
            # gerado separadamente. Várias tags na mesma linha viram várias
            # entradas, uma por timestamp.
            lines = []
            for line in lrc_text.splitlines():
                tags = tags_re.findall(line)
                text = tags_re.sub("", line).strip()
                if not tags or not text:
                    continue
                for tag in tags:
                    lines.append((tag, text, is_translation))
            return lines

        orig_lines = parse_lrc(original_lrc, is_translation=False)
        trans_lines = parse_lrc(translated_lrc, is_translation=True)

        def tag_to_ms(tag: Any) -> int:
            if not tag:
                return -1
            m = re.match(r"\[(\d{2,}):(\d{2})\.(\d{2,3})\]", tag)
            if not m:
                return -1
            return (
                int(m.group(1)) * 60000
                + int(m.group(2)) * 1000
                + int(m.group(3).ljust(3, "0")[:3])
            )

        combined = []
        for tag, text, is_trans in orig_lines + trans_lines:
            combined.append((tag_to_ms(tag), tag, text, is_trans))

        # Ordena por timestamp e mantém a linha original antes da tradução.
        combined.sort(key=lambda x: (x[0], x[3]))

        result = []
        pausas_emitidas = set()
        for timestamp_ms, tag, text, _is_trans in combined:
            if not tag or not text:
                continue

            # A Qobuz pode enviar a linha vazia de pausa tanto na letra original
            # quanto na tradução. Como ambas são convertidas para LRC antes da
            # combinação, isso gera dois marcadores no mesmo instante. A pausa
            # é um evento único: conserva apenas a primeira ocorrência por tempo.
            if text == "♪ ♪ ♪":
                if timestamp_ms in pausas_emitidas:
                    continue
                pausas_emitidas.add(timestamp_ms)

            result.append(f"{tag}{text}")

        return "\n".join(result)

    def _inject_instrumental_pauses(self, lrc_text: Any) -> str:
        """Pausas instrumentais agora vem das linhas vazias do proprio Qobuz.

        A antiga regra de intervalo > 10s foi desativada para não duplicar
        marcadores: as pausas explícitas vêm das linhas vazias do Qobuz e são
        convertidas por _qobuz_lines_to_lrc().
        """
        return lrc_text

    def _fetch_musixmatch_lyrics(
        self,
        artist: Any,
        title: Any,
        album: Any = None,
        duration: Any = None,
        isrc: Any = None,
    ) -> Any:
        """Busca letras sincronizadas no Musixmatch (sincrono).

        `album`, `duration` (s) e `isrc` sao dicas opcionais que ajudam a achar
        a gravacao exata; sem elas a busca e' so por artista + titulo.
        """
        headers = {
            "x-mxm-app-version": "10.1.1",
            "User-Agent": "Musixmatch/2025120901 CFNetwork/1404.0.5 Darwin/22.3.0",
        }
        self._mxm_local.meta = None  # so' vale para a consulta que acabar bem

        try:
            with self._mxm_lock:
                if not self._mxm_token:
                    resp_token = request_sync(
                        self.session,
                        "GET",
                        "https://apic-appmobile.musixmatch.com/ws/1.1/token.get?app_id=mac-ios-v2.0",
                        headers=headers,
                        timeout=8,
                    )

                    if resp_token.status_code == 200:
                        data_token = resp_token.json()
                        if (
                            data_token.get("message", {})
                            .get("header", {})
                            .get("status_code")
                            == 200
                        ):
                            corpo = data_token["message"]["body"]
                            self._mxm_token = corpo["user_token"]

            if self._mxm_token:
                params = {
                    "q_artist": artist,
                    "q_track": title,
                    "format": "json",
                    "namespace": "lyrics_richsynched",
                    "usertoken": self._mxm_token,
                    "app_id": "mac-ios-v2.0",
                }
                if album:
                    params["q_album"] = album
                if duration:
                    params["q_duration"] = int(round(float(duration)))
                if isrc:
                    params["track_isrc"] = isrc
                params.update(self._mxm_part_param())

                resp_lyric = request_sync(
                    self.session,
                    "GET",
                    "https://apic-appmobile.musixmatch.com/ws/1.1/macro.subtitles.get",
                    params=params,
                    headers=headers,
                    timeout=8,
                )

                if resp_lyric.status_code != 200:
                    logger.debug(
                        f"Musixmatch: HTTP {resp_lyric.status_code} para "
                        f"{artist!r} / {title!r}"
                    )
                if resp_lyric.status_code == 200:
                    data = resp_lyric.json()
                    cab = data.get("message", {}).get("header", {})
                    if cab.get("status_code") != 200:
                        logger.debug(
                            f"Musixmatch: status {cab.get('status_code')} "
                            f"({cab.get('hint') or 'sem dica'}) para "
                            f"{artist!r} / {title!r}"
                        )
                    if (
                        data.get("message", {}).get("header", {}).get("status_code")
                        == 200
                    ):
                        body = data["message"]["body"]
                        if (
                            "macro_calls" in body
                            and "track.subtitles.get" in body["macro_calls"]
                        ):
                            sub_msg = body["macro_calls"]["track.subtitles.get"][
                                "message"
                            ]

                            if (
                                sub_msg["header"]["status_code"] == 200
                                and "subtitle_list" in sub_msg["body"]
                            ):
                                subtitle_list = sub_msg["body"]["subtitle_list"]
                                if subtitle_list:
                                    self._mxm_local.meta = self._mxm_meta(data, body)
                                    return subtitle_list[0]["subtitle"]["subtitle_body"]
                            logger.debug(
                                f"Musixmatch: sem letra sincronizada para "
                                f"{artist!r} / {title!r} "
                                f"(status {sub_msg['header']['status_code']})"
                            )
                        else:
                            logger.debug(
                                f"Musixmatch: sem 'track.subtitles.get' para "
                                f"{artist!r} / {title!r}"
                            )
        except HttpBudgetExceeded:
            # Limite de requisições/prazo: quem chama (fetch_and_inject) pula
            # esta fonte em vez de repetir a mesma consulta com outras dicas.
            raise
        except Exception as e:
            logger.debug(f"Erro ao buscar no Musixmatch: {e}")
        return None

    def _mxm_wants_translation(self) -> bool:
        """True se o usuario pediu traducao e ela nao foi desligada por variavel."""
        if os.environ.get(ENV_MXM_TRADUCAO, "").strip().lower() in {"off", "0", "no"}:
            return False
        return bool(getattr(self.settings, "lyrics_translation_lang", ""))

    def _mxm_part_param(self) -> dict:
        """Pede junto da letra, sem requisicao extra, em que idiomas ha' traducao."""
        if not self._mxm_wants_translation():
            return {}
        return {"part": "track_lyrics_translation_status"}

    @staticmethod
    def _mxm_meta(data: Any, body: Any) -> dict:
        """Id da faixa e status das traducoes, lidos da resposta da letra."""
        track_id = None
        try:
            calls = body["macro_calls"]
            track = calls["matcher.track.get"]["message"]["body"]["track"]
            track_id = track.get("track_id")
        except (KeyError, TypeError, AttributeError):
            # Resposta sem `matcher.track.get`: sem id da faixa nao ha' como pedir
            # a traducao; a letra em si continua valendo.
            pass
        return {
            "track_id": track_id,
            "status": mxm_traducao.status_entries(data),
        }

    def _fetch_musixmatch_translation(self, track_id: Any, lang: str) -> Any:
        """Traducoes de uma faixa no Musixmatch (`crowd.track.translations.get`).

        Devolve o JSON da resposta ou None. Erros de rede sobem para quem chama.
        """
        headers = {
            "x-mxm-app-version": "10.1.1",
            "User-Agent": "Musixmatch/2025120901 CFNetwork/1404.0.5 Darwin/22.3.0",
        }
        if not self._mxm_token:
            return None
        response = request_sync(
            self.session,
            "GET",
            "https://apic-appmobile.musixmatch.com/ws/1.1/crowd.track.translations.get",
            params={
                "track_id": track_id,
                "selected_language": lang,
                "translation_fields_set": "minimal",
                "comment_format": "text",
                "format": "json",
                "app_id": "mac-ios-v2.0",
                "usertoken": self._mxm_token,
            },
            headers=headers,
            timeout=8,
        )
        if response.status_code != 200:
            return None
        data = response.json()
        header = (data.get("message") or {}).get("header") or {}
        return data if header.get("status_code") == 200 else None

    def _mxm_pode_traduzir(self, alvo: str, meta: Any) -> bool:
        """Ha' idioma pedido, id da faixa e a traducao nao foi desligada."""
        if not (alvo and meta and meta.get("track_id")):
            return False
        return self._mxm_wants_translation()

    def _mxm_veredito(self, text: str, meta: dict, base: str) -> Any:
        """Veredito da traducao (ou None se nao ha' o que verificar ou deu erro)."""
        try:
            if mxm_traducao.status_allows(meta.get("status"), base) is False:
                return (
                    None  # o proprio Musixmatch diz que nao ha' (ou esta' incompleta)
                )
            data = self._fetch_musixmatch_translation(meta["track_id"], base)
            pares = mxm_traducao.parse_translation_list(data)
            return mxm_traducao.verify(text, pares, base)
        except Exception as e:
            # Inclui HttpBudgetExceeded (limite de requisicoes): a letra sincronizada
            # ja' achada vale mais que a traducao, entao segue sem ela.
            logger.debug(f"traducao do Musixmatch falhou: {e}", exc_info=True)
            return None

    def _musixmatch_with_translation(self, candidate: Any, query: Any) -> Any:
        """Junta a traducao do Musixmatch a letra SE ela passar em todas as checagens.

        Em qualquer duvida (sem traducao, incompleta, idioma errado, outra versao
        da letra, erro de rede) devolve `candidate` como veio: a letra sincronizada
        original nunca se perde por causa da traducao. Veja mxm_traducao.py.
        """
        alvo = str(getattr(self.settings, "lyrics_translation_lang", "") or "")
        meta: dict = getattr(self._mxm_local, "meta", None) or {}
        if not self._mxm_pode_traduzir(alvo, meta):
            return candidate
        base = mxm_traducao.lang_base(alvo)
        veredito = self._mxm_veredito(candidate.text, meta, base)
        if veredito is None or not veredito.ok:
            if veredito is not None:
                logger.debug(f"traducao do Musixmatch recusada: {veredito.motivo}")
            return candidate
        origem = veredito.idioma_original or "unknown"
        return LyricsCandidate(
            self._build_bilingual_lrc(candidate.text, veredito.lrc or ""),
            candidate.source,
            True,
            language=f"{origem}+{base}",
            bilingual=True,
        )

    # ------------------------------------------------------------------
    # Fontes de letra: cada `_provider_*` recebe um LyricsQuery e devolve um
    # LyricsCandidate (ou None). Excecoes de rede podem subir: quem chama
    # (fetch_and_inject) registra o erro e segue para a proxima fonte.
    # ------------------------------------------------------------------
    def _provider_qobuz(self, query: Any) -> Any:
        """Letra SINCRONIZADA enviada pela API do Qobuz (com traducao, se houver).

        Texto plano do Qobuz e' ignorado: sem timestamps, esta fonte nao serve.
        """
        lyrics = self.extract_qobuz_lyrics(
            query.qobuz_lyrics_response, query.qobuz_translation_response
        )
        if not lyrics:
            return None

        original_sync = lyrics.get("synced")
        if not original_sync:
            return None

        # So traducoes sincronizadas servem; prefere pt, senao a primeira. E so
        # se o usuario pediu traducao nas configuracoes (`lyrics_translation_lang`
        # vazio = nao quer): mesmo que o chamador entregue uma traducao, ela
        # nao entra na letra.
        quer_traducao = bool(getattr(self.settings, "lyrics_translation_lang", ""))
        translations = (
            [t for t in lyrics.get("translations", []) if t.get("synced")]
            if quer_traducao
            else []
        )
        orig_lang = str(lyrics.get("lang") or "unknown").lower()
        best = next(
            (t for t in translations if "pt" in str(t.get("language", "")).lower()),
            None,
        ) or (translations[0] if translations else None)

        if best:
            trans_lang = str(best.get("language") or "unknown").lower()
            lang_tag = f"{orig_lang}+{trans_lang}"
            final_sync = self._build_bilingual_lrc(original_sync, best["synced"])
        else:
            lang_tag = orig_lang
            final_sync = original_sync

        return LyricsCandidate(
            final_sync,
            "Qobuz",
            True,
            language=lang_tag,
            bilingual=bool(best),
        )

    def _provider_binilyrics(self, query: Any) -> Any:
        """BiniLyrics: TTML estilo Apple Music (sync por palavra/linha).

        Precisa da duracao da faixa (a API exige segundos) e usa o ISRC ou o
        UPC, quando existem, para achar a gravacao exata. Veja qobuz_dl/binilyrics.py.
        """
        try:
            duration = int(round(float(query.duration)))
        except (TypeError, ValueError):
            return None
        if duration <= 0:
            return None

        headers = {"User-Agent": self.user_agent}
        params = {
            "track": query.track,
            "artist": query.artist,
            "duration": duration,
            "album": query.album or "",
        }
        response = request_sync(
            self.session,
            "GET",
            binilyrics.API_URL,
            params=params,
            headers=headers,
            timeout=10,
        )
        if response.status_code != 200:
            return None

        chosen = binilyrics.select_candidate(
            (response.json() or {}).get("results"),
            isrc=query.isrc,
            upc=query.upc,
            title=query.track,
            artist=query.artist,
            album=query.album,
            duration=duration,
        )
        if not chosen:
            return None

        ttml = request_sync(
            self.session, "GET", chosen["lyricsUrl"], headers=headers, timeout=15
        )
        if ttml.status_code != 200:
            return None
        doc = binilyrics.parse_ttml(ttml.text)

        # Letra plana (TTML sem tempos) nao serve.
        if doc.timing == "plain":
            return None

        target = getattr(self.settings, "lyrics_translation_lang", "pt")
        trans_lang = binilyrics.pick_translation_lang(doc, target or "")
        if trans_lang and binilyrics.translation_is_automatic(doc, trans_lang):
            logger.debug("BiniLyrics: tradução %s marcada como automática", trans_lang)
        language = str(doc.language or "unknown").lower()
        bilingual = False

        # Por palavra so se o projeto pedir (settings.lyrics_word_sync):
        # a maioria dos players nao entende o LRC estendido.
        use_words = doc.timing == "word" and getattr(
            self.settings, "lyrics_word_sync", False
        )
        text = binilyrics.to_word_lrc(doc) if use_words else binilyrics.to_line_lrc(doc)
        if trans_lang:
            trans = binilyrics.translation_lrc(doc, trans_lang)
            if trans:
                text = self._build_bilingual_lrc(text, trans)
                bilingual = True

        if not has_lrc_timestamps(text):
            return None
        if bilingual:
            language = f"{language}+{trans_lang.lower()}"
        return LyricsCandidate(
            text,
            binilyrics.SOURCE_LABEL,
            True,
            language=language,
            bilingual=bilingual,
        )

    # Provedores BitChord cuja resposta não depende do token Musixmatch.
    # O adaptador comum só devolve letras com timestamps válidos.
    def _provider_lrcred(self, query: Any) -> Any:
        return self._extra_providers.lrc_red(query)

    def _provider_betterlyrics(self, query: Any) -> Any:
        return self._extra_providers.betterlyrics(query)

    def _provider_lyricsplus(self, query: Any) -> Any:
        return self._extra_providers.lyricsplus(query)

    def _provider_simpmusic(self, query: Any) -> Any:
        return self._extra_providers.simpmusic(query)

    def _provider_unison(self, query: Any) -> Any:
        return self._extra_providers.unison(query)

    def _provider_kugou(self, query: Any) -> Any:
        return self._extra_providers.kugou(query)

    def _provider_megalobiz(self, query: Any) -> Any:
        return self._extra_providers.megalobiz(query)

    def _provider_musixmatch(self, query: Any) -> Any:
        """Musixmatch: so letra sincronizada (texto puro e' descartado).

        Ordem das tentativas: (1) so na primeira variante de nome, com o ISRC
        (identifica a gravacao exata, e e' dela que vem a traducao) + album +
        duracao; (2) album + duracao; (3) so artista + titulo. Cada variante
        limpa (sem feat. etc.) repete (2) e (3). Se o ISRC nao achar nada, tudo
        segue como antes: ele so' acrescenta uma tentativa, nunca tira uma.
        """
        hints = {"album": query.album, "duration": query.duration}
        has_hints = any(hints.values())
        isrc = self._mxm_isrc(query)
        for i, (artist, track) in enumerate(query_variants(query.artist, query.track)):
            attempts = [hints, {}] if has_hints else [{}]
            if isrc and i == 0:
                attempts.insert(0, {**hints, "isrc": isrc})
            for extra in attempts:
                text = self._fetch_musixmatch_lyrics(artist, track, **extra)
                if has_lrc_timestamps(text) and lrc_fits_duration(text, query.duration):
                    return self._musixmatch_with_translation(
                        LyricsCandidate(text, "Musixmatch", True), query
                    )
        return None

    @staticmethod
    def _mxm_isrc(query: Any) -> str:
        """ISRC valido (12 caracteres) para a busca, ou '' (sem ISRC ou desligado).

        `QOBUZ_DL_MXM_ISRC=off` volta a identificar so por nome/album/duracao.
        """
        if os.environ.get(ENV_MXM_ISRC, "").strip().lower() in {"off", "0", "no"}:
            return ""
        isrc = re.sub(r"[\s-]", "", str(getattr(query, "isrc", "") or "")).upper()
        return isrc if re.fullmatch(r"[A-Z]{2}[A-Z0-9]{3}\d{7}", isrc) else ""

    def _provider_lrclib(self, query: Any) -> Any:
        """LRCLIB: so `syncedLyrics`.

        Para cada variante (artista, titulo) tenta com album + duracao e repete
        sem o album. A duracao da faixa entra na busca e o resultado e'
        rejeitado se a duracao dele destoar (outra versao).
        """
        url = "https://lrclib.net/api/get"
        headers = {"User-Agent": self.user_agent}
        try:
            duration = int(round(float(query.duration)))
        except (TypeError, ValueError):
            duration = None
        if duration is not None and duration <= 0:
            duration = None

        for artist, track in query_variants(query.artist, query.track):
            params = {"artist_name": artist, "track_name": track}
            if query.album:
                params["album_name"] = query.album
            if duration:
                params["duration"] = duration
            response = request_sync(
                self.session, "GET", url, params=params, headers=headers, timeout=12
            )

            # Erros transitórios já passaram pelos retries de request_sync().
            # Repetir a mesma faixa sem álbum ou com outras variantes não ajuda
            # quando o próprio LRCLIB está indisponível (ex.: 502/503).
            status = response.status_code
            if status in {408, 425, 429} or status >= 500:
                logger.debug(
                    "LRCLIB indisponível para %s - %s (HTTP %s); "
                    "interrompendo as variantes desta faixa",
                    artist,
                    track,
                    status,
                )
                return None

            # 404/resultado não encontrado pode se beneficiar da busca sem álbum.
            if status != 200 and "album_name" in params:
                params = {k: v for k, v in params.items() if k != "album_name"}
                response = request_sync(
                    self.session, "GET", url, params=params, headers=headers, timeout=12
                )
                status = response.status_code
                if status in {408, 425, 429} or status >= 500:
                    logger.debug(
                        "LRCLIB indisponível para %s - %s (HTTP %s); "
                        "interrompendo as variantes desta faixa",
                        artist,
                        track,
                        status,
                    )
                    return None
            if status != 200:
                continue

            data = response.json() or {}
            synced = data.get("syncedLyrics")
            if not isinstance(synced, str) or not has_lrc_timestamps(synced):
                continue
            found = data.get("duration")
            if duration and found:
                try:
                    if abs(float(found) - duration) > binilyrics.DURATION_TOLERANCE_S:
                        continue
                except (TypeError, ValueError):
                    # Duração inválida no resultado: aceita a letra sem comparar.
                    pass
            if not lrc_fits_duration(synced, duration):
                continue
            return LyricsCandidate(synced, "LRCLIB", True)
        return None

    def _provider_genius(self, query: Any) -> None:
        """Genius so tem texto puro: desativado (nunca devolve letra)."""
        return None

    # ------------------------------------------------------------------
    # Gravacao e mensagens (compartilhadas por todas as fontes)
    # ------------------------------------------------------------------
    @staticmethod
    def _delivery_message(
        candidate: Any,
        embed_lyrics: Any,
        save_lrc: Any,
        ok: Any,
        ident: str = "",
        terminal: Any = None,
    ) -> Any:
        """(tipo, mensagem) do resultado da gravação, no estilo da árvore.

        ``ident`` é o "[NN] título" da faixa: em modo paralelo a linha pode
        aparecer longe da que anunciou a busca, então ela se identifica.
        """
        terminal = terminal or _ui_padrao
        nome = f" {ident}" if ident else ""
        ramo = f" {terminal.tree_last()} "
        if not ok:
            return "error", terminal.tail(
                f"{ramo}Falha ao gravar letras:{nome}",
                terminal.join_meta("sincronizadas", f"via {candidate.source}"),
            )
        # O padrão (metadata + .lrc) não precisa ser repetido em toda linha:
        # só avisa quando a gravação foi parcial.
        if embed_lyrics and save_lrc:
            destino = ""
        elif save_lrc:
            destino = "só em .lrc"
        else:
            destino = "só no metadata"
        return ("ok" if embed_lyrics and save_lrc else "lyrics"), terminal.tail(
            f"{ramo}Letras:{nome}",
            terminal.join_meta(
                "BILINGUAL" if candidate.bilingual else "",
                "sincronizadas",
                destino,
                f"via {candidate.source}",
            ),
        )

    def _deliver(
        self,
        file_path: Any,
        candidate: Any,
        result: Any,
        embed_lyrics: Any,
        save_lrc: Any,
        dry_run: bool = False,
    ) -> Any:
        """Grava a letra (metadata e/ou arquivo) e preenche `result`.

        `dry_run=True` só preenche `result`, como se tivesse gravado: nada vai ao
        disco (usado pelo `lyrics --dry-run`).
        """
        result["synchronized"] = candidate.synchronized
        result["bilingual"] = candidate.bilingual
        result["language"] = candidate.language

        if dry_run:
            result["embedded"] = bool(embed_lyrics)
            result["saved_external"] = bool(save_lrc)
            result["success"] = True
            result["source"] = candidate.source
            return True

        if embed_lyrics:
            result["embedded"] = self._inject_metadata(
                file_path,
                candidate.text,
                source=candidate.source,
                language=candidate.language,
                bilingual=candidate.bilingual,
            )
        if save_lrc:
            result["saved_external"] = self._save_lrc_file(
                file_path,
                candidate.text,
                source=candidate.source,
                language=candidate.language,
            )

        if result["embedded"] or result["saved_external"]:
            result["success"] = True
            result["source"] = candidate.source
        return result["success"]

    def fetch_and_inject(
        self,
        file_path: Any,
        artist: Any,
        track: Any,
        album: Any,
        save_lrc: bool = True,
        embed_lyrics: bool = True,
        qobuz_lyrics_response: Any = None,
        qobuz_translation_response: Any = None,
        track_number: Any = None,
        isrc: Any = None,
        duration: Any = None,
        quiet: bool = False,
        better_than: Any = None,
        buffer_output: bool = False,
        network_budget: Any = None,
        dry_run: bool = False,
        upc: Any = None,
        video_id: Any = None,
    ) -> Any:
        """
        Percorre as fontes de LyricsEngine.PROVIDERS e grava a primeira letra
        SINCRONIZADA encontrada,
        respeitando as opcoes de saida. Letra plana e' sempre descartada. A traducao em portugues e priorizada quando estiver
        disponivel. Se uma fonte falhar (rede, API), segue para a proxima.
        Retorna dict com status da operacao para o chamador conferir.

        `track_number`, quando informado, prefixa toda linha impressa aqui
        com "[NN]" -- em modo paralelo, varias faixas buscam letra ao mesmo
        tempo, e sem essa marca nao da pra saber, so pelo texto, a qual
        faixa uma linha de resultado ("injetado!"/"sem traducao") pertence
        quando ela aparece longe da linha "Procurando letras para: "
        que a precedeu (misturada com outras linhas de progresso de
        download no meio). Mesma numeracao usada em "Em Progresso: [NN] ...".

        `isrc`, `upc`, `duration` (segundos) e `video_id` são opcionais;
        SimpMusic só é consultado quando há um ID de vídeo do YouTube válido.

        `quiet=True` omite as linhas de progresso/sucesso/aviso (quem chama,
        como o comando `lyrics`, monta a propria saida a partir do retorno).
        Linhas de ERRO continuam sendo impressas.

        `better_than` (prioridade, 1 a 5): so consulta fontes MELHORES que ela.
        Usado pelo comando `lyrics` para trocar uma letra de fonte inferior sem
        nunca gravar uma pior; sem resultado, o arquivo nao e' tocado.

        `buffer_output=True` (modo paralelo): guarda as linhas desta faixa e as
        escreve juntas, de uma vez, no fim -- sem ficar segurando o
        `print_lock` durante a rede, o que travava as outras faixas e o loop.

        `network_budget` (segundos, por fonte): limita quanto cada fonte pode
        ESPERAR (cooldown de 429, novas tentativas). Passando do combinado, a
        fonte e' pulada e a proxima e' tentada, em vez de dormir ate 60 s.
        `None` (padrao) mantem o comportamento de esperar o cooldown inteiro.
        """
        saida = []

        def _escrever(linhas: Any) -> None:
            if buffer_output:
                saida.extend(linhas)
                return
            for linha in linhas:
                tqdm.write(linha)

        try:
            return self._fetch_and_inject(
                _escrever,
                network_budget,
                file_path,
                artist,
                track,
                album,
                save_lrc=save_lrc,
                embed_lyrics=embed_lyrics,
                qobuz_lyrics_response=qobuz_lyrics_response,
                qobuz_translation_response=qobuz_translation_response,
                track_number=track_number,
                isrc=isrc,
                duration=duration,
                quiet=quiet,
                better_than=better_than,
                dry_run=dry_run,
                upc=upc,
                video_id=video_id,
            )
        finally:
            if saida:
                # Um bloco so' por faixa: o lock e' tomado por um instante, so'
                # para as linhas nao se misturarem com as de outras faixas.
                with self.terminal.print_lock:
                    for linha in saida:
                        tqdm.write(linha)

    def _consultar_fonte(
        self, provider_name: str, query: Any, network_budget: Any
    ) -> Any:
        """Consulta uma fonte e devolve a candidata (ou None).

        Cada fonte tem o proprio orcamento de espera: uma fonte limitada nao
        consome o tempo das seguintes. Barreira final: so letra sincronizada
        passa, qualquer que seja a fonte (inclusive as adicionadas no futuro).
        """
        orcamento: Any = contextlib.nullcontext()
        if network_budget:
            orcamento = http_budget(
                network_budget,
                max_cooldown_wait=min(LYRICS_MAX_COOLDOWN_WAIT, network_budget),
            )
        with orcamento:
            candidate = getattr(self, provider_name)(query)
        if candidate is None:
            return None
        if not (candidate.synchronized and has_lrc_timestamps(candidate.text)):
            return None
        candidate.text = self._inject_instrumental_pauses(candidate.text)
        return candidate

    def _acao_da_candidata(
        self, candidate: Any, provider_name: str, quer_traducao: bool, tem_reserva: bool
    ) -> str:
        """`entregar`, `reserva` (guarda e segue procurando) ou `seguir` (ignora).

        Letra sem traducao vinda de uma fonte de TRANSLATION_SEEKERS (BiniLyrics),
        com traducao pedida, fica de reserva para o Musixmatch tentar a bilingue.
        Com reserva, so' uma letra bilingue a substitui.
        """
        if not candidate or not candidate.text:
            return "seguir"
        if candidate.bilingual:
            return "entregar"
        if tem_reserva:
            return "seguir"
        if quer_traducao and provider_name in self.TRANSLATION_SEEKERS:
            return "reserva"
        return "entregar"

    def _entregar_letra(
        self,
        candidate: Any,
        result: Any,
        _tw: Any,
        _ident: str,
        track: Any,
        limitadas: list,
        destino: tuple,
    ) -> Any:
        """Grava `candidate`, avisa o usuario e devolve `result`.

        `destino` = (file_path, embed_lyrics, save_lrc, dry_run).
        """
        file_path, embed_lyrics, save_lrc, dry_run = destino
        if limitadas:
            _tw(
                "warn",
                self.terminal.tail(
                    f" {self.terminal.tree_mid()} Letras: {_ident}",
                    self.terminal.join_meta(
                        f"limite de requisições em {', '.join(limitadas)}",
                        "usando outra fonte",
                    ),
                ),
            )
        try:
            ok = self._deliver(
                file_path, candidate, result, embed_lyrics, save_lrc, dry_run
            )
            _tw(
                *self._delivery_message(
                    candidate, embed_lyrics, save_lrc, ok, _ident, self.terminal
                )
            )
        except Exception as e:
            _tw(
                "error",
                self.terminal.tail(
                    f" {self.terminal.tree_last()} Erro na pesquisa de letras: {_ident}",
                    str(e),
                ),
            )
            logger.debug(f"gravacao falhou para {track}: {e}", exc_info=True)
            result["error"] = str(e)
        return result

    def _provedores_ativos(self) -> tuple[str, ...]:
        """Fontes da cascata que a busca pode usar (`PROVIDERS` filtrada).

        Sem restrição (`settings.lyrics_providers` vazio) devolve todas. Com
        `--provedor musixmatch`, só essa; a ordem da cascata é sempre a de
        `PROVIDERS`, não a ordem em que o usuário escreveu os nomes.
        """
        escolhidos = getattr(self.settings, "lyrics_providers", None)
        if not isinstance(escolhidos, (tuple, list, set, frozenset)) or not escolhidos:
            return tuple(self.PROVIDERS)
        nomes = {f"_provider_{n}" for n in escolhidos}
        return tuple(p for p in self.PROVIDERS if p in nomes)

    def _rotulo_restricao(self) -> str:
        """ "Musixmatch" / "Musixmatch e LRCLIB" quando a busca foi restrita; senão ''."""
        ativos = self._provedores_ativos()
        if tuple(ativos) == tuple(self.PROVIDERS):
            return ""
        rotulos = [self.PROVIDER_LABELS.get(p, p) for p in ativos]
        if len(rotulos) == 1:
            return rotulos[0]
        return ", ".join(rotulos[:-1]) + " e " + rotulos[-1]

    def _avisar_sem_letra(
        self, result: Any, _tw: Any, _ident: str, last_error: Any, limitadas: list
    ) -> None:
        """Nenhuma fonte entregou: diz por que (erro, limite de requisicoes ou nada)."""
        if last_error is not None:
            _tw(
                "error",
                self.terminal.tail(
                    f" {self.terminal.tree_last()} Erro na pesquisa de letras: {_ident}",
                    str(last_error),
                ),
            )
            result["error"] = str(last_error)
        elif limitadas:
            # Nao achou E houve fonte pulada: pode existir letra la. Avisa para
            # rodar de novo depois (o comando `lyrics` refaz so' as faltantes).
            _tw(
                "warn",
                self.terminal.tail(
                    f" {self.terminal.tree_last()} Nenhuma letra encontrada: {_ident}",
                    f"limite de requisições em {', '.join(limitadas)}",
                ),
            )
        else:
            restrita = self._rotulo_restricao()
            _tw(
                "warn",
                self.terminal.tail(
                    f" {self.terminal.tree_last()} Nenhuma letra encontrada: {_ident}",
                    f"buscado só em {restrita} (--provedor)",
                )
                if restrita
                else f" {self.terminal.tree_last()} Nenhuma letra encontrada: {_ident}",
            )

    def _fetch_and_inject(
        self,
        _escrever: Any,
        network_budget: Any,
        file_path: Any,
        artist: Any,
        track: Any,
        album: Any,
        save_lrc: bool = True,
        embed_lyrics: bool = True,
        qobuz_lyrics_response: Any = None,
        qobuz_translation_response: Any = None,
        track_number: Any = None,
        isrc: Any = None,
        duration: Any = None,
        quiet: bool = False,
        better_than: Any = None,
        dry_run: bool = False,
        upc: Any = None,
        video_id: Any = None,
    ) -> Any:
        """Corpo de `fetch_and_inject`; `_escrever(linhas)` e' o destino das linhas."""
        # "[NN] título": identifica a faixa em cada linha (modo paralelo).
        _ident = f"[{track_number}] {track}" if track_number else f"{track}"

        def _tw(kind: Any, msg: Any) -> None:
            """Escreve a mensagem no estilo unificado (tag + árvore + cinza).

            Formata com `self.terminal.tagged_lines` (sem escrever) e entrega ao destino:
            direto no `tqdm.write` ou guardada até o fim (`buffer_output`).
            Nunca toma o `print_lock` aqui (não reentrante), então também não
            pode chamar `self.terminal.ok()`/`self.terminal.step()`.
            """
            if quiet and kind != "error":
                return
            _escrever(self.terminal.tagged_lines(kind, msg))

        result: LyricsResult = {
            "success": False,
            "source": None,
            "language": None,
            "synchronized": False,
            "bilingual": False,
            "embedded": False,
            "saved_external": False,
            "error": None,
        }

        if not save_lrc and not embed_lyrics:
            return result

        query = LyricsQuery(
            artist=artist,
            track=track,
            album=album,
            qobuz_lyrics_response=qobuz_lyrics_response,
            qobuz_translation_response=qobuz_translation_response,
            isrc=isrc,
            duration=duration,
            upc=upc,
            video_id=video_id,
        )

        _tw("search", f"Procurando letras: {_ident}")
        last_error = None
        # Fontes puladas por limite de requisicoes/prazo (nomes para o aviso).
        limitadas: list[str] = []
        # Letra sincronizada SEM traducao achada por uma fonte em TRANSLATION_SEEKERS
        # (BiniLyrics): fica de reserva enquanto as fontes que traduzem
        # (TRANSLATING_PROVIDERS, o Musixmatch) tentam achar a versao bilingue.
        # So' vale se o usuario pediu traducao.
        quer_traducao = bool(getattr(self.settings, "lyrics_translation_lang", ""))
        reserva: Any = None

        def _entregar(candidate: Any) -> Any:
            return self._entregar_letra(
                candidate, result, _tw, _ident, track, limitadas,
                (file_path, embed_lyrics, save_lrc, dry_run),
            )  # fmt: skip

        for provider_name in self._provedores_ativos():
            if (
                better_than is not None
                and self.PROVIDER_RANKS.get(provider_name, RANK_PLAIN) >= better_than
            ):
                continue
            if reserva is not None and provider_name not in self.TRANSLATING_PROVIDERS:
                continue  # com letra de reserva, so' interessa quem pode traduzir
            try:
                candidate = self._consultar_fonte(provider_name, query, network_budget)
            except HttpBudgetExceeded as e:
                # Fonte em cooldown (429) ou sem prazo: pula para a proxima em
                # vez de esperar. Nao conta como erro da faixa.
                rotulo = self.PROVIDER_LABELS.get(provider_name, provider_name)
                if rotulo not in limitadas:
                    limitadas.append(rotulo)
                logger.debug(f"fonte {provider_name} pulada para {track}: {e}")
                continue
            except Exception as e:
                # Uma fonte com problema nao pode impedir as seguintes.
                last_error = e
                logger.debug(
                    f"fonte {provider_name} falhou para {track}: {e}", exc_info=True
                )
                continue

            if better_than is not None and candidate is not None:
                candidate_rank = lyrics_source_rank(
                    candidate.source, bilingual=candidate.bilingual
                )
                if candidate_rank is None:
                    candidate_rank = self.PROVIDER_RANKS.get(provider_name, RANK_PLAIN)
                if candidate_rank >= better_than:
                    continue

            acao = self._acao_da_candidata(
                candidate, provider_name, quer_traducao, reserva is not None
            )
            if acao == "reserva":
                reserva = candidate
            if acao != "entregar":
                continue
            # Achou: grava e encerra (nao tenta as fontes seguintes).
            return _entregar(candidate)

        if reserva is not None:
            return _entregar(reserva)

        self._avisar_sem_letra(result, _tw, _ident, last_error, limitadas)
        return result

    def _save_lrc_file(
        self,
        audio_file_path: Any,
        synced_lyrics: Any,
        source: Any = None,
        language: Any = None,
    ) -> bool:
        """
        Salva a letra sincronizada em .lrc com fonte e idioma no cabecalho.
        Retorna True/False para indicar sucesso. Letra plana (sem timestamps)
        nunca e' salva: devolve False sem tocar no disco.
        """
        if not has_lrc_timestamps(synced_lyrics):
            logger.debug("Letra plana recusada: .lrc nao gravado")
            return False
        try:
            base_name = os.path.splitext(audio_file_path)[0]
            lrc_path = f"{base_name}.lrc"

            header_lines = []
            if source:
                header_lines.append(f"[by:{source}]")
            if language:
                header_lines.append(f"[la:{language}]")

            synced_lyrics = self._normalize_lrc(synced_lyrics)

            content = (
                ("\n".join(header_lines) + "\n" + synced_lyrics)
                if header_lines
                else synced_lyrics
            )

            with open(lrc_path, "w", encoding="utf-8") as f:
                f.write(content)
            return True
        except Exception as e:
            logger.debug(f"Falha ao salvar .lrc: {e}")
            return False

    def _inject_metadata(
        self,
        file_path: Any,
        lyrics: Any,
        source: Any = None,
        language: Any = None,
        bilingual: bool = False,
    ) -> bool:
        """
        FLAC usa campos Vorbis; MP3 usa USLT e TXXX para idioma/bilinguismo.
        Falhas de tagging sao REPORTADAS (tqdm.write + logger.debug com o
        traceback resumido), nao mais engolidas em silencio.
        Retorna True/False para permitir que o chamador confira o resultado real.
        """
        if not has_lrc_timestamps(lyrics):
            logger.debug("Letra plana recusada: metadata nao alterado")
            return False

        ext = os.path.splitext(file_path)[1].lower()
        try:
            if ext == ".flac":
                audio = FLAC(file_path)
                audio["LYRICS"] = lyrics
                if source:
                    audio["LYRICS_SOURCE"] = source
                if language:
                    audio["LYRICS_LANG"] = language
                audio["LYRICS_BILINGUAL"] = "1" if bilingual else "0"
                if source:
                    # Origem tambem no COMMENT (junto do Trk ID e da capa).
                    audio["COMMENT"] = lyrics_comment.merge_flac(
                        audio.get("COMMENT"),
                        lyrics_comment.build_line(
                            source, bilingual=bilingual, language=language
                        ),
                    )
                audio.save()
            elif ext == ".mp3":
                try:
                    audio_id3 = ID3(file_path)
                except ID3NoHeaderError:
                    audio_id3 = ID3()
                desc = source if source else ""
                # O frame USLT e' identificado por (descricao, idioma): sem apagar
                # os antigos, uma letra de outra fonte (descricao diferente) ficava
                # ao lado da nova e podia ser lida no lugar dela.
                audio_id3.delall("USLT")
                # Idioma do frame = idioma da letra (ISO 639-2); bilíngue/desconhecido = xxx.
                lang = uslt_lang(language, bilingual)
                audio_id3.add(USLT(encoding=3, lang=lang, desc=desc, text=lyrics))
                if language:
                    audio_id3.delall("TXXX:LYRICS_LANG")
                    audio_id3.add(TXXX(encoding=3, desc="LYRICS_LANG", text=language))
                audio_id3.delall("TXXX:LYRICS_BILINGUAL")
                audio_id3.add(
                    TXXX(
                        encoding=3,
                        desc="LYRICS_BILINGUAL",
                        text="1" if bilingual else "0",
                    )
                )
                if source:
                    linha_letra = lyrics_comment.build_line(
                        source, bilingual=bilingual, language=language
                    )
                    comm = next(
                        (
                            f
                            for f in audio_id3.getall("COMM")
                            if any(str(t).strip() for t in (f.text or []))
                        ),
                        None,
                    )
                    if comm is not None:
                        atual = next((str(t) for t in comm.text if str(t).strip()), "")
                        comm.text = [lyrics_comment.merge_mp3(atual, linha_letra)]
                    else:
                        audio_id3.add(
                            COMM(encoding=3, lang="eng", desc="", text=[linha_letra])
                        )
                audio_id3.save(file_path)
            else:
                return False
            return True
        except Exception as e:
            for linha in self.terminal.tagged_lines(
                "error",
                self.terminal.tail(
                    f" {self.terminal.tree_last()} Falha ao gravar a letra no metadata de "
                    f"{os.path.basename(file_path)}",
                    str(e),
                ),
            ):
                tqdm.write(linha)

            logger.debug(f"_inject_metadata falhou em {file_path}: {e}", exc_info=True)
            return False
