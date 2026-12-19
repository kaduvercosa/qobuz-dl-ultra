"""Shim de compatibilidade: verificação de tradução do Musixmatch.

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

from ultra_core.letras import mxm_traducao as _nucleo
from ultra_core.letras.mxm_traducao import (
    PAUSE_SYMBOL as PAUSE_SYMBOL,
    MIN_COBERTURA as MIN_COBERTURA,
    MAX_IGUAIS as MAX_IGUAIS,
    MAX_SOBRAS as MAX_SOBRAS,
    RAZAO_TAMANHO as RAZAO_TAMANHO,
    RAZAO_TAMANHO_CJK as RAZAO_TAMANHO_CJK,
    MIN_EVIDENCIA_IDIOMA as MIN_EVIDENCIA_IDIOMA,
    MARGEM_IDIOMA as MARGEM_IDIOMA,
    MIN_EVIDENCIA_ORIGINAL as MIN_EVIDENCIA_ORIGINAL,
    _LRC_TAG_RE as _LRC_TAG_RE,
    _TOKEN_RE as _TOKEN_RE,
    _VOCABLE_RE as _VOCABLE_RE,
    _STOPWORDS as _STOPWORDS,
    _LATIN as _LATIN,
    _SCRIPTS as _SCRIPTS,
    MIN_SCRIPT as MIN_SCRIPT,
    lang_base as lang_base,
    normalize_line as normalize_line,
    is_vocable_only as is_vocable_only,
    _tokens as _tokens,
    detect_language as detect_language,
    _is_cjk as _is_cjk,
    script_share as script_share,
    Par as Par,
    status_entries as status_entries,
    _as_fraction as _as_fraction,
    status_allows as status_allows,
    _primeiro as _primeiro,
    _par_do_item as _par_do_item,
    parse_translation_list as parse_translation_list,
    Linha as Linha,
    parse_lrc as parse_lrc,
    Veredito as Veredito,
    _recusa as _recusa,
    _Ctx as _Ctx,
    _linhas_da_letra as _linhas_da_letra,
    _ja_no_idioma as _ja_no_idioma,
    _mapa_de as _mapa_de,
    _preparar as _preparar,
    _ck_cobertura as _ck_cobertura,
    _ck_versao as _ck_versao,
    _ck_copia as _ck_copia,
    _ck_tamanho as _ck_tamanho,
    _ck_alfabeto as _ck_alfabeto,
    _ck_idioma as _ck_idioma,
    _CHECAGENS as _CHECAGENS,
    _aprovar as _aprovar,
    verify as verify,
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
