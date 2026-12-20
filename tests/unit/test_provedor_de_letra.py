"""`--provedor` / `lyrics_providers`: busca de letras só nas fontes escolhidas."""

from __future__ import annotations

import argparse
import configparser
from unittest.mock import MagicMock

import pytest

from qobuz_dl import commands, ui
from qobuz_dl import lyrics_engine as le
from qobuz_dl.lyrics_engine import LyricsCandidate, LyricsEngine
from qobuz_dl.provedores_letra import (
    PROVEDORES_DE_LETRA,
    normalizar_provedores_de_letra,
)
from qobuz_dl.settings import QobuzDLSettings

pytestmark = pytest.mark.unit

SYNC = "[00:01.00]linha um\n[00:05.00]linha dois"


# --- leitura dos nomes ------------------------------------------------------
@pytest.mark.parametrize(
    "entrada,esperado",
    [
        ("musixmatch", ("musixmatch",)),
        ("MusicMatch", ("musixmatch",)),  # erro de digitação comum
        ("binylyrics", ("binilyrics",)),
        ("LRC.RED", ("lrcred",)),
        ("better-lyrics", ("betterlyrics",)),
        ("lyrics-plus", ("lyricsplus",)),
        ("ku-gou", ("kugou",)),
        ("mxm", ("musixmatch",)),
        # sempre na ordem da cascata, sem repetir
        ("lrclib,musixmatch,musixmatch", ("musixmatch", "lrclib")),
        ("lrclib; qobuz", ("qobuz", "lrclib")),
        ("musixmatch lrclib", ("musixmatch", "lrclib")),
        (["lrclib", "binilyrics,qobuz"], ("qobuz", "binilyrics", "lrclib")),
        (("musixmatch",), ("musixmatch",)),
        ("", ()),
        ("   ", ()),
        (None, ()),
        ("todos", ()),
        ("musixmatch,all", ()),
    ],
)
def test_normalizar(entrada, esperado):
    assert normalizar_provedores_de_letra(entrada) == esperado


def test_normalizar_recusa_nome_desconhecido_e_lista_os_validos():
    with pytest.raises(ValueError) as erro:
        normalizar_provedores_de_letra("musixmatch,genius")
    texto = str(erro.value)
    assert "genius" in texto
    for nome in PROVEDORES_DE_LETRA:
        assert nome in texto


def test_os_nomes_batem_com_a_cascata_do_motor():
    assert (
        tuple(f"_provider_{n}" for n in PROVEDORES_DE_LETRA) == LyricsEngine.PROVIDERS
    )


# --- linha de comando -------------------------------------------------------
def _parse(*argv):
    return commands.qobuz_dl_args().parse_args(list(argv))


def test_lyrics_aceita_o_nome_e_o_apelido():
    assert _parse("lyrics", "--provedor", "musixmatch").lyrics_providers == [
        "musixmatch"
    ]
    assert _parse("lyrics", "--provedor", "musicmatch").lyrics_providers == [
        "musixmatch"
    ]


def test_opcao_repetida_e_lista_separada_por_virgula_somam():
    a = _parse("lyrics", "--provedor", "musixmatch,lrclib", "--provedor", "binylyrics")
    assert set(a.lyrics_providers) == {"musixmatch", "lrclib", "binilyrics"}


def test_o_download_tem_o_mesmo_nome_longo():
    a = _parse("dl", "https://play.qobuz.com/album/1", "--lyrics-provider", "mxm")
    assert a.lyrics_providers == ["musixmatch"]


def test_sem_a_opcao_o_atributo_nao_existe():
    assert not hasattr(_parse("lyrics"), "lyrics_providers")
    assert not hasattr(_parse("dl", "x"), "lyrics_providers")


def test_nome_invalido_na_linha_de_comando_e_recusado(capsys):
    with pytest.raises(SystemExit) as saida:
        _parse("lyrics", "--provedor", "genius")
    assert saida.value.code == 2
    erro = capsys.readouterr().err
    assert "provedor de letra" in erro and "desconhecido" in erro


def test_a_opcao_esta_no_lyrics_e_no_download():
    parser = commands.qobuz_dl_args()
    escolhas = next(a.choices for a in parser._actions if isinstance(a.choices, dict))
    for comando in ("lyrics", "dl"):
        opcoes = {o for a in escolhas[comando]._actions for o in a.option_strings}
        assert {"--provedor", "--lyrics-provider"} <= opcoes


# --- configuração (CLI > config.ini > padrão) -------------------------------
def _config(**valores):
    cfg = configparser.ConfigParser()
    cfg["qobuz"] = {k: str(v) for k, v in valores.items()}
    return cfg


def _settings(args=None, **ini):
    return QobuzDLSettings.from_arguments_configparser(
        args or argparse.Namespace(), _config(**ini)
    )


def test_padrao_usa_todas_as_fontes():
    assert QobuzDLSettings().lyrics_providers == ()
    assert _settings().lyrics_providers == ()


def test_config_ini_restringe():
    assert _settings(lyrics_providers="musixmatch, lrclib").lyrics_providers == (
        "musixmatch",
        "lrclib",
    )


def test_flag_vale_mais_que_o_config_ini():
    args = argparse.Namespace(lyrics_providers=["binilyrics"])
    assert _settings(args, lyrics_providers="musixmatch").lyrics_providers == (
        "binilyrics",
    )


def test_config_ini_invalido_avisa_e_volta_para_todas(monkeypatch):
    avisos: list[str] = []
    monkeypatch.setattr(ui, "warn", lambda msg, *a, **k: avisos.append(str(msg)))
    assert _settings(lyrics_providers="spotify").lyrics_providers == ()
    assert avisos and "lyrics_providers" in avisos[0] and "spotify" in avisos[0]


def test_construtor_normaliza_o_valor():
    s = QobuzDLSettings(lyrics_providers="MusicMatch")
    assert s.lyrics_providers == ("musixmatch",)


# --- motor: a cascata respeita a escolha ------------------------------------
def _motor(escolha=(), **dados):
    """Motor com todas as fontes trocadas por espiãs; `dados` = fontes com letra."""
    eng = LyricsEngine(
        session=MagicMock(), settings=QobuzDLSettings(lyrics_providers=escolha)
    )
    eng._inject_metadata = MagicMock(return_value=True)
    eng._save_lrc_file = MagicMock(return_value=True)
    eng._inject_instrumental_pauses = lambda t: t
    consultadas: list[str] = []

    def fonte(nome, rotulo):
        def _f(query):
            consultadas.append(nome)
            if nome in dados:
                return LyricsCandidate(SYNC, rotulo, True)
            return None

        return _f

    for provider in LyricsEngine.PROVIDERS:
        nome = provider.removeprefix("_provider_")
        rotulo = LyricsEngine.PROVIDER_LABELS[provider]
        setattr(eng, f"_provider_{nome}", fonte(nome, rotulo))
    return eng, consultadas


def _buscar(eng):
    return eng.fetch_and_inject("/m/a.flac", "Art", "Tit", "Alb")


@pytest.fixture(autouse=True)
def _sem_saida(monkeypatch):
    monkeypatch.setattr(le.tqdm, "write", lambda m: None)


def test_sem_escolha_percorre_a_cascata_inteira():
    eng, consultadas = _motor(lrclib=True)
    assert _buscar(eng)["success"] is True
    assert consultadas == [
        p.removeprefix("_provider_") for p in LyricsEngine.PROVIDERS[:9]
    ]


def test_so_musixmatch_nao_consulta_as_outras():
    eng, consultadas = _motor(("musixmatch",), musixmatch=True, qobuz=True)
    resultado = _buscar(eng)
    assert consultadas == ["musixmatch"]
    assert resultado["success"] is True
    assert resultado["source"] == "Musixmatch"


def test_so_uma_fonte_sem_letra_nao_cai_para_as_outras():
    """Escolheu o Musixmatch e ele não tem: não pode gravar a letra do LRCLIB."""
    eng, consultadas = _motor(("musixmatch",), lrclib=True)
    resultado = _buscar(eng)
    assert consultadas == ["musixmatch"]
    assert resultado["success"] is False
    eng._save_lrc_file.assert_not_called()
    eng._inject_metadata.assert_not_called()


def test_duas_fontes_seguem_a_ordem_da_cascata_e_nao_a_digitada():
    eng, consultadas = _motor(("lrclib", "binilyrics"), lrclib=True)
    assert _buscar(eng)["success"] is True
    assert consultadas == ["binilyrics", "lrclib"]


def test_a_escolha_respeita_o_PROVIDERS_da_instancia():
    eng, consultadas = _motor(("musixmatch",), musixmatch=True)
    eng.PROVIDERS = ("_provider_musixmatch",)  # como os testes antigos fazem
    assert _buscar(eng)["success"] is True
    assert consultadas == ["musixmatch"]


def test_ranking_de_unison_depende_do_formato_bilingue():
    assert le.lyrics_source_rank("Unison", bilingual=True) == le.RANK_BINILYRICS
    assert le.lyrics_source_rank("Unison", bilingual=False) == le.RANK_LRCLIB


def test_better_than_confere_se_unison_realmente_trouxe_traducao():
    eng = LyricsEngine(session=MagicMock(), settings=QobuzDLSettings())
    eng.PROVIDERS = ("_provider_unison",)
    eng._provider_unison = lambda _q: LyricsCandidate(SYNC, "Unison", True)
    eng._inject_metadata = MagicMock(return_value=True)
    eng._save_lrc_file = MagicMock(return_value=True)
    eng._inject_instrumental_pauses = lambda text: text
    result = eng.fetch_and_inject("/m/a.flac", "Art", "Tit", "Alb", better_than=5)
    assert result["success"] is False
    eng._inject_metadata.assert_not_called()


def test_settings_de_mentira_nao_restringe():
    """MagicMock como settings (testes antigos) não pode virar 'sem fonte'."""
    eng = LyricsEngine(session=MagicMock(), settings=MagicMock())
    assert eng._provedores_ativos() == tuple(LyricsEngine.PROVIDERS)
    assert LyricsEngine(session=MagicMock())._rotulo_restricao() == ""


def test_rotulo_da_restricao():
    eng, _ = _motor(("musixmatch",))
    assert eng._rotulo_restricao() == "Musixmatch"
    eng2, _ = _motor(("musixmatch", "lrclib"))
    assert eng2._rotulo_restricao() == "Musixmatch e LRCLIB"
    eng3, _ = _motor(("qobuz", "musixmatch", "lrclib"))
    assert eng3._rotulo_restricao() == "Qobuz, Musixmatch e LRCLIB"


def test_aviso_de_nenhuma_letra_diz_que_a_busca_foi_restrita(monkeypatch):
    saidas: list[str] = []
    monkeypatch.setattr(le.tqdm, "write", lambda m: saidas.append(str(m)))
    eng, _ = _motor(("musixmatch",))
    _buscar(eng)
    texto = "\n".join(saidas)
    assert "Nenhuma letra encontrada" in texto
    assert "Musixmatch" in texto and "--provedor" in texto


def test_aviso_sem_restricao_continua_igual(monkeypatch):
    saidas: list[str] = []
    monkeypatch.setattr(le.tqdm, "write", lambda m: saidas.append(str(m)))
    eng, _ = _motor(())
    _buscar(eng)
    assert "--provedor" not in "\n".join(saidas)
