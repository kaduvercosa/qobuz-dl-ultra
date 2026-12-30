"""Numeração de disco/faixa: um índice só em toda exibição.

Regra aprovada pelo dono, sempre pelo ``format_index`` do ultra-core e
com zero à esquerda: álbum de 1 disco ``[01/03]``, multi-disco
``[01.01]``, faixa avulsa ``[03/12]`` com total conhecido e ``[03]``
sem total, playlist ``[01/20]`` (posição com total) -- na árvore, na
barra de progresso paralela (transitória) e no resumo final. Antes, a
barra mostrava ``[01]`` em álbum de 1 disco, o resumo perdia o disco e
o zero (``[1/6]``) e a playlist saía ``[01]`` na árvore e ``[1/3]`` no
resumo. Nome de arquivo, pastas ``CD 01``, template one-dir, tags e
tracklist não mudam (não são exibição de download).
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from qobuz_dl import downloader, ui
from qobuz_dl.download_utils import _short_track_name
from qobuz_dl.downloader import _indice_da_faixa, dados_resumo

pytestmark = pytest.mark.ui


@pytest.fixture(autouse=True)
def terminal_fixo(monkeypatch):
    monkeypatch.setattr(ui, "raw_width", lambda *a, **k: 80)
    monkeypatch.delenv("QOBUZ_DL_BOX", raising=False)
    monkeypatch.delenv("QOBUZ_DL_BOX_WIDTH", raising=False)
    ui.configure(color=False, unicode=True)


# ---------------------------------------------------------------- índice


def test_indice_album_um_disco():
    album = {"tracks_count": 3, "media_count": 1}
    assert ui.index_from_meta({"track_number": 1}, album) == "01/03"
    assert ui.index_from_meta({"track_number": 3}, album) == "03/03"


def test_indice_album_multi_disco():
    album = {"tracks_count": 6, "media_count": 2}
    faixa = {"track_number": 1, "media_number": 2}
    assert ui.index_from_meta(faixa, album) == "02.01"
    faixa = {"track_number": 2, "media_number": 1}
    assert ui.index_from_meta(faixa, album) == "01.02"


def test_indice_album_sem_tracks_count_usa_a_lista():
    album = {"tracks": {"items": [{}, {}, {}]}, "media_count": 1}
    assert ui.index_from_meta({"track_number": 1}, album) == "01/03"


def test_indice_faixa_avulsa_com_e_sem_total():
    com_total = {"track_number": 3, "album": {"tracks_count": 12}}
    assert _indice_da_faixa(com_total) == "03/12"
    # A API da faixa avulsa traz o total como track_count (singular).
    singular = {"track_number": 3, "album": {"track_count": 12}}
    assert _indice_da_faixa(singular) == "03/12"
    sem_total = {"track_number": 3, "album": {}}
    assert _indice_da_faixa(sem_total) == "03"


def test_indice_playlist_posicao_com_total():
    faixa = {"track_number": 7, "album": {"tracks_count": 12}}
    assert _indice_da_faixa(faixa, 1, 20) == "01/20"
    assert ui.index_from_meta(faixa, faixa, 20, 20) == "20/20"
    # Sem o total da playlist, só a posição com zero à esquerda.
    assert _indice_da_faixa(faixa, 1) == "01"


# ---------------------------------------------------------------- resumo


def _resumo(capsys, kind, nome, itens, total):
    ui.summary_downloads(
        kind,
        nome,
        sum(1 for i in itens if i["status"] == "ok"),
        total,
        failed=sum(1 for i in itens if i["status"] == "failed"),
        **dados_resumo(itens),
    )
    return capsys.readouterr().out


def test_resumo_album_um_disco_zero_a_esquerda(capsys):
    itens = [
        {"titulo": f"Faixa {i}", "status": "ok", "indice": f"0{i}/03"}
        for i in (1, 2, 3)
    ]
    texto = _resumo(capsys, "DO ÁLBUM", "Disco", itens, 3)
    assert "[01/03] Faixa 1" in texto
    assert "[03/03] Faixa 3" in texto
    assert "[1/3]" not in texto


def test_resumo_sem_indice_pronto_cai_para_posicao_com_zero(capsys):
    itens = [{"titulo": f"Faixa {i}", "status": "ok"} for i in (1, 2, 3)]
    texto = _resumo(capsys, "DO ÁLBUM", "Disco", itens, 3)
    assert "[01/03] Faixa 1" in texto
    assert "[1/3]" not in texto


def test_resumo_multi_disco_carrega_o_disco(capsys):
    itens = [
        {"titulo": "Abertura", "status": "ok", "indice": "01.01"},
        {"titulo": "Meio", "status": "ok", "indice": "01.02"},
        {"titulo": "Virada", "status": "ok", "indice": "02.01"},
    ]
    texto = _resumo(capsys, "DO ÁLBUM", "Duplo", itens, 3)
    assert "[01.01] Abertura" in texto
    assert "[01.02] Meio" in texto
    assert "[02.01] Virada" in texto
    assert "[3/3]" not in texto


def test_resumo_playlist_posicao_com_total(capsys):
    itens = [
        {"titulo": "Primeira", "status": "ok", "indice": "01/20"},
        {"titulo": "Segunda", "status": "ok", "indice": "02/20"},
        {
            "titulo": "Última",
            "status": "failed",
            "indice": "20/20",
            "erro": "rede caiu",
        },
    ]
    texto = _resumo(capsys, "DA PLAYLIST", "Mix", itens, 20)
    assert "[01/20] Primeira" in texto
    assert "[02/20] Segunda" in texto
    # Falha sai sempre, com a posição dela na playlist (não a do lote).
    assert "[20/20] Última" in texto


def test_resumo_faixa_avulsa(capsys):
    com_total = [{"titulo": "Solo", "status": "ok", "indice": "03/12"}]
    texto = _resumo(capsys, "DA FAIXA", "Solo", com_total, 1)
    assert "[03/12] Solo" in texto
    sem_total = [{"titulo": "Solo", "status": "ok", "indice": "03"}]
    texto = _resumo(capsys, "DA FAIXA", "Solo", sem_total, 1)
    assert "[03] Solo" in texto


def test_dados_resumo_aceita_tupla_e_prefixo_legado():
    dados = dados_resumo(
        [
            {"titulo": "A", "status": "ok", "indice": (1, 3)},
            {"titulo": "B", "status": "ok", "prefixo": "[faixa 01/01]"},
            {"titulo": "C", "status": "ok", "indice": "[02.01]"},
        ]
    )
    assert [item.indice for item in dados["itens"]] == ["01/03", "01/01", "02.01"]


# ------------------------------------------------- árvore e barra paralela


def test_arvore_marca_o_mesmo_indice(monkeypatch):
    saida = []
    monkeypatch.setattr(ui, "_write_locked", lambda t, end: saida.append(str(t)))
    ui.redefinir_estado()
    ui.configure(color=False, unicode=True)
    album = {"tracks_count": 3, "media_count": 1}
    tok = ui.set_track_index(ui.index_from_meta({"track_number": 1}, album))
    try:
        vista = ui.begin_track_view(parallel=True)
        try:
            ui.done("Áudio")
            ui.finish_track_view("Faixa 1", True)
        finally:
            ui.end_track_view(vista)
    finally:
        ui.reset_track_index(tok)
        ui.redefinir_estado()
    assert "[01/03]" in "\n".join(saida)


def test_barra_paralela_encurta_sem_mutilar_o_indice():
    # Orçamento estreito: o índice inteiro fica, o título é cortado.
    assert _short_track_name("[01/03] Um título bem longo", 8) == "[01/03]"
    assert _short_track_name("[01/20] Um título bem longo", 8) == "[01/20]"
    assert _short_track_name("[01.01] Um título bem longo", 8) == "[01.01]"
    curto = _short_track_name("[01/03] Um título bem longo", 14)
    assert curto.startswith("[01/03]") and curto.endswith("...")


async def _desc_da_barra(monkeypatch, tmp_path, track, album, **kwargs):
    """Roda _download_and_tag falso e devolve o desc da barra (Em Progresso)."""
    settings = SimpleNamespace(
        legacy_charmap=False,
        multiple_disc_one_dir=False,
        multiple_disc_prefix="CD",
        multiple_disc_track_format="{track_number}",
        verify_after_download=False,
        segment_workers=None,
        embed_lyrics=False,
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
    obj.track_format = "{track_number} - {track_title}"
    obj.embed_art = False
    obj.http_session = object()
    monkeypatch.setattr(downloader.asyncio, "sleep", _sem_sleep)
    monkeypatch.setattr(downloader.abort_event, "is_set", lambda: False)

    async def fresh_url(*args, **k):
        return {"url": "https://example.test/audio"}

    vistos = []

    async def fake_download(url, filename, desc, **k):
        vistos.append(desc)
        Path(filename).write_bytes(b"audio")

    def fake_tag(src, root, final, *args, **k):
        Path(final).write_bytes(Path(src).read_bytes())

    obj.client.get_track_url = fresh_url
    monkeypatch.setattr(downloader, "tqdm_download", fake_download)
    monkeypatch.setattr(downloader.metadata, "tag_flac", fake_tag)
    resultado = await obj._download_and_tag(
        str(tmp_path),
        1,
        {"url": "x"},
        track,
        album,
        kwargs.pop("is_track", False),
        False,
        is_parallel=True,
        **kwargs,
    )
    assert resultado is True
    return vistos[0]


async def _sem_sleep(*args, **kwargs):
    return None


def _faixa_album():
    track = {
        "id": "track-1",
        "title": "Song",
        "track_number": 1,
        "media_number": 1,
        "performer": {"name": "Artist"},
        "album": {"title": "Album", "artist": {"name": "Artist"}},
    }
    album = {
        "title": "Album",
        "artist": {"name": "Artist"},
        "tracks_count": 3,
        "media_count": 1,
    }
    return track, album


async def test_barra_album_um_disco_mostra_total(monkeypatch, tmp_path):
    track, album = _faixa_album()
    desc = await _desc_da_barra(monkeypatch, tmp_path, track, album)
    assert desc == "[01/03] Song"


async def test_barra_playlist_mostra_posicao_com_total(monkeypatch, tmp_path):
    track, _album = _faixa_album()
    track["album"]["tracks_count"] = 12
    desc = await _desc_da_barra(
        monkeypatch,
        tmp_path,
        track,
        track,
        is_track=True,
        display_index=1,
        display_total=20,
    )
    assert desc == "[01/20] Song"
