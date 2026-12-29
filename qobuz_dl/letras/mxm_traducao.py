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
    _CHECAGENS as _CHECAGENS,
)
from ultra_core.letras.mxm_traducao import (
    _LATIN as _LATIN,
)
from ultra_core.letras.mxm_traducao import (
    _LRC_TAG_RE as _LRC_TAG_RE,
)
from ultra_core.letras.mxm_traducao import (
    _SCRIPTS as _SCRIPTS,
)
from ultra_core.letras.mxm_traducao import (
    _STOPWORDS as _STOPWORDS,
)
from ultra_core.letras.mxm_traducao import (
    _TOKEN_RE as _TOKEN_RE,
)
from ultra_core.letras.mxm_traducao import (
    MARGEM_IDIOMA as MARGEM_IDIOMA,
)
from ultra_core.letras.mxm_traducao import (
    MAX_IGUAIS as MAX_IGUAIS,
)
from ultra_core.letras.mxm_traducao import (
    MAX_SOBRAS as MAX_SOBRAS,
)
from ultra_core.letras.mxm_traducao import (
    MIN_COBERTURA as MIN_COBERTURA,
)
from ultra_core.letras.mxm_traducao import (
    MIN_EVIDENCIA_IDIOMA as MIN_EVIDENCIA_IDIOMA,
)
from ultra_core.letras.mxm_traducao import (
    MIN_EVIDENCIA_ORIGINAL as MIN_EVIDENCIA_ORIGINAL,
)
from ultra_core.letras.mxm_traducao import (
    MIN_SCRIPT as MIN_SCRIPT,
)
from ultra_core.letras.mxm_traducao import (
    PAUSE_SYMBOL as PAUSE_SYMBOL,
)
from ultra_core.letras.mxm_traducao import (
    RAZAO_TAMANHO as RAZAO_TAMANHO,
)
from ultra_core.letras.mxm_traducao import (
    RAZAO_TAMANHO_CJK as RAZAO_TAMANHO_CJK,
)
from ultra_core.letras.mxm_traducao import (
    Linha as Linha,
)
from ultra_core.letras.mxm_traducao import (
    Par as Par,
)
from ultra_core.letras.mxm_traducao import (
    Veredito as Veredito,
)
from ultra_core.letras.mxm_traducao import (
    _aprovar as _aprovar,
)
from ultra_core.letras.mxm_traducao import (
    _as_fraction as _as_fraction,
)
from ultra_core.letras.mxm_traducao import (
    _ck_alfabeto as _ck_alfabeto,
)
from ultra_core.letras.mxm_traducao import (
    _ck_cobertura as _ck_cobertura,
)
from ultra_core.letras.mxm_traducao import (
    _ck_copia as _ck_copia,
)
from ultra_core.letras.mxm_traducao import (
    _ck_idioma as _ck_idioma,
)
from ultra_core.letras.mxm_traducao import (
    _ck_tamanho as _ck_tamanho,
)
from ultra_core.letras.mxm_traducao import (
    _ck_versao as _ck_versao,
)
from ultra_core.letras.mxm_traducao import (
    _Ctx as _Ctx,
)
from ultra_core.letras.mxm_traducao import (
    _is_cjk as _is_cjk,
)
from ultra_core.letras.mxm_traducao import (
    _ja_no_idioma as _ja_no_idioma,
)
from ultra_core.letras.mxm_traducao import (
    _linhas_da_letra as _linhas_da_letra,
)
from ultra_core.letras.mxm_traducao import (
    _mapa_de as _mapa_de,
)
from ultra_core.letras.mxm_traducao import (
    _par_do_item as _par_do_item,
)
from ultra_core.letras.mxm_traducao import (
    _preparar as _preparar,
)
from ultra_core.letras.mxm_traducao import (
    _primeiro as _primeiro,
)
from ultra_core.letras.mxm_traducao import (
    _recusa as _recusa,
)
from ultra_core.letras.mxm_traducao import (
    _tokens as _tokens,
)
from ultra_core.letras.mxm_traducao import (
    detect_language as detect_language,
)
from ultra_core.letras.mxm_traducao import (
    is_vocable_only as is_vocable_only,
)
from ultra_core.letras.mxm_traducao import (
    lang_base as lang_base,
)
from ultra_core.letras.mxm_traducao import (
    normalize_line as normalize_line,
)
from ultra_core.letras.mxm_traducao import (
    parse_lrc as parse_lrc,
)
from ultra_core.letras.mxm_traducao import (
    parse_translation_list as parse_translation_list,
)
from ultra_core.letras.mxm_traducao import (
    script_share as script_share,
)
from ultra_core.letras.mxm_traducao import (
    status_allows as status_allows,
)
from ultra_core.letras.mxm_traducao import (
    status_entries as status_entries,
)
from ultra_core.letras.mxm_traducao import (
    verify as verify,
)

# Nomes privados e módulos importados que o `import *` não traz, mas que
# código e testes acessam via este módulo (ex.: `resilient_http.time`).
# Sem import explícito de `_VOCABLE_RE`: o ultra-core 0.10.8 trocou a regex
# por segmentação linear (`_VOCABLE_SYLLABLES`/`_token_vocable`); o update
# abaixo reexporta o que a versão instalada tiver, antiga ou nova.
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
