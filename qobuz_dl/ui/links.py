"""Painel de links clicáveis (OSC 8) -- PONTE LOCAL TEMPORÁRIA.

O ``ultra-core`` publicado (0.9.1; o pin daqui é ``>=0.9.1,<0.10``) ainda
não tem a primitiva de link/painel ``LINKS`` do desenho aprovado (o mesmo
do tidal-dl-ultra), então ela vive aqui, equivalente, para o CI passar
sem depender de núcleo não publicado. Quando o núcleo publicar a
primitiva e o pin subir, apague este módulo e troque os chamadores
(``inspector``, ``sync_playlist``, ``artist_review``, ``oauth`` e o
``tidal-login`` do ``cli``) pela do núcleo, sem mudar o desenho.

O desenho, igual nos dois programas:

- os links moram DENTRO de um retângulo (painel ``LINKS`` na largura
  única da apresentação, título na borda, bordas em ``accent_color``),
  como os demais painéis do modo -- nada de link solto fora de caixa;
- cada link tem um rótulo legível (``Faixa no Qobuz:``, ``Álbum na
  Apple Music:``) em ``accent_color``, numa linha própria;
- a URL é UMA linha lógica só, sem quebra forçada nenhuma: ela sai
  inteira entre as bordas, envolvida num único OSC 8
  (``ESC ] 8 ;; URL ESC \\ URL ESC ] 8 ;; ESC \\``) para os terminais
  que o entendem. Se ela não couber na largura interna, quem quebra é
  o TERMINAL (quebra visual/suave da mesma linha lógica), nunca o
  programa: segmentar a URL em linhas duras -- mesmo com OSC 8 em cada
  segmento -- cortava o clique no iPhone/a-Shell, que não entende
  OSC 8 e detecta a URL pelo texto visível de cada linha (tocar num
  segmento abria só aquele pedaço). Na linha lógica única, a detecção
  automática do a-Shell e o OSC 8 dos demais terminais enxergam a URL
  inteira; o painel NÃO alarga para caber a URL (mesma largura única
  dos demais painéis) e as bordas ficam fora do link, separadas por
  espaço;
- sem cor/TTY (``--no-color``, ``NO_COLOR``, pipe, script) ou com o
  espelho do modo Atalho ligado, não há clique para compensar a
  quebra: cada URL sai INTEIRA numa linha só, fora do retângulo, pronta
  para copiar (regressão histórica do relatório: URL quebrada na caixa
  copiava só um pedaço);
- o retângulo é montado aqui, não pelo ``caixa`` do terminal: a
  medição ANSI atual (núcleo e ``ui._cell_width`` local) trata
  ``ESC ] ... ESC \\`` como uma sequência só e engole o texto
  visível entre a abertura e o fecho do OSC 8, então o preenchimento
  da borda direita sairia errado (linha mais larga que o painel);
- valor que não é URL ``http(s)`` sem espaços/controles nunca vira
  OSC 8 (nada de escape injetado por tag ou texto colado): sai como
  texto comum quebrado por palavras, sem perder o conteúdo.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from ultra_core.ui.apresentacao import Apresentacao
from ultra_core.ui.cor import NEGRITO, RESET
from ultra_core.ui.terminal import BOX_MIN, ESTILOS_CAIXA, TerminalUI
from ultra_core.ui.texto import largura_celulas, quebrar_linhas, truncar

__all__ = [
    "eh_url",
    "link_clicavel",
    "painel_com_links",
    "painel_comentario",
    "painel_links",
]


def eh_url(valor: Any) -> bool:
    """``True`` para URL ``http(s)`` de uma linha só, sem espaço/controle."""
    texto = str(valor).strip()
    if not texto.startswith(("http://", "https://")):
        return False
    return not any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in texto)


def _terminal_padrao() -> TerminalUI:
    from qobuz_dl import ui

    return ui.padrao


def _pode_clicar(terminal: TerminalUI) -> bool:
    """OSC 8 só com cor/TTY e fora do espelho do Atalho (texto puro)."""
    return bool(terminal.cor_ligada) and getattr(terminal, "espelho", None) is None


def link_clicavel(
    url: Any,
    texto: Any = None,
    *,
    terminal: TerminalUI | None = None,
) -> str:
    """``texto`` (ou a própria URL) clicável via OSC 8, numa linha lógica.

    Fora de terminal com cor, ou se ``url`` não for URL segura
    (:func:`eh_url`), devolve só o texto visível, sem escape nenhum.
    """
    destino = str(url).strip()
    visivel = destino if texto is None else str(texto)
    term = terminal if terminal is not None else _terminal_padrao()
    if not eh_url(destino) or not _pode_clicar(term):
        return visivel
    return f"\x1b]8;;{destino}\x1b\\{visivel}\x1b]8;;\x1b\\"


def _linhas_rotulo(ap: Apresentacao, rotulo: str, interno: int) -> list[str]:
    """Rótulo legível em accent, com ``:``, quebrando se for longo."""
    texto = f"{str(rotulo).strip().rstrip(':')}:"
    accent = ap.terminal.accent.escape
    reset = ap.terminal.c(RESET)
    return [
        f"{accent}{parte}{reset}" if accent else parte
        for parte in quebrar_linhas(texto, interno)
    ]


def _linhas_internas_links(ap: Apresentacao, links: Iterable[Any]) -> list[str]:
    """Linhas internas do painel: rótulo, URL numa linha lógica, respiro.

    A URL NUNCA é partida em segmentos de linhas duras (ver o
    cabeçalho do módulo): sai inteira, num único OSC 8, e o terminal
    quebra visualmente se não couber -- é assim que o toque no
    a-Shell (sem OSC 8, detecção pelo texto) abre o endereço inteiro.
    Valor que não é URL segura sai como texto comum quebrado.
    """
    interno = ap.largura - 4
    entradas = [
        (str(rotulo), str(url).strip()) for rotulo, url in links if str(url).strip()
    ]
    linhas: list[str] = []
    for indice, (rotulo, url) in enumerate(entradas):
        if indice:
            linhas.append("")
        linhas.extend(_linhas_rotulo(ap, rotulo, interno))
        if eh_url(url):
            linhas.append(link_clicavel(url, terminal=ap.terminal))
        else:
            linhas.extend(quebrar_linhas(url, interno))
    return linhas


_ESCAPES = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\]8;;[^\x1b]*\x1b\\)")


def _largura_visivel(texto: str) -> int:
    """Células visíveis, removendo só os escapes (não o texto do OSC 8)."""
    return largura_celulas(_ESCAPES.sub("", texto))


def _caixa(ap: Apresentacao, titulo: str, internas: list[str]) -> list[str]:
    """Retângulo do desenho único, medindo o visível de cada linha.

    Mesmo desenho do ``caixa`` do terminal (título na borda, bordas em
    accent, largura exata da apresentação); só a medição muda, pelo
    motivo do cabeçalho do módulo. As linhas internas já vêm quebradas
    para a largura interna por quem chama -- EXCETO a URL, que é uma
    linha lógica única mais larga que o painel de propósito: ela não
    recebe preenchimento e a borda direita fecha a linha lógica (o
    terminal quebra visualmente; o painel não alarga).
    """
    terminal = ap.terminal
    tl, tr, bl, br, h, v, _ml, _mr = ESTILOS_CAIXA[terminal.nome_estilo_caixa()]
    total = max(BOX_MIN, ap.largura)
    interno = total - 4
    borda = terminal.accent.escape
    reset = terminal.c(RESET)
    reset_borda = reset if borda else ""
    titulo_txt = f" {truncar(titulo, max(1, total - 6))} "
    falta = max(0, total - 3 - largura_celulas(titulo_txt))
    estilo_titulo = f"{borda}{terminal.c(NEGRITO)}"
    saida = [
        f"{borda}{tl}{h}{reset_borda}{estilo_titulo}"
        f"{titulo_txt}{reset_borda}{borda}{h * falta}{tr}{reset_borda}"
    ]
    for linha in internas:
        pad = " " * max(0, interno - _largura_visivel(linha))
        saida.append(
            f"{borda}{v}{reset_borda} {linha}{reset}{pad} {borda}{v}{reset_borda}"
        )
    saida.append(f"{borda}{bl}{h * (total - 2)}{br}{reset_borda}")
    return saida


def _linhas_simples(links: Iterable[Any]) -> list[str]:
    """Sem OSC 8: rótulo e URL inteira numa linha só, copiável."""
    entradas = [
        (str(rotulo), str(url).strip()) for rotulo, url in links if str(url).strip()
    ]
    linhas: list[str] = []
    for indice, (rotulo, url) in enumerate(entradas):
        if indice:
            linhas.append("")
        linhas.append(f"{rotulo.strip().rstrip(':')}:")
        linhas.append(url)
    return linhas


def painel_links(
    ap: Apresentacao,
    links: Iterable[Any],
    titulo: str = "LINKS",
) -> list[str]:
    """Retângulo ``LINKS`` com os links clicáveis; ``[]`` sem link nenhum.

    Sem OSC 8 (sem cor/TTY ou espelho do Atalho), devolve as URLs
    inteiras em texto puro, fora do retângulo, prontas para copiar.
    """
    lista = list(links)
    if not _pode_clicar(ap.terminal):
        return _linhas_simples(lista)
    internas = _linhas_internas_links(ap, lista)
    if not internas:
        return []
    return _caixa(ap, titulo, internas)


def painel_com_links(
    ap: Apresentacao,
    titulo: str,
    pares: Iterable[Any] = (),
    links: Iterable[Any] = (),
    *,
    links_antes: bool = False,
) -> list[str]:
    """Um retângulo só: pares ``rótulo: valor`` + links clicáveis.

    Para modos que já têm painel próprio com uma URL dentro (ex.:
    ``sync-playlist``): a URL deixa de ser um par comum -- que quebrava
    no meio sem ser clicável -- e entra como link do mesmo desenho,
    sem criar um segundo painel. ``links_antes`` mantém a ordem
    histórica de quem mostrava a URL primeiro.
    """
    lista_links = list(links)
    if lista_links and not _pode_clicar(ap.terminal):
        # Sem clique, a URL sai inteira e copiável; os pares seguem
        # no retângulo, na ordem pedida.
        simples = _linhas_simples(lista_links)
        painel = painel_com_links(ap, titulo, pares, ())
        if not painel:
            return simples
        return [*simples, "", *painel] if links_antes else [*painel, "", *simples]
    interno = ap.largura - 4
    lista_pares = [ap._par(par) for par in pares]
    linhas_pares: list[str] = []
    if lista_pares:
        largura_rotulo = ap._largura_rotulo(lista_pares, interno, "")
        for par in lista_pares:
            linhas_pares.extend(ap._linhas_par(par, interno, "", largura_rotulo))
    linhas_links = _linhas_internas_links(ap, lista_links)
    blocos = (
        [linhas_links, linhas_pares] if links_antes else [linhas_pares, linhas_links]
    )
    internas: list[str] = []
    for bloco in blocos:
        if not bloco:
            continue
        if internas:
            internas.append("")
        internas.extend(bloco)
    if not internas:
        return []
    return _caixa(ap, titulo, internas)


def painel_comentario(
    ap: Apresentacao,
    partes: Iterable[Any],
    titulo: str = "COMMENT",
) -> list[str]:
    """Retângulo ``COMMENT`` destrinchado: cada parte na sua linha.

    ``partes`` é ``[(rótulo, valor)]`` na ordem do COMMENT (ver
    ``inspect_data.destrinchar_comentario``): parte comum vira par
    ``Rótulo: valor`` com o rótulo em ``accent_color`` (valor longo
    quebra com continuação alinhada, como nos demais painéis) e parte
    cujo valor é URL vira link do desenho único -- rótulo em accent
    numa linha própria e a URL inteira na linha seguinte, uma linha
    lógica só dentro do retângulo, sem alargar o painel. Sem cor/TTY
    ou com o espelho do Atalho, sai texto puro destrinchado, com cada
    URL inteira numa linha só, pronta para copiar.
    """
    entradas = [
        (str(rotulo).strip().rstrip(":"), str(valor).strip())
        for rotulo, valor in partes
        if str(rotulo).strip() and str(valor).strip()
    ]
    if not entradas:
        return []
    if not _pode_clicar(ap.terminal):
        linhas = [titulo]
        for rotulo, valor in entradas:
            if eh_url(valor):
                linhas.append(f"{rotulo}:")
                linhas.append(valor)
            else:
                linhas.append(f"{rotulo}: {valor}")
        return linhas
    interno = ap.largura - 4
    pares = [
        ap._par((rotulo, valor)) for rotulo, valor in entradas if not eh_url(valor)
    ]
    largura_rotulo = ap._largura_rotulo(pares, interno, "") if pares else 0
    internas: list[str] = []
    for rotulo, valor in entradas:
        if eh_url(valor):
            internas.extend(_linhas_rotulo(ap, rotulo, interno))
            internas.append(link_clicavel(valor, terminal=ap.terminal))
        else:
            internas.extend(
                ap._linhas_par(ap._par((rotulo, valor)), interno, "", largura_rotulo)
            )
    return _caixa(ap, titulo, internas)
