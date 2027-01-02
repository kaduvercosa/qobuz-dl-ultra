"""Contrato de desacoplamento da pilha de letras (Fase 1 do núcleo comum).

`LyricsEngine`/`ExtraLyricsProviders` aceitam user-agent e terminal
injetáveis e leem as opções de qualquer objeto com os três atributos de
`OpcoesLetra` — sem depender do `QobuzDLSettings` nem da UI do programa.
"""

import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

from qobuz_dl import __version__
from qobuz_dl.lyrics_engine import USER_AGENT_PADRAO, LyricsEngine
from qobuz_dl.lyrics_providers_extra import USER_AGENT, ExtraLyricsProviders
from qobuz_dl.provedores_letra import OpcoesLetra


def test_user_agent_padrao_continua_o_do_qobuz():
    eng = LyricsEngine(session=MagicMock())
    assert eng.user_agent == USER_AGENT_PADRAO
    assert eng.user_agent.startswith(f"qobuz-dl-ultra/{__version__} ")
    assert eng._extra_providers.headers == {"User-Agent": USER_AGENT}


def test_user_agent_injetavel_chega_aos_provedores():
    eng = LyricsEngine(session=MagicMock(), user_agent="tidal-dl-ultra/0.2.2")
    assert eng.user_agent == "tidal-dl-ultra/0.2.2"
    assert eng._extra_providers.headers == {"User-Agent": "tidal-dl-ultra/0.2.2"}


def test_extra_providers_user_agent_direto():
    extra = ExtraLyricsProviders(
        MagicMock(),
        OpcoesLetra(),
        MagicMock(),
        MagicMock(),
        user_agent="outro/1.0",
    )
    assert extra.headers == {"User-Agent": "outro/1.0"}


def test_settings_padrao_e_opcoes_letra():
    eng = LyricsEngine(session=MagicMock())
    assert eng.settings == OpcoesLetra()
    assert eng.settings.lyrics_providers == ()
    assert eng.settings.lyrics_word_sync is False
    # Alvo padrão pt-BR no núcleo novo; pin antigo usa "pt".
    assert eng.settings.lyrics_translation_lang in ("pt", "pt-BR")


def test_settings_duck_typed_qualquer_objeto_serve():
    opcoes = SimpleNamespace(
        lyrics_providers=("lrclib",),
        lyrics_word_sync=True,
        lyrics_translation_lang="",
    )
    eng = LyricsEngine(session=MagicMock(), settings=opcoes)
    assert eng.settings is opcoes
    assert eng._provedores_ativos() == ("_provider_lrclib",)


def test_terminal_injetavel_e_usado_nas_mensagens():
    terminal = SimpleNamespace(
        tree_last=lambda: "└─",
        tree_mid=lambda: "├─",
        tail=lambda *partes: " ".join(str(p) for p in partes if p),
        join_meta=lambda *partes: " · ".join(str(p) for p in partes if p),
        tagged_lines=lambda kind, msg: [f"[{kind}] {msg}"],
        print_lock=threading.Lock(),
    )
    eng = LyricsEngine(session=MagicMock(), terminal=terminal)
    assert eng.terminal is terminal
    candidata = SimpleNamespace(source="LRCLIB", bilingual=False)
    tipo, mensagem = eng._delivery_message(
        candidata, True, True, True, "Faixa", eng.terminal
    )
    assert tipo == "ok"
    assert mensagem == " └─ Letras: Faixa sincronizadas · via LRCLIB"


def test_shims_reexportam_o_nucleo_com_estado_compartilhado():
    """Os módulos antigos são shims do ultra-core, sem cópia de estado."""
    import ultra_core.http_resiliente as http_nucleo
    import ultra_core.letras.binilyrics as bini_nucleo
    import ultra_core.letras.engine as engine_nucleo

    from qobuz_dl import binilyrics, resilient_http
    from qobuz_dl.lyrics_engine import LyricsEngine as EngineShim

    assert binilyrics.parse_ttml is bini_nucleo.parse_ttml
    # Cooldown/orçamento: o mesmo objeto que o núcleo usa por dentro.
    assert resilient_http._budget is http_nucleo._budget
    assert resilient_http.request_sync is http_nucleo.request_sync
    assert issubclass(EngineShim, engine_nucleo.LyricsEngine)


def test_terminal_padrao_continua_o_ui_do_qobuz():
    from qobuz_dl import ui

    eng = LyricsEngine(session=MagicMock())
    assert eng.terminal is ui
    assert eng._owns_session is False


def test_sessao_padrao_vem_do_http_download_e_fecha_no_close(monkeypatch):
    """Sem session=, o shim cria a sessão pela fábrica do qobuz (HTTP/2)."""
    import qobuz_dl.lyrics_engine as shim

    sessao = MagicMock()
    chamadas = []
    monkeypatch.setattr(
        shim,
        "make_sync_client",
        lambda **kwargs: chamadas.append(kwargs) or sessao,
    )
    eng = LyricsEngine()
    assert chamadas == [{"follow_redirects": True}]
    assert eng.session is sessao
    assert eng._owns_session is True
    eng.close()
    sessao.close.assert_called_once_with()
