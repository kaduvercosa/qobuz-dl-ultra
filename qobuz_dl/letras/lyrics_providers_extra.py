"""Shim de compatibilidade: provedores extras de letras.

A implementação vive no pacote `ultra-core` (núcleo compartilhado com o
tidal-dl-ultra, Fase 1). Aqui só fica a subclasse fina que preserva o
padrão do qobuz-dl-ultra: sem `user_agent=` explícito, a identificação
HTTP continua `qobuz-dl-ultra/<versão>` (o padrão do núcleo é
`ultra-core/<versão>`). Remover numa versão futura, quando os imports
apontarem direto para `ultra_core`.
"""

from __future__ import annotations

import sys as _sys
import types as _types
from typing import Any

from ultra_core.letras import provedores_extra as _nucleo
from ultra_core.letras.provedores_extra import (
    _ISRC as _ISRC,
)
from ultra_core.letras.provedores_extra import (
    _LRC_STAMP as _LRC_STAMP,
)
from ultra_core.letras.provedores_extra import (
    binilyrics as binilyrics,
)
from ultra_core.letras.provedores_extra import (
    logger as logger,
)
from ultra_core.letras.provedores_extra import (
    request_sync as request_sync,
)

from qobuz_dl import __version__

USER_AGENT = (
    f"qobuz-dl-ultra/{__version__} (https://github.com/kaduvercosa/qobuz-dl-ultra)"
)


class ExtraLyricsProviders(_nucleo.ExtraLyricsProviders):
    """Provedores extras com a identificação HTTP padrão do qobuz."""

    def __init__(
        self,
        session: Any,
        settings: Any,
        candidate_factory: Any,
        bilingual_builder: Any,
        user_agent: Any = None,
    ) -> None:
        super().__init__(
            session,
            settings,
            candidate_factory,
            bilingual_builder,
            user_agent=user_agent or USER_AGENT,
        )


class _ModuloShim(_types.ModuleType):
    """Propaga atribuições ao módulo do núcleo (ex.: mocks em testes)."""

    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if nome not in {"ExtraLyricsProviders", "USER_AGENT"} and hasattr(
            _nucleo, nome
        ):
            setattr(_nucleo, nome, valor)


_sys.modules[__name__].__class__ = _ModuloShim
