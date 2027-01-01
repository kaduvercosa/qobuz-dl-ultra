# ==============================================================================
# MÓDULO: fila.py (QOBUZ-DL-ULTRA)
# DESCRIÇÃO: Fila única compartilhada de links (Qobuz + Tidal) do Atalho.
#
# Por que existe
#   O iOS só roda UM "Execute Long Command" por vez; uma segunda chamada falha
#   na hora. Para acrescentar links com um download em andamento, um Atalho
#   rápido ("Execute Command") grava o link na fila e o Long Command em
#   andamento o encontra sozinho.
#
#     adicionar (rápido):  python3 -m qobuz_dl.fila adicionar "LINK"
#     baixar (Long):       qobuz-dl dl --atalho @fila
#     baixar (no a-Shell): qobuz-dl fila baixar      (ou: qobuz-dl dl @fila)
#     retry (Long):        qobuz-dl retry --atalho  (ou: qobuz-dl fila retry)
#
#   `retry` baixa de novo só o que faltou/falhou (itens `.falhou`, na
#   ordem original, um por vez, delegando ao dono/perfil do item);
#   pendentes intocados, prontas puladas pelo já-existe do dono,
#   completou sai da fila, faltou continua falho com falta/motivo real
#   e tentativas+1. `repetir` continua só devolvendo p/ pendente.
#
#   `@fila` pode vir junto de links normais: `dl --atalho LINK1 @fila`.
#
#   O mesmo conjunto de ações existe como subcomando do programa:
#   `qobuz-dl fila adicionar|listar|nome|repetir|retry|limpar|baixar|remover`
#   (`executar` daqui cuida das sem login; o `baixar` roda pelo `dl @fila`).
#   É a MESMA fila do tidal-dl-ultra e do `udl`: qualquer porta aceita link
#   dos dois serviços, listar/repetir/limpar/remover enxergam os mesmos
#   itens e quem baixa esvazia tudo -- link do Qobuz nativamente, link do
#   Tidal delegando ao programa dono, na ordem global de chegada.
#   Perfil não cria fila separada: `--perfil NOME` grava o perfil no item e
#   a delegação (ou o download nativo de outro perfil) usa esse perfil.
#
# Como a fila é guardada (sem trava, sem banco)
#   Pasta compartilhada do ultra-core (`<config ultra-dl>/fila`;
#   `ULTRA_DL_FILA_DIR` muda o lugar p/ os três, e as variáveis antigas
#   `QOBUZ_DL_FILA_DIR`/`TIDAL_DL_FILA_DIR` apontam p/ o mesmo lugar),
#   um arquivo por link:
#     <instante>-<id>.link        pendente
#     <instante>-<id>.andamento   sendo baixado agora
#     <instante>-<id>.falhou      não baixou (volta com `repetir`)
#   Criar e renomear arquivo é atômico: dois Atalhos nunca se atrapalham, e a
#   ordem é a do nome do arquivo (instante em nanossegundos).
#
# "Está rodando?"
#   O consumidor atualiza o arquivo `ativo` a cada poucos segundos. Quem
#   adiciona lê a idade dele (até 30 s = rodando). Se o iPhone matar o comando,
#   a marca expira sozinha e a fila volta a ser considerada parada.
#
# O consumidor termina quando a fila esvazia. Esperar parado por novos links
# não vale a pena: sem progresso, o iOS pode cancelar o Long Command.
#
# Este módulo não importa nada pesado (rodar `adicionar` tem que ser rápido).
# ==============================================================================

from __future__ import annotations

import argparse
import asyncio
import configparser
import functools
import importlib
import importlib.util
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Iterable

from qobuz_dl.auxiliares.executores import thread_isolada

logger = logging.getLogger(__name__)

TOKEN = "@fila"  # no lugar de um link: "esvazie a fila"

SUFIXO_PENDENTE = ".link"
SUFIXO_ANDAMENTO = ".andamento"
SUFIXO_FALHOU = ".falhou"
ARQUIVO_ATIVO = "ativo"

ATIVO_VALIDADE_S = 30.0  # idade máxima da marca para "está rodando"
ARQUIVO_ANDAMENTO = "andamento.json"
ANDAMENTO_VALIDADE_S = 30.0  # o andamento é regravado a cada ~2 s; mais velho = parado
BATIMENTO_S = 5.0  # de quanto em quanto tempo o consumidor renova a marca

# Mesma regra de `utils.get_url_info`, mas exigindo http(s): arquivo local ou
# texto solto não entra na fila.
_LINK = re.compile(
    r"^https?://(?:w{3}|open|play)\.qobuz\.com"
    r"(?:/[a-z]{2}-[a-z]{2})?/(album|artist|track|playlist|label)"
    r"(?:/[-\w]+)?/(\w+)",
    re.IGNORECASE,
)
_TIPOS = {
    "album": "Álbum",
    "artist": "Artista",
    "track": "Faixa",
    "playlist": "Playlist",
    "label": "Gravadora",
    "video": "Vídeo",
}
# Link do Tidal: mesma regra do tidal-dl-ultra (`tidal_dl.fila`), para a
# fila única aceitar os dois serviços em qualquer porta. Em
# /album/123/track/456 o alvo é a faixa (o último segmento manda).
_LINK_TIDAL = re.compile(
    r"^(?:https?://(?:www\.|listen\.)?tidal\.com/(?:browse/)?"
    r"(?:album/\d+/)?|tidal://)"
    r"(album|track|playlist|artist|video)/([0-9A-Za-z-]+)",
    re.IGNORECASE,
)
PROGRAMA_LOCAL = "qobuz"
PROGRAMAS = ("qobuz", "tidal")
ENV_FILA_DIR = "ULTRA_DL_FILA_DIR"
ENVS_FILA_ANTIGAS = ("QOBUZ_DL_FILA_DIR", "TIDAL_DL_FILA_DIR")
ENV_SESSAO = "ULTRA_DL_FILA_SESSAO"
ENV_POSICAO = "ULTRA_DL_FILA_POSICAO"
ENV_EXECUTADOS = "ULTRA_DL_FILA_EXECUTADOS"  # posição na rodada executada
ENV_MODO = "ULTRA_DL_FILA_MODO"  # "retry": posição é entre os falhos
MODO_RETRY = "retry"
SEM_FALHA = "Nenhuma falha para repetir."  # retry sem falho: texto, código 0
TITULO_MAX = 32  # banner do iOS: toda tela do retry cabe em 32
ENV_RESULTADO = "ULTRA_DL_FILA_RESULTADO"
# Anel cumulativo da rodada: base (feito/total em unidades do anel) que o
# consumidor passa ao delegado p/ o `progress` dele continuar de onde a
# rodada parou -- o a-Shell guarda o maior `done` da sessão e rejeita um
# menor, então link novo nunca pode zerar o anel (20000/20000 e depois um
# álbum de 17 faixas em 17000 nunca avançava: timeout do iOS).
ENV_ANEL = "ULTRA_DL_FILA_ANEL"
ENV_ANEL_ESCALA = "ULTRA_DL_FILA_ANEL_ESCALA"
# Token do dono da marca `ativo`: só quem reservou renova/apaga a marca;
# o delegado recebe o token do consumidor p/ renovar a mesma marca.
ENV_TOKEN_ATIVO = "ULTRA_DL_FILA_TOKEN_ATIVO"
_PERFIL_VALIDO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")
_PERFIL_RESERVADO = {"con", "prn", "aux", "nul"}


def _com_retry_windows(operacao: Callable[[], Any]) -> Any:
    """Repete rename/replace/remove sob WinError 5/32/33 (arquivo em uso).

    No Windows, outro comando lendo a fila segura o arquivo e a renomeação
    falha na hora; no POSIX/iOS a primeira tentativa já decide.
    """
    for tentativa in range(50):
        try:
            return operacao()
        except OSError as exc:
            if (
                os.name != "nt"
                or getattr(exc, "winerror", None) not in {5, 32, 33}
                or tentativa == 49
            ):
                raise
            from qobuz_dl.auxiliares.demora import vigia_padrao, vigiar

            with vigiar(
                "aguardando a fila liberar",
                motivo="trava",
                tentativa=tentativa + 1,
                total_tentativas=50,
            ):
                vigia_padrao().dormir_sync(min(0.01 * (tentativa + 1), 0.1))


class FilaOcupada(RuntimeError):
    """Já existe um consumidor da fila rodando (marca `ativo` recente)."""


def chave_do_link(link: str) -> tuple[str, str] | None:
    """(tipo, id) do link do Qobuz, ou None se não for um link do Qobuz."""
    achado = _LINK.match(str(link).strip())
    if achado is None:
        return None
    return achado.group(1).lower(), achado.group(2)


def chave_tidal(link: str) -> tuple[str, str] | None:
    """(tipo, id) do link do Tidal, ou None (só playlist tem id não numérico)."""
    achado = _LINK_TIDAL.match(str(link).strip())
    if achado is None:
        return None
    tipo, ident = achado.group(1).lower(), achado.group(2)
    if tipo != "playlist" and not ident.isdigit():
        return None
    return tipo, ident


_FONTE_QOBUZ_RELATIVA = re.compile(
    r"^/(?:[a-z]{2}-[a-z]{2}/)?(album|artist|track|playlist|label)"
    r"(?:/[-\w]+)?/(\w+)$",
    re.IGNORECASE,
)


def _eh_fonte_qobuz_relativa(fonte: str) -> bool:
    """`/us-en/artist/-/4242`: formato que o `dl` nativo aceita.

    Só p/ fonte inicial de `dl ... @fila`/`fila baixar LINK`; o
    `fila adicionar` continua exigindo URL completa com domínio.
    """
    return _FONTE_QOBUZ_RELATIVA.match(str(fonte).strip()) is not None


def _dono_fonte_inicial(fonte: str) -> str:
    """Dono de uma fonte inicial de `dl LINK @fila`/`fila baixar LINK`.

    Link reconhecido: o dono dele. Fonte nativa sem domínio (relativa
    do Qobuz ou arquivo de lista): Qobuz. O resto (ex.: mix do Tidal)
    fica sem dono — nunca vira Qobuz por padrão no resumo/retry.
    """
    programa = programa_do_link(fonte)
    if programa:
        return programa
    if _eh_fonte_qobuz_relativa(fonte) or os.path.isfile(str(fonte).strip()):
        return PROGRAMA_LOCAL
    return ""


def chave_geral(link: str) -> tuple[str, str, str] | None:
    """(programa, tipo, id) de um link Qobuz ou Tidal; None se de nenhum.

    Texto com espaço/quebra de linha nunca é link: sem isso, texto de
    terceiros colado como "link" injetaria linhas de metadado
    (`flags:`/`perfil:`) no arquivo do item.
    """
    if any(c.isspace() for c in str(link).strip()):
        return None
    chave = chave_do_link(link)
    if chave is not None:
        return (PROGRAMA_LOCAL, chave[0], chave[1])
    chave = chave_tidal(link)
    if chave is not None:
        return ("tidal", chave[0], chave[1])
    return None


def programa_do_link(link: str) -> str:
    """``qobuz``/``tidal`` (dono do link) ou ``""`` se não reconhecido."""
    chave = chave_geral(link)
    return chave[0] if chave else ""


def perfil_valido(nome: object) -> str:
    """Nome de perfil limpo (``""`` = padrão); levanta ValueError se inválido.

    Mesma regra de `configuracao/perfil.py`, sem importar o programa: o
    perfil gravado no item vai para a linha de comando do programa dono,
    então nome estranho não entra na fila.
    """
    texto = str(nome or "").strip()
    if texto.lower() in ("", "padrao", "padrão", "default"):
        return ""
    if (
        not _PERFIL_VALIDO.match(texto)
        or texto.endswith(".")
        or texto.split(".")[0].lower() in _PERFIL_RESERVADO
    ):
        raise ValueError(f"nome de perfil inválido: {texto!r}")
    return texto


def perfil_ambiente(programa: str = PROGRAMA_LOCAL) -> str:
    """Perfil em vigor p/ gravar no item (env do dono; inválido = padrão)."""
    env = "QOBUZ_DL_PROFILE" if programa == "qobuz" else "TIDAL_DL_PROFILE"
    try:
        return perfil_valido(os.environ.get(env, ""))
    except ValueError:
        return ""


def posicao_sessao(ambiente: Any = None) -> tuple[int, int] | None:
    """(i, N) da sessão externa delegada (`ULTRA_DL_FILA_POSICAO=i/N`)."""
    amb = os.environ if ambiente is None else ambiente
    if str(amb.get(ENV_SESSAO, "")).strip() not in ("1", "true", "sim"):
        return None
    bruto = str(amb.get(ENV_POSICAO, "")).strip()
    achado = re.fullmatch(r"(\d+)/(\d+)", bruto)
    if achado is None:
        return (1, 1)
    indice, total = int(achado.group(1)), int(achado.group(2))
    return (max(1, indice), max(1, total, indice))


def base_anel_ambiente(ambiente: Any = None) -> tuple[int, int]:
    """Base cumulativa do anel da sessão externa (`ULTRA_DL_FILA_ANEL=n/m`).

    Sem sessão/base válida devolve ``(0, 0)``: anel novo, como antes.
    """
    amb = os.environ if ambiente is None else ambiente
    if str(amb.get(ENV_SESSAO, "")).strip() not in ("1", "true", "sim"):
        return (0, 0)
    achado = re.fullmatch(r"(\d+)/(\d+)", str(amb.get(ENV_ANEL, "")).strip())
    if achado is None:
        return (0, 0)
    feito, total = int(achado.group(1)), int(achado.group(2))
    return (feito, max(total, feito))


def escala_anel_ambiente(ambiente: Any = None) -> int:
    """Escala do anel combinada com o consumidor (0 = usar a própria)."""
    amb = os.environ if ambiente is None else ambiente
    if str(amb.get(ENV_SESSAO, "")).strip() not in ("1", "true", "sim"):
        return 0
    bruto = str(amb.get(ENV_ANEL_ESCALA, "")).strip()
    return int(bruto) if bruto.isdigit() else 0


def link_curto(link: str, limite: int = 40) -> str:
    """`play.qobuz.com/album/123` (sem esquema/query/fragmento, cortado).

    Query pode trazer token/código: nunca vai ao resultado do Atalho.
    """
    texto = re.sub(r"^https?://", "", str(link).strip())
    texto = texto.split("?")[0].split("#")[0]
    return texto if len(texto) <= limite else texto[: limite - 1] + "…"


def rotulo_do_link(link: str) -> str:
    """`Álbum 123`: o que dá para dizer sem consultar a rede."""
    chave = chave_geral(link)
    if chave is None:
        return link_curto(link)
    return f"{_TIPOS.get(chave[1], chave[1])} {chave[2]}"


# -- nomes legíveis ----------------------------------------------------------
# O link só traz o id (`Álbum 0886446218915`). O nome e o artista vêm da API
# pública do Qobuz (só com o app_id, sem login) e ficam guardados em
# `nomes.json`, na pasta da fila, para o `listar` não repetir a consulta.
API_BASE = "https://www.qobuz.com/api.json/0.2"
APP_ID_PADRAO = "798273057"  # o mesmo de `qopy.DEFAULT_APP_ID` (sem importar o qopy)
ARQUIVO_NOMES = "nomes.json"
BUSCA_TIMEOUT_S = 4.0  # por consulta
LISTAR_ORCAMENTO_S = 8.0  # tempo total de rede do `listar` (o resto vem do cache)
_PARAMETRO_ID = {
    "album": "album_id",
    "artist": "artist_id",
    "track": "track_id",
    "playlist": "playlist_id",
    "label": "label_id",
}
_SLUG = re.compile(
    r"/(?:album|artist|track|playlist|label)/([-\w]+)/\w+", re.IGNORECASE
)
_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))")
_CONTROLE = re.compile(r"[\x00-\x1f\x7f-\x9f]+")
_SEGREDO = re.compile(
    r"(?i)[\"']?\b(user_auth_token|auth_token|access_token|token|app_id|"
    r"api_key|password|senha)\b[\"']?\s*[:=]\s*[\"']?[^\s,;}\]\"']+"
)
_URL = re.compile(r"https?://[^\s]+")


def _texto_puro(valor: object, limite: int = 200) -> str:
    """Texto de uma linha p/ Atalho/ultra-core: sem ANSI/controle/quebra."""
    texto = _CONTROLE.sub(" ", _ANSI.sub("", str(valor or "")))
    texto = " ".join(texto.split())
    return texto[:limite].rstrip() if limite > 0 else ""


def _motivo_curto(valor: object) -> str:
    """Motivo de falha curto e seguro: sem query/token/JSON/ANSI."""
    texto = _texto_puro(valor, 500)
    texto = _URL.sub(lambda achado: achado.group(0).split("?")[0].split("#")[0], texto)
    texto = _SEGREDO.sub(r"\1=…", texto)
    texto = " ".join(
        texto.replace("{", " ").replace("}", " ").replace('"', " ").split()
    )
    return texto if len(texto) <= 140 else texto[:139].rstrip() + "…"


def etiqueta_do_tipo(tipo: str, programa: str = "") -> str:
    """`[ QOBUZ · ÁLBUM ]`/`[ TIDAL · PLAYLIST ]` (programa dono + tipo)."""
    rotulo = _TIPOS.get(tipo, tipo).upper()
    if programa:
        return f"[ {programa.upper()} · {rotulo} ]"
    return f"[ {rotulo} ]"


def rotulo_com_nome(link: str, nome: str = "") -> str:
    """`[ QOBUZ · ÁLBUM ] Artista — Título`; sem nome, o id no lugar.

    Nome de link do outro serviço só vem do cache compartilhado ou do
    módulo leve do dono (ver `nomes_dos_links`); sem ele, nada é inventado:
    `[ TIDAL · ÁLBUM ] <id>`.
    """
    chave = chave_geral(link)
    if chave is None:
        return link_curto(link)
    limpo = _texto_puro(nome)
    return f"{etiqueta_do_tipo(chave[1], chave[0])} {limpo or chave[2]}"


def _corte_meio(texto: str, limite: int) -> str:
    """Corta no meio com reticências (começo e fim sobrevivem)."""
    texto = _texto_puro(texto, max(limite, len(str(texto))))
    if len(texto) <= limite:
        return texto
    if limite < 5:
        return texto[: max(limite - 1, 0)] + "…" if limite > 0 else ""
    resto = limite - 1
    esquerda = (resto + 1) // 2
    return texto[:esquerda].rstrip() + "…" + texto[-(resto - esquerda) :].lstrip()


def encurtar_nome(nome: str, limite: int = TITULO_MAX) -> str:
    """``Artista — Título`` dentro de ``limite``, orçamento dividido."""
    texto = _texto_puro(nome, max(limite, len(str(nome or ""))))
    if len(texto) <= limite:
        return texto
    artista, sep, titulo = texto.partition(" — ")
    if not sep:
        artista, sep, titulo = texto.partition(" - ")
    if not sep or not artista or not titulo:
        return _corte_meio(texto, limite)
    sobra = limite - len(" — ")
    if sobra < 2:
        return _corte_meio(texto, limite)
    limite_titulo = min(len(titulo), max((sobra * 3 + 4) // 5, sobra - len(artista)))
    limite_artista = sobra - limite_titulo
    if limite_artista > len(artista):
        limite_titulo += limite_artista - len(artista)
        limite_artista = len(artista)
    return (
        f"{_corte_meio(artista, limite_artista)} — {_corte_meio(titulo, limite_titulo)}"
    )


def titulo_retry(indice: int, total: int, nome: str = "") -> str:
    """Tela do banner: ``Retry 1/3 · KATSEYE — WILD`` (≤ 32).

    Posição entre os falhos só com mais de 1 (sem ``Retry 1/1``); sem
    nome conhecido, só a posição (nunca o ID sozinho na tela)."""
    base = f"Retry {indice}/{total}" if total > 1 else "Retry"
    limpo = _texto_puro(nome)
    if not limpo:
        return base[:TITULO_MAX]
    prefixo = f"{base} · "
    return prefixo + encurtar_nome(limpo, TITULO_MAX - len(prefixo))


def titulo_falta(quantidade: int) -> str:
    """Tela do que falta: ``Retry · falta 1 faixa`` (≤ 32)."""
    if quantidade <= 1:
        return "Retry · falta 1 faixa"
    return f"Retry · faltam {quantidade} faixas"[:TITULO_MAX]


def _inteiro_detalhe(dados: Any, chave: str) -> int:
    valor = dados.get(chave) if isinstance(dados, dict) else None
    return valor if isinstance(valor, int) and not isinstance(valor, bool) else 0


def _faltaram_dos_dados(dados: dict[str, Any]) -> list[dict[str, Any]]:
    """Faltaram normalizados: ``faltaram`` (tidal/núcleo) ou
    ``falhas_detalhe`` (qobuz), sempre {numero, titulo, motivo}."""
    for chave in ("faltaram", "falhas_detalhe"):
        bruto = dados.get(chave)
        if isinstance(bruto, list) and bruto:
            return [
                {
                    "numero": _texto_puro(f.get("numero"), 20),
                    "titulo": _texto_puro(f.get("titulo") or f.get("nome")),
                    "motivo": _motivo_curto(
                        f.get("motivo") or f.get("motivo_curto") or ""
                    ),
                }
                for f in bruto
                if isinstance(f, dict)
            ]
    return []


def detalhe_do_json(dados: Any) -> dict[str, Any]:
    """Detalhe de um item a partir do JSON interno do dono.

    Lido mesmo com código de saída 1 (parcial): nome, novas, já
    estavam (puladas), prontas/total, faltaram com motivo e o
    ``completo`` real -- 13/13 prontas sem falha é completo mesmo se
    o processo saiu 1 (o sucesso não vira falha no retry/resumo)."""
    detalhe: dict[str, Any] = {
        "nome": "",
        "tipo": "",
        "novas": 0,
        "videos": 0,
        "novas_videos": 0,
        "puladas_videos": 0,
        "ja_estavam": 0,
        "prontas": 0,
        "total": 0,
        "falhas": 0,
        "faltaram": [],
        "motivo": "",
        "completo": False,
        "login_expirado": False,
    }
    if not isinstance(dados, dict):
        return detalhe
    itens = (
        [i for i in dados.get("itens") or [] if isinstance(i, dict)]
        if isinstance(dados.get("itens"), list)
        else []
    )

    def somar(fonte: dict[str, Any]) -> None:
        # Vídeo conta separado: campo do dono ou subitem tipo vídeo.
        if str(fonte.get("tipo") or "").lower() in ("video", "vídeo"):
            detalhe["videos"] += _inteiro_detalhe(fonte, "videos") or (
                _inteiro_detalhe(fonte, "total") or _inteiro_detalhe(fonte, "faixas")
            )
            detalhe["novas_videos"] += _inteiro_detalhe(
                fonte, "novas_videos"
            ) or _inteiro_detalhe(fonte, "novas")
            detalhe["puladas_videos"] += _inteiro_detalhe(
                fonte, "puladas_videos"
            ) or _inteiro_detalhe(fonte, "puladas")
        else:
            for chave in ("videos", "novas_videos", "puladas_videos"):
                detalhe[chave] += _inteiro_detalhe(fonte, chave)
        for chave in ("novas", "prontas", "falhas"):
            detalhe[chave] += _inteiro_detalhe(fonte, chave)
        detalhe["total"] += _inteiro_detalhe(fonte, "total") or _inteiro_detalhe(
            fonte, "faixas"
        )
        detalhe["ja_estavam"] += _inteiro_detalhe(fonte, "puladas") or _inteiro_detalhe(
            fonte, "ja_estavam"
        )
        detalhe["faltaram"].extend(_faltaram_dos_dados(fonte))
        if not detalhe["motivo"]:
            detalhe["motivo"] = _motivo_curto(
                fonte.get("motivo") or fonte.get("motivo_curto") or ""
            )

    if len(itens) > 1:  # discografia/playlist de álbuns: soma, nome do 1º
        detalhe["nome"] = _texto_puro(itens[0].get("nome"))
        detalhe["tipo"] = str(itens[0].get("tipo") or "")
        for item in itens:
            somar(item)
    elif len(itens) == 1:
        detalhe["nome"] = _texto_puro(itens[0].get("nome"))
        detalhe["tipo"] = str(itens[0].get("tipo") or "")
        somar(itens[0])
    else:
        detalhe["nome"] = _texto_puro(dados.get("nome"))
        detalhe["tipo"] = str(dados.get("tipo") or "")
        somar(dados)
    if not detalhe["nome"]:
        detalhe["nome"] = _texto_puro(dados.get("nome"))
    if not detalhe["motivo"]:
        detalhe["motivo"] = _motivo_curto(
            dados.get("motivo") or dados.get("motivo_curto") or ""
        )
    if not detalhe["prontas"]:
        detalhe["prontas"] = detalhe["novas"] + detalhe["ja_estavam"]
    if not detalhe["total"] and detalhe["prontas"] and detalhe["faltaram"]:
        detalhe["total"] = detalhe["prontas"] + len(detalhe["faltaram"])
    if not detalhe["falhas"] and detalhe["faltaram"]:
        detalhe["falhas"] = len(detalhe["faltaram"])
    detalhe["completo"] = bool(
        (len(itens) <= 1 or all(i.get("ok") for i in itens))
        and not detalhe["falhas"]
        and not detalhe["faltaram"]
        and detalhe["total"]
        and detalhe["prontas"] >= detalhe["total"]
    ) or bool(
        dados.get("ok")
        and not detalhe["falhas"]
        and not detalhe["faltaram"]
        and (itens or detalhe["total"])
    )
    motivo_min = detalhe["motivo"].lower()
    detalhe["login_expirado"] = any(
        marca in motivo_min
        for marca in (
            "login expirado",
            "sessão expirada",
            "sessao expirada",
            "autenticação expirada",
            "login ausente",
            "não está logado",
            "nao esta logado",
            "não foi possível entrar",
        )
    )
    return detalhe


def motivo_do_detalhe(detalhe: dict[str, Any], programa: str = "") -> str:
    """Motivo real em pt-BR p/ o ``.falhou`` (nunca só ID/código 1)."""
    faltaram = detalhe.get("faltaram") or []
    prontas, total = int(detalhe.get("prontas") or 0), int(detalhe.get("total") or 0)
    motivo = " ".join(str(detalhe.get("motivo") or "").split())
    if detalhe.get("login_expirado"):
        base = motivo or "login expirado"
        if programa == "tidal":
            return f"{base}: rode `tidal-dl login` e depois `qobuz-dl retry`"
        if programa == "qobuz":
            return f"{base}: rode `qobuz-dl login` e depois `qobuz-dl retry`"
        return f"{base}: entre de novo no programa dono e rode `qobuz-dl retry`"
    if faltaram:
        partes = []
        if total and prontas:
            partes.append(f"parcial: {prontas}/{total} faixas prontas")
        elif prontas:
            partes.append(f"parcial: {prontas} faixa(s) pronta(s)")
        primeira = faltaram[0] if isinstance(faltaram[0], dict) else {}
        numero = str(primeira.get("numero") or "").strip()
        titulo_faixa = str(primeira.get("titulo") or primeira.get("nome") or "").strip()
        rotulo = f"{numero.zfill(2)} {titulo_faixa}".strip() if numero else titulo_faixa
        motivo_faixa = (
            " ".join(
                str(
                    primeira.get("motivo") or primeira.get("motivo_curto") or ""
                ).split()
            )
            or motivo
        )
        falta = (
            f"falta {len(faltaram)} faixa"
            if len(faltaram) == 1
            else f"faltam {len(faltaram)} faixas"
        )
        if rotulo:
            falta += f" ({rotulo})"
        if motivo_faixa:
            falta += f": {motivo_faixa}"
        partes.append(falta)
        return "; ".join(partes)
    if motivo:
        return motivo
    if programa:
        return f"{programa.upper()} não baixou e não informou o motivo"
    return "não baixou e o programa dono não informou o motivo"


def motivo_com_instrucao(motivo: str, programa: str = "") -> str:
    """Motivo de login com instrução de entrar e repetir (se faltar)."""
    texto = " ".join(str(motivo or "").split())
    baixo = texto.lower()
    login = any(
        marca in baixo
        for marca in (
            "login",
            "não está logado",
            "nao esta logado",
            "sessão expirada",
            "sessao expirada",
            "não foi possível entrar",
            "autenticação",
            "autenticacao",
            "assinatura",
        )
    )
    if not login or "retry" in baixo:
        return texto
    dono = "tidal-dl" if programa == "tidal" else "qobuz-dl"
    return f"{texto}: rode `{dono} login` e depois `qobuz-dl retry`"


def _rede_ligada() -> bool:
    # Qualquer uma das variáveis (nova ou antigas dos dois programas)
    # desligando vale p/ a fila única inteira.
    for env in ("ULTRA_DL_FILA_REDE", "QOBUZ_DL_FILA_REDE", "TIDAL_DL_FILA_REDE"):
        if os.environ.get(env, "1").strip().lower() in {"0", "false", "nao", "não"}:
            return False
    return True


def _ler_config_com_proxy() -> tuple[str, str, str]:
    """(app_id, token, proxy do config.ini); ``QOBUZ_DL_APP_ID`` manda.

    O programa chama a API sempre com o token da conta; sem ele o Qobuz pode
    recusar a consulta do nome, então ele segue junto quando existe. O token
    mora no keyring ou em `credentials.json` (auth.py): daqui, sem importar
    o programa inteiro, lê-se o arquivo e, por compatibilidade, um segredo
    antigo ainda no config.ini. O `proxy` do config.ini volta como valor,
    SEM reconfigurar a rede global: quem consulta monta um opener local
    (ver `_opener_local`), então `--proxy`/`--limit-rate` do download em
    andamento nunca são sobrescritos pela consulta de nome.
    """
    achado_id, token, proxy_ini = "", "", ""
    try:
        from qobuz_dl.utils import get_config_paths

        caminhos = get_config_paths()
        config = configparser.ConfigParser(interpolation=None)
        config.read(caminhos["config_file"], encoding="utf-8")
        secao = "qobuz" if config.has_section("qobuz") else "DEFAULT"
        achado_id = config.get(secao, "app_id", fallback="").strip()
        proxy_ini = config.get(secao, "proxy", fallback="").strip()
        try:
            with open(caminhos["credentials_file"], encoding="utf-8") as fh:
                token = str(json.load(fh).get("user_auth_token") or "").strip()
        except (OSError, ValueError, AttributeError):
            token = ""
        if not token:
            for chave in ("user_auth_token", "user_token", "auth_token"):
                token = config.get(secao, chave, fallback="").strip()
                if token:
                    break
    except Exception:  # config ilegível ou programa sem as dependências
        pass
    manual = os.environ.get("QOBUZ_DL_APP_ID", "").strip()
    return manual or achado_id or APP_ID_PADRAO, token, proxy_ini


def _ler_config() -> tuple[str, str]:
    app, token, _proxy = _ler_config_com_proxy()
    return app, token


def _opener_local(proxy_ini: str) -> Any:
    """`urlopen` com o proxy efetivo, sem tocar na configuração global.

    Se o CLI já aplicou proxy/limite (`rede.configurado()`, com
    `--proxy`/`--limit-rate` resolvidos nas variáveis padrão), o
    `urlopen` comum já usa o proxy efetivo. Sem isso (porta leve ou
    retry --simular, que retorna antes de configurar), a precedência
    QOBUZ_DL_PROXY > proxy do config.ini vale só neste opener.
    `proxy = off` (e equivalentes) é ausência de proxy explícito, como
    no validador do programa; proxy socks não é do urllib: consulta
    direta, sem reconfigurar nada.
    """
    modulo_rede = sys.modules.get("qobuz_dl.rede")
    if modulo_rede is not None and getattr(modulo_rede, "configurado", lambda: False)():
        return lambda pedido, timeout: urllib.request.urlopen(pedido, timeout=timeout)
    # Só proxy explícito (variável do programa/config) vira opener local;
    # o herdado do sistema o `urlopen` comum já respeita (com NO_PROXY).
    proxy = os.environ.get("QOBUZ_DL_PROXY", "").strip() or proxy_ini.strip()
    if proxy.lower() in ("0", "off", "no", "none", "sem", "false"):
        proxy = ""
    if proxy and "://" not in proxy:
        proxy = f"http://{proxy}"
    if not proxy.lower().startswith(("http://", "https://")):
        return lambda pedido, timeout: urllib.request.urlopen(pedido, timeout=timeout)
    manipulador = urllib.request.ProxyHandler({"http": proxy, "https": proxy})
    return urllib.request.build_opener(manipulador).open


def app_id() -> str:
    """O app_id do config.ini (ou `QOBUZ_DL_APP_ID`); cai no padrão do programa."""
    return _ler_config()[0]


# Por que o último nome não veio (para o `adicionar`/`listar` dizerem na tela).
_ultimo_erro: list[str] = []


def ultimo_erro() -> str:
    return _ultimo_erro[-1] if _ultimo_erro else ""


def _registrar_erro(texto: str) -> None:
    _ultimo_erro.append(_motivo_curto(texto))


def _com_prazo(
    funcao: Callable[[], tuple[str | None, str]], prazo: float, motivo_timeout: str
) -> str | None:
    """Roda `funcao` com deadline de ponta a ponta p/ quem chama.

    O timeout de socket do urllib é por operação bloqueante (conectar,
    cabeçalhos e corpo podem somar vários prazos); aqui a espera do
    chamador é limitada ao prazo total numa thread daemon -- estourou,
    degrada na hora com motivo curto e o resultado tardio é descartado
    (nada é gravado no cache). Sem thread (ambiente restrito), chama
    direto, ainda com o timeout de socket de cada tentativa.
    """
    resultado: list[tuple[str | None, str]] = []

    def alvo() -> None:
        try:
            resultado.append(funcao())
        except Exception as exc:  # degrada, nunca trava o comando
            resultado.append((None, f"{type(exc).__name__}: {exc}"))

    try:
        fio = thread_isolada(alvo, daemon=True)
        fio.start()
    except Exception:
        alvo()
        nome, erro = resultado[0]
        if erro:
            _registrar_erro(erro)
        return nome
    fio.join(prazo)
    if fio.is_alive():
        _registrar_erro(motivo_timeout)
        return None
    nome, erro = resultado[0]
    if erro:
        _registrar_erro(erro)
    return nome


def _nome_da_resposta(tipo: str, dados: Any) -> str:
    """`Artista — Título` (álbum/faixa) ou só o nome (playlist/artista/gravadora)."""
    if not isinstance(dados, dict):
        return ""

    def _nome(valor: Any) -> str:
        return _texto_puro(valor.get("name")) if isinstance(valor, dict) else ""

    if tipo in ("album", "track"):
        titulo = _texto_puro(dados.get("title"))
        versao = _texto_puro(dados.get("version"), 80)
        if titulo and versao:
            titulo = _texto_puro(f"{titulo} ({versao})")
        if tipo == "album":
            artista = _nome(dados.get("artist"))
        else:
            artista = _nome(dados.get("performer")) or _nome(
                (dados.get("album") or {}).get("artist")
                if isinstance(dados.get("album"), dict)
                else None
            )
        nome = f"{artista} — {titulo}" if artista and titulo else titulo or artista
        return _texto_puro(nome)
    return _texto_puro(dados.get("name"))


def buscar_nome(
    link: str, timeout: float = BUSCA_TIMEOUT_S, abrir: Any = None
) -> str | None:
    """Pergunta o nome à API do Qobuz. None se não deu (rede, id, resposta).

    Contrato p/ qualquer porta (Atalho/ultra-core): deadline de ponta a
    ponta de no máximo ``BUSCA_TIMEOUT_S`` -- conexão, cabeçalhos, corpo
    e a tentativa sem token (quando o token da conta é recusado) cabem
    todos no mesmo prazo. Falha degrada p/ None com motivo curto em
    `ultimo_erro()` (texto puro, sem query/token/JSON/ANSI); nome nunca
    é inventado e nome só de dígitos vale (playlist `2026`), exceto se
    for o próprio id do link.
    """
    chave = chave_do_link(link)
    if chave is None or not _rede_ligada():
        return None
    if timeout <= 0:
        _registrar_erro("tempo esgotado ao consultar o Qobuz")
        return None
    prazo = min(float(timeout), BUSCA_TIMEOUT_S)
    fim = time.monotonic() + prazo
    return _com_prazo(
        lambda: _buscar_nome_api(chave, prazo, abrir, fim=fim),
        prazo,
        "tempo esgotado ao consultar o Qobuz",
    )


def _buscar_nome_api(
    chave: tuple[str, str],
    prazo: float,
    abrir: Any = None,
    fim: float | None = None,
) -> tuple[str | None, str]:
    """Consulta em si: (nome, motivo). Quem chama impõe o deadline."""
    tipo, ident = chave
    chave_api, token, proxy_ini = _ler_config_com_proxy()
    consulta = urllib.parse.urlencode({_PARAMETRO_ID[tipo]: ident, "app_id": chave_api})
    url = f"{API_BASE}/{tipo}/get?{consulta}"
    variantes = [token, ""] if token else [""]
    if fim is None:
        fim = time.monotonic() + prazo
    erro = ""
    for usar_token in variantes:
        restante = fim - time.monotonic()
        if restante <= 0:
            return None, "tempo esgotado ao consultar o Qobuz"
        cabecalhos = {"X-App-Id": chave_api, "User-Agent": "Mozilla/5.0"}
        if usar_token:
            cabecalhos["X-User-Auth-Token"] = usar_token
        pedido = urllib.request.Request(url, headers=cabecalhos)
        try:
            with (abrir or _opener_local(proxy_ini))(
                pedido, timeout=restante
            ) as resposta:
                corpo = resposta.read(1_000_001)
                if len(corpo) > 1_000_000:
                    return None, "resposta do Qobuz grande demais"
                dados = json.loads(corpo.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            mensagem = ""
            try:
                mensagem = str(
                    json.loads(exc.read(8192).decode("utf-8")).get("message", "")
                )
            except Exception:
                pass  # corpo do erro ilegível: fica só o código HTTP
            erro = f"HTTP {exc.code}" + (f": {mensagem}" if mensagem else "")
            continue  # com token recusado, tenta sem ele (no tempo que restou)
        except Exception as exc:  # sem rede, tempo esgotado, JSON ruim
            if isinstance(exc, TimeoutError) or "timed out" in str(exc).lower():
                return None, "tempo esgotado ao consultar o Qobuz"
            return None, f"{type(exc).__name__}: {exc}"
        nome = _nome_da_resposta(tipo, dados)
        if nome and nome != ident:
            return nome, ""
        return None, "resposta sem nome"
    return None, erro


def nome_do_slug(link: str) -> str:
    """Plano B sem rede: o trecho do link (`esu-baixo-eru` → `Esu Baixo Eru`)."""
    achado = _SLUG.search(str(link).split("?")[0].split("#")[0])
    if achado is None:
        return ""
    return _texto_puro(
        " ".join(p.capitalize() for p in achado.group(1).split("-") if p)
    )


_PUBLICADO: list[Any] = ["", 0.0, None]  # último texto, quando, Fila usada


def publicar_andamento(
    titulo: str, nome: str = "", fila: "Fila | None" = None, agora: float | None = None
) -> None:
    """Grava o andamento (no máx. 1x a cada 2 s se o texto não mudou). Nunca falha."""
    try:
        instante = time.monotonic() if agora is None else agora
        texto = f"{nome}\n{titulo}"
        if fila is None:
            if _PUBLICADO[2] is None:
                _PUBLICADO[2] = Fila()
            fila = _PUBLICADO[2]
        if texto == _PUBLICADO[0] and instante - float(_PUBLICADO[1]) < 2.0:
            return
        fila.gravar_andamento(titulo, nome)
        _PUBLICADO[0], _PUBLICADO[1] = texto, instante
    except Exception as exc:  # informação de cortesia: nunca atrapalha o download
        logger.debug("fila: não consegui publicar o andamento: %s", exc)


def encerrar_andamento(fila: "Fila | None" = None) -> None:
    try:
        (fila or _PUBLICADO[2] or Fila()).limpar_andamento()
        _PUBLICADO[0], _PUBLICADO[1] = "", 0.0
    except Exception as exc:  # idem
        logger.debug("fila: não consegui limpar o andamento: %s", exc)


_NUCLEO_FILA: list[Any] = [False]  # False = não sondado; None = reserva local


def _modulo_fila_do_nucleo() -> Any:
    """Módulo da fila compartilhada do ultra-core novo, ou None (reserva).

    Detecção de recurso: o núcleo publicado (0.9.4) não tem a fila única,
    então a ponte local deste arquivo implementa o mesmo caminho/formato.
    Quando o núcleo trouxer o módulo, ele manda no diretório (e a migração
    dele não é duplicada aqui -- ver `_migrar_antigas`). Sondagem leve:
    `find_spec` não importa o núcleo inteiro no `adicionar` rápido.
    """
    if _NUCLEO_FILA[0] is not False:
        return _NUCLEO_FILA[0]
    modulo = None
    for nome in (
        "ultra_core.fila_compartilhada",
        "ultra_core.fila",
        "ultra_core.orquestrador.fila_compartilhada",
    ):
        try:
            if importlib.util.find_spec(nome) is None:
                continue
            candidato = importlib.import_module(nome)
        except Exception:  # núcleo antigo/quebrado: reserva local assume
            continue
        if any(
            hasattr(candidato, attr)
            for attr in (
                "diretorio_compartilhado",
                "diretorio_padrao",
                "pasta_fila",
                "caminho_fila_compartilhada",
                "FilaCompartilhada",
            )
        ):
            modulo = candidato
            break
    _NUCLEO_FILA[0] = modulo
    return modulo


def pasta_config_ultra() -> str:
    """`<config ultra-dl>`: mesma regra do orquestrador do ultra-core.

    `ULTRA_DL_CONFIG_DIR` manda; no iOS/a-Shell, `Documents/.ultra-dl`;
    fora dele, `~/.config/ultra-dl`. Com o núcleo presente, a função dele
    (`orquestrador.config.pasta_config`, já no 0.9.4) é a fonte da verdade.
    """
    manual = os.environ.get("ULTRA_DL_CONFIG_DIR", "").strip()
    if manual:
        return os.path.normpath(os.path.expanduser(manual))
    try:
        if importlib.util.find_spec("ultra_core.orquestrador.config") is not None:
            from ultra_core.orquestrador.config import pasta_config

            return str(pasta_config())
    except Exception:  # núcleo ausente/quebrado: regra replicada abaixo
        pass
    casa = os.path.expanduser("~")
    if (
        sys.platform == "ios"
        or (
            sys.platform == "darwin"
            and "/Containers/Data/Application/" in casa.replace("\\", "/")
        )
    ) and os.path.isdir(os.path.join(casa, "Documents")):
        return os.path.join(casa, "Documents", ".ultra-dl")
    return os.path.join(casa, ".config", "ultra-dl")


def diretorio_padrao() -> str:
    """Pasta da fila única: `<config ultra-dl>/fila`, igual nos três.

    `ULTRA_DL_FILA_DIR` muda o lugar p/ todos; as variáveis antigas
    (`QOBUZ_DL_FILA_DIR`/`TIDAL_DL_FILA_DIR`) apontam p/ o mesmo lugar --
    quem já tinha uma delas definida continua com uma fila só.
    """
    for env in (ENV_FILA_DIR, *ENVS_FILA_ANTIGAS):
        manual = os.environ.get(env, "").strip()
        if manual:
            return os.path.expanduser(manual)
    modulo = _modulo_fila_do_nucleo()
    if modulo is not None:
        for attr in (
            "diretorio_compartilhado",
            "diretorio_padrao",
            "pasta_fila",
            "caminho_fila_compartilhada",
        ):
            funcao = getattr(modulo, attr, None)
            if callable(funcao):
                try:
                    caminho = str(funcao() or "").strip()
                except Exception:  # núcleo novo com defeito: reserva local
                    caminho = ""
                if caminho:
                    return caminho
    return os.path.join(pasta_config_ultra(), "fila")


def _diretorios_antigos_qobuz() -> list[tuple[str, str]]:
    """[(pasta `fila/` antiga, perfil)] do Qobuz: padrão + cada perfil.

    Mesma resolução de `utils.get_config_paths`, replicada leve (o
    `adicionar` rápido não importa o programa inteiro): `CONFIG_DIR` /
    `QOBUZ_DL_IOS_HOME` / container do a-Shell / pasta de config do SO.
    Só leitura de caminho: a migração importa daqui e a pasta antiga fica
    como backup marcado.
    """
    config_dir = os.environ.get("CONFIG_DIR", "").strip()
    ios_home = os.environ.get("QOBUZ_DL_IOS_HOME", "").strip()
    casa = os.path.expanduser("~")
    if config_dir:
        base = config_dir
    elif ios_home:
        base = ios_home
    elif "Containers/Data/Application" in os.environ.get("HOME", ""):
        base = os.path.join(os.environ["HOME"], "Documents")
    elif os.name == "nt":
        base = os.environ.get("LOCALAPPDATA", "").strip() or os.path.join(
            casa, "AppData", "Local"
        )
    elif sys.platform == "darwin":
        base = os.path.join(casa, "Library", "Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME", "").strip() or os.path.join(
            casa, ".config"
        )
    raiz = os.path.join(base, "qobuz-dl")
    fontes = [(os.path.join(raiz, "fila"), "")]
    pasta_perfis = os.path.join(raiz, "perfis")
    try:
        nomes = sorted(os.listdir(pasta_perfis))
    except OSError:
        nomes = []
    for nome in nomes:
        caminho = os.path.join(pasta_perfis, nome, "fila")
        if os.path.isdir(caminho):
            fontes.append((caminho, nome))
    return fontes


@dataclass
class Item:
    nome: str  # nome do arquivo
    caminho: str
    link: str
    estado: str  # "pendente" | "andamento" | "falhou"
    motivo: str = ""
    programa: str = ""  # dono do link: "qobuz" | "tidal" ("" = deduz do link)
    perfil: str = ""  # perfil gravado no item ("" = padrão do dono)
    tentativas: int = 0
    flags: list[str] = field(default_factory=list)
    nome_legivel: str = ""  # nome aprendido no download (nunca só o ID)
    parcial: dict[str, Any] = field(default_factory=dict)  # falta/motivo do parcial
    origem_andamento: str = ""  # "retry" | "baixar": p/ onde o órfão volta
    dados: dict[str, Any] = field(
        default_factory=dict
    )  # JSON do ultra-core, preservado

    @property
    def dono(self) -> str:
        return self.programa or programa_do_link(self.link)

    @property
    def tipo(self) -> str:
        chave = chave_geral(self.link)
        return chave[1] if chave else ""


@dataclass
class Adicao:
    link: str
    resultado: str  # "novo" | "repetido" | "andamento" | "invalido"
    posicao: int = 0
    rodando: bool = False
    programa: str = ""
    perfil: str = ""


@dataclass
class ItemResultado:
    """Um link da rodada, p/ o resumo final único (programa por item)."""

    link: str
    programa: str = ""
    tipo: str = ""
    nome: str = ""
    ok: bool = True
    motivo: str = ""
    dados: dict[str, Any] = field(default_factory=dict)  # JSON do delegado
    detalhe: dict[str, Any] = field(default_factory=dict)  # nome/novas/faltaram


@dataclass
class Resultado:
    """O que a fila fez numa execução do consumidor."""

    links: int = 0
    falharam: list[str] = field(default_factory=list)
    itens: list[ItemResultado] = field(default_factory=list)
    concluidos: list[Item] = field(default_factory=list)  # retry: completaram
    falhos: list[Item] = field(default_factory=list)  # retry: continuam falhos
    cancelado: bool = False
    codigo: int = 0


_CAMPOS_ITEM = (
    "programa",
    "perfil",
    "tentativas",
    "flags",
    "motivo",
    "nome",
    "parcial",
    "origem_andamento",
)


def _texto_item(
    link: str,
    programa: str = "",
    perfil: str = "",
    tentativas: int = 0,
    flags: Iterable[str] = (),
    motivo: str = "",
    nome: str = "",
    parcial: dict[str, Any] | None = None,
    origem_andamento: str = "",
    dados: dict[str, Any] | None = None,
) -> str:
    """Conteúdo do arquivo do item (formato igual nos três programas).

    Item vindo do JSON do ultra-core volta em JSON, com os campos
    dele preservados; os demais seguem nas linhas `campo: valor`
    da ponte/reserva (o núcleo publicado ainda não tem a fila)."""
    if dados:
        saida = dict(dados)
        saida.update(
            {
                "link": str(link).strip(),
                "programa": programa or programa_do_link(link),
                "perfil": perfil,
                "tentativas": int(tentativas),
                "flags": [str(f) for f in flags if str(f)],
                "erro": " ".join(str(motivo).split())[:300],
            }
        )
        if nome:
            saida["nome"] = " ".join(str(nome).split())[:200]
        if parcial:
            saida["parcial"] = parcial
        else:
            saida.pop("parcial", None)
        if origem_andamento:
            saida["origem_andamento"] = origem_andamento
        else:
            saida.pop("origem_andamento", None)
        return json.dumps(saida, ensure_ascii=False) + "\n"
    linhas = [str(link).strip()]
    dono = programa or programa_do_link(link)
    if dono:
        linhas.append(f"programa: {dono}")
    if perfil:
        linhas.append(f"perfil: {perfil}")
    if tentativas:
        linhas.append(f"tentativas: {int(tentativas)}")
    lista_flags = [str(f) for f in flags if str(f)]
    if lista_flags:
        linhas.append("flags: " + json.dumps(lista_flags, ensure_ascii=False))
    if motivo:
        linhas.append("motivo: " + " ".join(str(motivo).split())[:300])
    if nome:
        linhas.append("nome: " + " ".join(str(nome).split())[:200])
    if parcial:
        linhas.append("parcial: " + json.dumps(parcial, ensure_ascii=False))
    if origem_andamento:
        linhas.append(f"origem_andamento: {origem_andamento}")
    return "\n".join(linhas) + "\n"


def _ler_item_texto(texto: str) -> dict[str, Any] | None:
    """Interpreta o arquivo do item; item antigo (link [+ motivo]) também."""
    bruto = texto.strip()
    if bruto.startswith("{"):
        # Item gravado pelo ultra-core novo (JSON): mesma fila, e os
        # campos dele são preservados na regravação (ponte/reserva).
        try:
            dados_json = json.loads(bruto)
        except ValueError:
            dados_json = None
        if isinstance(dados_json, dict) and str(dados_json.get("link") or "").strip():
            link_json = str(dados_json["link"]).strip()
            programa_json = str(dados_json.get("programa") or "").lower()
            parcial_json = dados_json.get("parcial")
            flags_json = dados_json.get("flags")
            return {
                "link": link_json,
                "programa": programa_json
                if programa_json in PROGRAMAS
                else programa_do_link(link_json),
                "perfil": str(dados_json.get("perfil") or ""),
                "tentativas": max(0, _inteiro_detalhe(dados_json, "tentativas")),
                "flags": [str(f) for f in flags_json]
                if isinstance(flags_json, list)
                else [],
                "motivo": str(dados_json.get("erro") or dados_json.get("motivo") or ""),
                "nome": str(dados_json.get("nome") or ""),
                "parcial": dict(parcial_json) if isinstance(parcial_json, dict) else {},
                "origem_andamento": str(dados_json.get("origem_andamento") or ""),
                "dados": dict(dados_json),
            }
    linhas = [linha.rstrip("\r") for linha in texto.splitlines()]
    if not linhas or not linhas[0].strip():
        return None
    dados: dict[str, Any] = {
        "link": linhas[0].strip(),
        "programa": "",
        "perfil": "",
        "tentativas": 0,
        "flags": [],
        "motivo": "",
        "nome": "",
        "parcial": {},
        "origem_andamento": "",
        "dados": {},
    }
    for linha in linhas[1:]:
        texto_linha = linha.strip()
        if not texto_linha:
            continue
        campo, sep, valor = texto_linha.partition(":")
        campo = campo.strip().lower()
        if sep and campo in _CAMPOS_ITEM:
            valor = valor.strip()
            if campo == "tentativas":
                try:
                    dados[campo] = max(0, int(valor))
                except ValueError:
                    dados[campo] = 0
            elif campo == "flags":
                bruto_flags: object
                try:
                    bruto_flags = json.loads(valor)
                except ValueError:
                    bruto_flags = []
                dados[campo] = (
                    [str(f) for f in bruto_flags]
                    if isinstance(bruto_flags, list)
                    else []
                )
            elif campo == "perfil":
                try:
                    dados[campo] = perfil_valido(valor)
                except ValueError:
                    dados[campo] = ""
            elif campo == "programa":
                dados[campo] = valor.lower() if valor.lower() in PROGRAMAS else ""
            elif campo == "parcial":
                try:
                    parcial_lido = json.loads(valor)
                except ValueError:
                    parcial_lido = {}
                dados[campo] = parcial_lido if isinstance(parcial_lido, dict) else {}
            else:
                dados[campo] = valor
        elif not dados["motivo"]:
            dados["motivo"] = texto_linha  # motivo solto do formato antigo
    if not dados["programa"]:
        dados["programa"] = programa_do_link(dados["link"])
    return dados


def _buscar_nome_do_dono(
    link: str,
    timeout: float,
    buscar: Callable[[str, float], str | None] | None = None,
) -> str | None:
    """Nome legível perguntado ao dono do link (nunca inventado aqui).

    Qobuz: API pública daqui. Tidal: módulo leve do tidal-dl-ultra
    (`tidal_dl.fila.buscar_nome`), se instalado; sem ele, None, motivo
    curto em `ultimo_erro()` e o rótulo fica `[ TIDAL · TIPO ] id`.
    Deadline de ponta a ponta sempre curto (teto `BUSCA_TIMEOUT_S`),
    mesmo se o módulo do dono demorar além do timeout que recebeu, e
    resposta sempre texto puro de uma linha. Nome só de dígitos vale
    (playlist `2026`), exceto se for o próprio id do link.
    """
    if timeout <= 0:
        _registrar_erro("tempo esgotado ao consultar o nome")
        return None
    prazo = min(float(timeout), BUSCA_TIMEOUT_S)
    chave = chave_geral(link)
    ident = chave[2] if chave else ""

    def consultar() -> tuple[str | None, str]:
        try:
            if buscar is not None:
                achado = buscar(link, prazo)
            elif programa_do_link(link) == PROGRAMA_LOCAL:
                achado = buscar_nome(link, prazo)
            elif programa_do_link(link) == "tidal":
                achado = None
                for nome_modulo in ("tidal_dl.auxiliares.fila", "tidal_dl.fila"):
                    if importlib.util.find_spec(nome_modulo) is None:
                        continue
                    modulo = importlib.import_module(nome_modulo)
                    funcao = getattr(modulo, "buscar_nome", None)
                    if callable(funcao):
                        achado = funcao(link, prazo)
                        break
                else:
                    return None, "módulo do Tidal indisponível"
            else:
                return None, ""
        except Exception as exc:  # dono ausente/quebrado: degrada, não trava
            if isinstance(exc, TimeoutError) or "timed out" in str(exc).lower():
                return None, "tempo esgotado ao consultar o nome"
            return None, f"{type(exc).__name__}: {exc}"
        limpo = _texto_puro(achado)
        return (limpo if limpo and limpo != ident else None), ""

    return _com_prazo(consultar, prazo, "tempo esgotado ao consultar o nome")


class Fila:
    def __init__(
        self,
        diretorio: str | None = None,
        relogio: Callable[[], float] = time.time,
        migrar: bool | None = None,
        antigas: list[tuple[str, str]] | None = None,
    ) -> None:
        self.dir = diretorio or diretorio_padrao()
        self._relogio = relogio
        # Migração da fila antiga do Qobuz: só na fila padrão (diretório
        # explícito é escolha de quem chama/teste) e só quando o lugar não
        # veio de variável antiga (nesse caso os itens já estão aqui).
        # Com o módulo do núcleo novo presente, a migração é dele -- aqui
        # só importamos o que ainda estiver na pasta antiga do Qobuz, com
        # dedup, sem duplicar o que o núcleo já trouxe.
        if migrar is None:
            migrar = antigas is not None or (
                diretorio is None
                and not any(
                    os.environ.get(env, "").strip() for env in ENVS_FILA_ANTIGAS
                )
            )
        self._migrar = migrar
        # Filas antigas a fundir/projetar; None = as do Qobuz, se migrar.
        self._antigas = list(antigas) if antigas is not None else None
        self._migrou = False
        # Snapshot dos pendentes p/ reivindicar sem reler a pasta inteira
        # a cada link (quadrático ao esvaziar uma fila grande). Item novo
        # de outro Atalho tem nome maior que todos os do snapshot, então
        # ele aparece na recarga quando o snapshot esvazia, na ordem certa;
        # item reivindicado/limpo por outro processo falha no rename e é
        # pulado. None = sem snapshot.
        self._snapshot_pendentes: list[Item] | None = None
        # Token do dono da marca `ativo` que ESTE objeto reservou/renova.
        # Delegado herda o token do consumidor pelo ambiente e renova a
        # marca dele; objeto sem token nunca rouba nem apaga marca alheia.
        self._token_ativo = str(os.environ.get(ENV_TOKEN_ATIVO, "")).strip()
        self._reservou_ativo = False

    # -- arquivos ----------------------------------------------------------
    def _garantir(self) -> None:
        os.makedirs(self.dir, exist_ok=True)

    def _ler(self, nome: str, estado: str, pasta: str | None = None) -> Item | None:
        caminho = os.path.join(pasta or self.dir, nome)
        try:
            with open(caminho, encoding="utf-8") as arquivo:
                dados = _ler_item_texto(arquivo.read())
        except OSError:
            return None  # sumiu entre o `listdir` e a leitura
        if dados is None:
            return None
        return Item(
            nome,
            caminho,
            dados["link"],
            estado,
            dados["motivo"],
            programa=dados["programa"],
            perfil=dados["perfil"],
            tentativas=dados["tentativas"],
            flags=list(dados["flags"]),
            nome_legivel=dados.get("nome", ""),
            parcial=dict(dados.get("parcial") or {}),
            origem_andamento=str(dados.get("origem_andamento") or ""),
            dados=dict(dados.get("dados") or {}),
        )

    def _listar_sem_migrar(self) -> tuple[list[Item], list[Item], list[Item]]:
        """(pendentes, andamento, falhos) sem importar fila antiga."""
        grupos: list[list[Item]] = []
        for sufixo, estado in (
            (SUFIXO_PENDENTE, "pendente"),
            (SUFIXO_ANDAMENTO, "andamento"),
            (SUFIXO_FALHOU, "falhou"),
        ):
            try:
                nomes = sorted(n for n in os.listdir(self.dir) if n.endswith(sufixo))
            except OSError:
                nomes = []
            grupos.append(
                [
                    item
                    for nome in nomes
                    if (item := self._ler(nome, estado)) is not None
                ]
            )
        return grupos[0], grupos[1], grupos[2]

    def _antes_de_ler(self) -> None:
        """Importa a fila antiga (1x por objeto) antes de listar/baixar."""
        if self._migrar and not self._migrou:
            self._migrou = True  # antes: a própria migração lê a fila nova
            try:
                self.importar_antigas()
            except Exception as exc:  # migração nunca derruba o comando
                logger.debug("fila: migração da fila antiga falhou (%s)", exc)

    def _listar(self, sufixo: str, estado: str) -> list[Item]:
        self._antes_de_ler()
        try:
            nomes = sorted(n for n in os.listdir(self.dir) if n.endswith(sufixo))
        except OSError:
            return []
        itens = (self._ler(nome, estado) for nome in nomes)
        return [item for item in itens if item is not None]

    def pendentes(self) -> list[Item]:
        return self._listar(SUFIXO_PENDENTE, "pendente")

    def em_andamento(self) -> list[Item]:
        return self._listar(SUFIXO_ANDAMENTO, "andamento")

    def falhos(self) -> list[Item]:
        return self._listar(SUFIXO_FALHOU, "falhou")

    # -- andamento ao vivo ------------------------------------------------------
    # No iPad o banner do Atalho só mostra o botão de parar e o anel (o título
    # não aparece). Quem baixa grava aqui o que o banner diria, e o `listar`
    # (um Execute Command, que roda ao lado do Long Command) mostra na hora.
    def gravar_andamento(
        self,
        titulo: str,
        nome: str = "",
        *,
        modo: str = "",
        programa: str = "",
        posicao: str = "",
    ) -> None:
        try:
            self._garantir()
            temporario = os.path.join(self.dir, f".tmp-andamento-{uuid.uuid4().hex}")
            with open(temporario, "w", encoding="utf-8") as arquivo:
                json.dump(
                    {
                        "titulo": titulo,
                        "nome": nome,
                        "ts": time.time(),
                        "modo": modo,
                        "programa": programa,
                        "posicao": posicao,
                    },
                    arquivo,
                    ensure_ascii=False,
                )
            _com_retry_windows(
                lambda: os.replace(
                    temporario, os.path.join(self.dir, ARQUIVO_ANDAMENTO)
                )
            )
        except OSError:
            pass  # é só informação: sem ela o download segue igual

    def ler_andamento(self) -> dict[str, str] | None:
        """O andamento gravado há pouco, ou None (nada rodando ou parado)."""
        try:
            with open(
                os.path.join(self.dir, ARQUIVO_ANDAMENTO), encoding="utf-8"
            ) as arquivo:
                dados = json.load(arquivo)
            if time.time() - float(dados.get("ts", 0)) > ANDAMENTO_VALIDADE_S:
                return None
            return {
                "titulo": str(dados.get("titulo", "")),
                "nome": str(dados.get("nome", "")),
                "modo": str(dados.get("modo", "")),
                "programa": str(dados.get("programa", "")),
                "posicao": str(dados.get("posicao", "")),
            }
        except (OSError, ValueError, AttributeError):
            return None  # sem arquivo ou ilegível: não há andamento a mostrar

    def limpar_andamento(self) -> None:
        try:
            _com_retry_windows(
                lambda: os.remove(os.path.join(self.dir, ARQUIVO_ANDAMENTO))
            )
        except OSError:
            pass  # já não existia

    # -- nomes em cache ----------------------------------------------------
    def nomes(self) -> dict[str, str]:
        try:
            with open(
                os.path.join(self.dir, ARQUIVO_NOMES), encoding="utf-8"
            ) as arquivo:
                dados = json.load(arquivo)
        except (OSError, ValueError):
            return {}
        if not isinstance(dados, dict):
            return {}
        # Cache compartilhado pode ter sido gravado por versão antiga:
        # só nome de verdade, em texto puro, volta p/ a tela.
        return {str(k): limpo for k, v in dados.items() if (limpo := _texto_puro(v))}

    def guardar_nome(self, chave: str, nome: str) -> None:
        self.guardar_nomes({chave: nome})

    def guardar_nomes(self, novos: dict[str, str]) -> None:
        """Guarda vários nomes no cache com UMA leitura e UMA gravação."""
        limpos = {
            str(chave): limpo
            for chave, nome in novos.items()
            if (limpo := _texto_puro(nome)) and limpo != str(chave).rpartition(":")[2]
        }
        if not limpos:
            return

        def gravar() -> None:
            dados = self.nomes()
            dados.update(limpos)
            temporario = os.path.join(self.dir, f".tmp-nomes-{uuid.uuid4().hex}")
            with open(temporario, "w", encoding="utf-8") as arquivo:
                json.dump(dados, arquivo, ensure_ascii=False)
            _com_retry_windows(
                lambda: os.replace(temporario, os.path.join(self.dir, ARQUIVO_NOMES))
            )

        try:
            self._garantir()
            # Ler-alterar-gravar sob trava entre processos (ponte de
            # utilidades: filelock do núcleo/pacote ou reserva local):
            # dois Atalhos guardando nome ao mesmo tempo não perdem o
            # nome um do outro. Import aqui dentro para a fila seguir
            # leve na partida do `adicionar`.
            from qobuz_dl.auxiliares.utilidades import trava_de_arquivo

            with trava_de_arquivo(os.path.join(self.dir, ARQUIVO_NOMES), timeout=5.0):
                gravar()
        except Exception:
            # Trava/import quebrado não pode derrubar o comando nem
            # perder o nome: grava sem trava (cache é enfeite; no pior
            # caso a próxima consulta refaz).
            try:
                self._garantir()
                gravar()
            except OSError:
                pass

    @staticmethod
    def _indice_nome(chave: tuple[str, str, str]) -> str:
        return f"{chave[0]}:{chave[1]}:{chave[2]}"

    def _nome_no_cache(self, cache: dict[str, str], chave: tuple[str, str, str]) -> str:
        guardado = _texto_puro(cache.get(self._indice_nome(chave), ""))
        if guardado and guardado != chave[2]:
            return guardado
        # Cache antigo do Qobuz (`album:id`, sem programa) continua valendo
        # p/ link do Qobuz; p/ Tidal nunca se inventa a partir dele.
        if chave[0] == PROGRAMA_LOCAL:
            antigo = _texto_puro(cache.get(f"{chave[1]}:{chave[2]}", ""))
            return antigo if antigo and antigo != chave[2] else ""
        return ""

    def nome_no_cache(self, link: str) -> str:
        """Só o cache compartilhado (sem rede, sem slug inventado)."""
        chave = chave_geral(link)
        return self._nome_no_cache(self.nomes(), chave) if chave else ""

    def guardar_nome_do_link(self, link: str, nome: str) -> None:
        """Grava no cache o nome aprendido (JSON do dono/download)."""
        chave = chave_geral(link)
        limpo = _texto_puro(nome)
        if chave and limpo and limpo != chave[2]:
            self.guardar_nome(self._indice_nome(chave), limpo)

    def nome_do_link(
        self,
        link: str,
        *,
        rede: bool = True,
        timeout: float = BUSCA_TIMEOUT_S,
        buscar: Callable[[str, float], str | None] | None = None,
        usar_slug: bool = True,
    ) -> str:
        """Nome legível: cache compartilhado → dono do link → slug → ``""``.

        Nome real achado no dono é gravado em `nomes.json` (compartilhado
        entre as portas); slug é só exibição e nunca vai p/ o cache.
        ``usar_slug=False`` devolve só nome real (p/ gravar no item).
        """
        chave = chave_geral(link)
        if chave is None:
            return ""
        guardado = self._nome_no_cache(self.nomes(), chave)
        if guardado:
            return guardado
        if rede:
            achado = _buscar_nome_do_dono(link, timeout, buscar)
            if achado:
                self.guardar_nome(self._indice_nome(chave), achado)
                return achado
        if usar_slug and chave[0] == PROGRAMA_LOCAL:
            return nome_do_slug(link)
        return ""

    def nomes_dos_links(
        self,
        links: list[str],
        *,
        rede: bool = True,
        orcamento_s: float | None = None,
        buscar: Callable[[str, float], str | None] | None = None,
        relogio: Callable[[], float] = time.monotonic,
    ) -> list[str]:
        """Nomes legíveis de vários links, alinhados com ``links``.

        Cache compartilhado lido uma vez e gravado uma vez no fim.
        ``orcamento_s`` limita o tempo total de rede; estourado, link do
        Qobuz cai no trecho do link e link do Tidal fica sem nome
        (``[ TIDAL · TIPO ] id``) -- nome do outro serviço nunca é
        inventado: vem do cache ou do módulo leve do dono. ``relogio``
        é o monotônico do orçamento (injetável p/ teste determinístico).
        """
        cache = self.nomes()
        resultado: list[str] = [""] * len(links)
        faltando: dict[str, tuple[str, list[int]]] = {}
        for posicao, link in enumerate(links):
            chave = chave_geral(link)
            if chave is None:
                continue
            guardado = self._nome_no_cache(cache, chave)
            if guardado:
                resultado[posicao] = guardado
                continue
            indice = self._indice_nome(chave)
            if indice in faltando:
                faltando[indice][1].append(posicao)
            else:
                faltando[indice] = (link, [posicao])
        novos: dict[str, str] = {}
        fim = None if orcamento_s is None else relogio() + orcamento_s
        # Orçamento estourou com nome pendente: o motivo final é o
        # plural (singular com um link só), deterministicamente. Sem
        # isto, o restante minúsculo (>0 por granularidade do
        # relógio/join, ex.: Windows) fazia a última consulta registrar
        # o singular por cima -- ou nem registrar: o `join(prazo)` pode
        # acordar depois do prazo (resolução do timer no Windows) com a
        # consulta já devolvendo None sem erro, e o motivo final vinha
        # vazio (flaky Windows py3.10 pós-PR #116). Por isso o relógio
        # é conferido DEPOIS da consulta também: sem nome, sem motivo
        # novo e orçamento vencido = quem cortou foi o orçamento.
        orcamento_estourou = False
        for indice, (link, posicoes) in faltando.items():
            nome = ""
            if rede:
                restante = BUSCA_TIMEOUT_S
                if fim is not None:
                    restante = min(restante, fim - relogio())
                if restante > 0:
                    erros_antes = len(_ultimo_erro)
                    nome = _buscar_nome_do_dono(link, restante, buscar) or ""
                    if nome:
                        novos[indice] = nome
                    elif (
                        fim is not None
                        and relogio() >= fim
                        and (
                            len(_ultimo_erro) == erros_antes
                            or _ultimo_erro[-1] == "tempo esgotado ao consultar o nome"
                        )
                    ):
                        # Quem cortou foi o orçamento total, não o
                        # prazo individual desta consulta. Motivo real
                        # novo (HTTP, sem rede) não é sobrescrito.
                        orcamento_estourou = True
                else:
                    orcamento_estourou = True
            if not nome and programa_do_link(link) == PROGRAMA_LOCAL:
                nome = nome_do_slug(link)
            for posicao in posicoes:
                resultado[posicao] = nome
        if orcamento_estourou:
            _registrar_erro(
                "tempo esgotado ao consultar os nomes"
                if len(faltando) > 1
                else "tempo esgotado ao consultar o nome"
            )
        if novos:
            self.guardar_nomes(novos)
        return resultado

    def nome_do_item(
        self,
        item: Item,
        *,
        rede: bool = False,
        timeout: float = BUSCA_TIMEOUT_S,
        buscar: Callable[[str, float], str | None] | None = None,
        usar_slug: bool = True,
    ) -> str:
        """Nome do item: aprendido/parcial/cache, dono (se `rede`) ou slug.

        Sem rede é a leitura de sempre (resumo/listar rápido). Com rede
        (retry/banner, item que entrou por outra porta com o cache
        vazio e link sem trecho legível) pergunta ao dono com prazo
        curto e grava o nome real em `nomes.json`; falha degrada p/
        slug/``""`` com motivo em `ultimo_erro()`, sem travar. Nome
        igual ao trecho do link (gravado por versão antiga) é só
        exibição: não bloqueia a consulta do nome real nem vai p/ o
        cache. Nome só de dígitos vale, exceto o próprio id.
        """
        chave = chave_geral(item.link)
        ident = chave[2] if chave else ""
        slug = nome_do_slug(item.link) if chave and chave[0] == PROGRAMA_LOCAL else ""
        exibicao = ""
        for candidato in (item.nome_legivel, str(item.parcial.get("nome") or "")):
            limpo = _texto_puro(candidato)
            if not limpo or limpo == ident:
                continue
            if slug and limpo == slug:
                exibicao = limpo
                continue
            return limpo
        nome = self.nome_do_link(
            item.link, rede=rede, timeout=timeout, buscar=buscar, usar_slug=usar_slug
        )
        return nome or (exibicao if usar_slug else "")

    def guardar_detalhe(self, item: Item, detalhe: dict[str, Any]) -> None:
        """Grava nome/parcial aprendidos no item (vazio nunca apaga)."""
        mudou = False
        nome = _texto_puro(detalhe.get("nome"))
        chave_item = chave_geral(item.link)
        if (
            nome
            and nome != (chave_item[2] if chave_item else "")
            and nome != item.nome_legivel
        ):
            item.nome_legivel = nome
            mudou = True
            self.guardar_nome_do_link(item.link, nome)
        parcial = {
            chave: detalhe[chave]
            for chave in (
                "nome",
                "tipo",
                "novas",
                "ja_estavam",
                "falhas",
                "prontas",
                "total",
                "faltaram",
                "motivo",
            )
            if detalhe.get(chave)
        }
        if parcial and parcial != item.parcial:
            item.parcial = parcial
            mudou = True
        if mudou and item.caminho and os.path.exists(item.caminho):
            try:
                self._regravar(item)
            except OSError:
                pass  # detalhe é enfeite p/ resumo/listar; a fila segue

    def _base_nova(self) -> str:
        """Nome ordenável estritamente depois dos que já estão na fila.

        ``time.time_ns()`` no Windows tem resolução de ~15 ms: dois links
        adicionados em seguida empatam no instante e o UUID desempatava ao
        acaso, embaralhando a ordem. Olhar os arquivos existentes e ficar
        um passo acima do maior instante garante a ordem de chegada.
        """
        instante = max(time.time_ns(), self._maior_instante() + 1)
        return f"{instante:020d}-{uuid.uuid4().hex}"

    def _maior_instante(self) -> int:
        """Maior instante já usado nos nomes da pasta (uma listagem)."""
        maior = 0
        try:
            nomes = os.listdir(self.dir)
        except OSError:
            nomes = []
        for nome in nomes:
            prefixo, _, _ = nome.partition("-")
            # Só o formato que o gerador usa: arquivo alheio na pasta
            # (ex.: "2²-notas.txt") não pode derrubar a adição.
            if len(prefixo) == 20 and prefixo.isascii() and prefixo.isdecimal():
                maior = max(maior, int(prefixo))
        return maior

    @staticmethod
    def _base_com_instante(instante: int) -> str:
        return f"{instante:020d}-{uuid.uuid4().hex}"

    def contar_pendentes(self) -> int:
        try:
            return sum(1 for n in os.listdir(self.dir) if n.endswith(SUFIXO_PENDENTE))
        except OSError:
            return 0

    # -- quem adiciona -----------------------------------------------------
    def adicionar(
        self,
        link: str,
        perfil: str | None = None,
        flags: Iterable[str] = (),
    ) -> Adicao:
        """Coloca um link (Qobuz ou Tidal) na fila única.

        ``perfil=None`` grava o perfil em vigor do programa dono (env);
        perfil explícito (``--perfil``) vale p/ os dois serviços. A fila é
        uma só p/ todos os perfis: o perfil mora no item. ``flags`` são as
        flags de download guardadas no item (as que vêm depois do link no
        `adicionar`, como no `udl fila adicionar`), p/ o dono baixar com
        elas.
        """
        return self.adicionar_varios([link], perfil=perfil, flags=flags)[0]

    def adicionar_varios(
        self,
        links: list[str],
        perfil: str | None = None,
        flags: Iterable[str] = (),
    ) -> list[Adicao]:
        """Adiciona vários links com UMA listagem da fila (ordem de chegada)."""
        try:
            perfil_explicito = None if perfil is None else perfil_valido(perfil)
        except ValueError:
            return [Adicao(str(link).strip(), "invalido") for link in links]
        flags_lista = [str(f) for f in flags if str(f)]
        rodando = self.esta_ativo()
        pendentes = self.pendentes()
        # Identidade do pedido = link + perfil: o mesmo álbum p/ dois
        # perfis são dois pedidos (antes, filas separadas por perfil).
        posicao_de: dict[tuple[tuple[str, str, str], str], int] = {}
        for posicao, item in enumerate(pendentes, start=1):
            chave_item = chave_geral(item.link)
            if chave_item is not None:
                posicao_de.setdefault((chave_item, item.perfil), posicao)
        em_andamento = {
            (chave, item.perfil)
            for item in self.em_andamento()
            if (chave := chave_geral(item.link)) is not None
        }
        total = len(pendentes)
        garantido = False
        instante = max(time.time_ns(), self._maior_instante() + 1)
        resultado: list[Adicao] = []
        for bruto in links:
            link = str(bruto).strip()
            chave = chave_geral(link)
            if chave is None:
                resultado.append(Adicao(link, "invalido"))
                continue
            programa = chave[0]
            perfil_item = (
                perfil_explicito
                if perfil_explicito is not None
                else perfil_ambiente(programa)
            )
            if (chave, perfil_item) in posicao_de:
                resultado.append(
                    Adicao(
                        link,
                        "repetido",
                        posicao_de[(chave, perfil_item)],
                        rodando,
                        programa=programa,
                        perfil=perfil_item,
                    )
                )
                continue
            if (chave, perfil_item) in em_andamento:
                resultado.append(
                    Adicao(
                        link,
                        "andamento",
                        0,
                        rodando,
                        programa=programa,
                        perfil=perfil_item,
                    )
                )
                continue
            if not garantido:
                self._garantir()
                garantido = True
            base = self._base_com_instante(instante)
            instante += 1
            temporario = os.path.join(self.dir, f".tmp-{base}")
            with open(temporario, "w", encoding="utf-8") as arquivo:
                arquivo.write(
                    _texto_item(link, programa, perfil_item, flags=flags_lista)
                )
            destino = os.path.join(self.dir, base + SUFIXO_PENDENTE)
            _com_retry_windows(functools.partial(os.replace, temporario, destino))
            total += 1
            posicao_de[(chave, perfil_item)] = total
            if self._snapshot_pendentes is not None:
                self._snapshot_pendentes.append(
                    Item(
                        base + SUFIXO_PENDENTE,
                        destino,
                        link,
                        "pendente",
                        programa=programa,
                        perfil=perfil_item,
                        flags=list(flags_lista),
                    )
                )
            resultado.append(
                Adicao(
                    link,
                    "novo",
                    total,
                    rodando,
                    programa=programa,
                    perfil=perfil_item,
                )
            )
        return resultado

    # -- quem consome ------------------------------------------------------
    def reivindicar(self) -> Item | None:
        """Pega o próximo pendente (renomeia para `.andamento`) ou None.

        Usa um snapshot dos pendentes: esvaziar a fila não relê todos os
        arquivos a cada link. Snapshot vazio recarrega da pasta (links que
        chegaram durante o download entram aí, na ordem).
        """
        recarregou = False
        while True:
            if not self._snapshot_pendentes:
                if recarregou:
                    self._snapshot_pendentes = None
                    return None  # já recarregou nesta chamada: não gira
                recarregou = True
                self._snapshot_pendentes = self.pendentes()
                if not self._snapshot_pendentes:
                    self._snapshot_pendentes = None
                    return None
            item = self._snapshot_pendentes.pop(0)
            destino = item.caminho[: -len(SUFIXO_PENDENTE)] + SUFIXO_ANDAMENTO
            try:
                _com_retry_windows(functools.partial(os.rename, item.caminho, destino))
            except OSError:
                continue  # outro consumidor foi mais rápido
            item.caminho, item.estado = destino, "andamento"
            item.nome = os.path.basename(destino)
            item.origem_andamento = "baixar"
            try:
                self._regravar(item)
            except OSError:
                pass
            return item

    def reivindicar_falho(self, item: Item) -> Item | None:
        """Pega um `.falhou` específico p/ o retry (vira `.andamento`).

        Posição original preservada; pendentes nunca são tocados. Se o
        sistema matar o retry, o órfão volta a `.falhou` (origem
        gravada), não a pendente."""
        if item.estado != "falhou":
            return None
        destino = item.caminho[: -len(SUFIXO_FALHOU)] + SUFIXO_ANDAMENTO
        try:
            _com_retry_windows(lambda: os.rename(item.caminho, destino))
        except OSError:
            return None  # sumiu ou outra porta pegou: segue p/ o próximo
        reivindicado = self._ler(os.path.basename(destino), "andamento") or item
        reivindicado.caminho, reivindicado.estado = destino, "andamento"
        reivindicado.nome = os.path.basename(destino)
        reivindicado.origem_andamento = MODO_RETRY
        try:
            self._regravar(reivindicado)
        except OSError:
            pass
        return reivindicado

    def _mover(self, item: Item, sufixo_novo: str, estado: str) -> None:
        raiz, _ = os.path.splitext(item.caminho)
        destino = raiz + sufixo_novo
        _com_retry_windows(lambda: os.replace(item.caminho, destino))
        item.caminho, item.estado = destino, estado
        item.nome = os.path.basename(destino)

    def concluir(self, item: Item) -> None:
        try:
            _com_retry_windows(lambda: os.remove(item.caminho))
        except OSError:
            pass  # o arquivo já sumiu (outro Atalho limpou): nada a concluir

    def devolver(self, item: Item) -> None:
        """Volta à fila (comando interrompido no meio do link)."""
        self._snapshot_pendentes = None
        item.origem_andamento = ""
        try:
            self._regravar(item)
            self._mover(item, SUFIXO_PENDENTE, "pendente")
        except OSError:
            pass  # o arquivo já foi movido ou apagado por outro comando: a fila já está certa

    def _regravar(self, item: Item) -> None:
        """Regrava o arquivo do item com os metadados atuais (atômico)."""
        temporario = os.path.join(self.dir, f".tmp-{uuid.uuid4().hex}")
        with open(temporario, "w", encoding="utf-8") as arquivo:
            arquivo.write(
                _texto_item(
                    item.link,
                    item.dono,
                    item.perfil,
                    item.tentativas,
                    item.flags,
                    item.motivo,
                    item.nome_legivel,
                    parcial=item.parcial,
                    origem_andamento=item.origem_andamento,
                    dados=item.dados,
                )
            )
        _com_retry_windows(functools.partial(os.replace, temporario, item.caminho))

    def falhar(
        self, item: Item, motivo: str = "", nome: str = "", *, quantidade: int = 1
    ) -> None:
        try:
            item.tentativas += max(0, quantidade)
            if motivo:
                item.motivo = " ".join(motivo.split())[:300]
            if nome:
                item.nome_legivel = " ".join(str(nome).split())[:200]
            item.origem_andamento = ""
            self._regravar(item)
            self._mover(item, SUFIXO_FALHOU, "falhou")
        except OSError:
            pass  # o arquivo sumiu: o link já não está na fila, não há o que marcar

    def devolver_falho(self, item: Item, motivo: str = "") -> None:
        """Volta a `.falhou` sem somar tentativa (Ctrl+C no retry)."""
        self.falhar(item, motivo, quantidade=0)

    def registrar_falho(
        self,
        link: str,
        motivo: str = "",
        perfil: str = "",
        nome: str = "",
        flags: Iterable[str] = (),
    ) -> None:
        """Link dado na linha de comando que falhou: `repetir` também o traz.

        Arquivo de lista grava o caminho absoluto: o retry pode rodar
        de outra pasta com um homônimo e não pode trocar o pedido.

        Dedup: o mesmo pedido (link+perfil+flags) já na fila não duplica
        -- falho existente só ganha tentativa/motivo/nome novos, pendente
        ou em andamento continua sendo o pedido (nada a registrar).
        """
        if os.path.isfile(str(link).strip()):
            link = os.path.abspath(str(link).strip())
        try:
            chave = chave_geral(link)
            if chave is not None:
                pendentes, andamento, falhos = self._listar_sem_migrar()
                for existente in pendentes + andamento:
                    if (
                        chave_geral(existente.link) == chave
                        and existente.perfil == perfil
                        and list(existente.flags) == list(flags)
                    ):
                        return
                for existente in falhos:
                    if (
                        chave_geral(existente.link) == chave
                        and existente.perfil == perfil
                        and list(existente.flags) == list(flags)
                    ):
                        self.falhar(existente, motivo, nome=nome)
                        return
            self._garantir()
            base = self._base_nova()
            temporario = os.path.join(self.dir, f".tmp-{base}")
            with open(temporario, "w", encoding="utf-8") as arquivo:
                arquivo.write(
                    _texto_item(
                        str(link).strip(),
                        _dono_fonte_inicial(link),
                        perfil,
                        tentativas=1,
                        motivo=motivo,
                        nome=nome,
                        flags=list(flags),
                    )
                )
            _com_retry_windows(
                lambda: os.replace(
                    temporario, os.path.join(self.dir, base + SUFIXO_FALHOU)
                )
            )
        except OSError as exc:
            logger.debug("fila: não consegui guardar o link que falhou (%s)", exc)

    def recuperar_andamento(self) -> int:
        """`.andamento` órfão volta à origem: baixar→pendente, retry→falho."""
        total = 0
        for item in self.em_andamento():
            if item.origem_andamento == MODO_RETRY:
                self.devolver_falho(item)
            else:
                self.devolver(item)
            total += 1
        return total

    def repetir(self) -> int:
        """`.falhou` volta a `.link` (mantém a posição original)."""
        self._snapshot_pendentes = None
        total = 0
        for item in self.falhos():
            try:
                item.motivo = ""
                item.origem_andamento = ""
                self._regravar(item)
                self._mover(item, SUFIXO_PENDENTE, "pendente")
                total += 1
            except OSError:
                pass  # o item sumiu ou já voltou por outro Atalho: segue para o próximo
        return total

    def limpar(self, pendentes: bool = True, falhos: bool = True) -> int:
        self._snapshot_pendentes = None
        total = 0
        grupos = []
        if pendentes:
            grupos.append(self.pendentes())
        if falhos:
            grupos.append(self.falhos())
        for itens in grupos:
            for item in itens:
                try:
                    _com_retry_windows(functools.partial(os.remove, item.caminho))
                    total += 1
                except OSError:
                    pass  # já apagado por outro Atalho: segue para o próximo
        return total

    def remover(self, alvo: str) -> Item | None:
        """Remove um item: posição entre os esperando (1..N) ou o link.

        Link remove pendente ou falho correspondente; item em andamento
        nunca é removido por aqui (quem baixa decide o destino dele).
        Devolve o item removido, ou None se não achou.
        """
        self._snapshot_pendentes = None
        texto = str(alvo).strip()
        pendentes = self.pendentes()
        escolhido: Item | None = None
        if texto.isdigit():
            posicao = int(texto)
            if 1 <= posicao <= len(pendentes):
                escolhido = pendentes[posicao - 1]
        else:
            chave = chave_geral(texto)
            candidatos = pendentes + self.falhos()
            if chave is not None:
                escolhido = next(
                    (item for item in candidatos if chave_geral(item.link) == chave),
                    None,
                )
            else:
                # Sem chave (ex.: mix do Tidal ou lista): primeiro a
                # fonte exata — caminho local pode ter `#`/`?` no nome
                # e o rótulo curto apagaria o item errado. Depois, o
                # caminho local resolvido da pasta atual (a lista que
                # falhou guarda o absoluto; `remover lista.txt` na
                # mesma pasta encontra) e a forma de URL que a
                # listagem mostra (sem esquema/query), só contra
                # candidatos http(s).
                escolhido = next(
                    (item for item in candidatos if item.link == texto), None
                )
                if escolhido is None and not texto.lower().startswith(
                    ("http://", "https://")
                ):
                    resolvido = os.path.abspath(texto)
                    escolhido = next(
                        (
                            item
                            for item in candidatos
                            if os.path.isabs(item.link) and item.link == resolvido
                        ),
                        None,
                    )
                if escolhido is None:
                    # Endereço abreviado só remove se for único: dois
                    # links que diferem só pela query mostram o mesmo
                    # texto na listagem e apagar o primeiro seria
                    # apagar o item errado.
                    curto = link_curto(texto, 10_000)
                    iguais = [
                        item
                        for item in candidatos
                        if item.link.lower().startswith(("http://", "https://"))
                        and link_curto(item.link, 10_000) == curto
                    ]
                    if len(iguais) == 1:
                        escolhido = iguais[0]
        if escolhido is None:
            return None
        try:
            _com_retry_windows(functools.partial(os.remove, escolhido.caminho))
        except OSError:
            return None  # sumiu entre listar e apagar: nada a remover
        return escolhido

    # -- migração da fila antiga do Qobuz -----------------------------------
    ARQUIVO_MIGRADA = "migrada-para-fila-unica.json"

    def falhos_projetados(self) -> list[Item]:
        """Falhos das filas antigas como a migração os importaria, sem gravar.

        P/ a simulação numerar igual ao retry real (que migra antes):
        mesma deduplicação por link+perfil, mesma ordem/nome de destino.
        """
        fontes = self._antigas
        if fontes is None:
            fontes = _diretorios_antigos_qobuz() if self._migrar else []
        destino = os.path.abspath(self.dir)
        pendentes, andamento, falhos = self._listar_sem_migrar()
        chaves = {
            (chave, item.perfil)
            for item in [*pendentes, *andamento, *falhos]
            if (chave := chave_geral(item.link)) is not None
        }
        nomes_usados = {i.nome for i in [*pendentes, *andamento, *falhos]}
        projetados: list[Item] = []
        for pasta, perfil_pasta in fontes:
            if os.path.abspath(pasta) == destino or not os.path.isdir(pasta):
                continue
            marca = os.path.join(pasta, self.ARQUIVO_MIGRADA)
            ja_importados: set[str] = set()
            try:
                with open(marca, encoding="utf-8") as arquivo:
                    bruto = json.load(arquivo)
                if isinstance(bruto, dict):
                    ja_importados = {str(n) for n in bruto.get("arquivos", []) if n}
            except (OSError, ValueError):
                ja_importados = set()
            try:
                nomes = sorted(os.listdir(pasta))
            except OSError:
                continue
            for nome in nomes:
                if not nome.endswith(SUFIXO_FALHOU) or nome in ja_importados:
                    continue
                item = self._ler(nome, "falhou", pasta=pasta)
                if item is None:
                    continue
                chave = chave_geral(item.link)
                if chave is None:
                    continue
                perfil_item = item.perfil or perfil_pasta
                if (chave, perfil_item) in chaves:
                    continue
                chaves.add((chave, perfil_item))
                item.programa = item.programa or chave[0]
                item.perfil = perfil_item
                base = nome[: -len(SUFIXO_FALHOU)]
                prefixo = base.partition("-")[0]
                if not (
                    len(prefixo) == 20 and prefixo.isascii() and prefixo.isdecimal()
                ):
                    # Migração geraria instante novo (fim da fila); na
                    # projeção, nome ordenável depois dos existentes.
                    maior = max(
                        (
                            int(n.partition("-")[0])
                            for n in nomes_usados
                            if len(n.partition("-")[0]) == 20
                            and n.partition("-")[0].isdecimal()
                        ),
                        default=0,
                    )
                    base = f"{maior + 1 + len(projetados):020d}-projetado"
                nome_destino = base + SUFIXO_FALHOU
                while nome_destino in nomes_usados:
                    prefixo, _, resto = base.partition("-")
                    if len(prefixo) == 20 and prefixo.isdecimal():
                        base = (
                            f"{int(prefixo) + 1:020d}-{resto}"
                            if resto
                            else f"{int(prefixo) + 1:020d}"
                        )
                    else:
                        base = base + "-migrado"
                    nome_destino = base + SUFIXO_FALHOU
                nomes_usados.add(nome_destino)
                item.nome = nome_destino
                projetados.append(item)
        return projetados

    def importar_antigas(self, fontes: list[tuple[str, str]] | None = None) -> int:
        """Importa a fila antiga do Qobuz p/ a única, sem perda nem duplicar.

        Fontes: pasta `fila/` antiga do perfil padrão e de cada perfil
        (perfil gravado no item importado). Pendente/falho mantêm estado e
        ordem de chegada (instante do nome); `.andamento` órfão volta a
        pendente. Link já na fila única (migração do núcleo, outra porta)
        não duplica. A pasta antiga fica intacta como backup, com a marca
        `migrada-para-fila-unica.json` listando os arquivos já importados:
        rodar de novo não ressuscita item concluído, e arquivo novo que
        uma versão antiga gravar depois entra na próxima leitura.
        Só roda sem consumidor ativo (com um rodando, adia p/ a próxima).
        Devolve quantos itens entraram agora.
        """
        self._migrou = True  # a própria importação lê a fila nova
        if self.esta_ativo():
            return 0
        if fontes is None:
            fontes = (
                self._antigas
                if self._antigas is not None
                else _diretorios_antigos_qobuz()
            )
        # Nomes já na fila única (qualquer estado) p/ não duplicar o que o
        # núcleo ou outra porta já trouxe.
        existentes = {
            (chave, item.perfil)
            for item in self.pendentes() + self.em_andamento() + self.falhos()
            if (chave := chave_geral(item.link)) is not None
        }
        importados = 0
        for pasta_antiga, perfil in fontes:
            if os.path.abspath(pasta_antiga) == os.path.abspath(self.dir):
                continue  # variável antiga apontando p/ cá: já é a única
            try:
                nomes = sorted(os.listdir(pasta_antiga))
            except OSError:
                continue
            marca = os.path.join(pasta_antiga, self.ARQUIVO_MIGRADA)
            ja_importados: set[str] = set()
            try:
                with open(marca, encoding="utf-8") as arquivo:
                    bruto = json.load(arquivo)
                if isinstance(bruto, dict):
                    ja_importados = {str(n) for n in bruto.get("arquivos", []) if n}
            except (OSError, ValueError):
                ja_importados = set()
            novos_marcados: list[str] = []
            for nome in nomes:
                sufixo = next(
                    (
                        suf
                        for suf in (
                            SUFIXO_PENDENTE,
                            SUFIXO_ANDAMENTO,
                            SUFIXO_FALHOU,
                        )
                        if nome.endswith(suf)
                    ),
                    None,
                )
                if sufixo is None or nome in ja_importados:
                    continue
                try:
                    with open(
                        os.path.join(pasta_antiga, nome), encoding="utf-8"
                    ) as arquivo:
                        dados = _ler_item_texto(arquivo.read())
                except OSError:
                    continue
                if dados is None or chave_geral(dados["link"]) is None:
                    continue  # ilegível/não é link: fica no backup, sem sumir
                chave = chave_geral(dados["link"])
                assert chave is not None
                novos_marcados.append(nome)
                if (chave, dados["perfil"] or perfil) in existentes:
                    continue  # já está na única: só marca como importado
                estado_sufixo = (
                    SUFIXO_FALHOU if sufixo == SUFIXO_FALHOU else SUFIXO_PENDENTE
                )
                base = nome[: -len(sufixo)]
                prefixo = base.partition("-")[0]
                if not (
                    len(prefixo) == 20 and prefixo.isascii() and prefixo.isdecimal()
                ):
                    base = self._base_nova()
                destino = os.path.join(self.dir, base + estado_sufixo)
                if os.path.exists(destino):
                    # Mesmo instante já usado na única: um passo acima do
                    # maior, sem embaralhar quem já estava.
                    base = self._base_com_instante(self._maior_instante() + 1)
                    destino = os.path.join(self.dir, base + estado_sufixo)
                self._garantir()
                temporario = os.path.join(self.dir, f".tmp-{base}")
                with open(temporario, "w", encoding="utf-8") as arquivo:
                    arquivo.write(
                        _texto_item(
                            dados["link"],
                            dados["programa"] or chave[0],
                            dados["perfil"] or perfil,
                            dados["tentativas"],
                            dados["flags"],
                            dados["motivo"] if sufixo == SUFIXO_FALHOU else "",
                            dados.get("nome", ""),
                            parcial=dados.get("parcial") or {},
                            dados=dados.get("dados") or {},
                        )
                    )
                _com_retry_windows(functools.partial(os.replace, temporario, destino))
                existentes.add((chave, dados["perfil"] or perfil))
                importados += 1
            # Cache de nomes antigo entra no compartilhado (chave ganha o
            # programa; nome já presente na única nunca é apagado).
            self._importar_nomes_antigos(pasta_antiga)
            if novos_marcados:
                try:
                    temporario = marca + f".tmp-{uuid.uuid4().hex}"
                    with open(temporario, "w", encoding="utf-8") as arquivo:
                        json.dump(
                            {
                                "fila_unica": self.dir,
                                "arquivos": sorted(ja_importados | set(novos_marcados)),
                            },
                            arquivo,
                            ensure_ascii=False,
                        )
                    _com_retry_windows(functools.partial(os.replace, temporario, marca))
                except OSError as exc:
                    logger.debug("fila: sem marca de migração (%s)", exc)
        if importados:
            self._snapshot_pendentes = None
        return importados

    def _importar_nomes_antigos(self, pasta_antiga: str) -> None:
        try:
            with open(
                os.path.join(pasta_antiga, ARQUIVO_NOMES), encoding="utf-8"
            ) as arquivo:
                bruto = json.load(arquivo)
        except (OSError, ValueError):
            return
        if not isinstance(bruto, dict):
            return
        atuais = self.nomes()
        novos: dict[str, str] = {}
        for chave, nome in bruto.items():
            texto = str(nome).strip()
            if not texto:
                continue
            partes = str(chave).split(":")
            if len(partes) == 2:  # cache antigo do Qobuz: `album:id`
                indice = f"{PROGRAMA_LOCAL}:{partes[0]}:{partes[1]}"
            elif len(partes) == 3 and partes[0] in PROGRAMAS:
                indice = str(chave)
            else:
                continue
            if not atuais.get(indice):
                novos[indice] = texto
        if novos:
            self.guardar_nomes(novos)

    # -- marca "está rodando" ----------------------------------------------
    @property
    def _caminho_ativo(self) -> str:
        return os.path.join(self.dir, ARQUIVO_ATIVO)

    @property
    def token_ativo(self) -> str:
        """Token do dono da marca (p/ passar ao delegado), ou ``""``."""
        return self._token_ativo if self._reservou_ativo else ""

    def _token_da_marca(self) -> str:
        """Token gravado na marca `ativo` (``""`` = marca antiga/sem dono)."""
        try:
            with open(self._caminho_ativo, encoding="utf-8") as arquivo:
                linhas = arquivo.read().splitlines()
        except OSError:
            return ""
        return linhas[1].strip() if len(linhas) > 1 else ""

    def _gravar_marca(self, token: str) -> None:
        self._garantir()
        temporario = os.path.join(self.dir, f".tmp-ativo-{uuid.uuid4().hex}")
        with open(temporario, "w", encoding="utf-8") as arquivo:
            arquivo.write(f"{self._relogio():.0f}\n{token}\n")
        _com_retry_windows(lambda: os.replace(temporario, self._caminho_ativo))

    def reservar_ativo(self) -> bool:
        """Reserva a marca `ativo` ANTES de recuperar órfão/baixar.

        False se outro consumidor já detém a marca (recente): quem chama
        não mexe em `.andamento` alheio. A criação é exclusiva
        (``O_EXCL``); marca vencida é retirada e a criação repetida, então
        dois consumidores que largam juntos não reservam os dois.
        """
        if self.esta_ativo():
            return False
        token = uuid.uuid4().hex
        try:
            self._garantir()
            for _tentativa in range(3):
                try:
                    descritor = os.open(
                        self._caminho_ativo, os.O_CREAT | os.O_EXCL | os.O_WRONLY
                    )
                except FileExistsError:
                    if self.esta_ativo():
                        return False  # outro reservou/renovou agora
                    # Marca vencida (comando morto): retira e tenta de novo.
                    try:
                        os.rename(
                            self._caminho_ativo,
                            self._caminho_ativo + f".vencida-{uuid.uuid4().hex}",
                        )
                    except OSError:
                        return self.esta_ativo() is False and self._confirmar(token)
                    continue
                with os.fdopen(descritor, "w", encoding="utf-8") as arquivo:
                    arquivo.write(f"{self._relogio():.0f}\n{token}\n")
                return self._confirmar(token)
        except OSError as exc:
            logger.debug("fila: não consegui reservar a marca (%s)", exc)
        return False

    def _confirmar(self, token: str) -> bool:
        if self._token_da_marca() != token:
            return False  # outro consumidor venceu a corrida
        self._token_ativo = token
        self._reservou_ativo = True
        # Mesmo processo (vigia de saída forçada) e delegado encontram o
        # token do dono pelo ambiente, sem objeto compartilhado.
        os.environ[ENV_TOKEN_ATIVO] = token
        return True

    def marcar_ativo(self) -> None:
        """Renova a marca se ela é nossa (ou cria, sem dono recente).

        Marca recente de outro dono nunca é roubada: delegado renova com
        o token do consumidor (ambiente), consumidor renova com o token
        que reservou. Sem token e sem marca recente, cria uma nova (o
        caminho antigo de quem só marca presença).
        """
        try:
            dono = self._token_da_marca()
            if self.esta_ativo() and dono and dono != self._token_ativo:
                return  # marca alheia recente: não rouba
            if not self._token_ativo:
                self._token_ativo = uuid.uuid4().hex
                self._reservou_ativo = True
            self._gravar_marca(self._token_ativo)
        except OSError as exc:
            logger.debug("fila: não consegui renovar a marca (%s)", exc)

    def limpar_ativo(self) -> None:
        """Apaga a marca só se ela é nossa (token confere).

        Delegado (sessão externa, token herdado) nunca apaga a marca do
        consumidor; o próprio consumidor -- inclusive outro objeto no
        mesmo processo, com o token do ambiente -- apaga a sua.
        """
        if not self._token_ativo:
            return
        if not self._reservou_ativo and str(os.environ.get(ENV_SESSAO, "")).strip() in (
            "1",
            "true",
            "sim",
        ):
            return
        try:
            if self._token_da_marca() == self._token_ativo:
                _com_retry_windows(lambda: os.remove(self._caminho_ativo))
                if os.environ.get(ENV_TOKEN_ATIVO, "") == self._token_ativo:
                    os.environ.pop(ENV_TOKEN_ATIVO, None)
        except OSError:
            pass  # a marca já não existe: nada a limpar
        self._reservou_ativo = False

    def esta_ativo(self) -> bool:
        try:
            idade = self._relogio() - os.path.getmtime(self._caminho_ativo)
        except OSError:
            return False
        return idade <= ATIVO_VALIDADE_S


# ----------------------------------------------------------------------------
# Delegação: link do outro programa vai p/ o dono, em sessão externa
# ----------------------------------------------------------------------------
_INFO_PROGRAMA = {
    "qobuz": {
        "nome": "qobuz-dl-ultra",
        "pacote": "qobuz-dl-ultra",
        "comandos": ("qdl", "qobuz-dl"),
        "modulo": "qobuz_dl",
        "env_cmd": "ULTRA_DL_QOBUZ_CMD",
        "env_perfil": "QOBUZ_DL_PROFILE",
    },
    "tidal": {
        "nome": "tidal-dl-ultra",
        "pacote": "tidal-dl-ultra",
        "comandos": ("tdl", "tidal-dl"),
        "modulo": "tidal_dl",
        "env_cmd": "ULTRA_DL_TIDAL_CMD",
        "env_perfil": "TIDAL_DL_PROFILE",
    },
}


class ProgramaAusente(RuntimeError):
    """Programa dono do link não instalado (item vai p/ `.falhou`)."""


def _executavel_configurado(programa: str) -> str:
    """`executavel_<programa>` do config do ultra-dl / env, ou ``""``."""
    info = _INFO_PROGRAMA[programa]
    manual = os.environ.get(str(info["env_cmd"]), "").strip()
    if manual:
        return manual
    try:
        config = configparser.ConfigParser(interpolation=None)
        config.read(os.path.join(pasta_config_ultra(), "config.ini"), encoding="utf-8")
        for secao in ("geral", "DEFAULT"):
            if config.has_option(secao, f"executavel_{programa}"):
                return config.get(secao, f"executavel_{programa}").strip()
    except Exception:  # config ilegível: resolução segue pelo PATH/módulo
        pass
    return ""


def _dividir_comando_windows(comando: str) -> list[str]:
    """Divide comando configurado pelas regras de argv do Windows.

    Aspas agrupam (inclusive no meio do argumento, ex.:
    `--proxy="http://127.0.0.1:8080"`), barras invertidas só escapam
    aspas (2n barras + aspa = n barras e fecha/abre grupo; 2n+1 = n
    barras e aspa literal).
    """
    partes: list[str] = []
    atual: list[str] = []
    em_aspas = False
    tem_token = False
    i = 0
    while i < len(comando):
        c = comando[i]
        if c == "\\":
            j = i
            while j < len(comando) and comando[j] == "\\":
                j += 1
            barras = j - i
            if j < len(comando) and comando[j] == '"':
                atual.append("\\" * (barras // 2))
                if barras % 2:
                    atual.append('"')
                else:
                    em_aspas = not em_aspas
                i = j + 1
            else:
                atual.append("\\" * barras)
                i = j
            tem_token = True
        elif c == '"':
            em_aspas = not em_aspas
            tem_token = True
            i += 1
        elif c in " \t" and not em_aspas:
            if tem_token:
                partes.append("".join(atual))
                atual, tem_token = [], False
            i += 1
        else:
            atual.append(c)
            tem_token = True
            i += 1
    if tem_token:
        partes.append("".join(atual))
    return partes


def resolver_programa(programa: str) -> list[str] | None:
    """Comando do programa dono, ou None se não instalado.

    Mesma ordem do orquestrador do ultra-core: config/env explícito ->
    comando curto/longo no PATH -> módulo Python instalado (a-Shell).
    Programa desconhecido (item sem dono) devolve None, sem KeyError.
    """
    info = _INFO_PROGRAMA.get(programa)
    if info is None:
        return None
    explicito = _executavel_configurado(programa)
    if explicito:
        try:
            # No Windows, shlex POSIX come as barras invertidas do caminho
            # (C:\\...\\tdl.exe) e o não-POSIX não trata aspas no meio do
            # argumento (--proxy="http://..."): parser de argv do Windows.
            partes = (
                _dividir_comando_windows(explicito)
                if os.name == "nt"
                else shlex.split(explicito)
            )
        except ValueError:
            return None
        if partes and shutil.which(partes[0]):
            return partes
        if partes and os.path.isfile(os.path.expanduser(partes[0])):
            return [os.path.expanduser(partes[0]), *partes[1:]]
        return None
    comandos = info["comandos"]
    for comando in comandos if isinstance(comandos, tuple) else ():
        caminho = shutil.which(str(comando))
        if caminho:
            return [caminho]
    try:
        if importlib.util.find_spec(str(info["modulo"])) is not None:
            return [sys.executable, "-m", str(info["modulo"])]
    except Exception:  # módulo quebrado não conta como instalado
        pass
    return None


def instrucao_instalacao(programa: str) -> str:
    """Motivo curto + comando exato p/ instalar o dono e repetir."""
    info = _INFO_PROGRAMA[programa]
    return (
        f"{info['nome']} não está instalado; instale com: "
        f"pip install -U {info['pacote']} "
        f"(depois: qobuz-dl retry)"
    )


# Flags guardadas que não baixam nada: ajuda/versão saem com código 0
# sem resultado e simulação/tag-only não concluem o pedido. Item com
# uma delas vira falho com instrução, nunca some da fila como sucesso.
FLAGS_QUE_NAO_BAIXAM = ("--help", "-h", "--version", "-V", "--dry-run", "--tag-only")


def flag_que_nao_baixa(flags: Iterable[str]) -> str:
    """A primeira flag guardada que impede o download, ou ``""``."""
    return next((f for f in flags if f in FLAGS_QUE_NAO_BAIXAM), "")


def tem_destino_guardado(flags: Iterable[str]) -> bool:
    """True se as flags já pedem pasta (`-d PASTA`, `-dPASTA`, `--directory=PASTA`)."""
    return any(
        flag in ("-d", "--directory")
        or flag.startswith(("-d=", "--directory="))
        or (flag.startswith("-d") and len(flag) > 2 and not flag.startswith("--"))
        for flag in flags
    )


def comando_delegacao(
    item: Item, *, sessao_atalho: bool = True, extra_flags: Iterable[str] = ()
) -> list[str]:
    """Linha de comando do dono p/ um item (levanta ProgramaAusente).

    Item sem dono (link que nenhum dos dois programas reconhece, ex.:
    mix do Tidal) não delega: RuntimeError com o motivo em texto puro,
    p/ o retry registrar a falha real em vez de um KeyError.
    """
    programa = item.dono
    if programa not in _INFO_PROGRAMA:
        raise RuntimeError(f"link não reconhecido: {link_curto(item.link)}")
    base = resolver_programa(programa)
    if base is None:
        raise ProgramaAusente(instrucao_instalacao(programa))
    comando = list(base)
    if item.perfil:
        comando += ["--perfil", item.perfil]
    comando += ["dl"]
    if sessao_atalho:
        comando += ["--atalho", "--atalho-json"]
    comando += list(item.flags)
    # Restrições da rodada (--dry-run/--tag-only) valem também no dono:
    # simulação nunca vira download real no filho.
    comando += [str(flag) for flag in extra_flags if str(flag)]
    comando.append(item.link)
    return comando


def ambiente_delegacao(
    item: Item,
    indice: int,
    total: int,
    diretorio: str,
    resultado: str = "",
    modo: str = "",
    anel_base: tuple[int, int] = (0, 0),
    anel_escala: int = 0,
    token_ativo: str = "",
    dono_banner: bool = False,
    executados: tuple[int, int] | None = None,
) -> dict[str, str]:
    """Ambiente da sessão externa: posição na fila + perfil do item.

    `ULTRA_DL_FILA_SESSAO=1` e `ULTRA_DL_FILA_POSICAO=i/N` fazem o dono
    prefixar o banner com `Fila i/N ·`, suprimir o resumo do link e
    devolver só o JSON p/ o consumidor agregar. A pasta da fila vai junto
    p/ andamento/nomes serem os compartilhados; o perfil do consumidor
    nunca vaza p/ o dono (vale o do item, ou o padrão dele). A base do
    anel cumulativo (`ULTRA_DL_FILA_ANEL=n/m` + escala) faz o `progress`
    do dono continuar acima do maior `done` já enviado na rodada, e o
    token do dono da marca `ativo` faz o delegado renovar a marca do
    consumidor em vez de criar/roubar outra.
    """
    ambiente = dict(os.environ)
    ambiente["PYTHONIOENCODING"] = "utf-8"
    ambiente[ENV_SESSAO] = "1"
    ambiente[ENV_POSICAO] = f"{indice}/{total}"
    # Executados: posição na rodada que realmente roda (`retry 1`
    # com 2 falhos é 1/1, a POSICAO 1/2 é só o título). Dono novo
    # sem canal/SEM_DONE usa isto p/ decidir o `--done`.
    exec_indice, exec_total = executados or (indice, total)
    ambiente[ENV_EXECUTADOS] = f"{exec_indice}/{exec_total}"
    # Consumidor dono do banner (modo Atalho) fecha só no fim da
    # rodada: o delegado não manda `--done` no meio (devin). Sem
    # banner do consumidor, o filho fecha o que ele abriu.
    if dono_banner:
        ambiente["ULTRA_DL_FILA_SEM_DONE"] = "1"
    else:
        ambiente.pop("ULTRA_DL_FILA_SEM_DONE", None)
    base_n, base_m = int(anel_base[0]), int(anel_base[1])
    if base_n > 0 or base_m > 0:
        ambiente[ENV_ANEL] = f"{base_n}/{max(base_m, base_n)}"
    else:
        ambiente.pop(ENV_ANEL, None)
    if anel_escala > 0:
        ambiente[ENV_ANEL_ESCALA] = str(int(anel_escala))
    else:
        ambiente.pop(ENV_ANEL_ESCALA, None)
    token = token_ativo or str(ambiente.get(ENV_TOKEN_ATIVO, "")).strip()
    if token:
        ambiente[ENV_TOKEN_ATIVO] = token
    else:
        ambiente.pop(ENV_TOKEN_ATIVO, None)
    if modo:
        ambiente[ENV_MODO] = modo
    else:
        ambiente.pop(ENV_MODO, None)
    ambiente[ENV_FILA_DIR] = diretorio
    if resultado:
        ambiente[ENV_RESULTADO] = resultado
    info = _INFO_PROGRAMA.get(item.dono)
    if info is None:
        # Sem dono: nenhum perfil vaza p/ uma delegação que não existe.
        for outro in _INFO_PROGRAMA.values():
            ambiente.pop(str(outro["env_perfil"]), None)
        return ambiente
    env_perfil = str(info["env_perfil"])
    if item.perfil:
        ambiente[env_perfil] = item.perfil
    else:
        ambiente.pop(env_perfil, None)
    return ambiente


_LINHA_BARRA = re.compile(r"\d{1,3}%\|.*\|\s*[\d.,]+\s*[kMGTP]?i?B|^\s*⬇|^\s*↪")


def _detalhe_erro_delegado(erro: str) -> str:
    """Última linha útil do stderr do delegado, sem barra de progresso.

    Filho antigo/outro programa pode vazar linha tqdm (0%...100% com
    tamanhos/tempos) no stderr capturado; ela nunca é o motivo que
    entra no resumo total da fila.
    """
    for linha in reversed(re.split(r"[\r\n]+", str(erro or ""))):
        limpa = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", linha).strip()
        if limpa and not _LINHA_BARRA.search(limpa):
            return limpa[:160]
    return ""


def _extrair_json(texto: str) -> dict[str, Any]:
    """Última linha JSON do stdout do delegado ({} se não houver)."""
    for linha in reversed(str(texto or "").splitlines()):
        linha = linha.strip()
        if linha.startswith("{") and linha.endswith("}"):
            try:
                dados = json.loads(linha)
            except ValueError:
                continue
            if isinstance(dados, dict):
                return dados
    return {}


async def delegar_item(
    item: Item,
    indice: int,
    total: int,
    diretorio: str,
    *,
    sessao_atalho: bool = True,
    executar: Callable[..., Awaitable[Any]] | None = None,
    extra_flags: Iterable[str] = (),
    modo: str = "",
    anel_base: tuple[int, int] = (0, 0),
    anel_escala: int = 0,
    token_ativo: str = "",
    dono_banner: bool = False,
    executados: tuple[int, int] | None = None,
) -> dict[str, Any]:
    """Roda o programa dono p/ um item; devolve o JSON dele (ou {}).

    Levanta ProgramaAusente (sem dono instalado) e RuntimeError com o
    motivo quando o dono sai com erro SEM resultado aproveitável.
    Código 1 com JSON de itens = parcial (12/13 prontas): o JSON é lido
    e agregado, nunca descartado em favor de `saiu com código 1`.
    Ctrl+C/cancelamento mata o filho e propaga, p/ o item voltar à fila.
    """
    from qobuz_dl.downloads.executors import rodar

    comando = comando_delegacao(
        item, sessao_atalho=sessao_atalho, extra_flags=extra_flags
    )
    arquivo_resultado = ""
    if not sessao_atalho and executar is None:
        # Terminal: saída ao vivo herdada + resultado estruturado em
        # arquivo (download incompleto sai 0 no filho; sem isto o item
        # sumiria da fila em vez de ir p/ `.falhou`/`repetir`).
        arquivo_resultado = os.path.join(
            diretorio, f".resultado-{uuid.uuid4().hex}.json"
        )
    ambiente = ambiente_delegacao(
        item,
        indice,
        total,
        diretorio,
        resultado=arquivo_resultado,
        modo=modo,
        anel_base=anel_base,
        anel_escala=anel_escala,
        token_ativo=token_ativo,
        dono_banner=dono_banner,
        executados=executados,
    )
    try:
        if executar is not None:  # costura de teste
            codigo, saida, erro = await executar(comando, ambiente)
        elif _eh_ios():
            codigo, saida, erro = await _rodar_ios(
                comando, ambiente, diretorio, capturar=sessao_atalho
            )
        elif sessao_atalho:
            codigo, saida, erro = await _rodar_capturando(comando, ambiente)
        else:
            codigo = await _rodar_herdando(comando, ambiente)
            saida, erro = "", ""
        dados = _extrair_json(saida)
        if arquivo_resultado and not dados:
            try:

                def _ler_resultado() -> Any:
                    with open(arquivo_resultado, encoding="utf-8") as arquivo:
                        return json.load(arquivo)

                bruto = await rodar("scan", _ler_resultado)
                if isinstance(bruto, dict):
                    dados = bruto
            except (OSError, ValueError):
                dados = {}  # dono antigo sem o canal: vale o código de saída
    finally:
        if arquivo_resultado:
            try:
                await rodar("escrita", os.remove, arquivo_resultado)
            except OSError:
                pass
    itens_dados = dados.get("itens")
    aproveitavel = bool(
        (isinstance(itens_dados, list) and itens_dados)
        or dados.get("total")
        or dados.get("faixas")
    )
    if codigo != 0 and not aproveitavel:
        detalhe = _detalhe_erro_delegado(erro)
        raise RuntimeError(
            detalhe or f"{_INFO_PROGRAMA[item.dono]['nome']} saiu com código {codigo}"
        )
    if dados.get("ok") is False and not aproveitavel:
        raise RuntimeError("faixas com falha ou álbum incompleto")
    if codigo != 0:
        # JSON completo (13/13, sem falha) vence código 1: sucesso
        # completo não vira falha (caso real do Atalho).
        completo = bool(detalhe_do_json(dados)["completo"])
        dados = {**dados, "ok": completo, "codigo_saida": codigo}
    return dados


def _nome_dos_dados(dados: dict[str, Any]) -> str:
    """Nome do JSON do dono (item ou primeiro lançamento), ou ``""``."""
    if dados.get("nome"):
        return _texto_puro(dados["nome"])
    itens = dados.get("itens")
    if isinstance(itens, list):
        for item in itens:
            if isinstance(item, dict) and item.get("nome"):
                return _texto_puro(item["nome"])
    return ""


def _motivo_dos_dados(dados: dict[str, Any], programa: str = "") -> str:
    """Motivo curto do parcial/falha a partir do JSON do dono."""
    detalhe = detalhe_do_json(dados)
    if detalhe["completo"]:
        return ""
    if (
        dados.get("ok") is not False
        and not detalhe["falhas"]
        and not detalhe["faltaram"]
    ):
        return ""
    if detalhe["faltaram"] or detalhe["login_expirado"] or detalhe["motivo"]:
        return motivo_do_detalhe(detalhe, programa)
    total, falhas = int(detalhe["total"]), int(detalhe["falhas"])
    if total and falhas and total > falhas:
        return f"parcial: {total - falhas}/{total} prontas, {falhas} falha(s)"
    return "faixas com falha ou álbum incompleto"


def _eh_ios() -> bool:
    casa = os.path.expanduser("~")
    return sys.platform == "ios" or (
        sys.platform == "darwin"
        and "/Containers/Data/Application/" in casa.replace("\\", "/")
    )


async def _rodar_ios(
    comando: list[str],
    ambiente: dict[str, str],
    diretorio: str,
    *,
    capturar: bool,
) -> tuple[int, str, str]:
    """Delegação no a-Shell: subprocesso não existe, `os.system` sim.

    O a-Shell (ios_system) não abre processo filho Python; comando de
    shell via `os.system` é o caminho suportado (é assim que o `progress`
    do banner funciona). Roda na thread principal (a única registrada no
    ios_system), com as variáveis da sessão prefixadas e, no Atalho, a
    saída redirecionada p/ arquivo p/ extrair o JSON. O delegado renova a
    marca `ativo` enquanto roda (o batimento daqui fica bloqueado).
    """
    from qobuz_dl.downloads.executors import rodar

    await rodar("escrita", os.makedirs, diretorio, exist_ok=True)
    arquivo_saida = os.path.join(diretorio, f".delegado-{uuid.uuid4().hex}.log")
    arquivo_erro = arquivo_saida + ".erro"
    variaveis = {
        chave: valor
        for chave, valor in ambiente.items()
        if chave.startswith(("ULTRA_DL_", "QOBUZ_DL_PROFILE", "TIDAL_DL_PROFILE"))
        or chave == "PYTHONIOENCODING"
    }
    # Perfil do padrão = variável vazia explícita: ausente herdaria o
    # perfil nomeado do consumidor no shell do a-Shell.
    for chave in ("QOBUZ_DL_PROFILE", "TIDAL_DL_PROFILE"):
        variaveis.setdefault(chave, "")
    prefixo = " ".join(
        f"{chave}={shlex.quote(valor)}" for chave, valor in variaveis.items()
    )
    linha = " ".join(shlex.quote(parte) for parte in comando)
    if prefixo:
        linha = f"{prefixo} {linha}"
    if capturar:
        linha += f" > {shlex.quote(arquivo_saida)} 2> {shlex.quote(arquivo_erro)}"
    # Renovador da marca `ativo` fora do laço bloqueado: a partida do
    # delegado (login/índice) pode passar da validade da marca.
    parar = threading.Event()

    def _renovar() -> None:
        fila_local = Fila(diretorio)
        # Renova a marca do consumidor (token dele), nunca cria outra.
        fila_local._token_ativo = str(ambiente.get(ENV_TOKEN_ATIVO, "")).strip()
        while not parar.wait(5.0):
            fila_local.marcar_ativo()

    renovador = thread_isolada(_renovar, daemon=True)
    renovador.start()
    try:
        # No a-Shell, os.system encaminha para ios_system e precisa rodar
        # na thread principal; movê-lo ao pool impede o comando de abrir.
        # async-audit: accept[async-bloqueio] — ios_system exige a thread principal no a-Shell; o offload falha.
        estado = os.system(linha)
    finally:
        parar.set()
        renovador.join(timeout=1.0)
    codigo = (
        os.waitstatus_to_exitcode(estado)
        if hasattr(os, "waitstatus_to_exitcode")
        else estado
    )
    saida = erro = ""
    if capturar:

        def _ler_e_remover_arquivos() -> tuple[str, str]:
            textos = []
            for caminho in (arquivo_saida, arquivo_erro):
                try:
                    with open(caminho, encoding="utf-8", errors="replace") as arquivo:
                        textos.append(arquivo.read())
                except OSError:
                    textos.append("")
                try:
                    os.remove(caminho)
                except OSError:
                    pass
            return textos[0], textos[1]

        saida, erro = await rodar("scan", _ler_e_remover_arquivos)
    return int(codigo or 0), saida, erro


async def _rodar_capturando(
    comando: list[str], ambiente: dict[str, str]
) -> tuple[int, str, str]:
    try:
        processo = await asyncio.create_subprocess_exec(
            *comando,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=ambiente,
        )
    except (NotImplementedError, OSError):
        # a-Shell/plataforma sem subprocess assíncrono: thread com o síncrono.
        def _sincrono() -> tuple[int, str, str]:
            feito = subprocess.run(
                comando,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=ambiente,
                check=False,
            )
            return feito.returncode, feito.stdout, feito.stderr

        return await asyncio.to_thread(_sincrono)
    try:
        saida_b, erro_b = await processo.communicate()
    except (asyncio.CancelledError, KeyboardInterrupt):
        processo.terminate()
        try:
            await asyncio.wait_for(processo.wait(), timeout=5)
        except Exception:
            processo.kill()
        raise
    return (
        int(processo.returncode or 0),
        saida_b.decode("utf-8", "replace"),
        erro_b.decode("utf-8", "replace"),
    )


async def _rodar_herdando(comando: list[str], ambiente: dict[str, str]) -> int:
    try:
        processo = await asyncio.create_subprocess_exec(*comando, env=ambiente)
    except (NotImplementedError, OSError):
        return await asyncio.to_thread(
            lambda: subprocess.run(comando, env=ambiente, check=False).returncode
        )
    try:
        return int(await processo.wait() or 0)
    except (asyncio.CancelledError, KeyboardInterrupt):
        processo.terminate()
        try:
            await asyncio.wait_for(processo.wait(), timeout=5)
        except Exception:
            processo.kill()
        raise


# ----------------------------------------------------------------------------
# Consumidor: roda dentro do `dl`
def _flags_da_falha(
    item: Item, flags_falha: Iterable[str], destino_nativo: str
) -> list[str]:
    """Flags gravadas no falho; destino só p/ item baixado nativamente
    (delegado mantém o destino do dono, nunca o do Qobuz)."""
    flags = [str(flag) for flag in flags_falha]
    if (
        destino_nativo
        and item.dono == PROGRAMA_LOCAL
        and item.perfil == perfil_ambiente(PROGRAMA_LOCAL)
        and not tem_destino_guardado(flags)
        and not tem_destino_guardado(item.flags)
    ):
        flags += ["-d", destino_nativo]
    return flags


# ----------------------------------------------------------------------------
async def consumir(
    baixar: Callable[[list[str]], Awaitable[Any]],
    iniciais: Iterable[str] = (),
    fila: Fila | None = None,
    ao_link: Callable[[int, int, int], None] | None = None,
    problemas: Callable[[], int] | None = None,
    ao_falhar: Callable[[str], None] | None = None,
    batimento: float = BATIMENTO_S,
    *,
    delegar: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    sessao_atalho: bool = False,
    ao_item: (
        Callable[[Item, int, int, int], tuple[tuple[int, int], int] | None] | None
    ) = None,
    ao_item_fim: Callable[[ItemResultado], None] | None = None,
    restricoes: Iterable[str] = (),
    detalhe_de: Callable[[Item | None], dict[str, Any]] | None = None,
    flags_falha: Iterable[str] = (),
    destino_nativo: str = "",
) -> Resultado:
    """Esvazia a fila única, um link por vez, na ordem global de chegada.

    * Link do Qobuz baixa nativamente (`baixar([link])`); link do Tidal é
      delegado ao programa dono (`delegar`, padrão: subprocesso em sessão
      externa do Atalho quando `sessao_atalho`), intercalado na ordem.
    * Link adicionado durante a rodada, por qualquer porta, entra nela.
    * Um consumidor só: marca `ativo` compartilhada (`FilaOcupada`).
    * Falha (inclusive dono não instalado, com instrução) vai p/ `.falhou`
      e a fila segue; `qobuz-dl retry` baixa o que faltou (`repetir`
      só devolve). Ctrl+C devolve o item à fila.
    * `ao_link(i, total, esperando)` avisa o banner; `ao_item`/`ao_item_fim`
      alimentam o anel cumulativo da rodada e o resumo final único.
    """
    f = fila or Fila()
    f._antes_de_ler()  # importa a fila antiga (só sem consumidor ativo)
    # Reserva ANTES de recuperar órfão: `.andamento` de outro consumidor
    # vivo nunca volta à fila pelas nossas mãos.
    if not f.reservar_ativo():
        raise FilaOcupada(
            "Outro download da fila já está rodando "
            f"(se ele foi encerrado, aguarde {ATIVO_VALIDADE_S:.0f} s)."
        )
    voltaram = f.recuperar_andamento()
    if voltaram:
        logger.debug("fila: %d link(s) de uma execução anterior voltaram", voltaram)

    async def _bater() -> None:
        while True:
            await asyncio.sleep(batimento)
            f.marcar_ativo()

    coracao = asyncio.get_running_loop().create_task(_bater())
    resultado = Resultado()

    # Dedup da rodada: mesmo pedido (programa+tipo+id+perfil) uma vez só,
    # em qualquer forma do link -- inicial repetido, ou inicial que já
    # está pendente na fila, não baixa de novo nem duplica no resumo.
    # Perfil diferente continua sendo outro pedido.
    def identidade_pedido(
        chave: tuple[str, str, str], perfil: str, flags: Iterable[str]
    ) -> tuple[tuple[str, str, str], str, tuple[str, ...]]:
        # Mesmo link+perfil com opções diferentes (destino/qualidade)
        # são pedidos diferentes: dedup nunca apaga o destino pedido.
        return (chave, perfil, tuple(str(flag) for flag in flags))

    pendentes_chaves = {
        identidade_pedido(chave, item.perfil, item.flags)
        for item in f.pendentes()
        if (chave := chave_geral(item.link)) is not None
    }
    restantes = []
    vistos_iniciais: set[tuple[tuple[str, str, str], str, tuple[str, ...]]] = set()
    for bruto in iniciais:
        link_inicial = str(bruto)
        chave_inicial = chave_geral(link_inicial)
        if chave_inicial is not None:
            # Explícito sem flags guardadas: só combina com pendente
            # também sem opções -- pendente com destino próprio não
            # substitui o download pedido no comando (prioridade e
            # destino da sessão valem p/ o explícito).
            identidade = identidade_pedido(
                chave_inicial, perfil_ambiente(chave_inicial[0]), ()
            )
            if identidade in vistos_iniciais or identidade in pendentes_chaves:
                continue
            vistos_iniciais.add(identidade)
        restantes.append(link_inicial)
    vistos_rodada: set[tuple[tuple[str, str, str], str, tuple[str, ...]]] = set()
    delegar_efetivo = delegar or delegar_item
    restricoes_lista = [str(flag) for flag in restricoes if str(flag)]
    simulacao = "--dry-run" in restricoes_lista
    # Simulação: item fica retido em `.andamento` até o fim da rodada e
    # volta a pendente — devolver na hora o reivindicaria de novo em loop.
    retidos: list[Item] = []
    try:
        while True:
            item: Item | None = None
            if restantes:
                link = restantes.pop(0)
                chave = chave_geral(link)
                item_virtual = Item(
                    "",
                    "",
                    link,
                    "pendente",
                    programa=_dono_fonte_inicial(link),
                    perfil=(
                        perfil_ambiente(_dono_fonte_inicial(link))
                        if _dono_fonte_inicial(link)
                        else ""
                    ),
                )
            else:
                item = f.reivindicar()
                if item is None:
                    break
                link = item.link
                item_virtual = item
            chave_rodada = chave_geral(link)
            if chave_rodada is not None:
                identidade_rodada = identidade_pedido(
                    chave_rodada, item_virtual.perfil, item_virtual.flags
                )
                if identidade_rodada in vistos_rodada:
                    # Repetido legado/que entrou durante a rodada: o
                    # pedido já foi atendido nesta rodada (sucesso ou
                    # falho p/ retry); sai da fila sem baixar de novo.
                    if item is not None:
                        if simulacao:
                            retidos.append(item)
                        else:
                            f.concluir(item)
                    continue
                vistos_rodada.add(identidade_rodada)
            resultado.links += 1
            esperando = len(restantes) + f.contar_pendentes()
            total = resultado.links + esperando
            # Nome antes de baixar: item que entrou por outra porta
            # (ultra-core não consulta o dono) pode estar com o cache
            # vazio e link sem trecho legível (`play.qobuz.com/album/<id>`).
            # Pergunta ao dono com prazo curto e grava em `nomes.json`;
            # falha degrada (banner/resumo seguem, motivo fica registrado)
            # e slug nunca é gravado como nome real do item.
            if chave_geral(link) is not None and not _texto_puro(
                item_virtual.nome_legivel
            ):
                nome_real = f.nome_do_link(link, rede=True, usar_slug=False)
                if nome_real:
                    item_virtual.nome_legivel = nome_real
            if ao_link is not None:
                ao_link(resultado.links, total, esperando)
            anel_base: tuple[int, int] = (0, 0)
            anel_escala = 0
            if ao_item is not None:
                # O banner devolve a base cumulativa do anel p/ o
                # delegado continuar acima do maior `done` da rodada.
                retorno = ao_item(item_virtual, resultado.links, total, esperando)
                if isinstance(retorno, tuple) and len(retorno) == 2:
                    anel_base, anel_escala = retorno
            antes = problemas() if problemas is not None else 0
            motivo = ""
            dados: dict[str, Any] = {}
            try:
                bloqueada = flag_que_nao_baixa(item_virtual.flags)
                if bloqueada:
                    raise RuntimeError(
                        f"flag {bloqueada} do item não baixa: remova a flag "
                        "e rode `qobuz-dl retry` de novo"
                    )
                if item_virtual.dono == "tidal" or (
                    item_virtual.dono == PROGRAMA_LOCAL
                    and item is not None
                    and (
                        item_virtual.perfil != perfil_ambiente(PROGRAMA_LOCAL)
                        or item_virtual.flags
                    )
                ):
                    # Outro programa, o próprio com outro perfil
                    # (inclusive item do padrão consumido por perfil
                    # nomeado) ou item com flags guardadas: quem baixa é
                    # o dono, com o perfil e as flags do item -- a sessão
                    # nativa não reaplica qualidade/pasta/opções do item,
                    # então delegar é o que garante o pedido como feito.
                    extras = list(restricoes_lista)
                    if (
                        item_virtual.dono == PROGRAMA_LOCAL
                        and item_virtual.perfil == perfil_ambiente(PROGRAMA_LOCAL)
                        and destino_nativo
                        and not tem_destino_guardado(item_virtual.flags)
                    ):
                        # Mesmo perfil delegado só pelas flags: o destino
                        # da sessão (`dl -d PASTA @fila`) continua valendo
                        # se o item não pediu pasta própria.
                        extras += ["-d", destino_nativo]
                    dados = await delegar_efetivo(
                        item_virtual,
                        resultado.links,
                        total,
                        f.dir,
                        sessao_atalho=sessao_atalho,
                        dono_banner=sessao_atalho,
                        extra_flags=extras,
                        anel_base=anel_base,
                        anel_escala=anel_escala,
                        token_ativo=f.token_ativo,
                    )
                elif (
                    item_virtual.dono == PROGRAMA_LOCAL
                    or os.path.isfile(link)
                    or _eh_fonte_qobuz_relativa(link)
                ):
                    # Qobuz do perfil em vigor e arquivo de lista inicial
                    # (lista.txt): baixador nativo, como antes da fila única.
                    await baixar([link])
                else:
                    raise RuntimeError(f"link não reconhecido: {link_curto(link)}")
            except (asyncio.CancelledError, KeyboardInterrupt, SystemExit):
                if item is not None:
                    f.devolver(item)  # não foi baixado: continua na fila
                raise
            except ProgramaAusente as exc:
                motivo = str(exc)
                logger.warning("Fila: %s", motivo)
            except Exception as exc:
                motivo = (
                    f"{type(exc).__name__}: {exc}"
                    if not isinstance(exc, RuntimeError)
                    else str(exc)
                )
                logger.warning("Falha ao baixar %s: %s", link_curto(link), exc)
            detalhe = detalhe_do_json(dados) if dados else {}
            if not detalhe and detalhe_de is not None:
                detalhe = detalhe_de(item)
            if not motivo and dados:
                motivo = _motivo_dos_dados(dados, item_virtual.dono)
            if (
                not motivo
                and item_virtual.dono == PROGRAMA_LOCAL
                and not dados
                and problemas is not None
                and problemas() > antes
            ):
                # Completo NÃO apaga problema: discografia com álbum que
                # falhou sem anunciar fecha a conta dos anunciados.
                motivo = (
                    motivo_do_detalhe(detalhe, item_virtual.dono)
                    if detalhe.get("faltaram") or detalhe.get("motivo")
                    else "faixas com falha ou álbum incompleto"
                )
            if motivo:
                motivo = motivo_com_instrucao(motivo, item_virtual.dono)
            if item is not None and detalhe:
                f.guardar_detalhe(item, detalhe)
            chave = chave_geral(link)
            # Nome, nesta ordem: JSON do dono -> cache da fila -> nome
            # aprendido gravado no item -> slug (Qobuz). Nunca só o ID
            # quando algum nome existe.
            nome_real = _texto_puro(
                _nome_dos_dados(dados)
                or str(detalhe.get("nome") or "")
                or f.nome_no_cache(link)
                or f.nome_do_item(item_virtual, usar_slug=False)
            )
            if nome_real == (chave[2] if chave else "") or (
                nome_real and nome_real == nome_do_slug(link)
            ):
                nome_real = ""  # slug/id e so exibicao, nunca nome confirmado
            # Slug é só exibição: gravá-lo no cache impediria `fila nome`
            # de buscar o nome real depois.
            nome = nome_real or f.nome_do_link(link, rede=False)
            if nome_real:
                f.guardar_nome_do_link(link, nome_real)
            registro = ItemResultado(
                link=link,
                programa=item_virtual.dono,
                tipo=chave[1] if chave else "",
                nome=nome,
                ok=not motivo,
                motivo=motivo,
                dados=dados,
                detalhe=detalhe,
            )
            resultado.itens.append(registro)
            if ao_item_fim is not None:
                ao_item_fim(registro)
            if motivo:
                resultado.falharam.append(link)
                if ao_falhar is not None:
                    ao_falhar(link)
                if item is not None and simulacao:
                    retidos.append(item)  # simulação não muda a fila
                elif item is not None:
                    for flag in _flags_da_falha(
                        item_virtual, flags_falha, destino_nativo
                    ):
                        if flag not in item.flags:
                            item.flags.append(flag)
                    f.falhar(item, registro.motivo or motivo, nome=nome_real)
                elif not simulacao:
                    f.registrar_falho(
                        link,
                        registro.motivo or motivo,
                        perfil=item_virtual.perfil,
                        nome=nome_real,
                        flags=_flags_da_falha(
                            item_virtual, flags_falha, destino_nativo
                        ),
                    )
            elif item is not None:
                if simulacao:
                    retidos.append(item)
                else:
                    item.parcial = {}
                    f.concluir(item)
    finally:
        for retido in retidos:
            f.devolver(retido)
        coracao.cancel()
        f.limpar_ativo()
    return resultado


def selecionar_falhos(
    fila: Fila, somente: int | None = None, *, simular: bool = False
) -> tuple[list[tuple[int, Item]], int]:
    """``[(posição entre os falhos, item)]`` e total de falhos.

    Simular é só leitura: órfão de retry morto conta como falho sem
    mover nada (com consumidor ativo, `.andamento` é download em
    curso e não entra) e falho da fila antiga é projetado sem
    importar. Fora da simulação, quem chama recupera o órfão antes
    (sob a marca `ativo`)."""
    if simular:
        _pendentes, andamento, falhos_locais = fila._listar_sem_migrar()
        orfaos = (
            []
            if fila.esta_ativo()
            else [i for i in andamento if i.origem_andamento == MODO_RETRY]
        )
        falhos = sorted(
            [*falhos_locais, *orfaos, *fila.falhos_projetados()], key=lambda i: i.nome
        )
    else:
        falhos = fila.falhos()
    total = len(falhos)
    if somente is None:
        return list(enumerate(falhos, start=1)), total
    if 1 <= somente <= total:
        return [(somente, falhos[somente - 1])], total
    return [], total


def falta_conhecida(item: Item) -> int:
    """Quantas faixas faltavam no parcial gravado (0 = desconhecido)."""
    faltaram = item.parcial.get("faltaram")
    if isinstance(faltaram, list) and faltaram:
        return len(faltaram)
    total, prontas = (
        _inteiro_detalhe(item.parcial, "total"),
        _inteiro_detalhe(item.parcial, "prontas"),
    )
    return total - prontas if total > prontas else 0


async def consumir_falhos(
    baixar_item: Callable[[Item, int, int], Awaitable[Any]],
    fila: Fila | None = None,
    *,
    somente: int | None = None,
    ao_link: Callable[[Item, int, int], None] | None = None,
    problemas: Callable[[], int] | None = None,
    detalhe_de: Callable[[Item], dict[str, Any]] | None = None,
    batimento: float = BATIMENTO_S,
) -> Resultado:
    """Retry: baixa de novo só os `.falhou`, um por vez, ordem original.

    Pendentes intocados; uma passada por item. Completou (inclusive
    JSON completo mesmo com código/problemas), sai da fila; faltou,
    continua `.falhou` com falta/motivo real e tentativas+1; login/
    dono ausente fica falho com instrução e os demais seguem; Ctrl+C
    devolve o atual a falho sem somar tentativa. Levanta
    `FilaOcupada` com outro consumidor ativo (avisa sem mexer) e
    `ValueError` se `somente` não apontar p/ um falho existente."""
    f = fila or Fila()
    f._antes_de_ler()  # importa a fila antiga (só sem consumidor ativo)
    # Reserva ANTES de recuperar órfão (ver `consumir`).
    if not f.reservar_ativo():
        raise FilaOcupada(
            "Outro download da fila já está rodando "
            f"(se ele foi encerrado, aguarde {ATIVO_VALIDADE_S:.0f} s)."
        )
    try:
        # Órfão de retry só aparece depois de recuperar; selecionar
        # depois da recuperação já enxerga o falho que voltou.
        f.recuperar_andamento()
        selecionados, total = selecionar_falhos(f, somente)
        if somente is not None and total and not selecionados:
            raise ValueError(
                f"retry {somente} não existe: a fila tem {total} falha(s) "
                f"(use qobuz-dl retry 1..{total} ou qobuz-dl retry para todas)"
            )
    except BaseException:
        f.limpar_ativo()
        raise

    async def _bater() -> None:
        while True:
            await asyncio.sleep(batimento)
            f.marcar_ativo()

    coracao = asyncio.get_running_loop().create_task(_bater())
    resultado = Resultado()
    # Dedup do retry: falho repetido (formas diferentes do mesmo link)
    # baixa uma vez; o repetido segue o desfecho do primeiro.
    desfecho_visto: dict[tuple[tuple[str, str, str], str, tuple[str, ...]], str] = {}
    try:
        for posicao, original in selecionados:
            item = f.reivindicar_falho(original)
            if item is None:
                continue  # sumiu/foi pego por outra porta: segue
            chave_vista = chave_geral(item.link)
            identidade_vista = (
                (chave_vista, item.perfil, tuple(item.flags))
                if chave_vista is not None
                else None
            )
            if identidade_vista is not None and identidade_vista in desfecho_visto:
                motivo_visto = desfecho_visto[identidade_vista]
                if motivo_visto:
                    f.falhar(item, motivo_visto)
                else:
                    item.parcial = {}
                    f.concluir(item)
                continue
            resultado.links += 1
            if ao_link is not None:
                ao_link(item, posicao, total)
            antes = problemas() if problemas is not None else 0
            motivo = ""
            try:
                await baixar_item(item, posicao, total)
            except (asyncio.CancelledError, KeyboardInterrupt, SystemExit):
                f.devolver_falho(item)
                resultado.cancelado = True
                resultado.codigo = 130
                resultado.falhos.append(item)
                raise
            except Exception as exc:
                motivo = str(exc) or f"{type(exc).__name__}: {exc}"
                logger.warning("Retry falhou em %s: %s", link_curto(item.link), exc)
            detalhe = detalhe_de(item) if detalhe_de is not None else {}
            # Completo NÃO apaga problema/exceção (discografia parcial).
            if not motivo and problemas is not None and problemas() > antes:
                motivo = (
                    motivo_do_detalhe(detalhe, item.dono)
                    if detalhe.get("faltaram") or detalhe.get("motivo")
                    else "faixas com falha ou álbum incompleto"
                )
            if motivo:
                motivo = motivo_com_instrucao(motivo, item.dono)
            chave = chave_geral(item.link)
            registro = ItemResultado(
                link=item.link,
                programa=item.dono,
                tipo=chave[1] if chave else "",
                nome=_texto_puro(detalhe.get("nome")) or f.nome_do_item(item),
                ok=not motivo,
                motivo=motivo,
                detalhe=detalhe,
            )
            resultado.itens.append(registro)
            if identidade_vista is not None:
                desfecho_visto[identidade_vista] = motivo
            if motivo:
                confirmado = _texto_puro(detalhe.get("nome")) or f.nome_do_item(
                    item, usar_slug=False
                )
                if confirmado == nome_do_slug(item.link):
                    confirmado = ""
                f.falhar(item, motivo, nome=confirmado)
                resultado.falharam.append(item.link)
                resultado.falhos.append(item)
                if not resultado.codigo:
                    resultado.codigo = 1
            else:
                item.parcial = {}
                f.concluir(item)
                resultado.concluidos.append(item)
    finally:
        coracao.cancel()
        f.limpar_ativo()
        f.limpar_andamento()
    return resultado


def _duracao_texto(segundos: float) -> str:
    total = int(segundos)
    if total < 1:
        return ""
    if total < 60:
        return f"{total} s"
    return f"{total // 60} min {total % 60:02d} s"


def resumo_retry_texto(
    resultado: Resultado,
    fila: Fila,
    detalhes: dict[int, dict[str, Any]] | None = None,
    duracoes: dict[int, float] | None = None,
) -> str:
    """Resumo final do retry, só texto puro (terminal e Atalho).

    ``✓ Retry · 13/13 faixas``, bloco por item com programa/tipo/
    nome e novas/já estavam; se faltar, faixa e motivo reais e a
    indicação de rodar `qobuz-dl retry` de novo depois."""
    detalhes = detalhes or {}
    duracoes = duracoes or {}
    concluidos, falhos = resultado.concluidos, resultado.falhos

    def det(item: Item) -> dict[str, Any]:
        return detalhes.get(id(item), {})

    prontas = sum(int(det(i).get("prontas") or 0) for i in concluidos + falhos)
    total_faixas = sum(int(det(i).get("total") or 0) for i in concluidos + falhos)

    def videos_de(item: Item) -> int:
        detalhe = det(item)
        if detalhe.get("videos"):
            return int(detalhe.get("videos") or 0)
        chave = chave_geral(item.link)
        return int(detalhe.get("total") or 0) if chave and chave[1] == "video" else 0

    total_videos = sum(videos_de(i) for i in concluidos + falhos)
    substantivo = (
        "vídeos"
        if total_videos and total_videos >= total_faixas
        else "itens"
        if total_videos
        else "faixas"
    )
    if resultado.cancelado:
        primeira = "⚠ Retry interrompido"
        if concluidos:
            primeira += f": {len(concluidos)} link(s) completos"
    elif not falhos and total_faixas and prontas >= total_faixas:
        primeira = f"✓ Retry · {total_faixas}/{total_faixas} {substantivo}"
    elif not falhos:
        primeira = f"✓ Retry · {len(concluidos)} link(s) completos"
    elif concluidos or prontas:
        primeira = "⚠ Retry parcial"
        primeira += (
            f" · {prontas}/{total_faixas} {substantivo}"
            if total_faixas
            else f": {len(concluidos)} de {resultado.links} link(s) completos"
        )
    else:
        primeira = f"⚠ Retry · 0 de {resultado.links} link(s) completos"
    linhas = [primeira, ""]
    for completo, itens in ((True, concluidos), (False, falhos)):
        for item in itens:
            detalhe = det(item)
            nome = _texto_puro(detalhe.get("nome")) or fila.nome_do_item(item)
            chave_item = chave_geral(item.link)
            rotulo = rotulo_com_nome(
                item.link,
                nome if nome and nome != (chave_item[2] if chave_item else "") else "",
            )
            etiqueta, _, resto = rotulo.partition("] ")
            sinal = "✓" if completo else "⚠"
            cabeca = f"{etiqueta}] {sinal} {resto}" if resto else f"{sinal} {rotulo}"
            partes: list[str] = []
            novas, ja = (
                int(detalhe.get("novas") or 0),
                int(detalhe.get("ja_estavam") or 0),
            )
            video_item = bool(chave_item and chave_item[1] == "video")
            novas_videos = int(detalhe.get("novas_videos") or 0) or (
                novas if video_item else 0
            )

            def texto_novas(
                novas: int = novas, novas_videos: int = novas_videos
            ) -> str:
                pedacos = []
                if novas - novas_videos:
                    n = novas - novas_videos
                    pedacos.append(f"{n} nova" if n == 1 else f"{n} novas")
                if novas_videos:
                    pedacos.append(
                        f"{novas_videos} novo"
                        if novas_videos == 1
                        else f"{novas_videos} novos"
                    )
                return " · ".join(pedacos)

            if completo:
                if novas:
                    partes.append(texto_novas())
                if ja:
                    partes.append(f"{ja} já estava" if ja == 1 else f"{ja} já estavam")
                if not partes and detalhe.get("total"):
                    nome_total = (
                        "vídeos"
                        if video_item
                        else "itens"
                        if detalhe.get("videos")
                        else "faixas"
                    )
                    partes.append(f"{detalhe['total']}/{detalhe['total']} {nome_total}")
            else:
                if detalhe.get("total") and detalhe.get("prontas"):
                    nome_total = (
                        "vídeos"
                        if video_item
                        else "itens"
                        if detalhe.get("videos")
                        else "faixas"
                    )
                    partes.append(
                        f"{detalhe['prontas']}/{detalhe['total']} {nome_total}"
                    )
                faltaram = detalhe.get("faltaram") or []
                if faltaram:
                    substantivo_falta = "vídeo" if video_item else "faixa"
                    plural_falta = "vídeos" if video_item else "faixas"
                    partes.append(
                        f"falta {len(faltaram)} {substantivo_falta}"
                        if len(faltaram) == 1
                        else f"faltam {len(faltaram)} {plural_falta}"
                    )
                if novas:
                    partes.append(texto_novas())
                if ja:
                    partes.append(f"{ja} já estava" if ja == 1 else f"{ja} já estavam")
                if not faltaram and item.motivo:
                    partes.append(item.motivo)
            tempo = _duracao_texto(duracoes.get(id(item), 0.0))
            if tempo:
                partes.append(tempo)
            linhas.append(cabeca)
            if partes:
                linhas.append("  " + " · ".join(partes))
            for falta in (detalhe.get("faltaram") or [])[:10]:
                if not isinstance(falta, dict):
                    continue
                numero = str(falta.get("numero") or "").strip()
                titulo_faixa = str(
                    falta.get("titulo") or falta.get("nome") or ""
                ).strip()
                rotulo_faixa = (
                    f"{numero.zfill(2)} {titulo_faixa}".strip()
                    if numero
                    else titulo_faixa
                )
                motivo_faixa = str(
                    falta.get("motivo") or falta.get("motivo_curto") or ""
                ).strip()
                texto = "  falhou"
                if rotulo_faixa:
                    texto += f": {rotulo_faixa}"
                if motivo_faixa:
                    texto += f" — {motivo_faixa}"
                linhas.append(texto)
    if falhos and not resultado.cancelado:
        linhas += ["", "rode `qobuz-dl retry` de novo depois para tentar o que faltou."]
    elif resultado.cancelado:
        linhas += [
            "",
            "O item interrompido continua falho: rode `qobuz-dl retry` para tentar de novo.",
        ]
    return "\n".join(linhas)


# ----------------------------------------------------------------------------
# Linha de comando:  python3 -m qobuz_dl.fila adicionar|listar|nome|repetir|retry|limpar|remover
# ----------------------------------------------------------------------------
def _texto_adicao(adicao: Adicao, nome: str = "") -> str:
    rotulo = rotulo_com_nome(adicao.link, nome)
    if adicao.resultado == "invalido":
        return (
            "Link não reconhecido: só álbum, faixa, playlist, artista ou "
            "gravadora do Qobuz, ou álbum, faixa, playlist, artista ou "
            f"vídeo do Tidal.\n{link_curto(adicao.link)}"
        )
    if adicao.resultado == "repetido":
        return f"Já está na fila (posição {adicao.posicao})\n{rotulo}"
    if adicao.resultado == "andamento":
        return f"Já está sendo baixado agora\n{rotulo}"
    if adicao.rodando:
        aviso = "Há um download em andamento: este link entra sozinho."
    else:
        aviso = "Nenhum download rodando: inicie o Long Command."
    return f"Na fila: posição {adicao.posicao}\n{rotulo}\n{aviso}"


def _aviso_sem_nome() -> str:
    """Linha final dizendo por que uma consulta de nome falhou (se falhou)."""
    motivo = ultimo_erro()
    return f"\n\nSem o nome: {motivo}" if motivo else ""


# Opções do próprio `adicionar` (não são flags guardadas): `--simular`,
# `--perfil`, `--proxy` e as de saída do Atalho/terminal. Opções de
# download/rede (`--max-workers` etc.) só são do comando antes do link;
# depois do link são flags guardadas no item, como no `udl fila
# adicionar` -- senão o ajuste pedido some sem aviso.
_OPCOES_ADICIONAR_SEM_VALOR = frozenset(
    {
        "--simular",
        "--atalho",
        "--atalho-json",
        "--no-color",
        "--quiet",
        "-v",
        "--verbose",
    }
)
_OPCOES_ADICIONAR_COM_VALOR = frozenset({"--perfil", "--profile", "--proxy"})
_OPCOES_DOWNLOAD_COM_VALOR = frozenset(
    {
        "--max-workers",
        "--concurrency",
        "--segment-workers",
        "--download-parts",
        "--ui",
        "--layout",
        "--interactive-layout",
        "--log-level",
    }
)


def separar_adicionar(
    argumentos: Iterable[str],
) -> tuple[list[str], list[str], list[str]]:
    """Separa ``(links, opções do adicionar, flags guardadas)``.

    Mesma regra do ultra-core: os links são os posicionais antes da
    primeira flag de download; depois dela, tudo é flag guardada no item
    (o valor de uma flag pode parecer link e não vira item). As opções
    do próprio comando (`--simular`, `--perfil NOME`, `--proxy URL`,
    `--atalho`/saída) são reconhecidas antes dessa fronteira, e o
    `--simular` vale em qualquer posição antes do `--`. Opção de
    download/rede com valor (`--max-workers N` etc.) depois do link é
    flag guardada, não opção do adicionar. `-h`/`--help`
    antes do primeiro link é pedido de ajuda (fica nas opções); depois
    do link é flag guardada. Flag desconhecida antes de qualquer link
    fica nas opções, p/ o argparse recusar com uso errado (código 2) em
    vez de guardar um pedido sem link. Depois de `--`, sem link ainda os
    posicionais são links; com link, o resto é flag guardada.
    """
    links: list[str] = []
    opcoes: list[str] = []
    guardadas: list[str] = []
    args = [str(a) for a in argumentos]
    i = 0
    while i < len(args):
        arg = args[i]
        if guardadas:
            if arg == "--simular":
                opcoes.append(arg)
                i += 1
            elif arg in ("--perfil", "--profile"):
                # Perfil identifica o pedido, não é flag de download:
                # vale mesmo depois de flag guardada (senão o pedido de
                # outro perfil vira "repetido" do perfil global).
                opcoes.extend(args[i : i + 2])
                i += 2
            elif arg.startswith(("--perfil=", "--profile=")):
                opcoes.append(arg)
                i += 1
            else:
                guardadas.append(arg)
                i += 1
            continue
        if arg == "--":
            resto = args[i + 1 :]
            if links:
                guardadas.extend(resto)
            else:
                links.extend(resto)
            break
        nome = arg.partition("=")[0]
        if arg in _OPCOES_ADICIONAR_SEM_VALOR or (
            nome in _OPCOES_ADICIONAR_COM_VALOR and "=" in arg
        ):
            opcoes.append(arg)
            i += 1
        elif arg in _OPCOES_ADICIONAR_COM_VALOR:
            opcoes.extend(args[i : i + 2])
            i += 2
        elif nome in _OPCOES_DOWNLOAD_COM_VALOR and links:
            # Depois do link é ajuste do download do item: guarda a
            # flag e o valor (ou a forma --flag=valor) no item.
            if "=" in arg:
                guardadas.append(arg)
                i += 1
            else:
                guardadas.extend(args[i : i + 2])
                i += 2
        elif nome in _OPCOES_DOWNLOAD_COM_VALOR and "=" in arg:
            opcoes.append(arg)
            i += 1
        elif arg in _OPCOES_DOWNLOAD_COM_VALOR:
            opcoes.extend(args[i : i + 2])
            i += 2
        elif arg.startswith("-") and arg != "-":
            # Depois do link é flag guardada (inclusive --help); antes,
            # fica nas opções p/ ajuda/uso errado do argparse.
            if links:
                guardadas.append(arg)
            else:
                opcoes.append(arg)
            i += 1
        else:
            links.append(arg)
            i += 1
    return links, opcoes, guardadas


def _comando_adicionar(
    fila: Fila,
    links: list[str],
    perfil: str | None = None,
    flags: Iterable[str] = (),
    simular: bool = False,
) -> int:
    flags_lista = [str(f) for f in flags if str(f)]
    if simular:
        # Simular não grava nem consulta nome na rede: só mostra o que
        # entraria (cache/slug), fila intacta -- igual ao ultra-core.
        nomes = fila.nomes_dos_links(links, rede=False)
        linhas = [
            f"Simulação: {len(links)} item(ns) entrariam na fila "
            "(nada foi gravado)" + (" (com flags guardadas)" if flags_lista else "")
        ]
        invalido = False
        for link, nome in zip(links, nomes):
            if chave_geral(link) is None:
                invalido = True
                linhas.append(f"Link não reconhecido: {link_curto(link)}")
            else:
                linhas.append(rotulo_com_nome(link, nome))
        print("\n".join(linhas))
        return 2 if invalido else 0
    _ultimo_erro.clear()
    adicoes = fila.adicionar_varios(links, perfil=perfil, flags=flags_lista)
    nomes = fila.nomes_dos_links(
        [a.link if a.resultado != "invalido" else "" for a in adicoes],
        orcamento_s=LISTAR_ORCAMENTO_S,
    )
    textos = [_texto_adicao(a, nome) for a, nome in zip(adicoes, nomes)]
    print("\n\n".join(textos) + _aviso_sem_nome())
    return 2 if any(a.resultado == "invalido" for a in adicoes) else 0


def _comando_listar(fila: Fila) -> int:
    _ultimo_erro.clear()
    pendentes, andamento, falhos = fila.pendentes(), fila.em_andamento(), fila.falhos()
    partes = [f"{len(pendentes)} esperando"]
    if andamento:
        partes.append(f"{len(andamento)} baixando")
    if falhos:
        verbo = "falhou" if len(falhos) == 1 else "falharam"
        partes.append(f"{len(falhos)} {verbo}")
    ao_vivo = fila.ler_andamento()
    if fila.esta_ativo() or ao_vivo:
        estado = "Download em andamento."
    else:
        estado = "Nenhum download rodando."
    linhas = [f"Fila: {' · '.join(partes)}", estado]
    if ao_vivo:
        posicao = ao_vivo.get("posicao") or ""
        total_pos = posicao.partition("/")[2]
        rotulo_modo = "Retry" if ao_vivo.get("modo") == MODO_RETRY else "Fila"
        prefixo = (
            f"{rotulo_modo} {posicao} · "
            if posicao and total_pos not in ("", "1")
            else ""
        )
        nome_vivo = _texto_puro(ao_vivo["nome"])
        titulo_vivo = _texto_puro(ao_vivo["titulo"])
        linhas.append(f"Agora: {prefixo}{nome_vivo or titulo_vivo}")
        if nome_vivo and titulo_vivo:
            linhas.append(f"       {titulo_vivo}")
    todos = andamento + pendentes + falhos
    nomes = fila.nomes_dos_links(
        [item.link for item in todos], orcamento_s=LISTAR_ORCAMENTO_S
    )
    nome_de: dict[int, str] = {}
    aprendidos: dict[str, str] = {}
    for item, nome in zip(todos, nomes):
        conhecido = _texto_puro(item.nome_legivel)
        chave = chave_geral(item.link)
        if conhecido == (chave[2] if chave else ""):
            conhecido = ""
        nome_de[id(item)] = nome or conhecido
        # Nome aprendido no item também alimenta o cache compartilhado:
        # a próxima porta (ultra-core/Tidal) já encontra em `nomes.json`.
        # Trecho do link gravado por versão antiga NÃO é nome confirmado:
        # copiá-lo fixaria o slug e impediria buscar o nome real depois.
        if (
            conhecido
            and chave is not None
            and conhecido != nome_do_slug(item.link)
            and not fila.nome_no_cache(item.link)
        ):
            aprendidos[fila._indice_nome(chave)] = conhecido
    if aprendidos:
        fila.guardar_nomes(aprendidos)
    for titulo, itens in (
        ("Baixando", andamento),
        ("Esperando", pendentes),
        ("Falharam", falhos),
    ):
        if not itens:
            continue
        linhas.append("")
        linhas.append(titulo)
        for n, item in enumerate(itens, start=1):
            extras = []
            if item.perfil:
                extras.append(f"perfil {item.perfil}")
            if item.flags:
                # Sem os valores: flag pode trazer caminho/proxy.
                extras.append("flags guardadas")
            if item.motivo:
                extras.append(_motivo_curto(item.motivo))
            extra = f" ({'; '.join(extras)})" if extras else ""
            linhas.append(
                f"{n}. {rotulo_com_nome(item.link, nome_de[id(item)])}{extra}"
            )
    print("\n".join(linhas) + _aviso_sem_nome())
    return 0


def _comando_nome(fila: Fila, links: list[str]) -> int:
    """Mostra `[ QOBUZ · ÁLBUM ] Artista — Título` (p/ o Atalho avisar antes).

    Contrato da porta leve p/ o ultra-core: `python3 -m qobuz_dl.fila
    [--dir PASTA] nome LINK`, texto puro pt-BR de uma linha por link
    (sem JSON/ANSI/query/token), prazo curto por consulta e orçamento
    total, nome real gravado em `nomes.json`; falha degrada p/ tipo+id
    com `Sem o nome: <motivo curto>` e código 0, sem travar/inventar.
    """
    _ultimo_erro.clear()
    nomes = fila.nomes_dos_links(links, orcamento_s=LISTAR_ORCAMENTO_S)
    linhas = []
    for link, nome in zip(links, nomes):
        if chave_geral(link) is None:
            linhas.append(f"Link não reconhecido: {link_curto(link)}")
        else:
            linhas.append(rotulo_com_nome(link, nome))
    print("\n".join(linhas) + _aviso_sem_nome())
    return 0


ACOES = ("adicionar", "add", "listar", "nome", "repetir", "retry", "limpar", "remover")
LIMPAR_OPCOES = ("tudo", "falhos", "pendentes")


def _comando_repetir(fila: Fila) -> int:
    total = fila.repetir()
    print(f"{total} link(s) voltaram para a fila.")
    return 0


def _parse_retry(argumentos: list[str]) -> tuple[int | None, bool, bool, bool] | None:
    """``retry [N] [--atalho] [--atalho-json] [--simular]`` ou None (uso)."""
    somente: int | None = None
    atalho = atalho_json = simular = False
    for arg in argumentos:
        if arg == "--atalho":
            atalho = True
        elif arg == "--atalho-json":
            atalho = atalho_json = True
        elif arg == "--simular":
            simular = True
        elif arg.isdigit() and somente is None and int(arg) >= 1:
            somente = int(arg)
        else:
            return None
    return somente, atalho, atalho_json, simular


def _comando_retry_simular(fila: Fila, somente: int | None) -> int:
    """`retry --simular`: lista o que tentaria, sem baixar nem mexer nos itens.

    Vale mesmo com outro consumidor ativo; sem falha, o mesmo texto do
    retry de verdade. Nome de item com cache vazio é perguntado ao dono
    (prazo/orçamento curtos) e gravado em `nomes.json` -- é o único
    efeito, p/ a tela mostrar `Artista — Título`, não só a posição."""
    selecionados, total = selecionar_falhos(fila, somente, simular=True)
    if not total and somente is None:
        print(SEM_FALHA)
        return 0
    if somente is not None and not selecionados:
        print(
            f"retry {somente} não existe: a fila tem {total} falha(s) "
            f"(use qobuz-dl retry 1..{total} ou qobuz-dl retry para todas)",
            file=sys.stderr,
        )
        return 2
    ativo = perfil_ambiente(PROGRAMA_LOCAL)
    _ultimo_erro.clear()
    nomes = fila.nomes_dos_links(
        [item.link for _posicao, item in selecionados],
        orcamento_s=LISTAR_ORCAMENTO_S,
    )
    sem_nome = False
    for (posicao, item), nome in zip(selecionados, nomes):
        nome = nome or fila.nome_do_item(item)
        sem_nome = sem_nome or not nome
        titulo = titulo_retry(posicao, total, nome)
        falta = falta_conhecida(item)
        detalhe_falta = (
            f" · {titulo_falta(falta).removeprefix('Retry · ')}" if falta else ""
        )
        if item.dono not in _INFO_PROGRAMA:
            destino = (
                "link não reconhecido (continuaria falho; remova com "
                "`qobuz-dl fila remover LINK`)"
            )
        elif item.dono == PROGRAMA_LOCAL and item.perfil == ativo:
            destino = "baixaria aqui (Qobuz)"
        elif resolver_programa(item.dono) is None:
            destino = (
                f"{_INFO_PROGRAMA[item.dono]['nome']} não instalado (continuaria falho)"
            )
        else:
            destino = f"delegaria ao {_INFO_PROGRAMA[item.dono]['nome']}"
        if item.perfil:
            destino += f" (perfil {item.perfil})"
        print(f"{titulo}{detalhe_falta} · {destino}")
    if sem_nome and ultimo_erro():
        print(f"Sem o nome: {ultimo_erro()}")
    return 0


def _comando_retry(fila: Fila, argumentos: list[str]) -> int:
    """`python3 -m qobuz_dl.fila retry`: mesma fila, pelo programa.

    A porta leve só lista na simulação; baixar (nativo/delegado, com
    login do perfil do item) é do `qobuz-dl fila retry`, importado
    tardiamente p/ o `adicionar` continuar leve."""
    parse = _parse_retry(argumentos)
    if parse is None:
        return _uso("Uso: qobuz-dl fila retry [N] [--atalho] [--simular]")
    somente, _atalho, _json, simular = parse
    if simular:
        return _comando_retry_simular(fila, somente)
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:  # já dentro do programa: quem chama roteia p/ o fluxo online
        return _uso("Uso: qobuz-dl fila retry [N] [--atalho] [--simular]")
    anterior = os.environ.get(ENV_FILA_DIR)
    os.environ[ENV_FILA_DIR] = fila.dir
    try:
        from qobuz_dl.cli import async_main

        # async_main lê sys.argv: a porta leve monta a linha do programa.
        argv_antigo = list(sys.argv)
        sys.argv = [
            argv_antigo[0] if argv_antigo else "qobuz-dl",
            "fila",
            "retry",
            *argumentos,
        ]
        try:
            asyncio.run(async_main())
        except SystemExit as exc:
            return (
                exc.code
                if isinstance(exc.code, int)
                else (0 if exc.code is None else 1)
            )
        finally:
            sys.argv = argv_antigo
        return 0
    finally:
        if anterior is None:
            os.environ.pop(ENV_FILA_DIR, None)
        else:
            os.environ[ENV_FILA_DIR] = anterior


def _comando_remover(fila: Fila, alvo: str) -> int:
    item = fila.remover(alvo)
    if item is None:
        print(f"Nada removido: {alvo} não está esperando nem falhou na fila.")
        return 1
    nome = fila.nome_do_link(item.link, rede=False) or item.nome_legivel
    print(f"Removido da fila:\n{rotulo_com_nome(item.link, nome)}")
    return 0


def _comando_limpar(fila: Fila, o_que: str = "tudo") -> int:
    total = fila.limpar(
        pendentes=o_que in ("tudo", "pendentes"),
        falhos=o_que in ("tudo", "falhos"),
    )
    print(f"{total} link(s) apagados da fila.")
    return 0


def _uso(texto: str) -> int:
    """Mensagem de uso errado (código 2, como os demais comandos)."""
    print(texto, file=sys.stderr)
    return 2


def executar(
    acao: str,
    argumentos: Iterable[str] = (),
    fila: Fila | None = None,
    perfil: str | None = None,
    flags: Iterable[str] = (),
    simular: bool = False,
) -> int:
    """Roda uma ação da fila e devolve o código de saída.

    É o que `qobuz-dl fila AÇÃO ...` e a porta top-level
    `qobuz-dl adicionar LINK ...` usam (sem login nem rede, exceto a
    consulta do nome do link). `python3 -m qobuz_dl.fila` faz o mesmo
    pelo argparse daqui. ``flags``/``simular`` valem p/ o `adicionar`
    (flags de download guardadas no item; simular não grava nem
    consulta o nome). Uso errado devolve 2 e escreve no stderr.
    """
    itens = [str(a) for a in argumentos]
    f = fila or Fila()
    if acao == "add":  # apelido de adicionar, como no ultra-core
        acao = "adicionar"
    if acao in ("adicionar", "nome"):
        if not itens:
            return _uso(f"Uso: qobuz-dl fila {acao} LINK [LINK ...]")
        if acao == "adicionar":
            return _comando_adicionar(
                f, itens, perfil=perfil, flags=flags, simular=simular
            )
        return _comando_nome(f, itens)
    if acao == "limpar":
        o_que = itens[0] if itens else "tudo"
        if len(itens) > 1 or o_que not in LIMPAR_OPCOES:
            return _uso(f"Uso: qobuz-dl fila limpar [{' | '.join(LIMPAR_OPCOES)}]")
        return _comando_limpar(f, o_que)
    if acao == "retry":
        return _comando_retry(f, itens)
    if acao == "remover":
        if len(itens) != 1:
            return _uso("Uso: qobuz-dl fila remover POSIÇÃO|LINK")
        return _comando_remover(f, itens[0])
    if acao in ("listar", "repetir"):
        if itens:
            return _uso(f"Uso: qobuz-dl fila {acao} (sem argumentos)")
        return _comando_listar(f) if acao == "listar" else _comando_repetir(f)
    return _uso(f"Ação desconhecida: {acao}. Use: {', '.join(ACOES)}.")


class _AjudaTextoPuro(argparse.HelpFormatter):
    """Ajuda do módulo leve: texto puro em pt-BR, sem caixa nem cor.

    Esta porta é do Atalho (superfície de texto puro) e tem que abrir
    rápido no a-Shell: nada de importar a UI só para mostrar a ajuda.
    Os títulos do argparse saem traduzidos e curtos.
    """

    def format_help(self) -> str:
        texto = super().format_help()
        for ingles, portugues in (
            ("usage:", "uso:"),
            ("positional arguments:", "argumentos:"),
            ("options:", "opções:"),
        ):
            texto = texto.replace(ingles, portugues)
        return texto


class _ParserTextoPuro(argparse.ArgumentParser):
    """ArgumentParser com a ajuda em texto puro pt-BR (ver _AjudaTextoPuro)."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("formatter_class", _AjudaTextoPuro)
        kwargs.setdefault("add_help", False)
        super().__init__(*args, **kwargs)
        self.add_argument("-h", "--help", action="help", help="mostra esta ajuda e sai")


def main(argv: list[str] | None = None) -> int:
    parser = _ParserTextoPuro(
        prog="python3 -m qobuz_dl.fila",
        description="Fila única Qobuz + Tidal do Atalho; baixar: qobuz-dl fila baixar.",
        epilog='exemplo: fila adicionar "LINK"',
    )
    parser.add_argument(
        "--dir", metavar="PASTA", default=None, help="pasta da fila (avançado)"
    )
    parser.add_argument(
        "--perfil",
        "--profile",
        metavar="NOME",
        default=None,
        help="perfil gravado no item adicionado (fila única p/ todos)",
    )
    sub = parser.add_subparsers(
        dest="acao", required=True, parser_class=_ParserTextoPuro
    )
    add = sub.add_parser(
        "adicionar",
        aliases=["add"],
        description="Coloca links na fila; flags depois do link ficam guardadas no item.",
        epilog='exemplo: fila adicionar "LINK"',
        help="coloca links na fila (flags depois do link ficam no item)",
    )
    add.add_argument("LINK", nargs="*", help="links do Qobuz/Tidal")
    add.add_argument(
        "--simular",
        action="store_true",
        help="mostra o que entraria, sem gravar nem consultar o nome",
    )
    sub.add_parser(
        "listar",
        description="Mostra o que espera, baixa e falhou na fila.",
        epilog="exemplo: fila listar",
        help="mostra o que está na fila e o andamento",
    )
    nm = sub.add_parser(
        "nome",
        description="Mostra tipo, artista e título de um link, sem baixar.",
        epilog='exemplo: fila nome "LINK"',
        help="mostra o tipo, o artista e o título de um link",
    )
    nm.add_argument("LINK", nargs="+", help="links do Qobuz/Tidal")
    sub.add_parser(
        "repetir",
        description="Devolve à fila os links que falharam.",
        epilog="exemplo: fila repetir",
        help="devolve à fila os links que falharam",
    )
    ret = sub.add_parser(
        "retry",
        description="Baixa de novo só o que faltou/falhou na fila.",
        epilog="exemplo: fila retry",
        help="baixa de novo só o que faltou/falhou na fila",
    )
    ret.add_argument("N", nargs="?", help="só o N-ésimo falho da lista")
    ret.add_argument(
        "--atalho", action="store_true", help="modo Atalho do iOS (texto puro)"
    )
    ret.add_argument(
        "--atalho-json", action="store_true", help="resumo com linha JSON interna"
    )
    ret.add_argument(
        "--simular", action="store_true", help="lista o que tentaria, sem baixar"
    )
    rem = sub.add_parser(
        "remover",
        description="Remove um item da fila, pela posição ou pelo link.",
        epilog="exemplo: fila remover 1",
        help="remove um item (posição entre os esperando, ou o link)",
    )
    rem.add_argument("ALVO", help="posição (1 = próximo) ou link")
    lim = sub.add_parser(
        "limpar",
        description="Apaga links da fila: tudo, pendentes ou falhos.",
        epilog="exemplo: fila limpar falhos",
        help="apaga links da fila",
    )
    lim.add_argument(
        "o_que",
        nargs="?",
        choices=LIMPAR_OPCOES,
        metavar="O_QUE",
        default="tudo",
        help="tudo, pendentes ou falhos (padrão: tudo)",
    )
    # `adicionar LINK [flags]`: separa links/opções/flags guardadas antes
    # do argparse (flag de download depois do link não é erro de uso, e
    # `--help` depois do link é flag guardada, não ajuda).
    bruto = list(sys.argv[1:] if argv is None else argv)
    flags_guardadas: list[str] = []
    indice_acao = next(
        (i for i, a in enumerate(bruto) if a in ("adicionar", "add")), None
    )
    if indice_acao is not None and all(
        a.startswith("-")
        or (i > 0 and bruto[i - 1] in ("--dir", "--perfil", "--profile"))
        for i, a in enumerate(bruto[:indice_acao])
    ):
        links, opcoes, flags_guardadas = separar_adicionar(bruto[indice_acao + 1 :])
        perfil_opcao = None
        resto_opcoes: list[str] = []
        i = 0
        while i < len(opcoes):
            if opcoes[i] in ("--perfil", "--profile") and i + 1 < len(opcoes):
                perfil_opcao = opcoes[i + 1]
                i += 2
            elif opcoes[i].startswith(("--perfil=", "--profile=")):
                perfil_opcao = opcoes[i].partition("=")[2]
                i += 1
            else:
                resto_opcoes.append(opcoes[i])
                i += 1
        # Perfil depois da ação entra logo antes dela (depois do
        # --perfil global original): a última ocorrência vence no
        # argparse, igual ao comando principal.
        prefixo = bruto[:indice_acao]
        if perfil_opcao is not None:
            prefixo = [*prefixo, "--perfil", perfil_opcao]
        bruto = [
            *prefixo,
            bruto[indice_acao],
            *links,
            *resto_opcoes,
        ]
    args = parser.parse_args(bruto)
    fila = Fila(args.dir)
    if args.acao in ("adicionar", "add", "nome"):
        return executar(
            args.acao,
            args.LINK,
            fila,
            perfil=args.perfil,
            flags=flags_guardadas,
            simular=bool(getattr(args, "simular", False)),
        )
    if args.acao == "limpar":
        return executar("limpar", [args.o_que], fila)
    if args.acao == "remover":
        return executar("remover", [args.ALVO], fila)
    if args.acao == "retry":
        extras = [args.N] if args.N else []
        if args.atalho:
            extras.append("--atalho")
        if args.atalho_json:
            extras.append("--atalho-json")
        if args.simular:
            extras.append("--simular")
        return executar("retry", extras, fila)
    return executar(args.acao, (), fila)


if __name__ == "__main__":
    sys.exit(main())
