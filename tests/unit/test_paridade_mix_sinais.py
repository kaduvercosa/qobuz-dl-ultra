"""Paridade: mix do Tidal via Qobuz e restauração de handlers de sinal.

O tidal-dl-ultra não baixa ``/mix/`` (o parser dele recusa o tipo), então
o Qobuz também não inventa um mix próprio nem delega o link: adicionar e
nome recusam em texto puro. Se o link entrar como fonte inicial de
``dl LINK @fila``/``fila baixar LINK``, ele vira falho visível — e aí
listar, ``retry --simular``, remover por link e o resumo do Atalho têm
que tratar o item sem dono sem ``KeyError`` nem rótulo inventado
(``[ QOBUZ · ÁLBUM ]``).

Handlers de sinal: quem instala restaura o anterior ao sair — inclusive
``SIG_DFL`` (0, falso em teste de verdade) no downloader e os handlers
de SIGINT/SIGTERM do comando no CLI.
"""

from __future__ import annotations

import asyncio
import signal
from types import SimpleNamespace

import pytest

from qobuz_dl import atalho, cli, downloader, fila
from qobuz_dl.auxiliares import plataforma as plat

pytestmark = pytest.mark.unit

MIX = "https://tidal.com/browse/mix/abc123"
MIX_QUERY = MIX + "?code=SEGREDO123"


@pytest.fixture(autouse=True)
def _ambiente(monkeypatch):
    monkeypatch.setenv("ULTRA_DL_FILA_REDE", "0")
    monkeypatch.delenv("QOBUZ_DL_PROFILE", raising=False)
    monkeypatch.delenv("TIDAL_DL_PROFILE", raising=False)
    anteriores = {
        numero: signal.getsignal(numero) for numero in (signal.SIGINT, signal.SIGTERM)
    }
    yield
    for numero, anterior in anteriores.items():
        signal.signal(numero, anterior)


@pytest.mark.parametrize(
    "link",
    [
        MIX,
        "https://tidal.com/mix/abc123",
        "https://listen.tidal.com/mix/abc123",
        "tidal://mix/abc123",
        "https://open.qobuz.com/mix/123",
    ],
)
def test_mix_nao_e_link_de_nenhum_dos_dois(link):
    assert fila.chave_geral(link) is None
    assert fila.programa_do_link(link) == ""


def test_mix_adicionar_e_nome_recusam_sem_gravar(tmp_path, capsys):
    f = fila.Fila(str(tmp_path))
    assert fila.executar("adicionar", [MIX_QUERY], fila=f) == 2
    saida = capsys.readouterr().out
    assert "Link não reconhecido" in saida
    assert "tidal.com/browse/mix/abc123" in saida
    assert "SEGREDO123" not in saida
    assert f.pendentes() == [] and f.falhos() == []

    assert fila.executar("nome", [MIX_QUERY], fila=f) == 0
    saida = capsys.readouterr().out
    assert saida.strip() == "Link não reconhecido: tidal.com/browse/mix/abc123"


def test_mix_inicial_vira_falho_tratavel_no_retry_e_remover(tmp_path, capsys):
    f = fila.Fila(str(tmp_path))
    chamadas = []

    async def baixar(urls):  # pragma: no cover - não pode ser chamado
        chamadas.append(("baixar", urls))

    async def delegar(*args, **kwargs):  # pragma: no cover - idem
        chamadas.append(("delegar", args))
        return {}

    resultado = asyncio.run(fila.consumir(baixar, [MIX_QUERY], fila=f, delegar=delegar))
    assert chamadas == []
    assert resultado.falharam == [MIX_QUERY]
    (item,) = f.falhos()
    assert item.dono == ""
    assert "link não reconhecido" in item.motivo

    assert fila.executar("listar", [], fila=f) == 0
    saida = capsys.readouterr().out
    assert "tidal.com/browse/mix/abc123" in saida
    assert "SEGREDO123" not in saida

    # Antes: KeyError '' (resolver_programa de dono vazio).
    assert fila.executar("retry", ["--simular"], fila=f) == 0
    saida = capsys.readouterr().out
    assert "link não reconhecido" in saida
    assert "SEGREDO123" not in saida

    # Remover pelo link (sem a query) também alcança o falho sem dono.
    assert f.remover(MIX) is not None
    assert f.falhos() == []


def test_delegacao_de_item_sem_dono_nao_levanta_keyerror(tmp_path, monkeypatch):
    item = fila.Item("", "", MIX, "falhou")
    assert fila.resolver_programa("") is None
    with pytest.raises(RuntimeError, match="link não reconhecido"):
        fila.comando_delegacao(item)
    with pytest.raises(RuntimeError, match="link não reconhecido"):
        asyncio.run(fila.delegar_item(item, 1, 1, str(tmp_path)))
    monkeypatch.setenv("QOBUZ_DL_PROFILE", "casa")
    monkeypatch.setenv("TIDAL_DL_PROFILE", "casa")
    ambiente = fila.ambiente_delegacao(item, 1, 1, str(tmp_path))
    assert "QOBUZ_DL_PROFILE" not in ambiente
    assert "TIDAL_DL_PROFILE" not in ambiente


def test_atalho_resumo_mix_sem_rotulo_inventado():
    a = atalho.Atalho(executar=lambda comando: 0)
    item = fila.Item("", "", MIX_QUERY, "andamento")
    a.definir_item(item, 1, 1, 0)
    a.registrar_link_falho(MIX_QUERY)
    a.finalizar_item(
        fila.ItemResultado(
            link=MIX_QUERY,
            programa="",
            tipo="",
            ok=False,
            motivo="link não reconhecido: tidal.com/browse/mix/abc123",
        )
    )
    texto, dados = a.resumo(ok=True)
    assert "[ LINK ]" in texto
    assert "tidal.com/browse/mix/abc123" in texto
    assert "[ QOBUZ" not in texto
    assert "Álbum abc123" not in texto
    assert "SEGREDO123" not in texto
    assert dados["itens"][0]["programa"] == ""
    assert dados["itens"][0]["tipo"] == ""
    assert dados["ok"] is False


def test_cli_restaura_handlers_de_sinal(monkeypatch, tmp_path):
    def anterior_int(_sig, _frame):  # pragma: no cover - só identidade
        pass

    def anterior_term(_sig, _frame):  # pragma: no cover - só identidade
        pass

    signal.signal(signal.SIGINT, anterior_int)
    signal.signal(signal.SIGTERM, anterior_term)

    async def ativa(_qobuz):
        return True

    monkeypatch.setattr(cli, "_garantir_assinatura_ativa", ativa)
    monkeypatch.setattr(cli, "_remove_leftovers", lambda _pasta: None)

    class QobuzFalso:
        directory = str(tmp_path)

        async def download_list_of_urls(self, urls):
            # Durante o comando valem os handlers do CLI.
            assert signal.getsignal(signal.SIGINT) is not anterior_int
            assert signal.getsignal(signal.SIGTERM) is not anterior_term

    args = SimpleNamespace(
        command="dl",
        SOURCE=["https://play.qobuz.com/album/1"],
        atalho=False,
        simular=False,
    )
    asyncio.run(cli._handle_commands(QobuzFalso(), args))
    assert signal.getsignal(signal.SIGINT) is anterior_int
    assert signal.getsignal(signal.SIGTERM) is anterior_term


def test_cli_restaura_handlers_quando_assinatura_recusa(monkeypatch, tmp_path):
    def anterior(_sig, _frame):  # pragma: no cover - só identidade
        pass

    signal.signal(signal.SIGINT, anterior)
    signal.signal(signal.SIGTERM, signal.SIG_DFL)

    async def recusada(_qobuz):
        return False

    monkeypatch.setattr(cli, "_garantir_assinatura_ativa", recusada)
    monkeypatch.setattr(cli, "_remove_leftovers", lambda _pasta: None)
    args = SimpleNamespace(
        command="dl",
        SOURCE=["https://play.qobuz.com/album/1"],
        atalho=False,
        simular=False,
    )
    qobuz = SimpleNamespace(directory=str(tmp_path))
    asyncio.run(cli._handle_commands(qobuz, args))
    assert signal.getsignal(signal.SIGINT) is anterior
    assert signal.getsignal(signal.SIGTERM) == signal.SIG_DFL


@pytest.mark.parametrize("anterior", [signal.SIG_DFL, signal.SIG_IGN])
def test_downloader_restaura_sigint_anterior(monkeypatch, tmp_path, anterior):
    class FakeSession:
        async def aclose(self):
            return None

    monkeypatch.setattr(downloader.httpx, "AsyncClient", lambda *a, **kw: FakeSession())
    obj = downloader.Download(
        SimpleNamespace(), "album-1", str(tmp_path), 6, fetch_lyrics=False
    )

    async def get_album_meta(item_id):
        return {
            "streamable": True,
            "title": "Album",
            "url": "album-url",
            "release_date_original": "2024-01-01",
            "artist": {"name": "Artist"},
            "image": {"large": "https://example.test/cover.jpg"},
            "tracks": {"items": []},
        }

    obj.client.get_album_meta = get_album_meta

    async def get_format(*args, **kwargs):
        return ("flac", True, 16, 44100)

    monkeypatch.setattr(obj, "_get_format", get_format)
    signal.signal(signal.SIGINT, anterior)
    assert asyncio.run(obj.download_release()) is False
    # SIG_DFL é 0: o `if original_sigint:` antigo não restaurava e o
    # handler do download vazava para o resto do processo.
    assert signal.getsignal(signal.SIGINT) == anterior


@pytest.mark.parametrize("sem_nucleo", [False, True])
def test_sinais_encerramento_sinal_repetido_restaura(monkeypatch, sem_nucleo):
    if sem_nucleo:
        monkeypatch.setattr(plat, "_nucleo", None)
    anterior = signal.getsignal(signal.SIGTERM)
    recebidos = []
    with plat.sinais_encerramento(
        recebidos.append, sinais=[signal.SIGTERM, signal.SIGTERM]
    ):
        handler = signal.getsignal(signal.SIGTERM)
        assert handler is not anterior
        handler(signal.SIGTERM, None)
    assert recebidos == [signal.SIGTERM]
    assert signal.getsignal(signal.SIGTERM) == anterior


def test_retry_real_mix_falha_limpo_e_continua_falho(tmp_path, monkeypatch):
    monkeypatch.setenv("ULTRA_DL_FILA_DIR", str(tmp_path))
    f = fila.Fila(str(tmp_path))
    f.registrar_falho(MIX_QUERY, "link não reconhecido: tidal.com/browse/mix/abc123")
    qobuz = SimpleNamespace(directory=str(tmp_path), _login_falhou="")
    args = SimpleNamespace(command="retry", items=[], atalho=False, simular=False)
    codigo = asyncio.run(cli._retry_fila(qobuz, args))
    assert codigo == 1
    (item,) = f.falhos()
    assert item.tentativas == 2
    assert "link não reconhecido" in item.motivo
    assert "KeyError" not in item.motivo


def test_atalho_resumo_retry_mix_sem_rotulo_inventado():
    a = atalho.Atalho(executar=lambda comando: 0, modo_retry=True)
    item = fila.Item("", "", MIX_QUERY, "andamento")
    a.definir_item(item, 1, 1, 0, retry=True, nome="")
    a.finalizar_item(
        fila.ItemResultado(
            link=MIX_QUERY,
            programa="",
            tipo="",
            ok=False,
            motivo="link não reconhecido: tidal.com/browse/mix/abc123",
        )
    )
    texto, dados = a.resumo(ok=True)
    assert "[ LINK ]" in texto
    assert "[ QOBUZ" not in texto
    assert "SEGREDO123" not in texto
    assert dados["ok"] is False


def test_fila_baixar_inicial_mix_resumo_terminal(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ULTRA_DL_FILA_DIR", str(tmp_path))

    class QobuzFalso:
        directory = str(tmp_path)

        async def download_list_of_urls(self, urls):  # pragma: no cover
            raise AssertionError("mix não baixa nativamente nem delega")

    resultado = asyncio.run(
        cli._baixar_fontes(QobuzFalso(), [MIX_QUERY, fila.TOKEN], None)
    )
    assert resultado is not None
    assert resultado.falharam == [MIX_QUERY]
    saida = capsys.readouterr().out
    assert "[LINK] tidal.com/browse/mix/abc123" in saida
    assert "SEGREDO123" not in saida


def test_lista_inicial_continua_nativa_qobuz(tmp_path):
    lista = tmp_path / "lista.txt"
    lista.write_text("https://play.qobuz.com/album/1\n", encoding="utf-8")
    f = fila.Fila(str(tmp_path / "fila"))
    donos = []

    async def baixar(urls):
        donos.append(("baixar", urls))

    resultado = asyncio.run(
        fila.consumir(
            baixar,
            [str(lista)],
            fila=f,
            ao_item=lambda item, *_: donos.append(("item", item.dono)),
        )
    )
    assert resultado.falharam == []
    assert ("item", "qobuz") in donos
    f.registrar_falho(str(lista), "rede caiu")
    (falho,) = f.falhos()
    assert falho.dono == "qobuz"


def test_remover_lista_com_hash_remove_a_exata(tmp_path):
    f = fila.Fila(str(tmp_path))
    f.registrar_falho("lista#rock.txt", "rede caiu")
    f.registrar_falho("lista#jazz.txt", "rede caiu")
    removido = f.remover("lista#jazz.txt")
    assert removido is not None
    assert removido.link == "lista#jazz.txt"
    assert [item.link for item in f.falhos()] == ["lista#rock.txt"]


def test_registrar_falho_lista_relativa_grava_caminho_absoluto(tmp_path, monkeypatch):
    origem = tmp_path / "rock"
    origem.mkdir()
    lista = origem / "lista.txt"
    lista.write_text("https://play.qobuz.com/album/1\n", encoding="utf-8")
    monkeypatch.chdir(origem)
    f = fila.Fila(str(tmp_path / "fila"))
    f.registrar_falho("lista.txt", "rede caiu")
    (falho,) = f.falhos()
    # Retry de outra pasta com lista homônima não pode trocar o pedido.
    assert falho.link == str(lista)
    assert falho.dono == "qobuz"


def test_remover_lista_pelo_relativo_original(tmp_path, monkeypatch):
    origem = tmp_path / "musica"
    origem.mkdir()
    lista = origem / "lista.txt"
    lista.write_text("https://play.qobuz.com/album/1\n", encoding="utf-8")
    monkeypatch.chdir(origem)
    f = fila.Fila(str(tmp_path / "fila"))
    f.registrar_falho("lista.txt", "rede caiu")
    removido = f.remover("lista.txt")
    assert removido is not None
    assert removido.link == str(lista)
    assert f.falhos() == []


def test_remover_mix_pelo_endereco_da_listagem(tmp_path):
    f = fila.Fila(str(tmp_path))
    f.registrar_falho(MIX_QUERY, "link não reconhecido")
    removido = f.remover("tidal.com/browse/mix/abc123")
    assert removido is not None
    assert removido.link == MIX_QUERY
    assert f.falhos() == []


def test_remover_endereco_ambiguo_nao_apaga_errado(tmp_path):
    f = fila.Fila(str(tmp_path))
    f.registrar_falho("https://www.youtube.com/watch?v=AAA", "x")
    f.registrar_falho("https://www.youtube.com/watch?v=BBB", "x")
    assert f.remover("www.youtube.com/watch") is None
    assert len(f.falhos()) == 2
    removido = f.remover("https://www.youtube.com/watch?v=BBB")
    assert removido is not None
    assert removido.link.endswith("v=BBB")
