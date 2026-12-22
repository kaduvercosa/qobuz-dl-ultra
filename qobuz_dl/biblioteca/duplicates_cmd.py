# ==============================================================================
# duplicates_cmd.py
# ------------------------------------------------------------------------------
# Comando `qobuz-dl duplicates [PASTA]`: acha faixas repetidas e, se pedido, tira
# as sobras do caminho SEM apagar nada.
#
#   duplicates [PASTA]             só lista os grupos e qual cópia ficaria
#   duplicates [PASTA] --mover     move as sobras para PASTA/_duplicatas/
#   duplicates [PASTA] --desfazer  devolve ao lugar o que o último --mover tirou
#   duplicates [PASTA] --por-isrc  também junta o que tem o MESMO ISRC (a mesma
#                                  gravação em lançamentos diferentes)
#   duplicates [PASTA] --versoes   só INFORMA a mesma música em versões diferentes
#                                  (remaster, ao vivo, deluxe...); nunca move
#
# A detecção é a de `sync.find_duplicate_tracks` (MD5 do áudio FLAC, ID/ISRC,
# metadados). Este módulo só decide QUAL cópia fica e cuida da movimentação.
# `--por-isrc` e `--versoes` vêm de `identidade.py` (níveis de certeza).
# Nada é apagado: o diário `_duplicatas/.movidos.json` registra origem e destino
# de cada arquivo, e `--desfazer` usa esse diário.
#
# Qual cópia fica (nesta ordem): FLAC antes de outros formatos; maior arquivo;
# caminho mais curto; ordem alfabética (para o resultado ser sempre o mesmo).
#
# ONDE PROCURAR:
#   - regra de escolha da cópia   -> `escolher_copia`
#   - movimentação e diário       -> `mover_sobras`, `desfazer_movimentos`
#   - `--historico` (faixas baixadas mais de uma vez) -> `_mostrar_historico`
# ==============================================================================

from __future__ import annotations

import json
import os
import shutil
from typing import Any, Awaitable, Callable, Optional

from qobuz_dl import historico, identidade, ui
from qobuz_dl.downloads.fileio import replace_atomic

PASTA_SOBRAS = "_duplicatas"
DIARIO = ".movidos.json"
_LISTA_MAX = 10


def _chave_de_escolha(caminho: str) -> tuple[int, int, int, str]:
    ext = os.path.splitext(caminho)[1].lower()
    try:
        tamanho = os.path.getsize(caminho)
    except OSError:
        tamanho = 0
    return (0 if ext == ".flac" else 1, -tamanho, len(caminho), caminho)


def escolher_copia(caminhos: list[str]) -> tuple[str, list[str]]:
    """Devolve ``(copia_que_fica, sobras)`` de um grupo de arquivos repetidos."""
    ordenados = sorted(caminhos, key=_chave_de_escolha)
    return ordenados[0], ordenados[1:]


def planejar(grupos: dict[str, list[str]]) -> list[tuple[str, list[str]]]:
    """Uma entrada ``(fica, sobras)`` por grupo, em ordem estável."""
    plano = [escolher_copia(caminhos) for caminhos in grupos.values()]
    return sorted(plano, key=lambda item: item[0])


def _destino_livre(pasta: str, nome: str) -> str:
    base, ext = os.path.splitext(nome)
    candidato = os.path.join(pasta, nome)
    n = 2
    while os.path.exists(candidato):
        candidato = os.path.join(pasta, f"{base} ({n}){ext}")
        n += 1
    return candidato


def _caminho_diario(diretorio: str) -> str:
    return os.path.join(diretorio, PASTA_SOBRAS, DIARIO)


def _ler_diario(diretorio: str) -> list[dict[str, str]]:
    try:
        with open(_caminho_diario(diretorio), encoding="utf-8") as arquivo:
            dados = json.load(arquivo)
    except (OSError, ValueError):
        return []
    return dados if isinstance(dados, list) else []


def _gravar_diario(diretorio: str, itens: list[dict[str, str]]) -> None:
    caminho = _caminho_diario(diretorio)
    if not itens:
        try:
            os.unlink(caminho)
        except FileNotFoundError:
            # Já não existe: é o estado que queríamos.
            pass
        return
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    temporario = caminho + ".tmp"
    with open(temporario, "w", encoding="utf-8") as arquivo:
        json.dump(itens, arquivo, ensure_ascii=False, indent=2)
    replace_atomic(temporario, caminho)


def mover_sobras(
    diretorio: str, plano: list[tuple[str, list[str]]]
) -> tuple[int, list[str]]:
    """Move as sobras para ``diretorio/_duplicatas``; devolve ``(movidos, erros)``."""
    pasta = os.path.join(diretorio, PASTA_SOBRAS)
    os.makedirs(pasta, exist_ok=True)
    diario = _ler_diario(diretorio)
    movidos = 0
    erros: list[str] = []
    try:
        for fica, sobras in plano:
            for origem in sobras:
                destino = _destino_livre(pasta, os.path.basename(origem))
                try:
                    shutil.move(origem, destino)
                except OSError as erro:
                    erros.append(f"{origem}: {erro}")
                    continue
                diario.append({"origem": origem, "destino": destino, "fica": fica})
                movidos += 1
    finally:
        # Grava mesmo se algo estourar no meio: o que já saiu precisa ser desfazível.
        _gravar_diario(diretorio, diario)
    return movidos, erros


def desfazer_movimentos(diretorio: str) -> tuple[int, list[str]]:
    """Devolve ao lugar original o que ``mover_sobras`` tirou; ``(devolvidos, avisos)``."""
    diario = _ler_diario(diretorio)
    devolvidos = 0
    avisos: list[str] = []
    restantes: list[dict[str, str]] = []
    for item in diario:
        origem, destino = item.get("origem", ""), item.get("destino", "")
        if not os.path.exists(destino):
            avisos.append(f"já não está em _duplicatas: {os.path.basename(destino)}")
            continue
        if os.path.exists(origem):
            avisos.append(f"o lugar original está ocupado: {origem}")
            restantes.append(item)
            continue
        try:
            os.makedirs(os.path.dirname(origem), exist_ok=True)
            shutil.move(destino, origem)
        except OSError as erro:
            avisos.append(f"{origem}: {erro}")
            restantes.append(item)
            continue
        devolvidos += 1
    _gravar_diario(diretorio, restantes)
    if not restantes:
        try:
            os.rmdir(os.path.join(diretorio, PASTA_SOBRAS))
        except OSError:
            # Pasta não vazia (sobrou algo do usuário): deixa como está.
            pass
    return devolvidos, avisos


def _painel_plano(plano: list[tuple[str, list[str]]], diretorio: str) -> None:
    """Painel de resumo + um bloco por grupo (desenho único, sem duplicar)."""
    sobras = sum(len(s) for _f, s in plano)
    ap = ui.apresentacao()
    ap.emitir(
        ap.painel(
            "FAIXAS DUPLICADAS",
            pares=[
                ui.Par("Pasta", diretorio),
                ui.Par("Grupos", len(plano)),
                ui.Par("Cópias a mais", sobras),
            ],
        )
    )
    blocos = [
        ui.BlocoItem(
            os.path.basename(fica),
            status="atencao",
            detalhes=[ui.Par("Fica", os.path.relpath(fica, diretorio))]
            + [
                ui.Par("Sobra", os.path.relpath(caminho, diretorio))
                for caminho in outras
            ],
            indice=(n, len(plano)),
        )
        for n, (fica, outras) in enumerate(plano[:_LISTA_MAX], start=1)
    ]
    if blocos:
        ui.emit("")
        ap.emitir(ap.blocos_itens(blocos))
    if len(plano) > _LISTA_MAX:
        ui.emit("")
        ap.emitir(ap.texto(f"… e mais {len(plano) - _LISTA_MAX} grupo(s).", recuo=3))


def _duracao(segundos: float) -> str:
    total = int(round(segundos or 0))
    return f"{total // 60}:{total % 60:02d}" if total else "--:--"


async def _buscar_grupos(
    args: Any,
    diretorio: str,
    buscar: Callable[[str], Awaitable[dict[str, list[str]]]],
    leitor: Optional[Callable[[str], Any]],
) -> dict[str, list[str]]:
    """Grupos de duplicatas; com --por-isrc junta também os de mesmo ISRC.

    Um arquivo fica em um grupo só: se o MD5 e o ISRC apontam para os mesmos
    arquivos, o resultado é um grupo, não dois.
    """
    grupos = await buscar(diretorio)
    if not getattr(args, "por_isrc", False):
        return grupos
    leituras = await identidade.ler_pasta(diretorio, leitor or identidade.ler_faixa)
    return identidade.unir_grupos(grupos, identidade.agrupar_por_isrc(leituras))


def _linha_versao(v: dict[str, Any]) -> str:
    marcas = ", ".join(v["qualificadores"]) or "original/sem marca"
    return (
        f"{_cortar(v['titulo'], 40)} [{marcas}] · {v['isrc'] or 'sem ISRC'} · "
        f"{_duracao(v['duracao_s'])} · {len(v['arquivos'])} arquivo(s)"
    )


def _painel_versoes(diretorio: str, grupos: list[dict[str, Any]]) -> None:
    ap = ui.apresentacao()
    linhas: list = []
    if not grupos:
        linhas.append("[+] Nenhuma música aparece em versões diferentes.")
    ap.emitir(
        ap.painel(
            "MESMA MÚSICA, VERSÕES DIFERENTES",
            pares=[
                ui.Par("Pasta", diretorio),
                ui.Par("Músicas com mais de uma versão", len(grupos)),
            ],
            linhas=linhas,
        )
    )
    blocos = [
        ui.BlocoItem(
            _cortar(grupo["obra"], 60),
            status="info",
            detalhes=[_linha_versao(v) for v in grupo["versoes"]],
            indice=(n, len(grupos)),
        )
        for n, grupo in enumerate(grupos[:_LISTA_MAX], start=1)
    ]
    if blocos:
        ui.emit("")
        ap.emitir(ap.blocos_itens(blocos))
    if len(grupos) > _LISTA_MAX:
        ui.emit("")
        ap.emitir(ap.texto(f"… e mais {len(grupos) - _LISTA_MAX} música(s).", recuo=3))
    if grupos:
        ui.emit("")
        ap.emitir(ap.texto("Só informativo: versões diferentes nunca são movidas."))


async def _mostrar_versoes(
    diretorio: str, como_json: bool, leitor: Optional[Callable[[str], Any]]
) -> int:
    """`--versoes`: a mesma música em gravações diferentes. Só informa."""
    if not os.path.isdir(diretorio):
        ui.error(f"Pasta não encontrada: {diretorio}")
        return 1
    leituras = await identidade.ler_pasta(diretorio, leitor or identidade.ler_faixa)
    grupos = identidade.agrupar_versoes(leituras)
    if como_json:
        ui.emit_json(grupos)
        return 0
    _painel_versoes(diretorio, grupos)
    return 0


async def _modo_informativo(
    args: Any,
    directory: str,
    db_path: Optional[str],
    leitor: Optional[Callable[[str], Any]],
) -> Optional[int]:
    """Os modos que só mostram informação (--historico, --versoes), ou None."""
    como_json = bool(getattr(args, "json", False))
    if getattr(args, "historico", False):
        return _mostrar_historico(db_path, como_json)
    if getattr(args, "versoes", False):
        pasta = os.path.abspath(os.path.expanduser(directory))
        return await _mostrar_versoes(pasta, como_json, leitor)
    return None


def _cortar(texto: str, largura: int) -> str:
    """Corta com reticências para caber em `largura` colunas."""
    texto = " ".join(str(texto).split())
    return texto if len(texto) <= largura else texto[: largura - 1].rstrip() + "…"


def _mostrar_historico(db_path: Optional[str], como_json: bool) -> int:
    """`duplicates --historico`: faixas baixadas mais de uma vez e ISRC repetido."""
    if not db_path:
        ui.error("Banco de downloads não encontrado.")
        return 1
    itens = historico.repetidas(db_path, _LISTA_MAX)
    total = historico.total_de_repetidas(db_path)
    mesmo_isrc = historico.isrc_com_ids_diferentes(db_path)

    if como_json:
        ui.emit_json(
            {
                "repetidas": [
                    {
                        "id": i.track_id,
                        "titulo": i.titulo,
                        "artista": i.artista,
                        "vezes": i.vezes,
                        "ultima": i.ultima,
                    }
                    for i in itens
                ],
                "total_repetidas": total,
                "isrc_com_ids_diferentes": mesmo_isrc,
            }
        )
        return 0

    ap = ui.apresentacao()
    linhas: list = []
    if not historico.tem_historico(db_path):
        linhas.append("[i] Ainda não há histórico: ele é gravado a cada download.")
    elif not total:
        linhas.append("[+] Nenhuma faixa foi baixada mais de uma vez.")
    ap.emitir(
        ap.painel(
            "HISTÓRICO DE FAIXAS",
            pares=[
                ui.Par("Baixadas mais de uma vez", total),
                ui.Par("ISRC igual, ID diferente", mesmo_isrc),
            ],
            linhas=linhas,
        )
    )
    if itens:
        ui.emit("")
        ap.emitir(
            ap.titulo_secao("Faixas repetidas"),
            ap.pares(
                [
                    ui.Par(
                        _cortar(i.titulo or i.track_id, 30),
                        f"{i.vezes}x",
                        f"última em {historico.dia_e_mes(i.ultima)}",
                    )
                    for i in itens
                ]
            ),
        )
        if total > len(itens):
            ui.emit("")
            ap.emitir(ap.texto(f"… e mais {total - len(itens)} faixa(s).", recuo=3))
    return 0


async def cmd_duplicates(
    args: Any,
    *,
    directory: str,
    buscar: Optional[Callable[[str], Awaitable[dict[str, list[str]]]]] = None,
    db_path: Optional[str] = None,
    leitor: Optional[Callable[[str], Any]] = None,
) -> int:
    """Executa ``duplicates``; devolve o código de saída (0 ok, 1 erro parcial)."""
    informativo = await _modo_informativo(args, directory, db_path, leitor)
    if informativo is not None:
        return informativo

    diretorio = os.path.abspath(os.path.expanduser(directory))
    if not os.path.isdir(diretorio):
        ui.error(f"Pasta não encontrada: {diretorio}")
        return 1

    if getattr(args, "desfazer", False):
        devolvidos, avisos = desfazer_movimentos(diretorio)
        painel = ui.Painel("DUPLICATAS DEVOLVIDAS")
        painel.kv("Arquivos devolvidos", str(devolvidos))
        for aviso in avisos:
            painel.warn(aviso)
        painel.emit()
        return 1 if avisos else 0

    if buscar is None:
        from qobuz_dl.sync import find_duplicate_tracks

        buscar = find_duplicate_tracks

    grupos = await _buscar_grupos(args, diretorio, buscar, leitor)
    if not grupos:
        ui.Painel("FAIXAS DUPLICADAS").kv("Pasta", diretorio).ok(
            "Nenhuma duplicata encontrada."
        ).emit()
        return 0

    plano = planejar(grupos)
    como_json = bool(getattr(args, "json", False))
    if como_json:
        ui.emit_json([{"fica": fica, "sobras": sobras} for fica, sobras in plano])
    else:
        _painel_plano(plano, diretorio)

    if not getattr(args, "mover", False):
        if not como_json:
            ap = ui.apresentacao()
            ui.emit("")
            ap.emitir(
                ap.texto("Nada foi alterado."),
                ap.comando_sugerido(
                    "qobuz-dl duplicates --mover",
                    rotulo="Para tirar as sobras do caminho",
                ),
            )
        return 0

    movidos, erros = mover_sobras(diretorio, plano)
    ap = ui.apresentacao()
    ui.emit("")
    ap.emitir(
        ap.painel(
            "SOBRAS MOVIDAS",
            pares=[
                ui.Par("Movidas", movidos),
                ui.Par("Para", os.path.join(diretorio, PASTA_SOBRAS)),
                ui.Par("Erros", len(erros)),
            ],
            linhas=[f"[!] {erro}" for erro in erros[:_LISTA_MAX]],
        ),
        ap.comando_sugerido(
            "qobuz-dl duplicates --desfazer", rotulo="Para devolver tudo"
        ),
    )
    return 1 if erros else 0


def pasta_alvo(args: Any, padrao: str) -> Optional[str]:
    """Pasta pedida na linha de comando ou, se não houve, a do config.ini."""
    return getattr(args, "DIR", None) or padrao
