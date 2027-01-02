"""Contrato da Fase 3 do núcleo compartilhado, pelo caminho do qobuz.

A biblioteca (catálogo ``library.db``, dedup ``qobuz_dl.db``, sentinela
``.streamrip.json``, nomes e scan) vem do ``ultra_core.biblioteca``
(ultra-core 0.3.0), com o vocabulário Qobuz de ``qobuz_dl.biblioteca``.
Estes testes travam a ida e volta com o outro programa:

* sentinela gravada pelo tidal (``success`` real + ``path``, ``quality``
  com ``tier``) é lida/validada/reconciliada aqui, e a antiga do qobuz
  (``success`` sempre true, sem ``path``) continua legível;
* numa árvore mista, o scan NÃO casa pasta do tidal pelo ID
  (``TIDALALBUMID`` não é lido), mas casa a do qobuz (``QOBUZALBUMID``);
* nomes/templates/truncamento saem como antes (exceto reservados do
  Windows, que ganham ``_``);
* os bancos antigos migram sem perda para os esquemas únicos.
"""

import json
import os
import sqlite3

import pytest
from mutagen.flac import FLAC
from ultra_core.biblioteca import catalogo as catalogo_nucleo
from ultra_core.biblioteca import nomes as nomes_nucleo

from qobuz_dl import constants
from qobuz_dl import library_scan as ls
from qobuz_dl import sentinel as sn
from qobuz_dl.biblioteca import VOCABULARIO
from qobuz_dl.db import create_db, get_stats, handle_download_id
from qobuz_dl.download_utils import process_folder_format_with_subdirs
from qobuz_dl.library_db import SCHEMA_VERSION, LibraryDB
from qobuz_dl.utils import clean_filename

from .test_metadata_tagging import _flac_minimo

pytestmark = pytest.mark.unit


def _pasta_com_faixas(tmp_path, nome, n=2):
    pasta = tmp_path / nome
    pasta.mkdir(parents=True)
    for i in range(n):
        (pasta / f"{i + 1:02}.flac").write_bytes(b"x")
    return pasta


def test_vocabulario_qobuz_e_shims_do_nucleo():
    assert VOCABULARIO.source == "qobuz"
    assert VOCABULARIO.chaves_id_album == ("QDL_ALBUM_ID", "QOBUZALBUMID")
    assert VOCABULARIO.nome_arquivo_dedup == "qobuz_dl.db"
    assert VOCABULARIO.qualidade_padrao_legado == 27
    # LibraryDB daqui é a do núcleo com o vocabulário injetado.
    assert issubclass(LibraryDB, catalogo_nucleo.LibraryDB)
    assert SCHEMA_VERSION == 6
    # Templates/limites são os do núcleo...
    assert constants.DEFAULT_FOLDER == nomes_nucleo.DEFAULT_FOLDER
    # Faixa: template do núcleo; núcleo antigo (sem {version}) ganha
    # a ponte local ({version}), núcleo novo já vem com ela.
    _track_nucleo = nomes_nucleo.DEFAULT_TRACK
    if "{version}" not in _track_nucleo:
        _track_nucleo = _track_nucleo.replace(" {explicit}", " ({version}) {explicit}")
    assert constants.DEFAULT_TRACK == _track_nucleo
    assert constants.PLAYLIST_FOLDER == "Playlist"
    assert constants.OK_MAX_CHARACTER_LENGTH == 180
    # ...menos o multi-disco, que preserva o padrão histórico daqui
    # (o do núcleo é o template da faixa), agora com {explicit} p/
    # não perder o marcador 🅴 da faixa explícita.
    assert (
        constants.DEFAULT_MULTIPLE_DISC_TRACK
        == "{disc_number}.{track_number} - {track_title_base} ({version}) {explicit}"
    )
    assert (
        constants.DEFAULT_MULTIPLE_DISC_TRACK
        != nomes_nucleo.DEFAULT_MULTIPLE_DISC_TRACK
    )


def test_sentinela_tidal_e_lida_validada_e_reconciliada(tmp_path):
    pasta = _pasta_com_faixas(tmp_path, "Artista - Album")
    # Payload como o tidal gravava: success real + path, quality c/ tier.
    payload_tidal = {
        "source": "tidal",
        "album_id": "7890",
        "title": "Album",
        "artist": "Artista",
        "tracks_count": 2,
        "tracks_downloaded": 2,
        "downloaded_at": "2026-12-13T10:00:00+00:00",
        "quality": {"tier": "HI_RES_LOSSLESS", "format": "FLAC", "bit_depth": 24},
        "tracks": [
            {"id": "11", "title": "Um", "success": True, "path": "01.flac"},
            {"id": "12", "title": "Dois", "success": True, "path": "02.flac"},
        ],
    }
    (pasta / sn.SENTINEL_FILENAME).write_text(
        json.dumps(payload_tidal), encoding="utf-8"
    )

    lido = sn.read_sentinel(pasta)
    assert sn.sentinel_identity(lido) == ("tidal", "7890")
    assert lido["quality"]["tier"] == "HI_RES_LOSSLESS"
    assert lido["tracks"][0]["path"] == "01.flac"
    assert sn.validate_folder(pasta, lido) == []

    # Reconciliação numa árvore mista: entra no catálogo como tidal,
    # sem virar álbum do qobuz.
    lib = LibraryDB(tmp_path / "library.db")
    relatorio = ls.reconcile_sentinels(lib, tmp_path)
    assert len(relatorio["reconciled"]) == 1
    linha = lib.get_album_by_source_id("tidal", "7890")
    assert linha is not None and linha["download_status"] == "complete"
    assert lib.get_album_by_source_id("qobuz", "7890") is None


def test_sentinela_qobuz_legada_continua_legivel(tmp_path):
    pasta = _pasta_com_faixas(tmp_path, "Artista - Album")
    # Payload antigo daqui: success sempre true, sem path.
    payload_antigo = {
        "source": "qobuz",
        "album_id": "123",
        "title": "Album",
        "artist": "Artista",
        "tracks_count": 2,
        "tracks_downloaded": 2,
        "downloaded_at": "2026-12-01T10:00:00+00:00",
        "quality": {"format": "FLAC", "bit_depth": 24, "sampling_rate": 96},
        "tracks": [
            {"id": "1", "title": "Um", "success": True},
            {"id": "2", "title": "Dois", "success": True},
        ],
    }
    (pasta / sn.SENTINEL_FILENAME).write_text(
        json.dumps(payload_antigo), encoding="utf-8"
    )

    lido = sn.read_sentinel(pasta)
    assert sn.sentinel_identity(lido) == ("qobuz", "123")
    assert sn.validate_folder(pasta, lido) == []


def test_build_payload_grava_success_real_e_path():
    payload = sn.build_payload(
        "qobuz",
        "123",
        "Album",
        "Artista",
        3,
        [
            {"id": "1", "title": "Um", "success": True, "path": "01. Um.flac"},
            {"id": "2", "title": "Dois", "success": False},
            {"id": "3", "title": "Três"},  # omitido nunca vira true
        ],
        quality=sn.montar_qualidade(format="FLAC", bit_depth=24, sampling_rate=96),
    )
    assert [t["success"] for t in payload["tracks"]] == [True, False, False]
    assert payload["tracks"][0]["path"] == "01. Um.flac"
    assert "path" not in payload["tracks"][1]
    assert payload["tracks_downloaded"] == 1
    assert payload["quality"] == {
        "format": "FLAC",
        "bit_depth": 24,
        "sampling_rate": 96,
    }


def _flac_com_tags(pasta, nome, tags):
    pasta.mkdir(parents=True, exist_ok=True)
    caminho = _flac_minimo(pasta / nome)
    audio = FLAC(caminho)
    for chave, valor in tags.items():
        audio[chave] = [valor]
    audio.save()
    return pasta


async def test_scan_misto_id_do_tidal_nao_casa_mas_o_do_qobuz_sim(tmp_path):
    lib = LibraryDB(tmp_path / "library.db")
    lib.upsert_album("qobuz", "7890", "Album Qobuz", "Artista Qobuz", track_count=1)

    # Pasta do tidal com o MESMO número de ID: o scan daqui não lê
    # TIDALALBUMID, então não casa (nem adota) pelo ID alheio.
    raiz = tmp_path / "musica"
    _flac_com_tags(
        raiz / "Outro - Coisa",
        "01.flac",
        {
            "ARTIST": "Outro",
            "ALBUM": "Coisa",
            "TIDALALBUMID": "7890",
            "TIDALTRACKID": "999",
        },
    )
    meta = ls.read_folder_metadata(raiz / "Outro - Coisa")
    assert meta is not None and meta.service_album_id is None

    relatorio = await ls.run_scan(lib, raiz)
    assert not relatorio["auto_matched"] and not relatorio["adopted"]
    linha = lib.get_album_by_source_id("qobuz", "7890")
    assert linha["download_status"] != "complete"

    # A mesma pasta com o ID do Qobuz casa certo, pela tag.
    _flac_com_tags(
        raiz / "Pasta Qualquer",
        "01.flac",
        {"ARTIST": "X", "ALBUM": "Y", "QOBUZALBUMID": "7890"},
    )
    relatorio = await ls.run_scan(lib, raiz, rescan=True)
    assert [m["reason"] for m in relatorio["auto_matched"]] == ["tag_id"]
    linha = lib.get_album_by_source_id("qobuz", "7890")
    assert linha["download_status"] == "complete"
    # E a sentinela gravada pelo scan é a do payload único.
    sentinela = sn.read_sentinel(raiz / "Pasta Qualquer")
    assert sentinela["source"] == "qobuz" and sentinela["album_id"] == "7890"


def test_nomes_saida_preservada_e_reservados_windows():
    destino = process_folder_format_with_subdirs(
        constants.DEFAULT_FOLDER,
        {
            "release_type": "Album",
            "album_artist": "AC/DC",
            "album_title": "Live: At Donington?",
            "year": "1992",
            "quality_tag": "FLAC 24",
        },
        path="/musica",
    )
    assert destino == os.path.join(
        "/musica", "Album", "AC／DC - Live： At Donington？ (1992) [FLAC 24]"
    )
    assert clean_filename("01. Faixa (versão) 🅴") == "01. Faixa (versão) 🅴"
    # A única mudança de saída: reservado do Windows ganha prefixo.
    assert clean_filename("CON") == "_CON"
    assert clean_filename("aux.flac") == "_aux.flac"


async def test_dedup_antigo_migra_sem_perda(tmp_path):
    caminho = str(tmp_path / "qobuz_dl.db")
    pasta = tmp_path / "album"
    pasta.mkdir()
    # Esquema antigo daqui: PK (id, quality), bit_depth TEXT.
    with sqlite3.connect(caminho) as conn:
        conn.execute(
            """
            CREATE TABLE downloads (
              "id" text NOT NULL,
              "media_type" text NOT NULL DEFAULT 'album',
              "quality" integer NOT NULL DEFAULT 27,
              "file_format" text NOT NULL DEFAULT 'FLAC',
              "quality_met" integer NOT NULL DEFAULT 0,
              "bit_depth" text,
              "sampling_rate" text,
              "saved_path" text NOT NULL DEFAULT '',
              "status" text NOT NULL DEFAULT 'downloaded',
              "url" text NOT NULL DEFAULT '',
              "release_date" text NOT NULL DEFAULT '',
              "artist" text NOT NULL DEFAULT '',
              "album" text NOT NULL DEFAULT '',
              PRIMARY KEY ("id", "quality")
            )
            """
        )
        conn.execute(
            "INSERT INTO downloads (id, quality, bit_depth, sampling_rate, "
            "saved_path, artist, album) VALUES ('42', 27, '24', '96', ?, 'A', 'B')",
            (str(pasta),),
        )

    create_db(caminho)

    encontrado = await handle_download_id(caminho, "42", quality=27)
    assert encontrado is not None and encontrado[1] == str(pasta)
    stats = get_stats(caminho)
    assert stats["total"] == 1 and stats["flac"] == 1
    assert (tmp_path / "qobuz_dl.db.bak").exists()  # backup pré-migração


def test_catalogo_novo_schema_v6_e_source_padrao_qobuz(tmp_path):
    caminho = tmp_path / "library.db"
    lib = LibraryDB(caminho)
    with sqlite3.connect(caminho) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 6
    # source omitido cai no vocabulário deste programa.
    album_id = lib.upsert_album(None, "123", "Album", "Artista")
    assert lib.get_album(album_id)["source"] == "qobuz"
