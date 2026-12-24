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
