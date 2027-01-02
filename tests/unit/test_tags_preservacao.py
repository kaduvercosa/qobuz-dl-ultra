"""Regra de preservação das tags: nunca apagar valor existente com vazio.

Correção aprovada pelo dono (2026-12-15), igual nos dois programas:
só substituir com valor novo. Exceções deliberadas, onde a ausência é o
valor certo: booleanas (EXPLICIT/ITUNESADVISORY/RATING/COMPILATION) e
toggle `no_*_tag` ligado (a tag sai do arquivo).

Bugs travados aqui, todos reproduzidos antes da correção:
1. MP3 inventava TRACKNUMBER "1" e apagava TRACKTOTAL/DISCTOTAL com ""
   explícito quando faltava media_count (o FLAC já era protegido).
2. `tags --covers-only` no MP3 trocava a capa sem atualizar o TXXX
   COVER_SOURCE; capa nova sem fonte deixava a tag velha mentindo e a
   linha "Capa:" sumia do COMMENT sem critério (idem FLAC sem fonte).
3. EXPLICIT=1/COMPILATION sobreviviam a retag de faixa não-explícita.
4. Toggle `no_*_tag` só omitia: desligar não removia do arquivo.
5. COMMENT remontado do zero apagava linhas customizadas do usuário.
6. UNSYNCEDLYRICS (USLT de descrição própria) tem que sobreviver aos
   caminhos do qobuz que regravam tags (tag_mp3 e normalização offline).
"""

import asyncio

import mutagen.id3 as id3
import pytest
from mutagen.flac import FLAC

from qobuz_dl import metadata, retro_tags
from qobuz_dl.settings import QobuzDLSettings

from .test_metadata_tagging import _album, _flac_minimo, _item, _mp3_minimo

pytestmark = pytest.mark.unit


def _capa_jpeg(tmp_path):
    """JPEG mínimo válido o bastante para embutir (sem depender do Pillow)."""
    caminho = tmp_path / "capa.jpg"
    caminho.write_bytes(b"\xff\xd8\xff\xe0capa-de-teste\xff\xd9")
    return str(caminho)


class TestNumeracaoMp3NaoApagaNemInventa:
    def test_sem_track_number_preserva_numero_e_total_existente(self, tmp_path):
        origem = _mp3_minimo(tmp_path / "a.mp3")
        audio = id3.ID3(origem)
        audio.add(id3.TRCK(encoding=3, text=["7/12"]))
        audio.add(id3.TPOS(encoding=3, text=["2/3"]))
        audio.save(origem)

        item = _item(media_number=2)
        del item["track_number"]
        album = _album(tracks_count=10)
        del album["media_count"]
        metadata.tag_mp3(
            origem,
            str(tmp_path),
            origem,
            item,
            album,
            istrack=False,
            settings=QobuzDLSettings(),
        )

        audio = id3.ID3(origem)
        # Número existente preservado (nada de "1" inventado); total novo
        # da API substitui; TPOS inteiro preservado sem media_count.
        assert audio["TRCK"].text == ["7/10"]
        assert audio["TPOS"].text == ["2/3"]

    def test_sem_nenhum_dado_de_numeracao_nao_mexe_nos_pares(self, tmp_path):
        origem = _mp3_minimo(tmp_path / "a.mp3")
        audio = id3.ID3(origem)
        audio.add(id3.TRCK(encoding=3, text=["7/12"]))
        audio.add(id3.TPOS(encoding=3, text=["2/3"]))
        audio.save(origem)

        item = _item()
        del item["track_number"], item["media_number"]
        album = _album()
        del album["tracks_count"], album["media_count"]
        metadata.tag_mp3(
            origem,
            str(tmp_path),
            origem,
            item,
            album,
            istrack=False,
            settings=QobuzDLSettings(),
        )

        audio = id3.ID3(origem)
        assert audio["TRCK"].text == ["7/12"]
        assert audio["TPOS"].text == ["2/3"]


class TestBooleanasSaemNoRetag:
    def test_flac_explicit_e_compilation_removidos(self, tmp_path):
        origem = _flac_minimo(tmp_path / "a.flac")
        audio = FLAC(origem)
        for chave, valor in (
            ("EXPLICIT", "1"),
            ("ITUNESADVISORY", "1"),
            ("RATING", "Explicit"),
            ("COMPILATION", "1"),
        ):
            audio[chave] = valor
        audio.save()

        metadata.tag_flac(
            origem,
            str(tmp_path),
            origem,
            _item(),
            _album(),
            istrack=False,
            settings=QobuzDLSettings(),
        )

        audio = FLAC(origem)
        for chave in ("EXPLICIT", "ITUNESADVISORY", "RATING", "COMPILATION"):
            assert audio.get(chave) is None, chave

    def test_mp3_explicit_e_compilation_removidos(self, tmp_path):
        origem = _mp3_minimo(tmp_path / "a.mp3")
        audio = id3.ID3(origem)
        audio.add(id3.TXXX(encoding=3, desc="EXPLICIT", text=["1"]))
        audio.add(id3.TXXX(encoding=3, desc="ITUNESADVISORY", text=["1"]))
        audio.add(id3.TXXX(encoding=3, desc="RATING", text=["Explicit"]))
        audio.add(id3.TCMP(encoding=3, text=["1"]))
        audio.save(origem)

        metadata.tag_mp3(
            origem,
            str(tmp_path),
            origem,
            _item(),
            _album(),
            istrack=False,
            settings=QobuzDLSettings(),
        )

        audio = id3.ID3(origem)
        assert not [k for k in audio if "EXPLICIT" in k or "ITUNES" in k]
        assert "TCMP" not in audio
        assert "TXXX:RATING" not in audio

    def test_explicita_continua_gravando(self, tmp_path):
        origem = _flac_minimo(tmp_path / "a.flac")
        metadata.tag_flac(
            origem,
            str(tmp_path),
            origem,
            _item(parental_warning=True),
            _album(),
            istrack=False,
            settings=QobuzDLSettings(),
        )
        assert FLAC(origem)["EXPLICIT"] == ["1"]


class TestToggleRemoveDoArquivo:
    def test_flac_toggles_removem(self, tmp_path):
        origem = _flac_minimo(tmp_path / "a.flac")
        audio = FLAC(origem)
        audio["GENRE"] = "Jazz"
        audio["LABEL"] = "Gravadora Velha"
        audio["TRACKNUMBER"] = "7"
        audio["TRACKTOTAL"] = "12"
        audio["QOBUZ_APP_TRACK_URL"] = "https://open.qobuz.com/track/555"
        audio.save()

        metadata.tag_flac(
            origem,
            str(tmp_path),
            origem,
            _item(),
            _album(),
            istrack=False,
            settings=QobuzDLSettings(
                no_genre_tag=True,
                no_label_tag=True,
                no_track_total_tag=True,
                no_link_tags=True,
            ),
        )

        audio = FLAC(origem)
        assert audio.get("GENRE") is None
        assert audio.get("LABEL") is None
        assert audio.get("TRACKTOTAL") is None
        assert audio["TRACKNUMBER"] == ["3"]  # número novo continua
        assert audio.get("QOBUZ_APP_TRACK_URL") is None

    def test_mp3_toggles_removem(self, tmp_path):
        origem = _mp3_minimo(tmp_path / "a.mp3")
        audio = id3.ID3(origem)
        audio.add(id3.TCON(encoding=3, text=["Jazz"]))
        audio.add(id3.TRCK(encoding=3, text=["7/12"]))
        audio.add(id3.TXXX(encoding=3, desc="EXPLICIT", text=["1"]))
        audio.save(origem)

        metadata.tag_mp3(
            origem,
            str(tmp_path),
            origem,
            _item(parental_warning=True),
            _album(),
            istrack=False,
            settings=QobuzDLSettings(
                no_genre_tag=True,
                no_track_number_tag=True,
                no_explicit_tag=True,
            ),
        )

        audio = id3.ID3(origem)
        assert "TCON" not in audio
        assert "TXXX:EXPLICIT" not in audio
        # Sem número (toggle), o total novo fica como 0/total no TRCK.
        assert audio["TRCK"].text == ["0/10"]

    def test_offline_toggle_remove(self, tmp_path):
        origem = _flac_minimo(tmp_path / "a.flac")
        audio = FLAC(origem)
        audio["TITLE"] = "Faixa"
        audio["GENRE"] = "Jazz"
        audio.save()

        resultado = asyncio.run(
            retro_tags._normalizar_offline(origem, QobuzDLSettings(no_genre_tag=True))
        )
        assert resultado["changed"] is True
        audio = FLAC(origem)
        assert audio.get("GENRE") is None
        assert audio["TITLE"] == ["Faixa"]


class TestCommentPreservaLinhasDoUsuario:
    def test_flac(self, tmp_path):
        origem = _flac_minimo(tmp_path / "a.flac")
        audio = FLAC(origem)
        audio["COMMENT"] = "Fonte: Qobuz\nMinha nota pessoal\nOuvido no carro"
        audio.save()

        metadata.tag_flac(
            origem,
            str(tmp_path),
            origem,
            _item(),
            _album(),
            istrack=False,
            settings=QobuzDLSettings(),
        )

        comentario = FLAC(origem)["COMMENT"][0]
        assert "Minha nota pessoal" in comentario
        assert "Ouvido no carro" in comentario
        assert comentario.count("Fonte: Qobuz") == 1

    def test_mp3_formato_novo_e_antigo(self, tmp_path):
        origem = _mp3_minimo(tmp_path / "a.mp3")
        audio = id3.ID3(origem)
        audio.add(
            id3.COMM(
                encoding=3,
                lang="eng",
                desc="",
                text=["Qobuz | 24b/96kHz | Trk ID: 1 | Minha nota pessoal"],
            )
        )
        audio.save(origem)

        metadata.tag_mp3(
            origem,
            str(tmp_path),
            origem,
            _item(),
            _album(),
            istrack=False,
            settings=QobuzDLSettings(),
        )

        comentario = id3.ID3(origem).getall("COMM")[0].text[0]
        assert "Minha nota pessoal" in comentario
        # Trechos gerenciados do formato antigo não viram "nota".
        assert "\nQobuz\n" not in comentario
        assert "\n24b/96kHz\n" not in comentario


class TestCoverSourceAcompanhaACapa:
    def test_covers_only_mp3_so_comment_da_capa_txxx_intacto(self, tmp_path):
        origem = _mp3_minimo(tmp_path / "a.mp3")
        audio = id3.ID3(origem)
        audio.add(id3.TXXX(encoding=3, desc="COVER_SOURCE", text=["Qobuz"]))
        audio.add(
            id3.COMM(
                encoding=3, lang="eng", desc="", text=["Fonte: Qobuz\nCapa: Qobuz"]
            )
        )
        audio.save(origem)

        assert metadata.replace_cover_only(
            origem,
            _capa_jpeg(tmp_path),
            cover_source="Apple/iTunes",
            settings=QobuzDLSettings(),
        )
        audio = id3.ID3(origem)
        # Só capas não regrava tags: COVER_SOURCE fica como estava,
        # só o slot da capa no COMMENT acompanha a capa nova.
        assert audio["TXXX:COVER_SOURCE"].text == ["Qobuz"]
        assert "Capa: Apple/iTunes" in audio.getall("COMM")[0].text[0]

    def test_covers_only_sem_fonte_so_comment_vira_desconhecida(self, tmp_path):
        origem = _mp3_minimo(tmp_path / "a.mp3")
        audio = id3.ID3(origem)
        audio.add(id3.TXXX(encoding=3, desc="COVER_SOURCE", text=["Qobuz"]))
        audio.add(
            id3.COMM(
                encoding=3, lang="eng", desc="", text=["Fonte: Qobuz\nCapa: Qobuz"]
            )
        )
        audio.save(origem)
        assert metadata.replace_cover_only(
            origem,
            _capa_jpeg(tmp_path),
            cover_source=None,
            settings=QobuzDLSettings(),
        )
        audio = id3.ID3(origem)
        assert audio["TXXX:COVER_SOURCE"].text == ["Qobuz"]
        assert "Capa: Desconhecida" in audio.getall("COMM")[0].text[0]

        origem = _flac_minimo(tmp_path / "a.flac")
        audio = FLAC(origem)
        audio["COVER_SOURCE"] = "Qobuz"
        audio["COMMENT"] = "Fonte: Qobuz\nCapa: Qobuz"
        audio.save()
        assert metadata.replace_cover_only(
            origem,
            _capa_jpeg(tmp_path),
            cover_source=None,
            settings=QobuzDLSettings(),
        )
        audio = FLAC(origem)
        assert audio["COVER_SOURCE"] == ["Qobuz"]
        assert "Capa: Desconhecida" in audio["COMMENT"][0]

    def test_tag_mp3_com_capa_grava_txxx(self, tmp_path):
        origem = _mp3_minimo(tmp_path / "a.mp3")
        metadata.tag_mp3(
            origem,
            str(tmp_path),
            origem,
            _item(),
            _album(),
            istrack=False,
            em_image=True,
            embed_cover_path=_capa_jpeg(tmp_path),
            cover_source="Apple/iTunes",
            settings=QobuzDLSettings(),
        )
        audio = id3.ID3(origem)
        assert audio["TXXX:COVER_SOURCE"].text == ["Apple/iTunes"]
        assert "Capa: Apple/iTunes" in audio.getall("COMM")[0].text[0]


class TestUnsyncedLyricsPreservado:
    def _mp3_com_letras(self, tmp_path):
        origem = _mp3_minimo(tmp_path / "a.mp3")
        audio = id3.ID3(origem)
        audio.add(
            id3.USLT(encoding=3, lang="por", desc="UNSYNCEDLYRICS", text="letra antiga")
        )
        audio.add(
            id3.USLT(encoding=3, lang="por", desc="Qobuz", text="letra sincronizada")
        )
        audio.save(origem)
        return origem

    def test_tag_mp3_preserva(self, tmp_path):
        origem = self._mp3_com_letras(tmp_path)
        metadata.tag_mp3(
            origem,
            str(tmp_path),
            origem,
            _item(),
            _album(),
            istrack=False,
            settings=QobuzDLSettings(),
        )
        letras = {frame.desc: frame.text for frame in id3.ID3(origem).getall("USLT")}
        assert letras["UNSYNCEDLYRICS"] == "letra antiga"
        assert letras["Qobuz"] == "letra sincronizada"

    def test_offline_preserva(self, tmp_path):
        origem = self._mp3_com_letras(tmp_path)
        asyncio.run(retro_tags._normalizar_offline(origem, QobuzDLSettings()))
        letras = {frame.desc: frame.text for frame in id3.ID3(origem).getall("USLT")}
        assert letras["UNSYNCEDLYRICS"] == "letra antiga"

    def test_gravar_letra_sincronizada_preserva_unsynced_nao_coberto(self, tmp_path):
        # Upgrade seguro só apaga UNSYNCEDLYRICS coberto verso a
        # verso pela sincronizada gravada; texto diferente (pode
        # ser tradução exclusiva) fica.
        from qobuz_dl.lyrics_engine import LyricsEngine

        origem = self._mp3_com_letras(tmp_path)
        motor = LyricsEngine.__new__(LyricsEngine)
        motor.settings = QobuzDLSettings()
        assert motor._inject_metadata(
            origem, "[00:01.000]Letra nova", source="Qobuz", language="pt"
        )
        letras = {frame.desc: frame.text for frame in id3.ID3(origem).getall("USLT")}
        # Só sincronizada: núcleo novo remove a plana não coberta;
        # pin antigo preserva. Nunca plain nova é gravada.
        assert letras.get("UNSYNCEDLYRICS") in (None, "letra antiga")
        assert "[00:01.000]Letra nova" in letras.values()
        assert "letra sincronizada" not in letras.values()
