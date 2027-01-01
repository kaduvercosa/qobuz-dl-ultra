"""Shim de compatibilidade: parser TTML do BiniLyrics.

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

from ultra_core.letras import binilyrics as _nucleo
from ultra_core.letras.binilyrics import (
    _PAPEIS_FORA_DA_LETRA as _PAPEIS_FORA_DA_LETRA,
)
from ultra_core.letras.binilyrics import (
    _TIMING_RANK as _TIMING_RANK,
)
from ultra_core.letras.binilyrics import (
    _UNIT_MS as _UNIT_MS,
)
from ultra_core.letras.binilyrics import (
    _VERSION_PATTERNS as _VERSION_PATTERNS,
)
from ultra_core.letras.binilyrics import (
    API_URL as API_URL,
)
from ultra_core.letras.binilyrics import (
    DURATION_TOLERANCE_S as DURATION_TOLERANCE_S,
)
from ultra_core.letras.binilyrics import (
    MAX_TTML_BYTES as MAX_TTML_BYTES,
)
from ultra_core.letras.binilyrics import (
    NS_ITUNES as NS_ITUNES,
)
from ultra_core.letras.binilyrics import (
    NS_TTM as NS_TTM,
)
from ultra_core.letras.binilyrics import (
    NS_XML as NS_XML,
)
from ultra_core.letras.binilyrics import (
    SOURCE_LABEL as SOURCE_LABEL,
)
from ultra_core.letras.binilyrics import (
    TTMLDocument as TTMLDocument,
)
from ultra_core.letras.binilyrics import (
    TTMLLine as TTMLLine,
)
from ultra_core.letras.binilyrics import (
    TTMLSpan as TTMLSpan,
)
from ultra_core.letras.binilyrics import (
    _artist_set as _artist_set,
)
from ultra_core.letras.binilyrics import (
    _attr as _attr,
)
from ultra_core.letras.binilyrics import (
    _collapse as _collapse,
)
from ultra_core.letras.binilyrics import (
    _collect_spans as _collect_spans,
)
from ultra_core.letras.binilyrics import (
    _fora_da_letra as _fora_da_letra,
)
from ultra_core.letras.binilyrics import (
    _local as _local,
)
from ultra_core.letras.binilyrics import (
    _normalize as _normalize,
)
from ultra_core.letras.binilyrics import (
    _texto_visivel as _texto_visivel,
)
from ultra_core.letras.binilyrics import (
    _timed_lines as _timed_lines,
)
from ultra_core.letras.binilyrics import (
    _timing_rank as _timing_rank,
)
from ultra_core.letras.binilyrics import (
    _title_parts as _title_parts,
)
from ultra_core.letras.binilyrics import (
    _verdadeiro as _verdadeiro,
)
from ultra_core.letras.binilyrics import (
    _word_tag as _word_tag,
)
from ultra_core.letras.binilyrics import (
    format_timestamp as format_timestamp,
)
from ultra_core.letras.binilyrics import (
    parse_time as parse_time,
)
from ultra_core.letras.binilyrics import (
    parse_ttml as parse_ttml,
)
from ultra_core.letras.binilyrics import (
    pick_translation_lang as pick_translation_lang,
)
from ultra_core.letras.binilyrics import (
    select_candidate as _select_candidate_nucleo,
)
from ultra_core.letras.binilyrics import (
    to_line_lrc as to_line_lrc,
)
from ultra_core.letras.binilyrics import (
    to_plain as to_plain,
)
from ultra_core.letras.binilyrics import (
    to_word_lrc as to_word_lrc,
)
from ultra_core.letras.binilyrics import (
    translation_is_automatic as translation_is_automatic,
)
from ultra_core.letras.binilyrics import (
    translation_lrc as translation_lrc,
)
from ultra_core.letras.binilyrics import (
    translation_plain as translation_plain,
)

# Nomes privados e módulos importados que o `import *` não traz, mas que
# código e testes acessam via este módulo (ex.: `resilient_http.time`).
globals().update(
    {nome: valor for nome, valor in vars(_nucleo).items() if not nome.startswith("__")}
)


def _identidade_forte_resultado(resultado: Any, kwargs: dict[str, Any]) -> bool:
    """ISRC exato (ou UPC exato) + título/versão + artista em comum.

    Identidade forte composta vence duração divergente (ex.:
    PRISCILLA -- HIGH, 2:12 na faixa e 2:28 no catálogo da letra,
    mesmo ISRC/título/artista). Código exato sozinho, com título
    ou artista divergente/ausente na consulta, não é forte: a
    tolerância de duração continua recusando.
    """
    if not isinstance(resultado, dict):
        return False
    import re as _re

    def _isrc(valor: Any) -> str:
        codigo = _re.sub(r"[\s-]", "", str(valor or "")).upper()
        return codigo if _re.fullmatch(r"[A-Z]{2}[A-Z0-9]{3}\d{7}", codigo) else ""

    def _upc(valor: Any) -> str:
        return _re.sub(r"\D", "", str(valor or "")).lstrip("0")

    isrc_exato = bool(
        _isrc(kwargs.get("isrc"))
        and _isrc(kwargs.get("isrc")) == _isrc(resultado.get("isrc"))
    )
    upc_exato = bool(
        _upc(kwargs.get("upc"))
        and _upc(kwargs.get("upc"))
        == _upc(resultado.get("upc") or resultado.get("barcode"))
    )
    if not (isrc_exato or upc_exato):
        return False
    titulo = kwargs.get("title") or ""
    titulo_cand = resultado.get("track_name") or resultado.get("title") or ""
    if not titulo or not titulo_cand:
        return False
    try:
        if _title_parts(titulo_cand) != _title_parts(titulo):
            return False
        artistas = _artist_set(kwargs.get("artist") or "")
        artistas_cand = _artist_set(
            resultado.get("artist_name") or resultado.get("artist") or ""
        )
    except Exception:
        return False
    return bool(artistas and artistas_cand and artistas & artistas_cand)


def select_candidate(results: Any, *args: Any, **kwargs: Any) -> Any:
    """Como o núcleo, com duração divergente só p/ identidade forte.

    Sem identidade forte composta (ISRC/UPC exato + título/versão
    + artista), candidata com duração fora da tolerância do
    núcleo sai antes da escolha -- gravação de outra duração
    (live/remix) não vence como certa. Com identidade forte, a
    duração divergente do catálogo não barra a gravação exata.
    Sem duração no resultado ou na faixa, vale a escolha do
    núcleo (a validação de tempos cobre o estouro fraco).
    """
    duracao = kwargs.get("duration")
    if duracao and results:
        tolerancia = float(getattr(_nucleo, "DURATION_TOLERANCE_S", 4) or 4)
        filtrados = []
        for resultado in results:
            cand_dur = (
                resultado.get("duration") if isinstance(resultado, dict) else None
            )
            if (
                isinstance(cand_dur, (int, float))
                and abs(cand_dur - duracao) > tolerancia
                and not _identidade_forte_resultado(resultado, kwargs)
            ):
                continue
            filtrados.append(resultado)
        results = filtrados
    return _select_candidate_nucleo(results, *args, **kwargs)


# O motor do núcleo chama ``binilyrics.select_candidate`` no módulo
# dele: a guarda precisa valer lá, não só neste shim.
_nucleo.select_candidate = select_candidate


class _ModuloShim(_types.ModuleType):
    """Propaga atribuições ao módulo do núcleo (ex.: mocks em testes)."""

    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if hasattr(_nucleo, nome):
            setattr(_nucleo, nome, valor)


_sys.modules[__name__].__class__ = _ModuloShim
