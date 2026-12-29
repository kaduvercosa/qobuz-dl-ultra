"""TITLESORT/ALBUMSORT exatos: cópia do TITLE/ALBUM que fica no arquivo.

Motivo: player que trata "Die" como artigo alemão ordenava
"Die On This Hill" na letra O quando o código de ordenação saía
gerado/tirando artigo. Sem código próprio -- TITLESORT é o TITLE
final (versão e 🅴 inclusos) e ALBUMSORT é o ALBUM final, no
download (sequencial/paralelo/fila/retry/delegado/Atalho usam o
mesmo ``tag_flac``/``tag_mp3``), no ``--tag-only``, no ``tags``
retroativo de catálogo e no local/offline. Código antigo errado,
duplicado ou só em representação velha (TXXX/freeform) é
corrigido/migrado; idempotente; vazio nunca apaga; toggle de
título remove o sort junto; ARTISTSORT/ALBUMARTISTSORT como hoje.
"""

import asyncio
import hashlib
import json
import os
import shutil
import subprocess

import mutagen.id3 as id3
import pytest
from mutagen.flac import FLAC

from qobuz_dl import metadata, retro_tags, tags_journal
from qobuz_dl.settings import QobuzDLSettings
from qobuz_dl.tags import tags_progress
from qobuz_dl.tags.sessao_arquivo import SessaoArquivo

from .test_metadata_tagging import _album, _flac_minimo, _item, _mp3_minimo

pytestmark = pytest.mark.unit

TITULO = "Die On This Hill"
ALBUM = "Die Album"


def _item_die(**overrides):
    base = {
        "title": TITULO,
        "performer": {"name": "The Beatles"},
        "performers": "The Beatles, MainArtist",
    }
    base.update(overrides)
    return _item(**base)


def _album_die(**overrides):
    base = {"title": ALBUM, "artist": {"name": "The Beatles"}}
    base.update(overrides)
    return _album(**base)


def _txxx_sort(caminho):
    audio = id3.ID3(caminho)
    return [
        frame.desc
        for frame in audio.getall("TXXX")
        if frame.desc.upper().endswith("SORT")
    ]


class TestMontagem:
    def test_sort_exato_com_versao_e_explicito(self):
        tags = metadata._get_tags_to_add(
            _album_die(version="Deluxe"),
            _item_die(version="Ao Vivo", parental_warning=True),
            QobuzDLSettings(),
        )
        assert tags["TITLE"] == f"{TITULO} (Ao Vivo) 🅴"
        assert tags["TITLESORT"] == tags["TITLE"]
        assert tags["ALBUM"] == f"{ALBUM} (Deluxe)"
        assert tags["ALBUMSORT"] == tags["ALBUM"]
        # Artista segue com nome de ordenação próprio, como hoje.
        assert tags["ARTISTSORT"] == "Beatles, The"
        assert tags["ALBUMARTISTSORT"] == "Beatles, The"

    def test_toggle_de_titulo_nao_monta_sort(self):
        tags = metadata._get_tags_to_add(
            _album_die(),
            _item_die(),
            QobuzDLSettings(no_track_title_tag=True, no_album_title_tag=True),
        )
        assert "TITLE" not in tags and "TITLESORT" not in tags
        assert "ALBUM" not in tags and "ALBUMSORT" not in tags

    def test_catalogo_vazio_nao_monta_sort(self):
        tags = metadata._get_tags_to_add(
            _album_die(title=""), _item_die(title=""), QobuzDLSettings()
        )
        assert "TITLESORT" not in tags and "ALBUMSORT" not in tags


class TestDownload:
    def test_flac_corrige_sort_errado_e_duplicado(self, tmp_path):
        origem = _flac_minimo(tmp_path / "a.flac")
        audio = FLAC(origem)
        audio["TITLESORT"] = ["On This Hill, Die", "Outro Código"]
        audio["ALBUMSORT"] = ["Album, Die"]
        audio.save()

        metadata.tag_flac(
            origem,
            str(tmp_path),
            origem,
            _item_die(),
            _album_die(),
            istrack=False,
            settings=QobuzDLSettings(),
        )

        audio = FLAC(origem)
        assert audio["TITLE"] == [TITULO]
        assert audio["TITLESORT"] == [TITULO]
        assert audio["ALBUMSORT"] == [ALBUM]
        assert audio["ARTISTSORT"] == ["Beatles, The"]

    def test_mp3_tsot_tsoa_e_legado_txxx_sai(self, tmp_path):
        origem = _mp3_minimo(tmp_path / "a.mp3")
        audio = id3.ID3(origem)
        audio.add(id3.TSOT(encoding=3, text=["On This Hill, Die"]))
        audio.add(id3.TXXX(encoding=3, desc="titlesort", text=["Legado"]))
        audio.add(id3.TXXX(encoding=3, desc="ALBUMSORT", text=["Legado"]))
        audio.add(id3.TXXX(encoding=3, desc="ARTISTSORT", text=["Legado"]))
        audio.save(origem)

        metadata.tag_mp3(
            origem,
            str(tmp_path),
            origem,
            _item_die(),
            _album_die(),
            istrack=False,
            settings=QobuzDLSettings(),
        )

        audio = id3.ID3(origem)
        assert audio["TIT2"].text == [TITULO]
        assert audio["TSOT"].text == [TITULO]
        assert audio["TSOA"].text == [ALBUM]
        assert audio["TSOP"].text == ["Beatles, The"]
        assert _txxx_sort(origem) == []

    def test_catalogo_vazio_sort_copia_titulo_local_flac(self, tmp_path):
        origem = _flac_minimo(tmp_path / "a.flac")
        audio = FLAC(origem)
        audio["TITLE"] = [TITULO]
        audio["ALBUM"] = [ALBUM]
        audio["TITLESORT"] = ["Errado"]
        audio.save()

        metadata.tag_flac(
            origem,
            str(tmp_path),
            origem,
            _item_die(title=""),
            _album_die(title=""),
            istrack=False,
            settings=QobuzDLSettings(),
        )

        audio = FLAC(origem)
        assert audio["TITLE"] == [TITULO]  # vazio nunca apaga
        assert audio["TITLESORT"] == [TITULO]
        assert audio["ALBUMSORT"] == [ALBUM]

    def test_catalogo_vazio_sort_copia_titulo_local_mp3(self, tmp_path):
        origem = _mp3_minimo(tmp_path / "a.mp3")
        audio = id3.ID3(origem)
        # Título/álbum só na representação legada: é dela que copia.
        audio.add(id3.TXXX(encoding=3, desc="TITLE", text=[TITULO]))
        audio.add(id3.TXXX(encoding=3, desc="album", text=[ALBUM]))
        audio.add(id3.TSOT(encoding=3, text=["Errado"]))
        audio.save(origem)

        metadata.tag_mp3(
            origem,
            str(tmp_path),
            origem,
            _item_die(title=""),
            _album_die(title=""),
            istrack=False,
            settings=QobuzDLSettings(),
        )

        audio = id3.ID3(origem)
        assert audio["TSOT"].text == [TITULO]
        assert audio["TSOA"].text == [ALBUM]

    def test_sem_fonte_sort_existente_preservado(self, tmp_path):
        origem = _flac_minimo(tmp_path / "a.flac")
        audio = FLAC(origem)
        audio["TITLESORT"] = ["Código Do Usuário"]
        audio.save()

        metadata.tag_flac(
            origem,
            str(tmp_path),
            origem,
            _item_die(title=""),
            _album_die(title=""),
            istrack=False,
            settings=QobuzDLSettings(),
        )

        assert FLAC(origem)["TITLESORT"] == ["Código Do Usuário"]

    @pytest.mark.parametrize("formato", ["flac", "mp3"])
    def test_toggle_remove_titulo_e_sort_juntos(self, tmp_path, formato):
        settings = QobuzDLSettings(no_track_title_tag=True, no_album_title_tag=True)
        if formato == "flac":
            origem = _flac_minimo(tmp_path / "a.flac")
            audio = FLAC(origem)
            for chave in ("TITLE", "TITLESORT", "ALBUM", "ALBUMSORT"):
                audio[chave] = ["Antes"]
            audio.save()
            metadata.tag_flac(
                origem,
                str(tmp_path),
                origem,
                _item_die(),
                _album_die(),
                istrack=False,
                settings=settings,
            )
            audio = FLAC(origem)
            for chave in ("TITLE", "TITLESORT", "ALBUM", "ALBUMSORT"):
                assert chave not in audio, chave
        else:
            origem = _mp3_minimo(tmp_path / "a.mp3")
            audio = id3.ID3(origem)
            audio.add(id3.TIT2(encoding=3, text=["Antes"]))
            audio.add(id3.TSOT(encoding=3, text=["Antes"]))
            audio.add(id3.TALB(encoding=3, text=["Antes"]))
            audio.add(id3.TXXX(encoding=3, desc="ALBUMSORT", text=["Antes"]))
            audio.save(origem)
            metadata.tag_mp3(
                origem,
                str(tmp_path),
                origem,
                _item_die(),
                _album_die(),
                istrack=False,
                settings=settings,
            )
            audio = id3.ID3(origem)
            for quadro in ("TIT2", "TSOT", "TALB", "TSOA"):
                assert quadro not in audio, quadro
            assert _txxx_sort(origem) == []


class TestOfflineLocal:
    def test_flac_corrige_e_idempotente(self, tmp_path):
        origem = _flac_minimo(tmp_path / "a.flac")
        audio = FLAC(origem)
        audio["TITLE"] = [TITULO]
        audio["ALBUM"] = [ALBUM]
        audio["TITLESORT"] = ["On This Hill, Die", "Duplicado"]
        audio.save()

        primeiro = asyncio.run(
            retro_tags._normalizar_offline(origem, QobuzDLSettings())
        )
        assert "TITLESORT" in primeiro["changed_keys"]
        assert "ALBUMSORT" in primeiro["changed_keys"]
        audio = FLAC(origem)
        assert audio["TITLESORT"] == [TITULO]
        assert audio["ALBUMSORT"] == [ALBUM]

        segundo = asyncio.run(retro_tags._normalizar_offline(origem, QobuzDLSettings()))
        assert segundo["changed"] is False

    def test_mp3_canonica_manda_e_legado_migra(self, tmp_path):
        origem = _mp3_minimo(tmp_path / "a.mp3")
        audio = id3.ID3(origem)
        audio.add(id3.TIT2(encoding=3, text=[TITULO]))
        audio.add(id3.TXXX(encoding=3, desc="TITLE", text=["Outro Título"]))
        audio.add(id3.TALB(encoding=3, text=[ALBUM]))
        audio.add(id3.TXXX(encoding=3, desc="TITLESORT", text=["Legado"]))
        audio.save(origem)

        asyncio.run(retro_tags._normalizar_offline(origem, QobuzDLSettings()))

        audio = id3.ID3(origem)
        assert audio["TIT2"].text == [TITULO]
        assert audio["TSOT"].text == [TITULO]
        assert audio["TSOA"].text == [ALBUM]
        assert _txxx_sort(origem) == []

    def test_offline_preserva_titulos_adicionais(self, tmp_path):
        """Regressão devin PR #150: corrigir o sort não trunca a fonte."""
        origem = _flac_minimo(tmp_path / "a.flac")
        audio = FLAC(origem)
        audio["TITLE"] = [TITULO, "Título Traduzido"]
        audio["ALBUM"] = [ALBUM, "Álbum Traduzido"]
        audio["TITLESORT"] = ["Errado"]
        audio.save()

        asyncio.run(retro_tags._normalizar_offline(origem, QobuzDLSettings()))

        audio = FLAC(origem)
        assert audio["TITLE"] == [TITULO, "Título Traduzido"]
        assert audio["ALBUM"] == [ALBUM, "Álbum Traduzido"]
        assert audio["TITLESORT"] == [TITULO]
        assert audio["ALBUMSORT"] == [ALBUM]

    def test_dry_run_mostra_sem_gravar(self, tmp_path):
        origem = _flac_minimo(tmp_path / "a.flac")
        audio = FLAC(origem)
        audio["TITLE"] = [TITULO]
        audio["TITLESORT"] = ["Errado"]
        audio.save()
        antes = open(origem, "rb").read()

        resultado = asyncio.run(
            retro_tags._normalizar_offline(origem, QobuzDLSettings(), dry_run=True)
        )

        assert "TITLESORT" in resultado["changed_keys"]
        assert open(origem, "rb").read() == antes
        assert FLAC(origem)["TITLESORT"] == ["Errado"]

    def test_toggle_offline_remove_sort(self, tmp_path):
        origem = _flac_minimo(tmp_path / "a.flac")
        audio = FLAC(origem)
        audio["TITLE"] = [TITULO]
        audio["TITLESORT"] = [TITULO]
        audio["ALBUM"] = [ALBUM]
        audio["ALBUMSORT"] = [ALBUM]
        audio.save()

        asyncio.run(
            retro_tags._normalizar_offline(
                origem,
                QobuzDLSettings(no_track_title_tag=True, no_album_title_tag=True),
            )
        )

        audio = FLAC(origem)
        for chave in ("TITLE", "TITLESORT", "ALBUM", "ALBUMSORT"):
            assert chave not in audio, chave

    def test_undo_restaura_sort_anterior(self, tmp_path):
        origem = _flac_minimo(tmp_path / "a.flac")
        audio = FLAC(origem)
        audio["TITLE"] = [TITULO]
        audio["TITLESORT"] = ["Errado"]
        audio.save()
        base = str(tmp_path / "cfg")
        os.makedirs(base)
        journal = tags_journal.Journal.create(base, mode="both", root=str(tmp_path))

        asyncio.run(
            retro_tags._normalizar_offline(origem, QobuzDLSettings(), journal=journal)
        )
        assert FLAC(origem)["TITLESORT"] == [TITULO]

        assert tags_journal.undo_run(base)["restored"] == 1
        assert FLAC(origem)["TITLESORT"] == ["Errado"]


class TestSessaoM4a:
    def test_sonm_soal_e_freeform_legado_sai(self, tmp_path):
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            pytest.skip("ffmpeg indisponível")
        caminho = tmp_path / "a.m4a"
        subprocess.run(
            [
                ffmpeg,
                "-nostdin",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=0.2",
                "-c:a",
                "aac",
                str(caminho),
            ],
            check=True,
        )
        from mutagen.mp4 import MP4, MP4FreeForm

        audio = MP4(str(caminho))
        audio["----:com.apple.iTunes:TITLESORT"] = [MP4FreeForm(b"Legado")]
        audio["----:outro.namespace:albumsort"] = [MP4FreeForm(b"Legado")]
        audio.save()

        sessao = SessaoArquivo(str(caminho), preferir_local=True)
        sessao.gravar(
            {
                "TITLE": TITULO,
                "TITLESORT": TITULO,
                "ALBUM": ALBUM,
                "ALBUMSORT": ALBUM,
            }
        )

        audio = MP4(str(caminho))
        assert audio["sonm"] == [TITULO]
        assert audio["soal"] == [ALBUM]
        assert not [chave for chave in audio.tags if str(chave).startswith("----:")]


def test_checkpoint_antigo_descartado_pra_refazer_sort(tmp_path, monkeypatch):
    """Progresso da versão anterior não pula arquivo com sort errado.

    Regressão devin PR #150: snapshot E diário JSONL da versão
    anterior ficam de fora (estado isolado por versão no caminho).
    """
    pasta = tmp_path / "musicas"
    pasta.mkdir()
    arquivo = pasta / "a.flac"
    arquivo.write_bytes(b"x")
    info = os.stat(arquivo)
    progresso = tags_progress.Progress.open(str(tmp_path / "cfg"), str(pasta), "both")
    os.makedirs(os.path.dirname(progresso.state_path), exist_ok=True)
    with open(progresso.state_path, "w", encoding="utf-8") as handle:
        json.dump(
            {
                "version": tags_progress.VERSION - 1,
                "root": str(pasta),
                "mode": "both",
                "complete": True,
                "seq": 0,
                "files": {"a.flac": [info.st_mtime_ns, info.st_size]},
            },
            handle,
        )

    retomada = tags_progress.Progress.open(str(tmp_path / "cfg"), str(pasta), "both")
    retomada.enable_skip()
    assert not retomada.is_done(str(arquivo))

    # Marcas só no diário de uma execução interrompida na versão
    # anterior também não são reaplicadas ao retomar na nova.
    monkeypatch.setattr(tags_progress, "VERSION", tags_progress.VERSION - 1)
    antigo = tags_progress.Progress.open(str(tmp_path / "cfg2"), str(pasta), "both")
    antigo.start(keep_done=False)
    antigo.mark(str(arquivo))
    antigo.save()
    monkeypatch.undo()
    novo = tags_progress.Progress.open(str(tmp_path / "cfg2"), str(pasta), "both")
    novo.enable_skip()
    assert not novo.is_done(str(arquivo))

    # E o caminho legado de verdade (digest sem versão, como a v2
    # gravava snapshot + diário) também fica de fora.
    digest_legado = hashlib.sha256(
        f"{os.path.abspath(pasta)}\0both".encode("utf-8")
    ).hexdigest()[:16]
    pasta_estado = tmp_path / "cfg3" / tags_progress.DIR_NAME
    pasta_estado.mkdir(parents=True)
    (pasta_estado / f"{digest_legado}.jsonl").write_text(
        json.dumps(
            {
                "seq": 1,
                "op": "mark",
                "key": "a.flac",
                "sig": [info.st_mtime_ns, info.st_size],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    legado = tags_progress.Progress.open(str(tmp_path / "cfg3"), str(pasta), "both")
    legado.enable_skip()
    assert not legado.is_done(str(arquivo))
