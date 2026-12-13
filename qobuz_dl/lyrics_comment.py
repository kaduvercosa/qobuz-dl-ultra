"""Shim de compatibilidade: linha de origem da letra no COMMENT.

A implementação vive no pacote `ultra-core` (núcleo compartilhado com o
tidal-dl-ultra, Fase 1). Este módulo reexporta tudo do módulo do núcleo
— inclusive os objetos de estado (cooldowns e orçamento do HTTP
resiliente são os mesmos que o núcleo usa por dentro) — e propaga
atribuições para lá, para mocks e ajustes via nome antigo continuarem
valendo. Remover numa versão futura, quando os imports apontarem direto
para `ultra_core`.
"""

from __future__ import annotations

import sys as _sys
import types as _types
from typing import Any

from ultra_core.letras import comentario as _nucleo
from ultra_core.letras.comentario import (
    PREFIX as PREFIX,
    _SEPARATOR as _SEPARATOR,
    _SPLIT_RE as _SPLIT_RE,
    _SOURCE_RE as _SOURCE_RE,
    build_line as build_line,
    source_from_comment as source_from_comment,
    extract_flac_lines as extract_flac_lines,
    split_segments as split_segments,
    separator_of as separator_of,
    extract_mp3_segments as extract_mp3_segments,
    merge_flac as merge_flac,
    merge_mp3 as merge_mp3,
)

# Nomes privados e módulos importados que o `import *` não traz, mas que
# código e testes acessam via este módulo (ex.: `resilient_http.time`).
globals().update(
    {nome: valor for nome, valor in vars(_nucleo).items() if not nome.startswith("__")}
)


class _ModuloShim(_types.ModuleType):
    """Propaga atribuições ao módulo do núcleo (ex.: mocks em testes)."""

    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if hasattr(_nucleo, nome):
            setattr(_nucleo, nome, valor)


_sys.modules[__name__].__class__ = _ModuloShim
