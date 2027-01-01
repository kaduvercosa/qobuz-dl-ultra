"""Marcador 🅴 único: arquivo/TITLE/advisory/playlist/multi/organize/
dedup/retroativo/existente.

Explícita leva exatamente um 🅴 no fim do TITLE/TITLESORT e do nome
do arquivo; limpa não mantém 🅴/[E] final vindo da API. Organize é
idempotente, tags online renomeia só o marcador, offline reconcilia
do arquivo sem inventar nem rebaixar e existente sem marcador com
prova forte de ID/ISRC não baixa duplicado.
"""

import asyncio
import os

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
from qobuz_dl.biblioteca import identidade
from qobuz_dl.biblioteca import library_organizer as organizer
from qobuz_dl.configuracao.constants import DEFAULT_MULTIPLE_DISC_TRACK
from qobuz_dl.downloads.track_identity import adotar_existente_variante_marcador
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

    def test_stem_playlist_com_marcador_no_meio_nao_soma(self):
        assert stem_com_marcador("Artista - X 🅴 (Álbum)", True) == (
            "Artista - X 🅴 (Álbum)"
        )
        assert stem_com_marcador("01. X", True) == "01. X 🅴"
        assert stem_com_marcador("01. X 🅴 🅴", True) == "01. X 🅴"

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


class TestDedup:
    def test_titulo_base_ignora_marcador(self):
        assert identidade.separar_titulo("X 🅴")[0] == "X"
        assert identidade.separar_titulo("X [E]")[0] == "X"
        assert identidade.chave_texto("X [E]") == identidade.chave_texto("X 🅴")
