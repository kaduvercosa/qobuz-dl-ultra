"""O script manual que lista as opções do Musixmatch: leitura das respostas e o fluxo
completo contra um servidor falso (sem rede)."""

import argparse
from unittest.mock import MagicMock

from qobuz_dl.lyrics_engine import LyricsEngine
from qobuz_dl.settings import QobuzDLSettings

from tests.manual import listar_opcoes_musixmatch as lo

LRC = "[00:01.00]I love you so much\n[00:05.00]You and me forever"
PARES = [
    {
        "subtitle_matched_line": "I love you so much",
        "description": "Eu amo você demais",
        "selected_language": "pt",
    },
    {
        "subtitle_matched_line": "You and me forever",
        "description": "Você e eu para sempre",
        "selected_language": "pt",
    },
]


def _ok(body):
    return {"message": {"header": {"status_code": 200}, "body": body}}


def _macro(track_id, texto):
    return _ok(
        {
            "macro_calls": {
                "matcher.track.get": {
                    "message": {"body": {"track": {"track_id": track_id}}}
                },
                "track.subtitles.get": {
                    "message": {
                        "header": {"status_code": 200},
                        "body": {
                            "subtitle_list": [{"subtitle": {"subtitle_body": texto}}]
                        },
                    }
                },
            }
        }
    )


def _track(tid, nome="Song", album="Alb", isrc="USAAA1234567", sync=1):
    return {
        "track": {
            "track_id": tid,
            "commontrack_id": 9,
            "track_name": nome,
            "artist_name": "Art",
            "album_name": album,
            "track_length": 200,
            "track_isrc": isrc,
            "has_subtitles": sync,
        }
    }


def _engine():
    chamadas = []

    def get(url, params=None, **kw):
        metodo = url.rsplit("/", 1)[-1].split("?")[0]
        chamadas.append((metodo, dict(params or {})))
        if metodo == "token.get":
            corpo = _ok({"user_token": "tok"})
        elif metodo == "track.search":
            corpo = _ok(
                {"track_list": [_track(111), _track(222, album="Live", sync=0)]}
            )
        elif metodo == "macro.subtitles.get":
            tid = params.get("track_id") or 111  # sem track_id = a busca por nome
            corpo = _macro(tid, LRC) if tid == 111 else _macro(tid, "")
        elif metodo == "crowd.track.translations.get":
            corpo = _ok({"translations_list": [{"translation": d} for d in PARES]})
        else:
            corpo = {}
        r = MagicMock(status_code=200)
        r.json.return_value = corpo
        return r

    session = MagicMock()
    session.get.side_effect = get
    eng = LyricsEngine(
        session=session, settings=QobuzDLSettings(lyrics_translation_lang="pt")
    )
    eng.chamadas = chamadas
    return eng


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _sem_cache_de_token(monkeypatch):
    lo._TOKEN_CACHE.clear()
    monkeypatch.setattr(lo.time, "sleep", lambda *_: None)


def _args(**kw):
    base = dict(
        artista="Art",
        titulo="Song",
        album="Alb",
        duracao=200.0,
        isrc=None,
        idioma="pt",
        max=8,
        ver=None,
    )
    return argparse.Namespace(**{**base, **kw})


def test_parse_busca_le_os_campos_e_ignora_lixo():
    data = _ok({"track_list": [_track(1), {"x": 1}, {"track": {"nome": "sem id"}}]})
    opcoes = lo.parse_busca(data)
    assert [o["track_id"] for o in opcoes] == [1]
    assert opcoes[0]["isrc"] == "USAAA1234567" and opcoes[0]["tem_sync"] is True
    assert lo.parse_busca(None) == [] and lo.parse_busca({"message": {}}) == []


def test_letra_sincronizada_le_o_corpo_ou_devolve_none():
    assert lo.letra_sincronizada(_macro(1, LRC)) == LRC
    assert lo.letra_sincronizada({"message": {}}) is None


def test_coletar_junta_busca_e_marca_a_escolha_do_programa():
    eng = _engine()
    opcoes = lo.coletar(eng, _args(isrc="USAAA1234567"))
    ids = [o["track_id"] for o in opcoes]
    assert ids == [111, 222]  # sem repetir, mesmo achada por duas buscas
    assert "escolha com ISRC" in opcoes[0]["marcas"]
    assert "escolha sem ISRC" in opcoes[0]["marcas"]
    # o ISRC foi enviado na consulta do programa
    assert any(
        p.get("track_isrc") == "USAAA1234567"
        for m, p in eng.chamadas
        if m == "macro.subtitles.get"
    )


def test_verificar_aceita_a_opcao_completa_e_marca_a_sem_letra():
    eng = _engine()
    opcoes = lo.coletar(eng, _args())
    for o in opcoes:
        lo.verificar(eng, o, "pt")
    boa, sem_letra = opcoes
    assert boa["tem_sync_real"] and boa["traducoes"] == 2 and boa["veredito"].ok
    assert "OK" in lo.resumo_da_opcao(boa)
    assert not sem_letra["tem_sync_real"]
    assert "sem letra sincronizada" in lo.resumo_da_opcao(sem_letra)
    assert "(+0s)" in lo.linha_da_opcao(1, boa, 200.0)


def test_metadados_e_resumo_de_origem():
    resp = _ok(
        {
            "translations_list": [
                {
                    "translation": {
                        "subtitle_matched_line": "I love you so much",
                        "user_id": "mxm:abc123",
                        "app_id": "web",
                        "moderator": 1,
                        "role": ["admin"],
                        "effectiveness": 0.76,
                        "last_updated": "2026-02-18T11:50:34Z",
                    }
                },
                {"translation": {"subtitle_matched_line": "x", "user_id": "mxm:zzz"}},
                "lixo",
            ]
        }
    )
    meta = lo.metadados_traducoes(resp)
    assert len(meta) == 2 and meta[0]["papel"] == "admin" and meta[0]["moderador"]
    linha = lo.resumo_origem(meta)
    assert "2 autor(es)" in linha and "moderador em 1/2" in linha and "0.76" in linha
    assert lo.metadados_traducoes(None) == [] and lo.resumo_origem([]) == ""


def test_token_repete_quando_recusado_e_e_reaproveitado():
    respostas = [
        MagicMock(status_code=401),
        MagicMock(
            status_code=200, **{"json.return_value": _ok({"user_token": "novo"})}
        ),
    ]
    session = MagicMock()
    session.get.side_effect = respostas
    eng = LyricsEngine(session=session, settings=QobuzDLSettings())
    assert lo._token(eng) == "novo" and session.get.call_count == 2
    # outra execução da mesma sessão (outra música): não pede token de novo
    outro = LyricsEngine(session=MagicMock(), settings=QobuzDLSettings())
    assert lo._token(outro) == "novo" and outro.session.get.call_count == 0


def test_token_desiste_depois_de_tres_recusas():
    session = MagicMock()
    session.get.return_value = MagicMock(status_code=429)
    eng = LyricsEngine(session=session, settings=QobuzDLSettings())
    assert lo._token(eng) is None
