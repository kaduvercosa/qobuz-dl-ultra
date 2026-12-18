"""Linhas largas demais não podem empurrar a borda da caixa para fora."""

import pytest

from qobuz_dl import ui

LONGA = "Um título MUITO longo de álbum — Deluxe Edition (Remastered 2024) feat. X"
CAMINHO = "/private/var/mobile/Containers/Shared/AppGroup/ABCDEF123456/Music/01.flac"
CJK = "日本語のとても長いアルバムタイトル 宇多田ヒカル 🎵 テスト"


@pytest.fixture(params=[32, 40, 60, 90])
def colunas(request, monkeypatch):
    monkeypatch.setattr(ui.estado, "color_enabled", False)
    monkeypatch.setattr(ui, "raw_width", lambda *a, **k: request.param)
    return request.param


def test_todas_as_linhas_tem_a_largura_da_caixa(colunas):
    total = ui.box_width()
    linhas = ui.box("TÍTULO", [LONGA, CAMINHO, CJK, "curta"])
    assert {ui._cell_width(x) for x in linhas} == {total}


def test_nada_estoura_a_tela(colunas):
    linhas = ui.box("T", [LONGA, CAMINHO, CJK])
    assert all(ui._cell_width(x) <= colunas for x in linhas)


def test_linha_que_cabe_nao_muda(colunas):
    total = ui.box_width()
    inner = total - 4
    texto = "x" * inner
    linhas = ui.box("T", [texto])
    assert linhas[1].count(texto) == 1
    assert len(linhas) == 3  # topo, 1 linha, base


def test_texto_nao_se_perde_ao_quebrar(colunas):
    linhas = ui.box("T", [CAMINHO])
    miolo = "".join(x[2:-2].strip() for x in linhas[1:-1])
    assert miolo == CAMINHO
