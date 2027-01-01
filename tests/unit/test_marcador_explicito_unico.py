"""Marcador 🅴 único: arquivo/TITLE/advisory/playlist/multi/organize/
dedup/retroativo/existente.

Explícita leva exatamente um 🅴 no fim do TITLE/TITLESORT e do nome
do arquivo; limpa não mantém 🅴/[E] final vindo da API. Organize é
idempotente, tags online renomeia só o marcador, offline reconcilia
do arquivo sem inventar nem rebaixar e existente sem marcador com
prova forte de ID/ISRC não baixa duplicado.
"""

import asyncio
import json
import os
import threading
import time
import unicodedata

import pytest
from mutagen.flac import FLAC

from qobuz_dl import downloader, metadata, retro_tags, tags_journal
from qobuz_dl.auxiliares.marcador_explicito import (
    evidencia_explicita,
    renomear_so_marcador,
    stem_com_marcador,
    titulo_com_marcador,
    titulo_versao_canonico,
)
from qobuz_dl.auxiliares.plataforma import ajustar_nome_faixa
from qobuz_dl.biblioteca import identidade
from qobuz_dl.biblioteca import library_organizer as organizer
from qobuz_dl.configuracao.constants import DEFAULT_MULTIPLE_DISC_TRACK
from qobuz_dl.downloads.track_identity import (
    adotar_existente_variante_marcador,
    build_name_stems,
    release_claims,
    resolve_output_path,
)
from qobuz_dl.settings import QobuzDLSettings

from .test_metadata_tagging import _album, _flac_minimo, _item

pytestmark = pytest.mark.unit


def _flac_com_tags(caminho, tags):
    _flac_minimo(caminho)
    audio = FLAC(str(caminho))
    for chave, valor in tags.items():
        audio[chave] = valor
    audio.save()
    return caminho


class TestHelper:
    @pytest.mark.parametrize(
        ("titulo", "explicito", "esperado"),
        [
            ("X", True, "X 🅴"),
            ("X 🅴", True, "X 🅴"),
            ("X [E]", True, "X 🅴"),
            ("X 🅴 🅴 [E]", True, "X 🅴"),
            ("X 🅴", False, "X"),
            ("X [E]", False, "X"),
            ("X", False, "X"),
            ("X 🅴 🅴", None, "X 🅴"),
            ("X", None, "X"),
            ("", True, ""),
        ],
    )
    def test_titulo_com_marcador(self, titulo, explicito, esperado):
        assert titulo_com_marcador(titulo, explicito) == esperado

    def test_versao_depois_da_base_sem_marcador(self):
        assert titulo_versao_canonico("X 🅴", "Ao Vivo", True) == "X (Ao Vivo) 🅴"
        assert titulo_versao_canonico("X [E]", "Ao Vivo", False) == "X (Ao Vivo)"

    def test_stem_marcador_depois_dos_sufixos(self):
        # Playlist com álbum/ID e template com ISRC: um 🅴 só, no fim.
        assert stem_com_marcador("Artista - X 🅴 (Álbum)", True) == (
            "Artista - X (Álbum) 🅴"
        )
        assert stem_com_marcador("Artista - X 🅴 (Álbum) [123]", True) == (
            "Artista - X (Álbum) [123] 🅴"
        )
        assert stem_com_marcador("01. X 🅴 [US1234567890]", True) == (
            "01. X [US1234567890] 🅴"
        )
        assert stem_com_marcador("01. X [E] [US1234567890]", False) == (
            "01. X [US1234567890]"
        )
        assert stem_com_marcador("Artista - X 🅴 (Álbum)", None) == (
            "Artista - X (Álbum) 🅴"
        )
        assert stem_com_marcador("01. X", True) == "01. X 🅴"
        assert stem_com_marcador("01. X 🅴 🅴", True) == "01. X 🅴"

    def test_espacamento_personalizado_preservado(self):
        # Limpa sem marcador não é renomeada só p/ compactar espaços;
        # explícita mantém o espaçamento do resto do nome.
        assert stem_com_marcador("01.  Faixa (Ao Vivo )", False) == (
            "01.  Faixa (Ao Vivo )"
        )
        assert stem_com_marcador("01.  Faixa (Ao Vivo )", True) == (
            "01.  Faixa (Ao Vivo ) 🅴"
        )
        assert stem_com_marcador("01.  Faixa 🅴 (Ao Vivo )", True) == (
            "01.  Faixa (Ao Vivo ) 🅴"
        )
        assert stem_com_marcador("01.  Faixa 🅴 (Ao Vivo )", False) == (
            "01.  Faixa (Ao Vivo )"
        )

    def test_evidencia_sem_rebaixar_nem_inventar(self):
        assert evidencia_explicita({"RATING": ["Explicit"]}) is True
        assert evidencia_explicita({"TITLE": ["X 🅴"], "EXPLICIT": ["0"]}) is True
        assert evidencia_explicita({"EXPLICIT": ["0"]}) is False
        assert evidencia_explicita({"ITUNESADVISORY": ["2"]}) is False
        assert evidencia_explicita({"TITLE": ["X"]}) is None
        assert evidencia_explicita({}) is None

    def test_renomear_protecoes_e_sidecar(self, tmp_path):
        origem = tmp_path / "01. X.flac"
        origem.write_bytes(b"audio")
        (tmp_path / "01. X.lrc").write_text("[00:01.00]oi\n", encoding="utf-8")

        destino, relacionados, motivo = renomear_so_marcador(str(origem), True)

        assert motivo == ""
        assert destino == str(tmp_path / "01. X 🅴.flac")
        assert (tmp_path / "01. X 🅴.flac").exists()
        assert (tmp_path / "01. X 🅴.lrc").exists()
        assert relacionados

        # Destino ocupado: recusa tudo, nada move.
        outra = tmp_path / "02. Y.flac"
        outra.write_bytes(b"audio")
        (tmp_path / "02. Y 🅴.flac").write_bytes(b"outra")
        destino, _rel, motivo = renomear_so_marcador(str(outra), True)
        assert destino is None and "já existe" in motivo
        assert outra.exists()

        # Dry-run não toca no disco.
        terceira = tmp_path / "03. Z.flac"
        terceira.write_bytes(b"audio")
        destino, _rel, _motivo = renomear_so_marcador(str(terceira), True, dry_run=True)
        assert destino == str(tmp_path / "03. Z 🅴.flac")
        assert terceira.exists()
        assert not (tmp_path / "03. Z 🅴.flac").exists()


class TestTagsApi:
    @pytest.mark.parametrize("titulo_api", ["Faixa 🅴", "Faixa [E]", "Faixa"])
    def test_explicita_um_marcador_e_limpa_nenhum(self, titulo_api):
        explicita = metadata._get_tags_to_add(
            _album(title="Álbum 🅴"),
            _item(title=titulo_api, parental_warning=True),
            QobuzDLSettings(),
        )
        assert explicita["TITLE"] == "Faixa 🅴"
        assert explicita["TITLESORT"] == explicita["TITLE"]
        assert explicita["ALBUM"] == "Álbum"
        assert explicita["ALBUMSORT"] == "Álbum"
        assert explicita["EXPLICIT"] == "1"
        assert explicita["ITUNESADVISORY"] == "1"
        assert explicita["RATING"] == "Explicit"

        limpa = metadata._get_tags_to_add(
            _album(),
            _item(title=titulo_api, parental_warning=False),
            QobuzDLSettings(),
        )
        assert limpa["TITLE"] == "Faixa"
        assert limpa["TITLESORT"] == "Faixa"
        assert limpa["EXPLICIT"] == ""
        assert limpa["RATING"] == ""


class TestNomeArquivo:
    def _attr(self, titulo, parental):
        track = {
            "id": 1,
            "title": titulo,
            "version": "",
            "track_number": 1,
            "media_number": 2,
            "release_date_original": "2024-01-01",
            "performer": {"name": "Artista"},
            "parental_warning": parental,
        }
        album = {"title": "Álbum", "artist": {"name": "Artista"}}
        return downloader.Download._get_filename_attr("Artista", track, album)

    def test_playlist_e_multi_com_um_marcador(self):
        attr = self._attr("X [E]", True)
        # Playlist: {artist} - {track_title} já leva o marcador.
        assert "{artist} - {track_title}".format(**attr) == "Artista - X 🅴"
        # Multi-disco padrão e template salvo antigo sem {explicit}.
        assert DEFAULT_MULTIPLE_DISC_TRACK.format(**attr) == "02.01 - X 🅴"
        antigo = "{disc_number}.{track_number} - {track_title_base}".format(**attr)
        assert stem_com_marcador(antigo, True) == "02.01 - X 🅴"
        # Álbum: base limpa + {explicit} soma um só.
        assert "{track_number}. {track_title_base} {explicit}".format(**attr) == (
            "01. X 🅴"
        )

    def test_limpa_sem_marcador_final_da_api(self):
        attr = self._attr("X 🅴", False)
        assert attr["track_title"] == "X"
        assert attr["track_title_base"] == "X"
        assert attr["explicit"] == ""

    def test_candidatos_playlist_marcador_final_e_truncamento(self):
        stems = build_name_stems(
            "Artista - " + "X" * 220 + " 🅴",
            "Álbum",
            "123",
            sanitize=lambda texto: texto,
            explicito=True,
        )
        assert stems[0].endswith(" 🅴")
        assert stems[1].endswith("(Álbum) 🅴")
        assert stems[2].endswith("(Álbum) [123] 🅴")
        assert all(len(stem) <= 180 for stem in stems)
        assert all(stem.count("🅴") == 1 for stem in stems)

    def test_windows_preserva_marcador_depois_do_id(self):
        destino = ajustar_nome_faixa(
            "C:\\" + "p" * 170,
            "Artista - " + "X" * 100 + " 🅴.flac",
            track_id="123",
            sistema="win32",
        )
        assert len(destino) <= 260
        assert destino.endswith(" 🅴.flac")
        assert destino.count("🅴") == 1


class TestOrganize:
    def _organizar(self, root, config, **kwargs):
        return organizer.organize_directory(
            str(root),
            folder_format="{album_artist}/{album_title}",
            track_format="{track_number}. {track_title_base} {explicit}",
            multiple_disc_track_format=DEFAULT_MULTIPLE_DISC_TRACK,
            journal_base=str(config),
            **kwargs,
        )

    def _preparar(self, root, nome, tags):
        pasta = root / "Artista" / "Meu álbum"
        pasta.mkdir(parents=True)
        base = {
            "TITLE": "Erro Favorito",
            "ALBUM": "Meu álbum",
            "ARTIST": "Artista",
            "ALBUMARTIST": "Artista",
            "TRACKNUMBER": "8",
        }
        base.update(tags)
        return _flac_com_tags(pasta / nome, base)

    def test_idempotente_sem_duplicar(self, tmp_path):
        root = tmp_path / "music"
        self._preparar(
            root,
            "08. Erro Favorito 🅴.flac",
            {"TITLE": "Erro Favorito 🅴", "EXPLICIT": "1"},
        )
        resultado = self._organizar(root, tmp_path / "config", dry_run=True)
        assert resultado["planned"] == 0

    def test_so_rating_ou_so_titulo_ganha_marcador(self, tmp_path):
        for nome_pasta, tags in (
            ("rating", {"RATING": "Explicit"}),
            ("titulo", {"TITLE": "Erro Favorito 🅴"}),
        ):
            root = tmp_path / nome_pasta
            origem = self._preparar(root, "08. Erro Favorito.flac", tags)
            self._organizar(root, tmp_path / f"config-{nome_pasta}")
            assert not origem.exists()
            assert (origem.parent / "08. Erro Favorito 🅴.flac").exists()


class TestRetroOffline:
    def test_dicionario_reconcilia_sem_inventar(self):
        settings = QobuzDLSettings()
        so_rating = retro_tags._dicionario_offline(
            {"TITLE": ["X"], "RATING": ["Explicit"]}, settings
        )
        assert so_rating["TITLE"] == "X 🅴"
        assert so_rating["TITLESORT"] == "X 🅴"
        assert so_rating["EXPLICIT"] == "1"
        assert so_rating["ITUNESADVISORY"] == "1"

        so_titulo = retro_tags._dicionario_offline(
            {"TITLE": ["X 🅴 🅴"], "EXPLICIT": ["0"]}, settings
        )
        assert so_titulo["TITLE"] == "X 🅴"
        assert so_titulo["EXPLICIT"] == "1"
        assert so_titulo["RATING"] == "Explicit"

        sem_evidencia = retro_tags._dicionario_offline({"TITLE": ["X"]}, settings)
        assert sem_evidencia["TITLE"] == "X"
        assert "EXPLICIT" not in sem_evidencia
        assert "RATING" not in sem_evidencia

    def test_offline_renomeia_e_segunda_passada_idempotente(self, tmp_path):
        arquivo = _flac_com_tags(
            tmp_path / "01. X.flac",
            {"TITLE": "X", "ARTIST": "Artista", "RATING": "Explicit"},
        )
        stats = asyncio.run(
            retro_tags.retag_directory(
                str(tmp_path), None, QobuzDLSettings(), offline=True
            )
        )
        assert stats["renamed"] == 1
        assert not arquivo.exists()
        renomeado = tmp_path / "01. X 🅴.flac"
        assert renomeado.exists()
        tags = FLAC(str(renomeado))
        assert tags["TITLE"] == ["X 🅴"]
        assert tags["EXPLICIT"] == ["1"]

        stats2 = asyncio.run(
            retro_tags.retag_directory(
                str(tmp_path), None, QobuzDLSettings(), offline=True
            )
        )
        assert stats2["renamed"] == 0
        assert stats2["updated"] == 0


class TestRetroOnline:
    def test_online_renomeia_so_marcador_e_dry_run_nao_move(
        self, tmp_path, monkeypatch
    ):
        arquivo = _flac_com_tags(
            tmp_path / "01. X.flac",
            {"TITLE": "X", "ARTIST": "Artista", "QOBUZTRACKID": "555"},
        )
        (tmp_path / "01. X.lrc").write_text("[00:01.00]oi\n", encoding="utf-8")
        item = _item(title="X [E]", parental_warning=True, album={"id": 999})
        album = _album(tracks={"items": [item]})

        class Cliente:
            async def get_track_meta(self, track_id):
                return item

            async def get_album_meta(self, album_id):
                return album

        class SessaoFalsa:
            async def aclose(self):
                pass

        monkeypatch.setattr(retro_tags, "make_client", lambda **kw: SessaoFalsa())

        stats = asyncio.run(
            retro_tags.retag_directory(
                str(tmp_path),
                Cliente(),
                QobuzDLSettings(),
                tags_only=True,
                dry_run=True,
            )
        )
        assert stats["renamed"] == 1
        assert arquivo.exists()
        assert not (tmp_path / "01. X 🅴.flac").exists()

        stats = asyncio.run(
            retro_tags.retag_directory(
                str(tmp_path), Cliente(), QobuzDLSettings(), tags_only=True
            )
        )
        assert stats["renamed"] == 1
        assert not arquivo.exists()
        renomeado = tmp_path / "01. X 🅴.flac"
        assert renomeado.exists()
        assert (tmp_path / "01. X 🅴.lrc").exists()
        assert FLAC(str(renomeado))["TITLE"] == ["X 🅴"]


class TestUndoRenomeacao:
    def test_undo_devolve_tags_e_nome_antigo(self, tmp_path):
        biblioteca = tmp_path / "musicas"
        biblioteca.mkdir()
        arquivo = _flac_com_tags(
            biblioteca / "01. X.flac", {"TITLE": "X", "ARTIST": "Artista"}
        )
        (biblioteca / "01. X.lrc").write_text("[00:01.00]oi\n", encoding="utf-8")
        journal = tags_journal.Journal.create(
            str(tmp_path / "config"), "tags", str(biblioteca)
        )
        assert journal.begin(str(arquivo))
        audio = FLAC(str(arquivo))
        audio["TITLE"] = "X 🅴"
        audio.save()
        assert journal.finish(str(arquivo))
        destino, relacionados, motivo = renomear_so_marcador(str(arquivo), True)
        assert destino and not motivo
        assert journal.record_rename(str(arquivo), destino, relacionados)

        resultado = tags_journal.undo_run(str(tmp_path / "config"))

        assert resultado["restored"] == 1
        assert arquivo.exists()
        assert (biblioteca / "01. X.lrc").exists()
        assert not (biblioteca / "01. X 🅴.flac").exists()
        assert FLAC(str(arquivo))["TITLE"] == ["X"]


class TestExistente:
    def test_adota_com_id_ou_isrc_e_recusa_sem_prova(self, tmp_path):
        destino = str(tmp_path / "01. X 🅴.flac")

        sem_prova = _flac_com_tags(tmp_path / "01. X.flac", {"TITLE": "X 🅴"})
        assert adotar_existente_variante_marcador([destino], "555") is None
        assert sem_prova.exists()

        audio = FLAC(str(sem_prova))
        audio["QOBUZTRACKID"] = "999"
        audio["ISRC"] = "US1234567890"
        audio.save()
        # ID contrário recusa mesmo com ISRC igual.
        assert (
            adotar_existente_variante_marcador([destino], "555", "US1234567890") is None
        )

        del audio["QOBUZTRACKID"]
        audio.save()
        adotado = adotar_existente_variante_marcador([destino], "555", "US1234567890")
        assert adotado == destino
        assert os.path.isfile(destino)
        assert not sem_prova.exists()

    def test_adota_com_id_e_sidecar(self, tmp_path):
        origem = _flac_com_tags(
            tmp_path / "Artista - X.flac",
            {"TITLE": "X 🅴", "QOBUZTRACKID": "555"},
        )
        (tmp_path / "Artista - X.lrc").write_text("[00:01.00]oi\n", encoding="utf-8")
        destino = str(tmp_path / "Artista - X 🅴.flac")
        assert adotar_existente_variante_marcador([destino], "555") == destino
        assert not origem.exists()
        assert (tmp_path / "Artista - X 🅴.lrc").exists()


class TestReferenciasPlaylist:
    def test_tags_atualiza_m3u_e_links_e_undo_reaponta(self, tmp_path):
        biblioteca = tmp_path / "musicas"
        album = biblioteca / "Album"
        playlist = biblioteca / "Playlist" / "Mix"
        album.mkdir(parents=True)
        playlist.mkdir(parents=True)
        arquivo = _flac_com_tags(
            album / "Artista - X.flac",
            {
                "TITLE": "X",
                "ARTIST": "Artista",
                "RATING": "Explicit",
                "QOBUZTRACKID": "555",
            },
        )
        m3u = playlist / "Mix.m3u8"
        m3u.write_text(
            "#EXTM3U\n#EXTINF:10, Artista - X\n../../Album/Artista - X.flac\n",
            encoding="utf-8",
        )
        links = playlist / ".playlist_links.json"
        links.write_text(
            json.dumps({"links": {"555": "../../Album/Artista - X.flac"}}),
            encoding="utf-8",
        )
        journal = tags_journal.Journal.create(
            str(tmp_path / "config"), "tags", str(album)
        )
        settings = QobuzDLSettings(
            default_folder=str(biblioteca), library_root=str(biblioteca)
        )

        stats = asyncio.run(
            retro_tags.retag_directory(
                str(album),
                None,
                settings,
                offline=True,
                journal=journal,
            )
        )

        renomeado = album / "Artista - X 🅴.flac"
        assert stats["renamed"] == 1
        assert renomeado.exists()
        assert "../../Album/Artista - X 🅴.flac" in m3u.read_text(encoding="utf-8")
        assert json.loads(links.read_text(encoding="utf-8"))["links"]["555"] == (
            "../../Album/Artista - X 🅴.flac"
        )

        resultado = tags_journal.undo_run(str(tmp_path / "config"))

        assert resultado["restored"] >= 1
        assert arquivo.exists()
        assert not renomeado.exists()
        assert "../../Album/Artista - X.flac" in m3u.read_text(encoding="utf-8")
        assert "🅴.flac" not in m3u.read_text(encoding="utf-8")
        assert json.loads(links.read_text(encoding="utf-8"))["links"]["555"] == (
            "../../Album/Artista - X.flac"
        )
        assert FLAC(str(arquivo))["TITLE"] == ["X"]

    def test_caixa_distinta_nao_troca_faixas_nem_playlists(self, tmp_path):
        maiuscula = _flac_com_tags(
            tmp_path / "Faixa.flac",
            {"TITLE": "Faixa", "ARTIST": "Artista", "RATING": "Explicit"},
        )
        minuscula = _flac_com_tags(
            tmp_path / "faixa.flac",
            {"TITLE": "faixa", "ARTIST": "Artista"},
        )
        if os.path.samefile(maiuscula, minuscula):
            pytest.skip("sistema de arquivos insensível a maiúsculas")
        m3u = tmp_path / "Mix.m3u8"
        m3u.write_text("#EXTM3U\nFaixa.flac\nfaixa.flac\n", encoding="utf-8")
        outra = tmp_path / "mix.m3u8"
        outra.write_text("#EXTM3U\nFaixa.flac\n", encoding="utf-8")
        if os.path.samefile(m3u, outra):
            pytest.skip("sistema de arquivos insensível a maiúsculas")
        links = tmp_path / ".playlist_links.json"
        links.write_text(
            json.dumps({"links": {"111": "Faixa.flac", "222": "faixa.flac"}}),
            encoding="utf-8",
        )
        settings = QobuzDLSettings(
            default_folder=str(tmp_path), library_root=str(tmp_path)
        )

        stats = asyncio.run(
            retro_tags.retag_directory(str(tmp_path), None, settings, offline=True)
        )

        assert stats["renamed"] == 1
        assert (tmp_path / "Faixa 🅴.flac").exists()
        assert minuscula.exists()
        assert m3u.read_text(encoding="utf-8") == (
            "#EXTM3U\nFaixa 🅴.flac\nfaixa.flac\n"
        )
        assert outra.read_text(encoding="utf-8") == "#EXTM3U\nFaixa 🅴.flac\n"
        dados = json.loads(links.read_text(encoding="utf-8"))["links"]
        assert dados == {"111": "Faixa 🅴.flac", "222": "faixa.flac"}

    def test_grafia_que_resolve_para_o_mesmo_arquivo_reaponta(self, tmp_path):
        # Volume que ignora maiúsculas (APFS padrão): ``faixa.flac``
        # resolve p/ ``Faixa.flac``. O link simbólico simula a mesma
        # resolução p/ o mesmo inode num volume sensível.
        arquivo = _flac_com_tags(
            tmp_path / "Faixa.flac",
            {"TITLE": "Faixa", "ARTIST": "Artista", "RATING": "Explicit"},
        )
        try:
            os.symlink(arquivo, tmp_path / "faixa.flac")
        except OSError:
            pytest.skip("symlink indisponível")
        m3u = tmp_path / "Mix.m3u8"
        m3u.write_text("#EXTM3U\nfaixa.flac\n", encoding="utf-8")
        links = tmp_path / ".playlist_links.json"
        links.write_text(json.dumps({"links": {"111": "faixa.flac"}}), encoding="utf-8")
        settings = QobuzDLSettings(
            default_folder=str(tmp_path), library_root=str(tmp_path)
        )

        stats = asyncio.run(
            retro_tags.retag_directory(str(tmp_path), None, settings, offline=True)
        )

        assert stats["renamed"] == 1
        assert (tmp_path / "Faixa 🅴.flac").exists()
        assert m3u.read_text(encoding="utf-8") == "#EXTM3U\nFaixa 🅴.flac\n"
        dados = json.loads(links.read_text(encoding="utf-8"))["links"]
        assert dados == {"111": "Faixa 🅴.flac"}

    def test_acento_decomposto_reaponta_como_mesma_entrada(self, tmp_path):
        # APFS resolve acento decomposto p/ a entrada composta; o
        # link simbólico com a grafia decomposta simula a mesma
        # resolução p/ o mesmo inode num volume sensível.
        nome_composto = unicodedata.normalize("NFC", "Café.flac")
        nome_decomposto = unicodedata.normalize("NFD", "Café.flac")
        arquivo = _flac_com_tags(
            tmp_path / nome_composto,
            {"TITLE": "Café", "ARTIST": "Artista", "RATING": "Explicit"},
        )
        try:
            os.symlink(arquivo, tmp_path / nome_decomposto)
        except OSError:
            pytest.skip("symlink indisponível")
        m3u = tmp_path / "Mix.m3u8"
        m3u.write_text(f"#EXTM3U\n{nome_decomposto}\n", encoding="utf-8")
        settings = QobuzDLSettings(
            default_folder=str(tmp_path), library_root=str(tmp_path)
        )

        stats = asyncio.run(
            retro_tags.retag_directory(str(tmp_path), None, settings, offline=True)
        )

        assert stats["renamed"] == 1
        esperado = unicodedata.normalize("NFC", "Café 🅴.flac")
        assert (tmp_path / esperado).exists()
        assert m3u.read_text(encoding="utf-8") == f"#EXTM3U\n{esperado}\n"

    def test_playlists_em_hardlink_ambas_reapontadas(self, tmp_path):
        arquivo = _flac_com_tags(
            tmp_path / "Faixa.flac",
            {"TITLE": "Faixa", "ARTIST": "Artista", "RATING": "Explicit"},
        )
        m3u = tmp_path / "Mix.m3u8"
        m3u.write_text("#EXTM3U\nFaixa.flac\n", encoding="utf-8")
        try:
            os.link(m3u, tmp_path / "mix.m3u8")
        except OSError:
            pytest.skip("hardlink indisponível")
        settings = QobuzDLSettings(
            default_folder=str(tmp_path), library_root=str(tmp_path)
        )

        stats = asyncio.run(
            retro_tags.retag_directory(str(tmp_path), None, settings, offline=True)
        )

        assert stats["renamed"] == 1
        assert (tmp_path / "Faixa 🅴.flac").exists()
        assert m3u.read_text(encoding="utf-8") == "#EXTM3U\nFaixa 🅴.flac\n"
        assert (tmp_path / "mix.m3u8").read_text(encoding="utf-8") == (
            "#EXTM3U\nFaixa 🅴.flac\n"
        )

    def test_hardlink_de_audio_nao_movido_nao_desvia_playlist(self, tmp_path):
        album = tmp_path / "Album"
        outra = tmp_path / "Outra"
        playlist = tmp_path / "Playlist" / "Mix"
        album.mkdir()
        outra.mkdir()
        playlist.mkdir(parents=True)
        arquivo = _flac_com_tags(
            album / "Faixa.flac",
            {"TITLE": "Faixa", "ARTIST": "Artista", "RATING": "Explicit"},
        )
        try:
            os.link(arquivo, outra / "Arquivo.flac")
        except OSError:
            pytest.skip("hardlink indisponível")
        m3u = playlist / "Mix.m3u8"
        m3u.write_text("#EXTM3U\n../../Outra/Arquivo.flac\n", encoding="utf-8")
        settings = QobuzDLSettings(
            default_folder=str(tmp_path), library_root=str(tmp_path)
        )

        stats = asyncio.run(
            retro_tags.retag_directory(str(album), None, settings, offline=True)
        )

        assert stats["renamed"] == 1
        assert (album / "Faixa 🅴.flac").exists()
        assert (outra / "Arquivo.flac").exists()
        assert m3u.read_text(encoding="utf-8") == (
            "#EXTM3U\n../../Outra/Arquivo.flac\n"
        )

    def test_linha_com_byte_nulo_nao_bloqueia_referencia_valida(self, tmp_path):
        arquivo = _flac_com_tags(
            tmp_path / "Faixa.flac",
            {"TITLE": "Faixa", "ARTIST": "Artista", "RATING": "Explicit"},
        )
        m3u = tmp_path / "Mix.m3u8"
        m3u.write_text(
            "#EXTM3U\nfile:///musica/%00.flac\nFaixa.flac\n",
            encoding="utf-8",
        )
        settings = QobuzDLSettings(
            default_folder=str(tmp_path), library_root=str(tmp_path)
        )

        stats = asyncio.run(
            retro_tags.retag_directory(str(tmp_path), None, settings, offline=True)
        )

        assert stats["renamed"] == 1
        assert not arquivo.exists()
        assert (tmp_path / "Faixa 🅴.flac").exists()
        assert m3u.read_text(encoding="utf-8") == (
            "#EXTM3U\nfile:///musica/%00.flac\nFaixa 🅴.flac\n"
        )

    def test_nome_iniciado_por_cerquilha_nao_vira_comentario(self, tmp_path):
        arquivo = _flac_com_tags(
            tmp_path / "#Faixa.flac",
            {"TITLE": "#Faixa", "ARTIST": "Artista", "RATING": "Explicit"},
        )
        m3u = tmp_path / "Mix.m3u8"
        m3u.write_text("#EXTM3U\n./#Faixa.flac\n", encoding="utf-8")
        settings = QobuzDLSettings(
            default_folder=str(tmp_path), library_root=str(tmp_path)
        )

        stats = asyncio.run(
            retro_tags.retag_directory(str(tmp_path), None, settings, offline=True)
        )

        assert stats["renamed"] == 1
        assert not arquivo.exists()
        assert (tmp_path / "#Faixa 🅴.flac").exists()
        assert m3u.read_text(encoding="utf-8") == "#EXTM3U\n./#Faixa 🅴.flac\n"

    def test_referencia_symlink_preserva_caminho_do_audio(self, tmp_path):
        arquivo = _flac_com_tags(
            tmp_path / "Artista - X.flac",
            {"TITLE": "X", "ARTIST": "Artista", "RATING": "Explicit"},
        )
        alvo = tmp_path / "fora.m3u8"
        alvo.write_text("#EXTM3U\nArtista - X.flac\n", encoding="utf-8")
        try:
            os.symlink(alvo, tmp_path / "Mix.m3u8")
        except OSError:
            pytest.skip("symlink indisponível")
        settings = QobuzDLSettings(
            default_folder=str(tmp_path), library_root=str(tmp_path)
        )

        stats = asyncio.run(
            retro_tags.retag_directory(str(tmp_path), None, settings, offline=True)
        )

        assert stats["renamed"] == 0
        assert arquivo.exists()
        assert not (tmp_path / "Artista - X 🅴.flac").exists()
        assert alvo.read_text(encoding="utf-8") == "#EXTM3U\nArtista - X.flac\n"


class TestUndoConflitoEPendente:
    def _preparar(self, tmp_path):
        biblioteca = tmp_path / "musicas"
        biblioteca.mkdir()
        arquivo = _flac_com_tags(
            biblioteca / "01. X.flac", {"TITLE": "X", "ARTIST": "Artista"}
        )
        (biblioteca / "01. X.lrc").write_text("[00:01.00]oi\n", encoding="utf-8")
        journal = tags_journal.Journal.create(
            str(tmp_path / "config"), "tags", str(biblioteca)
        )
        assert journal.begin(str(arquivo))
        audio = FLAC(str(arquivo))
        audio["TITLE"] = "X 🅴"
        audio.save()
        assert journal.finish(str(arquivo))
        return biblioteca, arquivo, journal

    def test_nome_ocupado_recusa_sem_tocar_tags_e_retry_completa(self, tmp_path):
        biblioteca, arquivo, journal = self._preparar(tmp_path)
        destino, relacionados, motivo = renomear_so_marcador(str(arquivo), True)
        assert destino and not motivo
        assert journal.record_rename(str(arquivo), destino, relacionados)
        arquivo.write_bytes(b"ocupante")

        resultado = tags_journal.undo_run(str(tmp_path / "config"))

        assert resultado["errors"] == 1
        assert resultado["restored"] == 0
        # Nada foi tocado: tags continuam como o tags deixou.
        assert FLAC(destino)["TITLE"] == ["X 🅴"]
        arquivo.unlink()

        resultado = tags_journal.undo_run(str(tmp_path / "config"))

        assert resultado["restored"] == 1
        assert arquivo.exists()
        assert (biblioteca / "01. X.lrc").exists()
        assert FLAC(str(arquivo))["TITLE"] == ["X"]

    def test_plano_pendente_recupera_movimento_interrompido(self, tmp_path):
        biblioteca, arquivo, journal = self._preparar(tmp_path)
        m3u = biblioteca / "Mix.m3u8"
        m3u.write_text("#EXTM3U\n01. X 🅴.flac\n", encoding="utf-8")
        destino = str(biblioteca / "01. X 🅴.flac")
        relacionados = [
            (str(biblioteca / "01. X.lrc"), str(biblioteca / "01. X 🅴.lrc"))
        ]
        assert journal.plan_rename(
            str(arquivo),
            destino,
            relacionados,
            [{"tipo": "m3u", "arquivo": str(m3u)}],
        )
        # Interrupção depois de mover áudio+sidecar e reapontar a
        # playlist, antes de confirmar no diário.
        os.rename(relacionados[0][0], relacionados[0][1])
        os.rename(str(arquivo), destino)

        resultado = tags_journal.undo_run(str(tmp_path / "config"))

        assert resultado["restored"] >= 1
        assert arquivo.exists()
        assert (biblioteca / "01. X.lrc").exists()
        assert not os.path.exists(destino)
        assert m3u.read_text(encoding="utf-8") == "#EXTM3U\n01. X.flac\n"
        assert FLAC(str(arquivo))["TITLE"] == ["X"]

    def test_edicao_posterior_a_interrupcao_nao_e_apagada(self, tmp_path):
        biblioteca, arquivo, journal = self._preparar(tmp_path)
        destino = str(biblioteca / "01. X 🅴.flac")
        relacionados = [
            (str(biblioteca / "01. X.lrc"), str(biblioteca / "01. X 🅴.lrc"))
        ]
        assert journal.plan_rename(str(arquivo), destino, relacionados, [])
        os.rename(relacionados[0][0], relacionados[0][1])
        os.rename(str(arquivo), destino)
        # Edição do usuário depois da interrupção, antes do undo.
        audio = FLAC(destino)
        audio["ARTIST"] = "Corrigido"
        audio.save()

        resultado = tags_journal.undo_run(str(tmp_path / "config"))

        assert resultado["restored"] == 0
        assert os.path.isfile(destino)
        assert not arquivo.exists()
        assert FLAC(destino)["ARTIST"] == ["Corrigido"]
        assert FLAC(destino)["TITLE"] == ["X 🅴"]

        # --force é a recuperação explícita: desfaz tudo mesmo assim.
        resultado = tags_journal.undo_run(str(tmp_path / "config"), force=True)

        assert resultado["restored"] >= 1
        assert arquivo.exists()
        assert (biblioteca / "01. X.lrc").exists()
        assert FLAC(str(arquivo))["TITLE"] == ["X"]
        assert FLAC(str(arquivo))["ARTIST"] == ["Artista"]

    def test_cancelamento_aguarda_transacao_inteira(self, tmp_path, monkeypatch):
        arquivo = _flac_com_tags(
            tmp_path / "01. X.flac", {"TITLE": "X 🅴", "ARTIST": "Artista"}
        )
        journal = tags_journal.Journal.create(
            str(tmp_path / "config"), "tags", str(tmp_path)
        )
        comecou = threading.Event()
        original = retro_tags.renomear_para_destino

        def lento(origem, destino):
            comecou.set()
            time.sleep(0.25)
            return original(origem, destino)

        monkeypatch.setattr(retro_tags, "renomear_para_destino", lento)

        async def rodar_e_cancelar():
            tarefa = asyncio.create_task(
                retro_tags._renomear_marcador(
                    str(arquivo),
                    True,
                    dry_run=False,
                    journal=journal,
                    raizes=(str(tmp_path),),
                )
            )
            while not comecou.is_set():
                await asyncio.sleep(0.01)
            tarefa.cancel()
            with pytest.raises(asyncio.CancelledError):
                await tarefa

        asyncio.run(rodar_e_cancelar())

        # A thread terminou a transação antes do cancelamento propagar.
        assert not arquivo.exists()
        assert (tmp_path / "01. X 🅴.flac").exists()
        resultado = tags_journal.undo_run(str(tmp_path / "config"))
        assert resultado["restored"] == 1
        assert arquivo.exists()


class TestExistenteReserva:
    def test_destino_reservado_por_outra_faixa_nao_e_ocupado(self, tmp_path):
        origem = _flac_com_tags(
            tmp_path / "Artista - X.flac",
            {"TITLE": "X 🅴", "QOBUZTRACKID": "222"},
        )
        simples = str(tmp_path / "Artista - X 🅴.flac")
        com_album = str(tmp_path / "Artista - X (Álbum) 🅴.flac")
        claimed_outra: list = []
        claimed_esta: list = []
        try:
            reservado, _estado = resolve_output_path([simples], "111", claimed_outra)
            assert reservado == simples
            adotado = adotar_existente_variante_marcador(
                [simples, com_album], "222", claimed=claimed_esta
            )
            assert adotado == com_album
            assert not os.path.exists(simples)
            assert os.path.isfile(com_album)
            assert not origem.exists()
        finally:
            release_claims(claimed_outra)
            release_claims(claimed_esta)

    def test_adota_legado_com_marcador_antes_do_album(self, tmp_path):
        origem = _flac_com_tags(
            tmp_path / "Artista - X 🅴 (Álbum).flac",
            {"TITLE": "X 🅴", "QOBUZTRACKID": "555"},
        )
        destino = str(tmp_path / "Artista - X (Álbum) 🅴.flac")
        assert adotar_existente_variante_marcador([destino], "555") == destino
        assert not origem.exists()
        assert os.path.isfile(destino)


class TestDedup:
    def test_titulo_base_ignora_marcador(self):
        assert identidade.separar_titulo("X 🅴")[0] == "X"
        assert identidade.separar_titulo("X [E]")[0] == "X"
        assert identidade.chave_texto("X [E]") == identidade.chave_texto("X 🅴")


class TestDevin170:
    """Achados do Devin no PR #170 (integração sobre a master)."""

    def test_organize_reaponta_playlist_e_undo_devolve(self, tmp_path):
        root = tmp_path / "music"
        album = root / "Artista" / "Meu álbum"
        album.mkdir(parents=True)
        origem = _flac_com_tags(
            album / "08. Erro Favorito.flac",
            {
                "TITLE": "Erro Favorito",
                "ALBUM": "Meu álbum",
                "ARTIST": "Artista",
                "ALBUMARTIST": "Artista",
                "TRACKNUMBER": "8",
                "RATING": "Explicit",
                "QOBUZTRACKID": "555",
            },
        )
        playlist = root / "Playlist" / "Mix"
        playlist.mkdir(parents=True)
        m3u = playlist / "Mix.m3u8"
        m3u.write_text(
            "#EXTM3U\n../../Artista/Meu álbum/08. Erro Favorito.flac\n",
            encoding="utf-8",
        )
        links = playlist / ".playlist_links.json"
        links.write_text(
            json.dumps(
                {"links": {"555": "../../Artista/Meu álbum/08. Erro Favorito.flac"}}
            ),
            encoding="utf-8",
        )
        config = tmp_path / "config"

        resultado = organizer.organize_directory(
            str(root),
            folder_format="{album_artist}/{album_title}",
            track_format="{track_number}. {track_title_base} {explicit}",
            multiple_disc_track_format=DEFAULT_MULTIPLE_DISC_TRACK,
            journal_base=str(config),
        )

        assert not origem.exists()
        assert (album / "08. Erro Favorito 🅴.flac").exists()
        assert resultado["referencias_playlist"] == 2
        assert "08. Erro Favorito 🅴.flac" in m3u.read_text(encoding="utf-8")
        assert "08. Erro Favorito 🅴.flac" in links.read_text(encoding="utf-8")

        desfeito = organizer.undo_run(str(config))

        assert desfeito["restored"] >= 1
        assert origem.exists()
        assert "08. Erro Favorito.flac" in m3u.read_text(encoding="utf-8")
        assert "🅴" not in m3u.read_text(encoding="utf-8")
        assert "🅴" not in links.read_text(encoding="utf-8")

    def test_organize_referencia_nao_migravel_bloqueia_album(self, tmp_path):
        root = tmp_path / "music"
        album = root / "Artista" / "Meu álbum"
        album.mkdir(parents=True)
        origem = _flac_com_tags(
            album / "08. Erro Favorito.flac",
            {
                "TITLE": "Erro Favorito",
                "ALBUM": "Meu álbum",
                "ARTIST": "Artista",
                "ALBUMARTIST": "Artista",
                "TRACKNUMBER": "8",
                "RATING": "Explicit",
            },
        )
        playlist = root / "Playlist" / "Mix"
        playlist.mkdir(parents=True)
        alvo = tmp_path / "fora.m3u8"
        alvo.write_text(
            "#EXTM3U\n../../Artista/Meu álbum/08. Erro Favorito.flac\n",
            encoding="utf-8",
        )
        try:
            os.symlink(alvo, playlist / "Mix.m3u8")
        except OSError:
            pytest.skip("symlink indisponível")

        resultado = organizer.organize_directory(
            str(root),
            folder_format="{album_artist}/{album_title}",
            track_format="{track_number}. {track_title_base} {explicit}",
            multiple_disc_track_format=DEFAULT_MULTIPLE_DISC_TRACK,
            journal_base=str(tmp_path / "config"),
        )

        assert origem.exists()
        assert not (album / "08. Erro Favorito 🅴.flac").exists()
        assert resultado["errors"] >= 1

    def test_adocao_inferior_ao_stream_nao_pula_upgrade(self, tmp_path):
        # Cópia antiga em CD (16/44,1) com prova forte: pedido 24-bit
        # (tier 7) não adota; pedido CD (tier 6) adota e renomeia.
        origem = _flac_com_tags(
            tmp_path / "01. X.flac", {"TITLE": "X 🅴", "QOBUZTRACKID": "555"}
        )
        destino = str(tmp_path / "01. X 🅴.flac")

        assert (
            adotar_existente_variante_marcador([destino], "555", tier_minimo=7) is None
        )
        assert origem.exists()
        assert not os.path.exists(destino)

        assert (
            adotar_existente_variante_marcador([destino], "555", tier_minimo=6)
            == destino
        )
        assert os.path.isfile(destino)

    def test_playlist_symlink_com_uri_codificada_preserva_audio(self, tmp_path):
        arquivo = _flac_com_tags(
            tmp_path / "Minha Faixa.flac",
            {"TITLE": "Minha Faixa", "ARTIST": "Artista", "RATING": "Explicit"},
        )
        alvo = tmp_path / "fora.m3u8"
        alvo.write_text("#EXTM3U\nfile:///music/Minha%20Faixa.flac\n", encoding="utf-8")
        # URI aponta p/ a faixa pelo caminho absoluto codificado.
        alvo.write_text(
            "#EXTM3U\nfile://" + str(arquivo).replace(" ", "%20") + "\n",
            encoding="utf-8",
        )
        try:
            os.symlink(alvo, tmp_path / "Mix.m3u8")
        except OSError:
            pytest.skip("symlink indisponível")
        settings = QobuzDLSettings(
            default_folder=str(tmp_path), library_root=str(tmp_path)
        )

        stats = asyncio.run(
            retro_tags.retag_directory(str(tmp_path), None, settings, offline=True)
        )

        assert stats["renamed"] == 0
        assert arquivo.exists()
        assert not (tmp_path / "Minha Faixa 🅴.flac").exists()

    def test_cover_flac_nao_leva_capa_do_album(self, tmp_path):
        origem = tmp_path / "Cover.flac"
        origem.write_bytes(b"audio")
        (tmp_path / "cover.jpg").write_bytes(b"capa do album")
        (tmp_path / "Cover.lrc").write_text("[00:01.00]oi\n", encoding="utf-8")

        destino, relacionados, motivo = renomear_so_marcador(str(origem), True)

        assert motivo == ""
        assert destino == str(tmp_path / "Cover 🅴.flac")
        assert (tmp_path / "cover.jpg").exists()
        assert not (tmp_path / "Cover 🅴.jpg").exists()
        assert (tmp_path / "Cover 🅴.lrc").exists()
        assert all("cover.jpg" not in origem_rel for origem_rel, _ in relacionados)

    def test_m3u_inclui_faixa_reconhecida_pelo_titulo_sem_marcador(self, tmp_path):
        from qobuz_dl.auxiliares.utils import make_m3u

        pasta = tmp_path / "Mix"
        pasta.mkdir()
        _flac_com_tags(pasta / "X.flac", {"TITLE": "X", "ARTIST": "Artista"})
        _flac_com_tags(
            pasta / "Y.flac",
            {"TITLE": "Y", "ARTIST": "Artista", "QOBUZTRACKID": "777"},
        )
        remotos = [
            {
                "id": 555,
                "title": "X [E]",
                "performer": {"name": "Artista"},
                "album": {"artist": {"name": "Artista"}},
            },
            {
                "id": 777,
                "title": "Y",
                "performer": {"name": "Artista"},
                "album": {"artist": {"name": "Artista"}},
            },
        ]

        make_m3u(str(pasta), remotos)

        conteudo = (pasta / "Mix.m3u8").read_text(encoding="utf-8")
        assert "X.flac" in conteudo
        assert "Y.flac" in conteudo

    def test_template_hifen_sem_espaco_nao_duplica_marcador(self):
        assert stem_com_marcador("X 🅴-[US1234567890]", True) == ("X-[US1234567890] 🅴")
        assert stem_com_marcador("X [E]-[US1234567890]", True) == ("X-[US1234567890] 🅴")
        assert stem_com_marcador("X🅴Y", True) == "X🅴Y 🅴"

    def test_offline_canoniza_todos_os_titulos(self):
        resultado = retro_tags._dicionario_offline(
            {
                "TITLE": ["Original", "Tradução [E] [E]"],
                "RATING": ["Explicit"],
            },
            QobuzDLSettings(),
        )
        titulos = resultado["TITLE"]
        if isinstance(titulos, str):
            titulos = [titulos]
        assert list(titulos) == ["Original 🅴", "Tradução 🅴"]
        assert resultado["TITLESORT"] == "Original 🅴"
