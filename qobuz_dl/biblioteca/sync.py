# # ============================================================================
# # sync.py -- reconstrução do banco local e detecção de faixas duplicadas.
# # Fluxo: varrer biblioteca → extrair IDs/ISRC → gravar no banco ou comparar fingerprints.
# # ============================================================================
import asyncio
import logging
import os
import unicodedata
from typing import Any

from mutagen.flac import FLAC
from mutagen.id3 import ID3

from qobuz_dl import ui
from qobuz_dl.db import handle_download_id, registrar_downloads_lote_async
from qobuz_dl.downloads.executors import rodar
from qobuz_dl.tags import link_tags
from qobuz_dl.tags.sessao_arquivo import SessaoArquivo, leitura_cacheada_ou_none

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

    # Um parse só (leitura cacheada da ponte): IDs, ISRC, artista,
    # álbum, data e qualidade REAL do conteúdo juntos -- sem sondar
    # qualidade em passes separados. Sem leitura (ilegível para a
    # ponte), o caminho direto de sempre abaixo.
    leitura = leitura_cacheada_ou_none(file_path, link_tags.VOCABULARIO)
    if leitura is not None:
        tags = leitura.tags

        def _tag(*chaves):
            for chave in chaves:
                valores = tags.get(chave) or []
                if valores and str(valores[0]).strip():
                    return str(valores[0])
            return None

        qualidade = leitura.qualidade
        return (
            _tag("QDL_TRACK_ID", "QOBUZTRACKID"),
            _tag("QDL_ALBUM_ID", "QOBUZALBUMID"),
            _tag("ISRC"),
            _tag("ALBUMARTIST", "ARTIST") or "",
            _tag("ALBUM") or "",
            _tag("DATE", "YEAR") or "",
            # MP3 não tem bits por amostra: None, nunca 16 inventado.
            qualidade.bits if qualidade is not None else None,
            (leitura.taxa_amostragem_hz / 1000.0)
            if leitura.taxa_amostragem_hz
            else None,
        )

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
    a mensagem, arquivo a arquivo, como na leitura em série). Mesmo se um
    chamador passar a lista inteira, tarefas e leituras ficam em blocos
    de no máximo ``_JANELA_LEITURA``.
    """
    resultados = []
    for inicio in range(0, len(arquivos), _JANELA_LEITURA):
        lote = arquivos[inicio : inicio + _JANELA_LEITURA]
        sem = asyncio.Semaphore(_JANELA_LEITURA)

        async def ler(caminho, sem_leitura=sem):
            async with sem_leitura:
                return await rodar("scan", funcao, caminho)

        resultados.extend(
            await asyncio.gather(
                *(ler(caminho) for caminho in lote),
                return_exceptions=True,
            )
        )
    return resultados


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
    # ISRC repetido (mesma gravação em FLAC+MP3/playlist) consulta a
    # API uma vez só, inclusive resultado negativo; o sleep de
    # cortesia só acompanha chamada de verdade.
    cache_isrc: dict[str, Any] = {}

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
            # Registros da janela gravados em lote no fim dela (uma
            # conexão/transação por janela, não por faixa+álbum).
            _registros_janela: list[tuple[str, dict]] = []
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
                        if isrc in cache_isrc:
                            res = cache_isrc[isrc]
                        else:
                            ui.step(
                                f"ID local ausente. Buscando via API (ISRC: {isrc})..."
                            )
                            res = await client.search_tracks(isrc, limit=1)
                            cache_isrc[isrc] = res
                            # # Pequeno intervalo entre chamadas para não sobrecarregar a API durante a varredura.
                            await asyncio.sleep(0.2)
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

                    # # Registra a faixa como já obtida, evitando que o downloader tente buscá-la de novo.
                    comum = {
                        "quality": quality,
                        "file_format": file_format,
                        "quality_met": 1,
                        "bit_depth": str(bit_depth) if bit_depth else None,
                        "sampling_rate": (
                            str(sampling_rate) if sampling_rate else None
                        ),
                        "release_date": str(release_date),
                        "artist": str(artist_name),
                        "album": str(album_name),
                    }
                    if track_id:
                        _registros_janela.append(
                            (
                                file_path,
                                {
                                    **comum,
                                    "item_id": track_id,
                                    "media_type": "track",
                                    "saved_path": file_path,
                                },
                            )
                        )
                        added_tracks += 1

                    # # Evita gravar o mesmo álbum mais de uma vez ao processar várias faixas dele.
                    if album_id and album_id not in added_albums:
                        _registros_janela.append(
                            (
                                file_path,
                                {
                                    **comum,
                                    "item_id": album_id,
                                    "media_type": "album",
                                    "saved_path": os.path.dirname(file_path),
                                },
                            )
                        )
                        added_albums.add(album_id)

                except Exception as e:
                    ui.error(f"Erro ao processar {file_path}: {e}")

            if _registros_janela:
                try:
                    await registrar_downloads_lote_async(
                        db_path,
                        [registro for _caminho, registro in _registros_janela],
                    )
                except Exception:
                    # Lote falhou: tenta um a um (erro de um arquivo
                    # não derruba os demais, como antes).
                    for _caminho, registro in _registros_janela:
                        try:
                            await handle_download_id(
                                db_path=db_path, add_id=True, **registro
                            )
                        except Exception as e:
                            ui.error(f"Erro ao processar {_caminho}: {e}")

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

    Devolve ``(duração, fingerprint, identidade)`` num parse só:
    ``identidade`` é ``(isrc, título, artista, duração_s)`` do mesmo
    objeto aberto, para o ``duplicates --por-isrc`` não reler a pasta
    inteira descartando o ISRC que já estava na mão.
    """
    try:
        sessao = SessaoArquivo(filepath, link_tags.VOCABULARIO, preferir_local=True)
        leitura = sessao.leitura()
        tags = leitura.tags

        def _tag(*chaves):
            for chave in chaves:
                valores = tags.get(chave) or []
                if valores and str(valores[0]).strip():
                    return str(valores[0])
            return ""

        duration = int(leitura.duracao_s or 0)
        identidade = (
            _tag("ISRC"),
            _tag("TITLE"),
            _tag("ARTIST"),
            float(leitura.duracao_s or 0),
        )
        if leitura.formato == "flac":
            md5 = getattr(
                getattr(sessao.audio_completo, "info", None), "md5_signature", 0
            )
            if md5:
                return duration, f"flac_audio_md5:{md5}", identidade
        track_id = _tag("QOBUZTRACKID")
        if track_id:
            return duration, f"qobuz_id:{track_id}", identidade
        if identidade[0]:
            return duration, f"isrc:{identidade[0]}", identidade

        def norm(texto):
            """Normalize track title for comparison.

            Uma sequência só: decompõe (NFKD), tira só o diacrítico
            latino ("Café" == "Cafe") e recompõe (NFC). Letra, marca
            e símbolo não latinos ficam: "春!"/"夏!", "はら"/"ばら"
            e "★" não podem colapsar nem virar vazio -- vazio é o
            sinal de "sem tags" que pula o arquivo no agrupamento.
            """
            mantidos: list[str] = []
            for caractere in unicodedata.normalize("NFKD", str(texto)):
                if (
                    unicodedata.combining(caractere)
                    and mantidos
                    and mantidos[-1].isascii()
                ):
                    continue  # diacrítico latino: transliteração
                mantidos.append(caractere)
            # casefold nos demais (sigma final grego ς == σ), mas ß/ẞ
            # à parte: casefold apagaria a distinção alemã ß × ss
            # ("Maße" != "Masse"); ẞ maiúsculo vira ß.
            texto_nfc = unicodedata.normalize("NFC", "".join(mantidos))
            return "".join(
                c.lower() if c in "ßẞ" else c.casefold() for c in texto_nfc
            ).strip()

        # # Último recurso: assinatura baseada em artista, álbum, título e duração normalizados.
        # Sem título E artista não há identidade: MP3 sem ID3 (a sessão
        # aceita o áudio e devolve tags vazias) agruparia com qualquer
        # outra faixa da mesma duração em segundos e o --mover tiraria
        # uma delas sem evidência nenhuma. Sem assinatura, o arquivo é
        # pulado no agrupamento (a identidade segue para o --por-isrc).
        artista_norm = norm(identidade[2])
        titulo_norm = norm(identidade[1])
        if not artista_norm or not titulo_norm:
            return duration, None, identidade
        meta_fp = (
            f"meta_hash:{artista_norm}|{norm(_tag('ALBUM'))}|{titulo_norm}|{duration}"
        )
        return duration, meta_fp, identidade

    except Exception as meta_err:
        logger.debug(f"Falha ao ler arquivo para fallback '{filepath}': {meta_err}")
        return None, None, None


# # Agrupa arquivos pela mesma fingerprint para revelar duplicatas reais.
async def find_duplicate_tracks(directory, arquivos=None, leituras_out=None):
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

    # ``arquivos``: lista já varrida por quem chama (inventário único
    # do library review/duplicates); sem ela, varre como antes.
    all_files = (
        list(arquivos)
        if arquivos is not None
        else await rodar("scan", _list_audio_files, directory)
    )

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
                _duration, fp = resultado[0], resultado[1]
                if leituras_out is not None and len(resultado) > 2 and resultado[2]:
                    isrc, titulo, artista, duracao_s = resultado[2]
                    leituras_out.append(
                        {
                            "caminho": filepath,
                            "isrc": isrc,
                            "titulo": titulo,
                            "artista": artista,
                            "duracao_s": duracao_s,
                        }
                    )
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
