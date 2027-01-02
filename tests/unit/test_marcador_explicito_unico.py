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
from qobuz_dl.auxiliares.plataforma import ajustar_candidatos_faixa, ajustar_nome_faixa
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
        # Multi-disco padrão (sem versão o "()" some na limpeza do
        # nome) e template salvo antigo sem {explicit}.
        assert downloader.limpar_nome(DEFAULT_MULTIPLE_DISC_TRACK.format(**attr)) == (
            "02.01 - X 🅴"
        )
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


class TestDevin171:
    """Achados do Devin no PR #171 (sobre a árvore do #170)."""

    def test_caixa_duplicada_nao_perde_letra(self, tmp_path):
        maiuscula = tmp_path / "Faixa.flac"
        minuscula = tmp_path / "faixa.flac"
        maiuscula.write_bytes(b"audio")
        minuscula.write_bytes(b"audio")
        if os.path.samefile(maiuscula, minuscula):
            pytest.skip("sistema de arquivos insensível a maiúsculas")
        (tmp_path / "Faixa.lrc").write_text("letra maiúscula", encoding="utf-8")
        (tmp_path / "faixa.lrc").write_text("letra minúscula", encoding="utf-8")

        destino, relacionados, motivo = renomear_so_marcador(str(maiuscula), True)

        assert motivo == ""
        assert destino == str(tmp_path / "Faixa 🅴.flac")
        assert (tmp_path / "Faixa 🅴.lrc").read_text(encoding="utf-8") == (
            "letra maiúscula"
        )
        # A letra da rival fica onde estava, sem sobrescrever.
        assert (tmp_path / "faixa.lrc").read_text(encoding="utf-8") == (
            "letra minúscula"
        )
        assert minuscula.exists()
        assert len(relacionados) == 1

    def test_destinos_equivalentes_recusam_plano_inteiro(self, tmp_path):
        origem = tmp_path / "Faixa.flac"
        origem.write_bytes(b"audio")
        (tmp_path / "Faixa.lrc").write_text("um", encoding="utf-8")
        (tmp_path / "Faixa.LRC").write_text("dois", encoding="utf-8")
        if len([n for n in os.listdir(tmp_path) if n.lower().endswith(".lrc")]) < 2:
            pytest.skip("sistema de arquivos insensível a maiúsculas")

        destino, _rel, motivo = renomear_so_marcador(str(origem), True)

        assert destino is None and "repetido" in motivo
        assert origem.exists()
        assert (tmp_path / "Faixa.lrc").read_text(encoding="utf-8") == "um"
        assert (tmp_path / "Faixa.LRC").read_text(encoding="utf-8") == "dois"

    def test_organize_caixa_duplicada_cada_letra_com_a_sua_faixa(self, tmp_path):
        root = tmp_path / "music"
        album = root / "Artista" / "Album"
        album.mkdir(parents=True)
        base = {
            "ALBUM": "Album",
            "ARTIST": "Artista",
            "ALBUMARTIST": "Artista",
            "TRACKNUMBER": "1",
        }
        _flac_com_tags(
            album / "Faixa.flac",
            {**base, "TITLE": "Faixa", "RATING": "Explicit"},
        )
        _flac_com_tags(
            album / "faixa.flac", {**base, "TITLE": "faixa", "EXPLICIT": "0"}
        )
        if os.path.samefile(album / "Faixa.flac", album / "faixa.flac"):
            pytest.skip("sistema de arquivos insensível a maiúsculas")
        (album / "Faixa.lrc").write_text("letra maiúscula", encoding="utf-8")
        (album / "faixa.lrc").write_text("letra minúscula", encoding="utf-8")

        resultado = organizer.organize_directory(
            str(root),
            folder_format="{album_artist}/{album_title}",
            track_format="{track_title_base} {explicit}",
            multiple_disc_track_format=DEFAULT_MULTIPLE_DISC_TRACK,
            journal_base=str(tmp_path / "config"),
        )

        assert resultado["errors"] == 0
        assert (album / "Faixa 🅴.flac").exists()
        assert (album / "faixa.flac").exists()
        assert (album / "Faixa 🅴.lrc").read_text(encoding="utf-8") == (
            "letra maiúscula"
        )
        assert (album / "faixa.lrc").read_text(encoding="utf-8") == ("letra minúscula")

    def test_organize_troca_nomes_playlist_e_undo_idempotente(self, tmp_path):
        root = tmp_path / "music"
        album = root / "Artista" / "Album"
        album.mkdir(parents=True)
        base = {
            "ALBUM": "Album",
            "ARTIST": "Artista",
            "ALBUMARTIST": "Artista",
            "TRACKNUMBER": "1",
            "TITLE": "X",
        }
        _flac_com_tags(
            album / "X.flac",
            {**base, "RATING": "Explicit", "QOBUZTRACKID": "111"},
        )
        _flac_com_tags(
            album / "X 🅴.flac",
            {**base, "EXPLICIT": "0", "QOBUZTRACKID": "222"},
        )
        playlist = root / "Playlist" / "Mix"
        playlist.mkdir(parents=True)
        m3u = playlist / "Mix.m3u8"
        m3u.write_text(
            "#EXTM3U\n../../Artista/Album/X.flac\n../../Artista/Album/X 🅴.flac\n",
            encoding="utf-8",
        )
        config = tmp_path / "config"

        resultado = organizer.organize_directory(
            str(root),
            folder_format="{album_artist}/{album_title}",
            track_format="{track_title_base} {explicit}",
            multiple_disc_track_format=DEFAULT_MULTIPLE_DISC_TRACK,
            journal_base=str(config),
        )

        assert resultado["errors"] == 0
        # Troca de nomes: cada entrada continua tocando a sua faixa.
        assert FLAC(str(album / "X 🅴.flac"))["QOBUZTRACKID"] == ["111"]
        assert FLAC(str(album / "X.flac"))["QOBUZTRACKID"] == ["222"]
        assert m3u.read_text(encoding="utf-8") == (
            "#EXTM3U\n../../Artista/Album/X 🅴.flac\n../../Artista/Album/X.flac\n"
        )
        # Edição posterior do usuário não é desfeita pelo undo.
        with open(m3u, "a", encoding="utf-8") as handle:
            handle.write("# nota do usuário\n")

        desfeito = organizer.undo_run(str(config))

        assert desfeito["restored"] == 2
        assert FLAC(str(album / "X.flac"))["QOBUZTRACKID"] == ["111"]
        assert FLAC(str(album / "X 🅴.flac"))["QOBUZTRACKID"] == ["222"]
        esperado = (
            "#EXTM3U\n"
            "../../Artista/Album/X.flac\n"
            "../../Artista/Album/X 🅴.flac\n"
            "# nota do usuário\n"
        )
        assert m3u.read_text(encoding="utf-8") == esperado

        # Undo de novo não troca as entradas outra vez.
        organizer.undo_run(str(config))
        assert m3u.read_text(encoding="utf-8") == esperado
        assert FLAC(str(album / "X.flac"))["QOBUZTRACKID"] == ["111"]

    def test_adocao_reaponta_playlist_antiga(self, tmp_path):
        album = tmp_path / "Album"
        playlist = tmp_path / "Playlist" / "Mix"
        album.mkdir()
        playlist.mkdir(parents=True)
        origem = _flac_com_tags(
            album / "01. X.flac", {"TITLE": "X 🅴", "QOBUZTRACKID": "555"}
        )
        m3u = playlist / "Mix.m3u8"
        m3u.write_text("#EXTM3U\n../../Album/01. X.flac\n", encoding="utf-8")
        links = playlist / ".playlist_links.json"
        links.write_text(
            json.dumps({"links": {"555": "../../Album/01. X.flac"}}),
            encoding="utf-8",
        )
        destino = str(album / "01. X 🅴.flac")

        adotado = adotar_existente_variante_marcador(
            [destino], "555", raizes=(str(tmp_path),)
        )

        assert adotado == destino
        assert not origem.exists()
        assert m3u.read_text(encoding="utf-8") == (
            "#EXTM3U\n../../Album/01. X 🅴.flac\n"
        )
        assert json.loads(links.read_text(encoding="utf-8"))["links"]["555"] == (
            "../../Album/01. X 🅴.flac"
        )

    def test_adocao_playlist_nao_migravel_reaproveita_no_lugar(self, tmp_path):
        album = tmp_path / "Album"
        playlist = tmp_path / "Playlist" / "Mix"
        album.mkdir()
        playlist.mkdir(parents=True)
        origem = _flac_com_tags(
            album / "01. X.flac", {"TITLE": "X 🅴", "QOBUZTRACKID": "555"}
        )
        # Alvo fora das pastas conhecidas: só o link simbólico da
        # playlist cita a faixa, e ele não é migrável.
        (tmp_path / "fora").mkdir()
        alvo = tmp_path / "fora" / "fora.m3u8"
        alvo.write_text("#EXTM3U\n../../Album/01. X.flac\n", encoding="utf-8")
        try:
            os.symlink(alvo, playlist / "Mix.m3u8")
        except OSError:
            pytest.skip("symlink indisponível")
        destino = str(album / "01. X 🅴.flac")

        adotado = adotar_existente_variante_marcador(
            [destino], "555", raizes=(str(tmp_path),)
        )

        # Sem migrar a referência, o áudio fica no caminho que a
        # playlist antiga já toca -- reaproveita, não baixa de novo.
        assert adotado == str(origem)
        assert origem.exists()
        assert not os.path.exists(destino)

    def test_adocao_96k_nao_bloqueia_192k_nem_48_bloqueia_96(self, tmp_path):
        from qobuz_dl.tags.qualidade_real import QualidadeReal

        def copia(pasta, bits, taxa):
            pasta.mkdir()
            caminho = pasta / "01. X.flac"
            _flac_minimo(caminho, bits=bits, rate=taxa)
            audio = FLAC(str(caminho))
            audio["TITLE"] = "X 🅴"
            audio["QOBUZTRACKID"] = "555"
            audio.save()
            return caminho, str(pasta / "01. X 🅴.flac")

        # 24/96 local x stream 24/192: upgrade baixa, não adota.
        origem, destino = copia(tmp_path / "a", 24, 96000)
        assert (
            adotar_existente_variante_marcador(
                [destino],
                "555",
                tier_minimo=27,
                qualidade_minima=QualidadeReal(formato="FLAC", bits=24, taxa_hz=192000),
            )
            is None
        )
        assert origem.exists()
        # Stream entrega só 96 (catálogo): adota, sem baixar outra.
        assert (
            adotar_existente_variante_marcador(
                [destino],
                "555",
                tier_minimo=27,
                qualidade_minima=QualidadeReal(formato="FLAC", bits=24, taxa_hz=96000),
            )
            == destino
        )

        # Mesmo tier (7): 24/48 local x stream 24/96 também não adota.
        origem, destino = copia(tmp_path / "b", 24, 48000)
        assert (
            adotar_existente_variante_marcador(
                [destino],
                "555",
                tier_minimo=7,
                qualidade_minima=QualidadeReal(formato="FLAC", bits=24, taxa_hz=96000),
            )
            is None
        )
        assert origem.exists()

        # Cópia superior ao stream (192 x 96): adota, sem rebaixar.
        _origem, destino = copia(tmp_path / "c", 24, 192000)
        assert (
            adotar_existente_variante_marcador(
                [destino],
                "555",
                tier_minimo=7,
                qualidade_minima=QualidadeReal(formato="FLAC", bits=24, taxa_hz=96000),
            )
            == destino
        )

    def test_windows_candidatos_playlist_e_utf16(self):
        def utf16(texto):
            return len(texto.encode("utf-16-le")) // 2

        pasta = "C:\\" + "p" * 180
        candidatos = ajustar_candidatos_faixa(
            pasta,
            [
                "Artista - " + "X" * 100 + " 🅴.flac",
                "Artista - " + "X" * 100 + " (Álbum) 🅴.flac",
                "Artista - " + "X" * 100 + " (Álbum) [123] 🅴.flac",
            ],
            track_id="123",
            sistema="win32",
        )
        assert candidatos
        assert all(utf16(candidato) <= 260 for candidato in candidatos)
        assert all(candidato.endswith(" 🅴.flac") for candidato in candidatos)
        assert all(candidato.count("🅴") == 1 for candidato in candidatos)
        assert all(candidato.count("[123]") == 1 for candidato in candidatos)
        # Sem duplicata produzida pelo corte.
        assert len({c.casefold() for c in candidatos}) == len(candidatos)

        # Fronteira: 260 pontos de código com 🅴 são 261 unidades
        # UTF-16 -- o ajuste não pode devolver o caminho como veio.
        fronteira = ajustar_nome_faixa(
            "C:\\" + "p" * 247,
            "X 🅴.flac",
            track_id="123",
            sistema="win32",
        )
        assert utf16(fronteira) <= 260
        assert fronteira.endswith(" 🅴.flac")

    def test_windows_alternativa_colisao_no_limite(self):
        pasta = "C:\\" + "p" * 180
        candidato = ajustar_candidatos_faixa(
            pasta,
            ["Artista - " + "X" * 100 + " (Álbum) [123] 🅴.flac"],
            track_id="123",
            sistema="win32",
        )[0]
        claimed_outra: list = []
        claimed_esta: list = []
        try:
            reservado, _estado = resolve_output_path([candidato], "999", claimed_outra)
            assert reservado == candidato
            alternativa, estado = resolve_output_path(
                [candidato], "123", claimed_esta, sistema="win32"
            )
            assert estado == "new"
            assert len(alternativa.encode("utf-16-le")) // 2 <= 260
            assert alternativa.endswith(" (2) 🅴.flac")
            assert alternativa.count("🅴") == 1
        finally:
            release_claims(claimed_outra)
            release_claims(claimed_esta)

    def test_template_isrc_sublinhado_e_id_hifen(self, tmp_path):
        assert stem_com_marcador("X 🅴_USABC1234567", True) == ("X_USABC1234567 🅴")
        assert stem_com_marcador("X [E]_USABC1234567", True) == ("X_USABC1234567 🅴")
        assert stem_com_marcador("X 🅴-123", True) == "X-123 🅴"
        # Símbolo colado é conteúdo literal do título, preservado.
        assert stem_com_marcador("X🅴Y", True) == "X🅴Y 🅴"

        for formato, esperado in (
            ("{track_title}_{isrc}", "X_USABC1234567 🅴.flac"),
            ("{track_title}-{track_id}", "X-555 🅴.flac"),
        ):
            root = tmp_path / esperado.split(".")[0].replace(" ", "_")
            album = root / "Artista" / "Album"
            album.mkdir(parents=True)
            _flac_com_tags(
                album / "X.flac",
                {
                    "TITLE": "X",
                    "ALBUM": "Album",
                    "ARTIST": "Artista",
                    "ALBUMARTIST": "Artista",
                    "TRACKNUMBER": "1",
                    "RATING": "Explicit",
                    "ISRC": "USABC1234567",
                    "QOBUZTRACKID": "555",
                },
            )
            resultado = organizer.organize_directory(
                str(root),
                folder_format="{album_artist}/{album_title}",
                track_format=formato,
                multiple_disc_track_format=DEFAULT_MULTIPLE_DISC_TRACK,
                journal_base=str(tmp_path / f"config-{esperado}"),
            )
            assert resultado["errors"] == 0
            assert (album / esperado).exists()
            assert esperado.count("🅴") == 1


class TestMarcadorSempreUltimoToken:
    """Regra do Eduardo: 🅴 sempre último token, independente do
    template/versão/ISRC/ID/qualidade; limpa sem marcador nenhum."""

    @pytest.mark.parametrize(
        ("titulo", "explicito", "esperado"),
        [
            ("X 🅴 (Remix)", True, "X (Remix) 🅴"),
            ("X [E] (Remix)", True, "X (Remix) 🅴"),
            ("X 🅴 (Remix)", False, "X (Remix)"),
            ("X 🅴 (Remix)", None, "X (Remix) 🅴"),
            ("X (Remix) 🅴", True, "X (Remix) 🅴"),
        ],
    )
    def test_titulo_marcador_antes_da_versao_vai_pra_o_fim(
        self, titulo, explicito, esperado
    ):
        assert titulo_com_marcador(titulo, explicito) == esperado

    def test_versao_canonica_sem_duplicar(self):
        assert titulo_versao_canonico("X 🅴 (Remix)", "Remix", True) == ("X (Remix) 🅴")
        assert titulo_versao_canonico("X", "Remix 🅴", True) == "X (Remix) 🅴"
        assert titulo_versao_canonico("X 🅴", "Remix", False) == "X (Remix)"

    def test_evidencia_marcador_antes_da_versao(self):
        assert evidencia_explicita({"TITLE": "X 🅴 (Remix)"}) is True
        assert evidencia_explicita({"TITLESORT": "X [E] (Remix)"}) is True
        # Símbolo colado numa palavra é conteúdo, não evidência.
        assert evidencia_explicita({"TITLE": "X🅴Y"}) is None

    def test_tags_api_versao_e_limpa(self):
        explicita = metadata._get_tags_to_add(
            _album(title="Álbum 🅴 (Deluxe)", version="Deluxe"),
            _item(title="Faixa 🅴", version="Remix", parental_warning=True),
            QobuzDLSettings(),
        )
        assert explicita["TITLE"] == "Faixa (Remix) 🅴"
        assert explicita["TITLESORT"] == explicita["TITLE"]
        assert explicita["ALBUM"] == "Álbum (Deluxe)"
        assert explicita["ALBUMSORT"] == explicita["ALBUM"]

        limpa = metadata._get_tags_to_add(
            _album(),
            _item(title="Faixa 🅴 (Remix)", version="Remix", parental_warning=False),
            QobuzDLSettings(),
        )
        assert limpa["TITLE"] == "Faixa (Remix)"
        assert limpa["TITLESORT"] == "Faixa (Remix)"
        assert "🅴" not in limpa["TITLE"]

    @pytest.mark.parametrize(
        "stem",
        [
            "01. X 🅴 (Remix) [USABC1234567]",
            "Artista - X 🅴 (Álbum) [123]",
            "X 🅴 [FLAC 24/96]",
            "X🅴_USABC1234567",
            "X🅴-123",
            "X 🅴 - Deluxe",
        ],
    )
    def test_stem_marcador_depois_de_todo_sufixo(self, stem):
        resultado = stem_com_marcador(stem, True)
        assert resultado.endswith(" 🅴")
        assert resultado.count("🅴") == 1
        assert stem_com_marcador(stem, False).count("🅴") == 0

    def test_organize_template_customizado_explicit_no_meio(self, tmp_path):
        # {explicit} no meio e ISRC/versão depois: 🅴 continua último.
        for indice, (formato, titulo, esperado) in enumerate(
            (
                (
                    "{track_number}. {track_title} {explicit} [{isrc}]",
                    "X 🅴 (Remix)",
                    "01. X (Remix) [USABC1234567] 🅴.flac",
                ),
                (
                    "{explicit} {track_title_base} ({version}) [{isrc}]",
                    "X 🅴",
                    "X (Remix) [USABC1234567] 🅴.flac",
                ),
                (
                    "{track_title}_{isrc}",
                    "X 🅴 (Remix)",
                    "X (Remix)_USABC1234567 🅴.flac",
                ),
            )
        ):
            root = tmp_path / f"caso{indice}"
            album = root / "Artista" / "Album"
            album.mkdir(parents=True)
            _flac_com_tags(
                album / "X.flac",
                {
                    "TITLE": titulo,
                    "ALBUM": "Album",
                    "ARTIST": "Artista",
                    "ALBUMARTIST": "Artista",
                    "TRACKNUMBER": "1",
                    "VERSION": "Remix",
                    "ISRC": "USABC1234567",
                    "QOBUZTRACKID": "555",
                },
            )
            resultado = organizer.organize_directory(
                str(root),
                folder_format="{album_artist}/{album_title}",
                track_format=formato,
                multiple_disc_track_format=DEFAULT_MULTIPLE_DISC_TRACK,
                journal_base=str(tmp_path / f"config{indice}"),
            )
            assert resultado["errors"] == 0
            assert (album / esperado).exists(), list(album.iterdir())
            assert esperado.count("🅴") == 1

    def test_existente_legado_marcador_no_meio_move_sem_duplicar(self, tmp_path):
        origem = _flac_com_tags(
            tmp_path / "01. X 🅴 (Remix) [USABC1234567].flac",
            {"TITLE": "X 🅴 (Remix)", "QOBUZTRACKID": "555"},
        )
        (tmp_path / "01. X 🅴 (Remix) [USABC1234567].lrc").write_text(
            "[00:01.00]oi\n", encoding="utf-8"
        )
        destino = str(tmp_path / "01. X (Remix) [USABC1234567] 🅴.flac")
        assert adotar_existente_variante_marcador([destino], "555") == destino
        assert not origem.exists()
        assert os.path.isfile(destino)
        assert (tmp_path / "01. X (Remix) [USABC1234567] 🅴.lrc").exists()

    def test_ajustar_nome_move_marcador_pra_o_fim(self):
        destino = ajustar_nome_faixa(
            "/pasta", "Artista - X 🅴 (Álbum) [123].flac", sistema="linux"
        )
        assert destino.endswith("Artista - X (Álbum) [123] 🅴.flac")
        # Sem marcador, nome intacto.
        assert ajustar_nome_faixa("/pasta", "X (Remix).flac", sistema="linux") == (
            os.path.join("/pasta", "X (Remix).flac")
        )

    def test_identidade_ignora_posicao_do_marcador(self):
        assert identidade.chave_texto("X 🅴 (Remix)") == identidade.chave_texto(
            "X (Remix) 🅴"
        )
        assert identidade.separar_titulo("X 🅴 (Remix)")[0] == "X"


class TestDevin171Novos:
    """Achados do Devin na revisão do head integrado do PR #171."""

    def _organizar_explicita(self, root, config):
        return organizer.organize_directory(
            str(root),
            folder_format="{album_artist}/{album_title}",
            track_format="{track_number}. {track_title_base} {explicit}",
            multiple_disc_track_format=DEFAULT_MULTIPLE_DISC_TRACK,
            journal_base=str(config),
        )

    def _album_com_playlist(self, root):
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
        return origem, album, m3u

    def test_windows_colisao_preserva_numero_ou_erro_claro(self):
        pasta = "C:\\" + "p" * 242
        dois = ajustar_nome_faixa(
            pasta, "X - Song (2) 🅴.flac", track_id="123", sistema="win32"
        )
        dez = ajustar_nome_faixa(
            pasta, "X - Song (10) 🅴.flac", track_id="123", sistema="win32"
        )
        assert dois != dez
        assert dois.endswith(" (2) 🅴.flac")
        assert dez.endswith(" (10) 🅴.flac")
        assert len(dez.encode("utf-16-le")) // 2 <= 260

        # Sem orçamento p/ alternativa distinta: erro claro, sem girar.
        candidato = "C:/" + "p" * 248 + "/X - 🅴.flac"
        claimed_outra: list = []
        try:
            resolve_output_path([candidato], "999", claimed_outra)
            with pytest.raises(ValueError, match="nome alternativo distinto"):
                resolve_output_path([candidato], "123", [], sistema="win32")
        finally:
            release_claims(claimed_outra)

    def test_uri_streaming_preservada_ao_mover_playlist_do_album(self, tmp_path):
        root = tmp_path / "music"
        album = root / "Old" / "Album"
        album.mkdir(parents=True)
        _flac_com_tags(
            album / "01. X.flac",
            {
                "TITLE": "X",
                "ALBUM": "Album",
                "ARTIST": "Artista",
                "ALBUMARTIST": "Artista",
                "TRACKNUMBER": "1",
                "RATING": "Explicit",
            },
        )
        m3u = album / "Mix.m3u8"
        m3u.write_text(
            "#EXTM3U\nhttps://example.org/radio\n01. X.flac\nC:\\Musicas\\Y.flac\n",
            encoding="utf-8",
        )
        config = tmp_path / "config"

        resultado = self._organizar_explicita(root, config)

        assert resultado["errors"] == 0
        destino = root / "Artista" / "Album" / "Mix.m3u8"
        assert destino.exists()
        conteudo = destino.read_text(encoding="utf-8")
        assert "https://example.org/radio\n" in conteudo
        assert "01. X 🅴.flac" in conteudo
        assert "C:\\Musicas\\Y.flac" in conteudo

        organizer.undo_run(str(config))

        assert m3u.exists()
        conteudo = m3u.read_text(encoding="utf-8")
        assert "https://example.org/radio\n" in conteudo
        assert "01. X.flac" in conteudo
        assert "🅴" not in conteudo

    def test_undo_referencia_falha_fica_parcial_e_repete(self, tmp_path, monkeypatch):
        root = tmp_path / "music"
        origem, album, m3u = self._album_com_playlist(root)
        config = tmp_path / "config"
        self._organizar_explicita(root, config)
        assert (album / "08. Erro Favorito 🅴.flac").exists()
        assert "🅴" in m3u.read_text(encoding="utf-8")

        real = organizer.aplicar_plano_referencias
        monkeypatch.setattr(
            organizer,
            "aplicar_plano_referencias",
            lambda plano, **kwargs: "playlist sem permissão de escrita",
        )
        desfeito = organizer.undo_run(str(config))

        assert desfeito["restored"] >= 1
        assert desfeito["referencias_erro"] == 1
        assert origem.exists()
        assert "🅴" in m3u.read_text(encoding="utf-8")
        assert organizer.list_runs(str(config))[0]["status"] == "undo_parcial"

        monkeypatch.setattr(organizer, "aplicar_plano_referencias", real)
        repetido = organizer.undo_run(str(config))

        assert repetido.get("referencias_erro", 0) == 0
        assert "🅴" not in m3u.read_text(encoding="utf-8")
        assert "08. Erro Favorito.flac" in m3u.read_text(encoding="utf-8")
        assert organizer.list_runs(str(config))[0]["status"] == "desfeita"

    def test_interrupcao_no_lote_de_referencias_reconcilia(self, tmp_path, monkeypatch):
        root = tmp_path / "music"
        origem, album, m3u = self._album_com_playlist(root)
        outra_pasta = root / "Playlist" / "Outra"
        outra_pasta.mkdir(parents=True)
        outra = outra_pasta / "Outra.m3u8"
        outra.write_text(
            "#EXTM3U\n../../Artista/Meu álbum/08. Erro Favorito.flac\n",
            encoding="utf-8",
        )
        original_m3u = m3u.read_text(encoding="utf-8")
        original_outra = outra.read_text(encoding="utf-8")
        real = organizer.aplicar_plano_referencias

        def interrompe(plano, **kwargs):
            # Grava só a primeira playlist e interrompe antes de
            # registrar o lote (hash do diário reconcilia).
            real(plano[:1])
            raise KeyboardInterrupt

        monkeypatch.setattr(organizer, "aplicar_plano_referencias", interrompe)
        with pytest.raises(KeyboardInterrupt):
            self._organizar_explicita(root, tmp_path / "config")

        assert origem.exists()
        assert not (album / "08. Erro Favorito 🅴.flac").exists()
        assert m3u.read_text(encoding="utf-8") == original_m3u
        assert outra.read_text(encoding="utf-8") == original_outra

    def test_uri_file_windows_e_streaming(self):
        from qobuz_dl.playlists.playlist_links import _caminho_da_linha_m3u

        for linha in (
            "file://D:\\Musicas\\Minha%20Faixa.flac",
            "file:///D:/Musicas/Minha%20Faixa.flac",
        ):
            resolvido = _caminho_da_linha_m3u(linha, "/tmp")
            assert resolvido is not None
            assert resolvido.endswith("Minha Faixa.flac")
            assert "D:" in resolvido
        assert _caminho_da_linha_m3u("https://example.org/radio", "/tmp") is None

    def test_undo_playlist_ja_restaurada_nao_troca_de_novo(self, tmp_path):
        # Lote falhou, rollback restaurou a playlist, processo parou
        # antes de registrar: diário diz aplicada, conteúdo é o de
        # antes (hash). Undo não pode aplicar o inverso de novo.
        root = tmp_path / "music"
        album = root / "Artista" / "Album"
        album.mkdir(parents=True)
        base = {
            "ALBUM": "Album",
            "ARTIST": "Artista",
            "ALBUMARTIST": "Artista",
            "TRACKNUMBER": "1",
            "TITLE": "X",
        }
        _flac_com_tags(
            album / "X.flac", {**base, "RATING": "Explicit", "QOBUZTRACKID": "111"}
        )
        _flac_com_tags(
            album / "X \U0001f174.flac",
            {**base, "EXPLICIT": "0", "QOBUZTRACKID": "222"},
        )
        playlist = root / "Playlist" / "Mix"
        playlist.mkdir(parents=True)
        m3u = playlist / "Mix.m3u8"
        original = (
            "#EXTM3U\n../../Artista/Album/X.flac\n"
            "../../Artista/Album/X \U0001f174.flac\n"
        )
        m3u.write_text(original, encoding="utf-8")
        config = tmp_path / "config"
        organizer.organize_directory(
            str(root),
            folder_format="{album_artist}/{album_title}",
            track_format="{track_title_base} {explicit}",
            multiple_disc_track_format=DEFAULT_MULTIPLE_DISC_TRACK,
            journal_base=str(config),
        )
        assert m3u.read_text(encoding="utf-8") != original
        # Simula a janela: conteúdo restaurado, registro antigo.
        m3u.write_text(original, encoding="utf-8")
        runs = config / organizer.JOURNAL_DIRNAME
        run_dir = next(runs.iterdir())
        with open(run_dir / "state.jsonl", "a", encoding="utf-8") as handle:
            handle.write(
                json.dumps(
                    {
                        "referencias_aplicadas": False,
                        "referencias_aplicadas_arquivos": [str(m3u)],
                    }
                )
                + "\n"
            )

        desfeito = organizer.undo_run(str(config))

        assert desfeito["restored"] == 2
        assert m3u.read_text(encoding="utf-8") == original
        assert FLAC(str(album / "X.flac"))["QOBUZTRACKID"] == ["111"]
        assert FLAC(str(album / "X \U0001f174.flac"))["QOBUZTRACKID"] == ["222"]

    @pytest.mark.skipif(os.name == "nt", reason="dois-pontos inválido no Windows")
    def test_playlist_nome_local_com_dois_pontos_reaponta(self, tmp_path):
        root = tmp_path / "music"
        album = root / "Artista" / "Album"
        album.mkdir(parents=True)
        base = {
            "ALBUM": "Album",
            "ARTIST": "Artista",
            "ALBUMARTIST": "Artista",
            "RATING": "Explicit",
        }
        _flac_com_tags(
            album / "Intro: Live.flac",
            {**base, "TITLE": "Intro Live", "TRACKNUMBER": "1"},
        )
        _flac_com_tags(album / "A:B.flac", {**base, "TITLE": "AB", "TRACKNUMBER": "2"})
        m3u = album / "Mix.m3u8"
        m3u.write_text(
            "#EXTM3U\nIntro: Live.flac\nA:B.flac\n"
            "https://example.org/radio\nspotify:track:abc\n",
            encoding="utf-8",
        )

        resultado = self._organizar_explicita(root, tmp_path / "config")

        assert resultado["errors"] == 0
        conteudo = m3u.read_text(encoding="utf-8")
        assert "01. Intro Live \U0001f174.flac" in conteudo
        assert "02. AB \U0001f174.flac" in conteudo
        assert "https://example.org/radio" in conteudo
        assert "spotify:track:abc" in conteudo
        assert "Intro: Live.flac" not in conteudo
        assert "A:B.flac" not in conteudo

    def test_organize_album_title_base_nao_move_pasta(self, tmp_path):
        root = tmp_path / "music"
        album = root / "Artista" / "Meu álbum \U0001f174 (Deluxe)"
        album.mkdir(parents=True)
        _flac_com_tags(
            album / "01. X.flac",
            {
                "TITLE": "X",
                "ALBUM": "Meu álbum \U0001f174 (Deluxe)",
                "ALBUM_VERSION": "Deluxe \U0001f174",
                "ARTIST": "Artista",
                "ALBUMARTIST": "Artista",
                "TRACKNUMBER": "1",
                "RATING": "Explicit",
            },
        )
        attrs = organizer.metadata_for_file(str(album / "01. X.flac"))
        assert attrs["album_title_base"] == "Meu álbum \U0001f174 (Deluxe)"
        assert attrs["album_version"] == "Deluxe \U0001f174"

        resultado = organizer.organize_directory(
            str(root),
            folder_format="{album_artist}/{album_title_base}",
            track_format="{track_number}. {track_title_base} {explicit}",
            multiple_disc_track_format=DEFAULT_MULTIPLE_DISC_TRACK,
            journal_base=str(tmp_path / "config"),
        )

        assert resultado["errors"] == 0
        assert (album / "01. X \U0001f174.flac").exists()
        assert not (root / "Artista" / "Meu álbum (Deluxe)").exists()

    def test_booklet_anexa_letras_no_nome_canonico(self, tmp_path, monkeypatch):
        from ultra_core.auxiliares import tracklist

        from qobuz_dl import downloader
        from qobuz_dl.downloader import Download

        procurados = []

        def anexar(_dirn, titulo, **_kwargs):
            procurados.append(titulo)
            return titulo == "Álbum \U0001f174"

        monkeypatch.setattr(tracklist, "anexar_letras", anexar)
        monkeypatch.setattr(
            downloader, "abort_event", type("E", (), {"is_set": lambda self: False})()
        )
        Download.__new__(Download)._append_lyrics_to_booklet(
            str(tmp_path), "Álbum [E]", True
        )
        assert procurados == ["Álbum \U0001f174"]

        # Limpo com [E] legado: booklet sem marcador; legado cru é
        # só reserva quando o canônico não existe.
        procurados.clear()
        monkeypatch.setattr(
            tracklist,
            "anexar_letras",
            lambda _d, titulo, **_k: procurados.append(titulo) or titulo == "Álbum [E]",
        )
        Download.__new__(Download)._append_lyrics_to_booklet(
            str(tmp_path), "Álbum [E]", False
        )
        assert procurados == ["Álbum", "Álbum [E]"]

    def test_busca_e_tracklist_nunca_saem_com_e_legado(self, tmp_path):
        from types import SimpleNamespace
        from unittest.mock import patch

        from qobuz_dl import core, downloader
        from qobuz_dl.downloader import Download

        explicito = core.QobuzDL._extract_rich_metadata(
            None,
            {
                "title": "X [E]",
                "version": "Remix [E]",
                "parental_warning": True,
                "artist": {"name": "Artista"},
            },
            "track",
            {},
        )
        assert explicito["title"] == "X (Remix) 🅴"
        limpo = core.QobuzDL._extract_rich_metadata(
            None,
            {
                "title": "X [E]",
                "parental_warning": False,
                "artist": {"name": "Artista"},
            },
            "track",
            {},
        )
        assert limpo["title"] == "X"

        meta = {
            "artist": {"name": "Artista"},
            "parental_warning": True,
            "tracks": {
                "items": [
                    {
                        "track_number": 1,
                        "title": "Faixa [E] (Remix)",
                        "duration": 60,
                        "parental_warning": True,
                    },
                    {
                        "track_number": 2,
                        "title": "Limpa [E]",
                        "duration": 60,
                        "parental_warning": False,
                    },
                ]
            },
        }
        with patch.object(
            downloader,
            "sanitize_filename",
            lambda nome, **k: str(nome).replace("/", "_"),
        ):
            Download._generate_tracklist(
                SimpleNamespace(no_credits=False),
                meta,
                str(tmp_path),
                "Álbum [E]",
                "FLAC",
                24,
                96,
            )
        booklet = tmp_path / "Álbum 🅴 - Tracklist.txt"
        texto = booklet.read_text(encoding="utf-8")
        assert "ÁLBUM : Álbum 🅴" in texto
        assert "[01] Faixa (Remix) 🅴" in texto
        assert "[02] Limpa" in texto
        assert "[E]" not in texto

    def test_undo_troca_pastas_playlists_mesmo_nome(self, tmp_path):
        root = tmp_path / "music"
        # Álbum A mora na pasta B e vice-versa: organize troca as
        # pastas e os nomes (explícita ganha 🅴, limpa perde).
        pasta_b = root / "Artista" / "B"
        pasta_a = root / "Artista" / "A"
        pasta_b.mkdir(parents=True)
        pasta_a.mkdir(parents=True)
        base = {"ARTIST": "Artista", "ALBUMARTIST": "Artista", "TRACKNUMBER": "1"}
        _flac_com_tags(
            pasta_b / "01. Intro.flac",
            {**base, "TITLE": "Intro", "ALBUM": "A", "RATING": "Explicit"},
        )
        _flac_com_tags(
            pasta_a / "01. Intro 🅴.flac",
            {**base, "TITLE": "Intro", "ALBUM": "B", "EXPLICIT": "0"},
        )
        (pasta_b / "Mix.m3u8").write_text("#EXTM3U\n01. Intro.flac\n", encoding="utf-8")
        (pasta_a / "Mix.m3u8").write_text(
            "#EXTM3U\n01. Intro 🅴.flac\n", encoding="utf-8"
        )
        config = tmp_path / "config"

        resultado = self._organizar_explicita(root, config)

        assert resultado["errors"] == 0
        assert (pasta_a / "01. Intro 🅴.flac").exists()
        assert (pasta_b / "01. Intro.flac").exists()
        assert "01. Intro 🅴.flac" in (pasta_a / "Mix.m3u8").read_text(encoding="utf-8")
        assert "01. Intro.flac" in (pasta_b / "Mix.m3u8").read_text(encoding="utf-8")

        organizer.undo_run(str(config))

        assert (pasta_b / "01. Intro.flac").exists()
        assert (pasta_a / "01. Intro 🅴.flac").exists()
        assert (pasta_b / "Mix.m3u8").read_text(encoding="utf-8") == (
            "#EXTM3U\n01. Intro.flac\n"
        )
        assert (pasta_a / "Mix.m3u8").read_text(encoding="utf-8") == (
            "#EXTM3U\n01. Intro 🅴.flac\n"
        )

    def test_uri_streaming_com_espaco_preservada_ao_mover_playlist(self, tmp_path):
        root = tmp_path / "music"
        album = root / "Old" / "Album"
        album.mkdir(parents=True)
        _flac_com_tags(
            album / "01. X.flac",
            {
                "TITLE": "X",
                "ALBUM": "Album",
                "ARTIST": "Artista",
                "ALBUMARTIST": "Artista",
                "TRACKNUMBER": "1",
                "RATING": "Explicit",
            },
        )
        m3u = album / "Mix.m3u8"
        m3u.write_text(
            "#EXTM3U\nhttps://radio.example/Live Show.mp3\n01. X.flac\n",
            encoding="utf-8",
        )

        resultado = self._organizar_explicita(root, tmp_path / "config")

        assert resultado["errors"] == 0
        conteudo = (root / "Artista" / "Album" / "Mix.m3u8").read_text(encoding="utf-8")
        assert "https://radio.example/Live Show.mp3\n" in conteudo
        assert "https:/radio" not in conteudo.replace("https://", "")

    @pytest.mark.skipif(os.name == "nt", reason="dois-pontos inválido no Windows")
    def test_playlist_movida_arquivo_local_data_live_recalcula(self, tmp_path):
        root = tmp_path / "music"
        album = root / "Old" / "Album"
        album.mkdir(parents=True)
        _flac_com_tags(
            album / "01. X.flac",
            {
                "TITLE": "X",
                "ALBUM": "Album",
                "ARTIST": "Artista",
                "ALBUMARTIST": "Artista",
                "TRACKNUMBER": "1",
                "RATING": "Explicit",
            },
        )
        (album / "Data: Live.wav").write_bytes(b"wav")
        m3u = album / "Mix.m3u8"
        m3u.write_text(
            "#EXTM3U\nhttps://radio.example/Live Show.mp3\n"
            "Data: Live.wav\n01. X.flac\n",
            encoding="utf-8",
        )

        resultado = self._organizar_explicita(root, tmp_path / "config")

        assert resultado["errors"] == 0
        conteudo = (root / "Artista" / "Album" / "Mix.m3u8").read_text(encoding="utf-8")
        assert "https://radio.example/Live Show.mp3\n" in conteudo
        assert "../../Old/Album/Data: Live.wav" in conteudo
        assert "01. X \U0001f174.flac" in conteudo
        assert (album / "Data: Live.wav").exists()

    def test_undo_playlist_bloqueada_nao_corrompe_copia_na_origem(self, tmp_path):
        root = tmp_path / "music"
        album = root / "Old" / "Album"
        album.mkdir(parents=True)
        _flac_com_tags(
            album / "01. X.flac",
            {
                "TITLE": "X",
                "ALBUM": "Album",
                "ARTIST": "Artista",
                "ALBUMARTIST": "Artista",
                "TRACKNUMBER": "1",
                "RATING": "Explicit",
            },
        )
        m3u = album / "Mix.m3u8"
        original = "#EXTM3U\n01. X.flac\n"
        m3u.write_text(original, encoding="utf-8")
        config = tmp_path / "config"
        self._organizar_explicita(root, config)
        destino_m3u = root / "Artista" / "Album" / "Mix.m3u8"
        assert "01. X \U0001f174.flac" in destino_m3u.read_text(encoding="utf-8")
        # Usuário repõe cópia original na origem antes do undo.
        album.mkdir(parents=True, exist_ok=True)
        m3u.write_text(original, encoding="utf-8")

        desfeito = organizer.undo_run(str(config))

        assert (album / "01. X.flac").exists()
        assert m3u.read_text(encoding="utf-8") == original
        assert destino_m3u.exists()
        assert desfeito.get("referencias_erro") == 1
        assert organizer.list_runs(str(config))[0]["status"] == "undo_parcial"

        # Removido o conflito, o próximo undo conclui a playlist.
        m3u.unlink()
        repetido = organizer.undo_run(str(config))

        assert repetido.get("referencias_erro", 0) == 0
        assert m3u.read_text(encoding="utf-8") == original
        assert not destino_m3u.exists()
        assert organizer.list_runs(str(config))[0]["status"] == "desfeita"

    def test_undo_retry_nao_reverte_playlist_ja_restaurada(self, tmp_path):
        root = tmp_path / "music"
        album = root / "Old" / "Album"
        album.mkdir(parents=True)
        _flac_com_tags(
            album / "01. X.flac",
            {
                "TITLE": "X",
                "ALBUM": "Album",
                "ARTIST": "Artista",
                "ALBUMARTIST": "Artista",
                "TRACKNUMBER": "1",
                "RATING": "Explicit",
            },
        )
        mix = album / "Mix.m3u8"
        mix.write_text("#EXTM3U\n01. X.flac\n", encoding="utf-8")
        favoritas = album / "Favoritas.m3u8"
        favoritas.write_text("#EXTM3U\n./01. X.flac\n", encoding="utf-8")
        config = tmp_path / "config"
        self._organizar_explicita(root, config)
        destino = root / "Artista" / "Album"
        assert (destino / "Mix.m3u8").exists()
        assert (destino / "Favoritas.m3u8").exists()
        # Cópia na origem bloqueia só a Mix no primeiro undo.
        album.mkdir(parents=True, exist_ok=True)
        mix.write_text("#EXTM3U\n01. X.flac\n", encoding="utf-8")

        desfeito = organizer.undo_run(str(config))

        assert desfeito.get("referencias_erro") == 1
        assert favoritas.read_text(encoding="utf-8") == "#EXTM3U\n01. X.flac\n"
        assert mix.read_text(encoding="utf-8") == "#EXTM3U\n01. X.flac\n"

        mix.unlink()
        repetido = organizer.undo_run(str(config))

        assert repetido.get("referencias_erro", 0) == 0
        # Favoritas já revertida não é recalculada da pasta errada.
        assert favoritas.read_text(encoding="utf-8") == "#EXTM3U\n01. X.flac\n"
        assert mix.read_text(encoding="utf-8") == "#EXTM3U\n01. X.flac\n"
        assert organizer.list_runs(str(config))[0]["status"] == "desfeita"

    def test_undo_parcial_faixa_bloqueada_repete_referencia(self, tmp_path):
        root = tmp_path / "music"
        album = root / "Artista" / "Album"
        album.mkdir(parents=True)
        base = {
            "ALBUM": "Album",
            "ARTIST": "Artista",
            "ALBUMARTIST": "Artista",
            "RATING": "Explicit",
        }
        _flac_com_tags(album / "01. X.flac", {**base, "TITLE": "X", "TRACKNUMBER": "1"})
        _flac_com_tags(album / "02. Y.flac", {**base, "TITLE": "Y", "TRACKNUMBER": "2"})
        m3u = album / "Mix.m3u8"
        original = "#EXTM3U\n01. X.flac\n02. Y.flac\n"
        m3u.write_text(original, encoding="utf-8")
        config = tmp_path / "config"
        self._organizar_explicita(root, config)
        assert (album / "01. X 🅴.flac").exists()
        assert (album / "02. Y 🅴.flac").exists()

        # Cópia ocupa a origem de Y: primeiro undo restaura X e
        # corrige só a referência dela; Y fica pendente.
        (album / "02. Y.flac").write_bytes(b"copia")
        primeiro = organizer.undo_run(str(config))
        assert primeiro["restored"] >= 1
        assert (album / "01. X.flac").exists()
        assert (album / "02. Y 🅴.flac").exists()
        conteudo = m3u.read_text(encoding="utf-8")
        assert "01. X.flac" in conteudo
        assert "02. Y 🅴.flac" in conteudo

        (album / "02. Y.flac").unlink()
        organizer.undo_run(str(config))

        assert (album / "02. Y.flac").exists()
        assert not (album / "02. Y 🅴.flac").exists()
        assert m3u.read_text(encoding="utf-8") == original

    def test_undo_parcial_playlist_movida_nomes_coincidentes(self, tmp_path):
        root = tmp_path / "music"
        album = root / "Album"
        album.mkdir(parents=True)
        base = {
            "ALBUM": "Album",
            "ARTIST": "Artista",
            "ALBUMARTIST": "Artista",
            "TITLE": "X",
            "TRACKNUMBER": "1",
        }
        _flac_com_tags(album / "01. X.flac", {**base, "RATING": "Explicit"})
        _flac_com_tags(album / "02. Y.flac", {**base, "EXPLICIT": "0"})
        m3u = album / "Mix.m3u8"
        original = "#EXTM3U\n01. X.flac\n02. Y.flac\n"
        m3u.write_text(original, encoding="utf-8")
        config = tmp_path / "config"
        self._organizar_explicita(root, config)
        destino = root / "Artista" / "Album"
        assert (destino / "01. X 🅴.flac").exists()
        assert (destino / "01. X.flac").exists()

        album.mkdir(parents=True, exist_ok=True)
        (album / "02. Y.flac").write_bytes(b"copia")
        organizer.undo_run(str(config))
        assert (album / "01. X.flac").exists()
        assert m3u.exists()

        (album / "02. Y.flac").unlink()
        organizer.undo_run(str(config))

        assert (album / "02. Y.flac").exists()
        assert m3u.read_text(encoding="utf-8") == original

    def test_undo_parcial_troca_com_faixa_e_playlist_bloqueadas(self, tmp_path):
        root = tmp_path / "music"
        album = root / "Artista" / "Album"
        album.mkdir(parents=True)
        base = {"ALBUM": "Album", "ARTIST": "Artista", "ALBUMARTIST": "Artista"}
        _flac_com_tags(
            album / "X.flac",
            {**base, "TITLE": "X", "TRACKNUMBER": "1", "RATING": "Explicit"},
        )
        _flac_com_tags(
            album / "X 🅴.flac",
            {**base, "TITLE": "X", "TRACKNUMBER": "1", "EXPLICIT": "0"},
        )
        _flac_com_tags(
            album / "02. Y.flac",
            {**base, "TITLE": "Y", "TRACKNUMBER": "2", "RATING": "Explicit"},
        )
        favoritas = album / "Favoritas.m3u8"
        original_fav = "#EXTM3U\nX.flac\nX 🅴.flac\n"
        favoritas.write_text(original_fav, encoding="utf-8")
        outro = root / "Old" / "Outro"
        outro.mkdir(parents=True)
        _flac_com_tags(
            outro / "01. Z.flac",
            {
                "ALBUM": "Outro",
                "ARTIST": "Artista",
                "ALBUMARTIST": "Artista",
                "TITLE": "Z",
                "TRACKNUMBER": "1",
                "RATING": "Explicit",
            },
        )
        mix = outro / "Mix.m3u8"
        mix.write_text("#EXTM3U\n01. Z.flac\n", encoding="utf-8")
        config = tmp_path / "config"
        self._organizar_explicita(root, config)

        (album / "02. Y.flac").write_bytes(b"copia")
        outro.mkdir(parents=True, exist_ok=True)
        mix.write_text("#EXTM3U\n01. Z.flac\n", encoding="utf-8")
        organizer.undo_run(str(config))
        assert favoritas.read_text(encoding="utf-8") == original_fav

        (album / "02. Y.flac").unlink()
        mix.unlink()
        organizer.undo_run(str(config))

        assert (album / "02. Y.flac").exists()
        assert favoritas.read_text(encoding="utf-8") == original_fav
        assert mix.read_text(encoding="utf-8") == "#EXTM3U\n01. Z.flac\n"

    def test_undo_sem_conflito_nao_materializa_pares(self, tmp_path):
        root = tmp_path / "music"
        _origem, _album, _m3u = self._album_com_playlist(root)
        config = tmp_path / "config"
        self._organizar_explicita(root, config)
        organizer.undo_run(str(config))

        runs = config / organizer.JOURNAL_DIRNAME
        run_dir = next(runs.iterdir())
        estado = (run_dir / "state.jsonl").read_text(encoding="utf-8")
        assert '"referencias_revertidas_pares": [[' not in estado

    def test_undo_parcial_troca_uri_file_codificada_outra_bloqueada(self, tmp_path):
        import urllib.parse

        root = tmp_path / "music"
        album = root / "Artista" / "Album"
        album.mkdir(parents=True)
        base = {"ALBUM": "Album", "ARTIST": "Artista", "ALBUMARTIST": "Artista"}
        _flac_com_tags(
            album / "X.flac",
            {**base, "TITLE": "X", "TRACKNUMBER": "1", "RATING": "Explicit"},
        )
        _flac_com_tags(
            album / "X 🅴.flac",
            {**base, "TITLE": "X", "TRACKNUMBER": "1", "EXPLICIT": "0"},
        )
        favoritas = album / "Favoritas.m3u8"
        uri = lambda nome: "file://" + urllib.parse.quote(str(album / nome))
        favoritas.write_text(
            f"#EXTM3U\n{uri('X.flac')}\n{uri('X 🅴.flac')}\n", encoding="utf-8"
        )
        outro = root / "Old" / "Outro"
        outro.mkdir(parents=True)
        _flac_com_tags(
            outro / "01. Z.flac",
            {
                "ALBUM": "Outro",
                "ARTIST": "Artista",
                "ALBUMARTIST": "Artista",
                "TITLE": "Z",
                "TRACKNUMBER": "1",
                "RATING": "Explicit",
            },
        )
        mix = outro / "Mix.m3u8"
        mix.write_text("#EXTM3U\n01. Z.flac\n", encoding="utf-8")
        config = tmp_path / "config"
        self._organizar_explicita(root, config)

        outro.mkdir(parents=True, exist_ok=True)
        mix.write_text("#EXTM3U\n01. Z.flac\n", encoding="utf-8")
        organizer.undo_run(str(config))
        primeira = favoritas.read_text(encoding="utf-8")
        assert "X.flac" in primeira
        assert "%F0%9F%85%B4" in primeira or "🅴" in primeira

        mix.unlink()
        organizer.undo_run(str(config))

        conteudo = favoritas.read_text(encoding="utf-8")
        linhas = [linha for linha in conteudo.splitlines() if linha.strip("#EXTM3U")]
        assert len(linhas) == 2
        assert linhas[0] != linhas[1]
        assert mix.read_text(encoding="utf-8") == "#EXTM3U\n01. Z.flac\n"

    def test_undo_parcial_playlist_base_origem_homonima(self, tmp_path):
        root = tmp_path / "music"
        for album_nome in ("A", "B"):
            pasta = root / album_nome
            pasta.mkdir(parents=True)
            _flac_com_tags(
                pasta / "01. Intro.flac",
                {
                    "ALBUM": album_nome,
                    "ARTIST": "Artista",
                    "ALBUMARTIST": "Artista",
                    "TITLE": "Intro",
                    "TRACKNUMBER": "1",
                    "RATING": "Explicit",
                },
            )
            (pasta / "Mix.m3u8").write_text(
                "#EXTM3U\n01. Intro.flac\n", encoding="utf-8"
            )
        config = tmp_path / "config"
        self._organizar_explicita(root, config)
        assert (root / "Artista" / "A" / "01. Intro 🅴.flac").exists()

        (root / "A").mkdir(parents=True, exist_ok=True)
        (root / "A" / "01. Intro.flac").write_bytes(b"copia")
        organizer.undo_run(str(config))
        mix_a = root / "A" / "Mix.m3u8"
        assert mix_a.exists()
        assert "../Artista/A/01. Intro 🅴.flac" in mix_a.read_text(
            encoding="utf-8"
        ).replace("\\", "/")

        (root / "A" / "01. Intro.flac").unlink()
        organizer.undo_run(str(config))

        assert (root / "A" / "01. Intro.flac").exists()
        assert mix_a.read_text(encoding="utf-8") == "#EXTM3U\n01. Intro.flac\n"
