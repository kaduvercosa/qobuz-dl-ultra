---
name: qobuz-dl-ultra
description: Guia de atualização do qobuz-dl-ultra (CLI/TUI em Python para baixar música do Qobuz em FLAC/MP3 com tags, capas Apple, letras, biblioteca local e sincronização). Leia antes de alterar qobuz_dl/, comandos ou flags, login/auth, qualidade, tags, capas, letras, modo interativo, fila, Atalho, testes, CI, Docker ou README deste repositório.
---

# qobuz-dl-ultra - guia de atualização

Camada curta; a memória longa é o [SKILL.md da raiz](../../SKILL.md)
(leia as seções de decisões e armadilhas antes de "consertar" algo que
pode ser proposital) e as regras comuns estão em
[ultra-compartilhado](https://github.com/kaduvercosa/ultra-core/blob/master/skills/ultra-compartilhado/SKILL.md).
Mapa de módulos e comandos em
[arquitetura e comandos](references/arquitetura-e-comandos.md).
Referência de comandos do usuário: [docs/COMANDOS.md](../../docs/COMANDOS.md).

## O que é

Pacote `qobuz-dl-ultra` (import `qobuz_dl`), comandos `qobuz-dl` e `qdl`
(também `python -m qobuz_dl`). Somente terminal: CLI (argparse) + TUI em
tela cheia (prompt_toolkit), sem GUI web. Python >= 3.10 (CI 3.10-3.15),
GPL-3.0-or-later, fork do `qobuz-dl`. Plataformas: Windows, macOS, Linux,
Android/Termux, Docker/NAS e iOS/iPadOS via a-Shell, onde o dono testa.
É o programa de referência da paridade: onde ele já está correto, tidal e
deezer são trazidos até ele, e mudança de desenho aqui obriga auditar os
irmãos e o núcleo.

Confira sempre ao vivo: versão do código (`qobuz_dl/__init__.py`), versão
no PyPI e o que a `master` tem além da tag (na última sincronização,
2.8.3 publicada em 2026-12-25 sobre `ultra-core>=0.10.6,<0.11`).

## Específico do Qobuz (não generalizar para os irmãos)

- **Login/auth**: OAuth e token manual conforme
  [docs/AUTH_OAUTH.md](../../docs/AUTH_OAUTH.md) e
  [docs/API_QOBUZ.md](../../docs/API_QOBUZ.md); token nunca no chat, nunca
  ecoado, guardado em keyring ou `credentials.json` 0600 conforme o
  ambiente (headless/a-Shell). Servidor local de login no navegador é a
  referência que o tidal igualou.
- **Qualidade**: escala própria do Qobuz (FLAC até 24/192 conforme a
  faixa/conta, MP3 como formato), mas o mostrado é sempre o real entregue
  e sondado, por faixa e agregado no misto; teto configurado nunca vira
  promessa na pasta, no painel ou nas tags.
- **Conteúdo**: booklet e créditos, `--native-lang`, metadados de música
  clássica e sincronização de favoritos/playlists são da plataforma;
  biblioteca local (`library.db`, sentinela `.streamrip.json`) é
  compartilhada com o tidal, então mudança de esquema/nome afeta os dois.
- **Letras**: a cascata do núcleo inclui fonte só do Qobuz; formato/local
  e tradução seguem o desenho comum (`lyrics_format` x `lyrics_location`,
  padrão LRC embutida, `lyrics_translation_layout=juntas` padrão
  (principal intercalada mesmo timestamp, padrão de fato dos
  players/Neutron, sem campo duplicado; separadas opt-in com aviso
  -- nenhum player comum lê `LYRICS-<LANG>`, tradução invisível na
  maioria; sidecar `.lrc` juntas, TTML tradução no cabeçalho;
  compat `lyrics_separate_translation`, layout explícito vence;
  migração só `--force`/entrega nova, juntas+force remove só
  duplicata exata preservando alternativa),
  `lyrics_word_sync=false` em todos os modos
  (ausência/exemplo/docs; `true` explícito preservado), só letra
  sincronizada como regra absoluta (plain nunca entra; `false`
  antigo/flag legada sem efeito, upgrade seguro só no mesmo
  destino), `fetch_lyrics` ligado salvo `false` explícito,
  tradução automática opt-in). LrcRed forte composta vence
  duração divergente; sem identidade forte, tolerância recusa. Existente
  monolíngue sobe p/ bilíngue de timestamps iguais (tradução de outra
  fonte ou conversão local em `letras/conversao_lrc.py` de TTML/campo
  separado/sidecar, `--force` inclusive, sem rebaixar nem apagar
  destino fora da escolha); ponte de hierarquia no motor local até
  o núcleo igualar: alvo humana > alvo automática opt-in > EN
  humana (reserva) > outra > monolíngue, antes do rank; padrão
  ausente `pt-BR`, explícito preservado (conta não vence, assistente
  não sobrescreve), existente `es+en` sobe sem `--force`, `--force`
  sem rebaixar e `tags` sinaliza letra fora do alvo.
- **Capas**: adaptadores Apple/iTunes próprios em `qobuz_dl/apple/` sobre
  a base do núcleo; reaproveitamento por álbum/playlist/faixa com aviso
  único, capa personalizada nunca sobrescrita. Busca com teto total de
  30 s (linha viva mostra o teto) e diário que aprende
  (`diario_erros.json`; `QOBUZ_DL_DIARIO_ERROS=off` desliga) p/ capa,
  letras e downloads, sem rebaixar nada e sem pular `--force`; com
  núcleo antigo o teto é imposto localmente e o diário é no-op.
- **Existente incompleto honesto** (master não lançada; PyPI
  2.8.3): existente não prova completude -- auditoria local de
  letras/tags/COMMENT/capa/ordenação, completar sem duplicar nem
  rebaixar, parcial honesto em resumo/sentinela/Atalho/`retry`,
  `[INCOMPLETE]` só sai provado; renderer do núcleo #137 com
  ponte no pin: paralelo SEM ordem entre faixas (Baixando/
  Concluído na hora, flush imediato), um branco Booklet ->
  primeiro Baixando, nenhum entre blocos, viva de espera 5 s;
  ordenação por álbum só no `tags`. Pasta pelo cálculo do
  núcleo ([FLAC 24/48], misto sem prometer teto, organize
  sondando arquivos sem dividir álbum misto).
- **`tags` em streaming** (master não lançada; PyPI 2.8.3): bloco com
  flush quando a vez chega, também com API e em pipe, na ordem certa
  por álbum (painel ÁLBUM uma vez, faixas na ordem dentro dele, quem
  conclui antes espera sem segurar worker; emissão serializada,
  índice `[03/16]`), cabeçalho com respiro 1/1, linha viva só após
  5 s sem bloco (etapa/provedor/tempo/teto, some no bloco; vigia
  geral desligado no comando, sem permanente de 30 s nem resumo de
  esperas), quiet/Atalho/JSON limpos e ponte `limpar_linha_viva` da
  demora local antes de linha permanente. Pergunta tags/capas só em
  TTY sem flag, depois de pasta/login, nunca em
  quiet/dry-run/offline/report/JSON/Atalho; Ctrl+C/EOF cancela sem
  gravar (padrão só com Enter; prompt no iOS lê na thread principal,
  senão some/EOF no a-Shell), inválida repergunta e o vigia pausa
  durante a pergunta. Só capas não regrava tag nenhuma (nem links,
  nem `COVER_SOURCE`): só imagem + trecho dela no COMMENT.
- **Ordenação exata**: `TITLESORT`/`ALBUMSORT` são cópia exata do
  `TITLE`/`ALBUM` final (sem código próprio; "Die ..." ordena na
  letra real), no download, `--tag-only` e `tags` catálogo/offline,
  com legado TXXX/freeform migrado na sessão local e toggle de
  título removendo o sort junto. `ARTISTSORT`/`ALBUMARTISTSORT`
  seguem com nome de ordenação do artista. Na `master` ainda não
  lançada (PyPI 2.8.3 segue como estava).
- **Marcador 🅴 único**: explícita leva exatamente um `🅴` final no
  nome do arquivo (depois dos sufixos de álbum/ID/ISRC, também no
  truncamento/Windows) e no `TITLE`/`TITLESORT` (álbum/faixa/
  playlist/multi-disco, template salvo antigo incluso); limpa não
  mantém `🅴`/`[E]` da API. `organize` idempotente e sem perder com
  só `RATING` ou só `🅴` no `TITLE`; `tags` renomeia só o marcador
  (proteções, dry-run, referências `.m3u`/`.m3u8`/
  `.playlist_links.json` reapontadas e no undo, referência não
  migrável preserva o caminho, plano no diário antes de mover p/
  cancelamento/interrupção, undo conferindo conflito antes das
  tags e retomável), offline reconcilia do arquivo sem
  inventar/rebaixar; existente sem marcador só é adotado com prova
  forte de ID/ISRC e sem ocupar destino reservado por outra faixa.
  Busca/tracklist também `🅴` final (`[E]` só legado, nunca saída
  nova); pasta/COMMENT intactos. Helper
  local fino em `auxiliares/marcador_explicito.py` até o núcleo
  ganhá-lo.
- **Extras opcionais** (`rapidfuzz`, `Pillow`, `numpy`, `cryptography`,
  `keyring`) degradam com aviso claro para o núcleo instalar no a-Shell só
  com Python puro; `cryptography`/`Pillow` sem piso de propósito (só teto <52/<14) e marker
  `sys_platform != 'ios'` onde a roda nova só vem como fonte no iOS.
  Subir piso/major exige provar instalação no a-Shell antes da tag.
- **Docker/NAS** é superfície real deste programa (`Dockerfile`,
  `docker-compose.yml`, `docker/`): mudança de caminho, permissão ou
  credencial se confere também no desenho headless do README.

## Validar

```sh
pip install -r requirements-dev.txt
pytest -m "not slow"
ruff check .
ruff format --check .
```

Guia completo em [docs/DESENVOLVIMENTO.md](../../docs/DESENVOLVIMENTO.md).
Cobertura com piso no `pyproject.toml` e meta no `codecov.yml` (84% na
última sincronização): melhorar com teste de verdade, nunca baixar.
ffmpeg só em 1 job Linux do CI e áudio real só em FLAC/MP3, os formatos
que este programa baixa. Sincronia de versão e docs sem pontuação
inteligente têm teste próprio: rode-os ao mexer em versão, README ou
SKILL.

## Ao entregar

Atualize esta skill se arquitetura/comando/comportamento mudar, o
[SKILL.md da raiz](../../SKILL.md) (seções afetadas + uma linha no
registro de alterações), [README](../../README.md) e
[README.en.md](../../README.en.md) quando visível ao usuário, docs e
fonte da wiki em `docs/wiki/` sem publicar wiki antes do lançamento, e o
[CHANGELOG](../../CHANGELOG.md) na seção "Não lançado". Merge e
publicação seguem os gates da skill compartilhada: merge só com tudo
verde e devin resolvido; tag/release/PyPI/wiki só com decisão do dono,
núcleo primeiro, corpo vazio e changelog automático integral.
