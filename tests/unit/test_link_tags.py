"""Tags de link: a URL pura de cada link do COMMENT, uma tag por link.

CONTEXTO: os links ficavam só no COMMENT ("Faixa Qobuz: https://..."), e muitos
players mostram só a primeira linha de um comentário com várias linhas, ou
cortam no meio; copiar levava junto o rótulo. Agora cada link também vai para
uma tag própria (FLAC: `QOBUZ_APP_TRACK_URL`...; MP3: frames `WXXX`), sempre
derivada do COMMENT. Os testes usam arquivos de verdade (FLAC mínimo escrito à
mão e MP3 só com cabeçalho ID3), sem depender do ffmpeg.
"""

import asyncio
import struct
from types import SimpleNamespace

import mutagen.id3 as id3
import pytest
from mutagen.flac import FLAC

from qobuz_dl import apple_links, inspector, link_tags, metadata, retro_tags
from qobuz_dl.settings import QobuzDLSettings

pytestmark = pytest.mark.unit

URL_APPLE_ALBUM = "https://music.apple.com/br/album/rare/1503587217"
URL_APPLE_FAIXA = f"{URL_APPLE_ALBUM}?i=1503587220"


def _album():
    return {
        "title": "Album Teste",
        "version": "",
        "artist": {"name": "Artista"},
        "genre": {"name": "Rock"},
        "genres_list": [],
        "release_date_original": "2024-05-01",
        "label": {"name": "Gravadora"},
        "upc": "1234567890123",
        "product_type": "album",
        "release_type": "album",
        "tracks_count": 10,
        "media_count": 1,
        "duration": 3000,
        "id": 999,
    }


def _item():
    return {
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


def _flac_minimo(caminho):
    """FLAC válido só com o bloco STREAMINFO (o mutagen abre e grava tags nele)."""
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
    return str(caminho)


def _mp3_minimo(caminho):
    id3.ID3().save(str(caminho))
    return str(caminho)


@pytest.fixture(autouse=True)
def _sem_registro_apple():
    apple_links.limpar_registro()
    yield
    apple_links.limpar_registro()


# ---------------------------------------------------------------------------
# Módulo puro
# ---------------------------------------------------------------------------
class TestUrlsDoComentario:
    def test_flac_uma_linha_por_link(self):
        comentario = (
            "Fonte: Qobuz\n"
            "Faixa Qobuz: https://open.qobuz.com/track/555\n"
            "Álbum Qobuz: https://open.qobuz.com/album/999\n"
            f"Faixa Apple Music: {URL_APPLE_FAIXA}\n"
            f"Álbum Apple Music: {URL_APPLE_ALBUM}"
        )
        assert link_tags.urls_do_comentario(comentario) == {
            "QOBUZ_APP_TRACK_URL": "https://open.qobuz.com/track/555",
            "QOBUZ_APP_ALBUM_URL": "https://open.qobuz.com/album/999",
            "APPLE_MUSIC_TRACK_URL": URL_APPLE_FAIXA,
            "APPLE_MUSIC_ALBUM_URL": URL_APPLE_ALBUM,
        }

    def test_mp3_de_uma_linha_separada_por_barra(self):
        comentario = (
            "Fonte: Qobuz | Faixa Qobuz: https://open.qobuz.com/track/555 | Capa: Qobuz"
        )
        assert link_tags.urls_do_comentario(comentario) == {
            "QOBUZ_APP_TRACK_URL": "https://open.qobuz.com/track/555"
        }

    def test_rotulo_sem_url_valida_e_ignorado(self):
        comentario = "Faixa Qobuz: ?\nÁlbum Qobuz: não é link\nFaixa Qobuz:"
        assert link_tags.urls_do_comentario(comentario) == {}

    @pytest.mark.parametrize("entrada", [None, "", [], 0])
    def test_entradas_vazias(self, entrada):
        assert link_tags.urls_do_comentario(entrada) == {}


# ---------------------------------------------------------------------------
# FLAC
# ---------------------------------------------------------------------------
class TestFlacComArquivoReal:
    def test_grava_a_url_pura_e_mantem_os_links_no_comment(self, tmp_path):
        arquivo = _flac_minimo(tmp_path / "a.flac")
        metadata.tag_flac(
            arquivo,
            str(tmp_path),
            arquivo,
            _item(),
            _album(),
            istrack=False,
            em_image=False,
            settings=QobuzDLSettings(),
        )
        audio = FLAC(arquivo)
        assert audio["QOBUZ_APP_TRACK_URL"] == ["https://open.qobuz.com/track/555"]
        assert audio["QOBUZ_APP_ALBUM_URL"] == ["https://open.qobuz.com/album/999"]
        assert "APPLE_MUSIC_TRACK_URL" not in audio
        comentario = "\n".join(audio["COMMENT"])
        assert "Faixa Qobuz: https://open.qobuz.com/track/555" in comentario

    def test_link_da_apple_vai_para_a_tag(self, tmp_path):
        arquivo = _flac_minimo(tmp_path / "a.flac")
        apple_links.guardar(
            999, 555, {"album_url": URL_APPLE_ALBUM, "track_url": URL_APPLE_FAIXA}
        )
        metadata.tag_flac(
            arquivo,
            str(tmp_path),
            arquivo,
            _item(),
            _album(),
            istrack=False,
            em_image=False,
            settings=QobuzDLSettings(),
        )
        audio = FLAC(arquivo)
        assert audio["APPLE_MUSIC_ALBUM_URL"] == [URL_APPLE_ALBUM]
        assert audio["APPLE_MUSIC_TRACK_URL"] == [URL_APPLE_FAIXA]

    def test_no_link_tags_nao_grava_nada_e_nao_mexe_no_comment(self, tmp_path):
        arquivo = _flac_minimo(tmp_path / "a.flac")
        metadata.tag_flac(
            arquivo,
            str(tmp_path),
            arquivo,
            _item(),
            _album(),
            istrack=False,
            em_image=False,
            settings=QobuzDLSettings(no_link_tags=True),
        )
        audio = FLAC(arquivo)
        assert not [k for k in audio if k.upper().endswith("_URL")]
        assert "Faixa Qobuz: https://open.qobuz.com/track/555" in "\n".join(
            audio["COMMENT"]
        )

    def test_retag_repetido_nao_duplica(self, tmp_path):
        arquivo = _flac_minimo(tmp_path / "a.flac")
        for _ in range(2):
            metadata.tag_flac(
                arquivo,
                str(tmp_path),
                arquivo,
                _item(),
                _album(),
                istrack=False,
                em_image=False,
                settings=QobuzDLSettings(),
            )
        assert FLAC(arquivo)["QOBUZ_APP_TRACK_URL"] == [
            "https://open.qobuz.com/track/555"
        ]

    def test_tag_de_link_que_saiu_do_comment_e_removida(self, tmp_path):
        # link errado é pior que link ausente: a tag acompanha o COMMENT
        arquivo = _flac_minimo(tmp_path / "a.flac")
        audio = FLAC(arquivo)
        audio["APPLE_MUSIC_TRACK_URL"] = "https://music.apple.com/br/album/velho/1?i=2"
        audio.save()
        metadata.tag_flac(
            arquivo,
            str(tmp_path),
            arquivo,
            _item(),
            _album(),
            istrack=False,
            em_image=False,
            settings=QobuzDLSettings(),
        )
        assert "APPLE_MUSIC_TRACK_URL" not in FLAC(arquivo)

    def test_tags_only_deriva_do_comment_que_o_arquivo_ja_tinha(self, tmp_path):
        arquivo = _flac_minimo(tmp_path / "a.flac")
        audio = FLAC(arquivo)
        audio["COMMENT"] = (
            "Fonte: Qobuz\n"
            f"Faixa Apple Music: {URL_APPLE_FAIXA}\n"
            f"Álbum Apple Music: {URL_APPLE_ALBUM}"
        )
        audio.save()
        metadata.tag_flac(
            arquivo,
            str(tmp_path),
            arquivo,
            _item(),
            _album(),
            istrack=False,
            em_image=False,
            settings=QobuzDLSettings(),
            include_service_links=False,
        )
        audio = FLAC(arquivo)
        assert audio["APPLE_MUSIC_TRACK_URL"] == [URL_APPLE_FAIXA]
        assert audio["APPLE_MUSIC_ALBUM_URL"] == [URL_APPLE_ALBUM]


class TestUpdateServiceLinksOnlyGravaAsTags:
    def test_arquivo_que_so_tinha_o_comment_ganha_as_tags_e_depois_nao_muda(
        self, tmp_path
    ):
        arquivo = _flac_minimo(tmp_path / "a.flac")
        audio = FLAC(arquivo)
        audio["COMMENT"] = (
            "Fonte: Qobuz\n"
            "Faixa Qobuz: https://open.qobuz.com/track/555\n"
            "Álbum Qobuz: https://open.qobuz.com/album/999"
        )
        audio.save()

        # O COMMENT já está certo: antes não gravava nada. Agora completa as tags.
        assert metadata.update_service_links_only(
            arquivo, {"id": 999}, {"id": 555}, settings=QobuzDLSettings()
        )
        assert FLAC(arquivo)["QOBUZ_APP_TRACK_URL"] == [
            "https://open.qobuz.com/track/555"
        ]
        assert not metadata.update_service_links_only(
            arquivo, {"id": 999}, {"id": 555}, settings=QobuzDLSettings()
        )

    def test_com_no_link_tags_continua_sem_mexer_quando_o_comment_esta_certo(
        self, tmp_path
    ):
        arquivo = _flac_minimo(tmp_path / "a.flac")
        audio = FLAC(arquivo)
        audio["COMMENT"] = (
            "Faixa Qobuz: https://open.qobuz.com/track/555\n"
            "Álbum Qobuz: https://open.qobuz.com/album/999"
        )
        audio.save()
        assert not metadata.update_service_links_only(
            arquivo,
            {"id": 999},
            {"id": 555},
            settings=QobuzDLSettings(no_link_tags=True),
        )


# ---------------------------------------------------------------------------
# MP3
# ---------------------------------------------------------------------------
class TestMp3ComArquivoReal:
    def _wxxx(self, arquivo):
        return {f.desc: f.url for f in id3.ID3(arquivo).getall("WXXX")}

    def test_grava_um_frame_wxxx_por_link(self, tmp_path):
        arquivo = _mp3_minimo(tmp_path / "a.mp3")
        metadata.tag_mp3(
            arquivo,
            str(tmp_path),
            arquivo,
            _item(),
            _album(),
            istrack=False,
            em_image=False,
            settings=QobuzDLSettings(),
        )
        assert self._wxxx(arquivo) == {
            "Qobuz app (faixa)": "https://open.qobuz.com/track/555",
            "Qobuz app (álbum)": "https://open.qobuz.com/album/999",
        }

    def test_retag_repetido_nao_duplica_frames(self, tmp_path):
        arquivo = _mp3_minimo(tmp_path / "a.mp3")
        for _ in range(3):
            metadata.tag_mp3(
                arquivo,
                str(tmp_path),
                arquivo,
                _item(),
                _album(),
                istrack=False,
                em_image=False,
                settings=QobuzDLSettings(),
            )
        assert len(id3.ID3(arquivo).getall("WXXX")) == 2

    def test_no_link_tags_nao_grava_frames(self, tmp_path):
        arquivo = _mp3_minimo(tmp_path / "a.mp3")
        metadata.tag_mp3(
            arquivo,
            str(tmp_path),
            arquivo,
            _item(),
            _album(),
            istrack=False,
            em_image=False,
            settings=QobuzDLSettings(no_link_tags=True),
        )
        assert id3.ID3(arquivo).getall("WXXX") == []

    def test_frame_de_link_que_saiu_do_comment_e_removido(self, tmp_path):
        arquivo = _mp3_minimo(tmp_path / "a.mp3")
        audio = id3.ID3(arquivo)
        audio.add(
            id3.WXXX(encoding=3, desc="Apple Music (faixa)", url="https://x.com/velho")
        )
        audio.save(arquivo)
        metadata.tag_mp3(
            arquivo,
            str(tmp_path),
            arquivo,
            _item(),
            _album(),
            istrack=False,
            em_image=False,
            settings=QobuzDLSettings(),
        )
        assert "Apple Music (faixa)" not in self._wxxx(arquivo)

    def test_snapshot_mostra_a_url_e_nao_o_repr_do_frame(self, tmp_path):
        arquivo = _mp3_minimo(tmp_path / "a.mp3")
        metadata.tag_mp3(
            arquivo,
            str(tmp_path),
            arquivo,
            _item(),
            _album(),
            istrack=False,
            em_image=False,
            settings=QobuzDLSettings(),
        )
        texto = retro_tags.snapshot_tags(arquivo)["text"]
        assert texto["WXXX:Qobuz app (faixa)"] == ["https://open.qobuz.com/track/555"]


# ---------------------------------------------------------------------------
# Link do artista
# ---------------------------------------------------------------------------
class TestLinkDoArtista:
    def test_linha_do_artista_vem_depois_da_faixa_e_do_album(self):
        assert metadata._linhas_links_qobuz(555, 999, 77) == [
            "Faixa Qobuz: https://open.qobuz.com/track/555",
            "Álbum Qobuz: https://open.qobuz.com/album/999",
            "Artista Qobuz: https://open.qobuz.com/artist/77",
        ]

    def test_sem_id_do_artista_nao_gera_a_linha(self):
        assert len(metadata._linhas_links_qobuz(555, 999)) == 2
        assert len(metadata._linhas_links_qobuz(555, 999, "?")) == 2

    def test_id_do_artista_prefere_o_do_album_e_cai_para_o_da_faixa(self):
        assert (
            metadata._id_do_artista({"artist": {"id": 1}}, {"performer": {"id": 2}})
            == 1
        )
        assert metadata._id_do_artista({"artist": {}}, {"performer": {"id": 2}}) == 2
        assert metadata._id_do_artista(None, None) is None

    def test_flac_grava_a_tag_do_artista(self, tmp_path):
        arquivo = _flac_minimo(tmp_path / "a.flac")
        album = _album()
        album["artist"] = {"name": "Artista", "id": 77}
        metadata.tag_flac(
            arquivo,
            str(tmp_path),
            arquivo,
            _item(),
            album,
            istrack=False,
            em_image=False,
            settings=QobuzDLSettings(),
        )
        audio = FLAC(arquivo)
        assert audio["QOBUZ_APP_ARTIST_URL"] == ["https://open.qobuz.com/artist/77"]
        assert "Artista Qobuz: https://open.qobuz.com/artist/77" in "\n".join(
            audio["COMMENT"]
        )

    def test_mp3_grava_o_frame_do_artista(self, tmp_path):
        arquivo = _mp3_minimo(tmp_path / "a.mp3")
        album = _album()
        album["artist"] = {"name": "Artista", "id": 77}
        metadata.tag_mp3(
            arquivo,
            str(tmp_path),
            arquivo,
            _item(),
            album,
            istrack=False,
            em_image=False,
            settings=QobuzDLSettings(),
        )
        frames = {f.desc: f.url for f in id3.ID3(arquivo).getall("WXXX")}
        assert frames["Qobuz app (artista)"] == "https://open.qobuz.com/artist/77"

    def test_arquivo_antigo_ganha_a_linha_e_a_tag_do_artista(self, tmp_path):
        arquivo = _flac_minimo(tmp_path / "a.flac")
        audio = FLAC(arquivo)
        audio["COMMENT"] = (
            "Faixa Qobuz: https://open.qobuz.com/track/555\n"
            "Álbum Qobuz: https://open.qobuz.com/album/999"
        )
        audio.save()
        album = {"id": 999, "artist": {"id": 77}}
        assert metadata.update_service_links_only(
            arquivo, album, {"id": 555}, settings=QobuzDLSettings()
        )
        audio = FLAC(arquivo)
        assert audio["QOBUZ_APP_ARTIST_URL"] == ["https://open.qobuz.com/artist/77"]
        assert "Artista Qobuz: https://open.qobuz.com/artist/77" in "\n".join(
            audio["COMMENT"]
        )

    def test_atualizar_links_sem_id_do_artista_mantem_a_linha_antiga(self, tmp_path):
        arquivo = _flac_minimo(tmp_path / "a.flac")
        audio = FLAC(arquivo)
        audio["COMMENT"] = (
            "Faixa Qobuz: https://open.qobuz.com/track/555\n"
            "Artista Qobuz: https://open.qobuz.com/artist/77"
        )
        audio.save()
        metadata.update_service_links_only(
            arquivo, {"id": 999}, {"id": 555}, settings=QobuzDLSettings()
        )
        assert "Artista Qobuz: https://open.qobuz.com/artist/77" in "\n".join(
            FLAC(arquivo)["COMMENT"]
        )


# ---------------------------------------------------------------------------
# inspect: grupo LINKS e --abrir
# ---------------------------------------------------------------------------
def _flac_com_links(tmp_path, **extra):
    arquivo = _flac_minimo(tmp_path / "a.flac")
    audio = FLAC(arquivo)
    audio["QOBUZ_APP_TRACK_URL"] = "https://open.qobuz.com/track/555"
    audio["APPLE_MUSIC_ALBUM_URL"] = URL_APPLE_ALBUM
    for k, v in extra.items():
        audio[k] = v
    audio.save()
    return arquivo


class TestInspectLinks:
    def test_chaves_dos_links_sao_reconhecidas_em_flac_e_mp3(self):
        from qobuz_dl import inspect_data as d

        assert d._chave_canonica("QOBUZ_APP_TRACK_URL") == "link_qobuz_faixa"
        assert d._chave_canonica("WXXX:Qobuz app (artista)") == "link_qobuz_artista"
        assert d._chave_canonica("WXXX:Apple Music (álbum)") == "link_apple_album"

    def test_relatorio_tem_o_grupo_links_com_as_urls_inteiras(self, tmp_path):
        from qobuz_dl import inspect_data as d

        arquivo = _flac_com_links(tmp_path)
        grupos = dict(d.ler_arquivo(arquivo)["grupos"])
        links = dict(grupos["🔗 LINKS"])
        assert links["Faixa no Qobuz"] == "https://open.qobuz.com/track/555"
        assert links["Álbum na Apple Music"] == URL_APPLE_ALBUM
        # as tags de link não aparecem também em "Outras tags"
        assert not any(
            t.startswith("📝 OUTRAS") and "QOBUZ_APP" in str(v)
            for t, v in grupos.items()
        )

    def test_grupo_links_aparece_no_mp3(self, tmp_path):
        from qobuz_dl import inspect_data as d

        arquivo = _mp3_minimo(tmp_path / "a.mp3")
        audio = id3.ID3(arquivo)
        audio.add(
            id3.WXXX(
                encoding=3,
                desc="Qobuz app (faixa)",
                url="https://open.qobuz.com/track/9",
            )
        )
        audio.save(arquivo)
        # MP3 sem quadros de áudio não abre no `File()` do mutagen; o que importa
        # aqui é a leitura dos frames ID3, que `_tags_brutas` faz direto.
        audio_falso = SimpleNamespace(tags=id3.ID3(arquivo))
        tags = d._fundir(d._tags_brutas(audio_falso))
        grupos = dict(d.agrupar_tags(d._campos(tags), tags))
        assert dict(grupos["🔗 LINKS"]) == {
            "Faixa no Qobuz": "https://open.qobuz.com/track/9"
        }
        assert not any(t.startswith("📝 OUTRAS") for t in grupos)

    def test_link_do_arquivo_usa_a_tag_e_cai_para_o_comment(self):
        from qobuz_dl import inspect_data as d

        com_tag = {"link_qobuz_faixa": "https://open.qobuz.com/track/1"}
        assert d.link_do_arquivo(com_tag, "qobuz") == "https://open.qobuz.com/track/1"
        so_comment = {
            "comentario": "Fonte: Qobuz\nÁlbum Qobuz: https://open.qobuz.com/album/2"
        }
        assert (
            d.link_do_arquivo(so_comment, "album") == "https://open.qobuz.com/album/2"
        )
        assert d.link_do_arquivo({}, "apple") == ""
        assert d.link_do_arquivo(com_tag, "inexistente") == ""


class TestAbrirLink:
    def test_abre_o_link_pedido(self, tmp_path):
        arquivo = _flac_com_links(tmp_path)
        abertos = []
        codigo = inspector.abrir_link_do_arquivo(
            arquivo, "qobuz", abridor=lambda u: abertos.append(u) or True
        )
        assert codigo == 0
        assert abertos == ["https://open.qobuz.com/track/555"]

    def test_arquivo_sem_o_link_avisa_e_nao_abre(self, tmp_path):
        arquivo = _flac_com_links(tmp_path)
        abertos = []
        codigo = inspector.abrir_link_do_arquivo(
            arquivo, "artista", abridor=lambda u: abertos.append(u) or True
        )
        assert codigo == 1 and abertos == []

    def test_falha_do_app_devolve_1(self, tmp_path):
        arquivo = _flac_com_links(tmp_path)
        assert (
            inspector.abrir_link_do_arquivo(arquivo, "qobuz", abridor=lambda u: False)
            == 1
        )

    def test_pasta_ou_arquivo_inexistente_devolve_1(self, tmp_path):
        assert (
            inspector.abrir_link_do_arquivo(
                str(tmp_path), "qobuz", abridor=lambda u: True
            )
            == 1
        )
        assert inspector.abrir_link_do_arquivo(str(tmp_path / "x.flac"), "qobuz") == 1

    def test_run_inspector_com_abrir_nao_abre_o_navegador_de_arquivos(
        self, tmp_path, monkeypatch
    ):
        arquivo = _flac_com_links(tmp_path)
        abertos = []
        monkeypatch.setattr(link_tags, "abrir_url", lambda u: abertos.append(u) or True)
        assert asyncio.run(inspector.run_inspector(arquivo, abrir="album")) == 1
        assert asyncio.run(inspector.run_inspector(arquivo, abrir="qobuz")) == 0
        assert abertos == ["https://open.qobuz.com/track/555"]

    def test_o_parser_aceita_so_destinos_conhecidos(self):
        from qobuz_dl.commands import qobuz_dl_args

        parser = qobuz_dl_args()
        assert (
            parser.parse_args(["inspect", "a.flac", "--abrir", "apple"]).abrir
            == "apple"
        )
        assert parser.parse_args(["inspect", "a.flac"]).abrir is None
        with pytest.raises(SystemExit):
            parser.parse_args(["inspect", "a.flac", "--abrir", "youtube"])


class TestLinksSemQuebraNoRelatorio:
    """Regressão: o relatório do `inspect` quebrava a URL na largura da caixa e,
    ao copiar, vinha só um pedaço. Os links saem fora de caixa, inteiros."""

    URL_LONGA = (
        "https://music.apple.com/br/album/voc%C3%AA-pode-ir-al%C3%A9m-feat-fye/"
        "1792341554?i=1792341555"
    )

    def _saida(self, tmp_path, capsys, monkeypatch, colunas="60"):
        from qobuz_dl import inspect_data

        monkeypatch.setenv("COLUMNS", colunas)
        arquivo = _flac_com_links(
            tmp_path,
            APPLE_MUSIC_TRACK_URL=self.URL_LONGA,
            **{"QOBUZ ALBUM URL": "https://www.qobuz.com/album/" + "x" * 70 + "/abc"},
        )
        inspector._mostrar_detalhes(inspect_data.ler_arquivo(arquivo))
        return capsys.readouterr().out.splitlines()

    def test_cada_url_sai_inteira_numa_linha_so(self, tmp_path, capsys, monkeypatch):
        linhas = self._saida(tmp_path, capsys, monkeypatch)
        assert self.URL_LONGA in linhas
        assert "https://open.qobuz.com/track/555" in linhas
        longa = next(
            ln for ln in linhas if ln.startswith("https://www.qobuz.com/album/")
        )
        assert longa.endswith("/abc") and len(longa) > 60

    def test_a_url_nao_fica_dentro_de_uma_caixa(self, tmp_path, capsys, monkeypatch):
        linhas = self._saida(tmp_path, capsys, monkeypatch)
        com_url = [ln for ln in linhas if "https://" in ln]
        assert com_url and not any(ch in ln for ln in com_url for ch in "│┃|")

    def test_urls_soltas_de_outros_grupos_tambem_saem_da_caixa(
        self, tmp_path, capsys, monkeypatch
    ):
        # a "URL do álbum" (grupo IDs do Qobuz) também não pode ser quebrada
        linhas = self._saida(tmp_path, capsys, monkeypatch)
        assert not any("│" in ln and "URL DO ÁLBUM" in ln.upper() for ln in linhas)
        assert any(ln.startswith("https://www.qobuz.com/album/") for ln in linhas)

    def test_o_resto_do_relatorio_continua_em_caixas(
        self, tmp_path, capsys, monkeypatch
    ):
        linhas = self._saida(tmp_path, capsys, monkeypatch)
        assert any("INSPETOR DE ÁUDIO" in ln for ln in linhas)
        assert any("CAPAS EMBUTIDAS" in ln and "╭" in ln for ln in linhas)
