"""Cross-platform (adoção do ultra-core PR #34 com ponte de compatibilidade)."""

from __future__ import annotations

import json
import os
import unicodedata
from types import SimpleNamespace

import pytest

from qobuz_dl.auxiliares import plataforma as plat
from qobuz_dl.auxiliares.completion import gerar
from qobuz_dl.auxiliares.doctor import check_plataforma, run_checks


def test_detectar_dispositivo_simulado():
    assert (
        plat.detectar_dispositivo({"TERMUX_VERSION": "1"}, "linux", "/home/u")
        == "termux"
    )
    assert plat.detectar_dispositivo({}, "win32", "C:/Users/u") == "windows"
    assert plat.detectar_dispositivo({}, "darwin", "/Users/u") == "macos"
    assert plat.detectar_dispositivo({}, "linux", "/home/u") == "linux"
    assert (
        plat.detectar_dispositivo(
            {}, "darwin", "/var/mobile/Containers/Data/Application/X"
        )
        == "ios"
    )


def test_termux_destino_compartilhado(tmp_path):
    (tmp_path / "storage").mkdir()
    destino = plat.pasta_downloads_padrao(
        env={"TERMUX_VERSION": "1"}, sistema="linux", casa=str(tmp_path)
    )
    assert destino == str(tmp_path / "storage" / "shared" / "Download")
    sem_storage = plat.pasta_downloads_padrao(
        env={"TERMUX_VERSION": "1"}, sistema="linux", casa=str(tmp_path / "outra")
    )
    assert sem_storage.endswith("Downloads")


def test_orcamento_caminho_windows_e_bytes():
    caminho = plat.ajustar_caminho_total(
        r"C:\Users\Eduardo\Music",
        "A" * 120 + "/" + "B" * 120 + ".flac",
        sistema="win32",
    )
    assert len(caminho) <= 260
    assert caminho.endswith(".flac")
    # Componente em bytes: 200 caracteres fullwidth estouram 255 bytes.
    nome = plat.truncar_componente_bytes("音" * 200 + ".flac")
    assert len(nome.encode("utf-8")) <= 255
    with pytest.raises(ValueError):
        plat.ajustar_caminho_total("C:\\" + "x" * 300, "a.flac", sistema="win32")


def test_colisao_case_e_nfc_nfd():
    nfd = unicodedata.normalize("NFD", "Álbum.flac")
    assert plat.chave_colisao(nfd) == plat.chave_colisao("álbum.FLAC")
    assert plat.resolver_colisao("Álbum.flac", ["álbum.FLAC"]) == "Álbum (2).flac"
    assert plat.resolver_colisao("Novo.flac", ["Outro.flac"]) == "Novo.flac"


def test_completion_powershell():
    texto = gerar("powershell")
    assert "Register-ArgumentCompleter" in texto
    assert "-Native" in texto
    assert "'dl'" in texto
    assert gerar("pwsh") == texto


def test_backup_sem_segredos(tmp_path):
    config = tmp_path / "config.ini"
    config.write_text(
        "[qobuz]\nemail = a@b.c\nuser_auth_token = segredo\nquality = 27\n",
        encoding="utf-8",
    )
    destino = plat.backup_config_sem_segredos(str(config))
    # Contrato daqui, mesmo com o núcleo 0.9.3 presente: nome ao lado
    # do config (o backup do núcleo usa config-backup-<carimbo>.ini).
    assert destino.endswith("config.ini.backup.ini")
    texto = open(destino, encoding="utf-8").read()
    assert "segredo" not in texto
    assert "<redacted>" in texto
    assert "quality = 27" in texto
    # Segundo backup não sobrescreve o primeiro.
    destino2 = plat.backup_config_sem_segredos(str(config))
    assert destino2 != destino
    assert os.path.isfile(destino)


def test_notificacao_so_opt_in():
    chamadas = []
    runner = lambda *a, **k: chamadas.append(a) or SimpleNamespace(returncode=0)
    assert not plat.notificar("t", "m", habilitado=False, runner=runner)
    assert not chamadas
    assert plat.notificar("t", "m", habilitado=True, dispositivo="linux", runner=runner)
    assert chamadas


def test_abrir_pasta_comandos(tmp_path):
    assert (
        plat.comando_abrir_pasta(str(tmp_path), dispositivo="windows")[0] == "explorer"
    )
    assert plat.comando_abrir_pasta(str(tmp_path), dispositivo="macos")[0] == "open"
    assert plat.comando_abrir_pasta(str(tmp_path), dispositivo="linux")[0] == "xdg-open"
    assert plat.comando_abrir_pasta(str(tmp_path), dispositivo="ios") is None
    assert not plat.abrir_pasta(str(tmp_path / "nao-existe"))


def test_doctor_plataforma_e_json(tmp_path):
    nomes = {c.name for c in check_plataforma()}
    assert {"Dispositivo", "Destino padrão", "Terminal", "ultra-core"} <= nomes
    resultados = run_checks(
        config_file=str(tmp_path / "config.ini"),
        downloads_db=str(tmp_path / "db"),
        library_db=str(tmp_path / "lib"),
        directory=str(tmp_path),
    )
    json.dumps([c.__dict__ for c in resultados])  # serializável p/ --json


def test_exemplos_hooks_sem_interpolacao():
    texto = plat.exemplos_hooks()
    for shell in ("PowerShell", "CMD", "bash", "Termux"):
        assert shell in texto
    assert "QOBUZ_DL_PASTA" in texto or "ULTRA_CAMINHO" in texto


def test_preparar_terminal_utf8():
    class Fluxo:
        def __init__(self):
            self.kwargs = None

        def reconfigure(self, **kwargs):
            self.kwargs = kwargs

    fluxo = Fluxo()
    estado = plat.preparar_terminal(sistema="linux", fluxos=[fluxo])
    assert fluxo.kwargs == {"encoding": "utf-8", "errors": "replace"}
    assert estado["utf8"]


def test_config_backup_e_library_export(tmp_path, monkeypatch):
    from qobuz_dl.configuracao.config_cmd import cmd_config

    config = tmp_path / "config.ini"
    config.write_text("[qobuz]\npassword = segredo\n", encoding="utf-8")
    args = SimpleNamespace(action="backup", key=None, json=False)
    assert cmd_config(args, config_file=str(config), db_path="") == 0
    backups = list(tmp_path.glob("config.ini.backup*.ini"))
    assert backups and "segredo" not in backups[0].read_text(encoding="utf-8")


def test_ajustar_caminho_multibyte_nao_trava():
    # Caso do devin-ai: base longa + componente multibyte com ponto.
    # Com o núcleo 0.9.3 presente isto travava a suíte inteira: o
    # ajustar_caminho_total do núcleo não encolhe o componente e o
    # laço nunca termina; a ponte usa a reserva local aqui.
    base = "C:\\" + "x" * 246
    caminho = plat.ajustar_caminho_total(
        base, "夜に駆ける.完全生産限定盤", sistema="win32"
    )
    assert len(caminho) <= 260


def test_formato_sem_subpasta_preserva_raiz(tmp_path):
    from qobuz_dl.downloads.download_utils import process_folder_format_with_subdirs

    destino = process_folder_format_with_subdirs(".", {}, str(tmp_path))
    assert destino.rstrip(os.sep) == str(tmp_path)
    assert destino.endswith(os.sep)


def test_ajustar_nome_faixa_windows_preserva_extensao_e_id():
    pasta = "C:\\" + "x" * 213
    a = plat.ajustar_nome_faixa(
        pasta,
        "Concerto for Piano and Orchestra - First Movement (Live).flac",
        track_id="111",
        sistema="win32",
    )
    b = plat.ajustar_nome_faixa(
        pasta,
        "Concerto for Piano and Orchestra - Third Movement (Live).flac",
        track_id="222",
        sistema="win32",
    )
    assert len(a) <= 260 and a.endswith("[111].flac")
    assert len(b) <= 260 and b.endswith("[222].flac")
    assert a != b


def test_backup_redige_proxy_webhook_e_continuacao(tmp_path):
    config = tmp_path / "config.ini"
    config.write_text(
        "[qobuz]\nproxy = http://user:pass@host:8080\n"
        "webhook_url = https://hooks.example/segredo\n"
        "ntfy = topico-secreto\n"
        "user_auth_token = parte1\n    parte2-secreta\n"
        "quality = 27\n",
        encoding="utf-8",
    )
    destino = plat.backup_config_sem_segredos(str(config))
    texto = open(destino, encoding="utf-8").read()
    for segredo in ("pass@host", "hooks.example", "topico-secreto", "parte2"):
        assert segredo not in texto
    assert "quality = 27" in texto


def test_backup_continuacao_chave_recuada_continua_legivel(tmp_path):
    # devin-ai no PR #93: chave sensível recuada 4 espaços + continuação
    # multilinha; o backup precisa continuar um INI legível.
    import configparser

    config = tmp_path / "config.ini"
    config.write_text(
        "[qobuz]\n    user_auth_token = parte1\n        parte2\nquality = 27\n",
        encoding="utf-8",
    )
    destino = plat.backup_config_sem_segredos(str(config))
    texto = open(destino, encoding="utf-8").read()
    assert "parte1" not in texto and "parte2" not in texto
    leitor = configparser.ConfigParser()
    leitor.read(destino, encoding="utf-8")
    assert leitor.get("qobuz", "quality") == "27"


def test_backup_redige_segredo_com_dois_pontos(tmp_path):
    # devin-ai no PR #93: INI aceita ":" como separador.
    config = tmp_path / "config.ini"
    config.write_text(
        "[qobuz]\nuser_auth_token: segredo\nquality: 27\n",
        encoding="utf-8",
    )
    destino = plat.backup_config_sem_segredos(str(config))
    texto = open(destino, encoding="utf-8").read()
    assert "segredo" not in texto
    assert "<redacted>" in texto
    assert "quality: 27" in texto


def test_plataforma_variantes():
    assert plat.rotulo_dispositivo("termux") == "Android/Termux"
    assert plat.rotulo_dispositivo("x") == "este dispositivo"
    assert plat.eh_windows("win32") and not plat.eh_windows("linux")
    for aparelho, comando in [
        ("termux", "termux-notification"),
        ("macos", "osascript"),
        ("linux", "notify-send"),
        ("windows", "powershell"),
    ]:
        assert plat.comando_notificacao("t", "m", dispositivo=aparelho)[0] == comando
    assert plat.comando_notificacao("t", "m", dispositivo="ios") is None
    estado = plat.estado_terminal(env={"NO_COLOR": "1"}, sistema="linux")
    assert estado["no_color"] and estado["vt"]
    with plat.sinais_encerramento(lambda s: None, sinais=[]):
        pass
    assert plat.truncar_componente_bytes("curto.flac") == "curto.flac"
    assert plat.ajustar_caminho_total("/tmp/base", "a/b.flac") == os.path.join(
        "/tmp/base", "a", "b.flac"
    )
    assert plat.pasta_downloads_padrao(
        env={}, sistema="darwin", casa="/Users/u"
    ).endswith("Downloads")


def test_plataforma_cobertura_extra(tmp_path):
    import signal as _signal

    recebidos = []
    if os.name == "nt":
        # No Windows não há sinal de verdade: os.kill(pid, SIGTERM) chama
        # TerminateProcess e mata o pytest com exit 15 (visto no CI
        # windows-latest). Só o registro do handler é exercitado aqui;
        # o disparo real fica para POSIX (Linux/macOS/a-Shell).
        with plat.sinais_encerramento(recebidos.append, sinais=[_signal.SIGTERM]):
            pass
        assert recebidos == []
    else:
        with plat.sinais_encerramento(recebidos.append, sinais=[_signal.SIGTERM]):
            os.kill(os.getpid(), _signal.SIGTERM)
        assert recebidos == [_signal.SIGTERM]
    # abrir_pasta com runner falso
    assert plat.abrir_pasta(
        str(tmp_path),
        dispositivo="linux",
        runner=lambda *a, **k: SimpleNamespace(returncode=0),
    )
    assert plat.abrir_pasta(
        str(tmp_path),
        dispositivo="windows",
        runner=lambda *a, **k: SimpleNamespace(returncode=1),
    )
    # colisão lendo a pasta do disco
    (tmp_path / "álbum.flac").write_text("x")
    assert plat.resolver_colisao(str(tmp_path / "Álbum.flac")).endswith(
        "Álbum (2).flac"
    )
    # nome de faixa em pasta quase no limite: identidade + extensão
    pasta = "C:\\" + "x" * 245
    destino = plat.ajustar_nome_faixa(
        pasta,
        "Titulo Longo Demais Para Caber.flac",
        track_id="12345678",
        sistema="win32",
    )
    assert destino.endswith(".flac") and len(destino) <= 260
    # subpasta de disco preservada
    destino2 = plat.ajustar_nome_faixa(
        "C:\\" + "y" * 220,
        "CD 01/" + "Titulo " * 10 + ".flac",
        track_id="42",
        sistema="win32",
    )
    assert "CD 01" in destino2 and destino2.endswith("[42].flac")
