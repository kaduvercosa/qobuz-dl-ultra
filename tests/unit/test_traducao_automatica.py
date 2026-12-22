"""Tradução automática opt-in: config, CLI, assistente e retroativo.

Padrão desligado; só liga por escolha explícita (config, flag ou
assistente com aviso). O motor é do ultra-core; aqui vale a parte do
programa, tolerando o núcleo publicado antigo sem o recurso.
"""

import argparse
import configparser
import struct

import pytest

from qobuz_dl import commands, retro_tagger
from qobuz_dl.auxiliares import assistente
from qobuz_dl.configuracao import config_cmd, config_padroes
from qobuz_dl.downloads.downloader import _build_letras_report
from qobuz_dl.settings import QobuzDLSettings


def _config(**valores):
    cfg = configparser.ConfigParser()
    cfg["qobuz"] = {k: str(v) for k, v in valores.items()}
    return cfg


@pytest.mark.unit
def test_padrao_desligado_e_config_liga():
    assert QobuzDLSettings().lyrics_auto_translation is False
    s = QobuzDLSettings.from_arguments_configparser(argparse.Namespace(), _config())
    assert s.lyrics_auto_translation is False
    cfg = _config(lyrics_auto_translation="true")
    s = QobuzDLSettings.from_arguments_configparser(argparse.Namespace(), cfg)
    assert s.lyrics_auto_translation is True


@pytest.mark.unit
def test_flag_liga_so_na_sessao():
    args = argparse.Namespace(lyrics_auto_translation=True)
    s = QobuzDLSettings.from_arguments_configparser(args, _config())
    assert s.lyrics_auto_translation is True
    parser = commands.qobuz_dl_args()
    assert parser.parse_args(
        ["dl", "x", "--lyrics-auto-translation"]
    ).lyrics_auto_translation
    assert not hasattr(parser.parse_args(["dl", "x"]), "lyrics_auto_translation")
    assert parser.parse_args(
        ["lyrics", "--lyrics-auto-translation"]
    ).lyrics_auto_translation
    assert parser.parse_args(
        ["watch", "--lyrics-auto-translation"]
    ).lyrics_auto_translation


@pytest.mark.unit
def test_chave_completavel_e_preferencia_com_aviso():
    assert config_padroes.CONFIG_PADROES["lyrics_auto_translation"] == "false"
    assert "lyrics_auto_translation" in config_padroes.TABELA
    itens = [
        i for i in config_cmd._PREFERENCIAS if i["chave"] == "lyrics_auto_translation"
    ]
    assert len(itens) == 1
    assert "Google Tradutor web não oficial" in itens[0]["rotulo"]
    assert itens[0]["opcoes"][0] == ("false", "Não")


@pytest.mark.unit
def test_assistente_preserva_e_desliga_sem_letras(tmp_path):
    cfg = tmp_path / "config.ini"
    cfg.write_text(
        "[qobuz]\nlyrics_auto_translation = true\nfetch_translation = true\n",
        encoding="utf-8",
    )
    estado = assistente._carregar_estado(str(cfg))
    assert estado.traducao_automatica is True
    estado.letras = True
    estado.traducao = True
    assistente._aplicar_respostas(estado)
    assert estado.get("lyrics_auto_translation") == "true"
    estado.letras = False
    assistente._aplicar_respostas(estado)
    assert estado.get("lyrics_auto_translation") == "false"


@pytest.mark.unit
def test_retro_reconhece_automatica_no_comment(tmp_path):
    from mutagen.flac import FLAC

    caminho = tmp_path / "faixa.flac"
    # FLAC mínimo válido para o mutagen gravar tags.
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
    audio = FLAC(str(caminho))
    audio["LYRICS"] = "[00:01.00]hello\n[00:01.00]olá\n"
    audio["LYRICS_SOURCE"] = "LrcRed"
    audio["LYRICS_LANG"] = "en+pt"
    audio["LYRICS_BILINGUAL"] = "1"
    audio["COMMENT"] = (
        "Letra: LrcRed (sincronizada, bilíngue EN+PT, tradução automática)"
    )
    audio.save()
    estado = retro_tagger.inspect_existing_lyrics(str(caminho))
    assert estado["is_bilingual"] is True
    assert estado["translation_kind"] == "automatica"
    # Automática não conta como humana no rank (LrcRed humano seria 3;
    # automática também 3 pela fonte, sem impulso de bilíngue).
    assert retro_tagger._rank_letra_atual(estado) == retro_tagger.RANK_BINILYRICS
    assert "tradução automática" in retro_tagger._descrever_letra(estado)


@pytest.mark.unit
def test_rank_automatica_musixmatch_sem_impulso():
    estado = {
        "has_lyrics": True,
        "is_synced": True,
        "is_bilingual": True,
        "source": "Musixmatch",
        "translation_kind": "automatica",
    }
    humano = dict(estado, translation_kind="humana")
    assert retro_tagger._rank_letra_atual(humano) == retro_tagger.RANK_BINILYRICS
    assert retro_tagger._rank_letra_atual(estado) > retro_tagger.RANK_BINILYRICS


@pytest.mark.unit
def test_relatorio_registra_tipo_traducao():
    rel = _build_letras_report(
        {
            "success": True,
            "synchronized": True,
            "bilingual": True,
            "language": "en+pt",
            "source": "LrcRed",
            "translation_kind": "automatica",
        },
        "pt",
        None,
    )
    assert rel["tipo_traducao"] == "automatica"
    assert "tradução automática" in retro_tagger._descrever_resultado(
        {"synchronized": True, "bilingual": True, "translation_kind": "automatica"}
    )


@pytest.mark.unit
def test_lrc_sozinho_tipo_desconhecido_nao_humana(tmp_path):
    caminho = tmp_path / "faixa.flac"
    caminho.write_bytes(b"fLaC")
    (tmp_path / "faixa.lrc").write_text(
        "[by:Qobuz]\n[la:en+pt]\n[00:01.00]hello\n[00:01.00]olá\n",
        encoding="utf-8",
    )
    estado = retro_tagger.inspect_existing_lyrics(str(caminho))
    assert estado["is_bilingual"] is True
    assert estado["translation_kind"] == ""
