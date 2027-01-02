"""Retomada [INCOMPLETE], respiro capa/painel e hooks de letras/classe.

Regras: mesmo álbum incompleto não duplica nem rebaixa áudio;
existente completa tags/capa/letra; marcador só sai completo;
painel deixa exatamente um branco antes/depois; override de
letras declara a assinatura nova com classe.
"""

import inspect
import os
from types import SimpleNamespace

import pytest

from qobuz_dl import downloader, retry_missing, ui
from qobuz_dl import sentinel as sn
from qobuz_dl.letras import lyrics_engine as le
from qobuz_dl.qualidade_real import QualidadeReal

pytestmark = pytest.mark.unit

Q96 = QualidadeReal(formato="FLAC", bits=24, taxa_hz=96000)


# ------------------------------------------------------------------ marcador
@pytest.mark.parametrize(
    "nome,estado,limpo",
    [
        ("[INCOMPLETE] Album [FLAC 24]", "incomplete", "Album [FLAC 24]"),
        ("[incomplete]Album", "incomplete", "Album"),
        ("[INCOMPLETE]Album", "incomplete", "Album"),
        ("[in progress] Album", "in_progress", "Album"),
        ("Album [INCOMPLETE]", "ok", "Album [INCOMPLETE]"),
        ("Album", "ok", "Album"),
    ],
)
def test_marcador_variantes(nome, estado, limpo):
    assert downloader._estado_marcador_pasta(nome) == estado
    assert downloader._nome_sem_marcador_estado(nome) == limpo
    assert retry_missing._estado_pasta(nome) == estado


def test_retry_folder_variantes():
    for nome in ("[INCOMPLETE] Album", "[incomplete]Album", "[IN PROGRESS] Album"):
        assert retry_missing.album_folder_for_retry(
            os.path.join("musica", nome)
        ) == os.path.join("musica", "Album")


def _sentinela(pasta, album_id):
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / "01. Faixa 1.flac").write_bytes(b"x")
    sn.write_sentinel(
        pasta,
        sn.build_payload(
            "qobuz", album_id, "Album", "Artist", 1, [{"id": "1", "success": True}]
        ),
    )


def test_pasta_ambigua_identidade_desempata(tmp_path):
    outra = tmp_path / "Album [FLAC 16]"
    certa = tmp_path / "[incomplete]Album [FLAC 24]"
    _sentinela(outra, "outro")
    _sentinela(certa, "album-1")
    encontrada = downloader._pasta_existente_do_album(
        str(tmp_path), "Album [FLAC 24／96]", "album-1"
    )
    assert encontrada == str(certa)


def test_pasta_unica_de_outro_album_nao_e_adotada(tmp_path):
    outra = tmp_path / "[INCOMPLETE] Album [FLAC 24]"
    _sentinela(outra, "outro")
    assert (
        downloader._pasta_existente_do_album(
            str(tmp_path), "Album [FLAC 24／96]", "album-1"
        )
        is None
    )


# ------------------------------------------------------------------ letras
def _motor(auto=False):
    motor = object.__new__(le.LyricsEngine)
    motor.settings = SimpleNamespace(
        lyrics_translation_lang="pt-BR", lyrics_auto_translation=auto
    )
    return motor


def _candidata(language, kind="", bilingual=True, source="Musixmatch", sync=True):
    return SimpleNamespace(
        text="[00:01.00] verso" if sync else "verso sem tempo",
        language=language,
        translation_kind=kind,
        bilingual=bilingual,
        synchronized=sync,
        source=source,
        estruturada=None,
    )


def _com_atual(idioma, fn):
    token = le._CASCATA.set({"idioma_atual": idioma, "reserva": None})
    try:
        return fn()
    finally:
        le._CASCATA.reset(token)


def test_hooks_declaram_classe():
    for nome in (
        "_provedor_pode_melhorar",
        "_candidata_melhor",
        "_candidata_final_melhor",
    ):
        params = inspect.signature(getattr(le.LyricsEngine, nome)).parameters
        assert "classe_atual" in params, nome
    params = inspect.signature(le.LyricsEngine._deliver).parameters
    for nome in ("destinos", "lyrics_separate_translation", "forcar"):
        assert nome in params


def test_provedor_qualquer_vale_com_classe_fora_do_alvo():
    motor = _motor()
    for classe in (2, 3):
        assert motor._provedor_pode_melhorar(
            "_provider_lrclib", 1, "humana", classe_atual=classe
        )


def test_classe_decide_antes_do_rank_sem_rebaixar():
    motor = _motor(auto=True)
    # PT humana (classe 0) vence es+en (classe 2) em rank pior.
    assert _com_atual(
        "es+en",
        lambda: motor._candidata_melhor(
            _candidata("es+pt", "humana", source="LRCLIB"),
            "_provider_lrclib",
            1,
            "humana",
            classe_atual=2,
        ),
    )
    # es+en nunca rebaixa PT gravada, nem com force.
    assert not _com_atual(
        "es+pt",
        lambda: motor._candidata_melhor(
            _candidata("es+en", "humana"),
            "_provider_musixmatch",
            9,
            "humana",
            forcar=True,
            classe_atual=0,
        ),
    )
    # Plain nunca vence, mesmo com classe melhor.
    assert not _com_atual(
        "es+en",
        lambda: motor._candidata_melhor(
            _candidata("es+pt", "humana", sync=False),
            "_provider_musixmatch",
            9,
            "humana",
            classe_atual=2,
        ),
    )


def test_mesma_classe_en_reserva_vence_outra():
    # Sem opt-in de automática: es+en e es+fr são a mesma classe
    # (bilíngue fora do alvo) e a reserva EN decide no desempate.
    motor = _motor(auto=False)
    assert _com_atual(
        "es+fr",
        lambda: motor._candidata_melhor(
            _candidata("es+en", "humana"),
            "_provider_musixmatch",
            3,
            "humana",
            classe_atual=2,
        ),
    )
    assert not _com_atual(
        "es+en",
        lambda: motor._candidata_melhor(
            _candidata("es+fr", "humana"),
            "_provider_musixmatch",
            3,
            "humana",
            classe_atual=2,
        ),
    )


# ------------------------------------------------------------------ respiro
@pytest.fixture
def terminal_capturado(monkeypatch):
    escritos = []
    monkeypatch.setattr(ui, "raw_width", lambda *a, **k: 80)
    monkeypatch.setattr(ui._terminal, "quiet", False)
    monkeypatch.setattr(ui._terminal, "_ultima_linha_vazia", True)
    monkeypatch.setattr(ui._terminal, "_teve_saida", False)
    # Captura na escrita final do terminal: ui.emit/blank/separator
    # passam pelo estado real de respiro (monkeypatch de ui.emit
    # bypassaria o registro da última linha).
    monkeypatch.setattr(
        ui._terminal,
        "_saida",
        lambda texto, end="\n": escritos.append(str(texto) + end),
    )
    return escritos


def test_painel_capa_um_branco_so(terminal_capturado):
    ui.emit("antes")
    ui.Painel("ÁLBUM").kv("Título", "X").emit()
    ui.ok("Capa salva: cover.jpg")
    texto = "".join(terminal_capturado)
    assert "antes\n\n╭" in texto
    assert "╯\n\n[+] Capa salva" in texto
    assert "\n\n\n" not in texto


def test_separator_apos_painel_nao_dobra_branco(terminal_capturado):
    ui.Painel("ÁLBUM").kv("Título", "X").emit()
    ui.separator()
    ui.blank()
    ui.emit("")
    ui.emit("seguinte")
    texto = "".join(terminal_capturado)
    assert "╯\n\nseguinte\n" in texto
    assert "\n\n\n" not in texto


def test_branco_antes_nao_dobra_lead(terminal_capturado):
    ui.emit("antes")
    ui.blank()
    ui.Painel("ÁLBUM").kv("Título", "X").emit()
    texto = "".join(terminal_capturado)
    assert "antes\n\n╭" in texto
    assert "\n\n\n" not in texto


# ------------------------------------------------------------------ álbum
@pytest.fixture
def no_http_session(monkeypatch):
    class FakeSession:
        async def aclose(self):
            return None

    monkeypatch.setattr(downloader.httpx, "AsyncClient", lambda *a, **k: FakeSession())


def _album_meta():
    tracks = [
        {
            "id": f"track-{i}",
            "title": f"Faixa {i}",
            "track_number": i,
            "media_number": 1,
            "streamable": True,
            "maximum_bit_depth": 24,
            "maximum_sampling_rate": 96,
            "performer": {"name": "Artist"},
        }
        for i in (1, 2)
    ]
    return {
        "id": "album-1",
        "streamable": True,
        "title": "Album",
        "url": "album-url",
        "release_date_original": "2024-01-01",
        "artist": {"name": "Artist"},
        "image": {"large": "https://example.test/cover.jpg"},
        "tracks": {"items": tracks},
        "tracks_count": 2,
        "media_count": 1,
    }


async def _rodar_retomada(monkeypatch, tmp_path, pasta_inicial, falhas=()):
    meta = _album_meta()

    async def get_album_meta(item_id):
        return meta

    obj = downloader.Download(
        SimpleNamespace(get_album_meta=get_album_meta),
        "album-1",
        str(tmp_path),
        27,
        fetch_lyrics=False,
    )

    async def get_format(*args, **kwargs):
        return ("flac", True, 24, 96000)

    monkeypatch.setattr(obj, "_get_format", get_format)
    monkeypatch.setattr(downloader, "print_download_header", lambda *a, **k: None)
    monkeypatch.setattr(downloader.ui, "summary_downloads", lambda *a, **k: None)

    vistos = []

    async def fake_process_track(idx, track, *, dirn, sentinel_tracks=None, **kwargs):
        vistos.append((str(track["id"]), dirn, obj.retomada_incompleta))
        if str(track["id"]) in falhas:
            if sentinel_tracks is not None:
                sentinel_tracks[str(track["id"])] = {"success": False}
            return False
        caminho = os.path.join(
            dirn, f"{track['track_number']:02d}. {track['title']}.flac"
        )
        if not os.path.exists(caminho):
            with open(caminho, "wb") as arquivo:
                arquivo.write(b"fake")
        if sentinel_tracks is not None:
            sentinel_tracks[str(track["id"])] = {
                "success": True,
                "path": os.path.relpath(caminho, dirn),
                "qualidade_real": Q96,
                "tier_entregue": 7,
                "fallback": False,
            }
        return True

    monkeypatch.setattr(obj, "_process_track", fake_process_track)
    resultado = await obj.download_release()
    pastas = sorted(
        p for p in tmp_path.rglob("*") if p.is_dir() and p.parent != tmp_path
    )
    return resultado, vistos, pastas


async def test_retomada_variante_completa_sem_duplicar(
    monkeypatch, tmp_path, no_http_session
):
    # Descobre a pasta-base pelo formato padrão rodando uma vez seria
    # circular; a pasta incompleta fica onde o álbum limpo ficaria.
    base = tmp_path / "Desconhecido"
    incompleta = base / "[incomplete]Artist - Album (2024) [FLAC 24]"
    incompleta.mkdir(parents=True)
    (incompleta / "01. Faixa 1.flac").write_bytes(b"existente")
    resultado, vistos, pastas = await _rodar_retomada(monkeypatch, tmp_path, incompleta)
    assert resultado is True
    assert vistos and all(retomada for _tid, _dirn, retomada in vistos)
    nomes = [p.name for p in pastas]
    assert not any(
        "INCOMPLETE" in n.upper() or "IN PROGRESS" in n.upper() for n in nomes
    ), nomes
    albuns = [p for p in pastas if "Album" in p.name]
    assert len(albuns) == 1, nomes
    assert (albuns[0] / "01. Faixa 1.flac").read_bytes() == b"existente"
    assert (albuns[0] / "02. Faixa 2.flac").exists()


async def test_retomada_falha_mantem_incomplete(monkeypatch, tmp_path, no_http_session):
    base = tmp_path / "Desconhecido"
    incompleta = base / "[INCOMPLETE] Artist - Album (2024) [FLAC 24／96]"
    incompleta.mkdir(parents=True)
    (incompleta / "01. Faixa 1.flac").write_bytes(b"existente")
    resultado, _vistos, pastas = await _rodar_retomada(
        monkeypatch, tmp_path, incompleta, falhas={"track-2"}
    )
    assert resultado is False
    nomes = [p.name for p in pastas]
    assert any(n.startswith("[INCOMPLETE]") for n in nomes), nomes
    assert not any(n.startswith("[IN PROGRESS]") for n in nomes), nomes


# ------------------------------------------------------- faixa existente
def _download_fake(tmp_path, monkeypatch, *, retomada=True, force=False):
    obj = object.__new__(downloader.Download)
    obj.settings = SimpleNamespace(
        legacy_charmap=False,
        multiple_disc_one_dir=False,
        multiple_disc_prefix="CD",
        verify_after_download=False,
        max_workers=1,
        lyrics_destino_nenhum=False,
    )
    obj.quality = 5  # config em MP3
    obj.embed_art = True
    obj.fetch_lyrics = False
    obj.is_playlist = False
    obj.playlist_as_albums = False
    obj.track_format = "{track_number}. {track_title}"
    obj.retomada_incompleta = retomada
    obj.force_download = force
    obj.last_downloaded_file = None
    monkeypatch.setattr(
        obj,
        "_get_filename_attr",
        lambda *a, **k: {
            "track_number": "01",
            "track_title": "Faixa 1",
            "track_title_base": "Faixa 1",
            "album_title": "Album",
            "album_title_base": "Album",
            "version": "",
            "explicit": "",
            "ExplicitFlag": "",
        },
    )
    monkeypatch.setattr(downloader, "qualidade_do_arquivo", lambda caminho: Q96)
    return obj


async def test_existente_flac_com_config_mp3_completa_sem_duplicar(
    monkeypatch, tmp_path
):
    existente = tmp_path / "01. Faixa 1.flac"
    existente.write_bytes(b"audio-existente")
    obj = _download_fake(tmp_path, monkeypatch)
    monkeypatch.setattr(
        downloader, "scan_dest_folder", lambda root: {"track-1": str(existente)}
    )
    completadas = []

    async def completar(final_file, root_dir, *args, **kwargs):
        completadas.append(final_file)
        return True

    monkeypatch.setattr(obj, "_completar_faixa_existente", completar)
    outcome = {}
    ok = await obj._download_and_tag_impl(
        str(tmp_path),
        1,
        {
            "url": "https://example.test/faixa.mp3",
            "bit_depth": 16,
            "sampling_rate": 44.1,
        },
        {"id": "track-1", "title": "Faixa 1", "track_number": 1, "media_number": 1},
        {"title": "Album", "media_count": 1},
        False,
        True,  # is_mp3 pela config atual
        outcome_out=outcome,
    )
    assert ok is True
    assert completadas == [str(existente)]
    assert outcome["outcome"] == "existing"
    assert outcome["qualidade_real"] == Q96  # real do arquivo, sem rebaixar
    assert not (tmp_path / "01. Faixa 1.mp3").exists()
    assert existente.read_bytes() == b"audio-existente"


async def test_force_nao_pula_existente(monkeypatch, tmp_path):
    existente = tmp_path / "01. Faixa 1.mp3"
    existente.write_bytes(b"audio-existente")
    obj = _download_fake(tmp_path, monkeypatch, force=True)
    completadas = []

    async def completar(*args, **kwargs):
        completadas.append(args)
        return True

    monkeypatch.setattr(obj, "_completar_faixa_existente", completar)
    # Sem URL no stream, o force cai no download (e falha aqui) em
    # vez de pular/completar o existente; o arquivo fica intacto.
    ok = await obj._download_and_tag_impl(
        str(tmp_path),
        1,
        {},
        {"id": "track-1", "title": "Faixa 1", "track_number": 1, "media_number": 1},
        {"title": "Album", "media_count": 1},
        False,
        True,
    )
    assert ok is False
    assert completadas == []
    assert existente.read_bytes() == b"audio-existente"


async def test_mesmo_nome_outra_faixa_nao_recebe_tags(monkeypatch, tmp_path):
    # Dois "Intro": o ocupante é a faixa 1; a 2 não completa nele
    # nem conta como existente -- baixa em nome distinto.
    ocupante = tmp_path / "01. Faixa 1.mp3"
    ocupante.write_bytes(b"audio-da-outra")
    obj = _download_fake(tmp_path, monkeypatch)
    obj.quality = 5
    monkeypatch.setattr(
        downloader,
        "read_track_id",
        lambda caminho: "track-1" if str(caminho) == str(ocupante) else None,
    )
    monkeypatch.setattr(downloader, "scan_dest_folder", lambda root: {})
    completadas = []

    async def completar(*args, **kwargs):
        completadas.append(args)
        return True

    monkeypatch.setattr(obj, "_completar_faixa_existente", completar)
    # Sem URL, o download da faltante falha aqui -- mas não toca o
    # ocupante nem o dá como concluído.
    ok = await obj._download_and_tag_impl(
        str(tmp_path),
        1,
        {},
        {"id": "track-2", "title": "Faixa 1", "track_number": 1, "media_number": 1},
        {"title": "Album", "media_count": 1},
        False,
        True,
    )
    assert ok is False
    assert completadas == []
    assert ocupante.read_bytes() == b"audio-da-outra"


async def test_retry_variante_canonica_nao_vira_sucesso(tmp_path):
    from qobuz_dl import postprocess

    variante = tmp_path / "[incomplete]Album"
    variante.mkdir()
    report = {
        "tipo": "album",
        "identificacao": {"id": "A1", "titulo": "Album"},
        "faixas": [
            {
                "numero": "01",
                "id": "1",
                "identificacao": {"titulo": "Faixa"},
                "download": {"situacao": "falha", "motivo": "erro"},
            }
        ],
    }
    (variante / postprocess.REPORT_FILENAME).write_text(
        __import__("json").dumps(report), encoding="utf-8"
    )
    pendente = retry_missing.read_pending(str(variante))
    assert pendente is not None

    class App:
        async def retry_album(self, album_id, album_dir, track_ids):
            # Downloader normaliza a variante p/ o marcador canônico
            # e a faixa falha de novo: relatório fica no novo nome.
            canonica = tmp_path / "[INCOMPLETE] Album"
            variante.rename(canonica)
            return False

    counts = await retry_missing.retry_album_folder(App(), pendente)
    assert counts["baixadas"] == 0
    assert counts["falhas"] == 1


async def test_completar_passa_idioma_gravada(monkeypatch, tmp_path):
    arquivo = tmp_path / "01. Faixa 1.flac"
    arquivo.write_bytes(b"audio")
    obj = object.__new__(downloader.Download)
    obj.settings = SimpleNamespace(
        max_workers=1,
        lyrics_translation_lang="pt-BR",
        lyrics_auto_translation=False,
        lyrics_format="lrc",
        lyrics_location="embutida",
        lyrics_word_sync=False,
        lyrics_translation_layout="juntas",
        lyrics_destino_nenhum=False,
    )
    obj.embed_art = False
    obj.fetch_lyrics = True
    chamadas = {}

    class Motor:
        def fetch_and_inject(self, **kwargs):
            chamadas.update(kwargs)
            return {"success": False}

    obj.lyrics_engine = Motor()

    async def sem_letra_qobuz(track_id, language=None):
        return None

    obj._fetch_qobuz_lyrics_json = sem_letra_qobuz
    monkeypatch.setattr(downloader.metadata, "tag_flac", lambda *a, **k: None)
    monkeypatch.setattr(downloader, "auditar_faixa_existente", lambda *a, **k: ())
    import qobuz_dl.letras.retro_tagger as rt

    monkeypatch.setattr(
        rt,
        "inspect_existing_lyrics",
        lambda *a, **k: {"has_lyrics": True, "language": "es+en"},
    )
    ok = await obj._completar_faixa_existente(
        str(arquivo),
        str(tmp_path),
        {"id": "track-1", "title": "Faixa 1", "album": {"title": "Album"}},
        {"title": "Album"},
        is_track=False,
    )
    assert ok is True
    assert chamadas["current_language"] == "es+en"


def test_ajuste_windows_preserva_id_distinto():
    from qobuz_dl.auxiliares.plataforma import ajustar_nome_faixa

    # Pasta fixa (não tmp_path): no runner Windows o tmp já é longo
    # e estourava o limite antes do ajuste que o teste quer provar.
    pasta = "C:\\Musica\\" + "p" * 170
    a = ajustar_nome_faixa(
        pasta, "MúsicaA [111111111].flac", track_id="111111111", sistema="win32"
    )
    b = ajustar_nome_faixa(
        pasta, "MúsicaA [111111112].flac", track_id="111111112", sistema="win32"
    )
    assert a != b
    assert "[111111111]" in a and "[111111112]" in b


# ------------------------------------------------- cobertura dos ramos
def test_pasta_limpa_e_incompleta_mesmo_album_escolhe_incompleta(tmp_path):
    limpa = tmp_path / "Album [FLAC 24]"
    incompleta = tmp_path / "[INCOMPLETE] Album [FLAC 24]"
    _sentinela(limpa, "album-1")
    _sentinela(incompleta, "album-1")
    encontrada = downloader._pasta_existente_do_album(
        str(tmp_path), "Album [FLAC 24／96]", "album-1"
    )
    assert encontrada == str(incompleta)
    assert limpa.exists()  # limpa não é mesclada nem apagada


def test_duas_incompletas_mesmo_album_nao_escolhe(tmp_path):
    _sentinela(tmp_path / "[INCOMPLETE] Album [FLAC 24]", "album-1")
    _sentinela(tmp_path / "[incomplete]Album [FLAC 16]", "album-1")
    assert (
        downloader._pasta_existente_do_album(
            str(tmp_path), "Album [FLAC 24／96]", "album-1"
        )
        is None
    )


def _obj_completar(monkeypatch, *, fetch_lyrics=False):
    obj = object.__new__(downloader.Download)
    obj.settings = SimpleNamespace(
        max_workers=1,
        lyrics_translation_lang="pt-BR",
        lyrics_auto_translation=False,
        lyrics_format="lrc",
        lyrics_location="embutida",
        lyrics_word_sync=False,
        lyrics_translation_layout="juntas",
        lyrics_destino_nenhum=False,
    )
    obj.embed_art = False
    obj.fetch_lyrics = fetch_lyrics
    return obj


async def test_completar_capa_falha_e_tag_falha_mantem_incompleto(
    monkeypatch, tmp_path
):
    import asyncio

    arquivo = tmp_path / "01. Faixa 1.flac"
    arquivo.write_bytes(b"audio")
    obj = _obj_completar(monkeypatch)

    async def capa_quebrada():
        raise RuntimeError("sem capa")

    def tag_quebrada(*a, **k):
        raise RuntimeError("tag ruim")

    monkeypatch.setattr(downloader.metadata, "tag_flac", tag_quebrada)
    ok = await obj._completar_faixa_existente(
        str(arquivo),
        str(tmp_path),
        {"id": "track-1", "title": "Faixa 1", "album": {"title": "Album"}},
        {"title": "Album"},
        is_track=False,
        cover_task=asyncio.ensure_future(capa_quebrada()),
    )
    assert ok is False


async def test_completar_sem_letra_e_com_falhas_de_letra(monkeypatch, tmp_path):
    arquivo = tmp_path / "01. Faixa 1.mp3"
    arquivo.write_bytes(b"audio")
    monkeypatch.setattr(downloader.metadata, "tag_mp3", lambda *a, **k: None)
    monkeypatch.setattr(
        downloader,
        "auditar_faixa_existente",
        lambda *a, **k: (
            ()
            if not k.get("fetch_lyrics") or k.get("letra_ausencia_provada")
            else ("letras",)
        ),
    )
    meta = {"id": "track-1", "title": "Faixa 1", "album": {"title": "Album"}}

    # Sem buscar letra: tags bastam.
    obj = _obj_completar(monkeypatch, fetch_lyrics=False)
    assert await obj._completar_faixa_existente(
        str(arquivo), str(tmp_path), dict(meta), {"title": "Album"}, is_track=False
    )

    # Letra do Qobuz e inspeção da gravada explodem: segue sem
    # derrubar a faixa (motor recebe None e idioma vazio).
    obj = _obj_completar(monkeypatch, fetch_lyrics=True)
    chamadas = {}

    class Motor:
        def fetch_and_inject(self, **kwargs):
            chamadas.update(kwargs)
            return {"success": False}

    obj.lyrics_engine = Motor()

    async def explode(track_id, language=None):
        raise RuntimeError("api fora")

    obj._fetch_qobuz_lyrics_json = explode
    import qobuz_dl.letras.retro_tagger as rt

    def inspect_explode(*a, **k):
        raise RuntimeError("leitura ruim")

    monkeypatch.setattr(rt, "inspect_existing_lyrics", inspect_explode)
    # Erro de letra não vira completo: parcial honesto (False).
    assert not await obj._completar_faixa_existente(
        str(arquivo), str(tmp_path), dict(meta), {"title": "Album"}, is_track=False
    )
    assert chamadas["qobuz_lyrics_response"] is None
    assert chamadas["current_language"] == ""


async def _process_track_retomada(monkeypatch, tmp_path, *, verify, integridade=True):
    import asyncio

    existente = tmp_path / "01. Faixa 1.flac"
    existente.write_bytes(b"audio")
    monkeypatch.setattr(
        downloader, "scan_dest_folder", lambda root: {"1": str(existente)}
    )
    monkeypatch.setattr(
        downloader,
        "verify_audio_integrity",
        lambda caminho: (integridade, "" if integridade else "corrompido"),
    )
    chamadas = []

    async def report_track(i, t_num, status, motivo="", letras=None):
        chamadas.append(status)

    async def get_track_url(track_id, fmt_id):
        raise AssertionError("retomada local não pede stream")

    async def download_and_tag(*args, **kwargs):
        return True

    obj = SimpleNamespace(
        quality=6,
        client=SimpleNamespace(get_track_url=get_track_url),
        retomada_incompleta=True,
        force_download=False,
        settings=SimpleNamespace(verify_after_download=verify, max_workers=1),
        _download_and_tag=download_and_tag,
    )
    faixa = {"id": 1, "track_number": 1, "title": "Faixa 1", "streamable": False}
    resultado = await downloader.Download._process_track(
        obj,
        0,
        faixa,
        dirn=str(tmp_path),
        album_meta={},
        is_multiple=False,
        is_parallel=False,
        position_pool=None,
        semaphore=asyncio.Semaphore(1),
        report_track=report_track,
    )
    return resultado, chamadas


async def test_process_track_retomada_local_sem_stream(monkeypatch, tmp_path):
    # Catálogo virou indisponível, mas o áudio local completa.
    resultado, chamadas = await _process_track_retomada(
        monkeypatch, tmp_path, verify=False
    )
    assert resultado is True
    assert chamadas == ["ok"]


async def test_process_track_retomada_local_corrompido_volta_ao_fluxo(
    monkeypatch, tmp_path
):
    # Verificação reprova a cópia local: sem atalho, faixa
    # indisponível no catálogo é pulada (reposicao vem do fluxo
    # normal quando há stream).
    resultado, chamadas = await _process_track_retomada(
        monkeypatch, tmp_path, verify=True, integridade=False
    )
    assert resultado == "skipped"
    assert chamadas == ["pulada"]


async def test_process_track_retomada_scan_falha_segue_normal(monkeypatch, tmp_path):
    import asyncio

    def scan_explode(root):
        raise RuntimeError("scan ruim")

    monkeypatch.setattr(downloader, "scan_dest_folder", scan_explode)
    chamadas = []

    async def report_track(i, t_num, status, motivo="", letras=None):
        chamadas.append(status)

    obj = SimpleNamespace(
        quality=6,
        client=SimpleNamespace(),
        retomada_incompleta=True,
        settings=SimpleNamespace(verify_after_download=False, max_workers=1),
    )
    faixa = {"id": 1, "track_number": 1, "title": "Faixa 1", "streamable": False}
    resultado = await downloader.Download._process_track(
        obj,
        0,
        faixa,
        dirn=str(tmp_path),
        album_meta={},
        is_multiple=False,
        is_parallel=False,
        position_pool=None,
        semaphore=asyncio.Semaphore(1),
        report_track=report_track,
    )
    assert resultado == "skipped"
    assert chamadas == ["pulada"]


def test_vt_windows_com_e_sem_windll(monkeypatch):
    import ctypes

    from qobuz_dl.auxiliares import plataforma

    if hasattr(ctypes, "windll"):
        monkeypatch.delattr(ctypes, "windll")
    assert plataforma._habilitar_vt_windows() is False

    modos = []

    class Kernel32:
        def GetStdHandle(self, handle_id):
            return handle_id

        def GetConsoleMode(self, handle, modo_ref):
            return True

        def SetConsoleMode(self, handle, modo):
            modos.append((handle, modo))

    monkeypatch.setattr(
        ctypes, "windll", SimpleNamespace(kernel32=Kernel32()), raising=False
    )
    assert plataforma._habilitar_vt_windows() is True
    assert [handle for handle, _modo in modos] == [-11, -12]
    assert all(modo & 0x0004 for _handle, modo in modos)


def test_painel_always_e_resumo_respiro(terminal_capturado):
    ui.emit_box("TÍTULO", ["linha"], always=True)
    ui.summary("RESUMO", [("Baixadas", "1/1", "ok")])
    ui.ok("seguinte")
    texto = "".join(terminal_capturado)
    assert "\n\n\n" not in texto
    assert "seguinte" in texto


async def test_retry_relatorio_sem_pendencias_conta_baixada(tmp_path):
    from qobuz_dl import postprocess

    pasta = tmp_path / "[INCOMPLETE] Album"
    pasta.mkdir()
    report = {
        "tipo": "album",
        "identificacao": {"id": "A1", "titulo": "Album"},
        "faixas": [
            {
                "numero": "01",
                "id": "1",
                "identificacao": {"titulo": "Faixa"},
                "download": {"situacao": "falha", "motivo": "erro"},
            }
        ],
    }
    (pasta / postprocess.REPORT_FILENAME).write_text(
        __import__("json").dumps(report), encoding="utf-8"
    )
    pendente = retry_missing.read_pending(str(pasta))
    assert pendente is not None

    class App:
        async def retry_album(self, album_id, album_dir, track_ids):
            # Completou: pasta limpa e relatório sem pendências.
            limpa = tmp_path / "Album"
            pasta.rename(limpa)
            report["faixas"][0]["download"] = {"situacao": "ok"}
            (limpa / postprocess.REPORT_FILENAME).write_text(
                __import__("json").dumps(report), encoding="utf-8"
            )
            return True

    counts = await retry_missing.retry_album_folder(App(), pendente)
    assert counts == {
        "baixadas": 1,
        "indisponiveis": 0,
        "falhas": 0,
        "parciais": 0,
    }


async def test_retry_sem_relatorio_nao_vira_sucesso(tmp_path):
    from qobuz_dl import postprocess

    pasta = tmp_path / "[INCOMPLETE] Album"
    pasta.mkdir()
    report = {
        "tipo": "album",
        "identificacao": {"id": "A1", "titulo": "Album"},
        "faixas": [
            {
                "numero": "01",
                "id": "1",
                "identificacao": {"titulo": "Faixa"},
                "download": {"situacao": "falha", "motivo": "erro"},
            }
        ],
    }
    (pasta / postprocess.REPORT_FILENAME).write_text(
        __import__("json").dumps(report), encoding="utf-8"
    )
    pendente = retry_missing.read_pending(str(pasta))
    assert pendente is not None

    class App:
        async def retry_album(self, album_id, album_dir, track_ids):
            # Relatório some: sem prova, segue falha (nunca baixada).
            (pasta / postprocess.REPORT_FILENAME).unlink()
            return False

    counts = await retry_missing.retry_album_folder(App(), pendente)
    assert counts["baixadas"] == 0
    assert counts["falhas"] == 1


def test_classe_atual_estranha_nao_derruba_hooks(monkeypatch):
    motor = _motor()
    # Classe não comparável: hook cai na regra histórica.
    assert isinstance(
        motor._provedor_pode_melhorar(
            "_provider_lrclib", 1, "humana", classe_atual="x"
        ),
        bool,
    )
    assert isinstance(
        _com_atual(
            "es+en",
            lambda: motor._candidata_melhor(
                _candidata("es+pt", "humana"),
                "_provider_musixmatch",
                3,
                "humana",
                classe_atual=object(),
            ),
        ),
        bool,
    )

    # Núcleo cuja _classe_candidata explode: penalidade local decide.
    def explode(self, candidate, assumida=False):
        raise RuntimeError("núcleo antigo")

    monkeypatch.setattr(
        le._nucleo.LyricsEngine, "_classe_candidata", explode, raising=False
    )
    assert (
        motor._classe_da_candidata(_candidata("es+en", "humana"), assumido=False) == 2
    )
