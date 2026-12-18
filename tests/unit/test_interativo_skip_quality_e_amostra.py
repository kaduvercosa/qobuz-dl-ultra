"""Duas correções vindas da revisão do fork do Sei969 (2026-12-01).

1. `resposta_e_amostra`: a faixa era pulada como "Apenas amostra/demo" só porque
   a resposta da API TINHA a chave `sample`, mesmo com `"sample": false`.
2. `-sq/--skip-quality` (e `interactive_skip_quality`): o modo interativo não
   pergunta a qualidade. O prompt em si não é aberto aqui (prompt_toolkit nunca
   é aberto em teste); só a leitura da opção e o parser são conferidos.
"""

import configparser
import types

import pytest

from qobuz_dl.commands import qobuz_dl_args
from qobuz_dl.download_utils import resposta_e_amostra
from qobuz_dl.settings import QobuzDLSettings

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("resposta", "esperado"),
    [
        ({"sample": True, "sampling_rate": 44.1}, True),  # demo de verdade
        ({"sample": True, "url": "https://x/a.flac"}, True),
        ({"sample": False, "sampling_rate": 96, "url": "u"}, False),  # o bug
        ({"sample": False, "sampling_rate": 96}, False),
        ({"sampling_rate": 44.1}, False),  # sem a chave: faixa normal
        ({"url": "u"}, False),  # Hi-Res sem sampling_rate, mas com URL
        ({"sample": False, "url": "u"}, False),
        ({}, True),  # resposta vazia: nada para baixar
        ({"sample": False}, True),  # sem URL nem taxa
        (None, True),
        ("quebrado", True),
    ],
)
def test_resposta_e_amostra(resposta, esperado):
    assert resposta_e_amostra(resposta) is esperado


def test_downloader_reexporta_o_mesmo_objeto():
    from qobuz_dl import downloader

    assert downloader.resposta_e_amostra is resposta_e_amostra


def _config(valor=None):
    cfg = configparser.ConfigParser()
    cfg["qobuz"] = {}
    if valor is not None:
        cfg["qobuz"]["interactive_skip_quality"] = valor
    return cfg


def _settings(args, cfg):
    return QobuzDLSettings.from_arguments_configparser(args, cfg)


def test_skip_quality_padrao_desligado():
    assert QobuzDLSettings().interactive_skip_quality is False
    assert (
        _settings(types.SimpleNamespace(), _config()).interactive_skip_quality is False
    )


def test_skip_quality_pelo_config():
    assert _settings(types.SimpleNamespace(), _config("true")).interactive_skip_quality


def test_skip_quality_pela_flag():
    args = types.SimpleNamespace(skip_quality=True)
    assert _settings(args, _config()).interactive_skip_quality is True


def test_skip_quality_flag_ausente_nao_desliga_o_config():
    args = types.SimpleNamespace(skip_quality=False)
    assert _settings(args, _config("true")).interactive_skip_quality is True


@pytest.mark.parametrize("flag", ["-sq", "--skip-quality"])
def test_parser_aceita_skip_quality_no_interativo(flag):
    args = qobuz_dl_args().parse_args(["interactive", flag])
    assert args.skip_quality is True


def test_parser_skip_quality_desligado_por_padrao():
    assert qobuz_dl_args().parse_args(["interactive"]).skip_quality is False
