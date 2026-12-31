"""Regressão: resultado do Atalho é SÓ o resumo total da fila.

Foto do Eduardo (2026-12-24): faixa avulsa pelo Atalho/Long Command
devolvia linhas de barra tqdm (0%...100%, tamanhos/tempos) antes do
resumo. Regra dele: "deveria aparecer só o resumo total da fila,
independente dos tipos de conteúdo que foram baixados". Estes testes
capturam stdout+stderr finais (o que o Long Command devolve) em
faixa/álbum/playlist/vídeo, sequencial/paralelo, sucesso/parcial/
falha/retry, portas e delegado -- barra, aviso, erro e log
intermediários não vazam; terminal normal continua com barra.
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import pytest

from qobuz_dl import atalho, events, fila, ui
from qobuz_dl.downloads import downloader as dl

pytestmark = pytest.mark.unit

BARRA = "⬇️: 100%|██████████| 30.0MiB/30.0MiB [00:03<00:00]"


@pytest.fixture(autouse=True)
def _ambiente(monkeypatch, tmp_path):
    monkeypatch.setenv("ULTRA_DL_FILA_DIR", str(tmp_path / "fila-unica"))
    monkeypatch.setenv("NO_COLOR", "1")
    for variavel in (
        "QOBUZ_DL_ATALHO",
        "ULTRA_DL_FILA_SESSAO",
        "ULTRA_DL_FILA_POSICAO",
        "ULTRA_DL_FILA_RESULTADO",
    ):
        monkeypatch.delenv(variavel, raising=False)
    ui.redefinir_estado()
    yield
    events.reiniciar()
    ui.redefinir_estado()
    ui.configure(quiet=False, verbose=False, color=None)


def _sem_vazamento(saida) -> None:
    junto = saida.out + saida.err
    assert "%|" not in junto, f"barra tqdm no resultado: {junto!r}"
    assert "MiB" not in junto, f"tamanho da barra no resultado: {junto!r}"
    assert "Reconectando" not in junto
    assert "log intermediário" not in junto
    assert "\x1b" not in junto
    assert saida.err == "", f"stderr no resultado: {saida.err!r}"


def _download_falso(monkeypatch):
    async def falso(http, url, fname, **kwargs):
        for baixado in (0, 512, 1024, 2048):
            kwargs["on_progress"](baixado, 2048)
        return SimpleNamespace(size=2048, transferred=2048, parts=1, parts_note="")

    monkeypatch.setattr(dl, "download_file", falso)


def _rodar_faixa(paralelo: bool = False):
    return asyncio.run(
        dl.tqdm_download(
            "https://exemplo/faixa.flac",
            "/tmp/faixa-teste.flac",
            "Artista — Faixa",
            is_parallel=paralelo,
            session=object(),
            progress_bar=True,
        )
    )


# --- a foto: faixa avulsa sequencial ----------------------------------------


def test_faixa_avulsa_sequencial_so_resumo(monkeypatch, capsys):
    _download_falso(monkeypatch)
    ui.configure(quiet=True, color=False)
    modo = atalho.Atalho(executar=lambda c: 0, silenciar_saida=True)
    events.assinar(modo.ao_evento)
    modo.iniciar()
    try:
        _rodar_faixa()
        ui.warn("Reconectando segmento 3. Tentativa 2/5")
        ui.error("algo intermediário falhou")
        logging.getLogger("teste").warning("log intermediário")
        events.lancamento_iniciado("/tmp/Disco", "faixa", "Faixa", "Artista", "1", 1)
        events.faixa("/tmp/Disco", 1, "1", "Faixa", "Artista", "concluido")
        events.lancamento_concluido(
            "/tmp/Disco",
            True,
            {
                "tipo": "faixa",
                "identificacao": {"titulo": "Faixa", "artista": "Artista"},
                "progresso": {
                    "resumo": {
                        "total": 1,
                        "concluidas": 1,
                        "puladas": 0,
                        "falhas": 0,
                        "pendentes": 0,
                    }
                },
            },
        )
    finally:
        events.desassinar(modo.ao_evento)
    modo.finalizar(True)
    saida = capsys.readouterr()
    _sem_vazamento(saida)
    assert "algo intermediário" not in saida.out
    assert saida.out.startswith("Concluído · 1 faixa")
    assert "[ FAIXA ]" in saida.out
    assert "✓ Artista — Faixa" in saida.out
    assert "✓ 1 faixa" not in saida.out


@pytest.mark.parametrize("paralelo", [False, True])
def test_barra_desligada_quiet_e_atalho(monkeypatch, capsys, paralelo):
    _download_falso(monkeypatch)
    for kwargs in ({"quiet": True}, {"quiet": True, "atalho": True}):
        ui.redefinir_estado()
        ui.configure(color=False, **kwargs)
        _rodar_faixa(paralelo=paralelo)
        saida = capsys.readouterr()
        assert "%|" not in saida.err and saida.err == ""


def test_terminal_normal_mantem_barra(monkeypatch, capsys):
    _download_falso(monkeypatch)
    ui.configure(quiet=False, color=False)
    _rodar_faixa()
    saida = capsys.readouterr()
    assert "%|" in saida.err  # barra de sempre no terminal normal
    assert "Em Progresso" in saida.out


def test_barra_segmentos_video_desligada():
    # Segmentado (vídeo/faixa cifrada) usa o mesmo gate do atômico.
    ui.configure(quiet=True, color=False)
    assert dl._barra_desligada(True) is True
    ui.redefinir_estado()
    ui.configure(quiet=False, color=False)
    assert dl._barra_desligada(True) is False
    assert dl._barra_desligada(False) is True


# --- tipos e desfechos --------------------------------------------------------


@pytest.mark.parametrize(
    ("tipo", "rotulo", "nomes"),
    [
        ("Album", "[ ÁLBUM ]", ["✓ Artista — Título"]),
        ("playlist", "[ PLAYLIST ]", ["✓ Artista — Título"]),
        # 2 faixas/vídeos na mesma pasta: bloco no plural, um nome por item.
        ("faixa", "[ FAIXAS AVULSAS ]", ["✓ Artista — Um", "✓ Artista — Dois"]),
        ("video", "[ VÍDEOS ]", ["✓ Artista — Um", "✓ Artista — Dois"]),
    ],
)
def test_todos_tipos_so_resumo(capsys, tipo, rotulo, nomes):
    modo = atalho.Atalho(executar=lambda c: 0, silenciar_saida=True)
    events.assinar(modo.ao_evento)
    modo.iniciar()
    try:
        ui.warn("Reconectando segmento 1")
        events.lancamento_iniciado("/tmp/Item", tipo, "Título", "Artista", "9", 2)
        events.faixa("/tmp/Item", 1, "9-1", "Um", "Artista", "concluido")
        events.faixa("/tmp/Item", 2, "9-2", "Dois", "Artista", "concluido")
        events.lancamento_concluido(
            "/tmp/Item",
            True,
            {
                "tipo": tipo,
                "identificacao": {"titulo": "Título", "artista": "Artista"},
                "progresso": {
                    "resumo": {
                        "total": 2,
                        "concluidas": 2,
                        "puladas": 0,
                        "falhas": 0,
                        "pendentes": 0,
                    }
                },
            },
        )
    finally:
        events.desassinar(modo.ao_evento)
    modo.finalizar(True)
    saida = capsys.readouterr()
    _sem_vazamento(saida)
    assert saida.out.startswith("Concluído")
    assert rotulo in saida.out
    for nome in nomes:
        assert nome in saida.out


@pytest.mark.parametrize("modo_retry", [False, True])
def test_parcial_e_falha_so_resumo(capsys, modo_retry):
    modo = atalho.Atalho(
        executar=lambda c: 0, silenciar_saida=True, modo_retry=modo_retry
    )
    events.assinar(modo.ao_evento)
    modo.iniciar()
    try:
        ui.warn("Reconectando segmento 2")
        events.lancamento_iniciado("/tmp/Disco", "Album", "Disco", "Artista", "7", 2)
        events.faixa("/tmp/Disco", 1, "7-1", "Um", "Artista", "concluido")
        events.faixa(
            "/tmp/Disco", 2, "7-2", "Dois", "Artista", "falha", "tempo esgotado"
        )
        events.lancamento_concluido(
            "/tmp/Disco",
            False,
            {
                "tipo": "Album",
                "identificacao": {"titulo": "Disco", "artista": "Artista"},
                "progresso": {
                    "resumo": {
                        "total": 2,
                        "concluidas": 1,
                        "puladas": 0,
                        "falhas": 1,
                        "pendentes": 0,
                    }
                },
            },
        )
    finally:
        events.desassinar(modo.ao_evento)
    modo.finalizar(False)
    saida = capsys.readouterr()
    _sem_vazamento(saida)
    assert "Parcial" in saida.out
    assert "falhou:" in saida.out  # a falha entra NO resumo, não solta


def test_texto_final_sem_resumo_eh_o_resultado(capsys):
    # Retry sem falha / fila ocupada: texto único do cli, sem intermediário.
    ui.configure(quiet=True, color=False, atalho=True)
    ui.warn("Reconectando segmento 1")
    ui.emitir_resultado_atalho("Nenhuma falha para repetir.")
    ui.encerrar_saida_atalho()
    saida = capsys.readouterr()
    assert saida.out == "Nenhuma falha para repetir.\n"
    assert saida.err == ""


def test_erro_fatal_sem_resumo_nao_some(capsys):
    # Login/uso errado antes do resumo: o guardado é o resultado.
    ui.configure(quiet=True, color=False, atalho=True)
    ui.error("login expirado: rode qobuz-dl login")
    ui.encerrar_saida_atalho()
    saida = capsys.readouterr()
    assert "login expirado" in saida.out
    assert saida.err == ""


def test_log_level_explicito_nao_vaza_no_atalho(capsys):
    ui.configure(quiet=True, color=False, atalho=True)
    handler = ui.install_logging(level=logging.DEBUG)
    logging.getLogger("teste").warning("log intermediário")
    ui.emitir_resultado_atalho("Concluído · 1 faixa")
    ui.encerrar_saida_atalho()
    saida = capsys.readouterr()
    assert saida.out == "Concluído · 1 faixa\n"
    assert handler is not None


# --- portas -------------------------------------------------------------------


@pytest.mark.parametrize(
    "argv",
    [
        ["dl", "--atalho", "https://play.qobuz.com/track/1"],
        ["--perfil", "casa", "dl", "--atalho", "https://play.qobuz.com/track/1"],
        ["retry", "--atalho"],
        ["fila", "baixar", "--atalho"],
        ["fila", "retry", "--atalho"],
        ["dl", "--atalho", "@fila"],
    ],
)
def test_portas_que_baixam_gate_desde_o_boot(argv):
    from qobuz_dl.cli import _atalho_so_resumo_boot

    assert _atalho_so_resumo_boot(argv) is True


@pytest.mark.parametrize(
    "argv",
    [
        ["fila", "listar", "--atalho"],
        ["fila", "adicionar", "--atalho", "https://play.qobuz.com/track/1"],
        ["adicionar", "--atalho", "https://play.qobuz.com/track/1"],
        ["dl", "--atalho-json", "https://play.qobuz.com/track/1"],
        ["dl", "https://play.qobuz.com/track/1"],
        ["stats", "--atalho"],
        # Referência pelada sem subcomando é erro de uso do parser.
        ["--atalho", "https://play.qobuz.com/album/1"],
        ["qobuz:123", "--atalho"],
        ["dl", "--dry-run", "--atalho", "https://play.qobuz.com/track/1"],
    ],
)
def test_portas_que_nao_baixam_sem_gate(argv):
    from qobuz_dl.cli import _atalho_so_resumo_boot

    assert _atalho_so_resumo_boot(argv) is False


def test_gate_por_ambiente(monkeypatch):
    from qobuz_dl.cli import _atalho_so_resumo_boot

    monkeypatch.setenv("QOBUZ_DL_ATALHO", "1")
    assert _atalho_so_resumo_boot(["dl", "https://play.qobuz.com/track/1"])
    assert not _atalho_so_resumo_boot(["fila", "listar"])


def test_progress_json_com_gate_sem_modo_ativo(capsys):
    ui.configure(quiet=True, color=False, atalho=True)
    dl.emit_progress_json(
        SimpleNamespace(progress_json=True), "track_done", titulo="Um"
    )
    saida = capsys.readouterr()
    assert saida.out == "" and saida.err == ""


def test_letras_sem_linha_no_atalho():
    ui.configure(quiet=True, color=False, atalho=True)
    assert ui.tagged_lines("lyrics", "Letras: sincronizada") == []
    assert ui.tagged_lines("error", "Falha ao gravar a letra") == []


def test_motor_letras_herda_quiet_da_ui(monkeypatch):
    from qobuz_dl.letras import lyrics_engine

    capturado = {}

    def falso(self, *args, **kwargs):
        capturado.update(kwargs)
        return {"success": True}

    monkeypatch.setattr(lyrics_engine._nucleo.LyricsEngine, "fetch_and_inject", falso)
    motor = lyrics_engine.LyricsEngine(session=object(), terminal=ui)
    ui.configure(quiet=True, color=False, atalho=True)
    motor.fetch_and_inject(file_path="/tmp/x.flac")
    assert capturado["quiet"] is True


# --- delegado (udl/fila): stderr do filho ------------------------------------


def test_delegado_barra_no_stderr_nao_vira_motivo(monkeypatch):
    item = fila.Item(
        nome="x.link",
        caminho="/tmp/x.link",
        link="https://tidal.com/track/1",
        estado="pendente",
        programa="tidal",
    )
    monkeypatch.setattr(fila, "resolver_programa", lambda p: ["tdl-falso"])

    async def executar(comando, ambiente):
        return 3, "", f"rede caiu\n{BARRA}\r{BARRA}"

    with pytest.raises(RuntimeError, match="rede caiu"):
        asyncio.run(fila.delegar_item(item, 1, 1, "/tmp/fila", executar=executar))


def test_delegado_so_barra_no_stderr_motivo_eh_codigo(monkeypatch):
    item = fila.Item(
        nome="x.link",
        caminho="/tmp/x.link",
        link="https://tidal.com/track/1",
        estado="pendente",
        programa="tidal",
    )
    monkeypatch.setattr(fila, "resolver_programa", lambda p: ["tdl-falso"])

    async def executar(comando, ambiente):
        return 3, "", BARRA

    with pytest.raises(RuntimeError, match="saiu com código 3"):
        asyncio.run(fila.delegar_item(item, 1, 1, "/tmp/fila", executar=executar))


def test_log_sem_handler_instalado_nao_vaza_no_atalho(capsys):
    # CI: sem handler nosso, o logging caía no lastResort (stderr).
    raiz = logging.getLogger()
    antigos = list(raiz.handlers)
    for handler in antigos:
        raiz.removeHandler(handler)
    try:
        modo = atalho.Atalho(executar=lambda c: 0, silenciar_saida=True)
        modo.iniciar()
        logging.getLogger("teste").warning("log intermediário")
        modo.finalizar(False)
    finally:
        for handler in list(raiz.handlers):
            raiz.removeHandler(handler)
        for handler in antigos:
            raiz.addHandler(handler)
    saida = capsys.readouterr()
    assert "log intermediário" not in saida.out + saida.err
    assert saida.err == ""


def test_link_invalido_motivo_entra_no_resumo(capsys):
    modo = atalho.Atalho(executar=lambda c: 0, silenciar_saida=True)
    modo.iniciar()
    ui.error('URL inválida: "https://exemplo.com/x?token=SEGREDO". Use URLs.')
    modo.finalizar(False)
    saida = capsys.readouterr()
    assert "Nenhum álbum foi processado." in saida.out
    assert "[ LINKS QUE FALHARAM ]" in saida.out
    assert "URL inválida: use URLs de https://play.qobuz.com" in saida.out
    assert "SEGREDO" not in saida.out
    assert saida.err == ""


def test_assistente_pendente_no_atalho_nao_abre_prompt(tmp_path, monkeypatch, capsys):
    import sys as _sys

    from qobuz_dl import cli

    monkeypatch.setattr(cli, "CONFIG_PATH", str(tmp_path))
    monkeypatch.setattr(cli, "CONFIG_FILE", str(tmp_path / "config.ini"))
    monkeypatch.setattr(
        _sys, "argv", ["qobuz-dl", "dl", "--atalho", "https://play.qobuz.com/track/1"]
    )
    ui.configure(quiet=True, color=False, atalho=True)
    with pytest.raises(SystemExit) as saida_exit:
        asyncio.run(cli._initial_checks())
    assert saida_exit.value.code == 1
    saida = capsys.readouterr()
    assert "Primeira configuração pendente" in saida.out
    assert saida.err == ""


def test_assistente_pendente_cita_o_perfil_selecionado(capsys):
    from qobuz_dl import cli

    ui.configure(quiet=True, color=False, atalho=True)
    with pytest.raises(SystemExit):
        cli._barrar_assistente_no_atalho(
            ["--perfil", "casa", "dl", "--atalho", "https://play.qobuz.com/track/1"]
        )
    saida = capsys.readouterr()
    assert "rode qobuz-dl --perfil casa uma vez" in saida.out


# --- nome sempre no resumo: Artista — Título ---------------------------------
#
# Fotos do Eduardo (2026-12-24): faixa avulsa direto com
# `python3 -m qobuz_dl dl --atalho "LINK"` devolveu só
# "Concluído · 1 faixa · 10 s / 1 nova / [ FAIXA ] ✓ 1 faixa", sem
# "Holly Humberstone — London Is Lonely" -- e o mesmo direto qobuz/tidal
# `dl --atalho` com "[ FAIXA ] ✓ 1 faixa", sem "The Kid LAROI — SLEEP".
# O resumo clássico agregava as
# faixas avulsas em contagem e nunca imprimia o nome. Matriz abaixo captura
# stdout+stderr finais em faixa/álbum/playlist/vídeo x
# sucesso/parcial/falha/já existia e nas portas direto/fila/retry/delegado.


def _relatorio(tipo, titulo, artista, *, total=1, novas=1, puladas=0, falhas=0):
    return {
        "tipo": tipo,
        "identificacao": {"titulo": titulo, "artista": artista},
        "progresso": {
            "resumo": {
                "total": total,
                "concluidas": novas,
                "puladas": puladas,
                "falhas": falhas,
                "pendentes": 0,
            }
        },
    }


def test_direto_foto_the_kid_laroi_sleep_sucesso_nomeado(capsys):
    # Caso exato da foto: direto `dl --atalho`, faixa avulsa com sucesso,
    # final era "[ FAIXA ] ✓ 1 faixa" sem "The Kid LAROI — SLEEP".
    modo = atalho.Atalho(executar=lambda c: 0, silenciar_saida=True)
    events.assinar(modo.ao_evento)
    modo.iniciar()
    try:
        ui.warn("Reconectando segmento 1")
        logging.getLogger("teste").warning("log intermediário")
        events.lancamento_iniciado(
            "/tmp/SLEEP", "faixa", "SLEEP", "The Kid LAROI", "1", 1
        )
        events.faixa("/tmp/SLEEP", 1, "1", "SLEEP", "The Kid LAROI", "concluido")
        events.lancamento_concluido(
            "/tmp/SLEEP", True, _relatorio("faixa", "SLEEP", "The Kid LAROI")
        )
    finally:
        events.desassinar(modo.ao_evento)
    modo.finalizar(True)
    saida = capsys.readouterr()
    _sem_vazamento(saida)
    assert "{" not in saida.out
    linhas = saida.out.splitlines()
    assert linhas[0].startswith("Concluído · 1 faixa")
    assert linhas[1] == "1 nova"
    assert "[ FAIXA ]" in linhas
    assert "✓ The Kid LAROI — SLEEP" in linhas
    assert "✓ 1 faixa" not in linhas


@pytest.mark.parametrize(
    ("tipo", "titulo", "artista", "rotulo", "nome"),
    [
        (
            "faixa",
            "London Is Lonely",
            "Holly Humberstone",
            "[ FAIXA ]",
            "Holly Humberstone — London Is Lonely",
        ),
        ("Album", "Disco", "Artista", "[ ÁLBUM ]", "Artista — Disco"),
        ("playlist", "Minha Playlist", "", "[ PLAYLIST ]", "Minha Playlist"),
        ("video", "Clipe", "Artista", "[ VÍDEO ]", "Artista — Clipe"),
    ],
)
@pytest.mark.parametrize(
    ("situacao", "completo", "contagens", "marca"),
    [
        ("concluido", True, {"novas": 1}, "✓"),
        ("pulada", True, {"novas": 0, "puladas": 1}, "✓"),
        ("falha", False, {"novas": 0, "falhas": 1}, "⚠"),
    ],
)
def test_direto_nome_em_todo_tipo_e_desfecho(
    capsys, tipo, titulo, artista, rotulo, nome, situacao, completo, contagens, marca
):
    modo = atalho.Atalho(executar=lambda c: 0, silenciar_saida=True)
    events.assinar(modo.ao_evento)
    modo.iniciar()
    try:
        ui.warn("Reconectando segmento 1")
        logging.getLogger("teste").warning("log intermediário")
        events.lancamento_iniciado("/tmp/Item", tipo, titulo, artista, "9", 1)
        events.faixa(
            "/tmp/Item",
            1,
            "9-1",
            titulo,
            artista,
            situacao,
            "tempo esgotado" if situacao == "falha" else "",
        )
        events.lancamento_concluido(
            "/tmp/Item", completo, _relatorio(tipo, titulo, artista, **contagens)
        )
    finally:
        events.desassinar(modo.ao_evento)
    modo.finalizar(completo)
    saida = capsys.readouterr()
    _sem_vazamento(saida)
    assert "{" not in saida.out  # JSON só com --atalho-json
    assert rotulo in saida.out
    assert f"{marca} {nome}" in saida.out
    if situacao == "pulada":
        assert ("1 pulado" if tipo == "video" else "1 pulada") in saida.out
    if situacao == "falha":
        assert "falhou:" in saida.out


def test_direto_faixa_nome_da_faixa_nao_do_album(capsys):
    # Fluxo real: faixa avulsa mora na pasta do álbum e o cabeçalho do
    # relatório (iniciado/concluído) traz o título do ÁLBUM; o nome do
    # resumo é o da faixa, do evento dela.
    modo = atalho.Atalho(executar=lambda c: 0, silenciar_saida=True)
    events.assinar(modo.ao_evento)
    modo.iniciar()
    try:
        events.lancamento_iniciado(
            "/tmp/Fireworks",
            "faixa",
            "Fireworks & Rollerblades",
            "Benson Boone",
            "album1",
            1,
        )
        events.faixa(
            "/tmp/Fireworks",
            1,
            "faixa1",
            "Be Someone",
            "Benson Boone",
            "concluido",
        )
        events.lancamento_concluido(
            "/tmp/Fireworks",
            True,
            _relatorio("faixa", "Fireworks & Rollerblades", "Benson Boone"),
        )
    finally:
        events.desassinar(modo.ao_evento)
    modo.finalizar(True)
    saida = capsys.readouterr()
    _sem_vazamento(saida)
    assert "✓ Benson Boone — Be Someone" in saida.out
    assert "Fireworks & Rollerblades" not in saida.out


def test_direto_duas_faixas_mesma_pasta_cada_uma_nomeada(capsys):
    # Dois links de faixa do mesmo álbum dividem a pasta: uma linha
    # nomeada por faixa, com o resultado de cada uma.
    modo = atalho.Atalho(executar=lambda c: 0, silenciar_saida=True)
    events.assinar(modo.ao_evento)
    modo.iniciar()
    try:
        for faixa_id, titulo, situacao in (
            ("faixa1", "Be Someone", "concluido"),
            ("faixa2", "Beautiful Things", "falha"),
        ):
            events.lancamento_iniciado(
                "/tmp/Fireworks",
                "faixa",
                "Fireworks & Rollerblades",
                "Benson Boone",
                "album1",
                1,
            )
            events.faixa(
                "/tmp/Fireworks",
                1,
                faixa_id,
                titulo,
                "Benson Boone",
                situacao,
                "rede" if situacao == "falha" else "",
            )
            events.lancamento_concluido(
                "/tmp/Fireworks",
                situacao != "falha",
                _relatorio(
                    "faixa",
                    "Fireworks & Rollerblades",
                    "Benson Boone",
                    total=2,
                    novas=1,
                    falhas=int(situacao == "falha"),
                ),
            )
    finally:
        events.desassinar(modo.ao_evento)
    modo.finalizar(False)
    saida = capsys.readouterr()
    _sem_vazamento(saida)
    assert "[ FAIXAS AVULSAS ]" in saida.out
    assert "✓ Benson Boone — Be Someone" in saida.out
    assert "⚠ Benson Boone — Beautiful Things" in saida.out
    assert "Fireworks & Rollerblades" not in saida.out
    _, dados = modo.resumo(False)
    assert [i["nome"] for i in dados["itens"]] == [
        "Benson Boone — Be Someone",
        "Benson Boone — Beautiful Things",
    ]


def test_direto_varias_faixas_avulsas_cada_uma_nomeada(capsys):
    modo = atalho.Atalho(executar=lambda c: 0, silenciar_saida=True)
    events.assinar(modo.ao_evento)
    modo.iniciar()
    try:
        for n, situacao in enumerate(("concluido", "pulada", "falha"), start=1):
            pasta = f"/tmp/Avulsa {n}"
            events.lancamento_iniciado(
                pasta, "faixa", f"Faixa {n}", "Artista", str(n), 1
            )
            events.faixa(
                pasta,
                1,
                str(n),
                f"Faixa {n}",
                "Artista",
                situacao,
                "rede" if situacao == "falha" else "",
            )
            events.lancamento_concluido(
                pasta,
                situacao != "falha",
                _relatorio(
                    "faixa",
                    f"Faixa {n}",
                    "Artista",
                    novas=int(situacao == "concluido"),
                    puladas=int(situacao == "pulada"),
                    falhas=int(situacao == "falha"),
                ),
            )
    finally:
        events.desassinar(modo.ao_evento)
    modo.finalizar(False)
    saida = capsys.readouterr()
    _sem_vazamento(saida)
    assert "[ FAIXAS AVULSAS ]" in saida.out
    assert "✓ Artista — Faixa 1" in saida.out
    assert "✓ Artista — Faixa 2" in saida.out
    assert "⚠ Artista — Faixa 3" in saida.out
    assert "✓ 3 faixas" not in saida.out


@pytest.mark.parametrize("tipo", ["Album", "playlist"])
def test_direto_parcial_nomeado(capsys, tipo):
    titulo, artista = (
        ("Disco", "Artista") if tipo == "Album" else ("Minha Playlist", "")
    )
    nome = f"{artista} — {titulo}" if artista else titulo
    modo = atalho.Atalho(executar=lambda c: 0, silenciar_saida=True)
    events.assinar(modo.ao_evento)
    modo.iniciar()
    try:
        events.lancamento_iniciado("/tmp/Item", tipo, titulo, artista, "9", 2)
        events.faixa("/tmp/Item", 1, "9-1", "Um", artista, "concluido")
        events.faixa("/tmp/Item", 2, "9-2", "Dois", artista, "falha", "rede")
        events.lancamento_concluido(
            "/tmp/Item",
            False,
            _relatorio(tipo, titulo, artista, total=2, novas=1, falhas=1),
        )
    finally:
        events.desassinar(modo.ao_evento)
    modo.finalizar(False)
    saida = capsys.readouterr()
    _sem_vazamento(saida)
    assert "Parcial" in saida.out
    assert f"⚠ {nome}" in saida.out


def test_direto_nome_longo_artista_e_titulo_sobrevivem(capsys):
    modo = atalho.Atalho(executar=lambda c: 0, silenciar_saida=True)
    events.assinar(modo.ao_evento)
    modo.iniciar()
    try:
        events.lancamento_iniciado(
            "/tmp/Item", "faixa", "Título " + "x" * 60, "Artista " + "y" * 60, "9", 1
        )
        events.faixa("/tmp/Item", 1, "9", "Título", "Artista", "concluido")
        events.lancamento_concluido(
            "/tmp/Item",
            True,
            _relatorio("faixa", "Título " + "x" * 60, "Artista " + "y" * 60),
        )
    finally:
        events.desassinar(modo.ao_evento)
    modo.finalizar(True)
    saida = capsys.readouterr()
    _sem_vazamento(saida)
    linha = next(l for l in saida.out.splitlines() if l.startswith("✓ "))
    assert "Artista" in linha and " — " in linha and "Título" in linha


def _item_fila(link, programa, nome):
    return fila.Item(
        nome="item.link",
        caminho="/tmp/item.link",
        link=link,
        estado="pendente",
        programa=programa,
        nome_legivel=nome,
    )


@pytest.mark.parametrize(
    ("link", "programa", "nome", "rotulo", "ok", "dados"),
    [
        (
            "https://open.qobuz.com/track/777",
            "qobuz",
            "Holly Humberstone — London Is Lonely",
            "[ QOBUZ · FAIXA ]",
            True,
            {},
        ),
        (
            "https://open.qobuz.com/track/777",
            "qobuz",
            "Holly Humberstone — London Is Lonely",
            "[ QOBUZ · FAIXA ]",
            False,
            {},
        ),
        (
            "https://tidal.com/browse/video/123",
            "tidal",
            "Artista — Clipe",
            "[ TIDAL · VÍDEO ]",
            True,
            {
                "ok": True,
                "faixas": 1,
                "novas": 0,
                "puladas": 1,
                "falhas": 0,
                "itens": [
                    {
                        "nome": "Artista — Clipe",
                        "tipo": "video",
                        "total": 1,
                        "novas": 0,
                        "puladas": 1,
                        "falhas": 0,
                        "prontas": 1,
                    }
                ],
            },
        ),
        (
            "https://tidal.com/browse/track/456",
            "tidal",
            "Artista — Faixa",
            "[ TIDAL · FAIXA ]",
            False,
            {
                "ok": False,
                "faixas": 1,
                "novas": 0,
                "puladas": 0,
                "falhas": 1,
                "itens": [
                    {
                        "nome": "Artista — Faixa",
                        "tipo": "track",
                        "total": 1,
                        "novas": 0,
                        "puladas": 0,
                        "falhas": 1,
                        "prontas": 0,
                        "falhas_detalhe": [
                            {
                                "numero": "1",
                                "titulo": "Faixa",
                                "motivo_curto": "falha de rede",
                            }
                        ],
                    }
                ],
            },
        ),
    ],
)
def test_fila_baixar_nome_nativo_e_delegado(
    capsys, link, programa, nome, rotulo, ok, dados
):
    modo = atalho.Atalho(executar=lambda c: 0, silenciar_saida=True)
    modo.iniciar()
    item = _item_fila(link, programa, nome)
    modo.definir_item(item, 1, 1, 0, nome=nome)
    if programa == "qobuz":
        # Nativo: o nome também é aprendido dos eventos do download.
        events.assinar(modo.ao_evento)
        try:
            events.lancamento_iniciado(
                "/tmp/London",
                "faixa",
                "London Is Lonely",
                "Holly Humberstone",
                "777",
                1,
            )
            situacao = "concluido" if ok else "falha"
            events.faixa(
                "/tmp/London",
                1,
                "777",
                "London Is Lonely",
                "Holly Humberstone",
                situacao,
                "" if ok else "rede",
            )
            events.lancamento_concluido(
                "/tmp/London",
                ok,
                _relatorio(
                    "faixa",
                    "London Is Lonely",
                    "Holly Humberstone",
                    novas=int(ok),
                    falhas=int(not ok),
                ),
            )
        finally:
            events.desassinar(modo.ao_evento)
    modo.finalizar_item(
        fila.ItemResultado(
            link=link,
            programa=programa,
            nome=nome,
            ok=ok,
            motivo="" if ok else "falha de rede",
            dados=dados,
        )
    )
    modo.finalizar(ok)
    saida = capsys.readouterr()
    _sem_vazamento(saida)
    assert rotulo in saida.out
    assert nome in saida.out
    if dados and dados.get("puladas"):
        assert ("1 pulado" if "video" in link else "1 pulada") in saida.out


@pytest.mark.parametrize(
    ("ok", "puladas", "esperado"),
    [(True, 0, "1 nova"), (True, 1, "1 já estava"), (False, 0, "1 falha")],
)
def test_retry_nome_da_faixa(capsys, ok, puladas, esperado):
    nome = "Holly Humberstone — London Is Lonely"
    modo = atalho.Atalho(executar=lambda c: 0, silenciar_saida=True, modo_retry=True)
    modo.iniciar()
    item = _item_fila("https://open.qobuz.com/track/777", "qobuz", nome)
    modo.definir_item(item, 1, 1, 0, retry=True, nome=nome, falta=1)
    events.assinar(modo.ao_evento)
    try:
        events.lancamento_iniciado(
            "/tmp/London", "faixa", "London Is Lonely", "Holly Humberstone", "777", 1
        )
        situacao = "falha" if not ok else ("pulada" if puladas else "concluido")
        events.faixa(
            "/tmp/London",
            1,
            "777",
            "London Is Lonely",
            "Holly Humberstone",
            situacao,
            "rede" if not ok else "",
        )
        events.lancamento_concluido(
            "/tmp/London",
            ok,
            _relatorio(
                "faixa",
                "London Is Lonely",
                "Holly Humberstone",
                novas=int(ok and not puladas),
                puladas=puladas,
                falhas=int(not ok),
            ),
        )
    finally:
        events.desassinar(modo.ao_evento)
    modo.finalizar_item(
        fila.ItemResultado(
            link=item.link,
            programa="qobuz",
            nome=nome,
            ok=ok,
            motivo="" if ok else "falha de rede",
        )
    )
    modo.finalizar(ok)
    saida = capsys.readouterr()
    _sem_vazamento(saida)
    assert "Retry" in saida.out
    assert nome in saida.out
    assert esperado in saida.out


def test_delegado_sessao_externa_json_com_nome_da_faixa():
    # udl/fila delegando p/ o Qobuz: o resumo do link é suprimido e o
    # consumidor agrega pelo JSON interno -- o nome vai nele.
    import json as _json

    modo = atalho.Atalho(executar=lambda c: 0, sessao_fila=(1, 1))
    events.assinar(modo.ao_evento)
    try:
        events.lancamento_iniciado(
            "/tmp/London", "faixa", "London Is Lonely", "Holly Humberstone", "777", 1
        )
        events.faixa(
            "/tmp/London",
            1,
            "777",
            "London Is Lonely",
            "Holly Humberstone",
            "concluido",
        )
        events.lancamento_concluido(
            "/tmp/London",
            True,
            _relatorio("faixa", "London Is Lonely", "Holly Humberstone"),
        )
    finally:
        events.desassinar(modo.ao_evento)
    texto, dados = modo.resumo(True)
    assert _json.loads(texto) == dados
    assert dados["itens"][0]["nome"] == "Holly Humberstone — London Is Lonely"
    assert dados["itens"][0]["tipo"] == "faixa"


def test_adicionar_confirma_com_nome_da_faixa(tmp_path, capsys):
    pasta = str(tmp_path / "fila")
    fila.Fila(pasta).guardar_nome_do_link(
        "https://open.qobuz.com/track/777", "Holly Humberstone — London Is Lonely"
    )
    codigo = fila.main(
        ["--dir", pasta, "adicionar", "https://open.qobuz.com/track/777"]
    )
    saida = capsys.readouterr()
    assert codigo == 0
    assert "[ QOBUZ · FAIXA ] Holly Humberstone — London Is Lonely" in saida.out
    assert saida.err == ""


def test_video_contagem_nunca_como_faixa_fila_e_retry(capsys):
    # Vídeo delegado: cabeçalho/totais/detalhe dizem vídeo/novo, nunca
    # faixa/nova -- na fila e no retry.
    dados = {
        "ok": True,
        "faixas": 1,
        "novas": 1,
        "puladas": 0,
        "falhas": 0,
        "itens": [
            {
                "nome": "Artista — Clipe",
                "tipo": "video",
                "total": 1,
                "novas": 1,
                "puladas": 0,
                "falhas": 0,
                "prontas": 1,
            }
        ],
    }
    for retry in (False, True):
        modo = atalho.Atalho(
            executar=lambda c: 0, silenciar_saida=True, modo_retry=retry
        )
        item = fila.Item(
            nome="x.link",
            caminho="/tmp/x.link",
            link="https://tidal.com/browse/video/123",
            estado="pendente",
            programa="tidal",
            nome_legivel="Artista — Clipe",
        )
        modo.definir_item(item, 1, 1, 0, retry=retry, nome="Artista — Clipe")
        modo.finalizar_item(
            fila.ItemResultado(
                link=item.link,
                programa="tidal",
                nome="Artista — Clipe",
                ok=True,
                dados=dados,
            )
        )
        modo.finalizar(True)
        saida = capsys.readouterr()
        _sem_vazamento(saida)
        assert "✓ Artista — Clipe" in saida.out
        assert "1 faixa" not in saida.out
        assert "1 nova" not in saida.out
        if retry:
            assert "Retry · 1/1 vídeos" in saida.out
        else:
            assert saida.out.startswith("Concluído · 1 vídeo")
        assert "1 novo" in saida.out


def test_video_misto_album_contagem_separada(capsys):
    # Álbum delegado com vídeo dentro (subitem vídeo): faixas e vídeos
    # contam separados no cabeçalho e nos totais.
    modo = atalho.Atalho(executar=lambda c: 0, silenciar_saida=True)
    item = fila.Item(
        nome="x.link",
        caminho="/tmp/x.link",
        link="https://tidal.com/browse/album/123",
        estado="pendente",
        programa="tidal",
        nome_legivel="Artista — Disco",
    )
    modo.definir_item(item, 1, 1, 0, nome="Artista — Disco")
    modo.finalizar_item(
        fila.ItemResultado(
            link=item.link,
            programa="tidal",
            nome="Artista — Disco",
            ok=True,
            dados={
                "ok": True,
                "faixas": 3,
                "novas": 3,
                "puladas": 0,
                "falhas": 0,
                "itens": [
                    {
                        "nome": "Artista — Disco",
                        "tipo": "album",
                        "total": 2,
                        "novas": 2,
                        "puladas": 0,
                        "falhas": 0,
                        "prontas": 2,
                    },
                    {
                        "nome": "Artista — Clipe",
                        "tipo": "video",
                        "total": 1,
                        "novas": 1,
                        "puladas": 0,
                        "falhas": 0,
                        "prontas": 1,
                    },
                ],
            },
        )
    )
    modo.finalizar(True)
    saida = capsys.readouterr()
    _sem_vazamento(saida)
    assert saida.out.startswith("Concluído · 2 faixas · 1 vídeo")
    assert "2 novas · 1 novo" in saida.out


def test_album_depois_de_faixa_mesma_pasta_nome_do_album(capsys):
    # Faixa avulsa e depois o álbum dela na mesma pasta: faixa do álbum
    # não vira avulsa nem troca o nome do item do álbum.
    modo = atalho.Atalho(executar=lambda c: 0, silenciar_saida=True)
    events.assinar(modo.ao_evento)
    modo.iniciar()
    try:
        faixa_item = fila.Item(
            nome="a.link",
            caminho="/tmp/a.link",
            link="https://open.qobuz.com/track/1",
            estado="pendente",
            programa="qobuz",
        )
        modo.definir_item(faixa_item, 1, 2, 1, nome="Benson Boone — Be Someone")
        events.lancamento_iniciado(
            "/tmp/Fireworks",
            "faixa",
            "Fireworks & Rollerblades",
            "Benson Boone",
            "album1",
            1,
        )
        events.faixa(
            "/tmp/Fireworks",
            1,
            "faixa1",
            "Be Someone",
            "Benson Boone",
            "concluido",
        )
        modo.finalizar_item(
            fila.ItemResultado(
                link=faixa_item.link,
                programa="qobuz",
                nome="Benson Boone — Be Someone",
                ok=True,
            )
        )
        album_item = fila.Item(
            nome="b.link",
            caminho="/tmp/b.link",
            link="https://open.qobuz.com/album/album1",
            estado="pendente",
            programa="qobuz",
        )
        modo.definir_item(
            album_item, 2, 2, 0, nome="Benson Boone — Fireworks & Rollerblades"
        )
        events.faixa(
            "/tmp/Fireworks",
            2,
            "faixa2",
            "Beautiful Things",
            "Benson Boone",
            "concluido",
        )
        modo.finalizar_item(
            fila.ItemResultado(
                link=album_item.link,
                programa="qobuz",
                nome="Benson Boone — Fireworks & Rollerblades",
                ok=True,
            )
        )
    finally:
        events.desassinar(modo.ao_evento)
    modo.finalizar(True)
    saida = capsys.readouterr()
    _sem_vazamento(saida)
    assert "✓ Benson Boone — Fireworks & Rollerblades" in saida.out
    assert saida.out.count("Beautiful Things") == 0


def test_falha_antiga_da_pasta_nao_vira_item_da_sessao(capsys):
    # Relatório persistente com falha antiga (faixa A) + pedido atual
    # só da faixa B: resumo lista só B, sem parcial fantasma.
    modo = atalho.Atalho(executar=lambda c: 0, silenciar_saida=True)
    events.assinar(modo.ao_evento)
    modo.iniciar()
    try:
        events.lancamento_iniciado(
            "/tmp/Disco", "faixa", "Disco", "Artista", "album1", 1
        )
        events.faixa("/tmp/Disco", 2, "faixaB", "B", "Artista", "concluido")
        relatorio = _relatorio("faixa", "Disco", "Artista", total=2, novas=1)
        relatorio["progresso"]["resumo"]["falhas"] = 1
        relatorio["faixas"] = [
            {
                "numero": 1,
                "id": "faixaA",
                "identificacao": {"titulo": "A"},
                "download": {"situacao": "falha", "motivo": "rede"},
            }
        ]
        events.lancamento_concluido("/tmp/Disco", True, relatorio)
    finally:
        events.desassinar(modo.ao_evento)
    modo.finalizar(True)
    saida = capsys.readouterr()
    _sem_vazamento(saida)
    assert "✓ Artista — B" in saida.out
    assert "Artista — A" not in saida.out
    assert "falhou:" not in saida.out
    assert saida.out.startswith("Concluído · 1 faixa")


def test_reaproveitada_conta_como_pulada_no_total(capsys):
    # Evento real de arquivo existente: concluido com nova=False.
    modo = atalho.Atalho(executar=lambda c: 0, silenciar_saida=True)
    events.assinar(modo.ao_evento)
    modo.iniciar()
    try:
        events.lancamento_iniciado("/tmp/Disco", "faixa", "Disco", "Artista", "a1", 1)
        events.faixa(
            "/tmp/Disco",
            1,
            "f1",
            "Um",
            "Artista",
            "concluido",
            "Arquivo já existente",
        )
        events.faixa("/tmp/Disco", 2, "f2", "Dois", "Artista", "concluido")
        events.lancamento_concluido(
            "/tmp/Disco", True, _relatorio("faixa", "Disco", "Artista", total=2)
        )
    finally:
        events.desassinar(modo.ao_evento)
    modo.finalizar(True)
    saida = capsys.readouterr()
    _sem_vazamento(saida)
    assert "1 nova · 1 pulada" in saida.out
    assert "já estava" in saida.out
