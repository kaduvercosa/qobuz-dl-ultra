"""Regressões da revisão do PR #99 (CI Windows/Ubuntu + threads Devin).

Cada teste reproduz o cenário apontado: nomes Unicode equivalentes em
``duplicates --mover``, ISRC incluindo ``_duplicatas``, MP3 sem tags
agrupado só pela duração, desfazer com cauda rasgada no diário,
cleanup apagando download retomado, doctor reprocessando a biblioteca
por álbum, normalização offline achatando multivalor em MP3, pico do
inspect com ffmpeg 4.4 e caches validados por mtime recente.
"""

from __future__ import annotations

import asyncio
import json
import os
import struct
import subprocess
import time
import unicodedata
from types import SimpleNamespace

import mutagen.id3 as id3
import pytest
from mutagen.flac import FLAC

from qobuz_dl import duplicates_cmd as dup
from qobuz_dl import metadata, retro_tags, sync, tags_journal
from qobuz_dl.auxiliares import inspect_data
from qobuz_dl.biblioteca import inventario as inv
from qobuz_dl.biblioteca import library_cleanup
from qobuz_dl.downloads.fileio import append_line
from qobuz_dl.settings import QobuzDLSettings

pytestmark = pytest.mark.unit


def _flac(caminho, *, md5=b"\x01" * 16, isrc="GBAYE9700001", titulo="Creep"):
    """FLAC mínimo com MD5 de áudio e ISRC escolhidos."""
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
        + md5
    )
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
    audio = FLAC(str(caminho))
    audio["ISRC"] = isrc
    audio["TITLE"] = titulo
    audio["ARTIST"] = "Radiohead"
    audio.save()
    return str(caminho)


def _args(**kw):
    base = dict(
        DIR=None,
        mover=False,
        desfazer=False,
        historico=False,
        versoes=False,
        por_isrc=False,
        json=False,
    )
    base.update(kw)
    return SimpleNamespace(**base)


# ---------------------------------------------------------------------------
# 1. Duplicates: nomes Unicode equivalentes não sobrescrevem
# ---------------------------------------------------------------------------
def test_mover_nao_sobrescreve_nome_unicode_equivalente(tmp_path):
    sobras = tmp_path / dup.PASTA_SOBRAS
    sobras.mkdir()
    composto = unicodedata.normalize("NFC", "Café.flac")
    decomposto = unicodedata.normalize("NFD", "Café.flac")
    assert composto != decomposto
    (sobras / composto).write_bytes(b"arquivada")
    origem = tmp_path / "outra" / decomposto
    origem.parent.mkdir()
    origem.write_bytes(b"nova")
    fica = tmp_path / "fica.flac"
    fica.write_bytes(b"fica")

    movidos, erros = dup.mover_sobras(str(tmp_path), [(str(fica), [str(origem)])])

    assert (movidos, erros) == (1, [])
    assert (sobras / composto).read_bytes() == b"arquivada"
    destino = sobras / unicodedata.normalize("NFD", "Café (2).flac")
    assert destino.read_bytes() == b"nova"
    # E o desfazer devolve a nova sem tocar a arquivada.
    devolvidos, avisos = dup.desfazer_movimentos(str(tmp_path))
    assert (devolvidos, avisos) == (1, [])
    assert origem.read_bytes() == b"nova"
    assert (sobras / composto).read_bytes() == b"arquivada"


# ---------------------------------------------------------------------------
# 2. Duplicates --por-isrc: _duplicatas fora do escopo do ISRC
# ---------------------------------------------------------------------------
async def test_por_isrc_nao_tira_a_ultima_copia_ativa(tmp_path):
    ativa = _flac(tmp_path / "album" / "creep.flac", md5=b"\x01" * 16)
    arquivada = _flac(tmp_path / dup.PASTA_SOBRAS / "creep.flac", md5=b"\x02" * 16)
    # Arquivada maior: se entrasse no grupo ISRC, ela "ficaria" e a
    # ativa seria movida para a quarentena.
    with open(arquivada, "ab") as handle:
        handle.write(b"x" * 4096)

    codigo = await dup.cmd_duplicates(
        _args(por_isrc=True, mover=True), directory=str(tmp_path)
    )

    assert codigo == 0
    assert os.path.exists(ativa)
    assert os.path.exists(arquivada)


# ---------------------------------------------------------------------------
# 3. MP3 sem tags: duração igual não é duplicata
# ---------------------------------------------------------------------------
async def test_mp3s_sem_id3_mesma_duracao_nao_agrupam(tmp_path):
    quadro = b"\xff\xfb\x90\x00" + b"\x00" * 413
    outro = b"\xff\xfb\x90\x00" + b"\x11" * 413
    (tmp_path / "a.mp3").write_bytes(quadro * 200)
    (tmp_path / "b.mp3").write_bytes(outro * 200)

    assert sync._compute_fingerprint(str(tmp_path / "a.mp3"))[1] is None
    assert await sync.find_duplicate_tracks(str(tmp_path)) == {}


# ---------------------------------------------------------------------------
# 4. Desfazer tags com cauda rasgada + pending
# ---------------------------------------------------------------------------
def test_append_line_isola_cauda_rasgada(tmp_path):
    diario = tmp_path / "journal.jsonl"
    diario.write_bytes(b'{"path":')
    append_line(str(diario), json.dumps({"path": "a.flac"}))
    append_line(str(diario), json.dumps({"path": "b.flac"}))
    from qobuz_dl.auxiliares.progresso_jsonl import ler_eventos

    assert ler_eventos(str(diario)) == [{"path": "a.flac"}, {"path": "b.flac"}]


def test_undo_recupera_pending_com_cauda_rasgada_no_diario(tmp_path):
    base = tmp_path / "cfg"
    base.mkdir()
    journal = tags_journal.Journal.create(str(base), mode="both", root=str(tmp_path))
    original = (
        tags_journal._join_flac_blocks(
            [(0, bytes(34)), (4, b"ARTIST=Antes"), (1, bytes(64))]
        )
        + b"audio"
    )
    caminho = tmp_path / "a.flac"
    caminho.write_bytes(original)
    assert journal.begin(str(caminho)) is True
    caminho.write_bytes(
        tags_journal._join_flac_blocks(
            [(0, bytes(34)), (4, b"ARTIST=Depois"), (1, bytes(64))]
        )
        + b"audio"
    )
    # Queda no meio do _commit: diário termina sem quebra de linha e o
    # pending (único backup) continua no disco.
    with open(journal.journal_path, "wb") as handle:
        handle.write(b'{"path":')
    assert journal.pending_paths()

    resultado = tags_journal.undo_run(str(base))

    assert resultado["restored"] == 1
    assert caminho.read_bytes() == original
    assert journal.pending_paths() == []


def test_pending_fica_se_a_recuperacao_falha(tmp_path, monkeypatch):
    base = tmp_path / "cfg"
    base.mkdir()
    journal = tags_journal.Journal.create(str(base), mode="both", root=str(tmp_path))
    caminho = tmp_path / "a.flac"
    caminho.write_bytes(
        tags_journal._join_flac_blocks([(0, bytes(34)), (4, b"ARTIST=Antes")])
        + b"audio"
    )
    journal.begin(str(caminho))
    caminho.write_bytes(
        tags_journal._join_flac_blocks([(0, bytes(34)), (4, b"ARTIST=Depois")])
        + b"audio"
    )

    def explode(*_args, **_kwargs):
        raise OSError("disco cheio")

    monkeypatch.setattr(tags_journal.Journal, "_commit", explode)
    tags_journal.undo_run(str(base))
    # Backup não foi descartado: dá para tentar de novo.
    assert journal.pending_paths()


# ---------------------------------------------------------------------------
# 5. Cleanup: download retomado durante a varredura não é apagado
# ---------------------------------------------------------------------------
async def test_cleanup_preserva_part_retomado_apos_inventario(tmp_path, monkeypatch):
    part = tmp_path / "album" / "01.flac.part"
    part.parent.mkdir()
    part.write_bytes(b"parcial")
    antigo = time.time() - 48 * 3600
    os.utime(part, (antigo, antigo))
    inventariar_real = library_cleanup.inventariar

    def inventariar_e_retomar(raiz):
        inventario = inventariar_real(raiz)
        # Download retoma depois da varredura: arquivo volta a crescer.
        with open(part, "ab") as handle:
            handle.write(b"mais dados")
        return inventario

    monkeypatch.setattr(library_cleanup, "inventariar", inventariar_e_retomar)
    codigo = await library_cleanup.cmd_cleanup(
        SimpleNamespace(apagar=True, idade=None), directory=str(tmp_path)
    )
    assert codigo == 0
    assert part.read_bytes() == b"parcialmais dados"


async def test_cleanup_preserva_part_trocado_por_link(tmp_path, monkeypatch):
    part = tmp_path / "01.flac.part"
    part.write_bytes(b"parcial")
    antigo = time.time() - 48 * 3600
    os.utime(part, (antigo, antigo))
    alvo = tmp_path / "importante.txt"
    alvo.write_bytes("não apagar".encode())
    inventariar_real = library_cleanup.inventariar

    def inventariar_e_trocar(raiz):
        inventario = inventariar_real(raiz)
        part.unlink()
        try:
            os.symlink(alvo, part)
        except (OSError, NotImplementedError):
            pytest.skip("symlink indisponível")
        return inventario

    monkeypatch.setattr(library_cleanup, "inventariar", inventariar_e_trocar)
    await library_cleanup.cmd_cleanup(
        SimpleNamespace(apagar=True, idade=None), directory=str(tmp_path)
    )
    assert alvo.read_bytes() == "não apagar".encode()
    assert os.path.islink(part)


# ---------------------------------------------------------------------------
# 6. Doctor: contagem por álbum sem reprocessar a biblioteca
# ---------------------------------------------------------------------------
def test_contar_audio_agrega_uma_vez_para_todos_os_albuns(monkeypatch):
    entradas = []
    for album in range(100):
        for faixa in range(12):
            entradas.append(
                inv.EntradaInventario(
                    caminho=f"/r/Artista{album}/Disco/{faixa:02d}.flac",
                    eh_pasta=False,
                    tamanho=1,
                )
            )
        entradas.append(
            inv.EntradaInventario(
                caminho=f"/r/Artista{album}/Disco/Disc 2/extra.flac",
                eh_pasta=False,
                tamanho=1,
            )
        )
        entradas.append(
            inv.EntradaInventario(
                caminho=f"/r/Artista{album}/Disco/link.flac",
                eh_pasta=False,
                eh_link=True,
                tamanho=1,
            )
        )
    inventario = inv.Inventario(raiz="/r", entradas=entradas)
    relpath_real = os.path.relpath
    chamadas = []

    def relpath_contando(*args, **kwargs):
        chamadas.append(args)
        return relpath_real(*args, **kwargs)

    monkeypatch.setattr(os.path, "relpath", relpath_contando)
    for album in range(100):
        # 12 na pasta + 1 em Disc 2 (profundidade 1); link fora.
        assert (
            inventario.contar_audio_na_pasta(
                f"/r/Artista{album}/Disco", (".flac", ".mp3")
            )
            == 13
        )
    assert chamadas == []
    # Profundidade 0 não conta a subpasta; outra extensão não conta.
    assert (
        inventario.contar_audio_na_pasta(
            "/r/Artista0/Disco", (".flac",), profundidade_max=0
        )
        == 12
    )
    assert inventario.contar_audio_na_pasta("/r/Artista0/Disco", (".mp3",)) == 0
    assert inventario.contar_audio_na_pasta("/r/nada", (".flac",)) == 0


# ---------------------------------------------------------------------------
# 7. Normalização offline: multivalor MP3 não achata
# ---------------------------------------------------------------------------
def test_offline_multi_tags_mp3_v23_vira_v24_sem_achatar(tmp_path):
    caminho = tmp_path / "a.mp3"
    caminho.write_bytes(b"\xff\xfb\x90\x00" + b"\x00" * 413)
    tags = id3.ID3()
    tags.add(id3.TIT2(encoding=3, text=["Faixa"]))
    tags.add(id3.TPE1(encoding=3, text=["Artista Um, Artista Dois"]))
    tags.add(id3.TCON(encoding=3, text=["Rock, Pop"]))
    tags.save(str(caminho), v2_version=3)
    assert id3.ID3(str(caminho)).version[1] == 3

    asyncio.run(
        retro_tags._normalizar_offline(
            str(caminho), QobuzDLSettings(multi_value_tags=True)
        )
    )

    depois = id3.ID3(str(caminho))
    assert depois.version[1] == 4
    assert list(depois["TPE1"].text) == ["Artista Um", "Artista Dois"]
    assert list(depois["TCON"].text) == ["Rock", "Pop"]


def test_salvar_respeita_v23_explicito_e_eleva_sem_versao_forcada(tmp_path):
    """Versão explícita manda; sem ela, multivalor não achata.

    O download sem multi-tags grava v2.3 de propósito (IDs do
    MusicBrainz unidos por "/"); a sessão não pode elevar por cima
    dessa decisão. Já o save sem versão forçada (normalização
    offline) preserva os valores separados elevando para v2.4.
    """
    from qobuz_dl.tags.sessao_arquivo import SessaoArquivo

    def _mp3_multivalorado(nome):
        caminho = tmp_path / nome
        caminho.write_bytes(b"\xff\xfb\x90\x00" + b"\x00" * 413)
        tags = id3.ID3()
        tags.add(id3.TPE1(encoding=3, text=["Um", "Dois"]))
        tags.save(str(caminho), v2_version=4)
        sessao = SessaoArquivo(str(caminho), preferir_local=True)
        return caminho, sessao

    caminho, sessao = _mp3_multivalorado("explicito.mp3")
    sessao.salvar(v2_version=3)
    depois = id3.ID3(str(caminho))
    assert depois.version[1] == 3
    assert list(depois["TPE1"].text) == ["Um/Dois"]

    caminho, sessao = _mp3_multivalorado("implicito.mp3")
    sessao._versao_id3 = 3
    sessao.salvar()
    depois = id3.ID3(str(caminho))
    assert depois.version[1] == 4
    assert list(depois["TPE1"].text) == ["Um", "Dois"]


# ---------------------------------------------------------------------------
# 8. Inspect: pico por canal do ffmpeg 4.4
# ---------------------------------------------------------------------------
def test_volume_metadata_pico_por_canal_ffmpeg44():
    saida = (
        "frame:0 pts:0 pts_time:0\n"
        "lavfi.r128.I=-30.0\n"
        "lavfi.r128.true_peaks_ch0=0.3\n"
        "lavfi.r128.true_peaks_ch1=0.1\n"
        "frame:1 pts:1 pts_time:0.1\n"
        "lavfi.r128.I=-20.0\n"
        "lavfi.r128.LRA=2.0\n"
        "lavfi.r128.true_peaks_ch0=0.05\n"
        "lavfi.r128.true_peaks_ch1=0.2\n"
    )
    volume = inspect_data._volume_da_metadata(saida)
    # Maior pico de todos os quadros/canais: 0,3 -> -10,5 dBFS.
    assert volume == {
        "integrado_lufs": -20.0,
        "faixa_dinamica_lu": 2.0,
        "pico_dbfs": -10.5,
    }


def test_completar_sem_metadata_cai_no_resumo(monkeypatch):
    chamadas = []

    class Resultado:
        returncode = 0
        stderr = ""
        stdout = ""  # áudio curto: nenhum quadro de metadata

    def rodar(*args, **kwargs):
        chamadas.append(args)
        return Resultado()

    monkeypatch.setattr("qobuz_dl.utils.encontrar_binario", lambda nome: "/x/ffmpeg")
    monkeypatch.setattr(subprocess, "run", rodar)
    monkeypatch.setattr(inspect_data.os.path, "isfile", lambda caminho: True)
    monkeypatch.setattr(
        inspect_data,
        "medir_volume",
        lambda caminho: {"integrado_lufs": -14.0, "pico_dbfs": -1.0},
    )
    dados = inspect_data.completar({"caminho": "a.flac"})
    assert dados["integridade"] == {"ok": True, "mensagem": ""}
    assert dados["volume"] == {"integrado_lufs": -14.0, "pico_dbfs": -1.0}


# ---------------------------------------------------------------------------
# Caches por assinatura: mtime recente não valida (CI Windows)
# ---------------------------------------------------------------------------
def test_capa_candidata_recente_rele_e_antiga_usa_cache(tmp_path, monkeypatch):
    candidata = tmp_path / ".apple-cover.jpg"
    candidata.write_bytes(b"candidata")
    dims = {"valor": None, "leituras": 0}

    def dimensoes(dados):
        dims["leituras"] += 1
        return dims["valor"]

    monkeypatch.setattr(metadata, "_image_dimensions", dimensoes)
    metadata._DIMS_CANDIDATA.clear()
    assert metadata.should_replace_embedded_cover("a.flac", str(candidata)) is False
    assert metadata.last_cover_compare_reason() == "unreadable"
    # Regravação rápida, mesmo tamanho: relê em vez de usar o cache.
    dims["valor"] = (100, 100)
    assert metadata.should_replace_embedded_cover("a.flac", str(candidata)) is True
    # Mtime antigo: assinatura confiável, cache vale.
    antigo = time.time() - 60
    os.utime(candidata, (antigo, antigo))
    metadata._DIMS_CANDIDATA.clear()
    leituras = dims["leituras"]
    assert metadata.should_replace_embedded_cover("a.flac", str(candidata)) is True
    assert metadata.should_replace_embedded_cover("a.flac", str(candidata)) is True
    assert dims["leituras"] == leituras + 1


# ---------------------------------------------------------------------------
# Reserva local sem núcleo novo (pin permite ultra-core antigo): o
# contrato da ponte/plataforma precisa valer também sem delegação.
# ---------------------------------------------------------------------------
def test_plataforma_reserva_local_sem_nucleo(tmp_path, monkeypatch):
    import signal

    from qobuz_dl.auxiliares import plataforma as plat

    monkeypatch.setattr(plat, "_nucleo", None)
    assert plat.eh_windows("win32") is True
    assert plat.eh_windows("linux") is False
    assert plat.detectar_dispositivo({}, "ios", "/home/u") == "ios"
    assert (
        plat.detectar_dispositivo({"PREFIX": "/data/com.termux/files"}, "linux", "/h")
        == "termux"
    )
    assert plat.detectar_dispositivo({}, "android", "/home/u") == "termux"
    assert plat.detectar_dispositivo({}, "freebsd", "/home/u") == "outro"
    assert plat.rotulo_dispositivo("windows") == "Windows"
    assert plat.rotulo_dispositivo("desconhecido") == "este dispositivo"
    # Separador é o do SO que roda o teste (join), não o do sistema alvo.
    assert (
        plat.pasta_downloads_padrao(env={}, sistema="ios", casa="/home/u").replace(
            "\\", "/"
        )
        == "/home/u/Documents"
    )
    assert plat.pasta_downloads_padrao(
        env={"XDG_DOWNLOAD_DIR": "~/Baixados"}, sistema="linux", casa="/home/u"
    ).endswith("Baixados")
    assert plat.pasta_downloads_padrao(
        env={}, sistema="win32", casa="/home/u"
    ).endswith("Downloads")
    assert plat.truncar_componente_bytes("curto.flac") == "curto.flac"
    assert len(plat.truncar_componente_bytes("x" * 300).encode()) <= 255
    assert plat.chave_colisao(r"Pasta\Álbum.flac") == plat.chave_colisao(
        "pasta/álbum.flac"
    )
    assert plat.resolver_colisao("a.flac", ["a.flac", "a (2).flac"]) == "a (3).flac"
    (tmp_path / "a.flac").write_bytes(b"x")
    assert plat.resolver_colisao(str(tmp_path / "a.flac")).endswith("a (2).flac")
    assert plat.ajustar_caminho_total("/base", ".", sistema="linux") == "/base"
    assert (
        plat.ajustar_caminho_total(
            "/base", "Artista/Disco.flac", sistema="linux"
        ).replace("\\", "/")
        == "/base/Artista/Disco.flac"
    )
    longo = plat.ajustar_caminho_total(
        r"C:\Users\Eduardo", "音" * 100 + "/" + "B" * 100 + ".flac", sistema="win32"
    )
    assert len(longo) <= 260 and longo.endswith(".flac")
    with pytest.raises(ValueError):
        plat.ajustar_caminho_total("C:\\" + "x" * 300, "a.flac", sistema="win32")
    assert (
        plat.ajustar_nome_faixa("/pasta", "a.flac", sistema="linux").replace("\\", "/")
        == "/pasta/a.flac"
    )
    nome_longo = plat.ajustar_nome_faixa(
        r"C:\Users\Eduardo\Music",
        "Disc 1/" + "T" * 300 + ".flac",
        track_id="123",
        sistema="win32",
    )
    assert len(nome_longo) <= 260 and "[123]" in nome_longo
    nome_hash = plat.ajustar_nome_faixa(
        "C:\\" + "p" * 240, "T" * 50 + ".flac", track_id="123", sistema="win32"
    )
    assert len(nome_hash) <= 260 and nome_hash.endswith(".flac")
    with pytest.raises(ValueError):
        plat.ajustar_nome_faixa("C:\\" + "p" * 300, "a.flac", sistema="win32")

    class Fluxo:
        encoding = "utf-8"

        def __init__(self, falhar=False):
            self.falhar = falhar
            self.reconfigurado = None

        def reconfigure(self, **kw):
            if self.falhar:
                raise ValueError("sem reconfigurar")
            self.reconfigurado = kw

        def isatty(self):
            return True

    fluxo = Fluxo()
    estado = plat.preparar_terminal(
        sistema="win32", fluxos=[fluxo, object()], habilitar_vt=lambda: True
    )
    assert estado == {"windows": True, "vt": True, "utf8": True}
    assert fluxo.reconfigurado == {"encoding": "utf-8", "errors": "replace"}
    assert (
        plat.preparar_terminal(sistema="linux", fluxos=[Fluxo(falhar=True)])["utf8"]
        is False
    )
    terminal = plat.estado_terminal(
        env={"NO_COLOR": "1", "TERM": "xterm"}, sistema="linux", fluxo=fluxo
    )
    assert terminal["tty"] is True and terminal["utf8"] is True
    assert terminal["no_color"] is True and terminal["term"] == "xterm"

    assert (
        plat.comando_notificacao("T", "M", dispositivo="termux")[0]
        == "termux-notification"
    )
    assert plat.comando_notificacao("T", 'a"b', dispositivo="macos")[0] == "osascript"
    assert plat.comando_notificacao("T", "M", dispositivo="linux") == [
        "notify-send",
        "T",
        "M",
    ]
    assert plat.comando_notificacao("T", "M", dispositivo="windows")[0] == "powershell"
    assert plat.comando_notificacao("T", "M", dispositivo="ios") is None
    assert plat.notificar("T", "M", habilitado=False) is False
    assert (
        plat.notificar(
            "T",
            "M",
            habilitado=True,
            dispositivo="linux",
            runner=lambda *a, **kw: SimpleNamespace(returncode=0),
        )
        is True
    )
    assert (
        plat.notificar(
            "T",
            "M",
            habilitado=True,
            dispositivo="linux",
            runner=lambda *a, **kw: SimpleNamespace(returncode=1),
        )
        is False
    )

    def runner_quebra(*a, **kw):
        raise OSError("sem notify-send")

    assert (
        plat.notificar(
            "T", "M", habilitado=True, dispositivo="linux", runner=runner_quebra
        )
        is False
    )
    assert plat.notificar("T", "M", habilitado=True, dispositivo="ios") is False

    recebidos = []
    with plat.sinais_encerramento(recebidos.append, sinais=[signal.SIGTERM]):
        handler = signal.getsignal(signal.SIGTERM)
        handler(signal.SIGTERM, None)
    assert recebidos == [signal.SIGTERM]
    assert "PowerShell" in plat.exemplos_hooks()

    assert plat.comando_abrir_pasta("/p", dispositivo="windows") == ["explorer", "/p"]
    assert plat.comando_abrir_pasta("/p", dispositivo="macos") == ["open", "/p"]
    assert plat.comando_abrir_pasta("/p", dispositivo="termux") == ["termux-open", "/p"]
    assert plat.comando_abrir_pasta("/p", dispositivo="linux") == ["xdg-open", "/p"]
    assert plat.comando_abrir_pasta("/p", dispositivo="ios") is None
    assert (
        plat.abrir_pasta(
            str(tmp_path),
            dispositivo="linux",
            runner=lambda *a, **kw: SimpleNamespace(returncode=0),
        )
        is True
    )
    assert (
        plat.abrir_pasta(
            str(tmp_path),
            dispositivo="windows",
            runner=lambda *a, **kw: SimpleNamespace(returncode=1),
        )
        is True
    )
    assert plat.abrir_pasta(str(tmp_path / "nada"), dispositivo="linux") is False
    assert plat.abrir_pasta(str(tmp_path), dispositivo="ios") is False
    assert (
        plat.abrir_pasta(str(tmp_path), dispositivo="linux", runner=runner_quebra)
        is False
    )

    config = tmp_path / "config.ini"
    config.write_text("[qobuz]\nquality = 27\ntoken = segredo\n", encoding="utf-8")
    primeiro = plat.backup_config_sem_segredos(str(config))
    segundo = plat.backup_config_sem_segredos(str(config))
    assert primeiro != segundo
    assert "segredo" not in open(segundo, encoding="utf-8").read()

    agora = 10_000_000_000
    assert plat.mtime_assinatura_confiavel(agora - 3_000_000_000, agora) is True
    assert plat.mtime_assinatura_confiavel(agora - 1_000_000, agora) is False
    assert plat.mtime_assinatura_confiavel(agora + 1_000_000, agora) is False


def test_qualidade_de_objeto_reserva_local(tmp_path, monkeypatch):
    from qobuz_dl.tags import sessao_arquivo as sessao

    monkeypatch.setattr(sessao, "_qualidade_nucleo", None)
    assert sessao.qualidade_de_objeto(None) is None
    assert sessao.qualidade_de_objeto(SimpleNamespace(info=None)) is None
    assert sessao._kbps(0) is None
    assert sessao._kbps(128_000) == 128
    assert sessao._kbps("128000") is None

    flac = _flac(tmp_path / "a.flac")
    qualidade = sessao.qualidade_de_objeto(FLAC(flac))
    assert (qualidade.formato, qualidade.bits, qualidade.taxa_hz) == ("FLAC", 16, 44100)

    mp3 = tmp_path / "a.mp3"
    mp3.write_bytes((b"\xff\xfb\x90\x00" + b"\x00" * 413) * 20)
    from mutagen.mp3 import MP3

    qualidade = sessao.qualidade_de_objeto(MP3(str(mp3)))
    assert qualidade.formato == "MP3" and qualidade.bitrate_kbps

    class Mp4Falso:
        def __init__(self, info):
            self.info = info

    monkeypatch.setattr(sessao, "MP4", Mp4Falso)
    casos = [
        (SimpleNamespace(codec="mp4a.40.2", bitrate=256_000), "AAC", 256),
        (SimpleNamespace(codec="mp4a.6b", bitrate=128_000), "MP3", 128),
        (SimpleNamespace(codec="ec-3", bitrate=768_000), "EAC3", 768),
        (SimpleNamespace(codec="ac-3", bitrate=448_000), "AC3", 448),
        (SimpleNamespace(codec="ac-4", bitrate=448_000), "AC4", 448),
        (SimpleNamespace(codec="opus", bitrate=96_000), "OPUS", 96),
    ]
    for info, formato, kbps in casos:
        qualidade = sessao.qualidade_de_objeto(Mp4Falso(info))
        assert (qualidade.formato, qualidade.bitrate_kbps) == (formato, kbps)
    alac = sessao.qualidade_de_objeto(
        Mp4Falso(SimpleNamespace(codec="alac", bits_per_sample=24, sample_rate=96000))
    )
    assert (alac.formato, alac.bits, alac.taxa_hz) == ("ALAC", 24, 96000)
    sem_bitrate = sessao.qualidade_de_objeto(
        Mp4Falso(
            SimpleNamespace(
                codec="flac", bitrate=0, bits_per_sample=16, sample_rate=44100
            )
        )
    )
    assert (sem_bitrate.formato, sem_bitrate.bits) == ("FLAC", 16)
    assert sessao.qualidade_de_objeto(Mp4Falso(SimpleNamespace(codec=""))) is None
    assert sessao.qualidade_de_objeto(SimpleNamespace(info=SimpleNamespace())) is None


def test_sessao_m4a_grava_e_le_tags_capa_e_letra(tmp_path):
    import shutil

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
    from qobuz_dl.tags.sessao_arquivo import LetraEmbutida, SessaoArquivo

    sessao = SessaoArquivo(str(caminho), preferir_local=True)
    sessao.gravar(
        {
            "TITLE": "Faixa",
            "ARTIST": ["Um", "Dois"],
            "ALBUM": "Disco",
            "GENRE": "Rock",
            "TRACKNUMBER": "3",
            "TRACKTOTAL": "10",
            "DISCNUMBER": "1",
            "DISCTOTAL": "2",
            "BPM": "120",
            "COMPILATION": "1",
            "ISRC": "GBAYE9700001",
            "COMMENT": "Fonte: Qobuz",
        },
        capa=b"\xff\xd8\xff\xe0capa",
        letra=LetraEmbutida("[00:01.00]ola", fonte="Qobuz", idioma="pt"),
    )
    leitura = SessaoArquivo(str(caminho), preferir_local=True).leitura()
    assert leitura.formato == "m4a"
    assert leitura.tags["TITLE"] == ["Faixa"]
    assert leitura.tags["ARTIST"] == ["Um", "Dois"]
    assert leitura.tags["TRACKNUMBER"] == ["3"]
    assert leitura.tags["TRACKTOTAL"] == ["10"]
    assert leitura.tags["BPM"] == ["120"]
    assert leitura.tags["COMPILATION"] == ["1"]
    assert leitura.capa
    assert leitura.letra_texto and "ola" in leitura.letra_texto


def test_sessao_mp3_link_tags_ano_vazio_e_capa(tmp_path):
    """Reserva local MP3: WXXX derivado do COMMENT, YEAR vazio tira o
    TDRC de ano puro e a capa entra no mesmo save."""
    from ultra_core.tags import OpcoesTags

    from qobuz_dl.tags.link_tags import VOCABULARIO
    from qobuz_dl.tags.sessao_arquivo import SessaoArquivo

    caminho = tmp_path / "a.mp3"
    caminho.write_bytes((b"\xff\xfb\x90\x00" + b"\x00" * 413) * 20)
    sessao = SessaoArquivo(str(caminho), VOCABULARIO, preferir_local=True)
    sessao.gravar(
        {
            "TITLE": "Faixa",
            "DATE": "2020",
            "COMMENT": "Faixa Qobuz: https://open.qobuz.com/track/123",
        },
        opcoes=OpcoesTags(aplicar_link_tags=True),
    )
    leitura = SessaoArquivo(str(caminho), VOCABULARIO, preferir_local=True).leitura()
    assert leitura.tags["TITLE"] == ["Faixa"]

    sessao = SessaoArquivo(str(caminho), VOCABULARIO, preferir_local=True)
    sessao.gravar(
        {"YEAR": ""},
        capa=b"\xff\xd8\xff\xe0capa",
        opcoes=OpcoesTags(aplicar_link_tags=True, remover_chaves=frozenset({"YEAR"})),
    )
    cabecalho = id3.ID3(str(caminho))
    assert "TDRC" not in cabecalho
    assert cabecalho.getall("APIC")
    wxxx = cabecalho.getall("WXXX")
    assert any(frame.url == "https://open.qobuz.com/track/123" for frame in wxxx)


def test_sessao_m4a_opcoes_remocao_ano_e_freeform(tmp_path):
    """Reserva local M4A: remover_chaves, YEAR vira DATE, advisory e
    chave customizada freeform; sem preservar, desconhecida some."""
    import shutil

    from ultra_core.tags import OpcoesTags

    from qobuz_dl.tags.link_tags import VOCABULARIO
    from qobuz_dl.tags.sessao_arquivo import SessaoArquivo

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
    sessao = SessaoArquivo(str(caminho), VOCABULARIO, preferir_local=True)
    sessao.gravar(
        {
            "TITLE": "Faixa",
            "GENRE": "Rock",
            "YEAR": "2020",
            "ITUNESADVISORY": "1",
            "MINHA_CHAVE": "valor",
            "COMMENT": "Faixa Qobuz: https://open.qobuz.com/track/123",
        },
        opcoes=OpcoesTags(aplicar_link_tags=True),
    )
    leitura = SessaoArquivo(str(caminho), VOCABULARIO, preferir_local=True).leitura()
    assert leitura.tags["DATE"] == ["2020"]
    assert leitura.tags["GENRE"] == ["Rock"]

    sessao = SessaoArquivo(str(caminho), VOCABULARIO, preferir_local=True)
    sessao.gravar(
        {"TITLE": "Outra"},
        opcoes=OpcoesTags(
            preservar_desconhecidas=False,
            remover_chaves=frozenset({"GENRE"}),
            aplicar_link_tags=True,
        ),
    )
    leitura = SessaoArquivo(str(caminho), VOCABULARIO, preferir_local=True).leitura()
    assert leitura.tags["TITLE"] == ["Outra"]
    assert "GENRE" not in leitura.tags


def test_pending_nao_promove_backup_em_arquivo_substituto(tmp_path):
    """Faixa some, outra ocupa o caminho: o backup não é aplicado nela."""
    base = tmp_path / "cfg"
    base.mkdir()
    journal = tags_journal.Journal.create(str(base), mode="both", root=str(tmp_path))
    caminho = tmp_path / "a.flac"
    caminho.write_bytes(_flac_bytes(md5=b"\x01" * 16, artista=b"Antes") + b"audio1")
    assert journal.begin(str(caminho)) is True
    caminho.unlink()
    assert tags_journal.undo_run(str(base))["restored"] == 0
    assert journal.pending_paths()

    substituto = _flac_bytes(md5=b"\x02" * 16, artista=b"Outra") + b"audio2"
    caminho.write_bytes(substituto)
    assert tags_journal.undo_run(str(base))["restored"] == 0
    assert caminho.read_bytes() == substituto
    assert journal.pending_paths()


def _flac_bytes(*, md5, artista):
    streaminfo = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
        + md5
    )
    comentario = struct.pack("<I", 0) + struct.pack("<I", 1)
    texto = b"ARTIST=" + artista
    comentario += struct.pack("<I", len(texto)) + texto
    return tags_journal._join_flac_blocks([(0, streaminfo), (4, comentario)])


def test_offline_preserva_id3v24_existente(tmp_path):
    caminho = tmp_path / "a.mp3"
    caminho.write_bytes(b"\xff\xfb\x90\x00" + b"\x00" * 413)
    tags = id3.ID3()
    tags.add(id3.TIT2(encoding=3, text=["Faixa"]))
    tags.add(id3.TPE1(encoding=3, text=["Artista"]))
    tags.save(str(caminho), v2_version=4)

    asyncio.run(retro_tags._normalizar_offline(str(caminho), QobuzDLSettings()))

    depois = id3.ID3(str(caminho))
    assert depois.version[1] == 4
    assert list(depois["TIT2"].text) == ["Faixa"]


async def test_mp3_tags_japonesas_agrupam_como_duplicata(tmp_path):
    quadro = (b"\xff\xfb\x90\x00" + b"\x00" * 413) * 200
    for nome in ("a.mp3", "b.mp3"):
        caminho = tmp_path / nome
        caminho.write_bytes(quadro)
        tags = id3.ID3()
        tags.add(id3.TIT2(encoding=3, text=["戦場のメリークリスマス"]))
        tags.add(id3.TPE1(encoding=3, text=["坂本龍一"]))
        tags.save(str(caminho), v2_version=4)

    grupos = await sync.find_duplicate_tracks(str(tmp_path))
    assert len(grupos) == 1
    assert sorted(next(iter(grupos.values()))) == [
        str(tmp_path / "a.mp3"),
        str(tmp_path / "b.mp3"),
    ]


async def test_mp3_titulos_japoneses_distintos_nao_agrupam(tmp_path):
    quadro = (b"\xff\xfb\x90\x00" + b"\x00" * 413) * 200
    for nome, titulo in (("a.mp3", "春!"), ("b.mp3", "夏!")):
        caminho = tmp_path / nome
        caminho.write_bytes(quadro)
        tags = id3.ID3()
        tags.add(id3.TIT2(encoding=3, text=[titulo]))
        tags.add(id3.TPE1(encoding=3, text=["坂本龍一"]))
        tags.save(str(caminho), v2_version=4)

    assert await sync.find_duplicate_tracks(str(tmp_path)) == {}


def test_identidade_mp3_curto_ignora_rodape_id3v1(tmp_path):
    caminho = tmp_path / "a.mp3"
    audio = b"\xff\xfb\x90\x00" + b"\x00" * 65511
    rodape = b"TAG" + b"Antes".ljust(125, b"\x00")
    caminho.write_bytes(audio + rodape)
    head = tags_journal.read_head(str(caminho))
    antes = tags_journal._identidade_audio(str(caminho), head)

    caminho.write_bytes(audio + b"TAG" + b"Depois".ljust(125, b"\x00"))
    head = tags_journal.read_head(str(caminho))
    assert tags_journal._identidade_audio(str(caminho), head) == antes


def test_pending_legado_flac_sem_checksum_restaura(tmp_path):
    base = tmp_path / "cfg"
    base.mkdir()
    journal = tags_journal.Journal.create(str(base), mode="both", root=str(tmp_path))
    caminho = tmp_path / "a.flac"
    original = _flac_bytes(md5=bytes(16), artista=b"Antes") + b"audio"
    caminho.write_bytes(original)
    assert journal.begin(str(caminho)) is True
    # Pending antigo, sem audio_id, e gravação que mudou o tamanho
    # do cabeçalho antes da interrupção.
    pendente = journal.pending_paths()[0]
    dados = json.loads(open(pendente, encoding="utf-8").read())
    dados.pop("audio_id", None)
    open(pendente, "w", encoding="utf-8").write(json.dumps(dados))
    caminho.write_bytes(
        _flac_bytes(md5=bytes(16), artista=b"Depois com nome bem mais longo") + b"audio"
    )

    # Sem identidade confirmável, só a recuperação explícita promove.
    assert tags_journal.undo_run(str(base))["restored"] == 0
    assert journal.pending_paths()
    assert tags_journal.undo_run(str(base), force=True)["restored"] == 1
    assert caminho.read_bytes() == original


async def test_mp3_marcas_japonesas_e_simbolo_na_assinatura(tmp_path):
    quadro = (b"\xff\xfb\x90\x00" + b"\x00" * 413) * 200

    def _mp3(nome, titulo):
        caminho = tmp_path / nome
        caminho.write_bytes(quadro)
        tags = id3.ID3()
        tags.add(id3.TIT2(encoding=3, text=[titulo]))
        tags.add(id3.TPE1(encoding=3, text=["坂本龍一"]))
        tags.save(str(caminho), v2_version=4)

    _mp3("a.mp3", "はら")
    _mp3("b.mp3", "ばら")
    assert await sync.find_duplicate_tracks(str(tmp_path)) == {}

    for caminho in tmp_path.glob("*.mp3"):
        caminho.unlink()
    _mp3("a.mp3", "★")
    _mp3("b.mp3", "★")
    grupos = await sync.find_duplicate_tracks(str(tmp_path))
    assert len(grupos) == 1


def test_pending_legado_sem_checksum_nao_sobrescreve_substituto(tmp_path):
    base = tmp_path / "cfg"
    base.mkdir()
    journal = tags_journal.Journal.create(str(base), mode="both", root=str(tmp_path))
    caminho = tmp_path / "a.flac"
    caminho.write_bytes(_flac_bytes(md5=bytes(16), artista=b"Antes") + b"audio1")
    assert journal.begin(str(caminho)) is True
    pendente = journal.pending_paths()[0]
    dados = json.loads(open(pendente, encoding="utf-8").read())
    dados.pop("audio_id", None)
    open(pendente, "w", encoding="utf-8").write(json.dumps(dados))

    substituto = _flac_bytes(md5=b"\x02" * 16, artista=b"Outra") + b"audio2"
    caminho.write_bytes(substituto)
    assert tags_journal.undo_run(str(base))["restored"] == 0
    assert caminho.read_bytes() == substituto
    assert journal.pending_paths()


async def test_mp3_eszett_nao_colapsa_com_ss(tmp_path):
    quadro = (b"\xff\xfb\x90\x00" + b"\x00" * 413) * 200

    def _mp3(nome, titulo):
        caminho = tmp_path / nome
        caminho.write_bytes(quadro)
        tags = id3.ID3()
        tags.add(id3.TIT2(encoding=3, text=[titulo]))
        tags.add(id3.TPE1(encoding=3, text=["Artista"]))
        tags.save(str(caminho), v2_version=4)

    _mp3("a.mp3", "Maße")
    _mp3("b.mp3", "Masse")
    assert await sync.find_duplicate_tracks(str(tmp_path)) == {}

    (tmp_path / "b.mp3").unlink()
    _mp3("b.mp3", "MAẞE")
    assert len(await sync.find_duplicate_tracks(str(tmp_path))) == 1


async def test_mp3_sigma_final_grego_agrupa(tmp_path):
    quadro = (b"\xff\xfb\x90\x00" + b"\x00" * 413) * 200
    for nome, titulo in (("a.mp3", "ΦΩΣ.ΜΟΥ"), ("b.mp3", "φως.μου")):
        caminho = tmp_path / nome
        caminho.write_bytes(quadro)
        tags = id3.ID3()
        tags.add(id3.TIT2(encoding=3, text=[titulo]))
        tags.add(id3.TPE1(encoding=3, text=["Artista"]))
        tags.save(str(caminho), v2_version=4)

    assert len(await sync.find_duplicate_tracks(str(tmp_path))) == 1
