"""Fatias Python 1-3: encoding, CI colável e URL à prova do 3.16."""

from __future__ import annotations

import asyncio
import errno
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from qobuz_dl import downloader
from qobuz_dl.api import oauth, tidal_source
from qobuz_dl.auxiliares import fila, hooks, inspect_data, plataforma, update_cmd, utils
from qobuz_dl.playlists import platform_fetcher

pytestmark = pytest.mark.unit

RAIZ = Path(__file__).resolve().parents[2]
TEXTO = "Ação — 🎵"


def test_ambiente_delegacao_pede_utf8_ao_filho():
    item = fila.Item(
        nome="x.link",
        caminho="x.link",
        link="https://play.qobuz.com/album/abc",
        estado="pendente",
        programa="qobuz",
    )
    ambiente = fila.ambiente_delegacao(item, 1, 1, "/tmp/fila")
    assert ambiente["PYTHONIOENCODING"] == "utf-8"


async def test_fila_sincrono_decodifica_utf8_sob_cp1252(monkeypatch):
    async def sem_subprocesso(*args, **kwargs):
        raise OSError("sem subprocesso assíncrono")

    monkeypatch.setattr(fila.asyncio, "create_subprocess_exec", sem_subprocesso)
    codigo = (
        "import sys; "
        f"sys.stdout.buffer.write({TEXTO!r}.encode('utf-8')); "
        f"sys.stderr.buffer.write({TEXTO!r}.encode('utf-8'))"
    )
    ambiente = {**os.environ, "PYTHONIOENCODING": "cp1252"}
    retorno, saida, erro = await fila._rodar_capturando(
        [sys.executable, "-c", codigo], ambiente
    )
    assert retorno == 0
    assert saida == TEXTO
    assert erro == TEXTO


def test_plataforma_runner_recebe_encoding_explicito(tmp_path, monkeypatch):
    monkeypatch.setattr(plataforma, "_nucleo", None)
    chamadas = []

    def runner(comando, **kwargs):
        chamadas.append(kwargs)
        return SimpleNamespace(returncode=0)

    assert plataforma.notificar(
        "Título", "Mensagem", habilitado=True, dispositivo="linux", runner=runner
    )
    assert plataforma.abrir_pasta(str(tmp_path), dispositivo="linux", runner=runner)
    assert len(chamadas) == 2
    for kwargs in chamadas:
        assert kwargs["encoding"] == "utf-8"
        assert kwargs["errors"] == "replace"


def test_ffmpeg_textual_recebe_encoding_explicito(tmp_path, monkeypatch):
    chamadas = []

    def falso_run(comando, **kwargs):
        chamadas.append(kwargs)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    arquivo = tmp_path / "faixa.flac"
    arquivo.write_bytes(b"fake")
    monkeypatch.setattr(utils, "encontrar_binario", lambda nome: "ffmpeg")
    monkeypatch.setattr(utils.subprocess, "run", falso_run)
    assert utils.verify_audio_integrity(str(arquivo)) == (True, "")

    monkeypatch.setattr(
        "qobuz_dl.utils.encontrar_binario", lambda nome: "ffmpeg", raising=False
    )
    monkeypatch.setattr("subprocess.run", falso_run)
    assert inspect_data.medir_volume(str(arquivo)) is None
    assert len(chamadas) == 2
    for kwargs in chamadas:
        assert kwargs["encoding"] == "utf-8"
        assert kwargs["errors"] == "replace"


async def test_hook_e_update_pedem_utf8_ao_filho(monkeypatch):
    capturado = {}

    class Processo:
        returncode = 0

        async def communicate(self, entrada):
            capturado["entrada"] = entrada
            return b"", b""

    async def falso_shell(*args, **kwargs):
        capturado["env"] = kwargs["env"]
        return Processo()

    monkeypatch.setattr(hooks, "_sem_subprocesso", lambda: False)
    monkeypatch.setattr(hooks.asyncio, "create_subprocess_shell", falso_shell)
    assert await hooks.executar_comando("true", {"titulo": TEXTO})
    assert capturado["env"]["PYTHONIOENCODING"] == "utf-8"
    assert TEXTO.encode("utf-8") in capturado["entrada"]

    def falso_run(comando, **kwargs):
        capturado["update_env"] = kwargs["env"]
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(update_cmd.subprocess, "run", falso_run)
    assert update_cmd._rodar(["python", "-m", "pip"]) == 0
    assert capturado["update_env"]["PYTHONIOENCODING"] == "utf-8"


@pytest.mark.parametrize(
    "url",
    [
        "https://tidal.com:abc/browse/playlist/abc123",
        "https://listenbrainz.org:abc/playlist/123e4567-e89b-12d3-a456-426614174000",
        "https://exemplo.com:abc/playlist/1",
    ],
)
def test_identificar_porta_invalida_erro_tratado(url):
    with pytest.raises(ValueError, match="Link não reconhecido|link HTTPS"):
        platform_fetcher.identificar(url)


def test_tidal_porta_invalida_mesmos_erros():
    with pytest.raises(ValueError, match="link HTTPS de playlist"):
        tidal_source.playlist_id_from_url(
            "https://tidal.com:abc/browse/playlist/abc123"
        )
    with pytest.raises(ValueError, match="URL de retorno localhost"):
        tidal_source.code_from_callback(
            "http://localhost:abc/callback?code=x&state=s", "s"
        )
    with pytest.raises(ValueError, match="paginação TIDAL retornou uma URL inválida"):
        tidal_source._next_cursor(
            {"links": {"next": "https://openapi.tidal.com:abc/playlists/p/items"}},
            "p",
        )


async def test_tidal_login_redirect_porta_invalida():
    with pytest.raises(ValueError, match="URI de retorno deve ser localhost"):
        await tidal_source.login(
            client_id="cliente",
            redirect_uri="http://localhost:abc/callback",
            no_browser=True,
            ask=lambda texto: "",
            show=lambda texto: None,
            store=object(),
        )


def test_oauth_hooks_e_gravadora_porta_invalida_sem_vazar():
    with pytest.raises(oauth.OAuthURLError, match="URL de retorno do Qobuz é inválida"):
        oauth.extract_code_from_url(
            "http://localhost:abc/callback?code_autorisation=segredo"
        )
    assert hooks._host("https://exemplo.com:abc/hook?token=segredo") == (
        "<host inválido>"
    )
    assert hooks.separar_ntfy("https://ntfy.exemplo.com:abc/topico") == (
        "https://ntfy.sh",
        "",
    )
    texto = "https://www.qobuz.com:abc/label/123"
    assert utils.normalize_label_filter(texto) == texto


def test_sem_apis_removidas_na_producao():
    padroes = [
        r"set_event_loop_policy",
        r"get_event_loop_policy",
        r"commonprefix",
        r"Windows\w*EventLoopPolicy",
        r"asyncio\.iscoroutinefunction",
        r"\.is_reserved\b",
        r"__loader__",
        r"\butcnow\b",
        r"get_event_loop\s*\(",
    ]
    achados = []
    for caminho in (RAIZ / "qobuz_dl").rglob("*.py"):
        texto = caminho.read_text(encoding="utf-8")
        for padrao in padroes:
            if re.search(padrao, texto):
                achados.append(f"{caminho.relative_to(RAIZ)}: {padrao}")
    assert achados == []


def test_modelos_ci_sem_mascara_utf8_e_python_novo_colavel():
    tests = (RAIZ / "docs/ci-colavel/tests.yml").read_text(encoding="utf-8")
    arm64 = (RAIZ / "docs/ci-colavel/arm64-semanal.yml").read_text(encoding="utf-8")
    novo = (RAIZ / "docs/ci-colavel/tests-python-novo.yml").read_text(encoding="utf-8")
    for modelo in (tests, arm64, novo):
        assert 'PYTHONUTF8: "1"' not in modelo
        assert 'PYTHONIOENCODING: "utf-8"' not in modelo
    assert "workflow_dispatch:" in novo
    assert "schedule:" in novo
    assert "pull_request:" not in novo
    assert '"3.15t"' in novo
    assert '"3.16-dev"' in novo
    assert "continue-on-error: ${{ matrix.experimental }}" in novo
    assert "--only-binary=:all:" in novo
    assert 'pip install -e ".[dev]"' in novo
    assert ".[all" not in novo
    assert "filterwarnings=error::DeprecationWarning:qobuz_dl.*" in novo
    assert "ainda NÃO ativo" in novo


def test_dependabot_labels_existem_e_estao_listadas():
    """Labels do Dependabot criadas nos três ultra em 2026-12-24.

    As referências tinham saído em 2026-12-20 porque as labels
    não existiam; com elas criadas (cores/descrições consistentes
    nos três repositórios), os dois blocos voltam a listá-las em
    paridade com tidal/ultra-core, sem perder a exclusão do par
    a-Shell (constraints + requirements que o referencia).
    """
    texto = (RAIZ / ".github" / "dependabot.yml").read_text(encoding="utf-8")
    assert texto.count('- "dependencies"') == 2
    assert '- "github-actions"' in texto
    assert '- "python"' in texto
    assert (
        'exclude-paths:\n      - "constraints-ashell.txt"'
        '\n      - "requirements-ashell.txt"'
    ) in texto


def test_dependabot_nao_exclui_arquivo_referenciado_sem_excluir_quem_referencia():
    """Regressão do run dinâmico pip que falhava (2026-12-24).

    requirements-ashell.txt referencia constraints-ashell.txt via -c;
    excluir só o referenciado faz o Dependabot abortar a atualização
    inteira ("references excluded file"), então quem referencia um
    arquivo excluído também precisa estar excluído.
    """
    texto = (RAIZ / ".github" / "dependabot.yml").read_text(encoding="utf-8")
    excluidos = {
        linha.strip().removeprefix("- ").strip('"')
        for linha in texto.splitlines()
        if linha.strip().startswith('- "') and linha.strip().endswith('.txt"')
    }
    for manifesto in RAIZ.glob("requirements*.txt"):
        for linha in manifesto.read_text(encoding="utf-8").splitlines():
            partes = linha.split()
            if len(partes) == 2 and partes[0] in {"-c", "--constraint"}:
                if partes[1] in excluidos:
                    assert manifesto.name in excluidos, (
                        f"{manifesto.name} referencia {partes[1]} excluído "
                        "sem estar excluído: o Dependabot aborta"
                    )


def test_pre_commit_e_piso_ruff_alinhados_e_skill_sem_registro_na_tabela():
    """Resíduos de 2026-12-24: pre-commit velho e registro fora do lugar.

    A rev v0.6.0 usava o id `ruff`, removido no Ruff atual (hook de
    hoje: `ruff-check`), e o piso `ruff>=0.6` do `dev-full` não dizia
    a versão que o CI roda (atual sem pin, provado v0.17.8). Os dois
    sobem juntos p/ 0.17.8; o a-Shell fica fora (extra `dev` e
    constraints sem ruff). E registro de alteração mora na §13 do
    SKILL.md, nunca na tabela de módulos da §3.1.
    """
    pre_commit = (RAIZ / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    assert "rev: v0.17.8" in pre_commit
    assert "- id: ruff-check" in pre_commit
    assert "args: [--fix]" in pre_commit
    assert "- id: ruff-format" in pre_commit
    assert "- id: ruff\n" not in pre_commit

    pyproject = (RAIZ / "pyproject.toml").read_text(encoding="utf-8")
    assert '"ruff>=0.17.8"' in pyproject
    assert '"ruff>=0.6"' not in pyproject
    for manifesto in ("requirements-dev.txt", "constraints-ashell.txt"):
        texto = (RAIZ / manifesto).read_text(encoding="utf-8")
        assert "ruff" not in texto.lower(), manifesto

    skill = (RAIZ / "SKILL.md").read_text(encoding="utf-8")
    tabela_modulos = skill.split("### 3.1", 1)[1].split("### 3.2", 1)[0]
    assert "| 2026-" not in tabela_modulos
    registro = skill.split("## 13.", 1)[1]
    assert "PR #119" in registro
    assert "PR #120" in registro


def test_ruff_plw1514_ligado_de_verdade():
    pyproject = (RAIZ / "pyproject.toml").read_text(encoding="utf-8")
    assert "preview = true" in pyproject
    assert '"PLW1514"' in pyproject
    resultado = subprocess.run(
        [sys.executable, "-m", "ruff", "check", "--select", "PLW1514", "."],
        cwd=RAIZ,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        check=False,
    )
    if resultado.returncode != 0 and "No module named ruff" in resultado.stderr:
        pytest.skip("ruff não instalado neste ambiente")
    assert resultado.returncode == 0, resultado.stdout + resultado.stderr


async def test_obter_json_porta_invalida_erro_sem_host(monkeypatch):
    # httpx.InvalidURL não é HTTPError: porta inválida vira o mesmo
    # ValueError tratado, com "o serviço" e sem vazar URL/token.
    class ClienteInvalido:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url, params=None):
            raise httpx.InvalidURL("porta inválida")

    monkeypatch.setattr(
        "qobuz_dl.http_download.make_client", lambda **kwargs: ClienteInvalido()
    )
    with pytest.raises(ValueError, match="Não consegui acessar o serviço"):
        await platform_fetcher._obter_json(
            "https://exemplo.com:99999/playlist?token=segredo", timeout=2
        )


async def test_remux_stderr_invalido_decodifica_com_replace(monkeypatch, tmp_path):
    # stderr do ffmpeg com bytes inválidos não derruba o erro de IO:
    # decode utf-8/replace preserva o marcador e vira LocalDownloadIOError.
    async def handler(request):
        if request.method == "HEAD":
            return httpx.Response(200, headers={"content-length": "2"})
        return httpx.Response(200, content=b"s0")

    class RemuxFalso:
        returncode = 1

        async def communicate(self):
            return b"", b"no space left on device \xff\xfe"

    async def falso_exec(*args, **kwargs):
        return RemuxFalso()

    monkeypatch.setattr(downloader, "_get_qobuz_segment_uuid", lambda _data: b"u" * 16)
    monkeypatch.setattr(
        downloader, "_decrypt_qobuz_segment", lambda data, _key, uuid: bytes(data)
    )
    monkeypatch.setattr(asyncio, "create_subprocess_exec", falso_exec)

    from qobuz_dl.auxiliares.ffmpeg import InfoFFmpeg, SondaFFmpeg

    monkeypatch.setattr(
        downloader,
        "preflight",
        lambda features=(): (
            InfoFFmpeg(caminho="/fake/ffmpeg", origem="path"),
            SondaFFmpeg(caminho="/fake/ffmpeg", versao="7.1"),
        ),
    )
    downloader.abort_event.clear()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(downloader.LocalDownloadIOError) as erro:
            await downloader.tqdm_download_segments(
                {
                    "n_segments": 1,
                    "url_template": "https://cdn.invalid/$SEGMENT$",
                    "raw_key": b"k" * 16,
                },
                str(tmp_path / "faixa.flac"),
                "Faixa",
                is_parallel=True,
                session=client,
                segment_workers=1,
            )
    assert erro.value.errno == errno.ENOSPC
