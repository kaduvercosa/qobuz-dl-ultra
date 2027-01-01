import asyncio

from qobuz_dl import metadata_cache as cache_module
from qobuz_dl.metadata_cache import MetadataCache, cache_key


def test_cache_key_ignora_assinatura_e_timestamp():
    a = cache_key("album/get", {"album_id": "1", "request_ts": 1, "request_sig": "a"})
    b = cache_key("album/get", {"album_id": "1", "request_ts": 2, "request_sig": "b"})
    assert a == b


def test_cache_persiste_json_e_respeita_ttl(tmp_path):
    async def scenario():
        cache = MetadataCache(tmp_path / "cache.sqlite3", ttl=60, max_entries=32)
        await cache.set("album", {"title": "Teste"})
        assert await cache.get("album") == {"title": "Teste"}

        expired = MetadataCache(tmp_path / "expired.sqlite3", ttl=1, max_entries=32)
        await expired.set("x", {"value": 1})
        async with __import__("aiosqlite").connect(expired.path) as conn:
            await conn.execute("UPDATE metadata_cache SET created_at=0")
            await conn.commit()
        assert await expired.get("x") is None
        await cache.close()
        await expired.close()

    asyncio.run(scenario())


def test_cache_nao_serializa_payload_invalido(tmp_path):
    async def scenario():
        cache = MetadataCache(tmp_path / "cache.sqlite3")
        await cache.set("bad", {"value": object()})
        assert await cache.get("bad") is None
        await cache.close()

    asyncio.run(scenario())


def test_cache_ttl_zero_nao_cria_arquivo(tmp_path):
    async def scenario():
        path = tmp_path / "cache.sqlite3"
        cache = MetadataCache(path, ttl=0)

        await cache.set("album", {"title": "Teste"})

        assert await cache.get("album") is None
        assert not path.exists()

    asyncio.run(scenario())


def test_cache_clear_e_inicializacao_concorrente(tmp_path):
    async def scenario():
        cache = MetadataCache(tmp_path / "cache.sqlite3")
        await asyncio.gather(
            *(cache.set(f"album-{index}", {"index": index}) for index in range(8))
        )
        assert await cache.get("album-0") == {"index": 0}

        await cache.clear()
        assert await cache.get("album-0") is None
        await cache.close()

    asyncio.run(scenario())


def test_cache_descarta_json_corrompido_e_payload_que_nao_e_objeto(tmp_path):
    async def scenario():
        cache = MetadataCache(tmp_path / "cache.sqlite3")
        await cache.set("list", ["not", "an", "object"])
        assert await cache.get("list") is None

        await cache.set("corrupt", {"valid": True})
        async with cache_module.aiosqlite.connect(cache.path) as conn:
            await conn.execute(
                "UPDATE metadata_cache SET payload=? WHERE cache_key=?",
                ("{invalid", "corrupt"),
            )
            await conn.commit()
        assert await cache.get("corrupt") is None
        await cache.close()

    asyncio.run(scenario())


def test_cache_desativa_wal_em_banco_existente(tmp_path, monkeypatch):
    async def scenario():
        monkeypatch.delenv("ULTRA_CORE_SQLITE_WAL", raising=False)
        monkeypatch.setenv("QOBUZ_DL_SQLITE_WAL", "0")
        caminho = tmp_path / "cache.sqlite3"
        conn = await cache_module.aiosqlite.connect(caminho)
        await conn.execute("PRAGMA journal_mode=WAL")
        await conn.close()

        cache = MetadataCache(caminho)
        await cache.set("album", {"id": 1})
        conn = await cache._conexao()
        cursor = await conn.execute("PRAGMA journal_mode")
        modo = (await cursor.fetchone())[0]
        cursor = await conn.execute("PRAGMA synchronous")
        sincronizacao = (await cursor.fetchone())[0]
        assert modo.lower() == "delete"
        assert sincronizacao == 1  # NORMAL
        await cache.close()

    asyncio.run(scenario())


def test_cache_remove_a_entrada_menos_recentemente_usada(tmp_path, monkeypatch):
    async def scenario():
        clock = iter(range(1, 40))
        monkeypatch.setattr(cache_module, "_agora", lambda: next(clock))
        cache = MetadataCache(
            tmp_path / "cache.sqlite3",
            ttl=10_000,
            max_entries=32,
        )

        for index in range(33):
            await cache.set(f"album-{index}", {"index": index})

        assert await cache.get("album-0") is None
        assert await cache.get("album-32") == {"index": 32}
        await cache.close()

    asyncio.run(scenario())


def test_cache_tolera_banco_indisponivel(tmp_path, monkeypatch):
    async def scenario():
        cache = MetadataCache(tmp_path / "cache.sqlite3")

        def unavailable(*_args, **_kwargs):
            raise OSError("database unavailable")

        monkeypatch.setattr(cache_module.aiosqlite, "connect", unavailable)

        assert await cache.get("missing") is None
        await cache.set("key", {"value": 1})
        await cache.clear()

    asyncio.run(scenario())


def test_configuracoes_de_cache_usam_defaults_para_valores_invalidos(monkeypatch):
    monkeypatch.setenv("QOBUZ_DL_METADATA_CACHE_TTL", "invalid")
    monkeypatch.setenv("QOBUZ_DL_METADATA_CACHE_MAX", "also-invalid")

    assert cache_module.cache_settings() == (
        cache_module._DEFAULT_TTL,
        cache_module._DEFAULT_MAX_ENTRIES,
    )


def test_configuracoes_de_cache_aceitam_inteiros(monkeypatch):
    monkeypatch.setenv("QOBUZ_DL_METADATA_CACHE_TTL", "300")
    monkeypatch.setenv("QOBUZ_DL_METADATA_CACHE_MAX", "64")

    assert cache_module.cache_settings() == (300, 64)


def test_caminho_de_cache_respeita_override_de_ambiente(monkeypatch, tmp_path):
    override = tmp_path / "custom.sqlite3"
    monkeypatch.setenv("QOBUZ_DL_METADATA_CACHE", f" {override} ")

    assert cache_module.default_cache_path() == str(override)


def test_caminho_de_cache_tem_fallback_se_platformdirs_falhar(monkeypatch, tmp_path):
    import sys

    monkeypatch.delenv("QOBUZ_DL_METADATA_CACHE", raising=False)
    monkeypatch.setattr(cache_module.os.path, "expanduser", lambda _path: str(tmp_path))
    monkeypatch.setitem(sys.modules, "platformdirs", None)

    assert cache_module.default_cache_path() == str(
        tmp_path / ".cache" / "qobuz-dl-ultra" / "metadata.sqlite3"
    )
