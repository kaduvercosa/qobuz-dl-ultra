# # ============================================================================
# # sync_playlist.py -- sincronização bidirecional entre playlist Qobuz e pasta local.
# # Compara IDs, baixa faixas ausentes, remove órfãs e atualiza o arquivo .m3u.
# # ============================================================================
import asyncio
import heapq
import logging
import os
import re

from mutagen.flac import FLAC
from mutagen.id3 import ID3
from send2trash import send2trash

from qobuz_dl import ui
from qobuz_dl.auxiliares.executores import perguntar_async
from qobuz_dl.downloads.completude import auditar_faixa_existente
from qobuz_dl.downloads.executors import rodar
from qobuz_dl.identidade import chave_texto as _chave_texto
from qobuz_dl.playlist_links import remove_links, valid_links
from qobuz_dl.ui.links import painel_com_links

logger = logging.getLogger(__name__)


# # Varre FLAC/MP3 e cria mapa Qobuz track ID → caminho local; separa arquivos sem tag.
def _scan_local_tracks(directory):
    """
    Varre um diretório local recursivamente para mapear os arquivos de áudio existentes
    usando seus IDs de faixa Qobuz embutidos nas tags.

    Args:
        directory (str): O caminho do diretório local a ser varrido.

    Returns:
        tuple: Uma tupla contendo:
            - dict: Um mapeamento de IDs de faixa Qobuz extraídos para seus caminhos locais.
            - list: Uma lista de caminhos de arquivos que não possuem uma tag de ID de faixa Qobuz válida.
    """
    local_tracks = {}
    untagged_files = []

    for root, _, files in os.walk(directory):
        for fname in files:
            if not fname.lower().endswith((".flac", ".mp3")):
                continue

            fpath = os.path.join(root, fname)
            track_id = None

            try:
                if fpath.lower().endswith(".flac"):
                    flac_audio = FLAC(fpath)
                    track_id_list = (
                        flac_audio.get("QDL_TRACK_ID")
                        or flac_audio.get("QOBUZTRACKID")
                        or [None]
                    )
                    track_id = track_id_list[0]
                else:
                    id3_audio = ID3(fpath)
                    track_txxx = (
                        id3_audio.get("TXXX:QDL_TRACK_ID")
                        or id3_audio.get("TXXX:qdl_track_id")
                        or id3_audio.get("TXXX:QOBUZTRACKID")
                    )
                    if track_txxx:
                        track_id = track_txxx.text[0]
            except Exception as e:
                logger.debug(f"Falha ao ler tags de {fpath}: {e}")

            if track_id:
                local_tracks[str(track_id)] = fpath
            else:
                untagged_files.append(fpath)

    return local_tracks, untagged_files


# # Reconhecimento de arquivos SEM tag de ID Qobuz (baixados por outra ferramenta
# # ou por versões antigas). Sem isso eles seriam baixados de novo. Só entram
# # como "já sincronizados": um arquivo sem tag NUNCA é excluído.
def _tags_flac(path):
    audio = FLAC(path)
    return {
        "isrc": (audio.get("ISRC") or [""])[0],
        "title": (audio.get("TITLE") or [""])[0],
        "artist": (audio.get("ARTIST") or [""])[0],
    }


def _tags_id3(path):
    audio = ID3(path)

    def _texto(frame):
        quadro = audio.get(frame)
        return str(quadro.text[0]) if quadro and quadro.text else ""

    return {
        "isrc": _texto("TSRC"),
        "title": _texto("TIT2"),
        "artist": _texto("TPE1"),
    }


def _ler_tags_basicas(path):
    """ISRC, título e artista de um FLAC/MP3 (vazios se não for possível ler)."""
    try:
        if path.lower().endswith(".flac"):
            return _tags_flac(path)
        return _tags_id3(path)
    except Exception as e:
        logger.debug(f"Falha ao ler tags de {path}: {e}")
        return {"isrc": "", "title": "", "artist": ""}


def _titulos_aceitos(item):
    """Chaves de título aceitas para a faixa remota (com e sem a versão)."""
    titulo = item.get("title") or ""
    chaves = {_chave_texto(titulo)}
    if item.get("version"):
        chaves.add(_chave_texto(f"{titulo} {item['version']}"))
    chaves.discard("")
    return chaves


def _artistas_aceitos(item):
    """Chaves de artista aceitas: intérprete da faixa e artista do álbum."""
    nomes = (
        (item.get("performer") or {}).get("name"),
        ((item.get("album") or {}).get("artist") or {}).get("name"),
    )
    return {chave for chave in map(_chave_texto, nomes) if chave}


def _chaves_artista_local(artista_local):
    """Chaves do artista da tag: o nome inteiro e cada parte ('A, B', 'A feat. B')."""
    chaves = {_chave_texto(artista_local)}
    partes = re.split(r"[,;/&]|\bfeat\.?|\bft\.?", str(artista_local or ""), flags=re.I)
    chaves.update(_chave_texto(parte) for parte in partes)
    chaves.discard("")
    return chaves


def _casar_sem_tag(arquivos, pendentes):
    """{id_remoto: caminho} dos arquivos sem tag que já são faixas pendentes.

    Indexado: cada arquivo sem tag é normalizado UMA vez e entra nos
    índices por ISRC e por título; cada faixa pendente consulta os índices
    (antes era pendentes × sem-tag renormalizando título/artista a cada
    par). A semântica é a mesma: ISRC primeiro (identifica a gravação),
    senão título E artista; arquivo já casado não casa de novo; empate
    resolve pela ordem dos caminhos.
    """
    por_isrc: dict[str, list[str]] = {}
    por_titulo: dict[str, list[str]] = {}
    artistas_de: dict[str, set] = {}
    for caminho in sorted(arquivos):
        info = _ler_tags_basicas(caminho)
        isrc = info["isrc"].strip().upper()
        if isrc:
            por_isrc.setdefault(isrc, []).append(caminho)
        titulo = _chave_texto(info["title"])
        if titulo:
            por_titulo.setdefault(titulo, []).append(caminho)
        artistas_de[caminho] = _chaves_artista_local(info["artist"])

    usados: set[str] = set()
    casados: dict[str, str] = {}
    for tid, item in pendentes.items():
        caminho = None
        isrc = str(item.get("isrc") or "").strip().upper()
        if isrc:
            for candidato in por_isrc.get(isrc, ()):
                if candidato not in usados:
                    caminho = candidato
                    break
        if caminho is None:
            titulos, artistas = _titulos_aceitos(item), _artistas_aceitos(item)
            # Candidatos pelos títulos aceitos (listas já ordenadas),
            # fundidos na ordem dos caminhos, sem repetir.
            listas = [por_titulo.get(titulo, ()) for titulo in titulos]
            vistos: set[str] = set()
            for candidato in heapq.merge(*listas):
                if candidato in usados or candidato in vistos:
                    continue
                vistos.add(candidato)
                if artistas_de[candidato] & artistas:
                    caminho = candidato
                    break
        if caminho:
            casados[tid] = caminho
            usados.add(caminho)
    return casados


async def _reconhecer_sem_tag(untagged, to_download_ids, remote_ids):
    """Reconhece, entre os arquivos sem tag, faixas que a playlist pede baixar."""
    if not untagged or not to_download_ids:
        return {}
    pendentes = {tid: remote_ids[tid] for tid in sorted(to_download_ids)}
    casados = await asyncio.to_thread(_casar_sem_tag, untagged, pendentes)
    if casados:
        ui.step(
            f"{len(casados)} arquivo(s) sem tag de ID reconhecido(s) "
            "por ISRC ou título+artista: não serão baixados de novo."
        )
    return casados


# # Consome o gerador paginado do cliente e junta todas as faixas da playlist.
async def _fetch_remote_tracks(client, playlist_id):
    """
    Recupera a lista completa de faixas e os metadados de uma playlist a partir da API Qobuz.

    Args:
        client (Client): A instância inicializada do cliente da API Qobuz.
        playlist_id (str): O identificador único da playlist alvo.

    Returns:
        tuple: Uma tupla contendo:
            - str: O nome resolvido da playlist.
            - list: Uma lista de dicionários contendo os metadados de cada faixa.
    """
    all_items = []
    playlist_name = "Unknown Playlist"
    # # get_plist_meta() é async generator; async for é obrigatório para paginação.
    async for chunk in client.get_plist_meta(playlist_id):
        if "name" in chunk and playlist_name == "Unknown Playlist":
            playlist_name = chunk.get("name")
        items = chunk.get("tracks", {}).get("items", [])
        all_items.extend(items)
    return playlist_name, all_items


# # Substitui caracteres inválidos para manter o nome da pasta portátil entre sistemas.
def _sanitize_dirname(name):
    """
    Remove caracteres ilegais para criar nomes de diretório seguros entre diferentes
    sistemas operacionais.

    Args:
        name (str): A string original do diretório.

    Returns:
        str: A string do diretório sanitizada.
    """
    invalid_chars = '<>:"/\\|?*'
    for char in invalid_chars:
        name = name.replace(char, "_")
    return name.strip()


# # Remove diretórios vazios após exclusões, preservando _Playlists.
def _clean_empty_dirs(base_directory, exclude_dirs=None):
    """
    Exclui recursivamente subdiretórios vazios deixados para trás após a sincronização
    das faixas.

    Args:
        base_directory (str): O diretório raiz a ser avaliado.
        exclude_dirs (set, optional): Um conjunto de nomes de diretório a proteger contra
            exclusão. O padrão é None.
    """
    exclude = set(exclude_dirs or [])
    exclude.add("_Playlists")

    for root, dirs, _files in os.walk(base_directory, topdown=False):
        for d in dirs:
            dir_path = os.path.join(root, d)
            try:
                if d in exclude:
                    continue
                if not os.listdir(dir_path):
                    os.rmdir(dir_path)
                    rel = os.path.relpath(dir_path, base_directory)
                    ui.skip(f"Diretório vazio removido: {rel}")
            except OSError:
                logger.debug("Não limpou o diretório %s", dir_path, exc_info=True)


def _ids_incompletos(qobuz_dl, caminhos, remote_id_set):
    """IDs remotos presentes (locais ou vinculados) ainda por completar.

    Existência/vínculo não prova completude: faixa parcial da biblioteca
    volta à lista de tentativas do sync, que a completa no lugar pelo
    fluxo normal sem duplicar áudio. Arquivo ausente não entra aqui
    (vínculo inválido já é filtrado; local ausente é tratado pelo scan).
    """
    incompletos = set()
    for tid in remote_id_set:
        caminho = caminhos.get(tid)
        if not caminho or not os.path.isfile(caminho):
            continue
        faltando = auditar_faixa_existente(
            caminho,
            tid,
            embed_art=bool(getattr(qobuz_dl, "embed_art", True)),
            fetch_lyrics=bool(
                getattr(qobuz_dl, "fetch_lyrics", False)
                and not getattr(
                    getattr(qobuz_dl, "settings", None),
                    "lyrics_destino_nenhum",
                    False,
                )
            ),
            settings=getattr(qobuz_dl, "settings", None),
        )
        if faltando:
            incompletos.add(tid)
    return incompletos


# # Fluxo principal: valida URL → busca remoto → compara local → confirma → sincroniza.
async def sync_playlist(qobuz_dl, url, folder, auto_confirm=False):
    """
    O motor principal de Sincronização Bidirecional de Playlist.

    Espelha uma playlist do Qobuz localmente, identificando faixas ausentes (a serem
    baixadas) e faixas órfãs (a serem excluídas fisicamente, junto com os arquivos .lrc
    associados). Mantém uma arquitetura de "Pasta Plana" e atualiza automaticamente o
    arquivo de playlist .m3u.

    Args:
        qobuz_dl (QobuzDL): A instância principal da aplicação.
        url (str): A URL válida da playlist Qobuz.
        folder (str): O diretório alvo base no sistema local.
        auto_confirm (bool, optional): Se True, ignora o prompt de confirmação interativo.
            O padrão é False.
    """
    from qobuz_dl.utils import get_url_info, make_m3u

    try:
        url_type, playlist_id = get_url_info(url)
    except (AttributeError, IndexError):
        ui.error(f"URL inválida: {url}")
        return False

    if url_type != "playlist":
        ui.error(
            f"A URL não é uma playlist (tipo detectado: '{url_type}'). "
            "Use uma URL de playlist como https://play.qobuz.com/playlist/12345"
        )
        return False

    ap = ui.apresentacao()
    ui.step("[1/4] Buscando playlist no Qobuz...")
    playlist_name, remote_items = await _fetch_remote_tracks(
        qobuz_dl.client, playlist_id
    )
    # # IDs remotos tornam a diferença entre playlist e pasta local O(n).
    remote_ids = {str(item["id"]): item for item in remote_items}

    if not remote_ids:
        ui.warn("A playlist do Qobuz está vazia. Nada para sincronizar.")
        return False

    safe_playlist_name = _sanitize_dirname(playlist_name)
    base_name = os.path.basename(os.path.normpath(folder))

    if base_name == safe_playlist_name:
        target_folder = folder
    else:
        target_folder = os.path.join(folder, safe_playlist_name)

    # A URL entra como link clicável (OSC 8) do mesmo retângulo, não
    # como par comum: par comum quebrava a URL no meio sem clicar.
    ap.emitir(
        painel_com_links(
            ap,
            "SINCRONIZAÇÃO DE PLAYLIST",
            pares=[
                ui.Par("Playlist", playlist_name),
                ui.Par("Faixas", len(remote_ids)),
                ui.Par("Pasta", target_folder),
            ],
            links=[("URL", url)],
            links_antes=True,
        )
    )

    await rodar("escrita", os.makedirs, target_folder, exist_ok=True)
    ui.emit("")
    ui.step("[2/4] Escaneando pasta local...")
    local_tracks, untagged = await rodar("scan", _scan_local_tracks, target_folder)
    ap.emitir(
        ap.texto(
            f"Encontradas {len(local_tracks)} faixas com tag de ID localmente.",
            recuo=3,
        )
    )
    if untagged:
        ui.warn(
            f"{len(untagged)} arquivos não possuem tag QOBUZTRACKID: "
            "serão reconhecidos por ISRC ou título+artista e nunca excluídos."
        )

    # Faixas que pertencem à playlist mas moram na pasta de um álbum (ver
    # playlist_links.py) contam como já sincronizadas. Se saírem da playlist
    # só o LINK é removido: o arquivo é do álbum e nunca é apagado aqui.
    links_validos = valid_links(target_folder)
    linked_ids = set(links_validos) - set(local_tracks)
    local_id_set = set(local_tracks.keys()) | linked_ids
    remote_id_set = set(remote_ids.keys())
    orphan_links = linked_ids - remote_id_set

    # Presente/vinculada incompleta não conta como sincronizada: volta
    # às tentativas para completar letras/tags/capa no lugar.
    caminhos_presentes = {**links_validos, **local_tracks}
    incompletos = await rodar(
        "scan", _ids_incompletos, qobuz_dl, caminhos_presentes, remote_id_set
    )

    # # Faixas remotas ausentes/incompletas precisam ser baixadas/completadas;
    # IDs locais ausentes do remoto são órfãos.
    ausentes = remote_id_set - local_id_set
    reconhecidos = await _reconhecer_sem_tag(untagged, ausentes, remote_ids)
    to_download_ids = (ausentes - set(reconhecidos)) | incompletos
    to_delete_ids = set(local_tracks.keys()) - remote_id_set
    already_synced = ((local_id_set & remote_id_set) - incompletos) | set(reconhecidos)

    ui.emit("")
    ap.emitir(
        ap.titulo_secao("[3/4] Resumo da sincronização"),
        ap.pares(
            [
                ui.LinhaResumo(
                    "A baixar", f"{len(to_download_ids)} faixas", tom="verde"
                ),
                ui.LinhaResumo(
                    "A excluir",
                    f"{len(to_delete_ids)} arquivos",
                    "vão para a lixeira",
                    tom="vermelho" if to_delete_ids else "cinza",
                ),
                ui.LinhaResumo("Já sincronizadas", f"{len(already_synced)} faixas"),
            ]
        ),
    )

    if not to_download_ids and not to_delete_ids:
        remove_links(target_folder, orphan_links)
        ui.emit("")
        ap.emitir(ap.conclusao("A pasta já está sincronizada com a playlist!"))

        if not getattr(qobuz_dl, "no_m3u_for_playlists", False):
            make_m3u(target_folder, remote_items)
            ui.ok(
                "Arquivo .m3u da playlist atualizado com a ordem mais "
                "recente das faixas."
            )
        return True

    if to_delete_ids:
        ui.emit("")
        ap.emitir(
            ap.titulo_secao("Arquivos a excluir"),
            ap.lista(
                [os.path.basename(local_tracks[tid]) for tid in sorted(to_delete_ids)],
                tom="vermelho",
            ),
        )

    if to_download_ids:
        nomes = []
        for tid in sorted(to_download_ids):
            item = remote_ids[tid]
            album_artist = item.get("album", {}).get("artist", {}).get("name")
            performer_name = item.get("performer", {}).get("name", "Unknown")
            artist = (
                performer_name
                if album_artist in [None, "Various Artists"]
                else album_artist
            )
            title = item.get("title", "Unknown")
            nomes.append(f"{artist} - {title}")
        ui.emit("")
        ap.emitir(
            ap.titulo_secao("Faixas a baixar"),
            ap.lista(nomes, tom="verde"),
        )

    # # Exclusões são destrutivas; sem auto_confirm, exige confirmação explícita do usuário.
    if not auto_confirm:
        try:
            answer = (
                (await perguntar_async("\nProsseguir com a sincronização? [s/N]: "))
                .strip()
                .lower()
            )
            if answer not in ("s", "sim", "y", "yes"):
                ui.warn("Sincronização cancelada pelo usuário.")
                return False
        except (KeyboardInterrupt, EOFError):
            ui.emit("")
            ui.warn("Sincronização cancelada pelo usuário.")
            return False

    ui.emit("")
    ui.step("[4/4] Executando sincronização...")

    # # Temporariamente força pasta plana para que faixas de playlist não sejam organizadas como álbuns.
    original_folder_format = qobuz_dl.folder_format
    original_multi_disc = qobuz_dl.settings.multiple_disc_one_dir
    qobuz_dl.folder_format = "."
    qobuz_dl.settings.multiple_disc_one_dir = True

    # # Preserva a ordem remota para numerar faixas no download e no .m3u.
    position_map = {}
    for idx, item in enumerate(remote_items, start=1):
        position_map[str(item["id"])] = idx

    downloaded_count = 0
    all_downloads_ok = True
    try:
        for tid in to_download_ids:
            playlist_idx = position_map.get(tid, 0)
            try:
                success = await qobuz_dl.download_from_id(
                    tid,
                    album=False,
                    alt_path=target_folder,
                    is_playlist=True,
                    playlist_index=playlist_idx,
                    playlist_total=len(remote_items),
                    existente_para_completar=(
                        caminhos_presentes.get(tid, "") if tid in incompletos else ""
                    ),
                )
                if success:
                    downloaded_count += 1
                else:
                    all_downloads_ok = False
                    ui.error(f"Falha ao baixar faixa {tid}")
            except Exception as e:
                all_downloads_ok = False
                ui.error(f"Falha ao baixar faixa {tid}: {e}")
    finally:
        qobuz_dl.folder_format = original_folder_format
        qobuz_dl.settings.multiple_disc_one_dir = original_multi_disc

    deleted_count = 0
    deletions_ok = True
    if not all_downloads_ok:
        ui.warn(
            "Exclusões canceladas porque nem todas as faixas novas "
            "foram baixadas com sucesso."
        )
    else:
        # Só remove órfãos depois que as novas faixas estão seguras. A lixeira
        # mantém a operação recuperável caso a seleção tenha sido incorreta.
        async def _remove_orphan(path):
            """Remove orphaned file from playlist sync."""
            try:
                await rodar("escrita", send2trash, path)
                ui.skip(f"Enviado à lixeira: {os.path.basename(path)}")
                return True
            except OSError as trash_error:
                ui.warn(
                    f"Lixeira indisponível para {os.path.basename(path)} "
                    f"({trash_error}); removendo diretamente."
                )
                try:
                    await rodar("escrita", os.remove, path)
                    ui.skip(f"Removido diretamente: {os.path.basename(path)}")
                    return True
                except OSError as remove_error:
                    ui.error(f"Falha ao remover {path}: {remove_error}")
                    return False

        for tid in to_delete_ids:
            fpath = local_tracks[tid]
            audio_removed = await _remove_orphan(fpath)
            if audio_removed:
                deleted_count += 1
            else:
                deletions_ok = False

            for extensao in (".lrc", ".ttml"):
                sidecar_path = os.path.splitext(fpath)[0] + extensao
                if await rodar(
                    "scan", os.path.isfile, sidecar_path
                ) and not await _remove_orphan(sidecar_path):
                    deletions_ok = False

        await rodar("escrita", remove_links, target_folder, orphan_links)

        await rodar(
            "escrita", _clean_empty_dirs, target_folder, exclude_dirs={"_Playlists"}
        )

    if not getattr(qobuz_dl, "no_m3u_for_playlists", False):
        await rodar("escrita", make_m3u, target_folder, remote_items)

    ui.emit("")
    ap.emitir(
        ap.resumo(
            "Resumo",
            [
                ui.LinhaResumo("Baixadas", f"{downloaded_count} faixas", tom="verde"),
                ui.LinhaResumo(
                    "Excluídas",
                    f"{deleted_count} arquivos",
                    tom="vermelho" if deleted_count else "cinza",
                ),
                ui.LinhaResumo("Total agora", f"{len(remote_ids)} faixas"),
                ui.LinhaResumo(
                    "Erros",
                    0 if (all_downloads_ok and deletions_ok) else 1,
                    tom="vermelho"
                    if not (all_downloads_ok and deletions_ok)
                    else "cinza",
                ),
            ],
            conclusao="Sincronização concluída.",
        )
    )
    return all_downloads_ok and deletions_ok
