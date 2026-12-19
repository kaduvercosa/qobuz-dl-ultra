"""Lote 3: --since/--before/--tag-only funcionando de verdade.

Antes as três flags eram parseadas e ignoradas (commands/settings sem
nenhum consumidor). Agora: filtro de data na listagem (artista/
gravadora/playlist) e conferido no download (álbum/faixa), e tag-only
reaplicando tags no arquivo existente sem pedir stream.
"""

import asyncio
from types import SimpleNamespace

import pytest
from mutagen.flac import FLAC
from qobuz_dl.settings import QobuzDLSettings
from qobuz_dl.utils import (
    data_no_intervalo,
    filter_chunks_by_date,
    normalizar_data_lancamento,
)

from qobuz_dl import commands, core, downloader

from .test_metadata_tagging import _album, _flac_minimo, _item

pytestmark = pytest.mark.unit


def run(c):
    return asyncio.run(c)


# ------------------------------------------------------------------- datas
def test_normalizar_data():
    assert normalizar_data_lancamento("2020") == "2020-01-01"
    assert normalizar_data_lancamento("2020", fim=True) == "2020-12-31"
    assert normalizar_data_lancamento("2021-06-30") == "2021-06-30"
    assert normalizar_data_lancamento("") is None
    with pytest.raises(ValueError):
        normalizar_data_lancamento("ontem")
    with pytest.raises(ValueError):
        normalizar_data_lancamento("2020-13-40")


def test_data_no_intervalo_inclusivo_e_sem_data():
    assert data_no_intervalo("2020-01-01", "2020-01-01", "2020-12-31")
    assert data_no_intervalo("2020-12-31", "2020-01-01", "2020-12-31")
    assert not data_no_intervalo("2019-12-31", "2020-01-01", None)
    assert not data_no_intervalo("2021-01-01", None, "2020-12-31")
    assert data_no_intervalo("", "2020-01-01", None)  # sem data não descarta
    assert data_no_intervalo(None, None, "2020-12-31")


def test_filter_chunks_by_date():
    content = [
        {
            "albums": {
                "items": [
                    {"id": 1, "release_date_original": "2019-05-01"},
                    {"id": 2, "release_date_original": "2020-05-01"},
                    {"id": 3},
                    {"id": 4, "album": {"release_date_original": "2022-01-01"}},
                ]
            },
        }
    ]
    total, mantidos = filter_chunks_by_date(
        content, "albums", "2020-01-01", "2020-12-31"
    )
    assert (total, mantidos) == (4, 2)
    assert [i["id"] for i in content[0]["albums"]["items"]] == [2, 3]


def test_parse_since_before_tag_only_e_invalido():
    parser = commands.qobuz_dl_args(
        default_quality=6, default_limit=20, default_folder="/tmp"
    )
    args = parser.parse_args(
        [
            "dl",
            "https://play.qobuz.com/album/1",
            "--since",
            "2020",
            "--before",
            "2021-06-30",
            "--tag-only",
        ]
    )
    assert args.since == "2020" and args.before == "2021-06-30"
    assert args.tag_only
    with pytest.raises(SystemExit):
        parser.parse_args(["dl", "x", "--since", "ontem"])


def test_settings_datas_expande_e_valida():
    st = QobuzDLSettings(since_date="2020", before_date="2021")
    assert st.since_date == "2020-01-01"
    assert st.before_date == "2021-12-31"
    st.validar_datas()
    # Inválida não derruba a construção (tags/inspect leem o config);
    # validar_datas levanta no caminho do dl.
    ruim = QobuzDLSettings(since_date="ontem")
    with pytest.raises(ValueError):
        ruim.validar_datas()
    invertido = QobuzDLSettings(since_date="2022", before_date="2020")
    with pytest.raises(ValueError):
        invertido.validar_datas()


# ------------------------------------------------------------- downloader
def _download_obj(settings):
    obj = downloader.Download.__new__(downloader.Download)
    obj.settings = settings
    obj.item_id = 10
    obj.albums_only = False
    obj.is_playlist = False
    return obj


def test_download_release_fora_do_intervalo_pula_sem_falhar():
    album = _album(release_date_original="2019-05-01", streamable=True)

    async def get_album_meta(item_id):
        return album

    obj = _download_obj(QobuzDLSettings(since_date="2020"))
    obj.client = SimpleNamespace(get_album_meta=get_album_meta)
    assert run(obj.download_release()) is True  # pulou, não falhou


def test_download_track_fora_do_intervalo_nem_pede_stream():
    track = _item()
    track["album"] = _album(release_date_original="2019-05-01")
    pedidos = []

    async def get_track_meta(item_id):
        return track

    async def get_track_url(item_id, quality):
        pedidos.append(item_id)
        return {}

    obj = _download_obj(QobuzDLSettings(before_date="2018"))
    obj.client = SimpleNamespace(
        get_track_meta=get_track_meta, get_track_url=get_track_url
    )
    obj.quality = 6
    assert run(obj.download_track()) is True
    assert pedidos == []  # nenhum stream pedido


# ----------------------------------------------------------------- handle_url
def test_handle_url_artista_filtra_por_data(monkeypatch, tmp_path):
    chunks = [
        {
            "name": "Artista",
            "albums": {
                "items": [
                    {"id": 1, "title": "Velho", "release_date_original": "2019-01-01"},
                    {"id": 2, "title": "Novo", "release_date_original": "2021-01-01"},
                ]
            },
        }
    ]

    async def get_artist_meta(item_id):
        for chunk in chunks:
            yield chunk

    baixados = []

    async def download_from_id(self, item_id, album=True, *a, **kw):
        baixados.append(item_id)
        return True

    monkeypatch.setattr(core, "create_and_return_dir", lambda p: str(tmp_path))
    # download_from_id ligado no app fake abaixo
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
        settings=QobuzDLSettings(since_date="2020", max_workers=1),
    )
    app.download_from_id = lambda *a, **kw: download_from_id(app, *a, **kw)
    run(core.QobuzDL.handle_url(app, "https://play.qobuz.com/artist/5"))
    assert baixados == [2]


# ------------------------------------------------------------------ tag-only
def _app_tag_only(tmp_path, settings, client):
    app = SimpleNamespace(
        client=client,
        directory=str(tmp_path),
        downloads_db=str(tmp_path / "q.db"),
        quality=6,
        settings=settings,
    )
    app._tag_only = lambda *a, **kw: core.QobuzDL._tag_only(app, *a, **kw)
    app._retag_faixa = lambda *a, **kw: core.QobuzDL._retag_faixa(app, *a, **kw)
    return app


def test_tag_only_album_reaplica_sem_stream(tmp_path, monkeypatch):
    caminho = _flac_minimo(tmp_path / "01 - Song.flac")
    audio = FLAC(caminho)
    audio["TITLE"] = ["Errado"]
    audio["QOBUZTRACKID"] = [str(_item()["id"])]
    audio.save()

    album = _album(release_date_original="2024-05-01")
    album["tracks"] = {"items": [_item()]}
    pedidos_stream = []

    async def get_album_meta(item_id):
        return album

    async def get_track_url(item_id, quality):
        pedidos_stream.append(item_id)
        return {}

    async def arquivos(db, track_id, raiz):
        return [SimpleNamespace(caminho=caminho, formato="flac")]

    monkeypatch.setattr(core, "arquivos_da_faixa", arquivos)
    app = _app_tag_only(
        tmp_path,
        QobuzDLSettings(tag_only=True),
        SimpleNamespace(get_album_meta=get_album_meta, get_track_url=get_track_url),
    )
    assert run(core.QobuzDL.download_from_id(app, 10, album=True)) is True
    assert pedidos_stream == []
    assert FLAC(caminho)["TITLE"] != ["Errado"]


def test_tag_only_ausente_pula_e_falha(tmp_path, monkeypatch):
    album = _album(release_date_original="2024-05-01")
    album["tracks"] = {"items": [_item()]}

    async def get_album_meta(item_id):
        return album

    async def arquivos(db, track_id, raiz):
        return []

    async def sem_registro(*a, **kw):
        return None

    monkeypatch.setattr(core, "arquivos_da_faixa", arquivos)
    monkeypatch.setattr(core, "handle_download_id", sem_registro)
    app = _app_tag_only(
        tmp_path,
        QobuzDLSettings(tag_only=True),
        SimpleNamespace(get_album_meta=get_album_meta),
    )
    assert run(core.QobuzDL.download_from_id(app, 10, album=True)) is False


def test_tag_only_faixa_e_intervalo(tmp_path, monkeypatch):
    caminho = _flac_minimo(tmp_path / "song.flac")
    track = _item()
    track["album"] = _album(release_date_original="2019-05-01")

    async def get_track_meta(item_id):
        return track

    async def arquivos(db, track_id, raiz):
        return [SimpleNamespace(caminho=caminho, formato="flac")]

    monkeypatch.setattr(core, "arquivos_da_faixa", arquivos)
    # Fora do intervalo: pula sem falhar e sem retaguear.
    app = _app_tag_only(
        tmp_path,
        QobuzDLSettings(tag_only=True, since_date="2020"),
        SimpleNamespace(get_track_meta=get_track_meta),
    )
    assert run(core.QobuzDL.download_from_id(app, track["id"], album=False)) is True
    assert "TITLE" not in FLAC(caminho)
    # Dentro: retagueia.
    app.settings = QobuzDLSettings(tag_only=True, since_date="2018")
    assert run(core.QobuzDL.download_from_id(app, track["id"], album=False)) is True
    assert FLAC(caminho)["TITLE"]
