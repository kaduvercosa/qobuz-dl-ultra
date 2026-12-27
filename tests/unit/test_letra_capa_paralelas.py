"""Letra e capa em paralelo com o áudio (paridade tidal/deezer).

Antes, só o JSON de letras do Qobuz era paralelo: a cascata externa
de provedores só começava depois do download+tags e somava inteira
ao tempo da faixa. Agora a busca da letra é pré-busca capturada (sem
gravar/imprimir) e a entrega acontece no pós; a capa resolve ANTES
do áudio (informação primeiro, prazo nomeado sem travar o lote).
"""

import argparse
import configparser
import threading
import time
from unittest.mock import MagicMock

import pytest

from qobuz_dl import lyrics_engine as le
from qobuz_dl.configuracao.settings import QobuzDLSettings
from qobuz_dl.lyrics_engine import LyricsCandidate, LyricsEngine

pytestmark = pytest.mark.unit

SYNC = "[00:01.00]linha um\n[00:05.00]linha dois"


def _engine():
    eng = LyricsEngine(session=MagicMock())
    eng._inject_metadata = MagicMock(return_value=True)
    eng._save_lrc_file = MagicMock(return_value=True)
    eng._inject_instrumental_pauses = lambda t: t
    return eng


def test_prefetch_busca_sem_gravar_nem_imprimir(monkeypatch):
    saidas = []
    monkeypatch.setattr(le.tqdm, "write", lambda m: saidas.append(m))
    eng = _engine()
    eng.PROVIDERS = ("fonte",)
    eng.fonte = lambda query: LyricsCandidate(SYNC, "LRCLIB", True)

    captura = eng.buscar_letra_prefetch(
        file_path="/m/a.flac", artist="Art", track="Tit", album="Alb"
    )

    assert captura is not None and captura["tipo"] == "entrega"
    assert saidas == []  # nada impresso durante o download
    eng._inject_metadata.assert_not_called()  # nada gravado ainda

    resultado = eng.entregar_letra_prefetch(captura, file_path="/m/a.flac")
    assert resultado["success"] is True
    assert resultado["source"] == "LRCLIB"
    assert resultado["synchronized"] is True
    eng._inject_metadata.assert_called_once()
    assert any("LRCLIB" in linha for linha in saidas)


def test_prefetch_sem_letra_nao_repete_rede_e_avisa_na_entrega(monkeypatch):
    saidas = []
    monkeypatch.setattr(le.tqdm, "write", lambda m: saidas.append(m))
    eng = _engine()
    chamadas = []

    def fonte(query):
        chamadas.append(1)
        return None

    eng.PROVIDERS = ("fonte",)
    eng.fonte = fonte

    captura = eng.buscar_letra_prefetch(
        file_path="/m/a.flac", artist="Art", track="Tit", album="Alb"
    )
    assert captura["tipo"] == "sem_letra"
    assert saidas == []

    resultado = eng.entregar_letra_prefetch(captura, file_path="/m/a.flac")
    assert resultado["success"] is False
    assert chamadas == [1]  # entrega não consulta a fonte de novo
    assert any("Nenhuma letra" in linha for linha in saidas)


def test_prefetch_roda_junto_com_outro_trabalho():
    # Determinístico: a fonte só responde quando o "download" libera;
    # se a pré-busca fosse sequencial depois dele, travaria aqui.
    eng = _engine()
    liberado = threading.Event()

    def fonte(query):
        assert liberado.wait(timeout=5)
        return LyricsCandidate(SYNC, "LRCLIB", True)

    eng.PROVIDERS = ("fonte",)
    eng.fonte = fonte
    resultado = {}
    fio = threading.Thread(
        target=lambda: resultado.update(
            captura=eng.buscar_letra_prefetch(
                file_path="/m/a.flac", artist="Art", track="Tit", album="Alb"
            )
        )
    )
    fio.start()
    time.sleep(0.05)  # "download" em andamento, letra já buscando
    liberado.set()
    fio.join(timeout=5)
    assert not fio.is_alive()
    assert resultado["captura"]["tipo"] == "entrega"


def test_fetch_and_inject_descarta_api_nova_com_nucleo_antigo(monkeypatch):
    # ultra-core 0.10.6 (PyPI) não tem total_budget/on_provider:
    # passar os argumentos novos não pode quebrar (fallback).
    saidas = []
    monkeypatch.setattr(le.tqdm, "write", lambda m: saidas.append(m))
    eng = _engine()
    eng.PROVIDERS = ("fonte",)
    eng.fonte = lambda query: LyricsCandidate(SYNC, "LRCLIB", True)
    resultado = eng.fetch_and_inject(
        "/m/a.flac",
        "Art",
        "Tit",
        "Alb",
        total_budget=45,
        on_provider=lambda rotulo: None,
    )
    assert resultado["success"] is True


def _settings(args, **config_kw):
    cfg = configparser.ConfigParser()
    cfg["qobuz"] = {k: str(v) for k, v in config_kw.items()}
    return QobuzDLSettings.from_arguments_configparser(args, cfg)


def test_flags_negativas_desligam_na_sessao_mesmo_com_config_true():
    # Dois estados (paridade deezer): config true + flag negativa = off;
    # config false + flag positiva = on; sem flag vale o config.
    args = argparse.Namespace(
        no_embed_art=True,
        no_og_cover=True,
        no_lyrics_auto_translation=True,
    )
    s = _settings(
        args, embed_art="true", og_cover="true", lyrics_auto_translation="true"
    )
    assert s.embed_art is False
    assert s.cover_og_quality is False
    assert s.lyrics_auto_translation is False

    args = argparse.Namespace(embed_art=True, og_cover=True)
    s = _settings(args, embed_art="false", og_cover="false")
    assert s.embed_art is True
    assert s.cover_og_quality is True

    s = _settings(argparse.Namespace(), embed_art="false", og_cover="true")
    assert s.embed_art is False
    assert s.cover_og_quality is True


def test_prefetch_concorrente_mesmo_motor_nao_grava_antes_da_entrega(monkeypatch):
    # Regressão devin PR #138: duas primeiras pré-buscas em paralelo
    # no mesmo motor não podem gravar a letra antes da entrega.
    saidas = []
    monkeypatch.setattr(le.tqdm, "write", lambda m: saidas.append(m))
    eng = _engine()
    barreira = threading.Barrier(2)

    def fonte(query):
        barreira.wait(timeout=5)
        return LyricsCandidate(SYNC, "LRCLIB", True)

    eng.PROVIDERS = ("fonte",)
    eng.fonte = fonte
    capturas = {}
    fios = [
        threading.Thread(
            target=lambda n=n: capturas.update(
                {
                    n: eng.buscar_letra_prefetch(
                        file_path=f"/m/{n}.flac",
                        artist="Art",
                        track=f"Tit{n}",
                        album="Alb",
                    )
                }
            )
        )
        for n in (1, 2)
    ]
    for fio in fios:
        fio.start()
    for fio in fios:
        fio.join(timeout=10)
    assert all(not fio.is_alive() for fio in fios)
    assert capturas[1]["tipo"] == capturas[2]["tipo"] == "entrega"
    eng._inject_metadata.assert_not_called()
    assert saidas == []


def test_entrega_buffer_e_erro_sem_letra(monkeypatch):
    saidas = []
    monkeypatch.setattr(le.tqdm, "write", lambda m: saidas.append(m))
    eng = _engine()

    def fonte(query):
        raise RuntimeError("rede caiu")

    eng.PROVIDERS = ("fonte",)
    eng.fonte = fonte
    captura = eng.buscar_letra_prefetch(
        file_path="/m/a.flac", artist="Art", track="Tit", album="Alb"
    )
    resultado = eng.entregar_letra_prefetch(
        captura, file_path="/m/a.flac", buffer_output=True
    )
    assert resultado["success"] is False
    assert resultado["error"] == "rede caiu"
    assert any("rede caiu" in linha for linha in saidas)


def test_ordem_da_cascata_de_letras_e_a_compartilhada():
    # Ordem/prioridade oficial (qobuz = tidal, trocando só a fonte
    # nativa da plataforma; deezer deve seguir a mesma): nativa,
    # LrcRed, BetterLyrics, BiniLyrics, Musixmatch, Unison,
    # LyricsPlus, SimpMusic, LRCLIB, KuGou, Megalobiz.
    assert LyricsEngine.PROVIDERS == (
        "_provider_qobuz",
        "_provider_lrcred",
        "_provider_betterlyrics",
        "_provider_binilyrics",
        "_provider_musixmatch",
        "_provider_unison",
        "_provider_lyricsplus",
        "_provider_simpmusic",
        "_provider_lrclib",
        "_provider_kugou",
        "_provider_megalobiz",
    )
    # Quem pode segurar reserva esperando tradução humana e quem é
    # consultado com reserva na mão (tradução humana vence; Google
    # opt-in só na entrega, depois da cascata humana).
    assert LyricsEngine.TRANSLATION_SEEKERS == (
        "_provider_qobuz",
        "_provider_lrcred",
        "_provider_betterlyrics",
        "_provider_binilyrics",
        "_provider_musixmatch",
        "_provider_unison",
    )
    assert LyricsEngine.TRANSLATING_PROVIDERS == LyricsEngine.TRANSLATION_SEEKERS
    # Orçamento de espera por fonte (cooldown/retries), não teto total.
    assert le.LYRICS_NETWORK_BUDGET == 15.0


def test_capa_primeiro_antes_do_audio_prazo_e_falha(monkeypatch, capsys):
    import asyncio

    from qobuz_dl.downloads import downloader as dl_mod

    monkeypatch.setattr(dl_mod, "PRAZO_CAPA_ANTES_AUDIO_S", 0.05)

    async def cenario():
        ordem = []

        async def capa():
            await asyncio.sleep(0.01)
            ordem.append("capa")
            return "Apple"

        origem = await dl_mod.aguardar_capa_antes_audio(asyncio.ensure_future(capa()))
        ordem.append("audio")
        assert origem == "Apple"
        assert ordem == ["capa", "audio"]  # capa conclui antes do áudio

        async def capa_lenta():
            await asyncio.sleep(0.3)
            ordem.append("capa-lenta")
            return "Qobuz"

        tarefa = asyncio.ensure_future(capa_lenta())
        assert await dl_mod.aguardar_capa_antes_audio(tarefa) is None
        ordem.append("audio-sem-esperar")  # prazo: lote não trava
        await tarefa

        async def capa_falha():
            raise RuntimeError("sem capa")

        tarefa = asyncio.ensure_future(capa_falha())
        assert await dl_mod.aguardar_capa_antes_audio(tarefa) is None
        assert await dl_mod.aguardar_capa_antes_audio(None) is None
        return ordem

    ordem = asyncio.run(cenario())
    assert ordem.index("audio-sem-esperar") < ordem.index("capa-lenta")
    assert "áudio começou sem esperar" in capsys.readouterr().out
