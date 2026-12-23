# ============================================================================
# fileio.py -- escrita atômica de arquivos, checksums e limpeza de temporários.
#
# POR QUE existe: hoje vários pontos do projeto gravam direto no nome final
# (cover.jpg, PDFs de booklet, Tracklist.txt, collection_index.jsonl...) ou
# usam um ".tmp" de nome fixo sem fsync (postprocess._atomic_write_json).
# Se o processo for morto (Ctrl+C forte, queda de energia, SIGKILL) no meio
# da escrita, sobra um arquivo PARCIAL com o nome final -- e, como o
# downloader pula tudo que "já existe" (os.path.isfile), o arquivo corrompido
# nunca mais é refeito.
#
# Regra deste módulo: o nome final só passa a existir quando o conteúdo está
# COMPLETO e já foi forçado ao disco (fsync). Tudo é feito com a stdlib.
#
# Funções que bloqueiam (I/O de disco) devem ser chamadas fora do event loop
# em código async:  `await asyncio.to_thread(atomic_write_json, path, data)`.
# ============================================================================
from __future__ import annotations

import contextlib
import fnmatch
import hashlib
import json
import logging
import os
import threading
import time
import uuid
from typing import Any, Iterator, Union

logger = logging.getLogger(__name__)

PathLike = Union[str, "os.PathLike[str]"]

# Sufixo do arquivo parcial de downloads que podem ser RETOMADOS (nome
# determinístico: "<destino>.part"). Escritas atômicas curtas usam nome único.
PART_SUFFIX = ".part"
_ATOMIC_TMP_SUFFIX = ".atomic.tmp"
DEFAULT_CHUNK_SIZE = 1024 * 1024  # 1 MiB

# Padrões de temporários que ESTE projeto cria (usados por cleanup_stale_parts).
STALE_PATTERNS = (
    "*.part",
    "*.atomic.tmp",
    "~tmp_*.tmp",
    "~tmp_*.tmp.mp4",
)

__all__ = [
    "PART_SUFFIX",
    "STALE_PATTERNS",
    "append_line",
    "atomic_write_bytes",
    "atomic_write_json",
    "atomic_write_text",
    "atomic_writer",
    "cleanup_stale_parts",
    "file_digest",
    "fsync_dir",
    "part_path",
    "remove_com_retry",
    "rename_com_retry",
    "replace_atomic",
    "safe_remove",
    "sha256_file",
    "verify_digest",
]


# ----------------------------------------------------------------------------
# Utilitários pequenos
# ----------------------------------------------------------------------------


def part_path(dest: PathLike) -> str:
    """Caminho do arquivo parcial retomável de ``dest`` ("<dest>.part")."""
    return os.fspath(dest) + PART_SUFFIX


def _erro_compartilhamento_windows(exc: OSError) -> bool:
    """WinError 5/32/33: outro processo/thread segura o arquivo agora."""
    return os.name == "nt" and getattr(exc, "winerror", None) in {5, 32, 33}


def safe_remove(path: PathLike) -> bool:
    """Remove ``path`` sem levantar erro. Devolve True se removeu algo.

    No Windows, leitor/antivírus pode segurar o arquivo por instantes
    (WinError 32); tenta de novo com espera curta antes de desistir.
    """
    for attempt in range(50):
        try:
            os.remove(path)
            return True
        except FileNotFoundError:
            return False
        except OSError as exc:
            if _erro_compartilhamento_windows(exc) and attempt < 49:
                time.sleep(min(0.01 * (attempt + 1), 0.1))
                continue
            logger.debug("Não foi possível remover %s: %s", path, exc)
            return False
    return False


def fsync_dir(directory: PathLike) -> None:
    """fsync best-effort do diretório, para o rename sobreviver a uma queda.

    Não faz nada no Windows (não é possível abrir diretórios com os.open).
    """
    if os.name == "nt":
        return
    try:
        fd = os.open(os.fspath(directory), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        # fsync não existe em todo armazenamento; só reforça a durabilidade.
        pass
    finally:
        os.close(fd)


def replace_atomic(
    src: PathLike, dest: PathLike, *, retries: int = 50, delay: float = 0.01
) -> None:
    """``os.replace`` com tentativas no Windows.

    No Windows o destino pode estar momentaneamente travado por leitor,
    antivírus ou indexador (WinError 5/32/33, nem sempre PermissionError).
    Escritores concorrentes do mesmo JSON precisam de janela maior que
    alguns milissegundos. Em POSIX o erro é propagado de imediato.
    """
    for attempt in range(retries):
        try:
            os.replace(src, dest)
            return
        except OSError as exc:
            if not _erro_compartilhamento_windows(exc) or attempt == retries - 1:
                raise
            time.sleep(min(delay * (attempt + 1), 0.1))


def rename_com_retry(src: PathLike, dest: PathLike) -> None:
    """``os.rename`` com a mesma tolerância a WinError 5/32/33."""
    for attempt in range(50):
        try:
            os.rename(src, dest)
            return
        except OSError as exc:
            if not _erro_compartilhamento_windows(exc) or attempt == 49:
                raise
            time.sleep(min(0.01 * (attempt + 1), 0.1))


def remove_com_retry(path: PathLike) -> None:
    """``os.remove`` propagando erro, com retry de compartilhamento."""
    for attempt in range(50):
        try:
            os.remove(path)
            return
        except OSError as exc:
            if not _erro_compartilhamento_windows(exc) or attempt == 49:
                raise
            time.sleep(min(0.01 * (attempt + 1), 0.1))


def _unique_tmp(directory: str) -> str:
    # Nome curto e sem relação com o destino: evita estourar o limite de 255
    # bytes do nome do arquivo e colisão entre processos/threads.
    return os.path.join(
        directory, f".{os.getpid()}-{uuid.uuid4().hex}{_ATOMIC_TMP_SUFFIX}"
    )


# ----------------------------------------------------------------------------
# Escrita atômica
# ----------------------------------------------------------------------------


@contextlib.contextmanager
def atomic_writer(
    dest: PathLike,
    mode: str = "wb",
    *,
    encoding: str = "utf-8",
    fsync: bool = True,
) -> Iterator[Any]:
    """Abre um arquivo temporário e só o promove a ``dest`` se tudo deu certo.

    Uso::

        with atomic_writer("pasta/cover.jpg") as fh:
            fh.write(dados)

    Se o bloco levantar qualquer exceção (inclusive KeyboardInterrupt), o
    temporário é apagado e ``dest`` fica exatamente como estava antes.
    ``mode`` aceita apenas "wb" (padrão) ou "w". No modo texto as quebras de
    linha são sempre "\\n" (sem conversão para CRLF no Windows).
    """
    if mode not in ("wb", "w"):
        raise ValueError(f"mode deve ser 'wb' ou 'w', recebido {mode!r}")

    dest = os.fspath(dest)
    directory = os.path.dirname(os.path.abspath(dest))
    os.makedirs(directory, exist_ok=True)
    tmp = _unique_tmp(directory)

    open_kwargs: dict[str, Any] = (
        {} if mode == "wb" else {"encoding": encoding, "newline": "\n"}
    )
    try:
        with open(tmp, "x" + mode[1:], **open_kwargs) as fh:
            yield fh
            fh.flush()
            if fsync:
                os.fsync(fh.fileno())
        replace_atomic(tmp, dest)
    except BaseException:
        safe_remove(tmp)
        raise
    if fsync:
        fsync_dir(directory)


def atomic_write_bytes(dest: PathLike, data: bytes, *, fsync: bool = True) -> None:
    """Grava ``data`` em ``dest`` de forma atômica."""
    with atomic_writer(dest, "wb", fsync=fsync) as fh:
        fh.write(data)


def atomic_write_text(
    dest: PathLike, text: str, *, encoding: str = "utf-8", fsync: bool = True
) -> None:
    """Grava ``text`` em ``dest`` de forma atômica (quebras de linha LF)."""
    with atomic_writer(dest, "w", encoding=encoding, fsync=fsync) as fh:
        fh.write(text)


def atomic_write_json(
    dest: PathLike,
    data: Any,
    *,
    indent: int | None = 2,
    ensure_ascii: bool = False,
    sort_keys: bool = False,
    default: Any = None,
    fsync: bool = True,
) -> None:
    """Serializa ``data`` e grava em ``dest`` de forma atômica.

    A serialização acontece ANTES de qualquer arquivo ser tocado: um objeto
    não serializável levanta TypeError sem deixar rastro em disco.
    """
    text = json.dumps(
        data,
        ensure_ascii=ensure_ascii,
        indent=indent,
        sort_keys=sort_keys,
        default=default,
    )
    atomic_write_text(dest, text + "\n", fsync=fsync)


_TRAVAS_APPEND: dict[str, threading.Lock] = {}
_TRAVA_REGISTRO = threading.Lock()


def _trava_append(path: str) -> threading.Lock:
    chave = os.path.normcase(os.path.abspath(path))
    with _TRAVA_REGISTRO:
        return _TRAVAS_APPEND.setdefault(chave, threading.Lock())


def append_line(
    path: PathLike, line: str, *, encoding: str = "utf-8", fsync: bool = False
) -> None:
    """Acrescenta UMA linha a ``path`` com um único ``write`` em O_APPEND.

    Pensado para arquivos .jsonl: como a linha inteira vai numa só chamada de
    sistema, duas instâncias gravando ao mesmo tempo não misturam o conteúdo
    no meio de uma linha. A quebra de linha final é adicionada aqui. Se o
    arquivo termina sem quebra (linha rasgada por uma queda no meio do
    append anterior), uma quebra isola o fragmento ANTES, sob a mesma
    trava: sem isso o registro novo grudava no fragmento e o leitor
    descartava os dois juntos.
    """
    path = os.fspath(path)
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    data = (line.rstrip("\r\n") + "\n").encode(encoding)
    # O_APPEND no Windows não é atômico entre threads: duas escritas podem
    # buscar o mesmo fim de arquivo e uma sobrescrever a outra (linhas
    # perdidas). A trava por caminho serializa as threads deste processo;
    # entre processos o O_APPEND continua sendo a melhor garantia.
    with _trava_append(path):
        _append_line_sem_trava(path, data, fsync=fsync)


def _append_line_sem_trava(path: str, data: bytes, *, fsync: bool) -> None:
    fd = -1
    flags = os.O_RDWR | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0)
    for attempt in range(50):
        try:
            fd = os.open(path, flags, 0o666)
            break
        except OSError as exc:
            if not _erro_compartilhamento_windows(exc) or attempt == 49:
                raise
            time.sleep(min(0.01 * (attempt + 1), 0.1))
    try:
        # Cauda rasgada: isola o fragmento no mesmo write da linha nova.
        tamanho = os.lseek(fd, 0, os.SEEK_END)
        if tamanho > 0:
            os.lseek(fd, tamanho - 1, os.SEEK_SET)
            if os.read(fd, 1) != b"\n":
                data = b"\n" + data
        view = memoryview(data)
        while view:
            try:
                written = os.write(fd, view)
            except OSError as exc:
                if not _erro_compartilhamento_windows(exc):
                    raise
                time.sleep(0.01)
                continue
            view = view[written:]
        if fsync:
            os.fsync(fd)
    finally:
        os.close(fd)


# ----------------------------------------------------------------------------
# Checksums
# ----------------------------------------------------------------------------


def file_digest(
    path: PathLike,
    algorithm: str = "sha256",
    *,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> str:
    """Hex digest do arquivo, lido em blocos (memória constante)."""
    h = hashlib.new(algorithm)
    buf = bytearray(chunk_size)
    view = memoryview(buf)
    with open(path, "rb") as fh:
        while True:
            n = fh.readinto(buf)
            if not n:
                break
            h.update(view[:n])
    return h.hexdigest()


def sha256_file(path: PathLike, *, chunk_size: int = DEFAULT_CHUNK_SIZE) -> str:
    """Atalho para ``file_digest(path, "sha256")``."""
    return file_digest(path, "sha256", chunk_size=chunk_size)


def verify_digest(path: PathLike, expected: str, algorithm: str = "sha256") -> bool:
    """True se o digest atual do arquivo bate com ``expected``.

    Arquivo ausente ou ilegível conta como "não bate" (False).
    """
    if not expected:
        return False
    try:
        return file_digest(path, algorithm) == expected.strip().lower()
    except OSError:
        return False


# ----------------------------------------------------------------------------
# Limpeza de temporários órfãos
# ----------------------------------------------------------------------------


def cleanup_stale_parts(
    root: PathLike,
    *,
    max_age_seconds: float = 24 * 3600,
    patterns: tuple[str, ...] = STALE_PATTERNS,
    recursive: bool = True,
    dry_run: bool = True,
) -> list[str]:
    """Encontra (e opcionalmente apaga) temporários abandonados sob ``root``.

    Só considera nomes que batem com ``patterns`` e que NÃO foram modificados
    nas últimas ``max_age_seconds`` (assim um download em andamento, nesta ou
    em outra instância, nunca é apagado). Links simbólicos são ignorados.

    ``dry_run=True`` (padrão) apenas lista; passe ``dry_run=False`` para
    apagar. Devolve os caminhos removidos (ou que seriam removidos).
    """
    inicio = time.time()
    cutoff = inicio - max_age_seconds
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(os.fspath(root)):
        if not recursive:
            dirnames[:] = []
        for name in filenames:
            if not any(fnmatch.fnmatchcase(name, pat) for pat in patterns):
                continue
            full = os.path.join(dirpath, name)
            try:
                # Idade zero = sem filtro de idade para o que já existia
                # ao começar (no Windows o mtime de um arquivo
                # recém-criado pode ficar um tique -- ~16 ms -- à
                # frente do relógio, daí a tolerância). Mas temporário
                # criado/modificado DEPOIS do início da varredura é
                # download em andamento: nunca apagar, senão o parcial
                # some antes da finalização (Linux/macOS apagam nome
                # de arquivo aberto).
                mtime = os.stat(full).st_mtime
                if os.path.islink(full) or (
                    mtime > cutoff if max_age_seconds > 0 else mtime > inicio + 0.05
                ):
                    continue
            except OSError:
                # O arquivo sumiu durante a varredura.
                continue
            if dry_run or safe_remove(full):
                found.append(full)
    return found
