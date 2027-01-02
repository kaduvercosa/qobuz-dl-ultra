# 𝗤𝗢𝗕𝗨𝗭-𝗗𝗟 𝗨𝗟𝗧𝗥𝗔
[![Versão PyPI](https://img.shields.io/pypi/v/qobuz-dl-ultra.svg)](https://pypi.org/project/qobuz-dl-ultra/) [![Downloads PyPI](https://static.pepy.tech/personalized-badge/qobuz-dl-ultra?period=total&units=INTERNATIONAL_SYSTEM&left_color=BLACK&right_color=GREEN&left_text=downloads)](https://pepy.tech/projects/qobuz-dl-ultra) ![Docker Image CI](https://github.com/kaduvercosa/qobuz-dl-ultra/actions/workflows/docker.yml/badge.svg) [![codecov](https://codecov.io/gh/kaduvercosa/qobuz-dl-ultra/branch/master/graph/badge.svg)](https://codecov.io/gh/kaduvercosa/qobuz-dl-ultra)

__Pesquise, explore e baixe músicas Lossless e Hi-Res do [Qobuz](https://www.qobuz.com/).__

🇬🇧 English: [README.en.md](README.en.md) · 📚 Documentação: [`docs/`](docs/COMANDOS.md) (comandos, biblioteca, modo interativo, iOS, hooks, desenvolvimento)

## ⚡ Início rápido

```bash
pip install qobuz-dl-ultra
qobuz-dl                        # tela inicial: comandos, flags globais e início rápido
qobuz-dl dl "<URL_DO_QOBUZ>"    # baixa um álbum, faixa, artista ou playlist
```

Docker, código-fonte e configuração completa: [📥 Instalação e Configuração](#-instalação-e-configuração).

## 📑 Índice

* [⚡ Início rápido](#-início-rápido)
* [✨ Funcionalidades](#-funcionalidades)

* [📥 Instalação e Configuração](#-instalação-e-configuração)
  * [Opção A: 📦 Pacote PyPI (Recomendado)](#opcao-a-pypi)
  * [Opção B: Código-fonte Python (Avançado)](#opcao-b-codigo-fonte)
  * [Opção C: 🐳 Uso com Docker](#opcao-c-docker)
  * [⚙️ Configuração e Caminhos Personalizados](#️-configuração-e-caminhos-personalizados)
  * [🔑 Como obter seu Auth Token](#-como-obter-seu-auth-token)

* [💻 Uso e Exemplos Rápidos](#-uso-e-exemplos-rápidos)
  * [🎵 Pausas nas letras sincronizadas](#-pausas-nas-letras-sincronizadas)
  * [📱 Layout do modo interativo (celular, tablet e PC)](#-layout-do-modo-interativo-celular-tablet-e-pc)
  * [🧭 Fluxo e atalhos do modo interativo](#-fluxo-e-atalhos-do-modo-interativo)
  * [💾 Verificação de espaço em disco](#-verificação-de-espaço-em-disco)
  * [⚡ Cache de metadados e relatórios](#-cache-de-metadados-e-relatórios)
  * [🗄️ Gerenciamento de Banco de Dados e Biblioteca](#️-gerenciamento-de-banco-de-dados-e-biblioteca)
  * [🗂️ Catálogo Local, Scan e Sync de Favoritos (novo na 2.6)](#️-catálogo-local-scan-e-sync-de-favoritos-novo-na-26)
  * [🔔 Eventos em JSON e Hooks pós-download (novo)](#-eventos-em-json-e-hooks-pós-download-novo)
  * [🌐 Perfis, proxy, limite de banda, update e autocompletar (novo)](#-perfis-proxy-limite-de-banda-update-e-autocompletar-novo)
  * [📲 Baixar por um Atalho do iOS (a-Shell "Execute Long Command")](#-baixar-por-um-atalho-do-ios-a-shell-execute-long-command)
  * [🛠️ Principais Variáveis de Formatação](#️-principais-variáveis-de-formatação)

* [🧪 Desenvolvimento e Testes](#-desenvolvimento-e-testes)
* [🔧 Solução de Problemas: Ambientes Headless e Servidores](#-solução-de-problemas-ambientes-headless-e-servidores)
  * [🩺 Verificação manual de integridade de áudio](#-verificação-manual-de-integridade-de-áudio)
* [🏆 Créditos](#-créditos)
* [⚠️ Isenção de Responsabilidade (Aviso Legal)](#️-isenção-de-responsabilidade-aviso-legal)

## ✨ Funcionalidades

Metadados ricos, download resiliente e retomável, formatação de pastas, sincronização de favoritos, integração com Last.fm e gerenciamento de pastas à prova de falhas. A lista completa está em [`docs/FUNCIONALIDADES.md`](docs/FUNCIONALIDADES.md):

* [🎧 Mecanismo Audiófilo e de Metadados](docs/FUNCIONALIDADES.md#-mecanismo-audiófilo-e-de-metadados)
* [🚀 Mecanismo de Download Resiliente](docs/FUNCIONALIDADES.md#-mecanismo-de-download-resiliente)
* [📁 Formatação Avançada e Armazenamento](docs/FUNCIONALIDADES.md#-formatação-avançada-e-armazenamento)
* [❤️ Sincronização Nativa de Favoritos e Menu Interativo](docs/FUNCIONALIDADES.md#️-sincronização-nativa-de-favoritos-e-menu-interativo)
* [🌉 Integração Inteligente com Last.fm e Modo Interativo](docs/FUNCIONALIDADES.md#-integração-inteligente-com-lastfm-e-modo-interativo)
* [🛡️ Gerenciamento de Pastas À Prova de Falhas e Retomada Inteligente](docs/FUNCIONALIDADES.md#️-gerenciamento-de-pastas-à-prova-de-falhas-e-retomada-inteligente)

## 📥 Instalação e Configuração

> ⚠️ **Requisito:** Você precisa de uma **assinatura ativa** do Qobuz.

<a name="opcao-a-pypi"></a>
### Opção A: 📦 Pacote PyPI (Recomendado para todas as plataformas)
A maneira mais fácil e oficial de instalar a Edição Ultimate. Abra seu terminal e execute:

```bash
pip install qobuz-dl-ultra
```
*Após a instalação, você pode iniciar o programa de qualquer pasta no seu computador digitando simplesmente `qobuz-dl` ou `qdl`.*

<a name="opcao-b-codigo-fonte"></a>
### Opção B: Código-fonte Python (Avançado)
Clone este repositório e instale as dependências necessárias:

```bash
git clone https://github.com/kaduvercosa/qobuz-dl-ultra.git
cd qobuz-dl-ultra
pip3 install -r requirements.txt
```

> **Recursos opcionais:** o `requirements.txt` e o `pip install qobuz-dl-ultra` trazem só o núcleo; o resto é instalado por **extras**, que você escolhe na tabela abaixo.

<a name="extras"></a>
#### 🧩 Extras: o que instalar para cada recurso

Pelo **PyPI** use `pip install "qobuz-dl-ultra[extra]"`. Pelo **código-fonte** (versão editável) use `pip install -e ".[extra]"`, dentro da pasta do projeto. Mantenha as aspas e combine extras com vírgula: `pip install -e ".[watch,covers]"`.

| Extra | O que instala | Para quê | Comando (PyPI) |
| :--- | :--- | :--- | :--- |
| *(nenhum)* | núcleo | baixar, etiquetar e organizar (proxy `socks5://` já vem no `httpx[http2,socks]`); login em `credentials.json` 0600 | `pip install qobuz-dl-ultra` |
| `crypto` | cryptography (<52, sem piso) | sessão/download segmentado cifrado; sem ele o resto baixa normal e o caminho cifrado avisa claro | `pip install "qobuz-dl-ultra[crypto]"` |
| `keyring` | keyring | login no cofre de senhas do sistema; sem ele fica em `credentials.json` 0600, com aviso | `pip install "qobuz-dl-ultra[keyring]"` |
| `speed` | rapidfuzz, brotli (fora do iOS; no a-Shell não instala e o fuzzy usa o `difflib`) | comparação fuzzy mais rápida e respostas HTTP comprimidas | `pip install "qobuz-dl-ultra[speed]"` |
| `covers` | Pillow (<14, sem piso) | recompactar capas acima do limite de 16 MB do FLAC | `pip install "qobuz-dl-ultra[covers]"` |
| `watch` | watchdog | `qobuz-dl watch` e `--watch` (injeta letras em arquivos novos) | `pip install "qobuz-dl-ultra[watch]"` |
| `duplicates` | pyacoustid | detecção por impressão digital de áudio na flag `--find-duplicates` (precisa também do programa `fpcalc`) | `pip install "qobuz-dl-ultra[duplicates]"` |
| `genius` | lyricsgenius | letras via Genius | `pip install "qobuz-dl-ultra[genius]"` |
| `analyze` | numpy | análise espectral no `inspect` | `pip install "qobuz-dl-ultra[analyze]"` |
| `enhanced` | aiolimiter | limitador da API pelo pacote avulso (sem ele vale a ponte do núcleo/reserva local, com o mesmo limite) | `pip install "qobuz-dl-ultra[enhanced]"` |
| `all` | todos os acima | todos os recursos opcionais de uma vez | `pip install "qobuz-dl-ultra[all]"` |

**Para desenvolver e rodar os testes** (modo editável + pytest), veja [🧪 Desenvolvimento e Testes](#-desenvolvimento-e-testes).

Notas:
- O comando `tags` **não depende do Pillow** para comparar capas (lê as dimensões do próprio JPEG/PNG); o Pillow só entra para recompactar uma capa acima de 16 MB.
- O `enhanced` é opcional: o layout de terminal continua usando o renderer próprio, responsivo e compatível com a-Shell.
- `ffmpeg` e `fpcalc` não vêm pelo pip: são programas do sistema (`ffprobe` não é usado pelo programa; o `doctor` só o mostra como informativo, sem cobrar). A partir da 2.8.0, a descoberta do ffmpeg é única e segura em todos os usos (remux do download segmentado, integridade, `inspect`, capa sem Pillow, ReplayGain): `--ffmpeg-location`/`ffmpeg_location` no `config.ini` (pasta ou arquivo, estilo yt-dlp, com `~`/variáveis; inválido avisa e não cai para outro em silêncio) > PATH sem a pasta atual (nunca `./bin/ffmpeg` do cwd) > `$APPDIR/bin` no a-Shell. `~/Documents/bin/ffmpeg.wasm` não é executável pelo Python: havendo ffmpeg nativo ele tem prioridade e o wasm é ignorado com aviso. Timeout/erro de execução/feature ausente viram "não verificado", nunca arquivo "corrompido".
- No **a-Shell**, não instale os extras de recursos: use o que já vem instalado (só o `requirements-dev.txt`, se for rodar os testes). Pela [documentação oficial do a-Shell](https://github.com/holzschu/a-shell), o `pip` de lá só instala pacote Python puro e a escrita é só em `~/Documents`, `~/Library` e `~/tmp` — por isso o programa não pede dependência nova com extensão C e resolve as pastas para dentro de `~/Documents`. Rode `qobuz-dl doctor` para ver o que está disponível.

*Execute o programa usando:* `python -m qobuz_dl`

<a name="opcao-c-docker"></a>

### Opção C: 🐳 Uso com Docker (NAS e Servidores Caseiros)

A imagem Docker já traz tudo pronto (Python, FFmpeg e os extras de capas, velocidade, letras e análise). O `docker-compose.yml` do projeto automatiza as partes que mais dão erro: permissões das pastas, Keyring e pasta de download. **Use sempre o Compose**; não é preciso criar nenhum arquivo de configuração antes, porque o assistente do próprio programa abre na primeira execução.

#### Passo 1: Instalar o Docker

| Sistema | O que instalar |
|:--- |:--- |
| Windows e macOS | [Docker Desktop](https://docs.docker.com/desktop/). Abra o programa e espere o ícone indicar que o Docker está rodando. |
| Linux | [Docker Engine](https://docs.docker.com/engine/install/) com o plugin Compose. Depois rode `sudo usermod -aG docker $USER` e saia e entre na sessão de novo, para usar `docker` sem `sudo`. |
| NAS (Synology, QNAP, Unraid) | Instale o pacote de contêineres do sistema (Container Manager, Container Station ou o Docker do Unraid) e use o terminal por SSH para os comandos abaixo. |

Confirme que funcionou (os dois comandos devem mostrar uma versão):

```bash
docker --version
docker compose version
```

#### Passo 2: Obter os arquivos do projeto

```bash
git clone https://github.com/kaduvercosa/qobuz-dl-ultra.git
cd qobuz-dl-ultra
```

Para o Docker bastam estes dois arquivos, na mesma pasta (a imagem em si é baixada da internet):

```
qobuz-dl-ultra/
├── docker-compose.yml
└── docker/
    └── iniciar.py
```

Todos os comandos seguintes são executados **dentro dessa pasta** (a que contém o `docker-compose.yml`).

#### Passo 3: Primeira execução (configuração guiada)

```bash
docker compose run --rm qobuz-dl dl "https://play.qobuz.com/album/..."
```

Na primeira vez o Docker baixa a imagem (pode levar alguns minutos) e abre o **assistente de configuração**. Responda assim:

O assistente tem 6 etapas (cor de destaque, login, pasta, qualidade, nomes e preferências), uma pergunta por bloco, com resumo no fim. Enter aceita o valor sugerido em todas.

- **Login:** escolha pelo navegador (OAuth), com e-mail + token do navegador (veja [Como obter seu Auth Token](#-como-obter-seu-auth-token)) ou pular e entrar depois com `qobuz-dl login`.
- **Onde guardar o token:** dentro do container, escolha o arquivo `credentials.json` (permissão `600`); o token nunca fica em texto puro no `config.ini`.
- **Pasta de download:** **aperte Enter**. O `iniciar.py` ajusta a pasta automaticamente para `/home/qobuz/QobuzDownloads`, que é a pasta ligada à pasta `musicas` do seu computador.

Terminado o assistente, o download começa. Os arquivos aparecem em `./musicas` e a configuração em `./config`, ambas criadas sozinhas ao lado do `docker-compose.yml`.

> Se o assistente avisar que o login falhou, o token está errado ou expirou. Rode `docker compose run --rm qobuz-dl -r` para refazer a configuração.

#### Passo 4: Uso diário

O comando é sempre o mesmo; só muda o que vem depois de `qobuz-dl`:

```bash
# Baixar um álbum, faixa, artista ou playlist
docker compose run --rm qobuz-dl dl "URL"

# Reescrever as tags da sua biblioteca (sem pasta, usa a pasta de downloads)
docker compose run --rm qobuz-dl tags

# Diagnóstico da instalação (config, bancos de dados, pasta de downloads)
docker compose run --rm qobuz-dl doctor

# Refazer a configuração do zero
docker compose run --rm qobuz-dl -r
```

Dentro do container, a sua pasta `musicas` é sempre `/home/qobuz/QobuzDownloads`. Ao passar caminhos para os comandos, use esse caminho, não o do seu computador. Exemplo: `docker compose run --rm qobuz-dl inspect /home/qobuz/QobuzDownloads/Album/01.flac`.

#### O que acontece automaticamente a cada comando

1. **Serviço `permissoes`:** ajusta o dono das pastas `config` e `musicas` para o usuário da imagem (`qobuz`).
2. **Script `docker/iniciar.py`:** testa de verdade se as duas pastas aceitam escrita; abre o assistente se não houver configuração; e, se necessário, corrige o `config.ini` (desativa o Keyring e aponta a pasta de download para a pasta montada), guardando antes uma cópia em `config/config.ini.bak`.
3. **Seu comando** é executado.

Se algo estiver errado, o processo para com uma mensagem explicando o motivo, em vez de baixar os arquivos para dentro do container, onde seriam perdidos.

#### Permissões: o que precisa estar certo

- **Usuário sem privilégios.** O container não roda como administrador (root). Ele roda como o usuário `qobuz`, normalmente de UID 1000. Para conferir o número real: `docker compose run --rm --entrypoint id qobuz-dl`.
- **As pastas do computador precisam ser graváveis por esse usuário.** O serviço `permissoes` faz isso sozinho. O equivalente manual, caso precise, é:
  ```bash
  sudo chown -R 1000:1000 config musicas
  ```
- **No computador, os arquivos aparecem pertencendo ao UID 1000.** Se você usa outro usuário, pode precisar de `sudo` para editar ou apagar arquivos de `config` e `musicas`. O `config.ini` tem permissão `600`: só o dono lê, já que guarda seu token.
- **Biblioteca antiga de outro usuário.** Por padrão só a pasta `musicas` em si muda de dono (rápido). Se o comando `tags` precisa alterar arquivos que já existiam e pertencem a outro usuário, edite o `docker-compose.yml`: no serviço `permissoes`, troque `chown qobuz:qobuz /home/qobuz/QobuzDownloads` por `chown -R qobuz:qobuz /home/qobuz/QobuzDownloads`. Em bibliotecas grandes isso pode demorar na primeira vez.
- **NAS com SMB/NFS e Docker Desktop.** O `chown` pode não ter efeito. Nesse caso libere leitura e escrita na pasta compartilhada para o usuário usado pelo Docker; o teste de escrita do `iniciar.py` mostra um erro claro se ainda faltar permissão.
- **Fedora, RHEL e CentOS (SELinux).** Se aparecer “permission denied” mesmo com o dono certo, acrescente `:z` ao final das linhas de volume do `docker-compose.yml`, por exemplo `./musicas:/home/qobuz/QobuzDownloads:z`.

#### Usar outras pastas (por exemplo, a pasta de músicas do NAS)

No `docker-compose.yml`, nos **dois** serviços (`permissoes` e `qobuz-dl`), troque só o começo das linhas de volume (o que vem antes dos `:`):

```yaml
volumes:
  - ./config:/home/qobuz/.config/qobuz-dl
  - /volume1/musica:/home/qobuz/QobuzDownloads
```

O que vem depois dos `:` **não muda**.

#### Atualizar e fazer backup

```bash
docker compose pull          # baixa a imagem mais nova
cp -r config config-backup   # backup da configuração (contém seu token)
```

#### Usar uma imagem construída do seu código

```bash
docker build -t qobuz-dl-ultra:local .
```

Depois, no `docker-compose.yml`, troque `ghcr.io/kaduvercosa/qobuz-dl-ultra:latest` por `qobuz-dl-ultra:local` nas duas linhas `image:`.


#### Solução de problemas

| Mensagem ou sintoma | Causa e solução |
|:--- |:--- |
| `Sem permissão para gravar em ...` | A pasta do computador não aceita escrita do usuário `qobuz`. Veja a seção de permissões acima. |
| `O assistente precisa de um terminal` | O comando foi rodado sem terminal (por exemplo, com `-T` ou por agendador). Rode uma vez normalmente para configurar. |
| `401 Unauthorized` | Token inválido ou expirado. Rode `docker compose run --rm qobuz-dl -r` e informe um token novo. |
| `O config.ini existe, mas sem o token` | O arquivo foi copiado de outra máquina com Keyring. Rode `docker compose run --rm qobuz-dl -r`. |
| Os arquivos não aparecem em `musicas` | Pasta de download fora da pasta montada. O `iniciar.py` corrige sozinho; rode `docker compose run --rm qobuz-dl doctor` para conferir. |
| `docker: command not found` ou `Cannot connect to the Docker daemon` | O Docker não está instalado ou não está rodando (abra o Docker Desktop ou inicie o serviço). |

> **🔒 Segurança:** o `config/config.ini` contém seu token de acesso em texto puro (protegido apenas pela permissão `600`). Nunca envie a pasta `config` para o GitHub nem a compartilhe. Acrescente `config/` e `musicas/` ao seu `.gitignore`.


### ⚙️ Configuração e Caminhos Personalizados
Se você deseja definir uma pasta de download personalizada, pode editar seu arquivo `config.ini` e usar a chave `directory`. Caminhos absolutos e o operador `~` são totalmente suportados! No iOS/a-Shell, `~/...` e caminho absoluto dentro do container do app sem `/Documents` resolvem para dentro de `~/Documents` preservando as subpastas (a raiz do container não é gravável); pasta externa do iCloud/Arquivos fica onde está. Se o `directory` gravado for de um container antigo do a-Shell (UUID trocado ao reinstalar) com sufixo `Documents/...`, ele é regravado uma vez como `~/Documents/...` e o aviso de destino indisponível some; destino externo indisponível é preservado. `directory` vazio ou `/` é recusado com erro claro.

Antes de baixar, o programa cria a pasta escolhida se ela ainda não existir e testa se pode gravar nela. Se o destino configurado ou passado com `-d` estiver realmente inacessível (por exemplo, iCloud indisponível), o download usa o default canônico do resolvedor de biblioteca: `Qobuz Downloads` no diretório de trabalho do processo em outros sistemas; no iOS/a-Shell, normalmente `~/Documents/Qobuz Downloads`, conforme as regras existentes do resolvedor para `QOBUZ_DL_IOS_HOME`. A tela informa a causa e o caminho efetivo. Esse fallback vale só para a operação atual: o valor original de `directory` no `config.ini` não é alterado. Se nem o default puder ser usado, o download para com uma mensagem explícita em vez de gravar em outro lugar.

Esse fallback é decidido antes de iniciar a operação; se ocorrer uma falha local de disco depois que o álbum já começou (por exemplo, `ENOSPC` após gravar chunks), a faixa para com o erro e seu `errno`, sem tentar o modo segmentado, reduzir a qualidade ou migrar/recomeçar o álbum em outra pasta. Isso evita dividir o estado do mesmo álbum entre destinos. Corrija ou libere o armazenamento e rode novamente o mesmo comando/destino para retomar pelo mecanismo normal de faixas concluídas; arquivos temporários incompletos não são promovidos como faixas concluídas.

Para escolher as preferências mais usadas sem editar o arquivo manualmente, execute `qobuz-dl config preferencias`. O menu agrupa opções de downloads, biblioteca e nomes, playlists, tags/letras/capas e interface. Você pode revisar as alterações e confirmar antes de gravar; sair com `q` descarta tudo. Formatos personalizados e opções avançadas continuam disponíveis com `qobuz-dl config set`. Ao trocar uma opção, o painel mostra `Antes` (o valor que o programa realmente usava, inclusive vindo de chave antiga como `default_folder`/`no_fallback` ou da seção `[DEFAULT]`) e `Agora` (o valor gravado).

A cor de destaque (`accent_color`) aceita nome de cor básico em inglês ou português (`red`, `vermelho`, `azul`, `green`, `amarelo`...) ou o RGB `R;G;B` (ex.: `255;0;0`): `qobuz-dl config set accent_color red` grava `255;0;0` no arquivo, e um nome escrito à mão no `config.ini` também é aplicado. Valor que não é cor não bloqueia nada (nem o login): o programa usa a cor padrão, avisa uma vez no início e o `doctor` mostra o problema como aviso.

> **Chaves de configuração unificadas:** valem também os nomes canônicos compartilhados com o tidal-dl-ultra (`quality`, `directory`, `allow_quality_fallback`, `save_lrc`, `lyrics`, `save_cover_file`); os nomes antigos (`default_quality`, `no_fallback`, `no_lrc_files`, `no_cover`...) continuam sendo lidos, então nenhum `config.ini` precisa mudar. `qobuz-dl config get quality` devolve o valor mesmo se o arquivo só tiver `default_quality`, e `delay` no config.ini define a espera entre faixas (a flag `--delay` manda).

> **💡 Dica para usuários que estão atualizando:** Para acessar as opções de configuração mais recentes (como `embed_lyrics` e `multi_value_tags`), basta executar `qobuz-dl -r` para redefinir e gerar um novo arquivo `config.ini`, ou adicioná-las manualmente na seção `[qobuz]`.

```ini
[qobuz]
directory = ~/Music/Qobuz_Lossless

# Defina como 'true' em servidor headless (NAS/Docker/WSL) para guardar o
# token em credentials.json (0600) em vez do Keyring do SO. No a-Shell o
# padrão já é 'true' (não há Keyring lá). O token nunca fica no config.ini.
disable_keyring = false

# Defina como 'true' para restaurar substituições clássicas de caracteres ASCII (ex.: substituir '/' por '-')
legacy_charmap = false

# Defina como 'true' para desativar a geração de arquivos .lrc externos (as letras serão incorporadas apenas nas tags FLAC/MP3)
no_lrc_files = true

# Defina como 'true' para desativar estritamente tags de volume ReplayGain para reprodução bit-perfect em hardware
no_replaygain_tag = true

# Defina como 'true' para desativar a gravação da tag não padrão "QOBUZ ALBUM URL" nos arquivos
no_album_url_tag = true

# Defina como 'true' para desativar a extração de metadados de música clássica
no_conductor_tag = true
no_ensemble_tag = true
no_work_tag = true

# Defina como 'true' para não gravar créditos de produção (LYRICIST, PRODUCER, MIXER, ENGINEER, ARRANGER)
no_credits_tag = true

# Defina como 'true' para gravar os IDs do MusicBrainz (MUSICBRAINZ_TRACKID, MUSICBRAINZ_ALBUMID,
# MUSICBRAINZ_ARTISTID). So grava quando titulo, versao, album e artista conferem; custa cerca de 1 s
# por faixa. Tambem pode ser ativado por download com a flag --musicbrainz
musicbrainz = true
```

> Cache persistente do MusicBrainz (opt-in): com a variável de ambiente `QOBUZ_DL_MUSICBRAINZ_CACHE=1`, as respostas válidas ficam guardadas entre execuções (positivas por 90 dias, sem correspondência por 7 dias; erro de rede nunca é guardado), evitando repetir a consulta de ~1 s por faixa já conhecida. `QOBUZ_DL_MUSICBRAINZ_CACHE_PATH=caminho` escolhe o arquivo e também liga o cache. Sem a variável, o comportamento é o de sempre.
*(Nota: Se você estiver atualizando de uma versão anterior, a chave legada `default_folder` ainda é totalmente suportada para compatibilidade retroativa.)*

> **🔒 Nota de Segurança:** o login (token, `genius_token`, senha) fica no Keyring do sistema ou, com `disable_keyring = true` (padrão no a-Shell), em `credentials.json` com permissão `0600` ao lado do `config.ini` — o mesmo modelo do tidal-dl-ultra. Segredo antigo em texto puro no `config.ini` migra sozinho na primeira execução (com backup redigido `config.ini.bak-migracao`) e sai do arquivo. `qobuz-dl login` entra pelo OAuth (`login --manual` cola o token do Web Player), `qobuz-dl user` mostra a conta e `qobuz-dl logout` apaga o login salvo neste aparelho. Nunca compartilhe o `credentials.json`.

### 🔑 Como obter seu Auth Token
Como o Qobuz bloqueou logins diretos por senha para aplicativos de terceiros, você precisa fornecer o Token de Autenticação do seu navegador durante a configuração inicial. Veja como encontrá-lo facilmente:
1. Abra o [Qobuz Web Player](https://play.qobuz.com) no seu navegador e faça login.
2. Pressione `F12` para abrir as Ferramentas de Desenvolvedor (Developer Tools).
3. Vá para a aba **Application** (Chrome/Edge) ou **Storage** / **Armazenamento** (Firefox).
4. Na barra lateral esquerda, expanda **Local Storage** (Armazenamento Local) e clique em `https://play.qobuz.com`.
5. Na lista de chaves, procure por **`localuser`**.
6. Na parte inferior do painel (ou expandindo o valor JSON), localize a string **`token`**.
7. Abra o terminal e force o assistente de login executando `qobuz-dl -r` (ou `--reset`). Quando o prompt aparecer, selecione o método Auth Token e cole sua sequência alfanumérica!

## 💻 Uso e Exemplos Rápidos

**Ajuda no terminal.** `qobuz-dl` (sem argumentos) e `qobuz-dl -h` abrem a tela inicial, com os comandos, as flags globais e um início rápido. Para um comando específico use `qobuz-dl <comando> -h` (por exemplo `qobuz-dl dl -h`): a ajuda vem nos mesmos painéis da tela inicial — **Uso** (com um exemplo pronto),  

**Argumentos** e **Opções**. Nos comandos de download (`dl`, `search`, `lucky`) as opções vêm separadas por assunto, na ordem em que você as usa (busca → qualidade → pastas e nomes → letras → tags → créditos, depois capa, discos e saída), e cada opção fica separada da seguinte por uma linha horizontal. A ajuda do `dl`/`search` termina com um painel  

**Chaves de formato** que lista as variáveis aceitas por `-ff`, `-fbff` e `-tf`. O layout se adapta à tela: com 96 colunas ou mais as opções ficam em duas colunas; em telas estreitas (celular, a-Shell no iPad em pé) viram cartões empilhados e nenhuma linha passa da largura. Sem cores quando a saída não é um terminal (por exemplo `> ajuda.txt`).

**Mesmo visual do tidal-dl-ultra.** Todos os modos usam o desenho único do núcleo `ultra-core`: painel de 72 colunas, `Rótulo: valor` com só o rótulo/comando na cor de destaque (`accent_color`) e explicações na cor padrão do terminal, bloco por item (`[+]`/`[-]`/`[!]`), resumo explicado e comando sugerido em destaque — inclusive no a-Shell, onde a largura se adapta sem estourar a tela. O resumo final do download segue o mesmo desenho: itens resumidos (primeiros 5 + `… e mais N faixas`, falhas e puladas sempre todas), qualidade e diagnóstico em frase única e decimais com vírgula. Sem login, o programa mostra uma linha limpa e sugere `qobuz-dl login`, sem traceback.

**Um índice só para disco e faixa.** Em todo o download -- árvore de faixas, barra de progresso (inclusive no paralelo) e resumo final -- cada faixa mostra o mesmo índice, sempre com zero à esquerda: álbum de um disco `[01/03]`, álbum com vários discos `[01.01]` (disco.faixa), faixa avulsa `[03/12]` quando o total do álbum é conhecido (`[03]` sem total) e playlist `[01/20]` (posição na playlist, com o total). Nome de arquivo, pastas por disco, tags e tracklist continuam como estavam.

**Qualidade real em tudo.** A qualidade mostrada é sempre a real de cada faixa (probe do arquivo ou stream entregue), nunca o teto do nível configurado: o cabeçalho mostra `pedido → real` (ex.: `24b/192kHz → FLAC 24bit/96kHz · 3 faixas`), só a qualidade real entregue depois da setinha, o resumo agrupa por qualidade com contagem e a pasta termina com bits e taxa — `[FLAC 24/96]` uniforme, `[FLAC 24/192 · 24/96]` misto. Playlist não leva qualidade na pasta. Sem fonte confiável, o programa diz `qualidade desconhecida` em vez de inventar.

**Tags sem apagar o que já existe.** Regravar tags nunca apaga um valor existente com vazio — só substitui quando há valor novo (numeração, capa e linhas suas no comentário são preservadas). As exceções são deliberadas: `EXPLICIT`/`COMPILATION` somem quando a faixa não é explícita/coletânea, e desligar uma tag com `--no-*-tag` (ou no `config.ini`) remove essa tag do arquivo.

```text
qobuz-dl dl [opções] <URL_OU_ARQUIVO>
qobuz-dl lucky [opções] <BUSCA>
qobuz-dl tags [opções] [PASTA]
qobuz-dl scan [opções] [PASTA]
qobuz-dl inspect [opções] [ARQUIVO_OU_PASTA]
qobuz-dl <comando> -h        # ajuda completa do comando
```

**Inspecionar uma faixa.** `qobuz-dl inspect` mostra tudo sobre um arquivo de áudio local, em seções: dados técnicos (codec, qualidade, bitrate real, encoder, assinatura MD5 do FLAC), tags agrupadas por assunto (identificação, faixa e disco, códigos, IDs do Qobuz, ReplayGain — o que não couber vai para "Outras tags", nada some), o painel `COMMENT` destrinchado (cada parte do comentário na sua linha, com o rótulo em `accent_color`: Fonte, Qualidade, Hi-res, Duração, Tipo, Lançamento, Trk ID, capa, letra e notas), capas embutidas (tamanho, se é quadrada), letras (embutida, sincronizada, `.lrc` ao lado), um diagnóstico com os mesmos avisos do `tags --report`, a checagem de autenticidade e o painel `LINKS` fechado. Nos dois painéis, cada link (faixa/álbum/artista do Qobuz e Apple Music) tem o rótulo numa linha e a URL quebrada visualmente para a linha de baixo dentro do retângulo — sem vazar da borda e sem alargar o painel: cada pedaço é um link OSC 8 com o endereço inteiro e o mesmo id, então tocar/clicar em qualquer pedaço abre o endereço inteiro, é um link só. Sem cor/TTY (`NO_COLOR`, pipe), cada URL sai inteira em texto puro, pronta para copiar. Funciona com FLAC, MP3, M4A/ALAC, Ogg Vorbis e Opus.

```bash
qobuz-dl inspect                              # abre o navegador na pasta do config.ini
qobuz-dl inspect ~/Music/faixa.flac           # direto, sem navegador
qobuz-dl inspect ~/Music/faixa.flac --completo  # + integridade e volume/pico (ffmpeg)
qobuz-dl inspect ~/Music/faixa.flac --sem-espectro  # sem a análise espectral (mais rápido)
qobuz-dl inspect ~/Music/Album --resumo       # uma entrada por faixa + totais da pasta
qobuz-dl inspect ~/Music/faixa.flac --json    # só JSON, para scripts
qobuz-dl inspect ~/Music/faixa.flac --comparar  # o que o `tags` mudaria (simulação; precisa de login)
qobuz-dl inspect ~/Music/faixa.flac --abrir qobuz   # abre o link da faixa no app (album, artista, apple, apple-album)
```



**Sincronização Bidirecional de Playlist:**
*(Dica: Adicione `-y` para ignorar os avisos de confirmação. A flag `-d` opera com segurança, criando automaticamente uma subpasta para a playlist).*

```
python -m qobuz_dl sp "URL" -d "C:\Caminho\Para\Pasta\Local\Da\Playlist"
```

**Explodir Playlists em Álbuns:**
Por padrão, as playlists são baixadas em uma única pasta plana. Use esta flag se você usa playlists como uma “ferramenta de descoberta” e deseja que o mecanismo encaminhe dinamicamente cada faixa para sua respectiva pasta de álbum original, com sua arte de capa específica e metadados originais da faixa.

```
python -m qobuz_dl dl "URL_DA_PLAYLIST" --playlist-as-albums
```

**Download em Massa / Lote (Retomada Inteligente):**
Tem uma lista enorme de lançamentos para baixar? Crie um arquivo de texto comum (ex.: `list.txt`), cole suas URLs do Qobuz **e do Last.fm** nele (uma por linha) e passe-o para o mecanismo. O analisador inteligente baixará automaticamente seus links do Qobuz e roteará perfeitamente as playlists do Last.fm pelo mecanismo de Fuzzy Matching para processar toda a sua fila de uma só vez!

*Recurso da Edição Ultra:* O arquivo de texto atua como um banco de dados vivo. Assim que um lançamento ou playlist completa é baixado com sucesso, o mecanismo anexa uma tag `[DONE]` ao lado da URL no arquivo. Se sua conexão cair ou você interromper o processo (`CTRL+C`), basta executar exatamente o mesmo comando novamente e o mecanismo pulará instantaneamente os links concluídos, retomando perfeitamente de onde parou.

```
python -m qobuz_dl dl list.txt
```

**Retroativos sem rede e com limite:** `qobuz-dl tags --offline "PASTA"` só normaliza as tags que já estão nos arquivos (número/total, COMMENT na ordem canônica das categorias 01–08 com as link tags derivadas dele e multivalorado conforme `--multi-tags`), sem consultar o Qobuz nem a Apple e sem precisar de login — a capa não é pesquisada. `tags --limit N` e `lyrics --limit N` processam no máximo N arquivos, e `lyrics --force` substitui letras já existentes. `--concurrency N` é alias de `--max-workers N` em todos os comandos, igual ao tidal-dl-ultra.

**`tags` em streaming (na `master` ainda não lançada; a 2.8.3 do PyPI segue como estava):** o bloco de cada arquivo sai com flush assim que a vez dele chega -- também com API, sem esperar o lote fechar -- na ordem certa por álbum (painel `ÁLBUM` uma vez, faixas na ordem dentro dele; quem conclui antes no `--max-workers` espera a vez sem segurar o worker), com índice `[03/16]` da posição no lote. Sem flag de modo, a pergunta tags/capas só aparece em terminal interativo, depois de validar pasta e login; `--quiet`/`--dry-run`/`--offline`/`--report`/JSON/Atalho não perguntam, Ctrl+C/EOF cancela sem gravar (o padrão nunca entra sem Enter) e o vigia de demora fica pausado durante a pergunta. No modo só capas nenhuma tag é regravada: só a imagem e o trecho dela no `COMMENT`. Sem bloco há 5 s, uma linha viva transitória mostra etapa/provedor/tempo (e o teto, quando há, ex.: capa Apple 30 s) e some no bloco seguinte, sem linha permanente de demora; `--quiet`/Atalho/JSON não recebem a apresentação nem a viva.

**Ordenação pelo título/álbum exatos (na `master` ainda não lançada; a 2.8.3 do PyPI segue como estava):** `TITLESORT` é cópia exata do `TITLE` final e `ALBUMSORT` cópia exata do `ALBUM` final, sem código de ordenação próprio — assim "Die On This Hill" ordena na letra D, e não na O (player que trata "Die" como artigo alemão). Vale no download, no `--tag-only` e no `tags` retroativo (catálogo e `--offline`, que corrige código antigo errado/duplicado/legado); desligar o título (`no_track_title_tag`/`no_album_title_tag`) remove o sort junto. `ARTISTSORT`/`ALBUMARTISTSORT` seguem como hoje.

**Filtro por data e só-tags:** `qobuz-dl dl URL --since 2020 --before 2021-06-30` baixa só lançamentos do intervalo (inclusivo nos dois lados; ano isolado vale o ano inteiro; também `since_date`/`before_date` no `config.ini`). `qobuz-dl dl URL --tag-only` reaplica as tags nos arquivos já baixados sem baixar áudio, capa ou letra (ausente pula com aviso).

**Blacklist de Discografia e Modo Anti-Spam:**
Está baixando a discografia completa de um artista, mas quer evitar gastar espaço com versões de Karaokê, Tributo ou Instrumentais? Crie um arquivo de texto (ex.: `blacklist.txt`) contendo as palavras-chave indesejadas (uma por linha) e passe-o para o mecanismo. Ele inspecionará automaticamente cada lançamento e pulará o conteúdo indesejado!
*(Dica: Você pode definir `blacklist = blacklist.txt` no seu `config.ini` para tornar isso automático em cada download).*

```
python -m qobuz_dl dl https://play.qobuz.com/artist/123456 -b blacklist.txt
```

**Modo Anti-Ban Supremo (Camuflagem + Delay):**
Embora o mecanismo mascare nativamente sua pegada digital (Stealth Spoofing) para simular um navegador Chrome real, baixar 100 faixas em 10 segundos ainda é fisicamente impossível para um ser humano e pode acionar banimentos baseados em volume. Use este comando para grandes discografias para desativar o multithreading e adicionar um intervalo forçado entre as faixas, garantindo a máxima segurança para sua conta.

```
python -m qobuz_dl dl <URL> --delay 1
```

**Forçar Encartes e Créditos (Substituição de Configuração):**
Se você definiu `no_credits = true` no seu `config.ini` para manter suas pastas limpas, pode substituir temporariamente esse comportamento para forçar a geração do Encarte Digital e do Tracklist.txt para uma obra-prima específica.

```
python -m qobuz_dl dl <URL> --with-credits
```

**Análise de Múltiplas Tags e Intérpretes:**
Use a flag `--multi-tags` para garantir que faixas complexas com múltiplos artistas e compositores sejam divididas em campos limpos e individuais nas tags de áudio.

```
python -m qobuz_dl dl "URL" --multi-tags
```

**Artistas com vírgula no nome:** nomes como `Tyler, The Creator` ou `Earth, Wind & Fire` são reconhecidos e **não** são divididos em dois artistas (nem com `--multi-tags`). Há uma lista embutida e, além dela, qualquer artista que a API do Qobuz entregue como entrada estruturada com vírgula no nome é protegido automaticamente. Para incluir outros, adicione na seção `[qobuz]` do `config.ini` (separados por `;`):

```ini
artists_with_comma = Tyler, The Creator; Earth, Wind & Fire
```

**Simulação e capa:** `dl --dry-run` resolve e lista o que seria baixado (e o que pularia, com o motivo) sem baixar nem gravar nada. A capa vem da Apple em alta resolução por padrão (`og_cover = true`); com `og_cover = false` no `config.ini`, usa só a capa do Qobuz.

**Modo Apenas Metadados e Encarte:**
Quer completar os metadados da sua biblioteca sem baixar gigabytes de áudio? Este comando busca apenas a arte da capa, gera o encarte com lista de faixas/créditos, baixa os Goodies em PDF oficiais e ignora com segurança todas as faixas de áudio.

```
python -m qobuz_dl dl https://play.qobuz.com/album/qxjbxh1dc3xyb --booklet-only
```

**Modo de Pasta Minimalista (Sem arquivos .lrc externos):**
Baixa o álbum e injeta as letras sincronizadas exclusivamente nos metadados do FLAC/MP3, mantendo suas pastas completamente limpas de arquivos de texto externos.

```
python -m qobuz_dl dl https://play.qobuz.com/album/qxjbxh1dc3xyb --no-lrc-files
```

**Roteamento Avançado de Discografia:**
Salve múltiplos discos de um lançamento em uma única pasta em vez de dividi-los.

```
python -m qobuz_dl dl https://play.qobuz.com/artist/2038380 --multiple-disc-one-dir
```

**Modo Interativo Last.fm (Modo Fun):**
*(Dica: No modo interativo, use `Espaço` para selecionar múltiplos álbuns para baixar de uma vez!)*

```
python -m qobuz_dl fun -l 10
```
**Modo Audiófilo Purista (Sem ReplayGain):**
Baixe uma faixa mantendo o arquivo estritamente bit-perfect, sem gravar quaisquer tags de nivelamento de volume (útil para DSPs e DAPs de hardware).

```
python -m qobuz_dl dl "URL" --no-replaygain-tag
```

### 🎵 Pausas nas letras sincronizadas

Nos trechos instrumentais longos, a letra `.lrc` (e a embutida nas tags) ganha uma linha `♪ ♪ ♪`, para o player não ficar parado no último verso. O símbolo só entra quando **as duas** condições são verdadeiras:

- o Qobuz marcou a pausa na letra (uma linha vazia entre os versos);
- o silêncio real, do fim de um verso ao início do próximo, tem **3 segundos ou mais**.

Ele entra no instante em que o verso anterior termina (o `end` dele) e fica na tela durante todo o silêncio. Se o Qobuz não informar o fim (`end`) do verso anterior, não há como medir a pausa e **nenhum símbolo é gravado**. Só a letra vinda do Qobuz recebe o símbolo; as de Musixmatch, LRCLIB e ByniLyrics ficam como vieram.

**Conferir uma faixa** (no código-fonte, Opção B): mostra cada pausa, se virou símbolo ou por que não, e um resumo. Não baixa áudio nem grava nada.

```
python3 -m tests.manual.ver_pausas_qobuz https://open.qobuz.com/track/104606212
python3 -m tests.manual.ver_pausas_qobuz LINK --so-pausas   # só as pausas
python3 -m tests.manual.ver_pausas_qobuz LINK --min 2       # testa outro mínimo (2 s), só nesta execução
```

**Formato e local da letra (desde a 2.8.3, publicada no PyPI em 2026-12-25).** Dois eixos independentes: `lyrics_format = lrc|ttml|ambos` e `lyrics_location = embutida|arquivo|ambos` (flags `--lyrics-format`/`--lyrics-location` no download e no `lyrics`, escolha no assistente e em `config preferencias`). O padrão é `lrc` + `embutida`: a letra principal continua LRC intercalado com original e tradução no mesmo timestamp (o Neutron mostra uma abaixo da outra), sem campo `LYRICS-<LANG>` duplicado (layout `lyrics_translation_layout = juntas`, o padrão de fato dos players; `separadas` é opt-in -- `LYRICS` só original e `LYRICS-<LANG>` só tradução, sem duplicar, com o aviso de que nenhum player comum lê o campo e a tradução fica invisível na maioria, no Neutron só o original; sidecar `.lrc` continua juntas e TTML leva a tradução no cabeçalho; migrar o já gravado é só com `--force`, juntas removendo só a duplicata exata do campo e preservando alternativa; `lyrics_separate_translation` do núcleo é compatibilidade, layout explícito vence; na `master` não lançada, PyPI 2.8.3 segue como estava). TTML é opcional — embutido no campo `LYRICS_TTML` ou sidecar `.ttml` ao lado, com a tradução no cabeçalho — e `lyrics_word_sync=false` é o padrão em todos os modos (ausência = desligado, linha por linha; `true` explícito preservado só então entrega palavra por palavra quando a fonte oferece, tradução no mesmo timestamp). Destino fora da escolha nunca apaga letra/campo/sidecar existente; valor inválido dá erro claro com os valores aceitos. Config antiga migra sozinha: `lyrics_ttml = true` equivale a `ambos`/`ambos` nos eixos não informados, `lyrics`/`save_lrc` explícitos derivam o local e as flags legadas `--no-lrc-files`/`--no-embed-lyrics` removem o destino correspondente. O retroativo `lyrics` completa sem rede os destinos faltantes da letra já gravada (com `--undo` cobrindo `.lrc`/`.ttml`) e o `organize` leva os dois sidecars junto com a faixa. Na `master` ainda não lançada, esse padrão vale de verdade: `fetch_lyrics` nasce ligado (só `false` explícito desliga), existente monolíngue sobe para a principal bilíngue de timestamps iguais (tradução sincronizada de outra fonte, ou conversão local de TTML/campo separado/sidecar, inclusive no `--force` quando a candidata nova não serve, sem rebaixar) e TTML existente fora da escolha fica preservado.

**Só letras sincronizadas, regra absoluta (na `master` ainda não lançada; a 2.8.3 publicada no PyPI em 2026-12-25 segue como estava).** Plain nunca é gravada, em nenhuma hipótese: download direto, fila/`retry`/delegado (pela config do programa dono), retroativo `lyrics`/`--force`, `watch`, existente, sidecar `.lrc`/`.ttml`/`.txt`, campo de tradução e `UNSYNCEDLYRICS`. `only_synced_lyrics=false` antigo no `config.ini` e `--no-only-synced-lyrics` legado (aceito, sem efeito) não reabrem plain; `config set`/`config preferencias`/assistente/`doctor` só mostram `true` efetivo. Sem letra sincronizada, nada de letra é gravado e a existente não é apagada/rebaixada; plain existente só sai por upgrade seguro, quando a sincronizada entra no mesmo destino escolhido (destino fora da matriz formato x local fica intocado, e o `tags` sozinho só sinaliza plain apontando o `lyrics`). No LrcRed, identidade forte composta (ISRC/UPC exato + título/versão + artista) vence duração divergente do catálogo (ex.: faixa de 2:12 contra candidata de 2:28); sem identidade forte, a tolerância de duração recusa.

**Letra e capa em paralelo (na `master` ainda não lançada).** A busca externa da letra e a capa rodam junto do download do áudio; no fim só a entrega da letra e as tags esperam por elas, então a letra não soma mais inteira depois do download. `--no-embed-art`, `--no-og-cover` e `--no-lyrics-auto-translation` desligam essas opções só na sessão, mesmo com `true` no `config.ini`.

O idioma gravado é o da letra entregue, detectado do texto: letra em português rotulada EN pelo provedor (ou sem idioma na resposta) sai PT no COMMENT, em `LYRICS_LANG`, no campo `LYRICS-<LANG>` e `pt-BR` no `xml:lang` do TTML (embutido e sidecar); bilíngue EN+PT de verdade continua EN+PT, PT+PT não vira bilíngue, idioma sem evidência fica não identificado (nunca EN chutado, sem `xml:lang`) e candidata de duração divergente da faixa não vence como certa.

**Tradução automática (opt-in).** Desligada por padrão: ligue com `lyrics_auto_translation = true`, `--lyrics-auto-translation` ou no assistente (`Tradução automática: [ Não ] Sim`). Usa o Google Tradutor web não oficial — as linhas da letra são enviadas ao Google — e só entra quando nenhuma fonte traz tradução humana (incl. LrcRed); o COMMENT marca `tradução automática`. O efeito usa o ultra-core 0.10.0 (pin `ultra-core>=0.10.6,<0.11` na 2.8.3 publicada (na 2.8.2 era `>=0.10.5`; na 2.8.1 era `>=0.10.4`); faixa 0.10 desde a 2.8.0); com núcleo anterior fora da faixa nada é enviado e nada quebra -- recurso que depende de núcleo novo degrada sem erro, e o resto do programa funciona igual.

**Corrigir pausas já gravadas.** O `lyrics` normal não mexe numa letra do Qobuz que já está no arquivo. Para refazer só as pausas de uma biblioteca antiga, use:

```
qobuz-dl lyrics --refazer-pausas --dry-run "PASTA"   # simula e mostra o que mudaria
qobuz-dl lyrics --refazer-pausas "PASTA"             # grava
qobuz-dl lyrics --undo                               # desfaz a última execução
```

Ele **não verifica nem regrava tudo**: só olha arquivos cuja letra do Qobuz já tem `♪ ♪ ♪` (os demais passam direto, sem consultar o Qobuz), gera a letra pela regra atual e só regrava quando os tempos dos símbolos mudam. Isso inclui letras gravadas antes com o símbolo no meio do silêncio: o símbolo é movido para o início da pausa. Não insere letras que faltam, não troca letras de outras fontes e não mexe numa letra bilíngue se o Qobuz hoje entrega outro tipo de letra (para isso, use o `lyrics` sem a opção). Vale `--max-workers`. `--resume` e `--incremental` não valem neste modo: ele não grava progresso, para não marcar como "feitos" arquivos que o `lyrics` normal ainda precisa analisar.

A saída é colorida e desliga sozinha com `--no-color`, `NO_COLOR=1` ou ao redirecionar para um arquivo. Para mudar o mínimo de vez, edite `MIN_PAUSE_DURATION_MS` (em milissegundos) em `qobuz_dl/lyrics_engine.py`.

### 📱 Layout do modo interativo (celular, tablet e PC)

A tela interativa adapta tabelas e cartões à largura do terminal (celular, tablet e PC); `--ui` (densidade) e `--layout`/`interactive_layout` (layout do seletor) forçam o modo. A busca canônica é `search` (aliases `interactive`/`i`/`fun`). Detalhes em [`docs/MODO_INTERATIVO.md`](docs/MODO_INTERATIVO.md).

### 🧭 Fluxo e atalhos do modo interativo

Fila sem repetições, menus de retorno, ordenação e revisão antes de baixar: veja [`docs/MODO_INTERATIVO.md`](docs/MODO_INTERATIVO.md#-fluxo-e-atalhos-do-modo-interativo).

### 💾 Verificação de espaço em disco

O espaço livre é conferido antes de cada download (`--no-check-storage` desliga): [`docs/MODO_INTERATIVO.md`](docs/MODO_INTERATIVO.md#-verificação-de-espaço-em-disco).

### ⚡ Cache de metadados e relatórios

Metadados de leitura ficam em cache por 12 h (`QOBUZ_DL_DISABLE_METADATA_CACHE=1` desliga): [`docs/MODO_INTERATIVO.md`](docs/MODO_INTERATIVO.md#-cache-de-metadados-e-relatórios).

### 🗄️ Gerenciamento de Banco de Dados e Biblioteca

Banco de downloads, `--sync-db`, duplicatas, `tags`, `lyrics` e demais comandos de biblioteca: [`docs/BIBLIOTECA.md`](docs/BIBLIOTECA.md). A referência de todos os comandos e opções está em [`docs/COMANDOS.md`](docs/COMANDOS.md).

### 🗂️ Catálogo Local, Scan e Sync de Favoritos (novo na 2.6)

`sync-favorites`, `scan`, `library` e `artists` mantêm um catálogo local (`library.db`): [`docs/BIBLIOTECA.md`](docs/BIBLIOTECA.md#️-catálogo-local-scan-e-sync-de-favoritos-novo-na-26).

**Revisão segura da biblioteca:** `qobuz-dl library review [PASTA]` verifica tags, capas, letras, temporários antigos e pastas vazias sem login, sem rede e sem alterar os arquivos. `--json` imprime todos os achados; `--report` salva HTML/CSV sem sobrescrever um arquivo existente. `--duplicates` ativa a varredura local de duplicatas (pode demorar) e `--catalog` compara com o catálogo local em modo de simulação.

```sh
qobuz-dl library review ~/Music
qobuz-dl library review ~/Music --report ~/review.html
qobuz-dl library review ~/Music --json
```

### 🔔 Eventos em JSON e Hooks pós-download (novo)

Tudo desligado por padrão. Serve para ligar o programa a um painel, a um Atalho do iOS, a um script, ao seu servidor de música ou ao celular, sem interface web.

```bash
# Um evento JSON por linha (faixa, álbum e sessão) num arquivo; "-" usa o stderr
qobuz-dl dl URL --events eventos.ndjson

# Notificação no celular ao fim (ntfy.sh ou o seu servidor)
qobuz-dl dl URL --ntfy meu-topico-dificil-de-adivinhar

# Pedir ao Navidrome/Plex/Jellyfin que reescaneie (só se baixou faixa nova)
qobuz-dl dl URL --rescan navidrome

# Rodar um comando a cada álbum (dados em variáveis QOBUZ_DL_*)
qobuz-dl dl URL --on-complete 'notify-send "$QOBUZ_DL_ARTISTA" "$QOBUZ_DL_TITULO"'
```

Também há `--on-error`, `--on-finish` e `--webhook URL` (POST em JSON, com assinatura HMAC opcional). As mesmas opções existem no `config.ini` e como variáveis `QOBUZ_DL_<CHAVE>`; tokens e senhas ficam ocultos no `qobuz-dl config`. No a-Shell (iOS) os comandos `--on-*` não rodam (o sistema não cria processos); `--webhook`, `--ntfy`, `--rescan` e `--events` funcionam.

Formato dos eventos, variáveis, segurança e limites: [`docs/EVENTOS_E_HOOKS.md`](docs/EVENTOS_E_HOOKS.md). Modelo comentado do `config.ini`: [`docs/config.example.ini`](docs/config.example.ini).

### 📲 Baixar por um Atalho do iOS (a-Shell "Execute Long Command")

Com `--atalho`, o download roda no **Execute Long Command** do a-Shell e avisa cada etapa no banner do iOS em telas de até 32 caracteres (progresso escalonado desde a 2.8.1; ordem total no paralelo desde a 2.8.2 (publicada no PyPI em 2026-12-25): cada item — faixa ou vídeo, mesma numeração geral `[NN/TT]` — sai passo a passo e completo antes do seguinte, 1 s por tela de nome + etapa inteira em até 32 caracteres — `[01/10] Nome - Download` → Capa → Letra → provedor + sincronizada numa tela só (`LRCRED - sincronizada`; com tradução, `Musixmatch sync/tradução`) → Tags → Pronta/Falha — sem intercalar no paralelo e sem travar o download, nome cortado, % só no Download sequencial, nenhuma etapa descartada por atraso e anel/heartbeat andando enquanto o buffer espera; parcial com nome e motivo, resultado só o resumo total da fila em texto puro, sem barra/aviso/log intermediário). O resumo final nomeia **cada item** como `Artista — Título` (playlist: o nome dela) — faixa avulsa direto (`dl --atalho "LINK"`), álbum, playlist e vídeo delegado, na fila (`adicionar`/`baixar`), no `retry` e no delegado pelo `udl`, em sucesso, parcial, falha ou já existia; faixa avulsa nunca sai só como contagem (`✓ 1 faixa`). Vídeo delegado conta como vídeo (`1 vídeo`, `1 novo`), nunca como faixa — inclusive vídeo dentro de álbum/playlist misto, que conta separado das faixas; o mesmo vídeo repetido em formas diferentes do link (inicial, pendente ou falho do retry) baixa uma vez só e aparece uma vez no resumo, e o destino pedido no item (`-d PASTA`) vai para o programa dono, que monta a pasta artista/álbum dentro dele. **(a partir da 2.8.0.)** Passo a passo, fila de links e solução de problemas: [`docs/IOS_ATALHO.md`](docs/IOS_ATALHO.md). O anel do banner é cumulativo na rodada inteira (fila/`retry`/delegado somam offset, nunca zeram entre links), p/ o a-Shell não rejeitar `done` menor e o iOS não cancelar por timeout (correção na 2.8.1, publicada no PyPI em 2026-12-25).

**Fila única sem o Long Command:** a fila é compartilhada entre Qobuz, Tidal e `udl` — qualquer porta aceita link dos dois serviços. O Atalho só adiciona (`python3 -m qobuz_dl.fila adicionar "LINK"`, Qobuz ou Tidal) e você baixa direto no a-Shell, quando quiser, com `qobuz-dl fila baixar` (o mesmo que `qobuz-dl dl @fila`): esvazia tudo na ordem global, Qobuz nativo e Tidal delegado ao dono. `qobuz-dl adicionar "LINK"` (ou `qdl adicionar`, `python3 -m qobuz_dl adicionar`) é o atalho p/ `fila adicionar`, com a mesma confirmação com nome, `--perfil` gravado no item, flags de download depois do link guardadas no item e `--simular` sem gravar nem consultar o nome; `qobuz-dl fila` lista o que espera; `qobuz-dl retry` (ou `fila retry`, `python3 -m qobuz_dl.fila retry`) baixa de novo só o que faltou/falhou — pendentes intocados, prontas puladas, `--simular` só lista, `retry N` só o N-ésimo falho — e `fila repetir` continua só devolvendo os falhos à fila sem baixar; `fila limpar` e `fila remover` gerenciam os itens.

### 🌐 Perfis, proxy, limite de banda, update e autocompletar (novo)

**Várias contas: `--perfil NOME`.** Cada perfil tem `config.ini`, token e bancos próprios (a fila é única, compartilhada; o perfil fica gravado no item) (o token vai para um item separado do chaveiro). Sem a opção, tudo continua onde sempre esteve (perfil padrão). Na primeira vez que um perfil novo é usado, o assistente de configuração roda só para ele.

```bash
qobuz-dl --perfil trabalho dl "<URL_DO_QOBUZ>"   # usa (ou cria) o perfil "trabalho"
qobuz-dl config perfis                           # lista os perfis e mostra o que está em uso
export QOBUZ_DL_PROFILE=trabalho                 # vale para toda a sessão do terminal
```

Os perfis ficam em `perfis/NOME/`, dentro da pasta de configuração. O nome aceita letras, números, `.`, `_` e `-` (até 32). A pasta de músicas (`directory`) é escolhida no `config.ini` de cada perfil.

**Proxy: `--proxy URL`.** Vale para todas as conexões do programa (download, letras, hooks, fila e `update`). Também vale `proxy = http://host:porta` no `config.ini` e `QOBUZ_DL_PROXY`; precedência: flag > variável > `config.ini` > `HTTPS_PROXY` herdado (a mesma do tidal-dl-ultra). Aceita `http://`, `https://`, `socks5://` e `socks5h://`; SOCKS já vem no núcleo (`httpx[http2,socks]`), sem instalar nada a mais. Senhas no endereço nunca aparecem nas mensagens.

```bash
qobuz-dl --proxy http://127.0.0.1:8080 dl "<URL_DO_QOBUZ>"
```

**Limite de banda: `--limit-rate TAXA`.** Limita a velocidade **total** dos downloads (a soma de todas as faixas em paralelo). Segue o `curl`: `500k`, `2M`, `1.5MiB/s`; número sozinho são bytes por segundo; `0` desliga; o mínimo é 1k. Também vale `limit_rate = 2M` no `config.ini` e `QOBUZ_DL_LIMIT_RATE`. A flag vence a variável, que vence o arquivo.

```bash
qobuz-dl dl --limit-rate 2M "<URL_DO_QOBUZ>"
```

**Paralelismo com fila limitada.** Downloads paralelos, retroativos (`tags`/`lyrics`) e segmentos rodam num número fixo de workers (o seu `--max-workers`) consumindo uma fila limitada, igual ao tidal-dl-ultra: numa playlist ou biblioteca enorme, o programa não enfileira tudo de uma vez nem cria uma tarefa por faixa, então a memória não cresce com o tamanho do lote. Lotes simultâneos dividem o mesmo teto de workers e Ctrl+C continua saindo limpo (130). No terminal, o download paralelo **não ordena nem segura a exibição entre faixas** (master ainda não lançada): `Baixando`/`Concluído` de cada faixa aparecem com flush imediato à medida que acontecem, na ordem em que acontecerem -- faixa travada não trava a tela --, com um branco entre o Concluído do Digital Booklet e o primeiro Baixando, nenhum branco entre blocos de faixa e linha viva única após 5 s sem saída nomeando a espera. A exibição ordenada por álbum continua só no `tags`. Resposta HTTP 200 sem áudio (corpo vazio ou nenhum byte em 30 s) é falha nomeada e retentável com link novo a cada tentativa; se persistir e a qualidade descer, o terminal mostra a setinha com o motivo (ex.: `24b até 96kHz -> 16b/44.1kHz`), nunca em silêncio.

**Menos requisições repetidas.** A capa é buscada uma vez por álbum e reutilizada nas faixas dele — numa playlist, as faixas do mesmo álbum compartilham a mesma busca; faixa avulsa busca só a dela; quando a capa é reutilizada, o terminal avisa uma vez por álbum (`capa reutilizada do álbum`), sem repetir a nota em cada faixa. URLs de download e metadados idênticos pedidos ao mesmo tempo compartilham uma chamada só à API, o stream já obtido não é pedido de novo, e o lote inteiro usa um cliente HTTP só (keepalive entre faixas e álbuns). O `--delay` é uma espera por faixa, sem dupla contagem.

**Atualizar: `qobuz-dl update`.** Confere o PyPI e, havendo versão nova, pergunta antes de rodar o comando certo para o seu tipo de instalação (pip ou pipx). Em Docker, código-fonte e a-Shell ele só mostra o que fazer. `--check` só confere (código de saída 10 se há versão nova), `-y` não pergunta e `--json` imprime o resultado.

**Autocompletar: `qobuz-dl completion bash|zsh|fish|powershell`.** Gera o script a partir dos comandos reais, então comando ou opção nova aparece sozinho. Vale também para o `qdl`.

```bash
eval "$(qobuz-dl completion bash)"     # coloque no ~/.bashrc (zsh: ~/.zshrc, com "zsh" no lugar de bash)
qobuz-dl completion fish | source      # ~/.config/fish/config.fish
qobuz-dl completion powershell | Out-String | Invoke-Expression  # $PROFILE do PowerShell
```

**Cross-platform (a partir da 2.7.12).** Windows, macOS, Linux, iOS/a-Shell e Termux com as mesmas regras do núcleo: orçamento de caminho (total 260 no Windows, componente em 255 bytes, colisão de caixa/NFC-NFD com sufixo), terminal UTF-8/VT, SIGTERM limpo (143), notificação só opt-in (`dl --notificar` ou `notificar = true`), `dl --abrir-pasta`, `hooks exemplos`, `config backup` sem segredos e `library exportar-favoritos`. No Termux, sem pasta configurada o destino é `~/storage/shared/Download/Qobuz Downloads` (rode `termux-setup-storage`; keyring ausente pede `disable_keyring = true`). Detalhes em [`docs/CROSS-PLATFORM.md`](docs/CROSS-PLATFORM.md).

**Lixeira do a-Shell/iOS (na `master` ainda não lançada; a 2.8.3 do PyPI segue como estava).** No iOS/a-Shell, a `.Trash` (`~/Documents/.Trash`) acumula tudo que é apagado e pode passar de vários GB sem o iOS limpar. O programa limpa sozinho, com segurança: no início de `dl`/`fila baixar`/`retry`/delegado e no `doctor`, no máximo 1x a cada 24 h (marcador compartilhado `~/Documents/.ultra-dl/.trash-auto-clean`; espaço livre abaixo de 2 GiB fura o throttle), apaga itens com mais de `trash_retention_days` dias (padrão 7) e, se o total passar de `trash_max_size_mb` (padrão 1024 MB; 0 = sem teto), apaga os mais antigos até caber — item com menos de 1 h nunca é apagado, symlink nunca é seguido (apaga só o link), a pasta `.Trash` fica e erro num item não derruba o comando. `doctor --fix` e `cleanup --apagar` forçam a limpeza; `doctor --dry-run` e a simulação do `cleanup` só reportam o que liberaria; `--force` sozinho nunca apaga. Desligar: `trash_auto_clean = false` no `config.ini` ou `ULTRA_TRASH_AUTO_CLEAN=0`. Fora do iOS/a-Shell é no-op. O `doctor` mostra o item Lixeira (tamanho, itens, automática, retenção, teto e quanto liberou; no `--json`, objeto `trash`).

**Aviso de demora (a partir da 2.8.0).** Nenhuma espera possível fica muda: 0–4 s sem progresso nada aparece; aos 5 s surge uma linha viva (operação, serviço, item, decorrido, tentativa, motivo e próxima tentativa), atualizada 1×/s; espera conhecida de 4 s ou mais (Retry-After/429, cooldown, pausa configurada, limite de banda) avisa de imediato com contagem regressiva; aos 30 s sai uma linha permanente `[!]`, depois no máximo uma por minuto, com fechamento e resumo final das esperas de 30 s ou mais. No paralelo é um aviso agregado, nunca uma linha por faixa; barra sem bytes há 5 s ganha `sem dados há Xs`. Vale para as esperas reais de dentro do download/retry (429, letras e fontes, MusicBrainz, capa, travas/SQLite/fila) e para `organize`, `inspect`, `duplicates`, `cleanup`, `doctor`, reconcile, `tags`, `lyrics`, sync, `watch`, hooks e login (espera do usuário mostra validade, sem permanente). A linha viva é uma só (demora local, esperas do núcleo e etapa inline disputam o mesmo lugar, com um branco antes e respiro só entre blocos/painel -- a permanente substitui a viva na mesma linha, sem branco dentro do bloco, sem salto nem duplicata); no a-Shell/iPad ela aparece mesmo com o stderr sem TTY. Tela estreita do iPhone abrevia sem quebrar e nunca ocupa a última coluna; log redirecionado só recebe linhas permanentes sem ANSI; `--json`/`--progress-json` não recebe texto (só evento estruturado em stderr); `--quiet` cala até 60 s; `NO_COLOR`/`--no-color` tiram a cor (rótulo em `accent_color`, resto na cor padrão); no Atalho do iOS nada de linha nova — o batimento de até 32 caracteres continua sendo a tela; no terminal, download/fila/`retry` não imprimem heartbeat do modo (`[*] processando a fila: aguardando · Ns` intercalado na árvore paralela acabou): heartbeat é só do Atalho, e no terminal quem mostra progresso é a árvore/barra. Nunca token, URL com query/código ou segredo na linha. Sem thread nova (a-Shell): tarefa do laço principal e dormidas em fatias. Na busca da capa Apple a linha viva mostra o teto nomeado (`teto de 30s (cai em Xs)`; a busca inteira tem teto total de 30 s e vencido ele cai p/ a capa da Qobuz avisada, sem travar). Desligar/ajustar: `QOBUZ_DL_DEMORA=off|quiet|json`. A ponte `qobuz_dl/auxiliares/demora.py` delega ao `ultra_core.demora` do ultra-core 0.10.0 (pin `ultra-core>=0.10.6,<0.11` na 2.8.3 publicada; na 2.8.2 era `>=0.10.5`) e mantém reserva local equivalente por detecção de recurso.

**Importar e transportar playlists.** `import-playlist` aceita arquivos TXT/CSV/JSON, links públicos do ListenBrainz e Deezer e links de playlists TIDAL. Use `qobuz-dl import-playlist --dry-run lista.csv` para ver quantas faixas têm correspondência antes de baixar ou criar uma playlist no Qobuz; a prévia não faz nenhuma alteração. Para TIDAL, configure antes um Client ID próprio no portal de desenvolvedores e rode `qobuz-dl tidal-login`; a autorização PKCE pede somente `playlists.read user.read`, e o importador não altera playlists TIDAL. O matching usa ISRC exato quando disponível e depois recorre ao matching existente. Para levar uma playlist Qobuz ao TIDAL Ultra, rode `qobuz-dl export-playlist <URL_QOBUZ> --output mix.ultra.json` e importe o JSON com `tidal-dl import-playlist mix.ultra.json`; o manifesto contém apenas metadados, não áudio ou credenciais. `tidal-logout` remove o token TIDAL deste perfil. Spotify, Apple Music e YouTube não abrem por link sem login: exporte para CSV/JSON e importe o arquivo.

**Variáveis de ambiente.** Os dois programas ultra leem os mesmos sufixos, trocando só o prefixo (`QOBUZ_DL_*` aqui, `TIDAL_DL_*` no tidal-dl-ultra):

| Sufixo | Para quê |
|---|---|
| `_PROFILE` | perfil de conta (o mesmo que `--perfil NOME`) |
| `_IOS_HOME` | pasta base no a-Shell/iOS |
| `_PROXY` | proxy (a flag `--proxy` vence; a variável vence o `config.ini`) |
| `_DISABLE_KEYRING` | `1` = token em `credentials.json` 0600; `0` = keyring (vence o `config.ini`) |
| `_BOX` / `_BOX_WIDTH` | desenho/largura das caixas do terminal |
| `_FILA_DIR` / `_FILA_REDE` | pasta da fila do Atalho / `0` desliga a consulta do nome do link |
| `_STARTUP_TIMING` | `1` registra tempos de inicialização no log |
| `_DEMORA` | `off` desliga o aviso de demora; `quiet` cala até 60 s; `json` só evento estruturado em stderr |
| `_DIARIO_ERROS` | diário que aprende (capa/letras/downloads): `off` desliga, caminho troca o `diario_erros.json`; sem ela vale `ULTRA_DIARIO_ERROS` |
| `_MXM_TRADUCAO` / `_MXM_ISRC` | `off` desliga tradução/ISRC do Musixmatch nas letras |
| `_<CHAVE>` de hooks | ex.: `QOBUZ_DL_WEBHOOK_URL`, `QOBUZ_DL_NTFY_TOKEN` (flag > ambiente > `config.ini`) |

Sem prefixo, valem nos dois: `CONFIG_DIR` (pasta de configuração) e `HTTPS_PROXY`/`ALL_PROXY`. Só daqui (a plataforma impõe): `QOBUZ_DL_APP_ID` e `QOBUZ_DL_FORCE_BUNDLE_REFRESH` (credenciais do Web Player), `QOBUZ_DL_ICLOUD` (atalho `icloud:`), `QOBUZ_DL_ATALHO*` (modo Atalho), `QOBUZ_DL_APPLE_COVER_*` (capa Apple), `QOBUZ_DL_METADATA_CACHE*`/`QOBUZ_DL_DISABLE_METADATA_CACHE`, `QOBUZ_DL_LIMIT_RATE`, `QOBUZ_DL_NO_UPDATE_CHECK` (a checagem em segundo plano; no tidal o `update` é manual), `QOBUZ_DL_SIMPLE_PROMPT` e as de hooks `--on-*`/`--events` (`QOBUZ_DL_EVENTS_FILE`, `QOBUZ_DL_ON_FINISH`...). O núcleo compartilhado também lê `QOBUZ_DL_SQLITE_WAL` e `ULTRA_CORE_MXM_*` nos dois programas.

### 🛠️ Principais Variáveis de Formatação

Você pode personalizar profundamente seu `config.ini` ou usar as flags CLI `-ff` (Formato de Pasta) e `-tf` (Formato de Faixa) usando as variáveis abaixo. Você também pode usar o caractere `/` para criar subdiretórios aninhados automaticamente!

> O nome da pasta e o nome do arquivo usam conjuntos **diferentes** de variáveis (por exemplo, `{label}` só existe na pasta). A lista separada por formato, com receitas, está em [`docs/TEMPLATES.md`](docs/TEMPLATES.md).
>
> Na **pasta**, `{album_artist}` e `{artist}` mostram só o **1º artista principal** (ex.: `Album/Artista A - Disco (2026) [FLAC 24/96]/`, mesmo num disco de Artista A com Artista B); compilação continua `Various Artists` e nome com vírgula (Tyler, The Creator) fica intacto. Tags, créditos, relatório e nome do arquivo continuam com todos os artistas. Pasta que já existe não renomeia sozinha: `qobuz-dl organize --dry-run` mostra antes o que mudaria. Se dois álbuns homônimos (mesmo título e 1º artista, IDs diferentes) calcularem a mesma pasta, o segundo não mistura com o primeiro: ele vai para uma pasta com o ID dele no nome (ex.: `Ao Vivo [123] [FLAC 24/96]/`), conferindo a identidade da pasta existente pela sentinela ou pela tag do álbum. No `organize`, relacionados da faixa (mesmo nome — `.lrc`, `.txt`, `.missing.txt`, `.cue`, `.log`, `.nfo` e capa da faixa, sem importar a caixa) acompanham renomeados junto; relacionados conhecidos do álbum (capa, sentinela, report, booklet, tracklist, playlist) só acompanham quando a pasta inteira do álbum muda, preservando subpastas; desconhecido e lixo de sistema (`.DS_Store`, `Thumbs.db`, `.part`) ficam no lugar, com aviso, mantendo a pasta. Pasta esvaziada pela execução (e pais vazios até, sem incluir, a raiz) é removida; `--dry-run` lista as que sumiriam e as mantidas com o motivo, o resumo separa acompanhantes da faixa e do álbum, e o `--undo` recria as pastas de origem e limpa as de destino que ficaram vazias. Faixa que é link simbólico nunca é movida, e link apontando para faixa que moveria bloqueia o álbum para não quebrar o link (inclusive alvo com caixa/acento grafados diferente no APFS); ativo em subpasta com faixas de vários discos fica com aviso, sem ir para o CD errado, e o undo entre volumes de diário legado restaura o link como link, não como cópia do alvo.

#### 📝 Tabela de Referência de Variáveis Completas

| Categoria / Variável | Descrição | Exemplo de Saída |
| :---| :--- | :--- |
| **Artistas & Compositores** | | |
| `{album_artist}` | O principal artista do álbum (lida com compilações graciosamente). | `Daft Punk` |
| `{artist}` / `{track_artist}` | O artista performático da faixa específica. | `Pharrell Williams` |
| `{album_composer}` | O compositor de todo o álbum/trabalho. | `Thomas Bangalter` |
| `{track_composer}` | O compositor da faixa específica. | `Guy-Manuel de Homem-Christo` |
| **Títulos e Versões** | | |
| `{album}` / `{album_title}` | Título do álbum (inclui versão como “Remasterizado”, se presente). | `Random Access Memories (Deluxe)` |
| `{album_title_base}` | Título do álbum base estritamente *sem* os detalhes da versão. | `Random Access Memories` |
| `{track_title}` / `{tracktitle}` | Título da faixa (inclui versão, se presente). | `Get Lucky (Radio Edit)` |
| `{track_title_base}` | Título da faixa base estritamente *sem* os detalhes da versão. | `Get Lucky` |
| `{version}` / `{album_version}` | Apenas a string da versão. O padrão do nome da faixa é `{track_number}. {track_title_base} ({version}) {explicit}` (sem versão o `()` some, sufixo já no título não duplica, 🅴 por último; formato já salvo no `config.ini` é preservado como escrito). | `Deluxe` |
| `{version_tag}` | Tag de versão inteligente (prepende um traço: ` - Deluxe`). Não deixa espaços de fuga se estiver vazio! | ` - Deluxe` |
| **Números e Datas** | | |
| `{track_number}` | O número da faixa (sempre acolchoado com zero inicial). | `08` |
| `{disc_number}` | O número de mídia do disco (acolchoado com zero inicial). | `01` |
| `{track_count}` | Número total de faixas no álbum. | `13` |
| `{disc_count}` | Número total de discos no álbum. | `1` |
| `{year}` | O ano de lançamento. | `2013` |
| `{release_date}` | A data de lançamento original completa. | `2013-05-17` |
| **Especificações Técnicas** | | |
| `{media_type}` | Tipo de produto bruto extraído da API (capitalizado). | `Album` |
| `{quality_tag}` | Tag inteligente combinando formato e profundidade de bits (fallback MP3 limpo). | `FLAC 24` |
| `{album_url}` | A URL oficial do Qobuz do lançamento. | `https://play.qobuz.com/...` |
| `{bit_depth}` | A profundidade do bit de áudio. | `24` |
| `{sampling_rate}` | A taxa de amostragem de áudio em kHz. | `88.2` |
| `{format}` | O formato de arquivo baixado. | `FLAC` |
| **Metadata & IDs** | | |
| `{release_type}` | Classificação do tipo de lançamento inteligente (`Álbum`, `EP`, `Single`). | `Album` |
| `{explicit}` / `{ExplicitFlag}` | `🅴` se a faixa tem aviso parental (vazio se limpa). Nome do arquivo e `TITLE`/`TITLESORT` levam exatamente um `🅴` como último token se explícita — playlist e multi-disco inclusos, depois de versão/álbum/ID/ISRC/qualidade, independente de template customizado — e nenhum se limpa, mesmo com `🅴`/`[E]` vindo no título da API; `tags` renomeia só o marcador reapontando `.m3u`/`.m3u8`/`.playlist_links.json` conhecidos (não migrável preserva o caminho) e o `--undo` devolve nome, tags e referências. | `🅴` |
| `{album_genre}` | Gênero principal do lançamento. | `Electronic` |
| `{label}` | O nome da gravadora. | `Columbia` |
| `{copyright}` | String de direitos autorais. | `℗ 2013 Daft Life` |
| `{barcode}` / `{upc}` | O UPC/Código de Barras global da versão. | `888837168618` |
| `{isrc}` | O identificador ISRC exclusivo da faixa. | `USSM11302305` |
| `{album_id}` / `{track_id}` | IDs de banco de dados internos do Qobuz. | `123456789` |

#### 💡 Exemplos Práticos

**1. A Estratégia “Arquivo Audiófilo” (Pastas Aninhadas)**
Organiza por Gênero, depois Artista, depois Álbum com especificações técnicas completas:
* `folder_format = {album_genre}/{album_artist}/{album_artist} - {album_title}{version_tag} ({year}) [{bit_depth}B-{sampling_rate}kHz]`
* Saída: `Electronic/Daft Punk/Daft Punk - Random Access Memories - Deluxe (2013) [24B-88.2kHz]`

**2. A Estratégia “Biblioteca Limpa” (Tags Inteligentes de Versão e Conteúdo Explícito)**
Mantém simples, mas adiciona `🅴` somente se explícito e versões sem deixar hifens vazios:
* `folder_format = {album_artist} - {album_title_base}{version_tag} {ExplicitFlag}`
* Saída: `Eminem - The Eminem Show 🅴`

**3. A Estratégia de Faixa “Arquivista”**
* `track_format = {track_number} - {track_title} [{isrc}]`
* Saída: `08 - Get Lucky [USSM11302305].flac`

## 🧪 Desenvolvimento e Testes

Para alterar o projeto: `pip install -r requirements-dev.txt` e `pytest -m "not slow"`. Guia completo (testes, cobertura, qualidade, a-Shell): [`docs/DESENVOLVIMENTO.md`](docs/DESENVOLVIMENTO.md). Para acelerar atualizações, as skills do projeto ficam em [`skills/`](skills/README.md): o específico deste programa aqui e as regras compartilhadas dos programas ultra no ultra-core.

As notas de cada release são geradas pelo workflow reutilizável `changelog.yml` deste repositório (tidal-dl-ultra e ultra-core consomem pinando o SHA completo; o gerador `tools/gerar_changelog.py` é baixado no `job.workflow_sha` do workflow referenciado). A cadeia de IAs do gerador começa pelo provedor muse (Meta Model API, `MODEL_API_KEY`, modelo `muse-spark-1.3`, troca com `CHANGELOG_MODELO_MUSE`); sem esse secret, a cadeia segue como antes (Gemini, Groq, OpenRouter, Mistral, Cerebras, GitHub Models).

## 🔧 Solução de Problemas: Ambientes Headless e Servidores
Se você estiver executando o `qobuz-dl` em um NAS, Docker ou em um sistema Linux headless (como WSL sem daemon de chaveiro de interface gráfica), você poderá encontrar erros `401 Unauthorized` após redefinir a configuração.

**A Solução:**
Ao executar `python -m qobuz_dl -r`, o assistente de configuração agora perguntará: 
`"Disable OS Keyring and save tokens in config.ini?"` (Desativar Keyring do SO e salvar tokens no config.ini?)
Selecione **`yes`** se estiver em um ambiente de servidor ou NAS. Isso ignora o chaveiro do sistema e persiste tokens sem criptografia no `config.ini`. A permissão `0600` restringe o acesso ao usuário atual, mas não criptografa o conteúdo; proteja e nunca compartilhe esse arquivo.

### 🩺 Verificação manual de integridade de áudio

A verificação de integridade por decodificação real pode ser ativada em cada download com `--verify-download` (ou `verify_after_download = true` no `config.ini`). O utilitário manual não é instalado pelo pacote nem incluído na imagem Docker; a partir de um checkout do código-fonte, rode:

O transporte direto de áudio também é finalizado de forma atômica: durante a rede o arquivo fica em `.part`, o tamanho e a resposta HTTP são conferidos e só então o nome final é promovido. Se a conexão cair, o mesmo download tenta continuar por `Range`; um arquivo parcial não aparece como faixa concluída.

```bash
python check_audio.py
```

É interativo: pergunta a pasta de música (sugerindo a do `config.ini` ou o diretório atual), varre as subpastas em busca de arquivos de áudio, e mostra um menu pra você escolher qual inspecionar. Reusa a mesma lógica de `qobuz_dl/utils.py` usada pelo downloader via FFmpeg.

## 🏆 Créditos
* **[vitiko98](https://github.com/vitiko98/qobuz-dl)**: Criador do projeto original.
* **[xwell](https://github.com/xwell/qobuz-dl)**: Pela grande reformulação do mecanismo de tags e integração com os “Goodies”.
* **[catap](https://github.com/catap)**: Pelo patch de download segmentado.
* **JosiahDanger**: Relatórios de bugs e sugestões de recursos.
* **Sorrow446 e DashLt**: O `qobuz-dl` é inspirado no projeto descontinuado Qo-DL-Reborn. Esta ferramenta utiliza o módulo principal de API `qopy`, originalmente escrito por eles.

## ⚠️ Isenção de Responsabilidade (Aviso Legal)
* Esta ferramenta foi desenvolvida para fins educacionais.
* O `qobuz-dl` não é afiliado ao Qobuz.
