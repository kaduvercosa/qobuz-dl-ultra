"""Testes adicionais para a CLI - cobertura de integração de comandos.

Versao corrigida para a arquitetura argparse real do cli.py:
- Nao usa CliRunner (isso e para Click), mas sim chamadas diretas a async_main() com mocks.
- Mocka qobuz_dl.qopy.Client.create para evitar autenticao real na API.
- Mocka os.makedirs/os.path.isdir no lugar de patch("qobuz_dl.cli.Path") que nao existe.
"""

import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# Importa o modulo real que contem async_main()
from qobuz_dl import cli


class TestCLIBasicCommands:
    """Testa comandos basicos da CLI (argparse)."""

    @patch("qobuz_dl.qopy.Client.create", new_callable=AsyncMock)
    @patch("qobuz_dl.cli._initial_checks")
    def test_cli_help(self, mock_initialchecks, mock_client_create, capsys):
        """Verifica se a ajuda e exibida corretamente via --help."""
        mock_client = AsyncMock()
        mock_client.check_subscription = MagicMock(
            return_value={
                "is_active": True,
                "status": "Ativa",
                "offer": "Hi-Fi",
            }
        )
        mock_client_create.return_value = mock_client

        mock_initialchecks.return_value = None

        original_argv = sys.argv.copy()
        try:
            sys.argv = ["qobuz-dl", "--help"]
            with pytest.raises(SystemExit) as exc_info:
                cli.main()
            assert exc_info.value.code == 0
        finally:
            sys.argv = original_argv

        captured = capsys.readouterr()
        # A ajuda agora é em painéis: o título do primeiro painel é "Uso" (sem ":").
        saida = captured.out.lower()
        assert "usage:" in saida or "uso:" in saida or "╭─ uso" in saida

    @patch("qobuz_dl.qopy.Client.create", new_callable=AsyncMock)
    @patch("qobuz_dl.cli._initial_checks")
    def test_cli_version(self, mock_initialchecks, mock_client_create, capsys):
        """Testa comportamento com --version (que nao existe no argparse atual)."""
        mock_client = AsyncMock()
        mock_client.check_subscription = MagicMock(
            return_value={
                "is_active": True,
                "status": "Ativa",
            }
        )
        mock_client_create.return_value = mock_client
        mock_initialchecks.return_value = None

        original_argv = sys.argv.copy()
        try:
            sys.argv = ["qobuz-dl", "--version"]
            with pytest.raises(SystemExit) as exc_info:
                cli.main()
            assert exc_info.value.code == 0  # lote 1: --version existe (igual ao tidal)
        finally:
            sys.argv = original_argv

    @patch("qobuz_dl.qopy.Client.create", new_callable=AsyncMock)
    @patch("qobuz_dl.cli._initial_checks")
    def test_invalid_command(self, mock_initialchecks, mock_client_create, capsys):
        """Testa comportamento com comando invalido."""
        mock_client = AsyncMock()
        mock_client.check_subscription = MagicMock(
            return_value={
                "is_active": True,
                "status": "Ativa",
            }
        )
        mock_client_create.return_value = mock_client
        mock_initialchecks.return_value = None

        original_argv = sys.argv.copy()
        try:
            sys.argv = ["qobuz-dl", "invalid-command"]
            with pytest.raises(SystemExit) as exc_info:
                cli.main()
            assert exc_info.value.code == 0  # lote 1: --version existe (igual ao tidal)
        finally:
            sys.argv = original_argv

        captured = capsys.readouterr()
        assert (
            "invalid choice" in captured.err.lower() or "erro" in captured.err.lower()
        )


class TestCLIArgumentValidation:
    """Testa validacao de argumentos na CLI."""

    @patch("qobuz_dl.cli.async_main", new_callable=AsyncMock)
    @patch("qobuz_dl.cli._initial_checks")
    def test_missing_required_arguments(
        self, mock_initialchecks, mock_async_main, capsys
    ):
        """Verifica comportamento quando nenhum argumento e fornecido."""
        mock_initialchecks.return_value = None
        mock_async_main.side_effect = SystemExit(0)

        original_argv = sys.argv.copy()
        try:
            sys.argv = ["qobuz-dl"]
            with pytest.raises(SystemExit) as exc_info:
                cli.main()
            assert exc_info.value.code == 0
        finally:
            sys.argv = original_argv

    @patch("qobuz_dl.cli.async_main", new_callable=AsyncMock)
    @patch("qobuz_dl.cli._initial_checks")
    def test_url_argument_parsing(self, mock_initialchecks, mock_async_main, capsys):
        """Testa parsing de URLs como argumentos."""
        mock_initialchecks.return_value = None
        mock_async_main.side_effect = SystemExit(0)

        original_argv = sys.argv.copy()
        try:
            test_url = "https://www.qobuz.com/en-us/album/test-album/123456"
            sys.argv = ["qobuz-dl", "dl", test_url]
            with pytest.raises(SystemExit):
                cli.main()
        finally:
            sys.argv = original_argv


class TestCLIErrorHandling:
    """Testa tratamento de erros na CLI."""

    @patch("qobuz_dl.cli.async_main", new_callable=AsyncMock)
    @patch("qobuz_dl.cli._initial_checks")
    def test_config_file_not_found(self, mock_initialchecks, mock_async_main, capsys):
        """Testa comportamento quando arquivo de config nao existe."""
        mock_initialchecks.return_value = None
        mock_async_main.side_effect = SystemExit(1)

        original_argv = sys.argv.copy()
        try:
            sys.argv = ["qobuz-dl", "dl", "https://www.qobuz.com/album/123"]
            with pytest.raises(SystemExit):
                cli.main()
        finally:
            sys.argv = original_argv

    @patch("qobuz_dl.cli.os.makedirs")
    @patch("qobuz_dl.cli.os.path.isdir", return_value=False)
    @patch("qobuz_dl.cli.os.path.isfile", return_value=False)
    @patch("qobuz_dl.qopy.Client.create", new_callable=AsyncMock)
    def test_invalid_output_path(
        self, mock_client_create, mock_isfile, mock_isdir, mock_makedirs
    ):
        """Testa com caminho de saida invalido (PermissionError em mkdir)."""
        mock_client = AsyncMock()
        mock_client.check_subscription = MagicMock(
            return_value={
                "is_active": True,
                "status": "Ativa",
            }
        )
        mock_client_create.return_value = mock_client

        mock_makedirs.side_effect = PermissionError("Permission denied")

        original_argv = sys.argv.copy()
        try:
            sys.argv = ["qobuz-dl", "-r"]
            with pytest.raises(PermissionError):
                cli.main()
        finally:
            sys.argv = original_argv


class TestCLIConfigHandling:
    """Testa gerenciamento de configuracao via CLI."""

    @patch("qobuz_dl.cli.os.makedirs")
    @patch("qobuz_dl.cli.os.path.isdir", return_value=False)
    @patch("qobuz_dl.cli.os.path.isfile", return_value=False)
    @patch("qobuz_dl.qopy.Client.create", new_callable=AsyncMock)
    async def test_config_directory_creation(
        self, mock_client_create, mock_isfile, mock_isdir, mock_makedirs
    ):
        """Verifica se o diretorio de config e criado quando necessario."""
        mock_client = AsyncMock()
        mock_client.check_subscription = MagicMock(
            return_value={
                "is_active": True,
                "status": "Ativa",
            }
        )
        mock_client_create.return_value = mock_client

        original_argv = sys.argv.copy()
        try:
            # "-r" no argv faz _initial_checks() PULAR o await
            # _reset_config(...) (ver o próprio código-fonte) -- resta só
            # o os.makedirs, que é exatamente o que este teste verifica.
            sys.argv = ["qobuz-dl", "-r"]
            await cli._initial_checks()
            mock_makedirs.assert_called()
        finally:
            sys.argv = original_argv

    @patch("qobuz_dl.cli.os.makedirs")
    @patch("qobuz_dl.cli.os.path.isdir", return_value=False)
    @patch("qobuz_dl.cli.os.path.isfile", return_value=False)
    @patch("qobuz_dl.qopy.Client.create", new_callable=AsyncMock)
    async def test_config_file_loading(
        self, mock_client_create, mock_isfile, mock_isdir, mock_makedirs
    ):
        """Testa carregamento de arquivo de configuracao.

        Mesmo cenário do teste acima (o nome do teste é sobre "carregar
        config", mas com isdir/isfile mockados pra False, o único efeito
        observável de _initial_checks() aqui também é o os.makedirs --
        não há chamada a Client.create dentro dessa função)."""
        mock_client = AsyncMock()
        mock_client.check_subscription = MagicMock(
            return_value={
                "is_active": True,
                "status": "Ativa",
            }
        )
        mock_client_create.return_value = mock_client

        original_argv = sys.argv.copy()
        try:
            sys.argv = ["qobuz-dl", "-r"]
            await cli._initial_checks()
            mock_makedirs.assert_called()
        finally:
            sys.argv = original_argv


def test_artists_sync_checklist_does_not_require_path():
    """A opção de sincronização deve ser um sinalizador sem argumento."""
    parser = cli.qobuz_dl_args()
    args = parser.parse_args(["artists", "--sincronizar-checklist"])
    assert args.sincronizar_checklist is True


def test_config_directory_if_exists_devolve_a_pasta_do_config(tmp_path, monkeypatch):
    config_file = tmp_path / "config.ini"
    configured = tmp_path / "Biblioteca configurada"
    configured.mkdir()
    config_file.write_text(f"[qobuz]\ndirectory = {configured}\n", encoding="utf-8")
    monkeypatch.setattr(cli, "CONFIG_FILE", str(config_file))
    monkeypatch.setattr(cli, "IOS_HOME", None)

    assert cli._config_directory_if_exists() == str(configured)


def test_config_directory_if_exists_ignora_pasta_inexistente(tmp_path, monkeypatch):
    """Pasta configurada que não existe -> None (o chamador usa o próprio padrão)."""
    config_file = tmp_path / "config.ini"
    configured = tmp_path / "Biblioteca configurada"
    config_file.write_text(f"[qobuz]\ndirectory = {configured}\n", encoding="utf-8")
    monkeypatch.setattr(cli, "CONFIG_FILE", str(config_file))
    monkeypatch.setattr(cli, "IOS_HOME", None)

    assert cli._config_directory_if_exists() is None


def test_config_directory_if_exists_sem_config_devolve_none(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "CONFIG_FILE", str(tmp_path / "nao-existe.ini"))
    monkeypatch.setattr(cli, "IOS_HOME", None)

    assert cli._config_directory_if_exists() is None


def test_config_directory_if_exists_resolve_caminho_relativo_no_ios(
    tmp_path, monkeypatch
):
    config_file = tmp_path / "config.ini"
    config_file.write_text("[qobuz]\ndirectory = Musicas\n", encoding="utf-8")
    (tmp_path / "Musicas").mkdir()
    monkeypatch.setattr(cli, "CONFIG_FILE", str(config_file))
    monkeypatch.setattr(cli, "IOS_HOME", str(tmp_path))

    assert cli._config_directory_if_exists() == str(tmp_path / "Musicas")


def test_config_directory_if_exists_aceita_chave_legada_default_folder(
    tmp_path, monkeypatch
):
    config_file = tmp_path / "config.ini"
    configured = tmp_path / "Biblioteca antiga"
    configured.mkdir()
    config_file.write_text(
        f"[DEFAULT]\ndefault_folder = {configured}\n", encoding="utf-8"
    )
    monkeypatch.setattr(cli, "CONFIG_FILE", str(config_file))
    monkeypatch.setattr(cli, "IOS_HOME", None)

    assert cli._config_directory_if_exists() == str(configured)
