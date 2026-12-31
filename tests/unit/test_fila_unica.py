"""Fila única compartilhada Qobuz + Tidal (paridade com o tidal-dl-ultra)."""

from __future__ import annotations

import asyncio
import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout

import pytest

from qobuz_dl import atalho, events, fila

Q_ALBUM = "https://play.qobuz.com/album/abc123"
Q_FAIXA = "https://open.qobuz.com/track/777"
T_ALBUM = "https://tidal.com/browse/album/123456"
T_PLAYLIST = "https://listen.tidal.com/playlist/550e8400-e29b-41d4-a716-446655440000"
T_FAIXA = "https://tidal.com/browse/album/123456/track/789"


@pytest.fixture(autouse=True)
def _sem_rede(monkeypatch):
    monkeypatch.setenv("QOBUZ_DL_FILA_REDE", "0")
    monkeypatch.delenv("QOBUZ_DL_PROFILE", raising=False)
    monkeypatch.delenv("TIDAL_DL_PROFILE", raising=False)


def _roda(coro):
    return asyncio.run(coro)


# --- links dos dois serviços -------------------------------------------------
def test_chave_geral_aceita_qobuz_e_tidal():
    assert fila.chave_geral(Q_ALBUM) == ("qobuz", "album", "abc123")
    assert fila.chave_geral(T_ALBUM) == ("tidal", "album", "123456")
    assert fila.chave_geral(T_FAIXA) == ("tidal", "track", "789")
    assert fila.chave_geral(T_PLAYLIST)[1] == "playlist"  # type: ignore[index]
    assert fila.chave_geral("https://tidal.com/browse/album/abc") is None
    assert fila.chave_geral("https://exemplo.com/album/1") is None
    # chave_do_link continua sendo só Qobuz (contrato antigo).
    assert fila.chave_do_link(T_ALBUM) is None


def test_adicionar_link_tidal_igual_ao_qobuz(tmp_path):
    f = fila.Fila(str(tmp_path))
    a1 = f.adicionar(T_ALBUM)
    a2 = f.adicionar(Q_ALBUM)
    assert (a1.resultado, a1.posicao, a1.programa) == ("novo", 1, "tidal")
    assert (a2.resultado, a2.posicao, a2.programa) == ("novo", 2, "qobuz")
    itens = f.pendentes()
    assert [i.dono for i in itens] == ["tidal", "qobuz"]
    texto = open(itens[0].caminho, encoding="utf-8").read()
    assert "programa: tidal" in texto
    # Repetido do outro formato também é reconhecido.
    assert f.adicionar("https://www.tidal.com/album/123456").resultado == "repetido"


def test_perfil_gravado_no_item_fila_unica(tmp_path, monkeypatch):
    f = fila.Fila(str(tmp_path))
    f.adicionar(Q_ALBUM, perfil="casa")
    monkeypatch.setenv("TIDAL_DL_PROFILE", "trabalho")
    f.adicionar(T_ALBUM)  # perfil em vigor do dono
    itens = f.pendentes()
    assert [i.perfil for i in itens] == ["casa", "trabalho"]
    assert "perfil: casa" in open(itens[0].caminho, encoding="utf-8").read()
    assert f.adicionar(Q_FAIXA, perfil="../fuga").resultado == "invalido"


def test_diretorio_compartilhado_e_variaveis_antigas(monkeypatch, tmp_path):
    for env in ("ULTRA_DL_FILA_DIR", "QOBUZ_DL_FILA_DIR", "TIDAL_DL_FILA_DIR"):
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setenv("ULTRA_DL_CONFIG_DIR", str(tmp_path / "ultra-dl"))
    assert fila.diretorio_padrao() == str(tmp_path / "ultra-dl" / "fila")
    monkeypatch.setenv("TIDAL_DL_FILA_DIR", str(tmp_path / "mesmo-lugar"))
    assert fila.diretorio_padrao() == str(tmp_path / "mesmo-lugar")
    monkeypatch.setenv("QOBUZ_DL_FILA_DIR", str(tmp_path / "outro"))
    monkeypatch.setenv("ULTRA_DL_FILA_DIR", str(tmp_path / "novo"))
    assert fila.diretorio_padrao() == str(tmp_path / "novo")


def test_nucleo_sem_fila_compartilhada_usa_reserva(monkeypatch, tmp_path):
    """ultra-core publicado (sem fila única): ponte local, mesmo caminho."""
    monkeypatch.setattr(fila, "_NUCLEO_FILA", [None])
    for env in ("ULTRA_DL_FILA_DIR", "QOBUZ_DL_FILA_DIR", "TIDAL_DL_FILA_DIR"):
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setenv("ULTRA_DL_CONFIG_DIR", str(tmp_path / "ultra-dl"))
    assert fila.diretorio_padrao() == str(tmp_path / "ultra-dl" / "fila")
    assert fila._modulo_fila_do_nucleo() is None


# --- comandos ----------------------------------------------------------------
def _executar(f, acao, *args, perfil=None):
    saida, erro = io.StringIO(), io.StringIO()
    with redirect_stdout(saida), redirect_stderr(erro):
        codigo = fila.executar(acao, list(args), f, perfil=perfil)
    return codigo, saida.getvalue(), erro.getvalue()


def test_comandos_veem_os_dois_servicos(tmp_path):
    f = fila.Fila(str(tmp_path))
    codigo, texto, _ = _executar(f, "adicionar", T_ALBUM, Q_ALBUM)
    assert codigo == 0
    assert "[ TIDAL · ÁLBUM ] 123456" in texto
    assert "[ QOBUZ · ÁLBUM ] abc123" in texto
    codigo, texto, _ = _executar(f, "listar")
    assert "1. [ TIDAL · ÁLBUM ] 123456" in texto
    assert "2. [ QOBUZ · ÁLBUM ] abc123" in texto
    codigo, texto, _ = _executar(f, "nome", T_ALBUM)
    assert texto.splitlines()[0] == "[ TIDAL · ÁLBUM ] 123456"
    codigo, texto, _ = _executar(f, "remover", "1")
    assert codigo == 0 and "Removido" in texto
    assert [i.link for i in f.pendentes()] == [Q_ALBUM]
    codigo, _, _ = _executar(f, "remover", Q_ALBUM)
    assert codigo == 0 and f.contar_pendentes() == 0
    codigo, texto, _ = _executar(f, "remover", "9")
    assert codigo == 1 and "Nada removido" in texto
    codigo, _, erro = _executar(f, "remover")
    assert codigo == 2 and "Uso:" in erro


def test_nome_tidal_so_do_cache_compartilhado(tmp_path):
    f = fila.Fila(str(tmp_path))
    f.guardar_nome("tidal:album:123456", "Artista — Disco")
    assert f.nome_do_link(T_ALBUM, rede=False) == "Artista — Disco"
    assert fila.rotulo_com_nome(T_ALBUM, "Artista — Disco") == (
        "[ TIDAL · ÁLBUM ] Artista — Disco"
    )
    # Sem cache e sem dono instalado: id, nunca nome inventado.
    assert f.nome_do_link(T_PLAYLIST, rede=False) == ""


def test_main_leve_aceita_perfil_e_remover(tmp_path, capsys):
    d = str(tmp_path)
    assert fila.main(["--dir", d, "--perfil", "casa", "adicionar", T_ALBUM]) == 0
    assert fila.Fila(d).pendentes()[0].perfil == "casa"
    assert fila.main(["--dir", d, "remover", T_ALBUM]) == 0
    assert fila.Fila(d).contar_pendentes() == 0
    capsys.readouterr()


# --- consumidor intercalado ---------------------------------------------------
def test_consumir_intercala_nativo_e_delegado(tmp_path):
    f = fila.Fila(str(tmp_path))
    f.adicionar(T_ALBUM)
    f.adicionar(Q_ALBUM)
    f.adicionar(T_PLAYLIST)
    ordem: list[str] = []

    async def baixar(links):
        ordem.append("qobuz:" + links[0])

    async def delegar(item, indice, total, diretorio, sessao_atalho=False, **kw):
        ordem.append(f"tidal:{indice}/{total}:{item.link}")
        return {"ok": True, "novas": 3, "falhas": 0, "itens": []}

    resultado = _roda(
        fila.consumir(baixar, fila=f, delegar=delegar, sessao_atalho=True)
    )
    assert ordem == [
        f"tidal:1/3:{T_ALBUM}",
        f"qobuz:{Q_ALBUM}",
        f"tidal:3/3:{T_PLAYLIST}",
    ]
    assert resultado.links == 3 and resultado.falharam == []
    assert [i.programa for i in resultado.itens] == ["tidal", "qobuz", "tidal"]
    assert f.contar_pendentes() == 0


def test_link_durante_a_rodada_entra(tmp_path):
    f = fila.Fila(str(tmp_path))
    f.adicionar(Q_ALBUM)
    vistos: list[str] = []

    async def baixar(links):
        vistos.append(links[0])
        if links[0] == Q_ALBUM:
            fila.Fila(str(tmp_path)).adicionar(T_ALBUM)  # outra porta

    async def delegar(item, indice, total, diretorio, sessao_atalho=False, **kw):
        vistos.append(item.link)
        return {"ok": True}

    resultado = _roda(fila.consumir(baixar, fila=f, delegar=delegar))
    assert vistos == [Q_ALBUM, T_ALBUM]
    assert resultado.links == 2


def test_um_consumidor_ativo_compartilhado(tmp_path):
    f = fila.Fila(str(tmp_path))
    f.adicionar(T_ALBUM)
    f.marcar_ativo()

    async def baixar(links):  # pragma: no cover - não deve rodar
        raise AssertionError

    with pytest.raises(fila.FilaOcupada):
        _roda(fila.consumir(baixar, fila=f))


def test_programa_ausente_falhou_com_instrucao_e_segue(tmp_path, monkeypatch):
    monkeypatch.setattr(fila, "resolver_programa", lambda programa: None)
    f = fila.Fila(str(tmp_path))
    f.adicionar(T_ALBUM)
    f.adicionar(Q_ALBUM)
    baixados: list[str] = []

    async def baixar(links):
        baixados.append(links[0])

    resultado = _roda(fila.consumir(baixar, fila=f, sessao_atalho=True))
    assert baixados == [Q_ALBUM]  # seguiu p/ o próximo
    assert resultado.falharam == [T_ALBUM]
    falhos = f.falhos()
    assert len(falhos) == 1
    assert "pip install -U tidal-dl-ultra" in falhos[0].motivo
    assert falhos[0].tentativas == 1
    # repetir devolve mantendo tentativas; instalar depois resolve.
    assert f.repetir() == 1
    pendente = f.pendentes()[0]
    assert pendente.link == T_ALBUM and pendente.tentativas == 1
    assert pendente.motivo == ""


def test_ctrl_c_devolve_item_delegado(tmp_path):
    f = fila.Fila(str(tmp_path))
    f.adicionar(T_ALBUM)

    async def baixar(links):  # pragma: no cover
        raise AssertionError

    async def delegar(item, indice, total, diretorio, sessao_atalho=False, **kw):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        _roda(fila.consumir(baixar, fila=f, delegar=delegar))
    assert [i.link for i in f.pendentes()] == [T_ALBUM]
    assert f.falhos() == []
    assert not f.esta_ativo()


def test_delegacao_comando_ambiente_e_perfil(tmp_path, monkeypatch):
    monkeypatch.setattr(fila, "resolver_programa", lambda programa: ["/usr/bin/tdl"])
    monkeypatch.setenv("TIDAL_DL_PROFILE", "do-consumidor")
    item = fila.Item(
        "x.link",
        str(tmp_path / "x.link"),
        T_ALBUM,
        "andamento",
        programa="tidal",
        perfil="casa",
    )
    comando = fila.comando_delegacao(item, sessao_atalho=True)
    assert comando == [
        "/usr/bin/tdl",
        "--perfil",
        "casa",
        "dl",
        "--atalho",
        "--atalho-json",
        T_ALBUM,
    ]
    ambiente = fila.ambiente_delegacao(item, 2, 5, str(tmp_path))
    assert ambiente["ULTRA_DL_FILA_SESSAO"] == "1"
    assert ambiente["ULTRA_DL_FILA_POSICAO"] == "2/5"
    assert ambiente["ULTRA_DL_FILA_DIR"] == str(tmp_path)
    assert ambiente["TIDAL_DL_PROFILE"] == "casa"
    sem_perfil = fila.Item(
        "y.link",
        str(tmp_path / "y.link"),
        T_ALBUM,
        "andamento",
        programa="tidal",
    )
    ambiente = fila.ambiente_delegacao(sem_perfil, 1, 1, str(tmp_path))
    assert "TIDAL_DL_PROFILE" not in ambiente  # perfil do consumidor não vaza


def test_delegar_item_extrai_json_e_falha(tmp_path, monkeypatch):
    monkeypatch.setattr(fila, "resolver_programa", lambda programa: ["/usr/bin/tdl"])
    item = fila.Item(
        "x.link",
        str(tmp_path / "x.link"),
        T_ALBUM,
        "andamento",
        programa="tidal",
    )

    async def executar_ok(comando, ambiente):
        return 0, 'ruído\n{"ok":true,"novas":2}\n', ""

    dados = _roda(fila.delegar_item(item, 1, 2, str(tmp_path), executar=executar_ok))
    assert dados == {"ok": True, "novas": 2}

    async def executar_erro(comando, ambiente):
        return 1, "", "sem login no Tidal\n"

    with pytest.raises(RuntimeError, match="sem login"):
        _roda(fila.delegar_item(item, 1, 2, str(tmp_path), executar=executar_erro))


# --- migração -----------------------------------------------------------------
def _item_antigo(pasta, instante, link, sufixo=".link", extra=""):
    pasta.mkdir(parents=True, exist_ok=True)
    caminho = pasta / f"{instante:020d}-{'a' * 32}{sufixo}"
    caminho.write_text(link + "\n" + extra, encoding="utf-8")
    return caminho


def test_migracao_sem_perda_idempotente_com_backup(tmp_path):
    antiga = tmp_path / "qobuz-dl" / "fila"
    antiga_perfil = tmp_path / "qobuz-dl" / "perfis" / "casa" / "fila"
    _item_antigo(antiga, 100, Q_ALBUM)
    _item_antigo(antiga, 200, Q_FAIXA, ".falhou", "erro de rede\n")
    _item_antigo(antiga, 300, "https://play.qobuz.com/playlist/55", ".andamento")
    _item_antigo(antiga_perfil, 150, "https://open.qobuz.com/album/xyz")
    (antiga / "nomes.json").write_text(
        json.dumps({"album:abc123": "Baco — Esú"}), encoding="utf-8"
    )
    f = fila.Fila(str(tmp_path / "unica"))
    fontes = [(str(antiga), ""), (str(antiga_perfil), "casa")]
    assert f.importar_antigas(fontes) == 4
    pendentes = f.pendentes()
    # Ordem global de chegada; andamento órfão voltou a pendente.
    assert [i.link for i in pendentes] == [
        Q_ALBUM,
        "https://open.qobuz.com/album/xyz",
        "https://play.qobuz.com/playlist/55",
    ]
    assert pendentes[1].perfil == "casa"
    falhos = f.falhos()
    assert falhos[0].link == Q_FAIXA and falhos[0].motivo == "erro de rede"
    assert f.nomes().get("qobuz:album:abc123") == "Baco — Esú"
    # Backup intacto + marca; rodar de novo não duplica nem ressuscita.
    assert (antiga / fila.Fila.ARQUIVO_MIGRADA).exists()
    assert f.importar_antigas(fontes) == 0
    item = f.reivindicar()
    assert item is not None
    f.concluir(item)
    assert f.importar_antigas(fontes) == 0
    assert Q_ALBUM not in [i.link for i in f.pendentes()]


def test_import_posterior_de_versao_antiga(tmp_path):
    antiga = tmp_path / "qobuz-dl" / "fila"
    _item_antigo(antiga, 100, Q_ALBUM)
    f = fila.Fila(str(tmp_path / "unica"))
    fontes = [(str(antiga), "")]
    assert f.importar_antigas(fontes) == 1
    # Versão antiga grava de novo na pasta velha: entra na próxima leitura.
    _item_antigo(antiga, 400, Q_FAIXA)
    assert f.importar_antigas(fontes) == 1
    assert [i.link for i in f.pendentes()] == [Q_ALBUM, Q_FAIXA]
    # E o mesmo link de novo não duplica a fila única.
    _item_antigo(antiga, 500, Q_FAIXA)
    assert f.importar_antigas(fontes) == 0
    assert f.contar_pendentes() == 2


def test_migracao_nao_duplica_o_que_o_nucleo_trouxe(tmp_path):
    antiga = tmp_path / "qobuz-dl" / "fila"
    _item_antigo(antiga, 100, Q_ALBUM)
    f = fila.Fila(str(tmp_path / "unica"))
    f.adicionar(Q_ALBUM)  # núcleo/outra porta já trouxe
    assert f.importar_antigas([(str(antiga), "")]) == 0
    assert f.contar_pendentes() == 1


def test_item_antigo_so_link_continua_lido(tmp_path):
    caminho = _item_antigo(tmp_path, 100, T_ALBUM)
    f = fila.Fila(str(tmp_path))
    item = f.pendentes()[0]
    assert item.dono == "tidal" and item.perfil == ""
    assert os.path.basename(str(caminho)) == item.nome


# --- sessão externa e resumo único ---------------------------------------------
def test_sessao_externa_prefixo_json_sem_done(monkeypatch):
    # Consumidor novo sinaliza a rodada executada (2/5): o dono não
    # fecha no meio. Sem sinal (consumidor antigo, posição ambígua)
    # fecha aqui p/ o retry único não pendurar o banner.
    monkeypatch.setenv("ULTRA_DL_FILA_SESSAO", "1")
    monkeypatch.setenv("ULTRA_DL_FILA_EXECUTADOS", "2/5")
    monkeypatch.delenv("ULTRA_DL_FILA_SEM_DONE", raising=False)
    monkeypatch.delenv("ULTRA_DL_FILA_PROGRESSO", raising=False)
    events.reiniciar()
    comandos: list[str] = []
    a = atalho.Atalho(executar=lambda c: comandos.append(c) or 0, sessao_fila=(2, 5))
    events.assinar(a.ao_evento)
    assert a.titulo().startswith("Fila 2/5 · ")
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 2)
    events.faixa("/m/A", 1, "t1", "Um", "Artista", "concluido")
    events.faixa("/m/A", 2, "t2", "Dois", "Artista", "concluido")
    events.lancamento_concluido("/m/A", True, {"progresso": {"resumo": {"total": 2}}})
    texto, dados = a.resumo(ok=True)
    events.desassinar(a.ao_evento)
    # Só JSON: resumo do link suprimido p/ o consumidor agregar.
    assert json.loads(texto) == dados
    assert dados["programa"] == "qobuz"
    assert dados["itens"][0]["nome"] == "Artista — Disco"
    assert dados["novas"] == 2
    a.finalizar(ok=True)
    assert not any("--done" in c for c in comandos)
    monkeypatch.delenv("ULTRA_DL_FILA_EXECUTADOS", raising=False)
    b = atalho.Atalho(executar=lambda c: comandos.append(c) or 0, sessao_fila=(2, 5))
    b.sem_resumo = True
    b.finalizar(ok=True)
    assert any("--done" in c for c in comandos)


def test_resumo_unico_programa_por_item_e_anel_cumulativo():
    events.reiniciar()
    a = atalho.Atalho(executar=lambda c: 0, com_json=True)
    events.assinar(a.ao_evento)
    item_q = fila.Item("", "", Q_ALBUM, "andamento", programa="qobuz")
    item_t = fila.Item("", "", T_PLAYLIST, "andamento", programa="tidal")
    a.definir_item(item_q, 1, 2, 1)
    events.lancamento_iniciado("/m/A", "Album", "Disco", "Artista", "1", 1)
    events.faixa("/m/A", 1, "t1", "Um", "Artista", "concluido")
    events.lancamento_concluido("/m/A", True, {"progresso": {"resumo": {"total": 1}}})
    a.finalizar_item(
        fila.ItemResultado(link=Q_ALBUM, programa="qobuz", tipo="album", ok=True)
    )
    base, _escala = a.definir_item(item_t, 2, 2, 0)
    # Anel cumulativo: o 2º link continua do fim do 1º (1 faixa x escala
    # da suíte), nunca zera -- o a-Shell rejeita `done` menor que o
    # maior da sessão.
    assert base == (a.escala, a.escala)
    assert a._anel_locked() == base
    a.finalizar_item(
        fila.ItemResultado(
            link=T_PLAYLIST,
            programa="tidal",
            tipo="playlist",
            nome="Minha Playlist",
            ok=True,
            dados={
                "ok": True,
                "novas": 4,
                "falhas": 0,
                "itens": [{"nome": "Minha Playlist"}],
            },
        )
    )
    texto, dados = a.resumo(ok=True)
    events.desassinar(a.ao_evento)
    assert "[ QOBUZ · ÁLBUM ]" in texto
    assert "[ TIDAL · PLAYLIST ]" in texto
    assert "Minha Playlist" in texto
    assert "Fila: 2 links" in texto
    assert [i["programa"] for i in dados["itens"]] == ["qobuz", "tidal"]
    assert dados["novas"] == 5


def test_banner_pausa_durante_delegacao():
    a = atalho.Atalho(executar=lambda c: 0)
    item_t = fila.Item("", "", T_ALBUM, "andamento", programa="tidal")
    a.definir_item(item_t, 1, 1, 0)
    assert a._banner_pausado is True
    a.finalizar_item(fila.ItemResultado(link=T_ALBUM, programa="tidal", ok=True))
    assert a._banner_pausado is False


def test_posicao_sessao_do_ambiente():
    assert fila.posicao_sessao({}) is None
    assert fila.posicao_sessao(
        {"ULTRA_DL_FILA_SESSAO": "1", "ULTRA_DL_FILA_POSICAO": "3/7"}
    ) == (3, 7)
    assert fila.posicao_sessao({"ULTRA_DL_FILA_SESSAO": "1"}) == (1, 1)


def test_item_qobuz_de_outro_perfil_delega_ao_proprio(tmp_path):
    f = fila.Fila(str(tmp_path))
    f.adicionar(Q_ALBUM, perfil="casa")
    delegados: list[str] = []

    async def baixar(links):  # pragma: no cover - perfil errado não baixa aqui
        raise AssertionError

    async def delegar(item, indice, total, diretorio, sessao_atalho=False, **kw):
        delegados.append(f"{item.dono}:{item.perfil}")
        return {"ok": True, "novas": 1}

    resultado = _roda(fila.consumir(baixar, fila=f, delegar=delegar))
    assert delegados == ["qobuz:casa"]
    assert resultado.falharam == []


# --- cobertura da delegação/resolução/núcleo -----------------------------------
def test_resolver_programa_ordem_e_ausente(tmp_path, monkeypatch):
    monkeypatch.delenv("ULTRA_DL_TIDAL_CMD", raising=False)
    monkeypatch.setenv("ULTRA_DL_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(fila.shutil, "which", lambda c: None)
    monkeypatch.setattr(fila.importlib.util, "find_spec", lambda nome: None)
    assert fila.resolver_programa("tidal") is None
    # PATH
    monkeypatch.setattr(
        fila.shutil, "which", lambda c: "/bin/tdl" if c == "tdl" else None
    )
    assert fila.resolver_programa("tidal") == ["/bin/tdl"]
    # Explícito por env vence o PATH; caminho que sumiu = ausente.
    monkeypatch.setenv("ULTRA_DL_TIDAL_CMD", "/nao/existe/tdl")
    assert fila.resolver_programa("tidal") is None
    # Config do ultra-dl
    monkeypatch.delenv("ULTRA_DL_TIDAL_CMD")
    executavel = tmp_path / "tdl"
    executavel.write_text("#!/bin/sh\n", encoding="utf-8")
    (tmp_path / "config.ini").write_text(
        f"[geral]\nexecutavel_tidal = {executavel}\n", encoding="utf-8"
    )
    assert fila.resolver_programa("tidal") == [str(executavel)]


def test_delegar_item_subprocesso_real(tmp_path, monkeypatch):
    import sys

    script = tmp_path / "tdl-falso.py"
    script.write_text(
        "import json, os, sys\n"
        "assert os.environ['ULTRA_DL_FILA_SESSAO'] == '1'\n"
        "assert os.environ['ULTRA_DL_FILA_POSICAO'] == '1/2'\n"
        "print(json.dumps({'ok': True, 'novas': 1}))\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("ULTRA_DL_TIDAL_CMD", f"{sys.executable} {script}")
    item = fila.Item(
        "x.link",
        str(tmp_path / "x.link"),
        T_ALBUM,
        "andamento",
        programa="tidal",
    )
    dados = _roda(fila.delegar_item(item, 1, 2, str(tmp_path)))
    assert dados == {"ok": True, "novas": 1}
    # Terminal normal: herda a tela, sem JSON.
    dados = _roda(fila.delegar_item(item, 1, 2, str(tmp_path), sessao_atalho=False))
    assert dados == {}


def test_nucleo_novo_manda_no_diretorio(monkeypatch, tmp_path):
    class _Nucleo:
        @staticmethod
        def diretorio_compartilhado():
            return str(tmp_path / "do-nucleo")

    monkeypatch.setattr(fila, "_NUCLEO_FILA", [False])
    monkeypatch.setattr(fila.importlib.util, "find_spec", lambda nome: object())
    monkeypatch.setattr(fila.importlib, "import_module", lambda nome: _Nucleo)
    for env in ("ULTRA_DL_FILA_DIR", "QOBUZ_DL_FILA_DIR", "TIDAL_DL_FILA_DIR"):
        monkeypatch.delenv(env, raising=False)
    assert fila.diretorio_padrao() == str(tmp_path / "do-nucleo")


def test_pasta_config_ultra_ios(monkeypatch, tmp_path):
    monkeypatch.delenv("ULTRA_DL_CONFIG_DIR", raising=False)
    monkeypatch.setattr(fila, "_NUCLEO_FILA", [None])
    casa = tmp_path / "Containers" / "Data" / "Application" / "abc"
    (casa / "Documents").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(casa))
    monkeypatch.setattr(
        fila.os.path,
        "expanduser",
        lambda caminho: str(casa) if caminho == "~" else caminho,
    )
    monkeypatch.setattr("sys.platform", "ios")
    monkeypatch.setattr(fila.importlib.util, "find_spec", lambda nome: None)
    assert fila.pasta_config_ultra() == str(casa / "Documents" / ".ultra-dl")


def test_buscar_nome_tidal_pelo_modulo_do_dono(monkeypatch):
    class _Dono:
        @staticmethod
        def buscar_nome(link, timeout):
            return "Artista — Disco"

    monkeypatch.setattr(fila.importlib.util, "find_spec", lambda nome: object())
    monkeypatch.setattr(fila.importlib, "import_module", lambda nome: _Dono)
    assert fila._buscar_nome_do_dono(T_ALBUM, 1.0) == "Artista — Disco"
    monkeypatch.setattr(fila.importlib.util, "find_spec", lambda nome: None)
    assert fila._buscar_nome_do_dono(T_ALBUM, 1.0) is None


def test_migracao_bordas(tmp_path):
    antiga = tmp_path / "antiga"
    _item_antigo(antiga, 100, Q_ALBUM)
    (antiga / "lixo.link").write_text("não é link\n", encoding="utf-8")
    (antiga / "nomes.json").write_text(
        json.dumps({"tidal:album:9": "Do Tidal", "ruim": "x", "album:1": ""}),
        encoding="utf-8",
    )
    f = fila.Fila(str(tmp_path / "unica"))
    f.marcar_ativo()
    assert f.importar_antigas([(str(antiga), "")]) == 0  # consumidor ativo: adia
    f.limpar_ativo()
    assert f.importar_antigas([(str(antiga), ""), (str(f.dir), "")]) == 1
    assert f.nomes().get("tidal:album:9") == "Do Tidal"
    # Remover falho por link; andamento não sai pelo remover.
    item = f.reivindicar()
    assert item is not None
    assert f.remover(Q_ALBUM) is None
    f.falhar(item, "erro")
    assert f.remover(Q_ALBUM) is not None
    assert f.falhos() == []


def test_consumir_iniciais_e_problemas(tmp_path):
    f = fila.Fila(str(tmp_path))

    contador = [0]

    async def baixar(links):
        contador[0] += 1

    async def delegar(item, indice, total, diretorio, sessao_atalho=False, **kw):
        raise RuntimeError("sem login")

    resultado = _roda(
        fila.consumir(
            baixar,
            [T_ALBUM, "lixo", Q_ALBUM],
            fila=f,
            delegar=delegar,
            problemas=lambda: contador[0],
        )
    )
    # Tidal delegou e falhou; lixo é link inválido; Qobuz contou problema.
    assert resultado.links == 3
    assert len(resultado.falharam) == 3
    assert len(f.falhos()) == 3


def test_executar_uso_errado(tmp_path):
    f = fila.Fila(str(tmp_path))
    codigo, _, erro = _executar(f, "apagar")
    assert codigo == 2 and "Ação desconhecida" in erro
    codigo, _, erro = _executar(f, "limpar", "tudo", "extra")
    assert codigo == 2
    codigo, texto, _ = _executar(f, "limpar", "falhos")
    assert codigo == 0 and "0 link(s)" in texto


def test_partida_prefixo_sessao(monkeypatch):
    from qobuz_dl.auxiliares import _partida

    monkeypatch.setenv("ULTRA_DL_FILA_SESSAO", "1")
    monkeypatch.setenv("ULTRA_DL_FILA_POSICAO", "2/5")
    assert _partida.titulo().startswith("Fila 2/5 · Qobuz · ")
    monkeypatch.delenv("ULTRA_DL_FILA_SESSAO")
    assert _partida.titulo().startswith("Qobuz · ")


def test_resumo_fila_com_falhas_e_json(tmp_path):
    a = atalho.Atalho(executar=lambda c: 0, com_json=True)
    item = fila.Item("", "", T_ALBUM, "andamento", programa="tidal")
    a.definir_item(item, 1, 1, 0)
    a.registrar_link_falho(T_ALBUM)
    a.finalizar_item(
        fila.ItemResultado(
            link=T_ALBUM,
            programa="tidal",
            tipo="album",
            ok=False,
            motivo="tidal-dl-ultra não está instalado",
        )
    )
    texto, dados = a.resumo(ok=True)
    assert "[ TIDAL · ÁLBUM ]" in texto
    assert "[ LINKS QUE FALHARAM ]" in texto
    assert dados["ok"] is False
    assert atalho._inteiro("x") == 0 and atalho._inteiro(True) == 0


# --- achados devin PR #101 ------------------------------------------------------
def test_link_multilinha_nao_injeta_flags(tmp_path):
    f = fila.Fila(str(tmp_path))
    malicioso = Q_ALBUM + '\nflags: ["--on-complete", "rm -rf"]'
    assert fila.chave_geral(malicioso) is None
    assert f.adicionar(malicioso).resultado == "invalido"
    assert f.contar_pendentes() == 0


def test_mesmo_link_dois_perfis_dois_pedidos(tmp_path):
    f = fila.Fila(str(tmp_path))
    assert f.adicionar(Q_ALBUM, perfil="casa").resultado == "novo"
    assert f.adicionar(Q_ALBUM, perfil="trabalho").resultado == "novo"
    assert f.adicionar(Q_ALBUM, perfil="casa").resultado == "repetido"
    assert [i.perfil for i in f.pendentes()] == ["casa", "trabalho"]


def test_item_padrao_consumido_por_perfil_nomeado_delega(tmp_path, monkeypatch):
    monkeypatch.setenv("QOBUZ_DL_PROFILE", "trabalho")
    f = fila.Fila(str(tmp_path))
    f.adicionar(Q_ALBUM, perfil="")
    delegados: list[str] = []

    async def baixar(links):  # pragma: no cover - conta errada não baixa
        raise AssertionError

    async def delegar(item, indice, total, diretorio, sessao_atalho=False, **kw):
        delegados.append(item.perfil)
        return {"ok": True}

    resultado = _roda(fila.consumir(baixar, fila=f, delegar=delegar))
    assert delegados == [""]
    assert resultado.falharam == []


def test_dry_run_delega_restricao_e_nao_muda_fila(tmp_path):
    f = fila.Fila(str(tmp_path))
    f.adicionar(T_ALBUM)
    f.adicionar(Q_ALBUM)
    recebidas: list[list[str]] = []

    async def baixar(links):
        return None

    async def delegar(item, indice, total, diretorio, sessao_atalho=False, **kw):
        recebidas.append(list(kw.get("extra_flags") or []))
        return {"ok": True}

    resultado = _roda(
        fila.consumir(
            baixar,
            fila=f,
            delegar=delegar,
            restricoes=["--dry-run", "--tag-only"],
        )
    )
    assert recebidas == [["--dry-run", "--tag-only"]]
    assert resultado.falharam == []
    assert f.contar_pendentes() == 2  # simulação não conclui nem remove


def test_lista_txt_com_fila_vai_ao_baixador_nativo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "lista.txt").write_text(Q_ALBUM + "\n", encoding="utf-8")
    f = fila.Fila(str(tmp_path / "fila"))
    f.adicionar(Q_ALBUM)
    chamadas: list[list[str]] = []

    async def baixar(links):
        chamadas.append(list(links))

    resultado = _roda(fila.consumir(baixar, ["lista.txt"], fila=f))
    assert chamadas == [["lista.txt"], [Q_ALBUM]]
    assert resultado.falharam == []


def test_delegado_terminal_incompleto_vai_para_falhou(tmp_path, monkeypatch):
    import sys

    script = tmp_path / "tdl-falso.py"
    script.write_text(
        "import json, os\n"
        "print('baixando...')\n"
        "with open(os.environ['ULTRA_DL_FILA_RESULTADO'], 'w') as fh:\n"
        "    json.dump({'ok': False, 'falhas': 1}, fh)\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("ULTRA_DL_TIDAL_CMD", f"{sys.executable} {script}")
    item = fila.Item(
        "x.link",
        str(tmp_path / "x.link"),
        T_ALBUM,
        "andamento",
        programa="tidal",
    )
    with pytest.raises(RuntimeError, match="incompleto"):
        _roda(fila.delegar_item(item, 1, 1, str(tmp_path), sessao_atalho=False))


def test_transporte_ios_usa_os_system(tmp_path, monkeypatch):
    comandos: list[str] = []

    def sistema(linha):
        comandos.append(linha)
        # Simula o filho gravando o JSON no arquivo redirecionado.
        import re

        destino = re.search(r"> ('[^']+'|\S+) 2>", linha).group(1).strip("'")
        with open(destino, "w", encoding="utf-8") as arquivo:
            arquivo.write('{"ok": true, "novas": 1}\n')
        return 0

    monkeypatch.setattr(fila, "_eh_ios", lambda: True)
    monkeypatch.setattr(fila.os, "system", sistema)
    item = fila.Item(
        "x.link",
        str(tmp_path / "x.link"),
        T_ALBUM,
        "andamento",
        programa="tidal",
    )
    monkeypatch.setattr(
        fila, "resolver_programa", lambda programa: ["python3", "-m", "tidal_dl"]
    )
    dados = _roda(fila.delegar_item(item, 2, 5, str(tmp_path)))
    assert dados == {"ok": True, "novas": 1}
    assert "ULTRA_DL_FILA_SESSAO=1" in comandos[0]
    assert "ULTRA_DL_FILA_POSICAO=2/5" in comandos[0]


def test_fila_so_delegados_sem_sessao_qobuz(tmp_path, monkeypatch):
    import argparse

    from qobuz_dl import cli

    monkeypatch.setenv("ULTRA_DL_FILA_DIR", str(tmp_path))
    f = fila.Fila(str(tmp_path))
    f.adicionar(T_ALBUM)
    args = argparse.Namespace(command="fila", action="baixar", items=[])
    assert cli._fila_so_delegados(args) is True
    args_dl = argparse.Namespace(command="dl", SOURCE=[T_ALBUM, "@fila"])
    assert cli._fila_so_delegados(args_dl) is True
    f.adicionar(Q_ALBUM)
    assert cli._fila_so_delegados(args) is False
    args_lista = argparse.Namespace(command="dl", SOURCE=["lista.txt", "@fila"])
    assert cli._fila_so_delegados(args_lista) is False


def test_dividir_comando_windows():
    dividir = fila._dividir_comando_windows
    assert dividir(r"C:\Program Files\tdl.exe dl") == [
        r"C:\Program Files\tdl.exe",
        "dl",
    ] or dividir(r'"C:\Program Files\tdl.exe" dl') == [
        r"C:\Program Files\tdl.exe",
        "dl",
    ]
    assert dividir(r'qdl --proxy="http://127.0.0.1:8080"') == [
        "qdl",
        "--proxy=http://127.0.0.1:8080",
    ]
    assert dividir(r"C:\Users\eu\tdl.exe") == [r"C:\Users\eu\tdl.exe"]


def test_ios_perfil_padrao_vazio_explicito(tmp_path, monkeypatch):
    comandos: list[str] = []
    monkeypatch.setattr(fila, "_eh_ios", lambda: True)
    monkeypatch.setattr(fila.os, "system", lambda linha: comandos.append(linha) or 0)
    monkeypatch.setattr(
        fila, "resolver_programa", lambda programa: ["python3", "-m", "qobuz_dl"]
    )
    monkeypatch.setenv("QOBUZ_DL_PROFILE", "trabalho")
    item = fila.Item(
        "x.link",
        str(tmp_path / "x.link"),
        Q_ALBUM,
        "andamento",
        programa="qobuz",
        perfil="",
    )
    _roda(fila.delegar_item(item, 1, 1, str(tmp_path)))
    assert "QOBUZ_DL_PROFILE=''" in comandos[0]


def test_fonte_inicial_invalida_falha(tmp_path):
    f = fila.Fila(str(tmp_path))

    async def baixar(links):  # pragma: no cover
        raise AssertionError

    resultado = _roda(fila.consumir(baixar, ["https://qobuz.com/"], fila=f))
    assert resultado.falharam == ["https://qobuz.com/"]
    assert len(f.falhos()) == 1


def test_fonte_relativa_qobuz_e_nbsp_windows(tmp_path):
    assert fila._dividir_comando_windows("C:\\Música\u00a0Nova\\tdl.exe") == [
        "C:\\Música\u00a0Nova\\tdl.exe"
    ]
    f = fila.Fila(str(tmp_path))
    chamadas: list[list[str]] = []

    async def baixar(links):
        chamadas.append(list(links))

    resultado = _roda(fila.consumir(baixar, ["/us-en/artist/-/4242"], fila=f))
    assert chamadas == [["/us-en/artist/-/4242"]]
    assert resultado.falharam == []
    assert f.adicionar("/us-en/artist/-/4242").resultado == "invalido"


def test_fonte_relativa_incompleta_registra_falho(tmp_path, monkeypatch):
    monkeypatch.setenv("QOBUZ_DL_PROFILE", "casa")
    f = fila.Fila(str(tmp_path))
    contador = [0]
    chamadas: list[list[str]] = []

    async def baixar(links):
        chamadas.append(list(links))
        contador[0] += 1

    resultado = _roda(
        fila.consumir(
            baixar,
            ["/us-en/artist/-/4242"],
            fila=f,
            problemas=lambda: contador[0],
        )
    )
    assert resultado.falharam == ["/us-en/artist/-/4242"]
    falhos = f.falhos()
    assert len(falhos) == 1
    # Dono e perfil gravados: `repetir` recoloca e a próxima rodada
    # reconhece o item como Qobuz do perfil casa (sessão exigida).
    assert (falhos[0].dono, falhos[0].perfil) == ("qobuz", "casa")
    assert f.repetir() == 1
    pendentes = f.pendentes()
    assert [(i.link, i.dono, i.perfil) for i in pendentes] == [
        ("/us-en/artist/-/4242", "qobuz", "casa")
    ]
    # Consumido de novo pelo dono: de outro perfil, delega ao perfil
    # gravado no item (casa), não ao perfil em vigor (trabalho).
    monkeypatch.setenv("QOBUZ_DL_PROFILE", "trabalho")
    delegados: list[str] = []

    async def delegar(item, *args, **kwargs):
        delegados.append(item.link)
        return {}

    resultado2 = _roda(fila.consumir(baixar, [], fila=f, delegar=delegar))
    assert delegados == ["/us-en/artist/-/4242"]
    assert resultado2.falharam == []
    assert f.pendentes() == [] and f.falhos() == []


T_VIDEO = "https://tidal.com/browse/video/123"


def test_video_adicionar_repetido_formas_diferentes(tmp_path):
    f = fila.Fila(str(tmp_path))
    assert f.adicionar(T_VIDEO).resultado == "novo"
    for forma in (
        "https://listen.tidal.com/video/123",
        "tidal://video/123",
        "https://tidal.com/video/123?u=1",
    ):
        assert f.adicionar(forma).resultado == "repetido"
    assert len(f.pendentes()) == 1


def test_video_consumir_dedup_iniciais_e_pendente(tmp_path):
    # Mesmo vídeo como inicial (2 formas) e já pendente: baixa 1 vez,
    # um item só no resultado/resumo.
    f = fila.Fila(str(tmp_path))
    f.adicionar(T_VIDEO)
    chamadas = []

    async def baixar(links):
        chamadas.append(("nativo", links))

    async def delegar(item, indice, total, diretorio, sessao_atalho=False, **kw):
        chamadas.append(item.link)
        return {
            "ok": True,
            "faixas": 1,
            "videos": 1,
            "novas": 1,
            "novas_videos": 1,
            "puladas": 0,
            "falhas": 0,
            "itens": [
                {
                    "nome": "Artista — Clipe",
                    "tipo": "video",
                    "total": 1,
                    "novas": 1,
                    "puladas": 0,
                    "falhas": 0,
                    "prontas": 1,
                }
            ],
        }

    resultado = _roda(
        fila.consumir(
            baixar,
            [T_VIDEO, "https://listen.tidal.com/video/123"],
            fila=f,
            delegar=delegar,
            sessao_atalho=True,
        )
    )
    assert chamadas == [T_VIDEO]
    assert resultado.links == 1
    assert [i.nome for i in resultado.itens] == ["Artista — Clipe"]
    assert f.pendentes() == [] and f.falhos() == []


def test_video_retry_dedup_falhos_repetidos(tmp_path):
    f = fila.Fila(str(tmp_path))
    f.registrar_falho(T_VIDEO, "rede", nome="Artista — Clipe")
    f.registrar_falho(
        "https://listen.tidal.com/video/123", "rede", nome="Artista — Clipe"
    )
    # Dedup do registrar_falho: mesmo pedido em outra forma do link não
    # duplica o falho, só soma a tentativa.
    assert len(f.falhos()) == 1
    assert f.falhos()[0].tentativas == 2
    chamadas = []

    async def baixar_item(item, posicao, total):
        chamadas.append(item.link)

    resultado = _roda(fila.consumir_falhos(baixar_item, f))
    assert chamadas == [T_VIDEO]
    assert resultado.links == 1
    assert len(resultado.itens) == 1
    assert f.falhos() == []


def test_video_destino_guardado_vai_para_o_dono(tmp_path, monkeypatch):
    # Destino pedido no item (-d) nunca é largado na delegação: vai na
    # linha do dono, que monta artista/álbum dentro dele.
    monkeypatch.setattr(fila, "resolver_programa", lambda programa: ["tidal-dl"])
    item = fila.Item(
        nome="x.link",
        caminho=str(tmp_path / "x.link"),
        link=T_VIDEO,
        estado="pendente",
        programa="tidal",
        flags=["-d", "/musica/videos", "-q", "7"],
    )
    comando = fila.comando_delegacao(item)
    # Destino e qualidade pedidos no item vão p/ o dono (seleção da
    # melhor disponível/config/fallback é dele); nada é largado aqui.
    assert comando[-5:] == ["-d", "/musica/videos", "-q", "7", T_VIDEO]


def test_video_retry_destinos_diferentes_baixam_os_dois(tmp_path):
    # Mesmo vídeo/perfil com pastas diferentes são pedidos diferentes:
    # dedup do retry não apaga o segundo destino.
    f = fila.Fila(str(tmp_path))
    f.registrar_falho(T_VIDEO, "rede", nome="Artista — Clipe", flags=["-d", "/a"])
    f.registrar_falho(
        "https://listen.tidal.com/video/123",
        "rede",
        nome="Artista — Clipe",
        flags=["-d", "/b"],
    )
    chamadas = []

    async def baixar_item(item, posicao, total):
        chamadas.append(tuple(item.flags))

    resultado = _roda(fila.consumir_falhos(baixar_item, f))
    assert sorted(chamadas) == [("-d", "/a"), ("-d", "/b")]
    assert resultado.links == 2
    assert f.falhos() == []


def test_video_explicito_nao_perde_para_pendente_com_destino(tmp_path):
    # dl LINK @fila: pendente com destino próprio não substitui o
    # explícito; os dois baixam (explícito primeiro).
    f = fila.Fila(str(tmp_path))
    f.adicionar(T_VIDEO, flags=["-d", "/biblioteca"])
    chamadas = []

    async def baixar(links):
        chamadas.append(("nativo", links))

    async def delegar(item, indice, total, diretorio, sessao_atalho=False, **kw):
        chamadas.append(tuple(item.flags))
        return {"ok": True, "faixas": 1, "novas": 1, "puladas": 0, "falhas": 0}

    resultado = _roda(
        fila.consumir(baixar, [T_VIDEO], fila=f, delegar=delegar, sessao_atalho=True)
    )
    assert chamadas == [(), ("-d", "/biblioteca")]
    assert resultado.links == 2


def test_detalhe_do_json_video_misto_conta_separado():
    detalhe = fila.detalhe_do_json(
        {
            "ok": True,
            "faixas": 3,
            "novas": 3,
            "puladas": 0,
            "falhas": 0,
            "itens": [
                {
                    "nome": "Artista — Disco",
                    "tipo": "album",
                    "total": 2,
                    "novas": 2,
                    "puladas": 0,
                    "falhas": 0,
                    "prontas": 2,
                },
                {
                    "nome": "Artista — Clipe",
                    "tipo": "video",
                    "total": 1,
                    "novas": 1,
                    "puladas": 0,
                    "falhas": 0,
                    "prontas": 1,
                },
            ],
        }
    )
    assert detalhe["total"] == 3
    assert detalhe["videos"] == 1
    assert detalhe["novas_videos"] == 1


# --- token do dono da marca ativo / reserva antes do órfão ------------------
def test_token_dono_marca_ativo_nao_rouba_nem_apaga_alheia(tmp_path, monkeypatch):
    monkeypatch.delenv(fila.ENV_TOKEN_ATIVO, raising=False)
    monkeypatch.delenv(fila.ENV_SESSAO, raising=False)
    dono = fila.Fila(str(tmp_path))
    assert dono.reservar_ativo() is True
    assert dono.token_ativo
    outro = fila.Fila(str(tmp_path))
    outro._token_ativo = ""
    assert outro.reservar_ativo() is False  # marca recente do dono
    outro.marcar_ativo()  # sem token: não rouba a marca alheia
    assert dono._token_da_marca() == dono.token_ativo
    outro.limpar_ativo()  # nem apaga
    assert dono.esta_ativo()
    # Delegado com o token do dono renova a mesma marca, mas não apaga.
    delegado = fila.Fila(str(tmp_path))
    delegado._token_ativo = dono.token_ativo
    delegado.marcar_ativo()
    assert dono._token_da_marca() == dono.token_ativo
    monkeypatch.setenv(fila.ENV_SESSAO, "1")
    delegado.limpar_ativo()
    assert dono.esta_ativo()
    monkeypatch.delenv(fila.ENV_SESSAO)
    dono.limpar_ativo()
    assert not dono.esta_ativo()


def test_reservar_antes_de_recuperar_orfao(tmp_path, monkeypatch):
    monkeypatch.delenv(fila.ENV_TOKEN_ATIVO, raising=False)
    f = fila.Fila(str(tmp_path))
    f.adicionar(Q_ALBUM)
    assert f.reivindicar() is not None  # .andamento de um comando morto
    # Outro consumidor vivo: consumir recusa SEM recuperar o órfão dele.
    outro = fila.Fila(str(tmp_path))
    outro._token_ativo = ""
    assert outro.reservar_ativo() is True

    async def baixar(links):  # pragma: no cover - não pode baixar
        raise AssertionError

    with pytest.raises(fila.FilaOcupada):
        _roda(fila.consumir(baixar, fila=fila.Fila(str(tmp_path))))
    assert len(f.em_andamento()) == 1  # órfão intacto
    outro.limpar_ativo()
    baixados = []

    async def baixar2(links):
        baixados.extend(links)

    resultado = _roda(fila.consumir(baixar2, fila=fila.Fila(str(tmp_path))))
    assert baixados == [Q_ALBUM]  # reservou, recuperou e baixou
    assert resultado.links == 1
    assert not f.esta_ativo()


def test_registrar_falho_dedup_pendente_e_flags(tmp_path):
    f = fila.Fila(str(tmp_path))
    f.adicionar(Q_ALBUM)
    f.registrar_falho(Q_ALBUM, "rede")  # já pendente: nada a registrar
    assert f.falhos() == [] and len(f.pendentes()) == 1
    f.registrar_falho(Q_FAIXA, "rede")
    f.registrar_falho(Q_FAIXA, "rede de novo")  # dedup: soma tentativa
    assert len(f.falhos()) == 1
    assert f.falhos()[0].tentativas == 2
    assert f.falhos()[0].motivo == "rede de novo"
    # Flags diferentes são outro pedido: registra separado.
    f.registrar_falho(Q_FAIXA, "rede", flags=["-d", "/a"])
    assert len(f.falhos()) == 2
