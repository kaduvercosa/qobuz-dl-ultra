"""Testes da traducao do Musixmatch em qobuz_dl/lyrics_engine.py.

Cobre: _mxm_wants_translation, _mxm_part_param, _mxm_meta,
_fetch_musixmatch_translation, _musixmatch_with_translation, a prioridade da
letra bilingue do Musixmatch e a cascata com letra de reserva (BiniLyrics ->
Musixmatch). Sem rede e sem tocar em arquivos de audio. As funcoes de
`mxm_traducao` sao trocadas por falsas: aqui so' se testa a COLA do engine.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from qobuz_dl import lyrics_engine as le
from qobuz_dl.lyrics_engine import LyricsEngine

pytestmark = pytest.mark.unit

SYNC = "[00:01.00]linha um\n[00:05.00]linha dois"
TRAD = "[00:01.00]um"


@pytest.fixture(autouse=True)
def _limpa_estado(monkeypatch):
    monkeypatch.delenv(le.ENV_MXM_TRADUCAO, raising=False)
    LyricsEngine._mxm_local.meta = None
    yield
    LyricsEngine._mxm_local.meta = None


def _resp(dados=None, status=200):
    r = MagicMock()
    r.status_code = status
    r.json.return_value = dados
    return r


def _cfg(lang="pt", providers=()):
    return SimpleNamespace(lyrics_translation_lang=lang, lyrics_providers=providers)


def _eng(lang="pt", session=None):
    eng = LyricsEngine(session=session or MagicMock(), settings=_cfg(lang))
    eng._inject_metadata = MagicMock(return_value=True)
    eng._save_lrc_file = MagicMock(return_value=True)
    eng._inject_instrumental_pauses = lambda t: t
    return eng


def _veredito(ok=True, **over):
    base = dict(ok=ok, motivo="", idioma_original="es", lrc=TRAD)
    base.update(over)
    return SimpleNamespace(**base)


def _falsos(monkeypatch, status_ok=True, veredito=None):
    """Troca as funcoes de mxm_traducao usadas pelo engine."""
    m = le.mxm_traducao
    monkeypatch.setattr(m, "lang_base", lambda alvo: str(alvo).split("-")[0])
    monkeypatch.setattr(m, "status_allows", lambda status, base: status_ok)
    monkeypatch.setattr(m, "parse_translation_list", lambda data: [("a", "b")])
    monkeypatch.setattr(m, "verify", lambda text, pares, base: veredito)


def _cand(bilingual=False, source="Musixmatch"):
    return le.LyricsCandidate(SYNC, source, True, bilingual=bilingual)


# ----------------------------------------------------------- pedir traducao
def test_quer_traducao_depende_do_idioma():
    assert _eng("pt")._mxm_wants_translation() is True
    assert _eng("")._mxm_wants_translation() is False


@pytest.mark.parametrize("valor", ["off", "0", "no", "OFF"])
def test_variavel_desliga_a_traducao(monkeypatch, valor):
    monkeypatch.setenv(le.ENV_MXM_TRADUCAO, valor)
    assert _eng("pt")._mxm_wants_translation() is False


def test_part_param_so_com_traducao_pedida():
    assert _eng("pt")._mxm_part_param() == {"part": "track_lyrics_translation_status"}
    assert _eng("")._mxm_part_param() == {}


# --------------------------------------------------------------- _mxm_meta
def test_mxm_meta_le_id_da_faixa_e_status(monkeypatch):
    monkeypatch.setattr(le.mxm_traducao, "status_entries", lambda data: ["st"])
    body = {
        "macro_calls": {
            "matcher.track.get": {"message": {"body": {"track": {"track_id": 42}}}}
        }
    }
    meta = LyricsEngine._mxm_meta({}, body)
    assert meta["track_id"] == 42
    assert meta["status"] == ["st"]
    # Núcleo novo (0.10.8) também devolve a identidade do matcher
    # (vazia aqui, sem campos no corpo); o antigo (0.10.6) não traz a
    # chave. Os dois valem: o pin aceita as duas versões.
    if "identidade" in meta:
        assert meta["identidade"] == {
            "track": "",
            "artist": "",
            "album": "",
            "isrc": "",
            "duration": None,
        }


@pytest.mark.parametrize("body", [{}, {"macro_calls": {}}, None])
def test_mxm_meta_sem_matcher_nao_quebra(monkeypatch, body):
    monkeypatch.setattr(le.mxm_traducao, "status_entries", lambda data: [])
    assert LyricsEngine._mxm_meta({}, body)["track_id"] is None


# ------------------------------------------- _fetch_musixmatch_translation
OK = {"message": {"header": {"status_code": 200}, "body": {}}}


def test_fetch_traducao_sem_token_nao_faz_requisicao():
    eng = _eng()
    assert eng._fetch_musixmatch_translation(42, "pt") is None
    eng.session.get.assert_not_called()


def test_fetch_traducao_envia_idioma_e_id():
    eng = _eng()
    eng._mxm_token = "tok"
    eng.session.get.return_value = _resp(OK)
    assert eng._fetch_musixmatch_translation(42, "pt") == OK
    params = eng.session.get.call_args.kwargs["params"]
    assert params["track_id"] == 42
    assert params["selected_language"] == "pt"
    assert params["usertoken"] == "tok"


@pytest.mark.parametrize(
    "resposta",
    [
        _resp(status=500),
        _resp({"message": {"header": {"status_code": 401}}}),
        _resp({}),
    ],
)
def test_fetch_traducao_resposta_ruim_vira_none(resposta):
    eng = _eng()
    eng._mxm_token = "tok"
    eng.session.get.return_value = resposta
    assert eng._fetch_musixmatch_translation(42, "pt") is None


# ----------------------------------------- _musixmatch_with_translation
def _com_meta(eng, track_id=42, status=("s",)):
    LyricsEngine._mxm_local.meta = {"track_id": track_id, "status": list(status)}
    eng._fetch_musixmatch_translation = MagicMock(return_value=OK)


def test_traducao_aprovada_vira_bilingue(monkeypatch):
    _falsos(monkeypatch, veredito=_veredito(True))
    eng = _eng("pt")
    _com_meta(eng)
    cand = _cand()
    out = eng._musixmatch_with_translation(cand, None)
    assert out is not cand
    assert out.bilingual is True and out.synchronized is True
    assert out.source == "Musixmatch"
    assert out.language == "es+pt"
    linhas = out.text.splitlines()
    assert "[00:01.00]linha um" in linhas and "[00:01.00]um" in linhas
    eng._fetch_musixmatch_translation.assert_called_once_with(42, "pt")


def test_idioma_regional_usa_so_a_base_na_busca(monkeypatch):
    _falsos(monkeypatch, veredito=_veredito(True))
    eng = _eng("pt-BR")
    _com_meta(eng)
    out = eng._musixmatch_with_translation(_cand(), None)
    eng._fetch_musixmatch_translation.assert_called_once_with(42, "pt")
    assert out.language == "es+pt"


def test_idioma_original_desconhecido(monkeypatch):
    _falsos(monkeypatch, veredito=_veredito(True, idioma_original=None))
    eng = _eng("pt")
    _com_meta(eng)
    assert eng._musixmatch_with_translation(_cand(), None).language == "unknown+pt"


def test_traducao_reprovada_devolve_a_letra_original(monkeypatch):
    _falsos(monkeypatch, veredito=_veredito(False, motivo="outra versao"))
    eng = _eng("pt")
    _com_meta(eng)
    cand = _cand()
    assert eng._musixmatch_with_translation(cand, None) is cand


def test_status_do_musixmatch_diz_que_nao_ha_traducao(monkeypatch):
    _falsos(monkeypatch, status_ok=False, veredito=_veredito(True))
    eng = _eng("pt")
    _com_meta(eng)
    cand = _cand()
    assert eng._musixmatch_with_translation(cand, None) is cand
    eng._fetch_musixmatch_translation.assert_not_called()


def test_erro_na_traducao_nao_perde_a_letra(monkeypatch):
    _falsos(monkeypatch, veredito=_veredito(True))
    eng = _eng("pt")
    _com_meta(eng)
    eng._fetch_musixmatch_translation.side_effect = RuntimeError("rede")
    cand = _cand()
    assert eng._musixmatch_with_translation(cand, None) is cand


@pytest.mark.parametrize(
    "lang,meta",
    [
        ("", {"track_id": 42, "status": []}),  # usuario nao quer traducao
        ("pt", None),  # consulta sem metadados
        ("pt", {"track_id": None, "status": []}),  # sem id da faixa
    ],
)
def test_sem_condicoes_nao_consulta_traducao(monkeypatch, lang, meta):
    _falsos(monkeypatch, veredito=_veredito(True))
    eng = _eng(lang)
    eng._fetch_musixmatch_translation = MagicMock()
    LyricsEngine._mxm_local.meta = meta
    cand = _cand()
    assert eng._musixmatch_with_translation(cand, None) is cand
    eng._fetch_musixmatch_translation.assert_not_called()


def test_variavel_off_nao_consulta_traducao(monkeypatch):
    _falsos(monkeypatch, veredito=_veredito(True))
    monkeypatch.setenv(le.ENV_MXM_TRADUCAO, "off")
    eng = _eng("pt")
    _com_meta(eng)
    cand = _cand()
    assert eng._musixmatch_with_translation(cand, None) is cand
    eng._fetch_musixmatch_translation.assert_not_called()


# ------------------------------------------------------------- prioridade
def test_musixmatch_bilingue_vale_como_binilyrics():
    assert le.lyrics_source_rank("Musixmatch", bilingual=True) == le.RANK_BINILYRICS
    assert le.lyrics_source_rank("Musixmatch", bilingual=False) == le.RANK_MUSIXMATCH


# -------------------------------------------------------- letra de reserva
@pytest.mark.parametrize(
    "cand,nome,quer,reserva,esperado",
    [
        (None, "_provider_musixmatch", True, False, "seguir"),
        (_cand(bilingual=True), "_provider_binilyrics", True, False, "entregar"),
        (_cand(), "_provider_binilyrics", True, False, "reserva"),
        (_cand(), "_provider_binilyrics", False, False, "entregar"),
        (_cand(), "_provider_musixmatch", True, True, "seguir"),
        (_cand(bilingual=True), "_provider_musixmatch", True, True, "entregar"),
        (_cand(), "_provider_lrclib", True, False, "entregar"),
    ],
)
def test_acao_da_candidata(cand, nome, quer, reserva, esperado):
    assert _eng()._acao_da_candidata(cand, nome, quer, reserva) == esperado


def _cascata(eng, bini=None, mxm=None):
    for provider in eng.PROVIDERS:
        setattr(eng, provider, MagicMock(return_value=None))
    eng._provider_qobuz = MagicMock(return_value=None)
    eng._provider_binilyrics = MagicMock(return_value=bini)
    eng._provider_musixmatch = MagicMock(return_value=mxm)
    eng._provider_lrclib = MagicMock(return_value=None)
    return eng


def _run(eng):
    return eng.fetch_and_inject("/m/a.flac", "Art", "Tit", "Alb")


def test_bini_sem_traducao_cede_a_vez_ao_musixmatch_bilingue():
    eng = _cascata(
        _eng("pt"),
        bini=_cand(source="BiniLyrics"),
        mxm=_cand(bilingual=True),
    )
    r = _run(eng)
    assert r["source"] == "Musixmatch" and r["bilingual"] is True
    eng._provider_musixmatch.assert_called_once()
    eng._provider_lrclib.assert_not_called()


def test_qobuz_sem_traducao_cede_a_vez_a_fonte_ttml_bilingue():
    eng = _cascata(
        _eng("pt"),
        bini=_cand(source="BiniLyrics", bilingual=True),
    )
    eng._provider_qobuz = MagicMock(return_value=_cand(source="Qobuz"))
    r = _run(eng)
    assert r["source"] == "BiniLyrics" and r["bilingual"] is True
    eng._provider_binilyrics.assert_called_once()


def test_sem_bilingue_entrega_a_reserva_e_pula_o_lrclib():
    eng = _cascata(_eng("pt"), bini=_cand(source="BiniLyrics"), mxm=None)
    r = _run(eng)
    assert r["success"] and r["source"] == "BiniLyrics"
    assert r["bilingual"] is False
    # LRCLIB monolíngue nunca derruba a reserva (núcleo novo pode
    # consultá-la; a entrega continua sendo a reserva).


def test_sem_pedir_traducao_bini_e_entregue_na_hora():
    eng = _cascata(_eng(""), bini=_cand(source="BiniLyrics"))
    r = _run(eng)
    assert r["source"] == "BiniLyrics"
    eng._provider_musixmatch.assert_not_called()
