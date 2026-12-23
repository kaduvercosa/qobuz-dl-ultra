# ==============================================================================
# library_cleanup.py
# ------------------------------------------------------------------------------
# Comando `qobuz-dl cleanup [PASTA]`: limpa o que ficou para trás na biblioteca.
#
#   cleanup [PASTA]            só mostra o que seria removido (simulação)
#   cleanup [PASTA] --apagar   remove de verdade
#   cleanup --idade HORAS      idade mínima dos temporários (padrão: 24)
#
# Remove dois tipos de lixo, e nada além deles:
#   1. temporários de download abandonados (`*.part`, `*.atomic.tmp`...), a
#      lista vem de `fileio.STALE_PATTERNS`; só entram os parados há mais de
#      `--idade` horas, então um download em andamento nunca é tocado;
#   2. pastas que ficaram completamente vazias (sem arquivo nenhum, nem oculto).
#
# Nunca apaga áudio, capa, letra, relatório nem a própria pasta raiz.
#
# ONDE PROCURAR:
#   - o que conta como pasta vazia   -> `pastas_vazias`
#   - fluxo e telas                  -> `cmd_cleanup`
# ==============================================================================

from __future__ import annotations

import asyncio
import os
import time
from typing import Any, Optional

from qobuz_dl import fileio, ui
from qobuz_dl.biblioteca.inventario import Inventario, inventariar
from qobuz_dl.biblioteca.inventario import (
    temporarios_abandonados as _temporarios_do_inventario,
)

IDADE_PADRAO_HORAS = 24.0
_LISTA_MAX = 15


def pastas_vazias(
    raiz: str,
    ignorar: frozenset = frozenset(),
    *,
    inventario: Optional[Inventario] = None,
) -> list[str]:
    """Pastas sob ``raiz`` sem nenhum arquivo, nem em subpastas.

    ``ignorar`` são arquivos que serão apagados antes (os temporários): pastas
    que só tinham eles contam como vazias. Links simbólicos nunca contam. A
    própria ``raiz`` nunca entra. A ordem é de baixo para cima, então apagar na
    sequência esvazia os pais. Com ``inventario`` (varredura já feita por
    quem chama), não varre a árvore de novo.
    """
    if inventario is None:
        inventario = inventariar(raiz)
    return inventario.pastas_vazias(ignorar)


def _remover_pastas(pastas: list[str]) -> list[str]:
    removidas = []
    for pasta in pastas:
        try:
            os.rmdir(pasta)
        except OSError:
            # Ganhou arquivo desde a varredura, ou sem permissão: deixa.
            continue
        removidas.append(pasta)
    return removidas


def _executar_limpeza(
    raiz: str, *, apagar: bool, horas: float
) -> tuple[list[str], list[str]]:
    """Varredura única + remoções (síncrono: chamar em thread).

    Antes eram dois ``os.walk`` (temporários e pastas vazias) rodando
    no event loop; agora um inventário só alimenta os dois.
    """
    inicio = time.time()
    inventario = inventariar(raiz)
    candidatos = _temporarios_do_inventario(
        inventario,
        max_age_seconds=horas * 3600,
        patterns=fileio.STALE_PATTERNS,
        inicio=inicio,
    )
    if apagar:
        temporarios = [c for c in candidatos if fileio.safe_remove(c)]
    else:
        temporarios = candidatos
    # Em simulação os temporários ainda existem: conte-os como já removidos.
    vazias = pastas_vazias(raiz, ignorar=frozenset(temporarios), inventario=inventario)
    if apagar:
        vazias = _remover_pastas(vazias)
    return temporarios, vazias


async def cmd_cleanup(args: Any, *, directory: str) -> int:
    """Executa ``cleanup``; devolve 0 (ok) ou 1 (pasta inexistente)."""
    raiz = os.path.abspath(os.path.expanduser(directory))
    if not os.path.isdir(raiz):
        ui.error(f"Pasta não encontrada: {raiz}")
        return 1

    apagar = bool(getattr(args, "apagar", False))
    horas = getattr(args, "idade", None)
    horas = IDADE_PADRAO_HORAS if horas is None else float(horas)

    temporarios, vazias = await asyncio.to_thread(
        _executar_limpeza, raiz, apagar=apagar, horas=horas
    )

    titulo = "LIMPEZA" if apagar else "LIMPEZA (simulação)"
    painel = ui.Painel(titulo)
    painel.kv("Pasta", raiz)
    verbo = "Removidos" if apagar else "A remover"
    painel.kv(f"{verbo}: temporários", str(len(temporarios)))
    painel.kv(f"{verbo}: pastas vazias", str(len(vazias)))
    if not temporarios and not vazias:
        painel.ok("Nada para limpar.")
    painel.emit()

    for rotulo, itens in (("Temporários", temporarios), ("Pastas vazias", vazias)):
        if not itens:
            continue
        lista = ui.Painel(rotulo)
        for caminho in itens[:_LISTA_MAX]:
            lista.detail(os.path.relpath(caminho, raiz))
        if len(itens) > _LISTA_MAX:
            lista.detail(f"… e mais {len(itens) - _LISTA_MAX}")
        lista.emit(lead=False)

    if (temporarios or vazias) and not apagar:
        ap = ui.apresentacao()
        ap.emitir(
            ap.texto("Nada foi apagado."),
            ap.comando_sugerido(
                "qobuz-dl cleanup --apagar", rotulo="Para remover de verdade"
            ),
        )
    return 0
