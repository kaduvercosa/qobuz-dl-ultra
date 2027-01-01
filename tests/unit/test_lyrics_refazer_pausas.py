"""`lyrics --refazer-pausas`: só toca em letras do Qobuz que já têm `♪ ♪ ♪` e só
regrava quando as pausas mudam pela regra atual.

Tudo que toca rede, disco de áudio ou o motor de letras é substituído (mesmo
esquema de test_retro_tagger_process.py). O motor falso usa o conversor REAL
do Qobuz (`_qobuz_lines_to_lrc`), para a comparação das pausas ser a de verdade.
"""

from types import SimpleNamespace

import pytest

from qobuz_dl import retro_tagger as rt
from qobuz_dl.lyrics_engine import LyricsEngine, pause_marks

from .test_metadata_tagging import _flac_minimo

pytestmark = pytest.mark.unit

# Verso 1 (1-4 s), pausa marcada de 6 s, verso 2 (10-13 s): vira ♪ em 4,000
# (no instante em que o verso 1 termina).
LINHAS_PAUSA_LONGA = [
    {"start": 1000, "end": 4000, "line": "Verso 1"},
    {"line": ""},
    {"start": 10000, "end": 13000, "line": "Verso 2"},
]
# Mesma letra, mas a pausa marcada tem só 0,6 s: pela regra atual não há símbolo.
LINHAS_PAUSA_CURTA = [
    {"start": 1000, "end": 4000, "line": "Verso 1"},
    {"line": ""},
    {"start": 4600, "end": 7000, "line": "Verso 2"},
]
LETRA_COM_PAUSA_LONGA = "[00:01.000]Verso 1\n[00:04.000] ♪ ♪ ♪\n[00:10.000]Verso 2"
# A mesma pausa gravada pela regra antiga: símbolo no MEIO do silêncio.
LETRA_COM_SIMBOLO_NO_MEIO = "[00:01.000]Verso 1\n[00:07.000] ♪ ♪ ♪\n[00:10.000]Verso 2"
LETRA_COM_PAUSA_ERRADA = "[00:01.000]Verso 1\n[00:04.300] ♪ ♪ ♪\n[00:04.600]Verso 2"


def _estado(content, source="Qobuz", bilingue=False, lang="pt"):
    return {
        "has_lyrics": bool(content),
        "is_bilingual": bilingue,
        "is_synced": True,
        "source": source,
        "content": content,
        "lrc_exists": True,
        "language": lang,
    }


def _orig(linhas, lang="pt"):
    return {"original": {"lang": lang, "lines": linhas}}


class _Engine:
    instancias: list = []

    def __init__(self, genius_token=None, settings=None):
        self.chamadas = []
        _Engine.instancias.append(self)

    def _qobuz_lines_to_lrc(self, lines):
        return LyricsEngine._qobuz_lines_to_lrc(
            LyricsEngine.__new__(LyricsEngine), lines
        )

    def fetch_and_inject(self, **kwargs):
        self.chamadas.append(kwargs)
        return {"success": True}

    def close(self):
        pass


@pytest.fixture
def rodar(tmp_path, monkeypatch):
    saida: list = []
    consultas: list = []
    _Engine.instancias = []
    monkeypatch.setattr(rt.ui, "emit", lambda texto="", end="\n": saida.append(texto))
    monkeypatch.setattr(rt, "LyricsEngine", _Engine)

    async def executar(
        *, estado, resposta, trad=None, track_id="100", dry_run=False, progress=None
    ):
        _flac_minimo(tmp_path / "Artista - Faixa.flac")

        async def buscar(cli, tid, language=None):
            consultas.append(language)
            return trad if language else resposta

        monkeypatch.setattr(rt, "extract_track_id", lambda p: track_id)
        monkeypatch.setattr(rt, "inspect_existing_lyrics", lambda p, *_a: estado)
        monkeypatch.setattr(rt, "fetch_qobuz_lyrics_raw", buscar)
        monkeypatch.setattr(
            rt, "FLAC", lambda p: {"TITLE": ["Faixa"], "ARTIST": ["Artista"]}
        )
        settings = SimpleNamespace(
            lyrics_translation_lang="pt", lrc_files=True, embed_lyrics=True
        )
        extra = {"dry_run": True} if dry_run else {}
        await rt.process_retroactive_lyrics_async(
            str(tmp_path),
            SimpleNamespace(),
            settings=settings,
            refazer_pausas=True,
            progress=progress,
            **extra,
        )

    executar.consultas = consultas
    executar.texto = lambda: "\n".join(saida).replace("\n" + " " * 10, " ")
    return executar


def _engine():
    return _Engine.instancias[-1]


# --------------------------------------------------------------------------
# pause_marks (leitura dos tempos dos símbolos)
# --------------------------------------------------------------------------
def test_pause_marks_le_os_tempos_em_ms_e_em_ordem():
    texto = "[01:02.500] ♪ ♪ ♪\n[00:07.000]♪ ♪ ♪\n[00:10.000]Verso\n[00:11.5] ♪ ♪ ♪"
    assert pause_marks(texto) == [7000, 11500, 62500]


@pytest.mark.parametrize("texto", [None, "", "[00:01.000]Só verso", "♪ ♪ ♪ sem tempo"])
def test_pause_marks_sem_simbolo_devolve_vazio(texto):
    assert pause_marks(texto) == []


# --------------------------------------------------------------------------
# Filtro local: sem rede para quem não precisa
# --------------------------------------------------------------------------
async def test_letra_sem_simbolo_nao_consulta_o_qobuz(rodar):
    await rodar(
        estado=_estado("[00:01.000]Verso 1\n[00:10.000]Verso 2"),
        resposta=_orig(LINHAS_PAUSA_LONGA),
    )
    assert rodar.consultas == []
    assert _engine().chamadas == []
    assert "A letra não tem ♪ ♪ ♪: nada a refazer" in rodar.texto()


async def test_arquivo_sem_letra_nao_consulta_o_qobuz(rodar):
    await rodar(estado=_estado(""), resposta=_orig(LINHAS_PAUSA_LONGA))
    assert rodar.consultas == [] and _engine().chamadas == []
    assert "Arquivo sem letra" in rodar.texto()


async def test_letra_de_outro_provedor_nao_e_tocada(rodar):
    await rodar(
        estado=_estado(LETRA_COM_PAUSA_ERRADA, source="BiniLyrics"),
        resposta=_orig(LINHAS_PAUSA_CURTA),
    )
    assert rodar.consultas == [] and _engine().chamadas == []
    assert "só letras do Qobuz são refeitas" in rodar.texto()


# --------------------------------------------------------------------------
# Decisão: só regrava quando as pausas mudam
# --------------------------------------------------------------------------
async def test_pausas_ja_corretas_nao_regravam(rodar):
    await rodar(
        estado=_estado(LETRA_COM_PAUSA_LONGA), resposta=_orig(LINHAS_PAUSA_LONGA)
    )
    assert _engine().chamadas == []
    assert "Pausas já corretas (1)" in rodar.texto()


async def test_simbolo_no_meio_da_pausa_e_movido_para_o_inicio(rodar):
    await rodar(
        estado=_estado(LETRA_COM_SIMBOLO_NO_MEIO),
        resposta=_orig(LINHAS_PAUSA_LONGA),
    )
    (chamada,) = _engine().chamadas
    assert chamada["qobuz_lyrics_response"] == _orig(LINHAS_PAUSA_LONGA)
    assert "refeitas: 1 → 1" in rodar.texto()


async def test_pausa_curta_gravada_pela_regra_antiga_e_refeita(rodar):
    await rodar(
        estado=_estado(LETRA_COM_PAUSA_ERRADA), resposta=_orig(LINHAS_PAUSA_CURTA)
    )
    (chamada,) = _engine().chamadas
    assert chamada["qobuz_lyrics_response"] == _orig(LINHAS_PAUSA_CURTA)
    assert chamada["qobuz_translation_response"] is None
    assert chamada["better_than"] is None
    assert "pausas ♪ ♪ ♪ refeitas" in rodar.texto()
    assert "refeitas: 1 → 0" in rodar.texto()


async def test_simulacao_nao_grava(rodar):
    await rodar(
        estado=_estado(LETRA_COM_PAUSA_ERRADA),
        resposta=_orig(LINHAS_PAUSA_CURTA),
        dry_run=True,
    )
    (chamada,) = _engine().chamadas
    assert chamada["dry_run"] is True


# --------------------------------------------------------------------------
# Salvaguardas: nunca troca o tipo de letra nem confia em ID duvidoso
# --------------------------------------------------------------------------
async def test_letra_bilingue_nao_vira_original_se_a_traducao_sumiu(rodar):
    # Arquivo bilíngue, mas hoje o Qobuz só tem a original em outro idioma e
    # nenhuma tradução: regravar apagaria a tradução. Quem decide é o lyrics normal.
    await rodar(
        estado=_estado(LETRA_COM_PAUSA_ERRADA, bilingue=True, lang="en+pt"),
        resposta=_orig(LINHAS_PAUSA_CURTA, lang="en"),
        trad=None,
    )
    assert _engine().chamadas == []
    assert "rode o lyrics sem --refazer-pausas" in rodar.texto()


async def test_letra_bilingue_e_refeita_como_bilingue(rodar):
    traducao = {
        "translation": {
            "lang": "pt",
            "lines": [
                {"start": 1000, "end": 4000, "line": "Verso 1 (pt)"},
                {"line": ""},
                {"start": 4600, "end": 7000, "line": "Verso 2 (pt)"},
            ],
        }
    }
    await rodar(
        estado=_estado(LETRA_COM_PAUSA_ERRADA, bilingue=True, lang="en+pt"),
        resposta=_orig(LINHAS_PAUSA_CURTA, lang="en"),
        trad=traducao,
    )
    (chamada,) = _engine().chamadas
    assert chamada["qobuz_translation_response"] == traducao["translation"]


async def test_track_id_nao_confiavel_nao_regrava(rodar):
    await rodar(
        estado=_estado(LETRA_COM_PAUSA_ERRADA),
        resposta=_orig(LINHAS_PAUSA_CURTA),
        track_id=None,
    )
    assert _engine().chamadas == []


async def test_qobuz_sem_letra_sincronizada_nao_mexe(rodar):
    await rodar(
        estado=_estado(LETRA_COM_PAUSA_ERRADA),
        resposta=_orig([{"line": "só texto"}]),
    )
    assert _engine().chamadas == []
    assert "não tem letra sincronizada" in rodar.texto()


async def test_nao_le_nem_grava_o_progresso_do_lyrics(rodar):
    # O progresso é compartilhado com o lyrics normal (--resume/--incremental):
    # marcar aqui um arquivo como "feito" o esconderia de lá.
    class _Progresso:
        skipping = True

        def filter_pending(self, arquivos):
            raise AssertionError("não deveria filtrar pelo progresso")

        def record(self, *a):
            raise AssertionError("não deveria gravar progresso")

        def finish(self):
            raise AssertionError("não deveria concluir progresso")

        def save(self):
            raise AssertionError("não deveria salvar progresso")

    await rodar(
        estado=_estado(LETRA_COM_PAUSA_ERRADA),
        resposta=_orig(LINHAS_PAUSA_CURTA),
        progress=_Progresso(),
    )
    assert len(_engine().chamadas) == 1
