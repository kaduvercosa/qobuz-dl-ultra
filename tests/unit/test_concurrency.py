"""Testes do helper genérico de concorrência limitada.

Desde a fatia do pool com backpressure, o ``run_bounded`` roda sobre o
``ultra_core.pool.run_pool`` (ultra-core 0.9.1, direto, sem supervisor
local): workers fixos + fila limitada (``workers * 2``), mantendo aqui
o semáforo compartilhado entre chamadas com o mesmo ``limit`` e o
tratamento do aninhado. O contrato de erro fatal/cancelamento é do
núcleo; os testes abaixo travam que ele vale também pela fachada.
"""

import asyncio
from collections.abc import Iterator, Sequence

import pytest

from qobuz_dl import concurrency as modulo_concurrency
from qobuz_dl.concurrency import run_bounded

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("limit", [0, -1])
async def test_run_bounded_rejeita_limite_nao_positivo(limit: int):
    async def worker(index: int, item: int) -> int:
        return item

    with pytest.raises(ValueError):
        await run_bounded([1], worker, limit=limit)


async def test_run_bounded_preserva_ordem_original():
    primeiro_terminou = asyncio.Event()
    liberar_primeiro = asyncio.Event()

    async def worker(index: int, item: str) -> str:
        if index == 0:
            await liberar_primeiro.wait()
            primeiro_terminou.set()
        else:
            primeiro_terminou.set()
        return item.upper()

    task = asyncio.create_task(run_bounded(["primeiro", "segundo"], worker, limit=2))
    await primeiro_terminou.wait()
    liberar_primeiro.set()

    assert await task == ["PRIMEIRO", "SEGUNDO"]


async def test_run_bounded_respeita_teto_real_de_concorrencia():
    limit = 3
    started = 0
    active = 0
    peak = 0
    limit_reached = asyncio.Event()
    liberar_workers = asyncio.Event()

    async def worker(index: int, item: int) -> int:
        nonlocal started, active, peak
        started += 1
        active += 1
        peak = max(peak, active)
        if started == limit:
            limit_reached.set()
        try:
            await liberar_workers.wait()
            return item
        finally:
            active -= 1

    task = asyncio.create_task(run_bounded(list(range(9)), worker, limit=limit))
    await limit_reached.wait()

    # Enquanto os três primeiros worker aguardam a barreira, nenhum quarto
    # worker pode ter começado.
    assert started == limit
    assert active == limit
    assert peak == limit

    liberar_workers.set()
    assert await task == list(range(9))
    assert peak == limit
    assert active == 0


async def test_run_bounded_devolve_excecao_e_processa_demais_itens():
    processados: list[int] = []

    async def worker(index: int, item: int) -> int:
        processados.append(item)
        if item == 2:
            raise ValueError("falha isolada")
        return item * 10

    resultados = await run_bounded([0, 1, 2, 3], worker, limit=2)

    assert resultados[0:2] == [0, 10]
    assert isinstance(resultados[2], ValueError)
    assert str(resultados[2]) == "falha isolada"
    assert resultados[3] == 30
    assert sorted(processados) == [0, 1, 2, 3]


async def test_run_bounded_cancelamento_aguarda_todos_os_workers():
    started = 0
    finalized = 0
    enough_started = asyncio.Event()
    nunca_liberar = asyncio.Event()

    async def worker(index: int, item: int) -> int:
        nonlocal started, finalized
        started += 1
        if started == 2:
            enough_started.set()
        try:
            await nunca_liberar.wait()
            return item
        finally:
            finalized += 1

    task = asyncio.create_task(run_bounded([1, 2, 3, 4], worker, limit=2))
    await enough_started.wait()
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert started == 2
    assert finalized == 2


async def test_run_bounded_compartilha_limite_entre_chamadas_concorrentes():
    limit = 2
    active = 0
    peak = 0
    started = 0
    enough_started = asyncio.Event()
    liberar = asyncio.Event()

    async def worker(index: int, item: int) -> int:
        nonlocal active, peak, started
        active += 1
        started += 1
        peak = max(peak, active)
        if started >= limit:
            enough_started.set()
        try:
            await liberar.wait()
            return item
        finally:
            active -= 1

    first = asyncio.create_task(run_bounded([1, 2, 3], worker, limit=limit))
    second = asyncio.create_task(run_bounded([4, 5, 6], worker, limit=limit))
    await enough_started.wait()
    await asyncio.sleep(0)
    assert active == limit
    assert peak == limit

    liberar.set()
    first_results, second_results = await asyncio.gather(first, second)
    assert first_results == [1, 2, 3]
    assert second_results == [4, 5, 6]
    assert peak == limit
    assert active == 0


async def test_run_bounded_aninhado_com_mesmo_limite_nao_trava():
    # O worker de fora segura um slot; o run_bounded de dentro, com o mesmo
    # limite, esperaria um slot que so' o de fora liberaria (espera circular).
    limit = 2
    ativos = 0
    pico = 0

    async def interno(index: int, item: int) -> int:
        nonlocal ativos, pico
        ativos += 1
        pico = max(pico, ativos)
        await asyncio.sleep(0)
        ativos -= 1
        return item * 2

    async def externo(index: int, item: int) -> list:
        return await run_bounded([item, item + 10], interno, limit=limit)

    resultados = await asyncio.wait_for(
        run_bounded([1, 2, 3, 4], externo, limit=limit), timeout=2
    )

    assert resultados == [[2, 22], [4, 24], [6, 26], [8, 28]]
    assert pico <= limit  # o teto total continua respeitado


async def test_run_bounded_vazio_nao_chama_worker():
    chamou = False

    async def worker(index: int, item: int) -> int:
        nonlocal chamou
        chamou = True
        return item

    assert await run_bounded([], worker, limit=4) == []
    assert chamou is False


async def test_run_bounded_limit_um_roda_um_de_cada_vez_na_ordem():
    ordem: list[int] = []
    ativos = 0
    pico = 0

    async def worker(index: int, item: int) -> int:
        nonlocal ativos, pico
        ativos += 1
        pico = max(pico, ativos)
        await asyncio.sleep(0)
        ordem.append(item)
        ativos -= 1
        return item * 10

    resultados = await run_bounded([3, 1, 2], worker, limit=1)

    assert resultados == [30, 10, 20]
    assert ordem == [3, 1, 2]  # um worker só: ordem de entrada = de execução
    assert pico == 1


class _ListaContada(Sequence):
    """Sequência que conta quantos itens o produtor já puxou dela."""

    def __init__(self, total: int):
        self._itens = list(range(total))
        self.puxados = 0

    def __len__(self) -> int:
        return len(self._itens)

    def __getitem__(self, indice):
        return self._itens[indice]

    def __iter__(self) -> Iterator[int]:
        for item in self._itens:
            self.puxados += 1
            yield item


async def test_run_bounded_backpressure_produtor_espera_fila_cheia():
    # Com os workers bloqueados, o produtor só pode ter puxado o que cabe
    # em voo: workers executando + fila limitada (workers * 2) + 1 na mão
    # do produtor. Antes (fila ilimitada preenchida de uma vez), ele puxava
    # o lote inteiro antes de qualquer item terminar.
    limit = 2
    itens = _ListaContada(50)
    comecaram = 0
    liberar = asyncio.Event()
    dois_comecaram = asyncio.Event()

    async def worker(index: int, item: int) -> int:
        nonlocal comecaram
        comecaram += 1
        if comecaram == limit:
            dois_comecaram.set()
        await liberar.wait()
        return item

    task = asyncio.create_task(run_bounded(itens, worker, limit=limit))
    await dois_comecaram.wait()
    # Dá tempo de o produtor encher a fila e bloquear nela.
    for _ in range(20):
        await asyncio.sleep(0)

    assert comecaram == limit
    assert itens.puxados <= limit + limit * 2 + 1
    assert itens.puxados < 50

    liberar.set()
    assert await task == list(range(50))
    assert itens.puxados == 50


async def test_run_bounded_usa_pool_do_nucleo_com_fila_limitada(monkeypatch):
    # Contrato com o ultra-core: workers = limit (limitado ao tamanho do
    # lote), fila de workers * 2 (nunca ilimitada) e o predicado do
    # programa, que nunca marca falha comum de item como fatal.
    chamadas = []
    run_pool_real = modulo_concurrency.run_pool

    async def run_pool_espiao(items, worker, *, workers, queue_size, is_fatal):
        chamadas.append((workers, queue_size, is_fatal))
        return await run_pool_real(
            items,
            worker,
            workers=workers,
            queue_size=queue_size,
            is_fatal=is_fatal,
        )

    monkeypatch.setattr(modulo_concurrency, "run_pool", run_pool_espiao)

    async def worker(index: int, item: int) -> int:
        return item

    assert await run_bounded(list(range(10)), worker, limit=3) == list(range(10))
    assert [(workers, fila) for workers, fila, _ in chamadas] == [(3, 6)]
    assert chamadas[0][2] is modulo_concurrency.falha_de_item_nao_eh_fatal


async def test_run_bounded_cancelamento_com_fila_cheia_sem_orfas():
    # Cancelar com o produtor bloqueado na fila cheia (backpressure) tem
    # de encerrar produtor e workers, sem deixar task órfã no loop.
    comecou = asyncio.Event()
    nunca_liberar = asyncio.Event()
    finalizados = 0

    async def worker(index: int, item: int) -> int:
        nonlocal finalizados
        comecou.set()
        try:
            await nunca_liberar.wait()
            return item
        finally:
            finalizados += 1

    antes = asyncio.all_tasks()
    task = asyncio.create_task(run_bounded(list(range(50)), worker, limit=1))
    await comecou.wait()
    for _ in range(20):
        await asyncio.sleep(0)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert finalizados == 1  # só o item em execução; a fila não disparou
    assert asyncio.all_tasks() == antes


async def test_run_bounded_excecao_nao_cancela_lote_nem_muda_ordem():
    async def worker(index: int, item: int) -> int:
        # Termina fora de ordem de propósito: o último volta primeiro.
        await asyncio.sleep(0.01 * (5 - item))
        if item in (1, 3):
            raise RuntimeError(f"falha {item}")
        return item * 100

    resultados = await run_bounded([0, 1, 2, 3, 4], worker, limit=5)

    assert resultados[0] == 0
    assert isinstance(resultados[1], RuntimeError)
    assert resultados[2] == 200
    assert isinstance(resultados[3], RuntimeError)
    assert resultados[4] == 400


# --- Contrato de fatal/cancelamento do núcleo (ultra-core 0.9.1) ---
# Estes casos eram cobertos pelo supervisor local ``run_pool_protegido``
# sobre o 0.9.0 (apontamentos devin, ultra-core PRs #17/#18); com a
# correção no núcleo, o supervisor saiu e os testes de regressão ficam,
# agora exercitando o ``run_pool`` direto pela fachada.


def test_supervisor_local_do_pool_foi_removido():
    # Nada de proteção local contornando o pool: quem garante o
    # contrato é o ultra-core 0.9.1.
    assert not hasattr(modulo_concurrency, "run_pool_protegido")


def test_predicado_do_programa_nunca_marca_falha_comum_como_fatal():
    # Comportamento aprovado: Exception comum volta na posição do item
    # (testes acima); só o que o núcleo sempre trata como fatal
    # (BaseException, erro do iterável, CancelledError espontâneo)
    # encerra o lote.
    predicado = modulo_concurrency.falha_de_item_nao_eh_fatal
    assert predicado(ValueError("falha do item")) is False
    assert predicado(RuntimeError("falha do item")) is False
    assert predicado(OSError("disco")) is False


async def test_run_bounded_worker_cancelled_espontaneo_fila_cheia_nao_trava():
    # Worker levanta CancelledError por conta própria com a fila cheia:
    # no pool 0.9.0 isso travava o lote (caminho manual do 3.10, produtor
    # bloqueado na fila) -- no 0.9.1 propaga como cancelamento, sem órfãs e
    # sem processar o resto do lote.
    processados: list[int] = []

    async def worker(index: int, item: int) -> int:
        processados.append(item)
        raise asyncio.CancelledError

    antes = asyncio.all_tasks()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(run_bounded(list(range(50)), worker, limit=1), timeout=5)
    assert processados == [0]
    assert asyncio.all_tasks() == antes


async def test_run_bounded_worker_autocancelado_nao_vira_keyerror():
    # Worker que cancela a própria task no último item: no pool 0.9.0
    # (TaskGroup) o item ficava sem resultado e subia KeyError.
    async def worker(index: int, item: int) -> int:
        tarefa = asyncio.current_task()
        assert tarefa is not None
        tarefa.cancel()
        await asyncio.sleep(0)
        return item

    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(run_bounded([1], worker, limit=1), timeout=5)


async def test_run_bounded_worker_que_engole_cancelamento_nao_trava():
    # Worker trata o cancelamento externo e retorna normalmente: o
    # consumidor não pode puxar o próximo item (o produtor cancelado
    # nunca envia a sentinela e o lote travava).
    comecou = asyncio.Event()
    processados: list[int] = []

    async def worker(index: int, item: int) -> int:
        processados.append(item)
        comecou.set()
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            return item
        return item

    task = asyncio.create_task(run_bounded(list(range(50)), worker, limit=1))
    await comecou.wait()
    for _ in range(20):
        await asyncio.sleep(0)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=5)
    assert processados == [0]


async def test_run_bounded_cancelamento_na_limpeza_nao_se_perde_nem_interrompe():
    # Falha do iterável encerra o lote e o worker entra em limpeza
    # assíncrona; cancelar nesse momento tem de propagar o
    # cancelamento (não a falha do iterável) sem interromper a
    # limpeza -- nem com um segundo cancelamento.
    limpeza_comecou = asyncio.Event()
    estado = {"limpeza_terminou": False}

    class _IteravelQueFalha(Sequence):
        # Três itens para a fila (workers * 2 = 2) encher e o produtor
        # bloquear nela: só assim o consumidor pega o primeiro item e o
        # worker entra em execução antes de o iterável falhar. Com um
        # item só, o produtor falha antes de qualquer worker começar
        # (item novo não começa após fatal) e não há limpeza para
        # cancelar no meio.
        def __len__(self) -> int:
            return 3

        def __getitem__(self, indice):
            return indice

        def __iter__(self) -> Iterator[int]:
            yield 0
            yield 1
            yield 2
            raise RuntimeError("iterável falhou")

    async def worker(index: int, item: int) -> int:
        try:
            await asyncio.sleep(10)
        finally:
            limpeza_comecou.set()
            await asyncio.sleep(0.3)
            estado["limpeza_terminou"] = True
        return item

    task = asyncio.create_task(
        run_bounded(_IteravelQueFalha(), worker, limit=1)  # type: ignore[arg-type]
    )
    # wait_for: se a limpeza nunca começar, o teste falha em vez de travar.
    await asyncio.wait_for(limpeza_comecou.wait(), timeout=5)
    task.cancel()
    await asyncio.sleep(0.05)
    task.cancel()  # segundo cancelamento não interrompe a limpeza

    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=5)
    assert estado["limpeza_terminou"] is True


async def test_run_bounded_falha_do_iteravel_propaga_original():
    class _IteravelQueFalha(Sequence):
        def __len__(self) -> int:
            return 3

        def __getitem__(self, indice):
            return indice

        def __iter__(self) -> Iterator[int]:
            yield 0
            yield 1
            raise RuntimeError("iterável falhou")

    async def worker(index: int, item: int) -> int:
        return item

    with pytest.raises(RuntimeError, match="iterável falhou"):
        await asyncio.wait_for(
            run_bounded(_IteravelQueFalha(), worker, limit=1),  # type: ignore[arg-type]
            timeout=5,
        )


async def test_run_bounded_excecao_fatal_do_worker_propaga():
    # BaseException que não é cancelamento nunca vira resultado do
    # item: propaga e encerra o lote, sem task órfã.
    class _Fatal(BaseException):
        pass

    async def worker(index: int, item: int) -> int:
        raise _Fatal

    antes = asyncio.all_tasks()
    with pytest.raises(_Fatal):
        await asyncio.wait_for(run_bounded(list(range(10)), worker, limit=1), timeout=5)
    assert asyncio.all_tasks() == antes


@pytest.mark.parametrize("fatal", [KeyboardInterrupt, SystemExit])
async def test_run_bounded_ctrl_c_sincrono_no_worker_propaga_com_limpeza(fatal):
    # Ctrl+C pode cair no código síncrono do worker (ex.: gravando
    # tags no retroativo): propaga para quem chamou com o lote
    # encerrado, para o finally de quem chamou (fechar sessão etc.)
    # rodar -- KeyboardInterrupt/SystemExit solto em task filha
    # interromperia essa limpeza.
    processados: list[int] = []

    async def worker(index: int, item: int) -> int:
        processados.append(item)
        raise fatal

    antes = asyncio.all_tasks()
    # Sem wait_for: KeyboardInterrupt/SystemExit em task filha tem
    # tratamento especial no asyncio (3.10/3.11 derruba o runner);
    # quem chamou aguarda direto, como no programa.
    with pytest.raises(fatal):
        await run_bounded(list(range(10)), worker, limit=1)
    assert processados == [0]
    assert asyncio.all_tasks() == antes


async def test_run_bounded_ctrl_c_num_worker_para_os_outros():
    # Ctrl+C num worker interrompe o lote inteiro: o worker vizinho,
    # ainda esperando rede, não pode seguir para a "gravação" depois
    # da interrupção.
    gravou: list[int] = []
    vizinho_comecou = asyncio.Event()

    async def worker(index: int, item: int) -> int:
        if item == 0:
            await vizinho_comecou.wait()
            raise SystemExit(130)
        vizinho_comecou.set()
        await asyncio.sleep(10)  # esperando rede (ex.: capa)
        gravou.append(item)  # gravação que não pode acontecer
        return item

    with pytest.raises(SystemExit):
        await run_bounded([0, 1], worker, limit=2)
    assert gravou == []


@pytest.mark.parametrize("interrupcao", [SystemExit, asyncio.CancelledError])
async def test_run_bounded_iteravel_interrompido_com_worker_ativo(interrupcao):
    # Ctrl+C caindo no produtor (iterável levanta SystemExit/
    # CancelledError) com worker ativo: o encerramento do pool não
    # pode travar esperando sentinela, e a interrupção propaga.
    class _IteravelInterrompido(Sequence):
        def __len__(self) -> int:
            return 4

        def __getitem__(self, indice):
            return indice

        def __iter__(self) -> Iterator[int]:
            yield 0
            yield 1
            raise interrupcao

    async def worker(index: int, item: int) -> int:
        await asyncio.sleep(10)
        return item

    antes = asyncio.all_tasks()
    # Sem wait_for pelo mesmo motivo do Ctrl+C no worker (SystemExit
    # em task filha no 3.10/3.11).
    with pytest.raises(interrupcao):
        await run_bounded(_IteravelInterrompido(), worker, limit=1)  # type: ignore[arg-type]
    assert asyncio.all_tasks() == antes
