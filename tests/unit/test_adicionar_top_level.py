"""Porta top-level `adicionar`: alias exato de `fila adicionar`.

Paridade com o ultra-core (`python3 -m ultra_core adicionar "LINK"`):
mesma fila única, confirmação em texto puro com nome, `--perfil` e
flags guardadas preservados, `--simular` sem gravar nem consultar o
nome, `--help` antes do link sem adicionar e link inválido sem
devolver a URL crua (query/token).
"""

from __future__ import annotations

import asyncio
import sys

import pytest

from qobuz_dl import cli, fila
from qobuz_dl.commands import SAIDA_POR_COMANDO, qobuz_dl_args

ALBUM = "https://play.qobuz.com/album/abc123"
FAIXA = "https://open.qobuz.com/track/777"


@pytest.fixture(autouse=True)
def _fila_isolada(tmp_path, monkeypatch):
    monkeypatch.setenv("QOBUZ_DL_FILA_DIR", str(tmp_path / "fila"))
    monkeypatch.setenv("QOBUZ_DL_FILA_REDE", "0")
    monkeypatch.delenv("QOBUZ_DL_PROFILE", raising=False)
    monkeypatch.setattr(cli, "CONFIG_PATH", str(tmp_path / "config"))
    monkeypatch.setattr(cli, "CONFIG_FILE", str(tmp_path / "config" / "config.ini"))
    monkeypatch.setattr(cli, "check_for_updates", lambda: None)
    return fila.Fila()


def _rodar(monkeypatch, *argv: str) -> int:
    monkeypatch.setattr(sys, "argv", ["qobuz-dl", *argv])
    with pytest.raises(SystemExit) as saida:
        asyncio.run(cli.async_main())
    return int(saida.value.code or 0)


# --- parser / superfícies ----------------------------------------------------
def test_parser_adicionar_e_alias_add():
    a = qobuz_dl_args().parse_args(["adicionar", ALBUM, FAIXA])
    assert (a.command, a.items) == ("adicionar", [ALBUM, FAIXA])
    b = qobuz_dl_args().parse_args(["add", ALBUM])
    assert b.items == [ALBUM]
    assert "adicionar" in SAIDA_POR_COMANDO
    assert "adicionar" in cli._COMMAND_DESCRIPTIONS_PT


def test_adicionar_dispensa_assistente():
    assert cli._dispensa_assistente(["adicionar", ALBUM]) is True
    assert cli._dispensa_assistente(["--perfil", "casa", "adicionar", ALBUM]) is True


# --- equivalência das portas -------------------------------------------------
def test_top_level_equivale_a_fila_adicionar(monkeypatch, capsys, tmp_path):
    assert _rodar(monkeypatch, "adicionar", ALBUM) == 0
    saida_top = capsys.readouterr().out
    assert fila.Fila().contar_pendentes() == 1
    monkeypatch.setenv("QOBUZ_DL_FILA_DIR", str(tmp_path / "outra"))
    assert _rodar(monkeypatch, "fila", "adicionar", ALBUM) == 0
    assert capsys.readouterr().out == saida_top
    assert "[ QOBUZ · ÁLBUM ] abc123" in saida_top
    assert "\x1b" not in saida_top and "{" not in saida_top


def test_top_level_confirma_com_nome_sem_slug(monkeypatch, capsys):
    monkeypatch.delenv("QOBUZ_DL_FILA_REDE")
    monkeypatch.setattr(
        fila,
        "_buscar_nome_do_dono",
        lambda link, timeout, buscar=None: "Artista — Título",
    )
    assert _rodar(monkeypatch, "adicionar", ALBUM) == 0
    saida = capsys.readouterr().out
    assert "[ QOBUZ · ÁLBUM ] Artista — Título" in saida


def test_top_level_perfil_antes_e_depois_do_link(monkeypatch, capsys):
    assert _rodar(monkeypatch, "--perfil", "casa", "adicionar", ALBUM) == 0
    capsys.readouterr()
    assert _rodar(monkeypatch, "adicionar", FAIXA, "--perfil", "trabalho") == 0
    perfis = {item.link: item.perfil for item in fila.Fila().pendentes()}
    assert perfis == {ALBUM: "casa", FAIXA: "trabalho"}


def test_flags_guardadas_depois_do_link(monkeypatch, capsys):
    assert _rodar(monkeypatch, "adicionar", ALBUM, "-q", "27", "--no-m3u") == 0
    capsys.readouterr()
    (item,) = fila.Fila().pendentes()
    assert item.flags == ["-q", "27", "--no-m3u"]
    # `fila adicionar` guarda do mesmo jeito (mesma porta, mesmo item).
    assert _rodar(monkeypatch, "fila", "adicionar", FAIXA, "-q", "6") == 0
    flags = {i.link: i.flags for i in fila.Fila().pendentes()}
    assert flags[FAIXA] == ["-q", "6"]


def test_flag_antes_do_link_e_uso_errado_sem_adicionar(monkeypatch, capsys):
    assert _rodar(monkeypatch, "adicionar", "-q", "27", ALBUM) == 2
    capsys.readouterr()
    assert fila.Fila().contar_pendentes() == 0


# --- simular -----------------------------------------------------------------
def test_simular_nao_grava_nem_consulta_nome(monkeypatch, capsys):
    monkeypatch.delenv("QOBUZ_DL_FILA_REDE")
    chamadas = []
    monkeypatch.setattr(
        fila,
        "_buscar_nome_do_dono",
        lambda link, timeout, buscar=None: chamadas.append(link) or "X — Y",
    )
    assert _rodar(monkeypatch, "adicionar", "--simular", ALBUM) == 0
    saida = capsys.readouterr().out
    assert "Simulação" in saida and "nada foi gravado" in saida
    assert "[ QOBUZ · ÁLBUM ] abc123" in saida
    assert chamadas == []
    assert fila.Fila().contar_pendentes() == 0
    assert _rodar(monkeypatch, "fila", "adicionar", ALBUM, "--simular") == 0
    assert fila.Fila().contar_pendentes() == 0


def test_executar_simular_e_flags():
    assert fila.executar("adicionar", [ALBUM], simular=True) == 0
    assert fila.Fila().contar_pendentes() == 0
    assert fila.executar("adicionar", [ALBUM], flags=["-q", "27"]) == 0
    (item,) = fila.Fila().pendentes()
    assert item.flags == ["-q", "27"]


# --- ajuda e link inválido ---------------------------------------------------
def test_help_antes_do_link_nao_adiciona(monkeypatch, capsys):
    assert _rodar(monkeypatch, "adicionar", "--help", ALBUM) == 0
    assert fila.Fila().contar_pendentes() == 0


def test_help_depois_do_link_e_flag_guardada(monkeypatch, capsys):
    assert _rodar(monkeypatch, "adicionar", ALBUM, "--help") == 0
    capsys.readouterr()
    (item,) = fila.Fila().pendentes()
    assert item.flags == ["--help"]


def test_link_invalido_sem_query_nem_token(monkeypatch, capsys):
    codigo = _rodar(
        monkeypatch, "adicionar", "https://exemplo.com/album/1?token=segredo123"
    )
    saida = capsys.readouterr().out
    assert codigo == 2
    assert "Link não reconhecido" in saida
    assert "segredo123" not in saida and "token=" not in saida
    assert fila.Fila().contar_pendentes() == 0


def test_sem_link_e_uso_errado(monkeypatch, capsys):
    assert _rodar(monkeypatch, "adicionar") == 2
    assert "adicionar LINK" in capsys.readouterr().err


# --- porta leve --------------------------------------------------------------
def test_porta_leve_simular_e_flags(capsys):
    assert fila.main(["adicionar", "--simular", ALBUM]) == 0
    assert "Simulação" in capsys.readouterr().out
    assert fila.Fila().contar_pendentes() == 0
    assert fila.main(["adicionar", ALBUM, "-q", "27"]) == 0
    capsys.readouterr()
    (item,) = fila.Fila().pendentes()
    assert item.flags == ["-q", "27"]
    assert fila.main(["adicionar", FAIXA, "--help"]) == 0
    flags = {i.link: i.flags for i in fila.Fila().pendentes()}
    assert flags[FAIXA] == ["--help"]


# --- achados do devin (PR #107) ----------------------------------------------
def test_opcao_de_rede_depois_do_link_e_flag_guardada(monkeypatch, capsys):
    assert _rodar(monkeypatch, "adicionar", ALBUM, "--max-workers", "1") == 0
    capsys.readouterr()
    (item,) = fila.Fila().pendentes()
    assert item.flags == ["--max-workers", "1"]
    links, opcoes, guardadas = fila.separar_adicionar(
        ["--max-workers", "1", ALBUM, "--segment-workers=2"]
    )
    assert links == [ALBUM] and "--max-workers" in opcoes
    assert guardadas == ["--segment-workers=2"]


def test_porta_leve_perfil_depois_da_acao_vence(capsys):
    assert (
        fila.main(["--perfil", "casa", "adicionar", ALBUM, "--perfil", "trabalho"]) == 0
    )
    capsys.readouterr()
    (item,) = fila.Fila().pendentes()
    assert item.perfil == "trabalho"
    assert (
        fila.main(["--profile", "casa", "adicionar", FAIXA, "--profile=trabalho"]) == 0
    )
    perfis = {i.link: i.perfil for i in fila.Fila().pendentes()}
    assert perfis[FAIXA] == "trabalho"


def test_consumir_item_nativo_com_flags_delega_ao_dono():
    f = fila.Fila()
    f.adicionar(ALBUM, flags=["-q", "5", "-d", "/musicas/teste"])
    chamadas = []

    async def baixar(links):
        chamadas.append(("nativo", links))

    async def delegar(item, indice, total, diretorio, sessao_atalho=False, **kw):
        chamadas.append(("delegado", item.link, list(item.flags)))
        return {"ok": True, "total": 1, "novas": 1, "falhas": 0}

    resultado = asyncio.run(fila.consumir(baixar, fila=f, delegar=delegar))
    assert resultado.falharam == []
    assert chamadas == [("delegado", ALBUM, ["-q", "5", "-d", "/musicas/teste"])]
    assert f.contar_pendentes() == 0


@pytest.mark.parametrize("flag", ["--help", "--dry-run", "--version"])
def test_consumir_flag_que_nao_baixa_vira_falho(flag):
    f = fila.Fila()
    f.adicionar(ALBUM, perfil="trabalho", flags=[flag])
    chamadas = []

    async def baixar(links):
        chamadas.append(links)

    async def delegar(item, indice, total, diretorio, sessao_atalho=False, **kw):
        chamadas.append(item.link)
        return {"ok": True, "total": 1, "novas": 1, "falhas": 0}

    resultado = asyncio.run(fila.consumir(baixar, fila=f, delegar=delegar))
    assert chamadas == []
    assert resultado.falharam == [ALBUM]
    (falho,) = f.falhos()
    assert flag in falho.motivo


def test_perfil_depois_de_flag_guardada_identifica_o_pedido(capsys):
    assert fila.main(["--perfil", "casa", "adicionar", ALBUM]) == 0
    capsys.readouterr()
    assert (
        fila.main(
            [
                "--perfil",
                "casa",
                "adicionar",
                ALBUM,
                "--max-workers",
                "1",
                "--perfil",
                "trabalho",
            ]
        )
        == 0
    )
    saida = capsys.readouterr().out
    assert "Já está na fila" not in saida
    perfis = {i.perfil: list(i.flags) for i in fila.Fila().pendentes()}
    assert perfis == {"casa": [], "trabalho": ["--max-workers", "1"]}


def test_consumir_delegado_mesmo_perfil_herda_destino_da_sessao():
    f = fila.Fila()
    f.adicionar(ALBUM, flags=["-q", "27"])
    extras_vistos = []

    async def baixar(links):
        raise AssertionError("nativo não devia baixar item com flags")

    async def delegar(item, indice, total, diretorio, sessao_atalho=False, **kw):
        extras_vistos.append(list(kw.get("extra_flags") or []))
        return {"ok": True, "total": 1, "novas": 1, "falhas": 0}

    resultado = asyncio.run(
        fila.consumir(baixar, fila=f, delegar=delegar, destino_nativo="/musicas/viagem")
    )
    assert resultado.falharam == []
    assert extras_vistos == [["-d", "/musicas/viagem"]]


def test_destino_colado_no_item_nao_e_sobrescrito():
    assert fila.tem_destino_guardado(["-d/musicas/teste"])
    assert fila.tem_destino_guardado(["--directory=/musicas/teste"])
    assert not fila.tem_destino_guardado(["-q", "27"])
    f = fila.Fila()
    f.adicionar(ALBUM, flags=["-d/musicas/teste"])
    extras_vistos = []

    async def baixar(links):
        raise AssertionError("nativo não devia baixar item com flags")

    async def delegar(item, indice, total, diretorio, sessao_atalho=False, **kw):
        extras_vistos.append(list(kw.get("extra_flags") or []))
        return {"ok": True, "total": 1, "novas": 1, "falhas": 0}

    resultado = asyncio.run(
        fila.consumir(baixar, fila=f, delegar=delegar, destino_nativo="/outra")
    )
    assert resultado.falharam == []
    assert extras_vistos == [[]]


def test_falha_nao_sobrescreve_destino_do_item():
    f = fila.Fila()
    f.adicionar(ALBUM, flags=["-d/musicas/viagem"])

    async def baixar(links):
        raise AssertionError("nativo não devia baixar item com flags")

    async def delegar(item, indice, total, diretorio, sessao_atalho=False, **kw):
        return {"ok": False, "total": 13, "novas": 12, "falhas": 1}

    resultado = asyncio.run(
        fila.consumir(baixar, fila=f, delegar=delegar, destino_nativo="/musicas/padrao")
    )
    assert resultado.falharam == [ALBUM]
    (falho,) = f.falhos()
    assert list(falho.flags) == ["-d/musicas/viagem"]
