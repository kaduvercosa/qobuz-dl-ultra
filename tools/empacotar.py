"""Gera um zip do projeto SEM lixo (cache, cobertura, bancos locais, .git).

Uso:
    python3 tools/empacotar.py                 # cria ../qobuz-dl-ultra.zip
    python3 tools/empacotar.py saida.zip       # nome/caminho à escolha
    python3 tools/empacotar.py --lista         # só mostra o que entraria

Com Git, vale o que está versionado (`git ls-files`), mais os arquivos novos
ainda não ignorados. Sem Git (a-Shell, por exemplo), percorre a pasta e pula
as pastas e padrões de `EXCLUIR_*`. Só biblioteca padrão.
"""

from __future__ import annotations

import fnmatch
import os
import shutil
import subprocess
import sys
import zipfile

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Pastas que nunca entram (qualquer nível).
EXCLUIR_PASTAS = {
    ".git",
    ".hypothesis",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "__pycache__",
    "htmlcov",
    ".venv",
    "venv",
    "build",
    "dist",
}
# Padrões de nome de arquivo que nunca entram.
EXCLUIR_ARQUIVOS = (
    ".coverage",
    ".coverage.*",
    "*.pyc",
    "*.bak*",
    "coverage.xml",
    "junit.xml",
    "travamento.txt",
    "saida.txt",
    ".DS_Store",
    "*.egg-info",
)


def _excluido(caminho_relativo: str) -> bool:
    partes = caminho_relativo.replace("\\", "/").split("/")
    if any(p in EXCLUIR_PASTAS or p.endswith(".egg-info") for p in partes[:-1]):
        return True
    nome = partes[-1]
    return any(fnmatch.fnmatch(nome, padrao) for padrao in EXCLUIR_ARQUIVOS)


def _pelo_git(raiz: str) -> list[str] | None:
    """Arquivos versionados + novos não ignorados; None se não há Git.

    Sem `git` no PATH (a-Shell, por exemplo) nem tenta abrir o processo: no iOS
    isso só imprime "git: command not found" no terminal.
    """
    # Variável `str` de propósito: com `sys.platform` direto, o mypy rodando
    # no iOS (a-Shell) resolve `== "ios"` como sempre verdadeiro e acusa o
    # resto da função como inalcançável.
    plataforma: str = sys.platform
    if plataforma == "ios" or shutil.which("git") is None:
        return None
    try:
        saida = subprocess.run(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            cwd=raiz,
            capture_output=True,
            check=True,
            timeout=30,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    itens = [i for i in saida.decode("utf-8", "surrogateescape").split("\0") if i]
    return itens or None


def _pelo_disco(raiz: str) -> list[str]:
    achados: list[str] = []
    for pasta, subpastas, arquivos in os.walk(raiz):
        subpastas[:] = [d for d in subpastas if d not in EXCLUIR_PASTAS]
        for nome in arquivos:
            achados.append(os.path.relpath(os.path.join(pasta, nome), raiz))
    return achados


def listar_arquivos(raiz: str = RAIZ) -> list[str]:
    """Caminhos relativos (com `/`) que entram no zip, em ordem."""
    base = _pelo_git(raiz) or _pelo_disco(raiz)
    return sorted(
        c.replace("\\", "/")
        for c in base
        if not _excluido(c) and os.path.isfile(os.path.join(raiz, c))
    )


def empacotar(destino: str, raiz: str = RAIZ) -> int:
    """Cria o zip e devolve quantos arquivos entraram."""
    arquivos = listar_arquivos(raiz)
    destino_abs = os.path.abspath(destino)
    with zipfile.ZipFile(destino_abs, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel in arquivos:
            origem = os.path.join(raiz, rel)
            if os.path.abspath(origem) == destino_abs:
                continue  # o próprio zip, se estiver dentro da pasta
            zf.write(origem, rel)
    return len(arquivos)


def main(argv: list[str]) -> int:
    if "--lista" in argv:
        for rel in listar_arquivos():
            print(rel)
        return 0
    destino = next(
        (a for a in argv if not a.startswith("-")),
        os.path.join(os.path.dirname(RAIZ), "qobuz-dl-ultra.zip"),
    )
    total = empacotar(destino)
    tamanho = os.path.getsize(destino) / 1024
    print(f"{total} arquivos, {tamanho:.0f} KB -> {destino}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
