"""Regressões do devin-ai nos PRs #89 (retroativo de letras) e #90 (pasta).

#89: candidata rejeitada no retroativo não pode ficar embutida em MP3 só
com ID3v1 nem em FLAC com prefixo ID3, e a reversão não pode apagar a
tradução compartilhada por FLAC+MP3 no mesmo ``.lrc``.
#90: álbuns homônimos (mesmo título e 1º artista, IDs diferentes) não
podem compartilhar a pasta -- o segundo ganha destino com sufixo de ID.
"""

import os
import struct
from types import SimpleNamespace

import pytest

from qobuz_dl import retro_tagger as rt
from qobuz_dl import sentinel as sn
from qobuz_dl import tags_journal as tj
from qobuz_dl.downloads.downloader import (
    _com_sufixo_homonimo,
    _identidade_album_da_pasta,
    _resolver_destino_album,
)

pytestmark = pytest.mark.unit

AUDIO = b"\xff\xfb\x90\x00" + bytes(range(256)) * 4


def _syncsafe(n):
    return bytes([(n >> 21) & 0x7F, (n >> 14) & 0x7F, (n >> 7) & 0x7F, n & 0x7F])


def _id3v2_com_letra(texto=b"letra rejeitada"):
    frames = (
        b"USLT\x00\x00\x00" + bytes([len(texto) + 4]) + b"\x00\x00\x03eng\x00" + texto
    )
    return b"ID3\x04\x00\x00" + _syncsafe(len(frames)) + frames


def _mp3_so_id3v1():
    id3v1 = (
        b"TAG"
        + b"Faixa".ljust(30, b"\x00")
        + b"Artista".ljust(30, b"\x00")
        + b"Album".ljust(30, b"\x00")
        + b"2026"
        + b"Trk ID: 123".ljust(28, b"\x00")
        + bytes([0, 1, 255])
    )
    assert len(id3v1) == 128
    return AUDIO + id3v1


def _flac_minimo(comentario=b"COMMENT=Trk ID: 123"):
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    blocks = [(0, info), (4, comentario)]
    return tj._join_flac_blocks(blocks) + AUDIO


def _estado_automatica():
    return {
        "has_lyrics": True,
        "is_bilingual": True,
        "is_synced": True,
        "source": "LrcRed",
        "content": "[00:01.00]hello\n[00:01.00]ola\n",
        "lrc_exists": True,
        "language": "en+pt",
        "translation_kind": "automatica",
    }


class _EngineQueGrava:
    """Motor falso: grava a candidata (letra + .lrc) como o motor real."""

    instancias = []

    def __init__(self, *args, **kwargs):
        self.chamadas = []
        _EngineQueGrava.instancias.append(self)

    def fetch_and_inject(self, **kwargs):
        self.chamadas.append(kwargs)
        caminho = kwargs["file_path"]
        lrc = os.path.splitext(caminho)[0] + ".lrc"
        if caminho.lower().endswith(".mp3"):
            # Como o mutagen: cria um ID3v2 novo no início do MP3.
            with open(caminho, "rb") as handle:
                original = handle.read()
            with open(caminho, "wb") as handle:
                handle.write(_id3v2_com_letra() + original)
            with open(lrc, "w", encoding="utf-8") as handle:
                handle.write("[00:01.00]so original\n")
            return {
                "success": True,
                "bilingual": False,
                "language": "en",
                "translation_kind": "nenhuma",
                "synchronized": True,
            }
        # FLAC: regrava os blocos (sem o prefixo ID3) com a letra nova.
        with open(caminho, "wb") as handle:
            handle.write(_flac_minimo(b"LYRICS=letra rejeitada"))
        with open(lrc, "w", encoding="utf-8") as handle:
            handle.write("[00:01.00]so original\n")
        return {
            "success": True,
            "bilingual": False,
            "language": "en",
            "translation_kind": "nenhuma",
            "synchronized": True,
        }

    def close(self):
        pass


@pytest.fixture
def ambiente_retro(tmp_path, monkeypatch):
    _EngineQueGrava.instancias = []
    monkeypatch.setattr(rt.ui, "emit", lambda texto="", end="\n": None)
    monkeypatch.setattr(rt, "LyricsEngine", _EngineQueGrava)
    monkeypatch.setattr(rt, "extract_track_id", lambda p: "123")
    monkeypatch.setattr(
        rt, "inspect_existing_lyrics", lambda p, *_a: _estado_automatica()
    )

    async def sem_qobuz(cli, tid, language=None):
        return None

    monkeypatch.setattr(rt, "fetch_qobuz_lyrics_raw", sem_qobuz)

    async def rodar():
        settings = SimpleNamespace(
            lyrics_translation_lang="pt",
            lrc_files=True,
            embed_lyrics=True,
            max_workers=3,
        )
        await rt.process_retroactive_lyrics_async(
            str(tmp_path), SimpleNamespace(), settings=settings
        )

    return rodar


async def test_rejeitada_nao_fica_em_mp3_so_com_id3v1(
    tmp_path, ambiente_retro, monkeypatch
):
    # Isola o rollback da candidata: este caso não executa normalização local
    # (coberta separadamente), então a rejeição não deve criar um ID3v2.
    monkeypatch.setattr(rt, "_aplicar_derivados_sem_trava", lambda *a, **k: (False, ""))
    caminho = tmp_path / "Faixa.mp3"
    original = _mp3_so_id3v1()
    caminho.write_bytes(original)
    lrc_original = "[00:01.00]hello\n[00:01.00]ola\n"
    (tmp_path / "Faixa.lrc").write_text(lrc_original, encoding="utf-8")
    # Este caso isola a reversão da candidata; derivação local de um
    # sidecar para o destino embutido é exercitada separadamente.
    monkeypatch.setattr(rt, "_aplicar_derivados_da_letra", lambda *a, **k: (False, ""))

    await ambiente_retro()

    # A candidata monolíngue foi recusada (automática só sai por humana):
    # nem o ID3v2 criado nem o .lrc novo podem sobrar.
    assert caminho.read_bytes() == original
    assert (tmp_path / "Faixa.lrc").read_text(encoding="utf-8") == lrc_original


async def test_rejeitada_nao_fica_em_flac_com_prefixo_id3(
    tmp_path, ambiente_retro, monkeypatch
):
    caminho = tmp_path / "Faixa.flac"
    prefixo = _id3v2_com_letra(b"Trk ID: 123")
    original = prefixo + _flac_minimo()
    caminho.write_bytes(original)
    lrc_original = "[00:01.00]hello\n[00:01.00]ola\n"
    (tmp_path / "Faixa.lrc").write_text(lrc_original, encoding="utf-8")
    monkeypatch.setattr(rt, "_aplicar_derivados_da_letra", lambda *a, **k: (False, ""))

    await ambiente_retro()

    assert caminho.read_bytes() == original
    assert (tmp_path / "Faixa.lrc").read_text(encoding="utf-8") == lrc_original


def test_trava_do_lrc_e_a_mesma_para_flac_e_mp3(tmp_path):
    flac = str(tmp_path / "Faixa.flac")
    mp3 = str(tmp_path / "Faixa.mp3")
    outra = str(tmp_path / "Outra.flac")
    assert rt._trava_do_lrc(flac) is rt._trava_do_lrc(mp3)
    assert rt._trava_do_lrc(flac) is not rt._trava_do_lrc(outra)


async def test_reversao_nao_apaga_traducao_compartilhada(tmp_path, monkeypatch):
    """FLAC rejeitado + MP3 aceito no mesmo .lrc: a humana do MP3 fica."""
    _EngineQueGrava.instancias = []

    class _EngineMista(_EngineQueGrava):
        def fetch_and_inject(self, **kwargs):
            caminho = kwargs["file_path"]
            lrc = os.path.splitext(caminho)[0] + ".lrc"
            if caminho.lower().endswith(".mp3"):
                with open(lrc, "w", encoding="utf-8") as handle:
                    handle.write("[00:01.00]hello\n[00:01.00]ola humana\n")
                return {
                    "success": True,
                    "bilingual": True,
                    "language": "en+pt",
                    "translation_kind": "humana",
                    "synchronized": True,
                }
            return super().fetch_and_inject(**kwargs)

    monkeypatch.setattr(rt.ui, "emit", lambda texto="", end="\n": None)
    monkeypatch.setattr(rt, "LyricsEngine", _EngineMista)
    monkeypatch.setattr(rt, "extract_track_id", lambda p: "123")
    monkeypatch.setattr(
        rt, "inspect_existing_lyrics", lambda p, *_a: _estado_automatica()
    )

    async def sem_qobuz(cli, tid, language=None):
        return None

    monkeypatch.setattr(rt, "fetch_qobuz_lyrics_raw", sem_qobuz)

    (tmp_path / "Faixa.flac").write_bytes(_flac_minimo())
    (tmp_path / "Faixa.mp3").write_bytes(_mp3_so_id3v1())
    (tmp_path / "Faixa.lrc").write_text(
        "[00:01.00]hello\n[00:01.00]ola automatica\n", encoding="utf-8"
    )

    settings = SimpleNamespace(
        lyrics_translation_lang="pt",
        lrc_files=True,
        embed_lyrics=True,
        max_workers=3,
    )
    await rt.process_retroactive_lyrics_async(
        str(tmp_path), SimpleNamespace(), settings=settings
    )

    assert "ola humana" in (tmp_path / "Faixa.lrc").read_text(encoding="utf-8")


# --------------------------------------------------------------------------
# Álbuns homônimos (#90)
# --------------------------------------------------------------------------
def _pasta_com_sentinela(base, nome, album_id, fonte="qobuz"):
    pasta = base / nome
    pasta.mkdir(parents=True)
    (pasta / "01. Introducao.flac").write_bytes(b"x")
    sn.write_sentinel(
        pasta,
        sn.build_payload(
            fonte, album_id, "Ao Vivo", "Artista A", 1, [{"id": "1", "success": True}]
        ),
    )
    return pasta


def test_homonimo_ganha_sufixo_de_id_e_nao_mistura(tmp_path):
    _pasta_com_sentinela(tmp_path, "Ao Vivo", "111")
    destino, sufixo = _resolver_destino_album(str(tmp_path), "Ao Vivo", "222")
    assert sufixo == " [222]"
    assert destino == str(tmp_path / "Ao Vivo [222]")


def test_mesmo_album_reencontra_a_pasta(tmp_path):
    _pasta_com_sentinela(tmp_path, "Ao Vivo", "111")
    destino, sufixo = _resolver_destino_album(str(tmp_path), "Ao Vivo", "111")
    assert (destino, sufixo) == (str(tmp_path / "Ao Vivo"), "")
    # E o homônimo já baixado reencontra a pasta com sufixo dele.
    _pasta_com_sentinela(tmp_path, "Ao Vivo [222]", "222")
    destino, sufixo = _resolver_destino_album(str(tmp_path), "Ao Vivo", "222")
    assert (destino, sufixo) == (str(tmp_path / "Ao Vivo [222]"), " [222]")


def test_homonimo_com_tag_de_qualidade_sufixo_antes_da_tag(tmp_path):
    # A barra de "24/96" é parte do NOME da pasta; montar o caminho com
    # os.path.join (não Path / nome) p/ o teste valer igual no Windows.
    _pasta_com_sentinela(tmp_path, "Ao Vivo [FLAC 24/96]", "111")
    destino, sufixo = _resolver_destino_album(
        str(tmp_path), "Ao Vivo [FLAC 24/96]", "222"
    )
    assert destino == os.path.join(str(tmp_path), "Ao Vivo [222] [FLAC 24/96]")
    assert _com_sufixo_homonimo("Ao Vivo [FLAC 24/96]", sufixo) == (
        "Ao Vivo [222] [FLAC 24/96]"
    )


def test_homonimo_incompleto_tambem_nao_e_adotado(tmp_path):
    _pasta_com_sentinela(tmp_path, "[INCOMPLETE] Ao Vivo", "111")
    destino, sufixo = _resolver_destino_album(str(tmp_path), "Ao Vivo", "222")
    assert (destino, sufixo) == (str(tmp_path / "Ao Vivo [222]"), " [222]")


def test_pasta_sem_identidade_continua_adotada(tmp_path):
    pasta = tmp_path / "Ao Vivo"
    pasta.mkdir()
    (pasta / "01. Introducao.flac").write_bytes(b"sem tags")
    assert _identidade_album_da_pasta(str(pasta)) is None
    destino, sufixo = _resolver_destino_album(str(tmp_path), "Ao Vivo", "222")
    assert (destino, sufixo) == (str(pasta), "")


def test_identidade_pela_tag_qobuzalbumid(tmp_path):
    from mutagen.flac import FLAC

    pasta = tmp_path / "Ao Vivo"
    pasta.mkdir()
    caminho = pasta / "01. Introducao.flac"
    # FLAC mínimo válido p/ o mutagen: só o STREAMINFO, ele cria o resto.
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
    audio = FLAC(str(caminho))
    audio["QOBUZALBUMID"] = "111"
    audio.save()
    assert _identidade_album_da_pasta(str(pasta)) == "111"
    destino, sufixo = _resolver_destino_album(str(tmp_path), "Ao Vivo", "222")
    assert (destino, sufixo) == (str(tmp_path / "Ao Vivo [222]"), " [222]")


def test_sentinela_de_outra_fonte_nao_e_adotada(tmp_path):
    _pasta_com_sentinela(tmp_path, "Ao Vivo", "999", fonte="tidal")
    assert _identidade_album_da_pasta(str(tmp_path / "Ao Vivo")) == "tidal:999"
    destino, sufixo = _resolver_destino_album(str(tmp_path), "Ao Vivo", "222")
    assert (destino, sufixo) == (str(tmp_path / "Ao Vivo [222]"), " [222]")


def test_identidade_pela_tag_legada_qdl_album_id_flac_e_mp3(tmp_path):
    from mutagen import id3
    from mutagen.flac import FLAC

    for nome in ("Ao Vivo", "Ao Vivo MP3"):
        pasta = tmp_path / nome
        pasta.mkdir()
        if nome.endswith("MP3"):
            caminho = pasta / "01. Introducao.mp3"
            caminho.write_bytes(AUDIO)
            tags = id3.ID3()
            tags.add(id3.TXXX(encoding=3, desc="QDL_ALBUM_ID", text=["111"]))
            tags.save(str(caminho))
        else:
            caminho = pasta / "01. Introducao.flac"
            info = (
                struct.pack(">HH", 4096, 4096)
                + (0).to_bytes(3, "big")
                + (0).to_bytes(3, "big")
                + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
                + bytes(16)
            )
            caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
            audio = FLAC(str(caminho))
            audio["QDL_ALBUM_ID"] = "111"
            audio.save()
        assert _identidade_album_da_pasta(str(pasta)) == "111"
        destino, sufixo = _resolver_destino_album(str(tmp_path), nome, "222")
        assert sufixo == " [222]"
        assert destino == os.path.join(str(tmp_path), f"{nome} [222]")


def test_reserva_impede_mistura_na_playlist_paralela(tmp_path):
    # Primeiro worker escolhe e cria a pasta ainda sem identidade; o
    # segundo (outro homônimo) não pode adotá-la.
    destino1, sufixo1 = _resolver_destino_album(str(tmp_path), "Ao Vivo", "111")
    assert (destino1, sufixo1) == (str(tmp_path / "Ao Vivo"), "")
    os.makedirs(destino1)
    destino2, sufixo2 = _resolver_destino_album(str(tmp_path), "Ao Vivo", "222")
    assert (destino2, sufixo2) == (str(tmp_path / "Ao Vivo [222]"), " [222]")
    # Outra faixa do MESMO álbum reencontra a pasta reservada dele.
    destino3, sufixo3 = _resolver_destino_album(str(tmp_path), "Ao Vivo", "111")
    assert (destino3, sufixo3) == (str(tmp_path / "Ao Vivo"), "")


def test_sufixo_da_pasta_forcada_do_retry():
    from qobuz_dl.downloads.downloader import _sufixo_da_pasta_forcada

    assert _sufixo_da_pasta_forcada("Ao Vivo [222] [FLAC 24/96]", "222") == " [222]"
    assert _sufixo_da_pasta_forcada("Ao Vivo [222] (2)", "222") == " [222] (2)"
    assert _sufixo_da_pasta_forcada("Ao Vivo", "222") == ""
    assert _sufixo_da_pasta_forcada("Ao Vivo [111]", "222") == ""


def test_registrar_identidade_pasta_sem_audio(tmp_path):
    from qobuz_dl.downloads.downloader import _registrar_identidade_pasta

    pasta = tmp_path / "[INCOMPLETE] Ao Vivo"
    pasta.mkdir()
    _registrar_identidade_pasta(str(pasta), "111", "Ao Vivo", "Artista A", 10)
    assert _identidade_album_da_pasta(str(pasta)) == "111"
    destino, sufixo = _resolver_destino_album(str(tmp_path), "Ao Vivo", "222")
    assert (destino, sufixo) == (str(tmp_path / "Ao Vivo [222]"), " [222]")


async def test_sem_snapshot_verificavel_nao_grava(tmp_path, ambiente_retro):
    # FLAC ilegível: read_head devolve None e o retroativo recusa gravar
    # candidata que poderia ser rejeitada sem reversão possível.
    (tmp_path / "Faixa.flac").write_bytes(b"nao e flac")
    (tmp_path / "Faixa.lrc").write_text("[00:01.00]ola\n", encoding="utf-8")
    await ambiente_retro()
    assert _EngineQueGrava.instancias[-1].chamadas == []
    assert (tmp_path / "Faixa.flac").read_bytes() == b"nao e flac"


async def test_lrc_ilegivel_nao_grava(tmp_path, ambiente_retro):
    (tmp_path / "Faixa.flac").write_bytes(_flac_minimo())
    (tmp_path / "Faixa.lrc").mkdir()  # .lrc ilegível p/ snapshot
    await ambiente_retro()
    assert _EngineQueGrava.instancias[-1].chamadas == []


def test_booklet_nao_substitui_sentinela_rica(tmp_path):
    from qobuz_dl import sentinel
    from qobuz_dl.downloads.downloader import _registrar_identidade_pasta

    pasta = tmp_path / "Ao Vivo"
    pasta.mkdir()
    (pasta / "01. Introducao.flac").write_bytes(b"audio")
    rica = sentinel.build_payload(
        "qobuz",
        "111",
        "Ao Vivo",
        "Artista A",
        1,
        [{"id": 1, "path": "01. Introducao.flac", "success": True}],
    )
    sentinel.write_sentinel(str(pasta), rica)
    antes = (pasta / ".streamrip.json").read_bytes()
    _registrar_identidade_pasta(str(pasta), "111", "Ao Vivo", "Artista A", 1)
    assert (pasta / ".streamrip.json").read_bytes() == antes


def test_sufixo_forcada_ignora_id_do_formato():
    from qobuz_dl.downloads.downloader import _sufixo_da_pasta_forcada

    assert _sufixo_da_pasta_forcada("Ao Vivo [222]", "222", "Ao Vivo [222]") == ""
    assert _sufixo_da_pasta_forcada("Ao Vivo [222]", "222", "Ao Vivo") == " [222]"


def test_booklet_nao_atribui_pasta_antiga_sem_identidade(tmp_path):
    from qobuz_dl.downloads.downloader import _registrar_identidade_pasta

    pasta = tmp_path / "Ao Vivo"
    pasta.mkdir()
    (pasta / "01. Introducao.flac").write_bytes(b"audio sem tag de id")
    # Registrar identidade em pasta com áudio desconhecido: recusado.
    _registrar_identidade_pasta(str(pasta), "222", "Ao Vivo", "Artista A", 10)
    assert _identidade_album_da_pasta(str(pasta)) is None
    # O destino do --booklet-only é separado; o download normal do
    # álbum original continua adotando a pasta antiga.
    destino, sufixo = _resolver_destino_album(
        str(tmp_path), "Ao Vivo", "222", exigir_identidade=True
    )
    assert (destino, sufixo) == (str(tmp_path / "Ao Vivo [222]"), " [222]")
    from qobuz_dl.downloads import downloader as _dl

    _dl._PASTAS_RESERVADAS.clear()
    destino, sufixo = _resolver_destino_album(str(tmp_path), "Ao Vivo", "111")
    assert (destino, sufixo) == (str(tmp_path / "Ao Vivo"), "")


def test_download_completo_prefere_pasta_confirmada_do_encarte(tmp_path):
    # Pasta antiga desconhecida (do homônimo 111) + encarte do 222 na
    # pasta separada identificada: o download completo do 222 vai para
    # a pasta confirmada, não para a desconhecida.
    antiga = tmp_path / "Ao Vivo"
    antiga.mkdir()
    (antiga / "01. Introducao.flac").write_bytes(b"audio sem tag de id")
    _pasta_com_sentinela(tmp_path, "[INCOMPLETE] Ao Vivo [222]", "222")
    destino, sufixo = _resolver_destino_album(str(tmp_path), "Ao Vivo", "222")
    assert (destino, sufixo) == (str(tmp_path / "Ao Vivo [222]"), " [222]")


def test_snapshot_mesclado_preserva_destino_do_outro_formato():
    # O snapshot base já contém a normalização local. O .lrc que o
    # outro formato gravou depois (humana) fica; o TTML derivado pelo
    # núcleo volta ao estado anterior a esse derivado.
    from qobuz_dl import lyrics_journal as lj

    normalizada = lj.Snapshot(None, (True, b"lrc normalizada"), (False, None))
    pos = lj.Snapshot(None, (True, b"lrc normalizada"), (True, b"ttml derivado"))
    atual = lj.Snapshot(None, (True, b"humana"), (True, b"ttml derivado"))
    alvo = rt._snapshot_mesclado(normalizada, pos, atual)
    assert alvo.lrc == (True, b"humana")
    assert alvo.ttml == (False, None)
    # Sem mexida depois dos derivados: volta tudo ao pré.
    alvo2 = rt._snapshot_mesclado(normalizada, pos, pos)
    assert alvo2.lrc == (True, b"lrc normalizada")
    assert alvo2.ttml == (False, None)


def test_reverter_derivados_nao_apaga_humana_do_outro_formato(tmp_path):
    # Ordem forçada (sem depender do escalonamento): derivados do
    # FLAC tiram pré/pós com "automatica", o MP3 grava a humana
    # aceita no mesmo .lrc, e a reversão do FLAC preserva a humana.
    flac = tmp_path / "Faixa.flac"
    flac.write_bytes(_flac_minimo())
    lrc = tmp_path / "Faixa.lrc"
    lrc.write_text("[00:01.00]hello\n[00:01.00]ola automatica\n", encoding="utf-8")
    snap_pre = rt._snapshot_letra(str(flac))
    snap_pos = rt._snapshot_letra(str(flac))
    lrc.write_text("[00:01.00]hello\n[00:01.00]ola humana\n", encoding="utf-8")
    rt._reverter_derivados_mesclado(str(flac), snap_pre, snap_pos)
    assert "ola humana" in lrc.read_text(encoding="utf-8")


def test_undo_preserva_lrc_compartilhado_entre_dois_eventos(tmp_path):
    from qobuz_dl import lyrics_journal as lj

    flac = tmp_path / "Faixa.flac"
    mp3 = tmp_path / "Faixa.mp3"
    original_flac = _flac_minimo(b"LYRICS=word sync")
    original_mp3 = _mp3_so_id3v1()
    flac.write_bytes(original_flac)
    mp3.write_bytes(original_mp3)
    lrc = tmp_path / "Faixa.lrc"
    lrc.write_bytes(b"original\n")
    config = str(tmp_path / "config")
    diario = lj.LyricsJournal.create(config, str(tmp_path))

    # Primeiro evento: derivados do FLAC mudam A -> B.
    antes_flac = diario.snapshot(str(flac))
    flac.write_bytes(_flac_minimo(b"LYRICS=derivada"))
    lrc.write_bytes(b"derivada\n")
    mudou, recibo_flac = diario.record_with_receipt(str(flac), antes_flac)
    assert mudou

    # Segundo evento: a faixa MP3, com o mesmo nome, grava B -> C.
    antes_mp3 = diario.snapshot(str(mp3))
    mp3.write_bytes(_id3v2_com_letra(b"traducao aceita") + AUDIO)
    lrc.write_bytes(b"traducao aceita\n")
    mudou, _recibo_mp3 = diario.record_with_receipt(str(mp3), antes_mp3)
    assert mudou

    # A candidata do FLAC é rejeitada: reverte só o áudio; o LRC C é
    # preservado, então o evento A -> B não pode ganhar o hash de C.
    flac.write_bytes(_flac_minimo(b"LYRICS=normalizada"))
    assert lrc.read_bytes() == b"traducao aceita\n"
    assert diario.refresh_after(str(flac), recibo_flac, {"head"})

    resultado = lj.undo(config, run_id=diario.run_id)
    assert resultado is not None
    assert resultado["restored"] == 2 and resultado["changed_since"] == 0
    assert resultado["lrc_restored"] == 2
    assert resultado["lrc_changed_since"] == 0
    assert flac.read_bytes() == original_flac
    assert mp3.read_bytes() == original_mp3
    assert lrc.read_bytes() == b"original\n"


def test_atualizar_hash_do_audio_nao_apaga_diario_lrc_se_leitura_falhar(
    tmp_path, monkeypatch
):
    from qobuz_dl import lyrics_journal as lj

    audio = tmp_path / "Faixa.flac"
    audio.write_bytes(_flac_minimo(b"LYRICS=antes"))
    lrc = tmp_path / "Faixa.lrc"
    lrc.write_bytes(b"antes\n")
    config = str(tmp_path / "config")
    diario = lj.LyricsJournal.create(config, str(tmp_path))
    snap = diario.snapshot(str(audio))
    audio.write_bytes(_flac_minimo(b"LYRICS=depois"))
    lrc.write_bytes(b"depois\n")
    mudou, recibo = diario.record_with_receipt(str(audio), snap)
    assert mudou

    log_lrc = os.path.join(diario.journal.run_dir, lj.LRC_LOG)
    with open(log_lrc, "rb") as handle:
        eventos_originais = handle.read()
    monkeypatch.setattr(lj, "_read_entries", lambda _run_dir: [])

    assert diario.refresh_after(str(audio), recibo, {"head", "lrc"})
    with open(log_lrc, "rb") as handle:
        assert handle.read() == eventos_originais


def test_derivados_com_snapshots_roda_sob_a_trava_do_lrc(tmp_path, monkeypatch):
    # A normalização local fica como base; os derivados provisórios são
    # revertidos sem desfazer a normalização. Tudo ocorre sob a trava do .lrc.
    flac = tmp_path / "Faixa.flac"
    flac.write_bytes(_flac_minimo())
    lrc = tmp_path / "Faixa.lrc"
    # Bytes, não texto: no Windows write_text traduz \n p/ \r\n e o
    # snapshot (bytes) divergia do esperado byte a byte (CI 3.13).
    lrc.write_bytes(b"automatica\n")
    trava_livre_durante = []

    def derivados_falsos(
        file_path,
        settings,
        journal=None,
        snapshot_intermediario=None,
        receipt_out=None,
        forcar=False,
    ):
        trava = rt._trava_do_lrc(file_path)
        livre = trava.acquire(blocking=False)
        trava_livre_durante.append(livre)
        if livre:
            trava.release()
        lrc.write_bytes(b"normalizada\n")
        if snapshot_intermediario is not None:
            snapshot_intermediario.append(rt._snapshot_letra(file_path))
        lrc.write_bytes(b"derivados\n")
        return True, "arquivo .lrc"

    monkeypatch.setattr(rt, "_aplicar_derivados_sem_trava", derivados_falsos)
    alterou, _texto, snap_base, snap_pos, _recibo = rt._aplicar_derivados_com_snapshots(
        str(flac), SimpleNamespace()
    )
    assert alterou
    assert trava_livre_durante == [False]
    assert snap_base.lrc == (True, b"normalizada\n")
    assert snap_pos.lrc == (True, b"derivados\n")
    rt._reverter_derivados_mesclado(str(flac), snap_base, snap_pos)
    assert lrc.read_bytes() == b"normalizada\n"
