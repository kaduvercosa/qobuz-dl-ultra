[← Voltar ao README](../README.md)

# Biblioteca local: banco, catálogo e manutenção

## 🗄️ Gerenciamento de Banco de Dados e Biblioteca
A Edição Ultra inclui poderosos gerenciadores de biblioteca local para acompanhar seus downloads, evitar duplicatas e corrigir seus metadados retroativamente.

* **Sincronização Inteligente de Biblioteca (`--sync-db`):**
  Já possui uma biblioteca local de FLACs baixados? Não precisa começar do zero. Execute este comando para realizar uma *Busca Reversa* no seu diretório de downloads. O mecanismo escaneará seus arquivos existentes e os injetará automaticamente no banco de dados local para evitar downloads duplicados no futuro.

  ```
  python -m qobuz_dl --sync-db
  ```
  *(Nota: Você também pode especificar um caminho personalizado para escanear, ex.: `--sync-db "/caminho/para/suas/musicas"`)*

* **Sincronização Dinâmica de Playlists (`sync-playlist` / `sp`):**
  Playlists são entidades vivas. Em vez de baixar novamente uma playlist inteira toda vez que o autor adiciona uma nova música, aponte este comando para a sua pasta existente. Ele escaneará as tags locais, consultará a API do Qobuz e calculará o delta exato: baixando apenas as faixas ausentes, excluindo de forma limpa as removidas (junto com seus respectivos arquivos `.lrc`) e regenerando a ordem no `.m3u`.

  ```
  python -m qobuz_dl sp "URL_DA_PLAYLIST" -d "/caminho/para/sua/pasta/local"
  ```

* **Tagger Retroativo de Letras (`lyrics`):**
  Tem uma biblioteca de músicas local existente que não possui letras sincronizadas? O novo comando `lyrics` funciona como um mecanismo autônomo de metadados. Ele varre recursivamente qualquer diretório local, detecta arquivos FLAC/MP3 sem letras e as injeta de forma inteligente nos arquivos de áudio usando letras nativas do Qobuz (e quando disponível também injeta a tradução) tendo como Fallback o LRCLIB e a API do Genius sem baixar novamente nenhuma música.
  Atualmente o comando lê a pasta raiz configurada no ’config.ini’

  ```
  python -m qobuz_dl lyrics "/caminho/para/sua/pasta/local/de/musica"
  ```

  Por padrão os arquivos são processados **um de cada vez**. Para acelerar bibliotecas grandes use `--max-workers N` (ou `max_workers` no `config.ini`, o mesmo valor dos downloads): até **4 arquivos ao mesmo tempo** — acima disso o limite é 4, porque os provedores de letra (Musixmatch, LRCLIB, Genius) limitam requisições. O relatório final continua na ordem dos arquivos; só as linhas “Analisando” aparecem misturadas durante a execução.

  ```
  python -m qobuz_dl lyrics --max-workers 3 "/caminho/para/sua/pasta/local/de/musica"
  ```

* **Reorganização local da biblioteca (`organize`, alias `rename`):**
  Reaplica `folder_format` e `track_format` do `config.ini` aos arquivos já existentes, usando as tags locais e sem consultar o Qobuz ou alterar o áudio/tags. Se `PASTA` for omitida, usa `directory` do `config.ini`. Relacionados da faixa (mesmo nome: `.lrc`, `.txt`, `.missing.txt`, `.cue`, `.log`, `.nfo` e capa da faixa, caixa-insensível) acompanham e são renomeados junto. Quando a pasta inteira de um álbum muda para um destino único, os relacionados conhecidos do álbum (capa, sentinela `.streamrip.json`, `.report.json`/`report.html`, booklet, tracklist, playlist, arte em `Scans`/`Artwork`) também são levados, preservando subpastas e ativos da pasta-pai no multi-disco; desconhecido e lixo de sistema (`.DS_Store`, `Thumbs.db`, `.part`), link simbólico, álbum aninhado e arquivo na raiz da biblioteca ficam no lugar, com aviso, mantendo a pasta. Pasta esvaziada pela execução (e pais vazios até, sem incluir, a raiz) é removida com revalidação na hora — raiz, symlink e pasta vazia pré-existente alheia nunca são apagados — e o resumo separa acompanhantes da faixa × do álbum e pastas removidas/mantidas com o motivo. A pasta `Playlist` fica de fora por padrão e só entra com `--include-playlists`. Destinos que já existem não são sobrescritos: aparecem como conflito/pulado no resumo. Faixa que é link simbólico nunca é movida, e link apontando para faixa que moveria bloqueia o álbum para não quebrar o link — inclusive quando o alvo está grafado com caixa ou acento (NFC/NFD) diferente em volume que ignora a diferença (APFS), confirmado pela identidade da mesma entrada, sem confundir hardlink de outra pasta/nome. Ativo guardado em subpasta que reúne faixas de vários discos fica no lugar, com aviso, em vez de ir para o CD da última faixa (no modo achatado de vários discos ele continua indo para a raiz do álbum). No `--undo` entre volumes, link registrado em diário legado volta como link com o mesmo alvo, válido ou quebrado, nunca como cópia do alvo.

  **Faça a prévia primeiro.** `--dry-run` só lê e mostra o plano; `--show-files` detalha os caminhos relativos de cada arquivo:

  ```bash
  python -m qobuz_dl organize --dry-run "/caminho/para/sua/biblioteca"
  python -m qobuz_dl organize --dry-run --show-files "/caminho/para/sua/biblioteca"
  ```

  Confira os destinos e conflitos antes de executar. Faça uma **cópia independente da biblioteca**, fora da pasta que será reorganizada (em macOS/Linux, por exemplo: `cp -a "/caminho/Music" "/caminho/Music-backup-before-organize"`). O journal criado pela execução real serve para desfazer movimentações, mas **não é uma cópia de backup** dos arquivos. Ele é append-only (`journal.json` com o plano + `state.jsonl` com uma linha por movimento), então biblioteca grande organiza e desfaz rápido, e interromper no meio (fechar o app, por exemplo) não perde o registro: o `--undo` localiza cada arquivo onde ele realmente está.

  ```bash
  python -m qobuz_dl organize "/caminho/para/sua/biblioteca"  # executar após conferir a prévia e o backup
  python -m qobuz_dl organize --undo-list                            # listar execuções reversíveis
  python -m qobuz_dl organize --undo                                 # desfazer a mais recente
  python -m qobuz_dl organize --undo 20261028_211500                  # desfazer uma execução específica
  ```

  A reversão usa o journal da execução, restaura os arquivos, recria as pastas de origem removidas e limpa as pastas de destino criadas que ficaram vazias (journal antigo, sem esse registro, não apaga pasta nenhuma). Arquivos em conflito não são sobrescritos. `--no-undo` desativa o journal e não é recomendado. `--include-playlists` opta por processar também a pasta `Playlist`.

* **Correção Retroativa de Tags (`tags`):**
  Arquivos já baixados com tags erradas, incompletas ou no formato antigo? O comando `tags` varre a pasta **no dispositivo** (o banco de dados não é consultado), lê o ID Qobuz gravado em cada arquivo FLAC/MP3 e regrava as tags de metadados (artista, álbum, compositor, gênero, data, faixa/disco, ISRC, IDs, comentário técnico) exatamente como um download novo faria, respeitando as opções `no_*_tag` do `config.ini`. Letras (`.lrc`) não são alteradas. Você escolhe o formato dos campos multivalorados em cada execução; sem flag, vale o `multi_value_tags` do `config.ini`. Se nenhuma pasta for informada, o comando usa a pasta padrão do `config.ini` (a mesma dos downloads).

  O `tags` também **troca a capa embutida** pela versão em alta resolução da Apple/iTunes, usando as mesmas regras de validação dos downloads (UPC/ISRC primeiro, depois busca por texto com artista, álbum e título compatíveis). Quando a capa é trocada, a origem fica registrada no comentário da faixa (`Capa: Apple/iTunes`). Quando a Apple não tem uma correspondência segura, a capa que já estava no arquivo é preservada e o motivo aparece no log (por exemplo, `artista incompatível` ou `título completo da faixa incompatível`). O resumo final conta `Capas Apple embutidas`, `Capas Apple não encontradas` e `Falhas na etapa Apple`; os arquivos temporários de capa (`.apple-cover-*.jpg`) são apagados logo após cada arquivo.

  **Links em tags próprias.** Os links do `COMMENT` (Qobuz e Apple Music) também são gravados cada um numa tag, só com a URL: no FLAC `QOBUZ_APP_TRACK_URL`, `QOBUZ_APP_ALBUM_URL`, `QOBUZ_APP_ARTIST_URL` (link do artista principal, só quando o Qobuz informa o ID), `APPLE_MUSIC_TRACK_URL` e `APPLE_MUSIC_ALBUM_URL`; no MP3, frames `WXXX`. O `inspect` mostra os links no painel fechado `LINKS` e destrincha o `COMMENT` no painel próprio (cada parte na sua linha, rótulo em `accent_color`, links em linhas próprias): a URL quebra visualmente para a linha de baixo dentro do retângulo, sem vazar da borda e sem alargar o painel — cada segmento é um link OSC 8 com o endereço inteiro e o mesmo id, então o toque em qualquer pedaço abre o endereço inteiro; sem cor/TTY, sai inteira em texto puro para copiar e `inspect ARQUIVO --abrir qobuz|album|artista|apple|apple-album` abre o link direto no app (no a-Shell, pelo comando `open`). Assim a URL aparece inteira e dá para copiar ou abrir, mesmo em players que mostram só a primeira linha do comentário. O `COMMENT` continua com os links, as tags sempre acompanham ele (link que sai do comentário sai da tag) e `--no-link-tags` (ou `no_link_tags = true` no `config.ini`) desliga.

  **Diff das tags alteradas e títulos com sufixo de edição.**  
  Quando as tags de um arquivo mudam, o log lista logo abaixo de `↳ Tags: alteradas` exatamente o que mudou (`+` tag nova, `-` removida, `~ antes → depois`; no `COMMENT`, só as linhas que mudaram).  
  Se a capa atual é mantida, as linhas de capa do comentário (`Capa embutida:`/`Capa:`) são preservadas em vez de apagadas. Na busca por texto da Apple, sufixos que só indicam a edição do álbum — `(Bonus Track)`, `(Deluxe)`, `(Explicit)` — não impedem mais a correspondência (ex.: `Fim Do Mundo` ↔ `Fim do Mundo (Bonus Track)` em `LOBOS (Deluxe)`).  
  Marcadores de outra gravação — `(Ao Vivo)`/`(Live)`, `(Acoustic)`, `(Demo)`, `(Remix)`, `(Instrumental)` — continuam sendo rejeitados, a não ser que o álbum pedido seja do mesmo tipo (um álbum ao vivo na Qobuz aceita a faixa ao vivo da Apple).

  **Busca da capa dentro do álbum certo.** A busca por faixa não decide pelo primeiro resultado: quando ela não traz um candidato idêntico, o `tags` localiza o álbum pedido na Apple (mesmo artista, mesmo nome, mesmo tipo de versão), lista as faixas dele e confere a faixa lá dentro. Todos os candidatos de todas as etapas e países são avaliados e a capa só é escolhida no fim, preferindo o álbum de título idêntico ao pedido (ex.: `Lobos` em vez de `LOBOS (Deluxe)`). Só um candidato perfeito (artista, álbum e título idênticos) encerra a busca mais cedo. As respostas de álbum são reaproveitadas durante a execução, então um álbum inteiro não é consultado uma vez por faixa.

  **Capa só com certeza.** O `tags` só troca a capa embutida quando a Apple confirma a mesma gravação, na mesma versão e edição (números, parênteses, duração, posição, nº de faixas e a mesma arte da capa da Qobuz; veja `docs/FUNCIONALIDADES.md`). Não há mais decisão por maioria de faixas: cada faixa sem confirmação do álbum é avaliada sozinha, e sem prova a capa que já estava no arquivo é preservada. Os candidatos recusados ficam em `apple_cover_erros.json` (pasta de config) e o log diz `prova de identidade: ...` com o motivo.

  **O que alterar: só tags, só capas ou os dois.** Por padrão o `tags` faz as duas coisas. Para escolher:

| Opção | Tags | Capa | Consulta a Apple? |
|:--- |:--- |:--- |:--- |
| *(nenhuma)* ou `--both` | _regrava_ | _troca quando validada_ | _SIM_ |
| `--tags-only` | _regrava_ | _**não é tocada** (a embutida e as linhas de capa do comentário ficam como estão)_ | _**NÃO**_ |
| `--covers-only` | _**nenhuma tag é regravada** (nem links, nem `COVER_SOURCE`)_ | _troca quando validada e de resolução maior (só a origem/tamanho no trecho da capa do comentário)_ | _SIM_ |

  As três opções são excludentes entre si. Em `--tags-only` o log mostra `Modo: SOMENTE TAGS`, a linha `Capa` aparece como `não tocada` e o resumo omite as contagens da Apple.

  ```bash
  python -m qobuz_dl tags "/caminho/para/sua/pasta/local/de/musica" --multi-tags
  python -m qobuz_dl tags "/caminho/para/sua/pasta/local/de/musica" --no-multi-tags
  python -m qobuz_dl tags "/caminho/para/sua/pasta/local/de/musica" --tags-only
  python -m qobuz_dl tags "/caminho/para/sua/pasta/local/de/musica" --covers-only
  python -m qobuz_dl tags "/caminho/para/sua/pasta/local/de/musica" --both
  ```

  **Simular antes (`--dry-run`) e desfazer (`--undo`).** O `tags` reescreve muitos arquivos de uma vez, então há duas redes de segurança:

  * `--dry-run` **simula**: consulta o Qobuz e a Apple, grava numa cópia temporária de cada arquivo e mostra o diff real (`[simulação]`), sem tocar na sua pasta. O resumo final diz quantos arquivos *seriam* atualizados e quais campos mais mudariam.
  * Em toda execução de verdade, antes de gravar cada arquivo o `tags` guarda os **metadados originais** (tags e capa, byte a byte; o áudio nunca é copiado) em `<pasta do config>/tags_undo/`. São mantidas as 5 últimas execuções. `--no-undo` desliga o registro.

  ```bash
  python -m qobuz_dl tags "/caminho/para/sua/pasta/local/de/musica" --dry-run   # só mostra o que seria feito
  python -m qobuz_dl tags --undo-list                                            # execuções que dá para desfazer
  python -m qobuz_dl tags --undo                                                 # desfaz a mais recente
  python -m qobuz_dl tags --undo 20261013_190000                                 # desfaz uma execução específica
  python -m qobuz_dl tags --undo --dry-run                                       # simula o desfazer
  ```

  O `--undo` só restaura arquivos que continuam como o `tags` os deixou; se algum foi alterado depois por outro programa, ele é pulado e avisado (`--undo-force` restaura mesmo assim). O `--undo` não precisa de login. Um registro de capa pesa o tamanho das capas trocadas (guardadas uma vez por álbum).

  **Descobrir nomes com vírgula (`--suggest-names`).** Artistas como `Tyler, The Creator` ou `Crosby, Stills, Nash & Young` têm vírgula no nome e seriam separados em vários artistas. O comando varre a sua pasta, procura pares de nomes que *sempre* aparecem juntos (em pelo menos 3 arquivos) e imprime a linha pronta para colar no `config.ini`. Não grava nada nos arquivos e não precisa de login:

  ```bash
  python -m qobuz_dl tags "/caminho/para/sua/pasta/local/de/musica" --suggest-names
  ```

  **Escolha do modo.** Rodando o `tags` num terminal interativo, sem `--tags-only`, `--covers-only` ou `--both`, ele pergunta o que atualizar (tags e capas / só tags / só capas; Enter = tags e capas) -- depois de validar a pasta e fazer o login. `--quiet`, `--dry-run`, `--offline`, `--report`, JSON, Atalho, scripts, cron e pipes não perguntam e usam o padrão. Ctrl+C/EOF cancela sem gravar nada (o padrão nunca entra sem Enter), resposta inválida pergunta de novo e o vigia de demora fica pausado durante a pergunta.

  **Retomar e rodar só o que mudou (`--resume`, `--incremental`).** Em bibliotecas grandes uma execução pode levar horas e ser interrompida (CTRL+C, rede, bateria). O `tags` anota, por pasta e por modo, cada arquivo que terminou de processar:

  * `--resume` continua a última execução interrompida, pulando o que ela já tinha feito. Se a execução anterior terminou normalmente, avisa e processa tudo.
  * `--incremental` pula tudo o que já foi processado e não mudou desde então: só pega arquivos novos ou alterados por outro programa.
  * Sem nenhuma das duas, processa tudo de novo (é assim que se tentam outra vez as capas da Apple que não foram achadas). Arquivos com erro, falha de download ou de gravação da capa nunca são marcados e são tentados na próxima vez. A simulação (`--dry-run`) só lê esse estado, nunca grava.

  **Relatório da biblioteca (`--report`).** Para saber *onde* rodar o `tags` antes de rodá-lo, o comando varre a pasta (só leitura, sem login, sem rede) e gera um relatório com os problemas por álbum e por faixa: sem capa, capa pequena (< 500 px) ou não quadrada, sem ISRC, ID Qobuz ausente ou inválido, sem artista do álbum, sem data, sem número da faixa. É HTML por padrão (abre em qualquer navegador, com filtro por álbum); se o nome terminar em `.csv`, sai uma planilha:

  ```bash
  python -m qobuz_dl tags "/caminho/para/sua/pasta/local/de/musica" --report                  # relatorio_biblioteca.html
  python -m qobuz_dl tags "/caminho/para/sua/pasta/local/de/musica" --report problemas.csv
  python -m qobuz_dl tags "/caminho/para/sua/pasta/local/de/musica" --resume
  python -m qobuz_dl tags "/caminho/para/sua/pasta/local/de/musica" --incremental
  ```

  **Capa da Apple: regras extras.** A capa da Apple só substitui a atual se for maior *e* quadrada (tolerância de 3%); capas retangulares são mantidas e aparecem no resumo como `mantida (a da Apple não é quadrada)`. Se a capa nova passar do limite de 16 MB de um bloco FLAC, ela é recomprimida com o Pillow ou, se o Pillow não estiver disponível (como no a-Shell), com o `ffmpeg`.

* **Limpar Banco de Dados (`-p`, `--purge`):**
  Se você precisar recomeçar do zero, limpar seu histórico de downloads ou corrigir um estado corrompido, pode apagar instantaneamente o banco de dados local com um único comando.

  ```bash
  python -m qobuz_dl --purge
  ```

* **Estatísticas do Usuário (`stats`):**
  Curioso sobre seus hábitos de download? Este comando consulta instantaneamente seu banco de dados SQLite local para exibir estatísticas dos seus downloads, incluindo o número total de artistas únicos baixados e uma lista alfabética completa da sua biblioteca.

  ```bash
  python -m qobuz_dl stats
  ```

## 🗂️ Catálogo Local, Scan e Sync de Favoritos (novo na 2.6)

Inspirado no libsync, agora existe um catálogo local (`library.db`, ao lado do `config.ini`) que responde: *”o que eu tenho na conta vs. o que eu tenho no disco?”*.

```bash
qobuz-dl sync-favorites                  # mostra o diff (novos/removidos) e atualiza o catálogo
qobuz-dl sync-favorites --download-new   # baixa o que foi favoritado desde a última vez
qobuz-dl sync-favorites --download-missing --limit 20 -y
qobuz-dl sync-favorites --download-new --every 60   # modo contínuo (NAS/servidor)
qobuz-dl sync-favorites --dry-run        # só simula

qobuz-dl scan "/musica"                  # casa pastas do disco com o catálogo (offline)
qobuz-dl scan --dry-run --json rel.json  # classifica sem gravar e salva o relatório

qobuz-dl library                         # status do catálogo
qobuz-dl library --json                  # o mesmo em JSON (status, missing, list, history, reconcile)
qobuz-dl library review [PASTA]          # revisão local somente leitura: tags, capas, letras e limpeza
qobuz-dl library review [PASTA] --json   # detalhes completos em JSON
qobuz-dl library review [PASTA] --report # HTML/CSV, sem sobrescrever arquivo existente
qobuz-dl library review [PASTA] --duplicates --catalog # análises opcionais, também locais
qobuz-dl stats --json                    # estatísticas em JSON (--artistas inclui a lista de artistas)
qobuz-dl library missing                 # favoritos ainda não baixados
qobuz-dl library history                 # últimas sincronizações
qobuz-dl library reconcile [PASTA] [--fix] # sentinelas do disco ⇄ catálogo
qobuz-dl library reset-stuck             # destrava álbuns presos após um CTRL+C
qobuz-dl library unmark <ID>             # desmarca um álbum (e remove a sentinela)

qobuz-dl artists                         # tabela A-Z com checkbox; confirmar cria a playlist NOME EM MAIÚSCULAS
qobuz-dl artists --modo sorteio          # sorteia um artista; prioriza os que têm lançamentos pendentes
qobuz-dl artists --sem-sincronizar       # usa o catálogo local sem consultar o Qobuz
qobuz-dl --quiet artists --json          # exporta artistas seguidos em JSON para Atalhos

qobuz-dl doctor [--json]                 # diagnóstico: ambiente, config, keyring, bancos
qobuz-dl doctor --fix                    # corrige o seguro: chmod 600 no config.ini e cria a pasta de downloads

qobuz-dl config                          # mostra o config.ini (credenciais ocultas)
qobuz-dl config path                     # só o caminho do arquivo
qobuz-dl config get default_quality      # lê uma opção
qobuz-dl config set default_quality 27   # altera uma opção (mantém os comentários)
qobuz-dl config set --nova minha_opcao 1 # cria uma opção que ainda não existe
qobuz-dl config reset [-y]               # recria o config.ini (pergunta antes; -y pula)
qobuz-dl config completar               # acrescenta ao config.ini as opções que faltam (não altera as existentes)

qobuz-dl duplicates [PASTA]              # lista faixas repetidas e qual cópia ficaria
qobuz-dl duplicates [PASTA] --mover      # leva as sobras para PASTA/_duplicatas (não apaga)
qobuz-dl duplicates [PASTA] --desfazer   # devolve ao lugar o que o --mover tirou
qobuz-dl duplicates --historico          # faixas baixadas mais de uma vez (do histórico de downloads)
qobuz-dl duplicates [PASTA] --por-isrc  # também junta a MESMA GRAVAÇÃO em lançamentos diferentes (mesmo ISRC)
qobuz-dl duplicates [PASTA] --versoes   # só informa a mesma música em versões diferentes (remaster, ao vivo, deluxe...)

qobuz-dl cleanup [PASTA]                 # simula: .part abandonados e pastas vazias
qobuz-dl cleanup [PASTA] --apagar        # remove de verdade (--idade HORAS; padrão 24)

qobuz-dl sync-db [PASTA]                 # o mesmo que --sync-db
qobuz-dl watch [PASTA]                   # o mesmo que --watch (extra [watch])
```

**Como o `duplicates` decide que é a mesma música** (do mais seguro ao mais informativo):

| Critério | Certeza | O que o programa faz |
|---|---|---|
| Mesmo áudio (MD5 do FLAC) ou mesmo ID do Qobuz | alta | lista e, com `--mover`, tira a sobra |
| **Mesmo ISRC** (`--por-isrc`), a mesma gravação em outro lançamento | alta | lista e, com `--mover`, tira a sobra |
| Mesmo artista e título-base, ISRC **diferente** (`--versoes`): remaster, ao vivo, deluxe, acústica, remix... | só informa | **nunca move**: é outra gravação |

O ISRC é da gravação, então um remaster, uma versão ao vivo ou a versão "clean" têm ISRC próprio e não são tratados como repetidos. ISRC ausente ou mal formado (por exemplo `000000000000`) é ignorado e nunca agrupa arquivos. Título parecido sozinho nunca basta para mover nada. O `--mover` continua sem apagar: as sobras vão para `_duplicatas` e o `--desfazer` as devolve.

**`config`, `duplicates` e `cleanup` não pedem login nem rede.** O `config set` recusa credenciais (use `qobuz-dl auth -l`), confere o tipo do valor (true/false, número) antes de gravar e mantém o arquivo com permissão 0600. O `duplicates` nunca apaga: o `--mover` anota origem e destino no diário append-only `_duplicatas/.movidos.jsonl` antes de mover cada sobra (queda no meio continua desfazível) e compacta para `_duplicatas/.movidos.json` ao fim; o `--desfazer` lê os dois. Fica a cópia FLAC (antes de outros formatos), depois a maior. O `cleanup` só mexe em temporários (`*.part`, `*.atomic.tmp`...) parados há mais de 24 h e em pastas sem nenhum arquivo; áudio, capas, letras e relatórios ficam intactos. As flags antigas `-r`, `-sc`, `--sync-db`, `--watch` e `--find-duplicates` continuam funcionando.

**Saída em JSON.** `--json` funciona em `doctor`, `library`, `stats`, `config` e `duplicates`, e nesses casos as mensagens de progresso ficam em silêncio e o terminal recebe o JSON. Avisos e erros continuam aparecendo (no mesmo stream), então em caso de erro o resultado pode não ser um JSON válido: confira o código de saída antes de ler. Em `library`, `reset-stuck` e `unmark` recusam o `--json`, porque alteram o catálogo. O `scan --json ARQUIVO` é outra coisa: grava o relatório num arquivo. O `doctor --fix --json` devolve `{"correcoes": [...], "verificacoes": [...]}`.

**Referência completa.** [`docs/COMANDOS.md`](COMANDOS.md) lista todos os comandos, apelidos, opções, padrões e os códigos de saída (0 deu certo, 1 falhou no todo ou em parte, 2 uso errado). É gerada do próprio parser: `python tools/gerar_referencia.py`.

**Revisão de artistas.**  

`artists` abre uma TABELA no mesmo estilo do modo interativo (colunas ARTISTA, NOVOS, STATUS, CONFERIDO EM e PERFIL; linha atual com `➤` e fundo de destaque; `◇` pendente, `*` marcado agora, `✔` conferido, `↺` a desfazer; em tela estreita vira cartões).  

Teclado: setas/PgUp/PgDn/Home/End movem;  

**Espaço** (ou `x`) marca;  
**A** marca todos os pendentes visíveis (de novo, desmarca);  
**D** (ou →) abre a tela do artista;  
**O** abre o perfil no navegador (no a-Shell usa o comando nativo `open`);  
**S** alterna a ordem A-Z / novos primeiro;  
**/** busca (ignora acentos);  
**F** mostra só os pendentes;  
**Enter** confirma;  
**Q** sai (com marcados sem confirmar, pede um segundo `q`).  

Toque/clique: tocar no nome abre a tela do artista; tocar na caixa, no STATUS ou nas bordas marca; tocar em `[abrir]` abre o perfil.   

**Tela do artista:** mostra o estado, o link do perfil e a tabela dos lançamentos pendentes (LANÇAMENTO, TIPO, DATA, com rolagem), com `O` para abrir o perfil, Espaço para marcar e Esc/Q/← para voltar.  
**Confirmar:** cada artista marcado ganha no Qobuz uma playlist **vazia com o nome dele em MAIÚSCULAS** (por exemplo `SELENA GOMEZ`), pronta para você adicionar as músicas dele, e a conferência é gravada no banco junto com o id da playlist.  

A playlist é procurada primeiro pelo id guardado, depois pelo nome na conta, e só criada se não existir (sem duplicar; se a listagem falhar, confia no id guardado).  
Se a criação falhar, o artista continua pendente e marcado.  

**Desfazer:** Espaço num artista conferido o marca como `↺ A DESFAZER`; o Enter pede um segundo Enter para confirmar. Desfazer reabre a última conferência (a data anterior e os lançamentos que estavam pendentes voltam) e **não apaga** a playlist no Qobuz.  

**Marcações salvas:** as marcações ainda não confirmadas ficam em `artist_review_selection.json`, ao lado do `library.db`, e são restauradas se o a-Shell for encerrado (por exemplo ao abrir o Safari); sair com `q` descarta.  
Sem terminal interativo (ou se a tela falhar) volta o prompt de texto com a mesma tabela numerada (`o 4` abre, `m 1,3` confirma).   

Abrir um perfil não marca o artista automaticamente. O primeiro scan estabelece a data-base e não coloca toda a discografia histórica na fila. Ao confirmar um artista, a data-base avança; só lançamentos com data igual ou posterior a ela entram como novidades. Quando a API não informa uma data utilizável, a primeira observação posterior à data-base é usada como fallback.  
O modo `--modo sorteio` prioriza artistas com novidades pendentes e mostra a tabela de lançamentos (`o` abre, `m` confirma e cria a playlist); `--sem-sincronizar` usa o catálogo já salvo. A revisão não favorita álbuns.

**Atalho do iOS para Notas.**  

No a-Shell, a ação **Execute Command** (opção **In App**) pode executar `python3 -m qobuz_dl --quiet artists --json`.  

A saída é um objeto JSON `{"artists":[...]}` com ID Qobuz estável, nome e URL de cada artista; esse modo consulta os favoritos, sem varrer discografias.  
No Atalhos, use a saída em **Get Dictionary from Input**, leia a chave `artists` e acrescente novos itens com a ação **Append Checklist Item** do Notas.  
Para impedir duplicatas entre execuções, mantenha um registro persistente dos IDs já adicionados (por exemplo, em um arquivo de texto no iCloud Drive/Atalhos); compare pelo ID, não pelo nome, pois nomes não são únicos.  
Um registro recém-criado não reconhece automaticamente artistas que já estavam em uma nota antiga sem IDs.

LINK DO ATALHO: [CLIQUE AQUI](https://www.icloud.com/shortcuts/74bb82306a9e443f9687e37aae598c54)  

_No IOS, é necessário ter o [A-Shell](https://apps.apple.com/br/app/a-shell/id1473805438) instalado_

**Sincronizar a Nota com o banco.**  

`qobuz-dl artists --sincronizar-checklist [ARQUIVO]` lê a checklist do Apple Notas (linhas `- [x] Nome - [QOBUZ_ID:123] - URL`; sem ARQUIVO usa `tracklist-artists.txt` ao lado do `config.ini`) e imprime um único JSON.  
Só mexe no banco local: **não faz login nem usa a rede** e não cria playlists.  
Por padrão só **marca**: `[x]` na Nota de um artista ainda não conferido o marca no banco, e quem você já conferiu na tela do a-Shell continua conferido mesmo se a Nota ainda estiver `[ ]` (vem em `kept_verified`, para você marcar na Nota).  

Use `--espelhar` para a Nota mandar (reabre quem está conferido no banco e desmarcado na Nota).  
A regra de "conferido" é a da tela: tem data de conferência **e** nenhum lançamento novo pendente.  
Artista marcado `[x]` na Nota que ganhou lançamento novo **não** é remarcado (apagaria as novidades sem você ver); ele vem em `needs_review`, com `pending_count`, para o Atalhos desmarcar na Nota. `missing` traz as linhas, prontas para colar na Nota, dos seguidos que ainda não estão nela.  
`--atualizar-seguidos` atualiza antes a lista de seguidos pela API (esta variante exige login). Como a marcação grava a data-base do momento da sincronização, sincronize logo depois de conferir.

**Primeira vez com uma biblioteca grande:** rode `sync-favorites` (sem download) e depois `scan`, para marcar o que você já tem antes de usar `--download-missing`.

**Como o scan decide.** Ordem: tag `QOBUZALBUMID` → UPC (`BARCODE`) → nome exato normalizado → fuzzy. Só marca sozinho quando o match é único e a profundidade de bits e o número de faixas batem; qualquer dúvida (2 candidatos, faixas faltando, pasta `[INCOMPLETE]`, fuzzy) vai para revisão manual. Álbuns multi-disco (`CD 01`, `CD 02`) contam como um só. Pastas com tag de ID que não estão nos favoritos são *adotadas* (`--no-adopt` desativa).

**Sentinela.** Cada álbum baixado recebe um `.streamrip.json` (mesmo formato do libsync) com serviço, ID e faixas. Serve para reconstruir o estado após perder o banco e detectar pastas movidas. Desative com `--no-sentinel` ou `write_sentinel = false` no `config.ini` (útil em montagens somente-leitura).
