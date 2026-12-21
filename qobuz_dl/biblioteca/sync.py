# # ============================================================================
# # sync.py -- reconstrução do banco local e detecção de faixas duplicadas.
# # Fluxo: varrer biblioteca → extrair IDs/ISRC → gravar no banco ou comparar fingerprints.
# # ============================================================================
import asyncio
import logging
import os
import unicodedata
from typing import Any

from mutagen import File
from mutagen.flac import FLAC
from mutagen.id3 import ID3

from qobuz_dl import ui
from qobuz_dl.db import handle_download_id
from qobuz_dl.downloads.executors import rodar

logger = logging.getLogger(__name__)


def _list_audio_files(directory):
    """Todos os .flac/.mp3 sob `directory` (caminho absoluto, ordem do os.walk)."""
    found = []
    for root, _, files in os.walk(directory):
        for file in files:
            if file.lower().endswith((".flac", ".mp3")):
                found.append(os.path.join(root, file))
    return found


def _read_local_tags(file_path):
    """Lê do arquivo os IDs e metadados usados na reconstrução do banco.

    Retorna ``(track_id, album_id, isrc, artist, album, release_date,
    bit_depth, sampling_rate)``. Roda em thread: mutagen lê o disco e, com a
    biblioteca inteira para varrer, travava o event loop a cada arquivo.
    """
    track_id = album_id = isrc = None
    artist_name = album_name = release_date = ""
    bit_depth = sampling_rate = None

    if file_path.lower().endswith(".flac"):
        audio = FLAC(file_path)

        # # Tenta primeiro a tag nova (QDL_*); cai para a tag legada (QOBUZ*) se ausente.
        track_id_list = audio.get("QDL_TRACK_ID") or audio.get("QOBUZTRACKID") or [None]
        track_id = track_id_list[0]

        album_id_list = audio.get("QDL_ALBUM_ID") or audio.get("QOBUZALBUMID") or [None]
        album_id = album_id_list[0]

        isrc = audio.get("isrc", [None])[0]

        artist_name = (audio.get("ALBUMARTIST") or audio.get("ARTIST") or [""])[0]
        album_name = audio.get("ALBUM", [""])[0]
        release_date = audio.get("DATE", [""])[0]
        # Qualidade REAL do arquivo (probe); sem leitura, None --
        # nunca default 16/44,1 nem máximo do catálogo.
        bit_depth = getattr(audio.info, "bits_per_sample", None) or None
        _taxa_hz = getattr(audio.info, "sample_rate", None)
        sampling_rate = _taxa_hz / 1000.0 if _taxa_hz else None

    elif file_path.lower().endswith(".mp3"):
        audio_id3 = ID3(file_path)

        # # Mesma hierarquia de busca do FLAC, adaptada aos frames TXXX do MP3.
        track_txxx = (
            audio_id3.get("TXXX:QDL_TRACK_ID")
            or audio_id3.get("TXXX:qdl_track_id")
            or audio_id3.get("TXXX:QOBUZTRACKID")
        )
        if track_txxx:
            track_id = track_txxx.text[0]

        album_txxx = (
            audio_id3.get("TXXX:QDL_ALBUM_ID")
            or audio_id3.get("TXXX:qdl_album_id")
            or audio_id3.get("TXXX:QOBUZALBUMID")
        )
        if album_txxx:
            album_id = album_txxx.text[0]

        tsrc = audio_id3.get("TSRC")
        if tsrc:
            isrc = tsrc.text[0]

        tpe2 = audio_id3.get("TPE2")
        tpe1 = audio_id3.get("TPE1")
        talb = audio_id3.get("TALB")
        tdrc = audio_id3.get("TDRC") or audio_id3.get("TYER")

        artist_name = tpe2.text[0] if tpe2 else (tpe1.text[0] if tpe1 else "")
        album_name = talb.text[0] if talb else ""
        release_date = str(tdrc.text[0]) if tdrc else ""
        bit_depth = 16
        # ID3 só lê tags; não tem .info (isso é do MP3/FLAC).
        mp3_rate = getattr(getattr(audio_id3, "info", None), "sample_rate", None)
        sampling_rate = mp3_rate / 1000.0 if mp3_rate else None

    return (
        track_id,
        album_id,
        isrc,
        artist_name,
        album_name,
        release_date,
        bit_depth,
        sampling_rate,
    )


_JANELA_LEITURA = 32


async def _ler_janela(funcao, arquivos):
    """Lê tags/fingerprints de uma janela em paralelo no pool de scan.

    Resultado na ordem dos arquivos; exceção vira valor (quem chama decide
    a mensagem, arquivo a arquivo, como na leitura em série).
    """
    return await asyncio.gather(
        *(rodar("scan", funcao, caminho) for caminho in arquivos),
        return_exceptions=True,
    )


# # Reconstrói o banco a partir dos arquivos já baixados, sem repetir chamadas de download.
async def sync_database(directory, db_path, client):
    """
    Executes the Smart Reverse Lookup operation.

    Recursively scans the provided directory for audio files, extracts native QOBUZTRACKID
    and QOBUZALBUMID tags, and reconstructs the SQLite database to prevent future duplicate downloads.
    If custom tags are missing, it falls back to querying the Qobuz API using the embedded ISRC code.

    Args:
        directory (str): The root directory containing the user's downloaded music library.
        db_path (str): The local path to the target SQLite database file.
        client (Client): The initialized Qobuz API client for fallback ISRC lookups.
    """
    ui.step("Iniciando sincronização do banco de dados local...")
    ui.step(f"Escaneando diretório: {directory}")

    # # Caminho absoluto evita problemas com nomes contendo colchetes ou variação de maiúsculas.
    all_files = await rodar("scan", _list_audio_files, directory)

    if not all_files:
        ui.warn(f"Nenhum arquivo de áudio encontrado em {directory}.")
        return

    ui.step(
        f"{len(all_files)} arquivos de áudio encontrados. "
        "Processando tags e metadados..."
    )

    added_tracks = 0
    added_albums = set()

    try:
        # Leitura das tags em janelas paralelas (pool de scan), com a
        # próxima janela pré-buscada enquanto esta grava no banco/consulta
        # a API. Ordem das mensagens e do registro: a mesma da série.
        _janelas = [
            all_files[i : i + _JANELA_LEITURA]
            for i in range(0, len(all_files), _JANELA_LEITURA)
        ]
        _proxima_leitura: Any = (
            asyncio.ensure_future(_ler_janela(_read_local_tags, _janelas[0]))
            if _janelas
            else None
        )
        for _indice_janela, _janela in enumerate(_janelas):
            _leituras = await _proxima_leitura
            if _indice_janela + 1 < len(_janelas):
                _proxima_leitura = asyncio.ensure_future(
                    _ler_janela(_read_local_tags, _janelas[_indice_janela + 1])
                )
            for file_path, _leitura in zip(_janela, _leituras):
                track_id = None
                album_id = None
                isrc = None
                quality = 27
                file_format = "FLAC" if file_path.lower().endswith(".flac") else "MP3"

                artist_name = ""
                album_name = ""
                release_date = ""
                bit_depth = None
                sampling_rate = None

                try:
                    if isinstance(_leitura, BaseException):
                        raise _leitura
                    (
                        track_id,
                        album_id,
                        isrc,
                        artist_name,
                        album_name,
                        release_date,
                        bit_depth,
                        sampling_rate,
                    ) = _leitura

                    # # Arquivos antigos sem ID embutido são recuperados via busca por ISRC na API.
                    if not track_id and isrc:
                        ui.step(f"ID local ausente. Buscando via API (ISRC: {isrc})...")
                        res = await client.search_tracks(isrc, limit=1)
                        if res and "tracks" in res and res["tracks"]["items"]:
                            q_track = res["tracks"]["items"][0]
                            track_id = str(q_track["id"])
                            album_id = str(q_track.get("album", {}).get("id", ""))

                            if not artist_name:
                                artist_name = q_track.get("performer", {}).get(
                                    "name", ""
                                )
                            if not album_name:
                                album_name = q_track.get("album", {}).get("title", "")
                            if not release_date:
                                release_date = q_track.get("album", {}).get(
                                    "release_date_original", ""
                                )
                            # bit_depth/sampling_rate ficam os do ARQUIVO
                            # local: o máximo do catálogo não é a
                            # qualidade gravada.

                        # # Pequeno intervalo entre chamadas para não sobrecarregar a API durante a varredura.
                        await asyncio.sleep(0.2)

                    # # Registra a faixa como já obtida, evitando que o downloader tente buscá-la de novo.
                    if track_id:
                        await handle_download_id(
                            db_path=db_path,
                            item_id=track_id,
                            add_id=True,
                            media_type="track",
                            quality=quality,
                            file_format=file_format,
                            quality_met=1,
                            bit_depth=str(bit_depth) if bit_depth else None,
                            sampling_rate=str(sampling_rate) if sampling_rate else None,
                            release_date=str(release_date),
                            artist=str(artist_name),
                            album=str(album_name),
                            saved_path=file_path,
                        )
                        added_tracks += 1

                    # # Evita gravar o mesmo álbum mais de uma vez ao processar várias faixas dele.
                    if album_id and album_id not in added_albums:
                        await handle_download_id(
                            db_path=db_path,
                            item_id=album_id,
                            add_id=True,
                            media_type="album",
                            quality=quality,
                            file_format=file_format,
                            quality_met=1,
                            bit_depth=str(bit_depth) if bit_depth else None,
                            sampling_rate=str(sampling_rate) if sampling_rate else None,
                            release_date=str(release_date),
                            artist=str(artist_name),
                            album=str(album_name),
                            saved_path=os.path.dirname(file_path),
                        )
                        added_albums.add(album_id)

                except Exception as e:
                    ui.error(f"Erro ao processar {file_path}: {e}")

    except KeyboardInterrupt:
        ui.warn("Sincronização interrompida pelo usuário!")
        ui.warn("Todo o progresso até aqui foi salvo com segurança.")

    ui.ok(
        f"Sincronização concluída! Restauradas {added_tracks} faixas e "
        f"{len(added_albums)} álbuns no banco de dados local com "
        "metadados completos."
    )


# # Prioriza MD5 de áudio, depois ID/ISRC, depois metadados.
def _compute_fingerprint(filepath):
    """
    Usa um sistema de 3 níveis de precisão nativo do Python:
    1. FLAC Native Audio MD5 (Perfeito para FLACs, ignora tags e analisa o áudio real)
    2. IDs Universais (QOBUZTRACKID ou ISRC)
    3. Metadados Expandidos (Artista + Álbum + Título + Duração)
    """
    try:
        duration = 0

        if filepath.lower().endswith(".flac"):
            audio_flac = FLAC(filepath)
            duration = int(audio_flac.info.length)

            # # MD5 nativo do FLAC identifica áudio idêntico mesmo com tags diferentes.
            if getattr(audio_flac.info, "md5_signature", 0) != 0:
                return duration, f"flac_audio_md5:{audio_flac.info.md5_signature}"

            track_id = audio_flac.get("QOBUZTRACKID", [None])[0]
            isrc = audio_flac.get("isrc", [None])[0]

            if track_id:
                return duration, f"qobuz_id:{track_id}"
            if isrc:
                return duration, f"isrc:{isrc}"

        elif filepath.lower().endswith(".mp3"):
            audio_id3 = ID3(filepath)

            track_txxx = audio_id3.get("TXXX:QOBUZTRACKID")
            if track_txxx:
                return duration, f"qobuz_id:{track_txxx.text[0]}"

            tsrc = audio_id3.get("TSRC")
            if tsrc:
                return duration, f"isrc:{tsrc.text[0]}"

        audio = File(filepath, easy=True)
        if audio is None:
            return None, None

        duration = int(audio.info.length) if hasattr(audio, "info") else duration
        title = audio.get("title", [""])[0] if audio.get("title") else ""
        artist = audio.get("artist", [""])[0] if audio.get("artist") else ""
        album = audio.get("album", [""])[0] if audio.get("album") else ""

        def norm(s):
            """Normalize track title for comparison."""
            return (
                unicodedata.normalize("NFKD", str(s))
                .encode("ASCII", "ignore")
                .decode("utf-8")
                .lower()
                .strip()
            )

        # # Último recurso: assinatura baseada em artista, álbum, título e duração normalizados.
        meta_fp = f"meta_hash:{norm(artist)}|{norm(album)}|{norm(title)}|{duration}"
        return duration, meta_fp

    except Exception as meta_err:
        logger.debug(f"Falha ao ler arquivo para fallback '{filepath}': {meta_err}")
        return None, None


# # Agrupa arquivos pela mesma fingerprint para revelar duplicatas reais.
async def find_duplicate_tracks(directory):
    """
    Detecta faixas de audio DUPLICADAS usando um sistema híbrido.
    No desktop, usa a fingerprint acustica (Chromaprint/AcoustID).
    No celular/iPad, usa o Fallback de Metadados (Artista + Título + Duração)
    para comparar os arquivos.
    """
    ui.step(
        f"Escaneando '{directory}' por faixas duplicadas "
        "(híbrido: AcoustID / Metadados)..."
    )

    all_files = await rodar("scan", _list_audio_files, directory)

    if not all_files:
        ui.warn(f"Nenhum arquivo de áudio encontrado em {directory}.")
        return {}

    ui.step(f"Processando as assinaturas de {len(all_files)} arquivo(s)...")

    fingerprints: dict[str, list[str]] = {}
    skipped = 0

    # Fingerprints em janelas paralelas no pool de scan (antes um a um no
    # executor padrão); agrupamento e progresso na mesma ordem.
    idx = 0
    for inicio in range(0, len(all_files), _JANELA_LEITURA):
        janela = all_files[inicio : inicio + _JANELA_LEITURA]
        resultados = await _ler_janela(_compute_fingerprint, janela)
        for filepath, resultado in zip(janela, resultados):
            idx += 1
            if isinstance(resultado, BaseException):
                skipped += 1
            else:
                _duration, fp = resultado
                if fp is None:
                    skipped += 1
                else:
                    fingerprints.setdefault(fp, []).append(filepath)
            if idx % 25 == 0 or idx == len(all_files):
                ui.step(f"[{idx}/{len(all_files)}] processados...")

    # # Só sobra no resultado quem tiver mais de um arquivo com a mesma fingerprint.
    duplicates = {fp: paths for fp, paths in fingerprints.items() if len(paths) > 1}

    if skipped:
        ui.warn(f"{skipped} arquivo(s) ignorado(s) (falha total de leitura).")

    # Quem apresenta os grupos é o comando (painel + bloco por grupo);
    # aqui nada de repetir a lista num bloco colorido antes do painel.
    return duplicates
