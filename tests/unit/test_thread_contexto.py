"""Thread avulsa/pool não herda contexto (canário 3.15t free-threaded).

No free-threaded, thread nova herda o ``contextvars`` de quem cria:
orçamento HTTP de uma operação vazaria p/ sonda/vigia/prazo de nome.
Aqui simulamos a herança rodando a criação dentro de um contexto com
valor posto e conferindo que o alvo enxerga o padrão.
"""

from __future__ import annotations

import contextvars
import threading
from pathlib import Path

import pytest

from qobuz_dl import resilient_http as rh
from qobuz_dl.auxiliares.executores import iniciar_isolada, isolada, thread_isolada
from qobuz_dl.downloads.executors import _PoolIsolado

pytestmark = pytest.mark.unit

RAIZ = Path(__file__).resolve().parents[2]
_VAR: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "teste_thread_contexto", default=None
)


def test_thread_isolada_nao_herda_contexto():
    vistos = []
    token = _VAR.set("da-operacao")
    try:
        fio = iniciar_isolada(lambda: vistos.append(_VAR.get()), daemon=True)
        fio.join(timeout=5)
    finally:
        _VAR.reset(token)
    assert vistos == [None]


def test_orcamento_http_nao_vaza_p_thread_isolada():
    vistos = []
    with rh.http_budget(10):
        fio = thread_isolada(lambda: vistos.append(rh._budget.get()), daemon=True)
        fio.start()
        fio.join(timeout=5)
    assert vistos == [None]
    assert rh._budget.get() is None


def test_isolada_roda_sem_contexto_e_devolve_valor():
    token = _VAR.set("da-operacao")
    try:
        assert isolada(_VAR.get)() is None
        assert _VAR.get() == "da-operacao"
    finally:
        _VAR.reset(token)


def test_pool_isolado_nao_guarda_contexto_entre_tarefas():
    def poe_e_le():
        antes = _VAR.get()
        _VAR.set("da-tarefa")
        return antes

    with _PoolIsolado(max_workers=1) as pool:
        token = _VAR.set("da-operacao")
        try:
            assert pool.submit(poe_e_le).result(timeout=5) is None
            assert pool.submit(_VAR.get).result(timeout=5) is None
        finally:
            _VAR.reset(token)


def test_sem_thread_crua_fora_do_helper():
    achados = []
    for caminho in (RAIZ / "qobuz_dl").rglob("*.py"):
        if caminho.name == "executores.py" and caminho.parent.name == "auxiliares":
            continue
        if "threading.Thread(" in caminho.read_text(encoding="utf-8"):
            achados.append(str(caminho.relative_to(RAIZ)))
    assert achados == []
    assert threading.current_thread() is not None
