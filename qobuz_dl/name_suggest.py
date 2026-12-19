"""Caminho antigo compatível; a implementação fica em qobuz_dl.auxiliares."""

from typing import Any

from qobuz_dl._compat import alias_legacy

_implementation = alias_legacy(__name__, "qobuz_dl.auxiliares.name_suggest")


def __getattr__(name: str) -> Any:
    return getattr(_implementation, name)
