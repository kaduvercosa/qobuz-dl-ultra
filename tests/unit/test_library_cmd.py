"""Testes da camada de terminal (scan / library / sync-favorites)."""

import asyncio
import json
import sqlite3
import sys
from types import SimpleNamespace

import pytest
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from qobuz_dl.library_db import LibraryDB

from qobuz_dl import library_cmd as lc
from qobuz_dl import library_scan as ls
from qobuz_dl import sentinel as sn


@pytest.fixture(autouse=True)
def sem_mutagen(monkeypatch):
    monkeypatch.setattr(ls, "_read_tags", lambda p, *_a: {})


@pytest.fixture
def lib(tmp_path):
    return LibraryDB(tmp_path / "l.db")


def _args(**kw):
    base = dict(
        DIR=None,
        dry_run=False,
        no_sentinel=False,
        no_adopt=False,
        no_review=True,
        rescan=False,
        max_depth=4,
        fuzzy_threshold=0.85,
        json=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _pasta(root, rel, n=1):
    p = root / rel
    p.mkdir(parents=True)
    for i in range(n):
        (p / f"{i}.flac").write_bytes(b"x")
    return p


def _review_record(path, issues=()):
    return {
        "path": str(path),
        "folder": str(path.parent),
        "file": path.name,
        "artist": "Artista",
        "album": "Álbum",
        "title": "Faixa",
        "cover": None,
        "track_id": "",
        "album_id": "",
        "issues": list(issues),
    }


def test_scan_escreve_json_e_retorna_zero(tmp_path, lib):
    lib.upsert_album("qobuz", "1", "B", "A")
    _pasta(tmp_path / "m", "A - B")
    _pasta(tmp_path / "m", "Sem - Match")
    out = tmp_path / "r.json"
    rc = asyncio.run(
        lc.cmd_scan(
            _args(DIR=str(tmp_path / "m"), json=str(out)),
            directory="x",
            downloads_db=None,
            lib=lib,
        )
    )
    assert rc == 0 and out.exists()
    assert lib.get_album_by_source_id("qobuz", "1")["download_status"] == "complete"


def test_scan_pasta_inexistente(tmp_path, lib):
    rc = asyncio.run(
        lc.cmd_scan(_args(DIR=str(tmp_path / "nada")), directory="x", lib=lib)
    )
    assert rc == 1


def test_scan_dedup_writer_chamado(tmp_path, lib, monkeypatch):
    chamadas = []

    async def fake_writer(album, folder, meta):
        chamadas.append(album["source_album_id"])

    monkeypatch.setattr(lc, "_make_dedup_writer", lambda db, q: fake_writer)
    lib.upsert_album("qobuz", "1", "B", "A")
    _pasta(tmp_path / "m", "A - B")
    asyncio.run(
        lc.cmd_scan(
            _args(DIR=str(tmp_path / "m")), directory="x", downloads_db="db", lib=lib
        )
    )
    assert chamadas == ["1"]


def test_library_acoes(tmp_path, lib, capsys):
    a = lib.upsert_album("qobuz", "1", "B", "A")
    lib.update_status(a, "downloading")
    run = lambda **kw: asyncio.run(
        lc.cmd_library(
            SimpleNamespace(TARGET=None, limit=None, fix=False, dry_run=False, **kw),
            directory=str(tmp_path),
            lib=lib,
        )
    )
    assert run(action="status") == 0
    assert run(action="missing") == 0
    assert run(action="history") == 0
    assert run(action="reset-stuck") == 0
    assert lib.get_album(a)["download_status"] == "not_downloaded"
    assert "A - B" in capsys.readouterr().out


def test_library_unmark_e_reconcile(tmp_path, lib):
    a = lib.upsert_album("qobuz", "1", "B", "A")
    pasta = _pasta(tmp_path, "A - B")
    ls.mark_album_downloaded(lib, a, folder=pasta)
    ns = lambda **kw: SimpleNamespace(limit=None, fix=False, dry_run=False, **kw)
    assert (
        asyncio.run(
            lc.cmd_library(ns(action="unmark", TARGET="1"), directory="x", lib=lib)
        )
        == 0
    )
    assert not sn.has_sentinel(pasta)
    assert (
        asyncio.run(
            lc.cmd_library(ns(action="unmark", TARGET="999"), directory="x", lib=lib)
        )
        == 1
    )
    assert (
        asyncio.run(
            lc.cmd_library(
                ns(action="reconcile", TARGET=str(tmp_path)), directory="x", lib=lib
            )
        )
        == 0
    )


def test_library_review_json_e_somente_leitura(tmp_path, monkeypatch, capsys):
    from qobuz_dl import fileio, library_cleanup, library_report

    music = tmp_path / "01.flac"
    original = b"audio must stay untouched"
    music.write_bytes(original)
    monkeypatch.setattr(
        library_report,
        "scan_directory",
        lambda root: [
            {
                "path": str(music),
                "folder": str(tmp_path),
                "file": music.name,
                "artist": "Artista",
                "album": "Álbum",
                "title": "Faixa",
                "cover": None,
                "track_id": "",
                "album_id": "",
                "issues": ["no_lyrics"],
            }
        ],
    )
    monkeypatch.setattr(fileio, "cleanup_stale_parts", lambda *a, **k: [])
    monkeypatch.setattr(library_cleanup, "pastas_vazias", lambda *a, **k: [])
    monkeypatch.setattr(lc, "library_db_path", lambda: str(tmp_path / "library.db"))
    report = tmp_path / "review.html"
    args = SimpleNamespace(
        action="review",
        TARGET=str(tmp_path),
        json=True,
        report=str(report),
        duplicates=False,
        catalog=True,
    )

    assert asyncio.run(lc.cmd_library(args, directory=str(tmp_path))) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["problemas"] == {"no_lyrics": 1}
    assert result["temporarios_abandonados"] == []
    assert result["relatorio"] == str(report)
    assert result["catalogo"] == {"status": "catalogo_local_ausente"}
    assert "Temporários antigos" in report.read_text(encoding="utf-8")
    assert music.read_bytes() == original
    assert not (tmp_path / "library.db").exists()


def test_catalogo_de_review_abre_sqlite_em_modo_so_leitura(tmp_path):
    database = tmp_path / "biblioteca local.db"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE albums (source TEXT, artist TEXT, title TEXT)")
        connection.execute("INSERT INTO albums VALUES ('qobuz', 'Artista', 'Álbum')")
    original = database.read_bytes()

    rows = lc._ReadOnlyLibraryIndex(str(database)).get_all_albums_for_index()

    assert rows == [{"source": "qobuz", "artist": "Artista", "title": "Álbum"}]
    assert database.read_bytes() == original
    assert not (tmp_path / "biblioteca local.db-wal").exists()
    assert not (tmp_path / "biblioteca local.db-shm").exists()


def test_library_review_compara_catalogo_sem_aplicar(tmp_path, monkeypatch, capsys):
    from qobuz_dl import fileio, library_cleanup, library_report

    audio = tmp_path / "01.flac"
    audio.write_bytes(b"fixture")
    database = tmp_path / "library.db"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE albums (source TEXT, artist TEXT, title TEXT)")
    original = database.read_bytes()
    monkeypatch.setattr(
        library_report,
        "scan_directory",
        lambda _: [
            {
                "path": str(audio),
                "folder": str(tmp_path),
                "file": audio.name,
                "artist": "Artista",
                "album": "Álbum",
                "title": "Faixa",
                "cover": None,
                "track_id": "",
                "album_id": "",
                "issues": [],
            }
        ],
    )
    monkeypatch.setattr(fileio, "cleanup_stale_parts", lambda *a, **k: [])
    monkeypatch.setattr(library_cleanup, "pastas_vazias", lambda *a, **k: [])
    monkeypatch.setattr(lc, "library_db_path", lambda: str(database))
    captured = {}

    async def fake_scan(catalog, root, **kwargs):
        captured["catalog"] = catalog
        captured["kwargs"] = kwargs
        return {
            "scanned": 1,
            "auto_matched": [],
            "adopted": [],
            "review": [],
            "unmatched": [],
            "incomplete": [],
        }

    monkeypatch.setattr(lc, "run_scan", fake_scan)
    args = SimpleNamespace(
        action="review",
        TARGET=str(tmp_path),
        json=True,
        report=None,
        duplicates=False,
        catalog=True,
    )

    assert asyncio.run(lc.cmd_library(args, directory=str(tmp_path))) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["catalogo"]["pastas_analisadas"] == 1
    assert isinstance(captured["catalog"], lc._ReadOnlyLibraryIndex)
    assert captured["kwargs"]["apply"] is False
    assert captured["kwargs"]["sentinel_enabled"] is False
    assert captured["kwargs"]["adopt_unknown"] is False
    assert database.read_bytes() == original


def test_catalogo_read_only_filtra_por_origem(tmp_path):
    database = tmp_path / "biblioteca.db"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE albums (source TEXT, artist TEXT, title TEXT)")
        connection.executemany(
            "INSERT INTO albums VALUES (?, ?, ?)",
            [
                ("qobuz", "Artista Q", "Álbum Q"),
                ("tidal", "Artista T", "Álbum T"),
            ],
        )

    rows = lc._ReadOnlyLibraryIndex(str(database)).get_all_albums_for_index("tidal")

    assert rows == [{"source": "tidal", "artist": "Artista T", "title": "Álbum T"}]


def test_library_review_pasta_inexistente(tmp_path, capsys):
    args = SimpleNamespace(action="review", TARGET=str(tmp_path / "ausente"))

    assert asyncio.run(lc.cmd_library(args, directory=str(tmp_path))) == 1
    assert "Pasta não encontrada" in capsys.readouterr().out


def test_library_review_pasta_sem_faixas(tmp_path, monkeypatch, capsys):
    from qobuz_dl import library_report

    monkeypatch.setattr(library_report, "scan_directory", lambda _root: [])
    args = SimpleNamespace(action="review", TARGET=str(tmp_path))

    assert asyncio.run(lc.cmd_library(args, directory=str(tmp_path))) == 1
    assert "Nenhum arquivo" in capsys.readouterr().out


def test_library_review_inclui_duplicatas_no_json(tmp_path, monkeypatch, capsys):
    from qobuz_dl import library_report, sync

    first = tmp_path / "01.flac"
    second = tmp_path / "02.flac"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    monkeypatch.setattr(
        library_report, "scan_directory", lambda _root: [_review_record(first)]
    )

    async def duplicates(_root):
        return {"same-track": [str(first), str(second)]}

    monkeypatch.setattr(sync, "find_duplicate_tracks", duplicates)
    args = SimpleNamespace(
        action="review",
        TARGET=str(tmp_path),
        json=True,
        duplicates=True,
        catalog=False,
        report=None,
    )

    assert asyncio.run(lc.cmd_library(args, directory=str(tmp_path))) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["duplicatas"] == [["01.flac", "02.flac"]]


def test_library_review_catalogo_com_erro_sqlite(tmp_path, monkeypatch, capsys):
    from qobuz_dl import fileio, library_cleanup, library_report

    audio = tmp_path / "01.flac"
    audio.write_bytes(b"fixture")
    database = tmp_path / "library.db"
    database.touch()
    monkeypatch.setattr(
        library_report, "scan_directory", lambda _root: [_review_record(audio)]
    )
    monkeypatch.setattr(fileio, "cleanup_stale_parts", lambda *a, **k: [])
    monkeypatch.setattr(library_cleanup, "pastas_vazias", lambda *a, **k: [])
    monkeypatch.setattr(lc, "library_db_path", lambda: str(database))

    async def fail_scan(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(lc, "run_scan", fail_scan)
    args = SimpleNamespace(
        action="review",
        TARGET=str(tmp_path),
        json=True,
        duplicates=False,
        catalog=True,
        report=None,
    )

    assert asyncio.run(lc.cmd_library(args, directory=str(tmp_path))) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["catalogo"] == {"status": "erro_de_leitura: database is locked"}


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (FileExistsError("exists"), "já existe"),
        (PermissionError("denied"), "Não foi possível gravar"),
    ],
)
def test_library_review_reporta_falha_ao_gravar_relatorio(
    tmp_path, monkeypatch, capsys, error, message
):
    from qobuz_dl import fileio, library_cleanup, library_report

    audio = tmp_path / "01.flac"
    audio.write_bytes(b"fixture")
    monkeypatch.setattr(
        library_report, "scan_directory", lambda _root: [_review_record(audio)]
    )
    monkeypatch.setattr(fileio, "cleanup_stale_parts", lambda *a, **k: [])
    monkeypatch.setattr(library_cleanup, "pastas_vazias", lambda *a, **k: [])

    def fail_write(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(library_report, "write_report", fail_write)
    args = SimpleNamespace(
        action="review",
        TARGET=str(tmp_path),
        json=True,
        duplicates=False,
        catalog=False,
        report=str(tmp_path / "review.html"),
    )

    assert asyncio.run(lc.cmd_library(args, directory=str(tmp_path))) == 1
    assert message in capsys.readouterr().out


def test_library_review_modo_painel_com_opcoes_extras(tmp_path, monkeypatch, capsys):
    from qobuz_dl import fileio, library_cleanup, library_report, sync

    audio = tmp_path / "01.flac"
    audio.write_bytes(b"fixture")
    database = tmp_path / "library.db"
    database.touch()
    destination = tmp_path / "review.html"
    monkeypatch.setattr(
        library_report,
        "scan_directory",
        lambda _root: [_review_record(audio, ["no_lyrics"])],
    )
    monkeypatch.setattr(
        fileio,
        "cleanup_stale_parts",
        lambda _root, *, dry_run: [str(tmp_path / "old.part")],
    )
    monkeypatch.setattr(
        library_cleanup, "pastas_vazias", lambda *_args: [str(tmp_path / "empty")]
    )

    async def duplicates(_root):
        return {"same-track": [str(audio), str(tmp_path / "02.flac")]}

    async def scan(*_args, **_kwargs):
        return {
            "scanned": 1,
            "auto_matched": [],
            "adopted": [],
            "review": [],
            "unmatched": [],
            "incomplete": [],
        }

    monkeypatch.setattr(sync, "find_duplicate_tracks", duplicates)
    monkeypatch.setattr(lc, "library_db_path", lambda: str(database))
    monkeypatch.setattr(lc, "run_scan", scan)
    monkeypatch.setattr(
        library_report, "write_report", lambda *_a, **_k: str(destination)
    )
    args = SimpleNamespace(
        action="review",
        TARGET=str(tmp_path),
        json=False,
        duplicates=True,
        catalog=True,
        report=str(destination),
    )

    assert asyncio.run(lc.cmd_library(args, directory=str(tmp_path))) == 0
    output = capsys.readouterr().out
    assert "Grupos de duplicatas" in output
    assert "Catálogo local" in output
    assert "Relatório" in output


def test_library_review_painel_sem_opcoes_extras(tmp_path, monkeypatch, capsys):
    from qobuz_dl import fileio, library_cleanup, library_report

    audio = tmp_path / "01.flac"
    audio.write_bytes(b"fixture")
    monkeypatch.setattr(
        library_report, "scan_directory", lambda _root: [_review_record(audio)]
    )
    monkeypatch.setattr(fileio, "cleanup_stale_parts", lambda *a, **k: [])
    monkeypatch.setattr(library_cleanup, "pastas_vazias", lambda *a, **k: [])
    args = SimpleNamespace(
        action="review",
        TARGET=str(tmp_path),
        json=False,
        duplicates=False,
        catalog=False,
        report=None,
    )

    assert asyncio.run(lc.cmd_library(args, directory=str(tmp_path))) == 0
    assert "Nenhum áudio, tag, capa ou pasta foi alterado" in capsys.readouterr().out


def test_parser_library_review():
    from qobuz_dl.commands import qobuz_dl_args

    parser = qobuz_dl_args(
        default_quality=6, default_limit=20, default_folder="MinhaMusica"
    )
    args = parser.parse_args(
        ["library", "review", "Musicas", "--json", "--duplicates", "--catalog"]
    )
    assert args.action == "review"
    assert args.TARGET == "Musicas"
    assert args.json and args.duplicates and args.catalog


class FakeQobuz:
    def __init__(self, items, ok=True):
        """Build a Qobuz facade backed by deterministic favorite items."""
        self.downloads_db = None
        self.settings = SimpleNamespace(write_sentinel=True)
        self.baixados = []
        self.ok = ok

        class C:
            async def get_all_favorites(self, fav_type, *, page_size, max_pages):
                """Return all fixture favorites through the shared gateway API."""
                assert fav_type == "albums"
                return items, len(items)

        self.client = C()

    async def download_from_id(self, album_id, album=True):
        self.baixados.append(album_id)
        return self.ok


def _sf(**kw):
    base = dict(
        download_new=False,
        download_missing=False,
        dry_run=False,
        yes=True,
        every=None,
        limit=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


@pytest.mark.skipif(
    sys.platform == "ios",
    reason="prompt_toolkit/ctypes incompatível com o runtime iOS do a-Shell",
)
def test_ask_accepts_async_input_and_handles_ctrl_c(monkeypatch):
    """The terminal prompt accepts typed input and treats Ctrl+C as quit."""

    async def exercise_prompt():
        """Exercise prompt_toolkit with terminal input bytes and Ctrl+C."""

        with create_pipe_input() as pipe_input:
            session = lc.PromptSession(input=pipe_input, output=DummyOutput())
            monkeypatch.setattr(lc, "PromptSession", lambda: session)

            pipe_input.send_text(" 2 \n")
            assert await lc._ask("Escolha: ") == "2"

            pipe_input.send_bytes(b"\x03")
            assert await lc._ask("Escolha: ") == "q"

    asyncio.run(exercise_prompt())


def test_sync_favorites_diff_e_download(lib):
    q = FakeQobuz([{"id": "1", "title": "T", "artist": {"name": "A"}}])
    assert asyncio.run(lc.cmd_sync_favorites(_sf(download_new=True), q, lib=lib)) == 0
    assert q.baixados == ["1"]


def test_sync_favorites_falha_de_download_retorna_1(lib):
    q = FakeQobuz([{"id": "1", "title": "T", "artist": {"name": "A"}}], ok=False)
    assert asyncio.run(lc.cmd_sync_favorites(_sf(download_new=True), q, lib=lib)) == 1


def test_sync_favorites_dry_run(lib):
    q = FakeQobuz([{"id": "1", "title": "T", "artist": {"name": "A"}}])
    assert (
        asyncio.run(
            lc.cmd_sync_favorites(_sf(dry_run=True, download_new=True), q, lib=lib)
        )
        == 0
    )
    assert q.baixados == [] and lib.get_albums() == []


def test_sync_favorites_every_repete(lib):
    q = FakeQobuz([{"id": "1", "title": "T", "artist": {"name": "A"}}])
    esperas = []

    async def sleep(s):
        esperas.append(s)
        if len(esperas) == 2:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        asyncio.run(lc.cmd_sync_favorites(_sf(every=5), q, lib=lib, sleep=sleep))
    assert esperas == [300, 300] and len(lib.get_sync_history("qobuz")) == 2


def test_sync_favorites_interactive_prompt_opcao_1(lib, monkeypatch):
    """Option 1 downloads only favorites added by the current sync."""
    q = FakeQobuz([{"id": "1", "title": "T", "artist": {"name": "A"}}])
    monkeypatch.setattr(lc, "_interactive", lambda: True)

    responses = iter(["1", "s"])

    async def fake_ask(prompt):
        """Return the next scripted response to an interactive prompt."""
        return next(responses)

    monkeypatch.setattr(lc, "_ask", fake_ask)
    assert asyncio.run(lc.cmd_sync_favorites(_sf(), q, lib=lib)) == 0
    assert q.baixados == ["1"]
    assert lib.get_sync_history("qobuz")[0]["albums_downloaded"] == 1


def test_sync_favorites_interactive_prompt_opcao_2(lib, monkeypatch):
    """Option 2 downloads every favorite missing from local storage."""
    lib.upsert_album("qobuz", "2", "Title2", "Artist2")
    q = FakeQobuz(
        [
            {"id": "1", "title": "T", "artist": {"name": "A"}},
            {"id": "2", "title": "Title2", "artist": {"name": "Artist2"}},
        ]
    )
    monkeypatch.setattr(lc, "_interactive", lambda: True)

    responses = iter(["2", "s"])

    async def fake_ask(prompt):
        """Return the next scripted response to an interactive prompt."""
        return next(responses)

    monkeypatch.setattr(lc, "_ask", fake_ask)
    assert asyncio.run(lc.cmd_sync_favorites(_sf(), q, lib=lib)) == 0
    assert "2" in q.baixados and "1" in q.baixados
