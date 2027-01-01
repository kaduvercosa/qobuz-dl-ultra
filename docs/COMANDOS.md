# Referência de comandos

> Gerado por `python tools/gerar_referencia.py` a partir de `qobuz_dl/commands.py`.
> **Não edite à mão**: mude o parser e gere de novo.

Para a ajuda completa de um comando no terminal: `qobuz-dl <comando> --help`.

## Índice

- [`search`](#search)
- [`dl`](#dl)
- [`import-playlist`](#import-playlist)
- [`export-playlist`](#export-playlist)
- [`tidal-login`](#tidal-login)
- [`tidal-logout`](#tidal-logout)
- [`lucky`](#lucky)
- [`lyrics`](#lyrics)
- [`tags`](#tags)
- [`sync-playlist`](#sync-playlist)
- [`stats`](#stats)
- [`inspect`](#inspect)
- [`auth`](#auth)
- [`logout`](#logout)
- [`retry`](#retry)
- [`sync-favorites`](#sync-favorites)
- [`artists`](#artists)
- [`scan`](#scan)
- [`library`](#library)
- [`organize`](#organize)
- [`doctor`](#doctor)
- [`config`](#config)
- [`duplicates`](#duplicates)
- [`cleanup`](#cleanup)
- [`fila`](#fila)
- [`adicionar`](#adicionar)
- [`sync-db`](#sync-db)
- [`watch`](#watch)
- [`update`](#update)
- [`completion`](#completion)
- [`hooks`](#hooks)
- [Flags globais](#flags-globais)
- [Códigos de saída](#códigos-de-saída)

## search

Busca interativa: procura e escolhe o que baixar na hora.

**Uso:** `qobuz-dl search [opções]`

**Apelidos:** `interactive`, `i`, `fun`

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `-l`, `--limit` | `N` | limite de resultados da pesquisa (padrão: 500) | `500` |
| `-sd`, `--sort-date` |  | ordena a busca por data de lançamento, do mais novo ao mais antigo |  |
| `-sq`, `--skip-quality` |  | não pergunta a qualidade: usa -q ou default_quality do config.ini |  |
| `--filter-label` | `GRAVADORA` | só lançamentos desta gravadora (nome, ID ou URL da gravadora) |  |
| `-d`, `--directory` | `PASTA` | diretório para os downloads (padrão: "~/Qobuz Downloads") | `~/Qobuz Downloads` |
| `--no-lrc-files` |  | letra só embutida, sem arquivo .lrc/.ttml (legado de --lyrics-location) |  |
| `-q`, `--quality` | `QUALIDADE` | qualidade: 5 = MP3 320, 6 = FLAC 16/44,1, 7 = 24 até 96 kHz, 27 = 24 acima (padrão: 27) | `27` |
| `--albums-only` |  | não baixa singles, EPs ou lançamentos de vários artistas (VA) |  |
| `--no-m3u` |  | não cria arquivos .m3u ao baixar playlists |  |
| `--no-fallback` |  | sem tentar outra qualidade: pula o que não há na qualidade pedida |  |
| `--no-db` |  | ignora e não consulta o banco de dados |  |
| `-ff`, `--folder-format` | `PADRÃO` | padrão de nome das pastas (ex.: "{album_artist} - {album_title}"; chaves no fim) |  |
| `-fbff`, `--fallback-folder-format` | `PADRÃO` | padrão de pasta de reserva, se o principal falhar |  |
| `-tf`, `--track-format` | `PADRÃO` | padrão de nome das faixas (ex.: "{track_number} - {track_title}"; chaves no fim) |  |
| `-s`, `--smart-discography` |  | filtra álbuns de spam/tributos na discografia do artista |  |
| `--verify-download` |  | decodifica cada faixa com ffmpeg após baixar, p/ detectar corrupção |  |
| `--ffmpeg-location` | `PASTA_OU_ARQUIVO` | pasta ou arquivo do ffmpeg (ou ffmpeg_location no config.ini) |  |
| `--progress-json` |  | progresso em JSON, um evento por linha (para scripts) |  |
| `--no-progress` |  | sem barra de progresso (ou progress_bar = false no config.ini) |  |
| `--check-storage` |  | verifica o espaço livre antes de iniciar cada álbum (padrão) |  |
| `--no-check-storage` |  | desativa a verificação automática de espaço livre antes do álbum |  |
| `--limit-rate` | `TAXA` | limite de velocidade (ex.: 500k, 2M; 0 desliga; ou limit_rate no config) |  |
| `--delay` | `SEGUNDOS` | espera SEGUNDOS entre faixas (aceita frações, ex.: 0.5) |  |
| `--playlist-as-albums` |  | itens de playlist nas pastas dos álbuns de origem |  |
| `--no-lyrics` |  | não busca nem injeta letras nesta sessão |  |
| `--no-embed-lyrics` |  | letra só em arquivo .lrc/.ttml, sem embutir (legado de --lyrics-location) |  |
| `--provedor`, `--lyrics-provider` | `NOME` | só esta fonte de letra (vírgula ou repita; fontes no fim da ajuda) |  |
| `--only-synced-lyrics` |  | só letra sincronizada (regra absoluta; plana/TTML sem tempos sai) |  |
| `--no-only-synced-lyrics` |  | legado aceito, sem efeito: plain nunca entra (só sincronizada) |  |
| `--lyrics-word-sync` |  | letra por palavra quando a fonte oferece (tradução no mesmo tempo) |  |
| `--no-lyrics-word-sync` |  | letra linha por linha nesta sessão (padrão; Neutron) |  |
| `--lyrics-auto-translation` |  | tradução do Google (opt-in; envia as linhas ao Google; só sem tradução humana) |  |
| `--no-lyrics-auto-translation` |  | desliga a tradução automática nesta sessão (nada vai ao Google) |  |
| `--lyrics-format` | `FORMATO` | formato da letra: lrc, ttml ou ambos (padrão: lrc; ou lyrics_format no config) |  |
| `--lyrics-location` | `LOCAL` | local da letra: embutida, arquivo ou ambos (padrão: embutida; ou lyrics_location) |  |
| `--lyrics-translation-layout` | `LAYOUT` | tradução juntas (padrão) ou separadas (campo LYRICS-<LANG>; player comum não lê) |  |
| `--multi-tags` |  | artistas/compositores/gêneros como tags múltiplas; desligado, texto "A, B" |  |
| `--no-multi-tags` |  | artistas/compositores/gêneros como texto único "A, B" nesta sessão |  |
| `--booklet-only` |  | baixa só o encarte digital e os PDFs extras, sem as faixas |  |
| `--native-lang` |  | metadados no idioma nativo da conta, sem forçar inglês |  |
| `--no-credits` |  | não gera o arquivo de créditos (Digital Booklet.txt) |  |
| `--with-credits` |  | gera o arquivo de créditos, mesmo desligado no config.ini |  |
| `--no-album-artist-tag` |  | não adiciona a tag do artista do álbum |  |
| `--no-album-title-tag` |  | não adiciona a tag de título do álbum |  |
| `--no-track-artist-tag` |  | não adiciona a tag do artista da faixa |  |
| `--no-track-title-tag` |  | não adiciona a tag de título da faixa |  |
| `--no-release-date-tag` |  | não adiciona a tag da data de lançamento |  |
| `--no-media-type-tag` |  | não adiciona a tag do tipo de mídia (media type) |  |
| `--no-genre-tag` |  | não adiciona a tag do gênero |  |
| `--no-replaygain-tag` |  | não adiciona as tags de ReplayGain |  |
| `--no-album-url-tag` |  | não adiciona a tag do link do álbum no Qobuz |  |
| `--no-track-number-tag` |  | não adiciona o número da faixa |  |
| `--no-track-total-tag` |  | não adiciona o total de faixas |  |
| `--no-disc-number-tag` |  | não adiciona o número do disco |  |
| `--no-disc-total-tag` |  | não adiciona o total de discos |  |
| `--no-composer-tag` |  | não adiciona a tag do compositor |  |
| `--no-conductor-tag` |  | não adiciona a tag do regente (música clássica) |  |
| `--no-ensemble-tag` |  | não adiciona a tag do conjunto/orquestra/coro (música clássica) |  |
| `--no-work-tag` |  | não adiciona a tag da obra (música clássica) |  |
| `--no-credits-tag` |  | não adiciona as tags de créditos (produtor, mixagem, letrista...) |  |
| `--no-release-type-tag` |  | não adiciona a tag RELEASETYPE (album, single, ep, compilation, live) |  |
| `--no-link-tags` |  | links só no COMMENT, sem tags próprias de link |  |
| `--no-explicit-tag` |  | não adiciona a tag de conteúdo explícito |  |
| `--musicbrainz` |  | grava IDs do MusicBrainz quando tudo confere (cerca de 1 s/faixa) |  |
| `--no-copyright-tag` |  | não adiciona a tag de copyright |  |
| `--no-label-tag` |  | não adiciona a tag da gravadora/selo |  |
| `--no-upc-tag` |  | não adiciona a tag do UPC/código de barras |  |
| `--no-isrc-tag` |  | não adiciona a tag do ISRC |  |
| `-e`, `--embed-art` |  | embute a capa no arquivo de áudio |  |
| `--og-cover` |  | capa Apple HQ primeiro (padrão; og_cover=false usa só a do Qobuz) |  |
| `--no-og-cover` |  | só capa do Qobuz nesta sessão, mesmo com og_cover=true no config.ini |  |
| `--no-embed-art` |  | não embute a capa nesta sessão (cover.jpg continua sendo salvo) |  |
| `--no-cover` |  | não baixa a arte da capa |  |
| `--embedded-art-size` | `TAMANHO` | tamanho da capa embutida: 50, 100, 150, 300, 600, max ou org (padrão: org) |  |
| `--saved-art-size` | `TAMANHO` | tamanho da capa salva: 50, 100, 150, 300, 600, max ou org (padrão: org) |  |
| `--multiple-disc-prefix` | `PREFIXO` | prefixo dos discos em álbuns com vários (padrão: CD, ou o do config.ini) |  |
| `--multiple-disc-one-dir` |  | todos os discos na mesma pasta, sem subpasta por disco |  |
| `--continuous-track-numbers` |  | numeração seguida entre discos (1 a 11); nome do arquivo segue por disco |  |
| `--multiple-disc-track-format` | `FORMATO` | padrão de nome das faixas em álbuns com vários discos |  |
| `--max-workers`, `--concurrency` | `N` | downloads paralelos (padrão: 3; 1 = sequencial; ou max_workers no config) |  |
| `--segment-workers` | `N` | threads do download segmentado de reserva (fallback) |  |
| `--download-parts` | `N` | conexões por arquivo (1 a 4; padrão: 1); sem suporte, volta a 1 |  |
| `--no-pipeline` |  | desliga o pipeline (tags/letras não rodam em paralelo aos downloads) |  |
| `--adaptive-workers` |  | ajusta os downloads simultâneos conforme falhas de rede (até --max-workers) |  |
| `--events` | `ARQUIVO` | evento JSON por linha em ARQUIVO (use - para o stderr) |  |
| `--on-complete` | `COMANDO` | roda COMANDO ao concluir cada álbum/faixa/playlist (dados em QOBUZ_DL_*) |  |
| `--on-error` | `COMANDO` | roda COMANDO quando um álbum/faixa/playlist termina incompleto |  |
| `--on-finish` | `COMANDO` | roda COMANDO uma vez, no fim da sessão de download |  |
| `--webhook` | `URL` | envia os eventos concluídos por POST (JSON) para esta URL |  |
| `--ntfy` | `TOPICO_OU_URL` | notifica no ntfy (tópico, ou URL do seu servidor) ao fim da sessão |  |
| `--rescan` | `SERVIDORES` | reescaneia a biblioteca: navidrome, subsonic, plex ou jellyfin (vírgula) |  |
| `--atalho` |  | modo Atalho do iOS: etapas no banner e só o resumo total no fim |  |
| `--atalho-json` |  | com --atalho: linha JSON no resumo final, para o Atalho ler |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

**Chaves de formato:**

- `Pasta (-ff, -fbff)`: album_id, album_url, album_title, album_title_base, album_artist, album_genre, album_composer, label, copyright, upc, barcode, release_date, year, release_type, media_type, format, bit_depth, sampling_rate, quality_tag, quality, album_version, disc_count, track_count
- `Faixa (-tf)`: album_title, album_title_base, album_artist, track_id, track_artist, track_composer, track_number, isrc, bit_depth, sampling_rate, track_title, track_title_base, version, year, disc_number, release_date, quality_tag, quality, format
- `Nota`: release_type é calculado (prefira ele); media_type vem cru da API e pode divergir.

**Fontes de letra (--provedor):**

- `Ordem da cascata`: qobuz, lrcred, betterlyrics, binilyrics, musixmatch, unison, lyricsplus, simpmusic, lrclib, kugou, megalobiz
- `Nota`: sem --provedor usa todas; escolher algumas não muda a ordem. SimpMusic precisa do ID do vídeo do YouTube nos metadados.

## dl

Baixa por URL do Qobuz ou arquivo de URLs (@fila baixa a fila).

**Uso:** `qobuz-dl dl [opções] <URL_OU_ARQUIVO>`

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `URL_OU_ARQUIVO` | `URL_OU_ARQUIVO` | URLs do Qobuz ou arquivo .txt com URLs; @fila baixa a fila única |  |
| `-b`, `--blacklist` | `ARQUIVO` | arquivo .txt com palavras-chave de álbuns/faixas a ignorar |  |
| `--filter-label` | `GRAVADORA` | só lançamentos desta gravadora (nome, ID ou URL da gravadora) |  |
| `--dry-run` |  | simula o download, sem baixar nem gravar arquivos |  |
| `--since` | `DATA` | só lançamentos a partir desta data (AAAA-MM-DD ou AAAA) |  |
| `--before` | `DATA` | só lançamentos até esta data (AAAA-MM-DD ou AAAA) |  |
| `--tag-only` |  | reaplica as tags nos arquivos já baixados; pula ausentes |  |
| `--abrir-pasta` |  | abre a pasta de downloads ao terminar (sem efeito no iOS/a-Shell) |  |
| `--notificar` |  | notificação do sistema ao terminar (ou notificar = true no config) |  |
| `--no-sentinel` |  | não grava .streamrip.json (sentinela) nas pastas dos álbuns |  |
| `-d`, `--directory` | `PASTA` | diretório para os downloads (padrão: "~/Qobuz Downloads") | `~/Qobuz Downloads` |
| `--no-lrc-files` |  | letra só embutida, sem arquivo .lrc/.ttml (legado de --lyrics-location) |  |
| `-q`, `--quality` | `QUALIDADE` | qualidade: 5 = MP3 320, 6 = FLAC 16/44,1, 7 = 24 até 96 kHz, 27 = 24 acima (padrão: 27) | `27` |
| `--albums-only` |  | não baixa singles, EPs ou lançamentos de vários artistas (VA) |  |
| `--no-m3u` |  | não cria arquivos .m3u ao baixar playlists |  |
| `--no-fallback` |  | sem tentar outra qualidade: pula o que não há na qualidade pedida |  |
| `--no-db` |  | ignora e não consulta o banco de dados |  |
| `-ff`, `--folder-format` | `PADRÃO` | padrão de nome das pastas (ex.: "{album_artist} - {album_title}"; chaves no fim) |  |
| `-fbff`, `--fallback-folder-format` | `PADRÃO` | padrão de pasta de reserva, se o principal falhar |  |
| `-tf`, `--track-format` | `PADRÃO` | padrão de nome das faixas (ex.: "{track_number} - {track_title}"; chaves no fim) |  |
| `-s`, `--smart-discography` |  | filtra álbuns de spam/tributos na discografia do artista |  |
| `--verify-download` |  | decodifica cada faixa com ffmpeg após baixar, p/ detectar corrupção |  |
| `--ffmpeg-location` | `PASTA_OU_ARQUIVO` | pasta ou arquivo do ffmpeg (ou ffmpeg_location no config.ini) |  |
| `--progress-json` |  | progresso em JSON, um evento por linha (para scripts) |  |
| `--no-progress` |  | sem barra de progresso (ou progress_bar = false no config.ini) |  |
| `--check-storage` |  | verifica o espaço livre antes de iniciar cada álbum (padrão) |  |
| `--no-check-storage` |  | desativa a verificação automática de espaço livre antes do álbum |  |
| `--limit-rate` | `TAXA` | limite de velocidade (ex.: 500k, 2M; 0 desliga; ou limit_rate no config) |  |
| `--delay` | `SEGUNDOS` | espera SEGUNDOS entre faixas (aceita frações, ex.: 0.5) |  |
| `--playlist-as-albums` |  | itens de playlist nas pastas dos álbuns de origem |  |
| `--no-lyrics` |  | não busca nem injeta letras nesta sessão |  |
| `--no-embed-lyrics` |  | letra só em arquivo .lrc/.ttml, sem embutir (legado de --lyrics-location) |  |
| `--provedor`, `--lyrics-provider` | `NOME` | só esta fonte de letra (vírgula ou repita; fontes no fim da ajuda) |  |
| `--only-synced-lyrics` |  | só letra sincronizada (regra absoluta; plana/TTML sem tempos sai) |  |
| `--no-only-synced-lyrics` |  | legado aceito, sem efeito: plain nunca entra (só sincronizada) |  |
| `--lyrics-word-sync` |  | letra por palavra quando a fonte oferece (tradução no mesmo tempo) |  |
| `--no-lyrics-word-sync` |  | letra linha por linha nesta sessão (padrão; Neutron) |  |
| `--lyrics-auto-translation` |  | tradução do Google (opt-in; envia as linhas ao Google; só sem tradução humana) |  |
| `--no-lyrics-auto-translation` |  | desliga a tradução automática nesta sessão (nada vai ao Google) |  |
| `--lyrics-format` | `FORMATO` | formato da letra: lrc, ttml ou ambos (padrão: lrc; ou lyrics_format no config) |  |
| `--lyrics-location` | `LOCAL` | local da letra: embutida, arquivo ou ambos (padrão: embutida; ou lyrics_location) |  |
| `--lyrics-translation-layout` | `LAYOUT` | tradução juntas (padrão) ou separadas (campo LYRICS-<LANG>; player comum não lê) |  |
| `--multi-tags` |  | artistas/compositores/gêneros como tags múltiplas; desligado, texto "A, B" |  |
| `--no-multi-tags` |  | artistas/compositores/gêneros como texto único "A, B" nesta sessão |  |
| `--booklet-only` |  | baixa só o encarte digital e os PDFs extras, sem as faixas |  |
| `--native-lang` |  | metadados no idioma nativo da conta, sem forçar inglês |  |
| `--no-credits` |  | não gera o arquivo de créditos (Digital Booklet.txt) |  |
| `--with-credits` |  | gera o arquivo de créditos, mesmo desligado no config.ini |  |
| `--no-album-artist-tag` |  | não adiciona a tag do artista do álbum |  |
| `--no-album-title-tag` |  | não adiciona a tag de título do álbum |  |
| `--no-track-artist-tag` |  | não adiciona a tag do artista da faixa |  |
| `--no-track-title-tag` |  | não adiciona a tag de título da faixa |  |
| `--no-release-date-tag` |  | não adiciona a tag da data de lançamento |  |
| `--no-media-type-tag` |  | não adiciona a tag do tipo de mídia (media type) |  |
| `--no-genre-tag` |  | não adiciona a tag do gênero |  |
| `--no-replaygain-tag` |  | não adiciona as tags de ReplayGain |  |
| `--no-album-url-tag` |  | não adiciona a tag do link do álbum no Qobuz |  |
| `--no-track-number-tag` |  | não adiciona o número da faixa |  |
| `--no-track-total-tag` |  | não adiciona o total de faixas |  |
| `--no-disc-number-tag` |  | não adiciona o número do disco |  |
| `--no-disc-total-tag` |  | não adiciona o total de discos |  |
| `--no-composer-tag` |  | não adiciona a tag do compositor |  |
| `--no-conductor-tag` |  | não adiciona a tag do regente (música clássica) |  |
| `--no-ensemble-tag` |  | não adiciona a tag do conjunto/orquestra/coro (música clássica) |  |
| `--no-work-tag` |  | não adiciona a tag da obra (música clássica) |  |
| `--no-credits-tag` |  | não adiciona as tags de créditos (produtor, mixagem, letrista...) |  |
| `--no-release-type-tag` |  | não adiciona a tag RELEASETYPE (album, single, ep, compilation, live) |  |
| `--no-link-tags` |  | links só no COMMENT, sem tags próprias de link |  |
| `--no-explicit-tag` |  | não adiciona a tag de conteúdo explícito |  |
| `--musicbrainz` |  | grava IDs do MusicBrainz quando tudo confere (cerca de 1 s/faixa) |  |
| `--no-copyright-tag` |  | não adiciona a tag de copyright |  |
| `--no-label-tag` |  | não adiciona a tag da gravadora/selo |  |
| `--no-upc-tag` |  | não adiciona a tag do UPC/código de barras |  |
| `--no-isrc-tag` |  | não adiciona a tag do ISRC |  |
| `-e`, `--embed-art` |  | embute a capa no arquivo de áudio |  |
| `--og-cover` |  | capa Apple HQ primeiro (padrão; og_cover=false usa só a do Qobuz) |  |
| `--no-og-cover` |  | só capa do Qobuz nesta sessão, mesmo com og_cover=true no config.ini |  |
| `--no-embed-art` |  | não embute a capa nesta sessão (cover.jpg continua sendo salvo) |  |
| `--no-cover` |  | não baixa a arte da capa |  |
| `--embedded-art-size` | `TAMANHO` | tamanho da capa embutida: 50, 100, 150, 300, 600, max ou org (padrão: org) |  |
| `--saved-art-size` | `TAMANHO` | tamanho da capa salva: 50, 100, 150, 300, 600, max ou org (padrão: org) |  |
| `--multiple-disc-prefix` | `PREFIXO` | prefixo dos discos em álbuns com vários (padrão: CD, ou o do config.ini) |  |
| `--multiple-disc-one-dir` |  | todos os discos na mesma pasta, sem subpasta por disco |  |
| `--continuous-track-numbers` |  | numeração seguida entre discos (1 a 11); nome do arquivo segue por disco |  |
| `--multiple-disc-track-format` | `FORMATO` | padrão de nome das faixas em álbuns com vários discos |  |
| `--max-workers`, `--concurrency` | `N` | downloads paralelos (padrão: 3; 1 = sequencial; ou max_workers no config) |  |
| `--segment-workers` | `N` | threads do download segmentado de reserva (fallback) |  |
| `--download-parts` | `N` | conexões por arquivo (1 a 4; padrão: 1); sem suporte, volta a 1 |  |
| `--no-pipeline` |  | desliga o pipeline (tags/letras não rodam em paralelo aos downloads) |  |
| `--adaptive-workers` |  | ajusta os downloads simultâneos conforme falhas de rede (até --max-workers) |  |
| `--events` | `ARQUIVO` | evento JSON por linha em ARQUIVO (use - para o stderr) |  |
| `--on-complete` | `COMANDO` | roda COMANDO ao concluir cada álbum/faixa/playlist (dados em QOBUZ_DL_*) |  |
| `--on-error` | `COMANDO` | roda COMANDO quando um álbum/faixa/playlist termina incompleto |  |
| `--on-finish` | `COMANDO` | roda COMANDO uma vez, no fim da sessão de download |  |
| `--webhook` | `URL` | envia os eventos concluídos por POST (JSON) para esta URL |  |
| `--ntfy` | `TOPICO_OU_URL` | notifica no ntfy (tópico, ou URL do seu servidor) ao fim da sessão |  |
| `--rescan` | `SERVIDORES` | reescaneia a biblioteca: navidrome, subsonic, plex ou jellyfin (vírgula) |  |
| `--atalho` |  | modo Atalho do iOS: etapas no banner e só o resumo total no fim |  |
| `--atalho-json` |  | com --atalho: linha JSON no resumo final, para o Atalho ler |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

**Chaves de formato:**

- `Pasta (-ff, -fbff)`: album_id, album_url, album_title, album_title_base, album_artist, album_genre, album_composer, label, copyright, upc, barcode, release_date, year, release_type, media_type, format, bit_depth, sampling_rate, quality_tag, quality, album_version, disc_count, track_count
- `Faixa (-tf)`: album_title, album_title_base, album_artist, track_id, track_artist, track_composer, track_number, isrc, bit_depth, sampling_rate, track_title, track_title_base, version, year, disc_number, release_date, quality_tag, quality, format
- `Nota`: release_type é calculado (prefira ele); media_type vem cru da API e pode divergir.

**Fontes de letra (--provedor):**

- `Ordem da cascata`: qobuz, lrcred, betterlyrics, binilyrics, musixmatch, unison, lyricsplus, simpmusic, lrclib, kugou, megalobiz
- `Nota`: sem --provedor usa todas; escolher algumas não muda a ordem. SimpMusic precisa do ID do vídeo do YouTube nos metadados.

## import-playlist

Importa playlist por link público ou arquivo e baixa as faixas.

**Uso:** `qobuz-dl import-playlist [opções] <URL_OU_ARQUIVO>`

**Apelidos:** `ip`

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `URL_OU_ARQUIVO` | `URL_OU_ARQUIVO` | link público (ListenBrainz, Deezer, TIDAL) ou arquivo .txt/.csv/.json |  |
| `--name`, `-n` | `NOME` | nome da pasta local (padrão: nome do arquivo) |  |
| `--auto` |  | aceita correspondências duvidosas (similaridade mínima de 60 por cento) |  |
| `--dry-run` |  | só mostra quantas faixas achou; não baixa nem cria playlist |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

## export-playlist

Exporta uma playlist do Qobuz em manifesto JSON, sem baixar áudio.

**Uso:** `qobuz-dl export-playlist <URL_QOBUZ> --output <ARQUIVO.json>`

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `URL` |  | URL de uma playlist Qobuz |  |
| `--output`, `-o` | `ARQUIVO` | caminho do manifesto JSON de saída |  |
| `--force` |  | substitui um arquivo de saída existente |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

## tidal-login

Autoriza leitura de playlists TIDAL (OAuth PKCE, só leitura).

**Uso:** `qobuz-dl tidal-login [--client-id ID] [--redirect-uri URI]`

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `--client-id` | `CLIENT_ID` | Client ID público do seu app no portal de desenvolvedores TIDAL |  |
| `--redirect-uri` | `REDIRECT_URI` | URI localhost do app (padrão: http://localhost:43817/callback) |  |
| `--no-browser` |  | não abre o navegador; mostra o link de autorização |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

## tidal-logout

Remove as credenciais TIDAL de leitura deste perfil.

**Uso:** `qobuz-dl tidal-logout`

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

## lucky

Baixa os primeiros resultados de uma busca, sem passar URL.

**Uso:** `qobuz-dl lucky [opções] <BUSCA>`

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `-t`, `--type` | `TIPO` | tipo de item a pesquisar (artist, album, track, playlist) (padrão: album) | `album` |
| `-n`, `--number` | `N` | número de resultados para baixar (padrão: 1) | `1` |
| `BUSCA` | `BUSCA` | termo de busca (ex.: artista álbum) |  |
| `-d`, `--directory` | `PASTA` | diretório para os downloads (padrão: "~/Qobuz Downloads") | `~/Qobuz Downloads` |
| `--no-lrc-files` |  | letra só embutida, sem arquivo .lrc/.ttml (legado de --lyrics-location) |  |
| `-q`, `--quality` | `QUALIDADE` | qualidade: 5 = MP3 320, 6 = FLAC 16/44,1, 7 = 24 até 96 kHz, 27 = 24 acima (padrão: 27) | `27` |
| `--albums-only` |  | não baixa singles, EPs ou lançamentos de vários artistas (VA) |  |
| `--no-m3u` |  | não cria arquivos .m3u ao baixar playlists |  |
| `--no-fallback` |  | sem tentar outra qualidade: pula o que não há na qualidade pedida |  |
| `--no-db` |  | ignora e não consulta o banco de dados |  |
| `-ff`, `--folder-format` | `PADRÃO` | padrão de nome das pastas (ex.: "{album_artist} - {album_title}"; chaves no fim) |  |
| `-fbff`, `--fallback-folder-format` | `PADRÃO` | padrão de pasta de reserva, se o principal falhar |  |
| `-tf`, `--track-format` | `PADRÃO` | padrão de nome das faixas (ex.: "{track_number} - {track_title}"; chaves no fim) |  |
| `-s`, `--smart-discography` |  | filtra álbuns de spam/tributos na discografia do artista |  |
| `--verify-download` |  | decodifica cada faixa com ffmpeg após baixar, p/ detectar corrupção |  |
| `--ffmpeg-location` | `PASTA_OU_ARQUIVO` | pasta ou arquivo do ffmpeg (ou ffmpeg_location no config.ini) |  |
| `--progress-json` |  | progresso em JSON, um evento por linha (para scripts) |  |
| `--no-progress` |  | sem barra de progresso (ou progress_bar = false no config.ini) |  |
| `--check-storage` |  | verifica o espaço livre antes de iniciar cada álbum (padrão) |  |
| `--no-check-storage` |  | desativa a verificação automática de espaço livre antes do álbum |  |
| `--limit-rate` | `TAXA` | limite de velocidade (ex.: 500k, 2M; 0 desliga; ou limit_rate no config) |  |
| `--delay` | `SEGUNDOS` | espera SEGUNDOS entre faixas (aceita frações, ex.: 0.5) |  |
| `--playlist-as-albums` |  | itens de playlist nas pastas dos álbuns de origem |  |
| `--no-lyrics` |  | não busca nem injeta letras nesta sessão |  |
| `--no-embed-lyrics` |  | letra só em arquivo .lrc/.ttml, sem embutir (legado de --lyrics-location) |  |
| `--provedor`, `--lyrics-provider` | `NOME` | só esta fonte de letra (vírgula ou repita; fontes no fim da ajuda) |  |
| `--only-synced-lyrics` |  | só letra sincronizada (regra absoluta; plana/TTML sem tempos sai) |  |
| `--no-only-synced-lyrics` |  | legado aceito, sem efeito: plain nunca entra (só sincronizada) |  |
| `--lyrics-word-sync` |  | letra por palavra quando a fonte oferece (tradução no mesmo tempo) |  |
| `--no-lyrics-word-sync` |  | letra linha por linha nesta sessão (padrão; Neutron) |  |
| `--lyrics-auto-translation` |  | tradução do Google (opt-in; envia as linhas ao Google; só sem tradução humana) |  |
| `--no-lyrics-auto-translation` |  | desliga a tradução automática nesta sessão (nada vai ao Google) |  |
| `--lyrics-format` | `FORMATO` | formato da letra: lrc, ttml ou ambos (padrão: lrc; ou lyrics_format no config) |  |
| `--lyrics-location` | `LOCAL` | local da letra: embutida, arquivo ou ambos (padrão: embutida; ou lyrics_location) |  |
| `--lyrics-translation-layout` | `LAYOUT` | tradução juntas (padrão) ou separadas (campo LYRICS-<LANG>; player comum não lê) |  |
| `--multi-tags` |  | artistas/compositores/gêneros como tags múltiplas; desligado, texto "A, B" |  |
| `--no-multi-tags` |  | artistas/compositores/gêneros como texto único "A, B" nesta sessão |  |
| `--booklet-only` |  | baixa só o encarte digital e os PDFs extras, sem as faixas |  |
| `--native-lang` |  | metadados no idioma nativo da conta, sem forçar inglês |  |
| `--no-credits` |  | não gera o arquivo de créditos (Digital Booklet.txt) |  |
| `--with-credits` |  | gera o arquivo de créditos, mesmo desligado no config.ini |  |
| `--no-album-artist-tag` |  | não adiciona a tag do artista do álbum |  |
| `--no-album-title-tag` |  | não adiciona a tag de título do álbum |  |
| `--no-track-artist-tag` |  | não adiciona a tag do artista da faixa |  |
| `--no-track-title-tag` |  | não adiciona a tag de título da faixa |  |
| `--no-release-date-tag` |  | não adiciona a tag da data de lançamento |  |
| `--no-media-type-tag` |  | não adiciona a tag do tipo de mídia (media type) |  |
| `--no-genre-tag` |  | não adiciona a tag do gênero |  |
| `--no-replaygain-tag` |  | não adiciona as tags de ReplayGain |  |
| `--no-album-url-tag` |  | não adiciona a tag do link do álbum no Qobuz |  |
| `--no-track-number-tag` |  | não adiciona o número da faixa |  |
| `--no-track-total-tag` |  | não adiciona o total de faixas |  |
| `--no-disc-number-tag` |  | não adiciona o número do disco |  |
| `--no-disc-total-tag` |  | não adiciona o total de discos |  |
| `--no-composer-tag` |  | não adiciona a tag do compositor |  |
| `--no-conductor-tag` |  | não adiciona a tag do regente (música clássica) |  |
| `--no-ensemble-tag` |  | não adiciona a tag do conjunto/orquestra/coro (música clássica) |  |
| `--no-work-tag` |  | não adiciona a tag da obra (música clássica) |  |
| `--no-credits-tag` |  | não adiciona as tags de créditos (produtor, mixagem, letrista...) |  |
| `--no-release-type-tag` |  | não adiciona a tag RELEASETYPE (album, single, ep, compilation, live) |  |
| `--no-link-tags` |  | links só no COMMENT, sem tags próprias de link |  |
| `--no-explicit-tag` |  | não adiciona a tag de conteúdo explícito |  |
| `--musicbrainz` |  | grava IDs do MusicBrainz quando tudo confere (cerca de 1 s/faixa) |  |
| `--no-copyright-tag` |  | não adiciona a tag de copyright |  |
| `--no-label-tag` |  | não adiciona a tag da gravadora/selo |  |
| `--no-upc-tag` |  | não adiciona a tag do UPC/código de barras |  |
| `--no-isrc-tag` |  | não adiciona a tag do ISRC |  |
| `-e`, `--embed-art` |  | embute a capa no arquivo de áudio |  |
| `--og-cover` |  | capa Apple HQ primeiro (padrão; og_cover=false usa só a do Qobuz) |  |
| `--no-og-cover` |  | só capa do Qobuz nesta sessão, mesmo com og_cover=true no config.ini |  |
| `--no-embed-art` |  | não embute a capa nesta sessão (cover.jpg continua sendo salvo) |  |
| `--no-cover` |  | não baixa a arte da capa |  |
| `--embedded-art-size` | `TAMANHO` | tamanho da capa embutida: 50, 100, 150, 300, 600, max ou org (padrão: org) |  |
| `--saved-art-size` | `TAMANHO` | tamanho da capa salva: 50, 100, 150, 300, 600, max ou org (padrão: org) |  |
| `--multiple-disc-prefix` | `PREFIXO` | prefixo dos discos em álbuns com vários (padrão: CD, ou o do config.ini) |  |
| `--multiple-disc-one-dir` |  | todos os discos na mesma pasta, sem subpasta por disco |  |
| `--continuous-track-numbers` |  | numeração seguida entre discos (1 a 11); nome do arquivo segue por disco |  |
| `--multiple-disc-track-format` | `FORMATO` | padrão de nome das faixas em álbuns com vários discos |  |
| `--max-workers`, `--concurrency` | `N` | downloads paralelos (padrão: 3; 1 = sequencial; ou max_workers no config) |  |
| `--segment-workers` | `N` | threads do download segmentado de reserva (fallback) |  |
| `--download-parts` | `N` | conexões por arquivo (1 a 4; padrão: 1); sem suporte, volta a 1 |  |
| `--no-pipeline` |  | desliga o pipeline (tags/letras não rodam em paralelo aos downloads) |  |
| `--adaptive-workers` |  | ajusta os downloads simultâneos conforme falhas de rede (até --max-workers) |  |
| `--events` | `ARQUIVO` | evento JSON por linha em ARQUIVO (use - para o stderr) |  |
| `--on-complete` | `COMANDO` | roda COMANDO ao concluir cada álbum/faixa/playlist (dados em QOBUZ_DL_*) |  |
| `--on-error` | `COMANDO` | roda COMANDO quando um álbum/faixa/playlist termina incompleto |  |
| `--on-finish` | `COMANDO` | roda COMANDO uma vez, no fim da sessão de download |  |
| `--webhook` | `URL` | envia os eventos concluídos por POST (JSON) para esta URL |  |
| `--ntfy` | `TOPICO_OU_URL` | notifica no ntfy (tópico, ou URL do seu servidor) ao fim da sessão |  |
| `--rescan` | `SERVIDORES` | reescaneia a biblioteca: navidrome, subsonic, plex ou jellyfin (vírgula) |  |
| `--atalho` |  | modo Atalho do iOS: etapas no banner e só o resumo total no fim |  |
| `--atalho-json` |  | com --atalho: linha JSON no resumo final, para o Atalho ler |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

**Chaves de formato:**

- `Pasta (-ff, -fbff)`: album_id, album_url, album_title, album_title_base, album_artist, album_genre, album_composer, label, copyright, upc, barcode, release_date, year, release_type, media_type, format, bit_depth, sampling_rate, quality_tag, quality, album_version, disc_count, track_count
- `Faixa (-tf)`: album_title, album_title_base, album_artist, track_id, track_artist, track_composer, track_number, isrc, bit_depth, sampling_rate, track_title, track_title_base, version, year, disc_number, release_date, quality_tag, quality, format
- `Nota`: release_type é calculado (prefira ele); media_type vem cru da API e pode divergir.

**Fontes de letra (--provedor):**

- `Ordem da cascata`: qobuz, lrcred, betterlyrics, binilyrics, musixmatch, unison, lyricsplus, simpmusic, lrclib, kugou, megalobiz
- `Nota`: sem --provedor usa todas; escolher algumas não muda a ordem. SimpMusic precisa do ID do vídeo do YouTube nos metadados.

## lyrics

Injeta letras e traduções que faltam nos arquivos de uma pasta.

**Uso:** `qobuz-dl lyrics [opções] [PASTA]`

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `PASTA` | `PASTA` | pasta com os arquivos (padrão: "~/Qobuz Downloads") |  |
| `--provedor`, `--lyrics-provider` | `NOME` | só esta fonte de letra (vírgula ou repita; fontes no fim da ajuda) |  |
| `--only-synced-lyrics` |  | só letra sincronizada (regra absoluta; plana/TTML sem tempos sai) |  |
| `--no-only-synced-lyrics` |  | legado aceito, sem efeito: plain nunca entra (só sincronizada) |  |
| `--lyrics-word-sync` |  | letra por palavra quando a fonte oferece (tradução no mesmo tempo) |  |
| `--no-lyrics-word-sync` |  | letra linha por linha nesta sessão (padrão; Neutron) |  |
| `--lyrics-auto-translation` |  | tradução do Google (opt-in; envia as linhas ao Google; só sem tradução humana) |  |
| `--no-lyrics-auto-translation` |  | desliga a tradução automática nesta sessão (nada vai ao Google) |  |
| `--lyrics-format` | `FORMATO` | formato da letra: lrc, ttml ou ambos (padrão: lrc; ou lyrics_format no config) |  |
| `--lyrics-location` | `LOCAL` | local da letra: embutida, arquivo ou ambos (padrão: embutida; ou lyrics_location) |  |
| `--lyrics-translation-layout` | `LAYOUT` | tradução juntas (padrão) ou separadas (campo LYRICS-<LANG>; player comum não lê) |  |
| `--force` |  | substitui letras já existentes (com a configuração atual) |  |
| `--limit` | `N` | processa no máximo N arquivos |  |
| `--max-workers`, `--concurrency` | `N` | arquivos por vez (padrão e máximo: 3; 1 = sequencial; ou max_workers no config) |  |
| `--watch` |  | observa a pasta e injeta letras em arquivos novos (extra [watch]) |  |
| `--dry-run` |  | simula: consulta as fontes e mostra o que faria, sem gravar nada |  |
| `--resume` |  | continua a execução interrompida: pula feitos, refaz pendentes/falhos |  |
| `--incremental` |  | só arquivos novos/alterados desde a última execução nesta pasta |  |
| `--refazer-pausas` |  | refaz as pausas ♪ ♪ ♪ das letras do Qobuz já gravadas (combine com --dry-run) |  |
| `--no-undo` |  | não guarda registro para desfazer (padrão: guarda as 5 últimas) |  |
| `--undo` | `ID` | desfaz uma execução (a última ou a do ID; veja --undo-list) |  |
| `--undo-list` |  | lista as execuções do lyrics que podem ser desfeitas |  |
| `--undo-force` |  | com --undo: restaura mesmo arquivos alterados depois do lyrics |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

**Fontes de letra (--provedor):**

- `Ordem da cascata`: qobuz, lrcred, betterlyrics, binilyrics, musixmatch, unison, lyricsplus, simpmusic, lrclib, kugou, megalobiz
- `Nota`: sem --provedor usa todas; escolher algumas não muda a ordem. SimpMusic precisa do ID do vídeo do YouTube nos metadados.

## tags

Corrige tags e capa dos arquivos de uma pasta; letras intactas.

**Uso:** `qobuz-dl tags [opções] [PASTA]`

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `PASTA` | `PASTA` | pasta com os arquivos (padrão: a do config.ini, "~/Qobuz Downloads") |  |
| `--offline` |  | sem rede nem login: só normaliza as tags locais, sem buscar capa |  |
| `--calcular-replaygain` |  | preenche GAIN/PEAK ausentes ou zerados com FFmpeg (vale com --offline) |  |
| `--limit` | `N` | processa no máximo N arquivos |  |
| `--max-workers`, `--concurrency` | `N` | arquivos por vez (padrão e máximo: 3; ou max_workers no config.ini) |  |
| `--multi-tags` |  | artistas/compositores/gêneros como tags múltiplas (sobrescreve o config) |  |
| `--no-multi-tags` |  | artistas/compositores/gêneros como texto único "A, B" (sobrescreve o config) |  |
| `--continuous-track-numbers` |  | numeração seguida entre discos (1 a 11); nome do arquivo segue por disco |  |
| `--tags-only` |  | só regrava as tags; a capa embutida fica como está |  |
| `--covers-only` |  | só troca a capa (Apple validada e maior); não regrava tags |  |
| `--force-covers` |  | troca a capa sempre que a Apple validar outra (risco seu; não com --tags-only) |  |
| `--both` |  | regrava as tags E troca a capa quando validada (é o padrão) |  |
| `--dry-run` |  | simula: mostra o diff de cada arquivo, sem gravar nada |  |
| `--resume` |  | continua a execução interrompida: pula os arquivos já terminados |  |
| `--incremental` |  | só arquivos novos/alterados desde a última execução nesta pasta |  |
| `--no-undo` |  | não guarda registro para desfazer (padrão: guarda as 5 últimas) |  |
| `--undo` | `ID` | desfaz uma execução (a última ou a do ID; veja --undo-list) |  |
| `--undo-list` |  | lista as execuções do tags que podem ser desfeitas |  |
| `--suggest-names` |  | só lê: sugere nomes com vírgula p/ artists_with_comma no config.ini |  |
| `--report` | `ARQUIVO` | só lê: relatório do que falta (HTML, ou CSV se terminar em .csv) |  |
| `--undo-force` |  | com --undo: restaura mesmo arquivos alterados depois do tags |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

## sync-playlist

Sincroniza uma pasta com uma playlist: baixa o que falta, remove o que saiu.

**Uso:** `qobuz-dl sync-playlist [opções] <URL>`

**Apelidos:** `sp`

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `URL` |  | URL da playlist do Qobuz |  |
| `--yes`, `-y` |  | não pede confirmação antes de baixar/remover |  |
| `-d`, `--directory` | `PASTA` | diretório para os downloads (padrão: "~/Qobuz Downloads") | `~/Qobuz Downloads` |
| `--no-lrc-files` |  | letra só embutida, sem arquivo .lrc/.ttml (legado de --lyrics-location) |  |
| `-q`, `--quality` | `QUALIDADE` | qualidade: 5 = MP3 320, 6 = FLAC 16/44,1, 7 = 24 até 96 kHz, 27 = 24 acima (padrão: 27) | `27` |
| `--albums-only` |  | não baixa singles, EPs ou lançamentos de vários artistas (VA) |  |
| `--no-m3u` |  | não cria arquivos .m3u ao baixar playlists |  |
| `--no-fallback` |  | sem tentar outra qualidade: pula o que não há na qualidade pedida |  |
| `--no-db` |  | ignora e não consulta o banco de dados |  |
| `-ff`, `--folder-format` | `PADRÃO` | padrão de nome das pastas (ex.: "{album_artist} - {album_title}"; chaves no fim) |  |
| `-fbff`, `--fallback-folder-format` | `PADRÃO` | padrão de pasta de reserva, se o principal falhar |  |
| `-tf`, `--track-format` | `PADRÃO` | padrão de nome das faixas (ex.: "{track_number} - {track_title}"; chaves no fim) |  |
| `-s`, `--smart-discography` |  | filtra álbuns de spam/tributos na discografia do artista |  |
| `--verify-download` |  | decodifica cada faixa com ffmpeg após baixar, p/ detectar corrupção |  |
| `--ffmpeg-location` | `PASTA_OU_ARQUIVO` | pasta ou arquivo do ffmpeg (ou ffmpeg_location no config.ini) |  |
| `--progress-json` |  | progresso em JSON, um evento por linha (para scripts) |  |
| `--no-progress` |  | sem barra de progresso (ou progress_bar = false no config.ini) |  |
| `--check-storage` |  | verifica o espaço livre antes de iniciar cada álbum (padrão) |  |
| `--no-check-storage` |  | desativa a verificação automática de espaço livre antes do álbum |  |
| `--limit-rate` | `TAXA` | limite de velocidade (ex.: 500k, 2M; 0 desliga; ou limit_rate no config) |  |
| `--delay` | `SEGUNDOS` | espera SEGUNDOS entre faixas (aceita frações, ex.: 0.5) |  |
| `--playlist-as-albums` |  | itens de playlist nas pastas dos álbuns de origem |  |
| `--no-lyrics` |  | não busca nem injeta letras nesta sessão |  |
| `--no-embed-lyrics` |  | letra só em arquivo .lrc/.ttml, sem embutir (legado de --lyrics-location) |  |
| `--provedor`, `--lyrics-provider` | `NOME` | só esta fonte de letra (vírgula ou repita; fontes no fim da ajuda) |  |
| `--only-synced-lyrics` |  | só letra sincronizada (regra absoluta; plana/TTML sem tempos sai) |  |
| `--no-only-synced-lyrics` |  | legado aceito, sem efeito: plain nunca entra (só sincronizada) |  |
| `--lyrics-word-sync` |  | letra por palavra quando a fonte oferece (tradução no mesmo tempo) |  |
| `--no-lyrics-word-sync` |  | letra linha por linha nesta sessão (padrão; Neutron) |  |
| `--lyrics-auto-translation` |  | tradução do Google (opt-in; envia as linhas ao Google; só sem tradução humana) |  |
| `--no-lyrics-auto-translation` |  | desliga a tradução automática nesta sessão (nada vai ao Google) |  |
| `--lyrics-format` | `FORMATO` | formato da letra: lrc, ttml ou ambos (padrão: lrc; ou lyrics_format no config) |  |
| `--lyrics-location` | `LOCAL` | local da letra: embutida, arquivo ou ambos (padrão: embutida; ou lyrics_location) |  |
| `--lyrics-translation-layout` | `LAYOUT` | tradução juntas (padrão) ou separadas (campo LYRICS-<LANG>; player comum não lê) |  |
| `--multi-tags` |  | artistas/compositores/gêneros como tags múltiplas; desligado, texto "A, B" |  |
| `--no-multi-tags` |  | artistas/compositores/gêneros como texto único "A, B" nesta sessão |  |
| `--booklet-only` |  | baixa só o encarte digital e os PDFs extras, sem as faixas |  |
| `--native-lang` |  | metadados no idioma nativo da conta, sem forçar inglês |  |
| `--no-credits` |  | não gera o arquivo de créditos (Digital Booklet.txt) |  |
| `--with-credits` |  | gera o arquivo de créditos, mesmo desligado no config.ini |  |
| `--no-album-artist-tag` |  | não adiciona a tag do artista do álbum |  |
| `--no-album-title-tag` |  | não adiciona a tag de título do álbum |  |
| `--no-track-artist-tag` |  | não adiciona a tag do artista da faixa |  |
| `--no-track-title-tag` |  | não adiciona a tag de título da faixa |  |
| `--no-release-date-tag` |  | não adiciona a tag da data de lançamento |  |
| `--no-media-type-tag` |  | não adiciona a tag do tipo de mídia (media type) |  |
| `--no-genre-tag` |  | não adiciona a tag do gênero |  |
| `--no-replaygain-tag` |  | não adiciona as tags de ReplayGain |  |
| `--no-album-url-tag` |  | não adiciona a tag do link do álbum no Qobuz |  |
| `--no-track-number-tag` |  | não adiciona o número da faixa |  |
| `--no-track-total-tag` |  | não adiciona o total de faixas |  |
| `--no-disc-number-tag` |  | não adiciona o número do disco |  |
| `--no-disc-total-tag` |  | não adiciona o total de discos |  |
| `--no-composer-tag` |  | não adiciona a tag do compositor |  |
| `--no-conductor-tag` |  | não adiciona a tag do regente (música clássica) |  |
| `--no-ensemble-tag` |  | não adiciona a tag do conjunto/orquestra/coro (música clássica) |  |
| `--no-work-tag` |  | não adiciona a tag da obra (música clássica) |  |
| `--no-credits-tag` |  | não adiciona as tags de créditos (produtor, mixagem, letrista...) |  |
| `--no-release-type-tag` |  | não adiciona a tag RELEASETYPE (album, single, ep, compilation, live) |  |
| `--no-link-tags` |  | links só no COMMENT, sem tags próprias de link |  |
| `--no-explicit-tag` |  | não adiciona a tag de conteúdo explícito |  |
| `--musicbrainz` |  | grava IDs do MusicBrainz quando tudo confere (cerca de 1 s/faixa) |  |
| `--no-copyright-tag` |  | não adiciona a tag de copyright |  |
| `--no-label-tag` |  | não adiciona a tag da gravadora/selo |  |
| `--no-upc-tag` |  | não adiciona a tag do UPC/código de barras |  |
| `--no-isrc-tag` |  | não adiciona a tag do ISRC |  |
| `-e`, `--embed-art` |  | embute a capa no arquivo de áudio |  |
| `--og-cover` |  | capa Apple HQ primeiro (padrão; og_cover=false usa só a do Qobuz) |  |
| `--no-og-cover` |  | só capa do Qobuz nesta sessão, mesmo com og_cover=true no config.ini |  |
| `--no-embed-art` |  | não embute a capa nesta sessão (cover.jpg continua sendo salvo) |  |
| `--no-cover` |  | não baixa a arte da capa |  |
| `--embedded-art-size` | `TAMANHO` | tamanho da capa embutida: 50, 100, 150, 300, 600, max ou org (padrão: org) |  |
| `--saved-art-size` | `TAMANHO` | tamanho da capa salva: 50, 100, 150, 300, 600, max ou org (padrão: org) |  |
| `--multiple-disc-prefix` | `PREFIXO` | prefixo dos discos em álbuns com vários (padrão: CD, ou o do config.ini) |  |
| `--multiple-disc-one-dir` |  | todos os discos na mesma pasta, sem subpasta por disco |  |
| `--continuous-track-numbers` |  | numeração seguida entre discos (1 a 11); nome do arquivo segue por disco |  |
| `--multiple-disc-track-format` | `FORMATO` | padrão de nome das faixas em álbuns com vários discos |  |
| `--max-workers`, `--concurrency` | `N` | downloads paralelos (padrão: 3; 1 = sequencial; ou max_workers no config) |  |
| `--segment-workers` | `N` | threads do download segmentado de reserva (fallback) |  |
| `--download-parts` | `N` | conexões por arquivo (1 a 4; padrão: 1); sem suporte, volta a 1 |  |
| `--no-pipeline` |  | desliga o pipeline (tags/letras não rodam em paralelo aos downloads) |  |
| `--adaptive-workers` |  | ajusta os downloads simultâneos conforme falhas de rede (até --max-workers) |  |
| `--events` | `ARQUIVO` | evento JSON por linha em ARQUIVO (use - para o stderr) |  |
| `--on-complete` | `COMANDO` | roda COMANDO ao concluir cada álbum/faixa/playlist (dados em QOBUZ_DL_*) |  |
| `--on-error` | `COMANDO` | roda COMANDO quando um álbum/faixa/playlist termina incompleto |  |
| `--on-finish` | `COMANDO` | roda COMANDO uma vez, no fim da sessão de download |  |
| `--webhook` | `URL` | envia os eventos concluídos por POST (JSON) para esta URL |  |
| `--ntfy` | `TOPICO_OU_URL` | notifica no ntfy (tópico, ou URL do seu servidor) ao fim da sessão |  |
| `--rescan` | `SERVIDORES` | reescaneia a biblioteca: navidrome, subsonic, plex ou jellyfin (vírgula) |  |
| `--atalho` |  | modo Atalho do iOS: etapas no banner e só o resumo total no fim |  |
| `--atalho-json` |  | com --atalho: linha JSON no resumo final, para o Atalho ler |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

**Chaves de formato:**

- `Pasta (-ff, -fbff)`: album_id, album_url, album_title, album_title_base, album_artist, album_genre, album_composer, label, copyright, upc, barcode, release_date, year, release_type, media_type, format, bit_depth, sampling_rate, quality_tag, quality, album_version, disc_count, track_count
- `Faixa (-tf)`: album_title, album_title_base, album_artist, track_id, track_artist, track_composer, track_number, isrc, bit_depth, sampling_rate, track_title, track_title_base, version, year, disc_number, release_date, quality_tag, quality, format
- `Nota`: release_type é calculado (prefira ele); media_type vem cru da API e pode divergir.

**Fontes de letra (--provedor):**

- `Ordem da cascata`: qobuz, lrcred, betterlyrics, binilyrics, musixmatch, unison, lyricsplus, simpmusic, lrclib, kugou, megalobiz
- `Nota`: sem --provedor usa todas; escolher algumas não muda a ordem. SimpMusic precisa do ID do vídeo do YouTube nos metadados.

## stats

Estatísticas da biblioteca e dos downloads já feitos.

**Uso:** `qobuz-dl stats [--artistas] [--json]`

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `--artistas` |  | lista todos os artistas únicos já baixados |  |
| `--json` |  | saída em JSON, para scripts |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

## inspect

Mostra dados, tags, capa, letra e autenticidade de uma faixa.

**Uso:** `qobuz-dl inspect [opções] [ARQUIVO_OU_PASTA]`

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `ARQUIVO_OU_PASTA` | `ARQUIVO_OU_PASTA` | arquivo de áudio, ou pasta p/ navegar (padrão: a do config.ini) |  |
| `--resumo` |  | resume as faixas da pasta, sem abrir o navegador |  |
| `--auditar` |  | com PASTA: confere pasta e COMMENT contra a qualidade real (só leitura) |  |
| `--json` |  | só o JSON do relatório, para scripts (com PASTA, o resumo) |  |
| `--completo` |  | decodifica o áudio inteiro e mede volume/pico com ffmpeg |  |
| `--sem-espectro` |  | pula a análise espectral de autenticidade (bem mais rápido) |  |
| `--comparar` |  | compara com o Qobuz e mostra o que o tags mudaria (precisa de login) |  |
| `--abrir` | `DESTINO` | abre o link gravado: qobuz, album, artista, apple ou apple-album |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

## auth

Mostra conta, assinatura e limites; --oauth entra pelo navegador.

**Uso:** `qobuz-dl auth [opções]`

**Apelidos:** `login`, `user`, `account`, `profile`, `me`, `info`

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `-l`, `--login` |  | atualiza e-mail e token manualmente |  |
| `--oauth` |  | entra pela página oficial do Qobuz no navegador |  |
| `--oauth-no-browser` |  | OAuth sem callback local: cole a URL de retorno (iPad/EC2) |  |
| `--manual` |  | o mesmo que -l: atualiza e-mail e token |  |
| `--json` |  | JSON bruto da conta (endpoint user/get) |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

## logout

Apaga o login salvo neste aparelho, sem apagar preferências.

**Uso:** `qobuz-dl logout`

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

## retry

Baixa de novo só o que faltou/falhou; sem falho, álbuns baixados.

**Uso:** `qobuz-dl retry [N|PASTA] [--atalho] [--simular]`

**Saída diferente de 0:** 1 se algum falho da fila continuou falho ou a fila estava ocupada; 2 se o N do retry não existe; sem falha, 0 com 'Nenhuma falha para repetir.'

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `N|PASTA` | `N|PASTA` | N = só o N-ésimo falho; PASTA = álbuns baixados; vazio = falhos da fila |  |
| `--simular` |  | lista os falhos que o retry tentaria, sem baixar nem mexer na fila |  |
| `--atalho` |  | modo Atalho do iOS: etapas no banner e só o resumo total no fim |  |
| `--atalho-json` |  | com --atalho: linha JSON no resumo final, para o Atalho ler |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

## sync-favorites

Sincroniza os favoritos com o catálogo local e baixa o que falta.

**Uso:** `qobuz-dl sync-favorites [opções]`

**Apelidos:** `sf`

**Saída diferente de 0:** 1 se algum download falhou

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `--download-new` |  | baixa os álbuns favoritados desde a última sincronização |  |
| `--download-missing` |  | baixa todos os favoritos ainda incompletos no disco |  |
| `--limit` | `N` | máximo de álbuns baixados por execução |  |
| `--every` | `MIN` | repete a sincronização a cada MIN minutos (modo contínuo/NAS) |  |
| `--dry-run` |  | só mostra o diff (novos/removidos); não grava nem baixa |  |
| `--yes`, `-y` |  | não pede confirmação antes de baixar |  |
| `--no-sentinel` |  | não grava .streamrip.json (sentinela) nas pastas dos álbuns |  |
| `-d`, `--directory` | `PASTA` | diretório para os downloads (padrão: "~/Qobuz Downloads") | `~/Qobuz Downloads` |
| `--no-lrc-files` |  | letra só embutida, sem arquivo .lrc/.ttml (legado de --lyrics-location) |  |
| `-q`, `--quality` | `QUALIDADE` | qualidade: 5 = MP3 320, 6 = FLAC 16/44,1, 7 = 24 até 96 kHz, 27 = 24 acima (padrão: 27) | `27` |
| `--albums-only` |  | não baixa singles, EPs ou lançamentos de vários artistas (VA) |  |
| `--no-m3u` |  | não cria arquivos .m3u ao baixar playlists |  |
| `--no-fallback` |  | sem tentar outra qualidade: pula o que não há na qualidade pedida |  |
| `--no-db` |  | ignora e não consulta o banco de dados |  |
| `-ff`, `--folder-format` | `PADRÃO` | padrão de nome das pastas (ex.: "{album_artist} - {album_title}"; chaves no fim) |  |
| `-fbff`, `--fallback-folder-format` | `PADRÃO` | padrão de pasta de reserva, se o principal falhar |  |
| `-tf`, `--track-format` | `PADRÃO` | padrão de nome das faixas (ex.: "{track_number} - {track_title}"; chaves no fim) |  |
| `-s`, `--smart-discography` |  | filtra álbuns de spam/tributos na discografia do artista |  |
| `--verify-download` |  | decodifica cada faixa com ffmpeg após baixar, p/ detectar corrupção |  |
| `--ffmpeg-location` | `PASTA_OU_ARQUIVO` | pasta ou arquivo do ffmpeg (ou ffmpeg_location no config.ini) |  |
| `--progress-json` |  | progresso em JSON, um evento por linha (para scripts) |  |
| `--no-progress` |  | sem barra de progresso (ou progress_bar = false no config.ini) |  |
| `--check-storage` |  | verifica o espaço livre antes de iniciar cada álbum (padrão) |  |
| `--no-check-storage` |  | desativa a verificação automática de espaço livre antes do álbum |  |
| `--limit-rate` | `TAXA` | limite de velocidade (ex.: 500k, 2M; 0 desliga; ou limit_rate no config) |  |
| `--delay` | `SEGUNDOS` | espera SEGUNDOS entre faixas (aceita frações, ex.: 0.5) |  |
| `--playlist-as-albums` |  | itens de playlist nas pastas dos álbuns de origem |  |
| `--no-lyrics` |  | não busca nem injeta letras nesta sessão |  |
| `--no-embed-lyrics` |  | letra só em arquivo .lrc/.ttml, sem embutir (legado de --lyrics-location) |  |
| `--provedor`, `--lyrics-provider` | `NOME` | só esta fonte de letra (vírgula ou repita; fontes no fim da ajuda) |  |
| `--only-synced-lyrics` |  | só letra sincronizada (regra absoluta; plana/TTML sem tempos sai) |  |
| `--no-only-synced-lyrics` |  | legado aceito, sem efeito: plain nunca entra (só sincronizada) |  |
| `--lyrics-word-sync` |  | letra por palavra quando a fonte oferece (tradução no mesmo tempo) |  |
| `--no-lyrics-word-sync` |  | letra linha por linha nesta sessão (padrão; Neutron) |  |
| `--lyrics-auto-translation` |  | tradução do Google (opt-in; envia as linhas ao Google; só sem tradução humana) |  |
| `--no-lyrics-auto-translation` |  | desliga a tradução automática nesta sessão (nada vai ao Google) |  |
| `--lyrics-format` | `FORMATO` | formato da letra: lrc, ttml ou ambos (padrão: lrc; ou lyrics_format no config) |  |
| `--lyrics-location` | `LOCAL` | local da letra: embutida, arquivo ou ambos (padrão: embutida; ou lyrics_location) |  |
| `--lyrics-translation-layout` | `LAYOUT` | tradução juntas (padrão) ou separadas (campo LYRICS-<LANG>; player comum não lê) |  |
| `--multi-tags` |  | artistas/compositores/gêneros como tags múltiplas; desligado, texto "A, B" |  |
| `--no-multi-tags` |  | artistas/compositores/gêneros como texto único "A, B" nesta sessão |  |
| `--booklet-only` |  | baixa só o encarte digital e os PDFs extras, sem as faixas |  |
| `--native-lang` |  | metadados no idioma nativo da conta, sem forçar inglês |  |
| `--no-credits` |  | não gera o arquivo de créditos (Digital Booklet.txt) |  |
| `--with-credits` |  | gera o arquivo de créditos, mesmo desligado no config.ini |  |
| `--no-album-artist-tag` |  | não adiciona a tag do artista do álbum |  |
| `--no-album-title-tag` |  | não adiciona a tag de título do álbum |  |
| `--no-track-artist-tag` |  | não adiciona a tag do artista da faixa |  |
| `--no-track-title-tag` |  | não adiciona a tag de título da faixa |  |
| `--no-release-date-tag` |  | não adiciona a tag da data de lançamento |  |
| `--no-media-type-tag` |  | não adiciona a tag do tipo de mídia (media type) |  |
| `--no-genre-tag` |  | não adiciona a tag do gênero |  |
| `--no-replaygain-tag` |  | não adiciona as tags de ReplayGain |  |
| `--no-album-url-tag` |  | não adiciona a tag do link do álbum no Qobuz |  |
| `--no-track-number-tag` |  | não adiciona o número da faixa |  |
| `--no-track-total-tag` |  | não adiciona o total de faixas |  |
| `--no-disc-number-tag` |  | não adiciona o número do disco |  |
| `--no-disc-total-tag` |  | não adiciona o total de discos |  |
| `--no-composer-tag` |  | não adiciona a tag do compositor |  |
| `--no-conductor-tag` |  | não adiciona a tag do regente (música clássica) |  |
| `--no-ensemble-tag` |  | não adiciona a tag do conjunto/orquestra/coro (música clássica) |  |
| `--no-work-tag` |  | não adiciona a tag da obra (música clássica) |  |
| `--no-credits-tag` |  | não adiciona as tags de créditos (produtor, mixagem, letrista...) |  |
| `--no-release-type-tag` |  | não adiciona a tag RELEASETYPE (album, single, ep, compilation, live) |  |
| `--no-link-tags` |  | links só no COMMENT, sem tags próprias de link |  |
| `--no-explicit-tag` |  | não adiciona a tag de conteúdo explícito |  |
| `--musicbrainz` |  | grava IDs do MusicBrainz quando tudo confere (cerca de 1 s/faixa) |  |
| `--no-copyright-tag` |  | não adiciona a tag de copyright |  |
| `--no-label-tag` |  | não adiciona a tag da gravadora/selo |  |
| `--no-upc-tag` |  | não adiciona a tag do UPC/código de barras |  |
| `--no-isrc-tag` |  | não adiciona a tag do ISRC |  |
| `-e`, `--embed-art` |  | embute a capa no arquivo de áudio |  |
| `--og-cover` |  | capa Apple HQ primeiro (padrão; og_cover=false usa só a do Qobuz) |  |
| `--no-og-cover` |  | só capa do Qobuz nesta sessão, mesmo com og_cover=true no config.ini |  |
| `--no-embed-art` |  | não embute a capa nesta sessão (cover.jpg continua sendo salvo) |  |
| `--no-cover` |  | não baixa a arte da capa |  |
| `--embedded-art-size` | `TAMANHO` | tamanho da capa embutida: 50, 100, 150, 300, 600, max ou org (padrão: org) |  |
| `--saved-art-size` | `TAMANHO` | tamanho da capa salva: 50, 100, 150, 300, 600, max ou org (padrão: org) |  |
| `--multiple-disc-prefix` | `PREFIXO` | prefixo dos discos em álbuns com vários (padrão: CD, ou o do config.ini) |  |
| `--multiple-disc-one-dir` |  | todos os discos na mesma pasta, sem subpasta por disco |  |
| `--continuous-track-numbers` |  | numeração seguida entre discos (1 a 11); nome do arquivo segue por disco |  |
| `--multiple-disc-track-format` | `FORMATO` | padrão de nome das faixas em álbuns com vários discos |  |
| `--max-workers`, `--concurrency` | `N` | downloads paralelos (padrão: 3; 1 = sequencial; ou max_workers no config) |  |
| `--segment-workers` | `N` | threads do download segmentado de reserva (fallback) |  |
| `--download-parts` | `N` | conexões por arquivo (1 a 4; padrão: 1); sem suporte, volta a 1 |  |
| `--no-pipeline` |  | desliga o pipeline (tags/letras não rodam em paralelo aos downloads) |  |
| `--adaptive-workers` |  | ajusta os downloads simultâneos conforme falhas de rede (até --max-workers) |  |
| `--events` | `ARQUIVO` | evento JSON por linha em ARQUIVO (use - para o stderr) |  |
| `--on-complete` | `COMANDO` | roda COMANDO ao concluir cada álbum/faixa/playlist (dados em QOBUZ_DL_*) |  |
| `--on-error` | `COMANDO` | roda COMANDO quando um álbum/faixa/playlist termina incompleto |  |
| `--on-finish` | `COMANDO` | roda COMANDO uma vez, no fim da sessão de download |  |
| `--webhook` | `URL` | envia os eventos concluídos por POST (JSON) para esta URL |  |
| `--ntfy` | `TOPICO_OU_URL` | notifica no ntfy (tópico, ou URL do seu servidor) ao fim da sessão |  |
| `--rescan` | `SERVIDORES` | reescaneia a biblioteca: navidrome, subsonic, plex ou jellyfin (vírgula) |  |
| `--atalho` |  | modo Atalho do iOS: etapas no banner e só o resumo total no fim |  |
| `--atalho-json` |  | com --atalho: linha JSON no resumo final, para o Atalho ler |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

**Chaves de formato:**

- `Pasta (-ff, -fbff)`: album_id, album_url, album_title, album_title_base, album_artist, album_genre, album_composer, label, copyright, upc, barcode, release_date, year, release_type, media_type, format, bit_depth, sampling_rate, quality_tag, quality, album_version, disc_count, track_count
- `Faixa (-tf)`: album_title, album_title_base, album_artist, track_id, track_artist, track_composer, track_number, isrc, bit_depth, sampling_rate, track_title, track_title_base, version, year, disc_number, release_date, quality_tag, quality, format
- `Nota`: release_type é calculado (prefira ele); media_type vem cru da API e pode divergir.

**Fontes de letra (--provedor):**

- `Ordem da cascata`: qobuz, lrcred, betterlyrics, binilyrics, musixmatch, unison, lyricsplus, simpmusic, lrclib, kugou, megalobiz
- `Nota`: sem --provedor usa todas; escolher algumas não muda a ordem. SimpMusic precisa do ID do vídeo do YouTube nos metadados.

## artists

Revisa artistas seguidos em ordem alfabética ou por sorteio.

**Uso:** `qobuz-dl artists [--modo alfabetica|sorteio] [--sem-sincronizar] [--json] [--criar-playlist-vazia --id-artista ID [--abrir-perfil]] [--sincronizar-checklist [ARQUIVO] [--espelhar] [--atualizar-seguidos]]`

**Apelidos:** `artist-review`

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `--modo` | `MODO` | alfabetica (lista todos) ou sorteio (um artista); padrão: alfabetica | `alfabetica` |
| `--sem-sincronizar` |  | usa o catálogo local sem consultar favoritos e discografias no Qobuz |  |
| `--json` |  | artistas em JSON (id, nome, URL), sem interface interativa |  |
| `--sincronizar-checklist` | `ARQUIVO` | traz a checklist do Apple Notas p/ o banco (sem ARQUIVO, a padrão) |  |
| `--espelhar` |  | com --sincronizar-checklist: a Nota manda e reabre desmarcados |  |
| `--atualizar-seguidos` |  | com --sincronizar-checklist: atualiza os seguidos antes (login) |  |
| `--criar-playlist-vazia` |  | cria playlist privada vazia com o nome do artista (requer --id-artista) |  |
| `--id-artista` | `ID` | ID Qobuz do artista para --criar-playlist-vazia |  |
| `--abrir-perfil` |  | abre o perfil do artista depois de criar a playlist vazia |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

## scan

Casa uma pasta de música com o catálogo local; funciona offline.

**Uso:** `qobuz-dl scan [opções] [PASTA]`

**Apelidos:** `library-scan`

**Saída diferente de 0:** 1 se a pasta não existe

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `PASTA` | `PASTA` | pasta a varrer (padrão: diretório de downloads) |  |
| `--dry-run` |  | classifica e reporta sem gravar nada |  |
| `--no-sentinel` |  | não grava .streamrip.json (use em montagens somente-leitura) |  |
| `--no-adopt` |  | não adota pastas com ID fora dos favoritos no catálogo |  |
| `--no-review` |  | não pergunta sobre os casos duvidosos |  |
| `--rescan` |  | reexamina também pastas que já têm sentinela |  |
| `--max-depth` | `N` | profundidade máxima de pastas (padrão: 4) | `4` |
| `--fuzzy-threshold` | `0-1` | similaridade mínima para sugerir um candidato (padrão: 0.85) | `0.85` |
| `--json` | `ARQUIVO` | salva o relatório completo em JSON no ARQUIVO |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

## library

Consulta e mantém o catálogo local (status, missing, review...).

**Uso:** `qobuz-dl library [ação] [opções]`

**Apelidos:** `lib`

**Saída diferente de 0:** 1 em reconcile com sentinelas inválidas; 2 para ação desconhecida ou --json em reset-stuck/unmark

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `ação` | `ação` | uma de: status, missing, list, history, review, reconcile, reset-stuck, unmark, exportar-favoritos | `status` |
| `ALVO` | `ALVO` | pasta (reconcile) ou ID do álbum (unmark) |  |
| `--limit` | `N` | limita a listagem a N itens |  |
| `--fix` |  | reconcile: devolve a not_downloaded o que sumiu do disco |  |
| `--dry-run` |  | reconcile: só reporta, sem gravar |  |
| `--json` |  | saída em JSON (em review, o relatório completo) |  |
| `--report` | `ARQUIVO` | com review, grava HTML/CSV sem sobrescrever um arquivo existente |  |
| `--duplicates` |  | com review: calcula duplicatas locais (pode demorar) |  |
| `--catalog` |  | com review: compara sentinelas e catálogo, sem gravar |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

## organize

Reaplica os formatos de pasta/faixa aos arquivos, sem rede.

**Uso:** `qobuz-dl organize [opções] [PASTA]`

**Apelidos:** `rename`

**Saída diferente de 0:** 1 se houve conflito ou erro ao mover arquivos

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `PASTA` | `PASTA` | biblioteca a reorganizar (padrão: directory do config.ini) |  |
| `-ff`, `--folder-format` | `FORMATO` | formato de pasta a aplicar (padrão: folder_format do config.ini) |  |
| `-tf`, `--track-format` | `FORMATO` | formato de faixa a aplicar (padrão: track_format do config.ini) |  |
| `--dry-run` |  | prévia somente leitura; não move arquivos nem cria journal |  |
| `--show-files` |  | com --dry-run, lista cada arquivo e os caminhos relativos |  |
| `--include-playlists` |  | inclui a pasta Playlist (por padrão, ela é preservada) |  |
| `--no-undo` |  | não registra movimentos para --undo (não recomendado) |  |
| `--undo` | `ID` | restaura a última execução ou a execução informada no journal |  |
| `--undo-list` |  | lista as execuções registradas disponíveis para desfazer |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

## doctor

Diagnostica instalação e biblioteca (--fix corrige o seguro).

**Uso:** `qobuz-dl doctor [--fix] [--dry-run] [--json]`

**Apelidos:** `check`

**Saída diferente de 0:** 1 se alguma verificação deu FAIL (avisos não contam)

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `--fix` |  | corrige o que é seguro (permissão do config, pasta de downloads, lixeira) |  |
| `--dry-run` |  | nunca apaga: só reporta o que a limpeza da lixeira liberaria |  |
| `--json` |  | saída em JSON, para scripts |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

## config

Mostra e altera o config.ini sem editor; credenciais ocultas.

**Uso:** `qobuz-dl config [show|path|get|set|reset|completar|perfis|preferencias|backup] [CHAVE] [VALOR]`

**Apelidos:** `cfg`

**Saída diferente de 0:** 1 se o config.ini não existe ou está vazio, a opção não existe, o valor é recusado ou o arquivo não pôde ser gravado; 2 se falta CHAVE ou VALOR

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `AÇÃO` | `AÇÃO` | show, path, get, set, reset, completar, perfis, preferencias ou backup | `show` |
| `CHAVE` | `CHAVE` | chave do config.ini (get/set) |  |
| `VALOR` | `VALOR` | novo valor da chave (set) |  |
| `--nova` |  | com 'set': cria a opção se ela ainda não existir |  |
| `-y`, `--yes` |  | com 'reset': não pede confirmação |  |
| `--json` |  | saída em JSON, para scripts |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

## duplicates

Acha faixas repetidas e diz qual cópia fica; só lista por padrão.

**Uso:** `qobuz-dl duplicates [PASTA] [--por-isrc] [--mover | --desfazer | --historico | --versoes] [--json]`

**Apelidos:** `dups`

**Saída diferente de 0:** 1 se a pasta não existe, se o --desfazer deixou algo sem devolver ou se algum arquivo não pôde ser movido

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `PASTA` | `PASTA` | biblioteca a verificar (padrão: directory do config.ini) |  |
| `--mover` |  | move as cópias a mais para PASTA/_duplicatas |  |
| `--desfazer` |  | devolve ao lugar o que o último --mover tirou |  |
| `--historico` |  | lista as faixas baixadas mais de uma vez (do histórico de downloads) |  |
| `--versoes` |  | só informa versões diferentes da mesma música; nunca move |  |
| `--por-isrc` |  | agrupa também pelo ISRC (mesma gravação em outro lançamento) |  |
| `--json` |  | saída em JSON, para scripts |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

## cleanup

Limpa temporários abandonados e pastas vazias; simula por padrão.

**Uso:** `qobuz-dl cleanup [PASTA] [--apagar] [--idade HORAS] [--force]`

**Apelidos:** `clean`

**Saída diferente de 0:** 1 se a pasta não existe

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `PASTA` | `PASTA` | biblioteca a limpar (padrão: directory do config.ini) |  |
| `--apagar` |  | remove de verdade (sem isto, só simula) |  |
| `--force` |  | só vale com --apagar (força a lixeira); sozinho nunca apaga |  |
| `--idade` | `HORAS` | idade mínima dos temporários, em horas (padrão: 24) |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

## fila

Fila única Qobuz + Tidal do Atalho: adicionar, listar, baixar...

**Uso:** `qobuz-dl fila [adicionar|listar|nome|repetir|retry|limpar|baixar|remover] [LINK ...]`

**Saída diferente de 0:** 2 se falta o link (adicionar, nome), o argumento é inválido ou algum link adicionado não é do Qobuz; com baixar/retry, 1 se algum link não baixou (ele fica em .falhou; 'qobuz-dl retry' baixa o que faltou) ou se a fila estava ocupada por outro download; retry sem falha sai 0

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `AÇÃO` | `AÇÃO` | adicionar, listar, nome, repetir, retry, limpar, baixar ou remover | `listar` |
| `LINK` | `LINK` | links, ou o alvo da ação (limpar: tudo/pendentes/falhos; remover: posição) |  |
| `--max-workers`, `--concurrency` | `N` | downloads paralelos (padrão: 3; 1 = sequencial; ou max_workers no config) |  |
| `--segment-workers` | `N` | threads do download segmentado de reserva (fallback) |  |
| `--download-parts` | `N` | conexões por arquivo (1 a 4; padrão: 1); sem suporte, volta a 1 |  |
| `--simular` |  | adicionar/retry: só mostra o que faria, sem gravar nem baixar |  |
| `--atalho` |  | modo Atalho do iOS: etapas no banner e só o resumo total no fim |  |
| `--atalho-json` |  | com --atalho: linha JSON no resumo final, para o Atalho ler |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

## adicionar

Coloca links Qobuz/Tidal na fila única, confirmando o nome.

**Uso:** `qobuz-dl adicionar LINK [LINK ...] [--simular] [flags de download]`

**Apelidos:** `add`

**Saída diferente de 0:** 2 se falta o link ou algum link não é do Qobuz/Tidal (o mesmo que 'fila adicionar'; --simular não grava)

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `LINK` | `LINK` | links do Qobuz/Tidal p/ a fila única |  |
| `--max-workers`, `--concurrency` | `N` | downloads paralelos (padrão: 3; 1 = sequencial; ou max_workers no config) |  |
| `--segment-workers` | `N` | threads do download segmentado de reserva (fallback) |  |
| `--download-parts` | `N` | conexões por arquivo (1 a 4; padrão: 1); sem suporte, volta a 1 |  |
| `--simular` |  | mostra o que entraria, sem gravar nem consultar o nome |  |
| `--atalho` |  | modo Atalho do iOS: etapas no banner e só o resumo total no fim |  |
| `--atalho-json` |  | com --atalho: linha JSON no resumo final, para o Atalho ler |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

## sync-db

Restaura no banco os IDs das faixas que já estão na pasta.

**Uso:** `qobuz-dl sync-db [PASTA]`

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `PASTA` | `PASTA` | pasta a varrer (padrão: a do config.ini) |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

## watch

Observa a pasta e injeta letras em arquivos novos.

**Uso:** `qobuz-dl watch [PASTA]`

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `PASTA` | `PASTA` | pasta a observar (padrão: a do config.ini) |  |
| `--only-synced-lyrics` |  | só letra sincronizada (regra absoluta; plana/TTML sem tempos sai) |  |
| `--no-only-synced-lyrics` |  | legado aceito, sem efeito: plain nunca entra (só sincronizada) |  |
| `--lyrics-word-sync` |  | letra por palavra quando a fonte oferece (tradução no mesmo tempo) |  |
| `--no-lyrics-word-sync` |  | letra linha por linha nesta sessão (padrão; Neutron) |  |
| `--lyrics-auto-translation` |  | tradução do Google (opt-in; envia as linhas ao Google; só sem tradução humana) |  |
| `--no-lyrics-auto-translation` |  | desliga a tradução automática nesta sessão (nada vai ao Google) |  |
| `--lyrics-format` | `FORMATO` | formato da letra: lrc, ttml ou ambos (padrão: lrc; ou lyrics_format no config) |  |
| `--lyrics-location` | `LOCAL` | local da letra: embutida, arquivo ou ambos (padrão: embutida; ou lyrics_location) |  |
| `--lyrics-translation-layout` | `LAYOUT` | tradução juntas (padrão) ou separadas (campo LYRICS-<LANG>; player comum não lê) |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

## update

Confere o PyPI e atualiza pelo jeito certo da instalação.

**Uso:** `qobuz-dl update [--check] [-y] [--json]`

**Apelidos:** `upgrade`

**Saída diferente de 0:** 1 se não conseguiu consultar o PyPI ou o pip falhou; com --check, 10 se há versão mais nova

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `--check` |  | só confere: código de saída 0 se está em dia, 10 se há versão nova |  |
| `-y`, `--yes` |  | não pergunta antes de rodar a atualização |  |
| `--json` |  | saída em JSON, para scripts |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

## completion

Imprime o script de autocompletar do shell (bash, zsh, fish...).

**Uso:** `qobuz-dl completion bash|zsh|fish|powershell`

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `SHELL` | `SHELL` | bash, zsh, fish ou powershell (pwsh) |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

## hooks

Exemplos de hooks por shell; dados em variáveis QOBUZ_DL_*.

**Uso:** `qobuz-dl hooks exemplos`

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `AÇÃO` | `AÇÃO` | o que mostrar (padrão: exemplos) | `exemplos` |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) |  |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

## Flags globais

Valem antes do comando (`qobuz-dl -v stats`) e, as de saída, também depois dele.

| Opção | Valor | O que faz | Padrão |
| :--- | :--- | :--- | :--- |
| `--version` |  | mostra a versão e sai |  |
| `-r`, `--reset` |  | cria/reseta o arquivo de configuração |  |
| `-p`, `--purge` |  | apaga o banco de dados de IDs baixados |  |
| `--sync-db` | `PASTA` | restaura no banco os IDs das faixas que já estão na pasta |  |
| `--find-duplicates` | `PASTA` | acha duplicatas por impressão digital de áudio (Chromaprint) |  |
| `--watch` | `PASTA` | observa a pasta e injeta letras em arquivos novos |  |
| `-sc`, `--show-config` |  | mostra a configuração atual |  |
| `-v`, `--verbose` |  | mostra mensagens de diagnóstico (nível DEBUG) |  |
| `--quiet` |  | só avisos e erros, sem barra de progresso (cron/scripts) |  |
| `--no-color` |  | desliga as cores ANSI (respeita também a variável NO_COLOR) |  |
| `--ui` | `MODO` | densidade visual: auto, compact ou comfortable (cartao/compacto/tabela viram --layout) | `auto` |
| `--layout`, `--interactive-layout` | `MODO` | layout do seletor: auto, cartao, compacto ou tabela |  |
| `--log-level` | `NIVEL` | nível do logger: DEBUG, INFO, WARNING, ERROR ou CRITICAL |  |
| `--perfil`, `--profile` | `NOME` | outra conta: config, token e bancos em perfis/NOME (ou QOBUZ_DL_PROFILE) |  |
| `--proxy` | `URL` | proxy em todas as conexões: http, https ou socks5 (ou QOBUZ_DL_PROXY) |  |

## Códigos de saída

| Código | Significado |
| :--- | :--- |
| `0` | deu certo |
| `1` | falhou, no todo ou em parte |
| `2` | uso errado: ação desconhecida ou argumento que falta |
| `130` | interrompido com Ctrl+C |
