# ==============================================================================
# MÓDULO: update_cmd.py (QOBUZ-DL-ULTRA)
# DESCRIÇÃO: Comando `qobuz-dl update`: confere o PyPI e, se há versão mais
#   nova, mostra (ou roda) o comando certo para o jeito como o programa foi
#   instalado. A checagem em segundo plano (`update_check.py`) só AVISA; este
#   comando é a ação.
#
#     update            confere e, havendo versão nova, pergunta antes de rodar
#     update --check    só confere (código de saída 10 = há versão nova)
#     update -y         roda sem perguntar
#     update --json     resultado em JSON (nunca roda o pip)
#
# DECISÕES:
#   - O comando depende de COMO foi instalado (`como_instalado`): pip comum
#     roda `python -m pip install -U`; pipx roda `pipx upgrade`; código-fonte
#     (editável) e Docker só ORIENTAM (git pull / puxar a imagem); no iOS/a-Shell
#     não se abre processo (pode encerrar o app), então só mostra o comando.
#   - Nunca atualiza sem perguntar, a não ser com `-y`. Sem terminal para
#     responder (EOF), só mostra o comando.
#   - Tudo que toca o mundo (rede, pip, pergunta) entra por parâmetro para os
#     testes não precisarem de rede nem de pip.
#
# ONDE PROCURAR quando precisar mexer em algo:
#   - Como foi instalado            -> `como_instalado`
#   - Qual comando roda             -> `comando_para`
#   - Tela e códigos de saída       -> `cmd_update`
# ==============================================================================
from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable
from importlib import metadata
from typing import Any, Optional

from packaging.version import InvalidVersion, Version

from qobuz_dl import ui, update_check

CODIGO_HA_VERSAO_NOVA = 10  # só com --check


def _eh_ios() -> bool:
    """iOS / a-Shell: não se abre processo (pode encerrar o app inteiro)."""
    return (
        sys.platform in {"ios", "emscripten", "wasi"}
        or "Containers/Data/Application" in os.environ.get("HOME", "")
        or bool(os.environ.get("QOBUZ_DL_IOS_HOME"))
    )


def como_instalado(
    *,
    prefixo: Optional[str] = None,
    dockerenv: Optional[bool] = None,
    ios: Optional[bool] = None,
    direct_url: Optional[str] = "__ler__",
) -> str:
    """``"ios"``, ``"docker"``, ``"editavel"``, ``"pipx"`` ou ``"pip"``.

    Os parâmetros existem só para os testes; em uso normal tudo é detectado.
    """
    if ios if ios is not None else _eh_ios():
        return "ios"
    if dockerenv if dockerenv is not None else os.path.exists("/.dockerenv"):
        return "docker"
    if direct_url == "__ler__":
        try:
            direct_url = metadata.distribution(update_check.PACOTE).read_text(
                "direct_url.json"
            )
        except (metadata.PackageNotFoundError, OSError):
            direct_url = None
    if direct_url:
        try:
            info = json.loads(direct_url).get("dir_info", {})
        except (ValueError, AttributeError):
            info = {}
        if info.get("editable"):
            return "editavel"
    caminho = (prefixo if prefixo is not None else sys.prefix).replace("\\", "/")
    if "/pipx/venvs/" in caminho.lower():
        return "pipx"
    return "pip"


def comando_para(modo: str) -> Optional[list[str]]:
    """O comando que atualiza no ``modo`` dado; None se o jeito é só orientar."""
    if modo == "pipx":
        return ["pipx", "upgrade", update_check.PACOTE]
    if modo == "pip":
        return [sys.executable, "-m", "pip", "install", "-U", update_check.PACOTE]
    return None


def _orientacao(modo: str) -> str:
    if modo == "ios":
        return (
            f"No a-Shell, rode: {update_check.COMANDO_ATUALIZAR} "
            "(o iOS não deixa o programa abrir o pip por conta própria)."
        )
    if modo == "docker":
        return "Em Docker, baixe a imagem nova: docker compose pull && docker compose up -d"
    if modo == "editavel":
        return "Instalado a partir do código-fonte: atualize com git pull e reinstale (pip install -e .)."
    return f"Rode: {update_check.COMANDO_ATUALIZAR}"


def _mais_nova(remota: str, instalada: str) -> bool:
    try:
        return Version(remota) > Version(instalada)
    except InvalidVersion:
        return remota != instalada


def _perguntar(texto: str) -> bool:
    ui.emit_always(f"{texto} [s/N] ", end="")
    try:
        resposta = input().strip().lower()
    except EOFError:
        return False
    return resposta in ("s", "sim", "y", "yes")


def _rodar(comando: list[str]) -> int:
    try:
        return subprocess.run(
            comando,
            check=False,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        ).returncode  # noqa: S603
    except OSError as erro:
        ui.error(f"Não consegui rodar {comando[0]}: {erro}")
        return 1


def cmd_update(
    args: Any,
    *,
    instalada: Optional[str] = None,
    buscar_versao: Callable[..., str] = update_check.ultima_versao_pypi,
    modo: Optional[str] = None,
    rodar: Callable[[list[str]], int] = _rodar,
    perguntar: Callable[[str], bool] = _perguntar,
) -> int:
    """Executa ``update``; devolve o código de saída."""
    if instalada is None:
        from qobuz_dl import __version__

        instalada = __version__
    como_json = bool(getattr(args, "json", False))
    so_conferir = bool(getattr(args, "check", False))
    sim = bool(getattr(args, "yes", False))
    modo = modo or como_instalado()

    try:
        remota = buscar_versao(timeout=10.0)
    except Exception as erro:  # rede, PyPI fora do ar, JSON estranho
        if como_json:
            # Só o JSON no stdout: quem lê a saída não pode receber texto junto.
            ui.emit_json({"instalada": instalada, "erro": type(erro).__name__})
        else:
            ui.error(
                "Não consegui consultar o PyPI "
                f"({type(erro).__name__}). Confira a internet ou use --proxy."
            )
        return 1

    nova = _mais_nova(remota, instalada)
    comando = comando_para(modo)
    if como_json:
        ui.emit_json(
            {
                "instalada": instalada,
                "mais_nova": remota,
                "atualizar": nova,
                "instalacao": modo,
                "comando": " ".join(comando) if comando else None,
            }
        )
        return CODIGO_HA_VERSAO_NOVA if (nova and so_conferir) else 0

    painel = ui.Painel("ATUALIZAÇÃO")
    painel.kv("Instalada", instalada)
    painel.kv("Mais nova no PyPI", remota)
    painel.kv("Instalação", modo)
    painel.rule()
    if nova:
        painel.warn(f"Há uma versão mais nova: {remota}")
    else:
        painel.ok("Você já está na versão mais nova.")
    painel.emit()
    if not nova:
        return 0
    if so_conferir:
        ui.info(_orientacao(modo))
        return CODIGO_HA_VERSAO_NOVA
    if comando is None:
        ui.info(_orientacao(modo))
        return 0

    texto = " ".join(comando)
    if not sim and not perguntar(f"Rodar agora: {texto}?"):
        ui.info(f"Nada foi alterado. Para atualizar depois: {texto}")
        return 0
    codigo = rodar(comando)
    if codigo != 0:
        ui.error(f"A atualização falhou (código {codigo}). Comando: {texto}")
        return 1
    ui.ok("Atualizado. Abra o programa de novo para usar a versão nova.")
    return 0
