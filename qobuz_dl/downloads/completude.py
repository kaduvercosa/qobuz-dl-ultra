"""Auditoria de completude do existente e do álbum (contrato do núcleo).

Existente não prova completude: faixa já no disco só conta completa
quando letras (sincronizada ou ausência provada na cascata), tags,
COMMENT técnico, capa embutida e ordenação exata foram conferidos no
arquivo. O marcador ``[INCOMPLETE]`` só sai com essa auditoria
completa provada (``CompletudeAlbum``/``finalizar_pasta_album`` do
ultra-core novo); com núcleo publicado antigo, que ainda não declara
o contrato, a mesma regra roda localmente -- clone editável
desencontrado (núcleo novo + qobuz, ou o contrário) não quebra nem
volta a tirar o marcador sem dever.
"""

from __future__ import annotations

import os
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

_CompletudeNucleo: Any = None
_finalizar_nucleo: Any = None
_marcar_nucleo: Any = None
try:  # núcleo novo: contrato compartilhado dos três programas
    import importlib as _importlib

    _nomes_nucleo = _importlib.import_module("ultra_core.biblioteca.nomes")

    _CompletudeNucleo = getattr(_nomes_nucleo, "CompletudeAlbum", None)
    _finalizar_nucleo = getattr(_nomes_nucleo, "finalizar_pasta_album", None)
    _marcar_nucleo = getattr(_nomes_nucleo, "marcar_pasta_incompleta", None)
except Exception:  # núcleo antigo: sem o contrato (ponte local abaixo)
    pass

_MARCADOR_RE = re.compile(r"^\s*\[(IN PROGRESS|INCOMPLETE)\]\s*", re.IGNORECASE)


@dataclass(frozen=True)
class CompletudeAlbum:
    """Parte por parte provada; ``None``/``False`` = não provado."""

    letras: bool | None = None
    tags: bool | None = None
    capa: bool | None = None
    booklet: bool | None = None

    @property
    def completo(self) -> bool:
        return all(
            parte is True for parte in (self.letras, self.tags, self.capa, self.booklet)
        )

    @property
    def faltando(self) -> tuple[str, ...]:
        return tuple(
            nome
            for nome, parte in (
                ("letras", self.letras),
                ("tags", self.tags),
                ("capa", self.capa),
                ("booklet", self.booklet),
            )
            if parte is not True
        )


def _renomear_sem_sobrescrever(pasta: str, nome_destino: str) -> str:
    destino = os.path.join(os.path.dirname(pasta), nome_destino)
    if os.path.abspath(destino) == os.path.abspath(pasta) or not os.path.isdir(pasta):
        return pasta
    if os.path.exists(destino):
        try:
            if os.path.isdir(destino) and not os.listdir(destino):
                os.rmdir(destino)
            else:
                return pasta
        except OSError:
            return pasta
    try:
        os.rename(pasta, destino)
    except OSError:
        return pasta
    return destino


def marcar_pasta_incompleta(pasta: str) -> str:
    """Mantém/restaura ``[INCOMPLETE]`` sem duplicar nem mesclar."""
    if _marcar_nucleo is not None:
        return str(_marcar_nucleo(pasta))
    if not pasta or not os.path.isdir(pasta):
        return pasta
    nome = os.path.basename(pasta)
    achado = _MARCADOR_RE.match(nome)
    if achado and achado.group(1).upper() == "INCOMPLETE":
        return pasta
    limpo = _MARCADOR_RE.sub("", nome, count=1)
    return _renomear_sem_sobrescrever(pasta, f"[INCOMPLETE] {limpo}")


def finalizar_pasta_album(pasta: str, completude: CompletudeAlbum) -> tuple[str, bool]:
    """``(pasta_final, completo)``: marcador só sai com auditoria completa."""
    if _finalizar_nucleo is not None and _CompletudeNucleo is not None:
        return _finalizar_nucleo(
            pasta,
            _CompletudeNucleo(
                letras=completude.letras,
                tags=completude.tags,
                capa=completude.capa,
                booklet=completude.booklet,
            ),
        )
    if not completude.completo:
        return marcar_pasta_incompleta(pasta), False
    nome = os.path.basename(pasta)
    if not _MARCADOR_RE.match(nome):
        return pasta, os.path.isdir(pasta)
    final = _renomear_sem_sobrescrever(pasta, _MARCADOR_RE.sub("", nome, count=1))
    if _MARCADOR_RE.match(os.path.basename(final)):
        return marcar_pasta_incompleta(final), False
    return final, True


def _tags_do_arquivo(caminho: str) -> tuple[dict[str, list[str]], bool]:
    """``(tags maiúsculas, tem_capa_embutida)`` lidos direto do arquivo."""
    ext = os.path.splitext(caminho)[1].lower()
    tags: dict[str, list[str]] = {}
    tem_capa = False
    try:
        if ext == ".flac":
            from mutagen.flac import FLAC

            audio = FLAC(caminho)
            tem_capa = any(pic.data for pic in audio.pictures)
            _tags_flac: Any = audio.tags or {}
            for chave, valores in _tags_flac.items():
                tags[str(chave).upper()] = [str(v) for v in valores]
        elif ext == ".mp3":
            from mutagen.id3 import ID3

            audio_id3 = ID3(caminho)
            tem_capa = any(
                getattr(frame, "data", None)
                for frame in audio_id3.values()
                if str(getattr(frame, "FrameID", "")) == "APIC"
            )
            mapa = {
                "TIT2": "TITLE",
                "TPE1": "ARTIST",
                "TPE2": "ALBUMARTIST",
                "TALB": "ALBUM",
                "TRCK": "TRACKNUMBER",
                "TSOT": "TITLESORT",
                "TSOA": "ALBUMSORT",
            }
            for frame in audio_id3.values():
                fid = str(getattr(frame, "FrameID", ""))
                _texto_frame = getattr(frame, "text", []) or []
                textos = (
                    [_texto_frame]
                    if isinstance(_texto_frame, str)
                    else [str(t) for t in _texto_frame]
                )
                if fid == "COMM":
                    tags.setdefault("COMMENT", []).extend(textos)
                elif fid == "TXXX":
                    desc = str(getattr(frame, "desc", "") or "").upper()
                    if desc:
                        tags[desc] = textos
                elif fid == "USLT":
                    if textos:
                        tags.setdefault("LYRICS", textos)
                elif fid in mapa:
                    tags[mapa[fid]] = textos
    except Exception:
        return {}, False
    return tags, tem_capa


def _primeiro(tags: dict[str, list[str]], chave: str) -> str:
    valores = tags.get(chave) or []
    return valores[0].strip() if valores else ""


def _letra_nos_destinos(
    caminho: str, tags: dict[str, list[str]], settings: Any
) -> bool:
    """Letra sincronizada em cada destino pedido (formato x local)."""
    if settings is None:
        return True
    formato = str(getattr(settings, "lyrics_format", "lrc") or "lrc").lower()
    local = str(getattr(settings, "lyrics_location", "embutida") or "embutida").lower()
    formatos = ("lrc", "ttml") if formato == "ambos" else (formato,)
    locais = ("embutida", "arquivo") if local == "ambos" else (local,)
    base = os.path.splitext(caminho)[0]
    for fmt in formatos:
        for onde in locais:
            if onde == "embutida":
                if fmt == "ttml":
                    texto = _primeiro(tags, "LYRICS_TTML")
                    ok = "begin=" in texto
                else:
                    texto = _primeiro(tags, "LYRICS")
                    ok = bool(re.search(r"\[\d+:\d+(?:[.:]\d+)?\]", texto))
            else:
                sidecar = f"{base}.{fmt}"
                try:
                    with open(sidecar, encoding="utf-8", errors="ignore") as arquivo:
                        texto = arquivo.read()
                except OSError:
                    return False
                ok = (
                    "begin=" in texto
                    if fmt == "ttml"
                    else bool(re.search(r"\[\d+:\d+(?:[.:]\d+)?\]", texto))
                )
            if not ok:
                return False
    return True


def auditar_faixa_existente(
    caminho: str,
    track_id: Any = "",
    *,
    embed_art: bool = True,
    fetch_lyrics: bool = True,
    letra_ausencia_provada: bool = False,
    idioma_alvo: str = "pt-BR",
    settings: Any = None,
) -> tuple[str, ...]:
    """Incompletudes da faixa existente, na ordem letras/tags/capa/ordenação.

    Vazio = completa provada. Letra só conta com sincronizada gravada
    (plain nunca) ou ausência provada na cascata desta rodada
    (``letra_ausencia_provada``); sem buscar, ausência não é prova.
    """
    faltando: list[str] = []
    tags, tem_capa = _tags_do_arquivo(caminho)
    if not tags:
        return ("tags",)
    if fetch_lyrics and not letra_ausencia_provada:
        try:
            from qobuz_dl.letras.retro_tagger import inspect_existing_lyrics

            estado = inspect_existing_lyrics(caminho, idioma_alvo)
            if not estado.get("has_synced") or not _letra_nos_destinos(
                caminho, tags, settings
            ):
                faltando.append("letras")
        except Exception:
            faltando.append("letras")

    def _desligada(nome: str) -> bool:
        return bool(getattr(settings, nome, False))

    essenciais = tuple(
        chave
        for chave, toggle in (
            ("TITLE", "no_track_title_tag"),
            ("ALBUM", "no_album_title_tag"),
            ("TRACKNUMBER", "no_track_number_tag"),
        )
        if not _desligada(toggle)
    )
    artista_ok = (
        _desligada("no_track_artist_tag") and _desligada("no_album_artist_tag")
    ) or bool(_primeiro(tags, "ARTIST") or _primeiro(tags, "ALBUMARTIST"))
    if any(not _primeiro(tags, chave) for chave in essenciais) or not artista_ok:
        faltando.append("tags")
    if track_id and _primeiro(tags, "QOBUZTRACKID") != str(track_id):
        if "tags" not in faltando:
            faltando.append("tags")
    comentario = "\n".join(tags.get("COMMENT") or [])
    if not (
        "open.qobuz.com" in comentario
        or "Faixa Qobuz" in comentario
        or "Qualidade:" in comentario
    ):
        faltando.append("comment")
    if embed_art and not tem_capa:
        faltando.append("capa")
    titulo = _primeiro(tags, "TITLE")
    album = _primeiro(tags, "ALBUM")
    if (
        titulo
        and not getattr(settings, "no_track_title_tag", False)
        and _primeiro(tags, "TITLESORT") != titulo
    ):
        faltando.append("ordenação")
    elif (
        album
        and not getattr(settings, "no_album_title_tag", False)
        and _primeiro(tags, "ALBUMSORT") != album
    ):
        faltando.append("ordenação")
    return tuple(faltando)


def motivo_incompletudes(faltando: Any) -> str:
    """Motivo curto e legível: ``por completar: letras, capa``."""
    partes = [str(p) for p in faltando or () if str(p).strip()]
    if not partes:
        return ""
    return "por completar: " + ", ".join(partes)


def agregar_motivos(motivos: Any) -> list[str]:
    """Diagnóstico com motivo repetido agregado uma vez só, com contagem."""
    limpos = [str(m).strip() for m in motivos or () if str(m or "").strip()]
    contagem = Counter(limpos)
    saida: list[str] = []
    for motivo in dict.fromkeys(limpos):
        n = contagem[motivo]
        if n > 1:
            saida.append(f"{motivo} ({n} faixas)")
        else:
            saida.append(motivo)
    return saida
