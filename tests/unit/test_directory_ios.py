"""``directory = ~/...`` no iOS/a-Shell não pode cair na raiz do container.

O $HOME do Python no a-Shell é a raiz do container do app
(``.../Containers/Data/Application/<UUID>``), um nível acima de Documents e
não gravável: o download morria com EPERM ao criar a pasta. A regra, a mesma
do tidal-dl-ultra: no iOS, ``~/...`` e absoluto dentro do container sem
``/Documents`` resolvem para dentro de ``~/Documents`` preservando as
subpastas; vazio/raiz são recusados com erro claro; pasta externa usável
(iCloud/Arquivos) fica onde está.
"""

import configparser
import os
import time
from types import SimpleNamespace

import pytest

from qobuz_dl import doctor, paths
from qobuz_dl.paths import (
    DirectoryNotUsable,
    caminho_externo_usavel,
    corrigir_caminho_ios,
    eh_absoluto_ou_com_raiz,
    ensure_directory_ready,
    resolve_library_directory,
    validar_directory,
)
from qobuz_dl.retro_tags import resolve_library_dir
from qobuz_dl.storage import check_free_space, ensure_free_space
from qobuz_dl.utils import create_and_return_dir

pytestmark = pytest.mark.unit

_MARCA_CONTAINER_TESTE = "qobuz-test-sandbox/Containers/Data/Application"


@pytest.fixture
def ios(tmp_path, monkeypatch):
    """HOME no formato do sandbox do a-Shell, com Documents criado."""
    monkeypatch.setattr(paths, "_MARCA_CONTAINER_IOS", _MARCA_CONTAINER_TESTE)
    home = tmp_path.joinpath(
        "qobuz-test-sandbox", "Containers", "Data", "Application", "UUID"
    )
    docs = home / "Documents"
    docs.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("QOBUZ_DL_IOS_HOME", raising=False)
    monkeypatch.chdir(tmp_path)
    return home, docs


def test_til_resolve_para_documents_preservando_subpastas(ios):
    _, docs = ios
    assert corrigir_caminho_ios("~/Musica/Qobuz") == str(docs / "Musica" / "Qobuz")
    assert corrigir_caminho_ios("~") == str(docs)
    assert corrigir_caminho_ios("~/Documents/Qobuz") == str(docs / "Qobuz")


def test_absoluto_dentro_do_container_resolve_para_documents(ios):
    home, docs = ios
    assert corrigir_caminho_ios(str(home / "Musica" / "Qobuz")) == str(
        docs / "Musica" / "Qobuz"
    )
    assert corrigir_caminho_ios(str(home)) == str(docs)
    assert corrigir_caminho_ios(str(docs / "Qobuz")) == str(docs / "Qobuz")


def test_absoluto_de_container_antigo_resolve_para_documents(ios, tmp_path):
    _, docs = ios
    antigo = tmp_path.joinpath(
        "qobuz-test-sandbox",
        "Containers",
        "Data",
        "Application",
        "UUID-ANTIGO",
        "Documents",
        "Musica",
        "Q",
    )
    assert corrigir_caminho_ios(str(antigo)) == str(docs / "Musica" / "Q")


def test_externa_e_relativo_nao_sao_mexidos(ios, tmp_path):
    externa = tmp_path / "Mobile Documents" / "iCloud~a-Shell" / "Documents" / "Q"
    assert corrigir_caminho_ios(str(externa)) == str(externa)
    assert corrigir_caminho_ios("Qobuz Downloads") == "Qobuz Downloads"


def test_fora_do_ios_so_expande(tmp_path, monkeypatch, home_nao_ios):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert corrigir_caminho_ios("~/Musica") == str(tmp_path / "Musica")


def test_resolve_library_directory_corrige_til_e_container(ios):
    home, docs = ios
    assert resolve_library_directory("~/Musica/Q") == str(docs / "Musica" / "Q")
    assert resolve_library_directory(None, str(home / "Musica/Q")) == str(
        docs / "Musica" / "Q"
    )


def test_resolve_library_dir_corrige_til_preservando_subpastas(ios):
    _, docs = ios
    assert resolve_library_dir("~/Musica/Q") == str(docs / "Musica" / "Q")


def test_caminho_com_raiz_sem_drive_nao_e_relativo(monkeypatch):
    # Windows/py3.13: ntpath.isabs("/Musica") é False (falta o drive),
    # mas o caminho nasce na raiz do drive atual, não na pasta atual.
    assert eh_absoluto_ou_com_raiz("/externa/Musica")
    assert not eh_absoluto_ou_com_raiz("Musica/Qobuz")
    assert not eh_absoluto_ou_com_raiz("")
    if os.name != "nt":
        # No POSIX/a-Shell, drive e barra invertida são nomes
        # relativos: config do Windows não pode pular Documents.
        assert not eh_absoluto_ou_com_raiz("C:/Musica")
        assert not eh_absoluto_ou_com_raiz("\\externa\\Musica")
    monkeypatch.setattr(os, "name", "nt")
    assert eh_absoluto_ou_com_raiz("\\externa\\Musica")


@pytest.mark.skipif(os.name == "nt", reason="no Windows C:/ é absoluto")
def test_config_windows_no_ios_resolve_para_documents(ios):
    _home, docs = ios
    assert resolve_library_directory("C:/Musica") == str(docs / "Musica")


def _isabs_windows_py313(monkeypatch):
    """Simula o ntpath.isabs do Python 3.13 em qualquer SO do CI."""
    real = os.path.isabs

    def falso(caminho):
        texto = os.fspath(caminho)
        if texto.startswith(("/", "\\")) and not texto.startswith(("//", "\\\\")):
            return False
        return real(caminho)

    monkeypatch.setattr(os.path, "isabs", falso)


def test_raiz_sem_drive_nao_remapeia_para_documents(ios, monkeypatch):
    # Regressão do CI Windows/py3.13: "/externa/Musica" digitado virava
    # Documents/Musica porque o isabs novo o chamava de relativo.
    home, _docs = ios
    _isabs_windows_py313(monkeypatch)
    assert resolve_library_directory(
        "/externa/Musica", home=str(home), windows=True
    ) == os.path.abspath("/externa/Musica")


def test_container_antigo_sem_drive_e_externa_com_isabs_py313(
    ios, tmp_path, monkeypatch
):
    _home, docs = ios
    _isabs_windows_py313(monkeypatch)
    antigo = (
        "/qobuz-test-sandbox/Containers/Data/Application/UUID-ANTIGO/Documents/Musica"
    )
    assert corrigir_caminho_ios(antigo) == str(docs / "Musica")
    externa = tmp_path / "externa"
    externa.mkdir()
    assert caminho_externo_usavel(str(externa))


def test_ensure_directory_ready_cria_dentro_de_documents(ios):
    home, docs = ios
    assert ensure_directory_ready("~/Nova") == docs / "Nova"
    assert (docs / "Nova").is_dir()
    assert not (home / "Nova").exists()


@pytest.mark.parametrize(
    "invalido",
    [
        "",
        "   ",
        "/",
        "\\",
        os.sep,
        "C:\\",
        "C:/",
        "\\\\srv\\share",
        "/.",
        "/..",
        "/var/..",
        "D:/.",
        "D:/x/..",
        "\\\\srv\\share\\.",
    ],
)
def test_vazio_e_raiz_sao_recusados(invalido):
    with pytest.raises(DirectoryNotUsable):
        validar_directory(invalido)
    with pytest.raises(DirectoryNotUsable):
        ensure_directory_ready(invalido)


def test_create_and_return_dir_corrige_e_recusa(ios):
    _, docs = ios
    assert create_and_return_dir("~/Criada") == str(docs / "Criada")
    with pytest.raises(DirectoryNotUsable):
        create_and_return_dir("")


def _config(directory):
    cfg = configparser.ConfigParser(interpolation=None)
    cfg["qobuz"] = {
        "email": "a@b.c",
        "directory": directory,
        "default_limit": "10",
        "quality": "27",
        "app_id": "1",
        "secrets": "s",
    }
    return cfg


def test_leitura_do_config_corrige_til(ios, monkeypatch):
    from qobuz_dl import cli

    _, docs = ios
    monkeypatch.setattr(cli, "IOS_HOME", None)
    cfg = cli._load_cli_config(_config("~/Musica/Q"), time.perf_counter())
    assert cfg.default_folder == str(docs / "Musica" / "Q")


@pytest.mark.skipif(os.name == "nt", reason="no Windows // é UNC")
def test_barra_dobrada_posix_nao_e_share():
    # macOS/Linux: "//Volumes/Musica" é a mesma pasta que
    # "/Volumes/Musica", não a raiz de um compartilhamento.
    assert validar_directory("//Volumes/Musica") == "//Volumes/Musica"
    assert validar_directory("//tmp/Musica") == "//tmp/Musica"


@pytest.mark.parametrize("invalido", ["", "/"])
def test_leitura_do_config_recusa_vazio_e_raiz(invalido):
    from qobuz_dl import cli

    with pytest.raises(DirectoryNotUsable):
        cli._load_cli_config(_config(invalido), time.perf_counter())


def test_doctor_conhece_a_pasta_real(ios):
    _, docs = ios
    (docs / "Qobuz").mkdir()
    checks = doctor.check_directory("~/Qobuz")
    assert checks[0].level == doctor.PASS
    assert checks[0].detail == str(docs / "Qobuz")
    assert doctor.check_directory("/")[0].level == doctor.FAIL


def test_doctor_fix_cria_dentro_de_documents(ios, tmp_path):
    home, docs = ios
    fixes = doctor.apply_fixes(
        config_file=str(tmp_path / "config.ini"), directory="~/Nova"
    )
    assert fixes and fixes[0].ok
    assert (docs / "Nova").is_dir()
    assert not (home / "Nova").exists()


def test_disk_usage_de_pasta_inexistente_sobe_ao_ancestral(tmp_path):
    check = check_free_space(str(tmp_path / "ainda" / "nao" / "existe"), 1)
    assert check.free_bytes > 0
    assert check.enough is True


def test_disk_usage_que_falha_nao_bloqueia(monkeypatch):
    def _explode(_path):
        raise OSError(1, "Operation not permitted")

    monkeypatch.setattr("qobuz_dl.storage.shutil.disk_usage", _explode)
    check = ensure_free_space("/qualquer/pasta", 123)
    assert check.enough is True


def test_disk_usage_real_continua_valendo(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "qobuz_dl.storage.shutil.disk_usage",
        lambda _path: SimpleNamespace(free=10),
    )
    assert check_free_space(str(tmp_path), 20).enough is False
