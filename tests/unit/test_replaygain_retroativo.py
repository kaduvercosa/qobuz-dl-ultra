"""Cálculo local de ReplayGain no retag, sem substituir valores válidos."""

from __future__ import annotations

import asyncio
import builtins
from types import SimpleNamespace

import pytest

from qobuz_dl import retro_tags

pytestmark = pytest.mark.unit


class _Settings:
    no_replaygain_tag = False
    multi_value_tags = False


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


def test_offline_medicao_falha_preserva_tags_e_exibe_motivo(monkeypatch, tmp_path):
    monkeypatch.setattr(
        retro_tags,
        "_medir_replaygain",
        lambda _path: (None, "decoder sem suporte"),
    )
    tags = {"TITLE": "Faixa", "REPLAYGAIN_TRACK_GAIN": "0.0 dB"}

    detalhe = asyncio.run(
        retro_tags._completar_replaygain_offline(
            str(tmp_path / "faixa.flac"), tags, _Settings(), habilitado=True
        )
    )

    assert tags == {"TITLE": "Faixa", "REPLAYGAIN_TRACK_GAIN": "0.0 dB"}
    assert "decoder sem suporte" in detalhe


def test_medicao_suporta_ultra_core_sem_modulo_replaygain(monkeypatch, tmp_path):
    from qobuz_dl import utils

    importar_original = builtins.__import__

    def importar_sem_replaygain(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "ultra_core.replaygain":
            raise ImportError("módulo ausente")
        return importar_original(name, globals, locals, fromlist, level)

    monkeypatch.setattr(utils, "encontrar_binario", lambda _nome: "/app/bin/ffmpeg")
    monkeypatch.setattr(builtins, "__import__", importar_sem_replaygain)

    analise, motivo = retro_tags._medir_replaygain(str(tmp_path / "faixa.flac"))

    assert analise is None
    assert "ultra-core" in motivo


def test_medicao_continua_quando_inspect_nao_le_a_assinatura(monkeypatch, tmp_path):
    from ultra_core import replaygain

    from qobuz_dl import utils

    monkeypatch.setattr(utils, "encontrar_binario", lambda _nome: "/app/bin/ffmpeg")

    def sem_assinatura(_func):
        raise ValueError("assinatura indisponível")

    monkeypatch.setattr(retro_tags.inspect, "signature", sem_assinatura)
    monkeypatch.setattr(
        replaygain,
        "analisar_replaygain",
        lambda _path, *, ffmpeg: _medicao(),
    )

    analise, motivo = retro_tags._medir_replaygain(str(tmp_path / "faixa.flac"))

    assert analise.ganho_db == -4.25
    assert motivo == ""


def test_medicao_usa_callback_de_erro_do_ultra_core(monkeypatch, tmp_path):
    from ultra_core import replaygain

    from qobuz_dl import utils

    monkeypatch.setattr(utils, "encontrar_binario", lambda _nome: "/app/bin/ffmpeg")

    def sem_medidas(_path, *, ffmpeg, on_error):
        assert ffmpeg == "/app/bin/ffmpeg"
        on_error("decoder sem suporte")
        return None

    monkeypatch.setattr(replaygain, "analisar_replaygain", sem_medidas)

    analise, motivo = retro_tags._medir_replaygain(str(tmp_path / "faixa.flac"))

    assert analise is None
    assert motivo == "decoder sem suporte"


def test_medicao_sem_callback_retorna_motivo_generico(monkeypatch, tmp_path):
    from ultra_core import replaygain

    from qobuz_dl import utils

    monkeypatch.setattr(utils, "encontrar_binario", lambda _nome: "/app/bin/ffmpeg")
    monkeypatch.setattr(
        replaygain,
        "analisar_replaygain",
        lambda _path, *, ffmpeg: None,
    )

    analise, motivo = retro_tags._medir_replaygain(str(tmp_path / "faixa.flac"))

    assert analise is None
    assert motivo == "FFmpeg encontrado, mas a medição falhou ou não trouxe medidas"


def test_medicao_isola_excecao_do_ultra_core(monkeypatch, tmp_path):
    from ultra_core import replaygain

    from qobuz_dl import utils

    monkeypatch.setattr(utils, "encontrar_binario", lambda _nome: "/app/bin/ffmpeg")

    def falha(_path, *, ffmpeg):
        raise RuntimeError("falha de decodificação")

    monkeypatch.setattr(replaygain, "analisar_replaygain", falha)

    analise, motivo = retro_tags._medir_replaygain(str(tmp_path / "faixa.flac"))

    assert analise is None
    assert motivo == "RuntimeError: falha de decodificação"


@pytest.mark.parametrize(
    ("habilitado", "desativado", "item", "esperado"),
    [
        (False, False, {}, ""),
        (True, True, {}, "desativado"),
        (True, False, [], "formato inesperado"),
    ],
)
def test_api_nao_calcula_quando_modo_ou_metadados_nao_permitem(
    monkeypatch, tmp_path, habilitado, desativado, item, esperado
):
    def nao_deveria_medir(_path):
        pytest.fail("o caminho de saída antecipada não deve medir")

    monkeypatch.setattr(retro_tags, "_medir_replaygain", nao_deveria_medir)
    settings = _Settings()
    settings.no_replaygain_tag = desativado

    preparado, detalhe = asyncio.run(
        retro_tags._preparar_replaygain_api(
            str(tmp_path / "faixa.flac"),
            {},
            item,
            settings,
            habilitado=habilitado,
        )
    )

    assert preparado is item
    assert esperado in detalhe


def test_retag_desativa_replaygain_no_modo_somente_capas(monkeypatch, tmp_path):
    avisos = []
    monkeypatch.setattr(retro_tags.ui, "warn", avisos.append)

    stats = asyncio.run(
        retro_tags.retag_directory(
            str(tmp_path),
            None,
            _Settings(),
            covers_only=True,
            offline=True,
            calcular_replaygain=True,
        )
    )

    assert stats["total"] == 0
    assert any("--covers-only" in aviso for aviso in avisos)


def test_retag_mostra_opcao_replaygain_no_painel_offline(tmp_path):
    stats = asyncio.run(
        retro_tags.retag_directory(
            str(tmp_path),
            None,
            _Settings(),
            offline=True,
            calcular_replaygain=True,
        )
    )

    assert stats["total"] == 0


@pytest.mark.parametrize("falhar_leitura", [False, True])
def test_retag_online_tolera_falha_de_preparacao_do_replaygain(
    monkeypatch, tmp_path, falhar_leitura
):
    from ultra_core import tags as core_tags

    audio = tmp_path / "faixa.flac"
    audio.write_bytes(b"")
    itens_taggeados = []

    class Cliente:
        async def get_track_meta(self, track_id):
            return {
                "id": track_id,
                "title": "Faixa",
                "album": {"id": "album", "artist": "Artista"},
            }

        async def get_album_meta(self, album_id):
            return {
                "id": album_id,
                "tracks": {
                    "items": [
                        {"id": "1", "title": "Faixa", "audio_info": {}},
                    ]
                },
            }

    class Sessao:
        async def aclose(self):
            pass

    def tag_flac(
        filename,
        root,
        final,
        item,
        album,
        istrack,
        em_image,
        settings=None,
        **kwargs,
    ):
        itens_taggeados.append(item)

    def ler_tags(_file_path, _vocabulary):
        if falhar_leitura:
            raise OSError("falha lendo tags")
        return {}

    monkeypatch.setattr(retro_tags.metadata, "tag_flac", tag_flac)
    monkeypatch.setattr(retro_tags, "make_client", lambda **_kwargs: Sessao())
    monkeypatch.setattr(retro_tags, "extract_track_id", lambda _path: "1")
    monkeypatch.setattr(retro_tags, "extract_album_id", lambda _path: None)
    monkeypatch.setattr(
        retro_tags, "snapshot_tags", lambda _path: {"text": {}, "art": []}
    )
    monkeypatch.setattr(core_tags, "ler_tags", ler_tags)
    monkeypatch.setattr(
        retro_tags,
        "_medir_replaygain",
        lambda _path: (None, "medição indisponível"),
    )

    stats = asyncio.run(
        retro_tags.retag_directory(
            str(tmp_path),
            Cliente(),
            _Settings(),
            tags_only=True,
            calcular_replaygain=True,
        )
    )

    assert stats["total"] == 1
    assert stats["errors"] == 0
    assert len(itens_taggeados) == 1
