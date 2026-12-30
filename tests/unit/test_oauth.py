"""Tests for the optional Qobuz OAuth login flow."""

import asyncio
import builtins
import threading
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from qobuz_dl import oauth


def _get_local(url):
    with httpx.Client(trust_env=False) as client:
        return client.get(url, timeout=2)


def test_build_oauth_url_uses_desktop_app_and_local_callback():
    url = oauth.build_oauth_url(12345)
    parsed = urlparse(url)
    params = parse_qs(parsed.query)

    assert parsed.scheme == "https"
    assert parsed.netloc == "www.qobuz.com"
    assert parsed.path == "/signin/oauth"
    assert params["ext_app_id"] == [oauth.OAUTH_APP_ID]
    assert params["redirect_url"] == ["http://localhost:12345/callback"]


def test_extract_code_from_qobuz_redirect_url():
    code = oauth.extract_code_from_url(
        "http://localhost:11111/callback?code_autorisation=one-time-code&state=abc"
    )

    assert code == "one-time-code"


@pytest.mark.parametrize(
    "url",
    [
        "",
        "not a URL",
        "http://localhost:11111/callback?state=abc",
        "http://localhost:11111/callback?code_autorisation=",
    ],
)
def test_extract_code_rejects_missing_or_empty_code(url):
    with pytest.raises(ValueError):
        oauth.extract_code_from_url(url)


@pytest.mark.asyncio
async def test_exchange_code_requests_token_and_validates_profile(monkeypatch):
    calls = []

    async def handler(request):
        calls.append(request)
        if request.url.path.endswith("/oauth/callback"):
            assert request.url.params["code"] == "temporary-code"
            assert request.url.params["private_key"]
            assert request.headers["X-App-Id"] == oauth.OAUTH_APP_ID
            return httpx.Response(200, json={"token": "user-token", "user_id": "123"})
        assert request.url.path.endswith("/user/login")
        assert request.headers["X-User-Auth-Token"] == "user-token"
        return httpx.Response(
            200,
            json={"user": {"display_name": "Test User", "email": "test@example.com"}},
        )

    original_client = httpx.AsyncClient
    transport = httpx.MockTransport(handler)

    def client_factory(**kwargs):
        return original_client(transport=transport, **kwargs)

    monkeypatch.setattr(oauth.httpx, "AsyncClient", client_factory)

    result = await oauth.exchange_code("temporary-code")

    assert result["app_id"] == oauth.OAUTH_APP_ID
    assert result["user_auth_token"] == "user-token"
    assert result["user_id"] == "123"
    assert result["display_name"] == "Test User"
    assert result["email"] == "test@example.com"
    assert len(calls) == 2


@pytest.mark.parametrize("value", [None, 42, ""])
def test_extract_code_rejeita_valores_que_nao_sao_url(value):
    with pytest.raises(ValueError, match="está vazia"):
        oauth.extract_code_from_url(value)


def test_extract_code_lida_com_aspas_e_explica_url_da_pagina_de_login():
    assert (
        oauth.extract_code_from_url(
            '"http://localhost/callback?code_autorisation=temporary-code"'
        )
        == "temporary-code"
    )

    with pytest.raises(oauth.OAuthURLError, match="URL da página do Qobuz"):
        oauth.extract_code_from_url(
            "https://www.qobuz.com/signin/oauth?ext_app_id=public-app"
        )


def _mock_exchange_responses(monkeypatch, responses):
    pending = list(responses)
    original_client = httpx.AsyncClient

    async def handler(request):
        status, payload = pending.pop(0)
        return httpx.Response(status, json=payload, request=request)

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        oauth.httpx,
        "AsyncClient",
        lambda **kwargs: original_client(transport=transport, **kwargs),
    )


def test_exchange_code_rejeita_codigo_vazio():
    with pytest.raises(ValueError, match="Código de autorização vazio"):
        asyncio.run(oauth.exchange_code("  "))


@pytest.mark.parametrize(
    "payload",
    [
        {"token": "temporary-token"},
        {"user_id": "123"},
        {},
    ],
)
def test_exchange_code_rejeita_resposta_sem_token_ou_usuario(monkeypatch, payload):
    _mock_exchange_responses(monkeypatch, [(200, payload)])

    with pytest.raises(RuntimeError, match="token e um identificador"):
        asyncio.run(oauth.exchange_code("temporary-code"))


def test_exchange_code_rejeita_perfil_invalido(monkeypatch):
    _mock_exchange_responses(
        monkeypatch,
        [
            (200, {"token": "temporary-token", "user_id": "123"}),
            (200, {"user": []}),
        ],
    )

    with pytest.raises(RuntimeError, match="perfil de usuário inválido"):
        asyncio.run(oauth.exchange_code("temporary-code"))


def test_exchange_code_propaga_erro_http(monkeypatch):
    _mock_exchange_responses(monkeypatch, [(403, {"message": "denied"})])

    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(oauth.exchange_code("temporary-code"))


def test_login_delega_autorizacao_e_troca_de_codigo(monkeypatch):
    async def get_code(**kwargs):
        assert kwargs["port"] == 4321
        assert kwargs["no_browser"] is True
        return "temporary-code"

    async def exchange(code):
        return {"received_code": code}

    monkeypatch.setattr(oauth, "obtain_authorization_code", get_code)
    monkeypatch.setattr(oauth, "exchange_code", exchange)

    assert asyncio.run(
        oauth.login(port=4321, no_browser=True, confirm=True, accent="accent")
    ) == {"received_code": "temporary-code"}


@pytest.mark.parametrize(
    ("target", "expected_status", "expected_code"),
    [
        ("?code_autorisation=callback-code", 200, "callback-code"),
        ("?state=missing-code", 400, None),
    ],
)
def test_callback_local_retorna_status_e_sinaliza_evento(
    target, expected_status, expected_code
):
    server = oauth._CallbackServer(("127.0.0.1", 0))
    thread = threading.Thread(target=server.handle_request, daemon=True)
    thread.start()
    try:
        response = _get_local(
            f"http://127.0.0.1:{server.server_address[1]}/callback{target}",
        )
        thread.join(timeout=2)

        assert response.status_code == expected_status
        assert server.code == expected_code
        assert server.received.is_set()
    finally:
        server.server_close()


def test_obtain_code_no_browser_pede_url_completa(monkeypatch):
    monkeypatch.setattr(oauth, "_say_always", lambda *_args: None)
    monkeypatch.setattr(
        builtins,
        "input",
        lambda _prompt: "http://localhost/callback?code_autorisation=pasted-code",
    )

    code = asyncio.run(oauth.obtain_authorization_code(port=12345, no_browser=True))

    assert code == "pasted-code"


def test_obtain_code_em_linux_headless_cai_para_colagem(monkeypatch):
    monkeypatch.setattr(oauth.sys, "platform", "linux")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(oauth, "_say_always", lambda *_args: None)
    monkeypatch.setattr(
        builtins,
        "input",
        lambda _prompt: "http://localhost/callback?code_autorisation=headless-code",
    )

    assert asyncio.run(oauth.obtain_authorization_code()) == "headless-code"


def test_confirmacao_pode_pular_o_oauth(monkeypatch):
    monkeypatch.setattr(oauth.sys, "platform", "darwin")

    async def _manual(_accent=None):
        return "manual"

    monkeypatch.setattr(oauth, "_ask_before_opening_browser", _manual)

    with pytest.raises(oauth.OAuthSkipped):
        asyncio.run(oauth.obtain_authorization_code(confirm=True))


def test_confirmacao_pode_mostrar_link_sem_abrir_browser(monkeypatch):
    monkeypatch.setattr(oauth.sys, "platform", "darwin")

    async def _url(_accent=None):
        return "url"

    monkeypatch.setattr(oauth, "_ask_before_opening_browser", _url)
    monkeypatch.setattr(oauth, "_say_always", lambda *_args: None)
    monkeypatch.setattr(
        builtins,
        "input",
        lambda _prompt: "http://localhost/callback?code_autorisation=url-only-code",
    )

    assert asyncio.run(oauth.obtain_authorization_code(confirm=True)) == "url-only-code"


def test_falha_ao_criar_callback_cai_para_url_manual(monkeypatch):
    monkeypatch.setattr(oauth.sys, "platform", "darwin")
    monkeypatch.setattr(
        oauth,
        "_CallbackServer",
        lambda _address: (_ for _ in ()).throw(OSError("port unavailable")),
    )
    monkeypatch.setattr(oauth, "_say_always", lambda *_args: None)
    monkeypatch.setattr(
        builtins,
        "input",
        lambda _prompt: "http://localhost/callback?code_autorisation=manual-fallback",
    )

    assert asyncio.run(oauth.obtain_authorization_code()) == "manual-fallback"


def test_browser_indisponivel_cai_para_colagem_manual(monkeypatch):
    monkeypatch.setattr(oauth.sys, "platform", "darwin")
    monkeypatch.setattr(oauth.webbrowser, "open", lambda _url: False)
    monkeypatch.setattr(oauth, "_say", lambda *_args: None)
    monkeypatch.setattr(oauth, "_say_always", lambda *_args: None)
    monkeypatch.setattr(
        builtins,
        "input",
        lambda _prompt: "http://localhost/callback?code_autorisation=browser-fallback",
    )

    assert asyncio.run(oauth.obtain_authorization_code(port=0)) == "browser-fallback"


def test_callback_completa_fluxo_de_browser_local(monkeypatch):
    import socket

    monkeypatch.setattr(oauth.sys, "platform", "darwin")
    monkeypatch.setattr(oauth, "_step", lambda *_args: None)

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    def open_and_return(url):
        redirect = parse_qs(urlparse(url).query)["redirect_url"][0]
        parsed = urlparse(redirect)
        response = _get_local(
            f"http://{parsed.hostname}:{parsed.port}/callback"
            "?code_autorisation=browser-code"
        )
        return response.status_code == 200

    monkeypatch.setattr(oauth.webbrowser, "open", open_and_return)

    assert asyncio.run(oauth.obtain_authorization_code(port=port)) == "browser-code"


@pytest.mark.parametrize(
    ("received", "expected"),
    [
        (True, ValueError),
    ],
)
def test_callback_sem_retorno_valido_encerra_com_erro(monkeypatch, received, expected):
    class Event:
        def wait(self, _timeout):
            return received

    class FakeServer:
        code = None

        def __init__(self, _address):
            self.received = Event()

        def serve_forever(self, **_kwargs):
            return None

        def shutdown(self):
            return None

        def server_close(self):
            return None

    monkeypatch.setattr(oauth.sys, "platform", "darwin")
    monkeypatch.setattr(oauth, "_CallbackServer", FakeServer)
    monkeypatch.setattr(oauth.webbrowser, "open", lambda _url: True)
    monkeypatch.setattr(oauth, "_step", lambda *_args: None)

    with pytest.raises(expected):
        asyncio.run(oauth.obtain_authorization_code())


@pytest.mark.parametrize("platform", ["linux", "android"])
def test_termux_abre_url_com_comando_nativo(monkeypatch, platform):
    chamadas = []
    monkeypatch.setattr(oauth.sys, "platform", platform)
    monkeypatch.setattr(
        oauth.shutil,
        "which",
        lambda name: "/usr/bin/termux-open-url" if name == "termux-open-url" else None,
    )
    monkeypatch.setattr(
        oauth.subprocess,
        "run",
        lambda args, **kwargs: (
            chamadas.append((args, kwargs)) or SimpleNamespace(returncode=0)
        ),
    )

    assert oauth._open_authorization_url("https://www.qobuz.com/signin/oauth")
    assert chamadas == [
        (
            ["/usr/bin/termux-open-url", "https://www.qobuz.com/signin/oauth"],
            {"check": False, "capture_output": True, "timeout": 15},
        )
    ]


def test_termux_falha_no_lancador_e_tenta_navegador_padrao(monkeypatch):
    aberturas = []
    monkeypatch.setattr(oauth.sys, "platform", "android")
    monkeypatch.setattr(
        oauth, "_termux_open_url_command", lambda: "/usr/bin/termux-open-url"
    )
    monkeypatch.setattr(
        oauth.subprocess, "run", lambda *_args, **_kwargs: SimpleNamespace(returncode=1)
    )
    monkeypatch.setattr(
        oauth.webbrowser, "open", lambda url: aberturas.append(url) or True
    )

    url = "https://www.qobuz.com/signin/oauth"
    assert oauth._open_authorization_url(url)
    assert aberturas == [url]


@pytest.mark.parametrize("platform", ["linux", "android"])
def test_headless_com_termux_usa_navegador_nativo(monkeypatch, platform):
    class Event:
        def wait(self, _timeout):
            return True

    class FakeServer:
        code = "termux-callback-code"

        def __init__(self, _address):
            self.received = Event()

        def serve_forever(self, **_kwargs):
            return None

        def shutdown(self):
            return None

        def server_close(self):
            return None

    monkeypatch.setattr(oauth.sys, "platform", platform)
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(
        oauth.shutil,
        "which",
        lambda name: "/usr/bin/termux-open-url" if name == "termux-open-url" else None,
    )
    monkeypatch.setattr(oauth, "_CallbackServer", FakeServer)
    monkeypatch.setattr(oauth, "_open_authorization_url", lambda _url: True)
    monkeypatch.setattr(oauth, "_step", lambda *_args: None)

    assert (
        asyncio.run(oauth.obtain_authorization_code(port=12345))
        == "termux-callback-code"
    )


def test_android_sem_termux_tenta_browser_configurado(monkeypatch):
    class Event:
        def wait(self, _timeout):
            return True

    class FakeServer:
        code = "android-browser-code"

        def __init__(self, _address):
            self.received = Event()

        def serve_forever(self, **_kwargs):
            return None

        def shutdown(self):
            return None

        def server_close(self):
            return None

    aberturas = []
    monkeypatch.setattr(oauth.sys, "platform", "android")
    monkeypatch.setenv("BROWSER", "configured-browser")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(oauth.shutil, "which", lambda _name: None)
    monkeypatch.setattr(oauth, "_CallbackServer", FakeServer)
    monkeypatch.setattr(
        oauth.webbrowser, "open", lambda url: aberturas.append(url) or True
    )
    monkeypatch.setattr(oauth, "_step", lambda *_args: None)

    assert (
        asyncio.run(oauth.obtain_authorization_code(port=12345))
        == "android-browser-code"
    )
    assert aberturas == [oauth.build_oauth_url(12345)]


def test_callback_timeout_aceita_url_de_retorno_colada(monkeypatch):
    class Event:
        def wait(self, _timeout):
            return False

    class FakeServer:
        code = None

        def __init__(self, _address):
            self.received = Event()

        def serve_forever(self, **_kwargs):
            return None

        def shutdown(self):
            return None

        def server_close(self):
            return None

    async def sem_thread(func, *args, **kwargs):
        return func(*args, **kwargs)

    async def colar_url(_prompt):
        return "http://localhost:12345/callback?code_autorisation=manual-after-timeout"

    monkeypatch.setattr(oauth.sys, "platform", "darwin")
    monkeypatch.setattr(oauth, "CALLBACK_TIMEOUT_SECONDS", 1)
    monkeypatch.setattr(oauth, "_CallbackServer", FakeServer)
    monkeypatch.setattr(oauth, "_open_authorization_url", lambda _url: True)
    monkeypatch.setattr(oauth, "_step", lambda *_args: None)
    monkeypatch.setattr(oauth, "_say", lambda *_args: None)
    monkeypatch.setattr(oauth, "_say_always", lambda *_args: None)
    monkeypatch.setattr(oauth, "perguntar_async", colar_url)
    monkeypatch.setattr(oauth.asyncio, "to_thread", sem_thread)

    assert (
        asyncio.run(oauth.obtain_authorization_code(port=12345))
        == "manual-after-timeout"
    )


@pytest.mark.parametrize(("opened", "timeout"), [(False, 300), (True, 1)])
def test_callback_recebido_depois_do_prompt_conclui_login(monkeypatch, opened, timeout):
    class Event:
        def wait(self, _timeout):
            return False

    servers = []

    class FakeServer:
        def __init__(self, _address):
            self.code = None
            self.received = Event()
            servers.append(self)

        def serve_forever(self, **_kwargs):
            return None

        def shutdown(self):
            return None

        def server_close(self):
            return None

    async def sem_thread(func, *args, **kwargs):
        return func(*args, **kwargs)

    async def callback_chegou(_prompt):
        servers[-1].code = "late-callback-code"
        return ""

    monkeypatch.setattr(oauth.sys, "platform", "darwin")
    monkeypatch.setattr(oauth, "CALLBACK_TIMEOUT_SECONDS", timeout)
    monkeypatch.setattr(oauth, "_CallbackServer", FakeServer)
    monkeypatch.setattr(oauth, "_open_authorization_url", lambda _url: opened)
    monkeypatch.setattr(oauth, "_step", lambda *_args: None)
    monkeypatch.setattr(oauth, "_say", lambda *_args: None)
    monkeypatch.setattr(oauth, "_say_always", lambda *_args: None)
    monkeypatch.setattr(oauth, "perguntar_async", callback_chegou)
    monkeypatch.setattr(oauth.asyncio, "to_thread", sem_thread)

    assert (
        asyncio.run(oauth.obtain_authorization_code(port=12345)) == "late-callback-code"
    )


def test_helpers_de_ui_tem_fallback_e_respeitam_funcoes_disponiveis(
    monkeypatch, capsys
):
    from qobuz_dl.color import OFF

    monkeypatch.setattr(oauth, "_ui", lambda: None)

    assert oauth._cores() == ("", "")
    assert oauth._titulo("login") == "[ LOGIN ]"
    oauth._say("detail", "fallback")
    oauth._say_always("sempre")
    oauth._step("etapa")

    assert capsys.readouterr().out.splitlines() == ["fallback", "sempre", "etapa"]

    calls = []
    fake_ui = SimpleNamespace(
        c=lambda value: f"<{value}>",
        emit=lambda text: calls.append(("emit", text)),
        emit_always=lambda text: calls.append(("always", text)),
        _emit_tagged=lambda color, marker, text: calls.append(
            ("tagged", color, marker, text)
        ),
        warn=lambda text: calls.append(("warn", text)),
        step=lambda text: calls.append(("step", text)),
    )
    monkeypatch.setattr(oauth, "_ui", lambda: fake_ui)

    assert oauth._cores("accent") == ("accent", f"<{OFF}>")
    assert "[ LOGIN ]" in oauth._titulo("login")
    oauth._say("warn", "com UI")
    oauth._say_always("visível")
    oauth._step("carregando", accent="accent")

    assert ("warn", "com UI") in calls
    assert ("always", "visível") in calls
    assert any(
        call[0] == "tagged" and call[2:] == ("*", "carregando") for call in calls
    )


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("m", "manual"),
        ("manual", "manual"),
        ("u", "url"),
        ("url", "url"),
        ("link", "url"),
        ("", "open"),
    ],
)
def test_prompt_de_confirmacao_interativo_respeita_escolha(
    monkeypatch, answer, expected
):
    monkeypatch.setattr(
        oauth.sys,
        "stdin",
        SimpleNamespace(isatty=lambda: True),
    )
    monkeypatch.setattr(builtins, "input", lambda _prompt: answer)

    assert asyncio.run(oauth._ask_before_opening_browser()) == expected


@pytest.mark.parametrize(
    "stdin",
    [
        None,
        SimpleNamespace(isatty=lambda: False),
        SimpleNamespace(isatty=lambda: (_ for _ in ()).throw(ValueError("closed"))),
    ],
)
def test_prompt_de_confirmacao_sem_terminal_interativo_mostra_link(monkeypatch, stdin):
    monkeypatch.setattr(oauth.sys, "stdin", stdin)

    assert asyncio.run(oauth._ask_before_opening_browser()) == "url"


def test_helpers_ui_toleram_modulos_opcionais_indisponiveis(monkeypatch):
    original_import = builtins.__import__

    def import_without_qobuz(name, *args, **kwargs):
        if name == "qobuz_dl":
            raise ImportError("package unavailable")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", import_without_qobuz)
    assert oauth._ui() is None

    def import_without_color(name, *args, **kwargs):
        if name == "qobuz_dl.color":
            raise ImportError("color unavailable")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", import_without_color)
    monkeypatch.setattr(oauth, "_ui", lambda: SimpleNamespace(c=lambda value: value))

    assert oauth._cores() == ("", "")
    assert oauth._titulo("login") == "[ LOGIN ]"
