# ============================================================================
# playlist_links.py -- playlist x álbum sem faixas duplicadas.
#
# PROBLEMA: baixar uma playlist (faixas de vários álbuns) e depois um desses
# álbuns deixava a mesma música em duas pastas.
#
# SOLUÇÃO (três peças que trabalham juntas):
#   1. As playlists ficam em <downloads>/Playlist/<nome> (ver constants.py),
#      como Album/EP/Single já tinham a sua pasta.
#   2. Quando um álbum/faixa avulsa termina de baixar, a cópia que está numa
#      pasta de playlist é APAGADA (só se a do álbum tiver qualidade igual ou
#      melhor) e a playlist passa a apontar para o arquivo do álbum por um
#      "link": um arquivo oculto `.playlist_links.json` na pasta da playlist
#      (id da faixa -> caminho relativo). O .m3u é reescrito no mesmo lugar,
#      mantendo a ordem. Nada é copiado nem movido para a pasta da playlist.
#   3. Quem lê a pasta da playlist (make_m3u, sync-playlist, download de
#      playlist) também lê os links. Assim o sync não "rebaixa" a faixa e
#      nunca apaga o arquivo do álbum como se fosse órfão.
#
# Também grava no banco de downloads uma linha por faixa de cada álbum baixado
# (media_type='track'); sem isso, baixar a playlist DEPOIS do álbum duplicaria
# a faixa, porque o banco só conhecia o id do álbum.
#
# Tudo aqui é síncrono e usa só sqlite3/os da biblioteca padrão (mutagen só é
# importado na hora de ler tags), então roda via asyncio.to_thread e é
# testável com leitores de tag falsos.
# ============================================================================
import asyncio
import contextlib
import json
import logging
import os
import re
import sqlite3
import tempfile
import threading
import unicodedata
import urllib.parse
import urllib.request
from typing import Any, Callable, TypedDict

from qobuz_dl.constants import PLAYLIST_FOLDER
from qobuz_dl.downloads.fileio import replace_atomic

logger = logging.getLogger(__name__)

LINKS_FILENAME = ".playlist_links.json"
AUDIO_EXTS = (".flac", ".mp3")
_SQLITE_TIMEOUT = 30
_WEB_URL = "https://play.qobuz.com/"


class _AbsorbStats(TypedDict):
    absorbed: list[tuple[str, str, str]]
    kept: list[str]
    registered: int


# --------------------------------------------------------------------------
# Caminhos
# --------------------------------------------------------------------------
def playlist_root(directory: Any) -> Any:
    """<downloads>/Playlist"""
    return os.path.join(
        os.path.abspath(os.path.expanduser(str(directory))), PLAYLIST_FOLDER
    )


def _is_under(path: Any, root: Any) -> Any:
    path, root = os.path.abspath(path), os.path.abspath(root)
    return path != root and os.path.commonpath([path, root]) == root


def playlist_dir_for(path: Any, root: Any) -> Any:
    """Pasta da playlist (1º nível dentro de `root`) que contém `path`."""
    if not _is_under(path, root):
        return None
    rel = os.path.relpath(os.path.abspath(path), os.path.abspath(root))
    return os.path.join(os.path.abspath(root), rel.split(os.sep)[0])


# --------------------------------------------------------------------------
# Links (.playlist_links.json)
# --------------------------------------------------------------------------
def _links_path(pl_dir: Any) -> Any:
    return os.path.join(pl_dir, LINKS_FILENAME)


def load_links(pl_dir: Any) -> Any:
    """{id: caminho relativo à pasta da playlist}. Arquivo ilegível = vazio."""
    try:
        with open(_links_path(pl_dir), encoding="utf-8") as f:
            data = json.load(f)
        links = data.get("links", {}) if isinstance(data, dict) else {}
        return {str(k): str(v) for k, v in links.items()}
    except (OSError, ValueError):
        return {}


def save_links(pl_dir: Any, links: Any) -> None:
    path = _links_path(pl_dir)
    if not links:
        with contextlib.suppress(OSError):
            os.remove(path)
        return
    os.makedirs(pl_dir, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"links": links}, f, ensure_ascii=False, indent=2)
        f.write("\n")
    replace_atomic(tmp, path)


def add_link(pl_dir: Any, track_id: Any, target_path: Any) -> None:
    add_links(pl_dir, [(track_id, target_path)])


def add_links(pl_dir: Any, pares: Any) -> int:
    """Grava vários links com UMA leitura e UMA gravação do arquivo.

    Antes, ``add_link`` por faixa relia e reescrevia o
    ``.playlist_links.json`` inteiro a cada faixa (quadrático numa
    playlist grande). O formato gravado é o mesmo; a gravação continua
    atômica (temporário + replace), então cair no meio do lote mantém o
    arquivo anterior inteiro. Devolve quantos links entraram/mudaram.
    """
    itens = [(str(tid), alvo) for tid, alvo in (pares or [])]
    if not itens:
        return 0
    links = load_links(pl_dir)
    base = os.path.abspath(pl_dir)
    mudados = 0
    for tid, alvo in itens:
        relativo = os.path.relpath(os.path.abspath(alvo), base)
        if links.get(tid) != relativo:
            links[tid] = relativo
            mudados += 1
    if mudados:
        save_links(pl_dir, links)
    return mudados


def remove_link(pl_dir: Any, track_id: Any) -> bool:
    return remove_links(pl_dir, [track_id]) == 1


def remove_links(pl_dir: Any, track_ids: Any) -> int:
    """Remove vários links com UMA leitura e UMA gravação (ver add_links).

    Devolve quantos links existiam e saíram. Sem mudança, não grava nada.
    """
    ids = [str(tid) for tid in (track_ids or [])]
    if not ids:
        return 0
    links = load_links(pl_dir)
    removidos = sum(1 for tid in ids if links.pop(tid, None) is not None)
    if removidos:
        save_links(pl_dir, links)
    return removidos


def valid_links(pl_dir: Any) -> Any:
    """{id: caminho absoluto} só dos links cujo arquivo ainda existe."""
    out = {}
    for tid, rel in load_links(pl_dir).items():
        p = os.path.normpath(os.path.join(pl_dir, rel))
        if os.path.isfile(p):
            out[tid] = p
    return out


def link_existing_track(pl_dir: Any, track_id: Any, existing_path: Any) -> bool:
    """Playlist pulou uma faixa porque ela já existe em outra pasta (álbum ou
    outra playlist): registra o link pra ela aparecer no .m3u. True se criou."""
    if not pl_dir or not existing_path or not os.path.isfile(existing_path):
        return False
    if os.path.abspath(existing_path) == os.path.abspath(pl_dir) or _is_under(
        existing_path, pl_dir
    ):
        return False  # já está dentro da própria playlist
    try:
        add_link(pl_dir, track_id, existing_path)
        return True
    except OSError as e:
        logger.debug("Falha ao gravar link de playlist: %s", e)
        return False


def link_existing_tracks(pl_dir: Any, pares: Any) -> int:
    """Versão em lote de ``link_existing_track``: uma leitura, uma gravação.

    ``pares``: iterável de ``(track_id, caminho_existente)``. As mesmas
    guardas valem por faixa (arquivo existe, fora da própria playlist).
    Devolve quantos links foram criados/atualizados.
    """
    if not pl_dir:
        return 0
    validos = []
    for track_id, existing_path in pares or []:
        if not existing_path or not os.path.isfile(existing_path):
            continue
        if os.path.abspath(existing_path) == os.path.abspath(pl_dir) or _is_under(
            existing_path, pl_dir
        ):
            continue
        validos.append((track_id, existing_path))
    if not validos:
        return 0
    try:
        return add_links(pl_dir, validos)
    except OSError as e:
        logger.debug("Falha ao gravar links de playlist: %s", e)
        return 0


# --------------------------------------------------------------------------
# Referências conhecidas (.m3u/.m3u8 + .playlist_links.json)
#
# Renomear uma faixa (ex.: só o marcador 🅴 no `tags`) não pode deixar
# playlist apontando p/ o nome antigo. O plano é montado ANTES de mover
# o áudio: referência conhecida que não dá p/ migrar (symlink, arquivo
# ilegível/inválido citando a faixa) recusa a renomeação e o áudio fica
# onde está. Aplicar é atômico por arquivo, com rollback dos já
# aplicados se algum falhar no meio.
# --------------------------------------------------------------------------
_trava_referencias = threading.RLock()


@contextlib.contextmanager
def trava_referencias_playlist() -> Any:
    """Serializa plano+movimento+aplicação das referências de playlist.

    Duas faixas da mesma playlist renomeadas em paralelo não podem
    planejar sobre o mesmo .m3u e uma sobrescrever a outra.
    """
    with _trava_referencias:
        yield


def _chave_caminho(path: Any) -> str:
    # normcase dobra a caixa só onde o sistema a ignora (Windows);
    # em volume sensível a maiúsculas (Linux), ``Faixa.flac`` e
    # ``faixa.flac`` são faixas distintas e nunca se confundem.
    return os.path.normcase(os.path.abspath(str(path)))


def _mesmo_caminho(a: Any, b: Any) -> bool:
    """Mesma entrada de diretório conforme a resolução do sistema.

    Grafia exata (``normcase``), grafia alternativa da mesma entrada
    em volume que ignora maiúsculas/normalização Unicode (APFS
    padrão: ``faixa.flac`` resolve p/ ``Faixa.flac`` e acento
    decomposto p/ o composto) e symlink cujo alvo é a entrada
    movida contam como o mesmo caminho. Hardlink é entrada
    independente: ``Faixa.flac``/``Arquivo.flac`` (ou ``Mix.m3u8``/
    ``mix.m3u8`` em hardlink) compartilham inode, mas renomear um
    não invalida o outro -- nem a playlist que o cita, nem a outra
    playlist. Sem dobrar a caixa globalmente.
    """
    if _chave_caminho(a) == _chave_caminho(b):
        return True
    caminho_a, caminho_b = str(a), str(b)
    try:
        if not os.path.samefile(caminho_a, caminho_b):
            return False
        if os.path.islink(caminho_a) or os.path.islink(caminho_b):
            # Symlink depende da entrada do alvo: só é o mesmo
            # caminho se o alvo for a entrada comparada.
            return _mesmo_caminho(
                os.path.realpath(caminho_a), os.path.realpath(caminho_b)
            )
        pasta_a, nome_a = os.path.split(os.path.abspath(caminho_a))
        pasta_b, nome_b = os.path.split(os.path.abspath(caminho_b))

        def chave_nome(nome: str) -> str:
            # NFC + casefold: acento composto/decomposto e caixa são
            # a mesma grafia p/ comparar; quem prova ser a mesma
            # entrada é o samefile + a listagem da pasta abaixo.
            return unicodedata.normalize("NFC", nome).casefold()

        if chave_nome(nome_a) != chave_nome(nome_b):
            return False  # hardlink com outro nome: entrada distinta
        if not os.path.samefile(pasta_a, pasta_b):
            return False  # mesmo nome em pastas distintas: hardlink
        grafias = [
            nome
            for nome in os.listdir(pasta_a)
            if chave_nome(nome) == chave_nome(nome_a)
        ]
        # Uma grafia só na pasta = mesma entrada com caixa/acento em
        # outra forma; duas grafias listadas = entradas distintas
        # (hardlinks) no mesmo volume sensível.
        return len(grafias) <= 1
    except (OSError, ValueError):
        # Byte nulo de URI ``file:`` inválida e afins: sem
        # correspondência, sem bloquear a renomeação das demais.
        return False


def _subpastas(pasta: str) -> list[str]:
    try:
        nomes = sorted(os.listdir(pasta))
    except OSError:
        return []
    return [
        os.path.join(pasta, nome)
        for nome in nomes
        if os.path.isdir(os.path.join(pasta, nome))
    ]


def _pastas_playlist_conhecidas(audio: str, raizes: Any) -> list[str]:
    """Pastas onde uma referência conhecida à faixa pode morar.

    A própria pasta da faixa, as raízes informadas (pasta do comando,
    pasta padrão, raiz da biblioteca) e as playlists
    (``<raiz>/Playlist/<nome>``) de cada raiz e de cada ancestral da
    faixa -- assim faixa de álbum referenciada por playlist é achada
    mesmo com o `tags` rodando só na pasta do álbum.
    """
    pastas: list[str] = []

    def adicionar(pasta: Any) -> None:
        if not pasta:
            return
        absoluta = os.path.abspath(os.path.expanduser(str(pasta)))
        if os.path.isdir(absoluta) and not any(
            _mesmo_caminho(absoluta, vista) for vista in pastas
        ):
            pastas.append(absoluta)

    def adicionar_raiz(raiz: Any) -> None:
        if not raiz:
            return
        absoluta = os.path.abspath(os.path.expanduser(str(raiz)))
        adicionar(absoluta)
        for sub in _subpastas(os.path.join(absoluta, PLAYLIST_FOLDER)):
            adicionar(sub)
        if os.path.basename(absoluta) == PLAYLIST_FOLDER:
            for sub in _subpastas(absoluta):
                adicionar(sub)

    adicionar(os.path.dirname(os.path.abspath(audio)))
    for raiz in raizes or ():
        adicionar_raiz(raiz)
    ancestral = os.path.dirname(os.path.abspath(audio))
    while True:
        for sub in _subpastas(os.path.join(ancestral, PLAYLIST_FOLDER)):
            adicionar(sub)
        if os.path.basename(ancestral) == PLAYLIST_FOLDER:
            for sub in _subpastas(ancestral):
                adicionar(sub)
        pai = os.path.dirname(ancestral)
        if pai == ancestral:
            break
        ancestral = pai
    return pastas


def _arquivos_referencia(audio: str, raizes: Any, arquivos: Any) -> list[str]:
    achados: list[str] = []

    def adicionar(caminho: str) -> None:
        if os.path.lexists(caminho) and not any(
            _mesmo_caminho(caminho, visto) for visto in achados
        ):
            achados.append(caminho)

    if arquivos is not None:
        for item in arquivos or ():
            caminho = item.get("arquivo") if isinstance(item, dict) else item
            if caminho:
                adicionar(os.path.abspath(str(caminho)))
        return achados
    for pasta in _pastas_playlist_conhecidas(audio, raizes):
        try:
            nomes = sorted(os.listdir(pasta))
        except OSError:
            continue
        for nome in nomes:
            if nome != LINKS_FILENAME and not nome.lower().endswith((".m3u", ".m3u8")):
                continue
            adicionar(os.path.join(pasta, nome))
    return achados


def _resolver_referencia(valor: str, pasta: str) -> str:
    if os.path.isabs(valor):
        return os.path.abspath(valor)
    return os.path.abspath(os.path.join(pasta, valor))


def _nova_referencia(valor: str, pasta: str, novo: str) -> str:
    if os.path.isabs(valor):
        return os.path.abspath(novo)
    relativo = os.path.relpath(os.path.abspath(novo), pasta)
    if "/" in valor and "\\" not in valor:
        relativo = relativo.replace(os.sep, "/")
    return relativo


_URI_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_UNIDADE_WINDOWS_RE = re.compile(r"^[A-Za-z]:[\\/]")


def _eh_uri_nao_local(valor: str) -> bool:
    """URI de streaming/outro esquema (https:, rtsp:, spotify:...).

    Não é caminho local: reapontar/recaucular p/ a pasta nova
    quebrava a entrada (``https://`` virava ``https:/`` relativo).
    ``file:`` é local e letra de unidade do Windows (``C:\\``)
    não é esquema.
    """
    texto = str(valor or "").strip()
    if texto.lower().startswith("file:") or _UNIDADE_WINDOWS_RE.match(texto):
        return False
    # Esquema reconhecível é streaming mesmo com espaço literal
    # (``https://radio.example/Live Show.mp3``): preservar, nunca
    # recaucular p/ a pasta nova.
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", texto):
        return True
    esquema = re.match(r"^([A-Za-z][A-Za-z0-9+.-]*):", texto)
    if esquema and esquema.group(1).lower() in {
        "http",
        "https",
        "ftp",
        "ftps",
        "rtsp",
        "rtmp",
        "rtmps",
        "mms",
        "mmsh",
        "udp",
        "tcp",
        "srt",
        "spotify",
        "magnet",
        "data",
        "blob",
        "qobuz",
        "tidal",
        "deezer",
    }:
        return True
    # ``C:Faixa.flac`` é caminho relativo à unidade (Windows) e nome
    # local ambíguo com dois-pontos+espaço (``Intro: Live.flac``,
    # POSIX) só é local pela correspondência com o mapa de faixas.
    if re.match(r"^[A-Za-z]:", texto) or " " in texto:
        return False
    return bool(_URI_RE.match(texto))


def _caminho_da_linha_m3u(linha: str, pasta: str) -> str | None:
    texto = linha.strip()
    if not texto or texto.startswith("#"):
        return None
    if _eh_uri_nao_local(texto):
        # Ambíguo com dois-pontos+espaço (``Data: Live.wav``) que
        # existe como arquivo local na pasta antiga é caminho, não
        # streaming -- mesmo fora do mapa de movimentos, a entrada
        # recalcula p/ a pasta nova. ``://`` nunca é local.
        if "://" not in texto and os.path.lexists(os.path.join(pasta, texto)):
            return _resolver_referencia(texto, pasta)
        return None
    if texto.lower().startswith("file:"):
        # URI gravada no Windows pode vir com barras invertidas
        # (``file://D:\\Musicas\\Minha%20Faixa.flac``): sem
        # normalizar, o caminho resolvido não casa com a faixa e a
        # playlist simbólica não bloqueia a renomeação.
        partes = urllib.parse.urlsplit(texto.replace("\\", "/"))
        caminho = urllib.request.url2pathname(partes.path)
        if partes.netloc and partes.netloc not in ("", "localhost"):
            # ``file://D:/...``: a "rede" é a letra da unidade.
            if re.fullmatch(r"[A-Za-z]:", partes.netloc):
                caminho = f"{partes.netloc}{caminho}"
            else:
                caminho = f"//{partes.netloc}{caminho}"
        if re.match(r"^/[A-Za-z]:/", caminho):
            caminho = caminho[1:]
        return os.path.abspath(caminho)
    return _resolver_referencia(texto, pasta)


def _linha_m3u_nova(linha: str, pasta: str, novo: str) -> str:
    texto = linha.strip()
    if texto.lower().startswith("file:"):
        return "file:" + urllib.request.pathname2url(os.path.abspath(novo))
    referencia = _nova_referencia(texto, pasta, novo)
    # Nome iniciado por ``#`` sem o ``./`` viraria comentário no M3U
    # e o player pularia a faixa reapontada.
    return f"./{referencia}" if referencia.startswith("#") else referencia


def _cita_movimento(
    tipo: str, antes: bytes, pasta: str, antigos: list[str]
) -> bool | None:
    """A referência cita alguma faixa movida? ``None`` = não deu p/ ler.

    Mesmo parser/comparação da atualização (URI ``file:`` codificada,
    grafia da mesma entrada): decidir por bytes literais deixava
    playlist simbólica com ``file:///music/Minha%20Faixa.flac`` passar
    e a faixa renomeava sem preservar a referência. Conteúdo inválido
    devolve ``None`` e quem chama cai na busca textual.
    """
    if tipo == "links":
        try:
            dados = json.loads(antes.decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError):
            return None
        links = dados.get("links") if isinstance(dados, dict) else None
        if not isinstance(links, dict):
            return None
        # Casa pelo caminho resolvido mesmo com dois-pontos no nome
        # local; URI de streaming não resolve p/ faixa conhecida.
        return any(
            isinstance(valor, str)
            and any(
                _mesmo_caminho(_resolver_referencia(valor, pasta), antigo)
                for antigo in antigos
            )
            for valor in links.values()
        )
    corpo = antes[3:] if antes.startswith(b"\xef\xbb\xbf") else antes
    try:
        texto = corpo.decode("utf-8")
    except UnicodeDecodeError:
        return None
    for linha in texto.splitlines():
        resolvido = _caminho_da_linha_m3u(linha, pasta)
        if resolvido is None and linha.strip() and not linha.strip().startswith("#"):
            # Nome local ambíguo com dois-pontos (``Intro:Live.flac``)
            # só é local se resolver p/ uma faixa conhecida do mapa;
            # streaming (https:/spotify:) não casa e segue ignorado.
            candidato = _resolver_referencia(linha.strip(), pasta)
            if any(_mesmo_caminho(candidato, antigo) for antigo in antigos):
                resolvido = candidato
        if resolvido is not None and any(
            _mesmo_caminho(resolvido, antigo) for antigo in antigos
        ):
            return True
    return False


def planejar_atualizacao_referencias_multiplas(
    movimentos: Any,
    *,
    raizes: Any = (),
    arquivos: Any = None,
    destinos_arquivos: Any = None,
    pastas_atuais: Any = None,
    sem_recalculo_fora_do_mapa: Any = None,
) -> tuple[list[dict[str, Any]], str, str]:
    """Plano p/ trocar referências de vários movimentos de uma vez.

    ``movimentos``: pares ``(antigo, novo)``. Cada arquivo de
    referência é lido/reescrito uma vez só, com todos os reapontamentos
    juntos (organize move o álbum inteiro; planos um a um conflitariam
    no mesmo ``.m3u``). Devolve ``(plano, motivo, antigo)``: motivo não
    vazio = referência conhecida não migrável e ``antigo`` é a faixa
    afetada -- quem chama preserva o caminho dela (no organize, bloqueia
    o álbum dela). O plano guarda bytes de antes/depois por arquivo p/
    aplicar atomicamente e desfazer no meio se falhar.
    """
    pares: list[tuple[str, str]] = []
    for antigo, novo in movimentos or ():
        antigo_abs = os.path.abspath(str(antigo))
        novo_abs = os.path.abspath(str(novo))
        if not _mesmo_caminho(antigo_abs, novo_abs):
            pares.append((antigo_abs, novo_abs))
    if not pares:
        return [], "", ""
    antigos = [antigo for antigo, _novo in pares]
    # Destino por grafia exata primeiro; grafia alternativa da mesma
    # entrada (APFS) só entre candidatos de mesmo nome dobrado.
    por_chave = {_chave_caminho(antigo): novo for antigo, novo in pares}
    por_nome: dict[str, list[tuple[str, str]]] = {}
    for antigo, novo in pares:
        chave_nome = unicodedata.normalize("NFC", os.path.basename(antigo)).casefold()
        por_nome.setdefault(chave_nome, []).append((antigo, novo))

    def par_de(resolvido: str) -> tuple[str, str] | None:
        direto = por_chave.get(_chave_caminho(resolvido))
        if direto is not None:
            antigo = next(
                antigo for antigo, _novo in pares if _mesmo_caminho(resolvido, antigo)
            )
            return antigo, direto
        chave_nome = unicodedata.normalize(
            "NFC", os.path.basename(resolvido)
        ).casefold()
        for antigo, novo in por_nome.get(chave_nome, ()):
            if _mesmo_caminho(resolvido, antigo):
                return antigo, novo
        return None

    def destino_de(resolvido: str) -> str | None:
        par = par_de(resolvido)
        return par[1] if par is not None else None

    def afetado(antes: bytes) -> str:
        """Antigo citado textualmente (fallback p/ conteúdo inválido)."""
        for antigo in antigos:
            if (
                os.path.basename(antigo).encode("utf-8", "surrogateescape") in antes
                or antigo.encode("utf-8", "surrogateescape") in antes
            ):
                return antigo
        return ""

    referencia_arquivos: list[str] = []
    donos: dict[str, list[str]] = {}
    for antigo in antigos:
        for arquivo in _arquivos_referencia(antigo, raizes, arquivos):
            donos.setdefault(_chave_caminho(arquivo), [])
            if antigo not in donos[_chave_caminho(arquivo)]:
                donos[_chave_caminho(arquivo)].append(antigo)
            if not any(_mesmo_caminho(arquivo, visto) for visto in referencia_arquivos):
                referencia_arquivos.append(arquivo)

    def antigo_afetado(arquivo: str, antes: bytes, tipo: str) -> str:
        pasta = os.path.dirname(arquivo)
        for antigo in antigos:
            if _cita_movimento(tipo, antes, pasta, [antigo]):
                return antigo
        textual = afetado(antes)
        if textual:
            return textual
        candidatos = donos.get(_chave_caminho(arquivo)) or antigos
        return candidatos[0] if candidatos else ""

    destinos_mapa = {
        _chave_caminho(origem): os.path.abspath(str(destino))
        for origem, destino in (destinos_arquivos or {}).items()
    }
    pastas_mapa = {
        _chave_caminho(origem): os.path.abspath(str(pasta))
        for origem, pasta in (pastas_atuais or {}).items()
    }
    # Arquivos já parcialmente corrigidos (undo repetido): entrada
    # fora do mapa já está relativa à pasta final e não recalcula
    # de novo a partir da pasta antiga.
    sem_recalculo = {
        _chave_caminho(str(arquivo)) for arquivo in (sem_recalculo_fora_do_mapa or ())
    }
    plano: list[dict[str, Any]] = []
    for arquivo in referencia_arquivos:
        tipo = "links" if os.path.basename(arquivo) == LINKS_FILENAME else "m3u"
        pasta = pastas_mapa.get(_chave_caminho(arquivo), os.path.dirname(arquivo))
        try:
            with open(arquivo, "rb") as handle:
                antes = handle.read()
        except OSError as exc:
            candidatos = donos.get(_chave_caminho(arquivo)) or antigos
            return (
                [],
                f"referência de playlist ilegível: {os.path.basename(arquivo)} ({exc})",
                candidatos[0] if candidatos else "",
            )
        cita = _cita_movimento(tipo, antes, pasta, antigos)
        if cita is None:
            cita = bool(afetado(antes))
        if os.path.islink(arquivo):
            if cita:
                return (
                    [],
                    "referência de playlist é link simbólico: "
                    f"{os.path.basename(arquivo)}",
                    antigo_afetado(arquivo, antes, tipo),
                )
            continue
        arquivo_destino = destinos_mapa.get(_chave_caminho(arquivo), arquivo)
        pasta_nova = os.path.dirname(arquivo_destino)
        depois: bytes | None = None
        # Movimentos efetivamente reconhecidos neste arquivo (mesma
        # resolução que reaponta, URI file: codificada inclusa):
        # progresso do undo parcial grava só esses pares.
        movimentos_reconhecidos: set[str] = set()
        if tipo == "links":
            try:
                dados = json.loads(antes.decode("utf-8-sig"))
            except (UnicodeDecodeError, ValueError):
                dados = None
            links = dados.get("links") if isinstance(dados, dict) else None
            if not isinstance(links, dict):
                if cita:
                    return (
                        [],
                        "índice de playlist inválido citando a faixa: "
                        f"{os.path.basename(arquivo)}",
                        antigo_afetado(arquivo, antes, tipo),
                    )
                continue
            mudou = False
            for chave, valor in list(links.items()):
                if not isinstance(valor, str):
                    continue
                resolvido = _resolver_referencia(valor, pasta)
                par_ref = par_de(resolvido)
                if par_ref is not None:
                    movimentos_reconhecidos.add(par_ref[0])
                destino_ref: str | None = par_ref[1] if par_ref else None
                if (
                    destino_ref is None
                    and _eh_uri_nao_local(valor)
                    and not (
                        "://" not in valor
                        and os.path.lexists(os.path.join(pasta, valor.strip()))
                    )
                ):
                    continue
                if (
                    destino_ref is None
                    and pasta_nova != pasta
                    and _chave_caminho(arquivo) not in sem_recalculo
                ):
                    destino_ref = resolvido  # só a pasta do índice muda
                if destino_ref is not None:
                    nova = _nova_referencia(valor, pasta_nova, destino_ref)
                    if nova != valor:
                        links[chave] = nova
                        mudou = True
            if mudou:
                depois = (
                    json.dumps(dados, ensure_ascii=False, indent=2) + "\n"
                ).encode("utf-8")
        else:
            bom = antes.startswith(b"\xef\xbb\xbf")
            corpo = antes[3:] if bom else antes
            try:
                texto = corpo.decode("utf-8")
            except UnicodeDecodeError:
                if cita:
                    return (
                        [],
                        "playlist ilegível citando a faixa: "
                        f"{os.path.basename(arquivo)}",
                        antigo_afetado(arquivo, antes, tipo),
                    )
                continue
            linhas = texto.splitlines(keepends=True)
            mudou = False
            for indice, linha in enumerate(linhas):
                if linha.endswith("\r\n"):
                    conteudo, fim = linha[:-2], "\r\n"
                elif linha.endswith(("\n", "\r")):
                    conteudo, fim = linha[:-1], linha[-1]
                else:
                    conteudo, fim = linha, ""
                resolvido_linha = _caminho_da_linha_m3u(conteudo, pasta)
                par_linha = (
                    par_de(resolvido_linha) if resolvido_linha is not None else None
                )
                if par_linha is not None:
                    movimentos_reconhecidos.add(par_linha[0])
                destino_linha: str | None = par_linha[1] if par_linha else None
                if destino_linha is None and resolvido_linha is None:
                    # Ambíguo com dois-pontos: só reaponta se resolver
                    # p/ faixa conhecida; streaming fica intacto e
                    # não é recalculado p/ a pasta nova.
                    texto_linha = conteudo.strip()
                    if texto_linha and not texto_linha.startswith("#"):
                        candidato = _resolver_referencia(texto_linha, pasta)
                        par_candidato = par_de(candidato)
                        destino_linha = par_candidato[1] if par_candidato else None
                        if destino_linha is not None and par_candidato is not None:
                            movimentos_reconhecidos.add(par_candidato[0])
                            resolvido_linha = candidato
                if (
                    destino_linha is None
                    and resolvido_linha is not None
                    and pasta_nova != pasta
                    and _chave_caminho(arquivo) not in sem_recalculo
                ):
                    destino_linha = resolvido_linha  # só a pasta da playlist muda
                if destino_linha is not None:
                    nova_linha = _linha_m3u_nova(conteudo, pasta_nova, destino_linha)
                    if nova_linha != conteudo.strip():
                        linhas[indice] = nova_linha + fim
                        mudou = True
            if mudou:
                depois = (b"\xef\xbb\xbf" if bom else b"") + "".join(linhas).encode(
                    "utf-8"
                )
        if depois is not None and depois != antes:
            plano.append(
                {
                    "tipo": tipo,
                    "arquivo": arquivo,
                    "arquivo_destino": arquivo_destino,
                    "antes": antes,
                    "depois": depois,
                    "movimentos": sorted(movimentos_reconhecidos),
                }
            )
    return plano, "", ""


def planejar_atualizacao_referencias(
    antigo: str,
    novo: str,
    *,
    raizes: Any = (),
    arquivos: Any = None,
) -> tuple[list[dict[str, Any]], str]:
    """Plano p/ trocar referências conhecidas de ``antigo`` p/ ``novo``.

    Devolve ``(plano, motivo)``: motivo não vazio = referência
    conhecida não migrável (o chamador preserva o caminho do áudio e
    informa o motivo). O plano guarda bytes de antes/depois por
    arquivo p/ aplicar atomicamente e desfazer no meio se falhar.
    ``destinos_arquivos`` mapeia arquivo de referência que também se
    move (organize): a referência nova sai relativa à pasta de destino
    dele, e referência a faixa não movida é recalculada p/ a pasta nova.
    ``pastas_atuais`` diz de qual pasta o conteúdo atual foi calculado
    quando ela difere da pasta onde o arquivo está agora (undo do
    organize: arquivo já voltou, conteúdo ainda relativo ao destino).
    """
    plano, motivo, _afetado = planejar_atualizacao_referencias_multiplas(
        [(antigo, novo)], raizes=raizes, arquivos=arquivos
    )
    return plano, motivo


def referencias_do_plano(plano: Any) -> list[dict[str, str]]:
    """Parte serializável do plano (p/ o diário do `tags --undo`)."""
    return [
        {"tipo": str(item.get("tipo") or ""), "arquivo": str(item["arquivo"])}
        for item in plano or ()
    ]


def _gravar_bytes_atomico(arquivo: str, dados: bytes) -> None:
    pasta = os.path.dirname(arquivo) or "."
    fd, temporario = tempfile.mkstemp(dir=pasta, prefix=".~playlist_")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(dados)
            handle.flush()
            with contextlib.suppress(OSError):
                os.fsync(handle.fileno())
        with contextlib.suppress(OSError):
            os.chmod(temporario, os.stat(arquivo).st_mode)
        replace_atomic(temporario, arquivo)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(temporario)
        raise


def aplicar_plano_referencias(plano: Any, *, ao_mudar: Any = None) -> str:
    """Aplica o plano; falha no meio desfaz os já aplicados.

    Devolve motivo vazio no sucesso. Arquivo que mudou desde o plano
    (outra escrita) não é sobrescrito: o plano inteiro é recusado.
    ``ao_mudar(arquivo, aplicado)`` é chamado (e quem chama persiste)
    logo após cada substituição e após cada desfazer: interrupção
    (Ctrl+C/kill) no meio do lote deixa registro de quais playlists
    já foram gravadas p/ a recuperação reconciliar, em vez de só o
    lote inteiro marcado no fim. Interrupção também tenta desfazer
    os já aplicados antes de propagar.
    """
    aplicados: list[dict[str, Any]] = []

    def _desfazer_aplicados() -> str:
        motivo = ""
        for feito in reversed(aplicados):
            try:
                _gravar_bytes_atomico(str(feito["arquivo"]), feito["antes"])
            except OSError as erro_rollback:
                motivo += (
                    "; desfazer "
                    f"{os.path.basename(str(feito['arquivo']))} também "
                    f"falhou: {erro_rollback}"
                )
            else:
                if ao_mudar is not None:
                    ao_mudar(str(feito["arquivo"]), False)
        return motivo

    for item in plano or ():
        arquivo = str(item["arquivo"])
        try:
            if os.path.islink(arquivo):
                raise OSError("referência virou link simbólico")
            with open(arquivo, "rb") as handle:
                atual = handle.read()
            if atual != item["antes"]:
                raise OSError("referência mudou durante a renomeação")
            _gravar_bytes_atomico(arquivo, item["depois"])
            aplicados.append(item)
            if ao_mudar is not None:
                ao_mudar(arquivo, True)
        except OSError as exc:
            motivo = (
                "não foi possível atualizar a referência de playlist "
                f"{os.path.basename(arquivo)}: {exc}"
            )
            motivo += _desfazer_aplicados()
            return motivo
        except BaseException:
            _desfazer_aplicados()
            raise
    return ""


def atualizar_referencias_conhecidas(
    antigo: str,
    novo: str,
    *,
    raizes: Any = (),
    arquivos: Any = None,
) -> tuple[list[dict[str, str]], str]:
    """Planeja e aplica a troca de referências; devolve ``(refs, motivo)``."""
    with trava_referencias_playlist():
        plano, motivo = planejar_atualizacao_referencias(
            antigo, novo, raizes=raizes, arquivos=arquivos
        )
        if motivo:
            return [], motivo
        motivo = aplicar_plano_referencias(plano)
        if motivo:
            return [], motivo
        return referencias_do_plano(plano), ""


# --------------------------------------------------------------------------
# Tags
# --------------------------------------------------------------------------
def read_track_id(path: Any) -> Any:
    """ID Qobuz gravado na tag (QDL_TRACK_ID ou QOBUZTRACKID) ou None."""
    try:
        if path.lower().endswith(".flac"):
            from mutagen.flac import FLAC

            audio = FLAC(path)
            vals = audio.get("QDL_TRACK_ID") or audio.get("QOBUZTRACKID") or [None]
            return str(vals[0]) if vals[0] else None
        from mutagen.id3 import ID3

        audio_id3 = ID3(path)
        frame = (
            audio_id3.get("TXXX:QDL_TRACK_ID")
            or audio_id3.get("TXXX:qdl_track_id")
            or audio_id3.get("TXXX:QOBUZTRACKID")
        )
        return str(frame.text[0]) if frame else None
    except Exception:
        return None


def audio_rank(path: Any) -> Any:
    """Tupla comparável de qualidade: FLAC > MP3; depois bits, taxa/bitrate.
    None se não der pra ler (nesse caso nada é apagado)."""
    try:
        from mutagen import File

        audio = File(path)
        info = getattr(audio, "info", None)
        if info is None:
            return None
        if path.lower().endswith(".flac"):
            return (
                1,
                int(getattr(info, "bits_per_sample", 0) or 0),
                int(getattr(info, "sample_rate", 0) or 0),
            )
        return (0, 0, int(getattr(info, "bitrate", 0) or 0))
    except Exception:
        return None


def _arquivos_de_audio(directory: Any) -> list[str]:
    """Caminhos de áudio sob `directory` via scandir (sem stat por arquivo)."""
    encontrados: list[str] = []
    pilha = [str(directory)]
    while pilha:
        atual = pilha.pop()
        try:
            with os.scandir(atual) as entradas:
                for entrada in entradas:
                    try:
                        if entrada.is_dir(follow_symlinks=False):
                            pilha.append(entrada.path)
                        elif entrada.name.lower().endswith(AUDIO_EXTS):
                            encontrados.append(entrada.path)
                    except OSError:
                        continue
        except OSError:
            continue
    return encontrados


# Acima disto, ler a tag de cada arquivo em série domina a varredura
# (disco/iCloud lento): as leituras rodam em paralelo, ordem preservada.
_SCAN_PARALELO_MINIMO = 8
_SCAN_PARALELO_MAXIMO = 8


def scan_track_paths(directory: Any, reader: Any = read_track_id) -> Any:
    """{id: [caminhos]} de todos os áudios sob `directory`.

    A coleta usa ``os.scandir`` e, com muitos arquivos, o leitor de tags
    roda em threads (é leitura de disco; o resultado e a ordem são os
    mesmos da leitura em série).
    """
    caminhos = _arquivos_de_audio(directory)
    # Pool dedicado de scan, compartilhado pelo processo (antes um pool
    # novo era criado e destruído a cada varredura). Se já estamos numa
    # thread do próprio pool, lê em série: aninhar map no mesmo pool
    # travaria todas as threads esperando umas pelas outras.
    if len(
        caminhos
    ) >= _SCAN_PARALELO_MINIMO and not threading.current_thread().name.startswith(
        "qobuz-scan"
    ):
        from qobuz_dl.downloads.executors import scan_executor

        ids = list(scan_executor().map(reader, caminhos))
    else:
        ids = [reader(caminho) for caminho in caminhos]
    out: dict[str, list[str]] = {}
    for caminho, tid in zip(caminhos, ids):
        if tid:
            out.setdefault(str(tid), []).append(os.path.abspath(caminho))
    return out


# --------------------------------------------------------------------------
# Banco de downloads (tabela `downloads`, ver db.py)
# --------------------------------------------------------------------------
@contextlib.contextmanager
def _conn(db_path: Any) -> Any:
    c = sqlite3.connect(db_path, timeout=_SQLITE_TIMEOUT)
    try:
        yield c
        c.commit()
    finally:
        c.close()


def _db_rows(db_path: Any, ids: Any) -> Any:
    """[(id, saved_path)] das faixas (media_type='track') já registradas."""
    ids = [str(i) for i in ids]
    rows = []
    try:
        with _conn(db_path) as c:
            for i in range(0, len(ids), 400):
                chunk = ids[i : i + 400]
                q = ",".join("?" * len(chunk))
                rows.extend(
                    c.execute(
                        "SELECT id, saved_path FROM downloads "
                        f"WHERE media_type='track' AND id IN ({q})",
                        chunk,
                    ).fetchall()
                )
    except sqlite3.Error as e:
        logger.debug("Falha ao consultar downloads: %s", e)
    return [(str(a), b or "") for a, b in rows]


def _db_set_path(db_path: Any, track_id: Any, new_path: Any) -> None:
    _db_set_paths(db_path, [(track_id, new_path)])


def _db_set_paths(db_path: Any, pares: Any) -> None:
    """Atualiza saved_path de várias faixas numa conexão/transação só."""
    linhas = [(novo, str(tid)) for tid, novo in (pares or [])]
    if not linhas:
        return
    try:
        with _conn(db_path) as c:
            c.executemany(
                "UPDATE downloads SET saved_path=? WHERE id=? AND media_type='track'",
                linhas,
            )
    except sqlite3.Error as e:
        logger.debug("Falha ao atualizar caminhos no banco: %s", e)


def _db_register_tracks(
    db_path: Any,
    files: Any,
    reg: Any,
    reader: Callable[[str], Any] = read_track_id,
) -> Any:
    """Registra faixas e corrige referências obsoletas no banco.

    Se o caminho antigo ainda contém esta faixa, preservamos a referência para
    que a etapa seguinte compare as cópias e mantenha a de melhor qualidade.
    Se sumiu ou aponta para outro ID, atualizamos para o arquivo recém-validado.

    Em lote: uma consulta por bloco de IDs (antes um SELECT por faixa),
    leitura da tag do caminho antigo em paralelo no pool de scan e
    INSERT/UPDATE com executemany numa transação só.
    """
    itens = [(str(tid), os.path.abspath(path)) for tid, path in files.items()]
    if not itens:
        return 0
    _por_id = reg.get("qualidades_por_id") or {}

    def _qualidade(tid: str) -> Any:
        return (_por_id.get(tid) or {}).get("quality", reg.get("quality", 27))

    def _valores(tid: str, novo: str) -> tuple:
        _q = _por_id.get(tid) or {}
        return (
            _q.get("format") or _q.get("formato") or reg.get("file_format", "FLAC"),
            reg.get("quality_met", 0),
            _q.get("bit_depth", reg.get("bit_depth")),
            _q.get("sampling_rate", reg.get("sampling_rate")),
            novo,
            f"{_WEB_URL}track/{tid}",
            reg.get("release_date", "") or "",
            reg.get("artist", "") or "",
            reg.get("album", "") or "",
        )

    n = 0
    try:
        with _conn(db_path) as c:
            existentes: dict[tuple[str, Any], str] = {}
            ids = [tid for tid, _path in itens]
            for i in range(0, len(ids), 400):
                parte = ids[i : i + 400]
                q = ",".join("?" * len(parte))
                for tid, quality, saved_path in c.execute(
                    "SELECT id, quality, saved_path FROM downloads "
                    f"WHERE media_type='track' AND id IN ({q})",
                    parte,
                ):
                    existentes[(str(tid), quality)] = str(saved_path or "")

            insercoes: list[tuple] = []
            conferir: list[tuple[str, str, str]] = []  # tid, novo, antigo
            for tid, novo in itens:
                chave = (tid, _qualidade(tid))
                if chave not in existentes:
                    insercoes.append((tid, _qualidade(tid), *_valores(tid, novo)))
                else:
                    conferir.append((tid, novo, existentes[chave]))

            def _antigo_valido(item: tuple[str, str, str]) -> bool:
                tid, _novo, antigo = item
                try:
                    return bool(
                        antigo
                        and os.path.isfile(antigo)
                        and os.path.getsize(antigo) > 0
                        and str(reader(antigo) or "") == tid
                    )
                except (OSError, ValueError):
                    return False

            if len(conferir) > 1 and not threading.current_thread().name.startswith(
                "qobuz-scan"
            ):
                from qobuz_dl.downloads.executors import scan_executor

                validos = list(scan_executor().map(_antigo_valido, conferir))
            else:
                validos = [_antigo_valido(item) for item in conferir]
            atualizacoes = [
                (*_valores(tid, novo), tid, _qualidade(tid))
                for (tid, novo, _antigo), valido in zip(conferir, validos)
                if not valido
            ]

            antes = c.total_changes
            if insercoes:
                c.executemany(
                    "INSERT OR IGNORE INTO downloads (id, media_type, quality, "
                    "file_format, quality_met, bit_depth, sampling_rate, "
                    "saved_path, url, release_date, status, artist, album) "
                    "VALUES (?, 'track', ?, ?, ?, ?, ?, ?, ?, ?, 'downloaded', ?, ?)",
                    insercoes,
                )
            n = max(0, c.total_changes - antes)
            if atualizacoes:
                c.executemany(
                    "UPDATE downloads SET file_format=?, quality_met=?, "
                    "bit_depth=?, sampling_rate=?, saved_path=?, url=?, "
                    "release_date=?, status='downloaded', artist=?, album=? "
                    "WHERE id=? AND media_type='track' AND quality=?",
                    atualizacoes,
                )
    except sqlite3.Error as e:
        logger.debug("Falha ao registrar faixas no banco: %s", e)
    return n


# --------------------------------------------------------------------------
# .m3u e limpeza
# --------------------------------------------------------------------------
def _rewrite_m3u(pl_dir: Any, mapping: Any) -> None:
    """Troca, nos .m3u/.m3u8 da pasta, o caminho antigo pelo novo (mantém a
    ordem e os #EXTINF). `mapping`: {caminho_abs_antigo: caminho_abs_novo}."""
    try:
        names = [n for n in os.listdir(pl_dir) if n.lower().endswith((".m3u", ".m3u8"))]
    except OSError:
        return
    norm = {os.path.normpath(k): v for k, v in mapping.items()}
    for name in names:
        path = os.path.join(pl_dir, name)
        try:
            with open(path, encoding="utf-8") as f:
                lines = f.read().split("\n")
        except (OSError, UnicodeDecodeError):
            logger.debug("Playlist ilegível, ignorada: %s", path, exc_info=True)
            continue
        changed = False
        for i, line in enumerate(lines):
            if not line or line.startswith("#"):
                continue
            new = norm.get(os.path.normpath(os.path.join(pl_dir, line)))
            if new:
                lines[i] = os.path.relpath(new, pl_dir)
                changed = True
        if changed:
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))


def _move_or_drop_lrc(src: Any, dst: Any) -> None:
    """Sidecars (.lrc/.ttml) do arquivo apagado: vão pro álbum ou somem."""
    for extensao in (".lrc", ".ttml"):
        s = os.path.splitext(src)[0] + extensao
        if not os.path.isfile(s):
            continue
        d = os.path.splitext(dst)[0] + extensao
        with contextlib.suppress(OSError):
            if os.path.exists(d):
                os.remove(s)
            else:
                replace_atomic(s, d)


def _prune_empty_dirs(start: Any, stop: Any) -> None:
    """Remove pastas vazias de `start` subindo até (sem incluir) `stop`."""
    cur = os.path.abspath(start)
    stop = os.path.abspath(stop)
    while cur != stop and _is_under(cur, stop):
        try:
            os.rmdir(cur)
        except OSError:
            break
        cur = os.path.dirname(cur)


# --------------------------------------------------------------------------
# Operação principal
# --------------------------------------------------------------------------
def absorb_playlist_copies_sync(
    library_root: Any,
    db_path: Any,
    dest_files: Any,
    reg: Any = None,
    reader: Any = read_track_id,
    ranker: Any = audio_rank,
    dedupe: bool = True,
) -> Any:
    """Faz as faixas em `dest_files` ({id: caminho no álbum}) existirem só no
    álbum. Retorna {"absorbed": [(id, antigo, novo)], "kept": [caminhos],
    "registered": n}.

    `dedupe=False` (config `playlist_dedupe = false`) só REGISTRA as faixas no
    banco, sem mexer em nenhuma playlist: o registro por ID é o que impede um
    novo download da faixa depois, então ele não pode depender dessa opção."""
    stats: _AbsorbStats = {"absorbed": [], "kept": [], "registered": 0}
    dest = {str(k): os.path.abspath(v) for k, v in (dest_files or {}).items()}
    if not dest:
        return stats

    if db_path and reg is not None:
        stats["registered"] = _db_register_tracks(db_path, dest, reg, reader)

    if not dedupe:
        return stats

    root = playlist_root(library_root)
    base = os.path.abspath(os.path.expanduser(str(library_root)))

    # 1) onde estão as outras cópias dessas faixas: as de playlist (em Playlist/)
    #    e qualquer outra que o banco conheça dentro da biblioteca (faixa baixada
    #    avulsa, nome antigo...). O álbum vence: a faixa passa a existir só nele.
    copies: dict[str, set[str]] = {}
    if db_path:
        for tid, p in _db_rows(db_path, dest):
            if os.path.isdir(p) and _is_under(p, root):
                for t2, paths in scan_track_paths(p, reader).items():
                    if t2 == tid:
                        copies.setdefault(tid, set()).update(paths)
            elif os.path.isfile(p) and _is_under(p, root):
                copies.setdefault(tid, set()).add(os.path.abspath(p))
            elif (
                os.path.isfile(p)
                and os.path.abspath(p) != dest.get(tid)
                and _is_under(p, base)
                and reader(p) == tid
            ):
                # Só dentro da biblioteca e só se a TAG confirmar o ID.
                copies.setdefault(tid, set()).add(os.path.abspath(p))
    elif os.path.isdir(root):
        for tid, paths in scan_track_paths(root, reader).items():
            if tid in dest:
                copies.setdefault(tid, set()).update(paths)

    # 2) apaga a cópia da playlist se a do álbum for igual ou melhor
    absorbed = []
    for tid, paths in copies.items():
        album_file = dest[tid]
        for old in sorted(paths):
            if old == album_file or not os.path.isfile(old):
                continue
            r_new, r_old = ranker(album_file), ranker(old)
            if r_new is None or r_old is None or r_new < r_old:
                stats["kept"].append(old)
                continue
            _move_or_drop_lrc(old, album_file)
            try:
                os.remove(old)
            except OSError as e:
                logger.debug("Não removi %s: %s", old, e)
                stats["kept"].append(old)
                continue
            _prune_empty_dirs(os.path.dirname(old), playlist_dir_for(old, root) or base)
            absorbed.append((tid, old, album_file))
    if absorbed and db_path:
        _db_set_paths(db_path, [(tid, novo) for tid, _old, novo in absorbed])

    if not absorbed:
        return stats

    # 3) links + .m3u de TODAS as playlists (a mesma faixa pode estar em várias)
    mapping = {old: new for _t, old, new in absorbed}
    owners = {old: playlist_dir_for(old, root) for _t, old, _n in absorbed}
    try:
        pl_dirs = [
            os.path.join(root, d)
            for d in sorted(os.listdir(root))
            if os.path.isdir(os.path.join(root, d))
        ]
    except OSError:
        pl_dirs = []
    for pl in pl_dirs:
        links = load_links(pl)
        changed = False
        for tid, old, new in absorbed:
            if tid in links or owners.get(old) == pl:
                links[tid] = os.path.relpath(new, pl)
                changed = True
        if changed:
            save_links(pl, links)
        _rewrite_m3u(pl, mapping)

    stats["absorbed"] = absorbed
    return stats


async def absorb_playlist_copies(
    library_root: Any,
    db_path: Any,
    dest_files: Any,
    reg: Any = None,
    dedupe: bool = True,
) -> Any:
    """Versão assíncrona (roda em thread): ver absorb_playlist_copies_sync."""
    if not dedupe:
        return await asyncio.to_thread(
            absorb_playlist_copies_sync,
            library_root,
            db_path,
            dest_files,
            reg,
            dedupe=False,
        )
    return await asyncio.to_thread(
        absorb_playlist_copies_sync, library_root, db_path, dest_files, reg
    )


def scan_dest_folder(dest_dir: Any, reader: Any = read_track_id) -> Any:
    """{id: caminho} do que está numa pasta de álbum (1º arquivo por id)."""
    return {tid: paths[0] for tid, paths in scan_track_paths(dest_dir, reader).items()}
