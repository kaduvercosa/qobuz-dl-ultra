[← Voltar ao README](../README.md)

# 📲 Baixar por um Atalho do iOS (a-Shell "Execute Long Command")

Com `--atalho`, o download roda dentro da ação **Execute Long Command** do a-Shell e avisa cada etapa no banner do iOS (barra de progresso e Dynamic Island).

O destino de mídia configurado é tentado primeiro. Se ainda não existir, o programa o cria; se estiver realmente indisponível para escrita (por exemplo, iCloud sem acesso), o download usa o default do resolvedor de biblioteca — normalmente `~/Documents/Qobuz Downloads` — somente nessa execução e avisa a causa e o caminho efetivo. O resolvedor aplica também suas regras existentes para `QOBUZ_DL_IOS_HOME`. O valor salvo no `config.ini` permanece intacto. Se também não for possível gravar no default, o download falha com erro explícito.

Esse fallback é uma decisão de preflight, antes de o álbum começar. Se o disco falhar durante uma faixa (por exemplo, `ENOSPC` depois de gravar chunks), a faixa para com o erro local e não tenta a rede segmentada nem tiers inferiores. O programa não migra nem recomeça automaticamente o álbum em outra pasta no meio da execução; corrija o armazenamento e repita o mesmo comando/destino para continuar pelo mecanismo normal de faixas concluídas. Um parcial não é tratado como arquivo final concluído.

```bash
# No Atalho, em "Execute Long Command" (todos os links num comando só):
qobuz-dl dl --atalho "LINK1" "LINK2" "LINK3"

# Teste sem baixar nada (álbum, playlist e 2 faixas, com 1 falha):
python3 -m qobuz_dl.atalho
```

- **Banner (32 caracteres) — progresso escalonado ordenado (escalonado desde a 2.8.1 do PyPI; ordem total desde a 2.8.2, publicada no PyPI em 2026-12-25):** o iOS mostra só um título de até 32 caracteres e, embaixo, o `N of M` do anel. Cada item (faixa ou vídeo) tem buffer próprio de etapas e o banner mostra um item por vez, passo a passo e completo, na ordem total do álbum/playlist/fila — mesmo no paralelo, onde os downloads seguem simultâneos e só a exibição é serializada (sem travar worker nenhum): `[01/10] Nome da música - Download`, depois `- Capa`, `- Letra`, `- LRCRED - sincronizada` (provedor real + sincronia numa tela só, quando o resultado chega; com tradução entregue, `- Musixmatch sync/tradução`, forma compacta que cabe com o nome sem apagar provedor nem sincronia; letra não sincronizada diz `- Musixmatch - não sincronizada` e sem letra, `- Sem letra`, sem provedor inventado), `- Tags` e `- Pronta ✓`, e aí o item seguinte. Faixas e vídeos dividem a mesma numeração geral `[NN/TT]` do álbum/playlist (multi-disco `[DD.NN]`), nunca numeração separada por tipo nem pela ordem de conclusão; sem agregado `4 baixando · 1 na letra` nem rotação por relógio entre telas diferentes. Cada tela fica **1 s** no banner. Toda tela cabe em 32: o nome da música corta no meio e a etapa vai **inteira**; prefixo só quando informa (`Fila 2/5 ·`/`Retry 1/3 ·` entram, `Fila 1/1` sai, cortando o nome, nunca a etapa; na tela longa do resultado da letra o `[NN/TT]`/prefixo sai só naquela tela p/ nome cortado + etapa inteira caberem). % só acompanha a tela de Download no sequencial (`[07/13] Hoot…utti - Download 62%`); no paralelo quem mostra avanço é o anel. Capa reaproveitada vira uma tela por álbum; playlist usa a posição nela; vídeo fecha `- Pronto ✓`; já existia, sem letra e falha têm tela própria. Nenhuma etapa é descartada por atraso do buffer (sem coalescência): Pronta/Falha saem na ordem do item, sem aviso pulando a fila; predecessor silencioso (já existia sem evento, gap do `retry`, troca de disco) libera o próximo após settle curto, e enquanto o item em exibição espera o terminal o anel/heartbeat continua andando pelos bytes/batida. No fim, as telas pendentes drenam em ordem com teto total curto p/ o resumo não atrasar demais. Sem evento de etapa (início), vale a tela de progresso/nome. Espera/retry (`Nova tentativa em 18 s`, `Espera 18s` com prefixo) e travamento preemptam na hora, sem consumir o segundo da tela do item, que volta depois.
- **Álbum, playlist, faixa e lote de faixas:** o total do álbum e o da playlist são conhecidos antes de baixar (a playlist é anunciada antes da 1ª faixa). Se todos os links forem de faixa, o total é o número de links. Na playlist "como álbuns" (`playlist_as_albums`) o total vai sendo descoberto faixa a faixa.
- **Texto no fim:** o Execute Long Command só devolve a saída quando termina. No modo atalho o resultado devolvido é **só o resumo total da fila**, independente do tipo de conteúdo (faixa avulsa, álbum, playlist ou vídeo, sequencial ou paralelo, sucesso, parcial, falha ou retry): barra de progresso tqdm, aviso, erro e log intermediários não vazam para o texto final (stdout/stderr) -- o progresso ao vivo é o banner. `--progress-json` e `--events -` também não entram no resultado (arquivo de eventos continua valendo). Erro fatal antes de haver resumo (login expirado, uso errado) continua sendo o resultado, em vez de resultado vazio. O resumo começa pelo status e pelos totais (é o que a notificação mostra) e segue com um bloco por tipo, com o tipo entre colchetes (`[ ÁLBUM ]`, `[ PLAYLIST ]`, `[ FAIXA ]`, `[ FAIXAS AVULSAS ]` ou `[ VÍDEO ]`; no plural quando há mais de um). **Cada item sai nomeado `Artista — Título`** (playlist: o nome dela), um a um — faixa avulsa direto (`dl --atalho "LINK"`), álbum, playlist e vídeo delegado, na fila (`adicionar`/`baixar`), no `retry` e no delegado pelo `udl`, em sucesso, parcial, falha ou já existia; faixa avulsa nunca sai só como contagem agregada (`✓ 1 faixa`/`✓ 3 faixas`). Nome longo corta no meio dividindo o orçamento entre artista e título, sem um comer o outro. Faixa avulsa mostra o nome **da faixa**, não o do álbum da pasta dela, e várias avulsas do mesmo álbum dividindo a pasta saem uma a uma, cada uma com seu resultado. Vídeo delegado conta como vídeo (`1 vídeo`, `1 novo`), nunca como faixa — inclusive vídeo dentro de álbum/playlist misto, que conta separado das faixas; o mesmo vídeo repetido em formas diferentes do link (inicial, pendente ou falho do retry) baixa uma vez só e aparece uma vez no resumo, e o destino pedido no item (`-d PASTA`) vai para o programa dono, que monta a pasta artista/álbum dentro dele. **(master, ainda não lançado; PyPI segue 2.7.12.)** Cada item leva `✓` (tudo certo) ou `⚠` (falha ou pendência), os detalhes alinhados logo abaixo e as faixas que falharam. Links da fila que não baixaram aparecem em `[ LINKS QUE FALHARAM ]`. O banner não usa colchetes (`Álbum 12/13 · Artista`). Mostre com **Show Notification** ou **Show Result**.

  Exemplo do resumo final:

  ```text
  ⚠ Parcial · 14/15 faixas
  13 novas · 1 pulada · 1 falha

  [ ÁLBUM ]
  ⚠ Artista A — Primeiro álbum
    12 novas · 1 falha · 42 s
      falhou: 07 Nome da faixa
      motivo: tempo esgotado (rede)

  [ FAIXAS AVULSAS ]
  ✓ Holly Humberstone — London Is Lonely
    1 faixa · 10 s
  ✓ Artista B — Outra faixa
    0 novas · 1 pulada · 2 s
  ```

  Faixa avulsa sozinha sai igual, no singular: `[ FAIXA ]` e
  `✓ Holly Humberstone — London Is Lonely`, com `1 faixa · 10 s` embaixo.
- **`--atalho-json`:** acrescenta no fim uma linha JSON para o Atalho decidir o que fazer, com `parcial`, `itens` (nome, total, novas, puladas, falhas, `falhas_detalhe` com número/título/motivo curto por faixa). Fica desligado por padrão porque o resultado do Atalho é só texto puro. O JSON entre programas (delegação da fila) é canal interno capturado: código de saída 1 com itens é **parcial**, lido e agregado com nome e motivo — nunca `saiu com código 1` nem só o ID. O nome vem, nesta ordem, do JSON do dono, do cache `nomes.json`, do nome aprendido durante o download (gravado no item `.falhou` e no cache) e só então do ID com tipo/programa e motivo ao lado.
- **Parar:** o iOS roda um comando longo por vez e o botão de parar só atua entre comandos. Com todos os links num comando, ele não interrompe no meio; para poder parar entre álbuns, use um Execute Long Command por link (o banner recomeça a cada link).
- **Fila única compartilhada (acrescentar com um download rodando):** o iOS só roda um Long Command por vez, mas um Atalho rápido (**Execute Command**) pode gravar links numa fila que o comando em andamento lê sozinho. É **uma fila só** para Qobuz, Tidal e `udl`: qualquer porta aceita link dos dois serviços (`python3 -m qobuz_dl.fila adicionar "LINK_DO_TIDAL"` entra igual), listar/repetir/limpar/remover enxergam os mesmos itens e quem baixa esvazia tudo na ordem global de chegada — link do Qobuz nativamente, link do Tidal delegando ao tidal-dl-ultra. Um Atalho único serve aos dois serviços, por qualquer porta.

  ```bash
  # Atalho rápido "Adicionar à fila" (Execute Command): o link vem do Compartilhar
  python3 -m qobuz_dl.fila adicionar "LINK"

  # Execute Long Command: baixa os links dados e depois esvazia a fila, um por vez
  qobuz-dl dl --atalho @fila          # ou: dl --atalho LINK1 @fila

  python3 -m qobuz_dl.fila listar     # o que está esperando, baixando e falhou
  python3 -m qobuz_dl.fila retry      # baixa de novo só o que faltou/falhou
  python3 -m qobuz_dl.fila repetir    # devolve à fila os links que falharam (sem baixar)
  python3 -m qobuz_dl.fila limpar     # esvazia (aceita: tudo | pendentes | falhos)
  python3 -m qobuz_dl.fila remover 1  # tira um item (posição entre os esperando, ou o link)
  ```

  **Baixar a fila direto no a-Shell (sem o Long Command do Atalho).** O Atalho só precisa adicionar; quando quiser baixar, abra o a-Shell e rode:

  ```bash
  qobuz-dl fila baixar                # baixa a fila, um link por vez (saída normal do terminal)
  qobuz-dl fila baixar "LINK"         # baixa este link primeiro e depois a fila
  qobuz-dl dl -q 27 @fila             # o mesmo, mas com opções de download (qualidade, pasta...)
  ```

  É a mesma fila do Atalho (pasta compartilhada `<config ultra-dl>/fila` — no iOS, `Documents/.ultra-dl/fila`): o que o Atalho adicionou aparece aqui, venha do Qobuz ou do Tidal. `ULTRA_DL_FILA_DIR` muda o lugar para os três programas de uma vez; as variáveis antigas `QOBUZ_DL_FILA_DIR`/`TIDAL_DL_FILA_DIR` apontam para o mesmo lugar. A fila antiga do Qobuz (padrão e perfis) é importada sem perda na primeira leitura, com a pasta antiga preservada como backup marcado; item que uma versão antiga gravar depois na pasta velha entra na próxima leitura. Sem `--atalho`, a saída é a de sempre (barras de progresso e cores), e não o resumo em texto para a notificação. O comando termina quando a fila esvazia; se algum link não baixar, ele fica em `.falhou`, o código de saída é 1 e `qobuz-dl retry` baixa de novo só o que faltou (`fila repetir` só o devolve à fila, sem baixar) (o código 1 também vale quando a fila está ocupada por outro download). Se Ctrl+C interromper um link, ele volta à fila e nada se perde. Só um consumidor roda por vez: com um Long Command do Atalho em andamento, o `fila baixar` avisa `Outro download da fila já está rodando` e não baixa nada (se o outro foi encerrado à força, espere cerca de 30 s).

  O `fila baixar` usa as opções do `config.ini` (qualidade, pasta, letras...); opções só de linha de comando entram por `dl [opções] @fila`. Ele usa o mesmo índice da biblioteca do `dl`: faixa que já está no disco não baixa de novo. Os hooks do `config.ini` (webhook, ntfy, `--rescan`) também valem.

  **Gerenciar a fila pelo a-Shell** (mesmas ações do `python3 -m qobuz_dl.fila`, sem login e sem o `python3 -m`):

  ```bash
  qobuz-dl fila                       # = listar: o que espera, baixa e falhou
  qobuz-dl fila adicionar "LINK"      # coloca na fila (aceita vários links)
  qobuz-dl adicionar "LINK"           # atalho exato do fila adicionar (idem qdl/python3 -m qobuz_dl)
  qobuz-dl fila nome "LINK"           # mostra [ QOBUZ · ÁLBUM ] Artista — Título
  qobuz-dl retry --atalho             # Long Command: baixa só o que faltou/falhou
  qobuz-dl retry --simular            # só lista o que repetiria (não mexe)
  qobuz-dl retry 2 --atalho           # só o 2º falho
  qobuz-dl fila repetir               # devolve à fila os que falharam (sem baixar)
  qobuz-dl fila limpar falhos         # apaga: tudo (padrão) | pendentes | falhos
  qobuz-dl fila remover 1             # tira o 1º esperando (ou: remover "LINK")
  ```

  Os Atalhos continuam usando `python3 -m qobuz_dl.fila ...`, que é mais rápido por não carregar o programa inteiro. Perfil não cria fila separada: `--perfil NOME` (ou `QOBUZ_DL_PROFILE=NOME`) grava o perfil no item, a fila é uma só para todos os perfis e a delegação usa o perfil do item no programa dono: `qobuz-dl --perfil casa fila adicionar "LINK"`, `qobuz-dl adicionar "LINK" --perfil casa`, `python3 -m qobuz_dl.fila --perfil casa adicionar "LINK"`. Flags de download depois do link (ex.: `qobuz-dl adicionar "LINK" -q 27`) ficam guardadas no item p/ o programa dono, e `--simular` (`qobuz-dl adicionar --simular "LINK"`) mostra o que entraria sem gravar nem consultar o nome; `--help` antes do link é ajuda e depois do link é flag guardada.

  O alerta do "adicionar" diz se há download rodando (`Há um download em andamento: este link entra sozinho.`) ou não (`Nenhum download rodando: inicie o Long Command.`): use o texto num **If** do Atalho para iniciar o Long Command só quando for preciso. Link repetido ou que não é do Qobuz nem do Tidal é recusado — inclusive mix do Tidal (`tidal.com/browse/mix/...`), que nenhum dos dois programas baixa: o `adicionar`/`nome` recusa em texto puro (código 2 no adicionar, sem gravar nada) e, se ele entrar como fonte inicial de `dl LINK @fila`/`fila baixar LINK`, vira falho visível como `[ LINK ]` com o motivo, o `retry --simular` avisa que continuaria falho e `fila remover "LINK"` tira o item. O banner ganha o prefixo `Fila 3/5 ·` (só com mais de um link), o anel é cumulativo na rodada inteira (cada link soma offset ao anterior, delegado inclusive pela base do ambiente da sessão externa; nunca zera entre links, senão o a-Shell rejeita o `done` menor e o iOS cancela por timeout) e o resumo final é único, com o programa em cada item (`[ QOBUZ · ÁLBUM ]`, `[ TIDAL · PLAYLIST ]`, `[ LINKS QUE FALHARAM ]`) e `Fila: 5 links · 1 não baixou`. Link do outro programa roda no dono em sessão externa: banner com prefixo `Fila 2/5 ·`, resumo do link suprimido e só o JSON devolvido para o consumidor agregar. Se o programa dono não estiver instalado, o item vai para `.falhou` com a instrução de instalação, os demais seguem e `repetir` depois de instalar resolve. A fila fica em `<config ultra-dl>/fila`, um arquivo por link (`.link`/`.andamento`/`.falhou`, marca `ativo`, cache `nomes.json` compartilhado), por isso dois Atalhos nunca se atrapalham e só um consumidor roda por vez, venha ele do Qobuz, do Tidal ou do `udl`. O comando termina quando a fila esvazia: esperar parado faria o iOS cancelar por falta de progresso. Cada link baixa sozinho, sem o paralelismo do lote de faixas. Um link adicionado depois do fim fica pendente até o próximo Long Command.

  **Nome e artista:** o `adicionar` (confirmação), o `listar`, o `nome`, o `retry`/`retry --simular`, o banner e o resumo mostram `Artista — Título`, não o id — inclusive item que entrou por outra porta (o `udl`/ultra-core não consulta o dono) com o cache vazio e link sem trecho legível (`play.qobuz.com/album/<id>`). O nome vem da API pública do Qobuz (com o `app_id` e o token da conta do `config.ini`, que o Qobuz às vezes exige; se o token for recusado, tenta sem ele dentro do mesmo prazo) e fica em `nomes.json`, na pasta compartilhada, então cada link é consultado uma vez. Prazo curto: deadline de até 4 s por consulta no total (conexão, cabeçalhos, corpo e tentativa sem token) e 8 s de rede por comando (`adicionar`/`listar`/`nome`/`retry --simular`); estourou, degrada sem travar. A porta leve `python3 -m qobuz_dl.fila nome "LINK"` devolve texto puro de uma linha (`[ QOBUZ · ÁLBUM ] Artista — Título`, sem JSON/ANSI/query/token) e grava o nome no cache — é o contrato que o ultra-core usa p/ nomear link do Qobuz. Nome de link do Tidal vem do cache compartilhado ou do módulo leve do tidal-dl-ultra; sem ele, aparece `[ TIDAL · ÁLBUM ] <id>` — nome do outro serviço nunca é inventado, e o trecho do link (slug) é só exibição, nunca gravado como nome real. Sem rede ou sem resposta, aparece `[ QOBUZ · ÁLBUM ] <id>` (ou o trecho do link, quando ele tem) e a última linha diz o motivo curto (`Sem o nome: HTTP 400: …`, `Sem o nome: tempo esgotado ao consultar o Qobuz`), sem query/token. Se aparecer `Álbum <id>` sem colchetes, o `fila.py` do a-Shell ainda é o antigo. `QOBUZ_DL_FILA_REDE=0` desliga a consulta.

  **Confirmação do Atalho:** depois do `Se`/`Caso contrário` (link recebido ou colado), mostre o **Resultado do Se** com **Mostrar**, não o `output` de um dos dois Execute: o `output` de um ramo que não rodou vem vazio e nada aparece.

  **Vigia contra travamento:** se nada andar por 7 min (nenhum byte baixado, evento ou linha de progresso), o programa cancela o download travado, devolve o link à fila e mostra `⚠ Travou: sem sinal de vida há 7 min 05 s; cancelado` no resumo. Se o processo nem assim responder em 20 s (laço bloqueado, thread presa), ele **se encerra à força** e solta a marca “download em andamento”, para o Atalho seguinte não ficar recusando (`Outro download da fila já está rodando`). Ao fim da sessão, se o Python não sair sozinho em 15 s, também sai à força, em vez de ficar rodando em segundo plano no a-Shell. `QOBUZ_DL_ATALHO_LIMITE_S=600` muda o tempo; `0` desliga o vigia.

  **No iPad o banner só mostra o anel.** O iOS desenha apenas o botão de parar e o anel de progresso (o título do `progress` só aparece onde há Dynamic Island); o programa não consegue mudar isso. Para ver as informações mesmo assim:

  - **Andamento ao vivo:** quem baixa grava o que o banner diria (etapa da partida, `Álbum 4/12 · Artista` e o nome do álbum). `python3 -m qobuz_dl.fila listar`, como **Execute Command** (roda ao lado do Long Command), mostra na hora `Download em andamento.` e `Agora: Lady Gaga — Chromatica`, também em `dl LINK` sem fila. Deixe a opção LISTAR FILA do menu para isso.
  - **Aviso antes de baixar:** em BAIXAR DIRETAMENTE, antes do Long Command, ponha um **Execute Command** com `python3 -m qobuz_dl.fila nome "Entrada do Atalho"` (devolve `[ QOBUZ · ÁLBUM ] Artista — Título`) e um **Mostrar Notificação** com esse resultado.

- **Partida:** o iOS cancela o Long Command que fica muito tempo sem informar progresso, e o programa leva um tempo para carregar, entrar na conta e ler o link. Por isso o banner começa no primeiro segundo (`Qobuz · carregando · 2 s`, `Qobuz · entrando na conta · 9 s`, `Qobuz · lendo o link · 13 s`), com os segundos subindo de 2 em 2, até o banner normal assumir. Só com `--atalho` na linha de comando o aviso sai já na importação do programa. O título anda desde o início do programa (`Qobuz · lendo a configuração · 4 s` → `preparando` → `entrando na conta` → `indexando a biblioteca` → `lendo o link`), também com `QOBUZ_DL_ATALHO=1` sem a flag. No iPad o banner mostra só o botão de parar e o **anel** (o título não aparece), então cada etapa da partida também avança o anel (`1/7` → `6/7`, sem fechar); ao começar o download o anel passa a contar as faixas. Se um `progress` falhar de passagem, o banner tenta de novo no tique seguinte em vez de ficar parado (só desiste se o `progress` nunca funcionou). Na fila de links, antes de o álbum aparecer, o título é `Qobuz · lendo o link · N s` (com prefixo `Fila i/N ·` só quando há mais de um link).
- Delegado pelo `udl` (`python3 -m ultra_core dl --atalho LINK`): o banner é do pai desde a partida dele e as telas deste programa sobem pelo arquivo `ULTRA_DL_FILA_PROGRESSO` p/ o pai reemitir na thread principal (da thread do filho o `progress` não chegava e dava timeout em 0%); resumo total único e `--done` no fim da rodada são do pai. (master, sem lançar)
- **Anel de progresso (downloads grandes):** o iOS pode cancelar o Long Command que fica muito tempo sem informar progresso (no Atalho aparece como erro ou `timeout`, e o download segue vivo em segundo plano). Cada faixa vale 1000 unidades do anel: os bytes baixados ocupam de 0 a 85 % dela e os 15 % finais são reserva para o pós-processamento (conversão, tags, capa, letras), por isso o iOS pode mostrar `3400 of 12000` em vez de `3 of 12` (o título continua com `Álbum 4/12`). Se por 8 s nada mexer (pós-processamento, rede parada, leitura de uma playlist enorme), o anel avança 1 unidade, **sempre**: mesmo com o progresso real parado ou atrás do anel; se a reserva acabar, o total cresce para o anel nunca parar. O anel nunca volta atrás e só fecha com todas as faixas prontas. `QOBUZ_DL_ATALHO_ESCALA=1` volta a contar só faixas prontas; `QOBUZ_DL_ATALHO_BATIDA_S=15` muda o tempo e `0` desliga o avanço. `python3 -m qobuz_dl.atalho` mostra o anel andando dentro de cada faixa simulada.
- **Se der erro no Atalho:** `timeout` (erro desconhecido) costuma ser o iOS desistindo do comando; o programa pode continuar rodando em segundo plano e, nesse caso, a tentativa seguinte mostra `Another long command is already running`. Feche o a-Shell no seletor de apps, espere um minuto e rode de novo. Se o banner da partida parar num passo (por exemplo `entrando na conta`), é ali que o comando trava.
- **Ligar sem flag:** `QOBUZ_DL_ATALHO=1` vale só para comandos que baixam.
- **Precisa do comando `progress`** do a-Shell com suporte a Long Command; sem ele, o banner some sozinho e o download segue. Fora do iOS só o texto final muda.

**Retry no Atalho:** Long Command `qobuz-dl retry --atalho` (mesma fila do `udl retry`): só os falhos, na ordem original, pendentes intocados e prontas puladas sem rebaixar. Banner `Retry i/N · nome` em até 32 caracteres, com tela de falta; resumo em texto puro com nome, novas e já estavam. Sem falha: `Nenhuma falha para repetir.` (código 0). Login/dono ausente fica falho com instrução e os demais seguem; Ctrl+C devolve o item a falho.

- **Aviso de demora no Atalho:** nenhuma linha nova entra no texto puro do Atalho; a espera continua no batimento de até 32 caracteres (`Nova tentativa em 18 s`, `Qobuz: há 1min05s`), sem JSON/ANSI/caixa. A linha viva/permanente do terminal fica desligada nesse modo (`atalho=True` no vigia). Heartbeat é só do Atalho: no terminal (`qdl fila baixar` sem `--atalho`) download/fila/`retry` não imprimem linha de fundo do modo intercalada na árvore paralela; só espera real de dentro (429/retry, letras, capa) avisa, pelo próprio ponto.
