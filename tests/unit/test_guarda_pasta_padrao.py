"""Todo comando que usa a pasta padrão do config.ini a resolve pelo resolvedor central.

O `duplicates` já ficou meses procurando "Qobuz Downloads" na pasta onde o
usuário estava, e não na do config.ini, porque tinha um resolvedor próprio
(no a-Shell o caminho relativo tem que ir para Documents, como faz o `tags`).
Este guarda olha o código do `cli.py` (sem rodar nada) e falha se um nome de
pasta padrão (`default_folder`, `cfg_dir`) for usado fora de um resolvedor.
"""

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

CLI = Path(__file__).resolve().parents[2] / "qobuz_dl" / "cli" / "__init__.py"

# Nomes que carregam a pasta padrão lida do config.ini.
NOMES = frozenset({"default_folder", "cfg_dir"})
# Funções que resolvem a pasta (iOS/a-Shell, `~`, relativo, prefixo do Windows).
RESOLVEDORES = frozenset(
    {"_pasta_da_biblioteca", "resolve_library_dir", "_resolve_lyrics_dir"}
)
# Funções que recebem a pasta em `directory=` e a resolvem por dentro.
RESOLVEM_POR_DENTRO = frozenset(
    {"cmd_scan", "cmd_library", "run_checks", "apply_fixes"}
)
# Atribuições com regra própria: o fluxo de download do `dl` e a própria conta
# de `cfg_dir` (lido do config.ini, relativo à home no iOS).
ATRIBUICOES_PROPRIAS = frozenset({"directory_to_use", "cfg_dir"})


def _nome_da_chamada(chamada: ast.Call) -> str:
    func = chamada.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


def usos_soltos(codigo: str) -> list[int]:
    """Linhas em que a pasta padrão é usada sem passar por um resolvedor."""
    arvore = ast.parse(codigo)
    pais: dict[ast.AST, ast.AST] = {}
    for pai in ast.walk(arvore):
        for filho in ast.iter_child_nodes(pai):
            pais[filho] = pai

    soltos = []
    for no in ast.walk(arvore):
        if not (
            isinstance(no, ast.Name) and no.id in NOMES and isinstance(no.ctx, ast.Load)
        ):
            continue
        atual: ast.AST = no
        liberado = False
        while atual in pais and not liberado:
            filho, atual = atual, pais[atual]
            if isinstance(atual, ast.Call):
                nome = _nome_da_chamada(atual)
                if nome in RESOLVEDORES:
                    liberado = True
                elif nome in RESOLVEM_POR_DENTRO:
                    # `filho` é o `keyword`; o valor dele é o nome procurado.
                    liberado = (
                        isinstance(filho, ast.keyword) and filho.arg == "directory"
                    )
            elif isinstance(atual, ast.If):
                # Só decide um caminho (`if ... isabs(cfg_dir)`): não usa a pasta.
                liberado = filho is atual.test
            elif isinstance(atual, ast.Assign):
                liberado = any(
                    isinstance(alvo, ast.Name) and alvo.id in ATRIBUICOES_PROPRIAS
                    for alvo in atual.targets
                )
        if not liberado:
            soltos.append(no.lineno)
    return soltos


def test_cli_nao_usa_a_pasta_padrao_sem_resolvedor():
    soltos = usos_soltos(CLI.read_text(encoding="utf-8"))
    assert not soltos, (
        "cli.py usa a pasta padrão sem `_pasta_da_biblioteca` ou "
        f"`resolve_library_dir` (linhas {soltos}). Sem isso o comando procura "
        "a pasta relativa na pasta atual e não acha a do config.ini no a-Shell."
    )


def test_guarda_pega_o_uso_solto():
    ruim = "pasta = default_folder if x else y\n"
    assert usos_soltos(ruim) == [1]
    ruim_cfg = "cmd_algo(args, directory=cfg_dir)\n"
    assert usos_soltos(ruim_cfg) == [1]


def test_guarda_deixa_passar_os_resolvedores():
    assert usos_soltos("p = _pasta_da_biblioteca(a, default_folder)\n") == []
    assert usos_soltos("p = resolve_library_dir(a or default_folder)\n") == []
    assert usos_soltos("cmd_scan(args, directory=cfg_dir, quality=1)\n") == []
    assert usos_soltos("directory_to_use = x or default_folder\n") == []
