"""Links do Apple Music (faixa e álbum) para o COMMENT dos arquivos.

A busca da capa na Apple (``apple_cover.get_apple_hq_cover``) já acha o álbum --
e, na busca por faixa, a própria faixa -- no catálogo. Este módulo aproveita
esse mesmo resultado para gravar, no COMMENT, logo abaixo dos links do Qobuz::

    Faixa Apple Music: https://music.apple.com/br/album/rare/1503587217?i=1503587220
    Álbum Apple Music: https://music.apple.com/br/album/rare/1503587217

Como funciona (sem mudar a assinatura de nenhuma função de busca):

1. Quem pede a capa liga uma captura (``iniciar_captura``) e a encerra depois
   (``finalizar_captura``), informando os IDs do Qobuz. Entre as duas,
   ``get_apple_hq_cover`` preenche o destino com os dados do candidato que
   venceu (``destino_atual``).
2. ``finalizar_captura`` guarda o resultado num registro em memória, por ID do
   álbum do Qobuz (``guardar``).
3. ``tag_flac``/``tag_mp3`` consultam o registro (``linhas_para``) na hora de
   montar o COMMENT. Sem registro (capa já existia, ``tags --tags-only``...),
   as linhas que o arquivo já tinha são mantidas (``mesclar``).

A faixa certa dentro do álbum Apple é achada pela posição (disco/faixa), pelo
título e pela duração; se houver dúvida, a linha da faixa simplesmente não é
gravada (link errado é pior que link ausente).

Este módulo não importa nada pesado no topo (nem mutagen, nem httpx).
"""

from __future__ import annotations

import contextvars
import threading
from collections import OrderedDict
from collections.abc import Iterable
from typing import Any, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

PREFIXO_FAIXA = "Faixa Apple Music:"
PREFIXO_ALBUM = "Álbum Apple Music:"
PREFIXOS = (PREFIXO_FAIXA, PREFIXO_ALBUM)

_HOSTS = ("music.apple.com", "itunes.apple.com")
_HOST_FINAL = "music.apple.com"
_MAX_ALBUNS = 400


# --------------------------------------------------------------------------
# URLs e resultados da API da Apple (puro)
# --------------------------------------------------------------------------
def limpar_url(url: object) -> Optional[str]:
    """URL canônica do Apple Music: https, music.apple.com, só o parâmetro ``i``.

    Tira o rastreio da API (``uo=4``...) e o fragmento. Devolve None se não for
    um link do Apple Music/iTunes.
    """
    texto = str(url or "").strip()
    if not texto:
        return None
    try:
        partes = urlsplit(texto)
    except ValueError:
        return None
    if partes.scheme not in ("http", "https"):
        return None
    if (partes.hostname or "").lower() not in _HOSTS:
        return None
    if not partes.path.strip("/"):
        return None
    consulta = [(k, v) for k, v in parse_qsl(partes.query) if k == "i" and v.isdigit()]
    return urlunsplit(("https", _HOST_FINAL, partes.path, urlencode(consulta), ""))


def sem_faixa(url: Optional[str]) -> Optional[str]:
    """A mesma URL sem o parâmetro ``i`` (vira o link do álbum)."""
    if not url:
        return None
    partes = urlsplit(url)
    return urlunsplit((partes.scheme, partes.netloc, partes.path, "", ""))


def pais_da_url(url: object) -> Optional[str]:
    """Loja da URL (``br`` em music.apple.com/br/album/...); None se não houver."""
    try:
        caminho = urlsplit(str(url or "")).path.strip("/").split("/")
    except ValueError:
        return None
    primeiro = caminho[0].lower() if caminho and caminho[0] else ""
    return primeiro if len(primeiro) == 2 and primeiro.isalpha() else None


def de_resultado(result: Any) -> dict:
    """Links e IDs de um resultado da API da Apple (busca ou lookup).

    Chaves possíveis: album_id, album_url, track_id, track_url. Só entram as que
    o resultado realmente tem.
    """
    if not isinstance(result, dict):
        return {}
    saida: dict = {}
    album_url = limpar_url(result.get("collectionViewUrl"))
    track_url = limpar_url(result.get("trackViewUrl"))
    if track_url and "i=" not in (urlsplit(track_url).query or ""):
        track_url = None  # link de faixa sem o ?i= não aponta para a faixa
    if not album_url and track_url:
        album_url = sem_faixa(track_url)
    if album_url:
        saida["album_url"] = album_url
        if result.get("collectionId"):
            saida["album_id"] = str(result["collectionId"])
    if track_url:
        saida["track_url"] = track_url
        if result.get("trackId"):
            saida["track_id"] = str(result["trackId"])
    return saida


def faixas_de_lookup(data: Any) -> list:
    """Faixas de um ``lookup?id=<álbum>&entity=song``: id, título, disco, número,
    duração (ms) e link."""
    faixas: list = []
    for r in (data or {}).get("results", []) if isinstance(data, dict) else []:
        if not isinstance(r, dict) or not r.get("trackName"):
            continue
        url = limpar_url(r.get("trackViewUrl"))
        if not url or "i=" not in urlsplit(url).query:
            continue
        faixas.append(
            {
                "id": str(r.get("trackId") or ""),
                "titulo": str(r.get("trackName")),
                "disco": r.get("discNumber"),
                "numero": r.get("trackNumber"),
                "ms": r.get("trackTimeMillis"),
                "url": url,
            }
        )
    return faixas


def achar_faixa(faixas: Iterable[dict], item: Any) -> Optional[str]:
    """Link da faixa Apple que é a mesma gravação de ``item`` (faixa do Qobuz).

    Descarta quem contradiz a posição (disco/faixa) ou a duração e exige título
    equivalente. Com mais de um candidato, vale o que tem a posição confirmada;
    se ainda houver empate, devolve None.
    """
    if not isinstance(item, dict):
        return None
    from qobuz_dl import apple_certeza as certeza
    from qobuz_dl.apple_cover import faixas_equivalentes

    try:
        from qobuz_dl.utils import qobuz_track_title

        titulo = qobuz_track_title(item)
    except Exception:  # pragma: no cover - alternativa se utils não carregar
        titulo = str(item.get("title") or "")
    if not titulo:
        return None

    boas: list = []
    for f in faixas:
        if not faixas_equivalentes(titulo, str(f.get("titulo") or "")):
            continue
        posicao = certeza.posicao_confere(
            item.get("track_number"),
            item.get("media_number"),
            f.get("numero"),
            f.get("disco"),
        )
        if posicao is False:
            continue
        if certeza.duracao_confere(item.get("duration"), f.get("ms")) is False:
            continue
        boas.append((posicao is True, f.get("url")))
    if len(boas) > 1:
        confirmadas = [b for b in boas if b[0]]
        if len(confirmadas) == 1:
            return confirmadas[0][1]
        return None
    return boas[0][1] if boas else None


# --------------------------------------------------------------------------
# Captura (preenchida por get_apple_hq_cover) e registro em memória
# --------------------------------------------------------------------------
_DESTINO: contextvars.ContextVar[Optional[dict]] = contextvars.ContextVar(
    "apple_links_destino", default=None
)
_LOCK = threading.Lock()
_ALBUNS: "OrderedDict[str, dict]" = OrderedDict()


def destino_atual() -> Optional[dict]:
    """Dicionário que a busca da capa deve preencher (None = ninguém pediu)."""
    return _DESTINO.get()


def iniciar_captura() -> "contextvars.Token[Optional[dict]]":
    """Liga a captura para as buscas feitas a partir daqui (no mesmo contexto)."""
    return _DESTINO.set({})


def finalizar_captura(
    token: "contextvars.Token[Optional[dict]]",
    album_id: object,
    track_id: object = None,
) -> dict:
    """Encerra a captura e registra o que a busca achou para este álbum/faixa."""
    atual = _DESTINO.get()
    try:
        _DESTINO.reset(token)
    except (ValueError, RuntimeError):
        _DESTINO.set(None)
    capturado: dict = dict(atual or {})
    if capturado:
        guardar(album_id, track_id, capturado)
    return capturado


def guardar(album_id: object, track_id: object, links: dict) -> None:
    """Registra os links achados para um álbum (e, se houver, uma faixa) do Qobuz."""
    chave = str(album_id or "").strip()
    if not chave or not links:
        return
    with _LOCK:
        reg = _ALBUNS.pop(chave, None) or {
            "album_url": None,
            "faixas": [],
            "diretas": {},
        }
        if links.get("album_url"):
            reg["album_url"] = links["album_url"]
        if links.get("faixas"):
            reg["faixas"] = list(links["faixas"])
        if track_id and links.get("track_url"):
            reg["diretas"][str(track_id)] = links["track_url"]
        _ALBUNS[chave] = reg
        while len(_ALBUNS) > _MAX_ALBUNS:
            _ALBUNS.popitem(last=False)


def limpar_registro() -> None:
    """Esvazia o registro (usado nos testes)."""
    with _LOCK:
        _ALBUNS.clear()


def obter(album_id: object, item: Any) -> tuple:
    """(link da faixa, link do álbum) registrados; cada um None se desconhecido."""
    chave = str(album_id or "").strip()
    with _LOCK:
        reg = _ALBUNS.get(chave)
        if reg is None:
            return None, None
        album_url = reg.get("album_url")
        faixas = list(reg.get("faixas") or [])
        diretas = dict(reg.get("diretas") or {})
    track_id = str(item.get("id") or "") if isinstance(item, dict) else ""
    faixa_url = diretas.get(track_id) if track_id else None
    if not faixa_url and faixas:
        faixa_url = achar_faixa(faixas, item)
    return faixa_url, album_url


# --------------------------------------------------------------------------
# Linhas do COMMENT
# --------------------------------------------------------------------------
def montar_linhas(faixa_url: Optional[str], album_url: Optional[str]) -> list:
    """['Faixa Apple Music: ...', 'Álbum Apple Music: ...'] (só o que existir)."""
    linhas = []
    if faixa_url:
        linhas.append(f"{PREFIXO_FAIXA} {faixa_url}")
    if album_url:
        linhas.append(f"{PREFIXO_ALBUM} {album_url}")
    return linhas


def extrair_linhas(comentario: Any) -> list:
    """Linhas de link Apple de um COMMENT existente (FLAC ou MP3, qualquer formato)."""
    from qobuz_dl import lyrics_comment

    achadas: list = []
    for trecho in lyrics_comment.split_segments(comentario):
        if trecho.startswith(PREFIXOS) and trecho not in achadas:
            achadas.append(trecho)
    return achadas


def mesclar(novas: Iterable[str], existentes: Iterable[str]) -> list:
    """Linhas finais: as novas valem; o que elas não trazem é mantido do arquivo.

    A ordem é sempre Faixa e depois Álbum. Se o álbum novo é outro (edição
    diferente), a linha de faixa antiga também sai: apontaria para o álbum errado.
    """
    novas = list(novas)
    existentes = list(existentes)
    album_novo = next((x for x in novas if x.startswith(PREFIXO_ALBUM)), None)
    album_antigo = next((x for x in existentes if x.startswith(PREFIXO_ALBUM)), None)
    if album_novo and album_antigo and album_novo != album_antigo:
        existentes = [x for x in existentes if not x.startswith(PREFIXO_FAIXA)]
    por_prefixo: dict = {}
    for linha in existentes + novas:  # as novas sobrescrevem
        for prefixo in PREFIXOS:
            if linha.startswith(prefixo):
                por_prefixo[prefixo] = linha
    return [por_prefixo[p] for p in PREFIXOS if p in por_prefixo]


def linhas_para(album_id: object, item: Any, comentario_atual: Any = None) -> list:
    """Linhas Apple Music do COMMENT desta faixa (registro + o que o arquivo já tinha)."""
    faixa_url, album_url = obter(album_id, item)
    return mesclar(
        montar_linhas(faixa_url, album_url), extrair_linhas(comentario_atual)
    )
