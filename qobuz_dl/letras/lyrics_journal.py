"""Registro para DESFAZER o comando `lyrics` (letra embutida e sidecars .lrc/.ttml).

Reaproveita o `tags_journal` para o BLOCO DE METADADOS do áudio (onde fica a letra
embutida) e acrescenta, na mesma pasta da execução, o `lrc.jsonl`: para cada
sidecar de letra (.lrc/.ttml) criado ou alterado, guarda o conteúdo
anterior (ou "não existia"). O nome do arquivo e os contadores
`lrc_*` ficam por compatibilidade com execuções antigas.

Layout em <config>/lyrics/tags_undo/<AAAAMMDD_HHMMSS>/:
  meta.json, journal.jsonl, blobs/  -- do tags_journal (metadados do áudio)
  lrc.jsonl                         -- um registro por sidecar alterado

Seguro em paralelo: ``snapshot`` e ``record`` não guardam estado entre as chamadas.
"""

import base64
import hashlib
import json
import logging
import os
import shutil
import tempfile
import threading
import uuid
import zlib
from dataclasses import dataclass
from typing import Any, Callable, Optional

from qobuz_dl.auxiliares.progresso_jsonl import ler_eventos
from qobuz_dl.downloads.fileio import append_line, replace_atomic
from qobuz_dl.tags import tags_journal

logger = logging.getLogger(__name__)

LYRICS_SUBDIR = "lyrics"
LRC_LOG = "lrc.jsonl"

_Lrc = tuple[bool, Optional[bytes]]  # (existe, conteúdo)


def _base(config_dir: str) -> str:
    return os.path.join(config_dir, LYRICS_SUBDIR)


def _lrc_path(audio_path: str) -> str:
    return os.path.splitext(audio_path)[0] + ".lrc"


def _ttml_path(audio_path: str) -> str:
    return os.path.splitext(audio_path)[0] + ".ttml"


def _sidecar_paths(audio_path: str) -> tuple[str, str]:
    return _lrc_path(audio_path), _ttml_path(audio_path)


def _read_lrc(lrc_path: str) -> Optional[_Lrc]:
    """(existe, conteúdo); None quando não deu para ler (não registrar às cegas)."""
    try:
        with open(lrc_path, "rb") as handle:
            return True, handle.read()
    except FileNotFoundError:
        return False, None
    except OSError as exc:
        logger.debug("Não foi possível ler %s: %s", lrc_path, exc)
        return None


def _pack(data: bytes) -> str:
    return base64.b64encode(zlib.compress(data)).decode("ascii")


def _unpack(text: str) -> bytes:
    return zlib.decompress(base64.b64decode(text))


def _sha(data: Optional[bytes]) -> str:
    return hashlib.sha256(data).hexdigest() if data is not None else ""


def _write_bytes_atomic(path: str, data: bytes) -> None:
    folder = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".~undo_")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        try:
            shutil.copymode(path, tmp)
        except OSError:
            # O arquivo atual pode ter sumido: fica com a permissão padrão.
            pass
        replace_atomic(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            # Limpeza best-effort: o arquivo pode já ter sumido.
            pass
        raise


@dataclass
class Snapshot:
    """Estado do áudio e dos sidecars (.lrc/.ttml) ANTES de gravar."""

    head: Optional[tags_journal.Head]
    lrc: Optional[_Lrc]
    ttml: Optional[_Lrc] = None


class LyricsJournal:
    """Registro de uma execução do `lyrics` (use ``LyricsJournal.create``)."""

    def __init__(self, journal: tags_journal.Journal) -> None:
        self.journal = journal
        self.lrc_recorded = 0
        self._lock = threading.Lock()

    @classmethod
    def create(
        cls, config_dir: str, root: str, keep: int = tags_journal.KEEP_RUNS
    ) -> "LyricsJournal":
        base = _base(config_dir)
        os.makedirs(base, exist_ok=True)
        return cls(tags_journal.Journal.create(base, "lyrics", root, keep=keep))

    @property
    def run_id(self) -> str:
        return self.journal.run_id

    @property
    def recorded(self) -> int:
        """Arquivos de áudio + sidecars que a execução alterou."""
        return self.journal.recorded + self.lrc_recorded

    def snapshot(self, audio_path: str) -> Snapshot:
        """Guarda o estado de ``audio_path`` e dos sidecars dele."""
        return Snapshot(
            self.journal.snapshot(audio_path),
            _read_lrc(_lrc_path(audio_path)),
            _read_lrc(_ttml_path(audio_path)),
        )

    def record(self, audio_path: str, snap: Snapshot) -> bool:
        """Depois de gravar: registra o que mudou. True se algo foi alterado."""
        changed, _ = self.record_with_receipt(audio_path, snap)
        return changed

    def record_with_receipt(
        self, audio_path: str, snap: Snapshot
    ) -> tuple[bool, dict[str, Any]]:
        """Registra mudanças e devolve IDs exatos dos eventos criados."""
        changed = False
        receipt: dict[str, Any] = {"audio": None, "sidecars": {}}
        if snap.head is not None:
            receipt["audio"] = self.journal.record_change_with_receipt(
                audio_path, snap.head
            )
            changed = receipt["audio"] is not None
        for caminho, antes in (
            (_lrc_path(audio_path), snap.lrc),
            (_ttml_path(audio_path), snap.ttml),
        ):
            if antes is None:
                continue
            after = _read_lrc(caminho)
            if after is not None and after != antes:
                receipt["sidecars"][os.path.abspath(caminho)] = self._commit_lrc(
                    caminho, antes, after
                )
                changed = True
        return changed, receipt

    def refresh_after(
        self,
        audio_path: str,
        receipt: dict[str, Any],
        reverted_fields: set[str],
    ) -> bool:
        """Atualiza só eventos/destinos efetivamente revertidos e ainda esperados."""
        changed = False
        sidecars_changed = False
        if "head" in reverted_fields and receipt.get("audio"):
            audio = receipt["audio"]
            changed = self.journal.refresh_after(
                audio_path, audio["event_id"], audio["after_hash"]
            )
        alvos = [
            os.path.abspath(path)
            for field, path in zip(("lrc", "ttml"), _sidecar_paths(audio_path))
            if field in reverted_fields
        ]
        with self._lock:
            entries = _read_entries(self.journal.run_dir)
            for caminho in alvos:
                event = receipt.get("sidecars", {}).get(caminho)
                if not event:
                    continue
                atual = _read_lrc(caminho)
                if atual is None:
                    continue
                for entry in reversed(entries):
                    if (
                        entry.get("event_id") != event["event_id"]
                        or os.path.abspath(str(entry.get("path") or "")) != caminho
                        or entry.get("after_hash") != event["after_hash"]
                    ):
                        continue
                    entry["after_hash"] = _sha(atual[1] if atual[0] else None)
                    sidecars_changed = True
                    break
            if sidecars_changed:
                texto = "".join(
                    json.dumps(evento, ensure_ascii=False) + "\n" for evento in entries
                )
                _gravar_jsonl_atomico(
                    os.path.join(self.journal.run_dir, LRC_LOG), texto
                )
        changed = changed or sidecars_changed
        return changed

    def _commit_lrc(self, lrc_path: str, before: _Lrc, after: _Lrc) -> dict[str, str]:
        existed, before_data = before
        event_id = uuid.uuid4().hex
        entry = {
            "event_id": event_id,
            "path": os.path.abspath(lrc_path),
            "existed": existed,
            "before": _pack(before_data) if before_data is not None else None,
            "after_hash": _sha(after[1]),
        }
        with self._lock:
            append_line(
                os.path.join(self.journal.run_dir, LRC_LOG),
                json.dumps(entry, ensure_ascii=False),
            )
            self.lrc_recorded += 1
        return {"event_id": event_id, "after_hash": _sha(after[1])}


def _gravar_jsonl_atomico(path: str, texto: str) -> None:
    pasta = os.path.dirname(path)
    fd, temporario = tempfile.mkstemp(dir=pasta, prefix=".~lyrics_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(texto)
        replace_atomic(temporario, path)
    except BaseException:
        try:
            os.remove(temporario)
        except OSError:
            pass
        raise


def _read_entries(run_dir: str) -> list[dict[str, Any]]:
    # Linha rasgada (queda no meio do append) é pulada; as demais valem.
    return ler_eventos(os.path.join(run_dir, LRC_LOG))


def list_runs(config_dir: str) -> list[dict[str, Any]]:
    """Execuções guardadas, da mais recente à mais antiga (sidecars)."""
    base = _base(config_dir)
    runs: list[dict[str, Any]] = tags_journal.list_runs(base)
    for run in runs:
        run_dir = os.path.join(base, tags_journal.JOURNAL_DIRNAME, run["id"])
        run["lrc"] = len(_read_entries(run_dir))
    return runs


def undo(
    config_dir: str,
    run_id: Optional[str] = None,
    force: bool = False,
    dry_run: bool = False,
    on_file: Optional[Callable[[str, str], None]] = None,
) -> Optional[dict[str, Any]]:
    """Restaura o estado anterior de uma execução do `lyrics`.

    run_id=None usa a mais recente. Cada arquivo só é restaurado se ainda estiver
    como o `lyrics` o deixou, a menos que ``force``. Devolve contadores (os do
    áudio, vindos do tags_journal, mais ``lrc_*``) ou None se a execução não
    existir. ``on_file(status, caminho)`` recebe cada resultado.
    """
    base = _base(config_dir)
    result = tags_journal.undo_run(
        base, run_id=run_id, force=force, dry_run=dry_run, on_file=on_file
    )
    if result is None:
        return None
    run_dir = os.path.join(base, tags_journal.JOURNAL_DIRNAME, result["run"])
    counts = {
        "lrc_restored": 0,
        "lrc_would_restore": 0,
        "lrc_changed_since": 0,
        "lrc_missing": 0,
        "lrc_errors": 0,
    }

    def report(status: str, path: str) -> None:
        if on_file:
            on_file(status, path)

    for entry in reversed(_read_entries(run_dir)):
        path = entry["path"]
        try:
            current = _read_lrc(path)
            if current is None:
                counts["lrc_errors"] += 1
                report("error", path)
                continue
            exists, data = current
            if not exists:
                if entry["existed"]:
                    counts["lrc_missing"] += 1
                    report("missing", path)
                continue  # já estava ausente antes: nada a fazer
            if _sha(data) != entry["after_hash"] and not force:
                counts["lrc_changed_since"] += 1
                report("changed_since", path)
                continue
            if dry_run:
                counts["lrc_would_restore"] += 1
                report("would_restore", path)
                continue
            if entry["existed"]:
                _write_bytes_atomic(path, _unpack(entry["before"] or _pack(b"")))
            else:
                os.remove(path)
            counts["lrc_restored"] += 1
            report("restored", path)
        except Exception as exc:  # noqa: BLE001 -- um arquivo ruim não para os outros
            logger.debug("Falha ao restaurar %s: %s", path, exc, exc_info=True)
            counts["lrc_errors"] += 1
            report("error", path)
    result.update(counts)
    return result
