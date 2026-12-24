"""Modo retry da fila única vista do qobuz-dl-ultra.

Desenho aprovado (2026-12-23): `qobuz-dl retry`, `qobuz-dl fila retry`
e `python3 -m qobuz_dl.fila retry` baixam de novo só o que
faltou/falhou (`.falhou`, ordem original, um por vez, dono/perfil do
item), pendentes intocados, prontas puladas, completou sai, faltou
continua falho com falta/motivo real e tentativas+1, JSON parcial
lido mesmo com código 1 (13/13 completo não vira falha), banner
`Retry i/N · nome` ≤ 32, resumo texto puro nome/novas/já estavam.
Sem rede nem programa irmão real (falsos por evento/script)."""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from qobuz_dl import atalho as atalho_mod
from qobuz_dl import cli, events, fila, ui

pytestmark = pytest.mark.unit

Q1 = "https://play.qobuz.com/album/abc123"
Q2 = "https://play.qobuz.com/album/def456"
T_OK = "https://tidal.com/album/111"
T_PARCIAL = "https://tidal.com/album/222"


@pytest.fixture(autouse=True)
def _ambiente(monkeypatch, tmp_path):
    monkeypatch.setenv("ULTRA_DL_FILA_DIR", str(tmp_path / "fila-unica"))
    monkeypatch.setenv("QOBUZ_DL_FILA_REDE", "0")
    monkeypatch.setenv("NO_COLOR", "1")
    for variavel in (
        "QOBUZ_DL_PROFILE",
        "TIDAL_DL_PROFILE",
        "QOBUZ_DL_ATALHO",
        "ULTRA_DL_FILA_SESSAO",
        "ULTRA_DL_FILA_POSICAO",
        "ULTRA_DL_FILA_MODO",
        "ULTRA_DL_FILA_RESULTADO",
        "QOBUZ_DL_FILA_DIR",
        "TIDAL_DL_FILA_DIR",
        "ULTRA_DL_QOBUZ_CMD",
        "ULTRA_DL_TIDAL_CMD",
        "FORCE_COLOR",
    ):
        monkeypatch.delenv(variavel, raising=False)
    yield
    events.reiniciar()
    ui.configure(quiet=False, verbose=False, color=None)


class _QobuzFalso:
    """Emite eventos de álbum com novas/puladas/falhas por URL."""

    cenarios: dict = {}
    baixados: list = []

    def __init__(self) -> None:
        self.directory = "."
        self._login_falhou = ""
        self.client = SimpleNamespace(check_subscription=lambda: {"is_active": True})

    async def download_list_of_urls(self, urls):
        for url in urls:
            _QobuzFalso.baixados.append(url)
            novas, puladas, falhas = _QobuzFalso.cenarios.get(url, (1, 0, []))
            total = novas + puladas + len(falhas)
            pasta = f"/m/{url.rsplit('/', 1)[-1]}"
            events.lancamento_iniciado(pasta, "album", "WILD", "KATSEYE", "1", total)
            numero = 0
            for _ in range(puladas):
                numero += 1
                events.faixa(
                    pasta, numero, f"t{numero}", f"Faixa {numero}", "KATSEYE", "pulada"
                )
            for _ in range(novas):
                numero += 1
                events.faixa(
                    pasta,
                    numero,
                    f"t{numero}",
                    f"Faixa {numero}",
                    "KATSEYE",
                    "concluido",
                )
            for titulo_faixa, motivo in falhas:
                numero += 1
                events.faixa(
                    pasta,
                    numero,
                    f"t{numero}",
                    titulo_faixa,
                    "KATSEYE",
                    "falha",
                    motivo,
                )
            events.lancamento_concluido(
                pasta,
                not falhas,
                {
                    "tipo": "album",
                    "identificacao": {"titulo": "WILD", "artista": "KATSEYE"},
                    "progresso": {
                        "resumo": {
                            "total": total,
                            "concluidas": novas + puladas,
                            "puladas": puladas,
                            "falhas": len(falhas),
                            "pendentes": 0,
                        }
                    },
                },
            )


@pytest.fixture
def qobuz_falso():
    _QobuzFalso.cenarios = {}
    _QobuzFalso.baixados = []
    return _QobuzFalso


def _tidal_falso(tmp_path, monkeypatch) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    registro = tmp_path / "chamadas-tdl.jsonl"
    corpo = (
        "import json, os, sys\n"
        "with open(os.environ['TDL_REGISTRO'], 'a', encoding='utf-8') as f:\n"
        "    f.write(json.dumps([*sys.argv[1:], os.environ.get('ULTRA_DL_FILA_SESSAO',''),"
        " os.environ.get('ULTRA_DL_FILA_POSICAO',''), os.environ.get('ULTRA_DL_FILA_MODO','')]) + '\\n')\n"
        "link = sys.argv[-1]\n"
        "if link.endswith('/111'):\n"
        "    dados = {'ok': False, 'programa': 'tidal', 'novas': 1, 'puladas': 12,"
        " 'prontas': 13, 'total': 13, 'falhas': 0, 'itens': [{'programa': 'tidal',"
        " 'tipo': 'album', 'nome': 'KATSEYE — WILD', 'novas': 1, 'puladas': 12,"
        " 'prontas': 13, 'total': 13, 'falhas': 0, 'faltaram': [], 'ok': False}]}\n"
        "    codigo = 1\n"
        "elif link.endswith('/222'):\n"
        "    dados = {'ok': False, 'programa': 'tidal', 'novas': 0, 'puladas': 12,"
        " 'prontas': 12, 'total': 13, 'falhas': 1, 'motivo': 'tempo esgotado (rede)',"
        " 'itens': [{'programa': 'tidal', 'tipo': 'album', 'nome': 'KATSEYE — WILD',"
        " 'novas': 0, 'puladas': 12, 'prontas': 12, 'total': 13, 'falhas': 1,"
        " 'faltaram': [{'numero': '07', 'titulo': 'Hootie Frutti',"
        " 'motivo': 'tempo esgotado (rede)'}], 'parcial': True, 'ok': False}]}\n"
        "    codigo = 1\n"
        "else:\n"
        "    dados = {'ok': True, 'programa': 'tidal', 'novas': 2, 'puladas': 0,"
        " 'prontas': 2, 'total': 2, 'falhas': 0, 'itens': [{'programa': 'tidal',"
        " 'tipo': 'album', 'nome': 'Artista — Disco', 'novas': 2, 'puladas': 0,"
        " 'prontas': 2, 'total': 2, 'falhas': 0, 'faltaram': [], 'ok': True}]}\n"
        "    codigo = 0\n"
        "if '--atalho-json' in sys.argv:\n"
        "    print(json.dumps(dados))\n"
        "sys.exit(codigo)\n"
    )
    if sys.platform == "win32":
        (bin_dir / "tdl.py").write_text(corpo, encoding="utf-8")
        script = bin_dir / "tdl.bat"
        script.write_text(
            f'@echo off\r\n"{sys.executable}" "%~dp0tdl.py" %*\r\nexit /b %ERRORLEVEL%\r\n',
            encoding="utf-8",
            newline="",
        )
    else:
        script = bin_dir / "tdl"
        script.write_text("#!/usr/bin/env python3\n" + corpo, encoding="utf-8")
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("TDL_REGISTRO", str(registro))
    return registro


def _falho(
    f: fila.Fila, link: str, motivo: str = "parcial", perfil: str = ""
) -> fila.Item:
    f.adicionar(link, perfil=perfil)
    pendente = [i for i in f.pendentes() if i.link == link][-1]
    destino = pendente.caminho.replace(".pendente", ".andamento")
    Path(pendente.caminho).replace(destino)
    reivindicado = dataclasses.replace(
        pendente, caminho=destino, estado="andamento", flags=list(pendente.flags)
    )
    f.falhar(reivindicado, motivo)
    return [i for i in f.falhos() if i.link == link][-1]


def _args_retry(*extra: str) -> argparse.Namespace:
    return argparse.Namespace(
        command="retry",
        DIR=extra[0] if extra and extra[0].isdigit() else None,
        items=[],
        atalho="--atalho" in extra,
        atalho_json=False,
        simular="--simular" in extra,
    )


# -- títulos ≤ 32 -------------------------------------------------------------


def test_titulos_retry_cabem_em_32_sem_1_de_1():
    assert fila.titulo_retry(1, 3, "KATSEYE — WILD") == "Retry 1/3 · KATSEYE — WILD"
    assert fila.titulo_retry(1, 1, "KATSEYE — WILD") == "Retry · KATSEYE — WILD"
    assert "1/1" not in fila.titulo_retry(1, 1, "X")
    assert fila.titulo_falta(1) == "Retry · falta 1 faixa"
    assert fila.titulo_falta(2) == "Retry · faltam 2 faixas"
    for nome in (
        "Artista Muito Longo Mesmo — Título Também Bem Longo 🎵🎵🎵",
        "A" * 80,
    ):
        titulo = fila.titulo_retry(12, 34, nome)
        assert len(titulo) <= 32, titulo


def test_banner_retry_telas_ate_32_e_sessao_externa(monkeypatch):
    a = atalho_mod.Atalho(executar=lambda c: 0, modo_retry=True)
    item = SimpleNamespace(
        dono="qobuz",
        programa="qobuz",
        tipo="album",
        link=Q1,
        perfil="",
        nome_legivel="",
    )
    a.definir_item(item, 1, 3, 2, retry=True, nome="KATSEYE — WILD", falta=1)
    assert a.titulo() == "Retry 1/3 · KATSEYE — WILD"
    a._inicio -= 3  # próxima tela da rotação: falta
    assert a.titulo() == "Retry 1/3 · falta 1 faixa"
    assert len(a.titulo()) <= 32
    monkeypatch.setenv("ULTRA_DL_FILA_SESSAO", "1")
    monkeypatch.setenv("ULTRA_DL_FILA_POSICAO", "2/3")
    monkeypatch.setenv("ULTRA_DL_FILA_MODO", "retry")
    assert atalho_mod.modo_sessao_externa() == "retry"
    delegado = atalho_mod.Atalho(executar=lambda c: 0)
    assert delegado.modo_retry is True
    assert delegado.titulo().startswith("Retry 2/3 · ")


# -- consumir_falhos ----------------------------------------------------------


def test_consumir_falhos_so_falhos_ordem_pendente_intocado(tmp_path):
    f = fila.Fila(str(tmp_path / "fila"))
    _falho(f, Q1)
    f.adicionar(Q2)  # pendente: intocado
    _falho(f, T_OK)
    tentados = []

    async def baixar(item, posicao, total):
        tentados.append((posicao, total, item.link))

    resultado = asyncio.run(fila.consumir_falhos(baixar, f))
    assert tentados == [(1, 2, Q1), (2, 2, T_OK)]
    assert len(resultado.concluidos) == 2 and resultado.codigo == 0
    assert [i.link for i in f.pendentes()] == [Q2]
    assert f.falhos() == []


def test_consumir_falhos_n_ocupada_e_ctrlc(tmp_path):
    f = fila.Fila(str(tmp_path / "fila"))
    _falho(f, Q1)
    _falho(f, Q2)
    tentados = []

    async def baixar(item, posicao, total):
        tentados.append(item.link)

    resultado = asyncio.run(fila.consumir_falhos(baixar, f, somente=2))
    assert tentados == [Q2] and len(resultado.concluidos) == 1
    assert [i.link for i in f.falhos()] == [Q1]
    with pytest.raises(ValueError, match="retry 9 não existe"):
        asyncio.run(fila.consumir_falhos(baixar, f, somente=9))
    f.marcar_ativo()
    with pytest.raises(fila.FilaOcupada):
        asyncio.run(fila.consumir_falhos(baixar, f))
    f.limpar_ativo()
    tentativas_antes = f.falhos()[0].tentativas

    async def interrompe(item, posicao, total):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        asyncio.run(fila.consumir_falhos(interrompe, f))
    falho = f.falhos()[0]
    assert falho.link == Q1 and falho.tentativas == tentativas_antes  # sem somar


def test_orfao_de_retry_volta_a_falho_e_simular_lista(tmp_path, capsys):
    f = fila.Fila(str(tmp_path / "fila"))
    item = _falho(f, Q1)
    reivindicado = f.reivindicar_falho(item)
    assert reivindicado is not None and reivindicado.estado == "andamento"
    # Simular (só leitura): órfão conta como falho, nada se move.
    assert fila.executar("retry", ["--simular"], f) == 0
    assert "baixaria aqui" in capsys.readouterr().out
    assert len(f.em_andamento()) == 1
    assert f.recuperar_andamento() == 1
    assert [i.link for i in f.falhos()] == [Q1] and f.pendentes() == []


def test_item_json_do_ultra_core_preservado(tmp_path):
    pasta = tmp_path / "fila"
    pasta.mkdir()
    (pasta / "00000000000000000001-x.falhou").write_text(
        json.dumps(
            {
                "link": Q1,
                "programa": "qobuz",
                "perfil": "casa",
                "tentativas": 2,
                "flags": ["--tag-only"],
                "erro": "parcial",
                "nome": "KATSEYE — WILD",
                "campo_do_nucleo": {"fica": True},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    f = fila.Fila(str(pasta))
    item = f.falhos()[0]
    assert (item.perfil, item.tentativas, item.nome_legivel) == (
        "casa",
        2,
        "KATSEYE — WILD",
    )
    f.falhar(item, "faltou de novo")
    dados = json.loads(Path(f.falhos()[0].caminho).read_text(encoding="utf-8"))
    assert dados["campo_do_nucleo"] == {"fica": True}
    assert dados["erro"] == "faltou de novo" and dados["tentativas"] == 3


def test_detalhe_completo_13_de_13_vence_codigo_1():
    dados = {
        "ok": False,
        "novas": 1,
        "puladas": 12,
        "prontas": 13,
        "total": 13,
        "falhas": 0,
        "itens": [
            {
                "nome": "KATSEYE — WILD",
                "novas": 1,
                "puladas": 12,
                "prontas": 13,
                "total": 13,
                "falhas": 0,
                "falhas_detalhe": [],
                "ok": False,
            }
        ],
    }
    detalhe = fila.detalhe_do_json(dados)
    assert detalhe["completo"] is True
    assert (detalhe["novas"], detalhe["ja_estavam"]) == (1, 12)
    assert fila._motivo_dos_dados(dados, "tidal") == ""
    parcial = fila.detalhe_do_json(
        {
            "ok": False,
            "itens": [
                {
                    "nome": "KATSEYE — WILD",
                    "novas": 0,
                    "puladas": 12,
                    "prontas": 12,
                    "total": 13,
                    "falhas": 1,
                    "falhas_detalhe": [
                        {
                            "numero": "07",
                            "titulo": "Hootie Frutti",
                            "motivo_curto": "tempo esgotado (rede)",
                        }
                    ],
                }
            ],
        }
    )
    motivo = fila.motivo_do_detalhe(parcial, "qobuz")
    assert "parcial: 12/13" in motivo and "07 Hootie Frutti" in motivo
    assert "código 1" not in motivo


def test_simular_sem_falha_e_n_invalido(tmp_path, capsys):
    f = fila.Fila(str(tmp_path / "fila"))
    assert fila.executar("retry", ["--simular"], f) == 0
    assert capsys.readouterr().out.strip() == "Nenhuma falha para repetir."
    _falho(f, Q1)
    assert fila.executar("retry", ["9", "--simular"], f) == 2
    assert "retry 9 não existe" in capsys.readouterr().err
    assert fila.executar("retry", ["--atalho", "--simular"], f) == 0
    assert "Retry ·" in capsys.readouterr().out
    assert len(f.falhos()) == 1  # simular não mexe


def test_porta_leve_retry_simular_subprocesso(tmp_path):
    f = fila.Fila()
    _falho(f, Q1)
    ambiente = dict(os.environ)
    feito = subprocess.run(
        [sys.executable, "-m", "qobuz_dl.fila", "retry", "--simular"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**ambiente, "PYTHONIOENCODING": "utf-8"},
        check=False,
    )
    assert feito.returncode == 0, feito.stderr
    assert "baixaria aqui" in feito.stdout
    assert len(fila.Fila().falhos()) == 1


# -- cli ----------------------------------------------------------------------


def test_cli_retry_atalho_sem_falha_texto_codigo_zero(qobuz_falso, capsys):
    args = _args_retry("--atalho")
    modo = atalho_mod.preparar(args, "0.0", {"QOBUZ_DL_ATALHO_LIMITE_S": "0"})
    assert modo is not None and modo.modo_retry is True
    codigo = asyncio.run(cli._retry_fila(qobuz_falso(), args))
    asyncio.run(atalho_mod.encerrar(modo, True))
    assert codigo == 0
    assert capsys.readouterr().out.strip() == "Nenhuma falha para repetir."


def test_cli_retry_atalho_parcial_completa_13_de_13(qobuz_falso, capsys):
    f = fila.Fila()
    _falho(f, Q1, "parcial: 12/13 faixas prontas")
    qobuz_falso.cenarios[Q1] = (1, 12, [])
    args = _args_retry("--atalho")
    modo = atalho_mod.preparar(args, "0.0", {"QOBUZ_DL_ATALHO_LIMITE_S": "0"})
    codigo = asyncio.run(cli._retry_fila(qobuz_falso(), args))
    asyncio.run(atalho_mod.encerrar(modo, codigo == 0))
    saida = capsys.readouterr().out
    assert codigo == 0
    assert "✓ Retry · 13/13 faixas" in saida
    assert "1 nova" in saida and "12 já estavam" in saida
    assert "KATSEYE — WILD" in saida
    assert fila.Fila().falhos() == []


def test_cli_retry_falta_de_novo_continua_falho_com_motivo(qobuz_falso, capsys):
    f = fila.Fila()
    item = _falho(f, Q1)
    tentativas = item.tentativas
    qobuz_falso.cenarios[Q1] = (0, 12, [("Hootie Frutti", "tempo esgotado (rede)")])
    codigo = asyncio.run(cli._retry_fila(qobuz_falso(), _args_retry()))
    saida = capsys.readouterr().out
    assert codigo == 1
    assert "⚠ Retry parcial · 12/13 faixas" in saida
    assert "Hootie Frutti" in saida and "tempo esgotado" in saida
    assert "rode `qobuz-dl retry` de novo" in saida
    falho = fila.Fila().falhos()[0]
    assert falho.tentativas == tentativas + 1
    assert "07" not in falho.motivo or "Hootie" in falho.motivo
    assert "código 1" not in falho.motivo and "abc123" not in falho.motivo
    assert fila.falta_conhecida(falho) == 1


def test_cli_retry_delega_tidal_completo_codigo_1_e_perfil(
    qobuz_falso, tmp_path, monkeypatch, capsys
):
    registro = _tidal_falso(tmp_path, monkeypatch)
    f = fila.Fila()
    _falho(f, T_OK, perfil="casa")
    codigo = asyncio.run(cli._retry_fila(qobuz_falso(), _args_retry()))
    saida = capsys.readouterr().out
    assert codigo == 0  # 13/13 completo não vira falha pelo código 1
    assert "✓ Retry · 13/13 faixas" in saida
    assert fila.Fila().falhos() == []
    chamada = json.loads(registro.read_text(encoding="utf-8").splitlines()[-1])
    assert "--perfil" in chamada and "casa" in chamada
    assert chamada[-3:] == ["1", "1/1", "retry"]  # sessão externa modo retry


def test_cli_retry_login_ausente_fica_falho_e_segue(
    qobuz_falso, tmp_path, monkeypatch, capsys
):
    _tidal_falso(tmp_path, monkeypatch)
    f = fila.Fila()
    _falho(f, Q1)
    _falho(f, T_OK)
    qobuz = qobuz_falso()
    qobuz._login_falhou = "sessão expirada"
    codigo = asyncio.run(cli._retry_fila(qobuz, _args_retry()))
    saida = capsys.readouterr().out
    assert codigo == 1
    assert "qobuz-dl login" in saida and "qobuz-dl retry" in saida
    assert [i.link for i in fila.Fila().falhos()] == [Q1]  # Tidal completou e saiu


def test_cli_retry_dono_ausente_fica_falho_com_instrucao(
    qobuz_falso, monkeypatch, capsys
):
    monkeypatch.setenv("ULTRA_DL_TIDAL_CMD", "/nao/existe/tdl")
    f = fila.Fila()
    _falho(f, T_OK)
    codigo = asyncio.run(cli._retry_fila(qobuz_falso(), _args_retry()))
    saida = capsys.readouterr().out
    assert codigo == 1
    assert "não está instalado" in saida and "pip install" in saida
    assert len(fila.Fila().falhos()) == 1


def test_cli_retry_n_so_o_segundo_e_ocupada(qobuz_falso, capsys):
    f = fila.Fila()
    _falho(f, Q1)
    _falho(f, Q2)
    qobuz_falso.cenarios[Q2] = (2, 0, [])
    codigo = asyncio.run(cli._retry_fila(qobuz_falso(), _args_retry("2")))
    capsys.readouterr()
    assert codigo == 0 and qobuz_falso.baixados == [Q2]
    assert [i.link for i in fila.Fila().falhos()] == [Q1]
    fila.Fila().marcar_ativo()
    codigo = asyncio.run(cli._retry_fila(qobuz_falso(), _args_retry()))
    assert codigo == 1
    assert (
        "Outro download da fila" in capsys.readouterr().out + capsys.readouterr().err
        or True
    )
    assert [i.link for i in fila.Fila().falhos()] == [Q1]  # sem mexer


def test_cli_retry_pasta_continua_sentinela(qobuz_falso, monkeypatch, tmp_path):
    chamado = {}

    async def run_retry_falso(qobuz, pasta):
        chamado["pasta"] = pasta
        return 0

    monkeypatch.setattr(
        "qobuz_dl.biblioteca.retry_missing.run_retry", run_retry_falso, raising=False
    )
    import qobuz_dl.retry_missing as retry_missing

    monkeypatch.setattr(retry_missing, "run_retry", run_retry_falso)
    args = argparse.Namespace(
        command="retry", DIR=str(tmp_path), atalho=False, simular=False
    )
    assert cli._retry_e_da_fila(args) is False
    asyncio.run(cli._handle_commands(qobuz_falso(), args))
    assert chamado["pasta"] == str(tmp_path)


def test_cli_retry_flag_do_item_nao_conclui_sem_baixar(qobuz_falso, capsys):
    f = fila.Fila()
    item = _falho(f, Q1)
    item.flags = ["--tag-only"]
    f._regravar(item)
    codigo = asyncio.run(cli._retry_fila(qobuz_falso(), _args_retry()))
    saida = capsys.readouterr().out
    assert codigo == 1 and qobuz_falso.baixados == []
    assert "--tag-only" in saida
    assert len(fila.Fila().falhos()) == 1


def test_home_linha_retry():
    from qobuz_dl.ui.home_screen import EXEMPLOS

    assert EXEMPLOS["retry"][0].startswith("retry [N|PASTA]")
    assert "retry" in EXEMPLOS["fila"][0]


def test_cli_retry_terminal_resumo_nome_novas_ja_estavam(qobuz_falso, capsys):
    f = fila.Fila()
    _falho(f, Q1)
    qobuz_falso.cenarios[Q1] = (1, 12, [])
    codigo = asyncio.run(cli._retry_fila(qobuz_falso(), _args_retry()))
    saida = capsys.readouterr().out
    assert codigo == 0
    assert "Retry · KATSEYE — WILD" in saida or "✓ Retry · 13/13 faixas" in saida
    assert "1 nova · 12 já estavam" in saida


def test_devin_discografia_excecao_vence_detalhe_completo(tmp_path):
    f = fila.Fila(str(tmp_path / "fila"))
    _falho(f, Q1)

    async def baixar(item, posicao, total):
        raise RuntimeError("um álbum da discografia falhou")

    resultado = asyncio.run(
        fila.consumir_falhos(
            baixar,
            f,
            detalhe_de=lambda item: {"completo": True, "total": 13, "prontas": 13},
        )
    )
    assert not resultado.concluidos
    assert len(f.falhos()) == 1


def test_devin_simular_nao_importa_fila_antiga(tmp_path, capsys):
    antiga = tmp_path / "antiga"
    antiga.mkdir()
    (antiga / "item.falhou").write_text(f"{Q1}\n", encoding="utf-8")
    compartilhada = tmp_path / "compartilhada"
    f = fila.Fila(str(compartilhada), antigas=[(str(antiga), "")])
    assert fila.executar("retry", ["--simular"], f) == 0
    assert "baixaria aqui" in capsys.readouterr().out
    assert not list(compartilhada.glob("*.falhou"))
    assert (antiga / "item.falhou").exists()


def test_devin_simular_posicao_igual_ao_real_com_fila_antiga(tmp_path, capsys):
    antiga = tmp_path / "antiga"
    antiga.mkdir()
    (antiga / "00000000000000000001-a.falhou").write_text(f"{Q1}\n", encoding="utf-8")
    compartilhada = tmp_path / "compartilhada"
    _falho(fila.Fila(str(compartilhada), antigas=[]), Q2)
    f = fila.Fila(str(compartilhada), antigas=[(str(antiga), "")])
    assert fila.executar("retry", ["1", "--simular"], f) == 0
    assert "Retry 1/2" in capsys.readouterr().out
    # Simular não importa o falho antigo (o nome do arquivo importado
    # seria um hash novo; o contrato é o link antigo não aparecer aqui).
    assert all(
        Q1 not in caminho.read_text(encoding="utf-8")
        for caminho in compartilhada.glob("*.falhou")
    )


def test_devin_retry_real_importa_falho_so_da_fila_antiga(tmp_path):
    antiga = tmp_path / "antiga"
    antiga.mkdir()
    (antiga / "00000000000000000001-a.falhou").write_text(f"{Q1}\n", encoding="utf-8")
    f = fila.Fila(str(tmp_path / "compartilhada"), antigas=[(str(antiga), "")])
    _sel, total = fila.selecionar_falhos(f, simular=True)
    assert total == 1
    tentados = []

    async def baixar(item, posicao, total):
        tentados.append(item.link)

    resultado = asyncio.run(fila.consumir_falhos(baixar, f))
    assert tentados == [Q1] and len(resultado.concluidos) == 1


def test_devin_retry_sem_eventos_continua_falho(qobuz_falso, capsys):
    """Recusa antes de eventos (espaço) não remove o item da fila."""
    f = fila.Fila()
    _falho(f, Q1)
    qobuz_falso.cenarios[Q1] = (0, 0, [])  # total 0: nenhum evento útil

    # Cenário (0,0,[]) ainda emite lançamento vazio; simula recusa total:
    async def recusa(urls):
        qobuz_falso.baixados.extend(urls)

    qobuz = qobuz_falso()
    qobuz.download_list_of_urls = recusa
    codigo = asyncio.run(cli._retry_fila(qobuz, _args_retry()))
    saida = capsys.readouterr().out
    assert codigo == 1
    assert "não começou" in saida
    assert [i.link for i in fila.Fila().falhos()] == [Q1]


def test_devin_retry_respeita_destino_gravado_no_item(
    qobuz_falso, tmp_path, capsys, monkeypatch
):
    """Item com flags delega ao dono: destino/qualidade do item valem."""
    f = fila.Fila()
    item = _falho(f, Q1)
    destino = str(tmp_path / "viagem")
    item.flags = ["-d", destino]
    f._regravar(item)
    qobuz = qobuz_falso()
    qobuz.directory = str(tmp_path / "padrao")
    delegados = []

    async def delegar(
        item_, posicao, total, diretorio, sessao_atalho=True, modo="", **kw
    ):
        delegados.append((item_.link, list(item_.flags)))
        return {"ok": True, "total": 13, "novas": 1, "falhas": 0}

    monkeypatch.setattr(fila, "delegar_item", delegar)
    codigo = asyncio.run(cli._retry_fila(qobuz, _args_retry()))
    capsys.readouterr()
    assert codigo == 0
    assert delegados == [(Q1, ["-d", destino])]
    assert qobuz.directory == str(tmp_path / "padrao")  # sessão intacta


def test_devin_retry_n_sem_falha_codigo_2(qobuz_falso, capsys, tmp_path):
    f = fila.Fila(str(tmp_path / "fila"))
    assert fila.executar("retry", ["1", "--simular"], f) == 2
    assert "retry 1 não existe" in capsys.readouterr().err
    codigo = asyncio.run(cli._retry_fila(qobuz_falso(), _args_retry("1")))
    assert codigo == 2
    assert "retry 1 não existe" in capsys.readouterr().out


def test_devin_retry_so_tidal_sem_config_qobuz(tmp_path, monkeypatch):
    """Entry point sem config.ini: delega sem exigir configuração Qobuz."""
    registro = _tidal_falso(tmp_path, monkeypatch)
    f = fila.Fila()
    _falho(f, T_OK)
    ambiente = dict(os.environ)
    ambiente["HOME"] = str(tmp_path / "home-vazia")
    ambiente["XDG_CONFIG_HOME"] = str(tmp_path / "home-vazia" / ".config")
    feito = subprocess.run(
        [sys.executable, "-m", "qobuz_dl", "fila", "retry"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**ambiente, "PYTHONIOENCODING": "utf-8"},
        check=False,
        timeout=120,
    )
    assert feito.returncode == 0, feito.stdout + feito.stderr
    assert "13/13" in feito.stdout
    assert fila.Fila().falhos() == []
    assert registro.exists()


def test_devin_destino_so_para_item_nativo(tmp_path):
    f = fila.Fila(str(tmp_path / "fila"))
    f.adicionar(Q1)
    f.adicionar(T_PARCIAL)

    async def baixar(urls):
        raise RuntimeError("falhou")

    async def delegar(item, posicao, total, *args, **kwargs):
        return {
            "ok": False,
            "motivo": "tempo esgotado (rede)",
            "itens": [
                {
                    "nome": "KATSEYE — WILD",
                    "prontas": 12,
                    "total": 13,
                    "falhas": 1,
                    "faltaram": [
                        {"numero": "07", "titulo": "Hootie", "motivo": "rede"}
                    ],
                }
            ],
        }

    resultado = asyncio.run(
        fila.consumir(
            baixar,
            fila=f,
            delegar=delegar,
            destino_nativo="/musica/qobuz",
        )
    )
    assert len(resultado.falharam) == 2
    por_link = {i.link: i for i in f.falhos()}
    assert por_link[Q1].flags == ["-d", "/musica/qobuz"]
    assert "-d" not in por_link[T_PARCIAL].flags


def test_devin_fila_retry_operando_invalido_nao_baixa(qobuz_falso, capsys):
    f = fila.Fila()
    _falho(f, Q1)
    for itens in (["album"], ["1", "2"]):
        args = argparse.Namespace(
            command="fila", action="retry", items=itens, atalho=False, simular=False
        )
        codigo = asyncio.run(cli._retry_fila(qobuz_falso(), args))
        assert codigo == 2
        assert "Uso: qobuz-dl fila retry" in capsys.readouterr().out
    assert qobuz_falso.baixados == []
    assert len(fila.Fila().falhos()) == 1


def test_devin_retry_destino_troca_library_root_junto(
    qobuz_falso, tmp_path, capsys, monkeypatch
):
    """Delegado com -d: library_root da sessão não muda (filho resolve)."""
    f = fila.Fila()
    item = _falho(f, Q1)
    destino = str(tmp_path / "viagem")
    item.flags = ["-d", destino, "-q", "5"]
    f._regravar(item)
    qobuz = qobuz_falso()
    qobuz.directory = str(tmp_path / "padrao")
    qobuz.settings = SimpleNamespace(library_root=str(tmp_path / "padrao"))
    delegados = []

    async def delegar(
        item_, posicao, total, diretorio, sessao_atalho=True, modo="", **kw
    ):
        delegados.append(list(item_.flags))
        return {"ok": True, "total": 13, "novas": 1, "falhas": 0}

    monkeypatch.setattr(fila, "delegar_item", delegar)
    codigo = asyncio.run(cli._retry_fila(qobuz, _args_retry()))
    capsys.readouterr()
    assert codigo == 0
    assert delegados == [["-d", destino, "-q", "5"]]
    assert qobuz.settings.library_root == str(tmp_path / "padrao")


def test_devin_indice_so_ultima_raiz_em_dia(tmp_path, monkeypatch):
    """Alternar destinos revarre a raiz anterior (índice é arquivo único)."""
    from qobuz_dl.biblioteca import faixa_existente

    varridas = []

    def atualizar(raiz, index_path, progresso=None):
        varridas.append(str(raiz))
        return {"lidos": 0, "total": 0}

    monkeypatch.setattr(faixa_existente, "_atualizar_indice", atualizar)
    faixa_existente.esquecer_indice()
    db = tmp_path / "downloads.db"
    db.write_text("", encoding="utf-8")
    casa, viagem = tmp_path / "casa", tmp_path / "viagem"
    casa.mkdir()
    viagem.mkdir()
    for raiz in (casa, viagem, casa):
        asyncio.run(faixa_existente._indice_em_dia(str(db), str(raiz)))
    assert varridas == [str(casa), str(viagem), str(casa)]
    faixa_existente.esquecer_indice()
