"""Shim de compatibilidade: nomes/rótulos dos provedores e OpcoesLetra.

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

from ultra_core.letras import provedores as _nucleo
from ultra_core.letras.provedores import (
    _APELIDOS_PROVEDOR as _APELIDOS_PROVEDOR,
)
from ultra_core.letras.provedores import (
    FORMATOS_LETRA as FORMATOS_LETRA,
)
from ultra_core.letras.provedores import (
    LOCAIS_LETRA as LOCAIS_LETRA,
)
from ultra_core.letras.provedores import (
    PROVEDORES_DE_LETRA as PROVEDORES_DE_LETRA,
)
from ultra_core.letras.provedores import (
    PROVEDORES_ROTULOS as PROVEDORES_ROTULOS,
)
from ultra_core.letras.provedores import (
    DestinosLetra as DestinosLetra,
)
from ultra_core.letras.provedores import (
    OpcoesLetra as OpcoesLetra,
)
from ultra_core.letras.provedores import (
    destinos_letra as destinos_letra,
)
from ultra_core.letras.provedores import (
    normalizar_formato_letra as normalizar_formato_letra,
)
from ultra_core.letras.provedores import (
    normalizar_local_letra as normalizar_local_letra,
)
from ultra_core.letras.provedores import (
    normalizar_provedores_de_letra as normalizar_provedores_de_letra,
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
