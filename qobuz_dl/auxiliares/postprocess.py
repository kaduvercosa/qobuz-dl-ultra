"""Shim: relatório de downloads (``ultra_core.auxiliares.relatorio``).

Lote 4 da paridade: ``.report.json``/``report.html``/
``collection_index.jsonl`` saíram p/ o núcleo compartilhado com o
tidal-dl-ultra, com o mesmo formato. Este módulo reexporta o núcleo
injetando os eventos deste programa (quem emite continua sendo o
relatório, como sempre) e o scan de IDs pelas tags do Qobuz na retomada.
Atribuições propagam p/ o módulo do núcleo (mocks em testes).
"""

from __future__ import annotations

import errno as errno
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


def _aplicar_qualidade(report: dict, qualidade: dict) -> None:
    """Qualidade REAL entregue no relatório (vazio nunca apaga valor).

    Misto: bits/taxa uniformes não existem. Gravar None aqui é a
    informação (não é apagar com vazio um valor da MESMA qualidade: o
    valor anterior era estimativa do catálogo).
    """
    _nucleo._garantir_estrutura_item(report)
    destino = report.setdefault("qualidade", {})
    if qualidade.get("formato"):
        destino["formato"] = qualidade["formato"]
    destino["bit_depth"] = qualidade.get("bit_depth")
    destino["sampling_rate"] = qualidade.get("sampling_rate")
    if qualidade.get("agregado"):
        report.setdefault("extra", {})["qualidade_real"] = qualidade["agregado"]


def _load_report(path: str) -> dict:
    """Snapshot + diário reaplicado (núcleo 0.10 grava update no journal).

    O ``_load_report`` do núcleo lê só o snapshot ``.report.json``;
    quem lê por esta ponte (retry_missing etc.) precisa enxergar as
    atualizações ainda só no ``.report.json.journal``.
    """
    ler = getattr(_nucleo, "ler_relatorio", None)
    if callable(ler):
        return ler(path)
    return _nucleo._load_report(path)


def _carregar_para_qualidade(path: str) -> tuple[Any, ...]:
    """(relatório, índice, veio_do_cache, fragmentos, *journal) do núcleo.

    Feature detection: núcleo com cache de relatórios entrega o
    objeto vivo — mutar/gravar por fora dele (como antes) deixava o cache
    velho e a próxima faixa sobrescrevia a qualidade gravada. O
    núcleo 0.10 devolve também os contadores do diário; eles voltam
    para o cache em ``_guardar_cache`` sem serem zerados.
    """
    carregar = getattr(_nucleo, "_carregar_relatorio", None)
    if callable(carregar):
        return tuple(carregar(path))
    return _nucleo._load_report(path), {}, False, None


def _guardar_cache(
    path: str, report: dict, indice: Any, fragmentos: Any, *journal: Any
) -> None:
    guardar = getattr(_nucleo, "_cache_guardar", None)
    if callable(guardar):
        # journal: (bytes, entradas, integros, seq) do 0.10; o cache
        # aceita (bytes, entradas, seq).
        extras = (journal[0], journal[1], journal[3]) if len(journal) >= 4 else ()
        guardar(path, report, indice, fragmentos, *extras)


async def finalize_report(*args: Any, **kwargs: Any) -> Any:
    """Finaliza o relatório; ``qualidade_real`` entra na MESMA gravação.

    Antes o downloader chamava ``finalize_report`` e depois
    ``atualizar_qualidade_report``: duas leituras/gravações do JSON
    inteiro (e o report.html renderizado antes da qualidade real, que
    só entrava no JSON). Com ``qualidade_real={formato, bit_depth,
    sampling_rate, agregado}``, a qualidade é aplicada no objeto do
    cache do núcleo antes de finalizar, e a gravação única do
    finalize (JSON + HTML) já a inclui. Falha ao aplicar a qualidade
    é best-effort (loga e finaliza sem ela), como era a chamada
    separada; falha do finalize continua propagando.
    """
    qualidade = kwargs.pop("qualidade_real", None)
    kwargs.setdefault("eventos", events)
    if qualidade and args:
        try:
            await _preparar_qualidade(str(args[0]), qualidade)
        except Exception as exc:  # noqa: BLE001 -- qualidade é best-effort
            logger.debug("Qualidade do report nao preparada: %s", exc)
    return await _nucleo.finalize_report(*args, **kwargs)


async def _preparar_qualidade(directory: str, qualidade: dict) -> None:
    """Aplica a qualidade no relatório em cache, sem gravar (o finalize grava)."""
    import asyncio as _asyncio
    import os as _os

    path = _os.path.join(directory, _nucleo.REPORT_FILENAME)
    lock = await _nucleo._get_lock(path)
    async with lock:
        carregado = await _asyncio.to_thread(_carregar_para_qualidade, path)
        report, indice, veio_do_cache, fragmentos = carregado[:4]
        journal = carregado[4:]
        if not report:
            return
        _aplicar_qualidade(report, qualidade)
        if not veio_do_cache:
            # Veio do disco: entra no cache já com a qualidade, para o
            # finalize gravar este objeto (e não reler o disco sem ela).
            indice_fn = getattr(_nucleo, "_indice_faixas", None)
            if callable(indice_fn):
                indice = indice_fn(report)
            _guardar_cache(path, report, indice, fragmentos, *journal)


def _salvar_relatorio(
    path: str, report: dict, veio_do_cache: bool, fragmentos: Any
) -> dict:
    """``_save_report`` do núcleo, com os kwargs que ele aceitar."""
    import inspect as _inspect

    parametros = _inspect.signature(_nucleo._save_report).parameters
    kwargs: dict[str, Any] = {}
    if "ja_organizado" in parametros:
        kwargs["ja_organizado"] = veio_do_cache
    if "faixas_alteradas" in parametros:
        kwargs["faixas_alteradas"] = [] if veio_do_cache else None
    if "fragmentos" in parametros:
        kwargs["fragmentos"] = fragmentos if veio_do_cache else None
    return _nucleo._save_report(path, report, **kwargs)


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

    Passa pelo cache do núcleo: gravar por fora dele deixava o cache
    velho e a próxima atualização de faixa revertia a qualidade.
    (No caminho do download, prefira ``finalize_report`` com
    ``qualidade_real``: uma gravação só, HTML incluído.)
    """
    import asyncio as _asyncio
    import os as _os

    path = _os.path.join(directory, _nucleo.REPORT_FILENAME)
    lock = await _nucleo._get_lock(path)
    async with lock:
        carregado = await _asyncio.to_thread(_carregar_para_qualidade, path)
        report, indice, veio_do_cache, fragmentos = carregado[:4]
        if not report:
            return
        _aplicar_qualidade(
            report,
            {
                "formato": formato,
                "bit_depth": bit_depth,
                "sampling_rate": sampling_rate,
                "agregado": agregado,
            },
        )
        organizado = await _asyncio.to_thread(
            _salvar_relatorio, path, report, veio_do_cache, fragmentos
        )
        if not veio_do_cache:
            indice_fn = getattr(_nucleo, "_indice_faixas", None)
            if callable(indice_fn):
                indice = indice_fn(organizado)
        _guardar_cache(path, organizado, indice, fragmentos)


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
    # _load_report local lê snapshot+journal chamando o núcleo:
    # propagar a atribuição faria o núcleo chamar esta ponte de
    # volta (recursão) e o teardown do monkeypatch deixaria o
    # núcleo apontando p/ a ponte p/ sempre.
    "_load_report",
}


class _ModuloShim(_types.ModuleType):
    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if nome not in _WRAPPERS and hasattr(_nucleo, nome):
            setattr(_nucleo, nome, valor)


_sys.modules[__name__].__class__ = _ModuloShim
