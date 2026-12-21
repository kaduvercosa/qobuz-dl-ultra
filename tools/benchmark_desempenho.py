"""Benchmark offline reproduzível do desempenho (sem rede nem conta real).

Uso: ``python tools/benchmark_desempenho.py [--rodadas 3]``

Mede pelo código real, com latência simulada e mediana das rodadas:

1. Fluxo único: 16 MiB em pedaços de 16 KiB (escrita coalescida × chunk a
   chunk aguardado em série).
2. Segmentos: 26 segmentos, janela 4, um segmento lento a cada janela
   (janela deslizante × barreira de janela), ordem conferida byte a byte.
3. Partes: 16 MiB em 4 conexões, pedaços de 16 KiB (``os.pwrite``).
4. Pool pesado: 12 tarefas de 50 ms pedidas com ``max_workers=3``.
5. Letras do Qobuz (original + tradução): em série × em paralelo, com
   150 ms de latência simulada por busca (modelo do desenho do pós).
6. Keepalive padrão do cliente (só imprime os limites, sem medir tempo).
7. Varredura de pasta: 240 arquivos, leitor de tag com 2 ms simulados
   (leitura paralela × serial) e ``audio_bytes`` na mesma pasta.
8. Barra de progresso: atualizações (redraw) para 2.000 pedaços.
9. Capa em playlist: 12 faixas de 3 álbuns, busca Apple simulada de 50 ms
   (cache por álbum × busca por faixa, o desenho antigo).
10. ``get_track_url``: 8 pedidos idênticos simultâneos (dedup em voo).
11. Cliente HTTP compartilhado do lote: 12 itens, quantos clientes nascem.
12. HEAD segmentado: quantos HEADs para 200 segmentos (amostra × todos).
13. Histórico SQLite: 50 faixas em série × ``registrar_lote``.

São tetos do desenho com latência simulada, não promessa em rede real:
no CDN quem manda é banda/latência e o limitador da API; no a-Shell,
disco e CPU do aparelho.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import inspect
import re
import statistics
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from qobuz_dl.api.qopy import Client  # noqa: E402
from qobuz_dl.biblioteca import historico  # noqa: E402
from qobuz_dl.downloads import downloader, executors  # noqa: E402
from qobuz_dl.downloads.download_utils import audio_bytes  # noqa: E402
from qobuz_dl.playlists.playlist_links import scan_track_paths  # noqa: E402
from qobuz_dl.rede import http_download  # noqa: E402

DADOS = bytes(range(256)) * (16 * 1024 * 1024 // 256)  # 16 MiB determinísticos


class _Resposta:
    """Resposta falsa mínima: status, headers e stream de pedaços."""

    def __init__(
        self,
        corpo: bytes,
        *,
        status: int,
        headers: dict,
        pedaco: int,
        latencia: float = 0.0,
    ):
        self.status_code = status
        self.headers = headers
        self._corpo = corpo
        self._pedaco = pedaco
        self._latencia = latencia

    @property
    def stream(self):
        async def _gerar():
            for inicio in range(0, len(self._corpo), self._pedaco):
                if self._latencia:
                    await asyncio.sleep(self._latencia)
                yield self._corpo[inicio : inicio + self._pedaco]

        return _gerar()

    async def aread(self) -> bytes:
        return self._corpo

    async def aiter_bytes(self, chunk_size: int = 65536):
        for inicio in range(0, len(self._corpo), self._pedaco):
            if self._latencia:
                await asyncio.sleep(self._latencia)
            yield self._corpo[inicio : inicio + self._pedaco]

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _ClienteFaixas:
    """Cliente falso que honra Range sobre ``DADOS`` (fluxo único e partes)."""

    def __init__(self, pedaco: int = 16 * 1024, latencia: float = 0.0):
        self.pedaco = pedaco
        self.latencia = latencia
        self.headers: dict = {}

    @contextlib.asynccontextmanager
    async def stream(self, metodo, url, headers=None, timeout=None):
        faixa = (headers or {}).get("Range", "")
        casamento = re.match(r"bytes=(\d+)-(\d*)", faixa)
        if casamento:
            inicio = int(casamento.group(1))
            fim = int(casamento.group(2)) if casamento.group(2) else len(DADOS) - 1
            corpo = DADOS[inicio : fim + 1]
            yield _Resposta(
                corpo,
                status=206,
                headers={
                    "content-range": f"bytes {inicio}-{fim}/{len(DADOS)}",
                    "content-length": str(len(corpo)),
                },
                pedaco=self.pedaco,
                latencia=self.latencia,
            )
        else:
            yield _Resposta(
                DADOS,
                status=200,
                headers={"content-length": str(len(DADOS))},
                pedaco=self.pedaco,
                latencia=self.latencia,
            )


async def _medir_fluxo(parts: int) -> float:
    cliente = _ClienteFaixas()
    with tempfile.TemporaryDirectory() as pasta:
        destino = str(Path(pasta) / "faixa.flac")
        inicio = time.perf_counter()
        resultado = await http_download.download_file(
            cliente,  # type: ignore[arg-type]
            "https://cdn/faixa.flac",
            destino,
            parts=parts,
            parts_min_size=1024,
            backoff_base=0,
        )
        decorrido = time.perf_counter() - inicio
        if Path(destino).read_bytes() != DADOS or resultado.size != len(DADOS):
            raise AssertionError("fluxo gravou bytes diferentes do esperado")
    return decorrido


def _segmento(indice: int) -> bytes:
    """Segmento sintético; o 1 carrega a caixa uuid que o código procura."""
    if indice == 1:
        caixa = (24).to_bytes(4, "big") + b"uuid" + bytes(range(16))
        return caixa + b"\x00" * 40
    return f"segmento-{indice:03d}-".encode() * 8


class _ClienteSegmentos:
    """HEAD com tamanhos e GET com latência desigual (1 lento por janela)."""

    def __init__(self, total: int):
        self.total = total
        self.headers: dict = {}

    async def head(self, url, timeout=None):
        indice = int(url.rsplit("/", 1)[1])
        return SimpleNamespace(headers={"content-length": str(len(_segmento(indice)))})

    @contextlib.asynccontextmanager
    async def stream(self, metodo, url, headers=None, timeout=None):
        indice = int(url.rsplit("/", 1)[1])
        # Lento no começo de cada janela de 4 (2, 6, 10, ...): é o caso
        # que a barreira de janela paga inteiro e a deslizante não.
        latencia = 0.20 if indice >= 2 and (indice - 2) % 4 == 0 else 0.02
        yield _Resposta(
            _segmento(indice), status=200, headers={}, pedaco=4096, latencia=latencia
        )


async def _medir_segmentos() -> float:
    total = 25  # segmentos 0..25 (0 e 1 são sequenciais por desenho)
    esperado = b"".join(_segmento(i) for i in range(total + 1))
    # Remux falso: copia o temporário para a saída (sem ffmpeg no benchmark).
    original = asyncio.create_subprocess_exec

    async def _remux_falso(*args, **kwargs):
        Path(args[-1]).write_bytes(Path(args[-6]).read_bytes())
        return SimpleNamespace(returncode=0, communicate=lambda: _comunicar())

    async def _comunicar():
        return b"", b""

    asyncio.create_subprocess_exec = _remux_falso  # type: ignore[misc]
    try:
        with tempfile.TemporaryDirectory() as pasta:
            destino = str(Path(pasta) / "faixa.flac")
            inicio = time.perf_counter()
            await downloader.tqdm_download_segments(
                {
                    "n_segments": total,
                    "url_template": "https://cdn/seg/$SEGMENT$",
                    "raw_key": bytes(16),
                },
                destino,
                "Faixa",
                session=_ClienteSegmentos(total),
                segment_workers=4,
                progress_bar=False,
            )
            decorrido = time.perf_counter() - inicio
            if Path(destino).read_bytes() != esperado:
                raise AssertionError("segmentos gravados fora de ordem")
    finally:
        asyncio.create_subprocess_exec = original  # type: ignore[misc]
    return decorrido


async def _medir_pool_pesado() -> float:
    loop = asyncio.get_running_loop()
    pool = executors.heavy_executor(3)
    inicio = time.perf_counter()
    await asyncio.gather(
        *(loop.run_in_executor(pool, time.sleep, 0.05) for _ in range(12))
    )
    return time.perf_counter() - inicio


async def _medir_letras(paralelo: bool) -> float:
    """Original + tradução com 150 ms cada: série × paralelo (desenho do pós)."""

    async def _busca() -> None:
        await asyncio.sleep(0.15)

    inicio = time.perf_counter()
    if paralelo:
        await asyncio.gather(_busca(), _busca())
    else:
        await _busca()
        await _busca()
    return time.perf_counter() - inicio


def _medir_varredura() -> tuple[float, float]:
    with tempfile.TemporaryDirectory() as pasta:
        for indice in range(240):
            Path(pasta, f"{indice:03d}.flac").write_bytes(b"x" * 1024)

        def _leitor(caminho: str) -> str:
            time.sleep(0.002)  # tag em disco lento (iCloud/a-Shell)
            return Path(caminho).stem

        inicio = time.perf_counter()
        achados = scan_track_paths(pasta, reader=_leitor)
        tempo_scan = time.perf_counter() - inicio
        if len(achados) != 240:
            raise AssertionError("varredura perdeu arquivos")
        inicio = time.perf_counter()
        total = audio_bytes(pasta)
        tempo_bytes = time.perf_counter() - inicio
        if total != 240 * 1024:
            raise AssertionError("audio_bytes somou errado")
    return tempo_scan, tempo_bytes


async def _medir_barra() -> int:
    """Conta redraws da barra para 2.000 pedaços de 1 KiB."""
    atualizacoes = [0]

    class _BarraFalsa:
        def __init__(self, **kwargs):
            self.total = kwargs.get("total", 0)
            self.n = 0

        def update(self, delta=1):
            atualizacoes[0] += 1
            self.n += delta

        def close(self):
            pass

    dados = b"y" * (2000 * 1024)

    class _ClienteBarra:
        headers: dict = {}

        @contextlib.asynccontextmanager
        async def stream(self, metodo, url, headers=None, timeout=None):
            yield _Resposta(
                dados,
                status=200,
                headers={"content-length": str(len(dados))},
                pedaco=1024,
            )

    tqdm_original = downloader.tqdm
    downloader.tqdm = _BarraFalsa  # type: ignore[misc]
    try:
        with tempfile.TemporaryDirectory() as pasta:
            await downloader.tqdm_download(
                "https://cdn/faixa.flac",
                str(Path(pasta) / "faixa.flac"),
                "Faixa",
                session=_ClienteBarra(),
            )
    finally:
        downloader.tqdm = tqdm_original  # type: ignore[misc]
    return atualizacoes[0]


async def _medir_capa_playlist(com_cache: bool) -> tuple[float, int]:
    """12 faixas/3 álbuns em paralelo; busca Apple falsa de 50 ms."""
    buscas = [0]
    original = downloader._try_apple_cover_bytes

    async def _apple_falsa(session, **kwargs):
        buscas[0] += 1
        await asyncio.sleep(0.05)
        return b"\xff\xd8" + b"capa" * 64

    downloader._try_apple_cover_bytes = _apple_falsa  # type: ignore[misc]
    try:
        with tempfile.TemporaryDirectory() as pasta:
            cache: dict = {}
            inicio = time.perf_counter()
            await asyncio.gather(
                *(
                    downloader._get_cover_and_embed(
                        "https://cdn/capa.jpg",
                        pasta,
                        save_cover=False,
                        embed_art=True,
                        embed_name=f".embed_{faixa}.jpg",
                        saved_name="cover.jpg",
                        saved_art_size="org",
                        embedded_art_size="org",
                        session=None,
                        artist="Artista",
                        album=f"Álbum {faixa // 4}",
                        cache=cache if com_cache else None,
                        chave_cache=str(faixa // 4) if com_cache else None,
                    )
                    for faixa in range(12)
                )
            )
            return time.perf_counter() - inicio, buscas[0]
    finally:
        downloader._try_apple_cover_bytes = original  # type: ignore[misc]


async def _medir_dedup_track_url() -> tuple[float, int]:
    cliente = Client()
    chamadas = [0]

    async def _sem_dedup(id, fmt_id, force_segments=False):
        chamadas[0] += 1
        await asyncio.sleep(0.05)
        return {"url": "https://cdn/faixa.flac"}

    cliente._get_track_url_sem_dedup = _sem_dedup  # type: ignore[method-assign]
    inicio = time.perf_counter()
    await asyncio.gather(*(cliente.get_track_url(1, 27) for _ in range(8)))
    return time.perf_counter() - inicio, chamadas[0]


async def _medir_cliente_compartilhado() -> int:
    criados = [0]

    def _fabrica(**kwargs):
        criados[0] += 1
        return SimpleNamespace(is_closed=False, aclose=lambda: _fechar(), headers={})

    async def _fechar():
        return None

    adquiridos = [
        http_download.adquirir_cliente_compartilhado(
            headers={"User-Agent": "benchmark"}, fabrica=_fabrica
        )
        for _ in range(12)
    ]
    for cliente, _compartilhado in adquiridos:
        await http_download.liberar_cliente_compartilhado(cliente)
    return criados[0]


def _medir_sqlite_lote() -> tuple[float, float]:
    registros = [
        (str(i), "ISRC", f"Faixa {i}", "Artista", "FLAC", 24, 96, "/musica")
        for i in range(50)
    ]
    with tempfile.TemporaryDirectory() as pasta:
        inicio = time.perf_counter()
        for registro in registros:
            historico.registrar(str(Path(pasta) / "serie.db"), *registro)
        serie = time.perf_counter() - inicio
        inicio = time.perf_counter()
        historico.registrar_lote(str(Path(pasta) / "lote.db"), registros)
        lote = time.perf_counter() - inicio
    return serie, lote


async def _principal(rodadas: int) -> None:
    async def _mediana(funcao) -> float:
        return statistics.median([await funcao() for _ in range(rodadas)])

    print(f"fluxo único 16 MiB/16 KiB: {await _mediana(lambda: _medir_fluxo(1)):.3f} s")
    print(f"partes x4 16 MiB/16 KiB:   {await _mediana(lambda: _medir_fluxo(4)):.3f} s")
    print(f"segmentos janela 4:        {await _mediana(_medir_segmentos):.3f} s")
    print(
        f"pool pesado (12x50 ms):    {await _mediana(_medir_pool_pesado):.3f} s "
        f"(threads={executors.heavy_executor_workers()})"
    )
    serie = await _mediana(lambda: _medir_letras(False))
    paralelo = await _mediana(lambda: _medir_letras(True))
    print(f"letras série/paralelo:     {serie:.3f} s / {paralelo:.3f} s (modelo)")
    assinatura = inspect.signature(http_download.make_client)
    print(
        "keepalive padrão:          "
        f"{assinatura.parameters['max_keepalive_connections'].default} de "
        f"{assinatura.parameters['max_connections'].default} conexões"
    )
    scans = [_medir_varredura() for _ in range(rodadas)]
    print(
        f"varredura 240 arquivos:    {statistics.median(s for s, _ in scans):.3f} s "
        f"(audio_bytes {statistics.median(b for _, b in scans) * 1000:.1f} ms)"
    )
    print(f"redraws da barra:          {await _medir_barra()} para 2.000 pedaços")
    capa_cache = [await _medir_capa_playlist(True) for _ in range(rodadas)]
    capa_sem = [await _medir_capa_playlist(False) for _ in range(rodadas)]
    print(
        "capa playlist 12fx/3álbuns: "
        f"{statistics.median(s for s, _ in capa_sem):.3f} s/{capa_sem[0][1]} buscas "
        f"-> {statistics.median(s for s, _ in capa_cache):.3f} s/"
        f"{capa_cache[0][1]} buscas (cache por álbum)"
    )
    dedup = [await _medir_dedup_track_url() for _ in range(rodadas)]
    print(
        "get_track_url 8x iguais:   "
        f"{statistics.median(s for s, _ in dedup):.3f} s, {dedup[0][1]} chamada(s) à API"
    )
    print(
        "cliente do lote (12 itens): "
        f"{await _medir_cliente_compartilhado()} cliente(s) criado(s), "
        f"tetos de executores {executors.tetos_executores()}"
    )
    amostra = downloader._segmentos_para_amostrar(200)
    print(
        f"HEAD segmentado (200 seg): {len(amostra)} HEADs amostrados "
        "(antes: 201, todos antes do primeiro byte)"
    )
    sqlites = [_medir_sqlite_lote() for _ in range(rodadas)]
    print(
        "histórico SQLite 50 faixas: "
        f"{statistics.median(s for s, _ in sqlites):.3f} s em série -> "
        f"{statistics.median(l for _, l in sqlites):.3f} s em lote"
    )


if __name__ == "__main__":
    analisador = argparse.ArgumentParser(description=__doc__)
    analisador.add_argument("--rodadas", type=int, default=3)
    argumentos = analisador.parse_args()
    asyncio.run(_principal(max(1, argumentos.rodadas)))
