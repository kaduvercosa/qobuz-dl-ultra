# Modelos de workflow coláveis

O app do GitHub não grava arquivos em `.github/workflows/` (403, sem
permissão de Workflows), então os workflows que precisam mudar ficam
aqui como modelo, prontos para o dono colar substituindo o arquivo de
mesmo nome em `.github/workflows/` deste repositório
(`kaduvercosa/qobuz-dl-ultra`). Depois de colar, conferir um run verde
na aba Actions antes de afirmar que o workflow existe.

Estado conferido em 2026-12-29 contra a `master`: **todos** os 13
workflows ativos têm modelo aqui, **byte a byte idênticos** aos de
mesmo nome em `.github/workflows/` (conferido arquivo a arquivo,
incluindo `changelog.yml` com artifact, `publicar-wiki.yml`,
`dependabot-auto-merge.yml` os canários `tests-python-novo.yml`
3.15t/3.16-dev e `arm64-semanal.yml` e o chamador
`auditoria-semanal.yml` da auditoria compartilhada do ultra-core
(foco em assincronicidade + novidades deduplicadas em issue única, reutilizável fixado por SHA)). Nenhum modelo aguardando
colagem nesta conferência. Em 2026-12-28 o PR #144 do Dependabot
subiu `dawidd6/action-send-mail` v24 -> v25 só nos ativos
(`canary.yaml` 1x, `tests.yml` 4x) e os modelos ficaram em v24;
sincronizados na mesma data, e a paridade agora é travada por teste
(`tests/unit/test_ci_colavel.py`, igual ao irmão tidal-dl-ultra):
workflow ativo alterado, novo ou removido sem sincronizar o modelo
reprova no CI, inclusive bump do Dependabot que só toca o ativo. O Ruff é um arquivo só desde 2026-12-24:
o antigo `ruff-autofix.yml` foi absorvido pelo `ruff.yml` unificado
(job `conferir` bloqueante em push/PR; job `corrigir` só no disparo
manual com `corrigir: true`) e removido da `master` após o merge da
unificação -- não há mais modelo dele aqui.

| Modelo aqui | Destino | Estado |
| :--- | :--- | :--- |
| `docker.yml` | `.github/workflows/docker.yml` | Colado e idêntico ao ativo: em push na `master` só roda (gate de testes + build/push da imagem) se mudar algo que entra na imagem; sem login no Docker Hub (imagem só no GHCR); cache Buildx `mode=min`. |
| `tests.yml` | `.github/workflows/tests.yml` | Colado e idêntico ao ativo, sem `PYTHONUTF8`/`PYTHONIOENCODING` forçados (Windows prova cp1252 de verdade): ffmpeg + `QOBUZ_REQUIRE_REAL_TOOLS=1` **só no job Ubuntu/Python 3.12** (decisão de 2026-12-22; nos demais jobs, inclusive Windows e macOS semanal/manual, sem ffmpeg e testes com áudio real pulados); sem `pip install --upgrade pip`; job mypy instala só `.[all]` + mypy/baseline/types. |
| `qualidade.yml` | `.github/workflows/qualidade.yml` | Colado e idêntico ao ativo: sem `schedule` semanal (Vulture é estático; gate continua em push/PR/manual), cache pip, concurrency de PR, timeout 15. |
| `ruff.yml` | `.github/workflows/ruff.yml` | Idêntico ao ativo (unificado em 2026-12-24, absorveu o antigo `ruff-autofix.yml`): job `conferir` (nome do check `Ruff lint + format`, só leitura) em push/PR e no disparo manual sem `corrigir`, com `ruff check .` + `ruff format --check .` no repositório inteiro; job `corrigir` só no disparo manual com `corrigir: true` (`ruff check --select I --fix`, `ruff check . --fix`, `ruff format .` e commit automático `style: correções automáticas do Ruff`). Cache pip, concurrency de PR, timeout 15, checkout do `conferir` sem credencial persistida. |
| `canary.yaml` | `.github/workflows/canary.yaml` | Colado e idêntico ao ativo: abre/reusa issue automática na falha (`issues: write`), e-mail com `continue-on-error`, cache pip, timeout 15. Run manual de conferência ainda não disparado nesta sincronização. |
| `arm64-semanal.yml` | `.github/workflows/arm64-semanal.yml` | Colado e idêntico ao ativo, sem `PYTHONUTF8`/`PYTHONIOENCODING` forçados: testes semanais em `ubuntu-24.04-arm` / Python 3.13, sem ffmpeg (`QOBUZ_REQUIRE_REAL_TOOLS=0`, mesma regra do `tests.yml`). Run manual de conferência ainda não disparado nesta sincronização. |
| `mypy-baseline.yml` | `.github/workflows/mypy-baseline.yml` | Colado e idêntico ao ativo: o passo de install pula de verdade quando o baseline já existe; quando roda, instala só `.[all]` + mypy/baseline/types. Manual apenas. |
| `pypi.yml` | `.github/workflows/pypi.yml` | Colado e idêntico ao ativo: cache pip, sem upgrade de pip, timeout 15; gate de testes e conferência tag × `__version__` intactos. Só roda em release/manual. |

| `tests-python-novo.yml` | `.github/workflows/tests-python-novo.yml` (novo) | Colado e idêntico ao ativo: semanal/manual leve, sem minuto de PR/push; Python 3.15t free-threaded como job normal e 3.16-dev experimental (`continue-on-error`), instalação mínima sem `[all]`, `--only-binary=:all:` no 3.15t e `DeprecationWarning` do `qobuz_dl` como erro. Depois de colar, rodar manual uma vez e conferir. |

| `changelog.yml` | `.github/workflows/changelog.yml` | Colado e idêntico ao ativo: workflow reutilizável dono aqui (consumidores pinam o SHA completo; o gerador é baixado no `job.workflow_sha` deste workflow, nunca `github.workflow_sha` do chamador); em tag nova gera as notas (cadeia de IAs começa pelo provedor `muse`, `MODEL_API_KEY`/`muse-spark-1.3`, sem o secret segue a cadeia anterior) e publica o artifact `changelog-<tag>` só com `changelog.md` integral, antes do passo da release. |
| `publicar-wiki.yml` | `.github/workflows/publicar-wiki.yml` | Colado e idêntico ao ativo: publica `docs/wiki/` na wiki e apaga a branch `wiki-publicacao-temp` após sucesso. |
| `dependabot-auto-merge.yml` | `.github/workflows/dependabot-auto-merge.yml` | Colado e idêntico ao ativo. |

Ao mudar qualquer workflow no futuro: atualizar o modelo aqui na mesma
fatia, o dono cola por cima do ativo, e a linha de estado desta tabela
só volta a "colado e idêntico" depois de conferir o conteúdo ativo e um
run verde na aba Actions (canário e arm64 pelo botão manual,
`workflow_dispatch`; `pypi.yml` e `publicar-wiki.yml` nunca disparar só
para conferir).
