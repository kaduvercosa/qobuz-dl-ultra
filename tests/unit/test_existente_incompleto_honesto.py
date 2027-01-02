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
