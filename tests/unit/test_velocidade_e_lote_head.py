"""Velocidade no log (A), lote de HEAD com HTTP/2 (B) e opção download_parts (C)."""

import asyncio

import httpx
import pytest

from qobuz_dl import downloader, ui
from qobuz_dl.config_padroes import CONFIG_PADROES
from qobuz_dl.settings import (
    MAX_DOWNLOAD_PARTS,
    SEGMENT_CONNECTION_BUDGET,
    QobuzDLSettings,
    download_parts_efetivo,
)

pytestmark = pytest.mark.unit

MIB = 1024 * 1024


# --- A: velocidade nas métricas ------------------------------------------------


def test_stats_text_sem_transferred_continua_igual():
    assert ui.stats_text(int(78.3 * MIB), 6.24) == "78,3 MB \u00b7 6,2 s"


def test_stats_text_mostra_velocidade_pelos_bytes_recebidos():
    texto = ui.stats_text(int(78.3 * MIB), 6.2, transferred=int(78.3 * MIB))
    assert texto == "78,3 MB \u00b7 6,2 s \u00b7 12,6 MB/s"


def test_stats_text_usa_transferred_e_nao_o_tamanho_final():
    # 40 MB chegaram em 8 s (o resto já estava em disco): 5,0 MB/s, não 10,0
    texto = ui.stats_text(80 * MIB, 8.0, transferred=40 * MIB)
    assert texto.endswith("5,0 MB/s")


@pytest.mark.parametrize(
    "transferred, segundos",
    [(0, 5.0), (None, 5.0), (100 * 1024, 5.0), (10 * MIB, 0.1), (10 * MIB, None)],
)
def test_stats_text_omite_velocidade_sem_dados_que_a_sustentem(transferred, segundos):
    assert "/s" not in ui.stats_text(10 * MIB, segundos, transferred=transferred)


# --- C: opção download_parts ---------------------------------------------------


def test_download_parts_padrao_e_uma_conexao():
    assert QobuzDLSettings().download_parts == 1
    assert CONFIG_PADROES["download_parts"] == "1"


@pytest.mark.parametrize(
    "valor, esperado",
    [(1, 1), (3, 3), (4, 4), (99, MAX_DOWNLOAD_PARTS), (0, 1), (-2, 1), ("x", 1)],
)
def test_download_parts_e_limitado(valor, esperado):
    assert QobuzDLSettings(download_parts=valor).download_parts == esperado


def test_partes_efetivas_respeitam_o_orcamento_de_conexoes():
    assert download_parts_efetivo(4, 1) == 4
    assert download_parts_efetivo(4, 5) == SEGMENT_CONNECTION_BUDGET // 5  # 3
    assert download_parts_efetivo(4, 16) == 1
    assert download_parts_efetivo(1, 1) == 1
    assert download_parts_efetivo("lixo", "lixo") == 1


# --- B: lote de HEAD maior só com HTTP/2 ---------------------------------------


async def _pico_de_heads(*, http2, n_segments=40, workers=2):
    ativos = pico = 0

    async def handler(request):
        nonlocal ativos, pico
        if request.method != "HEAD":
            raise AssertionError("só HEAD esperado: o download é interrompido antes")
        ativos += 1
        pico = max(pico, ativos)
        try:
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            return httpx.Response(200, headers={"content-length": "2"})
        finally:
            ativos -= 1

    from qobuz_dl.auxiliares.ffmpeg import InfoFFmpeg, SondaFFmpeg

    _preflight_real = downloader.preflight
    downloader.preflight = lambda features=(): (
        InfoFFmpeg(caminho="/fake/ffmpeg", origem="path"),
        SondaFFmpeg(caminho="/fake/ffmpeg", versao="7.1"),
    )
    downloader.abort_event.clear()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        if http2:
            client._qdl_http2 = True  # o que make_client marca com HTTP/2 ligado
        # O download falha logo depois da fase de HEAD (pasta inexistente).
        with pytest.raises(downloader.LocalDownloadIOError) as error:
            await downloader.tqdm_download_segments(
                {
                    "n_segments": n_segments,
                    "url_template": "https://cdn.invalid/$SEGMENT$",
                    "raw_key": b"k" * 16,
                },
                "/nonexistent-dir/faixa.flac",
                "Faixa",
                is_parallel=True,
                session=client,
                segment_workers=workers,
            )
        assert error.value.operation == "abrir arquivo segmentado temporário"
        assert error.value.errno is not None
    downloader.preflight = _preflight_real
    return pico


@pytest.mark.asyncio
async def test_head_http1_segue_o_numero_de_workers():
    pico = await _pico_de_heads(http2=False, workers=2)
    assert 1 <= pico <= 2


@pytest.mark.asyncio
async def test_head_http2_usa_lote_maior():
    pico = await _pico_de_heads(http2=True, workers=2)
    assert 2 < pico <= downloader.HEAD_LOTE_H2


async def test_segmentado_nao_engole_ctrl_c(monkeypatch, tmp_path):
    # Ctrl+C num worker de segmento (a partir do terceiro) propaga
    # para o comando (código 130), não vira retorno normal código 0.
    async def handler(request):
        numero = int(request.url.path.rsplit("/", 1)[-1])
        if request.method == "HEAD":
            return httpx.Response(200, headers={"content-length": "2"})
        if numero >= 2:
            raise SystemExit(130)
        return httpx.Response(200, content=f"s{numero}".encode())

    monkeypatch.setattr(downloader, "_get_qobuz_segment_uuid", lambda _data: b"u" * 16)
    monkeypatch.setattr(
        downloader,
        "_decrypt_qobuz_segment",
        lambda data, _key, uuid: bytes(data),
    )
    from qobuz_dl.auxiliares.ffmpeg import InfoFFmpeg, SondaFFmpeg

    _preflight_real2 = downloader.preflight
    downloader.preflight = lambda features=(): (
        InfoFFmpeg(caminho="/fake/ffmpeg", origem="path"),
        SondaFFmpeg(caminho="/fake/ffmpeg", versao="7.1"),
    )
    downloader.abort_event.clear()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(SystemExit):
            await downloader.tqdm_download_segments(
                {
                    "n_segments": 5,
                    "url_template": "https://cdn.invalid/$SEGMENT$",
                    "raw_key": b"k" * 16,
                },
                str(tmp_path / "faixa.flac"),
                "Faixa",
                is_parallel=True,
                session=client,
                segment_workers=2,
            )
    assert downloader.abort_event.is_set()
    downloader.abort_event.clear()
    downloader.preflight = _preflight_real2
