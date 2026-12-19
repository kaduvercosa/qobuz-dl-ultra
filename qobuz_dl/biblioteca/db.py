"""Shim/wrapper de compatibilidade: banco de dedup (``qobuz_dl.db``).

A implementação vive no pacote `ultra-core` (núcleo compartilhado com o
tidal-dl-ultra, Fase 3): ``ultra_core.biblioteca.dedup``, com o esquema
único (união dos dois programas, PK ``(id, media_type, quality)``;
``bit_depth`` INTEGER e ``sampling_rate`` REAL) e migração sem perda
dos formatos antigos (backup ``.bak`` antes, como aqui já era). Só
``sqlite3`` da stdlib -- o ``aiosqlite`` saiu deste caminho (o núcleo
roda a consulta/gravação em thread). Atenção: depois da migração, o
``db.py`` ANTIGO não deve voltar a escrever neste banco (o
``ON CONFLICT(id, quality)`` dele não casa com a PK tripla).

Aqui ficam os wrappers com os padrões históricos deste programa
(qualidade 27, ``FLAC``, vocabulário Qobuz -- inclusive a qualidade
legada 27 ao migrar o banco v1 só com ``id``) e as reexportações.
Remover numa versão futura, quando os imports apontarem direto para
``ultra_core``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import sqlite3
import sys as _sys
import types as _types
from typing import Any

from ultra_core.biblioteca import dedup as _nucleo
from ultra_core.biblioteca.dedup import (
    DEDUP_SCHEMA_VERSION as DEDUP_SCHEMA_VERSION,
)
from ultra_core.biblioteca.dedup import (
    _nome_curto_do_caminho as _nome_curto_do_caminho,
)
from ultra_core.biblioteca.dedup import (
    a_is_downloaded as a_is_downloaded,
)
from ultra_core.biblioteca.dedup import (
    a_mark_downloaded as a_mark_downloaded,
)
from ultra_core.biblioteca.dedup import (
    caminho_dedup as caminho_dedup,
)
from ultra_core.biblioteca.dedup import (
    get_record as get_record,
)
from ultra_core.biblioteca.dedup import (
    is_downloaded as is_downloaded,
)
from ultra_core.biblioteca.dedup import (
    mark_downloaded as mark_downloaded,
)
from ultra_core.biblioteca.dedup import (
    purge as purge,
)
from ultra_core.biblioteca.dedup import (
    remove_record as remove_record,
)

from qobuz_dl.biblioteca import VOCABULARIO
from qobuz_dl.color import OFF, RED

# Log no nome histórico do módulo (filtros/caplog existentes): o aviso
# de registro obsoleto continua saindo como ``qobuz_dl.db``.
logger = logging.getLogger(__name__)
_nucleo.logger = logger

SQLITE_TIMEOUT_SECONDS = 30


def _deduplicar_banco_v1(db_path: str) -> None:
    """Banco v1 malformado (só ``id``, sem PK) pode ter IDs repetidos.

    O ``db.py`` antigo deduplicava na migração (``SELECT DISTINCT``); o
    núcleo copia as linhas como estão e a PK nova rejeitaria as
    repetidas. Mantém a primeira ocorrência de cada ID, como antes.
    """
    if not os.path.isfile(db_path):
        return
    with contextlib.closing(
        sqlite3.connect(db_path, timeout=SQLITE_TIMEOUT_SECONDS)
    ) as conn:
        colunas = [info[1] for info in conn.execute("PRAGMA table_info(downloads)")]
        if colunas != ["id"]:
            return
        with conn:
            conn.execute(
                "DELETE FROM downloads WHERE rowid NOT IN "
                "(SELECT MIN(rowid) FROM downloads GROUP BY id)"
            )


def create_db(db_path: Any) -> Any:
    """Cria o banco de dedup ou migra o antigo p/ o esquema único.

    Devolve o próprio caminho, como antes. A corrida entre processos
    criando a tabela ao mesmo tempo continua absorvida: se o núcleo
    esbarrar num ``table downloads already exists``, tenta de novo (a
    segunda passada só confere o esquema já criado pelo outro).
    """
    caminho = os.fspath(db_path)
    _deduplicar_banco_v1(caminho)
    try:
        return _nucleo.init_db(caminho, VOCABULARIO)
    except sqlite3.OperationalError as exc:
        if "already exists" not in str(exc):
            raise
        return _nucleo.init_db(caminho, VOCABULARIO)


# Nome do núcleo para a mesma operação.
init_db = create_db


async def handle_download_id(
    db_path: Any,
    item_id: Any,
    add_id: bool = False,
    media_type: str = "album",
    quality: Any = 27,
    file_format: Any = "FLAC",
    quality_met: Any = 0,
    bit_depth: Any = None,
    sampling_rate: Any = None,
    saved_path: Any = "",
    status: str = "downloaded",
    url: Any = "",
    release_date: Any = "",
    artist: Any = "",
    album: Any = "",
) -> Any:
    """Consulta (``add_id=False``) ou grava (``add_id=True``) um download.

    Mesma assinatura e padrões de antes; a mecânica é a do núcleo
    (consulta de qualidade EXATA com conferência do caminho -- registro
    cujo arquivo/pasta sumiu é removido e devolve None). Erro de banco
    ao gravar continua só logado, sem derrubar o download.
    """
    if not db_path:
        return None
    try:
        return await _nucleo.handle_download_id(
            db_path,
            item_id,
            add_id=add_id,
            media_type=media_type,
            quality=quality,
            file_format=file_format,
            quality_met=quality_met,
            bit_depth=bit_depth,
            sampling_rate=sampling_rate,
            saved_path=saved_path,
            status=status,
            url=url,
            release_date=release_date,
            artist=artist,
            album=album,
            vocabulario=VOCABULARIO,
        )
    except sqlite3.Error as exc:
        if not add_id:
            raise
        logger.error(f"{RED}Unexpected DB error: {exc}{OFF}")
        return None


def get_stats(db_path: Any) -> dict[str, Any]:
    """Estatísticas do banco p/ o comando ``stats`` (chaves de antes).

    Sem banco configurado devolve ``{}``, como antes; o núcleo devolve
    ainda as chaves do tidal (``by_type``/``by_format``/``by_year``/
    ``latest``), ignoradas aqui.
    """
    if not db_path:
        return {}
    return _nucleo.get_stats(os.fspath(db_path))


class _ModuloShim(_types.ModuleType):
    """Propaga atribuições ao módulo do núcleo (ex.: mocks em testes)."""

    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if nome not in {
            "VOCABULARIO",
            "create_db",
            "get_stats",
            "handle_download_id",
            "init_db",
        } and hasattr(_nucleo, nome):
            setattr(_nucleo, nome, valor)


_sys.modules[__name__].__class__ = _ModuloShim

__all__ = [
    "DEDUP_SCHEMA_VERSION",
    "SQLITE_TIMEOUT_SECONDS",
    "VOCABULARIO",
    "a_is_downloaded",
    "a_mark_downloaded",
    "asyncio",
    "caminho_dedup",
    "create_db",
    "get_record",
    "get_stats",
    "handle_download_id",
    "init_db",
    "is_downloaded",
    "logger",
    "mark_downloaded",
    "purge",
    "remove_record",
    "sqlite3",
]
