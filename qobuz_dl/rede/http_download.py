# ============================================================================
# http_download.py -- download de arquivo por HTTP, retomável e verificado.
#
# Substitui o miolo de `downloader.tqdm_download` para o caminho de download
# direto (capas, PDFs, áudio). NÃO mexe no caminho segmentado/criptografado.
#
# PROBLEMAS do código atual que este módulo resolve:
#
#  1. Resposta que termina ANTES do tamanho esperado, sem lançar exceção:
#     o laço de retentativas considera "sucesso" (nenhuma exceção), sai, e só
#     depois lança "Download Incompleto" FORA do retry -> o arquivo é apagado
#     e nada é retomado. Aqui o tamanho é conferido dentro de cada tentativa
#     e a tentativa seguinte retoma de onde parou (Range).
#  2. Sem `content-length` (total = 0), `downloaded >= total` é sempre
#     verdadeiro: até um arquivo VAZIO era dado como concluído. Aqui resposta
#     vazia é erro, e o resultado informa se o tamanho pôde ser verificado.
#  3. Gravação direta no nome final: um kill no meio deixa arquivo parcial que
#     depois é pulado como "já existe". Aqui escreve em "<destino>.part" e só
#     promove (os.replace + fsync) quando o conteúdo está completo.
#  4. Retomar sobre um parcial de OUTRA origem (ex.: outro tier de qualidade
#     que reutiliza o mesmo nome temporário) emenda conteúdos diferentes.
#     Aqui nenhum parcial é reaproveitado entre chamadas, e dentro da mesma
#     chamada a retomada é validada (Content-Range, tamanho total, If-Range).
#  5. Escrita de disco síncrona no event loop: um disco lento travava os
#     outros downloads paralelos. Aqui toda escrita vai para um executor.
#
# O módulo não imprime nada e não conhece tqdm: o progresso sai por callback
# (`on_progress`), o que também o deixa utilizável pela GUI/--progress-json.
# ============================================================================
from __future__ import annotations

import asyncio
import errno
import importlib.util
import inspect
import logging
import os
import random
import re
import ssl
import threading
from contextlib import contextmanager
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Any, Awaitable, Callable, Mapping, Optional, Union

import httpx

from qobuz_dl import rede
from qobuz_dl.auxiliares.demora import motivo_de_status, vigia_padrao, vigiar_async
from qobuz_dl.downloads import fileio
from qobuz_dl.downloads.executors import escrita_executor, rodar

logger = logging.getLogger(__name__)

DEFAULT_CHUNK_SIZE = 1024 * 1024
# Escrita coalescida: pedaços pequenos da rede juntam até este tamanho antes
# de ir ao disco, e no máximo FILA_ESCRITA blocos esperam na fila do escritor
# (a rede segue lendo enquanto o disco grava, com memória limitada).
BLOCO_ESCRITA = 1024 * 1024
FILA_ESCRITA = 4
# Download em partes (opcional): teto de conexões por arquivo, tamanho mínimo
# para valer a pena e tentativas seguidas sem progresso por parte.
MAX_PARTS = 4
PARTS_MIN_SIZE = 8 * 1024 * 1024
PARTS_TENTATIVAS = 4  # 1 MiB
DEFAULT_TIMEOUT = httpx.Timeout(60.0, connect=10.0)
# HTTP 200/206 sem NENHUM byte do corpo: a espera pelo primeiro byte
# tem teto próprio (menor que o read timeout entre chunks) e falha
# NOMEADA -- sem isso a faixa travava até o read timeout genérico,
# segurando a vaga do paralelo e sem dizer o que aconteceu. Estourar
# é retentável: a próxima tentativa pede link novo ao chamador
# (url callable) e, persistindo, a falha final nomeia o motivo.
PRIMEIRO_BYTE_TIMEOUT_S = 30.0

# Aceita str, função que devolve str (URL "fresca" a cada tentativa, útil
# para links assinados que expiram) ou corrotina que devolve str.
UrlSource = Union[str, Callable[[], Any], Callable[[], Awaitable[str]]]

__all__ = [
    "DEFAULT_CHUNK_SIZE",
    "ChecksumMismatchError",
    "DownloadAborted",
    "DownloadError",
    "DownloadResult",
    "LocalDownloadIOError",
    "PRIMEIRO_BYTE_TIMEOUT_S",
    "PermanentDownloadError",
    "SizeMismatchError",
    "download_file",
    "make_client",
    "make_sync_client",
]


# ----------------------------------------------------------------------------
# Erros
# ----------------------------------------------------------------------------


class DownloadError(Exception):
    """Falha de download (tentativas esgotadas ou erro não retentável)."""


class PermanentDownloadError(DownloadError):
    """Não adianta tentar de novo: 401/403/404/451 e demais 4xx definitivos.

    Em ``downloader.py`` use ``_PermanentDownloadError = PermanentDownloadError``
    para manter os ``except`` existentes funcionando.
    """


class SizeMismatchError(DownloadError):
    """O tamanho informado pelo servidor difere do tamanho esperado."""


class ChecksumMismatchError(DownloadError):
    """O SHA-256 do arquivo baixado difere do esperado."""


class DownloadAborted(DownloadError):
    """``should_abort()`` pediu para interromper (ex.: Ctrl+C)."""


class LocalDownloadIOError(OSError):
    """Falha local de disco; preserva errno, argumentos e a exceção original."""

    def __init__(self, original: OSError, operation: str) -> None:
        self.original_error = original
        self.operation = operation
        super().__init__(*original.args)


def _local_io_call(
    operation: str, function: Callable[..., Any], *args: Any, **kwargs: Any
) -> Any:
    try:
        return function(*args, **kwargs)
    except LocalDownloadIOError:
        raise
    except OSError as error:
        raise LocalDownloadIOError(error, operation) from error


# Reused by the legacy encrypted-segment path in downloads/downloader.py.
local_io_call = _local_io_call


@contextmanager
def _open_local_file(path: str, mode: str, **kwargs: Any) -> Any:
    handle = _local_io_call("abrir arquivo temporário", open, path, mode, **kwargs)
    try:
        yield handle
    finally:
        _local_io_call("fechar arquivo temporário", handle.close)


class _Retry(Exception):
    """Interno: esta tentativa falhou, mas outra pode dar certo."""

    def __init__(self, reason: str, *, retry_after: float | None = None):
        super().__init__(reason)
        self.retry_after = retry_after


class _PartsIndisponivel(Exception):
    """Interno: o download em partes não serve aqui; use o fluxo único.

    ``avisar`` False = motivo esperado (arquivo pequeno), sem aviso ao usuário.
    """

    def __init__(self, reason: str, *, avisar: bool = True):
        super().__init__(reason)
        self.reason = reason
        self.avisar = avisar


def _remove_partial_or_raise(part: str) -> None:
    """Remove um parcial inválido; nunca continua usando-o se falhar."""
    if not os.path.lexists(part):
        return
    try:
        _local_io_call("remover arquivo parcial", os.remove, part)
    except LocalDownloadIOError as error:
        if error.errno != errno.ENOENT:
            raise


# ----------------------------------------------------------------------------
# Resultado e estado
# ----------------------------------------------------------------------------


@dataclass(frozen=True)
class DownloadResult:
    path: str
    size: int
    attempts: int
    # True quando o tamanho final foi comparado com um total conhecido
    # (Content-Range/Content-Length/expected_size). False = o transporte não
    # tem como garantir que o arquivo está inteiro; rode uma verificação de
    # áudio (ex.: verify_audio_integrity) antes de confiar nele.
    size_verified: bool
    sha256: str | None = None
    # Bytes que realmente chegaram pela rede nesta chamada (somando as
    # tentativas). Serve para a velocidade média: o tamanho do arquivo pode
    # diferir disso (ex.: 416 com parcial já completo = 0 bytes recebidos).
    transferred: int = 0
    # Conexões usadas no corpo do arquivo (1 = fluxo único, como sempre foi).
    parts: int = 1
    # Por que o download em partes pedido não foi usado (None = sem aviso).
    parts_note: str | None = None


@dataclass
class _State:
    """O que foi observado nas tentativas anteriores desta MESMA chamada."""

    total: int | None = None
    validator: str | None = None  # ETag forte ou Last-Modified (If-Range)
    # Bytes recebidos da rede em todas as tentativas (nunca zerado por reset()).
    received: int = 0

    def reset(self) -> None:
        self.total = None
        self.validator = None


# ----------------------------------------------------------------------------
# Cliente HTTP compartilhado
# ----------------------------------------------------------------------------


@lru_cache(maxsize=4)
def _ssl_context_from_memory(ca_file: str | None, ca_dir: str | None) -> ssl.SSLContext:
    """Carrega CAs em memória como fallback para falhas EMFILE no OpenSSL.

    Alguns ambientes móveis conseguem abrir o bundle PEM, mas falham quando
    o OpenSSL tenta carregá-lo pelo caminho (EMFILE). Extrair somente os blocos
    PEM evita que comentários/bytes não ASCII do bundle interfiram no cadata.
    A validação de certificados continua obrigatória.
    """
    if ca_file:
        source = ca_file
    elif not ca_dir:
        # O HTTPX usa certifi quando SSL_CERT_FILE/SSL_CERT_DIR não estão definidos.
        import certifi

        source = certifi.where()
    else:
        source = None

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    if source is not None:
        with open(source, "rb") as bundle_file:
            bundle = bundle_file.read()
        certificates = re.findall(
            rb"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----",
            bundle,
            re.DOTALL,
        )
        if not certificates:
            raise ValueError(f"Nenhum certificado PEM encontrado em {source!r}")
        # Quebra de linha REAL entre os blocos: com "\\n" (barra + n) o OpenSSL
        # não reconhece nenhum certificado e o fallback nunca funcionava.
        context.load_verify_locations(cadata=b"\n".join(certificates).decode("ascii"))

    if ca_dir:
        context.load_verify_locations(capath=ca_dir)
    return context


def _create_compatible_client(client_class: Any, kwargs: dict[str, Any]) -> Any:
    """Cria clientes HTTP compatíveis com fábricas reduzidas usadas em testes.

    Primeiro mantém o caminho padrão do HTTPX. Somente se o carregamento de
    certificados falhar com EMFILE, tenta novamente com as CAs PEM em memória.
    Um ``NO_PROXY`` malformado no ambiente (ex.: ``[::1]``, que o httpx lê
    como porta inválida) não pode derrubar a criação do cliente: nesse caso
    repete sem ``trust_env`` (conexão direta, sem proxy do ambiente).
    """
    try:
        return _criar_cliente(client_class, kwargs)
    except httpx.InvalidURL:
        if kwargs.get("trust_env") is False:
            raise
        # Primeira tentativa: sanitizar só as entradas ruins do NO_PROXY
        # ([::1] vira ::1; o que nem assim vale sai), preservando o proxy
        # e as exceções válidas exatamente como o httpx os interpreta.
        logger.debug("Ambiente de proxy inválido; sanitizando NO_PROXY")
        with _TRAVA_AMBIENTE_PROXY:
            originais = {
                nome: os.environ.get(nome) for nome in ("NO_PROXY", "no_proxy")
            }
            try:
                for nome, valor in originais.items():
                    if valor is not None:
                        os.environ[nome] = _sanitizar_no_proxy(valor)
                return _criar_cliente(client_class, kwargs)
            except httpx.InvalidURL:
                pass
            finally:
                for nome, valor in originais.items():
                    if valor is None:
                        os.environ.pop(nome, None)
                    else:
                        os.environ[nome] = valor
        # O próprio proxy do ambiente é inválido: cliente direto, ou com o
        # primeiro proxy válido repassado explicitamente.
        extras: dict[str, Any] = {"trust_env": False}
        proxy = _proxy_do_ambiente()
        if proxy and "proxy" not in kwargs and "mounts" not in kwargs:
            extras["proxy"] = proxy
        return _criar_cliente(client_class, {**kwargs, **extras})


_TRAVA_AMBIENTE_PROXY = threading.Lock()


def _sanitizar_no_proxy(valor: str) -> str:
    """Entradas do NO_PROXY que o httpx aceita; ``[::1]`` vira ``::1``."""
    boas: list[str] = []
    for entrada in valor.split(","):
        entrada = entrada.strip()
        if not entrada:
            continue
        if entrada.startswith("[") and entrada.endswith("]"):
            # Só tira os colchetes de um literal IPv6 válido: "[*]" virar
            # "*" desativaria o proxy para TODOS os destinos.
            import ipaddress

            try:
                ip = ipaddress.ip_address(entrada[1:-1])
            except ValueError:
                continue
            if not isinstance(ip, ipaddress.IPv6Address):
                continue
            entrada = entrada[1:-1]
        # Valida do mesmo jeito que o httpx transforma a entrada em padrão
        # de mount (all://*host, all://[ipv6], ...): o que ele não aceita
        # sai, o resto fica intacto.
        try:
            import ipaddress

            from httpx._utils import URLPattern

            if "://" in entrada:
                padrao = entrada
            else:
                try:
                    ip = ipaddress.ip_address(entrada.split("/")[0])
                    padrao = (
                        f"all://[{entrada}]"
                        if isinstance(ip, ipaddress.IPv6Address)
                        else f"all://{entrada}"
                    )
                except ValueError:
                    padrao = (
                        f"all://{entrada}"
                        if entrada.lower() == "localhost"
                        else f"all://*{entrada}"
                    )
            URLPattern(padrao)
        except Exception:
            continue
        boas.append(entrada)
    return ",".join(boas)


def _proxy_do_ambiente() -> str | None:
    """Proxy VÁLIDO do ambiente, na precedência do httpx.

    ``urllib.request.getproxies()`` é a mesma resolução que o httpx usa
    (minúsculas vencem maiúsculas); aqui só normaliza/valida o escolhido
    para HTTPS (depois ``all``, depois ``http``).
    """
    from urllib.request import getproxies

    resolvidos = getproxies()
    for esquema in ("https", "all", "http"):
        valor = (resolvidos.get(esquema) or "").strip()
        if not valor:
            continue
        if "://" not in valor:
            valor = f"http://{valor}"  # formato que o httpx também aceita
        try:
            url = httpx.URL(valor)
        except Exception:
            continue  # porta/host inválido: não repassa o que quebra
        if url.host:
            return valor
    return None


def _criar_cliente(client_class: Any, kwargs: dict[str, Any]) -> Any:
    try:
        signature = inspect.signature(client_class)
    except (TypeError, ValueError):
        try:
            return client_class(**kwargs)
        except OSError as exc:
            if exc.errno != errno.EMFILE or "verify" in kwargs:
                raise
            try:
                context = _ssl_context_from_memory(
                    os.environ.get("SSL_CERT_FILE") or None,
                    os.environ.get("SSL_CERT_DIR") or None,
                )
            except Exception:
                raise exc from None
            return client_class(**{**kwargs, "verify": context})

    parameters = signature.parameters.values()
    accepts_kwargs = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters)
    accepted = signature.parameters

    def _filtrar(valores: dict[str, Any]) -> dict[str, Any]:
        if accepts_kwargs:
            return dict(valores)
        return {key: value for key, value in valores.items() if key in accepted}

    try:
        return client_class(**_filtrar(kwargs))
    except OSError as exc:
        if exc.errno != errno.EMFILE or "verify" in kwargs:
            raise
        try:
            context = _ssl_context_from_memory(
                os.environ.get("SSL_CERT_FILE") or None,
                os.environ.get("SSL_CERT_DIR") or None,
            )
        except Exception:
            raise exc from None

        fallback_filtered = _filtrar({**kwargs, "verify": context})
        if "verify" not in fallback_filtered:
            raise exc
        return client_class(**fallback_filtered)


_MARCA_HTTP2 = "_qdl_http2"


def make_client(
    *,
    http2: bool | None = None,
    max_connections: int = 32,
    max_keepalive_connections: int = 32,
    keepalive_expiry: float = 30.0,
    headers: Mapping[str, str] | None = None,
    timeout: httpx.Timeout | None = None,
    follow_redirects: bool = True,
) -> httpx.AsyncClient:
    """Cria UM ``AsyncClient`` para ser reutilizado por todo o programa.

    Quem baixa usa ``adquirir_cliente_compartilhado`` (um cliente por
    lote, com keepalive entre faixas e álbuns); esta fábrica cria o cliente
    cru, para usos avulsos. ``http2=None`` ativa HTTP/2 só se o pacote ``h2`` estiver
    instalado (``pip install "httpx[http2]"``); sem ele cai em HTTP/1.1.
    """
    h2_disponivel = importlib.util.find_spec("h2") is not None
    if http2 is None:
        http2 = h2_disponivel
    elif http2 and not h2_disponivel:
        logger.debug(
            "http2 pedido mas o pacote 'h2' não está instalado; usando HTTP/1.1"
        )
        http2 = False

    limits = httpx.Limits(
        max_connections=max_connections,
        max_keepalive_connections=max_keepalive_connections,
        keepalive_expiry=keepalive_expiry,
    )
    client = _create_compatible_client(
        httpx.AsyncClient,
        {
            "http2": http2,
            "limits": limits,
            "timeout": timeout or DEFAULT_TIMEOUT,
            "headers": dict(headers) if headers else None,
            "follow_redirects": follow_redirects,
        },
    )
    # Marca pública do que foi pedido: o httpx não expõe se o HTTP/2 está ativo.
    try:
        setattr(client, _MARCA_HTTP2, bool(http2))  # noqa: B010
    except Exception:  # pragma: no cover - cliente que não aceita atributos
        pass
    return client


# Cliente compartilhado por lote (keepalive entre faixas/álbuns).
#
# Cada ``Download`` criava e fechava o próprio ``AsyncClient``: numa playlist
# de 100 faixas eram 100 pools, e cada faixa/álbum refazia DNS+TLS para o CDN
# e para a capa, mesmo com ``max_keepalive_connections=32`` — o keepalive só
# valia DENTRO de um item. Agora quem baixa adquire o cliente compartilhado
# do event loop (mesmos headers) e devolve ao terminar; ele só fecha quando
# o último item do lote devolve (contagem de referências). Cancelar um item
# devolve a referência, sem fechar o cliente sob os outros itens em voo.
# Sem event loop rodando (construção fora de corrotina), devolve um cliente
# próprio, como antes — compartilhar entre loops não é seguro.
# chave: headers; valor: entradas [cliente, referências, loop]. O loop fica
# referenciado na entrada de propósito: usar id(loop) como chave reutilizava
# cliente de um loop já fechado quando um loop novo nascia no mesmo endereço
# (falha intermitente); entradas de loops fechados são podadas na aquisição.
_compartilhados: dict[Any, list[list[Any]]] = {}
_compartilhados_trava = threading.Lock()


def adquirir_cliente_compartilhado(
    *,
    headers: Mapping[str, str] | None = None,
    fabrica: Callable[..., Any] | None = None,
) -> tuple[Any, bool]:
    """``(cliente, compartilhado)``: reutiliza o do lote ou cria um novo.

    ``fabrica`` permite ao chamador injetar a sua referência de
    ``make_client`` (testes que a substituem continuam valendo).
    """
    criar = fabrica or make_client
    try:
        loop: Any = asyncio.get_running_loop()
    except RuntimeError:
        return criar(follow_redirects=True, headers=headers), False
    chave = tuple(sorted((headers or {}).items()))
    with _compartilhados_trava:
        entradas = [
            e
            for e in _compartilhados.get(chave, [])
            if not e[2].is_closed() and not getattr(e[0], "is_closed", False)
        ]
        for entrada in entradas:
            if entrada[2] is loop:
                entrada[1] += 1
                _compartilhados[chave] = entradas
                return entrada[0], True
        cliente = criar(
            follow_redirects=True,
            headers=headers,
            keepalive_expiry=120.0,
        )
        entradas.append([cliente, 1, loop])
        _compartilhados[chave] = entradas
        return cliente, True


async def liberar_cliente_compartilhado(cliente: Any) -> None:
    """Devolve uma referência; fecha o cliente quando a última sai."""
    fechar = None
    with _compartilhados_trava:
        for chave, entradas in list(_compartilhados.items()):
            for entrada in list(entradas):
                if entrada[0] is cliente:
                    entrada[1] -= 1
                    if entrada[1] <= 0:
                        entradas.remove(entrada)
                        fechar = entrada[0]
                    break
            if not entradas:
                _compartilhados.pop(chave, None)
            if fechar is not None:
                break
    if fechar is not None:
        await fechar.aclose()


def referencias_cliente_compartilhado(cliente: Any) -> int:
    """Quantas referências o cliente compartilhado tem (testes/diagnóstico)."""
    with _compartilhados_trava:
        for entradas in _compartilhados.values():
            for entrada in entradas:
                if entrada[0] is cliente:
                    return int(entrada[1])
    return 0


def http2_ativo(client: Any) -> bool:
    """True se ``client`` foi criado por ``make_client`` com HTTP/2 ligado.

    Qualquer outro cliente (ou um de teste) conta como HTTP/1.1.
    """
    return getattr(client, _MARCA_HTTP2, False) is True


def make_sync_client(
    *,
    http2: bool | None = None,
    max_connections: int = 32,
    max_keepalive_connections: int = 32,
    keepalive_expiry: float = 30.0,
    headers: Mapping[str, str] | None = None,
    timeout: httpx.Timeout | float | None = None,
    follow_redirects: bool = True,
) -> httpx.Client:
    """Cria um cliente HTTP síncrono com a mesma política de HTTP/2.

    Mantém HTTP/1.1 como fallback automático quando o extra `httpx[http2]`
    não estiver instalado. Use um cliente por operação/sessão e feche-o ao fim.
    """
    h2_disponivel = importlib.util.find_spec("h2") is not None
    if http2 is None:
        http2 = h2_disponivel
    elif http2 and not h2_disponivel:
        logger.debug(
            "http2 pedido mas o pacote 'h2' não está instalado; usando HTTP/1.1"
        )
        http2 = False

    limits = httpx.Limits(
        max_connections=max_connections,
        max_keepalive_connections=max_keepalive_connections,
        keepalive_expiry=keepalive_expiry,
    )
    return _create_compatible_client(
        httpx.Client,
        {
            "http2": http2,
            "limits": limits,
            "timeout": timeout if timeout is not None else 30.0,
            "headers": dict(headers) if headers else None,
            "follow_redirects": follow_redirects,
        },
    )


# ----------------------------------------------------------------------------
# Auxiliares de HTTP
# ----------------------------------------------------------------------------

_RANGE_RE = re.compile(r"^\s*bytes\s+(\d+)-(\d+)/(\d+|\*)\s*$", re.IGNORECASE)
_UNSATISFIED_RE = re.compile(r"^\s*bytes\s+\*/(\d+)\s*$", re.IGNORECASE)


def _parse_content_range(value: str | None) -> tuple[int, int, int | None] | None:
    """``bytes 100-199/1000`` -> (100, 199, 1000); total ``*`` -> None."""
    match = _RANGE_RE.match(value or "")
    if not match:
        return None
    total = None if match.group(3) == "*" else int(match.group(3))
    return int(match.group(1)), int(match.group(2)), total


def _parse_unsatisfied_total(value: str | None) -> int | None:
    match = _UNSATISFIED_RE.match(value or "")
    return int(match.group(1)) if match else None


def _int_header(headers: Mapping[str, str], name: str) -> int | None:
    try:
        value = int(headers.get(name, ""))
    except (TypeError, ValueError):
        return None
    return value if value >= 0 else None


def _retry_after(headers: Mapping[str, str]) -> float | None:
    try:
        seconds = float(headers.get("retry-after", ""))
    except (TypeError, ValueError):
        return None  # data HTTP: ignora e usa o backoff normal
    return min(max(seconds, 0.0), 120.0)


def _check_status(response: Any) -> None:
    """Converte status != 200/206 em erro retentável ou permanente."""
    status = response.status_code
    if status in (200, 206):
        return
    if status in (408, 425, 429) or status >= 500:
        raise _Retry(f"HTTP {status}", retry_after=_retry_after(response.headers))
    if status == 404:
        raise PermanentDownloadError("HTTP 404: arquivo não encontrado no servidor.")
    if status in (401, 403, 451):
        raise PermanentDownloadError(
            f"HTTP {status}: faixa indisponível (bloqueio de região, direitos "
            "autorais ou sessão expirada)."
        )
    raise PermanentDownloadError(f"HTTP {status}: resposta inesperada do servidor.")


def _check_abort(should_abort: Callable[[], bool] | None) -> None:
    if should_abort is not None and should_abort():
        raise DownloadAborted("download interrompido")


def _backoff(attempt: int, base: float, cap: float) -> float:
    if base <= 0:
        return 0.0
    delay = min(cap, base * (2 ** (attempt - 1)))
    return delay + random.uniform(0, delay * 0.25)


class _EscritorCoalescido:
    """Escritor dedicado com fila limitada (produtor rede × consumidor disco).

    Antes cada pedaço da rede virava um ``run_in_executor`` aguardado em
    série: a rede esperava a escrita de cada pedaço e pagava o overhead de
    Future/thread por pedaço (``aiter_raw`` entrega pedaços bem menores que
    1 MiB). Agora o produtor junta pedaços até ``BLOCO_ESCRITA`` e enfileira
    no máximo ``FILA_ESCRITA`` blocos; um consumidor grava em ordem, fora do
    loop, enquanto a rede continua lendo. Nenhum byte gravado muda.

    Erro de escrita não trava o produtor: o consumidor segue drenando a fila
    (descartando) e o primeiro erro sobe em ``enviar``/``fechar``.
    """

    def __init__(self, fh: Any) -> None:
        self._fh = fh
        self._fila: asyncio.Queue = asyncio.Queue(maxsize=FILA_ESCRITA)
        self._buffer = bytearray()
        self.erro: BaseException | None = None
        self._cancelado = False
        self._tarefa = asyncio.ensure_future(self._rodar())

    async def _rodar(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            bloco = await self._fila.get()
            if bloco is None:
                return
            if self.erro is not None:
                continue  # drena sem gravar: o produtor não pode travar
            try:
                await loop.run_in_executor(
                    escrita_executor(),
                    _local_io_call,
                    "gravar chunk recebido",
                    _escrever_tudo,
                    self._fh,
                    bloco,
                )
            except BaseException as exc:  # erro de disco sobe no fechar/enviar
                self.erro = exc

    async def enviar(self, chunk: bytes) -> None:
        """Junta ``chunk`` ao bloco atual; enfileira ao encher o bloco."""
        if self.erro is not None:
            raise self.erro
        if not self._buffer and len(chunk) >= BLOCO_ESCRITA:
            await self._fila.put(chunk)
        else:
            self._buffer.extend(chunk)
            if len(self._buffer) >= BLOCO_ESCRITA:
                await self._fila.put(bytes(self._buffer))
                self._buffer.clear()
        if self.erro is not None:
            raise self.erro

    async def _por_na_fila(self, bloco: bytes | None) -> None:
        """Enfileira mesmo sob cancelamento (a drenagem não pode ficar órfã)."""
        envio = asyncio.ensure_future(self._fila.put(bloco))
        while not envio.done():
            try:
                await asyncio.shield(envio)
            except asyncio.CancelledError:
                self._cancelado = True
                continue

    async def fechar(self) -> None:
        """Grava o resto do buffer e espera o consumidor terminar.

        Sob cancelamento, espera a drenagem mesmo assim (no máximo
        ``FILA_ESCRITA`` blocos): o parcial em disco precisa refletir os
        bytes já recebidos para a retomada por Range montar o offset certo.
        """
        if self._buffer:
            bloco = bytes(self._buffer)
            self._buffer.clear()
            await self._por_na_fila(bloco)
        await self._por_na_fila(None)
        while not self._tarefa.done():
            try:
                await asyncio.shield(self._tarefa)
            except asyncio.CancelledError:
                self._cancelado = True
                continue
        # Cancelamento durante a drenagem não é engolido: depois de gravar
        # tudo e sincronizar, ele propaga (o parcial é limpo pelo chamador,
        # nunca promovido como se o download tivesse terminado).
        if self._cancelado:
            raise asyncio.CancelledError()
        if self.erro is not None:
            raise self.erro


def _escrever_tudo(fh: Any, dados: bytes) -> None:
    """Grava o bloco inteiro: ``write`` sem buffer pode gravar só parte.

    Sem conferir o retorno, um disco que enche no meio do último bloco
    truncava a faixa e ela era promovida como completa (os bytes contados
    são os recebidos da rede). Retorno sem progresso é erro local.
    """
    vista = memoryview(dados)
    while vista:
        gravados = fh.write(vista)
        if not gravados:
            raise OSError(errno.ENOSPC, "escrita sem progresso (disco cheio?)")
        vista = vista[gravados:]


def _pwrite_tudo(fd: int, dados: bytes, offset: int) -> None:
    """Grava ``dados`` em ``offset`` sem tocar a posição compartilhada do fd.

    ``os.pwrite`` pode gravar menos que o pedido: repete até acabar. Sem
    ``pwrite`` (Windows), cai para seek+write serializado por trava — as
    partes nunca disputam a posição do mesmo handle ao mesmo tempo.
    """
    if hasattr(os, "pwrite"):
        gravados = 0
        while gravados < len(dados):
            escritos = os.pwrite(fd, dados[gravados:], offset + gravados)
            if not escritos:
                raise OSError(errno.ENOSPC, "escrita sem progresso (disco cheio?)")
            gravados += escritos
        return
    with _TRAVA_SEEK_WRITE:
        os.lseek(fd, offset, os.SEEK_SET)
        gravados = 0
        while gravados < len(dados):
            escritos = os.write(fd, dados[gravados:])
            if not escritos:
                raise OSError(errno.ENOSPC, "escrita sem progresso (disco cheio?)")
            gravados += escritos


_TRAVA_SEEK_WRITE = threading.Lock()


# ----------------------------------------------------------------------------
# Download
# ----------------------------------------------------------------------------


async def _chunks_com_primeiro_byte(chunks: Any, timeout_s: float, status: int) -> Any:
    """Itera ``chunks`` com teto p/ o primeiro byte não-vazio do corpo.

    HTTP 200 lento sem byte nenhum não pode travar a faixa (nem a
    vaga dela no paralelo) até o read timeout genérico: estoura em
    ``timeout_s`` como ``_Retry`` nomeado e a tentativa seguinte
    recomeça -- com link novo, se o chamador passar url callable.
    Depois do primeiro byte, quem manda é o read timeout do cliente.
    """
    iterador = chunks.__aiter__()
    loop = asyncio.get_running_loop()
    prazo = loop.time() + max(0.0, timeout_s)
    while True:
        restante = prazo - loop.time()
        if restante <= 0:
            raise _Retry(f"HTTP {status} sem áudio: nenhum byte em {timeout_s:g}s")
        try:
            chunk = await asyncio.wait_for(iterador.__anext__(), restante)
        except StopAsyncIteration:
            return
        except asyncio.TimeoutError:
            raise _Retry(
                f"HTTP {status} sem áudio: nenhum byte em {timeout_s:g}s"
            ) from None
        if chunk:
            yield chunk
            break
    async for chunk in iterador:
        yield chunk


async def download_file(
    client: httpx.AsyncClient,
    url: UrlSource,
    dest: Union[str, "os.PathLike[str]"],
    *,
    expected_size: int | None = None,
    expected_sha256: str | None = None,
    compute_sha256: bool = False,
    headers: Mapping[str, str] | None = None,
    timeout: httpx.Timeout | None = None,
    max_attempts: int = 5,
    backoff_base: float = 2.0,
    backoff_max: float = 32.0,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    on_progress: Optional[Callable[[int, Optional[int]], None]] = None,
    should_abort: Optional[Callable[[], bool]] = None,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    parts: int = 1,
    parts_min_size: int = PARTS_MIN_SIZE,
    primeiro_byte_timeout_s: float = PRIMEIRO_BYTE_TIMEOUT_S,
) -> DownloadResult:
    """Baixa ``url`` para ``dest`` (escrita atômica via ``dest + ".part"``).

    - ``url`` pode ser uma função/corrotina: ela é chamada a CADA tentativa,
      para obter uma URL assinada nova se a anterior expirou -- inclusive
      após HTTP 200 sem áudio (corpo vazio ou nenhum byte dentro de
      ``primeiro_byte_timeout_s``), que é falha nomeada e retentável.
    - ``on_progress(baixado, total_ou_None)`` recebe o valor ABSOLUTO já
      baixado (inclusive após retomadas/reinícios), então basta o chamador
      fazer ``bar.update(baixado - bar.n)``.
    - ``expected_size``: tamanho conhecido de outra fonte (ex.: metadados).
      Se o servidor informar outro total, lança ``SizeMismatchError``.
    - Em qualquer falha final o ``.part`` é apagado; ``dest`` só passa a
      existir com o conteúdo completo.
    - Erros de disco (ENOSPC, permissão) NÃO são retentados: sobem direto.
    - ``parts`` > 1 (máx. ``MAX_PARTS``) tenta baixar arquivos grandes em
      faixas de bytes por conexões separadas. Qualquer problema (servidor sem
      Range, arquivo pequeno, falha de rede numa parte) volta ao fluxo único
      de sempre; o motivo vai em ``DownloadResult.parts_note``.

    Levanta ``PermanentDownloadError``, ``SizeMismatchError``,
    ``ChecksumMismatchError``, ``DownloadAborted`` ou ``DownloadError``
    (tentativas esgotadas, com a última causa na mensagem).
    """
    if max_attempts < 1:
        raise ValueError("max_attempts deve ser >= 1")

    dest = os.fspath(dest)
    part = fileio.part_path(dest)
    _local_io_call(
        "criar diretório do download",
        os.makedirs,
        os.path.dirname(os.path.abspath(dest)),
        exist_ok=True,
    )

    # Nunca retoma um parcial de uma chamada anterior: o nome temporário pode
    # ter sido usado por outra faixa/qualidade e emendar conteúdos distintos.
    _remove_partial_or_raise(part)

    state = _State()
    last_reason = ""
    parts_note: str | None = None
    try:
        n_parts = max(1, min(int(parts or 1), MAX_PARTS))
        if n_parts > 1:
            try:
                parted = await _download_em_partes(
                    client,
                    url,
                    dest,
                    part,
                    n_parts,
                    state,
                    expected_size=expected_size,
                    expected_sha256=expected_sha256,
                    compute_sha256=compute_sha256,
                    headers=headers,
                    timeout=timeout,
                    on_progress=on_progress,
                    should_abort=should_abort,
                    min_size=parts_min_size,
                    primeiro_byte_timeout_s=primeiro_byte_timeout_s,
                )
                return replace(parted, transferred=state.received)
            except _PartsIndisponivel as exc:
                parts_note = exc.reason if exc.avisar else None
                logger.debug("download em partes dispensado (%s): %s", dest, exc)
            except (_Retry, httpx.HTTPError, PermanentDownloadError) as exc:
                parts_note = "falha nas conexões em partes"
                logger.debug("download em partes falhou (%s): %r", dest, exc)
            # Recomeça do zero pelo caminho de sempre (o parcial é descartado).
            _remove_partial_or_raise(part)
            state.reset()
        for attempt in range(1, max_attempts + 1):
            _check_abort(should_abort)
            retry_after: float | None = None
            try:
                result = await _attempt(
                    client,
                    url,
                    dest,
                    part,
                    state,
                    expected_size=expected_size,
                    expected_sha256=expected_sha256,
                    compute_sha256=compute_sha256,
                    headers=headers,
                    timeout=timeout,
                    chunk_size=chunk_size,
                    on_progress=on_progress,
                    should_abort=should_abort,
                    primeiro_byte_timeout_s=primeiro_byte_timeout_s,
                )
                return replace(
                    result,
                    attempts=attempt,
                    transferred=state.received,
                    parts_note=parts_note,
                )
            except _Retry as exc:
                last_reason, retry_after = str(exc), exc.retry_after
            except httpx.TransportError as exc:
                last_reason = f"{type(exc).__name__}: {exc}"

            if attempt == max_attempts:
                break
            delay = (
                retry_after
                if retry_after is not None
                else _backoff(attempt, backoff_base, backoff_max)
            )
            logger.debug(
                "download %s: tentativa %d/%d falhou (%s); nova tentativa em %.1fs",
                dest,
                attempt,
                max_attempts,
                last_reason,
                delay,
            )
            # Espera conhecida entre tentativas: >= 4 s avisa já, com
            # contagem; o item é só o nome do arquivo, nunca a URL.
            # Banner do Atalho recebe o prazo pela fase (o vigia não
            # desenha lá): contagem da próxima tentativa em <= 32 chars.
            from qobuz_dl.auxiliares import events as _events

            _events.fase(
                fase="esperando",
                tentativa=attempt + 1,
                tentativas=max_attempts,
                espera_s=delay,
            )
            async with vigiar_async(
                "aguardando nova tentativa",
                servico="Qobuz",
                item=os.path.basename(dest),
                motivo=motivo_de_status(429)
                if retry_after is not None
                else "reconectando",
                tentativa=attempt + 1,
                total_tentativas=max_attempts,
                espera_conhecida=delay,
            ):
                await vigia_padrao().dormir_async(
                    delay
                ) if sleep is asyncio.sleep else await sleep(delay)

        raise DownloadError(
            f"Falha após {max_attempts} tentativas. Último erro: {last_reason}"
        )
    except BaseException:
        fileio.safe_remove(part)
        raise


async def _attempt(
    client: httpx.AsyncClient,
    url_source: UrlSource,
    dest: str,
    part: str,
    state: _State,
    *,
    expected_size: int | None,
    expected_sha256: str | None,
    compute_sha256: bool,
    headers: Mapping[str, str] | None,
    timeout: httpx.Timeout | None,
    chunk_size: int,
    on_progress: Optional[Callable[[int, Optional[int]], None]],
    should_abort: Optional[Callable[[], bool]],
    primeiro_byte_timeout_s: float = PRIMEIRO_BYTE_TIMEOUT_S,
) -> DownloadResult:
    """Uma tentativa: retoma de ``part`` se existir e valida tudo."""
    loop = asyncio.get_running_loop()

    url = url_source() if callable(url_source) else url_source
    if inspect.isawaitable(url):
        url = await url

    offset = (
        _local_io_call("consultar tamanho do parcial", os.path.getsize, part)
        if await rodar("scan", os.path.exists, part)
        else 0
    )

    req_headers = dict(headers or {})
    # Com Content-Length conferido, o corpo precisa vir sem compressão.
    req_headers.setdefault("Accept-Encoding", "identity")
    req_headers["Range"] = f"bytes={offset}-"
    if offset and state.validator:
        # Se o arquivo mudou no servidor, ele responde 200 com o conteúdo
        # inteiro (e não 206), e abaixo recomeçamos do zero.
        req_headers["If-Range"] = state.validator

    already_complete = False
    written = 0
    target: int | None = None
    verified = False

    async with client.stream(
        "GET", url, headers=req_headers, timeout=timeout or DEFAULT_TIMEOUT
    ) as response:
        status = response.status_code

        if status == 416:
            total = _parse_unsatisfied_total(response.headers.get("content-range"))
            if total is None:
                # Alguns CDNs devolvem 416 sem Content-Range quando o parcial
                # já está completo. O total observado antes da interrupção é
                # seguro para essa mesma chamada e evita baixar tudo de novo.
                total = state.total or expected_size
            if offset and total is not None and offset == total:
                already_complete = True  # o parcial já é o arquivo inteiro
                target, written, verified = total, offset, True
            else:
                _remove_partial_or_raise(part)
                state.reset()
                raise _Retry("HTTP 416 com parcial incompatível; recomeçando do zero")
        else:
            _check_status(response)

            if status == 206:
                crange = _parse_content_range(response.headers.get("content-range"))
                if crange is None or crange[0] != offset:
                    _remove_partial_or_raise(part)
                    state.reset()
                    raise _Retry("Content-Range incompatível com o parcial local")
                total = crange[2]
                if total is None:
                    length = _int_header(response.headers, "content-length")
                    total = offset + length if length is not None else None
                mode = "ab" if offset else "wb"
            else:
                # 200: o servidor ignorou o Range (ou o arquivo mudou).
                total = _int_header(response.headers, "content-length")
                offset = 0
                mode = "wb"

            encoding = response.headers.get("content-encoding", "identity").lower()
            if encoding not in ("", "identity"):
                total = None  # Content-Length descreve o corpo comprimido

            if total == 0:
                # 200 declarando zero bytes: sem áudio, nomeado já --
                # e sem gravar total=0 no estado, senão a tentativa
                # seguinte (link novo, corpo de verdade) morria em
                # "tamanho total mudou entre tentativas".
                raise _Retry(f"HTTP {status} sem áudio (corpo vazio)")
            if total is not None:
                if state.total is not None and state.total != total:
                    _remove_partial_or_raise(part)
                    state.reset()
                    raise _Retry("tamanho total mudou entre tentativas")
                if expected_size is not None and expected_size != total:
                    raise SizeMismatchError(
                        f"Servidor informa {total} bytes, esperado {expected_size}."
                    )
                state.total = total
            target = total if total is not None else expected_size
            verified = target is not None

            if state.validator is None:
                etag = response.headers.get("etag", "")
                last_modified = response.headers.get("last-modified", "")
                if etag and not etag.startswith("W/"):
                    state.validator = etag
                elif last_modified:
                    state.validator = last_modified

            written = offset
            overrun = False
            # O arquivo é deliberadamente sem buffer: se a conexão cair no
            # meio do aiter_bytes(), a próxima tentativa precisa enxergar no
            # filesystem exatamente os bytes já recebidos para montar o Range
            # correto. O fsync abaixo continua garantindo persistência.
            with _open_local_file(part, mode, buffering=0) as fh:
                # Escritor coalescido com fila limitada: a rede não espera a
                # escrita de cada pedaço, mas o parcial continua refletindo
                # exatamente os bytes recebidos ao fim de cada tentativa
                # (fechar drena a fila antes do fsync, também em erro).
                escritor = _EscritorCoalescido(fh)
                try:
                    # Os helpers aiter_bytes/aiter_raw podem agrupar um chunk
                    # até confirmar o fim do stream; em uma queda isso perde
                    # bytes já entregues pelo transporte. A iteração direta do
                    # stream preserva cada chunk bruto. O fallback mantém
                    # compatibilidade com respostas reduzidas usadas por
                    # clientes/testes externos.
                    stream = getattr(response, "stream", None)
                    if stream is not None and hasattr(stream, "__aiter__"):
                        chunks = stream
                    elif hasattr(response, "aiter_raw"):
                        chunks = response.aiter_raw(chunk_size)
                    else:
                        chunks = response.aiter_bytes(chunk_size)
                    recebidos_tentativa = 0
                    async for chunk in _chunks_com_primeiro_byte(
                        chunks, primeiro_byte_timeout_s, status
                    ):
                        _check_abort(should_abort)
                        if not chunk:
                            continue
                        recebidos_tentativa += len(chunk)
                        await escritor.enviar(chunk)
                        await rede.consumir(len(chunk))  # --limit-rate
                        written += len(chunk)
                        state.received += len(chunk)
                        if target is not None and written > target:
                            overrun = True
                            break
                        if on_progress is not None:
                            on_progress(written, target)
                except BaseException:
                    # A ReadError pode acontecer depois de vários chunks. Não
                    # deixe a fila do escritor decidir se a próxima Range
                    # começa em zero ou no ponto real da interrupção: drena
                    # tudo que já chegou e sincroniza antes de relançar. Um
                    # erro de escrita durante a drenagem sobe no lugar (é o
                    # erro local, não retentável como rede).
                    try:
                        await escritor.fechar()
                    except BaseException:
                        await loop.run_in_executor(
                            escrita_executor(),
                            _local_io_call,
                            "sincronizar arquivo parcial",
                            _flush_and_fsync,
                            fh,
                        )
                        raise
                    await loop.run_in_executor(
                        escrita_executor(),
                        _local_io_call,
                        "sincronizar arquivo parcial",
                        _flush_and_fsync,
                        fh,
                    )
                    raise
                await escritor.fechar()
                await loop.run_in_executor(
                    escrita_executor(),
                    _local_io_call,
                    "sincronizar arquivo parcial",
                    _flush_and_fsync,
                    fh,
                )

            if overrun:
                _remove_partial_or_raise(part)
                state.reset()
                raise _Retry("recebeu mais bytes do que o tamanho esperado")
            if recebidos_tentativa == 0 and not (
                target is not None and written >= target and written > 0
            ):
                # 200/206 que termina sem byte nenhum é falha
                # nomeada e retentável (link novo na próxima
                # tentativa), nunca arquivo vazio "concluído" nem
                # retomada infinita do mesmo offset.
                raise _Retry(f"HTTP {status} sem áudio (corpo vazio)")
            if target is not None and written < target:
                # O parcial é mantido: a próxima tentativa retoma por Range.
                raise _Retry(f"download incompleto ({written}/{target} bytes)")

    digest = await loop.run_in_executor(
        escrita_executor(),
        _local_io_call,
        "finalizar arquivo baixado",
        _finalize,
        part,
        dest,
        expected_sha256,
        compute_sha256,
    )
    if already_complete and on_progress is not None:
        on_progress(written, target)
    return DownloadResult(
        path=dest, size=written, attempts=0, size_verified=verified, sha256=digest
    )


def _iter_chunks(response: Any) -> Any:
    """Chunks brutos da resposta, na mesma ordem de preferência do fluxo único."""
    stream = getattr(response, "stream", None)
    if stream is not None and hasattr(stream, "__aiter__"):
        return stream
    if hasattr(response, "aiter_raw"):
        return response.aiter_raw(DEFAULT_CHUNK_SIZE)
    return response.aiter_bytes(DEFAULT_CHUNK_SIZE)


def _divide_em_faixas(total: int, n_parts: int) -> list[tuple[int, int]]:
    """Divide ``total`` bytes em até ``n_parts`` faixas contíguas ``(ini, fim)``."""
    if total <= 0:
        return []
    tamanho = -(-total // max(1, n_parts))  # teto da divisão
    faixas = []
    inicio = 0
    while inicio < total:
        fim = min(total - 1, inicio + tamanho - 1)
        faixas.append((inicio, fim))
        inicio = fim + 1
    return faixas


async def _download_em_partes(
    client: httpx.AsyncClient,
    url_source: UrlSource,
    dest: str,
    part: str,
    n_parts: int,
    state: _State,
    *,
    expected_size: int | None,
    expected_sha256: str | None,
    compute_sha256: bool,
    headers: Mapping[str, str] | None,
    timeout: httpx.Timeout | None,
    on_progress: Optional[Callable[[int, Optional[int]], None]],
    should_abort: Optional[Callable[[], bool]],
    min_size: int,
    primeiro_byte_timeout_s: float = PRIMEIRO_BYTE_TIMEOUT_S,
) -> DownloadResult:
    """Baixa ``dest`` em faixas de bytes, uma conexão por faixa.

    Levanta ``_PartsIndisponivel`` quando o servidor ou o arquivo não servem
    (sem Range, tamanho desconhecido, arquivo pequeno, arquivo mudou no meio).
    Os erros de rede sobem como ``httpx``/``_Retry`` para o chamador voltar ao
    fluxo único. Erros de disco e ``DownloadAborted`` sobem direto.
    """
    loop = asyncio.get_running_loop()
    url = url_source() if callable(url_source) else url_source
    if inspect.isawaitable(url):
        url = await url

    base_headers = dict(headers or {})
    base_headers.setdefault("Accept-Encoding", "identity")
    limite = timeout or DEFAULT_TIMEOUT

    # Sonda: 1 byte pedindo Range. Só 206 com Content-Range e total conhecido
    # garante que o servidor entende faixas de bytes.
    _check_abort(should_abort)
    async with client.stream(
        "GET", url, headers={**base_headers, "Range": "bytes=0-0"}, timeout=limite
    ) as resp:
        status = resp.status_code
        if status == 200:
            raise _PartsIndisponivel("o servidor não aceita pedir partes do arquivo")
        if status != 206:
            _check_status(resp)
            raise _PartsIndisponivel(f"HTTP {status} ao testar partes")
        crange = _parse_content_range(resp.headers.get("content-range"))
        encoding = resp.headers.get("content-encoding", "identity").lower()
        etag = resp.headers.get("etag", "")
        last_modified = resp.headers.get("last-modified", "")
        # Sonda também tem teto de primeiro byte e exige o byte
        # pedido: 206 sem corpo não é suporte a partes, e esperar o
        # read timeout genérico segurava a faixa à toa. Sem byte,
        # volta já ao fluxo único (link novo na próxima tentativa).
        try:
            corpo_sonda = await asyncio.wait_for(resp.aread(), primeiro_byte_timeout_s)
        except asyncio.TimeoutError:
            raise _PartsIndisponivel(
                f"HTTP {status} sem áudio na sonda de partes: "
                f"nenhum byte em {primeiro_byte_timeout_s:g}s",
                avisar=False,
            ) from None
        if status == 206 and not corpo_sonda:
            raise _PartsIndisponivel(
                "HTTP 206 sem áudio na sonda de partes (corpo vazio)",
                avisar=False,
            )

    if crange is None or crange[0] != 0 or crange[2] is None:
        raise _PartsIndisponivel("o servidor não informou o tamanho total")
    if encoding not in ("", "identity"):
        raise _PartsIndisponivel("resposta comprimida; sem partes")
    total = crange[2]
    if expected_size is not None and expected_size != total:
        raise SizeMismatchError(
            f"Servidor informa {total} bytes, esperado {expected_size}."
        )
    if total < max(min_size, 2):
        raise _PartsIndisponivel("arquivo pequeno demais para partes", avisar=False)

    validator = etag if etag and not etag.startswith("W/") else last_modified
    state.total = total
    state.validator = validator or None
    faixas = _divide_em_faixas(total, n_parts)

    def _prealoca() -> int:
        # Um fd só para todas as faixas: cada uma grava com os.pwrite no seu
        # offset, sem seek compartilhado nem um handle por parte.
        fd = _local_io_call(
            "abrir arquivo segmentado",
            os.open,
            part,
            # O_BINARY: sem ele, no Windows o fd abre em modo texto e
            # expande LF para CRLF, corrompendo os offsets das partes.
            os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0),
            0o666,
        )
        try:
            _local_io_call("pré-alocar arquivo segmentado", os.ftruncate, fd, total)
        except BaseException:
            os.close(fd)
            raise
        return fd

    fd_partes = await loop.run_in_executor(
        escrita_executor(), _local_io_call, "pré-alocar arquivo segmentado", _prealoca
    )

    # HTTP/2 junta tudo numa só conexão TCP: para ter conexões de verdade,
    # as partes usam um cliente HTTP/1.1 próprio (fechado ao fim).
    cliente_proprio: httpx.AsyncClient | None = None
    pclient = client
    if http2_ativo(client):
        cliente_proprio = make_client(
            http2=False,
            max_connections=len(faixas),
            max_keepalive_connections=len(faixas),
            headers=client.headers,
            timeout=limite,
            follow_redirects=True,
        )
        pclient = cliente_proprio

    baixados = 0
    escritas_em_voo: set = set()  # pwrites no executor (fechar o fd só depois)

    async def _baixa_faixa(inicio: int, fim: int) -> None:
        nonlocal baixados
        pos = inicio
        sem_progresso = 0
        # Coalescência por faixa: pedaços pequenos juntam até BLOCO_ESCRITA
        # antes do pwrite (menos idas ao executor, mesmos bytes).
        buffer = bytearray()
        buffer_inicio = inicio

        async def _descarrega() -> None:
            nonlocal buffer_inicio
            if not buffer:
                return
            bloco = bytes(buffer)
            buffer.clear()
            escrita = asyncio.ensure_future(
                loop.run_in_executor(
                    escrita_executor(),
                    _local_io_call,
                    "gravar parte segmentada",
                    _pwrite_tudo,
                    fd_partes,
                    bloco,
                    buffer_inicio,
                )
            )
            escritas_em_voo.add(escrita)
            escrita.add_done_callback(escritas_em_voo.discard)
            # Shield: cancelar a faixa não cancela o Future do executor
            # (a thread seguiria gravando e o callback tiraria a escrita
            # do conjunto de espera antes de ela terminar de verdade).
            await asyncio.shield(escrita)
            buffer_inicio = pos

        while pos <= fim:
            _check_abort(should_abort)
            req = {**base_headers, "Range": f"bytes={pos}-{fim}"}
            if validator:
                req["If-Range"] = validator
            antes = pos
            try:
                async with pclient.stream("GET", url, headers=req, timeout=limite) as r:
                    if r.status_code != 206:
                        if r.status_code in (408, 425, 429) or r.status_code >= 500:
                            raise _Retry(
                                f"HTTP {r.status_code}",
                                retry_after=_retry_after(r.headers),
                            )
                        raise _PartsIndisponivel(
                            f"HTTP {r.status_code} ao baixar uma parte"
                        )
                    cr = _parse_content_range(r.headers.get("content-range"))
                    if cr is None or cr[0] != pos or cr[1] != fim or cr[2] != total:
                        raise _PartsIndisponivel("Content-Range inesperado numa parte")
                    async for chunk in _chunks_com_primeiro_byte(
                        _iter_chunks(r), primeiro_byte_timeout_s, r.status_code
                    ):
                        _check_abort(should_abort)
                        if not chunk:
                            continue
                        chunk = chunk[: fim - pos + 1]  # nunca passa da faixa
                        if not buffer:
                            buffer_inicio = pos
                        buffer.extend(chunk)
                        pos += len(chunk)
                        baixados += len(chunk)
                        state.received += len(chunk)
                        if len(buffer) >= BLOCO_ESCRITA:
                            await _descarrega()
                        await rede.consumir(len(chunk))  # --limit-rate
                        if on_progress is not None:
                            on_progress(baixados, total)
                        if pos > fim:
                            break
                    await _descarrega()
            except (_Retry, httpx.TransportError) as exc:
                if "sem áudio" in str(exc):
                    # Repetir o mesmo link nas partes não recupera:
                    # volta já ao fluxo único, que pede link novo ao
                    # chamador na tentativa seguinte.
                    await _descarrega()
                    raise _PartsIndisponivel(str(exc), avisar=False) from exc
                # O que já chegou precisa estar no disco antes de retomar a
                # faixa de `pos` (senão fica um buraco de zeros no meio).
                await _descarrega()
                sem_progresso = 0 if pos > antes else sem_progresso + 1
                if sem_progresso >= PARTS_TENTATIVAS:
                    raise
                espera = (
                    exc.retry_after
                    if isinstance(exc, _Retry) and exc.retry_after is not None
                    else _backoff(sem_progresso or 1, 1.0, 8.0)
                )
                async with vigiar_async(
                    "aguardando nova tentativa",
                    servico="Qobuz",
                    motivo=motivo_de_status(429)
                    if isinstance(exc, _Retry) and exc.retry_after is not None
                    else "reconectando",
                    tentativa=sem_progresso + 1,
                    espera_conhecida=espera,
                ) as espera_demora:
                    await vigia_padrao().dormir_async(espera, espera_demora)
                continue
            if pos <= fim:
                # Resposta terminou antes da faixa: tenta a parte que falta.
                sem_progresso = 0 if pos > antes else sem_progresso + 1
                if sem_progresso >= PARTS_TENTATIVAS:
                    raise _Retry(
                        "parte incompleta"
                        if pos > antes
                        else "HTTP 206 sem áudio numa parte (corpo vazio)"
                    )

    tarefas = [asyncio.ensure_future(_baixa_faixa(i, f)) for i, f in faixas]
    try:
        try:
            await asyncio.gather(*tarefas)
        except BaseException:
            for tarefa in tarefas:
                tarefa.cancel()
            await asyncio.gather(*tarefas, return_exceptions=True)
            raise
        if baixados != total:
            raise _Retry(f"download incompleto ({baixados}/{total} bytes)")

        await loop.run_in_executor(
            escrita_executor(),
            _local_io_call,
            "sincronizar arquivo segmentado",
            os.fsync,
            fd_partes,
        )
    finally:
        # Nenhum pwrite pode estar em voo ao fechar o fd (a thread gravaria
        # num descritor já reusado por outro arquivo) -- nem se o
        # cancelamento chegar durante a própria limpeza; ele é relançado
        # depois de fechar.
        _cancelado_na_limpeza = False
        while escritas_em_voo:
            try:
                await asyncio.shield(
                    asyncio.gather(*escritas_em_voo, return_exceptions=True)
                )
            except asyncio.CancelledError:
                _cancelado_na_limpeza = True
        try:
            os.close(fd_partes)
        except OSError:
            pass  # fechar é limpeza; o erro real já subiu (ou não houve)
        if _cancelado_na_limpeza:
            raise asyncio.CancelledError()
        if cliente_proprio is not None:
            try:
                await cliente_proprio.aclose()
            except Exception as exc:  # pragma: no cover - só diagnóstico
                logger.debug("Falha ao fechar o cliente das partes: %s", exc)

    digest = await loop.run_in_executor(
        escrita_executor(),
        _local_io_call,
        "finalizar arquivo segmentado",
        _finalize,
        part,
        dest,
        expected_sha256,
        compute_sha256,
    )
    return DownloadResult(
        path=dest,
        size=total,
        attempts=1,
        size_verified=True,
        sha256=digest,
        parts=len(faixas),
    )


def _flush_and_fsync(fh: Any) -> None:
    fh.flush()
    os.fsync(fh.fileno())


def _finalize(
    part: str, dest: str, expected_sha256: str | None, compute_sha256: bool
) -> str | None:
    """Confere o checksum (se pedido) e promove ``part`` -> ``dest``."""
    digest = None
    if expected_sha256 or compute_sha256:
        digest = fileio.sha256_file(part)
        if expected_sha256 and digest != expected_sha256.strip().lower():
            raise ChecksumMismatchError(
                f"SHA-256 difere do esperado (obtido {digest[:12]}…)."
            )
    fileio.replace_atomic(part, dest)
    fileio.fsync_dir(os.path.dirname(os.path.abspath(dest)))
    return digest
