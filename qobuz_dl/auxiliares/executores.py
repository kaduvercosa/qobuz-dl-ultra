"""Threads avulsas sem herdar o contexto de quem chama.

No Python free-threaded (3.15t), uma thread nova herda o
``contextvars`` de quem a criou. Sem isolamento, orçamento HTTP,
settings da operação e índice da faixa vazariam para threads de
fundo (sonda de update, vigia, prazo de nome, servidor de login),
que devem começar do zero — igual ao comportamento com GIL.

Quem quer propagar contexto de propósito usa ``asyncio.to_thread``
ou ``rodar``/``ui.run_in_executor``, que copiam o contexto
explicitamente. Este módulo só usa a biblioteca padrão e é leve:
pode ser importado pela fila do Atalho sem custo.
"""

from __future__ import annotations

import contextvars
import threading
from collections.abc import Callable, Mapping
from functools import partial
from typing import Any


def isolada(
    funcao: Callable[..., Any], /, *args: Any, **kwargs: Any
) -> Callable[[], Any]:
    """``funcao(*args, **kwargs)`` pronta p/ rodar num contexto vazio."""
    chamada = partial(funcao, *args, **kwargs)
    return partial(contextvars.Context().run, chamada)


def thread_isolada(
    target: Callable[..., Any],
    args: tuple = (),
    kwargs: Mapping[str, Any] | None = None,
    *,
    name: str | None = None,
    daemon: bool | None = None,
) -> threading.Thread:
    """Thread nova que NÃO herda o ``contextvars`` de quem cria."""
    return threading.Thread(
        target=isolada(target, *args, **dict(kwargs or {})),
        name=name,
        daemon=daemon,
    )


def iniciar_isolada(
    target: Callable[..., Any],
    args: tuple = (),
    kwargs: Mapping[str, Any] | None = None,
    *,
    name: str | None = None,
    daemon: bool | None = None,
) -> threading.Thread:
    """Cria e já inicia a thread isolada; devolve a thread."""
    fio = thread_isolada(target, args, kwargs, name=name, daemon=daemon)
    fio.start()
    return fio


# Um prompt por vez no terminal: a trava mora na thread que lê, então
# cancelar quem espera (Ctrl+C/timeout) não libera um segundo prompt
# por cima do primeiro -- a leitura cancelada continua dona do stdin
# até responder/EOF, e o próximo prompt espera a vez sem imprimir.
_TRAVA_PROMPT = threading.Lock()


def _ler_prompt(prompt: str) -> str:
    with _TRAVA_PROMPT:
        return input(prompt)


async def perguntar_async(prompt: str = "") -> str:
    """``input(prompt)`` fora do laço de eventos, sem mudar o prompt.

    ``input()`` síncrono dentro de ``async def`` congela o laço
    inteiro (linha viva, rede e outras faixas param enquanto o
    usuário pensa). Aqui a leitura roda em thread do executor
    padrão -- não nos pools de download, p/ não ocupar vaga de
    escrita/pós -- serializada por ``_TRAVA_PROMPT``. Prompt, EOF
    (``EOFError``) e Ctrl+C na leitura propagam como no ``input()``
    direto; cancelar a espera levanta ``CancelledError`` em quem
    espera, sem matar a thread de leitura (igual ao ``to_thread``).
    """
    import asyncio

    return await asyncio.to_thread(_ler_prompt, prompt)
