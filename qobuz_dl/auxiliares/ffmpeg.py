"""Descoberta, sonda e execução seguras do ffmpeg (ponte/reserva local).

O ultra-core publicado (pin ``>=0.9.1,<0.10``) ainda não tem API de
ffmpeg; quando ``ultra_core.ffmpeg`` existir e expuser
``resolver_ffmpeg``/``encontrar_ffmpeg``, esta ponte delega a
descoberta a ele (validando o retorno e caindo para a reserva local
em qualquer falha). Sem o módulo do núcleo, vale a implementação
local completa abaixo -- é ela que roda hoje e a que os testes cobrem.

Regras (auditoria de 2026-12-24):

* Ordem: explícito (parâmetro > ``--ffmpeg-location`` registrado >
  ``QOBUZ_FFMPEG_LOCATION``/``FFMPEG_LOCATION`` > ``ffmpeg_location``
  do config.ini) > PATH sanitizado > ``$APPDIR/bin`` (a-Shell).
  Explícito inválido NÃO cai em silêncio para outro ffmpeg: devolve
  erro claro (estilo yt-dlp), porque quem apontou um caminho precisa
  saber que ele não serve. Explícito aceita pasta ou arquivo
  (``ffmpeg``/``ffprobe``, com ou sem extensão do Windows), com
  expansão de ``~`` e de variáveis de ambiente.
* PATH sanitizado: entradas vazias, relativas, ``.`` e a própria
  pasta atual são ignoradas -- nunca se executa um ``ffmpeg`` (nem
  ``./bin/ffmpeg``) que apareceu na pasta onde o programa foi aberto.
  ``$APPDIR`` só vale absoluto e definido (sem ele, nada de ``bin``
  relativo ao cwd). A varredura é manual (sem ``shutil.which``, que
  no Windows/Python 3.10 antepõe o cwd mesmo com ``path=``). No
  Windows só ``.exe``/``.com`` valem: wrapper ``.bat``/``.cmd`` é
  recusado (rodaria via ``cmd.exe``, com injeção por nome de arquivo
  e kill que não alcança o filho).
* ``~/Documents/bin/ffmpeg.wasm`` (a-Shell) é invisível ao Python:
  nunca é executado daqui. Se ele existe, o aviso diz isso; havendo
  ffmpeg nativo, o nativo tem prioridade e o wasm é ignorado.
* Sonda com cache (versão + muxers/demuxers/filtros/encoders),
  chaveada por caminho+mtime+tamanho, com timeout e kill.
* Erro de execução/feature/timeout nunca vira "arquivo corrompido":
  :func:`classificar_falha` separa as causas e quem verifica
  integridade devolve "não verificado" nesses casos.
* stderr sempre com teto (cauda de 64 KiB) e ``-nostdin``/stdin
  fechado em toda execução; remux assíncrono mata o processo em
  timeout e em cancelamento.
"""

from __future__ import annotations

import asyncio
import configparser
import importlib
import logging
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

logger = logging.getLogger(__name__)

# Teto do stderr guardado/exibido: um ffmpeg tagarela (ou arquivo
# muito corrompido) não pode encher a memória nem a mensagem de erro.
TETO_STDERR = 64 * 1024
_TIMEOUT_SONDA = 5.0
_TIMEOUT_REMUX = 600.0

# Ponte opcional para o núcleo: só delega se a API esperada existir.
# Importar por importlib (não ``from ... import`` + ``= None``) evita
# que o mypy trate o nome como sempre presente (mesmo padrão de
# configuracao/paths.py).
_resolver_nucleo: Any = None
try:
    _modulo_nucleo = importlib.import_module("ultra_core.ffmpeg")
    _resolver_nucleo = getattr(_modulo_nucleo, "resolver_ffmpeg", None) or getattr(
        _modulo_nucleo, "encontrar_ffmpeg", None
    )
    if not callable(_resolver_nucleo):
        _resolver_nucleo = None
except Exception:  # núcleo publicado ainda sem ultra_core.ffmpeg
    _resolver_nucleo = None

TEM_FFMPEG_NUCLEO = _resolver_nucleo is not None


class ErroFFmpeg(Exception):
    """Falha do ffmpeg com causa classificada (nunca "corrompido").

    ``tipo``: ``ausente`` | ``explicito_invalido`` | ``execucao`` |
    ``feature`` | ``timeout`` | ``remux``.
    """

    def __init__(self, tipo: str, mensagem: str, stderr: str = "") -> None:
        super().__init__(mensagem)
        self.tipo = tipo
        self.mensagem = mensagem
        self.stderr = _cauda(stderr)


@dataclass(frozen=True)
class InfoFFmpeg:
    """Resultado da descoberta (sem executar nada)."""

    caminho: Optional[str]
    origem: str = "ausente"  # explicito|path|appdir|nucleo|ausente
    explicito: Optional[str] = None
    erro: Optional[str] = None
    avisos: tuple[str, ...] = ()
    wasm: Optional[str] = None


@dataclass(frozen=True)
class SondaFFmpeg:
    """Versão e features de um ffmpeg concreto (com cache)."""

    caminho: str
    versao: Optional[str] = None
    features: frozenset[str] = field(default_factory=frozenset)
    erro: Optional[str] = None

    def tem(self, feature: str) -> bool:
        return feature in self.features


def _cauda(texto: str | bytes | None, teto: int = TETO_STDERR) -> str:
    if not texto:
        return ""
    if isinstance(texto, bytes):
        texto = texto[-teto:].decode("utf-8", errors="replace")
    elif len(texto) > teto:
        texto = texto[-teto:]
    return texto


# ---------------------------------------------------------------------------
# Explícito registrado (flag --ffmpeg-location) e config.ini
# ---------------------------------------------------------------------------
_explicito_registrado: Optional[str] = None  # --ffmpeg-location (flag)
_explicito_config: Optional[str] = None  # settings/config (abaixo do env)
_cache_resolucao: dict[Any, InfoFFmpeg] = {}
_cache_sonda: dict[Any, SondaFFmpeg] = {}


def definir_local_explicito(valor: Optional[str], *, origem: str = "flag") -> None:
    """Registra um ffmpeg_location explícito (ou limpa os dois).

    ``origem="flag"`` (``--ffmpeg-location``) manda em tudo;
    ``origem="config"`` (settings/config.ini) fica abaixo das
    variáveis de ambiente -- a ordem documentada é flag > env >
    config, venha o valor de onde vier.
    """
    global _explicito_registrado, _explicito_config
    novo = (valor or "").strip() or None
    if novo is None:
        mudou = _explicito_registrado is not None or _explicito_config is not None
        _explicito_registrado = None
        _explicito_config = None
    elif origem == "config":
        mudou = novo != _explicito_config
        _explicito_config = novo
    else:
        mudou = novo != _explicito_registrado
        _explicito_registrado = novo
    if mudou:
        limpar_caches()
        # O cache por nome de utils.encontrar_binario também vence:
        # sem isto, a checagem inicial memorizava o ffmpeg do env e
        # o remux usava outro caminho que o da verificação.
        utils_mod = sys.modules.get("qobuz_dl.auxiliares.utils")
        cache = getattr(utils_mod, "_BINARIOS_CHECADOS", None)
        if isinstance(cache, dict):
            cache.clear()


def limpar_caches() -> None:
    _cache_resolucao.clear()
    _cache_sonda.clear()


def _local_do_config() -> Optional[str]:
    """``ffmpeg_location`` do config.ini do perfil ativo (leitura leve).

    Mesma resolução de pasta de ``utils.get_config_paths`` sem importar
    utils (que importa daqui): CONFIG_DIR/QOBUZ_DL_IOS_HOME, container
    do a-Shell ou platformdirs, subpasta do perfil.
    """
    try:
        config_dir = os.environ.get("CONFIG_DIR") or os.environ.get("QOBUZ_DL_IOS_HOME")
        if not config_dir:
            home = os.environ.get("HOME", "")
            if "Containers/Data/Application" in home:
                config_dir = os.path.join(home, "Documents")
            else:
                import platformdirs

                config_dir = platformdirs.user_config_dir()
        from qobuz_dl.configuracao import perfil

        config_file = os.path.join(
            perfil.subpasta(os.path.join(config_dir, "qobuz-dl")), "config.ini"
        )
        if not os.path.isfile(config_file):
            return None
        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read(config_file, encoding="utf-8")
        section = "qobuz" if cfg.has_section("qobuz") else "DEFAULT"
        valor = cfg.get(section, "ffmpeg_location", fallback="").strip()
        return valor or None
    except Exception:  # config quebrado não pode derrubar a descoberta
        logger.debug("ffmpeg_location do config ilegível", exc_info=True)
        return None


def _explicito_efetivo(explicito: Optional[str]) -> Optional[str]:
    if explicito is not None:
        return explicito.strip() or None
    if _explicito_registrado:
        return _explicito_registrado
    for env in ("QOBUZ_FFMPEG_LOCATION", "FFMPEG_LOCATION"):
        valor = os.environ.get(env, "").strip()
        if valor:
            return valor
    if _explicito_config:
        return _explicito_config
    return _local_do_config()


# ---------------------------------------------------------------------------
# Candidatos e PATH seguro
# ---------------------------------------------------------------------------
def _eh_windows() -> bool:
    return os.name == "nt" or sys.platform.startswith("win")


def _nomes_candidatos(nome: str) -> list[str]:
    """Nomes a tentar, em ordem de preferência.

    No Windows só ``.exe``/``.com``: ``.bat``/``.cmd`` (e demais
    scripts do PATHEXT) rodariam via ``cmd.exe`` -- injeção por nome
    de arquivo e kill sem alcançar o processo filho.
    """
    if not _eh_windows() or os.path.splitext(nome)[1]:
        return [nome]
    return [nome + ".exe", nome + ".com"]


def _path_sanitizado() -> str:
    """PATH sem cwd: fora vazios, relativos, ``.`` e a pasta atual."""
    try:
        cwd = os.path.realpath(os.getcwd())
    except OSError:
        cwd = ""
    entradas: list[str] = []
    for entrada in os.environ.get("PATH", "").split(os.pathsep):
        entrada = entrada.strip().strip('"')
        if not entrada or entrada == "." or not os.path.isabs(entrada):
            continue
        if cwd and os.path.realpath(entrada) == cwd:
            continue
        if entrada not in entradas:
            entradas.append(entrada)
    return os.pathsep.join(entradas)


def _which_seguro(nome: str, path: Optional[str] = None) -> Optional[str]:
    """Varredura manual só em pastas absolutas e fora do cwd.

    Sem ``shutil.which``: no Windows/Python 3.10 ele antepõe a pasta
    atual mesmo recebendo ``path=``, e descartar essa resposta fazia
    o resolvedor pular o executável legítimo do PATH.
    """
    busca = _path_sanitizado() if path is None else path
    if not busca:
        return None
    pastas = [
        pasta for pasta in busca.split(os.pathsep) if pasta and os.path.isabs(pasta)
    ]
    for candidato in _nomes_candidatos(nome):
        for pasta in pastas:
            achado = os.path.join(pasta, candidato)
            if achado.lower().endswith(".wasm"):
                continue
            if os.path.isfile(achado) and (_eh_windows() or os.access(achado, os.X_OK)):
                return achado
    return None


def _executavel(caminho: str) -> bool:
    return (
        os.path.isfile(caminho)
        and not caminho.lower().endswith(".wasm")
        and os.access(caminho, os.X_OK)
    )


def _resolver_explicito(valor: str) -> tuple[Optional[str], Optional[str]]:
    """(caminho, erro) de um ffmpeg_location estilo yt-dlp."""
    expandido = os.path.expandvars(os.path.expanduser(valor.strip().strip('"')))
    if expandido.lower().endswith((".bat", ".cmd")):
        return None, (
            f"ffmpeg_location aponta para um wrapper batch ({expandido}), "
            "recusado por segurança (cmd.exe); aponte para o ffmpeg.exe"
        )
    if expandido.lower().endswith(".wasm"):
        return None, (
            f"ffmpeg_location aponta para um .wasm ({expandido}), que o "
            "Python não executa; aponte para o ffmpeg nativo (pasta ou arquivo)"
        )
    absoluto = os.path.abspath(expandido)
    if os.path.isdir(absoluto):
        achado = _which_seguro("ffmpeg", path=absoluto)
        if achado:
            return achado, None
        if any(
            os.path.isfile(os.path.join(absoluto, nome))
            for nome in ("ffmpeg.bat", "ffmpeg.cmd")
        ):
            return None, (
                f"ffmpeg_location: em {absoluto} só há wrapper "
                "ffmpeg.bat/.cmd, recusado por segurança (cmd.exe); "
                "aponte para a pasta do ffmpeg.exe"
            )
        return None, f"ffmpeg_location: nenhum ffmpeg executável em {absoluto}"
    if os.path.isfile(absoluto):
        base = os.path.splitext(os.path.basename(absoluto))[0].lower()
        if base == "ffprobe":
            # yt-dlp aceita apontar p/ o ffprobe: vale o ffmpeg irmão.
            irmao = _which_seguro("ffmpeg", path=os.path.dirname(absoluto))
            if irmao:
                return irmao, None
            return None, (
                f"ffmpeg_location aponta para o ffprobe ({absoluto}), mas "
                "não há ffmpeg executável na mesma pasta"
            )
        if base != "ffmpeg":
            return None, (
                f"ffmpeg_location: {absoluto} não é um ffmpeg "
                "(esperado pasta, arquivo ffmpeg ou ffprobe)"
            )
        if _executavel(absoluto) or _eh_windows():
            return absoluto, None
        return None, f"ffmpeg_location: {absoluto} não é executável"
    return None, f"ffmpeg_location não existe: {absoluto}"


def _wasm_documents() -> Optional[str]:
    """``~/Documents/bin/ffmpeg.wasm`` do a-Shell, se existir."""
    candidatos = []
    home = os.path.expanduser("~")
    if home and home != "~":
        candidatos.append(os.path.join(home, "Documents", "bin", "ffmpeg.wasm"))
    documentos = os.environ.get("HOME", "")
    if documentos:
        candidatos.append(os.path.join(documentos, "Documents", "bin", "ffmpeg.wasm"))
    for candidato in candidatos:
        if os.path.isfile(candidato):
            return candidato
    return None


def _aviso_wasm(wasm: str, tem_nativo: bool) -> str:
    if tem_nativo:
        return (
            f"ffmpeg.wasm em {wasm} ignorado: o Python não o executa; "
            "vale o ffmpeg nativo encontrado"
        )
    return (
        f"só há ffmpeg.wasm em {wasm}, que o Python não executa; "
        "use o ffmpeg nativo do a-Shell ($APPDIR/bin) ou aponte "
        "ffmpeg_location para um ffmpeg nativo"
    )


def _dirs_appdir(dirs_extra: Optional[Sequence[str]]) -> list[str]:
    dirs: list[str] = []
    appdir = os.environ.get("APPDIR", "").strip()
    if appdir and os.path.isabs(appdir):
        dirs.append(os.path.join(appdir, "bin"))
    for extra in dirs_extra or ():
        # Legado (_DIRS_EXTRA de utils): só pasta absoluta existente;
        # "bin" relativo ao cwd nunca entra.
        if extra and os.path.isabs(extra) and os.path.isdir(extra):
            if extra not in dirs:
                dirs.append(extra)
    return dirs


def resolver_ffmpeg(
    explicito: Optional[str] = None,
    *,
    dirs_extra: Optional[Sequence[str]] = None,
    usar_cache: bool = True,
) -> InfoFFmpeg:
    """Descobre o ffmpeg sem executá-lo (ver regras no topo do módulo)."""
    valor_explicito = _explicito_efetivo(explicito)
    chave = (
        valor_explicito,
        tuple(dirs_extra or ()),
        os.environ.get("PATH", ""),
        os.environ.get("APPDIR", ""),
        os.environ.get("PATHEXT", ""),
    )
    if usar_cache and chave in _cache_resolucao:
        return _cache_resolucao[chave]

    wasm = _wasm_documents()
    info: InfoFFmpeg
    if valor_explicito:
        caminho, erro = _resolver_explicito(valor_explicito)
        avisos = (_aviso_wasm(wasm, bool(caminho)),) if wasm else ()
        info = InfoFFmpeg(
            caminho=caminho,
            origem="explicito" if caminho else "ausente",
            explicito=valor_explicito,
            erro=erro,
            avisos=avisos,
            wasm=wasm,
        )
    else:
        caminho = None
        origem = "ausente"
        if _resolver_nucleo is not None:
            try:
                do_nucleo = _resolver_nucleo()
                if isinstance(do_nucleo, str) and _executavel(do_nucleo):
                    caminho, origem = do_nucleo, "nucleo"
            except Exception:
                logger.debug("ultra_core.ffmpeg falhou; reserva local", exc_info=True)
        if not caminho:
            caminho = _which_seguro("ffmpeg")
            origem = "path" if caminho else "ausente"
        if not caminho:
            for pasta in _dirs_appdir(dirs_extra):
                caminho = _which_seguro("ffmpeg", path=pasta)
                if caminho:
                    origem = "appdir"
                    break
        avisos = (_aviso_wasm(wasm, bool(caminho)),) if wasm else ()
        info = InfoFFmpeg(caminho=caminho, origem=origem, avisos=avisos, wasm=wasm)
    if usar_cache:
        _cache_resolucao[chave] = info
    return info


def encontrar_ffmpeg(
    explicito: Optional[str] = None,
    *,
    dirs_extra: Optional[Sequence[str]] = None,
) -> Optional[str]:
    return resolver_ffmpeg(explicito, dirs_extra=dirs_extra).caminho


def encontrar_ffprobe(
    explicito: Optional[str] = None,
    *,
    dirs_extra: Optional[Sequence[str]] = None,
) -> Optional[str]:
    """ffprobe irmão do ffmpeg resolvido (ou no PATH/$APPDIR).

    Informativo: nenhum código do programa usa ffprobe; o doctor só
    o mostra, sem cobrar.
    """
    info = resolver_ffmpeg(explicito, dirs_extra=dirs_extra)
    if info.caminho:
        irmao = _which_seguro("ffprobe", path=os.path.dirname(info.caminho))
        if irmao:
            return irmao
    achado = _which_seguro("ffprobe")
    if achado:
        return achado
    for pasta in _dirs_appdir(dirs_extra):
        achado = _which_seguro("ffprobe", path=pasta)
        if achado:
            return achado
    return None


def resolver_binario(
    nome: str, *, dirs_extra: Optional[Sequence[str]] = None
) -> Optional[str]:
    """Descoberta segura genérica (fpcalc etc.): PATH limpo + $APPDIR."""
    if nome == "ffmpeg":
        return encontrar_ffmpeg(dirs_extra=dirs_extra)
    if nome == "ffprobe":
        return encontrar_ffprobe(dirs_extra=dirs_extra)
    achado = _which_seguro(nome)
    if achado:
        return achado
    for pasta in _dirs_appdir(dirs_extra):
        achado = _which_seguro(nome, path=pasta)
        if achado:
            return achado
    return None


# ---------------------------------------------------------------------------
# Execução (argv em lista, -nostdin, teto de stderr, timeout/kill)
# ---------------------------------------------------------------------------
def argv_para(caminho: str, args: Sequence[str]) -> list[str]:
    """Argv completo em lista (nunca shell, nunca ``cmd.exe``).

    Wrapper ``.bat``/``.cmd`` nem chega aqui: a descoberta o recusa.
    """
    return [caminho, *args]


_MARCAS_FEATURE = (
    "unknown encoder",
    "unknown decoder",
    "unknown filter",
    "unknown muxer",
    "unknown demuxer",
    "unknown format",
    "unrecognized option",
    "option not found",
    "no such filter",
    "filter not found",
    "encoder not found",
    "requested output format",
)


def classificar_falha(stderr: str, returncode: Optional[int] = None) -> str:
    """``feature`` quando o ffmpeg não tem o recurso; senão ``execucao``."""
    texto = (stderr or "").lower()
    if any(marca in texto for marca in _MARCAS_FEATURE):
        return "feature"
    return "execucao"


def executar_sync(
    caminho: str,
    args: Sequence[str],
    *,
    timeout: float,
    capturar_stdout: bool = False,
) -> subprocess.CompletedProcess[str]:
    """Roda o ffmpeg síncrono; timeout/erro de execução viram ErroFFmpeg.

    ``subprocess.run`` mata o processo ao estourar o timeout. O
    stderr devolvido já vem com teto (cauda).
    """
    try:
        resultado = subprocess.run(
            argv_para(caminho, list(args)),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if capturar_stdout else subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise ErroFFmpeg(
            "timeout",
            f"ffmpeg excedeu o tempo limite de {timeout:g}s",
            _cauda(exc.stderr if isinstance(exc.stderr, (str, bytes)) else ""),
        ) from exc
    except OSError as exc:
        raise ErroFFmpeg(
            "execucao", f"não foi possível executar o ffmpeg ({caminho}): {exc}"
        ) from exc
    resultado.stderr = _cauda(resultado.stderr)
    # stdout sem teto: o metadata do ebur128 cresce com a duração da
    # faixa e truncar o prefixo falsearia volume/pico de faixa longa.
    # Quem chama decide o que guardar; o stderr é que tem teto.
    return resultado


# ---------------------------------------------------------------------------
# Sonda de versão/features (cache por caminho+mtime+tamanho)
# ---------------------------------------------------------------------------
def _parse_versao(saida: str) -> Optional[str]:
    achou = re.search(r"ffmpeg version\s+(\S+)", saida or "")
    return achou.group(1) if achou else None


def _parse_features(saidas: dict[str, str]) -> frozenset[str]:
    # Formatos variam por versão: ffmpeg novo lista "  E  flac" e
    # " .. ebur128"; o 4.4 lista "  E flac" e " ... ebur128". Os
    # parsers aceitam os dois (linhas de legenda têm "=" no nome).
    features: set[str] = set()
    for linha in (saidas.get("muxers") or "").splitlines():
        achou = re.match(r"\s*([DE]{1,2})\s+(\S+)\s", linha)
        if achou and achou.group(2) != "=":
            if "E" in achou.group(1):
                features.add(f"muxer:{achou.group(2)}")
            if "D" in achou.group(1):
                features.add(f"demuxer:{achou.group(2)}")
    for linha in (saidas.get("demuxers") or "").splitlines():
        achou = re.match(r"\s*D\s+(\S+)\s", linha)
        if achou and achou.group(1) != "=":
            # Nome composto: "mov,mp4,m4a,3gp,..." são vários demuxers.
            for nome in achou.group(1).split(","):
                if nome:
                    features.add(f"demuxer:{nome}")
    for linha in (saidas.get("filters") or "").splitlines():
        achou = re.match(r"\s*[TSC.]{2,3}\s+(\S+)\s", linha)
        if achou and achou.group(1) != "=":
            features.add(f"filter:{achou.group(1)}")
    for linha in (saidas.get("encoders") or "").splitlines():
        achou = re.match(r"\s*[VAS][.A-Z]{5}\s+(\S+)\s", linha)
        if achou and achou.group(1) != "=":
            features.add(f"encoder:{achou.group(1)}")
    return frozenset(features)


def sondar(
    caminho: Optional[str] = None,
    *,
    explicito: Optional[str] = None,
    timeout: float = _TIMEOUT_SONDA,
    usar_cache: bool = True,
) -> SondaFFmpeg:
    """Versão + features do ffmpeg (5 chamadas curtas, cacheadas)."""
    if caminho is None:
        info = resolver_ffmpeg(explicito)
        if not info.caminho:
            return SondaFFmpeg(
                caminho="",
                erro=info.erro or "ffmpeg não encontrado",
            )
        caminho = info.caminho
    try:
        stat = os.stat(caminho)
        chave: Any = (caminho, stat.st_mtime_ns, stat.st_size)
    except OSError:
        chave = (caminho, None, None)
    if usar_cache and chave in _cache_sonda:
        return _cache_sonda[chave]
    try:
        versao_bruta = executar_sync(
            caminho,
            ["-nostdin", "-hide_banner", "-version"],
            timeout=timeout,
            capturar_stdout=True,
        )
        saidas: dict[str, str] = {}
        for opcao in ("muxers", "demuxers", "filters", "encoders"):
            resultado = executar_sync(
                caminho,
                ["-nostdin", "-hide_banner", f"-{opcao}"],
                timeout=timeout,
                capturar_stdout=True,
            )
            saidas[opcao] = resultado.stdout or ""
        sonda = SondaFFmpeg(
            caminho=caminho,
            versao=_parse_versao(versao_bruta.stdout or ""),
            features=_parse_features(saidas),
        )
    except ErroFFmpeg as exc:
        sonda = SondaFFmpeg(caminho=caminho, erro=exc.mensagem)
    if usar_cache:
        _cache_sonda[chave] = sonda
    return sonda


def preflight(
    features: Sequence[str] = (),
    *,
    explicito: Optional[str] = None,
    dirs_extra: Optional[Sequence[str]] = None,
) -> tuple[InfoFFmpeg, SondaFFmpeg]:
    """Descoberta + sonda antes de gastar tempo/dados; levanta ErroFFmpeg."""
    info = resolver_ffmpeg(explicito, dirs_extra=dirs_extra)
    if not info.caminho:
        tipo = "explicito_invalido" if info.erro else "ausente"
        detalhe = info.erro or (
            "ffmpeg não encontrado (PATH sem a pasta atual e $APPDIR/bin "
            "conferidos); instale o ffmpeg ou aponte ffmpeg_location"
        )
        if info.avisos:
            detalhe = f"{detalhe}. {info.avisos[0]}"
        raise ErroFFmpeg(tipo, detalhe)
    sonda = sondar(info.caminho)
    if sonda.erro:
        raise ErroFFmpeg(
            "execucao",
            f"ffmpeg em {info.caminho} não respondeu à sonda: {sonda.erro}",
        )
    faltando = [f for f in features if not sonda.tem(f)]
    if faltando:
        raise ErroFFmpeg(
            "feature",
            f"ffmpeg em {info.caminho} (versão {sonda.versao or '?'}) sem "
            f"o recurso necessário: {', '.join(faltando)}; instale um "
            "ffmpeg completo ou aponte ffmpeg_location para outro",
        )
    return info, sonda


# ---------------------------------------------------------------------------
# Remux FLAC segmentado (assíncrono, timeout/kill no cancelamento)
# ---------------------------------------------------------------------------
async def _matar(processo: Any) -> None:
    matar = getattr(processo, "kill", None)
    if callable(matar):
        try:
            matar()
        except (ProcessLookupError, OSError):
            pass
    esperar = getattr(processo, "wait", None)
    if callable(esperar):
        try:
            await asyncio.wait_for(esperar(), timeout=10)
        except Exception:
            pass


async def remux_flac_async(
    origem: str,
    destino: str,
    *,
    timeout: float = _TIMEOUT_REMUX,
    explicito: Optional[str] = None,
    dirs_extra: Optional[Sequence[str]] = None,
    info: Optional[InfoFFmpeg] = None,
) -> None:
    """Remux ``-c:a copy`` p/ FLAC com preflight, timeout e kill.

    Levanta :class:`ErroFFmpeg` classificado; cancelamento mata o
    processo antes de propagar (nada de ffmpeg órfão segurando o
    arquivo temporário).
    """
    if info is None or not info.caminho:
        loop = asyncio.get_running_loop()
        info, _sonda = await loop.run_in_executor(
            None,
            lambda: preflight(
                ("muxer:flac",), explicito=explicito, dirs_extra=dirs_extra
            ),
        )
    assert info.caminho is not None
    args = [
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-i",
        origem,
        "-c:a",
        "copy",
        "-f",
        "flac",
        destino,
    ]
    try:
        processo = await asyncio.create_subprocess_exec(
            *argv_para(info.caminho, args),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as exc:
        raise ErroFFmpeg(
            "execucao",
            f"não foi possível executar o ffmpeg ({info.caminho}): {exc}",
        ) from exc

    async def _drenar_stderr() -> bytes:
        fluxo = getattr(processo, "stderr", None)
        if fluxo is None or not hasattr(fluxo, "read"):
            _saida, erro = await processo.communicate()
            return erro or b""
        cauda = bytearray()
        while True:
            pedaco = await fluxo.read(65536)
            if not pedaco:
                break
            cauda.extend(pedaco)
            if len(cauda) > TETO_STDERR:
                del cauda[: len(cauda) - TETO_STDERR]
        await processo.wait()
        return bytes(cauda)

    try:
        stderr = await asyncio.wait_for(_drenar_stderr(), timeout=timeout)
    except asyncio.TimeoutError as exc:
        await _matar(processo)
        raise ErroFFmpeg(
            "timeout",
            f"remux do ffmpeg excedeu o tempo limite de {timeout:g}s",
        ) from exc
    except asyncio.CancelledError:
        await _matar(processo)
        raise
    if processo.returncode != 0:
        texto = _cauda(stderr)
        tipo = classificar_falha(texto, processo.returncode)
        raise ErroFFmpeg(
            "feature" if tipo == "feature" else "remux",
            f"falha no remux do ffmpeg (código {processo.returncode}): {texto.strip()}",
            texto,
        )


__all__ = [
    "ErroFFmpeg",
    "InfoFFmpeg",
    "SondaFFmpeg",
    "TEM_FFMPEG_NUCLEO",
    "TETO_STDERR",
    "argv_para",
    "classificar_falha",
    "definir_local_explicito",
    "encontrar_ffmpeg",
    "encontrar_ffprobe",
    "executar_sync",
    "limpar_caches",
    "preflight",
    "remux_flac_async",
    "resolver_binario",
    "resolver_ffmpeg",
    "sondar",
]
