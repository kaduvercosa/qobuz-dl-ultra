"""O entrypoint Docker aceita o armazenamento atual e legado de credenciais."""

import configparser
import importlib.util
import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit


SCRIPT = Path(__file__).resolve().parents[2] / "docker" / "iniciar.py"
_spec = importlib.util.spec_from_file_location("qobuz_docker_iniciar", SCRIPT)
assert _spec is not None and _spec.loader is not None
iniciar = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(iniciar)


def _write_config(path: Path, **credentials: str) -> None:
    config = configparser.ConfigParser(interpolation=None)
    config["qobuz"] = {
        "email": "pessoa@example.com",
        "app_id": "app-id",
        "secrets": "app-secret",
        "default_limit": "10",
        "default_quality": "6",
        "directory": "/old/location",
        **credentials,
    }
    with path.open("w", encoding="utf-8") as file:
        config.write(file)


def _read_config(path: Path) -> configparser.ConfigParser:
    config = configparser.ConfigParser(interpolation=None)
    config.read(path, encoding="utf-8")
    return config


def test_consertar_aceita_token_no_credentials_json(tmp_path, monkeypatch):
    monkeypatch.setenv("QOBUZ_DL_DOCKER_COMPOSE", "1")
    config_file = tmp_path / "config.ini"
    _write_config(config_file)
    credentials_file = tmp_path / "credentials.json"
    credentials_file.write_text(
        json.dumps({"user_auth_token": "token-salvo"}), encoding="utf-8"
    )

    assert iniciar.consertar(str(config_file)) == "ok"

    config = _read_config(config_file)
    assert config.getboolean("qobuz", "disable_keyring")
    assert config.get("qobuz", "directory") == iniciar.MUSIC_DIR
    assert not config.has_option("qobuz", "auth_token")
    assert (
        json.loads(credentials_file.read_text(encoding="utf-8"))["user_auth_token"]
        == "token-salvo"
    )


def test_consertar_mantem_compatibilidade_com_token_legado_no_ini(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("QOBUZ_DL_DOCKER_COMPOSE", "1")
    config_file = tmp_path / "config.ini"
    _write_config(config_file, auth_token="token-legado")

    assert iniciar.consertar(str(config_file)) == "ok"

    config = _read_config(config_file)
    assert config.getboolean("qobuz", "disable_keyring")
    assert config.get("qobuz", "directory") == iniciar.MUSIC_DIR


def test_consertar_retorna_sem_token_sem_credenciais_validas(tmp_path):
    config_file = tmp_path / "config.ini"
    _write_config(config_file)
    (tmp_path / "credentials.json").write_text("{}", encoding="utf-8")

    assert iniciar.consertar(str(config_file)) == "sem_token"


def test_dockerfile_inclui_e_usa_o_entrypoint():
    dockerfile = (SCRIPT.parents[1] / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY docker/iniciar.py /setup/iniciar.py" in dockerfile
    assert 'ENTRYPOINT ["python", "/setup/iniciar.py"]' in dockerfile


def test_imagem_direta_preserva_volume_personalizado(tmp_path, monkeypatch):
    monkeypatch.delenv("QOBUZ_DL_DOCKER_COMPOSE", raising=False)
    config_file = tmp_path / "config.ini"
    _write_config(config_file, auth_token="token-legado")
    assert iniciar.consertar(str(config_file)) == "ok"
    assert _read_config(config_file).get("qobuz", "directory") == "/old/location"
