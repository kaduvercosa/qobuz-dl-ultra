"""Fachadas organizadas para as operações da API Qobuz.

Os namespaces delegam ao ``Client`` existente; não alteram autenticação,
transporte, cache, limitação de taxa ou tratamento de erros.
"""

from typing import Any, List


class CatalogNamespace:
    """Busca e leitura de metadados do catálogo Qobuz."""

    def __init__(self, client: Any) -> None:
        self._client = client

    async def search_albums(self, query: Any, limit: int = 20) -> Any:
        return await self._client.search_albums(query, limit)

    async def search_tracks(self, query: Any, limit: int = 20) -> Any:
        return await self._client.search_tracks(query, limit)

    async def search_artists(self, query: Any, limit: int = 20) -> Any:
        return await self._client.search_artists(query, limit)

    async def get_album(self, album_id: Any) -> Any:
        return await self._client.get_album_meta(album_id)

    async def get_track(self, track_id: Any) -> Any:
        return await self._client.get_track_meta(track_id)

    def get_artist(self, artist_id: Any) -> Any:
        return self._client.get_artist_meta(artist_id)

    async def get_artist_tracks(self, artist_id: Any, limit: int = 20) -> Any:
        return await self._client.get_artist_tracks(artist_id, limit)

    def get_label(self, label_id: Any) -> Any:
        return self._client.get_label_meta(label_id)

    async def search_by_isrc(self, isrc: str) -> Any:
        return await self._client.search_by_isrc(isrc)

    async def search_by_upc(self, upc: str) -> Any:
        return await self._client.search_by_upc(upc)


class FavoritesNamespace:
    """Leitura paginada e alterações explícitas de favoritos Qobuz."""

    def __init__(self, client: Any) -> None:
        self._client = client

    async def list(
        self,
        fav_type: str = "albums",
        limit: int = 100,
        offset: int = 0,
        *,
        strict: bool = False,
    ) -> Any:
        return await self._client.get_favorites(
            fav_type=fav_type, limit=limit, offset=offset, strict=strict
        )

    async def list_all(
        self, fav_type: str = "albums", *, page_size: int = 500, max_pages: int = 400
    ) -> Any:
        return await self._client.get_all_favorites(
            fav_type=fav_type, page_size=page_size, max_pages=max_pages
        )

    async def add_album(self, album_id: Any) -> Any:
        return await self._client.add_favorite_album(album_id)

    async def add_track(self, track_id: Any) -> Any:
        return await self._client.add_favorite_track(track_id)

    async def add(self, item_id: Any, item_type: str) -> Any:
        return await self._client.add_favorite(item_id, item_type)


class PlaylistsNamespace:
    """Busca, leitura e ações de playlist Qobuz."""

    def __init__(self, client: Any) -> None:
        self._client = client

    async def search(self, query: Any, limit: int = 20) -> Any:
        return await self._client.search_playlists(query, limit)

    async def list(
        self, limit: int = 100, playlist_type: str = "owner", offset: int = 0
    ) -> Any:
        return await self._client.get_user_playlists(
            limit=limit, playlist_type=playlist_type, offset=offset
        )

    async def list_all(
        self, playlist_type: str = "owner", *, page_size: int = 50, max_pages: int = 100
    ) -> Any:
        return await self._client.get_all_user_playlists(
            playlist_type=playlist_type, page_size=page_size, max_pages=max_pages
        )

    def get(self, playlist_id: Any) -> Any:
        return self._client.get_plist_meta(playlist_id)

    async def create(
        self, name: str, description: str = "", is_public: bool = False
    ) -> Any:
        return await self._client.create_qobuz_playlist(name, description, is_public)

    async def add_tracks(self, playlist_id: str, track_ids: List[Any]) -> bool:
        return await self._client.add_tracks_to_qobuz_playlist(playlist_id, track_ids)


class StreamingNamespace:
    """Acesso à URL de áudio e letras pelo cliente Qobuz atual."""

    def __init__(self, client: Any) -> None:
        self._client = client

    async def get_track_url(
        self, track_id: Any, format_id: Any, force_segments: bool = False
    ) -> Any:
        return await self._client.get_track_url(track_id, format_id, force_segments)

    async def get_lyrics_url(self, track_id: Any) -> Any:
        return await self._client.get_track_lyrics_url(track_id)
