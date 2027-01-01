# ============================================================================
# tags_journal.py -- registro para DESFAZER o comando `tags`.
# ============================================================================
# O `tags` reescreve muitos arquivos de uma vez. Para que uma regravação ruim
# (ou um bug de tag) não estrague a biblioteca sem volta, antes de gravar cada
# arquivo guardamos o BLOCO DE METADADOS original, byte a byte:
#
#   - FLAC: os blocos de metadados (STREAMINFO, VORBIS_COMMENT, PICTURE...),
#     tudo entre "fLaC" e o primeiro quadro de áudio; FLAC precedido de um
#     prefixo ID3 guarda o prefixo JUNTO com os blocos (senão a restauração
#     devolveria só o ID3 e perderia os comentários Vorbis alterados);
#   - MP3 : o cabeçalho ID3v2 inteiro (quadros de texto e capa); MP3 sem
#     ID3v2 (só ID3v1 no fim, ou nenhum) guarda o cabeçalho VAZIO, para a
#     restauração remover o ID3v2 que uma gravação tenha criado.
#
# O ÁUDIO em si nunca é copiado. Como o registro trabalha direto nos bytes do
# contêiner (Python puro, sem mutagen), a restauração é exata e não depende de
# como cada versão do mutagen interpreta as tags.
#
# Layout em <config>/tags_undo/<AAAAMMDD_HHMMSS>/:
#   meta.json     -- modo, pasta raiz e data da execução
#   journal.jsonl -- uma linha por arquivo REALMENTE alterado
#   blobs/        -- capas e blocos (sem repetição: o mesmo conteúdo é guardado
#                    uma vez só, o que importa para capas de álbum)
#   pending/      -- um arquivo PEQUENO por arquivo sendo gravado AGORA
#                    (referencia os blobs, sem repetir a capa em base64 a
#                    cada faixa); se o programa for interrompido no meio
#                    da gravação, o `--undo` recupera esses arquivos
#                    também. Um por arquivo = gravações em paralelo não
#                    precisam de trava durante a escrita inteira.
#                    (pending.json único é o formato antigo, ainda lido.)
# ============================================================================

import base64
import hashlib
import json
import logging
import os
import shutil
import tempfile
import threading
import time
import uuid
import zlib
from dataclasses import dataclass
from typing import Any, Callable, Optional

from qobuz_dl.auxiliares.progresso_jsonl import ler_eventos
from qobuz_dl.downloads.fileio import append_line, replace_atomic

logger = logging.getLogger(__name__)

JOURNAL_DIRNAME = "tags_undo"
KEEP_RUNS = 5
MAX_HEAD_BYTES = 256 * 1024 * 1024  # defesa: nunca guarda um "cabeçalho" absurdo
_FLAC_PICTURE = 6
_CHUNK = 1024 * 1024


# --------------------------------------------------------------------------
# Leitura do bloco de metadados (bytes crus)
# --------------------------------------------------------------------------
@dataclass
class Head:
    """Estado cru dos metadados de um arquivo, num instante."""

    kind: str  # "flac" | "flac-id3" (prefixo ID3 + blocos) | "mp3"
    data: bytes  # do início do arquivo até o fim dos metadados
    mtime_ns: int
    atime_ns: int
    # Rodapé ID3v1 do MP3 (128 bytes começando com "TAG"), b"" se o MP3
    # não tiver, ou None quando não se aplica/não se sabe (FLAC -- onde
    # "TAG" a 128 bytes do fim pode ser áudio -- e snapshot antigo sem o
    # campo). O mutagen regrava esse rodapé ao salvar (v1=1 é o padrão),
    # então ele faz parte do snapshot: sem ele, desfazer/reverter remove
    # o ID3v2 criado mas perde as tags ID3v1 originais.
    rodape: Optional[bytes] = None

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.data).hexdigest()

    def mesmo_estado(self, outro: "Head") -> bool:
        """Cabeçalho E rodapé ID3v1 iguais (o estado completo guardado).

        Rodapé desconhecido (None de um lado) não prova diferença:
        compara só o cabeçalho, como nos diários antigos.
        """
        return self.digest == outro.digest and (
            self.rodape is None or outro.rodape is None or self.rodape == outro.rodape
        )


def _ler_rodape_id3v1(handle: Any, tamanho: int) -> bytes:
    """Os 128 bytes do ID3v1 no fim do arquivo, ou b"" se não houver."""
    if tamanho < 128:
        return b""
    handle.seek(tamanho - 128)
    rodape = handle.read(128)
    return rodape if len(rodape) == 128 and rodape[:3] == b"TAG" else b""


def _syncsafe(raw: bytes) -> int:
    return (raw[0] << 21) | (raw[1] << 14) | (raw[2] << 7) | raw[3]


def _ler_blocos_flac(handle: Any, ja_lidos: int) -> Optional[bytes]:
    """Blocos de metadados do FLAC a partir do ``fLaC`` já conferido.

    O cursor deve estar logo depois do ``fLaC``; ``ja_lidos`` é o tamanho
    do que vem antes dele (prefixo ID3, se houver), para o teto de tamanho.
    Devolve ``fLaC`` + blocos, ou None se truncado/absurdo.
    """
    parts = [b"fLaC"]
    total = ja_lidos + 4
    while True:
        header = handle.read(4)
        if len(header) < 4:
            return None
        length = int.from_bytes(header[1:4], "big")
        total += 4 + length
        if total > MAX_HEAD_BYTES:
            return None
        body = handle.read(length)
        if len(body) < length:
            return None
        parts += [header, body]
        if header[0] & 0x80:
            break
    return b"".join(parts)


def read_head(path: str) -> Optional[Head]:
    """Lê o bloco de metadados cru de um FLAC ou MP3; None se não reconhecer.

    Dois formatos reais que o snapshot precisa cobrir, senão uma gravação
    rejeitada/desfeita não volta atrás:

    - MP3 sem ID3v2 no início (só ID3v1 no fim do arquivo, ou nenhum):
      o cabeçalho é VAZIO (``data == b""``). O mutagen lê o ID3v1 e, ao
      gravar, cria um ID3v2 novo no início; restaurar o vazio remove esse
      ID3v2 e preserva o áudio byte a byte. O rodapé ID3v1 vai no
      snapshot (``rodape``) porque o mutagen o regrava ao salvar: sem
      ele, a restauração perderia as tags ID3v1 originais.
    - FLAC precedido de prefixo ID3: o cabeçalho é o prefixo MAIS os
      blocos de metadados do FLAC (``kind == "flac-id3"``), porque é nos
      comentários Vorbis que a gravação mexe, não no prefixo.
    """
    try:
        stat = os.stat(path)
        with open(path, "rb") as handle:
            start = handle.read(10)
            if start[:4] == b"fLaC":
                handle.seek(4)
                data = _ler_blocos_flac(handle, 0)
                if data is None:
                    return None
                return Head("flac", data, stat.st_mtime_ns, stat.st_atime_ns)
            if start[:3] == b"ID3" and len(start) == 10:
                size = _syncsafe(start[6:10])
                total = 10 + size + (10 if start[5] & 0x10 else 0)
                if total > MAX_HEAD_BYTES:
                    return None
                handle.seek(0)
                prefixo = handle.read(total)
                if len(prefixo) < total:
                    return None
                # FLAC com prefixo ID3: o que segue o prefixo é o FLAC.
                if handle.read(4) == b"fLaC":
                    blocos = _ler_blocos_flac(handle, total)
                    if blocos is None:
                        return None
                    return Head(
                        "flac-id3",
                        prefixo + blocos,
                        stat.st_mtime_ns,
                        stat.st_atime_ns,
                    )
                return Head(
                    "mp3",
                    prefixo,
                    stat.st_mtime_ns,
                    stat.st_atime_ns,
                    _ler_rodape_id3v1(handle, stat.st_size),
                )
            if path.lower().endswith(".mp3"):
                # Sem ID3v2 no início: cabeçalho vazio (ver docstring).
                return Head(
                    "mp3",
                    b"",
                    stat.st_mtime_ns,
                    stat.st_atime_ns,
                    _ler_rodape_id3v1(handle, stat.st_size),
                )
    except OSError as exc:
        logger.debug("Falha ao ler metadados crus de %s: %s", path, exc)
    return None


def _identidade_audio(path: str, head: Head) -> Optional[str]:
    """Identidade do ÁUDIO que editar tags não muda (None = não deu).

    FLAC: o MD5 do áudio no STREAMINFO (quando gravado). Sem ele (e no
    MP3): hash da primeira amostra do payload depois do cabeçalho --
    trocar as tags muda o cabeçalho, não esses bytes. Serve para o
    pending não promover o backup quando outro arquivo ocupa o mesmo
    caminho depois de uma interrupção: sem conferir, o desfazer
    escreveria o cabeçalho da faixa antiga no substituto.
    """
    checksum = _checksum_flac(head)
    if checksum:
        return checksum
    try:
        with open(path, "rb") as handle:
            # Só bytes de áudio: o rodapé ID3v1 (que o mutagen
            # regrava ao salvar) fica fora mesmo quando o áudio tem
            # pouco menos que a amostra.
            tamanho_audio = (
                os.fstat(handle.fileno()).st_size
                - len(head.data)
                - len(head.rodape or b"")
            )
            handle.seek(len(head.data))
            amostra = handle.read(max(0, min(65536, tamanho_audio)))
    except OSError:
        return None
    if not amostra:
        return None
    return "amostra:" + hashlib.sha256(amostra).hexdigest()


def _checksum_flac(head: Head) -> Optional[str]:
    """MD5 do áudio no STREAMINFO do cabeçalho guardado, se houver."""
    if head.kind not in ("flac", "flac-id3"):
        return None
    pos = head.data.find(b"fLaC")
    if pos < 0:
        return None
    for kind, body in _split_flac_blocks(head.data[pos:]):
        if kind == 0 and len(body) >= 34:
            md5 = body[-16:]
            return "flac-md5:" + md5.hex() if md5 != bytes(16) else None
    return None


def _split_flac_blocks(data: bytes) -> list:
    """[(tipo, corpo), ...] a partir do bloco de metadados cru de um FLAC."""
    blocks, pos = [], 4
    while pos + 4 <= len(data):
        header = data[pos : pos + 4]
        length = int.from_bytes(header[1:4], "big")
        blocks.append((header[0] & 0x7F, data[pos + 4 : pos + 4 + length]))
        pos += 4 + length
        if header[0] & 0x80:
            break
    return blocks


def _join_flac_blocks(blocks: list) -> bytes:
    out = [b"fLaC"]
    for index, (kind, body) in enumerate(blocks):
        flag = 0x80 if index == len(blocks) - 1 else 0
        out.append(bytes([flag | kind]) + len(body).to_bytes(3, "big") + body)
    return b"".join(out)


def _b64(data: bytes) -> str:
    return base64.b64encode(zlib.compress(data)).decode("ascii")


def _unb64(text: str) -> bytes:
    return zlib.decompress(base64.b64decode(text))


def _atomic_write_text(path: str, text: str) -> None:
    folder = os.path.dirname(path)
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


# --------------------------------------------------------------------------
# Gravação do registro
# --------------------------------------------------------------------------
class Journal:
    """Registro de uma execução do `tags` (use ``Journal.create``)."""

    def __init__(self, run_dir: str):
        self.run_dir = run_dir
        self.blobs_dir = os.path.join(run_dir, "blobs")
        self.journal_path = os.path.join(run_dir, "journal.jsonl")
        self.pending_path = os.path.join(run_dir, "pending.json")  # formato antigo
        self.pending_dir = os.path.join(run_dir, "pending")
        self._pre: dict[str, Head] = {}
        self._lock = threading.Lock()
        self.recorded = 0
        self.unbacked = 0  # arquivos que não puderam ser guardados (formato estranho)

    @property
    def run_id(self) -> str:
        return os.path.basename(self.run_dir)

    @classmethod
    def create(
        cls, base_dir: str, mode: str, root: str, keep: int = KEEP_RUNS
    ) -> "Journal":
        """Cria a pasta da execução e apaga as mais antigas (mantém ``keep``)."""
        base = os.path.join(base_dir, JOURNAL_DIRNAME)
        os.makedirs(base, exist_ok=True)
        name = time.strftime("%Y%m%d_%H%M%S")
        run_dir = os.path.join(base, name)
        suffix = 1
        while os.path.exists(run_dir):  # duas execuções no mesmo segundo
            suffix += 1
            run_dir = os.path.join(base, f"{name}_{suffix}")
        os.makedirs(os.path.join(run_dir, "blobs"))
        os.makedirs(os.path.join(run_dir, "pending"))
        _atomic_write_text(
            os.path.join(run_dir, "meta.json"),
            json.dumps(
                {"mode": mode, "root": root, "started": time.time()},
                ensure_ascii=False,
            ),
        )
        prune(base_dir, keep=keep)
        return cls(run_dir)

    # -- blobs sem repetição -------------------------------------------------
    def _store_blob(self, data: bytes) -> str:
        digest = hashlib.sha256(data).hexdigest()
        target = os.path.join(self.blobs_dir, digest + ".z")
        if not os.path.exists(target):
            # Atômico: cair no meio não deixa blob rasgado com o nome final
            # (o pending/journal que o referencia só é gravado depois).
            fd, tmp = tempfile.mkstemp(dir=self.blobs_dir, prefix=".~tmp_")
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(zlib.compress(data, 6))
                    handle.flush()
                    os.fsync(handle.fileno())
                replace_atomic(tmp, target)
            except BaseException:
                try:
                    os.remove(tmp)
                except OSError:
                    pass  # limpeza best-effort
                raise
        return digest

    def _before_dict(self, pre: Head) -> dict[str, Any]:
        """Estado anterior referenciando blobs (capa/bloco grande 1× só)."""
        if pre.kind == "flac":
            blocks = []
            for kind, body in _split_flac_blocks(pre.data):
                if kind == _FLAC_PICTURE or len(body) > 65536:
                    blocks.append({"t": kind, "blob": self._store_blob(body)})
                else:
                    blocks.append({"t": kind, "inline": _b64(body)})
            return {"blocks": blocks}
        return {"blob": self._store_blob(pre.data)}

    def _pending_path_for(self, path: str) -> str:
        digest = hashlib.sha256(os.path.abspath(path).encode("utf-8")).hexdigest()
        return os.path.join(self.pending_dir, digest[:16] + ".json")

    def pending_paths(self) -> list[str]:
        """Arquivos pending desta execução (novo formato + legado)."""
        caminhos: list[str] = []
        try:
            caminhos.extend(
                os.path.join(self.pending_dir, nome)
                for nome in sorted(os.listdir(self.pending_dir))
                if nome.endswith(".json")
            )
        except OSError:
            pass  # sem pasta pending (execução antiga): só o legado abaixo
        if os.path.isfile(self.pending_path):
            caminhos.append(self.pending_path)
        return caminhos

    # -- ciclo por arquivo ---------------------------------------------------
    # Seguro em paralelo: cada arquivo tem o seu pending e o seu snapshot
    # em memória; a trava interna só protege os contadores e o dict, nunca
    # a gravação do arquivo de áudio em si.
    def begin(self, path: str) -> bool:
        """Guarda o estado atual de ``path`` ANTES de gravar. False = sem backup."""
        chave = os.path.abspath(path)
        with self._lock:
            if chave in self._pre:
                return True  # já guardado: o primeiro backup é o original
        head = read_head(path)
        if head is None:
            with self._lock:
                self.unbacked += 1
            return False
        os.makedirs(self.pending_dir, exist_ok=True)
        _atomic_write_text(
            self._pending_path_for(path),
            json.dumps(
                {
                    "path": chave,
                    "kind": head.kind,
                    "before": self._before_dict(head),
                    "before_hash": head.digest,
                    **(
                        {"rodape": _b64(head.rodape)} if head.rodape is not None else {}
                    ),
                    "mtime_ns": head.mtime_ns,
                    "atime_ns": head.atime_ns,
                    **(
                        {"audio_id": identidade}
                        if (identidade := _identidade_audio(path, head))
                        else {}
                    ),
                }
            ),
        )
        with self._lock:
            self._pre.setdefault(chave, head)
        return True

    def finish(self, path: str) -> bool:
        """Depois de gravar: se os metadados mudaram, registra a linha do arquivo."""
        chave = os.path.abspath(path)
        with self._lock:
            pre = self._pre.pop(chave, None)
        if pre is None:
            return False
        changed = False
        current = read_head(path)
        if current is None or not current.mesmo_estado(pre):
            self._commit(chave, pre, current)
            changed = True
        self._clear_pending(path)
        return changed

    def snapshot(self, path: str) -> Optional[Head]:
        """Estado atual dos metadados de ``path`` (para ``record_change`` depois).

        Não mexe no estado interno do registro: pode ser chamado de várias threads
        ao mesmo tempo (o `lyrics` em paralelo).
        """
        head = read_head(path)
        if head is None:
            with self._lock:
                self.unbacked += 1
        return head

    def record_change(self, path: str, pre: Optional[Head]) -> bool:
        """Registra ``path`` se os metadados mudaram desde ``pre`` (de ``snapshot``)."""
        return self.record_change_with_receipt(path, pre) is not None

    def record_change_with_receipt(
        self, path: str, pre: Optional[Head]
    ) -> Optional[dict[str, Any]]:
        """Registra alteração e devolve a identidade exata do evento gravado."""
        if pre is None:
            return None
        current = read_head(path)
        if current is not None and current.mesmo_estado(pre):
            return None
        event_id = uuid.uuid4().hex
        self._commit(os.path.abspath(path), pre, current, event_id=event_id)
        return {
            "event_id": event_id,
            "after_hash": current.digest if current else "",
        }

    def refresh_after(self, path: str, event_id: str, expected_after_hash: str) -> bool:
        """Atualiza só o evento identificado, se ainda tiver o hash esperado."""
        current = read_head(path)
        if current is None or not event_id:
            return False
        chave = os.path.abspath(path)
        with self._lock:
            entries = ler_eventos(self.journal_path)
            for entry in reversed(entries):
                if (
                    entry.get("event_id") != event_id
                    or os.path.abspath(str(entry.get("path") or "")) != chave
                    or entry.get("after_hash") != expected_after_hash
                ):
                    continue
                entry["after_hash"] = current.digest
                if current.rodape is not None:
                    entry["after_rodape"] = _b64(current.rodape)
                else:
                    entry.pop("after_rodape", None)
                texto = "".join(
                    json.dumps(evento, ensure_ascii=False) + "\n" for evento in entries
                )
                _atomic_write_text(self.journal_path, texto)
                return True
        return False

    def plan_rename(
        self,
        old_path: str,
        new_path: str,
        sidecars: Any = (),
        references: Any = (),
    ) -> bool:
        """Grava o plano de renomeação ANTES de mover qualquer arquivo.

        Ctrl+C/queda durante o movimento não perde o novo caminho: o
        pending guarda origem, destino, sidecars e referências de
        playlist, e o ``--undo`` recupera o movimento (inteiro ou
        parcial) a partir dele. O snapshot é o estado já gravado
        (depois das tags); a linha original do ``finish``, quando
        existe, continua sendo quem restaura as tags.
        """
        antigo = os.path.abspath(old_path)
        head = read_head(antigo)
        if head is None:
            with self._lock:
                self.unbacked += 1
            return False
        os.makedirs(self.pending_dir, exist_ok=True)
        _atomic_write_text(
            self._pending_path_for(antigo),
            json.dumps(
                {
                    "path": antigo,
                    "kind": head.kind,
                    "before": self._before_dict(head),
                    "before_hash": head.digest,
                    **(
                        {"rodape": _b64(head.rodape)} if head.rodape is not None else {}
                    ),
                    "mtime_ns": head.mtime_ns,
                    "atime_ns": head.atime_ns,
                    **(
                        {"audio_id": identidade}
                        if (identidade := _identidade_audio(antigo, head))
                        else {}
                    ),
                    "rename": {
                        "to": os.path.abspath(new_path),
                        "sidecars": [
                            [
                                os.path.abspath(str(origem)),
                                os.path.abspath(str(destino)),
                            ]
                            for origem, destino in sidecars or ()
                        ],
                        "references": [
                            {
                                "tipo": str(item.get("tipo") or ""),
                                "arquivo": os.path.abspath(str(item["arquivo"])),
                            }
                            for item in references or ()
                            if isinstance(item, dict) and item.get("arquivo")
                        ],
                    },
                },
                ensure_ascii=False,
            ),
        )
        return True

    def cancel_rename_plan(self, old_path: str) -> None:
        """Apaga o plano de renomeação (recusada/desfeita sem mover)."""
        pendente = self._pending_path_for(old_path)
        try:
            with open(pendente, encoding="utf-8") as handle:
                dados = json.load(handle)
        except (OSError, ValueError):
            return
        if isinstance(dados, dict) and dados.get("rename"):
            try:
                os.remove(pendente)
            except OSError:
                pass  # recuperação posterior resolve pelo estado no disco

    def confirm_rename(
        self,
        old_path: str,
        new_path: str,
        sidecars: Any = (),
        references: Any = (),
    ) -> bool:
        """Confirma a renomeação feita e limpa o plano pendente."""
        registrado = self.record_rename(
            old_path, new_path, sidecars, references=references
        )
        if registrado:
            self.cancel_rename_plan(old_path)
        return registrado

    def record_rename(
        self,
        old_path: str,
        new_path: str,
        sidecars: Any = (),
        references: Any = (),
    ) -> bool:
        """Registra renomeação só de marcador feita DEPOIS da gravação.

        A linha do arquivo (criada pelo ``finish`` quando as tags
        mudaram) ganha ``renamed_to``/``renamed_sidecars``/
        ``renamed_references`` para o ``--undo`` achar o arquivo pelo
        nome novo, restaurar as tags, devolver o nome antigo e
        reapontar as playlists. Renomeação sem mudança de tag cria a
        linha com antes=depois (só o nome volta no undo).
        """
        antigo = os.path.abspath(old_path)
        novo = os.path.abspath(new_path)
        pares = [
            [os.path.abspath(str(origem)), os.path.abspath(str(destino))]
            for origem, destino in sidecars or ()
        ]
        refs = [
            {
                "tipo": str(item.get("tipo") or ""),
                "arquivo": os.path.abspath(str(item["arquivo"])),
            }
            for item in references or ()
            if isinstance(item, dict) and item.get("arquivo")
        ]

        def _anotar() -> bool:
            with self._lock:
                entries = ler_eventos(self.journal_path)
                for entry in reversed(entries):
                    if os.path.abspath(str(entry.get("path") or "")) != antigo:
                        continue
                    entry["renamed_to"] = novo
                    if pares:
                        entry["renamed_sidecars"] = pares
                    if refs:
                        entry["renamed_references"] = refs
                    texto = "".join(
                        json.dumps(evento, ensure_ascii=False) + "\n"
                        for evento in entries
                    )
                    _atomic_write_text(self.journal_path, texto)
                    return True
            return False

        if _anotar():
            return True
        head = read_head(novo)
        if head is None:
            return False
        self._commit(antigo, head, head)
        return _anotar()

    def _clear_pending(self, path: Optional[str] = None) -> None:
        alvos = [self._pending_path_for(path)] if path else self.pending_paths()
        for alvo in alvos:
            try:
                os.remove(alvo)
            except OSError:
                # Limpeza best-effort: o arquivo pode já ter sumido.
                pass

    def _commit(
        self, path: str, pre: Head, after: Optional[Head], *, event_id: str = ""
    ) -> None:
        entry = {
            "event_id": event_id or uuid.uuid4().hex,
            "path": path,
            "kind": pre.kind,
            "before": self._before_dict(pre),
            "before_hash": pre.digest,
            "after_hash": after.digest if after else "",
            # Rodapé só entra quando conhecido (MP3): campo ausente =
            # preservar a cauda do arquivo ao desfazer (FLAC e diário
            # antigo), nunca truncar 128 bytes de áudio.
            **({"rodape": _b64(pre.rodape)} if pre.rodape is not None else {}),
            **(
                {"after_rodape": _b64(after.rodape)}
                if after is not None and after.rodape is not None
                else {}
            ),
            "mtime_ns": pre.mtime_ns,
            "atime_ns": pre.atime_ns,
        }
        with self._lock:
            append_line(self.journal_path, json.dumps(entry, ensure_ascii=False))
            self.recorded += 1


# --------------------------------------------------------------------------
# Execuções guardadas
# --------------------------------------------------------------------------
def _runs_base(base_dir: str) -> str:
    return os.path.join(base_dir, JOURNAL_DIRNAME)


def prune(base_dir: str, keep: int = KEEP_RUNS) -> list:
    """Apaga as execuções mais antigas, mantendo as ``keep`` mais recentes."""
    base = _runs_base(base_dir)
    if not os.path.isdir(base):
        return []
    runs = sorted(
        name for name in os.listdir(base) if os.path.isdir(os.path.join(base, name))
    )
    removed = []
    for name in runs[: max(0, len(runs) - keep)]:
        shutil.rmtree(os.path.join(base, name), ignore_errors=True)
        removed.append(name)
    return removed


def list_runs(base_dir: str) -> list:
    """Execuções guardadas, da mais recente para a mais antiga."""
    base = _runs_base(base_dir)
    if not os.path.isdir(base):
        return []
    runs = []
    for name in sorted(os.listdir(base), reverse=True):
        run_dir = os.path.join(base, name)
        if not os.path.isdir(run_dir):
            continue
        meta = {}
        try:
            with open(os.path.join(run_dir, "meta.json"), encoding="utf-8") as handle:
                meta = json.load(handle)
        except (OSError, ValueError):
            logger.debug("meta.json ilegível em %s", run_dir, exc_info=True)
        count = 0
        try:
            with open(
                os.path.join(run_dir, "journal.jsonl"), encoding="utf-8"
            ) as handle:
                count = sum(1 for line in handle if line.strip())
        except OSError:
            logger.debug("journal.jsonl ilegível em %s", run_dir, exc_info=True)
        runs.append(
            {
                "id": name,
                "mode": meta.get("mode", "?"),
                "root": meta.get("root", "?"),
                "files": count,
                "pending": bool(Journal(run_dir).pending_paths()),
            }
        )
    return runs


def _head_do_pending(run_dir: str, data: dict) -> Head:
    """Snapshot guardado num pending (formato novo com blobs ou legado)."""
    if "before" in data:
        cabeca = _rebuild_head(
            {"kind": data["kind"], "before": data["before"]},
            os.path.join(run_dir, "blobs"),
        )
    else:  # legado: cabeçalho inteiro em base64 no pending.json
        cabeca = _unb64(data["head"])
    return Head(
        data["kind"],
        cabeca,
        int(data.get("mtime_ns", 0)),
        int(data.get("atime_ns", 0)),
        # FLAC não tem ID3v1: campo presente (diário de versão
        # intermediária) é ignorado, nunca vira instrução de truncar.
        _unb64(data["rodape"])
        if data.get("rodape") is not None and data.get("kind") == "mp3"
        else None,
    )


def _recover_pending(run_dir: str, force: bool = False) -> bool:
    """Se a execução foi interrompida no meio de gravações, guarda esses arquivos.

    O pending é o ÚNICO backup até a recuperação entrar no diário: ele
    só é apagado depois do ``_commit`` gravado (ou quando o arquivo
    nem mudou). Falha na recuperação mantém o pending para a próxima
    tentativa, em vez de descartar o backup em silêncio.
    """
    journal = Journal(run_dir)
    recuperou = False
    for pending_path in journal.pending_paths():
        resolvido = False
        try:
            with open(pending_path, encoding="utf-8") as handle:
                data = json.load(handle)
            pre = _head_do_pending(run_dir, data)
            # Plano de renomeação interrompido: o áudio pode já morar
            # no nome novo (ou ainda no antigo, com sidecar movido).
            rename = data.get("rename") if isinstance(data, dict) else None
            destino = (
                os.path.abspath(str(rename.get("to") or ""))
                if isinstance(rename, dict) and rename.get("to")
                else ""
            )
            caminho_atual = (
                destino if destino and os.path.isfile(destino) else str(data["path"])
            )
            current = read_head(caminho_atual)
            if current is None:
                # Arquivo sumiu/ilegível: sem como conferir, o backup
                # fica (desfazer relata o arquivo ausente pelo diário
                # quando ele existir lá).
                continue
            # Sem audio_id, só o checksum do cabeçalho guardado
            # identifica o áudio antigo; amostrar o arquivo atual
            # com o tamanho do cabeçalho antigo compararia bytes de
            # posições diferentes quando a gravação mudou o tamanho.
            esperado = data.get("audio_id") or _checksum_flac(pre)
            atual = _identidade_audio(caminho_atual, current)
            if not esperado and not force and not current.mesmo_estado(pre):
                # Backup legado sem identidade confirmável e arquivo
                # já diferente do guardado: pode ser a faixa editada
                # ou um substituto -- promover sem conferir
                # escreveria o cabeçalho antigo num áudio alheio.
                # Fica pendente; --force é a recuperação explícita.
                logger.warning(
                    "Backup pendente de %s sem identidade do áudio não "
                    "recuperado automaticamente; backup mantido em %s "
                    "(use --force para recuperar mesmo assim)",
                    data["path"],
                    pending_path,
                )
                continue
            if esperado and atual and esperado != atual:
                # Outro áudio ocupa o caminho: promover o backup
                # escreveria o cabeçalho da faixa antiga nele. O
                # pending fica guardado e sinalizado no log.
                logger.warning(
                    "Backup pendente de %s não recuperado: o arquivo no "
                    "caminho é outro áudio; backup mantido em %s",
                    data["path"],
                    pending_path,
                )
                continue
            sidecars = rename.get("sidecars") or [] if isinstance(rename, dict) else []
            referencias = (
                rename.get("references") or [] if isinstance(rename, dict) else []
            )
            movimento_feito = bool(
                destino
                and (
                    caminho_atual == destino
                    or any(
                        os.path.lexists(str(par[1]))
                        for par in sidecars
                        if isinstance(par, (list, tuple)) and len(par) == 2
                    )
                )
            )
            if destino and not current.mesmo_estado(pre) and not force:
                # Plano de renomeação: mover não altera tags, então
                # divergir do snapshot do plano é edição posterior à
                # interrupção. Promover o estado atual como resultado
                # do `tags` faria o undo sobrescrever essa edição sem
                # --force; o plano fica preservado e sinalizado.
                logger.warning(
                    "Renomeação pendente de %s não recuperada: as tags "
                    "foram alteradas depois da interrupção; plano "
                    "mantido em %s (use --force para desfazer mesmo "
                    "assim)",
                    data["path"],
                    pending_path,
                )
                continue
            if not current.mesmo_estado(pre) or movimento_feito:
                # Linha de recuperação: tags pelo snapshot do plano
                # (estado já gravado) e nome/referências pelo plano.
                # Se o finish já tinha linha original, ela segue no
                # diário e restaura as tags depois que esta devolver
                # o nome antigo (ordem reversa do undo).
                journal._commit(data["path"], pre, current)
                if movimento_feito:
                    journal.record_rename(
                        str(data["path"]),
                        destino,
                        sidecars,
                        references=referencias,
                    )
                recuperou = True
            resolvido = True
        except Exception as exc:  # noqa: BLE001 -- pending ruim não trava o undo
            logger.debug("Não foi possível recuperar %s: %s", pending_path, exc)
        if resolvido:
            try:
                os.remove(pending_path)
            except OSError:
                # Limpeza best-effort: o arquivo pode já ter sumido.
                pass
    return recuperou


# --------------------------------------------------------------------------
# Restauração
# --------------------------------------------------------------------------
def _rebuild_head(entry: dict, blobs_dir: str) -> bytes:
    def blob(digest: str) -> bytes:
        with open(os.path.join(blobs_dir, digest + ".z"), "rb") as handle:
            return zlib.decompress(handle.read())

    before = entry["before"]
    if entry["kind"] == "flac":
        blocks = []
        for item in before["blocks"]:
            body = blob(item["blob"]) if "blob" in item else _unb64(item["inline"])
            blocks.append((item["t"], body))
        return _join_flac_blocks(blocks)
    return blob(before["blob"])


def _write_with_new_head(
    path: str,
    new_head: bytes,
    old_head_len: int,
    rodape: Optional[bytes] = None,
) -> None:
    """Troca o cabeçalho preservando o áudio; ``rodape`` restaura o ID3v1.

    Com ``rodape`` (bytes, pode ser vazio): o rodapé ID3v1 atual sai e o
    guardado entra no fim -- é o que desfaz a regravação do rodapé que o
    mutagen faz ao salvar (v1=1). Sem ``rodape`` (None), o restante do
    arquivo é copiado como está (entradas antigas do diário).
    """
    folder = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".~undo_")
    try:
        with os.fdopen(fd, "wb") as out, open(path, "rb") as src:
            out.write(new_head)
            src.seek(old_head_len)
            if rodape is None:
                while True:
                    chunk = src.read(_CHUNK)
                    if not chunk:
                        break
                    out.write(chunk)
            else:
                resto = src.read()
                if len(resto) >= 128 and resto[-128:-125] == b"TAG":
                    resto = resto[:-128]
                out.write(resto)
                out.write(rodape)
        shutil.copymode(path, tmp)
        replace_atomic(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            # Limpeza best-effort: o arquivo pode já ter sumido.
            pass
        raise


def undo_run(
    base_dir: str,
    run_id: Optional[str] = None,
    force: bool = False,
    dry_run: bool = False,
    on_file: Optional[Callable[[str, str], None]] = None,
) -> Optional[dict]:
    """Restaura os metadados originais de uma execução do `tags`.

    run_id=None usa a execução mais recente. Cada arquivo só é restaurado se
    ainda estiver como o `tags` o deixou (``after_hash``); se foi alterado
    depois por outra coisa, é pulado, a menos que ``force``. Devolve contadores
    ou None se a execução não existir. ``on_file(status, caminho)`` recebe cada
    resultado (restored | would_restore | changed_since | missing | verify_failed
    | error).
    """
    runs = list_runs(base_dir)
    if not runs:
        return None
    chosen = None
    if run_id in (None, "", "last"):
        chosen = runs[0]["id"]
    else:
        for run in runs:
            if run["id"] == run_id:
                chosen = run_id
        if chosen is None:
            return None

    run_dir = os.path.join(_runs_base(base_dir), chosen)
    if not dry_run:
        _recover_pending(run_dir, force=force)
    blobs_dir = os.path.join(run_dir, "blobs")
    result = {
        "run": chosen,
        "restored": 0,
        "would_restore": 0,
        "changed_since": 0,
        "missing": 0,
        "verify_failed": 0,
        "errors": 0,
    }

    # Linha rasgada (queda no meio do append) é pulada; as demais valem.
    entries = ler_eventos(os.path.join(run_dir, "journal.jsonl"))

    def report(status: str, path: str) -> None:
        if on_file:
            on_file(status, path)

    for entry in reversed(entries):
        path = entry["path"]
        # Renomeação só de marcador: o arquivo mora no nome novo; as
        # tags restauram lá e o nome antigo volta no fim (sidecars
        # junto), sem sobrescrever quem ocupou o caminho antigo.
        renamed_to = str(entry.get("renamed_to") or "")
        caminho_atual = (
            renamed_to if renamed_to and os.path.isfile(renamed_to) else path
        )
        try:
            current = read_head(caminho_atual)
            if current is None:
                result["missing"] += 1
                report("missing", path)
                continue
            # Rodapé só vale p/ MP3: em FLAC/flac-id3 o campo (mesmo
            # presente num diário intermediário) é ignorado -- comparar
            # b"" com o None lido marcaria o arquivo como alterado e a
            # reescrita poderia truncar áudio começando com "TAG".
            _eh_mp3 = entry.get("kind") == "mp3"
            rodape_antes = (
                _unb64(entry["rodape"])
                if _eh_mp3 and entry.get("rodape") is not None
                else None
            )
            rodape_depois = (
                _unb64(entry["after_rodape"])
                if _eh_mp3 and entry.get("after_rodape") is not None
                else None
            )
            ja_como_antes = current.digest == entry["before_hash"] and (
                rodape_antes is None or current.rodape == rodape_antes
            )
            # Já como antes = tentativa anterior restaurou as tags e
            # parou no nome/referências: retomar não é "alterado
            # depois", é completar o undo.
            if (
                not ja_como_antes
                and (
                    current.digest != entry["after_hash"]
                    or (rodape_depois is not None and current.rodape != rodape_depois)
                )
                and not force
            ):
                result["changed_since"] += 1
                report("changed_since", path)
                continue
            pares = [
                (str(destino), str(origem))
                for origem, destino in entry.get("renamed_sidecars") or []
                if os.path.isfile(str(destino))
            ]
            referencias = entry.get("renamed_references") or []
            plano_refs: list = []
            motivo_refs = ""
            if renamed_to and referencias:
                from qobuz_dl.playlists.playlist_links import (
                    planejar_atualizacao_referencias,
                )

                plano_refs, motivo_refs = planejar_atualizacao_referencias(
                    renamed_to, path, arquivos=referencias
                )
            if (
                ja_como_antes
                and caminho_atual == path
                and not pares
                and not plano_refs
                and not motivo_refs
            ):
                continue  # já está como antes
            # Destinos conferidos ANTES de restaurar tags: nome antigo
            # ocupado recusa sem tocar em nada, e liberar o caminho
            # faz a próxima tentativa completar (nada de reversão
            # parcial que a própria validação rejeita depois).
            conflito = (caminho_atual != path and os.path.lexists(path)) or any(
                os.path.lexists(origem) for _destino, origem in pares
            )
            if conflito or motivo_refs:
                if motivo_refs:
                    logger.warning("Undo de %s recusado: %s", path, motivo_refs)
                result["errors"] += 1
                report("error", path)
                continue
            if dry_run:
                result["would_restore"] += 1
                report("would_restore", path)
                continue
            if not ja_como_antes:
                _write_with_new_head(
                    caminho_atual,
                    _rebuild_head(entry, blobs_dir),
                    len(current.data),
                    rodape_antes,
                )
                try:
                    os.utime(caminho_atual, ns=(entry["atime_ns"], entry["mtime_ns"]))
                except OSError:
                    logger.debug(
                        "Não restaurou as datas de %s", caminho_atual, exc_info=True
                    )
                restored = read_head(caminho_atual)
                if (
                    restored is None
                    or restored.digest != entry["before_hash"]
                    or (rodape_antes is not None and restored.rodape != rodape_antes)
                ):
                    result["verify_failed"] += 1
                    report("verify_failed", path)
                    continue
            # Devolve nome antigo + sidecars (destinos já conferidos
            # acima) e reaponta as referências de playlist. Falha nas
            # referências desfaz o movimento: tags já restauradas no
            # nome novo retomam na próxima tentativa (ja_como_antes).
            movidos: list[tuple[str, str]] = []
            try:
                for destino, origem in pares:
                    os.rename(destino, origem)
                    movidos.append((origem, destino))
                if caminho_atual != path:
                    os.rename(caminho_atual, path)
                    movidos.append((path, caminho_atual))
            except OSError:
                for origem, destino in reversed(movidos):
                    try:
                        os.rename(origem, destino)
                    except OSError:
                        logger.debug(
                            "Não desfez movimento de %s", origem, exc_info=True
                        )
                raise
            if plano_refs:
                from qobuz_dl.playlists.playlist_links import (
                    aplicar_plano_referencias,
                    trava_referencias_playlist,
                )

                with trava_referencias_playlist():
                    motivo_aplicar = aplicar_plano_referencias(plano_refs)
                if motivo_aplicar:
                    logger.warning("Undo de %s recusado: %s", path, motivo_aplicar)
                    for origem, destino in reversed(movidos):
                        try:
                            os.rename(origem, destino)
                        except OSError:
                            logger.debug(
                                "Não desfez movimento de %s",
                                origem,
                                exc_info=True,
                            )
                    result["errors"] += 1
                    report("error", path)
                    continue
            result["restored"] += 1
            report("restored", path)
        except Exception as exc:  # noqa: BLE001 -- um arquivo ruim não para os outros
            logger.debug("Falha ao restaurar %s: %s", path, exc, exc_info=True)
            result["errors"] += 1
            report("error", path)
    return result
