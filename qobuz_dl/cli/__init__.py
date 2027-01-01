# ==============================================================================
# MÓDULO: cli.py (QOBUZ-DL-ULTRA) -- VERSÃO COMPLETA ATUALIZADA
# LOGIN (lote 7, modelo do tidal-dl-ultra): o token mora no keyring ou em
#   credentials.json 0600 (qobuz_dl/auth.py), nunca no config.ini; segredo
#   antigo no INI migra na primeira leitura e sai do arquivo. Superfície:
#   login (OAuth; --manual/-l = token colado), logout, user e o auth
#   multifunção de sempre (account/profile/me/info).
# ==============================================================================

import argparse
import asyncio
import configparser
import contextlib
import dataclasses
import glob
import io
import json
import logging
import os
import re
import signal
import string
import sys
import tempfile
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any, Optional

import httpx
import send2trash

# keyring é extra opcional (igual ao tidal-dl-ultra): sem ele o login
# mora no credentials.json 0600, com aviso do CredentialStore.
keyring: Any = None
try:
    import keyring as _keyring

    keyring = _keyring
except ImportError:
    pass  # extra `keyring` ausente: arquivo 0600 assume

from qobuz_dl import rede, ui

# Módulos internos do ecossistema QOBUZ-DL
from qobuz_dl.api import auth as _auth
from qobuz_dl.api.bundle import Bundle
from qobuz_dl.auxiliares import fuzzy, update_check
from qobuz_dl.auxiliares.executores import perguntar_async, thread_isolada
from qobuz_dl.auxiliares.utils import checar_binarios_externos, get_config_paths
from qobuz_dl.configuracao import perfil
from qobuz_dl.configuracao.config_padroes import valor_bool, valor_texto
from qobuz_dl.configuracao.constants import DEFAULT_MULTIPLE_DISC_TRACK
from qobuz_dl.configuracao.paths import (
    DirectoryNotUsable,
    autocorrigir_container_antigo,
    corrigir_caminho_ios,
    eh_absoluto_ou_com_raiz,
    ensure_download_directory_ready,
    expandir_se_possivel,
    validar_directory,
)
from qobuz_dl.configuracao.settings import (
    QobuzDLSettings,
    _provedores_de_letra_da_config,
    resolver_formato_local_letra,
    resolver_idioma_traducao,
    resolver_lyrics_translation_layout,
    resolver_lyrics_word_sync,
    resolver_only_synced_lyrics,
)
from qobuz_dl.downloads.downloader import DEFAULT_FOLDER, DEFAULT_TRACK
from qobuz_dl.downloads.executors import rodar
from qobuz_dl.downloads.fileio import replace_atomic
from qobuz_dl.nucleo.core import QobuzDL
from qobuz_dl.ui.color import (
    ANSI_BOLD,
    AVISO_ACCENT_INVALIDO,
    GRAY,
    MUTED,
    OFF,
    RESET,
)
from qobuz_dl.ui.color import HIGHLIGHT as ACCENT

from .commands import qobuz_dl_args

logger = logging.getLogger(__name__)


def _startup_timing(stage: str, started: float | None = None) -> None:
    """Emite métricas de inicialização somente quando solicitado pelo usuário.

    Ative com QOBUZ_DL_STARTUP_TIMING=1. Não registra credenciais nem dados
    das requisições; serve para localizar gargalos sem poluir o uso normal.
    """
    if os.environ.get("QOBUZ_DL_STARTUP_TIMING", "").strip().lower() not in {
        "1",
        "true",
        "yes",
        "on",
    }:
        return
    elapsed = time.perf_counter() - started if started is not None else None
    if elapsed is None:
        logger.warning("[startup-timing] %s", stage)
    else:
        logger.warning("[startup-timing] %s: %.3fs", stage, elapsed)


_config_paths = get_config_paths()
CONFIG_DIR = _config_paths["config_dir"]
CONFIG_PATH = _config_paths["config_path"]
CONFIG_FILE = _config_paths["config_file"]
CREDENTIALS_FILE = _config_paths["credentials_file"]
QOBUZ_DB = _config_paths["qobuz_db"]
IOS_HOME = os.environ.get("QOBUZ_DL_IOS_HOME")

KEYRING_SERVICE = perfil.servico_keyring()  # um serviço por perfil de conta
_SENSITIVE_CONFIG_KEYS = {
    "auth_token",
    "email",
    "genius_token",
    "password",
    "secrets",
    "user_auth_token",
    "user_token",
    # Hooks (hooks.py): o tópico do ntfy e a URL do webhook funcionam como senha.
    "ntfy",
    "ntfy_token",
    "webhook_url",
    "webhook_secret",
    "subsonic_password",
    "plex_token",
    "jellyfin_api_key",
    # Proxy pode levar senha na URL (http://user:senha@host): não exibir.
    "proxy",
}


def _write_config_secure(config: Any, config_file: Any) -> None:
    """Grava o INI atomicamente e limita sua leitura ao usuário atual."""
    parent = os.path.dirname(os.path.abspath(config_file))
    os.makedirs(parent, mode=0o700, exist_ok=True)
    fd, temporary_path = tempfile.mkstemp(prefix=".config.", dir=parent, text=True)
    try:
        if os.name == "posix":
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as config_handle:
            config.write(config_handle)
            config_handle.flush()
            os.fsync(config_handle.fileno())
        replace_atomic(temporary_path, config_file)
        if os.name == "posix":
            os.chmod(config_file, 0o600)
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            # Limpeza best-effort: o arquivo pode já ter sumido.
            pass
        try:
            os.unlink(temporary_path)
        except FileNotFoundError:
            # Limpeza best-effort: o arquivo pode já ter sumido.
            pass
        raise


def _redacted_config(config: Any) -> str:
    """Serializa uma cópia do INI sem revelar credenciais no terminal."""
    safe = configparser.ConfigParser(interpolation=None)
    for key, value in config.defaults().items():
        safe["DEFAULT"][key] = (
            "<redacted>" if key.lower() in _SENSITIVE_CONFIG_KEYS and value else value
        )
    for section in config.sections():
        safe.add_section(section)
        for key, value in config.items(section):
            safe.set(
                section,
                key,
                "<redacted>"
                if key.lower() in _SENSITIVE_CONFIG_KEYS and value
                else value,
            )
    output = io.StringIO()
    safe.write(output)
    return output.getvalue()


# Comandos cuja saída com `--json` tem de ser só o JSON (para scripts/Atalhos).
_COMANDOS_JSON = frozenset(
    {
        "library",
        "lib",
        "stats",
        "config",
        "cfg",
        "duplicates",
        "dups",
        "doctor",
        "check",
        "update",
        "upgrade",
    }
)


def _saida_so_json(argv: list) -> bool:
    """True se `--json` foi pedido num comando de `_COMANDOS_JSON`.

    Nesse caso as mensagens de progresso (INFO) ficam em silêncio e o stdout
    leva apenas o JSON. Avisos e erros continuam saindo.
    """
    return "--json" in argv and any(a in _COMANDOS_JSON for a in argv)


def _saida_valor_unico(argv: list) -> bool:
    """True quando o stdout tem contrato de valor único (script/Atalho).

    Vale para qualquer `--json` (inclusive `inspect --json`, fora de
    `_COMANDOS_JSON`), `config path`/`config get` (um caminho/valor só),
    `--version` (uma linha só), `--sincronizar-checklist` (um JSON só,
    capturado em `main`) e o modo Atalho ligado por ambiente. Nessas
    saídas o aviso de accent inválido não entra: quem diagnostica é o
    `doctor` (WARN).
    """
    if "--json" in argv or "--version" in argv:
        return True
    if any(
        arg == "--sincronizar-checklist" or arg.startswith("--sincronizar-checklist=")
        for arg in argv
    ):
        return True
    if os.environ.get("QOBUZ_DL_ATALHO", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
        "sim",
        "s",
    }:
        return True
    for indice, arg in enumerate(argv):
        if arg in ("config", "cfg"):
            resto = [a for a in argv[indice + 1 :] if not a.startswith("-")]
            return bool(resto) and resto[0] in ("path", "get")
    return False


def _atalho_so_resumo_boot(argv: list) -> bool:
    """Atalho ligado E comando que baixa, antes do argparse.

    O gate "resultado é só o resumo" precisa valer desde a partida
    (login/indexação avisam antes do `atalho.preparar`); comando que
    não baixa (`fila listar --atalho`, `adicionar`) mantém a saída.
    Sem comando/link solto é o download padrão. `--atalho-json`
    sozinho não liga o modo.
    """
    ligado = "--atalho" in argv or os.environ.get(
        "QOBUZ_DL_ATALHO", ""
    ).strip().lower() in {"1", "true", "yes", "on", "sim", "s"}
    if not ligado:
        return False
    # Mesmo filtro leve da partida: valor de opção global
    # (`--ui compact dl`, `--perfil stats dl`) não é comando, e
    # `--simular` é só leitura (saída da simulação não é resumo).
    from qobuz_dl.auxiliares import _partida

    return _partida.comando_baixa(list(argv))


def _bootstrap_ui() -> None:
    """Configure UI system early based on command-line flags before argparse runs."""
    argv = sys.argv[1:]
    # Modo Atalho do iOS: terminal mudo e sem cores desde o primeiro texto.
    atalho = "--atalho" in argv
    so_resumo = _atalho_so_resumo_boot(argv)
    # `completion` imprime um script que o shell executa: só ele pode sair.
    so_script = "completion" in argv
    ui.configure(
        quiet="--quiet" in argv or atalho or so_script or _saida_so_json(argv),
        verbose=("--verbose" in argv or "-v" in argv),
        color=False if ("--no-color" in argv or atalho) else None,
        atalho=so_resumo,
    )
    ui.install_logging()
    # UTF-8 + VT no Windows (CMD em cp1252 não derruba acento/emoji nem
    # perde cor/OSC 8); fora do Windows só reforça UTF-8 nos fluxos.
    from qobuz_dl.auxiliares.plataforma import preparar_terminal

    preparar_terminal()
    # Accent inválido no config.ini: a cor padrão já vale desde o import de
    # color.py e nada bloqueia (login incluso); aqui só o aviso, uma vez.
    # Fora das saídas de valor único (JSON/script/Atalho/config path|get) --
    # nessas, o `doctor` mostra o mesmo problema como WARN.
    if AVISO_ACCENT_INVALIDO and not (atalho or so_script or _saida_valor_unico(argv)):
        ui.warn(AVISO_ACCENT_INVALIDO)


_bootstrap_ui()


def _store_credenciais(
    config: Any = None, section: str = "qobuz", config_file: Any = None
) -> _auth.CredentialStore:
    """O `CredentialStore` desta conta/perfil (keyring ou credentials.json).

    `disable_keyring` efetivo: QOBUZ_DL_DISABLE_KEYRING > config.ini >
    padrão da plataforma (ligado no a-Shell), igual ao tidal-dl-ultra.
    """
    caminho = (
        _auth.caminho_credentials(str(config_file)) if config_file else CREDENTIALS_FILE
    )
    return _auth.CredentialStore(
        caminho,
        use_keyring=not _auth.resolver_disable_keyring(config, section),
        keyring_module=keyring,
    )


def _separar_senha_e_token(valor_password: str) -> tuple[str, str]:
    """Compatibilidade: a separação senha/token-legado vive em auth.py."""
    return _auth.separar_senha_e_token(valor_password)


def _load_token_from_all_locations(
    config: Any, section: str = "qobuz", config_file: Any = None
) -> str:
    """Token atual: keyring/credentials.json primeiro, INI antigo depois.

    A ordem antiga (keyring > user_auth_token > user_token > auth_token >
    password-com-cara-de-token) continua valendo dentro de cada lugar; o
    INI só é lido enquanto a migração não o limpou.
    """
    creds = _store_credenciais(config, section, config_file).load()
    if creds is not None and creds.user_auth_token:
        return creds.user_auth_token
    return _auth.segredos_do_ini(config, section).token


def _salvar_login(
    config: Any,
    section: str,
    config_file: str,
    *,
    token: str = "",
    genius_token: str = "",
    auth_method: str = "",
    user_id: str = "",
    display_name: str = "",
) -> str:
    """Grava o login no store e limpa qualquer segredo do INI (em memória).

    Devolve onde gravou ("keyring" ou o caminho do credentials.json).
    Quem chama grava o config.ini depois; se essa gravação falhar, o
    login novo já está no store e o INI antigo continua no disco.
    """
    store = _store_credenciais(config, section, config_file)
    atuais = store.load() or _auth.Credentials()
    novas = dataclasses.replace(
        atuais,
        user_auth_token=token or atuais.user_auth_token,
        genius_token=genius_token or atuais.genius_token,
        password="",
        auth_method=auth_method or atuais.auth_method,
        user_id=user_id or atuais.user_id,
        display_name=display_name or atuais.display_name,
    )
    onde = store.save(novas)
    _auth.limpar_segredos_ini(config, section)
    return onde


def _logout_command(config_file: str = CONFIG_FILE) -> int:
    """`logout`: apaga o login salvo (keyring, credentials.json e INI).

    Roda sem login e mesmo com config.ini ausente/quebrado, como no
    tidal-dl-ultra. E-mail e preferências ficam para o próximo login.
    """
    config = configparser.ConfigParser(interpolation=None)
    if os.path.isfile(config_file):
        try:
            config.read(config_file, encoding="utf-8")
        except configparser.Error:
            config = configparser.ConfigParser(interpolation=None)
    section = "qobuz" if config.has_section("qobuz") else "DEFAULT"
    store = _store_credenciais(config, section, config_file)
    apagou = store.delete()
    removidas = _auth.limpar_segredos_ini(config, section)
    if removidas and os.path.isfile(config_file):
        try:
            _write_config_secure(config, config_file)
            apagou = True
        except OSError as exc:
            ui.warn(
                "O login foi apagado do cofre/credentials.json, mas não foi "
                f"possível limpar o config.ini ({type(exc).__name__}); "
                "apague as chaves de token dele à mão."
            )
            return 1
    if apagou:
        ui.ok("Token apagado.")
    else:
        ui.info("Não havia token salvo.")
    return 0


def validate_config_formats(formats_to_check: dict) -> None:
    """Validate folder_format and track_format patterns for typos and unknown placeholders."""
    VALID_KEYS = {
        "artist",
        "album",
        "album_id",
        "album_url",
        "album_title",
        "album_title_base",
        "album_artist",
        "album_genre",
        "album_composer",
        "label",
        "copyright",
        "upc",
        "barcode",
        "release_date",
        "year",
        "media_type",
        "format",
        "bit_depth",
        "sampling_rate",
        "quality_tag",
        "quality",
        "album_version",
        "version_tag",
        "disc_count",
        "track_count",
        "ExplicitFlag",
        "explicit",
        "release_type",
        "tracktitle",
        "track_title",
        "track_title_base",
        "track_id",
        "track_artist",
        "track_composer",
        "track_number",
        "isrc",
        "version",
        "disc_number",
    }

    has_errors = False

    for config_name, format_string in formats_to_check.items():
        if not format_string:
            continue

        try:
            parsed_vars = [
                tup[1]
                for tup in string.Formatter().parse(str(format_string))
                if tup[1] is not None
            ]

            for var in parsed_vars:
                base_var = var.split(":")[0].split("!")[0]

                if base_var not in VALID_KEYS:
                    ui.warn(
                        f"Aviso de Configuração: Variável desconhecida "
                        f"'{{{base_var}}}' em '{config_name}'."
                    )
                    best = fuzzy.melhor_match(base_var, VALID_KEYS, corte=0.6)
                    if best:
                        ui.detail(f"-> Você quis dizer '{{{best}}}'?")
                    ui.detail(
                        "-> Isso fará com que o padrão seja descartado "
                        "durante o download."
                    )
                    has_errors = True

        except ValueError as e:
            ui.error(f"Erro de Sintaxe em '{config_name}': {e}")
            has_errors = True

    if has_errors:
        ui.blank()
        ui.error(
            "Dica: Revise seu arquivo config.ini ou parâmetros de linha "
            "de comando antes de iniciar."
        )
        sys.exit(1)


def _titulo(texto: str, cor: str = "") -> str:
    """Título de seção do assistente: [ TEXTO ] em negrito e na cor de destaque."""
    return f"{ui.c(ANSI_BOLD)}{cor}[ {texto.upper()} ]{OFF}"


def _pick_accent_color(atual: str = "") -> str:
    """Seletor de accent do assistente (etapa 1, em assistente.py)."""
    from qobuz_dl.assistente import escolher_cor

    return escolher_cor(atual)


_UNDO_STATUS_TEXT = {
    "restored": ("restaurado", None),
    "would_restore": ("seria restaurado", None),
    "changed_since": (
        "pulado: foi alterado depois do tags (use --undo-force para restaurar)",
        "warn",
    ),
    "missing": ("pulado: o arquivo não existe mais", "warn"),
    "verify_failed": ("restaurado, mas a conferência final não bateu", "error"),
    "error": ("erro ao restaurar", "error"),
}


def _handle_tags_suggest_names(target_dir: str, settings: Any) -> int:
    """`tags --suggest-names`: só lê as tags da pasta; não consulta o Qobuz nem grava."""
    from qobuz_dl import name_suggest
    from qobuz_dl.metadata import _nomes_protegidos

    if not os.path.isdir(target_dir):
        ui.error(f"Pasta não encontrada: {target_dir}")
        return 1
    ui.step(f"Procurando artistas com vírgula no nome em {target_dir} (só leitura)...")

    def progress(done: int, total: int) -> None:
        ui.emit(f"  {done}/{total} arquivos lidos")

    scanned = name_suggest.scan_directory(target_dir, progress=progress)
    suggestions = name_suggest.suggest_from_lists(
        scanned, protected=_nomes_protegidos(settings=settings)
    )
    ap = ui.apresentacao()
    if not suggestions:
        ap.emitir(
            ap.conclusao(
                "Nenhum artista com vírgula faltando: nada para adicionar "
                "ao config.ini."
            )
        )
        return 0
    ap.emitir(
        ap.painel(
            "ARTISTAS COM VÍRGULA NO NOME",
            pares=[
                ui.Par(item["name"], f"{item['files']} faixa(s)")
                for item in suggestions
            ],
        ),
        ap.texto(
            "Eles aparecem sempre lado a lado, como se fossem um nome só. "
            "Revise e, se for o caso, adicione na seção [qobuz] do config.ini:"
        ),
        ap.pares(
            [
                ui.Par(
                    "Linha",
                    name_suggest.config_line(
                        getattr(settings, "artists_with_comma", ()) or (),
                        suggestions,
                    ),
                )
            ]
        ),
    )
    return 0


def auth_failure_hint(exc: BaseException) -> str:
    """Próxima ação para uma falha de login, de acordo com o tipo do erro.

    Rede fora do ar, token vencido/inválido, assinatura inativa e cofre de
    senhas (keyring) pedem coisas diferentes; uma frase só serviria mal a todos.
    """
    from qobuz_dl.exceptions import (
        AuthenticationError,
        InvalidAppCredentialsError,
        InvalidAppSecretError,
        NoActiveSubscriptionError,
    )

    name = type(exc).__name__.lower()
    text = str(exc).lower()
    if isinstance(exc, NoActiveSubscriptionError):
        return (
            "Sua conta não tem assinatura ativa de streaming/download: confira "
            "a assinatura no site da Qobuz."
        )
    if isinstance(exc, (InvalidAppCredentialsError, InvalidAppSecretError)):
        return (
            "O app_id/secret do Qobuz foi recusado. Atualize o programa "
            "(pip install -U qobuz-dl-ultra) ou rode: qobuz-dl -r"
        )
    if isinstance(exc, AuthenticationError) or any(
        word in text for word in ("401", "unauthorized", "invalid token", "token")
    ):
        return (
            "O token pode ter expirado ou sido revogado. Autentique novamente "
            "com 'qobuz-dl auth --oauth' ou atualize manualmente com "
            "'qobuz-dl auth -l'."
        )
    if "keyring" in name or "keyring" in text:
        return (
            "Não foi possível ler o cofre de senhas (keyring). Rode: qobuz-dl "
            "doctor; ou use disable_keyring = true no config.ini."
        )
    if (
        isinstance(exc, (ConnectionError, TimeoutError))
        or any(word in name for word in ("connect", "timeout", "network", "dns"))
        or any(
            word in text
            for word in (
                "name or service",
                "temporary failure",
                "connection",
                "timed out",
                "network",
                "nodename",
            )
        )
    ):
        return (
            "Parece problema de rede. Verifique sua conexão com a internet (ou "
            "VPN/proxy) e tente de novo."
        )
    return "Rode: qobuz-dl doctor para diagnosticar o ambiente e a configuração."


async def _choose_tags_mode(arguments: Any) -> bool:
    """Pergunta o que o `tags` deve atualizar quando o usuário não disse.

    Só em terminal interativo (stdin E stdout TTY) e sem flag de modo:
    --tags-only/--covers-only/--both, --quiet, --dry-run, --offline,
    --report, --json/--progress-json e Atalho nunca perguntam (o
    padrão tags e capas continua valendo nesses caminhos). Quem chama
    valida a pasta e faz o login ANTES de perguntar.

    Devolve False se o usuário cancelar (Ctrl+C/EOF): nada é gravado
    e o padrão NUNCA entra sem Enter -- EOF não é Enter (no a-Shell o
    prompt em thread voltava EOF e o programa seguia sozinho).
    Resposta inválida pergunta de novo, sem cair no padrão. O vigia
    de demora fica pausado durante a pergunta: nada de ``Aguardando``
    antes da resposta nem contando o tempo de pensar.
    """
    if (
        any(
            getattr(arguments, nome, False)
            for nome in (
                "tags_only",
                "covers_only",
                "both",
                "quiet",
                "dry_run",
                "offline",
                "report",
                "json",
                "progress_json",
                "atalho",
                "suggest_names",
                "undo",
                "undo_list",
            )
        )
        or getattr(ui.estado, "atalho", False)
        or getattr(ui.estado, "quiet", False)
    ):
        return True
    try:
        interactive = sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError):
        interactive = False
    if not interactive:
        return True
    from qobuz_dl.auxiliares.demora import pausar_demora

    with pausar_demora():
        ui.emit_always("")
        ui.emit_always("O que atualizar?")
        ui.emit_always("  1) tags e capas   (padrão)")
        ui.emit_always("  2) só tags        (a capa não é pesquisada nem alterada)")
        ui.emit_always(
            "  3) só capas       (nenhuma tag é regravada, só a capa e o "
            "trecho dela no COMMENT)"
        )
        while True:
            try:
                answer = (await perguntar_async("Escolha [1-3, Enter = 1]: ")).strip()
            except (EOFError, KeyboardInterrupt):
                ui.emit_always("")
                ui.warn("Operação cancelada: nada foi alterado.")
                return False
            except asyncio.CancelledError:
                ui.warn("Operação cancelada: nada foi alterado.")
                return False
            if answer in ("", "1"):
                return True
            if answer == "2":
                arguments.tags_only = True
                return True
            if answer == "3":
                arguments.covers_only = True
                return True
            ui.warn(f"Opção '{answer}' não reconhecida: escolha 1, 2 ou 3.")


def _handle_tags_report(target_dir: str, destination: str) -> int:
    """`tags --report [ARQUIVO]`: só leitura; grava um HTML/CSV com os problemas."""
    from qobuz_dl import library_report

    if not os.path.isdir(target_dir):
        ui.error(f"Pasta não encontrada: {target_dir}")
        return 1
    ui.step(f"Analisando a biblioteca em {target_dir} (só leitura)...")

    def progress(done: int, total: int) -> None:
        ui.emit(f"  {done}/{total} arquivos lidos")

    records = library_report.scan_directory(target_dir, progress=progress)
    if not records:
        ui.warn("Nenhum arquivo .flac/.mp3 encontrado na pasta.")
        return 1
    try:
        written = library_report.write_report(records, destination, target_dir)
    except OSError as exc:
        ui.error(
            f"Não foi possível gravar o relatório em '{destination}': {exc}. "
            "Escolha outro local, por exemplo: --report ~/relatorio.html"
        )
        return 1
    summary = library_report.summarize(records)
    ap = ui.apresentacao()
    ap.emitir(
        ap.resumo(
            "RELATÓRIO DA BIBLIOTECA",
            [
                ui.LinhaResumo(
                    "Faixas analisadas",
                    str(summary["total"]),
                    "arquivos .flac/.mp3 lidos na pasta",
                ),
                ui.LinhaResumo(
                    "Com problemas",
                    str(summary["with_issues"]),
                    "faixas com algum aviso do diagnóstico",
                    tom="atencao" if summary["with_issues"] else "inalterado",
                ),
                *[
                    ui.LinhaResumo(library_report.ISSUES[code][0], str(count))
                    for code, count in summary["per_issue"].most_common(5)
                ],
                ui.LinhaResumo("Relatório", str(written), "arquivo gravado"),
            ],
            conclusao="Relatório pronto.",
        )
    )
    return 0


def _handle_tags_undo(arguments: Any, base_dir: str) -> int:
    """`tags --undo [ID]` e `tags --undo-list`. Não consulta o Qobuz. Devolve o exit code."""
    from qobuz_dl.tags import tags_journal

    runs = tags_journal.list_runs(base_dir)

    if getattr(arguments, "undo_list", False):
        if not runs:
            ui.warn("Nenhuma execução do tags guardada para desfazer.")
            return 0
        ap = ui.apresentacao()
        ap.emitir(
            ap.painel(
                "EXECUÇÕES DO TAGS PARA DESFAZER",
                pares=[
                    ui.Par(
                        str(run["id"]),
                        f"modo {run['mode']}, {run['files']} arquivo(s), "
                        f"pasta {run['root']}"
                        + (
                            " (interrompida no meio da gravação)"
                            if run["pending"]
                            else ""
                        ),
                    )
                    for run in runs
                ],
            ),
            ap.comando_sugerido(
                "qobuz-dl tags --undo [ID]",
                rotulo="Para desfazer",
                sufixo="(sem ID = a mais recente)",
            ),
        )
        return 0

    run_id = getattr(arguments, "undo", None)
    dry_run = bool(getattr(arguments, "dry_run", False))
    force = bool(getattr(arguments, "undo_force", False))

    def on_file(status: str, path: str) -> None:
        text, level = _UNDO_STATUS_TEXT.get(status, (status, None))
        line = f"{os.path.basename(path)}: {text}"
        if level == "warn":
            ui.warn(line)
        elif level == "error":
            ui.error(line)
        else:
            ui.emit(f"  {line}")

    if not runs:
        ui.error("Nenhuma execução do tags guardada: não há o que desfazer.")
        return 1
    ui.step(
        "Simulando o desfazer (nada será gravado)..."
        if dry_run
        else "Desfazendo a execução do tags..."
    )
    result = tags_journal.undo_run(
        base_dir, run_id=run_id, force=force, dry_run=dry_run, on_file=on_file
    )
    if result is None:
        ui.error(
            f"Execução '{run_id}' não encontrada. Veja as disponíveis com: "
            "qobuz-dl tags --undo-list"
        )
        return 1

    ap = ui.apresentacao()
    falhas = result["errors"] + result["verify_failed"]
    ap.emitir(
        ap.resumo(
            "DESFAZER DO TAGS",
            [
                ui.LinhaResumo("Execução", str(result["run"])),
                ui.LinhaResumo(
                    "Seriam restaurados" if dry_run else "Restaurados",
                    str(result["would_restore"] if dry_run else result["restored"]),
                    "arquivos voltando ao estado anterior",
                ),
                ui.LinhaResumo(
                    "Alterados depois",
                    str(result["changed_since"]),
                    "pulados para não apagar edição mais nova",
                    tom="atencao" if result["changed_since"] else "inalterado",
                ),
                ui.LinhaResumo(
                    "Não encontrados",
                    str(result["missing"]),
                    tom="atencao" if result["missing"] else "inalterado",
                ),
                ui.LinhaResumo(
                    "Erros",
                    str(falhas),
                    tom="erro" if falhas else "inalterado",
                ),
            ],
            conclusao=(
                "Simulação do desfazer pronta (nada foi gravado)."
                if dry_run
                else "Desfazer concluído."
            ),
            status_conclusao="erro" if falhas else "alterado",
        )
    )
    return 1 if falhas else 0


_LYRICS_UNDO_STATUS_TEXT = {
    "restored": ("restaurado", None),
    "would_restore": ("seria restaurado", None),
    "changed_since": (
        "pulado: foi alterado depois do lyrics (use --undo-force para restaurar)",
        "warn",
    ),
    "missing": ("pulado: o arquivo não existe mais", "warn"),
    "verify_failed": ("restaurado, mas a conferência final não bateu", "error"),
    "error": ("erro ao restaurar", "error"),
}


def _handle_lyrics_undo(arguments: Any, base_dir: str) -> int:
    """`lyrics --undo [ID]` e `lyrics --undo-list`. Não consulta o Qobuz."""
    from qobuz_dl import lyrics_journal

    runs = lyrics_journal.list_runs(base_dir)

    if getattr(arguments, "undo_list", False):
        if not runs:
            ui.warn("Nenhuma execução do lyrics guardada para desfazer.")
            return 0
        ap = ui.apresentacao()
        ap.emitir(
            ap.painel(
                "EXECUÇÕES DO LYRICS PARA DESFAZER",
                pares=[
                    ui.Par(
                        str(run["id"]),
                        f"{run['files']} arquivo(s) de áudio + {run['lrc']} .lrc/.ttml, "
                        f"pasta {run['root']}"
                        + (
                            " (interrompida no meio da gravação)"
                            if run["pending"]
                            else ""
                        ),
                    )
                    for run in runs
                ],
            ),
            ap.comando_sugerido(
                "qobuz-dl lyrics --undo [ID]",
                rotulo="Para desfazer",
                sufixo="(sem ID = a mais recente)",
            ),
        )
        return 0

    run_id = getattr(arguments, "undo", None)
    dry_run = bool(getattr(arguments, "dry_run", False))
    force = bool(getattr(arguments, "undo_force", False))

    def on_file(status: str, path: str) -> None:
        text, level = _LYRICS_UNDO_STATUS_TEXT.get(status, (status, None))
        line = f"{os.path.basename(path)}: {text}"
        if level == "warn":
            ui.warn(line)
        elif level == "error":
            ui.error(line)
        else:
            ui.emit(f"  {line}")

    if not runs:
        ui.error("Nenhuma execução do lyrics guardada: não há o que desfazer.")
        return 1
    ui.step(
        "Simulando o desfazer (nada será gravado)..."
        if dry_run
        else "Desfazendo a execução do lyrics..."
    )
    result = lyrics_journal.undo(
        base_dir, run_id=run_id, force=force, dry_run=dry_run, on_file=on_file
    )
    if result is None:
        ui.error(
            f"Execução '{run_id}' não encontrada. Veja as disponíveis com: "
            "qobuz-dl lyrics --undo-list"
        )
        return 1

    ap = ui.apresentacao()
    falhas = result["errors"] + result["verify_failed"] + result["lrc_errors"]
    restaurados = (
        f"{result['would_restore']} áudio(s), {result['lrc_would_restore']} .lrc/.ttml"
        if dry_run
        else f"{result['restored']} áudio(s), {result['lrc_restored']} .lrc/.ttml"
    )
    ap.emitir(
        ap.resumo(
            "DESFAZER DO LYRICS",
            [
                ui.LinhaResumo("Execução", str(result["run"])),
                ui.LinhaResumo(
                    "Seriam restaurados" if dry_run else "Restaurados",
                    restaurados,
                    "arquivos voltando ao estado anterior",
                ),
                ui.LinhaResumo(
                    "Alterados depois",
                    str(result["changed_since"] + result["lrc_changed_since"]),
                    "pulados para não apagar edição mais nova",
                    tom="atencao"
                    if result["changed_since"] + result["lrc_changed_since"]
                    else "inalterado",
                ),
                ui.LinhaResumo(
                    "Não encontrados",
                    str(result["missing"] + result["lrc_missing"]),
                    tom="atencao"
                    if result["missing"] + result["lrc_missing"]
                    else "inalterado",
                ),
                ui.LinhaResumo(
                    "Erros", str(falhas), tom="erro" if falhas else "inalterado"
                ),
            ],
            conclusao=(
                "Simulação do desfazer pronta (nada foi gravado)."
                if dry_run
                else "Desfazer concluído."
            ),
            status_conclusao="erro" if falhas else "alterado",
        )
    )
    return 1 if falhas else 0


def _purge_databases(config_path: str, downloads_db: str) -> list[str]:
    """Apaga TODOS os bancos SQLite do programa (``--purge``).

    Bancos: ``qobuz_dl.db`` (IDs já baixados) e ``library.db`` (catálogo de
    favoritos/estado de download), mais os arquivos auxiliares do SQLite
    (``-journal``, ``-wal``, ``-shm``) que podem ficar ao lado deles.
    Devolve os caminhos realmente removidos.
    """
    from qobuz_dl.library_cmd import library_db_path

    removed: list[str] = []
    for db_path in (downloads_db, library_db_path(config_path)):
        for suffix in ("", "-journal", "-wal", "-shm"):
            path = db_path + suffix
            try:
                os.remove(path)
            except FileNotFoundError:
                # Limpeza best-effort: o arquivo pode já ter sumido.
                continue
            removed.append(path)
    return removed


async def _obter_oauth_validado(
    confirm: bool = False, accent: str | None = None
) -> tuple[dict[str, str], dict[str, Any]]:
    """Obtém credenciais OAuth e valida-as sem gravar a configuração."""
    from qobuz_dl.oauth import login as oauth_login
    from qobuz_dl.qopy import Client

    creds = await oauth_login(confirm=confirm, accent=accent)
    client = None
    try:
        client = await Client.create(
            email=creds.get("email", ""),
            pwd="",
            app_id=creds["app_id"],
            secrets=[creds["app_secret"]],
            user_auth_token=creds["user_auth_token"],
            force_english=True,
        )
        profile = await client.get_user_profile()
        if not isinstance(profile, dict) or not profile:
            profile = getattr(client, "user_info", {}) or {}
        if not isinstance(profile, dict) or not profile:
            raise RuntimeError("O Qobuz não retornou um perfil válido.")
        return creds, profile
    finally:
        if client is not None:
            await client.close()


async def _reset_config(config_file: str) -> int:
    """Assistente de primeira configuração em 6 etapas (assistente.py).

    Devolve 0 (salvo) ou 130 (interrompido/recusado, sem traceback).
    """
    from qobuz_dl.assistente import executar

    return await executar(config_file)


def _avisar_assistente_incompleto() -> None:
    """`login` direto com assistente pela metade: completa só o login."""
    from qobuz_dl.assistente import etapa_pendente

    if etapa_pendente(CONFIG_FILE):
        ui.warn(
            "A primeira configuração ficou incompleta; o login é só uma "
            "parte dela. Rode qobuz-dl -r para terminar as outras etapas."
        )


def _remove_leftovers(directory: str) -> None:
    """Remove temporary download files from the specified directory."""
    for pattern in [".*.tmp", "~tmp_*.tmp"]:
        search_dir = os.path.join(directory, "**", pattern)
        for i in glob.glob(search_dir, recursive=True):
            try:
                send2trash.send2trash(i)
            except Exception as e:
                logger.debug(
                    f"Falha ao mover arquivo temporário '{i}' para a lixeira: {e}"
                )


def _format_timestamp(ts: Optional[int]) -> str:
    """Convert Unix timestamp to Brazilian date format (DD/MM/YYYY HH:MM:SS)."""
    if not ts:
        return "N/A"
    try:
        return datetime.fromtimestamp(ts).strftime("%d/%m/%Y %H:%M:%S")
    except Exception:
        return str(ts)


def _formatar_valor(valor: Any) -> Any:
    """Normaliza um valor bruto da API para exibição legível."""
    if valor in (None, ""):
        return "N/A"
    if isinstance(valor, bool):
        return "Sim" if valor else "Não"
    return valor


def _imprimir_campos_extras(
    dados: dict, titulo: str, ja_mostrados: set, indent: str = " "
) -> None:
    """Imprime campos extras do JSON da API."""
    extras = {k: v for k, v in dados.items() if k not in ja_mostrados}
    if not extras:
        return
    ui.emit(f"\n {ACCENT}[{titulo}]{OFF}")
    for chave, valor in extras.items():
        if isinstance(valor, dict):
            if not valor:
                ui.emit(f"{indent}• {chave}: (vazio)")
                continue
            ui.emit(f"{indent}• {chave}:")
            for sub_chave, sub_valor in valor.items():
                ui.emit(f"{indent} - {sub_chave}: {_formatar_valor(sub_valor)}")
        elif isinstance(valor, list):
            if not valor:
                ui.emit(f"{indent}• {chave}: (vazio)")
                continue
            ui.emit(f"{indent}• {chave}:")
            for i, item in enumerate(valor):
                if isinstance(item, dict):
                    resumo = ", ".join(
                        f"{k}={_formatar_valor(v)}" for k, v in item.items()
                    )
                    ui.emit(f"{indent} [{i}] {resumo}")
                else:
                    ui.emit(f"{indent} - {_formatar_valor(item)}")
        else:
            ui.emit(f"{indent}• {chave}: {_formatar_valor(valor)}")


def _erro_nao_logado() -> None:
    """Guarda única "não logado": uma linha limpa + comando sugerido.

    Mesmo desenho do tidal: nada de traceback nem "[*] Logando..." colado.
    """
    ap = ui.apresentacao()
    ap.emitir(
        ap.conclusao("Você não está logado.", status="erro"),
        ap.comando_sugerido("qobuz-dl login", rotulo="Para entrar"),
        sempre=True,
    )


def _tem_credenciais(email: str, password: str, token: str) -> bool:
    """Há algo para tentar o login (token ou e-mail+senha)?"""
    return bool(token) or bool(email and password)


async def _oauth_auth_command(
    config_file: str, no_browser: bool = False, confirm: bool = False
) -> bool:
    """Autentica pelo OAuth oficial sem substituir o fluxo manual existente.

    As credenciais só são gravadas depois de o token ser trocado, validado e
    aceito pelo cliente atual. O par APP_ID/secret OAuth é mantido separado do
    par extraído do Web Player em ``bundle.py``.
    """
    # O OAuth pode ser o primeiro login: nesse caso ainda não existe
    # config.ini. ConfigParser.read() aceita arquivo ausente e começamos com
    # uma configuração vazia; ela só será persistida após validar o token.
    config = configparser.ConfigParser(interpolation=None)
    if os.path.isfile(config_file):
        config.read(config_file, encoding="utf-8")
    # OAuth também é o primeiro login: não exigir que o assistente antigo
    # crie um config.ini antes. Um arquivo mínimo será gravado somente depois
    # de o fluxo OAuth e a validação do cliente serem concluídos.
    if not config.has_section("qobuz"):
        config.add_section("qobuz")
    section = "qobuz"
    email = config.get(section, "email", fallback="")
    force_english = not config.getboolean(section, "native_lang", fallback=False)
    from qobuz_dl.oauth import OAuthSkipped
    from qobuz_dl.oauth import login as oauth_login

    try:
        ui.step("Iniciando autenticação OAuth oficial do Qobuz...")
        creds = await oauth_login(no_browser=no_browser, confirm=confirm)
        token = creds["user_auth_token"]
        app_id = creds["app_id"]
        app_secret = creds["app_secret"]
    except OAuthSkipped:
        ui.warn("OAuth ignorado. Nenhuma configuração foi alterada.")
        return False
    except (KeyboardInterrupt, EOFError):
        ui.warn("Autenticação cancelada. Nenhuma configuração foi alterada.")
        return False
    except Exception as exc:
        from qobuz_dl.oauth import OAuthURLError

        if isinstance(exc, OAuthURLError):
            # Mensagem própria (sem token nem código): pode ser mostrada.
            ui.error(str(exc))
        else:
            ui.error(f"Não foi possível concluir o OAuth ({type(exc).__name__}).")
            ui.detail(
                "Confira a conexão e tente novamente; em ambiente remoto, "
                "use --oauth-no-browser."
            )
        ui.warn("Nenhuma configuração foi alterada.")
        return False

    # Valida também pelo cliente usado pelo downloader. Isso evita persistir um
    # token OAuth que tenha sido emitido, mas não funcione na aplicação atual.
    from qobuz_dl.qopy import Client

    client = None
    try:
        client = await Client.create(
            email=creds.get("email") or email,
            pwd="",
            app_id=app_id,
            secrets=[app_secret],
            user_auth_token=token,
            force_english=force_english,
        )
        user_info = await client.get_user_profile()
        if not isinstance(user_info, dict) or not user_info:
            raise RuntimeError("O Qobuz não retornou um perfil válido.")
    except Exception as exc:
        ui.error(
            "O OAuth retornou credenciais, mas o Qobuz-DL-Ultra não conseguiu "
            f"validá-las ({type(exc).__name__})."
        )
        ui.detail(auth_failure_hint(exc))
        ui.warn(
            "As credenciais anteriores foram preservadas. "
            "Use 'qobuz-dl auth -l' para manter a autenticação manual."
        )
        return False
    finally:
        if client is not None:
            await client.close()

    # Só altera a configuração depois de todas as validações. O token vai
    # para o store (keyring ou credentials.json 0600), nunca para o INI;
    # se a gravação do INI falhar, o login anterior é restaurado no store.
    if section == "qobuz" and not config.has_section("qobuz"):
        config.add_section("qobuz")
    if creds.get("email"):
        config.set(section, "email", creds["email"])
    config.set(section, "app_id", app_id)
    config.set(section, "secrets", app_secret)
    config.set(section, "auth_method", "oauth")

    store = _store_credenciais(config, section, config_file)
    anteriores = store.load()
    try:
        onde = _salvar_login(
            config,
            section,
            config_file,
            token=token,
            auth_method="oauth",
            user_id=str(creds.get("user_id") or ""),
            display_name=str(creds.get("display_name") or ""),
        )
    except OSError as exc:
        ui.error("Não foi possível salvar o token OAuth.")
        ui.detail(type(exc).__name__)
        ui.warn("As credenciais anteriores foram preservadas.")
        return False
    try:
        await rodar("escrita", _write_config_secure, config, config_file)
    except OSError as exc:
        ui.error("Não foi possível salvar a configuração OAuth.")
        ui.detail(type(exc).__name__)
        try:
            if anteriores is not None:
                store.save(anteriores)
            else:
                store.delete()
        except OSError:
            pass  # desfazer em melhor esforço, sem mascarar o erro acima
        ui.warn(
            "O armazenamento seguro foi restaurado; o config.ini anterior "
            "foi preservado."
        )
        return False
    ap = ui.apresentacao()
    ap.emitir(
        ap.pares(
            [
                ui.Par(
                    "Token salvo em",
                    "keyring do sistema" if onde == "keyring" else onde,
                )
            ]
        )
    )

    display_name = (
        creds.get("display_name") or user_info.get("display_name") or "conta Qobuz"
    )
    ui.ok(f"Autenticação OAuth concluída e validada: {display_name}.")
    ui.info("APP_ID, segredo compatível e token foram salvos com segurança.")
    return True


async def _initialize_client_with_auth_recovery(
    qobuz: QobuzDL,
    config_file: str,
    email: str,
    password: str,
    app_id: str,
    secrets: list[str],
    token: str,
    force_english: bool,
) -> None:
    """Inicializa o cliente e renova credenciais apenas em rejeição explícita."""
    from qobuz_dl.exceptions import AuthenticationError

    try:
        await qobuz.initialize_client(email, password, app_id, secrets)
        return
    except AuthenticationError:
        ui.warn("O Qobuz rejeitou o token atual. É necessário autenticar novamente.")

    # A recuperação automática usa OAuth para evitar pedir ao usuário que
    # extraia novamente o token do navegador. O fluxo manual continua disponível
    # explicitamente em `auth -l` e não é alterado por esta recuperação.
    ui.step("Renovando a autenticação OAuth...")
    renewed = await _oauth_auth_command(config_file, confirm=True)

    if not renewed:
        raise AuthenticationError(
            "Não foi possível renovar as credenciais da conta Qobuz."
        )

    config = configparser.ConfigParser(interpolation=None)
    config.read(config_file, encoding="utf-8")
    section = "qobuz" if config.has_section("qobuz") else "DEFAULT"
    new_email = config.get(section, "email", fallback=email)
    creds_novas = _store_credenciais(config, section, config_file).load()
    new_password = creds_novas.password if creds_novas else ""
    new_app_id = config.get(section, "app_id", fallback=app_id)
    new_secrets = [
        value.strip()
        for value in config.get(section, "secrets", fallback="").split(",")
        if value.strip()
    ] or secrets
    new_token = _load_token_from_all_locations(config, section, config_file)
    new_force_english = not config.getboolean(
        section, "native_lang", fallback=not force_english
    )
    if not new_token:
        raise AuthenticationError("A renovação não retornou um token utilizável.")

    qobuz.settings.user_auth_token = new_token
    qobuz.force_english = new_force_english
    await qobuz.initialize_client(new_email, new_password, new_app_id, new_secrets)


async def _auth_command(
    config_file: str, update_credentials: bool = False, show_json: bool = False
) -> bool:
    """Subcomando unificado para gerenciar conta e assinatura."""
    from qobuz_dl.qopy import Client

    if not os.path.isfile(config_file):
        _erro_nao_logado()
        return False

    config = configparser.ConfigParser(interpolation=None)
    config.read(config_file, encoding="utf-8")
    section = "qobuz" if config.has_section("qobuz") else "DEFAULT"

    email = config.get(section, "email", fallback="")
    app_id = config.get(section, "app_id", fallback="")
    secrets = [s for s in config.get(section, "secrets", fallback="").split(",") if s]
    force_english = not config.getboolean(section, "native_lang", fallback=False)

    # Migra segredo antigo do INI (se houver) e lê o token do store.
    migracao = _auth.migrar_do_ini(
        config,
        section,
        _store_credenciais(config, section, config_file),
        gravar_ini=lambda cfg: _write_config_secure(cfg, config_file),
        config_file=config_file,
    )
    if migracao.erro:
        ui.warn(f"Aviso: {migracao.erro}")
    token = migracao.credenciais.user_auth_token

    if not update_credentials and not token:
        _erro_nao_logado()
        return False

    if update_credentials:
        ap = ui.apresentacao()
        ap.emitir(
            ap.painel(
                "ATUALIZAÇÃO DE CREDENCIAIS",
                pares=[ui.Par("E-mail atual", email or "não informado")],
            )
        )
        ui.emit(ui.colorir_rotulo("E-mail novo (Enter mantém o atual):"))
        try:
            new_email = (await perguntar_async("- ")).strip()
        except (EOFError, KeyboardInterrupt):
            ui.warn("Atualização cancelada. Nada foi alterado.")
            return False
        if new_email:
            email = new_email
            config.set(section, "email", email)

        ui.emit(
            ui.colorir_rotulo("Token de autenticação do navegador:") + " cole abaixo"
        )
        try:
            new_token = (await perguntar_async("- ")).strip()
        except (EOFError, KeyboardInterrupt):
            ui.warn("Atualização cancelada. Nada foi alterado.")
            return False

        if not new_token:
            ui.warn("Token vazio. Operação cancelada.")
            return False

        token = new_token
        update_credentials = True
        if config.get(section, "auth_method", fallback="").strip().lower() == "oauth":
            try:
                ui.info(
                    "Atualizando o par de credenciais do Web Player "
                    "para o token manual..."
                )
                bundle = await Bundle.create()
                app_id = str(bundle.get_app_id()).strip()
                secrets = [secret for secret in bundle.get_secrets().values() if secret]
                if not app_id or not secrets:
                    raise RuntimeError("O bundle não retornou credenciais utilizáveis.")
                config.set(section, "app_id", app_id)
                config.set(section, "secrets", ",".join(secrets))
                config.set(section, "auth_method", "web_player")
            except Exception as exc:
                ui.error("Não foi possível preparar as credenciais do Web Player.")
                ui.detail(type(exc).__name__)
                return False
    else:
        ui.step("Consultando dados da conta e assinatura no Qobuz...")

    try:
        client = await Client.create(
            email=email,
            pwd="",
            app_id=app_id,
            secrets=secrets,
            user_auth_token=token,
            force_english=force_english,
        )
    except Exception as e:
        ui.error(f"Falha ao autenticar com a API ({type(e).__name__}).")
        ui.detail(auth_failure_hint(e))
        if update_credentials:
            ui.error("As alterações NÃO foram salvas.")
        return False

    user_info: dict | None = None
    sub_info: dict | None = None

    try:
        try:
            user_info = await client.get_user_profile()
            sub_info = client.check_subscription()
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 401:
                ui.error("Token de autenticação inválido, expirado ou revogado.")
                ap = ui.apresentacao()
                ap.emitir(
                    ap.comando_sugerido(
                        "qobuz-dl auth -l", rotulo="Para informar um novo token"
                    ),
                    sempre=True,
                )
            else:
                ui.error(
                    "Falha ao consultar o perfil no Qobuz "
                    f"(HTTP {exc.response.status_code})."
                )
                ui.detail(auth_failure_hint(exc))
            if update_credentials:
                ui.error("As alterações NÃO foram salvas.")
            return False
        except Exception as exc:
            ui.error(f"Falha ao consultar o perfil no Qobuz ({type(exc).__name__}).")
            ui.detail(auth_failure_hint(exc))
            if update_credentials:
                ui.error("As alterações NÃO foram salvas.")
            return False

        if user_info is None or sub_info is None:
            ui.error(
                "A consulta não retornou os dados necessários da conta e da assinatura."
            )
            return False

        if update_credentials and token:
            config.set(section, "email", email)
            if (
                config.get(section, "auth_method", fallback="").strip().lower()
                != "oauth"
            ):
                config.set(section, "auth_method", "web_player")
            onde = ""  # sobrescrito abaixo; o except OSError já sai com return
            try:
                onde = _salvar_login(
                    config,
                    section,
                    config_file,
                    token=token,
                    auth_method=config.get(section, "auth_method", fallback=""),
                )
            except OSError:
                ui.error("Não foi possível salvar o token.")
                ui.error("As alterações NÃO foram salvas.")
                return False
            try:
                await rodar("escrita", _write_config_secure, config, config_file)
            except OSError:
                ui.error("Não foi possível gravar o arquivo de configuração.")
                ui.warn(
                    "O token foi atualizado no "
                    + ("keyring." if onde == "keyring" else "credentials.json.")
                )
                return False
            ui.ok("Credenciais atualizadas e configuração salva!")

        if show_json:
            ui.emit_always(json.dumps(user_info, indent=2, ensure_ascii=False))
            return sub_info.get("is_active", False)

        sf = user_info.get("store_features") or {}
        cred = user_info.get("credential") or {}
        last_update = user_info.get("last_update") or {}
        ativa = bool(sub_info.get("is_active"))

        def format_date_br(d_str: Any) -> str:
            if not d_str:
                return "N/A"
            try:
                return datetime.strptime(str(d_str)[:10], "%Y-%m-%d").strftime(
                    "%d/%m/%Y"
                )
            except Exception:
                return str(d_str)

        def sim_nao(valor: Any) -> str:
            return "disponível" if valor else "indisponível"

        nome_completo = (
            f"{user_info.get('firstname', '')} {user_info.get('lastname', '')}"
        ).strip() or "N/A"
        ap = ui.apresentacao()
        blocos = [
            ap.painel(
                "CONTA E ASSINATURA",
                pares=[
                    ui.Par("Nome completo", nome_completo),
                    ui.Par(
                        "Nome de exibição", str(user_info.get("display_name", "N/A"))
                    ),
                    ui.Par("E-mail", str(user_info.get("email", "N/A"))),
                    ui.Par("Login", str(user_info.get("login", "N/A"))),
                    ui.Par(
                        "ID do usuário",
                        f"{user_info.get('id', 'N/A')} "
                        f"(público: {user_info.get('publicId', 'N/A')})",
                    ),
                    ui.Par(
                        "País / zona",
                        f"{user_info.get('country', 'N/A')} / "
                        f"{user_info.get('zone', 'N/A')}",
                    ),
                    ui.Par(
                        "Loja / idioma",
                        f"{user_info.get('store', 'N/A')} "
                        f"({user_info.get('language_code', 'N/A')})",
                    ),
                    ui.Par(
                        "Nascimento / idade",
                        f"{format_date_br(user_info.get('birthdate'))} "
                        f"({user_info.get('age', 'N/A')} anos, "
                        f"{user_info.get('genre', 'N/A')})",
                    ),
                    ui.Par(
                        "Conta criada em",
                        format_date_br(user_info.get("creation_date")),
                    ),
                ],
            ),
            ap.painel(
                "ASSINATURA",
                pares=[
                    ui.Par(
                        "Status",
                        str(sub_info.get("status") or "N/A"),
                        tom="alterado" if ativa else "erro",
                    ),
                    ui.Par("Plano / oferta", str(sub_info.get("offer", "N/A"))),
                    ui.Par(
                        "Periodicidade",
                        str(sub_info.get("periodicity", "N/A")).capitalize(),
                    ),
                    ui.Par("Início", str(sub_info.get("start_date") or "N/A")),
                    ui.Par("Término", str(sub_info.get("end_date") or "N/A")),
                    ui.Par(
                        "Cancelamento",
                        "sim (cancelada pelo usuário)"
                        if sub_info.get("is_canceled")
                        else "não",
                    ),
                    ui.Par(
                        "Vagas família",
                        f"{sub_info.get('household_size_max')} membro(s)",
                    ),
                ],
            ),
            ap.painel(
                "CREDENCIAL E RECURSOS",
                pares=[
                    ui.Par(
                        "Tipo de membro", str(cred.get("description", "Membro Qobuz"))
                    ),
                    ui.Par("Streaming", sim_nao(sf.get("streaming"))),
                    ui.Par("Letras", sim_nao(sf.get("lyrics"))),
                    ui.Par("Importação de músicas", sim_nao(sf.get("music_import"))),
                    ui.Par(
                        "Rádio / Club / Q",
                        sim_nao(sf.get("radio") or sf.get("club")),
                    ),
                ],
            ),
        ]
        if last_update:
            blocos.append(
                ap.painel(
                    "ÚLTIMAS ATUALIZAÇÕES",
                    pares=[
                        ui.Par(
                            "Playlists", _format_timestamp(last_update.get("playlist"))
                        ),
                        ui.Par(
                            "Álbuns favoritos",
                            _format_timestamp(last_update.get("favorite_album")),
                        ),
                        ui.Par(
                            "Faixas favoritas",
                            _format_timestamp(last_update.get("favorite_track")),
                        ),
                        ui.Par(
                            "Artistas favoritos",
                            _format_timestamp(last_update.get("favorite_artist")),
                        ),
                        ui.Par(
                            "Compras na loja",
                            _format_timestamp(last_update.get("purchase")),
                        ),
                    ],
                )
            )
        ap.emitir(*blocos)

        if not ativa:
            ap.emitir(
                ap.conclusao(
                    "Assinatura inativa"
                    + (
                        f" (expirou em {sub_info.get('end_date')})"
                        if sub_info.get("end_date")
                        else ""
                    )
                    + ". Para baixar faixas completas em alta resolução, "
                    "é preciso uma conta ativa.",
                    status="erro",
                )
            )
            if not update_credentials:
                try:
                    trocar = (
                        (
                            await perguntar_async(
                                "Atualizar e-mail e token agora? [s/N]: "
                            )
                        )
                        .strip()
                        .lower()
                    )
                except (EOFError, KeyboardInterrupt):
                    trocar = ""
                if trocar in ("s", "sim", "y", "yes"):
                    await client.close()
                    return await _auth_command(
                        config_file, update_credentials=True, show_json=show_json
                    )

        return sub_info.get("is_active", False)
    finally:
        await client.close()


async def _garantir_assinatura_ativa(qobuz: QobuzDL) -> bool:
    """Bloqueia a execução até ter uma conta com assinatura ativa."""
    sub_info = qobuz.client.check_subscription()

    while not sub_info.get("is_active"):
        ap = ui.apresentacao()
        ap.emitir(
            ap.conclusao("Conta sem assinatura ativa no Qobuz.", status="erro"),
            ap.painel(
                "ASSINATURA",
                pares=[
                    ui.Par("Status", str(sub_info.get("status") or "N/A"), tom="erro"),
                    ui.Par("Plano", str(sub_info.get("offer", "N/A"))),
                    ui.Par(
                        "Periodicidade",
                        str(sub_info.get("periodicity", "N/A")).capitalize(),
                    ),
                    ui.Par(
                        "Validade / término", str(sub_info.get("end_date") or "N/A")
                    ),
                    ui.Par(
                        "Cancelamento",
                        "sim (cancelada)" if sub_info.get("is_canceled") else "não",
                    ),
                ],
            ),
            ap.texto(
                "Sem uma assinatura ativa, a API do Qobuz não permite baixar "
                "faixas completas. Informe o e-mail e o token de uma conta "
                "com assinatura ativa para continuar."
            ),
        )
        try:
            resp = (
                (
                    await perguntar_async(
                        "Atualizar e-mail/token agora? [Enter = atualizar, cancelar = sair]: "
                    )
                )
                .strip()
                .lower()
            )
        except (EOFError, KeyboardInterrupt):
            resp = "cancelar"
        if resp in ("cancelar", "cancel", "sair", "n", "nao", "não"):
            ap.emitir(
                ap.conclusao(
                    "Operação cancelada. Nenhum download roda sem assinatura ativa.",
                    status="erro",
                ),
                ap.comando_sugerido("qobuz-dl auth", rotulo="Para ver a conta"),
                sempre=True,
            )
            return False

        await _auth_command(CONFIG_FILE, update_credentials=True)

        config = configparser.ConfigParser(interpolation=None)
        config.read(CONFIG_FILE, encoding="utf-8")
        section = "qobuz" if config.has_section("qobuz") else "DEFAULT"
        new_email = config.get(section, "email", fallback="")
        new_token = _load_token_from_all_locations(config, section, CONFIG_FILE)

        app_id = config.get(section, "app_id", fallback="")
        secrets = [
            s for s in config.get(section, "secrets", fallback="").split(",") if s
        ]

        try:
            await qobuz.initialize_client(new_email, new_token, app_id, secrets)
            sub_info = qobuz.client.check_subscription()
        except Exception as e:
            ui.error(f"Falha ao validar a nova conta ({type(e).__name__}).")
            sub_info = {
                "is_active": False,
                "status": "erro de autenticação",
                "offer": "N/A",
                "periodicity": "N/A",
                "end_date": None,
                "is_canceled": False,
            }

    return True


def _eh_fila_baixar(arguments: Any) -> bool:
    """`qobuz-dl fila baixar`: ação da fila que entra na conta."""
    return (
        getattr(arguments, "command", None) == "fila"
        and getattr(arguments, "action", None) == "baixar"
    )


def _eh_fila_retry(arguments: Any) -> bool:
    """`qobuz-dl fila retry`: baixa só o que faltou/falhou na fila."""
    return (
        getattr(arguments, "command", None) == "fila"
        and getattr(arguments, "action", None) == "retry"
    )


def _retry_e_da_fila(arguments: Any) -> bool:
    """`retry` é da fila única ou da sentinela dos álbuns?

    Da fila: `fila retry`, `retry N`, `retry --atalho/--simular` e
    `retry` sem pasta com falho na fila. Da sentinela: `retry PASTA`
    e `retry` sem falho (comportamento antigo preservado)."""
    if _eh_fila_retry(arguments):
        return True
    if getattr(arguments, "command", None) != "retry":
        return False
    alvo = getattr(arguments, "DIR", None)
    if alvo and str(alvo).isdigit():
        return True
    if alvo:
        return False
    if getattr(arguments, "atalho", False) or getattr(arguments, "simular", False):
        return True
    try:
        from qobuz_dl import fila as _fila

        _sel, total = _fila.selecionar_falhos(_fila.Fila(), simular=True)
        return total > 0
    except Exception:
        return False


def _retry_somente(arguments: Any) -> int | None:
    """N do `retry N`/`fila retry N`, ou None (todas as falhas)."""
    if _eh_fila_retry(arguments):
        itens = [str(i) for i in getattr(arguments, "items", []) or []]
        return int(itens[0]) if itens and itens[0].isdigit() else None
    alvo = getattr(arguments, "DIR", None)
    return int(alvo) if alvo and str(alvo).isdigit() else None


def _apos_download(arguments: Any, pasta: str) -> None:
    """``--abrir-pasta``/``--notificar`` (opt-in) ao fim do ``dl``.

    Notificação também liga com ``notificar = true`` no config.ini.
    Falha de qualquer um dos dois nunca muda o resultado do download.
    """
    from qobuz_dl.auxiliares import plataforma as _plat

    if getattr(arguments, "abrir_pasta", False):
        if not _plat.abrir_pasta(pasta):
            ui.warn("Não consegui abrir a pasta neste sistema; ela é: " + str(pasta))
    quer_notificar = bool(getattr(arguments, "notificar", False))
    if not quer_notificar:
        try:
            cfg = configparser.ConfigParser(interpolation=None)
            cfg.read(CONFIG_FILE, encoding="utf-8")
            secao = "qobuz" if cfg.has_section("qobuz") else "DEFAULT"
            quer_notificar = cfg.getboolean(secao, "notificar", fallback=False)
        except Exception:
            quer_notificar = False
    if quer_notificar:
        _plat.notificar(
            "qobuz-dl-ultra",
            "Download concluído.",
            habilitado=True,
        )


def _limpar_lixeira_gatilho(arguments: Any) -> None:
    """Limpeza automática da lixeira no início de dl/fila/retry/delegado.

    ``--dry-run``/``--simular`` nunca apaga; ``--quiet``/``--json``/
    ``--atalho``/``progress_json`` não recebem linha humana solta.
    Nunca derruba o comando (o módulo coleta os erros).
    """
    if _eh_fila_retry(arguments):
        itens = [str(i) for i in getattr(arguments, "items", []) or []]
        if len(itens) > 1 or (itens and not itens[0].isdigit()):
            return  # uso inválido: erro de uso não apaga lixeira
    try:
        from qobuz_dl.auxiliares.lixeira import limpar_automatico

        dry = bool(
            getattr(arguments, "dry_run", False) or getattr(arguments, "simular", False)
        )
        progress_json = bool(getattr(arguments, "progress_json", False))
        if not progress_json:
            try:
                cfg = configparser.ConfigParser(interpolation=None)
                cfg.read(CONFIG_FILE, encoding="utf-8")
                secao = "qobuz" if cfg.has_section("qobuz") else "DEFAULT"
                progress_json = cfg.getboolean(secao, "progress_json", fallback=False)
            except Exception:
                progress_json = False
        silencioso = bool(
            dry
            or progress_json
            or getattr(arguments, "quiet", False)
            or getattr(arguments, "json", False)
            or getattr(arguments, "atalho", False)
            or _atalho_pedido(sys.argv[1:])
        )
        limpar_automatico(CONFIG_FILE, dry_run=dry, silencioso=silencioso)
    except Exception:
        pass


async def _handle_commands(qobuz: QobuzDL, arguments: Any) -> None:
    """Roteia argumentos para o comando apropriado.

    Os handlers de SIGINT/SIGTERM valem só durante o comando: ao sair
    (sucesso, recusa de assinatura, erro ou SystemExit) os anteriores
    voltam — inclusive ``SIG_DFL``. Sem isso o handler daqui vazava
    para o resto do processo (outro comando no mesmo processo, teste,
    uso como biblioteca) apontando para a pasta deste comando. Fora da
    thread principal instalar sinal é no-op, como no SIGTERM de antes.
    """

    def sigint_handler(_sig: Any, _frame: Any) -> None:
        ui.error("Download interrompido manualmente pelo usuário.")
        ui.warn("Arquivos parciais foram enviados para a lixeira.")
        try:
            _remove_leftovers(qobuz.directory)
        except Exception as e:
            logger.debug(f"Falha ao limpar arquivos parciais no CTRL+C: {e}")
        sys.exit(130)  # Ctrl+C = 130 nos dois programas

    def sigterm_handler(_sig: Any, _frame: Any) -> None:
        # SIGTERM (systemd/NAS/Termux fechando): mesma limpeza do Ctrl+C,
        # código 143 (128+15), sem download órfão nem parcial esquecido.
        ui.error("Download encerrado (SIGTERM).")
        try:
            _remove_leftovers(qobuz.directory)
        except Exception as e:
            logger.debug(f"Falha ao limpar arquivos parciais no SIGTERM: {e}")
        sys.exit(143)

    instalados: dict[Any, tuple[Any, Any]] = {}
    for numero, handler in (
        (signal.SIGINT, sigint_handler),
        (signal.SIGTERM, sigterm_handler),
    ):
        with contextlib.suppress(OSError, ValueError, AttributeError):
            instalados[numero] = (signal.signal(numero, handler), handler)
    try:
        await _rotear_comandos(qobuz, arguments)
    finally:
        for numero, (anterior, handler) in instalados.items():
            with contextlib.suppress(OSError, ValueError, AttributeError):
                # Só restaura se o handler atual ainda é o daqui: quem
                # instalou outro durante o comando não é atropelado.
                if signal.getsignal(numero) is handler and anterior is not None:
                    signal.signal(numero, anterior)


async def _rotear_comandos(qobuz: QobuzDL, arguments: Any) -> None:
    DOWNLOAD_COMMANDS = {
        "dl",
        "lucky",
        "search",
        "interactive",
        "i",
        "fun",
        "sync-playlist",
        "sp",
        "import-playlist",
        "ip",
        "sync-favorites",
        "sf",
        "retry",
    }

    if (
        (
            arguments.command in DOWNLOAD_COMMANDS
            or arguments.command is None
            or _eh_fila_baixar(arguments)
        )
        and not _retry_e_da_fila(arguments)
        and not _fila_so_delegados(arguments)
    ):
        if not await _garantir_assinatura_ativa(qobuz):
            # Sessão delegada da fila: recusar a troca de credenciais não
            # é sucesso — sem código != 0 o consumidor apagaria o pedido.
            if os.environ.get("ULTRA_DL_FILA_SESSAO", "").strip() == "1":
                sys.exit(1)
            return

    try:
        if (
            arguments.command in ("dl", "retry")
            or _eh_fila_baixar(arguments)
            or _eh_fila_retry(arguments)
        ):
            _limpar_lixeira_gatilho(arguments)
        if arguments.command == "dl":
            await _baixar_fontes(qobuz, arguments.SOURCE, arguments)
            _apos_download(arguments, qobuz.directory)
        elif _eh_fila_retry(arguments) or (
            arguments.command == "retry" and _retry_e_da_fila(arguments)
        ):
            itens_retry = [str(i) for i in getattr(arguments, "items", []) or []]
            if _eh_fila_retry(arguments) and (
                len(itens_retry) > 1 or (itens_retry and not itens_retry[0].isdigit())
            ):
                ui.warn("Uso: qobuz-dl fila retry [N] [--atalho] [--simular]")
                sys.exit(2)
            codigo_retry = await _retry_fila(qobuz, arguments)
            if codigo_retry:
                sys.exit(codigo_retry)
        elif _eh_fila_baixar(arguments):
            from qobuz_dl import fila as _fila

            # Links dados depois de `baixar` vão antes da fila (como `dl LINK @fila`).
            resultado = await _baixar_fontes(
                qobuz,
                [*getattr(arguments, "items", []), _fila.TOKEN],
                arguments,
            )
            if resultado is None:
                # Fila ocupada por outro download (o aviso já foi mostrado): nada
                # foi baixado, e um script não pode tomar isso por sucesso.
                sys.exit(1)
            if resultado.falharam:
                ui.warn(
                    f"{len(resultado.falharam)} link(s) não baixaram; "
                    "veja com: qobuz-dl fila listar (e baixe o que faltou com: qobuz-dl retry)."
                )
                sys.exit(1)
        elif arguments.command in ("sync-playlist", "sp"):
            from qobuz_dl.playlist_links import playlist_root
            from qobuz_dl.sync_playlist import sync_playlist

            await sync_playlist(
                qobuz,
                arguments.URL,
                playlist_root(qobuz.directory),
                auto_confirm=arguments.yes,
            )
        elif arguments.command == "retry":
            from qobuz_dl.retry_missing import run_retry

            retry_root = getattr(arguments, "DIR", None) or qobuz.directory
            rc = await run_retry(qobuz, retry_root)
            if rc:
                sys.exit(rc)
        elif arguments.command in ("sync-favorites", "sf"):
            from qobuz_dl.library_cmd import cmd_sync_favorites

            rc = await cmd_sync_favorites(arguments, qobuz)
            if rc:
                sys.exit(rc)
        elif arguments.command in ("artists", "artist-review"):
            from qobuz_dl.artist_review import cmd_artist_review

            rc = await cmd_artist_review(arguments, qobuz)
            if rc:
                sys.exit(rc)
        elif arguments.command == "lucky":
            query = " ".join(arguments.QUERY)
            qobuz.lucky_type = arguments.type
            qobuz.lucky_limit = arguments.number
            await qobuz.lucky_mode(query)
        elif arguments.command in ("import-playlist", "ip"):
            await qobuz.import_playlist_from_url_or_file(
                source=arguments.SOURCE,
                name=str(getattr(arguments, "name", "") or ""),
                auto=getattr(arguments, "auto", False),
                dry_run=getattr(arguments, "dry_run", False),
                source_credentials_file=CONFIG_FILE,
            )
        elif arguments.command == "export-playlist":
            from qobuz_dl.playlist_manifest import export_qobuz_playlist

            try:
                payload = await export_qobuz_playlist(
                    qobuz.client,
                    arguments.URL,
                    arguments.output,
                    force=arguments.force,
                )
            except (ValueError, OSError) as exc:
                ui.error(str(exc))
                sys.exit(1)
            else:
                ui.ok(
                    f"Manifesto salvo: {len(payload['tracks'])} faixas de "
                    f"'{payload['name']}'."
                )
        else:
            if hasattr(arguments, "limit"):
                qobuz.interactive_limit = arguments.limit
            await qobuz.interactive()
    except KeyboardInterrupt:
        # O downloader marca a pasta como [INCOMPLETE] antes de propagar a
        # interrupção. Repassar o sinal permite que main() devolva o código
        # 130 sem usar os._exit(), preservando o fechamento dos clientes HTTP.
        raise
    finally:
        if not getattr(qobuz, "_fila_sem_mexer", False):
            _remove_leftovers(qobuz.directory)


_LOGO_FONT = {
    "A": ["01110", "10001", "11111", "10001", "10001"],
    "B": ["11110", "10001", "11110", "10001", "11110"],
    "D": ["11110", "10001", "10001", "10001", "11110"],
    "L": ["10000", "10000", "10000", "10000", "11111"],
    "O": ["01110", "10001", "10001", "10001", "01110"],
    "Q": ["01110", "10001", "10101", "10011", "01111"],
    "R": ["11110", "10001", "11110", "10100", "10010"],
    "T": ["11111", "00100", "00100", "00100", "00100"],
    "U": ["10001", "10001", "10001", "10001", "01110"],
    "Z": ["11111", "00010", "00100", "01000", "11111"],
    "-": ["00000", "00000", "11111", "00000", "00000"],
}
_LOGO_BLOCK = "\u2588"


def _render_logo_word(word: str) -> list[str]:
    letters = list(word)
    rows = ["" for _ in range(5)]
    for i, ch in enumerate(letters):
        glyph = _LOGO_FONT[ch]
        for r in range(5):
            rows[r] += "".join(_LOGO_BLOCK if px == "1" else " " for px in glyph[r])
            if i != len(letters) - 1:
                rows[r] += " "
    return rows


def _print_logo(cols: int) -> None:
    line1 = _render_logo_word("QOBUZ-DL")
    line2 = _render_logo_word("ULTRA")
    art_width = len(line1[0])
    if cols >= art_width + 5:
        pad1 = " " * max((cols - art_width) // 2, 0)
        pad2 = " " * max((cols - len(line2[0])) // 2, 0)
        for row in line1:
            ui.emit_always(f"{ACCENT}{pad1}{row}{OFF}")
        for row in line2:
            ui.emit_always(f"{ACCENT}{pad2}{row}{OFF}")
    else:
        line_short = _render_logo_word("QDL")
        pad_short = " " * max((cols - len(line_short[0])) // 2, 0)
        for row in line_short:
            ui.emit_always(f"{ACCENT}{pad_short}{row}{OFF}")


def _extract_subcommands(
    parser: argparse.ArgumentParser,
) -> list[tuple[str, str | None, str | None]]:
    subparsers_action = None
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            subparsers_action = action
            break
    if subparsers_action is None:
        return []
    result = []
    for choice_action in subparsers_action._choices_actions:
        primary = choice_action.dest
        subparser = subparsers_action.choices[primary]
        aliases = [
            name
            for name, sp in subparsers_action.choices.items()
            if sp is subparser and name != primary
        ]
        alias_str = ", ".join(aliases) if aliases else None
        result.append((primary, alias_str, choice_action.help))
    return result


def _extract_global_flags(parser: argparse.ArgumentParser) -> Any:
    result = []
    for action in parser._actions:
        if isinstance(action, (argparse._HelpAction, argparse._SubParsersAction)):
            continue
        flag_str = ", ".join(action.option_strings)
        if action.nargs == "?" and action.metavar:
            flag_str += f" [{action.metavar}]"
        elif action.nargs != 0 and action.metavar:
            flag_str += f" {action.metavar}"
        result.append((flag_str, action.dest, action.help))
    return result


_COMMAND_DESCRIPTIONS_PT = {
    "auth": "Mostra conta, assinatura e limites; --oauth entra pelo navegador.",
    "logout": "Apaga o login salvo neste aparelho, sem apagar preferências.",
    "dl": "Baixa por URL do Qobuz ou arquivo de URLs (@fila baixa a fila).",
    "search": "Busca interativa: procura e escolhe o que baixar na hora.",
    "lucky": "Baixa os primeiros resultados de uma busca, sem passar URL.",
    "sync-favorites": "Sincroniza os favoritos com o catálogo local e baixa o que falta.",
    "retry": "Baixa de novo só o que faltou/falhou; sem falho, álbuns baixados.",
    "sync-playlist": "Sincroniza uma pasta com uma playlist: baixa o que falta, remove o que saiu.",
    "import-playlist": "Importa playlist por link público ou arquivo e baixa as faixas.",
    "export-playlist": "Exporta uma playlist do Qobuz em manifesto JSON, sem baixar áudio.",
    "tidal-login": "Autoriza leitura de playlists TIDAL (OAuth PKCE, só leitura).",
    "tidal-logout": "Remove as credenciais TIDAL de leitura deste perfil.",
    "scan": "Casa uma pasta de música com o catálogo local; funciona offline.",
    "library": "Consulta e mantém o catálogo local (status, missing, review...).",
    "doctor": "Diagnostica instalação e biblioteca (--fix corrige o seguro).",
    "stats": "Estatísticas da biblioteca e dos downloads já feitos.",
    "lyrics": "Injeta letras e traduções que faltam nos arquivos de uma pasta.",
    "inspect": "Mostra dados, tags, capa, letra e autenticidade de uma faixa.",
    "tags": "Corrige tags e capa dos arquivos de uma pasta; letras intactas.",
    "duplicates": "Acha faixas repetidas e diz qual cópia fica; só lista por padrão.",
    "cleanup": "Limpa temporários abandonados e pastas vazias; simula por padrão.",
    "organize": "Reaplica os formatos de pasta/faixa aos arquivos, sem rede.",
    "config": "Mostra e altera o config.ini sem editor; credenciais ocultas.",
    "fila": "Fila única Qobuz + Tidal do Atalho: adicionar, listar, baixar...",
    "adicionar": "Coloca links Qobuz/Tidal na fila única, confirmando o nome.",
    "completion": "Imprime o script de autocompletar do shell (bash, zsh, fish...).",
    "hooks": "Exemplos de hooks por shell; dados em variáveis QOBUZ_DL_*.",
    "update": "Confere o PyPI e atualiza pelo jeito certo da instalação.",
    "artists": "Revisa artistas seguidos em ordem alfabética ou por sorteio.",
    "sync-db": "Restaura no banco os IDs das faixas que já estão na pasta.",
    "watch": "Observa a pasta e injeta letras em arquivos novos.",
}

_FLAG_DESCRIPTIONS_PT = {
    "reset": "cria/reseta o arquivo de configuração",
    "purge": "apaga o banco de downloads já feitos",
    "sync_db": "restaura no banco os IDs das faixas que já estão na pasta",
    "find_duplicates": "acha duplicatas por impressão digital de áudio (Chromaprint)",
    "watch": "observa a pasta e injeta letras em arquivos novos",
    "show_config": "mostra a configuração atual",
}


def _start_update_probe(timeout: float = 1.2) -> Callable[[], Any]:
    """Começa a consultar o PyPI em segundo plano; devolve `esperar()`.

    A consulta roda enquanto a tela inicial é montada, então quase não soma
    tempo. `esperar()` devolve a versão nova (texto) ou None -- sem rede,
    timeout, checagem desligada ou já atualizado, a tela sai igual a antes.
    """
    if update_check.desativada():
        return lambda: None
    achado: list = []

    def _consultar() -> None:
        try:
            achado.append(update_check.nova_versao_disponivel(timeout=timeout))
        except Exception as e:
            logger.debug("Checagem de atualização falhou: %s: %s", type(e).__name__, e)

    worker = thread_isolada(_consultar, daemon=True)
    worker.start()

    def _esperar() -> Any:
        worker.join(timeout + 0.3)
        return achado[0] if achado else None

    return _esperar


def _session_lines() -> list[tuple[str, str, bool]]:
    """``(rótulo, valor, ok)`` da sessão -- só arquivos locais, sem segredo.

    Mesmo painel Sessão do tidal (Login/Qualidade/Pasta/Baixados).
    """
    rows: list[tuple[str, str, bool]] = []
    cfg = configparser.ConfigParser(interpolation=None)
    try:
        cfg.read(CONFIG_FILE, encoding="utf-8")
    except (OSError, configparser.Error):
        pass  # home nunca quebra por config ilegível: sessão sai com padrões
    secao = "qobuz" if cfg.has_section("qobuz") else "DEFAULT"
    tem_login = bool(
        cfg.get(secao, "email", fallback="").strip()
        or cfg.get(secao, "user_auth_token", fallback="").strip()
        or cfg.get(secao, "auth_token", fallback="").strip()
    )
    rows.append(("Login", "logado" if tem_login else "não logado", tem_login))
    qualidade = (
        cfg.get(secao, "quality", fallback="")
        or cfg.get(secao, "default_quality", fallback="")
        or "27"
    ).strip()
    rotulos = {
        "5": "MP3 320 kbps",
        "6": "FLAC 16-bit/44,1 kHz",
        "7": "FLAC 24-bit até 96 kHz",
        "27": "FLAC 24-bit acima de 96 kHz",
    }
    rows.append(("Qualidade", f"{qualidade} = {rotulos.get(qualidade, '?')}", True))
    pasta = (
        cfg.get(secao, "directory", fallback="")
        or cfg.get(secao, "default_folder", fallback="")
        or "Qobuz Downloads"
    )
    rows.append(("Pasta", pasta, True))
    total = 0
    try:
        from qobuz_dl.db import get_stats

        total = int(get_stats(QOBUZ_DB).get("total") or 0)
    except Exception:
        total = 0
    rows.append(("Baixados", f"{total} registro(s)" if total else "nada ainda", True))
    return rows


def _print_welcome_screen() -> None:
    from qobuz_dl import __version__
    from qobuz_dl.home_screen import render_aviso_update, render_home

    esperar_update = _start_update_probe()
    cols = ui.width()
    ui.emit_always("")
    _print_logo(cols)
    version_line = f"qobuz-dl v{__version__}"
    nova_versao = esperar_update()
    aviso = ""
    if nova_versao:
        negrito_aviso = ui.c(ANSI_BOLD)
        aviso = "\n" + render_aviso_update(
            __version__,
            nova_versao,
            largura=cols,
            cor=bool(negrito_aviso),
            destaque=ACCENT,
            mudo=MUTED,
            reset=RESET,
            negrito=negrito_aviso,
            comando=update_check.COMANDO_ATUALIZAR,
        )
    # Versão em cinza, centrada logo abaixo do logo (mesmo desenho do
    # tidal-dl-ultra: logo em bloco no accent, versão cinza em seguida,
    # respiro e então Uso/início rápido/comandos). Sem cor/TTY
    # (NO_COLOR, pipe), GRAY/RESET nascem vazios e sai texto puro.
    pad_versao = " " * max((cols - len(version_line)) // 2, 0)
    ui.emit_always(f"{pad_versao}{GRAY}{version_line}{RESET}{aviso}")
    # A linha "Uso:" vem do render_home do núcleo (não duplicar aqui).
    ui.emit_always("")
    parser = qobuz_dl_args()

    comandos = []
    sub_action = next(
        (a for a in parser._actions if isinstance(a, argparse._SubParsersAction)),
        None,
    )
    for name, aliases, help_text in _extract_subcommands(parser):
        usage = None
        if sub_action is not None:
            raw = getattr(sub_action.choices.get(name), "usage", None) or ""
            usage = raw.replace("qobuz-dl ", "", 1) or None
        comandos.append(
            {
                "nome": name,
                "aliases": aliases,
                "desc": _COMMAND_DESCRIPTIONS_PT.get(name, help_text or ""),
                "uso": usage,
            }
        )

    # Mesma ordem de comandos do tidal (conta, baixar, manutenção...).
    _ordem = [
        "auth",
        "logout",
        "dl",
        "search",
        "lucky",
        "sync-favorites",
        "retry",
        "sync-playlist",
        "import-playlist",
        "export-playlist",
        "tidal-login",
        "tidal-logout",
        "scan",
        "library",
        "doctor",
        "stats",
        "lyrics",
        "inspect",
        "tags",
        "duplicates",
        "cleanup",
        "organize",
        "config",
        "fila",
        "adicionar",
        "completion",
        "hooks",
        "update",
        "artists",
        "sync-db",
        "watch",
    ]
    comandos.sort(key=lambda c: _ordem.index(c["nome"]) if c["nome"] in _ordem else 99)

    flags = []
    for flag_str, dest, help_text in _extract_global_flags(parser):
        flags.append((flag_str, _FLAG_DESCRIPTIONS_PT.get(dest, help_text or "")))

    negrito = ui.c(ANSI_BOLD)
    ui.emit_always(
        render_home(
            comandos,
            flags,
            largura=cols,
            cor=bool(negrito),
            destaque=ACCENT,
            mudo=MUTED,
            reset=RESET,
            negrito=negrito,
        )
    )
    # Sessão: mesmo painel do tidal (neutro; só o rótulo antes do ":"
    # leva accent, valor na cor padrão).
    caixa = min(max(cols, 24), 110)
    margem = " " * ((cols - caixa) // 2) if cols > caixa else ""
    linhas = [
        f"{ACCENT}{label}:{RESET} {value}" if ACCENT else f"{label}: {value}"
        for label, value, _ok in _session_lines()
    ]
    painel = ui.padrao.caixa("Sessão", linhas, largura_exata=caixa, neutro=True)
    ui.emit_always("")
    ui.emit_always("\n".join(margem + linha for linha in painel))
    ui.emit_always("")


def _print_command_help(argv: list) -> bool:
    """`qobuz-dl <comando> -h` em painéis. False se não achou o comando (usa o argparse).

    A tela é montada por `ColoredArgumentParser.print_help` a partir do parser
    real, então um comando ou flag novo aparece sozinho.
    """
    parser = qobuz_dl_args()
    sub_action = next(
        (a for a in parser._actions if isinstance(a, argparse._SubParsersAction)),
        None,
    )
    command = next((a for a in argv if not a.startswith("-")), None)
    if sub_action is None or command not in sub_action.choices:
        return False
    ui.emit_always("")
    sub_action.choices[command].print_help()
    ui.emit_always("")
    return True


def _pede_reset(argv: list) -> bool:
    """True se a linha de comando pede para recriar o config.ini.

    Vale a flag antiga (`-r`, `--reset`) e o subcomando novo (`config reset`,
    ou `cfg reset`). Se o arquivo não existe, o assistente de primeira
    execução já é o reset: por isso `_initial_checks` não o roda duas vezes.
    """
    if "-r" in argv or "--reset" in argv:
        return True
    palavras = [a for a in argv if not a.startswith("-")]
    return any(
        palavras[i] in ("config", "cfg") and palavras[i + 1] == "reset"
        for i in range(len(palavras) - 1)
    )


def _fila_so_delegados(arguments: Any) -> bool:
    """True se `fila baixar`/`dl @fila` não precisa da sessão Qobuz atual.

    Só itens delegados (Tidal ou Qobuz de outro perfil) na fila e nas
    fontes iniciais: sem login/assinatura do perfil em vigor, o Tidal
    ainda recebe os itens dele. Item nativo que chegar durante a rodada
    falha sozinho e a fila segue p/ os delegados.
    """
    comando = getattr(arguments, "command", None)
    if _retry_e_da_fila(arguments):
        # Retry só tenta os falhos selecionados: pendente Qobuz na fila
        # não exige login p/ retry de item do Tidal (e sem falho, o
        # texto `Nenhuma falha para repetir.` não pede login).
        from qobuz_dl import fila as _fila_retry

        try:
            selecionados, _total = _fila_retry.selecionar_falhos(
                _fila_retry.Fila(), _retry_somente(arguments), simular=True
            )
        except Exception:
            return False
        perfil_atual_retry = _fila_retry.perfil_ambiente("qobuz")
        return all(
            item.dono != "qobuz" or item.perfil != perfil_atual_retry
            for _pos, item in selecionados
        )
    if _eh_fila_baixar(arguments):
        iniciais = list(getattr(arguments, "items", []) or [])
    elif comando == "dl":
        fontes = list(getattr(arguments, "SOURCE", []) or [])
        if "@fila" not in fontes:
            return False
        iniciais = [f for f in fontes if f != "@fila"]
    else:
        return False
    from qobuz_dl import fila as _fila

    for fonte in iniciais:
        chave = _fila.chave_geral(str(fonte))
        if chave is None or chave[0] == "qobuz":
            return False  # lista.txt/link Qobuz: baixador nativo
    try:
        fila_atual = _fila.Fila()
        itens = fila_atual.pendentes() + fila_atual.em_andamento()
    except Exception:  # fila ilegível: caminho normal decide
        return False
    perfil_atual = _fila.perfil_ambiente("qobuz")
    return all(item.dono != "qobuz" or item.perfil != perfil_atual for item in itens)


def _coletor_terminal(modo: Any) -> Any:
    """Coletor de eventos p/ detalhe no terminal (sem banner).

    No modo Atalho quem coleta é o próprio Atalho; no terminal, um
    Atalho sem `progress` assinado nos eventos dá o mesmo detalhe
    (nome/novas/já estavam/faltaram) p/ resumo e parcial gravado."""
    if modo is not None:
        return modo, (lambda: None)
    from qobuz_dl import atalho as _atalho
    from qobuz_dl import events as _events

    coletor = _atalho.Atalho(executar=lambda _comando: 0, modo_retry=True, banner=False)
    _events.assinar(coletor.ao_evento)
    return coletor, (lambda: _events.desassinar(coletor.ao_evento))


async def _retry_fila(qobuz: Any, arguments: Any) -> int:
    """`qobuz-dl retry`/`fila retry`: baixa só o que faltou/falhou.

    Mesma fila única do `udl retry`: só `.falhou`, ordem original, um
    por vez, nativo/delegado com perfil do item; pendentes intocados.
    Sem falha: texto `Nenhuma falha para repetir.` e código 0. Outro
    consumidor ativo avisa sem mexer. Resumo texto puro (Atalho pelo
    atalho.py; terminal aqui), nome/novas/já estavam."""
    import time as _time

    from qobuz_dl import atalho as _atalho
    from qobuz_dl import fila as _fila

    fila_obj = _fila.Fila()
    modo = _atalho.ativo()
    if _eh_fila_retry(arguments):
        itens_retry = [str(i) for i in getattr(arguments, "items", []) or []]
        if len(itens_retry) > 1 or (itens_retry and not itens_retry[0].isdigit()):
            qobuz._fila_sem_mexer = True
            if modo is not None:
                modo.sem_resumo = True
            ui.emitir_resultado_atalho(
                "Uso: qobuz-dl fila retry [N] [--atalho] [--simular]"
            )
            return 2
    somente = _retry_somente(arguments)
    _selecionados, total_falhos = _fila.selecionar_falhos(
        fila_obj, somente, simular=True
    )
    if not total_falhos:
        qobuz._fila_sem_mexer = True  # não limpar temporários de outro download
        if modo is not None:
            modo.sem_resumo = True
        if somente is not None:
            ui.emitir_resultado_atalho(
                f"retry {somente} não existe: a fila tem 0 falha(s) "
                "(use qobuz-dl retry para todas)"
            )
            return 2
        ui.emitir_resultado_atalho(_fila.SEM_FALHA)
        return 0
    coletor, fechar = _coletor_terminal(modo)
    detalhes: dict[int, dict] = {}
    duracoes: dict[int, float] = {}
    perfil_ativo = _fila.perfil_ambiente("qobuz")

    async def baixar_item(item: Any, posicao: int, total: int) -> None:
        comeco = _time.monotonic()
        nome_conhecido = fila_obj.nome_do_item(item)
        flags_item = list(item.flags)
        bloqueada = _fila.flag_que_nao_baixa(flags_item)
        if bloqueada:
            raise RuntimeError(
                f"flag {bloqueada} do item não baixa: remova a flag e rode `qobuz-dl retry` de novo"
            )
        dados: dict[str, Any] = {}
        motivo = ""
        try:
            if item.dono == "qobuz" and item.perfil == perfil_ativo and not flags_item:
                # Com flags guardadas quem baixa é o dono (delegado,
                # mesmo perfil): a sessão nativa não reaplica
                # qualidade/pasta/opções do item.
                login_falhou = str(getattr(qobuz, "_login_falhou", "") or "")
                if login_falhou:
                    raise RuntimeError(
                        f"login expirado/ausente no Qobuz ({login_falhou}): "
                        "rode `qobuz-dl login` e depois `qobuz-dl retry`"
                    )
                await qobuz.download_list_of_urls([item.link])
                detalhe_nativo = coletor.detalhe_link()
                if not (
                    detalhe_nativo.get("total")
                    or detalhe_nativo.get("prontas")
                    or detalhe_nativo.get("falhas")
                ):
                    # Recusa antes de qualquer evento (ex.: espaço
                    # insuficiente): não baixou, continua falho.
                    raise RuntimeError(
                        "o download não começou (espaço insuficiente ou "
                        "recusa do Qobuz): libere espaço e rode "
                        "`qobuz-dl retry` de novo"
                    )
            else:
                # Delegado sempre em sessão externa do Atalho: captura o
                # JSON interno (parcial mesmo com código 1) e o banner
                # do dono sai `Retry i/N · nome`. Mesmo perfil delegado
                # só pelas flags herda o destino da sessão se o item não
                # pediu pasta própria.
                extras_retry: list[str] = []
                destino_sessao = str(getattr(qobuz, "directory", "") or "")
                if (
                    item.dono == "qobuz"
                    and item.perfil == perfil_ativo
                    and destino_sessao
                    and not _fila.tem_destino_guardado(flags_item)
                ):
                    extras_retry = ["-d", destino_sessao]
                anel_base, anel_escala = coletor.base_anel_atual()
                dados = await _fila.delegar_item(
                    item,
                    posicao,
                    total,
                    fila_obj.dir,
                    sessao_atalho=True,
                    dono_banner=modo is not None,
                    modo=_fila.MODO_RETRY,
                    extra_flags=extras_retry,
                    anel_base=anel_base,
                    anel_escala=anel_escala,
                    token_ativo=fila_obj.token_ativo,
                    executados=(1, 1) if somente is not None else (posicao, total),
                )
                detalhe_dono = _fila.detalhe_do_json(dados)
                if not detalhe_dono["completo"]:
                    motivo = _fila._motivo_dos_dados(dados, item.dono)
                    if motivo:
                        raise RuntimeError(motivo)
        except BaseException as exc:
            motivo = motivo or str(exc)
            detalhe = _fila.detalhe_do_json(dados) if dados else coletor.detalhe_link()
            if detalhe:
                fila_obj.guardar_detalhe(item, detalhe)
                detalhes[id(item)] = detalhe
            registro = _fila.ItemResultado(
                link=item.link,
                programa=item.dono,
                nome=str(detalhe.get("nome") or "") or nome_conhecido,
                ok=False,
                motivo=motivo,
                dados=dados,
                detalhe=detalhe,
            )
            coletor.finalizar_item(registro)
            duracoes[id(item)] = _time.monotonic() - comeco
            raise
        detalhe = _fila.detalhe_do_json(dados) if dados else coletor.detalhe_link()
        if detalhe:
            fila_obj.guardar_detalhe(item, detalhe)
            detalhes[id(item)] = detalhe
        registro = _fila.ItemResultado(
            link=item.link,
            programa=item.dono,
            nome=str(detalhe.get("nome") or "") or nome_conhecido,
            ok=True,
            motivo="",
            dados=dados,
            detalhe=detalhe,
        )
        coletor.finalizar_item(registro)
        duracoes[id(item)] = _time.monotonic() - comeco

    def ao_link(item: Any, posicao: int, total: int) -> None:
        # Cache vazio + link sem trecho legível (entrou por outra porta):
        # pergunta ao dono com prazo curto e grava em `nomes.json`, p/ o
        # banner/resumo mostrarem `Artista — Título`, não só a posição.
        nome = fila_obj.nome_do_item(item, rede=True)
        falta = _fila.falta_conhecida(item)
        coletor.definir_item(
            item, posicao, total, total - posicao, retry=True, nome=nome, falta=falta
        )
        if modo is None:
            titulo = _fila.titulo_retry(posicao, total, nome)
            fila_obj.gravar_andamento(
                titulo,
                _fila.titulo_falta(falta) if falta else nome,
                modo=_fila.MODO_RETRY,
                programa=item.dono,
                posicao=f"{posicao}/{total}",
            )
            ui.info(titulo)
            if falta:
                ui.info(_fila.titulo_falta(falta))

    try:
        resultado = await _fila.consumir_falhos(
            baixar_item,
            fila_obj,
            somente=somente,
            ao_link=ao_link,
            problemas=coletor.problemas,
            detalhe_de=lambda item: detalhes.get(id(item), {}),
        )
    except _fila.FilaOcupada as exc:
        fechar()
        qobuz._fila_sem_mexer = True
        if modo is not None:
            modo.sem_resumo = True
            ui.emitir_resultado_atalho(str(exc))
        else:
            ui.warn(str(exc))
        return 1
    except ValueError as exc:
        fechar()
        qobuz._fila_sem_mexer = True
        if modo is not None:
            modo.sem_resumo = True
            ui.emitir_resultado_atalho(str(exc))
        else:
            ui.warn(str(exc))
        return 2
    except BaseException:
        fechar()
        raise
    fechar()
    if modo is None:
        ui.info(_fila.resumo_retry_texto(resultado, fila_obj, detalhes, duracoes))
    return resultado.codigo


async def _baixar_fontes(qobuz: Any, fontes: list[str], arguments: Any = None) -> Any:
    """`dl`: baixa as URLs. `@fila` também esvazia a fila única compartilhada
    (`python3 -m qobuz_dl.fila adicionar LINK`, Qobuz e Tidal), um link por
    vez: Qobuz nativo, Tidal delegado ao dono, na ordem global.

    Devolve o `fila.Resultado` quando a fila foi consumida (None nos demais
    casos, inclusive quando a fila está ocupada por outro download); o
    `fila baixar` usa isso para o código de saída.
    """
    from qobuz_dl import atalho as _atalho
    from qobuz_dl import fila as _fila

    if _fila.TOKEN not in fontes:
        await qobuz.download_list_of_urls(fontes)
        return None
    modo = _atalho.ativo()
    coletor, fechar = _coletor_terminal(modo)
    restricoes = [
        flag
        for flag, ativo in (
            ("--dry-run", getattr(arguments, "dry_run", False)),
            ("--tag-only", getattr(arguments, "tag_only", False)),
        )
        if ativo
    ]
    try:
        resultado = await _fila.consumir(
            qobuz.download_list_of_urls,
            [f for f in fontes if f != _fila.TOKEN],
            ao_link=coletor.definir_link if modo else None,
            problemas=coletor.problemas,
            ao_falhar=coletor.registrar_link_falho if modo else None,
            sessao_atalho=modo is not None,
            ao_item=coletor.definir_item,
            ao_item_fim=coletor.finalizar_item,
            restricoes=restricoes,
            detalhe_de=lambda _item: coletor.detalhe_link(),
            flags_falha=[f for f in restricoes if f != "--dry-run"],
            destino_nativo=str(getattr(qobuz, "directory", "") or ""),
        )
    except _fila.FilaOcupada as exc:
        fechar()
        qobuz._fila_sem_mexer = True
        if modo is not None:
            modo.sem_resumo = True
            ui.emitir_resultado_atalho(str(exc))
        else:
            ui.warn(str(exc))
        return None
    except BaseException:
        fechar()
        raise
    fechar()
    if modo is None and resultado.itens:
        # Terminal: resumo final único, com o programa em cada item (no
        # Atalho quem resume é o atalho.py, em texto puro).
        linhas = [f"Fila: {resultado.links} link(s) processado(s)"]
        for registro in resultado.itens:
            marca = "⚠" if not registro.ok else "✓"
            nome_reg = registro.nome or str((registro.detalhe or {}).get("nome") or "")
            linhas.append(
                f"{marca} [{registro.programa.upper() or 'LINK'}] "
                f"{_fila.rotulo_com_nome(registro.link, nome_reg)}"
            )
            if not registro.ok and registro.motivo:
                linhas.append(f"  motivo: {registro.motivo}")
        if resultado.falharam:
            linhas.append("rode `qobuz-dl retry` para baixar o que faltou.")
        ui.info("\n".join(linhas))
    return resultado


def _aplicar_atalhos(arguments: Any) -> None:
    """Converte os subcomandos novos nas flags que o resto do fluxo já entende.

    `config reset` -> `--reset`; `sync-db [PASTA]` -> `--sync-db [PASTA]`;
    `watch [PASTA]` -> `--watch [PASTA]`. As flags antigas continuam valendo.
    """
    comando = getattr(arguments, "command", None)
    pasta = getattr(arguments, "DIR", None) or "DEFAULT"
    if comando in ("config", "cfg") and getattr(arguments, "action", "") == "reset":
        arguments.reset = True
    elif comando == "sync-db":
        arguments.sync_db = pasta
    elif comando == "watch":
        arguments.watch = pasta


async def _confirmar_reset() -> bool:
    """Pergunta antes de sobrescrever o config.ini (usado só por `config reset`)."""
    ui.emit_always(
        "Isto reabre o assistente de configuração (os valores atuais "
        "viram o padrão de cada pergunta).\nContinuar? [s/N] ",
        end="",
    )
    try:
        resposta = (await perguntar_async()).strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    return resposta in ("s", "sim", "y", "yes")


def _avisar_pasta_padrao(pasta: str) -> None:
    """Diz de onde veio a pasta quando o comando não recebeu nenhuma."""
    ui.step(f"Nenhuma pasta informada: usando a pasta padrão do config.ini ({pasta})")


def _avisa_pasta_padrao(args: Any) -> bool:
    """Só avisa a pasta padrão quando a saída não é JSON e o modo usa a pasta."""
    return not (getattr(args, "json", False) or getattr(args, "historico", False))


def _pasta_da_biblioteca(argumento: Any, padrao: str, *, avisar: bool = False) -> str:
    """Pasta pedida no comando ou, sem ela, a do config.ini.

    A pasta padrão passa pelo mesmo resolvedor do `tags` (inclusive a regra do
    sandbox do iOS/a-Shell), para que `duplicates` e `cleanup` achem a mesma pasta
    que ele. Um caminho digitado no comando é só normalizado, nunca remapeado
    (pastas externas, como Arquivos/iCloud, continuam onde estão).
    Com ``avisar``, diz de onde veio a pasta quando nenhuma foi informada.
    """
    if argumento:
        from qobuz_dl.paths import resolve_library_directory

        return resolve_library_directory(argumento)

    from qobuz_dl.retro_tags import resolve_library_dir

    pasta = resolve_library_dir(padrao)
    if avisar:
        _avisar_pasta_padrao(pasta)
    return pasta


# Comandos que funcionam sem config.ini nem login: não devem abrir o assistente
# de primeira execução (que pede e-mail e token). O `doctor` até avisa que o
# arquivo não existe; `config` só lê/edita (o `reset` é tratado à parte).
_COMANDOS_SEM_ASSISTENTE = frozenset(
    {
        "stats",
        "library",
        "lib",
        "doctor",
        "check",
        "config",
        "cfg",
        "duplicates",
        "dups",
        "cleanup",
        "clean",
        "inspect",
        "update",
        "upgrade",
        "completion",
        "logout",
    }
)


def _dispensa_assistente(argv: list) -> bool:
    """True se esta linha de comando não precisa do assistente de 1ª execução.

    Vale para a ajuda (`-h/--help`) e para os comandos locais de
    `_COMANDOS_SEM_ASSISTENTE`. `config reset` e `-r` nunca dispensam: eles
    é que recriam o arquivo.
    """
    if _pede_reset(argv):
        return False
    if any(a in ("-h", "--help") for a in argv):
        return True
    comando = _find_command(argv)
    # O primeiro login OAuth não pode disparar o assistente legado, que pede
    # e-mail/token do Web Player. A configuração mínima é criada após validar
    # as credenciais OAuth, dentro de _oauth_auth_command.
    comandos_auth = {"auth", "login", "user", "account", "profile", "me", "info"}
    oauth_solicitado = "--oauth" in argv or "--oauth-no-browser" in argv
    # `login` sem --manual/-l é OAuth direto (como no tidal-dl-ultra).
    login_oauth = comando == "login" and not (
        "--manual" in argv or "--login" in argv or "-l" in argv
    )
    if comando in comandos_auth and (oauth_solicitado or login_oauth):
        return True
    # `adicionar` (top-level) é o `fila adicionar`: só grava na fila.
    if comando in ("adicionar", "add"):
        return True
    # `fila` só lê e grava a pasta da fila; `fila baixar`/`fila retry`
    # entram na conta só p/ item nativo selecionado.
    if comando == "fila":
        if "--simular" in argv:
            return True
        if "baixar" not in argv and "retry" not in argv:
            return True
        if "retry" in argv:
            try:
                args = qobuz_dl_args().parse_args(argv)
                return _fila_so_delegados(args)
            except SystemExit:
                return True  # uso errado sai 2 sem assistente
            except Exception:
                return False
        return False
    if comando == "retry":
        if "--simular" in argv:
            return True
        try:
            args = qobuz_dl_args().parse_args(argv)
        except SystemExit:
            return True
        except Exception:
            return False
        # Retry da fila sem item nativo (ou sem falho) não abre assistente;
        # sentinela e retry nativo seguem o fluxo normal.
        return _retry_e_da_fila(args) and _fila_so_delegados(args)
    # `tags --offline` só normaliza o que já está nos arquivos (igual ao
    # tidal): sem rede e sem login, não abre o assistente.
    if comando == "tags" and "--offline" in argv:
        return True
    return comando in _COMANDOS_SEM_ASSISTENTE


def _barrar_assistente_no_atalho(argv: list | None = None) -> None:
    """No Atalho, assistente pendente não abre prompt oculto.

    O Long Command não mostra perguntas nem recebe respostas: em vez
    de esperar input invisível, o resultado é a instrução de concluir
    a primeira configuração no terminal uma vez -- no MESMO perfil
    selecionado (`--perfil`/ambiente), senão configura o padrão e o
    download continua bloqueado.
    """
    if ui.estado.atalho:
        perfil = os.environ.get("QOBUZ_DL_PROFILE", "").strip()
        tokens = list(sys.argv[1:] if argv is None else argv)
        for indice, token in enumerate(tokens):
            if token in ("--perfil", "--profile") and indice + 1 < len(tokens):
                perfil = tokens[indice + 1]
            elif token.startswith(("--perfil=", "--profile=")):
                perfil = token.split("=", 1)[1]
        comando = "qobuz-dl"
        if perfil and re.fullmatch(r"[\w.-]+", perfil, flags=re.UNICODE):
            comando = f"qobuz-dl --perfil {perfil}"
        ui.emitir_resultado_atalho(
            "Primeira configuração pendente: abra o a-Shell e rode "
            f"{comando} uma vez para configurar e entrar na conta; "
            "depois o Atalho baixa normalmente."
        )
        sys.exit(1)


async def _initial_checks() -> None:
    argv = sys.argv[1:]
    # Erro de uso (comando/flag desconhecidos, argumento faltando) sai com
    # código 2 antes de qualquer assistente: sem config, um comando errado
    # não abre a 1ª configuração. O parse de verdade acontece depois, igual.
    if argv and not _pede_reset(argv) and not any(a in ("-h", "--help") for a in argv):
        qobuz_dl_args().parse_args(argv)
    config_dir_exists, config_file_exists = await rodar(
        "scan",
        lambda: (os.path.isdir(CONFIG_PATH), os.path.isfile(CONFIG_FILE)),
    )
    if not config_dir_exists or not config_file_exists:
        await rodar("escrita", os.makedirs, CONFIG_PATH, exist_ok=True)
        if not _pede_reset(argv) and not _dispensa_assistente(argv):
            _barrar_assistente_no_atalho()
            codigo = await _reset_config(CONFIG_FILE)
            if codigo:
                sys.exit(codigo)
    elif not _pede_reset(argv) and not _dispensa_assistente(argv):
        # Assistente interrompido numa execução anterior: retoma de onde
        # parou (cor/login já feitos não se repetem) antes do comando.
        from qobuz_dl.assistente import etapa_pendente

        if etapa_pendente(CONFIG_FILE):
            _barrar_assistente_no_atalho()
            codigo = await _reset_config(CONFIG_FILE)
            if codigo:
                sys.exit(codigo)
    # Ajuda em painéis, onde quer que -h/--help apareça na linha de comando:
    # sem comando (`qobuz-dl -h`, `qobuz-dl -v --help`, `--log-level debug -h`)
    # mostra a tela geral; com comando (`qobuz-dl tags -h`) mostra a do comando.
    if len(sys.argv) < 2:
        _print_welcome_screen()
        sys.exit(0)
    if any(arg in ("-h", "--help") for arg in sys.argv[1:]):
        command = _find_command(sys.argv[1:])
        if command is None:
            _print_welcome_screen()
            sys.exit(0)
        if _print_command_help([command]):
            sys.exit(0)


_FLAGS_COM_VALOR_GLOBAIS = frozenset(
    {
        "--perfil",
        "--profile",
        "--proxy",
        "--limit-rate",
        "--ui",
        "--layout",
        "--interactive-layout",
        "--log-level",
        "--sync-db",
        "--find-duplicates",
        "--watch",
    }
)


def _find_command(argv: list) -> str | None:
    """Primeiro argumento que é o nome (ou apelido) de um subcomando; None se não há."""
    parser = qobuz_dl_args()
    sub_action = next(
        (a for a in parser._actions if isinstance(a, argparse._SubParsersAction)),
        None,
    )
    names = set(sub_action.choices) if sub_action is not None else set()
    # O valor de --perfil/--proxy/--limit-rate não é comando (um perfil pode
    # se chamar "stats"): pula o argumento que vem logo depois dessas flags.
    pula = False
    for arg in argv:
        if pula:
            pula = False
            continue
        if arg.partition("=")[0] in _FLAGS_COM_VALOR_GLOBAIS:
            pula = "=" not in arg
            continue
        if arg in names:
            return arg
    return None


def _proxy_do_ini() -> Optional[str]:
    """`proxy` do config.ini, se existir (p/ update/fila sem login)."""
    try:
        config = configparser.ConfigParser(interpolation=None)
        config.read(CONFIG_FILE, encoding="utf-8")
        section = "qobuz" if config.has_section("qobuz") else "DEFAULT"
        return config.get(section, "proxy", fallback=None)
    except Exception:
        return None


def _config_directory_if_exists() -> Optional[str]:
    """A pasta `directory` do config.ini, se estiver configurada e existir.

    Para os comandos locais que rodam antes do login (como o `inspect`): sem
    pasta no comando, usam a pasta padrão do config.ini, igual aos demais.
    None -> o chamador usa o próprio padrão (ex.: detecção pelo dispositivo).
    """
    from qobuz_dl import doctor

    configured = doctor.resolve_directory(CONFIG_FILE)
    if not configured:
        return None
    path = corrigir_caminho_ios(expandir_se_possivel(configured))
    if IOS_HOME and not eh_absoluto_ou_com_raiz(path):
        path = os.path.join(IOS_HOME, path)
    return path if os.path.isdir(path) else None


def check_for_updates() -> None:
    try:
        from qobuz_dl import __version__
        from qobuz_dl.auxiliares.demora import vigiar

        if update_check.desativada():
            return
        with vigiar("verificando atualização", servico="PyPI", motivo="atualizacao"):
            latest_version_str = update_check.nova_versao_disponivel(__version__)
        if latest_version_str:
            ui.warn(
                f"ATUALIZAÇÃO DISPONÍVEL: Ultra Edition v{latest_version_str} está disponível!"
            )
            ui.detail(f"- PyPI: rode '{update_check.COMANDO_ATUALIZAR}'")
            ui.detail("- Docker: puxe a imagem mais recente")
    except Exception as e:
        logger.debug("Checagem de atualização falhou: %s: %s", type(e).__name__, e)


@dataclasses.dataclass
class CliConfig:
    """Valores lidos do config.ini (já com os padrões usados quando faltam)."""

    section: str = "DEFAULT"
    email: str = ""
    password: str = ""
    token: str = ""
    genius_token: str = ""
    disable_keyring: bool = False
    app_id: str = ""
    secrets: list[str] = dataclasses.field(default_factory=list)
    force_english: bool = True
    default_folder: str = "Qobuz Downloads"
    default_quality: str = "27"
    default_limit: str = "500"
    interactive_layout: str = "auto"
    fetch_lyrics: bool = True
    legacy_charmap: bool = False
    no_credits_config: bool = False
    no_credits_flag: bool = False
    embed_art: bool = True
    albums_only: bool = False
    no_m3u: bool = False
    no_fallback: bool = False
    og_cover: bool = True
    no_cover: bool = False
    no_database: bool = False
    smart_discography: bool = False
    blacklist_config: str = "blacklist.txt"
    playlist_as_albums_config: bool = False
    folder_format: str = DEFAULT_FOLDER
    track_format: str = DEFAULT_TRACK


def _load_cli_config(
    config: configparser.ConfigParser, started: float, *, persistir: bool = True
) -> CliConfig:
    """Lê o config.ini já carregado em ``config`` (e migra o login p/ o store).

    Pode levantar ``configparser.Error``/``KeyError`` quando faltam chaves
    obrigatórias; quem chama decide o que fazer (ver ``async_main``).
    """
    section = "qobuz" if config.has_section("qobuz") else "DEFAULT"
    cfg = CliConfig(section=section)
    cfg.email = config.get(section, "email")
    cfg.disable_keyring = _auth.resolver_disable_keyring(config, section)
    # Login fora do config.ini (keyring/credentials.json); segredo antigo
    # no INI migra aqui, na primeira leitura, sem perder o login (auth.py).
    migracao = _auth.migrar_do_ini(
        config,
        section,
        _store_credenciais(config, section, CONFIG_FILE),
        gravar_ini=lambda cfg_ini: _write_config_secure(cfg_ini, CONFIG_FILE),
        config_file=CONFIG_FILE,
    )
    if migracao.erro:
        logger.warning("Migração do login: %s", migracao.erro)
    # Container iOS antigo (UUID trocado na reinstalação do a-Shell):
    # pasta gravada com sufixo Documents/... é regravada uma vez como
    # ~/Documents/... e o aviso de destino indisponível some; externo
    # indisponível é preservado. Depois da migração do login, para a
    # simulação (persistir=False) não vazar a correção em memória para
    # o arquivo que a migração regrava.
    autocorrigir_container_antigo(config, section, CONFIG_FILE, persistir=persistir)
    cfg.token = migracao.credenciais.user_auth_token
    cfg.genius_token = migracao.credenciais.genius_token
    # `password` é só a senha (agora no store). O token nunca é copiado p/ ela.
    cfg.password = migracao.credenciais.password

    _startup_timing("leitura de config/keyring/migração", started)
    # `lyrics` canônico manda; sem ele, o fetch_lyrics antigo.
    # Padrão ligado (letra LRC embutida): só `false` explícito desliga.
    cfg.fetch_lyrics = (
        valor_bool(config, section, "lyrics", True)
        if config.has_option(section, "lyrics")
        else config.getboolean(section, "fetch_lyrics", fallback=True)
    )

    directory_val = config.get(section, "directory", fallback=None)
    legacy_val = None
    if directory_val is not None:
        cfg.default_folder = directory_val
    else:
        legacy_val = config.get(section, "default_folder", fallback=None)
        if legacy_val is not None:
            ui.warn(
                "Aviso: 'default_folder' está obsoleto. Renomeie para 'directory' no config.ini."
            )
            cfg.default_folder = legacy_val
        else:
            # Sem chave de pasta: no Termux o padrão é o armazenamento
            # compartilhado; nos demais, o histórico "Qobuz Downloads".
            from qobuz_dl.auxiliares.plataforma import (
                detectar_dispositivo,
                pasta_downloads_padrao,
            )

            if detectar_dispositivo() == "termux":
                cfg.default_folder = os.path.join(
                    pasta_downloads_padrao(), "Qobuz Downloads"
                )
            else:
                cfg.default_folder = "Qobuz Downloads"

    # directory vazio/raiz no config.ini é erro de configuração com
    # mensagem clara, não pasta padrão silenciosa nem download para a
    # raiz do aparelho. Sem a chave, vale o padrão acima.
    if directory_val is not None or legacy_val is not None:
        validar_directory(cfg.default_folder)
    # No iOS/a-Shell, ~/... expande para a raiz do container (não
    # gravável): já sai da leitura do config dentro de Documents, para
    # todos os comandos enxergarem a mesma pasta.
    cfg.default_folder = corrigir_caminho_ios(expandir_se_possivel(cfg.default_folder))
    if IOS_HOME and not eh_absoluto_ou_com_raiz(cfg.default_folder):
        cfg.default_folder = os.path.join(IOS_HOME, cfg.default_folder)

    cfg.default_limit = config.get(section, "default_limit")
    layout = config.get(section, "interactive_layout", fallback="auto")
    layout = layout.strip().lower()
    if layout not in ui.LAYOUTS_INTERATIVOS:
        ui.warn(
            f"interactive_layout = '{layout}' não existe no config.ini; usando 'auto' "
            f"(valores: {', '.join(ui.LAYOUTS_INTERATIVOS)})."
        )
        layout = "auto"
    cfg.interactive_layout = layout
    cfg.default_quality = valor_texto(config, section, "quality") or config.get(
        section, "default_quality"
    )
    cfg.no_m3u = config.getboolean(section, "no_m3u", fallback=False)
    cfg.albums_only = config.getboolean(section, "albums_only", fallback=False)
    cfg.no_fallback = not valor_bool(config, section, "allow_quality_fallback", True)
    cfg.og_cover = config.getboolean(section, "og_cover", fallback=True)
    cfg.embed_art = config.getboolean(section, "embed_art", fallback=True)
    cfg.no_cover = not valor_bool(config, section, "save_cover_file", True)
    cfg.no_database = config.getboolean(section, "no_database", fallback=False)
    cfg.legacy_charmap = config.getboolean(section, "legacy_charmap", fallback=False)
    cfg.no_credits_config = config.getboolean(section, "no_credits", fallback=False)
    cfg.blacklist_config = config.get(section, "blacklist", fallback="blacklist.txt")
    cfg.playlist_as_albums_config = config.getboolean(
        section, "playlist_as_albums", fallback=False
    )

    cfg.app_id = config.get(section, "app_id")
    cfg.secrets = [s for s in config.get(section, "secrets").split(",") if s]
    cfg.smart_discography = config.getboolean(
        section, "smart_discography", fallback=False
    )

    cfg.folder_format = config.get(section, "folder_format", fallback=DEFAULT_FOLDER)
    cfg.track_format = config.get(section, "track_format", fallback=DEFAULT_TRACK)
    return cfg


def _atalho_pedido(argv: list[str]) -> bool:
    """O modo Atalho foi pedido (flag ou ambiente) para um comando que baixa?

    Mesmo filtro leve da partida (`_partida.comando_baixa`, alinhado
    ao parser real): referência pelada sem subcomando, `--` antes
    dele, fila que o parser rejeita e simulação
    (`--simular`/`--dry-run` antes do `--`) não ligam banner.
    """
    from qobuz_dl import _partida
    from qobuz_dl import atalho as _atalho

    pedido = _atalho.ligado(argparse.Namespace(atalho="--atalho" in argv))
    return pedido and _partida.comando_baixa(argv)


def _partida_antecipada() -> None:
    """Modo Atalho: o banner do iOS passa a andar desde o início do `async_main`.

    Sem isto o título ficava em "carregando" até a leitura do config terminar
    (o batimento só nascia mais adiante). Vale também para `QOBUZ_DL_ATALHO=1`
    sem `--atalho` na linha de comando (o aviso da importação só ouve a flag).
    Comando que não baixa/simulação fecha o banner que a importação
    possa ter aberto, em vez de pendurar.
    """
    from qobuz_dl import _partida

    argv = sys.argv[1:]
    if not _atalho_pedido(argv):
        _partida.fechar()
        return
    if not _partida.ligado():
        _partida.ligar()
    _partida.fase("lendo a configuração")
    _partida.iniciar_batimento()


def _lyrics_abrir_progresso(
    arguments: Any, target_dir: Any, dry_run: bool, refazer: bool
) -> Any:
    """Abre o progresso do `lyrics` e avisa sobre --resume/--incremental.

    `--refazer-pausas` não lê nem grava o progresso: ele marcaria como "feito"
    arquivos que o `lyrics` normal ainda precisa analisar. Devolve None nesse
    modo.
    """
    from qobuz_dl.lyrics_progress import LyricsProgress

    if refazer:
        if getattr(arguments, "incremental", False) or getattr(
            arguments, "resume", False
        ):
            ui.warn(
                "--resume e --incremental não valem com --refazer-pausas "
                "(este modo não grava progresso); a pasta toda é conferida."
            )
        return None
    progress = LyricsProgress.open(CONFIG_PATH, target_dir)
    if getattr(arguments, "incremental", False):
        progress.enable_skip()
    elif getattr(arguments, "resume", False):
        progress.enable_skip()
        if progress.interrupted or progress.pending_count():
            ui.step(
                "Retomando: pulando o que já foi feito e refazendo o que ficou "
                "pendente (adiado ou com falha)..."
            )
        else:
            ui.warn(
                "Não há execução interrompida nem faixa pendente nesta pasta: "
                "só o que for novo ou alterado será processado."
            )
    elif progress.interrupted and not dry_run:
        ui.warn(
            "A última execução do lyrics nesta pasta foi interrompida. Para "
            "continuar de onde parou, rode de novo com --resume."
        )
    return progress


def _lyrics_extras_do_modo(progress: Any, refazer: bool) -> dict[str, Any]:
    """Argumentos extras de `inject_lyrics_retroactively` ligados ao modo."""
    extras: dict[str, Any] = {}
    if progress is not None:
        extras["progress"] = progress
    if refazer:
        extras["refazer_pausas"] = True
    return extras


# Flags de download guardadas no item pelo `adicionar`/`fila adicionar`
# da rodada atual (separadas do argv antes do argparse, que as recusaria).
_FLAGS_GUARDADAS_ADICIONAR: list[str] = []


def _normalizar_adicionar(argv: list[str]) -> list[str]:
    """Tira as flags guardadas do `adicionar`/`fila adicionar` do argv.

    Devolve o argv limpo (comando + links + opções do próprio comando,
    links antes das opções p/ o argparse não perder link depois de
    `--simular`) e guarda as flags de download em
    `_FLAGS_GUARDADAS_ADICIONAR`, p/ o handler offline gravar no item.
    Sem `adicionar` na linha, devolve o argv intacto. `--help` antes do
    link continua no argv (ajuda, sem adicionar); depois do link vira
    flag guardada, como no ultra-core.
    """
    global _FLAGS_GUARDADAS_ADICIONAR
    _FLAGS_GUARDADAS_ADICIONAR = []
    comando = _find_command(argv)
    if comando not in ("adicionar", "add", "fila"):
        return argv
    # Posição do comando pulando valor de flag global (perfil pode se
    # chamar "adicionar"/"fila").
    indice = 0
    pula = False
    for i, arg in enumerate(argv):
        if pula:
            pula = False
            continue
        if arg in _FLAGS_COM_VALOR_GLOBAIS:
            pula = True
            continue
        if arg == comando:
            indice = i
            break
    resto = argv[indice + 1 :]
    if comando == "fila":
        if not resto or resto[0] not in ("adicionar", "add"):
            return argv
        prefixo = argv[: indice + 2]
        resto = resto[1:]
    else:
        prefixo = argv[: indice + 1]
    from qobuz_dl import fila as _fila

    links, opcoes, guardadas = _fila.separar_adicionar(resto)
    _FLAGS_GUARDADAS_ADICIONAR = guardadas
    return [*prefixo, *links, *opcoes]


# ---------------------------------------------------------------------------
# Aviso de demora: superfície + vigia do modo (todos os modos, uma vez)
# ---------------------------------------------------------------------------

_OPERACOES_DEMORA = {
    "dl": "baixando",
    "download": "baixando",
    "fun": "baixando",
    "lucky": "baixando",
    "fila": "processando a fila",
    "adicionar": "adicionando à fila",
    "add": "adicionando à fila",
    "retry": "repetindo o que faltou",
    "organize": "organizando a biblioteca",
    "rename": "organizando a biblioteca",
    "inspect": "inspecionando a biblioteca",
    "duplicates": "procurando duplicatas",
    "dups": "procurando duplicatas",
    "cleanup": "limpando a biblioteca",
    "clean": "limpando a biblioteca",
    "doctor": "verificando o programa",
    "check": "verificando o programa",
    "scan": "varrendo a biblioteca",
    "library-scan": "varrendo a biblioteca",
    "library": "processando a biblioteca",
    "lib": "processando a biblioteca",
    "tags": "atualizando tags",
    "lyrics": "buscando letras",
    "sync": "sincronizando",
    "sync-favorites": "sincronizando favoritos",
    "sf": "sincronizando favoritos",
    "sync-playlist": "sincronizando playlist",
    "import-playlist": "importando playlist",
    "export-playlist": "exportando playlist",
    "watch": "monitorando a pasta",
    "hooks": "executando hooks",
    "auth": "fazendo login",
    "login": "fazendo login",
    "oauth": "fazendo login",
    "update": "verificando atualização",
    "upgrade": "verificando atualização",
    "config": "processando a configuração",
    "cfg": "processando a configuração",
    "stats": "lendo estatísticas",
    "artist-review": "revisando artistas",
    "reconcile": "reconciliando a biblioteca",
}

# Modos em que esperar é o desenho (usuário digitando, watch vigiando):
# linha viva sem linha permanente de demora incomum.
_AGUARDA_USUARIO = {
    "auth",
    "login",
    "oauth",
    "watch",
    "config",
    "cfg",
}

# Download/fila/retry NÃO ganham vigia do modo inteiro: no terminal a
# árvore de downloads paralelos/barra já é o progresso, e a linha viva
# de fundo (`[*] processando a fila: aguardando · 12s`) intercalava na
# árvore como heartbeat -- heartbeat é do Atalho (banner/`progress`),
# não do terminal. Espera real de dentro (retry/429, letras, capa,
# MusicBrainz, travas) continua avisando pelo próprio ponto, conforme
# o desenho; no Atalho o banner segue igual.
_SEM_VIGIA_DO_MODO = {
    "dl",
    "download",
    "fun",
    "lucky",
    "search",
    "interactive",
    "i",
    "sync-playlist",
    "sp",
    "import-playlist",
    "ip",
    "sync-favorites",
    "sf",
    "fila",
    "retry",
    "adicionar",
    "add",
}


def _vigia_do_modo(argv: list[str]) -> tuple[str, str, bool] | None:
    """(operação, serviço, aguardando_usuário) do vigia do modo, ou None.

    None = sem heartbeat do modo (download/fila/retry/adicionar): só os
    avisos de demora reais instrumentados dentro do download.
    """
    comando = _find_command(argv) or "dl"
    if comando in _SEM_VIGIA_DO_MODO:
        return None
    aguardando = comando in _AGUARDA_USUARIO
    return _OPERACOES_DEMORA.get(comando, "processando"), "", aguardando


def _configurar_demora_da_cli(argv: list[str]) -> Any:
    """Traduz a superfície da CLI para o vigia de demora (uma vez).

    ``--quiet`` cala até 60 s; JSON/``--progress-json`` não recebe texto
    (só evento estruturado em stderr); Atalho não recebe linha nenhuma
    (o batimento de 32 caracteres é a tela dele); ``--no-color``/
    ``NO_COLOR`` tiram o ANSI. Rótulo em accent, resto padrão.
    """
    from qobuz_dl.auxiliares.demora import configurar_demora
    from qobuz_dl.ui.color import _load_accent_rgb

    # Ambiente e flag se somam: QOBUZ_DL_DEMORA=quiet|json vale mesmo
    # sem flag (a CLI não sobrescreve o modo do ambiente com False).
    modo_env = (
        (os.environ.get("QOBUZ_DL_DEMORA") or os.environ.get("ULTRA_CORE_DEMORA", ""))
        .strip()
        .lower()
    )
    json_modo = modo_env == "json" or any(
        arg in ("--json", "--progress-json", "--sincronizar-checklist")
        or arg.startswith(("--json=", "--sincronizar-checklist="))
        for arg in argv
    )

    def _evento(dados: dict) -> None:
        print(json.dumps(dados, ensure_ascii=False), file=sys.stderr)

    return configurar_demora(
        accent=_load_accent_rgb(),
        # Só --quiet: -q é qualidade (dl -q 27), não silêncio.
        quiet=modo_env == "quiet" or "--quiet" in argv,
        # off vale mesmo se o vigia nasceu antes do ambiente: a
        # ponte sincroniza o efetivo no vigia do núcleo (rede).
        ativo=modo_env not in {"off", "0", "nao", "não", "false"},
        json_modo=json_modo,
        atalho=_atalho_pedido(argv),
        cor=False if ("--no-color" in argv or "NO_COLOR" in os.environ) else None,
        eventos=_evento if json_modo else None,
    )


async def async_main() -> None:
    """Entrada com aviso de demora em todos os modos relevantes.

    O vigia do modo cobre o despacho inteiro (organize, inspect,
    duplicates, cleanup, doctor, reconcile, tags, lyrics, sync, watch,
    hooks, login...), menos download/fila/retry/adicionar: no terminal
    quem mostra progresso é a árvore/barra e heartbeat é só do Atalho
    (banner/`progress`); os waits conhecidos de dentro (retry/429,
    letras, capa, MusicBrainz, travas) instrumentam os próprios pontos
    e agregam no mesmo aviso. Resumo de esperas >= 30 s sai no fim,
    mesmo com ``SystemExit`` do comando.
    """
    from contextlib import nullcontext

    from qobuz_dl.auxiliares.demora import vigia_padrao, vigiar_async

    argv = list(sys.argv[1:])
    _configurar_demora_da_cli(argv)
    vigia_modo = _vigia_do_modo(argv)
    if vigia_modo is None:
        contexto: Any = nullcontext()
    else:
        operacao, servico, aguardando = vigia_modo
        contexto = vigiar_async(
            operacao,
            servico=servico,
            motivo="usuario" if aguardando else "processando",
            aguardando_usuario=aguardando,
        )
    try:
        async with contexto:
            await _async_main_sem_vigia()
    finally:
        vigia_padrao().emitir_resumo()


async def _async_main_sem_vigia() -> None:
    main_started = time.perf_counter()
    sys.argv = [sys.argv[0], *_normalizar_adicionar(sys.argv[1:])]
    await _initial_checks()
    _partida_antecipada()
    _startup_timing("checagens iniciais concluídas", main_started)

    async def _async_check_updates() -> None:
        try:
            # A verificação de versão não deve inicializar o pool pesado:
            # a primeira chamada fixa max_workers para o resto do processo.
            await asyncio.to_thread(check_for_updates)
        except Exception as e:
            logger.debug(f"Checagem de atualização falhou: {e}")

    update_task = asyncio.create_task(_async_check_updates())

    offline_args, _unknown = qobuz_dl_args().parse_known_args()
    offline_command = getattr(offline_args, "command", None)

    if offline_command == "completion":
        update_task.cancel()  # nada além do script pode ir para o stdout
        from qobuz_dl.completion import cmd_completion

        sys.exit(cmd_completion(offline_args))

    if offline_command == "hooks":
        update_task.cancel()
        from qobuz_dl.auxiliares.plataforma import exemplos_hooks

        ui.emit_always(exemplos_hooks())
        sys.exit(0)

    if offline_command in ("update", "upgrade"):
        update_task.cancel()  # o próprio comando já consulta o PyPI
        from qobuz_dl.update_cmd import cmd_update

        try:
            rede.configurar(
                proxy=getattr(offline_args, "proxy", None),
                proxy_config=_proxy_do_ini(),
            )
        except rede.RedeErro as erro:
            ui.error(f"Erro: {erro}")
            sys.exit(2)
        sys.exit(cmd_update(offline_args))

    if offline_command == "logout":
        update_task.cancel()  # só apaga o login salvo; não precisa de rede
        sys.exit(_logout_command())

    if getattr(offline_args, "simular", False) and (
        offline_command == "retry"
        or (
            offline_command == "fila" and getattr(offline_args, "action", "") == "retry"
        )
    ):
        # Simulação é só leitura da fila: sem login, sem config, sem mexer.
        update_task.cancel()
        from qobuz_dl import _partida
        from qobuz_dl import fila as _fila

        _partida.parar()
        if offline_command == "retry":
            alvo = getattr(offline_args, "DIR", None)
            if alvo and not str(alvo).isdigit():
                ui.warn(
                    "Uso: qobuz-dl retry [N] [--atalho] [--simular] (PASTA é da sentinela)"
                )
                sys.exit(2)
            itens = [str(alvo)] if alvo else []
        else:
            itens = [str(i) for i in getattr(offline_args, "items", [])]
        sys.exit(_fila.executar("retry", [*itens, "--simular"], _fila.Fila()))

    if (
        offline_command == "fila" and getattr(offline_args, "action", "") == "retry"
    ) or (offline_command == "retry" and _retry_e_da_fila(offline_args)):
        if _fila_so_delegados(offline_args):
            # Só delegados (ou sem falho): não exige config/login do
            # Qobuz p/ delegar ao dono nem p/ dizer que não há falha.
            update_task.cancel()
            from types import SimpleNamespace as _NS

            from qobuz_dl import _partida
            from qobuz_dl import atalho as _atalho_cedo

            _partida.parar()
            _limpar_lixeira_gatilho(offline_args)
            _modo_cedo = _atalho_cedo.preparar(offline_args)
            _qobuz_cedo = _NS(directory="", _login_falhou="", _fila_sem_mexer=True)
            try:
                _codigo_cedo = await _retry_fila(_qobuz_cedo, offline_args)
            except KeyboardInterrupt:
                await _atalho_cedo.encerrar(_modo_cedo, False, True)
                raise
            await _atalho_cedo.encerrar(_modo_cedo, _codigo_cedo == 0)
            sys.exit(_codigo_cedo)

    if offline_command in ("adicionar", "add") or (
        offline_command == "fila"
        and getattr(offline_args, "action", "") not in ("baixar", "retry")
    ):
        update_task.cancel()  # só mexe na pasta da fila; não precisa de rede
        from qobuz_dl import fila as _fila

        # Porta top-level `adicionar` = `fila adicionar` (mesma fila,
        # mesma confirmação); as demais ações da fila seguem iguais.
        acao_fila = (
            "adicionar"
            if offline_command in ("adicionar", "add")
            else getattr(offline_args, "action", "listar")
        )
        simular_adicionar = acao_fila in ("adicionar", "add") and bool(
            getattr(offline_args, "simular", False)
        )
        if not simular_adicionar:
            try:
                # O nome do link consulta a API: o proxy (flag/env/INI) vale aqui.
                rede.configurar(
                    proxy=getattr(offline_args, "proxy", None),
                    proxy_config=_proxy_do_ini(),
                )
            except rede.RedeErro as erro:
                ui.error(f"Erro: {erro}")
                sys.exit(2)

        sys.exit(
            _fila.executar(
                acao_fila,
                getattr(offline_args, "items", []),
                perfil=getattr(offline_args, "perfil", None),
                flags=_FLAGS_GUARDADAS_ADICIONAR,
                simular=simular_adicionar,
            )
        )

    if offline_command == "stats":
        from qobuz_dl.stats_view import render_stats

        sys.exit(
            render_stats(
                QOBUZ_DB,
                show_all_artists=getattr(offline_args, "artistas", False),
                como_json=bool(getattr(offline_args, "json", False)),
            )
        )

    # `inspect --comparar` precisa de login (compara com o Qobuz): segue para
    # `_handle_commands`. Sem ele, o inspect é todo local e não autentica.
    if offline_command == "inspect" and not getattr(offline_args, "comparar", False):
        from qobuz_dl.inspector import run_inspector

        sys.exit(
            await run_inspector(
                getattr(offline_args, "caminho", None) or _config_directory_if_exists(),
                json_saida=bool(getattr(offline_args, "json", False)),
                resumo=bool(getattr(offline_args, "resumo", False)),
                auditar=bool(getattr(offline_args, "auditar", False)),
                completo=bool(getattr(offline_args, "completo", False)),
                espectro=not getattr(offline_args, "sem_espectro", False),
                abrir=getattr(offline_args, "abrir", None),
            )
        )

    # `config` (menos `reset`, que usa o assistente abaixo): só lê/edita o
    # config.ini, sem rede nem login.
    if offline_command in ("config", "cfg") and (
        getattr(offline_args, "action", "show") != "reset"
    ):
        from qobuz_dl.config_cmd import cmd_config
        from qobuz_dl.library_cmd import library_db_path

        sys.exit(
            cmd_config(
                offline_args,
                config_file=CONFIG_FILE,
                db_path=QOBUZ_DB,
                library_db=library_db_path(),
                sensiveis=_SENSITIVE_CONFIG_KEYS,
            )
        )

    # Comandos locais: doctor, scan, library, organize, duplicates e cleanup.
    # Não exigem login; o organize precisa apenas dos formatos salvos no
    # config.ini.
    if offline_command in (
        "doctor",
        "check",
        "scan",
        "library-scan",
        "library",
        "lib",
        "organize",
        "rename",
        "duplicates",
        "dups",
        "cleanup",
        "clean",
    ):
        from qobuz_dl import doctor
        from qobuz_dl.library_cmd import cmd_library, cmd_scan, library_db_path

        cfg_dir = corrigir_caminho_ios(
            expandir_se_possivel(
                doctor.resolve_directory(CONFIG_FILE) or "Qobuz Downloads"
            )
        )
        if IOS_HOME and not eh_absoluto_ou_com_raiz(cfg_dir):
            cfg_dir = os.path.join(IOS_HOME, cfg_dir)

        if offline_command in ("duplicates", "dups"):
            from qobuz_dl.duplicates_cmd import cmd_duplicates

            sys.exit(
                await cmd_duplicates(
                    offline_args,
                    directory=_pasta_da_biblioteca(
                        offline_args.DIR,
                        cfg_dir,
                        avisar=_avisa_pasta_padrao(offline_args),
                    ),
                    db_path=QOBUZ_DB,
                )
            )
        if offline_command in ("cleanup", "clean"):
            from qobuz_dl.library_cleanup import cmd_cleanup

            sys.exit(
                await cmd_cleanup(
                    offline_args,
                    config_file=CONFIG_FILE,
                    directory=_pasta_da_biblioteca(
                        offline_args.DIR,
                        cfg_dir,
                        avisar=_avisa_pasta_padrao(offline_args),
                    ),
                )
            )

        if offline_command in ("doctor", "check"):
            fixes = None
            if getattr(offline_args, "fix", False) and not getattr(
                offline_args, "dry_run", False
            ):
                # --dry-run vence o --fix: nada é corrigido/apagado.
                fixes = doctor.apply_fixes(config_file=CONFIG_FILE, directory=cfg_dir)
            # Lixeira: automática com throttle; --fix força;
            # --dry-run nunca apaga e reporta o que liberaria.
            from qobuz_dl.auxiliares.lixeira import limpar_automatico

            lixeira = limpar_automatico(
                CONFIG_FILE,
                forcar=bool(getattr(offline_args, "fix", False))
                and not bool(getattr(offline_args, "dry_run", False)),
                dry_run=bool(getattr(offline_args, "dry_run", False)),
                relatorio=True,
                silencioso=True,
            )
            results = doctor.run_checks(
                config_file=CONFIG_FILE,
                downloads_db=QOBUZ_DB,
                library_db=library_db_path(),
                directory=cfg_dir,
                lixeira=lixeira,
            )
            if getattr(offline_args, "json", False):
                verificacoes = doctor.to_json(results)
                saida_json: Any = {
                    "verificacoes": verificacoes,
                    "trash": lixeira.para_dict(),
                }
                if fixes is not None:
                    saida_json = {
                        "correcoes": [dataclasses.asdict(f) for f in fixes],
                        "verificacoes": verificacoes,
                        "trash": lixeira.para_dict(),
                    }
                ui.emit_json(saida_json)
                sys.exit(1 if any(r.level == doctor.FAIL for r in results) else 0)
            if fixes is not None:
                doctor.render_fixes(fixes)
            sys.exit(doctor.render(results))

        _cfg = configparser.ConfigParser(interpolation=None)
        try:
            _cfg.read(CONFIG_FILE, encoding="utf-8")
        except configparser.Error as exc:
            if offline_command not in ("organize", "rename"):
                raise
            ui.warn(f"Configuração inválida ({exc}); usando formatos padrão.")
            _cfg = configparser.ConfigParser(interpolation=None)
        _sec = "qobuz" if _cfg.has_section("qobuz") else "DEFAULT"

        if offline_command in ("organize", "rename"):
            from qobuz_dl.library_organizer import cmd_organize
            from qobuz_dl.retro_tags import resolve_library_dir

            configured_dir = _cfg.get(_sec, "directory", fallback=None)
            if configured_dir is None:
                configured_dir = _cfg.get(
                    _sec, "default_folder", fallback="Qobuz Downloads"
                )
            configured_dir = corrigir_caminho_ios(expandir_se_possivel(configured_dir))
            if IOS_HOME and not eh_absoluto_ou_com_raiz(configured_dir):
                configured_dir = os.path.join(IOS_HOME, configured_dir)
            target_dir = resolve_library_dir(offline_args.DIR or configured_dir)

            def _config_bool(key: str, fallback: bool = False) -> bool:
                try:
                    return _cfg.getboolean(_sec, key, fallback=fallback)
                except (ValueError, configparser.Error):
                    return fallback

            sys.exit(
                cmd_organize(
                    offline_args,
                    directory=target_dir,
                    journal_base=CONFIG_PATH,
                    folder_format=offline_args.folder_format
                    or _cfg.get(_sec, "folder_format", fallback=DEFAULT_FOLDER),
                    track_format=offline_args.track_format
                    or _cfg.get(_sec, "track_format", fallback=DEFAULT_TRACK),
                    multiple_disc_track_format=_cfg.get(
                        _sec,
                        "multiple_disc_track_format",
                        fallback=DEFAULT_MULTIPLE_DISC_TRACK,
                    ),
                    legacy_charmap=_config_bool("legacy_charmap", False),
                    multiple_disc_prefix=_cfg.get(
                        _sec, "multiple_disc_prefix", fallback="CD"
                    ),
                    multiple_disc_one_dir=_config_bool("multiple_disc_one_dir", False),
                    # Protege nome com vírgula (ex.: Tyler, The Creator)
                    # ao separar a tag unida p/ achar o artista da pasta.
                    artists_with_comma=tuple(
                        nome.strip()
                        for nome in _cfg.get(
                            _sec, "artists_with_comma", fallback=""
                        ).split(";")
                        if "," in nome
                    ),
                )
            )
        if not _cfg.getboolean(_sec, "write_sentinel", fallback=True):
            offline_args.no_sentinel = True
        try:
            _quality = int(_cfg.get(_sec, "default_quality", fallback="27"))
        except ValueError:
            _quality = 27

        if offline_command in ("scan", "library-scan"):
            sys.exit(
                await cmd_scan(
                    offline_args,
                    directory=cfg_dir,
                    quality=_quality,
                    downloads_db=None
                    if _cfg.getboolean(_sec, "no_database", fallback=False)
                    else QOBUZ_DB,
                )
            )
        sys.exit(await cmd_library(offline_args, directory=cfg_dir))

    config = configparser.ConfigParser(interpolation=None)
    config_read_started = time.perf_counter()
    config.read(CONFIG_FILE, encoding="utf-8")

    # Valores-padrão: cobrem o único caminho que pode continuar após um erro de
    # configuração (o comando de reset, que termina logo abaixo).
    cfg = CliConfig(section="qobuz" if config.has_section("qobuz") else "DEFAULT")

    try:
        cfg = _load_cli_config(
            config,
            config_read_started,
            persistir=not (
                getattr(offline_args, "dry_run", False)
                or getattr(offline_args, "show_config", False)
                or offline_command
                in ("user", "account", "profile", "me", "info", "auth")
            ),
        )

        arguments = qobuz_dl_args(
            cfg.default_quality, cfg.default_limit, cfg.default_folder
        ).parse_args()

        if getattr(arguments, "no_lyrics", False):
            cfg.fetch_lyrics = False

        cfg.force_english = not getattr(arguments, "native_lang", False)
        with_credits_flag = getattr(arguments, "with_credits", False)
        cfg.no_credits_flag = (
            False
            if with_credits_flag
            else (getattr(arguments, "no_credits", False) or cfg.no_credits_config)
        )

    except (configparser.Error, KeyError, DirectoryNotUsable) as error:
        arguments = qobuz_dl_args().parse_args()
        _aplicar_atalhos(arguments)
        oauth_primeiro_login = getattr(arguments, "command", None) in (
            "auth",
            "login",
            "user",
            "account",
            "profile",
            "me",
            "info",
        ) and (
            getattr(arguments, "oauth", False)
            or getattr(arguments, "oauth_no_browser", False)
            or (
                getattr(arguments, "command", None) == "login"
                and not getattr(arguments, "login", False)
                and not getattr(arguments, "manual", False)
            )
        )
        comando_tidal_local = getattr(arguments, "command", None) in (
            "tidal-login",
            "tidal-logout",
        )
        if not arguments.reset and not oauth_primeiro_login and not comando_tidal_local:
            ui.error(f"Configuração inválida ou corrompida ({error}).")
            ap = ui.apresentacao()
            ap.emitir(
                ap.comando_sugerido("qobuz-dl -r", rotulo="Para consertar"),
                sempre=True,
            )
            sys.exit(1)

    # Nomes usados no resto da função (mantidos para não mexer no fluxo abaixo).
    section = cfg.section
    email = cfg.email
    password = cfg.password
    token = cfg.token
    genius_token = cfg.genius_token
    app_id = cfg.app_id
    secrets = cfg.secrets
    force_english = cfg.force_english
    default_folder = cfg.default_folder
    default_quality = cfg.default_quality
    default_limit = cfg.default_limit
    fetch_lyrics = cfg.fetch_lyrics
    legacy_charmap = cfg.legacy_charmap
    no_credits_flag = cfg.no_credits_flag
    embed_art = cfg.embed_art
    albums_only = cfg.albums_only
    no_m3u = cfg.no_m3u
    no_fallback = cfg.no_fallback
    og_cover = cfg.og_cover
    no_cover = cfg.no_cover
    no_database = cfg.no_database
    smart_discography = cfg.smart_discography
    blacklist_config = cfg.blacklist_config
    playlist_as_albums_config = cfg.playlist_as_albums_config
    folder_format = cfg.folder_format
    track_format = cfg.track_format

    _aplicar_atalhos(arguments)
    from qobuz_dl import atalho as _atalho

    modo_atalho = _atalho.aplicavel(arguments)  # --atalho ou QOBUZ_DL_ATALHO=1
    from qobuz_dl import _partida

    if (
        modo_atalho
        and not getattr(arguments, "dry_run", False)
        and not getattr(arguments, "simular", False)
    ):
        # Avisa o iOS desde já (o login pode demorar e o Long Command é
        # cancelado se ficar muito tempo sem progresso); o `--atalho` na linha
        # de comando já ligou isto na importação do pacote. Dry-run/
        # simulação detectável aqui não abre banner (resumo preservado,
        # sem telas); se a partida já abriu, o fechamento final manda
        # o --done exatamente uma vez.
        _partida.ligar()
        _partida.fase("preparando")
        _partida.iniciar_batimento()
    # --ui é densidade; valor antigo de layout (cartao|compacto|tabela)
    # vira --layout, e --layout explícito manda (igual ao tidal).
    _ui_valor = getattr(arguments, "ui", "auto") or "auto"
    _layout_flag = getattr(arguments, "interactive_layout", None)
    if _ui_valor in ("cartao", "compacto", "tabela"):
        _layout_flag = _layout_flag or _ui_valor
        _ui_valor = "auto"
    ui.configure(
        quiet=getattr(arguments, "quiet", False) or modo_atalho,
        verbose=getattr(arguments, "verbose", False),
        color=False if getattr(arguments, "no_color", False) or modo_atalho else None,
        ui_mode=_ui_valor,
        layout_interativo=_layout_flag or cfg.interactive_layout,
        # Resultado do Atalho é só o resumo total (gate desde o boot;
        # aqui o comando já é conhecido e corrige o palpite inicial).
        atalho=modo_atalho,
    )
    _log_level_arg = getattr(arguments, "log_level", None)
    ui.install_logging(
        level=getattr(logging, _log_level_arg) if _log_level_arg else None
    )

    # Proxy e limite de banda valem para tudo que vem depois (login incluso).
    try:
        rede.configurar(
            proxy=getattr(arguments, "proxy", None),
            proxy_config=config.get(section, "proxy", fallback=None),
            limite=getattr(arguments, "limit_rate", None),
            limite_config=config.get(section, "limit_rate", fallback=None),
        )
    except rede.RedeErro as erro:
        ui.error(f"Erro: {erro}")
        sys.exit(2)

    if arguments.reset:
        # `config reset` confirma antes de sobrescrever (a flag -r, não: é o
        # comportamento antigo). `-y` pula a pergunta.
        from qobuz_dl.assistente import etapa_pendente

        if (
            getattr(arguments, "command", None) in ("config", "cfg")
            and not getattr(arguments, "yes", False)
            and os.path.isfile(CONFIG_FILE)
            and not etapa_pendente(CONFIG_FILE)
            and not await _confirmar_reset()
        ):
            ui.info("Nada foi alterado.")
            sys.exit(0)
        rc = await _reset_config(CONFIG_FILE)
        if rc == 0 and not etapa_pendente(CONFIG_FILE):
            ui.emit_always("")
            _print_welcome_screen()
        sys.exit(rc)

    if arguments.show_config:
        ui.emit_always(f"Configuração: {CONFIG_FILE}\nDatabase: {QOBUZ_DB}\n---")
        ui.emit_always(_redacted_config(config))
        sys.exit(0)

    if arguments.purge:
        removed = await rodar("escrita", _purge_databases, CONFIG_PATH, QOBUZ_DB)
        if removed:
            ui.ok(
                "Bancos de dados deletados: "
                + ", ".join(os.path.basename(path) for path in removed)
            )
        else:
            ui.ok("Nenhum banco de dados encontrado para deletar.")
        sys.exit(0)

    if arguments.command in (
        "auth",
        "login",
        "user",
        "account",
        "profile",
        "me",
        "info",
    ):
        manual = getattr(arguments, "login", False) or getattr(
            arguments, "manual", False
        )
        # `login` sem --manual/-l entra pelo OAuth, como o `login` do
        # tidal-dl-ultra; `auth`/`user` sem flag mostram a conta.
        use_oauth = (
            getattr(arguments, "oauth", False)
            or getattr(arguments, "oauth_no_browser", False)
            or (arguments.command == "login" and not manual)
        )
        if arguments.command == "login" or manual:
            _avisar_assistente_incompleto()
        if use_oauth:
            if manual:
                ui.error(
                    "Use --oauth ou --manual/-l; as duas modalidades são exclusivas."
                )
                sys.exit(2)
            success = await _oauth_auth_command(
                CONFIG_FILE,
                no_browser=getattr(arguments, "oauth_no_browser", False),
            )
            sys.exit(0 if success else 1)

        sys.exit(
            0
            if await _auth_command(
                CONFIG_FILE,
                update_credentials=manual,
                show_json=getattr(arguments, "json", False),
            )
            else 1
        )

    if arguments.command == "tidal-login":
        from qobuz_dl.tidal_source import login_and_store
        from qobuz_dl.ui.links import eh_url, link_clicavel

        try:
            country = await login_and_store(
                config_file=CONFIG_FILE,
                client_id=getattr(arguments, "client_id", ""),
                redirect_uri=getattr(arguments, "redirect_uri", ""),
                no_browser=getattr(arguments, "no_browser", False),
                # O link de autorização sai clicável (OSC 8), igual ao
                # OAuth do Qobuz; o resto das mensagens, como sempre.
                show=lambda texto: ui.emit_always(
                    link_clicavel(texto) if eh_url(texto) else texto
                ),
            )
        except (ValueError, OSError) as exc:
            ui.error(str(exc))
            sys.exit(1)
        ui.ok(f"Acesso TIDAL de leitura configurado (região {country}).")
        sys.exit(0)

    if arguments.command == "tidal-logout":
        from qobuz_dl.tidal_source import logout as tidal_logout

        if tidal_logout(CONFIG_FILE):
            ui.ok("Credenciais TIDAL de leitura removidas deste perfil.")
        else:
            ui.ok("Nenhuma credencial TIDAL de leitura encontrada.")
        sys.exit(0)

    if getattr(arguments, "ffmpeg_location", None):
        from qobuz_dl.auxiliares.ffmpeg import definir_local_explicito

        definir_local_explicito(arguments.ffmpeg_location)
    binaries_started = time.perf_counter()
    checar_binarios_externos(
        precisa_fpcalc=bool(getattr(arguments, "find_duplicates", None))
    )
    _startup_timing("verificação de binários externos", binaries_started)

    if getattr(arguments, "sync_db", None):
        from qobuz_dl.db import create_db
        from qobuz_dl.qopy import Client
        from qobuz_dl.sync import sync_database

        if not _tem_credenciais(email, password, token):
            _erro_nao_logado()
            sys.exit(1)
        create_db(QOBUZ_DB)
        try:
            sync_client = await Client.create(
                email,
                password,
                app_id,
                secrets,
                user_auth_token=token,
                force_english=force_english,
            )
        except Exception as exc:
            ui.error(f"Não foi possível entrar na conta ({type(exc).__name__}).")
            ui.detail(auth_failure_hint(exc))
            sys.exit(1)
        sync_dir = _pasta_da_biblioteca(
            None if arguments.sync_db == "DEFAULT" else arguments.sync_db,
            default_folder,
            avisar=True,
        )
        try:
            await sync_database(sync_dir, QOBUZ_DB, sync_client)
        finally:
            await sync_client.close()
        # sys.exit("texto") sai com código 1 mesmo em sucesso: imprime
        # a mensagem e sai 0, como os outros comandos.
        ui.ok("Sincronização do banco de dados concluída.")
        sys.exit(0)

    if getattr(arguments, "find_duplicates", None):
        try:
            from qobuz_dl.sync import find_duplicate_tracks
        except ImportError as e:
            ui.error("--find-duplicates precisa do pacote extra 'duplicates'.")
            ap = ui.apresentacao()
            ap.emitir(
                ap.comando_sugerido(
                    "pip install 'qobuz-dl-ultra[duplicates]'",
                    rotulo="Para instalar",
                    sufixo="(e o Chromaprint: apt install libchromaprint-tools)",
                ),
                sempre=True,
            )
            sys.exit(1)
        dup_arg = arguments.find_duplicates
        dup_dir = _pasta_da_biblioteca(
            None if dup_arg == "DEFAULT" else dup_arg, default_folder, avisar=True
        )
        grupos = await find_duplicate_tracks(dup_dir)
        ap = ui.apresentacao()
        if not grupos:
            ap.emitir(
                ap.conclusao("Nenhuma faixa duplicada encontrada."),
                sempre=True,
            )
        else:
            redundantes = sum(len(v) - 1 for v in grupos.values())
            ap.emitir(
                ap.resumo(
                    "FAIXAS DUPLICADAS",
                    [
                        ui.LinhaResumo("Grupos", str(len(grupos))),
                        ui.LinhaResumo("Arquivos redundantes", str(redundantes)),
                    ],
                    conclusao="Duplicatas encontradas.",
                    status_conclusao="atencao",
                    comando="qobuz-dl duplicates --mover",
                    rotulo_comando="Para tirar as sobras do caminho",
                ),
                sempre=True,
            )
        sys.exit(0)

    watch_target = _watch_target(arguments)
    if watch_target:
        try:
            from qobuz_dl.watcher import watch_directory
        except ImportError as e:
            ui.error("--watch precisa do pacote extra 'watch'.")
            ap = ui.apresentacao()
            ap.emitir(
                ap.comando_sugerido(
                    "pip install 'qobuz-dl-ultra[watch]'", rotulo="Para instalar"
                ),
                sempre=True,
            )
            sys.exit(1)
        from qobuz_dl.qopy import Client

        watch_dir = _pasta_da_biblioteca(
            None if watch_target == "DEFAULT" else watch_target,
            default_folder,
            avisar=True,
        )
        _fmt, _loc, _ttml, _nenhum = resolver_formato_local_letra(
            arguments, config, section
        )
        trans_lang = resolver_idioma_traducao(config, section)
        watch_settings = QobuzDLSettings(
            lyrics_format=_fmt,
            lyrics_location=_loc,
            lyrics_ttml=_ttml,
            lyrics_destino_nenhum=_nenhum,
        )
        watch_settings.lyrics_translation_lang = trans_lang
        watch_settings.fetch_translation = config.getboolean(
            section, "fetch_translation", fallback=True
        )
        watch_settings.lyrics_auto_translation = not getattr(
            arguments, "no_lyrics_auto_translation", False
        ) and (
            bool(getattr(arguments, "lyrics_auto_translation", False))
            or config.getboolean(section, "lyrics_auto_translation", fallback=False)
        )
        watch_settings.only_synced_lyrics = resolver_only_synced_lyrics(
            arguments, config, section
        )
        watch_settings.lyrics_word_sync = resolver_lyrics_word_sync(
            arguments, config, section
        )
        watch_settings.lyrics_translation_layout = resolver_lyrics_translation_layout(
            arguments, config, section
        )
        watch_settings.lyrics_separate_translation = (
            watch_settings.lyrics_translation_layout == "separadas"
        )
        watch_settings.default_folder = watch_dir
        watch_settings.lyrics_providers = _provedores_de_letra_da_config(
            arguments, config, section
        )
        watch_client = None
        try:
            if not _tem_credenciais(email, password, token):
                raise RuntimeError("sem credenciais")
            watch_client = await Client.create(
                email,
                password,
                app_id,
                secrets,
                user_auth_token=token,
                force_english=force_english,
            )
        except Exception as e:
            logging.debug(f"Aviso de autenticação para o cliente de letras: {e}")
        try:
            await watch_directory(
                watch_dir,
                client=watch_client,
                genius_token=genius_token,
                settings=watch_settings,
            )
        except KeyboardInterrupt:
            ui.error("Monitoramento interrompido pelo usuário (CTRL+C).")
            if watch_client:
                await watch_client.close()
            sys.exit(130)
        finally:
            if watch_client:
                await watch_client.close()
        sys.exit(0)

    if arguments.command == "lyrics":
        # Desfazer não precisa do Qobuz: resolve antes de autenticar.
        if getattr(arguments, "undo", None) or getattr(arguments, "undo_list", False):
            sys.exit(_handle_lyrics_undo(arguments, CONFIG_PATH))

        from qobuz_dl.qopy import Client
        from qobuz_dl.retro_tagger import inject_lyrics_retroactively

        # Mesma regra do `tags` (inclusive a do sandbox do iOS/a-Shell).
        from qobuz_dl.retro_tags import resolve_library_dir as _resolve_lyrics_dir

        informed_lyrics_dir = getattr(arguments, "DIR", None)
        target_dir = _resolve_lyrics_dir(informed_lyrics_dir or default_folder)
        if not informed_lyrics_dir:
            _avisar_pasta_padrao(target_dir)
        _fmt, _loc, _ttml, _nenhum = resolver_formato_local_letra(
            arguments, config, section
        )
        trans_lang = resolver_idioma_traducao(config, section)
        lyrics_workers = getattr(arguments, "max_workers", None) or config.get(
            section, "max_workers", fallback="3"
        )
        local_settings = QobuzDLSettings(
            lyrics_format=_fmt,
            lyrics_location=_loc,
            lyrics_ttml=_ttml,
            lyrics_destino_nenhum=_nenhum,
            max_workers=lyrics_workers,
        )
        local_settings.lyrics_translation_lang = trans_lang
        local_settings.fetch_translation = config.getboolean(
            section, "fetch_translation", fallback=True
        )
        local_settings.lyrics_auto_translation = not getattr(
            arguments, "no_lyrics_auto_translation", False
        ) and (
            bool(getattr(arguments, "lyrics_auto_translation", False))
            or config.getboolean(section, "lyrics_auto_translation", fallback=False)
        )
        # --force relê o config atual desta execução; a regra
        # só-sincronizada é absoluta (false antigo não reabre plain)
        # e lyrics_word_sync do config vale também no retroativo.
        local_settings.only_synced_lyrics = resolver_only_synced_lyrics(
            arguments, config, section
        )
        local_settings.lyrics_word_sync = resolver_lyrics_word_sync(
            arguments, config, section
        )
        local_settings.lyrics_translation_layout = resolver_lyrics_translation_layout(
            arguments, config, section
        )
        local_settings.lyrics_separate_translation = (
            local_settings.lyrics_translation_layout == "separadas"
        )
        local_settings.default_folder = target_dir
        local_settings.lyrics_providers = _provedores_de_letra_da_config(
            arguments, config, section
        )
        lyrics_dry_run = bool(getattr(arguments, "dry_run", False))
        lyrics_journal_run = None
        if not lyrics_dry_run and not getattr(arguments, "no_undo", False):
            from qobuz_dl import lyrics_journal

            try:
                lyrics_journal_run = lyrics_journal.LyricsJournal.create(
                    CONFIG_PATH, target_dir
                )
            except OSError as e:
                ui.error(
                    f"Não foi possível criar o registro para desfazer ({e}). "
                    "Nada foi alterado. Use --no-undo para rodar sem backup."
                )
                sys.exit(1)
        lyrics_refazer = bool(getattr(arguments, "refazer_pausas", False))
        lyrics_progress = _lyrics_abrir_progresso(
            arguments, target_dir, lyrics_dry_run, lyrics_refazer
        )
        lyrics_client = None
        try:
            if not _tem_credenciais(email, password, token):
                raise RuntimeError("sem credenciais")
            lyrics_client = await Client.create(
                email,
                password,
                app_id,
                secrets,
                user_auth_token=token,
                force_english=force_english,
            )
        except Exception as e:
            logging.debug(f"Aviso de autenticação para o cliente de letras: {e}")
        try:
            retro_extra: dict[str, Any] = {}
            if lyrics_dry_run:
                retro_extra["dry_run"] = True
            if lyrics_journal_run is not None:
                retro_extra["journal"] = lyrics_journal_run
            retro_extra.update(_lyrics_extras_do_modo(lyrics_progress, lyrics_refazer))
            if getattr(arguments, "force", False):
                retro_extra["force"] = True
            if getattr(arguments, "limit", None):
                retro_extra["limit"] = arguments.limit
            await inject_lyrics_retroactively(
                target_dir,
                client=lyrics_client,
                genius_token=genius_token,
                settings=local_settings,
                **retro_extra,
            )
        except KeyboardInterrupt:
            ui.error("Operação interrompida manualmente pelo usuário (CTRL+C).")
            ui.warn("Os arquivos já processados estão seguros. Saindo...")
            if lyrics_client:
                await lyrics_client.close()
            sys.exit(130)
        finally:
            if lyrics_client:
                await lyrics_client.close()
        sys.exit(0)

    if arguments.command == "inspect":
        # Só chega aqui com --comparar (o resto do inspect é local e roda antes).
        from qobuz_dl.inspector import comparar_com_qobuz
        from qobuz_dl.qopy import Client

        alvo = os.path.expanduser(getattr(arguments, "caminho", None) or "")
        if not _tem_credenciais(email, password, token):
            _erro_nao_logado()
            sys.exit(1)
        if not os.path.isfile(alvo):
            ui.error(
                "--comparar precisa de um ARQUIVO: qobuz-dl inspect ARQUIVO --comparar"
            )
            sys.exit(1)
        try:
            inspect_client = await Client.create(
                email,
                password,
                app_id,
                secrets,
                user_auth_token=token,
                force_english=force_english,
            )
        except Exception as e:
            ui.error(f"Não foi possível autenticar no Qobuz para comparar: {e}")
            ui.detail(auth_failure_hint(e))
            sys.exit(1)
        inspect_settings = QobuzDLSettings.from_arguments_configparser(
            arguments, config
        )
        try:
            codigo = await comparar_com_qobuz(inspect_client, inspect_settings, alvo)
        finally:
            await inspect_client.close()
        sys.exit(codigo)

    if arguments.command == "tags":
        # Desfazer não precisa do Qobuz nem da pasta: resolve antes de autenticar.
        if getattr(arguments, "undo", None) or getattr(arguments, "undo_list", False):
            sys.exit(_handle_tags_undo(arguments, CONFIG_PATH))

        from qobuz_dl.qopy import Client
        from qobuz_dl.retro_tags import (
            resolve_library_dir,
            resolve_mode,
            retag_directory,
        )

        # Sem pasta no comando, usa a pasta padrão do config.ini (chave
        # "directory"), a mesma que os downloads já usam.
        informed_dir = getattr(arguments, "DIR", None)
        target_dir = resolve_library_dir(informed_dir or default_folder)
        if not informed_dir:
            ui.step(
                f"Nenhuma pasta informada: usando a pasta padrão do config.ini ({target_dir})"
            )
        tags_settings = QobuzDLSettings.from_arguments_configparser(arguments, config)
        tags_settings.default_folder = target_dir
        # Só leitura das tags locais: também não precisa autenticar no Qobuz.
        if getattr(arguments, "suggest_names", False):
            sys.exit(_handle_tags_suggest_names(target_dir, tags_settings))
        if getattr(arguments, "report", None):
            sys.exit(_handle_tags_report(target_dir, arguments.report))
        tags_offline = bool(getattr(arguments, "offline", False))
        # Pasta validada antes de login e da pergunta tags/capas:
        # pasta errada não pede escolha nem autentica à toa.
        if not os.path.isdir(target_dir):
            ui.error(f"Pasta não encontrada: {target_dir}")
            sys.exit(1)
        tags_client = None
        if not tags_offline and not _tem_credenciais(email, password, token):
            _erro_nao_logado()
            ui.detail("Para corrigir só com os dados locais, use --offline.")
            sys.exit(1)
        if not tags_offline:
            try:
                tags_client = await Client.create(
                    email,
                    password,
                    app_id,
                    secrets,
                    user_auth_token=token,
                    force_english=force_english,
                )
            except Exception as e:
                ui.error(
                    f"Não foi possível autenticar no Qobuz para corrigir as tags: {e}"
                )
                ui.detail(auth_failure_hint(e))
                sys.exit(1)
        # Pergunta depois de pasta e login validados; cancelar
        # (Ctrl+C/EOF) sai sem gravar nada, nunca pelo padrão.
        if not tags_offline and not await _choose_tags_mode(arguments):
            if tags_client is not None:
                await tags_client.close()
            sys.exit(130)
        if getattr(arguments, "force_covers", False):
            if tags_offline:
                ui.warn(
                    "--force-covers não tem efeito com --offline (a Apple não é consultada)."
                )
            elif getattr(arguments, "tags_only", False):
                ui.warn(
                    "--force-covers não tem efeito com --tags-only (a Apple não é consultada)."
                )
            else:
                ui.warn(
                    "Troca forçada de capas: a capa atual será substituída sempre que a "
                    "Apple devolver uma capa, mesmo se for pior. Use --undo para desfazer."
                )
        tags_dry_run = bool(getattr(arguments, "dry_run", False))
        tags_journal_run = None
        if not tags_dry_run and not getattr(arguments, "no_undo", False):
            from qobuz_dl.tags_journal import Journal

            try:
                tags_journal_run = Journal.create(
                    CONFIG_PATH,
                    resolve_mode(
                        bool(getattr(arguments, "covers_only", False)),
                        bool(getattr(arguments, "tags_only", False)),
                    ),
                    target_dir,
                )
            except OSError as e:
                if tags_client is not None:
                    await tags_client.close()
                ui.error(
                    f"Não foi possível criar o registro para desfazer ({e}). "
                    "Nada foi alterado. Use --no-undo para rodar sem backup."
                )
                sys.exit(1)
        from qobuz_dl.tags_progress import Progress

        tags_progress = Progress.open(
            CONFIG_PATH,
            target_dir,
            resolve_mode(
                bool(getattr(arguments, "covers_only", False)),
                bool(getattr(arguments, "tags_only", False)),
            ),
        )
        if getattr(arguments, "incremental", False):
            tags_progress.enable_skip()
        elif getattr(arguments, "resume", False):
            if tags_progress.interrupted:
                tags_progress.enable_skip()
                ui.step("Retomando a execução interrompida desta pasta...")
            else:
                ui.warn(
                    "Não há execução interrompida nesta pasta e modo: processando tudo."
                )
        elif tags_progress.interrupted and not tags_dry_run:
            ui.warn(
                "A última execução desta pasta foi interrompida. Para continuar "
                "de onde parou, rode de novo com --resume."
            )
        tags_resultado = None
        try:
            tags_resultado = await retag_directory(
                target_dir,
                tags_client,
                tags_settings,
                covers_only=bool(getattr(arguments, "covers_only", False)),
                tags_only=bool(getattr(arguments, "tags_only", False)),
                dry_run=tags_dry_run,
                journal=tags_journal_run,
                progress=tags_progress,
                force_covers=bool(getattr(arguments, "force_covers", False)),
                offline=tags_offline,
                limit=getattr(arguments, "limit", None),
                calcular_replaygain=bool(
                    getattr(arguments, "calcular_replaygain", False)
                ),
                # JSON explícito na linha de comando cala a
                # apresentação/viva do streaming; progress_json do
                # perfil (settings) não -- é do download.
                json_modo=bool(
                    getattr(arguments, "json", False)
                    or getattr(arguments, "progress_json", False)
                ),
            )
        except KeyboardInterrupt:
            ui.error("Operação interrompida manualmente pelo usuário (CTRL+C).")
            ui.warn("Os arquivos já processados estão seguros. Saindo...")
            if not tags_dry_run:
                ui.emit(
                    "  Para continuar de onde parou, rode o mesmo comando com --resume."
                )
            if tags_client is not None:
                await tags_client.close()
            sys.exit(130)
        finally:
            if tags_client is not None:
                await tags_client.close()
        # Pasta inexistente (None) ou erros por arquivo: saída 1, como o tidal.
        sys.exit(1 if tags_resultado is None or tags_resultado.get("errors") else 0)

    directory_to_use = (
        arguments.directory
        if hasattr(arguments, "directory") and arguments.directory
        else default_folder
    )
    # -d vazio/raiz: erro claro (exit 2), sem tentar criar pasta na raiz
    # do aparelho nem cair em silêncio no nome padrão. O destino pedido é
    # criado e testado antes do download; só uma falha real seleciona o
    # diretório default da plataforma, sem alterar config.ini.
    try:
        effective_path, fallback_cause = ensure_download_directory_ready(
            directory_to_use
        )
    except DirectoryNotUsable as exc:
        ui.error(f"Não há destino de download utilizável: {exc}")
        sys.exit(2)
    directory_to_use = os.fspath(effective_path)
    if fallback_cause is not None:
        ui.warn(
            f"Destino solicitado indisponível ({fallback_cause}); usando "
            f"'{directory_to_use}' somente nesta operação. config.ini não foi alterado."
        )

    settings = QobuzDLSettings.from_arguments_configparser(arguments, config)
    # --since/--before inválidos no config.ini: erro claro (exit 2) só
    # no caminho de download; tags/inspect já saíram antes daqui.
    try:
        settings.validar_datas()
    except ValueError as exc:
        print(f"Erro de configuração: {exc}", file=sys.stderr)
        sys.exit(2)
    settings.user_auth_token = token
    settings.legacy_charmap = legacy_charmap
    # [qobuz] playlist_dedupe = false desliga a limpeza de faixas duplicadas
    # entre playlist e álbum (padrão: ligada).
    settings.playlist_dedupe = config.getboolean(
        section, "playlist_dedupe", fallback=True
    )

    formats_to_validate = {
        "folder_format": getattr(arguments, "folder_format", None) or folder_format,
        "track_format": getattr(arguments, "track_format", None) or track_format,
        "fallback_folder_format": config.get(
            section, "fallback_folder_format", fallback="{artist} - {album}"
        ),
        "multiple_disc_track_format": config.get(
            section,
            "multiple_disc_track_format",
            fallback=DEFAULT_MULTIPLE_DISC_TRACK,
        ),
    }
    validate_config_formats(formats_to_validate)

    qobuz = QobuzDL(
        directory_to_use,
        getattr(arguments, "quality", None) or default_quality,
        False
        if getattr(arguments, "no_embed_art", False)
        else (getattr(arguments, "embed_art", None) or embed_art),
        ignore_singles_eps=getattr(arguments, "albums_only", False) or albums_only,
        no_m3u_for_playlists=getattr(arguments, "no_m3u", False) or no_m3u,
        quality_fallback=not (getattr(arguments, "no_fallback", False) or no_fallback),
        cover_og_quality=(
            False
            if getattr(arguments, "no_og_cover", False)
            else (getattr(arguments, "og_cover", None) or og_cover)
        ),
        no_cover=getattr(arguments, "no_cover", False) or no_cover,
        downloads_db=None
        if no_database or getattr(arguments, "no_db", False)
        else QOBUZ_DB,
        folder_format=getattr(arguments, "folder_format", None) or folder_format,
        track_format=getattr(arguments, "track_format", None) or track_format,
        smart_discography=getattr(arguments, "smart_discography", False)
        or smart_discography,
        fetch_lyrics=fetch_lyrics,
        no_lrc_files=not settings.lrc_files,
        genius_token=genius_token,
        force_english=force_english,
        no_credits=no_credits_flag,
        settings=settings,
        booklet_only=getattr(arguments, "booklet_only", False),
        blacklist=getattr(arguments, "blacklist", None) or blacklist_config,
        playlist_as_albums=getattr(arguments, "playlist_as_albums", False)
        or playlist_as_albums_config,
    )

    # A sincronização da checklist só mexe no banco local: sem login nem rede,
    # a menos que peça para atualizar os seguidos pela API.
    if (
        not _is_local_checklist_sync(arguments)
        and not _fila_so_delegados(arguments)
        and arguments.command
        not in (
            "auth",
            "login",
            "user",
            "account",
            "profile",
            "me",
            "info",
        )
    ):
        if not _tem_credenciais(email, password, token):
            if _retry_e_da_fila(arguments):
                # Item nativo fica falho com instrução; delegado segue.
                qobuz._login_falhou = "sem credenciais salvas"
            else:
                _partida.parar()
                _erro_nao_logado()
                sys.exit(1)
        else:
            _partida.fase("entrando na conta")
            try:
                await _initialize_client_with_auth_recovery(
                    qobuz,
                    CONFIG_FILE,
                    email,
                    password,
                    app_id,
                    secrets,
                    token,
                    force_english,
                )
            except Exception as exc:
                if _retry_e_da_fila(arguments):
                    qobuz._login_falhou = f"{type(exc).__name__}: {exc}"
                else:
                    _partida.parar()
                    ui.error(
                        f"Não foi possível entrar na conta ({type(exc).__name__})."
                    )
                    ui.detail(auth_failure_hint(exc))
                    ap = ui.apresentacao()
                    ap.emitir(
                        ap.comando_sugerido(
                            "qobuz-dl login", rotulo="Para entrar de novo"
                        ),
                        sempre=True,
                    )
                    sys.exit(1)
        # Biblioteca inteira (não é de uma faixa): indexa logo abaixo de "Logado"
        # e "Qualidade máxima", antes do primeiro download. Só nos comandos que
        # baixam; o resultado vale para a execução toda.
        from qobuz_dl.faixa_existente import preparar_indice
        from qobuz_dl.hooks import COMANDOS_DE_DOWNLOAD

        if arguments.command in COMANDOS_DE_DOWNLOAD and not getattr(
            qobuz, "_login_falhou", ""
        ):
            _partida.fase("indexando a biblioteca")
            await preparar_indice(qobuz.downloads_db, qobuz.directory)
        _partida.fase("lendo o link")

    from qobuz_dl import __version__ as _versao_pacote
    from qobuz_dl import hooks as _hooks

    # None (e custo zero) quando o comando não baixa ou nada foi configurado.
    _automacao = _hooks.preparar(arguments, config, section, _versao_pacote)
    # Modo Atalho do iOS (--atalho): banner de progresso + resumo em texto puro.
    try:
        _concorrencia = int(
            getattr(arguments, "max_workers", None)
            or config.get(section, "max_workers", fallback="3")
        )
    except (TypeError, ValueError):
        _concorrencia = 0
    _modo_atalho = _atalho.preparar(
        arguments,
        _versao_pacote,
        automacao_ativa=_automacao is not None,
        concorrencia=_concorrencia,
    )
    _partida.parar()  # o modo completo assume o banner (ou não há banner)
    _sessao_ok = False
    _interrompida = False
    try:
        await _handle_commands(qobuz, arguments)
        _sessao_ok = True
    except KeyboardInterrupt:
        _interrompida = True
        raise
    finally:
        await _hooks.encerrar(_automacao, _sessao_ok, _interrompida)
        await _atalho.encerrar(_modo_atalho, _sessao_ok, _interrompida)
        if hasattr(qobuz, "client") and qobuz.client:
            await qobuz.client.close()
    await update_task


def _watch_target(arguments: Any) -> str | None:
    """Pasta a observar: `--watch [PASTA]` (global) ou `lyrics --watch [PASTA]`.

    "DEFAULT" = a pasta do config.ini. None = não é para observar nada.
    """
    if getattr(arguments, "command", None) == "lyrics" and getattr(
        arguments, "lyrics_watch", False
    ):
        return getattr(arguments, "DIR", None) or "DEFAULT"
    return getattr(arguments, "watch", None) or None


def _is_local_checklist_sync(arguments: Any) -> bool:
    """True quando ``artists --sincronizar-checklist`` só precisa do banco local."""
    return (
        arguments.command in ("artists", "artist-review")
        and bool(getattr(arguments, "sincronizar_checklist", False))
        and not getattr(arguments, "atualizar_seguidos", False)
    )


def _extract_checklist_json(captured: str) -> dict | None:
    """Recupera o objeto JSON emitido pelo modo checklist, ignorando logs de startup."""
    # ui.emit_always normalmente imprime uma linha isolada; o fallback procura
    # objetos em linhas que eventualmente tenham prefixos de terminal.
    for line in reversed(captured.splitlines()):
        candidates = [line.strip()]
        start = line.find("{")
        end = line.rfind("}")
        if start >= 0 and end > start:
            candidates.append(line[start : end + 1])
        for candidate in candidates:
            try:
                value = json.loads(candidate)
            except (json.JSONDecodeError, TypeError):
                # Linha que não é JSON: segue procurando.
                continue
            if isinstance(value, dict) and ("ok" in value or "parsed" in value):
                return value
    return None


def main() -> None:
    from qobuz_dl.fdlimit import raise_open_file_limit

    raise_open_file_limit()
    # Atalhos do iOS precisa receber um único JSON válido, sem banners de login,
    # assinatura, qualidade ou mensagens do logger. O comportamento dos demais
    # comandos permanece inalterado.
    checklist_json_mode = any(
        arg == "--sincronizar-checklist" or arg.startswith("--sincronizar-checklist=")
        for arg in sys.argv[1:]
    )
    if checklist_json_mode:
        captured_out = io.StringIO()
        captured_err = io.StringIO()
        exit_code = 0
        try:
            with (
                contextlib.redirect_stdout(captured_out),
                contextlib.redirect_stderr(captured_err),
            ):
                asyncio.run(async_main())
        except KeyboardInterrupt:
            exit_code = 130
        except SystemExit as exc:
            exit_code = (
                exc.code
                if isinstance(exc.code, int)
                else (0 if exc.code is None else 1)
            )
        except Exception as exc:
            exit_code = 1
            captured_err.write(str(exc))
        finally:
            from qobuz_dl import _partida as _partida_checklist

            _partida_checklist.fechar()

        payload = _extract_checklist_json(captured_out.getvalue())
        if payload is None:
            details = captured_err.getvalue().strip()
            payload = {
                "ok": False,
                "error": details
                or "A sincronização terminou sem retornar um JSON válido.",
            }
            exit_code = exit_code or 1
        print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
        if exit_code:
            raise SystemExit(exit_code)
        return

    codigo = 0
    try:
        asyncio.run(async_main())
    except KeyboardInterrupt:
        codigo = 130
        sys.exit(130)
    except SystemExit as exc:
        codigo = (
            exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
        )
        raise
    except BaseException:
        codigo = 1
        raise
    finally:
        # Atalho: com resumo, intermediário guardado some; sem resumo
        # (erro fatal/login/uso), o guardado é o resultado.
        ui.encerrar_saida_atalho()
        # Erro inicial depois da partida fecha o banner (idempotente;
        # delegado com canal/SEM_DONE não fecha no meio da rodada).
        from qobuz_dl import _partida as _partida_main

        _partida_main.fechar()
        _armar_saida_do_atalho(codigo)


def _armar_saida_do_atalho(codigo: int) -> None:
    """Modo Atalho: se o Python não sair sozinho, sai à força (não fica no a-Shell)."""
    from qobuz_dl import vigia

    if vigia.limite_do_ambiente() > 0 and _atalho_pedido(sys.argv[1:]):
        vigia.armar_saida(codigo)


if __name__ == "__main__":
    main()
