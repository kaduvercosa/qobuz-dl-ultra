"""Exporta metadados de uma playlist Qobuz para o formato Ultra Playlist."""

from __future__ import annotations

import json
import os
import tempfile
from typing import Any

from qobuz_dl.downloads.fileio import replace_atomic

FORMAT = "ultra-playlist"
VERSION = 1


def _text(value: Any) -> str:
    return str(value or "").strip()


def _track_manifest(item: Any) -> dict[str, str]:
    if not isinstance(item, dict):
        return {}
    performer = item.get("performer") or item.get("artist")
    if isinstance(performer, dict):
        artist = _text(performer.get("name"))
    else:
        artist = _text(performer)
    title = _text(item.get("title") or item.get("name"))
    if not title:
        return {}
    track = {"title": title, "artist": artist}
    isrc = _text(item.get("isrc") or item.get("ISRC")).upper()
    if isrc:
        track["isrc"] = isrc
    album = item.get("album")
    album_name = _text(album.get("title")) if isinstance(album, dict) else _text(album)
    if album_name:
        track["album"] = album_name
    return track


def _write_json(path: str, payload: dict[str, Any], *, force: bool) -> None:
    path = os.path.abspath(os.path.expanduser(path))
    parent = os.path.dirname(path)
    os.makedirs(parent, exist_ok=True)
    encoded = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

    if not force:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as output:
                output.write(encoded)
                output.flush()
                os.fsync(output.fileno())
        except BaseException:  # remove arquivo incompleto se a gravação falhar
            try:
                os.unlink(path)
            except OSError:  # o arquivo pode já ter sido removido
                pass
            raise
        return

    descriptor, temporary = tempfile.mkstemp(prefix=".ultra-playlist-", dir=parent)
    try:
        if os.name == "posix":
            os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb") as output:
            output.write(encoded)
            output.flush()
            os.fsync(output.fileno())
        replace_atomic(temporary, path)
    except BaseException:  # remove o temporário antes de propagar a falha
        try:
            os.unlink(temporary)
        except OSError:  # o temporário pode já ter sido removido
            pass
        raise


async def export_qobuz_playlist(
    client: Any,
    source: str,
    output_path: str,
    *,
    force: bool = False,
) -> dict[str, Any]:
    """Busca uma playlist Qobuz e salva só seus metadados, sem baixar áudio."""
    from qobuz_dl.utils import get_url_info

    try:
        media_type, playlist_id = get_url_info(source)
    except (AttributeError, IndexError, TypeError):
        raise ValueError("URL Qobuz inválida; informe um link de playlist.") from None
    if media_type != "playlist":
        raise ValueError("A URL informada não é uma playlist Qobuz.")
    if not output_path or not str(output_path).strip():
        raise ValueError("Informe o caminho do manifesto de saída.")

    name = "Playlist do Qobuz"
    tracks: list[dict[str, str]] = []
    async for page in client.get_plist_meta(playlist_id):
        if not isinstance(page, dict):
            continue
        name = _text(page.get("name") or page.get("title")) or name
        block = page.get("tracks")
        items = block.get("items") if isinstance(block, dict) else []
        tracks.extend(entry for item in items or [] if (entry := _track_manifest(item)))

    if not tracks:
        raise ValueError("A playlist Qobuz está vazia ou não expôs metadados.")

    payload = {
        "format": FORMAT,
        "version": VERSION,
        "service": "qobuz",
        "name": name,
        "tracks": tracks,
    }
    try:
        from qobuz_dl.downloads.executors import rodar

        await rodar("escrita", _write_json, output_path, payload, force=force)
    except FileExistsError:
        raise ValueError(
            f"O arquivo já existe: {output_path}. Use --force para substituí-lo."
        ) from None
    return payload
