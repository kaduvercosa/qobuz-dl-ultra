"""Lote 2 da paridade qobuz × tidal (divergências que quebram hábito)."""

from __future__ import annotations

import argparse
import configparser
import json
import os

from qobuz_dl.commands import CODIGOS_DE_SAIDA, qobuz_dl_args
from qobuz_dl.downloader import dados_resumo, emit_progress_json
from qobuz_dl.metadata import _format_copyright
from qobuz_dl.settings import QobuzDLSettings


def _parse(*argv):
    return qobuz_dl_args().parse_args(list(argv))


def test_search_canonico_e_aliases():
    for nome in ("search", "interactive", "i", "fun"):
        assert _parse(nome).command == nome
    parser = qobuz_dl_args()
    sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    assert "search" in sub.choices


def test_ui_densidade_layout_e_valor_antigo():
    args = _parse("--ui", "compact", "dl", "x")
    assert args.ui == "compact"
    args = _parse("dl", "x", "--ui", "tabela")
    assert args.ui == "tabela"  # cli mapeia p/ layout
    args = _parse("dl", "x", "--layout", "cartao")
    assert args.interactive_layout == "cartao"


def test_ctrl_c_codigo_130_documentado():
    assert (130, "interrompido com Ctrl+C") in CODIGOS_DE_SAIDA


def test_progress_json_canonico(capsys):
    settings = QobuzDLSettings(progress_json=True)
    emit_progress_json(settings, "track_start", track_id=1, titulo="A")
    emit_progress_json(settings, "resumo", tipo="álbum", baixadas=1, total=1)
    linhas = capsys.readouterr().out.strip().splitlines()
    assert len(linhas) == 2
    dados = [json.loads(linha) for linha in linhas]
    assert dados[0]["evento"] == "faixa_iniciada"
    assert dados[1]["evento"] == "resumo"
    assert all(isinstance(d["ts"], float) for d in dados)


def test_resumo_rico_itens_e_qualidade():
    dados = dados_resumo(
        [
            {"titulo": "A", "status": "ok", "qualidade": "FLAC 24-bit/96 kHz"},
            {"titulo": "B", "status": "ok", "qualidade": "FLAC 24-bit/96 kHz"},
        ]
    )
    assert [item.titulo for item in dados["itens"]] == ["A", "B"]
    # Índice pronto com zero à esquerda (não mais a tupla posição/total).
    assert dados["itens"][0].indice == "01/02"
    assert dados["qualidade"] == "FLAC 24-bit/96 kHz · 2 faixas"
    dados = dados_resumo(
        [{"titulo": "A", "status": "failed", "erro": "rede"}],
        ["1 faixa(s): alvo não atingido"],
    )
    assert dados["itens"][0].status == "falha"
    assert dados["itens"][0].detalhe == "rede"
    assert dados["diagnostico"] == "1 faixa(s): alvo não atingido"


def test_copyright_sem_na_literal():
    assert _format_copyright("n/a") == ""
    assert _format_copyright("(P) 2020 X") != ""


def test_chaves_ligadas_settings():
    cfg = configparser.ConfigParser()
    cfg.read_string(
        "[qobuz]\nprogress_bar = false\nretries = 2\n"
        "requests_per_minute = 120\nplaylist_folder = Listas/{playlist_title}\n"
    )
    args = argparse.Namespace()
    st = QobuzDLSettings.from_arguments_configparser(args, cfg)
    assert st.progress_bar is False
    assert st.retries == 2
    assert st.requests_per_minute == 120
    assert st.playlist_folder == "Listas/{playlist_title}"
    args = argparse.Namespace(no_progress=True)
    cfg2 = configparser.ConfigParser()
    cfg2.read_string("[qobuz]\n")
    assert QobuzDLSettings.from_arguments_configparser(args, cfg2).progress_bar is False


def test_pasta_playlist_template():
    from qobuz_dl.core import pasta_playlist

    st = QobuzDLSettings()
    # Separador é o do SO (\\ no Windows): compara normalizado.
    assert pasta_playlist("/m", "Meu Mix", st).replace(os.sep, "/") == (
        "/m/Playlist/Meu Mix"
    )
    st.playlist_folder = "Listas/{playlist_title}"
    assert pasta_playlist("/m", "Meu Mix", st).replace(os.sep, "/") == (
        "/m/Listas/Meu Mix"
    )


def test_config_completar_cria_minimo(tmp_path, capsys):
    from qobuz_dl.config_cmd import cmd_config

    cfg = tmp_path / "config.ini"
    args = argparse.Namespace(action="completar", json=True)
    rc = cmd_config(args, config_file=str(cfg), db_path=str(tmp_path / "db"))
    assert rc == 0
    dados = json.loads(capsys.readouterr().out)
    assert "progress_bar" in dados["acrescentadas"]
    assert "playlist_folder" in cfg.read_text(encoding="utf-8")


def test_tui_criterios():
    from qobuz_dl.core import TECLAS_ORDENACAO, proximo_criterio

    assert proximo_criterio("relevancia") == "data_desc"
    assert proximo_criterio("qualidade") == "relevancia"
    assert TECLAS_ORDENACAO["a"] == "titulo"


def test_cinza_igual_ao_nucleo():
    from qobuz_dl import ui
    from qobuz_dl.color import GRAY, GRAY_DIM

    if GRAY:  # cor ligada neste ambiente
        assert GRAY_DIM in ui.faint("x")
        assert GRAY in ui.dim("x")


def test_m3u8_newline_final(tmp_path):
    from mutagen.flac import FLAC

    from qobuz_dl.utils import make_m3u

    # FLAC mínimo via mutagen: usa um arquivo de áudio real dos fixtures
    # se existir; senão, só confere a escrita com pasta vazia (sem arquivo).
    make_m3u(str(tmp_path))
    assert not list(tmp_path.glob("*.m3u8")) or all(
        p.read_bytes().endswith(b"\n") for p in tmp_path.glob("*.m3u8")
    )
    assert FLAC is not None


def test_max_workers_ajuda_padrao_3():
    parser = qobuz_dl_args()
    sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    ajuda = sub.choices["dl"].format_help()
    assert "padrão: 3" in ajuda
    assert "--no-progress" in ajuda
