"""Shim de compatibilidade: motor de letras sincronizadas.

A implementação vive no pacote `ultra-core` (núcleo compartilhado com o
tidal-dl-ultra, Fase 1): cascata de provedores, normalização, tradução e
gravação. Aqui só fica a subclasse fina que preserva os padrões do
qobuz-dl-ultra quando quem chama não injeta nada:

- `user_agent`: `qobuz-dl-ultra/<versão>` (o padrão do núcleo é
  `ultra-core/<versão>`);
- `terminal`: o `qobuz_dl.ui` (o núcleo usa um terminal neutro);
- `session`: cliente criado por `http_download.make_sync_client`, com a
  política de HTTP/2 e limites do programa (o núcleo criaria um
  `httpx.Client` mínimo);
- `settings`: continua duck-typed; sem ele valem os padrões de
  `OpcoesLetra`, como antes.

As constantes `ENV_MXM_*` mantêm os nomes antigos
(`QOBUZ_DL_MXM_*`); o núcleo aceita os dois nomes. Remover este shim
numa versão futura, quando os imports apontarem direto para
`ultra_core` e os padrões forem injetados na chamada.
"""

from __future__ import annotations

import contextvars as _contextvars
import inspect as _inspect
import re as _re
import sys as _sys
import types as _types
from typing import Any, ClassVar

from ultra_core.letras import engine as _nucleo
from ultra_core.letras.engine import (
    _ARTIST_SPLIT_RE as _ARTIST_SPLIT_RE,
)
from ultra_core.letras.engine import (
    _LAST_LINE_SLACK_S as _LAST_LINE_SLACK_S,
)
from ultra_core.letras.engine import (
    _LRC_TIMESTAMP_RE as _LRC_TIMESTAMP_RE,
)
from ultra_core.letras.engine import (
    _LRC_TS_CAPTURE_RE as _LRC_TS_CAPTURE_RE,
)
from ultra_core.letras.engine import (
    _PAUSE_LINE_RE as _PAUSE_LINE_RE,
)
from ultra_core.letras.engine import (
    _TITLE_FEAT_RE as _TITLE_FEAT_RE,
)
from ultra_core.letras.engine import (
    _TITLE_VERSION_PAREN_RE as _TITLE_VERSION_PAREN_RE,
)
from ultra_core.letras.engine import (
    _TITLE_VERSION_RE as _TITLE_VERSION_RE,
)
from ultra_core.letras.engine import (  # noqa: F401  (nomes usados via módulo)
    COMM,
    FLAC,
    ID3,
    TXXX,
    USLT,
    ID3NoHeaderError,
    binilyrics,
    lyrics_comment,
    lyricsgenius,
    mxm_traducao,
    tqdm,
)
from ultra_core.letras.engine import (
    ENV_MXM_ISRC_LEGADO as ENV_MXM_ISRC_LEGADO,
)
from ultra_core.letras.engine import (
    ENV_MXM_TRADUCAO_LEGADO as ENV_MXM_TRADUCAO_LEGADO,
)
from ultra_core.letras.engine import (
    LYRICS_MAX_COOLDOWN_WAIT as LYRICS_MAX_COOLDOWN_WAIT,
)
from ultra_core.letras.engine import (
    LYRICS_NETWORK_BUDGET as LYRICS_NETWORK_BUDGET,
)
from ultra_core.letras.engine import (
    MAX_QUERY_VARIANTS as MAX_QUERY_VARIANTS,
)
from ultra_core.letras.engine import (
    MIN_PAUSE_DURATION_MS as MIN_PAUSE_DURATION_MS,
)
from ultra_core.letras.engine import (
    PAUSE_SYMBOL as PAUSE_SYMBOL,
)
from ultra_core.letras.engine import (
    RANK_BINILYRICS as RANK_BINILYRICS,
)
from ultra_core.letras.engine import (
    RANK_LRCLIB as RANK_LRCLIB,
)
from ultra_core.letras.engine import (
    RANK_MUSIXMATCH as RANK_MUSIXMATCH,
)
from ultra_core.letras.engine import (
    RANK_PLAIN as RANK_PLAIN,
)
from ultra_core.letras.engine import (
    RANK_QOBUZ_BILINGUAL as RANK_QOBUZ_BILINGUAL,
)
from ultra_core.letras.engine import (
    RANK_QOBUZ_SYNCED as RANK_QOBUZ_SYNCED,
)
from ultra_core.letras.engine import (
    LyricsCandidate as LyricsCandidate,
)
from ultra_core.letras.engine import (
    LyricsQuery as LyricsQuery,
)
from ultra_core.letras.engine import (
    LyricsResult as LyricsResult,
)
from ultra_core.letras.engine import (
    _artist_with_ampersand as _artist_with_ampersand,
)
from ultra_core.letras.engine import (
    _fim_confiavel as _fim_confiavel,
)
from ultra_core.letras.engine import (
    artist_variants as artist_variants,
)
from ultra_core.letras.engine import (
    has_lrc_timestamps as has_lrc_timestamps,
)
from ultra_core.letras.engine import (
    logger as logger,
)
from ultra_core.letras.engine import (
    lrc_fits_duration as lrc_fits_duration,
)
from ultra_core.letras.engine import (
    lyrics_source_rank as lyrics_source_rank,
)
from ultra_core.letras.engine import (
    pause_marks as pause_marks,
)
from ultra_core.letras.engine import (
    query_variants as query_variants,
)
from ultra_core.letras.engine import (
    title_variants as title_variants,
)

from qobuz_dl import __version__
from qobuz_dl import ui as _ui_padrao
from qobuz_dl.auxiliares.diario_erros import diario_qobuz, diario_somente_memoria
from qobuz_dl.http_download import make_sync_client
from qobuz_dl.letras import binilyrics as _binilyrics_qobuz  # noqa: F401  (guarda de duração no select_candidate do núcleo)

USER_AGENT_PADRAO = (
    f"qobuz-dl-ultra/{__version__} (https://github.com/kaduvercosa/qobuz-dl-ultra)"
)
ENV_MXM_TRADUCAO = "QOBUZ_DL_MXM_TRADUCAO"
ENV_MXM_ISRC = "QOBUZ_DL_MXM_ISRC"


# ---------------------------------------------------------------------------
# Idioma da letra entregue: o texto manda, não o metadado do provedor.
# ---------------------------------------------------------------------------
# O núcleo publicado rotula a letra pelo metadado da fonte -- e, sem
# ``lang`` na resposta do Qobuz, assume ``en``. Letra em português saía
# como EN no COMMENT, em LYRICS_LANG, no resumo e no report. Aqui, com
# a detecção do próprio núcleo (``mxm_traducao.detect_language``, só
# com evidência mínima), o idioma é corrigido na candidata: detectado
# confiante vence o metadado; sem detecção, vale o metadado; sem
# nenhum dos dois, ``unknown`` (nunca EN chutado). Original e tradução
# são detectados separados; mesma língua dos dois lados não é
# bilíngue (sem campo LYRICS-<LANG> duplicado). Quando o núcleo novo
# corrigir na origem, esta correção vira no-op (detectado == metadado).
_IDIOMAS_INDEFINIDOS = {"", "unknown", "translated", "und", "unk", "zxx"}
# Estado da cascata em curso (idioma da letra gravada e candidata de
# reserva), por chamada: o motor é compartilhado entre faixas em
# paralelo, então nada disso pode morar na instância.
_CASCATA: _contextvars.ContextVar = _contextvars.ContextVar(
    "qobuz_cascata_letra", default=None
)
_TAG_TEMPO_RE = _re.compile(r"\[[^\]]*\]|<\d{1,3}:\d{2}(?:[.:]\d{1,3})?>")


def _base_idioma(valor: Any) -> str:
    """``pt-BR``/``EN`` -> ``pt``/``en``; indefinido -> ``""``."""
    base = str(valor or "").strip().lower().replace("_", "-").split("-")[0]
    return "" if base in _IDIOMAS_INDEFINIDOS else base


def _detectar_idioma(textos: Any) -> str:
    """Idioma detectado com evidência mínima do núcleo, ou ``""``."""
    detectar = getattr(mxm_traducao, "detect_language", None)
    if detectar is None:
        return ""
    linhas = [str(texto) for texto in textos if str(texto or "").strip()]
    if not linhas:
        return ""
    idioma, evidencia = detectar(linhas)
    minimo = int(getattr(mxm_traducao, "MIN_EVIDENCIA_IDIOMA", 6) or 6)
    return str(idioma or "") if idioma and evidencia >= minimo else ""


def _idioma_para_ttml(codigo: Any) -> str:
    """Código p/ a estruturada/TTML: PT sem região sai ``pt-br``.

    O ``xml:lang`` do TTML entregue é ``pt-BR`` para letra em
    português (nunca ``en`` do metadado errado, nem ``pt`` pelado);
    região explícita do provedor (``pt-pt``) é preservada. COMMENT,
    ``LYRICS_LANG`` e campo ``LYRICS-PT`` seguem no código da
    candidata (``pt``/``en+pt``), sem região inventada neles.
    """
    texto = str(codigo or "").strip().lower().replace("_", "-")
    if texto in ("pt", "pt-br"):
        return "pt-br"
    return "" if _base_idioma(texto) == "" else texto


def _candidata_cabe_na_faixa(candidate: Any, query: Any) -> bool:
    """False se a letra sincronizada passa do fim da faixa.

    Candidata TTML (BiniLyrics/extras) do núcleo publicado não
    passava pelo ``lrc_fits_duration``: gravação de outra duração
    vencia como certa. Aqui, último tempo (linha/palavra/fim da
    estruturada ou marca do LRC) além da duração + folga do núcleo
    rejeita a candidata e a cascata segue p/ a próxima fonte.
    Sem duração conhecida ou sem tempos, não há o que validar.
    """
    if candidate is None:
        return True
    duracao_bruta: Any = getattr(query, "duration", None)
    try:
        duracao = float(duracao_bruta)
    except (TypeError, ValueError):
        return True
    if duracao <= 0:
        return True
    if not lrc_fits_duration(getattr(candidate, "text", ""), duracao):
        return False
    estruturada = getattr(candidate, "estruturada", None)
    limite_ms = (duracao + _LAST_LINE_SLACK_S) * 1000
    for linha in getattr(estruturada, "linhas", ()) or ():
        for tempo in (
            getattr(linha, "inicio_ms", None),
            getattr(linha, "fim_ms", None),
        ):
            if tempo is not None and float(tempo) > limite_ms:
                return False
        for palavra in getattr(linha, "palavras", ()) or ():
            for tempo in (
                getattr(palavra, "inicio_ms", None),
                getattr(palavra, "fim_ms", None),
            ):
                if tempo is not None and float(tempo) > limite_ms:
                    return False
    return True


def _validar_candidata(candidate: Any, query: Any) -> Any:
    """Idioma corrigido + duração validada; divergente -> None."""
    if not _candidata_cabe_na_faixa(candidate, query):
        return None
    return corrigir_idioma_candidata(candidate)


def _linhas_sem_tempo(texto: Any) -> list[str]:
    return [
        _TAG_TEMPO_RE.sub("", linha).strip()
        for linha in str(texto or "").splitlines()
        if _TAG_TEMPO_RE.sub("", linha).strip()
    ]


def _texto_original(estruturada: Any, com_palavras: bool = False) -> str:
    """LRC só do original (colapso mesma-língua), com spans de palavra."""
    linhas = []
    for linha in getattr(estruturada, "linhas", ()) or ():
        if linha.inicio_ms is None:
            continue
        ms = max(0, int(linha.inicio_ms))
        marca = f"[{ms // 60000:02d}:{(ms % 60000) / 1000:06.3f}]"
        palavras = getattr(linha, "palavras", ()) or ()
        # Tempos por palavra só voltam se a principal já os tinha:
        # colapsar tradução não liga word-sync desligado.
        if palavras and com_palavras:
            corpo = "".join(
                f"<{max(0, int(p.inicio_ms or ms)) // 60000:02d}:"
                f"{(max(0, int(p.inicio_ms or ms)) % 60000) / 1000:06.3f}>"
                f"{p.texto}{' ' if p.espaco_apos else ''}"
                for p in palavras
            ).strip()
        else:
            corpo = str(linha.texto or "")
        linhas.append(marca + corpo)
    return "\n".join(linhas)


def corrigir_idioma_candidata(candidate: Any) -> Any:
    """Corrige ``language``/estruturada da candidata pelo texto real.

    PT rotulado EN vira PT; bilíngue EN+PT de verdade continua
    EN+PT; PT+PT colapsa para PT (não bilíngue, sem campo de
    tradução); ``unknown`` só vira idioma detectado com evidência.
    """
    if candidate is None or not str(getattr(candidate, "text", "") or "").strip():
        return candidate
    from dataclasses import replace

    estruturada = getattr(candidate, "estruturada", None)
    if estruturada is not None and getattr(estruturada, "linhas", None):
        textos_original = [linha.texto for linha in estruturada.linhas]
        textos_traducao = [
            linha.traducao for linha in estruturada.linhas if linha.traducao
        ]
    else:
        textos_original = _linhas_sem_tempo(candidate.text)
        textos_traducao = []
    atual = str(getattr(candidate, "language", "") or "").strip().lower()
    partes = atual.split("+")
    # Código completo do metadado (pt-br) é preservado quando a
    # detecção confirma a mesma base; só troca quando contradiz.
    meta_original_completo = (
        partes[0]
        if partes and _base_idioma(partes[0])
        else str(getattr(estruturada, "idioma_original", "") or "")
    )
    meta_traducao_completo = (
        partes[1]
        if len(partes) > 1 and _base_idioma(partes[1])
        else str(getattr(estruturada, "idioma_traducao", "") or "")
    )
    meta_original = _base_idioma(meta_original_completo)
    meta_traducao = _base_idioma(meta_traducao_completo)
    # Bilíngue sem estruturada: o texto intercalado mistura os dois
    # idiomas e detectar o conjunto poderia colapsar um EN+PT de
    # verdade; sem separar original/tradução, não mexe (a entrega
    # deriva a estruturada quando inequívoca e corrige lá).
    bilingue = bool(getattr(candidate, "bilingual", False)) or "+" in atual
    if bilingue and not textos_traducao:
        return candidate
    detectado_original = _detectar_idioma(textos_original)
    original = (
        meta_original_completo
        if detectado_original and detectado_original == meta_original
        else detectado_original or meta_original_completo or "unknown"
    )
    traducao = ""
    if textos_traducao:
        detectado_traducao = _detectar_idioma(textos_traducao)
        traducao = (
            meta_traducao_completo
            if detectado_traducao and detectado_traducao == meta_traducao
            else detectado_traducao or meta_traducao_completo
        )
    mesma_lingua = bool(
        traducao
        and _base_idioma(original)
        and _base_idioma(traducao) == _base_idioma(original)
    )
    novo_texto = candidate.text
    nova_estruturada = estruturada
    if estruturada is not None:
        if mesma_lingua:
            nova_estruturada = replace(
                estruturada,
                linhas=tuple(
                    replace(linha, traducao=None) for linha in estruturada.linhas
                ),
                idioma_original=_idioma_para_ttml(original),
                idioma_traducao="",
                tipo_traducao="",
            )
            reconstruido = _texto_original(
                estruturada,
                com_palavras=bool(_re.search(r"<\d{1,3}:\d{2}", candidate.text)),
            )
            if reconstruido:
                novo_texto = reconstruido
        else:
            nova_estruturada = replace(
                estruturada,
                idioma_original=_idioma_para_ttml(original),
                idioma_traducao=_idioma_para_ttml(traducao),
            )
    if mesma_lingua:
        novo_idioma, novo_bilingue, novo_tipo = original, False, ""
    elif "+" in atual and traducao:
        novo_idioma = f"{original}+{traducao}"
        novo_bilingue = True
        novo_tipo = getattr(candidate, "translation_kind", "") or ""
    else:
        # Idioma único (mesmo com tradução guardada na estruturada
        # sem ter sido escolhida): preserva bilíngue/tipo como
        # vieram -- quem decide tirar a tradução não pedida é a
        # entrega, não esta correção.
        novo_idioma = original
        novo_bilingue = bool(getattr(candidate, "bilingual", False))
        novo_tipo = getattr(candidate, "translation_kind", "") or ""
    if (
        novo_idioma == atual
        and novo_bilingue == bool(getattr(candidate, "bilingual", False))
        and nova_estruturada is estruturada
        and novo_texto == candidate.text
    ):
        return candidate
    try:
        return replace(
            candidate,
            text=novo_texto,
            language=novo_idioma,
            bilingual=novo_bilingue,
            translation_kind=novo_tipo,
            estruturada=nova_estruturada,
        )
    except Exception:  # candidata falsa/duck-typed de teste: não quebra
        return candidate


def _mesclar_ttml_textos(antes: str, depois: str) -> str | None:
    """Novo TTML + traduções humanas extras do anterior (ou None)."""
    import copy
    import xml.etree.ElementTree as ET

    xml_lang = "{http://www.w3.org/XML/1998/namespace}lang"
    itunes_ns = "http://music.apple.com/lyric-ttml-internal"
    ET.register_namespace("", "http://www.w3.org/ns/ttml")
    ET.register_namespace("itunes", itunes_ns)

    def local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1]

    try:
        raiz_antes = ET.fromstring(antes)
        raiz_depois = ET.fromstring(depois)
    except ET.ParseError:
        return None

    def segundos(valor: str) -> float | None:
        partes = valor.strip().split(":")
        try:
            numeros = [float(parte) for parte in partes]
        except ValueError:
            return None
        total = 0.0
        for numero in numeros:
            total = total * 60 + numero
        return total

    def texto_cantado(elemento: Any) -> str:
        # Tradução/romanização inline (ttm:role) não é verso cantado.
        partes = [elemento.text or ""]
        for filho in elemento:
            papel = str(
                filho.get("{http://www.w3.org/ns/ttml#metadata}role")
                or filho.get("role")
                or ""
            ).lower()
            if not papel.startswith(
                ("x-translation", "x-roman", "translation", "transliteration", "roman")
            ):
                partes.append(texto_cantado(filho))
            partes.append(filho.tail or "")
        return " ".join("".join(partes).split()).lower()

    def linhas(raiz: Any) -> list[tuple[str, str, float | None]]:
        resultado: list[tuple[str, str, float | None]] = []
        for elemento in raiz.iter():
            if local(elemento.tag) != "p":
                continue
            chave = (
                elemento.get(f"{{{itunes_ns}}}key")
                or elemento.get("id")
                or elemento.get("{http://www.w3.org/XML/1998/namespace}id")
            )
            if chave:
                resultado.append(
                    (
                        chave,
                        texto_cantado(elemento),
                        segundos(str(elemento.get("begin") or "")),
                    )
                )
        return resultado

    linhas_antes = linhas(raiz_antes)
    linhas_depois = linhas(raiz_depois)
    # Chave é posicional (L1, L2...): verso inserido desloca as
    # seguintes e tempos podem deslocar entre versões. Alinha pela
    # sequência de versos cantados; verso repetido exige tempo
    # próximo p/ desambiguar.
    # Alinhamento por programação dinâmica: texto igual casa,
    # diferença de tempo penaliza (repetição inserida perto não
    # rouba a ocorrência original no horário exato), lacuna custa.
    n_antes, n_depois = len(linhas_antes), len(linhas_depois)
    pontuacao = [[0.0] * (n_depois + 1) for _ in range(n_antes + 1)]
    escolha = [[""] * (n_depois + 1) for _ in range(n_antes + 1)]
    for i in range(1, n_antes + 1):
        pontuacao[i][0] = pontuacao[i - 1][0] - 3.0
        escolha[i][0] = "antes"
    for j in range(1, n_depois + 1):
        pontuacao[0][j] = pontuacao[0][j - 1] - 3.0
        escolha[0][j] = "depois"
    for i in range(1, n_antes + 1):
        _chave, texto, begin = linhas_antes[i - 1]
        for j in range(1, n_depois + 1):
            _chave_nova, texto_novo, begin_novo = linhas_depois[j - 1]
            opcoes = [
                (pontuacao[i - 1][j] - 3.0, "antes"),
                (pontuacao[i][j - 1] - 3.0, "depois"),
            ]
            if texto and texto == texto_novo:
                diferenca = (
                    abs(begin_novo - begin)
                    if begin is not None and begin_novo is not None
                    else 0.0
                )
                opcoes.append(
                    (pontuacao[i - 1][j - 1] + 10.0 - min(diferenca, 5.0), "casa")
                )
            pontuacao[i][j], escolha[i][j] = max(opcoes)
    mapa: dict[str, str] = {}
    i, j = n_antes, n_depois
    while i > 0 or j > 0:
        passo = escolha[i][j]
        if passo == "casa":
            mapa[linhas_antes[i - 1][0]] = linhas_depois[j - 1][0]
            i -= 1
            j -= 1
        elif passo == "antes":
            i -= 1
        else:
            j -= 1
    presentes = {
        str(elemento.get(xml_lang) or "").lower()
        for elemento in raiz_depois.iter()
        if local(elemento.tag) == "translation"
    }
    extras = []
    for elemento in raiz_antes.iter():
        if local(elemento.tag) != "translation":
            continue
        idioma = str(elemento.get(xml_lang) or "").lower()
        if not idioma or idioma in presentes:
            continue
        if str(elemento.get("automaticallyCreated") or "").lower() == "true":
            continue  # só humana extra é preservada
        referencias = {
            str(filho.get("for") or "")
            for filho in elemento.iter()
            if local(filho.tag) == "text" and filho.get("for")
        }
        if referencias and not referencias <= set(mapa):
            continue  # sem alinhamento seguro das linhas
        copia = copy.deepcopy(elemento)
        for filho in copia.iter():
            if local(filho.tag) == "text" and filho.get("for") in mapa:
                filho.set("for", mapa[str(filho.get("for"))])
        extras.append(copia)
    if not extras:
        return None
    container = next(
        (
            elemento
            for elemento in raiz_depois.iter()
            if local(elemento.tag) == "translations"
        ),
        None,
    )
    if container is None:
        head = next((e for e in raiz_depois.iter() if local(e.tag) == "head"), None)
        if head is None:
            return None
        metadata = ET.SubElement(head, "{http://www.w3.org/ns/ttml}metadata")
        itunes_meta = ET.SubElement(metadata, f"{{{itunes_ns}}}iTunesMetadata")
        container = ET.SubElement(itunes_meta, f"{{{itunes_ns}}}translations")
    for extra in extras:
        container.append(extra)
    return ET.tostring(raiz_depois, encoding="unicode")


class LyricsEngine(_nucleo.LyricsEngine):
    """Motor de letras do núcleo com os padrões do qobuz-dl-ultra."""

    def __init__(
        self,
        genius_token: Any = None,
        session: Any = None,
        settings: Any = None,
        user_agent: Any = None,
        terminal: Any = None,
        diario_erros: Any = None,
    ) -> None:
        owns_session = session is None
        if owns_session:
            session = make_sync_client(follow_redirects=True)
        # Diário que aprende do programa (pasta de config do Qobuz,
        # QOBUZ_DL_DIARIO_ERROS): o mesmo da capa e dos downloads.
        # Sem ele o núcleo novo aprenderia só na sessão; com o
        # núcleo publicado antigo (sem o parâmetro), nada é passado
        # e a cascata é a de sempre. --force/--provedor explícito
        # nunca são pulados pelo diário (regra do núcleo).
        # diario_erros=False é "só memória de propósito" (simulação
        # --dry-run não pode gravar no diário persistente): entrega
        # uma instância de sessão ao núcleo novo, nunca a do programa.
        if diario_erros is False:
            diario = diario_somente_memoria()
        else:
            diario = diario_erros if diario_erros is not None else diario_qobuz()
        extras: dict[str, Any] = {}
        if diario is not None:
            import inspect as _inspect

            if (
                "diario_erros"
                in _inspect.signature(_nucleo.LyricsEngine.__init__).parameters
            ):
                extras["diario_erros"] = diario
        super().__init__(
            genius_token=genius_token,
            session=session,
            settings=settings,
            user_agent=user_agent or USER_AGENT_PADRAO,
            terminal=terminal or _ui_padrao,
            **extras,
        )
        # Acessível p/ testes/diagnóstico nas duas versões do núcleo.
        self.diario_erros = diario
        # A sessão foi criada aqui (não veio de fora): `close()` deve
        # fechá-la, como acontecia antes da extração.
        self._owns_session = owns_session
        # Captura da pré-busca por thread: criada já no construtor,
        # antes de o motor ser compartilhado entre threads do álbum
        # paralelo -- inicialização preguiçosa disputada fazia uma
        # pré-busca gravar a letra direto no disco (devin PR #138).
        import threading as _threading

        self._prefetch_local = _threading.local()

    # Hierarquia de idioma da tradução (ponte local até o núcleo
    # igualar), antes do rank da fonte: alvo humana (0) > alvo
    # automática opt-in (1) > EN humana, a reserva (2) > outra
    # humana/automática fora do alvo (3) > monolíngue (4). Original
    # já no idioma alvo vale 0 (não precisa de tradução). Assim a
    # existente ``es+en`` sobe p/ PT humana/automática opt-in sem
    # --force, EN humana nunca vence PT automática opt-in e
    # --force renova sem rebaixar (penalidade maior nunca entra).
    def _tipo_candidata(self, candidate: Any, *, assumido: bool = True) -> str:
        # Tipo com que seria entregue (automática opt-in entra na
        # entrega), pelo critério do próprio núcleo quando ele existe.
        # Na conferência final vale o tipo REAL: automática assumida
        # que não entrou (Google falhou) não conta como tradução.
        if assumido:
            metodo = getattr(super(), "_tipo_assumido", None)
            if callable(metodo):
                return str(metodo(candidate))
        if not getattr(candidate, "bilingual", False):
            return "nenhuma"
        tipo = str(getattr(candidate, "translation_kind", "") or "").strip().lower()
        return (
            "automatica"
            if tipo in {"automatica", "automática", "automatic"}
            else "humana"
        )

    def _idioma_alvo(self) -> str:
        return _base_idioma(
            getattr(getattr(self, "settings", None), "lyrics_translation_lang", "")
        )

    def _penalidade(self, idioma: Any, tipo: str, *, original: Any = "") -> int:
        """Penalidade da hierarquia p/ (idioma da tradução, tipo)."""
        alvo = self._idioma_alvo()
        base = _base_idioma(idioma)
        tipo = str(tipo or "").strip().lower()
        if tipo in {"", "nenhuma"}:
            # Monolíngue já no alvo não precisa de tradução.
            return 0 if alvo and _base_idioma(original or idioma) == alvo else 4
        if not alvo or not base or base == alvo:
            # Sem alvo, ou tradução de idioma desconhecido vinda de
            # fonte consultada p/ o alvo: conta como do alvo.
            if tipo == "humana":
                return 0
            opt_in = bool(
                getattr(
                    getattr(self, "settings", None),
                    "lyrics_auto_translation",
                    False,
                )
            )
            return 1 if opt_in else 3
        if base == "en" and tipo == "humana":
            return 2  # reserva nomeada
        return 3

    def _penalidade_candidata(self, candidate: Any, *, assumido: bool = True) -> int:
        idioma = str(getattr(candidate, "language", "") or "").strip().lower()
        original, _, traducao = idioma.partition("+")
        tipo = self._tipo_candidata(candidate, assumido=assumido)
        if tipo != "nenhuma" and not traducao:
            # Bilíngue sem idioma da tradução no campo, ou automática
            # assumida do Google (nasce no alvo): estruturada manda
            # quando existe; sem ela, conta como do alvo.
            estruturada = getattr(candidate, "estruturada", None)
            traducao = (
                str(getattr(estruturada, "idioma_traducao", "") or "").strip().lower()
            )
        return self._penalidade(traducao, tipo, original=original)

    # A chave de prioridade da entrega no núcleo publicado é
    # ``(_PENALIDADE_TIPO[_tipo_assumido(candidata)], rank)``: sem a
    # classe de idioma nela, uma reserva EN humana do Qobuz (tipo
    # humana, rank 1) bloqueava a PT humana do BiniLyrics (rank 3)
    # na entrega e o áudio terminava ``es+en``. Devolver a classe
    # como "tipo" faz seleção e entrega compartilharem a mesma
    # chave (classe, rank); os tipos históricos ficam p/ a
    # comparação com a letra gravada no caminho de reserva do
    # núcleo. Quando o núcleo igualar a hierarquia, isto vira
    # desempate monotônico e a ponte pode sair.
    _PENALIDADE_TIPO: ClassVar[dict[str, int]] = {
        "humana": 0,
        "automatica": 1,
        "nenhuma": 2,
        "classe0": 0,
        "classe1": 1,
        "classe2": 2,
        "classe3": 3,
        "classe4": 4,
    }

    def _tipo_assumido(self, candidate: Any) -> str:
        return f"classe{self._penalidade_candidata(candidate)}"

    def _penalidade_atual(self, tipo_atual: str) -> int | None:
        tipo = str(tipo_atual or "").strip().lower()
        if tipo not in {"humana", "automatica", "nenhuma"}:
            return None  # desconhecido: comparação histórica por rank
        estado = _CASCATA.get() or {}
        idioma = str(estado.get("idioma_atual") or "").strip().lower()
        original, _, traducao = idioma.partition("+")
        if tipo == "nenhuma":
            return self._penalidade("", tipo, original=original)
        return self._penalidade(traducao, tipo, original=original)

    def _traducao_vence(
        self, candidate: Any, tipo_atual: str, *, assumido: bool = True
    ) -> bool:
        if not getattr(candidate, "synchronized", True):
            return False
        atual = self._penalidade_atual(tipo_atual)
        if atual is None:
            return False
        return self._penalidade_candidata(candidate, assumido=assumido) < atual

    def _acao_da_candidata(
        self, candidate: Any, provider_name: str, quer_traducao: bool, tem_reserva: bool
    ) -> str:
        """Cascata/reserva pela hierarquia: só o topo entrega direto.

        PT humana (ou original já em PT) entrega; PT automática
        opt-in, EN humana e outra tradução fora do alvo ficam de
        reserva enquanto fontes seguintes podem trazer algo melhor
        -- a reserva é entregue no fim se nada melhor vier. Com
        reserva guardada, candidata de penalidade menor (mas fora
        do topo) substitui a reserva e a cascata CONTINUA: entregar
        na hora impedia a fonte seguinte com PT humana de ser
        consultada (ex.: PT automática do BiniLyrics sobre a
        monolíngue de reserva escondia a PT humana do Musixmatch).
        EN humana não substitui PT automática opt-in. Monolíngue
        de fonte que procura tradução segue de reserva, como no
        núcleo.
        """
        if not candidate or not getattr(candidate, "text", ""):
            return "seguir"
        penalidade = self._penalidade_candidata(candidate)
        estado = _CASCATA.get()
        if penalidade == 0:
            return "entregar"
        if tem_reserva:
            reserva = (estado or {}).get("reserva")
            if reserva is not None:
                if penalidade < self._penalidade_candidata(reserva):
                    # Saída com TTML: substituta sem estruturada
                    # derivável (ex.: LRC com [offset:] não nulo,
                    # automática presumida) não descarta a reserva
                    # que gera TTML -- a entrega dela falharia e a
                    # reserva substituída não volta na retomada.
                    # Só TTML: mantém a reserva. Ambos: a candidata
                    # disputa o LRC (reserva nova) e a antiga fica
                    # guardada p/ completar só o TTML na entrega.
                    formato = str(
                        getattr(getattr(self, "settings", None), "lyrics_format", "")
                        or ""
                    ).lower()
                    estruturada = getattr(super(), "_estruturada_da_candidata", None)
                    if (
                        formato in {"ttml", "ambos"}
                        and callable(estruturada)
                        and estruturada(candidate) is None
                        and estruturada(reserva) is not None
                    ):
                        if formato == "ttml":
                            return "seguir"
                        if estado is not None:
                            estado["reserva_ttml"] = reserva
                            estado["reserva"] = candidate
                        return "reserva"
                    if estado is not None:
                        estado["reserva"] = candidate
                    return "reserva"
                return "seguir"
            # Reserva do núcleo sem registro local: critério dele.
            metodo = getattr(super(), "_acao_da_candidata", None)
            if callable(metodo):
                return str(metodo(candidate, provider_name, quer_traducao, tem_reserva))
            return "seguir"
        if quer_traducao and (
            penalidade < 4 or provider_name in getattr(self, "TRANSLATION_SEEKERS", ())
        ):
            if estado is not None:
                estado["reserva"] = candidate
            return "reserva"
        return "entregar"

    def _super_com_forcar(self, nome: str, *args: Any, forcar: bool = False) -> Any:
        """Chama hooks do núcleo 0.10.6+ sem passar kwargs não suportados."""
        metodo = getattr(super(), nome)
        try:
            parametros = _inspect.signature(metodo).parameters.values()
            aceita_forcar = any(
                parametro.name == "forcar"
                or parametro.kind is _inspect.Parameter.VAR_KEYWORD
                for parametro in parametros
            )
        except (TypeError, ValueError):
            aceita_forcar = False
        if aceita_forcar:
            return metodo(*args, forcar=forcar)
        return metodo(*args)

    def _provedor_pode_melhorar(
        self,
        provider_name: str,
        better_than: Any,
        tipo_atual: str,
        forcar: bool = False,
    ) -> bool:
        if self._super_com_forcar(
            "_provedor_pode_melhorar",
            provider_name,
            better_than,
            tipo_atual,
            forcar=forcar,
        ):
            return True
        # Existente fora do topo da hierarquia (monolíngue,
        # automática, EN/outra humana): fonte que pode traduzir
        # vale consultar p/ subir, mesmo com rank pior que o teto.
        # Com automática opt-in ligada, qualquer fonte sincronizada
        # pode entregar bilíngue automática do alvo na entrega.
        atual = self._penalidade_atual(tipo_atual)
        if not atual:
            return False
        if provider_name in getattr(self, "TRANSLATING_PROVIDERS", ()):
            return True
        if provider_name in getattr(self, "TRANSLATION_SEEKERS", ()):
            return True
        return bool(
            atual > 1
            and getattr(self.settings, "lyrics_auto_translation", False)
            and getattr(self.settings, "lyrics_translation_lang", "")
        )

    def _comparar_candidata(
        self,
        candidate: Any,
        provider_name: str,
        better_than: Any,
        tipo_atual: str,
        forcar: bool,
        *,
        assumido: bool,
    ) -> bool:
        atual = self._penalidade_atual(tipo_atual)
        if (
            atual is None
            or better_than is None
            or not getattr(candidate, "synchronized", True)
        ):
            # Sem teto, sem tipo conhecido ou candidata plana: quem
            # decide é o hook do núcleo (contrato antigo preservado).
            nome = "_candidata_melhor" if assumido else "_candidata_final_melhor"
            args = (
                (candidate, provider_name, better_than, tipo_atual)
                if assumido
                else (candidate, better_than, tipo_atual)
            )
            return bool(self._super_com_forcar(nome, *args, forcar=forcar))
        penalidade = self._penalidade_candidata(candidate, assumido=assumido)
        if penalidade != atual:
            return penalidade < atual  # sobe sem force; nunca rebaixa
        rank = lyrics_source_rank(
            getattr(candidate, "source", ""),
            bilingual=bool(getattr(candidate, "bilingual", False)),
            translation_kind=getattr(candidate, "translation_kind", ""),
        )
        if rank is None:
            rank = getattr(self, "PROVIDER_RANKS", {}).get(provider_name, better_than)
        return rank <= better_than if forcar else rank < better_than

    def _candidata_melhor(
        self,
        candidate: Any,
        provider_name: str,
        better_than: Any,
        tipo_atual: str,
        forcar: bool = False,
    ) -> bool:
        return self._comparar_candidata(
            candidate, provider_name, better_than, tipo_atual, forcar, assumido=True
        )

    def _candidata_final_melhor(
        self, candidate: Any, better_than: Any, tipo_atual: str, forcar: bool = False
    ) -> bool:
        return self._comparar_candidata(
            candidate, "", better_than, tipo_atual, forcar, assumido=False
        )

    def _inject_metadata(self, *args: Any, **kwargs: Any) -> Any:
        # Compat. núcleo publicado (<=0.10.8): ele lia
        # `self.settings.lyrics_word_sync` sem guarda e quebrava
        # quando chamado sem instância completa (`self=None` nos
        # testes/ponte, `__new__` sem `settings`). Sem settings,
        # vale o padrão linha por linha (Neutron) via shim mínimo;
        # com settings, caminho normal do núcleo.
        if getattr(self, "settings", None) is None:
            shim = object.__new__(LyricsEngine)
            shim.settings = _types.SimpleNamespace(lyrics_word_sync=False)
            shim.terminal = _ui_padrao
            return _nucleo.LyricsEngine._inject_metadata(shim, *args, **kwargs)
        return super()._inject_metadata(*args, **kwargs)

    def extract_qobuz_lyrics(
        self, lyrics_response: Any, translation_response: Any = None
    ) -> Any:
        """Como o núcleo, mas sem assumir ``en`` sem ``lang`` do Qobuz.

        O idioma sai do texto real (detecção confiante) ou do
        metadado; sem nenhum dos dois, ``unknown`` -- letra em
        português nunca nasce rotulada EN. Idem para a tradução.
        """
        resultado = super().extract_qobuz_lyrics(lyrics_response, translation_response)
        if not isinstance(resultado, dict):
            return resultado
        original = (lyrics_response or {}).get("original") or {}
        textos = [
            str(linha.get("line") or "")
            for linha in original.get("lines") or []
            if isinstance(linha, dict)
        ]
        detectado = _detectar_idioma(textos)
        meta = str(original.get("lang") or "").strip().lower()
        resultado["lang"] = (
            meta
            if detectado and detectado == _base_idioma(meta)
            else detectado or (meta if _base_idioma(meta) else "unknown")
        )
        for traducao in resultado.get("translations") or []:
            if isinstance(traducao, dict):
                textos_traducao = _linhas_sem_tempo(
                    traducao.get("synced") or traducao.get("plain") or ""
                )
                detectado_traducao = _detectar_idioma(textos_traducao)
                meta_traducao = str(traducao.get("language") or "").strip().lower()
                traducao["language"] = (
                    meta_traducao
                    if detectado_traducao
                    and detectado_traducao == _base_idioma(meta_traducao)
                    else detectado_traducao
                    or (meta_traducao if _base_idioma(meta_traducao) else "unknown")
                )
        return resultado

    # Cada provedor devolve a candidata já com o idioma corrigido
    # pelo texto e a duração validada contra a faixa (ver
    # _validar_candidata): a cascata, a tradução automática e o
    # bilíngue decidem pelo idioma real, e gravação de outra
    # duração não vence como certa.
    def _provider_qobuz(self, query: Any) -> Any:
        return _validar_candidata(super()._provider_qobuz(query), query)

    def _provider_lrcred(self, query: Any) -> Any:
        return _validar_candidata(super()._provider_lrcred(query), query)

    def _provider_betterlyrics(self, query: Any) -> Any:
        return _validar_candidata(super()._provider_betterlyrics(query), query)

    def _provider_binilyrics(self, query: Any) -> Any:
        return _validar_candidata(super()._provider_binilyrics(query), query)

    def _provider_musixmatch(self, query: Any) -> Any:
        return _validar_candidata(super()._provider_musixmatch(query), query)

    def _provider_unison(self, query: Any) -> Any:
        return _validar_candidata(super()._provider_unison(query), query)

    def _provider_lyricsplus(self, query: Any) -> Any:
        return _validar_candidata(super()._provider_lyricsplus(query), query)

    def _provider_simpmusic(self, query: Any) -> Any:
        return _validar_candidata(super()._provider_simpmusic(query), query)

    def _provider_lrclib(self, query: Any) -> Any:
        return _validar_candidata(super()._provider_lrclib(query), query)

    def _provider_kugou(self, query: Any) -> Any:
        return _validar_candidata(super()._provider_kugou(query), query)

    def _provider_megalobiz(self, query: Any) -> Any:
        return _validar_candidata(super()._provider_megalobiz(query), query)

    @staticmethod
    def _delivery_message(
        candidate: Any,
        embed_lyrics: Any,
        save_lrc: Any,
        ok: Any,
        ident: str = "",
        terminal: Any = None,
        save_ttml: Any = False,
        embedded_ttml: Any = False,
    ) -> Any:
        # Rótulo da letra igual em sucesso e falha: bilíngue diz
        # `BILINGUAL · sincronizadas · via X`, sem bilíngue só
        # `sincronizadas · via X`. O núcleo publicado omite o
        # BILINGUAL na falha de gravar; ponte local até o núcleo
        # igualar (sucesso continua direto do núcleo).
        if ok or not getattr(candidate, "bilingual", False):
            return _nucleo.LyricsEngine._delivery_message(
                candidate,
                embed_lyrics,
                save_lrc,
                ok,
                ident,
                terminal,
                save_ttml=save_ttml,
                embedded_ttml=embedded_ttml,
            )
        terminal = terminal or _ui_padrao
        nome = f" {ident}" if ident else ""
        ramo = f" {terminal.tree_last()} "
        return "error", terminal.tail(
            f"{ramo}Falha ao gravar letras:{nome}",
            terminal.join_meta("BILINGUAL", "sincronizadas", f"via {candidate.source}"),
        )

    def _deliver(
        self, file_path: Any, candidate: Any, result: Any, *args: Any, **kwargs: Any
    ) -> Any:
        # Tradução não pedida (`lyrics_translation_lang` vazio, ex.:
        # `fetch_translation = false`) não entra nem como campo
        # `LYRICS-<LANG>`/TTML: o núcleo preserva a única tradução
        # inequívoca do TTML da fonte na estruturada, mas aqui a
        # escolha do usuário manda. Principal já intercalada
        # (idioma ``orig+trad``) fica como está.
        # Idioma pelo texto real antes de gravar COMMENT/tags/campo/
        # TTML e de preencher o resultado (resumo/report/Atalho).
        # Sem estruturada, deriva a do núcleo quando inequívoca p/
        # separar original/tradução; candidata falsa não quebra.
        if getattr(candidate, "estruturada", None) is None:
            try:
                derivada = self._estruturada_da_candidata(candidate)
            except Exception:
                derivada = None
            if derivada is not None:
                from dataclasses import replace as _replace_candidata

                try:
                    candidate = _replace_candidata(candidate, estruturada=derivada)
                except Exception:
                    pass
        candidate = corrigir_idioma_candidata(candidate)
        quer_traducao = bool(
            getattr(self.settings, "lyrics_translation_lang", "") or ""
        )
        estruturada = getattr(candidate, "estruturada", None)
        idioma = str(getattr(candidate, "language", "") or "")
        if (
            not quer_traducao
            and estruturada is not None
            and getattr(estruturada, "tem_traducao", False)
            and "+" not in idioma
        ):
            from dataclasses import replace

            linhas = tuple(
                replace(linha, traducao=None) for linha in estruturada.linhas
            )
            candidate = replace(
                candidate,
                bilingual=False,
                translation_kind="",
                estruturada=replace(
                    estruturada,
                    linhas=linhas,
                    idioma_traducao="",
                    tipo_traducao="",
                ),
            )
        return super()._deliver(file_path, candidate, result, *args, **kwargs)

    def fetch_and_inject(
        self, *args: Any, current_language: str = "", **kwargs: Any
    ) -> Any:
        # ``current_language`` é extra local (idioma da letra já
        # gravada, ex.: ``es+en``): o núcleo só recebe o tipo, e sem
        # o idioma a hierarquia não sabe que EN humana está abaixo
        # de PT. Vai no contexto da cascata, nunca p/ o núcleo.
        token = _CASCATA.set(
            {"idioma_atual": str(current_language or ""), "reserva": None}
        )
        try:
            return self._fetch_and_inject_local(*args, **kwargs)
        finally:
            _CASCATA.reset(token)

    def _fetch_and_inject_local(self, *args: Any, **kwargs: Any) -> Any:
        # Quiet/Atalho da UI valem p/ as linhas da letra mesmo quando
        # quem chama não passa quiet: linha intermediária de letra não
        # vaza p/ o resultado do Atalho (só o resumo total) nem p/ o
        # log do --quiet. Erro de letra no Atalho some via
        # `ui.tagged_lines` (gate do modo), sem tocar o núcleo.
        if getattr(_ui_padrao.estado, "quiet", False) or getattr(
            _ui_padrao.estado, "atalho", False
        ):
            kwargs["quiet"] = True
        # API nova do núcleo (prazo total/reserva e evento de provedor,
        # ultra-core 0.10.8 já publicado): repassa só se a assinatura
        # instalada aceita; com o núcleo antigo (0.10.6) os argumentos
        # novos são descartados e vale o `network_budget` por fonte
        # de sempre, sem erro.
        _novos = {
            nome: kwargs.pop(nome)
            for nome in ("total_budget", "on_provider", "forcar")
            if nome in kwargs
        }
        if _novos:
            import inspect as _inspect

            try:
                _params = _inspect.signature(super().fetch_and_inject).parameters
            except (TypeError, ValueError):  # pragma: no cover
                _params = {}  # type: ignore[assignment]
            for nome, valor in _novos.items():
                if nome in _params:
                    kwargs[nome] = valor
        return super().fetch_and_inject(*args, **kwargs)

    # ------------------------------------------------------------------
    # Pré-busca da letra junto do download do áudio (paridade tidal):
    # a cascata de provedores (rede, tradução automática incluída) roda
    # enquanto o áudio baixa; só a ENTREGA (gravar no arquivo já com
    # tags + linhas da árvore) espera o pós-processamento. Sem isso, a
    # letra externa só começava depois do áudio e somava inteira ao
    # tempo da faixa, no sequencial e no paralelo.
    #
    # Mecanismo: captura por thread dos dois pontos de saída da
    # cascata do núcleo (`_entregar_letra`/`_avisar_sem_letra`). Na
    # pré-busca nada é gravado nem impresso; a candidata vencedora (já
    # com tradução) e o resultado ficam guardados e
    # `entregar_letra_prefetch` reproduz a entrega no pós, com as
    # mesmas linhas de sempre. Núcleo sem esses pontos (versão
    # futura/antiga incompatível): a pré-busca devolve None e quem
    # chama cai no `fetch_and_inject` normal, sem erro.
    # ------------------------------------------------------------------
    def _captura_prefetch(self) -> Any:
        local = self.__dict__.get("_prefetch_local")
        if local is None:  # motor criado sem __init__ (teste/duck-type)
            import threading as _threading

            local = _threading.local()
            self.__dict__["_prefetch_local"] = local
        return local

    def _completar_ttml_reserva(
        self, file_path: Any, result: Any, reserva: Any, destino: Any
    ) -> None:
        """Grava só o TTML da reserva guardada (formato ``ambos``).

        A candidata preferida no LRC não gerava TTML (offset); sem
        isto o TTML sairia com a tradução de reserva nos dois
        formatos ou não sairia. Destino TTML fora da escolha, TTML
        já entregue ou núcleo sem destinos exatos: nada a fazer.
        """
        if reserva is None or not isinstance(result, dict):
            return
        if result.get("saved_ttml") or result.get("embedded_ttml"):
            return
        try:
            _fp, _embed, _lrc, dry, save_ttml, destinos = destino
        except (TypeError, ValueError):
            return
        ttml_embutida = bool(getattr(destinos, "ttml_embutida", False))
        ttml_arquivo = bool(getattr(destinos, "ttml_arquivo", save_ttml))
        if not (ttml_embutida or ttml_arquivo):
            return
        exatos = getattr(_nucleo, "_DestinosExatos", None)
        entregar = getattr(super(), "_deliver", None)
        if exatos is None or not callable(entregar):
            return
        # TTML já gravado melhor/igual que a reserva (ex.: PT
        # humana do Qobuz) é preservado por destino: proteger o
        # embutido não cancela a gravação do arquivo, e vice-versa.
        protegidos = self._ttml_existente_preservar(
            file_path, reserva, ttml_embutida, ttml_arquivo
        )
        ttml_embutida = ttml_embutida and "embutida" not in protegidos
        ttml_arquivo = ttml_arquivo and "arquivo" not in protegidos
        if not (ttml_embutida or ttml_arquivo):
            return
        # Resultado separado: idioma/fonte/tipo do resultado são os
        # do LRC entregue; só os indicadores do TTML são mesclados
        # (senão o retroativo lia es+en e desfazia a melhora do LRC).
        resultado_ttml: dict[str, Any] = {
            "embedded": False,
            "saved_external": False,
            "success": False,
        }
        entregar(
            file_path,
            reserva,
            resultado_ttml,
            embed_lyrics=False,
            save_lrc=False,
            dry_run=bool(dry),
            save_ttml=True,
            destinos=exatos(
                _lrc_embutida=False,
                _lrc_arquivo=False,
                _ttml_embutida=ttml_embutida,
                _ttml_arquivo=ttml_arquivo,
                formato="ambos",
                local=str(getattr(destinos, "local", "ambos") or "ambos"),
            ),
        )
        for chave in ("saved_ttml", "embedded_ttml"):
            if resultado_ttml.get(chave):
                result[chave] = True
        if result.get("embedded_ttml"):
            result["embedded"] = True

    def _ttml_existente_preservar(
        self,
        file_path: Any,
        reserva: Any,
        ttml_embutida: bool,
        ttml_arquivo: bool,
    ) -> set[str]:
        """Destinos TTML gravados melhor/igual que a reserva."""
        textos: dict[str, list[str]] = {"embutida": [], "arquivo": []}
        caminho = str(file_path or "")
        if ttml_embutida and caminho:
            try:
                if caminho.lower().endswith(".flac"):
                    textos["embutida"].extend(
                        str(v or "") for v in (FLAC(caminho).get("LYRICS_TTML") or [])
                    )
                elif caminho.lower().endswith(".mp3"):
                    textos["embutida"].extend(
                        str(frame.text[0])
                        for frame in ID3(caminho).getall("TXXX")
                        if frame.desc == "LYRICS_TTML" and frame.text
                    )
            except Exception:
                textos["embutida"] = ["<ilegivel>"]
        if ttml_arquivo and caminho:
            try:
                with open(
                    caminho.rsplit(".", 1)[0] + ".ttml",
                    encoding="utf-8",
                    errors="ignore",
                ) as arquivo:
                    textos["arquivo"].append(arquivo.read())
            except OSError:
                pass
        classe_reserva = self._penalidade_candidata(reserva, assumido=False)
        rank_reserva = lyrics_source_rank(
            getattr(reserva, "source", ""),
            bilingual=bool(getattr(reserva, "bilingual", False)),
            translation_kind=getattr(reserva, "translation_kind", "") or "",
        )
        protegidos: set[str] = set()
        for destino_ttml, textos_destino in textos.items():
            for texto in textos_destino:
                if not texto.strip():
                    continue
                try:
                    from qobuz_dl.letras.binilyrics import (
                        parse_ttml,
                        translation_is_automatic,
                    )

                    documento = parse_ttml(texto)
                except Exception:
                    protegidos.add(destino_ttml)  # ilegível: preserva
                    break
                traducoes = [
                    idioma
                    for idioma, valores in (documento.translations or {}).items()
                    if valores
                ]
                # Documento multilíngue: vale a melhor tradução
                # (PT humana pode ser a segunda, após alemão).
                opcoes = [
                    (
                        self._penalidade(
                            idioma,
                            "automatica"
                            if translation_is_automatic(documento, idioma)
                            else "humana",
                            original=str(documento.language or ""),
                        ),
                        "automatica"
                        if translation_is_automatic(documento, idioma)
                        else "humana",
                    )
                    for idioma in traducoes
                ] or [
                    (
                        self._penalidade(
                            "", "nenhuma", original=str(documento.language or "")
                        ),
                        "nenhuma",
                    )
                ]
                classe, tipo = min(opcoes)
                if classe < classe_reserva:
                    protegidos.add(destino_ttml)
                    break
                if classe == classe_reserva:
                    marca = _re.search(r"<!--\s*ultra-core:fonte=(.*?)\s*-->", texto)
                    rank = lyrics_source_rank(
                        marca.group(1).strip() if marca else "",
                        bilingual=bool(traducoes),
                        translation_kind=tipo,
                    )
                    if rank is None or rank_reserva is None or rank <= rank_reserva:
                        protegidos.add(destino_ttml)
                        break
        return protegidos

    def _ttml_destinos_textos(self, file_path: Any, destino: Any) -> dict[str, str]:
        """Texto TTML atual por destino (embutida/arquivo)."""
        try:
            _fp, _embed, _lrc, _dry, save_ttml, destinos = destino
        except (TypeError, ValueError):
            return {}
        caminho = str(file_path or "")
        textos: dict[str, str] = {}
        if caminho and bool(getattr(destinos, "ttml_embutida", False)):
            try:
                if caminho.lower().endswith(".flac"):
                    valores = FLAC(caminho).get("LYRICS_TTML") or []
                    if valores:
                        textos["embutida"] = str(valores[0] or "")
                elif caminho.lower().endswith(".mp3"):
                    for frame in ID3(caminho).getall("TXXX"):
                        if frame.desc == "LYRICS_TTML" and frame.text:
                            textos["embutida"] = str(frame.text[0])
                            break
            except Exception:
                pass
        if caminho and bool(getattr(destinos, "ttml_arquivo", save_ttml)):
            try:
                with open(
                    caminho.rsplit(".", 1)[0] + ".ttml",
                    encoding="utf-8",
                    errors="ignore",
                ) as arquivo:
                    textos["arquivo"] = arquivo.read()
            except OSError:
                pass
        return textos

    def _mesclar_traducoes_ttml(
        self, file_path: Any, destino: Any, antes: dict[str, str]
    ) -> None:
        """Preserva traduções humanas extras do TTML anterior.

        TTML multilíngue (pt automática + de humana) substituído
        pela versão pt humana não pode apagar a de humana: mescla
        as traduções humanas ausentes no novo documento quando as
        chaves de linha alinham.
        """
        if not antes:
            return
        depois = self._ttml_destinos_textos(file_path, destino)
        caminho = str(file_path or "")
        for nome, texto_antes in antes.items():
            texto_depois = depois.get(nome, "")
            if not texto_antes.strip() or not texto_depois.strip():
                continue
            mesclado = _mesclar_ttml_textos(texto_antes, texto_depois)
            if mesclado is None or mesclado == texto_depois:
                continue
            try:
                if nome == "arquivo":
                    from qobuz_dl.downloads.fileio import atomic_write_text

                    atomic_write_text(caminho.rsplit(".", 1)[0] + ".ttml", mesclado)
                elif caminho.lower().endswith(".flac"):
                    audio = FLAC(caminho)
                    audio["LYRICS_TTML"] = [mesclado]
                    audio.save()
                elif caminho.lower().endswith(".mp3"):
                    from mutagen.id3 import TXXX

                    tags = ID3(caminho)
                    tags.delall("TXXX:LYRICS_TTML")
                    tags.add(
                        TXXX(
                            encoding=3,
                            desc="LYRICS_TTML",
                            text=[mesclado],
                        )
                    )
                    tags.save()
            except Exception:
                continue

    def _entregar_letra(self, candidate: Any, result: Any, _tw: Any, _ident: Any, track: Any, limitadas: Any, destino: Any) -> Any:  # fmt: skip
        captura = getattr(self._captura_prefetch(), "atual", None)
        estado = _CASCATA.get() or {}
        if captura is not None:
            captura.update(
                tipo="entrega",
                candidate=candidate,
                result=result,
                ident=_ident,
                track=track,
                limitadas=list(limitadas or []),
                destino=destino,
                reserva_ttml=estado.get("reserva_ttml"),
            )
            return result
        ttml_antes = self._ttml_destinos_textos(destino[0], destino)
        entregue = super()._entregar_letra(
            candidate, result, _tw, _ident, track, limitadas, destino
        )
        reserva_ttml = estado.pop("reserva_ttml", None)
        if reserva_ttml is not None:
            self._completar_ttml_reserva(destino[0], result, reserva_ttml, destino)
        self._mesclar_traducoes_ttml(destino[0], destino, ttml_antes)
        return entregue

    def _avisar_sem_letra(self, result: Any, _tw: Any, _ident: Any, last_error: Any, limitadas: Any) -> Any:  # fmt: skip
        captura = getattr(self._captura_prefetch(), "atual", None)
        if captura is not None:
            captura.update(
                tipo="sem_letra",
                result=result,
                ident=_ident,
                last_error=last_error,
                limitadas=list(limitadas or []),
            )
            # O resultado final carrega o erro, igual ao caminho normal
            # (o aviso em si só sai na entrega, no pós).
            if last_error is not None:
                result["error"] = str(last_error)
            return None
        return super()._avisar_sem_letra(result, _tw, _ident, last_error, limitadas)

    def buscar_letra_prefetch(self, **kwargs: Any) -> Any:
        """Busca a letra sem gravar/imprimir; devolve a captura ou None.

        Mesmos argumentos de `fetch_and_inject` (o `file_path` é só o
        destino futuro). None = pré-busca indisponível nesta versão do
        núcleo; quem chama usa o caminho normal no pós.
        """
        if not (
            hasattr(_nucleo.LyricsEngine, "_entregar_letra")
            and hasattr(_nucleo.LyricsEngine, "_avisar_sem_letra")
        ):  # pragma: no cover - núcleo incompatível
            return None
        captura: dict[str, Any] = {}
        local = self._captura_prefetch()
        anterior = getattr(local, "atual", None)
        local.atual = captura
        try:
            kwargs["quiet"] = True
            kwargs["buffer_output"] = True
            self.fetch_and_inject(**kwargs)
        finally:
            local.atual = anterior
        return captura or None

    def entregar_letra_prefetch(
        self, captura: Any, *, file_path: Any, buffer_output: bool = False
    ) -> Any:
        """Entrega a captura da pré-busca no arquivo final (pós).

        Reproduz as linhas do caminho normal (limite de requisições,
        `Letras: ... via <fonte>`, sem-letra/erro) na ordem da árvore,
        respeitando quiet/Atalho. Devolve o mesmo dict de resultado de
        `fetch_and_inject`.
        """
        linhas: list[Any] = []
        quiet = bool(
            getattr(_ui_padrao.estado, "quiet", False)
            or getattr(_ui_padrao.estado, "atalho", False)
        )

        def _tw(kind: Any, msg: Any) -> None:
            if quiet and kind != "error":
                return
            formatadas = self.terminal.tagged_lines(kind, msg)
            if buffer_output:
                linhas.extend(formatadas)
            else:
                for linha in formatadas:
                    tqdm.write(linha)

        try:
            if captura.get("tipo") == "entrega":
                _fp, embed, save_lrc, _dry, save_ttml, destinos = captura["destino"]
                destino = (file_path, embed, save_lrc, False, save_ttml, destinos)
                ttml_antes = self._ttml_destinos_textos(file_path, destino)
                entregue = super()._entregar_letra(
                    captura["candidate"],
                    captura["result"],
                    _tw,
                    captura["ident"],
                    captura["track"],
                    captura["limitadas"],
                    destino,
                )
                self._completar_ttml_reserva(
                    file_path,
                    captura["result"],
                    captura.get("reserva_ttml"),
                    destino,
                )
                self._mesclar_traducoes_ttml(file_path, destino, ttml_antes)
                return entregue
            result = captura["result"]
            super()._avisar_sem_letra(
                result,
                _tw,
                captura["ident"],
                captura.get("last_error"),
                captura["limitadas"],
            )
            return result
        finally:
            if linhas:
                with self.terminal.print_lock:
                    for linha in linhas:
                        tqdm.write(linha)


class _ModuloShim(_types.ModuleType):
    """Propaga atribuições ao módulo do núcleo.

    Quem faz `lyrics_engine.MIN_PAUSE_DURATION_MS = ...` (scripts
    manuais) ou troca `FLAC`/`ID3` em teste espera afetar o motor; como
    o motor agora vive em `ultra_core.letras.engine`, a atribuição é
    espelhada lá. Os nomes com padrão próprio do qobuz ficam de fora.
    """

    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if nome not in {
            "LyricsEngine",
            "USER_AGENT_PADRAO",
            "ENV_MXM_TRADUCAO",
            "ENV_MXM_ISRC",
        } and hasattr(_nucleo, nome):
            setattr(_nucleo, nome, valor)


_sys.modules[__name__].__class__ = _ModuloShim
