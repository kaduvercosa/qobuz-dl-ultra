from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from qobuz_dl import downloader

pytestmark = pytest.mark.unit


class _Response:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self.payload = payload
        self.raised = False

    def json(self):
        return self.payload

    def raise_for_status(self):
        self.raised = True
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


@pytest.mark.parametrize(
    ("metadata", "language", "expected_url"),
    [
        ({"url": "https://lyrics.example/1"}, "en", "https://lyrics.example/1"),
        (
            {"nested_lyrics_url": "https://lyrics.example/2"},
            None,
            "https://lyrics.example/2",
        ),
    ],
)
async def test_fetch_lyrics_json_resolve_url_e_repassa_language(
    monkeypatch, metadata, language, expected_url
):
    requests = []
    responses = [_Response(payload=metadata), _Response(payload={"lyrics": ["line"]})]

    async def request_async(session, method, url, **kwargs):
        requests.append((session, method, url, kwargs))
        return responses.pop(0)

    client = SimpleNamespace(
        session="api-session",
        base="https://api.example/",
        sec="session-signature",
        _modern_sig=lambda endpoint, params, secret: "signature",
    )
    monkeypatch.setattr(downloader, "request_async", request_async)
    monkeypatch.setattr(
        downloader,
        "http_budget",
        lambda *_args, **_kwargs: nullcontext(),
    )

    result = await downloader.fetch_qobuz_lyrics_json(
        client,
        "lyrics-session",
        track_id=123,
        language=language,
    )

    assert result == {"lyrics": ["line"]}
    assert requests[0][2] == "https://api.example/track/lyricsUrl"
    assert requests[0][3]["params"]["track_id"] == 123
    assert requests[0][3]["params"]["request_sig"] == "signature"
    assert requests[0][3]["params"].get("language") == language
    assert requests[1][0:3] == (
        "lyrics-session",
        "GET",
        expected_url,
    )


@pytest.mark.parametrize(
    ("first_response", "second_response", "expected"),
    [
        (_Response(status_code=503), None, None),
        (_Response(payload={"other": "field"}), None, None),
        (_Response(payload={"url": "https://lyrics.example/3"}), _Response(404), None),
        (
            _Response(payload={"url": "https://lyrics.example/4"}),
            _Response(200, {"ok": 1}),
            {"ok": 1},
        ),
    ],
)
async def test_fetch_lyrics_json_tolera_respostas_opcionais(
    monkeypatch, first_response, second_response, expected
):
    responses = [first_response]
    if second_response is not None:
        responses.append(second_response)

    async def request_async(*_args, **_kwargs):
        return responses.pop(0)

    client = SimpleNamespace(
        session=None,
        base="https://api.example/",
        sec="session-signature",
        _modern_sig=lambda *_args: "signature",
    )
    monkeypatch.setattr(downloader, "request_async", request_async)
    monkeypatch.setattr(
        downloader,
        "http_budget",
        lambda *_args, **_kwargs: nullcontext(),
    )

    assert (
        await downloader.fetch_qobuz_lyrics_json(
            client,
            None,
            track_id=1,
        )
        == expected
    )


async def test_fetch_lyrics_json_absorve_excecao_de_rede(monkeypatch):
    async def fail(*_args, **_kwargs):
        raise RuntimeError("offline")

    client = SimpleNamespace(
        session=None,
        base="https://api.example/",
        sec="session-signature",
        _modern_sig=lambda *_args: "signature",
    )
    monkeypatch.setattr(downloader, "request_async", fail)
    monkeypatch.setattr(
        downloader,
        "http_budget",
        lambda *_args, **_kwargs: nullcontext(),
    )

    assert await downloader.fetch_qobuz_lyrics_json(client, None, 1) is None


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (b"", None),
        (b"\x00\x00\x00\x00free" + b"x" * 16, None),
        (b"\x00\x00\x00\x10free" + b"x" * 16, None),
        (
            b"\x00\x00\x00\x18uuid" + bytes(range(16)),
            bytes(range(16)),
        ),
        (
            b"\x00\x00\x00\x10free"
            + b"x" * 8
            + b"\x00\x00\x00\x18uuid"
            + bytes(range(16)),
            bytes(range(16)),
        ),
    ],
)
def test_extrai_uuid_de_box_mp4_sem_ultrapassar_limites(payload, expected):
    assert downloader._get_qobuz_segment_uuid(payload) == expected


def test_append_lyrics_to_booklet_pula_quando_cancelado(monkeypatch, tmp_path):
    monkeypatch.setattr(
        downloader,
        "abort_event",
        SimpleNamespace(is_set=lambda: True),
    )
    monkeypatch.setattr(
        "ultra_core.auxiliares.tracklist.anexar_letras",
        lambda *_args, **_kwargs: pytest.fail("não deveria tentar anexar"),
    )

    downloader.Download.__new__(downloader.Download)._append_lyrics_to_booklet(
        str(tmp_path),
        "Album",
    )


@pytest.mark.parametrize("result", [True, False])
def test_append_lyrics_to_booklet_lida_com_resultado_opcional(
    monkeypatch, tmp_path, result
):
    from ultra_core.auxiliares import tracklist

    notices = []
    monkeypatch.setattr(
        downloader,
        "abort_event",
        SimpleNamespace(is_set=lambda: False),
    )
    monkeypatch.setattr(
        tracklist,
        "anexar_letras",
        lambda *_args, **_kwargs: result,
    )
    monkeypatch.setattr(downloader.ui, "ok", notices.append)

    downloader.Download.__new__(downloader.Download)._append_lyrics_to_booklet(
        str(tmp_path),
        "Album",
    )

    assert len(notices) == int(result)


def test_append_lyrics_to_booklet_nao_interrompe_por_falha_extra(monkeypatch, tmp_path):
    from ultra_core.auxiliares import tracklist

    monkeypatch.setattr(
        downloader,
        "abort_event",
        SimpleNamespace(is_set=lambda: False),
    )
    monkeypatch.setattr(
        tracklist,
        "anexar_letras",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("format")),
    )

    downloader.Download.__new__(downloader.Download)._append_lyrics_to_booklet(
        str(tmp_path),
        "Album",
    )
