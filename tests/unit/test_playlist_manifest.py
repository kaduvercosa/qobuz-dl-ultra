import json
import os
import stat

import pytest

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
        assert stat.S_IMODE(output.stat().st_mode) == 0o600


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

