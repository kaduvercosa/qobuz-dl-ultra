"""Regra absoluta: só letra sincronizada, nunca plain.

``only_synced_lyrics=false`` antigo no config.ini, kwarg ou
``--no-only-synced-lyrics`` legado não reabre plain em nenhum
modo/flag/existente/sidecar/UNSYNCED; sem sincronizada nada de
letra é gravado e a existente não é apagada/rebaixada. Plain
existente só sai por upgrade seguro, quando a sincronizada entra
no mesmo destino escolhido.
"""

import argparse
import configparser
import importlib
import struct
from unittest.mock import MagicMock

import pytest

from qobuz_dl import commands
from qobuz_dl.auxiliares import assistente, completion, doctor
from qobuz_dl.configuracao import config_cmd, config_padroes
from qobuz_dl.lyrics_engine import LyricsEngine
from qobuz_dl.settings import QobuzDLSettings


def _config(**valores):
    cfg = configparser.ConfigParser()
    cfg["qobuz"] = {k: str(v) for k, v in valores.items()}
    return cfg


def _settings(args=None, **valores):
    return QobuzDLSettings.from_arguments_configparser(
        args or argparse.Namespace(), _config(**valores)
    )


# ------------------------------------------------------------- padrão/config
@pytest.mark.unit
def test_padrao_ligado_settings_e_sem_chave_no_config():
    assert QobuzDLSettings().only_synced_lyrics is True
    assert _settings().only_synced_lyrics is True
    # Os outros padrões de letra não mudam nesta fatia.
    s = QobuzDLSettings()
    assert s.lyrics_auto_translation is False
    assert s.lyrics_word_sync is False
    assert (s.lyrics_format, s.lyrics_location) == ("lrc", "embutida")


@pytest.mark.unit
def test_false_antigo_e_flag_legada_nao_reabrem_plain():
    assert QobuzDLSettings(only_synced_lyrics=False).only_synced_lyrics is True
    assert _settings(only_synced_lyrics="false").only_synced_lyrics is True
    assert _settings(only_synced_lyrics="true").only_synced_lyrics is True
    args = argparse.Namespace(only_synced_lyrics=True)
    assert _settings(args, only_synced_lyrics="false").only_synced_lyrics is True
    # --no-only-synced-lyrics é legado aceito, sem efeito.
    args = argparse.Namespace(no_only_synced_lyrics=True)
    assert _settings(args).only_synced_lyrics is True
    assert _settings(args, only_synced_lyrics="true").only_synced_lyrics is True
    assert _settings(args, only_synced_lyrics="false").only_synced_lyrics is True


@pytest.mark.unit
def test_parser_e_completion_expoem_as_flags():
    parser = commands.qobuz_dl_args()
    assert parser.parse_args(["dl", "x", "--only-synced-lyrics"]).only_synced_lyrics
    assert parser.parse_args(
        ["dl", "x", "--no-only-synced-lyrics"]
    ).no_only_synced_lyrics
    assert parser.parse_args(["lyrics", "--only-synced-lyrics"]).only_synced_lyrics
    assert parser.parse_args(
        ["lyrics", "--force", "--no-only-synced-lyrics"]
    ).no_only_synced_lyrics
    assert parser.parse_args(["watch", "--only-synced-lyrics"]).only_synced_lyrics
    sem_flag = parser.parse_args(["dl", "x"])
    assert not hasattr(sem_flag, "only_synced_lyrics")
    assert not hasattr(sem_flag, "no_only_synced_lyrics")
    script = completion.gerar("bash")
    assert "--only-synced-lyrics" in script
    assert "--no-only-synced-lyrics" in script
    script = completion.gerar("fish")
    assert "-l only-synced-lyrics" in script
    assert "-l no-only-synced-lyrics" in script


@pytest.mark.unit
def test_tabela_completar_acrescenta_true_e_false_antigo_ignorado_na_leitura():
    assert config_padroes.CONFIG_PADROES["only_synced_lyrics"] == "true"
    chave = config_padroes.TABELA["only_synced_lyrics"]
    assert chave.padrao == "true"
    assert chave.completavel is True
    nomes = [extra.nome for extra in config_padroes.EXTRAS_QOBUZ]
    assert nomes.count("only_synced_lyrics") == 1

    cfg = _config()
    assert config_padroes.faltando(cfg, "qobuz")["only_synced_lyrics"] == "true"
    acrescentadas = config_padroes.preencher(cfg["qobuz"])
    assert "only_synced_lyrics" in acrescentadas
    assert cfg["qobuz"]["only_synced_lyrics"] == "true"

    cfg = _config(only_synced_lyrics="false")
    assert "only_synced_lyrics" not in config_padroes.faltando(cfg, "qobuz")
    acrescentadas = config_padroes.preencher(cfg["qobuz"])
    assert "only_synced_lyrics" not in acrescentadas
    assert cfg["qobuz"]["only_synced_lyrics"] == "false"


@pytest.mark.unit
def test_preferencia_so_true_regra_absoluta():
    itens = [i for i in config_cmd._PREFERENCIAS if i["chave"] == "only_synced_lyrics"]
    assert len(itens) == 1
    assert itens[0]["opcoes"] == (("true", "Sim (sempre)"),)
    assert "regra absoluta" in itens[0]["rotulo"]
    assert config_cmd._valor_atual(_config(), "qobuz", "only_synced_lyrics") == "true"
    cfg = _config(only_synced_lyrics="false")
    assert config_cmd._valor_atual(cfg, "qobuz", "only_synced_lyrics") == "true"
    assert config_cmd.OPCOES_COM_LISTA["only_synced_lyrics"] == ("true",)


@pytest.mark.unit
def test_assistente_normaliza_false_antigo_para_true(tmp_path):
    caminho = tmp_path / "config.ini"
    caminho.write_text("[qobuz]\n", encoding="utf-8")
    estado = assistente._carregar_estado(str(caminho))
    assert estado.so_sincronizadas is True
    assistente._aplicar_respostas(estado)
    assert estado.get("only_synced_lyrics") == "true"

    caminho.write_text("[qobuz]\nonly_synced_lyrics = false\n", encoding="utf-8")
    estado = assistente._carregar_estado(str(caminho))
    assert estado.so_sincronizadas is True
    assistente._aplicar_respostas(estado)
    assert estado.get("only_synced_lyrics") == "true"


@pytest.mark.unit
def test_doctor_mostra_o_efetivo(tmp_path):
    caminho = tmp_path / "config.ini"
    caminho.write_text("[qobuz]\n", encoding="utf-8")
    detalhes = [c.detail for c in doctor.check_config(str(caminho))]
    assert any("only_synced_lyrics=true" in d for d in detalhes)

    caminho.write_text("[qobuz]\nonly_synced_lyrics = false\n", encoding="utf-8")
    detalhes = [c.detail for c in doctor.check_config(str(caminho))]
    assert any("only_synced_lyrics=true" in d for d in detalhes)
    assert any("false antigo ignorado" in d for d in detalhes)
    assert not any("only_synced_lyrics=false" in d for d in detalhes)


@pytest.mark.unit
def test_compat_nucleo_novo_com_chave_comum_nao_duplica(monkeypatch):
    """Se o ultra-core novo trouxer a chave comum (mesmo false/não
    completável), a tabela local não duplica e o padrão true manda."""
    import ultra_core.configuracao as nucleo_config

    if any(c.nome == "only_synced_lyrics" for c in nucleo_config.CHAVES_COMUNS):
        pytest.skip("núcleo instalado já tem a chave comum; override é o caminho")
    comum_futura = nucleo_config.ChaveConfig(
        "only_synced_lyrics", "bool", "false", completavel=False
    )
    monkeypatch.setattr(
        nucleo_config,
        "CHAVES_COMUNS",
        (*nucleo_config.CHAVES_COMUNS, comum_futura),
    )
    try:
        recarregado = importlib.reload(config_padroes)
        nomes = [extra.nome for extra in recarregado.EXTRAS_QOBUZ]
        assert nomes.count("only_synced_lyrics") == 1
        chave = recarregado.TABELA["only_synced_lyrics"]
        assert chave.padrao == "true"
        assert chave.completavel is True
        cfg = _config()
        assert recarregado.faltando(cfg, "qobuz")["only_synced_lyrics"] == "true"
        cfg = _config(only_synced_lyrics="false")
        assert "only_synced_lyrics" not in recarregado.faltando(cfg, "qobuz")
        recarregado.preencher(cfg["qobuz"])
        assert cfg["qobuz"]["only_synced_lyrics"] == "false"
    finally:
        monkeypatch.undo()
        importlib.reload(config_padroes)


# ------------------------------------------------------------- comportamento
def _flac_minimo(caminho, letra=None):
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
    if letra is not None:
        from mutagen.flac import FLAC

        audio = FLAC(str(caminho))
        audio["LYRICS"] = letra
        audio.save()
    return caminho


def _engine_padrao():
    """Motor com as settings padrão (only_synced_lyrics=true)."""
    eng = LyricsEngine(session=MagicMock(), settings=QobuzDLSettings())
    assert eng.settings.only_synced_lyrics is True
    eng.PROVIDERS = ("_provider_qobuz",)
    eng._fetch_musixmatch_lyrics = lambda *a, **k: None
    eng.session.get = lambda *a, **k: MagicMock(status_code=404)
    return eng


def _buscar(eng, caminho, resposta_qobuz):
    return eng.fetch_and_inject(
        str(caminho),
        "Artist",
        "Track",
        "Album",
        save_lrc=False,
        embed_lyrics=True,
        qobuz_lyrics_response=resposta_qobuz,
    )


@pytest.mark.unit
def test_so_plana_nada_gravado_e_existente_preservada(tmp_path):
    from mutagen.flac import FLAC

    existente = "[00:01.00]letra sincronizada que já estava"
    caminho = _flac_minimo(tmp_path / "faixa.flac", existente)
    plana = {
        "original": {
            "lang": "en",
            "lines": [{"line": "Plain lyric without timestamps"}],
        }
    }
    resultado = _buscar(_engine_padrao(), caminho, plana)
    assert resultado["success"] is False
    assert FLAC(str(caminho))["LYRICS"] == [existente]
    assert not (tmp_path / "faixa.lrc").exists()


@pytest.mark.unit
def test_sincronizada_entra_no_padrao(tmp_path):
    from mutagen.flac import FLAC

    caminho = _flac_minimo(tmp_path / "faixa.flac")
    sincronizada = {
        "original": {
            "lang": "en",
            "lines": [
                {"start": 1000, "end": 3000, "line": "First line"},
                {"start": 4000, "end": 6000, "line": "Second line"},
            ],
        }
    }
    resultado = _buscar(_engine_padrao(), caminho, sincronizada)
    assert resultado["success"] is True
    assert resultado["synchronized"] is True
    letra = FLAC(str(caminho))["LYRICS"][0]
    assert "[00:01.000]First line" in letra
    assert "[00:04.000]Second line" in letra
