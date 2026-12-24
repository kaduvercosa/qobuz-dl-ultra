"""Pools dedicados de threads para trabalho bloqueante e demorado.

O tamanho é definido pela primeira chamada: ``max_workers`` com piso pelo
pós-processamento (até 4 faixas pedindo tags/verificação ao mesmo tempo) e
pela CPU, teto de 8 threads — com o padrão ``max_workers=3`` o pool de 3
threads era a fila real do pós. O pool não
é substituído durante a execução: trocar o executor enquanto existem tarefas
em andamento permitiria que o pool antigo e o novo trabalhassem juntos e
ultrapassassem o limite configurado.

Uso::

    await loop.run_in_executor(heavy_executor(settings.max_workers), func, *args)

Não usar para ``shutil.rmtree``: em alguns ambientes iOS/a-Shell isso bloqueia
(veja ``tests/regression/test_sem_bloqueio_pesado_no_loop.py``).
"""

from __future__ import annotations

import os
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any

from qobuz_dl.auxiliares.executores import isolada

_lock = threading.Lock()


class _PoolIsolado(ThreadPoolExecutor):
    """Pool cujas threads não herdam nem guardam contexto entre tarefas.

    No free-threaded (3.15t), a thread do pool nasceria com o
    ``contextvars`` de quem criou o pool e o manteria entre tarefas:
    orçamento HTTP/settings de uma faixa vazariam p/ outra. Cada
    ``submit`` roda num contexto vazio; quem quer propagar copia o
    contexto explicitamente (``rodar``/``ui.run_in_executor``), e esse
    ``contexto.run`` continua valendo dentro do contexto vazio.
    """

    def submit(self, fn: Any, /, *args: Any, **kwargs: Any) -> Future[Any]:
        return super().submit(isolada(fn, *args, **kwargs))


_heavy: _PoolIsolado | None = None
_heavy_workers: int | None = None
_lyrics: _PoolIsolado | None = None
_lyrics_workers: int | None = None

# Os provedores de letra limitam requisições (429): mais de 3 buscas ao mesmo
# tempo só aumentam as recusas, sem baixar o tempo total.
MAX_LYRICS_WORKERS = 3


def _default_workers() -> int:
    """Limite conservador quando o chamador ainda não tem configuração."""
    return max(1, min(16, (os.cpu_count() or 2) * 2))


# Piso/teto do pool pesado: o pós admite até 4 faixas (MAX_POST_WORKERS) e
# cada uma pede tags+verificação; abaixo de 4 a fila do executor vira o
# gargalo. Acima de 8, threads disputam CPU/disco no a-Shell sem ganho.
MIN_HEAVY_WORKERS = 4
MAX_HEAVY_WORKERS = 8


def heavy_workers_para(max_workers: int, cpu_count: int | None = None) -> int:
    """Tamanho do pool pesado para um ``max_workers`` configurado."""
    pedido = max(1, int(max_workers))
    pela_cpu = min(
        MAX_HEAVY_WORKERS,
        max(MIN_HEAVY_WORKERS, (cpu_count or os.cpu_count() or 2) + 2),
    )
    return max(pedido, pela_cpu)


def heavy_executor(max_workers: int | None = None) -> _PoolIsolado:
    """Devolve o pool global sem criar pools concorrentes de tamanhos distintos.

    ``max_workers`` deve ser o valor de ``settings.max_workers``. Como as
    configurações são carregadas antes do trabalho, a primeira chamada fixa o
    tamanho durante a vida do processo. Chamadas posteriores devolvem o mesmo
    pool, mesmo que algum chamador passe um valor diferente; não se troca um
    pool ativo por outro, pois isso permitiria concorrência agregada acima do
    limite.
    """
    global _heavy, _heavy_workers
    requested = (
        heavy_workers_para(max_workers)
        if max_workers is not None
        else _default_workers()
    )
    if _heavy is None:
        with _lock:
            if _heavy is None:
                _heavy = _PoolIsolado(
                    max_workers=requested,
                    thread_name_prefix="qobuz-heavy",
                )
                _heavy_workers = requested
    return _heavy


def heavy_executor_workers() -> int | None:
    """Retorna o tamanho efetivo do pool (principalmente útil para testes)."""
    return _heavy_workers


def lyrics_executor(max_workers: int | None = None) -> _PoolIsolado:
    """Pool próprio (e pequeno) para buscar/gravar letras.

    Letras são trabalho de REDE com esperas (cooldown de 429, timeouts). Se
    dividissem o pool de ``heavy_executor`` com tags e verificação de
    integridade, algumas faixas lentas de letra ocupariam todas as threads e as
    demais faixas ficariam sem vaga para gravar tags. Aqui o teto é
    ``min(max_workers, MAX_LYRICS_WORKERS)``, fixado pela primeira chamada.
    """
    global _lyrics, _lyrics_workers
    requested = (
        max(1, int(max_workers)) if max_workers is not None else _default_workers()
    )
    workers = min(requested, MAX_LYRICS_WORKERS)
    if _lyrics is None:
        with _lock:
            if _lyrics is None:
                _lyrics = _PoolIsolado(
                    max_workers=workers,
                    thread_name_prefix="qobuz-lyrics",
                )
                _lyrics_workers = workers
    return _lyrics


def lyrics_executor_workers() -> int | None:
    """Retorna o tamanho efetivo do pool de letras (principalmente para testes)."""
    return _lyrics_workers


# ---------------------------------------------------------------------------
# Pools dedicados por classe de trabalho (paridade com o tidal-dl-ultra).
#
# Antes, tudo que não era tags/verificação (``heavy``) nem letras caía no
# executor PADRÃO do event loop (``asyncio.to_thread`` / ``run_in_executor
# (None, ...)``): escrita do download, decrypt de segmento, scan de pasta,
# probe e SQLite disputavam as mesmas threads, e um scan grande podia deixar
# a escrita da rede esperando atrás de leitura de tags — no a-Shell, com
# poucas threads úteis, isso vira soluço no download. Agora cada classe tem
# teto próprio:
#
# * ``escrita``: gravar bytes do download (fluxo único e partes) — nunca
#   espera atrás de tags/scan;
# * ``pos``: o pool pesado de sempre (tags, verificação, decrypt, SQLite do
#   pós) — ``heavy_executor`` é o mesmo pool, nome histórico;
# * ``scan``: leitura de biblioteca/duplicatas/retroativos e sondagem de
#   arquivos existentes.
#
# Tetos pequenos de propósito (a-Shell): escrita 8, scan 4, pós 4–8, letras 3.
# Os pools são preguiçosos e compartilhados pelo processo inteiro.
MAX_ESCRITA_WORKERS = 8
MAX_SCAN_WORKERS = 4

_escrita: _PoolIsolado | None = None
_scan: _PoolIsolado | None = None


def escrita_executor() -> _PoolIsolado:
    """Pool de escrita do download (bytes da rede -> disco)."""
    global _escrita
    if _escrita is None:
        with _lock:
            if _escrita is None:
                _escrita = _PoolIsolado(
                    max_workers=MAX_ESCRITA_WORKERS,
                    thread_name_prefix="qobuz-escrita",
                )
    return _escrita


def scan_executor() -> _PoolIsolado:
    """Pool de leitura/varredura (tags de arquivos existentes, índice)."""
    global _scan
    if _scan is None:
        with _lock:
            if _scan is None:
                _scan = _PoolIsolado(
                    max_workers=MAX_SCAN_WORKERS,
                    thread_name_prefix="qobuz-scan",
                )
    return _scan


def executor_dedicado(nome: str, max_workers: int | None = None) -> _PoolIsolado:
    """Pool dedicado ``nome``: ``escrita``, ``pos``, ``scan`` ou ``letras``."""
    if nome == "escrita":
        return escrita_executor()
    if nome == "scan":
        return scan_executor()
    if nome == "pos":
        return heavy_executor(max_workers)
    if nome == "letras":
        return lyrics_executor(max_workers)
    raise ValueError(
        f"executor desconhecido: {nome!r} (vale escrita, pos, scan ou letras)"
    )


def tetos_executores() -> dict[str, int]:
    """Tetos de threads por pool (documentação/testes)."""
    return {
        "escrita": MAX_ESCRITA_WORKERS,
        "pos": MAX_HEAVY_WORKERS,
        "scan": MAX_SCAN_WORKERS,
        "letras": MAX_LYRICS_WORKERS,
    }


async def rodar(
    nome: str, funcao: Any, /, *args: Any, max_workers: int | None = None, **kwargs: Any
) -> Any:
    """``funcao(*args, **kwargs)`` no pool dedicado, com o contexto atual.

    Preserva o ``contextvars`` de quem chama, como o ``asyncio.to_thread``
    fazia (vista da árvore, settings da operação). Cancelar quem espera não
    mata a thread (igual ao ``to_thread``): o trabalho já entregue ao pool
    termina; quem chama trata o estado.
    """
    import asyncio
    import contextvars
    from functools import partial

    contexto = contextvars.copy_context()
    chamada = partial(contexto.run, partial(funcao, *args, **kwargs))
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(executor_dedicado(nome, max_workers), chamada)
