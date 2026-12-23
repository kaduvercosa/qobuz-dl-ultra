"""Desempenho dos outros modos: cache de pasta, inventário único e lote.

Contratos: destino escolhido não muda (colisão/artista/qualidade),
inventário deriva o mesmo que os walks antigos, lote SQLite tem a
mesma semântica do item a item e o cache persistente do MusicBrainz
só existe com opt-in e nunca guarda erro.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from types import SimpleNamespace

import pytest

from qobuz_dl.auxiliares import doctor, plataforma
from qobuz_dl.biblioteca import (
    favorites_sync,
    historico,
    indice_biblioteca,
    library_cleanup,
    library_report,
)
from qobuz_dl.biblioteca import inventario as inv
from qobuz_dl.biblioteca.db import create_db, registrar_downloads_lote
from qobuz_dl.biblioteca.faixa_existente import linhas_das_faixas
from qobuz_dl.biblioteca.library_db import LibraryDB
from qobuz_dl.downloads import downloader
from qobuz_dl.downloads.download_utils import process_folder_format_with_subdirs

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _cache_limpo():
    plataforma.limpar_cache_pastas()
    yield
    plataforma.limpar_cache_pastas()


# ---------------------------------------------------------------------------
# Cache de listagem de pasta
# ---------------------------------------------------------------------------
def _envelhecer(pasta):
    """Mtime antigo: assinatura confiável (pasta recém-mexida relista)."""
    antigo = time.time() - 60
    os.utime(pasta, (antigo, antigo))


def test_cache_pasta_relista_so_quando_assinatura_muda(tmp_path, monkeypatch):
    (tmp_path / "Artista").mkdir()
    _envelhecer(tmp_path)
    chamadas = []
    scandir_real = os.scandir

    def scandir_contando(caminho):
        chamadas.append(str(caminho))
        return scandir_real(caminho)

    monkeypatch.setattr(plataforma.os, "scandir", scandir_contando)
    for _ in range(5):
        assert plataforma.nomes_pasta_cacheados(str(tmp_path)) == ("Artista",)
    assert len(chamadas) == 1
    # Criar entrada muda a assinatura: próxima leitura relista.
    (tmp_path / "Outro").mkdir()
    assert set(plataforma.nomes_pasta_cacheados(str(tmp_path))) == {
        "Artista",
        "Outro",
    }
    assert len(chamadas) == 2
    # Invalidação explícita força relistar mesmo sem mudança.
    plataforma.invalidar_cache_pasta(str(tmp_path))
    plataforma.nomes_pasta_cacheados(str(tmp_path))
    assert len(chamadas) == 3
    assert plataforma.nomes_pasta_cacheados(str(tmp_path / "nada")) is None


def test_cache_pasta_recente_relista_e_enxerga_entrada_nova(tmp_path):
    # Mtime grosseiro (Windows/FAT): criar entrada logo depois de
    # listar pode não mudar a assinatura; pasta recém-mexida relista
    # em vez de devolver a listagem velha (CI Windows do PR #99).
    (tmp_path / "Artista").mkdir()
    assert plataforma.nomes_pasta_cacheados(str(tmp_path)) == ("Artista",)
    assinatura = os.stat(tmp_path)
    (tmp_path / "Outro").mkdir()
    # Simula o carimbo repetido: assinatura idêntica à da 1ª listagem.
    os.utime(tmp_path, ns=(assinatura.st_atime_ns, assinatura.st_mtime_ns))
    assert set(plataforma.nomes_pasta_cacheados(str(tmp_path))) == {
        "Artista",
        "Outro",
    }


def test_renderizar_formato_nao_relista_raiz_e_mantem_colisao(tmp_path, monkeypatch):
    (tmp_path / "artista").mkdir()
    _envelhecer(tmp_path)
    chamadas = []
    scandir_real = os.scandir

    def scandir_contando(caminho):
        chamadas.append(str(caminho))
        return scandir_real(caminho)

    monkeypatch.setattr(plataforma.os, "scandir", scandir_contando)
    attrs = {"artist": "Artista", "album": "Disco"}
    resultados = [
        process_folder_format_with_subdirs("{artist}/{album}", attrs, str(tmp_path))
        for _ in range(4)
    ]
    # Colisão case-insensitive com "artista" existente: sufixo, como antes.
    assert resultados == [os.path.join(str(tmp_path), "Artista (2)", "Disco")] * 4
    assert len(chamadas) == 1


def test_pasta_existente_do_album_uma_listagem_para_quatro_sufixos(
    tmp_path, monkeypatch
):
    (tmp_path / "Disco [FLAC 24]").mkdir()
    _envelhecer(tmp_path)
    chamadas = []
    scandir_real = os.scandir

    def scandir_contando(caminho):
        chamadas.append(str(caminho))
        return scandir_real(caminho)

    monkeypatch.setattr(plataforma.os, "scandir", scandir_contando)
    for sufixo in ("", " [123]", " [123] (2)", " [123] (3)"):
        achada = downloader._pasta_existente_do_album(
            str(tmp_path), f"Disco{sufixo} [FLAC 24/96]"
        )
        if not sufixo:
            assert achada == str(tmp_path / "Disco [FLAC 24]")
    assert len(chamadas) == 1


# ---------------------------------------------------------------------------
# Inventário único
# ---------------------------------------------------------------------------
def _arvore(tmp_path):
    (tmp_path / "Artista" / "Disco").mkdir(parents=True)
    (tmp_path / "Artista" / "Disco" / "01.flac").write_bytes(b"a" * 10)
    (tmp_path / "Artista" / "Disco" / "01.lrc").write_text("[00:01] letra")
    (tmp_path / "Artista" / "Disco" / "02.mp3").write_bytes(b"b" * 5)
    (tmp_path / "vazia" / "dentro").mkdir(parents=True)
    velho = tmp_path / "Artista" / "Disco" / "03.flac.part"
    velho.write_bytes(b"x")
    antigo = time.time() - 48 * 3600
    os.utime(velho, (antigo, antigo))
    return velho


def test_inventario_deriva_audio_vazias_temporarios_e_lrc(tmp_path):
    velho = _arvore(tmp_path)
    inventario = inv.inventariar(str(tmp_path))
    audios = inventario.arquivos_audio()
    assert sorted(os.path.basename(a) for a in audios) == ["01.flac", "02.mp3"]
    assert inventario.pastas_vazias() == [
        str(tmp_path / "vazia" / "dentro"),
        str(tmp_path / "vazia"),
    ]
    from qobuz_dl import fileio

    assert inv.temporarios_abandonados(
        inventario, max_age_seconds=24 * 3600, patterns=fileio.STALE_PATTERNS
    ) == [str(velho)]
    assert inventario.stems_com_lrc() == {str(tmp_path / "Artista" / "Disco" / "01")}
    # Pasta que só tem o temporário conta vazia quando ele é ignorado.
    assert str(tmp_path / "Artista" / "Disco") not in inventario.pastas_vazias(
        frozenset({str(velho)})
    )


def test_inventario_nao_segue_link_de_pasta(tmp_path):
    fora = tmp_path / "fora"
    fora.mkdir()
    (fora / "01.flac").write_bytes(b"x")
    raiz = tmp_path / "raiz"
    raiz.mkdir()
    try:
        os.symlink(fora, raiz / "atalho", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlink indisponível")
    inventario = inv.inventariar(str(raiz))
    assert inventario.arquivos_audio() == []
    atalho = [e for e in inventario.entradas if e.nome == "atalho"][0]
    assert atalho.eh_pasta and atalho.eh_link
    assert inventario.pastas_vazias() == []


async def test_cleanup_uma_varredura_e_fora_do_loop(tmp_path, monkeypatch):
    _arvore(tmp_path)
    chamadas = []
    inventariar_real = library_cleanup.inventariar

    def contando(raiz):
        chamadas.append(raiz)
        return inventariar_real(raiz)

    monkeypatch.setattr(library_cleanup, "inventariar", contando)
    args = SimpleNamespace(apagar=False, idade=None)
    assert await library_cleanup.cmd_cleanup(args, directory=str(tmp_path)) == 0
    assert len(chamadas) == 1


def test_doctor_inventario_sentinelas_igual_ao_caminho_antigo(tmp_path):
    album = tmp_path / "Artista" / "Disco"
    album.mkdir(parents=True)
    (album / "01.flac").write_bytes(b"x")
    (album / ".streamrip.json").write_text(
        json.dumps(
            {
                "source": "qobuz",
                "album_id": "123",
                "tracks_count": 1,
                "tracks_downloaded": 1,
                "tracks": [{"id": "9", "success": True}],
            }
        )
    )
    quebrado = tmp_path / "Artista" / "Quebrado"
    quebrado.mkdir()
    (quebrado / ".streamrip.json").write_text("{invalido")
    inventario = inv.inventariar(str(tmp_path))
    com_inventario = doctor.check_sentinels(str(tmp_path), inventario=inventario)
    sem_inventario = doctor.check_sentinels(str(tmp_path))
    assert com_inventario == sem_inventario
    assert com_inventario[0].level == doctor.WARN
    assert "1 válida(s) lidas, 1 com problema" in com_inventario[0].detail
    # check_directory pelo mesmo inventário.
    checagens = doctor.check_directory(str(tmp_path), inventario=inventario)
    assert checagens[0].level == doctor.PASS


def test_relatorio_ids_no_mesmo_parse(tmp_path, monkeypatch):
    # FLAC mínimo real via mutagen: escreve tags e lê de volta.
    from mutagen.flac import FLAC

    caminho = tmp_path / "01.flac"
    # Cabeçalho FLAC mínimo (fLaC + STREAMINFO) aceito pelo mutagen.
    streaminfo = (
        (4096).to_bytes(2, "big")
        + (4096).to_bytes(2, "big")
        + bytes(6)
        + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    caminho.write_bytes(b"fLaC" + bytes([0x80]) + (34).to_bytes(3, "big") + streaminfo)
    audio = FLAC(str(caminho))
    audio["TITLE"] = "Faixa"
    audio["ARTIST"] = "Artista"
    audio["ALBUM"] = "Disco"
    audio["QOBUZTRACKID"] = "111"
    audio["QOBUZALBUMID"] = "AAA"
    audio.save()

    aberturas = []
    flac_real = FLAC

    class _FLACContando(flac_real):
        def __init__(self, *a, **k):
            aberturas.append(a)
            super().__init__(*a, **k)

    monkeypatch.setattr("mutagen.flac.FLAC", _FLACContando)
    registro = library_report.inspect_file(str(caminho))
    assert registro["track_id"] == "111"
    assert registro["album_id"] == "AAA"
    assert len(aberturas) == 1


# ---------------------------------------------------------------------------
# SQLite em lote
# ---------------------------------------------------------------------------
def test_catalogo_lote_mesma_semantica_do_item_a_item(tmp_path):
    lib = LibraryDB(str(tmp_path / "library.db"))
    itens = [
        {
            "source_album_id": str(i),
            "title": f"Disco {i}",
            "artist": "Artista",
            "track_count": 10,
            "genre": None,
        }
        for i in range(50)
    ]
    ids = lib.upsert_albums_lote("qobuz", itens)
    assert len(ids) == 50 and len(set(ids)) == 50
    # Reupsert com título vazio não apaga; removido volta a ativo.
    lib.mark_removed("qobuz", [])
    lib.upsert_albums_lote(
        "qobuz",
        [{"source_album_id": "1", "title": "", "artist": "", "genre": "Rock"}],
    )
    album = lib.get_album_by_source_id("qobuz", "1")
    assert album["title"] == "Disco 1"
    assert album["genre"] == "Rock"
    assert album["removed_from_service"] == 0
    # Consulta por IDs e filtrada no SQL.
    achados = lib.get_albums_por_ids("qobuz", ["3", "1", "999"])
    assert [a["source_album_id"] for a in achados] == ["1", "3"]
    faltantes = lib.get_albums_filtrados("qobuz", status_diferente="complete", limit=5)
    assert len(faltantes) == 5
    assert lib.get_albums_filtrados("qobuz", limit=0) == []
    lib.update_status_lote(ids[:3], "queued")
    assert len(lib.stuck_albums()) == 3


async def test_favoritos_refresh_em_lote(tmp_path):
    lib = LibraryDB(str(tmp_path / "library.db"))
    itens = [
        {
            "id": i,
            "title": f"Disco {i}",
            "artist": {"name": "Artista"},
            "tracks_count": 3,
        }
        for i in range(30)
    ]

    class Cliente:
        async def get_all_favorites(self, tipo, *, page_size, max_pages):
            return itens, len(itens)

    resultado = await favorites_sync.refresh_library(lib, Cliente())
    assert resultado["new"] == 30 and resultado["total"] == 30
    resultado = await favorites_sync.refresh_library(lib, Cliente())
    assert resultado["new"] == 0
    alvos = favorites_sync.pick_download_targets(lib, missing=True, limit=4)
    assert len(alvos) == 4


def test_dedup_lote_upsert_estreito(tmp_path):
    db = str(tmp_path / "qobuz_dl.db")
    create_db(db)
    registros = [
        {
            "item_id": str(i),
            "media_type": "track",
            "quality": 27,
            "file_format": "FLAC",
            "quality_met": 1,
            "bit_depth": "24",
            "sampling_rate": "96",
            "saved_path": f"/m/{i}.flac",
            "artist": "Artista",
            "album": "Disco",
        }
        for i in range(40)
    ]
    assert registrar_downloads_lote(db, registros) == 40
    # Campo omitido não apaga o gravado.
    registrar_downloads_lote(
        db,
        [{"item_id": "1", "media_type": "track", "quality": 27, "album": "Novo"}],
    )
    conn = sqlite3.connect(db)
    try:
        linha = conn.execute(
            "SELECT saved_path, artist, album FROM downloads WHERE id='1'"
        ).fetchone()
        total = conn.execute("SELECT COUNT(*) FROM downloads").fetchone()[0]
    finally:
        conn.close()
    assert linha == ("/m/1.flac", "Artista", "Novo")
    assert total == 40
    linhas = linhas_das_faixas(db, ["1", "2", "999"])
    assert len(linhas["1"]) == 1 and len(linhas["2"]) == 1
    assert linhas["999"] == []


def test_historico_resumo_uma_conexao_e_total_no_sql(tmp_path):
    db = str(tmp_path / "qobuz_dl.db")
    create_db(db)
    for track_id, isrc in (
        ("1", "BRXXX0000001"),
        ("1", "BRXXX0000001"),
        ("2", "BRXXX0000001"),
    ):
        historico.registrar(
            db, track_id, isrc, "Faixa", "Artista", "FLAC", "24", "96", "/m"
        )
    resumo = historico.resumo(db, 10)
    assert resumo["tem_historico"] is True
    assert resumo["total_repetidas"] == 1
    assert resumo["repetidas"][0].track_id == "1"
    assert resumo["repetidas"][0].vezes == 2
    assert resumo["isrc_com_ids_diferentes"] == 1
    assert historico.total_de_repetidas(db) == 1


def test_indice_consultar_lote(tmp_path):
    indice = str(tmp_path / "track_index.db")
    raiz = tmp_path / "musica"
    raiz.mkdir()
    for nome in ("a.flac", "b.flac"):
        (raiz / nome).write_bytes(b"x")
    ids = {"a.flac": "111", "b.flac": "222"}
    indice_biblioteca.atualizar(
        str(raiz),
        indice,
        lambda c: ids[os.path.basename(c)],
        lambda c: ("flac", 24, 96.0),
    )
    achados = indice_biblioteca.consultar_lote(indice, ["111", "222", "999"])
    assert len(achados["111"]) == 1
    assert achados["111"][0].bits == 24
    assert achados["999"] == []


async def test_cache_metadados_lote_e_conexao_reutilizada(tmp_path):
    from qobuz_dl.metadata_cache import MetadataCache

    cache = MetadataCache(tmp_path / "cache.sqlite3", ttl=60)
    try:
        await cache.set_many({f"k{i}": {"v": i} for i in range(20)})
        achados = await cache.get_many([f"k{i}" for i in range(20)] + ["nada"])
        assert len(achados) == 20
        assert achados["k7"] == {"v": 7}
        assert await cache.get("k3") == {"v": 3}
    finally:
        await cache.close()


# ---------------------------------------------------------------------------
# MusicBrainz persistente opt-in
# ---------------------------------------------------------------------------
async def test_musicbrainz_cache_persistente_opt_in(tmp_path, monkeypatch):
    from qobuz_dl import musicbrainz as mb

    caminho = str(tmp_path / "mb.sqlite3")
    monkeypatch.setenv("QOBUZ_DL_MUSICBRAINZ_CACHE_PATH", caminho)
    chamadas = []

    async def nucleo_falso(**kwargs):
        chamadas.append(kwargs["isrc"])
        return {"track": "t1", "album": "a1", "artist": "r1"}

    monkeypatch.setattr(mb._nucleo, "lookup_matching", nucleo_falso)
    kwargs = dict(
        isrc="BRXXX0000001", title="Faixa", album="Disco", artists=("Artista",)
    )
    assert (await mb.lookup_matching(**kwargs))["track"] == "t1"
    assert (await mb.lookup_matching(**kwargs))["track"] == "t1"
    assert len(chamadas) == 1  # segunda veio do cache persistente


async def test_musicbrainz_erro_nunca_cacheado_e_negativo_com_prazo(
    tmp_path, monkeypatch
):
    from qobuz_dl import musicbrainz as mb

    caminho = str(tmp_path / "mb.sqlite3")
    monkeypatch.setenv("QOBUZ_DL_MUSICBRAINZ_CACHE_PATH", caminho)
    mb._MB_MATCH_CACHE.clear()
    chamadas = []

    async def nucleo_erro(**kwargs):
        chamadas.append(1)
        return None  # erro: núcleo não cacheia

    monkeypatch.setattr(mb._nucleo, "lookup_matching", nucleo_erro)
    kwargs = dict(
        isrc="BRXXX0000002", title="Faixa", album="Disco", artists=("Artista",)
    )
    assert await mb.lookup_matching(**kwargs) is None
    assert await mb.lookup_matching(**kwargs) is None
    assert len(chamadas) == 2  # erro não virou negativo persistente

    async def nucleo_negativo(**kwargs):
        chamadas.append(1)
        chave = (
            kwargs["isrc"],
            kwargs["title"],
            "",
            kwargs["album"],
            "",
            tuple(kwargs["artists"]),
            "",
            "",
            None,
        )
        mb._MB_MATCH_CACHE[chave] = None  # resposta válida sem match
        return None

    monkeypatch.setattr(mb._nucleo, "lookup_matching", nucleo_negativo)
    assert await mb.lookup_matching(**kwargs) is None
    mb._MB_MATCH_CACHE.clear()  # sessão nova: negativo vem do disco
    assert await mb.lookup_matching(**kwargs) is None
    assert len(chamadas) == 3


async def test_musicbrainz_sem_opt_in_nao_cria_arquivo(tmp_path, monkeypatch):
    from qobuz_dl import musicbrainz as mb

    monkeypatch.delenv("QOBUZ_DL_MUSICBRAINZ_CACHE", raising=False)
    monkeypatch.delenv("QOBUZ_DL_MUSICBRAINZ_CACHE_PATH", raising=False)
    assert mb._caminho_cache_persistente() is None
    assert not list(tmp_path.iterdir())
