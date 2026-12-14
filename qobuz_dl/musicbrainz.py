"""Shim: IDs do MusicBrainz (implementação em ``ultra_core.musicbrainz``).

Mesma correspondência estrita de antes, agora compartilhada com o
tidal-dl-ultra (lote 4); aqui entram o User-Agent e a fábrica de cliente
deste programa. Cache/semáforo são os do núcleo (estado único).
Atribuições propagam p/ o módulo do núcleo (fixtures de teste).
"""

from __future__ import annotations

import sys as _sys
import types as _types
from typing import Any

from ultra_core import musicbrainz as _nucleo

from qobuz_dl import __version__
from qobuz_dl.http_download import make_client

# Reexports explícitos (mypy enxerga; o globals() abaixo cobre o resto).
from ultra_core.musicbrainz import (
    asyncio as asyncio,
    logging as logging,
    re as re,
    unicodedata as unicodedata,
    httpx as httpx,
    _versao_nucleo as _versao_nucleo,
    request_async as request_async,
    logger as logger,
    _MB_BASE as _MB_BASE,
    _headers as _headers,
    _MB_CACHE as _MB_CACHE,
    _MB_SEM as _MB_SEM,
    _get_sem as _get_sem,
    _MB_MATCH_CACHE as _MB_MATCH_CACHE,
    _SEPARADOR_ARTISTAS as _SEPARADOR_ARTISTAS,
    _norm as _norm,
    _com_versao as _com_versao,
    _titulo_confere as _titulo_confere,
    _creditos_mb as _creditos_mb,
    _conjunto_artistas as _conjunto_artistas,
    _artista_confere as _artista_confere,
    _barcode as _barcode,
    _duracao_confere as _duracao_confere,
    escolher_correspondencia as escolher_correspondencia,
)

globals().update(
    {nome: valor for nome, valor in vars(_nucleo).items() if not nome.startswith("__")}
)

_USER_AGENT = (
    f"qobuz-dl-ultra/{__version__} "
    "(https://github.com/kaduvercosa/qobuz-dl-ultra)"
)
_MB_HEADERS = _nucleo._headers(_USER_AGENT)


async def lookup_by_isrc(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("user_agent", _USER_AGENT)
    kwargs.setdefault("fabrica_cliente", make_client)
    return await _nucleo.lookup_by_isrc(*args, **kwargs)


async def lookup_matching(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("user_agent", _USER_AGENT)
    kwargs.setdefault("fabrica_cliente", make_client)
    return await _nucleo.lookup_matching(*args, **kwargs)


# Wrappers deste shim: atribuição neles NÃO propaga p/ o núcleo
# (senão o núcleo passaria a chamar o wrapper: recursão).
_WRAPPERS = {'lookup_matching', 'lookup_by_isrc'}


class _ModuloShim(_types.ModuleType):
    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if nome not in _WRAPPERS and hasattr(_nucleo, nome):
            setattr(_nucleo, nome, valor)


_sys.modules[__name__].__class__ = _ModuloShim
