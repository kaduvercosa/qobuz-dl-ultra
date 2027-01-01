# qobuz-dl-ultra - arquitetura e comandos

Volte para a [skill do qobuz-dl-ultra](../SKILL.md). Confira no código
antes de confiar; o mapa detalhado, módulo a módulo, está na seção 3 do
[SKILL.md da raiz](../../../SKILL.md).

## Mapa de módulos (`qobuz_dl/`)

| Área | Onde | O que guarda |
| :--- | :--- | :--- |
| Entrada e CLI | `cli/`, `__init__.py`, `__main__.py` | comandos `qobuz-dl`/`qdl`, flags globais, códigos de saída |
| API e auth | `api/` | cliente Qobuz, OAuth/token, metadados remotos |
| Download | `downloads/`, `rede/` | transferência atômica com retomada, pool do núcleo, limites, pós-processamento |
| Tags e capas | `tags/`, `apple/` | escrita/retag, COMMENT 8 categorias, capa Apple/iTunes e reaproveitamento |
| Letras | `letras/` | provedores, LRC/TTML, tradução, retroativo `lyrics` |
| Biblioteca | `biblioteca/` | catálogo local, scan, dedup, relatórios, `organize` |
| Configuração | `configuracao/` | settings, perfis, caminhos por plataforma (a-Shell incluso) |
| Playlists | `playlists/` | descoberta, importação/exportação, sincronização |
| Terminal | `ui/` | painéis, árvore paralela, seletor prompt_toolkit, home/help |
| Auxiliares | `auxiliares/`, `nucleo/`, `compatibilidade/` | doctor, fila, Atalho, eventos/hooks, pontes para o ultra-core com reserva local |

Pontes/reservas locais para o núcleo (demora, diário de erros, COMMENT, plataforma etc.)
são por detecção de recurso e degradam sem erro com núcleo anterior fora
da faixa: ao adotar API nova do núcleo, mantenha ou aposente a reserva de
forma explícita, com teste dos dois caminhos.

## Comandos (referência em docs/COMANDOS.md)

```text
qdl                    # home (logo, versão, comandos em painéis)
qdl search             # busca interativa no catálogo
qdl dl <url>           # faixa, álbum, artista ou playlist
qdl lucky <termo>      # primeiro resultado
qdl tags [pasta]       # retag agrupado por álbum (diff só de slots)
qdl lyrics [pasta]     # letras retroativas (formato x local)
qdl organize           # reorganiza levando relacionados, com undo
qdl inspect <alvo>     # relatório de arquivo/pasta (navegador sem caminho)
qdl library / scan / stats / duplicates / cleanup
qdl sync-favorites / sync-playlist / import-playlist / export-playlist
qdl fila / adicionar "LINK" / retry   # fila única entre portas
qdl doctor             # diagnóstico (config, bancos, pasta, ferramentas, lixeira .Trash do a-Shell)
qdl config             # show/set/reset/path; reset é o assistente
qdl auth / logout      # estado e limpeza da sessão, sem expor segredo
qdl watch / update / completion / hooks
```

Toda porta vale igual: `qdl`, `qobuz-dl`, `python -m qobuz_dl` e o
delegado pelo `udl` mostram o mesmo nome, contam uma vez e organizam
igual, no direto, na fila, no retry e no Atalho. Flag nova se audita em
todos os modos que ela deveria afetar, inclusive retroativos e offline,
e chave de config nova entra no assistente, no `config`, no doctor e na
documentação na mesma fatia.

## Armadilhas conhecidas

- Biblioteca compartilhada com o tidal: `library.db` e sentinela são o
  mesmo formato nos dois; mudar um lado sem o outro quebra a mistura.
- Qualidade mostrada é `pedido → real`: só a real entregue depois da setinha;
  só o real aparece como do conteúdo, e pasta/nome são corrigidos após a
  sondagem sem sobrescrever destino existente.
- Só sincronizada é regra absoluta (master não lançada): plain
  nunca é gravada em nenhum modo/flag/existente/sidecar/campo/
  `UNSYNCEDLYRICS`; `only_synced_lyrics=false` antigo e
  `--no-only-synced-lyrics` legado não reabrem plain. Sem
  sincronizada nada de letra é gravado; plain existente só sai por
  upgrade seguro no mesmo destino escolhido. `lyrics_word_sync=false`
  é o padrão em todos os modos (ausência/exemplo/docs), `true`
  explícito preservado, tradução no mesmo timestamp. LrcRed:
  identidade forte composta vence duração divergente (2:12 contra
  2:28); sem ela, a tolerância recusa.
- Segredo de e-mail do canário/CI e provedor do changelog sem
  `MODEL_API_KEY` são do dono: workflow sem secret pula/avisa, nunca pede
  a chave no chat.
