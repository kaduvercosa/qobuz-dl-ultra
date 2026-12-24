# ==============================================================================
# MÓDULO: platform_fetcher.py (QOBUZ-DL-ULTRA)
# DESCRIÇÃO: Lê a playlist de OUTRA plataforma a partir do link, para o comando
#   `import-playlist URL` (`core.import_playlist_from_url_or_file`). Devolve
#   sempre o mesmo formato:
#       {"platform": "listenbrainz", "name": "Meu mix",
#        "tracks": [{"artist": "...", "title": "..."}, ...]}
#
#   Plataformas com link:
#     - ListenBrainz  https://listenbrainz.org/playlist/<id>   (API pública)
#     - Deezer        https://www.deezer.com/br/playlist/<id> e link.deezer.com
#                     (API pública; playlist privada não abre)
#     - TIDAL         https://tidal.com/browse/playlist/<id> (OpenAPI v2, OAuth
#                     somente leitura e Client ID fornecido pelo usuário)
#   Spotify, Apple Music, YouTube Music etc. pedem login ou raspagem de site, e
#   isso quebra sem aviso: nesses casos o erro explica como exportar a playlist
#   (Exportify, Soundiiz, TuneMyMusic) e importar o ARQUIVO, que já funciona.
#
# DECISÕES:
#   - Este módulo NÃO existia, mas `core.py` o importava (só os testes o
#     simulavam): `import-playlist URL` dava ImportError. Criado em 2026-11-30.
#   - Só leitura pública, sem token e sem raspar HTML. Erros viram ValueError
#     com mensagem pronta (o `core` mostra a mensagem e encerra o comando).
#   - Toda a rede passa por `_obter_json`, o único ponto que os testes trocam.
#
# ONDE PROCURAR quando precisar mexer em algo:
#   - Reconhecer o link               -> `identificar`
#   - Uma plataforma                  -> `_listenbrainz`, `_deezer`
#   - Arquivos (não links) de playlist -> `playlist_import.py`
# ==============================================================================
from __future__ import annotations

import re
from typing import Any, Optional
from urllib.parse import urlsplit

_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_RE_LISTENBRAINZ = re.compile(rf"/playlist/({_UUID})", re.IGNORECASE)
_RE_DEEZER = re.compile(r"/playlist/(\d+)")
_DEEZER_PAGINAS_MAX = 50  # 50 x 100 = até 5000 faixas
_USER_AGENT = "qobuz-dl-ultra (import-playlist)"

_PLATAFORMAS_SEM_LINK = {
    "open.spotify.com": "Spotify",
    "spotify.link": "Spotify",
    "music.apple.com": "Apple Music",
    "youtube.com": "YouTube",
    "www.youtube.com": "YouTube",
    "music.youtube.com": "YouTube Music",
    "soundcloud.com": "SoundCloud",
}


async def _obter_json(
    url: str, params: Optional[dict] = None, timeout: float = 20.0
) -> Any:
    """GET que devolve o JSON (ou levanta ValueError com mensagem pronta)."""
    import httpx

    from qobuz_dl.http_download import make_client

    cabecalhos = {"Accept": "application/json", "User-Agent": _USER_AGENT}
    try:
        async with make_client(
            headers=cabecalhos, timeout=httpx.Timeout(timeout)
        ) as cliente:
            resposta = await cliente.get(url, params=params)
    except (httpx.HTTPError, httpx.InvalidURL) as erro:
        try:
            partes_erro = urlsplit(url)
            _ = partes_erro.port
            host_erro = partes_erro.netloc or "o serviço"
        except ValueError:
            host_erro = "o serviço"
        raise ValueError(
            f"Não consegui acessar {host_erro} ({type(erro).__name__}). "
            "Confira a internet (ou use --proxy)."
        ) from None
    if resposta.status_code in (401, 403):
        raise ValueError(
            "Essa playlist é privada: só playlists públicas abrem por link."
        )
    if resposta.status_code == 404:
        raise ValueError("Playlist não encontrada (confira o link).")
    if resposta.status_code >= 400:
        raise ValueError(f"O serviço respondeu com erro {resposta.status_code}.")
    try:
        return resposta.json()
    except ValueError:
        raise ValueError("O serviço devolveu uma resposta que não é JSON.") from None


def identificar(url: str) -> tuple[str, str]:
    """``(plataforma, id)`` de um link suportado. ValueError se não for."""
    try:
        partes = urlsplit(url.strip())
        _ = partes.port
        host = (partes.hostname or "").lower()
    except ValueError:
        raise ValueError(
            "Link não reconhecido. Por link, funcionam ListenBrainz, Deezer e TIDAL; para "
            "outras plataformas exporte para CSV/JSON e importe o arquivo."
        ) from None
    if host in ("tidal.com", "www.tidal.com", "listen.tidal.com"):
        from qobuz_dl.tidal_source import playlist_id_from_url

        return "tidal", playlist_id_from_url(url)
    if host.endswith("listenbrainz.org"):
        achou = _RE_LISTENBRAINZ.search(partes.path)
        if achou:
            return "listenbrainz", achou.group(1).lower()
        raise ValueError(
            "Link do ListenBrainz sem playlist. Use o formato "
            "https://listenbrainz.org/playlist/<id>."
        )
    if host.endswith("deezer.com") and host not in ("link.deezer.com",):
        achou = _RE_DEEZER.search(partes.path)
        if achou:
            return "deezer", achou.group(1)
        raise ValueError(
            "Link do Deezer sem playlist. Use o formato "
            "https://www.deezer.com/br/playlist/<número>."
        )
    if host in ("link.deezer.com", "deezer.page.link"):
        return "deezer_curto", url.strip()
    nome = _PLATAFORMAS_SEM_LINK.get(host)
    if nome:
        raise ValueError(
            f"{nome} não deixa ler playlist por link sem login. Exporte a playlist "
            "para CSV ou JSON (Exportify, Soundiiz ou TuneMyMusic) e rode: "
            "qobuz-dl import-playlist ARQUIVO"
        )
    raise ValueError(
        "Link não reconhecido. Por link, funcionam ListenBrainz, Deezer e TIDAL; para "
        "outras plataformas exporte para CSV/JSON e importe o arquivo."
    )


def _limpo(valor: Any) -> str:
    return str(valor or "").strip()


async def _listenbrainz(playlist_id: str) -> dict[str, Any]:
    dados = await _obter_json(f"https://api.listenbrainz.org/1/playlist/{playlist_id}")
    lista = dados.get("playlist") if isinstance(dados, dict) else None
    if not isinstance(lista, dict):
        raise ValueError("Resposta inesperada do ListenBrainz (sem playlist).")
    faixas = []
    for item in lista.get("track") or []:
        if not isinstance(item, dict):
            continue
        titulo, artista = _limpo(item.get("title")), _limpo(item.get("creator"))
        if titulo:
            faixas.append({"artist": artista, "title": titulo})
    return {
        "platform": "listenbrainz",
        "name": _limpo(lista.get("title")) or "Playlist do ListenBrainz",
        "tracks": faixas,
    }


async def _deezer(playlist_id: str) -> dict[str, Any]:
    base = f"https://api.deezer.com/playlist/{playlist_id}"
    dados = await _obter_json(base)
    if isinstance(dados, dict) and dados.get("error"):
        raise ValueError(
            "O Deezer não abriu essa playlist (privada ou removida): "
            f"{_limpo((dados['error'] or {}).get('message'))}".rstrip(": ")
        )
    if not isinstance(dados, dict):
        raise ValueError("Resposta inesperada do Deezer.")
    faixas: list[dict[str, str]] = []

    def _juntar(itens: Any) -> None:
        for item in itens or []:
            if not isinstance(item, dict):
                continue
            artista = item.get("artist")
            nome = _limpo(artista.get("name")) if isinstance(artista, dict) else ""
            titulo = _limpo(item.get("title"))
            if titulo:
                faixas.append({"artist": nome, "title": titulo})

    # A resposta da playlist traz só as primeiras faixas: o resto vem paginado.
    indice = 0
    for _ in range(_DEEZER_PAGINAS_MAX):
        pagina = await _obter_json(f"{base}/tracks", {"limit": 100, "index": indice})
        itens = pagina.get("data") if isinstance(pagina, dict) else None
        if not itens:
            break
        _juntar(itens)
        if not pagina.get("next"):
            break
        indice += len(itens)
    if not faixas:  # plano B: o que veio na própria resposta da playlist
        _juntar((dados.get("tracks") or {}).get("data"))
    return {
        "platform": "deezer",
        "name": _limpo(dados.get("title")) or "Playlist do Deezer",
        "tracks": faixas,
    }


async def _resolver_deezer_curto(url: str) -> str:
    """link.deezer.com/s/... redireciona para a página da playlist."""
    import httpx

    from qobuz_dl.http_download import make_client

    try:
        async with make_client(headers={"User-Agent": _USER_AGENT}) as cliente:
            resposta = await cliente.get(url)
    except (httpx.HTTPError, httpx.InvalidURL):
        raise ValueError("Não consegui abrir o link curto do Deezer.") from None
    return str(resposta.url)


async def fetch_playlist_from_url(
    url: str, *, config_file: Optional[str] = None
) -> dict[str, Any]:
    """Playlist do link como ``{"platform", "name", "tracks"}``.

    Levanta ``ValueError`` com mensagem pronta para a pessoa (link não
    suportado, playlist privada, sem internet...).
    """
    plataforma, ident = identificar(url)
    if plataforma == "deezer_curto":
        plataforma, ident = identificar(await _resolver_deezer_curto(ident))
        if plataforma == "deezer_curto":
            raise ValueError("O link curto do Deezer não leva a uma playlist.")
    if plataforma == "listenbrainz":
        return await _listenbrainz(ident)
    if plataforma == "tidal":
        from qobuz_dl.tidal_source import fetch_playlist

        return await fetch_playlist(url, config_file=config_file)
    return await _deezer(ident)
