"""Tela de busca em caixa: rótulos, largura, quando aparece e fallback."""

import asyncio
import logging
from types import SimpleNamespace

import pytest

from qobuz_dl import search_prompt as sp


@pytest.mark.unit
@pytest.mark.parametrize(
    "bruto,esperado",
    [
        ("Tracks", "Faixas"),
        ("Albums", "Álbuns"),
        ("🎵 Tracks", "Faixas"),
        ("Artists", "Artistas"),
        ("Favorites", "Favoritos"),
        ("Outro", "Outro"),
        (None, ""),
    ],
)
def test_rotulo_do_tipo_de_busca(bruto, esperado):
    assert sp.kind_label(bruto) == esperado


@pytest.mark.unit
@pytest.mark.parametrize("colunas,esperado", [(20, 30), (46, 42), (80, 76), (200, 196)])
def test_largura_da_caixa(colunas, esperado):
    assert sp.box_width(colunas) == esperado


@pytest.mark.unit
def test_caixa_ligada_por_padrao_mesmo_sem_tty():
    # o a-Shell pode não reportar TTY: o critério não depende disso
    assert sp.box_enabled({}) is True


@pytest.mark.unit
def test_variavel_de_ambiente_volta_ao_prompt_simples():
    assert sp.box_enabled({sp.SIMPLE_PROMPT_ENV: "1"}) is False
    assert sp.box_enabled({sp.SIMPLE_PROMPT_ENV: "off"}) is True


@pytest.mark.unit
@pytest.mark.parametrize("value", [" true ", "yes", "on", "TRUE"])
def test_variantes_da_variavel_desligam_a_caixa(value):
    assert sp.box_enabled({sp.SIMPLE_PROMPT_ENV: value}) is False


@pytest.mark.unit
def test_desligada_durante_os_testes():
    assert sp.box_enabled({"PYTEST_CURRENT_TEST": "x"}) is False


@pytest.mark.unit
def test_historico_e_criado_uma_vez_e_guarda_buscas(monkeypatch):
    monkeypatch.setattr(sp, "_history", None)

    history = sp._get_history()
    history.store_string("Baco Exu do Blues")

    assert sp._get_history() is history
    assert history._storage == ["Baco Exu do Blues"]


class _AppFalso:
    def __init__(self, resultado=None, erro=None):
        self.resultado, self.erro = resultado, erro

    async def run_async(self):
        if self.erro:
            raise self.erro
        return self.resultado


async def _fallback():
    return "via fallback"


@pytest.mark.unit
def test_devolve_o_texto_digitado_na_caixa():
    app = _AppFalso("baco exu")
    out = asyncio.run(sp.ask_query("Tracks", _fallback, build_app=lambda kind: app))
    assert out == "baco exu"


@pytest.mark.unit
def test_rotulo_chega_traduzido_ao_construir_a_caixa():
    vistos = []

    def build(kind):
        vistos.append(kind)
        return _AppFalso("x")

    asyncio.run(sp.ask_query("🎵 Tracks", _fallback, build_app=build))
    assert vistos == ["Faixas"]


@pytest.mark.unit
@pytest.mark.parametrize("erro", [KeyboardInterrupt, EOFError])
def test_cancelar_propaga_como_no_prompt_antigo(erro):
    with pytest.raises(erro):
        asyncio.run(
            sp.ask_query(
                "Tracks", _fallback, build_app=lambda k: _AppFalso(erro=erro())
            )
        )


@pytest.mark.unit
def test_erro_ao_desenhar_cai_no_prompt_simples():
    out = asyncio.run(
        sp.ask_query(
            "Tracks", _fallback, build_app=lambda k: _AppFalso(erro=RuntimeError("x"))
        )
    )
    assert out == "via fallback"


@pytest.mark.unit
def test_erro_ao_montar_cai_no_prompt_simples():
    def build(kind):
        raise ImportError("prompt_toolkit antigo")

    out = asyncio.run(sp.ask_query("Tracks", _fallback, build_app=build))
    assert out == "via fallback"


@pytest.mark.unit
def test_sem_terminal_interativo_usa_o_prompt_simples(monkeypatch):
    # em testes/pipes stdin não é TTY: nenhuma Application real é criada
    monkeypatch.setattr(sp, "box_enabled", lambda *a, **k: False)
    out = asyncio.run(sp.ask_query("Tracks", _fallback))
    assert out == "via fallback"


@pytest.mark.unit
def test_motivo_do_fallback_aparece_uma_unica_vez(monkeypatch):
    avisos = []

    class Captura(logging.Handler):
        def emit(self, record):
            avisos.append(record.getMessage())

    handler = Captura(level=logging.WARNING)
    sp.logger.addHandler(handler)
    monkeypatch.setattr(sp, "_warned", False)

    def quebra(kind):
        raise RuntimeError("falhou ao montar")

    try:
        for _ in range(2):
            out = asyncio.run(sp.ask_query("Tracks", _fallback, build_app=quebra))
            assert out == "via fallback"
    finally:
        sp.logger.removeHandler(handler)

    assert len(avisos) == 1
    assert "RuntimeError" in avisos[0] and "falhou ao montar" in avisos[0]


@pytest.mark.unit
def test_aplicacao_real_liga_accept_cancelamento_e_eof(monkeypatch):
    import prompt_toolkit.application as application_module
    import prompt_toolkit.widgets as widgets
    from prompt_toolkit.keys import Keys

    class FakeApplication:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.exits = []

        def exit(self, **kwargs):
            self.exits.append(kwargs)

    captured = {}
    real_text_area = widgets.TextArea

    def capture_text_area(*args, **kwargs):
        captured["accept"] = kwargs["accept_handler"]
        captured["field"] = real_text_area(*args, **kwargs)
        return captured["field"]

    monkeypatch.setattr(application_module, "Application", FakeApplication)
    monkeypatch.setattr(widgets, "TextArea", capture_text_area)
    monkeypatch.setattr(sp.ui, "raw_width", lambda: 80)

    app = sp._build_application("Faixas")

    assert captured["accept"](SimpleNamespace(text="Baco Exu")) is True
    assert app.exits == [{"result": "Baco Exu"}]

    bindings = app.kwargs["key_bindings"]
    event = SimpleNamespace(app=app)
    bindings.get_bindings_for_keys((Keys.ControlC,))[0].handler(event)
    assert app.exits[-1] == {"exception": KeyboardInterrupt}

    eof_handler = bindings.get_bindings_for_keys((Keys.ControlD,))[0].handler
    eof_handler(event)
    assert app.exits[-1] == {"exception": EOFError}

    captured["field"].text = "not empty"
    eof_handler(event)
    assert app.exits[-1] == {"exception": EOFError}


@pytest.mark.unit
def test_aplicacao_restaura_bordas_mesmo_se_frame_falhar(monkeypatch):
    import prompt_toolkit.widgets as widgets
    from prompt_toolkit.widgets.base import Border

    names = ("TOP_LEFT", "TOP_RIGHT", "BOTTOM_LEFT", "BOTTOM_RIGHT")
    original = {name: getattr(Border, name) for name in names}
    monkeypatch.setattr(
        widgets,
        "Frame",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("frame")),
    )
    monkeypatch.setattr(sp.ui, "raw_width", lambda: 80)

    with pytest.raises(RuntimeError, match="frame"):
        sp._build_application("Faixas")

    assert {name: getattr(Border, name) for name in names} == original
