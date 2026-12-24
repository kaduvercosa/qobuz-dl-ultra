"""`completion.py`: autocompletar gerado do parser real (bash, zsh, fish)."""

import os
import shutil
import subprocess
import sys

import pytest

from qobuz_dl import completion
from qobuz_dl.commands import qobuz_dl_args

pytestmark = pytest.mark.unit


@pytest.fixture(scope="module")
def parser():
    return qobuz_dl_args()


@pytest.fixture(scope="module")
def dados(parser):
    return completion.coletar(parser)


def test_todo_comando_e_apelido_entra(dados, parser):
    sub = next(a for a in parser._actions if hasattr(a, "_choices_actions"))
    nomes = {n for c in dados["comandos"] for n in c["nomes"]}
    assert nomes == set(sub.choices)
    assert {"dl", "cfg", "dups", "update", "completion"} <= nomes


def test_apelidos_ficam_no_mesmo_comando(dados):
    config = next(c for c in dados["comandos"] if "config" in c["nomes"])
    assert "cfg" in config["nomes"]
    assert "perfis" in config["posicionais"]  # ação do config vira palavra


def test_opcoes_com_valores_fechados(dados):
    globais = dados["globais"]["valores"]
    assert globais["--ui"] == [
        "auto",
        "compact",
        "comfortable",
        "cartao",
        "compacto",
        "tabela",
    ]
    assert globais["--layout"] == ["auto", "cartao", "compacto", "tabela"]
    assert "DEBUG" in globais["--log-level"]


def test_opcoes_novas_aparecem_sem_lista_manual(dados):
    globais = [f for f, _ in dados["globais"]["flags"]]
    assert "--perfil" in globais and "--proxy" in globais
    dl = next(c for c in dados["comandos"] if "dl" in c["nomes"])
    assert "--limit-rate" in [f for f, _ in dl["flags"]]


@pytest.mark.parametrize("shell", completion.SHELLS)
def test_gera_para_cada_shell(shell, parser):
    texto = completion.gerar(shell, parser)
    assert "qobuz-dl" in texto and "qdl" in texto
    # no fish a opção longa se escreve `-l nome`
    assert ("-l limit-rate" if shell == "fish" else "--limit-rate") in texto
    assert "completion" in texto
    assert texto.endswith("\n")


def test_zsh_usa_bashcompinit(parser):
    assert "bashcompinit" in completion.gerar("zsh", parser)


def test_fish_repete_o_bloco_por_programa_com_laco(parser):
    texto = completion.gerar("fish", parser)
    assert "for prog in qobuz-dl qdl" in texto
    assert texto.rstrip().endswith("end")
    assert "complete -c $prog" in texto


def test_ajuda_nao_quebra_aspas_do_script(parser):
    texto = completion.gerar("bash", parser) + completion.gerar("fish", parser)
    for linha in completion.gerar("fish", parser).splitlines():
        if linha.startswith("complete"):
            # aspas simples sempre em par: nenhuma ajuda traz uma `'` solta
            assert linha.count("'") % 2 == 0, linha
    assert "$(rm" not in texto


def test_shell_desconhecido():
    with pytest.raises(ValueError, match="shell desconhecido"):
        completion.gerar("csh")


def test_cmd_completion_codigos_de_saida(capsys):
    class A:
        shell = "bash"

    assert completion.cmd_completion(A()) == 0
    assert "_qobuz_dl_completar" in capsys.readouterr().out

    class B:
        shell = "csh"

    assert completion.cmd_completion(B()) == 2


@pytest.mark.skipif(
    shutil.which("bash") is None or sys.platform == "ios" or os.name == "nt",
    reason="precisa do bash POSIX e de subprocess (no Windows é o stub do WSL)",
)
@pytest.mark.parametrize(
    ("palavras", "indice", "esperado", "ausente"),
    [
        (["qobuz-dl", "dl", "--limit"], 2, "--limit-rate", None),
        (["qobuz-dl", "--ui", ""], 2, "compact", "dl"),
        (["qobuz-dl", "up"], 1, "update", "dl"),
        (["qobuz-dl", "config", "per"], 2, "perfis", None),
        (["qdl", "cfg", "per"], 2, "perfis", None),
    ],
)
def test_bash_de_verdade_completa(
    tmp_path, parser, palavras, indice, esperado, ausente
):
    script = tmp_path / "comp.bash"
    script.write_text(completion.gerar("bash", parser), encoding="utf-8")
    teste = (
        f'source "{script}"\n'
        f"COMP_WORDS=({' '.join(repr(p) for p in palavras)})\n"
        f"COMP_CWORD={indice}\n"
        "_qobuz_dl_completar\n"
        'printf "%s\\n" "${COMPREPLY[@]}"\n'
    )
    saida = subprocess.run(
        ["bash", "-c", teste],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        check=True,
    ).stdout.split()
    assert esperado in saida
    if ausente:
        assert ausente not in saida
