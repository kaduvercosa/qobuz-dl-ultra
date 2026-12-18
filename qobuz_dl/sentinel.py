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
import sys as _sys
import types as _types
from typing import Any

from ultra_core.biblioteca import sentinela as _nucleo
from ultra_core.biblioteca.sentinela import (
    AUDIO_EXTENSIONS as AUDIO_EXTENSIONS,
    CAMPOS_QUALIDADE as CAMPOS_QUALIDADE,
    SENTINEL_FILENAME as SENTINEL_FILENAME,
    SUPPORTED_SOURCES as SUPPORTED_SOURCES,
    SentinelRecord as SentinelRecord,
    SentinelValidationError as SentinelValidationError,
    _inside as _inside,
    _positive_int as _positive_int,
    build_payload as build_payload,
    count_audio_files as count_audio_files,
    discover_sentinels as discover_sentinels,
    extrair_qualidade as extrair_qualidade,
    has_sentinel as has_sentinel,
    montar_qualidade as montar_qualidade,
    normalizar_payload as normalizar_payload,
    read_sentinel as read_sentinel,
    remove_sentinel as remove_sentinel,
    sentinel_downloaded_at as sentinel_downloaded_at,
    sentinel_identity as sentinel_identity,
    utc_now_iso as utc_now_iso,
    validate_folder as validate_folder,
    write_sentinel as write_sentinel,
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
