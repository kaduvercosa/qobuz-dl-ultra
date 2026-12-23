"""Contratos das fatias restantes de desempenho (offline, determinístico).

Capa por tipo (playlist agrupa por álbum), dedup de ``get_track_url`` e de
metadados, cliente compartilhado do lote, executores dedicados, HEAD
segmentado amostrado, SQLite em lote e save único do MP3. Os tempos ficam
em ``tools/benchmark_desempenho.py``; aqui ficam os comportamentos que a
otimização não pode quebrar.
"""

from __future__ import annotations

import asyncio
import os
import sqlite3
from types import SimpleNamespace

import pytest

from qobuz_dl.api.qopy import Client
from qobuz_dl.biblioteca import historico, indice_biblioteca
from qobuz_dl.downloads import downloader, executors
from qobuz_dl.playlists import playlist_links
from qobuz_dl.rede import http_download as hd

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Capa por tipo: playlist agrupa por álbum
# ---------------------------------------------------------------------------
async def test_capa_playlist_agrupa_por_album(tmp_path, monkeypatch):
    buscas = []

    async def apple_falsa(session, **kwargs):
        buscas.append(kwargs.get("album"))
        await asyncio.sleep(0.01)
        return b"\xff\xd8capa"

    monkeypatch.setattr(downloader, "_try_apple_cover_bytes", apple_falsa)
    cache: dict = {}
    resultados = await asyncio.gather(
        *(
            downloader._get_cover_and_embed(
                "https://cdn/capa.jpg",
                str(tmp_path),
                save_cover=False,
                embed_art=True,
                saved_name="cover.jpg",
                embed_name=f".embed_{faixa}.jpg",
                saved_art_size="org",
                embedded_art_size="org",
                session=None,
                artist="Artista",
                album=f"Álbum {faixa // 4}",
                cache=cache,
                chave_cache=str(faixa // 4),
            )
            for faixa in range(12)
        )
    )
    # 12 faixas de 3 álbuns: 3 buscas, não 12; origem igual para todas.
    assert len(buscas) == 3
    assert set(resultados) == {downloader.COVER_SOURCE_APPLE_LABEL}
    for faixa in range(12):
        assert (tmp_path / f".embed_{faixa}.jpg").read_bytes() == b"\xff\xd8capa"


async def test_capa_falha_nao_fica_cacheada(tmp_path, monkeypatch):
    tentativas = [0]

    async def apple_instavel(session, **kwargs):
        tentativas[0] += 1
        return None if tentativas[0] == 1 else b"\xff\xd8capa"

    async def qobuz_vazia(item, tamanho, session):
        return None

    monkeypatch.setattr(downloader, "_try_apple_cover_bytes", apple_instavel)
    monkeypatch.setattr(downloader, "_fetch_qobuz_cover_bytes", qobuz_vazia)
    cache: dict = {}
    kwargs = dict(
        save_cover=False,
        embed_art=True,
        saved_name="cover.jpg",
        saved_art_size="org",
        embedded_art_size="org",
        session=None,
        artist="Artista",
        album="Álbum",
        cache=cache,
        chave_cache="42",
    )
    primeiro = await downloader._get_cover_and_embed(
        "https://cdn/capa.jpg", str(tmp_path), embed_name=".e1.jpg", **kwargs
    )
    segundo = await downloader._get_cover_and_embed(
        "https://cdn/capa.jpg", str(tmp_path), embed_name=".e2.jpg", **kwargs
    )
    assert primeiro is None
    assert segundo == downloader.COVER_SOURCE_APPLE_LABEL
    assert tentativas[0] == 2


# ---------------------------------------------------------------------------
# Dedup em voo: get_track_url e metadados
# ---------------------------------------------------------------------------
async def test_get_track_url_dedup_em_voo_e_fresco_depois():
    cliente = Client()
    chamadas = []

    async def sem_dedup(id, fmt_id, force_segments=False):
        chamadas.append((id, fmt_id, force_segments))
        await asyncio.sleep(0.01)
        return {"url": f"https://cdn/{len(chamadas)}"}

    cliente._get_track_url_sem_dedup = sem_dedup  # type: ignore[method-assign]
    resultados = await asyncio.gather(*(cliente.get_track_url(1, 27) for _ in range(8)))
    assert len(chamadas) == 1
    assert {r["url"] for r in resultados} == {"https://cdn/1"}
    # Concluído o voo, nada fica cacheado: nova tentativa busca URL fresca.
    resultados[0]["url"] = "mutado"
    novo = await cliente.get_track_url(1, 27)
    assert len(chamadas) == 2
    assert novo["url"] == "https://cdn/2"
    # Tier/segmentos diferentes não compartilham voo.
    await asyncio.gather(
        cliente.get_track_url(1, 7), cliente.get_track_url(1, 27, True)
    )
    assert len(chamadas) == 4


async def test_api_call_metadados_dedup_em_voo_com_copia():
    cliente = Client()
    chamadas = []

    async def sem_dedup(epoint, **kwargs):
        chamadas.append(epoint)
        await asyncio.sleep(0.01)
        return {"id": kwargs.get("id"), "tracks": {"items": [1]}}

    cliente._api_call_sem_dedup = sem_dedup  # type: ignore[method-assign]
    a, b = await asyncio.gather(
        cliente.api_call("album/get", id="9"),
        cliente.api_call("album/get", id="9"),
    )
    assert chamadas == ["album/get"]
    a["tracks"]["items"].append(2)
    assert b["tracks"]["items"] == [1]  # cópia profunda por chamador
    # Escrita nunca é deduplicada.
    await asyncio.gather(
        cliente.api_call("playlist/create", name="x"),
        cliente.api_call("playlist/create", name="x"),
    )
    assert chamadas.count("playlist/create") == 2


# ---------------------------------------------------------------------------
# Cliente compartilhado do lote + executores dedicados
# ---------------------------------------------------------------------------
async def test_cliente_compartilhado_fecha_na_ultima_referencia():
    criados = []
    fechados = []

    def fabrica(**kwargs):
        cliente = SimpleNamespace(is_closed=False, headers={})

        async def aclose():
            fechados.append(cliente)
            cliente.is_closed = True

        cliente.aclose = aclose
        criados.append(cliente)
        return cliente

    adquiridos = [
        hd.adquirir_cliente_compartilhado(headers={"A": "1"}, fabrica=fabrica)
        for _ in range(5)
    ]
    assert len(criados) == 1
    assert all(c is criados[0] and compartilhado for c, compartilhado in adquiridos)
    for cliente, _ in adquiridos[:-1]:
        await hd.liberar_cliente_compartilhado(cliente)
    assert fechados == []  # ainda há referência viva
    await hd.liberar_cliente_compartilhado(adquiridos[-1][0])
    assert fechados == [criados[0]]
    # Headers diferentes = cliente diferente.
    outro, _ = hd.adquirir_cliente_compartilhado(headers={"A": "2"}, fabrica=fabrica)
    assert outro is not criados[0]
    await hd.liberar_cliente_compartilhado(outro)


async def test_executores_dedicados_tetos_e_contexto():
    assert executors.tetos_executores() == {
        "escrita": 8,
        "pos": 8,
        "scan": 4,
        "letras": 3,
    }
    assert executors.executor_dedicado("escrita") is executors.escrita_executor()
    assert executors.executor_dedicado("scan") is executors.scan_executor()
    assert await executors.rodar("scan", lambda a, b=0: a + b, 2, b=3) == 5
    with pytest.raises(ValueError):
        executors.executor_dedicado("inexistente")


# ---------------------------------------------------------------------------
# HEAD segmentado amostrado/estimado
# ---------------------------------------------------------------------------
def test_head_segmentado_amostra_e_estimativa():
    assert downloader._segmentos_para_amostrar(3) == [0, 1, 2, 3]
    amostra = downloader._segmentos_para_amostrar(200)
    assert len(amostra) <= downloader.HEAD_AMOSTRA_MAX
    assert amostra[0] == 0 and amostra[-1] == 200
    # Segmentos de mídia uniformes: estimativa exata.
    tamanhos = {0: 100, 1: 50, 2: 1000, 100: 1000, 199: 1000, 200: 400}
    esperado = 100 + 50 + 1000 * 198 + 400
    assert downloader._estimar_total_segmentos(200, tamanhos) == esperado
    assert downloader._estimar_total_segmentos(200, {}) == 0
    # Faixa curta: total exato da soma.
    assert downloader._estimar_total_segmentos(2, {0: 1, 1: 2, 2: 3}) == 6


# ---------------------------------------------------------------------------
# SQLite em lote
# ---------------------------------------------------------------------------
def test_historico_registrar_lote(tmp_path):
    db = str(tmp_path / "qobuz_dl.db")
    registros = [
        (str(i), "us-um7-17-03861", f"Faixa {i}", "Artista", "FLAC", 24, 96, "/m")
        for i in range(20)
    ]
    assert historico.registrar_lote(db, registros) == 20
    assert historico.registrar_lote(db, []) == 0
    with sqlite3.connect(db) as conn:
        total, isrc = conn.execute(
            "SELECT COUNT(*), MIN(isrc) FROM track_history"
        ).fetchone()
    assert total == 20
    assert isrc == "USUM71703861"


def test_indice_atualizar_paralelo_e_lote(tmp_path):
    raiz = tmp_path / "musica"
    raiz.mkdir()
    for i in range(30):
        (raiz / f"{i:02d}.flac").write_bytes(b"x" * (100 + i))
    indice = str(tmp_path / "track_index.db")
    stats = indice_biblioteca.atualizar(
        raiz,
        indice,
        ler_id=lambda caminho: os.path.basename(caminho),
        ler_info=lambda caminho: ("flac", 24, 96.0),
    )
    assert stats == {"total": 30, "lidos": 30, "removidos": 0}
    # Segunda passada: nada mudou, nada é relido.
    stats = indice_biblioteca.atualizar(
        raiz,
        indice,
        ler_id=lambda caminho: "outro",
        ler_info=lambda caminho: ("flac", 16, 44.1),
    )
    assert stats == {"total": 30, "lidos": 0, "removidos": 0}
    (raiz / "00.flac").unlink()
    stats = indice_biblioteca.atualizar(
        raiz, indice, ler_id=lambda c: None, ler_info=lambda c: None
    )
    assert stats["removidos"] == 1


def test_playlist_register_tracks_em_lote(tmp_path):
    db = str(tmp_path / "qobuz_dl.db")
    with sqlite3.connect(db) as conn:
        conn.execute(
            "CREATE TABLE downloads (id TEXT, media_type TEXT, quality INTEGER, "
            "file_format TEXT, quality_met INTEGER, bit_depth TEXT, "
            "sampling_rate TEXT, saved_path TEXT, url TEXT, release_date TEXT, "
            "status TEXT, artist TEXT, album TEXT, "
            "PRIMARY KEY (id, media_type, quality))"
        )
    arquivos = {}
    for i in range(15):
        caminho = tmp_path / f"{i}.flac"
        caminho.write_bytes(b"x")
        arquivos[str(i)] = str(caminho)
    reg = {"quality": 27, "file_format": "FLAC", "artist": "A", "album": "B"}
    assert playlist_links._db_register_tracks(db, arquivos, reg) == 15
    # De novo: caminho antigo válido (leitor confirma) não atualiza nem insere.
    assert (
        playlist_links._db_register_tracks(
            db, arquivos, reg, reader=lambda p: os.path.basename(p).split(".")[0]
        )
        == 0
    )
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM downloads").fetchone()[0] == 15


# ---------------------------------------------------------------------------
# Save único do MP3 (tags + capa num save só)
# ---------------------------------------------------------------------------
def test_tag_mp3_save_unico_com_capa(tmp_path, monkeypatch):
    from mutagen.id3 import ID3

    from qobuz_dl.tags import metadata

    # MP3 mínimo: frame MPEG válido o bastante para o mutagen gravar ID3.
    mp3 = tmp_path / "faixa.mp3"
    mp3.write_bytes(b"\xff\xfb\x90\x00" + b"\x00" * 417)
    capa = tmp_path / "embed_cover.jpg"
    capa.write_bytes(b"\xff\xd8\xff\xe0" + b"capa" * 32)

    # Um save só no objeto aberto (sessão local): conta o save do ID3.
    import mutagen.id3 as id3_mod

    saves = []
    original_save = id3_mod.ID3.save

    def contando(self, *args, **kwargs):
        saves.append(1)
        return original_save(self, *args, **kwargs)

    monkeypatch.setattr(id3_mod.ID3, "save", contando)
    item = {
        "id": 1,
        "title": "Faixa",
        "track_number": 1,
        "media_number": 1,
        "duration": 200,
        "performer": {"name": "Artista"},
        "album": {
            "id": "alb1",
            "title": "Álbum",
            "tracks_count": 10,
            "media_count": 1,
            "artist": {"name": "Artista"},
            "release_date_original": "2020-01-01",
        },
    }
    destino = tmp_path / "final.mp3"
    metadata.tag_mp3(
        str(mp3),
        str(tmp_path),
        str(destino),
        item,
        item["album"],
        istrack=True,
        em_image=True,
        embed_cover_path=str(capa),
        cover_source="Qobuz",
    )
    # Um save só (tags + capa + links no mesmo objeto); APIC presente.
    assert len(saves) == 1
    audio = ID3(str(destino))
    assert any(chave.startswith("APIC") for chave in audio.keys())


def test_cliente_compartilhado_nao_reusa_loop_fechado():
    """Loop novo não recebe cliente de loop fechado (id reutilizado)."""
    import asyncio as _asyncio

    from qobuz_dl.rede.http_download import adquirir_cliente_compartilhado

    criados = []

    def fabrica(**kwargs):
        cliente = object()
        criados.append(cliente)
        return cliente

    async def adquirir():
        return adquirir_cliente_compartilhado(
            headers={"X-Teste": "loop"}, fabrica=fabrica
        )[0]

    primeiro = _asyncio.run(adquirir())  # referência nunca devolvida
    segundo = _asyncio.run(adquirir())
    assert segundo is not primeiro
    assert len(criados) == 2
