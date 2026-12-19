"""Atalho `icloud:` em `directory`/`-d`: a pasta do iCloud do a-Shell sem o caminho inteiro."""

from pathlib import Path

import pytest
from qobuz_dl.paths import (
    DirectoryNotUsable,
    expandir,
    expandir_se_possivel,
    pasta_icloud,
    resolve_library_directory,
)
from qobuz_dl.retro_tags import resolve_library_dir

from qobuz_dl import paths

pytestmark = pytest.mark.unit

CLI = Path(__file__).resolve().parents[2] / "qobuz_dl" / "cli" / "__init__.py"


@pytest.fixture
def nuvem(tmp_path, monkeypatch):
    """Um 'iCloud do a-Shell' falso, apontado pela variável de ambiente."""
    pasta = tmp_path / "icloud-a-shell" / "Documents"
    pasta.mkdir(parents=True)
    monkeypatch.setenv(paths.ENV_ICLOUD, str(pasta))
    return pasta


@pytest.fixture
def sem_icloud(tmp_path, monkeypatch):
    monkeypatch.delenv(paths.ENV_ICLOUD, raising=False)
    monkeypatch.setattr(
        paths, "_candidatos_icloud", lambda: [str(tmp_path / "nao-existe")]
    )


@pytest.mark.parametrize(
    "texto",
    [
        "icloud:Qobuz Downloads",
        "iCloud:Qobuz Downloads",
        "icloud:/Qobuz Downloads",
        "~iCloud/Qobuz Downloads",
        "~icloud/Qobuz Downloads",
        "  icloud:Qobuz Downloads  ",
    ],
)
def test_atalho_vira_o_caminho_do_icloud(nuvem, texto):
    assert expandir(texto) == str(nuvem / "Qobuz Downloads")


def test_subpastas_e_so_o_atalho(nuvem):
    assert expandir("icloud:Musica/FLAC") == str(nuvem / "Musica" / "FLAC")
    assert expandir("icloud:") == str(nuvem)
    assert expandir("~iCloud") == str(nuvem)


def test_so_o_nome_inteiro_do_atalho_vale(nuvem):
    assert expandir("~icloudx/musica") == "~icloudx/musica"
    assert expandir("icloudmusica") == "icloudmusica"


def test_outros_caminhos_so_expandem_o_til(nuvem, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert expandir("~/Musicas") == str(tmp_path / "Musicas")
    assert expandir("/abs/pasta") == "/abs/pasta"
    assert expandir("FLAC") == "FLAC"


def test_variavel_vence_os_caminhos_usuais(nuvem, tmp_path, monkeypatch):
    outra = tmp_path / "outra"
    outra.mkdir()
    monkeypatch.setattr(paths, "_candidatos_icloud", lambda: [str(outra)])
    assert pasta_icloud() == str(nuvem)


def test_sem_variavel_usa_o_primeiro_caminho_que_existe(tmp_path, monkeypatch):
    monkeypatch.delenv(paths.ENV_ICLOUD, raising=False)
    existe = tmp_path / "container"
    existe.mkdir()
    monkeypatch.setattr(
        paths, "_candidatos_icloud", lambda: [str(tmp_path / "x"), str(existe)]
    )
    assert pasta_icloud() == str(existe)


def test_variavel_para_pasta_que_nao_existe_e_erro(tmp_path, monkeypatch):
    monkeypatch.setenv(paths.ENV_ICLOUD, str(tmp_path / "sumiu"))
    with pytest.raises(DirectoryNotUsable, match=paths.ENV_ICLOUD):
        pasta_icloud()


def test_sem_icloud_o_atalho_da_erro_claro(sem_icloud):
    with pytest.raises(DirectoryNotUsable, match="icloud"):
        expandir("icloud:Qobuz Downloads")


def test_se_possivel_devolve_o_texto_original(sem_icloud):
    assert expandir_se_possivel("icloud:Qobuz Downloads") == "icloud:Qobuz Downloads"


def test_resolve_library_directory_aceita_o_atalho(nuvem):
    assert resolve_library_directory("icloud:Qobuz Downloads") == str(
        nuvem / "Qobuz Downloads"
    )
    assert resolve_library_directory(None, "icloud:Musica") == str(nuvem / "Musica")


def test_tags_e_lyrics_aceitam_o_atalho_no_ios(nuvem, tmp_path, monkeypatch):
    monkeypatch.setattr(
        paths,
        "_MARCA_CONTAINER_IOS",
        "qobuz-test-sandbox/Containers/Data/Application",
    )
    home = tmp_path.joinpath(
        "qobuz-test-sandbox", "Containers", "Data", "Application", "UUID"
    )
    (home / "Documents").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("QOBUZ_DL_IOS_HOME", raising=False)
    assert resolve_library_dir("icloud:Qobuz Downloads") == str(
        nuvem / "Qobuz Downloads"
    )


def test_cli_usa_o_atalho_no_dl_e_na_config():
    codigo = CLI.read_text(encoding="utf-8")
    # corrigir_caminho_ios expande o atalho icloud: e, no iOS, corrige
    # ~/... para Documents (ver test_directory_ios.py).
    assert "directory_to_use = corrigir_caminho_ios(directory_to_use)" in codigo
    assert "expandir_se_possivel(cfg.default_folder)" in codigo
    assert "directory_to_use = os.path.expanduser(directory_to_use)" not in codigo
