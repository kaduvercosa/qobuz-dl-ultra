"""
track_identity.py -- Identidade de faixas por ID do Qobuz (não pelo nome).

Problema que resolve
--------------------
Em playlists baixadas na pasta única (modo plano), o nome do arquivo é
``{artista} - {título}``. Duas faixas diferentes com o mesmo artista e título
(álbuns distintos, single vs. álbum, remaster etc.) geravam o MESMO caminho:

* modo sequencial: a segunda era "pulada (já existe)" e contada como sucesso;
* modo paralelo: as duas baixavam ao mesmo tempo e uma sobrescrevia a outra.

Como funciona agora
-------------------
1. Cada faixa tem uma lista ORDENADA e DETERMINÍSTICA de nomes candidatos
   (do mais simples ao mais específico). O último sempre contém o ID da faixa,
   portanto é único por faixa.
2. ``resolve_output_path`` escolhe, de forma atômica:
   a. um candidato que já pertence a ESTA faixa (mesmo ID gravado na tag do
      arquivo em disco, ou reservado em memória por outra tarefa em andamento);
   b. senão, o primeiro candidato livre (não existe em disco e não está
      reservado), que fica reservado para esta faixa até ``release_claims``.
3. A reserva em memória cobre o modo paralelo: o arquivo final só aparece em
   disco no fim do download, então sem ela duas tarefas poderiam escolher o
   mesmo nome ao mesmo tempo.

Re-execuções são idempotentes: a faixa A sempre reencontra o arquivo que tem o
seu ID, independentemente da ordem em que as faixas são processadas.
"""

from __future__ import annotations

import logging
import os
import re
import threading
from typing import Any, Callable, Iterable, Optional

from qobuz_dl.auxiliares.marcador_explicito import (
    MARCADOR,
    mesmo_stem_sem_marcador,
    normalizar_isrc,
    renomear_para_destino,
    sem_marcadores,
    stem_com_marcador,
    tem_marcador,
)

logger = logging.getLogger(__name__)

# Estados devolvidos por resolve_output_path.
STATE_NEW = "new"  # candidato livre, agora reservado para esta faixa
STATE_EXISTING = "existing"  # já existe em disco e pertence a esta faixa
STATE_IN_PROGRESS = "in_progress"  # outra tarefa está baixando ESTA mesma faixa

_ID_TAG_KEYS = ("QDL_TRACK_ID", "QOBUZTRACKID", "QOBUZ TRACK ID")
_COMMENT_ID_RE = re.compile(r"Trk ID:\s*(\d+)")

# path normalizado -> ID da faixa que reservou o caminho (downloads em curso).
_claims: dict[str, str] = {}
_claims_lock = threading.Lock()


def _norm(path: str) -> str:
    """Chave de comparação de caminhos (insensível a maiúsculas/minúsculas)."""
    return os.path.normcase(os.path.abspath(path)).casefold()


def read_track_id(path: str) -> Optional[str]:
    """Lê o ID de faixa Qobuz gravado nas tags de um arquivo FLAC/MP3.

    Retorna ``None`` se o arquivo não existir, não puder ser lido ou não tiver
    ID. Para MP3 antigos (sem o frame TXXX do ID) usa como alternativa o trecho
    ``Trk ID: N`` que o programa sempre gravou no comentário.
    """
    try:
        lower = path.lower()
        if lower.endswith(".flac"):
            from mutagen.flac import FLAC

            audio = FLAC(path)
            for key in _ID_TAG_KEYS:
                values = audio.get(key)
                if values and str(values[0]).strip():
                    return str(values[0]).strip()
            for comment in audio.get("COMMENT", []) + audio.get("DESCRIPTION", []):
                match = _COMMENT_ID_RE.search(str(comment))
                if match:
                    return match.group(1)
            return None

        if lower.endswith(".mp3"):
            from mutagen.id3 import ID3

            id3_tags = ID3(path)
            wanted = {k.upper() for k in _ID_TAG_KEYS}
            for frame in id3_tags.getall("TXXX"):
                if str(frame.desc).upper() in wanted and frame.text:
                    text = str(frame.text[0]).strip()
                    if text:
                        return text
            for frame in id3_tags.getall("COMM"):
                for text in frame.text:
                    match = _COMMENT_ID_RE.search(str(text))
                    if match:
                        return match.group(1)
    except Exception as exc:  # arquivo parcial/corrompido/sem tags
        logger.debug("Não foi possível ler o ID da faixa em %s: %s", path, exc)
    return None


def unique_in_order(items: Iterable[str]) -> list[str]:
    """Remove repetidos preservando a ordem."""
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def resolve_output_path(
    candidates: list[str],
    track_id: str,
    claimed: Optional[list[str]] = None,
    *,
    sistema: Optional[str] = None,
) -> tuple[str, str]:
    """Escolhe o caminho de saída de uma faixa entre os candidatos.

    Args:
        candidates: caminhos completos, do mais simples ao mais específico.
        track_id: ID Qobuz da faixa que será gravada.
        claimed: lista onde o caminho reservado é anotado (para
            ``release_claims``).

    Returns:
        ``(caminho, estado)`` com estado em ``STATE_NEW``, ``STATE_EXISTING``
        ou ``STATE_IN_PROGRESS``.
    """
    track_id = str(track_id)
    if not candidates:
        raise ValueError("resolve_output_path precisa de ao menos um candidato")

    with _claims_lock:
        # Passo 1: algum candidato já é desta faixa?
        for path in candidates:
            owner = _claims.get(_norm(path))
            if owner is not None:
                if owner == track_id:
                    return path, STATE_IN_PROGRESS
                continue
            if os.path.exists(path) and read_track_id(path) == track_id:
                return path, STATE_EXISTING

        # Passo 2: primeiro candidato realmente livre.
        for path in candidates:
            key = _norm(path)
            if key not in _claims and not os.path.exists(path):
                _claims[key] = track_id
                if claimed is not None:
                    claimed.append(path)
                return path, STATE_NEW

        # Passo 3: todos os candidatos estão ocupados por arquivos que não
        # pertencem a esta faixa. Nunca devolva um caminho ocupado como
        # STATE_EXISTING: o downloader poderia pular a faixa ou sobrescrever
        # conteúdo de outra música. Gere um nome determinístico alternativo.
        base, extension = os.path.splitext(candidates[-1])
        suffix = 2
        alternativas_vistas: set[str] = set()
        while True:
            # `` (2)`` antes do marcador: 🅴 continua último token,
            # nunca ``X 🅴 (2)`` -- inclusive legado com marcador no
            # meio (``X 🅴 (Álbum)`` vira ``X (Álbum) (2) 🅴``).
            if tem_marcador(base):
                alternative = f"{sem_marcadores(base)} ({suffix}) {MARCADOR}{extension}"
            else:
                alternative = f"{base} ({suffix}){extension}"
            # Nome alternativo de colisão também respeita o teto do
            # Windows (em unidades UTF-16, marcador incluso): sem o
            # ajuste, `` (2)`` empurrava o caminho p/ além dos 260.
            from qobuz_dl.auxiliares.plataforma import ajustar_nome_faixa

            try:
                alternative = ajustar_nome_faixa(
                    os.path.dirname(alternative),
                    os.path.basename(alternative),
                    track_id=track_id,
                    sistema=sistema,
                )
            except ValueError as exc:
                # Número maior só ocupa mais orçamento: se o (2) não
                # cabe distinto, nenhum seguinte cabe. Erro claro em
                # vez de girar até 999 segurando a trava de reservas.
                raise ValueError(
                    "pasta longa demais para gerar nome alternativo "
                    f"distinto no limite do Windows: {base!r}"
                ) from exc
            # Corte que apaga o número devolve sempre o mesmo nome
            # ocupado: erro claro em vez de girar segurando a trava
            # de reservas das outras faixas.
            if _norm(alternative) in alternativas_vistas:
                raise ValueError(
                    "pasta longa demais para gerar nome alternativo "
                    f"distinto no limite do Windows: {alternative!r}"
                )
            alternativas_vistas.add(_norm(alternative))
            key = _norm(alternative)
            if key not in _claims and not os.path.exists(alternative):
                _claims[key] = track_id
                if claimed is not None:
                    claimed.append(alternative)
                logger.warning(
                    "Conflito de nomes para a faixa %s; usando %s",
                    track_id,
                    alternative,
                )
                return alternative, STATE_NEW
            suffix += 1


def read_isrc(path: str) -> str:
    """ISRC gravado nas tags (normalizado); vazio se ausente/ilegível."""
    try:
        lower = path.lower()
        if lower.endswith(".flac"):
            from mutagen.flac import FLAC

            valores = FLAC(path).get("isrc") or []
            return normalizar_isrc(valores[0]) if valores else ""
        if lower.endswith(".mp3"):
            from mutagen.id3 import ID3

            frame = ID3(path).get("TSRC")
            return normalizar_isrc(frame.text[0]) if frame and frame.text else ""
    except Exception as exc:
        logger.debug("Não foi possível ler o ISRC em %s: %s", path, exc)
    return ""


def _prova_forte(path: str, track_id: str, isrc: str) -> bool:
    """Mesma faixa provada: ID igual, ou ISRC igual sem ID contrário."""
    id_tag = read_track_id(path)
    if id_tag:
        return bool(track_id) and id_tag == track_id
    isrc_norm = normalizar_isrc(isrc)
    return len(isrc_norm) == 12 and read_isrc(path) == isrc_norm


# Ordem dos tiers do Qobuz p/ comparar cópia x stream entregue.
_RANK_TIER = {5: 0, 6: 1, 7: 2, 27: 3}


def _qualidade_atende(
    caminho: str,
    tier_minimo: Optional[int],
    qualidade_minima: object = None,
) -> bool:
    """Qualidade REAL da cópia atende ao stream que seria entregue?

    Compara formato, bits, taxa e bitrate conhecidos do stream --
    não só o tier: cópia 24/96 não bloqueia stream 24/192 (tiers 7
    x 27), nem 24/48 bloqueia 24/96 dentro do mesmo tier, e stream
    que não é superior (catálogo entrega 96 p/ pedido 27) não força
    baixar outra cópia. Sem qualidade/tier conhecidos do stream,
    adota como antes. Cópia inferior NÃO atende: adotá-la pularia
    o upgrade (CD antigo no lugar do 24-bit pedido). Qualidade
    ilegível também não prova atendimento -- o download segue e a
    cópia fica onde está, sem renomear como se atendesse.
    """
    from qobuz_dl.tags.qualidade_real import qualidade_do_arquivo, tier_da_qualidade

    minima = qualidade_minima
    if minima is not None and not getattr(minima, "conhecida", False):
        minima = None
    if minima is None and (tier_minimo is None or _RANK_TIER.get(tier_minimo) is None):
        return True
    copia = qualidade_do_arquivo(caminho)
    if copia is None or not copia.conhecida:
        return False
    if minima is not None:
        formato_minimo = str(getattr(minima, "formato", "") or "").upper()
        formato_copia = str(copia.formato or "").upper()
        if formato_minimo == "FLAC" and formato_copia != "FLAC":
            return False
        for campo in ("bits", "taxa_hz", "bitrate_kbps"):
            exigido = getattr(minima, campo, None)
            if exigido is not None:
                real = getattr(copia, campo, None)
                if real is None or real < exigido:
                    return False
        return True
    tier_copia = tier_da_qualidade(copia)
    if tier_copia is None or tier_minimo is None:
        return False
    return _RANK_TIER.get(tier_copia, -1) >= _RANK_TIER[tier_minimo]


def adotar_existente_variante_marcador(
    destinos: list[str],
    track_id: str,
    isrc: str = "",
    claimed: Optional[list[str]] = None,
    *,
    tier_minimo: Optional[int] = None,
    qualidade_minima: object = None,
    raizes: Iterable[Any] = (),
) -> Optional[str]:
    """Existente cujo nome difere só pelo marcador 🅴, sem duplicar.

    Procura na pasta dos destinos um arquivo de mesma extensão e stem
    igual a menos do marcador a algum destino (ex.: destino
    ``01. X 🅴.flac``, existente ``01. X.flac``; legado
    ``Artista - X 🅴 (Álbum).flac`` casa com
    ``Artista - X (Álbum) 🅴.flac``) e só adota com prova forte de
    ser a mesma faixa (ID Qobuz igual, ou ISRC igual sem ID contrário
    nas tags). Adotado, renomeia p/ o destino canônico correspondente
    (sidecars junto, proteções de ``renomear_para_destino``); se a
    renomeação for recusada, devolve o caminho existente mesmo assim
    -- baixar de novo duplicaria. Destino reservado por OUTRA faixa em
    andamento nunca é ocupado nem transferido: a cópia antiga simples
    vai p/ o próximo candidato livre (ex.: o com álbum), na mesma
    operação protegida pelas reservas. Sem prova, devolve ``None`` e
    o download segue normal. Com ``tier_minimo``/``qualidade_minima``
    (stream que seria entregue), cópia de qualidade real inferior
    não é adotada: identidade prova a faixa, não a qualidade -- o
    upgrade baixa. A renomeação reaponta junto as referências
    conhecidas de playlist (``.m3u``/``.m3u8``/índice de links, nas
    ``raizes`` e ancestrais), como o ``tags``: referência não
    migrável reaproveita o áudio no caminho atual, sem quebrar a
    playlist antiga; falha ao aplicar desfaz a renomeação.
    """
    track_id = str(track_id or "").strip()
    if not destinos or (not track_id and len(normalizar_isrc(isrc)) != 12):
        return None
    with _claims_lock:
        elegiveis = [
            destino
            for destino in destinos
            if _claims.get(_norm(destino)) in (None, track_id)
        ]
        if not elegiveis:
            return None
        pastas: list[str] = []
        for destino in destinos:
            pasta = os.path.dirname(destino) or "."
            if pasta not in pastas:
                pastas.append(pasta)
        for pasta in pastas:
            try:
                nomes = sorted(os.listdir(pasta))
            except OSError:
                continue
            for nome in nomes:
                candidato = os.path.join(pasta, nome)
                if any(_norm(candidato) == _norm(d) for d in destinos):
                    continue
                correspondentes = [
                    destino
                    for destino in destinos
                    if os.path.splitext(nome)[1].lower()
                    == os.path.splitext(destino)[1].lower()
                    and mesmo_stem_sem_marcador(
                        os.path.splitext(nome)[0],
                        os.path.splitext(os.path.basename(destino))[0],
                    )
                ]
                if not correspondentes:
                    continue
                if os.path.islink(candidato) or not os.path.isfile(candidato):
                    continue
                dono = _claims.get(_norm(candidato))
                if dono is not None and dono != track_id:
                    continue
                if not _prova_forte(candidato, track_id, isrc):
                    continue
                if not _qualidade_atende(candidato, tier_minimo, qualidade_minima):
                    continue
                # Prova forte: adota. Prefere o destino de mesmo stem;
                # reservado por outra faixa, vai p/ o próximo elegível.
                ordenados = [
                    destino for destino in correspondentes if destino in elegiveis
                ] + [destino for destino in elegiveis if destino not in correspondentes]
                adotado = candidato
                for destino in ordenados:
                    if os.path.lexists(destino):
                        continue
                    # Plano completo antes de mover: proteções do
                    # nome e referências conhecidas de playlist.
                    conferido, _rel, _motivo = renomear_para_destino(
                        candidato, destino, dry_run=True
                    )
                    if not conferido:
                        continue
                    from qobuz_dl.playlists.playlist_links import (
                        aplicar_plano_referencias,
                        planejar_atualizacao_referencias,
                        trava_referencias_playlist,
                    )

                    with trava_referencias_playlist():
                        plano, motivo_refs = planejar_atualizacao_referencias(
                            candidato, destino, raizes=tuple(raizes)
                        )
                        if motivo_refs:
                            # Playlist antiga não migrável: reaproveita
                            # no caminho atual, sem quebrá-la.
                            logger.debug(
                                "Adoção sem renomear %s: %s", candidato, motivo_refs
                            )
                            break
                        renomeado, _relacionados, _motivo = renomear_para_destino(
                            candidato, destino
                        )
                        if not renomeado:
                            continue
                        motivo_aplicar = aplicar_plano_referencias(plano)
                        if motivo_aplicar:
                            volta, _rel_volta, _motivo_volta = renomear_para_destino(
                                renomeado, candidato
                            )
                            if volta:
                                logger.debug(
                                    "Adoção sem renomear %s: %s",
                                    candidato,
                                    motivo_aplicar,
                                )
                                break
                            logger.warning(
                                "Referência de playlist não reapontada na "
                                "adoção de %s: %s",
                                renomeado,
                                motivo_aplicar,
                            )
                        adotado = renomeado
                        break
                if track_id:
                    _claims[_norm(adotado)] = track_id
                    if claimed is not None and adotado not in claimed:
                        claimed.append(adotado)
                return adotado
    return None


def release_claims(claimed: Iterable[str]) -> None:
    """Libera as reservas feitas por uma tarefa (sucesso, falha ou cancelamento)."""
    with _claims_lock:
        for path in claimed:
            _claims.pop(_norm(path), None)


def fit_name(name: str, max_len: int = 180) -> str:
    """Encurta nomes longos mantendo começo e fim (o fim leva o sufixo/ID)."""
    if len(name) <= max_len:
        return name
    start_part = name[:110].rstrip(" .\"-_'")
    end_part = name[-60:].lstrip(" .\"-_'")
    return f"{start_part}...{end_part}"


def build_name_stems(
    base: str,
    album_title: Optional[str],
    track_id: str,
    *,
    sanitize: Callable[..., str],
    max_len: int = 180,
    explicito: Optional[bool] = None,
) -> list[str]:
    """Monta os nomes (sem extensão) candidatos, do mais simples ao mais específico.

    1. ``base``                          -> idêntico ao nome usado antes
    2. ``base (Álbum)``                  -> diferencia por álbum
    3. ``base (Álbum) [ID]``             -> único por faixa (mesmo álbum repetido)
    Sem álbum, o 3º vira ``base [ID]``.

    ``sanitize`` torna um trecho seguro como nome de arquivo. O truncamento é
    feito por candidato e sempre preserva o final (onde ficam álbum e ID).
    Com ``explicito`` conhecido, o marcador 🅴 vai DEPOIS de álbum/ID
    (``base (Álbum) [ID] 🅴``), com espaço reservado no truncamento;
    limpa não leva marcador em posição nenhuma.
    """
    album = sanitize(album_title.strip()) if album_title and album_title.strip() else ""
    tid = str(track_id).strip()
    base_safe = sanitize(base)

    suffixes = [""]
    if album:
        suffixes.append(f" ({album})")
        if tid:
            suffixes.append(f" ({album}) [{tid}]")
    elif tid:
        suffixes.append(f" [{tid}]")

    def candidato(sufixo: str) -> str:
        bruto = base_safe + sufixo
        if explicito is True:
            reserva = len(f" {MARCADOR}")
            ajustado = fit_name(sem_marcadores(bruto), max(1, max_len - reserva))
            return stem_com_marcador(ajustado, True)
        if explicito is False:
            return fit_name(sem_marcadores(bruto), max_len)
        return fit_name(bruto, max_len)

    return unique_in_order(candidato(suf) for suf in suffixes)
