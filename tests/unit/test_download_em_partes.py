"""Download em partes (``download_parts``): faixas de bytes e voltas ao fluxo único."""

import hashlib

import httpx
import pytest

from qobuz_dl import http_download as hd

pytestmark = pytest.mark.unit

MIB = 1024 * 1024
CONTEUDO = bytes((i * 7) % 251 for i in range(9 * MIB + 123))


def _handler(*, aceita_range=True, etag='"v1"', chamadas=None, falhar_parte=None):
    """Servidor falso: 206 com Content-Range quando pedem Range."""
    falhou = {"ja": False}

    def handler(request: httpx.Request) -> httpx.Response:
        rng = request.headers.get("range")
        if chamadas is not None:
            chamadas.append(rng)
        if not rng or not aceita_range:
            return httpx.Response(
                200,
                content=CONTEUDO,
                headers={"content-length": str(len(CONTEUDO)), "etag": etag},
            )
        ini, fim = rng.removeprefix("bytes=").split("-")
        ini = int(ini)
        fim = int(fim) if fim else len(CONTEUDO) - 1
        if falhar_parte is not None and ini == falhar_parte and not falhou["ja"]:
            falhou["ja"] = True
            return httpx.Response(503)
        corpo = CONTEUDO[ini : fim + 1]
        return httpx.Response(
            206,
            content=corpo,
            headers={
                "content-range": f"bytes {ini}-{fim}/{len(CONTEUDO)}",
                "content-length": str(len(corpo)),
                "etag": etag,
            },
        )

    return handler


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
async def test_partes_montam_o_arquivo_identico(tmp_path):
    chamadas: list = []
    destino = tmp_path / "faixa.flac"
    progresso = []
    async with _client(_handler(chamadas=chamadas)) as client:
        res = await hd.download_file(
            client,
            "https://cdn.invalid/f",
            destino,
            parts=3,
            compute_sha256=True,
            on_progress=lambda b, t: progresso.append((b, t)),
        )
    assert destino.read_bytes() == CONTEUDO
    assert res.parts == 3
    assert res.size == len(CONTEUDO)
    assert res.transferred == len(CONTEUDO)  # sonda de 1 byte não conta
    assert res.size_verified is True
    assert res.sha256 == hashlib.sha256(CONTEUDO).hexdigest()
    assert progresso[-1] == (len(CONTEUDO), len(CONTEUDO))
    assert not (tmp_path / "faixa.flac.part").exists()
    # 1 sonda + 3 faixas, todas com Range
    assert len(chamadas) == 4
    assert all(c and c.startswith("bytes=") for c in chamadas)


@pytest.mark.asyncio
async def test_servidor_sem_range_volta_ao_fluxo_unico_com_aviso(tmp_path):
    destino = tmp_path / "faixa.flac"
    async with _client(_handler(aceita_range=False)) as client:
        res = await hd.download_file(client, "https://cdn.invalid/f", destino, parts=4)
    assert destino.read_bytes() == CONTEUDO
    assert res.parts == 1
    assert res.parts_note and "partes" in res.parts_note


@pytest.mark.asyncio
async def test_arquivo_pequeno_nao_usa_partes_e_nao_avisa(tmp_path):
    destino = tmp_path / "capa.jpg"
    async with _client(_handler()) as client:
        res = await hd.download_file(
            client,
            "https://cdn.invalid/f",
            destino,
            parts=4,
            parts_min_size=len(CONTEUDO) + 1,
        )
    assert destino.read_bytes() == CONTEUDO
    assert res.parts == 1
    assert res.parts_note is None


@pytest.mark.asyncio
async def test_parte_com_erro_temporario_e_repetida(tmp_path, monkeypatch):
    async def sem_espera(_s):
        return None

    monkeypatch.setattr(hd.asyncio, "sleep", sem_espera)
    destino = tmp_path / "faixa.flac"
    segunda_faixa = -(-len(CONTEUDO) // 2)
    async with _client(_handler(falhar_parte=segunda_faixa)) as client:
        res = await hd.download_file(client, "https://cdn.invalid/f", destino, parts=2)
    assert destino.read_bytes() == CONTEUDO
    assert res.parts == 2


@pytest.mark.asyncio
async def test_um_so_part_mantem_o_comportamento_antigo(tmp_path):
    chamadas: list = []
    destino = tmp_path / "faixa.flac"
    async with _client(_handler(chamadas=chamadas)) as client:
        res = await hd.download_file(client, "https://cdn.invalid/f", destino)
    assert destino.read_bytes() == CONTEUDO
    assert res.parts == 1
    assert res.transferred == len(CONTEUDO)
    assert chamadas == ["bytes=0-"]


@pytest.mark.asyncio
async def test_tamanho_esperado_diferente_levanta_erro(tmp_path):
    async with _client(_handler()) as client:
        with pytest.raises(hd.SizeMismatchError):
            await hd.download_file(
                client,
                "https://cdn.invalid/f",
                tmp_path / "x.flac",
                parts=2,
                expected_size=123,
            )
    assert not (tmp_path / "x.flac.part").exists()


def test_divide_em_faixas_cobre_tudo_sem_buracos():
    for total in (1, 2, 7, 100, 9 * MIB + 123):
        for n in (1, 2, 3, 4):
            faixas = hd._divide_em_faixas(total, n)
            assert faixas[0][0] == 0 and faixas[-1][1] == total - 1
            assert all(a[1] + 1 == b[0] for a, b in zip(faixas, faixas[1:]))
            assert len(faixas) <= n


def test_http2_ativo_so_para_clientes_marcados():
    assert hd.http2_ativo(object()) is False
    http1 = hd.make_client(http2=False)
    assert hd.http2_ativo(http1) is False
