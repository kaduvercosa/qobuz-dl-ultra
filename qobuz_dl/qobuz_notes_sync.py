"""Caminho antigo compatível; a implementação fica em qobuz_dl.biblioteca."""

from typing import Any

from qobuz_dl._compat import alias_legacy

_implementation = alias_legacy(__name__, "qobuz_dl.biblioteca.qobuz_notes_sync")


def __getattr__(name: str) -> Any:
    return getattr(_implementation, name)


if __name__ == "__main__":
    raise SystemExit(_implementation.main())
