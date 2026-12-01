[← Voltar ao README](../README.md)

# Modo interativo, espaço em disco e cache

## 📱 Layout do modo interativo (celular, tablet e PC)

A interface interativa adapta tabelas e cartões à largura do terminal. Para
manter a experiência consistente entre um celular e um iPad, é possível
forçar o modo visual desejado:

```bash
qobuz-dl interactive --ui compact
qobuz-dl interactive --ui comfortable
```

`--ui auto` é o padrão e continua detectando a largura automaticamente.

Nas listas de resultados (álbuns, faixas, artistas, playlists) o layout muda
conforme a largura da tela:

| Largura | Layout | O que aparece |
| --- | --- | --- |
| a partir de ~90 colunas | **tabela** | todas as colunas, com bordas |
| abaixo disso (celular, tablet, janela média) | **cartão** | um cartão de duas linhas por item |
| só quando você pede (`interactive_layout = compacto`) | **compacto** | uma linha por item (título, artista, ano, qualidade curta) e, no rodapé, um painel de 3 linhas com os detalhes do item sob o cursor |

O compacto mostra bem mais resultados por tela que os cartões (num terminal
de 40 colunas, 7 itens em vez de 4). Para usá-lo (ou fixar outro layout), mude a opção
`interactive_layout` do `config.ini` (`auto`, `cartao`, `compacto` ou
`tabela`):

```bash
qobuz-dl config set interactive_layout compacto
```

Com `auto` (padrão), a tabela é usada quando cabe e o cartão nas demais
larguras, inclusive no celular. Menus simples (confirmações e filtros)
continuam sempre iguais.

## 🧭 Fluxo e atalhos do modo interativo

No modo interativo, itens repetidos são removidos automaticamente da fila.
O fluxo é rotativo: depois de adicionar resultados, `✅ Sim` inicia uma nova
pesquisa, `🏠 Menu inicial` permite escolher outra categoria sem perder a fila
e `❌ Não` leva à revisão final. Os submenus de favoritos e artistas também
oferecem retorno ao menu inicial; durante a pesquisa, `/menu` (ou `:menu`) faz
o mesmo e `/novo` começa outra busca na categoria atual. Dentro de qualquer
tabela ou cartão, `n` inicia nova pesquisa e `m` volta imediatamente ao menu
inicial, sem precisar navegar até o fim da lista. Ao explorar um artista, `b`
volta aos resultados de artistas; assim, o retorno do artista não é confundido
com o menu inicial.

Antes de iniciar o download, o programa mostra um resumo por tipo e permite
revisar a fila com nomes de artista/título, remover itens selecionados ou
cancelar a operação. Em qualquer lista de resultados, use `a` para ordenar
alfabeticamente (A-Z), `y` para ordenar por ano do mais novo ao mais antigo e
`Y` para inverter a ordem do ano. Nas listas de faixas, o ano aparece no lugar
da duração em todos os layouts. Discografias com mais de 20 álbuns também
exigem confirmação explícita antes de entrar na fila.

Duas opções do comando `interactive` (`i`, `fun`) mudam o fluxo:

- `-sd` / `--sort-date` ordena os resultados da busca por data de lançamento, do mais novo ao mais antigo (ou `interactive_sort_date = true` no `config.ini`).
- `-sq` / `--skip-quality` **não pergunta a qualidade** no fim da seleção e usa a de `-q` ou do `default_quality` (ou `interactive_skip_quality = true` no `config.ini`). Útil quando você sempre baixa na mesma qualidade.

## 💾 Verificação de espaço em disco

Em dispositivos com pouco espaço livre, a verificação é automática: o programa
estima o tamanho do álbum antes de começar e interrompe a operação com uma
mensagem clara quando o download não cabe. Para desligá-la em um ambiente com
quota ou montagem de disco incomum, use `--no-check-storage`:

```bash
qobuz-dl dl "https://play.qobuz.com/album/..." --no-check-storage
```

## ⚡ Cache de metadados e relatórios

Metadados de leitura da API podem ser reutilizados automaticamente por até 12
horas, reduzindo chamadas repetidas em playlists, discografias e sincronizações.
Tokens, credenciais e URLs assinadas nunca entram nesse cache. Para desativá-lo,
defina `QOBUZ_DL_DISABLE_METADATA_CACHE=1`; o caminho, TTL e limite também podem
ser ajustados com `QOBUZ_DL_METADATA_CACHE`, `QOBUZ_DL_METADATA_CACHE_TTL` e
`QOBUZ_DL_METADATA_CACHE_MAX`.

Durante o download, `.report.json` continua sendo atualizado a cada faixa, mas
o `report.html` só é regenerado ao finalizar o álbum. Isso reduz escrita e
processamento no iPad sem perder a retomada ou o diagnóstico incremental.
