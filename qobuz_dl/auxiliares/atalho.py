# ==============================================================================
# MÓDULO: atalho.py (QOBUZ-DL-ULTRA)
# DESCRIÇÃO: Modo "Atalho do iOS": faz o download rodar dentro da ação
#            "Execute Long Command" do a-Shell e avisa cada etapa no banner do
#            iOS (barra de progresso e Dynamic Island).
#
# Como funciona
#   O "Execute Long Command" só devolve o texto da saída no FIM. Durante a
#   execução, o único canal ao vivo é o comando nativo `progress` do a-Shell
#   (`progress 4/36`, `progress --title "..."`, `progress --done`). Este módulo
#   assina os eventos de `events.py` (faixa, álbum, sessão), junta tudo num
#   título e numa fração e chama `progress`.
#
#   O banner tem UMA linha de título de 32 caracteres (o iOS já escreve
#   "N of M" embaixo). Progresso ESCALONADO ORDENADO (aprovado
#   2026-12-25, sobre o desenho de 2026-12-23): cada item (faixa ou
#   vídeo) tem um buffer próprio de etapas e o banner mostra um item
#   por vez, passo a passo e completo, na ordem total do álbum/
#   playlist/fila -- `[01/10] Nome - Download`, depois Capa, Letra,
#   provedor + sincronia numa tela só (`LRCRED - sincronizada`, com
#   tradução `Musixmatch sync/tradução`), Tags, Pronta/Falha, e só
#   então o item seguinte, mesmo no paralelo (os downloads seguem em
#   paralelo; só a EXIBIÇÃO é serializada, sem travar worker nenhum).
#   Faixas e vídeos dividem a mesma numeração geral `[NN/TT]` do
#   álbum/playlist (multi-disco `[DD.NN]`), nunca numeração separada
#   por tipo nem pela ordem de conclusão. Toda tela <= 32: o nome
#   corta no meio e a etapa vai INTEIRA (etapa longa de letra perde o
#   `[NN/TT]`/prefixo de fila antes de perder o nome); prefixo só
#   quando informa (`Fila 1/1` fora). % de download só acompanha a
#   tela de Download no sequencial; no paralelo quem mostra avanço é
#   o anel (heartbeat independente do buffer: enquanto o item em
#   exibição espera o terminal, o anel anda pelos bytes/batida).
#   Nenhuma etapa é descartada por atraso do buffer -- Pronta/Falha
#   (e Já existia) saem na ordem do item, sem aviso pulando a fila.
#   Cada tela fica 1 s no banner; o buffer não trava download nem
#   resumo (no fim, o dreno das pendentes tem teto total curto).
#   Sem evento de etapa, vale a tela de progresso/nome do início.
#   Espera/retry e travamento preemptam na hora (não são etapas) e a
#   tela do item volta depois, sem consumir a etapa.
#
#   Ligado por `--atalho` (ou QOBUZ_DL_ATALHO=1). Desligado por padrão.
#
# Anel de progresso (downloads grandes)
#   O iOS pode cancelar o Long Command que fica muito tempo sem reportar
#   progresso (no Atalho aparece como erro ou `timeout`, e o download segue vivo
#   no a-Shell). Por isso cada faixa vale ESCALA_PADRAO (1000) unidades:
#     * os bytes baixados andam de 0 a 85 % da faixa (`progresso_bytes.py`);
#     * os 15 % finais são RESERVA para o pós-processamento (conversão, tags,
#       capa, letras), que não baixa nada mas pode demorar;
#     * se nada mexer por BATIDA_PADRAO_S (8 s), o anel avança 1 unidade, SEMPRE
#       (mesmo com o progresso real parado ou atrás do anel); se a reserva
#       acabar, o total cresce (o `progress` permite) para o anel nunca parar;
#     * o anel nunca volta atrás e só fecha quando todas as faixas ficam prontas.
#   O anel é CUMULATIVO na rodada inteira (fila/retry/delegado): o a-Shell
#   guarda o maior `done` da sessão e rejeita um menor, então link novo
#   soma um offset ao anterior em vez de zerar (álbum de 20 faixas fecha
#   em 20000/20000 e o seguinte, de 17, anda de 20000 a 37000/37000 --
#   zerado, ele nunca passaria dos 20000 e o iOS cancelava por timeout).
#   Delegado recebe a base pelo ambiente da sessão externa
#   (`ULTRA_DL_FILA_ANEL=n/m` + escala) e o consumidor avança o offset
#   pelo total final do JSON interno dele. Denominador nunca diminui.
#   QOBUZ_DL_ATALHO_ESCALA=1 volta a contar só faixas; QOBUZ_DL_ATALHO_BATIDA_S=0
#   desliga o avanço de 8 s.
#
# Regras de segurança do download
#   * Só o iOS chama `progress` (critério `eh_ios` da partida: `ios` ou
#     a-Shell `darwin` com HOME no container; macOS comum não); fora dele o
#     modo só muda o texto final, o que ajuda a testar fora do iPhone.
#   * `progress` só é chamado pela thread do laço de eventos (nunca por thread
#     de download): o ios_system guarda diretório e pid do processo inteiro.
#   * No máximo uma atualização a cada 0,5 s e só quando algo mudou.
#   * Se `progress` não existir, o aviso some sozinho e o download segue.
#   * Nada aqui levanta erro para o download: toda falha vira log de depuração.
#
# Saída: no modo atalho o resultado devolvido é SÓ o resumo total da fila,
# independente do tipo de conteúdo (faixa/álbum/playlist/vídeo, sequencial
# ou paralelo, sucesso/parcial/falha/retry): barra tqdm, aviso, erro e log
# intermediários não vazam p/ stdout/stderr -- o progresso ao vivo é o
# banner. No fim sai UM resumo em texto puro: status e totais na primeira
# linha (é o que a notificação mostra), depois blocos por tipo entre
# colchetes ([ ÁLBUM ], [ PLAYLIST ], [ FAIXAS AVULSAS ], [ VÍDEO ]), cada
# item nomeado `Artista — Título` (playlist: o nome dela) -- faixa avulsa
# também, uma a uma, nunca só a contagem agregada. A linha JSON só sai com
# `--atalho-json`. Erro fatal antes de haver resumo (login, uso errado)
# continua sendo o resultado, em vez de resultado vazio.
#
# Teste sem baixar nada:  python3 -m qobuz_dl.atalho
# ==============================================================================

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import shlex
import sys
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping

from qobuz_dl import ui
from qobuz_dl.auxiliares import _partida, events, vigia
from qobuz_dl.auxiliares.fila import (
    ENV_MODO,
    MODO_RETRY,
    base_anel_ambiente,
    encerrar_andamento,
    encurtar_nome,
    escala_anel_ambiente,
    link_curto,
    posicao_sessao,
    publicar_andamento,
    titulo_falta,
)
from qobuz_dl.ui import progresso_bytes

logger = logging.getLogger(__name__)

# Comandos que baixam (mesma lista dos hooks).
COMANDOS_DE_DOWNLOAD = frozenset(
    {
        "dl",
        "lucky",
        "search",
        "interactive",
        "i",
        "fun",
        "sync-playlist",
        "sp",
        "import-playlist",
        "ip",
        "sync-favorites",
        "sf",
        "retry",
        None,
    }
)

_VERDADEIRO = frozenset({"1", "true", "yes", "on", "sim", "s"})

INTERVALO_S = 0.5  # no máximo 2 atualizações do banner por segundo
ROTACAO_S = 2.5  # rotação das telas sem etapa (início/retry) e compat
TELA_ETAPA_S = 1.0  # cada tela de etapa fica 1 s no banner (nem backlog acelera)
# Dreno final: mostra as telas pendentes em ordem, mas com teto total
# p/ o resumo não atrasar demais atrás de um buffer grande.
DRENO_FINAL_S = 4.0
# Predecessor sem evento (já existia pulado em silêncio, gap do retry,
# troca de disco) não segura o banner p/ sempre no paralelo: depois
# disto o menor item bufferizado é liberado. No sequencial não há
# espera: se o item seguinte já emitiu, o anterior já passou.
ESPERA_PREDECESSOR_S = 2.5
ATRASO_COALESCER_S = ESPERA_PREDECESSOR_S  # nome antigo (compat); não coalesce mais
AVISO_S = 8.0  # quanto tempo um aviso (álbum parcial) fica parado no banner
TITULO_MAX = 32  # o banner do iOS corta em ~30 caracteres
ETAPA_MAX = 32
NOME_MAX = 40  # nomes no resumo final
FALHAS_POR_ALBUM = 5  # quantas faixas com falha listar no resumo de cada bloco
ENV_ESCALA = "QOBUZ_DL_ATALHO_ESCALA"
ESCALA_PADRAO = 1000  # unidades do anel por faixa (1 = só conta faixas prontas)
FRACAO_BYTES_ANEL = 0.85  # parte da faixa que os bytes ocupam; o resto é reserva
ESCALA_MAX = 1000
ENV_BATIDA = "QOBUZ_DL_ATALHO_BATIDA_S"
BATIDA_PADRAO_S = 8.0  # anel parado por tanto tempo anda 1 unidade (0 desliga)

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_CONTROLE = re.compile(r"[\x00-\x1f\x7f]")
_PREFIXO_VISUAL = re.compile(r"^[\s│├└┌┐┘┤┬┴┼─━═║╭╮╯╰▸▶►•|`+\-]+")
_PREFIXO_TAG = re.compile(r"^\[[^\]]{1,3}\]\s*")
_LINK_CONHECIDO = re.compile(r"/(album|track|playlist)/", re.IGNORECASE)

_SITUACOES_FINAIS = frozenset({"concluido", "pulada", "falha"})
_ROTULOS = {
    "album": "Álbum",
    "álbum": "Álbum",
    "playlist": "Playlist",
    "faixa": "Faixa",
    "track": "Faixa",
    "video": "Vídeo",
    "vídeo": "Vídeo",
    "artist": "Artista",
    "artista": "Artista",
    "label": "Gravadora",
    "gravadora": "Gravadora",
}

# Marcas do resumo final (texto puro; o banner já usa o mesmo ⚠).
MARCA_OK = "✓"
MARCA_ATENCAO = "⚠"
RECUO = "  "  # detalhes ficam alinhados sob o nome, depois da marca
_LINK_FAIXA = re.compile(r"/track/", re.IGNORECASE)


# ----------------------------------------------------------------------------
# Ligar / desligar
# ----------------------------------------------------------------------------
def _verdadeiro(valor: Any) -> bool:
    return str(valor or "").strip().lower() in _VERDADEIRO


def ligado(arguments: Any, ambiente: Mapping[str, str] | None = None) -> bool:
    """True se o modo atalho foi pedido: flag `--atalho` ou QOBUZ_DL_ATALHO."""
    if bool(getattr(arguments, "atalho", False)):
        return True
    amb = os.environ if ambiente is None else ambiente
    return _verdadeiro(amb.get("QOBUZ_DL_ATALHO", ""))


def modo_sessao_externa(ambiente: Mapping[str, str] | None = None) -> str:
    """``"retry"`` quando o consumidor delegou um falho do retry."""
    amb = os.environ if ambiente is None else ambiente
    if posicao_sessao(amb) is None:
        return ""
    return MODO_RETRY if str(amb.get(ENV_MODO, "")).strip() == MODO_RETRY else ""


def aplicavel(arguments: Any, ambiente: Mapping[str, str] | None = None) -> bool:
    """Ligado E num comando que baixa (um `stats` nunca fica mudo por causa do
    ambiente)."""
    if getattr(arguments, "simular", False):
        return False  # simulação é só leitura: sem banner/andamento
    comando = getattr(arguments, "command", None)
    if comando == "fila":
        # Só baixar/retry baixam; listar/adicionar nunca ficam mudos.
        return getattr(arguments, "action", "") in ("baixar", "retry") and ligado(
            arguments, ambiente
        )
    return comando in COMANDOS_DE_DOWNLOAD and ligado(arguments, ambiente)


def escala_do_ambiente(ambiente: Mapping[str, str] | None = None) -> int:
    """Unidades do anel por faixa: `QOBUZ_DL_ATALHO_ESCALA` (1 = só faixas prontas)."""
    env = os.environ if ambiente is None else ambiente
    bruto = str(env.get(ENV_ESCALA, "")).strip()
    if not bruto:
        return ESCALA_PADRAO
    try:
        valor = int(float(bruto.replace(",", ".")))
    except (ValueError, OverflowError):
        return ESCALA_PADRAO
    return min(max(valor, 1), ESCALA_MAX)


def batida_do_ambiente(ambiente: Mapping[str, str] | None = None) -> float:
    """Segundos de anel parado até ele andar 1 unidade: `QOBUZ_DL_ATALHO_BATIDA_S`
    (0 desliga)."""
    env = os.environ if ambiente is None else ambiente
    bruto = str(env.get(ENV_BATIDA, "")).strip()
    if not bruto:
        return BATIDA_PADRAO_S
    try:
        valor = float(bruto.replace(",", "."))
    except ValueError:
        return BATIDA_PADRAO_S
    if not math.isfinite(valor):
        return BATIDA_PADRAO_S
    return max(valor, 0.0)


def adicionar_args(parser: Any) -> None:
    """Acrescenta `--atalho` a um subcomando de download."""
    grupo = parser.add_argument_group("atalho do iOS")
    grupo.add_argument(
        "--atalho",
        dest="atalho",
        action="store_true",
        default=False,
        help="modo Atalho do iOS: etapas no banner e só o resumo total no fim",
    )
    grupo.add_argument(
        "--atalho-json",
        dest="atalho_json",
        action="store_true",
        default=False,
        help="com --atalho: linha JSON no resumo final, para o Atalho ler",
    )


def esperados_de_fontes(fontes: Iterable[Any] | None) -> int:
    """Quantos lançamentos os links prometem, ou 0 se não dá para saber.

    Só conta quando TODOS os itens são links de álbum, faixa ou playlist: uma
    página de artista, gravadora ou um arquivo de lista rende um número que o
    programa só descobre durante o download.
    """
    if not fontes:
        return 0
    itens = [str(f).strip() for f in fontes if str(f).strip()]
    if not itens or not all(_LINK_CONHECIDO.search(i) for i in itens):
        return 0
    return len(itens)


def faixas_esperadas_de_fontes(fontes: Iterable[Any] | None) -> int:
    """Quantas faixas os links prometem, se TODOS forem links de faixa.

    Com 4 links de faixa o total é 4 desde o início; com álbuns ou playlists
    misturados o programa só descobre o total durante o download.
    """
    if not fontes:
        return 0
    itens = [str(f).strip() for f in fontes if str(f).strip()]
    if not itens or not all(_LINK_FAIXA.search(i) for i in itens):
        return 0
    return len(itens)


# ----------------------------------------------------------------------------
# Texto
# ----------------------------------------------------------------------------
def limpar_linha(texto: Any, limite: int = ETAPA_MAX) -> str:
    """Última linha com conteúdo de ``texto``, sem cores, sem moldura e curta.

    É o que o terminal mostraria (``  ├─ Baixando: Faixa``) reduzido ao que o
    banner do iOS consegue exibir.
    """
    for linha in reversed(_ANSI.sub("", str(texto or "")).splitlines()):
        linha = _PREFIXO_VISUAL.sub("", linha.strip())
        linha = _PREFIXO_TAG.sub("", linha)
        linha = _CONTROLE.sub(" ", linha)
        linha = re.sub(r"\s+", " ", linha).strip()
        if sum(1 for c in linha if c.isalnum()) >= 3:
            if len(linha) > limite:
                linha = linha[: limite - 1].rstrip() + "…"
            return linha
    return ""


def _curto(texto: str, limite: int) -> str:
    texto = " ".join(str(texto).split())
    return texto if len(texto) <= limite else texto[: limite - 1].rstrip() + "…"


def _aglomerados(texto: str) -> list[str]:
    """Grafemas aproximados: base + combinantes/ZWJ/variação não se separam.

    Cortar por code point puro partiria `e\u0301`, emoji com ZWJ e bandeiras
    no meio; o orçamento continua sendo em caracteres (len), mas o corte
    só acontece entre aglomerados.
    """
    grupos: list[str] = []
    for caractere in texto:
        if grupos and (
            unicodedata.combining(caractere)
            or caractere in ("\u200d", "\ufe0f")
            or grupos[-1].endswith("\u200d")
            or unicodedata.category(caractere) in ("Mn", "Me", "Mc")
        ):
            grupos[-1] += caractere
        else:
            grupos.append(caractere)
    return grupos


def _meio(texto: str, limite: int) -> str:
    """Corta no MEIO com `…`: começo e fim sobrevivem (nunca só o começo)."""
    texto = " ".join(str(texto).split())
    if limite <= 0:
        return ""
    if len(texto) <= limite:
        return texto
    if limite == 1:
        return "…"
    orcamento = limite - 1  # a reticência
    esquerda = (orcamento + 1) // 2
    direita = orcamento - esquerda
    grupos = _aglomerados(texto)
    cabeca, usado = [], 0
    for grupo in grupos:
        if usado + len(grupo) > esquerda:
            break
        cabeca.append(grupo)
        usado += len(grupo)
    cauda, usado = [], 0
    for grupo in reversed(grupos):
        if usado + len(grupo) > direita:
            break
        cauda.append(grupo)
        usado += len(grupo)
    return "".join(cabeca).rstrip() + "…" + "".join(reversed(cauda)).lstrip()


def nome_banner(artista: str, titulo: str, limite: int = TITULO_MAX) -> str:
    """`Artista — Título` em <= limite, orçamento dividido entre as partes.

    Artista longo não come o título (e vice-versa): cada parte corta no
    meio. Parte curta cede o espaço que sobra para a outra.
    """
    artista = " ".join(str(artista or "").split())
    titulo = " ".join(str(titulo or "").split())
    if not artista or not titulo:
        return _meio(artista or titulo, limite)
    separador = " — "
    disponivel = limite - len(separador)
    if disponivel < 3:
        return _meio(f"{artista}{separador}{titulo}", limite)
    metade = disponivel // 2
    orc_artista = min(len(artista), max(metade, disponivel - len(titulo)))
    orc_titulo = disponivel - orc_artista
    if len(titulo) < orc_titulo:
        orc_artista = disponivel - len(titulo)
        orc_titulo = len(titulo)
    return f"{_meio(artista, orc_artista)}{separador}{_meio(titulo, orc_titulo)}"


# Mapa curto de etapas: a linha crua do terminal nunca vai ao banner.
# (padrão, fase, texto) -- a primeira que casar manda.
_MAPA_ETAPA = (
    (re.compile(r"nova tentativa em\s*(\d+)\s*s", re.I), "esperando", "Nova tentativa"),
    (re.compile(r"aguardando\s*(\d+)\s*segundo", re.I), "esperando", "Aguardando"),
    (
        re.compile(r"tentativa\s*(\d+)\s*(?:/|de)\s*(\d+)", re.I),
        "esperando",
        "Tentando de novo",
    ),
    (
        re.compile(r"\b429\b|rate.?limit|muitas requisi", re.I),
        "esperando",
        "⚠ Qobuz lento",
    ),
    (re.compile(r"apple.*capa|capa.*apple", re.I), "capa", "Consultando Apple · capa"),
    (re.compile(r"letra|lyric", re.I), "letra", "Buscando letra"),
    (
        re.compile(r"gravando tags|aplicando tags|tags e capa", re.I),
        "tags",
        "Gravando tags",
    ),
    (re.compile(r"capa|cover", re.I), "capa", "Buscando capa"),
    (re.compile(r"convert", re.I), "convertendo", "Convertendo"),
    (re.compile(r"replaygain", re.I), "replaygain", "ReplayGain"),
    (re.compile(r"integridade|verificando", re.I), "verificando", "Verificando áudio"),
    (
        re.compile(r"indexando a biblioteca", re.I),
        "consultando",
        "Indexando a biblioteca",
    ),
    (re.compile(r"entrando na conta|login", re.I), "consultando", "Entrando na conta"),
    (re.compile(r"lendo o link", re.I), "lendo", "Lendo o link"),
    (
        re.compile(r"consultando|buscando.*qobuz|api do qobuz", re.I),
        "consultando",
        "Consultando o Qobuz",
    ),
    (re.compile(r"baixando|download", re.I), "baixando", "Baixando"),
)

_ROTULO_FASE = {
    "lendo": "Lendo o link",
    "consultando": "Consultando o Qobuz",
    "baixando": "Baixando",
    "capa": "Buscando capa",
    "letra": "Buscando letra",
    "tags": "Gravando tags",
    "convertendo": "Convertendo",
    "replaygain": "ReplayGain",
    "verificando": "Verificando áudio",
    "esperando": "Aguardando",
    "pos": "Finalizando faixa",
}
# Rótulo da contagem em voo no paralelo: `4 baixando · 1 na letra`.
_ROTULO_EM_VOO = {
    "baixando": "baixando",
    "letra": "na letra",
    "capa": "na capa",
    "tags": "nas tags",
    "convertendo": "convertendo",
    "replaygain": "no ReplayGain",
    "verificando": "verificando",
    "esperando": "esperando",
    "consultando": "consultando",
    "lendo": "lendo",
    "pos": "finalizando",
}


def mapear_etapa(texto: Any) -> tuple[str, str, float] | None:
    """(fase, texto curto, espera_s) da linha do terminal, ou None.

    Mensagem desconhecida devolve None: quem chama mantém a fase genérica
    anterior em vez de truncar texto cru no banner.
    """
    limpo = limpar_linha(texto, limite=200)
    if not limpo:
        return None
    for padrao, fase, rotulo in _MAPA_ETAPA:
        achado = padrao.search(limpo)
        if achado is None:
            continue
        espera = 0.0
        if fase == "esperando" and achado.groups():
            try:
                espera = float(achado.group(1))
            except (TypeError, ValueError):
                espera = 0.0
            if "tentativa" in rotulo.lower() and len(achado.groups()) > 1:
                rotulo = f"⚠ Qobuz lento · tenta {achado.group(1)}/{achado.group(2)}"
        return fase, rotulo, espera
    return None


def _motivo_resumo(texto: Any) -> str:
    """Motivo p/ o resumo: curto, pt-BR e nunca `saiu com código N`."""
    bruto = " ".join(str(texto or "").split())
    if not bruto:
        return ""
    if re.search(r"saiu com código\s*\d+", bruto, re.I):
        return "falha ao baixar"
    return events.motivo_curto(bruto) or bruto[:60]


def _duracao_texto(segundos: float | None) -> str:
    if segundos is None or segundos < 0:
        return ""
    total = int(segundos)
    minutos, resto = divmod(total, 60)
    horas, minutos = divmod(minutos, 60)
    if horas:
        return f"{horas} h {minutos:02d} min"
    if minutos:
        return f"{minutos} min {resto:02d} s"
    return f"{resto} s"


def _inteiro(valor: Any) -> int:
    """int tolerante p/ JSON do delegado (bool/texto/lista viram 0)."""
    if isinstance(valor, bool):
        return 0
    try:
        return int(valor)
    except (TypeError, ValueError):
        return 0


def _prontas_dos_dados(dados: Any) -> int:
    """Prontas do JSON do delegado: novas+puladas (ou total-falhas)."""
    if not isinstance(dados, dict):
        return 0
    if dados.get("prontas") is not None:
        return _inteiro(dados.get("prontas"))
    itens = dados.get("itens")
    if isinstance(itens, list) and any(
        isinstance(i, dict) and i.get("prontas") is not None for i in itens
    ):
        return sum(_inteiro(i.get("prontas")) for i in itens if isinstance(i, dict))
    novas_puladas = _inteiro(dados.get("novas")) + _inteiro(dados.get("puladas"))
    if novas_puladas:
        return novas_puladas
    total = _inteiro(dados.get("faixas") or dados.get("total"))
    return max(total - _inteiro(dados.get("falhas")), 0)


def _plural(n: int, singular: str, plural: str) -> str:
    return f"{n} {singular if n == 1 else plural}"


def _eh_video(tipo: Any) -> bool:
    return str(tipo or "").strip().lower() in ("video", "vídeo")


def _contagem_itens(faixas: int, videos: int) -> str:
    """`3 faixas`, `1 vídeo`, `3 faixas · 1 vídeo` (vídeo nunca é faixa)."""
    partes = []
    if faixas or not videos:
        partes.append(_plural(faixas, "faixa", "faixas"))
    if videos:
        partes.append(_plural(videos, "vídeo", "vídeos"))
    return " · ".join(partes)


def _prontas_de(prontas: int, faixas: int, videos: int) -> str:
    """`2/3 faixas`, `0/1 vídeos`, misto `2/4 itens`."""
    total = faixas + videos
    if videos and not faixas:
        return f"{prontas}/{total} vídeos"
    if videos:
        return f"{prontas}/{total} itens"
    return f"{prontas}/{total} faixas"


def _totais_texto(
    novas: int,
    novas_videos: int,
    puladas: int,
    puladas_videos: int,
    falhas: int,
    *,
    retry: bool = False,
) -> str:
    """Linha de totais com gênero certo: faixa nova/pulada, vídeo novo/pulado."""
    partes = []
    novas_faixas = novas - novas_videos
    if novas_faixas or (not novas_videos and not puladas_videos):
        partes.append(_plural(novas_faixas, "nova", "novas"))
    if novas_videos or (puladas_videos and not novas_faixas):
        partes.append(_plural(novas_videos, "novo", "novos"))
    puladas_faixas = puladas - puladas_videos
    if retry:
        total_puladas = puladas
        if total_puladas:
            partes.append(
                f"{total_puladas} já estava"
                if total_puladas == 1
                else f"{total_puladas} já estavam"
            )
    else:
        if puladas_faixas:
            partes.append(_plural(puladas_faixas, "pulada", "puladas"))
        if puladas_videos:
            partes.append(_plural(puladas_videos, "pulado", "pulados"))
    if falhas:
        partes.append(_plural(falhas, "falha", "falhas"))
    return " · ".join(partes)


def etiqueta(tipo: str) -> str:
    """O tipo entre colchetes, em maiúsculas: ``[ ÁLBUM ]``, ``[ PLAYLIST ]``."""
    return f"[ {' '.join(str(tipo).split()).upper()} ]"


def _consumidor_fecha_banner() -> bool:
    """O consumidor fecha o banner só no fim da rodada?

    Canal de progresso (`ULTRA_DL_FILA_PROGRESSO`) ou
    `ULTRA_DL_FILA_SEM_DONE=1`: o pai é dono do banner e fecha no
    fim -- o `--done` daqui encerraria no meio da rodada.
    `ULTRA_DL_FILA_EXECUTADOS=i/N` (consumidor novo) diz a posição
    na rodada EXECUTADA: `i < N` ainda tem item depois, não fecha.
    Sem canal/sem-done/sinal é consumidor antigo: a posição
    `ULTRA_DL_FILA_POSICAO=i/N` dele é ambígua -- `retry 1` com 2
    falhas manda `1/2` executando um só, igual ao primeiro de uma
    fila de 2 -- e confiar nela deixava o banner pendurado no
    retry único (pai antigo também não fecha). Menor dano: fecha
    aqui; no multi-item antigo o banner fecha entre itens e o
    próximo reabre com as telas dele (validar no aparelho).
    """
    if os.environ.get("ULTRA_DL_FILA_PROGRESSO", "").strip():
        return True
    if os.environ.get("ULTRA_DL_FILA_SEM_DONE", "").strip().lower() in {
        "1",
        "true",
        "sim",
    }:
        return True
    if os.environ.get("ULTRA_DL_FILA_SESSAO", "").strip().lower() in {
        "1",
        "true",
        "sim",
    }:
        indice, _, total = (
            os.environ.get("ULTRA_DL_FILA_EXECUTADOS", "").strip().partition("/")
        )
        return indice.isdigit() and total.isdigit() and int(indice) < int(total)
    return False


def _executar_progress(comando: str) -> int:
    """Roda um comando nativo do a-Shell (o iOS não abre processos).

    Delegado pelo udl/irmão, anexa no arquivo de progresso do
    consumidor (``ULTRA_DL_FILA_PROGRESSO``), que reemite na thread
    principal -- a única registrada pelo ios_system; da thread deste
    filho o comando nativo não chega ao banner (0% com timeout).
    """
    caminho = os.environ.get("ULTRA_DL_FILA_PROGRESSO", "").strip()
    if caminho:
        try:
            with open(caminho, "a", encoding="utf-8") as arquivo:
                arquivo.write(comando + "\n")
                arquivo.flush()
        except OSError:
            return 1
        return 0
    return int(os.system(f"{comando} >/dev/null 2>&1") or 0)


# ----------------------------------------------------------------------------
# Estado
# ----------------------------------------------------------------------------
@dataclass
class _Lancamento:
    chave: str
    pasta: str
    indice: int
    tipo: str = ""
    # Pasta anunciada como playlist (posição manda no terminal);
    # --playlist-as-albums anuncia álbum por faixa, mesmo com o
    # link sendo playlist e `tipo` depois virando "playlist".
    playlist_anunciada: bool = False
    titulo: str = ""
    artista: str = ""
    faixas: int = 0
    inicio: float = 0.0
    fim: float | None = None
    completo: bool | None = None
    novas: int = 0
    resumo: dict[str, Any] = field(default_factory=dict)
    terminais: dict[str, str] = field(default_factory=dict)  # id da faixa -> situação
    # id da faixa -> {numero, titulo, artista, situacao, nova}: faixa avulsa
    # mora na pasta do álbum (cabeçalho do relatório é o álbum) e várias
    # avulsas do mesmo álbum dividem a pasta -- o nome/resultado de cada
    # uma vem do evento da faixa, nunca do cabeçalho.
    faixas_nome: dict[str, dict[str, Any]] = field(default_factory=dict)
    falhas: dict[str, str] = field(default_factory=dict)  # id da faixa -> "03 Título"
    # id da faixa -> {numero, titulo, motivo_curto} (resumo parcial/JSON)
    falhas_detalhe: dict[str, dict[str, Any]] = field(default_factory=dict)
    em_voo: dict[str, str] = field(default_factory=dict)  # id/número -> fase
    ultima_pronta: str = ""  # "07 Título" da última que terminou bem

    @property
    def rotulo(self) -> str:
        return _ROTULOS.get(self.tipo.strip().lower(), "Álbum")

    @property
    def nome(self) -> str:
        if self.rotulo in ("Faixa", "Vídeo") and self.faixas_nome:
            primeira = next(iter(self.faixas_nome.values()))
            artista = str(primeira.get("artista") or self.artista)
            titulo = str(primeira.get("titulo") or "")
            partes = [p for p in (artista, titulo) if p]
            if partes:
                return " — ".join(partes)
        partes = [p for p in (self.artista, self.titulo) if p]
        return " — ".join(partes) if partes else os.path.basename(self.pasta)


@dataclass
class _TelaEtapa:
    """Uma tela do buffer ordenado: nome do item + etapa inteira."""

    chave: str  # item (pasta+id/número) p/ deduplicar
    numero: str
    total: int
    nome: str
    etapa: str
    fase: str = ""
    terminal: bool = False  # Pronta/Falha/Já existia: nunca descartar
    criada_em: float = 0.0
    bloco: str = ""  # ocorrência do item dona desta tela (buffer dela)
    prefixo: str = ""  # `Fila i/N · `/`Retry i/N · ` do link dela


@dataclass
class _BlocoTelas:
    """Buffer de etapas de UM item (faixa/vídeo/capa), na ordem dele.

    O banner só sai de um bloco quando o terminal dele já foi exibido
    (ou o escopo fechou sem terminal): etapas de itens seguintes
    ficam bufferizadas, sem intercalar e sem travar o download.
    """

    chave: str  # ocorrência única (item + geração)
    item: str  # chave do item (pasta|id)
    escopo: str  # link + pasta do lançamento
    ordem: tuple  # (link, lançamento, posição geral, chegada)
    posicao: tuple | None = None  # (n, 0) ou (disco, n) no álbum/playlist
    chegada: float = 0.0
    terminal_recebido: bool = False
    terminal_exibido: bool = False
    fechado: bool = False  # escopo/link encerrou: sem etapa nova esperada


@dataclass
class _EscopoTelas:
    """Ordem esperada dentro de um lançamento de um link da fila."""

    chave: str
    posicional: bool = False  # álbum/playlist: ordem é a numeração geral
    seq: int = 0  # chegada do 1º bloco: ordem entre lançamentos do link
    esperado: tuple | None = None  # próxima posição geral a exibir
    fechado: bool = False
    aguardar_ate: float = 0.0  # settle do 1º item do retry (gap conhecido)


def _posicao_numero(numero: str) -> tuple | None:
    """Posição geral do número exibido: `02/10`->(2,0), `01.03`->(1,3)."""
    texto = str(numero or "").strip().strip("[]")
    achado = re.fullmatch(r"(\d+)(?:/(\d+))?", texto)
    if achado:
        return (int(achado.group(1)), 0)
    achado = re.fullmatch(r"(\d+)\.(\d+)", texto)
    if achado:
        return (int(achado.group(1)), int(achado.group(2)))
    return None


# Fase interna -> etapa curta e INTEIRA da tela escalonada.
_ETAPA_TELA = {
    "baixando": "Download",
    "capa": "Capa",
    "letra": "Letra",
    "tags": "Tags",
    "convertendo": "Convertendo",
    "replaygain": "ReplayGain",
    "verificando": "Verificando",
    "pos": "Finalizando",
    "consultando": "Consultando",
    "lendo": "Lendo o link",
}

# Grafia do provedor de letra no banner: o nome real da fonte vencedora
# (o motor devolve `LrcRed`, `BetterLyrics (QQ)`...); `LRCRED` é a
# grafia pedida pelo dono e o `(QQ)` sai p/ a etapa caber em 32.
_PROVEDOR_LETRA = {
    "qobuz": "Qobuz",
    "lrcred": "LRCRED",
    "betterlyrics": "BetterLyrics",
    "binilyrics": "BiniLyrics",
    "musixmatch": "Musixmatch",
    "unison": "Unison",
    "lyricsplus": "LyricsPlus",
    "simpmusic": "SimpMusic",
    "lrclib": "LRCLIB",
    "kugou": "KuGou",
    "megalobiz": "Megalobiz",
}


def etapa_resultado_letra(
    provedor: Any = "",
    sincronizada: Any = None,
    traducao: Any = "",
) -> str:
    """Etapa do resultado da letra: provedor + sincronia numa tela só.

    ``LRCRED - sincronizada`` (nunca fonte numa tela e sincronia
    noutra, nunca só o provedor). Com tradução entregue, a forma
    compacta ``Musixmatch sync/tradução`` é a que cabe em 32 junto do
    nome cortado sem apagar provedor nem sincronia (humana x
    automática continua no COMMENT/resumo). Não sincronizada diz
    ``não sincronizada``; sem provedor conhecido, ``Letra
    sincronizada``/``Letra não sincronizada`` sem inventar fonte.
    """
    nome = " ".join(str(provedor or "").split()).split(" (")[0].strip()
    nome = _PROVEDOR_LETRA.get(nome.lower(), nome)
    if sincronizada is None:
        return nome
    if traducao and sincronizada:
        return f"{nome} sync/tradução" if nome else "Letra sync/tradução"
    if sincronizada:
        return f"{nome} - sincronizada" if nome else "Letra sincronizada"
    if traducao:
        return f"{nome} - tradução" if nome else "Letra com tradução"
    return f"{nome} - não sincronizada" if nome else "Letra não sincronizada"


class Atalho:
    """Assina os eventos e mantém o banner do iOS e o resumo final."""

    def __init__(
        self,
        executar: Callable[[str], int] | None = None,
        esperados: int = 0,
        intervalo: float = INTERVALO_S,
        relogio: Callable[[], float] = time.monotonic,
        faixas_esperadas: int = 0,
        com_json: bool = False,
        rotacao: float = ROTACAO_S,
        inicio_processo: float | None = None,
        escala: int | None = None,
        batida: float | None = None,
        sessao_fila: tuple[int, int] | None = None,
        resultado_arquivo: str = "",
        emitir_resumo: bool = True,
        concorrencia: int = 0,
        modo_retry: bool = False,
        silenciar_saida: bool = False,
        banner: bool = True,
    ) -> None:
        # Só o Atalho de verdade silencia a saída (resultado = resumo).
        # Coletor de terminal/delegado sem --atalho mantém a saída ao vivo.
        self.silenciar_saida = silenciar_saida
        # Coletor de terminal (sem --atalho) não tem banner: drenar
        # telas invisíveis com pausa só atrasaria a fila.
        self.banner = banner
        self._finalizado = False  # finalizar() idempotente (resumo/--done 1x)
        self.esperados = max(0, int(esperados))  # lançamentos prometidos pelos links
        self.faixas_esperadas = max(0, int(faixas_esperadas))
        self.com_json = com_json
        self.intervalo = intervalo
        self.rotacao = rotacao
        self._relogio = relogio
        self._inicio = relogio()
        # Os segundos da partida contam desde o início do processo (não deste
        # objeto): o banner continua de onde `_partida.py` parou.
        self._t0 = self._inicio if inicio_processo is None else inicio_processo
        self.fase = "lendo o link"  # etapa mostrada até o 1º lançamento
        # Fora do iOS não há `progress`: o modo só muda o texto.
        # Mesmo critério da partida (`eh_ios`): a-Shell `darwin` com
        # HOME no container também emite, senão o banner congelava
        # depois da partida (devin); macOS comum não emite.
        if executar is None and (
            _partida.eh_ios() or os.environ.get("ULTRA_DL_FILA_PROGRESSO", "").strip()
        ):
            executar = _executar_progress
        self._executar = executar
        self._trava = threading.Lock()
        self._lancs: dict[str, _Lancamento] = {}
        self._atual: str = ""
        self._etapa: str = ""
        self._aviso: str = ""
        self._aviso_ate: float = 0.0
        self._feitas_max = 0
        self._total_max = 0
        self._ultimo_titulo: str | None = None
        self._ultima_fracao: tuple[int, int] | None = None
        # Anel do iOS em unidades finas (ver `_anel_locked`).
        self.escala = (
            escala_do_ambiente()
            if escala is None
            else max(1, min(int(escala), ESCALA_MAX))
        )
        self.batida = batida_do_ambiente() if batida is None else max(0.0, batida)
        self._anel_n = 0  # maiores valores REAIS do link: nunca voltam atrás
        self._anel_m = 0
        self._anel_parado_desde = self._inicio
        self._batidas = 0  # unidades que a batida já somou à parada atual
        self._anel_enviado: tuple[int, int] = (0, 0)  # local (sem offset)
        # Anel cumulativo da rodada: offset dos links já fechados (ou da
        # base que o consumidor passou ao delegado pelo ambiente). O
        # `done` enviado é offset + local e nunca diminui na sessão.
        self._anel_offset = (0, 0)
        self._anel_correcao = 0  # auto-cura do `_enviar` (reset esquecido)
        self._piso_anel = 0  # maior `done` já enviado ao `progress`
        self._anel_link_indice = 0  # link que o anel local está contando
        self._anel_link_fechado = True  # offset já avançou p/ o link atual
        self._progress_ok = False  # algum `progress` já funcionou
        self.travamento = ""  # preenchido pelo vigia se o download parou
        self.vigia: vigia.Vigia | None = None
        self._sessao: dict[str, Any] = {}
        self._tarefa: asyncio.Task[None] | None = None
        # Fila de links (`dl --atalho @fila`): só preenchido nesse modo.
        self.fila_ativa = False
        self.modo_retry = modo_retry or modo_sessao_externa() == MODO_RETRY
        self.sem_resumo = False  # sem falha/ocupada: só o texto do cli
        self._retry_nome = ""
        self._retry_falta = 0
        self._fila_indice = 0
        self._fila_total = 0
        self._fila_espera = 0
        self._fila_falharam: list[str] = []
        # Sessão externa delegada (ULTRA_DL_FILA_SESSAO/POSICAO): banner com
        # prefixo `Fila i/N ·`, resumo do link suprimido (só JSON) e sem
        # `progress --done` (quem fecha o banner é o consumidor).
        self.sessao_fila = sessao_fila if sessao_fila is not None else posicao_sessao()
        if self.sessao_fila is not None:
            self.fila_ativa = True
            self._fila_indice, self._fila_total = self.sessao_fila
            # Delegado: continua o anel cumulativo do consumidor (base e
            # escala do ambiente da sessão externa), nunca do zero.
            self._anel_offset = base_anel_ambiente()
            # A partida do delegado já mandou base+etapa (até base+6):
            # o piso nasce aí p/ o primeiro envio não voltar atrás.
            self._piso_anel = self._anel_offset[0] + len(_partida.ETAPAS)
            escala_consumidor = escala_anel_ambiente()
            if escala is None and escala_consumidor > 0:
                self.escala = max(1, min(escala_consumidor, ESCALA_MAX))
        self._itens_fila: list[dict[str, Any]] = []
        self._anel_base = (0, 0)  # (feitas,total) antes do link atual
        self._banner_pausado = False  # delegado dono do banner durante a delegação
        self.resultado_arquivo = resultado_arquivo or os.environ.get(
            "ULTRA_DL_FILA_RESULTADO", ""
        )
        self.emitir_resumo = emitir_resumo
        self._ativo_renovado_em = 0.0
        # Sequencial x paralelo: concorrência configurada E em voo observado;
        # com 1 em voo vale o desenho sequencial mesmo se a config permite mais.
        self.concorrencia = max(0, int(concorrencia or 0))
        self._paralelo_visto = False
        self._fase_atual = ""
        self._faixa_atual: dict[str, Any] = {}  # numero/titulo/fase em voo
        self._ultima_pronta = ""  # "07 Título" (paralelo: rotulada como pronta)
        self._espera_texto = ""
        self._espera_fim = 0.0
        self._espera_com_prazo = False
        self._lancs_inicio_link = 0  # agregado do banner é por link da fila
        self._em_voo_sem_pasta: dict[str, str] = {}  # fase antes de haver pasta
        # Buffer ordenado de telas: pendentes de todos os itens; a
        # exibição anda um item por vez, 1 s por tela, na ordem total.
        self._telas: list[_TelaEtapa] = []
        self._tela_atual: _TelaEtapa | None = None
        self._tela_desde = 0.0
        self._percentual_tela = ""
        self._tela_congelada = False
        self._tela_restante_s = TELA_ETAPA_S
        self._blocos: dict[str, _BlocoTelas] = {}  # ocorrência -> buffer
        self._bloco_por_item: dict[str, str] = {}  # item -> ocorrência viva
        self._escopos: dict[str, _EscopoTelas] = {}
        self._seq_bloco = 0
        self._link_seq = 0  # geração do link da fila (ordem entre links)
        self._link_definido: int | None = None
        self._capas_tela: set[str] = set()  # capa uma vez por pasta/link
        self._numero_tela: dict[str, tuple[str, int, str, str]] = {}
        self._ocorrencias_tela: dict[str, list[str]] = {}
        self._seq_ordem = 0  # ordem global lançamento/avulsa no link
        self._escopo_geracao: dict[str, int] = {}
        self.emite_sessao = False  # True quando nenhum hook abriu a sessão de eventos

    # -- eventos -----------------------------------------------------------
    def ao_evento(self, ev: Mapping[str, Any]) -> None:
        """Assinante de `events.assinar`. Roda na thread de quem emitiu."""
        try:
            nome = ev.get("evento")
            with self._trava:
                if nome == "lancamento_iniciado":
                    self._lancamento_iniciado(ev)
                elif nome == "faixa":
                    self._faixa(ev)
                elif nome == "fase":
                    self._fase(ev)
                elif nome == "lancamento_concluido":
                    self._lancamento_concluido(ev)
                elif nome == "sessao_concluida":
                    self._sessao = dict(ev)
        except Exception as exc:
            logger.debug("atalho: evento ignorado (%s)", exc, exc_info=True)

    def _obter(self, pasta: str) -> _Lancamento:
        chave = events._chave_pasta(pasta)
        lanc = self._lancs.get(chave)
        if lanc is None:
            lanc = _Lancamento(
                chave=chave,
                pasta=chave,
                indice=len(self._lancs) + 1,
                inicio=self._relogio(),
            )
            self._lancs[chave] = lanc
        self._atual = chave
        return lanc

    # -- buffer ordenado de telas de etapa -------------------------------
    def _trocar_link_telas_locked(self, indice: int) -> None:
        """Novo link da fila: fecha o escopo anterior, sem descartar tela.

        As etapas bufferizadas do link anterior saem completas, na
        ordem, antes das do link novo (ordem da fila). Só a dedup de
        capa e o número lembrado recomeçam por link.
        """
        if self._link_definido == indice:
            return  # definir_link + definir_item do mesmo link
        self._link_definido = indice
        self._link_seq += 1
        for escopo in self._escopos.values():
            escopo.fechado = True
        for bloco in self._blocos.values():
            bloco.fechado = True
        self._capas_tela = set()
        self._numero_tela = {}
        self._ocorrencias_tela = {}

    def _proxima_seq_ordem(self) -> int:
        self._seq_ordem += 1
        return self._seq_ordem

    def _escopo_chave(self, pasta: str) -> str:
        geracao = self._escopo_geracao.get(pasta, 0)
        return f"{self._link_seq}|{pasta}#{geracao}"

    def _escopo_locked(self, chave: str, posicional: bool) -> _EscopoTelas:
        escopo = self._escopos.get(chave)
        if escopo is None:
            escopo = _EscopoTelas(
                chave=chave, posicional=posicional, seq=self._proxima_seq_ordem()
            )
            self._escopos[chave] = escopo
        elif posicional:
            escopo.posicional = True
        return escopo

    def _bloco_locked(
        self,
        chave: str,
        escopo_chave: str,
        lanc_indice: int,
        posicao: tuple | None,
        posicional: bool,
        *,
        capa: bool = False,
    ) -> _BlocoTelas:
        """Buffer vivo do item, criando a ocorrência na ordem total."""
        atual = self._bloco_por_item.get(chave)
        if atual is not None:
            bloco = self._blocos[atual]
            if not bloco.terminal_exibido:
                return bloco
            # Item repetido depois de exibido (mesmo álbum de novo na
            # fila): ocorrência nova, depois de tudo que já existe.
        self._seq_bloco += 1
        chegada = self._seq_bloco
        escopo_obj = self._escopos.get(escopo_chave)
        seq_escopo = (
            escopo_obj.seq if escopo_obj is not None else self._proxima_seq_ordem()
        )
        if capa:
            # Capa do álbum: antes do 1º item se nada começou; se já
            # há item em exibição no escopo, entra no buffer dele
            # (antes do terminal); senão, entre o último pendente e o
            # próximo -- nunca intercala outro item.
            corrente = self._bloco_atual_locked()
            if (
                corrente is not None
                and corrente.escopo == escopo_chave
                and not corrente.terminal_exibido
            ):
                return corrente
            pendentes = [
                self._blocos[t.bloco]
                for t in self._telas
                if t.bloco in self._blocos
                and self._blocos[t.bloco].escopo == escopo_chave
            ]
            if pendentes:
                ultimo = max(pendentes, key=lambda b: b.ordem)
                ordem = ultimo.ordem[:4] + (chegada,)
                posicao_bloco = ultimo.posicao
            else:
                ordem = (self._link_seq, seq_escopo, 0, 0, chegada)
                posicao_bloco = (0, 0)
        elif posicional and posicao is not None:
            # Álbum/playlist: lançamento pela chegada do 1º bloco dele
            # (não pela pasta: avulsa do álbum A depois da B não volta
            # p/ junto da primeira A), posição geral dentro dele.
            ordem = (self._link_seq, seq_escopo, posicao[0], posicao[1], chegada)
            posicao_bloco = posicao
        elif posicao is not None and not posicional and lanc_indice == 0:
            # Sem lançamento conhecido (terminal solto): numeração geral.
            ordem = (
                self._link_seq,
                self._proxima_seq_ordem(),
                posicao[0],
                posicao[1],
                chegada,
            )
            posicao_bloco = posicao
        else:
            # Faixa/vídeo avulso: ordem da fila/chegada de cada
            # ocorrência, mesmo que o número exibido seja a posição
            # dela no álbum de origem e a pasta se repita (A, B, A).
            ordem = (self._link_seq, self._proxima_seq_ordem(), 0, 0, chegada)
            posicao_bloco = None
        bloco = _BlocoTelas(
            chave=f"{chave}#{chegada}",
            item=chave,
            escopo=escopo_chave,
            ordem=ordem,
            posicao=posicao_bloco,
            chegada=self._relogio(),
            fechado=capa,
        )
        self._blocos[bloco.chave] = bloco
        self._bloco_por_item[chave] = bloco.chave
        if self.concorrencia == 1 and not capa:
            # Sequencial: item novo no mesmo escopo prova que o
            # anterior acabou, mesmo se o terminal dele não emitiu
            # (já existia silencioso) -- fecha o buffer dele p/ a
            # exibição não ficar esperando um terminal que não vem.
            for outro in self._blocos.values():
                if outro.escopo == escopo_chave and outro.chave != bloco.chave:
                    outro.fechado = True
        escopo = self._escopos.get(escopo_chave)
        if (
            escopo is not None
            and escopo.posicional
            and escopo.esperado is None
            and not capa
        ):
            if self.modo_retry:
                # Gap do retry é conhecido: só um settle p/ um número
                # menor que chegue logo atrás não ficar p/ depois.
                if self.concorrencia != 1:
                    escopo.aguardar_ate = self._relogio() + ESPERA_PREDECESSOR_S
            elif posicao is not None:
                escopo.esperado = (1, 1) if posicao[1] else (1, 0)
        return bloco

    def _bloco_atual_locked(self) -> _BlocoTelas | None:
        if self._tela_atual is None:
            return None
        return self._blocos.get(self._tela_atual.bloco)

    def _enfileirar_tela_locked(
        self,
        chave: str,
        numero: str,
        total: int,
        nome: str,
        etapa: str,
        fase: str = "",
        terminal: bool = False,
        chave_capa: str = "",
        escopo: str = "",
        lanc_indice: int = 0,
        tipo_escopo: str = "",
    ) -> None:
        """Bufferiza a etapa no item dela; duplicata não repete a tela.

        Só anexa ao buffer (nunca espera exibição): o download em
        paralelo não trava por causa do banner.
        """
        nome = " ".join(str(nome or "").split())
        etapa = " ".join(str(etapa or "").split())
        if not etapa:
            return
        if fase == "capa":
            marca = chave_capa or chave
            if marca in self._capas_tela:
                return  # capa reaproveitada: uma tela por álbum, sem repetir
            self._capas_tela.add(marca)
        tela = _TelaEtapa(
            chave=chave,
            numero=str(numero or "").strip(),
            total=max(0, int(total or 0)),
            nome=nome,
            etapa=etapa,
            fase=fase,
            terminal=terminal,
            criada_em=self._relogio(),
            prefixo=self._prefixo_fila(),
        )
        id_tela = tela.chave.rsplit("|", 1)[-1]
        for outra in [self._tela_atual, *self._telas]:
            if outra is None or outra.etapa != tela.etapa:
                continue
            bloco_outra = self._blocos.get(outra.bloco)
            if bloco_outra is not None and bloco_outra.terminal_exibido:
                continue  # ocorrência antiga já exibida não deduplica a nova
            # Mesmo item/etapa: chave igual ou mesmo id com/sem pasta
            # (faixa avulsa anuncia Download antes e depois da pasta).
            if (
                outra.chave == tela.chave
                and (not tela.nome or not outra.nome or outra.nome == tela.nome)
            ) or (
                tela.numero
                and outra.numero == tela.numero
                and id_tela
                and outra.chave.rsplit("|", 1)[-1] == id_tela
            ):
                # A versão com pasta sabe total/nome: enriquece a que
                # já estava no buffer em vez de duplicar a tela.
                outra.numero = tela.numero or outra.numero
                outra.total = max(outra.total, tela.total)
                outra.nome = tela.nome or outra.nome
                if terminal and bloco_outra is not None:
                    bloco_outra.terminal_recebido = True
                    bloco_outra.fechado = True
                return
        tipo = str(tipo_escopo or "").strip().lower()
        posicional = tipo in ("album", "álbum", "playlist")
        escopo_chave = self._escopo_chave(escopo)
        self._escopo_locked(escopo_chave, posicional)
        bloco = self._bloco_locked(
            chave,
            escopo_chave,
            lanc_indice,
            _posicao_numero(tela.numero),
            posicional,
            capa=fase == "capa",
        )
        tela.bloco = bloco.chave
        if terminal:
            bloco.terminal_recebido = True
            bloco.fechado = True
        self._telas.append(tela)

    def _bloco_liberado_locked(self, bloco: _BlocoTelas, agora: float) -> bool:
        """O bloco pode começar a exibir agora (ordem total respeitada)?"""
        escopo = self._escopos.get(bloco.escopo)
        if escopo is None or escopo.fechado:
            return True
        if bloco.fechado and bloco.posicao in (None, (0, 0)):
            return True  # capa/avulso fechado não espera predecessor
        if agora < escopo.aguardar_ate:
            return False
        if not escopo.posicional or escopo.esperado is None or bloco.posicao is None:
            return True
        if bloco.posicao <= escopo.esperado:
            return True
        # Predecessor ainda sem evento: no sequencial ele já passou
        # em silêncio; no paralelo, espera o settle (pode ser race de
        # evento ou já-existia silencioso) e então libera o menor.
        if self.concorrencia == 1 or agora - bloco.chegada >= ESPERA_PREDECESSOR_S:
            escopo.esperado = bloco.posicao
            return True
        return False

    def _bloco_encerrado_locked(self, bloco: _BlocoTelas) -> bool:
        """Buffer exibido por inteiro: pode passar ao próximo item."""
        if bloco.terminal_exibido:
            return True
        if not bloco.fechado:
            return False
        return not any(t.bloco == bloco.chave for t in self._telas)

    def _avancar_esperado_locked(self, bloco: _BlocoTelas) -> None:
        escopo = self._escopos.get(bloco.escopo)
        if escopo is None or not escopo.posicional or bloco.posicao is None:
            return
        if escopo.esperado is not None and bloco.posicao < escopo.esperado:
            return
        pos = bloco.posicao
        escopo.esperado = (pos[0], pos[1] + 1) if pos[1] else (pos[0] + 1, 0)

    def _proxima_tela_locked(self, agora: float) -> _TelaEtapa | None:
        """Próxima tela a exibir, sem intercalar item.

        Item em exibição termina primeiro (terminal por último dentro
        dele); só então o menor buffer liberado na ordem total entra.
        """
        corrente = self._bloco_atual_locked()
        if corrente is not None and not self._bloco_encerrado_locked(corrente):
            do_corrente = [t for t in self._telas if t.bloco == corrente.chave]
            if not do_corrente:
                return None  # espera o terminal dele; anel segue andando
            escolhida = min(do_corrente, key=lambda t: (t.terminal, t.criada_em))
            self._telas.remove(escolhida)
            return escolhida
        if corrente is not None:
            self._avancar_esperado_locked(corrente)
        candidatos: dict[str, _BlocoTelas] = {}
        for tela in self._telas:
            bloco = self._blocos.get(tela.bloco)
            if bloco is not None:
                candidatos[bloco.chave] = bloco
        for bloco in sorted(candidatos.values(), key=lambda b: b.ordem):
            if not self._bloco_liberado_locked(bloco, agora):
                # Menor da ordem ainda aguardando predecessor: um
                # bloco de outro escopo/link posterior também espera
                # (ordem da fila), salvo escopo já fechado.
                escopo = self._escopos.get(bloco.escopo)
                if escopo is not None and not escopo.fechado:
                    return None
                continue
            do_bloco = [t for t in self._telas if t.bloco == bloco.chave]
            escolhida = min(do_bloco, key=lambda t: (t.terminal, t.criada_em))
            self._telas.remove(escolhida)
            return escolhida
        return None

    def _congelar_tela_locked(self, agora: float) -> None:
        """Preempção não consome o segundo da tela em exibição."""
        if self._tela_atual is not None and not self._tela_congelada:
            decorrido = agora - self._tela_desde
            self._tela_restante_s = max(0.0, TELA_ETAPA_S - decorrido)
            self._tela_congelada = True

    def _tela_escalonada_locked(self, limite: int, agora: float) -> str:
        """Tela ordenada atual: avança no máximo 1 por segundo, ou ''."""
        if self._tela_congelada:
            # Retoma de onde parou: só falta o resto do segundo dela.
            self._tela_desde = agora - (TELA_ETAPA_S - self._tela_restante_s)
            self._tela_congelada = False
        if self._tela_atual is None:
            proxima = self._proxima_tela_locked(agora)
            if proxima is not None:
                self._tela_atual = proxima
                self._tela_desde = agora
        elif agora - self._tela_desde >= TELA_ETAPA_S:
            # Uma tela por vez, 1 s cada: Pronta/Falha nunca pulam a
            # exibição, mesmo se o relógio saltar (tique é de 0,5 s).
            proxima = self._proxima_tela_locked(agora)
            if proxima is not None:
                self._tela_atual = proxima
                self._tela_desde = agora
        tela = self._tela_atual
        if tela is None:
            return ""
        if tela.terminal:
            bloco = self._blocos.get(tela.bloco)
            if bloco is not None:
                bloco.terminal_exibido = True
        percentual = ""
        # % é da transferência ativa: só entra se a tela de Download
        # for da faixa que está baixando AGORA (tela bufferizada não
        # pega o % de outra faixa; no paralelo quem anda é o anel).
        id_tela = tela.chave.rsplit("|", 1)[-1]
        if (
            tela.fase == "baixando"
            and not self._paralelo()
            and self._faixa_atual.get("fase") == "baixando"
            and id_tela
            and id_tela == str(self._faixa_atual.get("id") or "")
        ):
            fracoes = progresso_bytes.fracoes()
            if len(fracoes) == 1:
                percentual = f" {int(fracoes[0] * 100)}%"
        self._percentual_tela = percentual
        return self._formatar_tela(tela, limite, percentual)

    @staticmethod
    def _formatar_tela(tela: _TelaEtapa, limite: int, percentual: str = "") -> str:
        """`[01/10] Nome - Etapa` em <= limite: nome corta, etapa inteira."""
        numero = tela.numero.strip().strip("[]")
        if "/" in numero or "." in numero:
            cabeca = f"[{numero}]"
        elif numero.isdigit() and tela.total:
            largura = max(2, len(str(tela.total)))
            cabeca = f"[{int(numero):0{largura}d}/{tela.total}]"
        elif numero:
            cabeca = f"[{numero}]"
        else:
            cabeca = ""
        etapa = tela.etapa + percentual
        nome = tela.nome
        if not nome and numero:
            nome = f"Faixa {numero.split('/')[0]}"
        # Orçamento: cabeçalho + nome + " - " + etapa inteira.
        fixo = len(etapa) + (len(cabeca) + 1 if cabeca else 0) + 3
        disponivel = limite - fixo
        if nome and (disponivel >= 2 or 1 <= len(nome) <= disponivel):
            if len(nome) <= disponivel:
                nome_exibido = nome
            elif disponivel >= 5:
                nome_exibido = _meio(nome, disponivel)
            else:
                # Pouco espaço (prefixo + numeração geral + etapa):
                # começo do nome + … identifica melhor que o meio.
                cabeca_nome, usado = [], 0
                for grupo in _aglomerados(nome):
                    if usado + len(grupo) > disponivel - 1:
                        break
                    cabeca_nome.append(grupo)
                    usado += len(grupo)
                nome_exibido = "".join(cabeca_nome).rstrip() + "…"
            partes = [p for p in (cabeca, nome_exibido) if p]
            return " ".join(partes) + f" - {etapa}"
        # Etapa longa (resultado da letra: `BetterLyrics -
        # sincronizada`): `[NN/TT]` + nome + etapa não cabe em 32.
        # O nome cortado identifica a faixa (no paralelo inclusive);
        # o número volta nas telas seguintes. Só sem nome é que o
        # cabeçalho sozinho acompanha a etapa.
        disponivel_nome = limite - len(etapa) - 3
        if nome and disponivel_nome >= 2:
            return f"{_meio(nome, disponivel_nome)} - {etapa}"
        if cabeca and len(cabeca) + 3 + len(etapa) <= limite:
            return f"{cabeca} - {etapa}"
        if len(etapa) <= limite:
            return etapa
        return _meio(etapa, limite)

    def _lancamento_iniciado(self, ev: Mapping[str, Any]) -> None:
        lanc = self._obter(str(ev.get("pasta") or ""))
        lanc.tipo = str(ev.get("tipo") or lanc.tipo)
        if lanc.tipo.strip().lower() == "playlist":
            lanc.playlist_anunciada = True
        if not (lanc.rotulo in ("Faixa", "Vídeo") and lanc.faixas_nome):
            # Faixa avulsa: título/artista daqui são o cabeçalho da pasta
            # (o álbum), não a faixa -- nunca sobrescrevem o nome dela.
            lanc.titulo = str(ev.get("titulo") or lanc.titulo)
            lanc.artista = str(ev.get("artista") or lanc.artista)
        lanc.faixas = max(lanc.faixas, int(ev.get("faixas") or 0))
        # Escopo nasce no anúncio do lançamento: a ordem entre álbuns
        # é a dos lançamentos, mesmo se as fases do 2º chegarem antes.
        # Mesmo álbum de novo depois de concluído: geração nova, p/
        # não voltar p/ junto da primeira vez (A, B, A).
        escopo_chave = self._escopo_chave(lanc.chave)
        anterior = self._escopos.get(escopo_chave)
        if anterior is not None and anterior.fechado:
            self._escopo_geracao[lanc.chave] = (
                self._escopo_geracao.get(lanc.chave, 0) + 1
            )
            escopo_chave = self._escopo_chave(lanc.chave)
        self._escopo_locked(
            escopo_chave, lanc.tipo.strip().lower() in ("album", "álbum", "playlist")
        )
        self._etapa = ""
        if (
            self._itens_fila
            and lanc.nome
            and not self._itens_fila[-1].get("nome")
            and (lanc.rotulo not in ("Faixa", "Vídeo") or lanc.faixas_nome)
        ):
            # Nome aprendido durante o download: vai p/ o item/resumo mesmo
            # se o cache de nomes estava vazio (nunca só o ID). Faixa
            # avulsa espera o evento da faixa (cabeçalho é o álbum).
            self._itens_fila[-1]["nome"] = lanc.nome

    def _avisar(self, texto: str) -> None:
        self._aviso = texto
        self._aviso_ate = self._relogio() + AVISO_S

    def _em_voo_total(self) -> int:
        return sum(len(lanc.em_voo) for lanc in self._lancs.values()) + len(
            self._em_voo_sem_pasta
        )

    def _paralelo(self) -> bool:
        """Paralelo de verdade: >1 em voo agora (ou já visto nesta rodada
        com concorrência > 1). Com 1 em voo, o desenho é o sequencial."""
        em_voo = max(self._em_voo_total(), progresso_bytes.em_andamento())
        if em_voo > 1:
            self._paralelo_visto = True
            return True
        return self._paralelo_visto and self.concorrencia != 1

    def _esperar(self, texto: str, espera_s: float = 0.0) -> None:
        """Espera/retry preempta a rotação (com contagem, quando há prazo)."""
        self._espera_texto = texto
        self._espera_com_prazo = espera_s > 0
        self._espera_fim = self._relogio() + (espera_s if espera_s > 0 else AVISO_S)

    def _fase(self, ev: Mapping[str, Any]) -> None:
        fase = str(ev.get("fase") or "pos")
        numero = str(ev.get("numero") or "").strip()
        chave = str(ev.get("id") or numero or fase)
        pasta = str(ev.get("pasta") or "")
        if pasta and numero:
            # Multidisco com pasta por disco: a fase vem da subpasta
            # física (`Álbum/CD 01`, número `01.01`) e o terminal da
            # pasta do álbum (número local). Sem normalizar, etapa e
            # resultado caem em blocos/escopos diferentes e o banner
            # espera um terminal que nunca chega ao bloco ativo.
            pos = _posicao_numero(numero)
            pai, _, ultimo = pasta.rstrip("/\\").rpartition("/")
            disco = re.fullmatch(r"[^0-9]+?\s*0*(\d+)", ultimo)
            if (
                pos is not None
                and pos[1]
                and pai
                and disco is not None
                and int(disco.group(1)) == pos[0]
                and events._chave_pasta(pai) in self._lancs
            ):
                pasta = pai
        if pasta:
            lanc = self._obter(pasta)
            if fase != "capa":
                # A capa do álbum já foi buscada quando a faixa anda p/ a
                # fase seguinte: não fica em voo p/ sempre (paralelo falso).
                lanc.em_voo.pop("capa", None)
                lanc.em_voo[chave] = fase
            # Capa não é faixa em voo: o id dela é o álbum e contá-la
            # criava paralelo falso (sumia o % do Download sequencial).
            # A mesma faixa pode ter anunciado a fase antes de a pasta
            # existir (avulsa): migra, não conta duas em voo.
            self._em_voo_sem_pasta.pop(chave, None)
            chave_pasta = lanc.chave
        elif fase == "esperando" and not (ev.get("id") or numero):
            # Espera de retry sem identidade da faixa: só a contagem
            # regressiva; entrar em voo criaria faixa fantasma que a
            # conclusão nunca remove (paralelo falso no sequencial).
            chave_pasta = ""
        else:
            # Faixa avulsa/playlist: a fase chega antes de a pasta existir.
            # Não cria lançamento fictício (nunca terminaria e o resumo
            # sairia ok=false); só conta em voo até o evento terminal.
            self._em_voo_sem_pasta[chave] = fase
            chave_pasta = ""
        self._fase_atual = fase
        if fase == "capa":
            # Não rouba a faixa atual: o % do Download continua dela.
            pass
        else:
            self._faixa_atual = {
                "numero": numero,
                "titulo": str(ev.get("titulo") or ""),
                "fase": fase,
                "pasta": chave_pasta,
                "id": chave,
            }
        rotulo = _ROTULO_FASE.get(fase, "Finalizando faixa")
        self._etapa = f"{rotulo} · faixa {numero.zfill(2)}" if numero else rotulo
        if fase != "esperando":
            # Tela ordenada: nome do item + etapa inteira, no buffer
            # dele (exibição na ordem total, sem intercalar). O
            # resultado da letra chega num evento só com
            # provedor/sincronizada/traducao: a etapa é `LRCRED -
            # sincronizada`, nunca fonte e sincronia em telas
            # separadas, e nada é inventado antes de saber.
            detalhe = " ".join(str(ev.get("detalhe") or "").split())
            etapa_tela = _ETAPA_TELA.get(fase, "")
            if fase == "letra":
                if detalhe == "sem_letra":
                    etapa_tela = "Sem letra"
                elif ev.get("sincronizada") is not None or ev.get("provedor"):
                    etapa_tela = etapa_resultado_letra(
                        ev.get("provedor") or detalhe,
                        ev.get("sincronizada"),
                        ev.get("traducao"),
                    )
                elif detalhe == "sync":
                    # Evento antigo (delegado de versão anterior).
                    etapa_tela = etapa_resultado_letra("", True)
                elif detalhe and detalhe.lower() not in ("buscando letra", "letra"):
                    etapa_tela = etapa_resultado_letra(detalhe)
            lanc_fase = self._lancs.get(chave_pasta) if chave_pasta else None
            total_tela = max(
                lanc_fase.faixas if lanc_fase is not None else 0,
                self.faixas_esperadas if not self.fila_ativa else 0,
            )
            nome_tela = str(ev.get("titulo") or "").strip()
            if not nome_tela and lanc_fase is not None:
                nome_tela = lanc_fase.titulo or lanc_fase.nome
            tipo_tela = str(ev.get("tipo") or "").strip().lower()
            if not tipo_tela and lanc_fase is not None:
                tipo_tela = lanc_fase.tipo.strip().lower()
            # Ocorrência = pasta+número+id: a mesma gravação duas
            # vezes na playlist são dois itens (posições distintas),
            # não um bloco só com os resultados juntos.
            chave_tela = (
                f"{chave_pasta}|{numero}|{chave}"
                if numero
                else f"{chave_pasta}|{chave}"
            )
            if numero and chave_pasta:
                ocorrencias = self._ocorrencias_tela.setdefault(
                    f"{chave_pasta}|{chave}", []
                )
                if chave_tela not in ocorrencias:
                    ocorrencias.append(chave_tela)
            if numero or nome_tela:
                self._numero_tela[chave_tela] = (
                    numero,
                    total_tela,
                    nome_tela,
                    tipo_tela,
                )
            # Etapa genérica sem faixa (lendo/consultando) fica na tela
            # de início; capa do álbum entra mesmo sem número.
            if etapa_tela and (numero or fase == "capa"):
                self._enfileirar_tela_locked(
                    chave_tela,
                    numero,
                    total_tela,
                    nome_tela,
                    etapa_tela,
                    fase=fase,
                    # Capa uma vez por álbum: pasta+nome, porque na
                    # playlist álbuns diferentes dividem a pasta e a
                    # capa de cada um é busca real, não reaproveitada.
                    chave_capa=(
                        f"capa|{chave_pasta}|{nome_tela}" if fase == "capa" else ""
                    ),
                    escopo=chave_pasta,
                    lanc_indice=lanc_fase.indice if lanc_fase is not None else 0,
                    tipo_escopo=(
                        lanc_fase.tipo if lanc_fase is not None else tipo_tela
                    ),
                )
        if fase == "esperando":
            tentativa = int(ev.get("tentativa") or 0)
            tentativas = int(ev.get("tentativas") or 0)
            espera = float(ev.get("espera_s") or 0.0)
            if tentativa and tentativas:
                texto = f"⚠ Qobuz lento · tenta {tentativa}/{tentativas}"
            elif espera > 0:
                texto = "Nova tentativa"
            else:
                texto = "⚠ Qobuz lento"
            self._esperar(texto, espera)

    def _faixa(self, ev: Mapping[str, Any]) -> None:
        lanc = self._obter(str(ev.get("pasta") or ""))
        situacao = str(ev.get("situacao") or "")
        if situacao not in _SITUACOES_FINAIS:
            return
        faixa_id = str(ev.get("id") or ev.get("numero") or "")
        numero = str(ev.get("numero") or "").strip()
        titulo = str(ev.get("titulo") or "").strip()
        artista = str(ev.get("artista") or "").strip()
        tipo_item = (
            str(self._itens_fila[-1].get("tipo") or "").lower()
            if self._itens_fila
            else ""
        )
        # Item atual álbum/playlist manda: pasta reaproveitada de faixa
        # avulsa anterior não transforma faixa do álbum em avulsa nem
        # troca o nome do item pelo da última faixa.
        avulsa = tipo_item in ("track", "faixa", "video", "vídeo") or (
            not tipo_item and (lanc.rotulo in ("Faixa", "Vídeo") or not lanc.tipo)
        )
        if tipo_item in ("album", "álbum", "playlist"):
            lanc.tipo = tipo_item
        if avulsa:
            # Faixa avulsa/vídeo: o nome do item é o da própria faixa.
            # O cabeçalho da pasta é o álbum (título/artista do relatório),
            # então o evento da faixa sobrescreve, não só preenche vazio;
            # álbum/playlist não trocam o nome pelo de uma faixa deles.
            # Por id: várias avulsas do mesmo álbum dividem a pasta e cada
            # uma guarda nome/resultado próprios p/ o resumo.
            if faixa_id:
                lanc.faixas_nome[faixa_id] = {
                    "numero": numero,
                    "titulo": titulo,
                    "artista": artista,
                    "situacao": situacao,
                    "nova": bool(ev.get("nova", situacao == "concluido")),
                }
            if titulo:
                lanc.titulo = titulo
            if artista:
                lanc.artista = artista
            if self._itens_fila and titulo:
                nome_faixa = " — ".join(
                    p for p in (artista or lanc.artista, titulo) if p
                )
                if nome_faixa:
                    self._itens_fila[-1]["nome"] = nome_faixa
        lanc.terminais[faixa_id] = situacao
        lanc.em_voo.pop(faixa_id, None)
        lanc.em_voo.pop("capa", None)
        self._em_voo_sem_pasta.pop(faixa_id, None)
        if numero:
            lanc.em_voo.pop(numero, None)
            self._em_voo_sem_pasta.pop(numero, None)
        if situacao == "falha":
            lanc.falhas[faixa_id] = f"{numero.zfill(2)} {titulo}".strip()
            lanc.falhas_detalhe[faixa_id] = {
                "numero": numero,
                "titulo": titulo,
                "motivo_curto": str(ev.get("motivo_curto") or "")
                or events.motivo_curto(ev.get("motivo")),
            }
            # Sem aviso pulando a fila: a tela Falha deste item sai
            # na ordem dele, depois das etapas dos itens anteriores.
        else:
            lanc.falhas.pop(faixa_id, None)
            lanc.falhas_detalhe.pop(faixa_id, None)
            if situacao == "pulada":
                self._etapa = f"Faixa {numero} pulada" if numero else "Faixa pulada"
            else:
                self._etapa = f"Faixa {numero} pronta" if numero else "Faixa pronta"
                pronta = f"{numero.zfill(2)} {titulo}".strip()
                lanc.ultima_pronta = pronta
                self._ultima_pronta = pronta
        # Tela terminal do buffer ordenado (nunca descartada):
        # número/total/nome lembrados da fase (playlist: posição nela).
        chave_tela = f"{lanc.chave}|{faixa_id or numero}"
        # Repetida na playlist: o terminal traz a POSIÇÃO dela
        # (playlist_track_number), então casa com a ocorrência dessa
        # posição -- a que achou o arquivo reservado e virou "Já
        # existia" sem emitir Download não fecha o bloco da outra que
        # ainda baixa; sem etapa nessa posição, nasce bloco terminal
        # dela. Fora da playlist (álbum: número local/multidisco),
        # vale a ocorrência mais antiga ainda sem terminal.
        ocorrencias = self._ocorrencias_tela.get(f"{lanc.chave}|{faixa_id}", [])
        pos_terminal = _posicao_numero(numero)
        # Só a pasta DA playlist (anunciada como playlist): em
        # --playlist-as-albums o link é playlist, mas cada faixa vai
        # p/ a pasta do álbum dela, a etapa usa o nº do álbum e o
        # terminal traz a posição -- casar por posição abriria outro
        # bloco e deixaria o da faixa esperando p/ sempre.
        eh_playlist = lanc.playlist_anunciada
        if (
            eh_playlist
            and pos_terminal is not None
            and pos_terminal[1] == 0
            and 1 <= pos_terminal[0] <= max(lanc.faixas, pos_terminal[0])
            and lanc.faixas
        ):
            casou = None
            for candidata in list(ocorrencias):
                numero_cand = candidata.rsplit("|", 2)[-2]
                if _posicao_numero(numero_cand) != pos_terminal:
                    continue
                bloco_cand = self._blocos.get(self._bloco_por_item.get(candidata, ""))
                if bloco_cand is not None and bloco_cand.terminal_recebido:
                    ocorrencias.remove(candidata)
                    continue
                casou = candidata
                break
            if casou is not None:
                ocorrencias.remove(casou)
                chave_tela = casou
            elif (
                len(ocorrencias) == 1
                and situacao == "concluido"
                and bool(ev.get("nova", True))
            ):
                # Ocorrência única baixando e terminal novo: é dela,
                # mesmo se o número vier como nº da faixa no álbum
                # (posição lembrada da fase manda na tela).
                chave_tela = ocorrencias.pop(0)
            else:
                chave_tela = f"{lanc.chave}|{numero}|{faixa_id}"
        else:
            while ocorrencias:
                candidata = ocorrencias[0]
                bloco_cand = self._blocos.get(self._bloco_por_item.get(candidata, ""))
                if bloco_cand is not None and bloco_cand.terminal_recebido:
                    ocorrencias.pop(0)
                    continue
                chave_tela = ocorrencias.pop(0)
                break
        lembrado = self._numero_tela.get(chave_tela)
        if lembrado is None and numero:
            lembrado = self._numero_tela.get(f"{lanc.chave}|{numero}")
        numero_tela, total_tela, nome_tela, tipo_tela = (
            lembrado
            if lembrado is not None
            else (
                numero,
                max(lanc.faixas, self.faixas_esperadas if not self.fila_ativa else 0),
                titulo,
                "",
            )
        )
        tipo_ev = str(ev.get("tipo") or "").strip().lower()
        video = _eh_video(tipo_ev or tipo_tela) or lanc.rotulo == "Vídeo"
        if situacao == "falha":
            etapa_terminal = "Falha"
        elif situacao == "pulada":
            etapa_terminal = "Pulada"
        elif not bool(ev.get("nova", True)):
            etapa_terminal = "Já existia ✓"
        else:
            etapa_terminal = "Pronto ✓" if video else "Pronta ✓"
        self._enfileirar_tela_locked(
            chave_tela,
            numero_tela or numero,
            total_tela or lanc.faixas,
            titulo or nome_tela,
            etapa_terminal,
            fase="terminal",
            terminal=True,
            escopo=lanc.chave,
            lanc_indice=lanc.indice,
            tipo_escopo=lanc.tipo or tipo_ev,
        )

    def _lancamento_concluido(self, ev: Mapping[str, Any]) -> None:
        lanc = self._obter(str(ev.get("pasta") or ""))
        lanc.tipo = str(ev.get("tipo") or lanc.tipo)
        if lanc.rotulo in ("Faixa", "Vídeo") and lanc.faixas_nome:
            # Cabeçalho do relatório é o álbum: não sobrescreve o nome da
            # faixa avulsa já aprendido do evento dela (artista só de
            # reserva, quando a faixa não trouxe).
            lanc.artista = lanc.artista or str(ev.get("artista") or "")
        else:
            lanc.titulo = str(ev.get("titulo") or lanc.titulo)
            lanc.artista = str(ev.get("artista") or lanc.artista)
        lanc.completo = bool(ev.get("completo"))
        lanc.novas = int(ev.get("faixas_novas") or 0)
        lanc.resumo = dict(ev.get("resumo") or {})
        lanc.fim = self._relogio()
        lanc.em_voo.clear()
        # Lançamento fechou: predecessor silencioso não segura mais o
        # buffer; os itens dele saem completos, na ordem, e libera o
        # próximo lançamento/link.
        escopo_chave = self._escopo_chave(lanc.chave)
        escopo = self._escopos.get(escopo_chave)
        if escopo is not None:
            escopo.fechado = True
        for bloco in self._blocos.values():
            if bloco.escopo == escopo_chave:
                bloco.fechado = True
        for detalhe in ev.get("falhas_detalhe") or []:
            if not isinstance(detalhe, dict):
                continue
            numero = str(detalhe.get("numero") or "").strip()
            titulo = str(detalhe.get("titulo") or "").strip()
            chave = str(detalhe.get("id") or numero or titulo)
            if chave and chave in lanc.terminais:
                # Só falha da sessão atual: relatório persistente da
                # pasta traz falhas antigas de faixas não pedidas agora.
                lanc.falhas.setdefault(chave, f"{numero.zfill(2)} {titulo}".strip())
                if lanc.rotulo in ("Faixa", "Vídeo") and titulo:
                    lanc.faixas_nome.setdefault(
                        chave,
                        {
                            "numero": numero,
                            "titulo": titulo,
                            "artista": lanc.artista,
                            "situacao": "falha",
                            "nova": False,
                        },
                    )
                lanc.falhas_detalhe[chave] = {
                    "numero": numero,
                    "titulo": titulo,
                    "motivo_curto": str(detalhe.get("motivo_curto") or "")
                    or events.motivo_curto(detalhe.get("motivo")),
                }
        if lanc.completo:
            self._etapa = "Concluído"
        elif self._telas or (
            self._tela_atual is not None and not self._tela_atual.terminal
        ):
            # Ainda há etapas bufferizadas p/ mostrar em ordem; o
            # parcial já aparece nas telas Falha e no resumo final,
            # sem aviso pulando na frente delas.
            self._etapa = "Concluído"
        else:
            est = self._estatisticas(lanc)
            prontas = est["prontas"]
            if est["total"] and prontas > 0:
                self._avisar(f"⚠ Parcial · {prontas}/{est['total']} prontas")
            else:
                incompleto = "incompleta" if lanc.rotulo != "Álbum" else "incompleto"
                self._avisar(f"⚠ {lanc.rotulo} {incompleto}")

    # -- fila de links -----------------------------------------------------
    def definir_link(
        self,
        indice: int,
        total: int,
        espera: int,
        *,
        retry: bool = False,
        nome: str = "",
        falta: int = 0,
    ) -> None:
        """O consumidor da fila vai começar o link `indice` de `total`."""
        with self._trava:
            self.fila_ativa = True
            if retry:
                self.modo_retry = True
            self._retry_nome = " ".join(str(nome or "").split())
            self._retry_falta = max(0, int(falta or 0))
            self._fila_indice = indice
            self._fila_total = total
            self._fila_espera = espera
            self._etapa = ""
            self._lancs_inicio_link = len(self._lancs)
            self._paralelo_visto = False
            self._ultima_pronta = ""
            self._espera_texto = ""
            self._trocar_link_telas_locked(indice)
            self._comecar_link_anel_locked(indice)

    def _comecar_link_anel_locked(self, indice: int) -> None:
        """Começa o anel local do link sem zerar o cumulativo da rodada.

        `definir_link` + `definir_item` do mesmo link chamam duas vezes:
        a segunda é no-op. Link anterior sem `finalizar_item` fecha aqui
        com o que o anel local viu (offset avança, nunca volta).
        """
        if indice == self._anel_link_indice and not self._anel_link_fechado:
            return
        if not self._anel_link_fechado:
            self._fechar_link_anel_locked()
        feitas = sum(self._feitas_lanc(lanc) for lanc in self._lancs.values())
        total = sum(
            max(lanc.faixas, len(lanc.terminais)) for lanc in self._lancs.values()
        )
        self._feitas_max = max(self._feitas_max, feitas)
        self._total_max = max(self._total_max, total, self._feitas_max)
        self._anel_base = (self._feitas_max, self._total_max)
        self._anel_n = self._anel_m = 0
        self._anel_enviado = (0, 0)
        self._batidas = 0
        self._anel_parado_desde = self._relogio()
        self._anel_link_indice = indice
        self._anel_link_fechado = False

    def _fechar_link_anel_locked(self, dados: Any = None) -> None:
        """Fecha o link: offset avança o total dele (anel cumulativo).

        Nativo: denominador local final (batida inclusa). Delegado: total
        final do JSON interno (ou o `anel` final que ele reportou, se a
        auto-cura dele andou além). Link sem total conhecido avança uma
        faixa, p/ o `done` nunca ficar parado atrás do piso.
        """
        if self._anel_link_fechado:
            return
        self._anel_link_fechado = True
        unidades = 0
        if isinstance(dados, dict) and dados:
            total_json = max(
                _inteiro(dados.get("faixas") or dados.get("total")),
                _prontas_dos_dados(dados) + _inteiro(dados.get("falhas")),
            )
            unidades = total_json * self.escala
            anel_final = dados.get("anel")
            if isinstance(anel_final, (list, tuple)) and len(anel_final) == 2:
                unidades = max(unidades, _inteiro(anel_final[0]) - self._anel_offset[0])
        if not unidades:
            _feitas, total_link = self._totais()
            unidades = max(self._anel_m, self._anel_n, total_link * self.escala)
        unidades = max(unidades, self.escala) + self._anel_correcao
        self._anel_correcao = 0
        # O item fechado já entrou no offset: a base local passa a ser
        # tudo o que os lançamentos somam, p/ `_totais` não devolver o
        # mesmo item outra vez no envio final (`finalizar`).
        self._anel_base = (self._feitas_max, self._total_max)
        offset = self._anel_offset[0] + unidades
        self._anel_offset = (offset, offset)
        self._piso_anel = max(self._piso_anel, offset)
        self._anel_n = self._anel_m = 0
        self._anel_enviado = (0, 0)
        self._batidas = 0
        self._anel_parado_desde = self._relogio()

    def base_anel_atual(self) -> tuple[tuple[int, int], int]:
        """(base cumulativa, escala) p/ passar ao delegado deste link."""
        with self._trava:
            return self._anel_offset, self.escala

    def definir_item(
        self,
        item: Any,
        indice: int,
        total: int,
        espera: int,
        *,
        retry: bool = False,
        nome: str = "",
        falta: int = 0,
    ) -> tuple[tuple[int, int], int]:
        """Começa um item da fila única (programa dono pode ser o Tidal).

        Item delegado pausa o banner daqui: quem avisa o iOS é o programa
        dono, em sessão externa com prefixo `Fila i/N ·`. Devolve a base
        cumulativa do anel + escala p/ o consumidor passar ao delegado.
        """
        with self._trava:
            self.fila_ativa = True
            if retry:
                self.modo_retry = True
            self._retry_nome = " ".join(str(nome or "").split())
            self._retry_falta = max(0, int(falta or 0))
            self._fila_indice = indice
            self._fila_total = total
            self._fila_espera = espera
            self._etapa = ""
            self._lancs_inicio_link = len(self._lancs)
            self._paralelo_visto = False
            self._ultima_pronta = ""
            self._espera_texto = ""
            self._trocar_link_telas_locked(indice)
            self._comecar_link_anel_locked(indice)
            programa = str(getattr(item, "dono", "") or getattr(item, "programa", ""))
            self._itens_fila.append(
                {
                    # Sem dono (link não reconhecido, ex.: mix do
                    # Tidal) fica "" — nunca vira Qobuz no resumo.
                    "programa": programa,
                    "tipo": str(getattr(item, "tipo", "") or ""),
                    "link": str(getattr(item, "link", "") or ""),
                    "nome": nome or str(getattr(item, "nome_legivel", "") or ""),
                    "ok": True,
                    "motivo": "",
                    "dados": {},
                    "lancs_inicio": len(self._lancs),
                    "indice": indice,
                }
            )
            perfil_item = str(getattr(item, "perfil", "") or "")
            # Delegado também quando o consumidor delega o próprio Qobuz
            # pelas flags salvas no item (mesmo perfil): quem avisa o iOS
            # é o filho, e o offset avança pelo total/anel do JSON dele
            # -- sem a marca, o pai descartava esse total, reservava só
            # uma faixa e o próximo link ficava abaixo do piso do filho.
            self._banner_pausado = (
                programa not in ("", "qobuz")
                or perfil_item != os.environ.get("QOBUZ_DL_PROFILE", "").strip()
                or (programa == "qobuz" and bool(getattr(item, "flags", None)))
            )
            # Delegado (outro programa, outro perfil Qobuz ou flags
            # salvas): o resumo vem do JSON dele, não dos lançamentos
            # locais (que ficam vazios).
            self._itens_fila[-1]["delegado"] = self._banner_pausado
            resultado = (self._anel_offset, self.escala)
            # Backlog do link nativo anterior sai em ordem ANTES de o
            # delegado assumir o banner; senão as telas velhas
            # apareceriam depois das do programa dono, fora da ordem
            # da fila. Teto total curto: não trava a fila.
            dreno = self._coletar_dreno_locked() if self._banner_pausado else []
        if dreno:
            self._enviar_dreno(dreno)
        return resultado

    def finalizar_item(self, registro: Any) -> None:
        """Fecha o item atual com o resultado (nativo ou JSON do delegado)."""
        with self._trava:
            self._banner_pausado = False
            if not self._itens_fila:
                return
            atual = self._itens_fila[-1]
            atual["ok"] = bool(getattr(registro, "ok", True))
            atual["motivo"] = str(getattr(registro, "motivo", "") or "")
            atual["nome"] = str(getattr(registro, "nome", "") or atual["nome"])
            dados = getattr(registro, "dados", None)
            if isinstance(dados, dict):
                atual["dados"] = dados
                if not atual["nome"]:
                    subitens = dados.get("itens")
                    if isinstance(subitens, list) and subitens:
                        primeiro = subitens[0]
                        if isinstance(primeiro, dict):
                            atual["nome"] = str(primeiro.get("nome") or "")
            if not atual["nome"]:
                inicio = int(atual.get("lancs_inicio") or 0)
                proprios = list(self._lancs.values())[inicio:]
                if proprios and proprios[0].nome:
                    atual["nome"] = proprios[0].nome
            if atual["nome"] and not getattr(registro, "nome", ""):
                try:
                    registro.nome = atual["nome"]
                except Exception:
                    pass
            if not atual["motivo"]:
                inicio = int(atual.get("lancs_inicio") or 0)
                proprios = list(self._lancs.values())[inicio:]
                estat = [self._estatisticas(lanc) for lanc in proprios]
                total = sum(e["total"] for e in estat)
                falhas = sum(e["falhas"] for e in estat)
                prontas = sum(e["prontas"] for e in estat)
                if falhas:
                    detalhe = [
                        d for lanc in proprios for d in self._detalhe_falhas_lanc(lanc)
                    ]
                    motivo_faixa = (
                        str(detalhe[0].get("motivo_curto") or "") if detalhe else ""
                    )
                    if prontas:
                        atual["motivo"] = (
                            f"parcial: {prontas}/{total} prontas, "
                            f"{falhas} falha(s)"
                            + (f" ({motivo_faixa})" if motivo_faixa else "")
                        )
                    elif motivo_faixa:
                        atual["motivo"] = motivo_faixa
                    try:
                        if not getattr(registro, "motivo", ""):
                            registro.motivo = atual["motivo"]
                    except Exception:
                        pass
            if getattr(registro, "programa", ""):
                atual["programa"] = str(registro.programa)
            if getattr(registro, "tipo", ""):
                atual["tipo"] = str(registro.tipo)
            # Offset cumulativo avança o total deste link (delegado: o
            # total final do JSON interno dele).
            self._fechar_link_anel_locked(
                dados if atual.get("delegado") and isinstance(dados, dict) else None
            )

    def registrar_link_falho(self, link: str) -> None:
        with self._trava:
            self.fila_ativa = True
            if link not in self._fila_falharam:
                self._fila_falharam.append(link)

    def problemas(self) -> int:
        """Contador que só sobe: faixas com falha e álbuns incompletos."""
        with self._trava:
            total = 0
            for lanc in self._lancs.values():
                total += len(lanc.falhas)
                if lanc.completo is False and not lanc.falhas:
                    total += 1
            return total

    def detalhe_link(self) -> dict[str, Any]:
        """Detalhe do link atual (nativo/delegado) p/ fila e resumo.

        Mesmo formato do JSON interno: nome, novas, já estavam
        (puladas), prontas/total, faltaram com motivo e completo real
        (13/13 sem falha é completo, mesmo com código de saída 1)."""
        with self._trava:
            lancs = list(self._lancs.values())[self._lancs_inicio_link :]
            item_atual = dict(self._itens_fila[-1]) if self._itens_fila else {}
        detalhe: dict[str, Any] = {
            "nome": "",
            "tipo": "",
            "novas": 0,
            "ja_estavam": 0,
            "prontas": 0,
            "total": 0,
            "falhas": 0,
            "faltaram": [],
            "motivo": "",
            "completo": False,
            "login_expirado": False,
        }
        dados = (
            item_atual.get("dados") if isinstance(item_atual.get("dados"), dict) else {}
        )
        if item_atual.get("delegado") and dados:
            from qobuz_dl.auxiliares.fila import detalhe_do_json

            return detalhe_do_json(dados)
        for lanc in lancs:
            est = self._estatisticas(lanc)
            detalhe["novas"] += est["novas"]
            detalhe["ja_estavam"] += est["puladas"]
            detalhe["prontas"] += est["prontas"]
            detalhe["total"] += est["total"]
            detalhe["falhas"] += est["falhas"]
            if not detalhe["nome"] and len(lancs) == 1:
                detalhe["nome"] = lanc.nome
                detalhe["tipo"] = lanc.rotulo.lower()
            for falha in self._detalhe_falhas_lanc(lanc):
                detalhe["faltaram"].append(
                    {
                        "numero": str(falha.get("numero") or ""),
                        "titulo": str(falha.get("titulo") or ""),
                        "motivo": str(
                            falha.get("motivo_curto") or falha.get("motivo") or ""
                        ),
                    }
                )
            if not detalhe["motivo"] and detalhe["faltaram"]:
                detalhe["motivo"] = str(detalhe["faltaram"][0].get("motivo") or "")
        if not detalhe["nome"]:
            detalhe["nome"] = str(item_atual.get("nome") or self._retry_nome or "")
        detalhe["completo"] = bool(
            # Vários lançamentos (discografia): álbum que falhou sem
            # anunciar não entra na conta, então não declara completo.
            len(lancs) == 1
            and not detalhe["falhas"]
            and not detalhe["faltaram"]
            and detalhe["total"]
            and detalhe["prontas"] >= detalhe["total"]
        )
        return detalhe

    def ultimo_nome(self) -> str:
        """Nome do lançamento atual (aprendido no download), ou ``""``."""
        with self._trava:
            lanc = self._lancs.get(self._atual)
            return lanc.nome if lanc is not None else ""

    def _tela_fila(self) -> str:
        if self._fila_espera:
            return (
                f"Fila: {self._fila_espera} esperando · "
                f"link {self._fila_indice}/{self._fila_total}"
            )
        return f"Fila · link {self._fila_indice}/{self._fila_total}"

    def espelhar(self, texto: Any) -> None:
        """Recebe cada mensagem do terminal; só o mapa curto vai ao banner."""
        vigia.pulso()  # qualquer mensagem do programa é sinal de vida
        mapeada = mapear_etapa(texto)
        if mapeada is None:
            return  # desconhecida: mantém a fase genérica, sem texto cru
        fase, rotulo, espera = mapeada
        with self._trava:
            self._fase_atual = fase
            numero = str(self._faixa_atual.get("numero") or "")
            self._etapa = (
                f"{rotulo} · faixa {numero.zfill(2)}"
                if numero and fase in ("letra", "tags", "capa", "baixando")
                else rotulo
            )
            if fase == "esperando":
                self._esperar(rotulo, espera)

    # -- banner ------------------------------------------------------------
    @staticmethod
    def _feitas_lanc(lanc: _Lancamento) -> int:
        # Álbum encerrado conta inteiro: a barra fecha mesmo se alguma faixa
        # nunca gerou evento (por exemplo, já existia).
        if lanc.completo is None:
            return len(lanc.terminais)
        return max(len(lanc.terminais), lanc.faixas)

    def _totais(self) -> tuple[int, int]:
        lancs = self._lancs.values()
        feitas = sum(self._feitas_lanc(lanc) for lanc in lancs)
        total = sum(max(lanc.faixas, len(lanc.terminais)) for lanc in lancs)
        total = max(total, self.faixas_esperadas)
        # O total pode crescer, o feito nunca volta (é a regra do `progress`).
        self._feitas_max = max(self._feitas_max, feitas)
        self._total_max = max(self._total_max, total, self._feitas_max)
        if self.fila_ativa:
            # Anel por link: desconta o que os links anteriores somaram.
            base_feitas, base_total = self._anel_base
            return (
                max(0, self._feitas_max - base_feitas),
                max(0, self._total_max - base_total),
            )
        return self._feitas_max, self._total_max

    def _anel_locked(self) -> tuple[int, int]:
        """(feito, total) do ANEL do iOS, em unidades finas. Chamar com a trava.

        O iOS pode cancelar o Long Command cujo anel não anda. Cada faixa vale
        `escala` unidades: os bytes baixados ocupam os primeiros 85 % dela e o
        resto é reserva para o pós-processamento. Se nada mudar por `batida`
        segundos (conversão, letras, rede parada, leitura de uma playlist
        enorme), o anel avança 1 unidade, mesmo que o progresso real esteja
        parado ou atrás do anel; se a reserva acabar, o total cresce. O anel só
        fecha com todas as faixas prontas e o que já foi enviado nunca volta.
        Com `escala` 1 é o modo antigo: uma unidade por faixa pronta.
        O retorno é o anel CUMULATIVO da rodada (offset dos links já
        fechados + anel local): `done` e denominador nunca diminuem,
        mesmo trocando de link/retry/delegado.
        """
        if self.fila_ativa and self._anel_link_fechado and self._itens_fila:
            # Item da fila já fechado: só o offset acumulado. Recalcular
            # o item somava suas faixas de novo (37000 -> 54000 no envio
            # final) e a batida inflaria o total sem link aberto. Direto
            # e sessão delegada sem item local não entram aqui.
            return self._anel_global((0, 0))
        feitas, total = self._totais()
        esc = self.escala
        if esc <= 1:
            return self._anel_global((feitas, total))
        agora = self._relogio()
        parado = self._anel_parado_desde
        if total <= 0:
            # Antes do 1º lançamento: só a batida, continuando de onde a partida parou.
            if self.batida > 0 and agora - parado >= self.batida:
                self._batidas += 1
                parado = agora
            self._anel_parado_desde = parado
            if self._batidas:
                n = len(_partida.ETAPAS) + 1 + self._batidas
                m = n + esc
                n = max(n, self._anel_enviado[0])
                m = max(m, self._anel_enviado[1], n)
                self._anel_n, self._anel_m = n, m
                self._anel_enviado = (n, m)
            return self._anel_global(self._anel_enviado)
        parcial = int(progresso_bytes.parcial() * esc * FRACAO_BYTES_ANEL)
        real_m = total * esc
        real_n = min(feitas * esc + parcial, real_m)
        pendente = feitas < total
        n, m = max(self._anel_n, self._anel_enviado[0]), self._anel_m
        if real_n > n:  # o progresso real manda
            n = real_n
            parado = agora
        elif pendente and self.batida > 0 and agora - parado >= self.batida:
            if n + 1 >= max(m, real_m):  # reserva esgotada: o total pode crescer
                m = max(m, real_m) + esc
            n += 1  # a batida: o anel SEMPRE anda
            parado = agora
        m = max(m, real_m, self._anel_enviado[1], n + (1 if pendente else 0))
        if not pendente:  # tudo pronto: anel cheio
            n = m = max(n, m, real_m)
        self._anel_n, self._anel_m = n, m
        self._anel_parado_desde = parado
        self._anel_enviado = (n, m)
        return self._anel_global((n, m))

    def _anel_global(self, local: tuple[int, int]) -> tuple[int, int]:
        """Anel local + offset cumulativo (+ correção da auto-cura)."""
        n = self._anel_offset[0] + local[0] + self._anel_correcao
        m = self._anel_offset[1] + local[1] + self._anel_correcao
        return n, max(m, n)

    def _prefixo_fila(self) -> str:
        """`Fila i/N · ` só quando informa (N > 1); `Fila 1/1` não gasta tela.

        No retry o prefixo é `Retry i/N · ` (sem `Retry 1/1`; com 1
        falho, `Retry · ` informa o modo e libera o nome)."""
        if self.sessao_fila is not None:
            indice, total = self.sessao_fila
        elif self.fila_ativa:
            indice, total = self._fila_indice, self._fila_total
        else:
            return ""
        if self.modo_retry:
            return f"Retry {indice}/{total} · " if total > 1 else "Retry · "
        return f"Fila {indice}/{total} · " if total > 1 else ""

    def _titulo_com_prefixo_locked(self) -> str:
        """Título com prefixo de fila/retry, <= 32, etapa inteira.

        O prefixo é o do link DONO da tela exibida: backlog do link
        anterior continua `Fila 1/2 ·` mesmo com o link 2 já baixando.
        Etapa longa (resultado da letra) não cabe com prefixo + nome
        em 32: nessa tela o prefixo sai (ele volta nas telas
        seguintes) em vez de a etapa ser cortada ou o nome sumir.
        Aviso/espera/travamento preemptando mantêm o prefixo atual.
        """
        agora = self._relogio()
        preemptando = (
            self.travamento
            or (self._aviso and agora < self._aviso_ate)
            or (self._espera_texto and agora < self._espera_fim)
        )
        if not preemptando and self._lancs.get(self._atual) is not None:
            escalonada = self._tela_escalonada_locked(TITULO_MAX, agora)
            tela = self._tela_atual
            if escalonada and tela is not None:
                prefixo = tela.prefixo
                if not prefixo:
                    return escalonada
                limite = TITULO_MAX - len(prefixo)
                if len(tela.etapa) + 7 > limite:
                    return escalonada
                return prefixo + self._formatar_tela(
                    tela, limite, self._percentual_tela
                )
        prefixo = self._prefixo_fila()
        limite = TITULO_MAX - len(prefixo)
        texto = self._titulo_locked(limite)
        if not prefixo:
            return texto
        return _meio(prefixo + texto, TITULO_MAX)

    def titulo(self) -> str:
        """Título atual do banner: uma linha, <= 32 caracteres sempre."""
        with self._trava:
            return self._titulo_com_prefixo_locked()

    def _lancs_do_link(self) -> list[_Lancamento]:
        lancs = list(self._lancs.values())
        if self.fila_ativa:
            return lancs[self._lancs_inicio_link :] or lancs[-1:]
        return lancs

    def _agregado(self) -> tuple[int, int, int]:
        """(prontas, total, falhas) do link atual."""
        lancs = self._lancs_do_link()
        prontas = sum(self._estatisticas(lanc)["prontas"] for lanc in lancs)
        total = sum(max(lanc.faixas, len(lanc.terminais)) for lanc in lancs)
        if self.faixas_esperadas and not self.fila_ativa:
            total = max(total, self.faixas_esperadas)
        falhas = sum(len(lanc.falhas) for lanc in lancs)
        return prontas, total, falhas

    def _tela_progresso(self, limite: int) -> str:
        """Tela-casa: agregado real, sem `Álbum 1/1` e com falha visível."""
        lancs = self._lancs_do_link()
        prontas, total, falhas = self._agregado()
        if falhas and total:
            base = f"{prontas}/{total} prontas · ⚠ {falhas} " + (
                "falha" if falhas == 1 else "falhas"
            )
            return _meio(base, limite)
        if len(lancs) > 1:
            rotulos = {lanc.rotulo for lanc in lancs}
            nome = (
                "álbuns"
                if rotulos == {"Álbum"}
                else "playlists"
                if rotulos == {"Playlist"}
                else "lançamentos"
            )
            base = f"{len(lancs)} {nome} · {prontas}/{total} faixas"
            return base if len(base) <= limite else _meio(base, limite)
        lanc = lancs[0] if lancs else self._lancs.get(self._atual)
        if lanc is None:
            return _meio("Qobuz · lendo o link", limite)
        if lanc.rotulo == "Faixa" and total <= 1 and not self.faixas_esperadas:
            base = "Faixa"
        elif total:
            base = f"{lanc.rotulo} {prontas}/{total}"
        else:
            base = lanc.rotulo
        if self.esperados > 1 and not self.fila_ativa:
            posicao = f"{lanc.rotulo} {lanc.indice}/{self.esperados}"
            if total:
                posicao += f" · {prontas}/{total}"
            base = posicao
        artista = lanc.artista or lanc.titulo
        if artista and len(base) + 3 < limite:
            return f"{base} · {_meio(artista, limite - len(base) - 3)}"
        return _meio(base, limite)

    def _tela_andamento(self, lanc: _Lancamento) -> str:
        """Compat: tela de progresso (sem `[ ÁLBUM ] 1/1`)."""
        return self._tela_progresso(TITULO_MAX)

    def _tela_nome(self, limite: int, agora: float) -> str:
        """Nome cortado no meio; vários ativos ciclam em ordem estável."""
        lancs = [lanc for lanc in self._lancs_do_link() if lanc.nome]
        if not lancs:
            return ""
        passo = self.rotacao if self.rotacao > 0 else 1.0
        indice = int((agora - self._inicio) // passo) % len(lancs)
        lanc = lancs[indice]
        return nome_banner(lanc.artista, lanc.titulo or lanc.nome, limite)

    def _tela_faixa_atual(self, limite: int) -> str:
        """Sequencial: `07/13 · Título · 62%` (% só aqui, da faixa atual)."""
        lanc = self._lancs.get(self._atual)
        if lanc is None:
            return ""
        numero = str(self._faixa_atual.get("numero") or "").strip()
        titulo = str(self._faixa_atual.get("titulo") or "").strip()
        if not numero:
            numero = str(min(len(lanc.terminais) + 1, lanc.faixas or 1))
        total = lanc.faixas or self.faixas_esperadas or 1
        cabeca = f"{numero.zfill(2)}/{total}"
        fracoes = progresso_bytes.fracoes()
        percentual = f" · {int(fracoes[0] * 100)}%" if len(fracoes) == 1 else ""
        if titulo:
            disponivel = limite - len(cabeca) - 3 - len(percentual)
            if disponivel >= 4:
                return f"{cabeca} · {_meio(titulo, disponivel)}{percentual}"
        return _meio(f"{cabeca}{percentual}", limite)

    def _tela_em_voo(self, limite: int) -> str:
        """Paralelo: contagem por fase (`4 baixando · 1 na letra`)."""
        contagem: dict[str, int] = {}
        for lanc in self._lancs_do_link():
            for fase in lanc.em_voo.values():
                contagem[fase] = contagem.get(fase, 0) + 1
        for fase in self._em_voo_sem_pasta.values():
            contagem[fase] = contagem.get(fase, 0) + 1
        baixando_bytes = progresso_bytes.em_andamento()
        if baixando_bytes > contagem.get("baixando", 0):
            contagem["baixando"] = baixando_bytes
        ordem = (
            "baixando",
            "letra",
            "capa",
            "tags",
            "esperando",
            "convertendo",
            "replaygain",
            "verificando",
            "consultando",
            "pos",
            "lendo",
        )
        partes = [
            f"{contagem[fase]} {_ROTULO_EM_VOO[fase]}"
            for fase in ordem
            if contagem.get(fase)
        ]
        if not partes:
            return ""
        texto = " · ".join(partes)
        while len(texto) > limite and len(partes) > 1:
            partes.pop()  # degrada pela prioridade: sai a fase menos central
            texto = " · ".join(partes)
        return _meio(texto, limite)

    def _tela_ultima_pronta(self, limite: int) -> str:
        """Paralelo: última pronta rotulada como pronta, com o que falta."""
        if not self._ultima_pronta:
            return ""
        prontas, total, falhas = self._agregado()
        faltam = max(total - prontas - falhas, 0)
        cauda = f" · falta {faltam}" if faltam == 1 else f" · faltam {faltam}"
        if not faltam:
            cauda = ""
        disponivel = limite - 2 - len(cauda)
        if disponivel < 4:
            return _meio(f"✓ {self._ultima_pronta}", limite)
        return f"✓ {_meio(self._ultima_pronta, disponivel)}{cauda}"

    def _titulo_locked(self, limite: int = TITULO_MAX) -> str:
        limite = max(8, limite)
        agora = self._relogio()
        if self.travamento:
            self._congelar_tela_locked(agora)
            return _meio("⚠ Travou · sem sinal de vida", limite)
        if self._aviso and agora < self._aviso_ate:
            self._congelar_tela_locked(agora)
            return _meio(self._aviso, limite)  # falha: fica parada 8 s
        if self._espera_texto and agora < self._espera_fim:
            self._congelar_tela_locked(agora)
            restante = int(self._espera_fim - agora + 0.999)
            texto = self._espera_texto
            if texto.startswith("Nova tentativa") or texto == "Aguardando":
                texto = f"{texto} em {restante} s"
                if len(texto) > limite:
                    texto = f"Espera {restante}s"
            elif self._espera_com_prazo and restante > 0:
                # "⚠ Qobuz lento · tenta 2/5 · 20 s": tentativa E prazo.
                texto = f"{texto} · {restante} s"
            return _meio(texto, limite)
        lanc = self._lancs.get(self._atual)
        if lanc is None:
            if self.modo_retry and self._retry_nome:
                passo = self.rotacao if self.rotacao > 0 else 0
                vez = int((agora - self._inicio) // passo) % 2 if passo else 0
                if self._retry_falta and vez == 1:
                    # Sem prefixo duplicado: a tela já é `Retry · falta N`
                    # (o prefixo `Retry i/N · ` entra em titulo/_enviar).
                    return _meio(
                        titulo_falta(self._retry_falta).removeprefix("Retry · "), limite
                    )
                return encurtar_nome(self._retry_nome, limite)
            decorridos = max(int(agora - self._t0), 0)
            segundos = decorridos - decorridos % 2
            for lendo in (
                f"Qobuz · {self.fase} · {segundos} s",
                f"{self.fase.capitalize()} · {segundos} s",
                self.fase.capitalize(),
            ):
                if len(lendo) <= limite:
                    return lendo
            return _meio(self.fase.capitalize(), limite)
        # Fila escalonada: cada tela é um passo real (nome + etapa), no
        # sequencial e no paralelo, sem rotação/agregado no meio.
        escalonada = self._tela_escalonada_locked(limite, agora)
        if escalonada:
            return escalonada
        progresso = self._tela_progresso(limite)
        nome = self._tela_nome(limite, agora)
        etapa = _meio(self._etapa, limite) if self._etapa else ""
        if self._paralelo():
            meio_telas = [
                tela
                for tela in (
                    self._tela_em_voo(limite),
                    self._tela_ultima_pronta(limite),
                    nome,
                )
                if tela
            ]
        else:
            meio_telas = [
                tela for tela in (self._tela_faixa_atual(limite), nome, etapa) if tela
            ]
        if self.modo_retry and self._retry_falta:
            meio_telas.append(titulo_falta(self._retry_falta).removeprefix("Retry · "))
        if not meio_telas:
            return progresso
        # Progresso é a tela-casa: metade do tempo (prog, X, prog, Y...).
        telas: list[str] = []
        for tela in meio_telas:
            telas.extend((progresso, tela))
        passo = self.rotacao if self.rotacao > 0 else 0
        indice = int((agora - self._inicio) // passo) % len(telas) if passo else 0
        return _meio(telas[indice], limite)

    def _enviar(self, forcar: bool = False) -> None:
        """Manda ao `progress` só o que mudou. Chamar só da thread do laço."""
        if not self.banner:
            return  # dry-run/simulação/coletor: sem telas nem andamento
        with self._trava:
            if self._banner_pausado and not forcar:
                return  # o delegado é o dono do banner agora
            titulo = self._titulo_com_prefixo_locked()
            fracao = self._anel_locked()
            # Defesa piso/auto-cura: se algum caminho esqueceu o offset
            # (reset do anel local, partida do delegado), o `done` nunca
            # sai menor que o maior já enviado -- desloca o anel inteiro
            # p/ cima do piso e guarda a correção p/ os próximos envios
            # e p/ o fechamento do link.
            if fracao[1] > 0 and fracao[0] < self._piso_anel:
                delta = self._piso_anel - fracao[0] + 1
                self._anel_correcao += delta
                fracao = (fracao[0] + delta, fracao[1] + delta)
            atual = self._lancs.get(self._atual)
            nome = atual.nome if atual is not None else ""
        # No iPad o banner só mostra o anel: o texto vai também para o `listar`.
        publicar_andamento(_CONTROLE.sub(" ", titulo), nome)
        if self.sessao_fila is not None:
            agora = self._relogio()
            if agora - self._ativo_renovado_em >= 5.0:
                self._ativo_renovado_em = agora
                try:
                    from qobuz_dl.auxiliares.fila import Fila as _Fila

                    # Token do consumidor no ambiente: renova a marca
                    # dele, nunca cria/rouba outra.
                    _Fila().marcar_ativo()
                except Exception:  # marca é cortesia; download segue
                    pass
        if self._executar is None:
            return
        comandos: list[str] = []
        if forcar or titulo != self._ultimo_titulo:
            seguro = shlex.quote(_CONTROLE.sub(" ", titulo))
            comandos.append(f"progress --title {seguro}")
        if fracao[1] <= 0:
            if self._ultima_fracao is None:
                comandos.append("progress --indeterminate")
        elif fracao != self._ultima_fracao:
            comandos.append(f"progress {fracao[0]}/{fracao[1]}")
        passageira = False  # falha de um `progress` que já funcionou antes
        for comando in comandos:
            if self._executar is None:
                break
            try:
                if self._executar(comando) != 0:
                    if self._progress_ok:
                        logger.debug("atalho: `progress` falhou; tenta de novo")
                        passageira = True
                        break
                    logger.debug("atalho: `progress` indisponível; banner desligado")
                    self._executar = None
                else:
                    self._progress_ok = True
            except Exception as exc:
                logger.debug("atalho: falha ao chamar progress: %s", exc)
                if self._progress_ok:
                    passageira = True
                else:
                    self._executar = None
                break
        if passageira:
            return  # não marca como enviado: o próximo tique repete
        self._ultimo_titulo = titulo
        self._ultima_fracao = fracao
        if fracao[1] > 0:
            self._piso_anel = max(self._piso_anel, fracao[0])

    async def _laco(self) -> None:
        while True:
            await asyncio.sleep(self.intervalo)
            # Vigia pediu saída forçada e o laço está vivo (tarefa
            # travada, laço não): fecha o banner daqui, thread do
            # laço/principal -- da thread do vigia o --done se
            # perderia no ios_system. Laço bloqueado é o sinal.
            vigia.executar_saida_forcada_na_principal()
            try:
                self._enviar()
            except Exception as exc:
                logger.debug("atalho: tique ignorado (%s)", exc, exc_info=True)

    # -- ciclo de vida -----------------------------------------------------
    def iniciar(self) -> None:
        global _ATIVO
        _ATIVO = self
        if self.silenciar_saida:
            ui.configure(atalho=True)
            ui.garantir_logging_atalho()
        ui.estado.espelho = _espelhar
        try:
            self._tarefa = asyncio.get_running_loop().create_task(self._laco())
        except RuntimeError:
            self._tarefa = None  # sem laço: só o envio final
        self._enviar(forcar=True)

    def parar(self) -> None:
        global _ATIVO
        if self._tarefa is not None:
            self._tarefa.cancel()
            self._tarefa = None
        if ui.estado.espelho is _espelhar:
            ui.estado.espelho = None
        if _ATIVO is self:
            _ATIVO = None

    def _coletar_dreno_locked(self) -> list[_TelaEtapa]:
        """Telas pendentes em ordem total, p/ drenar. Chamar com a trava."""
        self._aviso = ""
        self._espera_texto = ""
        for escopo in self._escopos.values():
            escopo.fechado = True
            escopo.aguardar_ate = 0.0
        for bloco in self._blocos.values():
            bloco.fechado = True
        pendentes: list[_TelaEtapa] = []
        atual = self._tela_atual
        if atual is not None and self._telas:
            bloco_atual = self._blocos.get(atual.bloco)
            if not (
                atual.terminal
                and bloco_atual is not None
                and bloco_atual.terminal_exibido
            ):
                pendentes.append(atual)
        agora = self._relogio()
        while self._telas:
            proxima = self._proxima_tela_locked(agora)
            if proxima is None:  # defensivo: fechado sempre libera
                proxima = self._telas.pop(0)
            pendentes.append(proxima)
            self._tela_atual = proxima
            if proxima.terminal:
                bloco_terminal = self._blocos.get(proxima.bloco)
                if bloco_terminal is not None:
                    bloco_terminal.terminal_exibido = True
        return pendentes

    def _enviar_dreno(self, pendentes: list[_TelaEtapa]) -> None:
        """Mostra o dreno em ordem, com teto total `DRENO_FINAL_S`.

        Durante o download cada tela fica 1 s; no dreno a pausa
        encolhe com o backlog p/ resumo/fila não atrasarem demais.
        """
        if not pendentes or not self.banner:
            return  # sem banner, nada a mostrar: sem pausa invisível
        pausa = min(0.5, DRENO_FINAL_S / len(pendentes))
        for indice, tela in enumerate(pendentes):
            with self._trava:
                self._tela_atual = tela
                self._tela_desde = self._relogio()
                self._tela_congelada = False
            try:
                self._enviar(forcar=True)
            except Exception as exc:
                logger.debug("atalho: dreno falhou (%s)", exc, exc_info=True)
                return
            if indice + 1 < len(pendentes):
                time.sleep(pausa)

    def _drenar_terminais_final(self) -> None:
        """Mostra as telas ainda bufferizadas, em ordem, antes de encerrar."""
        with self._trava:
            pendentes = self._coletar_dreno_locked()
        self._enviar_dreno(pendentes)

    def _fechar_banner(self) -> None:
        """Manda o --done (se dono) e confirma a posse p/ a partida.

        Banner desligado (dry-run/simulação) NÃO confirma: se a
        partida abriu antes da detecção, quem fecha é o fechamento
        final (`main`/`atexit`), exatamente uma vez. Consumidor
        dono (canal/SEM_DONE) confirma sem mandar --done.
        """
        if _consumidor_fecha_banner():
            _partida.confirmar_fechado()
            return
        if self.banner and self._executar is not None:
            try:
                self._executar("progress --done")
            except Exception as exc:
                logger.debug("atalho: progress --done falhou: %s", exc)
            _partida.confirmar_fechado()

    def finalizar(self, ok: bool, interrompida: bool = False) -> None:
        """Último envio ao banner, resumo em texto e `progress --done`."""
        if self._finalizado:
            return
        self._finalizado = True
        self.parar()
        try:
            self._drenar_terminais_final()
            self._enviar()
        except Exception as exc:
            logger.debug("atalho: último envio falhou (%s)", exc, exc_info=True)
        encerrar_andamento()
        if self.sem_resumo and not interrompida:
            self._fechar_banner()
            if self.silenciar_saida:
                # O texto final único já saiu pelo cli (resultado);
                # intermediário guardado é descartado com ele.
                ui.encerrar_saida_atalho()
            return
        texto, dados = self.resumo(ok and not interrompida, interrompida)
        if self.silenciar_saida and "[ LINKS QUE FALHARAM ]" not in texto:
            # Link rejeitado sem evento (URL inválida/indisponível no
            # handle_url): o motivo estava no buffer e o resumo sozinho
            # só diria "nenhum álbum foi processado".
            motivos = self._motivos_sem_evento()
            if motivos:
                bloco = "\n".join(f"{MARCA_ATENCAO} {m}" for m in motivos)
                texto = f"{texto}\n\n[ LINKS QUE FALHARAM ]\n{bloco}"
        if self.resultado_arquivo:
            try:
                with open(self.resultado_arquivo, "w", encoding="utf-8") as arquivo:
                    json.dump(dados, arquivo, ensure_ascii=False)
            except OSError as exc:
                logger.debug("atalho: sem arquivo de resultado (%s)", exc)
        if self.emitir_resumo:
            if self.silenciar_saida:
                # Resultado único: descarta aviso/erro/log guardado.
                ui.emitir_resultado_atalho(texto)
            else:
                ui.emit_always(texto)
        if self.silenciar_saida:
            ui.encerrar_saida_atalho()
        self._fechar_banner()

    @staticmethod
    def _motivos_sem_evento() -> list[str]:
        """Motivos de link rejeitado guardados no buffer (sem URL/query)."""
        motivos: list[str] = []
        for texto, _fim in list(ui.estado.atalho_buffer):
            limpo = _ANSI.sub("", str(texto)).strip()
            limpo = re.sub(r"^\[!\]\s*", "", limpo)
            if limpo.startswith("URL inválida"):
                motivo = "URL inválida: use URLs de https://play.qobuz.com"
            elif limpo.startswith("URL pulada"):
                motivo = (
                    "URL pulada: conteúdo vazio ou indisponível "
                    "(bloqueio regional/removido)"
                )
            else:
                continue
            if motivo not in motivos:
                motivos.append(motivo)
        return motivos[:FALHAS_POR_ALBUM]

    # -- resumo final ------------------------------------------------------
    @staticmethod
    def _estatisticas(lanc: _Lancamento) -> dict[str, Any]:
        """Contagens de um lançamento (do relatório, ou das faixas vistas)."""
        terminais = list(lanc.terminais.values())
        resumo = lanc.resumo
        if lanc.rotulo in ("Faixa", "Vídeo") and lanc.faixas_nome:
            # Avulsa(s) da sessão: relatório da pasta é persistente e
            # traz faixas/falhas antigas não pedidas agora -- conta só
            # as identificadas nesta sessão, por id.
            entradas = list(lanc.faixas_nome.values())
            falhas = sum(1 for e in entradas if e.get("situacao") == "falha")
            puladas = sum(
                1
                for e in entradas
                if e.get("situacao") == "pulada"
                or (e.get("situacao") == "concluido" and not e.get("nova", True))
            )
            novas = sum(
                1
                for e in entradas
                if e.get("situacao") == "concluido" and e.get("nova", True)
            )
            total = len(entradas)
            prontas = total - falhas
            return {
                "total": total,
                "novas": novas,
                "puladas": puladas,
                "falhas": falhas,
                "prontas": prontas,
                "bom": falhas == 0 and prontas == total,
            }
        falhas = max(len(lanc.falhas), int(resumo.get("falhas") or 0))
        puladas = int(resumo.get("puladas") or 0) or terminais.count("pulada")
        if lanc.completo is None:
            novas = terminais.count("concluido")
        else:
            novas = lanc.novas
        total = int(resumo.get("total") or 0) or max(lanc.faixas, len(lanc.terminais))
        avulsa_ok = (
            lanc.rotulo in ("Faixa", "Vídeo")
            and lanc.completo is None
            and bool(terminais)
        )
        bom = falhas == 0 and (lanc.completo is True or avulsa_ok)
        # Prontas de verdade: baixadas agora + já no disco. Falha, pendente
        # e nunca tentada não são prontas (o anel conta terminais, isto não).
        prontas = max(novas + puladas, int(resumo.get("concluidas") or 0))
        if resumo.get("pendentes") is not None and total:
            prontas = min(
                prontas, max(total - falhas - int(resumo.get("pendentes") or 0), 0)
            )
        if lanc.completo is True and not falhas:
            prontas = max(prontas, total)
        return {
            "total": total,
            "novas": novas,
            "puladas": puladas,
            "falhas": falhas,
            "prontas": min(prontas, total) if total else prontas,
            "bom": bom,
        }

    def _detalhe(self, lanc: _Lancamento, est: Mapping[str, Any]) -> str:
        partes: list[str]
        sem_terminal = not (
            est["novas"] or est["puladas"] or est["falhas"] or est["prontas"]
        )
        if lanc.completo is None and (
            lanc.rotulo not in ("Faixa", "Vídeo") or sem_terminal
        ):
            partes = ["não terminou"]
            if est["falhas"]:
                partes.append(_plural(est["falhas"], "falha", "falhas"))
        elif est["falhas"] or est["puladas"]:
            video = lanc.rotulo == "Vídeo"
            partes = [
                _plural(
                    est["novas"],
                    "novo" if video else "nova",
                    "novos" if video else "novas",
                )
            ]
            if est["puladas"]:
                if self.modo_retry:
                    partes.append(
                        f"{est['puladas']} já estava"
                        if est["puladas"] == 1
                        else f"{est['puladas']} já estavam"
                    )
                else:
                    partes.append(
                        _plural(
                            est["puladas"],
                            "pulado" if video else "pulada",
                            "pulados" if video else "puladas",
                        )
                    )
            if est["falhas"]:
                partes.append(_plural(est["falhas"], "falha", "falhas"))
        else:
            video = lanc.rotulo == "Vídeo"
            partes = [
                _plural(
                    est["total"],
                    "vídeo" if video else "faixa",
                    "vídeos" if video else "faixas",
                )
            ]
        if lanc.fim is not None:
            partes.append(_duracao_texto(lanc.fim - lanc.inicio))
        return " · ".join(p for p in partes if p)

    @staticmethod
    def _linhas_falhas(falhas: Any) -> list[str]:
        """`falhou: 07 Título` + `motivo: tempo esgotado (rede)` por faixa."""
        recuo = RECUO * 2
        linhas: list[str] = []
        lista = list(falhas or [])
        for entrada in lista[:FALHAS_POR_ALBUM]:
            if isinstance(entrada, dict):
                numero = str(entrada.get("numero") or "").strip()
                titulo = str(entrada.get("titulo") or "").strip()
                nome = f"{numero.zfill(2)} {titulo}".strip() or "faixa"
                motivo = _motivo_resumo(
                    entrada.get("motivo_curto") or entrada.get("motivo")
                )
            else:
                nome, motivo = str(entrada), ""
            linhas.append(f"{recuo}falhou: {_curto(nome, NOME_MAX)}")
            if motivo:
                linhas.append(f"{recuo}motivo: {_curto(motivo, NOME_MAX)}")
        if len(lista) > FALHAS_POR_ALBUM:
            linhas.append(f"{recuo}… e mais {len(lista) - FALHAS_POR_ALBUM}")
        return linhas

    @staticmethod
    def _detalhe_falhas_lanc(lanc: _Lancamento) -> list[dict[str, Any]]:
        if lanc.falhas_detalhe:
            return list(lanc.falhas_detalhe.values())
        return [
            {"numero": "", "titulo": nome, "motivo_curto": ""}
            for nome in lanc.falhas.values()
        ]

    _ROTULOS_TIPO = {
        "album": "Álbum",
        "track": "Faixa",
        "playlist": "Playlist",
        "artist": "Artista",
        "label": "Gravadora",
        "video": "Vídeo",
    }

    def _itens_resumo(self) -> list[dict[str, Any]]:
        """Itens da rodada p/ resumo/JSON: nativos dos lançamentos + delegados."""
        with self._trava:
            lancs = list(self._lancs.values())
            itens = [dict(item) for item in self._itens_fila]
        resultado: list[dict[str, Any]] = []
        for item in itens:
            dados = item.get("dados") or {}
            programa = str(item.get("programa") or "")
            tipo = str(item.get("tipo") or "")
            if programa == "qobuz" and not item.get("delegado"):
                inicio = int(item.get("lancs_inicio") or 0)
                # Lançamentos deste link: os criados desde o início dele,
                # até o próximo item começar.
                fim = len(lancs)
                posicao = itens.index(item)
                if posicao + 1 < len(itens):
                    fim = int(itens[posicao + 1].get("lancs_inicio") or fim)
                proprios = lancs[inicio:fim]
                estat = [self._estatisticas(lanc) for lanc in proprios]
                nome = item.get("nome") or (proprios[0].nome if proprios else "")
                resultado.append(
                    {
                        "programa": programa,
                        "tipo": tipo
                        or (proprios[0].rotulo.lower() if proprios else ""),
                        "link": item.get("link", ""),
                        "nome": nome,
                        "ok": bool(item.get("ok", True))
                        and all(e["bom"] for e in estat),
                        "motivo": item.get("motivo", ""),
                        "total": sum(e["total"] for e in estat),
                        "videos": sum(
                            e["total"]
                            for lanc, e in zip(proprios, estat)
                            if lanc.rotulo == "Vídeo"
                        ),
                        "novas": sum(e["novas"] for e in estat),
                        "novas_videos": sum(
                            e["novas"]
                            for lanc, e in zip(proprios, estat)
                            if lanc.rotulo == "Vídeo"
                        ),
                        "puladas": sum(e["puladas"] for e in estat),
                        "puladas_videos": sum(
                            e["puladas"]
                            for lanc, e in zip(proprios, estat)
                            if lanc.rotulo == "Vídeo"
                        ),
                        "falhas": sum(e["falhas"] for e in estat),
                        "prontas": sum(e["prontas"] for e in estat),
                        "parcial": (
                            sum(e["prontas"] for e in estat) > 0
                            and sum(e["falhas"] for e in estat) > 0
                        ),
                        "falhas_detalhe": [
                            detalhe
                            for lanc in proprios
                            for detalhe in self._detalhe_falhas_lanc(lanc)
                        ],
                        "lancamentos": [
                            {
                                "nome": lanc.nome,
                                "rotulo": lanc.rotulo,
                                "falhas_detalhe": self._detalhe_falhas_lanc(lanc),
                                **self._estatisticas(lanc),
                            }
                            for lanc in proprios
                        ],
                    }
                )
            else:
                subitens = dados.get("itens") if isinstance(dados, dict) else None
                nome = item.get("nome") or ""
                falhas_detalhe: list[dict[str, Any]] = []
                if isinstance(dados, dict) and isinstance(
                    dados.get("falhas_detalhe"), list
                ):
                    falhas_detalhe = [
                        d for d in dados["falhas_detalhe"] if isinstance(d, dict)
                    ]
                if isinstance(subitens, list) and subitens:
                    primeiro = subitens[0] if isinstance(subitens[0], dict) else {}
                    nome = nome or str(primeiro.get("nome") or "")
                    if not falhas_detalhe:
                        # Raiz e itens trazem as MESMAS falhas no JSON do
                        # delegado: escolher uma fonte, nunca concatenar.
                        for sub in subitens:
                            if isinstance(sub, dict) and isinstance(
                                sub.get("falhas_detalhe"), list
                            ):
                                falhas_detalhe.extend(
                                    d
                                    for d in sub["falhas_detalhe"]
                                    if isinstance(d, dict)
                                )
                # Vídeo nunca conta como faixa: campo do dono, subitem
                # vídeo (álbum/playlist misto) ou o próprio tipo do link.
                total_item = (
                    _inteiro(dados.get("faixas") or dados.get("total"))
                    if isinstance(dados, dict)
                    else 0
                )
                videos_item = (
                    _inteiro(dados.get("videos")) if isinstance(dados, dict) else 0
                )
                novas_videos_item = (
                    _inteiro(dados.get("novas_videos"))
                    if isinstance(dados, dict)
                    else 0
                )
                puladas_videos_item = (
                    _inteiro(dados.get("puladas_videos"))
                    if isinstance(dados, dict)
                    else 0
                )
                if not videos_item and isinstance(subitens, list):
                    videos_item = sum(
                        _inteiro(sub.get("total"))
                        for sub in subitens
                        if isinstance(sub, dict) and _eh_video(sub.get("tipo"))
                    )
                    novas_videos_item = sum(
                        _inteiro(sub.get("novas"))
                        for sub in subitens
                        if isinstance(sub, dict) and _eh_video(sub.get("tipo"))
                    )
                    puladas_videos_item = sum(
                        _inteiro(sub.get("puladas"))
                        for sub in subitens
                        if isinstance(sub, dict) and _eh_video(sub.get("tipo"))
                    )
                if _eh_video(tipo) and not videos_item:
                    videos_item = total_item
                    novas_videos_item = (
                        _inteiro(dados.get("novas")) if isinstance(dados, dict) else 0
                    )
                    puladas_videos_item = (
                        _inteiro(dados.get("puladas")) if isinstance(dados, dict) else 0
                    )
                # Sem filtro por número/título: discos diferentes podem
                # repetir os dois e são falhas distintas.
                resultado.append(
                    {
                        "programa": programa,
                        "tipo": tipo,
                        "link": item.get("link", ""),
                        "nome": nome,
                        "ok": bool(item.get("ok", True)),
                        "motivo": item.get("motivo", ""),
                        "total": total_item,
                        "videos": videos_item,
                        "novas": _inteiro(dados.get("novas"))
                        if isinstance(dados, dict)
                        else 0,
                        "novas_videos": novas_videos_item,
                        "puladas": _inteiro(dados.get("puladas"))
                        if isinstance(dados, dict)
                        else 0,
                        "puladas_videos": puladas_videos_item,
                        "falhas": _inteiro(dados.get("falhas"))
                        if isinstance(dados, dict)
                        else 0,
                        "prontas": _prontas_dos_dados(dados),
                        "parcial": bool(
                            isinstance(dados, dict)
                            and (
                                dados.get("parcial")
                                or (
                                    _inteiro(dados.get("faixas") or dados.get("total"))
                                    > _inteiro(dados.get("falhas"))
                                    > 0
                                )
                            )
                        ),
                        "falhas_detalhe": falhas_detalhe,
                        "lancamentos": subitens if isinstance(subitens, list) else [],
                    }
                )
        return resultado

    def resumo(
        self, ok: bool, interrompida: bool = False
    ) -> tuple[str, dict[str, Any]]:
        """Resumo final: clássico, único da fila, ou só JSON (sessão externa)."""
        if self.sessao_fila is None and not self._itens_fila:
            return self._resumo_classico(ok, interrompida)
        interrompida = interrompida or bool(self.travamento)
        if self.sessao_fila is not None and not self._itens_fila:
            # Delegado baixando um link: o item é ele mesmo.
            with self._trava:
                lancs = list(self._lancs.values())
            estat = [self._estatisticas(lanc) for lanc in lancs]
            itens: list[dict[str, Any]] = [
                {
                    "programa": "qobuz",
                    "tipo": lancs[0].rotulo.lower() if lancs else "",
                    "link": "",
                    "nome": lancs[0].nome if lancs else "",
                    "ok": bool(ok and not interrompida)
                    and all(e["bom"] for e in estat),
                    "motivo": "",
                    "total": sum(e["total"] for e in estat),
                    "videos": sum(
                        e["total"]
                        for lanc, e in zip(lancs, estat)
                        if lanc.rotulo == "Vídeo"
                    ),
                    "novas": sum(e["novas"] for e in estat),
                    "novas_videos": sum(
                        e["novas"]
                        for lanc, e in zip(lancs, estat)
                        if lanc.rotulo == "Vídeo"
                    ),
                    "puladas": sum(e["puladas"] for e in estat),
                    "puladas_videos": sum(
                        e["puladas"]
                        for lanc, e in zip(lancs, estat)
                        if lanc.rotulo == "Vídeo"
                    ),
                    "falhas": sum(e["falhas"] for e in estat),
                    "prontas": sum(e["prontas"] for e in estat),
                    "parcial": (
                        sum(e["prontas"] for e in estat) > 0
                        and sum(e["falhas"] for e in estat) > 0
                    ),
                    "falhas_detalhe": [
                        detalhe
                        for lanc in lancs
                        for detalhe in self._detalhe_falhas_lanc(lanc)
                    ],
                    "lancamentos": [
                        {
                            "nome": lanc.nome,
                            "rotulo": lanc.rotulo,
                            "falhas_detalhe": self._detalhe_falhas_lanc(lanc),
                            **e,
                        }
                        for lanc, e in zip(lancs, estat)
                    ],
                }
            ]
        else:
            itens = self._itens_resumo()
        falharam = list(self._fila_falharam)
        falhas = sum(_inteiro(i["falhas"]) for i in itens)
        novas = sum(_inteiro(i["novas"]) for i in itens)
        puladas = sum(_inteiro(i["puladas"]) for i in itens)
        faixas = sum(_inteiro(i["total"]) for i in itens)
        videos = sum(_inteiro(i.get("videos")) for i in itens)
        novas_videos = sum(_inteiro(i.get("novas_videos")) for i in itens)
        puladas_videos = sum(_inteiro(i.get("puladas_videos")) for i in itens)
        todos_ok = all(i["ok"] for i in itens) and not falharam
        dados: dict[str, Any] = {
            # Completo real (13/13, sem falha) vence código de saída 1.
            "ok": bool(itens and todos_ok and not interrompida and (ok or bool(itens))),
            "programa": "qobuz",
            "albuns": sum(
                (len(i["lancamentos"]) if isinstance(i["lancamentos"], list) else 0)
                or 1
                for i in itens
            ),
            "faixas": faixas,
            "videos": videos,
            "novas": novas,
            "novas_videos": novas_videos,
            "puladas": puladas,
            "puladas_videos": puladas_videos,
            "falhas": falhas,
            "prontas": sum(_inteiro(i.get("prontas")) for i in itens),
            "parcial": any(i.get("parcial") for i in itens),
            "falhas_detalhe": [
                detalhe for i in itens for detalhe in (i.get("falhas_detalhe") or [])
            ],
            "itens": [
                {
                    "programa": i["programa"],
                    "tipo": i["tipo"],
                    "link": i["link"],
                    "nome": i["nome"],
                    "ok": i["ok"],
                    "total": i["total"],
                    "videos": _inteiro(i.get("videos")),
                    "novas": i["novas"],
                    "novas_videos": _inteiro(i.get("novas_videos")),
                    "puladas": i["puladas"],
                    "puladas_videos": _inteiro(i.get("puladas_videos")),
                    "falhas": i["falhas"],
                    "prontas": _inteiro(i.get("prontas")),
                    "parcial": bool(i.get("parcial")),
                    "motivo_curto": _motivo_resumo(i.get("motivo")),
                    "falhas_detalhe": i.get("falhas_detalhe") or [],
                }
                for i in itens
            ],
        }
        if self.fila_ativa:
            dados["fila"] = {
                "links": self._fila_indice,
                "falharam": len(falharam),
            }
        if self.sessao_fila is not None:
            # Sessão externa: resumo do link suprimido, só o JSON p/ o
            # consumidor agregar no resumo único dele. `total` e o anel
            # final vão junto p/ o offset cumulativo dele avançar certo.
            dados["total"] = faixas
            with self._trava:
                dados["anel"] = list(self._anel_locked())
            return json.dumps(dados, ensure_ascii=False, separators=(",", ":")), dados
        duracao = self._relogio() - self._inicio
        tempo = _duracao_texto(duracao)
        parcial = any(i.get("parcial") for i in itens)
        prontas = sum(_inteiro(i.get("prontas")) for i in itens)
        if interrompida:
            status = (
                f"{MARCA_ATENCAO} Retry interrompido"
                if self.modo_retry
                else "Interrompido"
            )
        elif self.modo_retry and not falhas and todos_ok and faixas:
            status = (
                f"{MARCA_OK} Retry · {_prontas_de(faixas, faixas - videos, videos)}"
            )
        elif self.modo_retry and parcial:
            status = (
                f"{MARCA_ATENCAO} Retry parcial · "
                f"{_prontas_de(prontas, faixas - videos, videos)}"
            )
        elif self.modo_retry and not todos_ok:
            status = (
                f"{MARCA_ATENCAO} Retry · {_prontas_de(prontas, faixas - videos, videos)}"
                if faixas
                else f"{MARCA_ATENCAO} Retry · 0 de {len(itens)} link(s) completos"
            )
        elif parcial:
            status = f"{MARCA_ATENCAO} Parcial · {_prontas_de(prontas, faixas - videos, videos)}"
        elif falhas:
            status = f"Concluído com {_plural(falhas, 'falha', 'falhas')}"
        elif not todos_ok:
            status = "Concluído com pendências"
        else:
            status = f"Concluído · {_contagem_itens(faixas - videos, videos)}"
        cabeca = [
            status
            if parcial or self.modo_retry
            else " · ".join(p for p in (status, tempo) if p),
            _totais_texto(
                novas,
                novas_videos,
                puladas,
                puladas_videos,
                falhas,
                retry=self.modo_retry,
            ),
        ]
        if self.travamento:
            cabeca.append(f"{MARCA_ATENCAO} {self.travamento}")
        texto_fila = _plural(self._fila_indice, "link", "links")
        if falharam:
            verbo = "não baixou" if len(falharam) == 1 else "não baixaram"
            texto_fila += f" · {len(falharam)} {verbo}"
        cabeca.append(f"{'Retry' if self.modo_retry else 'Fila'}: {texto_fila}")
        blocos: list[str] = []
        for item in itens:
            rotulo_tipo = self._ROTULOS_TIPO.get(
                str(item["tipo"]).lower(), str(item["tipo"] or "Link")
            )
            programa_item = str(item["programa"] or "").upper()
            etiqueta_item = (
                f"[ {programa_item} · {rotulo_tipo.upper()} ]"
                if programa_item
                else f"[ {rotulo_tipo.upper()} ]"
            )
            linhas = [etiqueta_item]
            marca = MARCA_OK if item["ok"] else MARCA_ATENCAO
            nome_bruto = str(item["nome"] or "")
            if not nome_bruto and not item["tipo"]:
                # Sem tipo/dono (link não reconhecido): o link curto,
                # sem query — nunca um tipo inventado com o ID.
                nome_bruto = link_curto(str(item["link"]), NOME_MAX)
            if not nome_bruto:
                # Só então o ID, com tipo e programa (nunca o ID sozinho).
                ident = str(item["link"]).rstrip("/").rsplit("/", 1)[-1]
                ident = ident.split("?")[0].split("#")[0]
                nome_bruto = f"{rotulo_tipo} {ident}" if ident else rotulo_tipo
            # Orçamento dividido: artista longo não come o título.
            nome = encurtar_nome(nome_bruto, NOME_MAX)
            linhas.append(f"{marca} {nome}")
            partes = []
            if item.get("parcial") and item["total"]:
                partes.append(
                    f"{_inteiro(item.get('prontas'))}/{_inteiro(item['total'])} prontas"
                )
            if item["falhas"] or item["puladas"]:
                partes.append(
                    _totais_texto(
                        _inteiro(item["novas"]),
                        _inteiro(item.get("novas_videos")),
                        _inteiro(item["puladas"]),
                        _inteiro(item.get("puladas_videos")),
                        _inteiro(item["falhas"]),
                        retry=self.modo_retry,
                    )
                )
            elif item["total"]:
                partes.append(
                    _contagem_itens(
                        _inteiro(item["total"]) - _inteiro(item.get("videos")),
                        _inteiro(item.get("videos")),
                    )
                )
            if partes:
                linhas.append(RECUO + " · ".join(partes))
            linhas.extend(self._linhas_falhas(item.get("falhas_detalhe") or []))
            if item["motivo"] and not item["ok"] and not item.get("falhas_detalhe"):
                motivo = _motivo_resumo(item["motivo"])
                if motivo:
                    linhas.append(f"{RECUO * 2}motivo: {_curto(motivo, NOME_MAX)}")
            blocos.append("\n".join(linhas))
        if falharam:
            bloco = [etiqueta("Links que falharam")]
            for link in falharam[:FALHAS_POR_ALBUM]:
                bloco.append(f"{MARCA_ATENCAO} {link_curto(link, NOME_MAX)}")
            if len(falharam) > FALHAS_POR_ALBUM:
                bloco.append(f"{RECUO}… e mais {len(falharam) - FALHAS_POR_ALBUM}")
            bloco.append(f"{RECUO}rode `qobuz-dl retry` para baixar o que faltou")
            blocos.append("\n".join(bloco))
        partes_texto = ["\n".join(cabeca), *blocos]
        if self.modo_retry and (parcial or falhas or not todos_ok) and not interrompida:
            partes_texto.append(
                "rode `qobuz-dl retry` de novo depois para tentar o que faltou."
            )
        elif parcial:
            partes_texto.append(
                f"rode `qobuz-dl retry`: baixa só a que faltou; as {prontas} prontas são puladas."
            )
        elif falharam or falhas:
            partes_texto.append("rode `qobuz-dl retry` para baixar o que faltou.")
        if interrompida and self.modo_retry:
            partes_texto.append(
                "O item interrompido continua falho: rode `qobuz-dl retry` para tentar de novo."
            )
        if self.com_json:
            partes_texto.append(
                json.dumps(dados, ensure_ascii=False, separators=(",", ":"))
            )
        return "\n\n".join(partes_texto), dados

    @staticmethod
    def _nome_da_faixa(lanc: _Lancamento, faixa: Mapping[str, Any]) -> str:
        artista = str(faixa.get("artista") or lanc.artista)
        titulo = str(faixa.get("titulo") or "")
        partes = [p for p in (artista, titulo) if p]
        return " — ".join(partes) if partes else lanc.nome

    @staticmethod
    def _detalhe_da_faixa(faixa: Mapping[str, Any], video: bool = False) -> str:
        situacao = str(faixa.get("situacao") or "")
        if situacao == "falha":
            return "1 falha"
        if situacao == "pulada":
            return "1 pulado" if video else "1 pulada"
        if faixa.get("nova", True):
            return "1 novo" if video else "1 nova"
        return "já estava"

    def _itens_classico(
        self, lancs: list[_Lancamento], estat: Mapping[int, Mapping[str, Any]]
    ) -> list[dict[str, Any]]:
        """Itens do JSON clássico: faixa avulsa expande por faixa (mesma
        pasta do álbum pode guardar várias, cada uma com nome próprio)."""
        itens: list[dict[str, Any]] = []
        for lanc in lancs:
            est = estat[id(lanc)]
            if lanc.rotulo in ("Faixa", "Vídeo") and len(lanc.faixas_nome) > 1:
                for faixa_id, faixa in lanc.faixas_nome.items():
                    situacao = str(faixa.get("situacao") or "")
                    nova = bool(faixa.get("nova", situacao == "concluido"))
                    itens.append(
                        {
                            "programa": "qobuz",
                            "tipo": lanc.rotulo.lower(),
                            "nome": self._nome_da_faixa(lanc, faixa),
                            "ok": situacao != "falha",
                            "total": 1,
                            "novas": int(situacao == "concluido" and nova),
                            "puladas": int(
                                situacao == "pulada"
                                or (situacao == "concluido" and not nova)
                            ),
                            "falhas": int(situacao == "falha"),
                            "prontas": int(situacao != "falha"),
                            "parcial": False,
                            "falhas_detalhe": [
                                d
                                for chave, d in lanc.falhas_detalhe.items()
                                if chave == faixa_id
                            ],
                        }
                    )
                continue
            itens.append(
                {
                    "programa": "qobuz",
                    "tipo": lanc.rotulo.lower(),
                    "nome": lanc.nome,
                    "ok": est["bom"],
                    "total": est["total"],
                    "novas": est["novas"],
                    "puladas": est["puladas"],
                    "falhas": est["falhas"],
                    "prontas": est["prontas"],
                    "parcial": est["prontas"] > 0 and est["falhas"] > 0,
                    "falhas_detalhe": self._detalhe_falhas_lanc(lanc),
                }
            )
        return itens

    def _resumo_classico(
        self, ok: bool, interrompida: bool = False
    ) -> tuple[str, dict[str, Any]]:
        """(texto puro, dados) do fim da sessão.

        Primeira linha: status e tempo (é o que a notificação mostra). Depois,
        os totais e um bloco por tipo: álbuns, playlists, faixas avulsas e
        vídeos. Cada item sai nomeado (`Artista — Título`; playlist, o nome
        dela), um a um -- faixa avulsa nunca vira só a contagem agregada,
        em sucesso, parcial, falha ou já existia.
        """
        interrompida = interrompida or bool(self.travamento)
        with self._trava:
            lancs = list(self._lancs.values())
            sessao = dict(self._sessao)
        grupos: dict[str, list[_Lancamento]] = {
            "Álbum": [],
            "Playlist": [],
            "Faixa": [],
            "Vídeo": [],
        }
        for lanc in lancs:
            grupos.setdefault(lanc.rotulo, []).append(lanc)
        estat = {id(lanc): self._estatisticas(lanc) for lanc in lancs}

        faixas = sum(e["total"] for e in estat.values())
        videos = sum(
            estat[id(lanc)]["total"] for lanc in lancs if lanc.rotulo == "Vídeo"
        )
        novas = sum(e["novas"] for e in estat.values())
        novas_videos = sum(
            estat[id(lanc)]["novas"] for lanc in lancs if lanc.rotulo == "Vídeo"
        )
        puladas = sum(e["puladas"] for e in estat.values())
        puladas_videos = sum(
            estat[id(lanc)]["puladas"] for lanc in lancs if lanc.rotulo == "Vídeo"
        )
        falhas = sum(e["falhas"] for e in estat.values())
        falharam = list(self._fila_falharam)
        todos_ok = all(e["bom"] for e in estat.values()) and not falharam

        blocos: list[str] = []
        ordem = [
            ("Álbum", "Álbuns"),
            ("Playlist", "Playlists"),
            ("Faixa", "Faixas avulsas"),
            ("Vídeo", "Vídeos"),
        ]
        ordem += [(rotulo, rotulo) for rotulo in grupos if rotulo not in dict(ordem)]
        for rotulo, plural in ordem:
            itens = grupos.get(rotulo) or []
            if not itens:
                continue
            entradas = sum(
                len(lanc.faixas_nome)
                if rotulo in ("Faixa", "Vídeo") and len(lanc.faixas_nome) > 1
                else 1
                for lanc in itens
            )
            linhas = [etiqueta(plural if entradas > 1 else rotulo)]
            for lanc in itens:
                est = estat[id(lanc)]
                if rotulo in ("Faixa", "Vídeo") and len(lanc.faixas_nome) > 1:
                    # Várias avulsas na pasta do álbum: uma linha nomeada
                    # por faixa, com o resultado dela (nunca uma só).
                    lista = list(lanc.faixas_nome.items())
                    for posicao, (faixa_id, faixa) in enumerate(lista):
                        marca = (
                            MARCA_ATENCAO
                            if faixa.get("situacao") == "falha"
                            else MARCA_OK
                        )
                        nome = self._nome_da_faixa(lanc, faixa)
                        linhas.append(f"{marca} {encurtar_nome(nome, NOME_MAX)}")
                        detalhe = self._detalhe_da_faixa(faixa, rotulo == "Vídeo")
                        if posicao == len(lista) - 1 and lanc.fim is not None:
                            detalhe += f" · {_duracao_texto(lanc.fim - lanc.inicio)}"
                        linhas.append(RECUO + detalhe)
                        linhas.extend(
                            self._linhas_falhas(
                                [
                                    d
                                    for chave, d in lanc.falhas_detalhe.items()
                                    if chave == faixa_id
                                ]
                            )
                        )
                    continue
                marca = MARCA_OK if est["bom"] else MARCA_ATENCAO
                # Orçamento dividido: artista longo não come o título.
                linhas.append(f"{marca} {encurtar_nome(lanc.nome, NOME_MAX)}")
                linhas.append(RECUO + self._detalhe(lanc, est))
                linhas.extend(self._linhas_falhas(self._detalhe_falhas_lanc(lanc)))
            blocos.append("\n".join(linhas))

        duracao = sessao.get("duracao_s")
        if not isinstance(duracao, (int, float)):
            duracao = self._relogio() - self._inicio
        tempo = _duracao_texto(float(duracao))
        prontas = sum(e["prontas"] for e in estat.values())
        parcial = prontas > 0 and falhas > 0
        dados: dict[str, Any] = {
            "ok": bool(ok and lancs and todos_ok and not interrompida),
            "programa": "qobuz",
            "albuns": len(lancs),
            "faixas": faixas,
            "videos": videos,
            "novas": novas,
            "novas_videos": novas_videos,
            "puladas": puladas,
            "puladas_videos": puladas_videos,
            "falhas": falhas,
            "prontas": prontas,
            "parcial": parcial,
            "falhas_detalhe": [
                detalhe for lanc in lancs for detalhe in self._detalhe_falhas_lanc(lanc)
            ],
            "itens": self._itens_classico(lancs, estat),
        }
        if self.fila_ativa:
            dados["fila"] = {"links": self._fila_indice, "falharam": len(falharam)}

        if not lancs:
            cabeca = ["Interrompido antes de terminar."] if interrompida else []
            cabeca.append("Nenhum álbum foi processado.")
        else:
            if interrompida:
                status = "Interrompido"
            elif parcial:
                status = (
                    f"{MARCA_ATENCAO} Parcial · "
                    f"{_prontas_de(prontas, faixas - videos, videos)}"
                )
            elif falhas:
                status = f"Concluído com {_plural(falhas, 'falha', 'falhas')}"
            elif not todos_ok:
                status = "Concluído com pendências"
            else:
                status = f"Concluído · {_contagem_itens(faixas - videos, videos)}"
            cabeca = [
                status if parcial else " · ".join(p for p in (status, tempo) if p),
                _totais_texto(novas, novas_videos, puladas, puladas_videos, falhas),
            ]
        if self.travamento:
            cabeca.append(f"{MARCA_ATENCAO} {self.travamento}")
        if self.fila_ativa:
            texto_fila = _plural(self._fila_indice, "link", "links")
            if falharam:
                verbo = "não baixou" if len(falharam) == 1 else "não baixaram"
                texto_fila += f" · {len(falharam)} {verbo}"
            cabeca.insert(2 if lancs else len(cabeca), f"Fila: {texto_fila}")
        if falharam:
            bloco = [etiqueta("Links que falharam")]
            for link in falharam[:FALHAS_POR_ALBUM]:
                bloco.append(f"{MARCA_ATENCAO} {link_curto(link, NOME_MAX)}")
            if len(falharam) > FALHAS_POR_ALBUM:
                bloco.append(f"{RECUO}… e mais {len(falharam) - FALHAS_POR_ALBUM}")
            bloco.append(f"{RECUO}rode `qobuz-dl retry` para baixar o que faltou")
            blocos.append("\n".join(bloco))
        partes_texto = ["\n".join(cabeca), *blocos]
        if falharam:
            partes_texto.append("rode `qobuz-dl retry` para baixar o que faltou.")
        if self.com_json:
            partes_texto.append(json.dumps(dados, separators=(",", ":")))
        return "\n\n".join(partes_texto), dados


# O `ui` guarda só uma função simples (o estado é copiado em testes com
# `dataclasses.asdict`, que não pode copiar um objeto com thread e trava).
_ATIVO: Atalho | None = None


def ativo() -> Atalho | None:
    """O modo atalho em andamento (ou None). Usado pela cola com a fila."""
    return _ATIVO


def _espelhar(texto: Any) -> None:
    ativo = _ATIVO
    if ativo is not None:
        ativo.espelhar(texto)


# ----------------------------------------------------------------------------
# Cola com o programa (cli.py)
# ----------------------------------------------------------------------------
def preparar(
    arguments: Any,
    versao: str = "",
    ambiente: Mapping[str, str] | None = None,
    automacao_ativa: bool = False,
    concorrencia: int = 0,
) -> Atalho | None:
    """Liga o modo atalho. Devolve None (e não custa nada) quando desligado.

    ``automacao_ativa``: os hooks já abriram a sessão de eventos; senão este
    módulo abre (e fecha) a sessão sozinho.
    """
    amb = os.environ if ambiente is None else ambiente
    so_resultado = bool(amb.get("ULTRA_DL_FILA_RESULTADO", "").strip()) and (
        getattr(arguments, "command", None) in COMANDOS_DE_DOWNLOAD
        or (
            getattr(arguments, "command", None) == "fila"
            and getattr(arguments, "action", None) in ("baixar", "retry")
        )
    )
    if not aplicavel(arguments, ambiente) and not so_resultado:
        return None
    fontes = getattr(arguments, "SOURCE", None)
    atalho = Atalho(
        inicio_processo=_partida.T0,
        esperados=esperados_de_fontes(fontes),
        faixas_esperadas=faixas_esperadas_de_fontes(fontes),
        com_json=bool(getattr(arguments, "atalho_json", False)) or so_resultado,
        emitir_resumo=not so_resultado or aplicavel(arguments, ambiente),
        concorrencia=concorrencia or int(getattr(arguments, "max_workers", 0) or 0),
        modo_retry=bool(
            modo_sessao_externa(ambiente)
            or getattr(arguments, "command", None) == "retry"
            or (
                getattr(arguments, "command", None) == "fila"
                and getattr(arguments, "action", None) == "retry"
            )
        ),
        # Delegado de terminal (só arquivo de resultado, sem --atalho)
        # mantém a saída ao vivo; Atalho de verdade devolve só o resumo.
        silenciar_saida=aplicavel(arguments, ambiente),
        # Dry-run/simulação: resumo preservado, sem banner, telas,
        # andamento nem --done (a partida nem ligou).
        banner=aplicavel(arguments, ambiente)
        and not getattr(arguments, "dry_run", False)
        and not getattr(arguments, "simular", False),
    )
    if not automacao_ativa:
        events.reiniciar()
    progresso_bytes.reiniciar()
    events.assinar(atalho.ao_evento)
    atalho.emite_sessao = not automacao_ativa
    if atalho.emite_sessao:
        events.sessao_iniciada(getattr(arguments, "command", None), versao)
    atalho.iniciar()
    if not so_resultado or aplicavel(arguments, ambiente):
        _ligar_vigia(atalho, ambiente)
    return atalho


def _ligar_vigia(atalho: Atalho, ambiente: Mapping[str, str] | None = None) -> None:
    """Liga o vigia: download sem sinal de vida é cancelado e, se preciso, morto.

    Sem isto, um download travado deixava o Long Command rodando para sempre
    em segundo plano (e a fila marcada como "em andamento").
    """
    limite = vigia.limite_do_ambiente(ambiente)
    if limite <= 0:
        return
    try:
        laco = asyncio.get_running_loop()
        tarefa = asyncio.current_task()
    except RuntimeError:
        return  # sem laço asyncio não há tarefa para cancelar

    def ao_travar(parado: float) -> None:
        atalho.travamento = (
            f"Travou: sem sinal de vida há {_duracao_texto(parado)}; cancelado"
        )
        baixador = sys.modules.get("qobuz_dl.downloader")
        aborto = getattr(baixador, "abort_event", None)
        if aborto is not None:
            aborto.set()  # pede às threads de download que parem
        if tarefa is not None:
            laco.call_soon_threadsafe(tarefa.cancel)

    def ao_forcar(parado: float) -> None:
        vigia.forcar_saida(
            1,
            f"{MARCA_ATENCAO} Travou: sem sinal de vida há {_duracao_texto(parado)}. "
            "Encerrado à força; o que estava baixando volta à fila.",
        )

    vigia.instalar_fechamento_principal()
    vigia.pulso()  # o relógio do vigia começa agora
    atalho.vigia = vigia.Vigia(ao_travar, ao_forcar, limite=limite)
    atalho.vigia.iniciar()


async def encerrar(atalho: Atalho | None, ok: bool, interrompida: bool = False) -> None:
    """Fecha o modo atalho: evento final (se for nosso), resumo e `--done`."""
    if atalho is None:
        return
    try:
        if atalho.emite_sessao:
            events.sessao_concluida(ok, interrompida)
        atalho.finalizar(ok, interrompida)
    except Exception as exc:
        logger.warning("Falha ao encerrar o modo atalho: %s", exc, exc_info=True)
    finally:
        events.desassinar(atalho.ao_evento)
        if atalho.emite_sessao:
            events.fechar()
        if atalho.vigia is not None:
            atalho.vigia.parar()
            # Rede de segurança: acabou a sessão; se o Python não sair sozinho
            # (thread presa), sai à força em vez de ficar rodando no a-Shell.
            vigia.armar_saida(0 if ok and not interrompida else 1)


# ----------------------------------------------------------------------------
# Teste sem baixar nada:  python3 -m qobuz_dl.atalho
# ----------------------------------------------------------------------------
# (tipo, título, artista, faixas, número da faixa que falha ou None)
_ROTEIRO = (
    ("Album", "Primeiro álbum", "Artista A", 5, None),
    ("playlist", "Minha playlist", "", 6, 4),
    ("faixa", "Faixa solta 1", "Artista C", 1, None),
    ("faixa", "Faixa solta 2", "Artista D", 1, None),
)


async def simular(
    pausa: float = 1.0,
    executar: Callable[[str], int] | None = None,
    emitir_resumo: bool = True,
    com_json: bool = False,
) -> Atalho:
    """Percorre álbum, playlist e 2 faixas de mentira pelos MESMOS eventos de
    um download real (a playlist é anunciada antes, como faz o `core.py`)."""
    events.reiniciar()
    progresso_bytes.reiniciar()
    atalho = Atalho(
        executar=executar,
        intervalo=min(0.5, max(pausa / 2, 0.01)),
        com_json=com_json,
        silenciar_saida=True,
    )
    events.assinar(atalho.ao_evento)
    atalho.iniciar()
    ok = True
    try:
        for n, (tipo, titulo, artista, faixas, falha) in enumerate(_ROTEIRO, start=1):
            pasta = f"/teste/[IN PROGRESS] {titulo}"
            if tipo != "faixa":  # faixa avulsa só ganha evento depois de pronta
                events.lancamento_iniciado(
                    pasta, tipo, titulo, artista, f"teste{n}", faixas
                )
                await asyncio.sleep(pausa)
            for numero in range(1, faixas + 1):
                events.fase(
                    pasta,
                    numero,
                    f"teste{n}-{numero}",
                    f"{titulo} {numero}",
                    fase="baixando",
                )
                atalho.espelhar(f"  ├─ Baixando: {titulo} {numero}")
                chave_bytes = f"{pasta}/{numero}"
                for passo in range(1, 5):  # bytes chegando: o anel anda na faixa
                    progresso_bytes.registrar(chave_bytes, passo * 25, 100)
                    await asyncio.sleep(pausa / 4)
                progresso_bytes.concluir(chave_bytes)
                events.fase(
                    pasta,
                    numero,
                    f"teste{n}-{numero}",
                    f"{titulo} {numero}",
                    fase="tags",
                )
                atalho.espelhar(f"  ├─ Gravando tags e capa: {numero}")
                await asyncio.sleep(pausa)
                if tipo == "faixa":
                    events.lancamento_iniciado(
                        pasta, tipo, titulo, artista, f"teste{n}", faixas
                    )
                situacao = "falha" if numero == falha else "concluido"
                ok = ok and situacao != "falha"
                events.faixa(
                    pasta,
                    numero,
                    f"teste{n}-{numero}",
                    f"{titulo} {numero}",
                    artista,
                    situacao,
                    "Falha simulada" if situacao == "falha" else "",
                )
                await asyncio.sleep(pausa)
            events.lancamento_concluido(
                f"/teste/{titulo}",
                falha is None,
                {
                    "tipo": tipo,
                    "identificacao": {"titulo": titulo, "artista": artista},
                    "progresso": {
                        "resumo": {
                            "total": faixas,
                            "concluidas": faixas - (1 if falha else 0),
                            "puladas": 0,
                            "falhas": 1 if falha else 0,
                            "pendentes": 0,
                        }
                    },
                },
            )
            await asyncio.sleep(pausa)
        events.sessao_concluida(ok)
    finally:
        events.desassinar(atalho.ao_evento)
        if emitir_resumo:
            atalho.finalizar(ok)
        else:
            atalho.parar()
    return atalho


def main(argv: list[str] | None = None) -> int:
    # Superfície do Atalho: ajuda em texto puro pt-BR, sem caixa/cor.
    from qobuz_dl.auxiliares.fila import _ParserTextoPuro

    parser = _ParserTextoPuro(
        prog="python3 -m qobuz_dl.atalho",
        description="Simula um download p/ conferir o banner do Atalho, sem baixar nada.",
    )
    parser.add_argument(
        "--pausa",
        type=float,
        default=1.0,
        metavar="SEG",
        help="segundos entre as etapas simuladas (padrão: 1)",
    )
    argumentos = parser.parse_args(argv)
    if not _partida.eh_ios():
        print(
            "Fora do iOS não há banner (`progress`): só o texto final aparece.",
            file=sys.stderr,
        )
    asyncio.run(simular(pausa=max(0.0, argumentos.pausa)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
