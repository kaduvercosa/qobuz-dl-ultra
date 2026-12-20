# Fachadas da API Qobuz

`qobuz_dl.qopy.Client` agora também expõe operações agrupadas por domínio:
`client.catalog`, `client.favorites`, `client.playlists` e `client.streaming`.
São fachadas leves sobre os métodos já existentes. A autenticação, assinatura
Qobuz, transporte HTTP, cache, retentativas, controle de taxa e lógica de
playlist/download permanecem no `Client`.

Os métodos anteriores continuam disponíveis para compatibilidade. Por exemplo,
`client.search_albums(query)` e `client.catalog.search_albums(query)` usam a
mesma implementação. As fachadas delegam ao método atual em cada chamada.

```python
client = await Client.create(...)

albums = await client.catalog.search_albums("Björk", limit=10)
track = await client.catalog.get_track("123456")

page = await client.favorites.list("albums", limit=100, offset=0)
all_tracks, reported_total = await client.favorites.list_all("tracks")

owned = await client.playlists.list(playlist_type="owner")
followed = await client.playlists.list(playlist_type="subscriber")

stream = await client.streaming.get_track_url("123456", format_id=27)
```

`favorites.list_all()` e `playlists.list_all()` retornam pares com os itens e a
quantidade observada/total. `catalog.get_artist()` e `playlists.get()` preservam
o comportamento existente de retornar um iterador assíncrono de páginas; use
`async for page in ...` para consumi-los. Operações de escrita continuam
explícitas (`favorites.add_*`, `playlists.create()` e `playlists.add_tracks()`).

Os testes das fachadas são locais e não fazem chamadas de rede:

```sh
pytest -q tests/unit/test_qopy_namespaces.py
```
