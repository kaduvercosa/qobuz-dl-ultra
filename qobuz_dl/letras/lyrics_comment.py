"""Shim de compatibilidade: linha de origem da letra no COMMENT.

A linha mora no slot 07.1 do registro de categorias do COMMENT
(``qobuz_dl.tags.comentario``): trocar a letra troca o slot no lugar,
sem descer para o fim absoluto nem passar da nota do usuário (08).
Com o ultra-core publicado o motor de letras do núcleo ainda anexava
a linha no fim, então ``merge_flac``/``merge_mp3`` daqui (propagados
ao módulo do núcleo, que é o objeto que o motor usa) fazem a troca
pela ponte de slots; com o núcleo novo é o mesmo contrato.

A implementação vive no pacote `ultra-core` (núcleo compartilhado com o
tidal-dl-ultra, Fase 1). Este módulo reexporta tudo do módulo do núcleo
— inclusive os objetos de estado (cooldowns e orçamento do HTTP
resiliente são os mesmos que o núcleo usa por dentro) — e propaga
atribuições para lá, para mocks e ajustes via nome antigo continuarem
valendo. Remover numa versão futura, quando os imports apontarem direto
para `ultra_core`.
"""

from __future__ import annotations

import sys as _sys
import types as _types
from typing import Any

from ultra_core.letras import comentario as _nucleo
from ultra_core.letras.comentario import (
    _SEPARATOR as _SEPARATOR,
)
from ultra_core.letras.comentario import (
    _SOURCE_RE as _SOURCE_RE,
)
from ultra_core.letras.comentario import (
    _SPLIT_RE as _SPLIT_RE,
)
from ultra_core.letras.comentario import (
    PREFIX as PREFIX,
)
from ultra_core.letras.comentario import (
    build_line as build_line,
)
from ultra_core.letras.comentario import (
    separator_of as separator_of,
)
from ultra_core.letras.comentario import (
    source_from_comment as source_from_comment,
)
from ultra_core.letras.comentario import (
    split_segments as split_segments,
)

from qobuz_dl.tags import comentario as _comentario

# Nomes privados e módulos importados que o `import *` não traz, mas que
# código e testes acessam via este módulo (ex.: `resilient_http.time`).
globals().update(
    {nome: valor for nome, valor in vars(_nucleo).items() if not nome.startswith("__")}
)


def _linhas_letra(values: Any) -> list[str]:
    linhas: list[str] = []
    for linha in _comentario.analisar_comentario(values):
        if linha.slot == "letra" and linha.texto not in linhas:
            linhas.append(linha.texto)
    return linhas


def extract_flac_lines(values: Any) -> list[str]:
    """Linhas de origem da letra (slot 07.1, legado inclusive)."""
    return _linhas_letra(values)


def extract_mp3_segments(text: Any) -> list[str]:
    """Trechos de origem da letra de um COMM ID3 (slot 07.1)."""
    return _linhas_letra(text)


def merge_flac(values: Any, line: str) -> str:
    """COMMENT Vorbis com a letra trocada no slot 07.1 (nota em 08)."""
    return _comentario.mesclar_comentario(values, {"letra": line})


def merge_mp3(text: Any, line: str) -> str:
    """COMM ID3 com a letra trocada no slot 07.1 (nota em 08).

    Preserva o formato: uma linha por item (novo) ou ``" | "``
    (antigo), com as partes na ordem canônica. Com nota do usuário
    sai uma linha por item mesmo no formato antigo, senão a nota
    seria relida como valor da letra e sumiria na troca seguinte.
    """
    texto = text if isinstance(text, str) else "\n".join(str(p) for p in text or [])
    linhas = _comentario.linhas_mescladas_comentario(texto, {"letra": line})
    tem_nota = any(
        not linha.tecnica for linha in _comentario.analisar_comentario(linhas)
    )
    separador = "\n" if tem_nota else separator_of(texto)
    return separador.join(linhas)


# O motor de letras do núcleo chama ``merge_flac``/``merge_mp3`` no
# módulo dele (``ultra_core.letras.comentario``): propagar a troca de
# slot para lá é o que faz o caminho ``lyrics``/download respeitar o
# endereço fixo também com o núcleo publicado. Com o núcleo novo as
# funções daqui delegam à ponte, que delega ao registro dele.
_nucleo.merge_flac = merge_flac
_nucleo.merge_mp3 = merge_mp3
_nucleo.extract_flac_lines = extract_flac_lines
_nucleo.extract_mp3_segments = extract_mp3_segments


class _ModuloShim(_types.ModuleType):
    """Propaga atribuições ao módulo do núcleo (ex.: mocks em testes)."""

    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if hasattr(_nucleo, nome):
            setattr(_nucleo, nome, valor)


_sys.modules[__name__].__class__ = _ModuloShim
