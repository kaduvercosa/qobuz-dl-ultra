"""Estado/journal/links/fila em lote: sem O(N²) e com crash-safety.

Cobre a fatia de desempenho dos outros modos: links de playlist em lote,
sync indexado, fila em lote, progressos append-only (tags/lyrics), journal
de tags com pending pequeno e paralelo, diário de duplicates antes de
mover e relatório com qualidade na gravação única do finalize.
"""

import asyncio
import json
import os
import threading

import pytest

from qobuz_dl import duplicates_cmd as dup
from qobuz_dl import playlist_links as pl
from qobuz_dl import sync_playlist as sync_module
from qobuz_dl import tags_journal as tj
from qobuz_dl.auxiliares import fila as fila_mod
from qobuz_dl.auxiliares import postprocess as pp
from qobuz_dl.lyrics_progress import LyricsProgress
from qobuz_dl.tags import tags_progress as _tags_progress
from qobuz_dl.tags_progress import Progress

pytestmark = pytest.mark.unit


def _arq(pasta, nome, dados=b"x"):
    caminho = os.path.join(str(pasta), nome)
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    with open(caminho, "wb") as f:
        f.write(dados)
    return caminho


# --------------------------------------------------------------- links em lote
def test_add_e_remove_links_uma_leitura_uma_gravacao(tmp_path, monkeypatch):
    pl_dir = str(tmp_path / "Playlist" / "P")
    alvos = [_arq(tmp_path, f"Album/{i}.flac") for i in range(50)]
    leituras, gravacoes = [], []
    load_real, save_real = pl.load_links, pl.save_links
    monkeypatch.setattr(pl, "load_links", lambda d: leituras.append(d) or load_real(d))
    monkeypatch.setattr(
        pl, "save_links", lambda d, links: gravacoes.append(d) or save_real(d, links)
    )
    assert pl.add_links(pl_dir, [(i, alvo) for i, alvo in enumerate(alvos)]) == 50
    assert len(leituras) == 1 and len(gravacoes) == 1
    assert len(pl.load_links(pl_dir)) == 50
    # Repetir o mesmo lote não regrava nada.
    assert pl.add_links(pl_dir, [(i, alvo) for i, alvo in enumerate(alvos)]) == 0
    assert len(gravacoes) == 1
    assert pl.remove_links(pl_dir, list(range(50))) == 50
    assert len(gravacoes) == 2
    assert not os.path.exists(os.path.join(pl_dir, pl.LINKS_FILENAME))


def test_link_existing_tracks_em_lote_com_guardas(tmp_path):
    pl_dir = str(tmp_path / "Playlist" / "P")
    os.makedirs(pl_dir)
    fora = _arq(tmp_path, "Album/a.flac")
    dentro = _arq(pl_dir, "b.flac")
    criados = pl.link_existing_tracks(
        pl_dir, [(1, fora), (2, dentro), (3, str(tmp_path / "sumiu.flac"))]
    )
    assert criados == 1
    assert list(pl.load_links(pl_dir)) == ["1"]


# ------------------------------------------------------------- sync indexado
def _item(tid, title, artist="Radiohead", isrc=""):
    return {
        "id": tid,
        "title": title,
        "isrc": isrc,
        "performer": {"name": artist},
        "album": {"artist": {"name": artist}},
    }


def test_casar_sem_tag_indexado_sem_renormalizar(monkeypatch):
    n = 60
    por_arquivo = {
        f"/m/{i:03d}.flac": (f"ISRC{i:05d}", f"Música {i}", "Radiohead")
        for i in range(n)
    }
    monkeypatch.setattr(
        sync_module,
        "_ler_tags_basicas",
        lambda p: dict(
            zip(("isrc", "title", "artist"), por_arquivo.get(p, ("", "", "")))
        ),
    )
    chamadas = []
    chave_real = sync_module._chave_texto

    def contando(texto):
        chamadas.append(texto)
        return chave_real(texto)

    monkeypatch.setattr(sync_module, "_chave_texto", contando)
    pendentes = {
        str(i): _item(str(i), f"Música {i}", isrc=f"ISRC{i:05d}") for i in range(n)
    }
    casados = sync_module._casar_sem_tag(list(por_arquivo), pendentes)
    assert len(casados) == n
    # Normalização linear (arquivos + pendentes), nunca pendentes × arquivos.
    assert len(chamadas) < 10 * n


def test_casar_sem_tag_isrc_vence_titulo_e_nao_reusa_arquivo(monkeypatch):
    por_arquivo = {
        "/m/a.flac": ("AAA111", "Creep", "Radiohead"),
        "/m/b.flac": ("BBB222", "Creep", "Radiohead feat. Alguém"),
    }
    monkeypatch.setattr(
        sync_module,
        "_ler_tags_basicas",
        lambda p: dict(
            zip(("isrc", "title", "artist"), por_arquivo.get(p, ("", "", "")))
        ),
    )
    pendentes = {
        "1": _item("1", "Creep", isrc="BBB222"),  # ISRC manda: casa b
        "2": _item("2", "Creep"),  # título+artista: sobra a
        "3": _item("3", "Creep"),  # nada sobra
    }
    assert sync_module._casar_sem_tag(list(por_arquivo), pendentes) == {
        "1": "/m/b.flac",
        "2": "/m/a.flac",
    }


# ------------------------------------------------------------------ fila lote
ALBUM = "https://play.qobuz.com/album/abc123"
PLAYLIST = "https://play.qobuz.com/playlist/55"
FAIXA = "https://play.qobuz.com/track/99"


def test_adicionar_varios_posicoes_repetidos_e_invalidos(tmp_path):
    fila = fila_mod.Fila(str(tmp_path / "fila"))
    fila.adicionar(ALBUM)
    adicoes = fila.adicionar_varios([PLAYLIST, ALBUM, PLAYLIST, "lixo", FAIXA])
    assert [(a.resultado, a.posicao) for a in adicoes] == [
        ("novo", 2),
        ("repetido", 1),
        ("repetido", 2),
        ("invalido", 0),
        ("novo", 3),
    ]
    assert [item.link for item in fila.pendentes()] == [ALBUM, PLAYLIST, FAIXA]


def test_nomes_dos_links_uma_leitura_uma_gravacao(tmp_path, monkeypatch):
    fila = fila_mod.Fila(str(tmp_path / "fila"))
    leituras, gravacoes = [], []
    nomes_real, guardar_real = fila.nomes, fila.guardar_nomes
    monkeypatch.setattr(fila, "nomes", lambda: leituras.append(1) or nomes_real())
    monkeypatch.setattr(
        fila,
        "guardar_nomes",
        lambda novos: gravacoes.append(novos) or guardar_real(novos),
    )
    links = [ALBUM, PLAYLIST, ALBUM]
    nomes = fila.nomes_dos_links(links, buscar=lambda link, _t: f"Nome {link[-3:]}")
    assert nomes[0] == nomes[2] and nomes[1] != nomes[0]
    # 1 leitura do lote + 1 do merge sob trava; 1 gravação só.
    assert len(leituras) == 2 and len(gravacoes) == 1
    assert len(fila.nomes()) == 2


def test_reivindicar_nao_rele_a_pasta_a_cada_link(tmp_path, monkeypatch):
    fila = fila_mod.Fila(str(tmp_path / "fila"))
    links = [f"https://play.qobuz.com/album/{i}" for i in range(20)]
    fila.adicionar_varios(links)
    listagens = []
    pendentes_real = fila.pendentes
    monkeypatch.setattr(
        fila, "pendentes", lambda: listagens.append(1) or pendentes_real()
    )
    reivindicados = []
    while (item := fila.reivindicar()) is not None:
        reivindicados.append(item.link)
        fila.concluir(item)
    assert reivindicados == links
    # Uma listagem para o snapshot + a recarga final vazia, não uma por link.
    assert len(listagens) <= 2


# ------------------------------------------------------- progressos append-only
def _rasgar(caminho, fragmento: bytes):
    with open(caminho, "ab") as f:
        f.write(fragmento)  # sem \n: linha truncada de uma queda


def test_tags_progress_linha_rasgada_multibyte_e_resume(tmp_path):
    pasta, config = tmp_path / "musicas", str(tmp_path / "cfg")
    pasta.mkdir()
    a = _arq(pasta, "a.flac")
    b = _arq(pasta, "b.flac")
    p = Progress.open(config, str(pasta), "both")
    p.start(keep_done=False)
    p.mark(a)
    p.save()
    # Queda no meio de anexar um evento com caractere multibyte cortado.
    _rasgar(p.log_path, '{"op":"mark","key":"música-'.encode("utf-8")[:-1])
    retomada = Progress.open(config, str(pasta), "both")
    retomada.enable_skip()
    assert retomada.interrupted and retomada.is_done(a) and not retomada.is_done(b)
    # Anexar depois do fragmento não perde o evento novo.
    retomada.mark(b)
    final = Progress.open(config, str(pasta), "both")
    final.enable_skip()
    assert final.is_done(a) and final.is_done(b)


def test_tags_progress_legado_global_e_lido(tmp_path):
    pasta, config = tmp_path / "musicas", tmp_path / "cfg"
    pasta.mkdir()
    config.mkdir()
    a = _arq(pasta, "a.flac")
    info = os.stat(a)
    legado = {
        "version": _tags_progress.VERSION,
        "roots": {
            str(pasta): {
                "both": {
                    "complete": True,
                    "files": {"a.flac": [info.st_mtime_ns, info.st_size]},
                }
            }
        },
    }
    (config / "tags_progress.json").write_text(json.dumps(legado), encoding="utf-8")
    p = Progress.open(str(config), str(pasta), "both")
    p.enable_skip()
    assert p.known and p.complete and p.is_done(a)


def test_tags_progress_compactacao_interrompida_nao_duplica(tmp_path):
    pasta, config = tmp_path / "musicas", str(tmp_path / "cfg")
    pasta.mkdir()
    a = _arq(pasta, "a.flac")
    p = Progress.open(config, str(pasta), "both")
    p.start(keep_done=False)
    p.mark(a)
    diario_antes = open(p.log_path, "rb").read()
    p.finish()  # snapshot gravado, diário esvaziado
    # Queda entre gravar o snapshot e esvaziar: o diário antigo volta.
    with open(p.log_path, "wb") as f:
        f.write(diario_antes)
    novo = Progress.open(config, str(pasta), "both")
    novo.enable_skip()
    assert novo.complete and not novo.interrupted and novo.is_done(a)


def test_lyrics_progress_linha_rasgada_e_legado(tmp_path):
    pasta, config = tmp_path / "musicas", str(tmp_path / "cfg")
    pasta.mkdir()
    a = _arq(pasta, "a.flac")
    b = _arq(pasta, "b.flac")
    p = LyricsProgress.open(config, str(pasta))
    p.record(a, "ATUALIZADO")
    p.save()
    _rasgar(p.log_path, '{"op":"record","key":"b.flac","status":"NÃO'.encode()[:-1])
    retomada = LyricsProgress.open(config, str(pasta))
    assert retomada.interrupted
    assert retomada.status_of(a) == "ATUALIZADO"
    retomada.record(b, "ATUALIZADO")
    assert LyricsProgress.open(config, str(pasta)).status_of(b) == "ATUALIZADO"


# ------------------------------------------------------------ journal de tags
def _flac(comment=b"ARTIST=Antes", picture=b"C" * 200_000):
    blocks = [(0, bytes(34)), (4, comment), (6, picture), (1, bytes(64))]
    return tj._join_flac_blocks(blocks) + b"AUDIO" * 50


def test_pending_pequeno_sem_repetir_capa(tmp_path):
    base = str(tmp_path / "cfg")
    journal = tj.Journal.create(base, "both", str(tmp_path))
    caminhos = [_arq(tmp_path, f"{i}.flac", _flac()) for i in range(5)]
    for caminho in caminhos:
        assert journal.begin(caminho)
    pendings = journal.pending_paths()
    assert len(pendings) == 5
    # Capa de 200 KB guardada uma vez como blob; pending é só referência.
    assert all(os.path.getsize(p) < 4096 for p in pendings)
    blobs = os.listdir(journal.blobs_dir)
    assert len([b for b in blobs if b.endswith(".z")]) == 1
    for caminho in caminhos:
        journal.finish(caminho)
    assert journal.pending_paths() == []


def test_journal_paralelo_e_undo_apos_crash(tmp_path):
    base = str(tmp_path / "cfg")
    journal = tj.Journal.create(base, "both", str(tmp_path))
    originais = {}
    caminhos = []
    for i in range(10):
        dados = _flac(comment=f"ARTIST=Antes{i}".encode(), picture=b"P" * 1000)
        caminho = _arq(tmp_path, f"{i}.flac", dados)
        originais[caminho] = dados
        caminhos.append(caminho)

    def gravar(caminho):
        assert journal.begin(caminho)
        with open(caminho, "wb") as f:
            f.write(_flac(comment=b"ARTIST=Depois", picture=b"P" * 1000))
        # Sem finish em metade: simula queda no meio do lote.
        if int(os.path.basename(caminho).split(".")[0]) % 2 == 0:
            assert journal.finish(caminho)

    threads = [threading.Thread(target=gravar, args=(c,)) for c in caminhos]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    resultado = tj.undo_run(base)
    assert resultado["restored"] == 10
    for caminho, dados in originais.items():
        assert open(caminho, "rb").read() == dados


def test_undo_tolera_linha_rasgada_no_journal(tmp_path):
    base = str(tmp_path / "cfg")
    journal = tj.Journal.create(base, "both", str(tmp_path))
    original = _flac(picture=b"P" * 10)
    caminho = _arq(tmp_path, "a.flac", original)
    journal.begin(caminho)
    with open(caminho, "wb") as f:
        f.write(_flac(comment=b"ARTIST=Depois", picture=b"P" * 10))
    journal.finish(caminho)
    _rasgar(journal.journal_path, b'{"path": "/rasgado')
    assert tj.undo_run(base)["restored"] == 1
    assert open(caminho, "rb").read() == original


# ----------------------------------------------------------------- duplicates
def test_duplicates_anota_no_diario_antes_de_mover(tmp_path, monkeypatch):
    fica = _arq(tmp_path, "keep.flac", b"x" * 50)
    sobra = _arq(tmp_path, "B/x.flac", b"x" * 10)
    visto = {}
    move_real = dup.shutil.move

    def move_espiando(origem, destino):
        diario = tmp_path / "_duplicatas" / dup.DIARIO_JSONL
        visto["linhas"] = diario.read_text(encoding="utf-8").strip().splitlines()
        return move_real(origem, destino)

    monkeypatch.setattr(dup.shutil, "move", move_espiando)
    movidos, erros = dup.mover_sobras(str(tmp_path), [(fica, [sobra])])
    assert (movidos, erros) == (1, [])
    (linha,) = visto["linhas"]
    assert json.loads(linha)["origem"] == sobra
    # Ao fim compacta p/ o formato antigo (leitor antigo desfaz).
    assert (tmp_path / "_duplicatas" / dup.DIARIO).exists()
    assert not (tmp_path / "_duplicatas" / dup.DIARIO_JSONL).exists()


def test_duplicates_crash_depois_de_mover_desfaz(tmp_path):
    # Estado pós-queda: arquivo já em _duplicatas, só o .jsonl registra.
    sobra = _arq(tmp_path, "B/x.flac", b"x" * 10)
    destino = _arq(tmp_path, "_duplicatas/x.flac", b"x" * 10)
    os.remove(sobra)
    diario = tmp_path / "_duplicatas" / dup.DIARIO_JSONL
    diario.write_text(
        json.dumps({"origem": sobra, "destino": destino, "fica": ""}) + "\n",
        encoding="utf-8",
    )
    devolvidos, avisos = dup.desfazer_movimentos(str(tmp_path))
    assert (devolvidos, avisos) == (1, [])
    assert os.path.exists(sobra)


def test_duplicates_anotado_mas_nao_movido_e_ignorado(tmp_path):
    sobra = _arq(tmp_path, "B/x.flac", b"x" * 10)
    pasta = tmp_path / "_duplicatas"
    pasta.mkdir()
    (pasta / dup.DIARIO_JSONL).write_text(
        json.dumps({"origem": sobra, "destino": str(pasta / "x.flac"), "fica": ""})
        + "\n",
        encoding="utf-8",
    )
    devolvidos, avisos = dup.desfazer_movimentos(str(tmp_path))
    assert (devolvidos, avisos) == (0, [])
    assert os.path.exists(sobra)


def test_duplicates_destino_indexado_nomes(tmp_path):
    pasta = tmp_path / "_duplicatas"
    pasta.mkdir()
    (pasta / "x.flac").write_bytes(b"x")
    (pasta / "x (3).flac").write_bytes(b"x")
    destinos = dup._DestinosLivres(str(pasta))
    nomes = [os.path.basename(destinos.reservar("x.flac")) for _ in range(3)]
    assert nomes == ["x (2).flac", "x (4).flac", "x (5).flac"]


# ------------------------------------------------------------------ relatório
def test_relatorio_qualidade_na_gravacao_unica_do_finalize(tmp_path, monkeypatch):
    pasta = str(tmp_path / "Album")
    os.makedirs(pasta)

    async def fluxo():
        await pp.init_report(
            pasta,
            tipo="album",
            titulo="Álbum",
            artista="Artista",
            tipo_lancamento="album",
            item_id="1",
        )
        await pp.update_track_status(pasta, 1, "10", "Faixa", "concluido")
        gravacoes = []
        save_real = pp._nucleo._save_report
        monkeypatch.setattr(
            pp._nucleo,
            "_save_report",
            lambda *a, **k: gravacoes.append(1) or save_real(*a, **k),
        )
        await pp.finalize_report(
            pasta,
            completo=True,
            qualidade_real={
                "formato": "FLAC",
                "bit_depth": 24,
                "sampling_rate": 96.0,
                "agregado": {"uniforme": True},
            },
        )
        return gravacoes

    gravacoes = asyncio.run(fluxo())
    assert len(gravacoes) == 1  # finalize+qualidade: uma gravação só
    dados = json.load(open(os.path.join(pasta, ".report.json"), encoding="utf-8"))
    assert dados["qualidade"]["bit_depth"] == 24
    assert dados["extra"]["qualidade_real"] == {"uniforme": True}
    assert dados["progresso"]["estado"]["situacao"] == "completo"


def test_relatorio_qualidade_nao_e_revertida_pelo_cache(tmp_path):
    pasta = str(tmp_path / "Album")
    os.makedirs(pasta)

    async def fluxo():
        await pp.init_report(
            pasta,
            tipo="album",
            titulo="Álbum",
            artista="Artista",
            tipo_lancamento="album",
            item_id="1",
        )
        await pp.update_track_status(pasta, 1, "10", "Faixa", "concluido")
        await pp.atualizar_qualidade_report(
            pasta,
            formato="FLAC",
            bit_depth=24,
            sampling_rate=96.0,
            agregado={"uniforme": True},
        )
        # Próxima faixa usa o cache do núcleo: não pode reverter a qualidade.
        await pp.update_track_status(pasta, 2, "11", "Outra", "concluido")

    asyncio.run(fluxo())
    dados = json.load(open(os.path.join(pasta, ".report.json"), encoding="utf-8"))
    assert dados["qualidade"]["bit_depth"] == 24
    assert dados["extra"]["qualidade_real"] == {"uniforme": True}
