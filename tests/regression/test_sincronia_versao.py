"""Sincronia da versão entre código, README, CHANGELOG e SKILL.md.

A versão vive em ``qobuz_dl.__version__`` (o ``pyproject.toml`` lê dela) e
é repetida à mão no cabeçalho do ``SKILL.md`` e nas seções do
``CHANGELOG.md``. Sem este teste, um bump esquecido em qualquer um dos
lugares só aparecia depois da release -- o cabeçalho do SKILL.md já ficou
em 2.7.6 com o PyPI em 2.7.8.2 (corrigido em 2026-12-20).

Regras conferidas:

- ``SKILL.md``: a versão do cabeçalho ("versão do pacote `X`") é
  exatamente ``__version__`` (§0 do próprio SKILL.md manda atualizar o
  cabeçalho quando a versão muda).
- ``CHANGELOG.md``: as seções ``## [X]`` são únicas e decrescentes; a
  mais recente é ``__version__`` ou, se ``__version__`` já foi subido
  para a próxima release, a seção *Não lançado* tem conteúdo (bump sem
  changelog é esquecimento, não release em preparo).
- ``README.md``: a versão mostrada vem do badge dinâmico do PyPI; se
  algum dia entrar uma versão escrita à mão (pin ``qobuz-dl-ultra==X``
  ou "versão X"), ela tem de ser ``__version__``.
"""

import re
from pathlib import Path

import pytest
from packaging.version import Version

import qobuz_dl

RAIZ = Path(__file__).resolve().parents[2]
VERSAO = qobuz_dl.__version__


def _ler(nome: str) -> str:
    return (RAIZ / nome).read_text(encoding="utf-8")


def test_skill_md_cabecalho_na_mesma_versao():
    achado = re.search(r"versão do pacote `([^`]+)`", _ler("SKILL.md"))
    assert achado, "cabeçalho do SKILL.md sem 'versão do pacote `X`'"
    assert achado.group(1) == VERSAO, (
        f"SKILL.md diz {achado.group(1)}, __version__ é {VERSAO}: "
        "atualize o cabeçalho (§0 do SKILL.md)"
    )


def test_changelog_secoes_unicas_e_decrescentes():
    secoes = re.findall(r"^## \[([^\]]+)\]", _ler("CHANGELOG.md"), re.MULTILINE)
    assert secoes, "CHANGELOG.md sem nenhuma seção ## [versão]"
    assert len(secoes) == len(set(secoes)), f"seção repetida no CHANGELOG: {secoes}"
    versoes = [Version(secao) for secao in secoes]
    assert versoes == sorted(versoes, reverse=True), (
        f"seções do CHANGELOG fora de ordem decrescente: {secoes}"
    )


def test_changelog_acompanha_a_versao():
    texto = _ler("CHANGELOG.md")
    secoes = re.findall(r"^## \[([^\]]+)\]", texto, re.MULTILINE)
    mais_recente = secoes[0]
    if mais_recente == VERSAO:
        return
    assert Version(VERSAO) > Version(mais_recente), (
        f"__version__ ({VERSAO}) atrás da seção mais recente do "
        f"CHANGELOG ({mais_recente})"
    )
    nao_lancado = re.search(
        r"^## Não lançado\s*$(.*?)(?=^## \[)", texto, re.MULTILINE | re.DOTALL
    )
    assert nao_lancado and re.search(r"^- ", nao_lancado.group(1), re.MULTILINE), (
        f"__version__ subiu para {VERSAO} mas a seção 'Não lançado' do "
        "CHANGELOG está vazia: registre a mudança ou renomeie a seção"
    )


@pytest.mark.parametrize(
    "padrao",
    [
        r"qobuz-dl-ultra==([0-9][0-9A-Za-z.!+*-]*)",
        r"[Vv]ersão `?([0-9]+\.[0-9]+\.[0-9]+(?:\.[0-9]+)?)`?",
    ],
)
def test_readme_sem_versao_escrita_a_mao_desatualizada(padrao):
    for achada in re.findall(padrao, _ler("README.md")):
        assert achada == VERSAO, (
            f"README.md cita a versão {achada}, __version__ é {VERSAO}"
        )


def test_readme_mostra_a_versao_pelo_badge_do_pypi():
    # Sem versão escrita à mão, quem mostra a versão é o badge dinâmico;
    # se ele sumir, o README fica sem dizer a versão atual.
    assert "img.shields.io/pypi/v/qobuz-dl-ultra" in _ler("README.md")
