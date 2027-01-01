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
        # PT automática opt-in substitui a reserva EN humana e a
        # cascata continua (PT humana seguinte ainda pode vencer).
        assert (
            motor._acao_da_candidata(pt_auto, "_provider_binilyrics", True, True)
            == "reserva"
        )
        assert estado["reserva"] is pt_auto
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


# ------------------------------------------------- cascata real (devin)
_ES = "[00:01.00]hola mundo\n[00:05.00]segunda linea\n"
_EN = "[00:01.00]hello world\n[00:05.00]second line\n"
_PT = "[00:01.00]ola mundo\n[00:05.00]segunda linha\n"


def _bil(a, b):
    return (
        "\n".join(
            linha
            for par in zip(a.strip().split("\n"), b.strip().split("\n"))
            for linha in par
        )
        + "\n"
    )


def _motor_real(provedores, *, formato="lrc", local="embutida", auto=False):
    from unittest.mock import MagicMock

    from qobuz_dl.configuracao.settings import QobuzDLSettings

    motor = le.LyricsEngine(
        session=MagicMock(),
        settings=QobuzDLSettings(
            lyrics_translation_lang="pt-BR",
            lyrics_auto_translation=auto,
            lyrics_format=formato,
            lyrics_location=local,
        ),
    )
    motor._inject_metadata = MagicMock(return_value=True)
    motor._save_lrc_file = MagicMock(return_value=True)
    motor._inject_instrumental_pauses = lambda texto: texto
    motor.PROVIDERS = tuple(provedores)
    for nome, candidata in provedores.items():
        setattr(motor, nome, lambda query, c=candidata: c)
    return motor


def _cand_real(texto, fonte, idioma, tipo=""):
    return le.LyricsCandidate(
        texto,
        fonte,
        True,
        language=idioma,
        bilingual="+" in idioma,
        translation_kind=tipo,
    )


def test_reserva_en_do_qobuz_nao_bloqueia_pt_humana_do_binilyrics():
    # A chave de entrega do núcleo era (tipo, rank): EN humana do
    # Qobuz (rank 1) de reserva bloqueava a PT humana (rank 3).
    motor = _motor_real(
        {
            "_provider_qobuz": _cand_real(_bil(_ES, _EN), "Qobuz", "es+en", "humana"),
            "_provider_binilyrics": _cand_real(
                _bil(_ES, _PT), "BiniLyrics", "es+pt", "humana"
            ),
        }
    )
    resultado = motor.fetch_and_inject("/m/a.flac", "Art", "Tit", "Alb")
    assert resultado["success"] is True
    assert resultado["source"] == "BiniLyrics"
    assert resultado["language"] == "es+pt"


def test_pt_automatica_de_reserva_nao_para_a_cascata():
    # PT automática que supera a monolíngue de reserva vira a nova
    # reserva e a fonte seguinte (PT humana) ainda é consultada.
    consultados = []
    motor = _motor_real(
        {
            "_provider_qobuz": _cand_real(_ES, "Qobuz", "es"),
            "_provider_binilyrics": _cand_real(
                _bil(_ES, _PT), "BiniLyrics", "es+pt", "automatica"
            ),
            "_provider_musixmatch": _cand_real(
                _bil(_ES, _PT), "Musixmatch", "es+pt", "humana"
            ),
        }
    )
    original = motor._provider_musixmatch
    motor._provider_musixmatch = lambda query: (
        consultados.append(1),
        original(query),
    )[1]
    resultado = motor.fetch_and_inject("/m/a.flac", "Art", "Tit", "Alb")
    assert consultados == [1]
    assert resultado["source"] == "Musixmatch"
    assert resultado["translation_kind"] == "humana"


# ------------------------------------------- retroativo por destino
def _flac_com_letra(tmp_path, *, lang="es+en", fonte="BiniLyrics", texto=None):
    from mutagen.flac import FLAC

    from .test_metadata_tagging import _flac_minimo

    caminho = _flac_minimo(tmp_path / "faixa.flac")
    audio = FLAC(caminho)
    audio["TITLE"] = ["Faixa"]
    audio["ARTIST"] = ["Artista"]
    audio["QOBUZTRACKID"] = ["100"]
    audio["LYRICS"] = [texto or _bil(_ES, _EN)]
    audio["LYRICS_LANG"] = [lang]
    audio["LYRICS_BILINGUAL"] = ["1"]
    audio["LYRICS_SOURCE"] = [fonte]
    audio.save()
    return caminho


def _engine_falsa(candidata):
    """Motor dublê que grava a candidata nos dois destinos."""

    class _Engine:
        def __init__(self, genius_token=None, settings=None):
            pass

        def fetch_and_inject(self, current_language="", **kwargs):
            from mutagen.flac import FLAC

            caminho = kwargs["file_path"]
            audio = FLAC(caminho)
            audio["LYRICS"] = [candidata["texto"]]
            audio["LYRICS_LANG"] = [candidata["language"]]
            audio["LYRICS_BILINGUAL"] = ["1" if "+" in candidata["language"] else "0"]
            audio["LYRICS_SOURCE"] = [candidata["source"]]
            audio.save()
            with open(
                caminho.rsplit(".", 1)[0] + ".lrc", "w", encoding="utf-8"
            ) as arquivo:
                arquivo.write(
                    f"[by:{candidata['source']}]\n[la:{candidata['language']}]\n"
                    + candidata["texto"]
                )
            return {
                "success": True,
                "source": candidata["source"],
                "language": candidata["language"],
                "bilingual": "+" in candidata["language"],
                "synchronized": True,
                "translation_kind": candidata["translation_kind"],
            }

        def close(self):
            pass

    return _Engine


async def _rodar_retro(tmp_path, monkeypatch, candidata, *, force=True, orig=True):
    async def buscar_letra(cli, tid, language=None):
        if language or not orig:
            return None
        return {
            "original": {
                "lang": "es",
                "lines": [
                    {"start": 1.0, "text": "hola mundo"},
                    {"start": 5.0, "text": "segunda linea"},
                ],
            }
        }

    monkeypatch.setattr(rt, "fetch_qobuz_lyrics_raw", buscar_letra)
    monkeypatch.setattr(rt, "LyricsEngine", _engine_falsa(candidata))
    monkeypatch.setattr(rt.ui, "emit", lambda texto="", end="\n": None)
    settings = SimpleNamespace(
        lyrics_translation_lang="pt-BR",
        lyrics_format="lrc",
        lyrics_location="ambos",
        embed_lyrics=True,
        lrc_files=True,
        lyrics_auto_translation=True,
        lyrics_word_sync=False,
        only_synced_lyrics=True,
        lyrics_providers=(),
    )
    await rt.process_retroactive_lyrics_async(
        str(tmp_path), None, settings=settings, force=force
    )


async def test_force_melhora_de_idioma_passa_mesmo_de_rank_pior(tmp_path, monkeypatch):
    # Gravada es+en humana do Qobuz (rank 1); Qobuz só tem o
    # original e o BiniLyrics (rank 3) tem PT humana: sem --force
    # sobe, com --force o teto de rank revertia a mesma melhora.
    from mutagen.flac import FLAC

    caminho = _flac_com_letra(tmp_path, fonte="Qobuz")
    await _rodar_retro(
        tmp_path,
        monkeypatch,
        {
            "texto": _bil(_ES, _PT),
            "source": "BiniLyrics",
            "language": "es+pt",
            "translation_kind": "humana",
        },
    )
    assert FLAC(caminho)["LYRICS_LANG"][0] == "es+pt"


async def test_lrc_pt_humana_nao_e_sobrescrito_por_pt_automatica(tmp_path, monkeypatch):
    # Embutida es+en (BiniLyrics) e .lrc es+pt humano (Qobuz):
    # PT automática melhora a embutida, mas o .lrc fica intacto.
    from mutagen.flac import FLAC

    caminho = _flac_com_letra(tmp_path)
    lrc = tmp_path / "faixa.lrc"
    conteudo_lrc = "[by:Qobuz]\n[la:es+pt]\n" + _bil(_ES, _PT)
    lrc.write_text(conteudo_lrc, encoding="utf-8")
    await _rodar_retro(
        tmp_path,
        monkeypatch,
        {
            "texto": _bil(_ES, _PT),
            "source": "Qobuz",
            "language": "es+pt",
            "translation_kind": "automatica",
        },
    )
    assert FLAC(caminho)["LYRICS_LANG"][0] == "es+pt"
    assert lrc.read_text(encoding="utf-8") == conteudo_lrc


def test_reserva_ttml_valida_nao_e_descartada_por_offset():
    # Saída com TTML: LRC com [offset:] (sem estruturada derivável)
    # não substitui a reserva EN humana que gera TTML.
    motor = _motor(auto=True)
    motor.settings.lyrics_format = "ttml"
    reserva = _cand_real(_bil(_ES, _EN), "Qobuz", "es+en", "humana")
    com_offset = _cand_real("[offset:200]\n" + _ES, "Unison", "es", "")
    com_offset.bilingual = False
    estado = {"idioma_atual": "", "reserva": reserva}
    token = le._CASCATA.set(estado)
    try:
        assert (
            motor._acao_da_candidata(com_offset, "_provider_unison", True, True)
            == "seguir"
        )
        assert estado["reserva"] is reserva
        # Ambos: disputa o LRC e a reserva fica p/ completar o TTML.
        motor.settings.lyrics_format = "ambos"
        assert (
            motor._acao_da_candidata(com_offset, "_provider_unison", True, True)
            == "reserva"
        )
        assert estado["reserva_ttml"] is reserva
        estado["reserva"] = reserva
        # Sem TTML na saída, a automática presumida substitui.
        motor.settings.lyrics_format = "lrc"
        assert (
            motor._acao_da_candidata(com_offset, "_provider_unison", True, True)
            == "reserva"
        )
    finally:
        le._CASCATA.reset(token)


def test_inspetor_ttml_automatica_e_fonte(tmp_path):
    caminho = _flac_com_letra(tmp_path)
    (tmp_path / "faixa.ttml").write_text(
        "<!-- ultra-core:fonte=BiniLyrics -->\n"
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" '
        'xml:lang="es"><head><metadata>'
        '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
        "<translations>"
        '<translation type="subtitle" automaticallyCreated="true" '
        'xml:lang="pt-BR"><text for="L1">ola mundo</text></translation>'
        "</translations></iTunesMetadata></metadata></head>"
        '<body><div><p begin="00:01.000" end="00:04.000" '
        'itunes:key="L1">hola mundo</p></div></body></tt>\n',
        encoding="utf-8",
    )
    destino = rt.inspect_existing_lyrics(str(caminho))["destinos_letra"]["ttml"]
    assert destino["translation_kind"] == "automatica"
    assert destino["source"] == "BiniLyrics"
    assert destino["language"] == "es+pt-br"


async def test_bilingue_plano_embutido_nao_perde_traducao(tmp_path, monkeypatch):
    # Embutida bilíngue sem tempos + .lrc PT sincronizado: candidata
    # monolíngue sincronizada não apaga a tradução embutida.
    from mutagen.flac import FLAC

    plano = "hola mundo\nola mundo\nsegunda linea\nsegunda linha\n"
    caminho = _flac_com_letra(tmp_path, lang="es+pt", texto=plano)
    lrc = tmp_path / "faixa.lrc"
    conteudo_lrc = "[by:Qobuz]\n[la:pt]\n" + _PT
    lrc.write_text(conteudo_lrc, encoding="utf-8")
    await _rodar_retro(
        tmp_path,
        monkeypatch,
        {
            "texto": _ES,
            "source": "Qobuz",
            "language": "es",
            "translation_kind": "",
        },
        orig=False,
    )
    assert FLAC(caminho)["LYRICS"][0] == plano
    assert lrc.read_text(encoding="utf-8") == conteudo_lrc


async def test_tag_de_idioma_errada_nao_bloqueia_traducao(tmp_path, monkeypatch):
    # Embutida sincronizada em espanhol marcada pt: o idioma
    # detectado manda e a PT humana do BiniLyrics entra.
    from mutagen.flac import FLAC

    linhas = [
        "Yo no se lo que hacer sin ti aqui conmigo",
        "Mi corazon late fuerte cuando te veo llegar",
        "Y yo se que el amor de mi vida eres tu",
        "No voy a dejar que te vayas sin decir adios",
    ]
    texto_es = (
        "\n".join(f"[00:{i * 4:02d}.00]{linha}" for i, linha in enumerate(linhas))
        + "\n"
    )
    caminho = _flac_com_letra(tmp_path, lang="pt", fonte="Qobuz", texto=texto_es)
    audio = FLAC(caminho)
    audio["LYRICS_BILINGUAL"] = ["0"]
    audio.save()
    await _rodar_retro(
        tmp_path,
        monkeypatch,
        {
            "texto": _bil(_ES, _PT),
            "source": "BiniLyrics",
            "language": "es+pt",
            "translation_kind": "humana",
        },
    )
    assert FLAC(caminho)["LYRICS_LANG"][0] == "es+pt"


def test_ambos_lrc_pt_automatica_e_ttml_en_humana(tmp_path):
    # Formato ambos: candidata PT automática com [offset:] não gera
    # TTML, mas vence no LRC; a reserva EN humana completa o TTML.
    from mutagen.flac import FLAC

    caminho = _flac_com_letra(tmp_path, lang="es", fonte="Qobuz", texto=_ES)
    audio = FLAC(caminho)
    audio["LYRICS_BILINGUAL"] = ["0"]
    audio.save()
    motor = _motor_real(
        {
            "_provider_qobuz": _cand_real(_bil(_ES, _EN), "Qobuz", "es+en", "humana"),
            "_provider_unison": _cand_real(
                "[offset:200]\n" + _bil(_ES, _PT),
                "Unison",
                "es+pt",
                "automatica",
            ),
        },
        formato="ambos",
        local="ambos",
        auto=True,
    )
    motor._inject_metadata = le.LyricsEngine._inject_metadata.__get__(motor)
    motor._save_lrc_file = le.LyricsEngine._save_lrc_file.__get__(motor)
    resultado = motor.fetch_and_inject(
        str(caminho),
        "Artista",
        "Faixa",
        "Album",
        lyrics_format="ambos",
        lyrics_location="ambos",
    )
    assert resultado["success"] is True
    lrc = (tmp_path / "faixa.lrc").read_text(encoding="utf-8")
    ttml = (tmp_path / "faixa.ttml").read_text(encoding="utf-8")
    assert "ola mundo" in lrc
    assert "hello world" in ttml
    assert FLAC(caminho)["LYRICS_LANG"][0] == "es+pt"
    # Resultado continua o do LRC (retroativo não desfaz a melhora).
    assert resultado["language"] == "es+pt"


def test_ambos_ttml_pt_humana_existente_nao_e_sobrescrito(tmp_path):
    # LRC embutido es+en + TTML embutido es+pt humano do Qobuz:
    # candidata PT automática com offset melhora o LRC, mas a
    # reserva EN não sobrescreve o TTML PT já gravado.
    from mutagen.flac import FLAC

    caminho = _flac_com_letra(
        tmp_path, lang="es+en", fonte="BiniLyrics", texto=_bil(_ES, _EN)
    )
    ttml_pt = (
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" '
        'xml:lang="es"><head><metadata>'
        '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
        "<translations>"
        '<translation type="subtitle" xml:lang="pt-BR">'
        '<text for="L1">ola mundo</text></translation>'
        "</translations></iTunesMetadata></metadata></head>"
        '<body><div><p begin="00:01.000" end="00:04.000" '
        'itunes:key="L1">hola mundo</p></div></body></tt>'
    )
    audio = FLAC(caminho)
    audio["LYRICS_TTML"] = [ttml_pt]
    audio.save()
    motor = _motor_real(
        {
            "_provider_qobuz": _cand_real(_bil(_ES, _EN), "Qobuz", "es+en", "humana"),
            "_provider_unison": _cand_real(
                "[offset:200]\n" + _bil(_ES, _PT),
                "Unison",
                "es+pt",
                "automatica",
            ),
        },
        formato="ambos",
        local="embutida",
        auto=True,
    )
    motor._inject_metadata = le.LyricsEngine._inject_metadata.__get__(motor)
    motor._save_lrc_file = le.LyricsEngine._save_lrc_file.__get__(motor)
    resultado = motor.fetch_and_inject(
        str(caminho),
        "Artista",
        "Faixa",
        "Album",
        lyrics_format="ambos",
        lyrics_location="embutida",
        better_than=4,
        current_translation_kind="humana",
        current_language="es+en",
        forcar=True,
    )
    assert resultado["success"] is True
    assert FLAC(caminho)["LYRICS_LANG"][0] == "es+pt"
    ttml_final = FLAC(caminho)["LYRICS_TTML"][0]
    assert "ola mundo" in ttml_final and "hello" not in ttml_final


def _motor_ambos(tmp_path, local):
    caminho = _flac_com_letra(tmp_path, lang="es", fonte="Qobuz", texto=_ES)
    from mutagen.flac import FLAC

    audio = FLAC(caminho)
    audio["LYRICS_BILINGUAL"] = ["0"]
    audio.save()
    motor = _motor_real(
        {
            "_provider_qobuz": _cand_real(_bil(_ES, _EN), "Qobuz", "es+en", "humana"),
            "_provider_unison": _cand_real(
                "[offset:200]\n" + _bil(_ES, _PT),
                "Unison",
                "es+pt",
                "automatica",
            ),
        },
        formato="ambos",
        local=local,
        auto=True,
    )
    motor._inject_metadata = le.LyricsEngine._inject_metadata.__get__(motor)
    motor._save_lrc_file = le.LyricsEngine._save_lrc_file.__get__(motor)
    return caminho, motor


def test_ambos_so_arquivo_grava_lrc_pt_e_ttml_en(tmp_path):
    # _deliver do núcleo lê embedded/saved_external/success do
    # resultado: sem inicializar, gravava o .ttml e lançava KeyError.
    caminho, motor = _motor_ambos(tmp_path, "arquivo")
    resultado = motor.fetch_and_inject(
        str(caminho),
        "Artista",
        "Faixa",
        "Album",
        lyrics_format="ambos",
        lyrics_location="arquivo",
    )
    assert resultado["success"] is True
    assert resultado["language"] == "es+pt"
    assert "ola mundo" in (tmp_path / "faixa.lrc").read_text(encoding="utf-8")
    assert "hello world" in (tmp_path / "faixa.ttml").read_text(encoding="utf-8")


def test_ambos_embutido_protegido_arquivo_melhora(tmp_path):
    # TTML embutido PT humano preservado; .ttml monolíngue recebe a
    # reserva EN (proteção é por destino, não cancela o outro).
    from mutagen.flac import FLAC

    caminho, motor = _motor_ambos(tmp_path, "ambos")
    ttml_pt = (
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" '
        'xml:lang="es"><head><metadata>'
        '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
        "<translations>"
        '<translation type="subtitle" xml:lang="pt-BR">'
        '<text for="L1">ola mundo</text></translation>'
        "</translations></iTunesMetadata></metadata></head>"
        '<body><div><p begin="00:01.000" end="00:04.000" '
        'itunes:key="L1">hola mundo</p></div></body></tt>'
    )
    audio = FLAC(caminho)
    audio["LYRICS"] = [_bil(_ES, _EN)]
    audio["LYRICS_LANG"] = ["es+en"]
    audio["LYRICS_BILINGUAL"] = ["1"]
    audio["LYRICS_SOURCE"] = ["BiniLyrics"]
    audio["LYRICS_TTML"] = [ttml_pt]
    audio.save()
    (tmp_path / "faixa.ttml").write_text(
        '<tt xmlns="http://www.w3.org/ns/ttml" xml:lang="es">'
        '<body><div><p begin="00:01.000" end="00:04.000">'
        "hola mundo</p></div></body></tt>",
        encoding="utf-8",
    )
    resultado = motor.fetch_and_inject(
        str(caminho),
        "Artista",
        "Faixa",
        "Album",
        lyrics_format="ambos",
        lyrics_location="ambos",
        better_than=4,
        current_translation_kind="humana",
        current_language="es+en",
        forcar=True,
    )
    assert resultado["success"] is True
    ttml_embutido = FLAC(caminho)["LYRICS_TTML"][0]
    assert "ola mundo" in ttml_embutido and "hello" not in ttml_embutido
    assert "hello world" in (tmp_path / "faixa.ttml").read_text(encoding="utf-8")


def test_ambos_ttml_multilingue_pt_segunda_preservado(tmp_path):
    # .ttml com alemão primeiro e PT humana depois: a reserva EN
    # não substitui o arquivo (vale a melhor tradução).
    from mutagen.flac import FLAC

    caminho, motor = _motor_ambos(tmp_path, "ambos")
    ttml_pt = (
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" '
        'xml:lang="es"><head><metadata>'
        '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
        "<translations>"
        '<translation type="subtitle" xml:lang="pt-BR">'
        '<text for="L1">ola mundo</text></translation>'
        "</translations></iTunesMetadata></metadata></head>"
        '<body><div><p begin="00:01.000" end="00:04.000" '
        'itunes:key="L1">hola mundo</p></div></body></tt>'
    )
    audio = FLAC(caminho)
    audio["LYRICS"] = [_bil(_ES, _EN)]
    audio["LYRICS_LANG"] = ["es+en"]
    audio["LYRICS_BILINGUAL"] = ["1"]
    audio["LYRICS_SOURCE"] = ["BiniLyrics"]
    audio["LYRICS_TTML"] = [ttml_pt]
    audio.save()
    ttml_arquivo = (
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" '
        'xml:lang="es"><head><metadata>'
        '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
        "<translations>"
        '<translation type="subtitle" xml:lang="de">'
        '<text for="L1">hallo welt</text></translation>'
        '<translation type="subtitle" xml:lang="pt-BR">'
        '<text for="L1">ola mundo</text></translation>'
        "</translations></iTunesMetadata></metadata></head>"
        '<body><div><p begin="00:01.000" end="00:04.000" '
        'itunes:key="L1">hola mundo</p></div></body></tt>'
    )
    (tmp_path / "faixa.ttml").write_text(ttml_arquivo, encoding="utf-8")
    from qobuz_dl.letras import retro_tagger

    estado = retro_tagger.inspect_existing_lyrics(str(caminho))
    assert estado["destinos_letra"]["ttml"]["language"] == "es+pt-br"
    resultado = motor.fetch_and_inject(
        str(caminho),
        "Artista",
        "Faixa",
        "Album",
        lyrics_format="ambos",
        lyrics_location="ambos",
        better_than=4,
        current_translation_kind="humana",
        current_language="es+en",
        forcar=True,
    )
    assert resultado["success"] is True
    arquivo_final = (tmp_path / "faixa.ttml").read_text(encoding="utf-8")
    assert "ola mundo" in arquivo_final and "hello" not in arquivo_final


def _ttml_multi(traducoes):
    partes = "".join(
        f'<translation type="subtitle" xml:lang="{idioma}"'
        + (' automaticallyCreated="true"' if auto else "")
        + ">"
        f'<text for="L1">{texto}</text></translation>'
        for idioma, texto, auto in traducoes
    )
    return (
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" '
        'xml:lang="es"><head><metadata>'
        '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
        f"<translations>{partes}</translations>"
        "</iTunesMetadata></metadata></head>"
        '<body><div><p begin="00:01.000" end="00:04.000" '
        'itunes:key="L1">hola mundo</p></div></body></tt>'
    )


def test_inspecao_ttml_multilingue_respeita_alvo_e_opt_in(tmp_path):
    caminho = _flac_com_letra(tmp_path, lang="es", fonte="Qobuz", texto=_ES)
    (tmp_path / "faixa.ttml").write_text(
        _ttml_multi([("de", "hallo welt", False), ("pt-BR", "ola mundo", False)]),
        encoding="utf-8",
    )
    estado = rt.inspect_existing_lyrics(str(caminho), "de", True)
    assert estado["destinos_letra"]["ttml"]["language"] == "es+de"
    # PT automática sem opt-in não esconde EN humana.
    (tmp_path / "faixa.ttml").write_text(
        _ttml_multi([("pt-BR", "ola mundo", True), ("en", "hello world", False)]),
        encoding="utf-8",
    )
    estado = rt.inspect_existing_lyrics(str(caminho), "pt-BR", False)
    destino = estado["destinos_letra"]["ttml"]
    assert destino["language"] == "es+en"
    assert destino["translation_kind"] == "humana"


def test_inspecao_so_ttml_embutido_automatico_tipo(tmp_path):
    # Só TTML embutido, de humana + pt automática, sem marca no
    # COMMENT: tipo global/head é automática, não humana.
    from mutagen.flac import FLAC

    caminho = _flac_com_letra(tmp_path, lang="es", fonte="Qobuz", texto=_ES)
    audio = FLAC(caminho)
    for chave in ("LYRICS", "LYRICS_LANG", "LYRICS_BILINGUAL"):
        if chave in audio:
            del audio[chave]
    audio["LYRICS_TTML"] = [
        _ttml_multi([("de", "hallo welt", False), ("pt-BR", "ola mundo", True)])
    ]
    audio.save()
    estado = rt.inspect_existing_lyrics(str(caminho), "pt-BR", True)
    assert estado["language"] == "es+pt-br"
    assert estado["translation_kind"] == "automatica"
    assert estado["destinos_letra"]["head"]["translation_kind"] == ("automatica")


async def test_ttml_automatica_no_alvo_busca_humana_sem_force(tmp_path, monkeypatch):
    # Só .ttml es + pt humana + de automática, alvo de com opt-in:
    # sem --force não encerra como completa; busca a de humana.
    from mutagen.flac import FLAC

    caminho = _flac_com_letra(tmp_path, lang="es", fonte="Qobuz", texto=_ES)
    audio = FLAC(caminho)
    for chave in ("LYRICS", "LYRICS_LANG", "LYRICS_BILINGUAL", "LYRICS_SOURCE"):
        if chave in audio:
            del audio[chave]
    audio.save()
    (tmp_path / "faixa.ttml").write_text(
        _ttml_multi([("pt-BR", "ola mundo", False), ("de", "hallo welt", True)]),
        encoding="utf-8",
    )

    async def buscar_letra(cli, tid, language=None):
        return {
            "original": {
                "lang": "es",
                "lines": [{"start": 1.0, "text": "hola mundo"}],
            }
        }

    monkeypatch.setattr(rt, "fetch_qobuz_lyrics_raw", buscar_letra)
    monkeypatch.setattr(
        rt,
        "LyricsEngine",
        _engine_falsa(
            {
                "texto": _bil(_ES, "[00:01.00]hallo welt"),
                "source": "Qobuz",
                "language": "es+de",
                "translation_kind": "humana",
            }
        ),
    )
    monkeypatch.setattr(rt.ui, "emit", lambda texto="", end="\n": None)
    settings = SimpleNamespace(
        lyrics_translation_lang="de",
        lyrics_format="ttml",
        lyrics_location="arquivo",
        embed_lyrics=False,
        lrc_files=False,
        lyrics_auto_translation=True,
        lyrics_word_sync=False,
        only_synced_lyrics=True,
        lyrics_providers=(),
    )
    await rt.process_retroactive_lyrics_async(
        str(tmp_path), None, settings=settings, force=False
    )
    assert FLAC(caminho)["LYRICS_LANG"][0] == "es+de"


def test_ttml_multilingue_preserva_humana_extra(tmp_path):
    # TTML embutido es + pt automática + de humana; candidata pt
    # humana substitui, mas a de humana continua no documento.
    from mutagen.flac import FLAC

    caminho = _flac_com_letra(tmp_path, lang="es+pt", fonte="Qobuz", texto=_ES)
    audio = FLAC(caminho)
    audio["LYRICS_TTML"] = [
        _ttml_multi([("pt-BR", "ola mundo", True), ("de", "hallo welt", False)])
    ]
    audio.save()
    motor = _motor_real(
        {"_provider_qobuz": _cand_real(_bil(_ES, _PT), "Qobuz", "es+pt", "humana")},
        formato="ttml",
        local="embutida",
        auto=True,
    )
    motor._inject_metadata = le.LyricsEngine._inject_metadata.__get__(motor)
    motor._save_lrc_file = le.LyricsEngine._save_lrc_file.__get__(motor)
    resultado = motor.fetch_and_inject(
        str(caminho),
        "Artista",
        "Faixa",
        "Album",
        lyrics_format="ttml",
        lyrics_location="embutida",
        better_than=4,
        current_translation_kind="automatica",
        current_language="es+pt",
    )
    assert resultado["success"] is True
    ttml_final = FLAC(caminho)["LYRICS_TTML"][0]
    assert "ola mundo" in ttml_final
    assert "hallo welt" in ttml_final
    assert 'xml:lang="de"' in ttml_final


def test_mescla_ttml_remapeia_verso_inserido():
    # Verso novo no início desloca L1/L2: a tradução de segue o
    # verso "adios" (agora L3), não a chave antiga L2.
    antes = (
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" '
        'xml:lang="es"><head><metadata>'
        '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
        "<translations>"
        '<translation type="subtitle" xml:lang="de">'
        '<text for="L2">auf wiedersehen</text></translation>'
        "</translations></iTunesMetadata></metadata></head>"
        "<body><div>"
        '<p begin="00:01.000" end="00:02.000" itunes:key="L1">hola</p>'
        '<p begin="00:03.000" end="00:04.000" itunes:key="L2">adios</p>'
        "</div></body></tt>"
    )
    depois = (
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" '
        'xml:lang="es"><head><metadata>'
        '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
        "<translations>"
        '<translation type="subtitle" xml:lang="pt-BR">'
        '<text for="L2">ola</text><text for="L3">adeus</text></translation>'
        "</translations></iTunesMetadata></metadata></head>"
        "<body><div>"
        '<p begin="00:00.500" end="00:01.000" itunes:key="L1">la la</p>'
        '<p begin="00:01.000" end="00:02.000" itunes:key="L2">hola</p>'
        '<p begin="00:03.000" end="00:04.000" itunes:key="L3">adios</p>'
        "</div></body></tt>"
    )
    mesclado = le._mesclar_ttml_textos(antes, depois)
    assert mesclado is not None
    assert 'for="L3">auf wiedersehen' in mesclado


def test_mescla_ttml_anotacao_inline_e_deslocamento():
    # Mesmo verso com romanização inline num documento e tempos
    # deslocados 0,28s: a tradução de extra é preservada.
    antes = (
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" '
        'xmlns:ttm="http://www.w3.org/ns/ttml#metadata" xml:lang="es">'
        "<head><metadata>"
        '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
        "<translations>"
        '<translation type="subtitle" xml:lang="de">'
        '<text for="L1">hallo</text><text for="L2">auf wiedersehen</text>'
        "</translation></translations></iTunesMetadata></metadata></head>"
        "<body><div>"
        '<p begin="00:01.000" end="00:02.000" itunes:key="L1">hola'
        '<span ttm:role="x-roman" xml:lang="es-Latn">ola</span></p>'
        '<p begin="00:04.000" end="00:05.000" itunes:key="L2">adios</p>'
        "</div></body></tt>"
    )
    depois = (
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" '
        'xml:lang="es"><head><metadata>'
        '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
        "<translations>"
        '<translation type="subtitle" xml:lang="pt-BR">'
        '<text for="L1">ola</text><text for="L2">adeus</text></translation>'
        "</translations></iTunesMetadata></metadata></head>"
        "<body><div>"
        '<p begin="00:01.280" end="00:02.280" itunes:key="L1">hola</p>'
        '<p begin="00:04.280" end="00:05.280" itunes:key="L2">adios</p>'
        "</div></body></tt>"
    )
    mesclado = le._mesclar_ttml_textos(antes, depois)
    assert mesclado is not None
    assert "auf wiedersehen" in mesclado and "hallo" in mesclado


def test_mescla_ttml_repeticao_inserida_mantem_ocorrencia():
    # Novo "oh" inserido a 4,5s (e variante a 6s): a tradução de
    # do "oh" original (4,0s, L1) continua em L1.
    def documento(versos, traducao_de):
        ps = "".join(
            f'<p begin="00:{segundos:05.2f}" end="00:{segundos + 1:05.2f}" '
            f'itunes:key="L{indice}">{texto}</p>'
            for indice, (segundos, texto) in enumerate(versos, 1)
        )
        return (
            '<tt xmlns="http://www.w3.org/ns/ttml" '
            'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" '
            'xml:lang="es"><head><metadata>'
            '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
            "<translations>" + traducao_de + "</translations>"
            "</iTunesMetadata></metadata></head>"
            f"<body><div>{ps}</div></body></tt>"
        )

    antes = documento(
        [(4.0, "oh"), (8.0, "adios")],
        '<translation type="subtitle" xml:lang="de">'
        '<text for="L1">oh de</text></translation>',
    )
    for inserido in (4.5, 6.0):
        depois = documento(
            [(4.0, "oh"), (inserido, "oh"), (8.0, "adios")],
            '<translation type="subtitle" xml:lang="pt-BR">'
            '<text for="L1">oh pt</text></translation>',
        )
        mesclado = le._mesclar_ttml_textos(antes, depois)
        assert mesclado is not None
        assert 'for="L1">oh de' in mesclado
