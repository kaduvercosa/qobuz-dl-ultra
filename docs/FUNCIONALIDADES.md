[← Voltar ao README](../README.md)

# ✨ Funcionalidades

## 🎧 Mecanismo Audiófilo e de Metadados
* **Otimizado para Roon e DAP:**  
  Metadados, capas e letras são meticulosamente formatados para garantir integração perfeita e imediata com servidores Roon e Tocadores de Áudio Digital (DAPs).
 
* **Tagging Direto de URL do Álbum:**  
  Gera e incorpora automaticamente um link clicável direto `QOBUZ ALBUM URL` nos metadados da faixa (Vorbis Comments para FLAC, quadro `TXXX` para MP3).  
  Isso permite o acesso com um clique à página original do álbum no Qobuz diretamente de editores de tags como o Mp3tag ou reprodutores audiófilos compatíveis. Você pode opcionalmente desativar essa tag não padrão usando a flag `--no-album-url-tag` (ou `no_album_url_tag = true` no arquivo de configuração).
 
* **Letras Sincronizadas Prontas para o Roon:**  
  O mecanismo formata e incorpora dados `.lrc` com timestamps nos arquivos de áudio (Vorbis Comments `[LYRICS]`), para letras roláveis em players compatíveis. **Formato x local (desde a 2.8.3, publicada no PyPI em 2026-12-25):** `lyrics_format = lrc|ttml|ambos` e `lyrics_location = embutida|arquivo|ambos` independentes (flags `--lyrics-format`/`--lyrics-location`, assistente etapa 6, `config preferencias`), padrão `lrc`+`embutida` com a principal intercalada original/tradução no mesmo timestamp e sem campo `LYRICS-<LANG>` duplicado (`lyrics_translation_layout=juntas`, padrão de fato dos players; `separadas` opt-in com aviso -- nenhum player comum lê o campo, tradução invisível na maioria/Neutron só original, sidecar `.lrc` juntas, TTML tradução no cabeçalho, migração só com `--force` removendo só duplicata exata e preservando alternativa, compat `lyrics_separate_translation` com layout explícito vencendo; master não lançada); TTML opcional embutido (`LYRICS_TTML`) ou sidecar `.ttml`, `lyrics_word_sync=false` padrão em todos os modos (ausência = linha por linha; `true` explícito preservado, palavra por palavra só quando a fonte oferece e tradução no mesmo timestamp), destino fora da matriz nunca apaga existente, inválido é erro claro e o legado (`lyrics_ttml=true`, `lyrics`/`save_lrc`, `--no-lrc-files`/`--no-embed-lyrics`) migra sem quebrar config antiga. Retroativo `lyrics` completa destinos faltantes sem rede (undo cobre `.lrc`/`.ttml`); na `master` não lançada, `fetch_lyrics` nasce ligado, `lyrics_word_sync=false` é o padrão do exemplo e existente monolíngue sobe p/ bilíngue de timestamps iguais (tradução sincronizada de outra fonte ou conversão local de TTML/campo separado/sidecar, `--force` inclusive, sem rebaixar nem apagar destino fora da escolha), `tags` preserva `LYRICS_TTML`/`LYRICS-<LANG>`/COMMENT sem buscar letra e `organize` leva os dois sidecars com a faixa.
  **Só sincronizadas, regra absoluta (master ainda não lançada; 2.8.3 do PyPI inalterada):** plain nunca é gravada em nenhum modo/flag/destino/existente/sidecar/campo/`UNSYNCEDLYRICS`; `only_synced_lyrics=false` antigo e `--no-only-synced-lyrics` legado (aceito, sem efeito) não reabrem plain, e `config set`/preferências/assistente/`doctor` só mostram `true` efetivo. Sem sincronizada nada de letra é gravado e a existente não é apagada/rebaixada; plain existente só sai por upgrade seguro no mesmo destino escolhido (`tags` sozinho só sinaliza e aponta o `lyrics`). LrcRed: identidade forte composta (ISRC/UPC exato + título/versão + artista) vence duração divergente (2:12 contra 2:28); sem ela, a tolerância recusa.
  A cascata padrão é: Qobuz, LrcRed, BetterLyrics, BiniLyrics, Musixmatch, Unison, LyricsPlus, SimpMusic, LRCLIB, KuGou e Megalobiz. As fontes TTML podem trazer traduções associadas às linhas originais; quando há tradução no idioma configurado (`lyrics_translation_lang`, padrão `pt-BR` quando ausente; explícito preservado e nunca vencido pelo idioma da conta), o programa mantém temporariamente a primeira letra e continua procurando uma versão bilíngue em fontes compatíveis. A hierarquia é: tradução humana no alvo > automática opt-in no alvo > EN humana (reserva) > outra tradução > monolíngue; letra existente fora do alvo (ex.: `es+en`) sobe no `lyrics` sem `--force`, e `--force` nunca rebaixa. Quando disponível, mescla os textos nos mesmos timestamps e grava a letra bilíngue no áudio e no `.lrc`. `lyrics_word_sync=false` é o padrão em todos os modos (ausência, exemplo e docs; linha por linha, como o Neutron lê); só `--lyrics-word-sync`/`lyrics_word_sync = true` explícito preservado mantém timestamps por palavra quando disponíveis em TTML/LyricsPlus, com a tradução no mesmo timestamp da linha original, e `--no-lyrics-word-sync` desliga na sessão.
  **Escolher a fonte:** use `--provedor` no comando `lyrics` ou `dl`, por exemplo `qobuz-dl lyrics PASTA --provedor betterlyrics,lrclib`; também pode repetir a opção. Os nomes aceitos incluem `qobuz`, `lrcred` (alias `lrc-red`/`lrc.red`), `betterlyrics`, `binilyrics`, `lyricsplus`, `simpmusic`, `musixmatch`, `lrclib`, `unison`, `kugou` e `megalobiz`. `--lyrics-provider` é alias em inglês, e `lyrics_providers` configura o padrão no `config.ini`; a cascata mantém sua ordem interna, independentemente da ordem digitada. Uma busca restrita não cai para outras fontes.
  Com tradução pedida, Musixmatch pode fornecer tradução verificada, e Qobuz/TTML podem fornecer traduções já incorporadas. Traduções externas só são gravadas quando vêm sincronizadas e compatíveis; Tradução automática é opt-in desligado por padrão (`lyrics_auto_translation = true`, `--lyrics-auto-translation` ou no assistente, com padrão Não): usa o Google Tradutor web não oficial, as linhas da letra são enviadas ao Google e ela só entra quando nenhuma fonte traz tradução humana (motor no ultra-core, incl. LrcRed); o COMMENT marca `tradução automática` e o efeito depende do ultra-core novo (o publicado 0.9.2 ainda não tem o recurso). Para desligar a consulta de tradução do Musixmatch: `QOBUZ_DL_MXM_TRADUCAO=off`. SimpMusic precisa de um YouTube video ID que os metadados Qobuz normalmente não fornecem, então é ignorado sem esse campo. Genius é deliberadamente excluído: sua implementação do BitChord retorna texto sem timestamps, incompatível com a exigência deste mecanismo de letras sincronizadas.
 
* **Controle Amplo de Tags:**  
  O mecanismo de tags reformulado suporta metadados altamente detalhados de música clássica. Quase todas as tags podem ser ativadas/desativadas via argumentos de linha de comando (CLI).
 
* **Tradução Inteligente de Gêneros:**  
  Traduz automaticamente gêneros persistentes em francês (ex.: *Électronique*, *Bande Originale*) para o inglês padrão, garantindo que sua biblioteca permaneça consistente e pesquisável. O dicionário cobre a árvore de gêneros da loja do Qobuz em francês (61 entradas: jazz, clássica, trilhas sonoras, música do mundo, chanson etc.) e a busca ignora caixa, acento e pontuação, então "Jazz vocal", "jazz Vocal" e "Electronique" também são reconhecidos. Gêneros sem entrada ficam como vieram.
 
* **Tagging Nativo Multi-Artista / Multi-Valor e Análise Profunda de Intérpretes:**  
  Detecta e separa automaticamente artistas principais, participações especiais e extrai *todos* os compositores/letristas de strings de metadados complexas do Qobuz.  
  Com a nova flag CLI `--multi-tags`, o mecanismo divide inteligentemente metadados separados por vírgula em tags multi-valor discretas para FLAC (Vorbis Comments) e MP3 (ID3v2.4), garantindo interpretação impecável da biblioteca por players avançados como Roon, MusicBee ou Plexamp.
 
* **Suporte Nativo a ReplayGain:**  
  Extrai e incorpora automaticamente as tags `REPLAYGAIN_TRACK_GAIN` e `REPLAYGAIN_TRACK_PEAK` diretamente dos dados ocultos da API do Qobuz. Isso garante nivelamento de volume perfeito e não destrutivo de fábrica para tocadores de áudio digital (DAPs) de alta fidelidade e servidores audiófilos como o Roon.
 
* **Mecanismo Automático de Letras e Tagger Retroativo:**  
  Busca e injeta letras sincronizadas (`.lrc`) pelos provedores habilitados. Inclui o comando `lyrics` para escanear retroativamente e completar letras/traduções ausentes na biblioteca local sem baixar novamente o áudio. O modo `tags` também pode processar arquivos em paralelo: use `qobuz-dl tags --max-workers 3` ou configure `max_workers` no `config.ini` (limite efetivo de 3 workers; sem configuração, permanece sequencial).
 
* **Encartes Digitais Aprimorados (Digital Booklets):**  
  Compila automaticamente um arquivo `.txt` formatado com lista de faixas completa, duração, créditos detalhados, metadados e resenhas. Ao concluir, o mecanismo varre a pasta, remove as marcações de tempo dos arquivos `.lrc` e anexa as letras em texto puro de todo o álbum diretamente no encarte. “Goodies” oficiais em PDF também são baixados junto. **Agora você pode usar a flag `--booklet-only` para baixar exclusivamente esses arquivos de metadados, capas e PDFs, ignorando graciosamente todas as faixas de áudio pesadas.**
 
* **Correção do Campo de Compositor:**  
  Extrai meticulosamente cada compositor individual da string completa de intérpretes, acabando com o problema de metadados de compositores truncados ou “aleatórios”.
 
* **Formatação Inteligente de Datas:**  
  Padroniza as datas de lançamento em entradas únicas e limpas, evitando conflitos de tags duplicadas de ano/data em softwares de reprodução.
 
* **Modo Bit-Perfect & Purista:**  
  Desative completamente as tags de volume ReplayGain e Peak usando a flag CLI `--no-replaygain-tag` (ou `no_replaygain_tag = true` no config.ini). Isso garante que seus arquivos de áudio permaneçam estritamente bit-perfect e intocados por quaisquer instruções de nivelamento de volume via software, ideal para DACs de alta fidelidade e DAPs dedicados.

## 🚀 Mecanismo de Download Resiliente

* **Fila À Prova de Falhas:**  
  Tratamento avançado de exceções no nível da faixa. Se uma única faixa estiver bloqueada geograficamente ou ausente nos servidores (erro 404), o mecanismo a pula normalmente e continua baixando o restante do seu álbum ou playlist sem travar.
 
* **Recuperação e Sincronização de Banco de Dados:**  
  Inclui um mecanismo especializado `--sync-db` para restaurar entradas ausentes em seu banco de dados local escaneando suas pastas de música existentes.
 
* **Sincronização Bidirecional de Playlists (`sync-playlist`):**  
  Um poderoso mecanismo de espelhamento para playlists dinâmicas. Mantenha suas pastas locais perfeitamente sincronizadas com as alterações online (baixando novas faixas e excluindo de forma limpa as que foram removidas). **A v2.0.1 introduz a Lógica Inteligente de Pastas (Smart Folder Logic):**  
  Ao usar `-d .` ou caminhos genéricos, ele cria automaticamente uma subpasta com o nome da playlist, evitando a exclusão acidental de arquivos no seu diretório raiz.
  **Arquivos sem tag de ID Qobuz** (baixados por outra ferramenta ou por versões antigas) são reconhecidos pelo ISRC, ou pelo título e artista juntos, e não são baixados de novo. Esses arquivos nunca são excluídos pela sincronização: só os que têm a tag de ID e saíram da playlist vão para a lixeira.
 
* **Tabela Profissional de Faixas Ausentes:** Se o mecanismo de sincronização detectar faixas na sua playlist online que estejam ausentes no seu disco local, ele gera uma tabela ASCII limpa e colorida com Título, Artista e ID para fácil acompanhamento.
 
* **Faixa já baixada não baixa de novo:** a faixa é reconhecida pelo **ID do Qobuz** (registro no banco + tag `QOBUZTRACKID`/`QDL_TRACK_ID` + qualidade real do arquivo). Se já existe uma cópia em qualidade igual ou maior que a pedida (a máxima vale para qualquer pedido), ela é pulada, seja faixa avulsa ou playlist; só uma cópia de qualidade menor deixa baixar a melhor. No álbum, uma cópia melhor que a pedida (por exemplo 24-bit quando o pedido é CD) também é mantida, não baixada de novo. Arquivo movido ou renomeado dentro da biblioteca é achado pela tag. Faixa que está na biblioteca mas **não está no banco** (banco perdido, arquivo copiado de fora) também é reconhecida sozinha, sem `--sync-db`: o programa mantém um índice da biblioteca (`track_index.db`, ao lado do banco; só cache, pode apagar), lê as tags de tudo na primeira vez (avisa na tela) e depois só dos arquivos novos, e registra a faixa no banco. Se a faixa do disco está abaixo da qualidade pedida mas é a melhor que o Qobuz tem (por exemplo, pedido 24-bit/192 kHz e a faixa só existe em 24-bit/96 kHz ou CD), ela também é mantida. Para forçar um novo download use `--no-db`.
 
* **Busca Reversa Inteligente (Reverse Lookup):** Identifica automaticamente arquivos antigos lendo suas tags **ISRC** ou **UPC** e consultando a API do Qobuz para restaurar os IDs corretos no banco de dados.
 
* **Validação Inteligente Prévia de Configuração:** Introduzido na v2.0.3, um sistema de validação inteligente verifica as strings de formatação do seu `config.ini` antes de iniciar qualquer download. Se detectar uma variável não reconhecida, o mecanismo aborta o processo com segurança e usa `difflib` para sugerir inteligentemente a variável correta, evitando exceções `KeyError` silenciosas.

* **Download Segmentado e Remuxagem:** Contorna a limitação de velocidade (throttling) da CDN da Akamai com um mecanismo de download segmentado de alta velocidade e remuxagem automática via FFmpeg.
 
* **Download Multithread:** Downloads simultâneos de faixas para obtenção ultrarrápida de álbuns.
 
* **Interface Limpa para Multithreading:**  
  Alterna de forma inteligente para um sistema de registros estático e limpo exibindo tamanhos precisos de arquivo (MB) durante downloads concorrentes.  
  Isso evita falhas visuais no terminal e conflitos com o mecanismo de letras, enquanto preserva as barras de progresso animadas clássicas para downloads sequenciais (`—-delay`).
 
* **Recuperação de Terminal (Correção do Raw Mode):**  
  Corrigido um bug crítico de interface onde a interrupção do prompt de busca interativo (modo `fun`) com `CTRL+C` deixava o terminal do sistema operacional em um estado quebrado.  
  O mecanismo agora aciona com segurança uma saída graciosa do sistema, restaurando a disciplina de linha padrão do terminal.
 
* **Fallback Inteligente de Qualidade:** Reduz automaticamente para a próxima melhor qualidade disponível caso o nível solicitado seja restrito pelo servidor, garantindo que sua fila de download nunca trave.
 
* **Bypass de Autenticação:** Faça login com segurança usando o **Token de Autenticação** (Auth Token) do seu navegador caso a autenticação padrão por senha esteja bloqueada. Suporta perfeitamente contas Free e Studio.
 
* **Armazenamento Seguro de Credenciais (Keyring do SO):**  
  Diga adeus às senhas em texto puro. Os tokens de autenticação (Qobuz e Genius) são criptografados com segurança e armazenados nativamente no gerenciador de credenciais do seu sistema operacional (Windows Credential Manager, macOS Keychain ou Linux Secret Service).  
  **Recurso da Edição Ultra:** Suporte nativo para ambientes headless (NAS/Docker/WSL). Se o sistema não tiver um daemon de chaveiro seguro, a opção `disable_keyring` guarda o token em `credentials.json` (permissão 0600) ao lado do `config.ini` — nunca em texto puro no INI; proteja esse arquivo e não o compartilhe.
 
* **Camuflagem Anti-Banimento (Stealth Spoofing):**  
  WAFs (Web Application Firewalls) modernas bloqueiam requisições de API originadas de scripts headless. Este mecanismo conta com camuflagem criptográfica completa, injetando Client Hints exatos do Windows/Chrome (`Sec-Ch-Ua`, `Sec-Fetch-Site`) para tornar sua sessão indistinguível de um usuário legítimo navegando no Qobuz Web Player, reduzindo significativamente erros 403 e prevenindo banimentos de conta.
 
* **Playlists Sem Limites:** Supera as restrições da API do Qobuz paginando dinamicamente as requisições em blocos, permitindo que você enfileire e baixe playlists massivas sem o gargalo padrão de 50 faixas.
 
* **Retomada Inteligente (Sem Sobrescritas):** Detecta inteligentemente arquivos existentes no seu disco local e os ignora automaticamente. Se o download de uma discografia massiva for interrompido, ele é retomado instantaneamente sem desperdiçar tempo ou largura de banda baixando faixas existentes.
 
* **Mecanismo de Blacklist Anti-Spam:**  
  Filtre automaticamente lançamentos indesejados (“lixo”, como versões em Karaokê, covers instrumentais, álbuns de tributo) ao baixar discografias completas de artistas ou catálogos de gravadoras.  
  Você pode passar um arquivo `.txt` contendo suas palavras-chave personalizadas (ex.: `Karaoke`, `(Live)`, `Original Soundtrack`) pela flag CLI `-b` ou configurá-lo permanentemente no seu `config.ini`.  
  O mecanismo combina dinamicamente o título principal e as tags de versão, garantindo filtragem perfeita antes que um único byte de áudio seja baixado.
 
* **Download em Lote com Estado (Memória em Arquivo de Texto):**  
  Ao baixar filas massivas a partir de um arquivo `.txt`, o mecanismo atua como um banco de dados vivo. Ele valida URLs automaticamente e anexa uma tag `[DONE]` ao lado dos links concluídos diretamente dentro do arquivo de texto.  
  Se sua conexão cair ou você abortar o processo, basta rodar novamente o comando: o mecanismo pulará instantaneamente os links concluídos e continuará a fila exatamente de onde parou.
 
* **Geração Impecável de `.m3u`:** Gera automaticamente arquivos de playlist com caminhos relativos corretos. **A v2.0.1 apresenta um algoritmo robusto de correspondência em 4 etapas** (ID -> ISRC -> Título -> Nome do arquivo) que garante que o arquivo `.m3u` espelhe com precisão a ordem da API, mesmo quando as faixas não possuem prefixos numéricos em seus nomes.
 
* **Mecanismo de Correspondência O(1) Ultrarrápido:** O gerador de playlists agora utiliza indexação de dicionário de alto desempenho. Ele identifica arquivos locais instantaneamente, reduzindo o tempo de processamento de playlists grandes de segundos para milissegundos.

* **Arquivos Temporários Compatíveis com NAS e macOS:** Arquivos temporários de download agora usam um prefixo padrão `~tmp_` em vez de um ponto inicial. Isso impede que sistemas baseados em Unix (macOS, Synology SMB/Samba) apliquem permanentemente atributos de sistema “Oculto” aos seus arquivos de áudio, eliminando a necessidade de comandos de limpeza no terminal.

## 📁 Formatação Avançada e Armazenamento

O Qobuz-DL Ultra permite profunda personalização da estrutura da sua biblioteca usando variáveis.

-  **Suporte a Playlists Reais (Nativo):** Lida perfeitamente com playlists do Qobuz e Last.fm com uma lógica especializada projetada para organização de biblioteca (Resolve a issue #257).
 
-  **Estrutura de Pasta Plana (Flat):** Baixa automaticamente todas as faixas em um único diretório nomeado com o título da playlist, evitando a criação de dezenas de subpastas de álbuns dispersas.
 
-  **Nomenclatura Independente de Posição:** Arquivos de áudio são salvos de forma limpa (ex.: `Artista - Título.flac`) sem prefixos numéricos fixos. Essa abordagem padrão da indústria garante que, se a ordem da playlist mudar online, seus arquivos locais sejam reconhecidos instantaneamente, evitando downloads duplicados em massa.
 
-  **`.m3u` Inteligente Baseado na API:** A ordem de reprodução é garantida por um arquivo `.m3u` gerado dinamicamente que espelha com perfeição a sequência exata ditada pelos servidores do Qobuz, independentemente dos nomes físicos dos arquivos.
 
-  **Gerenciamento Inteligente de Capas:**  
  Elimina o bug de “Conflito de Capas”. O mecanismo gerencia dinamicamente as artes incorporadas, garantindo que cada faixa receba sua capa exclusiva correta sem deixar arquivos `cover.jpg` duplicados na pasta.
 
-  **Capas em Alta Resolução da Apple/iTunes:**  
  Antes de usar a capa do Qobuz, o programa procura a mesma capa na Apple/iTunes (até 10000×10000 px). A busca começa pelo **UPC** do álbum e pelo **ISRC** da faixa (identificadores exatos) e só depois cai para a busca por texto, que exige artista, álbum e título compatíveis.  
  Colaborações são reconhecidas (um álbum de `Cardi B` casa com `Cardi B & Bruno Mars` na Apple), e resultados de karaokê, tributo, instrumental, edições ao vivo ou deluxe diferentes do que você baixou são recusados: sem certeza, a capa do Qobuz é mantida. Se a versão maior passar de 16 MB, o programa desce em cascata (6000, 3000, 1200 e 600 px).  
  **Só troca com certeza.** Além do texto, o candidato da Apple precisa ser a mesma gravação na mesma versão: os **mesmos artistas** (`A1, A2, A3` na Qobuz = `A1, A2 & A3` na Apple, em qualquer ordem; faltar ou sobrar um artista recusa, exceto quando a Qobuz lista só o principal e a Apple acrescenta colaboradores), números iguais no título e no álbum (`Part 1` não vira `Part 2`, remaster de 2013 não vira o de 2019), mesmas palavras entre parênteses (`Radio Edit`, `Mono`, `Spanish Version`...), duração dentro de 3 s, mesma posição e mesmo número de faixas no álbum e a **mesma arte** da capa da Qobuz (comparação da imagem; precisa do Pillow, `pip install "qobuz-dl-ultra[covers]"`). Qualquer divergência mantém a capa original. O que foi recusado depois de passar pelo texto fica anotado em `apple_cover_erros.json` (pasta de config) com o motivo, e a próxima busca do mesmo pedido pula o candidato. `QOBUZ_DL_APPLE_COVER_MATCH=normal` volta ao comportamento antigo; `QOBUZ_DL_APPLE_COVER_ERROS=off` desliga o diário. A busca inteira tem teto total de 30 s (igual nos três programas; a linha viva mostra `teto de 30s (cai em Xs)`): vencido o teto, a capa da Qobuz entra avisada, com a origem no COMMENT, sem segurar tags nem lote. Ao lado dele, o diário que aprende (`diario_erros.json`, pasta de config) anota falha/sucesso/fallback de capa, letras e downloads por chave em hash (sem segredo nem URL assinada): fonte que falha repetido é pulada ou tem o prazo reduzido na próxima, sucesso limpa, erro novo aparece, nada rebaixa qualidade/letra/capa e `--force`/provedor explícito nunca são pulados. `QOBUZ_DL_DIARIO_ERROS=off` desliga (ou aponta outro arquivo); sem ela vale `ULTRA_DIARIO_ERROS`.
 
-  **Substituição de Modo de Álbum (`--playlist-as-albums`):**  
  *Novo recurso.* Se você usa playlists para buscar músicas específicas, essa flag ignora completamente a lógica de Pasta Plana. O mecanismo vai “explodir” a playlist, direcionando cada faixa para sua respectiva pasta de álbum original usando o seu `folder_format` padrão, mantendo os números de faixa originais e baixando a capa específica de cada álbum.
-  **Variáveis Poderosas:** `folder_format` e `track_format` agora suportam dezenas de novas variáveis (ex.: `{isrc}`, `{barcode}`, `{label}`, `{track_composer}`).
-  **Pasta só com o artista principal:** `{album_artist}`/`{artist}` no `folder_format` mostram só o 1º artista principal (compilação continua `Various Artists`, nome com vírgula fica intacto), no download e no `organize`; tags e nome do arquivo continuam com todos. Pasta existente não renomeia sozinha — `organize --dry-run` mostra antes.
 
*  **Tipo de Lançamento (`{release_type}`):** Identifica automaticamente a categoria de publicação a partir das APIs do Qobuz (ex.: `Album`, `EP`, `Single`), permitindo que você encaminhe dinamicamente downloads para subdiretórios ou use como prefixo de nomenclatura sem impor uma estrutura fixa.

```bash
  *Exemplo de Pasta (Subdiretório):* `folder_format = {release_type}/{album_artist} - {album_title}` ➔ `Album/Daft Punk - Discovery`
  *Exemplo de Pasta (Prefixo):* `folder_format = {release_type} - {album_artist} - {album_title}` ➔ `Single - Gorillaz - Silent Running`
```

- **Tag Explícita (`{explicit}` ou `{ExplicitFlag}`):**  
  `🅴` se a faixa tiver aviso parental no Qobuz; limpa fica vazia. Nome do arquivo (álbum, faixa, playlist e multi-disco) e `TITLE`/`TITLESORT` levam exatamente um `🅴` final se explícita — no arquivo depois dos sufixos de álbum/ID/ISRC — e nenhum se limpa, mesmo com `🅴`/`[E]` no título da API; `organize` é idempotente, o `tags` renomeia só o marcador (sidecars junto, referências conhecidas em `.m3u`/`.m3u8`/`.playlist_links.json` reapontadas e devolvidas no `--undo`; referência não migrável preserva o caminho; `--dry-run` mostra), o `tags --offline` reconcilia TITLE×advisory do próprio arquivo sem inventar nem rebaixar, e arquivo existente sem marcador com ID/ISRC conferido não baixa duplicado nem ocupa destino reservado por outra faixa. **Você pode aplicar isso permanentemente adicionando as variáveis ao seu arquivo `config.ini`, ou temporariamente via CLI usando as flags `-ff` e `-tf`.**

```bash
  *Exemplo de Pasta:* `folder_format = {artist} - {album} {ExplicitFlag}` ➔ `Eminem - The Eminem Show 🅴`
  *Exemplo de Faixa:* `track_format = {track_number} - {track_title} {ExplicitFlag}` ➔ `02 - Without Me 🅴.flac`
```
 
- **Tag de Versão do Álbum (`{version_tag}`):**  
  Adiciona automaticamente a versão do álbum (ex.: Live, Remastered, Deluxe Edition) ao nome da pasta ou faixa. Se o lançamento for uma edição padrão, a variável permanece completamente vazia, evitando espaços ou hifens indesejados.

```bash
  *Exemplo de Pasta (Padrão):* `folder_format = {album_artist} - {album_title}{version_tag}` ➔ `The Sunset Violent`
  *Exemplo de Pasta (Edição Especial):* `folder_format = {album_artist} - {album_title}{version_tag}` ➔ `The Sunset Violent - Live in Heidelberg`
```

- **Roteamento Multi-Disco:** Armazene lançamentos com múltiplos discos em um único diretório ou divida-os usando prefixos personalizáveis (ex.: `CD 01`).
  - **Tags em álbuns com vários discos:** por padrão `TRACKNUMBER` e `TRACKTOTAL` são por disco (ex.: 1 a 5 no disco 1 e 1 a 6 no disco 2), com `DISCNUMBER`/`DISCTOTAL` (e `TPOS` no MP3) gravados para o player dividir a lista por disco. Quem prefere a numeração seguida (1 a 11) usa `--continuous-track-numbers` nos comandos `dl` e `tags`, ou `continuous_track_numbers = true` no `config.ini`: `TRACKNUMBER` vai de 1 ao total do álbum e as tags de disco continuam gravadas. Vale para álbum, faixa avulsa e playlist (faixa avulsa e playlist consultam o álbum uma vez para saber a ordem; se a consulta falhar, aquela faixa fica por disco). O nome do arquivo dentro de `CD 01`/`CD 02` é sempre por disco (`CD 02/01 - Temporal`).
 
- **Geração Universal de Playlists:** Arquivos `.m3u` são rigorosamente codificados em UTF-8, garantindo 100% de estabilidade mesmo com caracteres Unicode complexos ou japoneses (Resolve a issue #304).
 
- **Substituição de Caracteres Legados (`legacy_charmap`):** Por padrão, a Edição Ultimate usa caracteres Unicode de largura total elegantes (ex.: `／`) para contornar com segurança as restrições de nomes de arquivos do SO sem perder a estética do título original. No entanto, puristas podem ativar a opção `legacy_charmap = true` no seu `config.ini` para forçar substituições padrão em ASCII (ex.: substituir `/` por `-` ou remover `?`), restaurando a convenção de nomenclatura clássica do qobuz-dl original.

## ❤️ Sincronização Nativa de Favoritos e Menu Interativo

Conecte perfeitamente seus hábitos de escuta móvel com sua biblioteca local offline. Em vez de copiar URLs manualmente, inicie o Modo Interativo (`fun`) para acessar sua conta pessoal do Qobuz com segurança e navegar pelos seus **Álbuns, Faixas, Artistas e Playlists Favoritos** diretamente do terminal.

* **Fluxo de Trabalho Sem Digitação:** Acesse sua biblioteca privada com um único clique sem nunca sair do terminal.
* **Download em Lote Massivo:** Use a `Barra de Espaço` para selecionar múltiplos lançamentos favoritos a partir da interface limpa e minimalista e enfileirar todos para download em segundos ou `t` para selecionar todos os itens de uma vez.
* **Filtro Inteligente de Lançamentos (Mecanismo Heurístico):** Ao buscar a discografia de um artista, o mecanismo executa um algoritmo heurístico local ultrarrápido para categorizar os lançamentos (Álbuns, EPs, Singles, Ao Vivo). Ele apresenta instantaneamente uma interface de caixas de seleção, permitindo filtrar singles ou compilações indesejados antes mesmo do início do download, economizando tempo e armazenamento.

## 🌉 Integração Inteligente com Last.fm e Modo Interativo

Conecte seu mundo do Last.fm ao Qobuz perfeitamente. Baixe suas playlists personalizadas e “Faixas Favoritas” (Loved Tracks) com facilidade.

Para evitar o download de músicas incorretas, este fork utiliza um **Algoritmo Matemático de Correspondência Difusa (Fuzzy Matching)**:
* **Aceitação Automática (> 75%):** Correspondências perfeitas são enfileiradas automaticamente.
* **Pulo Automático (< 60%):** Faixas completamente erradas são ignoradas automaticamente.
* **Seleção Interativa (60% - 74%):** Para correspondências limítrofes, o mecanismo pausa e ativa um prompt interativo permitindo que você aprove ou rejeite manualmente a faixa (`[y/n]`).

## 🛡️ Gerenciamento de Pastas À Prova de Falhas e Retomada Inteligente
Diga adeus a bibliotecas desorganizadas e downloads corrompidos. O baixador agora conta com um sistema dinâmico de 3 estágios de estado de pasta para manter sua biblioteca perfeitamente organizada:
* **`[IN PROGRESS]`**: Pastas são marcadas enquanto o download está em andamento.
* **`[INCOMPLETE]`**: Se você abortar o processo (tratamento suave de `CTRL+C`) ou se algumas faixas forem puladas (ex.: bloqueio regional ou indisponibilidade), a pasta é marcada com segurança como incompleta. 
* **Estado Limpo (Clean State)**: Somente quando um álbum for baixado com **100% de sucesso** a pasta será renomeada para seu estado final limpo (ex.: `Artista - Álbum`).

*Nota: baixar de novo o mesmo álbum retoma na mesma pasta `[INCOMPLETE]`/`[IN PROGRESS]` (variantes de caixa/espaço e tag de qualidade antiga incluídas), sem duplicar nem rebaixar o áudio já entregue: faixa existente completa tags, capa embutida e letra no mesmo arquivo, a faltante baixa, e o marcador só sai quando tudo completa -- falha mantém `[INCOMPLETE]`. O `retry` refaz só o pendente/parcial e completa as existentes da pasta incompleta.*

## 🖥️ Cross-platform (a partir da 2.7.12)

Fatia que entra na 2.7.12: Windows, macOS, Linux, iOS/a-Shell e Termux com as mesmas regras — orçamento de caminho (total 260 no Windows, componente em 255 bytes, colisão de caixa/NFC-NFD com sufixo ` (2)`), terminal UTF-8/VT no Windows, SIGTERM com a mesma limpeza do Ctrl+C (143), notificação de fim só opt-in (`dl --notificar`), `dl --abrir-pasta`, `completion powershell`, `hooks exemplos`, Termux com destino padrão em `~/storage/shared/Download/Qobuz Downloads`, `doctor` expandido, `config backup` sem segredos e `library exportar-favoritos` em JSON. CI em Ubuntu Python 3.10–3.15 e Windows 3.10/3.13 a cada PR/push; macOS 3.10/3.13 só no semanal/manual (decisão de 2026-12-22, fila escassa do GitHub). Detalhes em [`CROSS-PLATFORM.md`](CROSS-PLATFORM.md).

## TITLESORT/ALBUMSORT exatos (na `master` ainda não lançada; PyPI segue 2.8.3)

`TITLESORT` é cópia exata do `TITLE` final (versão e 🅴 inclusos) e `ALBUMSORT` cópia exata do `ALBUM` final, sem código de ordenação próprio: player que trata "Die" como artigo alemão ordenava "Die On This Hill" na letra O. Download (sequencial/paralelo/fila/`retry`/delegado/Atalho), `--tag-only` e `tags` retroativo de catálogo e local/offline gravam/corrigem os dois (FLAC a própria chave, MP3 `TSOT`/`TSOA`, M4A da sessão `sonm`/`soal`; legado `TXXX:`/freeform migra e sai), catálogo sem título/álbum copia o local que fica, vazio nunca apaga, toggle de título remove o sort junto, `--dry-run` mostra sem gravar, `--undo` restaura e o `--incremental` refaz o já pronto (versão do progresso subiu). `ARTISTSORT`/`ALBUMARTISTSORT` inalterados, sem mudança visual.

## COMMENT com endereço fixo

Cada linha do COMMENT mora num slot do registro de categorias 01 ORIGEM, 02 QUALIDADE, 03 FAIXA, 04 LINKS DO SERVIÇO, 05 LINKS EXTERNOS, 06 CAPA, 07 LETRA e 08 NOTAS. O cabeçalho da categoria aparece só no painel do `inspect` e no diff do `tags` — uma vez por categoria e por lado, só com os slots que mudaram, link inteiro nunca cortado e reordenação pura explicada numa linha só (desde a 2.8.1) (na tag vão as linhas de sempre, em ordem canônica, com a coluna de rótulos fixa); slot vazio colapsa e a nota do usuário fica sempre no fim. Sem valor novo, capa, letra, links Apple e nota antigos são mantidos; o `tags` retroativo força a ordem canônica mesmo quando só reordena. Formatos antigos (`Cover:`, MP3 separado por ` | `) são reconhecidos pelo slot.

- **Aviso de demora (a partir da 2.8.0):** linha viva aos 5 s, espera conhecida ≥ 4 s imediata com contagem, permanente `[!]` aos 30 s e ≤ 1/min, resumo ≥ 30 s, agregado no paralelo, `sem dados há Xs` na barra, estreita/JSON/quiet/NO_COLOR/Atalho respeitados, sem token/URL com código e sem thread nova (a-Shell). `QOBUZ_DL_DEMORA=off|quiet|json`. No terminal, download/fila/`retry` sem heartbeat do modo intercalado na árvore paralela (heartbeat é só do Atalho); espera real de dentro continua avisando. O anel do Atalho é cumulativo na rodada (fila/`retry`/delegado somam offset, nunca zeram entre links), p/ o a-Shell não rejeitar `done` menor e o iOS não cancelar por timeout (desde a 2.8.1 publicada no PyPI em 2026-12-25).
- **Resumo do Atalho sempre nomeado (a partir da 2.8.0):** o texto final do `--atalho` nomeia cada item `Artista — Título` (playlist: o nome dela) — faixa avulsa direto, álbum, playlist e vídeo delegado, fila `adicionar`/`baixar`, `retry` e delegado pelo `udl`, em sucesso/parcial/falha/já existia; faixa avulsa nunca sai só como contagem agregada. Vídeo delegado conta como vídeo (`1 vídeo`, `1 novo`), nunca como faixa — inclusive vídeo dentro de álbum/playlist misto, que conta separado das faixas; o mesmo vídeo repetido em formas diferentes do link (inicial, pendente ou falho do retry) baixa uma vez só e aparece uma vez no resumo, e o destino pedido no item (`-d PASTA`) vai para o programa dono, que monta a pasta artista/álbum dentro dele. Só o resumo total em texto puro (sem barra/log/JSON/ANSI vazando). Banner ao vivo escalonado (desde a 2.8.1) e ordenado desde a 2.8.2 (publicada no PyPI em 2026-12-25): buffer por item — faixa ou vídeo, mesma numeração geral `[NN/TT]` — um item completo por vez na ordem total do álbum/playlist/fila, 1 s por tela de nome + etapa inteira em ≤ 32 (`[01/10] Nome - Download` → Capa → Letra → provedor + sincronizada numa tela só (`LRCRED - sincronizada`; com tradução, `Musixmatch sync/tradução`; sem letra, `Sem letra`) → Tags → Pronta/Falha), sem intercalar no paralelo nem travar o download, nome cortado, % só no Download sequencial, nenhuma etapa descartada por atraso, anel/heartbeat independente do buffer.
