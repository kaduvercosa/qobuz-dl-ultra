"""Shim: relatório de downloads (``ultra_core.auxiliares.relatorio``).

Lote 4 da paridade: ``.report.json``/``report.html``/
``collection_index.jsonl`` saíram p/ o núcleo compartilhado com o
tidal-dl-ultra, com o mesmo formato. Este módulo reexporta o núcleo
injetando os eventos deste programa (quem emite continua sendo o
relatório, como sempre) e o scan de IDs pelas tags do Qobuz na retomada.
Atribuições propagam p/ o módulo do núcleo (mocks em testes).
"""

from __future__ import annotations

import sys as _sys
import types as _types
from typing import Any

from ultra_core.auxiliares import relatorio as _nucleo
from ultra_core.auxiliares.relatorio import (
    _DOWNLOAD_FAIXA_ORDER as _DOWNLOAD_FAIXA_ORDER,
)
from ultra_core.auxiliares.relatorio import (
    _ESTADO_ITEM_ORDER as _ESTADO_ITEM_ORDER,
)
from ultra_core.auxiliares.relatorio import (
    _FAIXA_FIELD_ORDER as _FAIXA_FIELD_ORDER,
)
from ultra_core.auxiliares.relatorio import (
    _IDENTIFICACAO_FAIXA_ORDER as _IDENTIFICACAO_FAIXA_ORDER,
)
from ultra_core.auxiliares.relatorio import (
    _IDENTIFICACAO_ITEM_ORDER as _IDENTIFICACAO_ITEM_ORDER,
)
from ultra_core.auxiliares.relatorio import (
    _LETRAS_FAIXA_ORDER as _LETRAS_FAIXA_ORDER,
)
from ultra_core.auxiliares.relatorio import (
    _NO_PROCESS_LOCK as _NO_PROCESS_LOCK,
)
from ultra_core.auxiliares.relatorio import (
    _PROGRESSO_ITEM_ORDER as _PROGRESSO_ITEM_ORDER,
)
from ultra_core.auxiliares.relatorio import (
    _QUALIDADE_ITEM_ORDER as _QUALIDADE_ITEM_ORDER,
)
from ultra_core.auxiliares.relatorio import (
    _REPORT_FIELD_ORDER as _REPORT_FIELD_ORDER,
)
from ultra_core.auxiliares.relatorio import (
    _RESUMO_ORDER as _RESUMO_ORDER,
)
from ultra_core.auxiliares.relatorio import (
    _TIPO_PRIORIDADE as _TIPO_PRIORIDADE,
)
from ultra_core.auxiliares.relatorio import (
    REPORT_FILENAME as REPORT_FILENAME,
)
from ultra_core.auxiliares.relatorio import (
    Callable as Callable,
)
from ultra_core.auxiliares.relatorio import (
    ContextVar as ContextVar,
)
from ultra_core.auxiliares.relatorio import (
    _acquire_process_lock as _acquire_process_lock,
)
from ultra_core.auxiliares.relatorio import (
    _aplicar_compatibilidade_legada as _aplicar_compatibilidade_legada,
)
from ultra_core.auxiliares.relatorio import (
    _atomic_write_json as _atomic_write_json,
)
from ultra_core.auxiliares.relatorio import (
    _atualizar_progresso_item as _atualizar_progresso_item,
)
from ultra_core.auxiliares.relatorio import (
    _criar_faixa_pendente as _criar_faixa_pendente,
)
from ultra_core.auxiliares.relatorio import (
    _formatar_artistas as _formatar_artistas,
)
from ultra_core.auxiliares.relatorio import (
    _garantir_estrutura_faixa as _garantir_estrutura_faixa,
)
from ultra_core.auxiliares.relatorio import (
    _garantir_estrutura_item as _garantir_estrutura_item,
)
from ultra_core.auxiliares.relatorio import (
    _get_lock as _get_lock,
)
from ultra_core.auxiliares.relatorio import (
    _lista_artistas as _lista_artistas,
)
from ultra_core.auxiliares.relatorio import (
    _load_report as _load_report,
)
from ultra_core.auxiliares.relatorio import (
    _locks as _locks,
)
from ultra_core.auxiliares.relatorio import (
    _locks_guard as _locks_guard,
)
from ultra_core.auxiliares.relatorio import (
    _norm_id as _norm_id,
)
from ultra_core.auxiliares.relatorio import (
    _normalizar_status as _normalizar_status,
)
from ultra_core.auxiliares.relatorio import (
    _now_iso as _now_iso,
)
from ultra_core.auxiliares.relatorio import (
    _ordenar as _ordenar,
)
from ultra_core.auxiliares.relatorio import (
    _organizar_report as _organizar_report,
)
from ultra_core.auxiliares.relatorio import (
    _recalc_cabecalho_dinamico as _recalc_cabecalho_dinamico,
)
from ultra_core.auxiliares.relatorio import (
    _recalc_resumo as _recalc_resumo,
)
from ultra_core.auxiliares.relatorio import (
    _release_process_lock as _release_process_lock,
)
from ultra_core.auxiliares.relatorio import (
    _release_process_lock_async as _release_process_lock_async,
)
from ultra_core.auxiliares.relatorio import (
    _render_html_context as _render_html_context,
)
from ultra_core.auxiliares.relatorio import (
    _renderizar_report_html as _renderizar_report_html,
)
from ultra_core.auxiliares.relatorio import (
    _ReportLock as _ReportLock,
)
from ultra_core.auxiliares.relatorio import (
    _resumable_track_ids_sync as _resumable_track_ids_sync,
)
from ultra_core.auxiliares.relatorio import (
    _save_report as _save_report,
)
from ultra_core.auxiliares.relatorio import (
    _skeleton as _skeleton,
)
from ultra_core.auxiliares.relatorio import (
    _track_sort_key as _track_sort_key,
)
from ultra_core.auxiliares.relatorio import (
    _try_acquire_process_lock as _try_acquire_process_lock,
)

# Reexports explícitos (mypy enxerga; o globals() abaixo cobre o resto).
from ultra_core.auxiliares.relatorio import (
    asyncio as asyncio,
)
from ultra_core.auxiliares.relatorio import (
    atomic_write_json as atomic_write_json,
)
from ultra_core.auxiliares.relatorio import (
    datetime as datetime,
)
from ultra_core.auxiliares.relatorio import (
    errno as errno,
)
from ultra_core.auxiliares.relatorio import (
    generate_index_entry as generate_index_entry,
)
from ultra_core.auxiliares.relatorio import (
    json as json,
)
from ultra_core.auxiliares.relatorio import (
    logger as logger,
)
from ultra_core.auxiliares.relatorio import (
    logging as logging,
)
from ultra_core.auxiliares.relatorio import (
    os as os,
)
from ultra_core.auxiliares.relatorio import (
    update_collection_report as update_collection_report,
)

from qobuz_dl import events

globals().update(
    {nome: valor for nome, valor in vars(_nucleo).items() if not nome.startswith("__")}
)


async def init_report(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("eventos", events)
    return await _nucleo.init_report(*args, **kwargs)


async def update_track_status(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("eventos", events)
    return await _nucleo.update_track_status(*args, **kwargs)


async def finalize_report(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("eventos", events)
    return await _nucleo.finalize_report(*args, **kwargs)


async def atualizar_qualidade_report(
    directory: str,
    *,
    formato: Any = None,
    bit_depth: Any = None,
    sampling_rate: Any = None,
    agregado: Any = None,
) -> None:
    """Grava a qualidade REAL entregue no ``.report.json`` da pasta.

    O cabeçalho do report nasce antes do download (pedida/máximo do
    catálogo em ``extra``); no fim, ``qualidade`` passa a ser o
    agregado real: bits/taxa só quando uniforme (misto não promete a
    maior faixa) e o agregado explícito em ``extra.qualidade_real``.
    Valor vazio nunca apaga o que já estava gravado. Best-effort:
    report ausente/ilegível é ignorado.
    """
    import asyncio as _asyncio
    import os as _os

    path = _os.path.join(directory, _nucleo.REPORT_FILENAME)
    lock = await _nucleo._get_lock(path)
    async with lock:
        report = await _asyncio.to_thread(_nucleo._load_report, path)
        if not report:
            return
        _nucleo._garantir_estrutura_item(report)
        qualidade = report.setdefault("qualidade", {})
        if formato:
            qualidade["formato"] = formato
        # Misto: bits/taxa uniformes não existem. Gravar None aqui é
        # a informação (não é apagar com vazio um valor da MESMA
        # qualidade: o valor anterior era estimativa do catálogo).
        qualidade["bit_depth"] = bit_depth
        qualidade["sampling_rate"] = sampling_rate
        if agregado:
            report.setdefault("extra", {})["qualidade_real"] = agregado
        await _asyncio.to_thread(_nucleo._save_report, path, report)


async def resumable_track_ids(directory: str) -> Any:
    from qobuz_dl.playlist_links import scan_track_paths

    return await _nucleo.resumable_track_ids(directory, scan_ids=scan_track_paths)


# Wrappers deste shim: atribuição neles NÃO propaga p/ o núcleo
# (senão o núcleo passaria a chamar o wrapper: recursão).
_WRAPPERS = {
    "atualizar_qualidade_report",
    "init_report",
    "update_track_status",
    "resumable_track_ids",
    "finalize_report",
}


class _ModuloShim(_types.ModuleType):
    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if nome not in _WRAPPERS and hasattr(_nucleo, nome):
            setattr(_nucleo, nome, valor)


_sys.modules[__name__].__class__ = _ModuloShim
