"""Testes das fachadas por domínio da API Qobuz."""

from unittest.mock import AsyncMock

import pytest

from qobuz_dl.qopy import Client

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
async def test_catalog_namespace_delega_e_preserva_metodos_legados(monkeypatch):
    client = Client()
    search = AsyncMock(return_value={"albums": {"items": [{"id": "a1"}]}})
    album = AsyncMock(return_value={"id": "a1"})
    monkeypatch.setattr(client, "search_albums", search)
    monkeypatch.setattr(client, "get_album_meta", album)

    results = await client.catalog.search_albums("Björk", limit=7)
    metadata = await client.catalog.get_album("a1")

    assert results["albums"]["items"][0]["id"] == "a1"
    assert metadata["id"] == "a1"
    search.assert_awaited_once_with("Björk", 7)
    album.assert_awaited_once_with("a1")
    assert callable(client.search_albums)


@pytest.mark.asyncio
async def test_favorites_namespace_preserva_paginacao_e_argumentos(monkeypatch):
    client = Client()
    get_page = AsyncMock(return_value={"albums": {"items": []}})
    get_all = AsyncMock(return_value=([], 0))
    monkeypatch.setattr(client, "get_favorites", get_page)
    monkeypatch.setattr(client, "get_all_favorites", get_all)

    await client.favorites.list("albums", limit=25, offset=50, strict=True)
    result = await client.favorites.list_all("tracks", page_size=90)

    assert result == ([], 0)
    get_page.assert_awaited_once_with(
        fav_type="albums", limit=25, offset=50, strict=True
    )
    get_all.assert_awaited_once_with(
        fav_type="tracks", page_size=90, max_pages=400
    )


@pytest.mark.asyncio
async def test_playlists_namespace_delega_listagem_criacao_e_insercao(monkeypatch):
    client = Client()
    list_page = AsyncMock(return_value={"playlists": {"items": []}})
    create = AsyncMock(return_value="pl-1")
    add_tracks = AsyncMock(return_value=True)
    monkeypatch.setattr(client, "get_user_playlists", list_page)
    monkeypatch.setattr(client, "create_qobuz_playlist", create)
    monkeypatch.setattr(client, "add_tracks_to_qobuz_playlist", add_tracks)

    await client.playlists.list(limit=15, playlist_type="subscriber", offset=30)
    playlist_id = await client.playlists.create("Favoritas", is_public=True)
    added = await client.playlists.add_tracks(playlist_id, ["1", "2"])

    assert added is True
    list_page.assert_awaited_once_with(
        limit=15, playlist_type="subscriber", offset=30
    )
    create.assert_awaited_once_with("Favoritas", "", True)
    add_tracks.assert_awaited_once_with("pl-1", ["1", "2"])


@pytest.mark.asyncio
async def test_streaming_namespace_delega_url_sem_alterar_download(monkeypatch):
    client = Client()
    get_url = AsyncMock(return_value={"url": "https://example.invalid/audio"})
    monkeypatch.setattr(client, "get_track_url", get_url)

    result = await client.streaming.get_track_url(
        "track-1", 27, force_segments=True
    )

    assert result["url"].endswith("/audio")
    get_url.assert_awaited_once_with("track-1", 27, True)
