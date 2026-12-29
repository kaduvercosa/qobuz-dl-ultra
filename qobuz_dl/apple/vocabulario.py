"""Vocabulário do Qobuz p/ a capa Apple compartilhada (ultra-core).

A busca/prova de identidade/links vivem em ``ultra_core.apple`` (lote 5
da paridade com o tidal-dl-ultra); aqui fica só o que é deste programa:
nome nas mensagens de recusa, variáveis de ambiente históricas e a pasta
de config onde os diários de erros moram (``apple_cover_erros.json`` e,
no núcleo novo, ``diario_erros.json`` ao lado dele). Com este
vocabulário, a saída é idêntica à de antes da extração.
"""

from __future__ import annotations

import dataclasses
from typing import Any, Optional

from ultra_core.apple import VocabularioApple

from qobuz_dl.auxiliares.diario_erros import ENV_DIARIO_QOBUZ


def _pasta_config() -> Optional[str]:
    # Import tardio: utils importa os shims da Apple.
    from qobuz_dl.utils import get_config_paths

    return get_config_paths()["config_path"]


def _vocabulario_qobuz() -> VocabularioApple:
    campos: dict[str, Any] = {
        "nome_servico": "Qobuz",
        "artigo": "da",
        "artigo_definido": "a",
        "preposicao": "na",
        "env_modo": "QOBUZ_DL_APPLE_COVER_MATCH",
        "env_erros": "QOBUZ_DL_APPLE_COVER_ERROS",
        "pasta_config": _pasta_config,
    }
    # Diário que aprende (núcleo pós-#100): a variável é a deste
    # programa (``QOBUZ_DL_DIARIO_ERROS``; a ponte do diário também
    # honra ``ULTRA_DIARIO_ERROS`` quando a do Qobuz não está
    # definida, e é ela que entrega a instância p/ capa/letras). O
    # núcleo publicado antigo não conhece o campo: sem ele, o
    # vocabulário é o de sempre e nada quebra no editável.
    if "env_diario" in {campo.name for campo in dataclasses.fields(VocabularioApple)}:
        campos["env_diario"] = ENV_DIARIO_QOBUZ
    return VocabularioApple(**campos)


VOCABULARIO_QOBUZ = _vocabulario_qobuz()
