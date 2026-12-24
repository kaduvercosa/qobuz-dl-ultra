"""Config unificada (ultra-core 0.4.0): chaves canônicas com migração das
antigas, sem mudar o que `config completar` acrescenta nem o comportamento
de quem já tem config.ini."""

import configparser
from types import SimpleNamespace

from qobuz_dl import cli, config_cmd
from qobuz_dl.config_padroes import (
    CONFIG_PADROES,
    TABELA,
    faltando,
    valor_bool,
    valor_texto,
)
from qobuz_dl.settings import QobuzDLSettings


def _cfg(texto):
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read_string(texto)
    return cfg


def _settings(texto, **args):
    base = dict(directory=None, quality=None)
    base.update(args)
    return QobuzDLSettings.from_arguments_configparser(
        SimpleNamespace(**base), _cfg(texto)
    )


def test_canonicas_migram_das_antigas():
    cfg = _cfg(
        "[qobuz]\ndefault_quality = 6\ndefault_folder = Musicas\n"
        "no_fallback = true\nno_cover = true\nno_lrc_files = true\n"
        "cover_size = 600\n"
    )
    assert valor_texto(cfg, "qobuz", "quality") == "6"
    assert valor_texto(cfg, "qobuz", "directory") == "Musicas"
    assert valor_bool(cfg, "qobuz", "allow_quality_fallback", True) is False
    assert valor_bool(cfg, "qobuz", "save_cover_file", True) is False
    assert valor_bool(cfg, "qobuz", "save_lrc", True) is False
    assert valor_texto(cfg, "qobuz", "embedded_art_size") == "600"
    assert valor_texto(cfg, "qobuz", "saved_art_size") == "600"
    # embed_art NÃO migra de no_cover (aqui no_cover é não salvar o arquivo).
    assert valor_texto(cfg, "qobuz", "embed_art") is None


def test_canonica_manda_sobre_antiga():
    cfg = _cfg("[qobuz]\nquality = 27\ndefault_quality = 6\n")
    assert valor_texto(cfg, "qobuz", "quality") == "27"


def test_settings_le_canonicas_e_antigas():
    novo = _settings(
        "[qobuz]\nquality = 7\ndirectory = Pasta\n"
        "allow_quality_fallback = false\nsave_cover_file = false\n"
        "save_lrc = false\nlyrics = false\ndelay = 1.5\n"
    )
    assert novo.default_quality == "7"
    assert novo.default_folder == "Pasta"
    assert novo.no_fallback is True
    assert novo.no_cover is True
    assert novo.lrc_files is False
    assert novo.embed_lyrics is False
    assert novo.delay == 1.5

    antigo = _settings(
        "[qobuz]\ndefault_quality = 6\nno_fallback = true\nno_cover = true\n"
        "no_lrc_files = true\nembed_lyrics = false\n"
    )
    assert antigo.default_quality == "6"
    assert antigo.no_fallback is True
    assert antigo.no_cover is True
    assert antigo.lrc_files is False
    assert antigo.embed_lyrics is False
    assert antigo.delay == 0


def test_fetch_lyrics_sozinho_nao_desliga_embed():
    s = _settings("[qobuz]\nfetch_lyrics = false\n")
    assert s.embed_lyrics is True


def test_completar_continua_o_mesmo_e_respeita_cover_size():
    cfg = _cfg("[qobuz]\ncover_size = 600\n")
    faltam = faltando(cfg, "qobuz")
    assert "embedded_art_size" not in faltam
    assert "saved_art_size" not in faltam
    assert set(faltam) <= set(CONFIG_PADROES)
    # Nenhuma chave canônica nova entra no completar.
    assert not ({"quality", "lyrics", "save_lrc", "delay"} & set(faltam))


def test_multiple_disc_padrao_historico():
    assert (
        TABELA["multiple_disc_track_format"].padrao
        == CONFIG_PADROES["multiple_disc_track_format"]
    )
    assert "{disc_number}" in CONFIG_PADROES["multiple_disc_track_format"]


def test_get_canonica_e_set_conhecida_cria(tmp_path, capsys):
    ini = tmp_path / "config.ini"
    ini.write_text("[qobuz]\ndefault_quality = 27\nno_fallback = false\n")
    args = SimpleNamespace(
        action="get", key="quality", value=None, nova=False, json=False
    )
    assert config_cmd.cmd_config(args, config_file=str(ini), db_path="") == 0
    assert capsys.readouterr().out.strip() == "27"
    args = SimpleNamespace(
        action="get", key="allow_quality_fallback", value=None, nova=False, json=False
    )
    assert config_cmd.cmd_config(args, config_file=str(ini), db_path="") == 0
    assert capsys.readouterr().out.strip() == "true"
    args = SimpleNamespace(
        action="set", key="max_workers", value="5", nova=False, json=False
    )
    assert config_cmd.cmd_config(args, config_file=str(ini), db_path="") == 0
    assert "max_workers = 5" in ini.read_text()
    args = SimpleNamespace(
        action="set", key="max_workers", value="0", nova=False, json=False
    )
    assert config_cmd.cmd_config(args, config_file=str(ini), db_path="") == 1
    assert "max_workers = 5" in ini.read_text()


def test_wizard_accent_preset_e_nao(monkeypatch, capsys):
    respostas = iter(["2", "não"])
    monkeypatch.setattr("builtins.input", lambda _p="": next(respostas))
    assert cli._pick_accent_color() == "180;140;255"
    saida = capsys.readouterr().out
    assert "Cor salva:" in saida and "Roxo Lavanda" in saida


def test_wizard_accent_personalizada_e_recomeco(monkeypatch):
    respostas = iter(["9", "abc", "10,20,30", "n", "", ""])
    monkeypatch.setattr("builtins.input", lambda _p="": next(respostas))
    assert cli._pick_accent_color() == "95;168;211"


def test_destino_explicito_so_com_flag_directory():
    # Parser real preenche directory com o config: só -d digitado marca.
    from qobuz_dl.commands import qobuz_dl_args

    parser = qobuz_dl_args(default_folder="Musicas")
    sem_flag = parser.parse_args(["dl", "https://open.qobuz.com/track/1"])
    assert sem_flag.directory == "Musicas"
    assert sem_flag.destino_explicito is False
    com_flag = parser.parse_args(
        ["dl", "-d", "/viagem", "https://open.qobuz.com/track/1"]
    )
    assert com_flag.destino_explicito is True
    assert (
        _settings(
            "[qobuz]\ndirectory = Musicas\n", destino_explicito=True
        ).destino_explicito
        is True
    )
