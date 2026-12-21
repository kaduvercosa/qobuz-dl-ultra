"""Autocorreção de pasta de container iOS antigo (igual ao tidal #106).

Reinstalar o a-Shell troca o UUID do container; o config.ini restaurado
fica com o UUID velho e todo download avisava destino indisponível.
Agora a leitura regrava uma vez ``~/Documents/...`` preservando
comentários/ordem; externo indisponível é preservado; dry-run não grava.
"""

import configparser

import pytest

from qobuz_dl import paths
from qobuz_dl.configuracao.paths import (
    autocorrigir_container_antigo,
    caminho_portatil_container_antigo,
)

pytestmark = pytest.mark.unit

_MARCA = "qobuz-test-sandbox/Containers/Data/Application"


@pytest.fixture
def ios(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "_MARCA_CONTAINER_IOS", _MARCA)
    home = tmp_path.joinpath(
        "qobuz-test-sandbox", "Containers", "Data", "Application", "UUID-NOVO"
    )
    (home / "Documents").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    return tmp_path, home


def _antigo(tmp_path, *resto):
    return str(
        tmp_path.joinpath(
            "qobuz-test-sandbox",
            "Containers",
            "Data",
            "Application",
            "UUID-ANTIGO",
            *resto,
        )
    )


def test_portatil_so_container_antigo_com_documents(ios):
    tmp_path, home = ios
    assert (
        caminho_portatil_container_antigo(
            _antigo(tmp_path, "Documents", "Qobuz Downloads")
        )
        == "~/Documents/Qobuz Downloads"
    )
    assert caminho_portatil_container_antigo(_antigo(tmp_path, "Documents")) == (
        "~/Documents"
    )
    # Container atual, sem Documents, externo e relativo: preservados.
    assert caminho_portatil_container_antigo(str(home / "Documents" / "Q")) is None
    assert caminho_portatil_container_antigo(_antigo(tmp_path, "Q")) is None
    assert caminho_portatil_container_antigo("/icloud/Qobuz") is None
    assert caminho_portatil_container_antigo("~/Documents/Q") is None
    assert caminho_portatil_container_antigo("Qobuz Downloads") is None


def test_container_antigo_que_existe_e_preservado(ios):
    tmp_path, _ = ios
    existente = tmp_path.joinpath(
        "qobuz-test-sandbox",
        "Containers",
        "Data",
        "Application",
        "UUID-ANTIGO",
        "Documents",
        "Q",
    )
    existente.mkdir(parents=True)
    assert caminho_portatil_container_antigo(str(existente)) is None


def test_regrava_uma_vez_preservando_comentarios(ios, tmp_path):
    antigo = _antigo(tmp_path, "Documents", "Qobuz Downloads")
    config = tmp_path / "config.ini"
    config.write_text(
        f"# meu config\n[qobuz]\nquality = 27\ndirectory = {antigo}\n; fim\n",
        encoding="utf-8",
    )
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(config, encoding="utf-8")
    correcoes = autocorrigir_container_antigo(cfg, "qobuz", str(config))
    assert correcoes == [("directory", "~/Documents/Qobuz Downloads")]
    texto = config.read_text(encoding="utf-8")
    assert "# meu config" in texto and "; fim" in texto
    assert "directory = ~/Documents/Qobuz Downloads" in texto
    assert "UUID-ANTIGO" not in texto
    # Segunda leitura não regrava.
    cfg2 = configparser.ConfigParser(interpolation=None)
    cfg2.read(config, encoding="utf-8")
    assert autocorrigir_container_antigo(cfg2, "qobuz", str(config)) == []
    assert config.read_text(encoding="utf-8") == texto


def test_dry_run_nao_grava_e_externo_preservado(ios, tmp_path):
    antigo = _antigo(tmp_path, "Documents", "Q")
    config = tmp_path / "config.ini"
    original = f"[qobuz]\ndirectory = {antigo}\n"
    config.write_text(original, encoding="utf-8")
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(config, encoding="utf-8")
    correcoes = autocorrigir_container_antigo(
        cfg, "qobuz", str(config), persistir=False
    )
    assert correcoes == [("directory", "~/Documents/Q")]
    assert cfg.get("qobuz", "directory") == "~/Documents/Q"
    assert config.read_text(encoding="utf-8") == original

    externo = "[qobuz]\ndirectory = /Volumes/Fora/Qobuz\n"
    config.write_text(externo, encoding="utf-8")
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(config, encoding="utf-8")
    assert autocorrigir_container_antigo(cfg, "qobuz", str(config)) == []
    assert config.read_text(encoding="utf-8") == externo


def test_default_herdado_sem_copia_local(ios, tmp_path):
    antigo = _antigo(tmp_path, "Documents", "Q")
    config = tmp_path / "config.ini"
    config.write_text(
        f"[DEFAULT]\ndirectory = {antigo}\n\n[qobuz]\nquality = 27\n",
        encoding="utf-8",
    )
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(config, encoding="utf-8")
    autocorrigir_container_antigo(cfg, "qobuz", str(config))
    texto = config.read_text(encoding="utf-8")
    assert texto.count("directory =") == 1
    assert "[DEFAULT]\ndirectory = ~/Documents/Q" in texto


def test_comentario_com_u2028_nao_invalida_config(ios, tmp_path):
    antigo = _antigo(tmp_path, "Documents", "Q")
    config = tmp_path / "config.ini"
    config.write_text(
        f"# restaurado\u2028anotações antigas\n[qobuz]\ndirectory = {antigo}\n",
        encoding="utf-8",
    )
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(config, encoding="utf-8")
    autocorrigir_container_antigo(cfg, "qobuz", str(config))
    cfg2 = configparser.ConfigParser(interpolation=None)
    cfg2.read(config, encoding="utf-8")  # não pode levantar ParsingError
    assert cfg2.get("qobuz", "directory") == "~/Documents/Q"
    assert "\u2028anotações antigas" in config.read_text(encoding="utf-8")
