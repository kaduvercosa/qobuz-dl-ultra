"""Adaptadores dos provedores sincronizados adicionais do BitChord; sem rede."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from qobuz_dl import lyrics_providers_extra as providers
from qobuz_dl.lyrics_engine import LyricsCandidate, LyricsQuery

pytestmark = pytest.mark.unit

TTML_BILINGUE = """<tt xmlns="http://www.w3.org/ns/ttml"
 xmlns:itunes="http://music.apple.com/lyric-ttml-internal"
 xmlns:ttm="http://www.w3.org/ns/ttml#metadata" xml:lang="es">
 <head><metadata><iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">
 <translations><translation type="subtitle" xml:lang="pt-BR">
 <text for="L1">olá mundo</text></translation></translations>
 </iTunesMetadata></metadata></head>
 <body><div><p begin="1.000" end="2.000" itunes:key="L1">hola mundo</p></div></body>
</tt>"""


class _Response:
    def __init__(self, payload=None, text="", status=200):
        self.status_code = status
        self._payload = payload
        self.text = text

    def json(self):
        return self._payload


def _query(**kwargs):
    defaults = dict(
        artist="Artista",
        track="Faixa",
        album="Álbum",
        duration=120,
        isrc=None,
        upc=None,
        video_id=None,
    )
    defaults.update(kwargs)
    return LyricsQuery(**defaults)


def _adapter(settings=None):
    settings = settings or SimpleNamespace(
        lyrics_translation_lang="pt-BR", lyrics_word_sync=False
    )
    return providers.ExtraLyricsProviders(
        MagicMock(),
        settings,
        LyricsCandidate,
        lambda original, translation: f"{original}\n{translation}",
    )


def test_betterlyrics_preserva_traducao_ttML_com_os_timestamps_originais(monkeypatch):
    monkeypatch.setattr(
        providers,
        "request_sync",
        lambda *args, **kwargs: _Response(text=TTML_BILINGUE),
    )
    candidate = _adapter().betterlyrics(_query())
    assert candidate is not None
    assert candidate.source == "BetterLyrics"
    assert candidate.bilingual is True
    assert candidate.language == "es+pt-br"
    assert "[00:01.000]hola mundo" in candidate.text
    assert "[00:01.000]olá mundo" in candidate.text


def test_ttml_sem_timestamps_e_rejeitado():
    adapter = _adapter()
    plain = '<tt xmlns="http://www.w3.org/ns/ttml"><body><div><p>texto</p></div></body></tt>'
    assert adapter._ttml_candidate(plain, "Unison", _query()) is None


def test_lyricsplus_converte_linhas_e_tempos_silabicos():
    adapter = _adapter(
        SimpleNamespace(lyrics_translation_lang="", lyrics_word_sync=True)
    )
    payload = {
        "lyrics": [
            {
                "time": 1000,
                "duration": 700,
                "text": "hello",
                "syllabus": [
                    {"time": 1000, "duration": 200, "text": "hel"},
                    {"time": 1200, "duration": 300, "text": "lo"},
                ],
            }
        ]
    }
    candidate = adapter._lyricsplus_payload(payload, _query())
    assert candidate.source == "LyricsPlus"
    assert candidate.text.startswith("[00:01.000]")
    assert "<00:01.000>hel" in candidate.text
    assert "<00:01.200>lo" in candidate.text


def test_simpmusic_exige_video_id_antes_de_fazer_requisicao():
    adapter = _adapter()
    adapter._get = MagicMock()
    assert adapter.simpmusic(_query()) is None
    adapter._get.assert_not_called()


def test_simpmusic_le_data_array_e_aplica_validacao_de_duracao():
    adapter = _adapter()
    adapter._get = MagicMock(
        return_value=_Response(
            payload={
                "success": True,
                "data": [
                    {"duration": 400, "syncedLyrics": "[00:01.00]wrong cut"},
                    {
                        "duration": 120,
                        "richSyncLyrics": "[00:01.00]&lt;00:01.00&gt;hello",
                    },
                ],
            }
        )
    )
    candidate = adapter.simpmusic(_query(video_id="abcdefghijk"))
    assert candidate.source == "SimpMusic"
    assert "hello" in candidate.text
    assert adapter._get.call_args.args[0].endswith("abcdefghijk")


def test_unison_plain_nao_passa_pela_barreira_de_sync():
    adapter = _adapter()
    adapter._get = MagicMock(
        return_value=_Response(
            payload={
                "success": True,
                "data": {
                    "format": "plain",
                    "syncType": "plain",
                    "lyrics": "texto simples",
                },
            }
        )
    )
    assert adapter.unison(_query()) is None


def test_kugou_decodifica_lrc_base64_e_devolve_somente_letra_sincronizada():
    import base64

    lrc = "[00:01.00]primeira linha\n[00:05.00]segunda linha"
    responses = iter(
        [
            _Response(payload={"data": {"info": [{"hash": "abc", "duration": 120}]}}),
            _Response(payload={"candidates": [{"id": "1", "accesskey": "key"}]}),
            _Response(payload={"content": base64.b64encode(lrc.encode()).decode()}),
        ]
    )
    adapter = _adapter()
    adapter._get = MagicMock(side_effect=lambda *args, **kwargs: next(responses))
    candidate = adapter.kugou(_query())
    assert candidate.source == "KuGou"
    assert "[00:01.00]primeira linha" in candidate.text
    assert "[00:05.00]segunda linha" in candidate.text


def test_qrc_converte_timestamps_de_linha_para_lrc():
    qrc = "[1234,2000](1234,100,0)linha (1334,200,0)um"
    assert providers.ExtraLyricsProviders._qrc_to_lrc(qrc) == "[00:01.234]linha um"
