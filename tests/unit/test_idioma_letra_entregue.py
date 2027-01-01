"""Idioma da letra entregue é o do texto, nunca EN chutado.

Letra em português rotulada EN pelo provedor (ou sem ``lang`` na
resposta do Qobuz, que o núcleo publicado assumia ``en``) tem de
sair PT no COMMENT, em LYRICS_LANG, no campo LYRICS-<LANG>, no
TTML, no resultado/resumo/report e no retroativo. Bilíngue EN+PT
de verdade continua EN+PT; PT+PT não é bilíngue; ``unknown`` sem
evidência continua unknown (sem EN inventado).
"""

import struct
from unittest.mock import MagicMock

import pytest
from mutagen.flac import FLAC

from qobuz_dl import binilyrics, retro_tagger
from qobuz_dl.downloads import downloader
from qobuz_dl.lyrics_engine import (
    LyricsCandidate,
    LyricsEngine,
    LyricsQuery,
    _validar_candidata,
    corrigir_idioma_candidata,
)
from qobuz_dl.settings import QobuzDLSettings

LINHAS_PT = [
    {"start": 1000, "end": 3000, "line": "Eu não sei o que fazer sem você aqui"},
    {"start": 4000, "end": 6000, "line": "O meu coração bate forte quando eu te vejo"},
    {"start": 7000, "end": 9000, "line": "E eu sei que o amor da minha vida é você"},
    {
        "start": 10000,
        "end": 12000,
        "line": "Não vou deixar você partir sem me dizer adeus",
    },
]
LINHAS_EN = [
    {"start": 1000, "end": 3000, "line": "I don't know what to do without you here"},
    {
        "start": 4000,
        "end": 6000,
        "line": "My heart beats strong when I see you there with me",
    },
]
TEXTO_PT = "\n".join(
    f"[00:{linha['start'] // 1000:02d}.000]{linha['line']}" for linha in LINHAS_PT
)


def _flac_minimo(caminho):
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
    return caminho


def _engine(settings=None):
    eng = LyricsEngine(session=MagicMock(), settings=settings or QobuzDLSettings())
    eng.PROVIDERS = ("_provider_qobuz",)
    eng._fetch_musixmatch_lyrics = lambda *a, **k: None
    eng.session.get = lambda *a, **k: MagicMock(status_code=404)
    return eng


def _buscar(tmp_path, resposta, traducao=None, settings=None):
    caminho = _flac_minimo(tmp_path / "faixa.flac")
    resultado = _engine(settings).fetch_and_inject(
        str(caminho),
        "Artista",
        "Faixa",
        "Álbum",
        save_lrc=False,
        embed_lyrics=True,
        qobuz_lyrics_response=resposta,
        qobuz_translation_response=traducao,
        quiet=True,
    )
    return resultado, FLAC(str(caminho))


@pytest.mark.unit
def test_extract_qobuz_sem_lang_nao_assume_en():
    eng = _engine()
    extraido = eng.extract_qobuz_lyrics({"original": {"lines": LINHAS_PT}})
    assert extraido["lang"] == "pt"
    curto = eng.extract_qobuz_lyrics(
        {"original": {"lines": [{"start": 1000, "line": "La la la oh oh"}]}}
    )
    assert curto["lang"] == "unknown"


@pytest.mark.unit
@pytest.mark.parametrize(
    "resposta",
    [
        {"original": {"lines": LINHAS_PT}},
        {"original": {"lang": "en", "lines": LINHAS_PT}},
    ],
)
def test_pt_rotulado_en_sai_pt(tmp_path, resposta):
    resultado, audio = _buscar(tmp_path, resposta)
    assert resultado["language"] == "pt"
    assert resultado["bilingual"] is False
    assert audio["LYRICS_LANG"] == ["pt"]
    assert audio["COMMENT"] == ["Letra: Qobuz (sincronizada, PT)"]
    assert "LYRICS-PT" not in audio


@pytest.mark.unit
def test_bilingue_en_pt_de_verdade_continua(tmp_path):
    resultado, audio = _buscar(
        tmp_path,
        {"original": {"lang": "en", "lines": LINHAS_EN}},
        {"lang": "pt", "lines": LINHAS_PT[:2]},
    )
    assert resultado["language"] == "en+pt"
    assert resultado["bilingual"] is True
    # Juntas (padrão): sem campo duplicado, tradução intercalada.
    assert resultado["translation_field"] is None
    assert audio["LYRICS_LANG"] == ["en+pt"]
    assert "bilíngue EN+PT" in audio["COMMENT"][0]
    assert "campo LYRICS-PT" not in audio["COMMENT"][0]
    assert "LYRICS-PT" not in audio


@pytest.mark.unit
def test_pt_mais_pt_nao_e_bilingue(tmp_path):
    resultado, audio = _buscar(
        tmp_path,
        {"original": {"lang": "en", "lines": LINHAS_PT}},
        {"lang": "pt", "lines": LINHAS_PT},
    )
    assert resultado["language"] == "pt"
    assert resultado["bilingual"] is False
    assert resultado["translation_field"] is None
    assert audio["LYRICS_LANG"] == ["pt"]
    assert audio["LYRICS_BILINGUAL"] == ["0"]
    assert "LYRICS-PT" not in audio
    assert audio["COMMENT"] == ["Letra: Qobuz (sincronizada, PT)"]
    # Atalho: sem tradução inventada na tela da letra.
    evento = downloader._resultado_letra_evento(resultado)
    assert evento["traducao"] == ""


@pytest.mark.unit
def test_unknown_sem_evidencia_nao_vira_en(tmp_path):
    resultado, audio = _buscar(
        tmp_path,
        {"original": {"lines": [{"start": 1000, "line": "La la la oh oh"}]}},
    )
    assert resultado["language"] == "unknown"
    assert audio["COMMENT"] == ["Letra: Qobuz (sincronizada)"]
    report = downloader._build_letras_report(resultado, "pt", None)
    assert report["idioma_original"] == ""


@pytest.mark.unit
def test_candidata_unknown_pt_e_corrigida_e_report():
    candidata = LyricsCandidate(TEXTO_PT, "LRCLIB", True, language="unknown")
    corrigida = corrigir_idioma_candidata(candidata)
    assert corrigida.language == "pt"
    report = downloader._build_letras_report(
        {"success": True, "language": "pt+pt", "bilingual": True, "source": "Qobuz"},
        "pt",
        None,
    )
    assert report["idioma_original"] == "pt"
    assert report["bilingue"] is False


@pytest.mark.unit
def test_ttml_sai_com_xml_lang_pt_br(tmp_path):
    caminho = _flac_minimo(tmp_path / "faixa.flac")
    eng = _engine(QobuzDLSettings(lyrics_format="ambos", lyrics_location="ambos"))
    resultado = eng.fetch_and_inject(
        str(caminho),
        "Artista",
        "Faixa",
        "Álbum",
        qobuz_lyrics_response={"original": {"lang": "en", "lines": LINHAS_PT}},
        quiet=True,
    )
    assert resultado["language"] == "pt"
    audio = FLAC(str(caminho))
    assert 'xml:lang="pt-BR"' in audio["LYRICS_TTML"][0]
    assert 'xml:lang="pt-BR"' in (tmp_path / "faixa.ttml").read_text(encoding="utf-8")
    # COMMENT/LYRICS_LANG seguem PT/pt, sem região inventada neles.
    assert audio["LYRICS_LANG"] == ["pt"]
    assert "PT)" in audio["COMMENT"][0] or ", PT," in audio["COMMENT"][0]


@pytest.mark.unit
def test_retroativo_existente_pt_rotulado_en_conta_como_pt(tmp_path):
    caminho = _flac_minimo(tmp_path / "faixa.flac")
    audio = FLAC(str(caminho))
    audio["LYRICS"] = TEXTO_PT
    audio["LYRICS_LANG"] = "en"
    audio["LYRICS_SOURCE"] = "Qobuz"
    audio["COMMENT"] = "Letra: Qobuz (sincronizada, EN)"
    audio.save()
    estado = retro_tagger.inspect_existing_lyrics(str(caminho))
    assert estado["language"] == "pt"
    assert "PT" in retro_tagger._descrever_letra(estado)
    assert "EN" not in retro_tagger._descrever_letra(estado)


@pytest.mark.unit
def test_descricao_unknown_e_mesma_lingua():
    estado = {
        "has_lyrics": True,
        "is_synced": True,
        "language": "unknown",
        "source": "LRCLIB",
    }
    assert "idioma não identificado" in retro_tagger._descrever_letra(estado)
    resultado = {"synchronized": True, "language": "pt+pt", "source": "Qobuz"}
    descricao = retro_tagger._descrever_resultado(resultado)
    assert "PT" in descricao
    assert "PT+PT" not in descricao


@pytest.mark.unit
def test_ttml_en_bilingue_e_unknown(tmp_path):
    caminho = _flac_minimo(tmp_path / "en.flac")
    eng = _engine(QobuzDLSettings(lyrics_format="ambos", lyrics_location="ambos"))
    resultado = eng.fetch_and_inject(
        str(caminho),
        "Artista",
        "Faixa",
        "Álbum",
        qobuz_lyrics_response={"original": {"lang": "en", "lines": LINHAS_EN}},
        qobuz_translation_response={"lang": "pt", "lines": LINHAS_PT[:2]},
        quiet=True,
    )
    assert resultado["language"] == "en+pt"
    assert resultado["translation_field"] is None
    audio = FLAC(str(caminho))
    assert "LYRICS-PT" not in audio
    ttml = audio["LYRICS_TTML"][0]
    assert 'xml:lang="en">' in ttml or 'xml:lang="en"' in ttml.split("<head>")[0]
    assert 'xml:lang="pt-BR"' in ttml  # tradução
    assert "bilíngue EN+PT" in audio["COMMENT"][0]
    assert 'xml:lang="pt-BR"' in (tmp_path / "en.ttml").read_text(encoding="utf-8")

    caminho2 = _flac_minimo(tmp_path / "unknown.flac")
    eng2 = _engine(QobuzDLSettings(lyrics_format="ambos", lyrics_location="ambos"))
    resultado2 = eng2.fetch_and_inject(
        str(caminho2),
        "Artista",
        "Faixa",
        "Álbum",
        qobuz_lyrics_response={
            "original": {"lines": [{"start": 1000, "line": "La la la oh oh"}]}
        },
        quiet=True,
    )
    assert resultado2["language"] == "unknown"
    ttml2 = FLAC(str(caminho2))["LYRICS_TTML"][0]
    assert "xml:lang" not in ttml2.split("<head>")[0]


@pytest.mark.unit
def test_candidata_duracao_divergente_nao_vence():
    query = LyricsQuery(artist="A", track="T", album="", duration=180)
    longa = LyricsCandidate(
        "[00:01.000]verso\n[04:00.000]verso de outra gravação",
        "BiniLyrics",
        True,
        language="pt",
    )
    assert _validar_candidata(longa, query) is None
    # Dentro da folga do núcleo (último verso até duração + 5s): vale.
    dentro = LyricsCandidate(
        "[00:01.000]verso\n[03:04.000]último verso", "BiniLyrics", True, language="pt"
    )
    assert _validar_candidata(dentro, query) is not None
    # Sem duração conhecida: nada a validar, candidata fica.
    sem_duracao = LyricsQuery(artist="A", track="T", album="")
    assert _validar_candidata(longa, sem_duracao) is not None


@pytest.mark.unit
def test_binilyrics_isrc_com_duracao_divergente_nao_vence():
    divergente = {
        "lyricsUrl": "https://exemplo/ttml",
        "isrc": "BRXXX0000001",
        "track_name": "Song",
        "artist_name": "Emicida",
        "duration": 300,
    }
    assert (
        binilyrics.select_candidate(
            [divergente], isrc="BRXXX0000001", title="Song", duration=180
        )
        is None
    )
    dentro = dict(divergente, duration=183)
    assert (
        binilyrics.select_candidate(
            [dentro], isrc="BRXXX0000001", title="Song", duration=180
        )
        is dentro
    )


@pytest.mark.unit
def test_fetch_duracao_divergente_nao_grava_e_dentro_grava(tmp_path):
    caminho = _flac_minimo(tmp_path / "curta.flac")
    resultado = _engine().fetch_and_inject(
        str(caminho),
        "Artista",
        "Faixa",
        "Álbum",
        duration=5,
        save_lrc=False,
        embed_lyrics=True,
        qobuz_lyrics_response={"original": {"lang": "en", "lines": LINHAS_PT}},
        quiet=True,
    )
    assert resultado["success"] is False
    assert "LYRICS" not in FLAC(str(caminho))
    caminho2 = _flac_minimo(tmp_path / "certa.flac")
    resultado2 = _engine().fetch_and_inject(
        str(caminho2),
        "Artista",
        "Faixa",
        "Álbum",
        duration=180,
        save_lrc=False,
        embed_lyrics=True,
        qobuz_lyrics_response={"original": {"lang": "en", "lines": LINHAS_PT}},
        quiet=True,
    )
    assert resultado2["success"] is True
    assert resultado2["language"] == "pt"


@pytest.mark.unit
def test_ttml_derivado_de_pt_rotulado_en_sai_pt_br(tmp_path):
    caminho = _flac_minimo(tmp_path / "faixa.flac")
    audio = FLAC(str(caminho))
    audio["LYRICS"] = TEXTO_PT
    audio["LYRICS_LANG"] = "en"
    audio["LYRICS_SOURCE"] = "Qobuz"
    audio.save()
    alterou, _texto = retro_tagger._aplicar_derivados_da_letra(
        str(caminho),
        QobuzDLSettings(lyrics_format="ambos", lyrics_location="ambos"),
    )
    assert alterou
    assert 'xml:lang="pt-BR"' in FLAC(str(caminho))["LYRICS_TTML"][0]
    assert 'xml:lang="pt-BR"' in (tmp_path / "faixa.ttml").read_text(encoding="utf-8")


@pytest.mark.unit
def test_retroativo_idioma_esperado_e_o_detectado_sem_troca_em_loop():
    # Resposta Qobuz PT rotulada EN: idioma esperado é PT (detectado),
    # igual ao da letra existente -> sem troca, sem regravar em loop.
    bloco = {"lang": "en", "lines": LINHAS_PT}
    assert retro_tagger._idioma_bloco_qobuz(bloco) == "pt"
    estado = {
        "has_lyrics": True,
        "is_synced": True,
        "language": "pt",
        "source": "Qobuz",
        "is_bilingual": False,
    }
    precisa, _motivo = retro_tagger._decidir_troca(
        estado, retro_tagger.RANK_QOBUZ_SYNCED, "pt"
    )
    assert precisa is False
    # Região não é divergência: pt-br existente x pt esperado fica.
    estado_br = dict(estado, language="pt-br")
    precisa, _motivo = retro_tagger._decidir_troca(
        estado_br, retro_tagger.RANK_QOBUZ_SYNCED, "pt"
    )
    assert precisa is False


@pytest.mark.unit
def test_ttml_derivado_aspas_simples_e_pt_pt_preservado(tmp_path):
    import xml.etree.ElementTree as ET

    caminho = _flac_minimo(tmp_path / "faixa.flac")
    audio = FLAC(str(caminho))
    audio["LYRICS"] = TEXTO_PT
    audio["LYRICS_LANG"] = "pt"
    audio["LYRICS_TTML"] = [
        "<?xml version='1.0' encoding='UTF-8'?>"
        "<tt xmlns='http://www.w3.org/ns/ttml' xml:lang='pt'>"
        "<head><metadata/></head><body><div>"
        "<p begin='00:00:01.000' end='00:00:03.000'>"
        "Eu não sei o que fazer sem você aqui</p>"
        "</div></body></tt>"
    ]
    audio.save()
    alterou, _texto = retro_tagger._aplicar_derivados_da_letra(
        str(caminho),
        QobuzDLSettings(lyrics_format="ttml", lyrics_location="arquivo"),
    )
    assert alterou
    sidecar = (tmp_path / "faixa.ttml").read_text(encoding="utf-8")
    raiz = ET.fromstring(sidecar)  # atributo duplicado quebraria aqui
    assert raiz.get("{http://www.w3.org/XML/1998/namespace}lang") == "pt-BR"

    caminho2 = _flac_minimo(tmp_path / "ptpt.flac")
    audio2 = FLAC(str(caminho2))
    audio2["LYRICS"] = TEXTO_PT
    audio2["LYRICS_LANG"] = "pt-PT"
    audio2.save()
    retro_tagger._aplicar_derivados_da_letra(
        str(caminho2),
        QobuzDLSettings(lyrics_format="ambos", lyrics_location="ambos"),
    )
    assert 'xml:lang="pt-PT"' in FLAC(str(caminho2))["LYRICS_TTML"][0]
    assert 'xml:lang="pt-PT"' in (tmp_path / "ptpt.ttml").read_text(encoding="utf-8")


@pytest.mark.unit
def test_lrclib_monolingue_pt_ttml_pt_br(tmp_path):
    caminho = _flac_minimo(tmp_path / "faixa.flac")
    eng = _engine(QobuzDLSettings(lyrics_format="ambos", lyrics_location="ambos"))
    eng.PROVIDERS = ("_provider_lrclib",)
    eng._provider_lrclib = lambda query: LyricsCandidate(
        TEXTO_PT, "LRCLIB", True, language="unknown"
    )
    resultado = eng.fetch_and_inject(
        str(caminho), "Artista", "Faixa", "Álbum", quiet=True
    )
    assert resultado["success"] and resultado["language"] == "pt"
    assert 'xml:lang="pt-BR"' in FLAC(str(caminho))["LYRICS_TTML"][0]
    assert 'xml:lang="pt-BR"' in (tmp_path / "faixa.ttml").read_text(encoding="utf-8")


@pytest.mark.unit
def test_colapso_mesma_lingua_nao_liga_word_sync():
    from ultra_core.letras.ttml import LetraEstruturada, LinhaLetra, PalavraLetra

    linhas = tuple(
        LinhaLetra(
            texto=linha["line"],
            inicio_ms=linha["start"],
            fim_ms=linha["end"],
            traducao=linha["line"],
            palavras=(
                PalavraLetra(
                    texto=linha["line"].split()[0],
                    inicio_ms=linha["start"],
                    fim_ms=linha["start"] + 500,
                ),
            ),
        )
        for linha in LINHAS_PT
    )
    estruturada = LetraEstruturada(
        linhas=linhas,
        idioma_original="en",
        idioma_traducao="pt",
        tipo_traducao="humana",
        traducao_completa=True,
    )
    candidata = LyricsCandidate(
        TEXTO_PT,
        "BiniLyrics",
        True,
        language="en+pt",
        bilingual=True,
        estruturada=estruturada,
    )
    corrigida = corrigir_idioma_candidata(candidata)
    assert corrigida.language == "pt"
    assert "<00:" not in corrigida.text  # sem tempos por palavra novos


@pytest.mark.unit
def test_escrita_explicita_nao_e_equivalencia_regional():
    estado = {
        "has_lyrics": True,
        "is_synced": True,
        "language": "en+zh-hans",
        "source": "Qobuz",
        "is_bilingual": True,
    }
    precisa, motivo = retro_tagger._decidir_troca(
        estado, retro_tagger.RANK_QOBUZ_BILINGUAL, "en+zh-hant"
    )
    assert precisa is True and motivo == "idioma"
    assert retro_tagger._chave_idioma("zh-Hans") != retro_tagger._chave_idioma(
        "zh-Hant"
    )
    assert retro_tagger._chave_idioma("pt") == retro_tagger._chave_idioma("pt-BR")
