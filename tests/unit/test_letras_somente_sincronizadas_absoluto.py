"""Regra absoluta: só sincronizada, nunca plain; LrcRed forte x fraco."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from mutagen.flac import FLAC

from qobuz_dl import retro_tagger
from qobuz_dl.letras import conversao_lrc
from qobuz_dl.lyrics_engine import (
    LyricsCandidate,
    LyricsEngine,
    LyricsQuery,
    _identidade_forte,
    _normalizar_candidata,
    _validar_candidata,
)
from qobuz_dl.settings import QobuzDLSettings

from .test_metadata_tagging import _flac_minimo

pytestmark = pytest.mark.unit

SYNC = "[00:01.00]Hello world\n[00:05.00]Second line"
PLAIN = "Hello world\nSecond line"
TTML_SYNC = """<tt xmlns="http://www.w3.org/ns/ttml"
 xmlns:itunes="http://music.apple.com/lyric-ttml-internal"
 xmlns:ttm="http://www.w3.org/ns/ttml#metadata" xml:lang="en">
 <head><metadata><iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">
 <translations><translation type="subtitle" xml:lang="pt-BR">
 <text for="L1">Olá mundo</text><text for="L2">Segunda linha</text>
 </translation></translations>
 </iTunesMetadata></metadata></head>
 <body><div>
 <p begin="1.000" end="4.000" itunes:key="L1"><span begin="1.000" end="2.000">Hello</span> <span begin="2.000" end="3.000">world</span></p>
 <p begin="5.000" end="8.000" itunes:key="L2">Second line</p>
 </div></body></tt>"""
TTML_PLAIN = (
    '<tt xmlns="http://www.w3.org/ns/ttml"><body><div>'
    "<p>Hello world</p><p>Second line</p></div></body></tt>"
)


def _flac(tmp_path, tags=None, nome="faixa.flac"):
    caminho = _flac_minimo(tmp_path / nome)
    audio = FLAC(caminho)
    for chave, valor in (tags or {}).items():
        audio[chave] = [valor]
    audio.save()
    return caminho


def _query(**kwargs):
    dados = {
        "artist": "PRISCILLA",
        "track": "HIGH",
        "album": "Álbum",
        "duration": 132,
        "isrc": "BRXXX2600001",
        "upc": None,
        "video_id": None,
    }
    dados.update(kwargs)
    return LyricsQuery(**dados)


def test_candidata_plain_e_misturada_nunca_passa():
    query = _query()
    assert _validar_candidata(LyricsCandidate(PLAIN, "Qobuz", False), query) is None
    assert _validar_candidata(LyricsCandidate(PLAIN, "Qobuz", True), query) is None
    misturada = _validar_candidata(
        LyricsCandidate(f"plain solta\n{SYNC}\noutra plain", "Qobuz", True),
        query,
    )
    assert misturada is not None
    assert "plain solta" not in misturada.text
    assert "outra plain" not in misturada.text
    assert misturada.synchronized is True


def test_traducao_plain_separada_nao_entra_e_mesmo_timestamp():
    from ultra_core.letras.ttml import letra_de_ttml

    estruturada = letra_de_ttml(TTML_SYNC, idioma_traducao="pt-BR")
    candidata = LyricsCandidate(
        "[00:01.00]Hello world\n[00:09.00]Olá mundo\n"
        "[00:05.00]Second line\n[00:12.00]Segunda linha",
        "LrcRed",
        True,
        language="en+pt",
        bilingual=True,
        translation_kind="humana",
        estruturada=estruturada,
    )
    validada = _normalizar_candidata(candidata, _query(), word_sync=False)
    assert validada is not None
    assert "[00:01.00]Hello world\n[00:01.00]Olá mundo" in validada.text
    assert "[00:05.00]Second line\n[00:05.00]Segunda linha" in validada.text
    assert "<00:" not in validada.text

    palavra = _normalizar_candidata(candidata, _query(), word_sync=True)
    assert palavra is not None
    assert "<00:01.00>Hello" in palavra.text
    assert "[00:01.00]Olá mundo" in palavra.text


def test_identidade_forte_vence_duracao_e_fraca_recusa():
    forte = LyricsCandidate(
        "[00:01.00]verso\n[02:28.00]último",
        "LrcRed",
        True,
        isrc="BRXXX2600001",
        duration=148,
        track="HIGH",
        artist="PRISCILLA",
    )
    assert _identidade_forte(forte, _query()) is True
    assert _validar_candidata(forte, _query()) is not None

    fraca = LyricsCandidate(
        forte.text,
        "LrcRed",
        True,
        isrc="",
        duration=148,
        track="HIGH",
        artist="PRISCILLA",
    )
    assert _identidade_forte(fraca, _query()) is False
    assert _validar_candidata(fraca, _query()) is None

    isrc_diferente = LyricsCandidate(
        forte.text,
        "LrcRed",
        True,
        isrc="BRXXX2600002",
        duration=148,
        track="HIGH",
        artist="PRISCILLA",
    )
    assert _validar_candidata(isrc_diferente, _query()) is None

    versao_divergente = LyricsCandidate(
        forte.text,
        "LrcRed",
        True,
        isrc="BRXXX2600001",
        duration=148,
        track="HIGH (Live)",
        artist="PRISCILLA",
    )
    assert _identidade_forte(versao_divergente, _query()) is False
    assert _validar_candidata(versao_divergente, _query()) is None


def _engine_lrcred(respostas, *, word_sync=False):
    eng = LyricsEngine(
        session=MagicMock(),
        settings=SimpleNamespace(
            only_synced_lyrics=False,
            lyrics_translation_lang="pt-BR",
            lyrics_word_sync=word_sync,
        ),
    )
    assert eng.settings.only_synced_lyrics is True

    def get(url, **kwargs):
        resposta = MagicMock()
        payload = respostas.get(url)
        if payload is None:
            resposta.status_code = 404
            resposta.text = ""
            resposta.json.return_value = {}
        elif isinstance(payload, dict):
            resposta.status_code = 200
            resposta.text = ""
            resposta.json.return_value = payload
        else:
            resposta.status_code = 200
            resposta.text = payload
            resposta.json.return_value = {}
        return resposta

    eng._extra_providers._get = get
    return eng


TTML_PRISCILLA = """<tt xmlns="http://www.w3.org/ns/ttml" xml:lang="en">
<body><div><p begin="1.000" end="3.000">verso um</p>
<p begin="148.000" end="150.000">último verso</p></div></body></tt>"""


def test_lrcred_direto_isrc_forte_aceita_212_contra_228():
    eng = _engine_lrcred({"https://lrc.red/s/BRXXX2600001.ttml": TTML_PRISCILLA})
    candidata = eng._consultar_fonte("_provider_lrcred", _query(), None)
    assert candidata is not None
    assert candidata.source == "LrcRed"
    assert "último verso" in candidata.text


def test_lrcred_busca_forte_aceita_e_fraca_recusa():
    busca_forte = {
        "hits": [
            {
                "isrc": "BRXXX2600001",
                "title": "HIGH",
                "artist": "PRISCILLA",
                "album": "Álbum",
                "duration": 148,
            }
        ]
    }
    eng = _engine_lrcred(
        {
            "https://lrc.red/search.json": busca_forte,
            "https://lrc.red/s/BRXXX2600001.ttml": TTML_PRISCILLA,
        }
    )
    # Direto falharia sem a URL; aqui o direto existe e também é forte.
    assert eng._provider_lrcred(_query()) is not None

    busca_fraca = {
        "hits": [
            {
                "isrc": "BRXXX2600009",
                "title": "HIGH",
                "artist": "PRISCILLA",
                "album": "Álbum",
                "duration": 148,
            }
        ]
    }
    eng = _engine_lrcred(
        {
            "https://lrc.red/search.json": busca_fraca,
            "https://lrc.red/s/BRXXX2600009.ttml": TTML_PRISCILLA,
        }
    )
    assert eng._provider_lrcred(_query(isrc=None)) is None


def test_lrcred_ttml_plain_forte_recusa():
    eng = _engine_lrcred({"https://lrc.red/s/BRXXX2600001.ttml": TTML_PLAIN})
    assert eng._provider_lrcred(_query()) is None


def test_existente_plain_sobe_com_sidecar_sincronizado_e_unsynced_sai(tmp_path):
    caminho = _flac(
        tmp_path,
        {"LYRICS": PLAIN, "UNSYNCEDLYRICS": PLAIN, "LYRICS-PT": "Olá mundo"},
    )
    (tmp_path / "faixa.lrc").write_text(SYNC + "\n", encoding="utf-8")
    estado = retro_tagger.inspect_existing_lyrics(str(caminho))
    assert estado["is_synced"] is True
    assert estado["has_plain"] is True
    assert "UNSYNCEDLYRICS" in estado["plain_sources"]

    alterou, _texto = conversao_lrc.converter_letra_existente(
        str(caminho),
        formato="lrc",
        local="embutida",
        word_sync=False,
        only_synced=False,
    )
    assert alterou is True
    audio = FLAC(str(caminho))
    assert audio["LYRICS"][0] == SYNC
    assert "UNSYNCEDLYRICS" not in audio
    # Campo plain sem substituta sincronizada fica intocado.
    assert audio["LYRICS-PT"][0] == "Olá mundo"
    # Idempotente.
    alterou2, _ = conversao_lrc.converter_letra_existente(
        str(caminho), formato="lrc", local="embutida", only_synced=False
    )
    assert alterou2 is False


def test_sem_sincronizada_nada_grava_nem_apaga(tmp_path):
    caminho = _flac(tmp_path, {"LYRICS": PLAIN, "UNSYNCEDLYRICS": PLAIN})
    (tmp_path / "faixa.lrc").write_text(PLAIN + "\n", encoding="utf-8")
    (tmp_path / "faixa.ttml").write_text(TTML_PLAIN, encoding="utf-8")
    alterou, texto = conversao_lrc.converter_letra_existente(
        str(caminho), formato="ambos", local="ambos", only_synced=False
    )
    assert (alterou, texto) == (False, "")
    audio = FLAC(str(caminho))
    assert audio["LYRICS"][0] == PLAIN
    assert audio["UNSYNCEDLYRICS"][0] == PLAIN
    assert (tmp_path / "faixa.lrc").read_text(encoding="utf-8") == PLAIN + "\n"
    assert (tmp_path / "faixa.ttml").read_text(encoding="utf-8") == TTML_PLAIN


def test_ttml_plain_sobe_para_sincronizado_e_word_sync(tmp_path):
    caminho = _flac(
        tmp_path,
        {"LYRICS": PLAIN, "LYRICS_TTML": TTML_PLAIN},
    )
    (tmp_path / "faixa.ttml").write_text(TTML_SYNC, encoding="utf-8")
    alterou, _texto = conversao_lrc.converter_letra_existente(
        str(caminho),
        formato="ambos",
        local="ambos",
        word_sync=True,
        idioma_alvo="pt",
        only_synced=False,
    )
    assert alterou is True
    audio = FLAC(str(caminho))
    assert "<00:01.00>Hello" in audio["LYRICS"][0]
    assert "[00:01.00]Olá mundo" in audio["LYRICS"][0]
    assert "begin=" in audio["LYRICS_TTML"][0]
    assert "<00:01.00>Hello" in (tmp_path / "faixa.lrc").read_text(encoding="utf-8")


def test_word_sync_false_tira_palavra_e_true_sobe_do_ttml(tmp_path):
    caminho = _flac(tmp_path, {"LYRICS": SYNC, "LYRICS_TTML": TTML_SYNC})
    alterou, _ = conversao_lrc.converter_letra_existente(
        str(caminho), formato="lrc", local="embutida", word_sync=True
    )
    assert alterou is True
    assert "<00:01.00>Hello" in FLAC(str(caminho))["LYRICS"][0]

    alterou, _ = conversao_lrc.converter_letra_existente(
        str(caminho), formato="lrc", local="embutida", word_sync=False
    )
    assert alterou is True
    assert "<00:" not in FLAC(str(caminho))["LYRICS"][0]


def test_deliver_plain_nao_grava_e_settings_false_forcado(tmp_path):
    caminho = _flac(tmp_path, {"LYRICS": PLAIN})
    settings = QobuzDLSettings(only_synced_lyrics=False)
    assert settings.only_synced_lyrics is True
    eng = LyricsEngine(session=MagicMock(), settings=settings)
    resultado = {"success": True, "synchronized": True}
    assert (
        eng._deliver(
            str(caminho),
            LyricsCandidate(PLAIN, "Qobuz", False),
            resultado,
        )
        is False
    )
    assert resultado["success"] is False
    assert FLAC(str(caminho))["LYRICS"][0] == PLAIN


def test_extract_qobuz_remove_plain_original_e_traducao():
    eng = LyricsEngine(session=MagicMock(), settings=QobuzDLSettings())
    extraido = eng.extract_qobuz_lyrics(
        {
            "original": {
                "lang": "en",
                "lines": [{"start": 1000, "line": "Hello world"}],
            }
        },
        {
            "translation": {
                "lang": "pt",
                "lines": [{"line": "Olá mundo sem tempo"}],
            }
        },
    )
    assert extraido["plain"] == ""
    assert "Hello world" in extraido["synced"]
    assert extraido["translations"] == []


def test_ttml_so_embutido_grava_sem_lrc(tmp_path):
    caminho = _flac(tmp_path, {})
    eng = LyricsEngine(session=MagicMock(), settings=QobuzDLSettings())
    assert eng._inject_metadata(str(caminho), "", texto_ttml=TTML_SYNC) is True
    assert "begin=" in FLAC(str(caminho))["LYRICS_TTML"][0]
    caminho2 = _flac(tmp_path, {}, nome="outra.flac")
    assert eng._inject_metadata(str(caminho2), "", texto_ttml=TTML_PLAIN) is False
    assert "LYRICS_TTML" not in FLAC(str(caminho2))


def test_campo_plain_outro_idioma_nao_sai_sem_substituta(tmp_path):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": "[00:01.00]Hello world\n[00:01.00]Olá mundo",
            "LYRICS-LANGUAGE": "en+pt",
            "LYRICS-BILINGUAL": "1",
            "LYRICS-ES": "Hola mundo",
        },
    )
    conversao_lrc.converter_letra_existente(
        str(caminho), formato="lrc", local="embutida"
    )
    assert FLAC(str(caminho))["LYRICS-ES"][0] == "Hola mundo"


def test_ttml_misto_nao_copia_verso_sem_tempo(tmp_path):
    caminho = _flac(tmp_path, {"LYRICS_TTML": TTML_PLAIN})
    misto = (
        '<tt xmlns="http://www.w3.org/ns/ttml" xml:lang="en"><body><div>'
        '<p begin="1.000" end="3.000">Hello world</p>'
        "<p>verso sem tempo</p></div></body></tt>"
    )
    (tmp_path / "faixa.ttml").write_text(misto, encoding="utf-8")
    conversao_lrc.converter_letra_existente(
        str(caminho), formato="ttml", local="embutida"
    )
    gravado = FLAC(str(caminho))["LYRICS_TTML"][0]
    assert "Hello world" in gravado
    assert "verso sem tempo" not in gravado


def test_lrcred_fraca_album_correto_vence_duracao():
    busca = {
        "hits": [
            {
                "isrc": "BRXXX2600010",
                "title": "HIGH",
                "artist": "PRISCILLA",
                "album": "Coletânea",
                "duration": 132,
            },
            {
                "isrc": "BRXXX2600011",
                "title": "HIGH",
                "artist": "PRISCILLA",
                "album": "Álbum",
                "duration": 133,
            },
        ]
    }
    ttml = (
        '<tt xmlns="http://www.w3.org/ns/ttml" xml:lang="en"><body><div>'
        '<p begin="1.000" end="3.000">verso</p></div></body></tt>'
    )
    eng = _engine_lrcred(
        {
            "https://lrc.red/search.json": busca,
            "https://lrc.red/s/BRXXX2600010.ttml": ttml.replace("verso", "coletanea"),
            "https://lrc.red/s/BRXXX2600011.ttml": ttml.replace("verso", "album certo"),
        }
    )
    candidata = eng._provider_lrcred(_query(isrc=None))
    assert candidata is not None
    assert "album certo" in candidata.text


def test_ttml_misto_preserva_traducoes_de_todos_idiomas(tmp_path):
    caminho = _flac(tmp_path, {"LYRICS_TTML": TTML_PLAIN})
    misto = """<tt xmlns="http://www.w3.org/ns/ttml"
     xmlns:itunes="http://music.apple.com/lyric-ttml-internal" xml:lang="en">
     <head><metadata><iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">
     <translations>
     <translation type="subtitle" xml:lang="pt-BR"><text for="L1">Olá mundo</text><text for="L2">sem tempo</text></translation>
     <translation type="subtitle" xml:lang="es"><text for="L1">Hola mundo</text></translation>
     </translations></iTunesMetadata></metadata></head>
     <body><div>
     <p begin="1.000" end="3.000" itunes:key="L1">Hello world</p>
     <p itunes:key="L2">verso sem tempo</p>
     </div></body></tt>"""
    (tmp_path / "faixa.ttml").write_text(misto, encoding="utf-8")
    conversao_lrc.converter_letra_existente(
        str(caminho), formato="ttml", local="embutida"
    )
    gravado = FLAC(str(caminho))["LYRICS_TTML"][0]
    assert "Olá mundo" in gravado
    assert "Hola mundo" in gravado
    assert "verso sem tempo" not in gravado


def test_campo_traducao_ausente_nasce_dos_pares(tmp_path):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": "[00:01.00]Hello world\n[00:01.00]Olá mundo",
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
            "LYRICS_TTML": TTML_SYNC,
        },
    )
    conversao_lrc.converter_letra_existente(
        str(caminho),
        formato="lrc",
        local="embutida",
        criar_campo_ausente=True,
        layout="separadas",
        forcar=True,
    )
    campo = FLAC(str(caminho))["LYRICS-PT"][0]
    assert "[00:01.00]Olá mundo" in campo


def test_campo_criado_alinhado_e_completo_dos_pares_finais(tmp_path):
    # TTML com outro relógio e tradução parcial; principal bilíngue
    # completa manda nos tempos e na cobertura do campo criado.
    ttml_parcial = TTML_SYNC.replace('begin="1.000"', 'begin="2.000"').replace(
        '<text for="L2">Segunda linha</text>', ""
    )
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": (
                "[00:01.00]Hello world\n[00:01.00]Olá mundo\n"
                "[00:05.00]Second line\n[00:05.00]Segunda linha"
            ),
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
            "LYRICS_TTML": ttml_parcial,
        },
    )
    conversao_lrc.converter_letra_existente(
        str(caminho),
        formato="lrc",
        local="embutida",
        criar_campo_ausente=True,
        layout="separadas",
        forcar=True,
    )
    campo = FLAC(str(caminho))["LYRICS-PT"][0]
    assert "[00:01.00]Olá mundo" in campo
    assert "[00:05.00]Segunda linha" in campo
    assert "[00:02.00]" not in campo


def test_ttml_misto_mono_nao_apaga_traducao_do_lrc(tmp_path):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": "[00:01.00]Hello world\n[00:01.00]Olá mundo",
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
        },
    )
    misto = (
        '<tt xmlns="http://www.w3.org/ns/ttml" xml:lang="en"><body><div>'
        '<p begin="1.000" end="3.000">Hello world</p>'
        "<p>verso sem tempo</p></div></body></tt>"
    )
    (tmp_path / "faixa.ttml").write_text(misto, encoding="utf-8")
    conversao_lrc.converter_letra_existente(
        str(caminho), formato="ttml", local="embutida"
    )
    gravado = FLAC(str(caminho))["LYRICS_TTML"][0]
    assert "Olá mundo" in gravado
    assert "verso sem tempo" not in gravado


def test_ttml_misto_xml_id_sem_traducao_orfa(tmp_path):
    caminho = _flac(tmp_path, {"LYRICS_TTML": TTML_PLAIN})
    misto = """<tt xmlns="http://www.w3.org/ns/ttml"
     xmlns:itunes="http://music.apple.com/lyric-ttml-internal" xml:lang="en">
     <head><metadata><iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">
     <translations><translation type="subtitle" xml:lang="pt-BR">
     <text for="L1">Olá mundo</text><text for="L2">órfã</text>
     </translation></translations></iTunesMetadata></metadata></head>
     <body><div>
     <p begin="1.000" end="3.000" xml:id="L1">Hello world</p>
     <p xml:id="L2">verso sem tempo</p>
     </div></body></tt>"""
    (tmp_path / "faixa.ttml").write_text(misto, encoding="utf-8")
    conversao_lrc.converter_letra_existente(
        str(caminho), formato="ttml", local="embutida"
    )
    gravado = FLAC(str(caminho))["LYRICS_TTML"][0]
    assert 'for="L2"' not in gravado
    assert "órfã" not in gravado


def test_campo_nao_grava_espanhol_como_portugues(tmp_path):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": (
                "[00:01.00]Hello world\n[00:01.00]Hola mundo\n"
                "[00:05.00]Second line\n[00:05.00]Adiós"
            ),
            "LYRICS_LANG": "en+es",
            "LYRICS_BILINGUAL": "1",
            "LYRICS_TTML": TTML_SYNC,
        },
    )
    conversao_lrc.converter_letra_existente(
        str(caminho),
        formato="lrc",
        local="embutida",
        criar_campo_ausente=True,
        layout="separadas",
        forcar=True,
    )
    campo = FLAC(str(caminho))["LYRICS-PT"][0]
    assert "Olá mundo" in campo
    assert "Hola" not in campo
    assert "Adiós" not in campo


def test_ttml_misto_mono_mantem_palavra_e_ganha_traducao(tmp_path):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": "[00:01.00]Hello world\n[00:01.00]Olá mundo",
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
        },
    )
    misto = (
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" '
        'xml:lang="en"><body><div>'
        '<p begin="1.000" end="3.000" itunes:key="L1">'
        '<span begin="1.000" end="2.000">Hello</span> '
        '<span begin="2.000" end="3.000">world</span></p>'
        "<p>verso sem tempo</p></div></body></tt>"
    )
    (tmp_path / "faixa.ttml").write_text(misto, encoding="utf-8")
    conversao_lrc.converter_letra_existente(
        str(caminho), formato="ttml", local="embutida", word_sync=True
    )
    gravado = FLAC(str(caminho))["LYRICS_TTML"][0]
    assert "Olá mundo" in gravado
    assert '<span begin="1.000"' in gravado
    assert "verso sem tempo" not in gravado


def test_mesclar_ttml_cobertura_ocorrencia_e_ids():
    from qobuz_dl.letras.conversao_lrc import _mesclar_traducao_ttml

    base = (
        '<tt xmlns="http://www.w3.org/ns/ttml" xml:lang="en"><body><div>'
        '<p begin="10.000" end="12.000" xml:id="L2">Stay</p>'
        '<p begin="40.000" end="42.000">Stay</p>'
        "<p>sem tempo</p></div></body></tt>"
    )
    gravado = _mesclar_traducao_ttml(base, [(40000, "Stay", "Fique")], "pt")
    assert gravado.index("<head>") < gravado.index("<body>")
    assert 'for="L1"' in gravado  # 2ª ocorrência, id livre (L2 reservado)
    assert "Fique" in gravado
    # Cobertura incompleta devolve vazio p/ derivar do LRC inteiro.
    assert (
        _mesclar_traducao_ttml(
            base, [(10000, "Stay", "Fique"), (5000, "Gone", "Foi")], "pt"
        )
        == ""
    )


def test_mesclar_ttml_ids_e_pontuacao():
    from qobuz_dl.letras.conversao_lrc import _mesclar_traducao_ttml

    base = (
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" '
        'xml:lang="en"><body><div>'
        '<p begin="1.000" end="3.000" itunes:key="V1" xml:id="L1">'
        '<span begin="1.000" end="2.000">Hello</span> world.</p>'
        '<p begin="5.000" end="7.000">Second line</p>'
        "<p>sem tempo</p></div></body></tt>"
    )
    gravado = _mesclar_traducao_ttml(
        base,
        [(1000, "Hello world", "Olá mundo"), (5000, "Second line", "Segunda")],
        "pt",
    )
    assert gravado.count('xml:id="L1"') == 1
    assert 'for="V1"' in gravado
    assert 'for="L2"' in gravado
    assert '<span begin="1.000"' in gravado
    assert "Segunda" in gravado


def test_mesclar_ttml_japones_relogios_diferentes():
    from qobuz_dl.letras.conversao_lrc import _mesclar_traducao_ttml

    base = (
        '<tt xmlns="http://www.w3.org/ns/ttml" xml:lang="ja"><body><div>'
        '<p begin="1.000" end="2.000" xml:id="L1">こう</p>'
        '<p begin="3.000" end="4.000" xml:id="L2">ろう</p>'
        "<p>sem tempo</p></div></body></tt>"
    )
    gravado = _mesclar_traducao_ttml(
        base, [(2600, "こう", "assim"), (4600, "ろう", "vamos")], "pt"
    )
    assert 'for="L1">assim' in gravado
    assert 'for="L2">vamos' in gravado


def test_mesclar_ttml_unicode_nfc():
    from qobuz_dl.letras.conversao_lrc import _mesclar_traducao_ttml

    base = (
        '<tt xmlns="http://www.w3.org/ns/ttml" xml:lang="ja"><body><div>'
        '<p begin="1.000" end="3.000" xml:id="L1">'
        '<span begin="1.000" end="2.000">ありがとうね</span></p>'
        "<p>sem tempo</p></div></body></tt>"
    )
    decomposto = "ありか\u3099とうね"
    gravado = _mesclar_traducao_ttml(base, [(1000, decomposto, "obrigado")], "pt")
    assert 'for="L1">obrigado' in gravado
    assert '<span begin="1.000"' in gravado


def test_mesclar_ttml_turco_caixa():
    from qobuz_dl.letras.conversao_lrc import _mesclar_traducao_ttml

    base = (
        '<tt xmlns="http://www.w3.org/ns/ttml" xml:lang="tr"><body><div>'
        '<p begin="1.000" end="3.000" xml:id="L1">'
        '<span begin="1.000" end="2.000">SENİ</span> SEVMEK</p>'
        "<p>sem tempo</p></div></body></tt>"
    )
    gravado = _mesclar_traducao_ttml(base, [(1000, "Seni sevmek", "Amar você")], "pt")
    assert 'for="L1">Amar você' in gravado
    assert '<span begin="1.000"' in gravado


def test_mesclar_ttml_verso_ingles_em_raiz_turca():
    from qobuz_dl.letras.conversao_lrc import _mesclar_traducao_ttml

    base = (
        '<tt xmlns="http://www.w3.org/ns/ttml" xml:lang="tr"><body><div>'
        '<p begin="1.000" end="3.000" xml:id="L1" xml:lang="en">'
        '<span begin="1.000" end="2.000">I</span> MISS YOU</p>'
        "<p>sem tempo</p></div></body></tt>"
    )
    gravado = _mesclar_traducao_ttml(base, [(1000, "I miss you", "Saudade")], "pt")
    assert 'for="L1">Saudade' in gravado
    assert '<span begin="1.000"' in gravado


def test_devin167_ttml_nao_apaga_unsynced_exclusivo(tmp_path):
    caminho = _flac(
        tmp_path,
        {"LYRICS_TTML": TTML_SYNC, "UNSYNCEDLYRICS": "tradução exclusiva"},
    )
    conversao_lrc.converter_letra_existente(
        str(caminho), formato="ttml", local="embutida", idioma_alvo="pt"
    )
    assert FLAC(str(caminho))["UNSYNCEDLYRICS"][0] == "tradução exclusiva"
    assert conversao_lrc.remover_unsynced_plain(str(caminho)) is False


def test_devin167_offset_nao_bloqueia_bilingue(tmp_path):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": "[offset:+500]\n[00:01.00]Hello world\n[00:05.00]Second line",
            "LYRICS_LANG": "en",
            "LYRICS-PT": "[00:01.00]Olá mundo\n[00:05.00]Segunda linha",
        },
    )
    alterou, _ = conversao_lrc.converter_letra_existente(
        str(caminho), formato="lrc", local="embutida", idioma_alvo="pt"
    )
    assert alterou is True
    letra = FLAC(str(caminho))["LYRICS"][0]
    assert "Olá mundo" in letra and "[offset:" not in letra


def test_devin167_word_e_campo_mantem_relogio_do_lrc(tmp_path):
    ttml_deslocado = (
        TTML_SYNC.replace('begin="1.000"', 'begin="7.000"')
        .replace('begin="2.000"', 'begin="8.000"')
        .replace('end="4.000"', 'end="10.000"')
        .replace('begin="5.000"', 'begin="11.000"')
        .replace('end="8.000"', 'end="14.000"')
    )
    caminho = _flac(
        tmp_path,
        {"LYRICS": SYNC, "LYRICS_TTML": ttml_deslocado, "LYRICS-PT": "Olá mundo"},
    )
    conversao_lrc.converter_letra_existente(
        str(caminho),
        formato="lrc",
        local="embutida",
        word_sync=True,
        idioma_alvo="pt",
    )
    audio = FLAC(str(caminho))
    assert "[00:01.00]" in audio["LYRICS"][0]
    assert "[00:07.00]" not in audio["LYRICS"][0]
    assert audio["LYRICS-PT"][0].startswith("[00:01.00]Olá mundo")


def test_devin167_identidade_sobrevive_correcao_idioma():
    from dataclasses import dataclass
    from typing import Any

    from ultra_core.letras.ttml import letra_de_ttml

    @dataclass
    class CandidataAntiga:
        text: str
        source: str
        synchronized: bool
        language: str = "en+pt"
        bilingual: bool = True
        translation_kind: str = "humana"
        estruturada: Any = None

    estruturada = letra_de_ttml(TTML_SYNC, idioma_traducao="pt-BR")
    candidata = CandidataAntiga(
        "[00:01.00]Hello world\n[00:01.00]Olá mundo\n"
        "[00:05.00]Second line\n[02:28.00]último",
        "LrcRed",
        True,
        language="xx+pt",
        estruturada=estruturada,
    )
    candidata.isrc = "BRXXX2600001"  # type: ignore[attr-defined]
    candidata.track = "HIGH"  # type: ignore[attr-defined]
    candidata.artist = "PRISCILLA"  # type: ignore[attr-defined]
    candidata.duration = 148  # type: ignore[attr-defined]
    assert _validar_candidata(candidata, _query()) is not None


def test_devin167_word_traducao_parcial_preserva_tempos(tmp_path):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": "[00:01.00]one\n[00:10.00]ten\n[00:11.00]eleven\n[00:20.00]twenty",
            "LYRICS_LANG": "en",
            "LYRICS-PT": "[00:01.00]um",
        },
    )
    (tmp_path / "faixa.lrc").write_text(
        "[la:en+pt]\n[00:01.00]<00:01.00>one\n[00:01.00]um\n"
        "[00:10.00]<00:10.00>ten\n[00:11.00]<00:11.00>eleven\n"
        "[00:20.00]<00:20.00>twenty\n",
        encoding="utf-8",
    )
    conversao_lrc.converter_letra_existente(
        str(caminho),
        formato="lrc",
        local="embutida",
        word_sync=True,
        idioma_alvo="pt",
    )
    letra = FLAC(str(caminho))["LYRICS"][0]
    assert "[00:11.00]" in letra and "[00:10.00]<00:10.00>eleven" not in letra


def test_devin167_campo_simultaneo_nao_recebe_original(tmp_path):
    ttml = TTML_SYNC.replace('begin="5.000"', 'begin="1.000"').replace(
        'end="8.000"', 'end="4.000"'
    )
    caminho = _flac(
        tmp_path,
        {"LYRICS": SYNC, "LYRICS_TTML": ttml, "LYRICS-PT": "Olá mundo"},
    )
    conversao_lrc.converter_letra_existente(
        str(caminho), formato="lrc", local="embutida", idioma_alvo="pt"
    )
    campo = FLAC(str(caminho))["LYRICS-PT"][0]
    assert "Second line" not in campo
    assert "Olá mundo" in campo and "Segunda linha" in campo


def test_devin167_campo_repetido_segunda_ocorrencia(tmp_path):
    ttml = (
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" xml:lang="en">'
        "<head><metadata>"
        '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
        '<translations><translation type="subtitle" xml:lang="pt-BR">'
        '<text for="L2">repetido traduzido</text></translation></translations>'
        "</iTunesMetadata></metadata></head><body><div>"
        '<p begin="1.000" end="3.000" itunes:key="L1">repeat</p>'
        '<p begin="9.000" end="11.000" itunes:key="L2">repeat</p>'
        "</div></body></tt>"
    )
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": "[00:01.00]repeat\n[00:05.00]repeat",
            "LYRICS_TTML": ttml,
            "LYRICS-PT": "repetido traduzido",
        },
    )
    conversao_lrc.converter_letra_existente(
        str(caminho), formato="lrc", local="embutida", idioma_alvo="pt"
    )
    assert FLAC(str(caminho))["LYRICS-PT"][0].startswith("[00:05.00]")


def test_devin167_campo_sem_correspondencia_nao_apaga(tmp_path):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": "[00:01.00]different\n[00:05.00]other",
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
            "LYRICS_TTML": TTML_SYNC,
            "LYRICS-PT": "tradução exclusiva",
        },
    )
    conversao_lrc.converter_letra_existente(
        str(caminho), formato="lrc", local="embutida", idioma_alvo="pt"
    )
    assert FLAC(str(caminho))["LYRICS-PT"][0] == "tradução exclusiva"


def test_devin167_refrao_multimarcas_sincroniza_campo(tmp_path):
    ttml = (
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" xml:lang="en">'
        "<head><metadata>"
        '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
        '<translations><translation type="subtitle" xml:lang="pt-BR">'
        '<text for="L1">repete</text><text for="L2">verso</text>'
        '<text for="L3">repete de novo</text></translation></translations>'
        "</iTunesMetadata></metadata></head><body><div>"
        '<p begin="1.000" end="3.000" itunes:key="L1">Repeat</p>'
        '<p begin="5.000" end="7.000" itunes:key="L2">Verse</p>'
        '<p begin="9.000" end="11.000" itunes:key="L3">Repeat</p>'
        "</div></body></tt>"
    )
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": "[00:01.00][00:09.00]Repeat\n[00:05.00]Verse\n[00:12.00]Outro",
            "LYRICS_TTML": ttml,
            "LYRICS-PT": "repete",
        },
    )
    conversao_lrc.converter_letra_existente(
        str(caminho), formato="lrc", local="embutida", idioma_alvo="pt"
    )
    campo = FLAC(str(caminho))["LYRICS-PT"][0]
    assert "[00:01.00]repete" in campo
    assert "[00:05.00]verso" in campo
    assert "[00:09.00]repete de novo" in campo


def test_devin167_refrao_omitido_horario_exato(tmp_path):
    ttml = (
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" xml:lang="en">'
        "<head><metadata>"
        '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
        '<translations><translation type="subtitle" xml:lang="pt-BR">'
        '<text for="L1">repete</text><text for="L2">verso</text>'
        '<text for="L3">repete final</text></translation></translations>'
        "</iTunesMetadata></metadata></head><body><div>"
        '<p begin="1.000" end="3.000" itunes:key="L1">Repeat</p>'
        '<p begin="5.000" end="7.000" itunes:key="L2">Verse</p>'
        '<p begin="13.000" end="15.000" itunes:key="L3">Repeat</p>'
        "</div></body></tt>"
    )
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": "[00:01.00][00:09.00][00:13.00]Repeat\n[00:05.00]Verse",
            "LYRICS_TTML": ttml,
            "LYRICS-PT": "repete",
        },
    )
    conversao_lrc.converter_letra_existente(
        str(caminho), formato="lrc", local="embutida", idioma_alvo="pt"
    )
    campo = FLAC(str(caminho))["LYRICS-PT"][0]
    assert "[00:13.00]repete final" in campo
    assert "[00:09.00]repete final" not in campo


def test_devin167_refrao_completo_arredondamento_ms(tmp_path):
    ttml = (
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" xml:lang="en">'
        "<head><metadata>"
        '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
        '<translations><translation type="subtitle" xml:lang="pt-BR">'
        '<text for="L1">repete</text><text for="L2">repete de novo</text>'
        "</translation></translations>"
        "</iTunesMetadata></metadata></head><body><div>"
        '<p begin="1.003" end="3.000" itunes:key="L1">Repeat</p>'
        '<p begin="5.003" end="7.000" itunes:key="L2">Repeat</p>'
        "</div></body></tt>"
    )
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": "[00:01.00]Repeat\n[00:05.00]Repeat\n[00:09.00]Outro",
            "LYRICS_TTML": ttml,
            "LYRICS-PT": "repete",
        },
    )
    conversao_lrc.converter_letra_existente(
        str(caminho), formato="lrc", local="embutida", idioma_alvo="pt"
    )
    campo = FLAC(str(caminho))["LYRICS-PT"][0]
    assert "[00:01.00]repete" in campo
    assert "[00:05.00]repete de novo" in campo


def test_devin167_unsynced_traducao_exclusiva_preservada(tmp_path):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": "Hello, world",
            "UNSYNCEDLYRICS": "Hello, world\nOlá, mundo",
        },
    )
    (tmp_path / "faixa.lrc").write_text("[00:01.000]Hello, world\n", encoding="utf-8")
    conversao_lrc.converter_letra_existente(
        str(caminho), formato="lrc", local="embutida", idioma_alvo="pt"
    )
    audio = FLAC(str(caminho))
    assert audio["LYRICS"][0] == "[00:01.00]Hello, world"
    assert audio["UNSYNCEDLYRICS"][0] == "Hello, world\nOlá, mundo"


def test_devin167_unsynced_sai_na_normalizacao_por_linha(tmp_path):
    ttml_parcial = (
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" xml:lang="en">'
        "<head><metadata>"
        '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
        '<translations><translation type="subtitle" xml:lang="pt-BR">'
        '<text for="L1">Olá</text></translation></translations>'
        "</iTunesMetadata></metadata></head><body><div>"
        '<p begin="1.000" end="3.000" itunes:key="L1">Hello</p>'
        "</div></body></tt>"
    )
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": "[00:01.00]<00:01.00>Hello\n[00:05.00]<00:05.00>Goodbye",
            "LYRICS_TTML": ttml_parcial,
            "UNSYNCEDLYRICS": "Hello\nGoodbye",
        },
    )
    conversao_lrc.converter_letra_existente(
        str(caminho),
        formato="lrc",
        local="embutida",
        word_sync=False,
        idioma_alvo="pt",
    )
    audio = FLAC(str(caminho))
    assert "<00:" not in audio["LYRICS"][0]
    assert "UNSYNCEDLYRICS" not in audio


def test_devin167_unsynced_multivalor_preserva_segundo(tmp_path):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": "[00:01.00]<00:01.00>Hello\n[00:05.00]<00:05.00>Goodbye",
        },
    )
    audio = FLAC(str(caminho))
    audio["UNSYNCEDLYRICS"] = ["Hello\nGoodbye", "[00:01.00]Bonjour"]
    audio.save()
    conversao_lrc.converter_letra_existente(
        str(caminho), formato="lrc", local="embutida", word_sync=False
    )
    assert FLAC(str(caminho))["UNSYNCEDLYRICS"] == [
        "Hello\nGoodbye",
        "[00:01.00]Bonjour",
    ]


def test_devin167_lyrics_multivalor_plain_exclusivo_preservado(tmp_path):
    caminho = _flac(tmp_path, {})
    audio = FLAC(str(caminho))
    audio["LYRICS"] = [
        "Hello\nGoodbye\nVerso exclusivo",
        "[00:01.00]<00:01.00>Hello\n[00:05.00]<00:05.00>Goodbye",
    ]
    audio.save()
    conversao_lrc.converter_letra_existente(
        str(caminho), formato="lrc", local="embutida", word_sync=False
    )
    valores = FLAC(str(caminho))["LYRICS"]
    assert any("Verso exclusivo" in valor for valor in valores)


def test_devin167_mp3_unsynced_duplicado_sai_sincronizado_fica(tmp_path):
    from mutagen import id3

    caminho = tmp_path / "faixa.mp3"
    caminho.write_bytes(b"\xff\xfb" + b"\x00" * 200)
    audio = id3.ID3()
    audio.add(id3.USLT(encoding=3, lang="eng", desc="", text="[00:01.00]Hello"))
    audio.add(id3.USLT(encoding=3, lang="eng", desc="UNSYNCEDLYRICS", text="Hello"))
    audio.add(
        id3.USLT(
            encoding=3, lang="fra", desc="UNSYNCEDLYRICS", text="[00:01.00]Bonjour"
        )
    )
    audio.save(str(caminho))
    assert conversao_lrc.remover_unsynced_plain(str(caminho))
    textos = [frame.text for frame in id3.ID3(str(caminho)).getall("USLT")]
    assert "[00:01.00]Bonjour" in textos
    assert "Hello" not in textos
