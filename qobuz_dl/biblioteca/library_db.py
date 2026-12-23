"""Shim de compatibilidade: catálogo local (``library.db``).

A implementação vive no pacote `ultra-core` (núcleo compartilhado com o
tidal-dl-ultra, Fase 3): ``ultra_core.biblioteca.catalogo``, com o
schema único v6 (base no v5 daqui; banco v5 abre/migra sem perda e o
programa antigo continua abrindo o banco migrado). Aqui só fica a
subclasse fina que injeta o vocabulário Qobuz (``biblioteca.VOCABULARIO``:
``source="qobuz"`` como padrão quando quem chama omite) e as
reexportações dos nomes históricos. Remover este shim numa versão
futura, quando os imports apontarem direto para ``ultra_core``.
"""

from __future__ import annotations

import logging
import os
import sys as _sys
import types as _types
from typing import Any, Optional

from ultra_core.biblioteca import catalogo as _nucleo
from ultra_core.biblioteca.catalogo import (
    _ALBUM_COLUMNS as _ALBUM_COLUMNS,
)
from ultra_core.biblioteca.catalogo import (
    IN_FLIGHT_STATUSES as IN_FLIGHT_STATUSES,
)
from ultra_core.biblioteca.catalogo import (
    SCHEMA_VERSION as SCHEMA_VERSION,
)
from ultra_core.biblioteca.catalogo import (
    STATUS_COMPLETE as STATUS_COMPLETE,
)
from ultra_core.biblioteca.catalogo import (
    STATUS_DOWNLOADING as STATUS_DOWNLOADING,
)
from ultra_core.biblioteca.catalogo import (
    STATUS_FAILED as STATUS_FAILED,
)
from ultra_core.biblioteca.catalogo import (
    STATUS_INCOMPLETE as STATUS_INCOMPLETE,
)
from ultra_core.biblioteca.catalogo import (
    STATUS_NOT_DOWNLOADED as STATUS_NOT_DOWNLOADED,
)
from ultra_core.biblioteca.catalogo import (
    STATUS_QUEUED as STATUS_QUEUED,
)
from ultra_core.biblioteca.catalogo import (
    AlbumNotFoundError as AlbumNotFoundError,
)
from ultra_core.biblioteca.catalogo import (
    _now as _now,
)
from ultra_core.biblioteca.catalogo import (
    _release_is_after_cutoff as _release_is_after_cutoff,
)

from qobuz_dl.biblioteca import VOCABULARIO

# Log no nome histórico do módulo (filtros/caplog existentes), não no do
# núcleo: o núcleo passa a logar como ``qobuz_dl.library_db`` neste
# programa.
logger = logging.getLogger(__name__)
_nucleo.logger = logger


class LibraryDB(_nucleo.LibraryDB):
    """Catálogo com o vocabulário Qobuz por padrão.

    ``LibraryDB(caminho)`` continua funcionando como antes; o
    ``source`` padrão das operações que o omitem é ``"qobuz"``.
    """

    def __init__(
        self,
        path: str | os.PathLike,
        vocabulario: Any = None,
        *,
        usar_wal: Optional[bool] = None,
    ) -> None:
        super().__init__(
            path,
            VOCABULARIO if vocabulario is None else vocabulario,
            usar_wal=usar_wal,
        )

    # -- lote (ponte local) ---------------------------------------------
    # O núcleo publicado (0.9.4) só tem operações de um álbum por vez,
    # cada uma abrindo conexão curta e commitando: sincronizar
    # favoritos fazia 2 conexões por álbum e listar faltantes carregava
    # a tabela inteira para filtrar em Python. Os métodos abaixo fazem
    # o lote numa conexão/transação só, com a MESMA semântica do
    # núcleo (upsert estreito: campo None/vazio nunca apaga o gravado;
    # status/pasta/downloaded_at de álbum existente intocados). Quando
    # o núcleo ganhar API de lote, esta ponte sai sem mudar chamador.

    def _fonte_lote(self, source: Optional[str]) -> str:
        fonte = getattr(self, "_fonte", None)
        if callable(fonte):
            return str(fonte(source))
        return str(source or VOCABULARIO.source)

    def get_albums_por_ids(
        self,
        source: Optional[str],
        ids: Any,
        *,
        include_removed: bool = True,
    ) -> list[dict]:
        """Álbuns destes IDs (``IN`` em blocos), ordem artista/título."""
        lista = [str(i) for i in dict.fromkeys(ids or [])]
        if not lista:
            return []
        fonte = self._fonte_lote(source)
        achados: list[dict] = []
        with self._conn() as conn:
            for inicio in range(0, len(lista), 400):
                parte = lista[inicio : inicio + 400]
                sql = (
                    "SELECT * FROM albums WHERE source=? "
                    f"AND source_album_id IN ({','.join('?' * len(parte))})"
                )
                if not include_removed:
                    sql += " AND removed_from_service=0"
                achados.extend(dict(r) for r in conn.execute(sql, [fonte, *parte]))
        achados.sort(
            key=lambda a: (
                str(a.get("artist") or "").casefold(),
                str(a.get("title") or "").casefold(),
            )
        )
        return achados

    def get_albums_filtrados(
        self,
        source: Optional[str] = None,
        *,
        status: Optional[str] = None,
        status_diferente: Optional[str] = None,
        include_removed: bool = True,
        limit: Optional[int] = None,
        vistos_desde: Optional[str] = None,
    ) -> list[dict]:
        """Álbuns com filtro/limite no SQL, sem carregar a tabela toda."""
        sql = "SELECT * FROM albums WHERE 1=1"
        args: list[Any] = []
        if source:
            sql += " AND source=?"
            args.append(source)
        if status:
            sql += " AND download_status=?"
            args.append(status)
        if status_diferente:
            sql += " AND download_status<>?"
            args.append(status_diferente)
        if not include_removed:
            sql += " AND removed_from_service=0"
        if vistos_desde:
            sql += " AND last_seen_at>=?"
            args.append(vistos_desde)
        sql += " ORDER BY artist COLLATE NOCASE, title COLLATE NOCASE"
        if limit is not None:
            sql += " LIMIT ?"
            args.append(int(limit))
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(sql, args)]

    def upsert_albums_lote(self, source: Optional[str], itens: Any) -> list[int]:
        """``upsert_album`` de vários álbuns numa conexão/transação só.

        ``itens``: dicts com ``source_album_id``/``title``/``artist`` e
        os campos extras do catálogo. Devolve os IDs locais na ordem.
        """
        fonte = self._fonte_lote(source)
        lista = list(itens or [])
        if not lista:
            return []
        agora = _now()
        ids: list[int] = []
        with self._conn() as conn:
            existentes: dict[str, int] = {}
            chaves = [str(i["source_album_id"]) for i in lista]
            for inicio in range(0, len(chaves), 400):
                parte = chaves[inicio : inicio + 400]
                for linha in conn.execute(
                    "SELECT id, source_album_id FROM albums WHERE source=? "
                    f"AND source_album_id IN ({','.join('?' * len(parte))})",
                    [fonte, *parte],
                ):
                    existentes[str(linha["source_album_id"])] = int(linha["id"])
            for item in lista:
                album_id = str(item["source_album_id"])
                titulo = item.get("title") or ""
                artista = item.get("artist") or ""
                extras = {
                    k: v
                    for k, v in item.items()
                    if k in _ALBUM_COLUMNS
                    and k not in ("title", "artist")
                    and v is not None
                }
                if album_id not in existentes:
                    colunas = [
                        "source",
                        "source_album_id",
                        "title",
                        "artist",
                        "first_seen_at",
                        "last_seen_at",
                        "added_to_library_at",
                        *extras,
                    ]
                    valores = [
                        fonte,
                        album_id,
                        titulo,
                        artista,
                        agora,
                        agora,
                        item.get("added_to_library_at") or agora,
                        *extras.values(),
                    ]
                    marcas = ",".join("?" * len(colunas))
                    cursor = conn.execute(
                        f"INSERT INTO albums ({','.join(colunas)}) VALUES ({marcas})",
                        valores,
                    )
                    existentes[album_id] = int(cursor.lastrowid or 0)
                else:
                    sets = ["last_seen_at=?", "removed_from_service=0"]
                    valores = [agora]
                    if titulo:
                        sets.append("title=?")
                        valores.append(titulo)
                    if artista:
                        sets.append("artist=?")
                        valores.append(artista)
                    for chave, valor in extras.items():
                        sets.append(f"{chave}=?")
                        valores.append(valor)
                    valores.append(existentes[album_id])
                    conn.execute(
                        f"UPDATE albums SET {', '.join(sets)} WHERE id=?",
                        valores,
                    )
                ids.append(existentes[album_id])
        return ids

    def update_status_lote(self, ids: Any, status: str) -> int:
        """``update_status`` de vários álbuns numa conexão/transação só."""
        lista = [int(i) for i in ids or []]
        if not lista:
            return 0
        with self._conn() as conn:
            conn.executemany(
                "UPDATE albums SET download_status=? WHERE id=?",
                [(status, album_id) for album_id in lista],
            )
        return len(lista)


class _ModuloShim(_types.ModuleType):
    """Propaga atribuições ao módulo do núcleo (ex.: mocks em testes)."""

    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if nome not in {"LibraryDB", "VOCABULARIO"} and hasattr(_nucleo, nome):
            setattr(_nucleo, nome, valor)


_sys.modules[__name__].__class__ = _ModuloShim

__all__ = [
    "IN_FLIGHT_STATUSES",
    "SCHEMA_VERSION",
    "STATUS_COMPLETE",
    "STATUS_DOWNLOADING",
    "STATUS_FAILED",
    "STATUS_INCOMPLETE",
    "STATUS_NOT_DOWNLOADED",
    "STATUS_QUEUED",
    "AlbumNotFoundError",
    "LibraryDB",
    "VOCABULARIO",
    "logger",
]
