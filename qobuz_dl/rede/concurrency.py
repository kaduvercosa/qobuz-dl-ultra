"""Helpers para executar trabalho assíncrono com concorrência limitada.

O lote em si roda no pool do núcleo compartilhado
(``ultra_core.pool.run_pool``, ultra-core 0.9.0): número fixo de workers
consumindo uma ``asyncio.Queue(maxsize=workers * 2)``, com o produtor
bloqueando quando a fila enche (backpressure) em vez de enfileirar o
lote inteiro de uma vez. Nunca se cria uma task/coroutine por item.

O que fica aqui é o que o pool genérico não sabe: chamadas simultâneas
a ``run_bounded`` que usam o mesmo ``limit`` compartilham um semáforo
por event loop. Assim, dois fluxos paralelos independentes (ex.: dois
álbuns de uma playlist) não multiplicam o teto configurado em
``max_workers`` -- cada fila controla só o backlog da própria chamada,
e o semáforo compartilhado controla o total em execução.

``run_pool_protegido`` é a única porta de entrada para o pool neste
programa (inclusive retroativo de tags e segmentos, que não usam o
semáforo): ele supervisiona o ``run_pool`` do ultra-core 0.9.0 nos
pontos de cancelamento que a revisão do núcleo apontou e que o 0.9.0
publicado ainda não trata (devin, ultra-core PRs #17/#18):

- worker que levanta ``CancelledError`` por conta própria (ou se
  autocancela) com a fila cheia travava o lote no caminho manual do
  Python 3.10 e virava ``KeyError`` no caminho ``TaskGroup``;
- worker que trata o cancelamento externo e retorna normalmente fazia
  o consumidor puxar o próximo item e travar esperando sentinela que
  o produtor cancelado nunca envia;
- cancelamento externo durante a limpeza após falha do iterável se
  perdia (subia a falha do iterável) ou interrompia a limpeza
  assíncrona do worker com um segundo cancelamento.

O supervisor roda o pool numa task própria, protegida por ``shield``:
cancelamento de quem chamou cancela o pool uma única vez, aguarda a
limpeza terminar (mesmo se cancelarem de novo) e só então propaga
``CancelledError``. ``CancelledError`` espontâneo do worker vira um
marcador interno: os itens restantes não são processados e, com o
lote encerrado sem travar, o cancelamento propaga. Quando o núcleo
corrigir esses pontos, este supervisor pode sair.
"""

import asyncio
import contextvars
import weakref
from collections.abc import Awaitable, Callable, Iterable, Sequence
from typing import TypeVar, cast

from ultra_core.pool import run_pool

__all__ = ["run_bounded", "run_pool_protegido"]

T = TypeVar("T")
R = TypeVar("R")

# Marcador interno: o worker levantou CancelledError sem cancelamento
# externo pedido. Nunca aparece no resultado de quem chamou -- vira
# CancelledError propagado depois que o lote encerra.
_CANCELAMENTO_ESPONTANEO = object()

# Um semáforo por event loop e limite: não compartilha objetos asyncio entre
# loops diferentes e permite que testes/consumidores usem limites distintos.
_semaphores_por_loop: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[int, asyncio.Semaphore]
] = weakref.WeakKeyDictionary()


# Limites cujo slot compartilhado a tarefa atual JÁ segura. Serve para detectar
# um ``run_bounded`` aninhado com o mesmo ``limit``: o de dentro esperaria um
# slot que só o de fora (que está esperando por ele) poderia liberar -- trava
# para sempre. Cada worker enxerga a própria cópia do contexto, então um worker
# não "vaza" o marcador para os vizinhos.
_slots_seguros: contextvars.ContextVar[frozenset[int]] = contextvars.ContextVar(
    "run_bounded_slots_seguros", default=frozenset()
)


def _global_semaphore(limit: int) -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    por_limite = _semaphores_por_loop.get(loop)
    if por_limite is None:
        por_limite = {}
        _semaphores_por_loop[loop] = por_limite
    semaphore = por_limite.get(limit)
    if semaphore is None:
        semaphore = asyncio.Semaphore(limit)
        por_limite[limit] = semaphore
    return semaphore


async def run_pool_protegido(
    items: Iterable[T],
    worker: Callable[[int, T], Awaitable[R]],
    *,
    workers: int,
    queue_size: int,
) -> list[R | Exception]:
    """``run_pool`` do núcleo com o cancelamento supervisionado.

    Mesmo contrato do pool (ordem original, exceção por item sem
    cancelar o lote, backpressure com fila limitada), mais as
    garantias de cancelamento descritas no topo do módulo: externo
    propaga depois da limpeza, espontâneo do worker não trava nem
    vira ``KeyError``, e worker que engole o cancelamento não puxa o
    próximo item.
    """
    # externo: quem chamou cancelou (o supervisor cancela o pool uma
    # vez). espontaneo: um worker levantou CancelledError por conta
    # própria; o resto do lote não processa.
    estado: dict[str, object] = {
        "externo": False,
        "espontaneo": False,
        "fatal": None,
        "produtor_falhou": False,
        "produtor_marcador": False,
    }

    def _itens_protegidos() -> Iterable[T]:
        # O produtor do pool puxa daqui: se o iterável falhar, o pool
        # já entra em encerramento (cancela os consumidores e aguarda
        # a limpeza). Registrar a falha permite ao supervisor NÃO
        # cancelar a task do pool nesse momento -- no caminho manual
        # (3.10), esse cancelamento cairia no gather interno e
        # cancelaria os workers de novo, interrompendo a limpeza.
        # CancelledError/KeyboardInterrupt/SystemExit do iterável
        # viram marcador: soltos na task do produtor, travariam o
        # lote (manual) ou interromperiam a limpeza de quem chamou.
        try:
            yield from items
        except asyncio.CancelledError:
            estado["produtor_falhou"] = True
            estado["produtor_marcador"] = True
            estado["espontaneo"] = True
            raise RuntimeError("iterável cancelado") from None
        except (KeyboardInterrupt, SystemExit) as exc:
            estado["produtor_falhou"] = True
            estado["produtor_marcador"] = True
            if estado["fatal"] is None:
                estado["fatal"] = exc
            raise RuntimeError("iterável interrompido") from None
        except BaseException:
            estado["produtor_falhou"] = True
            raise

    def _interromper_lote() -> None:
        # Interrupção num worker (Ctrl+C ou CancelledError espontâneo)
        # para o lote inteiro: cancela a task do pool para os outros
        # workers receberem o cancelamento já -- sem isto, quem estava
        # esperando rede seguiria para a gravação depois do Ctrl+C, e
        # o produtor drenaria o lote inteiro pulando itens.
        estado["externo"] = True
        tarefa = estado.get("tarefa")
        if isinstance(tarefa, asyncio.Task) and not tarefa.done():
            tarefa.cancel()

    async def _worker_protegido(index: int, item: T) -> R:
        if estado["espontaneo"]:
            return cast(R, _CANCELAMENTO_ESPONTANEO)
        try:
            resultado = await worker(index, item)
        except asyncio.CancelledError:
            if estado["externo"] or estado["produtor_falhou"]:
                # Cancelamento de encerramento (externo ou do pool
                # após falha do iterável): propaga para o consumidor
                # sair -- absorver como espontâneo devolveria o
                # consumidor à fila sem sentinelas e travaria o lote.
                raise
            estado["espontaneo"] = True
            _interromper_lote()
            return cast(R, _CANCELAMENTO_ESPONTANEO)
        except (KeyboardInterrupt, SystemExit) as exc:
            # Ctrl+C (o handler de SIGINT faz sys.exit(130)) pode cair
            # no código síncrono de um worker. KeyboardInterrupt/
            # SystemExit dentro de task filha tem tratamento especial
            # no asyncio e interromperia a limpeza de quem chamou
            # (ex.: fechar a sessão HTTP no finally do retroativo):
            # guarda a exceção, pula o resto do lote e o supervisor a
            # relança no contexto de quem chamou, com o lote encerrado.
            if estado["fatal"] is None:
                estado["fatal"] = exc
            estado["espontaneo"] = True
            _interromper_lote()
            return cast(R, _CANCELAMENTO_ESPONTANEO)
        if estado["externo"] or estado["produtor_falhou"]:
            # O worker tratou o cancelamento e retornou: sem este
            # relançamento, o consumidor puxaria o próximo item e o
            # lote travaria esperando a sentinela do produtor
            # cancelado.
            raise asyncio.CancelledError
        return resultado

    tarefa = asyncio.create_task(
        run_pool(
            _itens_protegidos(),
            _worker_protegido,
            workers=workers,
            queue_size=queue_size,
        )
    )
    estado["tarefa"] = tarefa
    try:
        resultados = await asyncio.shield(tarefa)
    except BaseException as interrupcao:
        # Interrupção de quem chamou (cancelamento, Ctrl+C/SystemExit
        # do handler de SIGINT caindo nesta espera, ou falha fatal do
        # próprio pool): cancela o pool uma única vez e aguarda a
        # limpeza dos workers protegida de novas interrupções -- um
        # segundo Ctrl+C/timeout não interrompe a limpeza assíncrona,
        # e o que propaga é a interrupção original, não uma falha do
        # iterável que estivesse encerrando o lote. Sem isto, a task
        # do pool ficaria órfã baixando depois da interrupção.
        estado["externo"] = True
        if not estado["produtor_falhou"]:
            tarefa.cancel()
        while not tarefa.done():
            try:
                await asyncio.shield(tarefa)
            except BaseException:
                continue
        if estado["fatal"] is not None and isinstance(
            interrupcao, asyncio.CancelledError
        ):
            # O cancelamento do pool foi o supervisor parando os
            # outros workers após o Ctrl+C num deles: propaga o
            # Ctrl+C original, não o cancelamento interno.
            raise cast(BaseException, estado["fatal"]) from None
        if estado["produtor_marcador"] and isinstance(interrupcao, RuntimeError):
            # O RuntimeError é só o marcador do iterável: propaga a
            # interrupção de verdade (cancelamento ou Ctrl+C).
            if estado["fatal"] is not None:
                raise cast(BaseException, estado["fatal"]) from None
            raise asyncio.CancelledError from None
        raise
    if estado["fatal"] is not None:
        raise cast(BaseException, estado["fatal"])
    if any(resultado is _CANCELAMENTO_ESPONTANEO for resultado in resultados):
        raise asyncio.CancelledError
    return resultados


async def run_bounded(
    items: Sequence[T],
    worker: Callable[[int, T], Awaitable[R]],
    *,
    limit: int,
) -> list[R | Exception]:
    """Execute itens preservando a ordem e respeitando o teto compartilhado.

    ``limit`` limita simultaneamente os workers desta chamada e o conjunto de
    chamadas ``run_bounded`` com o mesmo limite no mesmo event loop. A fila
    entre produtor e workers é limitada (``workers * 2``): o produtor só
    avança quando há espaço, então um lote enorme não materializa o lote
    inteiro na fila. Exceções comuns são retornadas no lugar do resultado
    daquele item, sem cancelar os demais; cancelamentos propagam depois que
    produtor e workers forem cancelados e aguardados (Ctrl+C continua
    saindo com 130, sem task órfã).

    Chamada aninhada com o mesmo ``limit`` (feita de dentro de um worker de
    outro ``run_bounded``): o worker de fora já segura um slot, então a de
    dentro roda os itens um de cada vez, aproveitando esse slot. Assim não há
    espera circular (travamento) e o teto total continua respeitado.
    """
    if limit <= 0:
        raise ValueError("limit deve ser maior que zero")
    if not items:
        return []

    aninhado = limit in _slots_seguros.get()
    if aninhado:
        # Um worker só, sem semáforo: o slot já é do worker de fora.
        return await run_pool_protegido(items, worker, workers=1, queue_size=2)

    semaphore = _global_semaphore(limit)
    worker_count = min(limit, len(items))

    async def _com_slot(index: int, item: T) -> R:
        async with semaphore:
            marcador = _slots_seguros.set(_slots_seguros.get() | {limit})
            try:
                return await worker(index, item)
            finally:
                _slots_seguros.reset(marcador)

    return await run_pool_protegido(
        items,
        _com_slot,
        workers=worker_count,
        queue_size=worker_count * 2,
    )
