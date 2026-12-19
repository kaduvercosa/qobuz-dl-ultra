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
