# Modelos de workflow coláveis

O app do GitHub não grava arquivos em `.github/workflows/` (403, sem
permissão de Workflows), então os workflows que precisam mudar ficam
aqui como modelo, prontos para o dono colar substituindo o arquivo de
mesmo nome em `.github/workflows/` deste repositório
(`kaduvercosa/qobuz-dl-ultra`). Depois de colar, conferir um run verde
na aba Actions antes de afirmar que o workflow existe.

Estado conferido em 2026-12-22 contra a `master` (`1a2e48c`): os nove
modelos originais foram colados pelo dono em 2026-12-22 (commits
`f836271` a `1a2e48c`) e estavam **byte a byte idênticos** aos workflows
ativos de mesmo nome em `.github/workflows/` (sha256 conferido arquivo
a arquivo). Em 2026-12-24, `tests.yml`/`arm64-semanal.yml` ganharam
modelo novo sem `PYTHONUTF8`/`PYTHONIOENCODING` forçados e entrou o
modelo novo `tests-python-novo.yml`: **os três aguardam colagem** e,
até colar e rodar manual uma vez, o ativo continua sendo o antigo
(`tests-python-novo.yml` nem existe no ativo).

| Modelo aqui | Destino | Estado |
| :--- | :--- | :--- |
| `docker.yml` | `.github/workflows/docker.yml` | Colado e idêntico ao ativo: em push na `master` só roda (gate de testes + build/push da imagem) se mudar algo que entra na imagem; sem login no Docker Hub (imagem só no GHCR); cache Buildx `mode=min`. |
| `tests.yml` | `.github/workflows/tests.yml` | **Aguardando colagem (2026-12-24):** modelo sem `PYTHONUTF8`/`PYTHONIOENCODING` forçados, para o Windows provar cp1252 de verdade; até colar, o ativo ainda força UTF-8. Base colada e idêntica ao ativo até essa mudança: ffmpeg + `QOBUZ_REQUIRE_REAL_TOOLS=1` **só no job Ubuntu/Python 3.12** (decisão de 2026-12-22; nos demais jobs, inclusive Windows e macOS semanal/manual, sem ffmpeg e testes com áudio real pulados); sem `pip install --upgrade pip`; job mypy instala só `.[all]` + mypy/baseline/types. |
| `qualidade.yml` | `.github/workflows/qualidade.yml` | Colado e idêntico ao ativo: sem `schedule` semanal (Vulture é estático; gate continua em push/PR/manual), cache pip, concurrency de PR, timeout 15. |
| `ruff.yml` | `.github/workflows/ruff.yml` | Colado e idêntico ao ativo: cache pip, concurrency de PR, timeout 15, checkout sem credencial persistida. |
| `canary.yaml` | `.github/workflows/canary.yaml` | Colado e idêntico ao ativo: abre/reusa issue automática na falha (`issues: write`), e-mail com `continue-on-error`, cache pip, timeout 15. Run manual de conferência ainda não disparado nesta sincronização. |
| `arm64-semanal.yml` | `.github/workflows/arm64-semanal.yml` | **Aguardando colagem (2026-12-24):** modelo sem `PYTHONUTF8`/`PYTHONIOENCODING` forçados. Base colada e idêntica ao ativo até essa mudança: testes semanais em `ubuntu-24.04-arm` / Python 3.13, sem ffmpeg (`QOBUZ_REQUIRE_REAL_TOOLS=0`, mesma regra do `tests.yml`). Run manual de conferência ainda não disparado nesta sincronização. |
| `mypy-baseline.yml` | `.github/workflows/mypy-baseline.yml` | Colado e idêntico ao ativo: o passo de install pula de verdade quando o baseline já existe; quando roda, instala só `.[all]` + mypy/baseline/types. Manual apenas. |
| `pypi.yml` | `.github/workflows/pypi.yml` | Colado e idêntico ao ativo: cache pip, sem upgrade de pip, timeout 15; gate de testes e conferência tag × `__version__` intactos. Só roda em release/manual. |
| `ruff-autofix.yml` | `.github/workflows/ruff-autofix.yml` | Colado e idêntico ao ativo: cache pip + timeout 15. Manual apenas. |

| `tests-python-novo.yml` | `.github/workflows/tests-python-novo.yml` (novo) | **Aguardando colagem (2026-12-24), ainda não ativo:** semanal/manual leve, sem minuto de PR/push; Python 3.15t free-threaded como job normal e 3.16-dev experimental (`continue-on-error`), instalação mínima sem `[all]`, `--only-binary=:all:` no 3.15t e `DeprecationWarning` do `qobuz_dl` como erro. Depois de colar, rodar manual uma vez e conferir. |

Os demais workflows ativos (`changelog.yml`, `publicar-wiki.yml` e
`dependabot-auto-merge.yml`) não têm modelo aqui porque não há mudança
pendente neles: o arquivo ativo em `.github/workflows/` é a fonte.

Ao mudar qualquer workflow no futuro: atualizar o modelo aqui na mesma
fatia, o dono cola por cima do ativo, e a linha de estado desta tabela
só volta a "colado e idêntico" depois de conferir o conteúdo ativo e um
run verde na aba Actions (canário e arm64 pelo botão manual,
`workflow_dispatch`; `pypi.yml` e `publicar-wiki.yml` nunca disparar só
para conferir).
