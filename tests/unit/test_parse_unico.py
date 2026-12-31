"""Parse único por faixa: ponte local, cache por assinatura e adoções.

Trava o contrato da fatia "parse único" contra o ultra-core publicado
(0.9.4, sem SessaoArquivo): um parse e um save por escrita, leitura
reaproveitada enquanto mtime+tamanho+inode não mudam, covers-only
com links num save só, dedup de rede de letras e decode único do
inspect --completo. Sem mudança visual/de fluxo.
"""

import asyncio
import collections
import os
import subprocess
from types import SimpleNamespace
from unittest.mock import AsyncMock

import mutagen.id3 as id3
import pytest
from mutagen.flac import FLAC

from qobuz_dl import metadata, retro_tagger, sync
from qobuz_dl.auxiliares import inspect_data
from qobuz_dl.settings import QobuzDLSettings
from qobuz_dl.tags import sessao_arquivo
from qobuz_dl.tags.link_tags import VOCABULARIO
from qobuz_dl.tags.sessao_arquivo import (
    LetraEmbutida,
    SessaoArquivo,
    gravar_tags_e_letra,
    ler_arquivo_cacheado,
    limpar_cache_leituras,
)

from .test_metadata_tagging import _album, _flac_minimo, _item, _mp3_minimo

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _cache_limpa():
    limpar_cache_leituras()
    yield
    limpar_cache_leituras()


class _FlacContado(FLAC):
    aberturas = 0
    saves = 0

    def __init__(self, *args, **kwargs):
        type(self).aberturas += 1
        super().__init__(*args, **kwargs)

    def save(self, *args, **kwargs):
        type(self).saves += 1
        return super().save(*args, **kwargs)


def test_ponte_flac_um_parse_um_save_tags_letra_capa(tmp_path, monkeypatch):
    caminho = _flac_minimo(tmp_path / "a.flac", bits=24, rate=96000)
    monkeypatch.setattr(sessao_arquivo, "FLAC", _FlacContado)
    _FlacContado.aberturas = _FlacContado.saves = 0

    sessao = SessaoArquivo(caminho, VOCABULARIO, preferir_local=True)
    leitura = sessao.leitura()
    assert leitura.qualidade.bits == 24
    assert leitura.qualidade.taxa_hz == 96000
    sessao.aplicar_tags(
        {
            "TITLE": "Oi",
            "GENRE": ["Rock", "Pop"],
            "COMMENT": "Faixa Qobuz: https://open.qobuz.com/track/1\nFonte: Qobuz",
        },
        capa=b"\xff\xd8\xff\xe0capa",
    )
    assert sessao.aplicar_letra(
        LetraEmbutida("[00:01.00]ola", fonte="Qobuz", idioma="pt")
    )
    sessao.salvar(padding=lambda info: 8192)

    assert _FlacContado.aberturas == 1
    assert _FlacContado.saves == 1
    audio = FLAC(caminho)
    assert audio["GENRE"] == ["Rock", "Pop"]
    assert audio["LYRICS"] == ["[00:01.00]ola"]
    assert audio["QOBUZ_APP_TRACK_URL"] == ["https://open.qobuz.com/track/1"]
    # COMMENT na ordem canônica das categorias (Fonte antes do link).
    linhas = audio["COMMENT"][0].splitlines()
    assert linhas.index("Fonte: Qobuz") < linhas.index(
        "Faixa Qobuz: https://open.qobuz.com/track/1"
    )
    assert len(audio.pictures) == 1


def test_ponte_vazio_nunca_apaga_e_ausencia_preserva(tmp_path):
    caminho = _flac_minimo(tmp_path / "a.flac")
    gravar_tags_e_letra(
        caminho,
        {"TITLE": "Oi", "ARTIST": "Alguém"},
        letra=LetraEmbutida("[00:01.00]ola", fonte="Qobuz"),
        vocabulario=VOCABULARIO,
    )
    # Letra vazia não apaga; chave ausente preserva; chave entregue
    # vazia também preserva (regra: nunca apagar valor existente
    # com vazio -- semântica vigente do gravar_tags do núcleo).
    gravar_tags_e_letra(
        caminho,
        {"ARTIST": ""},
        letra=LetraEmbutida(""),
        vocabulario=VOCABULARIO,
    )
    audio = FLAC(caminho)
    assert audio["TITLE"] == ["Oi"]
    assert audio["ARTIST"] == ["Alguém"]
    assert audio["LYRICS"] == ["[00:01.00]ola"]
    # Remoção só explícita, via remover_chaves.
    gravar_tags_e_letra(
        caminho,
        {},
        opcoes=sessao_arquivo.OpcoesTags(remover_chaves={"ARTIST"}),
        vocabulario=VOCABULARIO,
    )
    audio = FLAC(caminho)
    assert "ARTIST" not in {chave.upper() for chave in audio}
    assert audio["TITLE"] == ["Oi"]
    assert audio["LYRICS"] == ["[00:01.00]ola"]


def test_ponte_mp3_tags_letra_capa_um_save(tmp_path, monkeypatch):
    caminho = _mp3_minimo(tmp_path / "a.mp3")
    saves = []
    original = id3.ID3.save

    def contando(self, *args, **kwargs):
        saves.append(1)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(id3.ID3, "save", contando)
    gravar_tags_e_letra(
        caminho,
        {"TITLE": "Oi", "COMMENT": "Fonte: Qobuz"},
        capa=b"\xff\xd8\xff\xe0capa",
        letra=LetraEmbutida("[00:01.00]ola", fonte="Qobuz", idioma="pt"),
        vocabulario=VOCABULARIO,
    )
    assert len(saves) == 1
    leitura = ler_arquivo_cacheado(caminho, VOCABULARIO)
    assert leitura.tags["TITLE"] == ["Oi"]
    assert leitura.letra_texto == "[00:01.00]ola"
    # Origem do MP3 mora na descrição do USLT: leitura delegada
    # recupera (sem ela o --refazer-pausas sobrescreveria letra
    # de outro provedor).
    assert leitura.letra_fonte == "Qobuz"
    assert leitura.capa == b"\xff\xd8\xff\xe0capa"


def test_cache_por_assinatura_sem_reparse_e_invalida_ao_gravar(tmp_path, monkeypatch):
    caminho = _flac_minimo(tmp_path / "a.flac")
    monkeypatch.setattr(sessao_arquivo, "FLAC", _FlacContado)
    # Leitura delegada abre pelo FLAC do núcleo 0.10: conta lá também.
    from ultra_core.tags import escrita as _escrita_nucleo

    monkeypatch.setattr(_escrita_nucleo, "FLAC", _FlacContado)
    _FlacContado.aberturas = 0

    primeira = ler_arquivo_cacheado(caminho, VOCABULARIO)
    segunda = ler_arquivo_cacheado(caminho, VOCABULARIO)
    assert primeira is segunda
    # 2 aberturas por leitura delegada: núcleo + todas as capas.
    assert _FlacContado.aberturas == 2

    # Assinatura mudou (mtime): relê.
    stat = os.stat(caminho)
    os.utime(caminho, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    ler_arquivo_cacheado(caminho, VOCABULARIO)
    assert _FlacContado.aberturas == 4

    # Gravar pela ponte invalida: próxima leitura vê o novo título.
    gravar_tags_e_letra(caminho, {"TITLE": "Novo"}, vocabulario=VOCABULARIO)
    assert ler_arquivo_cacheado(caminho, VOCABULARIO).tags["TITLE"] == ["Novo"]


def test_ponte_equivale_ao_gravar_tags_do_nucleo_publicado(tmp_path):
    from ultra_core.tags import gravar_tags, ler_tags

    tags = {
        "TITLE": "Oi",
        "ARTIST": ["A", "B"],
        "GENRE": ["Rock", "Pop"],
        "TRACKNUMBER": "3",
        "COMMENT": "Fonte: Qobuz\nFaixa Qobuz: https://open.qobuz.com/track/1",
    }
    via_ponte = _flac_minimo(tmp_path / "ponte.flac")
    via_nucleo = _flac_minimo(tmp_path / "nucleo.flac")
    gravar_tags_e_letra(via_ponte, dict(tags), vocabulario=VOCABULARIO)
    gravar_tags(via_nucleo, dict(tags), vocabulario=VOCABULARIO)
    assert ler_tags(via_ponte, VOCABULARIO) == ler_tags(via_nucleo, VOCABULARIO)


def test_tag_flac_um_save_com_vendor_e_resultado(tmp_path, monkeypatch):
    caminho = _flac_minimo(tmp_path / "a.flac", bits=24, rate=96000)
    saves = []
    original = FLAC.save

    def contando(self, *args, **kwargs):
        saves.append(kwargs.get("padding"))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(FLAC, "save", contando)
    resultado = {}
    metadata.tag_flac(
        caminho,
        str(tmp_path),
        caminho,
        _item(),
        _album(),
        istrack=False,
        settings=QobuzDLSettings(),
        resultado_out=resultado,
    )
    # Vendor/padding não exigem segundo save completo.
    assert len(saves) == 1 and saves[0] is not None
    assert resultado["qualidade"].bits == 24
    assert resultado["qualidade"].taxa_hz == 96000
    assert "TITLE" in resultado["snapshot"]["text"]
    assert FLAC(caminho).tags.vendor == ""


def test_covers_only_com_links_um_save_e_sem_capa_so_links(tmp_path, monkeypatch):
    caminho = _flac_minimo(tmp_path / "a.flac")
    capa = tmp_path / "capa.jpg"
    capa.write_bytes(b"\xff\xd8\xff\xe0" + b"capa" * 32)
    saves = []
    original = FLAC.save

    def contando(self, *args, **kwargs):
        saves.append(1)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(FLAC, "save", contando)
    album, item = {"id": 999}, {"id": 555}
    assert metadata.replace_cover_only(
        caminho,
        str(capa),
        cover_source="Apple/iTunes",
        settings=QobuzDLSettings(),
        qobuz_album=album,
        qobuz_item=item,
    )
    assert len(saves) == 1
    comentario = FLAC(caminho)["COMMENT"][0]
    assert "Capa: Apple/iTunes" in comentario
    assert "Faixa Qobuz: https://open.qobuz.com/track/555" in comentario
    assert "Álbum Qobuz: https://open.qobuz.com/album/999" in comentario

    # Sem capa nova, só links: já em dia, nenhum save a mais.
    assert not metadata.replace_cover_only(
        caminho,
        None,
        settings=QobuzDLSettings(),
        qobuz_album=album,
        qobuz_item=item,
    )
    assert len(saves) == 1


async def test_lyrics_dedup_em_voo_negativo_e_falha_reaplicada(monkeypatch):
    chamadas = []

    async def buscar(client, track_id, language=None):
        chamadas.append((track_id, language))
        await asyncio.sleep(0)
        retro_tagger._registrar_qobuz("limite")
        return None

    monkeypatch.setattr(retro_tagger, "_buscar_qobuz_lyrics_raw", buscar)
    token_cache = retro_tagger._QOBUZ_CACHE.set({})
    try:
        falhas_a, falhas_b = collections.Counter(), collections.Counter()
        token = retro_tagger._QOBUZ_FALHAS.set(falhas_a)
        try:
            resultado_a = await retro_tagger.fetch_qobuz_lyrics_raw(None, 1)
        finally:
            retro_tagger._QOBUZ_FALHAS.reset(token)
        token = retro_tagger._QOBUZ_FALHAS.set(falhas_b)
        try:
            # Negativo em cache: sem nova rede, falha reaplicada.
            resultado_b = await retro_tagger.fetch_qobuz_lyrics_raw(None, 1)
        finally:
            retro_tagger._QOBUZ_FALHAS.reset(token)
    finally:
        retro_tagger._QOBUZ_CACHE.reset(token_cache)
    assert resultado_a is None and resultado_b is None
    assert chamadas == [(1, None)]
    assert falhas_a["limite"] == 1 and falhas_b["limite"] == 1


async def test_sync_db_isrc_repetido_consulta_uma_vez_sem_sleep_extra(
    tmp_path, monkeypatch
):
    class FakeFLAC(dict):
        def __init__(self, path):
            super().__init__({"isrc": ["BRXXX0000001"]})
            self.info = SimpleNamespace(bits_per_sample=24, sample_rate=96000)

    monkeypatch.setattr(sync, "FLAC", FakeFLAC)
    monkeypatch.setattr(sync, "handle_download_id", AsyncMock())
    dormir = AsyncMock()
    monkeypatch.setattr(sync.asyncio, "sleep", dormir)
    for nome in ("a.flac", "b.flac"):
        (tmp_path / nome).write_bytes(b"")
    client = SimpleNamespace(
        search_tracks=AsyncMock(return_value={"tracks": {"items": []}})
    )
    await sync.sync_database(str(tmp_path), "db", client)
    client.search_tracks.assert_awaited_once()
    dormir.assert_awaited_once()


def test_inspect_completar_um_decode_so(monkeypatch):
    chamadas = []

    class Resultado:
        returncode = 0
        stderr = ""
        stdout = (
            "frame:0 pts:0 pts_time:0\n"
            "lavfi.r128.I=-21.760\n"
            "lavfi.r128.LRA=0.000\n"
            "lavfi.r128.true_peak=0.125\n"
        )

    def rodar(*args, **kwargs):
        chamadas.append(args)
        return Resultado()

    monkeypatch.setattr("qobuz_dl.utils.encontrar_binario", lambda nome: "/x/ffmpeg")
    monkeypatch.setattr(subprocess, "run", rodar)
    monkeypatch.setattr(inspect_data.os.path, "isfile", lambda caminho: True)
    dados = inspect_data.completar({"caminho": "a.flac"})
    assert len(chamadas) == 1
    assert dados["integridade"] == {"ok": True, "mensagem": ""}
    assert dados["volume"] == {
        "integrado_lufs": -21.8,
        "faixa_dinamica_lu": 0.0,
        "pico_dbfs": -18.1,
    }


async def test_duplicates_fingerprint_devolve_identidade_do_mesmo_parse(tmp_path):
    caminho = _flac_minimo(tmp_path / "a.flac")
    audio = FLAC(caminho)
    audio["ISRC"] = "BRXXX0000001"
    audio["TITLE"] = "Oi"
    audio["ARTIST"] = "Alguém"
    audio.save()
    _duracao, fingerprint, identidade = sync._compute_fingerprint(caminho)
    assert fingerprint == "isrc:BRXXX0000001"
    assert identidade[0] == "BRXXX0000001"
    assert identidade[1] == "Oi"
    assert identidade[2] == "Alguém"


def test_leitura_delegada_todas_capas_e_par_uslt(tmp_path):
    """Capas: todas, não só a primeira; USLT: texto+origem do mesmo."""
    from mutagen.flac import Picture

    caminho = _flac_minimo(tmp_path / "a.flac")
    audio = FLAC(caminho)
    for dados in (b"\xff\xd8\xff\xe0pequena", b"\xff\xd8\xff\xe0maior-aqui"):
        pic = Picture()
        pic.type = 3
        pic.mime = "image/jpeg"
        pic.data = dados
        audio.add_picture(pic)
    audio.save()
    leitura = ler_arquivo_cacheado(caminho, VOCABULARIO)
    assert len(leitura.capas) == 2

    mp3 = _mp3_minimo(tmp_path / "b.mp3")
    tags = id3.ID3(mp3)
    tags.add(id3.USLT(encoding=3, lang="por", desc="Qobuz", text="[00:01.00]um"))
    tags.add(id3.USLT(encoding=3, lang="eng", desc="LRCLIB", text="[00:02.00]two"))
    tags.save(mp3)
    leitura_mp3 = ler_arquivo_cacheado(mp3, VOCABULARIO)
    assert leitura_mp3.letra_texto == "[00:01.00]um"
    assert leitura_mp3.letra_fonte == "Qobuz"
