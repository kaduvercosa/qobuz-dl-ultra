"""Código de idioma do USLT (ISO 639-2 minúsculo; xxx = desconhecido)."""

import pytest

from qobuz_dl.idiomas import uslt_lang

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "language, esperado",
    [
        ("en", "eng"),
        ("EN", "eng"),
        ("pt", "por"),
        ("pt-BR", "por"),
        ("pt_br", "por"),
        ("de", "deu"),
        ("zh-Hans", "zho"),
        ("ja", "jpn"),
        ("por", "por"),  # já é ISO 639-2
        ("jpn", "jpn"),
    ],
)
def test_idioma_unico_vira_iso_639_2(language, esperado):
    assert uslt_lang(language) == esperado


@pytest.mark.parametrize(
    "language", [None, "", "unknown", "und", "unk", "zxx", "??", "e"]
)
def test_desconhecido_vira_xxx(language):
    assert uslt_lang(language) == "xxx"


@pytest.mark.parametrize("language", ["ja+pt-br", "en+pt", "es+pt"])
def test_bilingue_vira_xxx(language):
    assert uslt_lang(language, bilingual=True) == "xxx"
    assert uslt_lang(language) == "xxx"  # o "+" já indica dois idiomas


def test_bilingue_com_idioma_simples_tambem_e_xxx():
    assert uslt_lang("en", bilingual=True) == "xxx"
