"""Leitura somente de playlists públicas do TIDAL pelo OpenAPI v2.

Este cliente é deliberadamente separado do cliente Qobuz e não possui métodos
de escrita, playback ou download. A autorização usa PKCE e os escopos mínimos
de leitura ``playlists.read user.read``. O Client ID é fornecido pelo usuário
em ``QOBUZ_DL_TIDAL_CLIENT_ID`` ou no comando ``tidal-login``.
"""

from __future__ import annotations

import base64
import configparser
import hashlib
import os
import secrets
import time
import webbrowser
from typing import Any, Callable, Optional
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

AUTHORIZE_URL = "https://login.tidal.com/authorize"
TOKEN_URL = "https://auth.tidal.com/v1/oauth2/token"
API_BASE_URL = "https://openapi.tidal.com/v2"
READ_SCOPES = "playlists.read user.read"
DEFAULT_REDIRECT_URI = "http://localhost:43817/callback"
ENV_CLIENT_ID = "QOBUZ_DL_TIDAL_CLIENT_ID"
ENV_REDIRECT_URI = "QOBUZ_DL_TIDAL_REDIRECT_URI"
_CREDENTIAL_SERVICE = "qobuz-dl:tidal-source"
_CREDENTIAL_METHOD = "tidal-source-read-only"
_USER_AGENT = "qobuz-dl-ultra (read-only TIDAL playlist import)"
_MAX_PAGES = 50
_PAGE_SIZE = 100


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _urlsplit_validada(url: str):
    """urlsplit + porta: no Python 3.16 porta inválida levanta já no parse.

    Nas versões anteriores o erro só aparece ao ler ``.port``; validar aqui
    mantém o mesmo ValueError tratado em 3.10-3.16, sem vazar a URL.
    """
    parsed = urlsplit(url)
    _ = parsed.port
    _ = parsed.hostname
    return parsed


def playlist_id_from_url(url: str) -> str:
    """Aceita somente URLs HTTPS de playlist TIDAL, sem confiar em redirects."""
    try:
        parsed = _urlsplit_validada((url or "").strip())
    except ValueError:
        raise ValueError("Use um link HTTPS de playlist pública do TIDAL.") from None
    host = (parsed.hostname or "").lower()
    if parsed.scheme.lower() != "https" or host not in {
        "tidal.com",
        "www.tidal.com",
        "listen.tidal.com",
    }:
        raise ValueError("Use um link HTTPS de playlist pública do TIDAL.")

    parts = [part for part in parsed.path.split("/") if part]
    if parts and parts[0].lower() == "browse":
        parts = parts[1:]
    if len(parts) != 2 or parts[0].lower() != "playlist":
        raise ValueError(
            "Link TIDAL sem playlist. Use https://tidal.com/browse/playlist/<id>."
        )
    playlist_id = parts[1]
    if not playlist_id.isascii() or not all(
        char.isalnum() or char in "-_." for char in playlist_id
    ):
        raise ValueError("O identificador da playlist TIDAL não é válido.")
    return playlist_id


def credentials_store(config_file: Optional[str] = None):
    """Credenciais TIDAL isoladas das credenciais Qobuz, em keyring/arquivo 0600."""
    from qobuz_dl import auth
    from qobuz_dl.utils import get_config_paths

    if config_file is None:
        config_file = get_config_paths()["config_file"]
    config = configparser.ConfigParser(interpolation=None)
    if config_file and os.path.isfile(config_file):
        try:
            config.read(config_file, encoding="utf-8")
        except configparser.Error:
            config = configparser.ConfigParser(interpolation=None)
    section = "qobuz" if config.has_section("qobuz") else "DEFAULT"
    directory = os.path.dirname(os.path.abspath(config_file))
    path = os.path.join(directory, "tidal-source-credentials.json")
    service = auth.perfil.servico_keyring(_CREDENTIAL_SERVICE)
    return auth.CredentialStore(
        path,
        use_keyring=not auth.resolver_disable_keyring(config, section),
        servico=service,
    )


def _read_credentials(store: Any) -> Optional[dict[str, Any]]:
    from qobuz_dl.auth import Credentials

    stored = store.load()
    if not isinstance(stored, Credentials):
        return None
    extra = stored.extra
    if stored.auth_method != _CREDENTIAL_METHOD or not stored.user_auth_token:
        return None
    return {
        "access_token": stored.user_auth_token,
        "refresh_token": str(extra.get("refresh_token") or ""),
        "expires_at": float(extra.get("expires_at") or 0),
        "client_id": str(extra.get("client_id") or ""),
        "redirect_uri": str(extra.get("redirect_uri") or DEFAULT_REDIRECT_URI),
        "country_code": str(extra.get("country_code") or "US"),
    }


def _save_credentials(store: Any, data: dict[str, Any]) -> str:
    from qobuz_dl.auth import Credentials

    stored = Credentials(
        user_auth_token=str(data.get("access_token") or ""),
        auth_method=_CREDENTIAL_METHOD,
        extra={
            "refresh_token": str(data.get("refresh_token") or ""),
            "expires_at": float(data.get("expires_at") or 0),
            "client_id": str(data.get("client_id") or ""),
            "redirect_uri": str(data.get("redirect_uri") or DEFAULT_REDIRECT_URI),
            "country_code": str(data.get("country_code") or "US"),
        },
    )
    return store.save(stored)


def build_authorize_url(
    client_id: str,
    redirect_uri: str,
    state: str,
    code_challenge: str,
) -> str:
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": READ_SCOPES,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    return f"{AUTHORIZE_URL}?{urlencode(params)}"


def code_from_callback(url: str, expected_state: str) -> str:
    """Extrai um código de uso único sem registrá-lo nem aceitar outro state."""
    texto = (url or "").strip().strip("'\"<>")
    if texto and "://" not in texto:
        # O Safari esconde o `http://` na barra de endereço; sem o esquema o
        # urlsplit leria "localhost" como esquema e recusaria a URL.
        texto = f"http://{texto}"
    try:
        parsed = _urlsplit_validada(texto)
    except ValueError:
        raise ValueError("Cole a URL de retorno localhost do TIDAL.") from None
    if parsed.scheme not in {"http", "https"} or (
        parsed.hostname or ""
    ).lower() not in {
        "localhost",
        "127.0.0.1",
    }:
        raise ValueError("Cole a URL de retorno localhost do TIDAL.")
    values = parse_qs(parsed.query)
    if values.get("state", [""])[0] != expected_state:
        raise ValueError(
            "O state do retorno TIDAL não confere; tente o login novamente."
        )
    if values.get("error"):
        raise ValueError("O TIDAL recusou ou cancelou a autorização.")
    code = (values.get("code") or [""])[0].strip()
    if not code:
        raise ValueError("A URL de retorno não contém o código de autorização.")
    return code


async def _post_token(data: dict[str, str]) -> dict[str, Any]:
    from qobuz_dl.http_download import make_client

    try:
        async with make_client(
            headers={
                "Accept": "application/json",
                "User-Agent": _USER_AGENT,
                "Content-Type": "application/x-www-form-urlencoded",
            },
            timeout=httpx.Timeout(20.0, connect=8.0),
        ) as client:
            response = await client.post(TOKEN_URL, data=data)
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise ValueError(
            f"Não consegui concluir o OAuth TIDAL ({type(exc).__name__})."
        ) from None
    if response.status_code >= 400:
        raise ValueError(
            f"O TIDAL rejeitou a autenticação OAuth (HTTP {response.status_code})."
        )
    try:
        body = response.json()
    except ValueError:
        raise ValueError("O TIDAL devolveu uma resposta OAuth inválida.") from None
    if not isinstance(body, dict) or not str(body.get("access_token") or "").strip():
        raise ValueError("O TIDAL não retornou um token de acesso válido.")
    return body


async def login(
    *,
    client_id: str = "",
    redirect_uri: str = "",
    no_browser: bool = False,
    ask: Callable[[str], str] = input,
    open_browser: Callable[[str], Any] = webbrowser.open,
    show: Callable[[str], None] = print,
    store: Any = None,
) -> str:
    """Executa PKCE read-only e grava tokens sem persistir senha ou client secret."""
    client_id = (client_id or os.environ.get(ENV_CLIENT_ID) or "").strip()
    redirect_uri = (
        redirect_uri or os.environ.get(ENV_REDIRECT_URI) or DEFAULT_REDIRECT_URI
    ).strip()
    try:
        parsed_redirect = _urlsplit_validada(redirect_uri)
    except ValueError:
        raise ValueError(
            "A URI de retorno deve ser localhost HTTP e estar cadastrada no app TIDAL."
        ) from None
    if not client_id:
        raise ValueError(
            f"Informe um Client ID de desenvolvedor TIDAL com --client-id "
            f"ou {ENV_CLIENT_ID}."
        )
    if (
        parsed_redirect.scheme != "http"
        or (parsed_redirect.hostname or "").lower() not in {"localhost", "127.0.0.1"}
        or not parsed_redirect.path
    ):
        raise ValueError(
            "A URI de retorno deve ser localhost HTTP e estar cadastrada no app TIDAL."
        )

    verifier = _b64url(secrets.token_bytes(48))
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    state = secrets.token_urlsafe(24)
    url = build_authorize_url(client_id, redirect_uri, state, challenge)
    show("Abra o link abaixo e autorize somente a leitura de playlists:")
    show(url)
    if not no_browser:
        try:
            open_browser(url)
        except Exception:
            # A abertura automática é opcional; o link já foi impresso.
            pass
    callback = ask("Cole a URL localhost de retorno exibida pelo navegador: ")
    code = code_from_callback(callback, state)
    token = await _post_token(
        {
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": verifier,
        }
    )
    data = {
        "access_token": str(token["access_token"]),
        "refresh_token": str(token.get("refresh_token") or ""),
        "expires_at": time.time() + float(token.get("expires_in") or 3600),
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "country_code": str(token.get("country_code") or "US"),
    }
    _save_credentials(store or credentials_store(), data)
    return str(data["country_code"])


async def _refresh(data: dict[str, Any]) -> dict[str, Any]:
    if not data.get("refresh_token"):
        raise ValueError("A sessão TIDAL expirou; rode qobuz-dl tidal-login.")
    token = await _post_token(
        {
            "grant_type": "refresh_token",
            "client_id": str(data.get("client_id") or ""),
            "refresh_token": str(data["refresh_token"]),
        }
    )
    refreshed = dict(data)
    refreshed["access_token"] = str(token["access_token"])
    refreshed["refresh_token"] = str(
        token.get("refresh_token") or data["refresh_token"]
    )
    refreshed["expires_at"] = time.time() + float(token.get("expires_in") or 3600)
    refreshed["country_code"] = str(
        token.get("country_code") or data.get("country_code") or "US"
    )
    return refreshed


async def _get_json(
    url: str, access_token: str, params: Optional[dict[str, Any]] = None
) -> dict[str, Any]:
    from qobuz_dl.http_download import make_client

    try:
        async with make_client(
            headers={
                "Accept": "application/vnd.api+json, application/json",
                "Authorization": f"Bearer {access_token}",
                "User-Agent": _USER_AGENT,
            },
            timeout=httpx.Timeout(20.0, connect=8.0),
        ) as client:
            response = await client.get(url, params=params)
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise ValueError(
            f"Não consegui acessar a API de playlists TIDAL ({type(exc).__name__})."
        ) from None
    if response.status_code in (401, 403):
        raise ValueError(
            "O TIDAL recusou a sessão de leitura; rode tidal-login e confira o escopo playlists.read."
        )
    if response.status_code == 404:
        raise ValueError("Playlist TIDAL não encontrada ou não pública.")
    if response.status_code >= 400:
        raise ValueError(f"A API TIDAL respondeu com erro HTTP {response.status_code}.")
    try:
        body = response.json()
    except ValueError:
        raise ValueError("A API TIDAL devolveu uma resposta que não é JSON.") from None
    if not isinstance(body, dict):
        raise ValueError("A API TIDAL devolveu uma estrutura inesperada.")
    return body


def _resource(document: dict[str, Any]) -> dict[str, Any]:
    resource = document.get("data")
    if not isinstance(resource, dict):
        raise ValueError("Resposta TIDAL sem recurso de playlist.")
    return resource


def _artist_names(track: dict[str, Any], included: dict[tuple[str, str], dict]) -> str:
    attributes = track.get("attributes")
    attrs = attributes if isinstance(attributes, dict) else {}
    for key in ("artistName", "artist", "artists", "performer"):
        value = attrs.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, dict):
            name = str(value.get("name") or "").strip()
            if name:
                return name
        if isinstance(value, list):
            names = [
                str(item.get("name") if isinstance(item, dict) else item).strip()
                for item in value
            ]
            names = [name for name in names if name]
            if names:
                return ", ".join(dict.fromkeys(names))

    relationships = track.get("relationships")
    if isinstance(relationships, dict):
        for relation_name in ("artists", "artist", "primaryArtist"):
            relation = relationships.get(relation_name)
            refs = relation.get("data") if isinstance(relation, dict) else None
            refs = refs if isinstance(refs, list) else [refs]
            names = []
            for ref in refs:
                if not isinstance(ref, dict):
                    continue
                resource = included.get(
                    (str(ref.get("type") or ""), str(ref.get("id") or ""))
                )
                attributes = (
                    resource.get("attributes") if isinstance(resource, dict) else None
                )
                if isinstance(attributes, dict) and attributes.get("name"):
                    names.append(str(attributes["name"]).strip())
            if names:
                return ", ".join(dict.fromkeys(names))
    return ""


def _tracks_from_page(document: dict[str, Any]) -> list[dict[str, str]]:
    data = document.get("data")
    included_raw = document.get("included")
    if not isinstance(data, list):
        raise ValueError("Resposta TIDAL sem a lista de faixas.")
    included = {
        (str(item.get("type") or ""), str(item.get("id") or "")): item
        for item in included_raw or []
        if isinstance(item, dict)
    }
    tracks = []
    for ref in data:
        if not isinstance(ref, dict):
            continue
        resource = ref
        if not isinstance(ref.get("attributes"), dict):
            resource = included.get(
                (str(ref.get("type") or ""), str(ref.get("id") or "")), {}
            )
        if str(resource.get("type") or "").lower() not in {"track", "tracks"}:
            relationships = resource.get("relationships")
            relation = (
                relationships.get("item") if isinstance(relationships, dict) else None
            )
            item_ref = relation.get("data") if isinstance(relation, dict) else None
            if isinstance(item_ref, dict):
                resource = included.get(
                    (str(item_ref.get("type") or ""), str(item_ref.get("id") or "")),
                    {},
                )
        attributes = resource.get("attributes")
        attrs = attributes if isinstance(attributes, dict) else {}
        title = str(attrs.get("title") or attrs.get("name") or "").strip()
        if not title:
            continue
        track = {
            "artist": _artist_names(resource, included),
            "title": title,
        }
        isrc = str(attrs.get("isrc") or "").strip().upper()
        if isrc:
            track["isrc"] = isrc
        tracks.append(track)
    return tracks


def _next_cursor(document: dict[str, Any], playlist_id: str) -> str:
    links = document.get("links")
    next_url = links.get("next") if isinstance(links, dict) else None
    if not next_url:
        return ""
    try:
        parsed = _urlsplit_validada(str(next_url))
    except ValueError:
        raise ValueError("A paginação TIDAL retornou uma URL inválida.") from None
    if parsed.hostname and parsed.hostname.lower() != "openapi.tidal.com":
        raise ValueError("A paginação TIDAL retornou um host inesperado.")
    if parsed.path and not parsed.path.endswith(
        f"/playlists/{playlist_id}/relationships/items"
    ):
        raise ValueError("A paginação TIDAL retornou uma rota inesperada.")
    return str(parse_qs(parsed.query).get("page[cursor]", [""])[0])


async def fetch_playlist(
    url: str,
    *,
    config_file: Optional[str] = None,
    store: Any = None,
    get_json: Callable[..., Any] = _get_json,
) -> dict[str, Any]:
    """Obtém metadados de uma playlist TIDAL pública, sem chamadas de escrita."""
    playlist_id = playlist_id_from_url(url)
    store = store or credentials_store(config_file)
    data = _read_credentials(store)
    if not data:
        raise ValueError("Faça login de leitura antes: qobuz-dl tidal-login.")
    if data["expires_at"] and float(data["expires_at"]) <= time.time() + 60:
        data = await _refresh(data)
        _save_credentials(store, data)

    headers_token = str(data["access_token"])
    country = str(data.get("country_code") or "US")
    playlist_document = await get_json(
        f"{API_BASE_URL}/playlists/{playlist_id}",
        headers_token,
        {"countryCode": country},
    )
    playlist_resource = _resource(playlist_document)
    attrs = playlist_resource.get("attributes")
    attrs = attrs if isinstance(attrs, dict) else {}
    visibility = attrs.get("public", attrs.get("isPublic"))
    if visibility is False or str(visibility).strip().lower() == "false":
        raise ValueError("O importador aceita somente playlists públicas do TIDAL.")
    if str(attrs.get("visibility") or "").strip().lower() in {"private", "unlisted"}:
        raise ValueError("O importador aceita somente playlists públicas do TIDAL.")
    name = str(attrs.get("name") or attrs.get("title") or "Playlist do TIDAL").strip()

    tracks: list[dict[str, str]] = []
    cursor = ""
    seen_cursors: set[str] = set()
    endpoint = f"{API_BASE_URL}/playlists/{playlist_id}/relationships/items"
    for _ in range(_MAX_PAGES):
        params: dict[str, Any] = {
            "countryCode": country,
            "include": "items,items.artists",
            "page[limit]": _PAGE_SIZE,
        }
        if cursor:
            params["page[cursor]"] = cursor
        page = await get_json(endpoint, headers_token, params)
        tracks.extend(_tracks_from_page(page))
        next_cursor = _next_cursor(page, playlist_id)
        if not next_cursor:
            break
        if next_cursor in seen_cursors:
            raise ValueError(
                "A paginação TIDAL repetiu o cursor; importação interrompida."
            )
        seen_cursors.add(next_cursor)
        cursor = next_cursor
    else:
        raise ValueError("A playlist excede o limite seguro de 5000 faixas.")

    if not tracks:
        raise ValueError(
            "A playlist TIDAL está vazia ou não expôs metadados de faixas."
        )
    return {"platform": "tidal", "name": name, "tracks": tracks}


async def login_and_store(
    *,
    config_file: Optional[str] = None,
    client_id: str = "",
    redirect_uri: str = "",
    no_browser: bool = False,
    ask: Callable[[str], str] = input,
    open_browser: Callable[[str], Any] = webbrowser.open,
    show: Callable[[str], None] = print,
    store: Any = None,
) -> str:
    store = store or credentials_store(config_file)
    return await login(
        client_id=client_id,
        redirect_uri=redirect_uri,
        no_browser=no_browser,
        ask=ask,
        open_browser=open_browser,
        show=show,
        store=store,
    )


def logout(config_file: Optional[str] = None, *, store: Any = None) -> bool:
    store = store or credentials_store(config_file)
    return bool(store.delete())
