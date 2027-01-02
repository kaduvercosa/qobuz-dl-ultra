"""Instrumento de cobertura travado: mesmo core/piso/metas em todo lugar.

O gate (Linux 3.12, Codecov) mede ctrace+branch com piso 84 e patch
60. No Python 3.14+ o padrão do coverage vira sysmon, que com branch
erra nos dois sentidos (linha após ``async for`` que levanta conta
como executada, coveragepy#2303; saída por raise vira parcial falso)
-- sem ``core = "ctrace"`` no pyproject, um ``pytest --cov`` local
media outro instrumento que o gate, sem aviso. E sem piso explícito
de versão, um release do coverage mudava o número sem mudança de
código (foi o que o 7.18.1 fez com branch). Este teste trava os
três: core, piso e metas (meta nunca baixa p/ fechar check).
"""

from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib  # type: ignore[no-redef]

RAIZ = Path(__file__).resolve().parents[2]


def _pyproject() -> dict:
    with (RAIZ / "pyproject.toml").open("rb") as fh:
        return tomllib.load(fh)


def test_core_ctrace_branch_e_piso_84():
    cobertura = _pyproject()["tool"]["coverage"]
    assert cobertura["run"]["core"] == "ctrace"
    assert cobertura["run"]["branch"] is True
    assert cobertura["report"]["fail_under"] == 84


def test_piso_explicito_do_coverage():
    extras = _pyproject()["project"]["optional-dependencies"]
    # dev vai p/ o a-Shell (constraints fixa 7.10.7): piso compatível.
    assert "coverage>=7.10.7" in extras["dev"]
    # dev-full (fora do a-Shell) e a perna do gate: piso 7.18.1.
    assert "coverage>=7.18.1; python_version >= '3.11'" in extras["dev-full"]
    assert "coverage>=7.16,<7.17; python_version < '3.11'" in extras["dev-full"]
    tests_yml = (RAIZ / ".github" / "workflows" / "tests.yml").read_text(
        encoding="utf-8"
    )
    assert 'pip install "coverage>=7.18.1"' in tests_yml
    assert "--cov-fail-under=84" in tests_yml


def test_metas_codecov_84_e_patch_60():
    codecov = (RAIZ / "codecov.yml").read_text(encoding="utf-8")
    assert "target: 84%" in codecov
    assert "target: 60%" in codecov
