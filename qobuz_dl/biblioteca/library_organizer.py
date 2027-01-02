"""Reaplica os formatos de pasta/faixa à biblioteca local, com dry-run e undo.

Relacionados da faixa (mesmo stem: ``.lrc``, ``.txt``, ``.missing.txt``,
``.cue``, ``.log``, ``.nfo`` e capa da faixa, caixa-insensível) acompanham
e são renomeados junto; relacionados do álbum conhecidos (capa,
sentinela, report, booklet, tracklist, playlist) só acompanham quando a
pasta inteira do álbum muda, preservando subpastas e ativos da pasta-pai
no multi-disco. Desconhecido e lixo de SO (``.DS_Store``, ``Thumbs.db``,
``.part``...) ficam no lugar, com aviso, mantendo a pasta. Pasta
esvaziada por esta execução (e pais vazios até, sem incluir, a raiz) é
removida com ``os.rmdir`` revalidado na hora; raiz, symlink e pasta
vazia pré-existente alheia nunca são apagados. O journal registra
movimentos e pastas removidas/criadas e o ``--undo`` recria a origem e
limpa o destino vazio. Faixa que é link simbólico nunca é movida;
link apontando para faixa que seria movida bloqueia o álbum para não
quebrar o link (inclusive alvo com grafia diferente em volume que
ignora caixa/NFC, confirmado pela identidade da entrada), salvo
renomeação só de caixa. Ativo de subpasta de disco segue as faixas;
subpasta com faixas de vários discos é ambígua e o ativo fica, com
aviso. Entre volumes, link de diário legado é recriado como link.
Mesmo desenho do tidal-dl-ultra (PRs #137/#139).

Desempenho (2026-12-23): o journal é append-only -- ``journal.json``
guarda o cabeçalho e o plano uma única vez e cada transição de estado
é uma linha anexada a ``state.jsonl`` (com ``flush``+``fsync``), em vez
de reescrever o journal inteiro a cada movimento (quadrático: 95-97%
do tempo em biblioteca grande). A leitura funde cabeçalho + linhas de
estado, tolera a última linha truncada por kill/crash e continua
lendo journal antigo (só ``journal.json``, sem ``state.jsonl``),
inclusive para anexar o undo nele. O planejamento também não relista
a raiz por faixa (cache da pasta do álbum), não reabre o arquivo para
o probe de qualidade (reaproveita o ``audio.info`` do parse de tags),
indexa os relacionados por stem uma vez por pasta e evita
walks/syscalls repetidos -- sem enfraquecer anti-sobrescrita, symlink,
desconhecido, pasta vazia, dry-run, journal nem undo.
"""

from __future__ import annotations

import errno
import hashlib
import json
import logging
import os
import shutil
import tempfile
import time
import unicodedata
import uuid
from collections import Counter
from pathlib import Path
from string import Formatter as _Formatter
from typing import Any

from mutagen.flac import FLAC
from mutagen.id3 import ID3, ID3NoHeaderError
from mutagen.mp3 import MP3
from ultra_core.biblioteca.nomes import (
    limpar_nome,
    marcador_explicito,
    sufixo_qualidade,
    truncar_nome_faixa,
)
from ultra_core.biblioteca.scan import is_disc_folder
from ultra_core.tags import NOMES_COM_VIRGULA_PADRAO, dividir_multi

from qobuz_dl import ui
from qobuz_dl.auxiliares.marcador_explicito import (
    CAPAS_ALBUM_RESERVADAS as _CAPAS_ALBUM_RESERVADAS,
)
from qobuz_dl.auxiliares.marcador_explicito import (
    evidencia_explicita,
    sem_marcadores,
    separar_versao_titulo,
    stem_com_marcador,
    titulo_com_marcador,
)
from qobuz_dl.download_utils import (
    format_release_type,
    process_folder_format_with_subdirs,
)
from qobuz_dl.playlists.playlist_links import (
    aplicar_plano_referencias,
    planejar_atualizacao_referencias_multiplas,
    trava_referencias_playlist,
)
from qobuz_dl.qualidade_real import (
    QualidadeReal,
    agregado_de_arquivos,
    qualidade_de_registro,
    qualidade_do_arquivo,
    valores_template_agregado,
    valores_template_faixa,
)
from qobuz_dl.tags.qualidade_real import vazio_para_campo

logger = logging.getLogger(__name__)
AUDIO_EXTENSIONS = (".flac", ".mp3")
JOURNAL_DIRNAME = "organize_undo"
# Relacionados da faixa: mesmo stem, renomeados junto (caixa-insensível).
# ``.missing.txt`` vem antes de ``.txt`` para casar o sufixo mais longo.
SIDECAR_SUFFIXES = (".missing.txt", ".lrc", ".ttml", ".txt", ".cue", ".log", ".nfo")
# Capa da faixa: mesmo stem + imagem (``01. Um.jpg`` ao lado do áudio).
_CAPA_FAIXA_EXTENSOES = (".jpg", ".jpeg", ".png", ".webp")
_KEEP_RUNS = 5

# Relacionados do álbum conhecidos pelo nome (caixa-insensível): só estes
# acompanham a pasta quando ela muda inteira. O resto é desconhecido e
# fica (decisão do Eduardo, 2026-12-23), com aviso mantendo a pasta.
# Capas compartilhadas do álbum (_CAPAS_ALBUM_RESERVADAS, importada do
# marcador_explicito -- fonte única com a renomeação só de marcador):
# nunca viram capa de faixa, mesmo se uma faixa se chamar ``Cover.flac``.
_ALBUM_NOMES = _CAPAS_ALBUM_RESERVADAS | {
    ".streamrip.json",
    ".report.json",
    # Diário do relatório (ultra-core 0.10): progresso de álbum
    # incompleto mora aqui até o finalize; sem ele o retry trata
    # faixa concluída como pendente.
    ".report.json.journal",
    "report.html",
    "booklet.pdf",
    "digital booklet.txt",
    "tracklist.txt",
}
# Por extensão: arte do álbum, booklet, playlist e artefatos de rip que
# não casaram com o stem de uma faixa (cue/log/nfo do álbum inteiro).
_ALBUM_EXTENSOES = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".gif",
    ".bmp",
    ".pdf",
    ".m3u",
    ".m3u8",
    ".cue",
    ".log",
    ".nfo",
}
# Subpastas de arte do álbum: o conteúdo conhecido preserva o caminho.
_ALBUM_SUBPASTAS = {"scans", "scan", "artwork", "covers", "capa", "capas", "booklet"}
# Lixo de SO/temporário: nunca acompanha; fica e mantém a pasta, com aviso.
_LIXO_SO_NOMES = {
    ".ds_store",
    "thumbs.db",
    "ehthumbs.db",
    "ehthumbs_vista.db",
    "desktop.ini",
    ".directory",
    ".spotlight-v100",
    ".trashes",
    ".fseventsd",
    ".appledouble",
    ".lsoverride",
    "system volume information",
    "$recycle.bin",
    ".streamrip.json.tmp",
}
_LIXO_SO_SUFIXOS = (".part", ".tmp", ".crdownload", ".download")
_LIXO_SO_PREFIXOS = (
    "~tmp_",
    ".~qobuz-organize-",
    ".~qobuz-undo-",
    ".~tidal-organize-",
    ".~tidal-undo-",
    "._",
    ".trash-",
)


def _eh_lixo_so(nome: str) -> bool:
    minusculo = nome.casefold()
    return (
        minusculo in _LIXO_SO_NOMES
        or minusculo.endswith(_LIXO_SO_SUFIXOS)
        or minusculo.startswith(_LIXO_SO_PREFIXOS)
    )


def _eh_relacionado_album(nome: str, relativo: str) -> bool:
    """Arquivo conhecido do álbum (não da faixa) pelo nome/caminho relativo."""
    minusculo = nome.casefold()
    if (
        minusculo in _ALBUM_NOMES
        or minusculo.endswith(" - tracklist.txt")
        # Faixa indisponível do álbum (sem áudio p/ casar o stem).
        or minusculo.endswith(".missing.txt")
    ):
        return True
    partes = [parte.casefold() for parte in relativo.split(os.sep)[:-1]]
    if any(parte in _ALBUM_SUBPASTAS for parte in partes):
        return os.path.splitext(minusculo)[1] in _ALBUM_EXTENSOES
    # Na raiz do álbum ou numa subpasta de disco, a extensão conhecida basta;
    # em subpasta qualquer, só nome conhecido (acima) acompanha.
    if not partes or all(is_disc_folder(parte) for parte in partes):
        return os.path.splitext(minusculo)[1] in _ALBUM_EXTENSOES
    return False


def _first(tags: dict, *keys: str, default: str = "") -> str:
    for key in keys:
        try:
            value = tags.get(key)
        except (AttributeError, TypeError):
            value = None
        if isinstance(value, (list, tuple)):
            value = value[0] if value else None
        if value is not None and str(value).strip():
            return str(value).strip()
    return default


def _split_total(value: str) -> tuple[str, str]:
    parts = str(value or "").split("/", 1)
    return parts[0].strip(), parts[1].strip() if len(parts) > 1 else ""


def _number(value: str, fallback: int = 0) -> int:
    try:
        return int(str(value).strip().split("/", 1)[0])
    except (TypeError, ValueError):
        return fallback


def _id3_values(path: str) -> tuple[dict[str, Any], Any]:
    audio = MP3(path)
    tags: ID3 | None = audio.tags
    try:
        if tags is None:
            tags = ID3(path)
    except (ID3NoHeaderError, OSError):
        tags = audio.tags
    # Valor multivalorado fica como lista (ARTIST/ALBUMARTIST com vários
    # artistas); valor único continua texto. Quem lê escalar usa _first.
    values: dict[str, Any] = {}
    frame_map = {
        "TIT2": "TITLE",
        "TALB": "ALBUM",
        "TPE1": "ARTIST",
        "TPE2": "ALBUMARTIST",
        "TCOM": "COMPOSER",
        "TCON": "GENRE",
        "TDRC": "DATE",
        "TYER": "DATE",
        "TRCK": "TRACKNUMBER",
        "TPOS": "DISCNUMBER",
        "TSRC": "ISRC",
        "TCOP": "COPYRIGHT",
        "TPUB": "LABEL",
    }
    if tags:
        for frame in tags.values():
            frame_id = getattr(frame, "FrameID", "")
            if frame_id in frame_map:
                text = getattr(frame, "text", None)
                if text:
                    textos = [str(item) for item in text]
                    values[frame_map[frame_id]] = (
                        textos if len(textos) > 1 else textos[0]
                    )
            elif frame_id == "TXXX":
                desc = str(getattr(frame, "desc", "")).strip().upper()
                text = getattr(frame, "text", None)
                if text:
                    textos = [str(item) for item in text]
                    values[desc] = textos if len(textos) > 1 else textos[0]
    return values, audio


def _read_tag_values(path: str) -> tuple[dict[str, Any], Any]:
    if path.lower().endswith(".flac"):
        audio = FLAC(path)
        values: dict[str, Any] = {}
        tag_data: Any = audio.tags
        for key, value in (tag_data or {}).items():
            if isinstance(value, (list, tuple)):
                textos = [str(item).strip() for item in value if item is not None]
                values[str(key).strip().upper()] = (
                    textos if len(textos) > 1 else (textos[0] if textos else "")
                )
            else:
                values[str(key).strip().upper()] = (
                    str(value).strip() if value is not None else ""
                )
        return values, audio
    return _id3_values(path)


def _artistas_da_tag(tags: dict, *keys: str, protegidos: Any = ()) -> list[str]:
    """Lista de artistas de uma tag, na ordem gravada.

    Tag multivalorada (``multi_value_tags``) já traz um artista por
    entrada; tag de texto único traz todos unidos por ``", "`` e é
    separada com os nomes protegidos (embutidos + ``artists_with_comma``
    do config), para ``Tyler, The Creator`` nunca virar dois artistas.
    É esta lista -- nunca um corte cego na vírgula -- que decide o
    artista principal da pasta.
    """
    nomes_protegidos = set(NOMES_COM_VIRGULA_PADRAO)
    for extra in protegidos or ():
        if isinstance(extra, str) and "," in extra:
            nomes_protegidos.add(extra.strip())
    for key in keys:
        try:
            value = tags.get(key)
        except (AttributeError, TypeError):
            value = None
        entradas = value if isinstance(value, (list, tuple)) else [value]
        limpas = [
            str(entrada).strip()
            for entrada in entradas
            if entrada is not None and str(entrada).strip()
        ]
        if len(limpas) > 1:
            # Tag multivalorada: cada entrada JÁ é um artista, mesmo
            # com vírgula no nome fora da lista de proteção -- não
            # redividir, senão "Fulano, O Grande" viraria "Fulano".
            return limpas
        artistas: list[str] = []
        for entrada in limpas:
            artistas.extend(dividir_multi(entrada, nomes_protegidos))
        if artistas:
            return artistas
    return []


def _qualidade_do_audio(audio: Any, extension: str) -> QualidadeReal | None:
    """Probe de qualidade a partir do ``audio.info`` já parseado.

    Mesmo resultado do ``sondar_qualidade`` do núcleo para FLAC/MP3
    (FLAC: bits/taxa do STREAMINFO; MP3: só o bitrate, sem bits/taxa
    do PCM de origem), sem reabrir o arquivo: o parse de tags já leu
    o cabeçalho. Sem ``info`` devolve ``None`` e quem chama cai para
    a qualidade gravada nas tags, como antes.
    """
    info = getattr(audio, "info", None)
    if info is None:
        return None
    if extension == ".mp3":
        bitrate = getattr(info, "bitrate", None)
        kbps = (
            round(bitrate / 1000)
            if isinstance(bitrate, (int, float)) and bitrate > 0
            else None
        )
        return QualidadeReal(
            formato="MP3", bitrate_kbps=kbps if kbps and kbps > 0 else None
        )
    return QualidadeReal(
        formato="FLAC",
        bits=getattr(info, "bits_per_sample", None),
        taxa_hz=getattr(info, "sample_rate", None),
    )


def metadata_for_file(path: str, artists_with_comma: Any = ()) -> dict[str, Any]:
    """Reconstroi, tanto quanto possível, os placeholders a partir das tags locais.

    ``artist``/``album_artist`` (nome do arquivo) mantêm TODOS os
    artistas da tag; ``_artista_pasta`` guarda só o 1º artista
    principal, que é o que ``{artist}``/``{album_artist}`` mostram no
    ``folder_format`` (paridade com o download e com o tidal).
    Compilação continua ``Various Artists``: é o valor da tag.
    """
    tags, audio = _read_tag_values(path)
    title = _first(tags, "TITLE")
    album = _first(tags, "ALBUM")
    artistas_faixa = _artistas_da_tag(tags, "ARTIST", protegidos=artists_with_comma)
    artistas_album = (
        _artistas_da_tag(
            tags, "ALBUMARTIST", "ALBUM ARTIST", protegidos=artists_with_comma
        )
        or artistas_faixa
    )
    track_artist = ", ".join(artistas_faixa)
    album_artist = ", ".join(artistas_album)
    artista_pasta = artistas_album[0] if artistas_album else ""
    track_raw, track_total = _split_total(_first(tags, "TRACKNUMBER", "TRACK"))
    disc_raw, disc_total = _split_total(_first(tags, "DISCNUMBER", "DISC"))
    date = _first(tags, "DATE", "YEAR")
    year = date[:4] if date else ""
    extension = os.path.splitext(path)[1].lower()
    audio_info = getattr(audio, "info", None)
    bit_depth = getattr(audio_info, "bits_per_sample", None)
    sample_rate = getattr(audio_info, "sample_rate", None)
    sampling_rate: str
    if sample_rate:
        sampling_rate = str(round(float(sample_rate) / 1000.0, 3))
        sampling_rate = sampling_rate.rstrip("0").rstrip(".")
    else:
        sampling_rate = _first(tags, "SAMPLING_RATE", "SAMPLINGRATE")
    if bit_depth is None:
        bit_depth = _first(tags, "BIT_DEPTH", "BITDEPTH")
    file_format = "MP3" if extension == ".mp3" else "FLAC"
    bit_depth_text = str(bit_depth) if bit_depth not in (None, "") else ""
    media_type = _first(tags, "MEDIATYPE", "RELEASETYPE")
    release_type = format_release_type(
        media_type,
        track_count=track_total or _first(tags, "TRACKTOTAL", "TOTALTRACKS"),
        title=album,
        version=_first(tags, "ALBUM_VERSION", "VERSION"),
        duration_seconds=getattr(audio_info, "length", 0),
    )
    # Evidência completa do arquivo: advisory (EXPLICIT/
    # ITUNESADVISORY/RATING) ou marcador final no TITLE/TITLESORT.
    # Só RATING ou só 🅴 no TITLE também é explícita; sem evidência,
    # nada é inventado (None) e o stem só colapsa repetição.
    evidencia = evidencia_explicita(tags)
    is_explicit = evidencia is True
    titulo_canonico = titulo_com_marcador(title, evidencia)
    album_id = _first(tags, "QOBUZALBUMID", "QOBUZ ALBUM ID", "ALBUM_ID")
    track_id = _first(tags, "QOBUZTRACKID", "QOBUZ TRACK ID", "TRACK_ID")
    barcode = _first(tags, "BARCODE", "UPC", "QOBUZUPC")
    # Qualidade real do arquivo (probe do audio.info já parseado, sem
    # reabrir); quality_tag com bits E taxa ([FLAC 24/96]). No plano de
    # movimentos, a pasta usa o agregado da pasta de origem -- álbum
    # misto não se divide por qualidade.
    _qualidade_arquivo = _qualidade_do_audio(audio, extension)
    if _qualidade_arquivo is None or (
        _qualidade_arquivo.bits is None
        and _qualidade_arquivo.taxa_hz is None
        and _qualidade_arquivo.bitrate_kbps is None
    ):
        # Sem probe (info ausente) ou probe sem número (cabeçalho sem
        # bits/taxa/bitrate): vale a qualidade gravada nas tags, se
        # ela trouxer número; senão fica o probe (só o formato).
        _das_tags = qualidade_de_registro(file_format, bit_depth_text, sampling_rate)
        if (
            _das_tags.bits is not None
            or _das_tags.taxa_hz is not None
            or _das_tags.bitrate_kbps is not None
            or _qualidade_arquivo is None
        ):
            _qualidade_arquivo = _das_tags
    # Versão da FAIXA ≠ versão do álbum: tag VERSION manda; sem
    # ela, extrai o sufixo do TITLE (``Song (Live)`` -> base
    # ``Song``, versão ``Live``) p/ o padrão ``({version})`` não
    # duplicar nem herdar o ``Deluxe`` do álbum. ``album_version``
    # é só ALBUM_VERSION, sem cair p/ a da faixa.
    _base_faixa, _versao_faixa = separar_versao_titulo(
        title, _first(tags, "VERSION") or None
    )
    _valores_q = valores_template_faixa(_qualidade_arquivo)
    quality_tag = _valores_q["quality_tag"] or sufixo_qualidade(
        file_format, bit_depth_text
    )
    attrs: dict[str, Any] = {
        "artist": track_artist or album_artist,
        "album": album,
        "tracktitle": titulo_canonico,
        "albumartist": album_artist,
        "track_title": titulo_canonico,
        "track_title_base": _base_faixa,
        "album_title": album,
        # Pasta intacta: album_title_base/version p/ folder_format
        # preservam o ALBUM como gravado (🅴 do álbum não some nem
        # move a pasta); a cópia da faixa em _formatted_destinations
        # é quem remove marcadores antes de recolocar um no fim.
        "album_title_base": album,
        "album_artist": album_artist,
        "track_artist": track_artist or album_artist,
        "track_composer": _first(tags, "COMPOSER"),
        "album_composer": _first(tags, "ALBUMCOMPOSER", "COMPOSER"),
        "track_number": f"{_number(track_raw):02d}" if track_raw else "",
        "track_count": track_total or _first(tags, "TRACKTOTAL", "TOTALTRACKS"),
        "disc_number": f"{_number(disc_raw):02d}" if disc_raw else "",
        "disc_count": disc_total or _first(tags, "DISCTOTAL", "TOTALDISCS"),
        "track_id": track_id,
        "isrc": _first(tags, "ISRC", "TSRC"),
        "year": year,
        "release_date": date,
        "version": _versao_faixa,
        "album_version": _first(tags, "ALBUM_VERSION"),
        "version_tag": "",
        "album_genre": _first(tags, "GENRE"),
        "genre": _first(tags, "GENRE"),
        "label": _first(tags, "LABEL", "ORGANIZATION", "PUBLISHER"),
        "copyright": _first(tags, "COPYRIGHT"),
        "upc": barcode,
        "barcode": barcode,
        "album_id": album_id,
        "album_url": _first(tags, "QOBUZ ALBUM URL", "ALBUM_URL"),
        "format": file_format,
        "bit_depth": bit_depth_text,
        "sampling_rate": sampling_rate,
        "quality_tag": quality_tag,
        "quality": _valores_q["quality"],
        "_qualidade_real": _qualidade_arquivo,
        "media_type": release_type,
        "release_type": release_type,
        "explicit": marcador_explicito(is_explicit),
        "ExplicitFlag": marcador_explicito(is_explicit),
        "_evidencia_explicita": evidencia,
        "_artista_pasta": artista_pasta,
    }
    return attrs


def _safe_stem(value: str, legacy_charmap: bool = False) -> str:
    # Sanitização do núcleo; vazio continua vazio (quem chama decide o
    # erro/fallback), por isso limpar_nome e não sanitizar_componente.
    return limpar_nome(value, legacy_charmap=legacy_charmap)


def _limit_path(value: str, limit: int = 180) -> str:
    # Truncamento no meio do núcleo (110...60).
    return truncar_nome_faixa(value, limite=limit)


def _audio_files(root: str, include_playlists: bool) -> list[str]:
    """Inventário de áudio numa passagem só com ``os.scandir``.

    Mesmo resultado do ``os.walk`` anterior (ordenado, sem descer em
    ``.qobuz-organize*`` nem em ``playlist/`` sem ``include_playlists``,
    symlink de pasta não é descido), sem ``relpath``/``abspath`` por
    pasta/arquivo: a raiz já vem absoluta e cada caminho nasce dela.
    Pasta ilegível é pulada, como no ``os.walk`` sem ``onerror``.
    """
    found: list[str] = []
    # (pasta, é a raiz?) -- a exclusão de playlist vale só no 1º nível.
    pilha: list[tuple[str, bool]] = [(root, True)]
    while pilha:
        current, eh_raiz = pilha.pop()
        try:
            with os.scandir(current) as entradas:
                lista = list(entradas)
        except OSError:
            continue
        subpastas: list[str] = []
        for entrada in lista:
            nome = entrada.name
            try:
                eh_pasta = entrada.is_dir(follow_symlinks=False)
            except OSError:
                eh_pasta = False
            if eh_pasta:
                if nome.startswith(".qobuz-organize"):
                    continue
                if eh_raiz and not include_playlists and nome.casefold() == "playlist":
                    continue
                subpastas.append(entrada.path)
            elif nome.lower().endswith(AUDIO_EXTENSIONS):
                # Link para pasta com nome de áudio: o os.walk punha em
                # dirs (sem descer), nunca em files -- continua fora.
                if entrada.is_symlink():
                    try:
                        if entrada.is_dir():
                            continue
                    except OSError:
                        pass
                found.append(entrada.path)
        # Ordem de visita não importa: o resultado sai ordenado.
        pilha.extend((pasta, False) for pasta in subpastas)
    return sorted(found)


def _formatar(template: str, attrs: dict[str, Any]) -> str:
    """``str.format`` com campo vazio aceitando especificador numérico.

    ``{sampling_rate:.1f}`` em álbum misto (sem taxa única) rende
    vazio em vez de ``ValueError`` que bloqueava a pasta inteira;
    placeholder desconhecido continua erro (KeyError).
    """
    return template.format(
        **{
            chave: vazio_para_campo(chave) if valor == "" else valor
            for chave, valor in attrs.items()
        }
    )


def _formatted_destinations(
    root: str,
    source: str,
    attrs: dict[str, Any],
    folder_format: str,
    track_format: str,
    legacy_charmap: bool,
    multiple_disc_track_format: str,
    multiple_disc_prefix: str,
    multiple_disc_one_dir: bool,
    attrs_pasta: dict[str, Any] | None = None,
    album_dir: str | None = None,
    root_real: str | None = None,
) -> str:
    # Garante erro claro antes de mover qualquer arquivo se o formato contém
    # um placeholder desconhecido. Pasta usa o agregado do álbum;
    # faixa, a qualidade real dela.
    pasta_attrs = attrs_pasta if attrs_pasta is not None else attrs
    _formatar(folder_format, pasta_attrs)
    _formatar(track_format, attrs)
    if multiple_disc_one_dir and _number(str(attrs.get("disc_count", ""))) > 1:
        _formatar(multiple_disc_track_format, attrs)
    # ``album_dir`` vem do cache por álbum do planejamento: sem ele,
    # cada faixa relistava a raiz da biblioteca dentro do
    # process_folder_format_with_subdirs (conferência de colisão).
    root_dir = (
        album_dir
        if album_dir is not None
        else process_folder_format_with_subdirs(
            folder_format, pasta_attrs, root, legacy_charmap=legacy_charmap
        )
    )
    track_stem_source = (
        multiple_disc_track_format
        if multiple_disc_one_dir and _number(str(attrs.get("disc_count", ""))) > 1
        else track_format
    )
    # Template sem o marcador que {track_title}/{explicit} inserem no
    # meio (``{track_title}-[{isrc}]``): stem_com_marcador recoloca
    # exatamente um 🅴 no fim, depois dos sufixos.
    attrs_sem_marcador = dict(attrs)
    for chave in (
        "track_title",
        "tracktitle",
        "track_title_base",
        "album_title",
        "album_title_base",
        "version",
        "album_version",
    ):
        if attrs_sem_marcador.get(chave):
            attrs_sem_marcador[chave] = sem_marcadores(attrs_sem_marcador[chave])
    attrs_sem_marcador["explicit"] = ""
    attrs_sem_marcador["ExplicitFlag"] = ""
    track_stem = _safe_stem(
        _formatar(track_stem_source, attrs_sem_marcador), legacy_charmap
    )
    if not track_stem:
        raise ValueError("o formato da faixa produziu um nome vazio")
    # Marcador único e idempotente: explícita (advisory/RATING/TITLE)
    # ganha exatamente um 🅴 mesmo se o nome original não tinha ou o
    # template salvo não tem {explicit}; "01. X 🅴" nunca vira
    # "01. X 🅴 🅴"; limpa com evidência perde o marcador final; sem
    # evidência só colapsa repetição, sem inventar nem apagar.
    evidencia = attrs.get("_evidencia_explicita", "ausente")
    if evidencia not in (True, False, None):
        evidencia = (
            True
            if (
                attrs.get("explicit")
                or attrs.get("ExplicitFlag")
                or evidencia_explicita({"TITLE": attrs.get("track_title")}) is True
            )
            else None
        )
    track_stem = stem_com_marcador(track_stem, evidencia)
    disc_count = _number(str(attrs.get("disc_count", "")), 1)
    disc_number = _number(str(attrs.get("disc_number", "")), 1)
    if not multiple_disc_one_dir and disc_count > 1:
        disc_folder = _safe_stem(
            f"{multiple_disc_prefix} {disc_number:02d}", legacy_charmap
        )
        track_stem = os.path.join(disc_folder or f"CD {disc_number:02d}", track_stem)
    track_stem = _limit_path(track_stem)
    destination = os.path.abspath(
        os.path.join(root_dir, track_stem + Path(source).suffix)
    )
    if root_real is None:
        root_real = os.path.realpath(root)
    destination_real = os.path.realpath(destination)
    try:
        common = os.path.normcase(os.path.commonpath((root_real, destination_real)))
        within_root = common == os.path.normcase(root_real)
    except ValueError:
        within_root = False
    if not within_root:
        raise ValueError("o formato produziria um caminho fora da pasta da biblioteca")
    return destination


def _album_root(source: str) -> str:
    """Pasta do álbum: o pai, se a faixa mora numa subpasta ``CD 01``."""
    folder = os.path.dirname(source)
    if is_disc_folder(os.path.basename(folder)):
        return os.path.dirname(folder)
    return folder


def _indice_relacionados(
    pasta: str,
) -> dict[str, list[tuple[str, str, bool]]]:
    """Índice stem dobrado -> [(nome, sufixo original, é arquivo comum)].

    Montado uma vez por pasta (``os.scandir``, tipo vindo da entrada):
    antes cada faixa varria a pasta inteira testando os 10 sufixos
    contra cada nome. Cada nome entra em TODAS as interpretações
    válidas dele -- ``Faixa.missing.txt`` é sidecar de ``Faixa.flac``
    (sufixo ``.missing.txt``, o mais longo primeiro na consulta) e
    também de ``Faixa.missing.flac`` (sufixo ``.txt``), como na
    varredura antiga, que só casava o sufixo se o stem restante fosse
    o da faixa; duas faixas reivindicando o mesmo arquivo continuam
    caindo na detecção de origem duplicada do plano. A chave é o stem
    em ``casefold`` e o sufixo guardado é o pedaço original do nome
    (com a caixa dele), cortado pelo final: casefold pode mudar o
    comprimento (ß/ﬀ), então cortar pelo tamanho do stem erraria o
    resto. Capa reservada do álbum nunca entra (ex.: ``Cover.flac``
    não ganha ``cover.jpg`` de faixa). Symlink/pasta com nome de
    sidecar entra marcado como não-comum: quem chama avisa que ficou,
    como antes.
    """
    sufixos = SIDECAR_SUFFIXES + _CAPA_FAIXA_EXTENSOES
    indice: dict[str, list[tuple[str, str, bool]]] = {}
    try:
        with os.scandir(pasta) as entradas:
            lista = sorted(entradas, key=lambda entrada: entrada.name)
    except OSError:
        return indice
    for entrada in lista:
        nome = entrada.name
        dobrado = nome.casefold()
        if dobrado in _CAPAS_ALBUM_RESERVADAS:
            continue  # capa do álbum, não da faixa (ex.: ``Cover.flac``)
        casamentos = [
            sufixo
            for sufixo in sufixos
            if len(nome) > len(sufixo) and dobrado.endswith(sufixo)
        ]
        if not casamentos:
            continue
        try:
            # Arquivo comum sem seguir link: symlink (válido ou
            # quebrado) e pasta ficam, como na varredura antiga
            # (``islink`` ou não-``isfile``). Uma vez por entrada,
            # mesmo com duas interpretações do nome.
            comum = entrada.is_file(follow_symlinks=False)
        except OSError:
            comum = False
        for sufixo in casamentos:
            stem = nome[: len(nome) - len(sufixo)]
            resto = nome[len(nome) - len(sufixo) :]
            indice.setdefault(stem.casefold(), []).append((nome, resto, comum))
    return indice


def _relacionados_da_faixa(
    source: str,
    destination: str,
    indices: dict[str, dict[str, list[tuple[str, str, bool]]]],
    grafias_audio: set[str] | None = None,
) -> tuple[list[tuple[str, str]], list[str]]:
    """Sidecars do mesmo stem e os que ficam (symlink/pasta).

    Devolve ``([(origem, destino)], [origens que ficam])``, na ordem
    alfabética dos nomes (a mesma da varredura antiga). O sufixo
    original (com a caixa dele) é preservado no destino. Com faixa
    rival cujo stem só difere na caixa (``Faixa.flac`` x
    ``faixa.flac``, volume sensível) ou duplicata do mesmo sufixo
    em grafias distintas, o pareamento é pela grafia exata: agrupar
    pela caixa dobrada punha as duas letras no mesmo destino (ou
    roubava a da rival) e bloqueava/perdia arquivo. Sem rival nem
    duplicata, sidecar único com caixa diferente acompanha.
    ``grafias_audio`` são os stems exatos de áudio da pasta.
    """
    pasta = os.path.dirname(source)
    stem = os.path.splitext(os.path.basename(source))[0]
    dest_stem = os.path.splitext(destination)[0]
    if pasta not in indices:
        indices[pasta] = _indice_relacionados(pasta)
    candidatos = indices[pasta].get(stem.casefold(), [])
    rival = any(
        grafia != stem and grafia.casefold() == stem.casefold()
        for grafia in (grafias_audio or ())
    )
    grafias_por_sufixo: dict[str, set[str]] = {}
    for nome, resto, _comum in candidatos:
        grafias_por_sufixo.setdefault(resto.casefold(), set()).add(
            nome[: len(nome) - len(resto)]
        )
    encontrados: list[tuple[str, str]] = []
    ficam: list[str] = []
    for nome, resto, comum in candidatos:
        stem_sidecar = nome[: len(nome) - len(resto)]
        if stem_sidecar != stem and (
            rival or len(grafias_por_sufixo[resto.casefold()]) > 1
        ):
            continue  # é da faixa rival (ou duplicata): fica no lugar
        origem = os.path.join(pasta, nome)
        if not comum:
            ficam.append(origem)
            continue
        destino = dest_stem + resto
        if os.path.normcase(os.path.abspath(origem)) != os.path.normcase(
            os.path.abspath(destino)
        ):
            encontrados.append((origem, destino))
    return encontrados, ficam


def _pastas_vazias_previstas(
    root: str, moves: list[dict[str, str]], avisos: list[dict[str, str]]
) -> tuple[list[str], list[dict[str, Any]]]:
    """Pastas que esta execução esvaziaria e as mantidas com sobra.

    Candidatas: pastas de origem dos movimentos e os pais até, sem
    incluir, a raiz. Simula o que sobra em cada uma (saídas, chegadas e
    subpastas removíveis de baixo para cima): vazia de verdade entra em
    ``seriam_removidas``; sobrando só o que não acompanhou (desconhecido,
    lixo de SO, álbum parcial, pasta vazia pré-existente), entra em
    ``mantidas`` com o motivo. Pasta que continua com outro álbum ou
    recebe destino novo não é nem removida nem "mantida com sobra".
    Raiz e symlink nunca são removidos.
    """
    root_abs = os.path.abspath(root)

    def dentro(pasta: str) -> bool:
        try:
            return (
                os.path.commonpath((root_abs, pasta)) == root_abs and pasta != root_abs
            )
        except ValueError:
            return False

    candidatas: set[str] = set()
    for item in moves:
        origem_dir = os.path.dirname(item["source"])
        if os.path.normcase(origem_dir) == os.path.normcase(
            os.path.dirname(item["destination"])
        ):
            continue  # renomeação na mesma pasta não esvazia nada
        pasta = origem_dir
        while dentro(pasta):
            candidatas.add(pasta)
            pasta = os.path.dirname(pasta)
    if not candidatas:
        return [], []

    fontes_aviso = {os.path.normcase(os.path.abspath(a["source"])) for a in avisos}
    # Listagem de cada pasta uma vez só (candidatas e sobras repetem
    # as mesmas pastas em biblioteca grande).
    _listagens: dict[str, list[str] | None] = {}

    def listar(pasta: str) -> list[str] | None:
        if pasta not in _listagens:
            try:
                _listagens[pasta] = os.listdir(pasta)
            except OSError:
                _listagens[pasta] = None
        return _listagens[pasta]

    _sobra_memo: dict[str, bool] = {}
    # Pastas de álbum que mudam parcialmente: o que ficar nelas é sobra.
    raizes_album = {
        os.path.normcase(_album_root(item["source"]))
        for item in moves
        if item.get("tipo") == "faixa"
    }

    def eh_sobra(caminho: str, mantidas: set[str], profundidade: int = 0) -> bool:
        chave = os.path.normcase(os.path.abspath(caminho))
        if chave in fontes_aviso or chave in mantidas:
            return True
        # Memo só no nível inicial: as candidatas são processadas de
        # baixo para cima, então uma sobra já decidida não muda quando
        # uma pasta mais rasa entra em ``mantidas`` depois.
        if profundidade == 0 and chave in _sobra_memo:
            return _sobra_memo[chave]
        resultado = _eh_sobra(caminho, mantidas, profundidade)
        if profundidade == 0:
            _sobra_memo[chave] = resultado
        return resultado

    def _eh_sobra(caminho: str, mantidas: set[str], profundidade: int) -> bool:
        if os.path.islink(caminho) or _eh_lixo_so(os.path.basename(caminho)):
            return True
        if os.path.isdir(caminho):
            entradas = listar(caminho)
            if entradas is None:
                return True
            if not entradas:
                return True  # vazia pré-existente alheia
            # Subpasta que só tem sobra (ex.: Extras/desconhecido) é sobra.
            return profundidade < 8 and all(
                eh_sobra(os.path.join(caminho, nome), mantidas, profundidade + 1)
                for nome in entradas
            )
        # Arquivo que ficou numa pasta de álbum que mudou (parcial/avisado).
        pasta = os.path.dirname(caminho)
        while True:
            if os.path.normcase(pasta) in raizes_album:
                return True
            pai = os.path.dirname(pasta)
            if pai == pasta or (
                not dentro(pai) and os.path.normcase(pai) not in raizes_album
            ):
                return os.path.normcase(pasta) in raizes_album
            pasta = pai

    # Saídas/chegadas indexadas por pasta numa passagem só: sem isso a
    # previsão é quadrática em bibliotecas grandes (devin tidal PR #137).
    saidas: dict[str, set[str]] = {}
    chegadas_por_pasta: dict[str, set[str]] = {}
    for item in moves:
        saidas.setdefault(os.path.dirname(item["source"]), set()).add(
            os.path.basename(item["source"])
        )
        filho = item["destination"]
        pai = os.path.dirname(filho)
        while dentro(pai):
            chegadas_por_pasta.setdefault(pai, set()).add(os.path.basename(filho))
            filho, pai = pai, os.path.dirname(pai)

    seriam: list[str] = []
    mantidas: list[dict[str, Any]] = []
    removiveis: set[str] = set()
    mantidas_chaves: set[str] = set()
    for pasta in sorted(candidatas, key=lambda p: p.count(os.sep), reverse=True):
        if os.path.islink(pasta):
            mantidas.append(
                {
                    "pasta": pasta,
                    "motivo": "link simbólico nunca é apagado",
                    "sobrou": [],
                }
            )
            mantidas_chaves.add(os.path.normcase(pasta))
            continue
        nomes_atuais = listar(pasta)
        if nomes_atuais is None:
            continue
        atuais = {nome: os.path.join(pasta, nome) for nome in nomes_atuais}
        sobra = dict(atuais)
        for nome in saidas.get(pasta, ()):
            sobra.pop(nome, None)
        for nome, caminho in list(sobra.items()):
            if os.path.normcase(caminho) in removiveis:
                del sobra[nome]
        chegadas = chegadas_por_pasta.get(pasta, set())
        for nome in chegadas:
            sobra.setdefault(nome, os.path.join(pasta, nome))
        if not sobra:
            seriam.append(pasta)
            removiveis.add(os.path.normcase(pasta))
        elif not chegadas and all(
            eh_sobra(caminho, mantidas_chaves) for caminho in sobra.values()
        ):
            nomes = sorted(sobra)
            mantidas.append(
                {
                    "pasta": pasta,
                    "motivo": "sobrou o que não acompanhou: "
                    + ", ".join(nomes[:4])
                    + ("…" if len(nomes) > 4 else ""),
                    "sobrou": nomes,
                }
            )
            mantidas_chaves.add(os.path.normcase(pasta))
    return seriam, mantidas


def _remover_pastas_vazias(
    root: str, previstas: list[str]
) -> tuple[list[str], list[dict[str, Any]]]:
    """``os.rmdir`` revalidando na hora; sobrou algo, a pasta fica e é dita."""
    root_abs = os.path.abspath(root)
    removidas: list[str] = []
    mantidas: list[dict[str, Any]] = []
    for pasta in previstas:  # já vem de baixo para cima
        if os.path.abspath(pasta) == root_abs or os.path.islink(pasta):
            mantidas.append(
                {
                    "pasta": pasta,
                    "motivo": "raiz/link simbólico nunca é apagado",
                    "sobrou": [],
                }
            )
            continue
        try:
            sobrou = sorted(os.listdir(pasta))
        except FileNotFoundError:
            continue  # já sumiu: nada a fazer
        except OSError as exc:
            mantidas.append(
                {
                    "pasta": pasta,
                    "motivo": f"não foi possível conferir: {exc}",
                    "sobrou": [],
                }
            )
            continue
        if sobrou:
            mantidas.append(
                {
                    "pasta": pasta,
                    "motivo": "sobrou o que não acompanhou: "
                    + ", ".join(sobrou[:4])
                    + ("…" if len(sobrou) > 4 else ""),
                    "sobrou": sobrou,
                }
            )
            continue
        try:
            os.rmdir(pasta)
            removidas.append(pasta)
        except OSError as exc:
            mantidas.append(
                {
                    "pasta": pasta,
                    "motivo": f"não foi possível apagar: {exc}",
                    "sobrou": [],
                }
            )
    return removidas, mantidas


def _pastas_criadas_previstas(root: str, moves: list[dict[str, str]]) -> list[str]:
    """Pastas de destino que ainda não existem (p/ journal e undo).

    ``isdir`` uma vez por pasta distinta: álbum inteiro compartilha
    os ancestrais do destino.
    """
    root_abs = os.path.abspath(root)
    criadas: set[str] = set()
    existe: dict[str, bool] = {}
    for item in moves:
        pasta = os.path.dirname(item["destination"])
        while pasta != root_abs and pasta not in criadas:
            try:
                if os.path.commonpath((root_abs, pasta)) != root_abs:
                    break
            except ValueError:
                break
            if pasta not in existe:
                existe[pasta] = os.path.isdir(pasta)
            if existe[pasta]:
                break
            criadas.add(pasta)
            pasta = os.path.dirname(pasta)
    return sorted(criadas, key=lambda p: p.count(os.sep), reverse=True)


def _so_muda_caixa(origem: str, destino: str) -> bool:
    """Renomeação só de capitalização na mesma pasta, em volume que
    ignora caixa (APFS/NTFS): o destino já resolve para a própria
    origem, então atalho para ela continua válido (devin PR #95).
    Em volume sensível à caixa o destino não existe e devolve False;
    entrada distinta com a grafia do destino (hardlink) também."""
    if os.path.dirname(os.path.abspath(origem)) != os.path.dirname(
        os.path.abspath(destino)
    ):
        return False
    nome_origem = os.path.basename(origem)
    nome_destino = os.path.basename(destino)
    if nome_origem == nome_destino or (
        nome_origem.casefold() != nome_destino.casefold()
    ):
        return False
    try:
        if nome_destino in os.listdir(os.path.dirname(origem)):
            return False
        return os.path.samefile(origem, destino)
    except OSError:
        return False


def _plan_moves(
    root: str,
    folder_format: str,
    track_format: str,
    *,
    multiple_disc_track_format: str,
    multiple_disc_prefix: str,
    multiple_disc_one_dir: bool,
    legacy_charmap: bool,
    include_playlists: bool,
    artists_with_comma: Any = (),
) -> dict[str, Any]:
    """Plano seguro: conflito/erro numa pasta bloqueia o álbum inteiro.

    Cada movimento sai classificado em ``tipo``: ``faixa``,
    ``relacionado_faixa`` ou ``relacionado_album``. Desconhecido/lixo de
    SO não entra no plano: vira ``avisos`` e mantém a pasta.
    """
    audio = _audio_files(root, include_playlists)
    planned: list[dict[str, str]] = []
    errors: list[dict[str, str]] = []
    avisos: list[dict[str, str]] = []
    audit: dict[str, dict[str, Any]] = {}
    blocked_roots: set[str] = set()
    album_dirs: dict[str, set[str]] = {}
    album_root_paths: dict[str, str] = {}
    # Índice de relacionados por pasta (stem dobrado), montado 1x/pasta.
    indices_relacionados: dict[str, dict[str, list[tuple[str, str, bool]]]] = {}
    # Grafias exatas de áudio por pasta: rival que só difere na caixa
    # torna o pareamento de sidecar exato (ver _relacionados_da_faixa).
    grafias_audio_por_pasta: dict[str, set[str]] = {}
    for _audio in audio:
        grafias_audio_por_pasta.setdefault(os.path.dirname(_audio), set()).add(
            os.path.splitext(os.path.basename(_audio))[0]
        )
    # Cache da pasta de destino do álbum: o process_folder_format_
    # with_subdirs relista a raiz da biblioteca a cada chamada
    # (conferência de colisão do 1º nível) e era chamado 2x/faixa.
    # A chave é a pasta de origem + só os campos que o folder_format
    # realmente usa -- faixa do mesmo álbum com título/número
    # diferentes reaproveita, álbum com destino diferente (campos
    # diferentes) não mistura.
    pasta_destino_cache: dict[tuple[Any, ...], str] = {}

    def _campos_do_template(template: str) -> set[str]:
        campos: set[str] = set()
        for _literal, campo, spec, _conv in _Formatter().parse(template):
            if campo:
                campos.add(campo.split(".")[0].split("[")[0])
            if spec:
                # Placeholder aninhado na especificação ({artist:{width}}).
                campos |= _campos_do_template(spec)
        return campos

    try:
        campos_pasta = tuple(sorted(_campos_do_template(folder_format)))
    except ValueError:
        campos_pasta = ()
    root_real = os.path.realpath(root)
    # Origens indexadas pela chave do álbum (devin PR #95: sem revarrer
    # a biblioteca inteira para cada álbum ao decidir se ele sai inteiro)
    # e destino de cada subpasta de disco, p/ os ativos dela seguirem as
    # faixas mesmo trocando o prefixo (``CD 01`` -> ``Disco 01``).
    fontes_por_raiz: dict[str, list[str]] = {}
    destino_por_disco: dict[str, dict[str, set[str]]] = {}

    def key(path: str) -> str:
        return os.path.normcase(os.path.abspath(path))

    # Faixa que é link simbólico nunca é movida (devin PR #95: entre
    # volumes a cópia seguiria o link e o undo devolveria arquivo comum,
    # não o link). Fica no lugar, com aviso, antes de ler tags; as
    # demais faixas do álbum seguem e os relacionados do álbum ficam
    # (álbum parcial), mantendo a pasta.
    audio_original = audio
    links_audio: list[str] = []
    audio_real: list[str] = []
    # Chave da pasta do álbum por fonte, calculada uma vez (antes
    # _album_root+abspath repetiam em cada passada).
    raiz_por_fonte: dict[str, str] = {}
    for _fonte in audio:
        _raiz = _album_root(_fonte)
        _raiz_chave = key(_raiz)
        raiz_por_fonte[_fonte] = _raiz_chave
        album_root_paths.setdefault(_raiz_chave, _raiz)
        fontes_por_raiz.setdefault(_raiz_chave, []).append(_fonte)
        if os.path.islink(_fonte):
            links_audio.append(_fonte)
            motivo = (
                "faixa é link simbólico; ficou no lugar (nunca é movida nem apagada)"
            )
            avisos.append(
                {
                    "source": _fonte,
                    "reason": motivo,
                    "_root": _raiz_chave,
                }
            )
            audit[key(_fonte)] = {
                "source": _fonte,
                "destination": None,
                "source_dir": os.path.dirname(_fonte),
                "status": "skipped",
                "reason": motivo,
                # Pulada por política, não por erro: aviso basta, o
                # comando não sai com código de falha (devin PR #95).
                "sem_erro": True,
            }
        else:
            audio_real.append(_fonte)
    audio = audio_real

    # Primeira passada: attrs de todas as faixas, para a pasta de
    # cada álbum sair do AGREGADO real sondado dos arquivos do
    # álbum inteiro (cálculo do núcleo #137). Álbum misto NÃO se
    # divide por qualidade: uma pasta só preserva o álbum como
    # unidade -- ordem das faixas, capa e booklet juntos -- e a
    # etiqueta da pasta lista as qualidades reais distintas
    # (misto [FLAC 24/192 · 24/96]) sem prometer o teto da maior;
    # dividir quebraria o álbum em pastas parciais, cada uma
    # fingindo ser o álbum com só parte das faixas. Vale também
    # multi-disco com qualidades diferentes entre discos (#95).
    _attrs_por_fonte: dict[str, dict[str, Any]] = {}
    _fontes_por_pasta: dict[str, list[str]] = {}
    for _fonte in audio:
        _fontes_por_pasta.setdefault(raiz_por_fonte[_fonte], []).append(_fonte)
        try:
            _attrs = metadata_for_file(_fonte, artists_with_comma)
        except Exception:
            # A segunda passada relê e registra o erro no plano; a
            # sonda do agregado ainda tenta o arquivo direto.
            continue
        _attrs_por_fonte[key(_fonte)] = _attrs

    def _sondar_organize(caminho: str) -> Any:
        # Probe já feito na leitura de tags (sem reabrir o arquivo);
        # fonte que falhou ali sonda o arquivo real agora.
        attrs = _attrs_por_fonte.get(key(caminho))
        if attrs is not None:
            return attrs.get("_qualidade_real")
        return qualidade_do_arquivo(caminho)

    _agregado_por_pasta = {
        chave: agregado_de_arquivos(fontes, sondar=_sondar_organize)
        for chave, fontes in _fontes_por_pasta.items()
    }

    for source in audio:
        source_dir = os.path.dirname(source)
        source_key = key(source)
        root_key = raiz_por_fonte[source]
        try:
            attrs = _attrs_por_fonte.get(source_key) or metadata_for_file(
                source, artists_with_comma
            )
            attrs_pasta = dict(attrs)
            # Pasta só com o 1º artista principal ({artist} e
            # {album_artist} do folder_format), igual ao download;
            # o nome do arquivo (attrs) mantém todos os artistas.
            _artista_pasta = attrs.get("_artista_pasta")
            if _artista_pasta:
                attrs_pasta["artist"] = _artista_pasta
                attrs_pasta["album_artist"] = _artista_pasta
                attrs_pasta["albumartist"] = _artista_pasta
            _agregado = _agregado_por_pasta.get(root_key)
            if _agregado is not None and _agregado.distintas:
                attrs_pasta.update(valores_template_agregado(_agregado))
            if not attrs.get("track_title") or not attrs.get("album_title"):
                raise ValueError(
                    "tags TITLE/ALBUM ausentes; não é seguro calcular o destino"
                )
            # Valida placeholder desconhecido antes do cache, com o
            # mesmo erro de antes (o process_folder sozinho só avisaria
            # e usaria o texto literal).
            _formatar(folder_format, attrs_pasta)
            _chave_pasta = (
                root_key,
                tuple((campo, repr(attrs_pasta.get(campo))) for campo in campos_pasta),
            )
            album_dir = pasta_destino_cache.get(_chave_pasta)
            if album_dir is None:
                album_dir = process_folder_format_with_subdirs(
                    folder_format, attrs_pasta, root, legacy_charmap=legacy_charmap
                )
                pasta_destino_cache[_chave_pasta] = album_dir
            destination = _formatted_destinations(
                root,
                source,
                attrs,
                folder_format,
                track_format,
                legacy_charmap,
                multiple_disc_track_format,
                multiple_disc_prefix,
                multiple_disc_one_dir,
                attrs_pasta=attrs_pasta,
                album_dir=album_dir,
                root_real=root_real,
            )
            album_dirs.setdefault(root_key, set()).add(key(album_dir))
            if is_disc_folder(os.path.basename(source_dir)):
                relativo_destino = os.path.relpath(
                    os.path.dirname(destination), album_dir
                )
                if relativo_destino != ".":
                    destino_por_disco.setdefault(root_key, {}).setdefault(
                        key(source_dir), set()
                    ).add(relativo_destino)
            changed = source_key != key(destination)
            audit[source_key] = {
                "source": source,
                "destination": destination,
                "source_dir": source_dir,
                "status": "changed" if changed else "unchanged",
            }
            if changed:
                planned.append(
                    {
                        "source": source,
                        "destination": destination,
                        "tipo": "faixa",
                        "_root": root_key,
                        "_album_dir": album_dir,
                    }
                )
                sidecars, ficam = _relacionados_da_faixa(
                    source,
                    destination,
                    indices_relacionados,
                    grafias_audio_por_pasta.get(source_dir),
                )
                for sidecar, sidecar_destino in sidecars:
                    planned.append(
                        {
                            "source": sidecar,
                            "destination": sidecar_destino,
                            "tipo": "relacionado_faixa",
                            "_root": root_key,
                            "_album_dir": album_dir,
                        }
                    )
                for sidecar in ficam:
                    avisos.append(
                        {
                            "source": sidecar,
                            "reason": "relacionado da faixa é link "
                            "simbólico/pasta; ficou no lugar",
                            "_root": root_key,
                        }
                    )
        except Exception as exc:
            logger.debug("Não foi possível planejar %s: %s", source, exc, exc_info=True)
            blocked_roots.add(root_key)
            audit[source_key] = {
                "source": source,
                "destination": None,
                "source_dir": source_dir,
                "status": "skipped",
                "reason": str(exc),
            }
            errors.append({"source": source, "reason": str(exc)})

    # Relacionados do álbum: só acompanham se a pasta inteira muda para um
    # destino único. Desconhecido/lixo de SO/symlink/álbum aninhado ficam,
    # com aviso, mantendo a pasta (nunca são movidos nem apagados).
    planned_sources = {key(item["source"]) for item in planned}
    faixas_planejadas = {
        key(item["source"]) for item in planned if item["tipo"] == "faixa"
    }
    # Pastas (e ancestrais até a raiz) que contêm áudio: detecta
    # álbum aninhado. Acima da raiz nunca é consultado; pastas já
    # registradas encerram a subida (álbum inteiro compartilha os
    # ancestrais).
    pastas_com_audio: set[str] = set()
    _raiz_chave = key(root)
    for source in audio_original:
        pasta = os.path.dirname(source)
        while True:
            _chave = key(pasta)
            if _chave in pastas_com_audio:
                break
            pastas_com_audio.add(_chave)
            if _chave == _raiz_chave:
                break
            pai = os.path.dirname(pasta)
            if pai == pasta:
                break
            pasta = pai
    roots = {
        item["_root"]: item["_album_dir"] for item in planned if item["tipo"] == "faixa"
    }
    for root_key, album_dir in roots.items():
        if root_key in blocked_roots:
            continue
        album_root = album_root_paths[root_key]
        if len(album_dirs.get(root_key, set())) != 1:
            errors.append(
                {
                    "source": album_root,
                    "reason": "a pasta contém faixas de álbuns com destinos "
                    "diferentes; relacionados do álbum não foram movidos",
                }
            )
            blocked_roots.add(root_key)
            continue
        if key(album_root) == key(album_dir):
            continue  # só renomeia faixa: relacionados do álbum já estão lá
        if key(album_root) == key(root):
            extras = [
                entrada.path
                for entrada in os.scandir(album_root)
                if key(entrada.path) not in planned_sources
                and not entrada.name.lower().endswith(AUDIO_EXTENSIONS)
            ]
            if extras:
                avisos.append(
                    {
                        "source": album_root,
                        "reason": "arquivos na raiz da biblioteca não "
                        "acompanham o álbum (não dá para saber de qual "
                        "álbum são); ficaram no lugar",
                        "_root": root_key,
                    }
                )
            continue
        # Álbum parcial: faixa deste álbum que fica (já certa/bloqueada)
        # mantém os relacionados do álbum na pasta antiga.
        ficam = [
            source
            for source in fontes_por_raiz.get(root_key, [])
            if key(source) not in faixas_planejadas
        ]
        if ficam:
            avisos.append(
                {
                    "source": album_root,
                    "reason": f"a pasta não muda inteira ({len(ficam)} "
                    "faixa(s) ficam); relacionados do álbum ficaram "
                    "no lugar",
                    "_root": root_key,
                }
            )
            continue
        for current, dirs, files in os.walk(album_root):
            mantidas_dirs = []
            for nome_dir in sorted(dirs):
                caminho_dir = os.path.join(current, nome_dir)
                if os.path.islink(caminho_dir):
                    avisos.append(
                        {
                            "source": caminho_dir,
                            "reason": "link simbólico ficou no lugar "
                            "(nunca é movido nem apagado)",
                            "_root": root_key,
                        }
                    )
                elif nome_dir.startswith(".") or _eh_lixo_so(nome_dir):
                    avisos.append(
                        {
                            "source": caminho_dir,
                            "reason": "pasta oculta/de sistema ficou no "
                            "lugar, mantendo a pasta do álbum",
                            "_root": root_key,
                        }
                    )
                elif key(caminho_dir) in pastas_com_audio and not is_disc_folder(
                    nome_dir
                ):
                    # Fronteira de álbum vence o nome: ``Scans``/``Artwork``
                    # com faixas próprias é outro álbum, não arte deste
                    # (devin PR #95).
                    avisos.append(
                        {
                            "source": caminho_dir,
                            "reason": "álbum aninhado ficou no lugar "
                            "(não é relacionado deste álbum)",
                            "_root": root_key,
                        }
                    )
                else:
                    mantidas_dirs.append(nome_dir)
            dirs[:] = mantidas_dirs
            for name in sorted(files):
                asset = os.path.abspath(os.path.join(current, name))
                if key(asset) in planned_sources or name.lower().endswith(
                    AUDIO_EXTENSIONS
                ):
                    continue
                if os.path.islink(asset):
                    avisos.append(
                        {
                            "source": asset,
                            "reason": "link simbólico ficou no lugar "
                            "(nunca é movido nem apagado)",
                            "_root": root_key,
                        }
                    )
                    continue
                if _eh_lixo_so(name):
                    avisos.append(
                        {
                            "source": asset,
                            "reason": "lixo de sistema/temporário ficou "
                            "no lugar, mantendo a pasta",
                            "_root": root_key,
                        }
                    )
                    continue
                relative = os.path.relpath(asset, album_root)
                if not _eh_relacionado_album(name, relative):
                    avisos.append(
                        {
                            "source": asset,
                            "reason": "arquivo desconhecido ficou no "
                            "lugar, mantendo a pasta",
                            "_root": root_key,
                        }
                    )
                    continue
                destino_relativo = relative
                partes_rel = relative.split(os.sep)
                if len(partes_rel) > 1 and is_disc_folder(partes_rel[0]):
                    discos_destino = destino_por_disco.get(root_key, {}).get(
                        key(os.path.join(album_root, partes_rel[0])), set()
                    )
                    if len(discos_destino) > 1:
                        # Subpasta reúne faixas de vários discos: a ordem
                        # dos nomes não diz de quem é o ativo; fica, com
                        # aviso, em vez de ir para o CD errado (devin
                        # tidal PR #139). No achatado (one_dir) o destino
                        # é a raiz e este conjunto fica vazio.
                        avisos.append(
                            {
                                "source": asset,
                                "reason": "subpasta de disco reúne faixas de "
                                "vários discos; relacionado ficou no lugar "
                                "(não dá para saber o disco dele)",
                                "_root": root_key,
                            }
                        )
                        continue
                    if discos_destino:
                        destino_relativo = os.path.join(
                            next(iter(discos_destino)), *partes_rel[1:]
                        )
                if multiple_disc_one_dir:
                    # Álbum achatado: ativo guardado na subpasta do disco
                    # acompanha para a raiz do álbum, sem recriar ``CD 01``
                    # (colisão entre discos bloqueia, sem sobrescrever).
                    partes = relative.split(os.sep)
                    if len(partes) > 1 and is_disc_folder(partes[0]):
                        destino_relativo = os.path.join(*partes[1:])
                destination = os.path.abspath(os.path.join(album_dir, destino_relativo))
                if key(asset) == key(destination):
                    continue
                try:
                    within_root = key(
                        os.path.commonpath((root_real, os.path.realpath(destination)))
                    ) == key(root_real)
                except ValueError:
                    within_root = False
                if not within_root:
                    errors.append(
                        {
                            "source": asset,
                            "reason": "o destino do arquivo acompanhante "
                            "ficaria fora da biblioteca",
                        }
                    )
                    blocked_roots.add(root_key)
                    continue
                planned.append(
                    {
                        "source": asset,
                        "destination": destination,
                        "tipo": "relacionado_album",
                        "_root": root_key,
                        "_album_dir": album_dir,
                    }
                )
                planned_sources.add(key(asset))

    # Link preservado apontando para faixa que seria movida quebraria
    # com a mudança: bloqueia o álbum da faixa referenciada, sem tocar
    # no link (devin PR #95). Relativo, absoluto e biblioteca acessada
    # por link caem no realpath dos dois lados.
    _faixas_planejadas = [item for item in planned if item["tipo"] == "faixa"]
    _real_por_faixa = {
        id(item): os.path.realpath(item["source"]) for item in _faixas_planejadas
    }
    faixas_por_origem = {
        key(_real_por_faixa[id(item)]): item for item in _faixas_planejadas
    }

    # Índice por grafia dobrada: só candidatos com o mesmo caminho a
    # menos da caixa/acento são conferidos, sem varrer todas as faixas
    # por atalho (devin tidal PR #139).
    def grafia(caminho: str) -> str:
        # NFC + casefold: no APFS, acento composto e decomposto são a
        # mesma entrada (devin tidal PR #139).
        return unicodedata.normalize("NFC", key(caminho)).casefold()

    faixas_por_grafia: dict[str, list[dict[str, str]]] = {}
    for item in _faixas_planejadas:
        faixas_por_grafia.setdefault(grafia(_real_por_faixa[id(item)]), []).append(item)
    for link in links_audio:
        alvo = os.path.realpath(link)
        referenciada = faixas_por_origem.get(key(alvo))
        if referenciada is None:
            # APFS que ignora caixa: o alvo pode ter grafia diferente da
            # faixa e o realpath mantém a grafia do link. Só a mesma
            # entrada (mesma pasta, nome a menos da caixa/acento)
            # confirmada pela identidade bloqueia — hardlink em outra
            # pasta/nome é outra entrada e continua válido se esta
            # mover (devin tidal PR #139).
            for item in faixas_por_grafia.get(grafia(alvo), []):
                origem = _real_por_faixa[id(item)]
                if grafia(os.path.dirname(origem)) != grafia(os.path.dirname(alvo)):
                    continue
                if grafia(os.path.basename(origem)) != grafia(os.path.basename(alvo)):
                    continue
                try:
                    # Mesma entrada, não só mesmo arquivo: pai tem que
                    # ser o mesmo diretório e, em volume sensível à
                    # caixa, o nome do alvo não pode existir como
                    # entrada distinta da origem (hardlinks que só
                    # diferem na caixa/acento — devin PR #96). No APFS
                    # a listagem só traz a grafia guardada.
                    if not os.path.samefile(
                        os.path.dirname(alvo), os.path.dirname(origem)
                    ):
                        continue
                    nome_alvo = os.path.basename(alvo)
                    if nome_alvo != os.path.basename(
                        origem
                    ) and nome_alvo in os.listdir(os.path.dirname(origem)):
                        continue
                    if os.path.samefile(link, item["source"]):
                        referenciada = item
                        break
                except OSError:
                    continue
        if referenciada is None or _so_muda_caixa(
            referenciada["source"], referenciada["destination"]
        ):
            continue
        blocked_roots.add(referenciada["_root"])
        errors.append(
            {
                "source": link,
                "reason": "link simbólico aponta para faixa que seria "
                f"movida ({os.path.basename(referenciada['source'])}); "
                "álbum bloqueado para não quebrar o link",
            }
        )

    # Conflitos: dois arquivos para o mesmo destino (caixa-insensível, p/
    # Windows/APFS), destino ocupado por quem não está no plano, ou a
    # mesma origem planejada duas vezes. Bloqueia o álbum inteiro.
    source_keys = {key(item["source"]).casefold() for item in planned}
    by_destination: dict[str, list[dict[str, str]]] = {}
    for item in planned:
        by_destination.setdefault(key(item["destination"]).casefold(), []).append(item)
    by_source: dict[str, list[dict[str, str]]] = {}
    for item in planned:
        by_source.setdefault(key(item["source"]).casefold(), []).append(item)
    for items in by_source.values():
        if len(items) > 1:
            for item in items:
                blocked_roots.add(item["_root"])
                errors.append(
                    {
                        "source": item["source"],
                        "reason": "o mesmo arquivo acompanharia mais de "
                        "uma faixa; álbum bloqueado",
                    }
                )
    for dest_key, items in by_destination.items():
        conflict = len(items) > 1 or (
            os.path.lexists(items[0]["destination"]) and dest_key not in source_keys
        )
        if not conflict:
            continue
        for item in items:
            blocked_roots.add(item["_root"])
            reason = (
                f"mais de um arquivo teria o destino '{item['destination']}'"
                if len(items) > 1
                else f"destino já existe: '{item['destination']}'"
            )
            errors.append({"source": item["source"], "reason": reason})

    # Referências de playlist (.m3u/.m3u8/.playlist_links.json conhecidos)
    # reapontam junto com as faixas movidas -- inclusive quando só o
    # marcador muda o nome, sem troca de template/pasta. Referência
    # conhecida não migrável (symlink/ilegível citando a faixa) bloqueia
    # o álbum dela, como o link preservado acima: a faixa fica no lugar
    # e a playlist não quebra. Replaneja sem o álbum bloqueado até
    # fechar (cada rodada bloqueia ao menos um álbum novo).
    referencias_plano: list[dict[str, Any]] = []
    while True:
        faixas_livres = [
            item
            for item in planned
            if item["tipo"] == "faixa" and item["_root"] not in blocked_roots
        ]
        if not faixas_livres:
            referencias_plano = []
            break
        destinos_arquivos = {
            item["source"]: item["destination"]
            for item in planned
            if item["_root"] not in blocked_roots
        }
        plano_refs, motivo_refs, afetada = planejar_atualizacao_referencias_multiplas(
            [(item["source"], item["destination"]) for item in faixas_livres],
            raizes=(root,),
            destinos_arquivos=destinos_arquivos,
        )
        if not motivo_refs:
            referencias_plano = plano_refs
            break
        alvos = [
            item for item in faixas_livres if key(item["source"]) == key(afetada)
        ] or faixas_livres
        raizes_bloquear = {item["_root"] for item in alvos} - blocked_roots
        if not raizes_bloquear:
            referencias_plano = []
            break
        blocked_roots.update(raizes_bloquear)
        errors.append(
            {
                "source": afetada or root,
                "reason": f"{motivo_refs}; álbum bloqueado para não "
                "quebrar a referência da playlist",
            }
        )

    safe = [
        {k: v for k, v in item.items() if not k.startswith("_")}
        for item in planned
        if item["_root"] not in blocked_roots
    ]
    avisos_limpos = [
        {k: v for k, v in aviso.items() if not k.startswith("_")}
        for aviso in avisos
        if aviso["_root"] not in blocked_roots
    ]
    for record in audit.values():
        if (
            raiz_por_fonte.get(record["source"]) in blocked_roots
            and record["status"] != "skipped"
        ):
            record["status"] = "skipped"
            record.setdefault(
                "reason",
                "a pasta do álbum foi bloqueada para evitar movimentação parcial",
            )
    known = {key(error["source"]) for error in errors}
    for record in audit.values():
        if (
            record["status"] == "skipped"
            and not record.get("sem_erro")
            and key(record["source"]) not in known
        ):
            errors.append(
                {
                    "source": record["source"],
                    "reason": record.get(
                        "reason", "a faixa não pôde ser movida com segurança"
                    ),
                }
            )
    seriam_removidas, pastas_mantidas = _pastas_vazias_previstas(
        root, safe, avisos_limpos
    )
    return {
        "moves": safe,
        "errors": errors,
        "audit": list(audit.values()),
        "avisos": avisos_limpos,
        "pastas_seriam_removidas": seriam_removidas,
        "pastas_mantidas": pastas_mantidas,
        # Plano de referências (bytes antes/depois) + parte serializável
        # p/ o journal/undo.
        "referencias": referencias_plano,
        "referencias_arquivos": [
            {
                "tipo": str(item.get("tipo") or ""),
                "arquivo": str(item["arquivo"]),
                "arquivo_destino": str(item.get("arquivo_destino") or item["arquivo"]),
                # Hashes antes/depois p/ reconciliar interrupção no
                # meio do lote: conteúdo atual igual ao depois =
                # playlist já gravada, mesmo sem o lote marcado.
                "antes_sha256": hashlib.sha256(item["antes"]).hexdigest(),
                "depois_sha256": hashlib.sha256(item["depois"]).hexdigest(),
            }
            for item in referencias_plano
        ],
    }


def _relative_label(root: str, path: str) -> str:
    # Rótulo de exibição: sempre com "/", igual em Windows/Linux/a-Shell.
    relative = os.path.relpath(path, root).replace(os.sep, "/")
    return "raiz da biblioteca" if relative == "." else relative


def _group_moves(
    root: str, moves: list[dict[str, str]]
) -> tuple[
    list[dict[str, str]],
    list[dict[str, str]],
    dict[tuple[str, str], dict[str, list[dict[str, str]]]],
]:
    tracks = [item for item in moves if item.get("tipo") == "faixa"]
    sidecars = [item for item in moves if item.get("tipo") != "faixa"]
    grouped: dict[tuple[str, str], dict[str, list[dict[str, str]]]] = {}
    group_by_stem: dict[str, tuple[str, str]] = {}

    for item in tracks:
        source_dir = os.path.dirname(item["source"])
        destination_dir = os.path.dirname(item["destination"])
        key = (
            _relative_label(root, source_dir),
            _relative_label(root, destination_dir),
        )
        group = grouped.setdefault(key, {"tracks": [], "faixa": [], "album": []})
        group["tracks"].append(item)
        stem = os.path.splitext(item["source"])[0]
        group_by_stem[os.path.normcase(os.path.abspath(stem))] = key

    for item in sidecars:
        source = item["source"]
        group_key = None
        if item.get("tipo") == "relacionado_faixa":
            source_lower = source.lower()
            sufixos = SIDECAR_SUFFIXES + _CAPA_FAIXA_EXTENSOES
            stem = next(
                (
                    source[: -len(suffix)]
                    for suffix in sorted(sufixos, key=len, reverse=True)
                    if source_lower.endswith(suffix)
                ),
                os.path.splitext(source)[0],
            )
            group_key = group_by_stem.get(os.path.normcase(os.path.abspath(stem)))
        if group_key is None:
            group_key = (
                _relative_label(root, os.path.dirname(source)),
                _relative_label(root, os.path.dirname(item["destination"])),
            )
        group = grouped.setdefault(group_key, {"tracks": [], "faixa": [], "album": []})
        chave = "faixa" if item.get("tipo") == "relacionado_faixa" else "album"
        group[chave].append(item)

    return tracks, sidecars, grouped


def _print_move_groups(
    grouped: dict[tuple[str, str], dict[str, list[dict[str, str]]]],
) -> None:
    """Um bloco por grupo de pastas (desenho único)."""
    ap = ui.apresentacao()
    blocos = []
    for (source_dir, destination_dir), group in sorted(grouped.items()):
        mantida = source_dir == destination_dir
        detalhes: list = [
            ui.Par(
                "Faixas",
                len(group["tracks"]),
                f"{len(group['faixa'])} relacionado(s) da faixa · "
                f"{len(group['album'])} do álbum",
            )
        ]
        renamed = [
            item
            for item in group["tracks"]
            if os.path.basename(item["source"]) != os.path.basename(item["destination"])
        ]
        for item in renamed[:3]:
            detalhes.append(
                ui.Par(
                    "Nome",
                    f"{os.path.basename(item['source'])} → "
                    f"{os.path.basename(item['destination'])}",
                )
            )
        if len(renamed) > 3:
            detalhes.append(f"… e mais {len(renamed) - 3} nome(s) alterado(s)")
        blocos.append(
            ui.BlocoItem(
                source_dir if mantida else f"{source_dir} → {destination_dir}",
                status="inalterado" if mantida else "alterado",
                detalhes=detalhes,
            )
        )
    if blocos:
        ap.emitir(ap.blocos_itens(blocos))


def _emit_pastas_e_avisos(
    root: str,
    *,
    pastas_removidas: list[str] | None = None,
    titulo_removidas: str = "Pastas vazias removidas",
    pastas_mantidas: list[dict[str, Any]] | None = None,
    avisos: list[dict[str, str]] | None = None,
) -> None:
    """Seções de pastas vazias/mantidas e do que ficou, com o motivo."""
    ap = ui.apresentacao()
    if pastas_removidas:
        ui.emit("")
        ap.emitir(
            ap.titulo_secao(titulo_removidas),
            ap.lista([_relative_label(root, pasta) for pasta in pastas_removidas]),
        )
    if pastas_mantidas:
        ui.emit("")
        ap.emitir(ap.titulo_secao("Pastas mantidas com sobra"))
        ui.emit("")
        ap.emitir(
            ap.blocos_itens(
                [
                    ui.BlocoItem(
                        _relative_label(root, str(item["pasta"])),
                        status="atencao",
                        detalhes=[ui.Par("Motivo", str(item["motivo"]))],
                    )
                    for item in pastas_mantidas[:8]
                ]
            )
        )
        if len(pastas_mantidas) > 8:
            ui.emit("")
            ap.emitir(
                ap.texto(
                    f"… e mais {len(pastas_mantidas) - 8} pasta(s) mantida(s)",
                    recuo=3,
                )
            )
    if avisos:
        ui.emit("")
        ap.emitir(ap.titulo_secao("Ficam no lugar (avisos)"))
        ui.emit("")
        ap.emitir(
            ap.blocos_itens(
                [
                    ui.BlocoItem(
                        _relative_label(root, aviso["source"]),
                        status="atencao",
                        detalhes=[ui.Par("Motivo", aviso["reason"])],
                    )
                    for aviso in avisos[:8]
                ]
            )
        )
        if len(avisos) > 8:
            ui.emit("")
            ap.emitir(ap.texto(f"… e mais {len(avisos) - 8} aviso(s)", recuo=3))


def _emit_dry_run(
    root: str,
    moves: list[dict[str, str]],
    show_files: bool,
    *,
    avisos: list[dict[str, str]] | None = None,
    pastas_seriam_removidas: list[str] | None = None,
    pastas_mantidas: list[dict[str, Any]] | None = None,
    referencias: int = 0,
) -> tuple[int, int]:
    tracks, sidecars, grouped = _group_moves(root, moves)
    da_faixa = sum(item.get("tipo") == "relacionado_faixa" for item in moves)
    do_album = sum(item.get("tipo") == "relacionado_album" for item in moves)
    ap = ui.apresentacao()
    ap.emitir(
        ap.titulo_secao("Prévia"),
        ap.pares(
            [
                ui.Par("Faixas", len(tracks), "envolvidas na reorganização"),
                ui.Par("Relacionados da faixa", da_faixa, "envolvidos"),
                ui.Par("Relacionados do álbum", do_album, "envolvidos"),
                ui.Par(
                    "Pastas vazias que seriam removidas",
                    len(pastas_seriam_removidas or []),
                ),
                ui.Par("Pastas mantidas com sobra", len(pastas_mantidas or [])),
                ui.Par("Avisos (ficam no lugar)", len(avisos or [])),
                ui.Par(
                    "Referências de playlist",
                    referencias,
                    "arquivo(s) reapontado(s) junto",
                ),
            ]
        ),
    )
    if grouped:
        ui.emit("")
        _print_move_groups(grouped)
    _emit_pastas_e_avisos(
        root,
        pastas_removidas=pastas_seriam_removidas,
        titulo_removidas="Pastas vazias que seriam removidas",
        pastas_mantidas=pastas_mantidas,
        avisos=avisos,
    )
    if show_files and moves:
        ui.emit("")
        ap.emitir(
            ap.titulo_secao("Detalhes por arquivo"),
            ap.lista(
                [
                    f"{os.path.relpath(item['source'], root).replace(os.sep, '/')} → "
                    f"{os.path.relpath(item['destination'], root).replace(os.sep, '/')}"
                    for item in moves
                ]
            ),
        )
    return len(tracks), len(sidecars)


def _atomic_json(path: str, data: dict[str, Any]) -> None:
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=".~tmp_", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temp_path, path)
    except BaseException:
        try:
            os.remove(temp_path)
        except OSError:
            logger.debug(
                "Não foi possível remover o JSON temporário %s",
                temp_path,
                exc_info=True,
            )
        raise


def _new_run_dir(base_dir: str) -> tuple[str, str]:
    base = os.path.join(base_dir, JOURNAL_DIRNAME)
    os.makedirs(base, exist_ok=True)
    stem = time.strftime("%Y%m%d_%H%M%S")
    run_id = stem
    suffix = 1
    while os.path.exists(os.path.join(base, run_id)):
        suffix += 1
        run_id = f"{stem}_{suffix}"
    run_dir = os.path.join(base, run_id)
    os.makedirs(run_dir)
    return run_id, run_dir


def _journal_file(run_dir: str) -> str:
    return os.path.join(run_dir, "journal.json")


def _state_file(run_dir: str) -> str:
    return os.path.join(run_dir, "state.jsonl")


# Journal append-only (2026-12-23): ``journal.json`` é o cabeçalho +
# plano, gravado uma única vez (atômico) antes do primeiro movimento;
# cada transição posterior é UMA linha JSON anexada a ``state.jsonl``
# com flush+fsync -- custo constante por movimento, em vez de
# reescrever o journal inteiro (O(M²), 95-97% do tempo medido).
# Formato das linhas:
#   {"i": <índice do movimento>, "state": "staged"|"done"}
#   {"i": <índice>, "undo_state": "undo_staged"|"undone",
#    "undo_temp": "<caminho>"}        (undo_temp só no undo_staged)
#   {"status": "concluida"|"desfeita"|"undo_parcial"|...,
#    "pastas_removidas": [...], "pastas_mantidas": [...]}
# A leitura funde cabeçalho + linhas na ordem. Journal antigo (só
# ``journal.json``, estados embutidos nos movimentos) lê igual e o
# undo nele anexa ``state.jsonl`` do mesmo jeito. Kill/crash no meio
# de um append deixa no máximo a última linha truncada: ela é
# ignorada na leitura e o estado vale o da linha anterior completa
# (o arquivo em si é localizado pelo ``_current_location``, que
# confere onde ele realmente está -- nunca só pelo estado gravado).


class _JournalAppendOnly:
    """Escritor append-only do journal de uma execução.

    ``run_dir=None`` (``--no-undo``) vira no-op. O cabeçalho é
    gravado na construção; cada método anexa uma linha e faz
    flush+fsync antes de devolver, para a transição estar durável
    antes do próximo movimento.
    """

    def __init__(self, run_dir: str | None, journal: dict[str, Any]) -> None:
        self._run_dir = run_dir
        self._handle: Any = None
        self._precisa_quebra = False
        if run_dir is None:
            return
        _atomic_json(_journal_file(run_dir), journal)
        self._handle = open(_state_file(run_dir), "a", encoding="utf-8")

    @classmethod
    def existente(cls, run_dir: str | None) -> "_JournalAppendOnly":
        """Escritor para journal já gravado (undo/reversão): só anexa.

        Se a última linha ficou truncada por kill/crash (sem ``\n``
        no fim), o primeiro registro novo ganha uma quebra antes --
        senão ele cola no fragmento, a leitura descarta a linha
        inteira e o ``undo_temp`` gravado se perde (devin PR #98).
        """
        escritor = cls.__new__(cls)
        escritor._run_dir = run_dir
        escritor._handle = None
        escritor._precisa_quebra = False
        if run_dir is None:
            return escritor
        caminho = _state_file(run_dir)
        try:
            with open(caminho, "rb") as atual:
                atual.seek(0, os.SEEK_END)
                if atual.tell() > 0:
                    atual.seek(-1, os.SEEK_END)
                    escritor._precisa_quebra = atual.read(1) != b"\n"
        except OSError:
            pass  # ainda não existe (journal antigo): append cria
        escritor._handle = open(caminho, "a", encoding="utf-8")
        return escritor

    def _anexar(self, registro: dict[str, Any]) -> None:
        if self._handle is None:
            return
        if self._precisa_quebra:
            self._handle.write("\n")
            self._precisa_quebra = False
        self._handle.write(json.dumps(registro, ensure_ascii=False) + "\n")
        self._handle.flush()
        try:
            os.fsync(self._handle.fileno())
        except OSError:
            # FS sem fsync (exótico): o flush já entregou a linha ao
            # SO; não derrubar a organização por isso.
            logger.debug("fsync indisponível no journal", exc_info=True)

    def movimento(self, indice: int, entry: dict[str, Any]) -> None:
        """Transição de estado de um movimento (só os campos que mudam)."""
        registro: dict[str, Any] = {"i": indice}
        for campo in ("state", "undo_state", "undo_temp"):
            if campo in entry:
                registro[campo] = entry[campo]
        self._anexar(registro)

    def cabecalho(self, journal: dict[str, Any]) -> None:
        """Status final e pastas removidas/mantidas da execução."""
        registro: dict[str, Any] = {"status": journal.get("status")}
        for campo in (
            "pastas_removidas",
            "pastas_mantidas",
            "referencias_aplicadas",
            "referencias_aplicadas_arquivos",
            "referencias_desfeitas_para",
            "referencias_revertidas_arquivos",
            "referencias_revertidas_pares",
            "referencias_base_origem_arquivos",
            "referencias_erro",
        ):
            if campo in journal:
                registro[campo] = journal[campo]
        self._anexar(registro)

    def fechar(self) -> None:
        if self._handle is not None:
            try:
                self._handle.close()
            finally:
                self._handle = None

    def __enter__(self) -> "_JournalAppendOnly":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.fechar()


def _ler_journal(run_dir: str) -> dict[str, Any]:
    """Cabeçalho + ``state.jsonl`` fundidos; antigo sem state lê igual.

    Linha truncada/corrompida (kill no meio do append) é ignorada --
    vale o estado da última linha completa. Levanta ``OSError``/
    ``ValueError`` se o cabeçalho não lê, como antes.
    """
    with open(_journal_file(run_dir), encoding="utf-8") as handle:
        journal = json.load(handle)
    if not isinstance(journal, dict):
        raise ValueError("journal não é um objeto JSON")
    moves = journal.get("moves")
    if not isinstance(moves, list):
        moves = []
        journal["moves"] = moves
    try:
        # Binário: kill no meio do append pode cortar um caractere
        # UTF-8 multibyte (ex.: caminho com "Música"); em modo texto a
        # iteração lançaria UnicodeDecodeError e a execução inteira
        # sumiria do --undo-list. Decodifica linha a linha, no mesmo
        # tratamento de erro do parse (devin PR #98).
        estado = open(_state_file(run_dir), "rb")
    except OSError:
        return journal  # journal antigo, sem state.jsonl
    with estado:
        for linha_bytes in estado:
            linha_bytes = linha_bytes.strip()
            if not linha_bytes:
                continue
            try:
                registro = json.loads(linha_bytes.decode("utf-8"))
            except ValueError:
                # Última linha truncada por kill/crash (ou lixo):
                # ignora e segue -- as completas já foram aplicadas.
                logger.debug("Linha de estado ilegível em %s", run_dir)
                continue
            if not isinstance(registro, dict):
                continue
            indice = registro.get("i")
            if isinstance(indice, int) and 0 <= indice < len(moves):
                entry = moves[indice]
                if isinstance(entry, dict):
                    for campo in ("state", "undo_state", "undo_temp"):
                        if campo in registro:
                            entry[campo] = registro[campo]
                continue
            for campo in (
                "status",
                "pastas_removidas",
                "pastas_mantidas",
                "referencias_aplicadas",
                "referencias_aplicadas_arquivos",
                "referencias_desfeitas_para",
                "referencias_revertidas_arquivos",
                "referencias_revertidas_pares",
                "referencias_base_origem_arquivos",
                "referencias_erro",
            ):
                if campo in registro:
                    journal[campo] = registro[campo]
    return journal


def list_runs(base_dir: str) -> list[dict[str, Any]]:
    base = os.path.join(base_dir, JOURNAL_DIRNAME)
    if not os.path.isdir(base):
        return []
    result = []
    for run_id in sorted(os.listdir(base), reverse=True):
        run_dir = os.path.join(base, run_id)
        if not os.path.isdir(run_dir):
            continue
        try:
            data = _ler_journal(run_dir)
            entries = data.get("moves", [])
            result.append(
                {
                    "id": run_id,
                    "root": data.get("root", "?"),
                    "moves": len(entries),
                    "status": data.get("status", "?"),
                }
            )
        except (OSError, ValueError):
            logger.debug("Journal ilegível em %s", run_dir)
    return result


def _move_no_replace(
    source: str, destination: str, pastas_prontas: set[str] | None = None
) -> None:
    # lexists: symlink quebrado no destino está ocupado, nunca é trocado.
    if os.path.lexists(destination):
        raise FileExistsError(destination)
    pasta_destino = os.path.dirname(destination)
    # makedirs uma vez por pasta distinta na execução (álbum inteiro
    # compartilha o destino); a conferência anti-sobrescrita acima é
    # por item e continua sempre.
    if pastas_prontas is None or pasta_destino not in pastas_prontas:
        os.makedirs(pasta_destino, exist_ok=True)
        if pastas_prontas is not None:
            pastas_prontas.add(pasta_destino)
    try:
        os.rename(source, destination)
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
    if os.path.islink(source):
        # Link entre volumes (diário legado no undo/reversão): recria o
        # link com o mesmo alvo, válido ou quebrado, sem seguir para
        # cópia do alvo (devin tidal PR #139). Só apaga a origem já
        # publicado.
        os.symlink(os.readlink(source), destination)
        try:
            os.remove(source)
        except OSError:
            try:
                os.remove(destination)
            except OSError:
                logger.warning(
                    "Link publicado em %s e origem %s não removida",
                    destination,
                    source,
                )
            raise
        return
    # Outro volume (NAS/USB): copia para temporário exclusivo no volume
    # de destino e só publica o nome final com a cópia integral — falha
    # no meio (sem espaço) não deixa faixa truncada bloqueando o destino
    # (devin PR #95). Publicar é link+unlink (nunca sobrescreve); onde
    # link não existe (FAT), rename após reconferir o destino livre.
    temporario = os.path.join(
        pasta_destino, f".~qobuz-organize-dest-{uuid.uuid4().hex}"
    )
    try:
        shutil.copy2(source, temporario)
        if os.path.lexists(destination):
            raise FileExistsError(destination)
        try:
            os.link(temporario, destination)
        except OSError:
            if os.path.lexists(destination):
                raise FileExistsError(destination) from None
            os.rename(temporario, destination)
            temporario = ""
    finally:
        if temporario:
            try:
                os.remove(temporario)
            except OSError:
                logger.debug(
                    "Não foi possível remover o temporário %s",
                    temporario,
                    exc_info=True,
                )
    try:
        os.remove(source)
    except OSError:
        # Publicado mas origem não saiu: desfaz a publicação para a
        # reversão não deixar cópia sem registro no destino.
        try:
            os.remove(destination)
        except OSError:
            logger.warning(
                "Cópia publicada em %s e origem %s não removida",
                destination,
                source,
            )
        raise


def _current_location(entry: dict[str, Any]) -> str | None:
    state = entry.get("state", "planned")
    candidates = [entry.get("undo_temp")]
    if entry.get("undo_state") == "undo_staged":
        candidates.append(entry.get("undo_temp"))
    if state == "done":
        candidates.extend(
            (entry.get("destination"), entry.get("temp"), entry.get("source"))
        )
    elif state == "staged":
        candidates.extend(
            (entry.get("temp"), entry.get("source"), entry.get("destination"))
        )
    else:
        candidates.extend(
            (entry.get("temp"), entry.get("source"), entry.get("destination"))
        )
    for candidate in candidates:
        if candidate and os.path.lexists(candidate):
            return candidate
    return None


def _rollback_moves(
    run_dir: str | None,
    journal: dict[str, Any],
    *,
    dry_run: bool = False,
    escritor: _JournalAppendOnly | None = None,
) -> dict[str, int]:
    """Desfaz os movimentos; cada transição é 1 linha append-only.

    Sem ``escritor`` (undo de journal gravado, inclusive antigo sem
    ``state.jsonl``), abre o append aqui e fecha no fim. Com
    ``escritor`` (reversão dentro do organize), reaproveita o aberto.
    Dry-run não cria nem anexa nada.
    """
    moves = journal.get("moves", [])
    counts: Counter[str] = Counter()
    proprio = escritor is None and not dry_run
    if proprio:
        escritor = _JournalAppendOnly.existente(run_dir)
    try:
        return _rollback_moves_inner(journal, counts, dry_run, escritor)
    finally:
        if proprio and escritor is not None:
            escritor.fechar()


def _rollback_moves_inner(
    journal: dict[str, Any],
    counts: Counter[str],
    dry_run: bool,
    escritor: _JournalAppendOnly | None,
) -> dict[str, int]:
    moves = journal.get("moves", [])
    active: list[tuple[int, dict[str, Any], str]] = []
    for indice, entry in enumerate(moves):
        if entry.get("undo_state") == "undone":
            continue
        current = _current_location(entry)
        if current is None:
            counts["missing"] += 1
            continue
        source = entry["source"]
        if os.path.abspath(current) == os.path.abspath(source):
            if not dry_run:
                entry["undo_state"] = "undone"
                if escritor is not None:
                    escritor.movimento(indice, entry)
            counts["already_original"] += 1
        else:
            active.append((indice, entry, current))

    current_paths = {
        os.path.normcase(os.path.abspath(current)) for _, _, current in active
    }
    safe: list[tuple[int, dict[str, Any], str]] = []
    for indice, entry, current in active:
        source = entry["source"]
        source_key = os.path.normcase(os.path.abspath(source))
        if os.path.lexists(source) and source_key not in current_paths:
            counts["conflict"] += 1
            continue
        safe.append((indice, entry, current))
    if dry_run:
        counts["would_restore"] = len(safe)
        counts["pastas_recriadas_seriam"] = len(journal.get("pastas_removidas") or [])
        counts["pastas_destino_removidas_seriam"] = len(
            journal.get("pastas_criadas") or []
        )
        return dict(counts)

    pastas_prontas: set[str] = set()
    # Primeira fase: liberar todos os caminhos originais (inclusive em ciclos).
    for indice, entry, current in safe:
        if entry.get("undo_state") != "undo_staged":
            folder = os.path.dirname(entry["source"])
            if folder not in pastas_prontas:
                os.makedirs(folder, exist_ok=True)
                pastas_prontas.add(folder)
            undo_temp_path = os.path.join(folder, f".~qobuz-undo-{uuid.uuid4().hex}")
            _move_no_replace(current, undo_temp_path, pastas_prontas)
            entry["undo_temp"] = undo_temp_path
            entry["undo_state"] = "undo_staged"
            if escritor is not None:
                escritor.movimento(indice, entry)

    # Segunda fase: restaurar cada item à localização original.
    for indice, entry, _current in safe:
        if entry.get("undo_state") != "undo_staged":
            continue
        undo_temp = entry.get("undo_temp")
        source = entry["source"]
        if not isinstance(undo_temp, str) or not os.path.lexists(undo_temp):
            counts["missing"] += 1
            continue
        try:
            _move_no_replace(undo_temp, source, pastas_prontas)
            entry["undo_state"] = "undone"
            if escritor is not None:
                escritor.movimento(indice, entry)
            counts["restored"] += 1
        except OSError as exc:
            logger.warning("Não foi possível restaurar %s: %s", source, exc)
            counts["errors"] += 1
    # Pastas: recria as de origem removidas e limpa as de destino criadas
    # que ficaram vazias (revalidando; raiz/symlink/com sobra ficam).
    # Journal antigo, sem os campos, não apaga pasta nenhuma.
    recriadas = 0
    for pasta in journal.get("pastas_removidas") or []:
        if not isinstance(pasta, str) or os.path.islink(pasta):
            continue
        try:
            os.makedirs(pasta, exist_ok=True)
        except OSError:
            continue
        if os.path.isdir(pasta):
            recriadas += 1
    counts["pastas_recriadas"] = recriadas
    # Referências de playlist reapontadas pelo organize voltam junto:
    # só as das faixas de fato restauradas, lendo o conteúdo atual
    # (edição posterior do usuário não é desfeita à força). Só volta
    # o que foi aplicado e ainda não desfeito: reaplicar o inverso
    # sobre conteúdo já revertido trocaria de novo as entradas numa
    # troca de nomes (``X`` x ``X 🅴``), e a reversão automática de
    # uma execução que falhou antes de aplicar as referências não
    # pode "desfazer" o que nunca mudou. Journal antigo, sem os
    # campos, presume aplicado (era o comportamento dele) -- mas
    # execução já ``desfeita`` não reverte outra vez.
    referencias_journal = [
        item
        for item in (journal.get("referencias_playlist") or [])
        if isinstance(item, dict) and item.get("arquivo")
    ]
    ja_desfeitas = {
        str(destino) for destino in (journal.get("referencias_desfeitas_para") or [])
    }
    restauradas = [
        (str(entry["destination"]), str(entry["source"]))
        for entry in moves
        if entry.get("tipo") == "faixa"
        and entry.get("undo_state") == "undone"
        and str(entry["destination"]) not in ja_desfeitas
    ]
    aplicadas_lote = journal.get("referencias_aplicadas", True)
    if (
        journal.get("status") == "desfeita"
        and not ja_desfeitas
        and not journal.get("referencias_erro")
    ):
        aplicadas_lote = False
    registradas = {
        str(item) for item in (journal.get("referencias_aplicadas_arquivos") or [])
    }
    # Estado do movimento de cada arquivo (playlist inclusa): já
    # restaurado = mora na origem; senão, no destino do organize.
    estado_movimento = {
        str(entry.get("destination") or ""): str(entry.get("undo_state") or "")
        for entry in moves
        if entry.get("destination")
    }

    def _referencia_aplicada(item: dict[str, Any]) -> bool:
        # Conteúdo atual exatamente o de antes (hash no diário):
        # já restaurada -- ex.: lote falhou, rollback restaurou a
        # playlist e o processo parou antes de registrar a
        # restauração. Confiar no registro antigo e aplicar o
        # inverso trocaria as entradas de novo (troca de nomes).
        arquivo = str(item["arquivo"])
        destino = str(item.get("arquivo_destino") or arquivo)
        # Hash só no caminho atual da própria playlist: numa troca
        # de pastas, o destino anterior já contém a playlist do
        # outro álbum, cujo conteúdo pode coincidir com o antes
        # desta -- comparar lá pula a correção e quebra as duas.
        atual = (
            arquivo
            if arquivo == destino or estado_movimento.get(destino) == "undone"
            else destino
        )
        antes_hash = item.get("antes_sha256")
        depois_hash = item.get("depois_sha256")
        if antes_hash and antes_hash != depois_hash:
            try:
                with open(atual, "rb") as handle:
                    if hashlib.sha256(handle.read()).hexdigest() == antes_hash:
                        return False
            except OSError:
                pass
        # Lote concluído: todas. Interrompido no meio: só as
        # registradas a cada gravação ou cujo conteúdo atual é
        # exatamente o depois planejado (hash no diário) -- as
        # demais nunca mudaram e o inverso não pode tocá-las
        # (troca de nomes trocaria de novo).
        if aplicadas_lote:
            return True
        if arquivo in registradas or destino in registradas:
            return True
        if depois_hash:
            try:
                with open(atual, "rb") as handle:
                    if hashlib.sha256(handle.read()).hexdigest() == depois_hash:
                        return True
            except OSError:
                pass
        return False

    # Playlist movida que não voltou à origem (conflito: cópia já
    # ocupa a origem) não entra no plano inverso: reescrever a
    # cópia na origem corrompe entradas válidas. Fica pendente
    # (erro no diário/status parcial) p/ a próxima tentativa.
    referencias_pendentes = [
        item
        for item in referencias_journal
        if _referencia_aplicada(item)
        and str(item["arquivo"]) != str(item.get("arquivo_destino") or item["arquivo"])
        and str(item.get("arquivo_destino") or "") in estado_movimento
        and estado_movimento[str(item.get("arquivo_destino") or "")] != "undone"
    ]
    # Progresso por playlist: a já revertida numa tentativa
    # anterior (outra ficou bloqueada) não reaplica o inverso --
    # conteúdo restaurado pode diferir do original só na grafia
    # (``./01. X.flac`` -> ``01. X.flac``) e o hash não protege.
    ja_revertidas = {
        str(item) for item in (journal.get("referencias_revertidas_arquivos") or [])
    }
    # Progresso por par playlist x faixa: undo parcial (faixa
    # bloqueada por conflito) corrige as restauradas sem marcar a
    # playlist inteira; a repetição reaponta só as que voltarem.
    pares_revertidos = {
        (str(par[0]), str(par[1]))
        for par in (journal.get("referencias_revertidas_pares") or [])
        if isinstance(par, (list, tuple)) and len(par) == 2
    }
    # Playlists já gravadas com relativos à pasta de origem (undo
    # parcial recalculou mesmo sem reconhecer movimento citado):
    # base da repetição é a origem, não a pasta do organize.
    base_origem = {
        str(item) for item in (journal.get("referencias_base_origem_arquivos") or [])
    }
    faixas_pendentes = any(
        entry.get("tipo") == "faixa" and entry.get("undo_state") != "undone"
        for entry in moves
    )
    referencias_aplicadas_journal = [
        item
        for item in referencias_journal
        if _referencia_aplicada(item)
        and item not in referencias_pendentes
        and str(item["arquivo"]) not in ja_revertidas
    ]
    if referencias_aplicadas_journal and restauradas:
        with trava_referencias_playlist():
            # Plano por playlist: movimentos já revertidos nela não
            # reaplicam (troca de nomes), e a base dos relativos é a
            # pasta de origem se ela já passou pelo reapontamento
            # parcial (entradas já recalculadas p/ lá), senão a
            # pasta do organize (conteúdo ainda como gravado lá).
            plano_refs: list[dict[str, Any]] = []
            motivo_refs = ""
            pares_novos: set[tuple[str, str]] = set()
            base_origem_nova: set[str] = set()
            for item in referencias_aplicadas_journal:
                arquivo_item = str(item["arquivo"])
                pendentes_item = [
                    (destino, origem)
                    for destino, origem in restauradas
                    if (arquivo_item, destino) not in pares_revertidos
                ]
                if not pendentes_item:
                    continue
                ja_parcial = arquivo_item in base_origem or any(
                    arquivo_par == arquivo_item
                    for arquivo_par, _destino_par in pares_revertidos
                )
                pasta_base = os.path.dirname(
                    arquivo_item
                    if ja_parcial
                    else str(item.get("arquivo_destino") or arquivo_item)
                )
                plano_item, motivo_item, _afetada = (
                    planejar_atualizacao_referencias_multiplas(
                        pendentes_item,
                        arquivos=[arquivo_item],
                        pastas_atuais={arquivo_item: pasta_base},
                        sem_recalculo_fora_do_mapa=(
                            [arquivo_item] if ja_parcial else []
                        ),
                    )
                )
                if motivo_item:
                    motivo_refs = motivo_item
                    plano_refs = []
                    break
                plano_refs.extend(plano_item)
                # Pares só p/ playlist que mudou e faixa citada no
                # conteúdo dela -- nunca o produto playlist x todas
                # as faixas (diário inflado sem conflito nenhum).
                for plano_arquivo in plano_item:
                    base_origem_nova.add(arquivo_item)
                    for destino in plano_arquivo.get("movimentos") or []:
                        pares_novos.add((arquivo_item, str(destino)))
            if not motivo_refs:
                motivo_refs = aplicar_plano_referencias(plano_refs)
            if motivo_refs:
                # Pendente de verdade: status parcial e erro no
                # diário p/ o próximo --undo repetir só o
                # reapontamento (faixas já restauradas não voltam).
                counts["referencias_erro"] = 1
                journal["referencias_erro"] = motivo_refs
                logger.warning(
                    "Não foi possível reverter referências de playlist: %s",
                    motivo_refs,
                )
            else:
                counts["referencias_playlist"] = len(plano_refs)
                if faixas_pendentes or referencias_pendentes:
                    # Só pendente materializa pares (citados); sem
                    # conflito a playlist é marcada concluída e o
                    # diário não carrega produto nenhum.
                    journal["referencias_revertidas_pares"] = sorted(
                        pares_revertidos | pares_novos
                    )
                    journal["referencias_base_origem_arquivos"] = sorted(
                        base_origem | base_origem_nova
                    )
                if not faixas_pendentes and not referencias_pendentes:
                    journal["referencias_revertidas_arquivos"] = sorted(
                        ja_revertidas
                        | {
                            str(item["arquivo"])
                            for item in referencias_aplicadas_journal
                        }
                    )
                if escritor is not None:
                    escritor.cabecalho(journal)
                if faixas_pendentes:
                    counts["referencias_erro"] = 1
                    journal["referencias_erro"] = (
                        "referências aguardando faixa bloqueada no undo"
                    )
                if not referencias_pendentes:
                    if not faixas_pendentes:
                        journal["referencias_erro"] = ""
                    journal["referencias_desfeitas_para"] = sorted(
                        ja_desfeitas | {destino for destino, _origem in restauradas}
                    )
    if referencias_pendentes and restauradas:
        counts["referencias_erro"] = 1
        journal["referencias_erro"] = (
            "playlist não restaurada (conflito na origem): "
            + ", ".join(
                os.path.basename(str(item["arquivo"])) for item in referencias_pendentes
            )
        )
        logger.warning(
            "Referências de playlist pendentes: %s", journal["referencias_erro"]
        )
    raiz = journal.get("root")
    criadas = [
        pasta
        for pasta in (journal.get("pastas_criadas") or [])
        if isinstance(pasta, str)
    ]
    removidas_destino, _mantidas = _remover_pastas_vazias(
        str(raiz) if isinstance(raiz, str) and raiz else os.sep,
        sorted(criadas, key=lambda p: p.count(os.sep), reverse=True),
    )
    counts["pastas_destino_removidas"] = len(removidas_destino)
    journal["status"] = (
        "desfeita"
        if all(m.get("undo_state") == "undone" for m in moves)
        and not counts.get("referencias_erro")
        else "undo_parcial"
    )
    if escritor is not None:
        escritor.cabecalho(journal)
    return dict(counts)


def undo_run(
    base_dir: str, run_id: str | None = None, *, dry_run: bool = False
) -> dict[str, Any] | None:
    runs = list_runs(base_dir)
    if not runs:
        return None
    selected = run_id or runs[0]["id"]
    if selected == "last":
        selected = runs[0]["id"]
    if os.path.basename(selected) != selected:
        return None
    run_dir = os.path.join(base_dir, JOURNAL_DIRNAME, selected)
    try:
        journal = _ler_journal(run_dir)
    except (OSError, ValueError):
        return None
    counts = _rollback_moves(run_dir, journal, dry_run=dry_run)
    return {"run": selected, **counts}


def organize_directory(
    root: str,
    *,
    folder_format: str,
    track_format: str,
    multiple_disc_track_format: str,
    journal_base: str,
    dry_run: bool = False,
    no_undo: bool = False,
    legacy_charmap: bool = False,
    multiple_disc_prefix: str = "CD",
    multiple_disc_one_dir: bool = False,
    include_playlists: bool = False,
    show_files: bool = False,
    artists_with_comma: Any = (),
) -> dict[str, Any]:
    root = os.path.abspath(os.path.expanduser(root))
    if not os.path.isdir(root):
        raise NotADirectoryError(root)
    plano = _plan_moves(
        root,
        folder_format,
        track_format,
        multiple_disc_track_format=multiple_disc_track_format,
        multiple_disc_prefix=multiple_disc_prefix,
        multiple_disc_one_dir=multiple_disc_one_dir,
        legacy_charmap=legacy_charmap,
        include_playlists=include_playlists,
        artists_with_comma=artists_with_comma,
    )
    moves: list[dict[str, str]] = plano["moves"]
    errors: list[dict[str, str]] = plano["errors"]
    audit: list[dict[str, Any]] = plano["audit"]
    track_count = sum(item.get("tipo") == "faixa" for item in moves)
    sidecars_faixa = sum(item.get("tipo") == "relacionado_faixa" for item in moves)
    sidecars_album = sum(item.get("tipo") == "relacionado_album" for item in moves)
    sidecar_count = sidecars_faixa + sidecars_album
    unchanged_tracks = [item for item in audit if item["status"] == "unchanged"]
    skipped_tracks = [item for item in audit if item["status"] == "skipped"]
    report: dict[str, Any] = {
        "planned": len(moves),
        "tracks": track_count,
        "sidecars": sidecar_count,
        "sidecars_faixa": sidecars_faixa,
        "sidecars_album": sidecars_album,
        "total_tracks": len(audit),
        "unchanged_tracks": len(unchanged_tracks),
        "skipped_tracks": len(skipped_tracks),
        "unchanged": unchanged_tracks,
        "skipped": skipped_tracks,
        "changes": moves,
        "error_details": errors,
        "errors": len(errors),
        "avisos": plano["avisos"],
        "pastas_vazias_seriam_removidas": plano["pastas_seriam_removidas"],
        "pastas_vazias_removidas": [],
        "pastas_mantidas": plano["pastas_mantidas"],
        "moved": 0,
        "run_id": None,
        "referencias_playlist": len(plano.get("referencias_arquivos") or []),
    }
    if dry_run:
        _emit_dry_run(
            root,
            moves,
            show_files,
            avisos=plano["avisos"],
            pastas_seriam_removidas=plano["pastas_seriam_removidas"],
            pastas_mantidas=plano["pastas_mantidas"],
            referencias=report["referencias_playlist"],
        )
        return report
    if not moves:
        return report

    ui.step(
        f"Aplicando {track_count} faixa(s) e "
        f"{sidecar_count} arquivo(s) acompanhante(s)..."
    )
    run_id = None
    run_dir = None
    if not no_undo:
        run_id, run_dir = _new_run_dir(journal_base)
    entries: list[dict[str, Any]] = []
    for item in moves:
        entries.append(
            {
                **item,
                "temp": os.path.join(
                    os.path.dirname(item["source"]),
                    f".~qobuz-organize-{uuid.uuid4().hex}",
                ),
                "state": "planned",
                "undo_state": None,
                "undo_temp": None,
            }
        )
    journal: dict[str, Any] = {
        "root": root,
        "started": time.time(),
        "status": "em_andamento",
        "moves": entries,
        # Pastas criadas pelos destinos e as vazias previstas/removidas:
        # o undo recria a origem e limpa o destino vazio a partir daqui.
        "pastas_criadas": _pastas_criadas_previstas(root, moves),
        "pastas_seriam_removidas": plano["pastas_seriam_removidas"],
        "pastas_removidas": [],
        "pastas_mantidas": plano["pastas_mantidas"],
        # Referências de playlist reapontadas nesta execução: o undo
        # devolve cada uma junto com as faixas restauradas.
        "referencias_playlist": plano.get("referencias_arquivos") or [],
        # Só vira True depois de aplicar (e grava na hora): reversão
        # de execução que falhou antes não desfaz referência intacta.
        "referencias_aplicadas": False,
        "referencias_aplicadas_arquivos": [],
        "referencias_desfeitas_para": [],
        "referencias_revertidas_arquivos": [],
        "referencias_revertidas_pares": [],
        "referencias_base_origem_arquivos": [],
        "referencias_erro": "",
    }
    moved = 0
    pastas_prontas: set[str] = set()
    # Cabeçalho+plano uma vez; cada transição, uma linha append-only
    # com fsync (custo constante, não O(M²) reescrevendo o journal).
    with _JournalAppendOnly(run_dir, journal) as escritor:
        try:
            # Encena todas as origens em temporários antes de ocupar os
            # destinos; isso torna seguros ciclos de renomeação sem
            # sobrescrever nada.
            for indice, entry in enumerate(entries):
                _move_no_replace(entry["source"], entry["temp"], pastas_prontas)
                entry["state"] = "staged"
                escritor.movimento(indice, entry)
            for indice, entry in enumerate(entries):
                _move_no_replace(entry["temp"], entry["destination"], pastas_prontas)
                entry["state"] = "done"
                moved += 1
                escritor.movimento(indice, entry)
            # Referências de playlist reapontam depois dos movimentos
            # (arquivo de referência que também se moveu é gravado no
            # destino dele); falha aqui reverte movimentos e
            # referências já aplicadas, sem playlist quebrada.
            plano_refs = [
                {
                    **item,
                    "arquivo": str(item.get("arquivo_destino") or item["arquivo"]),
                }
                for item in (plano.get("referencias") or [])
            ]
            if plano_refs:

                def _registrar_referencia(arquivo_ref: str, aplicado: bool) -> None:
                    # Persistido (fsync) a cada playlist gravada/
                    # desfeita: Ctrl+C/kill no meio do lote não perde
                    # quais referências já mudaram.
                    atuais = {
                        str(item)
                        for item in (
                            journal.get("referencias_aplicadas_arquivos") or []
                        )
                    }
                    if aplicado:
                        atuais.add(arquivo_ref)
                    else:
                        atuais.discard(arquivo_ref)
                    journal["referencias_aplicadas_arquivos"] = sorted(atuais)
                    escritor.cabecalho(journal)

                with trava_referencias_playlist():
                    motivo_refs = aplicar_plano_referencias(
                        plano_refs, ao_mudar=_registrar_referencia
                    )
                if motivo_refs:
                    raise OSError(motivo_refs)
                journal["referencias_aplicadas"] = True
                escritor.cabecalho(journal)
            # Só as esvaziadas por esta execução, revalidando na hora:
            # sobrou qualquer coisa (desconhecido/lixo de SO incluído),
            # fica e é dito.
            removidas, mantidas_agora = _remover_pastas_vazias(
                root, plano["pastas_seriam_removidas"]
            )
            mantidas = {str(item["pasta"]): item for item in plano["pastas_mantidas"]}
            for item in mantidas_agora:
                mantidas[str(item["pasta"])] = item
            report["pastas_vazias_removidas"] = removidas
            report["pastas_mantidas"] = list(mantidas.values())
            journal["pastas_removidas"] = removidas
            journal["pastas_mantidas"] = report["pastas_mantidas"]
            journal["status"] = "concluida"
            escritor.cabecalho(journal)
        except BaseException:
            # Sem journal, ainda tentamos reverter as movimentações
            # concluídas; com journal, a reversão anexa no mesmo
            # state.jsonl pelo escritor já aberto.
            temp_journal = journal if run_dir else {**journal, "status": "interrompida"}
            for entry in entries:
                entry["undo_state"] = None
            _rollback_moves(run_dir, temp_journal, escritor=escritor)
            raise

    if run_dir:
        base = os.path.join(journal_base, JOURNAL_DIRNAME)
        old_runs = sorted(
            (
                name
                for name in os.listdir(base)
                if os.path.isdir(os.path.join(base, name))
            )
        )
        for old in old_runs[: max(0, len(old_runs) - _KEEP_RUNS)]:
            try:
                shutil.rmtree(os.path.join(base, old))
            except OSError:
                logger.debug("Não foi possível remover journal antigo %s", old)
    report["moved"] = moved
    report["run_id"] = run_id
    return report


def _emit_operation_summary(
    root: str, result: dict[str, Any], *, dry_run: bool
) -> None:
    """Resumo explicado + seções, no desenho único."""
    ap = ui.apresentacao()
    if dry_run:
        conclusao = "Simulação concluída; nenhum arquivo foi alterado."
        verb = "seriam movidas"
        companion_verb = "seriam movidos"
        pastas_rotulo = "Pastas vazias que seriam removidas"
        pastas_n = len(result.get("pastas_vazias_seriam_removidas") or [])
    else:
        conclusao = "Organização concluída."
        verb = "movidas"
        companion_verb = "movidos"
        pastas_rotulo = "Pastas vazias removidas"
        pastas_n = len(result.get("pastas_vazias_removidas") or [])
    avisos = result.get("avisos") or []
    mantidas = result.get("pastas_mantidas") or []

    def linha(
        rotulo: str, valor: int, tom: str, explicacao: str = ""
    ) -> ui.LinhaResumo:
        return ui.LinhaResumo(rotulo, valor, explicacao, tom=tom if valor else "cinza")

    ui.emit("")
    ap.emitir(
        ap.resumo(
            "Resumo da organização",
            [
                linha(
                    "Faixas analisadas",
                    result["total_tracks"],
                    "cinza",
                    "faixas encontradas na pasta",
                ),
                linha(f"Faixas {verb}", result["tracks"], "verde"),
                linha(
                    f"Relacionados da faixa {companion_verb}",
                    result.get("sidecars_faixa", 0),
                    "cinza",
                ),
                linha(
                    f"Relacionados do álbum {companion_verb}",
                    result.get("sidecars_album", 0),
                    "cinza",
                ),
                linha(pastas_rotulo, pastas_n, "verde"),
                linha(
                    "Referências de playlist "
                    + ("seriam reapontadas" if dry_run else "reapontadas"),
                    int(result.get("referencias_playlist") or 0),
                    "cinza",
                    "arquivo(s) de playlist atualizado(s) junto",
                ),
                linha("Pastas mantidas com sobra", len(mantidas), "amarelo"),
                linha("Avisos (ficam no lugar)", len(avisos), "amarelo"),
                linha(
                    "Faixas sem alterações",
                    result["unchanged_tracks"],
                    "cinza",
                    "já estavam no destino/nome correto",
                ),
                linha("Faixas puladas", result["skipped_tracks"], "amarelo"),
                linha("Erros", result["errors"], "vermelho", "erro/conflito"),
            ],
            conclusao=conclusao,
        )
    )

    if not dry_run:
        ui.emit("")
        if result["changes"]:
            _, _, grouped = _group_moves(root, result["changes"])
            ap.emitir(ap.titulo_secao("Álbuns/pastas alterados"))
            ui.emit("")
            _print_move_groups(grouped)
        else:
            ap.emitir(
                ap.titulo_secao("Álbuns/pastas alterados"),
                ap.texto("Nenhum.", recuo=3),
            )

    _emit_pastas_e_avisos(
        root,
        pastas_removidas=(
            result.get("pastas_vazias_seriam_removidas")
            if dry_run
            else result.get("pastas_vazias_removidas")
        ),
        titulo_removidas=pastas_rotulo,
        pastas_mantidas=mantidas,
        avisos=avisos,
    )

    unchanged_by_folder: dict[str, int] = {}
    for record in result["unchanged"]:
        folder = _relative_label(root, os.path.dirname(record["source"]))
        unchanged_by_folder[folder] = unchanged_by_folder.get(folder, 0) + 1
    ui.emit("")
    if unchanged_by_folder:
        ap.emitir(
            ap.titulo_secao("Sem alterações"),
            ap.pares(
                [
                    ui.Par(
                        folder,
                        f"{count} faixa(s)",
                        "já estava(m) no destino/nome correto",
                    )
                    for folder, count in sorted(unchanged_by_folder.items())
                ]
            ),
        )
    else:
        ap.emitir(
            ap.titulo_secao("Sem alterações"),
            ap.texto("Nenhuma faixa.", recuo=3),
        )

    ui.emit("")
    if result["error_details"]:
        blocos = [
            ui.BlocoItem(
                os.path.basename(error["source"]),
                status="atencao",
                detalhes=[ui.Par("Motivo", error["reason"])],
            )
            for error in result["error_details"][:8]
        ]
        ap.emitir(ap.titulo_secao("Pulados / conflitos"))
        ui.emit("")
        ap.emitir(ap.blocos_itens(blocos))
        if len(result["error_details"]) > 8:
            ui.emit("")
            ap.emitir(
                ap.texto(
                    f"… e mais {len(result['error_details']) - 8} ocorrência(s)",
                    recuo=3,
                )
            )
    else:
        ap.emitir(
            ap.titulo_secao("Pulados / conflitos"),
            ap.conclusao("Nenhum."),
        )


def cmd_organize(
    arguments: Any,
    *,
    directory: str,
    journal_base: str,
    folder_format: str,
    track_format: str,
    multiple_disc_track_format: str,
    legacy_charmap: bool = False,
    multiple_disc_prefix: str = "CD",
    multiple_disc_one_dir: bool = False,
    artists_with_comma: Any = (),
) -> int:
    if getattr(arguments, "undo_list", False):
        runs = list_runs(journal_base)
        if not runs:
            ui.warn("Nenhuma execução do organize guardada para desfazer.")
            return 0
        ap = ui.apresentacao()
        ap.emitir(
            ap.painel(
                "EXECUÇÕES DO ORGANIZE",
                linhas=[
                    f"{run['id']}  {run['moves']} movimentação(ões)  "
                    f"status={run['status']}"
                    for run in runs
                ],
            ),
            ap.comando_sugerido(
                "qobuz-dl organize --undo <id>", rotulo="Para desfazer"
            ),
        )
        return 0

    if getattr(arguments, "undo", None):
        dry_run = bool(getattr(arguments, "dry_run", False))
        result = undo_run(journal_base, arguments.undo, dry_run=dry_run)
        if result is None:
            ui.error(
                "Nenhuma execução do organize encontrada para desfazer. Use --undo-list para consultar."
            )
            return 1
        ap = ui.apresentacao()
        ap.emitir(
            ap.resumo(
                f"Execução {result['run']}",
                [
                    ui.LinhaResumo("Restaurados", result.get("restored", 0)),
                    ui.LinhaResumo(
                        "Seriam restaurados", result.get("would_restore", 0)
                    ),
                    ui.LinhaResumo(
                        "Pastas de origem recriadas",
                        result.get(
                            "pastas_recriadas",
                            result.get("pastas_recriadas_seriam", 0),
                        ),
                    ),
                    ui.LinhaResumo(
                        "Pastas de destino vazias removidas",
                        result.get(
                            "pastas_destino_removidas",
                            result.get("pastas_destino_removidas_seriam", 0),
                        ),
                    ),
                    ui.LinhaResumo(
                        "Referências de playlist revertidas",
                        result.get("referencias_playlist", 0),
                    ),
                    ui.LinhaResumo("Conflitos", result.get("conflict", 0)),
                    ui.LinhaResumo("Ausentes", result.get("missing", 0)),
                    ui.LinhaResumo(
                        "Falhas",
                        result.get("errors", 0) + result.get("referencias_erro", 0),
                    ),
                ],
            )
        )
        return (
            1
            if result.get("conflict", 0)
            or result.get("errors", 0)
            or result.get("referencias_erro", 0)
            else 0
        )

    target = getattr(arguments, "DIR", None) or directory
    ap = ui.apresentacao()
    pares = [
        ui.Par("Pasta", os.path.abspath(os.path.expanduser(target))),
        ui.Par("Formato de pasta", folder_format),
        ui.Par("Formato de faixa", track_format),
    ]
    if getattr(arguments, "dry_run", False):
        pares.append(
            ui.Par(
                "Simulação",
                "nada será movido",
                tom_rotulo="amarelo",
            )
        )
    # Um respiro antes do painel, como nos retroativos de tags/letras.
    ui.emit("")
    ap.emitir(ap.painel("ORGANIZAÇÃO DA BIBLIOTECA", pares=pares))
    ui.emit("")
    try:
        result = organize_directory(
            target,
            folder_format=folder_format,
            track_format=track_format,
            multiple_disc_track_format=multiple_disc_track_format,
            journal_base=journal_base,
            dry_run=bool(getattr(arguments, "dry_run", False)),
            no_undo=bool(getattr(arguments, "no_undo", False)),
            legacy_charmap=legacy_charmap,
            multiple_disc_prefix=multiple_disc_prefix,
            multiple_disc_one_dir=multiple_disc_one_dir,
            include_playlists=bool(getattr(arguments, "include_playlists", False)),
            show_files=bool(getattr(arguments, "show_files", False)),
            artists_with_comma=artists_with_comma,
        )
    except (OSError, ValueError) as exc:
        if isinstance(exc, (FileNotFoundError, NotADirectoryError)):
            ui.error(
                "A pasta da biblioteca não existe ou não está acessível. "
                "Confira 'directory' no config.ini ou informe uma pasta no comando."
            )
        else:
            ui.error(f"Não foi possível organizar a biblioteca: {exc}")
        return 1
    dry_run = bool(getattr(arguments, "dry_run", False))
    summary_root = os.path.abspath(os.path.expanduser(target))
    _emit_operation_summary(summary_root, result, dry_run=dry_run)
    if not dry_run and result.get("run_id"):
        ui.emit("")
        ap.emitir(
            ap.comando_sugerido(
                f"qobuz-dl organize --undo {result['run_id']}",
                rotulo="Para desfazer",
            )
        )
    return 1 if result["errors"] else 0
