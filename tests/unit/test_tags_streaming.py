"""``tags`` em streaming: bloco ao concluir, viva de 5 s, superfícies limpas.

Desenho aprovado em vídeo (2026-12-29, igual nos três programas):
cabeçalho no início com respiro 1/1, bloco por arquivo concluído com
flush mesmo em pipe, ``max_workers`` com emissão serializada na ordem
de conclusão e índice ``[03/16]``, painel ÁLBUM uma vez por álbum
junto do primeiro item concluído dele (mesmo intercalado), linha viva
só após 5 s sem bloco (etapa/provedor/tempo/teto, some no bloco, sem
permanente de 30 s nem resumo de esperas), ``--quiet``/Atalho/JSON
limpos, guia de 40 colunas, accent só no rótulo e Ctrl+C com os
blocos já concluídos na tela, sem viva fantasma. Sem rede real: a
resolução de metadados e a Apple são dublês.
"""

import asyncio
import os
import re
import sys
from types import SimpleNamespace

import pytest

from qobuz_dl import retro_tags, ui
from qobuz_dl.tags.retro_tags import _VivaTags

pytestmark = pytest.mark.unit

ANSI = re.compile(r"\x1b\[[0-9;]*m")


class Coletor:
    """stdout/stderr falso (pipe ou TTY) contando flushes."""

    encoding = "utf-8"

    def __init__(self, tty=False, eventos=None, nome=""):
        self.partes = []
        self.flushes = 0
        self._tty = tty
        self._eventos = eventos
        self._nome = nome

    def write(self, texto):
        self.partes.append(str(texto))
        if self._eventos is not None:
            self._eventos.append((self._nome, str(texto)))
        return len(str(texto))

    def flush(self):
        self.flushes += 1

    def isatty(self):
        return self._tty

    @property
    def texto(self):
        return "".join(self.partes)


class Ambiente:
    """Pasta com arquivos falsos e dublês de Qobuz/Apple/gravação."""

    def __init__(self, tmp_path, monkeypatch):
        self.pasta = tmp_path
        self.ids = {}  # nome -> track_id
        self.albuns = {}  # track_id -> álbum
        self.eventos = {}  # track_id -> asyncio.Event que segura a resolução
        self.atrasos = {}  # track_id -> segundos de atraso na resolução
        self.falhar = set()  # track_ids que levantam KeyboardInterrupt
        self.ativos = 0
        self.max_ativos = 0
        self.gravados = []

        monkeypatch.setattr(
            retro_tags,
            "extract_track_id",
            lambda p: self.ids.get(os.path.basename(p)),
        )
        monkeypatch.setattr(retro_tags, "extract_album_id", lambda p: None)
        monkeypatch.setattr(retro_tags, "_resolve_metadata", self._resolver)
        monkeypatch.setattr(retro_tags, "_fetch_apple_cover_for_track", self._sem_apple)
        monkeypatch.setattr(retro_tags, "_decide_album_cover", self._sem_decisao)
        monkeypatch.setattr(retro_tags, "make_client", lambda **kw: _Sessao())
        monkeypatch.setattr(retro_tags.metadata, "tag_flac", self._tag)
        monkeypatch.setattr(retro_tags, "snapshot_tags", lambda p: {})

    async def _resolver(self, client, track_id, album_id, cache):
        self.ativos += 1
        self.max_ativos = max(self.max_ativos, self.ativos)
        try:
            if str(track_id) in self.falhar:
                raise KeyboardInterrupt
            evento = self.eventos.get(str(track_id))
            if evento is not None:
                await evento.wait()
            atraso = self.atrasos.get(str(track_id), 0)
            if atraso:
                await asyncio.sleep(atraso)
            album = self.albuns.get(str(track_id), {"id": "ALB", "title": "Disco"})
            item = {
                "id": track_id,
                "title": f"Faixa {track_id}",
                "performer": {"name": "Banda"},
            }
            return item, dict(album), False
        finally:
            self.ativos -= 1

    async def _sem_apple(self, item, album, sessao):
        return (None, None, "sem candidato no teste")

    async def _sem_decisao(self, album, sessao, resultados):
        return {
            "url": None,
            "source": None,
            "method": None,
            "note": None,
            "path": None,
            "used": False,
        }

    def _tag(self, filename, root, final, item, album, istrack, em_image, **kw):
        self.gravados.append(os.path.basename(filename))

    def arquivo(self, nome, track_id, album=None):
        (self.pasta / nome).write_bytes(b"")
        self.ids[nome] = str(track_id)
        if album is not None:
            self.albuns[str(track_id)] = album

    def settings(self, **kw):
        base = {"multi_value_tags": True, "max_workers": 3}
        base.update(kw)
        return SimpleNamespace(**base)

    async def rodar(self, **kw):
        settings = kw.pop("settings", None) or self.settings()
        return await retro_tags.retag_directory(
            str(self.pasta), SimpleNamespace(), settings, **kw
        )


class _Sessao:
    async def aclose(self):
        pass


@pytest.fixture
def amb(tmp_path, monkeypatch):
    monkeypatch.setattr(ui, "raw_width", lambda *a, **k: 80)
    ui.configure(quiet=False, verbose=False, color=False)
    return Ambiente(tmp_path, monkeypatch)


async def _esperar(condicao, limite=5.0):
    loop = asyncio.get_running_loop()
    fim = loop.time() + limite
    while not condicao():
        if loop.time() > fim:
            raise AssertionError("condição não chegou a tempo")
        await asyncio.sleep(0.01)


# ------------------------------------------------------------ streaming
def test_bloco_sai_antes_do_lento_fechar_com_flush_em_pipe(amb, monkeypatch):
    amb.arquivo("a.flac", 1)
    amb.arquivo("b.flac", 2)
    liberar = asyncio.Event()
    amb.eventos["2"] = liberar
    saida = Coletor()  # pipe: sem TTY
    monkeypatch.setattr(sys, "stdout", saida)

    async def rodar():
        tarefa = asyncio.ensure_future(amb.rodar())
        # O bloco na vez sai já, sem esperar o lento seguinte.
        await _esperar(lambda: "[01/02]" in saida.texto)
        assert "[02/02]" not in saida.texto
        assert "Resumo" not in saida.texto
        assert saida.flushes > 0  # flush explícito mesmo em pipe
        liberar.set()
        return await tarefa

    stats = asyncio.run(rodar())
    assert stats["updated"] + stats["unchanged"] == 2
    assert "[02/02]" in saida.texto and "Resumo" in saida.texto


def test_ordem_certa_serializada_indice_zero_e_painel_uma_vez(amb, capsys):
    album_a = {"id": "A1", "title": "Primeiro", "artist": {"name": "Banda"}}
    album_b = {"id": "A2", "title": "Segundo", "artist": {"name": "Banda"}}
    amb.arquivo("a.flac", 1, album_a)
    amb.arquivo("b.flac", 2, album_b)
    amb.arquivo("c.flac", 3, album_a)
    # Conclusão fora da ordem do lote: b, c, a (álbum A intercalado).
    amb.atrasos = {"1": 0.3, "2": 0.02, "3": 0.15}
    asyncio.run(amb.rodar())
    out = ANSI.sub("", capsys.readouterr().out)
    indices = re.findall(r"\[(\d\d/\d\d)\] Banda - Faixa", out)
    # Ordem certa por álbum (A: 01,03; depois B: 02), com zero --
    # faixa sem ID local entra no grupo do álbum resolvido.
    assert indices == ["01/03", "03/03", "02/03"]
    # Painel uma vez por álbum, mesmo com o A voltando intercalado.
    assert out.count("Primeiro") == 1
    assert out.count("Segundo") == 1
    # Emissão serializada: nenhum bloco se mistura com o seguinte.
    linhas = out.splitlines()
    for i, linha in enumerate(linhas):
        if re.search(r"\[\d\d/\d\d\] Banda", linha):
            assert "Resultado:" in linhas[i + 1]


def test_max_workers_um_serializa_o_processamento(amb, capsys):
    for i in (1, 2, 3):
        amb.arquivo(f"{i}.flac", i)
        amb.atrasos[str(i)] = 0.05
    asyncio.run(amb.rodar(settings=amb.settings(max_workers=1)))
    assert amb.max_ativos == 1
    out = capsys.readouterr().out
    assert re.findall(r"\[(\d\d/\d\d)\]", out)[:3] == ["01/03", "02/03", "03/03"]


# ------------------------------------------------------------------ viva
def test_viva_so_apos_5s_sem_bloco_e_some_no_bloco():
    relogio = [100.0]
    escritas = []
    viva = _VivaTags(
        escrever=escritas.append,
        tty=True,
        largura=40,
        cor=True,
        accent="\x1b[38;2;1;2;3m",
        relogio=lambda: relogio[0],
    )
    viva.etapa("item-1", "Capa", "Apple", 30.0)
    relogio[0] = 104.9
    viva.tick()
    assert escritas == []  # antes dos 5 s, nada
    relogio[0] = 105.0
    viva.tick()
    assert len(escritas) == 1
    linha = escritas[0]
    assert linha.startswith("\n\r\033[K")  # vive em linha própria
    limpa = ANSI.sub("", linha)
    assert "Capa: Apple" in limpa and "5s/30s" in limpa  # etapa/provedor/tempo/teto
    assert len(limpa.strip()) <= 39  # nunca a última das 40 colunas
    # Accent só no rótulo: reset logo depois de "Capa: ".
    assert "\x1b[38;2;1;2;3m[*] Capa: \x1b[0mApple" in linha
    # Bloco sai: a viva some e a contagem recomeça do bloco.
    relogio[0] = 108.0
    viva.registrar_bloco()
    assert escritas[-1] == "\r\033[K\n"
    relogio[0] = 112.9
    viva.tick()
    assert escritas[-1] == "\r\033[K\n"  # ainda sem 5 s do bloco
    relogio[0] = 113.0
    viva.tick()
    assert "13s/30s" in ANSI.sub("", escritas[-1])
    viva.parar()
    assert escritas[-1] == "\r\033[K\n"  # sem resíduo, sem permanente
    assert "[!]" not in "".join(escritas)


def test_viva_desligada_nao_escreve():
    escritas = []
    for ativa, tty in ((False, True), (True, False)):
        viva = _VivaTags(
            escrever=escritas.append, tty=tty, ativa=ativa, relogio=lambda: 1000.0
        )
        viva.etapa("x", "Tags", "Qobuz")
        viva.tick()
        viva.parar()
    assert escritas == []


def test_viva_integracao_some_no_bloco_sem_permanente(amb, monkeypatch):
    amb.arquivo("a.flac", 1)
    liberar = asyncio.Event()
    amb.eventos["1"] = liberar
    eventos = []
    saida = Coletor(eventos=eventos, nome="stdout")
    erros = Coletor(tty=True, eventos=eventos, nome="stderr")
    monkeypatch.setattr(sys, "stdout", saida)
    monkeypatch.setattr(sys, "stderr", erros)
    monkeypatch.setattr(ui, "raw_width", lambda *a, **k: 40)
    monkeypatch.setattr(retro_tags, "_LIMIAR_VIVA_TAGS_S", 0.05)

    async def rodar():
        tarefa = asyncio.ensure_future(amb.rodar(settings=amb.settings(max_workers=1)))
        await _esperar(lambda: "\n\r\033[K[*]" in erros.texto)
        assert "[01/01]" not in saida.texto  # viva antes do bloco
        liberar.set()
        return await tarefa

    asyncio.run(rodar())
    assert "[01/01]" in saida.texto and "Resumo" in saida.texto
    assert erros.texto.startswith("\n\r\033[K")  # separa da linha acima
    assert "\r\033[K\n" in erros.texto  # apaga e encerra antes do bloco
    assert erros.texto.endswith("\n")
    combinado = "".join(texto for _, texto in eventos)
    viva = combinado.index("\n\r\033[K[*]")
    apagada = combinado.index("\r\033[K\n", viva)
    bloco = combinado.index("[01/01]", apagada)
    assert viva < apagada < bloco  # o bloco permanente substitui a viva
    assert "[!]" not in erros.texto  # nenhuma linha permanente de demora
    for linha in ANSI.sub("", saida.texto).splitlines():
        # Guia de 40 colunas (caminho longo de uma palavra só é exceção).
        assert len(linha) <= 40 or len(linha.split()) <= 1


def test_vigia_geral_desligado_sem_permanente_nem_resumo(amb, monkeypatch):
    """Durante o tags, o vigia geral não emite permanente nem resumo."""
    from qobuz_dl.auxiliares import demora

    amb.arquivo("a.flac", 1)
    vigia = demora.vigia_padrao()
    antes = vigia.config.ativo
    historico_antes = len(vigia._historico)
    asyncio.run(amb.rodar())
    assert vigia.config.ativo == antes  # estado anterior restaurado
    assert len(vigia._historico) == historico_antes  # nada p/ o resumo


# ------------------------------------------------------- superfícies limpas
@pytest.mark.parametrize("superficie", ["quiet", "atalho", "json"])
def test_quiet_atalho_json_limpos(amb, monkeypatch, capsys, superficie):
    amb.arquivo("a.flac", 1)
    extras = {}
    if superficie == "quiet":
        ui.configure(quiet=True, verbose=False, color=False)
    elif superficie == "atalho":
        ui.configure(quiet=False, verbose=False, color=False, atalho=True)
    else:
        extras = {"json_modo": True}
    asyncio.run(amb.rodar(**extras))
    capturado = capsys.readouterr()
    assert capturado.out == "" and capturado.err == ""
    assert amb.gravados == ["a.flac"]  # processou igual


def test_progress_json_do_perfil_e_env_demora_nao_calam_tags(amb, monkeypatch):
    """progress_json persistente e QOBUZ_DL_DEMORA=json são do download/
    dos avisos de espera; a prévia do --dry-run aparece e a viva em
    texto não sai no stderr TTY nem passando do limiar."""
    amb.arquivo("a.flac", 1)
    monkeypatch.setenv("QOBUZ_DL_DEMORA", "json")
    liberar = asyncio.Event()
    amb.eventos["2"] = liberar
    saida, erros = Coletor(), Coletor(tty=True)
    monkeypatch.setattr(sys, "stdout", saida)
    monkeypatch.setattr(sys, "stderr", erros)
    monkeypatch.setattr(retro_tags, "_LIMIAR_VIVA_TAGS_S", 0.05)

    async def rodar():
        tarefa = asyncio.ensure_future(
            amb.rodar(
                settings=amb.settings(progress_json=True),
                dry_run=True,
            )
        )
        await asyncio.sleep(0.2)  # bem além do limiar da viva
        assert erros.texto == ""  # sem aviso de espera em texto
        liberar.set()
        return await tarefa

    asyncio.run(rodar())
    assert "[01/01]" in saida.texto and "Resumo da simulação" in saida.texto


def test_ctrl_c_mantem_blocos_sem_resumo_nem_fantasma(amb, monkeypatch):
    amb.arquivo("a.flac", 1)
    amb.arquivo("b.flac", 2)
    amb.falhar = {"2"}
    saida, erros = Coletor(), Coletor(tty=True)
    monkeypatch.setattr(sys, "stdout", saida)
    monkeypatch.setattr(sys, "stderr", erros)
    with pytest.raises(KeyboardInterrupt):
        asyncio.run(amb.rodar(settings=amb.settings(max_workers=1)))
    assert "[01/02]" in saida.texto  # bloco concluído já estava na tela
    assert "Resumo" not in saida.texto
    # Sem viva fantasma: última escrita no stderr é a limpeza (ou nada).
    assert erros.texto == "" or erros.texto.endswith("\r\033[K")
    assert "[!]" not in erros.texto


def test_pipe_fechado_marca_progresso_e_para_o_lote(amb, monkeypatch):
    """Devin #152: arquivo gravado é marcado no progresso antes do
    bloco; se o pipe fechar ao imprimir, a retomada não repete o
    concluído e o lote para em vez de gravar o resto sem leitor."""
    amb.arquivo("a.flac", 1)
    amb.arquivo("b.flac", 2)

    class PipeFechado(Coletor):
        def write(self, texto):
            if "[01/02]" in str(texto):
                raise BrokenPipeError("sem leitor")
            return super().write(texto)

    monkeypatch.setattr(sys, "stdout", PipeFechado())
    marcados = []
    progresso = SimpleNamespace(
        _skip_enabled=False,
        is_done=lambda p: False,
        start=lambda keep_done=False: None,
        mark=lambda p, outcome: marcados.append(os.path.basename(p)),
        finish=lambda: None,
        save=lambda: None,
    )
    with pytest.raises(BrokenPipeError):
        asyncio.run(amb.rodar(settings=amb.settings(max_workers=1), progress=progresso))
    assert amb.gravados == ["a.flac"]  # parou: b nem começou
    assert marcados == ["a.flac"]  # concluído marcado p/ a retomada
