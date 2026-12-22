# Modelos de workflow coláveis

O app do GitHub não grava arquivos em `.github/workflows/` (403, sem
permissão de Workflows), então os workflows que precisam mudar ficam
aqui como modelo, prontos para o dono colar substituindo o arquivo de
mesmo nome em `.github/workflows/` deste repositório
(`kaduvercosa/qobuz-dl-ultra`). Depois de colar, conferir um run verde
na aba Actions antes de afirmar que o workflow existe.

Estado conferido em 2026-12-22 contra a `master` (`d495d4b`, PRs
#84/#83 mergeados):

| Modelo aqui | Destino | Estado |
| :--- | :--- | :--- |
| `tests.yml` | `.github/workflows/tests.yml` | **Já colado e ativo**: modelo idêntico ao workflow ativo (Ubuntu Python 3.10–3.15 + Windows 3.10/3.13 em PR/push; macOS 3.10/3.13 só semanal/manual; resumo robusto; `pip-audit` ignorando só a CVE-2026-137940 do Pillow). Nada a colar. |
| `canary.yaml` | `.github/workflows/canary.yaml` | **Aguardando colagem**: difere do ativo só por abrir/reusar issue automática na falha (`issues: write`) e pelo e-mail com `continue-on-error`. |
| `arm64-semanal.yml` | `.github/workflows/arm64-semanal.yml` (novo) | **Aguardando colagem**: testes semanais em `ubuntu-24.04-arm` / Python 3.13. Enquanto não colar, não há CI arm64 ativo. |

Os demais workflows ativos (`changelog.yml`, `docker.yml`, `pypi.yml`,
`qualidade.yml`, `ruff.yml`, `ruff-autofix.yml`,
`dependabot-auto-merge.yml`, `mypy-baseline.yml` e
`publicar-wiki.yml`) não têm modelo aqui porque não há mudança
pendente neles: o arquivo ativo em `.github/workflows/` é a fonte.

Ao colar `canary.yaml`/`arm64-semanal.yml`, apagar a linha
"Aguardando colagem" desta tabela na mesma fatia e conferir:
canário pelo botão manual (`workflow_dispatch`) e arm64 pelo botão
manual, um run verde de cada.
