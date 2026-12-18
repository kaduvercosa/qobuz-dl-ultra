"""`platform_fetcher.py`: playlist por link (ListenBrainz e Deezer), sem rede."""

import asyncio
import importlib.util
import os

import pytest

pytestmark = pytest.mark.unit

_CAMINHO = os.path.join(
    os.path.dirname(__file__), "..", "..", "qobuz_dl", "platform_fetcher.py"
)
_UUID = "d4d1a5a3-0e5f-4b7a-9b6e-2f0f3c7a1b11"


@pytest.fixture
def pf():
    # Carregado por caminho, com outro nome: outros testes trocam
    # sys.modules["qobuz_dl.platform_fetcher"] por um stub e não podem se misturar.
    spec = importlib.util.spec_from_file_location("platform_fetcher_real", _CAMINHO)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def _rodar(corrotina):
    return asyncio.run(corrotina)


@pytest.mark.parametrize(
    ("url", "esperado"),
    [
        (f"https://listenbrainz.org/playlist/{_UUID}", ("listenbrainz", _UUID)),
        (f"https://listenbrainz.org/playlist/{_UUID}/", ("listenbrainz", _UUID)),
        (f"https://listenbrainz.org/playlist/{_UUID.upper()}", ("listenbrainz", _UUID)),
        ("https://www.deezer.com/br/playlist/1234567", ("deezer", "1234567")),
        ("https://deezer.com/playlist/99?utm=x", ("deezer", "99")),
    ],
)
def test_identifica_links_suportados(pf, url, esperado):
    assert pf.identificar(url) == esperado


def test_link_curto_do_deezer_e_marcado_para_resolver(pf):
    plataforma, _ = pf.identificar("https://link.deezer.com/s/abc123")
    assert plataforma == "deezer_curto"


@pytest.mark.parametrize(
    ("url", "trecho"),
    [
        ("https://open.spotify.com/playlist/abc", "Spotify"),
        ("https://music.apple.com/br/playlist/x/pl.1", "Apple Music"),
        ("https://listenbrainz.org/user/fulano/", "sem playlist"),
        ("https://www.deezer.com/br/album/1", "sem playlist"),
        ("https://exemplo.com/playlist/1", "não reconhecido"),
    ],
)
def test_link_nao_suportado_explica_o_que_fazer(pf, url, trecho):
    with pytest.raises(ValueError, match=trecho):
        pf.identificar(url)


def test_spotify_orienta_a_exportar_arquivo(pf):
    with pytest.raises(ValueError) as exc:
        pf.identificar("https://open.spotify.com/playlist/abc")
    assert "import-playlist ARQUIVO" in str(exc.value)


def test_listenbrainz(pf, monkeypatch):
    pedidos = []

    async def falso(url, params=None, timeout=20.0):
        pedidos.append(url)
        return {
            "playlist": {
                "title": "Meu mix",
                "track": [
                    {"title": "Creep", "creator": "Radiohead"},
                    {"title": "  ", "creator": "Vazio"},
                    {"title": "Sem artista"},
                    "lixo",
                ],
            }
        }

    monkeypatch.setattr(pf, "_obter_json", falso)
    r = _rodar(pf.fetch_playlist_from_url(f"https://listenbrainz.org/playlist/{_UUID}"))
    assert pedidos == [f"https://api.listenbrainz.org/1/playlist/{_UUID}"]
    assert r["platform"] == "listenbrainz" and r["name"] == "Meu mix"
    assert r["tracks"] == [
        {"artist": "Radiohead", "title": "Creep"},
        {"artist": "", "title": "Sem artista"},
    ]


def test_listenbrainz_resposta_estranha(pf, monkeypatch):
    async def falso(url, params=None, timeout=20.0):
        return {"outra": "coisa"}

    monkeypatch.setattr(pf, "_obter_json", falso)
    with pytest.raises(ValueError, match="Resposta inesperada"):
        _rodar(pf.fetch_playlist_from_url(f"https://listenbrainz.org/playlist/{_UUID}"))


def _deezer_falso(paginas, titulo="Mix Deezer"):
    chamadas = []

    async def falso(url, params=None, timeout=20.0):
        chamadas.append((url, params))
        if url.endswith("/tracks"):
            indice = (params or {}).get("index", 0)
            return paginas.get(indice, {"data": []})
        return {"title": titulo, "tracks": {"data": []}}

    return falso, chamadas


def test_deezer_pagina_ate_acabar(pf, monkeypatch):
    def faixa(t, a):
        return {"title": t, "artist": {"name": a}}

    paginas = {
        0: {
            "data": [faixa("A", "X"), faixa("B", "Y")],
            "next": "https://api...&index=2",
        },
        2: {"data": [faixa("C", "Z")]},
    }
    falso, chamadas = _deezer_falso(paginas)
    monkeypatch.setattr(pf, "_obter_json", falso)
    r = _rodar(pf.fetch_playlist_from_url("https://www.deezer.com/br/playlist/555"))
    assert r["platform"] == "deezer" and r["name"] == "Mix Deezer"
    assert [t["title"] for t in r["tracks"]] == ["A", "B", "C"]
    assert r["tracks"][2] == {"artist": "Z", "title": "C"}
    assert [p["index"] for u, p in chamadas if p] == [0, 2]


def test_deezer_privada(pf, monkeypatch):
    async def falso(url, params=None, timeout=20.0):
        return {"error": {"type": "DataException", "message": "no data"}}

    monkeypatch.setattr(pf, "_obter_json", falso)
    with pytest.raises(ValueError, match="privada ou removida"):
        _rodar(pf.fetch_playlist_from_url("https://www.deezer.com/playlist/1"))


def test_deezer_curto_resolve_e_segue(pf, monkeypatch):
    async def resolver(url):
        return "https://www.deezer.com/br/playlist/777"

    falso, chamadas = _deezer_falso(
        {0: {"data": [{"title": "T", "artist": {"name": "A"}}]}}
    )
    monkeypatch.setattr(pf, "_resolver_deezer_curto", resolver)
    monkeypatch.setattr(pf, "_obter_json", falso)
    r = _rodar(pf.fetch_playlist_from_url("https://link.deezer.com/s/abc"))
    assert r["tracks"] == [{"artist": "A", "title": "T"}]
    assert chamadas[0][0] == "https://api.deezer.com/playlist/777"
