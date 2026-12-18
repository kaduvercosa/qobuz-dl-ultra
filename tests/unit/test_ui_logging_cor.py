"""Avisos e erros do `logging` saem coloridos pelo nível (amarelo/vermelho)."""

import logging

import pytest

from qobuz_dl import ui

# No pytest a cor nasce desligada (conftest) e as constantes de qobuz_dl.color
# ficam vazias; usar elas aqui daria teste verde sem provar nada. Por isso os
# testes trocam por códigos ANSI explícitos.
AMARELO = "\x1b[33m"
VERMELHO = "\x1b[31m"
FIM = "\x1b[0m"


@pytest.fixture
def saida(monkeypatch):
    linhas = []
    monkeypatch.setattr(ui, "_write_locked", lambda text, end: linhas.append(str(text)))
    return linhas


@pytest.fixture
def com_cor(monkeypatch):
    monkeypatch.setattr(ui.estado, "color_enabled", True)
    monkeypatch.setattr(ui.estado, "quiet", False)
    monkeypatch.setattr(ui, "WARNING", AMARELO)
    monkeypatch.setattr(ui, "ERROR", VERMELHO)
    monkeypatch.setattr(ui, "RESET", FIM)


def _registro(nivel, msg="mensagem"):
    return logging.LogRecord("t", nivel, __file__, 1, msg, None, None)


def test_aviso_sai_amarelo(com_cor, saida):
    ui.TqdmLoggingHandler().emit(_registro(logging.WARNING, "cuidado"))
    assert saida == [f"{AMARELO}cuidado{FIM}"]


def test_erro_sai_vermelho(com_cor, saida):
    ui.TqdmLoggingHandler().emit(_registro(logging.ERROR, "falhou"))
    assert saida == [f"{VERMELHO}falhou{FIM}"]


def test_info_continua_sem_cor(com_cor, saida):
    ui.TqdmLoggingHandler().emit(_registro(logging.INFO, "ok"))
    assert saida == ["ok"]


def test_mensagem_ja_colorida_nao_dobra(com_cor, saida):
    texto = f"{VERMELHO}[!] ja tem cor{FIM}"
    ui.TqdmLoggingHandler().emit(_registro(logging.ERROR, texto))
    assert saida == [texto]


def test_multilinha_colore_cada_linha(com_cor, saida):
    ui.TqdmLoggingHandler().emit(_registro(logging.ERROR, "a\nb"))
    assert saida == [f"{VERMELHO}a{FIM}\n{VERMELHO}b{FIM}"]


def test_sem_cor_nao_muda_nada(monkeypatch, saida):
    monkeypatch.setattr(ui.estado, "color_enabled", False)
    ui.TqdmLoggingHandler().emit(_registro(logging.WARNING, "cuidado"))
    assert saida == ["cuidado"]
