# MÓDULO: apple_memoria.py
# DESCRIÇÃO: diário de erros da busca de capa Apple/iTunes. Toda vez que a prova
#   de identidade (apple_certeza.py) recusa um candidato que as regras de texto
#   tinham aceitado, isso é um ERRO que a busca teria cometido. Ele é anotado
#   aqui, com o motivo, para (1) a próxima busca do mesmo pedido pular esse
#   candidato sem refazer a conta e sem baixar a imagem de novo e (2) você poder
#   ler o que foi recusado e por quê.
# ONDE PROCURAR: arquivo `apple_cover_erros.json` na pasta de config
#   (`qobuz-dl/`, ao lado do config.ini). Para esquecer um erro, apague a
#   entrada ou o arquivo. `QOBUZ_DL_APPLE_COVER_ERROS=off` desliga o diário;
#   `QOBUZ_DL_APPLE_COVER_ERROS=/caminho/arquivo.json` troca o local.
#
# Só biblioteca padrão e `fileio` (gravação atômica). Nunca levanta exceção: o
# diário é ajuda, nunca pode derrubar uma busca de capa. As funções são
# síncronas: quem as chama de dentro de `async def` usa `asyncio.to_thread`.

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from qobuz_dl import apple_cover as _ac
from qobuz_dl.fileio import atomic_write_json

logger = logging.getLogger(__name__)

ARQUIVO = "apple_cover_erros.json"
ENV_ARQUIVO = "QOBUZ_DL_APPLE_COVER_ERROS"
VALIDADE_DIAS = 365
MAX_ENTRADAS = 5000
FORMATO = 1

_trava = threading.Lock()


def caminho() -> Optional[str]:
    """Onde o diário mora; None quando está desligado."""
    valor = os.environ.get(ENV_ARQUIVO)
    if valor is not None:
        valor = valor.strip()
        if valor.lower() in ("off", "0", "none", "nao", "não", "desligado"):
            return None
        if valor:
            return valor
    try:
        from qobuz_dl.utils import (
            get_config_paths,
        )  # import tardio: utils importa apple_cover

        return os.path.join(get_config_paths()["config_path"], ARQUIVO)
    except Exception as exc:
        logger.debug("Diário de capas sem pasta de config: %s", exc)
        return None


def chave(upc: Any, artista: Any, album: Any, faixa: Any) -> str:
    """Identifica o PEDIDO (o que a Qobuz tem), não o candidato da Apple."""
    base = "|".join(
        (
            _ac.extrair_essencia(str(artista or "")),
            _ac.titulo_album_comparavel(str(album or "")),
            _ac.extrair_titulo_comparavel(str(faixa or "")),
            str(upc or "").strip().lstrip("0"),
        )
    )
    return hashlib.sha1(base.encode("utf-8")).hexdigest()[:16]


def id_candidato(resultado: dict) -> str:
    """Identifica o candidato da Apple (álbum + faixa, ou a URL da arte)."""
    partes = []
    if resultado.get("collectionId"):
        partes.append(f"c{resultado['collectionId']}")
    if resultado.get("trackId"):
        partes.append(f"t{resultado['trackId']}")
    return "".join(partes) or str(resultado.get("artworkUrl100") or "?")


def _agora() -> datetime:
    return datetime.now(timezone.utc)


def _ler(arquivo: str) -> dict:
    """Lê o diário. Arquivo ilegível é guardado como .corrompido e ignorado."""
    try:
        with open(arquivo, encoding="utf-8") as f:
            dados = json.load(f)
        if isinstance(dados, dict) and isinstance(dados.get("erros"), dict):
            return dados
    except FileNotFoundError:
        return {"formato": FORMATO, "erros": {}}
    except (OSError, ValueError) as exc:
        logger.debug("Diário de capas ilegível (%s): %s", arquivo, exc)
    try:
        os.replace(arquivo, arquivo + ".corrompido")
    except OSError as exc:
        logger.debug("Não consegui separar o diário corrompido: %s", exc)
    return {"formato": FORMATO, "erros": {}}


def _vale(entrada: Any, regra_atual: int) -> bool:
    if not isinstance(entrada, dict) or entrada.get("regra") != regra_atual:
        return False
    try:
        quando = datetime.strptime(
            str(entrada.get("ultima_vez")), "%Y-%m-%d %H:%M:%S"
        ).replace(tzinfo=timezone.utc)
    except ValueError:
        return False
    return _agora() - quando <= timedelta(days=VALIDADE_DIAS)


def erros_do_pedido(chave_pedido: str) -> dict[str, dict]:
    """Candidatos já recusados para este pedido: {id do candidato: entrada}."""
    from qobuz_dl.apple_certeza import REGRA_VERSAO

    arquivo = caminho()
    if not arquivo or not chave_pedido:
        return {}
    try:
        with _trava:
            dados = _ler(arquivo)
        erros = dados["erros"].get(chave_pedido) or {}
        return {
            cid: entrada
            for cid, entrada in erros.items()
            if _vale(entrada, REGRA_VERSAO)
        }
    except Exception as exc:
        logger.debug("Falha ao consultar o diário de capas: %s", exc)
        return {}


def anotar(entradas: list[dict]) -> int:
    """Grava erros novos (ou soma `vezes` nos já anotados). Devolve quantos.

    Cada entrada: chave, candidato, tipo, motivo, pedido, achado.
    """
    from qobuz_dl.apple_certeza import REGRA_VERSAO

    arquivo = caminho()
    if not arquivo or not entradas:
        return 0
    try:
        agora = _agora().strftime("%Y-%m-%d %H:%M:%S")
        with _trava:
            dados = _ler(arquivo)
            erros = dados["erros"]
            for e in entradas:
                grupo = erros.setdefault(e["chave"], {})
                atual = grupo.get(e["candidato"])
                if not _vale(atual, REGRA_VERSAO):
                    atual = {
                        "primeira_vez": agora,
                        "vezes": 0,
                    }
                atual.update(
                    {
                        "tipo": e.get("tipo", ""),
                        "motivo": e.get("motivo", ""),
                        "pedido": e.get("pedido", ""),
                        "achado": e.get("achado", ""),
                        "regra": REGRA_VERSAO,
                        "ultima_vez": agora,
                    }
                )
                atual["vezes"] = int(atual.get("vezes", 0)) + 1
                grupo[e["candidato"]] = atual
            _aparar(erros)
            dados["formato"] = FORMATO
            os.makedirs(os.path.dirname(arquivo) or ".", exist_ok=True)
            atomic_write_json(arquivo, dados)
        return len(entradas)
    except Exception as exc:
        logger.debug("Falha ao anotar erro de capa Apple: %s", exc)
        return 0


def _aparar(erros: dict) -> None:
    """Mantém no máximo MAX_ENTRADAS, descartando as mais antigas."""
    todas = [
        (entrada.get("ultima_vez", ""), pedido, cid)
        for pedido, grupo in erros.items()
        for cid, entrada in grupo.items()
    ]
    excesso = len(todas) - MAX_ENTRADAS
    if excesso <= 0:
        return
    for _quando, pedido, cid in sorted(todas)[:excesso]:
        erros[pedido].pop(cid, None)
        if not erros[pedido]:
            erros.pop(pedido, None)


def listar() -> list[dict]:
    """Todas as anotações em lista plana (mais recentes primeiro), para ler/exibir."""
    arquivo = caminho()
    if not arquivo:
        return []
    try:
        with _trava:
            dados = _ler(arquivo)
        linhas = [
            {"pedido_id": pedido, "candidato": cid, **entrada}
            for pedido, grupo in dados["erros"].items()
            for cid, entrada in grupo.items()
            if isinstance(entrada, dict)
        ]
        return sorted(linhas, key=lambda x: x.get("ultima_vez", ""), reverse=True)
    except Exception as exc:
        logger.debug("Falha ao listar o diário de capas: %s", exc)
        return []
