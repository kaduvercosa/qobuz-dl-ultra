"""Testes unitários para qobuz_dl/lyrics_engine.py.

POR QUE A FIXTURE `engine` USA UM SESSION FAKE EM VEZ DE `LyricsEngine()`
---------------------------------------------------------------------------
`LyricsEngine.__init__` só cria um `httpx.Client(follow_redirects=True)`
de verdade quando `session` é `None` -- o `__init__` NÃO faz nenhum
`isinstance` check no valor passado, então qualquer objeto serve pra
pular a criação do client real (ver `qobuz_dl/lyrics_engine.py`, linhas
50-55). Criar um `httpx.Client` de verdade abre um contexto SSL (vários
file descriptors). Nenhum dos testes abaixo faz requisição de rede
nenhuma -- testam só formatação de LRC, extração de letra, gravação de
arquivo/tag -- então o cliente HTTP é puro overhead aqui, e nem precisa
existir de verdade.

Uma primeira tentativa de correção usou uma fixture `scope="module"` com
`LyricsEngine()` (client real, mas UM só pro módulo inteiro, fechado no
teardown). Isso não resolveu: quando o setup de uma fixture levanta
exceção, o pytest NÃO cacheia a falha -- ele tenta recriar a fixture pra
cada teste que dependa dela. Então mesmo module-scoped, a criação do
client real era retentada em todos os 8 testes, e cada tentativa disputa
o mesmo orçamento de file descriptors já quase esgotado pela suíte
inteira (812 testes antes deste arquivo) num ambiente com `ulimit -n`
bem apertado (a-Shell/iOS).

A fixture abaixo passa um `session` fake (`MagicMock()`), então
`LyricsEngine.__init__` nunca cria um `httpx.Client` real -- este arquivo
passa a contribuir com ZERO file descriptors de sessão HTTP pro
processo, em vez de 1 (module-scoped) ou 8 (por teste). Isso resolve o
`OSError: Too many open files` deste arquivo independente do que estiver
vazando fds mais cedo na suíte -- mas não é a causa raiz: algo antes
deste módulo ainda está deixando file descriptors abertos, e vale a pena
rastrear separadamente (ex.: `ulimit -n` antes de rodar a suíte, ou
localizar outros `httpx.Client`/arquivos não fechados em outros módulos
de teste).
"""

from unittest.mock import MagicMock

import pytest

import qobuz_dl.lyrics_engine as le_module
from qobuz_dl.lyrics_engine import LyricsEngine


@pytest.fixture(scope="module")
def engine():
    eng = LyricsEngine(session=MagicMock())
    yield eng
    eng.close()


def test_ms_to_lrc_timestamp():
    assert LyricsEngine._ms_to_lrc_timestamp(0) == "[00:00.000]"
    assert LyricsEngine._ms_to_lrc_timestamp(65432) == "[01:05.432]"


def test_qobuz_lines_to_lrc(engine):
    lines = [
        {"start": 1000, "line": "Primeira linha"},
        {"start": 5000, "line": "Segunda linha"},
    ]
    lrc = engine._qobuz_lines_to_lrc(lines)
    assert "[00:00.000]" not in lrc
    assert "[00:01.000]Primeira linha" in lrc
    assert "[00:05.000]Segunda linha" in lrc


@pytest.mark.parametrize("gap_ms", [0, 249, 500, 1500, 2999])
def test_qobuz_short_explicit_pauses_do_not_get_a_symbol(engine, gap_ms):
    lines = [
        {"start": 1000, "end": 1500, "line": "Antes"},
        {"line": ""},
        {"start": 1500 + gap_ms, "line": "Depois"},
    ]

    lrc = engine._qobuz_lines_to_lrc(lines)

    assert "♪ ♪ ♪" not in lrc


def test_qobuz_explicit_pause_at_minimum_is_inserted_at_verse_end(engine):
    # Exatamente MIN_PAUSE_DURATION_MS (3 s): entra, no fim do verso anterior.
    lines = [
        {"start": 1000, "end": 1500, "line": "Antes"},
        {"line": ""},
        {"start": 4500, "line": "Depois"},
    ]

    lrc = engine._qobuz_lines_to_lrc(lines)

    assert "[00:01.500] ♪ ♪ ♪" in lrc


def test_qobuz_long_explicit_pause_starts_when_the_verse_ends(engine):
    lines = [
        {"start": 1000, "end": 4000, "line": "Verso 1"},
        {"line": ""},
        {"start": 10000, "end": 13000, "line": "Verso 2"},
    ]

    lrc = engine._qobuz_lines_to_lrc(lines)

    assert lrc.splitlines() == [
        "[00:01.000]Verso 1",
        "[00:04.000] ♪ ♪ ♪",
        "[00:10.000]Verso 2",
    ]


def test_qobuz_pause_without_end_does_not_get_a_symbol(engine):
    # Sem "end" não dá para saber onde o verso terminou: o intervalo
    # start→start é a duração do verso cantado, não silêncio.
    lines = [
        {"start": 1000, "line": "Verso 1"},
        {"line": ""},
        {"start": 5200, "line": "Verso 2"},
    ]

    lrc = engine._qobuz_lines_to_lrc(lines)

    assert "♪ ♪ ♪" not in lrc
    assert "[00:01.000]Verso 1" in lrc
    assert "[00:05.200]Verso 2" in lrc


def test_qobuz_pause_without_end_ignores_even_a_huge_gap(engine):
    lines = [
        {"start": 1000, "line": "Verso 1"},
        {"line": ""},
        {"start": 60000, "line": "Verso 2"},
    ]

    assert "♪ ♪ ♪" not in engine._qobuz_lines_to_lrc(lines)


def test_qobuz_pause_with_end_before_start_does_not_get_a_symbol(engine):
    # "end" anterior ao "start" é dado inválido: tratado como desconhecido.
    lines = [
        {"start": 5000, "end": 2000, "line": "Verso 1"},
        {"line": ""},
        {"start": 20000, "line": "Verso 2"},
    ]

    assert "♪ ♪ ♪" not in engine._qobuz_lines_to_lrc(lines)


def test_qobuz_pause_with_end_equal_to_start_does_not_get_a_symbol(engine):
    # Verso com duração zero: o "end" não diz onde a voz parou.
    lines = [
        {"start": 5000, "end": 5000, "line": "Verso 1"},
        {"line": ""},
        {"start": 20000, "line": "Verso 2"},
    ]

    assert "♪ ♪ ♪" not in engine._qobuz_lines_to_lrc(lines)


def test_qobuz_pause_symbol_never_shares_the_timestamp_of_a_verse(engine):
    lines = [
        {"start": 1000, "end": 4000, "line": "Verso 1"},
        {"line": ""},
        {"start": 10000, "end": 13000, "line": "Verso 2"},
    ]

    marcas = [ln.split("]")[0] for ln in engine._qobuz_lines_to_lrc(lines).splitlines()]

    assert len(marcas) == len(set(marcas))


def test_qobuz_missing_end_on_one_line_does_not_affect_next_pause(engine):
    # A pausa depois de uma linha COM "end" continua valendo mesmo que a
    # linha anterior não tivesse.
    lines = [
        {"start": 1000, "line": "Sem fim"},
        {"start": 3000, "end": 5000, "line": "Com fim"},
        {"line": ""},
        {"start": 11000, "line": "Depois"},
    ]

    lrc = engine._qobuz_lines_to_lrc(lines)

    assert "[00:05.000] ♪ ♪ ♪" in lrc


def test_long_gap_without_qobuz_blank_line_does_not_get_a_symbol(engine):
    lines = [
        {"start": 1000, "end": 1500, "line": "Antes"},
        {"start": 8000, "line": "Depois"},
    ]

    lrc = engine._qobuz_lines_to_lrc(lines)

    assert "♪ ♪ ♪" not in lrc


def test_qobuz_lines_to_plain(engine):
    lines = [
        {"start": 1000, "line": "Linha 1"},
        {"start": 5000, "line": "Linha 2"},
    ]
    plain = engine._qobuz_lines_to_plain(lines)
    # Núcleo novo (só sincronizada): plana nunca é produzida p/
    # gravação (None); núcleo publicado ainda devolve o texto.
    assert plain in (None, "Linha 1\nLinha 2")


def test_extract_qobuz_lyrics(engine):
    raw = {
        "original": {
            "lang": "en",
            "lines": [
                {"start": 1000, "line": "Hello world"},
            ],
        }
    }
    extracted = engine.extract_qobuz_lyrics(raw)
    assert extracted["source"] == "qobuz"
    assert extracted["lang"] == "en"
    assert extracted["plain"] == ""  # plain nunca sai da extração
    assert "Hello world" in extracted["synced"]


def test_build_bilingual_lrc(engine):
    orig = "[00:01.000] Hello"
    trans = "[00:01.000] Olá"
    bilingual = engine._build_bilingual_lrc(orig, trans)
    # A linha original deve aparecer no timestamp exato
    assert "[00:01.000]Hello" in bilingual
    # A tradução usa o mesmo timestamp, logo abaixo da original, sem marcador
    assert "[00:01.000]Olá" in bilingual
    assert "»" not in bilingual
    assert bilingual.index("Hello") < bilingual.index("Olá")


def test_build_bilingual_lrc_deduplicates_same_pause_timestamp(engine):
    orig = "[00:19.500]♪ ♪ ♪\n[00:20.000]Bye"
    trans = "[00:19.500]♪ ♪ ♪\n[00:20.000]Tchau"

    bilingual = engine._build_bilingual_lrc(orig, trans)

    assert bilingual.splitlines() == [
        "[00:19.500]♪ ♪ ♪",
        "[00:20.000]Bye",
        "[00:20.000]Tchau",
    ]


def test_inject_instrumental_pauses(engine):
    lrc = "[00:01.000] Linha 1\n[00:20.000] Linha 2"
    with_pauses = engine._inject_instrumental_pauses(lrc)

    # A injeção por intervalo foi desativada; pausas explícitas vêm do Qobuz.
    assert with_pauses == lrc


def test_save_lrc_file(engine, tmp_path):
    audio_file = tmp_path / "test.flac"
    audio_file.write_bytes(b"dummy")

    saved = engine._save_lrc_file(
        str(audio_file), "[00:01.000] Teste", source="Qobuz", language="pt"
    )
    assert saved is True
    lrc_file = tmp_path / "test.lrc"
    assert lrc_file.exists()
    content = lrc_file.read_text(encoding="utf-8")
    assert "[by:Qobuz]" in content
    assert "[la:pt]" in content
    assert "[00:01.000]Teste" in content


class FakeFLAC(dict):
    def __init__(self, *args, **kwargs):
        super().__init__()
        self.saved = False

    def save(self):
        self.saved = True


class FakeID3:
    def __init__(self, *args, **kwargs):
        self.added = []
        self.deleted = []
        self.saved = False

    def add(self, frame):
        self.added.append(frame)

    def delall(self, desc):
        self.deleted.append(desc)

    def getall(self, key):
        # Arquivo sem frames anteriores (o ID3 real também devolve lista vazia).
        return []

    def save(self, file_path=None):
        self.saved = True


def test_inject_metadata_flac(engine, tmp_path, monkeypatch):
    flac_file = tmp_path / "song.flac"
    flac_file.write_bytes(b"dummy")

    fake_flac = FakeFLAC()
    monkeypatch.setattr(le_module, "FLAC", lambda path: fake_flac)

    ok = engine._inject_metadata(
        str(flac_file),
        "[00:01.000]Letra de teste",
        source="Qobuz",
        language="pt",
        bilingual=True,
    )
    assert ok is True
    assert fake_flac["LYRICS"] == "[00:01.000]Letra de teste"
    assert fake_flac["LYRICS_SOURCE"] == "Qobuz"
    assert fake_flac["LYRICS_LANG"] == "pt"
    assert fake_flac["LYRICS_BILINGUAL"] == "1"
    assert fake_flac.saved is True


def test_inject_metadata_mp3(engine, tmp_path, monkeypatch):
    mp3_file = tmp_path / "song.mp3"
    mp3_file.write_bytes(b"dummy")

    fake_id3 = FakeID3()
    monkeypatch.setattr(le_module, "ID3", lambda path=None: fake_id3)

    ok = engine._inject_metadata(
        str(mp3_file),
        "[00:01.000]Letra MP3",
        source="LRCLIB",
        language="en",
        bilingual=False,
    )
    assert ok is True
    assert len(fake_id3.added) > 0
    assert fake_id3.saved is True
    # A letra antiga (outra fonte) é apagada frame a frame -- sem delall
    # cego, que levava junto o UNSYNCEDLYRICS (ultra-core 0.7.0) -- e a
    # origem vai para o comentário.
    assert "USLT" not in fake_id3.deleted
    uslt = [f for f in fake_id3.added if type(f).__name__ == "USLT"]
    assert [f.text for f in uslt] == ["[00:01.000]Letra MP3"]
    comentarios = [f for f in fake_id3.added if type(f).__name__ == "COMM"]
    assert [c.text for c in comentarios] == [["Letra: LRCLIB (sincronizada, EN)"]]


def test_inject_metadata_exception(engine, tmp_path, monkeypatch):
    """Testa se uma falha ao salvar na tag do arquivo é devidamente tratada."""
    flac_file = tmp_path / "song.flac"
    flac_file.write_bytes(b"dummy")

    def mock_flac(*args, **kwargs):
        raise ValueError("Erro forçado de escrita no arquivo")

    monkeypatch.setattr(le_module, "FLAC", mock_flac)

    result = engine._inject_metadata(str(flac_file), "[00:01.000]Letra", source="Qobuz")
    assert result is False


def test_inject_metadata_recusa_letra_plana(engine, tmp_path, monkeypatch):
    """Letra sem timestamps nunca chega a abrir o arquivo de audio."""
    flac_file = tmp_path / "song.flac"
    flac_file.write_bytes(b"dummy")
    abriu = []
    monkeypatch.setattr(le_module, "FLAC", lambda path: abriu.append(path))

    assert engine._inject_metadata(str(flac_file), "Letra plana") is False
    assert engine._inject_metadata(str(flac_file), "") is False
    assert abriu == []


def test_save_lrc_file_recusa_letra_plana(engine, tmp_path):
    audio_file = tmp_path / "test.flac"
    audio_file.write_bytes(b"dummy")

    assert engine._save_lrc_file(str(audio_file), "Letra plana") is False
    assert not (tmp_path / "test.lrc").exists()


def test_fetch_and_inject_qobuz_plain_failure(engine, tmp_path, monkeypatch):
    """Letra plana do Qobuz (sem 'start') e' descartada: nada e' gravado."""
    audio_file = tmp_path / "song.flac"
    audio_file.write_bytes(b"dummy")

    # Letra plana (sem 'start'): nao pode ser salva nem injetada
    qobuz_resp = {
        "original": {
            "lang": "en",
            "lines": [{"line": "Plain lyric without timestamps"}],
        }
    }

    salvou = MagicMock(return_value=True)
    monkeypatch.setattr(engine, "_save_lrc_file", salvou)
    # Sem rede de verdade: só a fonte Qobuz (as outras criam cliente
    # próprio e no CI achavam letra sincronizada p/ Artist/Track).
    monkeypatch.setattr(engine, "PROVIDERS", ("_provider_qobuz",))
    monkeypatch.setattr(
        engine, "_fetch_musixmatch_lyrics", lambda *args, **kwargs: None
    )
    monkeypatch.setattr(
        engine.session,
        "get",
        lambda *a, **k: MagicMock(status_code=404),
        raising=False,
    )

    result = engine.fetch_and_inject(
        str(audio_file),
        "Artist",
        "Track",
        "Album",
        save_lrc=True,
        embed_lyrics=False,
        qobuz_lyrics_response=qobuz_resp,
    )

    assert result["success"] is False
    assert result["saved_external"] is False
    salvou.assert_not_called()


def test_fetch_and_inject_lrclib_only_save_lrc(engine, tmp_path, monkeypatch):
    """Cobre o elif save_lrc: no fallback do LRCLIB."""
    audio_file = tmp_path / "song.flac"
    audio_file.write_bytes(b"dummy")

    # Mock do httpx.Client.get para simular resposta de sucesso do LRCLIB
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "syncedLyrics": "[00:01.000] Synced LRCLIB",
        "plainLyrics": "Plain LRCLIB",
    }
    monkeypatch.setattr(
        engine.session,
        "get",
        lambda *args, **kwargs: mock_response,
        raising=False,
    )

    # Impede que o Musixmatch processe o mock do LRCLIB e quebre o teste
    monkeypatch.setattr(
        engine, "_fetch_musixmatch_lyrics", lambda *args, **kwargs: None
    )

    # Executa forçando embed_lyrics=False
    result = engine.fetch_and_inject(
        str(audio_file), "Artist", "Track", "Album", save_lrc=True, embed_lyrics=False
    )

    assert result["success"] is True
    assert result["source"] == "LRCLIB"
    assert result["saved_external"] is True
    assert result["embedded"] is False
