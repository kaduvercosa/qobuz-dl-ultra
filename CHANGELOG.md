# Changelog

Todas as mudanças relevantes do qobuz-dl-ultra ficam aqui, no formato
[Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e com versões no
padrão do projeto (`qobuz_dl/__init__.py`).

> As seções de **2.6.1 a 2.6.5.4** foram reconstruídas a partir dos assuntos dos
> commits e das tags, então são um resumo; os detalhes estão em
> `git log vANTERIOR..vNOVA`. O que vem antes da 2.6.1 não foi listado: veja as tags.
> As seções de **2.6.9.1 a 2.6.9.5** foram separadas em 2026-12-13 a partir da
> antiga seção *Não lançado*, item a item, pela primeira tag que contém cada um.

Ao mudar algo, acrescente uma linha em **Não lançado** na mesma hora; ao
publicar, renomeie a seção para a nova versão e a data.

## Não lançado

- **Painel/resumo/versão (sem publicar):** respiro painel->demora
  sincronizado (viva só prefixa branco sem branco prévio/fora de
  bloco, permanente na mesma linha; ponte local + API do núcleo
  novo por detecção), `step_inline`/viva truncados por células a
  largura-1 (piso 8), barra tqdm ativa suprime viva/step_inline
  (stall no postfix), stdout redirecionado + stderr TTY vive no
  stderr e sem TTY nada de transitória (tags retro idem). Resumo
  de álbum/faixa com subtítulo ``Artista — Título`` (principal,
  sem duplicar; lote de um artista só idem) e par ``Destino``
  final com qualidade real/``[INCOMPLETE]``. Filename padrão com
  ``({version})`` (faixa e multi-disco; núcleo antigo ganha ponte
  local, custom já salvo preservado como escrito, sufixo explícito
  não duplica -- ``Live Forever`` + ``Live`` mantém, 🅴 último,
  playlist ``{track_title}`` sem duplicar, organize extrai a
  versão da faixa do TITLE sem tag VERSION, nunca a do álbum).

- **Renomeio seguro: raiz por identidade (sem publicar):** mesma
  regra do `renomear_pasta_seguro` centralizado no ultra-core
  (Devin #138) na cópia local -- raiz configurada por caminho com
  pai symlink e origem pelo caminho real são a mesma pasta e nunca
  renomeiam (antes a comparação textual deixava mover a biblioteca
  inteira); destino descendente com subpasta alheia na origem
  recusa sem deslocar outra edição p/ dentro do álbum (subpasta de
  disco `CD 01` continua); recuperação de falha no meio não trava
  em nível que o `makedirs` falho nem criou.
- **Cobertura com instrumento fixo (sem publicar):** `core =
  "ctrace"` no `[tool.coverage.run]` (branch segue ligado) e piso
  explícito do coverage -- `>=7.18.1` na perna do gate do CI e no
  extra `dev-full` (`>=7.16,<7.17` no Python 3.10), `>=7.10.7` no
  `dev` que vai p/ o a-Shell. No Python 3.14+ o padrão sysmon com
  branch erra nos dois sentidos (linha após `async for` que levanta
  conta como executada, coveragepy#2303; saída por raise vira
  parcial falso), então local media outro instrumento que o gate
  (Linux 3.12/Codecov) sem aviso; e sem piso a versão vinha só
  transitiva do pytest-cov. Metas intactas: projeto 84, patch 60.
- **Renderer e pasta do ultra-core #137, paralelo sem ordem (sem
  publicar; PyPI segue 2.8.3):** o download paralelo não ordena nem
  segura a exibição entre faixas -- `Baixando`/`Concluído` saem com
  flush imediato à medida que acontecem (faixa travada não trava o
  terminal), só a coerência da mesma faixa é garantida (Baixando
  sempre antes do Concluído, tardio suprimido). Um branco entre o
  Concluído do Digital Booklet e o primeiro Baixando, nenhum entre
  blocos de faixa, painel com um branco antes/depois e linha viva
  única após 5 s sem saída nomeando a espera (timeout de vigia não
  congela o display). A ordenação por álbum continua só no `tags`.
  Pasta padrão pelo cálculo do núcleo (formato + qualidade real,
  `[FLAC 24/48]`; misto lista as distintas sem prometer teto;
  `organize` sonda os arquivos e álbum misto fica numa pasta só,
  com capa/booklet juntos, em vez de virar pastas parciais).
  Núcleo antigo (pin/publicado) recebe ponte local equivalente;
  clones editáveis desencontrados funcionam nas duas direções.
  HTTP 200 sem áudio (corpo vazio ou nenhum byte em 30 s) é falha
  nomeada e retentável com link novo a cada tentativa (direto e
  segmentado); persistindo, descer de qualidade só com setinha
  explícita e motivo (`24b até 96kHz -> 16b/44.1kHz`), e faixa
  travada não segura as outras no paralelo. Validação no aparelho
  pendente após Pull.

- **Existente incompleto honesto + renderer do núcleo (sem
  publicar; PyPI segue 2.8.3):** faixa já no disco (pasta limpa ou
  `[INCOMPLETE]`) é auditada localmente -- letras sincronizadas
  (ou ausência provada), tags, COMMENT técnico, capa embutida e
  ordenação exata -- e completada sem duplicar nem rebaixar áudio
  ou capa válida; completa provada não pede stream nem rede à
  toa, e `Já existe` sai acentuado. Erro de letra/capa/tags vira
  parcial honesto em resumo, relatório, sentinela
  (`incompletudes`), eventos/Atalho, JSON e `retry` (inclusive
  descoberto pela sentinela), nunca `Concluído` completo;
  `[INCOMPLETE]` só sai com letras/tags/capa/booklet provados,
  senão mantém/restaura. Blocos do paralelo saíam na ordem do
  álbum pelo gate local (removido na fatia do renderer #137
  acima) e o espaçamento consome o renderer único
  do ultra-core novo (sem branco entre Baixando/Concluído, painel
  com um respiro antes/depois), com ponte equivalente no núcleo
  do pin e clones editáveis desencontrados funcionando. Motivo
  repetido agrega uma vez com contagem; booklet volta a levar
  🅴 final com núcleo novo, sem `[E]` novo.

- **Retomada `[INCOMPLETE]` completa + respiro do painel + classe
  nas letras (sem publicar; PyPI segue 2.8.3):** baixar de novo o
  mesmo álbum cuja pasta está `[INCOMPLETE]`/`[IN PROGRESS]`
  (variantes de caixa/espaço e tag de qualidade antiga incluídas,
  identidade confirmada desempatando homônimos) retoma na mesma
  pasta, sem duplicar nem rebaixar o áudio já entregue -- faixa
  existente (inclusive em outro formato/nome, ex.: FLAC gravado
  com a config agora em MP3) completa tags, capa embutida e letra
  no mesmo arquivo, a faltante baixa, e o marcador só sai quando
  tudo completa; falha mantém `[INCOMPLETE]`. `retry` refaz só
  pendente/parcial e completa as existentes da pasta incompleta;
  force interno sobrescreve no mesmo lugar, sem cópia ao lado.
  Painel do álbum deixa exatamente um branco antes e um depois
  (``Capa salva`` não fica agarrada na borda nem ganha segundo
  branco do separador seguinte), nas duas versões do núcleo.
  Overrides de letras declaram a assinatura nova com
  `classe_atual` (provedor/candidata/final) e `_deliver` explícito:
  classe do alvo sobe em qualquer rank, gravada melhor nunca
  rebaixa, plain nunca vence; núcleo publicado antigo continua
  servindo sem receber argumento que não declara. Mypy completo
  verde (134 arquivos) contra núcleo publicado, pin do CI e núcleo
  novo, sem nenhum `type: ignore` no pacote e baseline vazio:
  causas corrigidas nos tipos/assinaturas (import canônico do
  `lyrics_comment`, lambda/`_base`/`isinstance` redundante no
  downloader, captura da caixa sem trocar método, ponte
  `_limpar_pendente` tipada no helper, `windll` dinâmico,
  `remove_option` no DEFAULT, guarda do `download_fn`,
  `error -> NoReturn`, `Action.__call__` tipado e `parametros`
  como `Mapping`).

- **Layout da tradução juntas/separadas (sem publicar; PyPI segue
  2.8.3):** `lyrics_translation_layout = juntas|separadas`, padrão
  juntas -- original e tradução intercalados em `LYRICS` no mesmo
  timestamp, padrão de fato dos players (Neutron), sem campo
  `LYRICS-<LANG>` duplicado. Separadas é opt-in com aviso explícito
  (config exemplo/help/preferências/assistente/doctor): `LYRICS` só
  original e `LYRICS-<LANG>` só tradução, sem duplicar, mas nenhum
  player comum lê o campo e a tradução fica invisível na maioria
  (no Neutron, só o original). O layout só muda a LRC embutida:
  sidecar `.lrc` continua juntas e TTML leva a tradução no
  cabeçalho, em qualquer formato x local. Compatibilidade com o
  núcleo: `lyrics_separate_translation=true/false` equivale a
  separadas/juntas e o layout explícito vence; `config completar`
  acrescenta juntas sem sobrescrever a compat já gravada. Flag
  `--lyrics-translation-layout` no download/`lyrics`/`watch`.
  Migração do já gravado só com `--force` (ou entrega nova): sem
  force o existente fica e o upgrade sincronizado/idioma-alvo já
  nasce no layout; `--force` em juntas remove só o campo exatamente
  igual à tradução da principal, preservando alternativa diferente,
  outro idioma, multivalor restante e word-sync só no campo (FLAC
  Vorbis, MP3 TXXX preservando USLT, M4A freeform pelo núcleo).

- **Só letra sincronizada, regra absoluta + LrcRed forte (sem
  publicar; PyPI segue 2.8.3):** plain nunca é gravada, em nenhuma
  hipótese -- download/fila/`retry`/delegado, `lyrics`/`--force`,
  `watch`, existente, sidecar `.lrc`/`.ttml`/`.txt`, campo de
  tradução e `UNSYNCEDLYRICS`. `only_synced_lyrics=false` antigo e
  `--no-only-synced-lyrics` legado (aceito, sem efeito) não reabrem
  plain; settings/motor/assistente/preferências/`doctor`/`config
  set` só expõem `true` efetivo. Sem sincronizada nada de letra é
  gravado e a existente não é apagada/rebaixada; plain existente só
  sai por upgrade seguro quando a sincronizada entra no mesmo
  destino escolhido (fora da matriz fica intocado; `tags` sozinho
  só sinaliza e aponta o `lyrics`). `lyrics_word_sync=false` é o
  padrão em todos os modos (ausência, exemplo e docs; linha por
  linha), `true` explícito preservado entrega palavra por palavra
  quando a fonte oferece, tradução sempre no mesmo timestamp, e
  `lyrics`/`watch` ganham `--lyrics-word-sync`/
  `--no-lyrics-word-sync` lendo o config. LrcRed: identidade forte
  composta (ISRC/UPC exato + título/versão + artista) vence duração
  divergente do catálogo (PRISCILLA -- HIGH, 2:12 contra 2:28);
  sem identidade forte, a tolerância de duração recusa e TTML plain
  forte também recusa.

- **Marcador 🅴 único (sem publicar):** faixa explícita leva
  exatamente um `🅴` como **último token** do nome do arquivo e do
  `TITLE`/`TITLESORT` — álbum, faixa avulsa, playlist e multi-disco
  (padrão novo com `{explicit}`; template salvo antigo também ganha
  um só) — e faixa limpa não mantém `🅴`/`[E]` final vindo do título
  da API, sem duplicar quando ele já vem marcado; o `🅴` é sempre
  o último token, independente de template customizado ou de onde
  `{explicit}` esteja no formato — marcador antes da versão
  (`X 🅴 (Remix)` → `X (Remix) 🅴` no `TITLE`/`TITLESORT`) ou no
  meio do nome é movido p/ o fim, depois dos sufixos de
  álbum/ID/ISRC/versão/qualidade
  (`Artista - X (Álbum) [123] 🅴`), inclusive no truncamento e no
  orçamento de caminho do Windows. `organize`
  idempotente (`01. X 🅴` nunca vira `01. X 🅴 🅴`) e sem perder o
  marcador quando só há `RATING=Explicit` ou só o `🅴` no `TITLE`;
  `tags` online reconcilia e renomeia só o marcador (sidecars
  junto, proteções contra destino ocupado/symlink, `--dry-run`
  mostra e `--undo` devolve nome e tags; referências conhecidas em
  `.m3u`/`.m3u8`/`.playlist_links.json` são reapontadas junto e
  voltam no `--undo`, referência não migrável preserva o caminho, e
  o plano da renomeação entra no diário antes de mover, p/
  interrupção/cancelamento não deixar nome sem desfazer),
  `tags --offline`
  reconcilia TITLE×advisory do próprio arquivo sem inventar nem
  rebaixar; existente sem marcador com prova forte de ID/ISRC é
  adotado/renomeado em vez de baixar duplicado (sem ocupar destino
  reservado por outra faixa em andamento), e duplicatas/sync
  tratam título com e sem marcador como o mesmo. O `organize`
  também reaponta as referências de playlist das faixas movidas
  (plano, diário e `--undo` juntos, inclusive troca de nomes
  `X`/`X 🅴` e `--undo` repetido sem trocar as entradas de novo;
  referência não migrável bloqueia o álbum), a adoção de existente
  reaponta a playlist antiga junto (não migrável reaproveita no
  caminho atual) e cópia inferior à qualidade real do stream
  entregue (formato/bits/taxa: 24/96 não bloqueia 24/192) não pula
  o upgrade, template com separador colado
  (`{track_title}-[{isrc}]`, `{track_title}_{isrc}`,
  `{track_title}-{track_id}`) não duplica o marcador, sidecar de
  faixas que só diferem na caixa (`Faixa`/`faixa`) pareia pela
  grafia exata sem perder letra, candidatos de playlist e nome
  alternativo de colisão respeitam o teto do Windows medido em
  unidades UTF-16 (🅴 vale 2), capa do álbum
  (`cover.jpg`) nunca vira sidecar de faixa chamada `Cover`, o
  offline canonicaliza todos os valores do `TITLE` (original +
  traduzido) e o M3U gerado inclui a faixa reconhecida pelo sync
  por título+artista sem marcador; URL de streaming em playlist
  movida é preservada (não vira caminho local), colisão em pasta
  longa do Windows preserva o ``(2)`` ou falha com erro claro sem
  travar, e o diário do `organize` registra cada playlist
  reapontada (hash antes/depois) p/ interrupção no meio do lote
  reconciliar e `--undo` com falha de referência ficar parcial e
  repetir só o reapontamento (undo parcial com faixa bloqueada registra progresso por playlist×faixa e a repetição corrige a referência que faltava, sem recalcular as já corrigidas); playlist já restaurada pelo
  rollback (hash de antes) não é invertida de novo no `--undo`,
  nome local com dois-pontos (`Intro: Live.flac`) reaponta como
  caminho (streaming `https:`/`spotify:` intacto, inclusive URL
  com espaço literal; arquivo local ambíguo existente fora do
  mapa, `Data: Live.wav`, recalcula p/ a pasta nova), playlist
  movida bloqueada no `--undo` por cópia na origem fica pendente
  sem corromper a cópia e o progresso por playlist fica no
  diário p/ a nova tentativa não reverter a já restaurada, troca de pastas de álbuns com playlists de
  mesmo nome desfaz sem confundir o conteúdo da outra (hash só no
  caminho atual da própria playlist), a letra anexa
  no booklet pelo mesmo nome canônico da geração (`Álbum [E]` →
  `Álbum 🅴 - Tracklist.txt`, legado cru só como reserva) e
  `{album_title_base}`/`{album_version}` do `folder_format`
  preservam o álbum gravado (pasta não muda pelo marcador da
  faixa). Busca/tracklist também
  saem com `🅴` final (`[E]` nunca é saída nova, só legado
  deduplicado/movido p/ `🅴`); pasta e COMMENT não mudam.

- **Linha viva única da demora/etapa (sem publicar):** o vigia do
  núcleo não escreve mais direto no terminal disputando a linha com
  o vigia local (um apagava a linha do outro e a permanente saía
  duplicada): a saída dele passa pelo slot transitório único local,
  como a arbitragem do deezer -- uma linha só, atualizada no mesmo
  lugar, com um branco antes e respiro só entre blocos/painel:
  a permanente que substitui a viva (`Capa salva`) entra na mesma
  linha, sem `\n` extra, e `Baixando`/`Concluído` não ganham
  branco interno; sem salto nem apagar a tela. Etapa inline (`step_inline`) redesenha no lugar
  (antes cada atualização avançava de linha deixando branco) e a
  demora genérica não disputa enquanto ela está na tela. No
  a-Shell/iPad o stderr sem TTY não desliga mais a linha viva
  (vale stdout TTY/iOS, log redirecionado continua sem transitória)
  e a linha nunca ocupa a última coluna, que no a-Shell quebrava e
  transformava cada redesenho em permanente repetida.

- **`tags`: pergunta, streaming e só capas sem divergência (sem
  publicar):** a pergunta tags/capas só aparece em terminal
  interativo (stdin e stdout TTY) sem flag de modo, depois de
  validar pasta e login; `--quiet`/`--dry-run`/`--offline`/
  `--report`/JSON/Atalho nunca perguntam. Ctrl+C/EOF cancela sem
  gravar (o padrão nunca entra sem Enter -- no a-Shell o prompt em
  thread sumia, o stdin voltava EOF e o programa seguia sozinho;
  agora a leitura no iOS é na thread principal), resposta inválida
  pergunta de novo e o vigia de demora fica pausado durante a
  pergunta (nada de `Aguardando` antes da resposta nem contando o
  tempo de pensar). O streaming sai na ordem certa por álbum
  (painel uma vez, faixas na ordem dentro dele, flush quando a vez
  chega, sem segurar worker), não mais na ordem de conclusão. E o
  modo só capas não regrava tag nenhuma -- nem links Qobuz/Apple,
  nem `COVER_SOURCE`: só a imagem e o trecho dela no `COMMENT`,
  com o resto do comentário intacto.

- **Prioridade PT das letras (sem publicar):** sem
  `lyrics_translation_lang` explícito, o padrão é `pt-BR` (explícito
  preservado como está; `account_language` só vale p/ config antigo
  sem a chave e o assistente nunca sobrescreve a preferência).
  Hierarquia da tradução antes do rank da fonte: PT humana > PT
  automática opt-in > EN humana (reserva da cascata) > outra
  tradução > monolíngue. Letra existente `es+en` sobe p/ PT no
  `lyrics` sem `--force`; `--force` renova sem rebaixar (PT humana
  não sai por EN/automática/monolíngue). O `tags` sinaliza letra
  fora do alvo e aponta o `lyrics`, sem tocar na letra.

- **Dependências com limites seguros (sem publicar):** `httpx[http2,socks]>=0.29,<1`
  no núcleo (constraint do a-Shell em `httpx==0.29.0`, Python puro),
  `pytest>=9,<10` no extra `dev`, `setuptools>=77,<85` no build e
  `vulture>=2.11,<3` no `dev-full`/workflow de qualidade;
  `cryptography<52` e `Pillow<14` só com teto, sem piso, para o
  a-Shell seguir usando o que já vem instalado. `rapidfuzz`/`brotli`
  já estavam fora do iOS (`sys_platform != 'ios'`) e assim ficam.
  `pypa/gh-action-pypi-publish` pinado no SHA
  `7245906fb61fa33a13554f9d5fb856fe61758086` (release/v1), ativo e
  modelo colável juntos. O `pytest-httpx` saiu do extra `dev`
  (0.36.x exige httpx 0.28.*, 1.0 exige Python >= 3.11): a fixture
  `httpx_mock` dos testes de rede é local, sobre o respx já presente,
  valendo no Python 3.10 e no a-Shell. O workflow de changelog é deste
  repositório (dono), sem pin de consumidor atrasado aqui.
- **Auditoria semanal: novidades deduplicadas (sem publicar):**
  chamador atualizado p/ o reutilizável do ultra-core com relatório
  de novidades em issue única (PyPI/OSV, Python/EOL, Actions,
  a-Shell; streaming sem fonte oficial automatizável registrado
  como limitação), atualizado só quando o fingerprint muda, sem
  auto-update; manual com `somente-relatorio` é dry-run. Ruff
  seguro/PR `auditoria/semanal` preservados, nunca merge automático.

### Adicionado
- **Capa Apple única por álbum em `tags` (sem publicar):** a decisão do
  álbum é memoizada por ID, inclusive miss, timeout e exceção; não há
  nova busca Apple por faixa do mesmo álbum nem consenso por faixa, e a
  capa atual é preservada. Faixas sem ID de álbum confiável continuam
  podendo ser avaliadas individualmente. Falha transitória (timeout da
  busca ou da validação da imagem, erro de rede, diário) marca o álbum
  para repetir: o progresso incremental não finaliza essas faixas, sem
  confundir nome de candidato recusado (ex.: álbum "Timeout") com falha.
- **Linha viva de `tags`:** começa separada do bloco anterior, atualiza
  a mesma linha e deixa um espaço antes do próximo resultado ao limpar.
- **Atalho: vigia fecha o banner pela thread principal (sem
  publicar):** download direto travado, o fechamento forçado do
  vigia (thread de fundo) mandava `progress --done` da thread
  errada -- o ios_system só registra a primeira e o banner ficava
  pendurado, com `os._exit` pulando a limpeza principal. Agora o
  pedido acorda a principal (sinal dirigido a ela; `raise_signal`
  da thread de fundo iria p/ ela mesma) e o tique do emissor
  também consome o pedido com o laço vivo: `--done` sai da
  principal antes de sair, uma vez, respeitando canal/SEM_DONE
  (banner do pai quem fecha é o pai). Só sem resposta da
  principal na graça curta é que sai direto, como antes.
  Corrida do fechamento fechada: reivindicar o pedido não o
  retira mais -- ele fica pendente enquanto o `--done` roda e o
  vigia só encerra depois do evento de conclusão, sinalizado com
  o `--done` já terminado (antes via a lista vazia e matava no
  meio, banner aberto); principal travada antes/durante o
  fechamento cai no timeout da graça limitada e encerra direto,
  sem prender infinito.
  Cancelamento auditado: `finalizar(interrompida=True)` já não
  drenava com espera nem fechava o anel em 100% (regressão nova).

- **Atalho: banner aberto sempre fecha, exatamente uma vez (sem
  publicar):** posse do banner sobrevive à transferência p/ o
  emissor; qualquer saída -- erro de sintaxe/validação, dry-run/
  simulação, exceção, ajuda tardia, `SystemExit`, saída forçada
  do vigia -- fecha com `progress --done` uma vez (`finally` do
  `main` + `atexit`), sem fechar o banner do pai delegado/canal/
  `SEM_DONE`. `dl --atalho --dry-run LINK` não abre banner após o
  config (resumo preservado, sem telas); se já abriu, fecha no
  fim. Abreviação longa única do argparse (`--dry`, `--sim`,
  `--per`, `--max`) reconhecida pelo filtro da partida.
- **Atalho: filtro alinhado ao parser, `fila` com opção, `-vv` e `--done` do retry único (master não lançada):** referência pelada sem subcomando (host sem esquema/app/prefixo/`@fila`) é erro de uso do parser e não abre banner (forma sem `dl` é só do udl); `--` antes do subcomando idem, `dl --atalho -- LINK` baixa e opção da `fila` depois da ação com item atrás é erro do argparse; opção válida da `fila` antes/depois da ação conforme o parser (`fila --max-workers 2 baixar`; `--force`/`--limit-rate` na fila do qobuz seguem erro de uso); `-v`/`-vv`/`-vvv` combinados valem, com ação global (`-vr`) não; `--dry-run` não abre banner. Consumidor passa `ULTRA_DL_FILA_EXECUTADOS=i/N` e dono sem canal/SEM_DONE decide o `--done` por ele -- sem sinal de consumidor antigo (posição ambígua do `retry 1` com 2 falhas) fecha em vez de pendurar. Letras retroativas: reversão de candidata recusada mescla por destino (head/.lrc/.ttml) com snapshots pré/pós-derivados atômicos sob a trava do `.lrc` compartilhado -- tradução humana aceita do outro formato (FLAC+MP3 mesmo nome) não é mais apagada pela reversão (CI py310/313), inclusive no adiado por limite/indisponibilidade do Qobuz.
- **Atalho direto/delegado sem banner congelado nem fechamento no meio (master não lançada):** emissor usa o mesmo critério `eh_ios` da partida (a-Shell `darwin` com HOME no container emite `progress`; macOS comum não); opção global com valor antes do subcomando (`--ui compact dl LINK --atalho`, `--opt=valor`) não suprime mais a partida; `retry --simular`/`fila retry --simular` com `QOBUZ_DL_ATALHO=1` não liga partida nem grava andamento falso; consumidor dono do banner passa `ULTRA_DL_FILA_SEM_DONE=1` e o delegado só fecha no fim da rodada. Letras: shim compatível com o núcleo publicado (≤0.10.8) p/ `_inject_metadata` sem `settings`; reversão de candidata recusada volta ao estado anterior aos derivados (MP3 só ID3v1 byte a byte, sem ID3v2 criado no caminho); valor vazio nunca apaga tag (remoção só via `remover_chaves`).
- **Atalho delegado pelo udl sem timeout em 0% (na `master` ainda não lançada):** delegado, partida e emissor escrevem cada tela `progress ...` no arquivo do consumidor (`ULTRA_DL_FILA_PROGRESSO`), que reemite na thread principal -- da thread do filho o comando nativo não chegava ao banner (ios_system só registra a primeira thread). Partida também liga com `--atalho-json`/`QOBUZ_DL_ATALHO=1`, igual deezer, mas só em comando que baixa: consulta (`fila listar`) com o ambiente herdado não liga a partida nem grava andamento falso (devin); partida aceita o a-Shell `darwin` com HOME no container (critério leve igual ultra-core). A outra ponta do protocolo é o PR coordenado do ultra-core, ainda não publicado -- sem o canal, o direto e o consumidor antigo seguem como antes. Direto inalterado; sem tag/release/PyPI/wiki.
- **`tags` retroativo em streaming (na `master` ainda não lançada; a 2.8.3 do PyPI segue como estava):** desenho aprovado em vídeo, igual nos três programas -- cabeçalho no início com um respiro antes e um depois, bloco de cada arquivo com flush assim que ele conclui (também com API, sem esperar o álbum fechar, mesmo em pipe), emissão serializada na ordem de conclusão do `--max-workers` com índice `[03/16]` da posição no lote, painel `ÁLBUM` uma vez por álbum junto do primeiro item concluído dele (mesmo intercalado com outros álbuns; antes repetia ao voltar ao álbum) e linha viva transitória só após 5 s sem bloco (etapa/provedor/tempo e teto quando há, ex.: capa Apple 30 s; some no bloco seguinte, sem linha permanente de demora de 30 s nem resumo de esperas -- o vigia geral fica desligado durante o comando, com a ponte que limpa a linha viva local antes de qualquer linha permanente). `--quiet`/Atalho/JSON explícito não recebem apresentação nem viva; `progress_json` do perfil e `QOBUZ_DL_DEMORA=json` não calam a prévia/resumo. Pipe fechado para o lote em vez de regravar a pasta toda sem leitor. Sem mudança no que é gravado (tags/capa/COMMENT/undo/progresso intactos), sem mexer no ultra-core, sem tag/release/PyPI/wiki; validação no aparelho pendente.
- **TITLESORT/ALBUMSORT exatos (na `master` ainda não lançada; a 2.8.3 do PyPI segue como estava):** `TITLESORT` é cópia exata do `TITLE` final (versão e 🅴 inclusos) e `ALBUMSORT` cópia exata do `ALBUM` final, sem código de ordenação próprio -- player que trata "Die" como artigo alemão ordenava "Die On This Hill" na letra O. Vale no download (sequencial, paralelo, fila/`retry`/delegado e Atalho, mesmo caminho de tags), no `--tag-only`, no `tags` retroativo de catálogo e no local/offline: código antigo errado, duplicado ou só em representação velha (`TXXX:` no MP3, freeform no M4A da sessão) é corrigido/migrado p/ a canônica (FLAC a própria chave, MP3 `TSOT`/`TSOA`, M4A `sonm`/`soal`), catálogo sem título/álbum copia o TITLE/ALBUM local que fica, vazio nunca apaga o sort existente, toggle `no_track_title_tag`/`no_album_title_tag` remove título e sort juntos, `--dry-run` mostra no diff sem gravar, `--undo` restaura e o progresso do `tags` subiu de versão p/ o `--incremental` refazer quem já estava pronto com o código errado. `ARTISTSORT`/`ALBUMARTISTSORT` seguem como hoje e não há mudança visual. Sem tag/release/PyPI/wiki nesta fatia.
- **Capa Apple com teto total de 30 s + diário de erros que aprende (na `master` ainda não lançada; a 2.8.3 do PyPI segue como estava e o ultra-core 0.10.8 já está publicado, pin `ultra-core>=0.10.6,<0.11` compatível com o núcleo antigo e com o novo):** a busca da capa Apple inteira (todas as consultas somadas) agora tem teto nomeado de 30 s igual nos três programas -- 15 s cortava busca lenta que entregaria, e sem teto as consultas somavam minutos segurando tags/lote. Vencido o teto, cai p/ a capa da Qobuz (avisada na linha/nota de sempre, origem no COMMENT) com motivo nomeado, sem travar; a linha viva mostra `teto de 30s (cai em Xs)` (estreito: `teto Xs`). Capa uma vez/primeiro/booklet, casamento por título/versão/total de faixas+vídeos e capa tardia sem rebaixar seguem iguais. O diário que aprende do núcleo (`diario_erros.json` na pasta de config, ao lado do `apple_cover_erros.json`, que fica intacto) recebe capa (fallback `qobuz`; no `tags`, `capa-atual`), letras (instância do programa no motor) e downloads (decisão consultada e falha/sucesso/fallback de qualidade menor registrados por chave em hash, sem segredo nem URL assinada): fonte que falha repetido é pulada ou tem o prazo reduzido nas próximas, sucesso limpa, erro novo nunca é escondido, nada rebaixa qualidade/letra/capa, `--force` e provedor explícito nunca são pulados e download de áudio (fonte única) nunca pula faixa. `QOBUZ_DL_DIARIO_ERROS=off` desliga, `=caminho` troca o arquivo; sem ela vale `ULTRA_DIARIO_ERROS`. Com o núcleo publicado antigo o teto é imposto pelo programa e o diário degrada p/ no-op, sem quebrar o editável no a-Shell. Na mesma fatia, limpezas async: `input()` dentro de fluxo assíncrono (login OAuth, `auth`, assinatura, menu de importação, sync de playlist, correspondência limítrofe, modo do `tags`, reset) vira espera em thread serializada (`perguntar_async`, prompt/EOF/cancelamento preservados, guarda AST nova), a espera do callback OAuth não bloqueia mais o laço e leituras pequenas (arquivo de URLs, JSON do delegado) saem do laço. E o primeiro painel dos retroativos (`lyrics`/`tags`/`organize`) ganha o respiro de um espaço antes que faltava, sem branco duplo. Sem mudança visual além do teto na linha viva e sem tag/release/PyPI/wiki nesta fatia.
- **Capa primeiro, antes do áudio (na `master` ainda não lançada; a 2.8.3 do PyPI segue como estava):** álbum espera a capa do álbum (uma vez) e faixa avulsa/playlist a do seu álbum (cache agrupa, intercalada inclusive) antes do primeiro byte de áudio, p/ a informação da capa (`Capa salva`/fallback/sem-capa, aviso único, sem ramo Capa na árvore) sair primeiro; prazo nomeado de 30 s -- vencido, aviso conciso e o áudio começa sem esperar, com a busca seguindo e a entrega nas tags. Letra continua em paralelo sem serializar; painel/árvore/resumo idênticos. Sem tag/release/PyPI nesta fatia.
- **Limpeza automática da lixeira do a-Shell/iOS (na `master` ainda não lançada; a 2.8.3 do PyPI segue como estava):** no iOS/a-Shell, `~/Documents/.Trash`/`~/.Trash` validados (diretório, não-symlink, pai resolvido confere; symlink interno nunca seguido, a pasta `.Trash` nunca apagada, unidade = item de primeiro nível) são limpos no início de `dl`/`fila baixar`/`retry`/delegado e no `doctor`, no máximo 1x/24 h (marcador compartilhado `~/Documents/.ultra-dl/.trash-auto-clean`; espaço livre < 2 GiB fura o throttle). Regra: itens mais velhos que `trash_retention_days` (padrão 7, 0-365) saem; total acima de `trash_max_size_mb` (padrão 1024, 0 = sem teto) apaga os mais antigos até caber; item com < 1 h nunca sai. Novas chaves `trash_auto_clean=true`/`trash_retention_days=7`/`trash_max_size_mb=1024` na tabela extra local (completar só acrescenta o que falta, escolha existente preservada; `ULTRA_TRASH_AUTO_CLEAN=0/1` sobrescreve). `doctor --fix`/`cleanup --apagar` forçam; `doctor --dry-run` (novo) e a simulação do `cleanup` só reportam o que liberaria; `cleanup --force` sozinho nunca apaga. Linha humana concisa só quando libera algo (rótulo em accent), nada solto em `--quiet`/`--json`/`--atalho`/`progress_json`; item Lixeira no `doctor` e objeto `trash` no `doctor --json` (que agora sai como objeto com `verificacoes` + `trash`). Fora do iOS/a-Shell é no-op. Ponte `auxiliares/lixeira.py`: usa `ultra_core.lixeira` se o núcleo instalado tiver, senão a reserva local idêntica (ultra-core publicado 0.10.6, pin inalterado).
- **Letra e capa em paralelo com o áudio (na `master` ainda não lançada; a 2.8.3 do PyPI segue como estava):** a cascata externa de letras (provedores + tradução automática, com o `network_budget` por fonte de sempre) agora é pré-busca lançada junto do download — no sequencial, no paralelo/pipeline, na fila/`retry`/delegado e no Atalho, que usam o mesmo caminho — e só a entrega (gravar no arquivo com tags + linhas da árvore + etapa provedor/sincronia) espera o pós-processamento; sem letra, a entrega avisa sem repetir a rede. A capa do álbum e da faixa avulsa/playlist também roda em paralelo e cada faixa só espera por ela ao gravar as tags; falha de capa não derruba a faixa baixada. Espera da letra no pós continua vigiada (linha transitória única com motivo, some ao terminar). Compatível com o ultra-core publicado 0.10.6 (pin inalterado): argumentos novos do núcleo (`total_budget`/`on_provider`, ainda não publicados) são repassados só se a assinatura instalada aceitar.
- **Flags negativas de dois estados (paridade deezer, na `master` ainda não lançada):** `--no-embed-art`, `--no-og-cover` e `--no-lyrics-auto-translation` desligam só nesta sessão mesmo com `true` no `config.ini` (download, `lyrics` e `watch` onde aplicável); as positivas ligam na sessão e, sem flag, vale o config — nenhum valor existente é sobrescrito.

- **Auditoria semanal compartilhada (sem publicar; PyPI segue 2.8.3):** novo chamador `auditoria-semanal.yml` (segunda 09:00 America/Recife + manual, fora de PR/push) do workflow reutilizável do ultra-core fixado por SHA do merge, com foco principal em assincronicidade (bloqueios no laço, pools/filas sem teto, tasks e `to_thread`/`rodar`), docs x versão, marcadores, workflows e pin; única alteração automática é correção segura do Ruff, havendo diff abre/atualiza um PR `auditoria/semanal` com motivo/melhoria/evidência e validação redisparada, sem diff nenhum PR, nunca merge automático. Modelo colável idêntico (13 workflows). Sem tag/release/PyPI/wiki nesta fatia.

### Corrigido
- **Alinhamento LRC em ordem de tempo:** linhas candidatas que expandem
  várias marcas agora são ordenadas cronologicamente de forma estável
  antes do pareamento. Refrões repetidos alinham cada ocorrência sem
  deslocar verso/tradução; pares no mesmo instante mantêm sua ordem.
- **Letras LRC/Neutron como padrão de verdade (na `master` ainda não lançada; a 2.8.3 do PyPI segue como estava):** padrão `lyrics_format=lrc`, `lyrics_location=embutida` e `lyrics_word_sync=false` em settings/tabela/`config completar`/assistente/`config preferencias`/`doctor`, e `fetch_lyrics` nasce ligado (só `false` explícito desliga; config de exemplo completo, com `lyrics_word_sync=false` e tradução automática opt-in desligada). Existente monolíngue sobe p/ LRC bilíngue intercalada com timestamps iguais: tradução sincronizada de outra fonte vence a monolíngue mesmo de rank pior (humana vence automática, automática só com opt-in), e sem rede a conversão local usa TTML embutido/sidecar, campo de tradução separado e sidecar `.lrc` já gravados, corrigindo tradução com timestamps diferentes e removendo sincronização por palavra/letra (principal e sidecar, candidata recém-gravada inclusive) com word-sync desligado -- o Neutron só lê LRC linha por linha; word-sync só fica com `lyrics_word_sync=true` explícito. No `lyrics --force`, candidata nova que não serve não rebaixa a atual (bilíngue só sai por bilíngue, sincronizada só por sincronizada) e a existente é convertida localmente; TTML não vence com o padrão LRC (principal intercalada é o destino, TTML existente fica preservado como fonte). Explícito `ttml`/`ambos` é preservado, destino fora da escolha nunca é tocado/apagado, vazio/ambíguo nunca apaga existente, sidecar é usado/completado conforme o destino, idempotente, com `--dry-run` em cópia e `--undo` cobrindo áudio/sidecars. Pin do ultra-core inalterado (`>=0.10.6,<0.11`, compatível com o ultra-core publicado na faixa; validado também com o 0.10.9). Na mesma fatia, imports do `tags_journal` pelo caminho canônico (`qobuz_dl.tags`) p/ o mypy voltar a enxergar os tipos (alias legado dinâmico gerava 8 erros novos no job de tipos).
- **Changelog da primeira release (sem publicar):** sem tag anterior, o
  workflow reutilizável sinaliza o início do histórico e o gerador coleta
  todos os commits desde o commit raiz, comparando os arquivos contra a
  árvore vazia, sem tag-base artificial. A revisão Git termina em `--`,
  evitando que uma tag com nome igual a uma pasta seja interpretada como
  caminho. A tag anterior é a alcançável mais próxima do commit da
  release (menor intervalo, todos os pais), excluindo tags no próprio
  commit, sem escolher uma antiga só pelo nome/prefixo `v`. O workflow
  resolve o gerador compartilhado em `.changelog-action/tools` quando
  chamado por outro repositório e o modelo colável segue idêntico. O CI
  testa o `ultra-core` editável fixado no SHA revisado
  `d4e741b213a4882e8e555cfb8592a4e69ad31468`, sem alterar o pin de
  runtime `ultra-core>=0.10.6,<0.11`.
- **DEBUG sem despejar transporte HTTP/2 (na `master` ainda não lançada):** os loggers `hpack` e `h2` entram na lista dos ruidosos mantidos em WARNING mesmo com DEBUG explícito da aplicação, p/ não despejar valores de URL assinada/cabeçalhos no log; regressão cobre DEBUG explícito e os loggers filhos (`hpack.hpack`, `httpcore.http2`).
- **Compatibilidade com o ultra-core 0.10.8 (na `master` ainda não lançada; sem tag/release/PyPI/wiki):** o shim `qobuz_dl/letras/mxm_traducao.py` não importa mais `_VOCABLE_RE` explicitamente -- o núcleo novo trocou a regex de vocalizações por segmentação linear (`_VOCABLE_SYLLABLES`/`_token_vocable`) e o import quebrava a coleta de testes/CI com o pin `ultra-core>=0.10.6,<0.11` resolvendo p/ 0.10.8. O shim segue reexportando o que a versão instalada tiver, antiga ou nova, com regressão cobrindo `is_vocable_only`. Na mesma correção: a ponte do diário de erros tipa os nomes do núcleo como opcionais (o mypy com o 0.10.8 recusava o ramo do núcleo antigo, que segue suportado) e os testes do `_mxm_meta` (identidade nova do matcher), do respiro depois da caixa (um branco só nas duas versões) e do `--delay` (registro no vigia, sem mockar o `asyncio.sleep` global) valem com o núcleo antigo e com o novo, pin inalterado.
- **Resumo de fallback consistente (na `master` ainda não lançada):** contagem e qualidade do diagnóstico agora usam o mesmo conjunto — somente faixas realmente baixadas com fallback — sem misturar a qualidade das demais faixas do álbum.
- **Qualidade `pedido → real`, sem máximo do catálogo (na `master` ainda não lançada):** removido "Máx. no catálogo"/"Máx. no Qobuz" de cabeçalho, resumo, COMMENT (slot antigo removido no retroativo), report JSON e docs; mostra só a qualidade real entregue depois da setinha (ex.: `24b/192kHz → FLAC 24bit/96kHz · 3 faixas`, `24b → 16b`), sem menor/rebaixada/fallback inferior e sem prometer o teto do nível. Álbum/faixa/playlist mista pelo agregado real sondado; tags/pasta/Atalho/JSON já mostravam a real e seguem iguais.
- **Capa Apple Deluxe/vídeos pelo núcleo compartilhado (na `master` ainda não lançada; a 2.8.3 do PyPI segue como estava):** o qobuz já passava título+versão, total real, lista, edição estrita e capa de referência; a correção do match (título normalizado com sufixos Deluxe/edição, contagem considerando vídeos e reserva Deluxe só com imagem provada igual) vive no ultra-core e chega por Pull do núcleo editável ou futura publicação autorizada. `utils` reexporta `extrair_essencia_album` quando o núcleo instalado a tem (reserva idêntica à essência comum no núcleo publicado antigo), sem quebrar a importação. Sem mudança visual e sem tag/release/PyPI/wiki nesta fatia.
- **Informação da capa acima do Digital Booklet + rótulo de letra bilíngue consistente (na `master` ainda não lançada; a 2.8.3 do PyPI segue como estava):** na preparação do álbum a capa (uma vez; playlist agrupada por álbum, avulsa só a dela) é procurada e aguardada com o prazo nomeado de 30 s antes do booklet/goodies/áudios, então `Capa salva`/fallback/sem-capa (ou o aviso conciso de demora, `seguindo sem esperar`) sai acima de `Gerando Digital Booklet...`/`Concluído: Digital Booklet.txt`; na faixa avulsa o separador da preparação vem depois da capa. A espera não se repete antes das faixas. Rótulo da letra provado nas superfícies: sequencial/paralelo `BILINGUAL · sincronizadas · via X` × `sincronizadas · via X` (agora também na falha de gravar, ponte local sobre o núcleo publicado), retroativo/resumo com bilíngue + fonte e Atalho `provedor sync/tradução`, sem tradução inventada quando não é bilíngue. Sem tag/release/PyPI/wiki nesta fatia.
- **Capa uma vez por álbum também no fallback + doctor respeita env > INI (na `master` ainda não lançada; a 2.8.3 do PyPI segue como estava):** playlist agrupada por álbum inclusive intercalada (A B A B C A = 3 buscas; 12 álbuns intercalados = 12, teto de álbuns do cache de capa 8 → 64 com o teto de 32 MiB em memória mantido) e faixa avulsa buscando só a dela, provado contando buscas em teste. Se a Apple não acha o álbum e a Qobuz entrega, a negativa vale para os mesmos critérios (ISRC/título da faixa) e o fallback do álbum fecha após 2 critérios distintos sem resultado, com a Qobuz já entregando — nem N buscas Apple, nem bloquear o segundo ISRC que confirmaria a Apple; sem nenhuma fonte, a nota/linha "sem capa" sai uma vez por álbum, mas a busca continua repetindo (falha pode ser transitória). Árvore do concluído sem ramo Capa e cabendo em 79/60/48/40/37 colunas, travado por teste. No `doctor`, `ffmpeg_location` do INI entra como origem "config" (flag > env > config, igual ao download/remux), sem promover o INI acima de `QOBUZ_FFMPEG_LOCATION`/`FFMPEG_LOCATION`. Sem tag/release/PyPI/wiki nesta fatia.
- **Ajuda completa e concisa + `lyrics --force` sem rebaixar (na `master` ainda não lançada; a 2.8.3 do PyPI segue como estava):** home, ajuda raiz e `--help` dos 31 comandos (e aliases) auditados contra o parser — toda flag aparece uma vez, descrição de flag com no máximo 100 caracteres, comando com no máximo 70/140, home com no máximo 90 e exemplos curtos; a lista de provedores de letra saiu da descrição da flag para painel próprio na ordem real da cascata (Qobuz > LrcRed > BetterLyrics > BiniLyrics > Musixmatch > Unison > LyricsPlus > SimpMusic > LRCLIB > KuGou > Megalobiz), choices ganharam metavar curto (`--ui MODO`) e a home mostra as flags globais com valor. `python3 -m qobuz_dl.fila --help` e `python3 -m qobuz_dl.atalho --help` (superfície leve do Atalho) saem em texto puro pt-BR e curto, sem caixa/cor. Teste de inventário parser × ajuda trava os tetos e a cobertura. No `lyrics`, o painel inicial mostra a cascata real completa, a sincronia e o aviso de tradução automática (Google só sem tradução humana); letra plana continua virando sincronizada e mantida se nenhuma fonte tiver sincronizada, e `--force` sobre letra boa só troca por fonte de prioridade igual ou melhor — nunca rebaixa (antes o fallback forçado aceitava qualquer fonte). ISRC/UPC/duração das tags seguem indo para a cascata para achar a letra da gravação exata. Sem tag/release/PyPI nesta fatia.
- **Idioma da letra entregue é o do texto, nunca EN chutado (na `master` ainda não lançada):** letra em português rotulada EN pelo provedor — ou sem `lang` na resposta do Qobuz, que o núcleo publicado assumia `en` — agora sai PT no COMMENT, em `LYRICS_LANG`, no campo `LYRICS-<LANG>`, no resultado/resumo/report e nas decisões do retroativo, usando a detecção de idioma do próprio núcleo com evidência mínima; no TTML (embutido e sidecar) o `xml:lang` da letra em português sai `pt-BR`. Bilíngue EN+PT de verdade continua EN+PT com campo `LYRICS-PT` e tradução `pt-BR` no TTML; PT+PT não é bilíngue (sem campo duplicado); `unknown` sem evidência continua unknown, sem EN inventado e sem `xml:lang`. Candidata de duração divergente da faixa (tempos além do fim + folga, ou duração do resultado BiniLyrics fora da tolerância mesmo com ISRC/UPC exato) não vence como certa: a cascata segue para a próxima fonte.

### Modificado
- **Modelos `docs/ci-colavel/` sincronizados pós-Dependabot + paridade travada por teste (na `master` ainda não lançada; a 2.8.3 do PyPI segue como estava):** o PR #144 do Dependabot subiu `dawidd6/action-send-mail` v24 -> v25 só nos workflows ativos (`canary.yaml` 1x, `tests.yml` 4x) e os modelos coláveis ficaram em v24 -- colar um modelo por cima reverteria o bump. Modelos sincronizados byte a byte com os ativos (só as 5 linhas do `send-mail`) e novo `tests/unit/test_ci_colavel.py` (igual ao irmão tidal-dl-ultra) reprova no CI se qualquer um dos 12 workflows ativos divergir do modelo, faltar modelo ou sobrar modelo órfão, inclusive em bump futuro do Dependabot que só toque o ativo. Sem mudança de comportamento/visual do programa e sem tag/release/PyPI/wiki nesta fatia.
- **Só letras sincronizadas como padrão (`only_synced_lyrics = true`, na `master` ainda não lançada; a 2.8.3 do PyPI segue como estava):** sem a chave no `config.ini`, o padrão agora é ligado em settings, tabela/`config completar` (acrescenta `true` só quando falta), assistente, `config preferencias`, `doctor` (mostra o efetivo) e nas flags `--only-synced-lyrics`/`--no-only-synced-lyrics` do download, do `lyrics` (inclusive `--force`, que relê o config atual) e do `watch`. Letra plana ou TTML sem tempos é descartada, sincronizada entra e letra existente não é apagada/rebaixada quando só há plana. `false` explícito no config (ou a flag negativa na sessão) é respeitado na configuração e nunca sobrescrito pelo completar/assistente; mesmo desligado, a cascata atual do núcleo continua gravando só sincronizada, sem prometer letra plana. Tradução automática, formato/local e word-sync não mudam. Compatível com o ultra-core publicado (pin inalterado) e com núcleo novo que traga a chave como comum, sem duplicar a chave na tabela.
- Pasta `skills/` do projeto (sem mudança de comportamento nem de versão): skill curta do qobuz-dl-ultra com arquitetura/comandos e ponte para a skill compartilhada dos programas ultra no ultra-core, para acelerar atualizações sem duplicar as regras comuns. README e SKILL apontam para ela; nada lançado nesta fatia.
- Sincronização pós-release da 2.8.3 (publicada no PyPI em 2026-12-25): README/README.en, SKILL, docs, fonte da wiki e todo dizendo a versão atual publicada. Sem mudança de comportamento nem de versão do pacote.

## [2.8.3] - 2026-12-25

### Adicionado
- **Formato x local da letra (`lyrics_format`/`lyrics_location`):** dois eixos independentes — formato `lrc|ttml|ambos` e local `embutida|arquivo|ambos` — no `config.ini`, nas flags `--lyrics-format`/`--lyrics-location` (download e comando `lyrics`), no assistente (etapa 6), em `config preferencias`/`config set` (lista fechada), no `doctor` (formato/local efetivos; inválido é FAIL com os valores aceitos) e no `inspect` (TTML embutido, campo de tradução e sidecar `.ttml`). Padrão aprovado `lrc` + `embutida`: a letra principal continua LRC intercalado com original e tradução no **mesmo timestamp** (Neutron mostra uma abaixo da outra) e o campo só da tradução `LYRICS-<LANG>` entra quando inequívoco. TTML é opcional: embutido vai no campo `LYRICS_TTML`, em arquivo vira sidecar `.ttml` (tradução no cabeçalho, `xml:lang` original, spans de palavra preservados); `lyrics_word_sync` segue independente. Destino fora da matriz nunca apaga letra/campo/sidecar existente e valor inválido dá erro claro nomeando a chave e os aceitos, sem fallback silencioso. Migração sem quebrar config antiga: `lyrics_ttml = true` equivale a `ambos`/`ambos` nos eixos não informados, `lyrics`/`save_lrc` (ou `embed_lyrics`/`no_lrc_files`) explícitos derivam o local, os dois desligados = nenhum destino (sem busca e sem apagar nada) e as flags legadas `--no-lrc-files`/`--no-embed-lyrics` removem o destino correspondente. Vale igual no download direto, na fila/`retry`/delegado (pela config do programa dono) e no retroativo `lyrics`, que completa sem rede os destinos faltantes da letra já gravada (campo/TTML/sidecars, idempotente, com `--dry-run` em cópia e `--undo` cobrindo `.lrc`/`.ttml`); o `tags` não busca nem apaga letras e preserva `LYRICS_TTML`/`LYRICS-<LANG>`/COMMENT. `organize`, links/sync de playlist, inventário e relatório tratam `.ttml` como sidecar de letra (acompanha a faixa, pasta vazia some). Bump `2.8.2` → `2.8.3` sobre `ultra-core>=0.10.6,<0.11` (ultra-core 0.10.6 já publicado no PyPI, núcleo primeiro; 2.8.3 publicada no PyPI em 2026-12-25).

### Modificado
- Sincronização pós-release da 2.8.2 (publicada no PyPI em 2026-12-25): README/README.en, SKILL, docs e fonte da wiki dizendo a versão atual publicada, distinguindo PyPI de `master` ainda não lançado. Sem mudança de comportamento nem de versão do pacote.

## [2.8.2] - 2026-12-25

### Corrigido
- **Atalho paralelo em ordem total do álbum:** no paralelo as telas do banner intercalavam as faixas na ordem real dos eventos (`01 Download`, `02 Download`, `01 Letra`...). Agora cada item (faixa ou vídeo) tem buffer próprio de etapas e o banner mostra um item por vez, passo a passo e completo — Download → Capa → Letra/provedor + sincronizada → Tags → Pronta/Falha — na ordem total do álbum/playlist/fila, com faixas e vídeos na mesma numeração geral `[NN/TT]` (multi-disco `[DD.NN]`), 1 s por tela ≤ 32. Só a exibição é serializada: os downloads seguem em paralelo sem travar, nenhuma etapa é descartada por atraso do buffer (sem coalescência), Pronta/Falha saem na ordem do item sem aviso pulando a fila, o anel/heartbeat anda independente enquanto o item em exibição espera o terminal, predecessor silencioso (já existia/gap do `retry`) libera após settle curto e o dreno final mostra as pendentes em ordem com teto total p/ o resumo não atrasar. Espera/retry e travamento continuam preemptando sem consumir o segundo da tela. Bump `2.8.1` → `2.8.2` sobre `ultra-core>=0.10.5,<0.11` (ultra-core 0.10.5 publicado primeiro no PyPI, núcleo primeiro; 2.8.2 publicada no PyPI em 2026-12-25).
- **Extra `speed`/`all` no iOS/a-Shell:** `rapidfuzz` e `brotli` (compilados, sem wheel iOS) ganham marcador `sys_platform != 'ios'` — no a-Shell o pip caía no sdist do rapidfuzz 4.0.1 e a instalação da 2.8.1 com `[all]`/`[speed]` falhava na metadata (`hatch_fancy_pypi_readme`); agora instala sem eles e o fuzzy usa o `difflib` da biblioteca padrão. Fora do iOS nada muda.

### Modificado
- Sincronização pós-release da 2.8.1 (publicada no PyPI em 2026-12-25): README/README.en, SKILL, docs e fonte da wiki dizendo a versão atual publicada, distinguindo PyPI de `master` ainda não lançado; sidebar da wiki sem subitens de âncora vermelhos. Sem mudança de comportamento nem de versão do pacote.

## [2.8.1] - 2026-12-25

### Corrigido
- **Mix do Tidal via Qobuz e restauração de handlers de sinal:** link `tidal.com/browse/mix/...` continua recusado no `adicionar`/`nome` (nenhum dos dois programas baixa mix; nada de mix inventado do Qobuz), mas, se entrar como fonte inicial de `dl LINK @fila`/`fila baixar LINK`, o falho sem dono não quebra mais o resto: `retry --simular` avisa em texto puro em vez de `KeyError`, o `retry` registra `link não reconhecido` como motivo real, `fila remover "LINK"` alcança o item e o resumo do Atalho/terminal mostra `[ LINK ]` com o link curto (sem query), nunca `[ QOBUZ · ÁLBUM ]` inventado. Na mesma classe, quem instala handler de sinal restaura o anterior ao sair: o CLI devolve SIGINT/SIGTERM anteriores ao fim do comando (inclusive na recusa de assinatura), o downloader restaura também `SIG_DFL` (0, que o teste de verdade antigo pulava) e `sinais_encerramento` com o mesmo sinal repetido não deixa o próprio handler instalado.
- **Anel do Atalho cumulativo na rodada (timeout do iOS):** o anel zerava entre links da fila/`retry`/delegado e o a-Shell, que guarda o maior `done` da sessão e rejeita um menor, congelava o progresso (álbum de 20 faixas fechava em 20000/20000 e o seguinte, de 17, nunca passava de 17000: o iOS cancelava o Long Command por timeout). Agora cada link soma um offset ao anterior (20000 → 37000/37000), o delegado recebe a base e a escala pelo ambiente da sessão externa (`ULTRA_DL_FILA_ANEL`/`ULTRA_DL_FILA_ANEL_ESCALA`, partida inclusa) e o consumidor avança o offset pelo total final do JSON interno dele; denominador nunca diminui e o `_enviar` tem piso com auto-cura se algum caminho esquecer o offset. Delegado por flags salvas no mesmo perfil também pausa o banner do pai e avança o offset pelo JSON do filho, o envio final não conta o último item de novo e a partida inclui `indexando a biblioteca` no anel (fase nova mantém o passo, sem o denominador encolher). Marca `ativo` ganha token do dono (só quem reservou renova/apaga; delegado renova a do consumidor), a reserva acontece antes de recuperar órfão `.andamento` e `registrar_falho` deduplica o mesmo pedido. Sem chunking nem linha nova. Bump `2.8.0` → `2.8.1` sobre `ultra-core>=0.10.4,<0.11` (ultra-core 0.10.4 publicado primeiro no PyPI, núcleo primeiro).
- **Heartbeat só no Atalho, não no terminal:** `qdl fila baixar` sem `--atalho` imprimia `[*] processando a fila: aguardando · Ns` intercalado na árvore de downloads paralelos. Download/fila/`retry`/`adicionar` não ganham mais vigia do modo inteiro no terminal (quem mostra progresso é a árvore/barra; heartbeat é o banner/`progress` do Atalho); espera real de dentro (429/retry, letras, capa, MusicBrainz, travas) continua avisando pelo próprio ponto, conforme o desenho, e o Atalho segue com banner/`progress` iguais.
- **Progresso escalonado do Atalho (nome + etapa):** o banner deixa a rotação/agregado e vira fila única de telas na ordem real dos eventos — `[01/10] Nome da música - Download` → Capa → Letra → provedor + sincronizada numa tela só quando o resultado chega (`LRCRED - sincronizada`; com tradução, `Musixmatch sync/tradução`; sem letra, `Sem letra`) → Tags → Pronta ✓ — sequencial e paralelo intercalado, toda tela ≤ 32 com o nome cortado no meio e a etapa inteira (prefixo `Fila`/`Retry` corta o nome, nunca a etapa; 100+ faixas idem), % só no Download sequencial, capa uma vez por álbum, playlist pela posição nela, vídeo `- Pronto ✓`, já existia/sem letra/falha com tela própria, espera/travamento preemptando; intermediárias atrasadas da mesma faixa coalescem na mais recente e Pronta/Falha nunca são descartadas (nem na troca de link nem no fim: o encerramento mostra as pendentes antes do resumo; % só da faixa baixando agora; Download duplicado da avulsa não vira paralelo; capa de cada álbum da playlist aparece).
- **Diff do COMMENT sem cabeçalho duplicado:** o diff do `tags` mandava o cabeçalho da categoria e um valor por slot, e o renderizador repetia o cabeçalho antes de cada linha (`04 LINKS DO SERVIÇO` duas vezes seguidas e de novo antes de cada link). Agora cada lado vai como um valor multilinha só com os slots alterados e o cabeçalho sai uma vez por categoria/lado; link vai inteiro (nunca cortado com `…`), reordenação pura continua uma linha explicativa, e há teste da tela renderizada estreita (40) e larga (100).

## [2.8.0] - 2026-12-24

- **ffmpeg: descoberta segura, remux com preflight e doctor real:** novo helper local autossuficiente `auxiliares/ffmpeg.py` (ponte opcional p/ `ultra_core.ffmpeg` quando o núcleo o tiver; pin `ultra-core>=0.9.1,<0.10` inalterado e núcleo publicado sem essa API, então vale a reserva local testada). Descoberta única em todos os usos: explícito (`--ffmpeg-location` > `QOBUZ_FFMPEG_LOCATION`/`FFMPEG_LOCATION` > `ffmpeg_location` do config.ini; pasta ou arquivo `ffmpeg`/`ffprobe`, expansão de `~`/variáveis, inválido com erro claro sem fallback silencioso) > PATH sanitizado (sem cwd/relativos/`./bin` da pasta atual; Windows só `.exe`/`.com`, wrapper `.bat`/`.cmd` recusado por segurança) > `$APPDIR/bin` absoluto do a-Shell. `~/Documents/bin/ffmpeg.wasm` nunca é executado pelo Python: nativo tem prioridade e o wasm gera aviso. Sonda de versão/features (muxer/demuxer/filtro/encoder) com cache por caminho+mtime+tamanho. Remux FLAC segmentado com preflight antes de baixar os segmentos, `-nostdin`, timeout, kill em timeout/cancelamento e stderr com teto. Timeout/erro de execução/feature ausente na integridade/`inspect` viram "não verificado" (`ok=None`), nunca falso "corrompido". `doctor` reflete a descoberta real (origem, versão, features, wasm) e `ffprobe` vira só informativo, sem cobrança nem próximo passo. Sem bump, sem tag/release/PyPI nesta fatia.
- **Auditoria profunda dos três ultra:** isolamento da suíte corrigido — proxy do ambiente (`http_proxy`/`https_proxy`/`all_proxy`/`no_proxy`, maiúsculas e minúsculas) não vaza mais p/ os testes: cliente sem sessão externa respeitava `trust_env` e contornava o transporte mockado do pytest-httpx, tentando rede real (MusicBrainz: 8 falhas + 10 erros com proxy definido, 14 passed sem). Comentário do `codecov.yml` corrigido (patch é meta 60% com `informational: false`, não informativo), link `[Não lançado]` do CHANGELOG apontando p/ `v2.7.12...HEAD` com definição de `[2.7.12]`, link quebrado em `docs/BIBLIOTECA.md` e faixa de Python do comentário do Dockerfile (3.10–3.15). Sem tag/release/PyPI.
### Adicionado
- **Provedor muse no changelog automático:** a cadeia de IAs de `tools/gerar_changelog.py` ganha o provedor `muse` em primeiro lugar (Meta Model API OpenAI-compatível, base `https://api.meta.ai/v1`, chave `MODEL_API_KEY`, modelo padrão `muse-spark-1.3`, troca com `CHANGELOG_MODELO_MUSE`); o workflow passa `MODEL_API_KEY` do secret e lista o provedor entre os ativos. Sem o secret, a cadeia segue como antes (gemini, groq, openrouter, mistral, cerebras, github).
- **Piso do `tomli` atualizado:** Dependabot subiu `tomli>=2.0.1` para `>=2.5.0` só no Python < 3.11; `pyproject.toml` (fonte de verdade) e `requirements.txt` gerado ficaram sincronizados.
- **Dependabot pip voltando a rodar:** o run dinâmico `pip` falhava porque `requirements-ashell.txt` referencia `constraints-ashell.txt` (`-c`), mas só as constraints estavam em `exclude-paths` — o Dependabot aborta a atualização inteira nesse caso ("references excluded file"). O par a-Shell inteiro fica fora da varredura agora (bump automático em qualquer um desfaz o propósito: versões observadas/validadas no aparelho); `pyproject.toml` e `requirements.txt` continuam atualizados normalmente. Teste de regressão guarda a regra.
- **Labels do Dependabot de volta:** `dependencies`/`github-actions`/`python` criadas nos três repositórios ultra em 2026-12-24 com cores/descrições consistentes (aqui `dependencies` já existia; as referências tinham saído em 2026-12-20 porque as labels não existiam) e listadas de novo nos dois blocos do `dependabot.yml`, em paridade com tidal/ultra-core.
- **Aviso de demora:** nenhuma espera possível fica muda em todos os modos relevantes — 0–4 s nada, linha viva aos 5 s (operação/serviço/item/decorrido/tentativa/motivo/próxima), espera conhecida ≥ 4 s (Retry-After/429, cooldown, pausa, limite de banda) imediata com contagem, permanente `[!]` aos 30 s e ≤ 1/min, fechamento e resumo ≥ 30 s, agregado no paralelo, `sem dados há Xs` na barra, buffer do próximo grupo/vaga, letras/fontes, MusicBrainz, capa, travas/SQLite/fila, organize/inspect/duplicates/cleanup/doctor/reconcile/tags/lyrics/sync/watch/hooks/login; estreita do iPhone, não-TTY, JSON (evento em stderr), `--quiet` até 60 s, `NO_COLOR`, Atalho só batimento ≤ 32, nunca token/URL com código, rótulo em accent e sem thread nova (a-Shell). Ponte/reserva `auxiliares/demora.py`: a superfície pública segue a reserva local (o vigia do ultra-core 0.10.0 não cumpre quiet/resumo/Atalho/`QOBUZ_DL_DEMORA` deste programa) e sincroniza a mesma configuração no vigia do núcleo p/ as esperas instrumentadas lá dentro; pin `ultra-core>=0.10.0,<0.11` nesta versão. `QOBUZ_DL_DEMORA=off|quiet|json`.
- **Codecov/docs:** slug literal corrigido no `codecov.yml` (`kaduvercosa/qobuz-dl-ultra`, era a expressão de template não expandida), modelos `docs/ci-colavel/` completos e idênticos aos workflows ativos (incluindo changelog com artifact, publicar-wiki, dependabot e canários 3.15t/3.16/arm64), README/docs/wiki-fonte/SKILL atualizados distinguindo PyPI 2.7.12 de master não lançado.
- **Artifact do changelog automático:** o workflow reutilizável `changelog.yml` (dono aqui, commit `12f0d995`) publica o resultado também como artifact `changelog-<tag>` com um único arquivo `changelog.md` integral (formato da v0.5.10), antes do passo da release, retenção de 90 dias e `if-no-files-found: error`; na próxima versão, release com corpo vazio, esperar o workflow terminar e colar o `changelog.md` do artifact inteiro, sem descrição manual. Tidal/ultra-core consomem com pin nesse commit e o artifact aparece na execução deles. Sem tag/release/PyPI nesta fatia; prova real só na próxima tag.
- **Canário Python novo corrigido:** achados do run manual `tests-python-novo` — thread avulsa e pools dedicados não herdam/guardam `contextvars` no free-threaded 3.15t (`auxiliares/executores.isolada/thread_isolada`, paridade tidal #154/ultra-core #57; orçamento HTTP não vaza p/ sonda de update, vigia, prazo de nome da fila, renovador da marca e servidor de login), diff de tags sem `os.path.commonprefix()` depreciado (prefixo comum de texto calculado à mão), guarda de APIs removidas cobrindo `get_event_loop_policy`/`commonprefix` e dev no Python 3.16 com `pytest-asyncio>=2.0.0a1` por marcador (o 1.x chama a policy removida; 3.10–3.15 seguem no `>=0.24`). Teste do Atalho lê NDJSON com `encoding="utf-8"` explícito (Windows cp1252 sem máscara). Sem tag/release/PyPI; provar 3.15t/3.16-dev reais é rodar Actions → tests-python-novo de novo após o merge.
- **Porta top-level `adicionar`:** `qobuz-dl adicionar "LINK"` (e `qdl adicionar`, `python3 -m qobuz_dl adicionar`, apelido `add`) é alias exato de `fila adicionar`, em paridade com o ultra-core PR #56: mesma fila única compartilhada, confirmação em texto puro pt-BR com `[ QOBUZ · TIPO ] Artista — Título` (link sem trecho legível/cache vazio consulta o nome com prazo curto; sem nome, degrada p/ o id com `Sem o nome: <motivo curto>`, sem JSON/ANSI/query/token), `--perfil` gravado no item e flags de download depois do link (ex.: `-q 27`) guardadas no item p/ o dono — o mesmo vale p/ `fila adicionar`/`fila add` e p/ a porta leve `python3 -m qobuz_dl.fila adicionar`. `--simular` mostra o que entraria sem gravar nem consultar o nome; `--help` antes do link é ajuda (não adiciona) e depois do link é flag guardada; link inválido sai 2 sem devolver a URL crua. Item com flags guardadas baixa delegado ao programa dono (mesmo perfil inclusive), p/ qualidade/pasta/opções do item valerem; flag que não baixa (`--help`/`--version`/`--dry-run`/`--tag-only`) vira falho com instrução, nunca some como sucesso. Sem login nem assistente de 1ª execução; nesta fatia.
- **Retry da fila (desenho aprovado):** `qobuz-dl retry`, `qobuz-dl fila retry` e `python3 -m qobuz_dl.fila retry` baixam de novo só o que faltou/falhou da fila única compartilhada (mesma fila do `udl retry`), na ordem original, um por vez, com dono/perfil/flags do item; pendentes intocados, prontas puladas sem rebaixar, completou sai da fila, faltou continua falho com nome/motivo real em pt-BR (nunca só ID nem só código 1), JSON parcial lido mesmo com código 1 e álbum completo 13/13 não vira falha. `--atalho` texto puro (banner `Retry i/N · nome` ≤ 32, tela de falta, resumo nome/novas/já estavam), `--simular` só leitura, `retry N` só o N-ésimo falho, uma passada, sem falha `Nenhuma falha para repetir.` código 0, login/dono ausente fica falho com instrução e os demais seguem, Ctrl+C devolve o item a falho, órfão de retry volta a falho. `retry PASTA` continua a sentinela dos álbuns já baixados e `repetir` continua só devolvendo à fila sem baixar; resumo do baixar indica `qobuz-dl retry`. Ponte/reserva local compatível com o ultra-core publicado 0.9.4, pin inalterado; paridade com o tidal-dl-ultra (PR #149) e o ultra-core retry.
- **Atalho em 32 caracteres (desenho aprovado):** banner com toda tela ≤ 32 (propriedade Unicode), rotação de 2,5 s com progresso como tela-casa, sem `Fila 1/1`/`Álbum 1/1`, nome cortado no meio dividindo artista/título, etapa de mapa curto (nunca linha crua), sequencial com faixa atual + % e paralelo com agregado/em voo por fase/última pronta/falhas; falha (8 s), espera/retry e travamento preemptam. Parcial é estado próprio no texto (`⚠ Parcial · 12/13 faixas`, faixa que faltou e motivo curto em pt-BR, `qobuz-dl retry` baixa só a que faltou): o consumidor da fila lê o JSON do dono mesmo com código de saída 1, o nome vem do JSON → cache `nomes.json` → nome aprendido gravado no item `.falhou`/cache → só então ID com tipo/programa e motivo; nunca só ID nem `saiu com código 1`. Eventos internos ganham `fase` em voo e `motivo_curto`/`falhas_detalhe` no JSON; resultado do Atalho continua só texto puro (query de link, `--progress-json` e `--events -` não vazam mais). Ponte/reserva local p/ o ultra-core publicado 0.9.4, pin inalterado; paridade com o tidal-dl-ultra.
- **Testes do Atalho em texto puro:** suíte de caracterização do contrato "resultado do Atalho é texto" (porta leve, fila, resumo, delegação, flags de JSON), vazamentos atuais como `xfail(strict=True)`, produção intacta.
- **Fila única compartilhada Qobuz + Tidal (desenho aprovado):** `fila`/`@fila` passam à fila compartilhada do ultra-core (`<config ultra-dl>/fila`, 1 arquivo por item `.link`/`.andamento`/`.falhou`, marca `ativo`, `nomes.json` compartilhado; `ULTRA_DL_FILA_DIR` muda o lugar p/ os três e as variáveis antigas apontam p/ o mesmo lugar). Qualquer porta aceita link dos dois serviços (`qobuz_dl.fila` leve aceita Tidal igual); `qobuz-dl fila adicionar|listar|nome|repetir|limpar|baixar|remover` e `dl --atalho @fila` enxergam os mesmos itens, baixando Qobuz nativo e delegando Tidal ao dono na ordem global intercalada — link durante a rodada entra, um consumidor ativo compartilhado, falha vai p/ `.falhou` + `repetir`, Ctrl+C devolve, dono não instalado falha com instrução e a fila segue, resumo final único com programa por item (`[ QOBUZ · ÁLBUM ]`/`[ TIDAL · PLAYLIST ]`) e anel por link `Fila i/N`. Delegado roda em sessão externa (`ULTRA_DL_FILA_SESSAO=1`, `ULTRA_DL_FILA_POSICAO=i/N`): banner com prefixo `Fila i/N ·`, resumo do link suprimido, só JSON (`--atalho-json`) p/ o consumidor agregar. Perfil gravado no item, fila única p/ todos os perfis, delegação usa o perfil do item. Migração da fila antiga do Qobuz (padrão + perfis, + import posterior de versão antiga) sem perda, idempotente, com backup marcado, sem duplicar a migração do núcleo. Nome do outro serviço só do cache compartilhado/módulo leve do dono, senão `[ TIDAL · TIPO ] id`. Como o ultra-core publicado 0.9.4 ainda não tem a fila compartilhada, ponte/reserva local implementa o mesmo formato/caminho com detecção de recurso (pin inalterado); Python puro, a-Shell 3.10–3.15. Paridade exata com o tidal-dl-ultra; nesta fatia.
- **`organize`: relacionados da faixa/álbum e pasta vazia (desenho aprovado):** relacionados da faixa pelo mesmo stem (`.lrc`, `.txt`, `.missing.txt`, `.cue`, `.log`, `.nfo` e capa da faixa, caixa-insensível) acompanham e são renomeados junto — antes cue/log/nfo/capa da faixa mudavam com o stem velho ou ficavam órfãos numa renomeação só da faixa; relacionados conhecidos do álbum (capa, sentinela `.streamrip.json`, `.report.json`/`report.html`, booklet/`Digital Booklet.txt`, `<Álbum> - Tracklist.txt`, `*.missing.txt` de faixa indisponível, playlist `.m3u`/`.m3u8`, arte em subpasta `Scans`/`Artwork`) só acompanham quando a pasta inteira do álbum muda para um destino único, preservando subpastas e ativos da pasta-pai no multi-disco; desconhecido, lixo de SO/temporário (`.DS_Store`, `Thumbs.db`, `desktop.ini`, `.part`, `.tmp`), link simbólico, álbum aninhado e arquivo na raiz da biblioteca ficam no lugar, com aviso, mantendo a pasta (decisão do Eduardo) — antes a varredura movia tudo, inclusive lixo de SO e não-áudio de álbum aninhado. Pasta esvaziada por esta execução (e pais vazios até, sem incluir, a raiz) é removida com `os.rmdir` revalidado na hora; raiz, symlink e pasta vazia pré-existente alheia nunca são apagados, e sobrando algo a pasta fica com o motivo no resumo. `--dry-run` lista pastas que sumiriam/mantidas e avisos; o resumo separa acompanhantes da faixa × do álbum, pastas removidas/seriam removidas e mantidas; o journal registra pastas removidas/criadas e o `--undo` recria a origem e limpa o destino vazio (journal antigo, sem os campos, não apaga pasta nenhuma). Sem config nem dependência nova (a-Shell intacto); paridade com o tidal-dl-ultra (PR #137); nesta fatia.

### Alterado
- **Versão 2.8.0 sobre o ultra-core 0.10.0:** bump `2.7.12` → `2.8.0` reunindo todo o acumulado desde a 2.7.12 (fila única/retry/Atalho nomeado, aviso de demora, COMMENT com endereço fixo, parse único, desempenho, Python futuro e auditorias de CI/docs); pin do núcleo sobe para `ultra-core>=0.10.0,<0.11` (núcleo publicado primeiro, faixa estreita por minor), com as pontes/reservas locais mantidas por detecção de recurso. README/README.en, `docs/`, fontes da wiki, SKILL.md e modelos conferidos na mesma sincronia.
- **Ruff unificado num arquivo só:** o `ruff.yml` absorveu o antigo `ruff-autofix.yml` (removido da `master`): em push/PR (e no disparo manual sem corrigir) o job `conferir` (`Ruff lint + format`, só leitura) roda `ruff check .` + `ruff format --check .` no repositório inteiro, portão bloqueante intacto; no disparo manual com `corrigir: true`, o job `corrigir` ordena os imports (`ruff check --select I --fix`), aplica o autofix geral (`ruff check . --fix`), formata (`ruff format .`) e commita as correções na branch. Modelo colável `docs/ci-colavel/ruff.yml` idêntico ao ativo e modelo do autofix removido; sem mudança no programa.
- **Estado/journal/links/fila sem quadrático:** links de playlist em lote (`add_links`/`remove_links`/`link_existing_tracks`: uma leitura e uma gravação atômica do `.playlist_links.json`, formato intacto; órfãos do `sync-playlist` removidos em lote) e casamento de arquivos sem tag indexado por ISRC e título (normalização uma vez por arquivo, mesma semântica ISRC > título+artista). Fila em lote: `adicionar_varios` com uma listagem, nomes do cache lidos/gravados uma vez por comando e `reivindicar` com snapshot (esvaziar a fila não relê a pasta a cada link; link novo durante o download entra na recarga). Progressos de `tags`/`lyrics` append-only (`.jsonl`, um evento por arquivo, compactação p/ snapshot no fim ou quando o diário cresce demais; leitura tolera linha rasgada/truncada multibyte e progresso antigo continua lido; `--resume`/`--incremental` iguais). Journal de tags com pending pequeno por arquivo referenciando blobs deduplicados (capa não se repete em base64 a cada faixa; blob gravado atomicamente) e seguro em paralelo — a trava que serializava a gravação inteira no retroativo saiu; `pending.json` antigo e linhas rasgadas do `journal.jsonl`/`lrc.jsonl` continuam recuperáveis no `--undo`. `duplicates --mover` anota no diário append-only `.movidos.jsonl` (fsync) ANTES de mover, com destino livre indexado sem stat por candidato, e compacta p/ `.movidos.json` ao fim (leitor antigo desfaz; anotado-mas-não-movido é ignorado). Relatório: qualidade real entra na gravação única do `finalize_report` (JSON+HTML, sem a segunda leitura/gravação) e `atualizar_qualidade_report` passa pelo cache do núcleo (feature detection; núcleo publicado 0.9.4 basta), sem mudar o formato. Sem mudança visual, sem dependência nova (a-Shell intacto); nesta fatia.
- **Parse único por faixa nos outros modos:** ponte local `qobuz_dl/tags/sessao_arquivo.py` espelha `SessaoArquivo`/`ler_arquivo`/`gravar_tags_e_letra`/`qualidade_de_objeto` do ultra-core novo com reserva testada por detecção de recurso (pin `ultra-core>=0.10.0,<0.11` nesta versão): tags + qualidade real + duração + capa num parse, tags/letra/capa num save, leitura reaproveitada com conferência de assinatura (mtime+tamanho+inode). Download grava tags/capa/links/vendor/padding num save só (FLAC sem o segundo save completo) e o probe final reaproveita a qualidade desse parse; `tags` retroativo usa a pré-varredura para IDs, snapshot, decisão de capa e ReplayGain, com índice track_id→item no cache do álbum e `--covers-only` trocando capa e links na mesma sessão/save; `lyrics` lê título/hints/letra existente/ID num parse e deduplica a consulta ao Qobuz por faixa+idioma na execução (negativo e falha incluídos, prioridade intacta); `inspect` deriva os IDs da leitura já feita e o `--completo` decodifica uma vez só (integridade + volume via metadata do ebur128, com fallback para os dois passes sem metadata); relatório, `duplicates --por-isrc` (ISRC da fingerprint reaproveitado), identidade MP3 e `sync-db` (cache de ISRC sem sleep por repetição, MP3 sem bits inventados) param de reler o mesmo arquivo. Sem mudança visual/de fluxo, qualidade sempre a real do conteúdo, vazio nunca apaga e ordem canônica do COMMENT forçada no retroativo como antes; Python puro (a-Shell intacto); nesta fatia.
- **Desempenho dos outros modos (cache/inventário/SQLite):** a pasta do artista/raiz não é mais relistada 4× por álbum nem a cada renderização de formato — cache de listagem por pasta com invalidação por assinatura (criar/apagar/renomear relista) e explícita, sem mudar destino, colisão nem qualidade real; `library review`, `doctor`, `cleanup` (agora fora do event loop) e `duplicates` derivam relatório, temporários, pastas vazias, sentinelas e duplicatas de um inventário único (`os.scandir`, sem seguir symlink de pasta), e o relatório lê IDs no mesmo parse de tags (antes 3 parses por arquivo) conferindo `.lrc` pelo inventário. SQLite em lote: catálogo/favoritos (existentes por IDs, upserts e enfileiramento numa transação, filtro/limite no SQL), dedup da reconstrução (`registrar_downloads_lote` por janela de leitura, upsert estreito — campo omitido nunca apaga), histórico de duplicatas numa conexão, índice da biblioteca e linhas de faixa com consulta `IN`, cache de metadados com uma conexão reutilizada (`get_many`/`set_many`, WAL/NORMAL por ser regenerável) — pontes locais compatíveis com o ultra-core publicado, que aposentam quando o núcleo ganhar lote. Cache persistente do MusicBrainz opt-in por ambiente (`QOBUZ_DL_MUSICBRAINZ_CACHE=1` ou `..._CACHE_PATH`): positivo 90 dias, negativo válido 7 dias, erro nunca cacheado; sem a variável, nada muda. `library review --catalog` continua varrendo dentro do núcleo. Sem mudança visual, sem dependência nova (a-Shell intacto); nesta fatia.
- **`organize` rápido em biblioteca grande (plano aprovado):** o journal deixou de ser reescrito inteiro a cada movimento (quadrático: 95-97% do tempo; 200 álbuns/4200 movimentos passavam de 300 s) e virou append-only — `journal.json` guarda cabeçalho e plano uma única vez e cada transição é uma linha anexada a `state.jsonl` com `flush`+`fsync`, no aplicar, na reversão e no `--undo`. A leitura funde os dois, tolera a última linha truncada por kill/crash (vale a última completa e o arquivo é localizado no disco, não só pelo estado gravado) e continua lendo journal antigo só com `journal.json`, inclusive anexando o undo nele. O planejamento também parou de relistar a raiz da biblioteca 2× por faixa (cache da pasta de destino por álbum, chaveado pelos campos do `folder_format`), de reabrir o arquivo para o probe de qualidade (reaproveita o `audio.info` do parse de tags, mesmo resultado FLAC bits/taxa e MP3 bitrate, com fallback para as tags) e de varrer a pasta × 10 sufixos por faixa (índice de relacionados por stem 1× por pasta, precedência `.missing.txt` > `.txt` e casefold preservados); inventário com `os.scandir` numa passagem e `makedirs`/`isdir`/`realpath` uma vez por pasta distinta. Benchmark comparável (biblioteca sintética, FLAC real): 40 álbuns/840 movimentos — planejamento 0,385 s → 0,27 s, aplicar 13,54 s → 0,31 s, undo 14,10 s → 0,07 s; 200 álbuns/4200 movimentos aplicam em 1,27 s e desfazem em 0,36 s. Comportamento e visual preservados: anti-sobrescrita (`lexists` por item), symlink, desconhecido/lixo de SO, pasta vazia revalidada, dry-run sem journal e undo idempotente seguem iguais. Python puro, sem config nem dependência nova (a-Shell intacto, 3.10-3.15); nesta fatia.
- **COMMENT com categorias e endereço fixo (desenho aprovado):** cada linha do COMMENT mora num slot do registro único 01 ORIGEM, 02 QUALIDADE, 03 FAIXA, 04 LINKS DO SERVIÇO, 05 LINKS EXTERNOS, 06 CAPA, 07 LETRA e 08 NOTAS -- cabeçalho de categoria só no painel do `inspect`/diff (na tag vão as linhas de sempre, em ordem canônica), slot vazio colapsa sem placeholder e a nota do usuário fica sempre no fim. Download, `tags` retroativo, `--covers-only` (troca 05/06 no lugar; MP3 não grava mais `Cover:` novo), `--tags-only`/links-only (04/05), `lyrics` (07 sem passar da nota) e `--offline` trocam cada valor no slot dele; sem valor novo o antigo fica (capa, letra, links Apple e nota não somem em re-download/retag). O `tags` retroativo força a ordem canônica mesmo quando só reordena -- conta como alteração e a segunda execução não muda nada. Legado (`Cover:`, `Álbum na Apple Music:`, rótulos EN, MP3 antigo separado por ` | `) é reconhecido pelo slot com o texto preservado até reescrever, e as tags de link derivam do COMMENT final, legado inclusive. Ponte local `qobuz_dl/tags/comentario.py` consome o registro do ultra-core novo quando presente e mantém reserva mínima testada para o núcleo publicado (aposenta quando ele sair); sem dependência nova (a-Shell intacto); nesta fatia.

### Corrigido
- **Compatibilidade com o ultra-core 0.10.0:** COMMENT legado preservado pela reserva local quando o núcleo perde tratamentos (sonda de comportamento, delega de novo se o núcleo corrigir), relatório enxerga snapshot + journal (update sem finalize não some), leitura delegada preenche letra/fonte, scan interrompido por `stop_event` devolve `interrupted` (inclusive já setado) e HTTP resiliente reexporta `asyncio`/`time` com esperas em fatias de 1 s do vigia de demora, `organize` levando o `.report.json.journal` junto do relatório, origem da letra MP3 recuperada da descrição do USLT e `QOBUZ_DL_DEMORA=off` desligando também o vigia do núcleo.
- **Changelog reutilizável dos consumidores:** o checkout do gerador em `.github/workflows/changelog.yml` usava `github.workflow_sha` (commit do chamador no repositório consumidor, ref inexistente aqui -- o run do ultra-core v0.10.0 quebrou com "remote upload-pack: not our ref"); agora usa `job.workflow_sha` (commit deste workflow reutilizável), com o modelo `docs/ci-colavel/changelog.yml` idêntico e teste de contrato. Consumidores atualizam o pin para o commit desta correção.
- **Resíduos Ruff/pre-commit e registro/todo:** `.pre-commit-config.yaml` atualizado da rev v0.6.0 (id `ruff`, removido no Ruff atual) para `rev: v0.17.8` com `ruff-check --fix` + `ruff-format`, e piso do extra `dev-full` para `ruff>=0.17.8`, alinhados ao Ruff atual que o CI instala sem pin (provado v0.17.8 em 2026-12-24; a-Shell intacto, sem ruff no `requirements-dev.txt`/constraints); os 5 registros de alteração que estavam por engano na tabela de módulos do `SKILL.md` (§3.1) voltaram para o registro §13 na mesma ordem, com PR #119/#120 e esta fatia registrados; pendências manuais vencidas do `docs/maintenance/todo.md` marcadas resolvidas com evidência (workflows aplicados/rodados, wiki publicada, PyPI 2.7.12 confirmado), validação em aparelho/conta real segue aberta. Sem mudança no programa,.
- **Resumo do Atalho sempre com `Artista — Título`:** faixa avulsa direto com `python3 -m qobuz_dl dl --atalho "LINK"` devolvia só `Concluído · 1 faixa · 10 s / 1 nova / [ FAIXA ] ✓ 1 faixa`, sem o nome (idem a foto do direto com `[ FAIXA ] ✓ 1 faixa` sem `The Kid LAROI — SLEEP`) — o resumo clássico sem fila agregava as faixas avulsas em contagem e nunca imprimia `Artista — Título` (álbum/playlist já nomeavam; o nome existia internamente). Agora cada item sai nomeado, um a um, em faixa/álbum/playlist/vídeo (vídeo ganha o bloco `[ VÍDEO ]`, antes caía em `[ ÁLBUM ]`), sucesso/parcial/falha/já existia, em todas as portas: direto `dl --atalho`, fila `adicionar`/`baixar`, `retry` e delegado pelo `udl` (nativo, delegado do outro programa e sessão externa com JSON interno nomeado). Nome aprendido do evento da faixa (o cabeçalho da pasta é o álbum e nunca sobrescreve o nome da faixa avulsa; várias avulsas do mesmo álbum na mesma pasta saem uma a uma, cada uma com seu resultado); nome longo divide o orçamento entre artista e título (`encurtar_nome`), sem um comer o outro. Continua só o resumo total em texto puro no stdout+stderr finais (sem barra/log/JSON/ANSI vazando; JSON só com `--atalho-json`/canal interno) e o banner ao vivo de 32 caracteres intacto. Matriz de regressão capturando stdout+stderr em `tests/unit/test_atalho_so_resumo.py`; README/README.en/docs/wiki-fonte/SKILL atualizados distinguindo PyPI 2.7.12 de master não lançado. Sem tag/release/PyPI nesta fatia.
- **Isolamento do vigia de demora entre testes + motivo do orçamento de nomes sem vazio:** fixture autouse no `tests/conftest.py` reinicia o vigia de demora antes/depois de cada teste e isola as variáveis reais `QOBUZ_DL_DEMORA`/`ULTRA_CORE_DEMORA`/`QOBUZ_DL_ATALHO` do ambiente de quem roda a suíte — teste anterior com quiet/Atalho/JSON/`ativo=False` sem restaurar não vaza mais sob pytest-randomly (`postfix_sem_dados(100.0, agora=112.0)` volta a ser `sem dados há 12s`); os globais vizinhos da mesma superfície (assinantes/destino de `events`, `atalho._ATIVO`, anel de `progresso_bytes`, motivo `fila._ultimo_erro`) também reiniciam, com regressão determinística da classe (paridade ultra-core PR #64). E o flaky novo do Windows py3.10 pós-PR #116 (`test_nomes_dos_links_restante_minimo_motivo_plural_deterministico` com motivo `''`): o `join(prazo)` pode acordar depois do prazo com a consulta devolvendo `None` sem erro, então `nomes_dos_links` confere o relógio (agora injetável, `relogio=`) também depois da consulta — orçamento vencido sem nome e sem motivo novo registra `tempo esgotado ao consultar os nomes` (singular com um link só, nunca vazio; motivo real novo não é sobrescrito), com regressão de relógio falso sem depender de Windows/timing. Sem mudança visual/de fluxo, sem dependência nova; nesta fatia.
- **Vídeo delegado: contagem, dedup e destino:** vídeo do Tidal contava como faixa no resumo (`Concluído · 1 faixa / 1 nova / 1 faixa` sob `[ TIDAL · VÍDEO ]`) em fila/retry/clássico, e o mesmo vídeo repetido como inicial + pendente (ou falho repetido no retry, em formas diferentes do link) baixava e aparecia várias vezes. Agora vídeo conta como vídeo (`1 vídeo`, `1 novo`/`1 pulado`; álbum/playlist misto conta faixas e vídeos separados, JSON interno ganha `videos`/`novas_videos`/`puladas_videos`), o mesmo pedido (programa+tipo+id+perfil) baixa uma vez por rodada em qualquer porta e o destino guardado no item (`-d PASTA`) continua indo para o dono montar artista/álbum dentro dele (a pasta do Qobuz da sessão não é imposta ao Tidal). Regressões em `test_atalho_so_resumo.py`/`test_fila_unica.py`.
- **Atalho: resultado é só o resumo total da fila:** faixa avulsa sequencial pelo Long Command devolvia linhas de barra tqdm (0%...100%, tamanhos/tempos) antes do resumo -- a barra só respeitava `progress_bar` da config, não o quiet/Atalho, e escreve no stderr que o Long Command devolve. Agora barra (atômico e segmentado/vídeo), aviso, erro, log (mesmo com `--log-level`), linha de letra/tradução/verificação, `--progress-json` e `--events -` não vazam para stdout/stderr finais em faixa/álbum/playlist/vídeo, sequencial/paralelo, sucesso/parcial/falha/retry e em todas as portas (`qobuz-dl`/`qdl`/`python3 -m qobuz_dl`, fila leve, delegado pelo `udl` -- barra no stderr do filho também não vira motivo do resumo); o progresso ao vivo continua no banner e o terminal normal mantém barra/avisos. `--quiet` também desliga a barra. Erro fatal antes de haver resumo (login/uso errado) continua sendo o resultado. Regressão em `tests/unit/test_atalho_so_resumo.py` capturando stdout+stderr finais.
- **CI Windows: motivo do orçamento de nomes determinístico:** `nomes_dos_links` com orçamento estourado registrava singular ou plural conforme o restante minúsculo (>0 por granularidade de relógio/join no Windows py3.10, run 771 pós-PR #110); quem corta é o orçamento total, então o motivo final é sempre `tempo esgotado ao consultar os nomes` com mais de um nome pendente (um link só segue singular), sem enfraquecer o teste.
- **Python futuro: encoding, CI colável e URL inválida:** subprocesso textual (delegação da fila, ffmpeg do `inspect`/integridade, notificação/abrir pasta, `artists --json`) decodifica UTF-8 com `errors="replace"` e o ambiente delegado/hook/update pede `PYTHONIOENCODING=utf-8`, sem depender da locale cp1252 do Windows nem da mudança do padrão no Python 3.15; Ruff ganha `PLW1514` com baseline zero (`preview` ligado só p/ a regra valer). Modelos coláveis em `docs/ci-colavel/`: `tests.yml`/`arm64-semanal.yml` sem `PYTHONUTF8`/`PYTHONIOENCODING` forçados (máscara que escondia o cp1252) e novo `tests-python-novo.yml` semanal/manual leve (3.15t free-threaded, 3.16-dev experimental, instalação mínima sem `[all]`, `--only-binary=:all:` no 3.15t, `DeprecationWarning` do pacote como erro) — aguardando colagem, ainda não ativos. URL com porta inválida (que no Python 3.16 levanta já no `urlsplit`) vira o mesmo erro tratado de hoje em playlist/callback/redirect/paginação TIDAL, OAuth Qobuz, `import-playlist`, webhook/ntfy e filtro de gravadora, sem vazar query/token; APIs removidas/deprecadas buscadas em produção com teste-guarda. Paridade com ultra-core PR #55 e tidal PRs #151-#153; nesta fatia.
- **Nome na fila única por qualquer porta:** item que entrou pelo ultra-core (que não consulta o dono) com cache vazio e link sem trecho legível (`play.qobuz.com/album/<id>`) agora é nomeado `Artista — Título` também no `retry`/`retry --simular`, no banner e no resumo do consumidor, não só no `adicionar`/`listar`/`nome`: a porta leve `python3 -m qobuz_dl.fila [--dir PASTA] nome LINK` é o contrato p/ o ultra-core (texto puro pt-BR de uma linha, sem JSON/ANSI/query/token, código 0 degradando p/ tipo+id com `Sem o nome: <motivo curto>`), a consulta ao dono tem deadline de ponta a ponta curto (4 s incluindo conexão/cabeçalhos/corpo e a tentativa sem token quando o token é recusado; orçamento de 8 s por comando), sem reconfigurar proxy/limite de banda do download (proxy do config só num opener local) e o nome real é gravado no `nomes.json` compartilhado (slug nunca vai p/ o cache nem p/ o item, nem o slug gravado por versão antiga é copiado p/ o cache ou bloqueia o nome real; nome só de dígitos vale (playlist `2026`), exceto o próprio id). Nome/motivo vindos da API/cache/dono são sanitizados p/ uma linha sem ANSI/controle/query/token/JSON; falha de rede/API/timeout degrada sem travar nem inventar. Ponte/reserva compatível com o ultra-core publicado 0.9.4, pin inalterado; nesta fatia.
- **`inspect`: numpy incompatível não derruba mais o relatório:** a análise espectral já degradava sem numpy/ffmpeg, mas um numpy instalado e incompatível (visto no a-Shell: `TypeError: descriptor '__name__' for 'type' objects doesn't apply to 'numpy._ArrayFunctionDispatcher'` no meio do cálculo) escapava e matava o `inspect` inteiro. Agora qualquer exceção do cálculo vira `disponivel=False` com motivo em pt-BR no painel AUTENTICIDADE e no `--json`; arquivo, `--completo`, pasta/`--resumo` (que nem rodam espectro) saem normalmente. Paridade com o tidal-dl-ultra.
- **Revisão do PR #99 (CI Windows/Ubuntu + achados devin):** caches validados por assinatura de mtime (listagem de pasta e dimensões da capa candidata) não confiam mais em mtime recente — no Windows/FAT o carimbo grosseiro se repete numa mudança logo em seguida e o cache devolvia listagem/dimensões velhas; passado o tique, o cache volta a valer. `duplicates --mover` não sobrescreve cópia arquivada com nome Unicode equivalente (NFC + casefold + conferência no volume) e o `--por-isrc` não inclui `_duplicatas` no escopo do ISRC (a última cópia ativa não sai da biblioteca); MP3 sem título/artista não ganha assinatura só pela duração. Append em diário `.jsonl` isola cauda rasgada com quebra de linha antes do registro novo, e o desfazer de tags só apaga o pending depois da recuperação gravada (falha mantém o backup). `cleanup --apagar` reconfere inode/tamanho/mtime/idade imediatamente antes de remover, então download retomado durante a varredura não é apagado; a contagem de áudio do inventário é agregada uma vez, sem reprocessar a biblioteca por álbum no `doctor`. Normalização offline de MP3 com `--multi-tags` grava ID3v2.4 em vez de achatar os valores em v2.3 (versão explícita de quem chama continua respeitada: download sem multi-tags segue v2.3), e o `inspect --completo` reconhece o pico por canal do ffmpeg 4.4 (`true_peaks_chN`, maior entre quadros/canais), com fallback para o resumo quando falta metadata/pico. Segunda rodada da revisão: pending de tags guarda a identidade do áudio (MD5 do STREAMINFO no FLAC, amostra do payload no MP3) e não promove o backup se outro arquivo ocupar o caminho; MP3 já em ID3v2.4 não rebaixa para v2.3 na normalização offline; duplicatas de MP3 com título/artista só em caracteres não-ASCII (japonês) voltam a agrupar pela forma Unicode normalizada. Sem mudança visual/de fluxo, sem dependência nova (a-Shell intacto); nesta fatia.
- **`organize`: paridade reversa com os achados devin do tidal PR #139:** o undo de diário legado entre volumes recria o link simbólico com o mesmo alvo (válido ou quebrado) em vez de restaurar cópia comum do alvo; link apontando para faixa que moveria bloqueia o álbum também quando o alvo tem grafia diferente em volume que ignora caixa/acento (APFS caixa/NFC×NFD), confirmado pela identidade da mesma entrada via índice por grafia dobrada — sem varrer todas as faixas por atalho e sem confundir hardlink de outra pasta/nome nem entradas distintas que só diferem na caixa/acento em volume sensível, que continuam válidos; ativo guardado em subpasta que reúne faixas de vários discos fica no lugar com aviso, em vez de ir para o CD da última faixa pela ordem dos nomes (no `multiple_disc_one_dir` continua achatando para a raiz do álbum). Sem config nem dependência nova (a-Shell intacto); nesta fatia.
- **Documentação sincronizada com a 2.7.12:** README, `docs/FUNCIONALIDADES.md` e a página cross-platform da wiki (em staging) diziam que a fatia cross-platform entrava na 2.7.10, versão cuja tag foi queimada sem release (o mesmo vale para a 2.7.11); a fatia entra na 2.7.12. Cabeçalho e registro do `SKILL.md` e as pendências em `docs/maintenance/todo.md` alinhados ao mesmo estado, sem mudança de código.

## [2.7.12] - 2026-12-22

### Corrigido
- **Compatibilidade com o ultra-core 0.9.3 publicado:** o `errno` reexportado pelo shim do relatório agora vem da biblioteca padrão (o núcleo tirou o import na 0.9.3 e o lançamento do tidal falhou nisso), e a sentinela só grava em pasta existente — o `atomic_write_json` novo cria as pastas pai e, sem a guarda, gravar numa pasta inexistente criaria uma pasta vazia só com a sentinela, marcando álbum como baixado sem música. Espelho das correções do tidal (PRs #132/#133), com testes de regressão.
- **Travamento cross-platform com o núcleo 0.9.3 (suíte cancelada por timeout no PR #92):** com `ultra_core.plataforma` presente, a ponte delegava `ajustar_caminho_total` ao núcleo, cujo corte forçado de componente multibyte com ponto (ex.: `夜に駆ける.完全生産限定盤` em base longa) preserva a "extensão" longa e nunca encolhe o componente — laço infinito travando todos os jobs. A ponte agora usa sempre a reserva local (redução estrita em caracteres) nessa função e também no `backup_config_sem_segredos`, cujo equivalente do núcleo muda o nome do arquivo (`config-backup-<carimbo>.ini`) e a redação, quebrando o contrato daqui (`config.ini.backup.ini`, sufixo sem sobrescrever, proxy/webhook/ntfy e continuação multilinha redigidos). Sem lançamento nesta fatia; a correção na origem fica para o ultra-core.
- **Álbuns homônimos não se misturam mais na pasta (devin-ai, PR #90):** com `{artist}/{album}` e a pasta só com o 1º artista principal, um disco solo e uma colaboração de mesmo título e primeiro artista calculavam a mesma pasta, e o segundo download tratava arquivo de mesmo nome como já baixado e substituía a sentinela do primeiro. Agora, antes de adotar uma pasta existente (incluindo `[IN PROGRESS]`/`[INCOMPLETE]` e a legada com outra tag de qualidade), o download confirma a identidade dela pela sentinela `.streamrip.json` ou pela tag `QOBUZALBUMID`; sendo de outro álbum, este ganha destino estável com sufixo de ID (`Album [123] [FLAC 24/96]`), preservado na correção de pasta pela qualidade real, no álbum e na faixa avulsa/lote (playlist normal não muda). Pasta sem sentinela nem tag de ID continua adotada como antes (identidade desconhecida não é prova de outro álbum). A identidade também reconhece a tag legada `QDL_ALBUM_ID` (FLAC e MP3, mesma precedência da sincronização da biblioteca), a escolha do destino reserva o caminho para o ID neste processo (playlist como álbuns em paralelo não adota pasta recém-criada e ainda sem identidade de outro homônimo), o `retry` preserva o sufixo da pasta forçada na finalização e a pasta do `--booklet-only` ganha sentinela de identidade mesmo sem áudio.
- **Retroativo de letras: candidata rejeitada não fica embutida (devin-ai, PR #89):** o snapshot de reversão não cobria MP3 só com ID3v1 (o motor cria um ID3v2 novo ao gravar) nem FLAC com prefixo ID3 (guardava só o prefixo, não os comentários Vorbis alterados), então a letra recusada permanecia no arquivo. O `read_head` do diário de tags agora guarda o cabeçalho vazio do MP3 sem ID3v2 (restaurar remove o ID3v2 criado, preservando áudio e ID3v1) e prefixo+blocos do FLAC com ID3; sem snapshot verificável do que o motor altera, o retroativo não grava. Snapshot, gravação e reversão rodam sob trava pelo caminho efetivo do `.lrc`, então FLAC e MP3 de mesmo nome não revertem um por cima da tradução que o outro acabou de salvar no `.lrc` compartilhado, e a reversão só restaura o que a própria chamada alterou.
- **Modelos de CI e documentação sincronizados com o estado real:** `docs/ci-colavel/tests.yml` sincronizado com o workflow ativo da época (Windows/macOS já colado e verde nos PRs #84/#83 mergeados em 2026-12-22); `canary.yaml` (issue automática + e-mail `continue-on-error`) e `arm64-semanal.yml` seguem como modelos aguardando colagem manual em `.github/workflows/`, agora com destino e estado nomeados no cabeçalho de cada arquivo e em `docs/ci-colavel/README.md`, sem comentário vencido sobre secrets de e-mail. `docs/CROSS-PLATFORM.md` atualizado para esse estado, comentário da ponte de links (`qobuz_dl/ui/links.py`) corrigido para o ultra-core publicado 0.9.2 (pin inalterado, sem mudança de comportamento) e auditoria de documentação contra o código mergeado (PRs #82/#83/#84): cabeçalho e §9 do `SKILL.md`, ressalva master × PyPI no cross-platform do `README.md`, seção cross-platform em `docs/FUNCIONALIDADES.md` e pendências manuais/cobertura 84% em `docs/maintenance/todo.md`.
- **Normalização da resposta de `get_track_url` em todos os caminhos:** o `file/url` (segmentado) já convertia `bits_depth` → `bit_depth` e a taxa em Hz para kHz (96000 → 96.0), mas o `track/getFileUrl` (inclusive MP3, fmt 5) devolvia a resposta crua — quem indexa `bit_depth` direto caía em formato desconhecido quando só vinha `bits_depth`. Agora os três caminhos entregam o mesmo contrato, `bit_depth` vazio não bloqueia o fallback `bits_depth`, e taxa estranha (`None`, texto, bool, infinito) vira desconhecida em vez de derrubar o download com `TypeError` ou virar qualidade falsa. Python puro, sem dependência nova (a-Shell: pip só instala pacote puro, conforme a documentação oficial em holzschu/a-shell; limites do a-Shell documentados em `docs/DESENVOLVIMENTO.md` e no README).
- **Windows real (52/51 falhas do CI):** pasta de downloads não devolve mais o prefixo estendido `\\?\` (ele contaminava comparações/config/exibição; UNC `\\?\UNC\...` volta à forma comum), iCloud/iOS não fingem disponibilidade fora de plataforma Apple sem `QOBUZ_DL_ICLOUD`, escritas atômicas/fila/journals repetem sob WinError 5/32/33 (arquivo em uso) com marca `ativo` atômica, e a imagem Docker passa a incluir e usar `docker/iniciar.py` como entrypoint (antes só o compose montava). Rodada seguinte (10 falhas): subpastas digitadas com `/` (`~/Musica/Qobuz`, `icloud:Musica/FLAC`) não geram mais separador misto no Windows, `library.db` ao lado de config gravado com `/` idem, relatório/`library review` não morrem com `relpath` entre drives/prefixo estendido, e a prévia do organizador exibe caminho relativo com `/` em todo SO. Rodada seguinte (6 falhas): a fila não embaralha mais a ordem quando dois links chegam dentro da resolução do relógio do Windows (~15 ms) e `append_line` serializa threads do mesmo processo (o `O_APPEND` do Windows perdia linhas de journal sob concorrência) o isolamento `.corrupt` espera o probe de qualidade soltar o arquivo antes do replace com retry e a limpeza de temporários com idade zero não perde arquivo recém-criado por tique do relógio do Windows. Rodada Windows/py3.13: caminho com raiz sem drive (`/externa/Musica`) não é mais tratado como relativo — o `ntpath.isabs` do Python 3.13 devolve False para ele e a pasta digitada era remapeada para `Documents/Musica` quando o HOME parecia o sandbox do iOS; o helper `eh_absoluto_ou_com_raiz` passa a decidir "é relativo?" em todo o programa (resolvedor, container antigo, pasta externa, CLI e ferramentas). Apontamentos do devin-ai da mesma rodada: `cleanup --idade 0` não apaga mais parcial criado/modificado depois do início da varredura (download em andamento), destino equivalente à raiz (`/.`, `/var/..`, `D:/.`) é recusado como a raiz direta, e `C:/Musica` de config do Windows lido no a-Shell volta a resolver para `Documents/Musica` (drive/barra invertida só são raiz no Windows, e `//Volumes/Musica` no macOS/Linux continua aceito como pasta comum). O `pip-audit` passou a apontar a CVE-2026-137940 do Pillow (ImageMath, que o programa não usa; correção só no Pillow 13.1.0 ainda não publicado), então o workflow ativo (e o modelo idêntico em `docs/ci-colavel/tests.yml`) ignora só essa CVE até a versão sair.
- **CI Windows/macOS de verdade:** o `tests.yml` com Windows 3.10/3.13 e macOS 3.10/3.13 foi colado pelo dono em 2026-12-21 e a primeira execução expôs o exit 15 no Windows — o teste de sinais chamava `os.kill(pid, SIGTERM)`, que no Windows (sem sinais de verdade) mata o processo do pytest — além de falhas de separador de caminho (`/` fixo onde o Windows usa `\\`) e do teste de completion chamando o `bash` do PATH (stub do WSL). Corrigidos nos testes, sem mudar comportamento do programa. `docs/ci-colavel/` sincronizado: `tests.yml` igual ao workflow colado (`-ra --tb=short` incluído) mais o resumo robusto aguardando nova colagem (delimitador único no heredoc do `GITHUB_OUTPUT`, e-mail/step summary só com o fim do log, ffmpeg só se ausente no runner); as melhorias do `canary.yaml` colável (issue automática, e-mail `continue-on-error`) foram preservadas, não sobrescritas pelo workflow atual. Detalhes em `docs/CROSS-PLATFORM.md`.

### Adicionado
- **Tradução automática opt-in:** `lyrics_auto_translation = false` por padrão (config get/set/completar/preferências, assistente perguntando `Tradução automática: [ Não ] Sim` com aviso explícito e flag `--lyrics-auto-translation` nos downloads, no retroativo `lyrics` e no `watch`, no padrão liga-só do `--lyrics-word-sync`). Ligada, usa o Google Tradutor web não oficial: as linhas da letra são enviadas ao Google e ela só entra quando nenhuma fonte traz tradução humana (motor no ultra-core, incl. LrcRed); o COMMENT marca `tradução automática`. O efeito depende do ultra-core novo: com o publicado 0.9.2 (sem o recurso) o programa tolera o núcleo antigo sem erro e nada é enviado. No retroativo, bilíngue com a marca no COMMENT não conta como humana: só é trocada por tradução humana, nunca rebaixada nem apagada por resultado vazio.
- **Cross-platform (adoção do ultra-core PR #34):** ponte de compatibilidade `qobuz_dl/auxiliares/plataforma.py` — delega a `ultra_core.plataforma` quando o núcleo o traz e usa reserva local equivalente com o núcleo publicado 0.9.2 (pin `>=0.9.1,<0.10` inalterado). Orçamento de caminho total no Windows (260) e componente em 255 bytes na pasta do álbum, colisão case-insensitive/NFC-NFD com sufixo ` (2)`; terminal UTF-8 + VT no Windows na partida; SIGTERM com a mesma limpeza do Ctrl+C e código 143; notificação de fim de download só opt-in (`dl --notificar` ou `notificar = true`, padrão desligada); `dl --abrir-pasta` (Explorer/Finder/xdg-open); `completion powershell`/`pwsh`; `hooks exemplos` (PowerShell/CMD/bash/Termux, dados em `QOBUZ_DL_*`); Termux detectado com destino padrão `~/storage/shared/Download/Qobuz Downloads` sem pasta configurada e orientação de `disable_keyring` no doctor; `doctor` expandido (dispositivo, destino padrão, terminal, Termux, versão do ultra-core; `--json` igual); `config backup` sem segredos e sem sobrescrever; `library exportar-favoritos` em JSON sem rede. OSC 8 delega ao `hiperlink` do núcleo quando presente, sem mudar o desenho aprovado do painel. Workflows coláveis Windows/macOS/arm64/canário conferidos em `docs/ci-colavel/` (o app não grava `.github/workflows/`; colar continua manual). Sem `--so-videos` (isso é do tidal) e sem mudança visual. Detalhes em `docs/CROSS-PLATFORM.md`.

### Alterado
- **Pasta só com o artista principal:** `{album_artist}` e `{artist}` do `folder_format` mostram só o 1º artista principal (ex.: `Album/Artista A - Disco (2026) [FLAC 24/96]/`), no álbum, na faixa avulsa, na playlist como álbuns e no `organize` retroativo — antes o `organize` relia a tag `ALBUMARTIST` unida e recriava a pasta com todos, e o `{artist}` do álbum vinha do `artist.name` cru da API. A lista é a estruturada da API/tag multivalorada, nunca um corte cego na vírgula: nome com vírgula (Tyler, The Creator; `artists_with_comma` protege o retroativo) fica intacto e compilação continua `Various Artists`. Tags, créditos, relatório e nome do arquivo seguem com todos os artistas; pasta existente não renomeia sozinha (`organize --dry-run` mostra antes). Sem config nova, sem dependência nova; paridade com o tidal-dl-ultra.
- **CI: ffmpeg só em 1 job e áudio real só nos formatos baixados:** o modelo `docs/ci-colavel/tests.yml` (e o `arm64-semanal.yml`) passa a instalar ffmpeg e ligar `QOBUZ_REQUIRE_REAL_TOOLS` só no job Ubuntu/Python 3.12 — nos demais (Linux outras versões, Windows, macOS semanal/manual, arm64) sem ffmpeg, com os testes de áudio real pulados e o resto da suíte igual. **O workflow ativo `.github/workflows/tests.yml` ainda precisa ser colado pelo dono** (o app não grava workflows); até lá o CI ativo continua instalando ffmpeg em todos os jobs, e o modelo mergeado não prova o CI novo. `tests/unit/test_inspect_data.py` deixa de gerar M4A/ALAC, Ogg Vorbis e Opus de verdade (formatos que o Qobuz não entrega) e mantém FLAC + MP3 reais (format_id 5 = MP3; 6/7/27 = FLAC), capa `mjpeg`, integridade e volume.
- **Pacotes do PyPI, prioridade 1+2:** `cryptography` e `keyring` saem do núcleo e viram extras opcionais (`crypto` sem piso de versão, `keyring` com o mesmo nome do tidal-dl-ultra; os dois entram no `all`), com degradação elegante e aviso claro sem crash -- sem `crypto` o resto baixa normal e só a sessão/download segmentado cifrado falha pedindo `pip install "qobuz-dl-ultra[crypto]"`; sem `keyring` o login mora em `credentials.json` 0600 com aviso único (o `doctor` lista os dois como opcionais). O núcleo passa a trazer `httpx[http2,socks]`, então proxy `socks5://` funciona sem instalar nada a mais. Ponte nova `qobuz_dl/auxiliares/utilidades.py` para aiolimiter/filelock/wcwidth: usa a primitiva do `ultra-core` quando presente, o pacote avulso quando instalado, ou reserva local equivalente (balde de fichas, trava entre processos, largura por `unicodedata`) -- sem apertar o pin `ultra-core>=0.9.1,<0.10` para versão nova do núcleo e sem filelock/wcwidth virarem dependência direta; o limitador da API agora vale sempre (antes, sem o extra `enhanced`, não havia limite), o cache de nomes da fila grava sob trava entre processos (sempre no arquivo `.lock` ao lado, nunca truncando o JSON) e o limitador recria quando `requests_per_minute` muda depois do login e a largura da UI mede pela ponte sem mudar o desenho. Sem mudança visual.

## [2.7.9] - 2026-12-21

### Corrigido
- **Compatibilidade com o ultra-core 0.9.2:** o núcleo publicado removeu o nome `urllib` de `ultra_core.apple.capa` e o shim da capa Apple o reexportava de lá, o que quebrava a importação do programa inteiro com o núcleo novo. O shim agora importa `urllib` da biblioteca padrão (mesmo nome exposto, comportamento idêntico), reexporta o novo `limpar_cache_capa` do núcleo (com reserva sem efeito no núcleo antigo, que não tem cache de capa) também pelo `utils`, e continua funcionando com o ultra-core 0.9.1; a faixa `ultra-core>=0.9.1,<0.10` não muda. Os testes que dublavam o núcleo foram adaptados às APIs novas sem perder a antiga (lookup Apple por `params=`, relatório com `ja_organizado`, executor SQLite dedicado e cache de capa limpo entre sessões no teste do diário).
- **Aviso de capa reutilizada, sem repetir por faixa:** em álbum/playlist a capa continua buscada uma vez por álbum e reutilizada nas faixas dele, mas a nota da capa não se repete mais em cada faixa (parecia um download de capa por faixa). Quando o reuso acontece, o terminal avisa uma única vez por álbum (`capa reutilizada do álbum · Apple (HQ)`); faixa avulsa mantém a nota dela.
- **`NO_PROXY` malformado não derruba o programa:** ambiente com `NO_PROXY=[::1]` fazia o httpx levantar `InvalidURL` ao criar qualquer cliente; agora a criação repete sem `trust_env` (conexão direta) só nesse caso.
- **Pasta de container iOS antigo se autocorrige (igual ao tidal-dl-ultra):** reinstalar/atualizar o a-Shell troca o UUID do container e o `directory` gravado com o UUID velho fazia todo download avisar destino indisponível. Na leitura do config, caminho de outro container com sufixo `Documents/...` é regravado uma vez como `~/Documents/...`, preservando comentários e ordem, e o aviso some; destino externo realmente indisponível (iCloud/Arquivos) continua preservado sem regravar, e `--dry-run`/leitura não gravam nada (correção só em memória). O `doctor --fix` também aplica a correção.
- **`config set` mostra o Antes de verdade:** o painel `OPÇÃO ALTERADA` podia mostrar um valor anterior errado (ex.: `Antes: FLAC` ao trocar o `directory`). Agora o `Antes` é o valor efetivo que o programa usava, lido como o `config get` lê — chave canônica, chave antiga migrada (invertida quando a polaridade mudou, como `allow_quality_fallback` vindo de `no_fallback`) e herança da seção `[DEFAULT]`; sem valor no arquivo, mostra o padrão da tabela (`3 (padrão)`) ou `(nova)`. O `Agora` é o valor gravado, exibido do mesmo jeito (booleano `True`/`False`, vazio como `(vazio)`), para todas as chaves.
- **Links dentro do retângulo, clicáveis inteiros (paridade visual com o tidal-dl-ultra):** o `inspect` mostra os links no painel fechado `LINKS`, com rótulos legíveis (`Faixa no Qobuz:`, `Álbum na Apple Music:`) e cada URL quebrada visualmente para a linha de baixo dentro do retângulo, sem vazar da borda e sem alargar o painel (mesma largura única dos demais painéis): cada segmento visual é um link OSC 8 com a URI inteira e o mesmo `id`, a concatenação dos segmentos é a URL exata e clicar/tocar em qualquer pedaço abre o endereço inteiro — é um link só, partido só na tela. O mesmo desenho vale para a URL do `sync-playlist` (dentro do painel da sincronização), para o `inspect --abrir`, para o perfil que não abriu no `artists` e para os links de autorização do OAuth/`tidal-login`. Sem cor/TTY (`NO_COLOR`, pipe) ou no modo Atalho, cada URL sai inteira numa linha só, fora do painel, pronta para copiar. A primitiva vive numa ponte local (`qobuz_dl/ui/links.py`) enquanto o `ultra-core` publicado (0.9.1) não a tem; quando o núcleo publicar, a ponte sai sem mudar o desenho.
- **`inspect` destrincha o `COMMENT`:** o comentário não aparece mais como bloco único em "Outras tags" (com as URLs quebradas no meio da caixa, sem clique). Ele ganha o painel próprio `COMMENT`, na mesma largura dos demais painéis, com cada parte na sua linha e o rótulo em `accent_color` (`Fonte:`, `Qualidade:`, `Máx. no Qobuz:`, `Hi-res:`, `Duração:`, `Tipo:`, `Lançamento:`, `Trk ID:`, capa, letra e notas do usuário) e os links em linhas próprias (rótulo legível + URL quebrada dentro do retângulo, segmentos OSC 8 com a URI inteira e o mesmo `id`, como no painel `LINKS`). Vale para o formato atual (uma parte por linha), para o antigo do MP3 (linha única separada por ` | `) e para o relatório simples; sem cor/TTY, sai destrinchado em texto puro com cada URL inteira.
- **`accent_color` com nome de cor vale de verdade:** `accent_color = red` (ou `vermelho`, `azul`, `green`, `amarelo` e os demais nomes básicos em inglês/português) agora é aplicado no terminal; antes o valor fora do formato `R;G;B` caía em silêncio na cor padrão azul-aço e o `config set accent_color red` era recusado. O `config set` aceita o nome e grava a forma canônica (`255;0;0`), igual aos presets do assistente; `R,G,B`/`R G B`, que o `config set` já aceitava mas o boot descartava, também passou a valer. Valor que não é cor nunca bloqueia (login incluso): vale a cor padrão com um aviso claro no início do comando (fora de `--json`/`completion`/Atalho) e WARN no `doctor`. A resolução do nome fica neste programa enquanto o `ultra-core` só entende `R;G;B`.

### Alterado
- **Desempenho restante (capa por tipo, dedup, cliente do lote, SQLite em lote):** capa reutilizada conforme o tipo — álbum busca uma vez e reutiliza em todas as faixas, playlist agrupa as faixas pelo álbum (12 faixas de 3 álbuns = 3 buscas de capa, não 12; falha não fica cacheada) e faixa avulsa busca só a dela, com dedup em voo e teto de memória; `get_track_url` e leituras de metadados (`album/get`/`track/get`) deduplicados em voo, e o stream já obtido (sonda do álbum/faixa) reaproveitado no download em vez de pedir outra URL igual à API (URL fresca só em fallback de tier, segmentado ou falha da reaproveitada, que renova uma vez); cliente HTTP compartilhado pelo lote inteiro com keepalive entre itens (fecha só na última referência; cancelar um álbum não derruba os vizinhos); stagger inicial antes da vaga do lote, com prefetch dos metadados durante a espera e do próximo álbum/faixa nos fluxos sequenciais; `--delay` sem dupla contagem (uma espera por faixa, como documentado; a pausa fixa escondida de 1 s por faixa saiu); HEAD do download segmentado amostrado (no máximo 6 HEADs, total estimado para a barra e tamanho real transferido na estatística final); executores dedicados de escrita/pós/scan/letras em vez do executor padrão disputado; MP3 grava tags+capa num save só quando a capa é JPEG/PNG legível (FLAC mantém o segundo save de vendor/padding); histórico do álbum, índice da biblioteca e registro de faixas de playlist em lote (uma transação, leitura de tags em paralelo); sync/duplicatas e retroativos de tags/letras com leitura em janela paralela e um job só por arquivo. Medição reproduzível ampliada em `tools/benchmark_desempenho.py`. Sem mudança visual.
- **Home igual ao tidal-dl-ultra (logo/versão):** a tela inicial (sem argumentos e `--help`) mostra o logo em bloco no `accent_color` e, logo abaixo dele, a linha da versão (`qobuz-dl vX`) em cinza e centrada — antes ela saía encostada à esquerda e sem cor. O respiro e o resto do desenho não mudam: linha em branco, `Uso:`, início rápido e comandos em painéis, com accent só nos comandos e nos rótulos antes de `:` e as explicações na cor padrão do terminal. Sem cor/TTY (`NO_COLOR`, pipe), a versão sai centrada em texto puro, sem ANSI. Sem mudança de comportamento.
- **Desempenho dos downloads paralelos (medido offline, sem mudar comportamento/qualidade):** escrita do fluxo único coalescida em blocos de 1 MiB com escritor dedicado e fila limitada (a rede não espera a escrita de cada pedaço; parcial/retomada por Range idênticos); segmentos em janela deslizante (um segmento lento não segura os outros workers; teto de `2 × workers` segmentos em memória, decrypt ao chegar, gravação em ordem); partes gravando com `os.pwrite` num fd único (sem seek compartilhado) e coalescência por faixa; pool pesado (tags/verificação) dimensionado pela CPU com piso 4/teto 8 em vez de só `max_workers`; letras do Qobuz (original + tradução em paralelo) e lista completa de faixas pré-buscadas junto do download, e verificação de integridade sobreposta ao probe de qualidade; keepalive alinhado às conexões (32/32; API 32); varredura de pasta com `scandir` + leitura de tags em paralelo e reaproveitamento do scan do álbum; barra de progresso com redraw no máximo 10×/s. Benchmark reproduzível em `tools/benchmark_desempenho.py` (latência simulada, sem rede real). Python 3.15 entra na matriz do CI e nos classifiers (3.10–3.15).
- **Pool de workers com backpressure (ultra-core 0.9.1), igual ao tidal-dl-ultra:** downloads paralelos (álbum, playlist, lote de faixas e playlist importada), retroativos de letras e de tags e os segmentos do download segmentado rodam num número fixo de workers consumindo uma fila limitada (`workers * 2`), com o produtor esperando quando a fila enche — lote enorme não enfileira tudo de uma vez nem cria uma tarefa por faixa. O `run_bounded` mantém o semáforo compartilhado entre lotes simultâneos com o mesmo limite (o teto de `--max-workers` continua valendo no total) e o tratamento de chamada aninhada; retroativo de tags e segmentos chamam o `run_pool` do núcleo direto. Ordem dos resultados, exceção comum por item sem cancelar o lote (o predicado `is_fatal` do programa nunca marca falha comum como fatal), árvore de downloads paralelos e Ctrl+C (130) sem tarefa órfã continuam iguais. O contrato de erro fatal e cancelamento agora é do núcleo (0.9.1): Ctrl+C/`SystemExit`/outro `BaseException`, erro do iterável e `CancelledError` espontâneo encerram o lote e propagam como eles mesmos, sem item novo começando depois da interrupção e com a limpeza dos workers completando uma vez — o supervisor local (`run_pool_protegido`) que cobria esses pontos sobre o 0.9.0 foi removido. Nos segmentos, o retry (tenacity) não retenta `CancelledError`, que engolia o Ctrl+C. Dependência `ultra-core>=0.9.1,<0.10` (faixa estreita de sempre); no a-Shell, atualize o núcleo junto (`pip install -U ultra-core qobuz-dl-ultra`).

### Testes e manutenção
- **Portões de qualidade bloqueantes (sem mudança no programa):** o Vulture (`qualidade.yml`) deixou de ser `continue-on-error` e agora derruba o CI como testes/cobertura/mypy/Ruff/pip-audit (limpo na confiança 80; falso positivo vai para a whitelist); o Ruff (`ruff.yml`) confere o repositório inteiro (`ruff check .` + `ruff format --check .`, igual ao autofix; um bloco de código do `docs/API_QOBUZ.md` foi formatado); o job de mypy do `tests.yml` falha se o `mypy-baseline.txt` sumir, em vez de gerar um novo e passar com aviso; o auto-merge do Dependabot foi desligado (merge só com tudo correto: CI verde + review resolvido, sem atalho); `pypi.yml`/`docker.yml` falham antes de publicar se a tag da release (ou a versão do dispatch manual) diferir do `__version__`, e o dispatch manual não sobrescreve mais o `__init__.py`; o `changelog.yml` reutilizável documenta o pin estável (SHA/tag, nunca `@master`) para tidal/ultra-core e baixa o gerador no mesmo commit referenciado (`github.workflow_sha`). Novo `tests/regression/test_sincronia_versao.py` trava a sincronia `__version__` × cabeçalho do `SKILL.md` × seções do `CHANGELOG.md` × README (badge dinâmico, sem versão à mão desatualizada). Piso/meta de cobertura 83% → 84% (`pyproject.toml`, `tests.yml` e `codecov.yml` juntos; medido 84,75% local) e nenhuma regra nova do Ruff (grupos candidatos medidos com centenas de apontamentos; ampliar é fatia própria).
- **Manutenção de CI/docs (sem mudança no programa):** o `dependabot.yml` não referencia mais as labels `dependencies`/`github-actions`/`python`, que não existem neste repositório (conferido em 2026-12-20; a ferramenta não cria label — se um dia forem criadas na interface do GitHub, dá para voltar a listá-las). `SKILL.md`/`docs/maintenance/todo.md` atualizados para o estado real: versão publicada **2.7.8.2** no PyPI (o cabeçalho dizia 2.7.6), piso/meta de cobertura **83%** (dizia 75%) e contagem de módulos tipados conferida no `pyproject.toml`. As seções 2.7.8, 2.7.8.1 e 2.7.8.2 abaixo foram separadas da antiga seção *Não lançado* item a item, pela primeira tag que contém cada um; em *Não lançado* ficou só o pool (ultra-core 0.9.1, já publicado no PyPI), mergeado nos PRs #69/#70 e ainda não publicado no qobuz.

## [2.7.8.2] - 2026-12-19

### Testes e manutenção
- Tipagem do import opcional do ultra-core em `paths.py`: importa `ultra_core.auxiliares.destinos` via `importlib` e declara os helpers como opcionais, para o mypy aceitar o fallback do ultra-core < 0.8.4 e parar de marcar o caminho local como inalcançável.

## [2.7.8.1] - 2026-12-19

### Adicionado
- Destino de download indisponível usa o default canônico da plataforma/runtime só na operação atual; avisa o caminho efetivo e preserva o `config.ini`.
- Falhas locais de gravação após o início não são retentadas como rede nem acionam qualidade inferior ou troca de pasta; a faixa incompleta não é promovida.

### Testes e manutenção
- CI/Docker alinhados (Ruff format e armazenamento de credenciais no Docker).

## [2.7.8] - 2026-12-19

### Adicionado
- API, Apple/iTunes, auxiliares, biblioteca, configuração, downloads, letras, playlists, rede, tags e UI foram agrupados em subpacotes; imports antigos continuam funcionando. Pendências internas foram movidas para `docs/maintenance/todo.md`.
- `library review [PASTA]`: auditoria local somente leitura de tags, capas, letras, temporários antigos e pastas vazias. `--duplicates` e `--catalog` são análises opcionais; JSON inclui todos os achados e HTML os achados locais. O relatório nunca sobrescreve um arquivo existente.
- `tags --report` também identifica faixas sem letra embutida ou arquivo `.lrc`; um `.lrc` existente conta como letra.
- `tags --calcular-replaygain` preenche GAIN/PEAK ausentes ou zerados com análise local EBU R128; valores válidos da API e do arquivo são preservados, e `--dry-run` mostra o diff sem gravar.

### Testes e manutenção
- Piso de cobertura do CI subiu para **83%** (`fail_under` no `pyproject.toml`, `--cov-fail-under` no `tests.yml` e meta do `codecov.yml` juntos).

## [2.7.7] - 2026-12-16

### Corrigido
- Após o reset, a tela inicial volta a aparecer; o comando `tags` não repete o marcador `[+]`.

### Testes e manutenção
- Os testes isolam os caminhos de iOS/a-Shell; o estado do navegador do `inspector` agora tem tipagem explícita para o mypy.

## [2.7.6] - 2026-12-15

### Corrigido
- **`directory = ~/...` no iOS/a-Shell não cai mais na raiz do container (EPERM):** o `$HOME` do Python no a-Shell é a raiz do container do app, um nível acima de `Documents` e não gravável. Agora, no iOS, `~/...` e caminho absoluto dentro do container sem `/Documents` (inclusive o de um container antigo, de antes de reinstalar o app) resolvem para dentro de `~/Documents` preservando as subpastas, em todos os comandos (`dl`, `tags`, `lyrics`, `library`, `organize`, `duplicates`, `cleanup`, `doctor` e o assistente de primeira configuração) — a mesma regra do tidal-dl-ultra. Pasta externa usável (iCloud/Arquivos) continua onde está. `directory` vazio ou `/` no `config.ini` (ou `-d /`) é recusado com erro claro. A pré-verificação de espaço (`check_storage`) virou best-effort: pasta ainda inexistente ou `disk_usage` falhando no sandbox não derruba mais o download. Pasta do álbum/faixa que não pode ser criada vira falha daquele item, com a causa na tela, em vez de exceção genérica. No `COMMENT`, a taxa sai com vírgula (`44,1 kHz`, antes `44.1 kHz`), inclusive na linha de qualidade antiga preservada.

## [2.7.5] - 2026-12-15

### Corrigido
- **Numeração de disco/faixa com um índice só em toda exibição:** árvore, barra de progresso paralela (transitória) e resumo final mostram o mesmo índice, sempre com zero à esquerda -- álbum de 1 disco `[01/03]`, multi-disco `[01.01]`, faixa avulsa `[03/12]` com total conhecido (`[03]` sem total) e playlist `[01/20]` (posição com o total). Antes a barra mostrava `[01]` em álbum de 1 disco, o resumo perdia o disco e o zero (`[1/6]`, pela posição/total do lote) e a playlist saía `[01]` na árvore e `[1/3]` no resumo; agora o resumo carrega o índice pronto por item. Nome de arquivo, pastas `CD 01`, template de pasta única, tags e tracklist não mudam.

## [2.7.4] - 2026-12-15

### Corrigido
- **Tags nunca apagam valor existente com vazio (regra do dono, igual ao tidal):** o MP3 não inventa mais `TRACKNUMBER "1"` quando a API não informa o número nem apaga `TRACKTOTAL`/`DISCTOTAL` com total vazio quando falta `media_count` — a numeração do MP3 segue as mesmas regras do FLAC (só grava o lado informado; o outro lado do par é preservado). `EXPLICIT`/`ITUNESADVISORY`/`RATING`/`COMPILATION` são booleanas: retag de faixa não-explícita/não-coletânea remove o resíduo de gravação anterior. Toggle `no_*_tag` ligado (inclusive `no_link_tags`) agora **remove** a tag do arquivo, no download, no `tags` e na normalização offline, em vez de só não gravar de novo. Linhas customizadas do usuário no `COMMENT` (nota pessoal etc.) sobrevivem à remontagem do comentário nos dois formatos. `tags --covers-only` no MP3 atualiza o `TXXX COVER_SOURCE` junto da capa (antes continuava a fonte antiga); capa nova sem fonte informada grava `COVER_SOURCE: Desconhecida` e a linha `Capa: Desconhecida` nos dois formatos, nunca a fonte velha mentindo nem a linha sumindo sem critério. O `UNSYNCEDLYRICS` é preservado ao gravar tags/letra no MP3.
- **Resumo final no desenho único (ultra-core 0.7.0):** o resumo de álbum/faixa/playlist/lote sai da caixa antiga cinza de 48 colunas para o painel estruturado do núcleo — largura `min(72, terminal-1)`, rótulos + `:` em `accent_color` e valor na cor padrão, respiro entre seções, itens resumidos (primeiros 5 + `… e mais N faixas`; falhas e puladas sempre todas, com motivo), prefixo `[01/15]` com continuação alinhada, qualidade/diagnóstico empilhados no estreito e decimais com vírgula (`9,8 MB/s`, `42,0 s`), nada cinza. A cópia própria do `summary` no `ui.py` foi apagada. Painéis de home/ajuda também passam a `terminal-1`.

### Alterado
- **Qualidade real em tudo (ultra-core 0.8.0):** por faixa, sempre a qualidade real dela (probe do arquivo > stream entregue); sem fonte confiável, `qualidade desconhecida` — nunca o teto do nível configurado nem o máximo do catálogo disfarçado de entregue. O cabeçalho do álbum mostra `Qualidade pedida` e `Máx. no catálogo` (com `nem todas as faixas` quando o catálogo é misto), sem apresentar a maior faixa como o álbum inteiro; playlist/lote também mostram a qualidade pedida. O resumo agrupa pela qualidade real (uniforme uma linha; misto uma linha por qualidade com contagem, maior → menor) e o diagnóstico só aparece com divergência real (fallback/restrição). A pasta é corrigida no fim (completo, parcial ou retry, havendo ao menos uma faixa conhecida) com bits **e taxa**: uniforme `[FLAC 24/96]` (antes só `[FLAC 24]`), misto `[FLAC 24/192 · 24/96]`, acima de 3 distintas `[FLAC misto]`; com alguma desconhecida a tag descreve as conhecidas e o resumo/sentinela mostram o grupo desconhecido; nenhuma conhecida, sem tag falsa. Playlist normal continua sem qualidade na pasta. Pasta antiga `[FLAC 24]` é adotada e migrada sem baixar de novo (só quando inequívoca); renomeio nunca sobrescreve destino ocupado. Templates: `{quality_tag}` é o agregado real, `{bit_depth}`/`{sampling_rate}` só quando uniforme (misto vazios, sem espaço órfão), `{quality}` é o tier real uniforme ou `MIXED`; no nome da faixa os placeholders são da qualidade real dela. Fallback de tier propaga o entregue para resumo, pasta, banco, sentinela, histórico e nome da faixa. Faixa já existente é rotulada pela qualidade gravada (probe/banco), sem prometer teto. No `COMMENT`, se o probe falhar a qualidade sai como desconhecida com `Máx. no Qobuz:` rotulado à parte, preservando a linha real já gravada. Sentinela/banco/histórico/report guardam a qualidade real por faixa e o agregado explícito (leitura compatível com registros antigos; registro antigo só com tier não vira bits/taxa). `organize` usa o agregado da pasta de origem (álbum misto não se divide) e a auditoria de qualidade entende a tag nova/mista e a antiga. Busca não inventa mais `24b/96kHz`/`16b/44.1kHz` sem o dado do catálogo.
- **Dependência:** `ultra-core>=0.8.0,<0.9` (qualidade real/agregado do núcleo). No a-Shell, atualize o núcleo junto (`pip install -U ultra-core qobuz-dl-ultra`); o `constraints-ashell.txt` não fixa o ultra-core e não foi alterado nesta fatia.

## [2.7.3] - 2026-12-14

### Alterado
- **Visual unificado com o tidal-dl-ultra (ultra-core 0.6.0):** todos os modos passam pelo mesmo desenho do núcleo (`ultra_core.ui.apresentacao`): painel de 72 colunas, pares `Rótulo: valor` com só o rótulo/comando em `accent_color` e explicações na cor padrão do terminal, bloco por item com `[+]`/`[-]`/`[!]`, diff de tags, resumo explicado com um respiro entre blocos e comando sugerido em accent. Vale para retroativos (`tags`/`lyrics`, com Paralelismo/Resumo/Erros), manutenção (`duplicates` sem o bloco duplicado, `cleanup`, `scan`, `library`, `stats` com álbuns por ano e últimos, `organize`, `inspect`), `sync-playlist`/`import-playlist`/`lucky`/`watch` em pt-BR com prompt `[s/N]`, home (início rápido, dicas, versão e ordem de comandos iguais), `config show` num painel CONFIG só (JSON plano `perfil`/`arquivo`/`opcoes`, vazio em branco, `True`/`False`), `doctor` (título, Plataforma, Valores do config e Login), erros de uso legíveis com lista de comandos quebrada e saída 2, TUI de busca (título `RESULTADOS: <busca>`, cartão com uma linha de metadados, rodapé completo e `Item N de M · ordem · layout`) e download (índice `[01/03]`, qualidade `FLAC 24-bit/96 kHz`, nota de qualidade sem quebra feia, `[dry-run]` em accent). Sem emoji desalinhando caixa nem cor fixa amarelo/ciano nas mensagens.
- **Sem login, erro limpo:** `dl`/`user`/`retry`/`sync-db`/`tags` sem credenciais mostram uma linha ("Você não está logado.") e o comando sugerido `qobuz-dl login`, com saída 1 — sem traceback nem `[*] Logando...` colado. A tela de credenciais e a da conta seguem a mesma regra de cor (só rótulos/comandos em accent).
- **Dependência:** `ultra-core>=0.6.0,<0.7` (as primitivas de apresentação). No a-Shell, atualize o núcleo junto (`pip install -U ultra-core qobuz-dl-ultra`); o `constraints-ashell.txt` não foi alterado nesta fatia.

## [2.7.2] - 2026-12-14

### Adicionado
- **Paridade de modos com o tidal-dl-ultra (furo 6 + bônus inverso):** `--concurrency` vira alias de `--max-workers` em todos os lugares onde ele existe (download, `fila baixar`, `tags` e `lyrics`), igual ao tidal; `tags --offline` normaliza só as tags locais, sem rede e sem login (a capa não é pesquisada; `--covers-only` offline não tem o que fazer), e `tags --limit N` limita a N arquivos; `lyrics --force` substitui letras já existentes e `lyrics --limit N` limita a N arquivos — os três espelhando o tidal.

### Alterado
- **`completion` exige o shell** (`qobuz-dl completion bash|zsh|fish`), igual ao tidal: sem argumento agora é erro de uso, em vez de assumir bash.

## [2.7.1] - 2026-12-14

### Corrigido
- **Cinco achados antigos, numa fatia:** `dl --dry-run` agora simula de verdade, igual ao tidal (resolve e lista álbum/faixas e motivos de pular, sem pedir stream, sem gravar arquivo/banco/pasta e sem marcar `[DONE]`; antes a flag era ignorada e baixava); o loop de tiers respeita `allow_quality_fallback = false`/`--no-fallback` (falha de rede/servidor não desce mais a qualidade em silêncio); `og_cover` deixou de ser morto — ligado (padrão) busca a capa Apple HQ primeiro, desligado no `config.ini` usa só a capa do Qobuz, igual ao tidal (`--og-cover` religa); `--sync-db`/`sync-db` sai com código 0 em sucesso (antes `sys.exit` com a mensagem saía 1); e o help do `--multi-tags` descreve o comportamento real (vários valores no próprio campo, sem campos plurais separados).

### Alterado
- **Manutenção de CI (sem mudança no programa):** o Dependabot não mexe mais no `constraints-ashell.txt` (`exclude-paths` no bloco `pip` do `dependabot.yml`) — o arquivo registra as versões observadas/validadas no a-Shell/iPad e bump automático desfazia o propósito dele; `pyproject.toml` e `requirements.txt` continuam atualizados normalmente. O piso de cobertura do CI subiu de 60% para 75% (`fail_under` no `pyproject.toml` e `--cov-fail-under` no `tests.yml`; medido ~79,4%).

## [2.7.0] - 2026-12-14

### Alterado
- **Primeira configuração em 6 etapas (mesmo desenho do tidal-dl-ultra 0.5.1):** boas-vindas em caixa, 1 cor de destaque (já aplicada e gravada), 2 login embutido (OAuth pelo navegador, e-mail + token do Web Player ou pular; validação dentro da etapa, com tentar de novo/trocar/seguir sem login), 3 pasta validada, 4 qualidade (5/6/7/27 com validação), 5 nomes de pasta/faixa com exemplo e validação, 6 preferências (letras/.lrc/tradução no idioma da conta/Genius opcional/paralelos/layout), com resumo e confirmação antes de salvar e próximos passos curtos no fim. Uma pergunta por bloco; título de etapa, comandos e rótulos antes de `:` em `accent_color`, explicações na cor padrão. Interromper (Ctrl+C/EOF, inclusive no OAuth) sai limpo com 130, sem perder cor/login já feitos (`assistente_incompleto` retoma de onde parou). O reset parte dos valores atuais e reconhece o login existente, em vez de zerar tudo; o armazenamento do token (keyring × `credentials.json`) é perguntado em português, só depois do login válido. Nenhuma chave muda de nome ou padrão.

## [2.6.9.10] - 2026-12-13

> Release da paridade restante com o tidal-dl-ultra sobre o `ultra-core`
> 0.5.0: auth no modelo do tidal (lote 7), capa Apple/auxiliares/MusicBrainz
> pelo núcleo (lotes 4/5), padrão único de hábito (lote 2) e
> `--since`/`--before`/`--tag-only` funcionando de verdade (lote 3).
> Requer `ultra-core>=0.5.0,<0.6`. O login antigo no `config.ini` migra
> sozinho, sem perder a sessão.

### Adicionado
- **`logout` e login no modelo do tidal-dl-ultra (lote 7 da paridade):** o token (e o `genius_token` e a senha) mora no keyring do sistema ou em `credentials.json` (permissão 0600) ao lado do `config.ini` — nunca mais em texto puro no INI. Segredo antigo no `config.ini` (`user_auth_token`/`user_token`/`auth_token`/`genius_token`/`password`) migra sozinho na primeira leitura, sem perder o login: grava no destino novo, relê para conferir, deixa backup redigido `config.ini.bak-migracao` e só então limpa o INI; se algo falhar, o INI fica como estava. `qobuz-dl logout` apaga o login de todos os lugares (keyring, `credentials.json` e segredo antigo do INI), mesmo sem config ou com ele quebrado, mantendo e-mail e preferências. Superfície igual à do tidal: `login` entra pelo OAuth (`login --manual`/`auth -l` cola o token), `user` mostra a conta e o `auth` multifunção continua (`account`/`profile`/`me`/`info` idem).
- **`proxy` no `config.ini`** (chave completável; `config get/set proxy`): precedência `--proxy` > `QOBUZ_DL_PROXY` > `config.ini` > `HTTPS_PROXY` herdado, valendo para download, letras, hooks, fila (nome do link) e `update` — a mesma do tidal.
- **`QOBUZ_DL_DISABLE_KEYRING`** vence o `config.ini` (como o `TIDAL_DL_DISABLE_KEYRING` no tidal).

### Alterado
- **`disable_keyring` com a mesma semântica do tidal:** `true` significa `credentials.json` 0600 (não mais texto puro no `config.ini`); o padrão é ligado no iOS/a-Shell (sem keyring lá) e desligado no resto; sem backend de keyring, a gravação cai para o arquivo sem virar a chave no INI. O assistente (`-r`) não pergunta mais no a-Shell.
- **`login` sem flag agora é OAuth** (antes pedia e-mail/token manualmente): use `login --manual` ou `auth -l` para colar o token do Web Player.
- **Capa Apple, arquivos auxiliares e MusicBrainz vêm do ultra-core 0.5.0 (lotes 4/5 da paridade).** A busca da capa Apple HQ + links Apple Music (prova de identidade por UPC/ISRC, diário de erros), o `<Álbum> - Tracklist.txt`, o `.report.json`/`report.html`/`collection_index.jsonl` e os IDs do MusicBrainz saíram para o núcleo compartilhado com o tidal-dl-ultra; aqui ficam shims com o vocabulário do Qobuz (mesmas variáveis de ambiente, mensagens e formatos -- comportamento e saída idênticos). Requer `ultra-core>=0.5.0,<0.6`.
- **Paridade lote 2 (hábitos iguais aos do tidal-dl-ultra):** a busca
  canônica passa a ser `search` (aliases `interactive`/`i`/`fun` seguem
  valendo); `--layout/--interactive-layout` escolhe o layout do seletor e
  `--ui cartao|compacto|tabela` (valores do tidal) mapeia para ele, com
  `--ui` sendo a densidade. Ctrl+C sai com código **130** (antes 1),
  inclusive no modo checklist JSON e nos retroativos `watch`/`lyrics`/`tags`.
  Resumo final rico igual ao do tidal (itens + qualidade entregue/
  diagnóstico) no álbum, na faixa avulsa, na playlist, no lote e na
  playlist importada. Home com painel **Sessão** (Login/Qualidade/Pasta/
  Baixados, só arquivos locais) além do aviso de update; `--help` da raiz
  continua sendo a home. `--progress-json` no formato único (uma linha por
  evento, `ts`, eventos `faixa_iniciada/faixa_concluida/faixa_falhou/
  faixa_pulada/resumo`; os nomes antigos `track_start` etc. saíram).
  Árvore/cinza iguais ao núcleo: "Procurando letras" suprimido no paralelo,
  ramos `├─` nas letras e cinza das métricas em 240. Seletor com ordenação
  `o` (ciclo relevância/data/título/artista/qualidade) e `c` (compacto),
  além de `n`/`m`/`b` e `a`/`y`/`Y`. Ajuda de `--max-workers` corrigida
  (padrão real 3).
- **Chaves ligadas:** `progress_bar` (e `--no-progress`) desliga as barras;
  `retries` é o número de tentativas do download (padrão 5);
  `requests_per_minute` limita a API (padrão histórico 480/min = 8/s;
  `QOBUZ_API_RATE_LIMIT` continua mandando); `playlist_folder` é o template
  da pasta da playlist (padrão `Playlist/{playlist_title}`, o caminho de
  sempre). As quatro entram no `config completar`. `only_synced_lyrics` é
  aceita/documentada: aqui a letra gravada já é sempre a sincronizada.
  `config completar` sem `config.ini` cria um mínimo e completa (igual ao
  tidal), sem assistente.
- **Arquivos:** `COPYRIGHT` sem o literal `"n/a"`; `.m3u8` com newline no
  fim (formato único com o tidal).

### Corrigido
- **`--since`/`--before`/`--tag-only` funcionando de verdade** (lote 3 da
  paridade): as três flags eram parseadas e ignoradas. `--since` e
  `--before` agora filtram por data de lançamento — inclusivos nos dois
  lados, ano isolado expande para o ano inteiro — na listagem de
  artista/gravadora/playlist e conferidos de novo no download do álbum
  e da faixa (antes de pedir o stream; fora do intervalo pula sem
  contar como falha; item sem data não é descartado). Data inválida na
  flag é recusada no parse; no `config.ini`, vira erro claro (exit 2)
  só no caminho de download, sem quebrar `tags`/`inspect`.
  `--tag-only` reaplica as tags nos arquivos já baixados (álbum, faixa
  e playlist, localizados pelo índice da biblioteca/banco) sem baixar
  áudio, capa ou letra — capa embutida e COMMENT preservados, links do
  serviço regravados, `--musicbrainz` respeitado; ausente pula com
  aviso e o item falha. O help do `--before` passa a dizer "até,
  inclusive" (antes dizia "anteriores a").

## [2.6.9.9] - 2026-12-13

### Alterado
- **Home e ajuda: só os comandos e os rótulos coloridos.** Bordas, títulos e explicações da tela inicial e da ajuda de comando ficam na cor padrão do terminal; o `accent_color` fica só nos comandos (nome/aliases, uso/exemplo, flags, início rápido, dicas), no logo e em todo rótulo curto antes de `:` (com os dois-pontos), com o texto depois na cor padrão. No `doctor`, os rótulos com `:` também levam accent, sem mudar o resto; a UI de download não muda. Requer `ultra-core>=0.4.1,<0.5`.

## [2.6.9.8] - 2026-12-13

> Release da unificação com o tidal-dl-ultra (Lotes 1 a 3): os dois programas
> passam a ter a mesma organização e complexidade — o que é gravado nos
> arquivos, a biblioteca em disco, o terminal e a configuração vêm do núcleo
> compartilhado `ultra-core` 0.4.0, e só diverge o que a plataforma impõe.
> Nenhum `config.ini` precisa mudar: as chaves antigas continuam lidas
> (migradas para os nomes canônicos) e a saída do terminal é a mesma de antes.

### Adicionado
- `--version` e alias `search` para o modo interativo (igual ao tidal-dl-ultra); `--delay` aceita frações de segundo e o `delay` do `config.ini` agora é lido (a flag manda).

### Alterado
- **Terminal e configuração pelo `ultra-core`:** árvore de downloads paralelos, caixas/painéis coloridos com `accent_color`, home/ajuda/`doctor`, base do seletor interativo e da busca e o assistente da cor de destaque passam a ser os do núcleo, com a mesma saída (snapshot sem cor idêntico ao anterior).
- **Configuração unificada com o tidal:** chaves canônicas (`quality`, `directory`, `allow_quality_fallback`, `save_lrc`, `lyrics`, `save_cover_file`, tamanhos de capa via `cover_size`) leem as antigas migradas; `config get` devolve o valor migrado, `config set` valida pela tabela única e `config completar` acrescenta exatamente as mesmas opções de antes. `progress_bar`/`retries`/`requests_per_minute`/`playlist_folder` são aceitas e validadas, mas ainda sem efeito aqui.
- **Biblioteca pelo `ultra-core`:** catálogo `library.db` no schema único v6, banco de dedup no esquema único (migração sem perda, com backup), sentinela `.streamrip.json` no payload único (`success` real e caminho por faixa; leitura compatível com o tidal e com os payloads antigos), nomes/templates/sanitização/truncamento/release-type e o `scan` pelo núcleo. Mesma organização em disco e mesmos nomes de arquivo (exceto nomes reservados do Windows, que ganham prefixo `_`); numa biblioteca mista, o scan não casa pasta do tidal pelo ID.
- **Padrões internos consistentes com o assistente** (qualidade 27, limite 500, `max_workers` 3, `og_cover` ligado, templates das constantes); chaves de hooks sem segredo entram na tabela de padrões do `config completar`.
- **MP3 com o mesmo conjunto de tags do FLAC:** grava também ARTISTSORT/ALBUMARTISTSORT/COMPILATION/EXPLICIT/RATING/COVER_SOURCE e ReplayGain de álbum, e o COMMENT do MP3 segue o mesmo formato do FLAC (incl. preservar a linha `Letra:` ao trocar a capa). O mime da capa embutida é detectado dos bytes.

## [2.6.9.7] - 2026-12-13

> A 2.6.9.6 foi preparada e mergeada, mas **não foi publicada**; o conteúdo dela
> está incorporado nesta versão, junto com as Fases 1 e 2 do núcleo compartilhado
> (letras e tags pelo `ultra-core`).

### Alterado
- **Tags agora são gravadas pelo `ultra-core` (Fase 2 do núcleo compartilhado):** dependência `ultra-core>=0.2.0,<0.3`. A escrita final de `tag_flac`/`tag_mp3` (campos, tags multivaloradas, tags de link derivadas do COMMENT, IDs do MusicBrainz) passa pelo `ultra_core.tags.gravar_tags` com o vocabulário Qobuz+Apple, preservando tags que já estavam no arquivo e não foram mencionadas (inclusive de outro serviço) e a capa existente. Montagem das tags/COMMENT, capa embutida e os modos `--covers-only` continuam locais. Sem mudança de comportamento.
- **Pilha de letras agora vem do `ultra-core` (Fase 1 do núcleo compartilhado):** nova dependência do `ultra-core` (Python puro, instala no a-Shell; faixa atual `>=0.2.0,<0.3`). Os módulos `lyrics_engine`, `lyrics_providers_extra`, `binilyrics`, `mxm_traducao`, `idiomas`, `provedores_letra`, `lyrics_comment` e `resilient_http` viraram shims de compatibilidade que reexportam a implementação do núcleo, preservando os padrões do qobuz-dl-ultra (user-agent, terminal e sessão HTTP). Sem mudança de comportamento.
- **Pilha de letras desacoplada (Fase 1 do núcleo compartilhado com o tidal-dl-ultra):** `LyricsEngine` e `ExtraLyricsProviders` aceitam `user_agent` injetável (o padrão continua `qobuz-dl-ultra/<versão>`), o terminal vira dependência injetável (`terminal=`, padrão o `ui` atual) e as opções de letras viram contrato duck-typed documentado em `provedores_letra.OpcoesLetra` (`lyrics_providers`, `lyrics_word_sync`, `lyrics_translation_lang`), sem depender do `QobuzDLSettings`. Sem mudança de comportamento; testes em `test_lyrics_desacoplado.py`.


### Adicionado
- **Novos provedores de letras sincronizadas:** a cascata passa a ser Qobuz, LrcRed, BetterLyrics, BiniLyrics, Musixmatch, Unison, LyricsPlus, SimpMusic, LRCLIB, KuGou e Megalobiz, todos selecionáveis com `--provedor`/`lyrics_providers`. Fontes TTML podem trazer traduções associadas às linhas; com tradução pedida, a busca continua procurando uma versão bilíngue compatível antes de gravar. Código em `qobuz_dl/lyrics_providers_extra.py`; testes em `test_lyrics_providers_extra.py`.
- **Paralelismo no comando `tags`:** `--max-workers N` processa vários arquivos ao mesmo tempo (máximo efetivo de 3; também lê `max_workers` do `config.ini`, com padrão sequencial). As buscas Qobuz/Apple e a preparação dos arquivos usam workers limitados; a transação do journal de `--undo` continua serializada para não misturar backups. Testes em `test_retro_tags_loop.py`.
- **Idioma correto no frame USLT do MP3:** em vez de `eng` fixo, o frame leva o idioma da letra em ISO 639-2 minúsculo (`por`, `jpn`, `spa`...); letra bilíngue ou de idioma desconhecido leva `xxx`, o valor neutro da especificação ID3. Evita que players que escolhem a letra pelo idioma do frame se confundam com uma letra em português marcada como inglesa. Código em `qobuz_dl/idiomas.py`; testes em `test_idiomas.py` e `test_lyrics_engine_origem.py`.
- **BiniLyrics: tradução embutida na linha (TTML):** o parser agora entende `<span ttm:role="x-translation" xml:lang>` dentro do `<p>` (além do `<head>`, que continua valendo e tem prioridade no mesmo idioma). Esses spans e os de romanização (`x-roman`) saem do texto da linha e dos fragmentos por palavra, então a tradução não se mistura mais ao original; vocais de apoio (`x-bg`) continuam como letra.
- **BiniLyrics: `type` e `automaticallyCreated`:** só traduções `type="subtitle"` (ou sem tipo) são usadas; `replacement` troca o texto da linha e é ignorada. A marca `automaticallyCreated="true"` é lida (`TTMLDocument.translation_meta`, `translation_is_automatic`): uma tradução não automática vence a automática, mesmo de uma variante menos específica (`pt` humana antes de `pt-BR` automática); se só houver automática, ela ainda é usada e o motivo fica no log de depuração.
- Organização da raiz: exemplo de blacklist movido para `docs/examples/` e patch de configuração para `tools/patches/`; arquivos de configuração e empacotamento que dependem de caminhos convencionais continuam na raiz.

### Corrigido
- **Manutenção:** a limpeza apontada pelo Vulture foi feita e o workflow de qualidade que a documentação já citava passou a existir de fato (`.github/workflows/qualidade.yml`, sem bloquear PRs); parâmetros vestigiais removidos de letras/sincronização e teste de pasta somente leitura ajustado para ambientes executados como root e leitura de pixels da capa compatível com o Pillow novo sem quebrar o antigo.

## [2.6.9.5] - 2026-12-11

### Adicionado
- **Atalho `icloud:` para a pasta de downloads:** `directory` no `config.ini` e `-d` aceitam `icloud:Qobuz Downloads` (ou `~iCloud/Qobuz Downloads`), que vira a pasta do iCloud do a-Shell no aparelho em uso, sem digitar `/private/var/mobile/Library/Mobile Documents/iCloud~AsheKube~app~a-Shell/Documents`. A base vem de `QOBUZ_DL_ICLOUD`, do atalho `~iCloud` do a-Shell ou dos caminhos usuais, nessa ordem; sem iCloud no aparelho, o comando que usa a pasta para com uma mensagem clara (nunca grava em outro lugar em silêncio). Vale para `dl`, `tags`, `lyrics`, `organize`, `duplicates` e `cleanup`. Teste: `test_atalho_icloud.py`.
- **`tools/ajustes_icloud.py` (ajustes entre aparelhos pelo iCloud):** `status`, `push` e `pull` copiam as opções de `[qobuz]` que não são segredo nem dependem do aparelho (qualidade, formatos, letras, tags...) e o `blacklist.txt` para uma pasta do iCloud do a-Shell. Ficam de fora `directory`, workers/partes/limite de banda, ntfy/webhook e todas as credenciais. `--credenciais` (opcional) leva também o login do Qobuz em `credenciais.ini` (texto puro no iCloud, permissão 600); `remover-credenciais` apaga a cópia. O `pull` faz `.bak` e ignora chaves fora das listas. Testes: `test_ajustes_icloud.py`.
- Testes `test_lyrics_engine_mxm_traducao.py` (a cola da tradução do Musixmatch no engine) e `test_ui_arvore_faixa.py` (um só `└─` por faixa, sequencial e paralelo).
- **Velocidade no log de download:** a linha `Concluído` de cada faixa passa a mostrar a velocidade média (`78.3 MB · 6.2 s · 12.6 MB/s`), calculada com os bytes que de fato chegaram pela rede (`DownloadResult.transferred`), não com o tamanho final. Fica omitida para arquivos pequenos (menos de 1 MB ou 0,5 s), como capas. Serve também para medir se uma mudança de rede ajudou.
- **Hi-res fatiado começa mais rápido:** a consulta de tamanho (HEAD) dos segmentos antes da barra passa a ir em lotes de 16 quando o HTTP/2 está ativo (multiplexado na mesma conexão); sem HTTP/2 continua no número de `segment_workers`. `http_download.http2_ativo(client)` diz se o cliente foi criado com HTTP/2.
- **`download_parts` / `--download-parts N` (opcional, padrão 1):** baixa o áudio de arquivo único em até 4 faixas de bytes, uma conexão por faixa (as partes usam HTTP/1.1 próprio, porque no HTTP/2 tudo dividiria uma só conexão). Só vale para arquivos de 8 MB ou mais; se o servidor não aceitar `Range`, o arquivo mudar ou uma parte falhar 4 vezes seguidas, volta sozinho ao fluxo único (com aviso, exceto para arquivo pequeno). Com `--max-workers` > 1 o total de conexões respeita o orçamento de 16 (`download_parts_efetivo`). O log mostra `· N conexões`. Testes em `test_download_em_partes.py` e `test_velocidade_e_lote_head.py`.
- **`fila baixar` aceita as opções de rede:** `--max-workers`, `--segment-workers` e `--download-parts` (antes davam "unrecognized arguments"; só o `dl` as tinha). As três são definidas num só lugar (`commands._add_rede_args`) e valem só para o `baixar`; qualidade e pasta continuam no `dl [opções] @fila`. Teste em `test_fila_subcomando.py`.
- **Árvore de detalhes sob `Concluído` (modo paralelo):** em vez de tudo emendado numa linha (`44.8 MB · 7.3 s · 6.1 MB/s · 4 conexões · letras: BILINGUAL · … · via Qobuz`), cada faixa mostra um ramo por assunto: **Arquivo** (tamanho, tempo, velocidade), **Origem** (`via Qobuz`, conexões) e **Letras**. Tela larga (60 colunas ou mais) leva rótulos; tela estreita (celular) mostra só o texto de cada ramo, quebrando por métrica e alinhado sob si mesmo. Os ramos ficam sob o texto de `Concluído:` e o bloco inteiro sai numa única escrita, então faixas em paralelo não misturam linhas. O modo sequencial não mudou (já era uma árvore). Código em `ui._linhas_do_bloco`; testes em `test_arvore_concluido.py`.
- **Link do artista:** o COMMENT ganha `Artista Qobuz: https://open.qobuz.com/artist/ID` (ID do artista do álbum; na falta, o da faixa; sem ID, a linha não é gerada) e a tag `QOBUZ_APP_ARTIST_URL` (MP3: `WXXX` "Qobuz app (artista)"). O `tags` completa os arquivos antigos, inclusive no `--covers-only`.
- **`inspect` mostra os links e abre o que você pedir:** o relatório ganha o grupo "Links" (as cinco URLs, em vez de "Outras tags"), **dentro da caixa e com cada URL inteira numa linha só**: as caixas do relatório (todas, para ficarem iguais) alargam só o necessário para a URL caber, até a largura do terminal (antes a URL era quebrada na largura de 72 colunas e tocar/copiar levava só um pedaço; o a-Shell não entende link clicável por trecho, OSC 8). Vale também para a URL do álbum e para as linhas do COMMENT. Só a URL que não cabe nem na tela inteira sai fora da caixa, sem quebra forçada (o terminal quebra e ela continua um texto só). Novo `ui.painel_largura(cols)` e `qobuz-dl inspect ARQUIVO --abrir qobuz|album|artista|apple|apple-album` abre o link direto no app (no a-Shell usa o comando `open`). Funciona sem login e também em arquivo antigo, que só tem o link no COMMENT. Sem o link no arquivo, avisa para rodar o `tags`.
- **Links em tags próprias (URL pura):** os links do COMMENT (`Faixa Qobuz:`, `Álbum Qobuz:`, `Faixa Apple Music:`, `Álbum Apple Music:`) agora também são gravados cada um numa tag, só com a URL, sem rótulo: no FLAC `QOBUZ_APP_TRACK_URL`, `QOBUZ_APP_ALBUM_URL`, `QOBUZ_APP_ARTIST_URL`, `APPLE_MUSIC_TRACK_URL`, `APPLE_MUSIC_ALBUM_URL`; no MP3, frames `WXXX` ("Qobuz app (faixa)", "Qobuz app (álbum)", "Apple Music (faixa)", "Apple Music (álbum)"). Resolve o link que o player cortava na primeira linha do COMMENT e que, ao copiar, levava junto o rótulo. As tags são sempre derivadas do COMMENT (que continua com os links), então nunca divergem: link novo ou trocado atualiza a tag e link que saiu do COMMENT (ex.: faixa Apple de outra edição) remove a tag. Vale nos downloads e em todos os modos do `tags` (inclusive `--tags-only` e `--covers-only`, que completam as tags de arquivos antigos mesmo quando o COMMENT já estava certo). `QOBUZ_APP_*` são os links `open.qobuz.com` (abrem no app); a tag `QOBUZ ALBUM URL` que já existia é a página web. Desligue com `--no-link-tags` ou `no_link_tags = true` no `config.ini` (o COMMENT não muda). Módulo novo `qobuz_dl/link_tags.py`.

### Corrigido
- **Pasta externa no iOS/a-Shell (iCloud) era trocada por `Documents`:** `dl -d /caminho/absoluto` e o `directory` do `config.ini` fora de `Documents` viravam `Documents/<último nome>` (o `cli.py` e o `retro_tags.resolve_library_dir` remapeavam tudo), e a música ia para o disco do aparelho. Agora um caminho absoluto que existe, ou cuja pasta-mãe existe, fica onde está (`paths.caminho_externo_usavel`); relativo e absoluto sem pasta-mãe (container antigo) continuam indo para `Documents`. Vale para `dl`, `tags`, `lyrics` e `tags` offline. Teste: `test_pasta_externa_ios.py`.
- **Árvore da faixa com dois `└─`:** "Nenhuma letra encontrada" e o `Concluído` fechavam os dois com `└─`, e "Letras:" mudava de ramo conforme o tipo da mensagem (só `lyrics` virava `├─`). Agora toda mensagem de letra é filho da faixa; no modo paralelo todas entram no bloco `Concluído` (inclusive "nenhuma letra" e erros, que saem mesmo em `--quiet`); faixa que não concluiu com ramo aberto recebe `└─ Não concluída` (`FECHAR_ARVORE_SEM_CONCLUSAO = False` desliga). O estado da faixa ganha `aberto` e `erro`.
- **mypy no a-Shell acusava `unreachable` em `link_tags.abrir_url`:** com `sys.platform == "ios"` o mypy tratava a comparação como constante. `sys.platform` agora passa por uma variável `str`.
- **`tags` não diz mais que o COMMENT foi atualizado quando o texto é o mesmo:** o COMMENT é remontado sempre na mesma ordem, então um arquivo cujas linhas estavam em outra ordem (ou com espaço no fim da linha) aparecia como "alterado", com um diff de duas linhas idênticas (`- Letra: ...` / `+ Letra: ...`). Agora, no COMMENT (FLAC e MP3), a ordem das linhas e os espaços nas pontas não contam como mudança: o arquivo entra em "Já corretos", a tela diz "já estavam corretas (só a ordem das linhas foi ajustada)" e o diff só mostra as linhas que saíram ou entraram de verdade. Nas outras tags a ordem continua valendo (o 1º artista é o principal). Também corrigido: linhas longas que só diferem depois do corte de 100 caracteres (um link `?i=111` contra `?i=222`) apareciam iguais; o começo comum agora é abreviado com `…` para a diferença aparecer; e a decisão de "alterado" comparava o texto bruto enquanto a contagem e o diff comparavam o normalizado (arquivo contado como atualizado com 0 campos). Tudo passa por `retro_tags._tags_diferem`. A gravação em si não mudou: o arquivo continua sendo regravado.

## [2.6.9.4] - 2026-12-09

### Adicionado
- `tests/manual/listar_opcoes_musixmatch.py`: lista **todas** as gravações que o Musixmatch encontra para uma faixa (busca por artista+título e busca livre), marca a que o programa escolheria (sem e com ISRC) e mostra, para cada uma, letra sincronizada, quantas traduções existem e o veredito das checagens; `--ver N` mostra a opção N linha a linha. Testes em `test_listar_opcoes_musixmatch.py`.
- **Musixmatch acha faixas com convidado:** o artista "A, B" agora também é tentado como "A & B" (e "A, B & C"), que é como o Musixmatch costuma cadastrar (ex.: "Kendrick Lamar & SZA"; com vírgula ele não achava). O log de debug passa a dizer por que uma consulta voltou sem letra (HTTP, status do servidor ou faixa sem letra sincronizada).
- **Musixmatch identifica a faixa pelo ISRC:** a primeira tentativa (só na primeira variante do nome) envia o ISRC junto de álbum e duração (`track_isrc`), para casar a gravação exata, que é de onde vem a tradução. Se não achar, seguem as tentativas de antes (álbum + duração, depois só artista + título), então nada que funcionava deixa de funcionar. ISRC malformado nunca é enviado. `QOBUZ_DL_MXM_ISRC=off` volta ao comportamento anterior.
- **`--provedor` (letras só numa fonte):** `qobuz-dl lyrics PASTA --provedor musixmatch` busca só no Musixmatch; também aceita `qobuz`, `binilyrics` e `lrclib`, vários separados por vírgula (`musixmatch,lrclib`) ou a opção repetida, e vale no `dl` (`--lyrics-provider` é o mesmo nome). Apelidos aceitos: `musicmatch`, `mxm`, `binylyrics`. No `config.ini`: `lyrics_providers = musixmatch` (a linha de comando vale mais; `todos` volta ao padrão; valor inválido avisa e usa todas). A ordem da cascata não muda, e se a fonte escolhida não tiver a letra nenhuma outra é consultada (o aviso "Nenhuma letra encontrada" diz que a busca foi restrita). O cabeçalho do `lyrics` mostra `Provedor : só Musixmatch`. Código em `provedores_letra.py` (nomes e leitura, só biblioteca padrão), `LyricsEngine._provedores_ativos`, `settings.lyrics_providers`, `commands._add_provedor_arg`.
- **Tradução no Musixmatch, só quando passa em todas as checagens.** Com tradução pedida (`lyrics_translation_lang`), o Musixmatch agora também busca a tradução (`crowd.track.translations.get`) e a junta à letra sincronizada no **mesmo tempo** de cada linha. Ela só entra se estiver **completa** (100% das linhas traduzíveis, achadas pelo texto da linha e não pela posição), **da mesma versão da letra**, **sem texto copiado do original** (≤ 10% de linhas iguais) e **no idioma pedido** (idioma dito pelo servidor, alfabeto e palavras comuns de pt/en/es/fr/de/it). Em qualquer dúvida a tradução é descartada e a letra sincronizada original segue como antes. Letra que já está no idioma pedido não é traduzida. A *qualidade do sentido* não dá para garantir por código (as traduções são da comunidade). Módulo novo `qobuz_dl/mxm_traducao.py`; `QOBUZ_DL_MXM_TRADUCAO=off` desliga.
- **Cascata de letras com tradução:** se o BiniLyrics achar a letra **sem** tradução e você pediu tradução, ela fica de reserva e o Musixmatch tenta a versão bilíngue; se ele não tiver (ou a tradução for recusada), sai a do BiniLyrics. O LRCLIB, que não traduz, nem é consultado nesse caso. O Qobuz (sincronizada) continua na frente. Custo: uma consulta a mais ao Musixmatch por faixa nesse caso. No `lyrics`, a letra bilíngue do Musixmatch conta como prioridade 3 (igual ao BiniLyrics), então não é trocada por uma sem tradução.
- `tests/manual/ver_traducao_musixmatch.py`: confere uma faixa real (status do servidor, cobertura, idioma, linhas lado a lado; `--bruto` mostra os nomes dos campos da resposta).
- **`qobuz-dl fila`**: a fila de links do Atalho do iOS como subcomando. `fila adicionar LINK...`, `fila` (= `listar`), `fila nome LINK...`, `fila repetir` e `fila limpar [tudo|pendentes|falhos]` não pedem login (o mesmo que `python3 -m qobuz_dl.fila`, que continua igual e é o que os Atalhos usam); **`fila baixar [LINK...]`** baixa a fila direto no a-Shell, sem o Long Command do Atalho (o mesmo que `dl @fila`, com a saída normal do terminal; links dados vão antes da fila). Sai com código 1 se algum link não baixou (ele fica em `.falhou` e o `fila repetir` o devolve) ou se a fila estava ocupada por outro download; o `dl @fila` não mudou (continua saindo com 0), para não alterar o que os Atalhos já recebem. Vale `--perfil`. O `fila baixar` usa as opções do `config.ini`; para qualidade e pasta por linha de comando, `dl [opções] @fila`. Ele também indexa a biblioteca (faixa já baixada não se repete) e dispara os hooks, como o `dl`. Código em `fila.executar` (as cinco ações locais), `commands.fila_args` e `cli._eh_fila_baixar`; `cli._baixar_fontes` passou a devolver o resultado da fila.
- `docs/IOS_ATALHO.md` explica como baixar a fila pelo a-Shell em vez do Atalho; testes em `tests/unit/test_fila_subcomando.py`.

### Corrigido
- **Tradução do Musixmatch não é mais descartada quando o servidor manda o status vazio:** a lista `track_lyrics_translation_status` vazia (`[]`) era lida como "não há tradução", mesmo quando o servidor devolvia a tradução completa logo depois (visto na "Starboy"). Agora vazio = "não informou" e a tradução segue para a verificação de sempre.

## [2.6.9.3] - 2026-12-08

### Adicionado
- **Capa da Apple/iTunes só é trocada com certeza ("prova de identidade").** Antes a decisão era por semelhança de texto, que não enxerga um número: `Song Part 1` e `Song Part 2` (94%), `Intro` de `Greatest Hits Vol. 1` e `Vol. 2`, remaster de 2013 e de 2019 passavam como a mesma coisa. Agora o candidato é recusado (e a capa original fica) quando: os **números** do título ou do álbum diferem (Part, Vol., ano do remaster); os **artistas** não são os mesmos como CONJUNTO (a Qobuz escreve `A1, A2, A3` e a Apple `A1, A2 & A3`: o separador não importa, quem são os artistas sim; `A1, A2` x `A1` e `A1, A2` x `A1 & A3` davam 100% no comparador antigo, que só via se *algum* artista parecia com *algum*); as palavras **entre parênteses** diferem (Radio Edit, Mono, Sped Up, Spanish Version, `- Radio Edit`...); a **duração** difere mais de 3 s; a **posição** da faixa ou o **número de faixas** do álbum diferem; ou a **imagem** da Apple não é a mesma arte da capa da Qobuz (hash perceptual + cor; precisa do Pillow, sem ele a imagem não veta nem prova). Quando a duração ou a capa da Qobuz são conhecidas, o candidato final precisa de ao menos uma prova positiva (duração, lista de faixas ou imagem confere). Vale no download (álbum e faixa) e no `tags`. Módulo novo `qobuz_dl/apple_certeza.py`.
- **Diário de erros da capa Apple** (`apple_cover_erros.json`, na pasta de config, módulo `qobuz_dl/apple_memoria.py`): todo candidato que o texto aceitou e a prova de identidade vetou é anotado com o motivo, o pedido, o que a Apple devolveu, quantas vezes e quando. A próxima busca do mesmo pedido **pula** o candidato sem refazer a conta nem baixar a imagem de novo. Vale por 365 dias e só para a versão atual das regras. Apague a entrada (ou o arquivo) para tentar de novo. `QOBUZ_DL_APPLE_COVER_ERROS=off` desliga o diário; `QOBUZ_DL_APPLE_COVER_ERROS=/caminho/arquivo.json` troca o local.
- `QOBUZ_DL_APPLE_COVER_MATCH=normal` volta ao comportamento antigo (só texto, sem prova de identidade, sem diário) caso a regra nova recuse capas demais para você.
- **`duplicates --por-isrc`:** além do MD5 do áudio e do ID, junta arquivos com o **mesmo ISRC** (a mesma gravação em lançamentos diferentes: álbum, single, coletânea), que o MD5 não pegava porque cada masterização tem áudio diferente. Um arquivo fica em um grupo só (grupos que dividem arquivo são unidos). ISRC ausente ou inválido nunca agrupa. Continua sem apagar: `--mover` leva as sobras para `_duplicatas` e `--desfazer` devolve.
- **`duplicates --versoes`:** só informa a mesma música em gravações diferentes (mesmo artista e título-base, ISRC diferente), com os qualificadores achados no título (remaster, ao vivo, deluxe, acústica, remix...), ISRC e duração de cada uma. **Nunca move nada.** Novo módulo `qobuz_dl/identidade.py` (níveis de certeza) e testes em `test_identidade.py` e `test_duplicates_por_isrc.py`.
- **Tag `RELEASETYPE`** (`album`, `single`, `ep`, `compilation` ou `live`, como o MusicBrainz) gravada em FLAC e MP3 (quadro `TXXX:RELEASETYPE`). Usa a mesma classificação do `{release_type}` do nome da pasta, que olha a contagem real de faixas e não a tag da API; sem tipo reconhecido, não grava. Desligue com `--no-release-type-tag` ou `no_release_type_tag = true` no `config.ini`. O comando `tags` também a acrescenta aos arquivos antigos.
- **Flags de linha de comando para tags que só existiam no `config.ini`:** `--no-conductor-tag`, `--no-ensemble-tag`, `--no-work-tag` (música clássica) e `--no-credits-tag` (produtor, mixagem, letrista...). As opções correspondentes já funcionavam no `config.ini`; só faltava a flag.
- **`qobuz-dl lyrics --refazer-pausas`**: refaz as pausas `♪ ♪ ♪` de letras do Qobuz que já estão nos arquivos, pela regra atual. Não verifica nem regrava tudo: só olha arquivos cuja letra já tem o símbolo (os demais passam direto, sem consultar o Qobuz), gera a letra como o download geraria hoje e só regrava quando os tempos dos símbolos mudam, no mesmo tipo de letra (original ou bilíngue). Não insere letras que faltam, não troca letras de outras fontes e respeita `--dry-run`, `--undo` e `--max-workers`. Não usa `--resume`/`--incremental` e não grava progresso (para não marcar como "feitos" arquivos que o `lyrics` normal ainda precisa analisar). Novo status `ATUALIZADO -> PAUSAS` e linha no resumo. Função `pause_marks()` no `lyrics_engine`; testes em `test_lyrics_refazer_pausas.py` e `test_commands.py`; `docs/COMANDOS.md` regenerado.
- **`tests/manual/ver_pausas_qobuz.py`** (diagnóstico, só no código-fonte): para uma faixa do Qobuz, lista cada linha da letra com início e fim, classifica cada pausa (`♪` símbolo, `-` curta, `!` sem `end`, `x` abertura/fim, `?` lacuna sem marcador do Qobuz) e confere que a análise bate com `_qobuz_lines_to_lrc`. `--min SEG` testa outro mínimo só naquela execução, `--so-pausas` filtra e `--no-color` desliga a cor.

### Alterado
- **`tags` não decide mais a capa do álbum por maioria de faixas** (modo estrito, o padrão): maioria não é certeza, e a faixa que a Apple não achou herdava uma capa que ninguém confirmou para ela. Sem a busca por álbum (UPC com a lista de faixas igual), cada faixa é avaliada sozinha. O consenso continua no modo `normal`.
- **`faixas_equivalentes` exige números iguais:** `Interlude 1` e `Interlude 2` (95% de semelhança) contavam como a mesma faixa ao comparar listas de faixas de edições.
- **Dicionário de gêneros francês → inglês ampliado de 26 para 61 entradas**, com a árvore de gêneros da loja do Qobuz em francês: jazz (`Jazz vocal`, `Jazz manouche`...), clássica (`Musique symphonique`, `Musique vocale sacrée`, `Opérette`...), trilhas (`Bandes originales de films`, `Jeux vidéo`, `Séries TV`...), chanson e pop/rock francófonos, e subgêneros de música do mundo. A consulta agora passa por `metadata.translate_genre()`, que ignora caixa, acento e pontuação ("jazz Vocal", "Electronique", apóstrofo reto ou tipográfico); antes a chave tinha de ser idêntica. Gênero sem entrada continua como veio. Testes em `test_generos_traducao.py`.
- **`sync-playlist` reconhece arquivos sem tag de ID Qobuz:** antes, um arquivo na pasta sem `QOBUZTRACKID` era ignorado e a faixa, baixada de novo (ficando duplicada). Agora ele casa esses arquivos com as faixas pendentes pelo ISRC ou, na falta dele, por título **e** artista iguais (sem acento, caixa ou pontuação; entende "A, B", "A & B" e "feat."); título sozinho não basta. Um arquivo só serve para uma faixa e **arquivo sem tag continua nunca sendo excluído**. Testes em `test_sync_playlist_sem_tag.py`.
- Importação de playlist em JSON (`playlist_import._parse_json`, complexidade 34 → 7): dividida em funções por formato (`_json_para_lista`, `_item_spotify`, `_item_listenbrainz`, `_item_exportify`, `_item_lastfm`, `_item_generico`, `_listen_repetida`). Sem mudança de comportamento: a saída e os erros foram comparados com os da versão anterior em 6 mil JSONs gerados. A entrada saiu do `radon-baseline.json`.
- **O `♪ ♪ ♪` entra no início da pausa, não no meio:** o símbolo passa a ser gravado no instante em que o verso anterior termina (o `end` dele) e fica na tela durante todo o silêncio. Antes ele ficava no meio do intervalo, e a pausa de 3 s mostrava o símbolo por só ~1,5 s. Letras já gravadas são corrigidas com `lyrics --refazer-pausas` (a posição diferente conta como mudança).
- **Pausa `♪ ♪ ♪` das letras só em pausa significativa:** o silêncio mínimo (`MIN_PAUSE_DURATION_MS`, em `lyrics_engine.py`) subiu de 500 ms para 3 s. Com 500 ms o símbolo ficava ~0,25 s na tela, só piscava no player. A regra completa está no README (seção "Pausas nas letras sincronizadas").

### Corrigido
- **`duplicates` e `cleanup` sem pasta no comando não achavam a pasta padrão do `config.ini`:** eles tinham um resolvedor próprio e, no a-Shell (sem `QOBUZ_DL_IOS_HOME`), procuravam `Qobuz Downloads` na pasta atual, enquanto `tags`, `scan` e `library` mandavam o caminho relativo para `Documents`. Agora usam o mesmo resolvedor do `tags` e avisam `Nenhuma pasta informada: usando a pasta padrão do config.ini (...)` (não em `--json` nem em `--historico`). Um caminho digitado no comando continua como estava (pastas externas, como Arquivos/iCloud, não são remapeadas).
- **`sync-db`, `--find-duplicates`, `--watch` e `lyrics` sem pasta tinham a mesma falha:** os três primeiros usavam o `default_folder` cru, e o `lyrics` mantinha uma cópia própria da regra do iOS. Todos passam pelo resolvedor único (o `lyrics` agora usa o do `tags`, que tem a mesma regra) e mostram o mesmo aviso. O prefixo `\\?\` do Windows e o `~` saem do resolvedor, não de cada comando.
- Teste `tests/unit/test_guarda_pasta_padrao.py`: lê o `cli.py` (sem rodar nada) e falha se `default_folder` ou `cfg_dir` forem usados fora de um resolvedor, para um comando novo não repetir o erro.
- **`dl` com uma URL de formato desconhecido estourava com `AttributeError`:** `handle_url` só capturava `KeyError` e `IndexError`, mas `get_url_info` levanta `AttributeError` quando nada casa (outro site, página de artista da loja `/interpreter/`). Agora mostra "Invalid url" e segue. O lote por arquivo `.txt` já era protegido; a URL avulsa não. Teste novo em `test_core_despacho_de_urls.py`.
- `tests/manual/verificar_letras_qobuz.py` tinha cópia própria (e antiga) de `_qobuz_lines_to_lrc` e `_build_bilingual_lrc`; agora usa as funções do `LyricsEngine`, então mostra o mesmo LRC que o download grava.
- **`♪ ♪ ♪` aparecia no meio de um verso cantado:** quando o Qobuz não mandava o `end` da linha anterior, o código usava o `start` dela como fim, e a duração do próprio verso virava "silêncio". Agora, sem `end` válido (ausente ou não maior que o `start`), nenhum símbolo é gravado. Testes novos em `test_lyrics_engine_unit.py` (limites de 2999 e 3000 ms, `end` ausente, `end` < `start`, linha sem `end` seguida de linha com `end`).

## [2.6.9.2] - 2026-12-02

### Adicionado
- **`qobuz-dl config completar`**: acrescenta ao `config.ini` que você já tem as opções que faltam, com o mesmo valor que o programa já assumia quando a opção não existia (então nada muda no comportamento). Não altera nenhuma linha existente, preserva os comentários e não cria credenciais nem `default_folder` (nome antigo de `directory`). Não roda sozinho: só quando você pedir. `--json` lista o que foi acrescentado.
- Teste `tests/unit/test_config_padroes.py`: falha se o código passar a ler uma opção do `config.ini` que não está na tabela de padrões, para a próxima opção nova não ficar de fora do `-r`.
- **`interactive -sq` / `--skip-quality`** (ou `interactive_skip_quality = true` no `config.ini`): o modo interativo não pergunta a qualidade no fim da seleção e usa a de `-q` ou do `default_quality`. `-sd` e as duas chaves passam a constar no `config.example.ini` e em `docs/MODO_INTERATIVO.md`.
- `docs/TEMPLATES.md`: como escrever chave literal (`{{` e `}}`) nos formatos de pasta e arquivo.
- **`qobuz-dl update`** (alias `upgrade`): confere o PyPI e atualiza conforme o jeito de instalar (pip: `python -m pip install -U`; pipx: `pipx upgrade`; código-fonte, Docker e iOS/a-Shell só mostram o comando certo, porque o iOS não deixa abrir processo). Pergunta antes de rodar; `-y` roda direto; `--check` só confere e sai com código **10** quando há versão nova; `--json` nunca roda o pip. A checagem de versão em segundo plano continua só avisando.
- **`--limit-rate TAXA`** nos comandos que baixam: limita a velocidade **total** (soma de todos os downloads em andamento), no formato do curl (`500k`, `2M`; mínimo 1 KiB/s; `0` desliga). Também vale `limit_rate` no `config.ini` e `QOBUZ_DL_LIMIT_RATE`; a flag vence a variável, que vence o arquivo. Módulo novo `qobuz_dl/rede.py`.
- **`--proxy URL`** (global): `http`, `https`, `socks5` e `socks5h` (SOCKS pede `pip install "httpx[socks]"`). Sem esquema, vale `http://`. Também por `QOBUZ_DL_PROXY`; as variáveis `HTTP_PROXY`/`HTTPS_PROXY`/`ALL_PROXY` do sistema continuam valendo. Senhas no endereço são escondidas nas mensagens.
- **Perfis de conta** (`--perfil NOME`, `--profile`, ou `QOBUZ_DL_PROFILE`): cada perfil tem a própria pasta (`qobuz-dl/perfis/NOME/`) com `config.ini`, bancos, fila do Atalho e token no keyring (`qobuz-dl:NOME`). Sem perfil, tudo fica onde sempre ficou. Nome de 1 a 32 letras, números, `.`, `_` ou `-`; nome inválido encerra com mensagem (não cai no perfil padrão). `config perfis` lista os perfis e `config show` mostra o ativo. Módulo novo `qobuz_dl/perfil.py`.
- **`qobuz-dl completion bash|zsh|fish`**: imprime o script de autocompletar (comandos, opções e valores fechados), gerado do parser real, então comando e flag novos aparecem sozinhos. Vale também para `qdl`. Ex.: `eval "$(qobuz-dl completion bash)"`.
- **`import-playlist` por link do ListenBrainz e do Deezer** (playlists públicas, sem token) e leitura de JSPF e de `listens` do ListenBrainz em arquivo. Spotify, Apple Music, YouTube e Tidal continuam pedindo a exportação para CSV/JSON (a mensagem explica como).
- **README dividido:** o `README.md` ficou como visão geral e a documentação longa foi para `docs/` (`FUNCIONALIDADES.md`, `MODO_INTERATIVO.md`, `BIBLIOTECA.md`, `IOS_ATALHO.md`, `DESENVOLVIMENTO.md`); novo `README.en.md` com o resumo em inglês.
- `tools/empacotar.py`: gera o zip do projeto sem `.git`, caches, `.coverage` e `travamento.txt`.
- Testes: `test_rede`, `test_perfil`, `test_completion`, `test_update_cmd`, `test_platform_fetcher`, `test_playlist_import_listenbrainz`, `test_empacotar` e `test_apple_cover_direto` (primeiro teste que importa `apple_cover.py` direto e confere que `utils` reexporta os mesmos objetos). `docs/COMANDOS.md` regenerado.

### Corrigido
- **`qobuz-dl -r` / `config reset` não gravava as opções novas no `config.ini`**: o assistente usava uma lista escrita à mão (62 opções) e o programa já lia 87. Faltavam 24 (`musicbrainz`, `verify_after_download`, `pipeline`, `adaptive_workers`, `segment_workers`, `lyrics_word_sync`, `only_synced_lyrics`, `no_conductor_tag`, `no_work_tag`, `playlist_dedupe`, `playlist_as_albums`, `write_sentinel`, `check_storage`, `interactive_sort_date`, `interactive_skip_quality`, `limit_rate`, `since_date`, `before_date`, `various_artists_aliases`, entre outras). Agora existe uma tabela única de padrões (`qobuz_dl/config_padroes.py`) e o assistente grava **todas** as opções, inclusive as desligadas (`false`).
- `tools/empacotar.py` não tenta mais abrir o `git` quando ele não está no PATH (a-Shell): o teste imprimia "git: command not found". Sem git, o zip é montado varrendo a pasta, como antes.
- **Faixa completa pulada como "Apenas amostra/demo":** o downloader considerava demo qualquer resposta de `get_track_url` que tivesse a chave `sample`, mesmo com `"sample": false`. Agora vale o valor (`download_utils.resposta_e_amostra`): só `sample` verdadeiro, ou resposta vazia, é demo. Ideia vinda do commit 2.5.6 do fork Sei969/qobuz-dl.
- **`pip install -r requirements-dev.txt` falhava no a-Shell por causa do `hypothesis`** (o pip tenta compilar com maturin). Ele saiu do extra `dev` e foi para o novo extra `propriedades` (também incluído no `dev-full` e no `tests.yml`); sem ele, os testes de propriedade rodam com gerador fixo, como já faziam. Em PC: `pip install -e ".[dev,propriedades]"`.
- **`import-playlist URL` dava `ImportError`:** o `core.py` importava `qobuz_dl/platform_fetcher.py`, que não existia no repositório (só os testes o simulavam). O módulo foi criado (ListenBrainz e Deezer).
- `tools/radon_baseline.py` passa no `ruff`; o texto de cobertura do CHANGELOG e do `todo.md` agora diz o que é verdade: **piso** de 60% (`pyproject.toml` e `tests.yml`) e **meta** de 75% (`codecov.yml`).

## [2.6.9.1] - 2026-11-26

### Corrigido
- **Teste intermitente no CI (py3.14):** `test_batimento_renova_o_titulo_com_os_segundos` falhava quando o `T0` do runner (uptime) caía logo abaixo de uma potência de 2: lá `(T0 + 6) - T0` dá `5,999…` e o título saía `4 s` em vez de `6 s`. O mesmo vício derrubou `test_titulo_traz_a_fase_e_os_segundos` (fronteira exata `T0 + 2.0`, `T0` = 63,64 no py3.13). Os dois testes agora fixam o `T0` (um perto de uma potência de 2, outro redondo) e o primeiro usa meio segundo de folga. Só os testes mudaram; `_partida.py` está certo (tempo real não depende de aritmética exata).

## [2.6.8.5] - 2026-11-26

> Reúne tudo o que entrou desde a **2.6.8**, inclusive as tags 2.6.8.1 a 2.6.8.4, que nunca ganharam seção própria.

### Adicionado
- **Histórico de faixas** (`qobuz_dl/historico.py`): cada download concluído de verdade vira uma linha na tabela `track_history` do mesmo banco dos downloads (ID, ISRC, título, artista, formato, qualidade, pasta e data). A tabela é criada sozinha no primeiro download; faixa reaproveitada do disco ou pulada não entra. Qualquer erro de banco é ignorado: nunca interrompe um download.
- **`duplicates --historico`** lista as faixas baixadas mais de uma vez (mais vezes primeiro) e quantos ISRC aparecem com mais de um ID do Qobuz; `--json` também. Não olha a pasta da biblioteca e não combina com `--mover`/`--desfazer`.
- **Aviso "Mesma gravação, outro ID"**: ao baixar uma faixa avulsa ou de playlist cujo ISRC já foi baixado com outro ID (edição deluxe, relançamento, remaster), o download mostra o ISRC, quando e em que qualidade foi a anterior. É só informativo: o download segue. Álbuns registram o histórico, mas não mostram esse aviso (evita ruído quando se baixa a edição deluxe).
- Testes: `test_historico.py` (tabela, ISRC, ordenação, ligação com o downloader) e casos novos em `test_duplicates_cmd.py`, `test_cli_comandos_novos.py`, `test_indice_biblioteca.py` e `test_faixa_existente.py`.
- **Modo Atalho do iOS** (`--atalho` ou `QOBUZ_DL_ATALHO=1`): feito para a ação "Execute Long Command" do a-Shell. Assina os eventos de `events.py` e atualiza o banner do iOS pelo comando `progress`, no máximo 2 vezes por segundo e só pela thread do laço de eventos. O título (cabem ~30 caracteres) gira a cada 3 s entre andamento, etapa atual e nome do item; uma falha fica parada ~8 s. A barra soma o total de todos os links e só avança. O terminal fica mudo e sem cores (avisos e erros saem) e o fim traz um resumo em texto puro: status e totais na primeira linha, depois um bloco por tipo, com o tipo entre colchetes (`[ ÁLBUM ]`, `[ PLAYLIST ]`, `[ FAIXAS AVULSAS ]`). `--atalho-json` acrescenta uma linha JSON. Com links só de faixa, o total é o número de links. Se `progress` não existir, o banner se desliga sozinho. Módulo novo `qobuz_dl/atalho.py`; `ui.estado.espelho` repassa cada mensagem do terminal. Teste sem baixar nada: `python3 -m qobuz_dl.atalho`.
- **Modo Atalho avisa o iOS desde a partida** (`qobuz_dl/_partida.py`): o Long Command é cancelado (`timeout`) se ficar muito tempo sem progresso, e o programa só avisava depois do login. Agora o primeiro `progress` sai na importação do pacote (com `--atalho` na linha de comando) e o título troca por fase, com os segundos corridos de 2 em 2: `Qobuz · carregando`, `entrando na conta`, `lendo o link`; o modo completo continua a contagem até o primeiro lançamento. Tudo pela thread principal, sem threads novas.
- **Fila de links do modo Atalho** (`qobuz_dl/fila.py`): o iOS só roda um Long Command por vez; um Atalho rápido grava o link na fila (`python3 -m qobuz_dl.fila adicionar LINK`) e o `dl --atalho @fila` em andamento o encontra sozinho. Um arquivo por link em `fila/` (criação e renomeação atômicas, sem trava), marca de "está rodando" renovada a cada 5 s, links repetidos ou inválidos recusados, link que falha vai para `.falhou` e volta com `repetir`, link interrompido no meio volta à fila. O banner ganha a tela `Fila: N esperando · link i/n`; o resumo traz `Fila: N links · M não baixou` e a lista dos links que falharam. Comandos `adicionar`, `listar`, `repetir` e `limpar`.
- **Playlist anunciada antes de baixar:** o evento `lancamento_iniciado` da playlist (pasta única) agora sai antes da 1ª faixa, já com o total de faixas, em vez de nascer com `faixas=1` depois da primeira.
- **Eventos em JSON** (`--events ARQUIVO`, `-` = stderr, ou `events_file` no `config.ini`): uma linha por evento (`sessao_iniciada`, `lancamento_iniciado`, `faixa`, `lancamento_concluido`, `sessao_concluida`), com `v`, `ts` e campos estáveis. Complementa o `--progress-json` (que segue igual, no stdout e só por faixa). Módulo novo `qobuz_dl/events.py`; os eventos saem do funil do `postprocess.py`. Formato em `docs/EVENTOS_E_HOOKS.md`.
- **Hooks pós-download** (`qobuz_dl/hooks.py`): `--on-complete`, `--on-error` e `--on-finish` (comando no shell, com os dados em variáveis `QOBUZ_DL_*` e o JSON no stdin, nunca colados no texto do comando), `--webhook` (POST em JSON, com assinatura HMAC opcional), `--ntfy` (tópico ou servidor próprio) e `--rescan` (Navidrome/Subsonic, Plex, Jellyfin; roda uma vez no fim e só se baixou faixa nova). Tudo desligado por padrão; configuração por flag, variável `QOBUZ_DL_<CHAVE>` ou `config.ini`. As chaves de credencial (`ntfy`, `ntfy_token`, `webhook_url`, `webhook_secret`, `subsonic_password`, `plex_token`, `jellyfin_api_key`) aparecem como `<redacted>` no `config show` e não passam por `config set`. As chamadas aos servidores de música seguem a documentação de cada um, mas não foram testadas contra servidores reais.
- Documentos: `docs/TEMPLATES.md` (variáveis de `folder_format` e `track_format`, que são conjuntos diferentes), `docs/EVENTOS_E_HOOKS.md` e `docs/config.example.ini` (modelo comentado do `config.ini`).
- Testes: `test_events.py` e `test_hooks.py` (sem rede: cliente HTTP falso).
- Modo interativo no celular: layout **compacto** (uma linha por item e painel de detalhes de 3 linhas no rodapé; cabem cerca de o dobro de resultados por tela que nos cartões). Nova opção `interactive_layout` no `config.ini` (`auto`, `cartao`, `compacto`, `tabela`; `qobuz-dl config set interactive_layout …` valida o valor). Com `auto`, tabela se couber, compacto até 72 colunas, cartão acima.
- `.github/workflows/qualidade.yml`: `vulture` (código sem uso) em todo push/PR e toda segunda; não bloqueia o merge, o resultado vai para o resumo do job e para o artefato `vulture-report`.
- `ui.wrap_ansi_line`, `ui.emit_wrapped` e `ui.resumo_linhas`: quebra de linhas coloridas pela largura da tela (recuo do `•`/`[x]` mantido; palavra maior que a linha, como um caminho, vai inteira para uma linha própria em vez de ser partida) e linhas de resumo que empilham a explicação em tela estreita.
- Testes: `test_largura_40_colunas.py`, `test_core_tui_40_colunas.py` (prompt_toolkit real), `test_senha_e_token.py`, `test_guarda_excecoes.py`.

### Alterado
- **A indexação da biblioteca acontece na partida, logo abaixo de `Logado` e `Qualidade máxima`** (`faixa_existente.preparar_indice`, chamada em `cli.py` só nos comandos que baixam), e não mais no meio dos downloads. Regra: o que é da biblioteca inteira aparece no topo; o que é de uma faixa aparece junto dela (o aviso de ISRC repetido continua antes da faixa). O índice vale para a execução toda, sem indexar de novo.
- **Indexação da biblioteca com progresso:** na primeira vez, a linha `Indexando a biblioteca` mostra barra, `feitos/total`, percentual e o tempo que falta, e o fim informa quantos arquivos e quanto tempo levou. A leitura das tags agora dá sinal de vida ao vigia do modo Atalho (antes, uma biblioteca muito grande ficava em silêncio e podia ser derrubada pelo limite de inatividade).
- `duplicates` ganhou a opção `--historico` (veja acima); `docs/COMANDOS.md` regenerado.
- **Fila de links com nome e artista:** `python3 -m qobuz_dl.fila adicionar` e `listar` passam a mostrar `[ ÁLBUM ] Artista — Título` (antes, `Álbum 0886446218915`). O nome vem da API pública do Qobuz com o `app_id` do config (com o token da conta do config, que o Qobuz pode exigir; recusado, tenta sem ele; 4 s por link, 8 s no total do `listar`; se falhar, a última linha mostra o motivo: `Sem o nome: HTTP 400: …`), é guardado em `nomes.json` na pasta da fila e, sem rede, cai no id. `QOBUZ_DL_FILA_REDE=0` desliga a consulta (a suíte de testes a mantém desligada). O README explica como mostrar a confirmação do `adicionar` no Atalho (**Resultado do Se**).
- **Modo Atalho organizado por tipo:** o resumo final e o banner do iOS passam a mostrar o tipo entre colchetes e em maiúsculas (`[ ÁLBUM ]`, `[ PLAYLIST ]`, `[ FAIXA ]`, `[ FAIXAS AVULSAS ]`, `[ LINKS QUE FALHARAM ]`). As marcas `[ok]`/`[!]` viraram `✓`/`⚠` (não se confundem com os colchetes do tipo) e os detalhes ficam alinhados sob o nome. O banner passa de `Álbum 1/3 · faixa 2/12` para `[ ÁLBUM ] 1/3 · faixa 2/12` (cabe nos ~32 caracteres). Uma única faixa avulsa usa `[ FAIXA ]` no singular.
- Cobertura: a **meta** do projeto no `codecov.yml` é 75% (medido 79,42% no a-Shell); o **piso** que derruba o CI continua em 60% (`pyproject.toml` e `tests.yml`), de propósito, até o CI mostrar o número real.
- Modo interativo: o padrão (`auto`) é a tabela quando ela cabe e o cartão nas demais larguras, inclusive no celular; o layout compacto continua disponível com `qobuz-dl config set interactive_layout compacto`.
- Tipos: `ui.py` (106 funções), `core.py` (59), `downloader.py` (58), `metadata.py` (47), `inspector.py` (43), `cli.py` (37), `artist_checklist.py` (38), `lyrics_engine.py` (31), `commands.py` (31), `utils.py` (24), `playlist_links.py` (23) e `retro_tagger.py` (21) 100% anotados e na lista estrita do mypy. Em `QobuzDL`, `quality` aceita `int | str` (a CLI passa o valor do config como texto) e `search_by_type` aceita `query=None` (favoritos).
- Tipos: `duplicates_cmd`, `config_cmd`, `retry_missing` e `report_viewer` anotados; esses e `library_cleanup`, `library_organizer` e `quality_audit` entram na lista estrita do mypy (`disallow_untyped_defs`).
- Relatórios do `tags` e do `lyrics` passam a caber em terminais de 40 colunas (a-Shell no iPhone). O piso de `ui.report_width()` caiu de 60 para 32, como o dos painéis.
- Resumo do `tags`: a coluna dos rótulos passou de 26 para 28 caracteres ("Capas Apple não encontradas", com 27, deslocava o `:`).

### Corrigido
- **Faixa que está na biblioteca mas não no banco é reconhecida sozinha** (não precisa mais de `--sync-db` para evitar download repetido). Novo índice persistente e incremental da biblioteca (`track_index.db`, ao lado do banco; só cache): a primeira execução lê as tags e avisa, depois só os arquivos novos ou alterados. A faixa achada é registrada no banco com a qualidade medida no arquivo; se está abaixo do nível pedido, o programa pergunta ao Qobuz o máximo da faixa (24-bit/192 kHz pedido, mas a faixa só existe em 24-bit/96 kHz ou CD) e mantém o arquivo se ele já é o melhor que existe. O reaproveitamento do álbum usa o mesmo índice. Módulos `indice_biblioteca.py` e `faixa_existente.py`. As linhas "Indexando a biblioteca" e "Biblioteca indexada" seguem o padrão da tela (`[*]` na etapa, `[+]` no fim, detalhe em cinza), não texto cru.
- **Álbum de resolução mista usa a faixa de maior qualidade para o formato** (`downloader._faixa_de_maior_qualidade`, usada por `_get_format`): antes a qualidade do álbum saía da faixa 1, então numa Deluxe com a faixa 1 só em CD a pasta e o relatório saíam com a resolução errada, a estimativa do `--check-storage` ficava baixa e, com `downgrade_quality` desligado, o álbum podia ser pulado por "não atende ao requisito de qualidade". Agora vale a faixa que toca e tem maior resolução máxima (bits, depois taxa; empate fica com a primeira). Só usa metadados que o álbum já traz (sem chamada extra). Ideia vista no commit 55e6dc6 do fork Sei969/qobuz-dl; implementação própria. Teste novo: `test_faixa_de_maior_qualidade.py`.
- Aviso do download direto que falhou: em vez de `Bloqueio Akamai detectado (ou falha de rede: <erro das 5 tentativas inteiro>)`, mostra `Download direto falhou (RemoteProtocolError: Server disconnected ...). Tentando o modo segmentado...`. O texto antigo afirmava Akamai sem saber (conexão derrubada também acontece por rede instável) e repetia o erro todo, estourando a tela do celular. Nada mudou no comportamento: o modo segmentado continua sendo o fallback.
- **Faixa já baixada não é baixada de novo** (faixa avulsa e playlist): agora a checagem é pelo **ID do Qobuz**, em qualquer qualidade igual ou maior que a pedida (antes só valia a mesma qualidade; uma faixa em 24-bit/192 kHz era baixada de novo num pedido em CD). Conferências: registro no banco, tag `QDL_TRACK_ID`/`QOBUZTRACKID` (tag de outra faixa recusa a cópia), qualidade real do arquivo x a que o Qobuz entregou na época, e arquivo movido/renomeado (a biblioteca é varrida uma vez, achando-se a tag, e o caminho do banco é corrigido em vez de o registro ser apagado). `--no-db` continua forçando um novo download. Módulo novo `qobuz_dl/faixa_existente.py` (`core._row` tipado como `Any` para o mypy não acusar `redundant-expr`).
- **Álbum: cópia melhor que a pedida é mantida.** O reaproveitamento de faixa já baixada em outra pasta (`reuso.py`) agora aceita arquivo de qualidade igual ou **maior** que a que o Qobuz entrega (antes exigia igual e baixava de novo uma versão pior) e acha o arquivo movido/renomeado pela tag com o ID. Pedido em MP3 com cópia FLAC continua baixando (a extensão do destino já é `.mp3`).
- As faixas de um álbum passam a ser registradas no banco mesmo com `playlist_dedupe = false` (a opção só controla a limpeza das playlists).
- Aviso `Registro obsoleto removido` ficou curto: mostra só o nome do arquivo (cortado em 36 caracteres) em vez do caminho completo, que estourava a tela do celular. Teste novo: `test_db_aviso_registro_obsoleto.py`.
- **Registro obsoleto sem barulho nem perda:** o aviso só sai para **faixa** (e antes disso o programa já tentou achar o arquivo movido pela tag, corrigindo o caminho em silêncio). Registro de **álbum** cuja pasta sumiu é limpo em silêncio (nível debug), porque o álbum é conferido faixa por faixa. A consulta do reaproveitamento (`reuso._candidatas`) passou a ser só leitura: ignora registro de arquivo sumido, sem apagar e sem avisar.
- `reuso._info_do_arquivo`: o mypy acusava `"None" has no attribute "sample_rate"/"length"/"bitrate"` no ramo MP3 (depende da versão dos stubs do mutagen); `info` agora é `Any` com guarda para `None`.
- **Integridade e idempotência de downloads:** álbuns já registrados não são mais pulados só porque a pasta existe; o downloader reavalia as faixas individualmente e recupera as ausentes. Registros sem caminho, com pasta/arquivo removido ou arquivo vazio deixam de bloquear downloads. Registros repetidos por ID/qualidade atualizam o caminho e os metadados mais recentes.
- **Identidade por ID Qobuz:** quando todos os nomes candidatos estão ocupados por arquivos de outra faixa ou sem ID legível, o resolvedor gera um nome alternativo reservado, em vez de devolver falsamente um arquivo existente. Isso evita pular/sobrescrever uma faixa diferente.
- **Índice das faixas de álbuns:** ao concluir ou reparar um álbum, referências de faixas com caminhos obsoletos são atualizadas; caminhos válidos continuam disponíveis para a etapa que compara cópias e preserva a melhor qualidade.
- **Tipagem de áudio:** `reuso.py` agora trata `MP3.info`/`FLAC.info` ausente como arquivo não inspecionável, evitando acessar atributos de `None`.
- Testes de regressão para caminho obsoleto, arquivo vazio, conflito de nomes, recuperação de álbuns e metadados de áudio ausentes.
- **Reaproveitar faixa existente só depois de conferir**: antes de copiar uma faixa já baixada em outra pasta, o álbum confirma com o Qobuz o ID, a duração, o formato, o bit depth e a taxa de amostragem reais do arquivo e verifica a integridade (decodificação completa). Qualquer divergência baixa normalmente e mostra o motivo; uma cópia gravada em outra qualidade pedida também serve se a qualidade real for a que o Qobuz entrega.
- **Aviso do álbum mostra de onde veio cada faixa reaproveitada**: a linha "Reaproveitando" informa a pasta de origem e, no fim, a lista do que saiu de onde (e das cópias mantidas por qualidade maior).
- **Álbum vence faixas duplicadas, de onde vierem** (`playlist_links.py`): a limpeza do fim do álbum agora também remove a cópia que estava avulsa em outra pasta da biblioteca (antes só as de `Playlist/`, e só se essa pasta existisse). Só apaga se a tag confirmar o ID e o álbum tiver qualidade igual ou melhor; playlists continuam apontando para o arquivo do álbum. `playlist_dedupe = false` desliga.
- **Album nao baixa de novo faixas que ja existem em outra pasta** (`qobuz_dl/reuso.py`): se a faixa ja foi baixada por uma playlist (mesmo ID e mesma qualidade no banco local), o album copia o arquivo em vez de baixar outra vez e segue o fluxo normal (tags do album, letras, nome final; a copia da playlist continua sendo absorvida no fim). Se algo nao bater (arquivo sumiu, ID da tag diferente, formato incompativel), baixa normalmente; `--no-db` tambem baixa.
- **Modo Atalho: download grande ou longo ainda podia dar timeout.** (1) O anel do iOS ficava parado em 99/100 enquanto tags, capa e letras rodavam depois dos bytes, e, depois de uma parada de rede, as batidas deixavam o anel à frente do progresso real e ele congelava por minutos com o download andando. Agora cada faixa vale 1000 unidades (bytes em 0–85 %, 15 % de reserva para o pós-processamento), a batida de 8 s sempre anda, o total cresce se a reserva acabar, e o anel nunca volta atrás e fecha cheio no fim. (2) Downloads fatiados (hi-res): leitura de cada trecho de 15 s para 60 s e 5 para 8 tentativas antes de a faixa falhar. (3) O vigia só cancela depois de 7 min sem sinal de vida (antes 3 min); `QOBUZ_DL_ATALHO_LIMITE_S` continua ajustando.
- **Modo Atalho no iPad: só aparecia o anel.** O iOS não mostra o título do `progress` no iPad, então o texto agora também vai para o `listar` (`Agora: Artista — Título` e a etapa, ao vivo, inclusive em download direto sem fila) e há o novo `python3 -m qobuz_dl.fila nome LINK`, para o Atalho mostrar uma notificação com o nome antes de baixar. O andamento é gravado em `andamento.json` na pasta da fila (no máx. 1x a cada 2 s), considerado parado após 30 s e apagado ao terminar (ou pelo vigia, se o processo for encerrado à força).
- **Modo Atalho: Long Command travado ficava rodando em segundo plano.** Novo `vigia.py`: sem sinal de vida (bytes, eventos ou linhas de progresso) por 3 min, cancela o download e o resumo avisa `⚠ Travou: …`; 20 s depois, se o processo seguir vivo, encerra à força e solta a marca da fila (o link volta para a fila). Ao fim da sessão, uma rede de segurança de 15 s encerra o processo se o Python não sair sozinho (antes, uma thread presa deixava o a-Shell rodando e a fila “em andamento”). `QOBUZ_DL_ATALHO_LIMITE_S` ajusta (0 desliga).
- **Suíte:** `test_estado_ui` passa a conhecer o campo `espelho` do estado da UI (usado pelo modo Atalho) e os `except ... pass` do `fila.py` agora dizem o motivo do silêncio (regra de `test_excecoes_silenciosas`).
- **Modo Atalho (link compartilhado):** o banner do iOS ficava só em `Qobuz · carregando` e não mostrava a partida e a conexão. (1) O batimento com os segundos agora nasce no início do `async_main` (`cli._partida_antecipada`), e não depois de ler o config; vale também com `QOBUZ_DL_ATALHO=1` sem `--atalho`. (2) Um `progress` que falha de passagem não desliga mais o banner: `_partida` e `atalho` só desistem se nenhum `progress` chegou a funcionar, e repetem o envio no tique seguinte. (2b) Gravação de tela no iPad: o banner só mostra o botão de parar e o anel de progresso (sem o título) e o anel ficava vazio durante a partida; agora cada etapa avança o anel (`progress 1/6` … `5/6`) no lugar da barra indeterminada. (3) Na fila de links, antes do primeiro lançamento o título alterna entre `Fila · link N/M` e `Qobuz · lendo o link · N s` (antes ficava parado na fila).
- `config.ini`: o campo `password` deixou de receber o token. Um token guardado nele por versões antigas (valor com mais de 60 caracteres) é migrado para o keyring ou para `auth_token` e o campo é esvaziado; uma senha curta continua sendo senha e não é mais confundida com token em `_load_token_from_all_locations`.

## [2.6.8] - 2026-11-05

### Adicionado
- `requirements-dev.txt`: `pip install -r requirements-dev.txt` instala o projeto editável já
  com o extra `dev` (tudo o que o `pytest` precisa), num comando só.
- `config` avisa quando o `config.ini` não existe ou está vazio (antes mostrava uma lista
  vazia sem explicar); o JSON ganha `"estado"` (`ok`, `ausente` ou `vazio`) e o comando sai
  com 1 nesses casos. `get`/`set` não criam arquivo.
- Comandos que não precisam de login (`stats`, `library`, `doctor`, `config`, `duplicates`,
  `cleanup`, `inspect`) e a ajuda (`-h`) não abrem mais o assistente de primeira execução
  quando falta o `config.ini`; `doctor` avisa que o arquivo não existe. O assistente segue
  para `dl`, `interactive` etc., `-r` e `config reset`.
- `--json` em `library` (status, missing, list, history, reconcile) e em `stats`. Com
  `--json` as mensagens de progresso ficam em silêncio e o terminal recebe o JSON, em
  `doctor`, `library`, `stats`, `config` e `duplicates` (avisos e erros continuam aparecendo). `reset-stuck` e `unmark` recusam o `--json` (alteram o catálogo).
- `doctor --fix`: corrige só o seguro (chmod 600 no `config.ini` e criar a pasta de
  downloads que falta); nunca apaga nem reescreve nada. Com `--json` devolve
  `{"correcoes": [...], "verificacoes": [...]}`.
- `docs/COMANDOS.md`: referência de todos os comandos, apelidos, opções, padrões e códigos
  de saída, gerada do parser por `tools/gerar_referencia.py`; um teste falha se ficar
  desatualizada. Códigos de saída documentados: 0 deu certo, 1 falhou (no todo ou em
  parte), 2 uso errado.
- Comando `config`: `show` (padrão, com credenciais ocultas), `path`, `get CHAVE`,
  `set CHAVE VALOR` e `reset`. O `set` altera só a linha da opção (comentários e ordem
  ficam), confere o tipo (true/false, número), recusa credenciais (use `auth -l`) e grava
  com permissão 0600; `--nova` cria uma opção que não existe. `config reset` pergunta
  antes de sobrescrever (`-y` pula). Alias: `cfg`.
- Comando `duplicates [PASTA]`: lista faixas repetidas e qual cópia ficaria (FLAC antes de
  outros formatos, depois o maior arquivo). `--mover` leva as sobras para `_duplicatas/`
  sem apagar, com diário; `--desfazer` devolve. Alias: `dups`.
- Comando `cleanup [PASTA]`: simula por padrão; `--apagar` remove temporários de download
  abandonados (`--idade HORAS`, padrão 24) e pastas vazias. Alias: `clean`.
- Subcomandos `sync-db [PASTA]` e `watch [PASTA]`, equivalentes às flags `--sync-db` e
  `--watch`. As flags antigas (`-r`, `-sc`, `--sync-db`, `--watch`, `--find-duplicates`)
  continuam funcionando.
- Pipeline de download: com `--max-workers` maior que 1, a vaga de rede é liberada assim
  que o arquivo baixa, e tags, capa, letras e verificação seguem em paralelo com os
  próximos downloads (`pipeline.py`). O teto de downloads simultâneos continua sendo o
  `--max-workers`. `--no-pipeline` (ou `pipeline = false` no `config.ini`) desliga.
- `--adaptive-workers` (ou `adaptive_workers = true` no `config.ini`): corta os downloads
  simultâneos pela metade quando há falha de rede ou bloqueio e sobe 1 a cada 4 downloads
  bons, sem passar do `--max-workers`.
- Favoritos: nova opção "Minhas playlists (criadas)", separada das playlists favoritadas
  (que seguem em "Playlists"). A separação usa o dono da playlist e a lista é paginada
  até o fim.
- `Client.get_artist_tracks`: faixas do artista (`extra=tracks`), em vez das páginas de
  álbuns.
- `--continuous-track-numbers` (`dl` e `tags`) e `continuous_track_numbers` no
  `config.ini`: em álbuns com vários discos, grava `TRACKNUMBER`/`TRCK` seguidos de 1 a N
  (ex.: 1 a 11) e `TRACKTOTAL` = N, para o player mostrar a numeração contínua.
  `DISCNUMBER`, `DISCTOTAL` e `TPOS` continuam gravados, então o player ainda divide por
  disco. Vale para álbum, faixa avulsa, playlist e `tags` (faixa avulsa e playlist
  consultam o álbum uma vez; se a consulta falhar, a faixa fica com a numeração por
  disco). Sem a flag nada muda: o padrão segue com a numeração por disco, e as pastas
  `CD 01`/`CD 02` e o nome dos arquivos são sempre por disco.
- Aviso de versão nova na tela inicial: uma linha discreta (`▲ Atualização disponível:
  v2.6.6 → v2.7.0 · pip install -U qobuz-dl-ultra`) que aparece em toda abertura até a
  pessoa atualizar. Compara a versão instalada com a última do **PyPI**, sempre ao vivo e
  sem cache (`update_check.py`); `QOBUZ_DL_NO_UPDATE_CHECK=1` desliga a checagem.
- `qobuz_notes_sync`: `--nota ARQUIVO` usa a Nota do iOS como fonte da verdade
  (só entram os artistas cujo `[QOBUZ_ID:...]` ainda não está nela);
  `--imprimir linhas` devolve só as linhas a acrescentar; grava
  `ultimo-resumo.txt`; acha o JSON mesmo com banners de login na saída.
- Metadados: aliases de coletânea (`various_artists_aliases`) e `TRACKTOTAL` por disco.
- Testes em ordem aleatória (`pytest-randomly` no extra `dev`). O CI fixa a semente
  (`--randomly-seed`) e a grava no log; para reproduzir use `pytest --randomly-seed=N`.
- `tests/unit/test_excecoes_silenciosas.py`: falha se um `except` que só faz
  `pass`/`continue` não tiver um comentário com o motivo.
- Workflow `mypy-baseline.yml` para gerar o `mypy-baseline.txt` uma única vez.
- Comando `retry [PASTA]`: repete as faixas puladas (indisponíveis ou erro de API) e as que
  falharam em álbuns já baixados. A lista vem do `.report.json` de cada álbum; as faixas
  voltam para a mesma pasta (mesmo que o `folder_format` tenha mudado) e o que já estava
  baixado não é tocado. Os `.missing.txt` das que baixaram são apagados. Pastas sem
  `.report.json` ficam de fora.
- `inspect PASTA --auditar` (implica `--resumo`, só leitura): confere se o nome da pasta
  (`[FLAC 24]`) e o comentário de cada arquivo batem com o áudio real e sugere o `tags` para
  corrigir os comentários. Com `--json`, a auditoria vai no campo `auditoria`.
- Resumo de álbum mostra `Tamanho baixado` e `Velocidade média` (a velocidade é a média do
  álbum inteiro, incluindo tags e capa).

### Alterado
- Interno: o estado do terminal (`quiet`, `verbose`, cor, unicode, modo de UI e duas marcas
  de linha) saiu de 7 variáveis globais do `ui.py` e foi para `ui.estado`. Sem mudança no
  comportamento. Testes passam a usar `ui.estado` ou `ui.estado_temporario(...)`.
- Resumo de fim de download (álbum, playlist, playlist importada e lote de faixas) ganhou a
  linha `Tempo total` e fica em uma única caixa; `Já existentes` aparece só quando há
  arquivos já baixados.
- Cabeçalhos de `PLAYLIST`, `PLAYLIST IMPORTADA` e `LOTE DE FAIXAS` não mostram a linha
  `QUALIDADE` (continua em `ÁLBUM` e `FAIXA`).
- Nome de pasta padrão usa `{quality_tag}`: `[FLAC 24]` para FLAC e só `[MP3]` para MP3
  (o Qobuz informa 16 bits para MP3 e `[MP3 16]` enganava).
- Comentário técnico (COMMENT) grava a qualidade real do arquivo (bits e taxa no FLAC,
  kbps no MP3) e, quando ela difere do máximo do catálogo, uma linha `Máx. no Qobuz`.
  Os links do álbum e da faixa saem e entra `Trk ID`.
- COMMENT do MP3 passa a ter uma linha por item, como no FLAC. MP3 antigos, em linha única
  separada por ` | `, continuam sendo lidos e mantêm o formato ao serem atualizados.
- Listagem de playlists do usuário envia `type` e `offset` (entram antes da assinatura da
  requisição) e pagina pelas linhas brutas, sem perder itens quando o filtro de dono
  descarta alguns.
- Changelog automático com cadeia de IAs: além de Gemini e Groq, o
  `tools/gerar_changelog.py` aceita OpenRouter, Mistral, Cerebras, GitHub Models
  (`GITHUB_TOKEN`) e Ollama local. Só entram na cadeia os provedores com chave; se um
  falha (limite, fora do ar, chave inválida), o próximo assume e os lotes seguintes já
  começam nele. Novas opções: `--provedores` (ou `CHANGELOG_PROVEDORES`) para escolher e
  ordenar, e `CHANGELOG_MODELO_<NOME>` para trocar o modelo de cada um. O workflow
  `changelog.yml` passa as chaves `OPENROUTER_API_KEY`, `MISTRAL_API_KEY` e
  `CEREBRAS_API_KEY` (todas opcionais) e ganhou `models: read`. A parte "GitHub Models"
  da entrada abaixo está desatualizada: hoje a ordem padrão começa por Gemini e Groq.
- Changelog automático (`tools/gerar_changelog.py` + workflow `changelog.yml`): em vez de
  só listar os títulos dos commits, a release agora descreve o que mudou, lendo o diff de
  cada commit com o **GitHub Models** (IA gratuita do GitHub, via `GITHUB_TOKEN` com
  `models: read`), com resumo da versão e lista dos arquivos alterados. Sem token, com
  `--sem-ia` ou se a IA falhar, volta ao modo antigo pelos títulos. Novas opções:
  `--sem-ia`, `--exigir-ia`, `--modelo` (ou a variável `CHANGELOG_MODELO` do repositório)
  e `--limite-prompt`. Regerar a release ainda em rascunho agora atualiza as notas.
- `inspect` sem pasta no comando abre na `directory` do `config.ini` (se existir);
  sem ela, mantém a detecção pela pasta de música do dispositivo. Os demais comandos
  com pasta (`tags`, `lyrics`, `scan`, `library reconcile`, `--sync-db`,
  `--find-duplicates`, `--watch`, `dl`) já usavam essa pasta como padrão.
- Erros antes engolidos agora são registrados: `warning` quando o usuário precisa
  saber (token que não saiu do `config.ini` depois de migrar para o keyring;
  journal do `tags` ilegível) e `debug` com traceback nos demais casos
  (tags, capas, playlists e ffmpeg ilegíveis, WAL indisponível etc.).
  Os 38 silêncios intencionais ganharam um comentário com o motivo.
- Cobertura mínima unificada em **60%** no `pyproject.toml`, no `codecov.yml` e
  no `tests.yml` (antes: 75% nos dois primeiros e 60% no CI).

- Largura do terminal unificada: `core`, `commands`, `home_screen`, `search_prompt` e
  `retro_tagger` usam `ui.raw_width()`/`ui.width()` em vez de `shutil.get_terminal_size`
  (`ui.raw_width` ganhou o parâmetro `fallback`; a ajuda dos comandos e a tela inicial
  seguem com 100 colunas quando nada informa a largura). Os relatórios retroativos
  (`lyrics` e `tags`) usam `ui.report_width()` (60 a 120 colunas), e as quebras de linha
  rotuladas/recuadas vieram para `ui.labeled_lines` e `ui.wrap_indented`, antes
  duplicadas em `retro_tagger.py` e `retro_tags.py`.
- `tags`: o cabeçalho de cada álbum agora é a mesma caixa "ÁLBUM" do `lyrics`
  (`ui.header`, largura `ui.ALBUM_BOX_COLS`), com título, artista, tipo, faixas e como a
  capa Apple do álbum foi decidida, no lugar da linha `== Título -- Artista | ... ====`.
- `stats`: o relatório sai em painéis (`ui.header`/`ui.emit_box`: BIBLIOTECA, QUALIDADE DE
  ÁUDIO, FORMATOS, PERÍODO e TOP ARTISTAS) no lugar do banner e dos pares `rótulo: valor`;
  os rótulos ficaram curtos para caber em terminais estreitos. `ui.emit_box` e
  `ui.header` ganharam `lead=False` para encadear painéis sem duas linhas em branco.
- `inspect` (arquivo, pasta e auditoria) e `library`/`scan`/`sync-favorites` também saem em
  painéis, no lugar de `====` e `rótulo: valor`. Nova classe `ui.Painel` (kv, ok, warn,
  error, info, text, detail, rule; sai numa escrita só, largura `ui.PAINEL_COLS`) e
  `ui.summary(..., lead=False)`. As listagens `library list/missing/history` seguem com uma
  linha por álbum, para uso com `grep` e pipes.
- `ui.banner`, `ui.section` e `ui.kv` foram removidos: depois da conversão das telas em
  painéis nenhum comando os usava mais (use `ui.Painel`, `ui.header` ou `ui.summary`).
  `ui.center_cells` e `ui.is_narrow` seguem no módulo, hoje sem uso fora dos testes.
- `Download` declara `force_album_dir`, `only_track_ids` e `suppress_album_summary` (usados
  pelo `retry`), em vez de atribuí-los de fora sem declaração.

### Corrigido
- `ui.wrap_indented` e `ui.labeled_lines` (relatórios do `lyrics` e do `tags`) contavam
  caracteres, não células de terminal: com japonês, coreano ou emoji a linha passava da
  largura da tela em mais da metade dos casos. Agora medem em células (em ASCII o resultado
  é igual ao do `textwrap` anterior). Achado por testes de propriedade.
- Busca no catálogo (`search_albums`/`tracks`/`playlists`/`artists`): quando a API falhava
  (token vencido, rede fora), o erro era engolido e a busca parecia "sem resultados". O
  retorno continua `{}`, mas agora sai um aviso com o tipo e a causa do erro (o traço
  completo vai para o nível DEBUG). Os quatro métodos passaram a dividir o `Client._search`.
- Falhas ao buscar o JSON de letras do Qobuz e ao ler/gravar no keyring ficam registradas
  no nível DEBUG (antes eram silenciosas); o valor da credencial nunca vai para o log.
- `download_release`: um cancelamento antes da medição de bytes fazia o resumo final
  estourar `UnboundLocalError` (`_bytes_baixados`) e esconder o `CancelledError`.
- Download de álbum: uma faixa que falhava (abortada, sem URL ou falha na verificação de integridade) podia ser reportada como sucesso por reutilização do resultado de outra faixa. A implementação atual preserva o resultado por chamada (`outcome_out`), evitando estado compartilhado entre faixas paralelas; qualquer retorno diferente de `True` conta como falha, exceto "pulada".
- `ui.summary_downloads`: o padrão de `elapsed` é `None`; uma chamada sem esse valor não mostra "Tempo total 0.0 s".
- Download em paralelo (a-Shell, `--max-workers 5`): o terminal não trava mais numa
  faixa enquanto a pasta já mostra tudo baixado. A busca de letras rodava com o
  `print_lock` preso e, com uma fonte em limite de requisições (429), dormia até 60 s por
  tentativa; as outras faixas e o loop (que imprimem pelo mesmo lock) ficavam parados.
  Agora a busca não segura o lock, cada fonte tem um orçamento de espera (15 s; cooldown
  acima de 5 s é pulado e a próxima fonte é tentada, com aviso `limite de requisições em
  X, usando outra fonte`), as letras usam um pool próprio de até 3 threads (não disputam
  vaga com tags e verificação) e as linhas de cada faixa saem juntas. O token do
  Musixmatch é pedido uma vez só. `run_bounded` aninhado com o mesmo limite não pode mais
  travar. O comando `lyrics` mantém o comportamento de esperar o cooldown.
- `test_cria_playlist_vazia_com_nome_em_maiusculas` falhava só na suíte inteira:
  o cliente falso não tinha `get_user_playlists` e um handler de log deixado por
  outro teste jogava o aviso na saída capturada. O cliente falso foi completado e
  o `conftest.py` ganhou um fixture que desfaz o `ui.install_logging()` de cada teste.
- `pip install -e ".[dev]"` agora traz o `respx` (antes só o `dev-full` trazia), então
  `tests/network/test_qopy_respx.py` não interrompe mais a coleta do `pytest`.
- `tests/unit/test_watcher.py` pula o arquivo quando o extra `[watch]` não está instalado,
  em vez de abortar toda a suíte (caso do a-Shell).

### Removido
- `tests/regression/test_dependencias.py`: cópia antiga (usava subprocesso, que trava no
  a-Shell) do `tests/unit/test_dependencias.py`, que já cobre os mesmos 13 testes e mais
  os extras `dev-full`.
- `tests/unit/test_qopy_respx.py`: cópia idêntica de `tests/network/test_qopy_respx.py`
  (fica só a da pasta `network`).

### Manutenção
- Extras `dev`: `pytest-xdist` (`pytest -n auto`, desligado por padrão) e `hypothesis`
  (testes de propriedade em `tests/ui/test_ui_propriedades.py`; sem ele os mesmos casos
  rodam com gerador fixo). `dev-full`: `vulture` e `pip-audit`, usados pelo novo workflow
  `qualidade.yml` (não bloqueia o merge; `pip-audit` também roda toda segunda).
- 20 arquivos de `tests/unit/` com sufixo `_fixed`/`_extra` renomeados por assunto
  (ex.: `test_downloader_faixa_avulsa.py`, `test_utils_m3u_e_filtros.py`).
- Largura e altura do terminal só por `ui.raw_width()`/`ui.raw_height()` (esta é nova):
  `color.accent_preview`, a lista do `artists` e a altura da tabela do modo interativo
  não chamam mais `shutil.get_terminal_size`; o teste-guarda
  `test_so_o_ui_le_o_tamanho_do_terminal` impede a volta.
- `tests/conftest.py`: `prompt_toolkit.PromptSession()` sem `input=`/`output=` agora falha
  com mensagem clara dentro dos testes (no a-Shell abrir o terminal real derruba o runtime
  com segfault), e `library_cmd._interactive()` é falso por padrão. Testes novos em
  `tests/unit/test_guarda_prompt.py`.
- Testes alinhados ao código atual: `_config_directory_if_exists` (`cli`), `outcome_out`
  por chamada (`test_downloader_outcome.py`), erro por faixa no `retro_tagger` (vira FALHA
  no relatório e as demais continuam) e o guarda de `except` silencioso, que aceita por
  nome de função as duas rotinas best-effort de `download_utils.py` já documentadas.
- `retry_missing.py`: removido o teste de tipo redundante sobre o retorno de
  `_load_report` (sempre `dict`), apontado pelo mypy.
- `pyproject.toml`: `httpx` duplicado saiu da lista de dependências (`httpx[http2]` já
  instala o `httpx`); `requirements.txt` regenerado.
- CI (`tests.yml`): o resumo de falhas enviado por e-mail usa um delimitador aleatório em
  vez de `EOF` fixo, para um log com uma linha `EOF` não quebrar o `GITHUB_OUTPUT`.
- Referências a `tests/regression/test_dependencias.py` (Dockerfile, dependabot, SKILL.md)
  apontam agora para `tests/unit/test_dependencias.py`.
- `todo.md` e `SKILL.md` atualizados: o bloco de capas Apple já saiu de `utils.py` e a
  cobertura mínima já é 60% nos três lugares.

## [2.6.5.5] - 2026-10-23

### Corrigido
- `artists --sincronizar-checklist --atualizar-seguidos` aceita uma Nota sem
  itens: todos os artistas seguidos voltam em `new_followed_missing`, e nada é
  marcado nem desmarcado.

## [2.6.5.4] - 2026-10-21 e [2.6.5.3] - 2026-10-21

### Alterado
- Ajustes na organização da biblioteca e no modo interativo.

## [2.6.5.2] - 2026-10-18

### Adicionado
- `lyrics --max-workers N`: letras retroativas em paralelo (teto de 4), com o
  relatório sempre na ordem dos arquivos.

### Corrigido
- O cancelamento de um download propaga `CancelledError` e espera as tarefas terminarem.
- Correções em `retro_tags` e nas tags do MusicBrainz.

### Desempenho
- Descriptografia de segmentos, checagens de caminho e o I/O pesado restante
  saíram do event loop; um teste-guarda por AST avisa se algo pesado voltar.

## [2.6.5.1] - 2026-10-17

### Adicionado
- `inspect`: dados técnicos, tags por assunto, capas, letras e diagnóstico.
- `tags` com `--dry-run`, desfazer, retomar e relatório; capas e melhorias de uso.
- Playlists salvas em `Playlist/` e remoção de faixas duplicadas ao baixar o álbum.
- Função do artista e tabela interativa aprimorada.
- Ajuda dos comandos em painéis, com rótulos em português.

### Alterado
- A capa da Apple passou a respeitar a edição do álbum (Deluxe x padrão).

## [2.6.5] - 2026-10-13 a [2.6.2.1] - 2026-10-08

### Alterado
- Várias rodadas de ajustes no modo interativo, nas tags e na organização.
- HTTP/2 habilitado (`httpx[http2]`), Docker e testes atualizados; tratamento de
  exceções do `http_download` reforçado.

### Removido
- A GUI web (removida em 2026-10-06).

## [2.6.1] - 2026-09-26

### Corrigido
- Sincronização de favoritos: limite de downloads negativo vale como ilimitado, o
  número de álbuns baixados entra no histórico do modo interativo e o limite em
  `pick_download_targets` é convertido com segurança para inteiro ou `None`.

[Não lançado]: https://github.com/kaduvercosa/qobuz-dl-ultra/compare/v2.8.3...HEAD
[2.8.3]: https://github.com/kaduvercosa/qobuz-dl-ultra/compare/v2.8.2...v2.8.3
[2.8.2]: https://github.com/kaduvercosa/qobuz-dl-ultra/compare/v2.8.1...v2.8.2
[2.8.1]: https://github.com/kaduvercosa/qobuz-dl-ultra/compare/v2.8.0...v2.8.1
[2.8.0]: https://github.com/kaduvercosa/qobuz-dl-ultra/compare/v2.7.12...v2.8.0
[2.7.12]: https://github.com/kaduvercosa/qobuz-dl-ultra/compare/v2.7.9...v2.7.12
[2.7.10]: https://github.com/kaduvercosa/qobuz-dl-ultra/compare/v2.7.9...v2.7.10
[2.6.8.5]: https://github.com/kaduvercosa/qobuz-dl-ultra/compare/v2.6.8...v2.6.8.5
[2.6.8]: https://github.com/kaduvercosa/qobuz-dl-ultra/compare/v2.6.5.5...v2.6.8
[2.6.5.5]: https://github.com/kaduvercosa/qobuz-dl-ultra/compare/v2.6.5.4...v2.6.5.5
[2.6.5.4]: https://github.com/kaduvercosa/qobuz-dl-ultra/compare/v2.6.5.3...v2.6.5.4
[2.6.5.3]: https://github.com/kaduvercosa/qobuz-dl-ultra/compare/v2.6.5.2...v2.6.5.3
[2.6.5.2]: https://github.com/kaduvercosa/qobuz-dl-ultra/compare/v2.6.5.1...v2.6.5.2
[2.6.5.1]: https://github.com/kaduvercosa/qobuz-dl-ultra/compare/v2.6.5...v2.6.5.1
[2.6.5]: https://github.com/kaduvercosa/qobuz-dl-ultra/compare/v2.6.4.1...v2.6.5
[2.6.2.1]: https://github.com/kaduvercosa/qobuz-dl-ultra/compare/v2.6.1.4...v2.6.2.1
[2.6.1]: https://github.com/kaduvercosa/qobuz-dl-ultra/compare/v2.6.0...v2.6.1
