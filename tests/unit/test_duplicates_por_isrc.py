"""duplicates --por-isrc e --versoes (níveis de certeza do identidade.py)."""

import os
from types import SimpleNamespace

import pytest

from qobuz_dl import duplicates_cmd as dup
from qobuz_dl.identidade import LeituraFaixa

pytestmark = pytest.mark.unit

ISRC_A = "GBAYE9700001"
ISRC_B = "GBAYE1100002"


def _arq(raiz, rel, tamanho=10):
    caminho = os.path.join(str(raiz), *rel.split("/"))
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    with open(caminho, "wb") as f:
        f.write(b"x" * tamanho)
    return caminho


def _args(**kw):
    base = dict(
        DIR=None,
        mover=False,
        desfazer=False,
        historico=False,
        versoes=False,
        por_isrc=False,
        json=False,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _buscar(grupos):
    async def buscar(_pasta):
        return grupos

    return buscar


def _leitor(tabela):
    """Leitor falso: {caminho: (isrc, titulo, artista)}."""

    def ler(caminho):
        isrc, titulo, artista = tabela.get(caminho, ("", "", ""))
        return LeituraFaixa(caminho, isrc, titulo, artista, 200.0)

    return ler


@pytest.fixture
def saida(monkeypatch):
    """Captura o que sairia em --json."""
    coletado = []
    monkeypatch.setattr(dup.ui, "emit_json", coletado.append)
    return coletado


# ----------------------------------------------------------------- --por-isrc
async def test_sem_por_isrc_a_mesma_gravacao_em_lancamentos_diferentes_passa(
    tmp_path, saida
):
    album = _arq(tmp_path, "album/creep.flac", 50)
    single = _arq(tmp_path, "single/creep.flac", 40)
    leitor = _leitor(
        {album: (ISRC_A, "Creep", "Radiohead"), single: (ISRC_A, "Creep", "Radiohead")}
    )

    codigo = await dup.cmd_duplicates(
        _args(json=True), directory=str(tmp_path), buscar=_buscar({}), leitor=leitor
    )

    assert codigo == 0
    assert saida == []  # nada achado: o MD5 não pega masterizações diferentes


async def test_com_por_isrc_agrupa_a_mesma_gravacao_e_mantem_a_melhor_copia(
    tmp_path, saida
):
    album = _arq(tmp_path, "album/creep.flac", 50)
    single = _arq(tmp_path, "single/creep.flac", 40)
    leitor = _leitor(
        {album: (ISRC_A, "Creep", "Radiohead"), single: (ISRC_A, "Creep", "Radiohead")}
    )

    await dup.cmd_duplicates(
        _args(json=True, por_isrc=True),
        directory=str(tmp_path),
        buscar=_buscar({}),
        leitor=leitor,
    )

    assert saida == [[{"fica": album, "sobras": [single]}]]


async def test_por_isrc_junta_o_grupo_do_md5_com_o_do_isrc_em_um_so(tmp_path, saida):
    a = _arq(tmp_path, "a.flac", 50)
    b = _arq(tmp_path, "b.flac", 40)
    c = _arq(tmp_path, "c.flac", 30)
    leitor = _leitor(
        {b: (ISRC_A, "Creep", "Radiohead"), c: (ISRC_A, "Creep", "Radiohead")}
    )

    await dup.cmd_duplicates(
        _args(json=True, por_isrc=True),
        directory=str(tmp_path),
        buscar=_buscar({"md5:1": [a, b]}),
        leitor=leitor,
    )

    (plano,) = saida
    assert len(plano) == 1  # um grupo, não dois
    assert plano[0]["fica"] == a
    assert sorted(plano[0]["sobras"]) == sorted([b, c])


async def test_por_isrc_com_mover_tira_so_as_sobras_e_o_desfazer_devolve(tmp_path):
    album = _arq(tmp_path, "album/creep.flac", 50)
    single = _arq(tmp_path, "single/creep.flac", 40)
    leitor = _leitor(
        {album: (ISRC_A, "Creep", "Radiohead"), single: (ISRC_A, "Creep", "Radiohead")}
    )

    await dup.cmd_duplicates(
        _args(por_isrc=True, mover=True),
        directory=str(tmp_path),
        buscar=_buscar({}),
        leitor=leitor,
    )

    assert os.path.exists(album) and not os.path.exists(single)
    assert os.path.isdir(tmp_path / dup.PASTA_SOBRAS)

    await dup.cmd_duplicates(
        _args(desfazer=True), directory=str(tmp_path), buscar=_buscar({})
    )
    assert os.path.exists(single)


async def test_por_isrc_nao_agrupa_isrc_diferente_nem_invalido(tmp_path, saida):
    a = _arq(tmp_path, "a.flac", 50)
    b = _arq(tmp_path, "b.flac", 40)
    c = _arq(tmp_path, "c.flac", 30)
    d = _arq(tmp_path, "d.flac", 20)
    leitor = _leitor(
        {
            a: (ISRC_A, "Creep", "Radiohead"),
            b: (ISRC_B, "Creep (Remastered)", "Radiohead"),
            c: ("000000000000", "X", "Y"),
            d: ("000000000000", "Z", "W"),
        }
    )

    await dup.cmd_duplicates(
        _args(json=True, por_isrc=True),
        directory=str(tmp_path),
        buscar=_buscar({}),
        leitor=leitor,
    )

    assert saida == []


# ------------------------------------------------------------------- --versoes
async def test_versoes_lista_remaster_e_original_sem_mover_nada(tmp_path, saida):
    orig = _arq(tmp_path, "orig/creep.flac", 50)
    rm = _arq(tmp_path, "rm/creep.flac", 40)
    leitor = _leitor(
        {
            orig: (ISRC_A, "Creep", "Radiohead"),
            rm: (ISRC_B, "Creep (Remastered 2011)", "Radiohead"),
        }
    )

    codigo = await dup.cmd_duplicates(
        _args(json=True, versoes=True), directory=str(tmp_path), leitor=leitor
    )

    assert codigo == 0
    (grupos,) = saida
    assert grupos[0]["obra"] == "Radiohead — Creep"
    assert [v["qualificadores"] for v in grupos[0]["versoes"]] == [[], ["remaster"]]
    assert os.path.exists(orig) and os.path.exists(rm)
    assert not os.path.exists(tmp_path / dup.PASTA_SOBRAS)


def test_versoes_e_mover_sao_exclusivos_no_parser():
    # --versoes só informa: o parser não deixa combiná-la com --mover.
    from qobuz_dl import commands

    parser = commands.qobuz_dl_args()
    with pytest.raises(SystemExit):
        parser.parse_args(["duplicates", "--versoes", "--mover"])


async def test_versoes_pasta_inexistente_devolve_1(tmp_path):
    codigo = await dup.cmd_duplicates(
        _args(versoes=True), directory=str(tmp_path / "nao-existe")
    )

    assert codigo == 1


async def test_versoes_sem_nada_a_mostrar_devolve_0(tmp_path, saida):
    _arq(tmp_path, "a.flac")

    codigo = await dup.cmd_duplicates(
        _args(json=True, versoes=True),
        directory=str(tmp_path),
        leitor=_leitor({}),
    )

    assert codigo == 0
    assert saida == [[]]


def test_parser_aceita_por_isrc_com_mover_e_versoes_sozinha():
    from qobuz_dl import commands

    parser = commands.qobuz_dl_args()

    assert parser.parse_args(["duplicates", "--por-isrc", "--mover"]).por_isrc is True
    assert parser.parse_args(["duplicates", "--versoes"]).versoes is True
    assert parser.parse_args(["duplicates"]).por_isrc is False
