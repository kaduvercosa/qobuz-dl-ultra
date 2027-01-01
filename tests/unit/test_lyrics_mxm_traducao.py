"""Musixmatch com traducao no motor de letras e na cascata de fontes."""

from unittest.mock import MagicMock

import pytest

from qobuz_dl.lyrics_engine import LyricsCandidate, LyricsEngine, LyricsQuery
from qobuz_dl.settings import QobuzDLSettings

ORIG = [
    "I know that you are the one for me",
    "And I will never let you go",
    "You are all that I need tonight",
    "When the night is dark and cold",
    "I just want to hold you in my arms",
    "Baby you know that I love you",
    "And I will be there for you",
    "I can not live without you",
    "This is the way that it is",
    "We are what we are",
    "And that is all I know",
]
PT = [
    "Eu sei que você é a pessoa certa para mim",
    "E eu nunca vou te deixar ir",
    "Você é tudo o que eu preciso esta noite",
    "Quando a noite é escura e fria",
    "Eu só quero te abraçar nos meus braços",
    "Amor você sabe que eu te amo",
    "E eu vou estar lá por você",
    "Eu não consigo viver sem você",
    "É assim que as coisas são",
    "Nós somos o que somos",
    "E isso é tudo o que eu sei",
]
SYNC = "\n".join(f"[00:{i * 5:02d}.00]{t}" for i, t in enumerate(ORIG))
TOKEN_OK = {"message": {"header": {"status_code": 200}, "body": {"user_token": "tok"}}}


def _resp(dados=None, status=200):
    r = MagicMock()
    r.status_code = status
    r.json.return_value = dados
    return r


def _macro(status=None, track_id=777):
    body = {
        "macro_calls": {
            "matcher.track.get": {
                "message": {
                    "header": {"status_code": 200},
                    "body": {"track": {"track_id": track_id}},
                }
            },
            "track.subtitles.get": {
                "message": {
                    "header": {"status_code": 200},
                    "body": {"subtitle_list": [{"subtitle": {"subtitle_body": SYNC}}]},
                }
            },
        }
    }
    if status is not None:
        body["track_lyrics_translation_status"] = status
    return {"message": {"header": {"status_code": 200}, "body": body}}


def _traducoes(textos=PT, originais=ORIG, idioma="pt"):
    lista = [
        {
            "translation": {
                "description": t,
                "subtitle_matched_line": o,
                "selected_language": idioma,
            }
        }
        for o, t in zip(originais, textos, strict=False)
    ]
    return {
        "message": {
            "header": {"status_code": 200},
            "body": {"translations_list": lista},
        }
    }


def _engine(traducao, macro=None, lang="pt"):
    """Motor com sessao falsa: devolve token, a letra e a traducao conforme a URL."""
    chamadas = []

    def get(url, **kw):
        chamadas.append((url, kw.get("params", {})))
        if "token.get" in url:
            return _resp(TOKEN_OK)
        if "macro.subtitles.get" in url:
            return _resp(macro or _macro([{"from": "en", "to": "pt"}]))
        if "crowd.track.translations.get" in url:
            if isinstance(traducao, Exception):
                raise traducao
            if isinstance(traducao, int):
                return _resp(status=traducao)
            return _resp(traducao)
        return _resp(status=404)

    session = MagicMock()
    session.get.side_effect = get
    eng = LyricsEngine(
        session=session, settings=QobuzDLSettings(lyrics_translation_lang=lang)
    )
    eng.calls = chamadas
    return eng


def _query():
    return LyricsQuery(artist="A", track="T", album="Al", duration=60)


def _chamou_traducao(eng):
    return any("crowd.track.translations.get" in u for u, _ in eng.calls)


# ---------------------------------------------------- provedor Musixmatch isolado
def test_traducao_completa_vira_letra_bilingue_com_o_mesmo_tempo():
    eng = _engine(_traducoes())
    c = eng._provider_musixmatch(_query())
    assert c.bilingual and c.source == "Musixmatch" and c.synchronized
    assert c.language == "unknown+pt" or c.language.endswith("+pt")
    linhas = c.text.splitlines()
    # original e traducao no MESMO timestamp, original primeiro
    assert linhas[0] == f"[00:00.00]{ORIG[0]}"
    assert linhas[1] == f"[00:00.00]{PT[0]}"
    assert len(linhas) == 2 * len(ORIG)


def test_pede_o_status_das_traducoes_junto_da_letra():
    eng = _engine(_traducoes())
    eng._provider_musixmatch(_query())
    macro = next(p for u, p in eng.calls if "macro.subtitles.get" in u)
    assert macro["part"] == "track_lyrics_translation_status"
    trad = next(p for u, p in eng.calls if "crowd.track.translations.get" in u)
    assert trad["track_id"] == 777 and trad["selected_language"] == "pt"


def test_traducao_incompleta_mantem_so_a_letra_original():
    eng = _engine(_traducoes(PT[:-1], ORIG[:-1]))
    c = eng._provider_musixmatch(_query())
    assert not c.bilingual
    assert c.text == SYNC


def test_idioma_errado_mantem_so_a_letra_original():
    es = [
        "Yo sé que tú eres la persona para mí",
        "Y yo nunca te voy a dejar ir",
        "Tú eres todo lo que necesito esta noche",
        "Cuando la noche es oscura y fría",
        "Yo solo quiero abrazarte en mis brazos",
        "Amor tú sabes que yo te quiero",
        "Y yo voy a estar ahí para ti",
        "Yo no puedo vivir sin ti",
        "Así es como son las cosas",
        "Nosotros somos lo que somos",
        "Y eso es todo lo que yo sé",
    ]
    eng = _engine(_traducoes(es, idioma=None))
    c = eng._provider_musixmatch(_query())
    assert not c.bilingual and c.text == SYNC


def test_status_sem_o_idioma_nao_chega_a_pedir_traducao():
    eng = _engine(_traducoes(), macro=_macro([{"from": "en", "to": "es"}]))
    c = eng._provider_musixmatch(_query())
    assert not c.bilingual
    assert not _chamou_traducao(eng)


def test_sem_status_na_resposta_ainda_tenta_e_verifica():
    eng = _engine(_traducoes(), macro=_macro(None))
    assert eng._provider_musixmatch(_query()).bilingual
    assert _chamou_traducao(eng)


@pytest.mark.parametrize("falha", [500, RuntimeError("rede")])
def test_erro_na_traducao_nunca_perde_a_letra_sincronizada(falha):
    eng = _engine(falha)
    c = eng._provider_musixmatch(_query())
    assert c is not None and not c.bilingual and c.text == SYNC


def test_sem_pedido_de_traducao_nao_pede_nada_a_mais():
    eng = _engine(_traducoes(), lang="")
    c = eng._provider_musixmatch(_query())
    assert not c.bilingual and not _chamou_traducao(eng)
    macro = next(p for u, p in eng.calls if "macro.subtitles.get" in u)
    assert "part" not in macro


def test_variavel_de_ambiente_desliga_a_traducao(monkeypatch):
    monkeypatch.setenv("QOBUZ_DL_MXM_TRADUCAO", "off")
    eng = _engine(_traducoes())
    c = eng._provider_musixmatch(_query())
    assert not c.bilingual and not _chamou_traducao(eng)


def test_letra_ja_no_idioma_pedido_nao_e_traduzida():
    pt_sync = "\n".join(f"[00:{i * 5:02d}.00]{t}" for i, t in enumerate(PT))
    macro = _macro([{"from": "pt", "to": "pt"}])
    corpo = macro["message"]["body"]["macro_calls"]["track.subtitles.get"]["message"][
        "body"
    ]
    corpo["subtitle_list"][0]["subtitle"]["subtitle_body"] = pt_sync
    eng = _engine(_traducoes(PT, PT), macro=macro)
    c = eng._provider_musixmatch(_query())
    assert not c.bilingual and c.text == pt_sync


# ------------------------------------------------------------------ a cascata
def _cascata(settings_lang="pt", bini=None, mxm=None, lrclib=None):
    eng = LyricsEngine(
        session=MagicMock(),
        settings=QobuzDLSettings(lyrics_translation_lang=settings_lang),
    )
    eng._inject_metadata = MagicMock(return_value=True)
    eng._save_lrc_file = MagicMock(return_value=True)
    for provider in eng.PROVIDERS:
        setattr(eng, provider, MagicMock(return_value=None))
    eng._provider_qobuz = MagicMock(return_value=None)
    eng._provider_binilyrics = MagicMock(return_value=bini)
    eng._provider_musixmatch = MagicMock(return_value=mxm)
    eng._provider_lrclib = MagicMock(return_value=lrclib)
    return eng


def _cand(source, bilingual=False):
    texto = "[00:01.00]x\n[00:01.00]xis" if bilingual else "[00:01.00]x"
    return LyricsCandidate(
        texto,
        source,
        True,
        language="en+pt" if bilingual else "en",
        bilingual=bilingual,
        translation_kind="humana" if bilingual else "",
    )


def _rodar(eng, **kw):
    return eng.fetch_and_inject("/m/a.flac", "Art", "Tit", "Alb", **kw)


def test_bilingue_do_musixmatch_vence_binilyrics_sem_traducao():
    eng = _cascata(bini=_cand("BiniLyrics"), mxm=_cand("Musixmatch", True))
    r = _rodar(eng)
    assert r["source"] == "Musixmatch" and r["bilingual"] is True
    assert not eng._provider_lrclib.called


def test_musixmatch_sem_traducao_nao_derruba_o_binilyrics():
    eng = _cascata(bini=_cand("BiniLyrics"), mxm=_cand("Musixmatch"))
    r = _rodar(eng)
    assert r["source"] == "BiniLyrics" and r["bilingual"] is False
    assert not eng._provider_lrclib.called  # LRCLIB nao traduz: nem e' consultada


def test_musixmatch_sem_nada_entrega_o_binilyrics():
    eng = _cascata(bini=_cand("BiniLyrics"), mxm=None)
    assert _rodar(eng)["source"] == "BiniLyrics"


def test_binilyrics_bilingue_encerra_sem_consultar_o_musixmatch():
    eng = _cascata(bini=_cand("BiniLyrics", True), mxm=_cand("Musixmatch", True))
    assert _rodar(eng)["source"] == "BiniLyrics"
    assert not eng._provider_musixmatch.called


def test_sem_pedido_de_traducao_a_cascata_nao_muda():
    eng = _cascata(
        settings_lang="", bini=_cand("BiniLyrics"), mxm=_cand("Musixmatch", True)
    )
    assert _rodar(eng)["source"] == "BiniLyrics"
    assert not eng._provider_musixmatch.called


def test_better_than_continua_valendo_com_a_letra_de_reserva():
    # better_than=4: Musixmatch (4) nao e' consultado; a reserva do BiniLyrics sai.
    eng = _cascata(bini=_cand("BiniLyrics"), mxm=_cand("Musixmatch", True))
    assert _rodar(eng, better_than=4)["source"] == "BiniLyrics"
    assert not eng._provider_musixmatch.called


def test_qobuz_sincronizada_sem_traducao_continua_sendo_a_primeira():
    eng = _cascata(
        settings_lang="", bini=_cand("BiniLyrics"), mxm=_cand("Musixmatch", True)
    )
    eng._provider_qobuz = MagicMock(return_value=_cand("Qobuz"))
    assert _rodar(eng)["source"] == "Qobuz"
    assert not eng._provider_binilyrics.called


def test_ranking_musixmatch_bilingue_vale_como_binilyrics():
    from qobuz_dl.lyrics_engine import (
        RANK_BINILYRICS,
        RANK_MUSIXMATCH,
        lyrics_source_rank,
    )

    assert lyrics_source_rank("Musixmatch", bilingual=True) == RANK_BINILYRICS
    assert lyrics_source_rank("Musixmatch", bilingual=False) == RANK_MUSIXMATCH
