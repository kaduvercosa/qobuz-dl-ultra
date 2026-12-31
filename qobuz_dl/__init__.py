from .compatibilidade.imports_legados import (
    instalar_aliases_legados as _instalar_aliases_legados,
)

_instalar_aliases_legados()

import os as _os
import sys as _sys
from typing import Any

if any(a.startswith(("--perfil", "--profile")) for a in _sys.argv) or (
    "QOBUZ_DL_PROFILE" in _os.environ
):  # perfil de conta: tem de valer ANTES de `color`/`cli` calcularem os caminhos
    from .configuracao import perfil as _perfil

    _perfil.preparar_ou_sair(_sys.argv[1:])

if (
    "--atalho" in _sys.argv
    or "--atalho-json" in _sys.argv
    or _os.environ.get("QOBUZ_DL_ATALHO", "").strip() == "1"
):  # modo Atalho do iOS: avisar o iOS já na partida
    from .auxiliares import _partida

    # Só comando que baixa liga na importação: com o ambiente
    # herdado, consulta (`fila listar`) gravava andamento falso.
    if _partida.comando_baixa(_sys.argv[1:]):
        _partida.ligar()

__version__ = "2.8.3"


def __getattr__(name: str) -> Any:
    """Lazy-load main and Client to avoid circular imports."""
    if name == "main":
        from .cli import main

        return main
    if name == "Client":
        from .qopy import Client

        return Client
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
