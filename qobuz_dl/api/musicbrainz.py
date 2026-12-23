"""Shim: IDs do MusicBrainz (implementação em ``ultra_core.musicbrainz``).

Mesma correspondência estrita de antes, agora compartilhada com o
tidal-dl-ultra (lote 4); aqui entram o User-Agent e a fábrica de cliente
deste programa. Cache em memória/semáforo são os do núcleo (estado
único). Cache PERSISTENTE é opt-in deste programa
(``QOBUZ_DL_MUSICBRAINZ_CACHE=1`` ou ``..._CACHE_PATH=caminho``):
positivo vale 90 dias, negativo (resposta válida sem correspondência)
7 dias e erro de rede/HTTP nunca é cacheado. Sem a variável, nada
muda. Atribuições propagam p/ o módulo do núcleo (fixtures de teste).
"""

from __future__ import annotations

import asyncio as _asyncio
import hashlib as _hashlib
import json as _json
import os as _os
import sqlite3 as _sqlite3
import sys as _sys
import time as _time
import types as _types
from typing import Any

from ultra_core import musicbrainz as _nucleo
from ultra_core.musicbrainz import (
    _MB_BASE as _MB_BASE,
)
from ultra_core.musicbrainz import (
    _MB_CACHE as _MB_CACHE,
)
from ultra_core.musicbrainz import (
    _MB_MATCH_CACHE as _MB_MATCH_CACHE,
)
from ultra_core.musicbrainz import (
    _MB_SEM as _MB_SEM,
)
from ultra_core.musicbrainz import (
    _SEPARADOR_ARTISTAS as _SEPARADOR_ARTISTAS,
)
from ultra_core.musicbrainz import (
    _artista_confere as _artista_confere,
)
from ultra_core.musicbrainz import (
    _barcode as _barcode,
)
from ultra_core.musicbrainz import (
    _com_versao as _com_versao,
)
from ultra_core.musicbrainz import (
    _conjunto_artistas as _conjunto_artistas,
)
from ultra_core.musicbrainz import (
    _creditos_mb as _creditos_mb,
)
from ultra_core.musicbrainz import (
    _duracao_confere as _duracao_confere,
)
from ultra_core.musicbrainz import (
    _get_sem as _get_sem,
)
from ultra_core.musicbrainz import (
    _headers as _headers,
)
from ultra_core.musicbrainz import (
    _norm as _norm,
)
from ultra_core.musicbrainz import (
    _titulo_confere as _titulo_confere,
)
from ultra_core.musicbrainz import (
    _versao_nucleo as _versao_nucleo,
)

# Reexports explícitos (mypy enxerga; o globals() abaixo cobre o resto).
from ultra_core.musicbrainz import (
    asyncio as asyncio,
)
from ultra_core.musicbrainz import (
    escolher_correspondencia as escolher_correspondencia,
)
from ultra_core.musicbrainz import (
    httpx as httpx,
)
from ultra_core.musicbrainz import (
    logger as logger,
)
from ultra_core.musicbrainz import (
    logging as logging,
)
from ultra_core.musicbrainz import (
    re as re,
)
from ultra_core.musicbrainz import (
    request_async as request_async,
)
from ultra_core.musicbrainz import (
    unicodedata as unicodedata,
)

from qobuz_dl import __version__
from qobuz_dl.http_download import make_client

globals().update(
    {nome: valor for nome, valor in vars(_nucleo).items() if not nome.startswith("__")}
)

_USER_AGENT = (
    f"qobuz-dl-ultra/{__version__} (https://github.com/kaduvercosa/qobuz-dl-ultra)"
)
_MB_HEADERS = _nucleo._headers(_USER_AGENT)


# ---------------------------------------------------------------------------
# Cache persistente opt-in (ver docstring do módulo)
# ---------------------------------------------------------------------------

_TTL_POSITIVO_S = 90 * 24 * 3600
_TTL_NEGATIVO_S = 7 * 24 * 3600
_AUSENTE = object()


def _caminho_cache_persistente() -> str | None:
    caminho = _os.environ.get("QOBUZ_DL_MUSICBRAINZ_CACHE_PATH", "").strip()
    if caminho:
        return caminho
    ligado = _os.environ.get("QOBUZ_DL_MUSICBRAINZ_CACHE", "").strip().lower()
    if ligado not in {"1", "true", "yes", "on", "sim"}:
        return None
    try:
        import platformdirs

        raiz = platformdirs.user_cache_dir("qobuz-dl-ultra")
    except Exception:
        raiz = _os.path.join(_os.path.expanduser("~"), ".cache", "qobuz-dl-ultra")
    return _os.path.join(raiz, "musicbrainz.sqlite3")


def _chave_cache(tipo: str, dados: Any) -> str:
    bruto = _json.dumps(
        [tipo, dados], ensure_ascii=False, sort_keys=True, default=str
    ).encode("utf-8")
    return _hashlib.sha256(bruto).hexdigest()


def _cache_ler(caminho: str, chave: str) -> Any:
    """Valor guardado, ou ``_AUSENTE`` (sem entrada ou vencida)."""
    try:
        conn = _sqlite3.connect(caminho, timeout=10)
        try:
            linha = conn.execute(
                "SELECT valor, expira_em FROM cache_musicbrainz WHERE chave=?",
                (chave,),
            ).fetchone()
        finally:
            conn.close()
    except _sqlite3.Error:
        return _AUSENTE
    if linha is None or float(linha[1]) <= _time.time():
        return _AUSENTE
    try:
        return _json.loads(linha[0])
    except (TypeError, ValueError):
        return _AUSENTE


def _cache_gravar(caminho: str, chave: str, valor: Any, ttl: float) -> None:
    try:
        pasta = _os.path.dirname(_os.path.abspath(caminho))
        _os.makedirs(pasta, exist_ok=True)
        conn = _sqlite3.connect(caminho, timeout=10)
        try:
            conn.execute("PRAGMA busy_timeout=5000")
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA synchronous=NORMAL")
            except _sqlite3.DatabaseError:
                pass
            conn.execute(
                "CREATE TABLE IF NOT EXISTS cache_musicbrainz ("
                "chave TEXT PRIMARY KEY, valor TEXT NOT NULL, "
                "expira_em REAL NOT NULL)"
            )
            with conn:
                conn.execute(
                    "INSERT INTO cache_musicbrainz (chave, valor, expira_em) "
                    "VALUES (?, ?, ?) ON CONFLICT(chave) DO UPDATE SET "
                    "valor=excluded.valor, expira_em=excluded.expira_em",
                    (chave, _json.dumps(valor, ensure_ascii=False), _time.time() + ttl),
                )
                # Limpeza oportunista dos vencidos, na mesma transação.
                conn.execute(
                    "DELETE FROM cache_musicbrainz WHERE expira_em<=?",
                    (_time.time(),),
                )
        finally:
            conn.close()
    except (OSError, _sqlite3.Error, TypeError, ValueError):
        pass  # cache é melhor esforço: nunca derruba a busca


async def lookup_by_isrc(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("user_agent", _USER_AGENT)
    kwargs.setdefault("fabrica_cliente", make_client)
    caminho = _caminho_cache_persistente()
    isrc = str(args[0] if args else kwargs.get("isrc") or "").strip().upper()
    if caminho is None or not isrc:
        return await _nucleo.lookup_by_isrc(*args, **kwargs)
    chave = _chave_cache("isrc", isrc)
    guardado = await _asyncio.to_thread(_cache_ler, caminho, chave)
    if guardado is not _AUSENTE:
        valores = list(guardado) if isinstance(guardado, list) else []
        return tuple((valores + [None, None, None])[:3])
    resultado = await _nucleo.lookup_by_isrc(*args, **kwargs)
    positivo = any(resultado)
    # Negativo só vale se o núcleo cacheou: erro não entra no cache
    # dele, então (None, None, None) sem entrada é falha, não resposta.
    if positivo or isrc in _MB_CACHE:
        await _asyncio.to_thread(
            _cache_gravar,
            caminho,
            chave,
            list(resultado),
            _TTL_POSITIVO_S if positivo else _TTL_NEGATIVO_S,
        )
    return resultado


async def lookup_matching(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("user_agent", _USER_AGENT)
    kwargs.setdefault("fabrica_cliente", make_client)
    caminho = _caminho_cache_persistente()
    if caminho is None or args:
        return await _nucleo.lookup_matching(*args, **kwargs)
    artistas = kwargs.get("artists") or ()
    artistas = (
        (artistas,) if isinstance(artistas, str) else tuple(a for a in artistas if a)
    )
    dados = {
        "isrc": str(kwargs.get("isrc") or "").strip().upper(),
        "title": kwargs.get("title") or "",
        "version": kwargs.get("version") or "",
        "album": kwargs.get("album") or "",
        "album_version": kwargs.get("album_version") or "",
        "artists": list(artistas),
        "artist_text": kwargs.get("artist_text") or "",
        "upc": kwargs.get("upc") or "",
        "duration": kwargs.get("duration"),
    }
    if not dados["isrc"] or not dados["title"] or not dados["album"]:
        return await _nucleo.lookup_matching(*args, **kwargs)
    chave = _chave_cache("matching", dados)
    guardado = await _asyncio.to_thread(_cache_ler, caminho, chave)
    if guardado is not _AUSENTE:
        return dict(guardado) if isinstance(guardado, dict) else None
    resultado = await _nucleo.lookup_matching(*args, **kwargs)
    if resultado is not None:
        await _asyncio.to_thread(
            _cache_gravar, caminho, chave, resultado, _TTL_POSITIVO_S
        )
    else:
        # Sem correspondência só é cacheável se foi resposta válida:
        # o núcleo guarda o negativo no cache dele; erro, não.
        chave_nucleo = (
            dados["isrc"],
            dados["title"],
            dados["version"],
            dados["album"],
            dados["album_version"],
            artistas,
            dados["artist_text"],
            dados["upc"],
            dados["duration"],
        )
        if chave_nucleo in _MB_MATCH_CACHE:
            await _asyncio.to_thread(
                _cache_gravar, caminho, chave, None, _TTL_NEGATIVO_S
            )
    return resultado


# Wrappers deste shim: atribuição neles NÃO propaga p/ o núcleo
# (senão o núcleo passaria a chamar o wrapper: recursão).
_WRAPPERS = {"lookup_matching", "lookup_by_isrc"}


class _ModuloShim(_types.ModuleType):
    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if nome not in _WRAPPERS and hasattr(_nucleo, nome):
            setattr(_nucleo, nome, valor)


_sys.modules[__name__].__class__ = _ModuloShim
