"""Compatibilidade dos módulos agrupados por domínio."""

from importlib import import_module
from pathlib import Path


def test_apple_legacy_imports_alias_domain_modules():
    old_path = import_module("qobuz_dl.apple_cover")
    domain_path = import_module("qobuz_dl.apple.cover")

    assert old_path is domain_path
    assert old_path.get_apple_hq_cover is domain_path.get_apple_hq_cover


def test_library_legacy_imports_alias_domain_modules():
    old_path = import_module("qobuz_dl.library_cmd")
    domain_path = import_module("qobuz_dl.biblioteca.library_cmd")

    assert old_path is domain_path


def test_lyrics_legacy_import_aliases_domain_module():
    old_path = import_module("qobuz_dl.lyrics_engine")
    domain_path = import_module("qobuz_dl.letras.lyrics_engine")

    assert old_path is domain_path


def test_tags_legacy_import_aliases_domain_module():
    old_path = import_module("qobuz_dl.metadata")
    domain_path = import_module("qobuz_dl.tags.metadata")

    assert old_path is domain_path


def test_ui_legacy_import_aliases_domain_module():
    old_path = import_module("qobuz_dl.color")
    domain_path = import_module("qobuz_dl.ui.color")

    assert old_path is domain_path


def test_playlist_legacy_import_aliases_domain_module():
    old_path = import_module("qobuz_dl.playlist_import")
    domain_path = import_module("qobuz_dl.playlists.playlist_import")

    assert old_path is domain_path


def test_api_legacy_import_aliases_domain_module():
    old_path = import_module("qobuz_dl.qopy")
    domain_path = import_module("qobuz_dl.api.qopy")

    assert old_path is domain_path


def test_download_legacy_import_aliases_domain_module():
    old_path = import_module("qobuz_dl.downloader")
    domain_path = import_module("qobuz_dl.downloads.downloader")

    assert old_path is domain_path


def test_network_legacy_import_aliases_domain_module():
    old_path = import_module("qobuz_dl.http_download")
    domain_path = import_module("qobuz_dl.rede.http_download")

    assert old_path is domain_path


def test_auxiliary_legacy_import_aliases_domain_module():
    old_path = import_module("qobuz_dl.postprocess")
    domain_path = import_module("qobuz_dl.auxiliares.postprocess")

    assert old_path is domain_path


def test_configuration_legacy_import_aliases_domain_module():
    old_path = import_module("qobuz_dl.settings")
    domain_path = import_module("qobuz_dl.configuracao.settings")

    assert old_path is domain_path


def test_legacy_aliases_cover_application_and_core_modules():
    assert import_module("qobuz_dl.commands") is import_module(
        "qobuz_dl.cli.commands"
    )
    assert import_module("qobuz_dl.core") is import_module("qobuz_dl.nucleo.core")
    assert import_module("qobuz_dl.constants") is import_module(
        "qobuz_dl.configuracao.constants"
    )
    assert import_module("qobuz_dl.exceptions") is import_module(
        "qobuz_dl.nucleo.exceptions"
    )
    assert import_module("qobuz_dl.identidade") is import_module(
        "qobuz_dl.biblioteca.identidade"
    )


def test_only_bootstrap_files_remain_at_package_root():
    package = import_module("qobuz_dl")
    root = Path(package.__file__).parent

    assert {path.name for path in root.glob("*.py")} == {
        "__init__.py",
        "__main__.py",
    }
