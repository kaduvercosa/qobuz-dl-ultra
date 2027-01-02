"""Organize: relacionados faixa/álbum e pasta vazia (desenho aprovado).

Relacionado da faixa (mesmo stem, sufixos ampliados, caixa-insensível)
acompanha e renomeia junto; relacionado do álbum conhecido acompanha
quando a pasta inteira muda; desconhecido/lixo de SO fica e avisa,
mantendo a pasta (decisão do Eduardo, 2026-12-23). Pasta esvaziada pela
execução (e pais vazios até, sem incluir, a raiz) é removida; dry-run
lista, journal registra removidas/criadas e o undo recria a origem e
limpa o destino vazio. Paridade com o tidal-dl-ultra (PR #137).
"""

import json
import os
import pathlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from qobuz_dl import library_organizer as organizer

pytestmark = pytest.mark.unit


def _attrs(title="Um", number="01", disc="01", disc_count="1", album="Meu álbum"):
    return {
        "track_title": title,
        "track_title_base": title,
        "album_title": album,
        "album_title_base": album,
        "album_artist": "Artista",
        "track_artist": "Artista",
        "artist": "Artista",
        "track_number": number,
        "disc_number": disc,
        "disc_count": disc_count,
        "year": "2020",
        "ExplicitFlag": "",
    }


_PADRAO = {
    "velha1.flac": _attrs("Um", "01"),
    "velha2.flac": _attrs("Dois", "02"),
}


def _metadata(monkeypatch, mapa=None):
    tabela = {**_PADRAO, **(mapa or {})}

    def fake(path, *_args):
        return dict(tabela[os.path.basename(path)])

    monkeypatch.setattr(organizer, "metadata_for_file", fake)


def _biblioteca(tmp_path: Path):
    """raiz/artista-velho/album-velho com 2 faixas; devolve (raiz, pasta)."""
    raiz = tmp_path / "musica"
    pasta = raiz / "artista-velho" / "album-velho"
    pasta.mkdir(parents=True)
    (pasta / "velha1.flac").write_bytes(b"audio dummy")
    (pasta / "velha2.flac").write_bytes(b"audio dummy")
    return raiz, pasta


def _organizar(raiz, tmp_path, **kwargs):
    return organizer.organize_directory(
        str(raiz),
        folder_format=kwargs.pop("folder_format", "{album_artist}/{album_title}"),
        track_format=kwargs.pop("track_format", "{track_number} - {track_title}"),
        multiple_disc_track_format="{disc_number}.{track_number} - {track_title}",
        journal_base=str(tmp_path / "config"),
        **kwargs,
    )


def _destino(resultado):
    faixa = next(m for m in resultado["changes"] if m["tipo"] == "faixa")
    return os.path.dirname(faixa["destination"])


def test_relacionados_faixa_album_e_pasta_vazia_com_undo(tmp_path, monkeypatch):
    _metadata(monkeypatch)
    raiz, pasta = _biblioteca(tmp_path)
    # Da faixa: sufixos ampliados, caixa-insensível e capa da faixa.
    for nome in (
        "VELHA1.LRC",
        "velha1.cue",
        "velha1.log",
        "velha1.nfo",
        "velha1.missing.txt",
        "velha1.jpg",
        "velha2.txt",
    ):
        (pasta / nome).write_text("x", encoding="utf-8")
    # Do álbum: conhecidos, inclusive subpasta de arte preservada.
    for nome in (
        "cover.jpg",
        ".streamrip.json",
        ".report.json",
        ".report.json.journal",
        "report.html",
        "Meu álbum - Tracklist.txt",
        "Digital Booklet.txt",
        "booklet.pdf",
        "03 - Falta.missing.txt",
    ):
        (pasta / nome).write_text("x", encoding="utf-8")
    (pasta / "Scans").mkdir()
    (pasta / "Scans" / "foto.png").write_bytes(b"x")

    previa = _organizar(raiz, tmp_path, dry_run=True, show_files=True)
    assert previa["errors"] == 0 and previa["avisos"] == []
    assert previa["sidecars_faixa"] == 7
    assert previa["sidecars_album"] == 10
    assert previa["sidecars"] == 17
    seriam = {
        os.path.relpath(p, raiz) for p in previa["pastas_vazias_seriam_removidas"]
    }
    assert seriam == {
        os.path.join("artista-velho", "album-velho"),
        os.path.join("artista-velho", "album-velho", "Scans"),
        "artista-velho",
    }
    assert (pasta / "velha1.flac").exists()  # dry-run não move nem apaga

    resultado = _organizar(raiz, tmp_path)
    destino = _destino(resultado)
    assert resultado["errors"] == 0
    for nome in (
        "01 - Um.LRC",
        "01 - Um.cue",
        "01 - Um.log",
        "01 - Um.nfo",
        "01 - Um.missing.txt",
        "01 - Um.jpg",
        "02 - Dois.txt",
        "cover.jpg",
        ".streamrip.json",
        ".report.json",
        ".report.json.journal",
        "report.html",
        "Meu álbum - Tracklist.txt",
        "Digital Booklet.txt",
        "booklet.pdf",
        "03 - Falta.missing.txt",
    ):
        assert os.path.isfile(os.path.join(destino, nome)), nome
    assert os.path.isfile(os.path.join(destino, "Scans", "foto.png"))
    # Pasta antiga e pai vazios somem; a raiz nunca.
    assert not pasta.exists()
    assert not (raiz / "artista-velho").exists()
    assert raiz.is_dir()
    assert len(resultado["pastas_vazias_removidas"]) == 3
    assert resultado["pastas_mantidas"] == []

    # Segunda execução: idempotente, nada a mover nem apagar.
    segunda = _organizar(raiz, tmp_path)
    assert segunda["planned"] == 0 and segunda["moved"] == 0
    assert segunda["pastas_vazias_removidas"] == []
    assert os.path.isdir(destino)

    # Journal append-only: cabeçalho + state.jsonl fundidos na leitura.
    journal = organizer._ler_journal(
        str(tmp_path / "config" / "organize_undo" / resultado["run_id"])
    )
    assert len(journal["pastas_removidas"]) == 3
    assert journal["status"] == "concluida"
    assert all(m["state"] == "done" for m in journal["moves"])
    assert destino in journal["pastas_criadas"]
    assert {m["tipo"] for m in journal["moves"]} == {
        "faixa",
        "relacionado_faixa",
        "relacionado_album",
    }

    desfeito = organizer.undo_run(str(tmp_path / "config"), resultado["run_id"])
    assert desfeito["restored"] == resultado["moved"]
    assert desfeito["pastas_recriadas"] == 3
    assert desfeito["pastas_destino_removidas"] >= 2
    assert (pasta / "velha1.flac").is_file()
    assert (pasta / "VELHA1.LRC").is_file()
    assert (pasta / "Scans" / "foto.png").is_file()
    assert not os.path.exists(destino)  # destino vazio limpo no undo
    assert not (raiz / "Artista").exists()


def test_desconhecido_e_lixo_so_ficam_e_avisam_mantendo_pasta(tmp_path, monkeypatch):
    _metadata(monkeypatch)
    raiz, pasta = _biblioteca(tmp_path)
    (pasta / "cover.jpg").write_bytes(b"x")
    sobras = (
        ".DS_Store",
        "Thumbs.db",
        "desktop.ini",
        "velha1.flac.part",
        "desconhecido.xyz",
        "notas.docx",
        "letra-solta.lrc",
    )
    for nome in sobras:
        (pasta / nome).write_text("x", encoding="utf-8")
    (pasta / "Extras").mkdir()
    (pasta / "Extras" / "coisa.xyz").write_text("x", encoding="utf-8")

    previa = _organizar(raiz, tmp_path, dry_run=True)
    assert previa["pastas_vazias_seriam_removidas"] == []
    assert {os.path.basename(a["source"]) for a in previa["avisos"]} == set(sobras) | {
        "coisa.xyz"
    }
    mantidas = {os.path.relpath(m["pasta"], raiz) for m in previa["pastas_mantidas"]}
    assert mantidas == {
        os.path.join("artista-velho", "album-velho"),
        "artista-velho",
    }

    resultado = _organizar(raiz, tmp_path)
    destino = _destino(resultado)
    assert os.path.isfile(os.path.join(destino, "cover.jpg"))
    for nome in sobras:  # desconhecido/lixo: fica, nunca é movido nem apagado
        assert (pasta / nome).is_file(), nome
        assert not os.path.exists(os.path.join(destino, nome)), nome
    assert (pasta / "Extras" / "coisa.xyz").is_file()
    assert pasta.is_dir() and (raiz / "artista-velho").is_dir()
    assert resultado["pastas_vazias_removidas"] == []
    motivos = " ".join(m["motivo"] for m in resultado["pastas_mantidas"])
    assert ".DS_Store" in motivos
    razoes = " ".join(a["reason"] for a in resultado["avisos"])
    assert "lixo de sistema" in razoes and "desconhecido" in razoes


def test_aninhado_symlink_e_vazia_preexistente_ficam(tmp_path, monkeypatch):
    _metadata(
        monkeypatch,
        {"solto.flac": _attrs("", "01", album="Outro")},
    )
    raiz, pasta = _biblioteca(tmp_path)
    (pasta / "cover.jpg").write_bytes(b"x")
    aninhado = pasta / "outro-album"
    aninhado.mkdir()
    (aninhado / "solto.flac").write_bytes(b"audio dummy")  # sem TITLE
    (aninhado / "cover.jpg").write_bytes(b"y")
    (pasta / "vazia-antes").mkdir()
    (raiz / "vazia-alheia").mkdir()
    try:
        os.symlink(pasta / "cover.jpg", pasta / "capa-link.jpg")
    except (OSError, NotImplementedError):
        pytest.skip("sem symlink neste sistema")

    resultado = _organizar(raiz, tmp_path)
    destino = _destino(resultado)
    assert os.path.isfile(os.path.join(destino, "01 - Um.flac"))
    assert os.path.isfile(os.path.join(destino, "cover.jpg"))
    # Aninhado não é relacionado deste álbum; symlink e vazias ficam.
    assert (aninhado / "cover.jpg").is_file()
    assert (aninhado / "solto.flac").is_file()
    assert os.path.islink(pasta / "capa-link.jpg")
    assert (pasta / "vazia-antes").is_dir()
    assert (raiz / "vazia-alheia").is_dir()  # pré-vazia alheia nunca some
    assert pasta.is_dir()
    razoes = " ".join(a["reason"] for a in resultado["avisos"])
    assert "aninhado" in razoes and "link simbólico" in razoes


def test_so_renomeia_faixa_relacionado_renomeia_e_pasta_fica(tmp_path, monkeypatch):
    _metadata(monkeypatch)
    raiz = tmp_path / "musica"
    pasta = raiz / "Artista" / "Meu álbum"
    pasta.mkdir(parents=True)
    (pasta / "velha1.flac").write_bytes(b"audio dummy")
    (pasta / "velha1.cue").write_text("x", encoding="utf-8")
    (pasta / "cover.jpg").write_bytes(b"x")
    (pasta / "desconhecido.xyz").write_text("x", encoding="utf-8")

    resultado = _organizar(raiz, tmp_path)
    assert resultado["errors"] == 0
    assert (pasta / "01 - Um.flac").is_file()
    assert (pasta / "01 - Um.cue").is_file()  # não fica órfão com stem velho
    assert (pasta / "cover.jpg").is_file()
    assert (pasta / "desconhecido.xyz").is_file()
    assert resultado["avisos"] == []  # pasta não muda: sem aviso à toa
    assert resultado["pastas_vazias_removidas"] == []
    assert resultado["sidecars_faixa"] == 1 and resultado["sidecars_album"] == 0


def test_raiz_da_biblioteca_nao_move_acompanhantes_nem_bloqueia(tmp_path, monkeypatch):
    _metadata(monkeypatch)
    raiz = tmp_path / "musica"
    raiz.mkdir(parents=True)
    (raiz / "velha1.flac").write_bytes(b"audio dummy")
    (raiz / "cover.jpg").write_bytes(b"x")
    (raiz / "desconhecido.xyz").write_text("x", encoding="utf-8")

    resultado = _organizar(raiz, tmp_path)
    assert resultado["errors"] == 0 and resultado["tracks"] == 1
    assert (raiz / "cover.jpg").is_file()
    assert (raiz / "desconhecido.xyz").is_file()
    assert raiz.is_dir()
    assert any("raiz da biblioteca" in a["reason"] for a in resultado["avisos"])


def test_multi_disco_ativos_do_pai_acompanham_e_pastas_somem(tmp_path, monkeypatch):
    _metadata(
        monkeypatch,
        {
            "velha1.flac": _attrs("Um", "01", disc="01", disc_count="2"),
            "velha2.flac": _attrs("Dois", "01", disc="02", disc_count="2"),
        },
    )
    raiz = tmp_path / "musica"
    pasta = raiz / "album-velho"
    (pasta / "CD 01").mkdir(parents=True)
    (pasta / "CD 02").mkdir(parents=True)
    (pasta / "CD 01" / "velha1.flac").write_bytes(b"audio dummy")
    (pasta / "CD 02" / "velha2.flac").write_bytes(b"audio dummy")
    (pasta / "cover.jpg").write_bytes(b"x")  # ativo na pasta-pai
    (pasta / "Digital Booklet.txt").write_text("x", encoding="utf-8")
    (pasta / "CD 01" / "velha1.lrc").write_text("x", encoding="utf-8")

    resultado = _organizar(raiz, tmp_path)
    assert resultado["errors"] == 0
    destino = _destino(resultado)
    # destino é a pasta do disco da 1ª faixa; o álbum é o pai dela.
    album = os.path.dirname(destino)
    assert os.path.isfile(os.path.join(album, "cover.jpg"))
    assert os.path.isfile(os.path.join(album, "Digital Booklet.txt"))
    assert os.path.isfile(os.path.join(album, "CD 01", "01 - Um.lrc"))
    assert os.path.isfile(os.path.join(album, "CD 02", "01 - Dois.flac"))
    assert not pasta.exists()


def test_multi_disco_achatado_ativo_do_disco_vai_para_raiz_do_album(
    tmp_path, monkeypatch
):
    _metadata(
        monkeypatch,
        {
            "velha1.flac": _attrs("Um", "01", disc="01", disc_count="2"),
            "velha2.flac": _attrs("Dois", "01", disc="02", disc_count="2"),
        },
    )
    raiz = tmp_path / "musica"
    pasta = raiz / "album-velho"
    (pasta / "CD 01").mkdir(parents=True)
    (pasta / "CD 02").mkdir(parents=True)
    (pasta / "CD 01" / "velha1.flac").write_bytes(b"audio dummy")
    (pasta / "CD 02" / "velha2.flac").write_bytes(b"audio dummy")
    (pasta / "CD 01" / "cover.jpg").write_bytes(b"x")

    resultado = _organizar(raiz, tmp_path, multiple_disc_one_dir=True)
    assert resultado["errors"] == 0
    destino = _destino(resultado)
    assert os.path.isfile(os.path.join(destino, "cover.jpg"))
    assert not os.path.exists(os.path.join(destino, "CD 01"))
    assert not pasta.exists()


def test_destinos_diferentes_na_mesma_pasta_bloqueiam_sem_mover_capa(
    tmp_path, monkeypatch
):
    # Faixas da mesma pasta com álbuns/destinos diferentes: não dá para
    # saber de quem é a capa; o álbum inteiro bloqueia, nada parcial.
    _metadata(
        monkeypatch,
        {
            "velha1.flac": _attrs("Um", "01"),
            "velha2.flac": _attrs("Dois", "01", album="Outro álbum"),
        },
    )
    raiz, pasta = _biblioteca(tmp_path)
    (pasta / "cover.jpg").write_bytes(b"x")

    resultado = _organizar(raiz, tmp_path)
    assert resultado["errors"] >= 1 and resultado["moved"] == 0
    assert (pasta / "velha1.flac").is_file()
    assert (pasta / "velha2.flac").is_file()
    assert (pasta / "cover.jpg").is_file()


def test_destino_de_relacionado_ocupado_bloqueia_album(tmp_path, monkeypatch):
    _metadata(monkeypatch)
    raiz, pasta = _biblioteca(tmp_path)
    (pasta / "cover.jpg").write_bytes(b"x")
    previa = _organizar(raiz, tmp_path, dry_run=True)
    destino = _destino(previa)
    os.makedirs(destino)
    with open(os.path.join(destino, "cover.jpg"), "wb") as fh:
        fh.write(b"outro")

    resultado = _organizar(raiz, tmp_path)
    assert resultado["errors"] >= 1 and resultado["moved"] == 0
    assert (pasta / "velha1.flac").is_file()  # nada parcial
    assert (pasta / "cover.jpg").read_bytes() == b"x"
    with open(os.path.join(destino, "cover.jpg"), "rb") as fh:
        assert fh.read() == b"outro"


def test_conflito_caixa_insensivel_bloqueia_sem_perder(tmp_path, monkeypatch):
    _metadata(
        monkeypatch,
        {
            "velha1.flac": _attrs("Um", "01"),
            "velha2.flac": _attrs("UM", "01"),
        },
    )
    raiz, pasta = _biblioteca(tmp_path)

    resultado = _organizar(raiz, tmp_path)
    assert resultado["errors"] >= 1 and resultado["moved"] == 0
    assert (pasta / "velha1.flac").is_file()
    assert (pasta / "velha2.flac").is_file()


def test_undo_journal_antigo_sem_pastas_nao_apaga_destino(tmp_path, monkeypatch):
    _metadata(monkeypatch)
    raiz, pasta = _biblioteca(tmp_path)
    resultado = _organizar(raiz, tmp_path)
    destino = _destino(resultado)
    run_dir = tmp_path / "config" / "organize_undo" / resultado["run_id"]
    journal_path = run_dir / "journal.json"
    # Journal antigo de verdade: estados embutidos nos movimentos,
    # sem state.jsonl e sem os campos de pastas.
    journal = organizer._ler_journal(str(run_dir))
    for campo in (
        "pastas_criadas",
        "pastas_removidas",
        "pastas_seriam_removidas",
        "pastas_mantidas",
    ):
        journal.pop(campo, None)
    journal_path.write_text(json.dumps(journal), encoding="utf-8")
    (run_dir / "state.jsonl").unlink()

    desfeito = organizer.undo_run(str(tmp_path / "config"), "last")
    assert desfeito["restored"] == resultado["moved"]
    assert (pasta / "velha1.flac").is_file()
    assert os.path.isdir(destino)  # sem registro, pasta alheia não é apagada


def test_cmd_resumo_separa_faixa_album_pastas_e_avisos(tmp_path, monkeypatch):
    _metadata(monkeypatch)
    raiz, pasta = _biblioteca(tmp_path)
    (pasta / "velha1.cue").write_text("x", encoding="utf-8")
    (pasta / "cover.jpg").write_bytes(b"x")
    (pasta / ".DS_Store").write_text("x", encoding="utf-8")
    output = []
    for name in ("emit", "step", "ok", "warn", "error"):
        monkeypatch.setattr(organizer.ui, name, output.append)
    args = SimpleNamespace(
        DIR=str(raiz),
        dry_run=True,
        show_files=True,
        include_playlists=False,
        no_undo=False,
        undo=None,
        undo_list=False,
    )
    rc = organizer.cmd_organize(
        args,
        directory=str(raiz),
        journal_base=str(tmp_path / "config"),
        folder_format="{album_artist}/{album_title}",
        track_format="{track_number} - {track_title}",
        multiple_disc_track_format="{disc_number}.{track_number} - {track_title}",
    )
    assert rc == 0
    saida = "\n".join(output)
    assert "Relacionados da faixa" in saida
    assert "Relacionados do álbum" in saida
    assert "Pastas vazias que seriam removidas" in saida
    assert "Pastas mantidas com sobra" in saida
    assert ".DS_Store" in saida
    assert (pasta / "velha1.flac").exists()  # dry-run


def test_destino_symlink_quebrado_bloqueia_e_nao_e_trocado(tmp_path, monkeypatch):
    # devin tidal PR #137: exists() segue o link e via destino livre; o
    # rename substituía o link quebrado e o undo não o restaurava.
    _metadata(monkeypatch)
    raiz, pasta = _biblioteca(tmp_path)
    (pasta / "velha1.cue").write_text("x", encoding="utf-8")
    previa = _organizar(raiz, tmp_path, dry_run=True)
    destino = _destino(previa)
    os.makedirs(destino)
    try:
        os.symlink(
            "/disco-externo-desconectado/01 - Um.cue",
            os.path.join(destino, "01 - Um.cue"),
        )
    except (OSError, NotImplementedError):
        pytest.skip("sem symlink neste sistema")

    resultado = _organizar(raiz, tmp_path)
    assert resultado["errors"] >= 1 and resultado["moved"] == 0
    assert (pasta / "velha1.flac").is_file() and (pasta / "velha1.cue").is_file()
    assert os.path.islink(os.path.join(destino, "01 - Um.cue"))


def test_capa_do_album_nao_vira_capa_de_faixa_cover(tmp_path, monkeypatch):
    # devin tidal PR #137: faixa ``Cover.flac`` roubava o ``cover.jpg``.
    _metadata(
        monkeypatch,
        {"Cover.flac": _attrs("Um", "01"), "01 - Um.flac": _attrs("Um", "01")},
    )
    raiz = tmp_path / "musica"
    pasta = raiz / "Artista" / "Meu álbum"
    pasta.mkdir(parents=True)
    (pasta / "Cover.flac").write_bytes(b"audio dummy")
    (pasta / "cover.jpg").write_bytes(b"capa do album")
    (pasta / "Cover.lrc").write_text("letra", encoding="utf-8")

    # Renomeação na mesma pasta: capa fica com o nome do álbum.
    resultado = _organizar(raiz, tmp_path)
    assert resultado["errors"] == 0
    assert (pasta / "01 - Um.flac").is_file()
    assert (pasta / "01 - Um.lrc").is_file()
    assert (pasta / "cover.jpg").read_bytes() == b"capa do album"
    assert not (pasta / "01 - Um.jpg").exists()

    # Mudança de pasta: capa acompanha como relacionado do álbum.
    resultado = _organizar(
        raiz, tmp_path, folder_format="{album_artist}/{album_title} (2020)"
    )
    destino = _destino(resultado)
    assert os.path.isfile(os.path.join(destino, "cover.jpg"))
    assert not os.path.exists(os.path.join(destino, "01 - Um.jpg"))
    assert resultado["sidecars_album"] >= 1


def test_sidecar_unicode_casefold_comprimento_diferente(tmp_path, monkeypatch):
    # devin tidal PR #137: casefold de ﬀ vira ff (comprimento muda).
    _metadata(monkeypatch, {"ﬀaixa.flac": _attrs("Um", "01")})
    raiz = tmp_path / "musica"
    pasta = raiz / "album-velho"
    pasta.mkdir(parents=True)
    (pasta / "ﬀaixa.flac").write_bytes(b"audio dummy")
    (pasta / "FFAIXA.LRC").write_text("letra", encoding="utf-8")

    resultado = _organizar(raiz, tmp_path)
    destino = _destino(resultado)
    assert resultado["errors"] == 0
    assert os.path.isfile(os.path.join(destino, "01 - Um.LRC"))


def test_multi_disco_qualidade_mista_uma_pasta_de_album(tmp_path, monkeypatch):
    # devin PR #95: agregado por pasta física separava CD 01 de CD 02 e
    # o {quality_tag} gerava dois destinos, bloqueando o álbum inteiro.
    from ultra_core.qualidade import QualidadeReal

    mapa = {
        "velha1.flac": {
            **_attrs("Um", "01", disc="01", disc_count="2"),
            "_qualidade_real": QualidadeReal(formato="FLAC", bits=16, taxa_hz=44100),
        },
        "velha2.flac": {
            **_attrs("Dois", "01", disc="02", disc_count="2"),
            "_qualidade_real": QualidadeReal(formato="FLAC", bits=24, taxa_hz=96000),
        },
    }
    _metadata(monkeypatch, mapa)
    raiz = tmp_path / "musica"
    pasta = raiz / "album-velho"
    (pasta / "CD 01").mkdir(parents=True)
    (pasta / "CD 02").mkdir(parents=True)
    (pasta / "CD 01" / "velha1.flac").write_bytes(b"audio dummy")
    (pasta / "CD 02" / "velha2.flac").write_bytes(b"audio dummy")
    (pasta / "cover.jpg").write_bytes(b"x")

    resultado = _organizar(
        raiz,
        tmp_path,
        folder_format="{album_artist}/{album_title} [{quality_tag}]",
    )
    assert resultado["errors"] == 0
    albuns = {
        os.path.dirname(os.path.dirname(m["destination"]))
        for m in resultado["changes"]
        if m["tipo"] == "faixa"
    }
    assert len(albuns) == 1  # uma pasta só, com a qualidade mista real
    album = albuns.pop()
    assert "24" in album and "96" in album and "16" in album and "44.1" in album
    assert os.path.isfile(os.path.join(album, "cover.jpg"))
    assert not pasta.exists()


def test_album_misto_uma_pasta_so_com_capa_e_booklet(tmp_path, monkeypatch):
    # Álbum misto NÃO se divide por qualidade: uma pasta só preserva
    # o álbum como unidade (ordem das faixas, capa e booklet
    # juntos) e a etiqueta lista as qualidades reais sondadas sem
    # prometer o teto da maior; dividir quebraria o álbum em pastas
    # parciais, cada uma fingindo ser o álbum com parte das faixas.
    from ultra_core.qualidade import QualidadeReal

    mapa = {
        "velha1.flac": {
            **_attrs("Um", "01"),
            "_qualidade_real": QualidadeReal(formato="FLAC", bits=24, taxa_hz=96000),
        },
        "velha2.flac": {
            **_attrs("Dois", "02"),
            "_qualidade_real": QualidadeReal(formato="FLAC", bits=16, taxa_hz=44100),
        },
    }
    _metadata(monkeypatch, mapa)
    raiz, pasta = _biblioteca(tmp_path)
    (pasta / "cover.jpg").write_bytes(b"capa")
    (pasta / "Digital Booklet.txt").write_text("booklet", encoding="utf-8")

    resultado = _organizar(
        raiz,
        tmp_path,
        folder_format="{album_artist}/{album_title} [{quality_tag}]",
    )
    assert resultado["errors"] == 0
    # A barra da etiqueta sanitiza p/ ／ no componente da pasta.
    destino = raiz / "Artista" / "Meu álbum [FLAC 24／96 · 16／44.1]"
    assert (destino / "01 - Um.flac").is_file()
    assert (destino / "02 - Dois.flac").is_file()
    assert (destino / "cover.jpg").is_file()
    assert (destino / "Digital Booklet.txt").is_file()
    # Nenhuma pasta parcial por qualidade ao lado.
    assert sorted(os.listdir(raiz / "Artista")) == [
        "Meu álbum [FLAC 24／96 · 16／44.1]"
    ]
    assert not pasta.exists()


def test_album_misto_sampling_rate_numerico_nao_bloqueia(tmp_path, monkeypatch):
    # {sampling_rate:.1f} em álbum misto (sem taxa única) rende
    # vazio e organiza; não bloqueia a pasta com ValueError.
    from ultra_core.qualidade import QualidadeReal

    mapa = {
        "velha1.flac": {
            **_attrs("Um", "01"),
            "_qualidade_real": QualidadeReal(formato="FLAC", bits=24, taxa_hz=96000),
        },
        "velha2.flac": {
            **_attrs("Dois", "02"),
            "_qualidade_real": QualidadeReal(formato="FLAC", bits=16, taxa_hz=44100),
        },
    }
    _metadata(monkeypatch, mapa)
    raiz, pasta = _biblioteca(tmp_path)
    resultado = _organizar(
        raiz,
        tmp_path,
        folder_format="{album_artist}/{album_title} [{sampling_rate:.1f}]",
    )
    assert resultado["errors"] == 0
    destino = pathlib.Path(_destino(resultado))
    assert destino.parent == raiz / "Artista"
    assert (destino / "01 - Um.flac").is_file()
    assert (destino / "02 - Dois.flac").is_file()
    assert not pasta.exists()


def test_album_misto_bit_depth_numerico_sem_subpasta_zero(tmp_path, monkeypatch):
    # {bit_depth:02} em álbum misto rende vazio e a parte some do
    # caminho -- nunca subpasta "00" de qualidade fictícia.
    from ultra_core.qualidade import QualidadeReal

    mapa = {
        "velha1.flac": {
            **_attrs("Um", "01"),
            "_qualidade_real": QualidadeReal(formato="FLAC", bits=24, taxa_hz=96000),
        },
        "velha2.flac": {
            **_attrs("Dois", "02"),
            "_qualidade_real": QualidadeReal(formato="FLAC", bits=16, taxa_hz=44100),
        },
    }
    _metadata(monkeypatch, mapa)
    raiz, pasta = _biblioteca(tmp_path)
    resultado = _organizar(
        raiz,
        tmp_path,
        folder_format="{album_artist}/{album_title}/{bit_depth:02}",
    )
    assert resultado["errors"] == 0
    destino = raiz / "Artista" / "Meu álbum"
    assert (destino / "01 - Um.flac").is_file()
    assert (destino / "02 - Dois.flac").is_file()
    assert not (destino / "00").exists()
    assert not pasta.exists()


def test_troca_prefixo_disco_ativo_segue_as_faixas(tmp_path, monkeypatch):
    # devin PR #95: cover em CD 01 recriava CD 01 ao lado de Disco 01.
    _metadata(
        monkeypatch,
        {
            "velha1.flac": _attrs("Um", "01", disc="01", disc_count="2"),
            "velha2.flac": _attrs("Dois", "01", disc="02", disc_count="2"),
        },
    )
    raiz = tmp_path / "musica"
    pasta = raiz / "album-velho"
    (pasta / "CD 01").mkdir(parents=True)
    (pasta / "CD 02").mkdir(parents=True)
    (pasta / "CD 01" / "velha1.flac").write_bytes(b"audio dummy")
    (pasta / "CD 02" / "velha2.flac").write_bytes(b"audio dummy")
    (pasta / "CD 01" / "cover.jpg").write_bytes(b"x")

    resultado = _organizar(raiz, tmp_path, multiple_disc_prefix="Disco")
    assert resultado["errors"] == 0
    album = raiz / "Artista" / "Meu álbum"
    assert (album / "Disco 01" / "01 - Um.flac").is_file()
    assert (album / "Disco 01" / "cover.jpg").is_file()
    assert not (album / "CD 01").exists()
    assert not pasta.exists()


def test_album_aninhado_em_scans_nao_e_arte_do_externo(tmp_path, monkeypatch):
    # devin PR #95: Scans com faixas próprias é outro álbum; a capa dele
    # não acompanha o álbum externo.
    _metadata(
        monkeypatch,
        {"solto.flac": _attrs("", "01", album="Outro")},
    )
    raiz, pasta = _biblioteca(tmp_path)
    scans = pasta / "Scans"
    scans.mkdir()
    (scans / "solto.flac").write_bytes(b"audio dummy")  # sem TITLE
    (scans / "cover.jpg").write_bytes(b"capa do outro")
    (pasta / "cover.jpg").write_bytes(b"capa deste")

    resultado = _organizar(raiz, tmp_path)
    destino = _destino(resultado)
    assert os.path.isfile(os.path.join(destino, "cover.jpg"))
    assert (scans / "cover.jpg").read_bytes() == b"capa do outro"
    assert (scans / "solto.flac").is_file()
    assert not os.path.exists(os.path.join(destino, "Scans"))
    assert any("aninhado" in a["reason"] for a in resultado["avisos"])


def test_entre_volumes_falha_na_copia_nao_deixa_destino_truncado(tmp_path, monkeypatch):
    # devin PR #95: shutil.move direto no nome final deixava cópia
    # truncada bloqueando o destino após a reversão.
    import errno
    import shutil as shutil_mod

    origem = tmp_path / "origem.flac"
    origem.write_bytes(b"audio completo")
    destino = tmp_path / "outro-volume" / "destino.flac"
    rename_real = os.rename

    def rename_exdev(src, dst):
        if os.path.abspath(dst) == os.path.abspath(destino):
            raise OSError(errno.EXDEV, "outro volume")
        return rename_real(src, dst)

    def copia_que_falha(src, dst, *args, **kwargs):
        with open(dst, "wb") as fh:
            fh.write(b"truncado")
        raise OSError(errno.ENOSPC, "sem espaço")

    monkeypatch.setattr(organizer.os, "rename", rename_exdev)
    monkeypatch.setattr(shutil_mod, "copy2", copia_que_falha)
    with pytest.raises(OSError):
        organizer._move_no_replace(str(origem), str(destino))
    assert origem.read_bytes() == b"audio completo"  # original intacto
    assert not destino.exists()  # nada truncado no nome final
    assert list(destino.parent.iterdir()) == []  # temporário limpo


def test_entre_volumes_copia_integral_publica_sem_sobrescrever(tmp_path, monkeypatch):
    import errno

    origem = tmp_path / "origem.flac"
    origem.write_bytes(b"audio completo")
    destino = tmp_path / "outro-volume" / "destino.flac"
    rename_real = os.rename

    def rename_exdev(src, dst):
        if os.path.abspath(dst) == os.path.abspath(destino):
            raise OSError(errno.EXDEV, "outro volume")
        return rename_real(src, dst)

    monkeypatch.setattr(organizer.os, "rename", rename_exdev)
    organizer._move_no_replace(str(origem), str(destino))
    assert destino.read_bytes() == b"audio completo"
    assert not origem.exists()
    assert [p.name for p in destino.parent.iterdir()] == ["destino.flac"]


def test_faixa_symlink_fica_e_nao_vira_copia(tmp_path, monkeypatch):
    # devin PR #95 rodada 2: entre volumes a cópia seguiria o link e o
    # undo devolveria arquivo comum. Link nunca é movido nem apagado.
    _metadata(monkeypatch)
    raiz, pasta = _biblioteca(tmp_path)
    referencia = tmp_path / "referencia.flac"
    referencia.write_bytes(b"audio de referencia")
    (pasta / "velha2.flac").unlink()
    try:
        os.symlink(referencia, pasta / "velha2.flac")
    except (OSError, NotImplementedError):
        pytest.skip("sem symlink neste sistema")
    (pasta / "cover.jpg").write_bytes(b"x")

    resultado = _organizar(raiz, tmp_path)
    destino = _destino(resultado)
    assert os.path.isfile(os.path.join(destino, "01 - Um.flac"))
    assert os.path.islink(pasta / "velha2.flac")  # continua link, no lugar
    assert os.path.realpath(pasta / "velha2.flac") == os.path.realpath(referencia)
    assert (pasta / "cover.jpg").is_file()  # álbum parcial: capa fica
    assert resultado["skipped_tracks"] == 1
    assert resultado["errors"] == 0  # preservar link é aviso, não falha
    assert any("link simbólico" in a["reason"] for a in resultado["avisos"])

    desfeito = organizer.undo_run(str(tmp_path / "config"), "last")
    assert desfeito["restored"] >= 1
    assert os.path.islink(pasta / "velha2.flac")


def test_album_aninhado_so_com_link_mantem_a_capa(tmp_path, monkeypatch):
    # devin PR #95 rodada 3: álbum aninhado só de links sumia do índice
    # de pastas com áudio e a capa dele ia para o álbum externo.
    _metadata(monkeypatch)
    raiz, pasta = _biblioteca(tmp_path)
    referencia = tmp_path / "referencia.flac"
    referencia.write_bytes(b"audio de referencia")
    scans = pasta / "Scans"
    scans.mkdir()
    try:
        os.symlink(referencia, scans / "01.flac")
    except (OSError, NotImplementedError):
        pytest.skip("sem symlink neste sistema")
    (scans / "cover.jpg").write_bytes(b"capa do aninhado")

    resultado = _organizar(raiz, tmp_path)
    destino = _destino(resultado)
    assert os.path.isfile(os.path.join(destino, "01 - Um.flac"))
    assert (scans / "cover.jpg").read_bytes() == b"capa do aninhado"
    assert os.path.islink(scans / "01.flac")
    assert not os.path.exists(os.path.join(destino, "Scans"))


@pytest.mark.parametrize("relativo", [True, False])
def test_link_para_faixa_que_moveria_bloqueia_album(tmp_path, monkeypatch, relativo):
    # devin PR #95 rodada 3: mover a faixa referenciada quebraria o
    # link preservado; o álbum bloqueia e nada se move.
    _metadata(monkeypatch)
    raiz, pasta = _biblioteca(tmp_path)
    alvo = "velha1.flac" if relativo else str(pasta / "velha1.flac")
    try:
        os.symlink(alvo, pasta / "atalho.flac")
    except (OSError, NotImplementedError):
        pytest.skip("sem symlink neste sistema")

    resultado = _organizar(raiz, tmp_path)
    assert resultado["moved"] == 0
    assert resultado["errors"] >= 1
    assert (pasta / "velha1.flac").is_file()
    assert (pasta / "velha2.flac").is_file()
    assert os.path.islink(pasta / "atalho.flac")
    assert any("não quebrar o link" in e["reason"] for e in resultado["error_details"])


def test_biblioteca_por_symlink_atalho_para_faixa_bloqueia(tmp_path, monkeypatch):
    # devin PR #95 rodada 4: raiz acessada por link simbólico — o alvo
    # resolvido do atalho tem o prefixo físico, a origem planejada o do
    # link; sem realpath dos dois lados o bloqueio não encontrava.
    _metadata(monkeypatch)
    raiz_real, pasta = _biblioteca(tmp_path)
    try:
        os.symlink("velha1.flac", pasta / "atalho.flac")
        raiz_link = tmp_path / "musica-link"
        os.symlink(raiz_real, raiz_link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("sem symlink neste sistema")

    resultado = _organizar(raiz_link, tmp_path)
    assert resultado["moved"] == 0
    assert resultado["errors"] >= 1
    assert (pasta / "velha1.flac").is_file()
    assert os.path.islink(pasta / "atalho.flac")


def test_renomeacao_so_de_caixa_nao_bloqueia_atalho(tmp_path, monkeypatch):
    # devin PR #95 rodada 4: em volume que ignora caixa (APFS), trocar
    # só a capitalização mantém o atalho válido; não bloqueia. O helper
    # é dublado para simular o volume insensível neste sistema.
    _metadata(
        monkeypatch,
        {"01 - faixa.flac": _attrs("Faixa", "01")},
    )
    raiz = tmp_path / "musica"
    pasta = raiz / "Artista" / "Meu álbum"
    pasta.mkdir(parents=True)
    (pasta / "01 - faixa.flac").write_bytes(b"audio dummy")
    try:
        os.symlink("01 - faixa.flac", pasta / "favorita.flac")
    except (OSError, NotImplementedError):
        pytest.skip("sem symlink neste sistema")
    monkeypatch.setattr(organizer, "_so_muda_caixa", lambda _o, _d: True)

    resultado = _organizar(raiz, tmp_path)
    assert resultado["errors"] == 0
    assert (pasta / "01 - Faixa.flac").is_file()
    assert os.path.islink(pasta / "favorita.flac")


# --- Paridade reversa com os achados devin do tidal PR #139 (2026-12-23) ---


def test_entre_volumes_link_legado_continua_link(tmp_path, monkeypatch):
    # devin tidal PR #139: diário antigo (antes de faixa link ficar) no
    # undo entre volumes — copy2 seguiria o link e restauraria cópia
    # comum; link quebrado nem restaurava.
    import errno

    referencia = tmp_path / "referencia.flac"
    referencia.write_bytes(b"audio de referencia")

    def rename_exdev(src, dst):
        raise OSError(errno.EXDEV, "outro volume")

    monkeypatch.setattr(organizer.os, "rename", rename_exdev)
    for nome, alvo in (
        ("valido.flac", str(referencia)),
        ("quebrado.flac", "/sumiu/faixa.flac"),
    ):
        origem = tmp_path / "origem" / nome
        origem.parent.mkdir(exist_ok=True)
        try:
            os.symlink(alvo, origem)
        except (OSError, NotImplementedError):
            pytest.skip("sem symlink neste sistema")
        destino = tmp_path / "outro-volume" / nome
        organizer._move_no_replace(str(origem), str(destino))
        assert os.path.islink(destino)
        # Windows pode devolver o alvo com prefixo de caminho estendido.
        lido = os.readlink(destino).removeprefix("\\\\?\\")
        assert os.path.normpath(lido) == os.path.normpath(alvo)
        assert not os.path.lexists(origem)
    assert referencia.read_bytes() == b"audio de referencia"


def test_link_alvo_com_grafia_diferente_bloqueia(tmp_path, monkeypatch):
    # devin tidal PR #139: no APFS que ignora caixa o alvo do link pode
    # ter grafia diferente da faixa; a identidade da entrada confirma o
    # bloqueio sem casefold indiscriminado. samefile é dublado para
    # simular o volume insensível neste sistema.
    _metadata(monkeypatch)
    raiz, pasta = _biblioteca(tmp_path)
    try:
        os.symlink("VELHA1.flac", pasta / "atalho.flac")
    except (OSError, NotImplementedError):
        pytest.skip("sem symlink neste sistema")
    samefile_real = os.path.samefile

    def samefile_apfs(a, b):
        if {os.path.basename(a), os.path.basename(b)} == {"atalho.flac", "velha1.flac"}:
            return True
        return samefile_real(a, b)

    monkeypatch.setattr(os.path, "samefile", samefile_apfs)
    resultado = _organizar(raiz, tmp_path)
    assert resultado["moved"] == 0
    assert (pasta / "velha1.flac").is_file()
    assert os.path.islink(pasta / "atalho.flac")
    assert any("não quebrar o link" in e["reason"] for e in resultado["error_details"])


def test_ativo_disco_ambiguo_fica_com_aviso(tmp_path, monkeypatch):
    # devin tidal PR #139: subpasta com faixas de vários discos — a
    # última faixa decidia o CD da capa pela ordem dos nomes.
    _metadata(
        monkeypatch,
        {
            "a.flac": _attrs("Um", "01", disc="01", disc_count="2"),
            "z.flac": _attrs("Dois", "01", disc="02", disc_count="2"),
        },
    )
    raiz = tmp_path / "musica"
    pasta = raiz / "album-velho"
    (pasta / "Disc 1").mkdir(parents=True)
    (pasta / "Disc 1" / "a.flac").write_bytes(b"audio dummy")
    (pasta / "Disc 1" / "z.flac").write_bytes(b"audio dummy")
    (pasta / "Disc 1" / "cover.jpg").write_bytes(b"x")

    resultado = _organizar(raiz, tmp_path)
    assert resultado["errors"] == 0
    album = raiz / "Artista" / "Meu álbum"
    assert (album / "CD 01" / "01 - Um.flac").is_file()
    assert (album / "CD 02" / "01 - Dois.flac").is_file()
    assert (pasta / "Disc 1" / "cover.jpg").is_file()  # ambíguo: fica
    assert not (album / "CD 01" / "cover.jpg").exists()
    assert not (album / "CD 02" / "cover.jpg").exists()
    assert any("vários discos" in a["reason"] for a in resultado["avisos"])


def test_hardlink_de_faixa_organizada_nao_bloqueia_outro_album(tmp_path, monkeypatch):
    # devin tidal PR #139: samefile compara o arquivo, não a entrada —
    # atalho para faixa já organizada não bloqueia o hardlink dela em
    # outro álbum, que continua válido pelo nome que fica.
    _metadata(
        monkeypatch,
        {
            "01 - Um.flac": _attrs("Um", "01"),
            "original.flac": _attrs("Um", "01"),
        },
    )
    raiz = tmp_path / "musica"
    pasta_a = raiz / "Artista" / "Meu álbum"
    pasta_a.mkdir(parents=True)
    (pasta_a / "01 - Um.flac").write_bytes(b"audio dummy")
    pasta_b = raiz / "album-velho"
    pasta_b.mkdir(parents=True)
    try:
        os.link(pasta_a / "01 - Um.flac", pasta_b / "original.flac")
        os.symlink(pasta_a / "01 - Um.flac", pasta_a / "atalho.flac")
    except (OSError, NotImplementedError):
        pytest.skip("sem hardlink/symlink neste sistema")

    resultado = _organizar(raiz, tmp_path)
    # O hardlink tem as mesmas tags: o destino dele é o arquivo já
    # organizado, então bloqueia por destino ocupado — nunca pela regra
    # do link, que aponta para a entrada que fica.
    assert resultado["moved"] == 0
    assert not any(
        "não quebrar o link" in e["reason"] for e in resultado["error_details"]
    )
    assert any("destino já existe" in e["reason"] for e in resultado["error_details"])
    assert (pasta_a / "01 - Um.flac").is_file()
    assert os.path.islink(pasta_a / "atalho.flac")


def test_link_alvo_unicode_decomposto_bloqueia(tmp_path, monkeypatch):
    # devin tidal PR #139: no APFS, acento composto e decomposto são a
    # mesma entrada; o índice normaliza NFC antes de confirmar a
    # identidade. samefile é dublado para simular o volume insensível
    # neste sistema.
    import unicodedata

    _metadata(monkeypatch, {"Café.flac": _attrs("Um", "01")})
    raiz, pasta = _biblioteca(tmp_path)
    (pasta / "velha1.flac").rename(pasta / "Café.flac")
    alvo_nfd = unicodedata.normalize("NFD", "Café.flac")
    try:
        os.symlink(alvo_nfd, pasta / "atalho.flac")
    except (OSError, NotImplementedError):
        pytest.skip("sem symlink neste sistema")
    samefile_real = os.path.samefile

    def samefile_apfs(a, b):
        if {os.path.basename(a), os.path.basename(b)} == {"atalho.flac", "Café.flac"}:
            return True
        return samefile_real(a, b)

    monkeypatch.setattr(os.path, "samefile", samefile_apfs)
    resultado = _organizar(raiz, tmp_path)
    assert resultado["moved"] == 0
    assert (pasta / "Café.flac").is_file()
    assert any("não quebrar o link" in e["reason"] for e in resultado["error_details"])


def test_hardlink_caixa_distinta_volume_sensivel_nao_bloqueia(tmp_path, monkeypatch):
    # devin PR #96: em volume sensível à caixa, duas entradas hardlink
    # que só diferem na caixa são entradas distintas — atalho para a que
    # já está no nome correto continua válido quando a outra renomeia,
    # mesmo com samefile confirmando o mesmo arquivo.
    _metadata(
        monkeypatch,
        {
            "01 - Um.FLAC": _attrs("Um", "01"),
            "01 - um.flac": _attrs("Um", "01"),
        },
    )
    raiz = tmp_path / "musica"
    pasta = raiz / "Artista" / "Meu álbum"
    pasta.mkdir(parents=True)
    (pasta / "01 - Um.FLAC").write_bytes(b"audio dummy")
    try:
        os.link(pasta / "01 - Um.FLAC", pasta / "01 - um.flac")
        os.symlink("01 - Um.FLAC", pasta / "favorita.flac")
    except (OSError, NotImplementedError):
        pytest.skip("sem hardlink/symlink neste sistema")
    if not {"01 - Um.FLAC", "01 - um.flac"} <= set(os.listdir(pasta)):
        pytest.skip("volume ignora caixa: entradas distintas não coexistem")

    resultado = _organizar(raiz, tmp_path)
    assert resultado["errors"] == 0
    assert resultado["moved"] == 1
    assert (pasta / "01 - Um.flac").is_file()  # renomeada (extensão preservada)
    assert (pasta / "01 - Um.FLAC").is_file()  # entrada do atalho, intacta
    assert os.path.islink(pasta / "favorita.flac")
    assert os.path.exists(pasta / "favorita.flac")  # atalho continua válido
