[← Voltar ao README](../README.md)

# 🧪 Desenvolvimento e Testes

Esta seção é para quem baixou o **código-fonte** (Opção B) e quer alterar o projeto ou rodar a suíte de testes.

## 1. Instalar em modo editável

```bash
git clone https://github.com/kaduvercosa/qobuz-dl-ultra.git
cd qobuz-dl-ultra
python -m venv .venv && source .venv/bin/activate   # opcional (no a-Shell, pule esta linha)
pip install -r requirements-dev.txt                 # rode dentro da pasta do projeto
```

O `requirements-dev.txt` contém só `-e .[dev]`: instala o projeto em **modo editável** (`-e`: o comando `qobuz-dl` passa a usar esta pasta, então cada edição no código vale na hora, sem reinstalar) junto com o **extra `dev`** (pytest e plugins). O `.` é relativo à pasta atual, por isso o comando precisa ser rodado na raiz do projeto.

Para conferir que deu certo:

```bash
python -c "import qobuz_dl; print(qobuz_dl.__file__)"   # deve apontar para dentro desta pasta
pytest --version
```

| Quero | Comando |
| :--- | :--- |
| Só o que o `pytest` precisa (recomendado) | `pip install -r requirements-dev.txt` |
| Também ruff, mypy, vulture e pip-audit | `pip install -e ".[dev-full]"` |
| Tudo: recursos opcionais + ferramentas de qualidade | `pip install -e ".[all,dev-full]"` |

> O `pip install -e .` sozinho instala só o núcleo (o pip não tem "extra padrão"); por isso o `requirements-dev.txt` existe.
>
> O `hypothesis` (testes de propriedade) fica no extra separado `propriedades` e **não** está no `dev`, porque não instala no a-Shell (o pip tenta compilar com maturin). Sem ele, os mesmos testes rodam com gerador fixo. Em PC: `pip install -e ".[dev,propriedades]"`.

## 2. Rodar os testes

| Quero | Comando |
| :--- | :--- |
| Tudo, como o CI (pula os lentos) | `pytest -m "not slow"` |
| Uma pasta | `pytest tests/ui` |
| Um arquivo | `pytest tests/unit/test_db.py` |
| Testes cujo nome contém uma palavra | `pytest -k playlist` |
| Parar no primeiro erro, saída curta | `pytest -x -q` |
| Ordem fixa (o `pytest-randomly` embaralha a cada execução) | `pytest -p no:randomly` |
| Repetir a ordem de uma execução (a semente aparece no topo da saída) | `pytest --randomly-seed=1234` |
| Em paralelo (PC; não use no a-Shell) | `pytest -n auto` |
| Com cobertura | `pytest --cov=qobuz_dl --cov-report=term-missing` |
| Os 10 testes mais lentos | `pytest --durations=10` |

O `tests/conftest.py` já faz isso por você: usa uma pasta de configuração **temporária** com credenciais inválidas de propósito (os testes nunca tocam no seu `config.ini` nem na API do Qobuz), coloca a pasta do projeto na frente do `sys.path` (o pytest sempre testa o código desta pasta, não uma versão instalada no sistema) e isola os globais de superfície entre testes — vigia de demora no padrão antes/depois de cada teste (quiet/Atalho/JSON/`ativo=False` de um teste não vazam para o seguinte sob o `pytest-randomly`), variáveis reais `QOBUZ_DL_DEMORA`/`ULTRA_CORE_DEMORA`/`QOBUZ_DL_ATALHO` fora da suíte, e assinantes de eventos/`atalho._ATIVO`/anel de progresso/motivo da fila reiniciados. Quem testa o ambiente usa `monkeypatch.setenv` dentro do teste.

## 3. Qualidade do código

```bash
pip install -e ".[dev-full]"
ruff check .
ruff format --check .
mypy qobuz_dl        # mypy 1.15.0, a mesma versão do a-Shell e do CI
```

No CI é um arquivo só, `.github/workflows/ruff.yml`: em push/PR o job
`conferir` roda os dois comandos acima no repositório inteiro
(bloqueante, só leitura). Para corrigir automaticamente, dispare o
workflow **Ruff** manualmente com `corrigir: true`: o job `corrigir`
roda `ruff check --select I --fix` (ordena os imports),
`ruff check . --fix` e `ruff format .`, e commita o resultado na
branch de onde foi disparado.

Versão do Ruff alinhada (2026-12-24): o extra `dev-full` pede
`ruff>=0.17.8`, o `.pre-commit-config.yaml` fixa a rev `v0.17.8`
do `ruff-pre-commit` com os hooks `ruff-check` (`args: [--fix]`)
e `ruff-format`, e o CI instala o Ruff atual sem pin (provado
v0.17.8 na mesma data). No a-Shell nada muda: lá é só o
`requirements-dev.txt` (extra `dev`, sem ruff).

## 4. No a-Shell (iPhone/iPad)

O Eduardo testa os programas ultra pelo a-Shell (Python 3.13 no aparelho
dele), então **toda mudança confere antes a documentação oficial do
a-Shell no GitHub** ([holzschu/a-shell](https://github.com/holzschu/a-shell))
e respeita os limites que ela declara:

- **pip só instala pacote Python puro** — o compilador C do a-Shell não
  gera biblioteca dinâmica que o Python consiga carregar, então nada de
  dependência nova com extensão C nem extra de recurso: use o que já vem
  instalado no a-Shell. Correção nova entra em Python puro, sem
  dependência nova, e roda no Python do a-Shell e no piso do projeto
  (3.10) sem erro.
- **Escrita só em `~/Documents`, `~/Library` e `~/tmp`** — a raiz `~` não
  é gravável no iOS; caminho de config/download precisa resolver para
  dentro de `~/Documents` (é o que o resolvedor de pastas já faz).
- **Sem forks/sockets no WebAssembly** e sem criar processos: hook de
  shell (`--on-*`) não roda no a-Shell; rede e download são do Python.
- Atalhos do iOS usam as ações do a-Shell (**Execute Command** para
  comando curto, **Execute Long Command** para download) — veja
  [`IOS_ATALHO.md`](IOS_ATALHO.md).

Na prática, para desenvolver/testar no aparelho:

- Instale só `pip install -r requirements-dev.txt`; não instale os extras de recursos (use o que já vem no a-Shell).
- Se um teste passar de 30 s, a pilha de todas as threads é gravada em `travamento.txt` (na raiz). Ajuste o limite com `QDL_TESTE_LIMITE_S=60 pytest` (`0` desliga).
- Se o pytest terminar **sem a linha final** de resumo (`N passed in X s`), o processo foi encerrado antes do fim e o resultado não vale: rode `pytest -x -q -p no:randomly` e envie o `travamento.txt`.
