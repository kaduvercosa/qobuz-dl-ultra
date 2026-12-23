"""Organize: desempenho sem mudar comportamento (2026-12-23).

Journal append-only (``journal.json`` cabeçalho/plano uma vez +
``state.jsonl`` uma linha por transição, com fsync), compatível com
journal antigo e com última linha truncada por kill/crash; cache da
pasta do álbum no planejamento (sem relistar a raiz por faixa);
probe de qualidade reaproveitando o ``audio.info`` do parse de tags
(sem reabrir o arquivo); relacionados indexados por stem uma vez por
pasta, preservando precedência ``.missing.txt`` > ``.txt`` e casefold.
"""

import json
import os
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest
from mutagen.flac import FLAC

from qobuz_dl import library_organizer as organizer

pytestmark = pytest.mark.unit


def _attrs(title="Um", number="01", album="Meu álbum"):
    return {
        "track_title": title,
        "track_title_base": title,
        "album_title": album,
        "album_title_base": album,
        "album_artist": "Artista",
        "track_artist": "Artista",
        "artist": "Artista",
        "track_number": number,
        "disc_number": "01",
        "disc_count": "1",
        "year": "2020",
        "ExplicitFlag": "",
    }


def _biblioteca(tmp_path: Path, albuns=1, faixas=2):
    raiz = tmp_path / "musica"
    for a in range(albuns):
        pasta = raiz / f"velho-{a}"
        pasta.mkdir(parents=True)
        for t in range(1, faixas + 1):
            nome = pasta / f"velha{t}.flac"
            nome.write_bytes(b"audio dummy")
            nome.with_suffix(".lrc").write_text("[00:01.00]x\n", encoding="utf-8")
    return raiz


def _metadata_por_pasta(monkeypatch):
    def fake(path, *_args):
        pasta = os.path.basename(os.path.dirname(path))
        numero = os.path.basename(path)[5]
        return _attrs(f"Faixa {numero}", f"0{numero}", album=f"Álbum {pasta}")

    monkeypatch.setattr(organizer, "metadata_for_file", fake)


def _organizar(raiz, tmp_path, **kwargs):
    return organizer.organize_directory(
        str(raiz),
        folder_format=kwargs.pop("folder_format", "{album_artist}/{album_title}"),
        track_format="{track_number} - {track_title}",
        multiple_disc_track_format="{disc_number}.{track_number} - {track_title}",
        journal_base=str(tmp_path / "config"),
        **kwargs,
    )


def _run_dir(tmp_path, resultado):
    return tmp_path / "config" / "organize_undo" / resultado["run_id"]


def test_journal_append_only_cabecalho_uma_vez_e_linha_por_transicao(
    tmp_path, monkeypatch
):
    _metadata_por_pasta(monkeypatch)
    raiz = _biblioteca(tmp_path, albuns=2, faixas=3)

    atomicos = []
    original = organizer._atomic_json
    monkeypatch.setattr(
        organizer,
        "_atomic_json",
        lambda path, data: (atomicos.append(path), original(path, data))[1],
    )
    fsyncs = []
    monkeypatch.setattr(os, "fsync", lambda fd: fsyncs.append(fd))

    resultado = _organizar(raiz, tmp_path)
    assert resultado["errors"] == 0
    movimentos = resultado["moved"]
    assert movimentos == 12  # 6 faixas + 6 .lrc

    # Cabeçalho gravado uma única vez (antes: journal inteiro a cada
    # movimento, O(M²)); cada transição é uma linha com fsync.
    assert len(atomicos) == 1
    assert len(fsyncs) >= 2 * movimentos + 1

    run_dir = _run_dir(tmp_path, resultado)
    cabecalho = json.loads((run_dir / "journal.json").read_text(encoding="utf-8"))
    assert cabecalho["status"] == "em_andamento"
    assert all(m["state"] == "planned" for m in cabecalho["moves"])

    linhas = [
        json.loads(linha)
        for linha in (run_dir / "state.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    transicoes = [linha for linha in linhas if "i" in linha]
    assert len(transicoes) == 2 * movimentos
    assert [linha["state"] for linha in transicoes[:movimentos]] == [
        "staged"
    ] * movimentos
    assert [linha["state"] for linha in transicoes[movimentos:]] == [
        "done"
    ] * movimentos
    assert linhas[-1]["status"] == "concluida"

    # Leitura funde cabeçalho + estado; list_runs mostra o status final.
    journal = organizer._ler_journal(str(run_dir))
    assert journal["status"] == "concluida"
    assert all(m["state"] == "done" for m in journal["moves"])
    (rodada,) = organizer.list_runs(str(tmp_path / "config"))
    assert rodada["status"] == "concluida"
    assert rodada["moves"] == movimentos


def test_undo_append_only_e_segundo_undo_idempotente(tmp_path, monkeypatch):
    _metadata_por_pasta(monkeypatch)
    raiz = _biblioteca(tmp_path)
    resultado = _organizar(raiz, tmp_path)
    run_dir = _run_dir(tmp_path, resultado)
    linhas_antes = len(
        (run_dir / "state.jsonl").read_text(encoding="utf-8").splitlines()
    )

    desfeito = organizer.undo_run(str(tmp_path / "config"), resultado["run_id"])
    assert desfeito["restored"] == resultado["moved"]
    assert (raiz / "velho-0" / "velha1.flac").is_file()

    linhas = (run_dir / "state.jsonl").read_text(encoding="utf-8").splitlines()
    # Undo também é append-only: 2 linhas por movimento + status.
    assert len(linhas) == linhas_antes + 2 * resultado["moved"] + 1
    journal = organizer._ler_journal(str(run_dir))
    assert journal["status"] == "desfeita"
    assert all(m["undo_state"] == "undone" for m in journal["moves"])

    de_novo = organizer.undo_run(str(tmp_path / "config"), resultado["run_id"])
    assert de_novo.get("restored", 0) == 0
    assert (raiz / "velho-0" / "velha1.flac").is_file()


def test_journal_antigo_sem_state_undo_anexa_state(tmp_path, monkeypatch):
    _metadata_por_pasta(monkeypatch)
    raiz = _biblioteca(tmp_path)
    resultado = _organizar(raiz, tmp_path)
    run_dir = _run_dir(tmp_path, resultado)

    # Converte para o formato antigo: estados embutidos, sem state.jsonl.
    journal = organizer._ler_journal(str(run_dir))
    (run_dir / "journal.json").write_text(json.dumps(journal), encoding="utf-8")
    (run_dir / "state.jsonl").unlink()

    (rodada,) = organizer.list_runs(str(tmp_path / "config"))
    assert rodada["status"] == "concluida"

    desfeito = organizer.undo_run(str(tmp_path / "config"), resultado["run_id"])
    assert desfeito["restored"] == resultado["moved"]
    assert (raiz / "velho-0" / "velha1.flac").is_file()
    # O undo no journal antigo anexa state.jsonl do mesmo jeito.
    assert (run_dir / "state.jsonl").is_file()
    assert organizer._ler_journal(str(run_dir))["status"] == "desfeita"


def test_ultima_linha_truncada_kill_no_append_e_ignorada(tmp_path, monkeypatch):
    _metadata_por_pasta(monkeypatch)
    raiz = _biblioteca(tmp_path)
    resultado = _organizar(raiz, tmp_path)
    run_dir = _run_dir(tmp_path, resultado)

    # Kill no meio do append da linha de status: truncada, sem \n.
    with open(run_dir / "state.jsonl", "a", encoding="utf-8") as handle:
        handle.write('{"status": "concl')
    journal = organizer._ler_journal(str(run_dir))
    assert journal["status"] == "concluida"  # vale a última completa
    assert all(m["state"] == "done" for m in journal["moves"])

    desfeito = organizer.undo_run(str(tmp_path / "config"), resultado["run_id"])
    assert desfeito["restored"] == resultado["moved"]
    assert (raiz / "velho-0" / "velha1.flac").is_file()


def test_ultima_linha_cortada_em_caractere_multibyte(tmp_path, monkeypatch):
    """Kill cortando um UTF-8 multibyte não some com a execução."""
    _metadata_por_pasta(monkeypatch)
    raiz = _biblioteca(tmp_path)
    resultado = _organizar(raiz, tmp_path)
    run_dir = _run_dir(tmp_path, resultado)

    # Append interrompido no primeiro byte de "ú" (0xC3 0xBA).
    with open(run_dir / "state.jsonl", "ab") as handle:
        handle.write('{"status": "concluida", "pastas_removidas": ["/M'.encode())
        handle.write("ú".encode("utf-8")[:1])

    journal = organizer._ler_journal(str(run_dir))
    assert journal["status"] == "concluida"
    assert all(m["state"] == "done" for m in journal["moves"])
    (rodada,) = organizer.list_runs(str(tmp_path / "config"))
    assert rodada["status"] == "concluida"

    desfeito = organizer.undo_run(str(tmp_path / "config"), resultado["run_id"])
    assert desfeito["restored"] == resultado["moved"]
    assert (raiz / "velho-0" / "velha1.flac").is_file()


def test_append_apos_fragmento_nao_cola_primeiro_registro(tmp_path, monkeypatch):
    """Undo após kill: o 1º registro novo não cola na linha truncada."""
    _metadata_por_pasta(monkeypatch)
    raiz = _biblioteca(tmp_path)
    resultado = _organizar(raiz, tmp_path)
    run_dir = _run_dir(tmp_path, resultado)
    with open(run_dir / "state.jsonl", "a", encoding="utf-8") as handle:
        handle.write('{"status": "concl')  # fragmento sem \n

    # Undo interrompido logo após gravar o primeiro undo_staged:
    # a releitura precisa enxergar o undo_temp gravado.
    journal = organizer._ler_journal(str(run_dir))
    escritor = organizer._JournalAppendOnly.existente(str(run_dir))
    entry = journal["moves"][0]
    entry["undo_state"] = "undo_staged"
    entry["undo_temp"] = str(raiz / "velho-0" / ".~qobuz-undo-teste")
    escritor.movimento(0, entry)
    escritor.fechar()

    relido = organizer._ler_journal(str(run_dir))
    assert relido["moves"][0]["undo_state"] == "undo_staged"
    assert relido["moves"][0]["undo_temp"] == entry["undo_temp"]


def test_relacionado_de_faixa_com_stem_missing(tmp_path):
    """Faixa.missing.flac leva Faixa.missing.txt como .txt (devin)."""
    pasta = tmp_path / "album"
    pasta.mkdir()
    (pasta / "Faixa.missing.flac").write_bytes(b"x")
    (pasta / "Faixa.missing.txt").write_text("x", encoding="utf-8")
    indices: dict = {}
    encontrados, ficam = organizer._relacionados_da_faixa(
        str(pasta / "Faixa.missing.flac"), str(pasta / "Nova.flac"), indices
    )
    assert encontrados == [(str(pasta / "Faixa.missing.txt"), str(pasta / "Nova.txt"))]
    assert ficam == []


def test_crash_entre_mover_e_anexar_undo_acha_o_arquivo(tmp_path):
    """Estado gravado atrasado não perde o arquivo: a localização é
    conferida no disco (temp/origem/destino), não só pelo estado."""
    raiz = tmp_path / "musica"
    origem_dir = raiz / "velha"
    destino_dir = raiz / "Artista" / "Álbum"
    origem_dir.mkdir(parents=True)
    destino_dir.mkdir(parents=True)
    # Faixa 1: crash após staged (arquivo no temp, estado staged).
    # Faixa 2: crash após mover p/ destino, antes do append "done"
    # (estado ainda staged, arquivo já no destino).
    # Faixa 3: crash antes de encenar (arquivo na origem, planned).
    moves = []
    for numero, onde in ((1, "temp"), (2, "destination"), (3, "source")):
        entry = {
            "source": str(origem_dir / f"velha{numero}.flac"),
            "temp": str(origem_dir / f".~qobuz-organize-{numero}"),
            "destination": str(destino_dir / f"0{numero} - Faixa.flac"),
            "tipo": "faixa",
            "state": "planned" if numero == 3 else "staged",
            "undo_state": None,
            "undo_temp": None,
        }
        Path(entry[onde]).write_bytes(b"audio")
        moves.append(entry)
    run_dir = tmp_path / "config" / "organize_undo" / "20261223_000000"
    run_dir.mkdir(parents=True)
    journal = {
        "root": str(raiz),
        "started": 0,
        "status": "em_andamento",
        "moves": moves,
        "pastas_criadas": [str(destino_dir), str(destino_dir.parent)],
        "pastas_removidas": [],
        "pastas_mantidas": [],
    }
    (run_dir / "journal.json").write_text(json.dumps(journal), encoding="utf-8")
    # Append truncado por cima, como num kill de verdade.
    (run_dir / "state.jsonl").write_text(
        '{"i": 0, "state": "staged"}\n{"i": 1, "state": "sta', encoding="utf-8"
    )

    desfeito = organizer.undo_run(str(tmp_path / "config"), "20261223_000000")
    assert desfeito["restored"] == 2
    assert desfeito["already_original"] == 1
    for numero in (1, 2, 3):
        assert (origem_dir / f"velha{numero}.flac").is_file()
    assert not destino_dir.exists()  # destino vazio limpo


def test_dry_run_nao_cria_journal_nem_move(tmp_path, monkeypatch):
    _metadata_por_pasta(monkeypatch)
    raiz = _biblioteca(tmp_path)
    resultado = _organizar(raiz, tmp_path, dry_run=True)
    assert resultado["planned"] == 4
    assert not (tmp_path / "config" / "organize_undo").exists()
    assert (raiz / "velho-0" / "velha1.flac").is_file()


def test_cache_pasta_album_nao_relista_raiz_por_faixa(tmp_path, monkeypatch):
    _metadata_por_pasta(monkeypatch)
    raiz = _biblioteca(tmp_path, albuns=3, faixas=4)

    chamadas = []
    original = organizer.process_folder_format_with_subdirs

    def contando(*args, **kwargs):
        chamadas.append(args)
        return original(*args, **kwargs)

    monkeypatch.setattr(organizer, "process_folder_format_with_subdirs", contando)
    resultado = _organizar(raiz, tmp_path, dry_run=True)
    assert resultado["planned"] == 24
    # Uma chamada por álbum (antes: 2 por faixa = 24).
    assert len(chamadas) == 3


def test_cache_pasta_nao_mistura_destinos_diferentes(tmp_path, monkeypatch):
    # Mesmo álbum de origem, faixas com album_title divergente nas
    # tags: destinos diferentes continuam diferentes (cache por
    # campos do template, não só pela pasta de origem).
    raiz = _biblioteca(tmp_path, albuns=1, faixas=2)

    def fake(path, *_args):
        numero = os.path.basename(path)[5]
        return _attrs(f"Faixa {numero}", f"0{numero}", album=f"Álbum {numero}")

    monkeypatch.setattr(organizer, "metadata_for_file", fake)
    resultado = _organizar(raiz, tmp_path, dry_run=True)
    # Destinos divergentes na mesma pasta de origem bloqueiam o álbum
    # (como antes do cache): se o cache fosse só pela pasta de
    # origem, a 2ª faixa herdaria o destino da 1ª e nada bloquearia.
    assert resultado["planned"] == 0
    assert resultado["errors"] >= 1


def test_placeholder_desconhecido_continua_bloqueando(tmp_path, monkeypatch):
    _metadata_por_pasta(monkeypatch)
    raiz = _biblioteca(tmp_path)
    resultado = _organizar(
        raiz, tmp_path, folder_format="{album_artist}/{inexistente}", dry_run=True
    )
    assert resultado["planned"] == 0
    assert resultado["errors"] >= 1
    assert (raiz / "velho-0" / "velha1.flac").is_file()


def _flac_minimo(caminho: Path, bits=24, rate=96000):
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((rate << 44) | (1 << 41) | ((bits - 1) << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
    audio = FLAC(str(caminho))
    audio["TITLE"] = "Faixa"
    audio["ALBUM"] = "Álbum"
    audio["ARTIST"] = "Artista"
    audio["ALBUMARTIST"] = "Artista"
    audio["TRACKNUMBER"] = "1/1"
    audio.save()
    return caminho


def test_probe_qualidade_um_parse_so(tmp_path, monkeypatch):
    caminho = _flac_minimo(tmp_path / "faixa.flac")
    aberturas = []
    original = organizer.FLAC

    def contando(path):
        aberturas.append(path)
        return original(path)

    monkeypatch.setattr(organizer, "FLAC", contando)
    attrs = organizer.metadata_for_file(str(caminho))
    # Um parse só: tags e probe do mesmo audio.info (antes o probe
    # reabria o arquivo via sondar_qualidade).
    assert len(aberturas) == 1
    assert attrs["quality_tag"] == "FLAC 24/96"
    assert attrs["_qualidade_real"].bits == 24
    assert attrs["_qualidade_real"].taxa_hz == 96000


def test_probe_mp3_bitrate_do_info_e_fallback_tags(monkeypatch):
    tags = {"TITLE": "Faixa", "ALBUM": "Álbum", "ARTIST": "Artista"}
    audio = SimpleNamespace(
        info=SimpleNamespace(
            bitrate=320000, bits_per_sample=16, sample_rate=44100, length=10
        )
    )
    monkeypatch.setattr(organizer, "_read_tag_values", lambda _path: (tags, audio))
    attrs = organizer.metadata_for_file("faixa.mp3")
    # MP3: só bitrate, sem bits/taxa do PCM de origem.
    assert attrs["_qualidade_real"].formato == "MP3"
    assert attrs["_qualidade_real"].bitrate_kbps == 320
    assert attrs["_qualidade_real"].bits is None

    # Sem info: cai para a qualidade gravada nas tags, como antes.
    tags_flac = {**tags, "BIT_DEPTH": "24", "SAMPLING_RATE": "48"}
    sem_info = SimpleNamespace(info=None)
    monkeypatch.setattr(
        organizer, "_read_tag_values", lambda _path: (tags_flac, sem_info)
    )
    attrs = organizer.metadata_for_file("faixa.flac")
    assert attrs["_qualidade_real"].bits == 24
    assert attrs["_qualidade_real"].taxa_hz == 48000


def test_indice_relacionados_precedencia_e_casefold(tmp_path):
    pasta = tmp_path / "album"
    pasta.mkdir()
    for nome in (
        "01 - Um.flac",
        "01 - Um.txt",
        "01 - Um.missing.txt",
        "01 - UM.LRC",
        "01 - Um.jpg",
        "cover.jpg",
        "Cover.flac",
        "outra.txt",
    ):
        (pasta / nome).write_bytes(b"x")
    (pasta / "01 - Um.cue").mkdir()  # pasta com nome de sidecar: fica

    indice = organizer._indice_relacionados(str(pasta))
    # "01 - Um.missing.txt" tem duas interpretações, como na varredura
    # antiga: sidecar de "01 - Um.flac" (.missing.txt, sufixo longo)
    # e de "01 - Um.missing.flac" (.txt) -- a consulta pelo stem da
    # faixa escolhe a certa (devin PR #98).
    assert indice["01 - um.missing"] == [("01 - Um.missing.txt", ".txt", True)]
    entradas = indice["01 - um"]
    nomes = [nome for nome, _resto, _comum in entradas]
    assert nomes == [
        "01 - UM.LRC",
        "01 - Um.cue",
        "01 - Um.jpg",
        "01 - Um.missing.txt",
        "01 - Um.txt",
    ]
    por_nome = {nome: (resto, comum) for nome, resto, comum in entradas}
    assert por_nome["01 - Um.missing.txt"] == (".missing.txt", True)
    assert por_nome["01 - UM.LRC"] == (".LRC", True)  # caixa original
    assert por_nome["01 - Um.cue"] == (".cue", False)  # pasta: fica
    # Capa reservada do álbum nunca vira capa da faixa Cover.flac.
    assert "cover" not in indice


def test_relacionados_symlink_fica_e_avisa(tmp_path, monkeypatch):
    _metadata_por_pasta(monkeypatch)
    raiz = _biblioteca(tmp_path, albuns=1, faixas=1)
    pasta = raiz / "velho-0"
    alvo = tmp_path / "alvo.txt"
    alvo.write_text("x", encoding="utf-8")
    try:
        os.symlink(alvo, pasta / "velha1.txt")
    except (OSError, NotImplementedError):
        pytest.skip("symlink indisponível nesta plataforma")
    resultado = _organizar(raiz, tmp_path)
    assert resultado["errors"] == 0
    assert (pasta / "velha1.txt").is_symlink()  # ficou, não foi movido
    assert any("velha1.txt" in aviso["source"] for aviso in resultado["avisos"])


def test_inventario_audio_scandir_equivalente(tmp_path):
    raiz = tmp_path / "musica"
    (raiz / "Artista" / "Álbum").mkdir(parents=True)
    (raiz / "Playlist" / "Mix").mkdir(parents=True)
    (raiz / ".qobuz-organize-temp").mkdir()
    for caminho in (
        raiz / "Artista" / "Álbum" / "01.flac",
        raiz / "Artista" / "Álbum" / "02.MP3",
        raiz / "Playlist" / "Mix" / "03.flac",
        raiz / ".qobuz-organize-temp" / "04.flac",
        raiz / "Artista" / "Álbum" / "cover.jpg",
    ):
        caminho.write_bytes(b"x")
    sem_playlist = organizer._audio_files(str(raiz), include_playlists=False)
    assert [os.path.basename(p) for p in sem_playlist] == ["01.flac", "02.MP3"]
    com_playlist = organizer._audio_files(str(raiz), include_playlists=True)
    assert [os.path.basename(p) for p in com_playlist] == [
        "01.flac",
        "02.MP3",
        "03.flac",
    ]


def test_makedirs_uma_vez_por_pasta_distinta(tmp_path, monkeypatch):
    _metadata_por_pasta(monkeypatch)
    raiz = _biblioteca(tmp_path, albuns=2, faixas=5)
    chamadas = []
    original = os.makedirs

    def contando(path, *args, **kwargs):
        chamadas.append(str(path))
        return original(path, *args, **kwargs)

    monkeypatch.setattr(os, "makedirs", contando)
    resultado = _organizar(raiz, tmp_path)
    assert resultado["moved"] == 20
    # Pastas distintas são poucas (origens, destinos e journal);
    # sem cache seria 1 makedirs por movimento (20+).
    assert len(chamadas) <= 10
    assert len(chamadas) < resultado["moved"]
