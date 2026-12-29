"""Parser e atalhos dos comandos novos: config, duplicates, cleanup, sync-db, watch."""

import asyncio
import os

import pytest

from qobuz_dl import cli
from qobuz_dl.commands import qobuz_dl_args


def _parse(*argv):
    return qobuz_dl_args().parse_args(list(argv))


def _home_fora_do_ios(monkeypatch):
    """Isola o teste da regra do sandbox do iOS.

    No a-Shell o tmp_path do pytest já fica em .../Containers/Data/Application/...;
    com HOME = tmp_path o código remapeia a pasta para Documents. HOME fixo e fora
    desse padrão faz o teste valer igual no PC e no iOS.
    """
    monkeypatch.setenv("HOME", "/casa/teste-sem-sandbox")
    monkeypatch.delenv("QOBUZ_DL_IOS_HOME", raising=False)


@pytest.mark.parametrize(
    "argv,esperado",
    [
        (["-r"], True),
        (["--reset"], True),
        (["-v", "--reset"], True),
        (["config", "reset"], True),
        (["cfg", "reset"], True),
        (["--log-level", "debug", "config", "reset", "-y"], True),
        (["config"], False),
        (["config", "show"], False),
        (["config", "set", "reset", "1"], False),
        (["dl", "reset"], False),
        ([], False),
    ],
)
def test_pede_reset(argv, esperado):
    assert cli._pede_reset(argv) is esperado


def test_config_padrao_e_show():
    a = _parse("config")
    assert (a.command, a.action) == ("config", "show")


def test_config_set_leva_chave_valor_e_nova():
    a = _parse("config", "set", "default_quality", "6", "--nova")
    assert (a.action, a.key, a.value, a.nova) == ("set", "default_quality", "6", True)


def test_config_rejeita_acao_desconhecida():
    with pytest.raises(SystemExit):
        _parse("config", "apagar")


def test_config_aceita_apelido():
    assert _parse("cfg", "path").action == "path"


def test_duplicates_mover_e_desfazer_sao_exclusivos():
    with pytest.raises(SystemExit):
        _parse("duplicates", "--mover", "--desfazer")


def test_duplicates_historico_e_exclusivo_com_mover_e_desfazer():
    assert _parse("duplicates", "--historico").historico is True
    assert _parse("duplicates").historico is False
    for outra in ("--mover", "--desfazer"):
        with pytest.raises(SystemExit):
            _parse("duplicates", "--historico", outra)


def test_duplicates_opcoes():
    a = _parse("duplicates", "Musicas", "--mover")
    assert (a.DIR, a.mover, a.desfazer) == ("Musicas", True, False)
    assert _parse("dups", "--desfazer").desfazer is True


def test_cleanup_opcoes():
    a = _parse("cleanup", "--apagar", "--idade", "2.5")
    assert (a.apagar, a.idade, a.DIR) == (True, 2.5, None)
    assert _parse("clean").apagar is False


def test_novos_comandos_aceitam_flags_de_saida_globais():
    for cmd in ("config", "duplicates", "cleanup", "sync-db", "watch"):
        a = _parse(cmd, "-v", "--quiet")
        assert a.verbose is True and a.quiet is True


# --- _aplicar_atalhos --------------------------------------------------------


def test_atalho_config_reset_liga_a_flag_reset():
    a = _parse("config", "reset")
    assert a.reset is False
    cli._aplicar_atalhos(a)
    assert a.reset is True


def test_atalho_config_show_nao_liga_reset():
    a = _parse("config", "show")
    cli._aplicar_atalhos(a)
    assert a.reset is False


def test_atalho_sync_db_vira_a_flag_legada():
    a = _parse("sync-db")
    cli._aplicar_atalhos(a)
    assert a.sync_db == "DEFAULT"
    b = _parse("sync-db", "Musicas")
    cli._aplicar_atalhos(b)
    assert b.sync_db == "Musicas"


def test_atalho_watch_vira_a_flag_legada_e_alimenta_watch_target():
    a = _parse("watch", "Musicas")
    cli._aplicar_atalhos(a)
    assert a.watch == "Musicas"
    assert cli._watch_target(a) == "Musicas"
    b = _parse("watch")
    cli._aplicar_atalhos(b)
    assert cli._watch_target(b) == "DEFAULT"


def test_flags_legadas_continuam_funcionando():
    assert _parse("--sync-db", "X").sync_db == "X"
    assert _parse("--watch").watch == "DEFAULT"
    assert _parse("--find-duplicates").find_duplicates == "DEFAULT"
    assert _parse("-r").reset is True


def test_pasta_da_biblioteca_usa_o_argumento_ou_o_padrao(monkeypatch):
    _home_fora_do_ios(monkeypatch)
    assert cli._pasta_da_biblioteca("/a/b", "/x") == os.path.abspath("/a/b")
    assert cli._pasta_da_biblioteca(None, "/x") == os.path.abspath("/x")


def test_pasta_da_biblioteca_padrao_relativa_vira_absoluta(monkeypatch, tmp_path):
    _home_fora_do_ios(monkeypatch)
    monkeypatch.chdir(tmp_path)
    esperado = os.path.abspath("Qobuz Downloads")
    assert cli._pasta_da_biblioteca(None, "Qobuz Downloads") == esperado


def test_pasta_da_biblioteca_padrao_relativa_no_ios_igual_ao_tags(
    monkeypatch, tmp_path
):
    # a-Shell: HOME dentro do container do app e QOBUZ_DL_IOS_HOME ausente. O
    # `tags` manda a pasta padrão relativa para Documents; o `duplicates` e o
    # `cleanup` têm que achar a mesma pasta (antes olhavam a pasta atual).
    from qobuz_dl.retro_tags import resolve_library_dir

    home = tmp_path / "Containers" / "Data" / "Application" / "ABC"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("QOBUZ_DL_IOS_HOME", raising=False)
    monkeypatch.chdir(tmp_path)
    esperado = resolve_library_dir("Qobuz Downloads")
    assert esperado == os.path.join(str(home), "Documents", "Qobuz Downloads")
    assert cli._pasta_da_biblioteca(None, "Qobuz Downloads") == esperado


def test_pasta_da_biblioteca_caminho_digitado_nao_e_remapeado_no_ios(
    monkeypatch, tmp_path
):
    home = tmp_path / "Containers" / "Data" / "Application" / "ABC"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("QOBUZ_DL_IOS_HOME", raising=False)
    assert cli._pasta_da_biblioteca("/externa/Musica", "Qobuz Downloads") == (
        os.path.abspath("/externa/Musica")
    )


def test_pasta_da_biblioteca_avisa_so_quando_usa_a_pasta_padrao(monkeypatch, capsys):
    _home_fora_do_ios(monkeypatch)
    cli._pasta_da_biblioteca(None, "/x", avisar=True)
    esperado = os.path.abspath("/x")
    assert f"pasta padrão do config.ini ({esperado})" in capsys.readouterr().out
    cli._pasta_da_biblioteca("/y", "/x", avisar=True)
    assert capsys.readouterr().out == ""
    cli._pasta_da_biblioteca(None, "/x")
    assert capsys.readouterr().out == ""


def test_avisa_pasta_padrao_fica_quieto_em_json_e_historico():
    assert cli._avisa_pasta_padrao(_parse("duplicates")) is True
    assert cli._avisa_pasta_padrao(_parse("duplicates", "--json")) is False
    assert cli._avisa_pasta_padrao(_parse("duplicates", "--historico")) is False
    assert cli._avisa_pasta_padrao(_parse("cleanup")) is True


def test_confirmar_reset(monkeypatch):
    for resposta, esperado in [("s", True), ("SIM", True), ("n", False), ("", False)]:
        monkeypatch.setattr("builtins.input", lambda *_a, r=resposta: r)
        assert asyncio.run(cli._confirmar_reset()) is esperado


def test_confirmar_reset_sem_stdin_nega(monkeypatch):
    def _eof(*_a):
        raise EOFError

    monkeypatch.setattr("builtins.input", _eof)
    assert asyncio.run(cli._confirmar_reset()) is False


# --- assistente de primeira execução -------------------------------------------


@pytest.mark.parametrize(
    "argv,dispensa",
    [
        (["stats", "--json"], True),
        (["--json", "stats"], True),
        (["-v", "library", "missing"], True),
        (["doctor"], True),
        (["config", "get", "directory"], True),
        (["duplicates"], True),
        (["cleanup"], True),
        (["inspect", "faixa.flac"], True),
        (["auth", "--oauth"], True),
        (["--oauth", "auth"], True),
        (["auth", "--oauth-no-browser"], True),
        (["auth", "-l"], False),
        (["tags", "--help"], True),
        (["-h"], True),
        (["config", "reset"], False),
        (["-r"], False),
        (["dl", "https://play.qobuz.com/album/1"], False),
        (["interactive"], False),
        (["sync-db"], False),
        ([], False),
    ],
)
def test_dispensa_assistente(argv, dispensa):
    assert cli._dispensa_assistente(argv) is dispensa


async def test_initial_checks_nao_abre_assistente_em_comando_local(
    tmp_path, monkeypatch
):
    chamadas = []

    async def falso_assistente(_arquivo):
        chamadas.append(1)

    monkeypatch.setattr(cli, "CONFIG_PATH", str(tmp_path / "cfg"))
    monkeypatch.setattr(cli, "CONFIG_FILE", str(tmp_path / "cfg" / "config.ini"))
    monkeypatch.setattr(cli, "_reset_config", falso_assistente)
    monkeypatch.setattr("sys.argv", ["qobuz-dl", "stats", "--json"])
    await cli._initial_checks()
    assert chamadas == []

    monkeypatch.setattr("sys.argv", ["qobuz-dl", "dl", "url"])
    await cli._initial_checks()
    assert chamadas == [1]
