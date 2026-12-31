# Cross-platform: Windows, macOS, Linux, iOS/a-Shell e Termux

Adoção da fatia cross-platform do núcleo (`ultra_core.plataforma`,
PR #34 do ultra-core). Na 2.8.3 publicada no PyPI em 2026-12-25 o pin é `ultra-core>=0.10.6,<0.11` (na 2.8.2 era `>=0.10.5`; na 2.8.1 era `>=0.10.4`; na 2.8.0, `>=0.10.0`)
(núcleo 0.10.0 publicado primeiro): `qobuz_dl/auxiliares/plataforma.py` é uma **ponte
de compatibilidade** que delega ao núcleo quando ele tem as
primitivas e usa reserva local equivalente com um núcleo anterior à
fatia, sem mudar chamador.

## O que vale em todo sistema

- **Orçamento de caminho:** componente em 255 **bytes** UTF-8 e, no
  Windows, caminho **total** em 260 caracteres (trunca o relativo mais
  longo, extensão preservada; base longa demais é erro claro, nunca
  baixar em outra pasta). Colisão case-insensitive/NFC-NFD
  (`Álbum` x `álbum`) ganha sufixo ` (2)` em vez de misturar álbuns.
- **Terminal:** UTF-8 com `errors="replace"` e VT no Windows na
  partida (CMD em cp1252 não derruba acento/emoji; cor e OSC 8
  funcionam). Links OSC 8 delegam ao `hiperlink` do núcleo quando
  presente; o painel segmentado dentro do retângulo continua o desenho
  aprovado, sem mudança visual.
- **SIGTERM:** mesma limpeza do Ctrl+C, código de saída 143
  (Ctrl+C continua 130).
- **Notificação opt-in:** `dl --notificar` ou `notificar = true` no
  config.ini (padrão desligada). Termux:API, `osascript`,
  `notify-send` ou toast do PowerShell, best-effort.
- **`dl --abrir-pasta`:** abre a pasta de downloads no Explorer,
  Finder ou `xdg-open` ao terminar (no iOS/a-Shell não há rota e o
  programa só avisa o caminho).

## PowerShell e hooks

```powershell
qobuz-dl completion powershell | Out-String | Invoke-Expression  # no $PROFILE
```

`qobuz-dl hooks exemplos` mostra hooks para PowerShell, CMD, bash/zsh
e Termux. Os dados vão por variáveis `QOBUZ_DL_*` (ex.:
`QOBUZ_DL_PASTA`), nunca interpolados na linha de comando.

## Termux (Android)

```sh
pkg install python ffmpeg
termux-setup-storage
pip install -U qobuz-dl-ultra
```

Sem pasta configurada, o destino padrão é
`~/storage/shared/Download/Qobuz Downloads` quando o
`termux-setup-storage` já rodou (visível nos outros apps), senão
`~/Downloads` dentro do app. Keyring costuma não existir no Termux:
use `disable_keyring = true` no config.ini (o login fica em
`credentials.json` 0600). Simulação em teste cobre detecção/destino;
aparelho real continua pendente de validação.

## Doctor, backup e favoritos

- `qobuz-dl doctor [--json]` mostra também dispositivo, destino
  padrão, terminal (encoding/TTY/VT/`NO_COLOR`), estado do Termux e a
  versão do ultra-core (e se a plataforma veio do núcleo ou da ponte).
- `qobuz-dl config backup [destino]`: backup do config.ini com
  segredos redigidos (`<redacted>`), arquivo privado, sem sobrescrever
  backup anterior.
- `qobuz-dl library exportar-favoritos [arquivo.json]`: exporta os
  favoritos do catálogo local em JSON (id, artista, título, estado,
  qualidade real registrada e URL), sem rede e sem sobrescrever
  arquivo existente. Com `--json` e sem arquivo, imprime no stdout.

## CI Windows/macOS/arm64/canário (colável)

O app do GitHub não grava `.github/workflows/`. Os arquivos prontos
para colar estão em `docs/ci-colavel/` (e na cópia entregue ao dono):

| Arquivo | Destino | O que muda |
| :--- | :--- | :--- |
| `tests.yml` | `.github/workflows/tests.yml` | Ubuntu 3.10–3.15 + Windows 3.10/3.13 em PR/push; macOS 3.10/3.13 só semanal/manual; ffmpeg só no Ubuntu/Python 3.12; modelo novo sem `PYTHONUTF8` forçado aguardando colagem; `-ra --tb=short` |
| `arm64-semanal.yml` | `.github/workflows/arm64-semanal.yml` (novo) | Testes semanais em `ubuntu-24.04-arm` / Python 3.13 |
| `canary.yaml` | `.github/workflows/canary.yaml` | Falha abre/reusa issue automática; e-mail vira `continue-on-error` |

Estado em 2026-12-22: o `tests.yml` com Windows/macOS **já está ativo**
e o modelo `docs/ci-colavel/tests.yml` aguarda o dono colar por
cima do workflow ativo `.github/workflows/tests.yml` para o ffmpeg
ficar só no job Ubuntu/Python 3.12 (resumo robusto com delimitador único no
heredoc do `GITHUB_OUTPUT`, e-mail/step summary só com o fim do log,
ffmpeg só se ausente no runner e `pip-audit` ignorando só a
CVE-2026-137940 do Pillow, sem correção publicada). Foi esse CI que
expôs o exit 15 do Windows (`os.kill(SIGTERM)` no teste de sinais mata
o processo no Windows, onde não há sinal de verdade) e as falhas de
separador de caminho; as correções entraram no PR #84 (mergeado em
2026-12-22, CI Windows/macOS verde) junto com as correções de caminho
do Windows resumidas abaixo, e a normalização de `get_track_url` em
todos os caminhos entrou no PR #83 (mergeado no mesmo dia). A matriz
ativa em PR/push é Ubuntu Python 3.10–3.15 e Windows 3.10/3.13;
macOS 3.10/3.13 roda só no schedule semanal e no
`workflow_dispatch` manual (decisão de 2026-12-22: a fila macOS
arm64 escassa cancelava job sem runner em ~15 min; em PR/push os
jobs macOS são pulados).
`arm64-semanal.yml` e o `canary.yaml` melhorado (issue automática +
e-mail `continue-on-error`) continuam **aguardando colagem manual** do
dono em `.github/workflows/`; enquanto não colar, não há CI arm64 nem
alerta por issue para afirmar. O estado de cada modelo está em
`docs/ci-colavel/README.md`.


## Windows: caminhos, iCloud e arquivo em uso

- A pasta resolvida nunca é devolvida com o prefixo estendido `\\?\`: ele é detalhe de chamada ao Win32, não identidade da pasta. Prefixo já gravado é normalizado na leitura e UNC continua `\\servidor\share\...`.
- Fora de iOS/macOS, candidatos iCloud do a-Shell não são fingidos: no Windows/Linux, `icloud:` só resolve com `QOBUZ_DL_ICLOUD` apontando para uma pasta existente.
- Substituição/renomeação/remoção atômicas repetem sob WinError 5/32/33 (leitor, antivírus ou outro comando segurando o arquivo), incluindo fila, journals, config e credenciais.
- A fila do Atalho é única e compartilhada entre Qobuz, Tidal e `udl` (`<config ultra-dl>/fila`; no iOS/a-Shell, `Documents/.ultra-dl/fila`; `ULTRA_DL_FILA_DIR` muda o lugar p/ os três, variáveis antigas no mesmo lugar): qualquer porta aceita link dos dois serviços (`qobuz-dl adicionar "LINK"` é alias exato de `fila adicionar`, como no ultra-core; `--simular` não grava nem consulta o nome e flags depois do link ficam guardadas no item), quem baixa delega o link do outro programa ao dono e o perfil fica gravado no item. Detalhes em `docs/IOS_ATALHO.md` do repositório.
- A imagem Docker inclui `/setup/iniciar.py` e o usa como entrypoint; o compose monta o mesmo caminho.

## Extras opcionais e ponte de utilidades (a partir da 2.7.12)

- `cryptography` e `keyring` são extras opcionais (`crypto` e
  `keyring`, os dois no `all`), igual ao tidal-dl-ultra: sem `crypto`
  o resto baixa normal e só a sessão/download segmentado cifrado pede
  `pip install "qobuz-dl-ultra[crypto]"`; sem `keyring` o login fica
  em `credentials.json` 0600, com aviso. No a-Shell o cryptography já
  vem instalado e é usado como está (sem piso de versão, só teto `cryptography<52`).
- O núcleo traz `httpx[http2,socks]>=0.29,<1`: proxy `socks5://` funciona sem
  instalar nada a mais.
- aiolimiter/filelock/wcwidth chegam pela ponte
  `qobuz_dl/auxiliares/utilidades.py`: primitiva do ultra-core quando
  presente, pacote avulso quando instalado, ou reserva
  local equivalente -- sem apertar o pin do núcleo.


## Python futuro (a partir da 2.8.0)

Subprocesso textual decodifica UTF-8 explicitamente e o ambiente
delegado pede `PYTHONIOENCODING=utf-8`, para o Windows em cp1252 e o
Python 3.15 (UTF-8 padrão) se comportarem igual. O modelo colável
`docs/ci-colavel/tests-python-novo.yml` prova 3.15t free-threaded e
3.16-dev só no semanal/manual, sem pesar PR; ele ainda não está ativo
até ser colado em `.github/workflows/tests-python-novo.yml` e rodado
manual uma vez.

## Aviso de demora (a partir da 2.8.0)

Nenhuma espera fica muda: linha viva aos 5 s, espera conhecida ≥ 4 s imediata, permanente aos 30 s e ≤ 1/min, resumo final, agregado no paralelo e `sem dados há Xs` na barra. Sem thread nova (a-Shell), tela estreita abreviada, JSON só com evento em stderr, `--quiet` até 60 s, Atalho com banner escalonado de 32 caracteres (nome + etapa inteira, ordem real) e anel cumulativo na rodada (fila/retry/delegado somam offset, nunca zeram entre links); no terminal, download/fila/retry sem heartbeat do modo intercalado na árvore paralela, só espera real de dentro avisa. Nunca token/URL com código. Na `master` ainda não lançada, a busca da capa Apple tem teto total nomeado de 30 s (a linha viva mostra `teto de 30s (cai em Xs)`; vencido, cai p/ a capa da Qobuz avisada) e o diário que aprende (`diario_erros.json` na pasta de config, ao lado do `apple_cover_erros.json`) anota falha/sucesso/fallback de capa, letras e downloads por chave em hash, sem segredo: fonte que falha repetido é pulada ou tem o prazo reduzido, sucesso limpa, nada rebaixa e `--force` nunca é pulado (`QOBUZ_DL_DIARIO_ERROS=off` desliga; sem ela vale `ULTRA_DIARIO_ERROS`).

## Resumo do Atalho sempre nomeado (a partir da 2.8.0)

O texto final do `--atalho` nomeia cada item `Artista — Título` (playlist: o nome dela) — faixa avulsa direto (`dl --atalho "LINK"`), álbum, playlist e vídeo delegado, fila `adicionar`/`baixar`, `retry` e delegado pelo `udl`, em sucesso, parcial, falha ou já existia. Faixa avulsa nunca sai só como contagem agregada (`✓ 1 faixa`); nome longo divide o orçamento entre artista e título. Vídeo delegado conta como vídeo (`1 vídeo`, `1 novo`), nunca como faixa — inclusive vídeo dentro de álbum/playlist misto, que conta separado das faixas; o mesmo vídeo repetido em formas diferentes do link (inicial, pendente ou falho do retry) baixa uma vez só e aparece uma vez no resumo, e o destino pedido no item (`-d PASTA`) vai para o programa dono, que monta a pasta artista/álbum dentro dele. Só o resumo total em texto puro volta ao Atalho (sem barra/log/JSON/ANSI vazando); o banner ao vivo é escalonado ordenado (escalonado desde a 2.8.1 do PyPI; ordem total desde a 2.8.2, publicada no PyPI em 2026-12-25): buffer por item — faixa ou vídeo, mesma numeração geral `[NN/TT]` — um item completo por vez na ordem total do álbum/playlist/fila, 1 s por tela de nome + etapa inteira em ≤ 32 (`[01/10] Nome - Download` → Capa → Letra → provedor + sincronizada numa tela só (`LRCRED - sincronizada`; com tradução, `Musixmatch sync/tradução`) → Tags → Pronta/Falha), sem intercalar no paralelo nem travar o download, nenhuma etapa descartada por atraso e anel/heartbeat independente do buffer.

## ffmpeg: descoberta segura (a partir da 2.8.0)

Todos os usos (remux segmentado, integridade, `inspect`, capa sem Pillow, ReplayGain, `doctor`) resolvem o ffmpeg pelo mesmo helper (`auxiliares/ffmpeg.py`, ponte/reserva local enquanto o ultra-core publicado não tem `ultra_core.ffmpeg`): explícito (`--ffmpeg-location` ou `ffmpeg_location` no `config.ini`, pasta ou arquivo estilo yt-dlp, com expansão de `~`/variáveis; inválido avisa e não cai para outro) > PATH sem a pasta atual (nunca `./bin/ffmpeg` do cwd; no Windows só `.exe`/`.com`, wrapper `.bat`/`.cmd` recusado) > `$APPDIR/bin` do a-Shell. `~/Documents/bin/ffmpeg.wasm` não é executável pelo Python — o nativo tem prioridade e o wasm é ignorado com aviso. Sonda de versão/features com cache; remux com preflight antes dos segmentos, timeout e kill no cancelamento; timeout/erro de execução/feature ausente são "não verificado", nunca "corrompido". O `doctor` mostra origem/versão/features e trata `ffprobe` como só informativo (o programa não o usa).

## Lixeira do a-Shell/iOS

No iOS/a-Shell, a `.Trash` (`~/Documents/.Trash`) acumula tudo que é apagado e pode passar de vários GB sem o iOS limpar. O programa limpa sozinho, com segurança: no início de `dl`/`fila baixar`/`retry`/delegado e no `doctor`, no máximo 1x a cada 24 h (marcador compartilhado `~/Documents/.ultra-dl/.trash-auto-clean`; espaço livre abaixo de 2 GiB fura o throttle), apaga itens com mais de `trash_retention_days` dias (padrão 7) e, se o total passar de `trash_max_size_mb` (padrão 1024 MB; 0 = sem teto), apaga os mais antigos até caber — item com menos de 1 h nunca é apagado, symlink nunca é seguido (apaga só o link), a pasta `.Trash` fica e erro num item não derruba o comando. `doctor --fix` e `cleanup --apagar` forçam a limpeza; `doctor --dry-run` e a simulação do `cleanup` só reportam o que liberaria; `--force` sozinho nunca apaga. Desligar: `trash_auto_clean = false` no `config.ini` ou `ULTRA_TRASH_AUTO_CLEAN=0`. Fora do iOS/a-Shell é no-op. O `doctor` mostra o item Lixeira (tamanho, itens, automática, retenção, teto e quanto liberou; no `--json`, objeto `trash`).

