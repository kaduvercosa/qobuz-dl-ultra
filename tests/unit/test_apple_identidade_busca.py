"""A busca de capa Apple com a prova de identidade (modo estrito, o padrão).

Cada caso do primeiro bloco é um erro REAL do comportamento anterior (só texto):
a Apple devolvia outra faixa/versão/edição e a capa era trocada mesmo assim.
"""

import io

import pytest

from qobuz_dl import apple_memoria as memoria
from qobuz_dl.utils import get_apple_hq_cover, limpar_cache_capa

pytestmark = pytest.mark.unit


class _R:
    def __init__(self, dados=None, status=200, content=b""):
        self._d, self.status_code, self.content = dados or {}, status, content

    def json(self):
        return self._d


class _Apple:
    """Apple falsa: toda busca devolve as mesmas faixas; imagens por trecho."""

    def __init__(self, faixas, imagens=None):
        self.faixas, self.imagens, self.chamadas = faixas, imagens or {}, []

    async def get(self, url, params=None, headers=None, timeout=None, **kw):
        self.chamadas.append(url)
        for trecho, dados in self.imagens.items():
            if trecho in url:
                return _R(content=dados)
        if "lookup" in url:
            return _R({"results": []})
        return _R({"results": self.faixas})

    async def head(self, url, **kw):
        return _R()


def _faixa(album="Debut Album", faixa="Love Me", artista="Artist X", **extra):
    base = dict(
        wrapperType="track",
        kind="song",
        artistName=artista,
        collectionName=album,
        trackName=faixa,
        artworkUrl100="https://is1.mzstatic.com/image/thumb/a/100x100bb.jpg",
        collectionId=hash(album) % 10**6,
        trackId=hash((album, faixa)) % 10**6,
    )
    base.update(extra)
    return base


async def _buscar(apple, **kw):
    pedido = dict(
        artist="Artist X",
        album="Debut Album",
        track_title="Love Me",
        release_kind="full",
        strict_edition=True,
    )
    pedido.update(kw)
    return await get_apple_hq_cover(session=apple, **pedido)


class TestErrosDoComportamentoAnterior:
    async def test_parte_1_nao_vira_parte_2(self):
        url, _f, motivo = await _buscar(
            _Apple([_faixa(faixa="Song Part 2")]), track_title="Song Part 1"
        )
        assert url is None and "números diferentes" in motivo

    async def test_ano_do_remaster_diferente(self):
        apple = _Apple(
            [_faixa(album="Debut (2019 Remaster)", faixa="Hotel (2019 Remaster)")]
        )
        url, _f, motivo = await _buscar(
            apple, album="Debut (2013 Remaster)", track_title="Hotel (2013 Remaster)"
        )
        assert url is None and "números diferentes" in motivo

    async def test_volume_diferente_no_album(self):
        apple = _Apple([_faixa(album="Greatest Hits Vol. 2", faixa="Intro")])
        url, _f, motivo = await _buscar(
            apple, album="Greatest Hits Vol. 1", track_title="Intro"
        )
        assert url is None and "números diferentes no álbum" in motivo

    # Títulos curtos já caíam na similaridade de texto; o buraco era o título
    # LONGO, em que o sufixo de versão quase não muda a semelhança (>= 0.85).
    TITULO_LONGO = "Everything Is Going To Be Alright Tonight"

    async def test_versao_mono_num_titulo_longo(self):
        apple = _Apple([_faixa(faixa=f"{self.TITULO_LONGO} (Mono)")])
        url, _f, motivo = await _buscar(apple, track_title=self.TITULO_LONGO)
        assert url is None and "versão diferente" in motivo

    async def test_versao_com_traco_num_titulo_longo(self):
        apple = _Apple([_faixa(faixa=f"{self.TITULO_LONGO} - Sped Up")])
        url, _f, motivo = await _buscar(apple, track_title=self.TITULO_LONGO)
        assert url is None and "versão diferente" in motivo

    async def test_titulo_curto_continua_recusado_pelo_texto(self):
        apple = _Apple([_faixa(faixa="Love Me (Spanish Version)")])
        url, _f, _m = await _buscar(apple)
        assert url is None


class TestArtistas:
    async def test_virgula_da_qobuz_e_e_comercial_da_apple_sao_o_mesmo(self):
        apple = _Apple([_faixa(artista="Artista 1, Artista 2 & Artista 3")])
        url, _f, _m = await _buscar(apple, artist="Artista 1, Artista 2, Artista 3")
        assert url is not None

    async def test_dois_artistas_com_e_comercial(self):
        apple = _Apple([_faixa(artista="Artista 1 & Artista 2")])
        url, _f, _m = await _buscar(apple, artist="Artista 1, Artista 2")
        assert url is not None

    @pytest.mark.parametrize(
        "qobuz,apple",
        [
            ("Artista 1, Artista 2", "Artista 1"),
            ("Artista 1, Artista 2", "Artista 1 & Artista 3"),
            ("Artista 1, Artista 2, Artista 3", "Artista 1 & Artista 2"),
        ],
    )
    async def test_conjunto_diferente_nao_troca_a_capa(self, qobuz, apple):
        url, _f, motivo = await _buscar(_Apple([_faixa(artista=apple)]), artist=qobuz)
        assert url is None and "prova de identidade" in motivo

    async def test_colaboradores_a_mais_quando_a_qobuz_so_tem_o_principal(self):
        apple = _Apple([_faixa(artista="Artist X & Convidado")])
        url, _f, _m = await _buscar(apple, artist="Artist X")
        assert url is not None


class TestControles:
    async def test_tudo_identico_aceita(self):
        url, fonte, motivo = await _buscar(_Apple([_faixa()]))
        assert url and fonte == "Apple/iTunes" and motivo is None

    async def test_sem_dados_extras_nada_e_exigido(self):
        # Sem duração nem capa de referência não há o que provar: comportamento
        # de antes (texto) mais os vetos de número/versão.
        url, _f, _m = await _buscar(_Apple([_faixa(trackTimeMillis=200000)]))
        assert url is not None

    async def test_modo_normal_volta_ao_comportamento_antigo(self, monkeypatch):
        monkeypatch.setenv("QOBUZ_DL_APPLE_COVER_MATCH", "normal")
        apple = _Apple([_faixa(faixa="Song Part 2")])
        url, _f, _m = await _buscar(apple, track_title="Song Part 1")
        assert url is not None  # o erro de antes, de propósito

    async def test_prova_identidade_false_equivale_ao_modo_normal(self):
        apple = _Apple([_faixa(faixa="Song Part 2")])
        url, _f, _m = await _buscar(
            apple, track_title="Song Part 1", prova_identidade=False
        )
        assert url is not None


class TestDuracaoPosicaoContagem:
    async def test_duracao_confere_e_vira_prova(self):
        apple = _Apple([_faixa(trackTimeMillis=215500)])
        url, _f, _m = await _buscar(apple, duration=215)
        assert url is not None

    async def test_duracao_diferente_veta(self):
        apple = _Apple([_faixa(trackTimeMillis=262000)])  # outra versão (+47 s)
        url, _f, motivo = await _buscar(apple, duration=215)
        assert url is None and "duração diferente" in motivo

    async def test_duracao_pedida_mas_apple_sem_duracao_nao_e_prova(self):
        apple = _Apple([_faixa()])  # sem trackTimeMillis
        url, _f, motivo = await _buscar(apple, duration=215)
        assert url is None and "sem prova independente" in motivo

    async def test_posicao_diferente_veta(self):
        apple = _Apple([_faixa(trackTimeMillis=215000, trackNumber=9, discNumber=1)])
        url, _f, motivo = await _buscar(
            apple, duration=215, track_number=3, disc_number=1
        )
        assert url is None and "posição da faixa diferente" in motivo

    async def test_posicao_igual_passa(self):
        apple = _Apple([_faixa(trackTimeMillis=215000, trackNumber=3, discNumber=1)])
        url, _f, _m = await _buscar(apple, duration=215, track_number=3, disc_number=1)
        assert url is not None

    async def test_numero_de_faixas_do_album_diferente_veta(self):
        apple = _Apple([_faixa(trackTimeMillis=215000, trackCount=20)])
        url, _f, motivo = await _buscar(apple, duration=215, album_track_count=12)
        assert url is None and "número de faixas" in motivo

    async def test_numero_de_faixas_igual_passa(self):
        apple = _Apple([_faixa(trackTimeMillis=215000, trackCount=12)])
        url, _f, _m = await _buscar(apple, duration=215, album_track_count=12)
        assert url is not None


class TestUpcEIsrc:
    """UPC/ISRC dizem 'mesma release/gravação', mas a Qobuz erra e há coletâneas."""

    class _Exato(_Apple):
        def __init__(self, faixas, exato, **kw):
            super().__init__(faixas, **kw)
            self.exato = exato

        async def get(self, url, params=None, headers=None, timeout=None, **kw):
            if "lookup" in url and self.exato in url:
                return _R({"results": self.faixas})
            return await super().get(url, params, headers, timeout, **kw)

    async def test_isrc_em_colet_nea_com_outro_numero_de_faixas_e_recusado(self):
        apple = self._Exato(
            [_faixa(album="Debut Album", trackCount=40, trackTimeMillis=215000)],
            "isrc",
        )
        url, _f, motivo = await _buscar(
            apple, isrc="XX123", duration=215, album_track_count=12
        )
        assert url is None and "número de faixas" in motivo

    async def test_isrc_com_duracao_e_contagem_certas_aceita(self):
        apple = self._Exato(
            [_faixa(album="Debut Album", trackCount=12, trackTimeMillis=215000)],
            "isrc",
        )
        url, _f, _m = await _buscar(
            apple, isrc="XX123", duration=215, album_track_count=12
        )
        assert url is not None


try:
    from PIL import Image, ImageDraw

    TEM_PILLOW = True
except ImportError:  # pragma: no cover - Pillow é extra opcional
    TEM_PILLOW = False


def _arte(seed):
    imagem = Image.new("RGB", (300, 300))
    d = ImageDraw.Draw(imagem)
    for y in range(300):
        d.line(
            [(0, y), (300, y)],
            fill=((seed * 37 + y) % 256, (seed * 91 + y // 2) % 256, seed * 13 % 256),
        )
    for i in range(5):
        x, y = (seed * (17 + i * 29)) % 220, (seed * (11 + i * 53)) % 220
        d.rectangle(
            [x, y, x + 70, y + 70],
            fill=((seed * 59 + i * 80) % 256, (seed * 23 + i * 40) % 256, i * 70 % 256),
        )
    buf = io.BytesIO()
    imagem.save(buf, "JPEG", quality=90)
    return buf.getvalue()


REF = "https://static.qobuz.com/images/covers/aa/bb/ref_600.jpg"


@pytest.mark.skipif(not TEM_PILLOW, reason="Pillow não instalado")
class TestImagem:
    @pytest.fixture(autouse=True)
    def _limpa_cache(self):
        from qobuz_dl import apple_certeza

        apple_certeza._cache_assinaturas.clear()

    async def test_mesma_arte_aceita_e_vale_como_prova(self):
        apple = _Apple([_faixa()], imagens={"qobuz": _arte(4), "mzstatic": _arte(4)})
        url, _f, _m = await _buscar(apple, reference_cover_url=REF)
        assert url is not None

    async def test_arte_diferente_veta_e_o_texto_perfeito_nao_salva(self):
        apple = _Apple([_faixa()], imagens={"qobuz": _arte(4), "mzstatic": _arte(11)})
        url, _f, motivo = await _buscar(apple, reference_cover_url=REF)
        assert url is None and "não é a mesma arte" in motivo

    async def test_imagem_nao_verificavel_e_sem_outra_prova_nao_troca(self):
        apple = _Apple([_faixa()])  # nenhuma imagem baixa (404)
        url, _f, motivo = await _buscar(apple, reference_cover_url=REF)
        assert url is None and "sem prova independente" in motivo

    async def test_imagem_nao_verificavel_mas_duracao_confere_troca(self):
        apple = _Apple([_faixa(trackTimeMillis=215000)])  # imagens 404
        url, _f, _m = await _buscar(apple, reference_cover_url=REF, duration=215)
        assert url is not None

    async def test_sem_pillow_cai_na_duracao(self, monkeypatch):
        from qobuz_dl import apple_certeza

        monkeypatch.setattr(apple_certeza, "_pillow", lambda: None)
        apple = _Apple([_faixa(trackTimeMillis=215000)])
        url, _f, _m = await _buscar(apple, reference_cover_url=REF, duration=215)
        assert url is not None


@pytest.mark.skipif(not TEM_PILLOW, reason="Pillow não instalado")
class TestDiarioDeErros:
    @pytest.fixture
    def diario(self, tmp_path, monkeypatch):
        from qobuz_dl import apple_certeza

        apple_certeza._cache_assinaturas.clear()
        arquivo = tmp_path / "erros.json"
        monkeypatch.setenv(memoria.ENV_ARQUIVO, str(arquivo))
        return arquivo

    async def test_veto_de_titulo_fica_anotado(self, diario):
        apple = _Apple([_faixa(faixa="Song Part 2")])
        await _buscar(apple, track_title="Song Part 1")
        linhas = memoria.listar()
        assert len(linhas) == 1
        assert linhas[0]["tipo"] == "identidade"
        assert "números diferentes" in linhas[0]["motivo"]
        assert "Song Part 1" in linhas[0]["pedido"]
        assert "Song Part 2" in linhas[0]["achado"]

    async def test_segunda_busca_pula_o_candidato_ja_recusado(self, diario):
        apple = _Apple([_faixa(faixa="Song Part 2")])
        await _buscar(apple, track_title="Song Part 1")
        # Nova sessão: o cache em memória do núcleo (>= 0.9.2) esvazia e
        # quem lembra da recusa é o diário em disco.
        limpar_cache_capa()
        url, _f, motivo = await _buscar(apple, track_title="Song Part 1")
        assert url is None and "já recusada antes" in motivo
        assert memoria.listar()[0]["vezes"] == 1  # pulou, não recontou

    async def test_veto_de_imagem_e_anotado_e_nao_baixa_a_imagem_de_novo(self, diario):
        apple = _Apple([_faixa()], imagens={"qobuz": _arte(4), "mzstatic": _arte(11)})
        await _buscar(apple, reference_cover_url=REF)
        e = memoria.listar()[0]
        assert e["tipo"] == "imagem" and "mesma arte" in e["motivo"]

        baixadas_antes = len(apple.chamadas)
        limpar_cache_capa()  # nova sessão (ver teste acima)
        url, _f, motivo = await _buscar(apple, reference_cover_url=REF)
        assert url is None and "já recusada antes" in motivo
        imagens_novas = [u for u in apple.chamadas[baixadas_antes:] if "300x300bb" in u]
        assert imagens_novas == []

    async def test_outro_pedido_nao_herda_a_recusa(self, diario):
        apple = _Apple([_faixa(faixa="Song Part 2")])
        await _buscar(apple, track_title="Song Part 1")
        # Outro pedido (faixa diferente) que a Apple responde corretamente
        url, _f, _m = await _buscar(
            _Apple([_faixa(faixa="Song Part 2")]), track_title="Song Part 2"
        )
        assert url is not None

    async def test_o_que_nao_e_erro_nao_e_anotado(self, diario):
        # recusado já pelas regras de texto (artista errado): não é erro novo
        apple = _Apple([_faixa(artista="Outro Artista Qualquer")])
        await _buscar(apple)
        assert memoria.listar() == []

    async def test_sem_prova_nao_e_anotado_como_erro(self, diario):
        apple = _Apple([_faixa()])
        await _buscar(apple, duration=215)  # Apple sem duração: só falta prova
        assert memoria.listar() == []

    async def test_modo_normal_nao_anota(self, diario, monkeypatch):
        monkeypatch.setenv("QOBUZ_DL_APPLE_COVER_MATCH", "normal")
        await _buscar(_Apple([_faixa(faixa="Song Part 2")]), track_title="Song Part 1")
        assert memoria.listar() == []
