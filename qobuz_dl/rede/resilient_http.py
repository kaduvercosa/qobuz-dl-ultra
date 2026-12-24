"""Shim de compatibilidade: HTTP resiliente (retries, cooldown, orçamento).

A implementação vive no pacote `ultra-core` (núcleo compartilhado com o
tidal-dl-ultra, Fase 1). Este módulo reexporta tudo do módulo do núcleo
— inclusive os objetos de estado (cooldowns e orçamento do HTTP
resiliente são os mesmos que o núcleo usa por dentro) — e propaga
atribuições para lá, para mocks e ajustes via nome antigo continuarem
valendo. Remover numa versão futura, quando os imports apontarem direto
para `ultra_core`.
"""

from __future__ import annotations

import asyncio as asyncio
import sys as _sys
import time as time
import types as _types
from typing import Any

from ultra_core import http_resiliente as _nucleo
from ultra_core.http_resiliente import (
    _MAX_ATTEMPTS as _MAX_ATTEMPTS,
)
from ultra_core.http_resiliente import (
    _MAX_RETRY_AFTER as _MAX_RETRY_AFTER,
)
from ultra_core.http_resiliente import (
    HttpBudgetExceeded as HttpBudgetExceeded,
)
from ultra_core.http_resiliente import (
    _await_host as _await_host,
)
from ultra_core.http_resiliente import (
    _Budget as _Budget,
)
from ultra_core.http_resiliente import (
    _budget as _budget,
)
from ultra_core.http_resiliente import (
    _check_budget as _check_budget,
)
from ultra_core.http_resiliente import (
    _cooldowns as _cooldowns,
)
from ultra_core.http_resiliente import (
    _delay as _delay,
)
from ultra_core.http_resiliente import (
    _host as _host,
)
from ultra_core.http_resiliente import (
    _lock as _lock,
)
from ultra_core.http_resiliente import (
    _publish_cooldown as _publish_cooldown,
)
from ultra_core.http_resiliente import (
    _reset_state_for_tests as _reset_state_for_tests,
)
from ultra_core.http_resiliente import (
    _retry_after as _retry_after,
)
from ultra_core.http_resiliente import (
    _wait_host as _wait_host,
)
from ultra_core.http_resiliente import (
    bounded_worker_count as bounded_worker_count,
)
from ultra_core.http_resiliente import (
    http_budget as http_budget,
)
from ultra_core.http_resiliente import (
    logger as logger,
)
from ultra_core.http_resiliente import (
    request_async as request_async,
)
from ultra_core.http_resiliente import (
    request_sync as request_sync,
)

# Nomes privados e módulos importados que o `import *` não traz, mas que
# código e testes acessam via este módulo (ex.: `resilient_http.time`).
# O núcleo 0.10 não importa asyncio/time neste módulo (dorme pelo
# vigia de demora, em fatias de 1 s): reexporta os módulos para os
# mocks antigos continuarem achando a costura (asyncio/time acima).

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
