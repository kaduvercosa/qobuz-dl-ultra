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
#     Além do `R;G;B` histórico, nome de cor básico em inglês ou português
#     (`red`/`vermelho`) vale e é aplicado; valor inválido nunca bloqueia
#     o boot: cai na cor padrão e deixa o aviso em `AVISO_ACCENT_INVALIDO`
#     para a CLI mostrar uma vez (o núcleo, sozinho, só entende `R;G;B` e
#     descartava o nome em silêncio).
# ==============================================================================
import configparser
import os
import re
import unicodedata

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
    analisar_rgb,
    detectar_cor,
    escape_rgb,
    escurecer,
    formatar_rgb,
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


# Nomes básicos de cor aceitos em `accent_color`, em inglês e português
# (chave já normalizada: minúscula, sem acento/espaço/hífen). Os RGB são os
# valores usuais desses nomes (CSS); `green`/`verde` é o verde escuro do
# CSS (0;128;0) e o verde vivo é `lime`/`lima` (0;255;0).
CORES_NOMEADAS: dict[str, tuple[int, int, int]] = {
    "black": (0, 0, 0),
    "preto": (0, 0, 0),
    "white": (255, 255, 255),
    "branco": (255, 255, 255),
    "red": (255, 0, 0),
    "vermelho": (255, 0, 0),
    "green": (0, 128, 0),
    "verde": (0, 128, 0),
    "lime": (0, 255, 0),
    "lima": (0, 255, 0),
    "blue": (0, 0, 255),
    "azul": (0, 0, 255),
    "navy": (0, 0, 128),
    "marinho": (0, 0, 128),
    "yellow": (255, 255, 0),
    "amarelo": (255, 255, 0),
    "orange": (255, 165, 0),
    "laranja": (255, 165, 0),
    "pink": (255, 192, 203),
    "rosa": (255, 192, 203),
    "magenta": (255, 0, 255),
    "fuchsia": (255, 0, 255),
    "fucsia": (255, 0, 255),
    "purple": (128, 0, 128),
    "roxo": (128, 0, 128),
    "violet": (238, 130, 238),
    "violeta": (238, 130, 238),
    "cyan": (0, 255, 255),
    "aqua": (0, 255, 255),
    "ciano": (0, 255, 255),
    "teal": (0, 128, 128),
    "turquoise": (64, 224, 208),
    "turquesa": (64, 224, 208),
    "gray": (128, 128, 128),
    "grey": (128, 128, 128),
    "cinza": (128, 128, 128),
    "silver": (192, 192, 192),
    "prata": (192, 192, 192),
    "brown": (165, 42, 42),
    "marrom": (165, 42, 42),
    "maroon": (128, 0, 0),
    "vinho": (128, 0, 0),
    "gold": (255, 215, 0),
    "dourado": (255, 215, 0),
    "coral": (255, 127, 80),
    "olive": (128, 128, 0),
    "oliva": (128, 128, 0),
    "beige": (245, 245, 220),
    "bege": (245, 245, 220),
}


def _normalizar_nome_cor(texto: str) -> str:
    """`Azul-Marinho`/`azul marinho` -> `azulmarinho` (p/ casar o nome)."""
    sem_acento = "".join(
        letra
        for letra in unicodedata.normalize("NFKD", texto)
        if not unicodedata.combining(letra)
    )
    return re.sub(r"[\s\-_]+", "", sem_acento.strip().lower())


def resolver_accent_rgb(valor: object) -> tuple[int, int, int] | None:
    """`accent_color` -> RGB, ou ``None`` se o valor não é uma cor válida.

    Aceita o `R;G;B` histórico (também com vírgula/espaço, como o
    `config set` já aceitava pelo núcleo -- antes esse valor era gravado e
    depois descartado em silêncio no boot), uma tupla/lista de 3 canais e
    nome básico em inglês ou português (`red`, `vermelho`; a lista é
    `CORES_NOMEADAS`). Vazio também é ``None``: quem
    chama decide entre padrão (boot) e erro (`config set`).
    """
    if isinstance(valor, str):
        nome = _normalizar_nome_cor(valor)
        if nome in CORES_NOMEADAS:
            return CORES_NOMEADAS[nome]
    rgb = analisar_rgb(valor)
    return (rgb[0], rgb[1], rgb[2]) if rgb is not None else None


def normalizar_accent(valor: object) -> str | None:
    """Valor válido de `accent_color` na forma gravada (`R;G;B`), ou None.

    É o que o `config set` grava: quem digita `red`/`vermelho` encontra
    `255;0;0` no arquivo, igual aos presets do assistente.
    """
    rgb = resolver_accent_rgb(valor)
    return formatar_rgb(rgb) if rgb is not None else None


def aviso_accent_invalido(valor: object, origem: str = "no config.ini") -> str:
    """Aviso claro do accent inválido: o que veio, o que vale e como corrigir."""
    return (
        f"accent_color inválido {origem}: {str(valor).strip()!r}. "
        f"Usando a cor padrão ({formatar_rgb(_DEFAULT_ACCENT_RGB)}). "
        "Use um nome de cor (ex.: red ou vermelho) ou R;G;B "
        "(ex.: 255;0;0) -- corrija com: "
        "qobuz-dl config set accent_color red"
    )


def _ler_accent_config() -> tuple[tuple[int, int, int], str | None]:
    """Lê o accent do config.ini: ``(rgb, aviso)``; nunca levanta.

    Sem arquivo/sem a opção/vazio: cor padrão, sem aviso (é o estado
    normal de quem nunca escolheu cor). Valor presente mas inválido: cor
    padrão COM aviso -- antes era silêncio total e a pessoa não entendia
    por que a cor dela não aparecia. INI corrompido não gera aviso de
    accent: o erro do arquivo aparece no comando que lê a configuração.
    """
    try:
        cfg_file = _find_config_file()
        if not os.path.exists(cfg_file):
            return _DEFAULT_ACCENT_RGB, None

        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read(cfg_file, encoding="utf-8")
        # Mesma seção que `config set`/`doctor` escolhem: [qobuz] quando
        # existe, senão [DEFAULT] (senão a cor gravada num INI só com
        # [DEFAULT] era ignorada no boot).
        secao = "qobuz" if cfg.has_section("qobuz") else "DEFAULT"
        bruto = cfg.get(secao, "accent_color", fallback="").strip()
    except (UnicodeDecodeError, configparser.Error, OSError):
        # INI fora de UTF-8/corrompido não derruba nem o `-h`: cor padrão,
        # sem aviso de accent (o erro do arquivo é do comando que o lê).
        return _DEFAULT_ACCENT_RGB, None

    if not bruto:
        return _DEFAULT_ACCENT_RGB, None
    rgb = resolver_accent_rgb(bruto)
    if rgb is None:
        return _DEFAULT_ACCENT_RGB, aviso_accent_invalido(bruto)
    return rgb, None


def _load_accent_rgb() -> tuple:
    """Le accent_color do config.ini e retorna a tupla (r, g, b).
    Cai pro padrao se o arquivo nao existir ou o valor estiver invalido
    -- nunca deve crashar o boot do programa."""
    return _ler_accent_config()[0]


# Lida 1x no import: vale para toda a execução (editar o config.ini no meio
# de uma execução só muda o accent na próxima abertura). O aviso do valor
# inválido fica guardado p/ a CLI mostrar uma vez no bootstrap, fora dos
# modos que só podem imprimir JSON/script (ver cli._bootstrap_ui).
_ACCENT_RGB, AVISO_ACCENT_INVALIDO = _ler_accent_config()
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
