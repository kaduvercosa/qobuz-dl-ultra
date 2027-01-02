# ============================================================================
# retro_tagger.py -- inspecao e atualizacao retroativa de letras na biblioteca.
# Fluxo: localizar IDs/metadados -> consultar Qobuz -> atualizar letras -> relatorio.
# ============================================================================
import asyncio
import collections
import contextvars
import inspect
import logging
import os
import re
import threading
import time
from collections.abc import Mapping
from typing import Any

import mutagen.id3 as id3
from mutagen.flac import FLAC
from mutagen.mp3 import MP3

from qobuz_dl import ui
from qobuz_dl.concurrency import run_bounded
from qobuz_dl.executors import MAX_LYRICS_WORKERS, rodar
from qobuz_dl.letras import lyrics_comment
from qobuz_dl.lyrics_engine import (
    LYRICS_NETWORK_BUDGET,
    RANK_BINILYRICS,
    RANK_PLAIN,
    RANK_QOBUZ_BILINGUAL,
    RANK_QOBUZ_SYNCED,
    LyricsEngine,
    _base_idioma,
    _detectar_idioma,
    _linhas_sem_tempo,
    has_lrc_timestamps,
    lyrics_source_rank,
    pause_marks,
)
from qobuz_dl.provedores_letra import PROVEDORES_DE_LETRA, PROVEDORES_ROTULOS
from qobuz_dl.resilient_http import request_async
from qobuz_dl.settings import MAX_DOWNLOAD_WORKERS, QobuzDLSettings
from qobuz_dl.tags import link_tags
from qobuz_dl.tags.sessao_arquivo import leitura_cacheada_ou_none

logger = logging.getLogger(__name__)

# Teto total por faixa do comando `lyrics`. Uma faixa presa em rede
# vira FALHA e libera o worker; as outras continuam.
_TIMEOUT_FAIXA = 300.0

_TIMEOUT_FAIXA = 300.0  # teto total por faixa, em segundos

# Trava por caminho efetivo do ``.lrc``: ``Faixa.flac`` e ``Faixa.mp3``
# compartilham o MESMO ``Faixa.lrc`` e rodam em workers paralelos. Sem
# coordenar snapshot + gravação + reversão pelo caminho do ``.lrc``, a
# reversão de uma candidata rejeitada pode sobrescrever a tradução que a
# outra faixa acabou de salvar. A trava é por caminho (não global), então
# faixas sem ``.lrc`` compartilhado continuam em paralelo.
_TRAVAS_LRC: dict[str, threading.Lock] = {}
_TRAVAS_LRC_GUARDA = threading.Lock()


def _trava_do_lrc(caminho_audio: str) -> threading.Lock:
    """Trava (única por processo) do ``.lrc`` que ``caminho_audio`` usa."""
    lrc = os.path.splitext(str(caminho_audio))[0] + ".lrc"
    chave = os.path.normcase(os.path.abspath(lrc)).casefold()
    with _TRAVAS_LRC_GUARDA:
        trava = _TRAVAS_LRC.get(chave)
        if trava is None:
            trava = _TRAVAS_LRC[chave] = threading.Lock()
        return trava


def _bool_setting(valor: Any, padrao: bool = False) -> bool:
    if isinstance(valor, str):
        texto = valor.strip().lower()
        if texto in ("true", "1", "yes", "on", "sim"):
            return True
        if texto in ("false", "0", "no", "off", "não", "nao", ""):
            return False
    return padrao if valor is None else bool(valor)


def _layout_traducao(settings: Any) -> str:
    """Layout efetivo: juntas (padrão) ou separadas (opt-in).

    Settings antiga sem o layout cai na compatibilidade do núcleo
    (``lyrics_separate_translation``); layout explícito vence.
    """
    layout = (
        str(getattr(settings, "lyrics_translation_layout", "") or "").strip().lower()
    )
    if layout in ("juntas", "separadas"):
        return layout
    return (
        "separadas"
        if _bool_setting(getattr(settings, "lyrics_separate_translation", False))
        else "juntas"
    )


def _primeiro_tag(tags: Any, *chaves: str) -> str:
    for chave in chaves:
        valores = tags.get(chave) or []
        if valores and str(valores[0]).strip():
            return str(valores[0])
    return ""


def extract_track_id(file_path: str) -> str | None:
    """
    Extrai o ID Qobuz de tags FLAC/MP3 ou do comentario tecnico.

    Da leitura cacheada quando ela parseou (a leitura inicial do
    `lyrics`/`tags` é um parse só por faixa); sem leitura, o
    caminho direto de sempre.
    """
    ext = os.path.splitext(file_path)[1].lower()
    if ext in (".flac", ".mp3"):
        leitura = leitura_cacheada_ou_none(file_path, link_tags.VOCABULARIO)
        if leitura is not None:
            normalizadas = {
                str(chave).upper().replace(" ", "").replace("_", ""): valores
                for chave, valores in leitura.tags.items()
            }
            for tag in ("QOBUZTRACKID", "TRACKID", "QOBUZTRACK"):
                valores = normalizadas.get(tag) or []
                if valores and str(valores[0]).strip():
                    return str(valores[0]).strip()
            for comment in leitura.tags.get("COMMENT", []):
                m = re.search(r"Trk ID:\s*([0-9a-zA-Z]+)", str(comment), re.IGNORECASE)
                if m:
                    return m.group(1).strip()
            return None
    if ext == ".flac":
        try:
            audio_flac = FLAC(file_path)
            for tag in ["QOBUZTRACKID", "QOBUZ TRACK ID", "TRACK_ID", "QOBUZ_TRACK_ID"]:
                val = audio_flac.get(tag)
                if val and str(val[0]).strip():
                    return str(val[0]).strip()
            for comment in audio_flac.get("COMMENT", []):
                m = re.search(r"Trk ID:\s*([0-9a-zA-Z]+)", str(comment), re.IGNORECASE)
                if m:
                    return m.group(1).strip()
        except Exception as e:
            logger.debug(
                f"Falha ao extrair Trk ID do COMMENT (FLAC), tag provavelmente ausente: {e}"
            )

    elif ext == ".mp3":
        try:
            audio_id3 = id3.ID3(file_path)
            for frame in audio_id3.getall("TXXX"):
                desc_clean = frame.desc.upper().replace(" ", "").replace("_", "")
                if desc_clean in ["QOBUZTRACKID", "TRACKID", "QOBUZTRACK"]:
                    if frame.text and str(frame.text[0]).strip():
                        return str(frame.text[0]).strip()
            for frame in audio_id3.getall("COMM"):
                text = str(frame.text[0]) if frame.text else ""
                m = re.search(r"Trk ID:\s*([0-9a-zA-Z]+)", text, re.IGNORECASE)
                if m:
                    return m.group(1).strip()
        except Exception as e:
            logger.debug(
                f"Falha ao extrair Trk ID do frame COMM (MP3), tag provavelmente ausente: {e}"
            )

    return None


def _lyrics_lookup_hints(file_path: Any) -> Any:
    """ISRC, UPC e duração (s) do arquivo: ajudam fontes que identificam a gravação
    exata (BiniLyrics). Qualquer falha de leitura devolve só o que deu."""
    hints: dict[str, str | int] = {}
    leitura = leitura_cacheada_ou_none(file_path, link_tags.VOCABULARIO)
    if leitura is not None:
        isrc = _primeiro_tag(leitura.tags, "ISRC")
        upc = _primeiro_tag(leitura.tags, "UPC", "BARCODE")
        if isrc.strip():
            hints["isrc"] = isrc.strip()
        if upc.strip():
            hints["upc"] = upc.strip()
        if leitura.duracao_s:
            hints["duration"] = int(round(leitura.duracao_s))
        return hints
    try:
        if file_path.lower().endswith(".flac"):
            audio_flac = FLAC(file_path)
            isrc = (audio_flac.get("ISRC") or [""])[0]
            upc = (audio_flac.get("UPC") or audio_flac.get("BARCODE") or [""])[0]
            length = getattr(audio_flac.info, "length", 0)
        else:
            audio_mp3 = MP3(file_path)
            audio_tags = getattr(audio_mp3, "tags", None)
            frame = audio_tags.get("TSRC") if audio_tags is not None else None
            isrc = frame.text[0] if frame is not None and frame.text else ""
            upc = ""
            for chave in ("TXXX:UPC", "TXXX:BARCODE"):
                quadro = audio_tags.get(chave) if audio_tags is not None else None
                if quadro is not None and quadro.text:
                    upc = quadro.text[0]
                    break
            length = getattr(audio_mp3.info, "length", 0)
        if isrc:
            hints["isrc"] = str(isrc).strip()
        if upc:
            hints["upc"] = str(upc).strip()
        if length:
            hints["duration"] = int(round(length))
    except Exception as e:
        logger.debug(f"Falha ao ler ISRC/duração de {file_path}: {e}")
    return hints


_TIMED_LINE_RE = re.compile(r"^\s*\[(\d{2,}):(\d{2})\.(\d{2,3})\](.*)$")


def _has_repeated_timestamp(lrc_text: Any) -> bool:
    """True se dois versos DIFERENTES compartilham o mesmo timestamp -- é
    assim que o formato atual guarda original + tradução."""
    seen: dict[tuple[int, int, str], str] = {}
    for line in (lrc_text or "").splitlines():
        m = _TIMED_LINE_RE.match(line)
        if not m:
            continue
        text = m.group(4).strip()
        if not text:
            continue
        key = (int(m.group(1)), int(m.group(2)), m.group(3).ljust(3, "0")[:3])
        if key in seen and seen[key] != text:
            return True
        seen.setdefault(key, text)
    return False


def _penalidade_hierarquia(
    idioma: Any, tipo: Any, bilingue: bool, alvo: Any, auto_opt_in: bool
) -> int:
    """Hierarquia da tradução: alvo humana 0 > alvo automática
    opt-in 1 > EN humana (reserva) 2 > outra tradução 3 >
    monolíngue 4. Original já no alvo vale 0."""
    alvo_base = _base_idioma(alvo)
    partes = [parte.strip() for parte in str(idioma or "").lower().split("+")]
    original = partes[0] if partes else ""
    traducao = partes[1] if len(partes) > 1 else ""
    tipo = str(tipo or "").strip().lower()
    if not bilingue or tipo in {"", "nenhuma"} and not traducao:
        if not bilingue:
            return 0 if alvo_base and _base_idioma(original) == alvo_base else 4
    base = _base_idioma(traducao)
    if not alvo_base or not base or base == alvo_base:
        if tipo == "automatica":
            return 1 if auto_opt_in else 3
        return 0
    if base == "en" and tipo != "automatica":
        return 2
    return 3


def _idioma_alvo_presente(alvo: str, existentes: set[str]) -> bool:
    """Alvo presente nos idiomas da letra, com equivalência regional.

    ``pt`` é atendido por ``pt-BR`` (e vice-versa), mas subtag de
    escrita explícita é respeitada: ``zh-Hant`` não é atendido por
    ``zh-Hans`` nem por ``zh`` sem escrita.
    """
    if not alvo:
        return False
    partes_alvo = [parte.lower() for parte in alvo.split("-") if parte]
    if not partes_alvo:
        return False
    escrita_alvo = next(
        (parte for parte in partes_alvo[1:] if len(parte) == 4 and parte.isalpha()),
        None,
    )
    for existente in existentes:
        partes = [parte.lower() for parte in existente.split("-") if parte]
        if not partes or partes[0] != partes_alvo[0]:
            continue
        if escrita_alvo is None:
            return True
        escrita_existente = next(
            (parte for parte in partes[1:] if len(parte) == 4 and parte.isalpha()),
            None,
        )
        if escrita_existente == escrita_alvo:
            return True
    return False


def _melhor_traducao_ttml(
    documento: Any, alvo: Any = "pt-BR", auto_opt_in: bool = False
) -> tuple[str, str] | None:
    """Melhor tradução de um TTML multilíngue (idioma, tipo).

    PT humana pode ser a segunda tradução (após alemão): ler só a
    primeira rebaixava o documento e autorizava sobrescrita.
    """
    from qobuz_dl.letras.binilyrics import translation_is_automatic

    original = str(documento.language or "").strip().lower()
    opcoes = []
    for idioma, textos in (documento.translations or {}).items():
        if not textos:
            continue
        tipo = "automatica" if translation_is_automatic(documento, idioma) else "humana"
        opcoes.append(
            (
                _penalidade_hierarquia(
                    f"{original}+{idioma}", tipo, True, alvo, auto_opt_in
                ),
                str(idioma),
                tipo,
            )
        )
    if not opcoes:
        return None
    _classe, idioma, tipo = min(opcoes)
    return idioma, tipo


def inspect_existing_lyrics(
    file_path: str, alvo: Any = "pt-BR", auto_opt_in: bool = False
) -> dict:
    """
    Inspeciona letras embutidas e sidecars .lrc/.ttml/.txt, sem modificar.
    """
    ext = os.path.splitext(file_path)[1].lower()
    base_name = os.path.splitext(file_path)[0]
    lrc_path = f"{base_name}.lrc"
    ttml_path = f"{base_name}.ttml"
    txt_path = f"{base_name}.txt"

    embedded = ""
    embedded_ttml = ""
    campo_traducao = ""
    embedded_lang = None
    embedded_bilingual = False
    embedded_source = None
    comment_source = None
    comment_texts: list = []
    leitura = (
        leitura_cacheada_ou_none(file_path, link_tags.VOCABULARIO)
        if ext in (".flac", ".mp3")
        else None
    )
    if leitura is not None:
        embedded = leitura.letra_texto or ""
        embedded_source = leitura.letra_fonte
        comment_texts = list(leitura.tags.get("COMMENT") or [])
        comment_source = lyrics_comment.source_from_comment(comment_texts)
        lang = _primeiro_tag(leitura.tags, "LYRICS_LANG")
        embedded_lang = lang.strip().lower() or None
        embedded_bilingual = (
            _primeiro_tag(leitura.tags, "LYRICS_BILINGUAL").strip() == "1"
        )
        embedded_ttml = _primeiro_tag(leitura.tags, "LYRICS_TTML")
        campo_traducao = next(
            (
                chave
                for chave, valores in leitura.tags.items()
                if re.fullmatch(r"LYRICS-[A-Z]{2,3}(?:-[A-Z]{4})?", str(chave).upper())
                and any(str(v).strip() for v in valores)
            ),
            "",
        )
    elif ext == ".flac":
        try:
            audio_flac = FLAC(file_path)
            embedded = (
                audio_flac.get("LYRICS", [""])[0]
                or audio_flac.get("UNSYNCEDLYRICS", [""])[0]
            )
            source_vals = audio_flac.get("LYRICS_SOURCE")
            if source_vals:
                embedded_source = str(source_vals[0]).strip() or None
            comment_texts = list(audio_flac.get("COMMENT") or [])
            comment_source = lyrics_comment.source_from_comment(comment_texts)
            lang_vals = audio_flac.get("LYRICS_LANG")
            if lang_vals:
                embedded_lang = str(lang_vals[0]).strip().lower() or None
            bil_vals = audio_flac.get("LYRICS_BILINGUAL")
            if bil_vals:
                embedded_bilingual = str(bil_vals[0]).strip() == "1"
            ttml_vals = audio_flac.get("LYRICS_TTML")
            if ttml_vals:
                embedded_ttml = str(ttml_vals[0])
            tags_flac: Any = audio_flac.tags or {}
            campo_traducao = next(
                (
                    chave.upper()
                    for chave, valores in tags_flac.items()
                    if re.fullmatch(
                        r"LYRICS-[A-Z]{2,3}(?:-[A-Z]{4})?", str(chave).upper()
                    )
                    and any(str(v).strip() for v in valores)
                ),
                "",
            )
        except Exception as e:
            logger.debug(f"Falha ao ler letra/idioma embutidos no FLAC: {e}")
    elif ext == ".mp3":
        try:
            audio_id3 = id3.ID3(file_path)
            for uslt in audio_id3.getall("USLT"):
                if uslt.text:
                    embedded = uslt.text
                    # A fonte da letra fica na descricao do frame USLT.
                    embedded_source = (
                        str(getattr(uslt, "desc", "") or "").strip() or None
                    )
                    break
            for comm in audio_id3.getall("COMM"):
                comment_texts.extend(getattr(comm, "text", None) or [])
            comment_source = lyrics_comment.source_from_comment(comment_texts)
            for txxx in audio_id3.getall("TXXX:LYRICS_LANG"):
                if txxx.text:
                    embedded_lang = str(txxx.text[0]).strip().lower() or None
                    break
            for txxx in audio_id3.getall("TXXX:LYRICS_BILINGUAL"):
                if txxx.text:
                    embedded_bilingual = str(txxx.text[0]).strip() == "1"
                    break
            for txxx in audio_id3.getall("TXXX"):
                desc = str(getattr(txxx, "desc", "") or "").upper()
                if desc == "LYRICS_TTML" and txxx.text:
                    embedded_ttml = str(txxx.text[0])
                elif re.fullmatch(r"LYRICS-[A-Z]{2,3}(?:-[A-Z]{4})?", desc) and any(
                    str(v).strip() for v in txxx.text
                ):
                    campo_traducao = desc
        except Exception as e:
            logger.debug(f"Falha ao ler letra/idioma embutidos no MP3 (USLT/TXXX): {e}")

    file_lyrics = ""
    file_lang = None
    file_source = None
    file_kind = ""
    if os.path.exists(lrc_path):
        try:
            with open(lrc_path, encoding="utf-8", errors="ignore") as f:
                file_lyrics = f.read()
            m = re.search(r"\[la:\s*([a-zA-Z+\-]+)\s*\]", file_lyrics)
            if m:
                file_lang = m.group(1).strip().lower()
            m = re.search(r"\[by:\s*([^\]\n]+?)\s*\]", file_lyrics)
            if m:
                file_source = m.group(1).strip() or None
            if re.search(r"\[tr:\s*autom[aá]tica\s*\]", file_lyrics, re.IGNORECASE):
                file_kind = "automatica"
        except Exception as e:
            logger.debug(f"Falha ao ler arquivo .lrc externo: {e}")
    elif os.path.exists(txt_path) and "Tracklist" not in txt_path:
        try:
            with open(txt_path, encoding="utf-8", errors="ignore") as f:
                file_lyrics = f.read()
        except Exception as e:
            logger.debug(f"Falha ao ler arquivo .txt de letra externo: {e}")

    lyrics_content = (embedded or file_lyrics).strip()
    # Só TTML (embutido ou sidecar) também é letra existente: presença,
    # sincronia, idioma e bilíngue saem do documento, p/ o retroativo
    # não tratar a faixa como vazia e gravar por cima sem comparar.
    ttml_bilingue = False
    ttml_only = False
    tipo_ttml = ""
    if not lyrics_content and (embedded_ttml.strip() or os.path.exists(ttml_path)):
        texto_ttml = embedded_ttml
        if not texto_ttml.strip():
            try:
                with open(ttml_path, encoding="utf-8", errors="ignore") as f:
                    texto_ttml = f.read()
            except OSError:
                texto_ttml = ""
        try:
            from qobuz_dl.letras.binilyrics import parse_ttml, to_line_lrc

            documento = parse_ttml(texto_ttml)
            if any(linha.text and linha.begin is not None for linha in documento.lines):
                ttml_only = True
                lyrics_content = to_line_lrc(documento).strip()
                if not embedded_lang and documento.language:
                    embedded_lang = str(documento.language).strip().lower() or None
                melhor = _melhor_traducao_ttml(documento, alvo, auto_opt_in)
                if melhor:
                    ttml_bilingue = True
                    tipo_ttml = melhor[1]
                    if embedded_lang and "+" not in embedded_lang:
                        embedded_lang = f"{embedded_lang}+{melhor[0].lower()}"
        except Exception as e:
            logger.debug(f"Falha ao ler TTML existente de {file_path}: {e}")
    # Regra absoluta na leitura do existente: sincronizada de
    # qualquer fonte local vence plain embutida; plain fica exposta
    # separadamente p/ upgrade seguro e nunca bloqueia a
    # sincronizada do sidecar/TTML/campo.
    from qobuz_dl.letras.conversao_lrc import ler_letra_gravada, linhas_lrc

    gravada = ler_letra_gravada(file_path) if ext in (".flac", ".mp3") else {}
    principal_gravada = str(gravada.get("principal") or embedded or "")
    campo_texto = str(gravada.get("campo_texto") or "")
    if gravada.get("campo_nome"):
        campo_traducao = str(gravada["campo_nome"])
    if gravada.get("ttml_embutido"):
        embedded_ttml = str(gravada["ttml_embutido"])

    def _ler_sidecar(caminho: str) -> str:
        try:
            with open(caminho, encoding="utf-8", errors="ignore") as f:
                return f.read()
        except OSError:
            return ""

    sidecar_lrc = _ler_sidecar(lrc_path) if os.path.exists(lrc_path) else ""
    sidecar_txt = (
        _ler_sidecar(txt_path)
        if os.path.exists(txt_path) and "Tracklist" not in txt_path
        else ""
    )
    sidecar_ttml = _ler_sidecar(ttml_path) if os.path.exists(ttml_path) else ""
    ttml_texto = embedded_ttml or sidecar_ttml
    ttml_conteudo = ""
    ttml_plain = False
    ttml_idioma = None
    if ttml_texto.strip():
        try:
            from qobuz_dl.letras.binilyrics import parse_ttml, to_line_lrc

            documento_ttml = parse_ttml(ttml_texto)
            if any(
                linha.text and linha.begin is not None for linha in documento_ttml.lines
            ):
                ttml_conteudo = to_line_lrc(documento_ttml).strip()
                traducoes_ttml = [
                    idioma
                    for idioma, textos in (documento_ttml.translations or {}).items()
                    if textos
                ]
                if traducoes_ttml:
                    ttml_bilingue = True
                if documento_ttml.language:
                    ttml_idioma = str(documento_ttml.language).strip().lower()
                    if traducoes_ttml:
                        ttml_idioma = f"{ttml_idioma}+{traducoes_ttml[0].lower()}"
            elif any(linha.text for linha in documento_ttml.lines):
                ttml_plain = True
                ttml_conteudo = "\n".join(
                    str(linha.text) for linha in documento_ttml.lines if linha.text
                )
        except Exception:
            ttml_plain = bool(ttml_texto.strip())
    fontes_sincronizadas = [
        ("embutida", principal_gravada),
        ("sidecar .lrc", sidecar_lrc),
        ("TTML", ttml_conteudo if not ttml_plain else ""),
    ]
    sincronizada = next(
        (texto.strip() for _nome, texto in fontes_sincronizadas if linhas_lrc(texto)),
        "",
    )
    plain_sources: list[str] = []
    if principal_gravada.strip() and not linhas_lrc(principal_gravada):
        plain_sources.append("embutida")
    if gravada.get("unsynced"):
        plain_sources.append("UNSYNCEDLYRICS")
    if campo_texto.strip() and not linhas_lrc(campo_texto):
        plain_sources.append("campo de tradução")
    if sidecar_lrc.strip() and not linhas_lrc(sidecar_lrc):
        plain_sources.append("sidecar .lrc")
    if sidecar_txt.strip() and not linhas_lrc(sidecar_txt):
        plain_sources.append("sidecar .txt")
    if ttml_plain:
        plain_sources.append("TTML")
    plain_content = ""
    for texto_plain in (
        principal_gravada,
        str(gravada.get("unsynced") or ""),
        sidecar_lrc,
        sidecar_txt,
        ttml_conteudo if ttml_plain else "",
    ):
        if texto_plain.strip() and not linhas_lrc(texto_plain):
            plain_content = texto_plain.strip()
            break
    if sincronizada:
        lyrics_content = sincronizada
        ttml_only = bool(
            ttml_conteudo
            and sincronizada == ttml_conteudo.strip()
            and not linhas_lrc(principal_gravada)
            and not linhas_lrc(sidecar_lrc)
        )
        if ttml_only and ttml_idioma and not embedded_lang:
            embedded_lang = ttml_idioma
        if (
            sidecar_lrc.strip()
            and sincronizada == sidecar_lrc.strip()
            and not linhas_lrc(principal_gravada)
        ):
            embedded_lang = file_lang or embedded_lang
    elif plain_content:
        lyrics_content = plain_content
        ttml_only = bool(ttml_plain and plain_content == ttml_conteudo.strip())
    has_lyrics = bool(lyrics_content)
    language = embedded_lang or file_lang
    # Origem da letra ATUAL: campo proprio da tag, depois a linha "Letra:" do
    # COMMENT; para letra que so existe no .lrc, o cabecalho [by:] dele.
    conteudo_embutido = bool(embedded) or (ttml_only and embedded_ttml.strip())
    if not has_lyrics:
        lyrics_source = None
    elif conteudo_embutido:
        lyrics_source = embedded_source or comment_source
    else:
        lyrics_source = file_source

    is_bilingual = False
    if has_lyrics:
        # A tradução não tem mais marcador: ela é reconhecida pela flag
        # LYRICS_BILINGUAL gravada junto da letra, pelo idioma composto
        # ("en+pt"), por dois versos diferentes no mesmo timestamp (formato
        # atual) ou pelo antigo marcador "»" / cabeçalho "--- TRADUÇÃO".
        if (
            ttml_bilingue
            or embedded_bilingual
            or _has_repeated_timestamp(lyrics_content)
            or " » " in lyrics_content
            or re.search(r"\]\s*»\s", lyrics_content)
            or re.search(r"---\s*TRADU[CÇ§][AÃ§]O", lyrics_content, re.IGNORECASE)
        ):
            is_bilingual = True
        elif language and "+" in language:
            is_bilingual = True

    # Idioma pelo texto real, não pelo rótulo gravado: letra em
    # português rotulada EN (LYRICS_LANG/[la:]/TTML do provedor)
    # conta como PT no resumo e nas decisões do retroativo.
    # Bilíngue intercalado não é detectado pelo conjunto (EN+PT de
    # verdade ficaria ambíguo); composto mesma-língua colapsa.
    if has_lyrics and language and "+" in str(language):
        bases = {_base_idioma(parte) for parte in str(language).split("+")}
        bases.discard("")
        if len(bases) == 1:
            language = bases.pop()
    if has_lyrics and not is_bilingual:
        detectado = _detectar_idioma(_linhas_sem_tempo(lyrics_content))
        if detectado and _base_idioma(language) != detectado:
            language = detectado
    # A marca do COMMENT distingue automática de humana: sem ela, o
    # retroativo trataria a automática como humana e nunca trocaria.
    traducao_automatica = bool(
        is_bilingual
        and (
            tipo_ttml == "automatica"
            or any(
                "tradução automática" in str(texto).lower()
                or "traducao automatica" in str(texto).lower()
                for texto in comment_texts
            )
        )
    )

    # Estado por destino (head/.lrc/.ttml, os campos do snapshot):
    # destinos divergentes (embutida es+en, .lrc es+pt humana) não
    # podem ser comparados só pelo idioma embutido -- a candidata
    # que melhora um destino rebaixaria o outro. Bilíngue do .lrc
    # sem marca [tr:] conta humana p/ proteção, como no núcleo.
    def _destino(
        texto: Any,
        idioma: Any,
        fonte: Any,
        bilingue: bool,
        tipo: str,
        *,
        detectar: bool = True,
    ) -> Any:
        if not str(texto or "").strip():
            return None
        if detectar and not bilingue:
            # Tag de idioma errada (diz pt, texto em espanhol) não
            # pode fingir que o destino já está no alvo: o idioma
            # detectado do texto monolíngue manda, como no global.
            detectado = _detectar_idioma(_linhas_sem_tempo(str(texto)))
            if detectado and _base_idioma(idioma) != detectado:
                idioma = detectado
        return {
            "has_lyrics": True,
            "is_bilingual": bilingue,
            "is_synced": has_lrc_timestamps(str(texto)),
            "language": idioma,
            "source": fonte,
            "translation_kind": tipo,
        }

    head_bilingue = bool(
        embedded_bilingual
        or (embedded_lang and "+" in embedded_lang)
        or _has_repeated_timestamp(embedded)
    )
    lrc_bilingue = bool(
        (file_lang and "+" in file_lang) or _has_repeated_timestamp(file_lyrics)
    )
    destinos_letra = {
        "head": _destino(
            embedded or embedded_ttml,
            embedded_lang,
            embedded_source or comment_source,
            head_bilingue or ttml_bilingue,
            tipo_ttml
            if ttml_only and not embedded and tipo_ttml
            else "automatica"
            if traducao_automatica
            else "humana"
            if head_bilingue or ttml_bilingue
            else "",
            detectar=bool(embedded),
        ),
        "lrc": _destino(
            file_lyrics,
            file_lang,
            file_source,
            lrc_bilingue,
            file_kind or ("humana" if lrc_bilingue else ""),
        ),
        "ttml": None,
    }
    if os.path.exists(ttml_path):
        try:
            with open(ttml_path, encoding="utf-8", errors="ignore") as f:
                texto_ttml_sidecar = f.read()
            from qobuz_dl.letras.binilyrics import (
                parse_ttml,
            )

            documento_sidecar = parse_ttml(texto_ttml_sidecar)
            melhor_sidecar = _melhor_traducao_ttml(documento_sidecar, alvo, auto_opt_in)
            idioma_ttml = str(documento_sidecar.language or "").strip().lower()
            if melhor_sidecar and "+" not in idioma_ttml:
                idioma_ttml = f"{idioma_ttml}+{melhor_sidecar[0].lower()}"
            marca_fonte = re.search(
                r"<!--\s*ultra-core:fonte=(.*?)\s*-->", texto_ttml_sidecar
            )
            destinos_letra["ttml"] = _destino(
                texto_ttml_sidecar,
                idioma_ttml or None,
                marca_fonte.group(1).strip() if marca_fonte else None,
                bool(melhor_sidecar),
                melhor_sidecar[1] if melhor_sidecar else "",
                detectar=False,
            )
            if destinos_letra["ttml"] is not None:
                destinos_letra["ttml"]["is_synced"] = any(
                    linha.text and linha.begin is not None
                    for linha in documento_sidecar.lines
                )
        except Exception as e:
            logger.debug(f"Falha ao ler TTML sidecar de {file_path}: {e}")
    return {
        "has_lyrics": has_lyrics,
        "is_bilingual": is_bilingual,
        # Bilíngue só no .lrc (sem COMMENT): tipo desconhecido ("") --
        # o .lrc não guarda a marca; presumir humana pularia a faixa.
        "translation_kind": (
            "automatica"
            if traducao_automatica
            else "humana"
            if is_bilingual and conteudo_embutido
            else ""
        ),
        # True quando a letra ATUAL (embutida ou do .lrc/.txt) tem marcas de
        # tempo [mm:ss.xx], venha ela do Qobuz ou de qualquer outro provedor.
        # E isso, e nao a existencia de um .lrc ao lado do audio, que diz se
        # a letra ja e sincronizada.
        "is_synced": has_lrc_timestamps(lyrics_content),
        # De onde veio a letra atual (Qobuz, BiniLyrics, Musixmatch, LRCLIB);
        # None em arquivos antigos que nao registraram a origem.
        "source": lyrics_source,
        "content": lyrics_content,
        "lrc_exists": os.path.exists(lrc_path),
        "ttml_exists": os.path.exists(ttml_path),
        "ttml_embedded": bool(embedded_ttml.strip()),
        "ttml_only": ttml_only,
        "campo_traducao": campo_traducao,
        "language": language,
        "destinos_letra": destinos_letra,
        # Plain existente separada: nunca é a letra válida, só
        # candidata a upgrade seguro quando sincronizada entra.
        "has_synced": bool(sincronizada),
        "synced_content": sincronizada,
        "has_plain": bool(plain_sources),
        "plain_sources": plain_sources,
        "plain_content": plain_content,
        "unsynced_plain": bool(gravada.get("unsynced")),
        "campo_plain": bool(campo_texto.strip() and not linhas_lrc(campo_texto)),
        "sidecar_plain": bool(
            (sidecar_lrc.strip() and not linhas_lrc(sidecar_lrc))
            or (sidecar_txt.strip() and not linhas_lrc(sidecar_txt))
        ),
        "ttml_plain": ttml_plain,
    }


# Falhas do Qobuz da faixa em processamento: "limite" (429) e "indisponivel"
# (408/425/5xx ou rede) que SOBRARAM depois dos retries de `request_async`. Fica
# num ContextVar para não mudar a assinatura de `fetch_qobuz_lyrics_raw`.
_QOBUZ_FALHAS: contextvars.ContextVar = contextvars.ContextVar(
    "qobuz_lyrics_falhas", default=None
)

# Dedup de rede da execução do `lyrics`: (track_id, idioma) -> tarefa
# compartilhada com (resultado, falhas). Arquivo duplicado (FLAC+MP3
# da mesma faixa, playlist repetida) não repete a consulta -- nem o
# resultado negativo (sem letra) nem a falha (429/indisponível, que é
# reaplicada a quem esperou, para adiar igual). Fora da execução
# (None), cada chamada consulta direto, como antes.
_QOBUZ_CACHE: contextvars.ContextVar = contextvars.ContextVar(
    "qobuz_lyrics_cache", default=None
)


def _registrar_qobuz(chave: str) -> None:
    contador = _QOBUZ_FALHAS.get()
    if contador is not None:
        contador[chave] += 1


def _registrar_falha_http(status: Any) -> None:
    """Anota uma resposta que ficou 429/408/425/5xx mesmo após os retries."""
    if status == 429:
        _registrar_qobuz("limite")
    elif isinstance(status, int) and (status in {408, 425} or status >= 500):
        _registrar_qobuz("indisponivel")


def _erro_de_rede(exc: BaseException) -> bool:
    """Erro de conexão/tempo esgotado (sem importar o httpx aqui)."""
    if isinstance(exc, (asyncio.TimeoutError, OSError)):
        return True
    return any(
        cls.__name__ in {"TransportError", "TimeoutException", "NetworkError"}
        for cls in type(exc).__mro__
    )


async def fetch_qobuz_lyrics_raw(
    client: Any, track_id: Any, language: Any = None
) -> Any:
    """Letra crua do Qobuz, com dedup em voo/negativo na execução.

    Mesma faixa (track_id + idioma) consultada por arquivos
    duplicados em paralelo compartilha UMA consulta; o resultado --
    inclusive None sem letra e as falhas registradas -- vale para
    todos. Sem cache de execução ativo, consulta direto.
    """
    cache = _QOBUZ_CACHE.get()
    if cache is None:
        return await _buscar_qobuz_lyrics_raw(client, track_id, language)
    chave = (str(track_id), language or None)
    tarefa = cache.get(chave)
    if tarefa is None:

        async def _consultar() -> tuple[Any, collections.Counter]:
            falhas: collections.Counter = collections.Counter()
            token = _QOBUZ_FALHAS.set(falhas)
            try:
                resultado = await _buscar_qobuz_lyrics_raw(client, track_id, language)
            finally:
                _QOBUZ_FALHAS.reset(token)
            return resultado, falhas

        tarefa = asyncio.ensure_future(_consultar())
        cache[chave] = tarefa
    resultado, falhas = await asyncio.shield(tarefa)
    contador = _QOBUZ_FALHAS.get()
    if contador is not None:
        for nome, quantidade in falhas.items():
            contador[nome] += quantidade
    return resultado


async def _buscar_qobuz_lyrics_raw(
    client: Any, track_id: Any, language: Any = None
) -> Any:
    """
    Consulta diretamente o endpoint de letras do Qobuz usando assinatura do cliente.
    [FIX] Corrigido de r.status para r.status_code.

    Devolve None quando não há letra OU quando o Qobuz continuou recusando /
    indisponível depois dos retries; só no segundo caso a falha é registrada
    (`_QOBUZ_FALHAS`) e o `lyrics` adia a faixa em vez de decidir sem o Qobuz.
    """
    try:
        params = {"track_id": track_id}
        if language:
            params["language"] = language
        params["request_ts"] = int(time.time())
        params["request_sig"] = client._modern_sig(
            "track/lyricsUrl", params, client.sec
        )

        r = await request_async(
            client.session, "GET", client.base + "track/lyricsUrl", params=params
        )

        if r.status_code != 200:
            _registrar_falha_http(r.status_code)
            return None
        meta = r.json()

        lyrics_url = meta.get("url") or meta.get("lyrics_url")
        if not lyrics_url:
            for k, v in meta.items():
                if "url" in k.lower() and isinstance(v, str):
                    lyrics_url = v
                    break

        if not lyrics_url:
            return None

        resp = await request_async(client.session, "GET", lyrics_url, timeout=12.0)

        if resp.status_code == 200:
            return resp.json()

        _registrar_falha_http(resp.status_code)
        return None

    except Exception as e:
        if _erro_de_rede(e):
            _registrar_qobuz("indisponivel")
        logger.debug(f"Falha ao baixar/assinar JSON de letra: {e}")
        return None


def _lyrics_workers(settings: Any) -> Any:
    """Faixas de letra em paralelo: `max_workers`, no máximo MAX_LYRICS_WORKERS (3).

    Acima disso o Qobuz responde 429 e as faixas ficam ADIADAS, sem baixar o
    tempo total. É o mesmo teto do pool de letras do download.
    """
    try:
        workers = int(getattr(settings, "max_workers", 1))
    except (TypeError, ValueError):
        workers = 1
    return min(MAX_LYRICS_WORKERS, MAX_DOWNLOAD_WORKERS, max(1, workers))


def _collect_audio_files(directory_path: Any) -> Any:
    """Lista (ordenada) os .flac/.mp3 de uma pasta, recursivamente."""
    found = []
    for root, _, files in os.walk(directory_path):
        for f in files:
            if f.lower().endswith((".flac", ".mp3")):
                found.append(os.path.join(root, f))
    found.sort()
    return found


def _artista_do_album(album_artist: Any, track_artist: Any) -> Any:
    """Artista mostrado/pesquisado: o do ÁLBUM (conciso, sem "A, B feat. C").

    Mesma regra do download: sem artista do álbum, ou "Various Artists",
    vale o artista da faixa.
    """
    album_artist = (album_artist or "").strip()
    if not album_artist or album_artist.lower() == "various artists":
        return (track_artist or "").strip() or album_artist
    return album_artist


def _read_basic_tags(file_path: Any, ext: Any) -> Any:
    """Lê (título, artista do álbum, álbum) do arquivo; vazio sem a tag."""
    title, artist, album = "", "", ""
    leitura = (
        leitura_cacheada_ou_none(file_path, link_tags.VOCABULARIO)
        if ext in (".flac", ".mp3")
        else None
    )
    if leitura is not None:
        return (
            _primeiro_tag(leitura.tags, "TITLE"),
            _artista_do_album(
                _primeiro_tag(leitura.tags, "ALBUMARTIST"),
                _primeiro_tag(leitura.tags, "ARTIST"),
            ),
            _primeiro_tag(leitura.tags, "ALBUM"),
        )
    if ext == ".flac":
        try:
            audio_flac = FLAC(file_path)
            title = audio_flac.get("TITLE", [""])[0]
            artist = _artista_do_album(
                audio_flac.get("ALBUMARTIST", [""])[0],
                audio_flac.get("ARTIST", [""])[0],
            )
            album = audio_flac.get("ALBUM", [""])[0]
        except Exception as e:
            logger.debug(f"Falha ao ler tags do FLAC: {e}")
    elif ext == ".mp3":
        try:
            audio_id3 = id3.ID3(file_path)
            title = audio_id3.get("TIT2").text[0] if audio_id3.get("TIT2") else ""
            artist = _artista_do_album(
                audio_id3.get("TPE2").text[0] if audio_id3.get("TPE2") else "",
                audio_id3.get("TPE1").text[0] if audio_id3.get("TPE1") else "",
            )
            album = audio_id3.get("TALB").text[0] if audio_id3.get("TALB") else ""
        except Exception as e:
            logger.debug(f"Falha ao ler tags do MP3: {e}")
    return title, artist, album


# ---------------------------------------------------------------------------
# Saída do comando `lyrics` -- mesmo padrão do `tags`: legenda de cores,
# cabeçalho por álbum, um bloco por faixa com o índice geral [NN/total] e um
# resumo no fim. Cores com significado fixo: verde = letra inserida/alterada,
# amarelo = atenção, cinza = nada a alterar.
# ---------------------------------------------------------------------------
_STATUS_ALTERADOS = ("ATUALIZADO", "UPGRADE", "CORRIGIDO", "PRIORIDADE")

# Texto humano de cada status (a linha "• ..." do bloco da faixa).
_STATUS_TEXTO = {
    "ATUALIZADO": "letra inserida",
    "ATUALIZADO (FALLBACK)": "letra inserida por outro provedor",
    "ATUALIZADO -> BILINGUE": "tradução adicionada (agora bilíngue)",
    "UPGRADE -> SYNC": "texto simples → sincronizada",
    "UPGRADE -> SYNC BILINGUE": "texto simples → sincronizada bilíngue",
    "ATUALIZADO -> PAUSAS": "pausas ♪ ♪ ♪ refeitas",
    "ATUALIZADO -> DERIVADOS": "destinos da letra completados (campo/TTML/sidecar)",
    "CORRIGIDO": "letra trocada pela nativa do Qobuz",
    "CORRIGIDO -> BILINGUE": "letra trocada pela versão bilíngue do Qobuz",
    "PRIORIDADE": "origem trocada por uma de maior prioridade",
    "ADIADO": "Qobuz indisponível; faixa adiada",
    "FALHA": "não foi possível gravar a letra",
    "NÃO ENCONTRADO": "nenhuma letra encontrada",
}

# Linhas do "O que houve em cada faixa" do resumo: (rótulo, status somados, cor).
_RESUMO_STATUS = (
    ("texto simples → sincronizada", ("UPGRADE -> SYNC", "UPGRADE -> SYNC BILINGUE")),
    ("ganharam a tradução (bilíngue)", ("ATUALIZADO -> BILINGUE",)),
    ("pausas ♪ ♪ ♪ refeitas", ("ATUALIZADO -> PAUSAS",)),
    ("destinos da letra completados", ("ATUALIZADO -> DERIVADOS",)),
    ("letras novas inseridas", ("ATUALIZADO",)),
    ("letras novas por outros provedores", ("ATUALIZADO (FALLBACK)",)),
    ("trocadas pela nativa do Qobuz", ("CORRIGIDO", "CORRIGIDO -> BILINGUE")),
    ("origem trocada por prioridade", ("PRIORIDADE",)),
)


def _curto(texto: str, limite: int) -> str:
    texto = str(texto)
    if len(texto) <= limite:
        return texto
    return texto[: max(1, limite - 1)].rstrip() + "…"


def _legenda_lyrics() -> list:
    """Legenda de cores do desenho único (palavra colorida, resto padrão)."""
    return ui.apresentacao().legenda_cores(
        [
            ("verde", "letra inserida ou alterada"),
            ("amarelo", "atenção: letra não encontrada ou falha ao gravar"),
            ("cinza", "nada a alterar"),
            ("vermelho", "erro"),
        ]
    )


def _idioma_exibicao(valor: Any) -> str:
    """Idioma p/ exibição: sem ``unknown``, mesma-língua colapsada.

    ``en+pt`` -> ``EN+PT``; ``pt+pt`` -> ``PT``; ``unknown``/vazio
    -> ``""`` (quem chama diz "idioma não identificado" ou omite).
    """
    partes = [
        parte.strip().lower()
        for parte in str(valor or "").split("+")
        if parte.strip() and parte.strip().lower() != "unknown"
    ]
    if not partes:
        return ""
    if len({_base_idioma(parte) for parte in partes}) == 1:
        return partes[0].upper()
    return "+".join(parte.upper() for parte in partes)


def _descrever_letra(estado: dict) -> str:
    """Resume a letra que o arquivo tem: 'sincronizada · EN+PT · bilíngue'."""
    if not estado.get("has_lyrics"):
        return "sem letra"
    partes = ["sincronizada" if estado.get("is_synced") else "texto simples"]
    idioma = _idioma_exibicao(estado.get("language"))
    if idioma:
        partes.append(idioma)
    else:
        partes.append("idioma não identificado")
    if estado.get("is_bilingual"):
        partes.append(
            "bilíngue (tradução automática)"
            if estado.get("translation_kind") == "automatica"
            else "bilíngue"
        )
    origem = str(estado.get("source") or "").strip()
    partes.append(f"via {origem}" if origem else "origem não registrada")
    if estado.get("campo_traducao"):
        partes.append(f"campo {estado['campo_traducao']}")
    if estado.get("ttml_embedded"):
        partes.append("TTML embutido")
    if estado.get("ttml_exists"):
        partes.append("arquivo .ttml")
    if estado.get("has_plain") and estado.get("is_synced"):
        fontes_plain = ", ".join(estado.get("plain_sources") or [])
        partes.append(
            f"plain duplicada ({fontes_plain}) p/ upgrade seguro"
            if fontes_plain
            else "plain duplicada p/ upgrade seguro"
        )
    elif estado.get("has_plain"):
        partes.append("plain só sobe com sincronizada (nunca é gravada)")
    return " · ".join(partes)


def _descrever_resultado(resultado: Any) -> str:
    """Resume a letra gravada, a partir do retorno de `fetch_and_inject`."""
    if not isinstance(resultado, dict):
        return ""
    partes = []
    if resultado.get("synchronized"):
        partes.append("sincronizada")
    idioma = _idioma_exibicao(resultado.get("language"))
    if idioma:
        partes.append(idioma)
    if resultado.get("bilingual"):
        partes.append(
            "bilíngue (tradução automática)"
            if resultado.get("translation_kind") == "automatica"
            else "bilíngue"
        )
    if resultado.get("source"):
        partes.append(f"via {resultado['source']}")
    if resultado.get("translation_field"):
        partes.append(f"campo {resultado['translation_field']}")
    if resultado.get("embedded_ttml"):
        partes.append("TTML embutido")
    if resultado.get("saved_ttml"):
        partes.append("arquivo .ttml")
    if resultado.get("saved_external"):
        partes.append("arquivo .lrc")
    return " · ".join(partes)


def _corrigir_ttml_derivado(file_path: str, resultado: Any) -> None:
    """TTML recém-derivado de letra PT não nasce ``en``/``pt`` pelado.

    O ``aplicar_derivados_letra`` do núcleo lê o ``LYRICS_LANG``
    gravado (``en`` errado ou ``pt`` sem região) e renderiza esse
    ``xml:lang``. Só o TTML acrescentado agora é corrigido p/
    ``pt-BR`` (raiz, quando a letra existente é PT pelo texto;
    tradução ``pt`` -> ``pt-BR`` sempre); TTML que já existia
    nunca é tocado (preservação do retroativo).
    """
    embutido_novo = bool(getattr(resultado, "ttml_embutido_acrescentado", False))
    arquivo_novo = bool(getattr(resultado, "ttml_acrescentado", False))
    if not embutido_novo and not arquivo_novo:
        return
    estado = inspect_existing_lyrics(file_path)
    idioma = str(estado.get("language") or "").strip().lower()
    raiz_pt = idioma in ("pt", "pt-br")

    def corrigir(texto: str) -> str:
        texto = re.sub(r"xml:lang=([\"'])pt\1", r"xml:lang=\1pt-BR\1", texto)
        tem_traducao = bool(
            re.search(r"<(?:[\w.-]+:)?translations?\b", texto, re.IGNORECASE)
        )
        if raiz_pt and not tem_traducao:
            cabeca, sep, resto = texto.partition("<head>")
            idioma_raiz = re.search(r"xml:lang=([\"'])([^\"']*)\1", cabeca)
            if idioma_raiz and idioma_raiz.group(2).strip().lower() in (
                "en",
                "pt",
                "pt-br",
            ):
                cabeca = re.sub(
                    r"xml:lang=([\"'])[^\"']*\1",
                    r"xml:lang=\1pt-BR\1",
                    cabeca,
                    count=1,
                )
            elif not idioma_raiz:
                cabeca = cabeca.replace("<tt ", '<tt xml:lang="pt-BR" ', 1)
            texto = cabeca + sep + resto
        return texto

    if arquivo_novo:
        caminho_ttml = os.path.splitext(file_path)[0] + ".ttml"
        try:
            with open(caminho_ttml, encoding="utf-8") as f:
                original = f.read()
            corrigido = corrigir(original)
            if corrigido != original:
                with open(caminho_ttml, "w", encoding="utf-8") as f:
                    f.write(corrigido)
        except OSError as exc:
            logger.debug("TTML derivado não corrigido em %s: %s", caminho_ttml, exc)
    if embutido_novo:
        ext = os.path.splitext(file_path)[1].lower()
        try:
            if ext == ".flac":
                audio = FLAC(file_path)
                valores = audio.get("LYRICS_TTML") or []
                if valores:
                    corrigido = corrigir(str(valores[0]))
                    if corrigido != str(valores[0]):
                        audio["LYRICS_TTML"] = [corrigido]
                        audio.save()
            elif ext == ".mp3":
                audio_id3 = id3.ID3(file_path)
                mudou = False
                for txxx in audio_id3.getall("TXXX"):
                    if (
                        str(getattr(txxx, "desc", "") or "").upper() == "LYRICS_TTML"
                        and txxx.text
                    ):
                        corrigido = corrigir(str(txxx.text[0]))
                        if corrigido != str(txxx.text[0]):
                            txxx.text = [corrigido]
                            mudou = True
                if mudou:
                    audio_id3.save()
        except Exception as exc:  # correção nunca derruba o retroativo
            logger.debug(
                "TTML embutido derivado não corrigido em %s: %s", file_path, exc
            )


def _aplicar_derivados_da_letra(
    file_path: str,
    settings: Any,
    *,
    dry_run: bool = False,
    journal: Any = None,
    forcar: bool = False,
) -> tuple[bool, str]:
    """Derivados sob a trava do ``.lrc`` (dry-run roda em cópia).

    ``forcar`` é o ``--force``: migra a representação da tradução
    p/ o layout atual (juntas remove só a duplicata exata do campo;
    separadas separa a principal) preservando alternativa.
    """
    if dry_run:
        return _aplicar_derivados_sem_trava(
            file_path, settings, dry_run=True, journal=journal, forcar=forcar
        )
    with _trava_do_lrc(file_path):
        return _aplicar_derivados_sem_trava(
            file_path, settings, journal=journal, forcar=forcar
        )


def _aplicar_derivados_sem_trava(
    file_path: str,
    settings: Any,
    *,
    dry_run: bool = False,
    journal: Any = None,
    snapshot_intermediario: list[Any] | None = None,
    receipt_out: list[Any] | None = None,
    forcar: bool = False,
) -> tuple[bool, str]:
    """Completa destinos formato x local da letra já gravada, sem rede.

    Conversão local primeiro (``conversao_lrc``): existente
    monolíngue sobe p/ LRC bilíngue intercalada com timestamps
    iguais (Neutron) usando TTML/campo separado/sidecar já gravados,
    e sidecar existente é usado/completado conforme o destino --
    sem tocar destino fora da escolha e sem apagar TTML/campo.
    Depois o ``aplicar_derivados_letra`` do núcleo acrescenta o que
    ainda falta (``LYRICS_TTML``, sidecars e, só nas separadas,
    campo ``LYRICS-<LANG>``). Layout juntas (padrão) não cria campo
    duplicado; separadas (opt-in) é principal só original + campo
    só tradução. Migração entre layouts só com ``forcar``.
    Idempotente; ``dry_run`` aplica numa cópia temporária (com os
    sidecars) e só reporta. Com ``journal``, snapshot/record cobrem
    metadados e sidecars p/ o ``--undo``. Devolve ``(alterou, texto)``.
    """
    if getattr(settings, "lyrics_destino_nenhum", False):
        return False, ""
    aplicar_derivados_letra: Any = None
    try:
        from ultra_core.letras.ttml import (
            aplicar_derivados_letra as _aplicar_derivados_letra,
        )

        aplicar_derivados_letra = _aplicar_derivados_letra
    except Exception:  # núcleo anterior fora da faixa: só conversão local
        aplicar_derivados_letra = None
    formato = getattr(settings, "lyrics_format", None)
    local = getattr(settings, "lyrics_location", None)
    if formato is None and local is None:
        embutir = bool(getattr(settings, "embed_lyrics", True))
        arquivo = bool(getattr(settings, "lrc_files", False))
        formato = "lrc"
        local = "ambos" if embutir and arquivo else "arquivo" if arquivo else "embutida"
        if not embutir and not arquivo:
            return False, ""

    def _texto(resultado: Any) -> str:
        partes = []
        if getattr(resultado, "principal_acrescentada", False):
            partes.append("principal LRC derivada do TTML embutido")
        if getattr(resultado, "campo_acrescentado", False):
            partes.append(f"campo {resultado.campo_traducao}")
        if getattr(resultado, "campo_removido", False):
            partes.append("campo duplicado exato removido (juntas)")
        if getattr(resultado, "principal_atualizada", False):
            partes.append("principal no layout atual")
        if getattr(resultado, "ttml_embutido_acrescentado", False):
            partes.append("TTML embutido (LYRICS_TTML)")
        if getattr(resultado, "lrc_acrescentado", False):
            partes.append("arquivo .lrc")
        if getattr(resultado, "ttml_acrescentado", False):
            partes.append("arquivo .ttml")
        if not partes and getattr(resultado, "comentario_atualizado", False):
            partes.append("COMMENT (slot da letra) atualizado")
        return " + ".join(partes)

    def _aplicar_em(caminho: str) -> tuple[bool, str]:
        from types import SimpleNamespace

        from qobuz_dl.letras.conversao_lrc import (
            _cobertura_textos,
            _gravar_tags_letra,
            converter_letra_existente,
            ler_letra_gravada,
            linhas_lrc,
        )

        caminho_ttml = os.path.splitext(caminho)[0] + ".ttml"
        gravada_antes = ler_letra_gravada(caminho)
        ttml_emb_antes = bool(gravada_antes["ttml_embutido"].strip())
        ttml_arq_antes = (
            os.path.isfile(caminho_ttml) and os.path.getsize(caminho_ttml) > 0
        )
        metadados: dict[str, bool] = {}
        # Núcleo antigo sem only_synced não é chamado p/ derivados;
        # a conversão local cria o campo ausente no lugar dele --
        # só nas separadas (juntas nunca ganha campo duplicado).
        layout = _layout_traducao(settings)
        criar_campo = aplicar_derivados_letra is None and layout == "separadas"
        if aplicar_derivados_letra is not None:
            parametros: Mapping[str, inspect.Parameter]
            try:
                parametros = inspect.signature(aplicar_derivados_letra).parameters
                criar_campo = layout == "separadas" and not (
                    "only_synced_lyrics" in parametros
                    or any(
                        parametro.kind is inspect.Parameter.VAR_KEYWORD
                        for parametro in parametros.values()
                    )
                )
            except (TypeError, ValueError):
                criar_campo = layout == "separadas"
        alterou_conversao, texto_conversao = converter_letra_existente(
            caminho,
            formato=str(formato or "lrc"),
            local=str(local or "embutida"),
            word_sync=_bool_setting(getattr(settings, "lyrics_word_sync", False)),
            idioma_alvo=str(
                getattr(settings, "lyrics_translation_lang", "pt-BR") or ""
            ),
            only_synced=True,  # regra absoluta: false antigo não reabre plain
            metadados=metadados,
            criar_campo_ausente=criar_campo,
            layout=layout,
            forcar=forcar,
        )
        # TTML criado pela conversão local recebe a mesma correção de
        # idioma do derivado do núcleo (PT rotulado en -> pt-BR); o que
        # já existia nunca é tocado.
        ttml_emb_depois = bool(ler_letra_gravada(caminho)["ttml_embutido"].strip())
        ttml_arq_depois = (
            os.path.isfile(caminho_ttml) and os.path.getsize(caminho_ttml) > 0
        )
        if (not ttml_emb_antes and ttml_emb_depois) or (
            not ttml_arq_antes and ttml_arq_depois
        ):
            _corrigir_ttml_derivado(
                caminho,
                SimpleNamespace(
                    ttml_embutido_acrescentado=not ttml_emb_antes and ttml_emb_depois,
                    ttml_acrescentado=not ttml_arq_antes and ttml_arq_depois,
                ),
            )
        if snapshot_intermediario is not None:
            # A conversão local da letra existente é uma alteração pedida
            # pelo usuário e deve sobreviver mesmo se nenhuma fonte oferecer
            # uma tradução aceitável. O núcleo ainda pode acrescentar
            # destinos derivados; o snapshot posterior permite revertê-los
            # sem desfazer esta normalização.
            snapshot_intermediario.append(_snapshot_letra(caminho))
        partes = [texto_conversao] if texto_conversao else []
        alterou = alterou_conversao
        if aplicar_derivados_letra is not None:
            word_sync = _bool_setting(getattr(settings, "lyrics_word_sync", False))
            suporta_only_synced = False
            try:
                parametros = inspect.signature(aplicar_derivados_letra).parameters
                suporta_only_synced = "only_synced_lyrics" in parametros or any(
                    parametro.kind is inspect.Parameter.VAR_KEYWORD
                    for parametro in parametros.values()
                )
                suporta_word_sync = "lyrics_word_sync" in parametros or any(
                    parametro.kind is inspect.Parameter.VAR_KEYWORD
                    for parametro in parametros.values()
                )
            except (TypeError, ValueError):
                parametros = {}
                suporta_word_sync = False
            if not suporta_only_synced:
                # Núcleo antigo sem a restrição copiaria TTML/sidecar
                # plain p/ outro destino: conversão local já fez os
                # destinos escolhidos só com sincronizada.
                partes.append(
                    "núcleo antigo sem only_synced_lyrics; "
                    "derivados só pela conversão local"
                )
            elif word_sync and not suporta_word_sync:
                partes.append(
                    "núcleo antigo sem suporte a lyrics_word_sync; "
                    "conversão local preservada"
                )
            else:
                kwargs_derivados: dict[str, Any] = {
                    "formato": formato,
                    "local": local,
                }
                if suporta_word_sync:
                    kwargs_derivados["lyrics_word_sync"] = word_sync
                if suporta_only_synced:
                    kwargs_derivados["only_synced_lyrics"] = True
                # Layout/forçar só p/ núcleo que conhece (PR123+);
                # núcleo antigo recebe a ponte local já aplicada
                # pela conversão acima, sem erro.
                if "lyrics_separate_translation" in parametros:
                    kwargs_derivados["lyrics_separate_translation"] = (
                        layout == "separadas"
                    )
                elif "campo_traducao_padrao" in parametros:
                    # Núcleo anterior ao #123: o nome legado das
                    # separadas. Sem isto ele derivava o campo
                    # também em juntas, duplicando a tradução.
                    kwargs_derivados["campo_traducao_padrao"] = layout == "separadas"
                if "forcar" in parametros:
                    kwargs_derivados["forcar"] = forcar
                principal_antes_derivados = ler_letra_gravada(caminho)["principal"]
                resultado = aplicar_derivados_letra(caminho, **kwargs_derivados)
                if not ttml_emb_antes or not ttml_arq_antes:
                    _corrigir_ttml_derivado(
                        caminho,
                        SimpleNamespace(
                            ttml_embutido_acrescentado=(
                                not ttml_emb_antes
                                and bool(
                                    getattr(
                                        resultado, "ttml_embutido_acrescentado", False
                                    )
                                )
                            ),
                            ttml_acrescentado=(
                                not ttml_arq_antes
                                and bool(getattr(resultado, "ttml_acrescentado", False))
                            ),
                        ),
                    )
                alterou = alterou or bool(resultado.alterou)
                if (
                    layout == "separadas"
                    and "lyrics_separate_translation" not in parametros
                    and ler_letra_gravada(caminho)["principal"]
                    != principal_antes_derivados
                ):
                    # Só se o núcleo acabou de regravar a principal
                    # juntas; sem escrita dele, existente sem
                    # --force não migra.
                    # Núcleo anterior ao #123 deriva a principal
                    # juntas de novo; a conversão local reaplica
                    # separadas (principal só original, campo só
                    # tradução) sem desfazer sidecar/TTML.
                    _alt, _texto_reconv = converter_letra_existente(
                        caminho,
                        formato=str(formato or "lrc"),
                        local=str(local or "embutida"),
                        word_sync=word_sync,
                        idioma_alvo=str(
                            getattr(settings, "lyrics_translation_lang", "pt-BR") or ""
                        ),
                        layout=layout,
                        forcar=forcar,
                        migrar_layout=True,
                    )
                    alterou = alterou or _alt
                texto_derivados = _texto(resultado)
                if texto_derivados and texto_derivados not in partes:
                    partes.append(texto_derivados)
        # Principal plain bilíngue só sai com substituta sincronizada
        # que cubra todos os versos dela: o derivado do núcleo pode
        # promover o sidecar monolíngue da tradução p/ a embutida e
        # apagar o original plain. Sem cobertura, restaura a plain.
        plain_antes = gravada_antes.get("principal_plain", "")
        if plain_antes.strip():
            final = ler_letra_gravada(caminho)
            cobertura_final = _cobertura_textos(linhas_lrc(final["principal"]))
            plain_linhas = [
                (0, linha.strip())
                for linha in plain_antes.splitlines()
                if linha.strip()
                and not linhas_lrc(linha)
                and not linha.strip()
                .lower()
                .startswith(
                    (
                        "[ti:",
                        "[ar:",
                        "[al:",
                        "[by:",
                        "[la:",
                        "[offset:",
                        "[length:",
                        "[re:",
                        "[ve:",
                        "[lyrics_bilingual:",
                    )
                )
            ]
            if final["principal"] != plain_antes and not all(
                cobertura_final[texto] >= quantidade
                for texto, quantidade in _cobertura_textos(plain_linhas).items()
            ):
                novas: dict[str, str | None] = {"LYRICS": plain_antes}
                if gravada_antes.get("idioma"):
                    novas["LYRICS_LANG"] = gravada_antes["idioma"]
                if gravada_antes.get("bilingue"):
                    novas["LYRICS_BILINGUAL"] = gravada_antes["bilingue"]
                if gravada_antes.get("fonte"):
                    novas["LYRICS_SOURCE"] = gravada_antes["fonte"]
                _gravar_tags_letra(caminho, novas)
        return alterou, " + ".join(partes)

    try:
        if dry_run:
            import shutil
            import tempfile

            with tempfile.TemporaryDirectory(prefix="qdl_derivados_") as pasta:
                copia = os.path.join(pasta, os.path.basename(file_path))
                shutil.copy2(file_path, copia)
                for extensao in (".lrc", ".ttml"):
                    origem = os.path.splitext(file_path)[0] + extensao
                    if os.path.isfile(origem):
                        shutil.copy2(origem, os.path.splitext(copia)[0] + extensao)
                return _aplicar_em(copia)
        # A trava do .lrc já é mantida por quem chama este helper
        # (_aplicar_derivados_da_letra ou _aplicar_derivados_com_snapshots).
        # Reentrar na mesma trava bloqueia para sempre, pois é Lock comum.
        snap = journal.snapshot(file_path) if journal is not None else None
        alterou, texto = _aplicar_em(file_path)
        if journal is not None and snap is not None and alterou:
            registrar = getattr(journal, "record_with_receipt", None)
            if callable(registrar):
                _, receipt = registrar(file_path, snap)
                if receipt_out is not None:
                    receipt_out.append(receipt)
            else:
                journal.record(file_path, snap)
        return alterou, texto
    except Exception as exc:  # derivados nunca derrubam o retroativo
        logger.debug("Derivados da letra falharam em %s: %s", file_path, exc)
        return False, ""


def _restaurar_snapshot_letra(file_path: str, snap: Any) -> None:
    """Restaura áudio/.lrc/.ttml do snapshot, byte a byte, só no que mudou.

    Link simbólico: restaura no arquivo real (no caminho do link
    trocaria o link por cópia e deixaria a letra recusada no alvo).
    O que não mudou não é tocado -- em especial o `.lrc`
    compartilhado com o outro formato da mesma faixa.
    """
    from qobuz_dl import lyrics_journal as _lj
    from qobuz_dl import tags_journal as _tj

    if snap is None:
        return
    if snap.head is not None:
        caminho_real = os.path.realpath(file_path)
        # ID3v2 empilhado: derivados criaram um bloco e a candidata
        # recusada prependeu outro; remover só o primeiro deixava o
        # dos derivados. Repete até o cabeçalho voltar ao snapshot.
        for _ in range(4):
            atual = _tj.read_head(caminho_real)
            if atual is None or atual.mesmo_estado(snap.head):
                break
            _tj._write_with_new_head(
                caminho_real,
                snap.head.data,
                len(atual.data),
                snap.head.rodape,
            )
            if snap.head.data:
                break
    for caminho_sidecar, estado_sidecar in (
        (_lj._lrc_path(file_path), snap.lrc),
        (_lj._ttml_path(file_path), snap.ttml),
    ):
        if estado_sidecar is None:
            continue
        if _lj._read_lrc(caminho_sidecar) != estado_sidecar:
            existia, conteudo = estado_sidecar
            if existia and conteudo is not None:
                _lj._write_bytes_atomic(os.path.realpath(caminho_sidecar), conteudo)
            elif not existia and os.path.exists(caminho_sidecar):
                os.remove(caminho_sidecar)


def _snapshot_letra(file_path: str) -> Any:
    """Snapshot (head/.lrc/.ttml) do estado atual, p/ merge/reversão."""
    from qobuz_dl import lyrics_journal as _lj
    from qobuz_dl import tags_journal as _tj

    return _lj.Snapshot(
        _tj.read_head(file_path),
        _lj._read_lrc(_lj._lrc_path(file_path)),
        _lj._read_lrc(_lj._ttml_path(file_path)),
    )


def _aplicar_derivados_com_snapshots(
    file_path: str, settings: Any, journal: Any = None, forcar: bool = False
) -> tuple[bool, str, Any, Any, Any]:
    """Normalização/derivados + snapshots num job só, sob a trava do .lrc.

    FLAC e MP3 de mesmo nome compartilham o ``.lrc``: snapshot tirado
    fora da trava (ou antes, no fio async) envelhecia enquanto o
    outro formato gravava a tradução humana aceita, e a reversão
    desta faixa repunha o snapshot antigo por cima dela (CI
    py310/313: "ola humana" virava "automatica"). O primeiro snapshot
    é após a normalização local e antes dos derivados do núcleo; assim
    uma candidata recusada não restaura a letra palavra-a-palavra nem
    apaga uma alteração compartilhada.
    """
    with _trava_do_lrc(file_path):
        try:
            snap_pre = _snapshot_letra(file_path)
        except Exception:
            snap_pre = None
        intermediarios: list[Any] = []
        recibos: list[Any] = []
        alterou, texto = _aplicar_derivados_sem_trava(
            file_path,
            settings,
            journal=journal,
            snapshot_intermediario=intermediarios,
            receipt_out=recibos,
            forcar=forcar,
        )
        try:
            snap_pos = _snapshot_letra(file_path)
        except Exception:
            snap_pos = None
    snap_base = intermediarios[0] if intermediarios else snap_pre
    receipt = recibos[0] if recibos else None
    return alterou, texto, snap_base, snap_pos, receipt


def _mesmo_destino(snap_a: Any, snap_b: Any, campo: str) -> bool:
    """Os dois snapshots têm o mesmo estado neste destino?"""
    valor_a, valor_b = getattr(snap_a, campo), getattr(snap_b, campo)
    if campo == "head":
        if valor_a is None or valor_b is None:
            return valor_a is None and valor_b is None
        return bool(valor_a.mesmo_estado(valor_b))
    return valor_a == valor_b


def _snapshot_mesclado(snap_pre: Any, snap_pos: Any, snap_atual: Any) -> Any:
    """Alvo da reversão, destino a destino (head/.lrc/.ttml).

    Destino igual ao pós-derivados: ninguém mexeu depois, volta ao
    pré-derivados (desfaz derivados + candidata recusada). Destino
    diferente do pós-derivados: o outro formato (ou processo)
    gravou algo aceito depois -- preserva o estado de antes do
    motor, desfazendo só a candidata desta faixa. Sem snapshot
    pré/pós, vale o atual (reversão clássica do motor).
    """
    if snap_pre is None or snap_pos is None or snap_atual is None:
        return snap_atual
    from qobuz_dl import lyrics_journal as _lj

    revertidos = _destinos_revertidos(snap_pos, snap_atual)
    return _lj.Snapshot(
        *(
            getattr(snap_pre, campo)
            if campo in revertidos
            else getattr(snap_atual, campo)
            for campo in ("head", "lrc", "ttml")
        )
    )


def _destinos_revertidos(snap_pos: Any, snap_atual: Any) -> set[str]:
    """Destinos que ainda coincidem com os derivados e serão revertidos."""
    if snap_pos is None or snap_atual is None:
        return set()
    return {
        campo
        for campo in ("head", "lrc", "ttml")
        if _mesmo_destino(snap_pos, snap_atual, campo)
    }


def _reverter_derivados_mesclado(file_path: str, snap_pre: Any, snap_pos: Any) -> None:
    """Desfaz os derivados sem apagar o que o outro formato gravou.

    Sob a trava do ``.lrc``: lê o estado atual e restaura o alvo
    mesclado por destino (ver ``_snapshot_mesclado``).
    """
    with _trava_do_lrc(file_path):
        try:
            atual = _snapshot_letra(file_path)
        except Exception:
            atual = None
        _restaurar_snapshot_letra(
            file_path, _snapshot_mesclado(snap_pre, snap_pos, atual)
        )


def _chave_idioma(valor: Any) -> str:
    """Identidade p/ comparar idiomas: base + escrita, sem região.

    ``pt`` == ``pt-BR`` (região não é divergência), mas
    ``zh-Hans`` != ``zh-Hant`` (escrita explícita manda).
    """
    partes = str(valor or "").strip().lower().replace("_", "-").split("-")
    base = _base_idioma(valor)
    if not base:
        return ""
    escrita = next(
        (parte for parte in partes[1:] if len(parte) == 4 and parte.isalpha()), ""
    )
    return f"{base}-{escrita}" if escrita else base


def _idioma_bloco_qobuz(bloco: Any) -> str:
    """Idioma real de um bloco (original/tradução) da resposta Qobuz.

    Mesmo critério da candidata entregue: detecção confiante do
    texto vence o ``lang`` do provedor; região do metadado é
    preservada quando a base confere; sem nenhum, ``""``.
    """
    if not isinstance(bloco, dict):
        return ""
    textos = [
        str(linha.get("line") or "")
        for linha in bloco.get("lines") or []
        if isinstance(linha, dict)
    ]
    meta = str(bloco.get("lang") or "").strip().lower()
    detectado = _detectar_idioma(textos)
    if detectado and detectado == _base_idioma(meta):
        return meta
    return detectado or (meta if _base_idioma(meta) else "")


def _motivo_troca(estado: dict, esperado: str) -> str:
    """Por que a letra atual foi trocada pela do Qobuz (quando NÃO é upgrade)."""
    idioma = str(estado.get("language") or "").strip()
    if not idioma or idioma == "unknown":
        return (
            "Idioma da letra atual não identificado (comum em letras de outros "
            "provedores); trocada pela nativa do Qobuz"
        )
    return (
        f"Idioma da letra atual ({idioma.upper()}) difere do esperado "
        f"({str(esperado).upper()}); trocada pela nativa do Qobuz"
    )


def _rank_letra_atual(estado: dict) -> Any:
    """Prioridade da letra que o arquivo tem hoje.

    None = sem letra ou origem não registrada (arquivo antigo); RANK_PLAIN =
    texto simples (sem marcas de tempo: pior que qualquer sincronizada);
    1 a 5 = Qobuz bilíngue, Qobuz, BiniLyrics, Musixmatch, LRCLIB.
    """
    if not estado.get("has_lyrics"):
        return None
    if not estado.get("is_synced"):
        return RANK_PLAIN
    try:
        return lyrics_source_rank(
            estado.get("source"),
            bilingual=bool(estado.get("is_bilingual")),
            translation_kind=estado.get("translation_kind") or "",
        )
    except TypeError:
        # ultra-core publicado antigo: automática não ganha impulso.
        return lyrics_source_rank(
            estado.get("source"),
            bilingual=bool(estado.get("is_bilingual"))
            and estado.get("translation_kind") != "automatica",
        )


def _decidir_troca(estado: dict, melhor_rank: int, idioma_esperado: str) -> Any:
    """(precisa_trocar, motivo) para uma letra existente.

    `melhor_rank`: a melhor letra que o Qobuz pode dar agora (1 = bilíngue,
    2 = só a original). Motivos: "upgrade" (texto simples -> sincronizada),
    "prioridade" (a atual é de fonte inferior) ou "idioma" (idioma da letra
    atual errado/desconhecido). Letra atual melhor que a disponível nunca é
    trocada.
    """
    rank = _rank_letra_atual(estado)
    if rank == RANK_PLAIN:
        return True, "upgrade"
    if rank is not None:
        if melhor_rank < rank:
            return True, "prioridade"
        if rank < melhor_rank:
            return False, ""
    idioma = estado.get("language")
    bases = tuple(
        _chave_idioma(parte) for parte in str(idioma or "").split("+") if parte
    )
    esperadas = tuple(
        _chave_idioma(parte) for parte in str(idioma_esperado or "").split("+") if parte
    )
    if not bases or not all(bases) or bases != esperadas:
        return True, "idioma"
    return False, ""


def _status_da_troca(
    motivo: Any,
    modo: Any,
    estado: Any,
    esperado: Any,
    melhor: Any,
    orig_lang: Any,
    alvo_up: Any,
) -> tuple:
    """(status, descrição) de uma letra existente trocada pela do Qobuz."""
    bilingue = modo == "bilingue"
    if motivo == "upgrade":
        if bilingue:
            return (
                "UPGRADE -> SYNC BILINGUE",
                "Letra em texto simples substituída por versão sincronizada (Original + Tradução)",
            )
        return (
            "UPGRADE -> SYNC",
            "Letra em texto simples substituída por versão sincronizada do Qobuz",
        )
    origem = str(estado.get("source") or "").strip()
    if motivo == "prioridade":
        if "qobuz" in origem.lower():
            return (
                "ATUALIZADO -> BILINGUE",
                f"Letra sincronizada do Qobuz ganhou a tradução {alvo_up}",
            )
        return (
            "PRIORIDADE",
            f"Letra atual era do {origem} (prioridade {_rank_letra_atual(estado)}); "
            f"o Qobuz{' bilíngue' if bilingue else ''} tem prioridade {melhor}",
        )
    if (
        bilingue
        and not estado.get("is_bilingual")
        and _chave_idioma(estado.get("language")) == _chave_idioma(orig_lang)
    ):
        # Mesma letra no idioma original; só faltava a tradução.
        return (
            "ATUALIZADO -> BILINGUE",
            f"Letra existente ({orig_lang.upper()}) ganhou a tradução {alvo_up} do Qobuz",
        )
    return (
        "CORRIGIDO -> BILINGUE" if bilingue else "CORRIGIDO",
        _motivo_troca(estado, esperado),
    )


def _bloco_faixa(
    rotulo: str,
    nome: str,
    status: str,
    desc: str,
    antes: str,
    depois: str,
    nota_id: str | None,
    largura: int,
    simulado: bool = False,
) -> list:
    """Bloco de uma faixa no desenho único (``bloco_item`` do núcleo)."""
    if status.startswith(_STATUS_ALTERADOS):
        tipo = "alterado"
        prefixo = "Seria alterada" if simulado else "Alterada"
        estado = f"{prefixo} -- {_STATUS_TEXTO.get(status, status.lower())}"
    elif status == "SEM ALTERAÇÃO":
        tipo = "inalterado"
        estado = "Sem alterações"
    elif status == "FALHA":
        tipo = "erro"
        estado = f"Erro -- {_STATUS_TEXTO.get(status, status.lower())}"
    else:
        tipo = "atencao"
        estado = f"Atenção -- {_STATUS_TEXTO.get(status, status.lower())}"

    detalhes: list = [ui.Par("Resultado", estado)]
    if tipo == "alterado":
        detalhes.append(ui.Par("Antes", antes))
        if depois:
            detalhes.append(ui.Par("Agora", depois))
    else:
        detalhes.append(ui.Par("Atual", antes))
    if nota_id:
        detalhes.append(ui.Par("ID", nota_id))
    if desc:
        detalhes.append(ui.Par("Motivo", desc))
    ap = ui.apresentacao()
    return ap.bloco_item(
        ui.BlocoItem(nome, status=tipo, detalhes=detalhes, indice=rotulo)
    )


def _ler_album_e_artista(file_path: str) -> Any:
    """(álbum, artista do álbum) das tags; vazio quando não existem."""
    ext = os.path.splitext(file_path)[1].lower()
    album, artista = "", ""
    leitura = (
        leitura_cacheada_ou_none(file_path, link_tags.VOCABULARIO)
        if ext in (".flac", ".mp3")
        else None
    )
    if leitura is not None:
        return (
            _primeiro_tag(leitura.tags, "ALBUM"),
            _primeiro_tag(leitura.tags, "ALBUMARTIST"),
        )
    try:
        if ext == ".flac":
            audio = FLAC(file_path)
            album = audio.get("ALBUM", [""])[0]
            artista = audio.get("ALBUMARTIST", [""])[0]
        elif ext == ".mp3":
            tags = id3.ID3(file_path)
            album = tags.get("TALB").text[0] if tags.get("TALB") else ""
            artista = tags.get("TPE2").text[0] if tags.get("TPE2") else ""
    except Exception as e:
        logger.debug(f"Falha ao ler álbum/artista do álbum: {e}")
    return str(album or ""), str(artista or "")


def _avisar_modo_refazer(refazer_pausas: bool) -> ui.Par | None:
    """Par de cabeçalho do `lyrics --refazer-pausas` (None nos outros)."""
    if refazer_pausas:
        return ui.Par(
            "Modo",
            "refazer pausas ♪ ♪ ♪ (só letras do Qobuz que já têm o "
            "símbolo; nada mais é inserido nem trocado)",
        )
    return None


def _progresso_do_modo(progress: Any, refazer_pausas: bool) -> Any:
    """`--refazer-pausas` nunca usa o progresso do lyrics normal.

    Ele só confere pausas e não pode marcar como "feito" arquivos que o lyrics
    normal ainda precisa analisar.
    """
    return None if refazer_pausas else progress


def _extras_do_modo(refazer_pausas: bool) -> dict[str, Any]:
    """Argumento extra de `process_retroactive_lyrics_async` ligado ao modo."""
    return {"refazer_pausas": True} if refazer_pausas else {}


async def process_retroactive_lyrics_async(
    directory_path: Any,
    client: Any,
    genius_token: Any = None,
    settings: Any = None,
    *,
    dry_run: bool = False,
    journal: Any = None,
    progress: Any = None,
    refazer_pausas: bool = False,
    force: bool = False,
    limit: Any = None,
) -> Any:
    """
    Varre a biblioteca e decide se cada faixa precisa de letra, traducao ou correcao.

    A saida segue o padrao do comando `tags`: cada faixa ganha um bloco com o
    indice geral [NN/total] (da pra saber quanto falta), os blocos saem sempre
    na ordem dos arquivos (mesmo em modo paralelo) e o resumo vem no final.

    Uma letra so e tratada como "texto simples" quando ela realmente nao tem
    marcas de tempo -- venha de onde vier. Letra ja sincronizada (de qualquer
    provedor) nao e mais confundida com texto simples nem sobrescrita so por
    isso.
    [FIX] Agora fecha a engine no finally e verifica retorno de fetch_and_inject().
    """
    if settings is None:
        settings = QobuzDLSettings()
    progress = _progresso_do_modo(progress, refazer_pausas)

    target_lang = getattr(settings, "lyrics_translation_lang", "pt-BR")
    lyrics_format = getattr(settings, "lyrics_format", "lrc")
    lyrics_location = getattr(settings, "lyrics_location", "embutida")
    if (
        refazer_pausas
        and lyrics_format == "ttml"
        and lyrics_location in ("embutida", "ambos")
    ):
        # Pausa é da letra LRC embutida: refazer grava a principal
        # LRC (e o TTML escolhido), senão ela ficaria intacta. Com
        # local só arquivo, o destino LRC não foi escolhido e o
        # .lrc ao lado não é tocado.
        lyrics_format = "ambos"
    destino_nenhum = bool(getattr(settings, "lyrics_destino_nenhum", False))
    # Derivados da matriz (snapshot/reversão): embutida e arquivo.
    embed_lyrics = bool(getattr(settings, "embed_lyrics", True))
    save_lrc = bool(getattr(settings, "lrc_files", False))
    save_ttml = lyrics_format in ("ttml", "ambos") and lyrics_location in (
        "arquivo",
        "ambos",
    )

    lang_display = (
        target_lang.upper() if target_lang else "ORIGINAL (Sem traducao forcada)"
    )
    if hasattr(settings, "texto_destino_letra"):
        destino = settings.texto_destino_letra()
    elif embed_lyrics and save_lrc:
        destino = "LRC embutida + arquivo .lrc"
    elif embed_lyrics:
        destino = "LRC embutida"
    elif save_lrc:
        destino = "arquivo .lrc"
    else:
        destino = "nada (embutida e arquivo desligados)"
    n_workers = _lyrics_workers(settings)

    # Cabeçalho no desenho único: painel com conteúdo + legenda.
    ap = ui.apresentacao()
    pares = [
        ui.Par("Pasta", directory_path),
        ui.Par("Idioma alvo", lang_display),
        ui.Par("Gravação", destino),
    ]
    so_estas = tuple(getattr(settings, "lyrics_providers", ()) or ())
    if so_estas:
        pares.append(
            ui.Par(
                "Provedor",
                "só "
                + ", ".join(PROVEDORES_ROTULOS.get(n, n) for n in so_estas)
                + " (--provedor); as outras fontes não serão consultadas",
            )
        )
    else:
        # Cascata real do núcleo, na ordem: o painel não promete uma
        # prioridade curta que o motor não segue.
        pares.append(
            ui.Par(
                "Prioridade",
                " > ".join(PROVEDORES_ROTULOS.get(n, n) for n in PROVEDORES_DE_LETRA),
            )
        )
    pares.append(
        ui.Par(
            "Sincronia",
            "só letra sincronizada (regra absoluta; plain nunca entra)",
        )
    )
    if getattr(settings, "lyrics_auto_translation", False):
        pares.append(
            ui.Par(
                "Tradução automática",
                "Google, só sem tradução humana (linhas enviadas ao Google)",
                tom_rotulo="amarelo",
            )
        )
    pares.append(
        ui.Par(
            "Paralelismo",
            f"{n_workers} faixas por vez" if n_workers > 1 else "1 faixa por vez",
        )
    )
    modo_refazer = _avisar_modo_refazer(refazer_pausas)
    if modo_refazer is not None:
        pares.append(modo_refazer)
    if force and not refazer_pausas:
        pares.append(
            ui.Par(
                "Forçado",
                "letras já existentes serão substituídas (--force)",
                tom_rotulo="amarelo",
            )
        )
    if dry_run:
        pares.append(
            ui.Par(
                "Simulação",
                "nada será gravado (nem letra, nem .lrc, nem progresso); "
                "as fontes de letra são consultadas normalmente",
                tom_rotulo="amarelo",
            )
        )
    # Um respiro antes do painel (a linha anterior é o login/status):
    # painel com exatamente um espaço antes e um depois, sem colar.
    ui.emit("")
    ap.emitir(ap.painel("LETRAS RETROATIVAS", pares=pares), _legenda_lyrics())

    # Simulação não grava nada -- nem no diário que aprende: motor
    # com diário só de memória (False), nunca o persistente. Só
    # passa o argumento a quem o aceita (motor real; dublês antigos
    # de teste sem o parâmetro seguem como sempre).
    _kwargs_engine: dict = {"genius_token": genius_token, "settings": settings}
    if dry_run:
        import inspect as _inspect

        if "diario_erros" in _inspect.signature(LyricsEngine.__init__).parameters:
            _kwargs_engine["diario_erros"] = False
    engine = LyricsEngine(**_kwargs_engine)
    # Dedup de rede desta execução (ver _QOBUZ_CACHE): tarefas das
    # faixas herdam o contexto e compartilham o mesmo dicionário.
    token_cache_qobuz = _QOBUZ_CACHE.set({})

    try:
        # Reune primeiro todos os arquivos para ordenar o processamento e calcular
        # o total.
        # Varredura e leitura de tags rodam em thread: com o loop parado, o
        # cliente HTTP do Qobuz não conseguia nem manter a conexão viva.
        files_to_check = await rodar("scan", _collect_audio_files, directory_path)
        pulados = 0
        if progress is not None and progress.skipping:
            files_to_check, pulados = await rodar(
                "scan", progress.filter_pending, files_to_check
            )
        if limit and int(limit) > 0:
            files_to_check = files_to_check[: int(limit)]
        total = len(files_to_check)

        # Contadores usados no resumo final; cada caminho de decisao incrementa um deles.
        stats = {
            "total": total,
            "updated_new_original": 0,
            "updated_new_pt": 0,
            "updated_to_bilingual": 0,
            "updated_bilingual_direct": 0,
            "updated_fallback": 0,
            "unchanged_already_bilingual": 0,
            "unchanged_already_pt": 0,
            "unchanged_no_trans_yet": 0,
            "not_found": 0,
            "corrected_wrong_language": 0,
            "upgraded_to_sync": 0,
            "priority_swaps": 0,
            "deferred": 0,
            "updated_pausas": 0,
            "unchanged_pausas": 0,
            "updated_derivados": 0,
            "derivados_sem_troca": 0,
        }
        # Quantas faixas terminaram em cada status (alimenta o resumo final).
        status_counts: collections.Counter = collections.Counter()

        if not files_to_check:
            ui.emit("")
            if pulados:
                ap.emitir(
                    ap.conclusao(
                        f"Nada a fazer: os {pulados} arquivo(s) já estavam "
                        "em dia. Rode sem --resume/--incremental para "
                        "refazer tudo."
                    )
                )
                if progress is not None and not dry_run:
                    await rodar("escrita", progress.finish)
            else:
                ap.emitir(
                    ap.conclusao(
                        "Nenhum arquivo .flac/.mp3 encontrado na pasta.",
                        status="atencao",
                    )
                )
            return stats

        nota_pulados = f" ({pulados} já em dia, pulados)" if pulados else ""
        ui.emit("")
        ap.emitir(ap.texto(f"{total} arquivo(s) para verificar{nota_pulados}."))

        largura = ui.report_width()
        digitos = len(str(total))
        por_pasta = collections.Counter(os.path.dirname(f) for f in files_to_check)

        async def _registrar_progresso(file_path: Any, status: Any) -> None:
            """Anota o resultado da faixa (base do --resume/--incremental)."""
            if progress is not None and not dry_run:
                await rodar("escrita", progress.record, file_path, status)

        async def _refazer_pausas_da_faixa(
            *,
            rotulo: str,
            display_name: str,
            file_path: str,
            lyrics_state: dict,
            pausas_atuais: list,
            antes: str,
            nota_id: Any,
            track_id_is_trusted: bool,
            qobuz_orig_json: Any,
            qobuz_trans_block: Any,
            injetar: Any,
            obter_resultado: Any,
        ) -> Any:
            """Modo `--refazer-pausas`: regrava só se as pausas realmente mudam.

            Gera a letra do Qobuz como o download geraria hoje e compara os
            tempos dos `♪ ♪ ♪` com os do arquivo. Iguais: não toca em nada.
            Diferentes: regrava (com o mesmo tipo de letra: original ou
            bilíngue), respeitando --dry-run e o registro para --undo.
            """
            status, desc = "SEM ALTERAÇÃO", ""
            orig_block = (
                (qobuz_orig_json.get("original") or {})
                if isinstance(qobuz_orig_json, dict)
                else {}
            )
            orig_lines = orig_block.get("lines") or []
            orig_lang = _idioma_bloco_qobuz(orig_block)
            qobuz_sync = any(ln.get("start") is not None for ln in orig_lines)

            if not track_id_is_trusted:
                desc = "Track ID veio de busca (não confiável): pulado por segurança"
            elif not qobuz_sync:
                desc = (
                    "O Qobuz não tem letra sincronizada para esta faixa hoje; "
                    "nada alterado"
                )
            else:
                novas = pause_marks(engine._qobuz_lines_to_lrc(orig_lines))
                if novas == pausas_atuais:
                    desc = f"Pausas já corretas ({len(pausas_atuais)})"
                else:
                    # Mesmo tipo de letra que o Qobuz entrega hoje? (original
                    # ou bilíngue). Se mudou, quem decide é o lyrics normal.
                    trans_sync = isinstance(qobuz_trans_block, dict) and any(
                        ln.get("start") is not None
                        for ln in (qobuz_trans_block.get("lines") or [])
                    )
                    pede_traducao = bool(
                        target_lang
                        and _chave_idioma(orig_lang) != _chave_idioma(target_lang)
                        and trans_sync
                    )
                    if pede_traducao != bool(lyrics_state.get("is_bilingual")):
                        desc = (
                            "O Qobuz hoje entrega outro tipo de letra (tradução "
                            "nova ou removida); rode o lyrics sem --refazer-pausas"
                        )
                    else:
                        res = await injetar(
                            qobuz_orig_json,
                            qobuz_trans_block if pede_traducao else None,
                        )
                        if res.get("success"):
                            stats["updated_pausas"] += 1
                            status = "ATUALIZADO -> PAUSAS"
                            desc = (
                                f"Pausas ♪ ♪ ♪ refeitas: "
                                f"{len(pausas_atuais)} → {len(novas)}"
                            )
                        else:
                            stats["not_found"] += 1
                            status, desc = "FALHA", "Falha ao refazer as pausas (Qobuz)"

            if status == "SEM ALTERAÇÃO":
                stats["unchanged_pausas"] += 1
            await _registrar_progresso(file_path, status)
            status_counts[status] += 1
            depois = (
                _descrever_resultado(obter_resultado())
                if status.startswith(_STATUS_ALTERADOS)
                else ""
            )
            return _bloco_faixa(
                rotulo,
                display_name,
                status,
                desc,
                antes,
                depois,
                nota_id,
                largura,
                simulado=dry_run,
            )

        async def _processar_arquivo(index: Any, file_path: Any) -> Any:
            """Decide e aplica a letra de UM arquivo; devolve as linhas do bloco."""
            rotulo = f"[{index:0{digitos}d}/{total}]"
            file_name = os.path.basename(file_path)
            ext = os.path.splitext(file_path)[1].lower()

            # Leitura inicial combinada num job só do pool de scan: tags
            # básicas, hints, letra existente e ID (antes eram quatro hops
            # ao executor padrão, um atrás do outro, por arquivo).
            (
                (title, artist, album),
                lookup_hints,
                lyrics_state,
                track_id,
            ) = await rodar(
                "scan",
                lambda caminho, extensao: (
                    _read_basic_tags(caminho, extensao),
                    _lyrics_lookup_hints(caminho),
                    inspect_existing_lyrics(
                        caminho,
                        target_lang,
                        bool(getattr(settings, "lyrics_auto_translation", False)),
                    ),
                    extract_track_id(caminho),
                ),
                file_path,
                ext,
            )

            if not title:
                title = os.path.splitext(file_name)[0]

            # Primeiro inspeciona o arquivo localmente. Faixas que ja possuem
            # letra sincronizada do Qobuz no idioma-alvo nao precisam de busca
            # textual, consulta de letra nem consulta de traducao.
            has_lyrics = lyrics_state["has_lyrics"]
            is_bilingual = lyrics_state["is_bilingual"]
            existing_lang = str(lyrics_state.get("language") or "").lower()
            antes = _descrever_letra(lyrics_state)
            display_name = f"{artist} - {title}" if artist else title

            # Destinos formato x local da letra já gravada: completa
            # sem rede o que falta (campo/TTML/sidecar), sem apagar
            # nada. --force/--refazer-pausas têm fluxo próprio.
            derivados_alterou, derivados_texto = False, ""
            # Snapshot após normalização local e antes dos derivados do
            # núcleo: se nenhuma tradução for aceita, removemos só os
            # destinos derivados da tentativa e preservamos a letra
            # existente já normalizada.
            snap_pre_derivados = None
            snap_pos_derivados = None
            recibo_derivados = None
            if (
                not refazer_pausas
                and not force
                and has_lyrics
                and lyrics_state.get("is_synced")
            ):
                if dry_run:
                    derivados_alterou, derivados_texto = await rodar(
                        "escrita",
                        _aplicar_derivados_da_letra,
                        file_path,
                        settings,
                        dry_run=True,
                        journal=None,
                    )
                else:
                    # Pré/derivados/pós num job só sob a trava do
                    # .lrc: snapshot fora dela envelhecia com o
                    # outro formato gravando no mesmo sidecar.
                    (
                        derivados_alterou,
                        derivados_texto,
                        snap_pre_derivados,
                        snap_pos_derivados,
                        recibo_derivados,
                    ) = await rodar(
                        "escrita",
                        _aplicar_derivados_com_snapshots,
                        file_path,
                        settings,
                        journal,
                    )

            if derivados_alterou and not dry_run:
                # A conversão local pode ter subido a existente p/
                # bilíngue: as decisões abaixo leem o estado novo,
                # não o de antes (senão buscaria/trocaria à toa).
                lyrics_state = await rodar(
                    "scan",
                    inspect_existing_lyrics,
                    file_path,
                    target_lang,
                    bool(getattr(settings, "lyrics_auto_translation", False)),
                )
                has_lyrics = lyrics_state["has_lyrics"]
                is_bilingual = lyrics_state["is_bilingual"]
                existing_lang = str(lyrics_state.get("language") or "").lower()

            idioma_existente = {
                parte.strip() for parte in existing_lang.split("+") if parte.strip()
            }
            rank_existente = _rank_letra_atual(lyrics_state)
            fonte_qobuz = rank_existente in {
                RANK_QOBUZ_SYNCED,
                RANK_QOBUZ_BILINGUAL,
            }
            # Idioma-base com escrita respeitada: pt-BR já contém pt,
            # mas zh-Hans não atende pedido zh-Hant.
            idioma_alvo_presente = _idioma_alvo_presente(
                target_lang or "", idioma_existente
            )

            pausas_atuais = pause_marks(lyrics_state.get("content"))
            if refazer_pausas:
                # Filtro local, sem rede: só entra quem tem letra do Qobuz que
                # já traz o símbolo. Letra de outro provedor ou sem pausas fica.
                motivo_fora = None
                if not has_lyrics:
                    motivo_fora = "Arquivo sem letra: nada a refazer"
                elif not pausas_atuais:
                    motivo_fora = "A letra não tem ♪ ♪ ♪: nada a refazer"
                elif rank_existente is not None and rank_existente >= RANK_BINILYRICS:
                    motivo_fora = (
                        f"Letra de {lyrics_state.get('source') or 'outro provedor'}: "
                        "só letras do Qobuz são refeitas"
                    )
                if motivo_fora:
                    stats["unchanged_pausas"] += 1
                    status_counts["SEM ALTERAÇÃO"] += 1
                    await _registrar_progresso(file_path, "SEM ALTERAÇÃO")
                    return _bloco_faixa(
                        rotulo,
                        display_name,
                        "SEM ALTERAÇÃO",
                        motivo_fora,
                        antes,
                        "",
                        None,
                        largura,
                    )

            if (
                not refazer_pausas
                and not force
                and has_lyrics
                and lyrics_state.get("is_synced")
                and fonte_qobuz
                and idioma_alvo_presente
                and (
                    not lyrics_state.get("is_bilingual")
                    or lyrics_state.get("translation_kind") == "humana"
                )
            ):
                if derivados_alterou:
                    stats["updated_derivados"] += 1
                    status_derivados = "ATUALIZADO -> DERIVADOS"
                    desc_derivados = "Destinos da letra completados sem rede: " + (
                        derivados_texto or "campo/TTML/sidecar"
                    )
                else:
                    stats["unchanged_already_pt"] += 1
                    status_derivados = "SEM ALTERAÇÃO"
                    desc_derivados = (
                        f"Letra sincronizada do Qobuz já contém {target_lang.upper()}; "
                        "nenhuma consulta externa necessária"
                    )
                status_counts[status_derivados] += 1
                await _registrar_progresso(file_path, status_derivados)
                return _bloco_faixa(
                    rotulo,
                    display_name,
                    status_derivados,
                    desc_derivados,
                    antes,
                    derivados_texto if derivados_alterou else "",
                    None,
                    largura,
                    simulado=dry_run,
                )

            # Só TTML, sincronizado e com os destinos TTML pedidos já
            # presentes: é a letra existente (inclusive ajustada à mão);
            # sem --force, não busca nem grava por cima. Exceção:
            # tradução automática no alvo num destino pedido ainda
            # busca a humana (não encerra como completa).
            _destinos_estado = lyrics_state.get("destinos_letra") or {}
            _pedidos = []
            if lyrics_location in ("ambos", "embutida"):
                _pedidos.append(_destinos_estado.get("head"))
            if lyrics_location in ("ambos", "arquivo"):
                _pedidos.append(_destinos_estado.get("ttml"))
            _automatica_no_alvo = bool(
                target_lang
                and any(
                    isinstance(destino, dict)
                    and destino.get("translation_kind") == "automatica"
                    and _idioma_alvo_presente(
                        target_lang,
                        {
                            parte.strip()
                            for parte in str(destino.get("language") or "").split("+")
                            if parte.strip()
                        },
                    )
                    for destino in _pedidos
                )
            )
            if (
                not refazer_pausas
                and not force
                and lyrics_state.get("ttml_only")
                and lyrics_state.get("is_synced")
                and lyrics_format == "ttml"
                and not destino_nenhum
                and not (
                    getattr(settings, "lyrics_auto_translation", False)
                    and target_lang
                    and not idioma_alvo_presente
                )
                and not _automatica_no_alvo
                and (
                    lyrics_location == "ambos"
                    and lyrics_state.get("ttml_embedded")
                    and lyrics_state.get("ttml_exists")
                    or lyrics_location == "embutida"
                    and lyrics_state.get("ttml_embedded")
                    or lyrics_location == "arquivo"
                    and lyrics_state.get("ttml_exists")
                )
            ):
                if derivados_alterou:
                    stats["updated_derivados"] += 1
                    status_ttml = "ATUALIZADO -> DERIVADOS"
                    desc_ttml = "Destinos da letra completados sem rede: " + (
                        derivados_texto or "campo/TTML/sidecar"
                    )
                else:
                    stats["unchanged_already_pt"] += 1
                    status_ttml = "SEM ALTERAÇÃO"
                    desc_ttml = (
                        "Letra TTML sincronizada já presente nos destinos "
                        "pedidos; nenhuma consulta externa necessária"
                    )
                status_counts[status_ttml] += 1
                await _registrar_progresso(file_path, status_ttml)
                return _bloco_faixa(
                    rotulo,
                    display_name,
                    status_ttml,
                    desc_ttml,
                    antes,
                    derivados_texto if derivados_alterou else "",
                    None,
                    largura,
                    simulado=dry_run,
                )

            # IDs gravados pelo downloader sao confiaveis; busca textual e usada
            # apenas como fallback. So faz a busca depois de descartar os casos
            # que ja estao corretos localmente.
            track_id_is_trusted = bool(track_id)

            # Match textual de seguranca: evita abortar quando arquivos antigos nao possuem Qobuz ID.
            # [FIX] Agora valida tambem o artista para evitar associar faixas erradas.
            if not track_id and client:
                try:
                    search_query = f"{artist} {title}".strip()
                    res = await client.search_tracks(search_query, limit=5)
                    items = res.get("tracks", {}).get("items", [])

                    def normalize_text(value: Any) -> Any:
                        """Normalize text for comparison (remove accents, lowercase, etc.)."""
                        return re.sub(r"[^a-z0-9]", "", str(value).lower())

                    target_title = normalize_text(title)
                    target_artist = normalize_text(artist)

                    for item in items:
                        item_title = normalize_text(str(item.get("title", "")))
                        item_artist = normalize_text(
                            str(item.get("performer", {}).get("name", ""))
                        )

                        title_matches = (
                            target_title in item_title or item_title in target_title
                        )
                        artist_matches = (
                            not target_artist
                            or target_artist in item_artist
                            or item_artist in target_artist
                        )

                        if title_matches and artist_matches:
                            track_id = str(item.get("id"))
                            break
                except Exception as e:
                    logger.debug(f"Falha ao casar faixa por busca textual: {e}")

            # Aviso so quando o ID nao veio das tags (o caso normal fica quieto).
            if track_id_is_trusted:
                nota_id = None
            elif track_id:
                nota_id = (
                    f"Track ID: {track_id} (achado por busca textual; não é "
                    "confiável, então só insere letra nova)"
                )
            else:
                nota_id = "sem Track ID (nas tags nem na busca do Qobuz)"

            # Mantem original e traducao separados para decidir com seguranca o tipo
            # de atualizacao.
            qobuz_orig_json = None
            qobuz_trans_block = None

            # Falhas do Qobuz DESTA faixa (limite/indisponibilidade que sobraram
            # depois dos retries): sem a resposta dele não dá para decidir pela
            # prioridade.
            falhas_qobuz: collections.Counter = collections.Counter()
            token_falhas = _QOBUZ_FALHAS.set(falhas_qobuz)
            try:
                if client and track_id:
                    qobuz_orig_json = await fetch_qobuz_lyrics_raw(
                        client, track_id, language=None
                    )

                    # A traducao so e consultada quando a original sincronizada
                    # existe e esta em outro idioma. Se a original ja e PT, pedir
                    # "translation=PT" e uma requisicao redundante.
                    orig_block = (
                        qobuz_orig_json.get("original", {}) or {}
                        if isinstance(qobuz_orig_json, dict)
                        else {}
                    )
                    orig_lang = _idioma_bloco_qobuz(orig_block)
                    orig_sync = any(
                        line.get("start") is not None
                        for line in (orig_block.get("lines") or [])
                    )
                    if (
                        target_lang
                        and orig_sync
                        and _chave_idioma(orig_lang) != _chave_idioma(target_lang)
                    ):
                        trans_full = await fetch_qobuz_lyrics_raw(
                            client, track_id, language=target_lang
                        )
                        if isinstance(trans_full, dict):
                            qobuz_trans_block = trans_full.get("translation")
            finally:
                _QOBUZ_FALHAS.reset(token_falhas)

            if falhas_qobuz["limite"] or falhas_qobuz["indisponivel"]:
                if snap_pre_derivados is not None and derivados_alterou:
                    await rodar(
                        "escrita",
                        _reverter_derivados_mesclado,
                        file_path,
                        snap_pre_derivados,
                        snap_pos_derivados,
                    )
                # Não mexe no arquivo: gravar agora uma letra de fonte inferior
                # (ou trocar uma letra boa) só porque o Qobuz não respondeu.
                stats["deferred"] += 1
                status_counts["ADIADO"] += 1
                await _registrar_progresso(file_path, "ADIADO")
                motivo_falha = (
                    "recusou a consulta por limite de requisições"
                    if falhas_qobuz["limite"]
                    else "ficou indisponível"
                )
                return _bloco_faixa(
                    rotulo,
                    display_name,
                    "ADIADO",
                    f"O Qobuz {motivo_falha} mesmo após as novas tentativas; a "
                    "faixa não foi alterada. Rode o lyrics de novo mais tarde "
                    "(ou use menos --max-workers).",
                    antes,
                    "",
                    nota_id,
                    largura,
                )

            resultado: dict = {}

            async def _injetar(
                orig: Any,
                trans: Any,
                melhor_que: Any = None,
                humana_garantida: bool = False,
                exigir_traducao: bool = False,
                rank_maximo: Any = None,
            ) -> Any:
                """Grava a letra (em thread) e guarda o retorno para o bloco.

                `melhor_que`: so aceita fontes de prioridade melhor que esta.
                Aceitação na MESMA chamada que grava: automática gravada só
                sai por tradução humana (sem --force) e caminho aberto só
                pelo opt-in só grava com tradução no idioma alvo; candidata
                recusada restaura áudio/.lrc do snapshot. Vale igual no
                --dry-run (só não grava).
                """
                nonlocal resultado, derivados_alterou
                if destino_nenhum:
                    resultado = {"success": False}
                    return resultado
                extra: dict = {"dry_run": True} if dry_run else {}
                diario = None if dry_run else journal
                exigir_humana = (
                    not force
                    and not humana_garantida
                    and lyrics_state.get("translation_kind") == "automatica"
                )
                # Destinos que esta gravação pode tocar, com o estado
                # de cada um: comparar só pelo idioma embutido fazia
                # a PT automática (melhora a embutida es+en) sobrescrever
                # o .lrc es+pt humano. Destino rebaixado pela candidata
                # é restaurado do snapshot; o melhorado fica.
                destinos_escritos = [
                    campo
                    for campo, ativo in (
                        ("head", embed_lyrics),
                        ("lrc", save_lrc),
                        ("ttml", save_ttml),
                    )
                    if ativo
                ]
                estados_destino = lyrics_state.get("destinos_letra") or {}
                proteger_destinos = (
                    sum(
                        1
                        for campo in destinos_escritos
                        if (estados_destino.get(campo) or {}).get("has_lyrics")
                    )
                    >= 2
                )
                destinos_rebaixados: set[str] = set()

                def _aceita(res: Any, suporta_tipo: bool) -> bool:
                    nonlocal destinos_rebaixados
                    destinos_rebaixados = set()
                    if not res.get("success"):
                        return False
                    tipo = str(res.get("translation_kind") or "")
                    if not res.get("synchronized"):
                        return False  # plain nunca é aceita, em nenhum modo
                    try:
                        rank_entregue = lyrics_source_rank(
                            res.get("source"),
                            bilingual=bool(res.get("bilingual")),
                            translation_kind=tipo,
                        )
                    except TypeError:
                        rank_entregue = lyrics_source_rank(
                            res.get("source"),
                            bilingual=bool(res.get("bilingual"))
                            and tipo != "automatica",
                        )
                    # Hierarquia de idioma por destino: classe menor
                    # melhora (rank pior passa -- o --force não pode
                    # impedir a melhora que o lyrics sem --force
                    # faria); classe maior rebaixa aquele destino;
                    # empate de classe decide no rank.
                    auto_opt_in = bool(
                        getattr(settings, "lyrics_auto_translation", False)
                    )
                    nova = _penalidade_hierarquia(
                        res.get("language"),
                        tipo,
                        bool(res.get("bilingual")),
                        target_lang,
                        auto_opt_in,
                    )
                    atual = None
                    if lyrics_state.get("has_lyrics") and lyrics_state.get("is_synced"):
                        atual = _penalidade_hierarquia(
                            existing_lang,
                            lyrics_state.get("translation_kind"),
                            bool(lyrics_state.get("is_bilingual")),
                            target_lang,
                            auto_opt_in,
                        )
                    melhora_algum = atual is None or nova < atual
                    for campo in destinos_escritos:
                        if campo not in estados_destino:
                            continue  # sem estado por destino: vale o global
                        estado = estados_destino.get(campo)
                        if not estado or not estado.get("has_lyrics"):
                            melhora_algum = True  # preencher vazio não rebaixa
                            continue
                        if not estado.get("is_synced"):
                            # Texto simples bilíngue também é tradução
                            # a preservar: sincronizada monolíngue
                            # melhora o outro destino, mas este volta
                            # do snapshot em vez de perder a tradução.
                            if estado.get("is_bilingual") and not res.get("bilingual"):
                                destinos_rebaixados.add(campo)
                            elif res.get("synchronized"):
                                melhora_algum = True
                            continue
                        classe = _penalidade_hierarquia(
                            estado.get("language"),
                            estado.get("translation_kind"),
                            bool(estado.get("is_bilingual")),
                            target_lang,
                            auto_opt_in,
                        )
                        rank_destino = _rank_letra_atual(estado)
                        if (
                            nova > classe
                            or (estado.get("is_bilingual") and not res.get("bilingual"))
                            or not res.get("synchronized")
                            or (
                                nova == classe
                                and rank_destino is not None
                                and rank_entregue is not None
                                and rank_entregue > rank_destino
                            )
                        ):
                            destinos_rebaixados.add(campo)
                        elif nova < classe or (
                            nova == classe
                            and (
                                rank_destino is None
                                or rank_entregue is None
                                or rank_entregue <= rank_destino
                            )
                        ):
                            melhora_algum = True
                    if destinos_rebaixados and not melhora_algum:
                        return False
                    if atual is not None and nova > atual and not melhora_algum:
                        # PT humana não sai por EN/monolíngue; PT
                        # automática opt-in não sai por EN humana --
                        # nem com --force, se nada melhora.
                        return False
                    if rank_maximo is not None and (atual is None or nova >= atual):
                        # Empate/pior na hierarquia: o teto de rank do
                        # --force continua (fonte pior não renova).
                        # Melhora de classe passa mesmo de rank pior.
                        if rank_entregue is None or rank_entregue > rank_maximo:
                            return False
                    # Nunca rebaixa o destino principal: bilíngue
                    # existente só sai por bilíngue, sincronizada só
                    # por sincronizada (destino secundário rebaixado
                    # é restaurado, não bloqueia a melhora do outro).
                    if (
                        lyrics_state.get("is_bilingual")
                        and not res.get("bilingual")
                        and not destinos_rebaixados
                    ):
                        return False
                    if lyrics_state.get("is_synced") and not res.get("synchronized"):
                        return False
                    if exigir_humana and not (
                        tipo == "humana"
                        or (not suporta_tipo and bool(res.get("bilingual")))
                    ):
                        return False
                    if exigir_traducao:
                        idioma = str(res.get("language") or "").lower()
                        partes = {p.strip() for p in idioma.split("+")}
                        if not res.get("bilingual") or (
                            target_lang
                            and not _idioma_alvo_presente(target_lang, partes)
                        ):
                            return False
                    return True

                def _gravar() -> Any:
                    # Snapshot, gravação e reversão sob a trava do .lrc
                    # efetivo: FLAC e MP3 de mesmo nome compartilham o
                    # .lrc e um worker não pode reverter por cima do que
                    # o outro acabou de salvar (ver _trava_do_lrc).
                    with _trava_do_lrc(file_path):
                        return _gravar_com_trava()

                def _gravar_com_trava() -> Any:
                    import inspect as _inspect

                    snap = diario.snapshot(file_path) if diario else None
                    # Snapshot próprio p/ restaurar se a candidata for
                    # recusada (mesmo sem diário/--no-undo).
                    proteger_bilingue = bool(
                        lyrics_state.get("has_lyrics")
                        and lyrics_state.get("is_bilingual")
                    )
                    snap_local = None
                    if (
                        exigir_humana
                        or exigir_traducao
                        or rank_maximo is not None
                        or proteger_bilingue
                        or proteger_destinos
                    ) and not dry_run:
                        snap_local = _snapshot_letra(file_path)
                        # Sem cópia verificável do que o motor altera, não
                        # grava: uma candidata recusada ficaria embutida
                        # sem registro para desfazer. O snapshot cobre
                        # MP3 sem ID3v2 (cabeçalho vazio) e FLAC com
                        # prefixo ID3; o que sobra é formato ilegível.
                        if embed_lyrics and snap_local.head is None:
                            logger.debug(
                                "Retroativo não grava %s: metadados sem "
                                "snapshot verificável para reversão.",
                                file_path,
                            )
                            return {"success": False}
                        if save_lrc and snap_local.lrc is None:
                            logger.debug(
                                "Retroativo não grava %s: .lrc ilegível "
                                "para snapshot de reversão.",
                                file_path,
                            )
                            return {"success": False}
                        if save_ttml and snap_local.ttml is None:
                            logger.debug(
                                "Retroativo não grava %s: .ttml ilegível "
                                "para snapshot de reversão.",
                                file_path,
                            )
                            return {"success": False}
                    # O wrapper local expõe *args/**kwargs e esconde o
                    # parâmetro do núcleo: procura na assinatura de toda
                    # a hierarquia (sem isso o Musixmatch bilíngue atual
                    # bloqueava a própria fonte no filtro de prioridade).
                    suporta_tipo = any(
                        "current_translation_kind"
                        in _inspect.signature(
                            classe.__dict__["fetch_and_inject"]
                        ).parameters
                        for classe in type(engine).__mro__
                        if "fetch_and_inject" in classe.__dict__
                    )
                    if force:
                        # --force manda consultar: o diário não pula
                        # provedor em espera (o núcleo só ignora a
                        # penalidade com forcar/provedor explícito).
                        # As travas de prioridade/não-rebaixar do
                        # retroativo (better_than/_aceita) continuam.
                        extra["forcar"] = True
                    if any(
                        "current_language"
                        in _inspect.signature(
                            classe.__dict__["fetch_and_inject"]
                        ).parameters
                        for classe in type(engine).__mro__
                        if "fetch_and_inject" in classe.__dict__
                    ):
                        # Idioma da gravada (ex.: es+en) p/ a
                        # hierarquia da ponte local do motor.
                        extra["current_language"] = existing_lang
                    if suporta_tipo:
                        extra["current_translation_kind"] = lyrics_state.get(
                            "translation_kind"
                        ) or (
                            "nenhuma"
                            if lyrics_state.get("has_lyrics")
                            and not lyrics_state.get("is_bilingual")
                            else ""
                        )
                    res = engine.fetch_and_inject(
                        **lookup_hints,
                        file_path=file_path,
                        artist=artist,
                        track=title,
                        album=album,
                        lyrics_format=lyrics_format,
                        lyrics_location=lyrics_location,
                        qobuz_lyrics_response=orig,
                        qobuz_translation_response=trans,
                        track_number=index,
                        quiet=True,
                        better_than=melhor_que,
                        network_budget=LYRICS_NETWORK_BUDGET,
                        **extra,
                    )
                    if (
                        exigir_humana
                        or exigir_traducao
                        or rank_maximo is not None
                        or proteger_bilingue
                        or proteger_destinos
                    ) and not _aceita(res, suporta_tipo):
                        # Restaura mesclando por destino: volta à
                        # normalização local (antes dos derivados do
                        # núcleo) só onde ninguém gravou depois; destino
                        # compartilhado que mudou fica como estava antes
                        # do motor. Candidata recusada não deixa a letra
                        # nova, mas a conversão local permanece.
                        campos_revertidos = _destinos_revertidos(
                            snap_pos_derivados, snap_local
                        )
                        snap_revertido = (
                            _snapshot_mesclado(
                                snap_pre_derivados, snap_pos_derivados, snap_local
                            )
                            if snap_pre_derivados is not None
                            else snap_local
                        )
                        _restaurar_snapshot_letra(file_path, snap_revertido)
                        if snap_pre_derivados is not None and recibo_derivados:
                            atualizar_diario = getattr(diario, "refresh_after", None)
                            if callable(atualizar_diario):
                                atualizar_diario(
                                    file_path, recibo_derivados, campos_revertidos
                                )
                            # Derivados desfeitos junto: o bloco não
                            # anuncia destino completado que não ficou.
                            derivados_alterou = False
                        return dict(res, success=False)
                    if res.get("success") and not dry_run:
                        # Candidata recém-gravada também obedece ao
                        # padrão Neutron: sem word-sync explícito,
                        # marcas por palavra/letra saem e a principal
                        # fica LRC por linha, original/tradução no
                        # mesmo timestamp (conversão local, idempotente,
                        # sob a mesma trava e snapshot do --undo).
                        from qobuz_dl.letras.conversao_lrc import (
                            converter_letra_existente,
                        )

                        converter_letra_existente(
                            file_path,
                            formato=str(lyrics_format or "lrc"),
                            local=str(lyrics_location or "embutida"),
                            word_sync=_bool_setting(
                                getattr(settings, "lyrics_word_sync", False)
                            ),
                            idioma_alvo=str(
                                getattr(settings, "lyrics_translation_lang", "pt-BR")
                                or ""
                            ),
                            only_synced=True,
                            layout=_layout_traducao(settings),
                            forcar=force,
                            migrar_layout=True,
                        )
                    if (
                        res.get("success")
                        and not dry_run
                        and destinos_rebaixados
                        and snap_local is not None
                    ):
                        # Candidata aceita pela melhora de um destino
                        # não rebaixa o outro: restaura só os destinos
                        # rebaixados (ex.: .lrc es+pt humano) do
                        # snapshot de antes do motor, mantendo o
                        # destino melhorado (embutida es+en -> PT).
                        from qobuz_dl import lyrics_journal as _lj

                        atual_snap = _snapshot_letra(file_path)
                        _restaurar_snapshot_letra(
                            file_path,
                            _lj.Snapshot(
                                *(
                                    getattr(snap_local, campo)
                                    if campo in destinos_rebaixados
                                    else getattr(atual_snap, campo)
                                    for campo in ("head", "lrc", "ttml")
                                )
                            ),
                        )
                    if diario and snap is not None:
                        diario.record(file_path, snap)
                    return res

                resultado = await rodar("escrita", _gravar)
                return resultado

            if refazer_pausas:
                return await _refazer_pausas_da_faixa(
                    rotulo=rotulo,
                    display_name=display_name,
                    file_path=file_path,
                    lyrics_state=lyrics_state,
                    pausas_atuais=pausas_atuais,
                    antes=antes,
                    nota_id=nota_id,
                    track_id_is_trusted=track_id_is_trusted,
                    qobuz_orig_json=qobuz_orig_json,
                    qobuz_trans_block=qobuz_trans_block,
                    injetar=_injetar,
                    obter_resultado=lambda: resultado,
                )

            status, desc = "SEM ALTERAÇÃO", ""

            # So letra SINCRONIZADA serve (a do Qobuz sem marcas de tempo e'
            # ignorada, como em qualquer outra fonte).
            orig_lang = ""
            qobuz_usavel = False
            if qobuz_orig_json and isinstance(qobuz_orig_json, dict):
                orig_block = qobuz_orig_json.get("original", {}) or {}
                orig_lang = _idioma_bloco_qobuz(orig_block)
                qobuz_usavel = any(
                    line.get("start") is not None
                    for line in (orig_block.get("lines") or [])
                )
            trans_sync = isinstance(qobuz_trans_block, dict) and any(
                line.get("start") is not None
                for line in (qobuz_trans_block.get("lines") or [])
            )
            if trans_sync:
                idioma_traducao = _idioma_bloco_qobuz(qobuz_trans_block)
                if idioma_traducao and _chave_idioma(idioma_traducao) == _chave_idioma(
                    orig_lang
                ):
                    # "Tradução" na mesma língua do original não é
                    # bilíngue nem motivo de troca.
                    trans_sync = False
            alvo_up = (target_lang or "").upper()

            if (
                qobuz_usavel
                and lyrics_state.get("translation_kind") == "automatica"
                and not trans_sync
                and _chave_idioma(orig_lang) != _chave_idioma(target_lang)
            ):
                # Nunca rebaixa bilíngue automática para só original:
                # sem tradução humana do Qobuz, tenta humana nos fallbacks
                # (o motor só grava se superar rank+tipo; senão mantém).
                qobuz_usavel = False

            if qobuz_usavel:
                # Melhor letra que o Qobuz pode dar: bilingue (prioridade 1) se
                # houver traducao sincronizada; senao a original (prioridade 2).
                if target_lang and _chave_idioma(orig_lang) == _chave_idioma(
                    target_lang
                ):
                    modo, esperado, trans = "alvo", target_lang.lower(), None
                    melhor = RANK_QOBUZ_SYNCED
                    chave_nova = chave_troca = "updated_new_pt"
                    chave_igual = "unchanged_already_pt"
                    msg_inserida = (
                        f"Letra original inserida em {alvo_up} (tradução desnecessária)"
                    )
                    msg_falha_inserir = "Falha ao inserir letra (Qobuz)"
                    msg_falha_trocar = "Falha ao corrigir letra (Qobuz)"
                    msg_igual = f"Letra já presente e em {alvo_up}"
                elif not trans_sync:
                    modo, esperado, trans = "original", orig_lang, None
                    melhor = RANK_QOBUZ_SYNCED
                    chave_nova = chave_troca = "updated_new_original"
                    chave_igual = "unchanged_no_trans_yet"
                    msg_inserida = f"Letra original ({orig_lang.upper()}) inserida (sem tradução no Qobuz)"
                    msg_falha_inserir = "Falha ao inserir letra original (Qobuz)"
                    msg_falha_trocar = "Falha ao corrigir letra original (Qobuz)"
                    msg_igual = (
                        "Letra original já presente; sem tradução no Qobuz no momento"
                    )
                else:
                    modo, esperado, trans = (
                        "bilingue",
                        f"{orig_lang}+{target_lang.lower()}",
                        qobuz_trans_block,
                    )
                    melhor = RANK_QOBUZ_BILINGUAL
                    chave_nova = "updated_bilingual_direct"
                    chave_troca = "updated_to_bilingual"
                    chave_igual = (
                        "unchanged_already_bilingual"
                        if is_bilingual
                        else "unchanged_no_trans_yet"
                    )
                    msg_inserida = f"Letra original e tradução {alvo_up} inseridas diretamente (bilíngue)"
                    msg_falha_inserir = "Falha ao inserir letra bilíngue (Qobuz)"
                    msg_falha_trocar = "Falha ao corrigir para bilíngue (Qobuz)"
                    msg_igual = "Arquivo já possui letra bilíngue completa"

                precisa_trocar, motivo = _decidir_troca(lyrics_state, melhor, esperado)
                if is_bilingual and modo != "bilingue":
                    # Candidata do Qobuz sem tradução nunca rebaixa a
                    # bilíngue existente (inclusive TTML convertido
                    # localmente p/ LRC): mantém a atual.
                    precisa_trocar = False
                if (
                    force
                    and has_lyrics
                    and not (is_bilingual and modo != "bilingue")
                    and (rank_existente is None or melhor <= rank_existente)
                ):
                    # --force: substitui mesmo a letra já correta, mas
                    # nunca rebaixa uma boa (ex.: bilíngue do Qobuz por
                    # original sem tradução). A trava do ID não confiável
                    # continua valendo abaixo.
                    precisa_trocar = True

                if not has_lyrics:
                    res = await _injetar(
                        qobuz_orig_json, trans, humana_garantida=bool(trans)
                    )
                    if res.get("success"):
                        stats[chave_nova] += 1
                        status, desc = "ATUALIZADO", msg_inserida
                    else:
                        stats["not_found"] += 1
                        status, desc = "FALHA", msg_falha_inserir

                elif precisa_trocar and track_id_is_trusted:
                    res = await _injetar(
                        qobuz_orig_json, trans, humana_garantida=bool(trans)
                    )
                    if res.get("success"):
                        stats[chave_troca] += 1
                        status, desc = _status_da_troca(
                            motivo,
                            modo,
                            lyrics_state,
                            esperado,
                            melhor,
                            orig_lang,
                            alvo_up,
                        )
                    else:
                        stats["not_found"] += 1
                        status, desc = "FALHA", msg_falha_trocar

                elif precisa_trocar:
                    stats[chave_igual] += 1
                    desc = "A letra atual poderia ser trocada pela do Qobuz, mas o Track ID veio de busca (não confiável) -- pulado por segurança"

                elif modo == "bilingue" and not is_bilingual and track_id_is_trusted:
                    # Idioma ja composto (ex.: "en+pt") mas sem a marca de bilingue.
                    res = await _injetar(
                        qobuz_orig_json, trans, humana_garantida=bool(trans)
                    )
                    if res.get("success"):
                        stats["updated_to_bilingual"] += 1
                        status = "ATUALIZADO -> BILINGUE"
                        desc = f"Letra existente atualizada com a nova tradução {alvo_up} do Qobuz"
                    else:
                        stats["not_found"] += 1
                        status = "FALHA"
                        desc = "Falha ao atualizar para bilíngue (Qobuz)"

                elif modo == "bilingue" and not is_bilingual:
                    stats["unchanged_no_trans_yet"] += 1
                    desc = "Já possui letra; Track ID não confiável (match por busca) -- pulado por segurança"

                elif (
                    modo == "original"
                    and track_id_is_trusted
                    and target_lang
                    and lyrics_state.get("is_synced")
                    and (force or not idioma_alvo_presente)
                ):
                    # Existente monolíngue -- ou bilíngue fora do
                    # alvo (ex.: es+en) -- sobe p/ o alvo sem
                    # --force: sem tradução
                    # no Qobuz, a cascata procura tradução sincronizada
                    # nas outras fontes (traduzida vence monolíngue,
                    # mesmo de rank pior; automática só com opt-in).
                    # Com --force, relê a fonte escolhida mesmo se já
                    # houver bilíngue; rank_maximo impede rebaixar a atual.
                    # Sem candidata traduzida, nada é gravado.
                    rank_atual = _rank_letra_atual(lyrics_state)
                    res = await _injetar(
                        qobuz_orig_json,
                        None,
                        (
                            rank_atual + 1
                            if force and rank_atual not in (None, RANK_PLAIN)
                            else rank_atual
                        ),
                        exigir_traducao=True,
                        rank_maximo=(
                            rank_atual
                            if force and rank_atual not in (None, RANK_PLAIN)
                            else None
                        ),
                    )
                    if res.get("success"):
                        stats["updated_to_bilingual"] += 1
                        status = "ATUALIZADO -> BILINGUE"
                        desc = (
                            f"Letra existente ganhou tradução automática "
                            f"{alvo_up} (opt-in)"
                            if res.get("translation_kind") == "automatica"
                            else f"Letra existente ganhou a tradução {alvo_up} "
                            "sincronizada de outra fonte"
                        )
                    else:
                        stats[chave_igual] += 1
                        desc = msg_igual
                else:
                    stats[chave_igual] += 1
                    desc = msg_igual

            else:
                # Sem letra sincronizada no Qobuz: valem as outras fontes,
                # na ordem da cascata do núcleo (PROVEDORES_DE_LETRA).
                rank_atual = _rank_letra_atual(lyrics_state)
                if not has_lyrics:
                    res = await _injetar(None, None)
                    check_again = await rodar(
                        "scan", inspect_existing_lyrics, file_path
                    )
                    if res.get("success") and (dry_run or check_again["has_lyrics"]):
                        stats["updated_fallback"] += 1
                        status = "ATUALIZADO (FALLBACK)"
                        desc = (
                            "Letra inserida por outra fonte (não disponível no Qobuz)"
                        )
                    else:
                        stats["not_found"] += 1
                        status = "NÃO ENCONTRADO"
                        desc = "Nenhuma letra sincronizada encontrada no Qobuz nem nos fallbacks"
                elif track_id_is_trusted and (
                    force
                    or rank_atual == RANK_PLAIN
                    or (rank_atual is not None and rank_atual > RANK_BINILYRICS)
                    or lyrics_state.get("translation_kind") == "automatica"
                    or (
                        target_lang
                        and not idioma_alvo_presente
                        and lyrics_state.get("is_synced")
                    )
                ):
                    # Texto simples (qualquer fonte vence) ou fonte inferior
                    # (Musixmatch/LRCLIB): so troca por uma fonte MELHOR.
                    plano = rank_atual == RANK_PLAIN
                    # Só tradução: existente monolíngue sincronizada de
                    # fonte boa só sai por candidata bilíngue traduzida
                    # (humana, ou automática com opt-in) -- nunca por
                    # outra monolíngue de rank pior.
                    # Bilíngue fora do alvo (ex.: es+en) só sai por
                    # tradução do alvo, mesmo de fonte de rank pior.
                    upgrade_idioma = bool(
                        is_bilingual
                        and target_lang
                        and not idioma_alvo_presente
                        and lyrics_state.get("is_synced")
                        and not force
                        and not plano
                    )
                    so_traducao = upgrade_idioma or not (
                        force
                        or plano
                        or (rank_atual is not None and rank_atual > RANK_BINILYRICS)
                        or lyrics_state.get("translation_kind") == "automatica"
                    )
                    # --force relê com a configuração atual, mas nunca
                    # rebaixa uma letra boa: sem o Qobuz, só fonte de
                    # prioridade igual ou melhor substitui a sincronizada
                    # (rank + 1 = empate aceito, pior recusado). Texto
                    # simples segue config; o núcleo protege destinos
                    # cuja origem registrada seja desconhecida.
                    if plano or (force and rank_atual is None):
                        # Sem teto no adaptador, o engine compara cada
                        # destino e trata rank desconhecido como conservador;
                        # --force não presume que seja inferior.
                        teto = None
                    elif force:
                        teto = rank_atual + 1
                    elif rank_atual is not None:
                        teto = rank_atual
                    else:
                        teto = 5
                    res = await _injetar(
                        None,
                        None,
                        teto,
                        exigir_traducao=so_traducao,
                        rank_maximo=(
                            rank_atual
                            if force and rank_atual not in (None, RANK_PLAIN)
                            else None
                        ),
                    )
                    if res.get("success"):
                        stats["updated_fallback"] += 1
                        if so_traducao:
                            status = "ATUALIZADO -> BILINGUE"
                            desc = (
                                "Letra existente ganhou tradução automática "
                                f"{alvo_up} (opt-in)"
                                if res.get("translation_kind") == "automatica"
                                else "Letra existente ganhou a tradução "
                                f"{alvo_up} sincronizada de outra fonte"
                            )
                        elif plano:
                            status = "UPGRADE -> SYNC"
                            desc = "Letra em texto simples substituída por versão sincronizada de outra fonte (o Qobuz não tem)"
                        elif force:
                            status = "ATUALIZADO"
                            desc = "Letra substituída com --force por fonte de prioridade igual ou melhor"
                        else:
                            status = "PRIORIDADE"
                            desc = f"Letra atual era do {lyrics_state.get('source')} (prioridade {rank_atual}); encontrada fonte de maior prioridade"
                    else:
                        stats["unchanged_no_trans_yet"] += 1
                        if so_traducao:
                            desc = "Nenhuma fonte tem tradução sincronizada no idioma alvo; a letra monolíngue atual foi mantida"
                        elif plano:
                            desc = "A letra atual é texto simples e nenhuma fonte tem versão sincronizada; mantida como está"
                        elif force:
                            desc = "Nenhuma fonte de prioridade igual ou melhor tem letra sincronizada; a atual foi mantida"
                        else:
                            desc = f"Nenhuma fonte de maior prioridade que {lyrics_state.get('source')} tem letra sincronizada"
                else:
                    stats["unchanged_no_trans_yet"] += 1
                    desc = "Já possui letra; o Qobuz não tem letra sincronizada para esta faixa"

            if (
                status in ("SEM ALTERAÇÃO", "FALHA", "NÃO ENCONTRADO")
                and force
                and not refazer_pausas
            ):
                # --force com candidata nova que não serve (ou sem
                # candidata): converte a existente localmente --
                # TTML/campo separado/timestamps diferentes viram LRC
                # bilíngue de timestamps iguais nos destinos
                # escolhidos, sem apagar o que está fora da escolha.
                derivados_alterou, derivados_texto = await rodar(
                    "escrita",
                    _aplicar_derivados_da_letra,
                    file_path,
                    settings,
                    dry_run=dry_run,
                    journal=None if dry_run else journal,
                    forcar=True,
                )
                if derivados_alterou and status != "SEM ALTERAÇÃO":
                    stats["not_found"] = max(0, stats["not_found"] - 1)
                    status = "SEM ALTERAÇÃO"
                    desc = (
                        "Candidata nova não serviu; letra existente "
                        "convertida localmente"
                    )

            if derivados_alterou and status == "SEM ALTERAÇÃO":
                # A letra não trocou, mas destinos faltantes foram
                # completados sem rede: conta como atualização.
                stats["updated_derivados"] += 1
                stats["derivados_sem_troca"] += 1
                status = "ATUALIZADO -> DERIVADOS"
                desc = (
                    (desc + "; " if desc else "")
                    + "destinos completados sem rede: "
                    + (derivados_texto or "campo/TTML/sidecar")
                )
            await _registrar_progresso(file_path, status)
            status_counts[status] += 1
            stats["upgraded_to_sync"] += status.startswith("UPGRADE")
            stats["priority_swaps"] += status == "PRIORIDADE"
            stats["corrected_wrong_language"] += status.startswith("CORRIGIDO")
            depois = (
                _descrever_resultado(resultado)
                if status.startswith(_STATUS_ALTERADOS)
                else ""
            )
            return _bloco_faixa(
                rotulo,
                display_name,
                status,
                desc,
                antes,
                depois,
                nota_id,
                largura,
                simulado=dry_run,
            )

        # Saída em ordem e agrupada por álbum: as faixas podem terminar fora de
        # ordem (modo paralelo), mas cada bloco só é impresso quando todas as
        # anteriores já foram. Os arquivos vêm ordenados por caminho, então as
        # faixas de uma pasta (um álbum, ou um disco dele) ficam juntas; quando
        # a pasta muda, sai o cabeçalho em caixa (o mesmo `ui.header` do
        # download). Título e artista vêm das tags ALBUM e ALBUMARTIST; sem o álbum,
        # vale o nome da pasta.
        trava_saida = asyncio.Lock()
        prontos: dict[int, tuple[str, list[str]]] = {}
        proximo_indice = 1
        pasta_atual: str | None = None

        async def _emitir(
            index: int, file_path: str, status: str, linhas: list[str]
        ) -> None:
            nonlocal proximo_indice, pasta_atual
            async with trava_saida:
                prontos[index] = (file_path, linhas)
                while proximo_indice in prontos:
                    apos_caixa = False
                    caminho, bloco = prontos.pop(proximo_indice)
                    pasta = os.path.dirname(caminho)
                    if pasta != pasta_atual:
                        pasta_atual = pasta
                        album, artista_album = await rodar(
                            "scan", _ler_album_e_artista, caminho
                        )
                        titulo = album.strip() or os.path.basename(pasta) or "Sem álbum"
                        linhas_album = [("Título", titulo)]
                        if artista_album.strip():
                            linhas_album.append(("Artista", artista_album.strip()))
                        linhas_album.append(("Faixas", str(por_pasta[pasta])))
                        ui.emit("")
                        ap.emitir(ap.painel("ÁLBUM", pares=linhas_album))
                        apos_caixa = True
                    # Um respiro antes de cada bloco de faixa.
                    ui.emit("")
                    ap.emitir(bloco)
                    apos_caixa = False
                    proximo_indice += 1

        async def _uma(index: int, file_path: str) -> None:
            inicio = time.monotonic()
            try:
                linhas = await asyncio.wait_for(
                    _processar_arquivo(index, file_path),
                    timeout=_TIMEOUT_FAIXA,
                )
                status = "CONCLUÍDA"
            except Exception as exc:
                logger.exception(
                    "Falha inesperada ao processar a faixa %s (%s)",
                    index,
                    file_path,
                )

                status_counts["FALHA"] += 1
                stats["not_found"] += 1
                try:
                    await _registrar_progresso(file_path, "FALHA")
                except Exception:
                    logger.exception(
                        "Não foi possível registrar a falha da faixa %s", file_path
                    )

                nome = os.path.basename(file_path)
                if isinstance(exc, asyncio.TimeoutError):
                    detalhe = (
                        f"tempo esgotado após {_TIMEOUT_FAIXA:.0f}s; "
                        "a faixa pode ter continuado em segundo plano"
                    )
                else:
                    detalhe = " ".join(str(exc).split()) or type(exc).__name__
                if len(detalhe) > 240:
                    detalhe = detalhe[:237] + "..."

                linhas = _bloco_faixa(
                    f"[{index:0{digitos}d}/{total}]",
                    nome,
                    "FALHA",
                    f"Erro nesta faixa; as próximas continuam: {detalhe}",
                    "Estado local não concluído",
                    "",
                    None,
                    largura,
                )
                status = "FALHA"

            duracao = time.monotonic() - inicio
            if duracao >= 10.0:
                linhas = [*linhas, *ap.pares([ui.Par("Tempo", f"{duracao:.0f}s")])]

            await _emitir(index, file_path, status, linhas)

        async def _worker(_worker_index: Any, entry: Any) -> None:
            index, file_path = entry
            await _uma(index, file_path)

        # Compartilha o semáforo global com downloads/playlist que usem
        # run_bounded no mesmo event loop; não cria um limite paralelo isolado.
        resultados = await run_bounded(
            list(enumerate(files_to_check, 1)),
            _worker,
            limit=n_workers,
        )
        for resultado in resultados:
            if isinstance(resultado, BaseException):
                raise resultado
        if progress is not None and not dry_run:
            await rodar("escrita", progress.finish)

        # Soma somente operacoes que alteraram ou inseriram letras.
        total_updates = (
            stats["updated_new_original"]
            + stats["updated_new_pt"]
            + stats["updated_to_bilingual"]
            + stats["updated_bilingual_direct"]
            + stats["updated_fallback"]
            + stats["updated_pausas"]
            + stats["updated_derivados"]
        )
        sem_alteracao = (
            stats["unchanged_already_bilingual"]
            + stats["unchanged_already_pt"]
            + stats["unchanged_no_trans_yet"]
            + stats["unchanged_pausas"]
            - stats["derivados_sem_troca"]
        )

        linhas_resumo = []
        for texto, valor, tom, explicacao in (
            (
                "Arquivos analisados",
                stats["total"],
                "cinza",
                "faixas .flac/.mp3 encontradas na pasta",
            ),
            (
                "Atualizados",
                total_updates,
                "verde",
                "faixas com letra inserida ou alterada",
            ),
            (
                "Sem alterações",
                sem_alteracao,
                "cinza",
                "faixas cuja letra já estava como deveria",
            ),
            (
                "Sem letra / com falha",
                stats["not_found"],
                "amarelo",
                "nenhuma fonte tinha letra ou a gravação falhou",
            ),
            (
                "Adiadas (Qobuz)",
                stats["deferred"],
                "amarelo",
                "o Qobuz recusou ou não respondeu; rode de novo",
            ),
            (
                "Erros",
                status_counts.get("FALHA", 0),
                "vermelho",
                "falhas ao processar a faixa",
            ),
        ):
            linhas_resumo.append(
                ui.LinhaResumo(texto, valor, explicacao, tom=tom if valor else "cinza")
            )
        ui.emit("")
        ap.emitir(
            ap.resumo(
                "Resumo",
                linhas_resumo,
                conclusao=(
                    "Simulação concluída: nada foi gravado."
                    if dry_run
                    else "Verificação de letras concluída."
                ),
                comando=(
                    "mesmo comando, sem --dry-run" if dry_run and total_updates else ""
                ),
                rotulo_comando="Para aplicar de verdade",
            )
        )

        detalhes = [
            (rotulo_status, sum(status_counts[s] for s in nomes))
            for rotulo_status, nomes in _RESUMO_STATUS
        ]
        if any(qtd for _, qtd in detalhes):
            ui.emit("")
            ap.emitir(
                ap.titulo_secao("Letras (o que houve em cada faixa)"),
                ap.pares(
                    [
                        ui.LinhaResumo(rotulo_status, qtd, tom="verde")
                        for rotulo_status, qtd in detalhes
                        if qtd
                    ]
                ),
            )

        if stats["deferred"]:
            ui.emit("")
            ap.emitir(
                ap.conclusao(
                    f"{stats['deferred']} faixa(s) adiada(s): o Qobuz "
                    "recusou as consultas. Rode o lyrics de novo mais "
                    "tarde ou reduza --max-workers.",
                    status="atencao",
                )
            )

        return stats

    finally:
        _QOBUZ_CACHE.reset(token_cache_qobuz)
        # [FIX] Fecha a engine no finally para liberar a sessao HTTP.
        engine.close()
        if progress is not None and not dry_run:
            await rodar("escrita", progress.save)


async def inject_lyrics_retroactively(
    directory_path: Any = None,
    client: Any = None,
    genius_token: Any = None,
    settings: Any = None,
    *,
    dry_run: bool = False,
    journal: Any = None,
    progress: Any = None,
    refazer_pausas: bool = False,
    force: bool = False,
    limit: Any = None,
) -> None:
    """
    Entrada publica: resolve a pasta configurada e inicia o processamento retroativo.
    [FIX] Arquivo agora esta completo, com fechamento correto e tratamento de erros.
    """
    if settings is None:
        settings = QobuzDLSettings()

    if not directory_path:
        directory_path = getattr(settings, "default_folder", None)
        if not directory_path:
            try:
                directory_path = settings.raw_settings.get(
                    "download", "directory", fallback="QobuzDownloads"
                )
            except Exception as e:
                logger.debug(
                    f"Não foi possível ler 'directory' do config.ini, usando padrao: {e}"
                )
            if not directory_path:
                directory_path = "QobuzDownloads"

    directory_path = os.path.expanduser(directory_path)

    # Nao cria uma biblioteca vazia automaticamente: informa o usuario e encerra.
    if not os.path.isdir(directory_path):
        ap = ui.apresentacao()
        ap.emitir(
            ap.conclusao(f"Pasta não encontrada: {directory_path}", status="erro"),
            ap.comando_sugerido(
                "qobuz-dl -r",
                rotulo="Para configurar a pasta",
                sufixo="(ou baixe algum álbum primeiro)",
            ),
            sempre=True,
        )
        return

    try:
        extra = {}
        if dry_run:
            extra["dry_run"] = True
        if journal is not None:
            extra["journal"] = journal
        if progress is not None:
            extra["progress"] = progress
        extra.update(_extras_do_modo(refazer_pausas))
        if force:
            extra["force"] = True
        if limit:
            extra["limit"] = limit
        await process_retroactive_lyrics_async(
            directory_path=directory_path,
            client=client,
            genius_token=genius_token,
            settings=settings,
            **extra,
        )
    except Exception as e:
        logger.error(
            "Erro no processamento retroativo de letras: %s",
            e,
            exc_info=True,
        )
        ui.error(f"O processamento retroativo falhou: {e}")
        raise
