"""Capas em playlist/lote: viram notas curtas na linha "Em Progresso".

Em playlist/lote várias faixas rodam ao mesmo tempo, e linhas de capa próprias
se misturariam com as das outras faixas. Com `notas` (lista), a função não
escreve linhas de capa: acrescenta notas ("capa Apple (HQ)", "capa já
baixada", "sem capa") e o chamador as põe na linha de progresso da faixa.
Sem `notas` (álbum e faixa avulsa) as linhas continuam como sempre.
"""

import pytest

from qobuz_dl import downloader, ui

pytestmark = pytest.mark.unit


@pytest.fixture
def saida(monkeypatch):
    linhas = []

    def _sem_terminal(fd=None):
        raise OSError("sem terminal")

    monkeypatch.setattr(ui.os, "get_terminal_size", _sem_terminal)
    monkeypatch.setenv("COLUMNS", "100")
    ui.configure(color=False, unicode=True)
    monkeypatch.setattr(
        ui, "_write_locked", lambda texto, end: linhas.append(str(texto))
    )
    return linhas


@pytest.fixture
def fontes(monkeypatch):
    """Apple achando (ou não) a capa; Qobuz devolve bytes (ou nada)."""
    estado = {"apple": True, "qobuz": True}

    async def fake_apple(*args, **kwargs):
        return b"APPLE" if estado["apple"] else None

    async def fake_qobuz(*args, **kwargs):
        return b"QOBUZ" if estado["qobuz"] else None

    monkeypatch.setattr(downloader, "_try_apple_cover_bytes", fake_apple)
    monkeypatch.setattr(downloader, "_fetch_qobuz_cover_bytes", fake_qobuz)
    monkeypatch.setattr(downloader, "_resolve_art_url", lambda item, size: "mesma-url")
    return estado


async def _capas(tmp_path, *, salvar=True, notas=None):
    return await downloader._get_cover_and_embed(
        {},
        str(tmp_path),
        save_cover=salvar,
        embed_art=True,
        saved_name="cover.jpg",
        embed_name=".embed_123.jpg",
        saved_art_size="large",
        embedded_art_size="large",
        notas=notas,
    )


# ------------------------------------------------ sem notas: álbum / faixa avulsa
async def test_sem_notas_mantem_as_linhas_de_capa(tmp_path, saida, fontes):
    await _capas(tmp_path)
    assert saida == [
        "[+] Capa salva   cover.jpg · Apple (HQ)",
        "[+] Capa de embed   .embed_123.jpg · Apple (HQ)",
    ]


async def test_sem_notas_reaproveitar_cover_nao_usa_emoji(tmp_path, saida, fontes):
    fontes["apple"] = False  # fallback da Qobuz, com a mesma URL
    await _capas(tmp_path)
    assert saida[-1] == "[+] Capa de embed   reaproveitada de cover.jpg"
    assert "🌁" not in "".join(saida)


# ------------------------------------------------ com notas: playlist / lote
async def test_com_notas_nao_escreve_linhas_de_capa(tmp_path, saida, fontes):
    notas = []
    await _capas(tmp_path, salvar=False, notas=notas)
    assert saida == []
    assert notas == ["capa Apple (HQ)"]


async def test_com_notas_capa_salva_e_embed_geram_a_mesma_nota(tmp_path, saida, fontes):
    notas = []
    await _capas(tmp_path, notas=notas)
    assert saida == []
    assert set(notas) == {"capa Apple (HQ)"}


async def test_com_notas_fallback_qobuz(tmp_path, saida, fontes):
    fontes["apple"] = False
    notas = []
    await _capas(tmp_path, notas=notas)
    assert saida == []
    assert set(notas) == {"capa Qobuz"}


async def test_com_notas_embed_ja_baixado(tmp_path, saida, fontes):
    (tmp_path / ".embed_123.jpg").write_bytes(b"x")
    notas = []
    await _capas(tmp_path, salvar=False, notas=notas)
    assert saida == []
    assert notas == ["capa já baixada"]


async def test_com_notas_sem_nenhuma_fonte(tmp_path, saida, fontes):
    fontes["apple"] = False
    fontes["qobuz"] = False
    notas = []
    await _capas(tmp_path, salvar=False, notas=notas)
    assert saida == []
    assert notas == ["sem capa"]


# ------------------------------------------------ cauda da linha "Em Progresso"
def test_progress_tail_junta_tamanho_e_nota(monkeypatch):
    ui.configure(unicode=True)
    monkeypatch.setitem(downloader._PROGRESS_NOTES, "[01] Faixa", "capa Apple (HQ)")
    assert downloader._progress_tail("[01] Faixa", 32.4) == "32.4 MB · capa Apple (HQ)"
    assert downloader._progress_tail("[01] Faixa") == "capa Apple (HQ)"


def test_progress_tail_sem_nota_so_tem_o_tamanho():
    ui.configure(unicode=True)
    assert downloader._progress_tail("[99] Sem nota", 10.0) == "10.0 MB"
    assert downloader._progress_tail("[99] Sem nota") == ""


async def test_playlist_mesmo_album_avisa_reuso_uma_vez(
    tmp_path, saida, fontes, monkeypatch
):
    """Álbum na playlist: busca 1x, avisa o reuso 1x, sem nota por faixa."""
    chamadas = {"apple": 0}
    original = downloader._try_apple_cover_bytes

    async def contando(*args, **kwargs):
        chamadas["apple"] += 1
        return await original(*args, **kwargs)

    monkeypatch.setattr(downloader, "_try_apple_cover_bytes", contando)
    cache = {}
    notas_por_faixa = []
    for i in range(3):
        notas = []
        pasta = tmp_path / f"faixa{i}"
        pasta.mkdir()
        await downloader._get_cover_and_embed(
            {},
            str(pasta),
            save_cover=False,
            embed_art=True,
            saved_name="cover.jpg",
            embed_name=f".embed_{i}.jpg",
            saved_art_size="large",
            embedded_art_size="large",
            notas=notas,
            cache=cache,
            chave_cache="album-1",
        )
        notas_por_faixa.append(notas)
    assert chamadas["apple"] == 1
    assert notas_por_faixa == [
        ["capa Apple (HQ)"],
        ["capa reutilizada do álbum · Apple (HQ)"],
        [],
    ]


async def test_album_cacheado_avisa_capa_reutilizada(tmp_path, saida, fontes):
    cache = {"album-1": {"bytes": 5, "em_voo": 0, "itens": {"apple": b"APPLE"}}}
    await downloader._get_cover_and_embed(
        {},
        str(tmp_path),
        save_cover=True,
        embed_art=True,
        saved_name="cover.jpg",
        embed_name=".embed_1.jpg",
        saved_art_size="large",
        embedded_art_size="large",
        cache=cache,
        chave_cache="album-1",
    )
    assert saida == ["[+] Capa reutilizada do álbum   cover.jpg · Apple (HQ)"]


async def _faixas_playlist(tmp_path, chaves, cache=None):
    """Faixas sequenciais de playlist (só embed), notas por faixa."""
    cache = {} if cache is None else cache
    notas_por_faixa = []
    for i, chave in enumerate(chaves):
        notas = []
        pasta = tmp_path / f"faixa{i}"
        pasta.mkdir()
        await downloader._get_cover_and_embed(
            {},
            str(pasta),
            save_cover=False,
            embed_art=True,
            saved_name="cover.jpg",
            embed_name=f".embed_{i}.jpg",
            saved_art_size="large",
            embedded_art_size="large",
            notas=notas,
            cache=cache,
            chave_cache=chave,
        )
        notas_por_faixa.append(notas)
    return notas_por_faixa


def _contando(monkeypatch, fontes):
    chamadas = {"apple": 0, "qobuz": 0}
    apple_original = downloader._try_apple_cover_bytes
    qobuz_original = downloader._fetch_qobuz_cover_bytes

    async def apple(*args, **kwargs):
        chamadas["apple"] += 1
        return await apple_original(*args, **kwargs)

    async def qobuz(*args, **kwargs):
        chamadas["qobuz"] += 1
        return await qobuz_original(*args, **kwargs)

    monkeypatch.setattr(downloader, "_try_apple_cover_bytes", apple)
    monkeypatch.setattr(downloader, "_fetch_qobuz_cover_bytes", qobuz)
    return chamadas


async def test_playlist_intercalada_busca_uma_vez_por_album(
    tmp_path, saida, fontes, monkeypatch
):
    """A B A B C A sequencial: 3 buscas Apple, reuso avisado 1x por álbum."""
    chamadas = _contando(monkeypatch, fontes)
    notas = await _faixas_playlist(tmp_path, ["A", "B", "A", "B", "C", "A"])
    assert chamadas == {"apple": 3, "qobuz": 0}
    assert notas == [
        ["capa Apple (HQ)"],
        ["capa Apple (HQ)"],
        ["capa reutilizada do álbum · Apple (HQ)"],
        ["capa reutilizada do álbum · Apple (HQ)"],
        ["capa Apple (HQ)"],
        [],
    ]


async def test_playlist_muitos_albuns_intercalados_continua_agrupando(
    tmp_path, saida, fontes, monkeypatch
):
    """12 álbuns intercalados x2: 12 buscas, não 24 (teto de álbuns alto)."""
    chamadas = _contando(monkeypatch, fontes)
    await _faixas_playlist(tmp_path, [str(i % 12) for i in range(24)])
    assert chamadas == {"apple": 12, "qobuz": 0}


async def test_fallback_decidido_nao_rebusca_apple_por_faixa(
    tmp_path, saida, fontes, monkeypatch
):
    """Apple sem o álbum + Qobuz entregando: decisão fica p/ o lote."""
    fontes["apple"] = False
    chamadas = _contando(monkeypatch, fontes)
    notas = await _faixas_playlist(tmp_path, ["A", "A", "A"])
    assert chamadas == {"apple": 1, "qobuz": 1}
    assert notas == [["capa Qobuz"], ["capa reutilizada do álbum · Qobuz"], []]


async def test_sem_capa_avisa_uma_vez_por_album(tmp_path, saida, fontes, monkeypatch):
    """Nenhuma fonte: nota única; busca repete (falha pode ser transitória)."""
    fontes["apple"] = False
    fontes["qobuz"] = False
    chamadas = _contando(monkeypatch, fontes)
    notas = await _faixas_playlist(tmp_path, ["A", "A", "A"])
    assert notas == [["sem capa"], [], []]
    assert chamadas == {"apple": 3, "qobuz": 3}


async def test_faixa_avulsa_busca_so_a_dela(tmp_path, saida, fontes, monkeypatch):
    chamadas = _contando(monkeypatch, fontes)
    notas = await _faixas_playlist(tmp_path, ["A"])
    assert chamadas == {"apple": 1, "qobuz": 0}
    assert notas == [["capa Apple (HQ)"]]


async def test_segundo_isrc_pode_confirmar_apple_apos_negativa(
    tmp_path, saida, fontes, monkeypatch
):
    """Negativa do 1º ISRC não bloqueia o 2º: ele pode achar a Apple."""
    buscas = []

    async def apple_por_isrc(session, **kwargs):
        buscas.append(kwargs.get("isrc"))
        return b"APPLE" if kwargs.get("isrc") == "ISRC2" else None

    monkeypatch.setattr(downloader, "_try_apple_cover_bytes", apple_por_isrc)
    cache = {}
    resultados = []
    for i, isrc in enumerate(["ISRC1", "ISRC2", "ISRC3"]):
        notas = []
        pasta = tmp_path / f"faixa{i}"
        pasta.mkdir()
        resultados.append(
            await downloader._get_cover_and_embed(
                {},
                str(pasta),
                save_cover=False,
                embed_art=True,
                saved_name="cover.jpg",
                embed_name=f".embed_{i}.jpg",
                saved_art_size="large",
                embedded_art_size="large",
                notas=notas,
                cache=cache,
                chave_cache="A",
                isrc=isrc,
                track_title=f"Faixa {i}",
            )
        )
    assert buscas == ["ISRC1", "ISRC2"]
    assert resultados[0] == downloader.COVER_SOURCE_QOBUZ_LABEL
    assert resultados[1] == downloader.COVER_SOURCE_APPLE_LABEL
    # 3ª faixa reusa a capa Apple já cacheada, sem nova busca.
    assert resultados[2] == downloader.COVER_SOURCE_APPLE_LABEL
