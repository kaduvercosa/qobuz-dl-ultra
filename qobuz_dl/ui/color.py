# ==============================================================================
# MÓDULO: color.py (shim do ultra-core, Fase 4)
# DESCRIÇÃO: constantes de cor ANSI do programa e cor de destaque (accent).
# A implementação (detecção, presets, preview, derivados do accent) vive no
# núcleo compartilhado (`ultra_core.ui.cor`); aqui só ficam as amarras deste
# programa:
#   - `just_fix_windows_console()` do colorama (liga VT no Windows legado sem
#     trocar sys.stdout -- NUNCA voltar a `colorama.init(autoreset=True)`,
#     que removia ANSI fora de TTY e duplicava resets);
#   - a decisão única COLOR_ON no import: as constantes já nascem vazias com
#     a cor desligada, porque centenas de prints usam {CYAN}/{OFF} direto,
#     sem passar por ui.c() (--no-color/NO_COLOR têm de valer neles também);
#   - ler `accent_color` do config.ini deste programa (perfil incluso) e
#     entregar o valor ao núcleo como parâmetro -- o núcleo não lê config.
# ==============================================================================
import configparser
import os
import re

from colorama import just_fix_windows_console
from ultra_core.ui.cor import (
    ACCENT_PADRAO_RGB,
    AMARELO,
    ANSI_LIMPAR_LINHA,
    ANSI_LIMPAR_TELA,
    AZUL,
    CINZA,
    CINZA_CLARO,
    CINZA_ESCURO,
    ESMAECIDO,
    MAGENTA,
    NEGRITO,
    PRESETS_ACCENT,
    VERDE,
    VERMELHO,
    VERMELHO_CLARO,
    Accent,
    detectar_cor,
    escape_rgb,
    escurecer,
    preview_accent,
)
from ultra_core.ui.cor import (
    RESET as _RESET_NUCLEO,
)

just_fix_windows_console()


def _detect_color_capability() -> bool:
    """Detect whether color output should be enabled based on environment and TTY."""
    return detectar_cor()


# Decisão global calculada 1x na importação do módulo (a tela inicial sai
# antes do argparse; esperar por ele deixaria a home sem proteção).
COLOR_ON = _detect_color_capability()


def _e(seq: str) -> str:
    """Devolve a sequencia ANSI, ou string vazia se a cor esta desligada."""
    return seq if COLOR_ON else ""


# Cores/estilos fixos, já resolvidos via _e() (viram "" se COLOR_ON=False).
# Sequências idênticas às do colorama que o núcleo escreve à mão.
DF = _e("\033[22m")  # Style.NORMAL (sem equivalente nomeado no núcleo)
BG = _e(NEGRITO)
RESET = _e(_RESET_NUCLEO)
# OFF é TERMINADOR (RESET_ALL), não DIM: os usos são f"{GREEN}texto{OFF}".
# MUTED continua existindo para quando esmaecer for a intenção.
OFF = _e(_RESET_NUCLEO)

RED = _e(VERMELHO)
BLUE = _e(AZUL)
GREEN = _e(VERDE)
YELLOW = _e(AMARELO)
MAGENTA = _e(MAGENTA)

ERROR = _e(VERMELHO)
SUCCESS = _e(VERDE)
WARNING = _e(AMARELO)
WARNING_SAFE = _e(VERMELHO_CLARO)
MUTED = _e(ESMAECIDO)
GRAY = _e(CINZA)
GRAY_LIGHT = _e(CINZA_CLARO)  # Letras Prontas
GRAY_DIM = _e(CINZA_ESCURO)  # métricas

# Sequências CRUAS (não passam por _e()): o chamador filtra (ui.c(...)) ou
# só emite em TTY.
ANSI_BOLD = NEGRITO
ANSI_CLEAR_SCREEN = ANSI_LIMPAR_TELA
ANSI_CLEAR_LINE = ANSI_LIMPAR_LINHA

# Cor de destaque padrão (azul aço) e presets do assistente, do núcleo.
_DEFAULT_ACCENT_RGB = ACCENT_PADRAO_RGB
_DEFAULT_ACCENT = _e(escape_rgb(_DEFAULT_ACCENT_RGB))

# (nome_exibição, "R;G;B" p/ o config.ini, escape) -- formato histórico.
ACCENT_PRESETS = [(p.nome, p.rgb, p.escape if p.rgb else None) for p in PRESETS_ACCENT]
if not COLOR_ON:
    ACCENT_PRESETS = [
        (name, rgb, "" if escape else escape) for name, rgb, escape in ACCENT_PRESETS
    ]


def _find_config_file() -> str:
    """Localiza o config.ini (mesma lógica de utils.get_config_paths, sem
    importar utils e criar ciclo no boot)."""
    ios_home = os.environ.get("QOBUZ_DL_IOS_HOME")
    config_dir = os.environ.get("CONFIG_DIR")

    if not config_dir:
        if ios_home:
            config_dir = ios_home
        elif os.name == "nt":
            config_dir = os.environ.get("APPDATA", "")
        else:
            home_dir = os.environ.get("HOME", "")
            if "Containers/Data/Application" in home_dir:
                config_dir = os.path.join(home_dir, "Documents")
            else:
                config_dir = os.path.join(home_dir, ".config")

    from qobuz_dl.configuracao import (
        perfil,
    )  # só biblioteca padrão: sem ciclo de importação

    return os.path.join(
        perfil.subpasta(os.path.join(config_dir, "qobuz-dl")), "config.ini"
    )


def _rgb_escape(r: int, g: int, b: int) -> str:
    """Generate 24-bit RGB ANSI escape sequence, respecting COLOR_ON setting."""
    return _e(escape_rgb((r, g, b)))


def _darken(rgb: tuple, factor: float = 0.55) -> tuple:
    """Escurece um RGB (derivado do accent p/ bordas/secundários)."""
    return escurecer((rgb[0], rgb[1], rgb[2]), factor)


def _load_accent_rgb() -> tuple:
    """Le accent_color do config.ini e retorna a tupla (r, g, b).
    Falha silenciosamente pro padrao se o arquivo nao existir ou o valor
    estiver invalido -- nunca deve crashar o boot do programa."""
    try:
        cfg_file = _find_config_file()
        if not os.path.exists(cfg_file):
            return _DEFAULT_ACCENT_RGB

        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read(cfg_file, encoding="utf-8")
        rgb = cfg.get("qobuz", "accent_color", fallback="").strip()

        if not rgb:
            return _DEFAULT_ACCENT_RGB

        # Formato histórico estrito "R;G;B" (o núcleo aceita vírgula/espaço
        # na validação do `config set`, mas a leitura de boot não muda).
        parts = [int(x.strip()) for x in rgb.split(";")]
        if len(parts) == 3 and all(0 <= p <= 255 for p in parts):
            return tuple(parts)
    except (ValueError, configparser.Error, OSError):
        pass  # accent inválido não derruba o boot: cai no padrão

    return _DEFAULT_ACCENT_RGB


# Lida 1x no import: vale para toda a execução (editar o config.ini no meio
# de uma execução só muda o accent na próxima abertura).
_ACCENT_RGB = _load_accent_rgb()
_ACCENT_OBJ = Accent(rgb=_ACCENT_RGB, cor=COLOR_ON)
_ACCENT = _ACCENT_OBJ.escape
ACCENT_DARK = _ACCENT_OBJ.escape_escuro

# HIGHLIGHT/INFO/PROGRESS são apelidos da mesma cor de destaque.
HIGHLIGHT = _ACCENT
INFO = _ACCENT
PROGRESS = _ACCENT

_RE_ESCAPE_RGB = re.compile(r"\033\[38;2;(\d+);(\d+);(\d+)m")


def accent_preview(escape: str, label: str = "") -> str:
    """Preview do `escape` em fundo escuro E claro (assistentes de cor).

    Desenho do núcleo (`preview_accent`); aqui só traduzimos o escape
    histórico para RGB e preservamos a porta COLOR_ON: sem cor, os fundos
    somem mas o escape recebido continua na amostra (como sempre foi).
    """
    from qobuz_dl import ui

    cols = ui.raw_width((80, 24))
    casamento = _RE_ESCAPE_RGB.search(escape or "")
    rgb = (
        (int(casamento.group(1)), int(casamento.group(2)), int(casamento.group(3)))
        if casamento
        else _DEFAULT_ACCENT_RGB
    )
    texto = preview_accent(rgb, cor=True, largura=cols)
    if not casamento:
        texto = texto.replace(escape_rgb(rgb), escape or "")
    if not COLOR_ON:
        for seq in ("\033[40m", "\033[107m", "\033[97m", "\033[30m", _RESET_NUCLEO):
            texto = texto.replace(seq, "")
    return texto
