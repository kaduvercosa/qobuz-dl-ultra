import json
import os
import stat

import pytest

from qobuz_dl import playlist_manifest
from qobuz_dl.playlist_manifest import export_qobuz_playlist


class Client:
    async def get_plist_meta(self, playlist_id):
        assert playlist_id == "12345"
        yield {
            "name": "Meu Mix",
            "tracks": {
                "items": [
                    {
                        "title": "Faixa 1",
                        "performer": {"name": "Artista"},
                        "isrc": "brabc1234567",
                        "album": {"title": "Disco"},
                    },
                    {"title": "Faixa 2", "artist": "Outra"},
                ]
            },
        }


@pytest.mark.asyncio
async def test_exporta_manifesto_portatil_com_isrc_e_permissao_restrita(tmp_path):
    output = tmp_path / "mix.ultra.json"
    result = await export_qobuz_playlist(
        Client(),
        "https://play.qobuz.com/playlist/12345",
        str(output),
    )

    data = json.loads(output.read_text(encoding="utf-8"))
    assert result == data
    assert data["format"] == "ultra-playlist"
    assert data["version"] == 1
    assert data["service"] == "qobuz"
    assert data["name"] == "Meu Mix"
    assert data["tracks"] == [
        {
            "title": "Faixa 1",
            "artist": "Artista",
            "isrc": "BRABC1234567",
            "album": "Disco",
        },
        {"title": "Faixa 2", "artist": "Outra"},
    ]
    if os.name == "posix":
        assert os.name == "nt" or stat.S_IMODE(output.stat().st_mode) == 0o600


@pytest.mark.asyncio
async def test_export_nao_sobrescreve_sem_force(tmp_path):
    output = tmp_path / "mix.json"
    output.write_text("arquivo original", encoding="utf-8")

    with pytest.raises(ValueError, match="Use --force"):
        await export_qobuz_playlist(
            Client(),
            "https://play.qobuz.com/playlist/12345",
            str(output),
        )

    assert output.read_text(encoding="utf-8") == "arquivo original"


@pytest.mark.asyncio
async def test_export_rejeita_url_que_nao_e_playlist(tmp_path):
    with pytest.raises(ValueError, match="não é uma playlist"):
        await export_qobuz_playlist(
            Client(),
            "https://play.qobuz.com/album/12345",
            str(tmp_path / "mix.json"),
        )


def test_track_manifest_ignora_itens_invalidos_e_normaliza_campos():
    assert playlist_manifest._track_manifest(None) == {}
    assert playlist_manifest._track_manifest({"artist": "A"}) == {}
    assert playlist_manifest._track_manifest(
        {
            "name": " Faixa ",
            "performer": " Artista ",
            "ISRC": "brabc1234567",
            "album": " Disco ",
        }
    ) == {
        "title": "Faixa",
        "artist": "Artista",
        "isrc": "BRABC1234567",
        "album": "Disco",
    }


@pytest.mark.asyncio
async def test_export_mapeia_url_invalida_caminho_vazio_e_playlist_sem_faixas(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        "qobuz_dl.utils.get_url_info",
        lambda _url: (_ for _ in ()).throw(TypeError("invalid")),
    )
    with pytest.raises(ValueError, match="URL Qobuz inválida"):
        await export_qobuz_playlist(Client(), "bad-url", str(tmp_path / "x.json"))

    monkeypatch.setattr(
        "qobuz_dl.utils.get_url_info", lambda _url: ("playlist", "12345")
    )
    with pytest.raises(ValueError, match="caminho"):
        await export_qobuz_playlist(Client(), "playlist-url", " ")

    class EmptyClient:
        async def get_plist_meta(self, _playlist_id):
            yield None
            yield {"title": "Sem itens", "tracks": {"items": [None, {"title": ""}]}}

    with pytest.raises(ValueError, match="vazia"):
        await export_qobuz_playlist(
            EmptyClient(), "playlist-url", str(tmp_path / "empty.json")
        )


@pytest.mark.asyncio
async def test_export_force_substitui_manifesto_existente_com_permissao_restrita(
    tmp_path,
):
    output = tmp_path / "mix.json"
    output.write_text("anterior", encoding="utf-8")
    await export_qobuz_playlist(
        Client(),
        "https://play.qobuz.com/playlist/12345",
        str(output),
        force=True,
    )
    data = json.loads(output.read_text(encoding="utf-8"))
    assert data["name"] == "Meu Mix"
    if os.name == "posix":
        assert os.name == "nt" or stat.S_IMODE(output.stat().st_mode) == 0o600


def test_write_force_remove_temporario_quando_replace_falha(tmp_path, monkeypatch):
    def fail_replace(_source, _destination):
        raise OSError("read-only filesystem")

    monkeypatch.setattr(playlist_manifest.os, "replace", fail_replace)
    with pytest.raises(OSError, match="read-only"):
        playlist_manifest._write_json(
            str(tmp_path / "manifest.json"),
            {"format": "ultra-playlist"},
            force=True,
        )
    assert list(tmp_path.iterdir()) == []


def test_write_sem_force_remove_arquivo_incompleto_quando_write_falha(
    tmp_path, monkeypatch
):
    real_fdopen = playlist_manifest.os.fdopen

    class BrokenFile:
        def __init__(self, descriptor):
            self._file = real_fdopen(descriptor, "wb")

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            self._file.close()
            return None

        def write(self, _data):
            raise OSError("disk full")

    monkeypatch.setattr(
        playlist_manifest.os,
        "fdopen",
        lambda descriptor, *_args, **_kwargs: BrokenFile(descriptor),
    )
    with pytest.raises(OSError, match="disk full"):
        playlist_manifest._write_json(
            str(tmp_path / "manifest.json"),
            {"format": "ultra-playlist"},
            force=False,
        )
    assert not (tmp_path / "manifest.json").exists()


def test_write_sem_force_suprime_falha_na_limpeza_do_incompleto(tmp_path, monkeypatch):
    real_fdopen = playlist_manifest.os.fdopen

    class BrokenFile:
        def __init__(self, descriptor):
            self._file = real_fdopen(descriptor, "wb")

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            self._file.close()

        def write(self, _data):
            raise OSError("disk full")

    monkeypatch.setattr(
        playlist_manifest.os,
        "fdopen",
        lambda descriptor, *_args, **_kwargs: BrokenFile(descriptor),
    )
    monkeypatch.setattr(
        playlist_manifest.os,
        "unlink",
        lambda _path: (_ for _ in ()).throw(OSError("cleanup failed")),
    )
    with pytest.raises(OSError, match="disk full"):
        playlist_manifest._write_json(
            str(tmp_path / "manifest.json"),
            {"format": "ultra-playlist"},
            force=False,
        )


def test_write_force_suprime_falha_na_limpeza_do_temporario(tmp_path, monkeypatch):
    monkeypatch.setattr(
        playlist_manifest.os,
        "replace",
        lambda *_args: (_ for _ in ()).throw(OSError("replace failed")),
    )
    monkeypatch.setattr(
        playlist_manifest.os,
        "unlink",
        lambda _path: (_ for _ in ()).throw(OSError("cleanup failed")),
    )
    with pytest.raises(OSError, match="replace failed"):
        playlist_manifest._write_json(
            str(tmp_path / "manifest.json"),
            {"format": "ultra-playlist"},
            force=True,
        )
