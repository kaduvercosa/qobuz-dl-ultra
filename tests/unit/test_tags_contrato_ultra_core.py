"""Contrato da Fase 2 do núcleo compartilhado, pelo caminho do qobuz.

Um arquivo que veio do outro programa (tags TIDALTRACKID etc. e capa
embutida) retagueado por `tag_flac`/`tag_mp3` não perde as chaves do outro
vocabulário nem a capa: a escrita final é do `ultra_core.tags.gravar_tags`,
que preserva o que não está no dicionário de entrada. As tags do Qobuz e as
de link continuam sendo gravadas normalmente.
"""

import mutagen.id3 as id3
import pytest
from mutagen.flac import FLAC, Picture

from qobuz_dl import metadata
from qobuz_dl.settings import QobuzDLSettings

from .test_metadata_tagging import _album, _flac_minimo, _item, _mp3_minimo

pytestmark = pytest.mark.unit

CAPA = b"\xff\xd8\xff\xe0capa-do-outro-programa"


def test_flac_com_tags_tidal_e_capa_sobrevive_ao_retag_qobuz(tmp_path):
    origem = _flac_minimo(tmp_path / "faixa.flac")
    audio = FLAC(origem)
    audio["TIDALTRACKID"] = ["123456"]
    audio["TIDALALBUMID"] = ["7890"]
    audio["TIDALARTISTID"] = ["42"]
    audio["CHAVE_DESCONHECIDA"] = ["fica"]
    picture = Picture()
    picture.type = 3
    picture.mime = "image/jpeg"
    picture.desc = "cover"
    picture.data = CAPA
    audio.add_picture(picture)
    audio.save()

    metadata.tag_flac(
        origem,
        str(tmp_path),
        origem,
        _item(),
        _album(),
        istrack=False,
        em_image=False,
        settings=QobuzDLSettings(),
    )

    audio = FLAC(origem)
    # Vocabulário alheio e chave desconhecida intactos; capa preservada.
    assert audio["TIDALTRACKID"] == ["123456"]
    assert audio["TIDALALBUMID"] == ["7890"]
    assert audio["TIDALARTISTID"] == ["42"]
    assert audio["CHAVE_DESCONHECIDA"] == ["fica"]
    assert [p.data for p in audio.pictures] == [CAPA]
    # E o retag do Qobuz aconteceu de verdade.
    assert audio["TITLE"] == ["Faixa Teste"]
    assert audio["QOBUZTRACKID"] == ["555"]
    assert audio["QOBUZ_APP_TRACK_URL"] == ["https://open.qobuz.com/track/555"]


def test_mp3_com_tags_tidal_e_capa_sobrevive_ao_retag_qobuz(tmp_path):
    origem = _mp3_minimo(tmp_path / "faixa.mp3")
    audio = id3.ID3(origem)
    audio.add(id3.TXXX(encoding=3, desc="TIDALTRACKID", text=["123456"]))
    audio.add(id3.TXXX(encoding=3, desc="TIDALALBUMID", text=["7890"]))
    audio.add(id3.TXXX(encoding=3, desc="TIDALARTISTID", text=["42"]))
    audio.add(id3.APIC(encoding=3, mime="image/jpeg", type=3, desc="cover", data=CAPA))
    audio.save(origem, v2_version=3)

    metadata.tag_mp3(
        origem,
        str(tmp_path),
        origem,
        _item(),
        _album(),
        istrack=False,
        em_image=False,
        settings=QobuzDLSettings(),
    )

    audio = id3.ID3(origem)
    assert audio["TXXX:TIDALTRACKID"].text == ["123456"]
    assert audio["TXXX:TIDALALBUMID"].text == ["7890"]
    assert audio["TXXX:TIDALARTISTID"].text == ["42"]
    assert [frame.data for frame in audio.getall("APIC")] == [CAPA]
    assert audio["TIT2"].text == ["Faixa Teste"]
    assert audio["TXXX:QOBUZTRACKID"].text == ["555"]
    assert audio["WXXX:Qobuz app (faixa)"].url == "https://open.qobuz.com/track/555"


def test_download_entrega_tmp_e_o_arquivo_final_sai_tagueado(tmp_path):
    """O download chama tag_flac/tag_mp3 com `~tmp_XX.tmp` e nome final
    .flac/.mp3; o núcleo decide o formato pela extensão, então o caminho
    temporário precisa ser tratado sem quebrar esse fluxo."""
    origem_flac = _flac_minimo(tmp_path / "~tmp_01.tmp")
    final_flac = tmp_path / "faixa.flac"
    metadata.tag_flac(
        origem_flac,
        str(tmp_path),
        str(final_flac),
        _item(),
        _album(),
        istrack=False,
        settings=QobuzDLSettings(),
    )
    assert not (tmp_path / "~tmp_01.tmp").exists()
    assert FLAC(str(final_flac))["TITLE"] == ["Faixa Teste"]

    origem_mp3 = _mp3_minimo(tmp_path / "~tmp_02.tmp")
    final_mp3 = tmp_path / "faixa.mp3"
    metadata.tag_mp3(
        origem_mp3,
        str(tmp_path),
        str(final_mp3),
        _item(),
        _album(),
        istrack=False,
        settings=QobuzDLSettings(),
    )
    assert not (tmp_path / "~tmp_02.tmp").exists()
    assert id3.ID3(str(final_mp3))["TIT2"].text == ["Faixa Teste"]
