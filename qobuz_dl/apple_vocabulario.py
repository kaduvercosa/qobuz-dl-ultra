"""Vocabulário do Qobuz p/ a capa Apple compartilhada (ultra-core).

A busca/prova de identidade/links vivem em ``ultra_core.apple`` (lote 5
da paridade com o tidal-dl-ultra); aqui fica só o que é deste programa:
nome nas mensagens de recusa, variáveis de ambiente históricas e a pasta
de config onde o diário de erros mora. Com este vocabulário, a saída é
idêntica à de antes da extração.
"""

from __future__ import annotations

from typing import Optional

from ultra_core.apple import VocabularioApple


def _pasta_config() -> Optional[str]:
    # Import tardio: utils importa os shims da Apple.
    from qobuz_dl.utils import get_config_paths

    return get_config_paths()["config_path"]


VOCABULARIO_QOBUZ = VocabularioApple(
    nome_servico="Qobuz",
    artigo="da",
    artigo_definido="a",
    preposicao="na",
    env_modo="QOBUZ_DL_APPLE_COVER_MATCH",
    env_erros="QOBUZ_DL_APPLE_COVER_ERROS",
    pasta_config=_pasta_config,
)
