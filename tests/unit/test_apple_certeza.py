"""Prova de identidade da capa Apple (apple_certeza.py): regras puras e imagem."""

import io

import pytest

from qobuz_dl import apple_certeza as certeza
from qobuz_dl.apple_cover import faixas_equivalentes, numeros_do_titulo

pytestmark = pytest.mark.unit


class TestNumerosDoTitulo:
    @pytest.mark.parametrize(
        "titulo,esperado",
        [
            ("Song", ()),
            ("Song Part 1", ("1",)),
            ("Song Pt. 2", ("2",)),
            ("Greatest Hits Vol. 1", ("1",)),
            ("Song Part II", ("2",)),
            ("Song Part Two", ("2",)),
            ("Hotel (2013 Remaster)", ("2013",)),
            ("Hotel (Remastered 2013)", ("2013",)),
            ("Interlude 01", ("1",)),
            ("Song (feat. Artista)", ()),
        ],
    )
    def test_extrai(self, titulo, esperado):
        assert numeros_do_titulo(titulo) == esperado

    def test_ordem_nao_importa(self):
        assert numeros_do_titulo("2 Chainz Part 1") == numeros_do_titulo(
            "Part 1 2 Chainz"
        )


class TestFaixasEquivalentesComNumeros:
    """O bug: 'Part 1' e 'Part 2' têm 94% de semelhança e contavam como a mesma."""

    @pytest.mark.parametrize(
        "a,b",
        [
            ("Song Title Part 1", "Song Title Part 2"),
            ("Interlude 1", "Interlude 2"),
            ("Hotel (2013 Remaster)", "Hotel (2019 Remaster)"),
        ],
    )
    def test_numero_diferente_nao_e_a_mesma_faixa(self, a, b):
        assert faixas_equivalentes(a, b) is False

    def test_mesmo_numero_continua_equivalente(self):
        assert faixas_equivalentes("Song Part 1", "Song Part 1 (Explicit)") is True


class TestVetoTitulo:
    @pytest.mark.parametrize(
        "pedido,candidato",
        [
            ("Song Part 1", "Song Part 2"),
            ("Hotel (2013 Remaster)", "Hotel (2019 Remaster)"),
            ("Hello", "Hello (Spanish Version)"),
            ("Song", "Song - Radio Edit"),
            ("Song (Mono)", "Song"),
            ("Song", "Song (Sped Up)"),
            ("Song", "Song [Piano Version]"),
        ],
    )
    def test_versoes_diferentes_sao_vetadas(self, pedido, candidato):
        assert certeza.veto_titulo(pedido, candidato) is not None

    @pytest.mark.parametrize(
        "pedido,candidato",
        [
            ("Song", "Song"),
            ("Song", "Song (feat. Outro)"),
            ("Song", "Song (Explicit)"),
            ("Song", "Song (Album Version)"),
            ("Song (Radio Edit)", "Song - Radio Edit"),
            ("Hotel (Remastered 2013)", "Hotel (2013 Remaster)"),
            ("Song", 'Song (From "O Filme")'),
            ("Hello (Ao Vivo)", "Hello (Live)"),
        ],
    )
    def test_mesma_versao_passa(self, pedido, candidato):
        assert certeza.veto_titulo(pedido, candidato) is None

    def test_remaster_no_album_vale_para_a_faixa(self):
        assert (
            certeza.veto_titulo(
                "Song", "Song (Remastered)", "Album (Remastered)", "Album"
            )
            is None
        )

    def test_remaster_so_de_um_lado_veta(self):
        assert (
            certeza.veto_titulo("Song", "Song", "Album (Remastered)", "Album")
            is not None
        )

    def test_edicao_do_album_fica_para_edicao_album(self):
        assert (
            certeza.veto_titulo("Rare (Deluxe - Explicit) (Deluxe)", "Rare (Deluxe)")
            is None
        )


class TestVetoArtista:
    """A Qobuz separa por vírgula; a Apple usa "&" antes do último."""

    @pytest.mark.parametrize(
        "qobuz,apple",
        [
            ("Artista 1, Artista 2", "Artista 1 & Artista 2"),
            ("Artista 1, Artista 2, Artista 3", "Artista 1, Artista 2 & Artista 3"),
            ("Artista 1, Artista 2, Artista 3", "Artista 3, Artista 1 & Artista 2"),
            ("Artista 1", "Artista 1"),
            ("JÃO", "Jão"),
            ("Earth, Wind & Fire", "Earth, Wind & Fire"),
            ("Tyler, The Creator, Kali Uchis", "Tyler, The Creator & Kali Uchis"),
            # a Qobuz guarda só o principal; a Apple lista os colaboradores
            ("Cardi B", "Cardi B & Bruno Mars"),
        ],
    )
    def test_mesmos_artistas_passam(self, qobuz, apple):
        assert certeza.veto_artista(qobuz, apple) is None

    @pytest.mark.parametrize(
        "qobuz,apple",
        [
            ("Artista 1, Artista 2", "Artista 1"),
            ("Artista 1, Artista 2", "Artista 1 & Artista 3"),
            ("Artista 1, Artista 2, Artista 3", "Artista 1 & Artista 2"),
            ("Artista 1, Artista 2", "Artista 1, Artista 2 & Artista 3"),
            ("Artista 1", "Artista 2 & Artista 3"),
            ("Pink", "Pink Floyd"),
        ],
    )
    def test_conjunto_diferente_e_vetado(self, qobuz, apple):
        assert certeza.veto_artista(qobuz, apple) is not None

    def test_sem_artista_nao_veta(self):
        assert certeza.veto_artista("", "Artista 1") is None
        assert certeza.veto_artista("Artista 1", "") is None

    def test_o_comparador_antigo_deixava_passar(self):
        # Documenta o buraco: score_artista dá 1.00 para o conjunto errado.
        from qobuz_dl.apple_cover import score_artista

        assert score_artista("Artista 1, Artista 2", "Artista 1") == 1.0
        assert certeza.veto_artista("Artista 1, Artista 2", "Artista 1")


class TestDuracaoPosicaoContagem:
    def test_duracao(self):
        assert certeza.duracao_confere(215, 216000) is True
        assert certeza.duracao_confere(215, 217500) is True
        assert certeza.duracao_confere(215, 218500) is False  # 3,5 s: passa de 3 s
        assert certeza.duracao_confere(None, 215000) is None
        assert certeza.duracao_confere(215, None) is None
        assert certeza.duracao_confere(0, 215000) is None

    def test_duracao_no_limite(self):
        assert certeza.duracao_confere(100, 103000) is True
        assert certeza.duracao_confere(100, 103001) is False

    def test_contagem(self):
        assert certeza.contagem_confere(12, 12) is True
        assert certeza.contagem_confere(12, 15) is False
        assert certeza.contagem_confere(None, 15) is None
        assert certeza.contagem_confere(12, 0) is None

    def test_posicao_disco_unico(self):
        assert certeza.posicao_confere(5, 1, 5, 1) is True
        assert certeza.posicao_confere(5, 1, 7, 1) is False
        assert certeza.posicao_confere(5, None, 5, None) is True
        assert certeza.posicao_confere(None, 1, 5, 1) is None

    def test_posicao_multidisco(self):
        assert certeza.posicao_confere(3, 2, 3, 2) is True
        assert certeza.posicao_confere(3, 2, 3, 1) is False
        # Apple sem disco e Qobuz no disco 2: numeração por disco x contínua
        assert certeza.posicao_confere(3, 2, 13, None) is None


class TestModo:
    def test_padrao_e_estrito(self, monkeypatch):
        monkeypatch.delenv(certeza.ENV_MODO, raising=False)
        assert certeza.modo() == certeza.MODO_ESTRITO
        assert certeza.estrito_ativo() is True

    @pytest.mark.parametrize("valor", ["normal", "OFF", "0", "não"])
    def test_normal(self, monkeypatch, valor):
        monkeypatch.setenv(certeza.ENV_MODO, valor)
        assert certeza.modo() == certeza.MODO_NORMAL
        assert certeza.estrito_ativo() is False

    def test_parametro_explicito_vence_o_ambiente(self, monkeypatch):
        monkeypatch.setenv(certeza.ENV_MODO, "normal")
        assert certeza.estrito_ativo(True) is True
        monkeypatch.delenv(certeza.ENV_MODO)
        assert certeza.estrito_ativo(False) is False


class TestUrlsPequenas:
    def test_qobuz(self):
        url = "https://static.qobuz.com/images/covers/ab/cd/xyz_600.jpg"
        assert certeza.url_pequena_qobuz(url).endswith("xyz_300.jpg")

    def test_apple(self):
        url = "https://is1.mzstatic.com/image/thumb/x/10000x10000bb.jpg"
        assert certeza.url_pequena_apple(url).endswith("300x300bb.jpg")


# ---------------------------------------------------------------------------
# Imagem (precisa do Pillow, extra opcional)
# ---------------------------------------------------------------------------

try:
    import PIL.Image  # noqa: F401

    TEM_PILLOW = True
except ImportError:  # pragma: no cover - Pillow é extra opcional
    TEM_PILLOW = False

precisa_pillow = pytest.mark.skipif(not TEM_PILLOW, reason="Pillow não instalado")


def _arte(seed: int, tamanho: int = 300):
    """Imagem sintética com estrutura (não ruído): blocos e um gradiente.

    Desenhada sempre em 300 px e depois redimensionada: a MESMA arte em outro
    tamanho, como a Qobuz (600) e a Apple (qualquer tamanho).
    """
    from PIL import Image, ImageDraw

    base, tamanho_final = 300, tamanho
    tamanho = base
    imagem = Image.new("RGB", (tamanho, tamanho))
    desenho = ImageDraw.Draw(imagem)
    for y in range(tamanho):
        desenho.line(
            [(0, y), (tamanho, y)],
            fill=((seed * 37 + y) % 256, (seed * 91 + y // 2) % 256, (seed * 13) % 256),
        )
    for i in range(5):
        x = (seed * (17 + i * 29)) % (tamanho - 80)
        y = (seed * (11 + i * 53)) % (tamanho - 80)
        desenho.rectangle(
            [x, y, x + 70, y + 70],
            fill=(
                (seed * 59 + i * 80) % 256,
                (seed * 23 + i * 40) % 256,
                (i * 70) % 256,
            ),
        )
    if tamanho_final != base:
        imagem = imagem.resize((tamanho_final, tamanho_final))
    return imagem


def _bytes(imagem, formato="JPEG", qualidade=85) -> bytes:
    buf = io.BytesIO()
    imagem.save(buf, formato, quality=qualidade)
    return buf.getvalue()


@precisa_pillow
class TestAssinaturaDeImagem:
    def test_mesma_arte_em_outro_tamanho_e_compressao(self):
        a = certeza.assinatura_imagem(_bytes(_arte(3, 600), qualidade=95))
        b = certeza.assinatura_imagem(_bytes(_arte(3, 300), qualidade=60))
        igual, distancia, _cor = certeza.mesma_arte(a, b)
        assert igual is True and distancia <= certeza.IMAGEM_DISTANCIA_HASH_MAX

    def test_arte_diferente(self):
        a = certeza.assinatura_imagem(_bytes(_arte(3)))
        b = certeza.assinatura_imagem(_bytes(_arte(8)))
        assert certeza.mesma_arte(a, b)[0] is False

    def test_mesma_composicao_com_paleta_diferente_e_recusada(self):
        from PIL import ImageOps

        original = _arte(5)
        invertida = ImageOps.invert(original)
        a = certeza.assinatura_imagem(_bytes(original))
        b = certeza.assinatura_imagem(_bytes(invertida))
        assert certeza.mesma_arte(a, b)[0] is False

    def test_lixo_nao_levanta(self):
        assert certeza.assinatura_imagem(b"isto nao e uma imagem") is None
        assert certeza.assinatura_imagem(b"") is None


class _Resp:
    def __init__(self, conteudo=b"", status=200):
        self.content, self.status_code = conteudo, status


class _ClienteImagens:
    def __init__(self, por_trecho):
        self.por_trecho = por_trecho
        self.baixados = []

    async def get(self, url, **kw):
        self.baixados.append(url)
        for trecho, resposta in self.por_trecho.items():
            if trecho in url:
                return resposta
        return _Resp(b"", 404)


@pytest.fixture(autouse=True)
def _cache_limpo():
    certeza._cache_assinaturas.clear()
    yield
    certeza._cache_assinaturas.clear()


@precisa_pillow
class TestCompararImagens:
    REF = "https://static.qobuz.com/images/covers/aa/bb/ref_600.jpg"
    APPLE = "https://is1.mzstatic.com/image/thumb/x/10000x10000bb.jpg"

    async def test_mesma_arte(self):
        cliente = _ClienteImagens(
            {
                "qobuz": _Resp(_bytes(_arte(2, 300))),
                "mzstatic": _Resp(_bytes(_arte(2, 500), qualidade=70)),
            }
        )
        igual, detalhe = await certeza.comparar_imagens(cliente, self.REF, self.APPLE)
        assert igual is True and "hash" in detalhe
        # baixou as versões pequenas, não as gigantes
        assert any("_300." in u for u in cliente.baixados)
        assert any("300x300bb" in u for u in cliente.baixados)

    async def test_arte_diferente(self):
        cliente = _ClienteImagens(
            {
                "qobuz": _Resp(_bytes(_arte(2))),
                "mzstatic": _Resp(_bytes(_arte(9))),
            }
        )
        igual, _ = await certeza.comparar_imagens(cliente, self.REF, self.APPLE)
        assert igual is False

    async def test_download_falhou_nao_veta(self):
        cliente = _ClienteImagens({"qobuz": _Resp(_bytes(_arte(2)))})  # Apple: 404
        igual, detalhe = await certeza.comparar_imagens(cliente, self.REF, self.APPLE)
        assert igual is None and "não pôde" in detalhe

    async def test_imagem_enorme_e_ignorada(self):
        grande = _Resp(b"x" * (certeza._IMAGEM_BYTES_MAX + 1))
        cliente = _ClienteImagens({"qobuz": grande, "mzstatic": grande})
        igual, _ = await certeza.comparar_imagens(cliente, self.REF, self.APPLE)
        assert igual is None

    async def test_referencia_fica_em_cache(self):
        cliente = _ClienteImagens(
            {
                "qobuz": _Resp(_bytes(_arte(2))),
                "mzstatic": _Resp(_bytes(_arte(2))),
            }
        )
        await certeza.comparar_imagens(cliente, self.REF, self.APPLE)
        await certeza.comparar_imagens(cliente, self.REF, self.APPLE)
        assert sum("_300." in u for u in cliente.baixados) == 1

    async def test_sem_pillow_nao_veta(self, monkeypatch):
        monkeypatch.setattr(certeza, "_pillow", lambda: None)
        igual, detalhe = await certeza.comparar_imagens(
            _ClienteImagens({}), self.REF, self.APPLE
        )
        assert igual is None and "Pillow" in detalhe
