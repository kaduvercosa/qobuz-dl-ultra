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


def _instalar_cliente_falso(monkeypatch, response=None, error=None):
    from qobuz_dl import http_download

    calls = []

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def get(self, url, params=None):
            calls.append((url, params))
            if error is not None:
                raise error
            return response

    client = Client()
    options = []

    def make_client(**kwargs):
        options.append(kwargs)
        return client

    monkeypatch.setattr(http_download, "make_client", make_client)
    return calls, options


@pytest.mark.parametrize(
    ("url", "esperado"),
    [
        (f"https://listenbrainz.org/playlist/{_UUID}", ("listenbrainz", _UUID)),
        (f"https://listenbrainz.org/playlist/{_UUID}/", ("listenbrainz", _UUID)),
        (f"https://listenbrainz.org/playlist/{_UUID.upper()}", ("listenbrainz", _UUID)),
        ("https://www.deezer.com/br/playlist/1234567", ("deezer", "1234567")),
        ("https://deezer.com/playlist/99?utm=x", ("deezer", "99")),
        ("https://tidal.com/browse/playlist/abc-123", ("tidal", "abc-123")),
        ("https://listen.tidal.com/playlist/abc-123", ("tidal", "abc-123")),
    ],
)
def test_identifica_links_suportados(pf, url, esperado):
    assert pf.identificar(url) == esperado


def test_link_curto_do_deezer_e_marcado_para_resolver(pf):
    plataforma, _ = pf.identificar("https://link.deezer.com/s/abc123")
    assert plataforma == "deezer_curto"


def test_link_curto_deezer_page_link_e_reconhecido(pf):
    assert pf.identificar("https://deezer.page.link/abc")[0] == "deezer_curto"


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


def test_tidal_nao_aceita_host_parecido(pf):
    with pytest.raises(ValueError, match="não reconhecido"):
        pf.identificar("https://tidal.com.attacker.invalid/browse/playlist/abc")


def test_tidal_delega_para_cliente_read_only(pf, monkeypatch):
    from qobuz_dl import tidal_source

    calls = []

    async def fetch(url, *, config_file=None):
        calls.append((url, config_file))
        return {
            "platform": "tidal",
            "name": "Mix",
            "tracks": [{"artist": "X", "title": "Y", "isrc": "AB123"}],
        }

    monkeypatch.setattr(tidal_source, "fetch_playlist", fetch)
    result = _rodar(
        pf.fetch_playlist_from_url(
            "https://tidal.com/browse/playlist/abc", config_file="/tmp/config.ini"
        )
    )
    assert result["platform"] == "tidal"
    assert result["tracks"][0]["isrc"] == "AB123"
    assert calls == [
        ("https://tidal.com/browse/playlist/abc", "/tmp/config.ini")
    ]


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


def test_listenbrainz_usa_nome_padrao_e_ignora_itens_invalidos(pf, monkeypatch):
    async def falso(_url, params=None, timeout=20.0):
        return {
            "playlist": {
                "track": [
                    None,
                    {"title": "", "creator": "Sem título"},
                    {"title": "Faixa", "creator": None},
                ]
            }
        }

    monkeypatch.setattr(pf, "_obter_json", falso)
    result = _rodar(
        pf.fetch_playlist_from_url(f"https://listenbrainz.org/playlist/{_UUID}")
    )

    assert result == {
        "platform": "listenbrainz",
        "name": "Playlist do ListenBrainz",
        "tracks": [{"artist": "", "title": "Faixa"}],
    }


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


def test_deezer_usa_faixas_da_resposta_principal_se_paginacao_vazia(pf, monkeypatch):
    async def falso(url, params=None, timeout=20.0):
        if url.endswith("/tracks"):
            return {"data": []}
        return {
            "title": "",
            "tracks": {
                "data": [
                    {"title": "Faixa", "artist": {"name": "Artista"}},
                    {"title": "Sem artista", "artist": "texto"},
                    None,
                ]
            },
        }

    monkeypatch.setattr(pf, "_obter_json", falso)
    result = _rodar(pf.fetch_playlist_from_url("https://deezer.com/playlist/22"))

    assert result == {
        "platform": "deezer",
        "name": "Playlist do Deezer",
        "tracks": [
            {"artist": "Artista", "title": "Faixa"},
            {"artist": "", "title": "Sem artista"},
        ],
    }


@pytest.mark.parametrize(
    ("status", "message"),
    [
        (401, "playlist é privada"),
        (403, "playlist é privada"),
        (404, "Playlist não encontrada"),
        (503, "erro 503"),
    ],
)
def test_obter_json_mapeia_status_http(pf, monkeypatch, status, message):
    class Response:
        status_code = status
        url = "https://service.example/"

        def json(self):
            return {}

    calls, options = _instalar_cliente_falso(monkeypatch, response=Response())

    with pytest.raises(ValueError, match=message):
        _rodar(pf._obter_json("https://service.example/playlist"))

    assert calls == [("https://service.example/playlist", None)]
    assert options[0]["headers"]["Accept"] == "application/json"
    assert options[0]["headers"]["User-Agent"] == pf._USER_AGENT


def test_obter_json_trata_falha_de_rede_e_json_invalido(pf, monkeypatch):
    import httpx

    _, _ = _instalar_cliente_falso(
        monkeypatch,
        error=httpx.ConnectError("offline"),
    )
    with pytest.raises(ValueError, match="Confira a internet"):
        _rodar(pf._obter_json("https://service.example/playlist"))

    class InvalidJson:
        status_code = 200

        def json(self):
            raise ValueError("invalid")

    _instalar_cliente_falso(monkeypatch, response=InvalidJson())
    with pytest.raises(ValueError, match="não é JSON"):
        _rodar(pf._obter_json("https://service.example/playlist"))


def test_resolver_link_curto_deezer_retorna_url_final(pf, monkeypatch):
    class Response:
        url = "https://www.deezer.com/br/playlist/123"

    _instalar_cliente_falso(monkeypatch, response=Response())

    assert (
        _rodar(pf._resolver_deezer_curto("https://link.deezer.com/s/abc"))
        == Response.url
    )


def test_resolver_link_curto_deezer_mapeia_falha_de_rede(pf, monkeypatch):
    import httpx

    _instalar_cliente_falso(
        monkeypatch,
        error=httpx.ConnectError("offline"),
    )

    with pytest.raises(ValueError, match="link curto do Deezer"):
        _rodar(pf._resolver_deezer_curto("https://link.deezer.com/s/abc"))


def test_deezer_para_de_pedir_paginas_ao_atingir_o_limite(pf, monkeypatch):
    indices = []

    async def falso(url, params=None, timeout=20.0):
        if not url.endswith("/tracks"):
            return {"title": "Mix"}
        indices.append(params["index"])
        return {
            "data": [{"title": f"Faixa {params['index']}", "artist": {}}],
            "next": "https://api.deezer.com/next",
        }

    monkeypatch.setattr(pf, "_obter_json", falso)
    result = _rodar(pf.fetch_playlist_from_url("https://deezer.com/playlist/55"))

    assert len(indices) == pf._DEEZER_PAGINAS_MAX
    assert len(result["tracks"]) == pf._DEEZER_PAGINAS_MAX


def test_deezer_rejeita_resposta_principal_que_nao_e_objeto(pf, monkeypatch):
    async def falso(_url, params=None, timeout=20.0):
        return ["unexpected"]

    monkeypatch.setattr(pf, "_obter_json", falso)

    with pytest.raises(ValueError, match="Resposta inesperada"):
        _rodar(pf.fetch_playlist_from_url("https://deezer.com/playlist/99"))


def test_link_curto_que_nao_termina_em_playlist_e_rejeitado(pf, monkeypatch):
    async def falso(_url, timeout=20.0):
        return "https://link.deezer.com/s/still-short"

    monkeypatch.setattr(pf, "_resolver_deezer_curto", falso)

    with pytest.raises(ValueError, match="link curto do Deezer"):
        _rodar(pf.fetch_playlist_from_url("https://link.deezer.com/s/start"))
