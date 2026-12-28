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


try:
    from ultra_core.apple.capa import (
        extrair_essencia_album as extrair_essencia_album,
    )
except ImportError:  # ultra-core publicado antigo: sem essência de álbum
    extrair_essencia_album = extrair_essencia

from qobuz_dl.apple_vocabulario import VOCABULARIO_QOBUZ
from qobuz_dl.http_download import make_client

globals().update(
    {nome: valor for nome, valor in vars(_nucleo).items() if not nome.startswith("__")}
)


async def get_apple_hq_cover(*args: Any, **kwargs: Any) -> Any:
    """Busca da capa Apple com o vocabulário/cliente do Qobuz (ver núcleo)."""
    kwargs.setdefault("vocabulario", VOCABULARIO_QOBUZ)
    kwargs.setdefault("fabrica_cliente", make_client)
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
