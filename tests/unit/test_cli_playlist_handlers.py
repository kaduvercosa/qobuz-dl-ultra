from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from qobuz_dl import cli, tidal_source

pytestmark = pytest.mark.unit


@pytest.fixture
def isolate_async_main(monkeypatch, tmp_path):
    config_file = tmp_path / "config.ini"
    config_file.write_text("", encoding="utf-8")
    monkeypatch.setattr(cli, "CONFIG_FILE", str(config_file))
    monkeypatch.setattr(cli, "_initial_checks", AsyncMock())
    monkeypatch.setattr(cli, "_partida_antecipada", lambda: None)
    monkeypatch.setattr(cli, "check_for_updates", lambda: None)
    monkeypatch.setattr(cli, "_startup_timing", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(cli.ui, "configure", lambda **_kwargs: None)
    monkeypatch.setattr(cli.ui, "install_logging", lambda **_kwargs: None)
    monkeypatch.setattr(cli.rede, "configurar", lambda **_kwargs: None)
    return config_file


@pytest.mark.asyncio
async def test_export_playlist_handler_reporta_sucesso(monkeypatch, capsys):
    monkeypatch.setattr(cli.signal, "signal", lambda *_args: None)
    monkeypatch.setattr(cli, "_remove_leftovers", lambda *_args: None)
    monkeypatch.setattr(
        "qobuz_dl.playlist_manifest.export_qobuz_playlist",
        AsyncMock(return_value={"name": "Mix", "tracks": [{}, {}]}),
    )
    qobuz = SimpleNamespace(client=object(), directory="/downloads")
    args = SimpleNamespace(
        command="export-playlist",
        URL="https://play.qobuz.com/playlist/1",
        output="mix.json",
        force=True,
    )

    await cli._handle_commands(qobuz, args)

    assert "Manifesto salvo: 2 faixas de 'Mix'." in capsys.readouterr().out


@pytest.mark.asyncio
async def test_import_playlist_handler_encaminha_dry_run(monkeypatch):
    monkeypatch.setattr(cli.signal, "signal", lambda *_args: None)
    monkeypatch.setattr(cli, "_remove_leftovers", lambda *_args: None)
    monkeypatch.setattr(cli, "_garantir_assinatura_ativa", AsyncMock(return_value=True))
    importar = AsyncMock()
    qobuz = SimpleNamespace(
        directory="/downloads", import_playlist_from_url_or_file=importar
    )
    args = SimpleNamespace(
        command="import-playlist",
        SOURCE="lista.csv",
        name=None,
        auto=False,
        dry_run=True,
    )

    await cli._handle_commands(qobuz, args)

    importar.assert_awaited_once_with(
        source="lista.csv",
        name="",
        auto=False,
        dry_run=True,
        source_credentials_file=cli.CONFIG_FILE,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [ValueError("link inválido"), OSError("disco cheio")])
async def test_export_playlist_handler_mostra_erro_e_falha(monkeypatch, error, capsys):
    monkeypatch.setattr(cli.signal, "signal", lambda *_args: None)
    monkeypatch.setattr(cli, "_remove_leftovers", lambda *_args: None)
    monkeypatch.setattr(
        "qobuz_dl.playlist_manifest.export_qobuz_playlist",
        AsyncMock(side_effect=error),
    )
    qobuz = SimpleNamespace(client=object(), directory="/downloads")
    args = SimpleNamespace(
        command="export-playlist",
        URL="https://play.qobuz.com/playlist/1",
        output="mix.json",
        force=False,
    )

    with pytest.raises(SystemExit) as exc:
        await cli._handle_commands(qobuz, args)

    assert exc.value.code == 1
    assert str(error) in capsys.readouterr().out


@pytest.mark.asyncio
async def test_tidal_login_handler_sucesso_com_config_corrompido(
    monkeypatch, isolate_async_main
):
    captured = {}

    async def login_and_store(**kwargs):
        captured.update(kwargs)
        return "BR"

    monkeypatch.setattr(tidal_source, "login_and_store", login_and_store)
    monkeypatch.setattr(
        cli,
        "_load_cli_config",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(KeyError("config")),
    )
    monkeypatch.setattr(
        "sys.argv",
        [
            "qobuz-dl",
            "tidal-login",
            "--client-id",
            "public-client",
            "--redirect-uri",
            "http://localhost/callback",
            "--no-browser",
        ],
    )

    with pytest.raises(SystemExit) as exc:
        await cli.async_main()

    assert exc.value.code == 0
    assert captured["config_file"] == str(isolate_async_main)
    assert captured["client_id"] == "public-client"
    assert captured["no_browser"] is True


@pytest.mark.asyncio
async def test_tidal_login_handler_exibe_erro_de_autorizacao(
    monkeypatch, isolate_async_main, capsys
):
    async def login_and_store(**_kwargs):
        raise ValueError("Client ID inválido")

    monkeypatch.setattr(tidal_source, "login_and_store", login_and_store)
    monkeypatch.setattr(
        cli,
        "_load_cli_config",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(KeyError("config")),
    )
    monkeypatch.setattr("sys.argv", ["qobuz-dl", "tidal-login"])

    with pytest.raises(SystemExit) as exc:
        await cli.async_main()

    assert exc.value.code == 1
    assert "Client ID inválido" in capsys.readouterr().out


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("found", "message"),
    [
        (True, "Credenciais TIDAL de leitura removidas"),
        (False, "Nenhuma credencial TIDAL de leitura encontrada"),
    ],
)
async def test_tidal_logout_handler_reporta_se_havia_credenciais(
    monkeypatch, isolate_async_main, found, message, capsys
):
    monkeypatch.setattr(tidal_source, "logout", lambda _path: found)
    monkeypatch.setattr(
        cli,
        "_load_cli_config",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(KeyError("config")),
    )
    monkeypatch.setattr("sys.argv", ["qobuz-dl", "tidal-logout"])

    with pytest.raises(SystemExit) as exc:
        await cli.async_main()

    assert exc.value.code == 0
    assert message in capsys.readouterr().out
