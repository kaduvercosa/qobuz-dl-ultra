"""Layout da tradução: juntas (padrão) x separadas (opt-in).

Juntas é o padrão de fato dos players: original e tradução
intercalados em ``LYRICS`` no mesmo timestamp, campo canônico, sem
``LYRICS-<LANG>`` duplicado -- nenhum player comum lê o campo.
Separadas é opt-in com aviso: ``LYRICS`` só original e
``LYRICS-<LANG>`` só tradução, invisível na maioria dos players
(no Neutron, só o original). Migração entre layouts só com
``--force``/entrega nova; sem force o existente fica e o upgrade
sincronizado/idioma-alvo já nasce no layout. ``--force`` em juntas
remove só a duplicata exatamente igual à tradução da principal,
preservando alternativa diferente, outro idioma, multivalor
restante e word-sync só no campo.
"""

import configparser
import os
from types import SimpleNamespace

import pytest
from mutagen.flac import FLAC
from mutagen.id3 import ID3, TXXX, USLT

from qobuz_dl import config_cmd
from qobuz_dl.config_padroes import CONFIG_PADROES, TABELA, preencher
from qobuz_dl.letras import conversao_lrc, retro_tagger
from qobuz_dl.settings import (
    QobuzDLSettings,
    normalizar_layout_traducao,
    resolver_lyrics_translation_layout,
)

from .test_metadata_tagging import _flac_minimo

pytestmark = pytest.mark.unit

ORIGINAL = "[00:01.00]Hello world\n[00:05.00]Second line\n"
TRADUCAO = "[00:01.00]Olá mundo\n[00:05.00]Segunda linha\n"
JUNTAS = (
    "[00:01.00]Hello world\n[00:01.00]Olá mundo\n"
    "[00:05.00]Second line\n[00:05.00]Segunda linha\n"
)
ALTERNATIVA = "[00:01.00]Olá, mundo!\n[00:05.00]Outra segunda linha\n"


def _flac(tmp_path, tags=None, nome="faixa.flac"):
    caminho = _flac_minimo(tmp_path / nome)
    audio = FLAC(caminho)
    audio["TITLE"] = ["Faixa"]
    for chave, valor in (tags or {}).items():
        audio[chave] = valor if isinstance(valor, list) else [valor]
    audio.save()
    return caminho


def _tags(caminho):
    audio = FLAC(caminho)
    return {chave.upper(): list(valores) for chave, valores in audio.items()}


def _converter(caminho, **kwargs):
    kwargs.setdefault("formato", "lrc")
    kwargs.setdefault("local", "embutida")
    return conversao_lrc.converter_letra_existente(caminho, **kwargs)


def _config(valores=None):
    cfg = configparser.ConfigParser(interpolation=None)
    cfg["qobuz"] = valores or {}
    return cfg


# ------------------------------------------------------------------ config
def test_padrao_juntas_e_compatibilidade():
    settings = QobuzDLSettings()
    assert settings.lyrics_translation_layout == "juntas"
    assert settings.lyrics_separate_translation is False
    assert CONFIG_PADROES["lyrics_translation_layout"] == "juntas"
    assert TABELA["lyrics_translation_layout"].opcoes == ("juntas", "separadas")
    # Compatibilidade do núcleo nos kwargs.
    assert (
        QobuzDLSettings(lyrics_separate_translation=True).lyrics_translation_layout
        == "separadas"
    )
    # Layout explícito vence a compatibilidade.
    assert (
        QobuzDLSettings(
            lyrics_translation_layout="juntas", lyrics_separate_translation=True
        ).lyrics_separate_translation
        is False
    )
    with pytest.raises(ValueError, match="juntas, separadas"):
        normalizar_layout_traducao("misturadas")


@pytest.mark.parametrize(
    "valores,argumentos,esperado",
    [
        ({}, {}, "juntas"),
        ({"lyrics_separate_translation": "true"}, {}, "separadas"),
        ({"lyrics_separate_translation": "false"}, {}, "juntas"),
        (
            {
                "lyrics_translation_layout": "juntas",
                "lyrics_separate_translation": "true",
            },
            {},
            "juntas",
        ),
        (
            {"lyrics_translation_layout": "separadas"},
            {"lyrics_translation_layout": "juntas"},
            "juntas",
        ),
    ],
)
def test_resolver_layout(valores, argumentos, esperado):
    assert (
        resolver_lyrics_translation_layout(
            SimpleNamespace(**argumentos), _config(valores), "qobuz"
        )
        == esperado
    )


def test_resolver_layout_invalido_erro_claro():
    with pytest.raises(ValueError, match="lyrics_translation_layout"):
        resolver_lyrics_translation_layout(
            SimpleNamespace(),
            _config({"lyrics_translation_layout": "lado-a-lado"}),
            "qobuz",
        )


def test_completar_acrescenta_juntas_sem_sobrescrever_compat():
    cfg = _config()
    acrescentadas = preencher(cfg["qobuz"])
    assert "lyrics_translation_layout" in acrescentadas
    assert cfg["qobuz"]["lyrics_translation_layout"] == "juntas"
    # Compat já gravada manda: completar não grava juntas por cima.
    cfg = _config({"lyrics_separate_translation": "true"})
    acrescentadas = preencher(cfg["qobuz"])
    assert "lyrics_translation_layout" not in acrescentadas
    assert "lyrics_translation_layout" not in cfg["qobuz"]


def test_config_set_lista_fechada_e_preferencias():
    assert config_cmd.OPCOES_COM_LISTA["lyrics_translation_layout"] == (
        "juntas",
        "separadas",
    )
    preferencia = next(
        item
        for item in config_cmd._PREFERENCIAS
        if item["chave"] == "lyrics_translation_layout"
    )
    rotulos = dict(preferencia["opcoes"])
    assert "Neutron" in rotulos["juntas"]
    assert "só o original" in rotulos["separadas"]


def test_flag_cli_layout():
    from qobuz_dl.cli.commands import qobuz_dl_args

    parser = qobuz_dl_args()
    args = parser.parse_args(
        ["lyrics", "--lyrics-translation-layout", "separadas", "/tmp"]
    )
    assert args.lyrics_translation_layout == "separadas"
    args = parser.parse_args(["dl", "--lyrics-translation-layout", "juntas", "x"])
    assert args.lyrics_translation_layout == "juntas"


def test_config_exemplo_avisa_separadas():
    caminho = os.path.join(
        os.path.dirname(__file__), "..", "..", "docs", "config.example.ini"
    )
    with open(caminho, encoding="utf-8") as arquivo:
        texto = arquivo.read()
    assert "lyrics_translation_layout = juntas" in texto
    assert "nenhum player comum" in texto


# ------------------------------------------------------------------ juntas
def test_juntas_upgrade_sem_campo_duplicado(tmp_path):
    caminho = _flac(
        tmp_path,
        {"LYRICS": ORIGINAL, "LYRICS-PT": TRADUCAO, "LYRICS_LANG": "en"},
    )
    alterou, _ = _converter(caminho)
    assert alterou is True
    tags = _tags(caminho)
    assert tags["LYRICS"] == [JUNTAS.strip()]
    # Campo pré-existente fica sem --force.
    assert tags["LYRICS-PT"] == [TRADUCAO]


def test_juntas_force_remove_so_duplicata_exata(tmp_path):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": JUNTAS,
            "LYRICS-PT": TRADUCAO,
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
        },
    )
    alterou, texto = _converter(caminho, forcar=True)
    assert alterou is True
    assert "duplicado exato removido" in texto
    tags = _tags(caminho)
    assert tags["LYRICS"] == [JUNTAS]
    assert "LYRICS-PT" not in tags
    # Idempotente.
    assert _converter(caminho, forcar=True)[0] is False


def test_juntas_force_preserva_alternativa_e_outro_idioma(tmp_path):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": JUNTAS,
            "LYRICS-PT": ALTERNATIVA,
            "LYRICS-ES": "[00:01.00]Hola mundo\n[00:05.00]Segunda línea\n",
            "LYRICS_LANG": "en+pt",
        },
    )
    _converter(caminho, forcar=True)
    tags = _tags(caminho)
    assert tags["LYRICS-PT"] == [ALTERNATIVA]
    assert "LYRICS-ES" in tags


def test_juntas_force_multivalor_remove_so_o_exato(tmp_path):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": JUNTAS,
            "LYRICS-PT": [TRADUCAO, ALTERNATIVA],
            "LYRICS_LANG": "en+pt",
        },
    )
    _converter(caminho, forcar=True)
    # Restante preservado (ponte local exata; núcleo novo pode
    # normalizar o \n final) e só ele.
    restantes = _tags(caminho)["LYRICS-PT"]
    assert [valor.strip() for valor in restantes] == [ALTERNATIVA.strip()]


def test_juntas_force_preserva_word_sync_so_no_campo(tmp_path):
    campo_word = (
        "[00:01.00]<00:01.00>Olá <00:01.50>mundo\n"
        "[00:05.00]<00:05.00>Segunda <00:05.50>linha\n"
    )
    caminho = _flac(
        tmp_path,
        {"LYRICS": JUNTAS, "LYRICS-PT": campo_word, "LYRICS_LANG": "en+pt"},
    )
    _converter(caminho, forcar=True)
    assert _tags(caminho)["LYRICS-PT"] == [campo_word]


def test_juntas_fora_da_matriz_preserva_campo(tmp_path):
    caminho = _flac(
        tmp_path,
        {"LYRICS": JUNTAS, "LYRICS-PT": TRADUCAO, "LYRICS_LANG": "en+pt"},
    )
    _converter(caminho, formato="lrc", local="arquivo", forcar=True)
    assert _tags(caminho)["LYRICS-PT"] == [TRADUCAO]


# ---------------------------------------------------------------- separadas
def test_separadas_sem_force_nao_migra_juntas_existente(tmp_path):
    caminho = _flac(
        tmp_path,
        {"LYRICS": JUNTAS, "LYRICS_LANG": "en+pt", "LYRICS_BILINGUAL": "1"},
    )
    _converter(caminho, layout="separadas")
    tags = _tags(caminho)
    assert tags["LYRICS"] == [JUNTAS]
    assert "LYRICS-PT" not in tags


def test_separadas_force_migra_sem_duplicar(tmp_path):
    caminho = _flac(
        tmp_path,
        {"LYRICS": JUNTAS, "LYRICS_LANG": "en+pt", "LYRICS_BILINGUAL": "1"},
    )
    alterou, _ = _converter(caminho, layout="separadas", forcar=True)
    assert alterou is True
    tags = _tags(caminho)
    assert tags["LYRICS"] == [ORIGINAL.strip()]
    assert tags["LYRICS-PT"] == [TRADUCAO.strip()]
    assert tags["LYRICS_LANG"] == ["en+pt"]
    # Idempotente.
    assert _converter(caminho, layout="separadas", forcar=True)[0] is False


def test_separadas_upgrade_nasce_separada_sem_force(tmp_path):
    # Principal monolíngue + campo: já está separada, não intercala.
    caminho = _flac(
        tmp_path,
        {"LYRICS": ORIGINAL, "LYRICS-PT": TRADUCAO, "LYRICS_LANG": "en"},
    )
    _converter(caminho, layout="separadas")
    tags = _tags(caminho)
    assert tags["LYRICS"] == [ORIGINAL]
    assert tags["LYRICS-PT"] == [TRADUCAO]
    assert tags["LYRICS_LANG"] == ["en+pt"]


def test_separadas_alternativa_bloqueia_migracao(tmp_path):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": JUNTAS,
            "LYRICS-PT": ALTERNATIVA,
            "LYRICS_LANG": "en+pt",
        },
    )
    _converter(caminho, layout="separadas", forcar=True)
    tags = _tags(caminho)
    assert tags["LYRICS"] == [JUNTAS]
    assert tags["LYRICS-PT"] == [ALTERNATIVA]


def test_migracao_ida_e_volta_com_force(tmp_path):
    caminho = _flac(
        tmp_path,
        {"LYRICS": JUNTAS, "LYRICS_LANG": "en+pt", "LYRICS_BILINGUAL": "1"},
    )
    _converter(caminho, layout="separadas", forcar=True)
    assert _tags(caminho)["LYRICS"] == [ORIGINAL.strip()]
    _converter(caminho, layout="juntas", forcar=True)
    tags = _tags(caminho)
    assert tags["LYRICS"] == [JUNTAS.strip()]
    assert "LYRICS-PT" not in tags


def test_separadas_sidecar_continua_juntas(tmp_path):
    caminho = _flac(
        tmp_path,
        {"LYRICS": JUNTAS, "LYRICS_LANG": "en+pt", "LYRICS_BILINGUAL": "1"},
    )
    _converter(caminho, formato="ambos", local="ambos", layout="separadas", forcar=True)
    tags = _tags(caminho)
    assert "Olá mundo" not in tags["LYRICS"][0]
    assert "Olá mundo" in tags["LYRICS-PT"][0]
    sidecar = open(os.path.splitext(caminho)[0] + ".lrc", encoding="utf-8").read()
    assert "Hello world" in sidecar and "Olá mundo" in sidecar
    assert os.path.isfile(os.path.splitext(caminho)[0] + ".ttml")


def test_separadas_so_arquivo_nao_cria_campo(tmp_path):
    caminho = _flac(
        tmp_path,
        {"LYRICS": JUNTAS, "LYRICS_LANG": "en+pt", "LYRICS_BILINGUAL": "1"},
    )
    _converter(caminho, formato="lrc", local="arquivo", layout="separadas", forcar=True)
    tags = _tags(caminho)
    assert tags["LYRICS"] == [JUNTAS]
    assert "LYRICS-PT" not in tags


# --------------------------------------------------------------------- MP3
def _mp3(tmp_path, principal, campo=None):
    caminho = str(tmp_path / "faixa.mp3")
    with open(caminho, "wb") as arquivo:
        arquivo.write(b"\xff\xfb\x90\x00" + b"\x00" * 417)
    audio = ID3()
    audio.add(USLT(encoding=3, lang="eng", desc="", text=principal))
    if campo:
        audio.add(TXXX(encoding=3, desc="LYRICS-PT", text=[campo]))
    audio.save(caminho)
    return caminho


def test_mp3_juntas_force_remove_txxx_exato_preserva_uslt(tmp_path):
    caminho = _mp3(tmp_path, JUNTAS, TRADUCAO)
    _converter(caminho, forcar=True)
    audio = ID3(caminho)
    assert audio.getall("TXXX:LYRICS-PT") == []
    uslt = audio.getall("USLT")
    assert len(uslt) == 1
    assert str(uslt[0].text) == JUNTAS


def test_mp3_separadas_force_campo_txxx(tmp_path):
    caminho = _mp3(tmp_path, JUNTAS)
    _converter(caminho, layout="separadas", forcar=True)
    audio = ID3(caminho)
    assert str(audio.getall("USLT")[0].text) == ORIGINAL.strip()
    campo = audio.getall("TXXX:LYRICS-PT")
    assert campo and campo[0].text == [TRADUCAO.strip()]


# ------------------------------------------------------------------ retro
def test_retro_derivados_layout_e_force(tmp_path):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": ORIGINAL,
            "LYRICS-PT": TRADUCAO,
            "LYRICS_LANG": "en",
            "LYRICS_SOURCE": "qobuz",
        },
    )
    # Juntas sem force: intercala, campo existente fica.
    settings = QobuzDLSettings()
    retro_tagger._aplicar_derivados_da_letra(caminho, settings)
    tags = _tags(caminho)
    assert "Olá mundo" in tags["LYRICS"][0]
    assert tags["LYRICS-PT"] == [TRADUCAO]
    # Juntas com force: duplicata exata sai.
    retro_tagger._aplicar_derivados_da_letra(caminho, settings, forcar=True)
    assert "LYRICS-PT" not in _tags(caminho)
    # Separadas com force: separa de novo, sem duplicar.
    separadas = QobuzDLSettings(lyrics_translation_layout="separadas")
    retro_tagger._aplicar_derivados_da_letra(caminho, separadas, forcar=True)
    tags = _tags(caminho)
    assert "Olá mundo" not in tags["LYRICS"][0]
    assert "Olá mundo" in tags["LYRICS-PT"][0]


# ------------------------------------------------------- achados do Devin
def test_separadas_ttml_parcial_nao_perde_verso(tmp_path):
    # Principal completa (3 versos) + TTML traduzido parcial (2):
    # separar não pode gravar original de 2 versos e perder o 3º.
    principal = ORIGINAL + "[00:09.00]Third line\n"
    ttml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" '
        'xml:lang="en"><head><metadata>'
        '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
        '<translations><translation xml:lang="pt-BR" type="subtitle">'
        '<text for="L1">Olá mundo</text><text for="L2">Segunda linha</text>'
        "</translation></translations></iTunesMetadata></metadata></head>"
        '<body><div><p begin="00:01.000" end="00:04.000" itunes:key="L1">'
        'Hello world</p><p begin="00:05.000" end="00:08.000" itunes:key="L2">'
        "Second line</p></div></body></tt>"
    )
    caminho = _flac(
        tmp_path,
        {"LYRICS": principal, "LYRICS_LANG": "en", "LYRICS_TTML": ttml},
    )
    _converter(caminho, layout="separadas")
    tags = _tags(caminho)
    assert "Third line" in tags["LYRICS"][0]


def test_juntas_force_campo_com_linha_plain_exclusiva_preserva(tmp_path):
    campo = TRADUCAO + "Verso ainda sem timestamp\n"
    caminho = _flac(
        tmp_path,
        {"LYRICS": JUNTAS, "LYRICS-PT": campo, "LYRICS_LANG": "en+pt"},
    )
    _converter(caminho, forcar=True)
    assert _tags(caminho)["LYRICS-PT"] == [campo]


def test_completar_nao_troca_separadas_da_compat(tmp_path):
    from qobuz_dl.config_padroes import faltando

    cfg = _config({"lyrics_separate_translation": "true"})
    assert "lyrics_translation_layout" not in faltando(cfg, "qobuz")
    assert (
        resolver_lyrics_translation_layout(SimpleNamespace(), cfg, "qobuz")
        == "separadas"
    )
    preencher(cfg["qobuz"])
    assert (
        resolver_lyrics_translation_layout(SimpleNamespace(), cfg, "qobuz")
        == "separadas"
    )


def test_destino_ttml_aceita_seis_e_oito_campos(tmp_path):
    from qobuz_dl.letras.lyrics_engine import LyricsEngine
    from qobuz_dl.settings import QobuzDLSettings as _Settings

    caminho = _flac(tmp_path, {"LYRICS_TTML": "<tt>anterior</tt>"})
    engine = LyricsEngine.__new__(LyricsEngine)
    engine.settings = _Settings(lyrics_format="ambos", lyrics_location="ambos")
    destinos = engine.settings.destinos_da_letra()
    for destino in (
        (caminho, True, True, False, True, destinos),
        (caminho, True, True, False, True, destinos, False, False),
        (caminho, True, True, False, True, destinos, True, True),
    ):
        textos = engine._ttml_destinos_textos(caminho, destino)
        assert textos.get("embutida") == "<tt>anterior</tt>"


def test_campo_plain_sincroniza_na_ocorrencia_certa(tmp_path):
    # Vários timestamps na mesma linha: a tradução da ocorrência
    # dos 7s não pode cair nos 9s (ordem de reprodução, não do
    # arquivo).
    principal = "[00:01.00][00:07.00]repeat\n[00:05.00]middle\n[00:09.00]repeat\n"
    ttml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" '
        'xml:lang="en"><head><metadata>'
        '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
        '<translations><translation xml:lang="pt-BR" type="subtitle">'
        '<text for="L1">meio</text><text for="L2">repete</text>'
        "</translation></translations></iTunesMetadata></metadata></head>"
        '<body><div><p begin="00:05.000" end="00:06.000" itunes:key="L1">'
        'middle</p><p begin="00:07.000" end="00:08.000" itunes:key="L2">'
        "repeat</p></div></body></tt>"
    )
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": principal,
            "LYRICS_LANG": "en",
            "LYRICS_TTML": ttml,
            "LYRICS-PT": "meio\nrepete\n",
        },
    )
    _converter(caminho, layout="separadas")
    campo = _tags(caminho)["LYRICS-PT"][0]
    assert "[00:07.00]repete" in campo
    assert "[00:09.00]repete" not in campo


def test_campo_plain_sequencia_vence_horario_exato(tmp_path):
    # Relógios diferentes: o 1º verso do TTML (1,50s) coincide com
    # o 2º do LRC, mas a sequência inteira casa pela ordem; a
    # tradução é da 1ª ocorrência (1,00s).
    principal = "[00:01.00]Repeat\n[00:01.50]Repeat\n"
    ttml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" '
        'xml:lang="en"><head><metadata>'
        '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
        '<translations><translation xml:lang="pt-BR" type="subtitle">'
        '<text for="L1">repete</text>'
        "</translation></translations></iTunesMetadata></metadata></head>"
        '<body><div><p begin="00:01.500" end="00:01.900" itunes:key="L1">'
        'Repeat</p><p begin="00:02.000" end="00:02.400" itunes:key="L2">'
        "Repeat</p></div></body></tt>"
    )
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": principal,
            "LYRICS_LANG": "en",
            "LYRICS_TTML": ttml,
            "LYRICS-PT": "repete\n",
        },
    )
    _converter(caminho, layout="separadas")
    campo = _tags(caminho)["LYRICS-PT"][0]
    assert "[00:01.00]repete" in campo


def test_separadas_alternativa_plain_bloqueia(tmp_path):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": JUNTAS,
            "LYRICS_LANG": "en+pt",
            "LYRICS-PT": "Alô, mundo!\nSegunda linha\n",
        },
    )
    _converter(caminho, layout="separadas", forcar=True)
    tags = _tags(caminho)
    assert tags["LYRICS-PT"] == ["Alô, mundo!\nSegunda linha\n"]
    assert "Olá mundo" in tags["LYRICS"][0]


def test_separadas_variante_de_escrita(tmp_path):
    juntas = "[00:01.00]Hello\n[00:01.00]你好\n"
    caminho = _flac(tmp_path, {"LYRICS": juntas, "LYRICS_LANG": "en+zh-hant"})
    _converter(caminho, layout="separadas", forcar=True, idioma_alvo="zh-hant")
    tags = _tags(caminho)
    assert "LYRICS-ZH-HANT" in tags
    assert "LYRICS-ZH" not in tags


def test_juntas_force_multivalor_remove_so_duplicata(tmp_path):
    from mutagen.flac import FLAC

    caminho = _flac(tmp_path, {"LYRICS": JUNTAS, "LYRICS_LANG": "en+pt"})
    audio = FLAC(caminho)
    audio["LYRICS-PT"] = [TRADUCAO, "[00:01.00]Tradução manual\n"]
    audio.save()
    _converter(caminho, forcar=True)
    assert _tags(caminho)["LYRICS-PT"][0].strip() == "[00:01.00]Tradução manual"


def test_marca_preserva_milissegundos():
    from qobuz_dl.letras.conversao_lrc import _marca

    assert _marca(1234) == "[00:01.234]"
    assert _marca(1230) == "[00:01.23]"


def test_completar_real_nao_troca_separadas_da_compat(tmp_path):
    from qobuz_dl.config_cmd import _completar

    for conteudo in (
        "[qobuz]\nlyrics_separate_translation = true\n",
        "[DEFAULT]\nlyrics_separate_translation = true\n[qobuz]\n",
    ):
        arquivo = tmp_path / "config.ini"
        arquivo.write_text(conteudo, encoding="utf-8")
        cfg = configparser.ConfigParser()
        cfg.read(arquivo, encoding="utf-8")
        assert _completar(str(arquivo), cfg, True) == 0
        assert "lyrics_translation_layout" not in arquivo.read_text(encoding="utf-8")


def test_juntas_force_outro_idioma_mesmo_verso_preserva(tmp_path):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": JUNTAS,
            "LYRICS_LANG": "en+pt",
            "LYRICS-PT": TRADUCAO,
            "LYRICS-ES": TRADUCAO,
        },
    )
    _converter(caminho, forcar=True)
    tags = _tags(caminho)
    assert "LYRICS-PT" not in tags
    assert tags["LYRICS-ES"] == [TRADUCAO]


def test_separadas_force_ttml_mesmo_idioma_nao_troca_traducao_lrc(tmp_path):
    # TTML com mesma quantidade de versos traduzidos não substitui a
    # tradução já intercalada na LRC ao migrar p/ separadas.
    ttml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" '
        'xml:lang="en"><head><metadata>'
        '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
        '<translations><translation xml:lang="pt-BR" type="subtitle">'
        '<text for="L1">Oi mundo</text><text for="L2">Tchau linha</text>'
        "</translation></translations></iTunesMetadata></metadata></head>"
        '<body><div><p begin="00:01.000" end="00:04.000" itunes:key="L1">'
        'Hello world</p><p begin="00:05.000" end="00:08.000" itunes:key="L2">'
        "Second line</p></div></body></tt>"
    )
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": JUNTAS,
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
            "LYRICS_TTML": ttml,
        },
    )
    _converter(caminho, layout="separadas", forcar=True)
    tags = _tags(caminho)
    assert tags["LYRICS-PT"] == [TRADUCAO.strip()]


def test_juntas_sem_force_nao_reune_separadas_marcada(tmp_path):
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": ORIGINAL,
            "LYRICS-PT": TRADUCAO,
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
        },
    )
    _converter(caminho, layout="juntas")
    tags = _tags(caminho)
    assert tags["LYRICS"] == [ORIGINAL]
    assert tags["LYRICS-PT"] == [TRADUCAO]


def test_separadas_force_flac_multivalor_preserva_alternativa(tmp_path):
    alternativa = "[00:01.00]Hello, world!\n[00:05.00]Second line corrected\n"
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": [JUNTAS, alternativa],
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
        },
    )
    _converter(caminho, layout="separadas", forcar=True)
    tags = _tags(caminho)
    assert alternativa in tags["LYRICS"]
    assert JUNTAS not in tags["LYRICS"]
    assert tags["LYRICS"][0] == ORIGINAL.strip()
    assert tags["LYRICS-PT"] == [TRADUCAO.strip()]


def test_mp3_juntas_force_comentarios_preservados_por_quadro(tmp_path):
    from mutagen.id3 import COMM

    caminho = _mp3(tmp_path, JUNTAS, TRADUCAO)
    audio = ID3(caminho)
    audio.add(
        COMM(encoding=3, lang="por", desc="", text=["letra: LRC, campo LYRICS-PT"])
    )
    audio.add(COMM(encoding=3, lang="por", desc="nota", text=["nota do ouvinte"]))
    audio.save(caminho)
    _converter(caminho, forcar=True)
    textos = [str(frame.text[0]) for frame in ID3(caminho).getall("COMM")]
    assert "nota do ouvinte" in textos
    assert all("LYRICS-PT" not in texto for texto in textos)


def test_mp3_juntas_force_uslt_duplicata_com_alternativa_txxx(tmp_path):
    caminho = str(tmp_path / "faixa.mp3")
    with open(caminho, "wb") as arquivo:
        arquivo.write(b"\xff\xfb\x90\x00" + b"\x00" * 417)
    audio = ID3()
    audio.add(USLT(encoding=3, lang="eng", desc="", text=JUNTAS))
    audio.add(USLT(encoding=3, lang="por", desc="traducao", text=TRADUCAO))
    audio.add(TXXX(encoding=3, desc="LYRICS-PT", text=[ALTERNATIVA]))
    audio.add(TXXX(encoding=3, desc="LYRICS_LANG", text=["en+pt"]))
    audio.save(caminho)
    _converter(caminho, forcar=True)
    audio = ID3(caminho)
    uslt = [str(frame.text) for frame in audio.getall("USLT")]
    assert uslt == [JUNTAS]
    campo = audio.getall("TXXX:LYRICS-PT")
    assert campo and campo[0].text == [ALTERNATIVA]


def test_mp3_campo_word_para_linha_preserva_alternativa_uslt(tmp_path):
    caminho = str(tmp_path / "faixa.mp3")
    with open(caminho, "wb") as arquivo:
        arquivo.write(b"\xff\xfb\x90\x00" + b"\x00" * 417)
    word = "[00:01.00]<00:01.00>Olá <00:01.50>mundo\n[00:05.00]Segunda linha\n"
    audio = ID3()
    audio.add(USLT(encoding=3, lang="eng", desc="", text=ORIGINAL))
    audio.add(USLT(encoding=3, lang="por", desc="automatica", text=word))
    manual_word = (
        "[00:01.00]<00:01.00>Olá, <00:01.50>mundo!\n[00:05.00]Outra segunda linha\n"
    )
    audio.add(USLT(encoding=3, lang="por", desc="manual", text=manual_word))
    audio.add(TXXX(encoding=3, desc="LYRICS_LANG", text=["en+pt"]))
    audio.save(caminho)
    _converter(caminho, layout="separadas")
    textos = [str(frame.text) for frame in ID3(caminho).getall("USLT")]
    assert manual_word in textos
    assert any("Olá mundo" in texto and "<" not in texto for texto in textos)


def test_separadas_sem_idioma_conflito_ttml_nao_migra(tmp_path):
    juntas_es = (
        "[00:01.00]Hello world\n[00:01.00]Hola mundo\n"
        "[00:05.00]Second line\n[00:05.00]Segunda línea\n"
    )
    ttml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" '
        'xml:lang="en"><head><metadata>'
        '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
        '<translations><translation xml:lang="pt-BR" type="subtitle">'
        '<text for="L1">Olá mundo</text><text for="L2">Segunda linha</text>'
        "</translation></translations></iTunesMetadata></metadata></head>"
        '<body><div><p begin="00:01.000" end="00:04.000" itunes:key="L1">'
        'Hello world</p><p begin="00:05.000" end="00:08.000" itunes:key="L2">'
        "Second line</p></div></body></tt>"
    )
    caminho = _flac(
        tmp_path,
        {"LYRICS": juntas_es, "LYRICS_BILINGUAL": "1", "LYRICS_TTML": ttml},
    )
    _converter(caminho, layout="separadas", forcar=True)
    tags = _tags(caminho)
    assert tags["LYRICS"] == [juntas_es]
    assert "LYRICS-PT" not in tags


def test_separadas_sem_idioma_ttml_parcial_que_confirma_migra(tmp_path):
    ttml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" '
        'xml:lang="en"><head><metadata>'
        '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
        '<translations><translation xml:lang="pt-BR" type="subtitle">'
        '<text for="L1">Olá mundo</text>'
        "</translation></translations></iTunesMetadata></metadata></head>"
        '<body><div><p begin="00:01.000" end="00:04.000" itunes:key="L1">'
        'Hello world</p><p begin="00:05.000" end="00:08.000" itunes:key="L2">'
        "Second line</p></div></body></tt>"
    )
    caminho = _flac(
        tmp_path,
        {"LYRICS": JUNTAS, "LYRICS_BILINGUAL": "1", "LYRICS_TTML": ttml},
    )
    _converter(caminho, layout="separadas", forcar=True)
    tags = _tags(caminho)
    assert tags["LYRICS"] == [ORIGINAL.strip()]
    assert tags["LYRICS-PT"] == [TRADUCAO.strip()]


def test_mp3_campo_plain_sincronizado_substitui_no_lugar(tmp_path):
    ttml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" '
        'xml:lang="en"><head><metadata>'
        '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
        '<translations><translation xml:lang="pt-BR" type="subtitle">'
        '<text for="L1">Olá mundo</text><text for="L2">Segunda linha</text>'
        "</translation></translations></iTunesMetadata></metadata></head>"
        '<body><div><p begin="00:01.000" end="00:04.000" itunes:key="L1">'
        'Hello world</p><p begin="00:05.000" end="00:08.000" itunes:key="L2">'
        "Second line</p></div></body></tt>"
    )
    caminho = str(tmp_path / "faixa.mp3")
    with open(caminho, "wb") as arquivo:
        arquivo.write(b"\xff\xfb\x90\x00" + b"\x00" * 417)
    audio = ID3()
    audio.add(USLT(encoding=3, lang="eng", desc="", text=ORIGINAL))
    audio.add(TXXX(encoding=3, desc="LYRICS-PT", text=["Olá mundo\nSegunda linha\n"]))
    audio.add(TXXX(encoding=3, desc="LYRICS_TTML", text=[ttml]))
    audio.add(TXXX(encoding=3, desc="LYRICS_LANG", text=["en+pt"]))
    audio.save(caminho)
    _converter(caminho, layout="separadas")
    campo = ID3(caminho).getall("TXXX:LYRICS-PT")
    assert campo and len(campo[0].text) == 1
    assert "[00:01.00]Olá mundo" in campo[0].text[0]


def test_mp3_separadas_zh_hant_uslt_generico_nao_satisfaz(tmp_path):
    juntas = "[00:01.00]Hello world\n[00:01.00]你好世界\n"
    caminho = str(tmp_path / "faixa.mp3")
    with open(caminho, "wb") as arquivo:
        arquivo.write(b"\xff\xfb\x90\x00" + b"\x00" * 417)
    audio = ID3()
    audio.add(USLT(encoding=3, lang="eng", desc="", text=juntas))
    audio.add(
        USLT(encoding=3, lang="zho", desc="traducao", text="[00:01.00]你好世界\n")
    )
    audio.add(TXXX(encoding=3, desc="LYRICS_LANG", text=["en+zh-hant"]))
    audio.add(TXXX(encoding=3, desc="LYRICS_BILINGUAL", text=["1"]))
    audio.save(caminho)
    _converter(caminho, layout="separadas", forcar=True, idioma_alvo="zh-hant")
    audio = ID3(caminho)
    campo = audio.getall("TXXX:LYRICS-ZH-HANT")
    assert campo and "你好世界" in campo[0].text[0]
    assert any(str(frame.lang) == "zho" for frame in audio.getall("USLT"))


def test_separadas_sem_idioma_ttml_texto_em_outro_verso_nao_migra(tmp_path):
    juntas = (
        "[00:01.00]Hello world\n[00:01.00]Nunca\n[00:05.00]Second line\n[00:05.00]OK\n"
    )
    ttml = (
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" '
        'xml:lang="en"><head><metadata>'
        '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
        '<translations><translation xml:lang="pt-BR" type="subtitle">'
        '<text for="L1">OK</text>'
        "</translation></translations>"
        "</iTunesMetadata></metadata></head>"
        '<body><div><p begin="00:01.000" end="00:04.000" itunes:key="L1">'
        'Hello world</p><p begin="00:05.000" end="00:08.000" itunes:key="L2">'
        "Second line</p></div></body></tt>"
    )
    caminho = _flac(tmp_path, {"LYRICS": juntas, "LYRICS_TTML": ttml})
    _converter(caminho, layout="separadas", forcar=True)
    tags = _tags(caminho)
    assert tags["LYRICS"] == [juntas]
    assert "LYRICS-PT" not in tags


def test_mp3_campo_plain_credito_preservado_ao_sincronizar(tmp_path):
    caminho = str(tmp_path / "faixa.mp3")
    with open(caminho, "wb") as arquivo:
        arquivo.write(b"\xff\xfb\x90\x00" + b"\x00" * 417)
    ttml = (
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" '
        'xml:lang="en"><head><metadata>'
        '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
        '<translations><translation xml:lang="pt-BR" type="subtitle">'
        '<text for="L1">Olá mundo</text><text for="L2">Segunda linha</text>'
        "</translation></translations>"
        "</iTunesMetadata></metadata></head>"
        '<body><div><p begin="00:01.000" end="00:04.000" itunes:key="L1">'
        'Hello world</p><p begin="00:05.000" end="00:08.000" itunes:key="L2">'
        "Second line</p></div></body></tt>"
    )
    audio = ID3()
    audio.add(USLT(encoding=3, lang="eng", desc="", text=ORIGINAL))
    audio.add(
        TXXX(
            encoding=3,
            desc="LYRICS-PT",
            text=["[by:Ana]\n[offset:+500]\nOlá mundo\nSegunda linha"],
        )
    )
    audio.add(TXXX(encoding=3, desc="LYRICS_TTML", text=[ttml]))
    audio.add(TXXX(encoding=3, desc="LYRICS_LANG", text=["en+pt"]))
    audio.save(caminho)

    _converter(caminho, layout="separadas")

    campo = ID3(caminho).getall("TXXX:LYRICS-PT")
    assert campo and len(campo[0].text) == 1
    assert "[by:Ana]" in campo[0].text[0]
    assert "[offset:" not in campo[0].text[0]
    assert "[00:01.00]Olá mundo" in campo[0].text[0]


def test_separadas_sem_idioma_ttml_so_segundo_verso_confirma(tmp_path):
    ttml = (
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" '
        'xml:lang="en"><head><metadata>'
        '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
        '<translations><translation xml:lang="pt-BR" type="subtitle">'
        '<text for="L2">Segunda linha</text>'
        "</translation></translations></iTunesMetadata></metadata></head>"
        '<body><div><p begin="00:01.000" end="00:04.000" itunes:key="L1">'
        'Hello world</p><p begin="00:05.000" end="00:08.000" itunes:key="L2">'
        "Second line</p></div></body></tt>"
    )
    caminho = _flac(
        tmp_path,
        {"LYRICS": JUNTAS, "LYRICS_BILINGUAL": "1", "LYRICS_TTML": ttml},
    )
    _converter(caminho, layout="separadas", forcar=True)
    tags = _tags(caminho)
    assert tags["LYRICS"] == [ORIGINAL.strip()]
    assert tags["LYRICS-PT"] == [TRADUCAO.strip()]


def test_separadas_flac_alternativa_remove_unsynced_coberto(tmp_path):
    alternativa = "[00:01.00]Hello, world!\n[00:05.00]Second line corrected\n"
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": [JUNTAS, alternativa],
            "UNSYNCEDLYRICS": "Hello world\nSecond line\n",
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
        },
    )
    _converter(caminho, layout="separadas", forcar=True)
    tags = _tags(caminho)
    assert alternativa in tags["LYRICS"]
    assert "UNSYNCEDLYRICS" not in tags


def test_separadas_flac_alternativa_preserva_unsynced_nao_coberto(tmp_path):
    alternativa = "[00:01.00]Hello, world!\n[00:05.00]Second line corrected\n"
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": [JUNTAS, alternativa],
            "UNSYNCEDLYRICS": "Hello world\nVerso exclusivo\n",
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
        },
    )
    _converter(caminho, layout="separadas", forcar=True)
    assert "UNSYNCEDLYRICS" in _tags(caminho)


def test_separadas_sem_idioma_refrao_final_divergente_nao_migra(tmp_path):
    juntas = (
        "[00:01.00]Start\n[00:01.00]Inicio\n"
        "[00:05.00]The End\n[00:05.00]Final\n"
        "[00:09.00]The End\n[00:09.00]Se acabó\n"
    )
    ttml = (
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" '
        'xml:lang="en"><head><metadata>'
        '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
        '<translations><translation xml:lang="pt-BR" type="subtitle">'
        '<text for="L3">Final</text>'
        "</translation></translations>"
        "</iTunesMetadata></metadata></head>"
        '<body><div><p begin="00:01.000" end="00:04.000" itunes:key="L1">'
        'Start</p><p begin="00:05.000" end="00:08.000" itunes:key="L2">'
        'The End</p><p begin="00:09.000" end="00:12.000" itunes:key="L3">'
        "The End</p></div></body></tt>"
    )
    caminho = _flac(tmp_path, {"LYRICS": juntas, "LYRICS_TTML": ttml})
    _converter(caminho, layout="separadas", forcar=True)
    tags = _tags(caminho)
    assert tags["LYRICS"] == [juntas]
    assert "LYRICS-PT" not in tags


def test_separadas_flac_multivalor_credito_unsynced_preservado(tmp_path):
    alternativa = "[00:01.00]Hello, world!\n[00:05.00]Second line corrected\n"
    caminho = _flac(
        tmp_path,
        {
            "LYRICS": [JUNTAS, alternativa],
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
            "UNSYNCEDLYRICS": "[by:Ana]\nHello world\nSecond line",
        },
    )
    _converter(caminho, layout="separadas", forcar=True)
    tags = _tags(caminho)
    assert alternativa in tags["LYRICS"]
    assert "[by:Ana]" in tags["LYRICS"][0]
    assert "UNSYNCEDLYRICS" not in tags


def test_separadas_sem_idioma_refrao_repetido_nao_trava(tmp_path):
    import time

    juntas = "".join(
        f"[00:{indice:02d}.00]Echo\n[00:{indice:02d}.00]Eco\n"
        for indice in range(1, 31)
    )
    versos_ttml = "".join(
        f'<p begin="00:{indice:02d}.000" end="00:{indice:02d}.500" '
        f'itunes:key="L{indice}">Echo</p>'
        for indice in range(1, 31)
    )
    traducoes = "".join(f'<text for="L{indice}">Eco</text>' for indice in range(1, 31))
    ttml = (
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" '
        'xml:lang="en"><head><metadata>'
        '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
        '<translations><translation xml:lang="pt-BR" type="subtitle">'
        f"{traducoes}</translation></translations>"
        "</iTunesMetadata></metadata></head>"
        f"<body><div>{versos_ttml}</div></body></tt>"
    )
    caminho = _flac(
        tmp_path,
        {"LYRICS": juntas, "LYRICS_BILINGUAL": "1", "LYRICS_TTML": ttml},
    )
    inicio = time.monotonic()
    _converter(caminho, layout="separadas", forcar=True)
    assert time.monotonic() - inicio < 5
    tags = _tags(caminho)
    assert "Eco" not in tags["LYRICS"][0]
    assert tags["LYRICS-PT"][0].count("Eco") == 30
