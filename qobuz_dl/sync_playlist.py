# # ============================================================================
# # sync_playlist.py -- sincronização bidirecional entre playlist Qobuz e pasta local.
# # Compara IDs, baixa faixas ausentes, remove órfãs e atualiza o arquivo .m3u.
# # ============================================================================
import asyncio
import logging
import os
import re

from mutagen.flac import FLAC
from mutagen.id3 import ID3
from send2trash import send2trash

from qobuz_dl.color import GREEN, OFF, RED
from qobuz_dl.color import INFO as CYAN
from qobuz_dl.color import WARNING as YELLOW
from qobuz_dl.identidade import chave_texto as _chave_texto
from qobuz_dl.playlist_links import remove_link, valid_links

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


def _artista_confere(artista_local, aceitos):
    """O artista da tag é um dos aceitos? Entende 'A, B', 'A & B' e 'A feat. B'."""
    if _chave_texto(artista_local) in aceitos:
        return True
    partes = re.split(r"[,;/&]|\bfeat\.?|\bft\.?", str(artista_local or ""), flags=re.I)
    return any(_chave_texto(parte) in aceitos for parte in partes)


def _arquivo_da_faixa(item, infos, usados):
    """Caminho do arquivo sem tag que é esta faixa, ou None.

    1) ISRC igual (identifica a gravação). 2) Título E artista iguais depois de
    normalizar: título sozinho não basta ("Intro" existe em todo álbum).
    """
    isrc = str(item.get("isrc") or "").strip().upper()
    if isrc:
        for caminho, info in infos.items():
            if caminho not in usados and info["isrc"].strip().upper() == isrc:
                return caminho
    titulos, artistas = _titulos_aceitos(item), _artistas_aceitos(item)
    for caminho, info in infos.items():
        if caminho in usados:
            continue
        if _chave_texto(info["title"]) in titulos and _artista_confere(
            info["artist"], artistas
        ):
            return caminho
    return None


def _casar_sem_tag(arquivos, pendentes):
    """{id_remoto: caminho} dos arquivos sem tag que já são faixas pendentes."""
    infos = {caminho: _ler_tags_basicas(caminho) for caminho in sorted(arquivos)}
    usados: set[str] = set()
    casados: dict[str, str] = {}
    for tid, item in pendentes.items():
        caminho = _arquivo_da_faixa(item, infos, usados)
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
        logger.info(
            f"{CYAN}      {len(casados)} arquivo(s) sem tag de ID reconhecido(s) "
            f"por ISRC ou título+artista: não serão baixados de novo.{OFF}"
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
                    logger.info(f"  {RED}[-] Diretório vazio removido: {rel}{OFF}")
            except OSError:
                logger.debug("Não limpou o diretório %s", dir_path, exc_info=True)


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
        logger.error(f"{RED}URL inválida: {url}{OFF}")
        return False

    if url_type != "playlist":
        logger.error(
            f"{RED}A URL não é uma playlist (tipo detectado: '{url_type}'). "
            f"Use uma URL de playlist como https://play.qobuz.com/playlist/12345{OFF}"
        )
        return False

    logger.info(f"\n{YELLOW}━━━ SINCRONIZAÇÃO DE PLAYLIST ━━━{OFF}")
    logger.info(f"{YELLOW}URL : {url}{OFF}")

    logger.info(f"{CYAN}[1/4] Buscando playlist no Qobuz...{OFF}")
    playlist_name, remote_items = await _fetch_remote_tracks(
        qobuz_dl.client, playlist_id
    )
    # # IDs remotos tornam a diferença entre playlist e pasta local O(n).
    remote_ids = {str(item["id"]): item for item in remote_items}
    logger.info(
        f"{CYAN}      Encontradas {len(remote_ids)} faixas na playlist do Qobuz.{OFF}"
    )

    if not remote_ids:
        logger.info(
            f"{YELLOW}A playlist do Qobuz está vazia. Nada para sincronizar.{OFF}"
        )
        return False

    safe_playlist_name = _sanitize_dirname(playlist_name)
    base_name = os.path.basename(os.path.normpath(folder))

    if base_name == safe_playlist_name:
        target_folder = folder
    else:
        target_folder = os.path.join(folder, safe_playlist_name)

    logger.info(f"{YELLOW}DIR : {target_folder}{OFF}\n")

    os.makedirs(target_folder, exist_ok=True)
    logger.info(f"{CYAN}[2/4] Escaneando pasta local...{OFF}")
    local_tracks, untagged = await asyncio.to_thread(_scan_local_tracks, target_folder)
    logger.info(
        f"{CYAN}      Encontradas {len(local_tracks)} faixas taggeadas localmente.{OFF}"
    )
    if untagged:
        logger.info(
            f"{YELLOW}      {len(untagged)} arquivos não possuem tag QOBUZTRACKID: "
            f"serão reconhecidos por ISRC ou título+artista e nunca excluídos.{OFF}"
        )

    # Faixas que pertencem à playlist mas moram na pasta de um álbum (ver
    # playlist_links.py) contam como já sincronizadas. Se saírem da playlist
    # só o LINK é removido: o arquivo é do álbum e nunca é apagado aqui.
    linked_ids = set(valid_links(target_folder)) - set(local_tracks)
    local_id_set = set(local_tracks.keys()) | linked_ids
    remote_id_set = set(remote_ids.keys())
    orphan_links = linked_ids - remote_id_set

    # # Faixas remotas ausentes precisam ser baixadas; IDs locais ausentes do remoto são órfãos.
    to_download_ids = remote_id_set - local_id_set
    reconhecidos = await _reconhecer_sem_tag(untagged, to_download_ids, remote_ids)
    to_download_ids -= set(reconhecidos)
    to_delete_ids = set(local_tracks.keys()) - remote_id_set
    already_synced = (local_id_set & remote_id_set) | set(reconhecidos)

    logger.info(f"\n{CYAN}[3/4] Resumo da sincronização:{OFF}")
    logger.info(f"  {GREEN}↓ A baixar   : {len(to_download_ids)} faixas{OFF}")
    logger.info(f"  {RED}✕ A excluir  : {len(to_delete_ids)} arquivos{OFF}")
    logger.info(f"    Já sincronizadas: {len(already_synced)} faixas")

    if not to_download_ids and not to_delete_ids:
        for _tid in orphan_links:
            remove_link(target_folder, _tid)
        logger.info(f"\n{GREEN}✓ A pasta já está sincronizada com a playlist!{OFF}")

        if not getattr(qobuz_dl, "no_m3u_for_playlists", False):
            make_m3u(target_folder, remote_items)
            logger.info(
                f"{CYAN}✓ Arquivo .m3u da playlist atualizado com a ordem mais recente das faixas.{OFF}"
            )
        return True

    if to_delete_ids:
        logger.info(f"\n{RED}Arquivos a EXCLUIR:{OFF}")
        for tid in sorted(to_delete_ids):
            logger.info(f"  {RED}✕ {os.path.basename(local_tracks[tid])}{OFF}")

    if to_download_ids:
        logger.info(f"\n{GREEN}Faixas a BAIXAR:{OFF}")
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
            logger.info(f"  {GREEN}↓ {artist} -- {title}{OFF}")

    # # Exclusões são destrutivas; sem auto_confirm, exige confirmação explícita do usuário.
    if not auto_confirm:
        try:
            answer = (
                input(f"\n{YELLOW}Prosseguir com a sincronização? [y/N]: {OFF}")
                .strip()
                .lower()
            )
            if answer != "y":
                logger.info(f"{YELLOW}Sincronização cancelada pelo usuário.{OFF}")
                return False
        except (KeyboardInterrupt, EOFError):
            logger.info(f"\n{YELLOW}Sincronização cancelada.{OFF}")
            return False

    logger.info(f"\n{CYAN}[4/4] Executando sincronização...{OFF}")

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
                )
                if success:
                    downloaded_count += 1
                else:
                    all_downloads_ok = False
                    logger.error(f"  {RED}[!] Falha ao baixar faixa {tid}{OFF}")
            except Exception as e:
                all_downloads_ok = False
                logger.error(f"  {RED}[!] Falha ao baixar faixa {tid}: {e}{OFF}")
    finally:
        qobuz_dl.folder_format = original_folder_format
        qobuz_dl.settings.multiple_disc_one_dir = original_multi_disc

    deleted_count = 0
    deletions_ok = True
    if not all_downloads_ok:
        logger.warning(
            f"{YELLOW}[!] Exclusões canceladas porque nem todas as faixas novas "
            f"foram baixadas com sucesso.{OFF}"
        )
    else:
        # Só remove órfãos depois que as novas faixas estão seguras. A lixeira
        # mantém a operação recuperável caso a seleção tenha sido incorreta.
        def _remove_orphan(path):
            """Remove orphaned file from playlist sync."""
            try:
                send2trash(path)
                logger.info(
                    f"  {RED}[-] Enviado à lixeira: {os.path.basename(path)}{OFF}"
                )
                return True
            except OSError as trash_error:
                logger.warning(
                    f"  {YELLOW}[!] Lixeira indisponível para "
                    f"{os.path.basename(path)} ({trash_error}); removendo diretamente.{OFF}"
                )
                try:
                    os.remove(path)
                    logger.info(
                        f"  {RED}[-] Removido diretamente: {os.path.basename(path)}{OFF}"
                    )
                    return True
                except OSError as remove_error:
                    logger.error(
                        f"  {RED}[!] Falha ao remover {path}: {remove_error}{OFF}"
                    )
                    return False

        for tid in to_delete_ids:
            fpath = local_tracks[tid]
            audio_removed = _remove_orphan(fpath)
            if audio_removed:
                deleted_count += 1
            else:
                deletions_ok = False

            lrc_path = os.path.splitext(fpath)[0] + ".lrc"
            if os.path.isfile(lrc_path) and not _remove_orphan(lrc_path):
                deletions_ok = False

        for _tid in orphan_links:
            remove_link(target_folder, _tid)

        await asyncio.to_thread(
            _clean_empty_dirs, target_folder, exclude_dirs={"_Playlists"}
        )

    if not getattr(qobuz_dl, "no_m3u_for_playlists", False):
        make_m3u(target_folder, remote_items)

    logger.info(f"\n{GREEN}━━━ SINCRONIZAÇÃO CONCLUÍDA ━━━{OFF}")
    logger.info(f"  {GREEN}↓ Baixadas  : {downloaded_count} faixas{OFF}")
    logger.info(f"  {RED}✕ Excluídas : {deleted_count} arquivos{OFF}")
    logger.info(f"  {GREEN}✓ Total agora: {len(remote_ids)} faixas{OFF}\n")
    return all_downloads_ok and deletions_ok
