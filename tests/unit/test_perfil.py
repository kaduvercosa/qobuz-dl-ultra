"""`perfil.py`: perfis de conta (--perfil NOME): pastas, keyring e validação."""

import os

import pytest

from qobuz_dl import perfil
from qobuz_dl.utils import get_config_paths

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _sem_perfil(monkeypatch):
    # `perfil.preparar` grava em os.environ direto. O setenv+delenv faz o
    # monkeypatch lembrar que a variável NÃO existia e desfazer o que vazar
    # (só delenv(raising=False) não registra nada quando ela já está ausente).
    monkeypatch.setenv(perfil.ENV, "x")
    monkeypatch.delenv(perfil.ENV)


@pytest.mark.parametrize("nome", ["casa", "trabalho-2", "a.b_c", "X", "1", "a" * 32])
def test_nomes_validos(nome):
    assert perfil.validar(nome) == nome


@pytest.mark.parametrize("nome", [None, "", "  ", "padrao", "padrão", "DEFAULT"])
def test_nomes_que_significam_padrao(nome):
    assert perfil.validar(nome) is None


@pytest.mark.parametrize(
    "nome",
    [
        "..",
        ".oculto",
        "a/b",
        "a\\b",
        "-x",
        "_x",
        "a b",
        "a" * 33,
        "con",
        "nul.txt",
        "x.",
    ],
)
def test_nomes_invalidos(nome):
    with pytest.raises(perfil.PerfilErro):
        perfil.validar(nome)


def test_sem_perfil_o_caminho_e_o_de_sempre(monkeypatch, tmp_path):
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    caminhos = get_config_paths()
    assert caminhos["config_path"] == str(tmp_path / "qobuz-dl")
    assert caminhos["config_file"] == str(tmp_path / "qobuz-dl" / "config.ini")
    assert caminhos["qobuz_db"] == str(tmp_path / "qobuz-dl" / "qobuz_dl.db")


def test_perfil_tem_pasta_propria(monkeypatch, tmp_path):
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv(perfil.ENV, "casa")
    caminhos = get_config_paths()
    base = tmp_path / "qobuz-dl" / "perfis" / "casa"
    assert caminhos["config_path"] == str(base)
    assert caminhos["config_file"] == str(base / "config.ini")
    assert caminhos["qobuz_db"] == str(base / "qobuz_dl.db")


def test_perfil_invalido_na_variavel_cai_no_padrao_sem_levantar(monkeypatch):
    monkeypatch.setenv(perfil.ENV, "../fora")
    assert perfil.nome_ativo() is None
    assert perfil.servico_keyring() == "qobuz-dl"


def test_keyring_separado_por_perfil(monkeypatch):
    assert perfil.servico_keyring() == "qobuz-dl"
    monkeypatch.setenv(perfil.ENV, "casa")
    assert perfil.servico_keyring() == "qobuz-dl:casa"


@pytest.mark.parametrize(
    ("argv", "esperado"),
    [
        (["dl", "--perfil", "casa", "URL"], "casa"),
        (["--profile", "casa", "dl"], "casa"),
        (["--perfil=casa", "dl"], "casa"),
        (["--profile=casa"], "casa"),
        (["--perfil", "a", "--perfil", "b"], "b"),  # o último vence
        (["dl", "URL"], None),
    ],
)
def test_le_a_flag(monkeypatch, argv, esperado):
    assert perfil.preparar(argv) == esperado
    assert os.environ.get(perfil.ENV) == esperado


def test_flag_vence_a_variavel(monkeypatch):
    monkeypatch.setenv(perfil.ENV, "da-variavel")
    assert perfil.preparar(["--perfil", "da-linha"]) == "da-linha"
    assert os.environ[perfil.ENV] == "da-linha"


def test_variavel_vale_sem_flag(monkeypatch):
    monkeypatch.setenv(perfil.ENV, "da-variavel")
    assert perfil.preparar(["dl"]) == "da-variavel"


def test_flag_padrao_limpa_a_variavel(monkeypatch):
    monkeypatch.setenv(perfil.ENV, "casa")
    assert perfil.preparar(["--perfil", "padrao"]) is None
    assert perfil.ENV not in os.environ


def test_flag_sem_valor_e_erro():
    with pytest.raises(perfil.PerfilErro, match="precisa de um nome"):
        perfil.preparar(["dl", "--perfil"])


def test_preparar_ou_sair_encerra_com_mensagem():
    with pytest.raises(SystemExit) as saida:
        perfil.preparar_ou_sair(["--perfil", "../x"])
    assert "nome de perfil inválido" in str(saida.value)


def test_listar_perfis(tmp_path):
    raiz = tmp_path / "qobuz-dl"
    (raiz / "perfis" / "trabalho").mkdir(parents=True)
    (raiz / "perfis" / "casa").mkdir()
    (raiz / "perfis" / "arquivo.txt").write_text("x")
    (raiz / "config.ini").write_text("[qobuz]\n")
    # do perfil padrão
    assert perfil.listar_de(str(raiz / "config.ini")) == ["casa", "trabalho"]
    # de dentro de um perfil: a mesma lista
    dentro = raiz / "perfis" / "casa" / "config.ini"
    assert perfil.listar_de(str(dentro)) == ["casa", "trabalho"]
    assert perfil.raiz_do_programa(str(dentro)) == str(raiz)


def test_listar_sem_pasta_de_perfis(tmp_path):
    assert perfil.listar_de(str(tmp_path / "qobuz-dl" / "config.ini")) == []
