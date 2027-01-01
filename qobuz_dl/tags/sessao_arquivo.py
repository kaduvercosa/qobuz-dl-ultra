"""Ponte de parse único: um arquivo aberto uma vez, um save só.

O ultra-core 0.10.0 (pin atual ``ultra-core>=0.10.6,<0.11``; faixa 0.10 desde a
2.8.0) traz ``SessaoArquivo``/``ler_arquivo``/``gravar_tags_e_letra``/
``qualidade_de_objeto``: tags + qualidade real + duração + capa do
mesmo objeto mutagen e gravação de tags + letra + capa num save só.
Esta ponte usa a primitiva do núcleo quando ela existe e, com
núcleo anterior fora da faixa, uma reserva local com o MESMO
contrato (mesmos nomes e semântica) -- igual às outras pontes do programa
(``comentario``, ``link_tags``).

Além da sessão, a ponte guarda uma cache curta de leituras por
assinatura do arquivo (mtime em ns + tamanho + inode): os modos
retroativos liam a mesma faixa 3-5 vezes (IDs, snapshot, decisão de
capa, ReplayGain, diff) e agora reaproveitam a leitura enquanto a
assinatura não muda. Escrita feita por esta ponte invalida a
entrada; escrita externa muda a assinatura e a leitura é refeita.
A cache é limitada (entradas e bytes de capa) porque capa embutida
pode ter megabytes e a varredura de uma biblioteca inteira não pode
segurar todas na memória -- o reuso real é dentro do processamento
de cada faixa, com poucos workers.

Semântica preservada da reserva (espelho do ``gravar_tags`` do
núcleo publicado): chave ausente é preservada, valor vazio remove a
chave entregue, par número/total herda o lado ausente, COMMENT sai
na ordem canônica das categorias (ponte ``comentario``), tags de
link derivam do COMMENT final pelo vocabulário entregue e letra
vazia nunca apaga a existente. Quem monta o dicionário continua
responsável pela regra "vazio nunca apaga" (omitir a chave).
"""

from __future__ import annotations

import os
import threading
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import mutagen.id3 as id3
import ultra_core.qualidade as _qualidade_mod
import ultra_core.tags as _tags_mod
from mutagen.flac import FLAC, Picture
from mutagen.id3 import ID3NoHeaderError
from mutagen.mp4 import MP4, MP4Cover, MP4FreeForm
from ultra_core.qualidade import QualidadeReal
from ultra_core.tags import OpcoesTags, VocabularioServico
from ultra_core.tags.capa import image_mime
from ultra_core.tags.links import urls_do_comentario
from ultra_core.tags.valores import (
    normalizar_tags,
    numero_e_total,
    separar_numero_total,
)

from qobuz_dl.letras import lyrics_comment as _letra_comentario
from qobuz_dl.letras.idiomas import uslt_lang
from qobuz_dl.tags import comentario as _comentario

# Feature detection sem exigir o núcleo novo: com o publicado
# (0.9.4) os atributos não existem e vale a reserva local.
_qualidade_nucleo: Any = getattr(_qualidade_mod, "qualidade_de_objeto", None)
_SessaoNucleo: Any = getattr(_tags_mod, "SessaoArquivo", None)
USANDO_NUCLEO = _qualidade_nucleo is not None and _SessaoNucleo is not None

__all__ = [
    "USANDO_NUCLEO",
    "LeituraArquivo",
    "LetraEmbutida",
    "SessaoArquivo",
    "assinatura_arquivo",
    "gravar_tags_e_letra",
    "guardar_leitura_cache",
    "invalidar_leitura",
    "leitura_cacheada_ou_none",
    "ler_arquivo",
    "ler_arquivo_cacheado",
    "limpar_cache_leituras",
    "qualidade_de_objeto",
]


# ---------------------------------------------------------------------------
# Tipos do contrato (mesmos campos do núcleo novo)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LetraEmbutida:
    """Letra sincronizada pronta para embutir, no contrato do motor.

    ``texto`` vazio nunca apaga a letra existente: a sessão
    simplesmente não aplica letra nenhuma.
    """

    texto: str
    fonte: str | None = None
    idioma: str | None = None
    bilingue: bool = False
    tipo_traducao: str = ""


@dataclass(frozen=True)
class LeituraArquivo:
    """O que um parse só devolve: tags, qualidade real, duração, capa."""

    caminho: str
    formato: str
    tags: dict[str, list[str]]
    qualidade: QualidadeReal | None
    duracao_s: float | None
    capa: bytes | None
    bits_amostra: int | None = None
    taxa_amostragem_hz: int | None = None
    freeforms_itunes: dict[str, list[str]] | None = None
    # Extras desta ponte (o núcleo não os devolve): todas as capas
    # embutidas (decisão de troca compara com TODAS), o retrato da
    # arte para snapshot/diff sem reabrir e a assinatura conferida
    # na cache. Com o núcleo novo, ``capas`` traz só a primeira.
    capas: tuple[bytes, ...] = ()
    arte: tuple[tuple[Any, ...], ...] = ()
    # Texto do snapshot do ``tags`` (FLAC: chaves Vorbis; MP3: chaves
    # de frame ID3), para diff antes/depois sem reabrir. ``None``
    # quando a leitura veio do núcleo (sem objeto local).
    snapshot_texto: dict[str, list[str]] | None = None
    # Letra embutida como o `lyrics` a lê: texto e fonte (FLAC:
    # LYRICS/UNSYNCEDLYRICS + LYRICS_SOURCE; MP3: primeiro USLT com
    # texto e a descrição dele). ``None`` sem letra ou vindo do núcleo.
    letra_texto: str | None = None
    letra_fonte: str | None = None
    assinatura: tuple[int, int, int] | None = field(default=None, compare=False)


def assinatura_arquivo(caminho: str | os.PathLike[str]) -> tuple[int, int, int] | None:
    """(mtime_ns, tamanho, inode) do arquivo, ou ``None`` se ilegível."""
    try:
        stat = os.stat(caminho)
    except OSError:
        return None
    return (stat.st_mtime_ns, stat.st_size, stat.st_ino)


# ---------------------------------------------------------------------------
# Qualidade a partir do objeto já aberto (sem reparse)
# ---------------------------------------------------------------------------


def _kbps(bitrate_bps: Any) -> int | None:
    if isinstance(bitrate_bps, (int, float)) and bitrate_bps > 0:
        kbps = round(bitrate_bps / 1000)
        return kbps if kbps > 0 else None
    return None


def qualidade_de_objeto(audio: Any) -> QualidadeReal | None:
    """Qualidade REAL do objeto mutagen já aberto (``None`` sem info).

    Com o núcleo novo é a primitiva dele; na reserva, o mesmo
    resultado para FLAC (bits/taxa do STREAMINFO), MP3 (só bitrate,
    nunca bits/taxa do PCM) e MP4 (codec da trilha: AAC com bitrate,
    ALAC com bits/taxa, EAC3 sem afirmar Atmos).
    """
    if _qualidade_nucleo is not None:
        return _qualidade_nucleo(audio)
    if audio is None or getattr(audio, "info", None) is None:
        return None
    info = audio.info
    if isinstance(audio, FLAC):
        return QualidadeReal(
            formato="FLAC",
            bits=getattr(info, "bits_per_sample", None),
            taxa_hz=getattr(info, "sample_rate", None),
        )
    from mutagen.mp3 import MP3

    if isinstance(audio, MP3):
        return QualidadeReal(
            formato="MP3", bitrate_kbps=_kbps(getattr(info, "bitrate", None))
        )
    if isinstance(audio, MP4):
        codec = str(getattr(info, "codec", "") or "").strip().lower()
        if not codec:
            return None
        bitrate = _kbps(getattr(info, "bitrate", None))
        if codec.startswith("mp4a"):
            formato = "MP3" if codec in ("mp4a.6b", "mp4a.69") else "AAC"
            return QualidadeReal(formato=formato, bitrate_kbps=bitrate)
        if codec == "alac":
            return QualidadeReal(
                formato="ALAC",
                bits=getattr(info, "bits_per_sample", None),
                taxa_hz=getattr(info, "sample_rate", None),
            )
        if codec in ("ec-3", "ac-3", "ac-4"):
            formato = {"ec-3": "EAC3", "ac-3": "AC3", "ac-4": "AC4"}[codec]
            return QualidadeReal(formato=formato, bitrate_kbps=bitrate)
        formato = codec.split(".")[0].upper()
        if bitrate is not None:
            return QualidadeReal(formato=formato, bitrate_kbps=bitrate)
        return QualidadeReal(
            formato=formato,
            bits=getattr(info, "bits_per_sample", None),
            taxa_hz=getattr(info, "sample_rate", None),
        )
    return None


# ---------------------------------------------------------------------------
# Reserva local: leitura e escrita sobre o objeto aberto
# ---------------------------------------------------------------------------

_ID3_TEXTO: dict[str, type] = {
    "TITLE": id3.TIT2,
    "ARTIST": id3.TPE1,
    "ALBUMARTIST": id3.TPE2,
    "ALBUM": id3.TALB,
    "GENRE": id3.TCON,
    "DATE": id3.TDRC,
    "COPYRIGHT": id3.TCOP,
    "BPM": id3.TBPM,
    "ISRC": id3.TSRC,
    "COMPOSER": id3.TCOM,
    "LABEL": id3.TPUB,
    "CONDUCTOR": id3.TPE3,
    "LYRICIST": id3.TEXT,
    "PERFORMER": id3.TOPE,
    "WORK": id3.TIT1,
    "MEDIATYPE": id3.TMED,
    "ENCODER": id3.TENC,
    "LANGUAGE": id3.TLAN,
    "ARTISTSORT": id3.TSOP,
    "ALBUMARTISTSORT": id3.TSO2,
    "ALBUMSORT": id3.TSOA,
    "TITLESORT": id3.TSOT,
    "COMPILATION": id3.TCMP,
}
_ID3_TEXTO_INVERSO = {frame.__name__: chave for chave, frame in _ID3_TEXTO.items()}
_ID3_FRAMES_TEXTO = {
    nome
    for nome in dir(id3)
    if len(nome) == 4
    and nome.isupper()
    and isinstance(getattr(id3, nome), type)
    and issubclass(getattr(id3, nome), id3.TextFrame)
}
_MB_TXXX = {
    "MUSICBRAINZ_ALBUMID": "MusicBrainz Album Id",
    "MUSICBRAINZ_ARTISTID": "MusicBrainz Artist Id",
}
_MB_TXXX_INVERSO = {desc: chave for chave, desc in _MB_TXXX.items()}
_MB_UFID_OWNER = "http://musicbrainz.org"

_M4A_TEXTO = {
    "TITLE": "\xa9nam",
    "ARTIST": "\xa9ART",
    "ALBUMARTIST": "aART",
    "ALBUM": "\xa9alb",
    "GENRE": "\xa9gen",
    "DATE": "\xa9day",
    "COPYRIGHT": "cprt",
    "LYRICS": "\xa9lyr",
    "COMPOSER": "\xa9wrt",
    "COMMENT": "\xa9cmt",
    "ENCODER": "\xa9too",
    "WORK": "\xa9wrk",
    "ARTISTSORT": "soar",
    "ALBUMARTISTSORT": "soaa",
    "ALBUMSORT": "soal",
    "TITLESORT": "sonm",
}
_M4A_TEXTO_INVERSO = {atomo: chave for chave, atomo in _M4A_TEXTO.items()}
_M4A_FREEFORM_PREFIXO = "----:com.apple.iTunes:"
_PARES_NUMERO = (("TRACKNUMBER", "TRACKTOTAL"), ("DISCNUMBER", "DISCTOTAL"))
# Campos de ordenação com representação canônica própria (MP3
# TSOT/TSOA/TSOP/TSO2, M4A sonm/soal/soar/soaa, Vorbis a própria
# chave): ao gravar/remover um deles, a representação velha
# (TXXX:<campo>/freeform em qualquer caixa/namespace) sai junto --
# senão o player que lê a velha continua ordenando pelo código
# antigo/duplicado. TITLESORT/ALBUMSORT são cópia exata de
# TITLE/ALBUM (quem monta é metadata/retro_tags); ARTISTSORT/
# ALBUMARTISTSORT seguem como hoje, só a representação é limpa.
_CAMPOS_ORDENACAO = frozenset(
    {"TITLESORT", "ALBUMSORT", "ARTISTSORT", "ALBUMARTISTSORT"}
)


def _formato(caminho: str) -> str:
    ext = Path(caminho).suffix.lower()
    if ext == ".flac":
        return "flac"
    if ext == ".mp3":
        return "mp3"
    if ext in (".m4a", ".mp4"):
        return "m4a"
    raise ValueError(f"extensão sem suporte a tags: {ext or '(sem extensão)'}")


def _primeiro(valores: list[str] | None) -> str | None:
    return valores[0] if valores else None


def _fundir_pares(
    novas: dict[str, list[str]], existentes: dict[str, list[str]]
) -> None:
    for numero, total in _PARES_NUMERO:
        for lado, outro in ((numero, total), (total, numero)):
            if lado in novas and outro not in novas:
                herdado = existentes.get(outro)
                if herdado:
                    novas[outro] = list(herdado)


def _ler_flac(audio: FLAC) -> dict[str, list[str]]:
    tags: Any = audio.tags or {}
    return {chave.upper(): [str(v) for v in valores] for chave, valores in tags.items()}


def _ler_id3(
    audio: id3.ID3, vocabulario: VocabularioServico | None
) -> dict[str, list[str]]:
    resultado: dict[str, list[str]] = {}
    canonicas: set[str] = set()
    descricoes_link = (
        {descricao: campo for _, campo, descricao in vocabulario.links}
        if vocabulario
        else {}
    )
    for frame in audio.values():
        fid = frame.FrameID
        if fid == "APIC":
            continue
        if fid == "TXXX":
            chave = _MB_TXXX_INVERSO.get(frame.desc, frame.desc.upper())
            # Canônica presente manda: TXXX equivalente é legado de
            # outro editor e não sobrescreve o frame padrão.
            if chave not in canonicas:
                resultado[chave] = [str(v) for v in frame.text]
        elif fid == "WXXX":
            chave = descricoes_link.get(frame.desc, frame.desc.upper())
            resultado[chave] = [str(frame.url)]
        elif fid == "USLT":
            chave = "UNSYNCEDLYRICS" if frame.desc == "UNSYNCEDLYRICS" else "LYRICS"
            resultado[chave] = [str(frame.text)]
        elif fid == "COMM":
            if not frame.desc:
                resultado["COMMENT"] = [str(v) for v in frame.text]
        elif fid == "UFID":
            if frame.owner == _MB_UFID_OWNER:
                resultado["MUSICBRAINZ_TRACKID"] = [
                    frame.data.decode("ascii", "replace")
                ]
        elif fid in ("TRCK", "TPOS"):
            numero, total = separar_numero_total(
                _primeiro([str(v) for v in frame.text])
            )
            nomes = _PARES_NUMERO[0] if fid == "TRCK" else _PARES_NUMERO[1]
            if numero:
                resultado[nomes[0]] = [numero]
            if total:
                resultado[nomes[1]] = [total]
        elif isinstance(frame, id3.TextFrame):
            chave = _ID3_TEXTO_INVERSO.get(fid, fid)
            resultado[chave] = [str(v) for v in getattr(frame, "text", [])]
            canonicas.add(chave)
    return resultado


def _ler_m4a(audio: MP4) -> dict[str, list[str]]:
    resultado: dict[str, list[str]] = {}
    canonicas: set[str] = set()
    tags_brutas: Any = audio.tags
    tags_m4a: Any = tags_brutas or {}
    for atomo, bruto in tags_m4a.items():
        if atomo == "covr":
            continue
        valores = bruto if isinstance(bruto, list) else [bruto]
        if atomo in ("trkn", "disk"):
            numero, total = ([*list(valores[0]), 0, 0])[:2] if valores else (0, 0)
            nomes = _PARES_NUMERO[0] if atomo == "trkn" else _PARES_NUMERO[1]
            if numero:
                resultado[nomes[0]] = [str(numero)]
            if total:
                resultado[nomes[1]] = [str(total)]
        elif atomo == "tmpo":
            resultado["BPM"] = [str(v) for v in valores]
        elif atomo == "rtng":
            resultado["ITUNESADVISORY"] = [str(v) for v in valores]
        elif atomo == "cpil":
            resultado["COMPILATION"] = ["1" if v else "0" for v in valores]
        elif atomo.startswith("----:"):
            chave = atomo.rsplit(":", 1)[-1].upper()
            # Átomo canônico presente manda sobre o freeform legado.
            if chave not in canonicas:
                resultado[chave] = [
                    bytes(v).decode("utf-8", "replace") for v in valores
                ]
        elif atomo in _M4A_TEXTO_INVERSO:
            resultado[_M4A_TEXTO_INVERSO[atomo]] = [str(v) for v in valores]
            canonicas.add(_M4A_TEXTO_INVERSO[atomo])
        else:
            resultado[atomo] = [str(v) for v in valores]
    return resultado


def _comentario_fonte(
    novas: dict[str, list[str]], existentes: dict[str, list[str]]
) -> list[str]:
    if "COMMENT" in novas:
        return list(novas["COMMENT"])
    return list(existentes.get("COMMENT", []))


def _sem_valores_vazios(
    novas: dict[str, list[str]], opcoes: OpcoesTags
) -> dict[str, list[str]]:
    """Valor vazio preserva a tag; remoção exige ``remover_chaves``."""
    resultado: dict[str, list[str]] = {}
    for chave, valores in novas.items():
        reais = [valor for valor in valores if str(valor).strip()]
        if reais or chave in opcoes.remover_chaves:
            resultado[chave] = reais
    return resultado


def _sem_chaves_vazias(
    tags: Mapping[str, str | Sequence[str]] | None,
) -> dict[str, str | Sequence[str]] | None:
    if tags is None:
        return None
    resultado: dict[str, str | Sequence[str]] = {}
    for chave, valor in tags.items():
        valores = [valor] if isinstance(valor, str) else valor
        if any(str(item).strip() for item in valores):
            resultado[chave] = valor
    return resultado


def _aplicar_flac(
    audio: FLAC,
    novas: dict[str, list[str]],
    capa: bytes | None,
    opcoes: OpcoesTags,
    vocabulario: VocabularioServico | None,
    explicitas: set[str],
) -> None:
    existentes = _ler_flac(audio)
    if not opcoes.preservar_desconhecidas:
        audio.clear()
        existentes = {}
        if capa is None:
            audio.clear_pictures()
    _fundir_pares(novas, existentes)
    for chave in opcoes.remover_chaves:
        if chave not in explicitas and chave in audio:
            del audio[chave]
    for chave, valores in novas.items():
        if valores:
            audio[chave] = valores
        elif chave in audio:
            del audio[chave]
    if opcoes.aplicar_link_tags and vocabulario is not None and vocabulario.links:
        urls = urls_do_comentario(_comentario_fonte(novas, existentes), vocabulario)
        for campo in vocabulario.campos_link:
            if campo in explicitas or campo in opcoes.remover_chaves:
                continue
            if campo in urls:
                audio[campo] = [urls[campo]]
            elif campo in audio:
                del audio[campo]
    if capa:
        pic = Picture()
        pic.type = 3
        pic.mime = image_mime(capa)
        pic.desc = "cover"
        pic.data = capa
        audio.clear_pictures()
        audio.add_picture(pic)


def _remover_chave_id3(
    audio: id3.ID3, chave: str, vocabulario: VocabularioServico | None
) -> None:
    if chave in _ID3_TEXTO:
        audio.delall(_ID3_TEXTO[chave].__name__)
        if chave in _CAMPOS_ORDENACAO:
            for frame in list(audio.getall("TXXX")):
                if frame.desc.upper() == chave:
                    del audio[frame.HashKey]
    elif chave in ("TRACKNUMBER", "TRACKTOTAL"):
        audio.delall("TRCK")
    elif chave in ("DISCNUMBER", "DISCTOTAL"):
        audio.delall("TPOS")
    elif chave == "COMMENT":
        for hashkey in [
            k for k in audio if k.startswith("COMM:") and k.split(":")[1] == ""
        ]:
            del audio[hashkey]
    elif chave == "LYRICS":
        for frame in list(audio.getall("USLT")):
            if frame.desc != "UNSYNCEDLYRICS":
                del audio[frame.HashKey]
    elif chave == "UNSYNCEDLYRICS":
        for frame in list(audio.getall("USLT")):
            if frame.desc == "UNSYNCEDLYRICS":
                del audio[frame.HashKey]
    elif chave == "MUSICBRAINZ_TRACKID":
        for frame in list(audio.getall("UFID")):
            if frame.owner == _MB_UFID_OWNER:
                del audio[frame.HashKey]
    elif chave in _MB_TXXX:
        audio.delall(f"TXXX:{_MB_TXXX[chave]}")
    elif vocabulario and chave in vocabulario.campos_link:
        descricao = next(d for _, c, d in vocabulario.links if c == chave)
        audio.delall(f"WXXX:{descricao}")
    elif chave in _ID3_FRAMES_TEXTO:
        audio.delall(chave)
    else:
        audio.delall(f"TXXX:{chave}")
        for frame in list(audio.getall("TXXX")):
            if frame.desc.upper() == chave:
                del audio[frame.HashKey]


def _aplicar_id3(
    audio: id3.ID3,
    novas: dict[str, list[str]],
    capa: bytes | None,
    opcoes: OpcoesTags,
    vocabulario: VocabularioServico | None,
    explicitas: set[str],
) -> int:
    """Aplica no objeto aberto; devolve a versão ID3 do save."""
    existentes = _ler_id3(audio, vocabulario)
    if not opcoes.preservar_desconhecidas:
        for hashkey in list(audio.keys()):
            del audio[hashkey]
        existentes = {}
    _fundir_pares(novas, existentes)
    if novas.get("YEAR") and not (
        novas.get("DATE") or ("DATE" not in novas and existentes.get("DATE"))
    ):
        novas.setdefault("DATE", novas["YEAR"])
    for chave in opcoes.remover_chaves:
        if chave not in explicitas:
            _remover_chave_id3(audio, chave, vocabulario)
    for chave, valores in novas.items():
        if chave in ("TRACKNUMBER", "TRACKTOTAL", "DISCNUMBER", "DISCTOTAL", "YEAR"):
            continue
        _remover_chave_id3(audio, chave, vocabulario)
        if not valores:
            continue
        if chave in _ID3_TEXTO:
            frame_cls = _ID3_TEXTO[chave]
            audio[frame_cls.__name__] = frame_cls(encoding=3, text=valores)
        elif chave == "COMMENT":
            audio.add(id3.COMM(encoding=3, lang="eng", desc="", text=valores))
        elif chave == "LYRICS":
            audio.add(
                id3.USLT(encoding=3, lang=opcoes.idioma_uslt, desc="", text=valores[0])
            )
        elif chave == "UNSYNCEDLYRICS":
            audio.add(
                id3.USLT(
                    encoding=3,
                    lang=opcoes.idioma_uslt,
                    desc="UNSYNCEDLYRICS",
                    text=valores[0],
                )
            )
        elif chave == "MUSICBRAINZ_TRACKID":
            audio.add(
                id3.UFID(
                    owner=_MB_UFID_OWNER, data=valores[0].encode("ascii", "replace")
                )
            )
        elif chave in _MB_TXXX:
            audio.add(id3.TXXX(encoding=3, desc=_MB_TXXX[chave], text=valores))
        elif chave in _ID3_FRAMES_TEXTO:
            frame_cls = getattr(id3, chave)
            audio[chave] = frame_cls(encoding=3, text=valores)
        else:
            audio.add(id3.TXXX(encoding=3, desc=chave, text=valores))
    for (nome_numero, nome_total), fid in zip(
        _PARES_NUMERO, ("TRCK", "TPOS"), strict=True
    ):
        if nome_numero not in novas and nome_total not in novas:
            continue
        texto = numero_e_total(
            _primeiro(novas.get(nome_numero)), _primeiro(novas.get(nome_total))
        )
        if texto is None and _primeiro(novas.get(nome_total)):
            texto = f"0/{_primeiro(novas.get(nome_total))}"
        audio.delall(fid)
        if texto:
            frame_cls = getattr(id3, fid)
            audio[fid] = frame_cls(encoding=3, text=[texto])
    if "YEAR" in novas and not novas["YEAR"] and "DATE" not in explicitas:
        atual = existentes.get("DATE", [])
        if atual and len(atual[0]) == 4 and atual[0].isdigit():
            audio.delall("TDRC")
    if opcoes.aplicar_link_tags and vocabulario is not None and vocabulario.links:
        urls = urls_do_comentario(_comentario_fonte(novas, existentes), vocabulario)
        for _prefixo, campo, descricao in vocabulario.links:
            if campo in explicitas or campo in opcoes.remover_chaves:
                continue
            chave = f"WXXX:{descricao}"
            url = urls.get(campo)
            if url:
                try:
                    url.encode("latin-1")
                except UnicodeEncodeError:
                    url = None
            audio.pop(chave, None)
            if url:
                audio.add(id3.WXXX(encoding=3, desc=descricao, url=url))
    if capa:
        audio.delall("APIC")
        audio.add(
            id3.APIC(encoding=3, mime=image_mime(capa), type=3, desc="cover", data=capa)
        )
    tem_multi = any(len(v) > 1 for v in novas.values())
    return opcoes.id3_v2_version or (4 if tem_multi else 3)


def _atomo_m4a(chave: str) -> str:
    if chave in _M4A_TEXTO:
        return _M4A_TEXTO[chave]
    if chave in ("TRACKNUMBER", "TRACKTOTAL"):
        return "trkn"
    if chave in ("DISCNUMBER", "DISCTOTAL"):
        return "disk"
    if chave == "BPM":
        return "tmpo"
    if chave == "ITUNESADVISORY":
        return "rtng"
    if chave == "COMPILATION":
        return "cpil"
    if chave.startswith(("©", "----:")) or (chave.islower() and len(chave) == 4):
        return chave
    return f"{_M4A_FREEFORM_PREFIXO}{chave}"


def _inteiro(texto: str | None, padrao: int = 0) -> int:
    try:
        return int(float(str(texto)))
    except (TypeError, ValueError):
        return padrao


def _remover_livres_m4a(audio: MP4, chave: str) -> None:
    """Apaga freeforms ``----:*:<chave>`` (qualquer namespace/caixa)."""
    tags_m4a: Any = audio.tags
    for atomo in list((tags_m4a or {}).keys()):
        if (
            str(atomo).startswith("----:")
            and str(atomo).rsplit(":", 1)[-1].upper() == chave
        ):
            audio.pop(atomo, None)


def _aplicar_m4a(
    audio: MP4,
    novas: dict[str, list[str]],
    capa: bytes | None,
    opcoes: OpcoesTags,
    vocabulario: VocabularioServico | None,
    explicitas: set[str],
) -> None:
    if audio.tags is None:
        audio.add_tags()
    existentes = _ler_m4a(audio)
    if not opcoes.preservar_desconhecidas:
        audio.delete()
        if audio.tags is None:
            audio.add_tags()
        existentes = {}
    _fundir_pares(novas, existentes)
    if novas.get("YEAR") and not (
        novas.get("DATE") or ("DATE" not in novas and existentes.get("DATE"))
    ):
        novas.setdefault("DATE", novas["YEAR"])
    for chave in opcoes.remover_chaves:
        if chave not in explicitas:
            audio.pop(_atomo_m4a(chave), None)
            if chave in _CAMPOS_ORDENACAO:
                _remover_livres_m4a(audio, chave)
    for chave, valores in novas.items():
        if chave in ("TRACKNUMBER", "TRACKTOTAL", "DISCNUMBER", "DISCTOTAL", "YEAR"):
            continue
        atomo = _atomo_m4a(chave)
        audio.pop(atomo, None)
        if chave in _CAMPOS_ORDENACAO:
            _remover_livres_m4a(audio, chave)
        if not valores:
            continue
        if atomo == "tmpo":
            audio[atomo] = [_inteiro(valores[0])]
        elif atomo == "rtng":
            audio[atomo] = [_inteiro(valores[0], 1) or 1]
        elif atomo == "cpil":
            audio[atomo] = [valores[0] not in ("0", "false", "False", "")]
        elif atomo.startswith("----:"):
            audio[atomo] = [MP4FreeForm(v.encode("utf-8")) for v in valores]
        else:
            audio[atomo] = valores
    for (nome_numero, nome_total), atomo in zip(
        _PARES_NUMERO, ("trkn", "disk"), strict=True
    ):
        if nome_numero not in novas and nome_total not in novas:
            continue
        numero = _inteiro(_primeiro(novas.get(nome_numero)))
        total = _inteiro(_primeiro(novas.get(nome_total)))
        audio.pop(atomo, None)
        if numero or total:
            audio[atomo] = [(numero, total)]
    if "YEAR" in novas and not novas["YEAR"] and "DATE" not in explicitas:
        atual = existentes.get("DATE", [])
        if atual and len(atual[0]) == 4 and atual[0].isdigit():
            audio.pop("\xa9day", None)
    if opcoes.aplicar_link_tags and vocabulario is not None and vocabulario.links:
        urls = urls_do_comentario(_comentario_fonte(novas, existentes), vocabulario)
        for campo in vocabulario.campos_link:
            if campo in explicitas or campo in opcoes.remover_chaves:
                continue
            atomo = f"{_M4A_FREEFORM_PREFIXO}{campo}"
            audio.pop(atomo, None)
            if campo in urls:
                audio[atomo] = [MP4FreeForm(urls[campo].encode("utf-8"))]
    if capa:
        formato = (
            MP4Cover.FORMAT_PNG
            if image_mime(capa) == "image/png"
            else MP4Cover.FORMAT_JPEG
        )
        audio["covr"] = [MP4Cover(capa, imageformat=formato)]


def _letra_de(
    letra: LetraEmbutida | Mapping[str, Any] | str | None,
) -> LetraEmbutida | None:
    if letra is None:
        return None
    if isinstance(letra, LetraEmbutida):
        pronta = letra
    elif isinstance(letra, str):
        pronta = LetraEmbutida(texto=letra)
    else:
        pronta = LetraEmbutida(
            texto=str(letra.get("texto") or letra.get("text") or ""),
            fonte=letra.get("fonte") or letra.get("source"),
            idioma=letra.get("idioma") or letra.get("language"),
            bilingue=bool(letra.get("bilingue") or letra.get("bilingual")),
            tipo_traducao=str(
                letra.get("tipo_traducao") or letra.get("translation_kind") or ""
            ),
        )
    return pronta if pronta.texto.strip() else None


# ---------------------------------------------------------------------------
# Sessão
# ---------------------------------------------------------------------------


class SessaoArquivo:
    """Um arquivo aberto uma vez: ler tudo e gravar tudo num save só.

    ``preferir_local=True`` força a reserva local mesmo com o núcleo
    novo: é o caminho de quem precisa mexer no objeto aberto antes
    do save (vendor/padding do FLAC, links legados, capa com
    encolhimento), comportamento que a primitiva do núcleo não
    reproduz sem parâmetro novo. Sem isso e com o núcleo novo, a
    leitura e a gravação genéricas são as dele.
    """

    def __init__(
        self,
        caminho: str | os.PathLike[str],
        vocabulario: VocabularioServico | None = None,
        *,
        preferir_local: bool = False,
        formato: str | None = None,
    ) -> None:
        self.caminho = str(caminho)
        # ``formato`` explícito para o staging do download, onde o
        # arquivo ainda se chama ``~tmp_NN.tmp`` e a extensão não diz
        # o formato (antes renomeava só para o núcleo reconhecer).
        self.formato = formato or _formato(self.caminho)
        if formato is not None:
            preferir_local = True
        self.vocabulario = vocabulario
        self._local = preferir_local or _SessaoNucleo is None
        self._sessao_nucleo: Any = None
        self._audio: Any = None
        self._id3: id3.ID3 | None = None
        self.tinha_cabecalho_id3 = True
        self._mp3_ilegivel = False
        self._versao_id3: int | None = None
        if self._local:
            self._abrir_local()
        else:
            assert _SessaoNucleo is not None
            self._sessao_nucleo = _SessaoNucleo(self.caminho, vocabulario)

    def _abrir_local(self) -> None:
        if self.formato == "flac":
            self._audio = FLAC(self.caminho)
        elif self.formato == "m4a":
            self._audio = MP4(self.caminho)
            if self._audio.tags is None:
                self._audio.add_tags()
        else:
            try:
                from mutagen.mp3 import MP3

                self._audio = MP3(self.caminho)
            except Exception:
                self._audio = None
            if self._audio is not None and self._audio.tags is None:
                self._audio.add_tags()
                self.tinha_cabecalho_id3 = False
            if self._audio is not None:
                self._id3 = self._audio.tags
            else:
                try:
                    self._id3 = id3.ID3(self.caminho)
                except ID3NoHeaderError:
                    self._id3 = id3.ID3()
                    self.tinha_cabecalho_id3 = False
                    # Nem áudio MP3 nem cabeçalho ID3: arquivo
                    # ilegível. A leitura levanta (e a falha fica
                    # cacheada) em vez de devolver tags vazias como
                    # se o arquivo estivesse bom e sem tags.
                    self._mp3_ilegivel = True

    @property
    def audio(self) -> Any:
        """Objeto mutagen aberto (só na reserva local).

        Para o FLAC é o ``FLAC``; para o MP3, o ``ID3`` (frames);
        para o M4A, o ``MP4``. Quem mexe aqui grava com
        :meth:`salvar` -- um save só no fim.
        """
        if not self._local:
            raise RuntimeError(
                "sessão do núcleo não expõe o objeto; use preferir_local=True"
            )
        return self._id3 if self.formato == "mp3" else self._audio

    @property
    def audio_completo(self) -> Any:
        """Objeto com ``.info`` (FLAC/MP3/MP4), quando o parse o deu."""
        if not self._local:
            raise RuntimeError(
                "sessão do núcleo não expõe o objeto; use preferir_local=True"
            )
        return self._audio

    # -- leitura ------------------------------------------------------
    def _tags_atuais(self) -> dict[str, list[str]]:
        if self.formato == "flac":
            return _ler_flac(self._audio)
        if self.formato == "m4a":
            return _ler_m4a(self._audio)
        assert self._id3 is not None
        return _ler_id3(self._id3, self.vocabulario)

    def _capas_atuais(self) -> tuple[bytes, ...]:
        if self.formato == "flac":
            return tuple(bytes(pic.data) for pic in self._audio.pictures if pic.data)
        if self.formato == "m4a":
            capas = (self._audio.tags or {}).get("covr") or []
            return tuple(bytes(capa) for capa in capas)
        assert self._id3 is not None
        return tuple(
            bytes(frame.data) for frame in self._id3.getall("APIC") if frame.data
        )

    def _arte_atual(self) -> tuple[tuple[Any, ...], ...]:
        """Retrato da arte no formato do snapshot do ``tags``."""
        if self.formato == "flac":
            return tuple(
                (pic.type, pic.mime, pic.desc, len(pic.data))
                for pic in self._audio.pictures
            )
        if self.formato == "mp3":
            assert self._id3 is not None
            return tuple(
                (frame.mime, frame.type, frame.desc, len(frame.data))
                for frame in self._id3.getall("APIC")
            )
        capas = (self._audio.tags or {}).get("covr") or []
        return tuple((len(bytes(capa)),) for capa in capas)

    def _snapshot_texto(self) -> dict[str, list[str]]:
        if self.formato == "flac":
            return {
                chave.upper(): [str(v) for v in valores]
                for chave, valores in (self._audio.tags or {}).items()
            }
        if self.formato == "m4a":
            return self._tags_atuais()
        assert self._id3 is not None
        texto: dict[str, list[str]] = {}
        for chave, frame in self._id3.items():
            if chave.startswith("APIC"):
                continue
            valores = getattr(frame, "text", None)
            url = getattr(frame, "url", None)
            if isinstance(valores, str):
                # USLT guarda o texto como str, não lista.
                texto[chave] = [valores]
            elif valores is not None:
                texto[chave] = [str(v) for v in valores]
            elif isinstance(url, str) and url:
                texto[chave] = [url]
            else:
                texto[chave] = [repr(frame)]
        return texto

    def _freeforms_itunes(self) -> dict[str, list[str]] | None:
        if self.formato != "m4a":
            return None
        resultado: dict[str, list[str]] = {}
        for atomo, bruto in (self._audio.tags or {}).items():
            if not atomo.startswith(_M4A_FREEFORM_PREFIXO):
                continue
            chave = atomo[len(_M4A_FREEFORM_PREFIXO) :].upper()
            valores = bruto if isinstance(bruto, list) else [bruto]
            resultado[chave] = [bytes(v).decode("utf-8", "replace") for v in valores]
        return resultado

    def _letra_atual(self, tags: dict[str, list[str]]) -> tuple[str | None, str | None]:
        if self.formato == "mp3":
            assert self._id3 is not None
            for frame in self._id3.getall("USLT"):
                if frame.text:
                    fonte = str(getattr(frame, "desc", "") or "").strip() or None
                    return str(frame.text), fonte
            return None, None
        texto = _primeiro(tags.get("LYRICS")) or _primeiro(tags.get("UNSYNCEDLYRICS"))
        fonte = (_primeiro(tags.get("LYRICS_SOURCE")) or "").strip() or None
        return (texto or None), fonte

    def leitura(self) -> LeituraArquivo:
        """Tags + qualidade real + duração + capa, do objeto já aberto."""
        if self._mp3_ilegivel:
            raise ValueError(f"MP3 ilegível (sem áudio nem ID3): {self.caminho}")
        if not self._local:
            lida = self._sessao_nucleo.leitura()
            tags_nucleo = {chave: list(v) for chave, v in lida.tags.items()}
            letra_texto = _primeiro(tags_nucleo.get("LYRICS")) or _primeiro(
                tags_nucleo.get("UNSYNCEDLYRICS")
            )
            letra_fonte = (
                _primeiro(tags_nucleo.get("LYRICS_SOURCE")) or ""
            ).strip() or None
            capas: tuple[bytes, ...] = (lida.capa,) if lida.capa else ()
            if lida.formato == "mp3":
                # MP3 guarda a origem na descrição do USLT, que o
                # leitor do núcleo não entrega: sem ela o
                # --refazer-pausas sobrescreveria letra de outro
                # provedor. Recupera direto do ID3.
                try:
                    id3_mp3 = id3.ID3(self.caminho)
                except Exception:  # noqa: BLE001 -- sem ID3, segue sem fonte
                    id3_mp3 = None
                if id3_mp3 is not None:
                    # Texto+origem do MESMO (primeiro) USLT: o núcleo
                    # colapsa vários USLT na chave LYRICS (último vence)
                    # e misturar com a origem do primeiro troca o dono.
                    for frame in id3_mp3.getall("USLT"):
                        if frame.text:
                            letra_texto = str(frame.text)
                            letra_fonte = (
                                str(getattr(frame, "desc", "") or "").strip() or None
                            )
                            break
                    capas_mp3 = tuple(
                        bytes(frame.data)
                        for frame in id3_mp3.getall("APIC")
                        if frame.data
                    )
                    if capas_mp3:
                        capas = capas_mp3
            elif lida.formato == "flac":
                # Todas as imagens (comparação de capas precisa da
                # maior, não só da primeira que o núcleo entrega).
                try:
                    capas_flac = tuple(
                        bytes(pic.data)
                        for pic in FLAC(self.caminho).pictures
                        if pic.data
                    )
                except Exception:  # noqa: BLE001 -- ilegível: fica a do núcleo
                    capas_flac = ()
                if capas_flac:
                    capas = capas_flac
            elif lida.formato == "m4a":
                try:
                    tags_m4a: Any = MP4(self.caminho).tags
                    capas_m4a = tuple(
                        bytes(capa) for capa in ((tags_m4a or {}).get("covr") or [])
                    )
                except Exception:  # noqa: BLE001 -- ilegível: fica a do núcleo
                    capas_m4a = ()
                if capas_m4a:
                    capas = capas_m4a
            return LeituraArquivo(
                caminho=lida.caminho,
                formato=lida.formato,
                tags={chave: list(v) for chave, v in lida.tags.items()},
                qualidade=lida.qualidade,
                duracao_s=lida.duracao_s,
                capa=lida.capa,
                bits_amostra=lida.bits_amostra,
                taxa_amostragem_hz=lida.taxa_amostragem_hz,
                freeforms_itunes=lida.freeforms_itunes,
                capas=capas,
                letra_texto=letra_texto or None,
                letra_fonte=letra_fonte,
                assinatura=assinatura_arquivo(self.caminho),
            )
        info = getattr(self._audio, "info", None)
        duracao = getattr(info, "length", None)
        bits = getattr(info, "bits_per_sample", None)
        taxa = getattr(info, "sample_rate", None)
        capas = self._capas_atuais()
        tags = self._tags_atuais()
        letra_texto, letra_fonte = self._letra_atual(tags)
        return LeituraArquivo(
            caminho=self.caminho,
            formato=self.formato,
            tags=tags,
            qualidade=qualidade_de_objeto(self._audio),
            duracao_s=(
                float(duracao)
                if isinstance(duracao, (int, float)) and duracao > 0
                else None
            ),
            capa=capas[0] if capas else None,
            bits_amostra=bits if isinstance(bits, int) and bits > 0 else None,
            taxa_amostragem_hz=taxa if isinstance(taxa, int) and taxa > 0 else None,
            freeforms_itunes=self._freeforms_itunes(),
            capas=capas,
            arte=self._arte_atual(),
            snapshot_texto=self._snapshot_texto(),
            letra_texto=letra_texto,
            letra_fonte=letra_fonte,
            assinatura=assinatura_arquivo(self.caminho),
        )

    # -- escrita ------------------------------------------------------
    def aplicar_tags(
        self,
        tags: Mapping[str, str | Sequence[str]] | None,
        *,
        capa: bytes | None = None,
        opcoes: OpcoesTags | None = None,
        vocabulario: VocabularioServico | None = None,
    ) -> None:
        """Aplica tags/capa no objeto aberto, SEM salvar (reserva local).

        Mesma semântica do ``gravar_tags`` do núcleo; o save fica
        para :meth:`salvar`, depois dos ajustes locais de quem chama
        (links legados, vendor, capa por arquivo).
        """
        if not self._local:
            raise RuntimeError(
                "aplicar_tags sem save é da reserva local; use preferir_local=True"
            )
        opcoes = opcoes or OpcoesTags()
        vocabulario = vocabulario if vocabulario is not None else self.vocabulario
        novas: dict[str, list[str]] = {}
        explicitas: set[str] = set()
        if tags is not None:
            brutas = normalizar_tags(tags, opcoes)
            explicitas = set(brutas)
            novas = _sem_valores_vazios(brutas, opcoes)
            if novas.get("COMMENT"):
                valores = novas["COMMENT"]
                ordenado = _comentario.ordenar_comentario(
                    valores[0] if len(valores) == 1 else valores
                )
                novas["COMMENT"] = [ordenado] if ordenado else []
            for chave in opcoes.remover_chaves:
                if chave not in explicitas:
                    novas.setdefault(chave, [])
        elif capa is None:
            return
        if self.formato == "flac":
            _aplicar_flac(self._audio, novas, capa, opcoes, vocabulario, explicitas)
        elif self.formato == "m4a":
            _aplicar_m4a(self._audio, novas, capa, opcoes, vocabulario, explicitas)
        else:
            assert self._id3 is not None
            versao_existente = self._id3.version[1]
            self._versao_id3 = _aplicar_id3(
                self._id3, novas, capa, opcoes, vocabulario, explicitas
            )
            if (
                opcoes.id3_v2_version is None
                and versao_existente == 4
                and self.tinha_cabecalho_id3
            ):
                # Arquivo já em v2.4 não rebaixa para v2.3 só porque
                # os valores novos são únicos (normalização offline).
                # Versão explícita nas opções continua mandando.
                self._versao_id3 = 4

    def aplicar_letra(
        self, letra: LetraEmbutida | Mapping[str, Any] | str | None
    ) -> bool:
        """Aplica a letra no objeto aberto, SEM salvar. ``False`` se vazia."""
        pronta = _letra_de(letra)
        if pronta is None:
            return False
        if not self._local:
            raise RuntimeError(
                "aplicar_letra sem save é da reserva local; use preferir_local=True"
            )
        linha = (
            _letra_comentario.build_line(
                pronta.fonte,
                bilingual=pronta.bilingue,
                language=pronta.idioma,
                translation_kind=pronta.tipo_traducao,
            )
            if pronta.fonte
            else None
        )
        if self.formato == "flac":
            audio = self._audio
            audio["LYRICS"] = pronta.texto
            if pronta.fonte:
                audio["LYRICS_SOURCE"] = pronta.fonte
            if pronta.idioma:
                audio["LYRICS_LANG"] = pronta.idioma
            audio["LYRICS_BILINGUAL"] = "1" if pronta.bilingue else "0"
            if linha is not None:
                audio["COMMENT"] = _letra_comentario.merge_flac(
                    audio.get("COMMENT"), linha
                )
        elif self.formato == "m4a":
            audio = self._audio

            def _freeform(chave: str, valor: Any) -> None:
                audio[f"{_M4A_FREEFORM_PREFIXO}{chave}"] = [
                    MP4FreeForm(str(valor).encode("utf-8"))
                ]

            audio["\xa9lyr"] = [pronta.texto]
            if pronta.fonte:
                _freeform("LYRICS_SOURCE", pronta.fonte)
            if pronta.idioma:
                _freeform("LYRICS_LANG", pronta.idioma)
            _freeform("LYRICS_BILINGUAL", "1" if pronta.bilingue else "0")
            if linha is not None:
                audio["\xa9cmt"] = [
                    _letra_comentario.merge_flac(audio.get("\xa9cmt"), linha)
                ]
        else:
            assert self._id3 is not None
            audio_id3 = self._id3
            for frame in list(audio_id3.getall("USLT")):
                if frame.desc != "UNSYNCEDLYRICS":
                    del audio_id3[frame.HashKey]
            lang = uslt_lang(pronta.idioma, pronta.bilingue)
            audio_id3.add(
                id3.USLT(
                    encoding=3, lang=lang, desc=pronta.fonte or "", text=pronta.texto
                )
            )
            if pronta.idioma:
                audio_id3.delall("TXXX:LYRICS_LANG")
                audio_id3.add(
                    id3.TXXX(encoding=3, desc="LYRICS_LANG", text=pronta.idioma)
                )
            audio_id3.delall("TXXX:LYRICS_BILINGUAL")
            audio_id3.add(
                id3.TXXX(
                    encoding=3,
                    desc="LYRICS_BILINGUAL",
                    text="1" if pronta.bilingue else "0",
                )
            )
            if linha is not None:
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
                    comm.text = [_letra_comentario.merge_mp3(atual, linha)]
                else:
                    audio_id3.add(
                        id3.COMM(encoding=3, lang="eng", desc="", text=[linha])
                    )
        return True

    def _tem_frame_multivalorado(self) -> bool:
        """Algum frame de texto com 2+ valores (só o ID3v2.4 guarda)."""
        if self._id3 is None:
            return False
        for frame in self._id3.values():
            valores = getattr(frame, "text", None)
            if isinstance(valores, (list, tuple)) and len(valores) > 1:
                return True
        return False

    def salvar(
        self,
        *,
        padding: Any = None,
        v2_version: int | None = None,
    ) -> None:
        """Um save só do objeto aberto (reserva local) e invalida a cache."""
        if not self._local:
            raise RuntimeError(
                "salvar avulso é da reserva local; use preferir_local=True"
            )
        if self.formato == "flac":
            if padding is None:
                self._audio.save()
            else:
                self._audio.save(padding=padding)
        elif self.formato == "m4a":
            self._audio.save()
        else:
            assert self._id3 is not None
            versao = v2_version or self._versao_id3 or 4
            if v2_version is None and versao == 3 and self._tem_frame_multivalorado():
                # Sem versão forçada por quem chama, v2.3 não tem texto
                # multivalorado: o mutagen juntaria os valores num texto
                # só. Preservar os valores manda mais que preservar a
                # versão antiga do arquivo. Versão explícita é decisão
                # de quem chama (ex.: download sem multi-tags grava
                # v2.3 de propósito, IDs do MusicBrainz unidos por "/")
                # e nunca é sobrescrita aqui.
                versao = 4
            if self._audio is not None:
                self._audio.save(self.caminho, v2_version=versao)
            else:
                self._id3.save(self.caminho, v2_version=versao)
        invalidar_leitura(self.caminho)

    def gravar(
        self,
        tags: Mapping[str, str | Sequence[str]] | None = None,
        *,
        capa: bytes | None = None,
        letra: LetraEmbutida | Mapping[str, Any] | str | None = None,
        opcoes: OpcoesTags | None = None,
        vocabulario: VocabularioServico | None = None,
    ) -> None:
        """Grava tags + letra + capa num save só (o que vier ``None`` fica).

        Nada para gravar = nenhum save (arquivo intacto). Letra vazia
        não apaga a existente.
        """
        opcoes = opcoes if opcoes is not None else OpcoesTags()
        letra_pronta = _letra_de(letra)
        tags = _sem_chaves_vazias(tags)
        if not tags and not opcoes.remover_chaves:
            tags = None
        if tags is None and opcoes.remover_chaves:
            tags = {}
        if (
            tags is None
            and capa is None
            and letra_pronta is None
            and not opcoes.remover_chaves
        ):
            return
        if not self._local:
            # Núcleo novo: a primitiva dele, com a letra traduzida
            # para o tipo dele (mesmos campos).
            _LetraNucleo: Any = getattr(_tags_mod, "LetraEmbutida", None)

            self._sessao_nucleo.gravar(
                tags,
                capa=capa,
                letra=(
                    _LetraNucleo(
                        texto=letra_pronta.texto,
                        fonte=letra_pronta.fonte,
                        idioma=letra_pronta.idioma,
                        bilingue=letra_pronta.bilingue,
                        tipo_traducao=letra_pronta.tipo_traducao,
                    )
                    if letra_pronta is not None
                    else None
                ),
                opcoes=opcoes,
                vocabulario=vocabulario,
            )
            invalidar_leitura(self.caminho)
            return
        so_letra = tags is None and capa is None
        if not so_letra:
            self.aplicar_tags(tags, capa=capa, opcoes=opcoes, vocabulario=vocabulario)
        if letra_pronta is not None:
            self.aplicar_letra(letra_pronta)
        # Só letra sem versão explícita: v2.4, como a injeção do
        # motor (forçar v2.3 achataria campos multivalorados).
        versao = None
        if so_letra and self.formato == "mp3":
            versao = opcoes.id3_v2_version or 4
        self.salvar(v2_version=versao)


def ler_arquivo(
    caminho: str | os.PathLike[str],
    vocabulario: VocabularioServico | None = None,
) -> LeituraArquivo:
    """Um parse só: tags + qualidade real + duração + capa de ``caminho``."""
    return SessaoArquivo(caminho, vocabulario).leitura()


def gravar_tags_e_letra(
    caminho: str | os.PathLike[str],
    tags: Mapping[str, str | Sequence[str]] | None = None,
    *,
    capa: bytes | None = None,
    letra: LetraEmbutida | Mapping[str, Any] | str | None = None,
    opcoes: OpcoesTags | None = None,
    vocabulario: VocabularioServico | None = None,
) -> None:
    """Tags + letra + capa num parse e num save só (ver :class:`SessaoArquivo`)."""
    SessaoArquivo(caminho, vocabulario).gravar(
        tags, capa=capa, letra=letra, opcoes=opcoes, vocabulario=vocabulario
    )


# ---------------------------------------------------------------------------
# Cache curta de leituras por assinatura
# ---------------------------------------------------------------------------

_CACHE_MAX_ENTRADAS = 128
_CACHE_MAX_BYTES_CAPA = 96 * 1024 * 1024
_cache: OrderedDict[tuple[str, int], LeituraArquivo] = OrderedDict()
# Falha de leitura também é cacheada por assinatura: arquivo
# corrompido não é reparseado a cada consumidor (IDs, snapshot,
# capa) dentro da mesma execução; regravado, a assinatura muda e
# a leitura é tentada de novo.
_cache_falhas: OrderedDict[
    tuple[str, int], tuple[tuple[int, int, int], BaseException]
] = OrderedDict()
_cache_trava = threading.Lock()


def _chave_cache(
    caminho: str | os.PathLike[str],
    vocabulario: VocabularioServico | None = None,
) -> tuple[str, int]:
    # O vocabulário muda a tradução dos WXXX do MP3: leituras com
    # vocabulários diferentes não se reaproveitam.
    return (os.path.normcase(os.path.abspath(str(caminho))), id(vocabulario))


def _bytes_capa(leitura: LeituraArquivo) -> int:
    return sum(len(capa) for capa in leitura.capas) or (
        len(leitura.capa) if leitura.capa else 0
    )


def _guardar_no_cache(chave: tuple[str, int], leitura: LeituraArquivo) -> None:
    with _cache_trava:
        _cache_falhas.pop(chave, None)
        _cache[chave] = leitura
        _cache.move_to_end(chave)
        total_capa = sum(_bytes_capa(item) for item in _cache.values())
        while len(_cache) > _CACHE_MAX_ENTRADAS or (
            total_capa > _CACHE_MAX_BYTES_CAPA and len(_cache) > 1
        ):
            _chave_velha, velha = _cache.popitem(last=False)
            total_capa -= _bytes_capa(velha)


def guardar_leitura_cache(
    leitura: LeituraArquivo,
    vocabulario: VocabularioServico | None = None,
) -> None:
    """Semeia a cache com uma leitura já feita (ex.: a da sessão aberta).

    Só entra se a assinatura ainda confere com o arquivo em disco.
    """
    if leitura.assinatura is None:
        return
    if assinatura_arquivo(leitura.caminho) != leitura.assinatura:
        return
    _guardar_no_cache(_chave_cache(leitura.caminho, vocabulario), leitura)


def ler_arquivo_cacheado(
    caminho: str | os.PathLike[str],
    vocabulario: VocabularioServico | None = None,
) -> LeituraArquivo:
    """Como :func:`ler_arquivo`, reaproveitando leitura de mesma assinatura.

    A conferência é mtime (ns) + tamanho + inode: arquivo regravado
    (por nós ou por fora) tem assinatura nova e é relido. A leitura
    devolvida é compartilhada -- quem chama não deve mutar o
    dicionário de tags dela (copie se precisar). Falha de leitura
    também fica cacheada pela assinatura e é relançada.
    """
    assinatura = assinatura_arquivo(caminho)
    chave = _chave_cache(caminho, vocabulario)
    if assinatura is not None:
        with _cache_trava:
            guardada = _cache.get(chave)
            if guardada is not None and guardada.assinatura == assinatura:
                _cache.move_to_end(chave)
                return guardada
            falha = _cache_falhas.get(chave)
            if falha is not None and falha[0] == assinatura:
                _cache_falhas.move_to_end(chave)
                raise falha[1]
    try:
        leitura = ler_arquivo(caminho, vocabulario)
    except BaseException as exc:
        if assinatura is not None and not isinstance(
            exc, (KeyboardInterrupt, SystemExit)
        ):
            with _cache_trava:
                _cache_falhas[chave] = (assinatura, exc)
                _cache_falhas.move_to_end(chave)
                while len(_cache_falhas) > _CACHE_MAX_ENTRADAS:
                    _cache_falhas.popitem(last=False)
        raise
    if leitura.assinatura is not None:
        _guardar_no_cache(chave, leitura)
    return leitura


def leitura_cacheada_ou_none(
    caminho: str | os.PathLike[str],
    vocabulario: VocabularioServico | None = None,
) -> LeituraArquivo | None:
    """Leitura cacheada, ou ``None`` se o arquivo não parseia.

    Para consumidores que toleram leitura parcial e têm caminho
    próprio de reserva (IDs, snapshot, decisão de capa): a falha
    fica cacheada pela assinatura, sem reparse a cada consumidor.
    """
    try:
        return ler_arquivo_cacheado(caminho, vocabulario)
    except Exception:
        return None


def invalidar_leitura(caminho: str | os.PathLike[str]) -> None:
    """Esquece a leitura cacheada de ``caminho`` (após gravar nele)."""
    prefixo = _chave_cache(caminho)[0]
    with _cache_trava:
        for chave in [c for c in _cache if c[0] == prefixo]:
            del _cache[chave]
        for chave in [c for c in _cache_falhas if c[0] == prefixo]:
            del _cache_falhas[chave]


def limpar_cache_leituras() -> None:
    """Esvazia a cache de leituras (testes e fim de execução)."""
    with _cache_trava:
        _cache.clear()
        _cache_falhas.clear()
