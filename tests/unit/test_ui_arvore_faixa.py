"""Arvore da faixa: UM so' └─ por faixa, sempre na ultima linha, em modo
sequencial e paralelo, para qualquer tipo de mensagem de letra."""

import pytest

from qobuz_dl import ui

pytestmark = pytest.mark.unit

TIT = "Essa Confusao"


@pytest.fixture(autouse=True)
def tela(monkeypatch):
    saida = []
    monkeypatch.setattr(ui, "_write_locked", lambda t, end: saida.append(str(t)))
    monkeypatch.setenv("COLUMNS", "100")
    ui.redefinir_estado()
    ui.configure(color=False, unicode=True)
    tok = ui.set_track_index("01/15")
    yield saida
    ui.reset_track_index(tok)
    ui.redefinir_estado()


def _letra(kind, rotulo, detalhe="", ident="[01/15] " + TIT):
    msg = ui.tail(f" {ui.tree_last()} {rotulo} {ident}", detalhe)
    return kind, msg


def _imprimir(linhas):
    for ln in linhas:
        ui.emit(ln)


def _faixa(parallel, eventos, success=True):
    tok = ui.begin_track_view(parallel, titulo=TIT)
    try:
        # Fluxo real: Baixando sai na largada, antes dos ramos.
        ui.progress("Em Progresso: " + TIT)
        _imprimir(ui.tagged_lines("search", "Procurando letras: " + TIT))
        ui.done(ui.tail("Audio", "57.4 MB " + "\u00b7" + " 3.7 s"))
        for kind, msg in eventos:
            _imprimir(ui.tagged_lines(kind, msg))
        ui.finish_track_view(TIT, success)
    finally:
        ui.end_track_view(tok)


def _texto(saida):
    return "\n".join(saida)


CASOS = {
    "gravada": [_letra("ok", "Letras:", "sincronizadas \u00b7 via Qobuz")],
    "parcial": [_letra("lyrics", "Letras:", "so em .lrc \u00b7 via LRCLIB")],
    "nao_achou": [_letra("warn", "Nenhuma letra encontrada:")],
    "nao_achou_limite": [
        _letra("warn", "Nenhuma letra encontrada:", "limite de requisicoes em LRCLIB")
    ],
    "falha_gravar": [_letra("error", "Falha ao gravar letras:", "via Qobuz")],
    "erro_busca": [_letra("error", "Erro na pesquisa de letras:", "boom")],
}


@pytest.mark.parametrize("nome", CASOS)
def test_sequencial_um_so_fechamento_na_ultima_linha(tela, nome):
    _faixa(False, CASOS[nome])
    linhas = [ln for ln in tela if ln.strip()]
    fim = ui.tree_last()
    assert sum(fim in ln for ln in linhas) == 1
    assert "Baixando" in linhas[0]
    assert fim in linhas[-1] and "Conclu" in linhas[-1]
    assert all(ui.tree_mid() in ln for ln in linhas[1:-1])


@pytest.mark.parametrize("nome", CASOS)
def test_paralelo_bloco_unico_com_um_fechamento(tela, nome):
    _faixa(True, CASOS[nome])
    # Baixando na largada (flush imediato) + bloco de fechamento
    # numa escrita só, sem segurar nem ordenar entre faixas.
    assert len(tela) == 2
    assert "Baixando" in tela[0]
    linhas = tela[1].splitlines()
    fim = ui.tree_last()
    assert "Conclu" in linhas[0]
    # o ultimo ramo do bloco e' o unico └─ alem do titulo "Concluido"
    ramos = [ln for ln in linhas[1:] if fim in ln or ui.tree_mid() in ln]
    assert fim in ramos[-1]
    assert all(ui.tree_mid() in ln for ln in ramos[:-1])


def test_paralelo_nenhuma_letra_aparece_no_bloco(tela):
    _faixa(True, CASOS["nao_achou_limite"])
    txt = _texto(tela)
    assert "nenhuma letra encontrada" in txt
    assert "limite de requisicoes em LRCLIB" in txt


def test_paralelo_erro_sai_mesmo_em_quiet(tela):
    ui.configure(quiet=True)
    _faixa(True, CASOS["erro_busca"])
    assert "erro na pesquisa de letras" in _texto(tela)


def test_paralelo_sem_erro_respeita_quiet(tela):
    ui.configure(quiet=True)
    _faixa(True, CASOS["gravada"])
    assert tela == []


def test_sequencial_sem_conclusao_fecha_o_ramo_aberto(tela):
    _faixa(False, CASOS["nao_achou"], success=False)
    linhas = [ln for ln in tela if ln.strip()]
    assert "Nao concluida" in linhas[-1] or "Não concluída" in linhas[-1]
    assert ui.tree_last() in linhas[-1]
    assert sum(ui.tree_last() in ln for ln in linhas) == 1


def test_sequencial_sem_conclusao_e_sem_ramo_nao_imprime(tela):
    tok = ui.begin_track_view(False)
    try:
        ui.finish_track_view(TIT, False)
    finally:
        ui.end_track_view(tok)
    assert tela == []


def test_paralelo_sem_conclusao_mostra_notas_de_letra(tela):
    _faixa(True, CASOS["nao_achou"], success=False)
    txt = _texto(tela)
    assert "nenhuma letra encontrada" in txt and "Não concluída" in txt


def test_fechar_arvore_pode_ser_desligado(tela, monkeypatch):
    monkeypatch.setattr(ui, "FECHAR_ARVORE_SEM_CONCLUSAO", False)
    _faixa(False, CASOS["nao_achou"], success=False)
    assert not any("Não concluída" in ln for ln in tela)


def test_faixa_existente_continua_silenciosa(tela):
    tok = ui.begin_track_view(False)
    try:
        ui.skip("Faixa ja existe")
        n = len(tela)
        ui.finish_track_view(TIT, True)
        assert len(tela) == n
    finally:
        ui.end_track_view(tok)


def test_fora_de_faixa_nada_muda():
    linhas = ui.tagged_lines(
        "warn", " " + ui.tree_last() + " Nenhuma letra encontrada: X"
    )
    assert ui.tree_last() in linhas[0] and ui.tree_mid() not in linhas[0]


def test_ascii_sem_unicode(tela):
    ui.configure(unicode=False)
    _faixa(False, CASOS["nao_achou"])
    linhas = [ln for ln in tela if ln.strip()]
    assert sum("`-" in ln for ln in linhas) == 1 and "`-" in linhas[-1]
