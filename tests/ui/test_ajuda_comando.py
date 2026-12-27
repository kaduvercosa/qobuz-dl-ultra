import io
import re

import pytest

from qobuz_dl import home_screen as hs
from qobuz_dl import ui
from qobuz_dl.commands import qobuz_dl_args

ANSI = re.compile(r"\x1b\[[0-9;]*m")
LARGURAS = [24, 30, 36, 40, 46, 60, 80, 95, 96, 100, 110, 140]


def _subparsers():
    p = qobuz_dl_args()
    act = next(a for a in p._actions if a.__class__.__name__ == "_SubParsersAction")
    return dict(act.choices)


def _ajuda(parser, largura, monkeypatch):
    # `ui.raw_width()` prefere o tamanho do terminal real (TTY) e só depois lê
    # COLUMNS; por isso fixamos a largura direto, para o teste valer em
    # qualquer ambiente (CI, terminal de PC, a-Shell no iPad/iPhone).
    monkeypatch.setattr(ui, "raw_width", lambda: largura)
    monkeypatch.setenv("COLUMNS", str(largura))
    saida = io.StringIO()
    parser.print_help(file=saida)
    return saida.getvalue()


@pytest.mark.parametrize("largura", LARGURAS)
def test_nenhuma_linha_passa_da_tela(largura, monkeypatch):
    for nome, sp in _subparsers().items():
        for linha in _ajuda(sp, largura, monkeypatch).splitlines():
            assert hs._largura_visivel(linha) <= max(largura, hs.LARGURA_MIN), nome


@pytest.mark.parametrize("largura", [30, 60, 80, 100, 140])
def test_paineis_alinhados(largura, monkeypatch):
    # Painel em terminal-1 (ultra-core 0.7.0), teto LARGURA_MAX.
    caixa = min(max(largura, hs.LARGURA_MIN) - 1, hs.LARGURA_MAX)
    for nome, sp in _subparsers().items():
        for linha in _ajuda(sp, largura, monkeypatch).splitlines():
            s = linha.strip()
            if s.startswith(("│", "╭", "╰", "├")):
                assert hs._largura_visivel(s) == caixa, nome


def test_toda_opcao_aparece_na_ajuda(monkeypatch):
    for nome, sp in _subparsers().items():
        texto = ANSI.sub("", _ajuda(sp, 120, monkeypatch))
        for acao in sp._actions:
            for flag in acao.option_strings:
                assert flag in texto, (nome, flag)


def test_ajuda_traduzida_e_com_paineis(monkeypatch):
    texto = ANSI.sub("", _ajuda(_subparsers()["dl"], 80, monkeypatch))
    assert "╭─ Uso" in texto and "Opções" in texto
    assert "show this help message" not in texto


def test_ajuda_de_texto_com_quebras_nao_estoura(monkeypatch):
    # --folder-format tem um help com várias linhas e chaves {}
    texto = _ajuda(_subparsers()["dl"], 34, monkeypatch)
    assert "{album_artist}" in ANSI.sub("", texto)


PROIBIDOS = {
    "SOURCE", "DIRECTORY", "PATTERN", "DATE", "PATH", "PREFIX", "FORMAT",
    "QUERY", "FILTER_LABEL", "BLACKLIST", "DELAY", "TYPE", "NAME", "TARGET",
    "int", "[DIR]",
}  # fmt: skip


def test_rotulos_das_opcoes_em_portugues(monkeypatch):
    import argparse

    for nome, sp in _subparsers().items():
        f = sp._get_formatter()
        for a in sp._actions:
            if isinstance(a, (argparse._HelpAction, argparse._SubParsersAction)):
                continue
            if a.nargs == 0:
                continue
            padrao = (
                f._get_default_metavar_for_optional(a)
                if a.option_strings
                else f._get_default_metavar_for_positional(a)
            )
            rotulo = f._format_args(a, padrao)
            palavras = set(rotulo.replace("[", " ").replace("]", " ").split())
            assert not (palavras & PROIBIDOS), (nome, rotulo)


@pytest.mark.parametrize("comando", ["dl", "interactive"])
def test_chaves_de_formato_em_painel_proprio(comando, monkeypatch):
    from qobuz_dl.commands import CHAVES_FAIXA, CHAVES_PASTA

    texto = ANSI.sub("", _ajuda(_subparsers()[comando], 100, monkeypatch))
    assert "Chaves de formato" in texto
    # a lista aparece só no painel, não repetida na descrição de -ff/-tf
    assert texto.count("album_genre") == 1
    for chave in CHAVES_PASTA.split(", ") + CHAVES_FAIXA.split(", "):
        assert chave in texto, chave


def test_chaves_de_formato_no_formato_antigo(monkeypatch):
    texto = _subparsers()["dl"]._ajuda_argparse()
    assert "Chaves de formato" in texto and "album_genre" in texto


# ---------------------------------------------------------------------------
# Inventário parser x ajuda: toda flag uma vez, descrição curta, sem texto
# grande em nenhuma tela (home, raiz, comando, alias).
# ---------------------------------------------------------------------------
def _parser_e_comandos():
    import argparse

    p = qobuz_dl_args()
    act = next(a for a in p._actions if isinstance(a, argparse._SubParsersAction))
    comandos = {ca.dest: act.choices[ca.dest] for ca in act._choices_actions}
    aliases = {nome: sp for nome, sp in act.choices.items() if nome not in comandos}
    return p, act, comandos, aliases


def test_inventario_toda_flag_uma_vez_com_descricao_curta():
    import argparse
    from collections import Counter

    p, _act, comandos, _aliases = _parser_e_comandos()
    assert len(comandos) == 31
    for nome, parser in [("raiz", p), *comandos.items()]:
        opcoes = [
            opcao
            for acao in parser._actions
            if acao.help is not argparse.SUPPRESS
            for opcao in acao.option_strings
        ]
        repetidas = [op for op, n in Counter(opcoes).items() if n > 1]
        assert not repetidas, (nome, repetidas)
        for acao in parser._actions:
            if isinstance(acao, (argparse._HelpAction, argparse._SubParsersAction)):
                continue
            assert acao.help and acao.help is not argparse.SUPPRESS, (nome, acao.dest)
            assert len(acao.help) <= 100, (nome, acao.option_strings, acao.help)


def test_inventario_descricoes_de_comando_curtas_e_com_exemplo():
    _p, act, comandos, aliases = _parser_e_comandos()
    for ca in act._choices_actions:
        assert ca.help and len(ca.help) <= 70, (ca.dest, ca.help)
        descricao = comandos[ca.dest].description or ""
        assert descricao and len(descricao) <= 140, (ca.dest, descricao)
        uso, exemplo = hs.EXEMPLOS[ca.dest]
        assert len(uso) <= 60 and len(exemplo) <= 60, (ca.dest, uso, exemplo)
    # Alias é o mesmo parser do comando canônico: mesma ajuda, sem duplicar.
    for nome, sp in aliases.items():
        assert sp in comandos.values(), nome


def test_inventario_home_cobre_todos_os_comandos_uma_vez():
    from qobuz_dl.cli import _COMMAND_DESCRIPTIONS_PT, _extract_global_flags

    p, _act, comandos, _aliases = _parser_e_comandos()
    assert set(_COMMAND_DESCRIPTIONS_PT) == set(comandos)
    assert all(len(d) <= 90 for d in _COMMAND_DESCRIPTIONS_PT.values())
    # Flags globais da home com valor no rótulo (cabe no iPhone).
    rotulos = [rotulo for rotulo, _dest, _help in _extract_global_flags(p)]
    for esperado in (
        "--ui MODO",
        "--log-level NIVEL",
        "--perfil, --profile NOME",
        "--proxy URL",
    ):
        assert esperado in rotulos
    assert len(rotulos) == len(set(rotulos))


def test_inventario_fontes_de_letra_em_painel_proprio(monkeypatch):
    # A lista de provedores sai uma vez, na ordem da cascata, no fim da
    # ajuda de quem aceita --provedor (download e lyrics).
    for comando in (
        "dl",
        "search",
        "lucky",
        "sync-playlist",
        "sync-favorites",
        "lyrics",
    ):
        texto = ANSI.sub("", _ajuda(_subparsers()[comando], 80, monkeypatch))
        assert "Fontes de letra (--provedor)" in texto, comando
        assert texto.count("megalobiz") == 1, comando
        assert "qobuz, lrcred, betterlyrics, binilyrics, musixmatch" in " ".join(
            texto.replace("│", " ").split()
        ), comando


def test_inventario_grupos_de_download_sem_outras(monkeypatch):
    # Nenhuma flag de download cai no grupo genérico "Outras" (só o -h).
    for comando in ("dl", "search", "lucky", "sync-playlist", "sync-favorites"):
        texto = ANSI.sub("", _ajuda(_subparsers()[comando], 80, monkeypatch))
        secao = texto.split("Opções · Outras", 1)[1].split("╭─", 1)[0]
        flags = re.findall(r"│\s+(-{1,2}[\w-]+)", secao)
        assert flags == ["-h"], (comando, flags)


def test_nenhuma_ajuda_com_porcento_solteiro():
    """`%` solto na ajuda quebra a montagem do parser no Python 3.14
    (argparse valida a formatação em add_argument): escreva "por cento"
    ou escape como %%. Regressão do apontamento do devin na PR #140."""
    parser, _act, comandos, _aliases = _parser_e_comandos()
    for nome, sub in comandos.items():
        for acao in sub._actions:
            ajuda = acao.help or ""
            assert "%" not in ajuda.replace("%%", ""), (
                nome,
                acao.option_strings,
                ajuda,
            )
    for acao in parser._actions:
        ajuda = acao.help or ""
        assert "%" not in ajuda.replace("%%", ""), (acao.option_strings, ajuda)
