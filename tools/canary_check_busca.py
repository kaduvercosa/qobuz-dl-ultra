#!/usr/bin/env python3
"""tools/canary_check_busca.py -- verifica se login + busca de álbum +
metadata completa ainda funcionam contra a API real da Qobuz.

POR QUE ESSE CHECK, ALÉM DO canary_check.py
-----------------------------------------------
canary_check.py cobre o ponto mais frágil (extração de app_id/secrets do
bundle.js) SEM precisar de login -- ótimo, mas não é o único jeito da API
quebrar. Depois do login, a Qobuz ainda pode mudar o FORMATO da resposta
de busca/metadata (renomear um campo, aninhar diferente) sem que a
extração do bundle tenha nada a ver com isso. Esse check aqui exercita
esse segundo trecho: login real -> busca -> confere se os campos que o
downloader.py depende (id, title, artist.name, tracks.items) continuam
no lugar esperado.


Precisa de um user_auth_token real (QOBUZ_EMAIL/QOBUZ_TOKEN como variável
de ambiente -- o mesmo token que você cola na hora de configurar o app
normalmente, não uma senha; o fluxo real de login deste projeto usa
email+user_auth_token, com pwd="" fixo -- ver cli.py). Recomendo uma
conta separada só pra isso, não a sua principal.

Um detalhe pra não confundir alerta: se esse token expirar/for
revogado, este check falha por ISSO, não por mudança na API da Qobuz --
o problema vai aparecer como "login falhou" na mensagem, então já dá
pra distinguir sem precisar investigar mais.

Para não dar alarme falso por causa de UM álbum esquisito (sem faixas,
indisponível, só livreto), o check testa os primeiros resultados da busca
(até MAX_ALBUNS). Só falha se NENHUM deles trouxer os campos essenciais;
se só alguns falharem, apenas avisa. Quando falha, mostra os dados do
álbum (id, tracks_count, product_type, streamable) e repete a chamada
album/get com variantes de parâmetros (extra=tracks, limit/offset) para
indicar qual delas traz a lista de faixas de volta.

Uso: QOBUZ_EMAIL=... QOBUZ_TOKEN=... python tools/canary_check_busca.py
Saída: código 0 se tudo certo, código 1 (com mensagem clara) se algo
quebrou -- mesmo padrão do canary_check.py, pensado pra virar falha de CI.
"""

import asyncio
import os
import sys
from typing import Any

from qobuz_dl.qopy import Client

MAX_ALBUNS = 5

# Variantes da chamada album/get testadas quando a resposta vem sem faixas.
VARIANTES_ALBUM_GET: tuple[tuple[str, dict[str, Any]], ...] = (
    ("extra=tracks", {"extra": "tracks"}),
    ("limit=50, offset=0", {"limit": 50, "offset": 0}),
)


def _como_dict(valor: Any) -> dict[str, Any]:
    return valor if isinstance(valor, dict) else {}


def _campos_faltando(meta: dict[str, Any]) -> list[str]:
    """Nomes dos campos essenciais ausentes/vazios na metadata do álbum."""
    campos_essenciais = {
        "id": meta.get("id"),
        "title": meta.get("title"),
        "artist.name": _como_dict(meta.get("artist")).get("name"),
        "tracks.items": _como_dict(meta.get("tracks")).get("items"),
    }
    return [nome for nome, valor in campos_essenciais.items() if not valor]


def _resumo_album(album_id: Any, meta: dict[str, Any]) -> str:
    return (
        f"id={album_id!r}, tracks_count={meta.get('tracks_count')!r}, "
        f"product_type={meta.get('product_type')!r}, "
        f"release_type={meta.get('release_type')!r}, "
        f"streamable={meta.get('streamable')!r}"
    )


async def _testar_variantes(client: Any, album_id: Any) -> list[str]:
    """Repete album/get com parâmetros extras e diz qual traz tracks.items."""
    linhas: list[str] = []
    for rotulo, extras in VARIANTES_ALBUM_GET:
        try:
            meta = _como_dict(await client.api_call("album/get", id=album_id, **extras))
        except Exception as e:
            linhas.append(f"{rotulo}: lançou {type(e).__name__}: {e}")
            continue
        itens = _como_dict(meta.get("tracks")).get("items")
        if itens:
            linhas.append(f"{rotulo}: TROUXE {len(itens)} faixas")
        else:
            linhas.append(f"{rotulo}: continua sem tracks.items")
    return linhas


async def checar() -> list[str]:
    """Devolve uma lista de problemas encontrados (vazia = tudo ok)."""
    problemas: list[str] = []

    email = os.environ.get("QOBUZ_EMAIL")
    token = os.environ.get("QOBUZ_TOKEN")
    if not email or not token:
        return [
            "QOBUZ_EMAIL/QOBUZ_TOKEN não definidos -- configure os "
            "secrets no repositório (ver .github/workflows/canary.yaml)."
        ]

    try:
        client = await Client.create(
            email=email, pwd="", app_id="", secrets=[], user_auth_token=token
        )
    except Exception as e:
        return [
            f"Login falhou -- token inválido/expirado ou fluxo de auth quebrado: {type(e).__name__}: {e}"
        ]

    try:
        resultado: dict = {}
        try:
            resultado = await client.search_albums("The Beatles", limit=5)
        except Exception as e:
            problemas.append(f"search_albums() lançou {type(e).__name__}: {e}")
            return problemas

        albuns = (resultado or {}).get("albums", {}).get("items", [])
        if not albuns:
            problemas.append(
                "Busca de álbuns voltou vazia ou em formato inesperado -- "
                f"resposta bruta: {resultado!r}"
            )
            return problemas

        candidatos = [a for a in albuns if a.get("id")][:MAX_ALBUNS]
        if not candidatos:
            problemas.append(
                f"Item de álbum sem campo 'id' -- item bruto: {albuns[0]!r}"
            )
            return problemas

        # (album_id, metadata, campos faltando) de cada álbum testado.
        testados: list[tuple[Any, dict[str, Any], list[str]]] = []
        for item in candidatos:
            album_id = item["id"]
            try:
                meta = _como_dict(await client.get_album_meta(album_id))
            except Exception as e:
                problemas.append(
                    f"get_album_meta({album_id!r}) lançou {type(e).__name__}: {e}"
                )
                return problemas
            testados.append((album_id, meta, _campos_faltando(meta)))

        com_problema = [t for t in testados if t[2]]
        if not com_problema:
            return problemas

        if len(com_problema) < len(testados):
            # Alguns álbuns ok: provavelmente é o álbum, não a API. Só avisa.
            print(
                f"AVISO -- {len(com_problema)} de {len(testados)} álbuns "
                "testados vieram incompletos (a API parece estar ok):"
            )
            for album_id, meta, faltando in com_problema:
                print(f"  - {faltando} em {_resumo_album(album_id, meta)}")
            return problemas

        # Nenhum álbum trouxe os campos essenciais: alarme de verdade.
        album_id, meta, faltando = com_problema[0]
        problemas.append(
            f"Metadata do álbum veio sem os campos {faltando} -- a Qobuz "
            "pode ter mudado o formato da resposta. Chaves de nível "
            f"superior recebidas: {sorted(meta.keys())}"
        )
        problemas.append(
            f"{len(com_problema)} de {len(testados)} álbuns testados vieram "
            "sem os campos essenciais (os primeiros resultados da busca)."
        )
        problemas.append(
            f"Primeiro álbum com problema: {_resumo_album(album_id, meta)}"
        )
        variantes = await _testar_variantes(client, album_id)
        problemas.append(
            "Variantes de album/get testadas nesse álbum: " + "; ".join(variantes)
        )
    finally:
        await client.close()

    return problemas


def main():
    problemas = asyncio.run(checar())
    if not problemas:
        print("OK -- login, busca e metadata de álbum funcionando normalmente.")
        return 0

    print("FALHOU -- possível mudança na API da Qobuz:", file=sys.stderr)
    for p in problemas:
        print(f"  - {p}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
