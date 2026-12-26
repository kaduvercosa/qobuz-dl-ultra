# ============================================================================
# home_screen.py -- tela inicial, ajuda de comando e doctor (shim, Fase 4)
#
# O desenho dos painéis vive no núcleo (`ultra_core.ui.paineis`:
# render_home/render_ajuda_comando/render_doctor/render_aviso_update, o
# mesmo desenho do tidal-dl-ultra). Aqui ficam só os dados deste programa:
# USO/EXEMPLO de cada comando (EXEMPLOS), início rápido, dicas e os grupos
# de opções da ajuda de download -- comandos e flags continuam vindo do
# parser real, então comando novo aparece sozinho.
#
# As assinaturas históricas (cor/destaque/mudo/reset/negrito) são mantidas
# e traduzidas para um TerminalUI do núcleo; o ANSI dos painéis pode
# diferir do desenho antigo (borda/título), o texto sem cor é o mesmo.
# ============================================================================
from __future__ import annotations

import re
import unicodedata
from typing import Any

from ultra_core.ui.cor import (
    AMARELO,
    CINZA,
    ESMAECIDO,
    NEGRITO,
    VERDE,
    VERMELHO,
    Accent,
)
from ultra_core.ui.paineis import (
    ComandoInfo,
)
from ultra_core.ui.paineis import (
    render_ajuda_comando as _render_ajuda_nucleo,
)
from ultra_core.ui.paineis import (
    render_aviso_update as _render_aviso_nucleo,
)
from ultra_core.ui.paineis import (
    render_doctor as _render_doctor_nucleo,
)
from ultra_core.ui.paineis import (
    render_home as _render_home_nucleo,
)
from ultra_core.ui.terminal import BOX_RULE, TerminalUI
from ultra_core.ui.texto import quebrar_linhas

from qobuz_dl import ui

# Largura pela ponte de utilidades (núcleo > wcwidth > reserva local).
from qobuz_dl.auxiliares.utilidades import largura_texto as largura_celulas

PROG = "qobuz-dl"
LARGURA_MAX = 110
LARGURA_MIN = 24
LARGURA_TABELA = 96

# nome -> (uso, exemplo). O prefixo "qobuz-dl " é acrescentado na tela.
EXEMPLOS = {
    "dl": (
        "dl [opções] <URL ou arquivo.txt>",
        'dl "https://play.qobuz.com/album/..." -q 27',
    ),
    "search": ("search [-l N] [-sd]", "search -l 30 -sd"),
    "lucky": (
        "lucky [-t TIPO] [-n N] <busca>",
        'lucky -t album -n 1 "Daft Punk Discovery"',
    ),
    "lyrics": ("lyrics [DIR]", "lyrics ~/Music"),
    "tags": (
        "tags [--calcular-replaygain] [--dry-run] [DIR]",
        "tags --offline --calcular-replaygain --dry-run ~/Music",
    ),
    "organize": (
        "organize [--dry-run] [--show-files] [--undo [ID]] [DIR]",
        "organize --dry-run --show-files ~/Music",
    ),
    "sync-playlist": (
        "sync-playlist [-y] [-d PASTA] <URL>",
        'sp "https://play.qobuz.com/playlist/12345" -d ~/Music/Mix',
    ),
    "sync-favorites": (
        "sync-favorites [--dry-run] [--download-new] [--limit N]",
        "sf --dry-run",
    ),
    "artists": (
        "artists [--modo alfabetica|sorteio] [--sem-sincronizar]",
        "artists --modo sorteio",
    ),
    "scan": ("scan [opções] [DIR]", "scan ~/Music --dry-run"),
    "library": ("library [ação] [opções]", "library missing --limit 20"),
    "doctor": ("doctor [--fix] [--json]", "doctor"),
    "config": (
        "config [show|path|get|set|reset|completar|perfis|preferencias] [CHAVE] [VALOR]",
        "config preferencias",
    ),
    "duplicates": (
        "duplicates [PASTA] [--mover | --desfazer | --historico]",
        "duplicates ~/Music --mover",
    ),
    "cleanup": ("cleanup [PASTA] [--apagar] [--idade HORAS]", "cleanup --apagar"),
    "fila": (
        "fila [adicionar|listar|nome|repetir|retry|limpar|baixar|remover] [LINK ...]",
        "fila retry",
    ),
    "adicionar": (
        "adicionar LINK [LINK ...] [--simular] [flags de download]",
        'adicionar "LINK"',
    ),
    "update": ("update [--check] [-y]", "update --check"),
    "completion": ("completion [bash|zsh|fish|powershell]", "completion bash"),
    "hooks": ("hooks exemplos", "hooks exemplos"),
    "sync-db": ("sync-db [PASTA]", "sync-db ~/Music"),
    "watch": ("watch [PASTA]", "watch ~/Music"),
    "retry": ("retry [N|PASTA] [--atalho] [--simular]", "retry --atalho"),
    "import-playlist": (
        "import-playlist [-n NOME] [--auto] <URL ou arquivo>",
        'ip lista.csv -n "Meu Mix" --auto',
    ),
    "export-playlist": (
        "export-playlist <URL_QOBUZ> --output <ARQUIVO.json>",
        "export-playlist https://play.qobuz.com/playlist/12345 -o mix.json",
    ),
    "tidal-login": (
        "tidal-login [--client-id ID]",
        "tidal-login --client-id SEU_CLIENT_ID",
    ),
    "tidal-logout": ("tidal-logout", "tidal-logout"),
    "stats": ("stats [--artistas]", "stats --artistas"),
    "inspect": (
        "inspect [opções] [ARQUIVO_OU_PASTA]",
        "inspect ~/Music/faixa.flac --completo",
    ),
    "auth": ("auth [--oauth|-l]", "auth"),
    "login": ("login [--manual]", "login"),
    "logout": ("logout", "logout"),
    "user": ("user [--json]", "user"),
}

INICIO_RAPIDO = [
    ("1", f"{PROG} login", "entra na conta Qobuz"),
    ("2", f"{PROG} dl <URL do Qobuz>", "baixa"),
    ("3", f"{PROG} doctor", "se algo não funcionar"),
]

DICAS = [
    (f"{PROG} <comando> --help", "todas as opções do comando"),
    (
        f"{PROG} config get quality",
        "lê uma chave do config.ini (set/completar também)",
    ),
]

SEP = None  # marcador de linha horizontal dentro de um painel (histórico)

_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _largura_visivel(texto: str) -> int:
    return largura_celulas(texto)


def _cortar(texto: str, largura: int) -> str:
    if _largura_visivel(texto) <= largura:
        return texto
    saida, usado = "", 0
    for ch in texto:
        w = 0 if unicodedata.combining(ch) else _largura_visivel(ch)
        if usado + w > largura - 1:
            break
        saida, usado = saida + ch, usado + w
    return saida + "…"


def _quebrar(texto: str, largura: int) -> list:
    """Quebra por palavras; palavras maiores que a linha são partidas."""
    largura = max(1, largura)
    palavras = []
    for p in texto.split():
        while _largura_visivel(p) > largura:
            palavras.append(p[:largura])
            p = p[largura:]
        palavras.append(p)
    linhas, atual = [], ""
    for palavra in palavras:
        teste = f"{atual} {palavra}".strip()
        if _largura_visivel(teste) <= largura:
            atual = teste
        else:
            if atual:
                linhas.append(atual)
            atual = palavra
    if atual:
        linhas.append(atual)
    return linhas or [""]


class _AccentFixo(Accent):
    """Accent cujo escape é o `destaque` histórico recebido por parâmetro."""

    _escape_fixo: str = ""

    @property
    def escape(self) -> str:
        return self._escape_fixo if self.cor else ""


class _TerminalPainel(TerminalUI):
    """Terminal do núcleo com as cores históricas dos painéis daqui.

    Bordas sempre arredondadas (unicode ligado), como o desenho antigo,
    mesmo quando o resto do programa está em ASCII.
    """

    def __init__(
        self,
        cor: bool,
        destaque: str,
        mudo: str,
        reset: str,
        negrito: str,
        verde: str = "",
        amarelo: str = "",
        vermelho: str = "",
    ) -> None:
        super().__init__(cor=cor, unicode=True)
        self._destaque = destaque
        self._mapa = {
            CINZA: mudo,
            ESMAECIDO: mudo,
            NEGRITO: negrito,
            "\033[0m": reset,
            VERDE: verde,
            AMARELO: amarelo,
            VERMELHO: vermelho,
        }

    @property
    def accent(self) -> Accent:
        accent = _AccentFixo(cor=self.cor_ligada)
        accent._escape_fixo = self._destaque
        return accent

    def c(self, codigo: str) -> str:
        return self._mapa.get(codigo, codigo) if self.cor_ligada else ""

    def caixa(
        self,
        titulo: Any,
        linhas: Any,
        cols: Any = None,
        cor_borda: Any = None,
        largura_exata: Any = None,
        neutro: bool = False,
    ) -> list:
        # A caixa do núcleo tem piso de 31 colunas (BOX_MIN dos headers);
        # os painéis daqui sempre couberam em 24 (celular estreito). Este
        # adaptador mantém o piso e o ANSI históricos (borda muda, título
        # no destaque sem negrito); o conteúdo vem dos render_* do núcleo.
        # neutro=True (home/ajuda): bordas e título na cor padrão do
        # terminal -- lá só os comandos levam accent. Doctor segue como era.
        total = (
            int(largura_exata)
            if largura_exata is not None
            else self.largura_caixa(cols)
        )
        interno = total - 4
        mudo = "" if neutro else self.c(CINZA)
        reset = self.c("\033[0m")
        dest = "" if neutro else self.accent.escape

        def envolver(codigo: str, texto: str) -> str:
            return f"{codigo}{texto}{reset}" if codigo else texto

        topo_txt = f" {_cortar(str(titulo), max(1, total - 6))} "
        falta = max(0, total - 3 - _largura_visivel(topo_txt))
        saida = [
            envolver(mudo, "╭─")
            + envolver(dest, topo_txt)
            + envolver(mudo, "─" * falta + "╮")
        ]
        for linha in linhas:
            if linha is BOX_RULE:
                saida.append(envolver(mudo, "├" + "─" * (total - 2) + "┤"))
                continue
            texto = str(linha)
            partes = (
                quebrar_linhas(texto, interno)
                if _largura_visivel(texto) > interno
                else [texto]
            )
            for parte in partes:
                pad = " " * max(0, interno - _largura_visivel(parte))
                saida.append(envolver(mudo, "│ ") + parte + pad + envolver(mudo, " │"))
        saida.append(envolver(mudo, "╰" + "─" * (total - 2) + "╯"))
        return saida


def _terminal(
    cor: bool, destaque: str, mudo: str, reset: str, negrito: str, **cores: str
) -> _TerminalPainel:
    return _TerminalPainel(cor, destaque, mudo, reset, negrito, **cores)


def _normalizar(comandos: Any) -> list:
    """Aceita dicts ou tuplas (nome, aliases, descrição[, uso[, exemplo]])."""
    saida = []
    for c in comandos:
        if isinstance(c, dict):
            d = dict(c)
        else:
            c = tuple(c) + (None,) * (5 - len(c))
            d = {
                "nome": c[0],
                "aliases": c[1],
                "desc": c[2],
                "uso": c[3],
                "exemplo": c[4],
            }
        uso_ex = EXEMPLOS.get(d["nome"], (None, None))
        d["uso"] = uso_ex[0] or d.get("uso") or d["nome"]
        d["exemplo"] = d.get("exemplo") or uso_ex[1]
        d["aliases"] = d.get("aliases") or ""
        d["desc"] = d.get("desc") or ""
        saida.append(d)
    return saida


def render_aviso_update(
    atual: str,
    nova: str,
    largura: int | None = None,
    cor: bool = True,
    destaque: str = "\033[36m",
    mudo: str = "\033[2m",
    reset: str = "\033[0m",
    negrito: str = "\033[1m",
    comando: str = "pip install -U qobuz-dl-ultra",
) -> str:
    """Uma linha centralizada avisando que há versão nova (tela inicial)."""
    if largura is None:
        largura = ui.raw_width(fallback=(100, 24))
    return _render_aviso_nucleo(
        atual,
        nova,
        comando=comando,
        largura=largura,
        terminal=_terminal(cor, destaque, mudo, reset, negrito),
    )


def render_home(
    comandos: Any,
    flags: Any = (),
    largura: int | None = None,
    cor: bool = True,
    destaque: str = "\033[36m",
    mudo: str = "\033[2m",
    reset: str = "\033[0m",
    negrito: str = "\033[1m",
) -> str:
    """Painéis da tela inicial (sem logo) como string, pelo núcleo."""
    if largura is None:
        largura = ui.raw_width(fallback=(100, 24))
    cmds = [
        ComandoInfo(
            nome=d["nome"],
            descricao=d["desc"],
            aliases=d["aliases"],
            uso=d["uso"],
            exemplo=d["exemplo"] or "",
        )
        for d in _normalizar(comandos)
    ]
    return _render_home_nucleo(
        PROG,
        cmds,
        flags=list(flags),
        inicio_rapido=INICIO_RAPIDO,
        dicas=DICAS,
        largura=largura,
        terminal=_terminal(cor, destaque, mudo, reset, negrito),
    )


def render_checks(
    titulo: str,
    itens: Any,
    acoes: Any = (),
    resumo: str = "",
    largura: int | None = None,
    cor: bool = True,
    destaque: str = "\033[36m",
    mudo: str = "\033[2m",
    reset: str = "\033[0m",
    negrito: str = "\033[1m",
    verde: str = "\033[32m",
    amarelo: str = "\033[33m",
    vermelho: str = "\033[31m",
) -> str:
    """Painéis de um diagnóstico (doctor), pelo núcleo."""
    if largura is None:
        largura = ui.raw_width(fallback=(100, 24))
    return _render_doctor_nucleo(
        titulo,
        list(itens),
        acoes=list(acoes),
        resumo=resumo,
        largura=largura,
        terminal=_terminal(
            cor,
            destaque,
            mudo,
            reset,
            negrito,
            verde=verde,
            amarelo=amarelo,
            vermelho=vermelho,
        ),
    )


# Comandos que baixam (dl, interactive, lucky...) compartilham dezenas de opções.
# Para a ajuda não virar uma lista única e embaralhada, elas saem em grupos, na
# ordem em que costumam ser usadas: primeiro O QUE baixar, depois a qualidade,
# onde salvar, capa, letras, tags. A chave é a opção longa (a primeira "--xxx").
GRUPOS_DOWNLOAD = [
    (
        "Busca e seleção",
        [
            "--type",
            "--number",
            "--limit",
            "--sort-date",
            "--filter-label",
            "--since",
            "--before",
            "--albums-only",
            "--blacklist",
            "--smart-discography",
            "--playlist-as-albums",
        ],
    ),
    (
        "Qualidade e execução",
        [
            "--quality",
            "--no-fallback",
            "--verify-download",
            "--dry-run",
            "--tag-only",
            "--no-db",
            "--max-workers",
            "--segment-workers",
            "--delay",
            "--progress-json",
            "--check-storage",
            "--no-check-storage",
            "--limit-rate",
        ],
    ),
    (
        "Pastas e nomes",
        [
            "--directory",
            "--folder-format",
            "--fallback-folder-format",
            "--track-format",
            "--multiple-disc-prefix",
            "--multiple-disc-one-dir",
            "--multiple-disc-track-format",
            "--no-m3u",
            "--no-sentinel",
        ],
    ),
    (
        "Capa",
        [
            "--embed-art",
            "--og-cover",
            "--no-cover",
            "--embedded-art-size",
            "--saved-art-size",
        ],
    ),
    (
        "Letras",
        [
            "--no-lyrics",
            "--no-embed-lyrics",
            "--no-lrc-files",
            "--provedor",
            "--only-synced-lyrics",
            "--no-only-synced-lyrics",
            "--lyrics-word-sync",
            "--lyrics-auto-translation",
        ],
    ),
    (
        "Tags e metadados",
        [
            "--multi-tags",
            "--no-multi-tags",
            "--continuous-track-numbers",
            "--musicbrainz",
            "--native-lang",
            "--no-*-tag",  # as demais --no-<campo>-tag, na ordem em que aparecem
        ],
    ),
    ("Créditos e encarte", ["--no-credits", "--with-credits", "--booklet-only"]),
]
GRUPO_OUTRAS = "Outras"


def _chave_opcao(flag: str) -> str:
    """Opção longa de '-q, --quality int' -> '--quality' (ou a 1ª opção se não houver)."""
    partes = [p.strip(",") for p in flag.replace("[", " ").split() if p.startswith("-")]
    longas = [p for p in partes if p.startswith("--")]
    return (longas or partes or [flag])[0]


def agrupar_opcoes(opcoes) -> list:
    """Divide as opções de um comando de download em grupos ordenados.

    Devolve [(titulo, [(flag, descricao), ...]), ...]. Opções que não estão na
    tabela (novas, ou -h) vão para "Outras opções", no fim: nada se perde.
    """
    por_chave: dict[str, list] = {}
    for item in opcoes:
        por_chave.setdefault(_chave_opcao(item[0]), []).append(item)
    usadas = set()
    grupos = []
    for titulo, chaves in GRUPOS_DOWNLOAD:
        itens = []
        for chave in chaves:
            if chave == "--no-*-tag":
                for k, v in por_chave.items():
                    if k.startswith("--no-") and k.endswith("-tag") and k not in usadas:
                        itens += v
                        usadas.add(k)
            elif chave in por_chave and chave not in usadas:
                itens += por_chave[chave]
                usadas.add(chave)
        if itens:
            grupos.append((titulo, itens))
    resto = [i for k, v in por_chave.items() if k not in usadas for i in v]
    if resto:
        grupos.append((GRUPO_OUTRAS, resto))
    return grupos


def _ajuda_por_ultimo(itens: list) -> list:
    """Põe `-h, --help` no fim da lista (ele é só um lembrete, não uma opção de uso)."""
    ajuda = [i for i in itens if _chave_opcao(i[0]) in ("--help", "-h")]
    return [i for i in itens if i not in ajuda] + ajuda


def render_ajuda_comando(
    uso: str,
    descricao: str,
    grupos: Any,
    exemplo: str = "",
    largura: int | None = None,
    cor: bool = True,
    destaque: str = "\033[36m",
    mudo: str = "\033[2m",
    reset: str = "\033[0m",
    negrito: str = "\033[1m",
) -> str:
    """Ajuda de UM comando (`qobuz-dl <comando> -h`) nos painéis do núcleo.

    O grupo genérico "Opções" dos comandos de download é repartido por
    assunto aqui (a tabela nomeia as flags deste programa); o desenho é
    do núcleo.
    """
    if largura is None:
        largura = ui.raw_width(fallback=(100, 24))
    finais: list = []
    for titulo, itens in grupos:
        itens = list(itens)
        if not itens:
            continue
        if titulo == "Opções":
            itens = _ajuda_por_ultimo(itens)
            if any(_chave_opcao(f) == "--folder-format" for f, _ in itens):
                for sub, parte in agrupar_opcoes(itens):
                    finais.append((f"{titulo} · {sub}", parte))
                continue
        finais.append((titulo, itens))
    return _render_ajuda_nucleo(
        PROG,
        uso,
        descricao,
        finais,
        exemplo=exemplo,
        largura=largura,
        terminal=_terminal(cor, destaque, mudo, reset, negrito),
    )
