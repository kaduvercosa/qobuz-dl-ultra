# Modelos de workflow coláveis

O app do GitHub não grava arquivos em `.github/workflows/` (403, sem
permissão de Workflows), então os workflows que precisam mudar ficam
aqui como modelo, prontos para o dono colar substituindo o arquivo de
mesmo nome em `.github/workflows/` deste repositório
(`kaduvercosa/qobuz-dl-ultra`). Depois de colar, conferir um run verde
na aba Actions antes de afirmar que o workflow existe.

Estado conferido em 2026-12-22 contra a `master` (`e92e1b1`):

| Modelo aqui | Destino | Estado |
| :--- | :--- | :--- |
| `tests.yml` | `.github/workflows/tests.yml` | **Aguardando colagem do dono**: modelo novo com ffmpeg + `QOBUZ_REQUIRE_REAL_TOOLS=1` **só no job Ubuntu/Python 3.12** (decisão de 2026-12-22; nos demais jobs, inclusive Windows e macOS semanal/manual, sem ffmpeg e testes com áudio real pulados). O workflow **ativo** ainda é o anterior (ffmpeg em todos os jobs) até o dono colar este modelo por cima dele; modelo mergeado não prova CI novo. Depois de colar, conferir um run: passo de ffmpeg só no Ubuntu 3.12. |
| `canary.yaml` | `.github/workflows/canary.yaml` | **Aguardando colagem**: difere do ativo só por abrir/reusar issue automática na falha (`issues: write`) e pelo e-mail com `continue-on-error`. |
| `arm64-semanal.yml` | `.github/workflows/arm64-semanal.yml` (novo) | **Aguardando colagem**: testes semanais em `ubuntu-24.04-arm` / Python 3.13, sem ffmpeg (`QOBUZ_REQUIRE_REAL_TOOLS=0`, mesma regra do `tests.yml`). Enquanto não colar, não há CI arm64 ativo. |

Os demais workflows ativos (`changelog.yml`, `docker.yml`, `pypi.yml`,
`qualidade.yml`, `ruff.yml`, `ruff-autofix.yml`,
`dependabot-auto-merge.yml`, `mypy-baseline.yml` e
`publicar-wiki.yml`) não têm modelo aqui porque não há mudança
pendente neles: o arquivo ativo em `.github/workflows/` é a fonte.

Ao colar `tests.yml`/`canary.yaml`/`arm64-semanal.yml`, atualizar a linha
"Aguardando colagem" desta tabela na mesma fatia e conferir:
canário pelo botão manual (`workflow_dispatch`) e arm64 pelo botão
manual, um run verde de cada.
