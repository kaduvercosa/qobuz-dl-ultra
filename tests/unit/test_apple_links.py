"""Links do Apple Music (faixa e álbum) no COMMENT: apple_links.py."""

import pytest

from qobuz_dl import apple_links
from qobuz_dl.apple_cover import get_apple_hq_cover

pytestmark = pytest.mark.unit

ALBUM_URL = "https://music.apple.com/br/album/rare/1503587217"
FAIXA_URL = ALBUM_URL + "?i=1503587220"


@pytest.fixture(autouse=True)
def _registro_limpo():
    apple_links.limpar_registro()
    yield
    apple_links.limpar_registro()


def _faixa(id_, titulo, numero, disco=1, ms=200000):
    return {
        "wrapperType": "track",
        "trackId": id_,
        "trackName": titulo,
        "trackNumber": numero,
        "discNumber": disco,
        "trackTimeMillis": ms,
        "trackViewUrl": f"{ALBUM_URL}?i={id_}&uo=4",
    }


# ---------------------------------------------------------------- URLs
class TestUrls:
    def test_limpar_url_tira_rastreio_e_mantem_so_o_i(self):
        assert apple_links.limpar_url(ALBUM_URL + "?i=15&uo=4#x") == ALBUM_URL + "?i=15"

    def test_limpar_url_aceita_itunes_e_vira_music(self):
        url = "https://itunes.apple.com/us/album/rare/1503587217?uo=4"
        assert apple_links.limpar_url(url) == (
            "https://music.apple.com/us/album/rare/1503587217"
        )

    @pytest.mark.parametrize(
        "url",
        ["", None, "https://exemplo.com/a", "ftp://music.apple.com/a", "javascript:1"],
    )
    def test_limpar_url_recusa_o_que_nao_e_apple_music(self, url):
        assert apple_links.limpar_url(url) is None

    def test_pais_da_url(self):
        assert apple_links.pais_da_url(ALBUM_URL) == "br"
        assert apple_links.pais_da_url("https://music.apple.com/") is None

    def test_de_resultado_de_faixa(self):
        r = _faixa(1503587220, "Rare", 2)
        r.update({"collectionId": 1503587217, "collectionViewUrl": ALBUM_URL + "?uo=4"})
        assert apple_links.de_resultado(r) == {
            "album_url": ALBUM_URL,
            "album_id": "1503587217",
            "track_url": FAIXA_URL,
            "track_id": "1503587220",
        }

    def test_de_resultado_de_album_nao_tem_link_de_faixa(self):
        r = {"collectionId": 1, "collectionViewUrl": ALBUM_URL + "?uo=4"}
        assert apple_links.de_resultado(r) == {
            "album_url": ALBUM_URL,
            "album_id": "1",
        }

    def test_de_resultado_deriva_o_album_do_link_da_faixa(self):
        r = {"trackId": 9, "trackViewUrl": FAIXA_URL}
        assert apple_links.de_resultado(r)["album_url"] == ALBUM_URL

    def test_de_resultado_ignora_link_de_faixa_sem_o_i(self):
        r = {"trackViewUrl": ALBUM_URL}
        assert "track_url" not in apple_links.de_resultado(r)

    @pytest.mark.parametrize("valor", [None, [], "x", 3])
    def test_de_resultado_tolera_lixo(self, valor):
        assert apple_links.de_resultado(valor) == {}


# ------------------------------------------------------ faixa certa no álbum
def _faixas():
    return apple_links.faixas_de_lookup(
        {
            "results": [
                {"wrapperType": "collection", "collectionId": 1},
                _faixa(10, "Dance Again", 1, ms=200000),
                _faixa(11, "Rare", 2, ms=220000),
                _faixa(12, "Rare (Acoustic)", 3, ms=180000),
            ]
        }
    )


def _item(**kw):
    base = {
        "id": 555,
        "title": "Rare",
        "version": "",
        "track_number": 2,
        "media_number": 1,
        "duration": 220,
    }
    base.update(kw)
    return base


class TestAcharFaixa:
    def test_lookup_ignora_a_colecao(self):
        assert [f["id"] for f in _faixas()] == ["10", "11", "12"]

    def test_acha_pela_posicao_titulo_e_duracao(self):
        assert apple_links.achar_faixa(_faixas(), _item()) == ALBUM_URL + "?i=11"

    def test_nao_confunde_a_versao_acustica(self):
        assert apple_links.achar_faixa(_faixas(), _item()) != ALBUM_URL + "?i=12"

    def test_posicao_diferente_nao_casa(self):
        assert apple_links.achar_faixa(_faixas(), _item(track_number=7)) is None

    def test_duracao_diferente_nao_casa(self):
        assert apple_links.achar_faixa(_faixas(), _item(duration=300)) is None

    def test_titulo_inexistente_nao_casa(self):
        assert apple_links.achar_faixa(_faixas(), _item(title="Outra")) is None

    def test_empate_sem_posicao_confirmada_nao_chuta(self):
        faixas = apple_links.faixas_de_lookup(
            {
                "results": [
                    _faixa(20, "Intro", None, disco=None, ms=None),
                    _faixa(21, "Intro", None, disco=None, ms=None),
                ]
            }
        )
        item = _item(title="Intro", track_number=None, media_number=None, duration=None)
        assert apple_links.achar_faixa(faixas, item) is None

    def test_empate_desfeito_pela_posicao_confirmada(self):
        faixas = apple_links.faixas_de_lookup(
            {
                "results": [
                    _faixa(30, "Intro", 1, ms=None),
                    _faixa(31, "Intro", 9, ms=None),
                ]
            }
        )
        item = _item(title="Intro", track_number=9, duration=None)
        assert apple_links.achar_faixa(faixas, item) == ALBUM_URL + "?i=31"

    def test_item_que_nao_e_dict(self):
        assert apple_links.achar_faixa(_faixas(), None) is None


# ----------------------------------------------------------------- registro
class TestRegistro:
    def test_sem_registro_nao_ha_links(self):
        assert apple_links.obter(999, _item()) == (None, None)
        assert apple_links.linhas_para(999, _item()) == []

    def test_link_direto_da_faixa_vale_mais_que_a_busca_na_lista(self):
        apple_links.guardar(
            999,
            555,
            {"album_url": ALBUM_URL, "track_url": FAIXA_URL, "faixas": _faixas()},
        )
        assert apple_links.obter(999, _item()) == (FAIXA_URL, ALBUM_URL)

    def test_faixa_achada_na_lista_do_album(self):
        apple_links.guardar(999, None, {"album_url": ALBUM_URL, "faixas": _faixas()})
        assert apple_links.obter(999, _item()) == (ALBUM_URL + "?i=11", ALBUM_URL)

    def test_so_o_album_quando_a_faixa_nao_e_achada(self):
        apple_links.guardar(999, None, {"album_url": ALBUM_URL, "faixas": _faixas()})
        assert apple_links.obter(999, _item(title="Outra")) == (None, ALBUM_URL)

    def test_faixas_do_mesmo_album_acumulam_links_diretos(self):
        apple_links.guardar(
            7, 1, {"album_url": ALBUM_URL, "track_url": ALBUM_URL + "?i=1"}
        )
        apple_links.guardar(
            7, 2, {"album_url": ALBUM_URL, "track_url": ALBUM_URL + "?i=2"}
        )
        assert apple_links.obter(7, {"id": 1})[0] == ALBUM_URL + "?i=1"
        assert apple_links.obter(7, {"id": 2})[0] == ALBUM_URL + "?i=2"

    def test_guardar_sem_id_ou_sem_dados_nao_faz_nada(self):
        apple_links.guardar(None, None, {"album_url": ALBUM_URL})
        apple_links.guardar(5, None, {})
        assert apple_links.obter(5, _item()) == (None, None)

    def test_registro_tem_limite(self, monkeypatch):
        monkeypatch.setattr(apple_links, "_MAX_ALBUNS", 3)
        for i in range(5):
            apple_links.guardar(i, None, {"album_url": ALBUM_URL})
        assert apple_links.obter(0, {})[1] is None
        assert apple_links.obter(4, {})[1] == ALBUM_URL


# ------------------------------------------------------------ linhas e mescla
class TestLinhas:
    def test_ordem_faixa_depois_album(self):
        assert apple_links.montar_linhas(FAIXA_URL, ALBUM_URL) == [
            f"Faixa Apple Music: {FAIXA_URL}",
            f"Álbum Apple Music: {ALBUM_URL}",
        ]

    def test_so_o_que_existe(self):
        assert apple_links.montar_linhas(None, ALBUM_URL) == [
            f"Álbum Apple Music: {ALBUM_URL}"
        ]
        assert apple_links.montar_linhas(None, None) == []

    def test_extrai_do_flac_e_do_mp3_novo(self):
        comentario = f"Fonte: Qobuz\nFaixa Apple Music: {FAIXA_URL}\nTipo: Album"
        assert apple_links.extrair_linhas([comentario]) == [
            f"Faixa Apple Music: {FAIXA_URL}"
        ]

    def test_extrai_do_mp3_no_formato_antigo_com_barra(self):
        comentario = f"Qobuz | Faixa Apple Music: {FAIXA_URL} | Capa: Apple/iTunes"
        assert apple_links.extrair_linhas(comentario) == [
            f"Faixa Apple Music: {FAIXA_URL}"
        ]

    def test_sem_comentario(self):
        assert apple_links.extrair_linhas(None) == []
        assert apple_links.extrair_linhas("") == []

    def test_mesclar_mantem_o_que_a_busca_nao_trouxe(self):
        antigas = [f"Faixa Apple Music: {FAIXA_URL}", f"Álbum Apple Music: {ALBUM_URL}"]
        assert (
            apple_links.mesclar([f"Álbum Apple Music: {ALBUM_URL}"], antigas) == antigas
        )

    def test_mesclar_novas_sobrescrevem(self):
        nova = (
            "Faixa Apple Music: https://music.apple.com/br/album/rare/1503587217?i=99"
        )
        assert apple_links.mesclar([nova], [f"Faixa Apple Music: {FAIXA_URL}"]) == [
            nova
        ]

    def test_album_novo_diferente_descarta_a_faixa_antiga(self):
        outro = "https://music.apple.com/br/album/rare-deluxe/1503587999"
        res = apple_links.mesclar(
            [f"Álbum Apple Music: {outro}"],
            [f"Faixa Apple Music: {FAIXA_URL}", f"Álbum Apple Music: {ALBUM_URL}"],
        )
        assert res == [f"Álbum Apple Music: {outro}"]

    def test_linhas_para_junta_registro_e_arquivo(self):
        apple_links.guardar(999, None, {"album_url": ALBUM_URL, "faixas": _faixas()})
        res = apple_links.linhas_para(
            999, _item(), [f"Fonte: Qobuz\nFaixa Apple Music: {ALBUM_URL}?i=11"]
        )
        assert res == [
            f"Faixa Apple Music: {ALBUM_URL}?i=11",
            f"Álbum Apple Music: {ALBUM_URL}",
        ]


# --------------------------------------------------------------- captura
class TestCaptura:
    def test_captura_registra_pelo_id_do_album(self):
        token = apple_links.iniciar_captura()
        apple_links.destino_atual().update({"album_url": ALBUM_URL})
        apple_links.finalizar_captura(token, 999)
        assert apple_links.obter(999, {})[1] == ALBUM_URL
        assert apple_links.destino_atual() is None

    def test_captura_vazia_nao_registra(self):
        token = apple_links.iniciar_captura()
        assert apple_links.finalizar_captura(token, 999) == {}
        assert apple_links.obter(999, {}) == (None, None)

    def test_sem_captura_ninguem_pediu(self):
        assert apple_links.destino_atual() is None


# ---------------------------------------- busca da Apple (sessão simulada)
class _Resp:
    def __init__(self, dados, status=200):
        self._d, self.status_code = dados, status

    def json(self):
        return self._d


class _Sessao:
    """Respostas em ordem, como nos outros testes da Apple."""

    def __init__(self, respostas):
        self.respostas = list(respostas)
        self.params = []

    async def get(self, url, **kw):
        self.params.append(kw.get("params"))
        return self.respostas.pop(0)

    async def head(self, url, **_kw):
        return _Resp({})


def _colecao():
    return {
        "wrapperType": "collection",
        "collectionId": 1503587217,
        "artistName": "Banda",
        "collectionName": "Disco",
        "artworkUrl100": "http://x/100x100bb.jpg",
        "collectionViewUrl": ALBUM_URL + "?uo=4",
    }


async def test_busca_sem_captura_nao_faz_consulta_extra():
    # Contrato antigo preservado: sem captura, só a consulta por UPC.
    s = _Sessao([_Resp({"resultCount": 1, "results": [_colecao()]})])
    url, fonte, motivo = await get_apple_hq_cover(
        s, upc="123", artist="Banda", album="Disco"
    )
    assert url == "http://x/10000x10000bb.jpg" and motivo is None
    assert len(s.params) <= 1 and not s.respostas


async def test_busca_com_captura_traz_album_e_lista_de_faixas():
    lookup_faixas = {
        "results": [
            _colecao(),
            _faixa(10, "Dance Again", 1),
            _faixa(11, "Rare", 2, ms=220000),
        ]
    }
    s = _Sessao(
        [
            _Resp({"resultCount": 1, "results": [_colecao()]}),
            _Resp(lookup_faixas),
        ]
    )
    token = apple_links.iniciar_captura()
    url, _fonte, _motivo = await get_apple_hq_cover(
        s, upc="123", artist="Banda", album="Disco"
    )
    apple_links.finalizar_captura(token, 999)
    assert url == "http://x/10000x10000bb.jpg"
    assert s.params[-1] == {
        "id": "1503587217",
        "entity": "song",
        "country": "br",
        "limit": 200,
    }
    assert apple_links.obter(999, _item()) == (ALBUM_URL + "?i=11", ALBUM_URL)


async def test_falha_na_consulta_extra_nao_derruba_a_capa():
    s = _Sessao([_Resp({"resultCount": 1, "results": [_colecao()]})])  # sem 2ª resposta
    token = apple_links.iniciar_captura()
    url, _fonte, motivo = await get_apple_hq_cover(
        s, upc="123", artist="Banda", album="Disco"
    )
    apple_links.finalizar_captura(token, 999)
    assert url == "http://x/10000x10000bb.jpg" and motivo is None
