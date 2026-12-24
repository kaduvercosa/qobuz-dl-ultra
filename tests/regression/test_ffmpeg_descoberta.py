"""Regressão da auditoria de ffmpeg (2026-12-24).

Defeitos travados aqui: remux segmentado chamando ``ffmpeg`` pelado
(sem descoberta/preflight/timeout/kill), doctor só olhando o PATH e
cobrando ffprobe que nenhum código usa, ``./bin/ffmpeg`` da pasta
atual sendo executado sem APPDIR, timeout/erro de execução virando
falso "corrompido", ausência de ``ffmpeg_location`` explícito estilo
yt-dlp, sem sonda de versão/features com cache e
``~/Documents/bin/ffmpeg.wasm`` invisível ao Python sem aviso.
"""

import asyncio
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from qobuz_dl import doctor, utils
from qobuz_dl.auxiliares import ffmpeg as ff

pytestmark = pytest.mark.regression


@pytest.fixture(autouse=True)
def _isolado(monkeypatch, tmp_path):
    ff.definir_local_explicito(None)
    ff.limpar_caches()
    utils._BINARIOS_CHECADOS.clear()
    monkeypatch.delenv("FFMPEG_LOCATION", raising=False)
    monkeypatch.delenv("QOBUZ_FFMPEG_LOCATION", raising=False)
    monkeypatch.delenv("APPDIR", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    yield
    ff.definir_local_explicito(None)
    ff.limpar_caches()
    utils._BINARIOS_CHECADOS.clear()


def _executavel(pasta, nome=None):
    # No Windows o executável real é ffmpeg.exe: arquivo sem extensão
    # não é achado pelo PATHEXT nem roda no CreateProcess.
    if nome is None:
        nome = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    elif os.name == "nt" and "." not in nome:
        nome = f"{nome}.exe"
    pasta.mkdir(parents=True, exist_ok=True)
    caminho = pasta / nome
    caminho.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    caminho.chmod(0o755)
    return caminho


# --- explícito estilo yt-dlp -------------------------------------------------
def test_explicito_pasta_arquivo_e_ffprobe_irmao(tmp_path):
    bin_dir = tmp_path / "bin"
    ffmpeg = _executavel(bin_dir)
    ffprobe = _executavel(bin_dir, "ffprobe")
    assert ff.resolver_ffmpeg(str(bin_dir)).caminho == str(ffmpeg)
    assert ff.resolver_ffmpeg(str(ffmpeg)).origem == "explicito"
    assert ff.resolver_ffmpeg(str(ffprobe)).caminho == str(ffmpeg)


def test_explicito_expande_til_e_variavel(tmp_path, monkeypatch):
    ffmpeg = _executavel(tmp_path / "ferramentas")
    monkeypatch.setenv("MINHAS_FERRAMENTAS", str(tmp_path / "ferramentas"))
    assert ff.resolver_ffmpeg("$MINHAS_FERRAMENTAS").caminho == str(ffmpeg)
    ff.limpar_caches()
    assert ff.resolver_ffmpeg(f"~/ferramentas/{ffmpeg.name}").caminho == str(ffmpeg)


def test_explicito_invalido_nao_cai_para_outro(tmp_path, monkeypatch):
    _executavel(tmp_path / "bin")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    info = ff.resolver_ffmpeg(str(tmp_path / "nao-existe"))
    assert info.caminho is None
    assert "ffmpeg_location não existe" in info.erro
    with pytest.raises(ff.ErroFFmpeg) as erro:
        ff.preflight(explicito=str(tmp_path / "nao-existe"))
    assert erro.value.tipo == "explicito_invalido"


def test_explicito_wasm_e_recusado_com_motivo(tmp_path):
    wasm = tmp_path / "ffmpeg.wasm"
    wasm.write_bytes(b"\x00asm")
    info = ff.resolver_ffmpeg(str(wasm))
    assert info.caminho is None
    assert ".wasm" in info.erro and "não executa" in info.erro


def test_explicito_arquivo_que_nao_e_ffmpeg(tmp_path):
    outro = _executavel(tmp_path, "vlc")
    info = ff.resolver_ffmpeg(str(outro))
    assert info.caminho is None and "não é um ffmpeg" in info.erro


def test_env_e_registrado_mandam_no_path(tmp_path, monkeypatch):
    do_path = _executavel(tmp_path / "pathbin")
    explicito = _executavel(tmp_path / "explicito")
    monkeypatch.setenv("PATH", str(tmp_path / "pathbin"))
    monkeypatch.setenv("FFMPEG_LOCATION", str(tmp_path / "explicito"))
    assert ff.resolver_ffmpeg().caminho == str(explicito)
    assert str(do_path) != str(explicito)
    ff.definir_local_explicito(str(tmp_path / "pathbin"))
    assert ff.resolver_ffmpeg().caminho == str(do_path)


def test_config_ffmpeg_location_vale(tmp_path, monkeypatch):
    ffmpeg = _executavel(tmp_path / "bin")
    config_dir = tmp_path / "cfg"
    pasta = config_dir / "qobuz-dl"
    pasta.mkdir(parents=True)
    (pasta / "config.ini").write_text(
        f"[qobuz]\nffmpeg_location = {tmp_path / 'bin'}\n", encoding="utf-8"
    )
    monkeypatch.setenv("CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("PATH", str(tmp_path / "vazio"))
    assert ff.resolver_ffmpeg().caminho == str(ffmpeg)


def test_settings_e_flag_ffmpeg_location(tmp_path):
    import configparser

    from qobuz_dl.settings import QobuzDLSettings

    cfg = configparser.ConfigParser(interpolation=None)
    cfg["qobuz"] = {"ffmpeg_location": str(tmp_path / "do-config")}
    settings = QobuzDLSettings.from_arguments_configparser(
        SimpleNamespace(ffmpeg_location=str(tmp_path / "da-flag")), cfg
    )
    assert settings.ffmpeg_location == str(tmp_path / "da-flag")
    assert ff._explicito_config == str(tmp_path / "da-flag")


# --- PATH seguro / APPDIR -----------------------------------------------------
def test_path_sem_cwd_relativo_nem_bin_da_pasta_atual(tmp_path, monkeypatch):
    plantado = _executavel(tmp_path / "bin")
    monkeypatch.chdir(tmp_path)
    for path in (".", "", "bin", f".{os.pathsep}bin", str(tmp_path)):
        ff.limpar_caches()
        monkeypatch.setenv("PATH", path)
        assert ff.resolver_ffmpeg().caminho is None, path
    assert plantado.exists()  # existia, mas nunca foi escolhido


def test_path_absoluto_fora_do_cwd_funciona(tmp_path, monkeypatch):
    ffmpeg = _executavel(tmp_path / "bin")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", f".{os.pathsep}{tmp_path / 'bin'}")
    info = ff.resolver_ffmpeg()
    assert info.caminho == str(ffmpeg) and info.origem == "path"


def test_appdir_absoluto_e_relativo_ignorado(tmp_path, monkeypatch):
    ffmpeg = _executavel(tmp_path / "app" / "bin")
    monkeypatch.setenv("PATH", str(tmp_path / "vazio"))
    monkeypatch.setenv("APPDIR", str(tmp_path / "app"))
    info = ff.resolver_ffmpeg()
    assert info.caminho == str(ffmpeg) and info.origem == "appdir"
    ff.limpar_caches()
    monkeypatch.setenv("APPDIR", "app")
    assert ff.resolver_ffmpeg().caminho is None


def test_windows_exe_vence_bat_e_batch_recusado(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    _executavel(bin_dir, "ffmpeg.bat")
    exe = _executavel(bin_dir, "ffmpeg.exe")
    monkeypatch.setattr(ff, "_eh_windows", lambda: True)
    monkeypatch.setenv("PATHEXT", ".BAT;.CMD;.EXE")
    monkeypatch.setenv("PATH", str(bin_dir))
    assert ff.resolver_ffmpeg().caminho == str(exe)
    # Só batch: recusado (cmd.exe = injeção por nome de arquivo e
    # kill que não alcança o filho), nunca executado.
    ff.limpar_caches()
    exe.unlink()
    info = ff.resolver_ffmpeg()
    assert info.caminho is None
    info = ff.resolver_ffmpeg(str(bin_dir))
    assert info.caminho is None and "recusado" in info.erro
    info = ff.resolver_ffmpeg(str(bin_dir / "ffmpeg.bat"))
    assert info.caminho is None and "batch" in info.erro
    assert ff.argv_para(str(exe), ["-version"]) == [str(exe), "-version"]


def test_sonda_formatos_ffmpeg_44(monkeypatch, tmp_path):
    # Listagens reais do FFmpeg 4.4.2 (devin, PR #122): muxer com um
    # espaço só e filtro com três colunas de flags.
    saidas44 = {
        "-version": "ffmpeg version 4.4.2 Copyright\n",
        "-muxers": "Formats:\n D.. = Demuxing\n .E. = Muxing\n  E flac raw FLAC\n DE mp4 MP4\n",
        "-demuxers": "Formats:\n D mov,mp4,m4a QuickTime\n",
        "-filters": "Filters:\n T.. = Timeline\n ... ebur128 A->N\n TSC scale V->V\n",
        "-encoders": "Encoders:\n A..... flac FLAC\n V....D mjpeg MJPEG\n",
    }
    ffmpeg = _executavel(tmp_path / "bin")
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda argv, **k: SimpleNamespace(
            returncode=0, stdout=saidas44[argv[-1]], stderr=""
        ),
    )
    sonda = ff.sondar(str(ffmpeg))
    assert sonda.versao == "4.4.2"
    for feature in ("muxer:flac", "demuxer:mov", "filter:ebur128", "filter:scale"):
        assert sonda.tem(feature), feature
    info, _ = ff.preflight(("muxer:flac", "demuxer:mov"), explicito=str(ffmpeg))
    assert info.caminho == str(ffmpeg)


def test_env_manda_sobre_config_registrado(tmp_path, monkeypatch):
    do_env = _executavel(tmp_path / "env")
    _executavel(tmp_path / "config")
    monkeypatch.setenv("FFMPEG_LOCATION", str(tmp_path / "env"))
    ff.definir_local_explicito(str(tmp_path / "config"), origem="config")
    assert ff.resolver_ffmpeg().caminho == str(do_env)
    # Flag manda sobre env e config.
    do_flag = _executavel(tmp_path / "flag")
    ff.definir_local_explicito(str(tmp_path / "flag"))
    assert ff.resolver_ffmpeg().caminho == str(do_flag)


def test_executar_sync_stdout_sem_teto(monkeypatch):
    # Metadata do ebur128 em faixa longa passa de 1 MiB: truncar o
    # prefixo falsearia volume/pico (devin, PR #122).
    grande = "lavfi.r128.I=-20.0\n" * 100_000
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(returncode=0, stdout=grande, stderr=""),
    )
    resultado = ff.executar_sync(
        "/bin/ffmpeg", ["-nostdin"], timeout=5, capturar_stdout=True
    )
    assert resultado.stdout == grande


# --- wasm × nativo ------------------------------------------------------------
def _wasm(tmp_path):
    wasm = tmp_path / "Documents" / "bin" / "ffmpeg.wasm"
    wasm.parent.mkdir(parents=True)
    wasm.write_bytes(b"\x00asm")
    return wasm


def test_so_wasm_avisa_que_python_nao_executa(tmp_path, monkeypatch):
    wasm = _wasm(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "vazio"))
    info = ff.resolver_ffmpeg()
    assert info.caminho is None and info.wasm == str(wasm)
    assert "não executa" in info.avisos[0]


def test_nativo_tem_prioridade_sobre_wasm(tmp_path, monkeypatch):
    _wasm(tmp_path)
    ffmpeg = _executavel(tmp_path / "bin")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    info = ff.resolver_ffmpeg()
    assert info.caminho == str(ffmpeg)
    assert "ignorado" in info.avisos[0] and "nativo" in info.avisos[0]


# --- sonda com cache ----------------------------------------------------------
_SAIDAS = {
    "-version": "ffmpeg version 7.1.1 Copyright\nbuilt with gcc\n",
    "-muxers": "Formats:\n D.. = Demuxing\n  E  flac  raw FLAC\n DE  mp4  MP4\n",
    "-demuxers": "Formats:\n D   mov,mp4,m4a  QuickTime\n",
    "-filters": "Filters:\n .. ebur128  A->N\n TS scale  V->V\n",
    "-encoders": "Encoders:\n A..... flac  FLAC\n V....D mjpeg  MJPEG\n",
}


def test_sonda_versao_features_e_cache(monkeypatch, tmp_path):
    ffmpeg = _executavel(tmp_path / "bin")
    chamadas = []

    def falso_run(argv, **kwargs):
        chamadas.append(argv)
        assert kwargs["stdin"] is subprocess.DEVNULL
        return SimpleNamespace(returncode=0, stdout=_SAIDAS[argv[-1]], stderr="")

    monkeypatch.setattr(subprocess, "run", falso_run)
    sonda = ff.sondar(str(ffmpeg))
    assert sonda.versao == "7.1.1"
    for feature in (
        "muxer:flac",
        "muxer:mp4",
        "demuxer:mov",
        "demuxer:m4a",
        "filter:ebur128",
        "encoder:mjpeg",
    ):
        assert sonda.tem(feature), feature
    total = len(chamadas)
    assert ff.sondar(str(ffmpeg)) is sonda
    assert len(chamadas) == total  # cache: nenhuma chamada nova


def test_sonda_erro_de_execucao_nao_inventa_feature(monkeypatch, tmp_path):
    ffmpeg = _executavel(tmp_path / "bin")

    def explode(*a, **k):
        raise OSError("exec format error")

    monkeypatch.setattr(subprocess, "run", explode)
    sonda = ff.sondar(str(ffmpeg))
    assert sonda.versao is None and sonda.erro and not sonda.features


def test_preflight_feature_faltando_e_ausente(monkeypatch, tmp_path):
    ffmpeg = _executavel(tmp_path / "bin")
    monkeypatch.setattr(
        ff,
        "sondar",
        lambda caminho: ff.SondaFFmpeg(caminho=caminho, versao="4.4"),
    )
    with pytest.raises(ff.ErroFFmpeg) as erro:
        ff.preflight(("muxer:flac",), explicito=str(ffmpeg))
    assert erro.value.tipo == "feature" and "muxer:flac" in erro.value.mensagem
    monkeypatch.setenv("PATH", str(tmp_path / "vazio"))
    with pytest.raises(ff.ErroFFmpeg) as erro:
        ff.preflight()
    assert erro.value.tipo == "ausente"


def test_ponte_nucleo_delega_e_cai_para_reserva(monkeypatch, tmp_path):
    do_nucleo = _executavel(tmp_path / "nucleo")
    monkeypatch.setenv("PATH", str(tmp_path / "vazio"))
    monkeypatch.setattr(ff, "_resolver_nucleo", lambda: str(do_nucleo))
    assert ff.resolver_ffmpeg().origem == "nucleo"
    ff.limpar_caches()

    def explode():
        raise RuntimeError("núcleo quebrado")

    monkeypatch.setattr(ff, "_resolver_nucleo", explode)
    assert ff.resolver_ffmpeg().caminho is None  # reserva local, sem erro
    ff.limpar_caches()
    monkeypatch.setattr(ff, "_resolver_nucleo", lambda: "/nao/existe/ffmpeg")
    assert ff.resolver_ffmpeg().caminho is None


# --- execução: teto, timeout, classificação ----------------------------------
def test_executar_sync_teto_de_stderr_e_nostdin(monkeypatch):
    capturado = {}

    def falso_run(argv, **kwargs):
        capturado.update(argv=argv, kwargs=kwargs)
        return SimpleNamespace(returncode=1, stdout="", stderr="x" * 200_000)

    monkeypatch.setattr(subprocess, "run", falso_run)
    resultado = ff.executar_sync("/bin/ffmpeg", ["-nostdin", "-i", "a"], timeout=5)
    assert len(resultado.stderr) == ff.TETO_STDERR
    assert capturado["kwargs"]["stdin"] is subprocess.DEVNULL
    assert capturado["argv"][0] == "/bin/ffmpeg"


def test_executar_sync_timeout_mata_e_classifica():
    with pytest.raises(ff.ErroFFmpeg) as erro:
        ff.executar_sync(
            sys.executable,
            ["-c", "import time; time.sleep(30)"],
            timeout=0.2,
        )
    assert erro.value.tipo == "timeout"


@pytest.mark.parametrize(
    "stderr",
    ["Unknown encoder 'libx'", "No such filter: 'ebur128'", "Unknown muxer"],
)
def test_classificar_feature(stderr):
    assert ff.classificar_falha(stderr, 1) == "feature"
    assert ff.classificar_falha("Invalid data found", 1) == "execucao"


def _verify_com(monkeypatch, tmp_path, comportamento):
    arquivo = tmp_path / "faixa.flac"
    arquivo.write_bytes(b"fLaC")
    monkeypatch.setattr(utils, "encontrar_binario", lambda nome: "/bin/ffmpeg")
    monkeypatch.setattr(subprocess, "run", comportamento)
    return utils.verify_audio_integrity(str(arquivo), timeout=5)


def test_verify_timeout_feature_e_execucao_nao_sao_corrompido(monkeypatch, tmp_path):
    def timeout(*a, **k):
        raise subprocess.TimeoutExpired(cmd="ffmpeg", timeout=5)

    ok, motivo = _verify_com(monkeypatch, tmp_path, timeout)
    assert ok is None and "nao verificada" in motivo

    def feature(*a, **k):
        return SimpleNamespace(returncode=1, stderr="Unknown decoder 'flac'", stdout="")

    ok, motivo = _verify_com(monkeypatch, tmp_path, feature)
    assert ok is None and "nao verificada" in motivo

    def explode(*a, **k):
        raise OSError("exec format error")

    ok, _motivo = _verify_com(monkeypatch, tmp_path, explode)
    assert ok is None

    def corrompido(*a, **k):
        return SimpleNamespace(returncode=1, stderr="Invalid data found", stdout="")

    ok, motivo = _verify_com(monkeypatch, tmp_path, corrompido)
    assert ok is False and "Invalid data" in motivo


# --- remux assíncrono ---------------------------------------------------------
class _Fluxo:
    def __init__(self, pedacos):
        self._pedacos = list(pedacos)

    async def read(self, _n):
        return self._pedacos.pop(0) if self._pedacos else b""


class _Processo:
    def __init__(self, returncode=0, stderr=b"", travar=False):
        self.returncode = returncode
        self.stderr = _Fluxo([stderr] if stderr else [])
        self.travar = travar
        self.morto = False

    async def wait(self):
        if self.travar and not self.morto:
            await asyncio.sleep(30)
        return self.returncode

    def kill(self):
        self.morto = True
        self.returncode = -9


def _info_fake():
    return ff.InfoFFmpeg(caminho="/fake/ffmpeg", origem="path")


async def test_remux_ok_com_nostdin_e_argv_lista(monkeypatch, tmp_path):
    capturado = {}

    async def falso_exec(*argv, **kwargs):
        capturado.update(argv=argv, kwargs=kwargs)
        return _Processo()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", falso_exec)
    await ff.remux_flac_async("a.mp4", "b.flac", info=_info_fake())
    assert capturado["argv"][0] == "/fake/ffmpeg"
    assert "-nostdin" in capturado["argv"]
    assert capturado["kwargs"]["stdin"] is asyncio.subprocess.DEVNULL


async def test_remux_timeout_e_cancelamento_matam(monkeypatch):
    processo = _Processo(travar=True)

    async def falso_exec(*argv, **kwargs):
        return processo

    monkeypatch.setattr(asyncio, "create_subprocess_exec", falso_exec)
    with pytest.raises(ff.ErroFFmpeg) as erro:
        await ff.remux_flac_async("a", "b", timeout=0.1, info=_info_fake())
    assert erro.value.tipo == "timeout" and processo.morto

    processo2 = _Processo(travar=True)

    async def falso_exec2(*argv, **kwargs):
        return processo2

    monkeypatch.setattr(asyncio, "create_subprocess_exec", falso_exec2)
    tarefa = asyncio.ensure_future(
        ff.remux_flac_async("a", "b", timeout=60, info=_info_fake())
    )
    await asyncio.sleep(0.05)
    tarefa.cancel()
    with pytest.raises(asyncio.CancelledError):
        await tarefa
    assert processo2.morto


async def test_remux_erro_feature_e_teto_stderr(monkeypatch):
    processo = _Processo(returncode=1, stderr=b"x" * 200_000 + b" Unknown muxer 'flac'")

    async def falso_exec(*argv, **kwargs):
        return processo

    monkeypatch.setattr(asyncio, "create_subprocess_exec", falso_exec)
    with pytest.raises(ff.ErroFFmpeg) as erro:
        await ff.remux_flac_async("a", "b", info=_info_fake())
    assert erro.value.tipo == "feature"
    assert len(erro.value.stderr) <= ff.TETO_STDERR


async def test_remux_sem_ffmpeg_falha_no_preflight(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path / "vazio"))
    with pytest.raises(ff.ErroFFmpeg) as erro:
        await ff.remux_flac_async("a", "b")
    assert erro.value.tipo == "ausente"


# --- doctor / checagem de partida --------------------------------------------
def test_doctor_explicito_invalido_e_ffprobe_informativo(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "vazio"))
    config = tmp_path / "config.ini"
    config.write_text(
        f"[qobuz]\nffmpeg_location = {tmp_path / 'nada'}\n", encoding="utf-8"
    )
    checks = {c.name: c for c in doctor.check_binaries(str(config))}
    assert checks["ffmpeg"].level == doctor.WARN
    assert "ffmpeg_location" in checks["ffmpeg"].detail
    assert checks["ffprobe"].level == doctor.PASS
    assert doctor.next_action(checks["ffprobe"]) is None
    assert "ffmpeg_location" in doctor.next_action(checks["ffmpeg"])


def test_doctor_wasm_e_feature_faltando(tmp_path, monkeypatch):
    _wasm(tmp_path)
    ffmpeg = _executavel(tmp_path / "bin")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.setattr(
        ff,
        "sondar",
        lambda caminho: ff.SondaFFmpeg(caminho=caminho, versao="4.4"),
    )
    checks = doctor.check_binaries()
    nomes = [c.name for c in checks]
    assert "ffmpeg.wasm" in nomes
    ffmpeg_check = next(c for c in checks if c.name == "ffmpeg")
    assert ffmpeg_check.level == doctor.WARN
    assert "muxer:flac" in ffmpeg_check.detail
    assert str(ffmpeg) in ffmpeg_check.detail


def test_checar_binarios_avisa_wasm_e_explicito(tmp_path, monkeypatch, capsys):
    _wasm(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "vazio"))
    monkeypatch.setattr(utils, "_DIRS_EXTRA", [])
    resultado = utils.checar_binarios_externos()
    saida = capsys.readouterr().out
    assert resultado["ffmpeg"] is None
    assert "ffmpeg.wasm" in saida and "executa" in saida
