"""Contrato do Atalho iOS: tudo que volta como resultado é texto puro.

Pedido do Eduardo (2026-12-23): "Tudo o que for devolvido como
resultado pro atalho tem que vir em texto" e "Eu só não quero mudar
antes de testar, então gere testes para o atalho". Caracterização
ANTES de qualquer correção, espelho do tidal PR #147 e do
ultra-core PR #51: porta leve ``python3 -m qobuz_dl.fila ...``,
``qobuz-dl fila ...``, resumo do ``dl --atalho`` e contrato interno
da delegação (sessão externa e linha ``--atalho-json`` do dono, que
só o pai captura). Vazamento atual vira ``xfail(strict=True)``.
"""

from __future__ import annotations

import asyncio
import configparser
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from qobuz_dl import atalho, events, fila, hooks, ui
from qobuz_dl.commands import qobuz_dl_args

pytestmark = pytest.mark.unit

Q1 = "https://play.qobuz.com/album/abc123"
Q_QUERY = "https://play.qobuz.com/album/abc123?token=SEGREDO123"
T1 = "https://tidal.com/album/111"
T_QUERY = "https://tidal.com/album/111?code=SEGREDO123"
INVALIDO = "https://exemplo.com/x"
INVALIDO_QUERY = "https://exemplo.com/x?code=SEGREDO123"
SEGREDO = "SEGREDO123"
MARCADOR_FILHO = "marcador-interno-do-filho"
_CAIXA = "╭╮╰╯│├┤┬┴┼─━═║┌┐└┘"


def assert_texto_puro(
    saida: str, *, sem_url: bool = False, caixa: bool = False
) -> None:
    assert "\x1b" not in saida, f"ANSI/cor no resultado: {saida!r}"
    assert "Traceback" not in saida, f"traceback no resultado: {saida!r}"
    assert SEGREDO not in saida, f"token/query no resultado: {saida!r}"
    assert MARCADOR_FILHO not in saida, f"JSON do filho vazou: {saida!r}"
    if not caixa:
        achada = [c for c in _CAIXA if c in saida]
        assert not achada, f"caixa de terminal no resultado: {achada} em {saida!r}"
    if sem_url:
        assert "http://" not in saida and "https://" not in saida, (
            f"URL crua: {saida!r}"
        )
    for linha in saida.splitlines():
        texto = linha.strip().strip("│").strip()
        if texto.startswith(("{", "[")) and texto.endswith(("}", "]")) and ":" in texto:
            try:
                dados = json.loads(texto)
            except ValueError:
                continue
            raise AssertionError(
                f"linha JSON crua no resultado: {linha!r} -> {dados!r}"
            )


@pytest.fixture(autouse=True)
def _ambiente(monkeypatch, tmp_path):
    monkeypatch.setenv("ULTRA_DL_FILA_DIR", str(tmp_path / "fila-unica"))
    monkeypatch.setenv("QOBUZ_DL_FILA_REDE", "0")
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    for variavel in (
        "QOBUZ_DL_ATALHO",
        "ULTRA_DL_FILA_SESSAO",
        "ULTRA_DL_FILA_POSICAO",
        "ULTRA_DL_FILA_RESULTADO",
        "QOBUZ_DL_FILA_DIR",
        "TIDAL_DL_FILA_DIR",
    ):
        monkeypatch.delenv(variavel, raising=False)
    yield
    events.reiniciar()
    ui.configure(quiet=False, verbose=False, color=None)


# --- porta leve ---------------------------------------------------------------


def test_leve_adicionar_valido_texto_puro_sem_url_crua(capsys):
    assert fila.executar("adicionar", [Q_QUERY, T_QUERY]) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert saida.err == ""
    assert "[ QOBUZ · ÁLBUM ] abc123" in saida.out
    assert "[ TIDAL · ÁLBUM ] 111" in saida.out
    assert "Nenhum download rodando: inicie o Long Command." in saida.out


def test_leve_adicionar_repetido_texto(capsys):
    fila.executar("adicionar", [Q1])
    capsys.readouterr()
    assert fila.executar("adicionar", [Q1]) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "Já está na fila" in saida.out


def test_leve_adicionar_invalido_texto_codigo_2(capsys):
    assert fila.executar("adicionar", [INVALIDO]) == 2
    saida = capsys.readouterr()
    assert_texto_puro(saida.out)
    assert "Link não reconhecido" in saida.out
    assert fila.Fila().pendentes() == []


@pytest.mark.xfail(strict=True, reason="vazamento: link_curto devolve ?code=SEGREDO123")
def test_leve_adicionar_invalido_nao_vaza_query(capsys):
    fila.executar("adicionar", [INVALIDO_QUERY])
    assert_texto_puro(capsys.readouterr().out)


def test_leve_nome_valido_texto(capsys):
    assert fila.executar("nome", [Q_QUERY, T_QUERY]) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "[ QOBUZ · ÁLBUM ] abc123" in saida.out


@pytest.mark.xfail(strict=True, reason="vazamento: nome inválido devolve a query")
def test_leve_nome_invalido_nao_vaza_query(capsys):
    fila.executar("nome", [INVALIDO_QUERY])
    assert_texto_puro(capsys.readouterr().out)


def test_leve_listar_vazia_e_com_itens_texto(capsys):
    assert fila.executar("listar") == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "Fila: 0 esperando" in saida.out
    f = fila.Fila()
    f.adicionar(Q_QUERY, perfil="casa")
    f.adicionar(T_QUERY)
    item = f.reivindicar()
    assert item is not None
    f.falhar(item, "rede caiu")
    assert fila.executar("listar") == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "Esperando" in saida.out and "Falharam" in saida.out


def test_leve_repetir_limpar_remover_texto(capsys):
    f = fila.Fila()
    f.adicionar(Q_QUERY)
    f.adicionar(T_QUERY)
    item = f.reivindicar()
    assert item is not None
    f.falhar(item, "rede caiu")
    assert fila.executar("repetir") == 0
    assert_texto_puro(capsys.readouterr().out, sem_url=True)
    assert fila.executar("remover", ["1"]) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "Removido da fila:" in saida.out
    assert fila.executar("limpar", ["tudo"]) == 0
    assert_texto_puro(capsys.readouterr().out, sem_url=True)


def test_leve_uso_errado_stderr_texto_codigo_2(capsys):
    for acao, argumentos in (
        ("adicionar", []),
        ("nome", []),
        ("listar", ["extra"]),
        ("repetir", ["extra"]),
        ("limpar", ["inventado"]),
        ("remover", []),
        ("inventada", []),
    ):
        assert fila.executar(acao, argumentos) == 2, acao
        saida = capsys.readouterr()
        assert saida.out == "", acao
        assert_texto_puro(saida.err)
    assert fila.executar("remover", ["99"]) == 1
    assert_texto_puro(capsys.readouterr().out, sem_url=True)


def test_leve_main_help_sem_traceback(capsys):
    with pytest.raises(SystemExit) as ajuda:
        fila.main(["--help"])
    assert ajuda.value.code == 0
    assert_texto_puro(capsys.readouterr().out)


def test_leve_modulo_real_stdout_texto(tmp_path):
    raiz = Path(__file__).resolve().parents[2]
    ambiente = {
        **os.environ,
        "PYTHONPATH": str(raiz),
        "ULTRA_DL_FILA_DIR": str(tmp_path / "fila"),
        "QOBUZ_DL_FILA_REDE": "0",
        "NO_COLOR": "1",
        "PYTHONIOENCODING": "utf-8",
    }
    ambiente.pop("FORCE_COLOR", None)
    feito = subprocess.run(
        [sys.executable, "-m", "qobuz_dl.fila", "adicionar", Q_QUERY, T_QUERY],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=ambiente,
        check=False,
    )
    assert feito.returncode == 0
    assert_texto_puro(feito.stdout, sem_url=True)
    assert feito.stderr == ""


def test_leve_force_color_nao_colore_resultado(tmp_path):
    raiz = Path(__file__).resolve().parents[2]
    ambiente = {
        **os.environ,
        "PYTHONPATH": str(raiz),
        "ULTRA_DL_FILA_DIR": str(tmp_path / "fila"),
        "QOBUZ_DL_FILA_REDE": "0",
        "FORCE_COLOR": "1",
        "PYTHONIOENCODING": "utf-8",
    }
    ambiente.pop("NO_COLOR", None)
    feito = subprocess.run(
        [sys.executable, "-m", "qobuz_dl.fila", "adicionar", Q1],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=ambiente,
        check=False,
    )
    assert feito.returncode == 0
    assert_texto_puro(feito.stdout, sem_url=True)


# --- qobuz-dl fila (parser) ---------------------------------------------------


def test_cli_fila_parser_e_atalho_rejeitado():
    a = qobuz_dl_args().parse_args(["fila", "adicionar", Q1])
    assert (a.command, a.action) == ("fila", "adicionar")
    with pytest.raises(SystemExit):
        qobuz_dl_args().parse_args(["fila", "baixar", "--atalho"])


# --- resumo do Atalho ---------------------------------------------------------


def test_resumo_simulado_texto_puro_sem_json(capsys):
    a = asyncio.run(atalho.simular(pausa=0.001, executar=lambda comando: 0))
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "[ ÁLBUM ]" in saida.out
    assert a.resumo(ok=False)[1]  # dados do resumo clássico


def test_sessao_externa_so_json_interno():
    externo = atalho.Atalho(executar=lambda c: 0, sessao_fila=(1, 2))
    texto, dados = externo.resumo(ok=True)
    assert json.loads(texto)["programa"] == "qobuz"
    assert dados["programa"] == "qobuz"


def test_atalho_json_sozinho_nao_liga():
    args = SimpleNamespace(command="dl", atalho=False, atalho_json=True, SOURCE=[Q1])
    assert atalho.preparar(args, "0.0", {}) is None


def test_banner_titulo_texto_puro():
    a = atalho.Atalho(executar=lambda c: 0)
    a.espelhar("\x1b[31m╭─ Baixando: Disco ─╮\x1b[0m")
    titulo = a.titulo()
    assert_texto_puro(titulo)
    assert "\n" not in titulo


# --- delegação ----------------------------------------------------------------


def test_delegar_item_atalho_captura_filho(monkeypatch):
    item = fila.Item(
        nome="x.link",
        caminho="/tmp/x.link",
        link=T_QUERY,
        estado="pendente",
        programa="tidal",
    )
    monkeypatch.setattr(fila, "resolver_programa", lambda p: ["tdl-falso"])
    capturado = {}

    async def executar(comando, ambiente):
        capturado["comando"] = comando
        capturado["ambiente"] = ambiente
        return (
            0,
            "banner\n"
            + json.dumps(
                {
                    "ok": True,
                    "programa": "tidal",
                    "marcador": MARCADOR_FILHO,
                    "itens": [],
                }
            ),
            "",
        )

    dados = asyncio.run(fila.delegar_item(item, 1, 2, "/tmp/fila", executar=executar))
    assert dados["marcador"] == MARCADOR_FILHO
    assert capturado["comando"][:3] == ["tdl-falso", "dl", "--atalho"]
    assert "--atalho-json" in capturado["comando"]
    assert capturado["ambiente"]["ULTRA_DL_FILA_POSICAO"] == "1/2"


def test_delegar_item_erro_texto_sem_query(monkeypatch):
    item = fila.Item(
        nome="x.link",
        caminho="/tmp/x.link",
        link=T1,
        estado="pendente",
        programa="tidal",
    )
    monkeypatch.setattr(fila, "resolver_programa", lambda p: ["tdl-falso"])

    async def executar(comando, ambiente):
        return 3, "", "rede caiu"

    with pytest.raises(RuntimeError, match="rede caiu"):
        asyncio.run(fila.delegar_item(item, 1, 1, "/tmp/fila", executar=executar))


# --- flags de JSON junto do Atalho --------------------------------------------


@pytest.mark.xfail(
    strict=True, reason="vazamento: progress_json imprime JSON sem guarda do Atalho"
)
def test_progress_json_nao_devolve_json_no_atalho(capsys):
    from qobuz_dl.downloads.downloader import emit_progress_json

    # Contrato desejado: com o Atalho ativo, nada de JSON no resultado.
    a = atalho.Atalho(executar=lambda c: 0)
    a.iniciar()
    try:
        emit_progress_json(
            SimpleNamespace(progress_json=True), "track_done", titulo="Um"
        )
    finally:
        a.parar()
    assert_texto_puro(capsys.readouterr().out)


@pytest.mark.xfail(
    strict=True, reason="vazamento: --events - grava NDJSON no stderr do resultado"
)
def test_events_stderr_nao_devolve_ndjson_no_atalho(capsys):
    config = configparser.ConfigParser(interpolation=None)
    config.read_dict({"qobuz": {}})
    args = SimpleNamespace(command="dl", dry_run=False, events_file="-", atalho=True)
    automacao = hooks.preparar(args, config, "qobuz", "0.0", ambiente={})
    try:
        saida = capsys.readouterr()
        assert_texto_puro(saida.out)
        assert_texto_puro(saida.err)
    finally:
        if automacao is not None:
            asyncio.run(hooks.encerrar(automacao, True))


def test_events_arquivo_nao_polui_resultado(tmp_path, capsys):
    config = configparser.ConfigParser(interpolation=None)
    config.read_dict({"qobuz": {}})
    destino = tmp_path / "eventos.ndjson"
    args = SimpleNamespace(command="dl", dry_run=False, events_file=str(destino))
    automacao = hooks.preparar(args, config, "qobuz", "0.0", ambiente={})
    try:
        saida = capsys.readouterr()
        assert saida.out == "" and saida.err == ""
    finally:
        if automacao is not None:
            asyncio.run(hooks.encerrar(automacao, True))
    linhas = destino.read_text(encoding="utf-8").splitlines()
    assert linhas and all(json.loads(linha)["evento"] for linha in linhas)


def test_versao_texto_puro():
    feito = subprocess.run(
        [sys.executable, "-m", "qobuz_dl", "--version"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "NO_COLOR": "1", "PYTHONIOENCODING": "utf-8"},
        check=False,
    )
    assert feito.returncode == 0
    assert_texto_puro(feito.stdout, sem_url=True)
    assert "qobuz" in feito.stdout.lower()
