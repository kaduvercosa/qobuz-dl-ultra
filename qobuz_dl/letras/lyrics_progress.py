"""Progresso do comando `lyrics` por pasta: base do --resume e do --incremental.

Para cada arquivo processado guarda (assinatura, resultado). A assinatura é
mtime+tamanho DEPOIS de gravar a letra: se o arquivo mudar depois (ou for
trocado), ele volta a ser processado. Resultados ADIADO (o Qobuz recusou) e
FALHA valem nova tentativa mesmo já registrados.

Arquivos: <config>/lyrics_progress/<hash da pasta>.json (snapshot) +
<hash>.jsonl (diário append-only: um evento por arquivo, custo constante —
antes o JSON inteiro era reescrito a cada 50 arquivos/3 s, quadrático em
biblioteca grande). O snapshot só é reescrito na compactação (fim da
execução ou diário grande demais) e a leitura funde os dois tolerando a
última linha rasgada de uma queda. Progresso antigo (só o .json) continua
sendo lido. É só uma conveniência: se não puder ser lido ou gravado, o
`lyrics` funciona do mesmo jeito.
"""

import hashlib
import json
import logging
import os
import tempfile
import threading
from typing import Any, Optional

from qobuz_dl.auxiliares.progresso_jsonl import DiarioAppend, ler_eventos
from qobuz_dl.downloads.fileio import replace_atomic

logger = logging.getLogger(__name__)

PROGRESS_DIRNAME = "lyrics_progress"
RETRY_STATUSES = ("ADIADO", "FALHA")
# Mantidos por compatibilidade: cada registro é anexado ao diário na hora;
# a compactação acontece no fim ou quando o diário passa de
# max(_COMPACTAR_MINIMO, 2× arquivos conhecidos) linhas.
_SAVE_EVERY = 50
_SAVE_SECONDS = 3.0
_COMPACTAR_MINIMO = 512


def _signature(path: str) -> Optional[str]:
    """mtime+tamanho: muda quando o arquivo é regravado ou trocado."""
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return f"{stat.st_mtime_ns}:{stat.st_size}"


def _progress_path(config_dir: str, root: str) -> str:
    digest = hashlib.sha256(os.path.abspath(root).encode("utf-8")).hexdigest()[:16]
    return os.path.join(config_dir, PROGRESS_DIRNAME, digest + ".json")


def _atomic_write_json(path: str, payload: dict[str, Any]) -> None:
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".~tmp_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
        replace_atomic(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            # Limpeza best-effort: o arquivo pode já ter sumido.
            pass
        raise


class LyricsProgress:
    """Progresso de uma pasta (use ``LyricsProgress.open``)."""

    def __init__(self, path: str, root: str, data: dict[str, Any]) -> None:
        self.path = path
        self.log_path = path[: -len(".json")] + ".jsonl"
        self.root = os.path.abspath(root)
        files = data.get("files")
        self._files: dict[str, dict[str, str]] = (
            files if isinstance(files, dict) else {}
        )
        self._finished: bool = bool(data.get("finished", True))
        seq = data.get("seq")
        self._seq_snapshot: int = seq if isinstance(seq, int) else 0
        self._diario = DiarioAppend(self.log_path)
        self._conhecido = bool(data)
        # A execução anterior começou e não chegou ao fim (CTRL+C, queda, erro).
        self.interrupted: bool = bool(data) and not self._finished
        self.skipping: bool = False
        self._dirty = False
        self._since_save = 0
        self._lock = threading.Lock()
        self._io_lock = threading.Lock()

    @classmethod
    def open(cls, config_dir: str, root: str) -> "LyricsProgress":
        path = _progress_path(config_dir, root)
        data: dict[str, Any] = {}
        try:
            with open(path, encoding="utf-8") as handle:
                loaded = json.load(handle)
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, ValueError):
            logger.debug("Sem progresso anterior do lyrics em %s", path)
        progress = cls(path, root, data)
        progress._replay()
        return progress

    def _replay(self) -> None:
        """Aplica os eventos do diário posteriores ao snapshot."""
        eventos = ler_eventos(self.log_path)
        self._diario.linhas = len(eventos)
        maior_seq = self._seq_snapshot
        for evento in eventos:
            seq = evento.get("seq")
            if not isinstance(seq, int) or seq <= self._seq_snapshot:
                continue  # já aplicado no snapshot (compactação interrompida)
            maior_seq = max(maior_seq, seq)
            op = evento.get("op")
            if op == "record":
                chave = evento.get("key")
                if isinstance(chave, str):
                    self._files[chave] = {
                        "sig": str(evento.get("sig") or ""),
                        "status": str(evento.get("status") or ""),
                    }
                    self._finished = False
                    self._conhecido = True
            elif op == "finish":
                self._finished = True
                self._conhecido = True
        self._diario.seq = maior_seq
        self.interrupted = self._conhecido and not self._finished

    def _rel(self, path: str) -> str:
        return os.path.relpath(os.path.abspath(path), self.root)

    def enable_skip(self) -> None:
        """Passa a pular o que já foi feito (--resume / --incremental)."""
        self.skipping = True

    def pending_count(self) -> int:
        """Quantas faixas ficaram ADIADAS ou com FALHA na execução anterior."""
        return sum(
            1 for item in self._files.values() if item.get("status") in RETRY_STATUSES
        )

    def status_of(self, path: str) -> Optional[str]:
        item = self._files.get(self._rel(path))
        return item.get("status") if item else None

    def should_skip(self, path: str) -> bool:
        item = self._files.get(self._rel(path))
        if not item or item.get("status") in RETRY_STATUSES:
            return False
        signature = _signature(path)
        return signature is not None and signature == item.get("sig")

    def filter_pending(self, files: list[str]) -> tuple[list[str], int]:
        """(arquivos a processar, quantos foram pulados). Sem skip, devolve tudo."""
        if not self.skipping:
            return list(files), 0
        pending = [path for path in files if not self.should_skip(path)]
        return pending, len(files) - len(pending)

    def record(self, path: str, status: str) -> None:
        """Anota o resultado do arquivo (chame DEPOIS de gravar a letra)."""
        signature = _signature(path)
        if signature is None:
            return
        chave = self._rel(path)
        with self._lock:
            self._files[chave] = {"sig": signature, "status": status}
            self._finished = False
            self._conhecido = True
            self._dirty = True
            self._since_save += 1
            try:
                self._diario.anexar(
                    {"op": "record", "key": chave, "sig": signature, "status": status}
                )
            except OSError as exc:
                logger.debug("Não gravou o progresso do lyrics: %s", exc)
            compactar = self._diario.linhas > max(
                _COMPACTAR_MINIMO, 2 * len(self._files)
            )
        if compactar:
            self.save()

    def finish(self) -> None:
        """Marca a execução como concluída (não é mais 'interrompida')."""
        with self._lock:
            self._finished = True
            self._conhecido = True
            self._dirty = True
            try:
                self._diario.anexar({"op": "finish"})
            except OSError as exc:
                logger.debug("Não gravou o progresso do lyrics: %s", exc)
        with self._io_lock:
            self._compactar()

    def save(self) -> None:
        """Garante o diário em disco; compacta se ele cresceu demais."""
        with self._io_lock:
            with self._lock:
                compactar = self._dirty and self._diario.linhas > max(
                    _COMPACTAR_MINIMO, 2 * len(self._files)
                )
                if not compactar:
                    self._diario.fechar()
                    self._dirty = False
                    self._since_save = 0
                    return
            self._compactar()

    def _compactar(self) -> None:
        """Grava o snapshot canônico e esvazia o diário (nesta ordem).

        Quem chama segura ``_io_lock`` (compactações não se atropelam).
        """
        with self._lock:
            payload: dict[str, Any] = {
                "root": self.root,
                "finished": self._finished,
                "seq": self._diario.seq,
                "files": {k: dict(v) for k, v in self._files.items()},
            }
        try:
            _atomic_write_json(self.path, payload)
        except OSError as exc:
            logger.debug("Não gravou o progresso do lyrics: %s", exc)
            return  # diário intacto: nada se perde
        with self._lock:
            self._seq_snapshot = payload["seq"]
            self._dirty = False
            self._since_save = 0
            # Registro que chegou durante a gravação do snapshot tem seq
            # maior e continua só no diário: esvaziar apagaria esse evento.
            # A releitura pula seq já aplicado, então manter o diário é seguro.
            if self._diario.seq == payload["seq"]:
                self._diario.esvaziar()
            else:
                self._diario.linhas = self._diario.seq - payload["seq"]
