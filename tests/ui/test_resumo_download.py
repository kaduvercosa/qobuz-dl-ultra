"""Snapshot do resumo final de download (desenho único, ultra-core 0.7.0).

Cenário do relatório aprovado pelo dono: álbum de 15 faixas, 15/15
baixadas, qualidade uniforme 24-bit/44,1 kHz com diagnóstico, 412 MB,
42,0 s. Em 40 colunas (iPhone/a-Shell) o painel usa terminal-1, itens
resumidos (5 + "… e mais 10 faixas"), qualidade/diagnóstico empilhados
e decimais com vírgula; em 80, painel de 72 e frases na linha do rótulo.
Nada cinza: rótulo + ":" em accent, valor na cor padrão.
"""

import re

import pytest
from qobuz_dl.downloader import dados_resumo

from qobuz_dl import ui

pytestmark = pytest.mark.ui

_ANSI = re.compile(r"\x1b\[[0-9;]*m")

_TITULOS = [
    "Abertura em Maré Alta",
    "Quando a Cidade Dorme Cedo Demais",
    "Sinal Verde",
    "Cartas Que Eu Nunca Enviei Para Você",
    "Meio-Dia no Cais",
] + [f"Faixa {i}" for i in range(6, 16)]


def _resumo(monkeypatch, capsys, colunas, itens=None, diagnostico=None):
    monkeypatch.setattr(ui, "raw_width", lambda *a, **k: colunas)
    monkeypatch.delenv("QOBUZ_DL_BOX", raising=False)
    monkeypatch.delenv("QOBUZ_DL_BOX_WIDTH", raising=False)
    ui.configure(color=False, unicode=True)
    if itens is None:
        itens = [
            {"titulo": titulo, "status": "ok", "qualidade": "FLAC 24-bit/44,1 kHz"}
            for titulo in _TITULOS
        ]
    if diagnostico is None:
        diagnostico = ["15 faixas abaixo do alvo FLAC 24-bit/96 kHz."]
    ui.summary_downloads(
        "DO ÁLBUM",
        "Maré Alta — Edição Comemorativa de Dez Anos",
        15,
        15,
        elapsed=42.0,
        total_bytes=412_000_000,
        **dados_resumo(itens, diagnostico),
    )
    return capsys.readouterr().out.strip("\n")


_ESPERADO_40 = """\
╭─ RESUMO DO ÁLBUM ───────────────────╮
│ Maré Alta — Edição Comemorativa de  │
│ Dez Anos                            │
├─────────────────────────────────────┤
│ Baixadas        : 15/15             │
│ Tamanho baixado : 412 MB            │
│ Velocidade média: 9,8 MB/s          │
│ Tempo total     : 42,0 s            │
│                                     │
│ Itens: 15 faixas                    │
│ • [01/15] Abertura em Maré Alta     │
│ • [02/15] Quando a Cidade Dorme     │
│           Cedo Demais               │
│ • [03/15] Sinal Verde               │
│ • [04/15] Cartas Que Eu Nunca       │
│           Enviei Para Você          │
│ • [05/15] Meio-Dia no Cais          │
│ • … e mais 10 faixas                │
│                                     │
│ Qualidade entregue:                 │
│    FLAC 24-bit/44,1 kHz · 15 faixas │
│ Diagnóstico:                        │
│    15 faixas abaixo do alvo FLAC    │
│    24-bit/96 kHz.                   │
╰─────────────────────────────────────╯"""

_ESPERADO_80 = """\
╭─ RESUMO DO ÁLBUM ────────────────────────────────────────────────────╮
│ Maré Alta — Edição Comemorativa de Dez Anos                          │
├──────────────────────────────────────────────────────────────────────┤
│ Baixadas        : 15/15                                              │
│ Tamanho baixado : 412 MB                                             │
│ Velocidade média: 9,8 MB/s                                           │
│ Tempo total     : 42,0 s                                             │
│                                                                      │
│ Itens: 15 faixas                                                     │
│ • [01/15] Abertura em Maré Alta                                      │
│ • [02/15] Quando a Cidade Dorme Cedo Demais                          │
│ • [03/15] Sinal Verde                                                │
│ • [04/15] Cartas Que Eu Nunca Enviei Para Você                       │
│ • [05/15] Meio-Dia no Cais                                           │
│ • … e mais 10 faixas                                                 │
│                                                                      │
│ Qualidade entregue: FLAC 24-bit/44,1 kHz · 15 faixas                 │
│ Diagnóstico: 15 faixas abaixo do alvo FLAC 24-bit/96 kHz.            │
╰──────────────────────────────────────────────────────────────────────╯"""


def test_snapshot_resumo_40_colunas(monkeypatch, capsys):
    assert _resumo(monkeypatch, capsys, 40) == _ESPERADO_40


def test_snapshot_resumo_80_colunas(monkeypatch, capsys):
    assert _resumo(monkeypatch, capsys, 80) == _ESPERADO_80


def test_falhas_e_puladas_saem_todas(monkeypatch, capsys):
    itens = [
        {"titulo": f"Faixa {i}", "status": "ok", "qualidade": "FLAC 16-bit/44,1 kHz"}
        for i in range(1, 10)
    ] + [
        {"titulo": "Pulada Um", "status": "skipped"},
        {"titulo": "Pulada Dois", "status": "skipped"},
        {"titulo": "Falhou Um", "status": "failed", "erro": "rede caiu"},
    ]
    texto = _resumo(monkeypatch, capsys, 80, itens=itens, diagnostico=[])
    assert "… e mais 4 faixas" in texto
    assert "Pulada Um" in texto and "Pulada Dois" in texto
    assert "Falhou Um" in texto and "rede caiu" in texto


def test_sem_cinza_e_rotulo_em_accent(monkeypatch, capsys):
    monkeypatch.setattr(ui, "raw_width", lambda *a, **k: 80)
    ui.configure(color=True, unicode=True)
    ui.summary_downloads(
        "DO ÁLBUM",
        "Disco",
        1,
        1,
        **dados_resumo(
            [{"titulo": "A", "status": "ok", "qualidade": "FLAC 24-bit/96 kHz"}]
        ),
    )
    saida = capsys.readouterr().out
    # Cinza das notas antigas não volta (a cor do accent em si é do
    # núcleo e tem snapshot lá; aqui o boot de teste nasce sem cor).
    assert "38;5;245" not in saida
    assert "38;5;240" not in saida
    assert "Baixadas:" in _ANSI.sub("", saida)
    assert "Qualidade entregue:" in _ANSI.sub("", saida)
