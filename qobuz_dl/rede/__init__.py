# ==============================================================================
# MÓDULO: rede.py (QOBUZ-DL-ULTRA)
# DESCRIÇÃO: Opções de rede que valem para o programa inteiro:
#   - PROXY (`--proxy URL`, variável QOBUZ_DL_PROXY, `proxy` no config.ini):
#     vira as variáveis
#     padrão HTTP_PROXY/HTTPS_PROXY/ALL_PROXY, que o httpx (e o urllib) já
#     respeitam em todo cliente criado depois. Assim nenhum ponto do código
#     precisa conhecer o proxy. `socks5://` já vem no `httpx[http2,socks]` do núcleo.
#   - LIMITE DE BANDA (`--limit-rate 2M`, `limit_rate` no config.ini, variável
#     QOBUZ_DL_LIMIT_RATE): um balde único para TODOS os downloads em
#     paralelo (o limite é do programa, não de cada faixa). Os laços de
#     download chamam `await consumir(len(chunk))` depois de cada pedaço.
#
# DECISÕES:
#   - Só biblioteca padrão (vale no a-Shell). Sem estado fora deste módulo.
#   - `limit_rate` segue o `curl --limit-rate`: número sozinho = bytes por
#     segundo; sufixos k/m/g = 1024 (aceita "KB", "MiB" e "/s"). 0 ou vazio
#     desliga. Mínimo 1 KiB/s (abaixo disso o download pareceria travado).
#   - Credenciais do proxy nunca aparecem em mensagens (`ocultar_credenciais`).
#
# ONDE PROCURAR quando precisar mexer em algo:
#   - Formato do limite             -> `interpretar_taxa`
#   - Quais proxies são aceitos     -> `validar_proxy`
#   - Onde o limite é aplicado      -> `http_download._attempt` e
#                                      `downloader.tqdm_download_segments`
#   - Onde isto é ligado            -> `cli.async_main` (`configurar`)
# ==============================================================================
from __future__ import annotations

import asyncio
import os
import re
import threading
import time
from typing import Any, Optional
from urllib.parse import urlsplit, urlunsplit

ENV_PROXY = "QOBUZ_DL_PROXY"
ENV_LIMITE = "QOBUZ_DL_LIMIT_RATE"
TAXA_MINIMA = 1024  # bytes por segundo
ESQUEMAS_PROXY = ("http", "https", "socks5", "socks5h")
# Variáveis que o httpx e o urllib leem (maiúsculas e minúsculas).
_VARIAVEIS_PROXY = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")

_UNIDADES = {
    "": 1,
    "b": 1,
    "k": 1024,
    "kb": 1024,
    "kib": 1024,
    "m": 1024**2,
    "mb": 1024**2,
    "mib": 1024**2,
    "g": 1024**3,
    "gb": 1024**3,
    "gib": 1024**3,
}
_TAXA = re.compile(
    r"^\s*(?P<n>\d+(?:[.,]\d+)?)\s*(?P<u>[a-z]*)\s*(?:/\s*s)?\s*$", re.IGNORECASE
)


class RedeErro(ValueError):
    """Valor inválido em --proxy ou --limit-rate (a mensagem já é para a pessoa)."""


# ----------------------------------------------------------------------------
# Limite de banda
# ----------------------------------------------------------------------------
def interpretar_taxa(texto: Any) -> Optional[int]:
    """Texto como ``2M``, ``500k``, ``1.5 MiB/s`` -> bytes por segundo.

    ``None``, vazio, ``0``, ``off``, ``no`` e ``sem`` desligam o limite (None).
    Levanta ``RedeErro`` para formato desconhecido ou taxa abaixo de 1 KiB/s.
    """
    if texto is None:
        return None
    bruto = str(texto).strip()
    if bruto.lower() in ("", "0", "off", "no", "none", "sem", "false"):
        return None
    achou = _TAXA.match(bruto)
    unidade = achou.group("u").lower() if achou else None
    if achou is None or unidade not in _UNIDADES:
        raise RedeErro(
            f"limite de banda inválido: {bruto!r}. Exemplos: 500k, 2M, 1.5MiB/s "
            "(número sozinho = bytes por segundo; 0 desliga)."
        )
    valor = float(achou.group("n").replace(",", ".")) * _UNIDADES[unidade]
    taxa = int(valor)
    if taxa <= 0:
        return None
    if taxa < TAXA_MINIMA:
        raise RedeErro(
            f"limite de banda muito baixo: {bruto!r} (mínimo 1k, ou 1 KiB/s)."
        )
    return taxa


def formatar_taxa(bytes_por_s: int) -> str:
    """``2097152`` -> ``2 MiB/s`` (para mensagens)."""
    valor = float(bytes_por_s)
    for unidade in ("B/s", "KiB/s", "MiB/s", "GiB/s"):
        if valor < 1024 or unidade == "GiB/s":
            texto = f"{valor:.1f}".rstrip("0").rstrip(".")
            return f"{texto} {unidade}"
        valor /= 1024
    return f"{bytes_por_s} B/s"  # pragma: no cover


class LimitadorBanda:
    """Balde simples: cada pedaço reserva o seu tempo na fila de bytes.

    Cada chamada de :meth:`reservar` empurra "o próximo instante livre" para
    frente em ``n / taxa`` segundos e devolve quanto tempo falta até lá. Várias
    tarefas simultâneas ficam em fila e a soma nunca passa da taxa. Não deixa
    acumular crédito (uma pausa longa não vira rajada), exceto o primeiro
    pedaço, que sai sem espera.
    """

    def __init__(self, bytes_por_s: int, relogio: Any = time.monotonic) -> None:
        if bytes_por_s <= 0:
            raise ValueError("a taxa precisa ser positiva")
        self.taxa = int(bytes_por_s)
        self._relogio = relogio
        self._livre_em = 0.0
        self._trava = threading.Lock()

    def reservar(self, n: int) -> float:
        """Reserva ``n`` bytes e devolve os segundos a esperar antes de seguir."""
        if n <= 0:
            return 0.0
        with self._trava:
            agora = self._relogio()
            inicio = max(self._livre_em, agora)
            self._livre_em = inicio + n / self.taxa
            return max(0.0, inicio - agora)


_limitador: Optional[LimitadorBanda] = None
_configurado = False  # o CLI ja aplicou proxy/limite (nao e so import)


def definir_limite(bytes_por_s: Optional[int]) -> None:
    """Liga (ou, com None, desliga) o limite global de banda."""
    global _limitador
    _limitador = LimitadorBanda(bytes_por_s) if bytes_por_s else None


def configurado() -> bool:
    """True depois que o CLI aplicou proxy/limite via `configurar`."""
    return _configurado


def limite_atual() -> Optional[int]:
    """Bytes por segundo em vigor, ou None."""
    return _limitador.taxa if _limitador else None


async def consumir(n: int) -> None:
    """Espera o necessário para respeitar o limite; sem limite, volta na hora."""
    limitador = _limitador
    if limitador is None:
        return
    espera = limitador.reservar(n)
    if espera >= 4.0:
        # Pausa conhecida longa do limite de banda: avisa de imediato.
        from qobuz_dl.auxiliares.demora import vigia_padrao, vigiar_async

        async with vigiar_async(
            "aguardando o limite de banda",
            motivo="pausa",
            espera_conhecida=espera,
        ) as espera_demora:
            await vigia_padrao().dormir_async(espera, espera_demora)
    elif espera > 0.002:
        await asyncio.sleep(espera)


# ----------------------------------------------------------------------------
# Proxy
# ----------------------------------------------------------------------------
def ocultar_credenciais(url: str) -> str:
    """``http://user:senha@host:8080`` -> ``http://***@host:8080``."""
    try:
        partes = urlsplit(url)
    except ValueError:
        return "<proxy inválido>"
    if "@" not in partes.netloc:
        return url
    host = partes.netloc.rsplit("@", 1)[1]
    return urlunsplit(partes._replace(netloc=f"***@{host}"))


def validar_proxy(texto: Any) -> Optional[str]:
    """Devolve a URL do proxy limpa, ou None se vazia. ``RedeErro`` se inválida.

    Aceita ``http://``, ``https://``, ``socks5://`` e ``socks5h://``; sem
    esquema (``host:8080``) assume ``http://``.
    """
    bruto = (str(texto) if texto is not None else "").strip()
    if not bruto or bruto.lower() in ("0", "off", "no", "none", "sem", "false"):
        return None
    if "://" not in bruto:
        bruto = f"http://{bruto}"
    try:
        partes = urlsplit(bruto)
        _ = partes.port  # levanta ValueError se a porta for inválida
    except ValueError:
        raise RedeErro(
            "proxy inválido (porta?). Exemplo: --proxy http://127.0.0.1:8080"
        ) from None
    if partes.scheme.lower() not in ESQUEMAS_PROXY or not partes.hostname:
        raise RedeErro(
            f"proxy inválido: {ocultar_credenciais(bruto)!r}. Use "
            "http://, https://, socks5:// ou socks5h:// (ex.: http://127.0.0.1:8080)."
        )
    return bruto


def aplicar_proxy(url: Optional[str]) -> None:
    """Põe o proxy nas variáveis de ambiente que o httpx lê. None não mexe."""
    if not url:
        return
    for nome in _VARIAVEIS_PROXY:
        os.environ[nome] = url
        os.environ[nome.lower()] = url
    # Um NO_PROXY herdado do sistema continua valendo (ex.: localhost).


# ----------------------------------------------------------------------------
# Ponto único usado pelo cli
# ----------------------------------------------------------------------------
def configurar(
    *,
    proxy: Any = None,
    proxy_config: Any = None,
    limite: Any = None,
    limite_config: Any = None,
    ambiente: Optional[dict] = None,
) -> dict:
    """Aplica proxy e limite. Precedência: flag > variável QOBUZ_DL_* > config.

    A mesma precedência do tidal-dl-ultra (`net.proxy_efetivo`) e dos hooks
    dos dois programas. Sem flag/variável/config, um `HTTPS_PROXY` herdado
    do sistema continua valendo (o httpx o lê sozinho).

    Devolve ``{"proxy": url|None, "taxa": bytes_por_s|None}``. Levanta
    ``RedeErro`` com mensagem pronta se algum valor for inválido.
    """
    env = os.environ if ambiente is None else ambiente
    if proxy not in (None, ""):
        bruto_proxy = proxy
    elif env.get(ENV_PROXY):
        bruto_proxy = env.get(ENV_PROXY)
    else:
        bruto_proxy = proxy_config
    url = validar_proxy(bruto_proxy)
    aplicar_proxy(url)
    if limite not in (None, ""):
        bruto = limite
    elif env.get(ENV_LIMITE):
        bruto = env.get(ENV_LIMITE)
    else:
        bruto = limite_config
    taxa = interpretar_taxa(bruto)
    definir_limite(taxa)
    global _configurado
    _configurado = True
    return {"proxy": url, "taxa": taxa}
