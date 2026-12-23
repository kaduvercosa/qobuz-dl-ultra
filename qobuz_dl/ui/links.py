"""Painel de links clicáveis (OSC 8) -- PONTE LOCAL TEMPORÁRIA.

O ``ultra-core`` publicado (0.9.2; o pin daqui é ``>=0.9.1,<0.10``) ainda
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
- a URL quebra VISUALMENTE dentro do retângulo, para a linha de
  baixo, sem vazar da borda e sem alargar o painel (mesma largura
  única dos demais painéis): cada segmento visual é um OSC 8 com a
  URI INTEIRA e o MESMO ``id`` do link
  (``ESC ] 8 ; id=<id> ; URL ESC \\ segmento ESC ] 8 ;; ESC \\``),
  a concatenação dos segmentos é a URL exata, sem espaço nem quebra
  dentro dela, e clicar/tocar em qualquer pedaço abre o endereço
  inteiro -- é um link só, partido só na tela. As bordas e o
  preenchimento da caixa ficam fora do link;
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

import itertools
import re
from collections.abc import Iterable
from typing import Any

from ultra_core.ui.apresentacao import Apresentacao
from ultra_core.ui.cor import NEGRITO, RESET
from ultra_core.ui.terminal import BOX_MIN, ESTILOS_CAIXA, TerminalUI
from ultra_core.ui.texto import quebrar_linhas, truncar

# Largura pela ponte de utilidades (núcleo > wcwidth > reserva local),
# com a medida atual do núcleo mandando para o desenho não mudar.
from qobuz_dl.auxiliares.utilidades import largura_texto as largura_celulas
from qobuz_dl.tags import comentario as _comentario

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


# Contador de ids OSC 8: cada link partido em segmentos visuais
# recebe um id próprio, igual em todos os segmentos dele (é o que diz
# ao terminal que os pedaços são UM link só) e diferente dos demais
# links da mesma tela.
_IDS_LINK = itertools.count(1)


def link_clicavel(
    url: Any,
    texto: Any = None,
    *,
    terminal: TerminalUI | None = None,
    id_link: str | None = None,
) -> str:
    """``texto`` (ou a própria URL) clicável via OSC 8 para ``url``.

    ``id_link`` vira o parâmetro ``id=`` do OSC 8: segmentos visuais
    do mesmo link usam o mesmo id e a mesma URI inteira, então clicar
    em qualquer pedaço abre o endereço inteiro. Fora de terminal com
    cor, ou se ``url`` não for URL segura (:func:`eh_url`), devolve só
    o texto visível, sem escape nenhum.
    """
    destino = str(url).strip()
    visivel = destino if texto is None else str(texto)
    term = terminal if terminal is not None else _terminal_padrao()
    if not eh_url(destino) or not _pode_clicar(term):
        return visivel
    # OSC 8 completo do núcleo (PR #34: esquema seguro, id, terminador)
    # quando ele está presente; com o núcleo publicado, a emissão local
    # abaixo é idêntica. O painel segmentado continua aqui porque o
    # desenho aprovado (link quebrado dentro do retângulo) é deste
    # módulo -- trocar pelo painel do núcleo mudaria o visual sem
    # aprovação.
    try:
        from ultra_core.ui.apresentacao import hiperlink as _hiperlink_importado

        _hiperlink_nucleo: Any = _hiperlink_importado
    except ImportError:
        _hiperlink_nucleo = None
    if _hiperlink_nucleo is not None:
        try:
            return str(_hiperlink_nucleo(destino, visivel, term, identificador=id_link))
        except TypeError:
            pass  # núcleo antigo sem identificador=: emissão local abaixo
    params = f"id={id_link}" if id_link else ""
    return f"\x1b]8;{params};{destino}\x1b\\{visivel}\x1b]8;;\x1b\\"


def _segmentos(texto: str, largura: int) -> list[str]:
    """Parte ``texto`` em segmentos de até ``largura`` células, sem espaços.

    A concatenação dos segmentos é o texto exato: é o que mantém a URL
    inteira (sem quebra nem espaço dentro dela) quando ela quebra
    visualmente para a linha de baixo, dentro do retângulo.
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


def _linhas_url(ap: Apresentacao, url: str) -> list[str]:
    """URL quebrada visualmente dentro do painel, um link só.

    Cada segmento visual fecha e reabre o OSC 8 com a URI inteira e o
    mesmo ``id``: as bordas ficam intactas, o painel não alarga e
    clicar em qualquer pedaço abre o endereço inteiro.
    """
    interno = ap.largura - 4
    id_link = f"qdl-{next(_IDS_LINK)}"
    return [
        link_clicavel(url, segmento, terminal=ap.terminal, id_link=id_link)
        for segmento in _segmentos(url, interno)
    ]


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
    """Linhas internas do painel: rótulo, URL quebrada dentro, respiro.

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
            linhas.extend(_linhas_url(ap, url))
        else:
            linhas.extend(quebrar_linhas(url, interno))
    return linhas


_ESCAPES = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\]8;[^;\x1b]*;[^\x1b]*\x1b\\)")


def _largura_visivel(texto: str) -> int:
    """Células visíveis, removendo só os escapes (não o texto do OSC 8)."""
    return largura_celulas(_ESCAPES.sub("", texto))


def _caixa(ap: Apresentacao, titulo: str, internas: list[str]) -> list[str]:
    """Retângulo do desenho único, medindo o visível de cada linha.

    Mesmo desenho do ``caixa`` do terminal (título na borda, bordas em
    accent, largura exata da apresentação); só a medição muda, pelo
    motivo do cabeçalho do módulo. As linhas internas já vêm quebradas
    para a largura interna por quem chama (a URL inclusive, partida
    em segmentos visuais): nenhuma linha vaza da borda.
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


def _grupos_comentario(entradas: list) -> list:
    """[(cabeçalho, [(rótulo, valor)])] por categoria 01-08.

    Cabeçalho é só exibição (não mora na tag); slot vazio colapsa --
    categoria sem parte não aparece. A ordem é a do registro, mesmo
    se as partes chegarem fora de ordem; duplicatas ficam e notas
    (rótulo desconhecido inclusive) vão para 08, na ordem relativa.
    """
    ordem = {
        slot: indice for indice, slot in enumerate(_comentario.CHAVES_SLOTS_COMENTARIO)
    }

    def slot_de(entrada: tuple[str, str]) -> str:
        rotulo, valor = entrada
        if rotulo == "Canais":
            return "qualidade"
        return _comentario.chave_do_rotulo(rotulo, valor) or "notas"

    ordenadas = sorted(entradas, key=lambda e: ordem.get(slot_de(e), len(ordem)))
    grupos: list = []
    for entrada in ordenadas:
        cabecalho = _comentario.cabecalho_da_categoria(slot_de(entrada))
        if grupos and grupos[-1][0] == cabecalho:
            grupos[-1][1].append(entrada)
        else:
            grupos.append((cabecalho, [entrada]))
    return grupos


def painel_comentario(
    ap: Apresentacao,
    partes: Iterable[Any],
    titulo: str = "COMMENT",
) -> list[str]:
    """Retângulo ``COMMENT`` agrupado por categoria, endereço fixo.

    ``partes`` é ``[(rótulo, valor)]`` (ver
    ``inspect_data.destrinchar_comentario``): sai agrupado pelas
    categorias 01-08 do registro (cabeçalho só na tela, slot vazio
    colapsa, nota em 08), parte comum vira par ``Rótulo: valor`` com
    o rótulo em ``accent_color`` e a coluna de valores FIXA na
    largura do registro -- não anda quando ``Máx. no Qobuz`` some.
    Parte cujo valor é URL vira link do desenho único -- rótulo
    legível em accent numa linha própria e a URL quebrada
    visualmente dentro do retângulo (segmentos OSC 8 com a URI
    inteira e o mesmo ``id``), sem alargar o painel nem vazar da
    borda. Sem cor/TTY ou com o espelho do Atalho, sai texto puro
    agrupado, com cada URL inteira numa linha só, pronta para copiar.
    """
    entradas = [
        (str(rotulo).strip().rstrip(":"), str(valor).strip())
        for rotulo, valor in partes
        if str(rotulo).strip() and str(valor).strip()
    ]
    if not entradas:
        return []
    grupos = _grupos_comentario(entradas)
    if not _pode_clicar(ap.terminal):
        linhas = [titulo]
        for cabecalho, itens in grupos:
            linhas.append(cabecalho)
            for rotulo, valor in itens:
                if eh_url(valor):
                    linhas.append(f"{rotulo}:")
                    linhas.append(valor)
                else:
                    linhas.append(f"{rotulo}: {valor}")
        return linhas
    interno = ap.largura - 4
    # Coluna fixa do registro (17 no Qobuz): a maior largura de rótulo
    # técnico, sem depender do que este arquivo tem.
    largura_rotulo = _comentario.largura_rotulo_comentario("Qobuz")
    internas: list[str] = []
    for cabecalho, itens in grupos:
        internas.extend(_linhas_rotulo(ap, cabecalho, interno))
        for rotulo, valor in itens:
            if eh_url(valor):
                internas.extend(_linhas_rotulo(ap, rotulo, interno))
                internas.extend(_linhas_url(ap, valor))
            else:
                internas.extend(
                    ap._linhas_par(
                        ap._par((rotulo, valor)), interno, "", largura_rotulo
                    )
                )
    return _caixa(ap, titulo, internas)
