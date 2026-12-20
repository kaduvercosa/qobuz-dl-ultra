"""Testa `tag_flac()`/`tag_mp3()` de qobuz_dl/metadata.py com arquivos reais
mínimos (FLAC só com STREAMINFO escrito à mão e MP3 só com cabeçalho ID3,
como em test_link_tags.py), sem depender do ffmpeg.

Desde a Fase 2 do núcleo compartilhado, a escrita final é do
`ultra_core.tags.gravar_tags`; estes testes travam o comportamento que o
qobuz sempre teve (tags, multi-value, numeração, vendor, frames que NÃO
aparecem no MP3) lendo o arquivo gravado de volta com o mutagen.

FORA DE ESCOPO de propósito: o caminho de recompactação de capa grande
demais (`_shrink_image_to_fit`, precisa do Pillow processando uma imagem de
verdade) -- aqui só se confirma que a capa embutida é a entregue.
"""

import struct

import mutagen.id3 as id3
import pytest
from mutagen.flac import FLAC

import qobuz_dl.metadata as metadata
from qobuz_dl.settings import QobuzDLSettings

pytestmark = pytest.mark.unit


def _flac_minimo(caminho, bits=16, rate=44100):
    """FLAC válido só com o bloco STREAMINFO (o mutagen abre e grava tags nele)."""
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((rate << 44) | (1 << 41) | ((bits - 1) << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
    return str(caminho)


def _mp3_minimo(caminho):
    id3.ID3().save(str(caminho))
    return str(caminho)


def _album(**overrides):
    base = {
        "title": "Album Teste",
        "version": "",
        "artist": {"name": "Artista"},
        "genre": {"name": "Rock"},
        "genres_list": [],
        "release_date_original": "2024-05-01",
        "copyright": "(C) 2024 Editora",
        "label": {"name": "Gravadora"},
        "upc": "1234567890123",
        "product_type": "album",
        "release_type": "album",
        "tracks_count": 10,
        "media_count": 1,
        "duration": 3000,
        "id": 999,
    }
    base.update(overrides)
    return base


def _item(**overrides):
    base = {
        "title": "Faixa Teste",
        "version": "",
        "performer": {"name": "Artista"},
        "performers": "Artista, MainArtist",
        "composer": {"name": "Compositor"},
        "isrc": "US1234567890",
        "parental_warning": False,
        "id": 555,
        "audio_info": {},
        "track_number": 3,
        "media_number": 1,
        "maximum_bit_depth": 24,
        "maximum_sampling_rate": 96,
        "maximum_channel_count": 2,
        "duration": 245,
    }
    base.update(overrides)
    return base


# --------------------------------------------------------------------
# tag_flac
# --------------------------------------------------------------------
class TestTagFlac:
    def test_grava_tags_vorbis_basicas_e_renomeia(self, tmp_path):
        origem = _flac_minimo(tmp_path / "tmp.flac")
        destino = tmp_path / "final.flac"

        metadata.tag_flac(
            origem,
            str(tmp_path),
            str(destino),
            _item(),
            _album(),
            istrack=False,
            em_image=False,
            settings=QobuzDLSettings(),
        )

        audio = FLAC(str(destino))
        assert audio["ALBUM"] == ["Album Teste"]
        assert audio["TITLE"] == ["Faixa Teste"]
        assert audio["TRACKNUMBER"] == ["3"]
        assert audio["TRACKTOTAL"] == ["10"]
        assert audio["DISCNUMBER"] == ["1"]
        assert audio["DISCTOTAL"] == ["1"]
        assert "COMMENT" in audio
        assert not (tmp_path / "tmp.flac").exists()
        assert destino.exists()

    def test_remove_tags_de_encoder_residuais(self, tmp_path):
        origem = _flac_minimo(tmp_path / "tmp.flac")
        audio = FLAC(origem)
        audio["ENCODER"] = ["algum encoder velho"]
        audio["ENCODED-BY"] = ["outro"]
        audio.save()

        metadata.tag_flac(
            origem,
            str(tmp_path),
            str(tmp_path / "final.flac"),
            _item(),
            _album(),
            istrack=False,
            settings=QobuzDLSettings(),
        )

        audio = FLAC(str(tmp_path / "final.flac"))
        assert "ENCODER" not in audio
        assert "ENCODED-BY" not in audio

    def test_zera_vendor_string(self, tmp_path):
        origem = _flac_minimo(tmp_path / "tmp.flac")
        audio = FLAC(origem)
        audio["TITLE"] = ["antes"]  # cria o bloco Vorbis com vendor do mutagen
        audio.save()
        assert FLAC(origem).tags.vendor != ""

        metadata.tag_flac(
            origem,
            str(tmp_path),
            str(tmp_path / "final.flac"),
            _item(),
            _album(),
            istrack=False,
            settings=QobuzDLSettings(),
        )

        assert FLAC(str(tmp_path / "final.flac")).tags.vendor == ""

    def test_multi_value_tags_grava_lista_de_artistas(self, tmp_path):
        """Com multi_value_tags=True, ARTIST recebe VÁRIOS valores no próprio
        campo (uma lista); não existe um campo plural ARTISTS separado."""
        origem = _flac_minimo(tmp_path / "tmp.flac")
        item = _item(
            performer={},  # sem isso, "Artista" (default) entra como
            # 3o artista via main_artist_raw antes da string performers
            performers=("Artista Um, MainArtist - Artista Dois, FeaturedArtist"),
        )

        metadata.tag_flac(
            origem,
            str(tmp_path),
            str(tmp_path / "final.flac"),
            item,
            _album(artist={}),  # idem: sem isso, fallback pro artist do
            # álbum ainda entraria como artista extra
            istrack=False,
            settings=QobuzDLSettings(multi_value_tags=True),
        )

        audio = FLAC(str(tmp_path / "final.flac"))
        # ARTIST vira lista de valores; não há campo ARTISTS separado.
        assert audio["ARTIST"] == ["Artista Um", "Artista Dois"]
        assert "ARTISTS" not in audio

    def test_sem_multi_value_tags_mantem_virgula(self, tmp_path):
        origem = _flac_minimo(tmp_path / "tmp.flac")
        item = _item(
            performer={},  # sem isso, "Artista" (default) entra como
            # 3o artista via main_artist_raw antes da string performers
            performers=("Artista Um, MainArtist - Artista Dois, FeaturedArtist"),
        )

        metadata.tag_flac(
            origem,
            str(tmp_path),
            str(tmp_path / "final.flac"),
            item,
            _album(artist={}),  # idem: sem isso, fallback pro artist do
            # álbum ainda entraria como artista extra
            istrack=False,
            settings=QobuzDLSettings(),
        )

        assert FLAC(str(tmp_path / "final.flac"))["ARTIST"] == [
            "Artista Um, Artista Dois"
        ]

    def test_embed_image_grava_a_capa_quando_capa_existe(self, tmp_path):
        (tmp_path / metadata.EMB_COVER_NAME).write_bytes(b"fake-jpeg-bytes")
        origem = _flac_minimo(tmp_path / "tmp.flac")

        metadata.tag_flac(
            origem,
            str(tmp_path),
            str(tmp_path / "final.flac"),
            _item(),
            _album(),
            istrack=False,
            em_image=True,
            settings=QobuzDLSettings(),
        )

        pictures = FLAC(str(tmp_path / "final.flac")).pictures
        assert len(pictures) == 1
        assert pictures[0].data == b"fake-jpeg-bytes"

    def test_sem_capa_nao_embute_imagem(self, tmp_path):
        origem = _flac_minimo(tmp_path / "tmp.flac")

        metadata.tag_flac(
            origem,
            str(tmp_path),
            str(tmp_path / "final.flac"),
            _item(),
            _album(),
            istrack=False,
            em_image=True,
            settings=QobuzDLSettings(),
        )

        assert FLAC(str(tmp_path / "final.flac")).pictures == []


# --------------------------------------------------------------------
# tag_mp3
# --------------------------------------------------------------------
class TestTagMp3:
    def test_grava_frames_basicos_e_renomeia(self, tmp_path):
        origem = _mp3_minimo(tmp_path / "tmp.mp3")
        destino = tmp_path / "final.mp3"

        metadata.tag_mp3(
            origem,
            str(tmp_path),
            str(destino),
            _item(),
            _album(),
            istrack=False,
            settings=QobuzDLSettings(),
        )

        assert not (tmp_path / "tmp.mp3").exists()
        assert destino.exists()
        assert id3.ID3(str(destino))["TIT2"].text == ["Faixa Teste"]

    def test_titulo_artista_e_album_nos_frames_certos(self, tmp_path):
        origem = _mp3_minimo(tmp_path / "tmp.mp3")

        metadata.tag_mp3(
            origem,
            str(tmp_path),
            str(tmp_path / "final.mp3"),
            _item(),
            _album(),
            istrack=False,
            settings=QobuzDLSettings(),
        )

        audio = id3.ID3(str(tmp_path / "final.mp3"))
        assert audio["TIT2"].text == ["Faixa Teste"]
        assert audio["TALB"].text == ["Album Teste"]
        assert audio["TPE1"].text == ["Artista"]
        assert audio["TRCK"].text == ["3/10"]
        assert audio["TPOS"].text == ["1/1"]

    def test_compilation_vira_tcmp_no_mp3(self, tmp_path):
        """Tags sem mapeamento ID3 são descartadas no MP3.

        COMPILATION e outras tags sem entrada em ID3_LEGEND não devem
        virar frames TXXX (nem TCMP). Os identificadores Qobuz, por outro
        lado, têm mapeamento explícito porque são usados para identificar
        faixas e sincronizar playlists.
        """
        origem = _mp3_minimo(tmp_path / "tmp.mp3")
        album = _album(title="Greatest Hits")  # força COMPILATION="1"

        metadata.tag_mp3(
            origem,
            str(tmp_path),
            str(tmp_path / "final.mp3"),
            _item(),
            album,
            istrack=False,
            settings=QobuzDLSettings(),
        )

        audio = id3.ID3(str(tmp_path / "final.mp3"))
        assert "TCMP" in audio  # lote 1: núcleo sabe gravar, filtro ampliado
        descricoes_txxx = {frame.desc for frame in audio.getall("TXXX")}
        assert "QOBUZTRACKID" in descricoes_txxx
        assert "COMPILATION" not in descricoes_txxx

    def test_txxx_e_comm_sao_gravados(self, tmp_path):
        origem = _mp3_minimo(tmp_path / "tmp.mp3")

        metadata.tag_mp3(
            origem,
            str(tmp_path),
            str(tmp_path / "final.mp3"),
            _item(),
            _album(),
            istrack=False,
            settings=QobuzDLSettings(),
        )

        audio = id3.ID3(str(tmp_path / "final.mp3"))
        descricoes_txxx = {frame.desc for frame in audio.getall("TXXX")}
        assert "BARCODE" in descricoes_txxx
        assert audio.getall("COMM")

    def test_sem_header_id3_existente_cria_um_novo(self, tmp_path):
        origem = tmp_path / "tmp.mp3"
        origem.write_bytes(b"dummy-sem-header")
        destino = tmp_path / "final.mp3"

        # Não pode propagar ID3NoHeaderError -- tag_mp3 cria um cabeçalho novo.
        metadata.tag_mp3(
            str(origem),
            str(tmp_path),
            str(destino),
            _item(),
            _album(),
            istrack=False,
            settings=QobuzDLSettings(),
        )

        assert destino.exists()
        assert id3.ID3(str(destino))["TIT2"].text == ["Faixa Teste"]

    def test_remove_tenc_e_tsse_quando_presentes(self, tmp_path):
        origem = _mp3_minimo(tmp_path / "tmp.mp3")
        audio = id3.ID3(origem)
        audio.add(id3.TENC(encoding=3, text=["residuo antigo"]))
        audio.add(id3.TSSE(encoding=3, text=["residuo antigo 2"]))
        audio.save(origem)

        metadata.tag_mp3(
            origem,
            str(tmp_path),
            str(tmp_path / "final.mp3"),
            _item(),
            _album(),
            istrack=False,
            settings=QobuzDLSettings(),
        )

        audio = id3.ID3(str(tmp_path / "final.mp3"))
        assert "TENC" not in audio
        assert "TSSE" not in audio

    def test_embed_image_grava_apic_quando_capa_existe(self, tmp_path):
        (tmp_path / metadata.EMB_COVER_NAME).write_bytes(b"fake-jpeg-bytes")
        origem = _mp3_minimo(tmp_path / "tmp.mp3")

        metadata.tag_mp3(
            origem,
            str(tmp_path),
            str(tmp_path / "final.mp3"),
            _item(),
            _album(),
            istrack=False,
            em_image=True,
            settings=QobuzDLSettings(),
        )

        apics = id3.ID3(str(tmp_path / "final.mp3")).getall("APIC")
        assert len(apics) == 1
        assert apics[0].data == b"fake-jpeg-bytes"


# --------------------------------------------------------------------
# Nomes de artista que contêm vírgula ("Tyler, The Creator")
# --------------------------------------------------------------------
def _item_tyler(**overrides):
    base = dict(
        performer={"name": "Tyler, The Creator"},
        performers=(
            "Tyler, The Creator, MainArtist, Composer - Kali Uchis, FeaturedArtist"
        ),
        composer={"name": "Tyler, The Creator"},
    )
    base.update(overrides)
    return _item(**base)


def _album_tyler(**overrides):
    base = dict(artist={"name": "Tyler, The Creator"})
    base.update(overrides)
    return _album(**base)


class TestNomesComVirgula:
    def test_split_protegido_nao_quebra_nome_conhecido(self):
        protegidos = metadata._nomes_protegidos()
        partes = metadata._split_protegido(
            "Tyler, The Creator, Kali Uchis", ",", protegidos
        )
        assert partes == ["Tyler, The Creator", "Kali Uchis"]

    def test_split_protegido_ignora_maiusculas_e_preserva_grafia(self):
        protegidos = metadata._nomes_protegidos()
        partes = metadata._split_protegido("tyler, the creator, X", ",", protegidos)
        assert partes == ["tyler, the creator", "X"]

    def test_split_protegido_so_palavra_inteira(self):
        protegidos = ["Tyler, The Creator"]
        partes = metadata._split_protegido(
            "Not Tyler, The Creatorx, Y", ",", protegidos
        )
        assert partes == ["Not Tyler", "The Creatorx", "Y"]

    def test_split_protegido_sem_protegidos_equivale_ao_split(self):
        assert metadata._split_protegido("A, B ,C", ",", []) == ["A", "B", "C"]
        assert metadata._split_protegido("", ",", []) == []

    def test_nome_estruturado_da_api_e_protegido_automaticamente(self):
        album = _album(
            artists=[
                {"name": "Fulano, O Grande", "roles": ["main-artist"]},
                {"name": "Sem Virgula", "roles": ["main-artist"]},
            ]
        )
        protegidos = metadata._nomes_protegidos(album, _item())
        assert "Fulano, O Grande" in protegidos
        assert "Sem Virgula" not in protegidos

    def test_nome_do_config_e_protegido(self):
        settings = QobuzDLSettings(artists_with_comma="Banda, Do Fulano; Outro, Nome")
        assert settings.artists_with_comma == ("Banda, Do Fulano", "Outro, Nome")
        protegidos = metadata._nomes_protegidos(settings=settings)
        assert "Banda, Do Fulano" in protegidos

    def test_get_tags_mantem_texto_com_virgula(self):
        tags = metadata._get_tags_to_add(
            _album_tyler(), _item_tyler(), QobuzDLSettings()
        )
        assert tags["ARTIST"] == "Tyler, The Creator, Kali Uchis"
        assert tags["COMPOSER"] == "Tyler, The Creator"
        assert tags["ALBUMARTIST"] == "Tyler, The Creator"

    def test_get_tags_devolve_listas_exatas(self):
        saida = {}
        metadata._get_tags_to_add(
            _album_tyler(), _item_tyler(), QobuzDLSettings(), multi_out=saida
        )
        assert saida["ARTIST"] == ["Tyler, The Creator", "Kali Uchis"]
        assert saida["ALBUMARTIST"] == ["Tyler, The Creator"]
        assert saida["COMPOSER"] == ["Tyler, The Creator"]

    def test_artistsort_nao_quebra_artigo_nem_nome(self):
        """ "The Weeknd" vira "Weeknd, The" (um valor só), não dois valores."""
        saida = {}
        item = _item(
            performer={"name": "The Weeknd"},
            performers="The Weeknd, MainArtist",
        )
        metadata._get_tags_to_add(
            _album(artist={"name": "The Weeknd"}),
            item,
            QobuzDLSettings(),
            multi_out=saida,
        )
        assert saida["ARTISTSORT"] == ["Weeknd, The"]

    def test_flac_multi_ligado_mantem_tyler_inteiro(self, tmp_path):
        origem = _flac_minimo(tmp_path / "tmp.flac")

        metadata.tag_flac(
            origem,
            str(tmp_path),
            str(tmp_path / "final.flac"),
            _item_tyler(),
            _album_tyler(),
            istrack=False,
            settings=QobuzDLSettings(multi_value_tags=True),
        )

        audio = FLAC(str(tmp_path / "final.flac"))
        assert audio["ARTIST"] == ["Tyler, The Creator", "Kali Uchis"]
        # Um artista só: um valor só, sem quebrar nada.
        assert audio["ALBUMARTIST"] == ["Tyler, The Creator"]
        assert audio["COMPOSER"] == ["Tyler, The Creator"]

    def test_flac_multi_desligado_grava_texto_unico(self, tmp_path):
        origem = _flac_minimo(tmp_path / "tmp.flac")

        metadata.tag_flac(
            origem,
            str(tmp_path),
            str(tmp_path / "final.flac"),
            _item_tyler(),
            _album_tyler(),
            istrack=False,
            settings=QobuzDLSettings(),
        )

        audio = FLAC(str(tmp_path / "final.flac"))
        assert audio["ARTIST"] == ["Tyler, The Creator, Kali Uchis"]
        assert audio["ALBUMARTIST"] == ["Tyler, The Creator"]

    def test_flac_solo_tyler_com_multi_ligado_nao_vira_dois(self, tmp_path):
        origem = _flac_minimo(tmp_path / "tmp.flac")
        item = _item_tyler(performers="Tyler, The Creator, MainArtist")

        metadata.tag_flac(
            origem,
            str(tmp_path),
            str(tmp_path / "final.flac"),
            item,
            _album_tyler(),
            istrack=False,
            settings=QobuzDLSettings(multi_value_tags=True),
        )

        assert FLAC(str(tmp_path / "final.flac"))["ARTIST"] == ["Tyler, The Creator"]

    def test_mp3_multi_ligado_mantem_tyler_inteiro(self, tmp_path):
        origem = _mp3_minimo(tmp_path / "tmp.mp3")

        metadata.tag_mp3(
            origem,
            str(tmp_path),
            str(tmp_path / "final.mp3"),
            _item_tyler(),
            _album_tyler(),
            istrack=False,
            settings=QobuzDLSettings(multi_value_tags=True),
        )

        audio = id3.ID3(str(tmp_path / "final.mp3"))
        assert audio["TPE1"].text == ["Tyler, The Creator", "Kali Uchis"]
        assert audio.version[1] == 4  # multi de verdade exige v2.4

    def test_mp3_multi_desligado_grava_texto_unico(self, tmp_path):
        origem = _mp3_minimo(tmp_path / "tmp.mp3")

        metadata.tag_mp3(
            origem,
            str(tmp_path),
            str(tmp_path / "final.mp3"),
            _item_tyler(),
            _album_tyler(),
            istrack=False,
            settings=QobuzDLSettings(),
        )

        audio = id3.ID3(str(tmp_path / "final.mp3"))
        assert audio["TPE1"].text == ["Tyler, The Creator, Kali Uchis"]
        assert audio.version[1] == 3

    def test_valores_multi_cai_no_split_legado_sem_lista(self):
        assert metadata._valores_multi("ARTIST", "A, B", {}) == ["A", "B"]
        assert metadata._valores_multi("TITLE", "A, B", {}) is None
        assert metadata._valores_multi("ARTIST", "Solo", {}) is None


# --------------------------------------------------------------------
# Numeração ausente: não inventar "1"
# --------------------------------------------------------------------
class TestNumeracaoAusente:
    def test_flac_sem_numeracao_da_api_nao_grava_as_tags(self, tmp_path):
        origem = _flac_minimo(tmp_path / "tmp.flac")
        item = _item()
        album = _album()
        for chave in ("track_number", "media_number"):
            item.pop(chave)
        for chave in ("tracks_count", "media_count"):
            album.pop(chave)

        metadata.tag_flac(
            origem,
            str(tmp_path),
            str(tmp_path / "final.flac"),
            item,
            album,
            istrack=False,
            em_image=False,
            settings=QobuzDLSettings(),
        )

        audio = FLAC(str(tmp_path / "final.flac"))
        for tag in ("TRACKNUMBER", "TRACKTOTAL", "DISCNUMBER", "DISCTOTAL"):
            assert tag not in audio

    def test_mp3_sem_total_grava_so_o_numero_e_sem_numero_nao_grava_frame(
        self, tmp_path
    ):
        origem = _mp3_minimo(tmp_path / "tmp.mp3")
        item = _item()
        album = _album()
        album.pop("tracks_count")
        item.pop("media_number")
        album.pop("media_count")

        metadata.tag_mp3(
            origem,
            str(tmp_path),
            str(tmp_path / "final.mp3"),
            item,
            album,
            istrack=False,
            settings=QobuzDLSettings(),
        )

        audio = id3.ID3(str(tmp_path / "final.mp3"))
        assert audio["TRCK"].text == ["3"]
        assert "TPOS" not in audio


# --------------------------------------------------------------------
# IDs do MusicBrainz
# --------------------------------------------------------------------
class TestIdsMusicBrainzNosArquivos:
    _IDS = {"track": "rec-1", "album": "rel-1", "artists": ["art-1", "art-2"]}

    def test_flac_grava_tags_vorbis_do_musicbrainz(self, tmp_path):
        origem = _flac_minimo(tmp_path / "tmp.flac")

        metadata.tag_flac(
            origem,
            str(tmp_path),
            str(tmp_path / "final.flac"),
            _item(),
            _album(),
            istrack=False,
            em_image=False,
            settings=QobuzDLSettings(),
            musicbrainz_ids=self._IDS,
        )

        audio = FLAC(str(tmp_path / "final.flac"))
        assert audio["MUSICBRAINZ_TRACKID"] == ["rec-1"]
        assert audio["MUSICBRAINZ_ALBUMID"] == ["rel-1"]
        assert audio["MUSICBRAINZ_ARTISTID"] == ["art-1", "art-2"]

    def test_mp3_grava_frames_no_padrao_do_picard(self, tmp_path):
        origem = _mp3_minimo(tmp_path / "tmp.mp3")

        metadata.tag_mp3(
            origem,
            str(tmp_path),
            str(tmp_path / "final.mp3"),
            _item(),
            _album(),
            istrack=False,
            settings=QobuzDLSettings(),
            musicbrainz_ids=self._IDS,
        )

        audio = id3.ID3(str(tmp_path / "final.mp3"))
        assert audio["UFID:http://musicbrainz.org"].data == b"rec-1"
        assert audio["TXXX:MusicBrainz Album Id"].text == ["rel-1"]
        # Sem multi_value_tags o arquivo é v2.3, que junta os dois IDs com "/".
        assert audio["TXXX:MusicBrainz Artist Id"].text == ["art-1/art-2"]

    def test_mp3_sem_ids_nao_grava_frames_musicbrainz(self, tmp_path):
        origem = _mp3_minimo(tmp_path / "tmp.mp3")

        metadata.tag_mp3(
            origem,
            str(tmp_path),
            str(tmp_path / "final.mp3"),
            _item(),
            _album(),
            istrack=False,
            settings=QobuzDLSettings(),
        )

        assert not id3.ID3(str(tmp_path / "final.mp3")).getall("UFID")
