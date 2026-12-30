"""
Monitora uma pasta e roda o retro-tagging (retro_tagger.py) automaticamente
quando arquivos de áudio novos aparecem -- por exemplo, baixados por outra
ferramenta, sincronizados de outro dispositivo, copiados manualmente, etc.
Transforma o retro-tagging de "rodar na mão sempre que lembrar" pra "roda
sozinho".

Usa a lib watchdog (observer nativo do SO -- inotify no Linux, FSEvents no
macOS, ReadDirectoryChangesW no Windows; cai pra polling em sistemas sem
suporte nativo, o que cobre o caso do iSH/a-Shell no iOS).
"""

import asyncio
import logging
import os
from typing import Any

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from qobuz_dl import ui
from qobuz_dl.auxiliares.demora import vigiar_async
from qobuz_dl.retro_tagger import inject_lyrics_retroactively

logger = logging.getLogger(__name__)

AUDIO_EXTENSIONS = (".flac", ".mp3")
MAX_EVENT_QUEUE = 32
MAX_PENDING_DIRS = 32


class _NewAudioFileHandler(FileSystemEventHandler):
    """
    Roda na thread interna do watchdog -- NAO na thread do event loop
    asyncio. Por isso essa classe so' enfileira o caminho da pasta afetada;
    todo o trabalho de verdade (retro-tagging, chamadas de rede) acontece
    do lado async, em watch_directory() abaixo.
    """

    def __init__(self, loop: Any, queue: asyncio.Queue[str], overflow_root: str = ""):
        """Initialize file watcher with asyncio loop and queue for new audio files."""
        super().__init__()
        self._loop = loop
        self._queue = queue
        self._overflow_root = overflow_root

    def _enqueue_on_loop(self, directory: str) -> None:
        """Bound event backlog; overflow schedules one safe root rescan."""
        if self._queue.full():
            while not self._queue.empty():
                self._queue.get_nowait()
            self._queue.put_nowait(self._overflow_root or directory)
            logger.warning(
                "Watcher event backlog reached its limit; scheduling a root rescan."
            )
            return
        self._queue.put_nowait(directory)

    def _enqueue(self, path: str) -> None:
        """Add file to processing queue."""
        if not path.lower().endswith(AUDIO_EXTENSIONS):
            return
        # call_soon_threadsafe e' obrigatorio aqui: a callback do watchdog
        # roda numa thread separada da do asyncio, entao um
        # queue.put_nowait() direto NAO seria thread-safe.
        self._loop.call_soon_threadsafe(self._enqueue_on_loop, os.path.dirname(path))

    def on_created(self, event: Any) -> None:
        """Handle file creation event."""
        if not event.is_directory:
            self._enqueue(event.src_path)

    def on_moved(self, event: Any) -> None:
        # Cobre o padrao comum de download: arquivo criado com nome
        # temporario/parcial (on_created dispara, mas normalmente nao bate
        # AUDIO_EXTENSIONS) e depois renomeado pro nome final -- e' esse
        # evento de rename que importa de verdade.
        """Handle file move event."""
        if not event.is_directory:
            self._enqueue(event.dest_path)


async def watch_directory(
    directory: str,
    client: Any = None,
    genius_token: str | None = None,
    settings: Any = None,
    debounce_seconds: int = 15,
) -> None:
    """
    Fica rodando indefinidamente (Ctrl+C pra sair) observando 'directory'
    recursivamente. Quando arquivos de audio novos aparecem, espera
    'debounce_seconds' sem NENHUM evento novo antes de disparar o
    retro-tagging -- isso agrupa um album inteiro chegando (que cria varios
    arquivos em sequencia rapida) numa unica passada, em vez de disparar
    uma vez por arquivo.

    O retro-tagging roda so' na(s) subpasta(s) especifica(s) onde os
    arquivos novos apareceram (nao relanca um scan da biblioteca inteira a
    cada evento), pra ficar leve mesmo em bibliotecas grandes.

    Args:
        directory (str): Pasta raiz a observar recursivamente.
        client: Cliente Qobuz autenticado (opcional -- sem ele, so o
            fallback Genius/letras ja embutidas funciona).
        genius_token (str, optional): Token do Genius pra fallback.
        settings (QobuzDLSettings, optional): Config atual.
        debounce_seconds (int): Janela de silencio antes de processar.
    """
    if not os.path.isdir(directory):
        raise NotADirectoryError(f"Pasta não encontrada: {directory}")

    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[str] = asyncio.Queue(maxsize=MAX_EVENT_QUEUE)

    handler = _NewAudioFileHandler(loop, queue, overflow_root=directory)
    observer = Observer()
    observer.schedule(handler, directory, recursive=True)
    observer.start()

    ap = ui.apresentacao()
    ap.emitir(
        ap.painel(
            "OBSERVANDO PASTA",
            pares=[
                ui.Par("Pasta", directory),
                ui.Par("Modo", "retro-tagging automático ao chegar áudio novo"),
                ui.Par("Para parar", "Ctrl+C"),
            ],
        )
    )

    pending_dirs: set[str] = set()
    root_key = os.path.normcase(os.path.abspath(directory))

    def _registrar_pasta(alvo: str) -> None:
        """Bound the debounce set too; overflow collapses to one root scan."""
        alvo_key = os.path.normcase(os.path.abspath(alvo))
        pendentes_keys = {
            os.path.normcase(os.path.abspath(pendente)) for pendente in pending_dirs
        }
        if root_key in pendentes_keys or alvo_key in pendentes_keys:
            return
        if alvo_key == root_key or len(pending_dirs) >= MAX_PENDING_DIRS:
            pending_dirs.clear()
            pending_dirs.add(directory)
            return
        pending_dirs.add(alvo)

    try:
        while True:
            # Espera o primeiro evento -- bloqueia indefinidamente sem
            # consumir CPU à toa enquanto nada está acontecendo.
            first_dir = await queue.get()
            _registrar_pasta(first_dir)

            # Debounce: continua acumulando pastas afetadas enquanto
            # eventos novos chegarem dentro da janela; só processa quando
            # a fila ficar quieta por 'debounce_seconds'.
            while True:
                try:
                    async with vigiar_async(
                        "aguardando a pasta aquietar",
                        motivo="pausa",
                        espera_conhecida=float(debounce_seconds),
                        aguardando_usuario=True,
                    ):
                        next_dir = await asyncio.wait_for(
                            queue.get(), timeout=debounce_seconds
                        )
                    _registrar_pasta(next_dir)
                except asyncio.TimeoutError:
                    break

            ui.step(
                f"Atividade detectada em {len(pending_dirs)} "
                "pasta(s): rodando retro-tagging..."
            )
            for target_dir in sorted(pending_dirs):
                try:
                    await inject_lyrics_retroactively(
                        directory_path=target_dir,
                        client=client,
                        genius_token=genius_token,
                        settings=settings,
                    )
                except Exception as e:
                    ui.error(
                        f"Falha no retro-tagging automático de '{target_dir}': {e}"
                    )
            pending_dirs.clear()
    finally:
        observer.stop()
        observer.join()
