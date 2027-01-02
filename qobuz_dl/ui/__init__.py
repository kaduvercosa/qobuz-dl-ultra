# Camada única de apresentação no terminal do qobuz-dl-ultra (shim, Fase 4).
#
# A implementação vive no núcleo compartilhado (`ultra_core.ui.terminal`,
# ultra-core 0.4.0): caixas coloridas com accent_color, árvore de downloads
# com bloco atômico no paralelo, painéis e mensagens com tag são o MESMO
# desenho do tidal-dl-ultra. Aqui só ficam as amarras deste programa:
#
# - env QOBUZ_DL_BOX / QOBUZ_DL_BOX_WIDTH lidas aqui e passadas como
#   parâmetro (estilo/teto de caixa) -- o núcleo não lê env de programa;
# - accent vindo de `color.py` (accent_color do config.ini, lido no boot);
# - `ui.estado` (dataclass histórica) sincronizado com a instância do
#   núcleo, sem trocar a instância nem o print_lock;
# - pontos de monkeypatch históricos (emit/emit_always/raw_width/
#   raw_height/_write_locked/_track_index/_track_view/_emit_kind e as
#   constantes GRAY/SUCCESS/RESET/_KINDS) continuam valendo: a subclasse
#   consulta os globais do módulo antes de delegar;
# - divergências preservadas de propósito: `resumo_linhas` com cores
#   (núcleo descarta) e título de caixa na cor da borda quando `color=` é
#   passado. Cinza (faint 240/dim 245), "Procurando letras" suprimido no
#   paralelo e ramos da árvore são os do núcleo, iguais ao tidal (lote 2).
#
# Uso básico (inalterado):
#   from qobuz_dl import ui
#   ui.ok("Album baixado"); ui.header("ALBUM", [("Artista", "Daft Punk")])
#   ui.configure(quiet=args.quiet, color=not args.no_color); ui.install_logging()

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import dataclasses
import logging
import os
import re
import shutil  # noqa: F401 -- ponto de monkeypatch (ui.shutil)
import sys
import time
import types
import unicodedata
from collections.abc import Iterable, Iterator
from enum import Enum
from typing import Any

from ultra_core.ui import terminal as _terminal_nucleo

# Sleep REAL da vigia, capturado no import: quem troca
# ``asyncio.sleep`` no processo (teste, embed) não pode transformar
# a vigia de faixa em busy-loop que nunca cede o laço e trava o
# download inteiro (foi o que travou a suíte com o núcleo #137).
_SLEEP_REAL = asyncio.sleep
from ultra_core.ui.apresentacao import (
    Apresentacao as Apresentacao,
)
from ultra_core.ui.apresentacao import (
    BlocoItem as BlocoItem,
)
from ultra_core.ui.apresentacao import (
    DiffCampo as DiffCampo,
)
from ultra_core.ui.apresentacao import (
    ItemResumo as ItemResumo,
)
from ultra_core.ui.apresentacao import (
    LinhaResumo as LinhaResumo,
)
from ultra_core.ui.apresentacao import (
    Par as Par,
)
from ultra_core.ui.apresentacao import (
    colorir_rotulo as colorir_rotulo,
)
from ultra_core.ui.apresentacao import (
    juntar_blocos as _juntar_apresentacao,
)
from ultra_core.ui.apresentacao import (
    parece_rotulo as parece_rotulo,
)
from ultra_core.ui.cor import (
    AMARELO,
    CINZA,
    ESMAECIDO,
    NEGRITO,
    VERDE,
    VERMELHO,
    Accent,
    detectar_unicode,
    escape_rgb,
)
from ultra_core.ui.cor import (
    RESET as _RESET_NUCLEO,
)
from ultra_core.ui.terminal import (
    ALBUM_BOX_COLS as ALBUM_BOX_COLS,
)
from ultra_core.ui.terminal import (
    BOX_MAX as BOX_MAX,
)
from ultra_core.ui.terminal import (
    BOX_MIN as BOX_MIN,
)
from ultra_core.ui.terminal import (
    BOX_RULE as BOX_RULE,
)
from ultra_core.ui.terminal import (
    COMPACT_WIDTH as COMPACT_WIDTH,
)
from ultra_core.ui.terminal import (
    ESTILOS_CAIXA,
    TerminalUI,
)
from ultra_core.ui.terminal import (
    FALLBACK as FALLBACK,
)
from ultra_core.ui.terminal import (
    LAYOUT_MEDIUM as LAYOUT_MEDIUM,
)
from ultra_core.ui.terminal import (
    LAYOUT_NARROW as LAYOUT_NARROW,
)
from ultra_core.ui.terminal import (
    LAYOUT_WIDE as LAYOUT_WIDE,
)
from ultra_core.ui.terminal import (
    LAYOUTS_INTERATIVOS as LAYOUTS_INTERATIVOS,
)
from ultra_core.ui.terminal import (
    MAX_WIDTH as MAX_WIDTH,
)
from ultra_core.ui.terminal import (
    MEDIUM as MEDIUM,
)
from ultra_core.ui.terminal import (
    MIN_WIDTH as MIN_WIDTH,
)
from ultra_core.ui.terminal import (
    NARROW as NARROW,
)
from ultra_core.ui.terminal import (
    PAINEL_COLS as PAINEL_COLS,
)
from ultra_core.ui.terminal import (
    REPORT_MAX_WIDTH as REPORT_MAX_WIDTH,
)
from ultra_core.ui.terminal import (
    REPORT_MIN_WIDTH as REPORT_MIN_WIDTH,
)
from ultra_core.ui.terminal import (
    Painel as _PainelNucleo,
)
from ultra_core.ui.texto import quebrar_linha_ansi, quebrar_linhas

_BlocoNucleo: Any = None
_RendererNucleo: Any = None
_TipoBlocoNucleo: Any = None
_respiro_nucleo: Any = None
_juntar_nucleo: Any = None
try:  # renderer único do núcleo novo (espaçamento igual nos três)
    import importlib as _importlib

    _renderer_nucleo = _importlib.import_module("ultra_core.ui.renderer")

    _BlocoNucleo = getattr(_renderer_nucleo, "Bloco", None)
    _RendererNucleo = getattr(_renderer_nucleo, "Renderer", None)
    _TipoBlocoNucleo = getattr(_renderer_nucleo, "TipoBloco", None)
    _juntar_nucleo = getattr(_renderer_nucleo, "juntar_blocos", None)
    _respiro_nucleo = getattr(_renderer_nucleo, "respiro_entre", None)
except Exception:  # núcleo publicado antigo: ponte local equivalente
    pass

# Renderer do ultra-core #137 (respiro seção -> primeiro Baixando,
# coerência Baixando/Concluído da mesma faixa, viva de espera após
# 5 s, paralelo sem ordenação entre faixas): com ele, quem manda é o
# núcleo; sem ele (pin do CI/publicado), a ponte local abaixo
# reproduz o mesmo contrato -- clones editáveis desencontrados
# continuam funcionando nas duas direções.
_NUCLEO_137 = hasattr(TerminalUI, "verificar_linha_viva_faixa")


def _aceita_kwarg(funcao: Any, nome: str) -> bool:
    try:
        import inspect

        return nome in inspect.signature(funcao).parameters
    except (TypeError, ValueError):
        return False


_EMIT_ACEITA_TIPO = _aceita_kwarg(TerminalUI.emit, "_tipo")
_EMIT_KIND_ACEITA_TIPO = _aceita_kwarg(TerminalUI._emit_kind, "tipo")
_BEGIN_ACEITA_TITULO = _aceita_kwarg(TerminalUI.begin_track_view, "titulo")
_EMIT_TAGGED_ACEITA_TIPO = _aceita_kwarg(TerminalUI._emit_tagged, "tipo")

from qobuz_dl.ui import color as _color
from qobuz_dl.ui.color import (
    ACCENT_DARK,
    BG,  # noqa: F401 -- constante histórica/monkeypatch
    ERROR,
    GRAY,
    GRAY_DIM,
    HIGHLIGHT,
    MUTED,
    RESET,  # noqa: F401 -- constante histórica/monkeypatch
    SUCCESS,
    WARNING,
)

__all__ = [
    "Apresentacao",
    "BlocoItem",
    "DiffCampo",
    "ItemResumo",
    "LinhaResumo",
    "Par",
    "apresentacao",
    "colorir_rotulo",
    "juntar_blocos",
    "Bloco",
    "TipoBloco",
    "respiro_entre",
    "renderer",
    "emitir_blocos",
    "definir_atalho",
    "parece_rotulo",
    "begin_track_view",
    "end_track_view",
    "finish_track_view",
    "ACCENT_DARK",
    "LAYOUT_MEDIUM",
    "LAYOUT_NARROW",
    "LAYOUT_WIDE",
    "MAX_WIDTH",
    "MEDIUM",
    "MIN_WIDTH",
    "NARROW",
    "TqdmLoggingHandler",
    "bar_gauge",
    "blank",
    "block_char",
    "c",
    "color_enabled",
    "configure",
    "debug",
    "detail",
    "emit",
    "emit_always",
    "error",
    "header",
    "heavy_bar_char",
    "info",
    "install_logging",
    "is_narrow",
    "layout",
    "light_bar_char",
    "ok",
    "print_lock",
    "progress_ncols",
    "raw_height",
    "raw_width",
    "rule",
    "skip",
    "step",
    "step_inline",
    "truncate",
    "unicode_enabled",
    "warn",
    "width",
    "wrapped",
    "progress",
    "search",
    "done",
    "lyrics",
    "faint",
    "format_index",
    "index_from_meta",
    "set_track_index",
    "reset_track_index",
    "run_in_executor",
    "tagged_lines",
]

# Faixa que não concluiu mas já imprimiu ramos: fecha a árvore.
FECHAR_ARVORE_SEM_CONCLUSAO = True
_TAIL_MARK = "\x1f"
_BOX_STYLES = ESTILOS_CAIXA

# Tons históricos: (cor, tag) e (glifo, ASCII, cor) dos resumos/painéis.
# As cores são as constantes de color.py (vazias sem COLOR_ON no boot).
_KINDS = {
    "step": (HIGHLIGHT, "*"),
    "ok": (SUCCESS, "+"),
    "skip": (MUTED, "-"),
    "warn": (WARNING, "!"),
    "error": (ERROR, "!"),
    "progress": (HIGHLIGHT, "*"),
    "search": (GRAY, "*"),
    "done": (SUCCESS, "+"),
    "lyrics": (GRAY, "+"),
    "lyrics_note": (GRAY, "-"),
}


@dataclasses.dataclass
class EstadoUI:
    """Todo o estado mutável do terminal num só lugar.

    Existe UMA instância, `ui.estado`, sincronizada com a instância do
    núcleo (as propriedades da subclasse leem/gravam aqui). Nunca troque
    a instância (`ui.estado = ...`).
    """

    quiet: bool = False
    # Modo Atalho (Long Command): o resultado devolvido é SÓ o resumo
    # total da fila. Com isto ligado, aviso/erro/log intermediário não
    # imprime (vai p/ o buffer do módulo e é descartado quando o resumo
    # sai; sem resumo -- erro fatal antes dele -- o buffer é o resultado).
    atalho: bool = False
    # Linhas guardadas pelo gate do Atalho + resumo já emitido. Moram
    # no estado (nada de global solto): asdict copia/restaura junto.
    atalho_buffer: list = dataclasses.field(default_factory=list)
    atalho_resumo_emitido: bool = False
    verbose: bool = False
    color_enabled: bool | None = None
    unicode_enabled: bool | None = None
    ui_mode: str | None = None
    layout_interativo: str = "auto"
    pending_status: bool = False
    # Etapa viva no stderr (stdout redirecionado, stderr TTY):
    # limpar/apagar vai p/ o mesmo fluxo onde ela nasceu.
    pending_stderr: bool = False
    ultima_linha_vazia: bool = False
    # Já saiu alguma linha: a linha viva (etapa/demora) só ganha o
    # branco antes se há saída acima dela, nunca no topo da tela.
    teve_saida: bool = False
    espelho: Any = None


estado = EstadoUI()


def _registrar_buffer_atalho(texto: Any, end: str = "\n") -> None:
    estado.atalho_buffer.append((str(texto), end))


class TipoBloco(str, Enum):
    """Papel do bloco na tela -- decide o respiro (contrato do núcleo)."""

    PAINEL = "painel"
    FAIXA = "faixa"
    SECAO = "secao"
    LINHA = "linha"


def _linhas_bloco(conteudo: Any) -> tuple[str, ...]:
    if conteudo is None:
        return ()
    linhas_brutas = getattr(conteudo, "linhas", None)
    if linhas_brutas is not None:
        linhas = [str(linha) for linha in linhas_brutas]
    elif isinstance(conteudo, (list, tuple)):
        linhas = [str(linha) for linha in conteudo]
    else:
        linhas = str(conteudo).split("\n")
    while linhas and not linhas[0].strip():
        linhas.pop(0)
    while linhas and not linhas[-1].strip():
        linhas.pop()
    return tuple(linhas)


@dataclasses.dataclass(frozen=True)
class Bloco:
    """Bloco pronto p/ a tela; faixa nunca tem branco interno."""

    linhas: tuple[str, ...]
    tipo: TipoBloco = TipoBloco.SECAO

    def __post_init__(self) -> None:
        if self.tipo is TipoBloco.FAIXA:
            object.__setattr__(
                self, "linhas", tuple(l for l in self.linhas if l.strip())
            )

    @classmethod
    def painel(cls, conteudo: Any) -> Bloco:
        return cls(_linhas_bloco(conteudo), TipoBloco.PAINEL)

    @classmethod
    def faixa(cls, conteudo: Any) -> Bloco:
        return cls(_linhas_bloco(conteudo), TipoBloco.FAIXA)

    @classmethod
    def secao(cls, conteudo: Any) -> Bloco:
        return cls(_linhas_bloco(conteudo), TipoBloco.SECAO)

    @classmethod
    def linha(cls, conteudo: Any) -> Bloco:
        return cls(_linhas_bloco(conteudo), TipoBloco.LINHA)

    @property
    def texto(self) -> str:
        return "\n".join(self.linhas)

    def __bool__(self) -> bool:
        return any(linha.strip() for linha in self.linhas)


def _tipo_de(bloco: Any) -> TipoBloco:
    tipo = getattr(bloco, "tipo", None)
    valor = getattr(tipo, "value", tipo)
    try:
        return TipoBloco(str(valor))
    except ValueError:
        return TipoBloco.SECAO


def respiro_entre(anterior: Any, seguinte: Any) -> bool:
    """Branco entre blocos: só painel/seção; faixa colada, linha colada."""
    a, s = (
        _tipo_de(anterior) if not isinstance(anterior, TipoBloco) else anterior,
        _tipo_de(seguinte) if not isinstance(seguinte, TipoBloco) else seguinte,
    )
    if _respiro_nucleo is not None and _TipoBlocoNucleo is not None:
        return bool(
            _respiro_nucleo(_TipoBlocoNucleo(a.value), _TipoBlocoNucleo(s.value))
        )
    if TipoBloco.PAINEL in (a, s):
        return True
    if TipoBloco.LINHA in (a, s):
        return False
    return not (a is TipoBloco.FAIXA and s is TipoBloco.FAIXA)


def _como_bloco_local(bruto: Any) -> Bloco:
    if isinstance(bruto, Bloco):
        return bruto
    if getattr(bruto, "linhas", None) is not None:
        return Bloco(_linhas_bloco(bruto), _tipo_de(bruto))
    return Bloco.secao(bruto)


def juntar_blocos(*blocos: Any) -> str:
    """Junta blocos com o respiro do renderer, sem branco nas pontas.

    Com núcleo novo delega ao ``juntar_blocos`` dele (convertendo o
    bloco local); com núcleo antigo, a mesma regra roda aqui -- bloco
    de faixa nunca ganha branco interno/entre, painel respira um.
    """
    if (
        _juntar_nucleo is not None
        and _BlocoNucleo is not None
        and _TipoBlocoNucleo is not None
    ):
        convertidos = []
        for bruto in blocos:
            local = _como_bloco_local(bruto)
            if local:
                convertidos.append(
                    _BlocoNucleo(local.linhas, _TipoBlocoNucleo(local.tipo.value))
                )
        return str(_juntar_nucleo(*convertidos))
    partes = [b for b in (_como_bloco_local(x) for x in blocos) if b]
    if not partes and blocos and all(isinstance(x, (list, tuple, str)) for x in blocos):
        return str(_juntar_apresentacao(*blocos))
    saida: list[str] = []
    for i, bloco in enumerate(partes):
        if i and respiro_entre(partes[i - 1].tipo, bloco.tipo):
            saida.append("")
        saida.extend(bloco.linhas)
    return "\n".join(saida)


class _AccentQobuz(Accent):
    """Accent do núcleo com os escapes históricos de color.py.

    HIGHLIGHT/ACCENT_DARK nascem vazios sem COLOR_ON, mesmo se
    `ui.configure(color=True)` ligar a cor depois.
    """

    @property
    def escape(self) -> str:
        if not self.cor:
            return ""
        if self.rgb == _color._ACCENT_RGB:
            return globals()["HIGHLIGHT"]
        return escape_rgb(self.rgb) if _color.COLOR_ON else ""

    @property
    def escape_escuro(self) -> str:
        if not self.cor:
            return ""
        if self.rgb == _color._ACCENT_RGB:
            return globals()["ACCENT_DARK"]
        return super().escape_escuro if _color.COLOR_ON else ""


def _detect_color() -> bool:
    """Detect if color output should be enabled based on environment and TTY."""
    return _color._detect_color_capability()


def _detect_unicode() -> bool:
    """Detect if Unicode glyphs are supported by the terminal."""
    return detectar_unicode()


def _write_locked(text: Any, end: str) -> None:
    """Thread-safe write to stdout with optional flushing (já no print_lock).

    Flush imediato sempre: Baixando/Concluído aparecem à medida que
    acontecem (paralelo sem segurar), nunca presos no buffer do
    stdout -- no a-Shell isso lia como terminal travado (#137).
    """
    _terminal_nucleo._saida_padrao(str(text), end)
    with contextlib.suppress(Exception):
        sys.stdout.flush()


def _status_inline_supported() -> bool:
    """Etapa inline sobrescritível: TTY ou a-Shell/iOS.

    No a-Shell o stdout pode não ser TTY; sem a exceção iOS cada
    atualização da etapa virava linha permanente repetida. Saída
    redirecionada p/ arquivo/pipe (fora do iOS) continua sem
    transitória: o log não acumula redesenhos.
    """
    try:
        import stat as _stat

        modo = os.fstat(sys.stdout.fileno()).st_mode
        ios = sys.platform == "ios" or (
            sys.platform == "darwin"
            and "/Containers/Data/Application/" in os.path.expanduser("~")
        )
        if _stat.S_ISREG(modo):
            return False
        if _stat.S_ISFIFO(modo):
            # Canal de exibição do a-Shell: mesmo pipe de stdin ou
            # stderr. Pipe do usuário p/ outro comando tem inode
            # próprio e recebe texto limpo, sem redesenho/ANSI;
            # redirecionar só stderr não desliga a etapa na tela.
            mesmo_canal = False
            try:
                saida = os.fstat(sys.stdout.fileno())
                for outro in (sys.stdin, sys.stderr):
                    try:
                        info = os.fstat(outro.fileno())
                    except Exception:
                        continue
                    if saida.st_ino and (saida.st_dev, saida.st_ino) == (
                        info.st_dev,
                        info.st_ino,
                    ):
                        mesmo_canal = True
            except Exception:
                mesmo_canal = False
            if not (ios and mesmo_canal):
                return False
        return bool(sys.stdout.isatty()) or ios
    except Exception:
        return False


def _aceita_fallback(funcao: Any) -> bool:
    """Monkeypatch de raw_width pode ser `lambda: 80` ou `lambda *a, **k: 80`."""
    try:
        import inspect

        return any(
            p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD, p.VAR_POSITIONAL)
            for p in inspect.signature(funcao).parameters.values()
        )
    except (TypeError, ValueError):
        return True


def _propriedade_estado(campo: str, converter: Any = None) -> property:
    """Propriedade do terminal que mora no campo `campo` de ui.estado."""

    def getter(self: Any) -> Any:
        return getattr(estado, campo)

    def setter(self: Any, valor: Any) -> None:
        object.__setattr__(estado, campo, converter(valor) if converter else valor)

    return property(getter, setter)


def _chamar_emit(funcao: Any, texto: Any, end: str) -> None:
    """Chama o emit trocado por monkeypatch (ex.: list.append, sem `end`)."""
    try:
        funcao(texto, end=end)
    except TypeError:
        funcao(texto)


class _TerminalQobuz(TerminalUI):
    """TerminalUI do núcleo com as amarras e divergências do qobuz."""

    quiet = _propriedade_estado("quiet", bool)
    verbose = _propriedade_estado("verbose", bool)
    ui_mode = _propriedade_estado("ui_mode")
    layout_interativo = _propriedade_estado("layout_interativo")
    espelho = _propriedade_estado("espelho")
    _pending_status = _propriedade_estado("pending_status", bool)
    _ultima_linha_vazia = _propriedade_estado("ultima_linha_vazia", bool)
    _teve_saida = _propriedade_estado("teve_saida", bool)
    _cor_forcada = _propriedade_estado("color_enabled")
    _unicode_forcado = _propriedade_estado("unicode_enabled")

    # Captura da escrita única da caixa (emit_box): enquanto não é
    # None, emit/emit_always só coletam (texto, end, sempre, tipo)
    # aqui, sem trocar método da instância. Quem reemite é o
    # emit_box, já com o branco de depois fundido na mesma escrita.
    _captura_caixa: list[tuple[Any, str, bool, str | None]] | None = None

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        # Ponte do renderer #137 p/ núcleo antigo (com o novo, quem
        # manda é o núcleo e estes campos ficam dormentes): respiro
        # de seção pendente, última permanente/parcial e o registro
        # das faixas abertas p/ a viva de espera e a coerência da
        # mesma faixa. Nada aqui segura nem ordena o paralelo.
        self._respiro_pendente_ponte = False
        self._ultima_parcial_ponte = False
        self._ultima_permanente_em = time.monotonic()
        self._faixas_ponte: dict[int, dict[str, Any]] = {}
        self._vigia_faixa_ponte: asyncio.Task[None] | None = None
        self._viva_faixa_ativa_ponte = False
        self._ultima_viva_faixa_em_ponte = 0.0
        if not hasattr(self, "relogio"):
            self.relogio = time.monotonic

    def configure(self, **kwargs: Any) -> None:
        super().configure(**kwargs)
        self._respiro_pendente_ponte = False
        self._ultima_parcial_ponte = False
        self._ultima_permanente_em = self.relogio()

    def _redefinir_ponte(self) -> None:
        """Zera a ponte do renderer (testes/boot): sem resíduo."""
        self._respiro_pendente_ponte = False
        self._ultima_parcial_ponte = False
        self._ultima_permanente_em = self.relogio()
        self._faixas_ponte.clear()
        self._viva_faixa_ativa_ponte = False
        self._ultima_viva_faixa_em_ponte = 0.0
        tarefa, self._vigia_faixa_ponte = self._vigia_faixa_ponte, None
        if tarefa is not None and not tarefa.done():
            tarefa.cancel()

    @property
    def cor_ligada(self) -> bool:
        funcao = globals().get("color_enabled")
        if funcao is not None and funcao is not _color_enabled_original:
            return bool(funcao())
        if estado.color_enabled is None:
            object.__setattr__(
                estado, "color_enabled", bool(globals()["_detect_color"]())
            )
        return bool(estado.color_enabled)

    @property
    def unicode_ligado(self) -> bool:
        funcao = globals().get("unicode_enabled")
        if funcao is not None and funcao is not _unicode_enabled_original:
            return bool(funcao())
        if estado.unicode_enabled is None:
            object.__setattr__(
                estado, "unicode_enabled", bool(globals()["_detect_unicode"]())
            )
        return bool(estado.unicode_enabled)

    @property
    def accent(self) -> Accent:
        return _AccentQobuz(rgb=self._accent_base.rgb, cor=self.cor_ligada)

    def c(self, codigo: str) -> str:
        # Traduz as sequências cruas do núcleo p/ as constantes de color.py
        # (vazias sem COLOR_ON, trocáveis em teste via ui.SUCCESS etc.).
        nome = {
            VERDE: "SUCCESS",
            AMARELO: "WARNING",
            VERMELHO: "ERROR",
            CINZA: "GRAY",
            ESMAECIDO: "MUTED",
            _RESET_NUCLEO: "RESET",
            NEGRITO: "BG",
        }.get(codigo)
        if nome is not None:
            codigo = globals()[nome]
        return codigo if self.cor_ligada else ""

    def faint(self, texto: Any) -> str:
        # Cinza escuro 240 das métricas, igual ao núcleo/tidal (lote 2).
        return f"{self.c(GRAY_DIM)}{texto}{self.c(globals()['RESET'])}"

    def dim(self, texto: Any) -> str:
        # Cinza 245, igual ao núcleo/tidal.
        return f"{self.c(globals()['GRAY'])}{texto}{self.c(globals()['RESET'])}"

    def _tons(self) -> dict[str, tuple[str, str]]:
        return dict(globals()["_KINDS"])

    # -- largura: monkeypatch e env do programa ----------------------------
    def raw_width(self, fallback: tuple[int, int] = FALLBACK) -> int:
        funcao = globals().get("raw_width")
        if funcao is not None and funcao is not _raw_width_original:
            return int(funcao(fallback)) if _aceita_fallback(funcao) else int(funcao())
        _terminal_nucleo.shutil = globals()["shutil"]  # ponto de monkeypatch
        return _terminal_nucleo.largura_bruta(fallback)

    def raw_height(self, fallback: tuple[int, int] = FALLBACK) -> int:
        funcao = globals().get("raw_height")
        if funcao is not None and funcao is not _raw_height_original:
            return int(funcao(fallback)) if _aceita_fallback(funcao) else int(funcao())
        _terminal_nucleo.shutil = globals()["shutil"]
        return _terminal_nucleo.altura_bruta(fallback)

    def width(self, max_width: int = MAX_WIDTH, min_width: int = MIN_WIDTH) -> int:
        funcao = globals().get("width")
        if funcao is not None and funcao is not _width_original:
            try:
                return int(funcao(max_width, min_width))
            except TypeError:
                return int(funcao())  # monkeypatch sem argumentos
        return max(min(self.raw_width(), max_width), min_width)

    def nome_estilo_caixa(self) -> str:
        if not self.unicode_ligado:
            return "ascii"
        nome = (self.estilo_caixa or os.environ.get("QOBUZ_DL_BOX", "")).strip().lower()
        return nome if nome in ESTILOS_CAIXA else "round"

    def largura_caixa(self, cols: int | None = None) -> int:
        funcao = globals().get("box_width")
        if funcao is not None and funcao is not _box_width_original:
            return int(funcao(cols))
        if cols is not None:
            teto = int(cols)
        elif self.teto_caixa is not None:
            teto = int(self.teto_caixa)
        else:
            env = os.environ.get("QOBUZ_DL_BOX_WIDTH", "").strip()
            teto = int(env) if env.isdigit() else BOX_MAX
        return max(BOX_MIN, min(teto, self.width() - 1))

    # -- saída: monkeypatch de emit/emit_always/_write_locked --------------
    # -- renderer #137: respiro/coerência/viva (ponte p/ núcleo antigo) --
    def _tipo_efetivo(self, tipo: str | None) -> str:
        if tipo:
            return tipo
        return "faixa" if self._vista.get() is not None else "secao"

    def _antes_faixa_inicio(self, sempre: bool = False) -> None:
        """Um branco entre seção e o primeiro Baixando (ponte #137).

        Ex.: ``Concluído: Digital Booklet`` -> branco -> ``[01/15]
        Baixando``. Entre blocos de faixa não entra (a permanente
        anterior de faixa já consumiu o respiro pendente) e branco
        já impresso não duplica. Com núcleo novo quem faz é ele.
        """
        if _NUCLEO_137 or not self._respiro_pendente_ponte:
            return
        if (
            not self._teve_saida
            or self._ultima_linha_vazia
            or self._ultima_parcial_ponte
            or estado.atalho
            or (self.quiet and not sempre)
        ):
            return
        self._respiro_pendente_ponte = False
        if sempre:
            self.emit_always("", _tipo="painel")
        else:
            self.emit("", _tipo="painel")

    def _registrar_tipo_ponte(self, texto: Any, end: str, tipo: str) -> None:
        if _NUCLEO_137:
            return
        if str(texto).strip():
            # Seção arma o respiro do próximo Baixando; faixa e
            # painel consomem (painel já deixa o branco depois).
            self._respiro_pendente_ponte = tipo == "secao"
        elif end == "\n":
            self._respiro_pendente_ponte = False  # branco impresso

    def _faixa_ponte(self) -> dict[str, Any] | None:
        vista = self._vista.get()
        if vista is None:
            return None
        return self._faixas_ponte.get(id(vista))

    def _concluido_emitido(self) -> bool:
        vista = self._vista.get()
        if vista is None:
            return False
        if getattr(vista, "concluido_emitido", False):
            return True
        ponte = self._faixas_ponte.get(id(vista))
        return bool(ponte and ponte["concluido"])

    def begin_track_view(self, parallel: bool = False, titulo: Any = None) -> Any:
        """Abre a vista da faixa; ``titulo`` nomeia a viva de espera.

        Abrir NÃO segura nem ordena nada: no paralelo cada faixa
        imprime Baixando/Concluído à medida que acontece, com flush
        imediato; só a coerência da mesma faixa é garantida.
        """
        if _BEGIN_ACEITA_TITULO:
            token = getattr(super(), "begin_track_view")(parallel, titulo=titulo)  # noqa: B009 -- assinatura difere entre núcleos (mypy)
        else:
            token = super().begin_track_view(parallel)
        vista = self._vista.get()
        if vista is not None:
            # Núcleo antigo punha branco entre blocos de faixa
            # (_prefixo_inicial_faixa/_emit_bloco_faixa): o contrato
            # #137 é bloco colado no anterior, respiro só de
            # seção/painel -- pré-marca como já separada.
            if hasattr(vista, "separada_do_anterior"):
                vista.separada_do_anterior = True
            self._faixas_ponte[id(vista)] = {
                "titulo": str(titulo or ""),
                "indice": str(self._indice.get() or ""),
                "inicio": self.relogio(),
                "baixando": False,
                "concluido": False,
                "paralelo": bool(parallel),
            }
            self._garantir_vigia_faixa_ponte()
        return token

    def end_track_view(self, token: Any) -> None:
        vista = self._vista.get()
        if vista is not None:
            self._faixas_ponte.pop(id(vista), None)
            if not self._faixas_ponte and self._viva_faixa_ativa_ponte:
                # Última faixa fechou sem permanente ocupar o slot:
                # nada de viva congelada na tela.
                with contextlib.suppress(Exception):
                    self.limpar_linha_viva()
                self._viva_faixa_ativa_ponte = False
        super().end_track_view(token)
        if not self._faixas_ponte:
            # Bloco fechado: respiro volta a ser entre blocos.
            _mod = sys.modules.get("qobuz_dl.auxiliares.demora")
            _sync = getattr(_mod, "sincronizar_respiro", None) if _mod else None
            if callable(_sync):
                _sync(em_bloco=False)

    def suporta_linha_viva(self) -> bool:
        # a-Shell/iOS: stdout pode não ser TTY e mesmo assim a viva
        # desenha; stdout redirecionado + stderr TTY: viva no
        # stderr. Sem TTY nenhum: nada de transitória.
        if globals()["_status_inline_supported"]():
            return True
        try:
            from qobuz_dl.auxiliares.demora import terminal_vivo

            return bool(terminal_vivo())
        except Exception:
            return False

    def limpar_linha_viva(self) -> None:
        """Apaga o slot vivo (etapa/demora) sem avançar linha."""
        with self.print_lock:
            self._limpar_pendente_qobuz(avancar=False)
            self._viva_faixa_ativa_ponte = False

    def _garantir_vigia_faixa_ponte(self) -> None:
        """Uma vigia só no laço principal (sem thread nova: a-Shell).

        Com núcleo novo a vigia é dele. Vigia morta por
        timeout/cancelamento é recriada na próxima faixa: display
        nunca fica congelado por vigia encerrada.
        """
        if _NUCLEO_137:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._vigia_faixa_ponte is not None and not self._vigia_faixa_ponte.done():
            return
        tarefa = loop.create_task(self._vigiar_faixas_ponte())
        self._vigia_faixa_ponte = tarefa

        def _ao_encerrar(encerrada: asyncio.Task[None]) -> None:
            if self._vigia_faixa_ponte is encerrada:
                self._vigia_faixa_ponte = None
            if encerrada.cancelled() and self._viva_faixa_ativa_ponte:
                with contextlib.suppress(Exception):
                    self.limpar_linha_viva()
                self._viva_faixa_ativa_ponte = False

        tarefa.add_done_callback(_ao_encerrar)

    async def _vigiar_faixas_ponte(self) -> None:
        try:
            self._indice.set("")
            self._vista.set(None)
            while self._faixas_ponte:
                # Escrita/texto falhou: a vigia sobrevive.
                with contextlib.suppress(Exception):
                    self.verificar_linha_viva_faixa()
                await _SLEEP_REAL(0.25)
        except asyncio.CancelledError:
            # Timeout/cancelamento não deixa linha viva congelada.
            if self._viva_faixa_ativa_ponte:
                with contextlib.suppress(Exception):
                    self.limpar_linha_viva()
                self._viva_faixa_ativa_ponte = False
            raise
        finally:
            if self._vigia_faixa_ponte is asyncio.current_task():
                self._vigia_faixa_ponte = None

    async def _vigiar_faixas(self) -> None:
        """Vigia do núcleo #137 com sleep real (ver ``_SLEEP_REAL``).

        Mesmo contrato do núcleo: sem índice/vista herdados, viva
        única via ``verificar_linha_viva_faixa``, cancelamento limpa
        a viva congelada e a tarefa se desregistra ao sair.
        """
        try:
            self._indice.set("")
            self._vista.set(None)
            while True:
                with self.print_lock:
                    abertas = bool(getattr(self, "_faixas_abertas", None))
                if not abertas:
                    return
                with contextlib.suppress(Exception):
                    self.verificar_linha_viva_faixa()
                await _SLEEP_REAL(0.25)
        except asyncio.CancelledError:
            if getattr(self, "_viva_faixa_ativa", False):
                with contextlib.suppress(Exception):
                    self.limpar_linha_viva()
                self._viva_faixa_ativa = False
            raise
        finally:
            if getattr(self, "_vigia_faixa", None) is asyncio.current_task():
                self._vigia_faixa = None

    def verificar_linha_viva_faixa(self) -> bool:
        """Linha viva única após 5 s sem permanente, com faixa aberta.

        Nomeia a espera/motivo (``Aguardando: [01/15] Título · sem
        atualização há 7s``); se a demora já ocupa o slot nomeando
        o motivo dela, cede -- um slot só, nunca duas vivas.
        Quiet/Atalho/sem superfície: nada de transitória. Com
        núcleo novo, quem verifica é ele (mesmo contrato).
        """
        if _NUCLEO_137:
            metodo = getattr(super(), "verificar_linha_viva_faixa", None)
            return bool(callable(metodo) and metodo())
        if self.quiet or estado.atalho or not self.suporta_linha_viva():
            return False
        agora = self.relogio()
        if agora - self._ultima_viva_faixa_em_ponte < 0.9 and (
            self._viva_faixa_ativa_ponte
        ):
            return False
        abertas = [p for p in self._faixas_ponte.values() if not p["concluido"]]
        if not abertas:
            return False
        # A espera conta da abertura da faixa mais antiga ou da
        # última permanente, o que for depois: silêncio anterior à
        # faixa não dispara a viva na largada.
        referencia = max(self._ultima_permanente_em, min(p["inicio"] for p in abertas))
        if agora - referencia < 5.0:
            return False
        mod = sys.modules.get("qobuz_dl.auxiliares.demora")
        dono = getattr(mod, "dono_linha_viva", None) if mod is not None else None
        if callable(dono) and dono() == "demora":
            return False  # a demora já nomeia espera/motivo
        mais_antiga = min(abertas, key=lambda p: p["inicio"])
        nome = mais_antiga["titulo"] or "faixa"
        if mais_antiga["indice"]:
            nome = f"[{mais_antiga['indice']}] {nome}"
        if len(abertas) > 1:
            nome = f"{len(abertas)} faixas · {nome}"
        espera = int(agora - referencia)
        self._ultima_viva_faixa_em_ponte = agora
        self.step_inline(f"Aguardando: {nome} · sem atualização há {espera}s")
        self._viva_faixa_ativa_ponte = True
        return True

    def progress(self, mensagem: Any) -> None:
        """Largada da faixa: sai na hora, com flush, sem ordenar.

        Baixando tardio (após o Concluído da mesma faixa) é
        suprimido: dentro da faixa é sempre Baixando -> Concluído.
        """
        if self._concluido_emitido():
            return
        ponte = self._faixa_ponte()
        if ponte is not None:
            ponte["baixando"] = True
            if not ponte["titulo"]:
                cabeca = str(mensagem).partition(_TAIL_MARK)[0]
                ponte["titulo"] = (
                    cabeca.partition("Baixando:")[2].strip()
                    or cabeca.partition("Em Progresso:")[2].strip()
                    or cabeca.strip()
                )
            if not ponte["indice"]:
                ponte["indice"] = str(self._indice.get() or "")
        if _NUCLEO_137:
            super().progress(mensagem)
            return
        self._antes_faixa_inicio()
        super().progress(mensagem)

    def finish_track_view(self, title: Any, success: bool) -> None:
        if not success and not globals()["FECHAR_ARVORE_SEM_CONCLUSAO"]:
            return
        if _NUCLEO_137:
            super().finish_track_view(title, success)
            return
        vista = self._vista.get()
        ponte = self._faixa_ponte()
        if vista is None or vista.existente or ponte is None or ponte["concluido"]:
            return
        vai_fechar = bool(
            success
            or (vista.paralelo and (vista.letras or vista.ramos))
            or (not vista.paralelo and vista.aberto)
        )
        if not vai_fechar:
            return
        if not ponte["baixando"]:
            # Largada sintetizada, com o respiro de seção do
            # primeiro Baixando; o Baixando tardio é suprimido.
            self.progress(f"Baixando: {title}")
        ponte["titulo"] = ponte["titulo"] or str(title)
        # Marca antes de imprimir: nada da faixa sai depois do
        # Concluído, nem reentrante nem tardio.
        ponte["concluido"] = True
        super().finish_track_view(title, success)

    def anotar_ramo(self, rotulo: str, *itens: Any) -> None:
        if self._concluido_emitido():
            return  # ramo tardio nunca sai depois do Concluído
        super().anotar_ramo(rotulo, *itens)

    def search(self, mensagem: Any) -> None:
        if self._concluido_emitido():
            return
        super().search(mensagem)

    def done(self, mensagem: Any) -> None:
        if self._concluido_emitido():
            return
        super().done(mensagem)

    def lyrics(self, mensagem: Any) -> None:
        if self._concluido_emitido():
            return
        super().lyrics(mensagem)

    def emit(
        self, texto: Any = "", end: str = "\n", *, _tipo: str | None = None
    ) -> None:
        if self._captura_caixa is not None:
            self._captura_caixa.append((texto, end, False, _tipo))
            return
        if (
            str(texto) == ""
            and end == "\n"
            and self._teve_saida
            and self._ultima_linha_vazia
            and not self._em_bloco_aberto_local()
        ):
            return  # branco seguinte não soma o segundo branco
        tipo = self._tipo_efetivo(_tipo)
        if tipo == "faixa_inicio":
            self._antes_faixa_inicio()
        funcao = globals().get("emit")
        if funcao is not None and funcao is not _emit_original:
            _chamar_emit(funcao, texto, end)
            # Saída capturada também é saída: o respiro do painel
            # (um branco antes/depois, sem duplicar) lê este estado.
            self._registrar(texto, end)
            if not self.quiet:
                self._registrar_tipo_ponte(texto, end, tipo)
            return
        if _EMIT_ACEITA_TIPO:
            getattr(super(), "emit")(texto, end=end, _tipo=_tipo)  # noqa: B009 -- assinatura difere entre núcleos (mypy)
        else:
            super().emit(texto, end=end)
        if not self.quiet:
            self._registrar_tipo_ponte(texto, end, tipo)

    def emit_always(
        self, texto: Any = "", end: str = "\n", *, _tipo: str | None = None
    ) -> None:
        if self._captura_caixa is not None:
            self._captura_caixa.append((texto, end, True, _tipo))
            return
        if (
            str(texto) == ""
            and end == "\n"
            and self._teve_saida
            and self._ultima_linha_vazia
            and not self._em_bloco_aberto_local()
        ):
            return
        tipo = self._tipo_efetivo(_tipo)
        if tipo == "faixa_inicio":
            self._antes_faixa_inicio(sempre=True)
        funcao = globals().get("emit_always")
        if funcao is not None and funcao is not _emit_always_original:
            _chamar_emit(funcao, texto, end)
            self._registrar(texto, end)
            self._registrar_tipo_ponte(texto, end, tipo)
            return
        if estado.atalho:
            # Atalho: só o resumo total é resultado. Aviso/erro/menu
            # intermediário espelha p/ o banner e espera no buffer --
            # descartado quando o resumo sai, descarregado se o
            # processo morrer antes dele (erro fatal vira o resultado).
            self._espelhar(texto)
            _registrar_buffer_atalho(texto, end)
            return
        # Gate do Atalho é um só: o atributo do núcleo acompanha o
        # estado local p/ o super() não bufferizar de novo por conta.
        try:
            self.atalho = bool(estado.atalho)
        except Exception:
            pass
        if _EMIT_ACEITA_TIPO:
            getattr(super(), "emit_always")(texto, end=end, _tipo=_tipo)  # noqa: B009 -- assinatura difere entre núcleos (mypy)
        else:
            super().emit_always(texto, end=end)
        self._registrar_tipo_ponte(texto, end, tipo)

    def _registrar(self, texto: Any, fim: str) -> None:
        super()._registrar(texto, fim)
        self._ultima_linha_vazia = fim == "\n" and (
            str(texto) == "" or str(texto).endswith("\n")
        )
        self._teve_saida = self._teve_saida or bool(str(texto)) or bool(fim)
        self._ultima_parcial_ponte = fim != "\n" and bool(str(texto).strip())
        if fim == "\n" and str(texto).strip():
            # Permanente de verdade: a viva de espera conta os 5 s
            # daqui (linha viva não reseta o próprio relógio).
            self._ultima_permanente_em = self.relogio()
        self._viva_faixa_ativa_ponte = False
        # Sincroniza painel->demora: saída permanente (painel com
        # um branco depois incluso) registra o respiro e a viva
        # seguinte só prefixa branco sem branco prévio/fora de
        # bloco -- nunca dois brancos. Núcleo novo recebe o mesmo
        # registro pela ponte da demora (getattr lá).
        try:
            from qobuz_dl.auxiliares import demora as _demora

            _demora.registrar_saida_permanente(
                ultima_vazia=self._ultima_linha_vazia,
                parcial=self._ultima_parcial_ponte,
                em_bloco=bool(
                    self._vista.get() is not None or self._em_bloco_aberto_local()
                ),
            )
        except Exception:
            pass

    def _em_bloco_aberto_local(self) -> bool:
        metodo = getattr(super(), "_em_bloco_aberto", None)
        return bool(callable(metodo) and metodo())

    def emit_box(
        self,
        title: Any,
        lines: Iterable[Any],
        cols: int | None = None,
        color: str | None = None,
        always: bool = False,
        lead: bool = True,
    ) -> None:
        """Painel com respiro exato: um branco antes, um depois.

        Vale nas duas versões do núcleo: o novo já emite assim (a
        conferência aqui vira no-op) e o publicado antigo, que
        deixava a linha seguinte (``Capa salva`` logo após o painel
        do álbum) agarrada na borda ou somava o segundo branco com
        o ``separator``/``blank`` do chamador, ganha o respiro
        único nesta ponte. Dentro do bloco aberto da faixa não
        entra branco interno.
        """
        if lead and self._ultima_linha_vazia:
            lead = False
        # Captura a escrita única da caixa p/ fundir o branco de
        # depois nela (núcleo antigo não o põe): uma escrita só,
        # como sempre foi, sem branco solto capturado à parte.
        coletadas: list[tuple[Any, str, bool, str | None]] = []
        captura_anterior = self._captura_caixa
        self._captura_caixa = coletadas
        try:
            super().emit_box(
                title, lines, cols=cols, color=color, always=always, lead=lead
            )
        finally:
            self._captura_caixa = captura_anterior
        if coletadas and not self._em_bloco_aberto_local():
            texto, end, sempre, tipo = coletadas[-1]
            if not str(texto).endswith("\n"):
                coletadas[-1] = (str(texto) + "\n", end, sempre, tipo)
        for texto, end, sempre, tipo in coletadas:
            # Painel consome o respiro de seção nas duas versões.
            tipo = tipo or "painel"
            if sempre:
                self.emit_always(texto, end=end, _tipo=tipo)
            else:
                self.emit(texto, end=end, _tipo=tipo)

    def separator(self) -> None:
        # Branco já impresso (ex.: o de depois do painel) não ganha
        # segundo branco, em nenhuma versão do núcleo.
        if self._ultima_linha_vazia or self._em_bloco_aberto_local():
            return
        super().separator()

    def blank(self) -> None:
        if self._ultima_linha_vazia or self._em_bloco_aberto_local():
            return
        super().blank()

    def emitir_blocos(self, *blocos: Any, sempre: bool = False) -> None:
        """Blocos com o respiro do renderer (núcleo novo ou ponte local)."""
        uteis = [b for b in (_como_bloco_local(x) for x in blocos) if b]
        if not uteis:
            return
        metodo = getattr(super(), "emitir_blocos", None)
        if (
            callable(metodo)
            and _BlocoNucleo is not None
            and _TipoBlocoNucleo is not None
        ):
            metodo(
                *[
                    _BlocoNucleo(b.linhas, _TipoBlocoNucleo(b.tipo.value))
                    for b in uteis
                ],
                sempre=sempre,
            )
            return
        texto = juntar_blocos(*uteis)
        if self._vista.get() is None:
            if not self._ultima_linha_vazia and (
                uteis[0].tipo is TipoBloco.PAINEL
                or (self._teve_saida and uteis[0].tipo is TipoBloco.SECAO)
            ):
                texto = "\n" + texto
            if uteis[-1].tipo is TipoBloco.PAINEL:
                texto += "\n"
        # Entrada/saída do respiro igual ao núcleo novo: bloco de
        # faixa após seção respira um branco; o último bloco manda
        # no respiro do próximo Baixando (seção arma, faixa/painel
        # consome).
        tipo_entrada = {
            TipoBloco.FAIXA: "faixa_inicio",
            TipoBloco.PAINEL: "painel",
            TipoBloco.SECAO: "secao",
            TipoBloco.LINHA: "secao",
        }[uteis[0].tipo]
        if sempre:
            self.emit_always(texto, _tipo=tipo_entrada)
        else:
            self.emit(texto, _tipo=tipo_entrada)
        if not self.quiet or sempre:
            self._respiro_pendente_ponte = uteis[-1].tipo in (
                TipoBloco.SECAO,
                TipoBloco.LINHA,
            )

    def renderer(self) -> Any:
        """Renderer único ligado a este terminal (núcleo ou ponte local)."""
        if _RendererNucleo is not None:
            return _RendererNucleo(self)
        return _RendererLocal(self)

    def definir_atalho(self, ligado: bool) -> None:
        _definir_atalho(bool(ligado))

    # Ponte de assinatura entre núcleos: o publicado declara
    # ``_limpar_pendente() -> None``, o pin do CI
    # ``(*, avancar=True) -> None`` e o novo ``() -> bool`` (quem
    # chama lê se havia slot). Nenhum retorno único tipa os três
    # sem ``type: ignore`` (usado num núcleo, "unused" no outro):
    # o override é a ponte (``Any``) e a lógica mora tipada em
    # ``_limpar_pendente_qobuz`` -- é ela que o código daqui chama.
    def _limpar_pendente(self, *, avancar: bool = False) -> Any:
        return self._limpar_pendente_qobuz(avancar=avancar)

    def _limpar_pendente_qobuz(self, *, avancar: bool = False) -> bool:
        # Não delega a etapa pendente ao núcleo: no núcleo novo o
        # padrão avança de linha a cada redesenho (salto + branco
        # repetido) e no publicado nem existe ``avancar``. Aqui:
        # redesenho e permanente apagam no lugar: a permanente
        # (``Capa salva``, ``Concluído``) substitui a viva/etapa na
        # mesma linha, sem ``\n`` extra nem branco dentro do bloco;
        # respiro só entre blocos/painel, pelo separador.
        mod_viva = sys.modules.get("qobuz_dl.auxiliares.demora")
        _dono = getattr(mod_viva, "dono_linha_viva", None) if mod_viva else None
        viva_na_tela = bool(callable(_dono) and _dono() == "demora")
        if self._pending_status:
            self._pending_status = False
            # Viva da demora na mesma linha física (substituiu a
            # etapa): quem avança é a limpeza dela, uma vez só --
            # avançar aqui também deixaria dois brancos seguidos.
            avancar_etapa = avancar and not viva_na_tela
            fluxo = sys.stderr if estado.pending_stderr else sys.stdout
            estado.pending_stderr = False
            try:
                fluxo.write("\r\033[2K" + ("\n" if avancar_etapa else ""))
                fluxo.flush()
            except Exception:
                pass
            self._ultima_linha_vazia = avancar_etapa
            mod_etapa = sys.modules.get("qobuz_dl.auxiliares.demora")
            if mod_etapa is not None:
                mod_etapa.definir_etapa_ativa(False)
        # A viva da demora (stderr, sem "\n") também sai antes de
        # qualquer linha permanente: sem isto o print cola no fim
        # dela e as duas viram uma linha física só. O slot único
        # local arbitra também a linha do vigia do núcleo (a
        # limpeza dele volta pelo escritor arbitrado, sem duplicar
        # branco). A espera redesenha no tick seguinte, abaixo.
        mod = sys.modules.get("qobuz_dl.auxiliares.demora")
        if mod is not None:
            return bool(mod.limpar_linha_viva(avancar=avancar))
        return False

    def step_inline(self, mensagem: Any) -> None:
        """Etapa viva única: truncada, sem disputar barra/painel.

        Células até largura-1 (piso 8), branco antes só sem branco
        prévio/fora de bloco (respiro sincronizado com a demora),
        barra tqdm ativa suprime (postfix é o aviso), stdout
        redirecionado + stderr TTY vive no stderr e sem TTY
        nenhum nada de transitória (etapa permanente).
        """
        if self.quiet:
            return
        _demora: Any = None
        try:
            from qobuz_dl.auxiliares import demora as _demora_mod

            _demora = _demora_mod
        except Exception:
            pass
        if _demora is not None and _demora.barra_ativa():
            return
        no_stdout = bool(globals()["_status_inline_supported"]())
        if not no_stdout and not (_demora is not None and _demora.terminal_vivo()):
            self.step(mensagem)
            return
        with self.print_lock:
            linha = self._tagged(globals()["HIGHLIGHT"], "*", mensagem)[0]
            linha = _truncar_celulas_viva(linha, max(8, self.raw_width() - 1))
            if _demora is not None:
                prefixo = _demora.assumir_linha_viva(
                    "etapa", em_bloco=self._vista.get() is not None
                )
            else:
                prefixo = "\r\033[K"
            if not self._teve_saida and prefixo.startswith("\n"):
                prefixo = prefixo[1:]  # topo da tela sem branco
            if no_stdout:
                globals()["_write_locked"](prefixo + linha, "")
                fluxo = sys.stdout
            else:
                fluxo = sys.stderr
                try:
                    fluxo.write(prefixo + linha)
                except Exception:
                    pass
            try:
                fluxo.flush()
            except Exception:
                pass  # flush best-effort do status pendente
            self._pending_status = True
            estado.pending_stderr = not no_stdout
            self._teve_saida = True
            self._ultima_linha_vazia = False
            if _demora is not None:
                _demora.definir_etapa_ativa(True)

    # -- mensagens: divergências preservadas --------------------------------
    def _emit_kind(self, kind: str, mensagem: Any, tipo: str | None = None) -> None:
        funcao = globals().get("_emit_kind")
        if funcao is not None and funcao is not _emit_kind_original:
            funcao(kind, mensagem)
            return
        if _EMIT_KIND_ACEITA_TIPO:
            getattr(super(), "_emit_kind")(kind, mensagem, tipo=tipo)  # noqa: B009 -- assinatura difere entre núcleos (mypy)
        elif tipo == "faixa_inicio":
            self._antes_faixa_inicio()
            super()._emit_kind(kind, mensagem)
        else:
            super()._emit_kind(kind, mensagem)

    def ok(self, mensagem: Any) -> None:
        self._emit_tagged(globals()["SUCCESS"], "+", mensagem)

    def warn(self, mensagem: Any) -> None:
        self._emit_tagged(globals()["WARNING"], "!", mensagem, sempre=True)

    def error(self, mensagem: Any) -> None:
        self._emit_tagged(globals()["ERROR"], "!", mensagem, sempre=True)

    def step(self, mensagem: Any) -> None:
        self._emit_tagged(globals()["HIGHLIGHT"], "*", mensagem)

    def skip(self, mensagem: Any) -> None:
        if self._concluido_emitido():
            return  # aviso tardio nunca sai depois do Concluído
        vista = self._vista.get()
        normalizado = str(mensagem).casefold()
        existente = (
            "ja existe" in normalizado
            or "já existe" in normalizado
            or "consta no banco local" in normalizado
            or ("já baixada" in normalizado and "id " in normalizado)
            or ("ja baixada" in normalizado and "id " in normalizado)
        )
        repetida = "mesma faixa repetida" in normalizado
        if vista and (existente or repetida):
            vista.existente = True
        # Existente/repetida é a primeira (e única) linha do bloco:
        # após seção respira um branco, entre faixas nasce colada.
        tipo = "faixa_inicio" if vista and (existente or repetida) else None
        if tipo and not _EMIT_TAGGED_ACEITA_TIPO:
            self._antes_faixa_inicio(sempre=existente)
        extra: dict[str, Any] = {"tipo": tipo} if _EMIT_TAGGED_ACEITA_TIPO else {}
        if existente:
            self._emit_tagged(globals()["WARNING"], "!", mensagem, sempre=True, **extra)
        else:
            self._emit_tagged(globals()["GRAY"], "-", mensagem, **extra)

    def tagged_lines(self, kind: str, message: Any) -> list[str]:
        if estado.atalho:
            # Linhas formatadas p/ escrita direta (letra/tradução/
            # verificação via tqdm.write no motor e no downloader):
            # no Atalho nenhuma vira resultado -- só o resumo total.
            return []
        if self._concluido_emitido():
            return []
        vista = self._vista.get()
        rotulo = self._rotulo_letra(message) if vista else None
        if vista and vista.paralelo:
            if kind == "search":
                return []
            if rotulo:
                self._anotar_letra(vista, rotulo, message)
                return []
            if kind in {"lyrics", "lyrics_note"}:
                _cabeca, _sep, detalhe = str(message).partition(_TAIL_MARK)
                if detalhe:
                    prefixo = "letras: " if kind == "lyrics" else ""
                    vista.letras.append(prefixo + detalhe.strip())
                return []
        if (
            vista
            and not vista.paralelo
            and (rotulo or kind in {"lyrics", "lyrics_note"})
        ):
            # Filho da faixa: nunca é o └─ final; sem ramo, põe o ├─
            # (mesmo ramo do núcleo/tidal, lote 2).
            texto_msg = str(message).replace(self.tree_last(), self.tree_mid(), 1)
            if not texto_msg.strip().startswith((self.tree_mid(), self.tree_last())):
                texto_msg = f"{self.tree_mid()} {texto_msg.strip()}"
            message = texto_msg
            vista.aberto = True
        if vista and not vista.paralelo and kind == "search":
            message = f"{self.tree_mid()} {message}"
            vista.aberto = True
        cor, tag = self._tons()[kind]
        return self._tagged(cor, tag, message)

    def caixa(
        self,
        titulo: Any,
        linhas: Iterable[Any],
        cols: int | None = None,
        cor_borda: str | None = None,
        largura_exata: int | None = None,
        neutro: bool = False,
    ) -> list[str]:
        # Desenho do núcleo, medido com _cell_width histórico (✔ = 1).
        # neutro=True (home/ajuda): bordas/título na cor padrão.
        tl, tr, bl, br, h, v, ml, mr = ESTILOS_CAIXA[self.nome_estilo_caixa()]
        total = (
            max(BOX_MIN, int(largura_exata))
            if largura_exata is not None
            else self.largura_caixa(cols)
        )
        interno = total - 4
        if neutro:
            borda = ""
        else:
            borda = self.c(cor_borda) if cor_borda is not None else self.accent.escape
        reset = self.c(globals()["RESET"])
        reset_borda = reset if borda else ""
        if titulo:
            titulo_txt = f" {truncate(titulo, max(1, total - 6))} "
            falta = max(0, total - 3 - _cell_width(titulo_txt))
            estilo_titulo = (
                "" if neutro else f"{self.accent.escape}{self.c(globals()['BG'])}"
            )
            topo = (
                f"{borda}{tl}{h}{reset_borda}{estilo_titulo}"
                f"{titulo_txt}{reset_borda}"
                f"{borda}{h * falta}{tr}{reset_borda}"
            )
        else:
            topo = f"{borda}{tl}{h * (total - 2)}{tr}{reset_borda}"
        saida = [topo]
        for linha in linhas:
            if linha is BOX_RULE:
                saida.append(f"{borda}{ml}{h * (total - 2)}{mr}{reset_borda}")
                continue
            texto = str(linha)
            partes = (
                _wrap_lines(texto, interno) if _cell_width(texto) > interno else [texto]
            )
            for parte in partes:
                pad = " " * max(0, interno - _cell_width(parte))
                saida.append(
                    f"{borda}{v}{reset_borda} {parte}{reset}{pad} {borda}{v}{reset_borda}"
                )
        saida.append(f"{borda}{bl}{h * (total - 2)}{br}{reset_borda}")
        return saida

    def summary(
        self,
        title: Any,
        rows: Iterable[tuple[Any, Any, str]] = (),
        notes: Iterable[Any] = (),
        cols: int | None = None,
        subtitle: str = "",
        elapsed: float | None = None,
        lead: bool = True,
        *,
        itens: Iterable[Any] = (),
        rotulo_itens: str = "Itens",
        unidade_itens: str = "faixas",
        max_itens: int | None = 5,
        qualidade: str = "",
        rotulo_qualidade: str = "Qualidade entregue",
        diagnostico: str = "",
        rotulo_diagnostico: str = "Diagnóstico",
    ) -> None:
        # Desenho do núcleo (ultra-core 0.7.0): painel de até 72 colunas,
        # pares rótulo accent/valor padrão, itens resumidos, nada cinza.
        # A cópia própria que vivia aqui (caixa de 48, notas em cinza) foi
        # apagada; só fica o ponto de monkeypatch histórico. O
        # summary_downloads é direto o do núcleo (que chama este summary).
        funcao = globals().get("summary")
        if funcao is not None and funcao is not _summary_original:
            funcao(
                title,
                rows,
                notes=notes,
                cols=cols,
                subtitle=subtitle,
                elapsed=elapsed,
                lead=lead,
                itens=itens,
                rotulo_itens=rotulo_itens,
                unidade_itens=unidade_itens,
                max_itens=max_itens,
                qualidade=qualidade,
                rotulo_qualidade=rotulo_qualidade,
                diagnostico=diagnostico,
                rotulo_diagnostico=rotulo_diagnostico,
            )
            return
        super().summary(
            title,
            rows,
            notes=notes,
            cols=cols,
            subtitle=subtitle,
            elapsed=elapsed,
            lead=lead and not self._ultima_linha_vazia,
            itens=itens,
            rotulo_itens=rotulo_itens,
            unidade_itens=unidade_itens,
            max_itens=max_itens,
            qualidade=qualidade,
            rotulo_qualidade=rotulo_qualidade,
            diagnostico=diagnostico,
            rotulo_diagnostico=rotulo_diagnostico,
        )
        # Mesmo respiro do painel: um branco depois do resumo, sem
        # duplicar o que o núcleo novo já pôs nem branco interno.
        if not self._ultima_linha_vazia and not self._em_bloco_aberto_local():
            self.emit("")

    def rule(
        self, char: str | None = None, cols: int | None = None, color: str | None = None
    ) -> None:
        ch = char or self.heavy_bar_char()
        n = cols if cols is not None else self.width()
        cor = globals()["HIGHLIGHT"] if color is None else color
        self.emit(f"{self.c(cor)}{ch * n}{self.c(globals()['RESET'])}")

    def install_logging(self, level: int | None = None) -> TqdmLoggingHandler:
        explicito = level is not None
        if level is None:
            level = (
                logging.WARNING
                if self.quiet
                else logging.DEBUG
                if self.verbose
                else logging.INFO
            )
        raiz = logging.getLogger()
        for handler in list(raiz.handlers):
            raiz.removeHandler(handler)
        handler = TqdmLoggingHandler(bypass_quiet=explicito)
        handler.setFormatter(logging.Formatter("%(message)s"))
        raiz.addHandler(handler)
        raiz.setLevel(level)
        for ruidoso in (
            "httpx",
            "httpcore",
            "urllib3",
            "asyncio",
            "PIL",
            "hpack",
            "h2",
        ):
            logging.getLogger(ruidoso).setLevel(max(level, logging.WARNING))
        return handler


_terminal = _TerminalQobuz(
    accent=Accent(rgb=_color._ACCENT_RGB),
    saida=lambda texto, fim: globals()["_write_locked"](texto, fim),
)

# Instância padrão (mesmo nome do tidal: ui.padrao).
padrao = _terminal
print_lock = _terminal.print_lock


def apresentacao(largura: int | None = None) -> Apresentacao:
    """A apresentação unificada (ultra-core 0.7) ligada a este terminal.

    É o desenho único de todos os modos (painel com conteúdo, pares
    ``rótulo: valor`` com accent só no rótulo, legenda, bloco por item,
    resumo explicado), o mesmo do tidal-dl-ultra.
    """
    return Apresentacao(_terminal, largura=largura)


_track_index = _terminal._indice
_track_view = _terminal._vista


class Painel(_PainelNucleo):
    """Painel de relatório no desenho único (``Apresentacao.painel``).

    Mesma API histórica (``kv``/``ok``/``warn``/``error``/``info``/
    ``text``/``detail``/``rule`` encadeáveis + ``emit``), desenho novo:
    título sem emoji (não desalinha a caixa), pares ``Rótulo: valor``
    com accent só no rótulo, mensagens com marcador ``[+]``/``[!]``/
    ``[i]`` colorido e explicação na cor padrão -- igual ao tidal.
    """

    # tom histórico -> (marcador, cor do marcador)
    _MARCADORES = {
        "ok": ("+", "SUCCESS"),
        "warn": ("!", "WARNING"),
        "err": ("!", "ERROR"),
        "info": ("i", ""),
    }

    def __init__(self, title: Any, cols: int | None = None) -> None:
        # Emoji no título desalinhava a caixa (largura varia por
        # terminal); o desenho único dispensa o glifo.
        limpo = re.sub(r"^[^\w\[]+", "", str(title), flags=re.UNICODE).strip()
        super().__init__(limpo or str(title), cols=cols, terminal=_terminal)

    def __bool__(self) -> bool:
        return bool(self._items)

    def _internas(self) -> list[Any]:
        # Largura única da apresentação, sem passar do terminal estreito.
        ap = apresentacao(largura=_terminal.largura_caixa(self.cols))
        interno = ap.largura - 4
        largura_rotulo = min(
            30,
            max(
                (_cell_width(item[1]) for item in self._items if item[0] == "kv"),
                default=0,
            ),
        )
        internas: list[Any] = []
        for item in self._items:
            tipo = item[0]
            if tipo == "kv":
                # Par do desenho único (rótulo accent com ":", valor padrão),
                # alinhado com os demais kv do painel.
                internas += ap._linhas_par(
                    Par(str(item[1]), item[2]), interno, "", largura_rotulo
                )
            elif tipo == "msg":
                marcador, nome_cor = self._MARCADORES.get(item[1], ("i", ""))
                cor = (
                    _terminal.c(globals()[nome_cor])
                    if nome_cor
                    else _terminal.accent.escape
                )
                reset = _terminal.c(globals()["RESET"])
                partes = quebrar_linhas(str(item[2]), max(10, interno - 4)) or [""]
                internas.append(f"{cor}[{marcador}]{reset} {partes[0]}")
                internas.extend("    " + parte for parte in partes[1:])
            elif tipo in ("text", "detail"):
                recuo = " " * int(item[1])
                partes = quebrar_linhas(
                    str(item[2]), max(10, interno - len(recuo))
                ) or [""]
                internas.extend(
                    colorir_rotulo(recuo + parte, _terminal) for parte in partes
                )
            else:
                internas.append(BOX_RULE)
        return internas

    def render(self) -> list[str]:
        if not self._items:
            return []
        ap = apresentacao(largura=_terminal.largura_caixa(self.cols))
        return _terminal.caixa(self.titulo, self._internas(), largura_exata=ap.largura)

    def lines(self) -> list:
        return self._internas() if self._items else []

    def emit(self, lead: bool = True) -> None:
        if not self._items:
            return
        # Mesmo caminho do header/emit_box: respiro exato de um
        # branco antes e um depois (a linha seguinte, ex. capa,
        # nunca agarrada na borda nem com branco dobrado), na
        # largura do desenho único.
        ap = apresentacao(largura=_terminal.largura_caixa(self.cols))
        _terminal.emit_box(self.titulo, self._internas(), cols=ap.largura, lead=lead)


class TqdmLoggingHandler(_terminal_nucleo._HandlerTerminal):
    """Handler de logging pelo terminal (avisos/erros escapam do quiet).

    `bypass_quiet=True` quando --log-level foi passado: o nível do logging
    já decide o que chega, sem o gate de --quiet por cima.
    """

    def __init__(
        self, bypass_quiet: bool = False, terminal: TerminalUI | None = None
    ) -> None:
        super().__init__(terminal or _terminal, bypass_quiet=bypass_quiet)

    def emit(self, record: logging.LogRecord) -> None:
        if estado.atalho:
            # Log intermediário não vaza p/ o resultado do Atalho
            # (nem com --log-level explícito): espera no buffer, como
            # aviso/erro, e só aparece se não houver resumo.
            try:
                _registrar_buffer_atalho(self.format(record))
            except Exception:
                self.handleError(record)
            return
        super().emit(record)


# ---------------------------------------------------------------------------
# Fachada de módulo (assinaturas históricas)
# ---------------------------------------------------------------------------
def redefinir_estado() -> None:
    """Volta todos os campos de `estado` ao padrão, na mesma instância."""
    for campo in dataclasses.fields(EstadoUI):
        if campo.default_factory is not dataclasses.MISSING:
            setattr(estado, campo.name, campo.default_factory())
        else:
            setattr(estado, campo.name, campo.default)
    _terminal._redefinir_ponte()
    _mod_demora = sys.modules.get("qobuz_dl.auxiliares.demora")
    if _mod_demora is not None:
        _reiniciar = getattr(_mod_demora, "reiniciar_linha_viva", None)
        if callable(_reiniciar):
            _reiniciar()


@contextlib.contextmanager
def estado_temporario(**campos: Any) -> Iterator[EstadoUI]:
    """Muda campos de `estado` dentro do bloco e restaura tudo ao sair."""
    antes = dataclasses.asdict(estado)
    for nome in campos:
        if nome not in antes:
            raise AttributeError(f"EstadoUI não tem o campo '{nome}'")
    try:
        for nome, valor in campos.items():
            setattr(estado, nome, valor)
        yield estado
    finally:
        for nome, valor in antes.items():
            setattr(estado, nome, valor)


_SEM_VALOR = object()


def configure(
    quiet: bool | None = None,
    verbose: bool | None = None,
    color: bool | None = None,
    unicode: bool | None = None,
    ui_mode: str | None = None,
    layout_interativo: str | None = None,
    *,
    espelho: Any = _SEM_VALOR,
    atalho: Any = _SEM_VALOR,
    accent: Any = None,
    estilo_caixa: str | None = None,
    teto_caixa: int | None = None,
) -> None:
    """Configure UI system (color, Unicode, quiet/verbose modes).

    `espelho` (modo Atalho) é aceito aqui porque o `TerminalUI.configure`
    do núcleo não o conhece; `accent`/`estilo_caixa`/`teto_caixa` são os
    parâmetros do núcleo. O `accent` em texto é resolvido aqui antes de
    descer: nome de cor (`red`/`vermelho`) vale igual ao `R;G;B`, e valor
    inválido avisa e cai na cor padrão, sem bloquear (o núcleo sozinho só
    entende `R;G;B` e descartava o resto em silêncio).
    """
    if accent is not None and not isinstance(accent, Accent):
        rgb = _color.resolver_accent_rgb(accent)
        if rgb is not None:
            accent = Accent(rgb=rgb)
        elif str(accent).strip():
            warn(_color.aviso_accent_invalido(accent, origem="informado"))
            accent = Accent(rgb=_color._DEFAULT_ACCENT_RGB)
    _terminal.configure(
        accent=accent,
        quiet=quiet,
        verbose=verbose,
        color=color,
        unicode=unicode,
        estilo_caixa=estilo_caixa,
        teto_caixa=teto_caixa,
        ui_mode=ui_mode,
        layout_interativo=layout_interativo,
    )
    if espelho is not _SEM_VALOR:
        estado.espelho = espelho
    if atalho is not _SEM_VALOR:
        _definir_atalho(bool(atalho))


def _definir_atalho(ligado: bool) -> None:
    """Liga/desliga o gate do Atalho sem perder linha guardada.

    Ligar (False->True) começa um resultado novo. Desligar antes do
    resumo (comando que não baixa, ex.: `fila listar --atalho`)
    descarrega o buffer: aquilo era saída de verdade, não intermediário.
    """
    if ligado and not estado.atalho:
        estado.atalho_buffer.clear()
        estado.atalho_resumo_emitido = False
    elif not ligado and estado.atalho and not estado.atalho_resumo_emitido:
        _descarregar_buffer_atalho()
    estado.atalho = ligado
    try:
        _terminal.atalho = bool(ligado)
    except Exception:
        pass


def _descarregar_buffer_atalho() -> None:
    linhas = list(estado.atalho_buffer)
    estado.atalho_buffer.clear()
    if not linhas:
        return
    with _terminal.print_lock:
        for texto, fim in linhas:
            _write_locked(texto, fim)


def garantir_logging_atalho() -> None:
    """Garante o handler de log com gate do Atalho instalado.

    Sem handler nosso na raiz, o logging cai no `lastResort` do
    stdlib e escreve direto no stderr -- vazamento que o CI pegou
    conforme a ordem dos testes. Nível atual preservado.
    """
    raiz = logging.getLogger()
    if not any(isinstance(h, TqdmLoggingHandler) for h in raiz.handlers):
        _terminal.install_logging(level=raiz.level or None)


def emitir_resultado_atalho(texto: Any = "", end: str = "\n") -> None:
    """Imprime O resultado do Atalho (resumo total/texto final único).

    Descarta tudo que ficou no buffer (barra não entra aqui, aviso/
    erro/log intermediário sim) e marca o resumo como emitido: nada
    que vier depois entra no resultado. Fora do modo Atalho é só um
    `emit_always` comum.
    """
    estado.atalho_buffer.clear()
    estado.atalho_resumo_emitido = True
    estava = estado.atalho
    estado.atalho = False
    try:
        _terminal.emit_always(texto, end=end)
    finally:
        estado.atalho = estava


def encerrar_saida_atalho() -> None:
    """Fecha a saída do Atalho no fim do processo (cli.main).

    Resumo emitido: o buffer tardio é descartado (resultado é só o
    resumo). Sem resumo (erro fatal, uso errado, login): o buffer é
    o resultado e sai inteiro, em vez de resultado vazio.
    """
    if estado.atalho and not estado.atalho_resumo_emitido:
        _descarregar_buffer_atalho()
    else:
        estado.atalho_buffer.clear()
    estado.atalho = False
    estado.atalho_resumo_emitido = False


class _FaixaLocal:
    """Bloco de faixa da ponte local (mesma API do FaixaRenderer)."""

    def __init__(self, terminal: Any) -> None:
        self._terminal = terminal

    def baixando(self, mensagem: Any) -> None:
        self._terminal.progress(mensagem)

    def etapa(self, mensagem: Any) -> None:
        self._terminal.step_inline(mensagem)

    def anotar_ramo(self, rotulo: str, *itens: Any) -> None:
        self._terminal.anotar_ramo(rotulo, *itens)

    def letras(self, mensagem: Any) -> None:
        self._terminal.lyrics(mensagem)

    def audio_transferido(self, mensagem: Any) -> None:
        self._terminal.done(mensagem)

    def existente(self, mensagem: Any) -> None:
        self._terminal.skip(mensagem)

    def concluir(self, titulo: Any, sucesso: bool = True) -> None:
        self._terminal.finish_track_view(titulo, sucesso)


class _RendererLocal:
    """Renderer p/ núcleo antigo: mesmo contrato, desenho do terminal."""

    def __init__(self, terminal: Any) -> None:
        self.terminal = terminal

    def configure(self, **kwargs: Any) -> None:
        self.terminal.configure(**kwargs)

    @property
    def apresentacao(self) -> Any:
        return self.terminal.apresentacao()

    def emitir(self, *blocos: Any, sempre: bool = False) -> None:
        self.terminal.emitir_blocos(*blocos, sempre=sempre)

    def painel_linhas(
        self, titulo: Any, *, pares: Any = (), linhas: Any = (), **kwargs: Any
    ) -> Bloco:
        return Bloco.painel(
            self.apresentacao.painel(titulo, pares=pares, linhas=linhas, **kwargs)
        )

    def painel(
        self,
        titulo: Any,
        *,
        pares: Any = (),
        linhas: Any = (),
        sempre: bool = False,
        **kwargs: Any,
    ) -> None:
        self.emitir(
            self.painel_linhas(titulo, pares=pares, linhas=linhas, **kwargs),
            sempre=sempre,
        )

    def cabecalho(self, kind: Any, rows: Any, **kwargs: Any) -> None:
        self.terminal.header(kind, rows, **kwargs)

    def resumo(self, title: Any, rows: Any = (), **kwargs: Any) -> None:
        self.terminal.summary(title, rows, **kwargs)

    def resumo_downloads(
        self, kind: Any, name: Any, success: int, total: int, **kwargs: Any
    ) -> None:
        self.terminal.summary_downloads(kind, name, success, total, **kwargs)

    def definir_atalho(self, ligado: bool) -> None:
        _definir_atalho(bool(ligado))
        if ligado:
            garantir_logging_atalho()

    def resultado_atalho(self, texto: Any = "") -> None:
        emitir_resultado_atalho(texto)

    def encerrar_atalho(self) -> None:
        encerrar_saida_atalho()

    def separador(self) -> None:
        self.terminal.separator()

    @contextlib.contextmanager
    def bloco_faixa(
        self, indice: str | None = None, *, paralelo: bool = False, titulo: Any = None
    ) -> Iterator[_FaixaLocal]:
        token_indice = self.terminal.set_track_index(indice)
        # Terminal antigo/fake sem `titulo`: clone desencontrado
        # continua igual, sem receber argumento que não declara.
        if _aceita_kwarg(self.terminal.begin_track_view, "titulo"):
            token_vista = self.terminal.begin_track_view(
                parallel=paralelo, titulo=titulo
            )
        else:
            token_vista = self.terminal.begin_track_view(parallel=paralelo)
        try:
            yield _FaixaLocal(self.terminal)
        finally:
            self.terminal.end_track_view(token_vista)
            self.terminal.reset_track_index(token_indice)

    def linha_viva(self, mensagem: Any) -> None:
        self.terminal.step_inline(mensagem)

    def limpar_linha_viva(self) -> None:
        metodo = getattr(self.terminal, "limpar_linha_viva", None)
        if callable(metodo):
            metodo()

    def permanente(self, mensagem: Any, *, sempre: bool = False) -> None:
        if sempre:
            self.terminal.emit_always(mensagem)
        else:
            self.terminal.emit(mensagem)

    def etapa(self, mensagem: Any) -> None:
        self.terminal.step(mensagem)

    def ok(self, mensagem: Any) -> None:
        self.terminal.ok(mensagem)

    def aviso(self, mensagem: Any) -> None:
        self.terminal.warn(mensagem)

    def erro(self, mensagem: Any) -> None:
        self.terminal.error(mensagem)

    def detalhe(self, mensagem: Any, indent: int = 4) -> None:
        self.terminal.detail(mensagem, indent=indent)

    def emissor_ordenado(
        self,
        grupos: Any,
        *,
        texto_viva: Any = None,
        espera_viva_s: float = 5.0,
        relogio: Any = None,
    ) -> Any:
        """Emissão ordenada por álbum -- SÓ do ``tags``, nunca do download."""
        from ultra_core.ui.emissor import EmissorOrdenado

        viva = self.linha_viva if self.terminal.suporta_linha_viva() else None
        return EmissorOrdenado(
            grupos,
            emitir=lambda bloco: self.emitir(bloco),
            linha_viva=viva,
            limpar_viva=self.limpar_linha_viva,
            texto_viva=texto_viva,
            espera_viva_s=espera_viva_s,
            relogio=relogio or time.monotonic,
        )


def renderer() -> Any:
    """Renderer único do terminal atual (núcleo novo ou ponte local)."""
    return _terminal.renderer()


def emitir_blocos(*blocos: Any, sempre: bool = False) -> None:
    _terminal.emitir_blocos(*blocos, sempre=sempre)


def definir_atalho(ligado: bool) -> None:
    """Gate do Atalho centralizado (um só, terminal e renderer)."""
    _definir_atalho(bool(ligado))
    if ligado:
        garantir_logging_atalho()


def raw_width(fallback: tuple[int, int] = FALLBACK) -> int:
    return _terminal.raw_width(fallback)


def raw_height(fallback: tuple[int, int] = FALLBACK) -> int:
    return _terminal.raw_height(fallback)


def width(max_width: int = MAX_WIDTH, min_width: int = MIN_WIDTH) -> int:
    return _terminal.width(max_width, min_width)


def report_width() -> int:
    return _terminal.report_width()


def layout() -> str:
    return _terminal.layout()


def is_narrow() -> bool:
    return _terminal.is_narrow()


def compact_mode(columns: int | None = None) -> bool:
    return _terminal.compact_mode(columns)


def progress_ncols() -> int:
    return _terminal.progress_ncols()


def color_enabled() -> bool:
    """Check if color output is currently enabled."""
    if estado.color_enabled is None:
        estado.color_enabled = bool(_detect_color())
    return bool(estado.color_enabled)


def unicode_enabled() -> bool:
    """Check if Unicode output is currently enabled."""
    if estado.unicode_enabled is None:
        estado.unicode_enabled = bool(_detect_unicode())
    return bool(estado.unicode_enabled)


def c(code: str) -> str:
    """Apply color escape sequence if color is enabled, otherwise empty."""
    return code if color_enabled() else ""


def _glyph(fancy: str, plain: str) -> str:
    return fancy if unicode_enabled() else plain


def heavy_bar_char() -> str:
    return _terminal.heavy_bar_char()


def light_bar_char() -> str:
    return _terminal.light_bar_char()


def block_char() -> str:
    return _terminal.block_char()


def tree_last() -> str:
    return _terminal.tree_last()


def tree_mid() -> str:
    return _terminal.tree_mid()


def emit(text: Any = "", end: str = "\n") -> None:
    """Print a message unless quiet mode is active."""
    _terminal.emit(text, end=end)


def emit_always(text: Any = "", end: str = "\n") -> None:
    """Print a message regardless of quiet mode (for critical output)."""
    _terminal.emit_always(text, end=end)


def emit_json(data: Any) -> None:
    _terminal.emit_json(data)


def emit_wrapped(linha: Any, cols: int | None = None) -> None:
    _terminal.emit_wrapped(linha, cols)


def separator() -> None:
    _terminal.separator()


def blank() -> None:
    _terminal.blank()


def step_inline(message: Any) -> None:
    _terminal.step_inline(message)


def format_index(
    track: Any,
    total: Any = None,
    disc: Any = None,
    disc_total: Any = 1,
    playlist: bool = False,
) -> str:
    return TerminalUI.format_index(track, total, disc, disc_total, playlist)


def index_from_meta(
    track_meta: dict[str, Any] | None,
    album_meta: dict[str, Any] | None = None,
    display_index: Any = None,
    display_total: Any = None,
) -> str:
    """Índice único de exibição da faixa (árvore, barra e resumo).

    Regra aprovada, sempre pelo ``format_index`` do núcleo, com zero à
    esquerda: álbum de 1 disco ``01/03``, multi-disco ``01.01``, faixa
    avulsa ``03/12`` com o total conhecido e ``03`` sem total, playlist
    ``01/20`` (posição com o total da playlist; sem total, ``01``).
    ``display_index``/``display_total`` são a posição/total na playlist
    quando a exibição é pela playlist, não pelo álbum da faixa.
    """
    if display_index:
        # Playlist: posição com total. O núcleo, com playlist=True,
        # omitia o total ([01]); aqui o total entra no format_index.
        return format_index(display_index, display_total)
    # O Qobuz nem sempre manda tracks_count; sem ele o índice saía [01] em
    # vez de [01/03] (o tidal sempre tem o total). Completa com o que
    # houver de total conhecido: tracks_count/track_count do álbum ou do
    # álbum aninhado na faixa avulsa, ou o tamanho da lista de faixas.
    album_meta = dict(album_meta or {})
    aninhado = (track_meta or {}).get("album") or {}
    if not album_meta.get("tracks_count"):
        itens = (album_meta.get("tracks") or {}).get("items") or []
        itens_aninhados = (aninhado.get("tracks") or {}).get("items") or []
        total = (
            aninhado.get("tracks_count")
            or album_meta.get("track_count")
            or aninhado.get("track_count")
            or (len(itens) if itens else None)
            or (len(itens_aninhados) if itens_aninhados else None)
        )
        if total:
            album_meta["tracks_count"] = total
    if not album_meta.get("media_count") and not aninhado.get("media_count"):
        discos = (track_meta or {}).get("media_count")
        if discos:
            album_meta["media_count"] = discos
    return _terminal.index_from_meta(track_meta, album_meta)


def set_track_index(value: str | None) -> contextvars.Token[str]:
    return _terminal.set_track_index(value)


def reset_track_index(token: contextvars.Token[str]) -> None:
    _terminal.reset_track_index(token)


def run_in_executor(loop: Any, executor: Any, fn: Any, *args: Any) -> Any:
    """run_in_executor que PRESERVA o contexto (índice/vista da faixa)."""
    ctx = contextvars.copy_context()
    return loop.run_in_executor(executor, ctx.run, fn, *args)


def begin_track_view(parallel: bool = False, titulo: Any = None) -> Any:
    return _terminal.begin_track_view(parallel, titulo=titulo)


def end_track_view(token: Any) -> None:
    _terminal.end_track_view(token)


def finish_track_view(title: Any, success: bool) -> None:
    _terminal.finish_track_view(title, success)


def anotar_ramo(rotulo: str, *itens: Any) -> None:
    """Anota um ramo extra da árvore (bônus do núcleo)."""
    _terminal.anotar_ramo(rotulo, *itens)


def tagged_lines(kind: str, message: Any) -> list[str]:
    return _terminal.tagged_lines(kind, message)


def _tagged(color: str, tag: str, message: Any) -> list[str]:
    return _terminal._tagged(color, tag, message)


def _emit_kind(kind: str, message: Any) -> None:
    _terminal._emit_kind(kind, message)


def _vista_de_dict(dados: Any) -> Any:
    """Aceita o dict histórico da vista nos helpers do bloco concluído."""
    if isinstance(dados, dict):
        vista = _terminal_nucleo._VistaFaixa(bool(dados.get("parallel")))
        vista.audio = dados.get("audio", "")
        vista.letras = list(dados.get("lyrics", []))
        vista.existente = bool(dados.get("existing"))
        vista.aberto = bool(dados.get("aberto"))
        vista.erro = bool(dados.get("erro"))
        return vista
    return dados


def _linhas_do_bloco(title: Any, state: Any, concluida: bool = True) -> list[str]:
    return _terminal._linhas_do_bloco(title, _vista_de_dict(state), concluida)


def _emit_bloco_concluido(title: Any, state: Any, concluida: bool = True) -> None:
    _terminal._emit_bloco(title, _vista_de_dict(state), concluida)


def ok(message: Any) -> None:
    _terminal.ok(message)


def warn(message: Any) -> None:
    _terminal.warn(message)


def error(message: Any) -> None:
    _terminal.error(message)


def step(message: Any) -> None:
    _terminal.step(message)


def info(message: Any) -> None:
    _terminal.info(message)


def skip(message: Any) -> None:
    _terminal.skip(message)


def detail(message: Any, indent: int = 4) -> None:
    _terminal.detail(message, indent=indent)


def debug(message: Any) -> None:
    _terminal.debug(message)


def rule(
    char: str | None = None, cols: int | None = None, color: str | None = None
) -> None:
    _terminal.rule(char, cols, color=color)


def progress(message: Any) -> None:
    _terminal.progress(message)


def search(message: Any) -> None:
    _terminal.search(message)


def done(message: Any) -> None:
    _terminal.done(message)


def lyrics(message: Any) -> None:
    _terminal.lyrics(message)


def faint(text: Any) -> str:
    return _terminal.faint(text)


def dim(text: Any) -> str:
    return _terminal.dim(text)


def tail(message: str, text: Any) -> str:
    return _terminal.tail(message, text)


def join_meta(*parts: Any) -> str:
    return _terminal.join_meta(*parts)


def box_style_name() -> str:
    return _terminal.box_style_name()


def box_width(cols: int | None = None) -> int:
    return _terminal.largura_caixa(cols)


def box(
    title: Any, lines: Iterable[Any], cols: int | None = None, color: str | None = None
) -> list[str]:
    # color=None = accent (HIGHLIGHT histórico); cor explícita vai à borda.
    return _terminal.box(title, lines, cols=cols, color=color)


def emit_box(
    title: Any,
    lines: Iterable[Any],
    cols: int | None = None,
    color: str | None = None,
    always: bool = False,
    lead: bool = True,
) -> None:
    _terminal.emit_box(title, lines, cols=cols, color=color, always=always, lead=lead)


def header(
    kind: Any,
    rows: Iterable[tuple[Any, Any]],
    cols: int | None = None,
    fit: bool = False,
    lead: bool = True,
) -> None:
    _terminal.header(kind, rows, cols=cols, fit=fit, lead=lead)


def summary(
    title: Any,
    rows: Iterable[tuple[Any, Any, str]] = (),
    notes: Iterable[Any] = (),
    cols: int | None = None,
    subtitle: str = "",
    elapsed: float | None = None,
    lead: bool = True,
    *,
    itens: Iterable[Any] = (),
    rotulo_itens: str = "Itens",
    unidade_itens: str = "faixas",
    max_itens: int | None = 5,
    qualidade: str = "",
    rotulo_qualidade: str = "Qualidade entregue",
    diagnostico: str = "",
    rotulo_diagnostico: str = "Diagnóstico",
) -> None:
    _terminal.summary(
        title,
        rows,
        notes=notes,
        cols=cols,
        subtitle=subtitle,
        elapsed=elapsed,
        lead=lead,
        itens=itens,
        rotulo_itens=rotulo_itens,
        unidade_itens=unidade_itens,
        max_itens=max_itens,
        qualidade=qualidade,
        rotulo_qualidade=rotulo_qualidade,
        diagnostico=diagnostico,
        rotulo_diagnostico=rotulo_diagnostico,
    )


def _grupos_qualidade(qualidade: str) -> list[tuple[str, str]]:
    """Grupos (qualidade, contagem) do agregado real misto.

    ``FLAC 24bit/192kHz · 1 faixa · FLAC 24bit/96kHz · 14 faixas``
    vira dois grupos; uniforme ou texto livre devolve um só (o
    desenho de sempre, sem árvore).
    """
    partes = [parte.strip() for parte in str(qualidade or "").split(" · ")]
    if len(partes) < 4 or len(partes) % 2:
        return [(str(qualidade or ""), "")] if qualidade else []
    grupos = []
    for i in range(0, len(partes), 2):
        if not re.fullmatch(r"\d+ faixas?", partes[i + 1]):
            return [(str(qualidade), "")]
        grupos.append((partes[i], partes[i + 1]))
    return grupos


def summary_downloads(
    kind: Any,
    name: Any,
    success: int,
    total: int,
    skipped: int = 0,
    failed: int = 0,
    notes: Iterable[Any] = (),
    existing: int = 0,
    partial: int = 0,
    elapsed: float | None = None,
    total_bytes: float | None = None,
    *,
    itens: Iterable[Any] = (),
    rotulo_itens: str = "Itens",
    unidade_itens: str = "faixas",
    max_itens: int | None = 5,
    qualidade: str = "",
    rotulo_qualidade: str = "Qualidade entregue",
    diagnostico: str = "",
    rotulo_diagnostico: str = "Diagnóstico",
    pares: Iterable[Any] = (),
    cols: int | None = None,
    lead: bool = True,
) -> None:
    # Qualidade mista desce em árvore escalonada: uma linha indentada
    # por qualidade real/contagem, sem linha gigante nem cortar
    # qualidade/contagem em tela estreita (40/37). Rótulo em accent
    # só antes de ":" (desenho de pares do núcleo).
    _grupos = _grupos_qualidade(qualidade)
    if len(_grupos) > 1:
        pares = (
            list(pares)
            + [(rotulo_qualidade, "")]
            + [
                (
                    f"  {'└─' if i == len(_grupos) - 1 else '├─'} {grupo}",
                    contagem,
                )
                for i, (grupo, contagem) in enumerate(_grupos)
            ]
        )
        qualidade = ""
    _extra_resumo: dict[str, Any] = {}
    if partial:
        # Núcleo novo conta parcial; núcleo do pin mostra o par
        # (quem chama já inclui) -- nunca some nem vira sucesso.
        try:
            import inspect as _inspect

            if "partial" in _inspect.signature(_terminal.summary_downloads).parameters:
                _extra_resumo["partial"] = partial
        except (TypeError, ValueError):
            pass
    _terminal.summary_downloads(
        kind,
        name,
        success,
        total,
        skipped=skipped,
        failed=failed,
        notes=notes,
        existing=existing,
        **_extra_resumo,
        elapsed=elapsed,
        total_bytes=total_bytes,
        itens=itens,
        rotulo_itens=rotulo_itens,
        unidade_itens=unidade_itens,
        max_itens=max_itens,
        qualidade=qualidade,
        rotulo_qualidade=rotulo_qualidade,
        diagnostico=diagnostico,
        rotulo_diagnostico=rotulo_diagnostico,
        pares=pares,
        cols=cols,
        lead=lead,
    )


def stats_text(
    size_bytes: float | None, seconds: float | None, transferred: float | None = None
) -> str:
    return _terminal.stats_text(size_bytes, seconds, transferred)


def format_elapsed(seconds: Any) -> str:
    return TerminalUI.format_elapsed(seconds)


def format_bytes(size: Any) -> str:
    return TerminalUI.format_bytes(size)


def format_speed(size: Any, seconds: Any) -> str:
    return _terminal.format_speed(size, seconds)


def format_clock(seconds: Any) -> str:
    return TerminalUI.format_clock(seconds)


def elapsed_row(seconds: Any) -> tuple[str, str, str]:
    return _terminal.elapsed_row(seconds)


def bar_gauge(value: float, peak: float | None, max_blocks: int | None = None) -> str:
    return _terminal.bar_gauge(value, peak, max_blocks)


def wrapped(text: Any, indent: int = 0, cols: int | None = None) -> None:
    _terminal.wrapped(text, indent=indent, cols=cols)


def wrap_ansi_line(linha: Any, cols: int | None = None) -> list[str]:
    return quebrar_linha_ansi(linha, cols or report_width())


def wrap_indented(text: Any, indent: int, cols: int | None = None) -> list[str]:
    return _terminal.wrap_indented(text, indent, cols)


def labeled_lines(label: str, text: Any, cols: int) -> list[str]:
    return _terminal.labeled_lines(label, text, cols)


def resumo_linhas(
    rotulo: str,
    valor: Any,
    explicacao: str = "",
    *,
    cor_rotulo: str = "",
    cor_valor: str = "",
    cor_explicacao: str = "",
    reset: str = "",
    larg_rotulo: int = 26,
    cols: int | None = None,
) -> list[str]:
    """Linhas de resumo "• Rótulo : valor  explicação", com cores.

    Wrapper local: o `resumo_linhas` do núcleo descarta as cores, e os
    relatórios retroativos daqui dependem delas.
    """
    cols = int(cols or report_width())
    valor = str(valor)
    if cols >= NARROW:
        rot = pad_cells(rotulo, larg_rotulo)
        linha = f"{cor_rotulo} • {rot}:{reset} {cor_valor}{valor}{reset}"
        if explicacao:
            linha += f"  {cor_explicacao}{explicacao}{reset}"
        return wrap_ansi_line(linha, cols)
    saida = wrap_ansi_line(
        f"{cor_rotulo} • {rotulo}:{reset} {cor_valor}{valor}{reset}", cols
    )
    if explicacao:
        saida += wrap_ansi_line(f"   {cor_explicacao}{explicacao}{reset}", cols)
    return saida


def _cell_width(text: Any) -> int:
    """Measure terminal cells, ignoring ANSI control sequences.

    Medida histórica (prompt_toolkit): ✔/✖/⚙ valem 1 célula aqui; no
    núcleo valem 2 (faixas de emoji), o que desalinharia a borda direita
    dos resumos/painéis em relação ao desenho de sempre.
    """
    clean = re.sub(
        r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))", "", str(text)
    )
    try:
        from prompt_toolkit.utils import get_cwidth

        return get_cwidth(clean)
    except ImportError:
        total = 0
        for char in clean:
            if unicodedata.combining(char) or char in "\u200d\ufe0f":
                continue
            total += 2 if unicodedata.east_asian_width(char) in {"W", "F"} else 1
        return total


def _wrap_lines(text: Any, limit: Any) -> list[str]:
    return quebrar_linhas(text, limit)


def truncate(text: Any, limit: Any) -> str:
    text = str(text)
    limit = max(0, int(limit))
    if _cell_width(text) <= limit:
        return text
    if limit <= 3:
        result = ""
        for char in text:
            if _cell_width(result + char) > limit:
                break
            result += char
        return result
    result = ""
    for char in text:
        if _cell_width(result + char) > limit - 3:
            break
        result += char
    return result + "..."


def _truncar_celulas_viva(texto: Any, limite: Any) -> str:
    """Trunca a linha viva por células visíveis (ANSI não conta).

    Limite é largura do terminal menos uma coluna, piso 8: ocupar
    a última coluna quebra a linha no a-Shell e cada redesenho
    vira permanente repetida. Reticências dentro do limite e
    reset preservado p/ a cor não vazar p/ a linha seguinte.
    """
    limite = max(8, int(limite))
    bruto = str(texto)
    if _cell_width(bruto) <= limite:
        return bruto
    partes: list[str] = []
    largura = 0
    pos = 0
    for achado in re.finditer(
        r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))", bruto
    ):
        for caractere in bruto[pos : achado.start()]:
            celulas = _cell_width(caractere)
            if largura + celulas > limite - 1:
                partes.append("…")
                if "\x1b[" in bruto:
                    partes.append("\x1b[0m")
                return "".join(partes)
            partes.append(caractere)
            largura += celulas
        partes.append(achado.group(0))
        pos = achado.end()
    for caractere in bruto[pos:]:
        celulas = _cell_width(caractere)
        if largura + celulas > limite - 1:
            partes.append("…")
            if "\x1b[" in bruto:
                partes.append("\x1b[0m")
            return "".join(partes)
        partes.append(caractere)
        largura += celulas
    return "".join(partes)


def pad_cells(text: Any, cols: Any) -> str:
    text = str(text)
    return text + " " * max(0, int(cols) - _cell_width(text))


def center_cells(text: Any, cols: Any) -> str:
    text = truncate(text, cols)
    pad = max(0, int(cols) - _cell_width(text))
    left = pad // 2 + (pad & int(cols) & 1)
    return " " * left + text + " " * (pad - left)


def install_logging(level: int | None = None) -> TqdmLoggingHandler:
    return _terminal.install_logging(level)


# Originais p/ detectar monkeypatch (a subclasse consulta os globais).
_emit_original = emit
_summary_original = summary
_emit_always_original = emit_always
_raw_width_original = raw_width
_raw_height_original = raw_height
_width_original = width
_box_width_original = box_width
_emit_kind_original = _emit_kind
_color_enabled_original = color_enabled
_unicode_enabled_original = unicode_enabled


class _ModuloShim(types.ModuleType):
    """Propaga atribuições históricas ao terminal do núcleo."""

    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if nome == "_track_index":
            _terminal._indice = valor
        elif nome == "_track_view":
            _terminal._vista = valor


sys.modules[__name__].__class__ = _ModuloShim
