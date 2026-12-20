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
"""

import asyncio
import contextvars
import weakref
from collections.abc import Awaitable, Callable, Sequence
from typing import TypeVar

from ultra_core.pool import run_pool

__all__ = ["run_bounded"]

T = TypeVar("T")
R = TypeVar("R")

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
        return await run_pool(items, worker, workers=1, queue_size=2)

    semaphore = _global_semaphore(limit)
    worker_count = min(limit, len(items))

    async def _com_slot(index: int, item: T) -> R:
        async with semaphore:
            marcador = _slots_seguros.set(_slots_seguros.get() | {limit})
            try:
                return await worker(index, item)
            finally:
                _slots_seguros.reset(marcador)

    return await run_pool(
        items,
        _com_slot,
        workers=worker_count,
        queue_size=worker_count * 2,
    )
