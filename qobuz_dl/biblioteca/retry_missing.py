# ==============================================================================
# retry_missing.py
# ------------------------------------------------------------------------------
# Comando `qobuz-dl retry [PASTA]`: repete as faixas que ficaram pendentes em
# álbuns já baixados (puladas por indisponibilidade/erro de API, ou que falharam).
#
# De onde vem a lista: do `.report.json` que cada álbum guarda na própria pasta
# (ver postprocess.py). Ele tem o ID do álbum e a situação de cada faixa, então
# não é preciso gravar nada novo nos `.missing.txt`. Pastas sem `.report.json`
# (baixadas por versões antigas) ficam de fora.
#
# O download em si é o de álbum de sempre (QobuzDL.retry_album): ele grava na
# mesma pasta, mexe só nas faixas pendentes e não imprime o resumo do álbum.
# Aqui ficam só a descoberta das pendências e o relatório do que mudou.
# ==============================================================================

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from qobuz_dl import postprocess, ui
from qobuz_dl.download_utils import remove_missing_placeholder

if TYPE_CHECKING:
    from qobuz_dl.core import QobuzDL

# Marcador de estado da pasta (mesma regra do núcleo/downloader:
# variantes de caixa e sem espaço após o marcador valem).
_MARCADOR_ESTADO_RE = re.compile(r"^\s*\[(IN PROGRESS|INCOMPLETE)\]\s*", re.IGNORECASE)


def _estado_pasta(nome: str) -> str:
    achado = _MARCADOR_ESTADO_RE.match(str(nome or ""))
    if not achado:
        return "ok"
    return "in_progress" if achado.group(1).upper() == "IN PROGRESS" else "incomplete"


@dataclass
class PendingTrack:
    id: str
    numero: str
    titulo: str
    situacao: str  # "pulada" | "falha" | "parcial" | "pendente"
    motivo: str = ""


@dataclass
class PendingAlbum:
    folder: str
    album_id: str
    title: str
    tracks: list[PendingTrack] = field(default_factory=list)


def read_pending(folder: str) -> PendingAlbum | None:
    """Pendências do álbum cuja pasta é `folder`; None se não houver nenhuma.

    Lê o `.report.json` da pasta. Ignora relatórios que não são de álbum (as
    playlists têm o delas) e faixas já concluídas.
    """
    report_path = os.path.join(folder, postprocess.REPORT_FILENAME)
    if not os.path.isfile(report_path):
        return _pendentes_sentinela(folder)
    report = postprocess._load_report(report_path)
    # `_load_report` sempre devolve dict (vazio se ilegivel).
    if report.get("tipo") != "album":
        return None
    ident = report.get("identificacao")
    ident = ident if isinstance(ident, dict) else {}
    album_id = postprocess._norm_id(ident.get("id"))
    faixas = report.get("faixas")
    if not album_id or not isinstance(faixas, list):
        return None

    pendentes: list[PendingTrack] = []
    for faixa in faixas:
        if not isinstance(faixa, dict):
            continue
        download = faixa.get("download")
        download = download if isinstance(download, dict) else {}
        situacao = postprocess._normalizar_status(download.get("situacao", ""))
        track_id = postprocess._norm_id(faixa.get("id"))
        if situacao == "concluido" or not track_id:
            continue
        faixa_ident = faixa.get("identificacao")
        faixa_ident = faixa_ident if isinstance(faixa_ident, dict) else {}
        pendentes.append(
            PendingTrack(
                id=track_id,
                numero=str(faixa.get("numero") or ""),
                titulo=str(faixa_ident.get("titulo") or "Faixa"),
                situacao=str(situacao),
                motivo=str(download.get("motivo") or ""),
            )
        )
    if not pendentes:
        # Relatório limpo não apaga sentinela/[INCOMPLETE]: parcial
        # gravado lá continua pendente de complementação.
        return _pendentes_sentinela(folder)
    return PendingAlbum(
        folder=folder,
        album_id=album_id,
        title=str(ident.get("titulo") or os.path.basename(folder)),
        tracks=pendentes,
    )


def _pendentes_sentinela(folder: str) -> PendingAlbum | None:
    """Pendências da sentinela ``.streamrip.json``/pasta [INCOMPLETE].

    Sem `.report.json` (ou com ele limpo), faixa com
    ``incompletudes``/``parcial`` na sentinela segue p/ o retry
    completar (letras/tags/capa), nunca some como concluída.
    """
    sentinel_path = os.path.join(folder, ".streamrip.json")
    if not os.path.isfile(sentinel_path):
        return None
    try:
        with open(sentinel_path, encoding="utf-8") as arquivo:
            payload = json.load(arquivo)
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    album_id = postprocess._norm_id(
        payload.get("album_id") or payload.get("id") or payload.get("item_id")
    )
    faixas = payload.get("tracks") or payload.get("faixas") or []
    if not album_id or not isinstance(faixas, list):
        return None
    pendentes: list[PendingTrack] = []
    for pos, faixa in enumerate(faixas, start=1):
        if not isinstance(faixa, dict):
            continue
        incompletudes = faixa.get("incompletudes") or []
        if not (incompletudes or faixa.get("parcial")):
            continue
        track_id = postprocess._norm_id(faixa.get("id"))
        if not track_id:
            continue
        motivo = str(faixa.get("motivo") or "")
        if not motivo and incompletudes:
            motivo = "por completar: " + ", ".join(str(item) for item in incompletudes)
        pendentes.append(
            PendingTrack(
                id=track_id,
                numero=str(faixa.get("numero") or pos),
                titulo=str(faixa.get("title") or faixa.get("titulo") or "Faixa"),
                situacao="parcial",
                motivo=motivo,
            )
        )
    if not pendentes:
        return None
    return PendingAlbum(
        folder=folder,
        album_id=album_id,
        title=str(
            payload.get("album") or payload.get("title") or os.path.basename(folder)
        ),
        tracks=pendentes,
    )


def find_pending(root: str) -> list[PendingAlbum]:
    """Todos os álbuns com faixas pendentes dentro de `root` (recursivo)."""
    found: list[PendingAlbum] = []
    for current, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if _estado_pasta(d) != "in_progress")
        if postprocess.REPORT_FILENAME not in files and ".streamrip.json" not in files:
            continue
        pending = read_pending(current)
        if pending is not None:
            found.append(pending)
    return found


def album_folder_for_retry(folder: str) -> str:
    """Nome de pasta "limpo" do álbum (sem o prefixo [INCOMPLETE]).

    O downloader renomeia a pasta para [IN PROGRESS] durante o trabalho e a
    devolve ao nome normal no fim; ele parte do nome sem prefixo.
    """
    base_path, name = os.path.split(folder.rstrip("/\\"))
    name = _MARCADOR_ESTADO_RE.sub("", name, count=1)
    return os.path.join(base_path, name)


_STATUS_LABEL = {
    "pulada": "indisponível",
    "falha": "falhou",
    "parcial": "parcial (por completar)",
    "pendente": "pendente",
}


async def retry_album_folder(app: QobuzDL, pending: PendingAlbum) -> dict[str, int]:
    """Repete as faixas pendentes de UM álbum e mostra o resultado.

    Devolve contagens: baixadas, indisponiveis (seguem puladas), falhas.
    """
    started = time.monotonic()
    ap = ui.apresentacao()
    ap.emitir(
        ap.painel(
            "REPETIR PULADAS",
            pares=[
                ui.Par("Álbum", pending.title),
                ui.Par("Pasta", os.path.basename(pending.folder.rstrip("/\\"))),
                ui.Par("Pendentes", str(len(pending.tracks))),
            ],
        )
    )
    ids = [t.id for t in pending.tracks]
    await app.retry_album(pending.album_id, album_folder_for_retry(pending.folder), ids)

    # A pasta pode ter mudado de nome (variante -> marcador canônico
    # ou nome final): relê em todos os nomes possíveis. Relatório
    # ilegível/ausente NÃO é sucesso: sem prova, a faixa segue
    # pendente (falha), nunca "baixada".
    clean = album_folder_for_retry(pending.folder)
    base_path, clean_name = os.path.split(clean)
    candidatos = [
        clean,
        os.path.join(base_path, f"[INCOMPLETE] {clean_name}"),
        os.path.join(base_path, f"[IN PROGRESS] {clean_name}"),
        pending.folder,
    ]
    folder_now = next((c for c in candidatos if os.path.isdir(c)), pending.folder)
    after = None
    for candidato in candidatos:
        if os.path.isdir(candidato):
            after = await asyncio.to_thread(read_pending, candidato)
            if after is not None:
                folder_now = candidato
                break
    relatorio_legivel = any(
        os.path.isfile(os.path.join(c, postprocess.REPORT_FILENAME))
        for c in candidatos
        if os.path.isdir(c)
    )
    if after is not None:
        still = {t.id: t for t in after.tracks}
    elif relatorio_legivel:
        still = {}  # relatório sem pendências: completou
    else:
        still = {t.id: t for t in pending.tracks}

    counts = {"baixadas": 0, "indisponiveis": 0, "falhas": 0, "parciais": 0}
    blocos = []
    for pos, track in enumerate(pending.tracks, start=1):
        label = f"{track.numero}. {track.titulo}".strip(". ")
        remaining = still.get(track.id)
        if remaining is None:
            counts["baixadas"] += 1
            await asyncio.to_thread(
                remove_missing_placeholder, folder_now, track.titulo
            )
            status, resultado = "alterado", "baixada"
        elif remaining.situacao == "falha":
            counts["falhas"] += 1
            status, resultado = "erro", _STATUS_LABEL["falha"]
        elif remaining.situacao == "parcial":
            counts["parciais"] += 1
            status, resultado = "atencao", _STATUS_LABEL["parcial"]
        else:
            counts["indisponiveis"] += 1
            status = "atencao"
            resultado = _STATUS_LABEL.get(remaining.situacao, "pendente")
        blocos.append(
            ui.BlocoItem(
                label,
                status=status,
                detalhes=[ui.Par("Resultado", resultado)],
                indice=(pos, len(pending.tracks)),
            )
        )
    ap.emitir(ap.blocos_itens(blocos))
    linhas = [
        ui.LinhaResumo(
            "Baixadas",
            f"{counts['baixadas']}/{len(pending.tracks)}",
            "faixas pendentes que agora estão no disco",
            tom="alterado" if counts["baixadas"] else "inalterado",
        ),
        ui.LinhaResumo(
            "Seguem indisponíveis",
            str(counts["indisponiveis"]),
            tom="atencao" if counts["indisponiveis"] else "inalterado",
        ),
        ui.LinhaResumo(
            "Parciais (por completar)",
            str(counts["parciais"]),
            tom="atencao" if counts["parciais"] else "inalterado",
        ),
        ui.LinhaResumo(
            "Erros",
            str(counts["falhas"]),
            tom="erro" if counts["falhas"] else "inalterado",
        ),
        ui.LinhaResumo("Tempo total", f"{time.monotonic() - started:.1f} s"),
    ]
    ap.emitir(
        ap.resumo(
            "RESUMO DAS PENDENTES",
            linhas,
            conclusao=f"Álbum: {pending.title}.",
            status_conclusao=(
                "erro"
                if counts["falhas"]
                else "atencao"
                if counts["parciais"]
                else "alterado"
            ),
        )
    )
    return counts


async def run_retry(app: QobuzDL, root: str) -> int:
    """Executa o `retry` em `root`. Código de saída: 0 sem falhas, 1 com falhas."""
    root = os.path.expanduser(root)
    if not os.path.isdir(root):
        ui.error(f"Pasta não encontrada: {root}")
        return 1
    albums = await asyncio.to_thread(find_pending, root)
    if not albums:
        ui.ok("Nenhuma faixa pendente encontrada nesta pasta.")
        return 0
    total_falhas = 0
    for pending in albums:
        counts = await retry_album_folder(app, pending)
        total_falhas += counts["falhas"] + counts.get("parciais", 0)
    return 1 if total_falhas else 0
