"""Cache local, pequeno e assíncrono para respostas de metadados Qobuz.

Nunca deve receber tokens, credenciais ou URLs assinadas. O cliente só chama
este módulo para endpoints explicitamente permitidos e grava JSON normalizado.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

import aiosqlite

_DEFAULT_TTL = 12 * 60 * 60
_DEFAULT_MAX_ENTRIES = 512
# accessed_at só é regravado quando está velho o bastante: atualizar (e
# commitar) a cada leitura transformava hit de cache em escrita em disco.
# Para o despejo LRU, granularidade de 1 h basta (TTL padrão é 12 h).
_ACESSO_MIN_INTERVALO_S = 3600


def _agora() -> float:
    """Relógio isolado para testes não alterarem o módulo `time` global."""
    return time.time()


class MetadataCache:
    """Cache SQLite com TTL e limite aproximado de entradas.

    Uma conexão reutilizada por instância (antes cada get/set abria
    conexão curta, com PRAGMA e fechamento por item). WAL +
    synchronous=NORMAL: é cache regenerável, não precisa de fsync
    cheio a cada gravação. Operações serializadas por trava; se o
    event loop trocar, a conexão é refeita no loop novo.
    """

    def __init__(
        self,
        path: str | os.PathLike[str],
        *,
        ttl: int = _DEFAULT_TTL,
        max_entries: int = _DEFAULT_MAX_ENTRIES,
    ) -> None:
        self.path = os.fspath(path)
        self.ttl = max(0, int(ttl))
        self.max_entries = max(32, int(max_entries))
        self._conn: Any = None
        self._conn_loop: Any = None
        self._lock: Any = None
        self._lock_loop: Any = None

    def _trava(self) -> Any:
        import asyncio

        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock = asyncio.Lock()
            self._lock_loop = loop
        return self._lock

    async def _conexao(self) -> Any:
        import asyncio

        loop = asyncio.get_running_loop()
        if self._conn is not None and self._conn_loop is loop:
            return self._conn
        if self._conn is not None:
            # Loop anterior morreu: a conexão dele não serve mais.
            self._conn = None
            self._conn_loop = None
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        conn = await aiosqlite.connect(self.path, timeout=10)
        try:
            await conn.execute("PRAGMA busy_timeout=5000")
            wal = (
                os.environ.get(
                    "ULTRA_CORE_SQLITE_WAL",
                    os.environ.get("QOBUZ_DL_SQLITE_WAL", "1"),
                )
                != "0"
            )
            try:
                # journal_mode persiste no arquivo: também é preciso migrar
                # bancos já existentes de WAL para DELETE quando desativado.
                await conn.execute(
                    "PRAGMA journal_mode=WAL" if wal else "PRAGMA journal_mode=DELETE"
                )
            except aiosqlite.Error:
                pass  # armazenamento sem WAL: cache continua valendo
            try:
                # O cache é regenerável; NORMAL evita fsync completo por item,
                # inclusive no modo DELETE usado em plataformas sem WAL.
                await conn.execute("PRAGMA synchronous=NORMAL")
            except aiosqlite.Error:
                pass
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS metadata_cache (
                    cache_key TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    accessed_at REAL NOT NULL
                )
                """
            )
            await conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_metadata_cache_accessed "
                "ON metadata_cache(accessed_at)"
            )
            await conn.commit()
        except BaseException:
            await conn.close()
            raise
        self._conn = conn
        self._conn_loop = loop
        return conn

    async def _descartar_conexao(self) -> None:
        conn, self._conn, self._conn_loop = self._conn, None, None
        if conn is not None:
            try:
                await conn.close()
            except Exception:
                pass

    async def close(self) -> None:
        """Fecha a conexão reutilizada (a próxima operação reabre)."""
        async with self._trava():
            await self._descartar_conexao()

    async def _get_na_conexao(self, conn: Any, key: str, now: float) -> Any:
        cursor = await conn.execute(
            "SELECT payload, created_at, accessed_at FROM metadata_cache "
            "WHERE cache_key=?",
            (key,),
        )
        row = await cursor.fetchone()
        if not row or now - float(row[1]) > self.ttl:
            if row:
                await conn.execute(
                    "DELETE FROM metadata_cache WHERE cache_key=?", (key,)
                )
                await conn.commit()
            return None
        if now - float(row[2] or 0) >= _ACESSO_MIN_INTERVALO_S:
            await conn.execute(
                "UPDATE metadata_cache SET accessed_at=? WHERE cache_key=?",
                (now, key),
            )
            await conn.commit()
        value = json.loads(row[0])
        return value if isinstance(value, dict) else None

    async def get(self, key: str) -> dict[str, Any] | None:
        if self.ttl == 0:
            return None
        try:
            async with self._trava():
                conn = await self._conexao()
                return await self._get_na_conexao(conn, key, _agora())
        except (OSError, aiosqlite.Error, json.JSONDecodeError, TypeError, ValueError):
            await self._descartar_conexao()
            return None

    async def get_many(self, keys: Any) -> dict[str, dict[str, Any]]:
        """Várias chaves numa consulta só (``IN`` em blocos)."""
        lista = list(dict.fromkeys(keys or []))
        if self.ttl == 0 or not lista:
            return {}
        try:
            async with self._trava():
                conn = await self._conexao()
                now = _agora()
                achados: dict[str, dict[str, Any]] = {}
                vencidas: list[str] = []
                acessadas: list[str] = []
                for inicio in range(0, len(lista), 400):
                    parte = lista[inicio : inicio + 400]
                    cursor = await conn.execute(
                        "SELECT cache_key, payload, created_at, accessed_at "
                        "FROM metadata_cache "
                        f"WHERE cache_key IN ({','.join('?' * len(parte))})",
                        parte,
                    )
                    for chave, payload, criado, acessado in await cursor.fetchall():
                        if now - float(criado) > self.ttl:
                            vencidas.append(chave)
                            continue
                        try:
                            valor = json.loads(payload)
                        except (json.JSONDecodeError, TypeError, ValueError):
                            continue
                        if isinstance(valor, dict):
                            achados[chave] = valor
                            if now - float(acessado or 0) >= _ACESSO_MIN_INTERVALO_S:
                                acessadas.append(chave)
                if vencidas or acessadas:
                    if vencidas:
                        await conn.executemany(
                            "DELETE FROM metadata_cache WHERE cache_key=?",
                            [(chave,) for chave in vencidas],
                        )
                    if acessadas:
                        await conn.executemany(
                            "UPDATE metadata_cache SET accessed_at=? WHERE cache_key=?",
                            [(now, chave) for chave in acessadas],
                        )
                    await conn.commit()
                return achados
        except (OSError, aiosqlite.Error, TypeError, ValueError):
            await self._descartar_conexao()
            return {}

    async def _set_na_conexao(
        self, conn: Any, itens: list[tuple[str, str]], now: float
    ) -> None:
        await conn.executemany(
            """
            INSERT INTO metadata_cache(cache_key, payload, created_at, accessed_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                payload=excluded.payload,
                created_at=excluded.created_at,
                accessed_at=excluded.accessed_at
            """,
            [(chave, payload, now, now) for chave, payload in itens],
        )
        await conn.execute(
            """
            DELETE FROM metadata_cache
            WHERE cache_key IN (
                SELECT cache_key FROM metadata_cache
                ORDER BY accessed_at ASC
                LIMIT MAX(0, (SELECT COUNT(*) FROM metadata_cache) - ?)
            )
            """,
            (self.max_entries,),
        )
        await conn.commit()

    async def set(self, key: str, value: dict[str, Any]) -> None:
        if self.ttl == 0:
            return
        try:
            payload = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
            async with self._trava():
                conn = await self._conexao()
                await self._set_na_conexao(conn, [(key, payload)], _agora())
        except (OSError, aiosqlite.Error, TypeError, ValueError):
            await self._descartar_conexao()
            return

    async def set_many(self, itens: Any) -> None:
        """Vários pares chave/valor numa transação só."""
        if self.ttl == 0:
            return
        try:
            pares = [
                (
                    str(chave),
                    json.dumps(valor, ensure_ascii=False, separators=(",", ":")),
                )
                for chave, valor in dict(itens or {}).items()
            ]
            if not pares:
                return
            async with self._trava():
                conn = await self._conexao()
                await self._set_na_conexao(conn, pares, _agora())
        except (OSError, aiosqlite.Error, TypeError, ValueError):
            await self._descartar_conexao()
            return

    async def clear(self) -> None:
        try:
            async with self._trava():
                conn = await self._conexao()
                await conn.execute("DELETE FROM metadata_cache")
                await conn.commit()
        except (OSError, aiosqlite.Error):
            await self._descartar_conexao()
            return


def cache_key(endpoint: str, params: dict[str, Any]) -> str:
    """Gera uma chave estável sem incluir assinatura, timestamp ou segredos."""
    safe = {
        key: value
        for key, value in params.items()
        if key not in {"request_ts", "request_sig", "user_auth_token", "password"}
    }
    raw = json.dumps(
        {"endpoint": endpoint, "params": safe},
        sort_keys=True,
        ensure_ascii=False,
        default=str,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def default_cache_path() -> str:
    """Resolve o caminho sem expor o cache dentro da pasta de músicas."""
    override = os.environ.get("QOBUZ_DL_METADATA_CACHE", "").strip()
    if override:
        return override
    try:
        import platformdirs

        root = platformdirs.user_cache_dir("qobuz-dl-ultra")
    except Exception:
        root = os.path.join(os.path.expanduser("~"), ".cache", "qobuz-dl-ultra")
    return os.path.join(root, "metadata.sqlite3")


def cache_settings() -> tuple[int, int]:
    def integer(name: str, default: int) -> int:
        try:
            return int(os.environ.get(name, default))
        except (TypeError, ValueError):
            return default

    return integer("QOBUZ_DL_METADATA_CACHE_TTL", _DEFAULT_TTL), integer(
        "QOBUZ_DL_METADATA_CACHE_MAX", _DEFAULT_MAX_ENTRIES
    )
