"""Opções de tag que ganharam flag de linha de comando: vêm da flag OU do config.ini."""

import configparser
from types import SimpleNamespace

import pytest

from qobuz_dl.settings import QobuzDLSettings

pytestmark = pytest.mark.unit

OPCOES = [
    "no_conductor_tag",
    "no_ensemble_tag",
    "no_work_tag",
    "no_credits_tag",
    "no_release_type_tag",
    "no_link_tags",
]


def _settings(args=None, **config_qobuz):
    config = configparser.ConfigParser(interpolation=None)
    config["qobuz"] = config_qobuz
    return QobuzDLSettings.from_arguments_configparser(
        SimpleNamespace(**(args or {})), config
    )


@pytest.mark.parametrize("opcao", OPCOES)
def test_padrao_e_desligado(opcao):
    assert getattr(_settings(), opcao) is False


@pytest.mark.parametrize("opcao", OPCOES)
def test_liga_pela_flag_da_linha_de_comando(opcao):
    assert getattr(_settings({opcao: True}), opcao) is True


@pytest.mark.parametrize("opcao", OPCOES)
def test_liga_pelo_config_ini(opcao):
    assert getattr(_settings(**{opcao: "true"}), opcao) is True


def test_ligar_uma_nao_liga_as_outras():
    s = _settings(no_release_type_tag="true")

    assert s.no_release_type_tag is True
    assert all(getattr(s, o) is False for o in OPCOES if o != "no_release_type_tag")
