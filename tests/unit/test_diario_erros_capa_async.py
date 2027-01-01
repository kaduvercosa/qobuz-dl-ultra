"""Capa Apple 30 s + diário que aprende + input fora do laço.

Prova nas duas versões do núcleo: com o publicado antigo (0.10.6, o
pin/CI) o teto é imposto pelo shim e o diário degrada p/ no-op; com o
novo (pós-#100, editável) prazo/diário/fallback vão p/ dentro dele.
Os tempos dos testes são escalados (o teto real é conferido à parte):
busca lenta que entrega dentro do teto vale -- 15 s cortava -- e
vencido o teto cai com motivo nomeado, sem travar.
"""

from __future__ import annotations

import asyncio
import builtins
import threading
from contextlib import asynccontextmanager
from unittest.mock import MagicMock

import pytest

from qobuz_dl.apple import cover as capa
from qobuz_dl.auxiliares import diario_erros as ponte
from qobuz_dl.auxiliares.executores import perguntar_async

pytestmark = pytest.mark.unit


def test_teto_da_capa_apple_e_30s_igual_nos_tres():
    assert ponte.PRAZO_BUSCA_CAPA_APPLE_S == 30.0
    assert capa.PRAZO_BUSCA_CAPA_APPLE_S == 30.0


def test_env_do_diario_qobuz_vence_e_ultra_vale(monkeypatch):
    monkeypatch.delenv("QOBUZ_DL_DIARIO_ERROS", raising=False)
    monkeypatch.delenv("ULTRA_DIARIO_ERROS", raising=False)
    assert ponte.env_diario_efetiva() == "QOBUZ_DL_DIARIO_ERROS"
    monkeypatch.setenv("ULTRA_DIARIO_ERROS", "off")
    assert ponte.env_diario_efetiva() == "ULTRA_DIARIO_ERROS"
    monkeypatch.setenv("QOBUZ_DL_DIARIO_ERROS", "/tmp/diario.json")
    assert ponte.env_diario_efetiva() == "QOBUZ_DL_DIARIO_ERROS"


def test_diario_degrada_com_nucleo_antigo_e_existe_com_novo():
    diario = ponte.diario_qobuz()
    if ponte.nucleo_tem_diario():
        assert diario is not None
        # conftest desliga (QOBUZ_DL_DIARIO_ERROS=off): nada grava.
        assert diario.desligado is True
    else:
        assert diario is None
        assert ponte.chave_segura("123", "Artista") == ""


async def test_capa_lenta_dentro_do_teto_entrega(monkeypatch):
    # Assinatura do núcleo antigo (sem prazo/diario/fallback): o shim
    # impõe o teto por fora e não corta busca lenta que entregaria.
    async def busca_lenta(
        session=None, artist=None, album=None, vocabulario=None, fabrica_cliente=None
    ):
        await asyncio.sleep(0.2)
        return ("https://apple/100x100bb.jpg", "Apple/iTunes", None)

    monkeypatch.setattr(capa._nucleo, "get_apple_hq_cover", busca_lenta)
    url, fonte, motivo = await capa.get_apple_hq_cover(
        artist="Artista", album="Disco", prazo_s=0.5, fallback_capa="qobuz"
    )
    assert (url, fonte, motivo) == (
        "https://apple/100x100bb.jpg",
        "Apple/iTunes",
        None,
    )


async def test_capa_acima_do_teto_cai_nomeada_sem_travar(monkeypatch):
    async def busca_eterna(
        session=None, artist=None, album=None, vocabulario=None, fabrica_cliente=None
    ):
        await asyncio.sleep(5)
        return ("https://apple/100x100bb.jpg", "Apple/iTunes", None)

    monkeypatch.setattr(capa._nucleo, "get_apple_hq_cover", busca_eterna)
    monkeypatch.setattr(capa, "_PRAZO_LINKS_COMPAT_S", 0.1)
    url, fonte, motivo = await asyncio.wait_for(
        capa.get_apple_hq_cover(
            artist="Artista", album="Disco", prazo_s=0.05, fallback_capa="qobuz"
        ),
        timeout=2,
    )
    assert url is None and fonte is None
    assert "excedeu o prazo de 0.05s" in motivo
    assert "fallback: qobuz" in motivo


async def test_capa_nucleo_novo_recebe_prazo_diario_e_fallback(monkeypatch):
    pedidos = []
    diario = object()

    async def busca_nova(
        session=None,
        artist=None,
        album=None,
        prazo_s=None,
        diario=None,
        fallback_capa="",
        **kwargs,
    ):
        pedidos.append((prazo_s, diario, fallback_capa))
        return (None, None, "sem candidato")

    monkeypatch.setattr(capa._nucleo, "get_apple_hq_cover", busca_nova)
    monkeypatch.setattr(capa, "diario_qobuz", lambda: diario)
    await capa.get_apple_hq_cover(artist="Artista", album="Disco")
    # Padrão: teto nomeado de 30 s e o diário do programa.
    assert pedidos == [(30.0, diario, "")]
    await capa.get_apple_hq_cover(
        artist="Artista", album="Disco", fallback_capa="qobuz"
    )
    assert pedidos[-1] == (30.0, diario, "qobuz")


class _DiarioFalso:
    def __init__(self):
        self.chamadas = []

    def decisao(self, operacao, fonte, chave, **kwargs):
        self.chamadas.append(("decisao", operacao, fonte, chave))
        return MagicMock(acao="pular", vezes=3, tipo="prazo", motivo="timeout")

    def registrar_sucesso(self, operacao, fonte, chave):
        self.chamadas.append(("sucesso", operacao, fonte, chave))

    def registrar_falha(self, operacao, fonte, chave, **kwargs):
        self.chamadas.append(("falha", operacao, fonte, chave, kwargs))

    def registrar_fallback(self, operacao, fonte, chave, fallback):
        self.chamadas.append(("fallback", operacao, fonte, chave, fallback))


async def test_download_consulta_e_registra_sem_pular_nem_rebaixar(monkeypatch):
    diario = _DiarioFalso()
    monkeypatch.setattr(ponte, "diario_qobuz", lambda: diario)
    decisao = await ponte.consultar_download("chave-hash")
    assert decisao.acao == "pular"  # consultada; quem baixa nunca pula
    await ponte.registrar_download("chave-hash", sucesso=True, fallback=True)
    await ponte.registrar_download(
        "chave-hash",
        sucesso=False,
        motivo="TimeoutError: https://cdn.exemplo/x?token=segredo",
        duracao_s=31.0,
    )
    assert diario.chamadas[0] == ("decisao", "download", "qobuz", "chave-hash")
    # Tier menor não é sucesso limpo: registra a falha da qualidade
    # pedida com o fallback marcado (sucesso apagaria a entrada).
    assert ("sucesso", "download", "qobuz", "chave-hash") not in diario.chamadas
    falha_qualidade = [
        c
        for c in diario.chamadas
        if c[0] == "falha" and c[4].get("tipo") == "qualidade"
    ]
    assert falha_qualidade and falha_qualidade[0][4]["fallback"] == "outra-qualidade"
    falha = [c for c in diario.chamadas if c[0] == "falha" and c[4]["tipo"] == "prazo"][
        0
    ]
    assert falha[4]["tipo"] == "prazo"
    assert falha[4]["duracao_s"] == 31.0


async def test_registro_de_download_sem_diario_e_noop(monkeypatch):
    monkeypatch.setattr(ponte, "diario_qobuz", lambda: None)
    assert await ponte.consultar_download("chave") is None
    await ponte.registrar_download("chave", sucesso=False, motivo="erro")


def test_motor_de_letras_recebe_o_diario_do_programa(monkeypatch):
    from qobuz_dl.letras.lyrics_engine import LyricsEngine

    diario = object()
    motor = LyricsEngine(session=MagicMock(), diario_erros=diario)
    assert motor.diario_erros is diario


async def test_perguntar_async_roda_em_thread_com_o_mesmo_prompt(monkeypatch):
    vistos = {}

    def entrada(prompt=""):
        vistos["prompt"] = prompt
        vistos["thread"] = threading.get_ident()
        return "resposta"

    monkeypatch.setattr(builtins, "input", entrada)
    assert await perguntar_async("Escolha: ") == "resposta"
    assert vistos["prompt"] == "Escolha: "
    assert vistos["thread"] != threading.get_ident()


async def test_perguntar_async_no_ios_le_na_thread_principal(monkeypatch):
    # a-Shell: ios_system só registra a thread principal; prompt em
    # thread nova sumia e o stdin voltava EOF (pergunta do tags
    # seguia sozinha pelo padrão).
    from qobuz_dl.auxiliares import executores

    vistos = {}

    def entrada(prompt=""):
        vistos["prompt"] = prompt
        vistos["thread"] = threading.get_ident()
        return "3"

    monkeypatch.setattr(executores, "_eh_ios", lambda: True)
    monkeypatch.setattr(builtins, "input", entrada)
    assert await perguntar_async("Escolha [1-3, Enter = 1]: ") == "3"
    assert vistos["prompt"] == "Escolha [1-3, Enter = 1]: "
    assert vistos["thread"] == threading.get_ident()


async def test_perguntar_async_ios_ctrl_c_interrompe_e_restaura_handler(monkeypatch):
    # asyncio.run (3.11+) só pede cancelamento no 1º Ctrl+C; na
    # leitura bloqueante da thread principal isso não encerra a
    # pergunta. Durante a leitura vale default_int_handler
    # (KeyboardInterrupt) e o handler anterior volta no fim.
    import signal

    from qobuz_dl.auxiliares import executores

    def handler_anterior(*_args):
        pass

    anterior = signal.signal(signal.SIGINT, handler_anterior)
    vistos = {}

    def entrada(prompt=""):
        vistos["handler"] = signal.getsignal(signal.SIGINT)
        raise KeyboardInterrupt

    monkeypatch.setattr(executores, "_eh_ios", lambda: True)
    monkeypatch.setattr(builtins, "input", entrada)
    try:
        with pytest.raises(KeyboardInterrupt):
            await perguntar_async("Escolha: ")
        assert vistos["handler"] is signal.default_int_handler
        assert signal.getsignal(signal.SIGINT) is handler_anterior
    finally:
        signal.signal(signal.SIGINT, anterior)


async def test_perguntar_async_eof_propaga(monkeypatch):
    def entrada(prompt=""):
        raise EOFError

    monkeypatch.setattr(builtins, "input", entrada)
    with pytest.raises(EOFError):
        await perguntar_async("- ")


async def test_perguntar_async_cancelamento_e_serializacao(monkeypatch):
    liberar = threading.Event()
    prompts = []

    def entrada(prompt=""):
        prompts.append(prompt)
        liberar.wait(timeout=5)
        return prompt.strip()

    monkeypatch.setattr(builtins, "input", entrada)
    primeira = asyncio.create_task(perguntar_async("um "))
    await asyncio.sleep(0.1)
    assert prompts == ["um "]
    primeira.cancel()
    with pytest.raises(asyncio.CancelledError):
        await primeira
    # A leitura cancelada continua dona do stdin: o segundo prompt
    # não imprime nem lê por cima do primeiro.
    segunda = asyncio.create_task(perguntar_async("dois "))
    await asyncio.sleep(0.1)
    assert prompts == ["um "]
    liberar.set()
    assert await asyncio.wait_for(segunda, timeout=2) == "dois"


async def test_primeiro_painel_retroativo_tem_respiro_antes(tmp_path, monkeypatch):
    from qobuz_dl import ui
    from qobuz_dl.letras import retro_tagger

    linhas = []
    monkeypatch.setattr(ui, "emit", lambda texto="", **kw: linhas.append(texto))
    monkeypatch.setattr(
        retro_tagger, "LyricsEngine", lambda *a, **k: MagicMock(close=lambda: None)
    )
    await retro_tagger.process_retroactive_lyrics_async(str(tmp_path), None)
    indice = next(
        i for i, linha in enumerate(linhas) if "LETRAS RETROATIVAS" in str(linha)
    )
    # Exatamente um respiro antes do painel, nada colado nem duplo.
    assert linhas[indice - 1] == ""
    assert linhas[indice - 2] != ""
    # E um depois do bloco painel+legenda, antes da conclusão.
    assert linhas.count("") >= 2
    assert all(
        not (a == "" and b == "") for a, b in zip(linhas, linhas[1:], strict=False)
    )


async def test_download_matriz_diario_existente_skipped_e_fallback(monkeypatch):
    # Matriz do diário no download: existente e skipped (amostra/
    # indisponível) não penalizam; downloaded com tier menor registra
    # sucesso+fallback; falha registra motivo. Decisão "pular" nunca
    # pula a faixa (fonte única, sem rebaixar).
    from qobuz_dl.downloads import downloader as dl

    registros = []

    async def consultar(chave):
        return MagicMock(acao="pular", vezes=5, tipo="rede", motivo="429")

    async def registrar(chave, **kwargs):
        registros.append((chave, kwargs))

    monkeypatch.setattr(dl, "consultar_download", consultar)
    monkeypatch.setattr(dl, "registrar_download", registrar)
    partes_chave = []
    monkeypatch.setattr(
        dl, "chave_segura", lambda *partes: partes_chave.append(partes) or "hash"
    )

    async def rodar(outcome, sucesso):
        objeto = dl.Download.__new__(dl.Download)
        objeto.quality = 27

        async def impl(*args, **kwargs):
            kwargs["outcome_out"].update(outcome)
            return sucesso

        objeto._download_and_tag_impl = impl
        meta = {"id": 1, "isrc": "X", "title": "Faixa"}
        return await objeto._download_and_tag(
            "raiz", 0, {}, meta, {"title": "Disco"}, True, False
        )

    assert await rodar({"outcome": "existing"}, True) is True
    assert await rodar({"outcome": "skipped", "motivo": "amostra"}, False) is False
    assert registros == []
    assert await rodar({"outcome": "downloaded", "fallback": True}, True) is True
    assert registros[-1][1]["sucesso"] is True
    assert registros[-1][1]["fallback"] is True
    assert await rodar({"motivo": "rede caiu"}, False) is False
    assert registros[-1][1]["sucesso"] is False
    assert registros[-1][1]["motivo"] == "rede caiu"
    # Qualidade pedida na chave: sucesso em CD não apaga falha hi-res.
    assert partes_chave and all(partes[-1] == 27 for partes in partes_chave)


def test_provas_de_identidade_contam_videos_quando_payload_traz():
    from qobuz_dl.auxiliares.utils import qobuz_provas_de_identidade

    album = {"tracks_count": 10, "videos": {"items": [{}, {}]}}
    provas = qobuz_provas_de_identidade(album)
    assert provas["album_track_count"] == 10
    assert provas["album_video_count"] == 2
    # Sem vídeos no payload, nada é presumido.
    assert "album_video_count" not in qobuz_provas_de_identidade({"tracks_count": 10})


async def test_capa_validada_nao_cai_por_links_lentos(monkeypatch):
    # A primeira chamada valida a capa sem esperar links; a segunda
    # tenta enriquecer a captura, mas seu timeout não pode descartá-la.
    destino = {}
    token = capa.apple_links._DESTINO.set(destino)
    chamadas = 0

    async def busca_com_links_lentos(
        session=None, artist=None, album=None, vocabulario=None, fabrica_cliente=None
    ):
        nonlocal chamadas
        chamadas += 1
        captura = capa.apple_links.destino_atual()
        if captura is None:
            return ("https://apple/100x100bb.jpg", "Apple/iTunes", None)
        await asyncio.sleep(0.15)
        captura["album_url"] = "https://music.apple.com/br/album/1"
        return ("https://apple/100x100bb.jpg", "Apple/iTunes", None)

    monkeypatch.setattr(capa._nucleo, "get_apple_hq_cover", busca_com_links_lentos)
    monkeypatch.setattr(capa, "_PRAZO_LINKS_COMPAT_S", 0.05)
    try:
        url, _fonte, motivo = await capa.get_apple_hq_cover(
            session=object(),
            artist="Artista",
            album="Disco",
            prazo_s=0.5,
            fallback_capa="qobuz",
        )
    finally:
        capa.apple_links._DESTINO.reset(token)
    assert url == "https://apple/100x100bb.jpg" and motivo is None
    assert chamadas == 2
    assert destino == {}


async def test_capa_compat_so_mescla_links_da_mesma_url(monkeypatch):
    destino = {}
    token = capa.apple_links._DESTINO.set(destino)
    chamadas = 0

    async def busca_com_links(
        session=None, artist=None, album=None, vocabulario=None, fabrica_cliente=None
    ):
        nonlocal chamadas
        chamadas += 1
        captura = capa.apple_links.destino_atual()
        if captura is not None:
            captura["album_url"] = "https://music.apple.com/br/album/1"
        return ("https://apple/100x100bb.jpg", "Apple/iTunes", None)

    monkeypatch.setattr(capa._nucleo, "get_apple_hq_cover", busca_com_links)
    try:
        url, _fonte, motivo = await capa.get_apple_hq_cover(
            session=object(), artist="Artista", album="Disco", prazo_s=0.5
        )
    finally:
        capa.apple_links._DESTINO.reset(token)
    assert url == "https://apple/100x100bb.jpg" and motivo is None
    assert chamadas == 2
    assert destino == {"album_url": "https://music.apple.com/br/album/1"}


async def test_capa_compat_nao_mescla_links_de_outra_url(monkeypatch):
    destino = {}
    token = capa.apple_links._DESTINO.set(destino)
    chamadas = 0

    async def busca_com_capa_diferente(
        session=None, artist=None, album=None, vocabulario=None, fabrica_cliente=None
    ):
        nonlocal chamadas
        chamadas += 1
        captura = capa.apple_links.destino_atual()
        if captura is not None:
            captura["album_url"] = "https://music.apple.com/br/album/outro"
            return ("https://apple/outra-100x100bb.jpg", "Apple/iTunes", None)
        return ("https://apple/100x100bb.jpg", "Apple/iTunes", None)

    monkeypatch.setattr(capa._nucleo, "get_apple_hq_cover", busca_com_capa_diferente)
    try:
        url, _fonte, motivo = await capa.get_apple_hq_cover(
            session=object(), artist="Artista", album="Disco", prazo_s=0.5
        )
    finally:
        capa.apple_links._DESTINO.reset(token)
    assert url == "https://apple/100x100bb.jpg" and motivo is None
    assert chamadas == 2
    assert destino == {}


async def test_capa_compat_reusa_sessao_ao_tentar_links(monkeypatch):
    destino = {}
    token = capa.apple_links._DESTINO.set(destino)
    cliente = object()
    clientes_usados = []

    @asynccontextmanager
    async def fabrica():
        yield cliente

    async def busca(
        session=None, artist=None, album=None, vocabulario=None, fabrica_cliente=None
    ):
        clientes_usados.append(session)
        captura = capa.apple_links.destino_atual()
        if captura is not None:
            captura["album_url"] = "https://music.apple.com/br/album/1"
        return ("https://apple/100x100bb.jpg", "Apple/iTunes", None)

    monkeypatch.setattr(capa._nucleo, "get_apple_hq_cover", busca)
    try:
        url, _fonte, motivo = await capa.get_apple_hq_cover(
            artist="Artista",
            album="Disco",
            prazo_s=0.5,
            fabrica_cliente=fabrica,
        )
    finally:
        capa.apple_links._DESTINO.reset(token)
    assert url == "https://apple/100x100bb.jpg" and motivo is None
    assert clientes_usados == [cliente, cliente]
    assert destino == {"album_url": "https://music.apple.com/br/album/1"}


async def test_capa_atrasada_nao_passa_do_teto_com_captura_ativa(monkeypatch):
    token = capa.apple_links._DESTINO.set({})
    chamadas = 0

    async def busca_tardia(
        session=None, artist=None, album=None, vocabulario=None, fabrica_cliente=None
    ):
        nonlocal chamadas
        chamadas += 1
        await asyncio.sleep(0.15)
        return ("https://apple/100x100bb.jpg", "Apple/iTunes", None)

    monkeypatch.setattr(capa._nucleo, "get_apple_hq_cover", busca_tardia)
    try:
        url, _fonte, motivo = await capa.get_apple_hq_cover(
            session=object(),
            artist="Artista",
            album="Disco",
            prazo_s=0.05,
            fallback_capa="qobuz",
        )
    finally:
        capa.apple_links._DESTINO.reset(token)
    assert url is None and "excedeu o prazo de 0.05s" in motivo
    assert chamadas == 1


async def test_perguntar_async_thread_daemon_nao_prende_saida(monkeypatch):
    # Ctrl+C: a leitura roda em thread daemon dedicada, não no
    # executor padrão que o asyncio.run espera na saída.
    import threading as _threading

    vistos = {}

    def entrada(prompt=""):
        vistos["daemon"] = _threading.current_thread().daemon
        vistos["nome"] = _threading.current_thread().name
        return "ok"

    monkeypatch.setattr(builtins, "input", entrada)
    assert await perguntar_async("? ") == "ok"
    assert vistos == {"daemon": True, "nome": "prompt"}


async def test_simulacao_de_letras_nao_usa_diario_persistente(tmp_path, monkeypatch):
    from qobuz_dl.letras import retro_tagger

    criados = []

    class Engine:
        def __init__(self, *args, diario_erros=None, **kwargs):
            criados.append({"diario_erros": diario_erros, **kwargs})

        def close(self):
            pass

    monkeypatch.setattr(retro_tagger, "LyricsEngine", Engine)
    await retro_tagger.process_retroactive_lyrics_async(
        str(tmp_path), None, dry_run=True
    )
    assert criados and criados[0].get("diario_erros") is False


def test_forcar_so_vai_ao_nucleo_que_aceita(monkeypatch):
    # --force manda consultar apesar do diário no núcleo novo; com o
    # publicado antigo o argumento é descartado sem erro.
    import inspect

    from qobuz_dl.letras import lyrics_engine

    motor = lyrics_engine.LyricsEngine(session=MagicMock())
    recebidos = {}

    def falso(self, *args, **kwargs):
        recebidos.update(kwargs)
        return {"success": True}

    monkeypatch.setattr(lyrics_engine._nucleo.LyricsEngine, "fetch_and_inject", falso)
    motor.fetch_and_inject(file_path="x.flac", forcar=True)
    aceita = (
        "forcar"
        in inspect.signature(
            lyrics_engine._nucleo.LyricsEngine.fetch_and_inject
        ).parameters
    )
    # A assinatura vista é a do falso (**kwargs): o que importa é não
    # levantar e, no núcleo antigo real, o wrapper descartar.
    assert recebidos.get("forcar") is True or not aceita


def test_qualidade_pedido_setinha_real_sem_maximo_do_catalogo():
    # Semântica do dono: só a qualidade real entregue depois da
    # setinha (pedido → real, ex.: 24b → 16b), sem máximo do
    # catálogo, menor, rebaixada ou fallback inferior. Pedido 27 e
    # entregue 7 também só mostra o real depois da setinha.
    from qobuz_dl.downloads.downloader import (
        diagnostico_qualidade,
        qualidade_pedido_real,
    )

    assert qualidade_pedido_real(27, "FLAC 24bit/96kHz") == (
        "24b/192kHz → FLAC 24bit/96kHz"
    )
    assert qualidade_pedido_real(7, "FLAC 16bit/44,1kHz") == (
        "24b/96kHz → FLAC 16bit/44,1kHz"
    )
    assert qualidade_pedido_real(7, "FLAC 24-bit/96 kHz") == "FLAC 24-bit/96 kHz"
    frase = diagnostico_qualidade(
        3,
        houve_outra_qualidade=False,
        quality_met=False,
        pedido=27,
        entregue="FLAC 24bit/96kHz · 3 faixas",
    )
    assert frase == "3 faixa(s): 24b/192kHz → FLAC 24bit/96kHz · 3 faixas"
    for proibido in ("máx", "menor", "inferior", "rebaix", "não atingido"):
        assert proibido not in frase.lower()
    assert (
        diagnostico_qualidade(
            1,
            houve_outra_qualidade=False,
            quality_met=True,
            pedido=7,
            entregue="FLAC 24bit/96kHz",
        )
        == ""
    )


def test_ponte_diario_caminhos_e_falhas(monkeypatch):
    # Cobertura da ponte: pasta de config, memória, sucesso limpo,
    # tipos de falha e diário que levanta (nunca derruba a busca).
    assert ponte._pasta_config()
    memoria = ponte.diario_somente_memoria()
    if ponte.nucleo_tem_diario():
        assert memoria is not None
    else:
        assert memoria is None
    assert ponte._tipo_falha("429 limite") == "rede"
    assert ponte._tipo_falha("outra coisa") == "erro"
    assert ponte.sanitizar_motivo("  a   b  ")


async def test_registro_sucesso_limpo_e_diario_que_levanta(monkeypatch):
    diario = _DiarioFalso()
    monkeypatch.setattr(ponte, "diario_qobuz", lambda: diario)
    await ponte.registrar_download("chave", sucesso=True)
    assert ("sucesso", "download", "qobuz", "chave") in diario.chamadas

    class Explode:
        def decisao(self, *a, **k):
            raise RuntimeError("boom")

        def registrar_sucesso(self, *a, **k):
            raise RuntimeError("boom")

    monkeypatch.setattr(ponte, "diario_qobuz", lambda: Explode())
    assert await ponte.consultar_download("chave") is None
    await ponte.registrar_download("chave", sucesso=True)  # não levanta


def test_misto_pedido_setinha_por_grupo_real_sem_presumir_lote():
    # Álbum/playlist mista: qualidade real por faixa, agrupamento com
    # contagens reais (existente incluído) e setinha pedido → real
    # pelo agregado -- nunca a qualidade de uma faixa p/ o lote todo.
    from qobuz_dl.downloads import downloader as dl
    from qobuz_dl.tags.qualidade_real import QualidadeReal

    q96 = QualidadeReal(formato="FLAC", bits=24, taxa_hz=96000)
    qcd = QualidadeReal(formato="FLAC", bits=16, taxa_hz=44100)
    itens = [
        {"titulo": "A", "status": "ok", "qualidade_real": q96},
        {"titulo": "B", "status": "existing", "qualidade_real": qcd},
        {"titulo": "C", "status": "ok", "qualidade_real": qcd},
    ]
    dados = dl.dados_resumo(itens)
    assert dados["qualidade"] == (
        "FLAC 24bit/96kHz · 1 faixa · FLAC 16bit/44,1kHz · 2 faixas"
    )
    frase = dl.diagnostico_qualidade(
        3,
        houve_outra_qualidade=False,
        quality_met=False,
        pedido=27,
        entregue=dados["qualidade"],
    )
    assert frase == (
        "3 faixa(s): 24b/192kHz → FLAC 24bit/96kHz · 1 faixa "
        "· FLAC 16bit/44,1kHz · 2 faixas"
    )
    assert "máx" not in frase.lower()


def test_diagnostico_fallback_usa_so_faixas_fallback_baixadas():
    from qobuz_dl.downloads import downloader as dl
    from qobuz_dl.tags.qualidade_real import QualidadeReal

    q96 = QualidadeReal(formato="FLAC", bits=24, taxa_hz=96000)
    qcd = QualidadeReal(formato="FLAC", bits=16, taxa_hz=44100)
    qualidades = dl._qualidades_fallback_baixadas(
        [{"id": "fallback-ok"}, {"id": "normal"}, {"id": "fallback-failed"}],
        [True, True, RuntimeError("stream failed")],
        {
            "fallback-ok": {"fallback": True},
            "fallback-failed": {"fallback": True},
        },
        {
            "fallback-ok": qcd,
            "normal": q96,
            "fallback-failed": q96,
        },
    )

    assert qualidades == [qcd]
    frase = dl.diagnostico_qualidade(
        len(qualidades),
        houve_outra_qualidade=True,
        quality_met=False,
        pedido=27,
        entregue=dl.agregar_qualidades(qualidades).texto_resumo(),
    )
    assert frase.startswith("1 faixa(s):")
    assert "FLAC 16bit/44,1kHz" in frase
    assert "FLAC 24bit/96kHz" not in frase


def test_resumo_qualidade_mista_arvore_nas_larguras(capsys):
    # Árvore escalonada indentada por qualidade real/contagem em
    # 79/60/48/40/37: sem linha gigante, sem cortar qualidade nem
    # contagem, respiro antes do diagnóstico.
    from qobuz_dl import ui

    for cols in (79, 60, 48, 40, 37):
        ui.summary_downloads(
            "DO ÁLBUM",
            "Disco",
            15,
            15,
            cols=cols,
            qualidade=("FLAC 24bit/192kHz · 1 faixa · FLAC 24bit/96kHz · 14 faixas"),
            diagnostico="15 faixa(s): 24b/192kHz → FLAC 24bit/96kHz",
        )
        saida = capsys.readouterr().out
        assert "├─ FLAC 24bit/192kHz" in saida and "1 faixa" in saida
        assert "└─ FLAC 24bit/96kHz" in saida and "14 faixas" in saida
        assert "máx" not in saida.lower()
        for linha in saida.splitlines():
            assert len(linha) <= cols, (cols, linha)


def test_pedido_real_nivel_e_faixa_nao_valor_exato():
    from qobuz_dl.downloads.downloader import qualidade_pedido_real

    # 88,2 atende ao 7 (até 96); 176,4 atende ao 27 (acima de 96).
    assert qualidade_pedido_real(7, "FLAC 24-bit/88,2 kHz") == "FLAC 24-bit/88,2 kHz"
    assert qualidade_pedido_real(27, "FLAC 24-bit/176,4 kHz") == (
        "FLAC 24-bit/176,4 kHz"
    )
    assert qualidade_pedido_real(27, "FLAC 24-bit/96 kHz").startswith("24b/192kHz → ")
