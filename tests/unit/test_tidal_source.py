from __future__ import annotations

import asyncio
from urllib.parse import parse_qs, urlsplit

import pytest

from qobuz_dl import auth, tidal_source

pytestmark = pytest.mark.unit


def run(coro):
    return asyncio.run(coro)


class MemoryStore:
    def __init__(self, credentials=None):
        self.credentials = credentials
        self.saved = []

    def load(self):
        return self.credentials

    def save(self, value):
        self.credentials = value
        self.saved.append(value)
        return "memory"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://tidal.com/browse/playlist/abc-123", "abc-123"),
        ("https://www.tidal.com/browse/playlist/abc", "abc"),
        ("https://listen.tidal.com/playlist/abc", "abc"),
    ],
)
def test_playlist_url(url, expected):
    assert tidal_source.playlist_id_from_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "http://tidal.com/browse/playlist/abc",
        "https://tidal.com.attacker.invalid/browse/playlist/abc",
        "https://tidal.com/browse/album/abc",
        "https://tidal.com/browse/playlist/a%2Fb",
    ],
)
def test_playlist_url_rejeita_host_esquema_ou_rota_invalida(url):
    with pytest.raises(ValueError):
        tidal_source.playlist_id_from_url(url)


def test_callback_exige_state_e_localhost():
    callback = "http://localhost:43817/callback?code=temporary&state=expected"
    assert tidal_source.code_from_callback(callback, "expected") == "temporary"
    with pytest.raises(ValueError, match="state"):
        tidal_source.code_from_callback(callback, "different")
    with pytest.raises(ValueError, match="localhost"):
        tidal_source.code_from_callback(
            "https://attacker.invalid/callback?code=x&state=expected", "expected"
        )


def test_login_pkce_pede_somente_escopos_de_leitura(monkeypatch):
    shown = []
    store = MemoryStore()

    async def exchange(data):
        assert data["grant_type"] == "authorization_code"
        assert data["client_id"] == "public-client-id"
        assert data["code"] == "one-time-code"
        assert data["code_verifier"]
        return {
            "access_token": "access-token",
            "refresh_token": "refresh-token",
            "expires_in": 3600,
        }

    monkeypatch.setattr(tidal_source, "_post_token", exchange)

    def ask(_prompt):
        query = parse_qs(urlsplit(shown[-1]).query)
        return (
            "http://localhost:43817/callback?code=one-time-code&state="
            + query["state"][0]
        )

    country = run(
        tidal_source.login(
            client_id="public-client-id",
            no_browser=True,
            ask=ask,
            open_browser=lambda _url: pytest.fail("no-browser não deve abrir navegador"),
            show=shown.append,
            store=store,
        )
    )

    authorize_query = parse_qs(urlsplit(shown[-1]).query)
    assert authorize_query["scope"] == ["playlists.read user.read"]
    assert authorize_query["code_challenge_method"] == ["S256"]
    assert authorize_query["code_challenge"]
    assert country == "US"
    assert len(store.saved) == 1
    assert store.saved[0].auth_method == tidal_source._CREDENTIAL_METHOD
    assert store.saved[0].extra["refresh_token"] == "refresh-token"


def test_login_sem_client_id_explica_configuracao():
    with pytest.raises(ValueError, match="Client ID"):
        run(tidal_source.login(no_browser=True, store=MemoryStore(), ask=lambda _: ""))


def test_fetch_pagina_playlist_e_tracks_em_ordem_com_isrc():
    stored = auth.Credentials(
        user_auth_token="token",
        auth_method=tidal_source._CREDENTIAL_METHOD,
        extra={
            "client_id": "client",
            "expires_at": 4_000_000_000,
            "country_code": "BR",
        },
    )
    store = MemoryStore(stored)
    calls = []

    async def get_json(url, token, params=None):
        calls.append((url, token, params))
        if url.endswith("/playlists/p1"):
            return {"data": {"id": "p1", "attributes": {"name": "Minha TIDAL"}}}
        if not params.get("page[cursor]"):
            return {
                "data": [{"type": "tracks", "id": "t1"}],
                "included": [
                    {
                        "type": "tracks",
                        "id": "t1",
                        "attributes": {"title": "Faixa 1", "isrc": "brabc1234567"},
                        "relationships": {
                            "artists": {"data": [{"type": "artists", "id": "a1"}]}
                        },
                    },
                    {
                        "type": "artists",
                        "id": "a1",
                        "attributes": {"name": "Artista 1"},
                    },
                ],
                "links": {
                    "next": "https://openapi.tidal.com/v2/playlists/p1/"
                    "relationships/items?page%5Bcursor%5D=next-page"
                },
            }
        return {
            "data": [
                {
                    "type": "tracks",
                    "id": "t2",
                    "attributes": {
                        "title": "Faixa 2",
                        "artistName": "Artista 2",
                        "isrc": "usabc1234567",
                    },
                }
            ],
            "links": {"next": None},
        }

    result = run(
        tidal_source.fetch_playlist(
            "https://tidal.com/browse/playlist/p1",
            store=store,
            get_json=get_json,
        )
    )

    assert result == {
        "platform": "tidal",
        "name": "Minha TIDAL",
        "tracks": [
            {"artist": "Artista 1", "title": "Faixa 1", "isrc": "BRABC1234567"},
            {"artist": "Artista 2", "title": "Faixa 2", "isrc": "USABC1234567"},
        ],
    }
    assert calls[0][2] == {"countryCode": "BR"}
    assert calls[1][2]["page[limit]"] == tidal_source._PAGE_SIZE
    assert calls[2][2]["page[cursor]"] == "next-page"


def test_fetch_sem_login_nao_acessa_api():
    store = MemoryStore()

    async def unused(*_args, **_kwargs):
        pytest.fail("não deve fazer requisição sem credenciais")

    with pytest.raises(ValueError, match="tidal-login"):
        run(
            tidal_source.fetch_playlist(
                "https://tidal.com/browse/playlist/p1",
                store=store,
                get_json=unused,
            )
        )


def test_fetch_recusa_playlist_privada():
    stored = auth.Credentials(
        user_auth_token="token",
        auth_method=tidal_source._CREDENTIAL_METHOD,
        extra={"expires_at": 4_000_000_000},
    )

    async def get_json(url, _token, _params=None):
        return {"data": {"id": "p1", "attributes": {"name": "Privada", "public": False}}}

    with pytest.raises(ValueError, match="somente playlists públicas"):
        run(
            tidal_source.fetch_playlist(
                "https://tidal.com/browse/playlist/p1",
                store=MemoryStore(stored),
                get_json=get_json,
            )
        )
