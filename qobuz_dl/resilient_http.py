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

import sys as _sys
import types as _types
from typing import Any

from ultra_core import http_resiliente as _nucleo
from ultra_core.http_resiliente import (
    logger as logger,
    _MAX_ATTEMPTS as _MAX_ATTEMPTS,
    _MAX_RETRY_AFTER as _MAX_RETRY_AFTER,
    _lock as _lock,
    _cooldowns as _cooldowns,
    HttpBudgetExceeded as HttpBudgetExceeded,
    _Budget as _Budget,
    _budget as _budget,
    http_budget as http_budget,
    _check_budget as _check_budget,
    _host as _host,
    _retry_after as _retry_after,
    _delay as _delay,
    _publish_cooldown as _publish_cooldown,
    _wait_host as _wait_host,
    _await_host as _await_host,
    request_sync as request_sync,
    request_async as request_async,
    _reset_state_for_tests as _reset_state_for_tests,
    bounded_worker_count as bounded_worker_count,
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
