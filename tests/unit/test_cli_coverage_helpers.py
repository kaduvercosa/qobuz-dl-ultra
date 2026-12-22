import configparser
import json
import os

import pytest

from qobuz_dl import cli

pytestmark = pytest.mark.unit


def test_gravacao_segura_de_config_tem_permissao_restrita(tmp_path):
    config = configparser.ConfigParser()
    config["qobuz"] = {"quality": "27"}
    target = tmp_path / "nested" / "config.ini"

    cli._write_config_secure(config, target)

    saved = configparser.ConfigParser()
    assert saved.read(target)
    assert saved.get("qobuz", "quality") == "27"
    if os.name == "posix":
        assert os.name == "nt" or target.stat().st_mode & 0o777 == 0o600
    assert not list(target.parent.glob(".config.*"))


def test_gravacao_segura_limpa_temporario_se_replace_falhar(monkeypatch, tmp_path):
    config = configparser.ConfigParser()
    config["qobuz"] = {"quality": "27"}
    target = tmp_path / "config.ini"

    def fail_replace(*_args, **_kwargs):
        raise OSError("replace failed")

    monkeypatch.setattr(cli.os, "replace", fail_replace)

    with pytest.raises(OSError, match="replace failed"):
        cli._write_config_secure(config, target)

    assert not target.exists()
    assert not list(tmp_path.glob(".config.*"))


@pytest.mark.parametrize(
    ("contents", "expected"),
    [
        ("", None),
        ("startup log\nnot json\n", None),
        ('{"other": true}\n{"ok": true, "count": 2}\n', {"ok": True, "count": 2}),
        ('prefix: {"parsed": [1, 2]}\n', {"parsed": [1, 2]}),
        ('{"ok": true}\n{"parsed": null}\n', {"parsed": None}),
    ],
)
def test_extrai_json_do_checklist_depois_de_ignorar_logs(contents, expected):
    assert cli._extract_checklist_json(contents) == expected


@pytest.mark.parametrize(
    ("command", "sync", "followed", "expected"),
    [
        ("artists", True, False, True),
        ("artist-review", True, False, True),
        ("artists", True, True, False),
        ("artists", False, False, False),
        ("albums", True, False, False),
    ],
)
def test_identifica_sincronizacao_local_do_checklist(command, sync, followed, expected):
    from types import SimpleNamespace

    arguments = SimpleNamespace(
        command=command,
        sincronizar_checklist=sync,
        atualizar_seguidos=followed,
    )

    assert cli._is_local_checklist_sync(arguments) is expected


def test_proxy_do_ini_le_seccao_qobuz_e_default(monkeypatch, tmp_path):
    config_path = tmp_path / "config.ini"
    monkeypatch.setattr(cli, "CONFIG_FILE", str(config_path))

    config_path.write_text("[qobuz]\nproxy = http://localhost:8080\n", encoding="utf-8")
    assert cli._proxy_do_ini() == "http://localhost:8080"

    config_path.write_text(
        "[DEFAULT]\nproxy = http://localhost:9090\n", encoding="utf-8"
    )
    assert cli._proxy_do_ini() == "http://localhost:9090"

    config_path.write_text("not valid =", encoding="utf-8")
    assert cli._proxy_do_ini() is None


def _prepare_main(monkeypatch):
    from qobuz_dl import fdlimit

    monkeypatch.setattr(fdlimit, "raise_open_file_limit", lambda: None)
    monkeypatch.setattr(cli, "_armar_saida_do_atalho", lambda _code: None)


@pytest.mark.parametrize(
    "flag",
    ["--sincronizar-checklist", "--sincronizar-checklist=true"],
)
def test_main_json_emite_somente_payload_do_checklist(monkeypatch, capsys, flag):
    _prepare_main(monkeypatch)
    monkeypatch.setattr(cli.sys, "argv", ["qobuz-dl", "artists", flag])

    async def run():
        print("startup log")
        print('{"ok": true, "count": 3}')

    monkeypatch.setattr(cli, "async_main", run)

    cli.main()

    assert capsys.readouterr().out.strip() == '{"ok":true,"count":3}'


def test_main_json_sem_payload_emite_erro_e_status_nao_zero(monkeypatch, capsys):
    _prepare_main(monkeypatch)
    monkeypatch.setattr(
        cli.sys,
        "argv",
        ["qobuz-dl", "artists", "--sincronizar-checklist"],
    )

    async def run():
        print("startup log only")
        raise RuntimeError("checklist failed")

    monkeypatch.setattr(cli, "async_main", run)

    with pytest.raises(SystemExit) as exited:
        cli.main()

    assert exited.value.code == 1
    assert json.loads(capsys.readouterr().out) == {
        "ok": False,
        "error": "checklist failed",
    }


def test_main_normal_chama_async_e_armar_saida(monkeypatch):
    from qobuz_dl import fdlimit

    calls = []
    monkeypatch.setattr(fdlimit, "raise_open_file_limit", lambda: None)
    monkeypatch.setattr(cli.sys, "argv", ["qobuz-dl", "search", "artist"])
    monkeypatch.setattr(cli, "_armar_saida_do_atalho", calls.append)

    async def run():
        return None

    monkeypatch.setattr(cli, "async_main", run)
    cli.main()

    assert calls == [0]


def test_main_normal_armar_saida_antes_de_propagar_erro(monkeypatch):
    from qobuz_dl import fdlimit

    calls = []
    monkeypatch.setattr(fdlimit, "raise_open_file_limit", lambda: None)
    monkeypatch.setattr(cli.sys, "argv", ["qobuz-dl", "search"])
    monkeypatch.setattr(cli, "_armar_saida_do_atalho", calls.append)

    async def run():
        raise RuntimeError("unexpected")

    monkeypatch.setattr(cli, "async_main", run)

    with pytest.raises(RuntimeError, match="unexpected"):
        cli.main()

    assert calls == [1]
