# ==============================================================================
# link_tags.py
# ------------------------------------------------------------------------------
# Tags de LINK: a URL pura de cada link do COMMENT, uma tag por link.
#
# Por que existe: os links ficam no COMMENT ("Faixa Qobuz: https://..."), mas
# muitos players mostram só a primeira linha de um comentário com várias linhas
# (ou cortam no meio), e copiar o texto leva junto o rótulo "Faixa Qobuz:".
# Numa tag própria a URL aparece inteira, sozinha, e dá para copiar ou abrir.
#
# As tags SEMPRE são derivadas do COMMENT já montado (que junta o que a busca
# achou agora com o que o arquivo já tinha), então os dois nunca divergem. O
# COMMENT continua com os links. Só biblioteca padrão e `apple_links`/
# `lyrics_comment` (nada de mutagen aqui; quem grava é o `metadata.py`).
#
# ONDE PROCURAR quando precisar mexer em algo:
#   - novo link (outro serviço): acrescente uma linha em LINKS e gere o rótulo
#     no COMMENT (`metadata._linhas_links_*`);
#   - nome da tag (FLAC) ou descrição (MP3): LINKS;
#   - gravar/atualizar/remover no arquivo: `metadata._aplicar_links_flac` e
#     `metadata._aplicar_links_id3`;
#   - desligar: opção `no_link_tags` (`--no-link-tags`).
# ==============================================================================
from __future__ import annotations

from typing import Any, Optional

from qobuz_dl import apple_links, lyrics_comment

# (rótulo da linha no COMMENT, campo no FLAC, descrição do frame WXXX no MP3)
# Os nomes dizem "APP" no Qobuz porque são links open.qobuz.com (abrem direto no
# app); a tag `QOBUZ ALBUM URL` que já existia é a página web do álbum.
LINKS: tuple[tuple[str, str, str], ...] = (
    ("Faixa Qobuz:", "QOBUZ_APP_TRACK_URL", "Qobuz app (faixa)"),
    ("Álbum Qobuz:", "QOBUZ_APP_ALBUM_URL", "Qobuz app (álbum)"),
    ("Artista Qobuz:", "QOBUZ_APP_ARTIST_URL", "Qobuz app (artista)"),
    (apple_links.PREFIXO_FAIXA, "APPLE_MUSIC_TRACK_URL", "Apple Music (faixa)"),
    (apple_links.PREFIXO_ALBUM, "APPLE_MUSIC_ALBUM_URL", "Apple Music (álbum)"),
)

CAMPOS_VORBIS: tuple[str, ...] = tuple(campo for _, campo, _ in LINKS)

# Rótulos das linhas de link do Qobuz no COMMENT (os da Apple ficam em
# `apple_links.PREFIXOS`).
PREFIXOS_QOBUZ: tuple[str, ...] = tuple(
    prefixo for prefixo, campo, _ in LINKS if campo.startswith("QOBUZ_")
)


def abrir_url(url: str) -> bool:
    """Abre a URL no app/navegador; no a-Shell delega ao comando nativo `open`."""
    import os
    import shlex
    import sys
    import webbrowser

    # Variável (e não `sys.platform` direto no `if`): o mypy avalia `sys.platform`
    # como constante e, rodando no a-Shell (plataforma "ios"), marcava o `return`
    # seguinte como inalcançável. Em tempo de execução o resultado é o mesmo.
    plataforma: str = sys.platform
    try:
        if plataforma == "ios":
            return os.system(f"open {shlex.quote(url)}") == 0
        return bool(webbrowser.open(url))
    except Exception:  # noqa: BLE001 -- sem navegador/app: o chamador avisa
        return False


def url_da_linha(linha: Any, prefixo: str) -> Optional[str]:
    """URL de uma linha "Rótulo: https://..." ou None se não for um link válido."""
    texto = str(linha).strip()
    if not texto.startswith(prefixo):
        return None
    url = texto[len(prefixo) :].strip()
    if url.startswith(("http://", "https://")) and not any(c.isspace() for c in url):
        return url
    return None


def urls_do_comentario(comentario: Any) -> dict[str, str]:
    """{campo: url} dos links que o COMMENT tem (FLAC, MP3 ou formato antigo)."""
    achadas: dict[str, str] = {}
    for trecho in lyrics_comment.split_segments(comentario):
        for prefixo, campo, _ in LINKS:
            url = url_da_linha(trecho, prefixo)
            if url:
                achadas.setdefault(campo, url)
    return achadas
