"""Configuracao compartilhada da suite de testes.

Ponto importante: o `qobuz_dl` decide caminhos de config e cor no momento do
IMPORT (ver `utils.get_config_paths()` e `color._detect_color_capability()`).
Se a suite rodar contra o config real do usuario, ela pode ler credenciais de
verdade ou -- pior -- sobrescrever o config.ini dele. Por isso o `CONFIG_DIR`
e' redirecionado para um diretorio temporario ANTES de qualquer import do
pacote, e a cor e' desligada para que as asserts comparem texto limpo.

ARMADILHA QUE ISTO EVITA
------------------------
Um CONFIG_DIR temporario VAZIO nao basta. Sem config.ini o programa abre o
assistente de primeira execucao, imprime um formulario e fica esperando
`input()` -- num subprocesso capturado isso da' EOFError. Pior que o erro: um
teste que so' verificasse "imprimiu alguma coisa" passaria, medindo o
assistente em vez da tela que dizia estar medindo. Falso verde.

Por isso a fixture abaixo escreve um config.ini minimo com credenciais
DELIBERADAMENTE invalidas: o programa passa da inicializacao e chega nas telas
reais, mas qualquer tentativa de login falha em `AuthenticationError` -- ou
seja, nenhum teste consegue tocar a API do Qobuz por acidente.
"""

import logging
import os
import sys
import tempfile
from pathlib import Path

# Precisa acontecer antes de importar qobuz_dl: o pacote le' estas variaveis
# no import, nao na primeira chamada.
_TMP = Path(tempfile.mkdtemp(prefix="qdl-testes-"))
os.environ["CONFIG_DIR"] = str(_TMP)
os.environ["NO_COLOR"] = "1"
# Os testes comuns não devem herdar o HOME do a-Shell: o pytest cria seus
# `tmp_path` dentro do container do app, e isso faria caminhos de teste serem
# tratados como caminhos de biblioteca do usuário. Os testes iOS definem um
# HOME de sandbox próprio.
_HOME_TESTE = str(_TMP / "home")
os.environ["HOME"] = _HOME_TESTE
# No Windows, expanduser("~") lê USERPROFILE/HOMEDRIVE+HOMEPATH, não HOME.
os.environ["USERPROFILE"] = _HOME_TESTE
_expanduser_real = os.path.expanduser


def _expanduser_com_home(caminho):
    texto = os.fspath(caminho)
    if isinstance(texto, bytes):
        return _expanduser_real(caminho)
    home = os.environ.get("HOME", "")
    if home and (texto == "~" or texto.startswith(("~/", "~\\"))):
        resto = texto[1:].lstrip("/\\")
        return os.path.join(home, resto) if resto else home
    return _expanduser_real(caminho)


os.path.expanduser = _expanduser_com_home
os.environ.pop("QOBUZ_DL_IOS_HOME", None)
# Proxy do ambiente nao pode vazar p/ a suite: cliente criado sem sessao
# externa respeita trust_env e contornaria o transporte mockado
# (pytest-httpx), tentando rede real (auditoria 2026-12-24, MusicBrainz
# 8 falhas + 10 erros com proxy definido). Testes de proxy definem as
# variaveis explicitamente via monkeypatch.
for _var_proxy in (
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "no_proxy",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
):
    os.environ.pop(_var_proxy, None)
# A checagem de versao no PyPI e' ao vivo (sem cache): nos testes fica desligada
# para nao tocar a rede nem mudar a tela inicial. Os testes dela religam.
os.environ["QOBUZ_DL_NO_UPDATE_CHECK"] = "1"
# Login dos testes nunca toca o keyring real (no macOS o Keychain funciona e
# vazaria entre testes); quem testa keyring injeta um falso e apaga a variável.
os.environ["QOBUZ_DL_DISABLE_KEYRING"] = "1"
# SQLite sem WAL nos testes: evita locks/mmap do -shm (travavam no a-Shell).
os.environ["QOBUZ_DL_SQLITE_WAL"] = "0"
# A fila consulta o nome dos links na API do Qobuz; nos testes, nunca.
os.environ["QOBUZ_DL_FILA_REDE"] = "0"
# O vigia do modo Atalho mata o processo se nada andar; nos testes, nunca.
os.environ["QOBUZ_DL_ATALHO_LIMITE_S"] = "0"
# O anel fino e a batida do Atalho mudam o `progress` enviado; os testes antigos
# contam 1 unidade por faixa e sem batida (os testes novos passam os valores).
# Diário de erros da capa Apple desligado nos testes: uma recusa gravada num teste
# faria os seguintes (mesmo pedido falso) pularem o candidato. Os testes do diário
# apontam para um arquivo próprio com monkeypatch.setenv.
os.environ["QOBUZ_DL_APPLE_COVER_ERROS"] = "off"
# Idem o diário de erros que aprende (capa/letras/downloads): falha
# anotada num teste pularia a fonte nos seguintes. Os testes do diário
# apontam para um arquivo próprio com monkeypatch.setenv.
os.environ["QOBUZ_DL_DIARIO_ERROS"] = "off"
os.environ["QOBUZ_DL_ATALHO_ESCALA"] = "1"
os.environ["QOBUZ_DL_ATALHO_BATIDA_S"] = "0"

# O a-Shell define APPDIR e o projeto procura ffmpeg em $APPDIR/bin. Se a
# variavel existir no ambiente de quem roda os testes, os testes que simulam
# "sem ffmpeg" achariam o binario e passariam sem testar nada.
os.environ.pop("APPDIR", None)

# config.ini minimo. As credenciais sao invalidas de proposito -- ver a
# docstring do modulo.
_CONFIG = _TMP / "qobuz-dl" / "config.ini"
_CONFIG.parent.mkdir(parents=True, exist_ok=True)
_CONFIG.write_text(
    "[qobuz]\n"
    "email = testes@invalido.local\n"
    "password = nao-e-uma-senha\n"
    "app_id = 1\n"
    "secrets = a\n"
    "default_limit = 20\n"
    "default_quality = 6\n"
    # Padrão do programa é buscar letra; na suíte fica desligado p/
    # nenhum teste de download consultar provedores por acidente
    # (quem testa letra liga explicitamente).
    "fetch_lyrics = false\n"
    f"directory = {_TMP / 'downloads'}\n",
    encoding="utf-8",
)

# Guarda contra o prompt de verdade. `PromptSession()` sem entrada/saida
# explicitas abre o terminal real; no a-Shell (iOS) isso derruba o runtime com
# segfault, e em CI o teste ficaria esperando teclado. A troca acontece ANTES
# de importar o pacote, para todo `from prompt_toolkit import PromptSession`
# receber o guarda. Quem passa `input=`/`output=` (teste do `_ask` com pipe) ou
# troca o PromptSession por um falso continua funcionando como antes.
try:
    import prompt_toolkit as _pt

    _PromptSessionReal = _pt.PromptSession

    def _prompt_session_guardado(*args, **kwargs):
        if kwargs.get("input") is None and kwargs.get("output") is None:
            raise AssertionError(
                "PromptSession() abriria o terminal real dentro de um teste "
                "(segfault no a-Shell). Troque-o por um falso com "
                "monkeypatch.setattr(modulo, 'PromptSession', ...) ou passe "
                "input=/output= de pipe."
            )
        return _PromptSessionReal(*args, **kwargs)

    _pt.PromptSession = _prompt_session_guardado  # type: ignore[assignment]
except ImportError:  # sem prompt_toolkit nao ha o que guardar
    pass

# Garante que o pacote do repositorio ganha do que estiver instalado no
# sistema -- senao o teste pode validar uma versao antiga sem avisar.
RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

# NOTA: O mock do cryptography foi REMOVIDO. Em builds recentes do a-Shell
# (iOS/iPadOS), o pacote cryptography funciona corretamente porque vem
# pre-compilado. O mock foi criado para contornar builds antigas onde o
# cryptography nao funcionava, mas ele quebra os testes de criptografia real
# (TestDeriveSessionKey e TestUnwrapTrackKey) que dependem do cryptography
# verdadeiro. Se em algum ambiente o cryptography realmente falhar, a solucao
# correta e' usar skips condicionais nesses testes especificos, nao mockar
# o pacote inteiro.

import pytest  # noqa: E402

# Mobile (a-Shell/iOS) e alguns runners tem um ulimit de file descriptors
# bem mais baixo que desktop Linux comum (as vezes bem abaixo de 1024).
try:
    import resource

    _soft, _hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if _hard != resource.RLIM_INFINITY and _soft < _hard:
        resource.setrlimit(resource.RLIMIT_NOFILE, (_hard, _hard))
    elif _hard == resource.RLIM_INFINITY and _soft < 4096:
        resource.setrlimit(resource.RLIMIT_NOFILE, (4096, _hard))
except (ImportError, ValueError, OSError):
    pass


@pytest.fixture
def dir_config_temp():
    """Diretorio de configuracao isolado desta sessao de testes."""
    return _TMP


@pytest.fixture
def home_nao_ios(monkeypatch):
    """Deixa testes de expansão de HOME independentes do container do runner."""
    from qobuz_dl import paths

    monkeypatch.setattr(paths, "_MARCA_CONTAINER_IOS", "__qobuz_test_home_desktop__")


@pytest.fixture
def ambiente_isolado():
    """`os.environ` pronto para passar a um subprocesso do programa."""
    return dict(
        os.environ,
        CONFIG_DIR=str(_TMP),
        NO_COLOR="1",
        COLUMNS="80",
    )


@pytest.fixture
def sem_binarios(monkeypatch):
    """Simula um sistema sem ffmpeg e sem fpcalc no PATH."""
    from qobuz_dl import utils
    from qobuz_dl.auxiliares import ffmpeg as _ffmpeg

    utils._BINARIOS_CHECADOS.clear()
    _ffmpeg.definir_local_explicito(None)
    _ffmpeg.limpar_caches()
    monkeypatch.delenv("FFMPEG_LOCATION", raising=False)
    monkeypatch.delenv("QOBUZ_FFMPEG_LOCATION", raising=False)
    monkeypatch.setenv("PATH", "")
    monkeypatch.delenv("APPDIR", raising=False)
    monkeypatch.setattr(utils, "_DIRS_EXTRA", [])
    yield
    utils._BINARIOS_CHECADOS.clear()
    _ffmpeg.limpar_caches()


@pytest.fixture(autouse=True)
def _restaura_logging_do_ui():
    """Desfaz o `ui.install_logging()` feito por um teste.

    `install_logging` troca os handlers do logger raiz pelo TqdmLoggingHandler,
    que manda todo warning para `ui.emit_always`. Se o handler vazar para os
    testes seguintes, qualquer `logger.warning` do codigo cai no meio da saida
    que eles capturam (ex.: um aviso antes do JSON). So mexe no que o ui criou,
    sem tocar nos handlers do proprio pytest.
    """
    root = logging.getLogger()
    nivel = root.level
    ruidosos = ("httpx", "httpcore", "urllib3", "asyncio", "PIL")
    niveis = {nome: logging.getLogger(nome).level for nome in ruidosos}
    filelock_logger = logging.getLogger("filelock")
    nivel_filelock = filelock_logger.level
    # O filelock 4.x emite detalhes de lock em DEBUG; não devem entrar na
    # saída capturada da CLI quando outro teste deixou o root em DEBUG.
    filelock_logger.setLevel(logging.WARNING)
    try:
        yield
    finally:
        ui = sys.modules.get("qobuz_dl.ui")
        if ui is not None:
            for handler in list(root.handlers):
                if isinstance(handler, ui.TqdmLoggingHandler):
                    root.removeHandler(handler)
        root.setLevel(nivel)
        for nome, valor in niveis.items():
            logging.getLogger(nome).setLevel(valor)
        filelock_logger.setLevel(nivel_filelock)


@pytest.fixture(autouse=True)
def _estado_do_ui_limpo():
    """Zera `ui.estado` antes de cada teste (cor e unicode são redetectados).

    `ui.estado.unicode_enabled` é detectado uma vez e fica em cache. Um teste que
    o deixe em False (ou que chame o ui com um stdout sem UTF-8) e não restaure faz
    os seguintes receberem bordas ASCII ("+-|") no lugar de "╭│├". Com o
    pytest-randomly a ordem muda a cada execução, então o problema aparecia só em
    algumas rodadas.

    Troca na mão, sem pedir o fixture `monkeypatch` (veja o motivo em
    `_terminal_nao_interativo`). Só age se o teste já importou o ui.
    """
    ui = sys.modules.get("qobuz_dl.ui")
    if ui is not None:
        ui.redefinir_estado()
    yield


@pytest.fixture(autouse=True)
def _terminal_nao_interativo():
    """`library_cmd._interactive()` dá False por padrão nos testes.

    No a-Shell `isatty()` pode ser True mesmo com a saida capturada, e o codigo
    entraria nos menus que perguntam algo. Os testes dos menus ligam de novo com
    `monkeypatch.setattr(lc, "_interactive", lambda: True)`.

    Troca na mao, sem o fixture `monkeypatch`: pedi-lo aqui antecipa o setup do
    `monkeypatch` de todos os testes e muda a ordem de teardown em relacao aos
    fixtures autouse dos modulos (um deles chegou a limpar um cache depois de o
    teste ja ter desfeito o seu patch).
    """
    modulo = sys.modules.get("qobuz_dl.library_cmd")
    if modulo is None:
        yield
        return
    original = modulo._interactive
    modulo._interactive = lambda: False
    try:
        yield
    finally:
        modulo._interactive = original


@pytest.fixture(autouse=True)
def _restaura_estado_do_ui():
    """Devolve `ui.estado` ao que era antes do teste, passe o que passar.

    `ui.unicode_enabled()` e `ui.color_enabled()` sao detectados na PRIMEIRA
    chamada e ficam guardados em `ui.estado`. Se essa primeira chamada cair
    num teste que troca o `sys.stdout` por um `io.StringIO()` (sem encoding),
    o cache vira "sem Unicode" e vaza para o resto da sessao: todo painel
    passa a sair em ASCII (`+- ... -+`) e os testes que esperam `╭─ ... ─╮`
    falham. Como o pytest-randomly muda a ordem a cada execucao, a falha
    aparecia e sumia sem motivo aparente.

    Aqui o estado e' fotografado antes e restaurado depois de cada teste.
    Nao pede o fixture `monkeypatch` (ver a nota do fixture de baixo); o
    teardown roda depois do dos fixtures do proprio teste, entao o que eles
    desfazem ja' voltou ao lugar quando este restaura.
    """
    import dataclasses

    ui = sys.modules.get("qobuz_dl.ui")
    antes = dataclasses.asdict(ui.estado) if ui is not None else None
    yield
    ui = sys.modules.get("qobuz_dl.ui")
    if ui is None:
        return
    if antes is None:
        # O teste foi o primeiro a importar o ui: o estado de antes era o
        # padrao de fabrica.
        ui.redefinir_estado()
        return
    for nome, valor in antes.items():
        setattr(ui.estado, nome, valor)


# --- Vigia de demora + Atalho isolados entre testes ---------------------------
# O vigia de demora é um global do processo (`vigia_padrao()`): um teste que
# configura quiet/Atalho/JSON/`ativo=False` (direto ou via CLI com
# `--quiet`/`--json`/`--atalho`) e não restaura faz o seguinte herdar a
# superfície errada -- ex.: `postfix_sem_dados(100.0, agora=112.0)` devolvendo
# "" em vez de "sem dados há 12s". Com o pytest-randomly a ordem muda a cada
# execução, então a falha aparecia só em algumas rodadas (erro real no
# tidal pós-PR #160; paridade com o ultra-core PR #64). O mesmo vale para os
# globais vizinhos da mesma superfície: assinantes/destino de `events`,
# `atalho._ATIVO`, o anel de `progresso_bytes` e o motivo `fila._ultimo_erro`.
_VARIAVEIS_DEMORA_ATALHO = (
    "QOBUZ_DL_DEMORA",
    "ULTRA_CORE_DEMORA",
    "QOBUZ_DL_ATALHO",
)


def _reiniciar_globais_demora_atalho() -> None:
    """Volta vigia/Atalho/eventos/motivo ao padrão de fábrica.

    Só age nos módulos já importados (não força import em teste que não usa
    a superfície); quem importa durante o teste é limpo no teardown.
    """
    demora = sys.modules.get("qobuz_dl.auxiliares.demora")
    if demora is not None:
        demora.reiniciar_demora_para_testes()
    events = sys.modules.get("qobuz_dl.auxiliares.events")
    if events is not None:
        events.reiniciar()
    atalho = sys.modules.get("qobuz_dl.auxiliares.atalho")
    if atalho is not None:
        atalho._ATIVO = None
    progresso = sys.modules.get("qobuz_dl.ui.progresso_bytes")
    if progresso is not None:
        progresso.reiniciar()
    fila = sys.modules.get("qobuz_dl.auxiliares.fila")
    if fila is not None:
        fila._ultimo_erro.clear()


def _isolamento_demora_atalho():
    """Contexto do isolamento (gerador; a fixture abaixo é quem o usa).

    Separado da fixture para o teste de regressão exercitar setup e
    teardown direto, sem depender da ordem da suíte.
    """
    guardadas = {nome: os.environ.pop(nome, None) for nome in _VARIAVEIS_DEMORA_ATALHO}
    _reiniciar_globais_demora_atalho()
    try:
        yield
    finally:
        _reiniciar_globais_demora_atalho()
        for nome, valor in guardadas.items():
            if valor is None:
                os.environ.pop(nome, None)
            else:
                os.environ[nome] = valor


@pytest.fixture(autouse=True)
def _demora_e_atalho_isolados():
    """Cada teste começa (e termina) com o vigia de demora no padrão.

    As variáveis reais de demora/Atalho do ambiente de quem roda a suíte
    também ficam fora: `QOBUZ_DL_DEMORA=off` no shell não pode desligar o
    vigia dos testes. Quem testa o ambiente usa `monkeypatch.setenv`
    dentro do teste (restaurado antes deste teardown). Sem pedir o
    fixture `monkeypatch` (ver a nota em `_terminal_nao_interativo`).
    """
    yield from _isolamento_demora_atalho()


# --- Terminal limpo + vigia de travamento ------------------------------------
# (adicionado por aplicar_correcao_travamento.py)
import faulthandler  # noqa: E402


def _devolver_terminal_ao_normal() -> None:
    """Escreve ESC[0m no terminal de verdade.

    Alguns testes ligam a cor e imprimem negrito (ESC[1m) sem o reset. Com a
    captura do pytest desligada (-s) ou no a-Shell, isso vai direto ao terminal
    e o negrito fica preso ate o fim. O reset aqui nao afeta a saida capturada.
    """
    for fluxo in (sys.__stdout__, sys.__stderr__):
        try:
            if fluxo is not None and fluxo.isatty():
                fluxo.write("\033[0m")
                fluxo.flush()
        except Exception:  # noqa: BLE001 - nunca derrubar um teste por causa disto
            pass


@pytest.fixture(autouse=True)
def _terminal_sem_negrito_preso():
    yield
    _devolver_terminal_ao_normal()


_ARQ_TRAVAMENTO = None


def _arquivo_de_travamento():
    """Abre (uma vez) travamento.txt na raiz do projeto."""
    global _ARQ_TRAVAMENTO
    if _ARQ_TRAVAMENTO is None:
        _ARQ_TRAVAMENTO = open(  # noqa: SIM115 - fica aberto a sessao toda
            Path(__file__).resolve().parent.parent / "travamento.txt",
            "w",
            encoding="utf-8",
        )
    return _ARQ_TRAVAMENTO


@pytest.fixture(autouse=True)
def _vigia_de_travamento(request):
    """Se um teste passar de QDL_TESTE_LIMITE_S (padrao 30 s), grava a pilha.

    A pilha de TODAS as threads vai para `travamento.txt` (na raiz do projeto),
    com o nome do teste no topo. Nao mata o teste. 0 desliga.
    """
    try:
        limite = float(os.environ.get("QDL_TESTE_LIMITE_S", "30"))
    except ValueError:
        limite = 30.0
    armado = False
    if limite > 0:
        try:
            arq = _arquivo_de_travamento()
            arq.seek(0)
            arq.truncate()
            arq.write(
                f"TESTE: {request.node.nodeid}\n(fase: setup/chamada, "
                f"limite {limite:g}s)\n\n"
            )
            arq.flush()
            faulthandler.dump_traceback_later(limite, repeat=False, file=arq)
            armado = True
        except Exception:  # noqa: BLE001
            armado = False
    yield
    if armado:
        faulthandler.cancel_dump_traceback_later()


def pytest_runtest_logreport(report):
    """No GitHub Actions, cada falha vira anotação com o nome do teste.

    O log do job nem sempre é legível fora da aba Actions (e o resumo do
    workflow só traz o fim do log); a anotação deixa o nome exato do
    teste que falhou visível na página da execução, em qualquer SO.
    """
    if not report.failed or os.environ.get("GITHUB_ACTIONS") != "true":
        return
    detalhe = ""
    if report.longrepr is not None:
        linhas = str(report.longrepr).strip().splitlines()
        if linhas:
            detalhe = " -- " + linhas[-1][:300]
    mensagem = f"{report.nodeid}{detalhe}"
    mensagem = mensagem.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"::error title=Teste falhou::{mensagem}", flush=True)
    # O workflow redireciona a saída do pytest para um log, então o
    # ::error acima não vira anotação: o nome também vai para o step
    # summary, que a página da execução mostra sem precisar do log.
    resumo = os.environ.get("GITHUB_STEP_SUMMARY")
    if resumo:
        try:
            with open(resumo, "a", encoding="utf-8") as arquivo:
                arquivo.write(f"- ❌ `{report.nodeid}`{detalhe}\n")
        except OSError:
            pass


def pytest_unconfigure(config):
    global _ARQ_TRAVAMENTO
    if _ARQ_TRAVAMENTO is not None:
        try:
            faulthandler.cancel_dump_traceback_later()
            _ARQ_TRAVAMENTO.close()
        except Exception:  # noqa: BLE001
            pass
        _ARQ_TRAVAMENTO = None
    _devolver_terminal_ao_normal()


# --- Nenhum teste pode encerrar o processo do pytest -------------------------
# (adicionado por aplicar_melhorias_testes_e_readme.py)
@pytest.fixture(autouse=True)
def _sem_saida_forcada():
    """Impede o vigia do modo Atalho de chamar os._exit() dentro da suite.

    `atalho.encerrar()` arma um `threading.Timer` que, depois de 15 s, encerra
    o processo a' forca. Os testes de test_atalho.py passam `{}` como ambiente e
    `limite_do_ambiente({})` devolve 420 s (ignora o QOBUZ_DL_ATALHO_LIMITE_S=0
    do conftest): o Timer fica pendente e dispara em OUTRO teste, matando o
    pytest sem resumo. Aqui `armar_saida` sem `forcar` explicito ganha um
    `forcar` que nao faz nada, e `forcar_saida` (usada pelo Vigia) tambem.
    """
    from qobuz_dl import vigia

    original = vigia.armar_saida

    def armar_saida_segura(codigo=0, graca=vigia.GRACA_SAIDA_S, forcar=None):
        if forcar is None:

            def forcar(_codigo):
                return None

        return original(codigo, graca, forcar)

    # MonkeyPatch proprio: ver o comentario em `_sem_os_system`.
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(vigia, "armar_saida", armar_saida_segura)
        mp.setattr(vigia, "forcar_saida", lambda *a, **k: None)
        yield


# --- Nenhum teste roda comando de shell de verdade ---------------------------
# (adicionado por aplicar_correcao_os_system_ashell.py)
@pytest.fixture(autouse=True)
def _sem_os_system():
    """Troca `os.system` por um falso que devolve 0 em todos os testes.

    No a-Shell (sys.platform == "ios") o Atalho e o `_partida` usam
    `os.system("progress ... >/dev/null 2>&1")`, e ali o os.system roda o
    comando DENTRO do processo do pytest, redirecionando e fechando
    stdout/stderr: a captura perde os descritores e tudo falha com
    `OSError: [Errno 9] Bad file descriptor`. O `atalho.preparar()` chama o
    `progress` antes de o teste trocar o executor, entao a troca tem que ser
    global. Quem quiser observar o comando faz monkeypatch por cima (ex.:
    tests/unit/test_artist_review.py).
    """
    # MonkeyPatch proprio (e nao o fixture `monkeypatch`): o compartilhado seria
    # criado ANTES dos autouse dos modulos e desfeito DEPOIS, invertendo a
    # ordem de teardown (quebrava test_http_download_ssl.py).
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(os, "system", lambda comando: 0)
        yield


# --- Marcadores por pasta ----------------------------------------------------
# (adicionado por aplicar_organizacao_config_e_testes.py)
_MARCADOR_POR_PASTA = {
    "unit": "unit",
    "ui": "ui",
    "network": "network",
    "regression": "regression",
    "lyrics": "lyrics",
}


def pytest_collection_modifyitems(config, items):
    """Aplica unit/ui/network/regression/lyrics pela PASTA do teste.

    Antes so' os arquivos com `pytestmark` tinham marcador, entao `-m ui` pegava
    4 dos 11 arquivos de tests/ui. Arquivos `test_lyrics*.py` tambem ganham `lyrics`.
    """
    for item in items:
        caminho = os.path.normpath(str(getattr(item, "path", None) or item.fspath))
        partes = caminho.split(os.sep)
        marcas = {
            _MARCADOR_POR_PASTA[p] for p in partes[:-1] if p in _MARCADOR_POR_PASTA
        }
        if partes[-1].startswith("test_lyrics"):
            marcas.add("lyrics")
        for marca in sorted(marcas):
            if item.get_closest_marker(marca) is None:
                item.add_marker(getattr(pytest.mark, marca))


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    """No GitHub Actions, cada falha vira annotation pública do job.

    O log completo exige login; sem isto, quem lê o CI de fora só vê
    "3 errors" e não sabe quais testes falharam no Windows/macOS.
    """
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    for relatorio in terminalreporter.stats.get(
        "failed", []
    ) + terminalreporter.stats.get("error", []):
        detalhe = str(getattr(relatorio, "longrepr", ""))[-1500:]
        mensagem = f"{relatorio.nodeid}\n{detalhe}"
        mensagem = (
            mensagem.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        )
        terminalreporter.write_line(f"::error title=pytest::{mensagem}")


@pytest.fixture(autouse=True)
def _ffmpeg_sem_vazamento():
    """ffmpeg_location registrado e caches de descoberta/sonda são
    estado global do processo: nenhum teste pode contaminar o próximo."""
    yield
    try:
        from qobuz_dl.auxiliares import ffmpeg as _ffmpeg

        _ffmpeg.definir_local_explicito(None)
        _ffmpeg.limpar_caches()
    except Exception:
        pass
