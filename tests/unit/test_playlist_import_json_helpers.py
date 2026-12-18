"""Funções auxiliares do parser de JSON de playlists (`_parse_json` dividida).

A cobertura por formato de arquivo está em test_playlist_import.py e
test_playlist_import_listenbrainz.py; aqui ficam as peças isoladas.
"""

import pytest

from qobuz_dl.playlist_import import (
    _artista_titulo_do_item,
    _json_para_lista,
    _listen_repetida,
)

pytestmark = pytest.mark.unit

FAIXAS = [{"title": "Creep", "artist": "Radiohead"}]


@pytest.mark.parametrize(
    "dados",
    [
        FAIXAS,
        {"items": FAIXAS},
        {"track": FAIXAS},
        {"playlist": {"title": "x", "track": FAIXAS}},
        {"payload": {"listens": FAIXAS}},
    ],
)
def test_json_para_lista_acha_a_lista_em_cada_formato(dados):
    assert _json_para_lista(dados) == FAIXAS


def test_json_para_lista_dict_solto_vira_lista_de_um_item():
    item = {"title": "Creep", "artist": "Radiohead"}
    assert _json_para_lista(item) == [item]


@pytest.mark.parametrize(
    "dados",
    [{"playlist": {"track": None}}, {"payload": {"listens": None}}],
)
def test_json_para_lista_jspf_e_listens_vazios_viram_lista_vazia(dados):
    assert _json_para_lista(dados) == []


@pytest.mark.parametrize("dados", ["texto", 5, None, {"items": "x"}, {"track": 3}])
def test_json_para_lista_sem_lista_reconhecivel_levanta_erro(dados):
    with pytest.raises(ValueError):
        _json_para_lista(dados)


def test_item_spotify_vence_o_formato_generico():
    # Tem "track" (dict) e também "name": quem decide é a ordem dos testes.
    item = {
        "name": "ignorado",
        "track": {"name": "Creep", "artists": [{"name": "Radiohead"}]},
    }
    assert _artista_titulo_do_item(item) == ("Radiohead", "Creep", False)


def test_item_spotify_sem_artistas_fica_sem_artista():
    item = {"track": {"name": "Creep", "artists": []}}
    assert _artista_titulo_do_item(item) == ("", "Creep", False)


def test_item_listenbrainz_e_o_unico_marcado_como_listen():
    item = {"track_metadata": {"artist_name": "Radiohead", "track_name": "Creep"}}
    assert _artista_titulo_do_item(item) == ("Radiohead", "Creep", True)


def test_item_exportify_fica_so_com_o_primeiro_artista():
    item = {"Track Name": "Creep", "Artist Name(s)": "Radiohead, Outro"}
    assert _artista_titulo_do_item(item) == ("Radiohead", "Creep", False)


@pytest.mark.parametrize(
    "artist, esperado",
    [({"name": "Radiohead"}, "Radiohead"), ("Radiohead", "Radiohead"), (42, "42")],
)
def test_item_lastfm_aceita_artista_dict_texto_ou_numero(artist, esperado):
    item = {"name": "Creep", "artist": artist}
    assert _artista_titulo_do_item(item) == (esperado, "Creep", False)


@pytest.mark.parametrize(
    "item, esperado",
    [
        ({"title": " Creep ", "artist": "Radiohead"}, ("Radiohead", "Creep")),
        ({"title": "Creep", "artists": ["Radiohead", "Outro"]}, ("Radiohead", "Creep")),
        ({"title": "Creep", "artists": []}, ("", "Creep")),
        ({"name": "Creep", "creator": "Radiohead"}, ("Radiohead", "Creep")),
        ({"title": "Creep"}, ("", "Creep")),
    ],
)
def test_item_generico_cobre_as_variantes(item, esperado):
    artist, title, listen = _artista_titulo_do_item(item)
    assert (artist, title) == esperado
    assert listen is False


def test_listen_repetida_ignora_caixa_e_espacos():
    vistos = set()
    assert _listen_repetida("Radiohead", "Creep", vistos) is False
    assert _listen_repetida("  RADIOHEAD ", "creep  ", vistos) is True
    assert _listen_repetida("Radiohead", "Karma Police", vistos) is False
    assert len(vistos) == 2
