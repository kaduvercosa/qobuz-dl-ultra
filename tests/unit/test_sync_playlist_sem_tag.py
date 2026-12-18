"""sync-playlist: arquivos SEM tag de ID Qobuz são reconhecidos (e nunca excluídos).

Sem isso, um arquivo baixado por outra ferramenta (ou por versão antiga) era
baixado de novo. O reconhecimento é conservador: ISRC igual, ou título E
artista iguais; título sozinho não basta.
"""

from types import SimpleNamespace

import pytest

from qobuz_dl import sync_playlist as sync_module
from qobuz_dl import utils

pytestmark = pytest.mark.unit


def _item(tid, title, artist="Radiohead", isrc="", version=None, album_artist=None):
    item = {
        "id": tid,
        "title": title,
        "isrc": isrc,
        "performer": {"name": artist},
        "album": {"artist": {"name": album_artist}} if album_artist else {},
    }
    if version:
        item["version"] = version
    return item


def _tags(monkeypatch, por_arquivo):
    """Troca a leitura de tags: {caminho: (isrc, titulo, artista)}."""

    def ler(path):
        isrc, title, artist = por_arquivo.get(path, ("", "", ""))
        return {"isrc": isrc, "title": title, "artist": artist}

    monkeypatch.setattr(sync_module, "_ler_tags_basicas", ler)


# ---------------------------------------------------------------- _chave_texto
@pytest.mark.parametrize(
    "texto, esperado",
    [
        ("Beyoncé - Halo!", "beyoncehalo"),
        ("  Ünï-cödé  ", "unicode"),
        ("", ""),
        (None, ""),
        ("A.B.C", "abc"),
    ],
)
def test_chave_texto_ignora_acento_caixa_e_pontuacao(texto, esperado):
    assert sync_module._chave_texto(texto) == esperado


# ------------------------------------------------------------- _casar_sem_tag
def test_casa_por_isrc_mesmo_com_titulo_diferente(monkeypatch):
    _tags(monkeypatch, {"/m/a.flac": ("gbaye9700001", "Outro nome", "Outro")})
    pendentes = {"1": _item("1", "Creep", isrc="GBAYE9700001")}

    assert sync_module._casar_sem_tag(["/m/a.flac"], pendentes) == {"1": "/m/a.flac"}


def test_casa_por_titulo_e_artista_ignorando_acento_e_pontuacao(monkeypatch):
    _tags(monkeypatch, {"/m/a.mp3": ("", "Halo!", "BEYONCE")})
    pendentes = {"7": _item("7", "Halo", artist="Beyoncé")}

    assert sync_module._casar_sem_tag(["/m/a.mp3"], pendentes) == {"7": "/m/a.mp3"}


def test_titulo_com_versao_da_faixa_remota_tambem_casa(monkeypatch):
    _tags(monkeypatch, {"/m/a.flac": ("", "Creep (Remastered)", "Radiohead")})
    pendentes = {"1": _item("1", "Creep", version="Remastered")}

    assert sync_module._casar_sem_tag(["/m/a.flac"], pendentes) == {"1": "/m/a.flac"}


def test_so_o_titulo_igual_nao_basta(monkeypatch):
    # "Intro" existe em todo álbum: sem o artista, é outra faixa.
    _tags(monkeypatch, {"/m/a.flac": ("", "Intro", "Outra Banda")})
    pendentes = {"1": _item("1", "Intro", artist="Radiohead")}

    assert sync_module._casar_sem_tag(["/m/a.flac"], pendentes) == {}


@pytest.mark.parametrize(
    "artista_local",
    [
        "Radiohead, Thom Yorke",
        "Thom Yorke & Radiohead",
        "X feat. Radiohead",
        "x ft Radiohead",
    ],
)
def test_artista_com_parceiros_ainda_casa(monkeypatch, artista_local):
    _tags(monkeypatch, {"/m/a.flac": ("", "Creep", artista_local)})
    pendentes = {"1": _item("1", "Creep", artist="Radiohead")}

    assert sync_module._casar_sem_tag(["/m/a.flac"], pendentes) == {"1": "/m/a.flac"}


def test_artista_do_album_tambem_vale(monkeypatch):
    _tags(monkeypatch, {"/m/a.flac": ("", "Faixa", "Artista do Álbum")})
    pendentes = {
        "1": _item("1", "Faixa", artist="Convidado", album_artist="Artista do Álbum")
    }

    assert sync_module._casar_sem_tag(["/m/a.flac"], pendentes) == {"1": "/m/a.flac"}


def test_um_arquivo_nao_serve_para_duas_faixas(monkeypatch):
    _tags(monkeypatch, {"/m/a.flac": ("ISRC1", "Creep", "Radiohead")})
    pendentes = {
        "1": _item("1", "Creep", isrc="ISRC1"),
        "2": _item("2", "Creep", isrc="ISRC1"),
    }

    casados = sync_module._casar_sem_tag(["/m/a.flac"], pendentes)

    assert casados == {"1": "/m/a.flac"}


def test_arquivo_ilegivel_nao_casa_com_nada(monkeypatch):
    _tags(monkeypatch, {})
    pendentes = {"1": _item("1", "Creep", isrc="ISRC1")}

    assert sync_module._casar_sem_tag(["/m/quebrado.flac"], pendentes) == {}


# ------------------------------------------------------ sync_playlist completo
def _app(baixados):
    app = SimpleNamespace(
        client=object(),
        folder_format="original",
        settings=SimpleNamespace(multiple_disc_one_dir=False),
        no_m3u_for_playlists=True,
    )

    async def download_from_id(tid, **kwargs):
        baixados.append(tid)
        return True

    app.download_from_id = download_from_id
    return app


async def _sincronizar(tmp_path, monkeypatch, remotos, locais_sem_tag, tags):
    async def fetch_remote(*args):
        return "Playlist", remotos

    lixeira = []
    monkeypatch.setattr(sync_module, "_fetch_remote_tracks", fetch_remote)
    monkeypatch.setattr(
        sync_module, "_scan_local_tracks", lambda d: ({}, list(locais_sem_tag))
    )
    monkeypatch.setattr(utils, "make_m3u", lambda *a, **k: None)
    monkeypatch.setattr(sync_module, "send2trash", lixeira.append)
    _tags(monkeypatch, tags)
    baixados = []
    resultado = await sync_module.sync_playlist(
        _app(baixados),
        "https://play.qobuz.com/playlist/123",
        str(tmp_path),
        auto_confirm=True,
    )
    return resultado, baixados, lixeira


async def test_arquivo_sem_tag_reconhecido_nao_e_baixado_de_novo(tmp_path, monkeypatch):
    arquivo = str(tmp_path / "Creep.flac")
    resultado, baixados, lixeira = await _sincronizar(
        tmp_path,
        monkeypatch,
        remotos=[_item("1", "Creep", isrc="GBAYE9700001")],
        locais_sem_tag=[arquivo],
        tags={arquivo: ("GBAYE9700001", "Creep", "Radiohead")},
    )

    assert resultado is True
    assert baixados == []
    assert lixeira == []


async def test_so_baixa_o_que_nao_foi_reconhecido(tmp_path, monkeypatch):
    arquivo = str(tmp_path / "Creep.flac")
    resultado, baixados, lixeira = await _sincronizar(
        tmp_path,
        monkeypatch,
        remotos=[_item("1", "Creep", isrc="ISRC1"), _item("2", "Karma Police")],
        locais_sem_tag=[arquivo],
        tags={arquivo: ("ISRC1", "Creep", "Radiohead")},
    )

    assert resultado is True
    assert baixados == ["2"]
    assert lixeira == []


async def test_arquivo_sem_tag_que_nao_casa_continua_la_e_a_faixa_e_baixada(
    tmp_path, monkeypatch
):
    arquivo = str(tmp_path / "Outra.flac")
    _, baixados, lixeira = await _sincronizar(
        tmp_path,
        monkeypatch,
        remotos=[_item("1", "Creep", isrc="ISRC1")],
        locais_sem_tag=[arquivo],
        tags={arquivo: ("OUTRO", "Outra Musica", "Outro Artista")},
    )

    assert baixados == ["1"]
    assert lixeira == []  # arquivo sem tag nunca vai para a lixeira
