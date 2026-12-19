"""Pasta externa ao app no iOS/a-Shell (iCloud, pickFolder) não é trocada por Documents.

O `dl` jogava `-d /caminho/do/iCloud` para `Documents/<nome>` e o `tags`/`lyrics`
faziam o mesmo com a pasta do config.ini: no a-Shell, tudo acabava no disco do
aparelho em vez de ir para a pasta pedida. Caminho relativo e caminho absoluto
inexistente (container antigo do app) continuam indo para `Documents`.
"""

import os
from pathlib import Path

import pytest
from qobuz_dl.paths import caminho_externo_usavel
from qobuz_dl.retro_tags import resolve_library_dir

from qobuz_dl import paths

pytestmark = pytest.mark.unit

CLI = Path(__file__).resolve().parents[2] / "qobuz_dl" / "cli" / "__init__.py"
_MARCA_CONTAINER_TESTE = "qobuz-test-sandbox/Containers/Data/Application"


@pytest.fixture
def ios(tmp_path, monkeypatch):
    """HOME no formato do sandbox do a-Shell, com Documents e uma pasta externa."""
    monkeypatch.setattr(paths, "_MARCA_CONTAINER_IOS", _MARCA_CONTAINER_TESTE)
    home = tmp_path.joinpath(
        "qobuz-test-sandbox", "Containers", "Data", "Application", "UUID"
    )
    docs = home / "Documents"
    docs.mkdir(parents=True)
    externa = tmp_path / "Mobile Documents" / "iCloud~a-Shell" / "Documents"
    externa.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("QOBUZ_DL_IOS_HOME", raising=False)
    monkeypatch.chdir(tmp_path)
    return docs, externa


def test_usavel_pasta_existente(tmp_path):
    assert caminho_externo_usavel(str(tmp_path)) is True


def test_usavel_pasta_nova_com_mae_existente(tmp_path):
    assert caminho_externo_usavel(str(tmp_path / "Qobuz Downloads")) is True


def test_nao_usavel_quando_a_mae_nao_existe(tmp_path):
    assert caminho_externo_usavel(str(tmp_path / "antigo" / "container" / "X")) is False


def test_a_raiz_nao_e_pasta_externa():
    assert caminho_externo_usavel("/") is False
    assert caminho_externo_usavel(os.sep) is False


@pytest.mark.parametrize("relativo", ["FLAC", "./FLAC", "a/b", "", "   "])
def test_nao_usavel_relativo_ou_vazio(relativo):
    assert caminho_externo_usavel(relativo) is False


def test_externa_que_existe_fica_onde_esta(ios):
    _, externa = ios
    assert resolve_library_dir(str(externa)) == str(externa)


def test_externa_nova_dentro_do_icloud_fica_onde_esta(ios):
    _, externa = ios
    nova = str(externa / "Qobuz Downloads")
    assert resolve_library_dir(nova) == nova


def test_dentro_de_documents_fica(ios):
    docs, _ = ios
    alvo = str(docs / "FLAC")
    assert resolve_library_dir(alvo) == alvo


def test_relativo_vai_para_documents(ios):
    docs, _ = ios
    assert resolve_library_dir("FLAC") == os.path.join(str(docs), "FLAC")


def test_absoluto_de_container_antigo_vai_para_documents(ios, tmp_path):
    docs, _ = ios
    antigo = tmp_path.joinpath(
        "qobuz-test-sandbox",
        "Containers",
        "Data",
        "Application",
        "UUID-ANTIGO",
        "Documents",
        "Musicas",
    )
    assert resolve_library_dir(str(antigo)) == os.path.join(str(docs), "Musicas")


def test_vazio_usa_o_nome_padrao(ios):
    docs, _ = ios
    assert resolve_library_dir("") == os.path.join(str(docs), "Qobuz Downloads")


def test_fora_do_ios_nao_muda(tmp_path, monkeypatch, home_nao_ios):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("QOBUZ_DL_IOS_HOME", raising=False)
    alvo = str(tmp_path / "musica")
    assert resolve_library_dir(alvo) == alvo


def test_dl_usa_o_mesmo_criterio():
    """Guarda estática: o bloco do `dl` no cli.py não remapeia pasta externa usável."""
    codigo = CLI.read_text(encoding="utf-8")
    assert "caminho_externo_usavel(" in codigo
    assert (
        "not os.path.isabs(directory_to_use) and not directory_to_use.startswith"
        not in codigo
    )
