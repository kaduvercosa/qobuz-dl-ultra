# ==============================================================================
# MÓDULO: core.py (QOBUZ-DL-ULTRA)
# DESCRIÇÃO: "Motor" principal do programa. Contém:
#   1. A interface de seleção interativa em tela cheia (TUI, feita com
#      prompt_toolkit) usada nos modos "interactive" e ao explorar um artista.
#   2. A classe QobuzDL: orquestra buscas, downloads (sequenciais e
#      paralelos), importação de playlists externas e o modo interativo.
# ==============================================================================

import asyncio
import logging
import os
import re
import sys
import time
from collections.abc import Awaitable, Callable, Iterable
from typing import Any, Optional, cast

import httpx
from pathvalidate import sanitize_filename

try:
    from prompt_toolkit import PromptSession
    from prompt_toolkit.application import Application
    from prompt_toolkit.application.current import get_app
    from prompt_toolkit.formatted_text import AnyFormattedText, FormattedText
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout.containers import (
        HSplit,
        ScrollOffsets,
        Window,
    )
    from prompt_toolkit.layout.controls import FormattedTextControl
    from prompt_toolkit.layout.dimension import Dimension
    from prompt_toolkit.layout.layout import Layout
    from prompt_toolkit.utils import get_cwidth
except ImportError as exc:
    sys.exit(f"Erro ao importar um componente de prompt_toolkit: {exc}")

from qobuz_dl import ui
from qobuz_dl.api import qopy
from qobuz_dl.api.bundle import Bundle
from qobuz_dl.auxiliares import events, postprocess
from qobuz_dl.auxiliares.executores import perguntar_async
from qobuz_dl.auxiliares.marcador_explicito import titulo_com_marcador
from qobuz_dl.auxiliares.utils import classify_release_type as _classify_release_type
from qobuz_dl.auxiliares.utils import (
    create_and_return_dir,
    data_no_intervalo,
    filter_chunks_by_date,
    filter_chunks_by_label,
    format_duration,
    get_url_info,
    make_m3u,
    smart_discography_filter,
    sort_by_release_date,
)
from qobuz_dl.biblioteca.artist_role import funcao_do_artista
from qobuz_dl.biblioteca.db import create_db, handle_download_id
from qobuz_dl.biblioteca.faixa_existente import (
    arquivos_da_faixa,
    localizar_faixa_ja_baixada,
)
from qobuz_dl.configuracao.settings import QobuzDLSettings
from qobuz_dl.downloads import downloader
from qobuz_dl.downloads.completude import auditar_faixa_existente
from qobuz_dl.downloads.executors import rodar
from qobuz_dl.downloads.pipeline import build_slots, resolve_pending, run_in_pipeline
from qobuz_dl.nucleo.exceptions import NonStreamable
from qobuz_dl.playlists.playlist_links import link_existing_track, playlist_root
from qobuz_dl.rede.concurrency import run_bounded
from qobuz_dl.tags import metadata
from qobuz_dl.ui.color import ANSI_BOLD, ANSI_CLEAR_SCREEN, GREEN, OFF, RED, RESET
from qobuz_dl.ui.color import INFO as CYAN
from qobuz_dl.ui.color import WARNING as YELLOW

HEADER_STAGGER_DELAY = 1.5


async def _espera_stagger(segundos: float) -> None:
    """Pausa de escalonamento do paralelo (buffer do próximo grupo).

    Espera conhecida: >= 4 s avisa de imediato com contagem, sem
    segurar vaga nenhuma (o stagger roda antes do semáforo).
    """
    if segundos <= 0:
        return
    from qobuz_dl.auxiliares.demora import vigia_padrao, vigiar_async

    async with vigiar_async(
        "aguardando o próximo grupo",
        motivo="aguardando_vaga",
        espera_conhecida=segundos,
    ) as espera_demora:
        await vigia_padrao().dormir_async(segundos, espera_demora)


def pasta_playlist(directory: Any, nome: Any, settings: Any = None) -> str:
    """Pasta da playlist pelo template ``playlist_folder`` (lote 2).

    Padrão ``Playlist/{playlist_title}`` = o caminho de sempre
    (``<downloads>/Playlist/<nome>``); template customizado passa a valer
    no download/importação, igual ao tidal.
    """
    from ultra_core.biblioteca.nomes import caminho_playlist

    template = getattr(settings, "playlist_folder", None) or "Playlist/{playlist_title}"
    rel = caminho_playlist(nome, template)
    return os.path.join(str(directory), rel)


# --------------------------------------------------------------------------
# Deriva o tema visual do prompt_toolkit (pt_style/prompt_style) a partir da
# MESMA cor de destaque escolhida pelo usuário no wizard (color.py -> _ACCENT).
# Assim a TUI de seleção fica com a cor consistente com o resto do programa,
# sem precisar duplicar a escolha de cor em outro lugar.
# --------------------------------------------------------------------------
from qobuz_dl.ui.interactive_ui import (
    _align_text,
    _center_text,
    _get_table_layout,
    _hex_accent,
    _quality_tier,
    _shade,  # noqa: F401 -- usado só em testes
    _short_quality,
    compact_detail_lines,
    compact_fragments,
    compact_row_texts,
    prompt_style,
    pt_style,
    resolve_layout,
)

_NAV_NEW_SEARCH = "__qobuz_nav_new_search__"
_NAV_HOME = "__qobuz_nav_home__"
_NAV_ARTIST = "__qobuz_nav_artist__"

# Critérios do ciclo [o] e das teclas diretas a/y/Y (iguais nos dois).
CRITERIOS_ORDENACAO = ("relevancia", "data_desc", "titulo", "artista", "qualidade")
TECLAS_ORDENACAO = {"a": "titulo", "y": "data_desc", "Y": "data_asc"}


def proximo_criterio(atual: str) -> str:
    """Próximo critério do ciclo [o] (data_asc entra no ciclo como data_desc)."""
    if atual not in CRITERIOS_ORDENACAO:
        return CRITERIOS_ORDENACAO[0]
    return CRITERIOS_ORDENACAO[
        (CRITERIOS_ORDENACAO.index(atual) + 1) % len(CRITERIOS_ORDENACAO)
    ]


def _qualidade_exibida(ql: str) -> str:
    """Qualidade no formato único: ``FLAC 24-bit/96 kHz`` (era ``24b/96kHz``)."""
    m = re.search(r"(\d+)\s*b(?:it)?\s*/\s*(\d+(?:[.,]\d+)?)\s*kHz", ql or "", re.I)
    if m:
        taxa = m.group(2).replace(".", ",")
        return f"FLAC {m.group(1)}-bit/{taxa} kHz"
    if "mp3" in (ql or "").lower():
        return "MP3 320 kbps"
    return ql or ""


def _qualidade_curta(ql: str) -> str:
    """Selo do cartão, igual ao tidal: ``FLAC 24-bit`` / ``MP3 320``."""
    m = re.search(r"(\d+)\s*b(?:it)?\s*/", ql or "", re.I)
    if m:
        return f"FLAC {m.group(1)}-bit"
    if "mp3" in (ql or "").lower():
        return "MP3 320"
    return ql or ""


def _navegacao_de_atalhos(item_category: str) -> str:
    """Trecho [n]/[b]/[m] da legenda do rodapé, conforme a categoria da lista."""
    if item_category == "filter":
        return ""
    if item_category in {"album", "track"}:
        return " [n] Nova [b] Artista [m] Menu"
    return " [n] Nova [m] Menu"


def _linhas_de_atalhos_compactos(
    columns: int, *, is_multi: bool, sortable: bool, item_category: str
) -> list[str]:
    """Legenda do rodapé estreito: cada tecla em fragmento curto, quebrada em
    linhas que cabem em ``columns - 2`` (só a legenda quebra; a lista não)."""
    hints = ["↑↓ mover"]
    if is_multi:
        hints.append("Espaço marcar")
    if sortable:
        hints.extend(("o ordenar", "a A-Z", "y ano", "c compacto"))
        if is_multi:
            hints.insert(2, "t todos")
    elif is_multi:
        hints.extend(("t todos", "1-9 ir"))

    if item_category in {"album", "track"}:
        hints.extend(("n nova busca", "b artista", "m menu"))
    elif item_category != "filter":
        hints.extend(("n nova busca", "m menu"))
    hints.append("↵ abrir" if item_category == "artist" else "↵ confirmar")

    hint_lines = []
    current_line = ""
    for hint in hints:
        candidate = f"{current_line} · {hint}" if current_line else hint
        if current_line and get_cwidth(candidate) > columns - 2:
            hint_lines.append(current_line)
            current_line = hint
        else:
            current_line = candidate
    if current_line:
        hint_lines.append(current_line)
    return hint_lines


def _linha_unica_de_atalhos(
    columns: int, *, is_multi: bool, sortable: bool, item_category: str
) -> str:
    """A MAIOR legenda de uma linha que cabe em ``columns`` (do mais completo ao
    mais curto); se nem a menor couber, corta no limite da largura."""
    navigation_hint = _navegacao_de_atalhos(item_category)
    if is_multi:
        variants = (
            (
                f" [↑↓/jk] Mover [Espaço] Selecionar [t] Todos [o/a/y/Y] Ordenar{navigation_hint} [Enter] Confirmar",
                f" [↑↓/jk] Mover [Espaço] Marcar [t] Todos [o/a/y/Y] Ordenar{navigation_hint} [Enter] OK",
                f" [↑↓]Mover [Esp]Marcar [t]Todos [o/a/y]Ordenar{navigation_hint} [↵]OK",
                " ↑↓ Esp t a y n b m ↵" if navigation_hint else " ↑↓ Esp t a y ↵",
            )
            if sortable
            else (
                f" [↑↓/jk] Mover [Espaço] Selecionar [t] Todos [1-9] Ir para{navigation_hint} [Enter] Confirmar",
                f" [↑↓/jk] Mover [Espaço] Marcar [t] Todos [1-9] Ir para{navigation_hint} [Enter] OK",
                f" [↑↓]Mover [Esp]Marcar [t]Todos [1-9]Ir{navigation_hint} [↵]OK",
                " ↑↓ Esp t ↵" if not navigation_hint else " ↑↓ Esp t n b m ↵",
            )
        )
    elif item_category == "artist":
        variants = (
            f" [↑↓/jk] Mover [1-9] Ir para [o/a/y/Y] Ordenar{navigation_hint} [Enter] Abrir artista",
            f" [↑↓/jk] Mover [o/a/y/Y] Ordenar{navigation_hint} [Enter] Abrir",
            f" [↑↓]Mover [o/a/y]Ordenar{navigation_hint} [↵]Abrir",
            " ↑↓ a y n m ↵",
        )
    elif sortable:
        variants = (
            f" [↑↓/jk] Mover [1-9] Ir para [o/a/y/Y] Ordenar{navigation_hint} [Enter] Confirmar",
            f" [↑↓/jk] Mover [o/a/y/Y] Ordenar{navigation_hint} [Enter] OK",
            f" [↑↓]Mover [o/a/y]Ordenar{navigation_hint} [↵]OK",
            " ↑↓ a y n b m ↵" if navigation_hint else " ↑↓ a y ↵",
        )
    else:
        variants = (
            " [↑↓/jk] Mover [1-9] Ir para [Enter] Confirmar",
            " [↑↓/jk] Mover [Enter] OK",
            " [↑↓]Mover [↵]OK",
            " ↑↓ ↵",
        )
    if columns >= 60:
        # Legenda completa, cortada com " ..." se não couber (igual ao tidal),
        # em vez de encolher para a versão só de símbolos.
        completa = variants[0].replace("] [", "]  [")
        if get_cwidth(completa) <= columns - 1:
            return completa
        corte = completa
        while corte and get_cwidth(corte + " ...") > columns - 1:
            corte = corte.rsplit(" ", 1)[0]
        return corte + " ..."
    footer_msg = next(
        (v for v in variants if get_cwidth(v) <= columns - 1), variants[-1]
    )

    if get_cwidth(footer_msg) > columns:
        trunc_msg = ""
        w = 0
        for char in footer_msg:
            cw = get_cwidth(char)
            if w + cw > columns - 1:
                break
            trunc_msg += char
            w += cw
        return trunc_msg
    return footer_msg


def _grupos_de_atalhos(
    columns: int, *, is_multi: bool, sortable: bool, item_category: str
) -> list[tuple[str, str]] | None:
    """Atalhos da TABELA agrupados por assunto: [(rótulo, texto), ...].

    Devolve None se alguma linha não couber em ``columns`` (aí vale a linha
    única de sempre). Mesmos atalhos de antes, só organizados em Lista / Ordem /
    Navegar.
    """
    lista = ["[↑↓/jk] Mover"]
    if not (is_multi and sortable):
        lista.append("[1-9] Ir para")
    if is_multi:
        lista.extend(("[Espaço] Selecionar", "[t] Todos"))
    abre_artista = item_category == "artist" and not is_multi
    lista.append("[Enter] Abrir artista" if abre_artista else "[Enter] Confirmar")
    ordem = (
        ["[o] Ordenar", "[a] A-Z", "[y/Y] Ano", "[c] Compacto"]
        if (sortable or abre_artista)
        else []
    )
    if item_category in {"album", "track"}:
        navegar = ["[n] Nova", "[b] Artista", "[m] Menu"]
    elif item_category == "filter":
        navegar = []
    else:
        navegar = ["[n] Nova", "[m] Menu"]
    grupos = [
        (rotulo, itens)
        for rotulo, itens in (("Lista", lista), ("Ordem", ordem), ("Navegar", navegar))
        if itens
    ]
    largura_rotulo = max(len(rotulo) for rotulo, _ in grupos) + 2
    linhas: list[tuple[str, str]] = []
    for rotulo, itens in grupos:
        prefixo = f" {rotulo:<{largura_rotulo}}"
        texto = "  ".join(itens)
        if get_cwidth(prefixo + texto) > columns - 1:
            return None
        linhas.append((prefixo, texto))
    return linhas


def _search_results_title(
    query: str, _category: str, sub_filter: list[str] | None = None
) -> str:
    """Título dos resultados, igual ao tidal: ``RESULTADOS: <busca>``."""
    return f"RESULTADOS: {query}"


# ANTES: o tema visual (pt_style/prompt_style) e os helpers _shade/
# _align_text/_get_table_layout estavam definidos aqui direto. Movidos pra
# qobuz_dl/interactive_ui.py (passo 2 de quebrar este arquivo em módulos
# menores -- core.py tinha 1873 linhas) porque eram exatamente os pedaços
# já cobertos por teste (tests/unit/test_core_formatting.py e
# test_get_table_layout.py) antes da extração. Reimportados aqui pra manter
# todo o resto deste arquivo (e qualquer código externo que já fazia
# `from qobuz_dl.core import pt_style` etc.) funcionando sem mudar nada.


def como_texto_formatado(
    funcao: Callable[[], list[tuple[str, str]]],
) -> "Callable[[], AnyFormattedText]":
    """Devolve ``funcao`` tipada como o prompt_toolkit espera (mesma função).

    O prompt_toolkit novo tipa o texto como ``list[OneStyleAndTextTuple]`` e
    ``list`` é invariante: ``list[tuple[str, str]]`` não passa no mypy, embora
    seja válido em tempo de execução. O cast não muda o comportamento (e, ao
    contrário de ``# type: ignore``, não vira "ignore sem uso" onde o erro não
    existe: ``warn_unused_ignores`` está ligado).
    """
    return cast("Callable[[], AnyFormattedText]", funcao)


async def _ask_search_query(
    kind_raw: Any, fallback: Callable[[], Awaitable[Any]]
) -> Any:
    """Tela de busca com o campo dentro de uma caixa (search_prompt.py); se o
    módulo ou o terminal não suportar, usa o prompt simples `fallback`."""
    try:
        from qobuz_dl.search_prompt import ask_query
    except ImportError as exc:
        logger.warning(
            f"Caixa de busca indisponível ({exc}); usando o prompt simples. "
            "Confira se qobuz_dl/search_prompt.py foi copiado."
        )
        return await fallback()
    return await ask_query(kind_raw, fallback)


async def _tui_select(
    title: str,
    options_dicts: list[Any],
    is_multi: bool = False,
    item_category: str = "album",
) -> Any:
    """Tela de seleção em tela cheia (prompt_toolkit), usada por TODOS os
    menus interativos do programa: escolher tipo de busca, resultados de
    busca, ações sobre um artista, sim/não, escolha de qualidade, etc.

    Args:
        title: texto do cabeçalho.
        options_dicts: lista de opções. Pode ser lista de strings simples
            (menus tipo "filter") ou lista de dicts {"meta": {...}, "url": ...}
            (resultados de busca reais, ver _extract_rich_metadata()).
        is_multi: se True, permite selecionar vários itens com [espaço] e
            confirmar com [Enter]; se False, [Enter] já seleciona o item
            sob o cursor.
        item_category: "album" | "track" | "playlist" | "artist" | "filter"
            -- controla como cada linha/cartão é desenhado (ver get_list_text).

    Atalhos de teclado disponíveis:
        ↑/↓ ou j/k    -- move o cursor
        PageUp/PageDown -- pula 10 itens
        g / G          -- vai pro primeiro / último item
        1-9            -- pula direto pro item daquela posição
        r              -- força redesenho da tela (útil após girar
                          iPad/iPhone, se o terminal não reagir sozinho)
        n / m          -- nova pesquisa / menu inicial nas listas de resultados
        b              -- volta ao contexto/resultados do artista em álbuns/faixas
        o              -- ordena em ciclo (relevância/data/título/artista/qualidade)
        a / y / Y      -- título / data novo→antigo / data antigo→novo
        c              -- alterna o layout compacto
        espaço (multi) -- marca/desmarca o item sob o cursor
        t (multi)      -- marca/desmarca todos
        Enter          -- confirma
        Ctrl+C ou Esc  -- cancela (propaga KeyboardInterrupt)

    Retorna:
        - is_multi=True:  lista de tuplas (item, índice_original)
        - is_multi=False: tupla única (item, índice_original)
        - Ctrl+C/Esc: propaga KeyboardInterrupt (capturado no chamador)
    """
    bindings = KeyBindings()
    selected_indices: set[int] = set()
    cursor_pos = 0
    album_role_mode = item_category == "album" and any(
        isinstance(option, dict) and option.get("meta", {}).get("show_role")
        for option in options_dicts
    )
    sortable = item_category in {"album", "track", "playlist", "artist"}

    def _sort_text(option: Any) -> str:
        if not isinstance(option, dict):
            return ""
        meta = option.get("meta", {})
        return str(meta.get("title") or meta.get("name") or "").casefold()

    def _sort_year(option: Any, reverse: bool = False) -> tuple[int, int]:
        if not isinstance(option, dict):
            return (1, 0)
        meta = option.get("meta", {})
        match = re.search(r"\d{4}", str(meta.get("year") or ""))
        year = int(match.group()) if match else 0
        # Lançamentos sem ano ficam sempre no fim, independentemente da
        # direção escolhida.
        if reverse:
            return (year == 0, year if year else 9999)
        return (year == 0, -year if year else 0)

    _ordem_original = list(options_dicts)
    _criterio_atual = ["relevancia"]
    _layout_local: list[str | None] = [None]

    def _meta_texto(option: Any, *chaves: str) -> str:
        if not isinstance(option, dict):
            return ""
        meta = option.get("meta", {})
        for chave in chaves:
            if meta.get(chave):
                return str(meta[chave]).casefold()
        return ""

    def _sort_options(mode: str, event: Any) -> None:
        nonlocal cursor_pos
        if not sortable or not options_dicts:
            return
        # Modos históricos das teclas a/y/Y viram os critérios canônicos.
        mode = {"alpha": "titulo", "year_new": "data_desc", "year_old": "data_asc"}.get(
            mode, mode
        )
        _criterio_atual[0] = mode
        focado = options_dicts[cursor_pos] if cursor_pos < len(options_dicts) else None
        selected_objects = {
            id(options_dicts[index])
            for index in selected_indices
            if index < len(options_dicts)
        }
        if mode == "relevancia":
            options_dicts[:] = _ordem_original
        elif mode == "titulo":
            options_dicts.sort(key=_sort_text)
        elif mode == "artista":
            options_dicts.sort(
                key=lambda o: _meta_texto(o, "artist", "owner", "album_artist")
            )
        elif mode == "qualidade":
            options_dicts.sort(
                key=lambda o: _quality_tier(_meta_texto(o, "quality", "qualidade")),
                reverse=True,
            )
        else:
            options_dicts.sort(
                key=lambda option: _sort_year(option, reverse=mode == "data_asc")
            )

        selected_indices.clear()
        selected_indices.update(
            index
            for index, option in enumerate(options_dicts)
            if id(option) in selected_objects
        )
        cursor_pos = next((i for i, o in enumerate(options_dicts) if o is focado), 0)
        view["top"] = 0
        event.app.invalidate()

    # --- Navegação vertical: setas ↑/↓ + alternativas "vim-style" j/k ---
    # As teclas j/k existem em QUALQUER teclado (não exigem trocar de layout
    # nem apertar um modificador), o que ajuda bastante em apps SSH de
    # iPad/iPhone onde as setas às vezes ficam numa barra extra escondida.
    def _move_up(event: Any) -> None:
        nonlocal cursor_pos
        cursor_pos = max(0, cursor_pos - 1)

    def _move_down(event: Any) -> None:
        nonlocal cursor_pos
        if options_dicts:
            cursor_pos = min(len(options_dicts) - 1, cursor_pos + 1)

    bindings.add("up")(_move_up)
    bindings.add("k")(_move_up)
    bindings.add("down")(_move_down)
    bindings.add("j")(_move_down)

    # --- Navegação rápida: PageUp/PageDown pulam de 10 em 10, g/G vão
    # direto pro topo/fim. Em listas de 20-50 resultados isso evita ter
    # que ir item por item numa tela touch. ---
    _PAGE_JUMP = 10

    @bindings.add("pageup")
    def _(event: Any) -> None:
        nonlocal cursor_pos
        cursor_pos = max(0, cursor_pos - _PAGE_JUMP)

    @bindings.add("pagedown")
    def _(event: Any) -> None:
        nonlocal cursor_pos
        if options_dicts:
            cursor_pos = min(len(options_dicts) - 1, cursor_pos + _PAGE_JUMP)

    @bindings.add("g")
    def _(event: Any) -> None:
        nonlocal cursor_pos
        cursor_pos = 0

    @bindings.add("G")
    def _(event: Any) -> None:
        nonlocal cursor_pos
        if options_dicts:
            cursor_pos = len(options_dicts) - 1

    # --- Atalho numérico: dígitos 1-9 pulam DIRETO pro item daquela
    # posição (1 = primeiro item, 9 = nono). Útil em telas touch pra não
    # precisar "andar" o cursor manualmente até um item visível. ---
    def _make_digit_jump(n: int) -> Callable[[Any], None]:
        def _jump(event: Any) -> None:
            nonlocal cursor_pos
            idx = n - 1
            if options_dicts and idx < len(options_dicts):
                cursor_pos = idx

        return _jump

    for _digit in range(1, 10):
        bindings.add(str(_digit))(_make_digit_jump(_digit))

    # --- Força um redesenho manual da tela. Útil quando o terminal do
    # iPad/iPhone não avisa corretamente sobre mudança de tamanho (ex. ao
    # girar a tela ou entrar/sair do modo Split View) e a UI fica com um
    # layout desatualizado até a próxima tecla ser pressionada. ---
    @bindings.add("r")
    def _(event: Any) -> None:
        event.app.invalidate()

    if item_category != "filter":

        @bindings.add("n")
        def _(event: Any) -> None:
            event.app.exit(result=(_NAV_NEW_SEARCH, -1))

        @bindings.add("m")
        def _(event: Any) -> None:
            event.app.exit(result=(_NAV_HOME, -1))

    def _ir_para_artista(event: Any) -> None:
        event.app.exit(result=(_NAV_ARTIST, -1))

    # O atalho é registrado sem um "def" dentro do "if": um bloco com uma única
    # função faz o mypy tentar fundi-la como overload ("Condition can't be
    # inferred, unable to merge overloads").
    if item_category in {"album", "track"}:
        bindings.add("b")(_ir_para_artista)

    # Ordenação instantânea: funciona na mesma tela, sem obrigar o usuário a
    # sair e refazer a pesquisa. É especialmente útil para Singles, cuja API
    # costuma retornar muitos lançamentos em uma ordem pouco previsível.
    @bindings.add("a")
    def _(event: Any) -> None:
        _sort_options("alpha", event)

    @bindings.add("y")
    def _(event: Any) -> None:
        _sort_options("year_new", event)

    @bindings.add("Y")
    def _(event: Any) -> None:
        _sort_options("year_old", event)

    @bindings.add("o")
    def _(event: Any) -> None:
        _sort_options(proximo_criterio(_criterio_atual[0]), event)

    @bindings.add("c")
    def _(event: Any) -> None:
        _layout_local[0] = "cartao" if _layout_local[0] == "compacto" else "compacto"
        event.app.invalidate()

    if is_multi:

        @bindings.add("space")
        def _(event: Any) -> None:
            # Alterna seleção do item sob o cursor (não confirma nada ainda)
            if not options_dicts:
                return
            if cursor_pos in selected_indices:
                selected_indices.remove(cursor_pos)
            else:
                selected_indices.add(cursor_pos)

        @bindings.add("t")
        def _(event: Any) -> None:
            # "Selecionar/desmarcar todos" -- alterna com base no estado atual
            if not options_dicts:
                return
            nav_indices = {
                index
                for index, option in enumerate(options_dicts)
                if isinstance(option, str)
                and ("Menu inicial" in option or "Nova pesquisa" in option)
            }
            selectable_indices = set(range(len(options_dicts))) - nav_indices
            if selected_indices & nav_indices:
                selected_indices.difference_update(nav_indices)
            if selected_indices == selectable_indices:
                selected_indices.clear()
            else:
                selected_indices.update(selectable_indices)

    @bindings.add("enter")
    def _(event: Any) -> None:
        # Em modo multi, se nada foi marcado com [espaço], confirma pelo
        # menos o item sob o cursor (evita "confirmar vazio" sem querer).
        if not options_dicts:
            return
        if is_multi:
            if not selected_indices:
                selected_indices.add(cursor_pos)
            event.app.exit(
                result=[(options_dicts[i], i) for i in sorted(list(selected_indices))]
            )
        else:
            event.app.exit(result=(options_dicts[cursor_pos], cursor_pos))

    @bindings.add("c-c")
    def _(event: Any) -> None:
        event.app.exit(exception=KeyboardInterrupt)

    # "esc" como alternativa ao Ctrl+C: em vários apps de terminal do iOS
    # (a-Shell, Termius) Ctrl exige um toque extra num modificador virtual,
    # enquanto Esc costuma ter uma tecla dedicada na barra de atalhos.
    @bindings.add("escape")
    def _(event: Any) -> None:
        event.app.exit(exception=KeyboardInterrupt)

    # Linhas fixas fora da lista: cabeçalho = linha em branco + título +
    # ┌─┬─┐ + títulos das colunas + ├─┼─┤ (5 linhas); rodapé = 3 linhas no
    # modo multi (Item / Selecionados / atalhos) e 2 nos demais.
    _HEADER_LINES = 5
    _FOOTER_LINES = 3 if is_multi else 2
    # Primeiro item visível no modo TABELA (guardado entre redesenhos pra
    # a rolagem ser estável, sem "pular" a cada tecla).
    view = {"top": 0}
    # Linhas do cartão focado DEPOIS da linha do cursor (a borda superior): é
    # quanto a janela precisa manter visível abaixo dele para o cartão não ser
    # cortado. Cada cartão tem altura diferente (focado = mais linhas), então o
    # valor é medido no desenho em vez de fixo.
    card_state = {"below": 4}

    def _layout_info(columns: int) -> tuple[str, Any, Any, Any]:
        """Layout da lista para a largura atual: ``(layout, larguras, cabeçalhos,
        bordas)``. ``layout`` é "tabela", "cartao" ou "compacto" (ver
        ``interactive_ui.resolve_layout``); as três últimas só vêm preenchidas
        na tabela."""
        tabela_cabe, widths, headers, borders = _get_table_layout(
            max(32, columns - 2),
            is_multi,
            item_category,
            album_role=album_role_mode,
        )
        layout = resolve_layout(
            _layout_local[0] or ui.estado.layout_interativo,
            tabela_cabe,
            item_category,
            columns,
        )
        if layout != "tabela":
            return layout, [], [], {}
        return layout, widths, headers, borders

    def get_header_text() -> list[tuple[str, str]]:
        # Desenha o título + (se a tela for larga o bastante) o cabeçalho
        # da tabela com as bordas superiores ┌─┬─┐. Recalculado a cada
        # redesenho da tela (redimensionar terminal, mover cursor, etc.),
        # por isso mede a largura do terminal toda vez.
        """Generate header text for file browser UI."""
        try:
            columns = get_app().output.get_size().columns
        except Exception:
            columns = ui.raw_width()

        layout, widths, headers, borders = _layout_info(columns)
        is_table = layout == "tabela"

        prefix_len = 5 if is_multi else 3
        hdr_pref = " " * prefix_len

        # Em terminais estreitos, o título não pode empurrar o cabeçalho
        # para fora da área útil. Trunca pela largura visual (Unicode-aware).
        title_line = f"=== {title} ==="
        title_width = max(4, columns - 2)
        if get_cwidth(title_line) > title_width:
            title_line = _align_text(title_line, title_width).rstrip()
        res = [("class:title", f"\n {title_line}\n")]

        if is_table:
            res.append(("class:meta", hdr_pref + borders["top"] + "\n"))

            res.append(("class:meta", hdr_pref + "│ "))

            for idx, (h, w) in enumerate(zip(headers, widths)):
                # Faixas: FUNÇÃO, ANO e QUALIDADE (3 últimas) centralizadas.
                centro = item_category == "track" and idx >= 3
                res.append(
                    (
                        "class:table_header",
                        (_center_text if centro else _align_text)(h, w),
                    )
                )

                if idx < len(headers) - 1:
                    res.append(("class:meta", " │ "))
                else:
                    res.append(("class:meta", " │\n"))

            res.append(("class:meta", hdr_pref + borders["mid"]))

        return res

    def _schedule_height_recheck() -> None:
        # BUGFIX (última linha cortada até o primeiro clique): a fatia de
        # linhas da tabela é calculada com a altura do Window do desenho
        # ANTERIOR (render_info) ou, no primeiro desenho/depois de girar ou
        # redimensionar, com uma estimativa. Se a estimativa difere da altura
        # real, a última linha aparece cortada até algo forçar novo desenho.
        # Depois de cada desenho, compara a altura medida com a usada e, se
        # diferirem, pede UM redesenho (no máximo 3 seguidos, sem laço).
        def _recheck() -> None:
            try:
                info = list_window.render_info
                h = info.window_height if info is not None else 0
                if h > 0 and h != view.get("avail"):
                    if view.get("rechecks", 0) < 3:
                        view["rechecks"] = view.get("rechecks", 0) + 1
                        get_app().invalidate()
                else:
                    view["rechecks"] = 0
            except Exception:
                # Redesenho opcional: não deve derrubar a tela.
                pass

        try:
            asyncio.get_running_loop().call_soon(_recheck)
        except RuntimeError:
            # Sem event loop ativo: o recheck é só cosmético.
            pass

    def get_list_text() -> list[tuple[str, str]]:
        # ------------------------------------------------------------
        # Desenha CADA linha/cartão da lista de opções.
        #
        # Duas "sub-rotinas" de baixo nível fazem o trabalho pesado de
        # truncar texto que não cabe e preencher o resto da linha com
        # espaço/cor de fundo (pra dar efeito de "linha inteira destacada"
        # quando o cursor está em cima):
        #   - add_line(): usada no modo TABELA (colunas alinhadas)
        #   - add_card_line(): usada no modo CARTÃO (bordas ╭─╮ ao redor
        #     de cada item, mais legível em tela estreita)
        #
        # Depois disso vem um loop `for i, opt in enumerate(options_dicts)`
        # com um bloco quase idêntico por item_category (album/track/
        # playlist/artist/filter) -- cada bloco só decide QUAIS campos de
        # `meta` mostrar e em que ordem. Se for adicionar uma nova
        # categoria de item na TUI, é aqui (e em _get_table_layout) que
        # entra o novo bloco, seguindo o padrão dos existentes.
        # ------------------------------------------------------------
        """Generate list text for file browser UI."""
        try:
            columns = get_app().output.get_size().columns
        except Exception:
            columns = ui.raw_width()

        # Em terminais estreitos (celulares), reduzir os detalhes do item
        # focado e do rodapé para preservar a área útil da lista.
        compact_mobile = ui.compact_mode(columns)

        layout, widths, headers, borders = _layout_info(columns)
        is_table = layout == "tabela"
        is_compact = layout == "compacto"
        res = []

        def add_line(
            fragments: Iterable[tuple[str, str]], fill_bg: bool = False
        ) -> None:
            final_fragments = []
            current_w = 0

            for st, txt in fragments:
                txt_w = get_cwidth(txt)
                if current_w + txt_w > columns:
                    allowed = max(0, columns - current_w)
                    trunc_txt = ""
                    temp_w = 0
                    for char in txt:
                        cw = get_cwidth(char)
                        if temp_w + cw > allowed:
                            break
                        trunc_txt += char
                        temp_w += cw

                    if fill_bg:
                        final_fragments.append(("class:hovered", trunc_txt))
                    else:
                        final_fragments.append((st, trunc_txt))
                    current_w += temp_w
                    break
                else:
                    if fill_bg:
                        final_fragments.append(("class:hovered", txt))
                    else:
                        final_fragments.append((st, txt))
                    current_w += txt_w

            padding = max(0, columns - current_w)
            if padding > 0:
                pad_st = "class:hovered" if fill_bg else ""
                final_fragments.append((pad_st, " " * padding))

            final_fragments.append(("", "\n"))
            res.extend(final_fragments)

        inner_w = max(10, columns - 6)

        def add_card_line(
            fragments: Iterable[tuple[str, str]],
            hovered: bool = False,
            is_checked: bool = False,
            border_style: str = "class:meta",
        ) -> None:
            final_fragments = []
            current_w = 0

            border_st = "class:hovered" if hovered else border_style

            # Caractere físico mais grosso (Heavy Box Drawing) se estiver marcado
            vt = "┃" if is_checked else "│"

            final_fragments.append((border_st, f" {vt} "))

            for st, txt in fragments:
                txt_w = get_cwidth(txt)
                if current_w + txt_w > inner_w:
                    allowed = max(0, inner_w - current_w)
                    trunc_txt = ""
                    temp_w = 0
                    for char in txt:
                        cw = get_cwidth(char)
                        if temp_w + cw > allowed:
                            break
                        trunc_txt += char
                        temp_w += cw

                    st_use = (
                        "class:hovered"
                        if hovered
                        else ("class:highlight" if is_checked else st)
                    )
                    final_fragments.append((st_use, trunc_txt))
                    current_w += temp_w
                    break
                else:
                    st_use = (
                        "class:hovered"
                        if hovered
                        else ("class:highlight" if is_checked else st)
                    )
                    final_fragments.append((st_use, txt))
                    current_w += txt_w

            padding = max(0, inner_w - current_w)
            if padding > 0:
                pad_st = (
                    "class:hovered"
                    if hovered
                    else ("class:highlight" if is_checked else "")
                )
                final_fragments.append((pad_st, " " * padding))

            final_fragments.append((border_st, f" {vt}\n"))
            res.extend(final_fragments)

        # MODO TABELA: em vez de deixar o Window rolar por linhas (o que
        # cortava a tabela no meio -- uma linha ├─┼─┤ sobrando embaixo do
        # cabeçalho e a última linha sem borda), calculamos aqui quantos
        # itens cabem (cada item = 1 linha de dados + 1 de borda) e
        # desenhamos só essa fatia. A última borda da fatia é sempre └─┴─┘,
        # então a tabela fica sempre fechada e o conteúdo nunca passa da
        # altura da janela (o Window não precisa rolar).
        # O layout COMPACTO usa a mesma fatia da tabela, mas com 1 linha por item
        # (a tabela gasta 2: dados + borda).
        if is_table or is_compact:
            try:
                term_rows = get_app().output.get_size().rows
            except Exception:
                term_rows = ui.raw_height()
            info = list_window.render_info
            if is_compact:
                # Título (2 linhas) + rodapé com detalhes, contador e atalhos.
                fixed_rows = 2 + _footer_rows()
            else:
                fixed_rows = _HEADER_LINES + max(_FOOTER_LINES, _footer_rows())
            avail = (
                info.window_height
                if info is not None and info.window_height > 0
                # -1: bottom_safe_area (1 linha) também sai da altura útil.
                else term_rows - fixed_rows - 1
            )
            view["avail"] = avail
            _schedule_height_recheck()
            n_items = len(options_dicts)
            k = max(1, avail // (1 if is_compact else 2))
            margin = 1 if k >= 3 else 0
            top = view["top"]
            if cursor_pos < top + margin:
                top = cursor_pos - margin
            elif cursor_pos > top + k - 1 - margin:
                top = cursor_pos - k + 1 + margin
            top = max(0, min(top, max(0, n_items - k)))
            view["top"] = top
            visible = range(top, min(n_items, top + k))
            # O Window guarda a rolagem anterior e pode não zerar sozinho
            # quando o conteúdo passa a caber; como a fatia já cabe, força 0.
            list_window.vertical_scroll = 0
        else:
            visible = range(len(options_dicts))

        for i in visible:
            opt = options_dicts[i]
            hovered = i == cursor_pos
            checked = i in selected_indices

            hovered_start = len(res)
            if hovered:
                res.append(("[SetCursorPosition]", ""))

            style = "class:highlight" if checked else ""

            ptr = "➤" if hovered else " "
            if is_multi:
                chk = "*" if checked else "◇"
                prefix = f" {ptr} {chk} "
            else:
                prefix = f" {ptr} "

            row_st = "class:hovered" if hovered else style
            tit_st = (
                "class:hovered"
                if hovered
                else ("class:highlight" if checked else "class:item_title")
            )
            border_st = (
                "class:hovered"
                if hovered
                else ("class:highlight" if checked else "class:meta")
            )

            # Borda superior e quinas desenhadas com linhas grossas se marcado
            if not is_table and not is_compact:
                top_l = "┏" if checked else "╭"
                top_r = "┓" if checked else "╮"
                hz = "━" if checked else "─"
                res.append((border_st, f" {top_l}{hz * (inner_w + 2)}{top_r}\n"))

            if item_category == "filter" and isinstance(opt, str):
                if is_table or is_compact:
                    add_line([(tit_st, f"{prefix}{opt}")], fill_bg=hovered)
                else:
                    add_card_line(
                        [(tit_st, f"{prefix}{opt}")],
                        hovered=hovered,
                        is_checked=checked,
                        border_style=border_st,
                    )

            elif isinstance(opt, str):
                if is_table or is_compact:
                    add_line([(row_st, f"{prefix}{opt}")], fill_bg=hovered)
                else:
                    add_card_line(
                        [(row_st, f"{prefix}{opt}")],
                        hovered=hovered,
                        is_checked=checked,
                        border_style=border_st,
                    )

            else:
                meta = opt.get("meta", {})
                ql = meta.get("quality", "")
                typ = meta.get("type", "")

                ql_color = f"class:quality_{_quality_tier(ql)}"
                ql_st = (
                    "class:hovered"
                    if hovered
                    else ("class:highlight" if checked else ql_color)
                )

                raw_typ = typ.strip().lower()
                if raw_typ == "album":
                    typ_st = "class:type_album"
                elif raw_typ == "ep":
                    typ_st = "class:type_ep"
                elif raw_typ == "single":
                    typ_st = "class:type_single"
                elif raw_typ == "track":
                    typ_st = "class:type_track"
                elif raw_typ == "compilation":
                    typ_st = "class:type_comp"
                else:
                    typ_st = "class:type_other"

                if hovered:
                    typ_st = "class:hovered"
                elif checked:
                    typ_st = "class:highlight"

                display_typ = typ
                display_typ_st = typ_st
                if album_role_mode and meta.get("show_role"):
                    display_typ = meta.get("role", "--")
                    if not hovered and not checked:
                        if display_typ.startswith("Principal"):
                            display_typ_st = "class:type_album"
                        elif display_typ.startswith("Feat."):
                            display_typ_st = "class:type_ep"
                        elif display_typ == "--":
                            display_typ_st = ""
                        else:
                            display_typ_st = "class:type_track"

                if is_compact:
                    # Uma linha por resultado: "título · artista     ano  24/96".
                    principal, secundario, ano, qualidade = compact_row_texts(
                        meta, item_category, columns, album_role=album_role_mode
                    )
                    sub_st = (
                        "class:hovered"
                        if hovered
                        else ("class:highlight" if checked else "class:meta")
                    )
                    kind_style = {
                        "prefix": style,
                        "title": tit_st,
                        "sub": sub_st,
                        "fill": style,
                        "year": sub_st,
                        "quality": ql_st,
                    }
                    add_line(
                        [
                            (kind_style[kind], text)
                            for kind, text in compact_fragments(
                                prefix, principal, secundario, ano, qualidade, columns
                            )
                        ],
                        fill_bg=hovered,
                    )

                elif item_category == "album":
                    tit_str = meta.get("title", "")
                    art = meta.get("artist", "")
                    yr = meta.get("year", "")
                    fx = str(meta.get("tracks_count", ""))

                    if is_table:
                        tit_align = _align_text(tit_str, widths[0])
                        art_align = _align_text(art, widths[1])
                        typ_align = _align_text(display_typ, widths[2])
                        yr_align = _align_text(yr, widths[3])
                        fx_align = _align_text(fx, widths[4])
                        ql_align = _align_text(ql, widths[5])

                        if hovered:
                            p1 = f"│ {tit_align} │ {art_align} │ {typ_align} │ {yr_align} │ {fx_align} │ "
                            add_line(
                                [
                                    (style, prefix),
                                    (row_st, p1),
                                    (ql_st, ql_align),
                                    (row_st, " │"),
                                ],
                                fill_bg=False,
                            )
                        else:
                            add_line(
                                [
                                    (style, prefix),
                                    (style, "│ "),
                                    (tit_st, tit_align),
                                    (style, " │ "),
                                    (style, art_align),
                                    (style, " │ "),
                                    (display_typ_st, typ_align),
                                    (style, " │ "),
                                    (style, yr_align),
                                    (style, " │ "),
                                    (style, fx_align),
                                    (style, " │ "),
                                    (ql_st, ql_align),
                                    (style, " │"),
                                ],
                                fill_bg=False,
                            )
                    else:
                        l1 = [(tit_st, f"{prefix}{tit_str}")]
                        ql_str = f"[{_qualidade_curta(ql)}]"
                        pad_len = inner_w - get_cwidth(l1[0][1]) - get_cwidth(ql_str)
                        if pad_len > 0:
                            l1.append(("", " " * pad_len))
                            l1.append((ql_st, ql_str))
                        add_card_line(
                            l1,
                            hovered=hovered,
                            is_checked=checked,
                            border_style=border_st,
                        )

                        if hovered:
                            # Uma linha de metadados, igual ao tidal.
                            meta_linha = " · ".join(
                                parte
                                for parte in (
                                    f"👤 {art}" if art else "",
                                    f"📅 {yr}" if yr else "",
                                    f"🎭 {display_typ}" if display_typ else "",
                                    f"🎚 {_qualidade_exibida(ql)}" if ql else "",
                                    f"{fx} faixas" if fx else "",
                                )
                                if parte
                            )
                            add_card_line(
                                [(row_st, f"  {meta_linha}")],
                                hovered=hovered,
                                is_checked=checked,
                                border_style=border_st,
                            )
                        else:
                            add_card_line(
                                [
                                    (style, f"   👤 {art} · "),
                                    (display_typ_st, display_typ),
                                    (style, f" · {yr}"),
                                ],
                                hovered=hovered,
                                is_checked=checked,
                                border_style=border_st,
                            )

                elif item_category == "track":
                    tit_str = meta.get("title", "")
                    art = meta.get("artist", "")
                    alb = meta.get("album", "")
                    year = meta.get("year", "")

                    # Função do artista pesquisado (ver artist_role.py).
                    # Meta antigo, sem "role", cai no tipo como antes.
                    role_tab = meta.get("role", typ)
                    role_full = meta.get("role_full", role_tab)
                    if "role" not in meta:
                        role_st = typ_st
                    elif hovered:
                        role_st = "class:hovered"
                    elif checked:
                        role_st = "class:highlight"
                    elif role_tab.startswith("Principal"):
                        role_st = "class:type_album"
                    elif role_tab.startswith("Feat."):
                        role_st = "class:type_ep"
                    elif role_tab == "—":
                        role_st = ""
                    else:
                        role_st = "class:type_track"

                    if is_table:
                        tit_align = _align_text(tit_str, widths[0])
                        art_align = _align_text(art, widths[1])
                        alb_align = _align_text(alb, widths[2])
                        typ_align = _center_text(role_tab, widths[3])
                        year_align = _center_text(year, widths[4])
                        ql_align = _center_text(_short_quality(ql), widths[5])

                        if hovered:
                            p1 = f"│ {tit_align} │ {art_align} │ {alb_align} │ {typ_align} │ {year_align} │ "
                            add_line(
                                [
                                    (style, prefix),
                                    (row_st, p1),
                                    (ql_st, ql_align),
                                    (row_st, " │"),
                                ],
                                fill_bg=False,
                            )
                        else:
                            add_line(
                                [
                                    (style, prefix),
                                    (style, "│ "),
                                    (tit_st, tit_align),
                                    (style, " │ "),
                                    (style, art_align),
                                    (style, " │ "),
                                    (style, alb_align),
                                    (style, " │ "),
                                    (role_st, typ_align),
                                    (style, " │ "),
                                    (style, year_align),
                                    (style, " │ "),
                                    (ql_st, ql_align),
                                    (style, " │"),
                                ],
                                fill_bg=False,
                            )
                    else:
                        # Ex.: "24b/44.1kHz" -> "[24/44.1]"
                        # Mantém somente profundidade de bits e taxa de amostragem.
                        quality_match = re.search(
                            r"(\d+)\s*b(?:it)?\s*/\s*(\d+(?:[.,]\d+)?)\s*kHz",
                            ql,
                            flags=re.IGNORECASE,
                        )

                        if quality_match:
                            bit_depth = quality_match.group(1)
                            sample_rate = quality_match.group(2).replace(",", ".")
                            ql_short = f"[{bit_depth}/{sample_rate}]"
                        else:
                            # Fallback seguro caso a API mude o formato da qualidade.
                            ql_short = f"[{ql}]"

                        # O prefixo já pertence à coluna da seleção/cursor.
                        # Aqui, o título e a qualidade dividem a largura interna do cartão.
                        title_prefix = f"{prefix}{tit_str}"
                        quality_width = get_cwidth(ql_short)

                        # Uma separação mínima entre o título e a qualidade.
                        gap_width = 1

                        # Não use max(1, ...): se a conta estiver errada ele mascara o erro,
                        # resultando em títulos de apenas uma letra.
                        max_title_width = inner_w - quality_width - gap_width

                        if max_title_width < 8:
                            # Em terminais extremamente estreitos, prioriza o título;
                            # a qualidade irá para a próxima linha.
                            title_display = title_prefix
                            quality_on_next_line = True
                        else:
                            quality_on_next_line = False
                            title_display = title_prefix

                            if get_cwidth(title_display) > max_title_width:
                                ellipsis = "…"
                                usable_width = max_title_width - get_cwidth(ellipsis)

                                truncated = ""
                                used_width = 0

                                for char in title_display:
                                    char_width = get_cwidth(char)

                                    if used_width + char_width > usable_width:
                                        break

                                    truncated += char
                                    used_width += char_width

                                title_display = f"{truncated}{ellipsis}"

                        if quality_on_next_line:
                            l1 = [(tit_st, title_display)]
                        else:
                            pad_len = max(
                                gap_width,
                                inner_w - get_cwidth(title_display) - quality_width,
                            )

                            l1 = [
                                (tit_st, title_display),
                                ("", " " * pad_len),
                                (ql_st, ql_short),
                            ]

                        add_card_line(
                            l1,
                            hovered=hovered,
                            is_checked=checked,
                            border_style=border_st,
                        )

                        if quality_on_next_line:
                            add_card_line(
                                [(ql_st, ql_short)],
                                hovered=hovered,
                                is_checked=checked,
                                border_style=border_st,
                            )

                        if hovered:
                            meta_linha = " · ".join(
                                parte
                                for parte in (
                                    f"👤 {art}" if art else "",
                                    f"💿 {alb}" if alb else "",
                                    f"🎭 {role_full}" if role_full else "",
                                    f"📅 {year}" if year else "",
                                    f"🎚 {_qualidade_exibida(ql)}" if ql else "",
                                )
                                if parte
                            )
                            add_card_line(
                                [(row_st, f"  {meta_linha}")],
                                hovered=hovered,
                                is_checked=checked,
                                border_style=border_st,
                            )
                        else:
                            add_card_line(
                                [
                                    (style, f"   👤 {art} · "),
                                    (role_st, role_tab),
                                    (style, f" · 📅 {year}"),
                                ],
                                hovered=hovered,
                                is_checked=checked,
                                border_style=border_st,
                            )

                elif item_category == "playlist":
                    n = meta.get("name", "")
                    o = meta.get("owner", "")
                    c = str(meta.get("count", 0))
                    dur = meta.get("duration", "--:--")

                    if is_table:
                        n_align = _align_text(n, widths[0])
                        o_align = _align_text(o, widths[1])
                        c_align = _align_text(c, widths[2])
                        dur_align = _align_text(dur, widths[3])

                        if hovered:
                            p1 = f"│ {n_align} │ {o_align} │ {c_align} │ {dur_align} │"
                            add_line([(style, prefix), (row_st, p1)], fill_bg=False)
                        else:
                            add_line(
                                [
                                    (style, prefix),
                                    (style, "│ "),
                                    (tit_st, n_align),
                                    (style, " │ "),
                                    (style, o_align),
                                    (style, " │ "),
                                    (style, c_align),
                                    (style, " │ "),
                                    (style, dur_align),
                                    (style, " │"),
                                ],
                                fill_bg=False,
                            )
                    else:
                        add_card_line(
                            [(tit_st, f"{prefix}{n}")],
                            hovered=hovered,
                            is_checked=checked,
                            border_style=border_st,
                        )
                        if hovered:
                            add_card_line(
                                [(row_st, f"  👤 {o} · 🎵 {c} faixas · ⏱ {dur}")],
                                hovered=hovered,
                                is_checked=checked,
                                border_style=border_st,
                            )
                        else:
                            add_card_line(
                                [(style, f"   👤 {o} · 🎵 {c} · ⏱ {dur}")],
                                hovered=hovered,
                                is_checked=checked,
                                border_style=border_st,
                            )

                elif item_category == "artist":
                    n = meta.get("name", "")
                    c_str = f"{meta.get('count', '')} lançamentos"

                    if is_table:
                        n_align = _align_text(n, widths[0])
                        c_align = _align_text(c_str, widths[1])

                        if hovered:
                            p1 = f"│ {n_align} │ {c_align} │"
                            add_line([(style, prefix), (row_st, p1)], fill_bg=False)
                        else:
                            add_line(
                                [
                                    (style, prefix),
                                    (style, "│ "),
                                    (tit_st, n_align),
                                    (style, " │ "),
                                    (style, c_align),
                                    (style, " │"),
                                ],
                                fill_bg=False,
                            )
                    else:
                        add_card_line(
                            [(tit_st, f"{prefix}👤 {n}")],
                            hovered=hovered,
                            is_checked=checked,
                            border_style=border_st,
                        )
                        if hovered:
                            add_card_line(
                                [(row_st, f"   🎵 {c_str}")],
                                hovered=hovered,
                                is_checked=checked,
                                border_style=border_st,
                            )
                            add_card_line(
                                [(row_st, "   [Enter] para abrir opções")],
                                hovered=hovered,
                                is_checked=checked,
                                border_style=border_st,
                            )
                        else:
                            add_card_line(
                                [(style, f"   🎵 {c_str}")],
                                hovered=hovered,
                                is_checked=checked,
                                border_style=border_st,
                            )

            # Borda inferior e quinas desenhadas com linhas grossas se marcado
            if is_compact:
                pass  # compacto: sem bordas, uma linha por item
            elif not is_table:
                bot_l = "┗" if checked else "╰"
                bot_r = "┛" if checked else "╯"
                hz = "━" if checked else "─"
                res.append((border_st, f" {bot_l}{hz * (inner_w + 2)}{bot_r}\n"))
                if hovered:
                    card_lines = sum(t.count("\n") for _, t in res[hovered_start:])
                    card_state["below"] = max(0, card_lines - 1)
            else:
                empty_prefix = " " * len(prefix)
                edge = borders["bot"] if i == visible[-1] else borders["mid"]
                add_line([("class:meta", empty_prefix + edge)], fill_bg=False)

        # Não acrescentar linhas vazias artificiais ao fim dos cartões:
        # isso aumenta a área rolável e pode deixar o último cartão parcialmente
        # oculto atrás do rodapé em terminais baixos (a-Shell/Split View).

        if res and res[-1][1].endswith("\n"):
            res[-1] = (res[-1][0], res[-1][1][:-1])

        return res

    def _footer_rows() -> int:
        """Linhas que o rodapé ocupa agora (conta as quebras do texto desenhado)."""
        return sum(text.count("\n") for _style, text in get_footer_text())

    def get_footer_text() -> list[tuple[str, str]]:
        # Rodapé: borda inferior da tabela (se aplicável), contador de
        # selecionados (modo multi) e a dica de atalhos de teclado.
        """Generate footer text for file browser UI."""
        try:
            columns = get_app().output.get_size().columns
        except Exception:
            columns = ui.raw_width()

        layout = _layout_info(columns)[0]
        res: list[tuple[str, str]] = []

        compact_mobile = ui.compact_mode(columns)
        if layout == "compacto" and options_dicts:
            # Painel do item focado (a linha da lista é curta de propósito). Sempre
            # com a mesma altura, para a lista não "pular" ao mudar de item.
            focado = options_dicts[min(cursor_pos, len(options_dicts) - 1)]
            meta = focado.get("meta", {}) if isinstance(focado, dict) else {}
            res.extend(
                (style, f"{text}\n")
                for style, text in compact_detail_lines(
                    meta if isinstance(focado, dict) else None,
                    item_category,
                    columns,
                    album_role=album_role_mode,
                )
            )
        if options_dicts:
            if compact_mobile and is_multi:
                # Contador curto e estável em telas estreitas.
                res.append(
                    (
                        "class:meta",
                        f" Item {cursor_pos + 1}/{len(options_dicts)} · Sel.: {len(selected_indices)}\n",
                    )
                )
            else:
                res.append(
                    (
                        "class:meta",
                        f" Item {cursor_pos + 1} de {len(options_dicts)}"
                        f" · ordem: {_criterio_atual[0]} · layout: {layout}\n",
                    )
                )

        if compact_mobile:
            # No rodapé estreito, explicar cada tecla em fragmentos curtos e
            # quebrar somente a legenda. Os cartões/lista mantêm a largura e a
            # altura próprias; o rodapé reserva as linhas necessárias.
            res.extend(
                ("class:footer", f" {line}\n")
                for line in _linhas_de_atalhos_compactos(
                    columns,
                    is_multi=is_multi,
                    sortable=sortable,
                    item_category=item_category,
                )
            )
            return res

        if layout == "tabela":
            grupos = _grupos_de_atalhos(
                columns,
                is_multi=is_multi,
                sortable=sortable,
                item_category=item_category,
            )
            if grupos is not None:
                if is_multi:
                    res.append(
                        (
                            "class:checkbox",
                            f" * Selecionados: {len(selected_indices)}\n",
                        )
                    )
                for rotulo, texto in grupos:
                    res.append(("class:meta", rotulo))
                    res.append(("class:footer", f"{texto}\n"))
                return res

        if is_multi:
            res.append(
                ("class:checkbox", f" * Selecionados: {len(selected_indices)}\n")
            )
        res.append(
            (
                "class:footer",
                _linha_unica_de_atalhos(
                    columns,
                    is_multi=is_multi,
                    sortable=sortable,
                    item_category=item_category,
                )
                + "\n",
            )
        )
        return res

    header_window = Window(
        content=FormattedTextControl(text=como_texto_formatado(get_header_text)),
        dont_extend_height=True,
        # O título ocupa duas linhas no modo cartão e até cinco no modo tabela.
        # Limitar a altura impede que o cabeçalho roube espaço da lista.
        height=Dimension(min=2, max=_HEADER_LINES),
    )

    list_window = Window(
        content=FormattedTextControl(
            text=como_texto_formatado(get_list_text), focusable=True
        ),
        # A lista é a única região flexível da tela. Sem peso explícito, alguns
        # terminais calculam sua altura a partir do conteúdo formatado e o
        # rodapé acaba visualmente sobrepondo o último cartão.
        height=Dimension(min=0, weight=1),
        # No modo tabela a rolagem é feita em get_list_text (fatia de itens),
        # então o Window não deve aplicar margens próprias.
        scroll_offsets=ScrollOffsets(
            # Cartões têm várias linhas por item. Uma margem inferior maior
            # evita que o item focado encoste no rodapé e fique visualmente
            # cortado quando a janela do terminal é baixa.
            top=lambda: 0 if _table_is_active() else 1,
            bottom=lambda: 0 if _table_is_active() else card_state["below"],
        ),
        wrap_lines=False,
    )

    def _footer_height() -> Dimension:
        # A altura acompanha as linhas reais da legenda compacta. Isso pode
        # reservar linhas do rodapé, mas nunca altera as dimensões dos cartões.
        try:
            columns = get_app().output.get_size().columns
        except Exception:
            columns = ui.raw_width()
        if ui.compact_mode(columns) or _layout_info(columns)[0] == "compacto":
            return Dimension.exact(max(1, _footer_rows()))
        return Dimension.exact(max(_FOOTER_LINES, _footer_rows()))

    footer_window = Window(
        content=FormattedTextControl(text=como_texto_formatado(get_footer_text)),
        dont_extend_height=True,
        height=_footer_height,
    )

    # Alguns terminais móveis (incluindo a-Shell com a barra de atalhos aberta)
    # anunciam mais linhas do que as que ficam realmente visíveis. Uma linha
    # vazia de segurança mantém o rodapé fora da área coberta pela barra inferior.
    bottom_safe_area = Window(
        content=FormattedTextControl(text=" "),
        height=Dimension.exact(1),
        dont_extend_height=True,
        style="class:background",
    )

    def _table_is_active() -> bool:
        """Avalia a cada redesenho se o layout é uma fatia de itens (tabela ou compacto)"""
        try:
            columns = get_app().output.get_size().columns
        except Exception:
            columns = ui.raw_width()

        # Tabela e compacto desenham a fatia de itens por conta própria (a
        # rolagem do Window fica desligada); o cartão deixa o Window rolar.
        return _layout_info(columns)[0] in ("tabela", "compacto")

    # Monta a tela cheia (header + lista rolável + rodapé) e bloqueia
    # aqui até o usuário confirmar (Enter) ou cancelar (Ctrl+C).
    layout = Layout(
        HSplit(
            [
                header_window,
                list_window,
                footer_window,
                bottom_safe_area,
            ]
        )
    )

    app: Application[Any] = Application(
        layout=layout,
        key_bindings=bindings,
        full_screen=True,
        style=pt_style,
        mouse_support=True,
    )

    res = await app.run_async()
    if isinstance(res, Exception):
        raise res
    return res


WEB_URL = "https://play.qobuz.com/"
ARTISTS_SELECTOR = "td.chartlist-artist > a"
TITLE_SELECTOR = "td.chartlist-name > a"
# Mapa código-de-qualidade -> texto legível (mesmos códigos usados em
# commands.py: -q/--quality). Se o Qobuz adicionar uma nova qualidade,
# precisa espelhar aqui E em commands.py (choices=[5, 6, 7, 27]).
QUALITIES = {
    5: "5 - MP3",
    6: "6 - 16 bit, 44.1kHz",
    7: "7 - 24 bit, <96kHz",
    27: "27 - 24 bit, >96kHz",
}

logger = logging.getLogger(__name__)


# `_classify_release_type` agora mora em utils.py como `classify_release_type`
# (importado acima) -- movido pra la pra poder ser usado tambem por
# downloader.py na hora de nomear a pasta de download, sem criar import
# circular (core.py importa downloader.py). Antes, a busca/TUI classificava
# certo mas o download real usava uma logica separada e mais simples que so
# confiava na tag "release_type" da API, o que podia divergir (ex.: release
# de 5 faixas marcado "Single" pela gravadora baixava pra pasta "Single/" em
# vez de "EP/"). Ver utils.py para a implementacao e a regra de contagem.


# ==============================================================================
# CLASSE QobuzDL -- motor principal: busca, download, importação de playlists
# e o modo interativo. Uma instância é criada 1x por execução (em cli.py) e
# guarda todas as preferências de download (qualidade, formatos, tags, etc.)
# como atributos de instância, usados por todos os métodos abaixo.
# ==============================================================================
class QobuzDL:
    def __init__(
        self,
        directory: str = "QobuzDownloads",
        quality: int | str = 6,
        embed_art: bool = False,
        lucky_limit: int = 1,
        lucky_type: str = "album",
        interactive_limit: int = 20,
        ignore_singles_eps: bool = False,
        no_m3u_for_playlists: bool = False,
        quality_fallback: bool = True,
        cover_og_quality: bool = False,
        no_cover: bool = False,
        downloads_db: str | None = None,
        folder_format: str = "{artist} - {album} ({year}) [{bit_depth}B-{sampling_rate}kHz]",
        track_format: str = "{track_number} - {track_title}",
        smart_discography: bool = False,
        fetch_lyrics: bool = True,
        no_lrc_files: bool = False,
        genius_token: str | None = None,
        force_english: bool = True,
        no_credits: bool = False,
        settings: Optional[QobuzDLSettings] = None,
        booklet_only: bool = False,
        blacklist: str | None = None,
        playlist_as_albums: bool = False,
    ) -> None:
        """Initialize QobuzDL with download directory, quality settings, format patterns, and feature flags."""
        self.directory = create_and_return_dir(directory)
        self.quality = quality
        self.embed_art = embed_art
        self.lucky_limit = lucky_limit
        self.lucky_type = lucky_type
        self.interactive_limit = interactive_limit
        self.ignore_singles_eps = ignore_singles_eps
        self.no_m3u_for_playlists = no_m3u_for_playlists
        self.quality_fallback = quality_fallback
        self.cover_og_quality = cover_og_quality
        self.no_cover = no_cover
        self.downloads_db = create_db(downloads_db) if downloads_db else None
        self.folder_format = folder_format
        self.track_format = track_format
        self.smart_discography = smart_discography
        self.fetch_lyrics = fetch_lyrics
        self.no_lrc_files = no_lrc_files
        self.genius_token = genius_token
        self.force_english = force_english
        self.no_credits = no_credits
        self.settings = settings or QobuzDLSettings()
        # Raiz dos downloads: o downloader usa pra achar <raiz>/Playlist/ e
        # tirar das playlists as faixas que acabaram de entrar num álbum.
        self.settings.library_root = self.directory
        self.delay = getattr(self.settings, "delay", 0)
        # Cache de capa do lote (álbum -> bytes): playlist agrupa por álbum
        # e álbuns repetidos no lote não buscam a capa de novo.
        self._cover_cache: dict = {}
        # Retry: login que falhou vira falha do item nativo (delegado segue).
        self._login_falhou: str = ""
        self._letras_cache: dict = {}
        self.booklet_only = booklet_only
        self.playlist_as_albums = playlist_as_albums

        self.blacklist_patterns: list[str] = []
        self.allowed_release_types: list[str] | None = None
        if blacklist and os.path.isfile(blacklist):
            try:
                with open(blacklist, encoding="utf-8") as f:
                    self.blacklist_patterns = [
                        line.strip().lower()
                        for line in f
                        if line.strip() and not line.startswith("#")
                    ]
                ui.step(
                    f"Blacklist carregada: {len(self.blacklist_patterns)} padrão(ões) ativo(s)."
                )
            except Exception as e:
                ui.error(f"Não foi possível carregar a blacklist ({type(e).__name__}).")

    async def initialize_client(
        self, email: str, pwd: str, app_id: str, secrets: Any
    ) -> None:
        """Faz login na API do Qobuz (qopy.Client) usando as credenciais
        vindas do config.ini/keyring. Chamado 1x logo depois de instanciar
        QobuzDL (exceto no comando "auth", que não precisa de sessão)."""
        old_client = getattr(self, "client", None)
        self.client = await qopy.Client.create(
            email,
            pwd,
            app_id,
            secrets,
            self.settings.user_auth_token,
            force_english=self.force_english,
        )
        try:
            self.client.requests_per_minute = getattr(
                self.settings, "requests_per_minute", 480
            )
        except AttributeError:
            pass  # cliente de teste sem o atributo: vale o padrão dele
        if old_client is not None and old_client is not self.client:
            await old_client.close()
        ui.step(ui.tail("Qualidade máxima", QUALITIES[int(self.quality)]))

    async def get_tokens(self) -> Any:
        """Busca App ID + secrets "na hora" via bundle.py (scraping do
        bundle.js). Não é chamado no fluxo normal (que lê app_id/secrets já
        salvos no config.ini) -- serve como forma alternativa de obter
        credenciais de API atualizadas sem passar pelo wizard -r.

        ⚠️ MUDANÇA: este método era `def` (síncrono) e chamava `Bundle()`
        (que faz requisições HTTP síncronas com httpx.Client). Rodar isso
        dentro de um app assíncrono TRAVA o event loop inteiro durante o
        download do bundle.js. Agora usa `await Bundle.create()` (versão
        assíncrona, ver bundle.py) para não bloquear.
        SE ALGO FORA DESTE ARQUIVO CHAMA `qobuz_dl_instance.get_tokens()`
        sem `await`, essa chamada vai parar de funcionar (vira coroutine
        não executada) -- procure por "get_tokens(" em cli.py e outros
        arquivos e adicione `await` na chamada.
        """
        bundle = await Bundle.create()
        self.app_id = bundle.get_app_id()
        self.secrets = [secret for secret in bundle.get_secrets().values() if secret]

    async def retry_album(
        self, album_id: Any, album_dir: str, track_ids: Iterable[Any]
    ) -> bool:
        """Repete as faixas `track_ids` de um álbum já baixado (comando `retry`).

        Reusa o download normal de álbum, mas: grava na pasta `album_dir` (a que
        já existe, não a recalculada pelo folder_format), mexe só nas faixas
        pedidas e deixa o resumo para quem chamou. Não consulta o banco de
        "já baixado": o álbum consta lá justamente por ter sido baixado antes.
        Erros viram log e `False`, como em `download_from_id`.
        """
        try:
            dloader = downloader.Download(
                self.client,
                album_id,
                self.directory,
                int(self.quality),
                self.embed_art,
                self.ignore_singles_eps,
                self.quality_fallback,
                self.cover_og_quality,
                self.no_cover,
                self.folder_format,
                self.track_format,
                self.fetch_lyrics,
                self.no_lrc_files,
                self.genius_token,
                self.no_credits,
                self.settings,
                self.downloads_db,
                booklet_only=self.booklet_only,
                playlist_as_albums=self.playlist_as_albums,
                cover_cache=getattr(self, "_cover_cache", None),
                letras_cache=getattr(self, "_letras_cache", None),
            )
            dloader.force_album_dir = album_dir
            dloader.only_track_ids = {str(t) for t in track_ids}
            dloader.suppress_album_summary = True
            return bool(await dloader.download_id_by_type(False, suppress_header=True))
        except (httpx.HTTPError, NonStreamable) as e:
            ui.error(f"Erro ao repetir o álbum {album_id} ({type(e).__name__}).")
        except Exception as e:
            ui.error(
                f"Erro inesperado repetindo o álbum {album_id} ({type(e).__name__})."
            )
            logger.debug("Detalhes do erro inesperado", exc_info=True)
        return False

    async def _maximo_da_faixa(self, track_id: Any) -> Optional[tuple[int, float]]:
        """(bit depth, taxa em kHz) máximos que o Qobuz tem para a faixa, ou None.

        Usado só para reconhecer, pelo ID, uma faixa que já está no disco na
        melhor qualidade que existe (ver faixa_existente.py). Os metadados vêm do
        cache de metadados, então repetir a consulta não custa uma chamada nova.
        """
        meta = await self.client.get_track_meta(track_id)
        bits = meta.get("maximum_bit_depth") if isinstance(meta, dict) else None
        taxa = meta.get("maximum_sampling_rate") if isinstance(meta, dict) else None
        if not bits or not taxa:
            return None
        return int(bits), float(taxa)

    # -- --tag-only --------------------------------------------------------
    async def _retag_faixa(self, item: dict, album: dict, *, istrack: bool) -> bool:
        """Reaplica as tags numa faixa já baixada (--tag-only).

        Localiza o arquivo pelo índice da biblioteca (melhor cópia) ou
        pelo registro do banco; ausente pula com aviso. Não baixa
        áudio, capa nem letra: a capa embutida e o COMMENT são
        preservados (`preserve_cover_info`), os links do serviço são
        regravados.
        """
        titulo = item.get("title") or f"ID {item.get('id')}"
        achados = await arquivos_da_faixa(
            self.downloads_db, item.get("id"), self.directory
        )
        caminho = achados[0].caminho if achados else ""
        if not caminho or not os.path.isfile(caminho):
            row = await handle_download_id(
                self.downloads_db,
                item.get("id"),
                add_id=False,
                quality=self.quality,
            )
            caminho = str(row[1]) if row and len(row) > 1 else ""
        if not caminho or not os.path.isfile(caminho):
            ui.skip(f"Não encontrado no disco: {titulo} (pulando)")
            return False
        ext = os.path.splitext(caminho)[1].lower()
        if ext not in (".flac", ".mp3"):
            ui.skip(f"Formato sem suporte a tags: {caminho} (pulando)")
            return False
        mb_ids = None
        if getattr(self.settings, "musicbrainz", False):
            mb_ids = await downloader._musicbrainz_ids(item, album)
        funcao = metadata.tag_flac if ext == ".flac" else metadata.tag_mp3
        await rodar(
            "pos",
            funcao,
            caminho,
            os.path.dirname(caminho),
            caminho,
            item,
            album,
            istrack=istrack,
            em_image=False,
            settings=self.settings,
            musicbrainz_ids=mb_ids,
            preserve_cover_info=True,
            include_service_links=True,
        )
        ui.ok(f"Tags reaplicadas: {caminho}")
        return True

    async def _tag_only(
        self,
        item_id: Any,
        album: bool = True,
        alt_path: str | None = None,
        is_playlist: bool = False,
        title: Any = None,
    ) -> bool:
        """``--tag-only``: só reaplica tags no que já está no disco.

        Álbum: todas as faixas (ausente pula, resultado False se alguma
        faltou). Faixa avulsa/playlist: a faixa. Respeita
        --since/--before (fora do intervalo pula sem falhar). Nunca
        pede URL de stream: nenhum áudio é baixado.
        """
        since = getattr(self.settings, "since_date", None)
        before = getattr(self.settings, "before_date", None)
        try:
            if album:
                album_meta = await self.client.get_album_meta(item_id)
                data = album_meta.get("release_date_original")
                if not data_no_intervalo(data, since, before):
                    ui.skip(
                        f"Fora do intervalo de datas: "
                        f"{album_meta.get('title', item_id)} ({data})"
                    )
                    return True
                tracks = album_meta.get("tracks", {}).get("items", [])
                ok = True
                for item in tracks:
                    ok = await self._retag_faixa(item, album_meta, istrack=False) and ok
                return ok
            track_meta = await self.client.get_track_meta(item_id)
            album_meta = track_meta.get("album", {}) or {}
            data = album_meta.get("release_date_original") or track_meta.get(
                "release_date_original"
            )
            if not data_no_intervalo(data, since, before):
                ui.skip(
                    f"Fora do intervalo de datas: "
                    f"{title or track_meta.get('title', item_id)} ({data})"
                )
                return True
            ok = await self._retag_faixa(track_meta, album_meta, istrack=True)
            if ok and is_playlist and alt_path:
                # A playlist continua apontando para o arquivo existente.
                achados = await arquivos_da_faixa(
                    self.downloads_db, item_id, self.directory
                )
                if achados:
                    try:
                        link_existing_track(alt_path, item_id, achados[0].caminho)
                    except Exception as e:
                        logger.debug(f"Falha ao ligar faixa à playlist: {e}")
            if is_playlist:
                if ok:
                    self.settings.pl_success = (
                        getattr(self.settings, "pl_success", 0) + 1
                    )
                else:
                    self.settings.pl_failed = getattr(self.settings, "pl_failed", 0) + 1
            return ok
        except Exception as e:
            ui.error(
                f"Erro no --tag-only do item {item_id} ({type(e).__name__}). Pulando..."
            )
            logger.debug("Detalhes do erro inesperado", exc_info=True)
            if is_playlist:
                self.settings.pl_failed = getattr(self.settings, "pl_failed", 0) + 1
            return False

    async def _dry_run(
        self,
        item_id: Any,
        album: bool = True,
        alt_path: str | None = None,
        is_playlist: bool = False,
        title: Any = None,
    ) -> bool:
        """``--dry-run`` do ``dl``: resolve e lista o que baixaria.

        Mesmo desenho do tidal-dl-ultra: nenhuma escrita (sem arquivo,
        sem banco, sem sentinela, sem pasta) e nenhum stream pedido --
        só os metadados. Os filtros de seleção aparecem como
        "pularia". Antes a flag era parseada e ignorada no caminho do
        ``dl``: quem pedia simulação baixava de verdade.
        """
        since = getattr(self.settings, "since_date", None)
        before = getattr(self.settings, "before_date", None)
        destino = alt_path or self.directory
        try:
            if album:
                album_meta = await self.client.get_album_meta(item_id)
                artista = downloader._artist_label(
                    album_meta,
                    fallback=(album_meta.get("artist") or {}).get("name", ""),
                )
                titulo = downloader._get_title(album_meta)
                ui.emit(
                    ui.colorir_rotulo("[dry-run]") + f" Álbum: {artista} - {titulo}"
                )
                motivo = None
                if not album_meta.get("streamable", True):
                    motivo = "não disponível para streaming"
                elif getattr(self, "ignore_singles_eps", False) and (
                    album_meta.get("release_type") != "album"
                    or (album_meta.get("artist") or {}).get("name") == "Various Artists"
                ):
                    motivo = "single/EP/VA (--albums-only)"
                elif not data_no_intervalo(
                    album_meta.get("release_date_original"), since, before
                ):
                    motivo = (
                        "fora do intervalo de datas "
                        f"({album_meta.get('release_date_original') or 'sem data'}; "
                        f"{since or '...'} a {before or '...'})"
                    )
                if motivo:
                    ui.emit(ui.colorir_rotulo("[dry-run]") + f" pularia: {motivo}")
                    return True
                ui.emit(ui.colorir_rotulo("[dry-run]") + f" pasta: {destino}")
                for item in album_meta.get("tracks", {}).get("items", []):
                    ui.emit(
                        ui.colorir_rotulo("[dry-run]")
                        + f"   faixa: {downloader._get_title(item)}"
                    )
                return True
            track_meta = await self.client.get_track_meta(item_id)
            album_meta = track_meta.get("album", {}) or {}
            artista = downloader._artist_label(
                track_meta,
                fallback=(track_meta.get("performer") or {}).get("name", ""),
            )
            titulo = title or downloader._get_title(track_meta)
            ui.emit(
                ui.colorir_rotulo("[dry-run]") + f" Faixa: {artista} - {titulo} "
                f"(álbum: {downloader._get_title(album_meta) if album_meta else '--'})"
            )
            data = album_meta.get("release_date_original") or track_meta.get(
                "release_date_original"
            )
            if not data_no_intervalo(data, since, before):
                ui.emit(
                    ui.colorir_rotulo("[dry-run]")
                    + " pularia: fora do intervalo de datas "
                    f"({data or 'sem data'}; {since or '...'} a {before or '...'})"
                )
                return True
            ui.emit(ui.colorir_rotulo("[dry-run]") + f" pasta: {destino}")
            if is_playlist:
                self.settings.pl_success = getattr(self.settings, "pl_success", 0) + 1
            return True
        except Exception as e:
            ui.error(
                f"Erro no --dry-run do item {item_id} ({type(e).__name__}). Pulando..."
            )
            logger.debug("Detalhes do erro inesperado", exc_info=True)
            if is_playlist:
                self.settings.pl_failed = getattr(self.settings, "pl_failed", 0) + 1
            return False

    def _prefetch_meta(self, item_id: Any, *, album: bool) -> None:
        """Pré-busca os metadados do próximo item, sem bloquear nem errar.

        Roda durante o download/stagger do item atual; quando o item de
        fato começar, o ``album/get``/``track/get`` dele reaproveita esta
        busca (dedup em voo no cliente + cache de metadados em disco).
        Falha aqui é silenciosa de propósito: o erro de verdade aparece no
        uso real, na hora certa, e a nova tentativa não é impedida.
        """
        cliente = getattr(self, "client", None)
        buscar = getattr(cliente, "get_album_meta" if album else "get_track_meta", None)
        if not callable(buscar) or not item_id:
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        tarefas: dict = getattr(self, "_prefetch_tarefas", None) or {}
        self._prefetch_tarefas = tarefas
        chave = ("album" if album else "track", str(item_id))
        atual = tarefas.get(chave)
        if atual is not None and not atual.done():
            return

        async def _buscar() -> None:
            try:
                await buscar(item_id)
            except Exception:
                logger.debug("Prefetch de metadados falhou", exc_info=True)

        tarefa = asyncio.ensure_future(_buscar())
        tarefas[chave] = tarefa

        def _limpar(_t: Any, _chave: Any = chave) -> None:
            if tarefas.get(_chave) is _t:
                tarefas.pop(_chave, None)

        tarefa.add_done_callback(_limpar)

    async def download_from_id(
        self,
        item_id: Any,
        album: bool = True,
        alt_path: str | None = None,
        is_playlist: bool = False,
        playlist_index: Any = None,
        playlist_total: Any = None,
        is_parallel: bool = False,
        position_pool: Any = None,
        suppress_header: bool = False,
        title: Any = None,
        suppress_track_summary: bool = False,
        existente_para_completar: str = "",
    ) -> Any:
        """Baixa UM item (álbum ou faixa) já sabendo o `item_id`. É o
        "menor" ponto de entrada de download -- handle_url(),
        download_list_of_urls() e download_from_playlist_file() todos
        convergem pra cá no final. Cuida de: checar se já foi baixado
        (banco local), instanciar o downloader.Download de fato, tratar
        erros sem derrubar o programa inteiro (loga e segue pro próximo
        item). O --delay entre faixas é aplicado no downloader, uma vez
        por faixa."""
        if getattr(self.settings, "dry_run", False):
            return await self._dry_run(
                item_id,
                album=album,
                alt_path=alt_path,
                is_playlist=is_playlist,
                title=title,
            )
        if getattr(self.settings, "tag_only", False):
            return await self._tag_only(
                item_id,
                album=album,
                alt_path=alt_path,
                is_playlist=is_playlist,
                title=title,
            )
        # Faixa (avulsa ou de playlist): confere pelo ID do Qobuz se já existe uma
        # cópia em qualidade IGUAL OU MAIOR que a pedida (a máxima vale para
        # qualquer pedido). Vem ANTES da consulta antiga porque ela apaga do
        # banco o registro cujo arquivo sumiu, e aqui ainda dá para achar o
        # arquivo movido. Ver faixa_existente.py.
        existente = None
        _row: Any  # tupla do banco ou None (sem isto o mypy fixa o tipo na tupla)
        # Caminho já auditado pelo sync (vínculo da biblioteca): sem banco
        # ele não seria reencontrado e duplicaria na playlist.
        _existente_auditado = (
            existente_para_completar
            if not album
            and existente_para_completar
            and os.path.isfile(existente_para_completar)
            else ""
        )
        if not album and not _existente_auditado:
            existente = await localizar_faixa_ja_baixada(
                self.downloads_db,
                item_id,
                self.quality,
                self.directory,
                consultar_maximo=self._maximo_da_faixa,
                somente_dentro_de=(
                    self.directory
                    if getattr(self.settings, "destino_explicito", False)
                    and not is_playlist
                    else None
                ),
            )
        if existente:
            _row = (str(item_id), existente.caminho, "downloaded", "track")
        elif _existente_auditado:
            _row = (str(item_id), _existente_auditado, "downloaded", "track")
        else:
            _row = await handle_download_id(
                self.downloads_db, item_id, add_id=False, quality=self.quality
            )
        if (
            _row
            and not album
            and not is_playlist
            and getattr(self.settings, "destino_explicito", False)
        ):
            # Destino pedido (-d, inclusive item da fila): cópia fora
            # dele não atende o pedido -- baixa na pasta pedida.
            caminho_existente = str(_row[1]) if len(_row) > 1 else ""
            raiz = os.path.abspath(str(self.directory))
            try:
                dentro = (
                    os.path.commonpath([raiz, os.path.abspath(caminho_existente)])
                    == raiz
                )
            except ValueError:  # outra unidade no Windows: fora
                dentro = False
            if caminho_existente and not dentro:
                existente = None
                _row = None
        # Para faixas avulsas, o registro só é suficiente quando o arquivo
        # continua presente (validado por handle_download_id). Para álbuns,
        # NÃO pule com base apenas no registro: o diretório pode existir com
        # uma ou mais faixas removidas. Deixe o downloader reconciliar cada
        # ID individualmente e baixar somente o que estiver faltando.
        _incompleta_biblioteca = ""
        if _row and not album:
            # Parcial gravado no banco não pula: auditoria local do
            # arquivo decide; faltando, cai p/ completar no lugar.
            _caminho_row = (
                str(_row[1])
                if isinstance(_row, (tuple, list)) and len(_row) > 1
                else ""
            )
            if _caminho_row and os.path.isfile(_caminho_row):
                _faltando_row = await rodar(
                    "scan",
                    auditar_faixa_existente,
                    _caminho_row,
                    item_id,
                    embed_art=bool(getattr(self, "embed_art", True)),
                    fetch_lyrics=bool(
                        getattr(self, "fetch_lyrics", False)
                        and not getattr(self.settings, "lyrics_destino_nenhum", False)
                    ),
                    settings=self.settings,
                )
                if _faltando_row:
                    _incompleta_biblioteca = _caminho_row
                    _row = None
                    existente = None
        if _row and not album:
            # Faixa de playlist que já existe em outra pasta (álbum ou outra
            # playlist): não baixa de novo, mas a playlist passa a apontar
            # pro arquivo existente (aparece no .m3u e o sync a reconhece).
            if is_playlist and alt_path:
                try:
                    link_existing_track(
                        alt_path, item_id, _row[1] if len(_row) > 1 else ""
                    )
                except Exception as e:
                    logger.debug(f"Falha ao ligar faixa à playlist: {e}")
            # Avisa QUAL item foi pulado (com a posição na playlist, quando
            # houver) e o MOTIVO. Antes era um logger.info genérico, que não
            # aparecia no terminal e não dizia qual faixa tinha sido pulada.
            # Posição/total na playlist ([01/20]), o mesmo índice da
            # árvore/barra/resumo; sem total, só a posição ([01]).
            _pos = (
                f"[{ui.format_index(playlist_index, playlist_total)}] "
                if playlist_index
                else ""
            )
            _nome = title or f"ID {item_id}"
            if existente:
                ui.skip(
                    f"{_pos}{_nome} (já baixada: ID {item_id} confere em "
                    f"{os.path.basename(existente.caminho)}, {existente.descricao}"
                    "; use --no-db para baixar de novo)"
                )
            else:
                ui.skip(
                    f"{_pos}{_nome} (já baixada: ID {item_id} consta no banco "
                    "local; use --no-db para baixar de novo)"
                )
            if is_playlist:
                self.settings.pl_existing = getattr(self.settings, "pl_existing", 0) + 1
            return True
        success = False
        try:
            dloader = downloader.Download(
                self.client,
                item_id,
                alt_path or self.directory,
                int(self.quality),
                self.embed_art,
                self.ignore_singles_eps,
                self.quality_fallback,
                self.cover_og_quality,
                self.no_cover,
                self.folder_format,
                self.track_format,
                self.fetch_lyrics,
                self.no_lrc_files,
                self.genius_token,
                self.no_credits,
                self.settings,
                self.downloads_db,
                is_playlist=is_playlist,
                playlist_track_number=playlist_index,
                playlist_total=playlist_total,
                booklet_only=self.booklet_only,
                playlist_as_albums=self.playlist_as_albums,
                cover_cache=getattr(self, "_cover_cache", None),
                letras_cache=getattr(self, "_letras_cache", None),
            )
            if _incompleta_biblioteca:
                dloader.existente_para_completar = _incompleta_biblioteca
                if is_playlist and alt_path:
                    try:
                        link_existing_track(alt_path, item_id, _incompleta_biblioteca)
                    except Exception as e:
                        logger.debug(f"Falha ao ligar faixa à playlist: {e}")
            success = bool(
                await dloader.download_id_by_type(
                    not album,
                    is_parallel=is_parallel,
                    position_pool=position_pool,
                    suppress_header=suppress_header,
                    suppress_track_summary=suppress_track_summary,
                )
            )
        except httpx.HTTPStatusError as e:
            status = e.response.status_code
            if status == 404:
                tipo = "album" if album else "track"
                provavel_url = f"{WEB_URL}/{tipo}/{item_id}"
                ui.warn(
                    f"Item {item_id} não encontrado (404). Verifique a URL: {provavel_url}"
                )
            else:
                ui.error(f"Erro HTTP {status} no item {item_id}. Pulando...")
            if is_playlist:
                self.settings.pl_failed = getattr(self.settings, "pl_failed", 0) + 1
        except (httpx.RequestError, NonStreamable) as e:
            ui.error(f"Erro na liberação ({type(e).__name__}). Pulando...")
            if is_playlist:
                self.settings.pl_failed = getattr(self.settings, "pl_failed", 0) + 1
        except Exception as e:
            ui.error(
                f"Erro inesperado baixando item {item_id} ({type(e).__name__}). Pulando..."
            )
            logger.debug("Detalhes do erro inesperado", exc_info=True)
            if is_playlist:
                self.settings.pl_failed = getattr(self.settings, "pl_failed", 0) + 1

        # --delay é espera ENTRE FAIXAS e já é aplicado uma vez por faixa
        # no downloader; dormir de novo aqui por item cobrava o dobro em
        # playlist/lote (faixa + item) e um extra no fim de cada álbum.
        return success

    async def handle_url(self, url: str) -> Any:
        """Processa UMA URL do Qobuz. É o coração do comando `dl`.

        Fluxo:
        1. Identifica o tipo da URL (álbum/faixa/artista/label/playlist)
           via get_url_info() e escolhe a função de busca certa em `possibles`.
        2. Se for um "container" (artista/label/playlist), busca todos os
           itens dele; se for artista E estiver em sessão interativa, abre
           um filtro extra pra escolher Album/EP/Single/Live/Compilation.
        3. Aplica smart_discography (filtra spam) e/ou blacklist.
        4. Decide se baixa em paralelo (max_workers > 1) ou sequencial, e
           dispara download_from_id() para cada item.
        5. No final, gera o .m3u da playlist (se aplicável) e imprime um
           resumo de sucesso/pulados/falhas.

        ⚠️ Se for mexer na geração do .m3u, note que há uma chamada
        DUPLICADA de make_m3u(new_path) logo abaixo (dois `if` idênticos
        em sequência) -- parece bug residual, mas como make_m3u
        provavelmente é idempotente (só reescreve o arquivo), não chega a
        quebrar nada; ainda assim, ao mexer nessa área, considere remover
        a duplicata.
        """
        possibles = {
            "playlist": {
                "func": self.client.get_plist_meta,
                "iterable_key": "tracks",
            },
            "artist": {
                "func": self.client.get_artist_meta,
                "iterable_key": "albums",
            },
            "label": {
                "func": self.client.get_label_meta,
                "iterable_key": "albums",
            },
            "album": {"album": True, "func": None, "iterable_key": None},
            "track": {"album": False, "func": None, "iterable_key": None},
        }
        try:
            url_type, item_id = get_url_info(url)
            type_dict = possibles[url_type]
        except (KeyError, IndexError, AttributeError):
            # AttributeError: get_url_info não reconheceu o formato da URL
            # (outro site, página de artista da loja etc.).
            ui.error(f'URL inválida: "{url}". Use URLs de https://play.qobuz.com.')
            return False

        if type_dict["func"]:
            content = []
            async for chunk in type_dict["func"](item_id):
                content.append(chunk)

            if not content:
                ui.warn(
                    f"URL pulada: conteúdo vazio ou indisponível (bloqueio regional/removido). URL: {url}"
                )
                return False
            content_name = content[0]["name"]
            # Playlists ficam em <downloads>/Playlist/<nome> (como Album/EP/
            # Single já têm a sua pasta); artista/gravadora seguem na raiz.
            _dry = bool(getattr(self.settings, "dry_run", False))
            if url_type == "playlist":
                new_path = pasta_playlist(self.directory, content_name, self.settings)
            else:
                new_path = os.path.join(self.directory, sanitize_filename(content_name))
            if not _dry:
                new_path = create_and_return_dir(new_path)

            # --- --filter-label: descarta, já na listagem do artista, os
            # lançamentos de outras gravadoras (antes de buscar os metadados
            # completos). Itens sem dado de gravadora ficam e são conferidos
            # de novo no download. Roda antes do smart_discography, que então
            # escolhe a melhor versão entre os lançamentos da gravadora pedida.
            filter_label = getattr(
                getattr(self, "settings", None), "filter_label", None
            )
            if filter_label and url_type == "artist":
                total, matching = filter_chunks_by_label(
                    content, type_dict["iterable_key"], filter_label
                )
                ui.step(
                    f"Filtro de gravadora: {matching} de {total} "
                    f'lançamentos casam com "{filter_label}".'
                )

            # --- --since/--before: descarta já na listagem (artista,
            # gravadora e playlist) o que está fora do intervalo, antes
            # do smart_discography/blacklist. Item sem data fica e é
            # conferido de novo no download (download_release/track).
            _since = getattr(getattr(self, "settings", None), "since_date", None)
            _before = getattr(getattr(self, "settings", None), "before_date", None)
            if _since or _before:
                total, matching = filter_chunks_by_date(
                    content, type_dict["iterable_key"], _since, _before
                )
                ui.step(
                    f"Filtro de data: {matching} de {total} "
                    f"itens entre {_since or '...'} e {_before or '...'}."
                )

            if self.smart_discography and url_type == "artist":
                items = smart_discography_filter(
                    content,
                    save_space=True,
                    skip_extras=True,
                )
            else:
                items = []
                for chunk in content:
                    batch = chunk.get(type_dict["iterable_key"], {}).get("items", [])
                    items.extend(batch)

            if getattr(self, "_is_interactive_session", False) and url_type == "artist":
                options = [
                    "💿 Album",
                    "📀 EP",
                    "🎵 Single",
                    "🎤 Live",
                    "🗂️ Compilation",
                ]
                title_text = (
                    f"Encontrados {len(items)} lançamentos "
                    f"para {content_name}. Filtre por tipo:"
                )

                sel_res = await _tui_select(
                    title_text, options, is_multi=True, item_category="filter"
                )
                selected_types_raw = sel_res if sel_res else []

                if selected_types_raw:
                    self.allowed_release_types = [
                        opt[0].split(" ", 1)[1].lower() for opt in selected_types_raw
                    ]
                else:
                    self.allowed_release_types = []
                    items = []
            else:
                self.allowed_release_types = None

            logger.debug(f"Number of chunks: {len(content)}")
            if content:
                _first_items = (
                    content[0].get(type_dict["iterable_key"], {}).get("items", [])
                )
                logger.debug(f"Items in first chunk: {len(_first_items)}")
            if getattr(self, "allowed_release_types", None) is not None:
                ui.step(
                    f"Avaliando {len(items)} lançamento(s) "
                    "(tipos não desejados serão pulados)."
                )

            is_playlist = url_type == "playlist"
            if is_playlist:
                self.settings.pl_success = 0
                self.settings.pl_existing = 0
                self.settings.pl_skipped = 0
                self.settings.pl_failed = 0
                self.settings.pl_partial = 0
                self.settings.pl_itens = []
            resumable_ids = set()
            if (
                is_playlist
                and not _dry
                and not getattr(self.settings, "verify_after_download", False)
            ):
                resumable_ids = await postprocess.resumable_track_ids(new_path)

            original_folder_format = self.folder_format
            original_multi_disc_setting = getattr(
                self.settings, "multiple_disc_one_dir", False
            )
            if is_playlist and not getattr(self, "playlist_as_albums", False):
                self.folder_format = "."
                self.settings.multiple_disc_one_dir = True

            is_track_batch = type_dict["iterable_key"] == "tracks"
            batch_workers = max(1, int(getattr(self.settings, "max_workers", 1)))
            can_parallelize = (
                is_track_batch
                and batch_workers > 1
                and len(items) > 1
                and getattr(self, "delay", 0) <= 0
            )
            position_pool = (
                downloader._PositionPool(batch_workers) if can_parallelize else None
            )
            semaphore, pipeline_ctx = build_slots(
                batch_workers, self.settings, parallel=can_parallelize
            )
            pending_items = []
            outcomes: list[Any] = []

            mode_label = (
                f"Paralelo ({batch_workers} workers)"
                if can_parallelize
                else "Sequencial"
            )

            _playlist_started = time.monotonic()  # relogio do "Tempo total"
            if is_playlist and not getattr(self, "playlist_as_albums", False):
                # A pasta da playlist so ganharia evento depois da 1a faixa
                # pronta (com `faixas=1`). Anunciar aqui da o total correto
                # desde o inicio a quem acompanha o andamento (modo --atalho,
                # hooks e --events). Repetir depois nao reemite (1x por pasta).
                try:
                    if _dry:
                        raise RuntimeError("dry-run: sem evento")
                    events.lancamento_iniciado(
                        new_path, "playlist", content_name, "", str(item_id), len(items)
                    )
                except Exception as exc:  # nunca derruba o download
                    logger.debug("Aviso de playlist ao --events falhou: %s", exc)
            if is_playlist:
                from qobuz_dl.downloader import print_download_header
                from qobuz_dl.utils import format_duration

                p_name = content_name
                p_owner = (
                    content[0].get("owner", {}).get("name", "Unknown")
                    if content
                    else "Unknown"
                )
                p_count = str(len(items))
                dur_raw = content[0].get("duration", 0) if content else 0
                p_dur = format_duration(dur_raw) if dur_raw else "--:--"

                print_download_header(
                    "PLAYLIST",
                    [
                        ("Nome", p_name),
                        ("Criador", p_owner),
                        ("Faixas", p_count),
                        ("Duração", p_dur),
                        (
                            "Qualidade pedida",
                            downloader.quality_request_label(
                                getattr(self, "quality", None)
                            ),
                        ),
                        ("Modo", mode_label),
                        (
                            "Destino",
                            downloader.destination_label(new_path, self.directory),
                        ),
                    ],
                )

            try:
                for idx, item in enumerate(items, start=1):
                    if (
                        getattr(self, "allowed_release_types", None)
                        and url_type == "artist"
                    ):
                        try:
                            r_type = "unknown"

                            full_meta = None
                            if hasattr(self.client, "get_album_meta"):
                                full_meta = await self.client.get_album_meta(item["id"])
                            elif hasattr(self.client, "get_album"):
                                full_meta = await self.client.get_album(item["id"])

                            if full_meta:
                                r_type = (
                                    full_meta.get("release_type")
                                    or full_meta.get("product_type")
                                    or "unknown"
                                ).lower()

                            # Classificação unificada (ver _classify_release_type
                            # no topo do arquivo) -- mesma regra usada na tela
                            # de busca, pra não divergir entre os dois lugares.
                            r_type = _classify_release_type(
                                title=item.get("title", ""),
                                version=item.get("version", ""),
                                track_count=item.get("tracks_count"),
                                duration_seconds=item.get("duration"),
                                api_release_type=r_type,
                                item_type="album",
                            )

                            if (
                                self.allowed_release_types is not None
                                and r_type not in self.allowed_release_types
                            ):
                                continue

                        except Exception as e:
                            logger.debug(
                                f"Falha ao classificar tipo de lançamento do item "
                                f"{item.get('id')}: {e}"
                            )

                    if getattr(self, "blacklist_patterns", None):
                        base_title = item.get("title") or item.get("name") or ""
                        version_tag = item.get("version") or ""

                        display_name = (
                            f"{base_title} ({version_tag})"
                            if version_tag
                            else base_title
                        )
                        display_lower = display_name.lower()

                        is_blacklisted = False
                        for pattern in self.blacklist_patterns:
                            regex_pattern = rf"(?<!\w){re.escape(pattern)}(?!\w)"

                            if re.search(regex_pattern, display_lower):
                                is_blacklisted = True
                                break

                        if is_blacklisted:
                            ui.skip(f"Pulado (blacklist): {display_name}")
                            continue

                    if is_playlist and str(item.get("id", "")) in resumable_ids:
                        self.settings.pl_existing += 1
                        outcomes.append(True)
                        continue

                    if can_parallelize:
                        pending_items.append((idx, item))
                    else:
                        # Prefetch do próximo álbum/faixa durante este
                        # download: quando ele terminar, os metadados do
                        # próximo já chegaram.
                        if idx < len(items):
                            _proximo = items[idx]
                            if isinstance(_proximo, dict) and _proximo.get("id"):
                                (
                                    getattr(self, "_prefetch_meta", None)
                                    or (lambda *a, **k: None)
                                )(
                                    _proximo["id"],
                                    album=type_dict["iterable_key"] == "albums",
                                )
                        outcomes.append(
                            await self.download_from_id(
                                item["id"],
                                True
                                if type_dict["iterable_key"] == "albums"
                                else False,
                                new_path,
                                is_playlist=is_playlist,
                                playlist_index=idx,
                                playlist_total=len(items) if is_playlist else None,
                                suppress_header=is_playlist,
                                title=item.get("title"),
                            )
                        )

                if pending_items:

                    async def _bounded_track_download(
                        _worker_index: int, entry: Any
                    ) -> Any:
                        idx, item = entry
                        stagger_index = idx - 1
                        # Stagger ANTES da vaga: dormir segurando o semáforo
                        # bloqueava o lote inteiro atrás de quem só estava
                        # esperando. Os metadados da faixa são pré-buscados
                        # durante a espera (dedup em voo no cliente), então
                        # a vaga, quando chega, já começa baixando.
                        (
                            getattr(self, "_prefetch_meta", None)
                            or (lambda *a, **k: None)
                        )(item["id"], album=False)
                        if stagger_index < batch_workers:
                            await _espera_stagger(stagger_index * HEADER_STAGGER_DELAY)
                        async with semaphore:
                            return await run_in_pipeline(
                                pipeline_ctx,
                                lambda: self.download_from_id(
                                    item["id"],
                                    False,
                                    new_path,
                                    is_playlist=is_playlist,
                                    playlist_index=idx,
                                    playlist_total=(
                                        len(items) if is_playlist else None
                                    ),
                                    is_parallel=True,
                                    position_pool=position_pool,
                                    suppress_header=is_playlist,
                                    title=item.get("title"),
                                ),
                            )

                    bounded_results = await run_bounded(
                        pending_items,
                        _bounded_track_download,
                        limit=max(1, batch_workers),
                    )
                    bounded_results = await resolve_pending(bounded_results)
                    outcomes.extend(bounded_results)
                    for result in bounded_results:
                        if isinstance(result, Exception):
                            raise result
            finally:
                if is_playlist and not getattr(self, "playlist_as_albums", False):
                    self.folder_format = original_folder_format
                    self.settings.multiple_disc_one_dir = original_multi_disc_setting

            if url_type == "playlist" and not self.no_m3u_for_playlists and not _dry:
                # ✅ Removida a chamada duplicada que existia aqui (mesmo
                # `if` + make_m3u(new_path) repetido duas vezes seguidas).
                make_m3u(new_path)

            if is_playlist:
                succ = getattr(self.settings, "pl_success", 0)
                existing = getattr(self.settings, "pl_existing", 0)
                skip = getattr(self.settings, "pl_skipped", 0)
                fail = getattr(self.settings, "pl_failed", 0)
                partial = getattr(self.settings, "pl_partial", 0)

                # report.json da playlist ja foi sendo montado faixa a faixa
                # (postprocess.update_track_status, chamado de dentro de
                # downloader.download_track()). Aqui so falta fechar o
                # estado -- e so da pra fechar num arquivo unico quando a
                # playlist usa a pasta flat (playlist_as_albums=False); no
                # modo "como albuns" cada faixa cai na pasta do proprio
                # album e nao ha um report.json unico de playlist pra fechar.
                if not getattr(self, "playlist_as_albums", False) and not _dry:
                    await postprocess.finalize_report(
                        new_path, completo=(fail == 0 and partial == 0)
                    )

                ui.summary_downloads(
                    "DA PLAYLIST",
                    content_name,
                    succ,
                    len(items),
                    existing=existing,
                    skipped=skip,
                    failed=fail,
                    partial=partial,
                    pares=(
                        [("Parciais (por completar)", str(partial), "warn")]
                        if partial
                        else []
                    ),
                    **downloader.dados_resumo(getattr(self.settings, "pl_itens", [])),
                    elapsed=time.monotonic() - _playlist_started,
                )
                downloader.emit_progress_json(
                    self.settings,
                    "resumo",
                    tipo="playlist",
                    titulo=content_name,
                    baixadas=succ,
                    total=len(items),
                    ja_existentes=existing,
                    falhas=fail,
                    parciais=partial,
                    incompleto=bool(partial or fail),
                    parcial=bool(partial),
                    tempo_s=round(time.monotonic() - _playlist_started, 3),
                )

            return bool(outcomes) and all(outcome is True for outcome in outcomes)

        else:
            return await self.download_from_id(item_id, type_dict["album"])

    def mark_url_done_in_file(self, txt_file: str | None, url_to_mark: str) -> None:
        """Quando o download veio de um arquivo .txt de URLs (qobuz-dl dl
        lista.txt), marca a linha correspondente com "[DONE]" depois que
        aquela URL termina de baixar -- assim, se o processo for
        interrompido e rodado de novo, as linhas concluídas são ignoradas
        por download_from_txt_file()."""
        if not txt_file or not os.path.isfile(txt_file):
            return
        try:
            with open(txt_file, encoding="utf-8") as f:
                lines = f.readlines()

            with open(txt_file, "w", encoding="utf-8") as f:
                for line in lines:
                    if line.strip() == url_to_mark.strip():
                        f.write(f"{line.rstrip()} [DONE]\n")
                    else:
                        f.write(line)
        except Exception as e:
            ui.error(
                f"Não foi possível atualizar o arquivo de texto ({type(e).__name__})."
            )

    async def download_list_of_urls(
        self, urls: list[str], txt_file: str | None = None
    ) -> Any:
        """Ponto de entrada do comando `dl`: recebe uma lista de URLs (ou
        de caminhos de arquivo .txt, que caem em download_from_txt_file).

        Otimização importante: separa as URLs de FAIXA AVULSA (track_urls)
        das demais (other_urls -- álbuns/artistas/playlists/arquivos), porque
        só as faixas avulsas conseguem ser baixadas em paralelo direto aqui
        (ver o bloco `if track_urls:` mais abaixo, mesmo padrão de semáforo
        descrito no cabeçalho do arquivo). Álbuns/playlists/artistas mantêm
        seu próprio paralelismo interno dentro de handle_url()."""
        if not urls or not isinstance(urls, list):
            ui.warn("Nada para baixar.")
            return

        batch_workers = max(1, int(getattr(self.settings, "max_workers", 1)))
        parallel_allowed = batch_workers > 1 and getattr(self, "delay", 0) <= 0

        track_urls = []
        other_urls = []

        for i, url in enumerate(urls):
            probe_url = url.replace("open.qobuz.com", "play.qobuz.com")
            if os.path.isfile(probe_url):
                other_urls.append((i, url))
                continue
            try:
                url_type, item_id = get_url_info(probe_url)
            except (KeyError, IndexError, AttributeError):
                other_urls.append((i, url))
                continue

            if url_type == "track":
                track_urls.append((i, url, item_id))
            else:
                other_urls.append((i, url))

        total_track_urls = len(track_urls)

        use_parallel = parallel_allowed and total_track_urls > 1
        if not use_parallel and track_urls:
            other_urls.extend([(i, u) for i, u, _ in track_urls])
            other_urls.sort(key=lambda pair: pair[0])
            track_urls = []

        mode_label = (
            f"Paralelo ({batch_workers} workers)" if use_parallel else "Sequencial"
        )

        _batch_started = time.monotonic()  # relogio do "Tempo total"
        if total_track_urls > 1:
            from qobuz_dl.downloader import print_download_header

            print_download_header(
                "LOTE DE FAIXAS",
                [
                    ("Total de Faixas", str(total_track_urls)),
                    (
                        "Qualidade pedida",
                        downloader.quality_request_label(
                            getattr(self, "quality", None)
                        ),
                    ),
                    ("Modo", mode_label),
                    (
                        "Destino",
                        downloader.destination_label(getattr(self, "directory", None)),
                    ),
                ],
            )
            self.settings.pl_success = 0
            self.settings.pl_existing = 0
            self.settings.pl_skipped = 0
            self.settings.pl_failed = 0
            self.settings.pl_partial = 0
            self.settings.pl_itens = []

        if track_urls:
            position_pool = downloader._PositionPool(batch_workers)
            semaphore, pipeline_ctx = build_slots(
                batch_workers, self.settings, parallel=True
            )
            resumable_ids = set()
            music_directory = getattr(self, "directory", None)
            if (
                txt_file
                and music_directory
                and not getattr(self.settings, "dry_run", False)
                and not getattr(self.settings, "verify_after_download", False)
            ):
                resumable_ids = await postprocess.resumable_track_ids(music_directory)

            pending_track_urls = []
            for stagger_index, (_url_index, original_url, item_id) in enumerate(
                track_urls
            ):
                if str(item_id) in resumable_ids:
                    self.mark_url_done_in_file(txt_file, original_url)
                    self.settings.pl_existing += 1
                else:
                    pending_track_urls.append((stagger_index, original_url, item_id))

            async def _bounded_track_url(_worker_index: int, entry: Any) -> Any:
                stagger_index, original_url, item_id = entry
                # Stagger antes da vaga + prefetch de metadados na espera
                # (ver nota no lote de playlist).
                (getattr(self, "_prefetch_meta", None) or (lambda *a, **k: None))(
                    item_id, album=False
                )
                if stagger_index < batch_workers:
                    await _espera_stagger(stagger_index * HEADER_STAGGER_DELAY)
                async with semaphore:

                    async def _baixar() -> Any:
                        success = await self.download_from_id(
                            item_id,
                            False,
                            is_parallel=True,
                            position_pool=position_pool,
                            suppress_header=(total_track_urls > 1),
                            is_playlist=(total_track_urls > 1),
                            suppress_track_summary=True,
                        )
                        if success and not getattr(self.settings, "dry_run", False):
                            self.mark_url_done_in_file(txt_file, original_url)
                        return success

                    return await run_in_pipeline(pipeline_ctx, _baixar)

            download_results = await run_bounded(
                pending_track_urls,
                _bounded_track_url,
                limit=max(1, batch_workers),
            )
            download_results = await resolve_pending(download_results)
            for result in download_results:
                if isinstance(result, Exception):
                    raise result

            # Fecha os relatórios das pastas do lote: sem finalize as
            # atualizações ficam só no diário do núcleo 0.10 e o
            # .report.json não reflete o lote concluído.
            if not getattr(self.settings, "dry_run", False):
                _pastas: dict[str, bool] = {}
                _album_da_pasta: dict[str, str] = {}
                _albuns_com_falha: set[str] = set()
                for _item in getattr(self.settings, "pl_itens", []) or []:
                    if not isinstance(_item, dict):
                        continue
                    _album_id = str(_item.get("album_id") or "")
                    if _item.get("status") != "ok" and _album_id:
                        # Faixa pulada antes da pasta (amostra): o
                        # álbum dela não fecha completo.
                        _albuns_com_falha.add(_album_id)
                    _pasta = _item.get("pasta")
                    if _pasta:
                        _pastas[_pasta] = _pastas.get(_pasta, True) and (
                            _item.get("status") == "ok"
                        )
                        if _album_id:
                            _album_da_pasta[_pasta] = _album_id
                for _pasta in _pastas:
                    if _album_da_pasta.get(_pasta) in _albuns_com_falha:
                        _pastas[_pasta] = False
                for _pasta, _completo in _pastas.items():
                    await postprocess.finalize_report(_pasta, completo=_completo)

            if total_track_urls > 1:
                succ = getattr(self.settings, "pl_success", 0)
                skip = getattr(self.settings, "pl_skipped", 0)
                fail = getattr(self.settings, "pl_failed", 0)
                partial = getattr(self.settings, "pl_partial", 0)

                # Subtítulo do lote: artista principal só quando o
                # lote inteiro é dele (vários artistas não inventa).
                _artistas_lote = {
                    str(_item.get("artista") or "").strip()
                    for _item in getattr(self.settings, "pl_itens", []) or []
                    if isinstance(_item, dict)
                    and str(_item.get("artista") or "").strip()
                }
                _subtitulo_lote = (
                    downloader.subtitulo_resumo(_artistas_lote.pop(), "")
                    if len(_artistas_lote) == 1
                    else ""
                )
                ui.summary_downloads(
                    "DO LOTE DE FAIXAS",
                    _subtitulo_lote,
                    succ,
                    total_track_urls,
                    existing=getattr(self.settings, "pl_existing", 0),
                    skipped=skip,
                    failed=fail,
                    partial=partial,
                    pares=(
                        [("Parciais (por completar)", str(partial), "warn")]
                        if partial
                        else []
                    ),
                    **downloader.dados_resumo(getattr(self.settings, "pl_itens", [])),
                    elapsed=time.monotonic() - _batch_started,
                )
                downloader.emit_progress_json(
                    self.settings,
                    "resumo",
                    tipo="lote",
                    titulo="",
                    baixadas=succ,
                    total=total_track_urls,
                    ja_existentes=getattr(self.settings, "pl_existing", 0),
                    falhas=fail,
                    parciais=partial,
                    incompleto=bool(partial or fail),
                    parcial=bool(partial),
                    tempo_s=round(time.monotonic() - _batch_started, 3),
                )

        for _, url in other_urls:
            original_url = url
            url = url.replace("open.qobuz.com", "play.qobuz.com")

            if os.path.isfile(url):
                await self.download_from_txt_file(url)
            else:
                success = await self.handle_url(url)
                if success and not getattr(self.settings, "dry_run", False):
                    self.mark_url_done_in_file(txt_file, original_url)

    async def download_from_txt_file(self, txt_file: str) -> Any:
        """Lê um arquivo .txt de URLs (uma por linha), ignora linhas vazias,
        comentários (#) e URLs já marcadas com [DONE] por
        mark_url_done_in_file(), valida cada URL com get_url_info() e
        repassa a lista limpa pra download_list_of_urls()."""
        try:
            valid_urls = []

            def _ler_linhas() -> list:
                # Leitura fora do laço: arquivo de URLs pode ser
                # grande/rede lenta e o laço tem linha viva/rede.
                with open(txt_file, encoding="utf-8") as txt:
                    return list(txt)

            for line in await asyncio.to_thread(_ler_linhas):
                line = line.strip()
                if not line or line.startswith("#") or "[DONE]" in line:
                    continue

                try:
                    get_url_info(line)
                    valid_urls.append(line)
                except (KeyError, IndexError, AttributeError):
                    logger.debug(f"Skipping invalid URL line: {line}")

        except Exception as e:
            ui.error(f"Arquivo de texto inválido ({type(e).__name__}).")
            return

        if not valid_urls:
            ui.warn(f"Nenhuma URL nova e válida no arquivo: {txt_file}")
            return

        ui.step(f"Baixando {len(valid_urls)} URL(s) do arquivo: {txt_file}")
        await self.download_list_of_urls(valid_urls, txt_file=txt_file)

    async def lucky_mode(self, query: str, download: bool = True) -> Any:
        """Comando `lucky`: busca `query` do tipo self.lucky_type
        (album/track/artist/playlist) e baixa os primeiros
        self.lucky_limit resultados, sem passar por nenhuma seleção manual."""
        if len(query) < 3:
            ui.error("Busca muito curta ou inválida (mínimo de 3 caracteres).")
            return

        tipos = {
            "album": "álbuns",
            "track": "faixas",
            "artist": "artistas",
            "playlist": "playlists",
        }
        ap = ui.apresentacao()
        ap.emitir(
            ap.painel(
                "BUSCA DIRETA (LUCKY)",
                pares=[
                    ui.Par("Busca", query),
                    ui.Par("Tipo", tipos.get(self.lucky_type, self.lucky_type)),
                    ui.Par(
                        "Resultados",
                        f"baixar os {self.lucky_limit} primeiros",
                    ),
                ],
            )
        )
        results = await self.search_by_type(
            query, self.lucky_type, self.lucky_limit, True
        )

        if download:
            await self.download_list_of_urls(results)

        return results

    def _extract_rich_metadata(
        self,
        i: dict[str, Any],
        item_type: str,
        mode_dict: Any,
        fav_subtype: str | None = None,
        ref_artist: Any = None,
        show_role: bool = False,
    ) -> dict[str, Any]:
        """Converte o JSON bruto da API do Qobuz (item `i`) num dict
        "meta" enxuto e pronto pra exibir na TUI (ver get_list_text em
        _tui_select). Aqui mora a HEURÍSTICA que classifica um álbum como
        Album/EP/Single/Compilation/Live quando o campo release_type da
        API vem "unknown" ou ausente -- baseada em número de faixas
        (t_count), duração total e palavras-chave no título/versão
        (ex. "live", "best of", " ep"). Se os lançamentos estiverem sendo
        classificados errado na tela de busca, é AQUI que se ajusta essa
        lógica (e o bloco irmão dela dentro de handle_url(), que faz uma
        classificação parecida pro filtro de artista)."""
        meta_data = {}
        duration = int(i.get("duration") or 0)
        fmt_duration = format_duration(duration) if duration else "--:--"

        if mode_dict.get("requires_extra") or item_type in ["album", "track"]:
            # A coluna ARTISTA deve refletir o contexto do item:
            # faixas usam o performer da gravação; álbuns usam o artista
            # creditado no próprio álbum. Não misturar os dois campos,
            # especialmente em coletâneas (Various Artists).
            artist_data = i.get("artist")
            performer_data = i.get("performer")
            artist_name = (
                artist_data.get("name")
                if isinstance(artist_data, dict)
                else artist_data
            )
            performer_name = (
                performer_data.get("name")
                if isinstance(performer_data, dict)
                else performer_data
            )
            artist = (
                (performer_name or artist_name or "Unknown")
                if item_type == "track"
                else (artist_name or performer_name or "Unknown")
            )
            title = i.get("title") or i.get("name") or "Unknown"
            if i.get("version"):
                title = f"{title} ({i.get('version')})"
            # Saída nova é sempre 🅴 como último token (nunca [E]):
            # [E]/🅴 legado da API é deduplicado/movido p/ o fim se
            # explícito e removido se limpo.
            title = titulo_com_marcador(title, bool(i.get("parental_warning")))

            year = str(
                i.get("release_date_original") or i.get("release_date") or "    "
            )[:4]
            t_count = int(i.get("tracks_count") or 0)

            gnr = (
                i.get("genre", {}).get("name", "")
                if isinstance(i.get("genre"), dict)
                else i.get("genre", "")
            )
            lbl = (
                i.get("label", {}).get("name", "")
                if isinstance(i.get("label"), dict)
                else i.get("label", "")
            )

            raw_type = (
                i.get("release_type") or i.get("product_type") or "unknown"
            ).lower()

            if raw_type == "unknown" and isinstance(i.get("album"), dict):
                raw_type = (
                    i["album"].get("release_type")
                    or i["album"].get("product_type")
                    or "unknown"
                ).lower()

            # Classificação unificada (ver _classify_release_type no topo
            # do arquivo) -- mesma regra usada no filtro de artista em
            # handle_url(), pra não divergir entre os dois lugares.
            raw_type = _classify_release_type(
                title=i.get("title") or i.get("name"),
                version=i.get("version"),
                track_count=i.get("tracks_count"),
                duration_seconds=i.get("duration"),
                api_release_type=raw_type,
                item_type=item_type,
            )

            rel_type = "EP" if raw_type.lower() == "ep" else raw_type.title()

            # Máximo do catálogo, sem default inventado: sem o dado,
            # só o que se sabe (hi-res ou qualidade desconhecida).
            _bits_max = i.get("maximum_bit_depth")
            _taxa_max = i.get("maximum_sampling_rate")
            if _bits_max and _taxa_max:
                quality = f"{_bits_max}b/{_taxa_max}kHz"
            elif i.get("hires_streamable"):
                quality = "hi-res"
            else:
                quality = "qualidade desconhecida"

            album_name = (
                i.get("album", {}).get("title", "Unknown Album")
                if isinstance(i.get("album"), dict)
                else "Unknown Album"
            )

            meta_data = {
                "artist": artist,
                "title": title,
                "album": album_name,
                "type": rel_type,
                "year": year,
                "quality": quality,
                "duration": fmt_duration,
                "tracks_count": t_count,
                "genre": gnr,
                "label": lbl,
                "id": i.get("id"),
            }
            # Faixas: a coluna "TIPO" era sempre "Track" (inútil). Troca por
            # a FUNÇÃO do artista pesquisado na faixa (Principal, Feat.,
            # Compositor...). `type` continua no meta (filtros/estilos).
            # Sem artista de referência (favoritos) fica "—".
            if item_type == "track" or fav_subtype == "tracks" or show_role:
                role, role_full = funcao_do_artista(i, ref_artist)
                meta_data["role"] = role
                meta_data["role_full"] = role_full
                meta_data["show_role"] = bool(show_role and ref_artist)
        else:
            name = i.get("name", "Unknown")
            count = (
                i.get("albums_count")
                if "albums_count" in i
                else i.get("tracks_count", 0)
            )

            if item_type == "playlist" or fav_subtype in (
                "playlists",
                "user_playlists",
            ):
                owner_data = i.get("owner")
                owner = (
                    owner_data.get("name") or owner_data.get("username")
                    if isinstance(owner_data, dict)
                    else owner_data
                ) or "Unknown"
                # A API pode entregar o título como `title` (playlist/get)
                # ou `name` (algumas respostas de listagem).
                playlist_name = (
                    i.get("name") or i.get("title") or i.get("description") or ""
                )
                playlist_count = (
                    i.get("tracks_count") or i.get("tracks", {}).get("total", 0)
                    if isinstance(i.get("tracks"), dict)
                    else i.get("tracks_count", 0)
                )
                meta_data = {
                    "name": playlist_name,
                    "owner": owner,
                    "count": playlist_count,
                    "duration": fmt_duration,
                    "id": i.get("id"),
                }
            else:
                meta_data = {"name": name, "count": count, "id": i.get("id")}
        return meta_data

    async def search_by_type(
        self,
        query: str | None,
        item_type: str,
        limit: int = 10,
        lucky: bool = False,
        fav_subtype: str | None = None,
        sub_filter: list[str] | None = None,
    ) -> Any:
        """Busca genérica na API do Qobuz, usada tanto pelo modo interativo
        quanto pelo `lucky`. `possibles` mapeia cada item_type pro método
        certo do client (search_albums/search_artists/etc.).

        Caso especial `item_type == "favorites"` com `fav_subtype ==
        "playlists"`: delega ao cliente da API, que encapsula o endpoint
        assinado e seu fallback por IDs. O controlador interativo só transforma
        a resposta em opções de menu.

        Retorna: lista de {"meta": ..., "url": ...} (ou lista de URLs puras
        se lucky=True, usado direto por download_list_of_urls)."""
        limit = int(limit)

        if item_type != "favorites" and (not query or len(query) < 2):
            ui.error("A pesquisa deve ter pelo menos 2 caracteres.")
            return []

        possibles = {
            "album": {
                "func": self.client.search_albums,
                "album": True,
                "key": "albums",
                "requires_extra": True,
            },
            "artist": {
                "func": self.client.search_artists,
                "album": True,
                "key": "artists",
                "requires_extra": False,
            },
            "track": {
                "func": self.client.search_tracks,
                "album": False,
                "key": "tracks",
                "requires_extra": True,
            },
            "playlist": {
                "func": self.client.search_playlists,
                "album": False,
                "key": "playlists",
                "requires_extra": False,
            },
            "favorites": {
                "func": self.client.get_favorites,
                "album": True,
                "key": "favorites",
                "requires_extra": True,
            },
        }

        try:
            mode_dict = possibles[item_type]

            fetch_limit = min(limit * 3, 50) if sub_filter else limit

            if item_type == "favorites":
                if fav_subtype in ("playlists", "user_playlists"):
                    # Qobuz separa playlists próprias (owner) das seguidas/
                    # favoritadas (subscriber) no mesmo endpoint.
                    playlist_type = (
                        "subscriber" if fav_subtype == "playlists" else "owner"
                    )
                    if hasattr(self.client, "get_all_user_playlists"):
                        iterable, _ = await self.client.get_all_user_playlists(
                            playlist_type=playlist_type,
                            page_size=min(max(fetch_limit, 1), 50),
                        )
                    else:
                        results = await self.client.get_user_playlists(
                            limit=fetch_limit, playlist_type=playlist_type
                        )
                        iterable = (
                            results.get("playlists", {}).get("items", [])
                            if isinstance(results, dict)
                            else []
                        )
                    mode_dict["requires_extra"] = False
                else:
                    if hasattr(self.client, "get_all_favorites"):
                        iterable, _ = await self.client.get_all_favorites(
                            fav_type=fav_subtype,
                            page_size=min(max(fetch_limit, 1), 50),
                        )
                    else:
                        results = await mode_dict["func"](
                            fav_type=fav_subtype, limit=fetch_limit
                        )
                        iterable = (
                            results.get(fav_subtype, {}).get("items", [])
                            if isinstance(results, dict)
                            else []
                        )
                    mode_dict["requires_extra"] = fav_subtype in ("albums", "tracks")
            else:
                results = await mode_dict["func"](query, limit=fetch_limit)
                iterable = (
                    results.get(mode_dict["key"], {}).get("items", [])
                    if isinstance(results, dict)
                    else []
                )

            # --sort-date: mais novos primeiro (só álbuns/faixas, inclusive nos favoritos)
            if getattr(
                getattr(self, "settings", None), "interactive_sort_date", False
            ) and (
                item_type in ("album", "track")
                or (item_type == "favorites" and fav_subtype in ("albums", "tracks"))
            ):
                iterable = sort_by_release_date(iterable)

            item_list = []

            for i in iterable:
                if not isinstance(i, dict):
                    continue
                ref_artist = (
                    query
                    if item_type == "track"
                    or (item_type == "album" and sub_filter == ["single"])
                    else None
                )
                extract_kwargs: dict[str, Any] = {}
                if ref_artist is not None:
                    extract_kwargs["ref_artist"] = ref_artist
                if item_type == "album" and sub_filter == ["single"]:
                    extract_kwargs["show_role"] = True
                metadata_item_type: str = item_type
                try:
                    metadata_item_type = (
                        {
                            "albums": "album",
                            "tracks": "track",
                            "artists": "artist",
                            "playlists": "playlist",
                            "user_playlists": "playlist",
                        }.get(fav_subtype or "", item_type)
                        if item_type == "favorites"
                        else item_type
                    )
                    meta_data = self._extract_rich_metadata(
                        i,
                        metadata_item_type,
                        mode_dict,
                        fav_subtype,
                        **extract_kwargs,
                    )
                except TypeError as exc:
                    if (
                        "unexpected keyword argument" not in str(exc)
                        or "show_role" not in extract_kwargs
                    ):
                        raise
                    # O parâmetro novo é opcional; não deve quebrar quem
                    # fornece um extrator compatível com a versão anterior.
                    extract_kwargs.pop("show_role")
                    meta_data = self._extract_rich_metadata(
                        i,
                        metadata_item_type,
                        mode_dict,
                        fav_subtype,
                        **extract_kwargs,
                    )

                if sub_filter:
                    typ_lower = meta_data.get("type", "").lower()
                    if typ_lower not in sub_filter:
                        continue

                url_category = (
                    "playlist"
                    if item_type == "favorites"
                    and fav_subtype in ("playlists", "user_playlists")
                    else fav_subtype[:-1]
                    if item_type == "favorites" and fav_subtype
                    else item_type
                )
                url = f"{WEB_URL}{url_category}/{i.get('id', '')}"

                item_list.append({"meta": meta_data, "url": url} if not lucky else url)

                if not lucky and len(item_list) >= limit:
                    break

            return item_list

        except Exception as e:
            ui.error(f"Erro na busca ({type(e).__name__}).")
            return []

    async def interactive(self, download: bool = True) -> Any:
        """Modo interativo completo (comando `interactive`/`i`/`fun`, ou
        padrão quando nenhum subcomando é passado). Fluxo geral:
        1. Pergunta o QUE buscar (faixas/álbuns/singles/artistas/
           playlists/favoritos) via _tui_select.
        2. Em loop: pede o termo de busca (ou lista favoritos direto),
           mostra os resultados na TUI, deixa selecionar 1+ itens.
           - Se for artista: abre um submenu de ações (ver álbuns/EPs,
             singles, top tracks, ou discografia inteira).
        3. Acumula tudo em `final_url_list` e pergunta se quer buscar mais.
        4. No final, pergunta a qualidade máxima e chama
           download_list_of_urls() com tudo que foi selecionado.

        `self._is_interactive_session = True` é usado por handle_url()
        para saber se deve oferecer o filtro extra de tipo de lançamento
        ao explorar um artista por URL (mesmo fora deste método)."""
        self._is_interactive_session = True

        qualities = [
            {"q_string": "320", "q": 5},
            {"q_string": "Lossless", "q": 6},
            {"q_string": "Hi-res <= 96 kHz", "q": 7},
            {"q_string": "Hi-Res > 96 kHz", "q": 27},
        ]

        try:
            item_types = [
                "🎵 Tracks",
                "💿 Albums",
                "📀 Singles",
                "💽 EPs",
                "🎤 Artists",
                "📋 Playlists",
                "⭐ Favorites",
            ]

            async def _select_main_type() -> Any:
                """Abre o menu inicial e traduz a opção para a API."""
                while True:
                    scelta_res = await _tui_select(
                        "O que você deseja buscar?",
                        item_types,
                        is_multi=False,
                        item_category="filter",
                    )
                    if not scelta_res:
                        return None

                    scelta_raw_visual, _ = scelta_res
                    if scelta_raw_visual == _NAV_HOME:
                        return None
                    if scelta_raw_visual == _NAV_NEW_SEARCH:
                        continue
                    break

                raw = scelta_raw_visual.split(" ", 1)[1]
                if raw == "Favorites":
                    return "favorites", None
                if raw == "EPs":
                    return "album", ["ep"]
                if raw == "Singles":
                    return "album", ["single"]
                if raw == "Albums":
                    return "album", ["album", "compilation", "live"]
                return raw[:-1].lower(), None

            selected = await _select_main_type()
            if selected is None:
                return
            selected_type, sub_filter = selected
            scelta_raw = selected_type

            final_url_list = []
            queue_labels: dict[str, str] = {}

            def _item_label(item: Any, fallback: str = "") -> str:
                meta = item.get("meta", {}) if isinstance(item, dict) else {}
                title = meta.get("title") or meta.get("name") or fallback
                artist = meta.get("artist") or meta.get("owner")
                return f"{artist} — {title}" if artist and title else str(title)

            def _selection_navigation(selection: Any) -> tuple[Any, Any]:
                """Separa uma ação de navegação dos itens realmente escolhidos."""
                entries = selection if isinstance(selection, list) else [selection]
                cleaned = []
                action = None
                for entry in entries:
                    value = entry[0] if isinstance(entry, tuple) else entry
                    if value == _NAV_HOME or (
                        isinstance(value, str) and "Menu inicial" in value
                    ):
                        action = "home"
                    elif value == _NAV_ARTIST:
                        action = action or "artist"
                    elif value == _NAV_NEW_SEARCH or (
                        isinstance(value, str) and "Nova pesquisa" in value
                    ):
                        action = action or "new"
                    else:
                        cleaned.append(entry)
                return action, cleaned

            def _add_url(url: str, label: str = "") -> None:
                """Adiciona uma URL uma única vez à fila interativa."""
                if url and url not in final_url_list:
                    final_url_list.append(url)
                if url and label:
                    queue_labels.setdefault(url, label)

            async def _review_queue() -> Any:
                """Permite remover itens selecionados antes do download."""
                if not final_url_list:
                    return
                labels = [
                    f"{index + 1:02d}. {queue_labels.get(url) or url.rsplit('/', 1)[-1]}"
                    for index, url in enumerate(final_url_list)
                ]
                selected = await _tui_select(
                    "Selecione os itens que deseja remover",
                    labels,
                    is_multi=True,
                    item_category="filter",
                )
                if not selected:
                    return
                navigation_action, selected = _selection_navigation(selected)
                if navigation_action:
                    return navigation_action
                remove_indices = {index for _, index in selected}
                final_url_list[:] = [
                    url
                    for index, url in enumerate(final_url_list)
                    if index not in remove_indices
                ]

            async def _confirm_large_discography(
                artist_name: str, added_count: int
            ) -> bool:
                """Evita adicionar uma discografia extensa sem confirmação."""
                if added_count <= 20:
                    return True
                ui.step(
                    f"Discografia de {artist_name}: {added_count} álbuns encontrados."
                )
                result = await _tui_select(
                    "Adicionar toda essa discografia à fila?",
                    ["✅ Adicionar à fila", "❌ Cancelar"],
                    is_multi=False,
                    item_category="filter",
                )
                return bool(result and "Adicionar" in result[0])

            session: PromptSession[str] = PromptSession()

            while True:
                if selected_type is None:
                    selected = await _select_main_type()
                    if selected is None:
                        break
                    selected_type, sub_filter = selected
                    scelta_raw = selected_type

                selected_fav = None
                if selected_type == "favorites":
                    fav_types = [
                        "🎵 Tracks",
                        "💿 Albums",
                        "📀 Singles",
                        "💽 EPs",
                        "🎤 Artists",
                        "📋 Playlists favoritadas",
                        "🧑‍💻 Minhas playlists (criadas)",
                        "🏠 Menu inicial",
                    ]
                    fav_res = await _tui_select(
                        "Quais favoritos deseja explorar?",
                        fav_types,
                        is_multi=False,
                        item_category="filter",
                    )
                    if not fav_res:
                        selected_type = None
                        sub_filter = None
                        continue

                    selected_fav_visual, _ = fav_res
                    if selected_fav_visual == _NAV_HOME:
                        selected_type = None
                        sub_filter = None
                        continue
                    if selected_fav_visual == _NAV_NEW_SEARCH:
                        continue
                    selected_fav_raw = selected_fav_visual.split(" ", 1)[1]

                    if selected_fav_raw in ("Voltar", "Menu inicial"):
                        selected_type = None
                        sub_filter = None
                        continue

                    favorite_subtype: str

                    if selected_fav_raw == "Minhas playlists (criadas)":
                        favorite_subtype = "user_playlists"
                        sub_filter = None
                        display_name = "Minhas playlists (criadas)"
                    elif selected_fav_raw == "Playlists favoritadas":
                        favorite_subtype = "playlists"
                        sub_filter = None
                        display_name = "Playlists favoritadas"
                    elif selected_fav_raw == "EPs":
                        favorite_subtype = "albums"
                        sub_filter = ["ep"]
                        display_name = "EPs"
                    elif selected_fav_raw == "Singles":
                        favorite_subtype = "albums"
                        sub_filter = ["single"]
                        display_name = "Singles"
                    elif selected_fav_raw == "Albums":
                        favorite_subtype = "albums"
                        sub_filter = ["album", "compilation", "live"]
                        display_name = "Albums"
                    else:
                        favorite_subtype = selected_fav_raw.lower()
                        sub_filter = None
                        display_name = selected_fav_raw

                    selected_fav = favorite_subtype

                    ui.step(f"Buscando seus favoritos ({display_name})...")
                    options = await self.search_by_type(
                        None,
                        selected_type,
                        limit=self.interactive_limit,
                        fav_subtype=favorite_subtype,
                        sub_filter=sub_filter,
                    )
                    query_title = f"Meus Favoritos ({display_name})"
                    display_cat = (
                        "playlist"
                        if favorite_subtype in ("playlists", "user_playlists")
                        else favorite_subtype[:-1]
                    )
                else:
                    sys.stdout.write(ANSI_CLEAR_SCREEN)
                    sys.stdout.flush()

                    async def _classic_prompt() -> Any:
                        """Prompt simples de antes (usado se a caixa falhar)."""
                        cols = min(ui.raw_width(), 80)
                        bar = "━" * cols
                        ui.emit("")
                        ui.emit(ui.colorir_rotulo("NOVA PESQUISA"))
                        ui.emit("")
                        prompt_message = FormattedText(
                            [
                                ("class:prompt_text", " O que você deseja ouvir? "),
                                ("class:prompt_hint", "[Ctrl + C para cancelar]\n"),
                                ("class:prompt_cursor", " ❯ "),
                            ]
                        )
                        return await session.prompt_async(
                            prompt_message, style=prompt_style
                        )

                    try:
                        query = await _ask_search_query(scelta_raw, _classic_prompt)
                    except (EOFError, KeyboardInterrupt):
                        break

                    if not query.strip():
                        continue

                    # Atalhos textuais são úteis quando o teclado móvel não
                    # oferece uma tecla Esc acessível durante a pesquisa.
                    comando_busca = query.strip().casefold()
                    if comando_busca in {"/menu", ":menu", "menu inicial"}:
                        selected_type = None
                        sub_filter = None
                        continue
                    if comando_busca in {"/novo", ":novo", "nova pesquisa"}:
                        continue

                    ui.step(f"Pesquisando por '{query}'...")
                    options = await self.search_by_type(
                        query,
                        selected_type,
                        self.interactive_limit,
                        sub_filter=sub_filter,
                    )
                    query_title = query.title()
                    display_cat = selected_type

                if not options:
                    if selected_type == "favorites" and selected_fav in (
                        "playlists",
                        "user_playlists",
                    ):
                        empty_label = (
                            "playlists favoritadas"
                            if selected_fav == "playlists"
                            else "playlists criadas por você"
                        )
                        empty_message = f"Não existem {empty_label} para exibir."
                    else:
                        empty_message = (
                            "Nenhum resultado válido encontrado ou erro na busca."
                        )
                    ui.warn(empty_message)
                    retry_label = (
                        "🔄 Atualizar lista"
                        if selected_type == "favorites"
                        else "🔎 Nova pesquisa"
                    )
                    empty_action = await _tui_select(
                        empty_message,
                        [retry_label, "🏠 Menu inicial"],
                        is_multi=False,
                        item_category="filter",
                    )
                    if not empty_action or empty_action[0] in (
                        _NAV_HOME,
                        "🏠 Menu inicial",
                    ):
                        selected_type = None
                        sub_filter = None
                        selected_fav = None
                    continue

                title = _search_results_title(query_title, display_cat, sub_filter)

                selected_items = await _tui_select(
                    title,
                    options,
                    is_multi=(display_cat != "artist"),
                    item_category=display_cat,
                )

                if selected_items:
                    navigation_action, selected_items = _selection_navigation(
                        selected_items
                    )
                    if navigation_action == "home":
                        selected_type = None
                        sub_filter = None
                        continue
                    if navigation_action == "new":
                        continue
                    if not selected_items:
                        continue
                    if display_cat == "artist":
                        selected_items = [selected_items[0]]

                    if len(selected_items) > 0:
                        if display_cat == "artist":
                            action_res = await _tui_select(
                                "O que você deseja explorar deste artista?",
                                [
                                    "💿 Explorar Álbuns e EPs",
                                    "📀 Explorar Singles",
                                    "🔥 Explorar Top Tracks",
                                    "📥 Baixar Toda a Discografia",
                                    "↩ Voltar aos resultados de artistas",
                                    "🏠 Menu inicial",
                                ],
                                is_multi=False,
                                item_category="filter",
                            )

                            if not action_res:
                                continue
                            action, _ = action_res

                            if action == _NAV_HOME:
                                selected_type = None
                                sub_filter = None
                                continue
                            if action == _NAV_NEW_SEARCH:
                                continue
                            if action == _NAV_ARTIST:
                                continue
                            if "Voltar aos resultados" in action:
                                continue
                            if "Menu inicial" in action:
                                selected_type = None
                                sub_filter = None
                                continue

                            navigation_action = None
                            for item in selected_items:
                                art_id = item[0]["meta"]["id"]
                                art_name = item[0]["meta"]["name"]

                                if "Top Tracks" in action:
                                    ui.step(
                                        f"Buscando faixas populares de {art_name}..."
                                    )
                                    # get_artist_meta() pagina álbuns; para faixas,
                                    # usar explicitamente artist/get com extra=tracks.
                                    top_tracks = await self.client.get_artist_tracks(
                                        art_id, limit=20
                                    )

                                    if not top_tracks:
                                        ui.warn(
                                            f"Nenhuma faixa encontrada para {art_name}."
                                        )
                                        continue

                                    track_options = []
                                    for t in top_tracks:
                                        meta_data = self._extract_rich_metadata(
                                            t,
                                            "track",
                                            {"requires_extra": True},
                                            ref_artist=art_name,
                                        )
                                        url = f"{WEB_URL}track/{t.get('id')}"
                                        track_options.append(
                                            {"meta": meta_data, "url": url}
                                        )

                                    track_selected = await _tui_select(
                                        f"Faixas de {art_name}",
                                        track_options,
                                        is_multi=True,
                                        item_category="track",
                                    )
                                    if track_selected:
                                        track_nav, track_selected = (
                                            _selection_navigation(track_selected)
                                        )
                                        navigation_action = track_nav
                                        for track_item, _ in track_selected:
                                            _add_url(
                                                track_item["url"],
                                                _item_label(track_item),
                                            )

                                elif "Discografia" in action:
                                    ui.step(
                                        f"Buscando toda a discografia de {art_name}..."
                                    )
                                    before_count = len(final_url_list)
                                    async for chunk in self.client.get_artist_meta(
                                        art_id
                                    ):
                                        for a in chunk.get("albums", {}).get(
                                            "items", []
                                        ):
                                            album_title = a.get("title") or a.get(
                                                "name", "Álbum"
                                            )
                                            _add_url(
                                                f"{WEB_URL}album/{a.get('id')}",
                                                f"{art_name} — {album_title}",
                                            )
                                    added_count = len(final_url_list) - before_count
                                    if not await _confirm_large_discography(
                                        art_name, added_count
                                    ):
                                        del final_url_list[before_count:]

                                else:
                                    ui.step(f"Buscando catálogo de {art_name}...")
                                    content = []
                                    async for chunk in self.client.get_artist_meta(
                                        art_id
                                    ):
                                        content.extend(
                                            chunk.get("albums", {}).get("items", [])
                                        )

                                    if not content:
                                        ui.warn(
                                            f"Nenhum álbum encontrado para {art_name}."
                                        )
                                        continue

                                    allowed_filter = (
                                        ["album", "ep", "compilation", "live"]
                                        if "Álbuns" in action
                                        else ["single"]
                                    )

                                    art_options = []
                                    for a in content:
                                        try:
                                            meta_data = self._extract_rich_metadata(
                                                a,
                                                "album",
                                                {"requires_extra": True},
                                                ref_artist=art_name,
                                                show_role="Singles" in action,
                                            )
                                        except TypeError as exc:
                                            if "unexpected keyword argument" not in str(
                                                exc
                                            ):
                                                raise
                                            # Compatibilidade com integrações que
                                            # sobrescrevem o extrator antigo.
                                            meta_data = self._extract_rich_metadata(
                                                a,
                                                "album",
                                                {"requires_extra": True},
                                            )
                                        if (
                                            meta_data["type"].lower()
                                            not in allowed_filter
                                        ):
                                            continue
                                        if meta_data["artist"] == "Unknown":
                                            meta_data["artist"] = art_name
                                            if "Singles" in action and meta_data.get(
                                                "show_role"
                                            ):
                                                meta_data["role"] = "Principal"
                                                meta_data["role_full"] = "Principal"
                                        url = f"{WEB_URL}album/{a.get('id')}"
                                        art_options.append(
                                            {"meta": meta_data, "url": url}
                                        )

                                    if art_options:
                                        art_selected = await _tui_select(
                                            f"Lançamentos de {art_name}",
                                            art_options,
                                            is_multi=True,
                                            item_category="album",
                                        )
                                        if art_selected:
                                            art_nav, art_selected = (
                                                _selection_navigation(art_selected)
                                            )
                                            navigation_action = art_nav
                                            for album_item, _ in art_selected:
                                                _add_url(
                                                    album_item["url"],
                                                    _item_label(album_item, art_name),
                                                )
                                    else:
                                        ui.warn(
                                            "Nenhum lançamento desse tipo encontrado."
                                        )
                            if navigation_action == "home":
                                selected_type = None
                                sub_filter = None
                                continue
                            if navigation_action == "new":
                                continue
                            if navigation_action == "artist":
                                continue
                        else:
                            for selected_item, _ in selected_items:
                                _add_url(
                                    selected_item["url"],
                                    _item_label(selected_item),
                                )

                        yn_res = await _tui_select(
                            "Itens adicionados à fila. Deseja buscar mais?",
                            ["✅ Sim", "🏠 Menu inicial", "❌ Não"],
                            is_multi=False,
                            item_category="filter",
                        )
                        if not yn_res:
                            break
                        y_n, _ = yn_res
                        if y_n == _NAV_HOME:
                            selected_type = None
                            sub_filter = None
                            continue
                        if y_n == _NAV_NEW_SEARCH:
                            continue
                        if "Menu inicial" in y_n:
                            selected_type = None
                            sub_filter = None
                            continue
                        if "Não" in y_n:
                            break
                else:
                    ui.step("Ok, vamos tentar de novo...")
                    if selected_type == "favorites":
                        selected_type = None
                        sub_filter = None
                        continue
                    continue

            if final_url_list and download:
                while final_url_list:
                    album_count = sum("/album/" in url for url in final_url_list)
                    track_count = sum("/track/" in url for url in final_url_list)
                    playlist_count = sum("/playlist/" in url for url in final_url_list)
                    ui.step(
                        f"Fila pronta: {len(final_url_list)} item(ns) único(s) "
                        f"— {album_count} álbum(ns), {track_count} faixa(s), "
                        f"{playlist_count} playlist(s)."
                    )
                    queue_action = await _tui_select(
                        "O que deseja fazer com a fila?",
                        [
                            "✅ Iniciar download",
                            "🧹 Remover itens",
                            "❌ Cancelar",
                        ],
                        is_multi=False,
                        item_category="filter",
                    )
                    if not queue_action or "Cancelar" in queue_action[0]:
                        return
                    if queue_action[0] in (_NAV_HOME, _NAV_NEW_SEARCH):
                        return final_url_list
                    if "Remover" in queue_action[0]:
                        review_action = await _review_queue()
                        if review_action:
                            return final_url_list
                        continue
                    break

            if final_url_list:
                # --skip-quality / interactive_skip_quality: não pergunta a
                # qualidade; vale a que já está configurada (-q ou
                # default_quality), que é o `self.quality` de agora.
                if not getattr(
                    getattr(self, "settings", None), "interactive_skip_quality", False
                ):
                    qualities_texts = [f"🎚️ {q.get('q_string')}" for q in qualities]
                    qual_res = await _tui_select(
                        "Selecione a qualidade máxima do download",
                        qualities_texts,
                        is_multi=False,
                        item_category="filter",
                    )
                    if not qual_res:
                        return
                    selected_quality_visual, sq_idx = qual_res
                    self.quality = qualities[sq_idx]["q"]

                if download:
                    sys.stdout.write(ANSI_CLEAR_SCREEN)
                    sys.stdout.flush()
                    await self.download_list_of_urls(final_url_list)

                return final_url_list

        except KeyboardInterrupt:
            sys.stdout.write(ANSI_CLEAR_SCREEN)
            ui.warn("Operação cancelada pelo usuário.")
            return

    # O RESTANTE DAS FUNCÕES PODE SER MANTIDO IGUAL AO ANTERIOR...
    async def import_playlist_from_url_or_file(
        self,
        source: str,
        name: Optional[str] = None,
        auto: bool = False,
        source_credentials_file: Optional[str] = None,
        dry_run: bool = False,
    ) -> Any:
        """Comando `import-playlist`/`ip`: importa uma playlist de outra
        plataforma (URL do Spotify/Deezer/Apple Music) ou de um arquivo
        exportado (TXT/CSV/JSON). Faz o "matching" das faixas no Qobuz e
        então pergunta ao usuário o que fazer: (1) baixar, (2) criar a
        mesma playlist na conta Qobuz, ou (3) as duas coisas. Com
        ``dry_run=True``, só calcula a correspondência e mostra um resumo.

        Delega a extração de faixas para:
          - platform_fetcher.fetch_playlist_from_url()  (se `source` é URL)
          - playlist_import.parse_playlist_file()       (se é arquivo local)
        """

        is_url = source.startswith("http://") or source.startswith("https://")
        platform_label = "arquivo"
        tracks_list = []
        playlist_name = name or "Playlist"

        if is_url:
            from qobuz_dl.platform_fetcher import fetch_playlist_from_url

            ui.step(f"Buscando playlist de: {source}")
            try:
                if source_credentials_file:
                    playlist_data = await fetch_playlist_from_url(
                        source, config_file=source_credentials_file
                    )
                else:
                    playlist_data = await fetch_playlist_from_url(source)
            except ValueError as e:
                ui.error(str(e))
                return
            platform_label = playlist_data["platform"].replace("_", " ").title()
            tracks_list = playlist_data["tracks"]
            playlist_name = name or playlist_data["name"]
            ui.ok(
                f"Playlist encontrada ({platform_label}): "
                f"'{playlist_name}' -- {len(tracks_list)} faixas"
            )
        else:
            from qobuz_dl.playlist_import import parse_playlist_file

            ui.step(f"Lendo arquivo: {source}")
            try:
                tracks_list = parse_playlist_file(source)
            except (FileNotFoundError, ValueError) as e:
                ui.error(str(e))
                return
            playlist_name = name or os.path.splitext(os.path.basename(source))[0]
            ui.ok(f"{len(tracks_list)} faixas encontradas.")

        if not tracks_list:
            ui.warn("Nenhuma faixa encontrada.")
            return

        async def match_tracks() -> list[Any]:
            usa_isrc = platform_label == "Tidal" or any(
                isinstance(track, dict) and str(track.get("isrc") or "").strip()
                for track in tracks_list
            )
            if usa_isrc:
                return await self.client.match_external_tracks(tracks_list, auto=auto)
            return await self.client.get_track_ids_from_list(tracks_list)

        if dry_run:
            ui.step(f"Fazendo matching de {len(tracks_list)} faixas no Qobuz...")
            track_ids = await match_tracks()
            nao_encontradas = max(0, len(tracks_list) - len(track_ids))
            ap = ui.apresentacao()
            ap.emitir(
                ap.painel(
                    "PRÉVIA DA IMPORTAÇÃO",
                    pares=[
                        ui.Par("Playlist", playlist_name),
                        ui.Par("Origem", platform_label),
                        ui.Par("Faixas de origem", len(tracks_list)),
                        ui.Par("Encontradas no Qobuz", len(track_ids)),
                        ui.Par("Sem correspondência", nao_encontradas),
                    ],
                    linhas=[
                        "Simulação somente leitura: nenhum áudio foi baixado.",
                        "Nenhuma playlist foi criada ou alterada no Qobuz.",
                    ],
                )
            )
            return track_ids

        ap = ui.apresentacao()
        ui.emit("")
        remote_write_allowed = platform_label != "Tidal"
        menu_lines = [
            None,
            "O que deseja fazer?",
            "[1] Baixar faixas (matching no Qobuz → download)",
        ]
        if remote_write_allowed:
            menu_lines.extend(
                [
                    "[2] Copiar para o Qobuz (cria playlist na sua conta)",
                    "[3] As duas (baixar + criar playlist no Qobuz)",
                ]
            )
        else:
            menu_lines.append(
                "A origem TIDAL é somente leitura; nenhuma playlist remota será alterada."
            )
        menu_lines.append("[0] Cancelar")
        ap.emitir(
            ap.painel(
                "IMPORTAR PLAYLIST",
                pares=[
                    ui.Par("Playlist", playlist_name),
                    ui.Par("Origem", platform_label),
                    ui.Par("Faixas", len(tracks_list)),
                ],
                linhas=menu_lines,
            )
        )
        ui.emit("")

        while True:
            allowed_choices = (
                ("0", "1", "2", "3") if remote_write_allowed else ("0", "1")
            )
            choice = (
                await perguntar_async(
                    "  Escolha (0-3): " if remote_write_allowed else "  Escolha (0-1): "
                )
            ).strip()
            if choice in allowed_choices:
                break
            ui.warn(
                "Por favor, escolha entre 0 e 3."
                if remote_write_allowed
                else "Por favor, escolha entre 0 e 1."
            )

        if choice == "0":
            ui.warn("Cancelado.")
            return

        do_download = choice in ("1", "3")
        do_copy_qobuz = remote_write_allowed and choice in ("2", "3")

        ui.step(f"Fazendo matching de {len(tracks_list)} faixas no Qobuz...")
        track_ids = await match_tracks()

        if not track_ids:
            ui.error("Nenhuma faixa encontrada no Qobuz. Encerrando.")
            return

        ui.ok(f"{len(track_ids)} de {len(tracks_list)} faixas encontradas no Qobuz.")

        if do_download:
            await self.download_from_playlist_file(
                file_path=source if not is_url else None,
                name=playlist_name,
                auto=auto,
                _preloaded_track_ids=track_ids,
            )

        if do_copy_qobuz:
            ui.step(f"Criando playlist '{playlist_name}' no Qobuz...")
            pl_id = await self.client.create_qobuz_playlist(
                name=playlist_name,
                description=f"Importada de {platform_label} via qobuz-dl-ultra",
                is_public=False,
            )
            if pl_id:
                ok = await self.client.add_tracks_to_qobuz_playlist(pl_id, track_ids)
                if ok:
                    ui.ok(
                        f"{len(track_ids)} faixas adicionadas à playlist "
                        f"'{playlist_name}' no Qobuz!"
                    )
                else:
                    ui.warn("Algumas faixas podem não ter sido adicionadas.")

    async def download_from_playlist_file(
        self,
        file_path: Optional[str] = None,
        name: Optional[str] = None,
        auto: bool = False,
        _preloaded_track_ids: Optional[list[Any]] = None,
    ) -> Any:
        """Baixa as faixas já "matcheadas" no Qobuz (track_ids) numa pasta
        própria da playlist. Pode ser chamado com um arquivo ainda não
        processado (`file_path`, faz o parsing+matching aqui mesmo) ou já
        com os IDs prontos (`_preloaded_track_ids`, usado por
        import_playlist_from_url_or_file() quando a opção "1. Baixar
        faixas" foi escolhida, pra não repetir o matching).

        Usa o mesmo padrão de paralelismo (semáforo + stagger delay)
        descrito no cabeçalho do arquivo, igual handle_url() e
        download_list_of_urls()."""
        from qobuz_dl.playlist_import import parse_playlist_file

        if _preloaded_track_ids is not None:
            track_ids = _preloaded_track_ids
            source_count = len(track_ids)
            playlist_name = name or "Playlist"
            pl_directory = pasta_playlist(self.directory, playlist_name, self.settings)
        else:
            if file_path is None:
                ui.error("Caminho do arquivo da playlist não informado.")
                return
            ui.step(f"Importando playlist: {file_path}")
            try:
                tracks_list = parse_playlist_file(file_path)
            except (FileNotFoundError, ValueError) as e:
                ui.error(f"Erro ao ler o arquivo ({type(e).__name__}).")
                return
            if not tracks_list:
                ui.warn("Nenhuma faixa encontrada no arquivo.")
                return
            ui.step(
                f"{len(tracks_list)} entradas encontradas. "
                "Procurando as faixas no Qobuz..."
            )
            playlist_name = name or os.path.splitext(os.path.basename(file_path))[0]
            pl_directory = pasta_playlist(self.directory, playlist_name, self.settings)
            track_ids = await self.client.get_track_ids_from_list(tracks_list)
            source_count = len(tracks_list)

        if not track_ids:
            ui.error("Nenhuma faixa encontrada no Qobuz. Encerrando.")
            return

        ui.ok(f"{len(track_ids)} de {source_count} faixas encontradas no Qobuz.")

        original_folder_format = self.folder_format
        original_multi_disc_setting = self.settings.multiple_disc_one_dir

        if not getattr(self, "playlist_as_albums", False):
            self.folder_format = "."
            self.settings.multiple_disc_one_dir = True

        batch_workers = max(1, int(getattr(self.settings, "max_workers", 1)))
        can_parallelize = (
            batch_workers > 1 and len(track_ids) > 1 and getattr(self, "delay", 0) <= 0
        )
        position_pool = (
            downloader._PositionPool(batch_workers) if can_parallelize else None
        )
        semaphore, pipeline_ctx = build_slots(
            batch_workers, self.settings, parallel=can_parallelize
        )
        self.settings.pl_success = 0
        self.settings.pl_existing = 0
        self.settings.pl_skipped = 0
        self.settings.pl_failed = 0
        self.settings.pl_partial = 0
        self.settings.pl_itens = []
        resumable_ids = set()
        if not getattr(self.settings, "verify_after_download", False):
            resumable_ids = await postprocess.resumable_track_ids(pl_directory)
        pending_items = []
        outcomes: list[Any] = []

        from qobuz_dl.downloader import print_download_header

        mode_label = (
            f"Paralelo ({batch_workers} workers)" if can_parallelize else "Sequencial"
        )
        _import_started = time.monotonic()  # relogio do "Tempo total"
        print_download_header(
            "PLAYLIST IMPORTADA",
            [
                ("Nome", playlist_name),
                ("Faixas", str(len(track_ids))),
                (
                    "Qualidade pedida",
                    downloader.quality_request_label(getattr(self, "quality", None)),
                ),
                ("Modo", mode_label),
                (
                    "Destino",
                    downloader.destination_label(pl_directory, self.directory),
                ),
            ],
        )

        try:
            for idx, track_id in enumerate(track_ids, start=1):
                if str(track_id) in resumable_ids:
                    self.settings.pl_existing += 1
                    outcomes.append(True)
                    continue
                if can_parallelize:
                    pending_items.append((idx, track_id))
                else:
                    if idx < len(track_ids):
                        (
                            getattr(self, "_prefetch_meta", None)
                            or (lambda *a, **k: None)
                        )(track_ids[idx], album=False)
                    outcomes.append(
                        await self.download_from_id(
                            track_id,
                            album=False,
                            alt_path=pl_directory,
                            is_playlist=True,
                            playlist_index=idx,
                            playlist_total=len(track_ids),
                            is_parallel=False,
                            position_pool=None,
                            suppress_header=True,
                        )
                    )

            if pending_items:

                async def _bounded_track_download(
                    _worker_index: int, entry: Any
                ) -> Any:
                    idx, track_id = entry
                    stagger_index = idx - 1
                    (getattr(self, "_prefetch_meta", None) or (lambda *a, **k: None))(
                        track_id, album=False
                    )
                    if stagger_index < batch_workers:
                        await _espera_stagger(stagger_index * HEADER_STAGGER_DELAY)
                    async with semaphore:
                        return await run_in_pipeline(
                            pipeline_ctx,
                            lambda: self.download_from_id(
                                track_id,
                                album=False,
                                alt_path=pl_directory,
                                is_playlist=True,
                                playlist_index=idx,
                                playlist_total=len(track_ids),
                                is_parallel=True,
                                position_pool=position_pool,
                                suppress_header=True,
                            ),
                        )

                bounded_results = await run_bounded(
                    pending_items,
                    _bounded_track_download,
                    limit=max(1, batch_workers),
                )
                bounded_results = await resolve_pending(bounded_results)
                outcomes.extend(bounded_results)
                for result in bounded_results:
                    if isinstance(result, Exception):
                        raise result
        finally:
            self.folder_format = original_folder_format
            self.settings.multiple_disc_one_dir = original_multi_disc_setting

        succ = getattr(self.settings, "pl_success", 0)
        exis = getattr(self.settings, "pl_existing", 0)
        skip = getattr(self.settings, "pl_skipped", 0)
        fail = getattr(self.settings, "pl_failed", 0)
        partial = getattr(self.settings, "pl_partial", 0)

        # Mesmo raciocinio do outro fluxo de playlist (handle_url): o
        # report.json ja foi montado faixa a faixa dentro de
        # downloader.download_track(); aqui so fecha o estado, e so quando
        # existe uma pasta unica pra playlist (nao playlist_as_albums).
        if not getattr(self, "playlist_as_albums", False):
            await postprocess.finalize_report(
                pl_directory, completo=(fail == 0 and partial == 0)
            )

        ui.summary_downloads(
            "DA PLAYLIST IMPORTADA",
            playlist_name,
            succ,
            len(track_ids),
            existing=exis,
            skipped=skip,
            failed=fail,
            partial=partial,
            pares=(
                [("Parciais (por completar)", str(partial), "warn")] if partial else []
            ),
            **downloader.dados_resumo(getattr(self.settings, "pl_itens", [])),
            elapsed=time.monotonic() - _import_started,
        )
        downloader.emit_progress_json(
            self.settings,
            "resumo",
            tipo="playlist importada",
            titulo=playlist_name,
            baixadas=succ,
            total=len(track_ids),
            ja_existentes=exis,
            falhas=fail,
            parciais=partial,
            incompleto=bool(partial or fail),
            parcial=bool(partial),
            tempo_s=round(time.monotonic() - _import_started, 3),
        )
        return bool(outcomes) and all(outcome is True for outcome in outcomes)
