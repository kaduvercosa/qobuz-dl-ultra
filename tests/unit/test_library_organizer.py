import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from qobuz_dl import library_organizer as organizer

pytestmark = pytest.mark.unit


def _attrs(title="Minha faixa"):
    return {
        "track_title": title,
        "track_title_base": title,
        "album_title": "Meu álbum",
        "album_title_base": "Meu álbum",
        "album_artist": "Artista",
        "track_artist": "Artista",
        "artist": "Artista",
        "track_number": "01",
        "disc_number": "01",
        "disc_count": "1",
        "year": "2020",
        "ExplicitFlag": "",
    }


def _preparar(root: Path, name="faixa.flac") -> Path:
    old = root / "pasta antiga"
    old.mkdir(parents=True)
    audio = old / name
    audio.write_bytes(b"audio dummy")
    audio.with_suffix(".lrc").write_text("[00:01.00]teste\n", encoding="utf-8")
    return audio


def _organizar(root: Path, config: Path, **kwargs):
    return organizer.organize_directory(
        str(root),
        folder_format="{album_artist}/{album_title}",
        track_format="{track_number} - {track_title}",
        multiple_disc_track_format="{disc_number}.{track_number} - {track_title}",
        journal_base=str(config),
        **kwargs,
    )


def test_first_procura_chaves_e_suporta_valores_em_lista():
    assert (
        organizer._first(
            {"one": ["  ", "ignored"], "two": ("  value  ",)},
            "one",
            "two",
            default="fallback",
        )
        == "value"
    )
    assert organizer._first({}, "missing", default="fallback") == "fallback"

    class BrokenMapping:
        def get(self, _key):
            raise TypeError("not a mapping")

    assert organizer._first(BrokenMapping(), "title", default="fallback") == "fallback"


def test_leitor_id3_mapeia_frames_padrao_e_txxx(monkeypatch):
    class Frame:
        def __init__(self, frame_id, text, desc=""):
            self.FrameID = frame_id
            self.text = text
            self.desc = desc

    audio = SimpleNamespace(
        tags={
            "title": Frame("TIT2", ["Faixa"]),
            "artist": Frame("TPE1", ["Artista"]),
            "track": Frame("TRCK", ["2/12"]),
            "custom": Frame("TXXX", ["album-id"], "Qobuz Album ID"),
            "empty": Frame("TALB", []),
            "unsupported": Frame("APIC", ["ignore"]),
        }
    )
    monkeypatch.setattr(organizer, "MP3", lambda _path: audio)

    values, returned_audio = organizer._id3_values("track.mp3")

    assert returned_audio is audio
    assert values == {
        "TITLE": "Faixa",
        "ARTIST": "Artista",
        "TRACKNUMBER": "2/12",
        "QOBUZ ALBUM ID": "album-id",
    }


def test_leitor_id3_tolera_arquivo_sem_cabecalho(monkeypatch):
    audio = SimpleNamespace(tags=None)
    monkeypatch.setattr(organizer, "MP3", lambda _path: audio)
    monkeypatch.setattr(
        organizer,
        "ID3",
        lambda _path: (_ for _ in ()).throw(organizer.ID3NoHeaderError()),
    )

    values, returned_audio = organizer._id3_values("broken.mp3")

    assert values == {}
    assert returned_audio is audio


def test_leitor_flac_normaliza_chaves_e_valores(monkeypatch):
    audio = SimpleNamespace(
        tags={
            " genre ": ["Rock", "ignored"],
            "EMPTY": [],
            "NONE": None,
            "single": ("  value  ",),
        }
    )
    monkeypatch.setattr(organizer, "FLAC", lambda _path: audio)

    values, returned_audio = organizer._read_tag_values("track.flac")

    assert returned_audio is audio
    # Multivalorado fica como lista; único continua texto.
    assert values == {
        "GENRE": ["Rock", "ignored"],
        "EMPTY": "",
        "NONE": "",
        "SINGLE": "value",
    }


def test_metadata_for_file_reconstroi_placeholders_e_qualidade(monkeypatch):
    tags = {
        "TITLE": "Faixa",
        "ALBUM": "Álbum",
        "ARTIST": "Artista da faixa",
        "ALBUMARTIST": "Artista do álbum",
        "TRACKNUMBER": "3/10",
        "DISCNUMBER": "2/2",
        "DATE": "2024-05-06",
        "SAMPLING_RATE": "48",
        "BIT_DEPTH": "24",
        "EXPLICIT": "yes",
        "QOBUZ ALBUM ID": "album-123",
        "TRACK_ID": "track-456",
        "UPC": "barcode-789",
        "GENRE": "Rock",
    }
    audio = SimpleNamespace(
        info=SimpleNamespace(bits_per_sample=None, sample_rate=0, length=210)
    )
    monkeypatch.setattr(
        organizer,
        "_read_tag_values",
        lambda _path: (tags, audio),
    )
    monkeypatch.setattr(organizer, "qualidade_do_arquivo", lambda _path: None)

    result = organizer.metadata_for_file("track.flac")

    assert result["track_title"] == "Faixa"
    assert result["album_title"] == "Álbum"
    assert result["artist"] == "Artista da faixa"
    assert result["album_artist"] == "Artista do álbum"
    assert result["track_number"] == "03"
    assert result["track_count"] == "10"
    assert result["disc_number"] == "02"
    assert result["disc_count"] == "2"
    assert result["year"] == "2024"
    assert result["release_date"] == "2024-05-06"
    assert result["bit_depth"] == "24"
    assert result["sampling_rate"] == "48"
    assert result["album_id"] == "album-123"
    assert result["track_id"] == "track-456"
    assert result["barcode"] == "barcode-789"
    assert result["genre"] == "Rock"
    assert result["explicit"]
    assert result["format"] == "FLAC"


def test_destino_respeita_discos_no_mesmo_diretorio_ou_subpastas(tmp_path):
    root = tmp_path / "music"
    root.mkdir()
    source = root / "source.flac"
    attrs = _attrs()
    attrs.update({"disc_count": "2", "disc_number": "02"})
    common = (
        str(root),
        str(source),
        attrs,
        "{album_artist}/{album_title}",
        "{track_number} - {track_title}",
        False,
        "{disc_number}.{track_number} - {track_title}",
        "CD",
    )

    split_discs = organizer._formatted_destinations(
        *common,
        multiple_disc_one_dir=False,
    )
    one_directory = organizer._formatted_destinations(
        *common,
        multiple_disc_one_dir=True,
        attrs_pasta={**attrs, "album_artist": "Artista agregado"},
    )

    assert split_discs.endswith(
        os.path.join("Artista", "Meu álbum", "CD 02", "01 - Minha faixa.flac")
    )
    assert one_directory.endswith(
        os.path.join("Artista agregado", "Meu álbum", "02.01 - Minha faixa.flac")
    )


def test_destino_rejeita_placeholder_desconhecido_e_nome_vazio(tmp_path):
    root = tmp_path / "music"
    root.mkdir()
    common = (
        str(root),
        str(root / "source.flac"),
        _attrs(),
        "{album_artist}/{missing}",
        "{track_number} - {track_title}",
        False,
        "{disc_number}.{track_number} - {track_title}",
        "CD",
        False,
    )
    with pytest.raises(KeyError):
        organizer._formatted_destinations(*common)

    common = (
        str(root),
        str(root / "source.flac"),
        _attrs(""),
        "{album_artist}/{album_title}",
        "{track_title}",
        False,
        "{disc_number}.{track_number} - {track_title}",
        "CD",
        False,
    )
    with pytest.raises(ValueError, match="nome vazio"):
        organizer._formatted_destinations(*common)


def test_journal_atomico_e_lista_ignoram_registros_corrompidos(tmp_path):
    run = tmp_path / organizer.JOURNAL_DIRNAME / "20261218_000000"
    corrupt = tmp_path / organizer.JOURNAL_DIRNAME / "20261218_000001"
    run.mkdir(parents=True)
    corrupt.mkdir()
    organizer._atomic_json(
        organizer._journal_file(str(run)),
        {"root": "/music", "status": "done", "moves": [{"source": "a"}]},
    )
    (corrupt / "journal.json").write_text("{invalid", encoding="utf-8")
    (tmp_path / organizer.JOURNAL_DIRNAME / "not-a-directory").write_text(
        "ignored", encoding="utf-8"
    )

    assert organizer.list_runs(str(tmp_path)) == [
        {
            "id": "20261218_000000",
            "root": "/music",
            "moves": 1,
            "status": "done",
        }
    ]
    assert organizer.list_runs(str(tmp_path / "missing")) == []


def test_novo_run_dir_acrescenta_sufixo_quando_ha_colisao(monkeypatch, tmp_path):
    monkeypatch.setattr(organizer.time, "strftime", lambda _format: "20261218_000000")

    first_id, _ = organizer._new_run_dir(str(tmp_path))
    second_id, _ = organizer._new_run_dir(str(tmp_path))

    assert first_id == "20261218_000000"
    assert second_id == "20261218_000000_2"


def test_dry_run_lista_movimentos_sem_tocar_nos_arquivos(tmp_path, monkeypatch):
    root = tmp_path / "music"
    source = _preparar(root)
    output = []
    monkeypatch.setattr(organizer.ui, "emit", output.append)
    monkeypatch.setattr(organizer.ui, "step", output.append)
    monkeypatch.setattr(organizer, "metadata_for_file", lambda _path, *_a: _attrs())

    result = _organizar(root, tmp_path / "config", dry_run=True)

    assert result["planned"] == 2
    assert result["moved"] == 0
    assert result["tracks"] == 1
    assert result["sidecars"] == 1
    assert source.exists()
    assert source.with_suffix(".lrc").exists()
    assert not (tmp_path / "config").exists()
    texto = " ".join(" ".join(output).split())
    assert "Faixas : 1" in texto and "Relacionados da faixa : 1" in texto
    assert "Pastas vazias que seriam removidas" in texto
    assert len(result["pastas_vazias_seriam_removidas"]) == 1
    assert any(
        "pasta antiga" in line and "Artista/Meu álbum" in line for line in output
    )
    assert not any("faixa.lrc" in line for line in output)
    assert all(str(root) not in line for line in output)


def test_dry_run_show_files_exibe_detalhes_relativos(tmp_path, monkeypatch):
    root = tmp_path / "music"
    _preparar(root)
    output = []
    monkeypatch.setattr(organizer.ui, "emit", output.append)
    monkeypatch.setattr(organizer.ui, "step", output.append)
    monkeypatch.setattr(organizer, "metadata_for_file", lambda _path, *_a: _attrs())

    _organizar(root, tmp_path / "config", dry_run=True, show_files=True)

    assert any("pasta antiga/faixa.flac" in line for line in output)
    assert any("pasta antiga/faixa.lrc" in line for line in output)
    assert all(str(root) not in line for line in output)


def test_nao_acrescenta_marcador_explicito_ausente_do_nome_original(
    tmp_path, monkeypatch
):
    root = tmp_path / "music"
    source = root / "Artista" / "Meu álbum" / "08 - Erro Favorito.flac"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"audio dummy")
    attrs = _attrs("Erro Favorito 🅴")
    attrs["track_number"] = "08"
    attrs["ExplicitFlag"] = ""
    monkeypatch.setattr(organizer, "metadata_for_file", lambda _path, *_a: attrs)

    result = _organizar(root, tmp_path / "config", dry_run=True)

    assert result["planned"] == 0
    assert source.exists()
    assert not (source.parent / "08 - Erro Favorito 🅴.flac").exists()


def test_arquivos_ocultos_e_assets_da_pasta_acompanham_o_album(tmp_path, monkeypatch):
    root = tmp_path / "music"
    source = _preparar(root)
    report = source.parent / ".report.json"
    report.write_text('{"album": "Meu álbum"}\n', encoding="utf-8")
    cover = source.parent / "Scans" / "cover.jpg"
    cover.parent.mkdir()
    cover.write_bytes(b"cover")
    monkeypatch.setattr(organizer, "metadata_for_file", lambda _path, *_a: _attrs())

    original_snapshot = {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }
    preview = _organizar(root, tmp_path / "config", dry_run=True, show_files=True)
    assert preview["tracks"] == 1
    assert preview["sidecars"] == 3
    assert {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    } == original_snapshot

    backup = tmp_path / "music-backup-before-organize"
    shutil.copytree(root, backup)
    backup_snapshot = {
        path.relative_to(backup).as_posix(): path.read_bytes()
        for path in backup.rglob("*")
        if path.is_file()
    }
    assert backup_snapshot == original_snapshot

    result = _organizar(root, tmp_path / "config")
    destination = root / "Artista" / "Meu álbum"
    assert result["moved"] == 4
    assert (destination / ".report.json").read_text(encoding="utf-8").startswith("{")
    assert (destination / "Scans" / "cover.jpg").read_bytes() == b"cover"

    undone = organizer.undo_run(str(tmp_path / "config"), result["run_id"])
    assert undone["restored"] == 4
    assert report.exists() and cover.exists() and source.exists()
    restored_snapshot = {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }
    assert restored_snapshot == backup_snapshot


def test_resumo_cli_separa_alterados_sem_mudancas_e_pulados(tmp_path, monkeypatch):
    root = tmp_path / "music"
    _preparar(root)
    monkeypatch.setattr(organizer, "metadata_for_file", lambda _path, *_a: _attrs())
    output = []
    for name in ("emit", "step", "ok", "warn", "error"):
        monkeypatch.setattr(organizer.ui, name, output.append)
    arguments = SimpleNamespace(
        undo_list=False,
        undo=None,
        DIR=None,
        dry_run=False,
        no_undo=False,
        include_playlists=False,
        show_files=False,
    )

    status = organizer.cmd_organize(
        arguments,
        directory=str(root),
        journal_base=str(tmp_path / "config"),
        folder_format="{album_artist}/{album_title}",
        track_format="{track_number} - {track_title}",
        multiple_disc_track_format="{disc_number}.{track_number} - {track_title}",
    )
    text = "\n".join(output)

    assert status == 0
    assert "Organização concluída." in text
    assert "Faixas analisadas" in text and ": 1" in text
    assert "Faixas movidas" in text and ": 1" in text
    assert "Faixas sem alterações" in text
    assert "Álbuns/pastas alterados" in text
    assert "Sem alterações" in text
    assert "Pulados / conflitos" in text
    assert "Nenhum." in text
    assert "Para desfazer: qobuz-dl organize --undo" in text


def test_move_audio_e_lrc_pode_ser_desfeito(tmp_path, monkeypatch):
    root = tmp_path / "music"
    source = _preparar(root)
    output = []
    monkeypatch.setattr(organizer.ui, "emit", output.append)
    monkeypatch.setattr(organizer.ui, "step", output.append)
    monkeypatch.setattr(organizer, "metadata_for_file", lambda _path, *_a: _attrs())

    result = _organizar(root, tmp_path / "config")
    destination = root / "Artista" / "Meu álbum" / "01 - Minha faixa.flac"
    sidecar = destination.with_suffix(".lrc")

    assert result["moved"] == 2
    assert result["run_id"]
    assert destination.read_bytes() == b"audio dummy"
    assert sidecar.read_text(encoding="utf-8") == "[00:01.00]teste\n"
    assert not source.exists()
    assert all(str(root) not in line for line in output)

    undone = organizer.undo_run(str(tmp_path / "config"), result["run_id"])
    assert undone["restored"] == 2
    assert source.read_bytes() == b"audio dummy"
    assert source.with_suffix(".lrc").exists()
    assert not destination.exists()


def test_colisao_de_destino_nao_sobrescreve_arquivo(tmp_path, monkeypatch):
    root = tmp_path / "music"
    source = _preparar(root)
    target = root / "Artista" / "Meu álbum" / "01 - Minha faixa.flac"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"arquivo existente")
    monkeypatch.setattr(organizer, "metadata_for_file", lambda _path, *_a: _attrs())

    result = _organizar(root, tmp_path / "config")

    assert result["moved"] == 0
    assert result["errors"] >= 1
    assert source.read_bytes() == b"audio dummy"
    assert target.read_bytes() == b"arquivo existente"


def test_formato_nao_pode_escapar_da_pasta_da_biblioteca(tmp_path, monkeypatch):
    root = tmp_path / "music"
    source = _preparar(root)
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        (root / "link").symlink_to(outside, target_is_directory=True)
    except (NotImplementedError, OSError):
        pytest.skip("symlinks indisponíveis neste sistema")
    monkeypatch.setattr(organizer, "metadata_for_file", lambda _path, *_a: _attrs())

    result = organizer.organize_directory(
        str(root),
        folder_format="link/{album_artist}",
        track_format="{track_number} - {track_title}",
        multiple_disc_track_format="{disc_number}.{track_number} - {track_title}",
        journal_base=str(tmp_path / "config"),
        dry_run=True,
    )

    assert result["planned"] == 0
    assert result["errors"] == 1
    assert source.exists()


def test_undo_last_resolve_journal_mais_recente(tmp_path, monkeypatch):
    root = tmp_path / "music"
    source = _preparar(root)
    monkeypatch.setattr(organizer, "metadata_for_file", lambda _path, *_a: _attrs())

    result = _organizar(root, tmp_path / "config")
    undone = organizer.undo_run(str(tmp_path / "config"), "last")

    assert result["run_id"]
    assert undone["restored"] == 2
    assert source.exists()


def test_playlist_e_preservada_por_padrao(tmp_path, monkeypatch):
    root = tmp_path / "music"
    source = _preparar(root / "Playlist" / "Mix")
    monkeypatch.setattr(organizer, "metadata_for_file", lambda _path, *_a: _attrs())

    result = _organizar(root, tmp_path / "config", dry_run=True)

    assert result["planned"] == 0
    assert source.exists()


def _metadata_com_tags(monkeypatch, tags, artists_with_comma=()):
    audio = SimpleNamespace(
        info=SimpleNamespace(bits_per_sample=24, sample_rate=96000, length=210)
    )
    monkeypatch.setattr(organizer, "_read_tag_values", lambda _path: (tags, audio))
    monkeypatch.setattr(organizer, "qualidade_do_arquivo", lambda _path: None)
    return organizer.metadata_for_file("track.flac", artists_with_comma)


def test_pasta_so_com_primeiro_artista_principal_tag_unida(monkeypatch):
    # multi_value_tags desligado: ALBUMARTIST é um texto só, unido.
    result = _metadata_com_tags(
        monkeypatch,
        {
            "TITLE": "Faixa",
            "ALBUM": "Disco",
            "ARTIST": "Artista A, Artista B",
            "ALBUMARTIST": "Artista A, Artista B",
        },
    )
    # Nome do arquivo mantém todos; a pasta, só o principal.
    assert result["album_artist"] == "Artista A, Artista B"
    assert result["artist"] == "Artista A, Artista B"
    assert result["_artista_pasta"] == "Artista A"


def test_pasta_so_com_primeiro_artista_principal_tag_multivalorada(monkeypatch):
    result = _metadata_com_tags(
        monkeypatch,
        {
            "TITLE": "Faixa",
            "ALBUM": "Disco",
            "ARTIST": ["Artista A", "Artista B"],
            "ALBUMARTIST": ["Artista A", "Artista B"],
        },
    )
    assert result["album_artist"] == "Artista A, Artista B"
    assert result["_artista_pasta"] == "Artista A"


def test_pasta_nome_com_virgula_fica_intacto(monkeypatch):
    # Embutido (Tyler, The Creator) e do config (artists_with_comma).
    result = _metadata_com_tags(
        monkeypatch,
        {
            "TITLE": "Faixa",
            "ALBUM": "Disco",
            "ARTIST": "Tyler, The Creator, Convidado",
            "ALBUMARTIST": "Tyler, The Creator",
        },
    )
    assert result["_artista_pasta"] == "Tyler, The Creator"

    result = _metadata_com_tags(
        monkeypatch,
        {
            "TITLE": "Faixa",
            "ALBUM": "Disco",
            "ARTIST": "Banda, Do Fulano, Outro",
            "ALBUMARTIST": "Banda, Do Fulano, Outro",
        },
        artists_with_comma=("Banda, Do Fulano",),
    )
    assert result["_artista_pasta"] == "Banda, Do Fulano"
    assert result["album_artist"] == "Banda, Do Fulano, Outro"


def test_pasta_compilacao_continua_various_artists(monkeypatch):
    result = _metadata_com_tags(
        monkeypatch,
        {
            "TITLE": "Faixa",
            "ALBUM": "Coletânea",
            "ARTIST": "Artista A",
            "ALBUMARTIST": "Various Artists",
        },
    )
    assert result["_artista_pasta"] == "Various Artists"


def test_organize_pasta_principal_e_arquivo_com_todos(tmp_path, monkeypatch):
    root = tmp_path / "music"
    source = _preparar(root)
    attrs = _attrs()
    attrs.update(
        {
            "album_artist": "Artista A, Artista B",
            "artist": "Artista A, Artista B",
            "_artista_pasta": "Artista A",
        }
    )
    monkeypatch.setattr(organizer, "metadata_for_file", lambda _path, *_a: dict(attrs))

    result = organizer.organize_directory(
        str(root),
        folder_format="{artist} - {album_title}",
        track_format="{track_number} - {artist} - {track_title}",
        multiple_disc_track_format="{disc_number}.{track_number} - {track_title}",
        journal_base=str(tmp_path / "config"),
        dry_run=True,
    )

    destino = result["changes"][0]["destination"]
    assert os.path.join("Artista A - Meu álbum", "01 - ") in destino
    assert "Artista A, Artista B - Minha faixa.flac" in destino
    assert source.exists()  # dry-run não move nada


def test_leitor_id3_preserva_artistas_multivalorados(monkeypatch):
    class Frame:
        def __init__(self, frame_id, text):
            self.FrameID = frame_id
            self.text = text

    audio = SimpleNamespace(
        tags={
            "a": Frame("TPE1", ["Artista A", "Artista B"]),
            "b": Frame("TPE2", ["Artista A, Artista B"]),
        }
    )
    monkeypatch.setattr(organizer, "MP3", lambda _path: audio)

    values, _ = organizer._id3_values("track.mp3")

    assert values["ARTIST"] == ["Artista A", "Artista B"]
    assert values["ALBUMARTIST"] == "Artista A, Artista B"
    assert organizer._artistas_da_tag(values, "ARTIST") == [
        "Artista A",
        "Artista B",
    ]
    assert organizer._artistas_da_tag(values, "ALBUMARTIST") == [
        "Artista A",
        "Artista B",
    ]


def test_pasta_multivalorada_nao_redivide_nome_com_virgula(monkeypatch):
    # Cada entrada da tag multivalorada já é um artista: mesmo sem
    # cadastro em artists_with_comma, a vírgula do nome fica intacta.
    result = _metadata_com_tags(
        monkeypatch,
        {
            "TITLE": "Faixa",
            "ALBUM": "Disco",
            "ARTIST": ["Fulano, O Grande", "Sem Virgula"],
            "ALBUMARTIST": ["Fulano, O Grande", "Sem Virgula"],
        },
    )
    assert result["_artista_pasta"] == "Fulano, O Grande"
    assert result["album_artist"] == "Fulano, O Grande, Sem Virgula"
