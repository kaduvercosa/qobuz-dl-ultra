"""Prioridade PT das letras: padrão pt-BR, hierarquia e reserva.

Hierarquia: PT humana > PT automática opt-in > EN humana (reserva)
> outra tradução > monolíngue. Existente ``es+en`` sobe p/ PT sem
--force; --force renova sem rebaixar; o ``tags`` só sinaliza.
"""

import configparser
from types import SimpleNamespace

import pytest

from qobuz_dl import assistente
from qobuz_dl.letras import lyrics_engine as le
from qobuz_dl.letras import retro_tagger as rt
from qobuz_dl.tags import retro_tags

pytestmark = pytest.mark.unit


def _motor(auto=False, alvo="pt-BR"):
    motor = object.__new__(le.LyricsEngine)
    motor.settings = SimpleNamespace(
        lyrics_translation_lang=alvo, lyrics_auto_translation=auto
    )
    return motor


def _candidata(language, kind="", bilingual=True, source="Musixmatch"):
    return SimpleNamespace(
        text="[00:01.00] verso",
        language=language,
        translation_kind=kind,
        bilingual=bilingual,
        synchronized=True,
        source=source,
        estruturada=None,
    )


def _com_atual(idioma, fn):
    token = le._CASCATA.set({"idioma_atual": idioma, "reserva": None})
    try:
        return fn()
    finally:
        le._CASCATA.reset(token)


# ------------------------------------------------------------- assistente
def test_assistente_nao_sobrescreve_explicita():
    config = configparser.ConfigParser(interpolation=None)
    config["qobuz"] = {"lyrics_translation_lang": "es"}
    estado = assistente._Estado(config=config, config_file="config.ini")
    estado.idioma_conta = "pt"
    assistente._aplicar_respostas(estado)
    assert estado.get("lyrics_translation_lang") == "es"
    assert estado.get("account_language") == "pt"


def test_assistente_sem_explicita_usa_conta_pt_br():
    config = configparser.ConfigParser(interpolation=None)
    config["qobuz"] = {}
    estado = assistente._Estado(config=config, config_file="config.ini")
    estado.idioma_conta = "pt"
    assistente._aplicar_respostas(estado)
    assert estado.get("lyrics_translation_lang") == "pt-BR"


# ------------------------------------------------------------- hierarquia
def test_penalidades_da_hierarquia():
    motor = _motor(auto=True)
    assert motor._penalidade_candidata(_candidata("es+pt", "humana")) == 0
    assert motor._penalidade_candidata(_candidata("es+pt", "automatica")) == 1
    assert motor._penalidade_candidata(_candidata("es+en", "humana")) == 2
    assert motor._penalidade_candidata(_candidata("es+fr", "humana")) == 3
    mono = _candidata("es", "", bilingual=False)
    assert motor._penalidade_candidata(mono, assumido=False) == 4
    # Original já em PT não precisa de tradução.
    pt = _candidata("pt", "", bilingual=False)
    assert motor._penalidade_candidata(pt, assumido=False) == 0


def test_pt_automatica_sem_opt_in_fica_abaixo_de_en_humana():
    motor = _motor(auto=False)
    assert motor._penalidade_candidata(_candidata("es+pt", "automatica")) == 3
    assert motor._penalidade_candidata(_candidata("es+en", "humana")) == 2


def test_es_en_sobe_para_pt_sem_force():
    motor = _motor(auto=True)
    # Existente es+en humana rank 3: PT humana de rank pior vence.
    venceu = _com_atual(
        "es+en",
        lambda: motor._candidata_melhor(
            _candidata("es+pt", "humana", source="LRCLIB"),
            "_provider_lrclib",
            3,
            "humana",
        ),
    )
    assert venceu
    # PT automática opt-in também sobe sobre EN humana.
    venceu = _com_atual(
        "es+en",
        lambda: motor._candidata_melhor(
            _candidata("es+pt", "automatica"), "_provider_musixmatch", 3, "humana"
        ),
    )
    assert venceu
    # Sem opt-in, PT automática não vence EN humana.
    motor_sem = _motor(auto=False)
    venceu = _com_atual(
        "es+en",
        lambda: motor_sem._candidata_melhor(
            _candidata("es+pt", "automatica"), "_provider_musixmatch", 3, "humana"
        ),
    )
    assert not venceu


def test_force_nao_rebaixa_pt_humana():
    motor = _motor(auto=True)
    for candidata in (
        _candidata("es+en", "humana"),
        _candidata("es+pt", "automatica"),
        _candidata("es", "", bilingual=False),
    ):
        venceu = _com_atual(
            "es+pt",
            lambda c=candidata: motor._candidata_melhor(
                c, "_provider_musixmatch", 1, "humana", forcar=True
            ),
        )
        assert not venceu
    # Igual na hierarquia: --force renova por rank igual/melhor.
    venceu = _com_atual(
        "es+pt",
        lambda: motor._candidata_melhor(
            _candidata("es+pt", "humana"),
            "_provider_musixmatch",
            3,
            "humana",
            forcar=True,
        ),
    )
    assert venceu


def test_provedor_vale_para_subir_es_en():
    motor = _motor(auto=False)
    vale = _com_atual(
        "es+en",
        lambda: motor._provedor_pode_melhorar("_provider_musixmatch", 1, "humana"),
    )
    assert vale


# ------------------------------------------------------------- cascata
def test_cascata_en_humana_e_reserva_e_pt_entrega():
    motor = _motor(auto=True)
    estado = {"idioma_atual": "", "reserva": None}
    token = le._CASCATA.set(estado)
    try:
        en = _candidata("es+en", "humana")
        assert (
            motor._acao_da_candidata(en, "_provider_musixmatch", True, False)
            == "reserva"
        )
        pt_auto = _candidata("es+pt", "automatica")
        # PT automática opt-in substitui a reserva EN humana.
        assert (
            motor._acao_da_candidata(pt_auto, "_provider_binilyrics", True, True)
            == "entregar"
        )
        estado["reserva"] = pt_auto
        # EN humana não substitui PT automática opt-in.
        assert (
            motor._acao_da_candidata(en, "_provider_musixmatch", True, True) == "seguir"
        )
        pt = _candidata("es+pt", "humana")
        assert (
            motor._acao_da_candidata(pt, "_provider_binilyrics", True, True)
            == "entregar"
        )
    finally:
        le._CASCATA.reset(token)


# ------------------------------------------------------------- retroativo
def test_penalidade_hierarquia_retroativo():
    assert rt._penalidade_hierarquia("es+en", "humana", True, "pt-BR", True) == 2
    assert rt._penalidade_hierarquia("es+pt", "automatica", True, "pt-BR", True) == 1
    assert rt._penalidade_hierarquia("es+pt", "automatica", True, "pt-BR", False) == 3
    assert rt._penalidade_hierarquia("pt", "", False, "pt-BR", False) == 0
    assert rt._penalidade_hierarquia("es", "", False, "pt-BR", False) == 4


# ------------------------------------------------------------- tags sinaliza
def test_tags_sinaliza_letra_fora_do_alvo():
    settings = SimpleNamespace(lyrics_translation_lang="pt-BR", fetch_translation=True)
    sinal = retro_tags._sinal_letra_fora_do_alvo(
        {"LYRICS": ["[00:01.00] verso"], "LYRICS_LANG": ["es+en"]}, settings
    )
    assert sinal is not None
    assert "es+en" in sinal.valor and "lyrics" in sinal.valor
    # Alvo presente, sem letra ou tradução desligada: sem sinal.
    assert (
        retro_tags._sinal_letra_fora_do_alvo(
            {"LYRICS": ["x"], "LYRICS_LANG": ["es+pt"]}, settings
        )
        is None
    )
    assert (
        retro_tags._sinal_letra_fora_do_alvo({"LYRICS_LANG": ["es+en"]}, settings)
        is None
    )
    settings.fetch_translation = False
    assert (
        retro_tags._sinal_letra_fora_do_alvo(
            {"LYRICS": ["x"], "LYRICS_LANG": ["es+en"]}, settings
        )
        is None
    )
