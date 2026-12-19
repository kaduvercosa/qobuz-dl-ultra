# PARA TESTAR USE: python3 -m tests.manual.listar_opcoes_musixmatch "ARTISTA" "TÍTULO" [opções]
"""Lista TODAS as gravações que o Musixmatch encontra para uma faixa.

Para cada opção mostra a gravação (artista, álbum, duração, ISRC), se tem letra
sincronizada, quantas linhas de tradução existem no idioma pedido e o veredito
das mesmas checagens que o programa usa. Assim você vê qual opção o programa
escolheria e quais alternativas existem (outra versão, ao vivo, remaster...).
Não grava nada e não usa a conta do Qobuz (só a rede do Musixmatch).

Opções:
  ARTISTA TÍTULO    obrigatórios
  --album NOME      ajuda a achar a gravação
  --duracao SEG     duração da SUA faixa: mostra a diferença de cada opção
  --isrc CODIGO     ISRC da SUA faixa: marca a opção que o ISRC escolhe
  --idioma COD      idioma da tradução (padrão: pt)
  --max N           quantas opções verificar a fundo (padrão: 8)
  --ver N           depois da lista, mostra a opção N linha a linha (original/tradução)
  --debug           mostra erros de rede/resposta normalmente escondidos

Cada opção verificada custa 3 consultas (letra, tradução e busca); por isso o
padrão é 8. Se o Musixmatch bloquear por excesso de consultas, espere e rode de novo.
"""

import argparse
import logging
import time
from typing import Any

from qobuz_dl.lyrics_engine import LyricsEngine, has_lrc_timestamps
from qobuz_dl.resilient_http import request_sync
from qobuz_dl.settings import QobuzDLSettings

from qobuz_dl import mxm_traducao

_BASE = "https://apic-appmobile.musixmatch.com/ws/1.1/"
_HEADERS = {
    "x-mxm-app-version": "10.1.1",
    "User-Agent": "Musixmatch/2025120901 CFNetwork/1404.0.5 Darwin/22.3.0",
}
_APP_ID = "mac-ios-v2.0"
_PAUSA = 0.4  # segundos entre opções (evita bloqueio por excesso de consultas)


_TOKEN_CACHE: dict[str, str] = {}  # um token por execução, mesmo com várias músicas


def _token(eng: Any) -> str | None:
    """Token anônimo do Musixmatch (o mesmo que o programa usa).

    O Musixmatch limita pedidos de token: por isso um token só é reaproveitado
    entre as músicas da mesma execução, e um pedido recusado é repetido com pausa.
    """
    if eng._mxm_token:
        return eng._mxm_token
    if _TOKEN_CACHE.get("token"):
        eng._mxm_token = _TOKEN_CACHE["token"]
        return eng._mxm_token
    for espera in (0, 4, 10):
        if espera:
            time.sleep(espera)
        r = request_sync(
            eng.session,
            "GET",
            f"{_BASE}token.get?app_id={_APP_ID}",
            headers=_HEADERS,
            timeout=8,
        )
        motivo = f"HTTP {r.status_code}"
        if r.status_code == 200:
            cab = (r.json().get("message") or {}).get("header") or {}
            if cab.get("status_code") == 200:
                token = r.json()["message"]["body"]["user_token"]
                eng._mxm_token = _TOKEN_CACHE["token"] = token
                return token
            motivo = f"status {cab.get('status_code')} ({cab.get('hint')})"
        print(f"  (Musixmatch recusou o token: {motivo})")
    return None


def _chamar(eng: Any, metodo: str, **params: Any) -> dict | None:
    """GET num método do Musixmatch; devolve o JSON se o cabeçalho disser 200."""
    token = _token(eng)
    if not token:
        print("  (sem token do Musixmatch)")
        return None
    params = {"format": "json", "app_id": _APP_ID, "usertoken": token, **params}
    r = request_sync(
        eng.session, "GET", _BASE + metodo, params=params, headers=_HEADERS, timeout=8
    )
    if r.status_code != 200:
        logging.getLogger("qobuz_dl").debug(f"{metodo}: HTTP {r.status_code}")
        return None
    data = r.json()
    cab = (data.get("message") or {}).get("header") or {}
    if cab.get("status_code") != 200:
        logging.getLogger("qobuz_dl").debug(
            f"{metodo}: status {cab.get('status_code')} ({cab.get('hint')})"
        )
        return None
    return data


# ---------------------------------------------------------------------------
# Leitura das respostas (sem rede: testado em tests/unit)
# ---------------------------------------------------------------------------
def parse_busca(data: Any) -> list[dict]:
    """Faixas de `track.search` -> lista de dicts com os campos que interessam."""
    try:
        itens = data["message"]["body"]["track_list"]
    except (KeyError, TypeError):
        return []
    out = []
    for item in itens or []:
        t = item.get("track") if isinstance(item, dict) else None
        if not isinstance(t, dict) or not t.get("track_id"):
            continue
        out.append(
            {
                "track_id": t["track_id"],
                "commontrack_id": t.get("commontrack_id"),
                "artista": t.get("artist_name") or "",
                "titulo": t.get("track_name") or "",
                "album": t.get("album_name") or "",
                "duracao": t.get("track_length"),
                "isrc": t.get("track_isrc") or "",
                "tem_sync": bool(t.get("has_subtitles")),
            }
        )
    return out


def letra_sincronizada(data: Any) -> str | None:
    """Texto LRC da resposta de `macro.subtitles.get` (None se não houver)."""
    try:
        sub = data["message"]["body"]["macro_calls"]["track.subtitles.get"]["message"]
        if sub["header"]["status_code"] != 200:
            return None
        lista = sub["body"]["subtitle_list"]
        return lista[0]["subtitle"]["subtitle_body"] if lista else None
    except (KeyError, TypeError, IndexError):
        return None


def metadados_traducoes(resp: Any) -> list[dict]:
    """Quem fez cada tradução e que sinais de qualidade o Musixmatch informa.

    Lê da resposta CRUA de `crowd.track.translations.get` os campos que o
    programa hoje ignora (autor, app, moderador, `effectiveness`, `confidence`...).
    """
    try:
        itens = resp["message"]["body"]["translations_list"]
    except (KeyError, TypeError):
        return []
    out = []
    for item in itens or []:
        t = item.get("translation", item) if isinstance(item, dict) else None
        if not isinstance(t, dict):
            continue
        out.append(
            {
                "linha": t.get("subtitle_matched_line") or t.get("matched_line") or "",
                "autor": str(t.get("user_id") or "?"),
                "app": str(t.get("app_id") or "?"),
                "moderador": bool(t.get("moderator")),
                "papel": ",".join(t.get("role") or []),
                "effectiveness": t.get("effectiveness"),
                "confidence": t.get("confidence"),
                "status": t.get("published_status_macro"),
                "data": str(t.get("last_updated") or t.get("created_date") or "")[:10],
            }
        )
    return out


def resumo_origem(meta: list[dict]) -> str:
    """Uma linha com o perfil de quem traduziu (para comparar as opções)."""
    if not meta:
        return ""
    autores = {m["autor"] for m in meta}
    apps = sorted({m["app"] for m in meta})
    mods = sum(1 for m in meta if m["moderador"])
    effs = [
        m["effectiveness"] for m in meta if isinstance(m["effectiveness"], (int, float))
    ]
    eff = f" | effectiveness média {sum(effs) / len(effs):.2f}" if effs else ""
    datas = sorted(m["data"] for m in meta if m["data"])
    quando = f" | {datas[0]}..{datas[-1]}" if datas else ""
    return (
        f"      origem: {len(autores)} autor(es) | app {', '.join(apps)} | "
        f"moderador em {mods}/{len(meta)}{eff}{quando}"
    )


def _mmss(seg: Any) -> str:
    try:
        seg = int(seg)
    except (TypeError, ValueError):
        return "?:??"
    return f"{seg // 60}:{seg % 60:02d}"


def linha_da_opcao(n: int, o: dict, duracao: float | None) -> str:
    """Uma linha da tabela (cabeçalho da opção)."""
    dif = ""
    if duracao and o.get("duracao"):
        dif = f" ({int(o['duracao']) - int(round(duracao)):+d}s)"
    marcas = " ".join(f"<{m}>" for m in o.get("marcas", []))
    return (
        f"[{n}] id={o['track_id']} {o['artista']} -- {o['titulo']} | {o['album']} | "
        f"{_mmss(o.get('duracao'))}{dif} | ISRC {o['isrc'] or '-'} {marcas}".rstrip()
    )


def resumo_da_opcao(o: dict) -> str:
    """Segunda linha: letra, tradução e veredito."""
    if not o.get("tem_sync_real"):
        return "      sem letra sincronizada"
    v = o.get("veredito")
    base = f"      letra {o['linhas']} linhas | traduções {o['traducoes']}"
    if v is None:
        return base + " | sem tradução para verificar"
    cob = v.metricas.get("cobertura")
    cob_txt = f" | cobertura {cob:.0%}" if cob is not None else ""
    estado = "OK    " if v.ok else "RECUSA"
    return f"{base}{cob_txt} | {estado} {v.motivo}"


# ---------------------------------------------------------------------------
# Coleta
# ---------------------------------------------------------------------------
def _marcar(opcoes: list[dict], track_id: Any, marca: str) -> None:
    for o in opcoes:
        if o["track_id"] == track_id and marca not in o["marcas"]:
            o["marcas"].append(marca)


def _escolha_do_programa(eng: Any, a: argparse.Namespace) -> dict[str, Any]:
    """track_id que o programa escolheria sem e com ISRC (mesmas tentativas do lyrics)."""
    achados: dict[str, Any] = {}
    dicas = {k: v for k, v in (("album", a.album), ("duration", a.duracao)) if v}
    for nome, extra in (("sem ISRC", dicas), ("com ISRC", {**dicas, "isrc": a.isrc})):
        if nome == "com ISRC" and not a.isrc:
            continue
        texto = eng._fetch_musixmatch_lyrics(a.artista, a.titulo, **extra)
        meta = getattr(eng._mxm_local, "meta", None) or {}
        if has_lrc_timestamps(texto) and meta.get("track_id"):
            achados[nome] = meta["track_id"]
        time.sleep(_PAUSA)
    return achados


def coletar(eng: Any, a: argparse.Namespace) -> list[dict]:
    """Todas as opções: busca por artista+título, busca livre e a escolha do programa."""
    opcoes: list[dict] = []
    vistos: set = set()
    buscas = [
        {"q_artist": a.artista, "q_track": a.titulo},
        {"q": f"{a.artista} {a.titulo}"},
    ]
    for params in buscas:
        data = _chamar(
            eng,
            "track.search",
            page_size=max(a.max, 10),
            page=1,
            s_track_rating="desc",
            **params,
        )
        for o in parse_busca(data):
            if o["track_id"] not in vistos:
                vistos.add(o["track_id"])
                o["marcas"] = []
                opcoes.append(o)
        time.sleep(_PAUSA)

    escolhas = _escolha_do_programa(eng, a)
    for nome, tid in escolhas.items():
        if tid not in vistos:  # a escolha do programa nem apareceu na busca
            vistos.add(tid)
            opcoes.insert(
                0,
                {
                    "track_id": tid,
                    "commontrack_id": None,
                    "artista": a.artista,
                    "titulo": a.titulo,
                    "album": "(fora da busca)",
                    "duracao": None,
                    "isrc": "",
                    "tem_sync": True,
                    "marcas": [],
                },
            )
        _marcar(opcoes, tid, f"escolha {nome}")
    return opcoes


def verificar(eng: Any, o: dict, idioma: str) -> None:
    """Preenche letra, traduções e veredito de uma opção (uma opção = 2 consultas)."""
    o["tem_sync_real"] = False
    data = _chamar(
        eng,
        "macro.subtitles.get",
        track_id=o["track_id"],
        namespace="lyrics_richsynched",
    )
    texto = letra_sincronizada(data)
    if not has_lrc_timestamps(texto):
        return
    o["tem_sync_real"] = True
    o["texto"] = texto
    o["linhas"] = len(mxm_traducao.parse_lrc(texto))
    resp = eng._fetch_musixmatch_translation(
        o["track_id"], mxm_traducao.lang_base(idioma)
    )
    o["meta"] = metadados_traducoes(resp)
    o["pares"] = mxm_traducao.parse_translation_list(resp)
    o["traducoes"] = len(o["pares"])
    o["veredito"] = (
        mxm_traducao.verify(texto, o["pares"], idioma) if o["pares"] else None
    )


def mostrar_opcao(o: dict) -> None:
    """Letra e tradução lado a lado, com quem traduziu cada linha."""
    mapa = {
        mxm_traducao.normalize_line(p.original): p.texto for p in o.get("pares", [])
    }
    autoria = {mxm_traducao.normalize_line(m["linha"]): m for m in o.get("meta", [])}
    for ln in mxm_traducao.parse_lrc(o.get("texto", "")):
        if not ln.texto:
            continue
        chave = mxm_traducao.normalize_line(ln.texto)
        tr = mapa.get(chave, "--")
        m = autoria.get(chave)
        quem = (
            f"   ‹{m['autor'][-6:]} {'mod ' if m['moderador'] else ''}"
            f"ef={m['effectiveness']}›"
            if m
            else ""
        )
        print(f"{ln.tag} {ln.texto}\n           {tr}{quem}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("artista")
    ap.add_argument("titulo")
    ap.add_argument("--album", default=None)
    ap.add_argument("--duracao", type=float, default=None)
    ap.add_argument("--isrc", default=None)
    ap.add_argument("--idioma", default="pt")
    ap.add_argument("--max", type=int, default=8)
    ap.add_argument("--ver", type=int, default=None)
    ap.add_argument("--debug", action="store_true")
    a = ap.parse_args()
    if a.debug:
        logging.basicConfig(level=logging.WARNING)
        logging.getLogger("qobuz_dl").setLevel(logging.DEBUG)

    eng = LyricsEngine(settings=QobuzDLSettings(lyrics_translation_lang=a.idioma))
    try:
        opcoes = coletar(eng, a)
        if not opcoes:
            print("O Musixmatch não devolveu nenhuma opção (use --debug).")
            return 1
        opcoes = opcoes[: max(a.max, 1)]
        print(f"{len(opcoes)} opção(ões) para {a.artista} -- {a.titulo}:\n")
        for n, o in enumerate(opcoes, 1):
            verificar(eng, o, a.idioma)
            print(linha_da_opcao(n, o, a.duracao))
            print(resumo_da_opcao(o))
            if o.get("meta"):
                print(resumo_origem(o["meta"]))
            time.sleep(_PAUSA)
        if a.ver:
            if not 1 <= a.ver <= len(opcoes):
                print(f"\n--ver {a.ver}: só existem opções de 1 a {len(opcoes)}.")
                return 1
            o = opcoes[a.ver - 1]
            print(f"\n=== Opção {a.ver} (id={o['track_id']}) ===")
            mostrar_opcao(o)
        return 0
    finally:
        eng.close()


if __name__ == "__main__":
    raise SystemExit(main())
