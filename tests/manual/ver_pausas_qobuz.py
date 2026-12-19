# PARA TESTAR USE: python3 -m tests.manual.ver_pausas_qobuz [LINK] [opções]
"""Diagnóstico das pausas ``♪ ♪ ♪`` de uma faixa do Qobuz.

Busca a letra sincronizada original, mostra cada linha com início e fim, e
diz, para cada pausa, se ela vira símbolo ou por que não vira. Roda a MESMA
função que o download usa (``LyricsEngine._qobuz_lines_to_lrc``) e confere
que a análise concorda com ela. Não baixa áudio e não grava nada.

Opções:
  LINK            link da faixa (pergunta se omitido)
  --min SEG       testa outro silêncio mínimo, só nesta execução (ex.: --min 2)
  --so-pausas     mostra só as pausas, com a linha antes e depois de cada uma
  --no-color      sem cores (também vale NO_COLOR=1; em pipe/arquivo já sai sem)

Cores (as mesmas regras do projeto: `qobuz_dl.color` desliga sozinha em pipe,
com NO_COLOR ou --no-color; FORCE_COLOR=1 força):
  verde negrito  pausa que vira símbolo     amarelo  falta 'end' (problema)
  magenta        lacuna sem marcador        cinza    curta / ignorada / detalhes
  vermelho       divergência com o motor
"""

import argparse
import asyncio
import configparser
import os
import shutil

from qobuz_dl.color import (
    ANSI_BOLD,
    COLOR_ON,
    GRAY,
    GRAY_DIM,
    GREEN,
    MAGENTA,
    RED,
    RESET,
    YELLOW,
)
from qobuz_dl.lyrics_engine import LyricsEngine

from qobuz_dl import lyrics_engine

SIMBOLO = "♪ ♪ ♪"

# Estados de uma pausa: (símbolo, descrição curta para a legenda).
# Textos curtos de propósito: cabem em ~40 colunas (celular no a-Shell).
ESTADOS = {
    "simbolo": ("♪", "vira símbolo"),
    "curta": ("-", "curta: abaixo do mínimo"),
    "sem_end": ("!", "sem 'end' na linha anterior"),
    "intro": ("x", "abertura/fim da letra: ignorado"),
    "fim": ("x", "fim da letra: ignorado"),
    "sem_marcador": ("?", "lacuna longa sem marcador do Qobuz"),
}


# Cor de cada estado (constantes do projeto: ficam "" com a cor desligada).
COR_ESTADO = {
    "simbolo": GREEN,
    "curta": GRAY,
    "sem_end": YELLOW,
    "intro": GRAY_DIM,
    "fim": GRAY_DIM,
    "sem_marcador": MAGENTA,
}


def _p(cor, texto, negrito=False):
    """Pinta `texto`; com a cor desligada devolve o texto puro."""
    if not COLOR_ON or not (cor or negrito):
        return texto
    return f"{ANSI_BOLD if negrito else ''}{cor}{texto}{RESET}"


def _seg(ms):
    return f"{ms / 1000:.1f}".replace(".", ",") + " s"


def _tempo(ms):
    if ms is None:
        return "   --   "
    return f"{ms // 60000:02d}:{(ms % 60000) / 1000:05.2f}"


def _valido(start, end):
    return end is not None and start is not None and end > start


def classificar(lines, minimo_ms):
    """Percorre as linhas como o motor e devolve a lista de eventos.

    Evento de linha: ("linha", n, start, end, texto)
    Evento de pausa: ("pausa", estado, silencio_ms, onde_ms)
    Segue exatamente as regras de ``_qobuz_lines_to_lrc``.
    """
    eventos = []
    n = 0
    prev_end = None
    viu_linha = False
    pendente = False
    idx_marcador = None  # posição do evento de pausa ainda sem resolver
    for entry in lines:
        start, end = entry.get("start"), entry.get("end")
        texto = (entry.get("line") or "").strip()
        if start is None and not texto:
            if pendente or idx_marcador is not None:
                continue  # vários vazios seguidos contam como uma pausa
            if not viu_linha:
                eventos.append(("pausa", "intro", None, None))
            elif prev_end is None:
                eventos.append(("pausa", "sem_end", None, None))
            else:
                eventos.append(("pausa", "curta", None, None))  # resolvido adiante
                idx_marcador = len(eventos) - 1
                pendente = True
            if idx_marcador is None:
                idx_marcador = -1  # marcador já resolvido; evita duplicar
            continue
        if start is None:
            continue
        if pendente and idx_marcador is not None and idx_marcador >= 0:
            gap = start - prev_end
            if gap >= minimo_ms:
                eventos[idx_marcador] = ("pausa", "simbolo", gap, prev_end)
            else:
                eventos[idx_marcador] = ("pausa", "curta", gap, None)
        elif (
            idx_marcador is None
            and prev_end is not None
            and start - prev_end >= minimo_ms
        ):
            eventos.append(("pausa", "sem_marcador", start - prev_end, None))
        pendente = False
        idx_marcador = None
        viu_linha = True
        n += 1
        eventos.append(("linha", n, start, end, texto))
        if _valido(start, end):
            prev_end = end
        elif texto:
            prev_end = None
    if idx_marcador is not None and idx_marcador >= 0 and pendente:
        eventos[idx_marcador] = ("pausa", "fim", None, None)
    return eventos


def _texto_pausa(ev, minimo_ms):
    _, estado, gap, onde = ev
    sig = ESTADOS[estado][0]
    if estado == "simbolo":
        txt = f"{sig} PAUSA {_seg(gap)} -> símbolo em {_tempo(onde)}"
    elif estado == "curta":
        txt = f"{sig} pausa {_seg(gap)} -> curta (mín. {_seg(minimo_ms)})"
    elif estado == "sem_end":
        txt = f"{sig} sem 'end' na linha anterior"
    elif estado == "intro":
        txt = f"{sig} marcador na abertura (ignorado)"
    elif estado == "fim":
        txt = f"{sig} marcador no fim (ignorado)"
    else:
        txt = f"{sig} lacuna {_seg(gap)} sem marcador"
    return _p(COR_ESTADO[estado], txt, negrito=(estado == "simbolo"))


def _resumo(sig, texto, valor, estado=None, recuo=2):
    """Linha do resumo: rótulo com pontilhado e o número em destaque."""
    rotulo = " " * recuo + (_p(COR_ESTADO[estado], sig) + " " if sig else "") + texto
    visivel = recuo + (len(sig) + 1 if sig else 0) + len(texto)
    pontos = "." * max(1, 31 - visivel)
    cor = COR_ESTADO.get(estado, "") if valor else GRAY_DIM
    return f"{rotulo} {_p(GRAY_DIM, pontos)} {_p(cor, valor, negrito=bool(valor) and estado == 'simbolo')}"


def relatorio(lines, minimo_ms=None, so_pausas=False, rotulo="", largura=60):
    """Devolve (texto, lrc, concorda_com_o_motor)."""
    if minimo_ms is None:
        minimo_ms = lyrics_engine.MIN_PAUSE_DURATION_MS
    eventos = classificar(lines, minimo_ms)

    # O motor lê a constante do módulo em cada chamada: troca só durante ela.
    original = lyrics_engine.MIN_PAUSE_DURATION_MS
    lyrics_engine.MIN_PAUSE_DURATION_MS = minimo_ms
    try:
        lrc = LyricsEngine(session=object())._qobuz_lines_to_lrc(lines) or ""
    finally:
        lyrics_engine.MIN_PAUSE_DURATION_MS = original

    simbolos_motor = sum(1 for ln in lrc.splitlines() if SIMBOLO in ln)
    pausas = [e for e in eventos if e[0] == "pausa"]
    contagem = {k: sum(1 for e in pausas if e[1] == k) for k in ESTADOS}
    linhas = [e for e in eventos if e[0] == "linha"]
    sem_end = sum(1 for e in linhas if not _valido(e[2], e[3]))
    concorda = contagem["simbolo"] == simbolos_motor

    largura = max(40, min(largura, 78))
    barra = _p(GRAY_DIM, "=" * largura)
    traco = _p(GRAY_DIM, "-" * largura)
    out = [barra, _p("", "PAUSAS DA LETRA (QOBUZ)", negrito=True)]
    if rotulo:
        out.append(_p(GRAY, rotulo))
    out.append(barra)
    out.append(
        f"{_p('', 'Regra:', negrito=True)} símbolo se silêncio >= "
        f"{_p(YELLOW, _seg(minimo_ms), negrito=True)}"
    )
    out.append("       e a linha anterior tiver 'end'")
    out.append("       (o símbolo entra no fim do verso)")
    out.append("")
    out.append(_p("", "LEGENDA", negrito=True))
    vistos = set()
    for estado, (sig, desc) in ESTADOS.items():
        if sig in vistos:
            continue
        vistos.add(sig)
        out.append(f"  {_p(COR_ESTADO[estado], sig, negrito=(sig == '♪'))}  {desc}")
    out.append("")
    out.append(traco)
    out.append(_p("", f"{'Nº':>3} {'INÍCIO':<8} {'FIM':<8} TEXTO", negrito=True))
    out.append(traco)

    # Quais eventos mostrar (modo --so-pausas: pausa + linha antes e depois).
    mostrar = set(range(len(eventos)))
    if so_pausas:
        mostrar = set()
        for i, e in enumerate(eventos):
            if e[0] == "pausa":
                mostrar.update({i - 1, i, i + 1})
    anterior = None
    corte = largura - 22
    for i, e in enumerate(eventos):
        if i not in mostrar:
            continue
        if anterior is not None and i != anterior + 1:
            out.append(_p(GRAY_DIM, "    ..."))
        anterior = i
        if e[0] == "linha":
            _, n, start, end, texto = e
            texto = texto if len(texto) <= corte else texto[: corte - 1] + "…"
            fim_txt = f"{_tempo(end):<8}"
            fim_cor = GRAY if _valido(start, end) else YELLOW
            out.append(
                f"{_p(GRAY_DIM, f'{n:>3}')} {_p(GRAY, f'{_tempo(start):<8}')} "
                f"{_p(fim_cor, fim_txt, negrito=fim_cor == YELLOW)} {texto}"
            )
        else:
            out.append("    " + _texto_pausa(e, minimo_ms))
    out.append(traco)
    out.append(_p("", "RESUMO", negrito=True))
    out.append(_resumo("", "Linhas com tempo", len(linhas)))
    out.append(_resumo("", "Linhas sem 'end' válido", sem_end, "sem_end"))
    out.append(
        _resumo("", "Marcadores do Qobuz", len(pausas) - contagem["sem_marcador"])
    )
    out.append(
        _resumo(
            ESTADOS["simbolo"][0], "viram símbolo", contagem["simbolo"], "simbolo", 4
        )
    )
    out.append(_resumo(ESTADOS["curta"][0], "curtas", contagem["curta"], "curta", 4))
    out.append(
        _resumo(ESTADOS["sem_end"][0], "sem 'end'", contagem["sem_end"], "sem_end", 4)
    )
    out.append(
        _resumo("x", "abertura / fim", contagem["intro"] + contagem["fim"], "intro", 4)
    )
    out.append(
        _resumo(
            ESTADOS["sem_marcador"][0],
            "Lacunas sem marcador",
            contagem["sem_marcador"],
            "sem_marcador",
        )
    )
    veredito = (
        _p(GREEN, "OK", negrito=True)
        if concorda
        else _p(
            RED,
            f"DIVERGE (análise {contagem['simbolo']}, motor {simbolos_motor})",
            negrito=True,
        )
    )
    pontos = _p(GRAY_DIM, "." * 6)
    out.append(f"  Conferência com o motor {pontos} {veredito}")
    return "\n".join(out), lrc, concorda


def colorir_lrc(linha):
    """Realça uma linha do LRC: símbolo em verde, tempo em cinza."""
    if SIMBOLO in linha:
        return _p(GREEN, linha, negrito=True)
    fim = linha.find("]")
    if linha.startswith("[") and fim > 0:
        return _p(GRAY, linha[: fim + 1]) + linha[fim + 1 :]
    return linha


def _find_url_field(data):
    if not isinstance(data, dict):
        return None
    if isinstance(data.get("url"), str):
        return data["url"]
    for k, v in data.items():
        if "url" in k.lower() and isinstance(v, str):
            return v
    return None


async def main(args):
    from qobuz_dl.qopy import Client
    from qobuz_dl.utils import get_url_info

    url = args.link or input("Link da faixa do Qobuz: ").strip()
    if not url:
        return
    url = url.replace("open.qobuz.com", "play.qobuz.com")
    try:
        _tipo, item_id = get_url_info(url)
    except Exception:
        print("Erro: link inválido.")
        return

    home = os.environ.get("HOME", "")
    caminho = os.path.join(home, "Documents", "qobuz-dl", "config.ini")
    if not os.path.exists(caminho):
        caminho = os.path.join(home, ".config", "qobuz-dl", "config.ini")
    cfg = configparser.ConfigParser()
    cfg.read(caminho)

    def g(k):
        return cfg.get("qobuz", k, fallback="")

    client = await Client.create(
        g("email"),
        g("password"),
        g("app_id"),
        g("secrets").split(","),
        user_auth_token=g("auth_token"),
    )
    try:
        meta = await client.api_call("track/lyricsUrl", track_id=item_id)
        link = _find_url_field(meta)
        if not link:
            print("A API não devolveu letra para esta faixa.")
            return
        resposta = await client.session.request("get", link)
        linhas = resposta.json().get("original", {}).get("lines", [])
        if not linhas:
            print("Letra sem linhas sincronizadas.")
            return
        minimo = None if args.min is None else int(args.min * 1000)
        largura = shutil.get_terminal_size((60, 20)).columns
        texto, lrc, _ok = relatorio(
            linhas, minimo, args.so_pausas, f"Faixa {item_id}", largura
        )
        print(texto)
        titulo = "LRC GERADO" + (" (só linhas com símbolo)" if args.so_pausas else "")
        print("\n" + _p("", titulo, negrito=True))
        for ln in lrc.splitlines():
            if not args.so_pausas or SIMBOLO in ln:
                print(" ", colorir_lrc(ln))
    finally:
        close = getattr(client, "close", None)
        if close:
            await close()


def _args():
    ap = argparse.ArgumentParser(description="Diagnóstico das pausas ♪ ♪ ♪ do Qobuz")
    ap.add_argument("link", nargs="?", help="link da faixa do Qobuz")
    ap.add_argument("--min", type=float, metavar="SEG", help="silêncio mínimo a testar")
    ap.add_argument("--so-pausas", action="store_true", help="mostra só as pausas")
    # A cor é decidida em qobuz_dl.color (lê sys.argv); aqui só aceitamos a flag.
    ap.add_argument("--no-color", action="store_true", help="sem cores (ou NO_COLOR=1)")
    return ap.parse_args()


if __name__ == "__main__":
    asyncio.run(main(_args()))
