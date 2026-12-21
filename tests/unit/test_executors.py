"""Testes do pool de threads compartilhado por todo o processo."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from qobuz_dl import executors

pytestmark = pytest.mark.unit


def test_heavy_executor_cria_um_pool_com_o_limite_configurado(monkeypatch):
    monkeypatch.setattr(executors, "_heavy", None)
    monkeypatch.setattr(executors, "_heavy_workers", None)

    pool = executors.heavy_executor(3)
    try:
        assert isinstance(pool, ThreadPoolExecutor)
        # Piso do pós/CPU: nunca menos que max_workers nem que 4 threads.
        esperado = executors.heavy_workers_para(3)
        assert esperado >= 4
        assert pool._max_workers == esperado
        assert executors.heavy_executor_workers() == esperado
    finally:
        pool.shutdown(wait=True)
        monkeypatch.setattr(executors, "_heavy", None)
        monkeypatch.setattr(executors, "_heavy_workers", None)


def test_heavy_executor_nao_cria_outro_pool_ao_mudar_o_limite(monkeypatch):
    monkeypatch.setattr(executors, "_heavy", None)
    monkeypatch.setattr(executors, "_heavy_workers", None)

    primeiro = executors.heavy_executor(2)
    segundo = executors.heavy_executor(8)
    try:
        assert segundo is primeiro
        assert segundo._max_workers == executors.heavy_workers_para(2)
        assert executors.heavy_executor_workers() == executors.heavy_workers_para(2)
    finally:
        primeiro.shutdown(wait=True)
        monkeypatch.setattr(executors, "_heavy", None)
        monkeypatch.setattr(executors, "_heavy_workers", None)


def test_lyrics_executor_tem_teto_proprio_e_nao_e_o_pool_pesado(monkeypatch):
    monkeypatch.setattr(executors, "_lyrics", None)
    monkeypatch.setattr(executors, "_lyrics_workers", None)

    pool = executors.lyrics_executor(5)
    try:
        assert isinstance(pool, ThreadPoolExecutor)
        assert pool._max_workers == executors.MAX_LYRICS_WORKERS == 3
        assert executors.lyrics_executor_workers() == 3
        assert pool is not executors.heavy_executor(5)
    finally:
        pool.shutdown(wait=True)
        monkeypatch.setattr(executors, "_lyrics", None)
        monkeypatch.setattr(executors, "_lyrics_workers", None)


def test_lyrics_executor_respeita_max_workers_menor_que_o_teto(monkeypatch):
    monkeypatch.setattr(executors, "_lyrics", None)
    monkeypatch.setattr(executors, "_lyrics_workers", None)

    pool = executors.lyrics_executor(1)
    try:
        assert pool._max_workers == 1
        assert executors.lyrics_executor(8) is pool
    finally:
        pool.shutdown(wait=True)
        monkeypatch.setattr(executors, "_lyrics", None)
        monkeypatch.setattr(executors, "_lyrics_workers", None)


def test_heavy_workers_para_piso_e_teto():
    # Piso 4 (pós com até 4 faixas), teto 8 pela CPU, max_workers alto manda.
    assert executors.heavy_workers_para(1, cpu_count=1) == 4
    assert executors.heavy_workers_para(3, cpu_count=4) == 6
    assert executors.heavy_workers_para(3, cpu_count=64) == 8
    assert executors.heavy_workers_para(16, cpu_count=4) == 16
