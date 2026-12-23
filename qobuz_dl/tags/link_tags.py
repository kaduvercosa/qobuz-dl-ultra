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
# COMMENT continua com os links.
#
# A mecânica (extrair as URLs do COMMENT) vive no núcleo compartilhado
# `ultra_core.tags.links` (Fase 2 do núcleo, ultra-core 0.2.0); aqui fica só
# o VOCABULÁRIO deste programa (links Qobuz + Apple Music, IDs do Qobuz) e o
# `abrir_url` de plataforma. Quem grava no arquivo é
# `ultra_core.tags.gravar_tags` (via `metadata.tag_flac`/`tag_mp3`, com este
# vocabulário) e, nos caminhos que precisam saber se algo mudou sem salvar à
# toa (`replace_cover_only`/`update_service_links_only`),
# `metadata._aplicar_links_flac`/`_aplicar_links_id3`.
#
# ONDE PROCURAR quando precisar mexer em algo:
#   - novo link (outro serviço): acrescente uma linha em LINKS e gere o rótulo
#     no COMMENT (`metadata._linhas_links_*`);
#   - nome da tag (FLAC) ou descrição (MP3): LINKS;
#   - extrair URL do COMMENT: `ultra_core.tags.links` (núcleo), com a
#     ponte de slots completando o legado que o núcleo publicado não
#     reconhece (`Track Qobuz:`, `Álbum na Apple Music:`);
#   - desligar: opção `no_link_tags` (`--no-link-tags`).
# ==============================================================================
from __future__ import annotations

from typing import Any, Optional

from ultra_core.tags import VocabularioServico
from ultra_core.tags import links as _links_nucleo

from qobuz_dl.apple import links as apple_links
from qobuz_dl.tags import comentario as _comentario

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

# Vocabulário deste programa para o núcleo de tags: nome da fonte, chaves dos
# IDs do Qobuz e os links do COMMENT. É com ele que `gravar_tags` deriva as
# tags de link (e só mexe nas deste vocabulário: IDs/links de outro serviço,
# ex. TIDALTRACKID, são preservados como chave desconhecida).
VOCABULARIO = VocabularioServico(
    nome_fonte="Qobuz",
    chave_id_faixa="QOBUZTRACKID",
    chave_id_album="QOBUZALBUMID",
    links=LINKS,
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
    return _links_nucleo.url_da_linha(linha, prefixo)


# Slot do registro -> campo da tag de link (04/05).
_CAMPOS_POR_SLOT = {
    "faixa_servico": "QOBUZ_APP_TRACK_URL",
    "album_servico": "QOBUZ_APP_ALBUM_URL",
    "artista_servico": "QOBUZ_APP_ARTIST_URL",
    "faixa_apple": "APPLE_MUSIC_TRACK_URL",
    "album_apple": "APPLE_MUSIC_ALBUM_URL",
}


def urls_do_comentario(comentario: Any) -> dict[str, str]:
    """{campo: url} dos links que o COMMENT tem (FLAC, MP3 ou formato antigo).

    Derivadas sempre do COMMENT final, depois de ordenar. Com o
    núcleo novo a extração dele já lê pelo slot (legado inclusive);
    com o publicado, a ponte completa os slots 04/05 que ele não
    reconhece -- sem deixar link de outro serviço (``Faixa Tidal:``)
    alimentar a tag do Qobuz. Primeira ocorrência de cada slot vence.
    """
    if _comentario.USANDO_NUCLEO:
        return dict(_links_nucleo.urls_do_comentario(comentario, VOCABULARIO))
    # Reserva: percorre em ordem e a PRIMEIRA ocorrência de cada slot
    # vence -- consultar o núcleo publicado antes daria prioridade ao
    # rótulo canônico posterior sobre um legado anterior no mesmo slot.
    urls: dict[str, str] = {}
    for linha in _comentario.analisar_comentario(comentario):
        campo = _CAMPOS_POR_SLOT.get(linha.slot)
        if not campo or campo in urls:
            continue
        if linha.slot.endswith("_servico") and linha.servico_detectado not in (
            "",
            "Qobuz",
        ):
            continue
        url = linha.valor.strip()
        if url.startswith(("http://", "https://")) and not any(
            c.isspace() for c in url
        ):
            urls[campo] = url
    return urls
