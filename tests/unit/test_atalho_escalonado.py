"""Progresso escalonado do Atalho (aprovado 2026-12-25).

Fila única de telas nome da música + etapa inteira, <= 32, na ordem real
dos eventos, sequencial e paralelo; intermediárias atrasadas coalescem,
Pronta/Falha nunca são descartadas. Matriz: faixa/álbum/playlist/vídeo/
misto/já existia/sem letra/falha/espera/fila/100+.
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


def test_paralelo_eventos_reais_intercalados_sem_percentual():
    agora = [100.0]
    a = _novo(agora, concorrencia=5)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 10)
    events.fase("/m/A", 1, "t1", "Um", fase="baixando")
    events.fase("/m/A", 2, "t2", "Dois", fase="baixando")
    events.fase("/m/A", 3, "t3", "Três", fase="baixando")
    events.fase("/m/A", 1, "t1", "Um", fase="letra")
    events.fase("/m/A", 4, "t4", "Quatro", fase="baixando")
    events.fase("/m/A", 2, "t2", "Dois", fase="tags")
    events.faixa("/m/A", 1, "t1", "Um", "Artista", "concluido")
    progresso_bytes.registrar("/m/A/02", 50, 100)
    progresso_bytes.registrar("/m/A/03", 50, 100)
    telas = _drenar(a, agora)
    assert telas == [
        "[01/10] Um - Download",
        "[02/10] Dois - Download",
        "[03/10] Três - Download",
        "[01/10] Um - Letra",
        "[04/10] Quatro - Download",
        "[02/10] Dois - Tags",
        "[01/10] Um - Pronta ✓",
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
    assert a.titulo().startswith("⚠ 03 falhou")  # aviso preempta
    agora[0] += atalho.AVISO_S + 1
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


def test_coalesce_intermediaria_atrasada_mas_nunca_pronta_falha():
    agora = [100.0]
    a = _novo(agora, concorrencia=5)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 10)
    events.fase("/m/A", 1, "t1", "Um", fase="baixando")
    assert a.titulo() == "[01/10] Um - Download"
    # Fila atrasa: várias intermediárias da faixa 2 + terminais.
    events.fase("/m/A", 2, "t2", "Dois", fase="baixando")
    events.fase("/m/A", 2, "t2", "Dois", fase="capa")
    events.fase("/m/A", 2, "t2", "Dois", fase="letra")
    events.fase("/m/A", 2, "t2", "Dois", fase="tags")
    events.faixa("/m/A", 2, "t2", "Dois", "Artista", "concluido")
    events.faixa("/m/A", 3, "t3", "Três", "Artista", "falha", "timeout")
    agora[0] += atalho.ATRASO_COALESCER_S + 1
    telas = _drenar(a, agora)
    # Download/Capa/Letra velhas da faixa 2 coalesceram em Tags (a mais
    # recente); Pronta e Falha ficaram, na ordem.
    assert "[02/10] Dois - Download" not in telas
    assert "[02/10] Dois - Capa" not in telas
    assert "[02/10] Dois - Tags" in telas
    assert "[02/10] Dois - Pronta ✓" in telas
    assert "[03/10] Três - Falha" in telas
    assert telas.index("[02/10] Dois - Pronta ✓") < telas.index("[03/10] Três - Falha")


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
    events.faixa("/m/A", 1, "t1", "Um", "Artista", "concluido")
    telas = _drenar(a, agora)
    assert telas[0].startswith("Fila 2/5 · [01/10] Um - Download")
    # Etapa longa: prefixo sai só nesta tela, nome + etapa inteiros.
    assert "Segu…ica - LRCRED - sincronizada" in telas
    assert telas[-1].startswith("Fila 2/5 · [01/10] Um - Pronta")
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
    assert tela == "Sete - Qobuz sync/tradução" and len(tela) <= 32


def test_fila_varios_links_limpa_telas_do_anterior():
    agora = [100.0]
    a = _novo(agora, concorrencia=1)
    item = fila.Item(
        "", "", "https://play.qobuz.com/album/x", "andamento", programa="qobuz"
    )
    a.definir_item(item, 1, 2, 1)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 10)
    events.fase("/m/A", 1, "t1", "Um", fase="baixando")
    assert "Download" in a.titulo()
    a.definir_item(item, 2, 2, 0)
    assert "Download" not in a.titulo()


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
    agora[0] += atalho.AVISO_S + 1
    # Troca de link não descarta Pronta/Falha pendentes.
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
    # Aviso de falha ativo: o dreno final mostra os resultados mesmo assim.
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
