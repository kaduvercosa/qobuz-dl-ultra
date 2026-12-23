"""Índice persistente e incremental da biblioteca: ID do Qobuz -> arquivos.

MÓDULO: lembra quais arquivos da biblioteca têm qual ID do Qobuz (tag), para que
`faixa_existente.py` reconheça sozinho uma faixa que está no disco mas não está
no banco (banco perdido, arquivo copiado de fora, registro apagado). Substitui
a necessidade de rodar `--sync-db` à mão.
ONDE PROCURAR quando a faixa "existe mas o programa não a viu".

Por que um índice em arquivo e não uma varredura a cada execução: ler a tag de
milhares de arquivos custa minutos no a-Shell. Aqui a tag só é lida na PRIMEIRA
vez e para arquivo NOVO ou ALTERADO (muda o tamanho ou a data de modificação);
nas outras execuções basta olhar tamanho e data de cada arquivo.

O índice fica ao lado do banco de downloads (`track_index.db`), é só cache (pode
ser apagado sem perder nada: é refeito) e nunca é a fonte da verdade: quem
confirma a faixa é `faixa_existente._conferir_arquivo` (tag, qualidade, arquivo).

As funções são SÍNCRONAS (disco e SQLite): chamar sempre em thread.
"""

from __future__ import annotations

import logging
import os
import sqlite3
from typing import Any, Callable, NamedTuple, Optional

logger = logging.getLogger(__name__)

NOME_DO_INDICE = "track_index.db"
EXTENSOES_DE_AUDIO = (".flac", ".mp3")
PASSO_PROGRESSO = 25  # de quantos em quantos arquivos avisa o progresso

LeitorDeId = Callable[[str], Optional[str]]
LeitorDeInfo = Callable[[str], Optional[tuple[str, int, float]]]


class ArquivoIndexado(NamedTuple):
    caminho: str
    formato: str  # "flac" | "mp3" ("" se não deu para ler)
    bits: int
    taxa_khz: float


def caminho_do_indice(db_path: Any) -> str:
    """O índice mora na mesma pasta do banco de downloads."""
    return os.path.join(os.path.dirname(os.path.abspath(str(db_path))), NOME_DO_INDICE)


def _estatisticas(caminho: str) -> Optional[os.stat_result]:
    """`os.stat` que devolve None se o arquivo sumiu ou não pode ser lido."""
    try:
        return os.stat(caminho)
    except OSError:
        return None


def _abrir(index_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(index_path, timeout=10)
    conn.execute("PRAGMA busy_timeout=5000")
    try:
        # Índice é cache regenerável: WAL + synchronous=NORMAL, sem
        # fsync cheio a cada transação de indexação.
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
    except sqlite3.DatabaseError:
        logger.debug("WAL indisponível no índice", exc_info=True)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS arquivos ("
        "caminho TEXT PRIMARY KEY, mtime_ns INTEGER NOT NULL, "
        "tamanho INTEGER NOT NULL, track_id TEXT, formato TEXT, "
        "bits INTEGER, taxa_khz REAL)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS ix_arquivos_id ON arquivos(track_id)")
    return conn


def atualizar(
    raiz: Any,
    index_path: str,
    ler_id: LeitorDeId,
    ler_info: LeitorDeInfo,
    progresso: Optional[Callable[[int, int], None]] = None,
) -> dict[str, int]:
    """Põe o índice em dia com a pasta `raiz`; devolve {"total","lidos","removidos"}.

    `lidos` = arquivos cuja tag foi lida agora (novos ou alterados).
    `progresso(feitos, total)` é chamado a cada PASSO_PROGRESSO arquivos e no
    último (de dentro da thread de trabalho); um erro nele não interrompe a
    indexação.
    """
    stats = {"total": 0, "lidos": 0, "removidos": 0}
    raiz = os.path.abspath(os.path.expanduser(str(raiz)))
    if not os.path.isdir(raiz):
        return stats

    conn = _abrir(index_path)
    try:
        conhecidos = {
            caminho: (mtime, tamanho)
            for caminho, mtime, tamanho in conn.execute(
                "SELECT caminho, mtime_ns, tamanho FROM arquivos"
            )
        }
        vistos: set[str] = set()
        # Lista antes de ler: assim o total é conhecido e dá para mostrar o
        # progresso (a leitura das tags é o que demora na primeira vez).
        arquivos = [
            os.path.join(pasta, nome)
            for pasta, _dirs, nomes in os.walk(raiz)
            for nome in nomes
            if nome.lower().endswith(EXTENSOES_DE_AUDIO)
        ]
        previsto = len(arquivos)
        # Classifica primeiro (stat é barato); só novo/alterado lê tag.
        pendentes: list[tuple[str, int, int]] = []
        for feitos, caminho in enumerate(arquivos, 1):
            if progresso is not None and (
                feitos % PASSO_PROGRESSO == 0 or feitos == previsto
            ):
                try:
                    progresso(feitos, previsto)
                except Exception:  # só cosmético: nunca derruba a indexação
                    logger.debug("falha ao informar o progresso", exc_info=True)
            st = _estatisticas(caminho)
            if st is None:
                continue  # sumiu no meio da varredura: o próximo ciclo acerta
            vistos.add(caminho)
            stats["total"] += 1
            if conhecidos.get(caminho) == (st.st_mtime_ns, st.st_size):
                continue
            pendentes.append((caminho, st.st_mtime_ns, st.st_size))

        def _ler_um(item: tuple[str, int, int]) -> tuple:
            caminho, mtime_ns, tamanho = item
            track_id = ler_id(caminho)
            info = ler_info(caminho) if track_id else None
            formato, bits, taxa = info if info else ("", 0, 0.0)
            return (
                caminho,
                mtime_ns,
                tamanho,
                str(track_id) if track_id else None,
                formato,
                bits,
                taxa,
            )

        # Leitura das tags em paralelo no pool dedicado de scan (antes era
        # arquivo a arquivo em série: primeira indexação de biblioteca
        # grande custava minutos). A ordem das linhas é a da varredura.
        if len(pendentes) > 1:
            from qobuz_dl.downloads.executors import scan_executor

            linhas = list(scan_executor().map(_ler_um, pendentes))
        else:
            linhas = [_ler_um(item) for item in pendentes]
        stats["lidos"] = len(linhas)
        with conn:
            for i in range(0, len(linhas), 500):
                conn.executemany(
                    "INSERT OR REPLACE INTO arquivos (caminho, mtime_ns, tamanho, "
                    "track_id, formato, bits, taxa_khz) VALUES (?,?,?,?,?,?,?)",
                    linhas[i : i + 500],
                )
            sumidos = [c for c in conhecidos if c not in vistos]
            for i in range(0, len(sumidos), 400):
                parte = sumidos[i : i + 400]
                conn.execute(
                    "DELETE FROM arquivos WHERE caminho IN (%s)"
                    % ",".join("?" * len(parte)),
                    parte,
                )
            stats["removidos"] = len(sumidos)
    finally:
        conn.close()
    return stats


def consultar(index_path: str, track_id: Any) -> list[ArquivoIndexado]:
    """Arquivos do índice com esta tag de ID (vazio se não há índice)."""
    return consultar_lote(index_path, [track_id]).get(str(track_id), [])


def consultar_lote(index_path: str, track_ids: Any) -> dict[str, list[ArquivoIndexado]]:
    """Arquivos de vários IDs numa conexão/consulta (``IN`` em blocos)."""
    lista = [str(i) for i in dict.fromkeys(track_ids or [])]
    if not lista or not os.path.isfile(index_path):
        return {}
    achados: dict[str, list[ArquivoIndexado]] = {i: [] for i in lista}
    conn = sqlite3.connect(index_path, timeout=10)
    try:
        for inicio in range(0, len(lista), 400):
            parte = lista[inicio : inicio + 400]
            for track_id, caminho, formato, bits, taxa in conn.execute(
                "SELECT track_id, caminho, formato, bits, taxa_khz "
                f"FROM arquivos WHERE track_id IN ({','.join('?' * len(parte))})",
                parte,
            ):
                achados.setdefault(str(track_id), []).append(
                    ArquivoIndexado(
                        caminho, formato or "", int(bits or 0), float(taxa or 0)
                    )
                )
    finally:
        conn.close()
    return achados


def nivel_de_qualidade(formato: str, bits: int, taxa_khz: float) -> int:
    """Nível do Qobuz (format_id) que o arquivo REAL atinge: 5, 6, 7 ou 27.

    MP3 -> 5; FLAC até 16 bits -> 6 (CD); 24 bits até 96 kHz -> 7; acima -> 27.
    0 se não deu para ler o arquivo.
    """
    if formato == "mp3":
        return 5
    if formato != "flac":
        return 0
    if bits <= 16:
        return 6
    return 7 if taxa_khz <= 96.05 else 27
