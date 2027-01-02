"""Shim/wrapper de compatibilidade: scan da biblioteca (disco ⇄ catálogo).

A implementação vive no pacote `ultra-core` (núcleo compartilhado com o
tidal-dl-ultra, Fase 3): ``ultra_core.biblioteca.scan`` -- matching por
ID de tag/UPC/nome/fuzzy, multi-disco, adoção e reconciliação de
sentinelas. Aqui ficam os wrappers com os padrões deste programa
(``source="qobuz"`` e o vocabulário Qobuz: o scan só lê
``QDL_ALBUM_ID``/``QOBUZALBUMID`` -- numa árvore mista, pasta do tidal
não casa com o catálogo daqui pelo ID) e as reexportações dos nomes
históricos. Remover numa versão futura, quando os imports apontarem
direto para ``ultra_core``.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import sys as _sys
import types as _types
from pathlib import Path
from typing import Any, Optional

from ultra_core.biblioteca import scan as _nucleo
from ultra_core.biblioteca.scan import (
    _DISC_DIR_RE as _DISC_DIR_RE,
)
from ultra_core.biblioteca.scan import (
    _LEADING_THE_RE as _LEADING_THE_RE,
)
from ultra_core.biblioteca.scan import (
    _PAREN_SUFFIX_RE as _PAREN_SUFFIX_RE,
)

try:
    from ultra_core.biblioteca.scan import (
        _STATE_PREFIX_RE as _STATE_PREFIX_RE,
    )
except ImportError:
    # Núcleo novo (#131) moveu o marcador p/ biblioteca.nomes
    # (estado_marcador_pasta); o nome histórico daqui continua
    # valendo p/ quem importa o shim, nas duas versões do núcleo.
    _STATE_PREFIX_RE = re.compile(r"^\s*\[(IN PROGRESS|INCOMPLETE)\]\s*", re.IGNORECASE)
from ultra_core.biblioteca.scan import (
    _WHITESPACE_RE as _WHITESPACE_RE,
)
from ultra_core.biblioteca.scan import (
    CHAVES_ID_ALBUM_PADRAO as CHAVES_ID_ALBUM_PADRAO,
)
from ultra_core.biblioteca.scan import (
    Candidate as Candidate,
)
from ultra_core.biblioteca.scan import (
    DedupWriter as DedupWriter,
)
from ultra_core.biblioteca.scan import (
    FolderMeta as FolderMeta,
)
from ultra_core.biblioteca.scan import (
    LibraryIndex as LibraryIndex,
)
from ultra_core.biblioteca.scan import (
    MatchResult as MatchResult,
)
from ultra_core.biblioteca.scan import (
    ProgressCb as ProgressCb,
)
from ultra_core.biblioteca.scan import (
    _bit_depth_matches as _bit_depth_matches,
)
from ultra_core.biblioteca.scan import (
    _cand as _cand,
)
from ultra_core.biblioteca.scan import (
    _compat as _compat,
)
from ultra_core.biblioteca.scan import (
    _first as _first,
)
from ultra_core.biblioteca.scan import (
    _is_audio as _is_audio,
)
from ultra_core.biblioteca.scan import (
    _parse_folder_name as _parse_folder_name,
)
from ultra_core.biblioteca.scan import (
    _read_tags as _read_tags,
)
from ultra_core.biblioteca.scan import (
    _review_item as _review_item,
)
from ultra_core.biblioteca.scan import (
    _track_count_matches as _track_count_matches,
)
from ultra_core.biblioteca.scan import (
    apply_review_choice as apply_review_choice,
)
from ultra_core.biblioteca.scan import (
    audio_files as audio_files,
)
from ultra_core.biblioteca.scan import (
    build_library_index as build_library_index,
)
from ultra_core.biblioteca.scan import (
    find_album_folders as find_album_folders,
)
from ultra_core.biblioteca.scan import (
    folder_state as folder_state,
)
from ultra_core.biblioteca.scan import (
    is_disc_folder as is_disc_folder,
)
from ultra_core.biblioteca.scan import (
    mark_album_downloaded as mark_album_downloaded,
)
from ultra_core.biblioteca.scan import (
    normalize as normalize,
)
from ultra_core.biblioteca.scan import (
    reconcile_sentinels as reconcile_sentinels,
)
from ultra_core.biblioteca.scan import (
    unmark_album_downloaded as unmark_album_downloaded,
)

from qobuz_dl.biblioteca import VOCABULARIO
from qobuz_dl.library_db import LibraryDB

# Log no nome histórico do módulo (filtros/caplog existentes).
logger = logging.getLogger(__name__)
_nucleo.logger = logger


def read_folder_metadata(folder: Path, vocabulario: Any = None) -> Optional[FolderMeta]:
    """Metadados de uma pasta; por padrão só IDs do Qobuz são lidos."""
    return _nucleo.read_folder_metadata(
        folder, VOCABULARIO if vocabulario is None else vocabulario
    )


def classify(
    meta: FolderMeta,
    index: LibraryIndex,
    *,
    source: str = "qobuz",
    fuzzy_threshold: float = 0.85,
) -> MatchResult:
    """Classifica UMA pasta contra o catálogo (``source`` padrão: qobuz)."""
    return _nucleo.classify(meta, index, source=source, fuzzy_threshold=fuzzy_threshold)


async def run_scan(
    lib: LibraryDB,
    root: str | os.PathLike,
    *,
    source: str = "qobuz",
    vocabulario: Any = None,
    apply: bool = True,
    sentinel_enabled: bool = True,
    adopt_unknown: bool = True,
    rescan: bool = False,
    max_depth: int = 4,
    fuzzy_threshold: float = 0.85,
    dedup_writer: Optional[DedupWriter] = None,
    progress: Optional[ProgressCb] = None,
    stop_event: Optional[asyncio.Event] = None,
) -> dict:
    """Varre ``root`` casando pastas com o catálogo (padrões do qobuz)."""
    if vocabulario is None and source == VOCABULARIO.source:
        vocabulario = VOCABULARIO
    if stop_event is not None and stop_event.is_set():
        # Núcleo 0.10 só confere o stop ao encher a janela e devolve
        # "complete" mesmo sem varrer nada: interrompido é aqui.
        return {
            "status": "interrupted",
            "root": str(root),
            "scanned": 0,
            "sentinel_skipped": 0,
            "skipped_dirs": [],
            "auto_matched": [],
            "adopted": [],
            "incomplete": [],
            "review": [],
            "unmatched": [],
            "failed": [],
            "dry_run": not apply,
        }
    relatorio = await _nucleo.run_scan(
        lib,
        root,
        source=source,
        vocabulario=vocabulario,
        apply=apply,
        sentinel_enabled=sentinel_enabled,
        adopt_unknown=adopt_unknown,
        rescan=rescan,
        max_depth=max_depth,
        fuzzy_threshold=fuzzy_threshold,
        dedup_writer=dedup_writer,
        progress=progress,
        stop_event=stop_event,
    )
    if (
        stop_event is not None
        and stop_event.is_set()
        and relatorio.get("status") == "complete"
    ):
        relatorio["status"] = "interrupted"
    return relatorio


class _ModuloShim(_types.ModuleType):
    """Propaga atribuições ao módulo do núcleo (ex.: mocks em testes).

    É assim que ``monkeypatch.setattr(library_scan, "_read_tags", ...)``
    continua valendo: o núcleo chama o ``_read_tags`` dele, que passa a
    ser o mock (assinatura nova: ``(path, chaves_id_album)``).
    """

    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if nome not in {
            "VOCABULARIO",
            "classify",
            "read_folder_metadata",
            "run_scan",
        } and hasattr(_nucleo, nome):
            setattr(_nucleo, nome, valor)


_sys.modules[__name__].__class__ = _ModuloShim

__all__ = [
    "CHAVES_ID_ALBUM_PADRAO",
    "VOCABULARIO",
    "Candidate",
    "DedupWriter",
    "FolderMeta",
    "LibraryDB",
    "LibraryIndex",
    "MatchResult",
    "ProgressCb",
    "apply_review_choice",
    "audio_files",
    "build_library_index",
    "classify",
    "find_album_folders",
    "folder_state",
    "is_disc_folder",
    "logger",
    "mark_album_downloaded",
    "normalize",
    "read_folder_metadata",
    "reconcile_sentinels",
    "run_scan",
    "unmark_album_downloaded",
]
