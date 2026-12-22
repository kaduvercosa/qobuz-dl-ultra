"""Shim de compatibilidade: sentinela ``.streamrip.json`` por álbum.

A implementação vive no pacote `ultra-core` (núcleo compartilhado com o
tidal-dl-ultra, Fase 3): ``ultra_core.biblioteca.sentinela``, com o
payload único -- ``tracks[].success`` REAL (nunca o ``true`` inventado
que este programa gravava) + ``path``, e ``quality`` unificada
(``format``/``bit_depth``/``sampling_rate``/``tier`` opcionais). A
leitura aceita os payloads antigos dos dois programas (e os sem
``source``, do libsync/streamrip), já normalizados. Aqui só ficam as
reexportações dos nomes históricos. Remover este shim numa versão
futura, quando os imports apontarem direto para ``ultra_core``.
"""

from __future__ import annotations

import logging
import os
import sys as _sys
import types as _types
from typing import Any

from ultra_core.biblioteca import sentinela as _nucleo
from ultra_core.biblioteca.sentinela import (
    AUDIO_EXTENSIONS as AUDIO_EXTENSIONS,
)
from ultra_core.biblioteca.sentinela import (
    CAMPOS_QUALIDADE as CAMPOS_QUALIDADE,
)
from ultra_core.biblioteca.sentinela import (
    SENTINEL_FILENAME as SENTINEL_FILENAME,
)
from ultra_core.biblioteca.sentinela import (
    SUPPORTED_SOURCES as SUPPORTED_SOURCES,
)
from ultra_core.biblioteca.sentinela import (
    SentinelRecord as SentinelRecord,
)
from ultra_core.biblioteca.sentinela import (
    SentinelValidationError as SentinelValidationError,
)
from ultra_core.biblioteca.sentinela import (
    _inside as _inside,
)
from ultra_core.biblioteca.sentinela import (
    _positive_int as _positive_int,
)
from ultra_core.biblioteca.sentinela import (
    build_payload as build_payload,
)
from ultra_core.biblioteca.sentinela import (
    count_audio_files as count_audio_files,
)
from ultra_core.biblioteca.sentinela import (
    discover_sentinels as discover_sentinels,
)
from ultra_core.biblioteca.sentinela import (
    extrair_qualidade as extrair_qualidade,
)
from ultra_core.biblioteca.sentinela import (
    has_sentinel as has_sentinel,
)
from ultra_core.biblioteca.sentinela import (
    montar_qualidade as montar_qualidade,
)
from ultra_core.biblioteca.sentinela import (
    normalizar_payload as normalizar_payload,
)
from ultra_core.biblioteca.sentinela import (
    read_sentinel as read_sentinel,
)
from ultra_core.biblioteca.sentinela import (
    remove_sentinel as remove_sentinel,
)
from ultra_core.biblioteca.sentinela import (
    sentinel_downloaded_at as sentinel_downloaded_at,
)
from ultra_core.biblioteca.sentinela import (
    sentinel_identity as sentinel_identity,
)
from ultra_core.biblioteca.sentinela import (
    utc_now_iso as utc_now_iso,
)
from ultra_core.biblioteca.sentinela import (
    validate_folder as validate_folder,
)
from ultra_core.biblioteca.sentinela import (
    write_sentinel as _write_sentinel_nucleo,
)

# Log no nome histórico do módulo (filtros/caplog existentes).
logger = logging.getLogger(__name__)
_nucleo.logger = logger


class _ModuloShim(_types.ModuleType):
    """Propaga atribuições ao módulo do núcleo (ex.: mocks em testes)."""

    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if hasattr(_nucleo, nome):
            setattr(_nucleo, nome, valor)


_sys.modules[__name__].__class__ = _ModuloShim

__all__ = [
    "AUDIO_EXTENSIONS",
    "CAMPOS_QUALIDADE",
    "SENTINEL_FILENAME",
    "SUPPORTED_SOURCES",
    "SentinelRecord",
    "SentinelValidationError",
    "build_payload",
    "count_audio_files",
    "discover_sentinels",
    "extrair_qualidade",
    "has_sentinel",
    "logger",
    "montar_qualidade",
    "normalizar_payload",
    "read_sentinel",
    "remove_sentinel",
    "sentinel_downloaded_at",
    "sentinel_identity",
    "utc_now_iso",
    "validate_folder",
    "write_sentinel",
]


def write_sentinel(folder: str | os.PathLike, payload: dict) -> bool:
    """Grava a sentinela só em pasta existente (best-effort).

    O ``atomic_write_json`` do ultra-core 0.9.3 cria as pastas pai; sem
    esta guarda, gravar numa pasta inexistente criaria uma pasta vazia só
    com a sentinela, marcando um álbum como baixado sem nenhuma música.
    """
    if not os.path.isdir(folder):
        return False
    return _write_sentinel_nucleo(folder, payload)
