"""`tools/empacotar.py`: zip do projeto sem cache, cobertura nem bancos locais."""

import importlib.util
import os
import zipfile

import pytest

_CAMINHO = os.path.join(os.path.dirname(__file__), "..", "..", "tools", "empacotar.py")

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(
        not os.path.isfile(_CAMINHO), reason="tools/ não faz parte desta instalação"
    ),
]


@pytest.fixture(scope="module")
def emp():
    spec = importlib.util.spec_from_file_location("empacotar", _CAMINHO)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def _criar(raiz, caminhos):
    for rel in caminhos:
        destino = raiz / rel
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text("x", encoding="utf-8")


def test_lixo_fica_de_fora(emp, tmp_path):
    _criar(
        tmp_path,
        [
            "README.md",
            "qobuz_dl/core.py",
            "qobuz_dl/__pycache__/core.cpython-313.pyc",
            ".coverage",
            ".hypothesis/constants/abc",
            ".ruff_cache/0.17.0/1",
            ".mypy_cache/3.13/x.json",
            ".pytest_cache/README.md",
            "travamento.txt",
            "docs/config.example.ini.bak_cartao",
            ".git/HEAD",
        ],
    )
    # tmp_path não é repositório Git: vale a varredura do disco.
    assert emp.listar_arquivos(str(tmp_path)) == ["README.md", "qobuz_dl/core.py"]


def test_zip_tem_so_o_que_entra(emp, tmp_path):
    raiz = tmp_path / "proj"
    _criar(raiz, ["a.py", "pasta/b.py", ".coverage"])
    destino = tmp_path / "saida.zip"
    assert emp.empacotar(str(destino), str(raiz)) == 2
    with zipfile.ZipFile(destino) as zf:
        assert sorted(zf.namelist()) == ["a.py", "pasta/b.py"]


def test_zip_dentro_da_pasta_nao_entra_em_si_mesmo(emp, tmp_path):
    raiz = tmp_path / "proj"
    _criar(raiz, ["a.py"])
    destino = raiz / "novo.zip"
    emp.empacotar(str(destino), str(raiz))
    with zipfile.ZipFile(destino) as zf:
        assert "novo.zip" not in zf.namelist()


def test_sem_git_no_path_nem_tenta_abrir_processo(emp, tmp_path, monkeypatch):
    """No a-Shell não há `git`: abrir o processo só imprime "command not found"."""

    def _nao_deve_rodar(*_a, **_k):
        raise AssertionError("subprocess.run não deveria ser chamado sem git")

    monkeypatch.setattr(emp.shutil, "which", lambda _nome: None)
    monkeypatch.setattr(emp.subprocess, "run", _nao_deve_rodar)
    raiz = tmp_path / "proj"
    _criar(raiz, ["a.py", "pasta/b.py"])
    assert emp.listar_arquivos(str(raiz)) == ["a.py", "pasta/b.py"]
