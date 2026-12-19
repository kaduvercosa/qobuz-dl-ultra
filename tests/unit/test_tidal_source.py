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
            open_browser=lambda _url: pytest.fail(
                "no-browser não deve abrir navegador"
            ),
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
        return {
            "data": {"id": "p1", "attributes": {"name": "Privada", "public": False}}
        }

    with pytest.raises(ValueError, match="somente playlists públicas"):
        run(
            tidal_source.fetch_playlist(
                "https://tidal.com/browse/playlist/p1",
                store=MemoryStore(stored),
                get_json=get_json,
            )
        )


class _HttpResponse:
    def __init__(self, status_code=200, body=None):
        self.status_code = status_code
        self.body = body

    def json(self):
        if isinstance(self.body, BaseException):
            raise self.body
        return self.body


class _HttpClient:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    async def post(self, *_args, **_kwargs):
        if self.error:
            raise self.error
        return self.response

    async def get(self, *_args, **_kwargs):
        if self.error:
            raise self.error
        return self.response


def _mock_http_client(monkeypatch, response=None, error=None):
    client = _HttpClient(response, error)
    monkeypatch.setattr("qobuz_dl.http_download.make_client", lambda **_kwargs: client)
    return client


def test_credentials_store_separado_usa_config_e_servico_proprio(tmp_path, monkeypatch):
    config_file = tmp_path / "config.ini"
    config_file.write_text("[qobuz]\n", encoding="utf-8")
    captured = {}

    def credential_store(path, **kwargs):
        captured.update(path=path, **kwargs)
        return "store"

    monkeypatch.setattr(auth, "CredentialStore", credential_store)
    monkeypatch.setattr(auth, "resolver_disable_keyring", lambda *_args: True)
    monkeypatch.setattr(
        auth.perfil, "servico_keyring", lambda _name: "tidal-source-service"
    )
    monkeypatch.setattr(
        "qobuz_dl.utils.get_config_paths",
        lambda: {"config_file": str(config_file)},
    )

    assert tidal_source.credentials_store() == "store"
    assert captured == {
        "path": str(tmp_path / "tidal-source-credentials.json"),
        "use_keyring": False,
        "servico": "tidal-source-service",
    }


def test_credentials_store_recupera_config_ini_invalido(tmp_path, monkeypatch):
    config_file = tmp_path / "config.ini"
    config_file.write_text("[qobuz\ninvalid", encoding="utf-8")
    sections = []
    monkeypatch.setattr(
        auth,
        "resolver_disable_keyring",
        lambda _config, section: sections.append(section) or False,
    )
    monkeypatch.setattr(auth.perfil, "servico_keyring", lambda _name: "service")
    monkeypatch.setattr(
        auth,
        "CredentialStore",
        lambda path, **kwargs: (path, kwargs),
    )

    path, kwargs = tidal_source.credentials_store(str(config_file))

    assert sections == ["DEFAULT"]
    assert path == str(tmp_path / "tidal-source-credentials.json")
    assert kwargs["use_keyring"] is True


def test_read_credentials_ignora_tipo_e_perfil_invalido():
    assert tidal_source._read_credentials(MemoryStore(object())) is None
    wrong_profile = auth.Credentials(
        user_auth_token="token",
        auth_method="qobuz",
        extra={},
    )
    assert tidal_source._read_credentials(MemoryStore(wrong_profile)) is None


@pytest.mark.parametrize(
    "callback,match",
    [
        ("http://localhost/callback?error=access_denied&state=s", "recusou"),
        ("http://localhost/callback?state=s", "não contém"),
    ],
)
def test_callback_rejeita_cancelamento_ou_codigo_ausente(callback, match):
    with pytest.raises(ValueError, match=match):
        tidal_source.code_from_callback(callback, "s")


def test_login_rejeita_redirect_uri_fora_de_localhost():
    with pytest.raises(ValueError, match="localhost HTTP"):
        run(
            tidal_source.login(
                client_id="public-client",
                redirect_uri="https://attacker.invalid/callback",
                no_browser=True,
                store=MemoryStore(),
            )
        )


def test_login_continua_se_abertura_do_navegador_falhar(monkeypatch):
    shown = []

    async def exchange(_data):
        return {"access_token": "token", "expires_in": 120}

    monkeypatch.setattr(tidal_source, "_post_token", exchange)

    def ask(_prompt):
        state = parse_qs(urlsplit(shown[-1]).query)["state"][0]
        return f"http://localhost/callback?code=once&state={state}"

    country = run(
        tidal_source.login(
            client_id="public-client",
            ask=ask,
            open_browser=lambda _url: (_ for _ in ()).throw(RuntimeError("blocked")),
            show=shown.append,
            store=MemoryStore(),
        )
    )
    assert country == "US"


@pytest.mark.asyncio
async def test_post_token_trata_rede_http_status_json_e_token(monkeypatch):
    import httpx

    _mock_http_client(
        monkeypatch,
        response=_HttpResponse(200, {"access_token": "accepted"}),
    )
    assert await tidal_source._post_token({"grant_type": "authorization_code"}) == {
        "access_token": "accepted"
    }

    _mock_http_client(monkeypatch, error=httpx.HTTPError("offline"))
    with pytest.raises(ValueError, match="Não consegui concluir"):
        await tidal_source._post_token({"grant_type": "refresh_token"})

    _mock_http_client(monkeypatch, response=_HttpResponse(401, {}))
    with pytest.raises(ValueError, match="HTTP 401"):
        await tidal_source._post_token({"grant_type": "refresh_token"})

    _mock_http_client(monkeypatch, response=_HttpResponse(200, ValueError("not json")))
    with pytest.raises(ValueError, match="resposta OAuth inválida"):
        await tidal_source._post_token({"grant_type": "refresh_token"})

    for body in ([], {"refresh_token": "no access token"}):
        _mock_http_client(monkeypatch, response=_HttpResponse(200, body))
        with pytest.raises(ValueError, match="token de acesso válido"):
            await tidal_source._post_token({"grant_type": "refresh_token"})


@pytest.mark.asyncio
async def test_get_json_mapeia_erros_http_e_resposta_invalida(monkeypatch):
    import httpx

    _mock_http_client(monkeypatch, response=_HttpResponse(200, {"data": 1}))
    assert await tidal_source._get_json("https://example.invalid", "token") == {
        "data": 1
    }

    _mock_http_client(monkeypatch, error=httpx.HTTPError("offline"))
    with pytest.raises(ValueError, match="Não consegui acessar a API"):
        await tidal_source._get_json("https://example.invalid", "token")

    cases = [
        (401, {}, "recusou a sessão"),
        (404, {}, "não encontrada"),
        (500, {}, "HTTP 500"),
        (200, ValueError("bad json"), "não é JSON"),
        (200, [], "estrutura inesperada"),
    ]
    for status, body, message in cases:
        _mock_http_client(monkeypatch, response=_HttpResponse(status, body))
        with pytest.raises(ValueError, match=message):
            await tidal_source._get_json("https://example.invalid", "token")


@pytest.mark.asyncio
async def test_refresh_preserva_refresh_token_e_rejeita_sessao_sem_refresh(monkeypatch):
    async def exchange(data):
        assert data["grant_type"] == "refresh_token"
        return {"access_token": "new", "expires_in": 60}

    monkeypatch.setattr(tidal_source, "_post_token", exchange)
    refreshed = await tidal_source._refresh(
        {
            "access_token": "old",
            "refresh_token": "refresh",
            "client_id": "client",
            "country_code": "BR",
        }
    )
    assert refreshed["access_token"] == "new"
    assert refreshed["refresh_token"] == "refresh"
    assert refreshed["country_code"] == "BR"
    with pytest.raises(ValueError, match="tidal-login"):
        await tidal_source._refresh({})


def test_artist_names_cobre_campos_diretos_e_relacionamentos():
    assert (
        tidal_source._artist_names({"attributes": {"artistName": "  A  "}}, {}) == "A"
    )
    assert (
        tidal_source._artist_names({"attributes": {"artist": {"name": "B"}}}, {}) == "B"
    )
    assert (
        tidal_source._artist_names(
            {"attributes": {"artists": [{"name": "C"}, "D", {"name": ""}]}}, {}
        )
        == "C, D"
    )
    included = {("artists", "a"): {"attributes": {"name": "E"}}}
    assert (
        tidal_source._artist_names(
            {
                "relationships": {
                    "artists": {"data": [None, {"type": "artists", "id": "a"}]}
                }
            },
            included,
        )
        == "E"
    )
    assert tidal_source._artist_names({}, {}) == ""


def test_tracks_from_page_rejeita_estrutura_e_ignora_itens_sem_titulo():
    with pytest.raises(ValueError, match="recurso de playlist"):
        tidal_source._resource({"data": None})
    with pytest.raises(ValueError, match="lista de faixas"):
        tidal_source._tracks_from_page({"data": None})
    assert (
        tidal_source._tracks_from_page(
            {"data": [None, {"type": "tracks", "id": "missing"}], "included": []}
        )
        == []
    )
    assert tidal_source._tracks_from_page(
        {
            "data": [{"type": "playlistItems", "id": "item"}],
            "included": [
                {
                    "type": "playlistItems",
                    "id": "item",
                    "relationships": {
                        "item": {"data": {"type": "tracks", "id": "track"}}
                    },
                },
                {
                    "type": "tracks",
                    "id": "track",
                    "attributes": {"title": "Faixa"},
                },
            ],
        }
    ) == [{"artist": "", "title": "Faixa"}]


@pytest.mark.parametrize(
    "next_url,match",
    [
        ("https://attacker.invalid/v2/playlists/p/relationships/items", "host"),
        ("https://openapi.tidal.com/v2/albums/p", "rota"),
    ],
)
def test_next_cursor_rejeita_host_ou_rota_inesperada(next_url, match):
    with pytest.raises(ValueError, match=match):
        tidal_source._next_cursor({"links": {"next": next_url}}, "p")


@pytest.mark.asyncio
async def test_fetch_playlist_renova_sessao_e_salva_credenciais(monkeypatch):
    store = MemoryStore(
        auth.Credentials(
            user_auth_token="old",
            auth_method=tidal_source._CREDENTIAL_METHOD,
            extra={"refresh_token": "refresh", "expires_at": 1, "country_code": "BR"},
        )
    )
    refreshed = []

    async def refresh(_data):
        return {
            "access_token": "new",
            "refresh_token": "new-refresh",
            "expires_at": 4_000_000_000,
            "country_code": "BR",
        }

    async def get_json(url, token, params=None):
        refreshed.append((url, token, params))
        if url.endswith("/playlists/p"):
            return {"data": {"attributes": {"name": "Mix", "public": True}}}
        return {
            "data": [
                {
                    "type": "tracks",
                    "id": "t",
                    "attributes": {"title": "Faixa", "artistName": "Artista"},
                }
            ]
        }

    monkeypatch.setattr(tidal_source, "_refresh", refresh)
    result = await tidal_source.fetch_playlist(
        "https://tidal.com/browse/playlist/p", store=store, get_json=get_json
    )
    assert result["tracks"] == [{"artist": "Artista", "title": "Faixa"}]
    assert refreshed[0][1] == "new"
    assert len(store.saved) == 1


@pytest.mark.asyncio
async def test_fetch_playlist_rejeita_lista_vazia_e_cursor_repetido():
    stored = auth.Credentials(
        user_auth_token="token",
        auth_method=tidal_source._CREDENTIAL_METHOD,
        extra={"expires_at": 4_000_000_000},
    )

    async def empty(url, _token, _params=None):
        if url.endswith("/playlists/p"):
            return {"data": {"attributes": {"public": True}}}
        return {"data": []}

    with pytest.raises(ValueError, match="vazia"):
        await tidal_source.fetch_playlist(
            "https://tidal.com/browse/playlist/p",
            store=MemoryStore(stored),
            get_json=empty,
        )

    calls = {"items": 0}

    async def repeated(url, _token, _params=None):
        if url.endswith("/playlists/p"):
            return {"data": {"attributes": {"public": True}}}
        calls["items"] += 1
        return {
            "data": [
                {
                    "type": "tracks",
                    "id": str(calls["items"]),
                    "attributes": {"title": "T"},
                }
            ],
            "links": {
                "next": "https://openapi.tidal.com/v2/playlists/p/relationships/items?page%5Bcursor%5D=same"
            },
        }

    with pytest.raises(ValueError, match="repetiu o cursor"):
        await tidal_source.fetch_playlist(
            "https://tidal.com/browse/playlist/p",
            store=MemoryStore(stored),
            get_json=repeated,
        )


def test_logout_remove_credenciais():
    class DeletingStore:
        def delete(self):
            return True

    class EmptyStore:
        def delete(self):
            return False

    assert tidal_source.logout(store=DeletingStore()) is True
    assert tidal_source.logout(store=EmptyStore()) is False


@pytest.mark.asyncio
async def test_login_and_store_delega_store_e_parametros(monkeypatch):
    seen = {}

    def store_for_config(path):
        seen["config_file"] = path
        return "store"

    async def login(**kwargs):
        seen.update(kwargs)
        return "BR"

    monkeypatch.setattr(tidal_source, "credentials_store", store_for_config)
    monkeypatch.setattr(tidal_source, "login", login)
    result = await tidal_source.login_and_store(
        config_file="config.ini", client_id="id", no_browser=True
    )
    assert result == "BR"
    assert seen["store"] == "store"
    assert seen["client_id"] == "id"
    assert seen["no_browser"] is True
