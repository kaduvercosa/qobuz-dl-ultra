"""Regression tests for download_track() without network or audio output."""

from types import SimpleNamespace

import pytest

from qobuz_dl import downloader

pytestmark = pytest.mark.unit


async def _get_format(*args, **kwargs):
    return ("flac", True, 16, 44100)


def make_obj(tmp_path, monkeypatch):
    settings = SimpleNamespace(
        embed_art=False,
        no_cover=True,
        saved_art_size=1200,
        embedded_art_size=1200,
        multiple_disc_track_format="{track_number}",
        fallback_folder_format="{album}",
        fallback_track_format="{track_number} - {title}",
        folder_format="{album}",
        track_format="{track_number} - {title}",
        legacy_charmap=False,
        pl_success=0,
        pl_skipped=0,
    )
    monkeypatch.setattr(downloader.httpx, "AsyncClient", lambda *a, **k: object())
    obj = downloader.Download(
        SimpleNamespace(),
        "track-1",
        str(tmp_path),
        6,
        settings=settings,
        fetch_lyrics=False,
    )
    monkeypatch.setattr(obj, "_get_format", _get_format)
    return obj


async def test_download_track_amostra(monkeypatch, tmp_path):
    obj = make_obj(tmp_path, monkeypatch)

    async def get_track_url(*args, **kwargs):
        return {"sample": True}

    async def get_track_meta(*args, **kwargs):
        return {"title": "Demo"}

    obj.client.get_track_url = get_track_url
    obj.client.get_track_meta = get_track_meta

    result = await obj.download_track()

    assert result is False
    assert obj.settings.pl_skipped == 1


async def test_download_track_falha_no_download_and_tag(monkeypatch, tmp_path):
    obj = make_obj(tmp_path, monkeypatch)
    track_meta = {
        "id": "track-1",
        "title": "Track",
        "track_number": 1,
        "media_number": 1,
        "release_date_original": "2024-01-01",
        "album": {
            "title": "Album",
            "image": {"large": "https://example.test/cover.jpg"},
            "artist": {"name": "Artist"},
            "release_type": "album",
            "track_count": 1,
        },
        "performer": {"name": "Artist"},
    }

    async def get_track_url(*args, **kwargs):
        return {"sampling_rate": 44100, "format_id": 6}

    async def get_track_meta(*args, **kwargs):
        return track_meta

    obj.client.get_track_url = get_track_url
    obj.client.get_track_meta = get_track_meta

    async def fake_download_and_tag(*args, **kwargs):
        return False

    monkeypatch.setattr(obj, "_download_and_tag", fake_download_and_tag)
    monkeypatch.setattr(
        downloader,
        "process_folder_format_with_subdirs",
        lambda *args, **kwargs: str(tmp_path / "Album"),
    )

    async def fake_cover(*args, **kwargs):
        return None

    monkeypatch.setattr(downloader, "_get_cover_and_embed", fake_cover)

    result = await obj.download_track()
    assert result is False


# ------------------------------------------------------------------ separador
def _track_meta():
    return {
        "id": "track-1",
        "title": "Track",
        "track_number": 1,
        "media_number": 1,
        "release_date_original": "2024-01-01",
        "album": {
            "title": "Album",
            "image": {"large": "https://example.test/cover.jpg"},
            "artist": {"name": "Artist"},
            "release_type": "album",
            "track_count": 1,
        },
        "performer": {"name": "Artist"},
    }


def _preparar(monkeypatch, tmp_path, *, is_playlist):
    """Roda download_track com tudo falso e devolve a ordem dos eventos."""
    obj = make_obj(tmp_path, monkeypatch)
    obj.is_playlist = is_playlist
    meta = _track_meta()

    async def get_track_url(*args, **kwargs):
        return {"sampling_rate": 44100, "format_id": 6}

    async def get_track_meta(*args, **kwargs):
        return meta

    obj.client.get_track_url = get_track_url
    obj.client.get_track_meta = get_track_meta

    eventos = []

    async def fake_download_and_tag(*args, **kwargs):
        eventos.append("download")
        # Como o impl real: a capa paralela só é aguardada no pós.
        if kwargs.get("cover_task") is not None:
            await kwargs["cover_task"]
        return False

    async def fake_cover(*args, **kwargs):
        eventos.append("capa")
        return None

    monkeypatch.setattr(obj, "_download_and_tag", fake_download_and_tag)
    monkeypatch.setattr(downloader, "_get_cover_and_embed", fake_cover)
    monkeypatch.setattr(downloader.ui, "separator", lambda: eventos.append("separador"))
    monkeypatch.setattr(
        downloader,
        "process_folder_format_with_subdirs",
        lambda *args, **kwargs: str(tmp_path / "Album"),
    )
    return obj, eventos


async def test_faixa_avulsa_separa_a_preparacao_da_faixa(monkeypatch, tmp_path):
    obj, eventos = _preparar(monkeypatch, tmp_path, is_playlist=False)
    obj.settings.embed_art = True  # há fase de capa
    obj.settings.no_cover = False

    await obj.download_track()

    # Capa primeiro e sem branco entre preparação e Baixando
    # (renderer: respiro só de painel).
    assert eventos[:2] == ["capa", "download"]
    assert "separador" not in eventos


async def test_playlist_e_lote_nao_ganham_linha_em_branco_por_faixa(
    monkeypatch, tmp_path
):
    obj, eventos = _preparar(monkeypatch, tmp_path, is_playlist=True)
    obj.settings.embed_art = True
    obj.settings.no_cover = False

    await obj.download_track()

    assert "separador" not in eventos
    assert "download" in eventos  # capa paralela não bloqueia o download


async def test_playlist_pede_notas_de_capa_e_as_deixa_para_a_linha_de_progresso(
    monkeypatch, tmp_path
):
    obj, _ = _preparar(monkeypatch, tmp_path, is_playlist=True)
    obj.settings.embed_art = True
    obj.settings.no_cover = False
    visto = {}

    async def fake_cover(*args, **kwargs):
        kwargs["notas"].append("capa Apple (HQ)")
        return None

    async def fake_download_and_tag(*args, **kwargs):
        if kwargs.get("cover_task") is not None:
            await kwargs["cover_task"]
        # durante o download a nota está disponível para a linha "Em Progresso"
        # Sem posição de playlist, o rótulo é o índice do álbum da
        # faixa ([01/01]: track_count=1), o mesmo da árvore/barra.
        visto["nota"] = downloader._PROGRESS_NOTES.get("[01/01] Track")
        return False

    monkeypatch.setattr(downloader, "_get_cover_and_embed", fake_cover)
    monkeypatch.setattr(obj, "_download_and_tag", fake_download_and_tag)

    await obj.download_track()

    assert visto["nota"] == "capa Apple (HQ)"
    assert "[01/01] Track" not in downloader._PROGRESS_NOTES  # limpa ao terminar


async def test_faixa_avulsa_nao_usa_notas_de_capa(monkeypatch, tmp_path):
    obj, _ = _preparar(monkeypatch, tmp_path, is_playlist=False)
    obj.settings.embed_art = True
    obj.settings.no_cover = False
    recebidos = []

    async def fake_cover(*args, **kwargs):
        recebidos.append(kwargs.get("notas", "ausente"))
        return None

    monkeypatch.setattr(downloader, "_get_cover_and_embed", fake_cover)

    await obj.download_track()

    assert recebidos == [None]


async def test_capa_do_cache_consulta_link_apple_da_faixa(monkeypatch, tmp_path):
    """Capa reaproveitada do álbum: link direto desta faixa é consultado."""
    obj, _ = _preparar(monkeypatch, tmp_path, is_playlist=True)
    obj.settings.embed_art = True
    obj.settings.no_cover = False
    obj.cover_cache = {"alb1": {"bytes": 4, "em_voo": 0, "itens": {"apple": b"x"}}}
    meta_album = {"id": "alb1"}
    consultas = []

    async def fake_cover(*args, **kwargs):
        return downloader.COVER_SOURCE_APPLE_LABEL

    async def apple_link(session, **kwargs):
        consultas.append(kwargs.get("isrc"))
        destino = downloader.apple_links.destino_atual()
        if destino is not None:
            destino["track_url"] = "https://music.apple.com/faixa-1"
        return b"\xff\xd8capa"

    monkeypatch.setattr(downloader, "_get_cover_and_embed", fake_cover)
    monkeypatch.setattr(downloader, "_try_apple_cover_bytes", apple_link)
    monkeypatch.setattr(
        downloader.apple_links, "obter", lambda album_id, item: (None, "album-url")
    )
    guardados = []
    monkeypatch.setattr(
        downloader.apple_links,
        "guardar",
        lambda album_id, track_id, links: guardados.append((album_id, track_id, links)),
    )
    # Álbum com ID para a chave do cache casar.
    original_meta = obj.client.get_track_meta

    async def meta_com_album(*args, **kwargs):
        meta = await original_meta(*args, **kwargs)
        meta["album"] = {**meta["album"], **meta_album}
        meta["isrc"] = "ISRC1"
        return meta

    obj.client.get_track_meta = meta_com_album

    await obj.download_track()

    assert consultas == ["ISRC1"]
    assert guardados and guardados[-1][2].get("track_url") == (
        "https://music.apple.com/faixa-1"
    )


async def test_faixa_existente_restaura_capa_externa(monkeypatch, tmp_path):
    # Regressão devin PR #138: faixa já existente (sem baixar de novo)
    # continua restaurando o cover.jpg externo, mesmo com a capa em
    # paralelo ainda em andamento quando o áudio é aceito.
    import asyncio

    obj, _ = _preparar(monkeypatch, tmp_path, is_playlist=False)
    obj.settings.embed_art = True
    obj.settings.no_cover = False
    capa_pronta = []

    async def fake_cover(*args, **kwargs):
        await asyncio.sleep(0.05)
        capa_pronta.append(True)
        return "Qobuz"

    async def fake_download_and_tag(*args, **kwargs):
        return True  # já existia: não espera a capa nas tags

    monkeypatch.setattr(downloader, "_get_cover_and_embed", fake_cover)
    monkeypatch.setattr(obj, "_download_and_tag", fake_download_and_tag)

    await obj.download_track()

    assert capa_pronta == [True]
