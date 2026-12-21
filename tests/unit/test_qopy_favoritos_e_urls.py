"""Testes unitários adicionais para a API qopy.py."""

from unittest.mock import AsyncMock, patch

import pytest

from qobuz_dl.qopy import Client


@pytest.mark.asyncio
async def test_get_all_favorites_pagina_em_modo_estrito(monkeypatch):
    """The shared gateway returns every page and never swallows failures."""
    client = Client()
    client.user_id = "42"
    calls = []

    async def get_favorites(fav_type, limit, offset, *, strict):
        """Return deterministic pages while recording strict-mode usage."""
        calls.append((fav_type, limit, offset, strict))
        albums = [{"id": str(i)} for i in range(5)]
        return {"albums": {"items": albums[offset : offset + limit], "total": 5}}

    monkeypatch.setattr(client, "get_favorites", get_favorites)

    items, total = await client.get_all_favorites("albums", page_size=2)

    assert [item["id"] for item in items] == ["0", "1", "2", "3", "4"]
    assert total == 5
    assert calls == [
        ("albums", 2, 0, True),
        ("albums", 2, 2, True),
        ("albums", 2, 4, True),
    ]


@pytest.mark.asyncio
async def test_get_all_favorites_remove_ids_duplicados_em_paginas_sobrepostas(
    monkeypatch,
):
    client = Client()
    client.user_id = "42"

    async def get_favorites(fav_type, limit, offset, *, strict):
        pages = {
            0: [{"id": "0"}, {"id": "1"}],
            2: [{"id": "1"}, {"id": "2"}],
            4: [{"id": "3"}],
        }
        return {"albums": {"items": pages.get(offset, []), "total": None}}

    monkeypatch.setattr(client, "get_favorites", get_favorites)

    items, total = await client.get_all_favorites("albums", page_size=2)

    assert [item["id"] for item in items] == ["0", "1", "2", "3"]
    assert total is None


@pytest.mark.asyncio
async def test_get_all_favorites_rejeita_paginacao_incompleta(monkeypatch):
    client = Client()
    client.user_id = "42"

    async def get_favorites(fav_type, limit, offset, *, strict):
        return {"albums": {"items": [{"id": "0"}], "total": 3}}

    monkeypatch.setattr(client, "get_favorites", get_favorites)

    with pytest.raises(RuntimeError, match="incompleta"):
        await client.get_all_favorites("albums", page_size=1, max_pages=4)


@pytest.mark.asyncio
async def test_get_user_playlists_fallback_busca_ids_individuais(monkeypatch):
    """Use the ID fallback without exposing HTTP internals to callers."""
    client = Client()
    client.user_id = "42"

    async def api_call(endpoint, **kwargs):
        """Simulate the owner playlist discovery endpoints."""
        if endpoint == "playlist/getUserPlaylists":
            assert kwargs["type"] == "owner"
            return {}
        if endpoint == "playlist/getUserPlaylistIds":
            return {"playlist_ids": ["7", "8"]}
        return {"id": kwargs["id"], "name": f"P{kwargs['id']}", "owner": {"id": 42}}

    monkeypatch.setattr(client, "api_call", api_call)

    result = await client.get_user_playlists(limit=10, playlist_type="owner")

    assert [item["id"] for item in result["playlists"]["items"]] == ["7", "8"]


@pytest.mark.asyncio
async def test_qopy_get_track_url_retries_and_parses():
    client = Client()
    client.user_id = "42"
    client.id = "user123"
    client.base = "https://api.qobuz.com/api.json/0.2/"
    client.uat = "valid_token"
    client.app_secret = "secret"
    client.sec = "sec"

    fake_response = {
        "url": "https://stream.qobuz.com/track.flac",
        "bit_depth": 24,
        "sampling_rate": 96.0,
    }

    async def mock_api_call(endpoint, **kwargs):
        if endpoint == "track/getFileUrl":
            return fake_response
        return {}

    with patch.object(client, "check_subscription", return_value={"is_active": True}):
        with patch.object(client, "api_call", new=AsyncMock(side_effect=mock_api_call)):
            res = await client.get_track_url("102030", fmt_id=7)
            assert res["url"] == "https://stream.qobuz.com/track.flac"
            assert res["bit_depth"] == 24


def _cliente_track_url(monkeypatch, respostas):
    """Client com assinatura ativa e ``api_call`` servindo ``respostas``.

    ``respostas`` mapeia endpoint -> payload (ou exceção a levantar).
    A sessão segmentada já nasce pronta (``session_id`` presente), então
    o caminho ``file/url`` não pede ``session/start``.
    """
    client = Client()
    client.session_id = "sessao-pronta"
    client.session = object()  # type: ignore[assignment]
    chamadas = []

    async def api_call(endpoint, **kwargs):
        chamadas.append(endpoint)
        resposta = respostas[endpoint]
        if isinstance(resposta, Exception):
            raise resposta
        # Cópia: a normalização muta o dict e um caso não pode vazar
        # para o próximo reaproveitando o mesmo payload.
        return dict(resposta) if isinstance(resposta, dict) else resposta

    monkeypatch.setattr(client, "api_call", api_call)
    monkeypatch.setattr(
        client, "check_subscription", lambda: {"is_active": True, "status": "ok"}
    )
    return client, chamadas


@pytest.mark.asyncio
async def test_get_track_url_file_url_normaliza_bits_depth_e_taxa_hz(monkeypatch):
    """``file/url`` manda ``bits_depth``/96000; o contrato é ``bit_depth``/96.0."""
    client, chamadas = _cliente_track_url(
        monkeypatch,
        {
            "file/url": {
                "url": "https://stream.qobuz.com/track.flac",
                "bits_depth": 24,
                "sampling_rate": 96000,
            }
        },
    )

    res = await client.get_track_url("102030", fmt_id=27, force_segments=True)

    assert chamadas == ["file/url"]
    assert res["bit_depth"] == 24
    assert res["sampling_rate"] == 96.0
    assert isinstance(res["sampling_rate"], float)


@pytest.mark.asyncio
@pytest.mark.parametrize("fmt_id", [5, 7, 27])
async def test_get_track_url_getfileurl_tambem_normaliza(monkeypatch, fmt_id):
    """O caminho ``track/getFileUrl`` entrega o mesmo contrato do segmentado.

    Sem normalizar aqui, quem indexa ``res["bit_depth"]`` (o
    ``_get_format`` do downloader) caía em formato desconhecido quando
    a resposta só trazia ``bits_depth`` e a taxa em Hz.
    """
    client, chamadas = _cliente_track_url(
        monkeypatch,
        {
            "track/getFileUrl": {
                "url": "https://stream.qobuz.com/track.flac",
                "bits_depth": 24,
                "sampling_rate": 96000,
            }
        },
    )

    res = await client.get_track_url("102030", fmt_id=fmt_id)

    assert chamadas == ["track/getFileUrl"]
    assert res["bit_depth"] == 24
    assert res["sampling_rate"] == 96.0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "taxa,esperada",
    [
        (44100, 44.1),
        (96, 96),  # já em kHz: não mexe
        (44.1, 44.1),
        ("96000", 96.0),  # texto numérico não derruba com TypeError
        ("44,1", 44.1),
        (None, None),  # desconhecida continua desconhecida
        ("", None),
        ("sem taxa", None),
        (True, None),  # bool não é 1 kHz
        (float("inf"), None),
        (0, None),
        (-96000, None),
    ],
)
async def test_get_track_url_taxa_estranha_nao_derruba_nem_inventa(
    monkeypatch, taxa, esperada
):
    client, _ = _cliente_track_url(
        monkeypatch,
        {"file/url": {"url": "u", "bits_depth": 16, "sampling_rate": taxa}},
    )

    res = await client.get_track_url("1", fmt_id=27, force_segments=True)

    assert res["bit_depth"] == 16
    assert res["sampling_rate"] == esperada


@pytest.mark.asyncio
@pytest.mark.parametrize("vazio", [None, "", 0])
async def test_get_track_url_bit_depth_vazio_usa_bits_depth(monkeypatch, vazio):
    """Valor vazio não bloqueia o fallback: ``bit_depth`` nulo + ``bits_depth``."""
    client, _ = _cliente_track_url(
        monkeypatch,
        {
            "file/url": {
                "url": "u",
                "bit_depth": vazio,
                "bits_depth": 24,
                "sampling_rate": 96000,
            }
        },
    )

    res = await client.get_track_url("1", fmt_id=27, force_segments=True)

    assert res["bit_depth"] == 24


@pytest.mark.asyncio
async def test_get_track_url_bit_depth_presente_vence_bits_depth(monkeypatch):
    client, _ = _cliente_track_url(
        monkeypatch,
        {
            "file/url": {
                "url": "u",
                "bit_depth": 16,
                "bits_depth": 24,
                "sampling_rate": 44100,
            }
        },
    )

    res = await client.get_track_url("1", fmt_id=27, force_segments=True)

    assert res["bit_depth"] == 16
    assert res["sampling_rate"] == 44.1


@pytest.mark.asyncio
async def test_get_track_url_resposta_nao_dict_nao_quebra(monkeypatch):
    """Payload não-dict volta como veio (quem consome trata como amostra)."""
    client, _ = _cliente_track_url(monkeypatch, {"file/url": ["url"]})

    res = await client.get_track_url("1", fmt_id=27, force_segments=True)

    assert res == ["url"]


@pytest.mark.asyncio
async def test_get_track_url_getfileurl_nao_dict_cai_pro_segmentado(monkeypatch):
    """``["url"]`` não é resposta com URL: ``"url" in lista`` não basta."""
    client, chamadas = _cliente_track_url(
        monkeypatch,
        {
            "track/getFileUrl": ["url"],
            "file/url": {"url": "u", "bits_depth": 24, "sampling_rate": 96000},
        },
    )

    res = await client.get_track_url("1", fmt_id=27)

    assert chamadas == ["track/getFileUrl", "file/url"]
    assert res["bit_depth"] == 24
    assert res["sampling_rate"] == 96.0


@pytest.mark.asyncio
async def test_get_artist_tracks_usa_extra_tracks_e_nao_albums(monkeypatch):
    client = Client()
    client.user_id = "42"
    calls = []

    async def api_call(endpoint, **kwargs):
        calls.append((endpoint, kwargs))
        return {"tracks": {"items": [{"id": "t1"}, {"id": "t2"}]}}

    monkeypatch.setattr(client, "api_call", api_call)

    result = await client.get_artist_tracks("artist-1", limit=20)

    assert [track["id"] for track in result] == ["t1", "t2"]
    assert calls == [
        (
            "artist/get",
            {"id": "artist-1", "extra": "tracks", "limit": 20, "offset": 0},
        )
    ]


@pytest.mark.asyncio
async def test_get_user_playlists_separa_owner_de_subscriber(monkeypatch):
    client = Client()
    client.user_id = "42"
    calls = []

    async def api_call(endpoint, **kwargs):
        calls.append((endpoint, kwargs))
        return {
            "playlists": {
                "items": [
                    {
                        "id": kwargs["type"],
                        "owner": {"id": 42 if kwargs["type"] == "owner" else 99},
                    }
                ],
                "total": 1,
            }
        }

    monkeypatch.setattr(client, "api_call", api_call)

    owned = await client.get_user_playlists(playlist_type="owner")
    followed = await client.get_user_playlists(playlist_type="subscriber")

    assert owned["playlists"]["items"][0]["id"] == "owner"
    assert followed["playlists"]["items"][0]["id"] == "subscriber"
    assert [kwargs["type"] for _, kwargs in calls] == ["owner", "subscriber"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "relationship,expected", [("owner", ["mine"]), ("subscriber", ["other"])]
)
async def test_playlists_filtra_por_id_nao_por_nome(
    monkeypatch, relationship, expected
):
    client = Client()
    client.user_id = "42"

    async def api_call(endpoint, **kwargs):
        return {
            "playlists": {
                "items": [
                    {"id": "mine", "owner": {"id": 42, "name": "edu"}},
                    {"id": "other", "owner": {"id": 99, "name": "edu"}},
                    {"id": "unknown", "owner": {}},
                ],
                "total": 3,
            }
        }

    monkeypatch.setattr(client, "api_call", api_call)
    result = await client.get_user_playlists(playlist_type=relationship)
    assert [item["id"] for item in result["playlists"]["items"]] == expected


@pytest.mark.asyncio
async def test_playlists_pagina_mesmo_com_pagina_filtrada_vazia(monkeypatch):
    client = Client()
    client.user = {"id": 42}
    offsets = []

    async def api_call(endpoint, **kwargs):
        offsets.append(kwargs["offset"])
        offset = kwargs["offset"]
        return {
            "playlists": {
                "items": [
                    {"id": str(offset), "owner": {"id": 99 if offset == 0 else 42}},
                ],
                "total": 2,
            }
        }

    monkeypatch.setattr(client, "api_call", api_call)
    items, total = await client.get_all_user_playlists(page_size=1)
    assert [item["id"] for item in items] == ["1"]
    assert total == 1
    assert offsets == [0, 1]


@pytest.mark.asyncio
async def test_playlists_subscriber_nao_usa_fallback(monkeypatch):
    client = Client()
    client.user_id = 42
    calls = []

    async def api_call(endpoint, **kwargs):
        calls.append(endpoint)
        return {}

    monkeypatch.setattr(client, "api_call", api_call)
    with pytest.raises(RuntimeError, match="favoritadas"):
        await client.get_user_playlists(playlist_type="subscriber")
    assert calls == ["playlist/getUserPlaylists"]


@pytest.mark.asyncio
async def test_playlists_fallback_filtra_e_pagina_uma_vez(monkeypatch):
    client = Client()
    client.user_id = 42

    async def api_call(endpoint, **kwargs):
        if endpoint == "playlist/getUserPlaylists":
            return {}
        if endpoint == "playlist/getUserPlaylistIds":
            return {"playlist_ids": ["other", "deleted", "mine"]}
        if kwargs["id"] == "deleted":
            raise RuntimeError("not found")
        return {
            "id": kwargs["id"],
            "owner": {"id": 42 if kwargs["id"] == "mine" else 99},
        }

    monkeypatch.setattr(client, "api_call", api_call)
    items, total = await client.get_all_user_playlists(page_size=1)
    assert [item["id"] for item in items] == ["mine"]
    assert total == 1


@pytest.mark.asyncio
async def test_playlists_sem_identidade_falha_explicitamente():
    client = Client()
    client.user_id = None
    client.user = {}
    with pytest.raises(RuntimeError, match="Identidade"):
        await client.get_user_playlists()


@pytest.mark.parametrize(
    "endpoint",
    [
        "playlist/get",
        "playlist/getUserPlaylists",
        "playlist/getUserPlaylistIds",
    ],
)
def test_playlists_mutaveis_nao_usam_cache(endpoint):
    assert endpoint not in Client._CACHEABLE_ENDPOINTS
