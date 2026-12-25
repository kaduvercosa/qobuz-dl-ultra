"""Anel do iOS no modo Atalho: bytes dentro da faixa e batida contra o "sem progresso".

O iOS pode cancelar o Long Command cujo anel não anda; o anel anda com os bytes
baixados (`progresso_bytes`, 0-85 % da faixa) e, se mesmo assim parar, com uma
batida lenta que SEMPRE anda (a reserva de 15 % cobre o pós-processamento).
"""

from __future__ import annotations

import asyncio
import os
from unittest import mock

from qobuz_dl import _partida, atalho, events, progresso_bytes


class _Gravador:
    def __init__(self) -> None:
        self.comandos: list[str] = []

    def __call__(self, comando: str) -> int:
        self.comandos.append(comando)
        return 0


def _relogio_manual(inicio: float = 100.0):
    agora = [inicio]

    def relogio() -> float:
        return agora[0]

    return agora, relogio


def _novo(**kw):
    events.reiniciar()
    progresso_bytes.reiniciar()
    a = atalho.Atalho(**kw)
    events.assinar(a.ao_evento)
    return a


def _fim(a) -> None:
    events.desassinar(a.ao_evento)
    progresso_bytes.reiniciar()


# --- bytes dentro da faixa --------------------------------------------------
def test_bytes_baixados_movem_o_anel_dentro_da_faixa() -> None:
    a = _novo(executar=_Gravador(), escala=100, batida=0)
    events.lancamento_iniciado("/m/A", "Album", "A", "X", "1", 2)
    assert a._anel_locked() == (0, 200)
    progresso_bytes.registrar("f1", 50, 100)
    assert a._anel_locked() == (42, 200)  # bytes ocupam 0-85 % da faixa
    progresso_bytes.registrar("f1", 100, 100)
    assert a._anel_locked() == (84, 200)  # o resto é reserva do pós-processo
    progresso_bytes.concluir("f1")
    events.faixa("/m/A", 1, "t1", "Um", "X", "concluido")
    assert a._anel_locked() == (100, 200)
    _fim(a)


def test_anel_nunca_anda_para_tras_quando_o_download_recomeca() -> None:
    a = _novo(executar=_Gravador(), escala=100, batida=0)
    events.lancamento_iniciado("/m/A", "Album", "A", "X", "1", 1)
    progresso_bytes.registrar("f1", 80, 100)
    assert a._anel_locked() == (68, 100)
    progresso_bytes.registrar("f1", 20, 100)  # nova tentativa do mesmo arquivo
    assert a._anel_locked() == (68, 100)
    progresso_bytes.registrar("f1", 90, 100)
    assert a._anel_locked() == (76, 100)
    _fim(a)


def test_faixas_em_paralelo_somam_no_anel() -> None:
    a = _novo(executar=_Gravador(), escala=100, batida=0)
    events.lancamento_iniciado("/m/A", "Album", "A", "X", "1", 4)
    progresso_bytes.registrar("f1", 50, 100)
    progresso_bytes.registrar("f2", 50, 100)
    assert a._anel_locked() == (85, 400)
    _fim(a)


def test_album_pronto_fecha_o_anel() -> None:
    a = _novo(executar=_Gravador(), escala=100, batida=0)
    events.lancamento_iniciado("/m/A", "Album", "A", "X", "1", 3)
    progresso_bytes.registrar("f1", 60, 100)
    events.lancamento_concluido("/m/A", True, _relatorio(3))
    progresso_bytes.concluir("f1")
    assert a._anel_locked() == (300, 300)
    _fim(a)


def _relatorio(total: int) -> dict:
    return {
        "identificacao": {"titulo": "Disco", "artista": "Artista"},
        "progresso": {
            "resumo": {
                "total": total,
                "concluidas": total,
                "puladas": 0,
                "falhas": 0,
                "pendentes": 0,
            }
        },
    }


def test_escala_1_e_o_modo_antigo_so_faixas_prontas() -> None:
    agora, relogio = _relogio_manual()
    a = _novo(executar=_Gravador(), relogio=relogio, escala=1, batida=1)
    events.lancamento_iniciado("/m/A", "Album", "A", "X", "1", 2)
    progresso_bytes.registrar("f1", 50, 100)
    agora[0] += 100  # nem os bytes nem a batida mexem no modo antigo
    assert a._anel_locked() == a._totais() == (0, 2)
    _fim(a)


def test_enviar_manda_o_anel_fino_ao_progress() -> None:
    gravador = _Gravador()
    a = _novo(executar=gravador, escala=100, batida=0)
    events.lancamento_iniciado("/m/A", "Album", "A", "X", "1", 2)
    a._enviar(forcar=True)
    assert gravador.comandos[-1] == "progress 0/200"
    progresso_bytes.registrar("f1", 50, 100)
    a._enviar()
    assert gravador.comandos[-1] == "progress 42/200"
    n = len(gravador.comandos)
    a._enviar()
    assert len(gravador.comandos) == n  # nada mudou, nada enviado
    _fim(a)


# --- batida -----------------------------------------------------------------
def test_batida_anda_uma_unidade_quando_o_anel_para() -> None:
    agora, relogio = _relogio_manual()
    a = _novo(executar=_Gravador(), relogio=relogio, escala=100, batida=8)
    events.lancamento_iniciado("/m/A", "Album", "A", "X", "1", 1)
    assert a._anel_locked() == (0, 100)
    agora[0] += 7.0
    assert a._anel_locked() == (0, 100)  # ainda dentro do prazo
    agora[0] += 1.5
    assert a._anel_locked() == (1, 100)
    agora[0] += 8.5
    assert a._anel_locked() == (2, 100)
    _fim(a)


def test_batida_nunca_fecha_o_anel_e_o_total_cresce_quando_a_reserva_acaba() -> None:
    agora, relogio = _relogio_manual()
    a = _novo(executar=_Gravador(), relogio=relogio, escala=100, batida=1)
    events.lancamento_iniciado("/m/A", "Album", "A", "X", "1", 1)
    anterior = (0, 100)
    for _ in range(400):
        agora[0] += 1.5
        n, m = a._anel_locked()
        assert n < m  # a batida nunca fecha o anel
        assert n >= anterior[0] and m >= anterior[1]  # e nada volta atrás
        anterior = (n, m)
    assert anterior[0] == 400  # o anel andou a cada batida, sem travar
    assert anterior[1] > 100  # a reserva acabou e o total cresceu
    _fim(a)


def test_batida_nao_mexe_em_anel_ja_fechado() -> None:
    agora, relogio = _relogio_manual()
    a = _novo(executar=_Gravador(), relogio=relogio, escala=100, batida=1)
    events.lancamento_iniciado("/m/A", "Album", "A", "X", "1", 1)
    events.faixa("/m/A", 1, "t1", "Um", "X", "concluido")
    assert a._anel_locked() == (100, 100)
    agora[0] += 50
    assert a._anel_locked() == (100, 100)
    _fim(a)


def test_progresso_real_assume_e_o_anel_nao_volta() -> None:
    agora, relogio = _relogio_manual()
    a = _novo(executar=_Gravador(), relogio=relogio, escala=100, batida=8)
    events.lancamento_iniciado("/m/A", "Album", "A", "X", "1", 1)
    a._anel_locked()
    for _ in range(3):
        agora[0] += 8.5
        a._anel_locked()
    assert a._anel_locked() == (3, 100)  # 3 batidas
    progresso_bytes.registrar("f1", 2, 100)  # o real (1) ainda está atrás
    assert a._anel_locked() == (3, 100)
    progresso_bytes.registrar("f1", 40, 100)
    assert a._anel_locked() == (34, 100)
    _fim(a)


def test_batida_antes_do_primeiro_lancamento_continua_da_partida() -> None:
    agora, relogio = _relogio_manual()
    a = _novo(executar=_Gravador(), relogio=relogio, escala=100, batida=8)
    assert a._anel_locked() == (0, 0)  # sem total: segue o `--indeterminate`
    agora[0] += 8.5
    base = len(_partida.ETAPAS) + 1
    assert a._anel_locked() == (base + 1, base + 1 + 100)
    # o 1º lançamento chega: o total real aparece e o que foi enviado não volta
    events.lancamento_iniciado("/m/A", "Album", "A", "X", "1", 2)
    n, m = a._anel_locked()
    assert (n, m) == (base + 1, 200)
    _fim(a)


def test_batida_zero_desliga() -> None:
    agora, relogio = _relogio_manual()
    a = _novo(executar=_Gravador(), relogio=relogio, escala=100, batida=0)
    events.lancamento_iniciado("/m/A", "Album", "A", "X", "1", 1)
    a._anel_locked()
    agora[0] += 1000
    assert a._anel_locked() == (0, 100)
    _fim(a)


def _maior_parada(a, agora, segundos: float, acao=None) -> float:
    """Maior tempo seguido SEM o anel (feito) andar, avançando o relógio de 0,5 em 0,5 s."""
    ultimo_n, desde, maior = None, agora[0], 0.0
    fim = agora[0] + segundos
    while agora[0] <= fim:
        if acao:
            acao(agora[0] - (fim - segundos))
        n, _ = a._anel_locked()
        if n != ultimo_n:
            maior = max(maior, agora[0] - desde)
            ultimo_n, desde = n, agora[0]
        agora[0] += 0.5
    return max(maior, agora[0] - desde)


def test_pos_processamento_longo_nao_deixa_o_anel_parar() -> None:
    # Regressão: com os bytes em 99 % o anel não tinha mais folga e ficava parado.
    agora, relogio = _relogio_manual()
    a = _novo(executar=_Gravador(), relogio=relogio, escala=1000, batida=8)
    events.lancamento_iniciado("/m/A", "Album", "A", "X", "1", 1)
    progresso_bytes.registrar("f1", 100, 100)
    assert a._anel_locked()[0] == 841  # bytes todos baixados: 85 % da faixa
    progresso_bytes.concluir("f1")  # falta tag/capa/letras
    assert _maior_parada(a, agora, 900) <= 8.5  # 15 min de pós-processo
    n, m = a._anel_locked()
    assert n < m
    _fim(a)


def test_rede_parada_e_retomada_nao_congela_o_anel() -> None:
    # Regressão: as batidas da parada inflavam o anel; ao retomar, ele congelava
    # até o progresso real alcançá-lo (minutos com o download andando).
    agora, relogio = _relogio_manual()
    a = _novo(executar=_Gravador(), relogio=relogio, escala=1000, batida=8)
    events.lancamento_iniciado("/m/A", "Album", "A", "X", "1", 1)
    progresso_bytes.registrar("f1", 20_000_000, 600_000_000)
    assert _maior_parada(a, agora, 300) <= 8.5  # rede parada 5 min

    def baixando(t: float) -> None:  # volta a 1 MB/s
        progresso_bytes.registrar("f1", 20_000_000 + int(t) * 1_000_000, 600_000_000)

    assert _maior_parada(a, agora, 300, baixando) <= 8.5
    _fim(a)


def test_sem_tamanho_total_o_anel_continua_andando() -> None:
    agora, relogio = _relogio_manual()
    a = _novo(executar=_Gravador(), relogio=relogio, escala=1000, batida=8)
    events.lancamento_iniciado("/m/A", "Album", "A", "X", "1", 1)

    def baixando(t: float) -> None:  # sem Content-Length: curva que achata
        progresso_bytes.registrar("f1", int(t) * 100_000, None)

    assert _maior_parada(a, agora, 1800, baixando) <= 8.5
    _fim(a)


def test_anel_fecha_cheio_no_fim_mesmo_depois_de_crescer() -> None:
    agora, relogio = _relogio_manual()
    a = _novo(executar=_Gravador(), relogio=relogio, escala=100, batida=1)
    events.lancamento_iniciado("/m/A", "Album", "A", "X", "1", 1)
    for _ in range(300):  # esgota a reserva e faz o total crescer
        agora[0] += 1.5
        a._anel_locked()
    events.faixa("/m/A", 1, "t1", "Um", "X", "concluido")
    n, m = a._anel_locked()
    assert n == m and m > 100
    _fim(a)


# --- ambiente ---------------------------------------------------------------
def test_escala_do_ambiente() -> None:
    assert atalho.escala_do_ambiente({}) == atalho.ESCALA_PADRAO == 1000
    assert atalho.escala_do_ambiente({"QOBUZ_DL_ATALHO_ESCALA": "1"}) == 1
    assert atalho.escala_do_ambiente({"QOBUZ_DL_ATALHO_ESCALA": "20"}) == 20
    assert atalho.escala_do_ambiente({"QOBUZ_DL_ATALHO_ESCALA": "0"}) == 1
    assert atalho.escala_do_ambiente({"QOBUZ_DL_ATALHO_ESCALA": "-7"}) == 1
    assert atalho.escala_do_ambiente({"QOBUZ_DL_ATALHO_ESCALA": "5000"}) == 1000
    for ruim in ("abc", "inf", "nan", " "):
        assert atalho.escala_do_ambiente({"QOBUZ_DL_ATALHO_ESCALA": ruim}) == 1000


def test_batida_do_ambiente() -> None:
    assert atalho.batida_do_ambiente({}) == atalho.BATIDA_PADRAO_S == 8.0
    assert atalho.batida_do_ambiente({"QOBUZ_DL_ATALHO_BATIDA_S": "0"}) == 0.0
    assert atalho.batida_do_ambiente({"QOBUZ_DL_ATALHO_BATIDA_S": "12,5"}) == 12.5
    assert atalho.batida_do_ambiente({"QOBUZ_DL_ATALHO_BATIDA_S": "-3"}) == 0.0
    for ruim in ("abc", "nan", "inf", " "):
        assert atalho.batida_do_ambiente({"QOBUZ_DL_ATALHO_BATIDA_S": ruim}) == 8.0


def test_construtor_le_o_ambiente_quando_nao_recebe_valores() -> None:
    amb = {"QOBUZ_DL_ATALHO_ESCALA": "50", "QOBUZ_DL_ATALHO_BATIDA_S": "3"}
    with mock.patch.dict(os.environ, amb):
        events.reiniciar()
        a = atalho.Atalho(executar=_Gravador())
        assert (a.escala, a.batida) == (50, 3.0)


# --- simulação --------------------------------------------------------------
def test_simulacao_com_escala_fina_fecha_o_anel_e_nunca_volta() -> None:
    gravador = _Gravador()
    with mock.patch.dict(os.environ, {"QOBUZ_DL_ATALHO_ESCALA": "100"}):
        asyncio.run(atalho.simular(pausa=0.01, executar=gravador, emitir_resumo=False))
    pares = [
        tuple(int(x) for x in c.split()[1].split("/"))
        for c in gravador.comandos
        if c.startswith("progress ") and "/" in c and "--" not in c
    ]
    assert pares
    assert pares[-1] == (1300, 1300)  # 13 faixas x 100
    feitos = [n for n, _ in pares]
    assert feitos == sorted(feitos)
    assert progresso_bytes.em_andamento() == 0


# --- anel cumulativo da rodada (guard do a-Shell) ---------------------------
class _GuardAShell:
    """Simula o a-Shell: guarda o maior `done` e rejeita um menor."""

    def __init__(self) -> None:
        self.comandos: list[str] = []
        self.maior_done = -1
        self.rejeicoes: list[str] = []

    def __call__(self, comando: str) -> int:
        self.comandos.append(comando)
        if comando.startswith("progress ") and "/" in comando and "--" not in comando:
            feito, _total = (int(x) for x in comando.split()[1].split("/"))
            if feito < self.maior_done:
                self.rejeicoes.append(comando)
            self.maior_done = max(self.maior_done, feito)
        return 0

    def pares(self) -> list[tuple[int, int]]:
        return [
            tuple(int(x) for x in c.split()[1].split("/"))  # type: ignore[misc]
            for c in self.comandos
            if c.startswith("progress ") and "/" in c and "--" not in c
        ]


def _album(a, indice: int, faixas: int, total_links: int, *, retry: bool = False):
    from qobuz_dl import fila

    item = fila.Item(
        "",
        "",
        f"https://play.qobuz.com/album/x{indice}",
        "andamento",
        programa="qobuz",
    )
    a.definir_item(item, indice, total_links, total_links - indice, retry=retry)
    events.lancamento_iniciado(f"/m/{indice}", "Album", "Disco", "Artista", "1", faixas)
    for i in range(1, faixas + 1):
        events.faixa(
            f"/m/{indice}", i, f"t{indice}-{i}", "Faixa", "Artista", "concluido"
        )
        a._enviar()
    a._enviar(forcar=True)
    a.finalizar_item(
        fila.ItemResultado(link=item.link, programa="qobuz", tipo="album", ok=True)
    )


def test_guard_20_depois_17_zero_rejeicoes() -> None:
    # Regressão do timeout: 20000/20000 e depois álbum de 17 zerava p/
    # 17000, o a-Shell rejeitava tudo e o iOS cancelava por sem progresso.
    guard = _GuardAShell()
    a = _novo(executar=guard, batida=0, escala=1000)
    _album(a, 1, 20, 2)
    _album(a, 2, 17, 2)
    assert guard.rejeicoes == []
    pares = guard.pares()
    assert (20000, 20000) in pares
    assert pares[-1] == (37000, 37000)
    assert [n for n, _ in pares] == sorted(n for n, _ in pares)
    assert [m for _, m in pares] == sorted(m for _, m in pares)  # denominador estável
    _fim(a)


def test_guard_retry_multiplo_zero_rejeicoes() -> None:
    guard = _GuardAShell()
    a = _novo(executar=guard, batida=0, escala=1000, modo_retry=True)
    for indice, faixas in ((1, 20), (2, 17), (3, 3)):
        _album(a, indice, faixas, 3, retry=True)
    assert guard.rejeicoes == []
    assert guard.pares()[-1] == (40000, 40000)
    _fim(a)


def test_guard_delegado_base_ambiente_e_total_json_zero_rejeicoes() -> None:
    from qobuz_dl import fila

    guard = _GuardAShell()
    a = _novo(executar=guard, batida=0, escala=1000)
    _album(a, 1, 20, 3)
    # Link 2 delegado: base vai p/ o ambiente da sessão externa dele.
    item_t = fila.Item(
        "", "", "https://tidal.com/browse/album/9", "andamento", programa="tidal"
    )
    base, escala = a.definir_item(item_t, 2, 3, 1)
    assert (base, escala) == ((20000, 20000), 1000)
    ambiente = fila.ambiente_delegacao(
        item_t, 2, 3, "/tmp/fila", anel_base=base, anel_escala=escala, token_ativo="tok"
    )
    assert ambiente[fila.ENV_ANEL] == "20000/20000"
    assert ambiente[fila.ENV_ANEL_ESCALA] == "1000"
    assert ambiente[fila.ENV_TOKEN_ATIVO] == "tok"
    # O delegado (sessão externa) continua o anel de 20000, não do zero.
    with mock.patch.dict(os.environ, ambiente):
        delegado = atalho.Atalho(executar=guard, batida=0)
        assert delegado.sessao_fila == (2, 3)
        assert delegado.escala == 1000
        events.assinar(delegado.ao_evento)
        events.lancamento_iniciado("/m/T", "Album", "Disco", "Artista", "9", 17)
        for i in range(1, 18):
            events.faixa("/m/T", i, f"tt{i}", "Faixa", "Artista", "concluido")
            delegado._enviar()
        delegado._enviar(forcar=True)
        _texto, dados = delegado.resumo(ok=True)
        events.desassinar(delegado.ao_evento)
    assert dados["total"] == 17
    assert dados["anel"][0] >= 37000
    # Consumidor avança o offset pelo total final do JSON interno.
    a.finalizar_item(
        fila.ItemResultado(
            link=item_t.link, programa="tidal", tipo="album", ok=True, dados=dados
        )
    )
    _album(a, 3, 3, 3)
    assert guard.rejeicoes == []
    assert guard.pares()[-1][0] >= 40000
    _fim(a)


def test_enviar_piso_auto_cura_reset_esquecido() -> None:
    guard = _GuardAShell()
    a = _novo(executar=guard, batida=0, escala=1000)
    _album(a, 1, 20, 2)
    # Reset esquecido: anel local e offset zerados à mão (caminho novo).
    a._anel_offset = (0, 0)
    a._anel_n = a._anel_m = 0
    a._anel_enviado = (0, 0)
    a._anel_link_fechado = True
    _album(a, 2, 17, 2)
    assert guard.rejeicoes == []
    assert guard.pares()[-1][0] > 20000
    _fim(a)


def test_partida_delegado_continua_da_base() -> None:
    ambiente = {
        "ULTRA_DL_FILA_SESSAO": "1",
        "ULTRA_DL_FILA_POSICAO": "2/3",
        "ULTRA_DL_FILA_ANEL": "20000/20000",
    }
    with mock.patch.dict(os.environ, ambiente):
        assert _partida.fracao() == (20001, 20007)


def test_guard_envio_final_nao_conta_ultimo_item_de_novo() -> None:
    # `finalizar` envia sem abrir outro item: o último álbum já entrou
    # no offset ao fechar e não pode somar outra vez (37000, não 54000).
    guard = _GuardAShell()
    a = _novo(executar=guard, batida=0, escala=1000)
    _album(a, 1, 20, 2)
    _album(a, 2, 17, 2)
    a._enviar(forcar=True)
    assert guard.rejeicoes == []
    assert guard.pares()[-1] == (37000, 37000)
    _fim(a)


def test_guard_delegado_por_flags_mesmo_perfil_zero_rejeicoes() -> None:
    # Item Qobuz com flags salvas (`-q 6`) é delegado pelo consumidor
    # mesmo no perfil atual: o pai pausa o banner e avança o offset
    # pelo total/anel do JSON do filho, senão o próximo álbum (17)
    # ficava abaixo do piso que o filho deixou no a-Shell (20006).
    from qobuz_dl import fila

    guard = _GuardAShell()
    a = _novo(executar=guard, batida=0, escala=1000)
    item = fila.Item(
        "",
        "",
        "https://play.qobuz.com/album/com-flags",
        "andamento",
        programa="qobuz",
        flags=["-q", "6"],
    )
    base, escala = a.definir_item(item, 1, 2, 1)
    assert (base, escala) == ((0, 0), 1000)
    assert a._banner_pausado is True
    assert a._itens_fila[-1]["delegado"] is True
    ambiente = fila.ambiente_delegacao(
        item, 1, 2, "/tmp/fila", anel_base=base, anel_escala=escala, token_ativo="tok"
    )
    with mock.patch.dict(os.environ, ambiente):
        filho = atalho.Atalho(executar=guard, batida=0)
        events.assinar(filho.ao_evento)
        events.lancamento_iniciado("/m/F", "Album", "Disco", "Artista", "7", 20)
        for i in range(1, 21):
            events.faixa("/m/F", i, f"tf{i}", "Faixa", "Artista", "concluido")
            filho._enviar()
        filho._enviar(forcar=True)
        _texto, dados = filho.resumo(ok=True)
        events.desassinar(filho.ao_evento)
    assert dados["total"] == 20
    a.finalizar_item(
        fila.ItemResultado(
            link=item.link, programa="qobuz", tipo="album", ok=True, dados=dados
        )
    )
    _album(a, 2, 17, 2)
    a._enviar(forcar=True)
    assert guard.rejeicoes == []
    pares = guard.pares()
    assert [n for n, _ in pares] == sorted(n for n, _ in pares)
    assert [m for _, m in pares] == sorted(m for _, m in pares)
    assert pares[-1][0] >= 37000
    _fim(a)
