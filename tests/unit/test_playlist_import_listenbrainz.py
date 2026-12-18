"""`playlist_import`: arquivos do ListenBrainz (JSPF e histórico de escutas)."""

import json

import pytest

from qobuz_dl.playlist_import import parse_playlist_file

pytestmark = pytest.mark.unit


def _arquivo(tmp_path, dados, nome="lb.json"):
    caminho = tmp_path / nome
    caminho.write_text(json.dumps(dados), encoding="utf-8")
    return str(caminho)


def test_jspf_da_playlist(tmp_path):
    dados = {
        "playlist": {
            "title": "Mix",
            "track": [
                {"title": "Creep", "creator": "Radiohead", "album": "Pablo Honey"},
                {"title": "Karma Police", "creator": "Radiohead"},
            ],
        }
    }
    assert parse_playlist_file(_arquivo(tmp_path, dados)) == [
        {"artist": "Radiohead", "title": "Creep"},
        {"artist": "Radiohead", "title": "Karma Police"},
    ]


def test_historico_de_escutas_tira_repeticoes_e_mantem_a_ordem(tmp_path):
    def escuta(a, t):
        return {"listened_at": 1, "track_metadata": {"artist_name": a, "track_name": t}}

    dados = [
        escuta("Björk", "Army of Me"),
        escuta("Daft Punk", "Aerodynamic"),
        escuta("björk", "army of me"),
    ]
    assert parse_playlist_file(_arquivo(tmp_path, dados)) == [
        {"artist": "Björk", "title": "Army of Me"},
        {"artist": "Daft Punk", "title": "Aerodynamic"},
    ]


def test_listens_dentro_de_payload(tmp_path):
    dados = {
        "payload": {
            "listens": [
                {"track_metadata": {"artist_name": "A", "track_name": "T"}},
            ]
        }
    }
    assert parse_playlist_file(_arquivo(tmp_path, dados)) == [
        {"artist": "A", "title": "T"}
    ]


def test_formatos_antigos_continuam_iguais(tmp_path):
    spotify = {
        "items": [{"track": {"name": "Creep", "artists": [{"name": "Radiohead"}]}}]
    }
    assert parse_playlist_file(_arquivo(tmp_path, spotify, "s.json")) == [
        {"artist": "Radiohead", "title": "Creep"}
    ]
    generico = [{"title": "Creep", "artist": "Radiohead"}]
    assert parse_playlist_file(_arquivo(tmp_path, generico, "g.json")) == [
        {"artist": "Radiohead", "title": "Creep"}
    ]


def test_jspf_vazio_e_erro(tmp_path):
    with pytest.raises(ValueError):
        parse_playlist_file(_arquivo(tmp_path, {"playlist": {"track": []}}))
