"""Testes da fatia de desempenho (escrita, segmentos, varredura, barra).

Tudo offline e determinístico: os ganhos são medidos em
``tools/benchmark_desempenho.py``; aqui ficam os contratos de comportamento
(bytes idênticos, ordem, erro de disco, tetos) que a otimização não pode
quebrar.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
from types import SimpleNamespace

import pytest

from qobuz_dl.downloads import downloader
from qobuz_dl.playlists.playlist_links import scan_track_paths
from qobuz_dl.rede import http_download as hd

pytestmark = pytest.mark.unit


class _ArquivoContador:
    """Handle falso que conta escritas e guarda os bytes em ordem."""

    def __init__(self, falhar_na: int | None = None):
        self.escritas: list[bytes] = []
        self.falhar_na = falhar_na

    def write(self, dados: bytes) -> int:
        if self.falhar_na is not None and len(self.escritas) + 1 == self.falhar_na:
            raise OSError(28, "No space left on device")
        self.escritas.append(bytes(dados))
        return len(dados)


async def test_escritor_coalesce_pedacos_pequenos():
    fh = _ArquivoContador()
    escritor = hd._EscritorCoalescido(fh)
    pedaco = b"x" * (64 * 1024)
    for _ in range(40):  # 2,5 MiB em pedaços de 64 KiB
        await escritor.enviar(pedaco)
    await escritor.fechar()
    assert b"".join(fh.escritas) == pedaco * 40
    # Coalescido em blocos de 1 MiB (não 40 escritas).
    assert len(fh.escritas) == 3


async def test_escritor_erro_de_disco_sobe_sem_travar():
    fh = _ArquivoContador(falhar_na=1)
    escritor = hd._EscritorCoalescido(fh)
    with pytest.raises(hd.LocalDownloadIOError):
        for _ in range(200):  # enche a fila várias vezes
            await escritor.enviar(b"y" * (64 * 1024))
        await escritor.fechar()


def test_pwrite_tudo_respeita_offset(tmp_path):
    caminho = tmp_path / "partes.bin"
    fd = os.open(caminho, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o666)
    try:
        os.ftruncate(fd, 10)
        hd._pwrite_tudo(fd, b"ABC", 2)
        hd._pwrite_tudo(fd, b"XYZ", 7)
    finally:
        os.close(fd)
    assert caminho.read_bytes() == b"\x00\x00ABC\x00\x00XYZ"


def test_make_client_keepalive_alinhado_e_no_proxy_invalido(monkeypatch):
    import inspect

    assinatura = inspect.signature(hd.make_client)
    assert (
        assinatura.parameters["max_keepalive_connections"].default
        == assinatura.parameters["max_connections"].default
    )
    # NO_PROXY com [::1] derrubava a criação do cliente (InvalidURL).
    monkeypatch.setenv("NO_PROXY", "[::1]")
    monkeypatch.setenv("no_proxy", "[::1]")
    cliente = hd.make_client()
    assert cliente is not None


def test_scan_paralelo_preserva_resultado_e_ordem(tmp_path):
    for indice in range(20):
        (tmp_path / f"{indice:02d}.flac").write_bytes(b"x")
    (tmp_path / "capa.jpg").write_bytes(b"x")

    def leitor(caminho: str) -> str:
        return os.path.splitext(os.path.basename(caminho))[0]

    achados = scan_track_paths(str(tmp_path), reader=leitor)
    assert len(achados) == 20
    assert achados["07"][0].endswith("07.flac")


def test_barra_com_throttle_acumula_e_descarrega():
    class Barra:
        n = 0
        updates: list[int] = []

        def update(self, delta):
            self.updates.append(delta)
            self.n += delta

    barra = Barra()
    throttle = downloader._BarraComThrottle(barra)
    for _ in range(1000):
        throttle.somar(1024)
    # 1.000 pedaços viram pouquíssimos redraws; o total fecha no flush.
    assert len(barra.updates) <= 2
    throttle.flush()
    assert barra.n == 1000 * 1024
    assert throttle.efetivo == 1000 * 1024


def _segmento(indice: int) -> bytes:
    if indice == 1:
        return (24).to_bytes(4, "big") + b"uuid" + bytes(range(16)) + b"\x00" * 40
    return f"segmento-{indice:03d}-".encode() * 8


class _RespostaSegmento:
    status_code = 200
    headers: dict = {}

    def __init__(self, corpo: bytes, latencia: float):
        self._corpo = corpo
        self._latencia = latencia

    def raise_for_status(self):
        pass

    async def aiter_bytes(self, chunk_size=65536):
        await asyncio.sleep(self._latencia)
        yield self._corpo


async def test_segmentos_janela_deslizante_ordem_e_sem_barreira(tmp_path, monkeypatch):
    """Um segmento lento não segura as buscas seguintes (sem barreira)."""
    total = 13
    iniciados: dict[int, float] = {}
    import time as _time

    class Cliente:
        headers: dict = {}

        async def head(self, url, timeout=None):
            indice = int(url.rsplit("/", 1)[1])
            return SimpleNamespace(
                headers={"content-length": str(len(_segmento(indice)))}
            )

        @contextlib.asynccontextmanager
        async def stream(self, metodo, url, headers=None, timeout=None):
            indice = int(url.rsplit("/", 1)[1])
            iniciados[indice] = _time.monotonic()
            # Segmento 2 lento: na barreira antiga, 6+ só buscava depois dele.
            latencia = 0.60 if indice == 2 else 0.01
            yield _RespostaSegmento(_segmento(indice), latencia)

    async def remux_falso(*args, **kwargs):
        from pathlib import Path

        Path(args[-1]).write_bytes(Path(args[-6]).read_bytes())

        async def comunicar():
            return b"", b""

        return SimpleNamespace(returncode=0, communicate=comunicar)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", remux_falso)

    from qobuz_dl.auxiliares.ffmpeg import InfoFFmpeg, SondaFFmpeg

    monkeypatch.setattr(
        downloader,
        "preflight",
        lambda features=(): (
            InfoFFmpeg(caminho="/fake/ffmpeg", origem="path"),
            SondaFFmpeg(caminho="/fake/ffmpeg", versao="7.1"),
        ),
    )
    destino = str(tmp_path / "faixa.flac")
    await downloader.tqdm_download_segments(
        {
            "n_segments": total,
            "url_template": "https://cdn/seg/$SEGMENT$",
            "raw_key": bytes(16),
        },
        destino,
        "Faixa",
        session=Cliente(),
        segment_workers=4,
        progress_bar=False,
    )
    with open(destino, "rb") as fh:
        assert fh.read() == b"".join(_segmento(i) for i in range(total + 1))
    # Buscas além da primeira janela começaram antes do segmento lento
    # terminar: a ordem de início passa de 5 mesmo com o 2 demorando.
    assert max(iniciados) == total
    # O segmento 6 (janela seguinte) começou bem antes de o 2 (0,60 s)
    # acabar; folga larga para CI lento não virar flaky.
    assert iniciados[6] - iniciados[2] < 0.40


class _ArquivoEscritaCurta:
    """Grava no máximo metade por write; depois ENOSPC (disco enchendo)."""

    def __init__(self, limite: int):
        self.dados = bytearray()
        self.limite = limite

    def write(self, dados) -> int:
        if len(self.dados) >= self.limite:
            raise OSError(28, "No space left on device")
        aceitos = min(len(dados) // 2 or 1, self.limite - len(self.dados))
        self.dados.extend(bytes(dados)[:aceitos])
        return aceitos


async def test_escritor_escrita_curta_nao_trunca_silencioso():
    # Sem conferir o retorno do write, o bloco truncado era promovido.
    fh = _ArquivoEscritaCurta(limite=512 * 1024)
    escritor = hd._EscritorCoalescido(fh)
    with pytest.raises(hd.LocalDownloadIOError):
        await escritor.enviar(b"z" * (1024 * 1024))
        await escritor.fechar()
    assert len(fh.dados) == 512 * 1024


async def test_escritor_cancelamento_na_drenagem_propaga():
    import threading

    trava = threading.Event()

    class ArquivoLento:
        def write(self, dados) -> int:
            trava.wait(5)
            return len(dados)

    escritor = hd._EscritorCoalescido(ArquivoLento())
    await escritor.enviar(b"a" * (1024 * 1024))
    tarefa = asyncio.ensure_future(escritor.fechar())
    await asyncio.sleep(0.05)
    tarefa.cancel()
    trava.set()
    with pytest.raises(asyncio.CancelledError):
        await tarefa


def test_proxy_valido_preservado_com_no_proxy_malformado(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "[::1]")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.local:8080")
    monkeypatch.setenv("https_proxy", "http://proxy.local:8080")
    recebido: dict = {}

    class Fabrica:
        def __init__(self, **kwargs):
            if kwargs.get("trust_env") is not False:
                raise hd.httpx.InvalidURL("Invalid port: ':1]'")
            recebido.update(kwargs)

    hd._create_compatible_client(Fabrica, {"headers": None})
    assert recebido["trust_env"] is False
    assert recebido["proxy"] == "http://proxy.local:8080"


def test_sanitizar_no_proxy_preserva_validas():
    assert (
        hd._sanitizar_no_proxy("localhost,[::1],example.com")
        == "localhost,::1,example.com"
    )


def test_proxy_herdado_invalido_nao_impede_cliente(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "[::1]")
    monkeypatch.setenv("no_proxy", "[::1]")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.local:abc")
    monkeypatch.setenv("https_proxy", "http://proxy.local:abc")
    monkeypatch.delenv("ALL_PROXY", raising=False)
    monkeypatch.delenv("all_proxy", raising=False)
    monkeypatch.delenv("HTTP_PROXY", raising=False)
    monkeypatch.delenv("http_proxy", raising=False)
    cliente = hd.make_client()
    assert cliente is not None


def test_sanitizar_no_proxy_colchetes_so_em_ipv6():
    # "[*]" não pode virar "*": desativaria o proxy para todos os destinos.
    assert hd._sanitizar_no_proxy("[::1],[*]") == "::1"


def test_proxy_do_ambiente_precedencia_minuscula(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "proxy-antigo.local:8080")
    monkeypatch.setenv("https_proxy", "http://proxy-atual.local:8081")
    assert hd._proxy_do_ambiente() == "http://proxy-atual.local:8081"
