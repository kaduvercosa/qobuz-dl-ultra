"""Letras LRC/Neutron: padrão lrc+embutida, word-sync desligado.

Existente monolíngue sobe p/ LRC bilíngue intercalada com timestamps
iguais (tradução sincronizada de outra fonte, TTML/campo separado/
sidecar já gravados), --force converte localmente quando a candidata
nova não serve, TTML não vence com o padrão LRC, explícito
ttml/ambos é preservado e destino fora da escolha nunca é apagado.
"""

import configparser
import os
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from mutagen.flac import FLAC
from mutagen.id3 import ID3, USLT
from ultra_core.letras.engine import LyricsEngine as CoreLyricsEngine

from qobuz_dl import retro_tagger as rt
from qobuz_dl.config_padroes import CONFIG_PADROES, TABELA
from qobuz_dl.letras import conversao_lrc, lyrics_journal
from qobuz_dl.lyrics_engine import LyricsCandidate, LyricsEngine
from qobuz_dl.settings import QobuzDLSettings

from .test_metadata_tagging import _flac_minimo

pytestmark = pytest.mark.unit

MONO = "[00:01.00]Hello world\n[00:05.00]Second line\n"
CAMPO_PT = "[00:01.40]Olá mundo\n[00:05.40]Segunda linha\n"
BILINGUE = (
    "[00:01.00]Hello world\n[00:01.00]Olá mundo\n"
    "[00:05.00]Second line\n[00:05.00]Segunda linha\n"
)
TTML_BILINGUE = """<?xml version="1.0" encoding="UTF-8"?>
<tt xmlns="http://www.w3.org/ns/ttml" xmlns:itunes="http://music.apple.com/lyric-ttml-internal" xmlns:ttm="http://www.w3.org/ns/ttml#metadata" xml:lang="en">
<head><metadata><iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">
<translations><translation xml:lang="pt-BR" type="subtitle">
<text for="L1">Olá mundo</text><text for="L2">Segunda linha</text>
</translation></translations></iTunesMetadata></metadata></head>
<body><div><p begin="00:01.000" end="00:04.000" itunes:key="L1">Hello world</p>
<p begin="00:05.000" end="00:08.000" itunes:key="L2">Second line</p></div></body></tt>
"""


def _flac(tmp_path, tags=None, nome="faixa.flac"):
    caminho = _flac_minimo(tmp_path / nome)
    audio = FLAC(caminho)
    audio["TITLE"] = ["Faixa"]
    audio["ARTIST"] = ["Artista"]
    for chave, valor in (tags or {}).items():
        audio[chave] = [valor]
    audio.save()
    return caminho


def _principal(caminho):
    return FLAC(caminho)["LYRICS"][0]


# ------------------------------------------------------------------ padrão
def test_padrao_lrc_embutida_word_sync_desligado_e_fetch_ligado():
    settings = QobuzDLSettings()
    assert settings.lyrics_format == "lrc"
    assert settings.lyrics_location == "embutida"
    assert settings.lyrics_word_sync is False
    assert CONFIG_PADROES["lyrics_format"] == "lrc"
    assert CONFIG_PADROES["lyrics_location"] == "embutida"
    assert CONFIG_PADROES["lyrics_word_sync"] == "false"
    assert TABELA["fetch_lyrics"].padrao == "true"
    from qobuz_dl.cli import CliConfig

    assert CliConfig().fetch_lyrics is True


def test_config_exemplo_traz_padrao_completo():
    caminho = os.path.join(
        os.path.dirname(__file__), "..", "..", "docs", "config.example.ini"
    )
    with open(caminho, encoding="utf-8") as arquivo:
        texto = arquivo.read()
    assert "fetch_lyrics = true" in texto
    assert "lyrics_format = lrc" in texto
    assert "lyrics_location = embutida" in texto
    assert "lyrics_word_sync = false" in texto


def test_fetch_lyrics_explicito_desligado_e_preservado():
    from qobuz_dl.cli import _load_cli_config

    for valores, esperado in (
        ({}, True),
        ({"fetch_lyrics": "false"}, False),
        ({"lyrics": "false"}, False),
        ({"lyrics": "true", "fetch_lyrics": "false"}, True),
    ):
        cfg = configparser.ConfigParser(interpolation=None)
        cfg["qobuz"] = {
            "email": "",
            "default_limit": "500",
            "default_quality": "27",
            "app_id": "",
            "secrets": "",
            **valores,
        }
        carregado = _load_cli_config(cfg, 0.0, persistir=False)
        assert carregado.fetch_lyrics is esperado


# ------------------------------------------------------------------ puro
def test_intercalar_campo_com_timestamps_diferentes():
    original = conversao_lrc.linhas_lrc(MONO)
    traducao = conversao_lrc.linhas_lrc(CAMPO_PT)
    assert conversao_lrc.intercalar(original, traducao) == BILINGUE.strip()


def test_intercalar_ambiguo_nao_gera_nada():
    original = conversao_lrc.linhas_lrc(MONO)
    traducao = conversao_lrc.linhas_lrc("[00:02.00]Só uma\n")
    assert conversao_lrc.intercalar(original, traducao) is None


def test_normalizar_timestamps_diferentes_e_blocos():
    diferente = conversao_lrc.linhas_lrc(
        "[00:01.00]Hello world\n[00:01.40]Olá mundo\n"
        "[00:05.00]Second line\n[00:05.40]Segunda linha\n"
    )
    assert conversao_lrc.normalizar_bilingue(diferente) == BILINGUE.strip()
    blocos = conversao_lrc.linhas_lrc(MONO + CAMPO_PT)
    assert conversao_lrc.normalizar_bilingue(blocos) == BILINGUE.strip()


def test_normalizar_bilingue_preserva_versos_sem_par_evidente():
    linhas = conversao_lrc.linhas_lrc(
        "[00:01.00]First verse\n[00:01.40]Primeiro verso\n"
        "[00:05.00]Second verse\n[00:09.00]Third verse\n"
    )

    normalizado = conversao_lrc.normalizar_bilingue(linhas)

    assert conversao_lrc.linhas_lrc(normalizado or "") == [
        (1000, "First verse"),
        (1000, "Primeiro verso"),
        (5000, "Second verse"),
        (9000, "Third verse"),
    ]


def test_normalizar_bilingue_recusa_pares_sem_evidencia_temporal():
    linhas = conversao_lrc.linhas_lrc(
        "[00:01.00]First verse\n[00:05.00]Second verse\n"
        "[00:09.00]Third verse\n[00:13.00]Fourth verse\n"
    )

    assert conversao_lrc.normalizar_bilingue(linhas) is None


def test_alinhar_bilingue_preserva_pares_novos_e_nao_confunde_texto_igual():
    original = [(1000, "First verse"), (6000, "Third verse")]
    candidata = (
        "[00:02.00]First verse\n[00:02.00]Third verse\n"
        "[00:04.00]New verse\n[00:04.00]New translation\n"
        "[00:07.00]Third verse\n[00:07.00]Third translation\n"
    )

    alinhada = conversao_lrc._alinhar_bilingue_a_original(
        candidata, original, word_sync=False
    )

    assert conversao_lrc.linhas_lrc(alinhada) == [
        (1000, "First verse"),
        (1000, "Third verse"),
        (4000, "New verse"),
        (4000, "New translation"),
        (6000, "Third verse"),
        (6000, "Third translation"),
    ]


def test_alinhar_bilingue_ordena_ocorrencias_repetidas_por_tempo():
    original = conversao_lrc.linhas_lrc("[00:01.00][00:09.00]Chorus\n[00:04.00]Verse\n")
    candidata = (
        "[00:02.00]Chorus\n[00:02.00]Tradução do refrão\n"
        "[00:05.00]Verse\n[00:05.00]Tradução do verso\n"
        "[00:10.00]Chorus\n[00:10.00]Tradução do refrão\n"
    )

    alinhada = conversao_lrc._alinhar_bilingue_a_original(
        candidata, original, word_sync=False
    )

    assert conversao_lrc.linhas_lrc(alinhada) == [
        (1000, "Chorus"),
        (1000, "Tradução do refrão"),
        (4000, "Verse"),
        (4000, "Tradução do verso"),
        (9000, "Chorus"),
        (9000, "Tradução do refrão"),
    ]


def test_alinhar_bilingue_ordena_candidata_com_marcas_multiplas():
    original = conversao_lrc.linhas_lrc("[00:01.00][00:09.00]Chorus\n[00:04.00]Verse\n")
    candidata = (
        "[00:02.00][00:10.00]Chorus\n"
        "[00:02.00][00:10.00]Tradução do refrão\n"
        "[00:05.00]Verse\n[00:05.00]Tradução do verso\n"
    )

    alinhada = conversao_lrc._alinhar_bilingue_a_original(
        candidata, original, word_sync=False
    )

    assert conversao_lrc.linhas_lrc(alinhada) == [
        (1000, "Chorus"),
        (1000, "Tradução do refrão"),
        (4000, "Verse"),
        (4000, "Tradução do verso"),
        (9000, "Chorus"),
        (9000, "Tradução do refrão"),
    ]


@pytest.mark.parametrize(
    ("tempo_original", "tempo_candidato", "tempo_alinhado"),
    [(1000, 2000, 1000), (2500, 2000, 2500)],
)
def test_alinhar_bilingue_desloca_marcas_word_sync_com_o_verso(
    tempo_original, tempo_candidato, tempo_alinhado
):
    original = conversao_lrc.linhas_lrc(
        f"[{tempo_original // 60000:02d}:{(tempo_original % 60000) / 1000:05.2f}]"
        f"<{tempo_original // 60000:02d}:{(tempo_original % 60000) / 1000:05.2f}>First "
        f"<{(tempo_original + 500) // 60000:02d}:"
        f"{((tempo_original + 500) % 60000) / 1000:05.2f}>verse",
        word_sync=True,
    )
    candidata = (
        f"[{tempo_candidato // 60000:02d}:{(tempo_candidato % 60000) / 1000:05.2f}]"
        f"<{tempo_candidato // 60000:02d}:"
        f"{(tempo_candidato % 60000) / 1000:05.2f}>First "
        f"<{(tempo_candidato + 500) // 60000:02d}:"
        f"{((tempo_candidato + 500) % 60000) / 1000:05.2f}>verse\n"
        f"[{tempo_candidato // 60000:02d}:{(tempo_candidato % 60000) / 1000:05.2f}]"
        f"<{tempo_candidato // 60000:02d}:"
        f"{(tempo_candidato % 60000) / 1000:05.2f}>Primeiro "
        f"<{(tempo_candidato + 500) // 60000:02d}:"
        f"{((tempo_candidato + 500) % 60000) / 1000:05.2f}>verso"
    )

    alinhada = conversao_lrc._alinhar_bilingue_a_original(
        candidata, original, word_sync=True
    )

    tempo_txt = f"{tempo_alinhado / 1000:05.2f}"
    palavra_txt = f"{(tempo_alinhado + 500) / 1000:05.2f}"
    assert alinhada == (
        f"[00:{tempo_txt}]<00:{tempo_txt}>First <00:{palavra_txt}>verse\n"
        f"[00:{tempo_txt}]<00:{tempo_txt}>Primeiro <00:{palavra_txt}>verso"
    )


def test_alinhar_bilingue_nao_antecipa_word_sync_abaixo_de_zero():
    original = conversao_lrc.linhas_lrc(
        "[offset:+1000]\n[00:00.80]<00:00.80>First <00:01.20>verse",
        word_sync=True,
    )
    candidata = (
        "[00:00.00]<00:00.00>First <00:00.20>verse\n"
        "[00:00.00]<00:00.00>Primeiro <00:00.20>verso"
    )

    alinhada = conversao_lrc._alinhar_bilingue_a_original(
        candidata, original, word_sync=True
    )

    assert alinhada == candidata


# ------------------------------------------------------------------ conversão
def test_campo_separado_sobe_principal_sem_apagar_campo(tmp_path):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": MONO,
            "LYRICS-PT": CAMPO_PT,
            "LYRICS_LANG": "en",
            "LYRICS_SOURCE": "qobuz",
        },
    )
    alterou, texto = rt._aplicar_derivados_da_letra(caminho, QobuzDLSettings())
    assert alterou is True
    assert "bilíngue" in texto
    assert _principal(caminho) == BILINGUE.strip()
    audio = FLAC(caminho)
    assert audio["LYRICS-PT"][0] == CAMPO_PT  # campo preservado
    assert audio["LYRICS_LANG"][0] == "en+pt"
    assert audio["LYRICS_BILINGUAL"][0] == "1"
    # Idempotente.
    assert rt._aplicar_derivados_da_letra(caminho, QobuzDLSettings())[0] is False


def test_candidato_bilingue_incompleto_nao_apaga_versos_existentes(tmp_path):
    principal = "[00:01.00]Hello world\n[00:05.00]Second line\n[00:09.00]Third verse\n"
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": principal,
            "LYRICS_TTML": TTML_BILINGUE,
            "LYRICS_LANG": "en",
        },
    )

    alterou, _texto = conversao_lrc.converter_letra_existente(
        caminho, formato="lrc", local="embutida", idioma_alvo="pt-BR"
    )

    assert alterou is False
    assert _principal(caminho).strip() == principal.strip()


def test_campo_de_outro_idioma_nao_vira_traducao_do_alvo(tmp_path):
    espanhol = "[00:01.00]Hola mundo\n[00:05.00]Segunda línea\n"
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": MONO,
            "LYRICS-ES": espanhol,
            "LYRICS_LANG": "en",
        },
    )

    alterou, _texto = conversao_lrc.converter_letra_existente(
        caminho, formato="lrc", local="embutida", idioma_alvo="pt"
    )

    assert alterou is False
    assert _principal(caminho).strip() == MONO.strip()
    audio = FLAC(caminho)
    assert audio["LYRICS-ES"][0] == espanhol
    assert audio["LYRICS_LANG"][0] == "en"


def test_ttml_embutido_converte_principal_e_ttml_fica(tmp_path):
    caminho = _flac(
        tmp_path,
        {"LYRICS": MONO, "LYRICS_TTML": TTML_BILINGUE, "LYRICS_LANG": "en"},
    )
    alterou, _texto = rt._aplicar_derivados_da_letra(caminho, QobuzDLSettings())
    assert alterou is True
    assert _principal(caminho) == BILINGUE.strip()
    assert FLAC(caminho)["LYRICS_TTML"][0] == TTML_BILINGUE


def test_ttml_explicito_preserva_principal_e_destino(tmp_path):
    caminho = _flac(
        tmp_path,
        {"LYRICS": MONO, "LYRICS_TTML": TTML_BILINGUE, "LYRICS_LANG": "en"},
    )
    settings = QobuzDLSettings(lyrics_format="ttml", lyrics_location="embutida")
    alterou, _texto = rt._aplicar_derivados_da_letra(caminho, settings)
    assert alterou is False
    assert _principal(caminho) == MONO  # fora da escolha: intocada
    assert FLAC(caminho)["LYRICS_TTML"][0] == TTML_BILINGUE


def test_ambos_completa_lrc_e_preserva_ttml(tmp_path):
    caminho = _flac(
        tmp_path,
        {"LYRICS": MONO, "LYRICS_TTML": TTML_BILINGUE, "LYRICS_LANG": "en"},
    )
    settings = QobuzDLSettings(lyrics_format="ambos", lyrics_location="ambos")
    alterou, _texto = rt._aplicar_derivados_da_letra(caminho, settings)
    assert alterou is True
    assert _principal(caminho) == BILINGUE.strip()
    assert FLAC(caminho)["LYRICS_TTML"][0] == TTML_BILINGUE
    sidecar = os.path.splitext(caminho)[0] + ".lrc"
    with open(sidecar, encoding="utf-8") as arquivo:
        assert "Olá mundo" in arquivo.read()


def test_ttml_bilingue_preserva_tempos_da_lrc_original(tmp_path):
    ttml_com_outros_tempos = TTML_BILINGUE.replace(
        'begin="00:01.000" end="00:04.000"',
        'begin="00:02.000" end="00:04.000"',
    ).replace(
        'begin="00:05.000" end="00:08.000"',
        'begin="00:06.000" end="00:08.000"',
    )
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": MONO,
            "LYRICS_LANG": "en",
            "LYRICS_TTML": ttml_com_outros_tempos,
        },
    )

    alterou, _texto = rt._aplicar_derivados_da_letra(caminho, QobuzDLSettings())

    assert alterou is True
    assert _principal(caminho) == BILINGUE.strip()


def test_ttml_nao_substitui_tempos_da_principal_lrc_bilingue(tmp_path):
    ttml_com_outros_tempos = TTML_BILINGUE.replace(
        'begin="00:01.000" end="00:04.000"',
        'begin="00:02.000" end="00:04.000"',
    ).replace(
        'begin="00:05.000" end="00:08.000"',
        'begin="00:06.000" end="00:08.000"',
    )
    principal_separada = (
        "[00:01.00]Hello world\n[00:01.40]Olá mundo\n"
        "[00:05.00]Second line\n[00:05.40]Segunda linha\n"
    )
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": principal_separada,
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
            "LYRICS_TTML": ttml_com_outros_tempos,
        },
    )

    alterou, _texto = conversao_lrc.converter_letra_existente(
        caminho, formato="lrc", local="embutida", idioma_alvo="pt"
    )

    assert alterou is True
    assert _principal(caminho) == BILINGUE.strip()


def test_ttml_copiado_preserva_idioma_regional_pt_pt(tmp_path, monkeypatch):
    caminho = _flac(
        tmp_path,
        {"LYRICS": "[00:01.00]Olá mundo\n", "LYRICS_LANG": "pt"},
    )
    sidecar = os.path.splitext(caminho)[0] + ".ttml"
    original = '<tt xml:lang="pt-PT"><head></head><body></body></tt>'
    with open(sidecar, "w", encoding="utf-8") as arquivo:
        arquivo.write(original)
    monkeypatch.setattr(
        rt, "inspect_existing_lyrics", lambda _path, *_a: {"language": "pt"}
    )

    rt._corrigir_ttml_derivado(
        caminho,
        SimpleNamespace(ttml_acrescentado=True, ttml_embutido_acrescentado=False),
    )

    with open(sidecar, encoding="utf-8") as arquivo:
        assert arquivo.read() == original


def test_sidecar_lrc_alinhado_preserva_titulo_artista_e_credito(tmp_path):
    principal_separada = (
        "[00:01.00]Hello world\n[00:01.40]Olá mundo\n"
        "[00:05.00]Second line\n[00:05.40]Segunda linha\n"
    )
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": principal_separada,
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
            "LYRICS_SOURCE": "Fonte embutida",
        },
    )
    sidecar = os.path.splitext(caminho)[0] + ".lrc"
    with open(sidecar, "w", encoding="utf-8") as arquivo:
        arquivo.write(
            "[ti:Título preservado]\n[ar:Artista preservado]\n"
            "[by:Crédito do sidecar]\n[la:en+pt]\n"
            "[00:01.00]Hello world\n[00:01.40]Olá mundo\n"
            "[00:05.00]Second line\n[00:05.40]Segunda linha\n"
        )

    alterou, _texto = conversao_lrc.converter_letra_existente(
        caminho, formato="lrc", local="arquivo"
    )

    with open(sidecar, encoding="utf-8") as arquivo:
        texto_sidecar = arquivo.read()
    assert alterou is True
    assert "[ti:Título preservado]" in texto_sidecar
    assert "[ar:Artista preservado]" in texto_sidecar
    assert "[by:Crédito do sidecar]" in texto_sidecar
    assert "[by:Fonte embutida]" not in texto_sidecar
    assert "[00:01.00]Hello world\n[00:01.00]Olá mundo" in texto_sidecar
    assert "[00:05.00]Second line\n[00:05.00]Segunda linha" in texto_sidecar


def test_sidecar_bilingue_usado_e_fora_da_escolha_intocado(tmp_path):
    caminho = _flac(tmp_path, {"LYRICS": MONO, "LYRICS_LANG": "en"})
    sidecar = os.path.splitext(caminho)[0] + ".lrc"
    conteudo = "[la:en+pt]\n" + BILINGUE
    with open(sidecar, "w", encoding="utf-8") as arquivo:
        arquivo.write(conteudo)
    alterou, _texto = rt._aplicar_derivados_da_letra(caminho, QobuzDLSettings())
    assert alterou is True
    assert _principal(caminho) == BILINGUE.strip()
    with open(sidecar, encoding="utf-8") as arquivo:
        assert arquivo.read() == conteudo  # destino arquivo não escolhido


def test_sidecar_completado_conforme_destino_arquivo(tmp_path):
    caminho = _flac(
        tmp_path,
        {"LYRICS": BILINGUE, "LYRICS_LANG": "en+pt", "LYRICS_BILINGUAL": "1"},
    )
    sidecar = os.path.splitext(caminho)[0] + ".lrc"
    with open(sidecar, "w", encoding="utf-8") as arquivo:
        arquivo.write(MONO)
    settings = QobuzDLSettings(lyrics_format="lrc", lyrics_location="arquivo")
    alterou, _texto = rt._aplicar_derivados_da_letra(caminho, settings)
    assert alterou is True
    with open(sidecar, encoding="utf-8") as arquivo:
        assert "Olá mundo" in arquivo.read()
    assert _principal(caminho) == BILINGUE  # embutida fora da escolha


def test_timestamps_diferentes_na_principal_corrigidos(tmp_path):
    diferente = (
        "[00:01.00]Hello world\n[00:01.40]Olá mundo\n"
        "[00:05.00]Second line\n[00:05.40]Segunda linha\n"
    )
    caminho = _flac(
        tmp_path,
        {"LYRICS": diferente, "LYRICS_LANG": "en+pt", "LYRICS_BILINGUAL": "1"},
    )
    alterou, _texto = rt._aplicar_derivados_da_letra(caminho, QobuzDLSettings())
    assert alterou is True
    assert _principal(caminho) == BILINGUE.strip()


def test_word_sync_desligado_tira_marcas_de_palavra(tmp_path):
    com_palavra = "[00:01.00]<00:01.00>Hello <00:01.50>world\n"
    caminho = _flac(tmp_path, {"LYRICS": com_palavra, "LYRICS_LANG": "en"})
    alterou, _texto = rt._aplicar_derivados_da_letra(caminho, QobuzDLSettings())
    assert alterou is True
    assert _principal(caminho) == "[00:01.00]Hello world"
    # Explícito ligado: preserva.
    caminho2 = _flac(
        tmp_path, {"LYRICS": com_palavra, "LYRICS_LANG": "en"}, nome="outra.flac"
    )
    settings = QobuzDLSettings(lyrics_word_sync=True)
    rt._aplicar_derivados_da_letra(caminho2, settings)
    assert "<00:01.50>" in _principal(caminho2)


def test_neutron_letra_a_letra_e_sidecar_viram_linha_por_linha(tmp_path):
    # Neutron não lê sincronia por palavra/letra: candidata/existente
    # bilíngue com marcas <mm:ss> na principal E no sidecar sai LRC
    # por linha, original/tradução no mesmo timestamp, nos dois
    # destinos escolhidos; cabeçalho do sidecar é preservado.
    com_letra = (
        "[00:01.00]<00:01.00>H<00:01.10>ello <00:01.50>world\n"
        "[00:01.00]<00:01.00>Olá <00:01.50>mundo\n"
        "[00:05.00]<00:05.00>Second <00:05.50>line\n"
        "[00:05.00]<00:05.00>Segunda <00:05.50>linha\n"
    )
    caminho = _flac(
        tmp_path,
        {"LYRICS": com_letra, "LYRICS_LANG": "en+pt", "LYRICS_BILINGUAL": "1"},
    )
    sidecar = os.path.splitext(caminho)[0] + ".lrc"
    with open(sidecar, "w", encoding="utf-8") as arquivo:
        arquivo.write("[by:Teste]\n[la:en+pt]\n" + com_letra)
    settings = QobuzDLSettings(lyrics_location="ambos")
    assert settings.lyrics_word_sync is False
    alterou, _texto = rt._aplicar_derivados_da_letra(caminho, settings)
    assert alterou is True
    assert _principal(caminho) == BILINGUE.strip()
    with open(sidecar, encoding="utf-8") as arquivo:
        texto_sidecar = arquivo.read()
    assert "<00:" not in texto_sidecar
    assert texto_sidecar == "[by:Teste]\n[la:en+pt]\n" + BILINGUE
    # Idempotente: segunda vez não altera.
    alterou2, _texto2 = rt._aplicar_derivados_da_letra(caminho, settings)
    assert alterou2 is False


def test_word_sync_explicito_preserva_sidecar(tmp_path):
    com_palavra = "[00:01.00]<00:01.00>Hello <00:01.50>world\n"
    caminho = _flac(tmp_path, {"LYRICS": MONO, "LYRICS_LANG": "en"})
    sidecar = os.path.splitext(caminho)[0] + ".lrc"
    with open(sidecar, "w", encoding="utf-8") as arquivo:
        arquivo.write(com_palavra)
    settings = QobuzDLSettings(lyrics_location="arquivo", lyrics_word_sync=True)
    rt._aplicar_derivados_da_letra(caminho, settings)
    with open(sidecar, encoding="utf-8") as arquivo:
        assert "<00:01.50>" in arquivo.read()


def test_ambiguo_e_vazio_nunca_apagam_existente(tmp_path):
    caminho = _flac(
        tmp_path,
        {"LYRICS": MONO, "LYRICS-PT": "[00:02.00]Só uma\n", "LYRICS_LANG": "en"},
    )
    rt._aplicar_derivados_da_letra(caminho, QobuzDLSettings())
    assert _principal(caminho) == MONO


# ------------------------------------------------------------------ ranking
def _engine():
    return LyricsEngine(session=MagicMock(), settings=QobuzDLSettings())


def test_traduzida_vence_monolingue_mesmo_de_rank_pior():
    engine = _engine()
    candidata = LyricsCandidate(
        BILINGUE,
        "Musixmatch",
        True,
        language="en+pt",
        bilingual=True,
        translation_kind="humana",
    )
    # Existente monolíngue do Qobuz: rank 2, tipo nenhuma.
    assert engine._candidata_melhor(candidata, "_provider_musixmatch", 2, "nenhuma")
    assert engine._candidata_final_melhor(candidata, 2, "nenhuma")
    assert engine._provedor_pode_melhorar("_provider_musixmatch", 2, "nenhuma")
    # Monolíngue de rank pior continua fora.
    mono = LyricsCandidate(MONO, "Musixmatch", True, language="en")
    assert not engine._candidata_melhor(mono, "_provider_musixmatch", 2, "nenhuma")
    assert not engine._candidata_final_melhor(mono, 2, "nenhuma")


def test_humana_vence_automatica_e_humana_gravada_nao_sai():
    engine = _engine()
    humana = LyricsCandidate(
        BILINGUE,
        "Musixmatch",
        True,
        language="en+pt",
        bilingual=True,
        translation_kind="humana",
    )
    automatica = LyricsCandidate(
        BILINGUE,
        "Qobuz",
        True,
        language="en+pt",
        bilingual=True,
        translation_kind="automatica",
    )
    assert engine._candidata_final_melhor(humana, 2, "automatica")
    assert not engine._candidata_final_melhor(automatica, 3, "humana")
    mono = LyricsCandidate(MONO, "Qobuz", True, language="en")
    assert not engine._candidata_final_melhor(mono, 3, "humana")


def test_hooks_aceitam_assinaturas_antigas_do_ultra_core(monkeypatch):
    chamadas = []

    def provedor_antigo(self, provider_name, better_than, tipo_atual):
        chamadas.append(("provedor", provider_name, better_than, tipo_atual))
        return True

    def candidata_antiga(self, candidate, provider_name, better_than, tipo_atual):
        chamadas.append(("candidata", provider_name, better_than, tipo_atual))
        return True

    def final_antiga(self, candidate, better_than, tipo_atual):
        chamadas.append(("final", better_than, tipo_atual))
        return True

    monkeypatch.setattr(CoreLyricsEngine, "_provedor_pode_melhorar", provedor_antigo)
    monkeypatch.setattr(CoreLyricsEngine, "_candidata_melhor", candidata_antiga)
    monkeypatch.setattr(CoreLyricsEngine, "_candidata_final_melhor", final_antiga)
    engine = _engine()
    candidata = SimpleNamespace(synchronized=True, bilingual=False, text=MONO)

    assert engine._provedor_pode_melhorar("_provider_test", 2, "nenhuma", True)
    # Tipo atual desconhecido: decisão delegada ao hook do núcleo.
    assert engine._candidata_melhor(candidata, "_provider_test", 2, "", True)
    assert engine._candidata_final_melhor(candidata, 2, "", True)
    assert [chamada[0] for chamada in chamadas] == ["provedor", "candidata", "final"]


def test_hooks_preservam_forcar_quando_o_ultra_core_suporta(monkeypatch):
    chamadas = []

    def provedor_novo(self, provider_name, better_than, tipo_atual, forcar=False):
        chamadas.append(("provedor", forcar))
        return True

    def candidata_nova(
        self, candidate, provider_name, better_than, tipo_atual, forcar=False
    ):
        chamadas.append(("candidata", forcar))
        return True

    def final_nova(self, candidate, better_than, tipo_atual, forcar=False):
        chamadas.append(("final", forcar))
        return True

    monkeypatch.setattr(CoreLyricsEngine, "_provedor_pode_melhorar", provedor_novo)
    monkeypatch.setattr(CoreLyricsEngine, "_candidata_melhor", candidata_nova)
    monkeypatch.setattr(CoreLyricsEngine, "_candidata_final_melhor", final_nova)
    engine = _engine()
    candidata = SimpleNamespace(synchronized=True, bilingual=False, text=MONO)

    assert engine._provedor_pode_melhorar("_provider_test", 2, "nenhuma", True)
    assert engine._candidata_melhor(candidata, "_provider_test", None, "nenhuma", True)
    assert engine._candidata_final_melhor(candidata, None, "nenhuma", True)
    assert chamadas == [("provedor", True), ("candidata", True), ("final", True)]
    # Plain nunca vence, mesmo com hook do núcleo dizendo sim.
    plain = SimpleNamespace(synchronized=False, bilingual=False, text="plain")
    assert not engine._candidata_melhor(plain, "_provider_test", None, "nenhuma", True)
    assert not engine._candidata_final_melhor(plain, None, "nenhuma", True)


# ------------------------------------------------------------------ retroativo
class _EngineFake:
    def __init__(self, resultado):
        self.resultado = resultado
        self.chamadas = []

    def fetch_and_inject(self, **kw):
        self.chamadas.append(kw)
        return dict(self.resultado)

    def close(self):
        pass


async def _rodar_retro(tmp_path, monkeypatch, caminho, engine, *, force=False):
    monkeypatch.setattr(rt.ui, "emit", lambda texto="", end="\n": None)
    monkeypatch.setattr(rt, "LyricsEngine", lambda *a, **k: engine)

    async def buscar(cli, tid, language=None):
        if language:
            return {"translation": None}
        return {
            "original": {
                "lang": "en",
                "lines": [
                    {"start": 1000, "line": "Hello world"},
                    {"start": 5000, "line": "Second line"},
                ],
            }
        }

    monkeypatch.setattr(rt, "fetch_qobuz_lyrics_raw", buscar)
    return await rt.process_retroactive_lyrics_async(
        str(tmp_path),
        SimpleNamespace(),
        settings=QobuzDLSettings(),
        force=force,
    )


async def test_retro_monolingue_procura_traducao_sincronizada(tmp_path, monkeypatch):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": MONO,
            "LYRICS_LANG": "en",
            "LYRICS_SOURCE": "qobuz",
            "QOBUZTRACKID": "100",
        },
    )
    engine = _EngineFake(
        {
            "success": True,
            "source": "Musixmatch",
            "language": "en+pt",
            "synchronized": True,
            "bilingual": True,
            "translation_kind": "humana",
        }
    )
    stats = await _rodar_retro(tmp_path, monkeypatch, caminho, engine)
    assert engine.chamadas, "cascata de tradução não foi consultada"
    assert stats["updated_to_bilingual"] == 1


async def test_retro_force_sem_candidata_converte_local(tmp_path, monkeypatch):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": MONO,
            "LYRICS-PT": CAMPO_PT,
            "LYRICS_LANG": "en",
            "LYRICS_SOURCE": "qobuz",
            "QOBUZTRACKID": "100",
        },
    )
    engine = _EngineFake({"success": False, "synchronized": False, "bilingual": False})
    stats = await _rodar_retro(tmp_path, monkeypatch, caminho, engine, force=True)
    assert _principal(caminho) == BILINGUE.strip()
    assert stats["updated_derivados"] == 1


# ------------------------------------------------- revisões Devin PR #155
def test_sidecar_monolingue_par_de_versos_nao_vira_bilingue(tmp_path):
    caminho = _flac(tmp_path, {"LYRICS": MONO, "LYRICS_LANG": "en"})
    sidecar = tmp_path / "faixa.lrc"
    sidecar.write_text(
        "[la:en]\n[00:01.00]Hello <00:01.50>world\n[00:05.00]Second <00:05.50>line\n",
        encoding="utf-8",
    )
    alterou, _texto = conversao_lrc.converter_letra_existente(
        caminho, formato="lrc", local="ambos"
    )
    assert alterou is True  # só removeu word-sync do sidecar
    texto = sidecar.read_text(encoding="utf-8")
    # Cada verso fica no seu tempo: nada antecipado p/ o anterior.
    assert "[00:01.00]Hello world" in texto
    assert "[00:05.00]Second line" in texto
    assert "<00:" not in texto


def test_offset_do_sidecar_entra_nos_tempos_ao_embutir(tmp_path):
    caminho = _flac(tmp_path, {"LYRICS_LANG": "en"})
    sidecar = tmp_path / "faixa.lrc"
    sidecar.write_text(
        "[offset:+500]\n[00:05.00]Hello world\n[00:09.00]Second line\n",
        encoding="utf-8",
    )
    alterou, _texto = conversao_lrc.converter_letra_existente(
        caminho, formato="lrc", local="embutida"
    )
    assert alterou is True
    # Positivo antecipa: 5,00 - 0,50 = 4,50 (sem cabeçalho p/ deslocar).
    assert _principal(caminho) == "[00:04.50]Hello world\n[00:08.50]Second line"
    assert "[offset:" in sidecar.read_text(encoding="utf-8")  # fonte intacta


def test_offset_nao_desloca_duas_vezes_ao_remover_word_sync(tmp_path):
    caminho = _flac(tmp_path, {"LYRICS": MONO, "LYRICS_LANG": "en"})
    sidecar = tmp_path / "faixa.lrc"
    sidecar.write_text(
        "[la:en]\n[offset:+500]\n"
        "[00:05.00]Hello <00:05.50>world\n"
        "[00:09.00]Second <00:09.50>line\n",
        encoding="utf-8",
    )
    conversao_lrc.converter_letra_existente(caminho, formato="lrc", local="arquivo")
    texto = sidecar.read_text(encoding="utf-8")
    assert "[offset:" not in texto  # já incorporado aos tempos
    assert "[00:04.50]Hello world" in texto
    assert "[00:08.50]Second line" in texto


def test_traducao_desligada_nao_incorpora_campo_separado(tmp_path):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": MONO,
            "LYRICS-PT": CAMPO_PT,
            "LYRICS_LANG": "en",
            "LYRICS_SOURCE": "qobuz",
        },
    )
    settings = QobuzDLSettings()
    settings.fetch_translation = False
    assert settings.lyrics_translation_lang == ""
    rt._aplicar_derivados_da_letra(caminho, settings)
    assert _principal(caminho).strip() == MONO.strip()  # segue monolíngue
    audio = FLAC(caminho)
    assert audio["LYRICS-PT"][0] == CAMPO_PT  # campo preservado, não apagado


def test_sidecar_de_bilingue_com_campo_nao_duplica_traducao(tmp_path):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": BILINGUE,
            "LYRICS-PT": CAMPO_PT,
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
            "LYRICS_SOURCE": "qobuz",
        },
    )
    alterou, _texto = conversao_lrc.converter_letra_existente(
        caminho, formato="lrc", local="arquivo"
    )
    assert alterou is True
    texto = (tmp_path / "faixa.lrc").read_text(encoding="utf-8")
    assert texto.count("Olá mundo") == 1
    assert texto.count("Segunda linha") == 1
    assert "[00:01.00]Olá mundo" in texto


def test_mesmos_versos_nao_substituem_sincronia_bilingue_existente(tmp_path):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": BILINGUE,
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
        },
    )
    sidecar = tmp_path / "faixa.lrc"
    sidecar.write_text(
        "[la:en+pt]\n"
        "[00:02.00]Hello world\n[00:02.00]Olá mundo\n"
        "[00:06.00]Second line\n[00:06.00]Segunda linha\n",
        encoding="utf-8",
    )

    alterou, _texto = conversao_lrc.converter_letra_existente(
        caminho, formato="lrc", local="embutida"
    )

    assert alterou is False
    assert _principal(caminho).strip() == BILINGUE.strip()


def test_completar_nao_duplica_fonte_de_traducao_repetida():
    prioridade = conversao_lrc.linhas_lrc(
        "[00:01.00]Hello world\n[00:01.00]Olá mundo\n"
    )
    fontes = [
        conversao_lrc.linhas_lrc(BILINGUE),
        conversao_lrc.linhas_lrc(CAMPO_PT),
    ]

    completas = conversao_lrc._completar_lrc(prioridade, fontes)

    assert sum(texto == "Olá mundo" for _, texto in completas) == 1
    assert sum(texto == "Segunda linha" for _, texto in completas) == 1


def test_completar_bilingue_alinha_traducao_ao_verso_original(tmp_path):
    principal = (
        "[00:01.00]Hello world\n[00:01.40]Olá mundo\n"
        "[00:05.00]Second line\n[00:05.40]Segunda linha\n"
    )
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": principal,
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
        },
    )
    sidecar = tmp_path / "faixa.lrc"
    sidecar.write_text(
        "[la:en+pt]\n"
        "[00:01.00]Hello world\n[00:01.00]Olá mundo\n"
        "[00:05.00]Second line\n[00:06.00]Extra line\n",
        encoding="utf-8",
    )

    conversao_lrc.converter_letra_existente(caminho, formato="lrc", local="arquivo")

    linhas = conversao_lrc.linhas_lrc(sidecar.read_text(encoding="utf-8"))
    tempo_original = next(ms for ms, texto in linhas if texto == "Second line")
    tempo_traducao = next(ms for ms, texto in linhas if texto == "Segunda linha")
    assert tempo_original == tempo_traducao == 5000


def test_ttml_malformado_nao_e_copiado_para_destino_vazio(tmp_path):
    caminho = _flac(tmp_path, {"LYRICS": MONO, "LYRICS_LANG": "en"})
    (tmp_path / "faixa.ttml").write_text("<tt><p>broken", encoding="utf-8")

    alterou, _texto = conversao_lrc.converter_letra_existente(
        caminho, formato="ttml", local="embutida"
    )

    assert alterou is True
    ttml = FLAC(caminho)["LYRICS_TTML"][0]
    assert "Hello world" in ttml
    assert "broken" not in ttml


def test_offset_colapsado_no_sidecar_nao_vira_bilingue_na_proxima_execucao(
    tmp_path,
):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": (
                "[offset:+500]\n[00:00.10]First verse\n[00:00.40]Second verse\n"
            ),
            "LYRICS_LANG": "en",
        },
    )
    sidecar = tmp_path / "faixa.lrc"

    conversao_lrc.converter_letra_existente(caminho, formato="lrc", local="arquivo")
    assert "[lyrics_bilingual:0]" in sidecar.read_text(encoding="utf-8").lower()

    conversao_lrc.converter_letra_existente(caminho, formato="lrc", local="embutida")

    audio = FLAC(caminho)
    assert audio.get("LYRICS_BILINGUAL", [""])[0] != "1"


def test_lrc_alinhado_preserva_verso_extra_da_principal_parcial(tmp_path):
    parcial = (
        "[00:01.00]Hello world\n"
        "[00:05.00]Second line\n"
        "[00:05.40]Segunda linha\n"
        "[00:09.00]Third line\n"
    )
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": parcial,
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
        },
    )
    sidecar = tmp_path / "faixa.lrc"
    sidecar.write_text("[la:en+pt]\n" + BILINGUE, encoding="utf-8")

    alterou, _texto = rt._aplicar_derivados_da_letra(caminho, QobuzDLSettings())

    assert alterou is True
    assert _principal(caminho) == (BILINGUE.strip() + "\n[00:09.00]Third line")


def test_exporta_sidecar_com_pares_alinhados_da_letra_em_blocos(tmp_path):
    em_blocos = (
        "[00:01.00]Hello world\n[00:05.00]Second line\n"
        "[00:02.00]Olá mundo\n[00:06.00]Segunda linha\n"
    )
    caminho = _flac(
        tmp_path,
        {"LYRICS": em_blocos, "LYRICS_LANG": "en+pt", "LYRICS_BILINGUAL": "1"},
    )
    sidecar = os.path.splitext(caminho)[0] + ".lrc"

    alterou, _texto = conversao_lrc.converter_letra_existente(
        caminho, formato="lrc", local="arquivo"
    )

    assert alterou is True
    with open(sidecar, encoding="utf-8") as arquivo:
        linhas = conversao_lrc.linhas_lrc(arquivo.read())
    assert linhas == [
        (1000, "Hello world"),
        (1000, "Olá mundo"),
        (5000, "Second line"),
        (5000, "Segunda linha"),
    ]


def test_offset_aplica_ao_verso_e_as_marcas_word_sync(tmp_path):
    caminho = _flac(tmp_path, {"LYRICS_LANG": "en"})
    sidecar = tmp_path / "faixa.lrc"
    sidecar.write_text(
        "[offset:+500]\n[00:05.00]<00:05.00>Hello <00:05.50>world\n",
        encoding="utf-8",
    )
    settings = QobuzDLSettings(lyrics_word_sync=True)

    alterou, _texto = conversao_lrc.converter_letra_existente(
        caminho,
        formato="lrc",
        local="embutida",
        word_sync=settings.lyrics_word_sync,
    )

    assert alterou is True
    assert _principal(caminho) == "[00:04.50]<00:04.50>Hello <00:05.00>world"


def test_offset_alinha_campo_antes_de_gerar_ttml(tmp_path):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": "[offset:+500]\n[00:05.00]Hello world\n[00:09.00]Second line\n",
            "LYRICS-PT": "[00:05.00]Olá mundo\n[00:09.00]Segunda linha\n",
            "LYRICS_LANG": "en",
        },
    )

    alterou, _texto = rt._aplicar_derivados_da_letra(
        caminho,
        QobuzDLSettings(lyrics_format="ambos", lyrics_location="ambos"),
    )

    assert alterou is True
    audio = FLAC(caminho)
    assert audio["LYRICS_TTML"]
    ttml = audio["LYRICS_TTML"][0]
    assert 'begin="00:00:04.500"' in ttml
    assert "Olá mundo" in ttml
    assert "Segunda linha" in ttml


def test_traducao_desligada_nao_auto_seleciona_traducao_unica_do_ttml(tmp_path):
    caminho = _flac(tmp_path, {"LYRICS_LANG": "en"})
    sidecar = tmp_path / "faixa.ttml"
    sidecar.write_text(TTML_BILINGUE, encoding="utf-8")

    alterou, _texto = conversao_lrc.converter_letra_existente(
        caminho,
        formato="lrc",
        local="embutida",
        idioma_alvo="",
    )

    assert alterou is True
    assert _principal(caminho) == ("[00:01.000]Hello world\n[00:05.000]Second line")
    assert "Olá mundo" not in _principal(caminho)
    assert sidecar.read_text(encoding="utf-8") == TTML_BILINGUE


def test_offset_colapsado_nao_vira_bilingue_na_segunda_execucao(tmp_path):
    caminho = _flac(tmp_path, {"LYRICS_LANG": "en"})
    sidecar = tmp_path / "faixa.lrc"
    original = (
        "[la:en]\n[offset:+1500]\n"
        "[00:00.00]First verse\n"
        "[00:01.00]Second verse\n"
        "[00:05.00]Third verse\n"
    )
    sidecar.write_text(original, encoding="utf-8")
    settings = QobuzDLSettings(lyrics_location="ambos")

    primeira, _ = rt._aplicar_derivados_da_letra(caminho, settings)
    principal_apos_primeira = _principal(caminho)
    segunda, _ = rt._aplicar_derivados_da_letra(caminho, settings)

    assert primeira is True
    assert segunda is False
    # Sidecar preservado ou normalizado sem offset (núcleo novo
    # aplica o offset nos timestamps); nunca vira bilíngue.
    texto_sidecar = sidecar.read_text(encoding="utf-8")
    assert texto_sidecar == original or (
        "[offset:" not in texto_sidecar and "First verse" in texto_sidecar
    )
    assert principal_apos_primeira == (
        "[00:00.00]First verse\n[00:00.00]Second verse\n[00:03.50]Third verse"
    )
    audio = FLAC(caminho)
    assert audio["LYRICS_LANG"][0] == "en"
    assert audio["LYRICS_BILINGUAL"] == ["0"]


def test_offset_na_principal_permanece_monolingue_ao_repetir(tmp_path):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": (
                "[offset:+1500]\n"
                "[00:00.00]First verse\n"
                "[00:01.00]Second verse\n"
                "[00:05.00]Third verse\n"
            ),
            "LYRICS_LANG": "en",
        },
    )
    settings = QobuzDLSettings()

    primeira, _ = rt._aplicar_derivados_da_letra(caminho, settings)
    primeira_letra = _principal(caminho)
    segunda, _ = rt._aplicar_derivados_da_letra(caminho, settings)

    assert primeira is False
    assert segunda is False
    assert primeira_letra.startswith("[offset:+1500]")
    assert FLAC(caminho)["LYRICS_LANG"][0] == "en"
    assert FLAC(caminho).get("LYRICS_BILINGUAL", []) != ["1"]


def test_ttml_copiado_de_sidecar_preserva_idioma_proprio(tmp_path):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": "[00:01.00]Olá mundo\n[00:05.00]Segunda linha\n",
            "LYRICS_LANG": "pt",
        },
    )
    sidecar = tmp_path / "faixa.ttml"
    sidecar.write_text(TTML_BILINGUE, encoding="utf-8")

    alterou, _texto = rt._aplicar_derivados_da_letra(
        caminho,
        QobuzDLSettings(lyrics_format="ttml", lyrics_location="embutida"),
    )

    assert alterou is True
    ttml = FLAC(caminho)["LYRICS_TTML"][0]
    assert 'xml:lang="en"' in ttml
    assert 'xml:lang="pt-BR"' in ttml


def test_ttml_pt_pt_copiado_de_sidecar_nao_vira_pt_br(tmp_path):
    ttml_pt_pt = """<?xml version="1.0" encoding="UTF-8"?>
<tt xmlns="http://www.w3.org/ns/ttml" xml:lang="pt-PT">
<head></head><body><div><p begin="00:01.000" end="00:04.000">Olá mundo</p>
<p begin="00:05.000" end="00:08.000">Segunda linha</p></div></body></tt>
"""
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": "[00:01.00]Olá mundo\n[00:05.00]Segunda linha\n",
            "LYRICS_LANG": "pt",
        },
    )
    sidecar = tmp_path / "faixa.ttml"
    sidecar.write_text(ttml_pt_pt, encoding="utf-8")

    alterou, _texto = rt._aplicar_derivados_da_letra(
        caminho,
        QobuzDLSettings(lyrics_format="ttml", lyrics_location="embutida"),
    )

    assert alterou is True
    ttml = FLAC(caminho)["LYRICS_TTML"][0]
    assert 'xml:lang="pt-PT"' in ttml
    assert 'xml:lang="pt-BR"' not in ttml


def test_sidecar_bilingue_parcial_nao_descarta_traducao_embutida_completa(tmp_path):
    principal = "[00:01.00]First verse\n[00:05.00]Second verse\n[00:09.00]Third verse\n"
    campo = (
        "[00:01.40]Primeiro verso\n[00:05.40]Segundo verso\n[00:09.40]Terceiro verso\n"
    )
    esperado = (
        "[00:01.00]First verse\n[00:01.00]Primeiro verso\n"
        "[00:05.00]Second verse\n[00:05.00]Segundo verso\n"
        "[00:09.00]Third verse\n[00:09.00]Terceiro verso"
    )
    caminho = _flac(
        tmp_path,
        {"LYRICS": principal, "LYRICS-PT": campo, "LYRICS_LANG": "en"},
    )
    (tmp_path / "faixa.lrc").write_text(
        "[la:en+pt]\n[00:01.00]First verse\n[00:01.00]Primeiro verso\n",
        encoding="utf-8",
    )

    alterou, _ = conversao_lrc.converter_letra_existente(
        caminho, formato="lrc", local="embutida", idioma_alvo="pt"
    )

    assert alterou is True
    assert _principal(caminho) == esperado


def test_marcador_monolingue_embutido_nao_bloqueia_sidecar_bilingue(tmp_path):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": MONO,
            "LYRICS_LANG": "en",
            "LYRICS_BILINGUAL": "0",
        },
    )
    (tmp_path / "faixa.lrc").write_text(
        "[00:01.00]Hello world\n[00:01.00]Olá mundo\n"
        "[00:05.00]Second line\n[00:05.00]Segunda linha\n",
        encoding="utf-8",
    )

    alterou, _ = conversao_lrc.converter_letra_existente(
        caminho, formato="lrc", local="embutida", idioma_alvo="pt"
    )

    assert alterou is True
    assert _principal(caminho) == BILINGUE.strip()
    assert FLAC(caminho)["LYRICS_BILINGUAL"] == ["1"]


def test_sidecar_bilingue_marcado_normaliza_timestamps_no_destino_arquivo(tmp_path):
    caminho = _flac(tmp_path, {"LYRICS": MONO, "LYRICS_LANG": "en"})
    sidecar = tmp_path / "faixa.lrc"
    sidecar.write_text(
        "[la:en+pt]\n"
        "[00:01.00]Hello world\n[00:01.40]Olá mundo\n"
        "[00:05.00]Second line\n[00:05.40]Segunda linha\n",
        encoding="utf-8",
    )

    alterou, _ = conversao_lrc.converter_letra_existente(
        caminho, formato="lrc", local="arquivo", idioma_alvo="pt"
    )

    assert alterou is True
    assert sidecar.read_text(encoding="utf-8") == (
        "[la:en+pt]\n" + BILINGUE.strip() + "\n"
    )
    assert _principal(caminho).strip() == MONO.strip()


def test_idioma_iso639_2_do_uslt_vira_codigo_de_campo_pt(tmp_path):
    caminho = tmp_path / "faixa.mp3"
    audio = ID3()
    audio.add(USLT(encoding=3, lang="eng", desc="original", text=MONO))
    audio.add(USLT(encoding=3, lang="por", desc="traducao", text=CAMPO_PT))
    audio.save(caminho)

    dados = conversao_lrc.ler_letra_gravada(str(caminho))

    assert dados["campo_nome"] == "LYRICS-PT"
    alterou, _ = conversao_lrc.converter_letra_existente(
        str(caminho), formato="lrc", local="embutida", idioma_alvo="pt"
    )
    assert alterou is True
    assert "Olá mundo" in conversao_lrc.ler_letra_gravada(str(caminho))["principal"]


def test_offset_zero_no_sidecar_nao_bloqueia_pares_embutidos(tmp_path):
    caminho = _flac(tmp_path, {"LYRICS": BILINGUE})
    (tmp_path / "faixa.lrc").write_text(
        "[offset:0]\n" + MONO,
        encoding="utf-8",
    )

    alterou, _ = conversao_lrc.converter_letra_existente(
        caminho, formato="lrc", local="arquivo", idioma_alvo="pt"
    )

    assert alterou is True
    assert (tmp_path / "faixa.lrc").read_text(encoding="utf-8") == (
        BILINGUE.strip() + "\n"
    )


def test_traducao_desligada_preserva_ttml_ao_copiar_de_sidecar(tmp_path):
    caminho = _flac(tmp_path, {"LYRICS_LANG": "en"})
    (tmp_path / "faixa.ttml").write_text(TTML_BILINGUE, encoding="utf-8")

    alterou, _ = conversao_lrc.converter_letra_existente(
        caminho,
        formato="ttml",
        local="embutida",
        idioma_alvo="",
    )

    assert alterou is True
    ttml = FLAC(caminho)["LYRICS_TTML"][0]
    assert "<translations>" in ttml
    assert "Olá mundo" in ttml
    assert "Segunda linha" in ttml


def test_core_antigo_nao_impede_undo_da_conversao_local(tmp_path, monkeypatch):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": MONO,
            "LYRICS-PT": CAMPO_PT,
            "LYRICS_LANG": "en",
        },
    )
    diretorio_config = str(tmp_path / "config")
    journal = lyrics_journal.LyricsJournal.create(diretorio_config, str(tmp_path))
    chamadas_core = []

    def core_antigo(audio_path, *, formato=None, local=None):
        chamadas_core.append(audio_path)
        raise AssertionError("não deveria receber lyrics_word_sync")

    monkeypatch.setattr("ultra_core.letras.ttml.aplicar_derivados_letra", core_antigo)

    alterou, mensagem = rt._aplicar_derivados_da_letra(
        caminho,
        QobuzDLSettings(lyrics_word_sync=True),
        journal=journal,
    )

    assert alterou is True
    assert "derivados só pela conversão local" in mensagem
    assert chamadas_core == []
    assert journal.recorded > 0

    restauracao = lyrics_journal.undo(diretorio_config, run_id=journal.run_id)
    assert restauracao is not None
    assert _principal(caminho).strip() == MONO.strip()
