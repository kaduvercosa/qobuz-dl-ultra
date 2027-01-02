"""Existente incompleto honesto, renderer e parcial (sem publicar)."""

import json
import struct
import zlib

import pytest
from mutagen.flac import FLAC, Picture

from qobuz_dl import ui
from qobuz_dl.auxiliares import events
from qobuz_dl.biblioteca import retry_missing
from qobuz_dl.downloads import downloader
from qobuz_dl.downloads.completude import (
    CompletudeAlbum,
    agregar_motivos,
    auditar_faixa_existente,
    finalizar_pasta_album,
    motivo_incompletudes,
)
from qobuz_dl.tags import metadata

from .test_metadata_tagging import _flac_minimo

pytestmark = pytest.mark.unit


def _png(largura, altura):
    def chunk(tipo, dados):
        corpo = tipo + dados
        return (
            struct.pack(">I", len(dados))
            + corpo
            + struct.pack(">I", zlib.crc32(corpo) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", largura, altura, 8, 2, 0, 0, 0)
    bruto = b"".join(b"\x00" + b"\x00\x00\x00" * largura for _ in range(altura))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(bruto))
        + chunk(b"IEND", b"")
    )


def _faixa(tmp_path, *, completa=True):
    caminho = _flac_minimo(tmp_path / "01. Faixa.flac")
    audio = FLAC(caminho)
    audio["TITLE"] = ["Faixa"]
    audio["ALBUM"] = ["Album"]
    audio["ARTIST"] = ["Artista"]
    audio["TRACKNUMBER"] = ["1"]
    audio["QOBUZTRACKID"] = ["track-1"]
    if completa:
        audio["TITLESORT"] = ["Faixa"]
        audio["ALBUMSORT"] = ["Album"]
        audio["COMMENT"] = ["Qualidade: FLAC 24/96\nhttps://open.qobuz.com/track/1"]
        audio["LYRICS"] = ["[00:01.000]Verso"]
        pic = Picture()
        pic.type = 3
        pic.mime = "image/png"
        pic.desc = "cover"
        pic.data = _png(10, 10)
        audio.add_picture(pic)
    audio.save()
    return caminho


def test_auditoria_completa_e_incompleta(tmp_path):
    completa = _faixa(tmp_path)
    assert auditar_faixa_existente(completa, "track-1") == ()
    assert (
        auditar_faixa_existente(
            completa, "track-1", fetch_lyrics=True, letra_ausencia_provada=True
        )
        == ()
    )

    pasta = tmp_path / "outra"
    pasta.mkdir()
    incompleta = _faixa(pasta, completa=False)
    faltando = auditar_faixa_existente(incompleta, "track-1")
    assert "letras" in faltando
    assert "comment" in faltando
    assert "capa" in faltando
    assert "ordenação" in faltando
    assert motivo_incompletudes(faltando).startswith("por completar: ")


def test_auditoria_ilegivel_e_id_errado(tmp_path):
    ruim = tmp_path / "ruim.flac"
    ruim.write_bytes(b"audio")
    assert auditar_faixa_existente(str(ruim), "track-1") == ("tags",)
    completa = _faixa(tmp_path)
    assert "tags" in auditar_faixa_existente(completa, "outro-id")


def test_marcador_so_sai_com_auditoria_completa(tmp_path):
    pasta = tmp_path / "[INCOMPLETE] Album"
    pasta.mkdir()
    final, completo = finalizar_pasta_album(str(pasta), CompletudeAlbum())
    assert not completo
    assert final == str(pasta)
    final, completo = finalizar_pasta_album(
        str(pasta),
        CompletudeAlbum(letras=True, tags=True, capa=True, booklet=True),
    )
    assert completo
    assert final == str(tmp_path / "Album")
    # Pasta limpa sem auditoria: marcador volta.
    final, completo = finalizar_pasta_album(final, CompletudeAlbum(letras=True))
    assert not completo
    assert final == str(pasta)


def test_motivo_repetido_agrega_uma_vez():
    assert agregar_motivos(["por completar: letras"] * 7) == [
        "por completar: letras (7 faixas)"
    ]
    assert agregar_motivos(["a", "b", "a"]) == ["a (2 faixas)", "b"]


def test_renderer_sem_branco_entre_faixas_e_painel_respira():
    texto = ui.juntar_blocos(
        ui.Bloco.faixa(["Baixando: Faixa", "Concluído: Faixa"]),
        ui.Bloco.faixa(["Baixando: Outra", "Concluído: Outra"]),
    )
    assert "\n\n" not in texto
    com_painel = ui.juntar_blocos(
        ui.Bloco.painel(["PAINEL"]), ui.Bloco.faixa(["Baixando: Faixa"])
    )
    assert com_painel.count("\n\n") == 1


def test_gate_ordem_blocos():
    gate, token = ui.registrar_ordem_blocos(["01/02", "02/02"])
    emitidos = []
    try:
        gate.guardar("02/02", "[02/02] segunda", "\n", True)
        gate.concluir("02/02", lambda texto, end, sempre: emitidos.append(texto))
        assert emitidos == []
        gate.guardar("01/02", "[01/02] primeira", "\n", True)
        gate.concluir("01/02", lambda texto, end, sempre: emitidos.append(texto))
    finally:
        ui.encerrar_ordem_blocos(gate, token)
    assert emitidos == ["[01/02] primeira", "[02/02] segunda"]


def test_capa_candidata_nao_rebaixa(tmp_path):
    atual = _png(100, 100)
    menor = tmp_path / "menor.png"
    menor.write_bytes(_png(10, 10))
    maior = tmp_path / "maior.png"
    maior.write_bytes(_png(200, 200))
    assert not metadata._candidata_substitui_capa([atual], str(menor))
    assert metadata._candidata_substitui_capa([atual], str(maior))
    assert metadata._candidata_substitui_capa([], str(menor))
    assert not metadata._candidata_substitui_capa([b"ilegivel"], str(maior))


def test_eventos_parcial_no_relatorio_e_resumo():
    relatorio = {
        "faixas": [
            {
                "numero": "01",
                "id": "1",
                "identificacao": {"titulo": "Faixa"},
                "download": {"situacao": "parcial", "motivo": "por completar: letras"},
            },
            {
                "numero": "02",
                "id": "2",
                "identificacao": {"titulo": "Outra"},
                "download": {"situacao": "concluido", "motivo": ""},
            },
        ]
    }
    falhas = events._falhas_do_relatorio(relatorio)
    assert len(falhas) == 1
    assert falhas[0]["parcial"] is True
    assert falhas[0]["situacao"] == "parcial"


def test_retry_descobre_parcial_na_sentinela(tmp_path):
    pasta = tmp_path / "[INCOMPLETE] Album"
    pasta.mkdir()
    (pasta / ".streamrip.json").write_text(
        json.dumps(
            {
                "album_id": "album-1",
                "album": "Album",
                "tracks": [
                    {
                        "id": "track-1",
                        "title": "Faixa",
                        "success": False,
                        "parcial": True,
                        "incompletudes": ["letras", "capa"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    pendente = retry_missing.read_pending(str(pasta))
    assert pendente is not None
    assert pendente.tracks[0].situacao == "parcial"
    assert "letras" in pendente.tracks[0].motivo
    assert retry_missing.find_pending(str(tmp_path))


def test_dados_resumo_parcial_com_motivo():
    dados = downloader.dados_resumo(
        [
            {
                "titulo": "Faixa",
                "status": "partial",
                "indice": "01/01",
                "motivo": "por completar: letras",
                "erro": "por completar: letras",
            }
        ],
        ["por completar: letras"],
    )
    texto = json.dumps(dados, default=str, ensure_ascii=False)
    assert "Faixa" in texto
    assert "por completar: letras" in texto


def test_auditoria_respeita_tags_desligadas(tmp_path):
    from types import SimpleNamespace

    caminho = _faixa(tmp_path, completa=True)
    audio = FLAC(caminho)
    del audio["TITLE"]
    del audio["TITLESORT"]
    audio.save()
    settings = SimpleNamespace(
        no_track_title_tag=True,
        lyrics_format="lrc",
        lyrics_location="embutida",
    )
    assert auditar_faixa_existente(caminho, "track-1", settings=settings) == ()
    assert "tags" in auditar_faixa_existente(caminho, "track-1")


def test_auditoria_exige_formato_e_local_pedidos(tmp_path):
    from types import SimpleNamespace

    caminho = _faixa(tmp_path, completa=True)
    ttml = SimpleNamespace(lyrics_format="ttml", lyrics_location="embutida")
    assert "letras" in auditar_faixa_existente(caminho, "track-1", settings=ttml)
    arquivo = SimpleNamespace(lyrics_format="lrc", lyrics_location="arquivo")
    assert "letras" in auditar_faixa_existente(caminho, "track-1", settings=arquivo)
    (tmp_path / "01. Faixa.lrc").write_text("[00:01.000]Verso\n", encoding="utf-8")
    assert auditar_faixa_existente(caminho, "track-1", settings=arquivo) == ()


def test_renderer_local_e_gate_atalho():
    renderer = ui.renderer()
    assert renderer is not None
    assert ui.Bloco.faixa(["", "Baixando", "", "Concluído"]).texto == (
        "Baixando\nConcluído"
    )
    assert ui.respiro_entre(ui.TipoBloco.PAINEL, ui.TipoBloco.FAIXA)
    assert not ui.respiro_entre(ui.TipoBloco.FAIXA, ui.TipoBloco.FAIXA)
    assert ui.juntar_blocos(ui.Bloco.linha("a"), ui.Bloco.linha("b")) == "a\nb"
    ui.definir_atalho(True)
    try:
        assert ui.estado.atalho is True
    finally:
        ui.definir_atalho(False)


def test_retry_sentinela_invalida_e_sem_parcial(tmp_path):
    pasta = tmp_path / "Album"
    pasta.mkdir()
    (pasta / ".streamrip.json").write_text("{quebrado", encoding="utf-8")
    assert retry_missing.read_pending(str(pasta)) is None
    (pasta / ".streamrip.json").write_text(
        json.dumps(
            {
                "album_id": "album-1",
                "tracks": [{"id": "1", "title": "Faixa", "success": True}],
            }
        ),
        encoding="utf-8",
    )
    assert retry_missing.read_pending(str(pasta)) is None


def test_eventos_resumo_conta_parciais():
    events.reiniciar()
    try:
        resumo = events.resumo_sessao()
        assert resumo["faixas_parciais"] == 0
    finally:
        events.reiniciar()


def test_ponte_local_renderer_e_faixa(monkeypatch):
    chamadas = []

    class TerminalFake:
        def configure(self, **kwargs):
            chamadas.append(("configure", kwargs))

        def apresentacao(self):
            return self

        def painel(self, titulo, **kwargs):
            return [f"painel {titulo}"]

        def emitir_blocos(self, *blocos, sempre=False):
            chamadas.append(("emitir", [b.texto for b in blocos], sempre))

        def header(self, *args, **kwargs):
            chamadas.append(("header", args))

        def summary(self, *args, **kwargs):
            chamadas.append(("summary", args))

        def summary_downloads(self, *args, **kwargs):
            chamadas.append(("summary_downloads", args, kwargs))

        def separator(self):
            chamadas.append(("separator",))

        def set_track_index(self, indice):
            return indice

        def begin_track_view(self, parallel=False):
            return "vista"

        def end_track_view(self, token):
            chamadas.append(("end", token))

        def reset_track_index(self, token):
            chamadas.append(("reset", token))

        def step_inline(self, mensagem):
            chamadas.append(("step_inline", mensagem))

        def emit(self, mensagem):
            chamadas.append(("emit", mensagem))

        def emit_always(self, mensagem):
            chamadas.append(("emit_always", mensagem))

        def step(self, mensagem):
            chamadas.append(("step", mensagem))

        def ok(self, mensagem):
            chamadas.append(("ok", mensagem))

        def warn(self, mensagem):
            chamadas.append(("warn", mensagem))

        def error(self, mensagem):
            chamadas.append(("error", mensagem))

        def detail(self, mensagem, indent=4):
            chamadas.append(("detail", mensagem, indent))

        def progress(self, mensagem):
            chamadas.append(("progress", mensagem))

        def anotar_ramo(self, rotulo, *itens):
            chamadas.append(("ramo", rotulo, itens))

        def lyrics(self, mensagem):
            chamadas.append(("lyrics", mensagem))

        def done(self, mensagem):
            chamadas.append(("done", mensagem))

        def skip(self, mensagem):
            chamadas.append(("skip", mensagem))

        def finish_track_view(self, titulo, sucesso=True):
            chamadas.append(("finish", titulo, sucesso))

    renderer = ui._RendererLocal(TerminalFake())
    renderer.configure(quiet=False)
    renderer.painel("Album", pares=[("Faixas", "7")])
    renderer.cabecalho("album", [])
    renderer.resumo("Resumo", [])
    renderer.resumo_downloads("album", "Album", 6, 7, partial=1)
    renderer.separador()
    with renderer.bloco_faixa("01/07") as faixa:
        faixa.baixando("Baixando")
        faixa.etapa("Tags")
        faixa.anotar_ramo("Letras", "PT")
        faixa.letras("Letra")
        faixa.audio_transferido("Audio")
        faixa.existente("Já existe")
        faixa.concluir("Faixa", False)
    renderer.linha_viva("viva")
    renderer.limpar_linha_viva()
    renderer.permanente("linha")
    renderer.permanente("sempre", sempre=True)
    renderer.etapa("etapa")
    renderer.ok("ok")
    renderer.aviso("aviso")
    renderer.erro("erro")
    renderer.detalhe("detalhe")
    assert ("summary_downloads", ("album", "Album", 6, 7), {"partial": 1}) in chamadas
    assert ("finish", "Faixa", False) in chamadas


def test_marcador_destino_ocupado_e_pasta_ausente(tmp_path, monkeypatch):
    from qobuz_dl.downloads import completude

    monkeypatch.setattr(completude, "_marcar_nucleo", None)
    monkeypatch.setattr(completude, "_finalizar_nucleo", None)
    monkeypatch.setattr(completude, "_CompletudeNucleo", None)
    assert completude.marcar_pasta_incompleta(str(tmp_path / "nada")) == str(
        tmp_path / "nada"
    )
    origem = tmp_path / "[INCOMPLETE] Album"
    origem.mkdir()
    destino = tmp_path / "Album"
    destino.mkdir()
    (destino / "outro.flac").write_bytes(b"x")
    final, completo = completude.finalizar_pasta_album(
        str(origem),
        CompletudeAlbum(letras=True, tags=True, capa=True, booklet=True),
    )
    assert not completo
    assert final == str(origem)
    assert completude.marcar_pasta_incompleta(str(origem)) == str(origem)
    limpa = tmp_path / "Limpa"
    limpa.mkdir()
    assert completude.marcar_pasta_incompleta(str(limpa)) == str(
        tmp_path / "[INCOMPLETE] Limpa"
    )


def test_auditoria_mp3_e_sem_capa_quando_desligada(tmp_path):
    from mutagen.id3 import APIC, COMM, ID3, TALB, TIT2, TPE1, TRCK, TXXX

    caminho = tmp_path / "faixa.mp3"
    caminho.write_bytes(b"\xff\xfb" + b"\x00" * 200)
    tags = ID3()
    tags.add(TIT2(encoding=3, text="Faixa"))
    tags.add(TALB(encoding=3, text="Album"))
    tags.add(TPE1(encoding=3, text="Artista"))
    tags.add(TRCK(encoding=3, text="1"))
    tags.add(TXXX(encoding=3, desc="QOBUZTRACKID", text="track-1"))
    tags.add(TXXX(encoding=3, desc="TITLESORT", text="Faixa"))
    tags.add(TXXX(encoding=3, desc="ALBUMSORT", text="Album"))
    tags.add(
        COMM(
            encoding=3,
            lang="por",
            desc="",
            text="Qualidade: MP3\nhttps://open.qobuz.com/track/1",
        )
    )
    tags.add(APIC(encoding=3, mime="image/png", type=3, desc="cover", data=_png(8, 8)))
    tags.save(caminho)
    assert auditar_faixa_existente(str(caminho), "track-1", fetch_lyrics=False) == ()


def test_auditoria_mp3_uslt_e_lrc_sem_fracao(tmp_path):
    from types import SimpleNamespace

    from mutagen.id3 import USLT

    caminho = tmp_path / "faixa.mp3"
    caminho.write_bytes(b"\xff\xfb" + b"\x00" * 200)
    from mutagen.id3 import APIC, COMM, ID3, TALB, TIT2, TPE1, TRCK, TXXX

    tags = ID3()
    tags.add(TIT2(encoding=3, text="Faixa"))
    tags.add(TALB(encoding=3, text="Album"))
    tags.add(TPE1(encoding=3, text="Artista"))
    tags.add(TRCK(encoding=3, text="1"))
    tags.add(TXXX(encoding=3, desc="QOBUZTRACKID", text="track-1"))
    tags.add(TXXX(encoding=3, desc="TITLESORT", text="Faixa"))
    tags.add(TXXX(encoding=3, desc="ALBUMSORT", text="Album"))
    tags.add(
        COMM(
            encoding=3,
            lang="por",
            desc="",
            text="Qualidade: MP3\nhttps://open.qobuz.com/track/1",
        )
    )
    tags.add(APIC(encoding=3, mime="image/png", type=3, desc="cover", data=_png(8, 8)))
    tags.add(USLT(encoding=3, lang="por", desc="", text="[00:12]Verso"))
    tags.save(caminho)
    settings = SimpleNamespace(lyrics_format="lrc", lyrics_location="embutida")
    assert auditar_faixa_existente(str(caminho), "track-1", settings=settings) == ()
    arquivo = SimpleNamespace(lyrics_format="lrc", lyrics_location="arquivo")
    (tmp_path / "faixa.lrc").write_text("[00:12:50]Verso\n", encoding="utf-8")
    assert auditar_faixa_existente(str(caminho), "track-1", settings=arquivo) == ()
