"""Tradução de gêneros em francês (LOCAL_GENRE_MAP + translate_genre)."""

from collections import defaultdict

import pytest

from qobuz_dl import metadata
from qobuz_dl.metadata import _get_tags_to_add, translate_genre
from qobuz_dl.settings import QobuzDLSettings

pytestmark = pytest.mark.unit


def _album(**overrides):
    base = {
        "title": "Álbum Teste",
        "version": "",
        "artist": {"name": "Artista"},
        "genre": {"name": "Jazz vocal"},
        "genres_list": [],
        "release_date_original": "2024-05-01",
        "label": {"name": "Gravadora"},
        "product_type": "album",
        "release_type": "album",
        "tracks_count": 10,
        "duration": 3000,
        "id": 1,
    }
    base.update(overrides)
    return base


def _item():
    return {"title": "Faixa", "track_number": 1, "id": 11, "performer": {"name": "A"}}


def _genero(album):
    tags = _get_tags_to_add(album, _item(), QobuzDLSettings())
    return tags.get("GENRE")


# ------------------------------------------------------------ o dicionário
def test_dicionario_nao_tem_entradas_vazias_nem_identicas():
    assert metadata.LOCAL_GENRE_MAP
    for origem, destino in metadata.LOCAL_GENRE_MAP.items():
        assert origem.strip() and destino.strip()
        assert origem != destino


def test_nenhuma_chave_vira_a_mesma_busca_com_traducoes_diferentes():
    # translate_genre ignora caixa/acento/pontuação: duas chaves que ficam
    # iguais depois disso precisam apontar para a MESMA tradução.
    traducoes = defaultdict(set)
    for origem, destino in metadata.LOCAL_GENRE_MAP.items():
        traducoes[metadata._chave_genero(origem)].add(destino)
    conflitos = {k: v for k, v in traducoes.items() if len(v) > 1}
    assert conflitos == {}


@pytest.mark.parametrize(
    "frances, ingles",
    [
        ("Jazz vocal", "Vocal Jazz"),
        ("Jazz contemporain", "Contemporary Jazz"),
        ("Jazz manouche", "Gypsy Jazz"),
        ("Chanson française", "French Chanson"),
        ("Bandes originales", "Soundtrack"),
        ("Bandes originales de films", "Film Soundtrack"),
        ("Jeux vidéo", "Video Game Soundtrack"),
        ("Séries TV", "TV Soundtrack"),
        ("Comédies musicales", "Musical"),
        ("Musique symphonique", "Symphonic"),
        ("Musique vocale sacrée", "Sacred Vocal Music"),
        ("Opérette", "Operetta"),
        ("Piano solo", "Solo Piano"),
        ("Rock progressif", "Progressive Rock"),
        ("Variété internationale", "International Pop"),
        ("Brésil", "Brazil"),
        ("Afrique", "Africa"),
    ],
)
def test_entradas_novas_da_arvore_de_generos_do_qobuz(frances, ingles):
    assert translate_genre(frances) == ingles


@pytest.mark.parametrize(
    "frances, ingles",
    [
        ("Électronique", "Electronic"),
        ("Classique", "Classical"),
        ("Musiques du monde", "World"),
        ("Enfants", "Children's Music"),
    ],
)
def test_entradas_antigas_continuam_funcionando(frances, ingles):
    assert translate_genre(frances) == ingles


# ----------------------------------------------------------- translate_genre
@pytest.mark.parametrize(
    "variacao, ingles",
    [
        ("jazz VOCAL", "Vocal Jazz"),
        ("JAZZ VOCAL", "Vocal Jazz"),
        ("Electronique", "Electronic"),  # sem acento
        ("electronique", "Electronic"),
        ("Extraits d'opéra", "Opera Excerpts"),  # apóstrofo reto
        ("Extraits d\u2019opéra", "Opera Excerpts"),  # apóstrofo tipográfico
        ("Comedies musicales", "Musical"),
        ("  Jazz vocal  ", "Vocal Jazz"),
    ],
)
def test_ignora_caixa_acento_e_pontuacao(variacao, ingles):
    assert translate_genre(variacao) == ingles


@pytest.mark.parametrize("nome", ["Rock", "Genero Inventado XYZ", "Pop/Rock", "Jazz"])
def test_genero_sem_entrada_volta_como_veio(nome):
    assert translate_genre(nome) == nome


@pytest.mark.parametrize("vazio", ["", None])
def test_vazio_volta_como_veio(vazio):
    assert translate_genre(vazio) == vazio


# ------------------------------------------------------------ nas tags
def test_tag_genre_usa_a_traducao_com_caixa_diferente():
    assert _genero(_album(genre={"name": "jazz VOCAL"})) == "Vocal Jazz"


def test_tag_genre_traduz_o_fallback_da_lista_de_generos():
    album = _album(genre={"name": ""}, genres_list=[])
    item = _item()
    item["genres_list"] = ["Jazz \u2192 Jazz vocal"]

    tags = _get_tags_to_add(album, item, QobuzDLSettings())

    assert tags["GENRE"] == "Vocal Jazz"


def test_tag_genre_de_genero_desconhecido_fica_como_veio():
    assert _genero(_album(genre={"name": "Genero Inventado XYZ"})) == (
        "Genero Inventado XYZ"
    )
