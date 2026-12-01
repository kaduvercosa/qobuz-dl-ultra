"""`update_cmd.py`: `qobuz-dl update` sem rede e sem pip (tudo injetado)."""

import json

import pytest

from qobuz_dl import update_cmd

pytestmark = pytest.mark.unit


class Args:
    def __init__(self, **kw):
        self.check = kw.get("check", False)
        self.yes = kw.get("yes", False)
        self.json = kw.get("json", False)


def _versao(v):
    return lambda timeout=0: v


def _erro(timeout=0):
    raise OSError("sem rede")


def _chamar(args, *, instalada="2.6.9", remota="2.7.0", modo="pip", resposta=True):
    chamadas = []

    def rodar(cmd):
        chamadas.append(cmd)
        return 0

    codigo = update_cmd.cmd_update(
        args,
        instalada=instalada,
        buscar_versao=_versao(remota),
        modo=modo,
        rodar=rodar,
        perguntar=lambda texto: resposta,
    )
    return codigo, chamadas


def test_em_dia_nao_roda_nada():
    codigo, chamadas = _chamar(Args(), remota="2.6.9")
    assert codigo == 0 and chamadas == []


def test_versao_instalada_maior_que_a_do_pypi_conta_como_em_dia():
    codigo, chamadas = _chamar(Args(), instalada="2.7.1", remota="2.7.0")
    assert codigo == 0 and chamadas == []


def test_check_com_versao_nova_devolve_10_e_nao_roda():
    codigo, chamadas = _chamar(Args(check=True))
    assert codigo == update_cmd.CODIGO_HA_VERSAO_NOVA == 10
    assert chamadas == []


def test_check_em_dia_devolve_0():
    assert _chamar(Args(check=True), remota="2.6.9")[0] == 0


def test_atualiza_com_pip_depois_de_confirmar():
    codigo, chamadas = _chamar(Args(), modo="pip", resposta=True)
    assert codigo == 0
    assert len(chamadas) == 1
    assert chamadas[0][1:] == ["-m", "pip", "install", "-U", "qobuz-dl-ultra"]


def test_nao_roda_se_a_pessoa_recusa():
    codigo, chamadas = _chamar(Args(), resposta=False)
    assert codigo == 0 and chamadas == []


def test_yes_nao_pergunta():
    perguntou = []
    update_cmd.cmd_update(
        Args(yes=True),
        instalada="2.6.9",
        buscar_versao=_versao("2.7.0"),
        modo="pip",
        rodar=lambda c: 0,
        perguntar=lambda t: perguntou.append(t) or False,
    )
    assert perguntou == []


def test_pipx_usa_pipx_upgrade():
    _, chamadas = _chamar(Args(yes=True), modo="pipx")
    assert chamadas == [["pipx", "upgrade", "qobuz-dl-ultra"]]


@pytest.mark.parametrize("modo", ["ios", "docker", "editavel"])
def test_modos_que_so_orientam_nunca_rodam(modo, capsys):
    codigo, chamadas = _chamar(Args(yes=True), modo=modo)
    assert codigo == 0 and chamadas == []
    assert update_cmd.comando_para(modo) is None


def test_falha_do_pip_vira_codigo_1():
    codigo = update_cmd.cmd_update(
        Args(yes=True),
        instalada="2.6.9",
        buscar_versao=_versao("2.7.0"),
        modo="pip",
        rodar=lambda c: 3,
    )
    assert codigo == 1


def test_sem_rede_vira_codigo_1_com_mensagem(capsys):
    codigo = update_cmd.cmd_update(
        Args(), instalada="2.6.9", buscar_versao=_erro, modo="pip"
    )
    assert codigo == 1
    saida = capsys.readouterr()
    assert "PyPI" in saida.err + saida.out


def test_json_nunca_roda_o_pip(capsys):
    codigo, chamadas = _chamar(Args(json=True, yes=True))
    dados = json.loads(capsys.readouterr().out)
    assert codigo == 0 and chamadas == []
    assert dados["atualizar"] is True
    assert dados["instalada"] == "2.6.9" and dados["mais_nova"] == "2.7.0"
    assert dados["instalacao"] == "pip"
    assert dados["comando"].endswith("pip install -U qobuz-dl-ultra")


def test_json_com_check_tambem_devolve_10(capsys):
    codigo, _ = _chamar(Args(json=True, check=True))
    assert codigo == 10
    json.loads(capsys.readouterr().out)


def test_json_com_erro_de_rede_traz_o_motivo(capsys):
    codigo = update_cmd.cmd_update(
        Args(json=True), instalada="2.6.9", buscar_versao=_erro, modo="pip"
    )
    assert codigo == 1
    assert json.loads(capsys.readouterr().out)["erro"] == "OSError"


@pytest.mark.parametrize(
    ("kw", "esperado"),
    [
        ({"ios": True}, "ios"),
        ({"ios": False, "dockerenv": True}, "docker"),
        (
            {
                "ios": False,
                "dockerenv": False,
                "direct_url": '{"dir_info": {"editable": true}}',
            },
            "editavel",
        ),
        (
            {
                "ios": False,
                "dockerenv": False,
                "direct_url": None,
                "prefixo": "/home/u/.local/pipx/venvs/qobuz-dl-ultra",
            },
            "pipx",
        ),
        (
            {
                "ios": False,
                "dockerenv": False,
                "direct_url": '{"dir_info": {}}',
                "prefixo": "/usr",
            },
            "pip",
        ),
        (
            {
                "ios": False,
                "dockerenv": False,
                "direct_url": "isto não é json",
                "prefixo": "/usr",
            },
            "pip",
        ),
    ],
)
def test_como_instalado(kw, esperado):
    assert update_cmd.como_instalado(**kw) == esperado
