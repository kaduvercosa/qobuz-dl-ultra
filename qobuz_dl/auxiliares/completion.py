# ==============================================================================
# MÓDULO: completion.py (QOBUZ-DL-ULTRA)
# DESCRIÇÃO: Comando `qobuz-dl completion [bash|zsh|fish]`: imprime o script de
#   autocompletar do shell (Tab completa comandos, opções e valores fechados).
#   O script é GERADO do parser real (`commands.qobuz_dl_args`), então comando
#   ou opção nova aparece sozinho: não há lista para manter à mão.
#
#     eval "$(qobuz-dl completion bash)"            # ~/.bashrc
#     eval "$(qobuz-dl completion zsh)"             # ~/.zshrc
#     qobuz-dl completion fish | source             # ~/.config/fish/config.fish
#
# DECISÕES:
#   - O zsh usa o `bashcompinit` (mesma função do bash): um gerador a menos.
#   - Só completa nomes (comandos, opções, valores fechados). Pastas e arquivos
#     ficam com o completar padrão do shell (`-o default`).
#   - Vale para `qobuz-dl` e para o alias `qdl`.
#   - Só biblioteca padrão; a saída é só o script (nada mais no stdout).
#
# ONDE PROCURAR quando precisar mexer em algo:
#   - O que é lido do parser   -> `coletar`
#   - Um shell                 -> `_bash`, `_fish`
# ==============================================================================
from __future__ import annotations

import argparse
import re
from typing import Any, Optional

SHELLS = ("bash", "zsh", "fish", "powershell", "pwsh")
PROGRAMAS = ("qobuz-dl", "qdl")


def _opcoes_de(parser: argparse.ArgumentParser) -> dict[str, Any]:
    """Opções (com `-`), valores fechados e posicionais com escolhas de UM parser."""
    flags: list[tuple[str, str]] = []  # (opção, ajuda curta)
    valores: dict[str, list[str]] = {}
    posicionais: list[str] = []
    for acao in parser._actions:
        if isinstance(acao, argparse._SubParsersAction):
            continue
        if acao.help == argparse.SUPPRESS and not acao.option_strings:
            continue
        ajuda = _ajuda_curta(acao.help)
        if acao.option_strings:
            for opcao in acao.option_strings:
                flags.append((opcao, ajuda))
                if acao.choices:
                    valores[opcao] = [str(c) for c in acao.choices]
        elif acao.choices:
            posicionais.extend(str(c) for c in acao.choices)
    return {"flags": flags, "valores": valores, "posicionais": posicionais}


def _ajuda_curta(texto: Any, limite: int = 70) -> str:
    """Primeira frase da ajuda, sem formatação do argparse, curta e sem aspas."""
    if not texto or texto == argparse.SUPPRESS:
        return ""
    limpo = re.sub(r"%\([a-z_]+\)s", "", str(texto))
    limpo = re.sub(r"\s+", " ", limpo).strip()
    limpo = limpo.split(". ")[0].rstrip(".")
    limpo = limpo.replace("'", "").replace('"', "").replace("`", "").replace("$", "")
    if len(limpo) > limite:
        limpo = limpo[: limite - 1].rstrip() + "…"
    return limpo


def coletar(parser: argparse.ArgumentParser) -> dict[str, Any]:
    """Estrutura neutra de comandos/opções, lida do parser.

    ``{"globais": {...}, "comandos": [{"nomes": [...], "ajuda": str, **opcoes}]}``
    Apelidos (``cfg`` de ``config``) ficam juntos em ``nomes``.
    """
    globais = _opcoes_de(parser)
    comandos: list[dict[str, Any]] = []
    sub = next(
        (a for a in parser._actions if isinstance(a, argparse._SubParsersAction)), None
    )
    if sub is not None:
        ajudas = {a.dest: _ajuda_curta(a.help) for a in sub._choices_actions}
        vistos: list[int] = []
        for nome, sp in sub.choices.items():
            if id(sp) in vistos:
                continue
            vistos.append(id(sp))
            nomes = [n for n, p in sub.choices.items() if p is sp]
            comandos.append(
                {"nomes": nomes, "ajuda": ajudas.get(nome, ""), **_opcoes_de(sp)}
            )
    return {"globais": globais, "comandos": comandos}


def _palavras(op: dict[str, Any]) -> str:
    achados = [f for f, _ in op["flags"]] + list(op["posicionais"])
    return " ".join(dict.fromkeys(achados))


def _bash(dados: dict[str, Any]) -> str:
    comandos = dados["comandos"]
    todos = [n for c in comandos for n in c["nomes"]]
    linhas = [
        "# Autocompletar do qobuz-dl (gerado por `qobuz-dl completion bash`)",
        "_qobuz_dl_completar() {",
        "    local cur prev cmd w",
        '    cur="${COMP_WORDS[COMP_CWORD]}"',
        '    prev="${COMP_WORDS[COMP_CWORD-1]}"',
        '    cmd=""',
        '    for w in "${COMP_WORDS[@]:1:$((COMP_CWORD-1))}"; do',
        '        case "$w" in',
        f"            {'|'.join(todos)}) cmd=$w; break ;;",
        "        esac",
        "    done",
        "    COMPREPLY=()",
        '    case "$cmd:$prev" in',
    ]
    for c in comandos:
        for opcao, valores in c["valores"].items():
            padrao = "|".join(f"{n}:{opcao}" for n in c["nomes"])
            linhas.append(
                f'        {padrao}) COMPREPLY=($(compgen -W "{" ".join(valores)}" -- "$cur")); return 0 ;;'
            )
    for opcao, valores in dados["globais"]["valores"].items():
        linhas.append(
            f'        *:{opcao}) COMPREPLY=($(compgen -W "{" ".join(valores)}" -- "$cur")); return 0 ;;'
        )
    linhas += ["    esac", '    case "$cmd" in']
    for c in comandos:
        linhas.append(
            f'        {"|".join(c["nomes"])}) COMPREPLY=($(compgen -W "{_palavras(c)}" -- "$cur")) ;;'
        )
    globais = _palavras(dados["globais"])
    linhas += [
        f'        *) COMPREPLY=($(compgen -W "{" ".join(todos)} {globais}" -- "$cur")) ;;',
        "    esac",
        "    return 0",
        "}",
    ]
    # `-o default` devolve ao shell o completar de pastas e arquivos.
    linhas.append("complete -o default -F _qobuz_dl_completar " + " ".join(PROGRAMAS))
    return "\n".join(linhas) + "\n"


def _zsh(dados: dict[str, Any]) -> str:
    cabeca = (
        "# Autocompletar do qobuz-dl (gerado por `qobuz-dl completion zsh`)\n"
        "autoload -U +X bashcompinit && bashcompinit\n"
    )
    return cabeca + _bash(dados)


def _fish(dados: dict[str, Any]) -> str:
    """Um bloco só, repetido para `qobuz-dl` e `qdl` por um laço do próprio fish."""
    linhas = [
        "# Autocompletar do qobuz-dl (gerado por `qobuz-dl completion fish`)",
        f"for prog in {' '.join(PROGRAMAS)}",
    ]
    for c in dados["comandos"]:
        for nome in c["nomes"]:
            linhas.append(
                f"complete -c $prog -f -n '__fish_use_subcommand' -a '{nome}' -d '{c['ajuda']}'"
            )
    for opcao, ajuda in dados["globais"]["flags"]:
        linhas.append(_fish_opcao("", opcao, ajuda, dados["globais"]["valores"]))
    for c in dados["comandos"]:
        cond = f"-n '__fish_seen_subcommand_from {' '.join(c['nomes'])}'"
        for opcao, ajuda in c["flags"]:
            linhas.append(_fish_opcao(cond, opcao, ajuda, c["valores"]))
        if c["posicionais"]:
            linhas.append(
                f"complete -c $prog -f {cond} -a '{' '.join(c['posicionais'])}'"
            )
    linhas.append("end")
    return "\n".join(linhas) + "\n"


def _fish_opcao(
    cond: str, opcao: str, ajuda: str, valores: dict[str, list[str]]
) -> str:
    if opcao.startswith("--"):
        flag = f"-l {opcao[2:]}"
    elif len(opcao) == 2:
        flag = f"-s {opcao[1:]}"
    else:  # opção curta longa, como -sc
        flag = f"-o {opcao[1:]}"
    esc = f" -d '{ajuda}'" if ajuda else ""
    escolhas = f" -x -a '{' '.join(valores[opcao])}'" if opcao in valores else ""
    return f"complete -c $prog {cond} {flag}{escolhas}{esc}".replace("  ", " ")


def _powershell(dados: dict[str, Any]) -> str:
    """Register-ArgumentCompleter para PowerShell/pwsh (Windows e Termux não)."""
    comandos = dados["comandos"]
    todos = [n for c in comandos for n in c["nomes"]]
    linhas = [
        "# Autocompletar do qobuz-dl (gerado por `qobuz-dl completion powershell`)",
        "# Cole no $PROFILE: qobuz-dl completion powershell | Out-String | Invoke-Expression",
        "$script:QobuzDlComandos = @(" + ", ".join(f"'{n}'" for n in todos) + ")",
        "$script:QobuzDlOpcoes = @{",
    ]
    for c in comandos:
        palavras = _palavras(c).split()
        for nome in c["nomes"]:
            linhas.append(
                f"    '{nome}' = @(" + ", ".join(f"'{w}'" for w in palavras) + ")"
            )
    globais = _palavras(dados["globais"]).split()
    linhas += [
        "}",
        "$script:QobuzDlGlobais = @(" + ", ".join(f"'{w}'" for w in globais) + ")",
        "Register-ArgumentCompleter -Native -CommandName qobuz-dl,qdl -ScriptBlock {",
        "    param($wordToComplete, $commandAst, $cursorPosition)",
        "    $palavras = @($commandAst.CommandElements | ForEach-Object { $_.Extent.Text })",
        "    $cmd = $palavras | Where-Object { $script:QobuzDlComandos -contains $_ } | Select-Object -First 1",
        "    $candidatos = if ($cmd) { $script:QobuzDlOpcoes[$cmd] } else { $script:QobuzDlComandos + $script:QobuzDlGlobais }",
        '    $candidatos | Where-Object { $_ -like "$wordToComplete*" } | ForEach-Object {',
        "        [System.Management.Automation.CompletionResult]::new($_, $_, 'ParameterValue', $_)",
        "    }",
        "}",
    ]
    return "\n".join(linhas) + "\n"


def gerar(shell: str, parser: Optional[argparse.ArgumentParser] = None) -> str:
    """Texto do script de autocompletar (bash, zsh, fish, powershell/pwsh)."""
    if shell not in SHELLS:
        raise ValueError(f"shell desconhecido: {shell!r} (use {', '.join(SHELLS)})")
    if parser is None:
        from qobuz_dl.commands import qobuz_dl_args

        parser = qobuz_dl_args()
    dados = coletar(parser)
    return {
        "bash": _bash,
        "zsh": _zsh,
        "fish": _fish,
        "powershell": _powershell,
        "pwsh": _powershell,
    }[shell](dados)


def cmd_completion(args: Any) -> int:
    """Executa ``completion``; devolve o código de saída."""
    from qobuz_dl import ui

    shell = getattr(args, "shell", None) or "bash"
    try:
        texto = gerar(shell)
    except ValueError as erro:
        ui.error(str(erro))
        return 2
    ui.emit_always(texto.rstrip("\n"))
    return 0
