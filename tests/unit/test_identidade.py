"""identidade.py: "é a mesma música?" em níveis de certeza.

Mesmo ISRC válido = mesma gravação (pode agir). Mesmo artista e título-base com
ISRC diferente = outra versão (só informa). O resto nunca é agrupado.
"""

import os

import pytest

from qobuz_dl import identidade as ident
from qobuz_dl.identidade import LeituraFaixa

pytestmark = pytest.mark.unit

ISRC_A = "GBAYE9700001"
ISRC_B = "GBAYE1100002"


def _l(caminho, titulo="Creep", artista="Radiohead", isrc="", duracao=238.0):
    return LeituraFaixa(caminho, isrc, titulo, artista, duracao)


# ------------------------------------------------------------ separar_titulo
@pytest.mark.parametrize(
    "titulo, base, marcas",
    [
        ("Creep", "Creep", set()),
        ("Creep (Remastered 2011)", "Creep", {"remaster"}),
        ("Creep [Remastered]", "Creep", {"remaster"}),
        ("Halo - Live at Wembley", "Halo", {"ao vivo"}),
        ("Karma Police - Remaster", "Karma Police", {"remaster"}),
        ("Hey Jude (Deluxe Edition) [Mono]", "Hey Jude", {"deluxe", "edição", "mono"}),
        ("Música (Ao Vivo)", "Música", {"ao vivo"}),
        ("Chanson (Version Acoustique)", "Chanson", {"acústica", "edição"}),
        ("Canción (Versión Acústica)", "Canción", {"acústica", "edição"}),
        ("Song (Radio Edit)", "Song", {"edit"}),
        ("Remix Tape", "Remix Tape", set()),  # sem parênteses nem " - ": não corta
    ],
)
def test_separar_titulo_tira_so_os_qualificadores_de_versao(titulo, base, marcas):
    assert ident.separar_titulo(titulo) == (base, marcas)


@pytest.mark.parametrize(
    "titulo",
    ["Song (feat. Outro)", "Part 2 - Outro", "Intro (Interlude)", "Wish You Were Here"],
)
def test_separar_titulo_mantem_o_que_muda_a_musica(titulo):
    base, marcas = ident.separar_titulo(titulo)
    assert base == titulo
    assert marcas == set()


def test_separar_titulo_vazio():
    assert ident.separar_titulo(None) == ("", set())
    assert ident.separar_titulo("") == ("", set())


# -------------------------------------------------------------- normalizar_isrc
@pytest.mark.parametrize(
    "bruto, esperado",
    [
        ("GBAYE9700001", "GBAYE9700001"),
        ("gb-aye-97-00001", "GBAYE9700001"),
        (" GBAYE9700001 ", "GBAYE9700001"),
        ("000000000000", ""),  # lixo comum em tags
        ("ABC", ""),
        ("", ""),
        (None, ""),
    ],
)
def test_normalizar_isrc_aceita_so_o_formato_valido(bruto, esperado):
    assert ident.normalizar_isrc(bruto) == esperado


# ------------------------------------------------------------ agrupar_por_isrc
def test_agrupar_por_isrc_junta_a_mesma_gravacao_de_lancamentos_diferentes():
    leituras = [
        _l("/m/album/creep.flac", isrc=ISRC_A),
        _l("/m/single/creep.flac", isrc="gb-aye-97-00001"),
        _l("/m/outra.flac", titulo="Karma", isrc=ISRC_B),
    ]

    assert ident.agrupar_por_isrc(leituras) == {
        f"isrc:{ISRC_A}": ["/m/album/creep.flac", "/m/single/creep.flac"]
    }


def test_agrupar_por_isrc_ignora_isrc_invalido_ou_ausente():
    leituras = [
        _l("/m/a.flac", isrc="000000000000"),
        _l("/m/b.flac", isrc="000000000000"),
        _l("/m/c.flac", isrc=""),
        _l("/m/d.flac", isrc=""),
    ]

    assert ident.agrupar_por_isrc(leituras) == {}


def test_agrupar_por_isrc_mesmo_arquivo_duas_vezes_nao_vira_duplicata():
    leituras = [_l("/m/a.flac", isrc=ISRC_A), _l("/m/a.flac", isrc=ISRC_A)]

    assert ident.agrupar_por_isrc(leituras) == {}


# ----------------------------------------------------------------- unir_grupos
def test_unir_grupos_junta_o_que_divide_arquivo():
    md5 = {"md5:1": ["/a", "/b"]}
    isrc = {f"isrc:{ISRC_A}": ["/b", "/c"], f"isrc:{ISRC_B}": ["/x", "/y"]}

    unidos = ident.unir_grupos(md5, isrc)

    assert sorted(unidos.values()) == [["/a", "/b", "/c"], ["/x", "/y"]]


def test_unir_grupos_e_transitivo():
    unidos = ident.unir_grupos({"a": ["1", "2"]}, {"b": ["2", "3"]}, {"c": ["3", "4"]})

    assert list(unidos.values()) == [["1", "2", "3", "4"]]


def test_unir_grupos_sem_nada_devolve_vazio():
    assert ident.unir_grupos() == {}
    assert ident.unir_grupos({}, {}) == {}


# -------------------------------------------------------------- agrupar_versoes
def test_versoes_remaster_com_isrc_diferente_aparece_como_outra_versao():
    leituras = [
        _l("/m/creep.flac", titulo="Creep", isrc=ISRC_A),
        _l("/m/creep_rm.flac", titulo="Creep (Remastered 2011)", isrc=ISRC_B),
    ]

    (grupo,) = ident.agrupar_versoes(leituras)

    assert grupo["obra"] == "Radiohead — Creep"
    assert [v["qualificadores"] for v in grupo["versoes"]] == [[], ["remaster"]]
    assert [v["isrc"] for v in grupo["versoes"]] == [ISRC_A, ISRC_B]


def test_versoes_mesmo_isrc_e_uma_so_gravacao_nao_e_outra_versao():
    leituras = [
        _l("/m/album/creep.flac", isrc=ISRC_A),
        _l("/m/single/creep.flac", isrc=ISRC_A),
    ]

    assert ident.agrupar_versoes(leituras) == []


def test_versoes_ao_vivo_e_estudio_sao_versoes_diferentes():
    leituras = [
        _l("/m/estudio.flac", titulo="Halo", artista="Beyoncé", isrc=ISRC_A),
        _l("/m/live.flac", titulo="Halo (Live)", artista="Beyoncé", isrc=ISRC_B),
    ]

    (grupo,) = ident.agrupar_versoes(leituras)

    assert {tuple(v["qualificadores"]) for v in grupo["versoes"]} == {(), ("ao vivo",)}


def test_versoes_artistas_diferentes_com_o_mesmo_titulo_nao_se_misturam():
    leituras = [
        _l("/m/a.flac", titulo="Intro", artista="Banda A", isrc=ISRC_A),
        _l("/m/b.flac", titulo="Intro", artista="Banda B", isrc=ISRC_B),
    ]

    assert ident.agrupar_versoes(leituras) == []


def test_versoes_ignora_acento_caixa_e_parceiros_no_artista():
    leituras = [
        _l("/m/a.flac", titulo="Halo", artista="Beyoncé", isrc=ISRC_A),
        _l(
            "/m/b.flac", titulo="HALO (Acoustic)", artista="BEYONCE, Outro", isrc=ISRC_B
        ),
    ]

    assert len(ident.agrupar_versoes(leituras)) == 1


def test_versoes_sem_isrc_arquivos_diferentes_contam_como_versoes_diferentes():
    leituras = [_l("/m/a.flac", titulo="Creep"), _l("/m/b.flac", titulo="Creep (Live)")]

    assert len(ident.agrupar_versoes(leituras)) == 1


@pytest.mark.parametrize(
    "artista, titulo", [("", "Creep"), ("Radiohead", ""), ("Radiohead", "!")]
)
def test_versoes_sem_artista_ou_titulo_util_nao_agrupa(artista, titulo):
    leituras = [
        _l("/m/a.flac", titulo=titulo, artista=artista),
        _l("/m/b.flac", titulo=titulo, artista=artista),
    ]

    assert ident.agrupar_versoes(leituras) == []


# --------------------------------------------------------------------- leitura
@pytest.mark.parametrize("extensao", ["flac", "mp3"])
def test_ler_faixa_com_arquivo_ilegivel_devolve_so_o_caminho(
    tmp_path, monkeypatch, extensao
):
    # O mutagen levanta erro em arquivo quebrado; o leitor não pode propagar.
    def quebrar(_caminho):
        raise ValueError("arquivo ilegível")

    monkeypatch.setattr(ident, "_ler_flac", quebrar)
    monkeypatch.setattr(ident, "_ler_mp3", quebrar)
    arquivo = str(tmp_path / f"quebrado.{extensao}")

    assert ident.ler_faixa(arquivo) == LeituraFaixa(arquivo)


def test_listar_audio_pula_a_pasta_de_duplicatas(tmp_path):
    (tmp_path / "a.flac").write_bytes(b"x")
    (tmp_path / "b.txt").write_bytes(b"x")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "c.MP3").write_bytes(b"x")
    (tmp_path / "_duplicatas").mkdir()
    (tmp_path / "_duplicatas" / "d.flac").write_bytes(b"x")

    achados = ident.listar_audio(str(tmp_path))

    assert [p.replace(str(tmp_path), "").replace(os.sep, "/") for p in achados] == [
        "/a.flac",
        "/sub/c.MP3",
    ]
