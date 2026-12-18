"""Cálculo local de ReplayGain no retag, sem substituir valores válidos."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from qobuz_dl import retro_tags

pytestmark = pytest.mark.unit


class _Settings:
    no_replaygain_tag = False


def _medicao():
    return SimpleNamespace(ganho_db=-4.25, pico=0.8912509381)


def test_offline_preenche_gain_e_peak_ausentes_ou_zerados(monkeypatch, tmp_path):
    path = str(tmp_path / "faixa.flac")
    dicionario = {
        "TITLE": "Faixa",
        "REPLAYGAIN_TRACK_GAIN": "0.0 dB",
        "REPLAYGAIN_TRACK_PEAK": "0",
    }
    monkeypatch.setattr(retro_tags, "_medir_replaygain", lambda _path: (_medicao(), ""))

    detalhe = asyncio.run(
        retro_tags._completar_replaygain_offline(
            path, dicionario, _Settings(), habilitado=True
        )
    )

    assert dicionario["REPLAYGAIN_TRACK_GAIN"] == "-4.25 dB"
    assert dicionario["REPLAYGAIN_TRACK_PEAK"] == "0.89125094"
    assert "calculado(s) localmente" in detalhe


def test_offline_preserva_valores_validos_sem_medicao(monkeypatch, tmp_path):
    def nao_deveria_medir(_path):
        pytest.fail("valores válidos não devem disparar FFmpeg")

    monkeypatch.setattr(retro_tags, "_medir_replaygain", nao_deveria_medir)
    dicionario = {
        "REPLAYGAIN_TRACK_GAIN": "-6.0 dB",
        "REPLAYGAIN_TRACK_PEAK": "0.75",
    }

    detalhe = asyncio.run(
        retro_tags._completar_replaygain_offline(
            str(tmp_path / "faixa.flac"),
            dicionario,
            _Settings(),
            habilitado=True,
        )
    )

    assert dicionario["REPLAYGAIN_TRACK_GAIN"] == "-6.0 dB"
    assert dicionario["REPLAYGAIN_TRACK_PEAK"] == "0.75"
    assert "valores válidos" in detalhe


def test_retag_online_preserva_api_valida_e_completa_so_peak(monkeypatch, tmp_path):
    def medicao(_path):
        return _medicao(), ""

    monkeypatch.setattr(retro_tags, "_medir_replaygain", medicao)
    item = {
        "id": 12,
        "audio_info": {"replaygain_track_gain": -5.5, "replaygain_track_peak": 0.0},
    }
    before = {"REPLAYGAIN_TRACK_GAIN": ["-7.0 dB"]}

    preparado, detalhe = asyncio.run(
        retro_tags._preparar_replaygain_api(
            str(tmp_path / "faixa.flac"),
            before,
            item,
            _Settings(),
            habilitado=True,
        )
    )

    assert preparado is not item
    assert preparado["audio_info"]["replaygain_track_gain"] == -5.5
    assert preparado["audio_info"]["replaygain_track_peak"] == pytest.approx(
        0.8912509381
    )
    assert item["audio_info"]["replaygain_track_peak"] == 0.0
    assert "PEAK calculado(s) localmente" in detalhe


def test_retag_online_preserva_valores_validos_do_arquivo(monkeypatch, tmp_path):
    def nao_deveria_medir(_path):
        pytest.fail("valores válidos do arquivo não devem ser substituídos")

    monkeypatch.setattr(retro_tags, "_medir_replaygain", nao_deveria_medir)
    item = {"audio_info": {"replaygain_track_gain": 0.0, "replaygain_track_peak": None}}
    before = {
        "REPLAYGAIN_TRACK_GAIN": ["-3.0 dB"],
        "REPLAYGAIN_TRACK_PEAK": ["0.98"],
    }

    preparado, _detalhe = asyncio.run(
        retro_tags._preparar_replaygain_api(
            str(tmp_path / "faixa.flac"),
            before,
            item,
            _Settings(),
            habilitado=True,
        )
    )

    assert preparado["audio_info"]["replaygain_track_gain"] == -3.0
    assert preparado["audio_info"]["replaygain_track_peak"] == 0.98


def test_retag_online_calcula_so_valores_ausentes_ou_zerados(monkeypatch, tmp_path):
    chamadas = []

    def medicao(path):
        chamadas.append(path)
        return _medicao(), ""

    monkeypatch.setattr(retro_tags, "_medir_replaygain", medicao)
    item = {
        "audio_info": {
            "replaygain_track_gain": 0.0,
            "replaygain_track_peak": 0.0,
        }
    }

    preparado, _detalhe = asyncio.run(
        retro_tags._preparar_replaygain_api(
            str(tmp_path / "faixa.flac"),
            {},
            item,
            _Settings(),
            habilitado=True,
        )
    )

    assert len(chamadas) == 1
    assert preparado["audio_info"]["replaygain_track_gain"] == -4.25
    assert preparado["audio_info"]["replaygain_track_peak"] == pytest.approx(
        0.8912509381
    )
    assert item["audio_info"]["replaygain_track_gain"] == 0.0


def test_fallback_desligado_pelo_config_nao_calcula(monkeypatch, tmp_path):
    def nao_deveria_medir(_path):
        pytest.fail("config.ini desativou ReplayGain")

    monkeypatch.setattr(retro_tags, "_medir_replaygain", nao_deveria_medir)
    settings = _Settings()
    settings.no_replaygain_tag = True

    detalhe = asyncio.run(
        retro_tags._completar_replaygain_offline(
            str(tmp_path / "faixa.flac"),
            {},
            settings,
            habilitado=True,
        )
    )

    assert "desativado" in detalhe


def test_medicao_usa_ffmpeg_resolvido_pelo_doctor(monkeypatch, tmp_path):
    from ultra_core import replaygain
    from qobuz_dl import utils

    chamadas = {}

    def analisar(path, *, ffmpeg):
        chamadas.update(path=path, ffmpeg=ffmpeg)
        return _medicao()

    monkeypatch.setattr(utils, "encontrar_binario", lambda nome: f"/app/bin/{nome}")
    monkeypatch.setattr(replaygain, "analisar_replaygain", analisar)
    path = str(tmp_path / "faixa.flac")

    analise, motivo = retro_tags._medir_replaygain(path)

    assert analise.ganho_db == -4.25
    assert motivo == ""
    assert chamadas == {"path": path, "ffmpeg": "/app/bin/ffmpeg"}


def test_sem_ffmpeg_retorna_motivo_sem_chamar_core(monkeypatch, tmp_path):
    from qobuz_dl import utils

    monkeypatch.setattr(utils, "encontrar_binario", lambda _nome: None)

    analise, motivo = retro_tags._medir_replaygain(str(tmp_path / "faixa.flac"))

    assert analise is None
    assert motivo == "FFmpeg não encontrado"


def test_api_zero_sem_medicao_nao_injeta_zero_novo(monkeypatch, tmp_path):
    def falha(_path):
        return None, "decodificação falhou"

    monkeypatch.setattr(retro_tags, "_medir_replaygain", falha)
    item = {
        "audio_info": {
            "replaygain_track_gain": 0.0,
            "replaygain_track_peak": 0.0,
        }
    }

    preparado, detalhe = asyncio.run(
        retro_tags._preparar_replaygain_api(
            str(tmp_path / "faixa.flac"),
            {},
            item,
            _Settings(),
            habilitado=True,
        )
    )

    assert preparado["audio_info"]["replaygain_track_gain"] == 0.0
    assert preparado["audio_info"]["replaygain_track_peak"] == 0.0
    assert "decodificação falhou" in detalhe
