# PARA TESTAR USE: python3 -m tests.manual.ver_traducao_musixmatch "ARTISTA" "TÍTULO" [opções]
"""Confere, numa faixa REAL, a tradução que o Musixmatch devolve.

Roda exatamente o que o download roda (`_fetch_musixmatch_lyrics`,
`_fetch_musixmatch_translation` e `mxm_traducao.verify`) e mostra, check a check,
por que a tradução seria aceita ou recusada. Não grava nada e não usa a conta do
Qobuz (só a rede do Musixmatch).

Use `--bruto` na primeira vez: ele imprime os NOMES dos campos que o Musixmatch
devolveu. O código lê `description`, `subtitle_matched_line` e
`selected_language`; se algum nome for diferente no seu caso, aparece aqui.

Opções:
  ARTISTA TÍTULO    obrigatórios
  --album NOME      ajuda o Musixmatch a achar a gravação certa
  --duracao SEG     duração da faixa em segundos (ajuda e confere o final da letra)
  --isrc CODIGO     ISRC da gravação (identifica a faixa exata; é o que o `lyrics` usa
                    primeiro). Rode com e sem para comparar o track_id e o resultado
  --idioma COD      idioma da tradução (padrão: pt)
  --debug           mostra os erros de rede/resposta que o programa normalmente esconde
  --bruto           mostra os campos crus da resposta (confere os nomes dos campos)
  --pares           mostra cada linha original e a tradução lado a lado
"""

import argparse
import json
import logging

from qobuz_dl.lyrics_engine import (
    LyricsEngine,
    has_lrc_timestamps,
    lrc_fits_duration,
    query_variants,
)
from qobuz_dl.settings import QobuzDLSettings

from qobuz_dl import mxm_traducao


def _sim(ok: bool) -> str:
    return "OK     " if ok else "FALHOU "


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("artista")
    ap.add_argument("titulo")
    ap.add_argument("--album", default=None)
    ap.add_argument("--duracao", type=float, default=None)
    ap.add_argument("--isrc", default=None)
    ap.add_argument("--idioma", default="pt")
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--bruto", action="store_true")
    ap.add_argument("--pares", action="store_true")
    args = ap.parse_args()
    if args.debug:
        logging.basicConfig(level=logging.WARNING)
        logging.getLogger("qobuz_dl").setLevel(logging.DEBUG)

    eng = LyricsEngine(settings=QobuzDLSettings(lyrics_translation_lang=args.idioma))
    try:
        dicas = {
            k: v for k, v in (("album", args.album), ("duration", args.duracao)) if v
        }
        # Mesmas tentativas do `lyrics`: ISRC (so na 1a variante), album+duracao,
        # sem dicas; cada variante limpa do nome (sem feat. etc.) repete as duas ultimas.
        texto = None
        for i, (artista, titulo) in enumerate(
            query_variants(args.artista, args.titulo)
        ):
            tentativas = [dicas, {}] if dicas else [{}]
            if args.isrc and i == 0:
                tentativas.insert(0, {**dicas, "isrc": args.isrc})
            for extra in tentativas:
                achou = eng._fetch_musixmatch_lyrics(artista, titulo, **extra)
                ok = has_lrc_timestamps(achou) and lrc_fits_duration(
                    achou, args.duracao
                )
                print(
                    f"  tentativa {artista!r} / {titulo!r} {sorted(extra)} -> "
                    f"{'LETRA' if ok else 'nada'}"
                )
                if ok:
                    texto = achou
                    break
            if texto:
                break
        meta = getattr(eng._mxm_local, "meta", None) or {}
        if not texto:
            print("Musixmatch não devolveu letra sincronizada para esta faixa.")
            print("Tente o artista como o Musixmatch cadastra (ex.: com o convidado:")
            print('"Kendrick Lamar & SZA") e use --debug para ver erros escondidos.')
            return 1
        linhas = mxm_traducao.parse_lrc(texto)
        print(
            f"Letra sincronizada: {len(linhas)} linhas | track_id={meta.get('track_id')}"
        )

        status = meta.get("status")
        permissao = mxm_traducao.status_allows(status, args.idioma)
        print(f"Status das traduções (servidor): {status}")
        print(
            "  -> o servidor "
            + {
                True: "diz que há tradução completa",
                False: "diz que NÃO há (ou está incompleta)",
                None: "não informou",
            }[permissao]
        )
        if not meta.get("track_id"):
            print("Sem track_id na resposta: não dá para pedir a tradução.")
            return 1

        data = eng._fetch_musixmatch_translation(
            meta["track_id"], mxm_traducao.lang_base(args.idioma)
        )
        pares = mxm_traducao.parse_translation_list(data)
        print(f"Traduções recebidas: {len(pares)}")
        if args.bruto and data:
            lista = (
                ((data.get("message") or {}).get("body") or {}).get("translations_list")
            ) or []
            print("Campos crus (primeiras 2 entradas):")
            print(json.dumps(lista[:2], ensure_ascii=False, indent=2))
        if not pares:
            print(
                "Nenhuma tradução utilizável (ou os campos têm outro nome: use --bruto)."
            )
            return 1

        v = mxm_traducao.verify(texto, pares, args.idioma)
        m = v.metricas
        print()
        print(f"{_sim(v.ok)}Resultado: {v.motivo}")
        if m:
            print(
                f"  cobertura        {m.get('cobertura', 0):.0%} ({m.get('linhas')} linhas)"
            )
            print(f"  iguais ao orig.  {m.get('iguais')}")
            print(f"  razão de tamanho {m.get('razao_tamanho', 0):.2f}")
            print(f"  alfabeto         {m.get('alfabeto')}")
            print(
                f"  idioma detectado {m.get('idioma_detectado')} (palavras comuns: {m.get('evidencia_idioma')})"
            )
            print(f"  servidor confirma idioma: {m.get('servidor_confirma_idioma')}")
            print(f"  linhas citadas que não estão na letra: {m.get('sobras')}")
        if args.pares:
            mapa = {mxm_traducao.normalize_line(p.original): p.texto for p in pares}
            print()
            for ln in linhas:
                if not ln.texto:
                    continue
                tr = mapa.get(mxm_traducao.normalize_line(ln.texto), "—")
                print(f"{ln.tag} {ln.texto}\n           {tr}")
        return 0 if v.ok else 2
    finally:
        eng.close()


if __name__ == "__main__":
    raise SystemExit(main())
