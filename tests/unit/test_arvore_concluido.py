"""Árvore de detalhes sob "Concluído" no modo paralelo (larga e celular)."""

import re

import pytest

from qobuz_dl import ui

pytestmark = pytest.mark.unit

_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _estado(audio=None, lyrics=None):
    return {
        "parallel": True,
        "audio": audio
        if audio is not None
        else ui.join_meta("44.8 MB", "7.3 s", "6.1 MB/s", "4 conexões"),
        "lyrics": lyrics
        if lyrics is not None
        else [
            "letras: "
            + ui.join_meta("BILINGUAL", "sincronizadas", "só no metadata", "via Qobuz")
        ],
        "existing": False,
        "aberto": False,
        "erro": False,
    }


@pytest.fixture
def bloco(monkeypatch):
    def _bloco(colunas, estado=None, idx="08/14"):
        monkeypatch.setattr(ui, "raw_width", lambda: colunas)
        token = ui._track_index.set(idx)
        try:
            linhas = ui._linhas_do_bloco("My Kink Is Karma", estado or _estado())
        finally:
            ui._track_index.reset(token)
        return [_ANSI.sub("", linha) for linha in linhas]

    return _bloco


def test_tela_larga_tem_arvore_com_rotulos(bloco):
    linhas = bloco(100)
    assert (
        linhas[0].startswith("[08/14] ") and "Concluído: My Kink Is Karma" in linhas[0]
    )
    esperado = [
        ("├─", "Arquivo", "44.8 MB · 7.3 s · 6.1 MB/s"),
        ("├─", "Origem", "via Qobuz · 4 conexões"),
        ("└─", "Letras", "BILINGUAL · sincronizadas · só no metadata"),
    ]
    assert len(linhas) == 4
    for linha, (ramo, rotulo, texto) in zip(linhas[1:], esperado):
        assert linha.split() == [ramo, rotulo, *texto.split()]


def test_filhos_ficam_sob_o_texto_do_concluido(bloco):
    linhas = bloco(100)
    coluna_titulo = linhas[0].index("Concluído")
    for linha in linhas[1:]:
        assert linha.index("├─" if "├─" in linha else "└─") == coluna_titulo


def test_celular_sem_rotulos_e_quebra_por_metrica(bloco):
    linhas = bloco(40)
    assert [linha.strip() for linha in linhas[1:]] == [
        "├─ 44.8 MB · 7.3 s · 6.1 MB/s",
        "├─ via Qobuz · 4 conexões",
        "└─ BILINGUAL · sincronizadas",
        "só no metadata",
    ]
    assert all("Arquivo" not in linha for linha in linhas)
    # a continuação não começa com o separador e fica sob o texto do ramo
    assert not linhas[-1].strip().startswith("\u00b7")


def test_sem_letras_so_arquivo_e_origem_e_o_ultimo_ramo_fecha(bloco):
    linhas = bloco(100, _estado(lyrics=[]))
    assert len(linhas) == 3
    assert "├─" in linhas[1] and "└─" in linhas[2] and "Origem" in linhas[2]


def test_sem_detalhes_so_a_linha_concluido(bloco):
    linhas = bloco(100, _estado(audio="", lyrics=[]))
    assert len(linhas) == 1 and "Concluído:" in linhas[0]


def test_nota_de_letras_sem_prefixo_entra_em_letras(bloco):
    linhas = bloco(
        100, _estado(lyrics=["letras: sincronizadas · via LRCLIB", "tradução pt"])
    )
    texto = "\n".join(linhas)
    assert "via LRCLIB" in next(ln for ln in linhas if "Origem" in ln)
    assert "sincronizadas · tradução pt" in next(ln for ln in linhas if "Letras" in ln)
    assert "letras:" not in texto


def test_cada_faixa_sai_numa_unica_escrita(monkeypatch):
    escritas = []
    monkeypatch.setattr(ui, "emit", lambda texto="", end="\n": escritas.append(texto))
    monkeypatch.setattr(ui, "raw_width", lambda: 100)
    token = ui._track_index.set("08/14")
    try:
        ui._emit_bloco_concluido("Faixa", _estado())
    finally:
        ui._track_index.reset(token)
    assert len(escritas) == 1
    assert escritas[0].count("\n") == 3


def test_finish_track_view_sequencial_continua_sem_detalhes(monkeypatch):
    emitidas = []
    monkeypatch.setattr(
        ui, "_emit_kind", lambda kind, msg: emitidas.append((kind, msg))
    )
    token = ui.begin_track_view(parallel=False)
    try:
        ui.finish_track_view("Faixa", True)
    finally:
        ui.end_track_view(token)
    # Coerência #137: Concluído sem Baixando anterior sintetiza a
    # largada antes -- nunca Concluído antes do Baixando.
    assert [kind for kind, _msg in emitidas] == ["progress", "done"]
    assert "Baixando: Faixa" in emitidas[0][1]
    assert "Concluído: Faixa" in emitidas[1][1]
    assert ui._TAIL_MARK not in emitidas[1][1]


@pytest.mark.parametrize("colunas", [79, 60, 48, 40, 37])
def test_arvore_cabe_na_tela_sem_ramo_capa(bloco, colunas):
    """Referência de tela estreita: nenhuma linha passa da largura e a
    árvore não tem ramo Capa (origem da capa vai no COMMENT)."""
    linhas = bloco(colunas)
    assert linhas
    assert all(ui._cell_width(linha) <= colunas for linha in linhas)
    assert all("Capa" not in linha for linha in linhas)
