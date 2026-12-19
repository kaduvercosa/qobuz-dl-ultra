# ============================================================================
# interactive_ui.py -- tema e helpers puros da TUI de seleção (shim, Fase 4)
#
# A base pura do seletor (layout tabela/cartão/compacto, linha compacta,
# painel de detalhes, tons do accent, tema em dict) vive no núcleo
# (`ultra_core.ui.seletor`, mesmo desenho do tidal-dl-ultra). Aqui só fica
# a amarra deste programa: montar o `Style` do prompt_toolkit a partir do
# accent do config.ini (color.py) e reexportar os nomes históricos que
# core.py/artist_checklist.py/search_prompt.py já importam daqui.
# A tela em si (key bindings/navegação) continua em core._tui_select.
# ============================================================================
from prompt_toolkit.styles import Style
from prompt_toolkit.utils import get_cwidth
from ultra_core.ui.cor import ACCENT_PADRAO_RGB, Accent
from ultra_core.ui.seletor import (
    LARGURA_MAXIMA_COMPACTO_AUTO as LARGURA_MAXIMA_COMPACTO_AUTO,
)
from ultra_core.ui.seletor import (
    LAYOUTS as LAYOUTS,
)
from ultra_core.ui.seletor import (
    LINHAS_DETALHE as LINHAS_DETALHE,
)
from ultra_core.ui.seletor import (
    _fit as _fit,
)
from ultra_core.ui.seletor import (
    _linhas_do_titulo as _linhas_do_titulo,
)
from ultra_core.ui.seletor import (
    compact_detail_lines as compact_detail_lines,
)
from ultra_core.ui.seletor import (
    compact_fragments as compact_fragments,
)
from ultra_core.ui.seletor import (
    compact_row_texts as compact_row_texts,
)
from ultra_core.ui.seletor import (
    degrau_qualidade,
    duracao_curta,
    layout_tabela,
    qualidade_curta,
    tema_prompt,
    tema_seletor,
)
from ultra_core.ui.seletor import (
    resolver_layout as resolve_layout,  # noqa: F401 -- nome histórico
)

from qobuz_dl.ui import LAYOUTS_INTERATIVOS as LAYOUTS_INTERATIVOS

from . import color as _color

# Accent da TUI: o do config.ini quando a cor está ligada; sem cor, o
# azul-aço padrão (como sempre foi: _ACCENT vazio caía no hex fixo).
_rgb = _color._ACCENT_RGB if _color.COLOR_ON else ACCENT_PADRAO_RGB
_accent = Accent(rgb=_rgb)
_r, _g, _b = _rgb
_hex_accent = _accent.hex
_darker_accent = _accent.hex_escuro


def _shade(f):
    """Lighten (f>0) or darken (f<0) the accent color (tom do núcleo)."""
    return _accent.tom_hex(f)


_hex_item_title = _hex_accent
_hex_type_album = _hex_accent
_hex_type_ep = _shade(0.2)
_hex_type_single = _shade(-0.2)
_hex_type_track = _shade(0.3)
_hex_type_comp = _shade(-0.3)
_hex_quality = _accent.tons_qualidade()

pt_style = Style.from_dict(tema_seletor(_accent))
prompt_style = Style.from_dict(tema_prompt(_accent))


def _align_text(text, width):
    """Corta/completa `text` para `width` células (medida prompt_toolkit)."""
    text = str(text) if text is not None else ""
    current_w = get_cwidth(text)
    if current_w > width:
        res, w = "", 0
        for char in text:
            cw = get_cwidth(char)
            if w + cw > width - 3:
                return res + "..."
            res, w = res + char, w + cw
        return res
    return text + " " * (width - current_w)


def _center_text(text, width):
    """Como _align_text, mas centraliza."""
    text = str(text) if text is not None else ""
    if get_cwidth(text) >= width:
        return _align_text(text, width)
    sobra = width - get_cwidth(text)
    esq = sobra // 2
    return " " * esq + text + " " * (sobra - esq)


_MIN_FLEX = {"album": 34, "track": 42, "playlist": 28, "artist": 20}
_FIXED_W = {
    "album": 12 + 4 + 6 + 12 + 5 * 3,
    "track": 12 + 6 + 9 + 5 * 3,
    "playlist": 6 + 10 + 3 * 3,
    "artist": 15 + 1 * 3,
}

_short_duration = duracao_curta
_short_quality = qualidade_curta
_quality_tier = degrau_qualidade
_get_table_layout = layout_tabela
