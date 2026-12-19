"""O fallback de download só ocorre após falha real do destino preferido."""

import os

import pytest

from qobuz_dl.configuracao import paths
from qobuz_dl.configuracao.paths import (
    DirectoryNotUsable,
    ensure_download_directory_ready,
)

pytestmark = pytest.mark.unit


def test_destino_ausente_criavel_e_usado_sem_fallback(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    alvo = tmp_path / "Musicas" / "Qobuz"

    efetivo, causa = ensure_download_directory_ready(str(alvo))

    assert efetivo == alvo
    assert efetivo.is_dir()
    assert causa is None
    assert not (tmp_path / "Qobuz Downloads").exists()


def test_destino_inutilizavel_cai_no_default_e_informa_causa(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    bloqueio = tmp_path / "arquivo"
    bloqueio.write_text("não é diretório", encoding="utf-8")
    pedido = bloqueio / "destino"

    efetivo, causa = ensure_download_directory_ready(str(pedido))

    assert efetivo == tmp_path / "Qobuz Downloads"
    assert efetivo.is_dir()
    assert causa is not None
    assert "não foi possível criar" in causa
    assert not pedido.exists()


def test_icloud_indisponivel_cai_no_default_sem_criar_destino_literal(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv(paths.ENV_ICLOUD, raising=False)
    monkeypatch.setattr(
        paths, "_candidatos_icloud", lambda: [str(tmp_path / "iCloud-ausente")]
    )

    efetivo, causa = ensure_download_directory_ready("icloud:Qobuz Downloads")

    assert efetivo == tmp_path / "Qobuz Downloads"
    assert efetivo.is_dir()
    assert causa is not None
    assert "icloud:" in causa
    assert not (tmp_path / "icloud:Qobuz Downloads").exists()


def test_default_ios_e_documents_e_nao_o_config_inacessivel(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "_MARCA_CONTAINER_IOS", "Containers/Data/Application")
    home = tmp_path / "Containers" / "Data" / "Application" / "UUID"
    home.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("QOBUZ_DL_IOS_HOME", raising=False)
    monkeypatch.chdir(tmp_path)
    bloqueio = tmp_path / "arquivo"
    bloqueio.write_text("não é diretório", encoding="utf-8")

    efetivo, causa = ensure_download_directory_ready(str(bloqueio / "iCloud"))

    assert efetivo == home / "Documents" / "Qobuz Downloads"
    assert efetivo.is_dir()
    assert causa is not None
    assert not (home / "Documents" / "iCloud").exists()


def test_falha_do_default_informa_ambas_as_causas(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    primario_bloqueado = tmp_path / "bloqueio-primario"
    fallback_bloqueado = tmp_path / "bloqueio-fallback"
    primario_bloqueado.write_text("arquivo", encoding="utf-8")
    fallback_bloqueado.write_text("arquivo", encoding="utf-8")

    with pytest.raises(DirectoryNotUsable) as erro:
        ensure_download_directory_ready(
            str(primario_bloqueado / "alvo"),
            fallback_directory=str(fallback_bloqueado / "alvo"),
        )

    mensagem = str(erro.value)
    assert str(primario_bloqueado) in mensagem
    assert str(fallback_bloqueado) in mensagem
    assert "também não pode ser usado" in mensagem
    assert not os.path.isdir(primario_bloqueado / "alvo")
    assert not os.path.isdir(fallback_bloqueado / "alvo")


def test_preflight_cli_usa_caminho_efetivo_retorno_pelo_core(tmp_path, monkeypatch):
    """A fronteira consumida pela CLI mantém o caminho efetivo validado pelo core."""
    destinos = pytest.importorskip("ultra_core.auxiliares.destinos")
    DownloadDirectory = destinos.DownloadDirectory

    from qobuz_dl import cli

    pedido = tmp_path / "pedido"
    efetivo_core = tmp_path / "destino-validado-pelo-core"
    efetivo_core.mkdir()
    chamadas = []

    def prepare(preferred, fallback, *, preferred_error=None):
        chamadas.append((preferred, fallback, preferred_error))
        return DownloadDirectory(path=str(efetivo_core))

    monkeypatch.setattr(paths, "_core_prepare_download_directory", prepare)

    efetivo, causa = cli.ensure_download_directory_ready(str(pedido))

    assert efetivo == efetivo_core
    assert causa is None
    assert chamadas and chamadas[0][0] == str(pedido)
    assert not pedido.exists()
