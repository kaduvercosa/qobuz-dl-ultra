"""Progresso escalonado ORDENADO do Atalho (aprovado 2026-12-25).

Buffer por item: um item por vez, passo a passo e completo, na ordem
total do álbum/playlist/fila (faixas e vídeos na mesma numeração
geral), 1 s por tela <= 32, sem intercalar no paralelo e sem travar
o download; nenhuma etapa é descartada por atraso. Matriz: faixa/
álbum/playlist/vídeo/misto/multi-disco/já existia/sem letra/falha/
espera/fila/retry/100+/timing/heartbeat.
"""

from __future__ import annotations

import pytest

from qobuz_dl import atalho, events, fila, progresso_bytes

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _limpo():
    events.reiniciar()
    progresso_bytes.reiniciar()
    yield
    events.reiniciar()
    progresso_bytes.reiniciar()


def _novo(agora, **kw):
    a = atalho.Atalho(executar=lambda c: 0, relogio=lambda: agora[0], **kw)
    events.assinar(a.ao_evento)
    return a


def _drenar(a, agora, passos=30):
    telas = []
    for _ in range(passos):
        tela = a.titulo()
        if telas and tela == telas[-1] and not a._telas:
            break
        telas.append(tela)
        agora[0] += atalho.TELA_ETAPA_S
    assert all(len(t) <= 32 for t in telas), telas
    return telas


def test_album_sequencial_etapas_na_ordem_com_nome():
    agora = [100.0]
    a = _novo(agora, concorrencia=1)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 10)
    for fase in ("baixando", "capa", "letra"):
        events.fase("/m/A", 1, "t1", "Primeira", fase=fase)
    # Resultado da letra num evento só: provedor + sincronizada na
    # mesma tela (nunca fonte e depois sincronia separadas).
    events.fase(
        "/m/A",
        1,
        "t1",
        "Primeira",
        fase="letra",
        detalhe="LrcRed",
        provedor="LrcRed",
        sincronizada=True,
    )
    events.fase("/m/A", 1, "t1", "Primeira", fase="tags")
    events.faixa("/m/A", 1, "t1", "Primeira", "Artista", "concluido")
    events.fase("/m/A", 2, "t2", "Segunda", fase="baixando")
    assert _drenar(a, agora) == [
        "[01/10] Primeira - Download",
        "[01/10] Primeira - Capa",
        "[01/10] Primeira - Letra",
        "Primeira - LRCRED - sincronizada",
        "[01/10] Primeira - Tags",
        "[01/10] Primeira - Pronta ✓",
        "[02/10] Segunda - Download",
    ]


def test_faixa_avulsa_sequencial_com_percentual():
    agora = [100.0]
    a = _novo(agora, concorrencia=1)
    events.lancamento_iniciado("/m/F", "faixa", "Solta", "Artista", "1", 1)
    events.fase("/m/F", 1, "t1", "Solta", fase="baixando")
    progresso_bytes.registrar("/m/F/01", 62, 100)
    assert a.titulo() == "[01/1] Solta - Download 62%"
    progresso_bytes.concluir("/m/F/01")
    events.fase("/m/F", 1, "t1", "Solta", fase="letra", detalhe="sem_letra")
    events.faixa("/m/F", 1, "t1", "Solta", "Artista", "concluido")
    agora[0] += atalho.TELA_ETAPA_S
    assert a.titulo() == "[01/1] Solta - Sem letra"
    agora[0] += atalho.TELA_ETAPA_S
    assert a.titulo() == "[01/1] Solta - Pronta ✓"


def test_paralelo_eventos_intercalados_exibicao_ordenada_sem_percentual():
    agora = [100.0]
    a = _novo(agora, concorrencia=5)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 10)
    events.fase("/m/A", 1, "t1", "Um", fase="baixando")
    events.fase("/m/A", 2, "t2", "Dois", fase="baixando")
    events.fase("/m/A", 3, "t3", "Três", fase="baixando")
    events.fase("/m/A", 1, "t1", "Um", fase="letra")
    events.fase("/m/A", 4, "t4", "Quatro", fase="baixando")
    events.fase("/m/A", 2, "t2", "Dois", fase="tags")
    # Conclusão fora de ordem: 3 e 4 prontas antes da 1.
    events.faixa("/m/A", 3, "t3", "Três", "Artista", "concluido")
    events.faixa("/m/A", 4, "t4", "Quatro", "Artista", "concluido")
    events.faixa("/m/A", 1, "t1", "Um", "Artista", "concluido")
    events.faixa("/m/A", 2, "t2", "Dois", "Artista", "concluido")
    progresso_bytes.registrar("/m/A/02", 50, 100)
    progresso_bytes.registrar("/m/A/03", 50, 100)
    telas = _drenar(a, agora)
    assert telas == [
        "[01/10] Um - Download",
        "[01/10] Um - Letra",
        "[01/10] Um - Pronta ✓",
        "[02/10] Dois - Download",
        "[02/10] Dois - Tags",
        "[02/10] Dois - Pronta ✓",
        "[03/10] Três - Download",
        "[03/10] Três - Pronta ✓",
        "[04/10] Quatro - Download",
        "[04/10] Quatro - Pronta ✓",
    ]
    assert not any("%" in t for t in telas)


def test_playlist_posicao_e_capa_uma_vez_por_album():
    agora = [100.0]
    a = _novo(agora, concorrencia=1)
    events.lancamento_iniciado("/m/P", "playlist", "Minha", "", "1", 10)
    events.fase("/m/P", "", "", "Álbum Um", fase="capa")
    events.fase("/m/P", "", "", "Álbum Um", fase="capa")  # reaproveitada
    events.fase("/m/P", "02/10", "t2", "Segunda", fase="tags")
    events.faixa("/m/P", 5, "t2", "Segunda", "Artista", "concluido")
    assert _drenar(a, agora) == [
        "Álbum Um - Capa",
        "[02/10] Segunda - Tags",
        "[02/10] Segunda - Pronta ✓",  # posição na playlist, não nº do álbum
    ]


def test_video_e_misto_mesmo_denominador():
    agora = [100.0]
    a = _novo(agora, concorrencia=1)
    events.lancamento_iniciado("/m/P", "playlist", "Mista", "", "1", 10)
    events.fase("/m/P", 3, "t3", "Canção", fase="tags")
    events.fase("/m/P", 4, "v4", "Clipe", fase="baixando", tipo="video")
    events.fase("/m/P", 4, "v4", "Clipe", fase="convertendo", tipo="video")
    events.faixa("/m/P", 4, "v4", "Clipe", "Artista", "concluido", tipo="video")
    assert _drenar(a, agora) == [
        "[03/10] Canção - Tags",
        "[04/10] Clipe - Download",
        "[04/10] Clipe - Convertendo",
        "[04/10] Clipe - Pronto ✓",
    ]


def test_ja_existia_sem_letra_e_falha_nunca_descartadas():
    agora = [100.0]
    a = _novo(agora, concorrencia=1)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 3)
    events.faixa("/m/A", 1, "t1", "Um", "Artista", "concluido", "Arquivo já existente")
    events.fase("/m/A", 2, "t2", "Dois", fase="letra", detalhe="sem_letra")
    events.faixa("/m/A", 2, "t2", "Dois", "Artista", "concluido")
    events.faixa("/m/A", 3, "t3", "Três", "Artista", "falha", "timeout de rede")
    # Falha não pula a ordem: sai na vez dela, depois da faixa 2.
    assert _drenar(a, agora) == [
        "[01/3] Um - Já existia ✓",
        "[02/3] Dois - Sem letra",
        "[02/3] Dois - Pronta ✓",
        "[03/3] Três - Falha",
    ]


def test_espera_preempta_e_fila_prefixo_corta_nome_nao_etapa():
    agora = [100.0]
    a = _novo(agora, concorrencia=1, sessao_fila=(2, 5))
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 10)
    events.fase("/m/A", 1, "t1", "Nome Bem Longo da Música", fase="tags")
    tela = a.titulo()
    assert tela.startswith("Fila 2/5 · [01/10] ")
    assert tela.endswith(" - Tags") and len(tela) <= 32
    events.fase("/m/A", 1, "t1", "Nome", fase="esperando", espera_s=18)
    assert a.titulo() == "Fila 2/5 · Espera 18s"
    agora[0] += 19
    assert a.titulo().endswith(" - Tags")  # volta p/ a tela da fila


def test_retry_prefixo_com_etapa():
    agora = [100.0]
    a = _novo(agora, concorrencia=1, modo_retry=True, sessao_fila=(1, 3))
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 13)
    events.fase("/m/A", 7, "t7", "Sete", fase="tags")
    tela = a.titulo()
    assert tela == "Retry 1/3 · [07/13] Sete - Tags"
    assert len(tela) <= 32


def test_100_mais_faixas_nome_corta_etapa_inteira():
    agora = [100.0]
    a = _novo(agora, concorrencia=1)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 100)
    events.fase("/m/A", 100, "t100", "Nome Longo da Última Música", fase="baixando")
    tela = a.titulo()
    assert tela.startswith("[100/100] ") and tela.endswith(" - Download")
    assert len(tela) <= 32
    events.fase(
        "/m/A",
        100,
        "t100",
        "Nome Longo",
        fase="letra",
        provedor="Musixmatch",
        sincronizada=True,
    )
    agora[0] += atalho.TELA_ETAPA_S
    tela = a.titulo()
    assert tela.endswith(" - Musixmatch - sincronizada") and len(tela) <= 32


def test_buffer_atrasado_nao_descarta_etapa_nem_intercala():
    agora = [100.0]
    a = _novo(agora, concorrencia=5)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 10)
    events.fase("/m/A", 1, "t1", "Um", fase="baixando")
    assert a.titulo() == "[01/10] Um - Download"
    # Faixa 2 completa e faixa 3 falha enquanto a 1 ainda baixa:
    # tudo bufferizado, nada intercala na tela da faixa 1.
    events.fase("/m/A", 2, "t2", "Dois", fase="baixando")
    events.fase("/m/A", 2, "t2", "Dois", fase="capa")
    events.fase("/m/A", 2, "t2", "Dois", fase="letra")
    events.fase("/m/A", 2, "t2", "Dois", fase="tags")
    events.faixa("/m/A", 2, "t2", "Dois", "Artista", "concluido")
    events.faixa("/m/A", 3, "t3", "Três", "Artista", "falha", "timeout")
    agora[0] += 30  # buffer bem atrasado: nenhuma etapa some
    assert a.titulo() == "[01/10] Um - Download"  # espera o terminal da 1
    events.faixa("/m/A", 1, "t1", "Um", "Artista", "concluido")
    telas = _drenar(a, agora)
    assert telas == [
        "[01/10] Um - Pronta ✓",
        "[02/10] Dois - Download",
        "[02/10] Dois - Capa",
        "[02/10] Dois - Letra",
        "[02/10] Dois - Tags",
        "[02/10] Dois - Pronta ✓",
        "[03/10] Três - Falha",
    ]


def test_nome_longo_corta_no_meio_etapa_inteira():
    agora = [100.0]
    a = _novo(agora, concorrencia=1)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 10)
    events.fase(
        "/m/A",
        1,
        "t1",
        "Um Nome Extremamente Longo de Música",
        fase="letra",
        provedor="Musixmatch",
        sincronizada=True,
    )
    tela = a.titulo()
    assert len(tela) <= 32
    assert tela.endswith(" - Musixmatch - sincronizada")
    assert "…" in tela


@pytest.mark.parametrize(
    ("provedor", "esperado"),
    [
        ("Qobuz", "Qobuz - sincronizada"),
        ("LrcRed", "LRCRED - sincronizada"),
        ("BetterLyrics", "BetterLyrics - sincronizada"),
        ("BetterLyrics (QQ)", "BetterLyrics - sincronizada"),
        ("BiniLyrics", "BiniLyrics - sincronizada"),
        ("Musixmatch", "Musixmatch - sincronizada"),
        ("Unison", "Unison - sincronizada"),
        ("LyricsPlus", "LyricsPlus - sincronizada"),
        ("SimpMusic", "SimpMusic - sincronizada"),
        ("LRCLIB", "LRCLIB - sincronizada"),
        ("KuGou", "KuGou - sincronizada"),
        ("Megalobiz", "Megalobiz - sincronizada"),
    ],
)
def test_letra_sincronizada_provedor_real_numa_tela(provedor, esperado):
    assert atalho.etapa_resultado_letra(provedor, True) == esperado
    agora = [100.0]
    a = _novo(agora, concorrencia=1)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 10)
    events.fase(
        "/m/A",
        1,
        "t1",
        "Um Nome Extremamente Longo de Música",
        fase="letra",
        provedor=provedor,
        sincronizada=True,
    )
    tela = a.titulo()
    assert len(tela) <= 32 and tela.endswith(f" - {esperado}")
    assert "…" in tela  # nome corta, etapa inteira


def test_letra_nao_sincronizada_sem_letra_e_traducao():
    assert (
        atalho.etapa_resultado_letra("Musixmatch", False)
        == "Musixmatch - não sincronizada"
    )
    assert atalho.etapa_resultado_letra("", True) == "Letra sincronizada"
    assert atalho.etapa_resultado_letra("", False) == "Letra não sincronizada"
    # Tradução sem apagar provedor nem sincronia, cabendo com o nome.
    assert (
        atalho.etapa_resultado_letra("Musixmatch", True, "humana")
        == "Musixmatch sync/tradução"
    )
    assert (
        atalho.etapa_resultado_letra("LrcRed", True, "automatica")
        == "LRCRED sync/tradução"
    )
    agora = [100.0]
    a = _novo(agora, concorrencia=1)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 10)
    events.fase(
        "/m/A",
        1,
        "t1",
        "Um Nome Extremamente Longo de Música",
        fase="letra",
        provedor="BetterLyrics",
        sincronizada=True,
        traducao="humana",
    )
    tela = a.titulo()
    assert len(tela) <= 32 and tela.endswith(" - BetterLyrics sync/tradução")
    events.fase(
        "/m/A",
        2,
        "t2",
        "Dois",
        fase="letra",
        provedor="Musixmatch",
        sincronizada=False,
    )
    agora[0] += atalho.TELA_ETAPA_S
    # Etapa longa demais p/ nome junto: etapa inteira sozinha.
    assert a.titulo() == "Musixmatch - não sincronizada"
    events.fase("/m/A", 3, "t3", "Três", fase="letra", detalhe="sem_letra")
    agora[0] += atalho.TELA_ETAPA_S
    assert a.titulo() == "[03/10] Três - Sem letra"


def test_letra_resultado_paralelo_e_fila_prefixo_nao_corta_etapa():
    agora = [100.0]
    a = _novo(agora, concorrencia=5, sessao_fila=(2, 5))
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 10)
    events.fase("/m/A", 1, "t1", "Um", fase="baixando")
    events.fase(
        "/m/A",
        2,
        "t2",
        "Segunda Música",
        fase="letra",
        provedor="LrcRed",
        sincronizada=True,
    )
    events.faixa("/m/A", 2, "t2", "Segunda Música", "Artista", "concluido")
    events.faixa("/m/A", 1, "t1", "Um", "Artista", "concluido")
    telas = _drenar(a, agora)
    # Ordem do álbum: faixa 1 completa antes da letra da faixa 2.
    assert telas[0].startswith("Fila 2/5 · [01/10] Um - Download")
    assert telas[1].startswith("Fila 2/5 · [01/10] Um - Pronta")
    # Etapa longa: prefixo sai só nesta tela, nome + etapa inteiros.
    assert "Segu…ica - LRCRED - sincronizada" in telas
    assert telas[-1].startswith("Fila 2/5 · [02/10] ")
    assert telas[-1].endswith("- Pronta ✓")
    assert all(len(t) <= 32 for t in telas)


def test_letra_evento_legado_e_helper_completo():
    # Delegado de versão anterior: fonte e sync em eventos separados
    # continuam legíveis, sem inventar o que não veio.
    assert atalho.etapa_resultado_letra("Musixmatch") == "Musixmatch"
    assert atalho.etapa_resultado_letra("", True, "humana") == "Letra sync/tradução"
    assert atalho.etapa_resultado_letra("Qobuz", False, "humana") == "Qobuz - tradução"
    assert atalho.etapa_resultado_letra("", False, "humana") == "Letra com tradução"
    agora = [100.0]
    a = _novo(agora, concorrencia=1)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 10)
    events.fase("/m/A", 1, "t1", "Um", fase="letra", detalhe="Musixmatch")
    assert a.titulo() == "[01/10] Um - Musixmatch"
    events.fase("/m/A", 1, "t1", "Um", fase="letra", detalhe="sync")
    agora[0] += atalho.TELA_ETAPA_S
    assert a.titulo() == "[01/10] Um - Letra sincronizada"


def test_letra_resultado_retry_prefixo():
    agora = [100.0]
    a = _novo(agora, concorrencia=1, modo_retry=True, sessao_fila=(1, 3))
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 13)
    events.fase(
        "/m/A",
        7,
        "t7",
        "Sete",
        fase="letra",
        provedor="Qobuz",
        sincronizada=True,
        traducao="humana",
    )
    tela = a.titulo()
    # Numeração geral fica; o nome corta p/ etapa inteira caber.
    assert tela == "[07/13] S… - Qobuz sync/tradução" and len(tela) <= 32


def test_fila_varios_links_buffer_do_anterior_sai_antes_na_ordem():
    agora = [100.0]
    a = _novo(agora, concorrencia=5)
    item = fila.Item(
        "", "", "https://play.qobuz.com/album/x", "andamento", programa="qobuz"
    )
    a.definir_item(item, 1, 2, 1)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 2)
    events.fase("/m/A", 1, "t1", "Um", fase="baixando")
    events.faixa("/m/A", 1, "t1", "Um", "Artista", "concluido")
    events.fase("/m/A", 2, "t2", "Dois", fase="baixando")
    events.faixa("/m/A", 2, "t2", "Dois", "Artista", "concluido")
    assert a.titulo() == "Fila 1/2 · [01/2] Um - Download"
    # Link 2 já baixando, mas o buffer do link 1 sai completo antes,
    # com o prefixo dele (não o do link atual).
    a.definir_item(item, 2, 2, 0)
    events.lancamento_iniciado("/m/B", "Album", "Outro", "Artista", "2", 1)
    events.fase("/m/B", 1, "u1", "Nova", fase="baixando")
    events.faixa("/m/B", 1, "u1", "Nova", "Artista", "concluido")
    telas = _drenar(a, agora)
    assert telas == [
        "Fila 1/2 · [01/2] Um - Download",
        "Fila 1/2 · [01/2] Um - Pronta ✓",
        "Fila 1/2 · [02/2] Do… - Download",
        "Fila 1/2 · [02/2] Do… - Pronta ✓",
        "Fila 2/2 · [01/1] No… - Download",
        "Fila 2/2 · [01/1] No… - Pronta ✓",
    ]


def test_devin_terminal_pendente_sobrevive_troca_de_link_e_final():
    agora = [100.0]
    comandos = []
    a = atalho.Atalho(
        executar=lambda c: comandos.append(c) or 0,
        relogio=lambda: agora[0],
        concorrencia=1,
    )
    events.assinar(a.ao_evento)
    item = fila.Item(
        "", "", "https://play.qobuz.com/album/x", "andamento", programa="qobuz"
    )
    a.definir_item(item, 1, 2, 1)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 3)
    events.fase("/m/A", 1, "t1", "Um", fase="baixando")
    assert "Download" in a.titulo()
    events.faixa("/m/A", 1, "t1", "Um", "Artista", "concluido")
    events.faixa("/m/A", 2, "t2", "Dois", "Artista", "falha", "timeout")
    # Troca de link não descarta etapa/Pronta/Falha pendentes.
    a.definir_item(item, 2, 2, 0)
    telas = _drenar(a, agora)
    assert any("Pronta ✓" in t for t in telas)
    assert any("Dois - Falha" in t for t in telas)
    # No fim, terminal pendente sai no banner antes de encerrar.
    events.faixa("/m/A", 3, "t3", "Três", "Artista", "concluido")
    a.finalizar(True)
    assert any("Pronta" in c for c in comandos)


def test_devin_percentual_so_da_faixa_baixando_agora():
    agora = [100.0]
    a = _novo(agora, concorrencia=1)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 10)
    events.fase("/m/A", 1, "t1", "Um", fase="baixando")
    events.fase("/m/A", 1, "t1", "Um", fase="tags")
    events.faixa("/m/A", 1, "t1", "Um", "Artista", "concluido")
    events.fase("/m/A", 2, "t2", "Dois", fase="baixando")
    progresso_bytes.registrar("/m/A/02", 62, 100)
    # Tela atrasada da faixa 1 não pega o % da faixa 2.
    assert a.titulo() == "[01/10] Um - Download"
    agora[0] += atalho.TELA_ETAPA_S
    assert a.titulo() == "[01/10] Um - Tags"
    agora[0] += atalho.TELA_ETAPA_S
    assert a.titulo() == "[01/10] Um - Pronta ✓"
    agora[0] += atalho.TELA_ETAPA_S
    assert a.titulo() == "[02/10] Dois - Download 62%"


def test_devin_avulsa_download_duplicado_nao_vira_paralelo():
    agora = [100.0]
    a = _novo(agora, concorrencia=1)
    # Avulsa: fase sem pasta (faixa_iniciada) e depois com pasta.
    events.fase("", 1, "t1", "Solta", fase="baixando")
    events.lancamento_iniciado("/m/F", "faixa", "Solta", "Artista", "1", 1)
    events.fase("/m/F", 1, "t1", "Solta", fase="baixando")
    progresso_bytes.registrar("/m/F/01", 62, 100)
    assert a.titulo() == "[01/1] Solta - Download 62%"
    assert not a._telas  # uma tela só, sem duplicata


def test_devin_playlist_capas_de_albuns_diferentes_mesma_pasta():
    agora = [100.0]
    a = _novo(agora, concorrencia=1)
    events.lancamento_iniciado("/m/P", "playlist", "Minha", "", "1", 10)
    events.fase("/m/P", "", "", "Álbum Um", fase="capa")
    events.fase("/m/P", "", "", "Álbum Um", fase="capa")  # reaproveitada
    events.fase("/m/P", "", "", "Álbum Dois", fase="capa")  # busca real
    assert _drenar(a, agora) == ["Álbum Um - Capa", "Álbum Dois - Capa"]


def test_devin_dreno_final_nao_escondido_pelo_aviso_de_falha():
    agora = [100.0]
    comandos = []
    a = atalho.Atalho(
        executar=lambda c: comandos.append(c) or 0,
        relogio=lambda: agora[0],
        concorrencia=1,
    )
    events.assinar(a.ao_evento)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 2)
    events.faixa("/m/A", 1, "t1", "Um", "Artista", "concluido")
    events.faixa("/m/A", 2, "t2", "Dois", "Artista", "falha", "timeout")
    # Dreno final mostra os resultados em ordem antes do resumo.
    a.finalizar(False)
    assert any("Um - Pronta" in c for c in comandos)
    assert any("Dois - Falha" in c for c in comandos)


def test_devin_capa_nao_conta_em_voo_nem_rouba_percentual():
    agora = [100.0]
    a = _novo(agora, concorrencia=1)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 10)
    events.fase("/m/A", "", "album1", "Disco", fase="capa")
    events.fase("/m/A", 1, "t1", "Um", fase="baixando")
    progresso_bytes.registrar("/m/A/01", 62, 100)
    assert a.titulo() == "Disco - Capa"
    agora[0] += atalho.TELA_ETAPA_S
    assert a.titulo() == "[01/10] Um - Download 62%"


# --- ordem total: faixas e vídeos, numeração geral ---------------------------
def test_paralelo_faixas_e_videos_ordem_total_numeracao_geral():
    agora = [100.0]
    a = _novo(agora, concorrencia=5)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 3)
    # Vídeo é o item 2 do álbum: mesma numeração geral das faixas,
    # mesmo concluindo primeiro no paralelo.
    events.fase("/m/A", 2, "v2", "Clipe", fase="baixando", tipo="video")
    events.fase("/m/A", 1, "t1", "Um", fase="baixando")
    events.fase("/m/A", 3, "t3", "Três", fase="baixando")
    events.fase("/m/A", 2, "v2", "Clipe", fase="convertendo", tipo="video")
    events.faixa("/m/A", 2, "v2", "Clipe", "Artista", "concluido", tipo="video")
    events.faixa("/m/A", 3, "t3", "Três", "Artista", "falha", "timeout")
    events.fase("/m/A", 1, "t1", "Um", fase="tags")
    events.faixa("/m/A", 1, "t1", "Um", "Artista", "concluido")
    assert _drenar(a, agora) == [
        "[01/3] Um - Download",
        "[01/3] Um - Tags",
        "[01/3] Um - Pronta ✓",
        "[02/3] Clipe - Download",
        "[02/3] Clipe - Convertendo",
        "[02/3] Clipe - Pronto ✓",
        "[03/3] Três - Download",
        "[03/3] Três - Falha",
    ]


def test_paralelo_multi_disco_ordem_total():
    agora = [100.0]
    a = _novo(agora, concorrencia=5)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 4)
    for numero, tid, nome in (
        ("02.01", "t3", "Três"),
        ("01.02", "t2", "Dois"),
        ("01.01", "t1", "Um"),
        ("02.02", "t4", "Quatro"),
    ):
        events.fase("/m/A", numero, tid, nome, fase="baixando")
    for numero, tid, nome in (
        ("02.02", "t4", "Quatro"),
        ("01.01", "t1", "Um"),
        ("02.01", "t3", "Três"),
        ("01.02", "t2", "Dois"),
    ):
        events.faixa("/m/A", numero, tid, nome, "Artista", "concluido")
    telas = _drenar(a, agora, passos=20)
    assert telas == [
        "[01.01] Um - Download",
        "[01.01] Um - Pronta ✓",
        "[01.02] Dois - Download",
        "[01.02] Dois - Pronta ✓",
        "[02.01] Três - Download",
        "[02.01] Três - Pronta ✓",
        "[02.02] Quatro - Download",
        "[02.02] Quatro - Pronta ✓",
    ]


def test_retry_paralelo_gaps_na_ordem_do_album():
    agora = [100.0]
    a = _novo(agora, concorrencia=5, modo_retry=True, sessao_fila=(1, 1))
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 13)
    # Só faltam 3 e 7; a 7 emite/conclui antes da 3 no paralelo.
    events.fase("/m/A", 7, "t7", "Sete", fase="baixando")
    events.faixa("/m/A", 7, "t7", "Sete", "Artista", "concluido")
    events.fase("/m/A", 3, "t3", "Três", fase="baixando")
    events.faixa("/m/A", 3, "t3", "Três", "Artista", "concluido")
    agora[0] += atalho.ESPERA_PREDECESSOR_S  # settle do 1º item do retry
    assert _drenar(a, agora) == [
        "Retry · [03/13] Três - Download",
        "Retry · [03/13] Três - Pronta ✓",
        "Retry · [07/13] Sete - Download",
        "Retry · [07/13] Sete - Pronta ✓",
    ]


def test_avulsas_ordem_da_fila_numero_do_album_preservado():
    agora = [100.0]
    a = _novo(agora, concorrencia=5)
    events.lancamento_iniciado("/m/F", "faixa", "Disco", "Artista", "1", 12)
    # Ordem pedida: faixa 5 depois faixa 2 do mesmo álbum.
    events.fase("/m/F", "05/12", "t5", "Cinco", fase="baixando")
    events.fase("/m/F", "02/12", "t2", "Dois", fase="baixando")
    events.faixa("/m/F", 2, "t2", "Dois", "Artista", "concluido")
    events.faixa("/m/F", 5, "t5", "Cinco", "Artista", "concluido")
    assert _drenar(a, agora) == [
        "[05/12] Cinco - Download",
        "[05/12] Cinco - Pronta ✓",
        "[02/12] Dois - Download",
        "[02/12] Dois - Pronta ✓",
    ]


def test_dois_albuns_ordem_dos_lancamentos():
    agora = [100.0]
    a = _novo(agora, concorrencia=5)
    events.lancamento_iniciado("/m/A", "Album", "Um", "Artista", "1", 1)
    events.lancamento_iniciado("/m/B", "Album", "Dois", "Artista", "2", 1)
    events.fase("/m/B", 1, "u1", "Nova", fase="baixando")
    events.faixa("/m/B", 1, "u1", "Nova", "Artista", "concluido")
    events.fase("/m/A", 1, "t1", "Velha", fase="baixando")
    events.faixa("/m/A", 1, "t1", "Velha", "Artista", "concluido")
    assert _drenar(a, agora) == [
        "[01/1] Velha - Download",
        "[01/1] Velha - Pronta ✓",
        "[01/1] Nova - Download",
        "[01/1] Nova - Pronta ✓",
    ]


def test_predecessor_silencioso_libera_apos_settle_no_paralelo():
    agora = [100.0]
    a = _novo(agora, concorrencia=5)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 3)
    # Faixa 1 já existia e pulou em silêncio (sem evento): a 2 não
    # fica presa p/ sempre, mas espera o settle do predecessor.
    events.fase("/m/A", 2, "t2", "Dois", fase="baixando")
    events.faixa("/m/A", 2, "t2", "Dois", "Artista", "concluido")
    assert "Dois" not in a.titulo()
    agora[0] += atalho.ESPERA_PREDECESSOR_S
    assert _drenar(a, agora) == [
        "[02/3] Dois - Download",
        "[02/3] Dois - Pronta ✓",
    ]


def test_predecessor_silencioso_sequencial_nao_espera():
    agora = [100.0]
    a = _novo(agora, concorrencia=1)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 3)
    events.fase("/m/A", 2, "t2", "Dois", fase="baixando")
    assert a.titulo() == "[02/3] Dois - Download"


def test_capa_no_paralelo_dentro_do_item_em_exibicao():
    agora = [100.0]
    a = _novo(agora, concorrencia=5)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 2)
    events.fase("/m/A", 1, "t1", "Um", fase="baixando")
    events.fase("/m/A", 2, "t2", "Dois", fase="baixando")
    assert a.titulo() == "[01/2] Um - Download"
    # Capa do álbum chega com a faixa 1 em exibição: entra no buffer
    # dela, antes da Pronta, sem intercalar a faixa 2.
    events.fase("/m/A", "", "album1", "Disco", fase="capa")
    events.faixa("/m/A", 2, "t2", "Dois", "Artista", "concluido")
    events.faixa("/m/A", 1, "t1", "Um", "Artista", "concluido")
    assert _drenar(a, agora) == [
        "[01/2] Um - Download",
        "Disco - Capa",
        "[01/2] Um - Pronta ✓",
        "[02/2] Dois - Download",
        "[02/2] Dois - Pronta ✓",
    ]


# --- timing: 1 s por tela, heartbeat, sem travar download/resumo -------------
def test_timing_cada_tela_um_segundo_sem_pular():
    agora = [100.0]
    a = _novo(agora, concorrencia=5)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 2)
    events.fase("/m/A", 1, "t1", "Um", fase="baixando")
    events.fase("/m/A", 1, "t1", "Um", fase="tags")
    events.faixa("/m/A", 1, "t1", "Um", "Artista", "concluido")
    events.fase("/m/A", 2, "t2", "Dois", fase="baixando")
    events.faixa("/m/A", 2, "t2", "Dois", "Artista", "concluido")
    assert atalho.TELA_ETAPA_S == 1.0
    assert a.titulo() == "[01/2] Um - Download"
    agora[0] += 0.5  # tique do banner: ainda a mesma tela
    assert a.titulo() == "[01/2] Um - Download"
    agora[0] += 0.49
    assert a.titulo() == "[01/2] Um - Download"
    agora[0] += 0.01  # 1 s: avança exatamente uma tela
    assert a.titulo() == "[01/2] Um - Tags"
    agora[0] += 10  # relógio salta: uma tela por chamada, sem pular Pronta
    assert a.titulo() == "[01/2] Um - Pronta ✓"
    agora[0] += 1.0
    assert a.titulo() == "[02/2] Dois - Download"


def test_timing_espera_preempta_sem_consumir_o_segundo_da_tela():
    agora = [100.0]
    a = _novo(agora, concorrencia=5)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 2)
    events.fase("/m/A", 1, "t1", "Um", fase="baixando")
    events.fase("/m/A", 1, "t1", "Um", fase="tags")
    assert a.titulo() == "[01/2] Um - Download"
    agora[0] += 0.8
    events.fase("/m/A", 2, "t2", "Dois", fase="esperando", espera_s=5)
    assert a.titulo() == "Nova tentativa em 5 s"
    agora[0] += 5.1
    # Volta p/ a mesma tela: faltam só 0,2 s do segundo dela
    # (0,8 s já tinham passado antes da espera).
    assert a.titulo() == "[01/2] Um - Download"
    agora[0] += 0.19
    assert a.titulo() == "[01/2] Um - Download"
    agora[0] += 0.01
    assert a.titulo() == "[01/2] Um - Tags"


def test_heartbeat_anel_anda_enquanto_buffer_espera_terminal():
    agora = [100.0]
    comandos = []
    a = atalho.Atalho(
        executar=lambda c: comandos.append(c) or 0,
        relogio=lambda: agora[0],
        concorrencia=5,
        escala=1000,
        batida=8.0,
    )
    events.assinar(a.ao_evento)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 2)
    events.fase("/m/A", 1, "t1", "Um", fase="baixando")
    events.fase("/m/A", 2, "t2", "Dois", fase="baixando")
    events.faixa("/m/A", 2, "t2", "Dois", "Artista", "concluido")
    a._enviar(forcar=True)
    assert a.titulo() == "[01/2] Um - Download"
    anel_antes = a._ultima_fracao
    # Bytes da faixa 1 + batida: o anel anda mesmo com a tela parada
    # esperando o terminal da faixa 1 (heartbeat do iOS não congela).
    progresso_bytes.registrar("/m/A/01", 50, 100)
    agora[0] += 9
    a._enviar()
    assert a.titulo() == "[01/2] Um - Download"
    assert a._ultima_fracao[0] > anel_antes[0]
    assert any(c.startswith("progress ") and "/" in c for c in comandos)


def test_eventos_nao_travam_com_buffer_cheio():
    # Enfileirar etapa é só anexar ao buffer: mesmo com a exibição
    # presa no item 1, os eventos dos outros itens entram na hora.
    agora = [100.0]
    a = _novo(agora, concorrencia=5)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 50)
    events.fase("/m/A", 1, "t1", "Um", fase="baixando")
    assert a.titulo() == "[01/50] Um - Download"
    for n in range(2, 51):
        events.fase("/m/A", n, f"t{n}", f"F{n}", fase="baixando")
        events.faixa("/m/A", n, f"t{n}", f"F{n}", "Artista", "concluido")
    assert len(a._telas) == 98  # tudo bufferizado, nada exibido fora de ordem
    assert a.titulo() == "[01/50] Um - Download"


def test_dreno_final_completo_em_ordem_com_teto_de_tempo(monkeypatch):
    agora = [100.0]
    comandos = []
    pausas = []
    monkeypatch.setattr(atalho.time, "sleep", pausas.append)
    a = atalho.Atalho(
        executar=lambda c: comandos.append(c) or 0,
        relogio=lambda: agora[0],
        concorrencia=5,
    )
    events.assinar(a.ao_evento)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 10)
    for n in range(1, 11):
        events.fase("/m/A", n, f"t{n}", f"F{n}", fase="baixando")
        events.fase("/m/A", n, f"t{n}", f"F{n}", fase="tags")
        events.faixa("/m/A", n, f"t{n}", f"F{n}", "Artista", "concluido")
    a.finalizar(True)
    titulos = [c for c in comandos if c.startswith("progress --title")]
    # 30 telas pendentes saem em ordem no dreno, sem segurar o resumo:
    # pausa total limitada ao teto, não 1 s x backlog.
    assert len(titulos) >= 30
    assert "F1 - Download" in titulos[0]
    assert "F10 - Pronta" in titulos[-2] or "F10 - Pronta" in titulos[-1]
    assert sum(pausas) <= atalho.DRENO_FINAL_S
    assert not a._telas


def test_backlog_nativo_drena_em_ordem_antes_de_delegar(monkeypatch):
    agora = [100.0]
    comandos = []
    pausas = []
    monkeypatch.setattr(atalho.time, "sleep", pausas.append)
    a = atalho.Atalho(
        executar=lambda c: comandos.append(c) or 0,
        relogio=lambda: agora[0],
        concorrencia=5,
    )
    events.assinar(a.ao_evento)
    item_q = fila.Item(
        "", "", "https://play.qobuz.com/album/x", "andamento", programa="qobuz"
    )
    item_t = fila.Item(
        "", "", "https://tidal.com/browse/album/y", "andamento", programa="tidal"
    )
    a.definir_item(item_q, 1, 2, 1)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 2)
    for n, nome in ((1, "Um"), (2, "Dois")):
        events.fase("/m/A", n, f"t{n}", nome, fase="baixando")
        events.faixa("/m/A", n, f"t{n}", nome, "Artista", "concluido")
    assert "Um - Download" in a.titulo()
    # Delegado assume o banner: o backlog do Qobuz sai antes, em
    # ordem e com teto de tempo, p/ não aparecer depois do Tidal.
    a.definir_item(item_t, 2, 2, 0)
    titulos = [c for c in comandos if c.startswith("progress --title")]
    assert any("Um - Pronta" in c for c in titulos)
    assert any("[02/2]" in c and "Download" in c for c in titulos)
    assert any("[02/2]" in c and "Pronta" in c for c in titulos)
    assert not a._telas
    assert a._banner_pausado
    assert sum(pausas) <= atalho.DRENO_FINAL_S


def test_multidisco_pasta_por_disco_nao_prende_banner():
    # Caminho real: fase vem da subpasta física `CD 01` com número
    # 01.01; terminal vem da pasta do álbum com número local. Etapa e
    # resultado são o mesmo item: banner anda sem esperar o dreno.
    agora = [100.0]
    a = _novo(agora, concorrencia=5)
    events.lancamento_iniciado("/m/Album", "Album", "Disco", "Artista", "1", 4)
    for disco, n, nome in (
        (1, 1, "Um"),
        (2, 1, "Três"),
        (1, 2, "Dois"),
        (2, 2, "Quatro"),
    ):
        events.fase(
            f"/m/Album/CD {disco:02d}",
            f"{disco:02d}.{n:02d}",
            f"t{disco}{n}",
            nome,
            fase="baixando",
        )
    for disco, n, nome in (
        (2, 1, "Três"),
        (1, 1, "Um"),
        (2, 2, "Quatro"),
        (1, 2, "Dois"),
    ):
        events.faixa("/m/Album", n, f"t{disco}{n}", nome, "Artista", "concluido")
    assert _drenar(a, agora) == [
        "[01.01] Um - Download",
        "[01.01] Um - Pronta ✓",
        "[01.02] Dois - Download",
        "[01.02] Dois - Pronta ✓",
        "[02.01] Três - Download",
        "[02.01] Três - Pronta ✓",
        "[02.02] Quatro - Download",
        "[02.02] Quatro - Pronta ✓",
    ]


def test_playlist_faixa_repetida_duas_posicoes():
    # Mesma gravação nas posições 2 e 5: dois itens, resultados nas
    # duas posições em ordem (não os dois juntos na primeira).
    agora = [100.0]
    a = _novo(agora, concorrencia=5)
    events.lancamento_iniciado("/m/P", "playlist", "Lista", "", "p1", 5)
    dados = [
        (1, "t1", "Um"),
        (2, "tx", "Repete"),
        (3, "t3", "Três"),
        (4, "t4", "Quatro"),
        (5, "tx", "Repete"),
    ]
    for pos, tid, nome in dados:
        events.fase("/m/P", pos, tid, nome, fase="baixando")
    for pos, tid, nome in reversed(dados):
        # Terminal de playlist traz a posição dela na lista.
        events.faixa("/m/P", pos, tid, nome, "Artista", "concluido")
    telas = _drenar(a, agora)
    assert telas == [
        "[01/5] Um - Download",
        "[01/5] Um - Pronta ✓",
        "[02/5] Repete - Download",
        "[02/5] Repete - Pronta ✓",
        "[03/5] Três - Download",
        "[03/5] Três - Pronta ✓",
        "[04/5] Quatro - Download",
        "[04/5] Quatro - Pronta ✓",
        "[05/5] Repete - Download",
        "[05/5] Repete - Pronta ✓",
    ]


def test_avulsas_mesmo_album_nao_passam_na_frente():
    # Links avulsos A, B, A com backlog de exibição: a terceira não
    # volta p/ junto da primeira só porque divide a pasta do álbum.
    agora = [100.0]
    a = _novo(agora, concorrencia=1)
    for pasta, numero, tid, nome in (
        ("/m/A", 5, "ta1", "Primeira"),
        ("/m/B", 2, "tb1", "Segunda"),
        ("/m/A", 3, "ta2", "Terceira"),
    ):
        events.fase(pasta, numero, tid, nome, fase="baixando")
        events.faixa(pasta, numero, tid, nome, "Artista", "concluido")
    telas = _drenar(a, agora)
    assert [t.split(" - ")[0] for t in telas] == [
        "[5] Primeira",
        "[5] Primeira",
        "[2] Segunda",
        "[2] Segunda",
        "[3] Terceira",
        "[3] Terceira",
    ]


def test_coletor_terminal_sem_banner_nao_drena_com_pausa(monkeypatch):
    # `fila baixar` no terminal: coletor sem banner não pausa a fila
    # drenando telas invisíveis antes de delegar p/ o Tidal.
    agora = [100.0]
    pausas = []
    monkeypatch.setattr(atalho.time, "sleep", pausas.append)
    a = atalho.Atalho(
        executar=lambda c: 0,
        relogio=lambda: agora[0],
        concorrencia=5,
        banner=False,
    )
    events.assinar(a.ao_evento)
    item_q = fila.Item(
        "", "", "https://play.qobuz.com/album/x", "andamento", programa="qobuz"
    )
    item_t = fila.Item(
        "", "", "https://tidal.com/browse/album/y", "andamento", programa="tidal"
    )
    a.definir_item(item_q, 1, 2, 1)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 2)
    for n, nome in ((1, "Um"), (2, "Dois")):
        events.fase("/m/A", n, f"t{n}", nome, fase="baixando")
        events.faixa("/m/A", n, f"t{n}", nome, "Artista", "concluido")
    a.definir_item(item_t, 2, 2, 0)
    assert pausas == []
    assert not a._telas


def test_playlist_repetida_ja_existia_nao_fecha_outra_ocorrencia():
    # Posição 2 baixando; posição 5 acha o arquivo reservado e vira
    # "Já existia" sem emitir Download: o resultado é da posição 5,
    # não fecha o bloco da 2 antes de ela terminar.
    agora = [100.0]
    a = _novo(agora, concorrencia=5)
    events.lancamento_iniciado("/m/P", "playlist", "Lista", "", "p1", 5)
    for pos, tid, nome in (
        (1, "t1", "Um"),
        (2, "tx", "Repete"),
        (3, "t3", "Três"),
        (4, "t4", "Quatro"),
    ):
        events.fase("/m/P", pos, tid, nome, fase="baixando")
    events.faixa(
        "/m/P",
        5,
        "tx",
        "Repete",
        "Artista",
        "concluido",
        motivo="Arquivo já existente",
    )
    for pos, tid, nome in (
        (4, "t4", "Quatro"),
        (3, "t3", "Três"),
        (2, "tx", "Repete"),
        (1, "t1", "Um"),
    ):
        events.faixa("/m/P", pos, tid, nome, "Artista", "concluido")
    assert _drenar(a, agora) == [
        "[01/5] Um - Download",
        "[01/5] Um - Pronta ✓",
        "[02/5] Repete - Download",
        "[02/5] Repete - Pronta ✓",
        "[03/5] Três - Download",
        "[03/5] Três - Pronta ✓",
        "[04/5] Quatro - Download",
        "[04/5] Quatro - Pronta ✓",
        "[05/5] Repete - Já existia ✓",
    ]


def test_playlist_como_albuns_falha_fecha_bloco_da_faixa():
    # --playlist-as-albums: link de playlist, faixa na pasta do
    # álbum dela; etapa com nº do álbum (7), terminal com a posição
    # na playlist (2) e falha: fecha o bloco da faixa, sem abrir
    # bloco novo na posição 2 nem prender o banner.
    agora = [100.0]
    a = _novo(agora, concorrencia=5)
    item = fila.Item(
        "",
        "",
        "https://play.qobuz.com/playlist/x",
        "andamento",
        programa="qobuz",
    )
    a.definir_item(item, 1, 1, 0)
    events.lancamento_iniciado("/m/Album", "Album", "Disco", "Artista", "1", 12)
    events.fase("/m/Album", 7, "t7", "Sete", fase="baixando")
    events.faixa("/m/Album", 2, "t7", "Sete", "Artista", "falha", "integridade")
    telas = _drenar(a, agora)
    assert telas[-2:] == ["[07/12] Sete - Download", "[07/12] Sete - Falha"]
