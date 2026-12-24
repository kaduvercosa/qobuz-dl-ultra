"""`qobuz-dl fila`: a fila de links do Atalho como subcomando do programa."""

from __future__ import annotations

import argparse
import asyncio
import signal
from typing import Any

import pytest

from qobuz_dl import cli, fila, ui
from qobuz_dl.commands import SAIDA_POR_COMANDO, qobuz_dl_args

ALBUM = "https://play.qobuz.com/album/abc123"
FAIXA = "https://open.qobuz.com/track/777"
PLAYLIST = "https://play.qobuz.com/playlist/55"


@pytest.fixture(autouse=True)
def _fila_isolada(tmp_path, monkeypatch):
    """Cada teste usa uma pasta de fila própria e nunca consulta a rede."""
    monkeypatch.setenv("QOBUZ_DL_FILA_DIR", str(tmp_path / "fila"))
    monkeypatch.setenv("QOBUZ_DL_FILA_REDE", "0")
    return fila.Fila()


def _parse(*argv: str) -> argparse.Namespace:
    return qobuz_dl_args().parse_args(list(argv))


# --- parser -----------------------------------------------------------------
def test_fila_sem_acao_lista():
    a = _parse("fila")
    assert (a.command, a.action, a.items) == ("fila", "listar", [])


def test_fila_adicionar_leva_os_links():
    a = _parse("fila", "adicionar", ALBUM, FAIXA)
    assert (a.action, a.items) == ("adicionar", [ALBUM, FAIXA])


def test_fila_limpar_leva_o_que_apagar():
    assert _parse("fila", "limpar", "falhos").items == ["falhos"]


def test_fila_baixar_aceita_links_antes_da_fila():
    a = _parse("fila", "baixar", ALBUM)
    assert (a.action, a.items) == ("baixar", [ALBUM])


def test_fila_rejeita_acao_desconhecida():
    with pytest.raises(SystemExit):
        _parse("fila", "apagar")


def test_fila_aceita_as_opcoes_globais():
    a = _parse(
        "fila", "baixar", "--perfil", "casa", "--no-color", "--proxy", "http://p"
    )
    assert a.action == "baixar" and a.no_color is True


def test_fila_nao_tem_as_opcoes_de_download():
    """Qualidade/pasta ficam no `dl ... @fila`; `--atalho` vale p/ baixar/retry."""
    for flag in (["-q", "27"], ["-d", "x"]):
        with pytest.raises(SystemExit):
            _parse("fila", "baixar", *flag)
    assert _parse("fila", "baixar", "--atalho").atalho is True
    assert _parse("fila", "retry", "2", "--simular").simular is True


def test_fila_tem_codigo_de_saida_documentado():
    assert "fila" in SAIDA_POR_COMANDO


# --- ações locais (sem login) ----------------------------------------------
def test_adicionar_coloca_na_fila_e_confirma(capsys):
    assert fila.executar("adicionar", [ALBUM]) == 0
    saida = capsys.readouterr().out
    assert "Na fila: posição 1" in saida
    assert fila.Fila().contar_pendentes() == 1


def test_adicionar_link_repetido_nao_duplica(capsys):
    fila.executar("adicionar", [ALBUM])
    fila.executar("adicionar", [ALBUM])
    assert "Já está na fila" in capsys.readouterr().out
    assert fila.Fila().contar_pendentes() == 1


def test_adicionar_link_que_nao_e_do_qobuz_devolve_2(capsys):
    assert fila.executar("adicionar", ["https://exemplo.com/album/1"]) == 2
    assert "Link não reconhecido" in capsys.readouterr().out
    assert fila.Fila().contar_pendentes() == 0


@pytest.mark.parametrize("acao", ["adicionar", "nome"])
def test_acoes_que_precisam_de_link_devolvem_2_sem_link(acao, capsys):
    assert fila.executar(acao, []) == 2
    assert f"qobuz-dl fila {acao} LINK" in capsys.readouterr().err


def test_listar_mostra_o_que_espera(capsys):
    fila.executar("adicionar", [ALBUM, FAIXA])
    capsys.readouterr()
    assert fila.executar("listar") == 0
    saida = capsys.readouterr().out
    assert "Fila: 2 esperando" in saida
    assert "Esperando" in saida


def test_listar_e_repetir_nao_aceitam_argumentos(capsys):
    assert fila.executar("listar", ["x"]) == 2
    assert fila.executar("repetir", ["x"]) == 2
    assert "sem argumentos" in capsys.readouterr().err


def test_repetir_devolve_os_que_falharam(capsys):
    f = fila.Fila()
    f.registrar_falho(ALBUM, "falha de teste")
    assert f.contar_pendentes() == 0
    assert fila.executar("repetir") == 0
    assert "1 link(s) voltaram para a fila." in capsys.readouterr().out
    assert fila.Fila().contar_pendentes() == 1


def test_limpar_so_falhos_preserva_os_pendentes(capsys):
    f = fila.Fila()
    f.adicionar(FAIXA)
    f.registrar_falho(ALBUM, "x")
    assert fila.executar("limpar", ["falhos"]) == 0
    assert "1 link(s) apagados" in capsys.readouterr().out
    assert fila.Fila().contar_pendentes() == 1
    assert fila.Fila().falhos() == []


def test_limpar_sem_argumento_apaga_tudo(capsys):
    f = fila.Fila()
    f.adicionar(FAIXA)
    f.registrar_falho(ALBUM, "x")
    assert fila.executar("limpar") == 0
    assert "2 link(s) apagados" in capsys.readouterr().out
    assert fila.Fila().contar_pendentes() == 0


@pytest.mark.parametrize("argumentos", [["tudo", "falhos"], ["quase"]])
def test_limpar_com_argumento_invalido_devolve_2(argumentos, capsys):
    assert fila.executar("limpar", argumentos) == 2
    assert "Uso: qobuz-dl fila limpar" in capsys.readouterr().err


def test_acao_desconhecida_devolve_2(capsys):
    assert fila.executar("baixar") == 2  # o baixar não é daqui: entra na conta
    assert "Ação desconhecida" in capsys.readouterr().err


def test_python_m_fila_continua_igual(capsys):
    assert fila.main(["adicionar", ALBUM]) == 0
    assert fila.main(["limpar", "pendentes"]) == 0
    assert fila.Fila().contar_pendentes() == 0
    assert "1 link(s) apagados" in capsys.readouterr().out


def test_fila_dir_do_python_m_vale_para_a_acao(tmp_path, capsys):
    outra = str(tmp_path / "outra")
    assert fila.main(["--dir", outra, "adicionar", PLAYLIST]) == 0
    assert fila.Fila(outra).contar_pendentes() == 1
    assert fila.Fila().contar_pendentes() == 0


# --- assistente de 1ª execução ----------------------------------------------
@pytest.mark.parametrize(
    "argv,esperado",
    [
        (["fila"], True),
        (["fila", "listar"], True),
        (["fila", "adicionar", ALBUM], True),
        (["--perfil", "casa", "fila", "limpar"], True),
        (["fila", "baixar"], False),
        (["fila", "baixar", ALBUM], False),
        (["--perfil", "casa", "fila", "baixar"], False),
        (["fila", "-h"], True),
    ],
)
def test_so_o_baixar_pode_abrir_o_assistente(argv, esperado):
    assert cli._dispensa_assistente(argv) is esperado


# --- baixar -----------------------------------------------------------------
class _QobuzFalso:
    def __init__(self, falham: tuple[str, ...] = ()) -> None:
        self.chamadas: list[list[str]] = []
        self.directory = "."
        self._falham = falham

    async def download_list_of_urls(self, urls: list[str]) -> None:
        self.chamadas.append(list(urls))
        if any(u in self._falham for u in urls):
            raise RuntimeError("falha de teste")


def _args(*itens: str) -> argparse.Namespace:
    return argparse.Namespace(command="fila", action="baixar", items=list(itens))


@pytest.fixture
def _sem_assinatura_e_sigint(monkeypatch):
    async def _ativa(_qobuz: Any) -> bool:
        return True

    monkeypatch.setattr(cli, "_garantir_assinatura_ativa", _ativa)
    # o `finally` do `_handle_commands` varre sobras de download na pasta do cliente
    monkeypatch.setattr(cli, "_remove_leftovers", lambda _pasta: None)
    antigo = signal.getsignal(signal.SIGINT)
    yield
    signal.signal(signal.SIGINT, antigo)


def test_eh_fila_baixar():
    assert cli._eh_fila_baixar(_args()) is True
    assert (
        cli._eh_fila_baixar(argparse.Namespace(command="fila", action="listar"))
        is False
    )
    assert (
        cli._eh_fila_baixar(argparse.Namespace(command="dl", action="baixar")) is False
    )
    assert cli._eh_fila_baixar(argparse.Namespace(command="dl")) is False


def test_baixar_fontes_devolve_none_sem_o_token():
    qobuz = _QobuzFalso()
    assert asyncio.run(cli._baixar_fontes(qobuz, [ALBUM])) is None


def test_baixar_fontes_devolve_o_resultado_da_fila():
    fila.Fila().adicionar(FAIXA)
    qobuz = _QobuzFalso(falham=(FAIXA,))
    resultado = asyncio.run(cli._baixar_fontes(qobuz, [ALBUM, fila.TOKEN]))
    assert resultado is not None
    assert resultado.links == 2
    assert resultado.falharam == [FAIXA]


def test_fila_baixar_esvazia_a_fila_e_nao_sai_com_erro(_sem_assinatura_e_sigint):
    fila.Fila().adicionar(FAIXA)
    fila.Fila().adicionar(PLAYLIST)
    qobuz = _QobuzFalso()
    asyncio.run(cli._handle_commands(qobuz, _args()))
    assert qobuz.chamadas == [[FAIXA], [PLAYLIST]]
    assert fila.Fila().contar_pendentes() == 0


def test_fila_baixar_baixa_primeiro_os_links_dados(_sem_assinatura_e_sigint):
    fila.Fila().adicionar(FAIXA)
    qobuz = _QobuzFalso()
    asyncio.run(cli._handle_commands(qobuz, _args(ALBUM)))
    assert qobuz.chamadas == [[ALBUM], [FAIXA]]


def test_fila_baixar_sai_com_1_se_um_link_falhou(_sem_assinatura_e_sigint):
    fila.Fila().adicionar(FAIXA)
    qobuz = _QobuzFalso(falham=(FAIXA,))
    with ui.estado_temporario(quiet=True), pytest.raises(SystemExit) as saida:
        asyncio.run(cli._handle_commands(qobuz, _args()))
    assert saida.value.code == 1
    assert [i.link for i in fila.Fila().falhos()] == [FAIXA]  # fica para o `repetir`


def test_fila_baixar_sai_com_1_se_a_fila_esta_ocupada(_sem_assinatura_e_sigint):
    fila.Fila().adicionar(FAIXA)
    fila.Fila().marcar_ativo()  # outro download (Atalho ou a-Shell) já consome a fila
    qobuz = _QobuzFalso()
    with ui.estado_temporario(quiet=True), pytest.raises(SystemExit) as saida:
        asyncio.run(cli._handle_commands(qobuz, _args()))
    assert saida.value.code == 1
    assert qobuz.chamadas == []
    assert fila.Fila().contar_pendentes() == 1  # nada se perdeu


def test_dl_com_fila_continua_saindo_normalmente_se_ocupada(_sem_assinatura_e_sigint):
    """O `dl @fila` não mudou: mesmo ocupada, não vira erro (o Atalho depende disso)."""
    fila.Fila().marcar_ativo()
    args = argparse.Namespace(command="dl", SOURCE=[fila.TOKEN])
    with ui.estado_temporario(quiet=True):
        asyncio.run(cli._handle_commands(_QobuzFalso(), args))


def test_fila_baixar_com_a_fila_vazia_termina_sem_erro(_sem_assinatura_e_sigint):
    qobuz = _QobuzFalso()
    asyncio.run(cli._handle_commands(qobuz, _args()))
    assert qobuz.chamadas == []


# --- perfil -----------------------------------------------------------------
def test_a_fila_e_unica_para_todos_os_perfis(monkeypatch, tmp_path):
    """Fila única: perfil não cria pasta separada (mora no item)."""
    monkeypatch.delenv("QOBUZ_DL_FILA_DIR", raising=False)
    monkeypatch.delenv("TIDAL_DL_FILA_DIR", raising=False)
    monkeypatch.delenv("ULTRA_DL_FILA_DIR", raising=False)
    monkeypatch.setenv("ULTRA_DL_CONFIG_DIR", str(tmp_path / "ultra-dl"))
    monkeypatch.delenv("QOBUZ_DL_PROFILE", raising=False)
    padrao = fila.diretorio_padrao()
    monkeypatch.setenv("QOBUZ_DL_PROFILE", "casa")
    do_perfil = fila.diretorio_padrao()
    assert do_perfil == padrao
    assert do_perfil.endswith("fila") and "perfis" not in do_perfil


# --- paridade com o `dl @fila` ----------------------------------------------
def test_fila_baixar_indexa_a_biblioteca_e_dispara_hooks_como_o_dl():
    """A lista de comandos que baixam decide o índice da biblioteca (faixa já
    baixada nunca se repete) e os hooks (webhook, ntfy, --rescan)."""
    from qobuz_dl import hooks

    assert "fila" in hooks.COMANDOS_DE_DOWNLOAD
    assert "dl" in hooks.COMANDOS_DE_DOWNLOAD


def test_hooks_preparar_aceita_o_namespace_enxuto_do_fila():
    import configparser

    from qobuz_dl import hooks

    config = configparser.ConfigParser(interpolation=None)
    config.read_dict({"qobuz": {}})
    # Sem nada configurado: custo zero, e sem erro por faltar as flags de download.
    assert hooks.preparar(_args(), config, "qobuz", "x", ambiente={}) is None


def test_fila_baixar_aceita_as_opcoes_de_rede_e_chegam_nas_configuracoes():
    """`fila baixar --download-parts 4` não pode dar "unrecognized arguments"."""
    import configparser

    from qobuz_dl.settings import QobuzDLSettings

    args = _parse(
        "fila",
        "baixar",
        "--download-parts",
        "4",
        "--max-workers",
        "2",
        "--segment-workers",
        "3",
    )
    assert (args.action, args.items) == ("baixar", [])
    assert (args.download_parts, args.max_workers, args.segment_workers) == (4, 2, 3)

    config = configparser.ConfigParser()
    config["DEFAULT"] = {}
    settings = QobuzDLSettings.from_arguments_configparser(args, config)
    assert settings.download_parts == 4
    assert settings.max_workers == 2
    assert settings.segment_workers == 3


def test_fila_baixar_sem_opcoes_de_rede_continua_igual():
    args = _parse("fila", "baixar", "https://play.qobuz.com/album/abc")
    assert args.items == ["https://play.qobuz.com/album/abc"]
    assert args.download_parts is None
