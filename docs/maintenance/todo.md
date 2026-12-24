# qobuz-dl-ultra — pendências

> Mantido junto com o `SKILL.md` (ver §11 de lá). A GUI web foi **removida** do projeto em 2026-10-06; este arquivo antes descrevia a GUI e foi reescrito.

## Para decidir / resolver

- [ ] **Quebra de arquivos grandes e funções gigantes:** medido em 2026-12-13, `downloader.py` tem 4.065 linhas, `core.py` 3.905 e `cli.py` 3.594. O bloco de capas Apple e a comparação de títulos já saíram de `utils.py` (agora ~1 mil linhas; ver `apple_cover.py`). Funções a quebrar primeiro: `apple_cover.get_apple_hq_cover` (~1.307 linhas), `core._tui_select` (~1.300 linhas, com funções internas e `nonlocal`; virar uma classe com um `dataclass` de estado), `retro_tagger.process_retroactive_lyrics_async` (~893), `cli.async_main` (~881), `retro_tags.retag_directory` (~749), `downloader._download_and_tag_impl` (~666) e `downloader.download_release` (~651). Seguir extraindo só o que já tem teste e deixar re-exportado para não quebrar imports.

- [ ] **Operações pequenas que ainda rodam no loop** (de propósito, microssegundos): `os.rename`/`os.remove`/`os.makedirs` do downloader e do `retro_tags`, `open()` do arquivo parcial em `http_download._attempt`, `input()` dos assistentes interativos. `shutil.rmtree` também fica síncrono: em thread ele trava no a-Shell (copyfile/copy2 em thread funcionam). Descobrir o motivo num PC/CI antes de tentar de novo. Se algum dia travar em armazenamento lento (iCloud/a-Shell), mover para `to_thread`; o teste-guarda já avisa se algo pesado entrar.
- [ ] **Estado global:** `global` fora do `ui.py` (pools em `executors.py`, `_MB_SEM`, `_history`, cores em `cli.py`; o estado do `ui.py` já virou `ui.estado`). Um objeto de contexto trocaria os globais. Os `except Exception` foram revisados (ver *Concluído*): não há mais o que fazer em massa.
- [ ] **Anotações de tipo:** `mypy .` está limpo e o `mypy-baseline.txt` está vazio (qualquer erro novo derruba o CI). Módulos 100% anotados ficam em `[[tool.mypy.overrides]]` (65 módulos listados em 2026-12-20, de 120 arquivos `.py` em `qobuz_dl/`; já entraram, entre outros, `ui`, `nucleo/core.py`, `downloads/downloader.py`, `api/qopy.py`, `tags/metadata.py`, `auxiliares/inspector.py`, `cli`, `biblioteca/artist_checklist.py`, `letras/lyrics_engine.py`, `cli/commands.py`, `auxiliares/utils.py`, `playlists/playlist_links.py`, `letras/retro_tagger.py` e `downloads/download_utils.py`). Os próximos candidatos são os que concentram funções sem anotação completa, como `tags/retro_tags.py`, `apple/cover.py`, `playlists/sync_playlist.py`, `letras/binilyrics.py` e `ui/interactive_ui.py` (conferir no `pyproject.toml` antes de começar). Fluxo: anotar um módulo, rodar `python3 -m mypy .`, corrigir o que aparecer e só então acrescentá-lo aos `overrides`.
- [ ] **`C901` desligado e `max-complexity = 55`:** reativar a regra e baixar o limite aos poucos, junto com a quebra das funções gigantes.

- [ ] **Filtro por digitação na lista interativa:** não feito junto do layout compacto. Exige condições `~filter_active` em todas as teclas de uma letra (j, k, g, G, r, n, m, b, t, espaço, 1-9…), um binding `<any>` e o remapeamento do índice do cursor para a lista filtrada; só dá para validar com prompt_toolkit real (CI ou `QOBUZ_TUI_REAL=1`).

## Pendências manuais do dono (2026-12-22)

- [ ] Colar `docs/ci-colavel/tests.yml` por cima de `.github/workflows/tests.yml` (ffmpeg só no Ubuntu/Python 3.12; conferir run com passo de ffmpeg só nesse job), `docs/ci-colavel/canary.yaml` em `.github/workflows/canary.yaml` e `docs/ci-colavel/arm64-semanal.yml` em `.github/workflows/arm64-semanal.yml`, conferindo um run verde de cada pelo botão manual (estado em `docs/ci-colavel/README.md`).
- [ ] Rodar Actions → Publicar wiki → Run workflow (branch `wiki-publicacao-temp` atualizada, 17 páginas) e conferir a wiki ao vivo.
- [ ] Validação em aparelho/conta real: toque em link segmentado no iPhone/a-Shell, Windows/macOS/Termux reais e conta Qobuz real.
- [ ] Conferir o PyPI da 2.7.12: a tag e a release `v2.7.12` já foram criadas em 2026-12-22 a partir do commit `4450998`; as tags `v2.7.10` e `v2.7.11` estão queimadas (imutáveis, sem release) e não devem ser recriadas. Se o PyPI ainda não mostrar a 2.7.12, investigar o workflow de publicação da release, sem criar tag nova.

## Concluído recentemente

- [x] Sincronização da 2.7.12 em 2026-12-22: `__version__`, seção `[2.7.12]` do CHANGELOG e cabeçalho do `SKILL.md` alinhados depois de a 2.7.11 falhar nos testes de sincronia de versão; documentação que ainda dizia 2.7.10 (README, funcionalidades, wiki em staging, SKILL.md e este arquivo) corrigida para 2.7.12, pin `ultra-core>=0.9.1,<0.10` mantido sem subir o piso.

- [x] Pendências finais da 2.7.10 em 2026-12-22: devin-ai do PR #89 (reversão do retroativo cobre MP3 só com ID3v1 e FLAC com prefixo ID3, trava pelo caminho do `.lrc` compartilhado FLAC+MP3, sem snapshot verificável não grava) e do PR #90 (álbuns homônimos ganham destino com sufixo de ID após conferir sentinela/tag da pasta existente), CHANGELOG fechado na 2.7.10 (tradução automática e artista principal dentro da seção datada, *Não lançado* vazio) e pin `ultra-core>=0.9.1,<0.10` mantido sem subir o piso, com a degradação documentada. Sem tag/release/PyPI.

- [x] Cross-platform mergeado (PR #82) + CI Windows/macOS verde e correções de caminho do Windows (PR #84) + normalização de `get_track_url` em todos os caminhos (PR #83), mergeados em 2026-12-22 e reunidos na 2.7.10; matriz em PR/push Ubuntu 3.10–3.15 + Windows 3.10/3.13, macOS 3.10/3.13 só semanal/manual. Thread devin do PR #76 resolvida com evidência em 2026-12-22.

- [x] **JUnit XML na matriz inteira do CI:** colado pelo dono em `.github/workflows/tests.yml` em 2026-12-20 (commit `8cbc3be`): `--junitxml` em todos os jobs, artefato `junit-<os>-py<versão>` por job e `codecov/codecov-action@v7` com `report_type: test_results` no lugar da deprecated `test-results-action`.
- [x] Labels do Dependabot resolvidas em 2026-12-24: `dependencies`/`github-actions`/`python` criadas nos três repositórios ultra com cores/descrições consistentes (aqui `dependencies` já existia) e referências de volta ao `dependabot.yml`, em paridade com tidal/ultra-core. Piso/meta de cobertura subiram para **84%** em 2026-12-20 (`pyproject.toml`, `tests.yml` e `codecov.yml` juntos; medido 84,75%).

- [x] Piso de cobertura subido de 60% para **75%** em 2026-12-14 (`fail_under` no `pyproject.toml` e `--cov-fail-under` no `tests.yml`, juntos; medido ~79,4% no a-Shell, meta do `codecov.yml` já era 75%). Mais fracos na medição antiga: `inspect_data.py` (22%, só o CI cobre), `inspector.py` (40%), `cli.py` (50%), `search_prompt.py` (46%), `library_report.py` (54%).
- [x] Dependabot fora do par a-Shell (`exclude-paths` no bloco `pip` do `dependabot.yml`): `constraints-ashell.txt` registra as versões observadas/validadas no a-Shell/iPad, não é manifesto para bump automático (PR #44 fechado por mexer nele em 2026-12-14), e `requirements-ashell.txt` só o referencia via `-c`; excluir só as constraints fazia o run dinâmico pip abortar ("references excluded file"), corrigido em 2026-12-24 excluindo os dois, com teste de regressão. `pyproject.toml`/`requirements.txt` seguem atualizados normalmente.

- [x] `.github/workflows/qualidade.yml` criado em 2026-12-13 (commit `b509f87`, adicionado manualmente pelo dono porque o app do GitHub usado para abrir o PR #22 não tem permissão de Workflows): `vulture --min-confidence 80` em push/PR, toda segunda e manualmente; não bloqueava na criação; **bloqueia desde 2026-12-20** (fatia dos portões; falso positivo vai para a whitelist). A primeira execução passou. O `pip-audit` continua sendo o job `auditoria-dependencias` do `tests.yml`.

- [x] Limpeza apontada pelo Vulture (2026-12-13, PR #22): saíram o parâmetro vestigial `inject_intro` de `lyrics_engine._qobuz_lines_to_lrc`, o `max_length` sem uso de `sync._compute_fingerprint` e os nomes de parâmetros de protocolo/callback sem uso; `tools/vulture_whitelist.py` guarda o falso positivo de `AnyFormattedText`. `vulture` local limpo na confiança 80.

- [x] Layout **compacto** do modo interativo (`interactive_layout`; ver `SKILL.md`). **Falta confirmar no aparelho/CI** a rolagem, as teclas e o desenho real: `tests/unit/test_core_tui_40_colunas.py` (agora também com `compacto`, incluindo "o cursor nunca sai da tela") só roda com prompt_toolkit real.

- [x] `password` e token separados no `config.ini` (`cli._separar_senha_e_token`): um valor com mais de 60 caracteres no campo `password` é tratado como token (formato antigo), migrado para o keyring (ou `auth_token`) e o campo é esvaziado; `cfg.password` guarda só senha de verdade. Testes em `tests/unit/test_senha_e_token.py`.
- [x] 40 colunas: o relatório do `tags` e o do `lyrics` cabem na tela (`ui.wrap_ansi_line`, `ui.emit_wrapped`, `ui.resumo_linhas`; uma palavra maior que a linha, como um caminho, não é partida: vai inteira para uma linha só dela; piso de `ui.report_width()` baixou de 60 para 32 e a coluna de rótulos do resumo passou de 26 para 28 no `tags`, porque "Capas Apple não encontradas" tem 27 caracteres e deslocava o `:`). Testes em `tests/unit/test_largura_40_colunas.py`. **Falta rodar** no seu ambiente `tests/unit/test_core_tui_40_colunas.py` (lista interativa com prompt_toolkit real; é pulado onde ele não existe e no iOS, `QOBUZ_TUI_REAL=1` força).
- [x] `report.html`: já é gerado só na finalização do álbum (`finalize_report`), uma vez por álbum, não por faixa (por faixa só o `.report.json`). Nada a agrupar.
- [x] `except Exception` revisados (212 handlers): nenhum `except:` puro, todo `except BaseException` repropaga (`tests/unit/test_guarda_excecoes.py`), os 5 que só ignoram têm comentário (guarda já existente) e os ~40 restantes são fallbacks de leitura/formatação.

- [x] Estado do terminal em `ui.estado` (`EstadoUI`) em vez de 7 globais em `ui.py`; `ui.redefinir_estado()` e `ui.estado_temporario()` para testes.
- [x] `--json` uniforme (`ui.emit_json`), `doctor --fix`, `docs/COMANDOS.md` gerado do parser (`tools/gerar_referencia.py`) e códigos de saída documentados.
- [x] `tags` usa a mesma caixa "ÁLBUM" (`ui.header`) do `lyrics`; a largura dela vem de `ui.ALBUM_BOX_COLS`.
- [x] Largura do terminal unificada em `ui.raw_width()`/`ui.width()`/`ui.report_width()`; helpers de bloco rotulado (`ui.labeled_lines`, `ui.wrap_indented`) compartilhados por `retro_tagger.py` e `retro_tags.py`. Restam `color.py` (o `ui` importa o `color`, então não dá para importar de volta) e as duas chamadas que precisam da altura (`core.py` e `artist_checklist.py`): criar `ui.raw_height()`.
- [x] Testes duplicados removidos (`regression/test_dependencias.py`, `unit/test_qopy_respx.py`); `httpx` redundante saiu do `pyproject.toml`; CI com delimitador aleatório no resumo de falhas.

- [x] `except` que só fazia `pass`/`continue` agora registra com `logger.debug`/`warning` quando esconderia falha real (token que não saiu do `config.ini` após migrar para o keyring, journal ilegível, tags/capas ilegíveis etc.); os casos intencionais ganharam um comentário com o motivo (as duas rotinas best-effort de `download_utils.py` estão documentadas na docstring e listadas por nome em `tests/unit/test_excecoes_silenciosas.py`), e esse teste falha se aparecer um novo sem comentário.
- [x] Testes em ordem aleatória (`pytest-randomly` no extra `dev`; o CI fixa `--randomly-seed` = número da execução e grava a semente no log). Para reproduzir: `pytest --randomly-seed=N`; para desligar: `pytest -p no:randomly`.
- [x] `CHANGELOG.md` criado (formato Keep a Changelog); atualize a seção *Não lançado* a cada mudança.
- [x] Telas no estilo da tela inicial: `stats`, `inspect` e `library` (scan, status, reconcile, sync-favorites) agora usam painéis (`ui.Painel`); as listagens `library list/missing/history` ficaram em uma linha por álbum de propósito.
- [x] README: bloco `usage:` antigo trocado pela descrição da ajuda em painéis (`qobuz-dl <comando> -h`).
- [x] Varreduras de `sync`, `sync_playlist`, `favorites_sync`, `retro_tags`, cópias do `inspector`/`downloader` e esperas fora do event loop + teste-guarda por AST.
- [x] Letras retroativas em paralelo (`lyrics --max-workers N`, teto 4), relatório sempre na ordem dos arquivos.
- [x] Relatório pós-download e letras retroativas fora do event loop (leitura/gravação, tags e `fetch_and_inject` em thread) + teste de regressão.

- [x] README: `—` e aspas curvas dentro de comandos trocados por `--` e aspas retas (copiar e colar voltou a funcionar).
- [x] Removido o `qobuz_dl/pyproject.toml` duplicado (cópia antiga, divergia em `Pillow`).
- [x] `tests/unit/test_core_interativo_favoritos_e_artista-2026-09-28.py` renomeado para `test_core_interativo_favoritos_e_artista.py` (o arquivo com esse nome estava vazio).
