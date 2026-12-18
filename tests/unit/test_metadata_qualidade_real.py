"""O comentário do arquivo mostra a qualidade REAL baixada, não o máximo.

`maximum_bit_depth`/`maximum_sampling_rate` são o máximo que a faixa tem no
catálogo do Qobuz. Baixando em qualidade 5 (MP3) ou 6 (FLAC 16/44.1), o
comentário não pode dizer 24/96. Arquivos reais mínimos, como em
test_metadata_tagging.py (bits/taxa vão no STREAMINFO do FLAC).
"""

from types import SimpleNamespace

import mutagen.id3 as id3
import pytest
from mutagen.flac import FLAC

import qobuz_dl.metadata as metadata
from qobuz_dl.settings import QobuzDLSettings

from .test_metadata_tagging import _flac_minimo, _mp3_minimo

pytestmark = pytest.mark.unit


def _album():
    return {
        "title": "Album Teste",
        "version": "",
        "artist": {"name": "Artista"},
        "genre": {"name": "Rock"},
        "genres_list": [],
        "release_date_original": "2024-05-01",
        "tracks_count": 10,
        "media_count": 1,
        "duration": 3000,
        "id": 999,
    }


def _item(**overrides):
    base = {
        "title": "Faixa Teste",
        "version": "",
        "performer": {"name": "Artista"},
        "performers": "Artista, MainArtist",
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


def _comentario_flac(tmp_path, bits=16, rate=44100, comentario_antigo=None):
    origem = _flac_minimo(tmp_path / "tmp.flac", bits=bits, rate=rate)
    if comentario_antigo:
        audio = FLAC(origem)
        audio["COMMENT"] = [comentario_antigo]
        audio.save()
    metadata.tag_flac(
        origem,
        str(tmp_path),
        str(tmp_path / "final.flac"),
        _item(),
        _album(),
        istrack=False,
        em_image=False,
        settings=QobuzDLSettings(),
    )
    return FLAC(str(tmp_path / "final.flac"))["COMMENT"][0]


def _comentario_mp3(monkeypatch, tmp_path, kbps):
    monkeypatch.setattr(metadata, "_mp3_real_bitrate_kbps", lambda filename: kbps)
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
    comm = id3.ID3(str(tmp_path / "final.mp3")).getall("COMM")
    return "\n".join("\n".join(str(parte) for parte in f.text) for f in comm)


class TestFlacQualidadeReal:
    def test_baixado_abaixo_do_maximo_mostra_real_e_maximo(self, tmp_path):
        comentario = _comentario_flac(tmp_path, bits=16, rate=44100)
        assert "Qualidade: FLAC 16-bit / 44,1 kHz / Estéreo" in comentario
        assert "44.1" not in comentario
        assert "Máx. no Qobuz: 24-bit / 96 kHz" in comentario
        assert "Qualidade: FLAC 24-bit" not in comentario

    def test_baixado_no_maximo_nao_repete_a_linha_de_maximo(self, tmp_path):
        comentario = _comentario_flac(tmp_path, bits=24, rate=96000)
        assert "Qualidade: FLAC 24-bit / 96 kHz / Estéreo" in comentario
        assert "Máx. no Qobuz" not in comentario

    def test_sem_leitura_do_arquivo_nao_afirma_catalogo_como_real(
        self, monkeypatch, tmp_path
    ):
        # Sem leitura confiável do arquivo: qualidade desconhecida,
        # com o máximo do catálogo rotulado à parte -- nunca o
        # catálogo disfarçado de qualidade entregue.
        monkeypatch.setattr(metadata, "_flac_real_quality", lambda audio: (None, None))
        comentario = _comentario_flac(tmp_path)
        assert "Qualidade: qualidade desconhecida / Estéreo" in comentario
        assert "Máx. no Qobuz: 24-bit / 96 kHz" in comentario
        assert "Qualidade: FLAC 24-bit" not in comentario

    def test_sem_leitura_preserva_qualidade_real_ja_gravada(
        self, monkeypatch, tmp_path
    ):
        # Regra de preservação: probe falhando não apaga a qualidade
        # real que já estava no COMMENT.
        monkeypatch.setattr(metadata, "_flac_real_quality", lambda audio: (None, None))
        comentario = _comentario_flac(
            tmp_path,
            comentario_antigo="Fonte: Qobuz\nQualidade: FLAC 24-bit / 96 kHz / Estéreo",
        )
        assert "Qualidade: FLAC 24-bit / 96 kHz / Estéreo" in comentario
        assert "desconhecida" not in comentario


class TestMp3QualidadeReal:
    def test_mp3_mostra_bitrate_real_e_maximo_do_qobuz(self, monkeypatch, tmp_path):
        comentario = _comentario_mp3(monkeypatch, tmp_path, 320)
        esperado = "Qualidade: MP3 320 kbps / Estéreo\nMáx. no Qobuz: 24-bit / 96 kHz"
        assert esperado in comentario
        assert "24b/96kHz" not in comentario

    def test_mp3_sem_leitura_nao_afirma_catalogo_como_real(self, monkeypatch, tmp_path):
        comentario = _comentario_mp3(monkeypatch, tmp_path, None)
        # Sem bitrate real: desconhecida + máximo rotulado, nunca
        # "24b/96kHz" como se fosse o MP3 entregue.
        assert "Qualidade: MP3 · qualidade desconhecida / Estéreo" in comentario
        assert "Máx. no Qobuz: 24-bit / 96 kHz" in comentario
        assert "24b/96kHz" not in comentario

    def test_comentario_do_mp3_tem_uma_linha_por_item(self, monkeypatch, tmp_path):
        comentario = _comentario_mp3(monkeypatch, tmp_path, 320)
        linhas = comentario.splitlines()
        assert linhas[0] == "Fonte: Qobuz"
        assert " | " not in comentario
        for rotulo in ("Duração:", "Tipo:", "Lançamento:", "Trk ID: 555"):
            assert sum(1 for linha in linhas if linha.startswith(rotulo)) == 1
        assert "Tipo: Album" in linhas


class TestHelpers:
    def test_khz_label(self):
        assert metadata._khz_label(96.0) == "96"
        assert metadata._khz_label(44.1) == "44,1"
        assert metadata._khz_label(None) == "None"

    def test_flac_real_quality_sem_info_devolve_none(self):
        assert metadata._flac_real_quality(SimpleNamespace()) == (None, None)

    def test_same_quality_sem_dado_confiavel_nao_inventa_maximo(self):
        assert metadata._same_quality(16, 44.1, None, None) is True
        assert metadata._same_quality(16, 44.1, 24, 96) is False
        assert metadata._same_quality(24, 96.0, 24, 96) is True

    def test_mp3_real_bitrate_arquivo_inexistente(self, tmp_path):
        arquivo = tmp_path / "nao_existe.mp3"
        assert metadata._mp3_real_bitrate_kbps(str(arquivo)) is None


class TestLinksQobuzNoComentario:
    def test_flac_tem_link_da_faixa_e_do_album(self, tmp_path):
        comentario = _comentario_flac(tmp_path)
        linhas = comentario.splitlines()
        assert "Trk ID: 555" in linhas
        assert "Faixa Qobuz: https://open.qobuz.com/track/555" in linhas
        assert "Álbum Qobuz: https://open.qobuz.com/album/999" in linhas

    def test_mp3_tem_link_da_faixa_e_do_album(self, monkeypatch, tmp_path):
        comentario = _comentario_mp3(monkeypatch, tmp_path, 320)
        linhas = comentario.splitlines()
        assert "Trk ID: 555" in linhas
        assert "Faixa Qobuz: https://open.qobuz.com/track/555" in linhas
        assert "Álbum Qobuz: https://open.qobuz.com/album/999" in linhas
        assert " | " not in comentario

    def test_links_vem_logo_depois_do_trk_id(self, monkeypatch, tmp_path):
        linhas = _comentario_mp3(monkeypatch, tmp_path, 320).splitlines()
        i = linhas.index("Trk ID: 555")
        assert linhas[i + 1].startswith("Faixa Qobuz: ")
        assert linhas[i + 2].startswith("Álbum Qobuz: ")

    def test_helper_sem_id_nao_gera_a_linha(self):
        assert metadata._linhas_links_qobuz("?", None) == []
        assert metadata._linhas_links_qobuz(555, "") == [
            "Faixa Qobuz: https://open.qobuz.com/track/555"
        ]
        assert metadata._linhas_links_qobuz(None, "abc123") == [
            "Álbum Qobuz: https://open.qobuz.com/album/abc123"
        ]


class TestLinksAppleMusicNoComentario:
    ALBUM = "https://music.apple.com/br/album/rare/1503587217"
    FAIXA = ALBUM + "?i=1503587220"

    @pytest.fixture(autouse=True)
    def _registro_limpo(self):
        from qobuz_dl import apple_links

        apple_links.limpar_registro()
        yield
        apple_links.limpar_registro()

    def _registrar(self):
        from qobuz_dl import apple_links

        apple_links.guardar(
            999, 555, {"album_url": self.ALBUM, "track_url": self.FAIXA}
        )

    def _confere(self, comentario):
        linhas = comentario.splitlines()
        i = linhas.index("Álbum Qobuz: https://open.qobuz.com/album/999")
        assert linhas[i + 1] == f"Faixa Apple Music: {self.FAIXA}"
        assert linhas[i + 2] == f"Álbum Apple Music: {self.ALBUM}"

    def test_flac_tem_os_links_da_apple_abaixo_dos_do_qobuz(self, tmp_path):
        self._registrar()
        self._confere(_comentario_flac(tmp_path))

    def test_mp3_tem_os_links_da_apple_abaixo_dos_do_qobuz(self, monkeypatch, tmp_path):
        self._registrar()
        self._confere(_comentario_mp3(monkeypatch, tmp_path, 320))

    def test_sem_busca_na_apple_nao_ha_linhas(self, tmp_path):
        comentario = _comentario_flac(tmp_path)
        assert "Apple Music" not in comentario

    def test_sem_busca_na_apple_mantem_as_linhas_que_o_arquivo_ja_tinha(self, tmp_path):
        antigo = (
            "Fonte: Qobuz\n"
            f"Faixa Apple Music: {self.FAIXA}\n"
            f"Álbum Apple Music: {self.ALBUM}"
        )
        linhas = _comentario_flac(tmp_path, comentario_antigo=antigo).splitlines()
        assert f"Faixa Apple Music: {self.FAIXA}" in linhas
        assert f"Álbum Apple Music: {self.ALBUM}" in linhas
