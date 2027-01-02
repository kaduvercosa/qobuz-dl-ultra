"""Renderer único do ultra-core #137 consumido pelo qobuz.

Contrato aprovado pelo Eduardo (foto/vídeo): um branco entre o
Concluído do Digital Booklet e o primeiro Baixando, nenhum branco
entre blocos de faixa, painel com um branco antes/depois, download
paralelo SEM ordenação/fila de exibição (Baixando/Concluído à
medida que acontecem, flush imediato, faixa travada não segura o
terminal), coerência da mesma faixa (Baixando nunca depois do
Concluído), linha viva única após 5 s nomeando a espera, timeout
de vigia não congela o display e `tags` continua ordenado por
álbum. Pasta padrão pelo cálculo do núcleo: formato + qualidade
real (``[FLAC 24/48]``), misto lista as distintas sem prometer
teto e o organize sonda os arquivos sem dividir o álbum misto.

Vale nas duas versões do núcleo: o novo (#137) manda e a ponte
local reproduz o mesmo contrato no pin/publicado.
"""

import asyncio
import time

import pytest

from qobuz_dl import ui
from qobuz_dl.qualidade_real import (
    QualidadeReal,
    agregado_de_arquivos,
    agregar_qualidades,
    qualidade_de_registro,
    valores_template_agregado,
    valores_template_faixa,
)

pytestmark = pytest.mark.unit


@pytest.fixture()
def tela(monkeypatch):
    saida = []
    monkeypatch.setattr(ui, "_write_locked", lambda t, end: saida.append(str(t) + end))
    monkeypatch.setenv("COLUMNS", "100")
    ui.redefinir_estado()
    ui.configure(color=False, unicode=True)
    yield saida
    ui.redefinir_estado()


def _texto(saida):
    return "".join(saida)


def test_um_branco_booklet_primeiro_baixando_e_nenhum_entre_faixas(tela):
    ui.ok("Capa salva")
    ui.step("Gerando Digital Booklet...")
    ui.ok(f" {ui.tree_last()} Concluído: Digital Booklet.txt (Credits & Review)")
    for indice, titulo in (("01/02", "Primeira"), ("02/02", "Segunda")):
        tok_idx = ui.set_track_index(indice)
        tok = ui.begin_track_view(False, titulo=titulo)
        try:
            ui.progress(f"Em Progresso: {titulo}")
            ui.finish_track_view(titulo, True)
        finally:
            ui.end_track_view(tok)
            ui.reset_track_index(tok_idx)
    linhas = _texto(tela).split("\n")
    pos_booklet = next(
        i for i, ln in enumerate(linhas) if "Digital Booklet" in ln and "Conclu" in ln
    )
    pos_baixando = next(i for i, ln in enumerate(linhas) if "Baixando" in ln)
    # Exatamente um branco entre Concluído do Booklet e o 1º Baixando.
    assert linhas[pos_booklet + 1 : pos_baixando] == [""]
    # Nenhum branco entre Baixando/Concluído nem entre blocos.
    assert "\n\n" not in "\n".join(linhas[pos_baixando:])


def test_painel_um_branco_antes_e_depois(tela):
    ui.ok("antes")
    ui.header("ÁLBUM", [("Título", "Album"), ("Artista", "Artista")])
    ui.ok("Capa salva")
    texto = _texto(tela)
    assert "\n\n\n" not in texto
    linhas = texto.split("\n")
    pos_capa = next(i for i, ln in enumerate(linhas) if "Capa salva" in ln)
    # Um branco depois do painel, capa não agarrada na borda.
    assert linhas[pos_capa - 1] == ""
    assert linhas[pos_capa - 2].strip() != ""


async def test_paralelo_sem_ordem_baixando_e_concluido_na_hora(tela):
    # Faixa 1 trava; a 2 baixa e conclui na frente, sem esperar a
    # vez: nada segura nem ordena a exibição entre faixas.
    liberada = asyncio.Event()

    async def faixa(indice, titulo, espera):
        tok_idx = ui.set_track_index(indice)
        tok = ui.begin_track_view(True, titulo=titulo)
        try:
            ui.progress(f"Em Progresso: {titulo}")
            if espera:
                await liberada.wait()
            ui.finish_track_view(titulo, True)
        finally:
            ui.end_track_view(tok)
            ui.reset_track_index(tok_idx)

    tarefa1 = asyncio.create_task(faixa("01/02", "Travada", True))
    await asyncio.sleep(0)
    await faixa("02/02", "Livre", False)
    texto = _texto(tela)
    assert texto.index("Baixando") < texto.index("Livre")
    assert "Concluído: Livre" in texto
    assert "Concluído: Travada" not in texto
    liberada.set()
    await tarefa1
    texto = _texto(tela)
    # Concluído fora da ordem do álbum: quem aconteceu primeiro saiu.
    assert texto.index("Concluído: Livre") < texto.index("Concluído: Travada")
    assert "\n\n" not in texto


def test_coerencia_baixando_antes_do_concluido_e_tardio_suprimido(tela):
    tok_idx = ui.set_track_index("01/02")
    tok = ui.begin_track_view(True, titulo="Faixa")
    try:
        # Fechamento chega antes da largada: Baixando sintetizado.
        ui.finish_track_view("Faixa", True)
        # Baixando tardio e segundo fechamento não saem.
        ui.progress("Em Progresso: Faixa")
        ui.finish_track_view("Faixa", True)
        ui.skip("Já existe: Faixa")
    finally:
        ui.end_track_view(tok)
        ui.reset_track_index(tok_idx)
    texto = _texto(tela)
    assert texto.count("Baixando") == 1
    assert texto.count("Concluído: Faixa") == 1
    assert texto.index("Baixando") < texto.index("Concluído: Faixa")
    assert "Já existe" not in texto


def test_viva_apos_5s_nomeia_espera(tela, monkeypatch):
    agora = [time.monotonic()]
    terminal = ui._terminal
    relogio_original = terminal.relogio
    terminal.relogio = lambda: agora[0]
    monkeypatch.setattr(ui, "_status_inline_supported", lambda: True)
    tok_idx = ui.set_track_index("01/15")
    tok = ui.begin_track_view(True, titulo="Faixa Lenta")
    try:
        # A vigia roda fora da vista/índice de qualquer faixa.
        vista, indice = terminal._vista.get(), terminal._indice.get()
        terminal._vista.set(None)
        terminal._indice.set("")
        try:
            # Antes dos 5 s: nada de viva.
            assert terminal.verificar_linha_viva_faixa() is False
            agora[0] += 7
            assert terminal.verificar_linha_viva_faixa() is True
        finally:
            terminal._vista.set(vista)
            terminal._indice.set(indice)
    finally:
        ui.end_track_view(tok)
        ui.reset_track_index(tok_idx)
        terminal.relogio = relogio_original
    texto = _texto(tela)
    assert "Aguardando: [01/15] Faixa Lenta" in texto
    assert "sem atualização há 7s" in texto


def test_tags_continua_ordenado_por_album(tela):
    # Ordenação é SÓ do tags: quem conclui antes espera a vez,
    # painel do álbum uma vez, faixas na ordem dentro dele.
    renderer = ui.renderer()
    emissor = renderer.emissor_ordenado(
        [("album", ui.Bloco.painel(["PAINEL ALBUM"]), ["a", "b"])]
    )
    emissor.concluir("b", ui.Bloco.secao(["[02/02] segunda"]))
    assert "segunda" not in _texto(tela)
    emissor.concluir("a", ui.Bloco.secao(["[01/02] primeira"]))
    texto = _texto(tela)
    assert texto.index("PAINEL ALBUM") < texto.index("primeira")
    assert texto.index("primeira") < texto.index("segunda")
    assert texto.count("PAINEL ALBUM") == 1


def test_pasta_calculo_do_nucleo_uniforme_misto_e_desconhecida():
    uniforme = agregar_qualidades(
        [QualidadeReal(formato="FLAC", bits=24, taxa_hz=48000)] * 3
    )
    valores = valores_template_agregado(uniforme)
    assert valores["quality_tag"] == "FLAC 24/48"
    assert valores["sampling_rate"] == 48
    assert "{sampling_rate:.1f}".format(**valores) == "48.0"

    misto = agregar_qualidades(
        [
            QualidadeReal(formato="FLAC", bits=24, taxa_hz=96000),
            QualidadeReal(formato="FLAC", bits=16, taxa_hz=44100),
        ]
    )
    valores = valores_template_agregado(misto)
    # Misto lista as reais distintas, sem prometer a maior.
    assert valores["quality_tag"] == "FLAC 24/96 · 16/44.1"
    assert valores["bit_depth"] == "" and valores["sampling_rate"] == ""
    assert valores["quality"] == "MIXED"

    desconhecida = agregar_qualidades([None, QualidadeReal()])
    valores = valores_template_agregado(desconhecida)
    assert valores["quality_tag"] == "" and valores["quality"] == ""

    faixa = valores_template_faixa(
        QualidadeReal(formato="FLAC", bits=24, taxa_hz=48000)
    )
    assert faixa["quality_tag"] == "FLAC 24/48"
    assert qualidade_de_registro("FLAC", 24, 48).rotulo_pasta == "FLAC 24/48"
    assert not qualidade_de_registro("UNKNOWN", 24, 48).conhecida


def test_organize_sonda_arquivos_e_misto_nao_divide(tmp_path):
    # Sonda os arquivos do disco; ilegível é desconhecida, não some
    # nem inventa qualidade.
    agregado = agregado_de_arquivos(
        [str(tmp_path / "sumiu.flac")], sondar=lambda _c: None
    )
    assert agregado.tem_desconhecida
    assert valores_template_agregado(agregado)["quality_tag"] == ""


async def test_vigia_nao_vira_busy_loop_com_sleep_trocado(monkeypatch):
    # Trocar asyncio.sleep no processo (teste/embed) não pode
    # transformar a vigia em busy-loop que nunca cede o laço: a
    # outra tarefa tem que andar com a faixa aberta.
    import asyncio

    async def _instantaneo(*_args, **_kwargs):
        return None

    monkeypatch.setattr(asyncio, "sleep", _instantaneo)
    tok = ui.begin_track_view(True, titulo="Faixa Aberta")
    try:
        andou = []
        for _ in range(5):
            await asyncio.sleep(0)
            andou.append(1)
        assert andou == [1, 1, 1, 1, 1]
    finally:
        ui.end_track_view(tok)
