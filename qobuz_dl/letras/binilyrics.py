"""Shim de compatibilidade: parser TTML do BiniLyrics.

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

from ultra_core.letras import binilyrics as _nucleo
from ultra_core.letras.binilyrics import (
    API_URL as API_URL,
    SOURCE_LABEL as SOURCE_LABEL,
    DURATION_TOLERANCE_S as DURATION_TOLERANCE_S,
    MAX_TTML_BYTES as MAX_TTML_BYTES,
    NS_ITUNES as NS_ITUNES,
    NS_TTM as NS_TTM,
    NS_XML as NS_XML,
    _TIMING_RANK as _TIMING_RANK,
    TTMLSpan as TTMLSpan,
    TTMLLine as TTMLLine,
    TTMLDocument as TTMLDocument,
    _UNIT_MS as _UNIT_MS,
    parse_time as parse_time,
    format_timestamp as format_timestamp,
    _word_tag as _word_tag,
    _normalize as _normalize,
    _VERSION_PATTERNS as _VERSION_PATTERNS,
    _title_parts as _title_parts,
    _artist_set as _artist_set,
    _timing_rank as _timing_rank,
    select_candidate as select_candidate,
    _local as _local,
    _attr as _attr,
    _collapse as _collapse,
    _PAPEIS_FORA_DA_LETRA as _PAPEIS_FORA_DA_LETRA,
    _fora_da_letra as _fora_da_letra,
    _texto_visivel as _texto_visivel,
    _verdadeiro as _verdadeiro,
    _collect_spans as _collect_spans,
    parse_ttml as parse_ttml,
    _timed_lines as _timed_lines,
    to_plain as to_plain,
    to_line_lrc as to_line_lrc,
    to_word_lrc as to_word_lrc,
    pick_translation_lang as pick_translation_lang,
    translation_is_automatic as translation_is_automatic,
    translation_lrc as translation_lrc,
    translation_plain as translation_plain,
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
