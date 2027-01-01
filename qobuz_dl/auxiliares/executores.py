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
import os
import sys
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


def _eh_ios() -> bool:
    """iOS/a-Shell pelo critério leve (igual `_partida.eh_ios`).

    ``sys.platform`` é ``ios`` nos builds novos, mas no a-Shell também
    aparece ``darwin`` com o ``HOME`` dentro do container do app.
    """
    plataforma = str(sys.platform)
    if plataforma == "ios":
        return True
    if plataforma != "darwin":
        return False
    lar = os.path.expanduser("~").replace("\\", "/")
    return "/Containers/Data/Application/" in lar


def _ler_prompt(prompt: str) -> str:
    with _TRAVA_PROMPT:
        return input(prompt)


async def perguntar_async(prompt: str = "") -> str:
    """``input(prompt)`` fora do laço de eventos, sem mudar o prompt.

    ``input()`` síncrono dentro de ``async def`` congela o laço
    inteiro (linha viva, rede e outras faixas param enquanto o
    usuário pensa). Aqui a leitura roda em thread daemon dedicada
    -- não no executor padrão (o ``asyncio.run`` espera o executor
    terminar na saída: Ctrl+C no prompt prenderia o terminal até
    Enter/EOF) nem nos pools de download -- serializada por
    ``_TRAVA_PROMPT``. Prompt e EOF (``EOFError``) propagam como no
    ``input()`` direto; cancelar a espera (Ctrl+C) levanta
    ``CancelledError`` em quem espera e o processo sai sem esperar
    a leitura, que continua dona do stdin até responder.

    No iOS/a-Shell a leitura é na thread principal: o ios_system só
    registra a primeira thread do processo, então o prompt numa
    thread nova não aparecia e o stdin dela voltava EOF na hora --
    a pergunta do `tags` sumia e o programa seguia sozinho pelo
    padrão. O laço espera a resposta (é o usuário digitando; quem
    pergunta pausa o vigia de demora antes).
    """
    import asyncio

    # Opções já impressas precisam estar na tela antes do prompt,
    # mesmo com stdout em buffer (a-Shell).
    try:
        sys.stdout.flush()
    except (AttributeError, OSError, ValueError):
        pass
    if _eh_ios():
        # async-audit: accept[async-bloqueio] — ios_system só registra a thread principal; prompt em thread some/EOF no a-Shell.
        # SIGINT temporário: com o handler do asyncio.run (3.11+) o
        # primeiro Ctrl+C só pediria cancelamento da tarefa, mas a
        # leitura bloqueante não devolve o laço -- a pergunta ficava
        # aberta. default_int_handler levanta KeyboardInterrupt na
        # leitura; o handler original volta no finally.
        import signal

        anterior = signal.signal(signal.SIGINT, signal.default_int_handler)
        try:
            return _ler_prompt(prompt)
        finally:
            signal.signal(signal.SIGINT, anterior)

    laco = asyncio.get_running_loop()
    futuro: asyncio.Future = laco.create_future()

    def _entregar(valor: Any = None, erro: BaseException | None = None) -> None:
        if futuro.done():
            return
        if erro is not None:
            futuro.set_exception(erro)
        else:
            futuro.set_result(valor)

    def _ler_e_entregar() -> None:
        try:
            valor = _ler_prompt(prompt)
        except BaseException as erro:  # EOF/Ctrl+C na leitura propagam
            laco.call_soon_threadsafe(_entregar, None, erro)
        else:
            laco.call_soon_threadsafe(_entregar, valor)

    iniciar_isolada(_ler_e_entregar, name="prompt", daemon=True)
    return await futuro
