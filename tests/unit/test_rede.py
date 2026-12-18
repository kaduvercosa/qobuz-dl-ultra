"""`rede.py`: limite de banda (--limit-rate) e proxy (--proxy)."""

import asyncio

import pytest

from qobuz_dl import rede

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _sem_limite_nem_proxy(monkeypatch):
    rede.definir_limite(None)
    nomes = [rede.ENV_PROXY, rede.ENV_LIMITE]
    for nome in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        nomes += [nome, nome.lower()]
    for nome in nomes:
        # setenv+delenv: o monkeypatch passa a lembrar que a variável não existia
        # e desfaz o que `aplicar_proxy` gravar direto em os.environ.
        monkeypatch.setenv(nome, "x")
        monkeypatch.delenv(nome)
    yield
    rede.definir_limite(None)


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("500k", 500 * 1024),
        ("500K", 500 * 1024),
        ("2M", 2 * 1024**2),
        ("2mb", 2 * 1024**2),
        ("1.5MiB/s", int(1.5 * 1024**2)),
        ("1,5m", int(1.5 * 1024**2)),
        ("  3 G ", 3 * 1024**3),
        ("20000", 20000),
        ("2048 B/s", 2048),
    ],
)
def test_interpreta_taxa(texto, esperado):
    assert rede.interpretar_taxa(texto) == esperado


@pytest.mark.parametrize("texto", [None, "", "  ", "0", "off", "no", "sem", "0k"])
def test_taxa_que_desliga(texto):
    assert rede.interpretar_taxa(texto) is None


@pytest.mark.parametrize("texto", ["rápido", "10x", "-5k", "1.2.3k", "k", "100"])
def test_taxa_invalida_ou_baixa_demais(texto):
    with pytest.raises(rede.RedeErro):
        rede.interpretar_taxa(texto)


def test_formatar_taxa():
    assert rede.formatar_taxa(2 * 1024**2) == "2 MiB/s"
    assert rede.formatar_taxa(1536) == "1.5 KiB/s"
    assert rede.formatar_taxa(500) == "500 B/s"


def test_limitador_enfileira_pela_taxa():
    agora = [100.0]
    lim = rede.LimitadorBanda(1000, relogio=lambda: agora[0])
    assert lim.reservar(1000) == 0.0  # o primeiro sai na hora
    assert lim.reservar(1000) == pytest.approx(1.0)  # o segundo espera o 1º
    assert lim.reservar(500) == pytest.approx(2.0)  # a fila soma
    agora[0] += 10  # pausa longa: o crédito NÃO acumula (nada de rajada)
    assert lim.reservar(1000) == 0.0
    assert lim.reservar(1000) == pytest.approx(1.0)


def test_limitador_ignora_zero_e_exige_taxa_positiva():
    lim = rede.LimitadorBanda(10)
    assert lim.reservar(0) == 0.0
    with pytest.raises(ValueError):
        rede.LimitadorBanda(0)


def test_consumir_sem_limite_nao_espera():
    async def tudo():
        loop = asyncio.get_running_loop()
        ini = loop.time()
        await rede.consumir(10**9)
        return loop.time() - ini

    assert asyncio.run(tudo()) < 0.1


def test_consumir_espera_de_verdade():
    rede.definir_limite(100 * 1024)  # 100 KiB/s

    async def tudo():
        loop = asyncio.get_running_loop()
        ini = loop.time()
        await rede.consumir(10 * 1024)  # sai na hora
        await rede.consumir(10 * 1024)  # ~0,1 s depois
        return loop.time() - ini

    gasto = asyncio.run(tudo())
    assert 0.07 <= gasto < 1.0


def test_definir_e_limpar_limite():
    rede.definir_limite(4096)
    assert rede.limite_atual() == 4096
    rede.definir_limite(None)
    assert rede.limite_atual() is None


@pytest.mark.parametrize(
    ("entrada", "esperado"),
    [
        ("http://127.0.0.1:8080", "http://127.0.0.1:8080"),
        ("127.0.0.1:8080", "http://127.0.0.1:8080"),
        ("socks5://u:p@h:1080", "socks5://u:p@h:1080"),
        ("socks5h://h:1080", "socks5h://h:1080"),
        ("", None),
        (None, None),
        ("off", None),
    ],
)
def test_validar_proxy(entrada, esperado):
    assert rede.validar_proxy(entrada) == esperado


@pytest.mark.parametrize("entrada", ["ftp://h:21", "http://", "http://h:abc", "://x"])
def test_proxy_invalido(entrada):
    with pytest.raises(rede.RedeErro):
        rede.validar_proxy(entrada)


def test_mensagem_de_erro_do_proxy_nao_vaza_a_senha():
    with pytest.raises(rede.RedeErro) as exc:
        rede.validar_proxy("ftp://usuario:segredo@host:21")
    assert "segredo" not in str(exc.value)
    assert rede.ocultar_credenciais("http://u:s@h:1") == "http://***@h:1"
    assert rede.ocultar_credenciais("http://h:1") == "http://h:1"


def test_aplicar_proxy_poe_as_variaveis_do_httpx(monkeypatch):
    rede.aplicar_proxy("http://127.0.0.1:3128")
    import os

    for nome in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy"):
        assert os.environ[nome] == "http://127.0.0.1:3128"


def test_aplicar_proxy_none_nao_mexe(monkeypatch):
    import os

    monkeypatch.setenv("HTTPS_PROXY", "http://do-sistema:1")
    rede.aplicar_proxy(None)
    assert os.environ["HTTPS_PROXY"] == "http://do-sistema:1"


def test_configurar_precedencia_flag_ambiente_config():
    amb = {rede.ENV_LIMITE: "1M"}
    r = rede.configurar(limite="2M", limite_config="3M", ambiente=amb)
    assert r["taxa"] == 2 * 1024**2  # flag vence
    r = rede.configurar(limite=None, limite_config="3M", ambiente=amb)
    assert r["taxa"] == 1024**2  # depois a variável
    r = rede.configurar(limite=None, limite_config="3M", ambiente={})
    assert r["taxa"] == 3 * 1024**2  # por fim o config.ini
    r = rede.configurar(limite="0", limite_config="3M", ambiente={})
    assert r["taxa"] is None  # 0 na linha de comando desliga
    assert rede.limite_atual() is None


def test_configurar_proxy_da_variavel(monkeypatch):
    import os

    r = rede.configurar(ambiente={rede.ENV_PROXY: "10.0.0.1:3128"})
    assert r["proxy"] == "http://10.0.0.1:3128"
    assert os.environ["HTTPS_PROXY"] == "http://10.0.0.1:3128"


def test_configurar_levanta_erro_pronto_para_a_pessoa():
    with pytest.raises(rede.RedeErro, match="limite de banda inválido"):
        rede.configurar(limite="rapido", ambiente={})
