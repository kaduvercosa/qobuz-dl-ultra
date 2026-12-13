# ==============================================================================
# provedores_letra.py
# ------------------------------------------------------------------------------
# Nomes das fontes de letra e a leitura de `--provedor` / `lyrics_providers`.
# Só biblioteca padrão de propósito: o parser de comandos (`commands.py`) usa
# isto para validar a opção sem carregar rede, tags nem capas.
#
# ONDE PROCURAR quando precisar mexer em algo:
#   - fonte nova de letra: some o nome em PROVEDORES_DE_LETRA/PROVEDORES_ROTULOS
#     (na ordem da cascata de `LyricsEngine.PROVIDERS`) e crie o `_provider_<nome>`;
#   - apelido ou erro de digitação aceito: _APELIDOS_PROVEDOR;
#   - como o motor aplica a escolha: `LyricsEngine._provedores_ativos`.
# ==============================================================================

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# # Fontes de letra que a busca pode usar, na ordem da cascata
# # (`LyricsEngine.PROVIDERS`). Escolher só algumas não muda essa ordem.
PROVEDORES_DE_LETRA: tuple[str, ...] = (
    "qobuz",
    "lrcred",
    "betterlyrics",
    "binilyrics",
    "musixmatch",
    "unison",
    "lyricsplus",
    "simpmusic",
    "lrclib",
    "kugou",
    "megalobiz",
)
PROVEDORES_ROTULOS: dict[str, str] = {
    "qobuz": "Qobuz",
    "lrcred": "LrcRed",
    "betterlyrics": "BetterLyrics",
    "binilyrics": "BiniLyrics",
    "lyricsplus": "LyricsPlus",
    "simpmusic": "SimpMusic",
    "musixmatch": "Musixmatch",
    "lrclib": "LRCLIB",
    "unison": "Unison",
    "kugou": "KuGou",
    "megalobiz": "Megalobiz",
}
# # Grafias aceitas além do nome certo (inclui erros comuns de digitação).
_APELIDOS_PROVEDOR = {
    "musicmatch": "musixmatch",
    "musix": "musixmatch",
    "mxm": "musixmatch",
    "bini": "binilyrics",
    "binylyrics": "binilyrics",
    "binilyric": "binilyrics",
    "lrc": "lrclib",
    "lrc.red": "lrcred",
    "lrc-red": "lrcred",
    "lrc_red": "lrcred",
    "better-lyrics": "betterlyrics",
    "lyrics-plus": "lyricsplus",
    "simp-music": "simpmusic",
    "ku-gou": "kugou",
}


def normalizar_provedores_de_letra(valor: Any) -> tuple[str, ...]:
    """Converte "musixmatch,lrclib" (ou uma lista) na tupla de nomes certos.

    A saída segue a ordem da cascata e não repete nome. Vazio, "todos" ou "all"
    devolvem () = todas as fontes. Nome desconhecido levanta ValueError com a
    lista dos válidos (mensagem pronta para o usuário).
    """
    if valor is None:
        return ()
    if isinstance(valor, str):
        pedacos: list[str] = [valor]
    else:
        pedacos = [str(p) for p in valor]
    escolhidos: set[str] = set()
    for pedaco in pedacos:
        for nome in pedaco.replace(";", ",").replace(" ", ",").split(","):
            nome = nome.strip().lower()
            if not nome:
                continue
            if nome in ("todos", "todas", "all"):
                return ()
            nome = _APELIDOS_PROVEDOR.get(nome, nome)
            if nome not in PROVEDORES_DE_LETRA:
                raise ValueError(
                    f"provedor de letra desconhecido: '{nome}' "
                    f"(valores: {', '.join(PROVEDORES_DE_LETRA)})"
                )
            escolhidos.add(nome)
    return tuple(n for n in PROVEDORES_DE_LETRA if n in escolhidos)


@dataclass(frozen=True)
class OpcoesLetra:
    """Contrato de opções da pilha de letras (duck-typed).

    É tudo que `LyricsEngine` e `ExtraLyricsProviders` leem de um objeto de
    configurações: qualquer objeto com estes três atributos serve (o
    `QobuzDLSettings` do qobuz-dl-ultra já os tem, com os mesmos padrões).
    Quem chama resolve config.ini/CLI e entrega as opções prontas; a pilha
    de letras não lê arquivo de configuração. Este é o contrato que o
    futuro pacote `ultra-core` vai expor para os dois programas.
    """

    # Fontes permitidas, na ordem da cascata; () = todas.
    lyrics_providers: tuple[str, ...] = ()
    # Gravar sincronização por palavra quando a fonte a oferece.
    lyrics_word_sync: bool = False
    # Idioma da tradução pedida ("pt", "en"...); "" = sem tradução.
    lyrics_translation_lang: str = "pt"
