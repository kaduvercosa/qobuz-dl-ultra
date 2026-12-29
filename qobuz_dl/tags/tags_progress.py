"""Progresso do comando `tags`: retomar execução interrompida e rodar só o que mudou.

O `tags` guarda, por pasta e por modo (tags / capas / ambos), a "assinatura"
(data de modificação + tamanho) de cada arquivo que já terminou de processar.
Com isso:

* ``--resume``: se a última execução foi interrompida (CTRL+C, queda de rede,
  bateria), continua de onde parou, pulando o que já estava pronto.
* ``--incremental``: pula tudo que já foi processado e continua igual desde
  então (só pega arquivos novos ou alterados por outro programa).

O estado de cada pasta/modo fica em ``<config>/tags_progress/<hash>.json``
(snapshot) + ``<hash>.jsonl`` (diário append-only: um evento por arquivo
concluído, custo constante — antes o JSON inteiro era relido e reescrito a
cada N arquivos, quadrático em biblioteca grande). O snapshot só é
reescrito na compactação (fim da execução ou diário grande demais), e a
leitura funde snapshot + diário tolerando a última linha rasgada de uma
queda. O formato antigo (``<config>/tags_progress.json`` com todas as
pastas) continua sendo lido como base quando ainda não há estado novo
daquela pasta/modo. Se os arquivos sumirem ou estiverem corrompidos, nada
quebra: tudo é processado de novo.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import threading
import time
from typing import Optional

from qobuz_dl.auxiliares.progresso_jsonl import DiarioAppend, ler_eventos
from qobuz_dl.downloads.fileio import replace_atomic

logger = logging.getLogger(__name__)

FILE_NAME = "tags_progress.json"  # formato antigo (todas as pastas num JSON)
DIR_NAME = "tags_progress"
# Versão 2: o `tags` passou a gravar os links do Apple Music no COMMENT; subir a
# versão descarta o progresso antigo, e o --incremental refaz os arquivos já prontos.
# Versão 3: TITLESORT/ALBUMSORT exatos (cópia de TITLE/ALBUM) -- sem subir, o
# --incremental pulava arquivo já feito e o código de ordenação errado ficava.
# A versão entra no caminho do estado (snapshot + diário JSONL): só o snapshot
# era versionado e as marcas do diário antigo eram reaplicadas ao retomar.
VERSION = 3
# Mantido por compatibilidade: o diário append-only grava cada marca na
# hora (custo constante), sem esperar N arquivos. A compactação do snapshot
# acontece no fim da execução ou quando o diário passa de
# max(_COMPACTAR_MINIMO, 2× arquivos conhecidos) linhas.
SAVE_EVERY = 25
_COMPACTAR_MINIMO = 512

# Resultados transitórios: o arquivo não é marcado e será tentado de novo.
_RETRY_OUTCOMES = frozenset({"download_failed", "embed_failed", "error"})


def _signature(path: str) -> Optional[list]:
    try:
        info = os.stat(path)
    except OSError:
        return None
    return [info.st_mtime_ns, info.st_size]


def _atomic_write(path: str, text: str) -> None:
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".~tmp_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        replace_atomic(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            # Limpeza best-effort: o arquivo pode já ter sumido.
            pass
        raise


class Progress:
    """Estado de uma pasta + modo. Crie com :meth:`open`."""

    def __init__(self, state_path: str, root: str, mode: str, legacy_path: str = ""):
        self.state_path = state_path
        self.log_path = state_path[: -len(".json")] + ".jsonl"
        self.legacy_path = legacy_path
        self.root = os.path.abspath(root)
        self.mode = mode
        self.files: dict = {}
        self.complete = True  # sem estado anterior = nada pendente
        self.known = False  # já havia estado guardado para esta pasta/modo
        self._dirty = 0
        self._skip_enabled = False
        self._seq_snapshot = 0
        self._diario = DiarioAppend(self.log_path)
        self._lock = threading.Lock()

    # -- leitura -----------------------------------------------------------
    @classmethod
    def open(cls, base_dir: str, root: str, mode: str) -> "Progress":
        raiz = os.path.abspath(root)
        digest = hashlib.sha256(
            f"{raiz}\0{mode}\0v{VERSION}".encode("utf-8")
        ).hexdigest()[:16]
        progress = cls(
            os.path.join(base_dir, DIR_NAME, digest + ".json"),
            root,
            mode,
            legacy_path=os.path.join(base_dir, FILE_NAME),
        )
        progress._carregar()
        return progress

    def _carregar(self) -> None:
        snapshot = self._ler_snapshot()
        if snapshot is not None:
            self.files = snapshot["files"]
            self.complete = snapshot["complete"]
            self.known = True
            self._seq_snapshot = snapshot["seq"]
        else:
            legado = self._ler_legado()
            if legado is not None:
                self.files, self.complete = legado
                self.known = True
        eventos = ler_eventos(self.log_path)
        self._diario.linhas = len(eventos)
        maior_seq = self._seq_snapshot
        for evento in eventos:
            seq = evento.get("seq")
            if not isinstance(seq, int) or seq <= self._seq_snapshot:
                continue  # já aplicado no snapshot (compactação interrompida)
            maior_seq = max(maior_seq, seq)
            self._aplicar(evento)
        self._diario.seq = maior_seq

    def _aplicar(self, evento: dict) -> None:
        op = evento.get("op")
        if op == "start":
            if not evento.get("keep"):
                self.files = {}
            self.complete = False
            self.known = True
        elif op == "mark":
            chave, assinatura = evento.get("key"), evento.get("sig")
            if isinstance(chave, str) and isinstance(assinatura, list):
                self.files[chave] = assinatura
                self.known = True
        elif op == "finish":
            self.complete = True
            self.known = True

    def _ler_snapshot(self) -> Optional[dict]:
        try:
            with open(self.state_path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or data.get("version") != VERSION:
            return None
        if data.get("root") != self.root or data.get("mode") != self.mode:
            return None  # colisão de hash ou arquivo trocado: ignora
        arquivos = data.get("files")
        if not isinstance(arquivos, dict):
            return None
        return {
            "files": {
                key: value
                for key, value in arquivos.items()
                if isinstance(value, list) and len(value) == 2
            },
            "complete": bool(data.get("complete", False)),
            "seq": data.get("seq") if isinstance(data.get("seq"), int) else 0,
        }

    def _ler_legado(self) -> Optional[tuple[dict, bool]]:
        """Estado do formato antigo (``tags_progress.json`` global), se houver."""
        try:
            with open(self.legacy_path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or data.get("version") != VERSION:
            return None
        entry = data.get("roots", {}).get(self.root, {}).get(self.mode)
        if not isinstance(entry, dict) or not isinstance(entry.get("files"), dict):
            return None
        arquivos = {
            key: value
            for key, value in entry["files"].items()
            if isinstance(value, list) and len(value) == 2
        }
        return arquivos, bool(entry.get("complete", False))

    def _load(self) -> dict:
        """Compatibilidade: o JSON global antigo, como antes."""
        try:
            with open(self.legacy_path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict) or data.get("version") != VERSION:
            return {}
        return data

    # -- consulta ----------------------------------------------------------
    def _key(self, path: str) -> str:
        try:
            return os.path.relpath(os.path.abspath(path), self.root)
        except ValueError:  # outro drive no Windows
            return os.path.abspath(path)

    @property
    def interrupted(self) -> bool:
        """True se a última execução desta pasta/modo não chegou ao fim."""
        return self.known and not self.complete

    def enable_skip(self) -> None:
        self._skip_enabled = True

    def is_done(self, path: str) -> bool:
        if not self._skip_enabled:
            return False
        saved = self.files.get(self._key(path))
        return saved is not None and saved == _signature(path)

    # -- gravação ----------------------------------------------------------
    def _anexar(self, evento: dict) -> None:
        try:
            self._diario.anexar(evento)
        except OSError as exc:
            logger.warning("Não foi possível salvar o progresso do tags: %s", exc)

    def start(self, keep_done: bool) -> None:
        """Começa uma execução: marca como não concluída.

        keep_done=False (execução completa) zera a lista, para que um
        ``--resume`` depois só considere o que ESTA execução terminou.
        """
        with self._lock:
            if not keep_done:
                self.files = {}
            self.complete = False
            self.known = True
            self._anexar({"op": "start", "keep": bool(keep_done)})

    def mark(self, path: str, outcome: Optional[str] = None) -> None:
        """Marca o arquivo como pronto (a menos que o resultado seja transitório)."""
        if outcome in _RETRY_OUTCOMES:
            return
        signature = _signature(path)
        if signature is None:
            return
        chave = self._key(path)
        with self._lock:
            self.files[chave] = signature
            self._dirty += 1
            self._anexar({"op": "mark", "key": chave, "sig": signature})
            if self._diario.linhas > max(_COMPACTAR_MINIMO, 2 * len(self.files)):
                self._compactar()

    def finish(self) -> None:
        with self._lock:
            self.complete = True
            self.known = True
            self._anexar({"op": "finish"})
            self._compactar()

    def save(self) -> None:
        """Garante o diário em disco; compacta se ele cresceu demais.

        Cada marca já foi anexada na hora, então ``save`` não reescreve o
        estado inteiro — só compacta quando o diário passa do limite.
        """
        with self._lock:
            if self._diario.linhas > max(_COMPACTAR_MINIMO, 2 * len(self.files)):
                self._compactar()
            else:
                self._diario.fechar()

    def _compactar(self) -> None:
        """Grava o snapshot canônico e esvazia o diário (nesta ordem)."""
        payload = {
            "version": VERSION,
            "root": self.root,
            "mode": self.mode,
            "complete": self.complete,
            "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
            "seq": self._diario.seq,
            "files": self.files,
        }
        try:
            _atomic_write(self.state_path, json.dumps(payload, ensure_ascii=False))
        except OSError as exc:
            logger.warning("Não foi possível salvar o progresso do tags: %s", exc)
            return  # diário intacto: nada se perde
        self._seq_snapshot = self._diario.seq
        self._dirty = 0
        self._diario.esvaziar()
