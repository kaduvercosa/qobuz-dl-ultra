# Usar as fachadas da API Qobuz

`qobuz_dl.qopy.Client` agrupa as operações da API em quatro fachadas: `catalog`, `favorites`, `playlists` e `streaming`. As fachadas delegam aos métodos existentes do cliente. Autenticação, assinatura das chamadas, transporte HTTP, cache, retentativas e controle de taxa continuam centralizados em `Client`.

Os métodos legados permanecem disponíveis. Código existente pode continuar usando-os enquanto migra gradualmente para os namespaces.

## Criar e fechar o cliente

As chamadas de rede são assíncronas. Crie o cliente com `Client.create()` dentro de uma função assíncrona e feche-o ao terminar. `Client` também implementa o protocolo de gerenciador assíncrono.
Assinatura: `await Client.create(email, pwd, app_id, secrets, user_auth_token=None, force_english=True, **kwargs)`.

```python
import asyncio
import os

from qobuz_dl.qopy import Client


async def main() -> None:
    app_secrets = [
        secret
        for secret in os.environ["QOBUZ_APP_SECRETS"].split(",")
        if secret
    ]

    client = await Client.create(
        email=os.environ["QOBUZ_EMAIL"],
        pwd=os.environ["QOBUZ_PASSWORD"],
        app_id=os.environ.get("QOBUZ_APP_ID"),
        secrets=app_secrets,
    )
    try:
        result = await client.catalog.search_albums("Björk", limit=10)
        print(result.get("albums", {}).get("items", []))
    finally:
        await client.close()


asyncio.run(main())
```

O exemplo usa variáveis de ambiente apenas para demonstrar a origem dos dados. Adapte os nomes ao seu sistema de configuração e não grave senhas ou segredos no código-fonte.

Também é possível usar o cliente como gerenciador assíncrono depois de criá-lo:

```python
async def read_track(email, password, app_id, app_secrets):
    client = await Client.create(email, password, app_id, app_secrets)
    async with client:
        return await client.catalog.get_track("123456")
```

## Consultar o catálogo

Os métodos de busca retornam a resposta do endpoint, normalmente organizada por tipo de recurso (`albums`, `tracks`, `artists` ou `playlists`). Os métodos de metadados retornam o recurso correspondente.
Nos exemplos das seções de catálogo, favoritos, playlists e streaming, os trechos com `await` ou `async for` devem ser colocados dentro de uma função `async def`.

| Método | Uso | Retorno |
|---|---|---|
| `catalog.search_albums(query, limit=20)` | Buscar álbuns | Resposta da busca de álbuns |
| `catalog.search_tracks(query, limit=20)` | Buscar faixas | Resposta da busca de faixas |
| `catalog.search_artists(query, limit=20)` | Buscar artistas | Resposta da busca de artistas |
| `catalog.get_album(album_id)` | Ler metadados de álbum | Recurso do álbum |
| `catalog.get_track(track_id)` | Ler metadados de faixa | Recurso da faixa |
| `catalog.get_artist(artist_id)` | Ler álbuns do artista | Iterador assíncrono de páginas |
| `catalog.get_artist_tracks(artist_id, limit=20)` | Ler faixas de um artista | Lista de faixas, limitada por `limit` |
| `catalog.get_label(label_id)` | Ler álbuns do selo | Iterador assíncrono de páginas |
| `catalog.search_by_isrc(isrc)` | Procurar faixa por ISRC | ID da faixa ou `None` |
| `catalog.search_by_upc(upc)` | Procurar álbum por UPC | ID do álbum ou `None` |

`catalog.get_artist()` e `catalog.get_label()` são síncronos no sentido de que não recebem `await`. Eles retornam iteradores assíncronos de páginas. Cada página contém a resposta do endpoint, incluindo os álbuns daquela página.

```python
album_result = await client.catalog.search_albums("Björk", limit=10)
album = await client.catalog.get_album("123456")
track = await client.catalog.get_track("987654")
artist_tracks = await client.catalog.get_artist_tracks("24680", limit=30)

async for page in client.catalog.get_artist("24680"):
    for item in page.get("albums", {}).get("items", []):
        print(item.get("id"), item.get("title"))
```

O namespace `catalog` também oferece `get_label(label_id)`, que percorre páginas de álbuns do selo. Consuma-o com `async for`, assim como `get_artist()`.

## Ler e alterar favoritos

`favorites.list(fav_type="albums", limit=100, offset=0, strict=False)` lê uma página e retorna a resposta do endpoint. `fav_type` identifica a coleção, `limit` controla o tamanho da página e `offset` seleciona sua posição. Com o padrão `strict=False`, uma falha de leitura é registrada e o método retorna `{}`. Use `strict=True` quando uma resposta vazia não puder ser confundida com uma falha.

```python
page = await client.favorites.list(
    fav_type="tracks",
    limit=100,
    offset=0,
    strict=True,
)
tracks = page.get("tracks", {}).get("items", [])
```

`favorites.list_all(fav_type="albums", page_size=500, max_pages=400)` percorre todas as páginas e retorna `(items, reported_total)`. A coleta é estrita: erros de rede, respostas inválidas, paginação incompleta ou exceder `max_pages` geram exceção. IDs repetidos são descartados. O total é o valor informado pelo Qobuz quando disponível; pode ser `None` se a resposta não trouxer esse total.

```python
tracks, reported_total = await client.favorites.list_all(
    fav_type="tracks",
    page_size=250,
    max_pages=400,
)
```

Para escrita, `favorites.add_album(album_id)` e `favorites.add_track(track_id)` devolvem a resposta da API. `favorites.add(item_id, item_type)` também devolve a resposta e aceita `item_type="album"` ou `item_type="track"`; outros valores geram `ValueError`.

```python
await client.favorites.add_album("123456")
await client.favorites.add_track("987654")
await client.favorites.add("987654", "track")
```

Esses métodos alteram a conta Qobuz autenticada. Execute-os somente quando a aplicação tiver autorização para essa alteração.

## Listar e editar playlists

`playlists.search(query, limit=20)` é assíncrono e retorna a resposta da busca. `playlists.list(limit=100, playlist_type="owner", offset=0)` retorna uma página da resposta do Qobuz. `playlist_type` aceita `"owner"` ou `"subscriber"`; `limit` e `offset` controlam a paginação. A listagem filtra os itens pelo vínculo à conta autenticada. A resposta paginada contém um campo interno `_raw_count` usado pelo agregador; não dependa desse campo na aplicação.

```python
owned_page = await client.playlists.list(
    limit=50,
    playlist_type="owner",
    offset=0,
)
owned_items = owned_page.get("playlists", {}).get("items", [])
```

`playlists.list_all(playlist_type="owner", page_size=50, max_pages=100)` coleta todas as playlists e retorna `(items, observed_count)`. O contador é o número de itens únicos coletados. A paginação avança pelas linhas brutas retornadas pelo serviço, mesmo quando algumas são removidas pelo filtro de vínculo à conta.

```python
owned_playlists, count = await client.playlists.list_all(
    playlist_type="owner",
    page_size=50,
    max_pages=100,
)
```

`playlists.get(playlist_id)` retorna um iterador assíncrono de páginas das faixas da playlist. Não use `await` na chamada inicial; percorra o resultado com `async for`.

```python
async for page in client.playlists.get("playlist-123"):
    for track in page.get("tracks", {}).get("items", []):
        print(track.get("id"), track.get("title"))
```

`playlists.create()` retorna o ID da playlist criada ou `None` quando a criação falha. `playlists.add_tracks()` recebe uma lista de IDs, envia faixas em lotes de até 50 e retorna `True` se todos os lotes forem adicionados; retorna `False` se algum lote falhar.

```python
playlist_id = await client.playlists.create(
    name="Favoritas",
    description="Seleção pessoal",
    is_public=False,
)

if playlist_id is not None:
    added = await client.playlists.add_tracks(playlist_id, ["987654", "123456"])
```

As operações `create()` e `add_tracks()` alteram a conta. Não as execute como parte de uma consulta somente de leitura.

## Resolver URLs de áudio e letras

`streaming.get_track_url(track_id, format_id, force_segments=False)` retorna a resposta estruturada da resolução de áudio (não apenas uma string de URL). `force_segments=True` força o caminho segmentado existente. A operação exige uma assinatura ativa e pode propagar `NoActiveSubscriptionError` ou outros erros de resolução.

`streaming.get_lyrics_url(track_id)` retorna a resposta do endpoint de URL de letras.

```python
audio = await client.streaming.get_track_url(
    "987654",
    format_id=27,
    force_segments=False,
)
lyrics = await client.streaming.get_lyrics_url("987654")
```

## Migrar chamadas legadas

| Método legado em `Client` | Fachada equivalente |
|---|---|
| `search_albums(query, limit)` | `catalog.search_albums(query, limit)` |
| `search_tracks(query, limit)` | `catalog.search_tracks(query, limit)` |
| `search_artists(query, limit)` | `catalog.search_artists(query, limit)` |
| `get_album_meta(album_id)` | `catalog.get_album(album_id)` |
| `get_track_meta(track_id)` | `catalog.get_track(track_id)` |
| `get_artist_meta(artist_id)` | `catalog.get_artist(artist_id)` |
| `get_artist_tracks(artist_id, limit)` | `catalog.get_artist_tracks(artist_id, limit)` |
| `get_label_meta(label_id)` | `catalog.get_label(label_id)` |
| `search_by_isrc(isrc)` / `search_by_upc(upc)` | `catalog.search_by_isrc(isrc)` / `catalog.search_by_upc(upc)` |
| `get_favorites(...)` / `get_all_favorites(...)` | `favorites.list(...)` / `favorites.list_all(...)` |
| `add_favorite_album(...)` / `add_favorite_track(...)` / `add_favorite(...)` | `favorites.add_album(...)` / `favorites.add_track(...)` / `favorites.add(...)` |
| `search_playlists(query, limit)` | `playlists.search(query, limit)` |
| `get_user_playlists(...)` / `get_all_user_playlists(...)` | `playlists.list(...)` / `playlists.list_all(...)` |
| `get_plist_meta(playlist_id)` | `playlists.get(playlist_id)` |
| `create_qobuz_playlist(...)` / `add_tracks_to_qobuz_playlist(...)` | `playlists.create(...)` / `playlists.add_tracks(...)` |
| `get_track_url(...)` / `get_track_lyrics_url(...)` | `streaming.get_track_url(...)` / `streaming.get_lyrics_url(...)` |

Os aliases mantêm o comportamento dos métodos atuais. `get_artist()`, `get_label()` e `playlists.get()` continuam retornando iteradores assíncronos de páginas, portanto devem ser consumidos com `async for`.

## Testar as fachadas

Os testes unitários não fazem chamadas reais à API. Execute-os com:

```sh
pytest -q tests/unit/test_qopy_namespaces.py
```
