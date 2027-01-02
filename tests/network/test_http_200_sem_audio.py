"""HTTP 200 sem áudio: vazio, lento sem byte, link novo, paralelo.

Contrato (Eduardo, 2027-01-02): resposta 200 mas corpo vazio/sem
primeiro byte tem timeout de primeiro byte, retry com link novo
(URL fresca a cada tentativa), falha NOMEADA se persistir, fallback
de qualidade só com setinha explícita + motivo e o paralelo não
trava -- faixa travada não segura exibição nem as outras.
"""

import asyncio
import os
import time

import pytest

from qobuz_dl import downloader
from qobuz_dl import http_download as hd

pytestmark = pytest.mark.network

DADOS = b"fLaC" + bytes(range(256)) * 8


class _Resposta:
    def __init__(self, status=200, headers=None, chunks=(), atraso=0.0):
        self.status_code = status
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}
        self._chunks = list(chunks)
        self._atraso = atraso

    async def aread(self):
        return b"".join(self._chunks)

    async def aiter_bytes(self, chunk_size=None):
        if self._atraso:
            await asyncio.sleep(self._atraso)
        for chunk in self._chunks:
            yield chunk


class _Stream:
    def __init__(self, resposta):
        self._resposta = resposta

    async def __aenter__(self):
        return self._resposta

    async def __aexit__(self, *exc):
        return False


class _Cliente:
    """``handler(n, url) -> _Resposta``; registra as URLs pedidas."""

    def __init__(self, handler):
        self.handler = handler
        self.urls = []

    def stream(self, method, url, headers=None, timeout=None):
        self.urls.append(url)
        return _Stream(self.handler(len(self.urls), url))


async def _sem_espera(_segundos):
    return None


def _fonte_links(registro):
    """Fonte de URL fresca: link-1, link-2, ... a cada tentativa."""

    async def fonte():
        registro.append(len(registro) + 1)
        return f"https://cdn.exemplo/link-{registro[-1]}"

    return fonte


async def test_200_vazio_falha_nomeada_com_link_novo(tmp_path):
    cliente = _Cliente(lambda n, url: _Resposta(200, {"content-length": "0"}, []))
    links = []
    destino = tmp_path / "faixa.flac"
    with pytest.raises(hd.DownloadError) as erro:
        await hd.download_file(
            cliente,
            _fonte_links(links),
            destino,
            max_attempts=3,
            sleep=_sem_espera,
        )
    assert "HTTP 200 sem áudio (corpo vazio)" in str(erro.value)
    # Retry sempre com link novo, nunca o mesmo assinado.
    assert links == [1, 2, 3]
    assert cliente.urls == [
        "https://cdn.exemplo/link-1",
        "https://cdn.exemplo/link-2",
        "https://cdn.exemplo/link-3",
    ]
    assert not destino.exists()
    assert not os.path.exists(str(destino) + ".part")


async def test_200_lento_sem_byte_estoura_primeiro_byte(tmp_path):
    cliente = _Cliente(
        lambda n, url: _Resposta(
            200,
            {"content-length": str(len(DADOS))},
            [DADOS],
            atraso=30.0,  # headers ok, corpo nunca começa
        )
    )
    inicio = time.monotonic()
    with pytest.raises(hd.DownloadError) as erro:
        await hd.download_file(
            cliente,
            "https://cdn.exemplo/lento",
            tmp_path / "faixa.flac",
            max_attempts=2,
            sleep=_sem_espera,
            primeiro_byte_timeout_s=0.05,
        )
    assert time.monotonic() - inicio < 5  # não espera o read timeout
    assert "HTTP 200 sem áudio: nenhum byte em 0.05s" in str(erro.value)


async def test_retry_com_link_novo_recupera(tmp_path):
    def handler(n, url):
        if url.endswith("link-1"):
            return _Resposta(200, {"content-length": "0"}, [])
        return _Resposta(200, {"content-length": str(len(DADOS))}, [DADOS])

    cliente = _Cliente(handler)
    links = []
    destino = tmp_path / "faixa.flac"
    resultado = await hd.download_file(
        cliente,
        _fonte_links(links),
        destino,
        max_attempts=3,
        sleep=_sem_espera,
    )
    assert resultado.attempts == 2
    assert destino.read_bytes() == DADOS
    assert cliente.urls[0] != cliente.urls[1]


async def test_paralelo_uma_travada_nao_segura_outra(tmp_path):
    travado = _Cliente(
        lambda n, url: _Resposta(
            200, {"content-length": "10"}, [b"0123456789"], atraso=30.0
        )
    )
    bom = _Cliente(
        lambda n, url: _Resposta(200, {"content-length": str(len(DADOS))}, [DADOS])
    )
    ordem = []

    async def baixa(cliente, nome, **kwargs):
        try:
            await hd.download_file(
                cliente,
                f"https://cdn.exemplo/{nome}",
                tmp_path / f"{nome}.flac",
                max_attempts=1,
                sleep=_sem_espera,
                **kwargs,
            )
            ordem.append((nome, "ok"))
        except hd.DownloadError as exc:
            ordem.append((nome, str(exc)))

    await asyncio.gather(
        baixa(travado, "travada", primeiro_byte_timeout_s=0.3),
        baixa(bom, "boa"),
    )
    # A boa conclui primeiro; a travada falha nomeada sem segurar nada.
    assert ordem[0] == ("boa", "ok")
    assert ordem[1][0] == "travada"
    assert "sem áudio: nenhum byte" in ordem[1][1]
    assert (tmp_path / "boa.flac").read_bytes() == DADOS


def test_fallback_so_com_setinha_e_motivo():
    aviso = downloader._aviso_fallback_qualidade(
        7,
        6,
        RuntimeError(
            "Falha definitiva após 5 tentativas: Falha após 5 tentativas. "
            "Último erro: HTTP 200 sem áudio (corpo vazio)"
        ),
    )
    assert aviso.startswith("Qualidade menor: 24b até 96kHz -> 16b/44.1kHz (")
    assert "HTTP 200 sem áudio (corpo vazio)" in aviso
    # 27 -> 6 também nomeia os dois lados.
    assert "24b >96kHz -> 16b/44.1kHz" in downloader._aviso_fallback_qualidade(
        27, 6, "tier anterior falhou"
    )


async def test_segmentado_sem_audio_renova_descritor():
    # Devin #176: segmento 200 vazio não repete o mesmo link --
    # descritor novo do mesmo tier e conjunto reiniciado.
    tentativas = []

    async def baixar(stream):
        tentativas.append(stream["url_template"])
        if stream["url_template"] == "velho":
            raise downloader._SemAudioSegmento(
                "HTTP 200 sem áudio no segmento 0 (corpo vazio)"
            )

    async def renovar():
        return {"url_template": "novo"}

    entregue = await downloader._segmentado_com_link_novo(
        {"url_template": "velho"}, baixar, renovar
    )
    assert tentativas == ["velho", "novo"]
    assert entregue == {"url_template": "novo"}


async def test_partes_sem_audio_volta_ao_fluxo_unico_com_link_novo(tmp_path):
    # Parte 206 vazia: não insiste no mesmo link nas partes; o
    # fluxo único pede link novo e recupera.
    dados = bytes(range(256)) * 64  # 16 KiB
    links = []

    def handler(n, url, headers):
        if url.endswith("link-1"):
            # Sonda de partes ok (206, total), corpo das partes vazio.
            if headers.get("Range") == "bytes=0-0":
                return _Resposta(
                    206,
                    {"content-range": f"bytes 0-0/{len(dados)}"},
                    [dados[:1]],
                )
            ini, fim = headers["Range"][6:].split("-")
            return _Resposta(
                206, {"content-range": f"bytes {ini}-{fim}/{len(dados)}"}, []
            )
        return _Resposta(200, {"content-length": str(len(dados))}, [dados])

    class _ClientePartes(_Cliente):
        def stream(self, method, url, headers=None, timeout=None):
            self.urls.append(url)
            return _Stream(handler(len(self.urls), url, dict(headers or {})))

    cliente = _ClientePartes(lambda n, url: None)
    destino = tmp_path / "faixa.flac"
    await hd.download_file(
        cliente,
        _fonte_links(links),
        destino,
        max_attempts=3,
        sleep=_sem_espera,
        parts=2,
        parts_min_size=1024,
    )
    assert destino.read_bytes() == dados
    assert links[-1] >= 2  # link novo foi pedido


async def test_sonda_partes_lenta_sem_byte_volta_ao_fluxo_unico(tmp_path):
    # Devin #176: sonda 206 sem byte tem o mesmo teto de primeiro
    # byte; estourando, fluxo único com link novo recupera.
    dados = bytes(range(256)) * 64
    links = []

    class _RespostaLenta(_Resposta):
        async def aread(self):
            await asyncio.sleep(30)
            return dados[:1]

    def handler(n, url, headers):
        if url.endswith("link-1"):
            return _RespostaLenta(
                206, {"content-range": f"bytes 0-0/{len(dados)}"}, [dados[:1]]
            )
        return _Resposta(200, {"content-length": str(len(dados))}, [dados])

    class _ClienteSonda(_Cliente):
        def stream(self, method, url, headers=None, timeout=None):
            self.urls.append(url)
            return _Stream(handler(len(self.urls), url, dict(headers or {})))

    cliente = _ClienteSonda(lambda n, url: None)
    destino = tmp_path / "faixa.flac"
    inicio = time.monotonic()
    await hd.download_file(
        cliente,
        _fonte_links(links),
        destino,
        max_attempts=3,
        sleep=_sem_espera,
        parts=2,
        parts_min_size=1024,
        primeiro_byte_timeout_s=0.05,
    )
    assert time.monotonic() - inicio < 5
    assert destino.read_bytes() == dados
    assert links[-1] >= 2
