"""``lyrics_format`` x ``lyrics_location`` no qobuz (desenho aprovado).

Matriz formato (lrc|ttml|ambos) x local (embutida|arquivo|ambos),
padrão lrc+embutida, migração do legado (``lyrics_ttml=true``,
``lyrics``/``save_lrc``/``embed_lyrics``/``no_lrc_files``), flags,
erro claro em valor inválido, derivados retroativos sem rede e
sem apagar existente, journal/organize com ``.ttml``, inspect,
doctor e config. A letra principal LRC segue intercalada com
original e tradução no mesmo timestamp (contrato do núcleo).
"""

import configparser
import os
from types import SimpleNamespace

import pytest
from mutagen.flac import FLAC

from qobuz_dl import assistente, config_cmd, doctor, inspect_data, lyrics_journal
from qobuz_dl.config_padroes import preencher
from qobuz_dl.downloads.downloader import _build_letras_report
from qobuz_dl.letras import retro_tagger
from qobuz_dl.settings import QobuzDLSettings, resolver_formato_local_letra

from .test_metadata_tagging import _flac_minimo

pytestmark = pytest.mark.unit

LRC_BILINGUE = (
    "[00:01.00]Hello world\n"
    "[00:01.00]Olá mundo\n"
    "[00:05.00]Second line\n"
    "[00:05.00]Segunda linha\n"
)


def _config(valores=None):
    cfg = configparser.ConfigParser(interpolation=None)
    cfg["qobuz"] = valores or {}
    return cfg


def _resolver(valores=None, argumentos=None):
    return resolver_formato_local_letra(
        SimpleNamespace(**(argumentos or {})), _config(valores), "qobuz"
    )


# ------------------------------------------------------------------ matriz
@pytest.mark.parametrize(
    "formato,local,lrc_emb,lrc_arq,ttml_emb,ttml_arq",
    [
        ("lrc", "embutida", True, False, False, False),
        ("lrc", "arquivo", False, True, False, False),
        ("lrc", "ambos", True, True, False, False),
        ("ttml", "embutida", False, False, True, False),
        ("ttml", "arquivo", False, False, False, True),
        ("ttml", "ambos", False, False, True, True),
        ("ambos", "embutida", True, False, True, False),
        ("ambos", "arquivo", False, True, False, True),
        ("ambos", "ambos", True, True, True, True),
    ],
)
def test_matriz_completa(formato, local, lrc_emb, lrc_arq, ttml_emb, ttml_arq):
    s = QobuzDLSettings(lyrics_format=formato, lyrics_location=local)
    destinos = s.destinos_da_letra()
    assert destinos.lrc_embutida is lrc_emb
    assert destinos.lrc_arquivo is lrc_arq
    assert destinos.ttml_embutida is ttml_emb
    assert destinos.ttml_arquivo is ttml_arq
    # Derivados legados coerentes com a matriz.
    assert s.embed_lyrics is (local in ("embutida", "ambos"))
    assert s.lrc_files is (local in ("arquivo", "ambos"))
    assert s.lyrics_destino_nenhum is False


def test_padrao_lrc_embutida_e_texto_destino():
    s = QobuzDLSettings()
    assert (s.lyrics_format, s.lyrics_location) == ("lrc", "embutida")
    assert s.texto_destino_letra() == "LRC embutida"
    ambos = QobuzDLSettings(lyrics_format="ambos", lyrics_location="ambos")
    assert ambos.texto_destino_letra() == (
        "LRC embutida + TTML embutido (LYRICS_TTML) + arquivo .lrc + arquivo .ttml"
    )


def test_kwargs_legados_derivam_local():
    assert QobuzDLSettings(lrc_files=True, embed_lyrics=True).lyrics_location == "ambos"
    assert (
        QobuzDLSettings(lrc_files=False, embed_lyrics=True).lyrics_location
        == "embutida"
    )
    assert (
        QobuzDLSettings(lrc_files=True, embed_lyrics=False).lyrics_location == "arquivo"
    )
    nenhum = QobuzDLSettings(lrc_files=False, embed_lyrics=False)
    assert nenhum.lyrics_destino_nenhum is True
    assert nenhum.lrc_files is False and nenhum.embed_lyrics is False
    assert "nada" in nenhum.texto_destino_letra()


def test_lyrics_ttml_legado_sobe_padrao_sem_sobrescrever_escolha():
    legado = QobuzDLSettings(lyrics_ttml=True)
    assert (legado.lyrics_format, legado.lyrics_location) == ("ambos", "ambos")
    explicito = QobuzDLSettings(
        lyrics_ttml=True, lyrics_format="ttml", lyrics_location="arquivo"
    )
    assert (explicito.lyrics_format, explicito.lyrics_location) == ("ttml", "arquivo")
    padrao_explicito = QobuzDLSettings(
        lyrics_ttml=True, lyrics_format="lrc", lyrics_location="embutida"
    )
    assert (padrao_explicito.lyrics_format, padrao_explicito.lyrics_location) == (
        "lrc",
        "embutida",
    )


def test_valor_invalido_settings_erro_claro():
    with pytest.raises(ValueError, match="lyrics_format inválido.*lrc, ttml, ambos"):
        QobuzDLSettings(lyrics_format="srt")
    with pytest.raises(ValueError, match="lyrics_location inválido.*embutida"):
        QobuzDLSettings(lyrics_location="nuvem")


# --------------------------------------------------------------- resolvedor
def test_resolver_padrao_e_config_novo():
    assert _resolver() == ("lrc", "embutida", False, False)
    assert _resolver({"lyrics_format": "ttml", "lyrics_location": "arquivo"}) == (
        "ttml",
        "arquivo",
        False,
        False,
    )


def test_resolver_migra_lyrics_ttml_true():
    assert _resolver({"lyrics_ttml": "true"}) == ("ambos", "ambos", True, False)
    # Eixo informado manda; o outro sobe p/ ambos.
    assert _resolver({"lyrics_ttml": "true", "lyrics_format": "lrc"}) == (
        "lrc",
        "ambos",
        True,
        False,
    )


@pytest.mark.parametrize(
    "valores,local,nenhum",
    [
        ({"lyrics": "true", "save_lrc": "true"}, "ambos", False),
        ({"lyrics": "true", "save_lrc": "false"}, "embutida", False),
        ({"lyrics": "false", "save_lrc": "true"}, "arquivo", False),
        ({"lyrics": "false", "save_lrc": "false"}, "embutida", True),
        ({"embed_lyrics": "true", "no_lrc_files": "false"}, "ambos", False),
        ({"embed_lyrics": "false", "no_lrc_files": "true"}, "embutida", True),
        ({"fetch_lyrics": "true", "embed_lyrics": "false"}, "arquivo", False),
    ],
)
def test_resolver_migra_legado(valores, local, nenhum):
    formato, local_resolvido, _legado, nenhum_resolvido = _resolver(valores)
    assert formato == "lrc"
    assert local_resolvido == local
    assert nenhum_resolvido is nenhum


def test_resolver_cli_vence_config_e_flags_legadas_removem_destino():
    valores = {"lyrics_format": "lrc", "lyrics_location": "ambos"}
    assert _resolver(valores, {"lyrics_format": "ttml"})[0] == "ttml"
    assert _resolver(valores, {"lrc_files": False})[1] == "embutida"
    assert _resolver(valores, {"no_embed_lyrics": True})[1] == "arquivo"
    nenhum = _resolver(valores, {"lrc_files": False, "no_embed_lyrics": True})
    assert nenhum[3] is True


def test_resolver_invalido_no_config_erro_claro():
    from ultra_core.configuracao import ErroConfig

    with pytest.raises(ErroConfig, match="lyrics_format.*lrc, ttml, ambos"):
        _resolver({"lyrics_format": "srt"})
    with pytest.raises(ErroConfig, match="lyrics_location"):
        _resolver({"lyrics_location": "nuvem"})


# --------------------------------------------------------------------- CLI
def test_flags_no_dl_e_no_lyrics_e_invalido_recusado():
    from qobuz_dl.cli.commands import qobuz_dl_args

    parser = qobuz_dl_args()
    args = parser.parse_args(
        ["dl", "--lyrics-format", "ambos", "--lyrics-location", "arquivo", "x"]
    )
    assert args.lyrics_format == "ambos"
    assert args.lyrics_location == "arquivo"
    args = parser.parse_args(
        ["lyrics", "--lyrics-format", "ttml", "--lyrics-location", "ambos", "."]
    )
    assert (args.lyrics_format, args.lyrics_location) == ("ttml", "ambos")
    with pytest.raises(SystemExit):
        parser.parse_args(["dl", "--lyrics-format", "srt", "x"])


def test_from_arguments_usa_flags_e_config():
    class Args:
        pass

    args = Args()
    args.lyrics_format = "ttml"
    s = QobuzDLSettings.from_arguments_configparser(
        args, _config({"lyrics_location": "arquivo"})
    )
    assert (s.lyrics_format, s.lyrics_location) == ("ttml", "arquivo")


# ------------------------------------------------------------------ config
def test_config_validar_opcao_lista_fechada():
    config_cmd.validar_opcao("lyrics_format", "ttml")
    config_cmd.validar_opcao("lyrics_location", "ambos")
    with pytest.raises(Exception, match="valores aceitos para lyrics_format"):
        config_cmd.validar_opcao("lyrics_format", "srt")


def test_preencher_nao_grava_padrao_sobre_legado():
    cfg = _config({"save_lrc": "true", "lyrics": "true"})
    acrescentadas = preencher(cfg["qobuz"])
    assert "lyrics_format" not in acrescentadas
    assert "lyrics_location" not in acrescentadas
    cfg2 = _config()
    acrescentadas2 = preencher(cfg2["qobuz"])
    assert cfg2.get("qobuz", "lyrics_format") == "lrc"
    assert cfg2.get("qobuz", "lyrics_location") == "embutida"
    assert "lyrics_format" in acrescentadas2


def test_doctor_mostra_formato_local_e_invalido_falha(tmp_path):
    caminho = tmp_path / "config.ini"
    caminho.write_text(
        "[qobuz]\nlyrics_format = ttml\nlyrics_location = arquivo\n",
        encoding="utf-8",
    )
    checks = doctor.check_config(str(caminho))
    letra = [c for c in checks if c.name == "Letras (formato/local)"]
    assert letra and letra[0].level == doctor.PASS
    assert "ttml" in letra[0].detail and "arquivo" in letra[0].detail

    caminho.write_text("[qobuz]\nlyrics_format = srt\n", encoding="utf-8")
    checks = doctor.check_config(str(caminho))
    letra = [c for c in checks if c.name == "Letras (formato/local)"]
    assert letra and letra[0].level == doctor.FAIL
    assert "lrc, ttml, ambos" in letra[0].detail


# ------------------------------------------------------------------ report
def test_report_destino_formato_local_campo():
    report = _build_letras_report(
        {
            "success": True,
            "synchronized": True,
            "language": "en+pt",
            "source": "qobuz",
            "embedded_lrc": True,
            "embedded_ttml": True,
            "saved_external": True,
            "saved_ttml": True,
            "lyrics_format": "ambos",
            "lyrics_location": "ambos",
            "translation_field": "LYRICS-PT",
        },
        "pt",
        {},
    )
    assert report["destino"] == "metadata + TTML embutido + .lrc/.txt + .ttml"
    assert report["formato"] == "ambos"
    assert report["local"] == "ambos"
    assert report["campo_traducao"] == "LYRICS-PT"


# ------------------------------------------------------- derivados retro
def _flac_com_letra(tmp_path, nome="faixa.flac"):
    caminho = _flac_minimo(tmp_path / nome)
    audio = FLAC(caminho)
    audio["TITLE"] = ["Faixa"]
    audio["ARTIST"] = ["Artista"]
    audio["LYRICS"] = [LRC_BILINGUE]
    audio["LYRICS_SOURCE"] = ["qobuz"]
    audio["LYRICS_LANG"] = ["en+pt"]
    audio["LYRICS_BILINGUAL"] = ["1"]
    audio.save()
    return caminho


def test_derivados_completa_ttml_e_sidecars_sem_campo_no_padrao(tmp_path):
    # Juntas (padrão): principal intercalada mesmo timestamp, sem
    # campo LYRICS-PT duplicado (nenhum player comum lê o campo).
    caminho = _flac_com_letra(tmp_path)
    settings = QobuzDLSettings(lyrics_format="ambos", lyrics_location="ambos")
    alterou, texto = retro_tagger._aplicar_derivados_da_letra(caminho, settings)
    assert alterou is True
    assert "LYRICS-PT" not in texto
    audio = FLAC(caminho)
    assert audio["LYRICS"][0] == LRC_BILINGUE
    assert "LYRICS-PT" not in audio
    assert "<tt" in audio["LYRICS_TTML"][0]
    assert os.path.isfile(os.path.splitext(caminho)[0] + ".lrc")
    assert os.path.isfile(os.path.splitext(caminho)[0] + ".ttml")
    # Idempotente: segunda vez não altera.
    alterou2, _ = retro_tagger._aplicar_derivados_da_letra(caminho, settings)
    assert alterou2 is False


def test_derivados_separadas_completa_campo_sem_duplicar(tmp_path):
    # Separadas (opt-in) + --force migra: principal só original,
    # campo só tradução; sidecar .lrc continua juntas.
    caminho = _flac_com_letra(tmp_path)
    settings = QobuzDLSettings(
        lyrics_format="ambos",
        lyrics_location="ambos",
        lyrics_translation_layout="separadas",
    )
    alterou, _texto = retro_tagger._aplicar_derivados_da_letra(
        caminho, settings, forcar=True
    )
    assert alterou is True
    audio = FLAC(caminho)
    assert "Olá mundo" not in audio["LYRICS"][0]
    assert "Hello world" in audio["LYRICS"][0]
    assert "Olá mundo" in audio["LYRICS-PT"][0]
    assert "Hello world" not in audio["LYRICS-PT"][0]
    sidecar = open(os.path.splitext(caminho)[0] + ".lrc", encoding="utf-8").read()
    assert "Hello world" in sidecar and "Olá mundo" in sidecar


def test_derivados_fora_da_matriz_nao_apaga_existente(tmp_path):
    caminho = _flac_com_letra(tmp_path)
    audio = FLAC(caminho)
    audio["LYRICS_TTML"] = ["<tt>existente</tt>"]
    audio.save()
    sidecar = os.path.splitext(caminho)[0] + ".ttml"
    with open(sidecar, "w", encoding="utf-8") as arq:
        arq.write("<tt>sidecar existente</tt>")
    settings = QobuzDLSettings(lyrics_format="lrc", lyrics_location="embutida")
    retro_tagger._aplicar_derivados_da_letra(caminho, settings)
    assert FLAC(caminho)["LYRICS_TTML"][0] == "<tt>existente</tt>"
    with open(sidecar, encoding="utf-8") as arq:
        assert arq.read() == "<tt>sidecar existente</tt>"


def test_derivados_dry_run_nao_grava_e_nenhum_destino_nao_mexe(tmp_path):
    caminho = _flac_com_letra(tmp_path)
    settings = QobuzDLSettings(lyrics_format="ambos", lyrics_location="ambos")
    alterou, _texto = retro_tagger._aplicar_derivados_da_letra(
        caminho, settings, dry_run=True
    )
    assert alterou is True
    assert not os.path.exists(os.path.splitext(caminho)[0] + ".ttml")
    assert "LYRICS_TTML" not in FLAC(caminho)
    nenhum = QobuzDLSettings(lrc_files=False, embed_lyrics=False)
    assert retro_tagger._aplicar_derivados_da_letra(caminho, nenhum) == (False, "")


def test_inspect_existing_reconhece_ttml_e_campo(tmp_path):
    caminho = _flac_com_letra(tmp_path)
    settings = QobuzDLSettings(
        lyrics_format="ambos",
        lyrics_location="ambos",
        lyrics_translation_layout="separadas",
    )
    retro_tagger._aplicar_derivados_da_letra(caminho, settings, forcar=True)
    estado = retro_tagger.inspect_existing_lyrics(caminho)
    assert estado["ttml_exists"] is True
    assert estado["ttml_embedded"] is True
    assert estado["campo_traducao"] == "LYRICS-PT"
    descricao = retro_tagger._descrever_letra(estado)
    assert "campo LYRICS-PT" in descricao
    assert "TTML embutido" in descricao


def test_inspect_data_letras_ttml_campo_sidecar(tmp_path):
    caminho = _flac_com_letra(tmp_path)
    settings = QobuzDLSettings(
        lyrics_format="ambos",
        lyrics_location="ambos",
        lyrics_translation_layout="separadas",
    )
    retro_tagger._aplicar_derivados_da_letra(caminho, settings, forcar=True)
    dados = inspect_data.ler_arquivo(caminho)
    letras = dados["letras"]
    assert letras["ttml_embutido"] is True
    assert letras["campo_traducao"] == "LYRICS-PT"
    assert letras["ttml"]["arquivo"].endswith(".ttml")
    assert letras["lrc"]["arquivo"].endswith(".lrc")
    codigos = [p["codigo"] for p in dados["problemas"]]
    assert "no_lyrics" not in codigos


# ------------------------------------------------------- journal/organize
def test_journal_undo_cobre_ttml(tmp_path):
    cfg = tmp_path / "cfg"
    audio = tmp_path / "a.flac"
    audio.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + b"A" * 34 + b"AUDIO" * 10)
    (tmp_path / "a.ttml").write_text("antigo", encoding="utf-8")
    diario = lyrics_journal.LyricsJournal.create(str(cfg), str(tmp_path))
    snap = diario.snapshot(str(audio))
    (tmp_path / "a.ttml").write_text("novo", encoding="utf-8")
    (tmp_path / "a.lrc").write_text("criado", encoding="utf-8")
    assert diario.record(str(audio), snap) is True
    resultado = lyrics_journal.undo(str(cfg))
    assert resultado["lrc_restored"] == 2
    assert (tmp_path / "a.ttml").read_text(encoding="utf-8") == "antigo"
    assert not (tmp_path / "a.lrc").exists()


def test_organize_sidecars_inclui_ttml():
    from qobuz_dl.biblioteca.library_organizer import SIDECAR_SUFFIXES

    assert ".lrc" in SIDECAR_SUFFIXES
    assert ".ttml" in SIDECAR_SUFFIXES


def test_assistente_estado_migra_legado_ttml(tmp_path):
    caminho = tmp_path / "config.ini"
    caminho.write_text("[qobuz]\nlyrics_ttml = true\n", encoding="utf-8")
    estado = assistente._carregar_estado(str(caminho))
    assert (estado.formato_letra, estado.local_letra) == ("ambos", "ambos")


def test_resolver_flags_legadas_so_removem_nunca_ativam():
    # arquivo + --no-lrc-files = nenhum (não vira embutida).
    assert _resolver({"lyrics_location": "arquivo"}, {"lrc_files": False})[3] is True
    assert (
        _resolver({"lyrics_location": "embutida"}, {"no_embed_lyrics": True})[3] is True
    )
    assert (
        _resolver({"lyrics_location": "ambos"}, {"lrc_files": False})[1] == "embutida"
    )


def test_resolver_cli_location_vence_legado_sem_destino():
    formato, local, _legado, nenhum = _resolver(
        {"lyrics": "false", "save_lrc": "false"},
        {"lyrics_location": "arquivo"},
    )
    assert (local, nenhum) == ("arquivo", False)


def test_resolver_fetch_lyrics_nao_e_destino():
    # Buscar desligado no download não desliga embutir no retroativo.
    _f, local, _l, nenhum = _resolver({"fetch_lyrics": "false", "embed_lyrics": "true"})
    assert nenhum is False
    assert local in ("embutida", "ambos")


def test_inspect_so_ttml_e_letra_existente(tmp_path):
    caminho = _flac_minimo(tmp_path / "so-ttml.flac")
    audio = FLAC(caminho)
    audio["TITLE"] = ["Faixa"]
    audio["LYRICS_TTML"] = [
        '<tt xmlns="http://www.w3.org/ns/ttml" xml:lang="en">'
        '<body><div><p begin="00:01.000" end="00:05.000">Hello</p>'
        '<p begin="00:05.000" end="00:09.000">World</p>'
        "</div></body></tt>"
    ]
    audio.save()
    estado = retro_tagger.inspect_existing_lyrics(caminho)
    assert estado["has_lyrics"] is True
    assert estado["is_synced"] is True
    assert estado["ttml_only"] is True
    assert estado["language"] == "en"


def test_idioma_alvo_regiao_equivale_mas_escrita_nao():
    presente = retro_tagger._idioma_alvo_presente
    assert presente("pt", {"pt-br"}) is True
    assert presente("pt-BR", {"pt"}) is True
    assert presente("zh-Hant", {"zh-hans"}) is False
    assert presente("zh-Hant", {"zh"}) is False
    assert presente("zh-Hant", {"zh-hant-tw"}) is True
    assert presente("", {"pt"}) is False
    assert presente("-", {"pt"}) is False
    assert presente("pt", {"en", ""}) is False


def _ttml(lang="en", traducao=None):
    head = ""
    if traducao:
        head = (
            "<head><metadata><iTunesMetadata "
            'xmlns="http://music.apple.com/lyric-ttml-internal">'
            f'<translations><translation type="subtitle" xml:lang="{traducao}">'
            '<text for="L1">Olá</text></translation></translations>'
            "</iTunesMetadata></metadata></head>"
        )
    return (
        f'<tt xmlns="http://www.w3.org/ns/ttml" xml:lang="{lang}">{head}'
        '<body><div><p xml:id="L1" begin="00:01.000" end="00:05.000">'
        "Hello</p></div></body></tt>"
    )


def test_inspect_so_ttml_sidecar_bilingue_e_origem_externa(tmp_path):
    caminho = _flac_minimo(tmp_path / "sidecar.flac")
    audio = FLAC(caminho)
    audio["TITLE"] = ["Faixa"]
    audio.save()
    sidecar = os.path.splitext(caminho)[0] + ".ttml"
    with open(sidecar, "w", encoding="utf-8") as arq:
        arq.write(_ttml("en", "pt-BR"))
    estado = retro_tagger.inspect_existing_lyrics(caminho)
    assert estado["ttml_only"] is True
    assert estado["is_bilingual"] is True
    assert estado["language"] == "en+pt-br"

    # TTML embutido não mascara a origem do .lrc externo inspecionado.
    caminho2 = _flac_minimo(tmp_path / "externa.flac")
    audio = FLAC(caminho2)
    audio["TITLE"] = ["Faixa"]
    audio["LYRICS_TTML"] = [_ttml("en")]
    audio["LYRICS_SOURCE"] = ["qobuz"]
    audio.save()
    with open(os.path.splitext(caminho2)[0] + ".lrc", "w", encoding="utf-8") as arq:
        arq.write("[by:LRCLIB]\n[la:pt]\n[00:01.00]Olá\n")
    estado2 = retro_tagger.inspect_existing_lyrics(caminho2)
    assert estado2["ttml_only"] is False
    assert estado2["source"] == "LRCLIB"


def test_descrever_resultado_nomeia_campo_ttml_e_sidecars():
    texto = retro_tagger._descrever_resultado(
        {
            "source": "qobuz",
            "bilingual": True,
            "translation_field": "LYRICS-PT",
            "embedded_ttml": True,
            "saved_ttml": True,
            "saved_external": True,
        }
    )
    assert "campo LYRICS-PT" in texto
    assert "TTML embutido" in texto
    assert "arquivo .ttml" in texto
    assert "arquivo .lrc" in texto


def test_derivados_settings_legadas_e_dry_run_com_sidecar(tmp_path):
    caminho = _flac_com_letra(tmp_path)
    with open(os.path.splitext(caminho)[0] + ".lrc", "w", encoding="utf-8") as arq:
        arq.write(LRC_BILINGUE)
    legada = SimpleNamespace(embed_lyrics=True, lrc_files=True)
    alterou, _ = retro_tagger._aplicar_derivados_da_letra(caminho, legada, dry_run=True)
    assert isinstance(alterou, bool)
    nenhum = SimpleNamespace(embed_lyrics=False, lrc_files=False)
    assert retro_tagger._aplicar_derivados_da_letra(caminho, nenhum) == (False, "")


async def _rodar_retro(tmp_path, monkeypatch, settings):
    saida = []
    chamadas = {"engine": 0, "qobuz": 0}
    monkeypatch.setattr(
        retro_tagger.ui, "emit", lambda texto="", end="\n": saida.append(texto)
    )

    class Engine:
        def __init__(self, *a, **k):
            pass

        def fetch_and_inject(self, **kwargs):
            chamadas["engine"] += 1
            return {"success": False}

        def close(self):
            pass

    async def sem_qobuz(*a, **k):
        chamadas["qobuz"] += 1
        return None

    monkeypatch.setattr(retro_tagger, "LyricsEngine", Engine)
    monkeypatch.setattr(retro_tagger, "extract_track_id", lambda p: "100")
    monkeypatch.setattr(retro_tagger, "fetch_qobuz_lyrics_raw", sem_qobuz)
    await retro_tagger.process_retroactive_lyrics_async(
        str(tmp_path), None, settings=settings
    )
    return " ".join("\n".join(saida).replace("│", " ").split()), chamadas


async def test_retro_so_ttml_ptbr_nao_busca_traducao_pt(tmp_path, monkeypatch):
    caminho = _flac_minimo(tmp_path / "Faixa.flac")
    audio = FLAC(caminho)
    audio["TITLE"] = ["Faixa"]
    audio["ARTIST"] = ["Artista"]
    audio["LYRICS_TTML"] = [_ttml("pt-BR")]
    audio.save()
    antes = FLAC(caminho)["LYRICS_TTML"][0]
    settings = QobuzDLSettings(
        lyrics_format="ttml",
        lyrics_location="embutida",
        lyrics_translation_lang="pt",
        lyrics_auto_translation=True,
    )
    texto, chamadas = await _rodar_retro(tmp_path, monkeypatch, settings)
    assert "Sem alterações" in texto
    assert chamadas == {"engine": 0, "qobuz": 0}
    assert FLAC(caminho)["LYRICS_TTML"][0] == antes


async def test_retro_so_ttml_completa_destino_derivado(tmp_path, monkeypatch):
    caminho = _flac_minimo(tmp_path / "Faixa.flac")
    audio = FLAC(caminho)
    audio["TITLE"] = ["Faixa"]
    audio["ARTIST"] = ["Artista"]
    audio["LYRICS_TTML"] = [_ttml("en")]
    audio.save()
    settings = QobuzDLSettings(
        lyrics_format="ttml",
        lyrics_location="ambos",
        lyrics_translation_lang="pt",
    )
    texto, chamadas = await _rodar_retro(tmp_path, monkeypatch, settings)
    assert "destinos da letra completados" in texto
    assert chamadas["engine"] == 0
    assert os.path.isfile(os.path.splitext(caminho)[0] + ".ttml")


async def test_retro_qobuz_completo_completa_derivados(tmp_path, monkeypatch):
    caminho = _flac_com_letra(tmp_path)
    settings = QobuzDLSettings(
        lyrics_format="ambos",
        lyrics_location="ambos",
        lyrics_translation_lang="pt",
    )
    texto, chamadas = await _rodar_retro(tmp_path, monkeypatch, settings)
    assert "destinos da letra completados" in texto
    assert chamadas["engine"] == 0
    assert "LYRICS_TTML" in FLAC(caminho)
