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
- a URL é UMA linha lógica clicável via OSC 8
  (``ESC ] 8 ;; URL ESC \\ texto ESC ] 8 ;; ESC \\``). Se ela não couber
  na largura interna, quebra só VISUALMENTE: cada segmento visual fecha
  e reabre o OSC 8 com o mesmo destino, a concatenação dos segmentos é
  a URL exata e nenhum espaço nem quebra entra dentro dela -- a borda e
  o preenchimento da caixa ficam fora do link;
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


def _segmentos(texto: str, largura: int) -> list[str]:
    """Parte ``texto`` em segmentos de até ``largura`` células, sem espaços.

    A concatenação dos segmentos é o texto exato: é o que mantém a URL
    inteira (sem quebra nem espaço dentro dela) quando ela quebra
    visualmente dentro do retângulo.
    """
    limite = max(1, int(largura))
    segmentos: list[str] = []
    atual = ""
    for char in texto:
        if atual and largura_celulas(atual + char) > limite:
            segmentos.append(atual)
            atual = char
        else:
            atual += char
    if atual:
        segmentos.append(atual)
    return segmentos or [""]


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
    """Linhas internas do painel: rótulo, URL segmentada, respiro."""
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
            linhas.extend(
                link_clicavel(url, segmento, terminal=ap.terminal)
                for segmento in _segmentos(url, interno)
            )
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
    para a largura interna por quem chama.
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
    inteiras em texto puro, fora do retângulo: sem o clique, segmentar
    dentro da caixa só dificultaria copiar o endereço.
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
        [linhas_links, linhas_pares]
        if links_antes
        else [linhas_pares, linhas_links]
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
