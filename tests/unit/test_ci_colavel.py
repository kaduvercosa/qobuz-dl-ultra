"""Contrato dos workflows coláveis em docs/ci-colavel.

O app do GitHub não grava em `.github/workflows/`, então cada workflow
ativo tem um modelo de mesmo nome em `docs/ci-colavel/`, pronto para o
dono colar. Modelo divergente do ativo é armadilha: colar por cima
reverteria a mudança que só entrou no ativo (foi o que quase aconteceu
com o bump do Dependabot `dawidd6/action-send-mail` v24 -> v25 do
PR #144, que atualizou os ativos e deixou os modelos em v24). Este
teste trava a paridade byte a byte, igual ao irmão tidal-dl-ultra
(`test_ci_colavel::test_todos_os_workflows_ativos_tem_modelo_byte_a_byte`):
workflow novo, removido ou alterado sem sincronizar o modelo reprova
aqui, na hora, e não meses depois numa colagem.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

RAIZ = Path(__file__).resolve().parents[2]
ATIVOS = RAIZ / ".github" / "workflows"
MODELOS = RAIZ / "docs" / "ci-colavel"


def test_todos_os_workflows_ativos_tem_modelo_byte_a_byte():
    """Os 13 workflows ativos têm modelo em docs/ci-colavel idêntico."""
    ativos = sorted(caminho.name for caminho in ATIVOS.iterdir() if caminho.is_file())
    assert len(ativos) == 13, ativos
    for nome in ativos:
        modelo = MODELOS / nome
        assert modelo.is_file(), f"sem modelo colável: {nome}"
        assert modelo.read_bytes() == (ATIVOS / nome).read_bytes(), (
            f"modelo divergente do ativo: docs/ci-colavel/{nome} "
            f"!= .github/workflows/{nome} (sincronize os dois)"
        )


def test_nenhum_modelo_orfao_sem_workflow_ativo():
    """Modelo sem ativo correspondente também é divergência.

    Workflow removido do ativo (ex.: o antigo `ruff-autofix.yml`,
    absorvido pelo `ruff.yml` unificado) não pode sobrar como modelo
    colável, senão uma colagem ressuscita o workflow apagado.
    """
    ativos = {caminho.name for caminho in ATIVOS.iterdir() if caminho.is_file()}
    modelos = {
        caminho.name
        for caminho in MODELOS.iterdir()
        if caminho.is_file() and caminho.suffix in {".yml", ".yaml"}
    }
    assert modelos == ativos, (
        f"modelos órfãos: {sorted(modelos - ativos)}; "
        f"ativos sem modelo: {sorted(ativos - modelos)}"
    )
