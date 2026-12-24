"""Cinco achados antigos confirmados no master e corrigidos numa fatia.

1. ``dl --dry-run`` era ignorado (baixava de verdade).
2. O loop de tiers descia a qualidade em falha mesmo com
   ``allow_quality_fallback=false``.
3. ``--og-cover``/``og_cover`` era morto: a capa Apple vinha sempre
   primeiro, divergindo do tidal (``og_cover`` desligado = sem Apple).
4. ``--sync-db`` saía com código 1 mesmo com sucesso (``sys.exit``
   com string).
5. O help do ``--multi-tags`` do ``dl`` descrevia campos plurais
   separados (ARTISTS/GENRES...) que não são mais gravados.
"""

import asyncio
import inspect
from types import SimpleNamespace

import pytest

from qobuz_dl import cli, commands, core, downloader
from qobuz_dl.settings import QobuzDLSettings

from .test_metadata_tagging import _album, _item

pytestmark = pytest.mark.unit


def run(c):
    return asyncio.run(c)


# ------------------------------------------------------------------ dry-run
def _app_dry(tmp_path, settings, client):
    app = SimpleNamespace(
        client=client,
        directory=str(tmp_path),
        downloads_db=str(tmp_path / "q.db"),
        quality=27,
        delay=0,
        settings=settings,
    )
    app._dry_run = lambda *a, **kw: core.QobuzDL._dry_run(app, *a, **kw)
    return app


def test_dry_run_album_lista_sem_baixar_nem_gravar(tmp_path, capsys):
    album = _album(streamable=True)
    album["tracks"] = {"items": [_item(), _item(id=11, title="Outra")]}
    pedidos_stream = []

    async def get_album_meta(item_id):
        return album

    async def get_track_url(item_id, quality):
        pedidos_stream.append(item_id)
        return {}

    app = _app_dry(
        tmp_path,
        QobuzDLSettings(dry_run=True),
        SimpleNamespace(get_album_meta=get_album_meta, get_track_url=get_track_url),
    )
    assert run(core.QobuzDL.download_from_id(app, 10, album=True)) is True
    saida = capsys.readouterr().out
    assert "[dry-run]" in saida
    assert pedidos_stream == []  # nenhum stream pedido
    assert list(tmp_path.iterdir()) == []  # nada gravado


def test_dry_run_faixa_fora_do_intervalo_pularia(tmp_path, capsys):
    track = _item()
    track["album"] = _album(release_date_original="2019-05-01")

    async def get_track_meta(item_id):
        return track

    app = _app_dry(
        tmp_path,
        QobuzDLSettings(dry_run=True, since_date="2020"),
        SimpleNamespace(get_track_meta=get_track_meta),
    )
    assert run(core.QobuzDL.download_from_id(app, track["id"], album=False)) is True
    assert "pularia" in capsys.readouterr().out


def test_dry_run_nao_marca_done_nem_cria_pasta_de_playlist(tmp_path, monkeypatch):
    # handle_url de container: sem criar a pasta do artista/playlist.
    chunks = [
        {
            "name": "Artista",
            "albums": {
                "items": [
                    {"id": 1, "title": "Novo", "release_date_original": "2021-01-01"}
                ]
            },
        }
    ]

    async def get_artist_meta(item_id):
        for chunk in chunks:
            yield chunk

    criadas = []
    monkeypatch.setattr(core, "create_and_return_dir", lambda p: criadas.append(p) or p)
    baixados = []

    async def download_from_id(item_id, album=True, *a, **kw):
        baixados.append(item_id)
        return True

    app = SimpleNamespace(
        client=SimpleNamespace(
            get_artist_meta=get_artist_meta, get_plist_meta=None, get_label_meta=None
        ),
        directory=str(tmp_path),
        smart_discography=False,
        no_m3u_for_playlists=True,
        blacklist_patterns=None,
        allowed_release_types=None,
        playlist_as_albums=False,
        delay=0,
        folder_format="original",
        settings=QobuzDLSettings(dry_run=True, max_workers=1),
        download_from_id=download_from_id,
    )
    assert run(core.QobuzDL.handle_url(app, "https://play.qobuz.com/artist/5"))
    assert baixados == [1]
    assert criadas == []  # dry-run não cria pasta


# ------------------------------------------------------------- tiers/fallback
def test_tiers_sem_fallback_so_tenta_a_qualidade_pedida():
    assert downloader.tiers_para_tentar(27, permitir_fallback=False) == [27]
    assert downloader.tiers_para_tentar(6, permitir_fallback=False) == [6]
    assert downloader.tiers_para_tentar(27, permitir_fallback=True) == [27, 7, 6, 5]
    assert downloader.tiers_para_tentar(6, permitir_fallback=True) == [6, 5]


# ------------------------------------------------------------------ og-cover
def test_og_cover_desligado_nao_tenta_apple(tmp_path, monkeypatch):
    tentou_apple = []

    async def apple_falsa(*a, **kw):
        tentou_apple.append(True)
        return b"apple"

    async def qobuz_falsa(item, art_size, session):
        return b"qobuz"

    monkeypatch.setattr(downloader, "_try_apple_cover_bytes", apple_falsa)
    monkeypatch.setattr(downloader, "_fetch_qobuz_cover_bytes", qobuz_falsa)
    origem = run(
        downloader._get_cover_and_embed(
            "https://img/cover_600.jpg",
            str(tmp_path),
            save_cover=True,
            embed_art=False,
            saved_name="cover.jpg",
            embed_name="",
            saved_art_size="org",
            embedded_art_size="org",
            og_cover=False,
        )
    )
    assert tentou_apple == []  # og_cover desligado: nem consulta a Apple
    assert (tmp_path / "cover.jpg").read_bytes() == b"qobuz"
    assert origem == downloader.COVER_SOURCE_QOBUZ_LABEL


def test_og_cover_ligado_tenta_apple_primeiro(tmp_path, monkeypatch):
    async def apple_falsa(*a, **kw):
        return b"apple"

    monkeypatch.setattr(downloader, "_try_apple_cover_bytes", apple_falsa)
    origem = run(
        downloader._get_cover_and_embed(
            "https://img/cover_600.jpg",
            str(tmp_path),
            save_cover=True,
            embed_art=False,
            saved_name="cover.jpg",
            embed_name="",
            saved_art_size="org",
            embedded_art_size="org",
            og_cover=True,
        )
    )
    assert (tmp_path / "cover.jpg").read_bytes() == b"apple"
    assert origem == downloader.COVER_SOURCE_APPLE_LABEL


# ------------------------------------------------------------------- sync-db
def test_sync_db_sucesso_nao_usa_sys_exit_com_string():
    # sys.exit("texto") sai com código 1 mesmo em sucesso; a mensagem
    # tem que ser impressa e a saída, 0.
    fonte = inspect.getsource(cli._async_main_sem_vigia)
    trecho = fonte.split("await sync_database", 1)[1][:400]
    assert 'sys.exit(\n            f"' not in trecho
    assert "sys.exit(0)" in trecho


# ---------------------------------------------------------------- multi-tags
def test_help_multi_tags_dl_descreve_o_comportamento_real():
    parser = commands.qobuz_dl_args(
        default_quality=27, default_limit=20, default_folder="/tmp"
    )
    # O help do --multi-tags no bloco comum (dl/search) não pode prometer
    # os campos plurais separados que o programa não grava mais.
    textos = []
    for acao in parser._subparsers._group_actions[0].choices.values():
        for sub in acao._actions:
            if "--multi-tags" in getattr(sub, "option_strings", []):
                textos.append(sub.help or "")
    assert textos
    for texto in textos:
        assert "ARTISTS" not in texto and "GENRES" not in texto
