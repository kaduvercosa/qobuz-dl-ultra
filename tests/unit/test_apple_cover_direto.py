"""`apple_cover.py` testado direto (os outros testes entram pelo re-export de `utils`).

A busca de capa Apple/iTunes decide se uma capa é a MESMA do lançamento; capa
errada é pior que nenhuma. Estes testes travam as peças puras dessa decisão e o
contrato de que `utils` continua reexportando tudo (o `tags` e o `downloader`
importam daí, e há testes que trocam `qobuz_dl.utils.get_apple_hq_cover`).
"""

import inspect
import urllib

import pytest

from qobuz_dl import apple_cover, utils

pytestmark = pytest.mark.unit


def _publicos():
    # A implementação mora no ultra-core (lote 5); apple_cover é o shim que
    # reexporta + injeta o vocabulário do Qobuz. Público = função do shim ou
    # do módulo do núcleo reexportada por ele.
    return [
        (nome, obj)
        for nome, obj in vars(apple_cover).items()
        if not nome.startswith("_")
        and callable(obj)
        and getattr(obj, "__module__", None)
        in (apple_cover.__name__, "ultra_core.apple.capa")
    ]


def test_utils_reexporta_exatamente_os_mesmos_objetos():
    funcoes = _publicos()
    assert len(funcoes) >= 12  # se alguém renomear o módulo inteiro, o teste avisa
    for nome, obj in funcoes:
        assert getattr(utils, nome, None) is obj, f"utils.{nome} não é o do apple_cover"


def test_busca_e_assincrona():
    assert inspect.iscoroutinefunction(apple_cover.get_apple_hq_cover)


def test_shim_expoe_urllib_da_stdlib_sem_depender_do_nucleo():
    # Regressão ultra-core 0.9.2: o núcleo removeu `urllib` de
    # `ultra_core.apple.capa` e o shim o reexportava de lá, quebrando a
    # importação do programa inteiro. O nome continua exposto, vindo da
    # biblioteca padrão (vale também com o núcleo 0.9.1).
    assert apple_cover.urllib is urllib


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("Creep (Remastered 2009) [feat. X]", "creep"),
        ("Beyoncé – LEMONADE", "beyonce lemonade"),
        ("  ", ""),
    ],
)
def test_extrair_essencia_tira_acento_parenteses_e_caixa(texto, esperado):
    assert apple_cover.extrair_essencia(texto) == esperado


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("Hello - Single", "single"),
        ("Hello - EP", "full"),  # EP conta como lançamento completo
        ("Hello", "full"),
        ("", "full"),
        (None, "full"),
    ],
)
def test_apple_release_kind(texto, esperado):
    assert apple_cover.apple_release_kind(texto) == esperado


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("Sigur Rós  -  Ágætis byrjun", "Sigur Rós - Ágætis byrjun"),
        ("Album (Deluxe) [Remaster]", "Album"),
        ('"Aspas" no meio', "Aspas no meio"),
        ("", ""),
        (None, ""),
    ],
)
def test_termo_de_busca_limpa_sem_perder_acentos(texto, esperado):
    assert apple_cover.termo_de_busca(texto) == esperado


def test_edicao_do_album_distingue_deluxe_de_padrao():
    assert apple_cover.edicao_album("Abbey Road") == frozenset()
    assert apple_cover.edicao_album("Abbey Road (Deluxe Edition)") == {"deluxe"}
    assert apple_cover.edicao_album("Thriller 25th Anniversary Edition") == {
        "anniversary"
    }


def test_titulo_de_album_ignora_explicit_e_parenteses_repetidos():
    assert (
        apple_cover.titulo_album_comparavel("Rare (Deluxe - Explicit) (Deluxe)")
        == "rare (deluxe)"
    )


def test_album_titulo_completo_junta_versao():
    assert (
        apple_cover.album_titulo_completo(
            {"title": "Abbey Road", "version": "Remastered"}
        )
        == "Abbey Road (Remastered)"
    )
    assert apple_cover.album_titulo_completo({"title": "Abbey Road"}) == "Abbey Road"


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("Song (Live at Wembley)", {"live"}),
        ("Song (Acoustic Version)", {"acoustic"}),
        ("Song (Demo)", {"demo"}),
        ("Song (Instrumental)", {"instrumental"}),
        ("Song (Club Remix)", {"remix"}),
        ("Song", set()),
    ],
)
def test_marcadores_de_versao(texto, esperado):
    assert apple_cover.marcadores_versao(texto) == esperado


def test_faixas_equivalentes_exige_a_mesma_versao():
    f = apple_cover.faixas_equivalentes
    assert f("Creep", "Creep")
    assert not f("Creep (Live)", "Creep")  # ao vivo não é a gravação de estúdio
    assert not f("Song (Acoustic)", "Song")
    assert not f("Creep", "Karma Police")


def test_contar_faixas_em_comum_ignora_caixa():
    contar = apple_cover.contar_faixas_em_comum
    assert (
        contar(
            ["Creep", "Karma Police", "No Surprises"],
            ["creep", "No Surprises", "Airbag"],
        )
        == 2
    )
    assert contar([], ["x"]) == 0


def test_artista_colaboracao_conta_como_o_mesmo():
    s = apple_cover.score_artista
    assert s("Cardi B", "Cardi B & Bruno Mars") == 1.0  # a Qobuz guarda só o principal
    assert s("Radiohead", "radiohead") == 1.0
    assert s("Tyler, The Creator", "Tyler, The Creator") == 1.0
    assert s("Cardi B", "Radiohead") < 0.6  # artista errado não passa
    assert s("", "Qualquer") == 1.0  # sem artista pedido, não há o que comparar


@pytest.mark.parametrize(
    ("pedidas", "em_comum", "na_apple", "esperado"),
    [
        (10, 10, 10, True),
        (10, 9, 10, True),  # tolerância de 1 faixa por título diferente
        (10, 3, 40, False),  # outra edição, muito maior
        (16, 12, 16, False),  # 12 de 16 já é outra edição (deluxe x padrão)
        (3, 3, 4, False),  # até 3 faixas: sem tolerância
        (0, 0, 0, False),
    ],
)
def test_faixas_mesma_lista(pedidas, em_comum, na_apple, esperado):
    assert apple_cover.faixas_mesma_lista(pedidas, em_comum, na_apple) is esperado
