"""Atalho em 32 caracteres (proposta aprovada 2026-12-23).

Trava: toda tela <= 32 (propriedade, Unicode), prefixo só quando informa,
nome cortado no meio, etapa de mapa curto, sequencial com faixa atual + %,
paralelo agregado/em voo/última pronta/falhas, parcial com nome e motivo
(nunca só ID, nunca `saiu com código 1`) e JSON interno com fase/motivo.
"""

from __future__ import annotations

import asyncio
import json
import random

import pytest

from qobuz_dl import atalho, events, fila, progresso_bytes

pytestmark = pytest.mark.unit

ALFABETO = (
    list("abcXYZ 0123-—·/")
    + list("宇多田ヒカル한국어áéíóúç")
    + ["🎧", "👩\u200d🎤", "e\u0301", "🇧🇷", "…"]
)


def _texto(rnd: random.Random, maximo: int = 90) -> str:
    return "".join(rnd.choice(ALFABETO) for _ in range(rnd.randint(0, maximo)))


@pytest.fixture(autouse=True)
def _limpo():
    events.reiniciar()
    progresso_bytes.reiniciar()
    yield
    events.reiniciar()
    progresso_bytes.reiniciar()


def _novo(relogio=None, **kw):
    a = atalho.Atalho(executar=lambda c: 0, relogio=relogio or (lambda: 100.0), **kw)
    events.assinar(a.ao_evento)
    return a


def _telas(a, agora, passos=14):
    vistas = []
    for _ in range(passos):
        vistas.append(a.titulo())
        agora[0] += atalho.ROTACAO_S
    return vistas


# --- propriedade: <= 32 sempre ---------------------------------------------
def test_propriedade_toda_tela_cabe_em_32_unicode():
    rnd = random.Random(32)
    for _ in range(300):
        artista, titulo = _texto(rnd), _texto(rnd)
        assert len(atalho.nome_banner(artista, titulo)) <= 32
        assert len(atalho._meio(artista + titulo, 32)) <= 32
        for limite in (8, 13, 21, 32):
            assert len(atalho.nome_banner(artista, titulo, limite)) <= limite


def test_propriedade_banner_inteiro_cabe_em_32():
    rnd = random.Random(20261223)
    for _ in range(60):
        agora = [100.0]
        a = _novo(relogio=lambda caixa=agora: caixa[0], concorrencia=rnd.choice([1, 3]))
        if rnd.random() < 0.5:
            a.definir_link(rnd.randint(1, 9), rnd.randint(1, 9), 0)
        events.lancamento_iniciado(
            "/m/A", "Album", _texto(rnd), _texto(rnd), "1", rnd.randint(1, 99)
        )
        for n in range(1, 6):
            events.fase("/m/A", n, f"t{n}", _texto(rnd), fase="baixando")
        events.faixa("/m/A", 1, "t1", _texto(rnd), "X", "concluido")
        events.faixa("/m/A", 2, "t2", _texto(rnd), "X", "falha", "timeout de rede")
        a.espelhar(_texto(rnd, 200))
        for tela in _telas(a, agora):
            assert len(tela) <= 32, tela
            assert "\n" not in tela
        events.desassinar(a.ao_evento)
        events.reiniciar()
        progresso_bytes.reiniciar()


def test_nome_corta_no_meio_das_duas_partes():
    nome = atalho.nome_banner("Artista Com Nome Bem Longo", "Título Também Longo")
    assert len(nome) <= 32
    assert "…" in nome
    assert nome.startswith("Artista")
    assert nome.endswith("Longo")  # o fim do título sobrevive


def test_rotacao_2_5_e_progresso_casa():
    assert atalho.ROTACAO_S == 2.5
    agora = [100.0]
    a = _novo(relogio=lambda: agora[0])
    events.lancamento_iniciado("/m/A", "Album", "WILD", "KATSEYE", "1", 13)
    telas = _telas(a, agora, passos=6)
    assert telas[0] == "Álbum 0/13 · KATSEYE"
    assert telas.count(telas[0]) == 3  # metade do tempo


# --- sequencial x paralelo ---------------------------------------------------
def test_sequencial_faixa_atual_com_percentual():
    agora = [100.0]
    a = _novo(relogio=lambda: agora[0], concorrencia=1)
    events.lancamento_iniciado("/m/A", "Album", "WILD", "KATSEYE", "1", 13)
    for n in range(1, 7):
        events.faixa("/m/A", n, f"t{n}", f"F{n}", "KATSEYE", "concluido")
    events.fase("/m/A", 7, "t7", "Hootie Frutti", fase="baixando")
    progresso_bytes.registrar("/m/A/07", 62, 100)
    telas = _telas(a, agora)
    # Escalonado: prontas na ordem e Download da atual com % (sequencial).
    assert telas[0] == "[01/13] F1 - Pronta ✓"
    assert "[07/13] Hoot…utti - Download 62%" in telas  # nome corta, etapa inteira


def test_paralelo_ordenado_por_item_sem_agregado_nem_percentual():
    # Buffer ordenado no paralelo: um item completo por vez na ordem
    # do álbum, sem agregado "4 baixando · 1 na letra" e sem % de uma só.
    agora = [100.0]
    a = _novo(relogio=lambda: agora[0], concorrencia=5)
    events.lancamento_iniciado("/m/A", "Album", "WILD", "KATSEYE", "1", 13)
    for n in (8, 9, 10, 11):
        events.fase("/m/A", n, f"t{n}", f"F{n}", fase="baixando")
    events.fase("/m/A", 12, "t12", "F12", fase="letra")
    events.faixa("/m/A", 8, "t8", "F8", "KATSEYE", "concluido")
    events.faixa("/m/A", 9, "t9", "F9", "KATSEYE", "falha", "timeout")
    # Faixas 1-7 já estavam (silenciosas): settle do predecessor e
    # então cada item completo, na ordem, Falha na vez dela.
    agora[0] += atalho.ESPERA_PREDECESSOR_S
    telas = []
    for _ in range(6):
        telas.append(a.titulo())
        agora[0] += atalho.TELA_ETAPA_S
    assert telas == [
        "[08/13] F8 - Download",
        "[08/13] F8 - Pronta ✓",
        "[09/13] F9 - Download",
        "[09/13] F9 - Falha",
        "[10/13] F10 - Download",
        "[10/13] F10 - Download",  # espera o terminal da 10, sem intercalar
    ]
    assert not any("%" in t or "baixando" in t for t in telas)


def test_um_em_voo_vale_sequencial_mesmo_com_concorrencia():
    agora = [100.0]
    a = _novo(relogio=lambda: agora[0], concorrencia=5)
    events.lancamento_iniciado("/m/A", "Album", "WILD", "KATSEYE", "1", 13)
    events.fase("/m/A", 1, "t1", "Um", fase="baixando")
    progresso_bytes.registrar("/m/A/01", 50, 100)
    telas = _telas(a, agora)
    assert any("50%" in t for t in telas)


def test_etapa_mapa_curto_e_desconhecida_nao_vaza():
    assert atalho.mapear_etapa("Consultando Apple Music p/ capa HQ")[1] == (
        "Consultando Apple · capa"
    )
    assert atalho.mapear_etapa("Buscando letra da faixa 07")[0] == "letra"
    assert atalho.mapear_etapa("texto cru qualquer do terminal") is None
    agora = [100.0]
    a = _novo(relogio=lambda: agora[0])
    events.lancamento_iniciado("/m/A", "Album", "WILD", "KATSEYE", "1", 13)
    a.espelhar("linha crua desconhecida " + "x" * 100)
    assert all("xxx" not in t for t in _telas(a, agora))


def test_espera_e_travamento_preemptam():
    agora = [100.0]
    a = _novo(relogio=lambda: agora[0])
    events.lancamento_iniciado("/m/A", "Album", "WILD", "KATSEYE", "1", 13)
    events.fase("/m/A", 7, "t7", "F7", fase="esperando", espera_s=18)
    assert a.titulo() == "Nova tentativa em 18 s"
    agora[0] += 5
    assert a.titulo() == "Nova tentativa em 13 s"
    a.travamento = "Travou: sem sinal de vida há 3 min; cancelado"
    assert a.titulo().startswith("⚠ Travou")


def test_fila_1_de_1_fora_e_2_de_5_dentro():
    a = _novo(sessao_fila=(1, 1))
    events.lancamento_iniciado("/m/A", "Album", "WILD", "KATSEYE", "1", 13)
    assert not a.titulo().startswith("Fila")
    events.desassinar(a.ao_evento)
    events.reiniciar()
    b = _novo(sessao_fila=(2, 5))
    events.lancamento_iniciado("/m/A", "Album", "WILD", "KATSEYE", "1", 13)
    assert b.titulo().startswith("Fila 2/5 · ")
    assert len(b.titulo()) <= 32


# --- parcial, nome e motivo ---------------------------------------------------
def _parcial_tidal():
    return {
        "ok": False,
        "programa": "tidal",
        "faixas": 13,
        "novas": 12,
        "puladas": 0,
        "falhas": 1,
        "parcial": True,
        "itens": [
            {
                "programa": "tidal",
                "tipo": "album",
                "nome": "KATSEYE — WILD",
                "ok": False,
                "total": 13,
                "novas": 12,
                "puladas": 0,
                "falhas": 1,
                "parcial": True,
                "falhas_detalhe": [
                    {
                        "numero": "07",
                        "titulo": "Hootie Frutti",
                        "motivo_curto": "tempo esgotado (rede)",
                    }
                ],
            }
        ],
    }


def test_resumo_parcial_com_nome_e_motivo():
    a = _novo()
    item = fila.Item(
        "", "", "https://tidal.com/album/152663613", "andamento", programa="tidal"
    )
    a.definir_item(item, 1, 1, 0)
    a.finalizar_item(
        fila.ItemResultado(
            link=item.link,
            programa="tidal",
            tipo="album",
            ok=False,
            motivo="parcial: 12/13 prontas, 1 falha(s) (tempo esgotado (rede))",
            dados=_parcial_tidal(),
        )
    )
    texto, dados = a.resumo(ok=False)
    assert texto.splitlines()[0] == "⚠ Parcial · 12/13 faixas"
    assert "[ TIDAL · ÁLBUM ]" in texto
    assert "⚠ KATSEYE — WILD" in texto
    assert "12/13 prontas" in texto
    assert "falhou: 07 Hootie Frutti" in texto
    assert "motivo: tempo esgotado (rede)" in texto
    assert "152663613" not in texto
    assert "saiu com código" not in texto
    assert "rode `qobuz-dl retry`: baixa só a que faltou" in texto
    assert dados["parcial"] is True
    assert dados["itens"][0]["falhas_detalhe"][0]["numero"] == "07"


def test_nome_nunca_so_id_e_id_so_com_tipo_e_motivo():
    a = _novo()
    item = fila.Item(
        "", "", "https://tidal.com/album/152663613", "andamento", programa="tidal"
    )
    a.definir_item(item, 1, 1, 0)
    a.finalizar_item(
        fila.ItemResultado(
            link=item.link,
            programa="tidal",
            tipo="album",
            ok=False,
            motivo="login expirado",
        )
    )
    texto, _ = a.resumo(ok=False)
    assert "⚠ Álbum 152663613" in texto
    assert "motivo: login expirado" in texto


def test_delegar_codigo_1_com_json_parcial_nao_descarta(tmp_path, monkeypatch):
    monkeypatch.setattr(fila, "resolver_programa", lambda p: ["tdl-falso"])
    item = fila.Item(
        "x.link",
        str(tmp_path / "x.link"),
        "https://tidal.com/album/152663613",
        "andamento",
        programa="tidal",
    )

    async def executar(comando, ambiente):
        return 1, json.dumps(_parcial_tidal()), ""

    dados = asyncio.run(fila.delegar_item(item, 1, 1, str(tmp_path), executar=executar))
    assert dados["ok"] is False
    assert dados["itens"][0]["nome"] == "KATSEYE — WILD"
    assert fila._motivo_dos_dados(dados).startswith("parcial: 12/13")


def test_consumir_parcial_grava_nome_no_falhou_e_cache(tmp_path):
    f = fila.Fila(str(tmp_path))
    f.adicionar("https://tidal.com/album/152663613")

    async def baixar(links):  # pragma: no cover
        raise AssertionError

    async def delegar(item, indice, total, diretorio, sessao_atalho=False, **kw):
        return _parcial_tidal()

    resultado = asyncio.run(fila.consumir(baixar, fila=f, delegar=delegar))
    assert resultado.itens[0].nome == "KATSEYE — WILD"
    assert resultado.itens[0].ok is False
    falhos = f.falhos()
    assert len(falhos) == 1
    assert falhos[0].nome_legivel == "KATSEYE — WILD"
    assert "parcial: 12/13" in falhos[0].motivo
    assert f.nome_no_cache("https://tidal.com/album/152663613") == "KATSEYE — WILD"
    assert f.repetir() == 1
    assert f.pendentes()[0].nome_legivel == "KATSEYE — WILD"  # nome fica


def test_eventos_fase_e_motivo_curto_no_json_interno(tmp_path):
    destino = tmp_path / "ev.ndjson"
    assert events.configurar(str(destino))
    events.fase("/m/A", 7, "t7", "F7", fase="letra")
    events.faixa("/m/A", 7, "t7", "F7", "X", "falha", "ReadTimeout: tempo esgotado")
    events.lancamento_concluido(
        "/m/A",
        False,
        {
            "tipo": "album",
            "identificacao": {"titulo": "WILD", "artista": "KATSEYE"},
            "progresso": {"resumo": {"total": 13, "falhas": 1}},
            "faixas": [
                {
                    "numero": 7,
                    "id": "t7",
                    "identificacao": {"titulo": "Hootie Frutti"},
                    "download": {"situacao": "falha", "motivo": "HTTP 429"},
                }
            ],
        },
    )
    events.fechar()
    linhas = [json.loads(x) for x in destino.read_text(encoding="utf-8").splitlines()]
    fase = next(e for e in linhas if e["evento"] == "fase")
    assert fase["fase"] == "letra" and fase["numero"] == 7
    faixa = next(e for e in linhas if e["evento"] == "faixa")
    assert faixa["motivo_curto"] == "tempo esgotado (rede)"
    fim = next(e for e in linhas if e["evento"] == "lancamento_concluido")
    assert fim["falhas_detalhe"][0]["motivo_curto"] == "limite de requisições (429)"


def test_motivo_curto_causas_conhecidas():
    assert events.motivo_curto("HTTP 429 Too Many") == "limite de requisições (429)"
    assert events.motivo_curto("401 unauthorized token") == "login expirado"
    assert (
        events.motivo_curto("not available in your region") == "indisponível na região"
    )
    assert "http" not in events.motivo_curto("erro https://x/?token=abc")


# --- regressões do devin (PR #103) -------------------------------------------
def test_fase_sem_pasta_nao_cria_lancamento_ficticio():
    a = _novo()
    events.fase("", 1, "t1", "Avulsa", fase="baixando")
    assert a._lancs == {}
    assert a._em_voo_total() == 1
    events.lancamento_iniciado("/m/A", "track", "Avulsa", "X", "t1", 1)
    events.faixa("/m/A", 1, "t1", "Avulsa", "X", "concluido", "")
    events.lancamento_concluido(
        "/m/A",
        True,
        {
            "tipo": "track",
            "identificacao": {"titulo": "Avulsa", "artista": "X"},
            "progresso": {"resumo": {"total": 1, "concluidas": 1, "falhas": 0}},
            "faixas": [],
        },
    )
    assert a._em_voo_total() == 0
    _texto, dados = a.resumo(ok=True)
    assert dados["ok"] is True


def test_capa_em_voo_sai_quando_a_faixa_anda():
    agora = [100.0]
    a = _novo(relogio=lambda: agora[0], concorrencia=1)
    events.lancamento_iniciado("/m/A", "album", "Disco", "X", "1", 3)
    events.fase("/m/A", "", "", "", fase="capa")
    events.fase("/m/A", 1, "t1", "F1", fase="tags")
    assert a._em_voo_total() == 1  # só a faixa nas tags, sem paralelo falso
    assert a._paralelo() is False


def test_prontas_nao_contam_falha_nem_pendente():
    a = _novo()
    events.lancamento_iniciado("/m/A", "album", "Disco", "X", "1", 13)
    for n in range(1, 11):
        events.faixa("/m/A", n, f"t{n}", f"F{n}", "X", "concluido", "")
    events.faixa("/m/A", 11, "t11", "F11", "X", "pulada", "")
    events.faixa("/m/A", 12, "t12", "F12", "X", "falha", "timeout")
    # 13 nem tentada: prontas = 10 novas + 1 pulada, nunca 12.
    assert a._agregado() == (11, 13, 1)
    assert "11/13 prontas" in a._tela_progresso(32)


def test_delegado_outro_perfil_qobuz_usa_json_do_dono(monkeypatch):
    monkeypatch.setenv("QOBUZ_DL_PROFILE", "principal")
    a = _novo()
    item = fila.Item(
        "",
        "",
        "https://www.qobuz.com/album/x/abc",
        "andamento",
        programa="qobuz",
        perfil="outro",
    )
    a.definir_item(item, 1, 1, 0)
    dados_dono = _parcial_tidal()
    dados_dono["programa"] = "qobuz"
    a.finalizar_item(
        fila.ItemResultado(
            link=item.link,
            programa="qobuz",
            tipo="album",
            ok=False,
            motivo="parcial: 12/13 prontas, 1 falha(s)",
            dados=dados_dono,
        )
    )
    texto, dados = a.resumo(ok=False)
    assert "12/13 prontas" in texto
    assert "falhou: 07 Hootie Frutti" in texto
    assert dados["itens"][0]["prontas"] == 12


def test_slug_nao_vira_nome_definitivo_no_cache(tmp_path):
    f = fila.Fila(str(tmp_path))
    link = "https://www.qobuz.com/album/wild-katseye/abc123"
    f.adicionar(link)

    async def baixar(links):
        return None

    resultado = asyncio.run(fila.consumir(baixar, fila=f))
    assert resultado.itens[0].nome  # slug serve p/ exibição
    assert f.nome_no_cache(link) == ""  # mas não bloqueia a busca real


def test_motivo_generico_nao_e_motivo():
    assert events.motivo_curto("Falha ou Pulada") == ""
    assert events.motivo_curto("erro ao aplicar tags: HTTP 429") == (
        "limite de requisições (429)"
    )


def test_emit_progress_json_fase_interna_e_texto_puro(capsys):
    from types import SimpleNamespace

    from qobuz_dl.downloads import downloader

    vistos = []
    events.assinar(vistos.append)
    downloader.emit_progress_json(
        SimpleNamespace(progress_json=False),
        "track_start",
        indice=7,
        track_id="t7",
        titulo="F7",
    )
    assert capsys.readouterr().out == ""
    assert vistos[-1]["evento"] == "fase" and vistos[-1]["fase"] == "baixando"
    # Com Atalho ativo, --progress-json não vaza JSON no resultado.
    a = _novo()
    atalho._ATIVO = a
    try:
        downloader.emit_progress_json(
            SimpleNamespace(progress_json=True), "faixa_concluida", indice=7
        )
    finally:
        atalho._ATIVO = None
    assert capsys.readouterr().out == ""


def test_prontas_do_delegado_vem_dos_itens_e_sem_duplicar_falha(monkeypatch):
    monkeypatch.setenv("QOBUZ_DL_PROFILE", "principal")
    a = _novo()
    item = fila.Item(
        "",
        "",
        "https://www.qobuz.com/album/x/abc",
        "andamento",
        programa="qobuz",
        perfil="outro",
    )
    a.definir_item(item, 1, 1, 0)
    detalhe = [{"numero": "07", "titulo": "F7", "motivo_curto": "falha de rede"}]
    # Formato real da sessão externa: prontas só no item (1 reaproveitada +
    # 1 nova), falhas na raiz E no item.
    dados_dono = {
        "ok": False,
        "programa": "qobuz",
        "faixas": 3,
        "novas": 1,
        "puladas": 0,
        "falhas": 1,
        "parcial": True,
        "falhas_detalhe": detalhe,
        "itens": [
            {
                "programa": "qobuz",
                "tipo": "album",
                "nome": "X — Disco",
                "ok": False,
                "total": 3,
                "novas": 1,
                "puladas": 0,
                "falhas": 1,
                "prontas": 2,
                "parcial": True,
                "falhas_detalhe": detalhe,
            }
        ],
    }
    a.finalizar_item(
        fila.ItemResultado(
            link=item.link,
            programa="qobuz",
            tipo="album",
            ok=False,
            motivo="parcial: 2/3 prontas, 1 falha(s)",
            dados=dados_dono,
        )
    )
    texto, dados = a.resumo(ok=False)
    assert "2/3 prontas" in texto
    assert texto.count("falhou: 07 F7") == 1
    assert dados["prontas"] == 2


def test_falhas_mesmo_numero_e_titulo_nao_somem(monkeypatch):
    monkeypatch.setenv("QOBUZ_DL_PROFILE", "principal")
    a = _novo()
    item = fila.Item(
        "",
        "",
        "https://www.qobuz.com/album/x/abc",
        "andamento",
        programa="qobuz",
        perfil="outro",
    )
    a.definir_item(item, 1, 1, 0)
    detalhe = [
        {"numero": "01", "titulo": "Intro", "motivo_curto": "falha de rede"},
        {"numero": "01", "titulo": "Intro", "motivo_curto": "login expirado"},
    ]
    a.finalizar_item(
        fila.ItemResultado(
            link=item.link,
            programa="qobuz",
            tipo="album",
            ok=False,
            motivo="parcial: 1/3 prontas, 2 falha(s)",
            dados={
                "ok": False,
                "faixas": 3,
                "novas": 1,
                "falhas": 2,
                "prontas": 1,
                "parcial": True,
                "falhas_detalhe": detalhe,
                "itens": [
                    {
                        "nome": "X — Disco",
                        "total": 3,
                        "novas": 1,
                        "falhas": 2,
                        "prontas": 1,
                        "parcial": True,
                        "falhas_detalhe": detalhe,
                    }
                ],
            },
        )
    )
    texto, dados = a.resumo(ok=False)
    assert texto.count("falhou: 01 Intro") == 2
    assert len(dados["itens"][0]["falhas_detalhe"]) == 2


def test_espera_retry_sem_identidade_contagem_sem_fantasma():
    agora = [100.0]
    a = _novo(relogio=lambda: agora[0])
    events.lancamento_iniciado("/m/A", "Album", "WILD", "KATSEYE", "1", 13)
    # Retry do download direto: fase esperando sem pasta/id/número.
    events.fase(fase="esperando", tentativa=2, tentativas=5, espera_s=20)
    assert a.titulo() == "⚠ Qobuz lento · tenta 2/5 · 20 s"
    agora[0] += 5
    assert a.titulo() == "⚠ Qobuz lento · tenta 2/5 · 15 s"
    assert a._em_voo_sem_pasta == {}  # sem faixa fantasma em voo
    assert a._paralelo() is False
