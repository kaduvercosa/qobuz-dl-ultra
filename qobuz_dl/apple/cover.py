"""Shim: capa Apple HQ (implementação em ``ultra_core.apple.capa``).

Lote 5 da paridade: a busca saiu p/ o núcleo compartilhado com o
tidal-dl-ultra. Este módulo reexporta tudo do núcleo e injeta o
vocabulário do Qobuz + a fábrica de cliente deste programa, então
comportamento e saída são idênticos aos de antes -- inclusive
``from qobuz_dl.utils import get_apple_hq_cover`` (utils reexporta daqui).
Atribuições propagam p/ o módulo do núcleo (mocks em testes).
"""

from __future__ import annotations

import sys as _sys
import types as _types
import urllib  # noqa: F401  (reexport histórico; o núcleo 0.9.2 não o expõe mais)
from typing import Any

from ultra_core.apple import capa as _nucleo
from ultra_core.apple.capa import (
    _APPLE_FALLBACK_COUNTRIES as _APPLE_FALLBACK_COUNTRIES,
)
from ultra_core.apple.capa import (
    _APPLE_SINGLE as _APPLE_SINGLE,
)
from ultra_core.apple.capa import (
    _EDICOES_ALBUM as _EDICOES_ALBUM,
)
from ultra_core.apple.capa import (
    _MARCADORES_VERSAO as _MARCADORES_VERSAO,
)
from ultra_core.apple.capa import (
    _NUMERO_DE_SERIE as _NUMERO_DE_SERIE,
)
from ultra_core.apple.capa import (
    _NUMEROS_POR_EXTENSO as _NUMEROS_POR_EXTENSO,
)
from ultra_core.apple.capa import (
    _PALAVRAS_NEUTRAS_ALBUM as _PALAVRAS_NEUTRAS_ALBUM,
)
from ultra_core.apple.capa import (
    _PAREN_MARCADOR_VERSAO as _PAREN_MARCADOR_VERSAO,
)
from ultra_core.apple.capa import (
    _ROMANOS as _ROMANOS,
)
from ultra_core.apple.capa import (
    _SEPARADORES_ARTISTAS as _SEPARADORES_ARTISTAS,
)
from ultra_core.apple.capa import (
    _SUFIXO_EDICAO_INOFENSIVO as _SUFIXO_EDICAO_INOFENSIVO,
)
from ultra_core.apple.capa import (
    _TRANSLITERACAO as _TRANSLITERACAO,
)
from ultra_core.apple.capa import (
    Optional as Optional,
)
from ultra_core.apple.capa import (
    VocabularioApple as VocabularioApple,
)
from ultra_core.apple.capa import (
    _partes_artista as _partes_artista,
)
from ultra_core.apple.capa import (
    album_titulo_completo as album_titulo_completo,
)
from ultra_core.apple.capa import (
    apple_links as apple_links,
)
from ultra_core.apple.capa import (
    apple_release_kind as apple_release_kind,
)

# Reexports explícitos (mypy enxerga; o globals() abaixo cobre o resto).
from ultra_core.apple.capa import (
    asyncio as asyncio,
)
from ultra_core.apple.capa import (
    contar_faixas_em_comum as contar_faixas_em_comum,
)
from ultra_core.apple.capa import (
    difflib as difflib,
)
from ultra_core.apple.capa import (
    edicao_album as edicao_album,
)
from ultra_core.apple.capa import (
    extrair_essencia as extrair_essencia,
)
from ultra_core.apple.capa import (
    extrair_titulo_comparavel as extrair_titulo_comparavel,
)
from ultra_core.apple.capa import (
    extrair_titulo_completo as extrair_titulo_completo,
)
from ultra_core.apple.capa import (
    faixas_equivalentes as faixas_equivalentes,
)
from ultra_core.apple.capa import (
    faixas_mesma_lista as faixas_mesma_lista,
)
from ultra_core.apple.capa import (
    make_async_client as make_async_client,
)
from ultra_core.apple.capa import (
    marcadores_versao as marcadores_versao,
)
from ultra_core.apple.capa import (
    numeros_do_titulo as numeros_do_titulo,
)
from ultra_core.apple.capa import (
    re as re,
)
from ultra_core.apple.capa import (
    score_artista as score_artista,
)
from ultra_core.apple.capa import (
    termo_de_busca as termo_de_busca,
)
from ultra_core.apple.capa import (
    titulo_album_comparavel as titulo_album_comparavel,
)
from ultra_core.apple.capa import (
    unicodedata as unicodedata,
)
from ultra_core.apple.capa import (
    vocabulario_de as vocabulario_de,
)

try:
    from ultra_core.apple.capa import (
        limpar_cache_capa as limpar_cache_capa,
    )
except ImportError:  # ultra-core < 0.9.2: sem cache de capa p/ limpar

    def limpar_cache_capa() -> None:
        """Sem efeito no núcleo antigo (não há cache de capa)."""


# Essência de álbum do núcleo novo; no publicado antigo, a comum.
# Via getattr p/ o mypy não reprovar em nenhuma das duas versões.
extrair_essencia_album = getattr(_nucleo, "extrair_essencia_album", extrair_essencia)

from qobuz_dl.apple_vocabulario import VOCABULARIO_QOBUZ
from qobuz_dl.auxiliares.diario_erros import diario_qobuz
from qobuz_dl.http_download import make_client

globals().update(
    {nome: valor for nome, valor in vars(_nucleo).items() if not nome.startswith("__")}
)

# Teto nomeado da busca (30 s, igual nos três programas): o valor da
# ponte vale nas duas versões do núcleo, mesmo se o módulo do núcleo
# também o exportar (por isso o import vem depois do globals()).
from qobuz_dl.auxiliares.diario_erros import (  # noqa: E402
    PRAZO_BUSCA_CAPA_APPLE_S as PRAZO_BUSCA_CAPA_APPLE_S,
)


def _parametros_nucleo() -> set:
    """Parâmetros que a busca do núcleo instalado aceita (compat)."""
    import inspect

    try:
        parametros = inspect.signature(_nucleo.get_apple_hq_cover).parameters
    except (TypeError, ValueError):
        return set()
    if any(
        parametro.kind is inspect.Parameter.VAR_KEYWORD
        for parametro in parametros.values()
    ):
        return set(parametros) | {"prazo_s", "diario", "fallback_capa"}
    return set(parametros)


# No núcleo antigo a consulta opcional de links do Apple Music roda
# depois de validar a capa e antes de devolver a URL: vencido o teto
# da busca, uma capa já validada não pode cair só porque os links
# demoraram. A graça é a mesma do núcleo novo (links são bônus com
# teto próprio de 5 s) e só entrega sucesso; negativa tardia continua
# sendo timeout nomeado no teto da busca.
_GRACA_LINKS_S = 5.0


async def get_apple_hq_cover(*args: Any, **kwargs: Any) -> Any:
    """Busca da capa Apple com o vocabulário/cliente do Qobuz (ver núcleo).

    Teto total de ``PRAZO_BUSCA_CAPA_APPLE_S`` (30 s) igual nos três
    programas: busca lenta que entrega em até 30 s vale; vencido, cai
    com motivo nomeado sem travar quem chama (o fallback -- capa do
    Qobuz no download, capa atual no ``tags`` -- é de quem chama).
    Com o núcleo novo, prazo/diário/fallback vão p/ dentro dele (o
    diário aprende timeout/sem resposta e o fallback usado); com o
    publicado antigo (0.10.6, sem esses parâmetros), o teto é imposto
    aqui por fora e o diário simplesmente não existe ainda.
    """
    import asyncio

    kwargs.setdefault("vocabulario", VOCABULARIO_QOBUZ)
    kwargs.setdefault("fabrica_cliente", make_client)
    prazo = kwargs.get("prazo_s")
    prazo_s = PRAZO_BUSCA_CAPA_APPLE_S if prazo is None else max(0.0, float(prazo))
    kwargs["prazo_s"] = prazo_s
    if "diario" not in kwargs:
        diario = diario_qobuz()
        if diario is not None:
            kwargs["diario"] = diario
    aceitos = _parametros_nucleo()
    if aceitos and not {"prazo_s", "diario", "fallback_capa"} <= aceitos:
        # Núcleo antigo: tira o que ele não conhece (inclusive
        # contagem de vídeos) e impõe o teto por fora -- sem isso as
        # consultas de 8 s somavam minutos segurando tags/lote.
        fallback = str(kwargs.pop("fallback_capa", "") or "")
        for nome in list(kwargs):
            if nome not in aceitos:
                kwargs.pop(nome)
        tarefa = asyncio.ensure_future(_nucleo.get_apple_hq_cover(*args, **kwargs))
        try:
            return await asyncio.wait_for(asyncio.shield(tarefa), timeout=prazo_s)
        except (asyncio.TimeoutError, TimeoutError):
            # Graça só p/ a entrega de capa já validada presa nos
            # links opcionais (ver _GRACA_LINKS_S): sucesso tardio
            # dentro da graça vale; o resto é timeout no teto.
            try:
                resultado = await asyncio.wait_for(
                    asyncio.shield(tarefa), timeout=_GRACA_LINKS_S
                )
            except (asyncio.TimeoutError, TimeoutError):
                tarefa.cancel()
                resultado = None
            if resultado is not None and resultado[0]:
                return resultado
            motivo = f"busca de capa Apple excedeu o prazo de {prazo_s:g}s"
            if fallback:
                motivo += f"; fallback: {fallback}"
            return (None, None, motivo)
    return await _nucleo.get_apple_hq_cover(*args, **kwargs)


# Wrappers deste shim: atribuição neles NÃO propaga p/ o núcleo
# (senão o núcleo passaria a chamar o wrapper: recursão).
_WRAPPERS = {"get_apple_hq_cover"}


class _ModuloShim(_types.ModuleType):
    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if nome not in _WRAPPERS and hasattr(_nucleo, nome):
            setattr(_nucleo, nome, valor)


_sys.modules[__name__].__class__ = _ModuloShim
