"""Fixture ``httpx_mock`` local, sobre o respx.

O pytest-httpx saiu do extra ``dev`` na auditoria de 2026-12-31: a
série 0.36.x exige ``httpx==0.28.*`` (conflita com o núcleo
``httpx>=0.29,<1``) e a 1.0 exige Python >= 3.11 (o projeto testa
3.10 e roda no a-Shell). O respx já estava no ``dev``, aceita
httpx>=0.25 e Python >= 3.8, então a fixture que os testes de rede
usam (``add_response``/``add_exception``/``get_requests``, fila
sequencial e falha se sobrar resposta ou se vier requisição sem
resposta registrada) mora aqui, sem dependência nova.
"""

import re

import httpx
import pytest
import respx


class _HttpxMock:
    def __init__(self):
        self._fila = []
        self._pedidos = []

    def add_response(self, url=None, json=None, status_code=200, content=None):
        self._fila.append(
            (url, httpx.Response(status_code, json=json, content=content))
        )

    def add_exception(self, excecao, url=None):
        self._fila.append((url, excecao))

    def get_requests(self):
        return list(self._pedidos)

    def _confere_url(self, esperada, pedido):
        if esperada is None:
            return
        if isinstance(esperada, re.Pattern):
            assert esperada.match(str(pedido.url)), (
                f"URL inesperada: {pedido.url} (esperado {esperada.pattern})"
            )
            return
        esperada = httpx.URL(str(esperada))
        assert (pedido.url.scheme, pedido.url.host, pedido.url.path) == (
            esperada.scheme,
            esperada.host,
            esperada.path,
        ) and dict(pedido.url.params) == dict(esperada.params), (
            f"URL inesperada: {pedido.url} (esperado {esperada})"
        )

    def _responder(self, pedido):
        self._pedidos.append(pedido)
        assert self._fila, f"requisição sem resposta registrada: {pedido.url}"
        url, resposta = self._fila.pop(0)
        self._confere_url(url, pedido)
        if isinstance(resposta, BaseException):
            raise resposta
        return resposta


@pytest.fixture
def httpx_mock():
    mock = _HttpxMock()
    with respx.mock(assert_all_mocked=True, assert_all_called=False) as router:
        router.route().mock(side_effect=mock._responder)
        yield mock
    assert not mock._fila, f"respostas registradas não usadas: {len(mock._fila)}"
