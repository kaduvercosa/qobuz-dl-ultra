# ==============================================================================
# MÓDULO: fila.py (QOBUZ-DL-ULTRA)
# DESCRIÇÃO: Fila de links para o modo Atalho do iOS.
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
#
#   `@fila` pode vir junto de links normais: `dl --atalho LINK1 @fila`.
#
#   O mesmo conjunto de ações existe como subcomando do programa:
#   `qobuz-dl fila adicionar|listar|nome|repetir|limpar|baixar` (`executar` daqui
#   cuida das cinco primeiras, sem login; o `baixar` roda pelo `dl @fila`).
#   Com `--perfil NOME` (ou QOBUZ_DL_PROFILE) a fila é a do perfil.
#
# Como a fila é guardada (sem trava, sem banco)
#   Uma pasta `fila/` ao lado do config.ini, um arquivo por link:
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
import json
import logging
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Iterable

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
}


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
            time.sleep(min(0.01 * (tentativa + 1), 0.1))


class FilaOcupada(RuntimeError):
    """Já existe um consumidor da fila rodando (marca `ativo` recente)."""


def chave_do_link(link: str) -> tuple[str, str] | None:
    """(tipo, id) do link do Qobuz, ou None se não for um link aceito."""
    achado = _LINK.match(str(link).strip())
    if achado is None:
        return None
    return achado.group(1).lower(), achado.group(2)


def link_curto(link: str, limite: int = 40) -> str:
    """`play.qobuz.com/album/123` (sem esquema, cortado)."""
    texto = re.sub(r"^https?://", "", str(link).strip())
    return texto if len(texto) <= limite else texto[: limite - 1] + "…"


def rotulo_do_link(link: str) -> str:
    """`Álbum 123`: o que dá para dizer sem consultar a rede."""
    chave = chave_do_link(link)
    if chave is None:
        return link_curto(link)
    return f"{_TIPOS[chave[0]]} {chave[1]}"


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


def etiqueta_do_tipo(tipo: str) -> str:
    """`[ ÁLBUM ]`, `[ PLAYLIST ]`... (o tipo entre colchetes, como no resumo)."""
    return f"[ {_TIPOS.get(tipo, tipo).upper()} ]"


def rotulo_com_nome(link: str, nome: str = "") -> str:
    """`[ ÁLBUM ] Artista — Título`; sem nome, `[ ÁLBUM ] <id>`."""
    chave = chave_do_link(link)
    if chave is None:
        return link_curto(link)
    return f"{etiqueta_do_tipo(chave[0])} {nome or chave[1]}"


def _rede_ligada() -> bool:
    return os.environ.get("QOBUZ_DL_FILA_REDE", "1").strip().lower() not in {
        "0",
        "false",
        "nao",
        "não",
    }


def _ler_config() -> tuple[str, str]:
    """(app_id, token); ``QOBUZ_DL_APP_ID`` manda no app_id.

    O programa chama a API sempre com o token da conta; sem ele o Qobuz pode
    recusar a consulta do nome, então ele segue junto quando existe. O token
    mora no keyring ou em `credentials.json` (auth.py): daqui, sem importar
    o programa inteiro, lê-se o arquivo e, por compatibilidade, um segredo
    antigo ainda no config.ini. O `proxy` do config.ini também vale aqui
    (vira HTTPS_PROXY p/ o urllib), com a precedência de sempre:
    QOBUZ_DL_PROXY > config.ini > HTTPS_PROXY herdado.
    """
    achado_id, token = "", ""
    try:
        from qobuz_dl.utils import get_config_paths

        caminhos = get_config_paths()
        config = configparser.ConfigParser(interpolation=None)
        config.read(caminhos["config_file"], encoding="utf-8")
        secao = "qobuz" if config.has_section("qobuz") else "DEFAULT"
        achado_id = config.get(secao, "app_id", fallback="").strip()
        proxy_ini = config.get(secao, "proxy", fallback="").strip()
        if proxy_ini and not os.environ.get("QOBUZ_DL_PROXY"):
            from qobuz_dl import rede

            rede.configurar(proxy_config=proxy_ini)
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
    return manual or achado_id or APP_ID_PADRAO, token


def app_id() -> str:
    """O app_id do config.ini (ou `QOBUZ_DL_APP_ID`); cai no padrão do programa."""
    return _ler_config()[0]


# Por que o último nome não veio (para o `adicionar`/`listar` dizerem na tela).
_ultimo_erro: list[str] = []


def ultimo_erro() -> str:
    return _ultimo_erro[-1] if _ultimo_erro else ""


def _registrar_erro(texto: str) -> None:
    _ultimo_erro.append(texto[:140])


def _nome_da_resposta(tipo: str, dados: Any) -> str:
    """`Artista — Título` (álbum/faixa) ou só o nome (playlist/artista/gravadora)."""
    if not isinstance(dados, dict):
        return ""

    def _nome(valor: Any) -> str:
        return str(valor.get("name") or "").strip() if isinstance(valor, dict) else ""

    if tipo in ("album", "track"):
        titulo = str(dados.get("title") or "").strip()
        versao = str(dados.get("version") or "").strip()
        if titulo and versao:
            titulo = f"{titulo} ({versao})"
        if tipo == "album":
            artista = _nome(dados.get("artist"))
        else:
            artista = _nome(dados.get("performer")) or _nome(
                (dados.get("album") or {}).get("artist")
                if isinstance(dados.get("album"), dict)
                else None
            )
        return f"{artista} — {titulo}" if artista and titulo else titulo or artista
    return str(dados.get("name") or "").strip()


def buscar_nome(
    link: str, timeout: float = BUSCA_TIMEOUT_S, abrir: Any = None
) -> str | None:
    """Pergunta o nome à API do Qobuz. None se não deu (rede, id, resposta).

    Tenta com o token da conta (como o programa faz) e, se o Qobuz o recusar,
    uma vez sem ele. O motivo da falha fica em `ultimo_erro()`.
    """
    chave = chave_do_link(link)
    if chave is None or not _rede_ligada() or timeout <= 0:
        return None
    tipo, ident = chave
    chave_api, token = _ler_config()
    consulta = urllib.parse.urlencode({_PARAMETRO_ID[tipo]: ident, "app_id": chave_api})
    url = f"{API_BASE}/{tipo}/get?{consulta}"
    variantes = [token, ""] if token else [""]
    for usar_token in variantes:
        cabecalhos = {"X-App-Id": chave_api, "User-Agent": "Mozilla/5.0"}
        if usar_token:
            cabecalhos["X-User-Auth-Token"] = usar_token
        pedido = urllib.request.Request(url, headers=cabecalhos)
        try:
            with (abrir or urllib.request.urlopen)(pedido, timeout=timeout) as resposta:
                dados = json.loads(resposta.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            mensagem = ""
            try:
                mensagem = str(
                    json.loads(exc.read().decode("utf-8")).get("message", "")
                )
            except Exception:
                pass  # corpo do erro ilegível: fica só o código HTTP
            _registrar_erro(f"HTTP {exc.code}" + (f": {mensagem}" if mensagem else ""))
            continue  # com token recusado, tenta sem ele
        except Exception as exc:  # sem rede, tempo esgotado, JSON ruim
            _registrar_erro(f"{type(exc).__name__}: {exc}")
            return None
        nome = _nome_da_resposta(tipo, dados)
        if nome:
            return nome
        _registrar_erro("resposta sem nome")
        return None
    return None


def nome_do_slug(link: str) -> str:
    """Plano B sem rede: o trecho do link (`esu-baixo-eru` → `Esu Baixo Eru`)."""
    achado = _SLUG.search(str(link))
    if achado is None:
        return ""
    return " ".join(p.capitalize() for p in achado.group(1).split("-") if p)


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


def diretorio_padrao() -> str:
    """`<config>/qobuz-dl/fila`. QOBUZ_DL_FILA_DIR muda o lugar (testes)."""
    manual = os.environ.get("QOBUZ_DL_FILA_DIR", "").strip()
    if manual:
        return manual
    try:
        from qobuz_dl.utils import get_config_paths

        base = str(get_config_paths()["config_path"])
    except Exception:  # sem as dependências do programa: cai num lugar seguro
        base = os.path.join(os.path.expanduser("~"), "Documents", "qobuz-dl")
    return os.path.join(base, "fila")


@dataclass
class Item:
    nome: str  # nome do arquivo
    caminho: str
    link: str
    estado: str  # "pendente" | "andamento" | "falhou"
    motivo: str = ""


@dataclass
class Adicao:
    link: str
    resultado: str  # "novo" | "repetido" | "andamento" | "invalido"
    posicao: int = 0
    rodando: bool = False


@dataclass
class Resultado:
    """O que a fila fez numa execução do consumidor."""

    links: int = 0
    falharam: list[str] = field(default_factory=list)


class Fila:
    def __init__(
        self,
        diretorio: str | None = None,
        relogio: Callable[[], float] = time.time,
    ) -> None:
        self.dir = diretorio or diretorio_padrao()
        self._relogio = relogio
        # Snapshot dos pendentes p/ reivindicar sem reler a pasta inteira
        # a cada link (quadrático ao esvaziar uma fila grande). Item novo
        # de outro Atalho tem nome maior que todos os do snapshot, então
        # ele aparece na recarga quando o snapshot esvazia, na ordem certa;
        # item reivindicado/limpo por outro processo falha no rename e é
        # pulado. None = sem snapshot.
        self._snapshot_pendentes: list[Item] | None = None

    # -- arquivos ----------------------------------------------------------
    def _garantir(self) -> None:
        os.makedirs(self.dir, exist_ok=True)

    def _ler(self, nome: str, estado: str) -> Item | None:
        caminho = os.path.join(self.dir, nome)
        try:
            with open(caminho, encoding="utf-8") as arquivo:
                linhas = arquivo.read().splitlines()
        except OSError:
            return None  # sumiu entre o `listdir` e a leitura
        if not linhas or not linhas[0].strip():
            return None
        motivo = linhas[1].strip() if len(linhas) > 1 else ""
        return Item(nome, caminho, linhas[0].strip(), estado, motivo)

    def _listar(self, sufixo: str, estado: str) -> list[Item]:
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
    def gravar_andamento(self, titulo: str, nome: str = "") -> None:
        try:
            self._garantir()
            temporario = os.path.join(self.dir, f".tmp-andamento-{uuid.uuid4().hex}")
            with open(temporario, "w", encoding="utf-8") as arquivo:
                json.dump(
                    {"titulo": titulo, "nome": nome, "ts": time.time()},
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
        return (
            {str(k): str(v) for k, v in dados.items()}
            if isinstance(dados, dict)
            else {}
        )

    def guardar_nome(self, chave: str, nome: str) -> None:
        self.guardar_nomes({chave: nome})

    def guardar_nomes(self, novos: dict[str, str]) -> None:
        """Guarda vários nomes no cache com UMA leitura e UMA gravação."""
        if not novos:
            return
        try:
            self._garantir()
            # Ler-alterar-gravar sob trava entre processos (ponte de
            # utilidades: filelock do núcleo/pacote ou reserva local):
            # dois Atalhos guardando nome ao mesmo tempo não perdem o
            # nome um do outro. Import aqui dentro para a fila seguir
            # leve na partida do `adicionar`.
            from qobuz_dl.auxiliares.utilidades import trava_de_arquivo

            with trava_de_arquivo(os.path.join(self.dir, ARQUIVO_NOMES), timeout=5.0):
                dados = self.nomes()
                dados.update(novos)
                temporario = os.path.join(self.dir, f".tmp-nomes-{uuid.uuid4().hex}")
                with open(temporario, "w", encoding="utf-8") as arquivo:
                    json.dump(dados, arquivo, ensure_ascii=False)
                _com_retry_windows(
                    lambda: os.replace(
                        temporario, os.path.join(self.dir, ARQUIVO_NOMES)
                    )
                )
        except (OSError, TimeoutError):
            pass  # o nome é só enfeite: sem cache, a próxima consulta refaz

    def nome_do_link(
        self,
        link: str,
        *,
        rede: bool = True,
        timeout: float = BUSCA_TIMEOUT_S,
        buscar: Callable[[str, float], str | None] | None = None,
    ) -> str:
        """Nome legível do link: cache → API → trecho do link → ``""``."""
        chave = chave_do_link(link)
        if chave is None:
            return ""
        indice = f"{chave[0]}:{chave[1]}"
        guardado = self.nomes().get(indice, "")
        if guardado:
            return guardado
        if rede:
            achado = (buscar or buscar_nome)(link, timeout)
            if achado:
                self.guardar_nome(indice, achado)
                return achado
        return nome_do_slug(link)

    def nomes_dos_links(
        self,
        links: list[str],
        *,
        rede: bool = True,
        orcamento_s: float | None = None,
        buscar: Callable[[str, float], str | None] | None = None,
    ) -> list[str]:
        """Nomes legíveis de vários links, alinhados com ``links``.

        O cache é lido uma vez e gravado uma vez no fim (antes,
        ``nome_do_link`` por item relia e reescrevia o ``nomes.json``
        inteiro a cada nome novo). ``orcamento_s`` limita o tempo total
        de rede; estourado, o resto cai no trecho do link, como antes.
        """
        cache = self.nomes()
        resultado: list[str] = [""] * len(links)
        faltando: dict[str, tuple[str, list[int]]] = {}
        for posicao, link in enumerate(links):
            chave = chave_do_link(link)
            if chave is None:
                continue
            indice = f"{chave[0]}:{chave[1]}"
            if cache.get(indice):
                resultado[posicao] = cache[indice]
            elif indice in faltando:
                faltando[indice][1].append(posicao)
            else:
                faltando[indice] = (link, [posicao])
        novos: dict[str, str] = {}
        fim = None if orcamento_s is None else time.monotonic() + orcamento_s
        for indice, (link, posicoes) in faltando.items():
            nome = ""
            if rede:
                restante = BUSCA_TIMEOUT_S
                if fim is not None:
                    restante = min(restante, fim - time.monotonic())
                if restante > 0:
                    nome = (buscar or buscar_nome)(link, restante) or ""
                    if nome:
                        novos[indice] = nome
            if not nome:
                nome = nome_do_slug(link)
            for posicao in posicoes:
                resultado[posicao] = nome
        if novos:
            self.guardar_nomes(novos)
        return resultado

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
    def adicionar(self, link: str) -> Adicao:
        link = str(link).strip()
        chave = chave_do_link(link)
        if chave is None:
            return Adicao(link, "invalido")
        rodando = self.esta_ativo()
        pendentes = self.pendentes()
        for posicao, item in enumerate(pendentes, start=1):
            if chave_do_link(item.link) == chave:
                return Adicao(link, "repetido", posicao, rodando)
        for item in self.em_andamento():
            if chave_do_link(item.link) == chave:
                return Adicao(link, "andamento", 0, rodando)
        self._garantir()
        base = self._base_nova()
        temporario = os.path.join(self.dir, f".tmp-{base}")
        with open(temporario, "w", encoding="utf-8") as arquivo:
            arquivo.write(link + "\n")
        destino = os.path.join(self.dir, base + SUFIXO_PENDENTE)
        _com_retry_windows(lambda: os.replace(temporario, destino))
        if self._snapshot_pendentes is not None:
            self._snapshot_pendentes.append(
                Item(base + SUFIXO_PENDENTE, destino, link, "pendente")
            )
        return Adicao(link, "novo", len(pendentes) + 1, rodando)

    def adicionar_varios(self, links: list[str]) -> list[Adicao]:
        """Adiciona vários links com UMA listagem da fila.

        Antes, ``adicionar`` por link relia pendentes/andamento e relistava
        a pasta a cada item (quadrático num lote grande). Posições,
        repetidos (inclusive dentro do próprio lote) e ordem de chegada
        são os mesmos de adicionar um a um.
        """
        rodando = self.esta_ativo()
        pendentes = self.pendentes()
        posicao_de: dict[tuple[str, str], int] = {}
        for posicao, item in enumerate(pendentes, start=1):
            chave_item = chave_do_link(item.link)
            if chave_item is not None:
                posicao_de.setdefault(chave_item, posicao)
        em_andamento = {
            chave
            for item in self.em_andamento()
            if (chave := chave_do_link(item.link)) is not None
        }
        total = len(pendentes)
        garantido = False
        instante = max(time.time_ns(), self._maior_instante() + 1)
        resultado: list[Adicao] = []
        for bruto in links:
            link = str(bruto).strip()
            chave = chave_do_link(link)
            if chave is None:
                resultado.append(Adicao(link, "invalido"))
                continue
            if chave in posicao_de:
                resultado.append(Adicao(link, "repetido", posicao_de[chave], rodando))
                continue
            if chave in em_andamento:
                resultado.append(Adicao(link, "andamento", 0, rodando))
                continue
            if not garantido:
                self._garantir()
                garantido = True
            base = self._base_com_instante(instante)
            instante += 1
            temporario = os.path.join(self.dir, f".tmp-{base}")
            with open(temporario, "w", encoding="utf-8") as arquivo:
                arquivo.write(link + "\n")
            destino = os.path.join(self.dir, base + SUFIXO_PENDENTE)
            _com_retry_windows(functools.partial(os.replace, temporario, destino))
            total += 1
            posicao_de[chave] = total
            if self._snapshot_pendentes is not None:
                self._snapshot_pendentes.append(
                    Item(base + SUFIXO_PENDENTE, destino, link, "pendente")
                )
            resultado.append(Adicao(link, "novo", total, rodando))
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
            return item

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
        try:
            self._mover(item, SUFIXO_PENDENTE, "pendente")
        except OSError:
            pass  # o arquivo já foi movido ou apagado por outro comando: a fila já está certa

    def falhar(self, item: Item, motivo: str = "") -> None:
        try:
            if motivo:
                with open(item.caminho, "a", encoding="utf-8") as arquivo:
                    arquivo.write(" ".join(motivo.split())[:200] + "\n")
            self._mover(item, SUFIXO_FALHOU, "falhou")
        except OSError:
            pass  # o arquivo sumiu: o link já não está na fila, não há o que marcar

    def registrar_falho(self, link: str, motivo: str = "") -> None:
        """Link dado na linha de comando que falhou: `repetir` também o traz."""
        try:
            self._garantir()
            base = self._base_nova()
            temporario = os.path.join(self.dir, f".tmp-{base}")
            with open(temporario, "w", encoding="utf-8") as arquivo:
                arquivo.write(str(link).strip() + "\n")
                if motivo:
                    arquivo.write(" ".join(motivo.split())[:200] + "\n")
            _com_retry_windows(
                lambda: os.replace(
                    temporario, os.path.join(self.dir, base + SUFIXO_FALHOU)
                )
            )
        except OSError as exc:
            logger.debug("fila: não consegui guardar o link que falhou (%s)", exc)

    def recuperar_andamento(self) -> int:
        """Links que ficaram `.andamento` de um comando morto voltam à fila."""
        total = 0
        for item in self.em_andamento():
            self.devolver(item)
            total += 1
        return total

    def repetir(self) -> int:
        """`.falhou` volta a `.link` (mantém a posição original)."""
        self._snapshot_pendentes = None
        total = 0
        for item in self.falhos():
            try:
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

    # -- marca "está rodando" ----------------------------------------------
    @property
    def _caminho_ativo(self) -> str:
        return os.path.join(self.dir, ARQUIVO_ATIVO)

    def marcar_ativo(self) -> None:
        try:
            self._garantir()
            temporario = os.path.join(self.dir, f".tmp-ativo-{uuid.uuid4().hex}")
            with open(temporario, "w", encoding="utf-8") as arquivo:
                arquivo.write(f"{self._relogio():.0f}\n")
            _com_retry_windows(lambda: os.replace(temporario, self._caminho_ativo))
        except OSError as exc:
            logger.debug("fila: não consegui renovar a marca (%s)", exc)

    def limpar_ativo(self) -> None:
        try:
            _com_retry_windows(lambda: os.remove(self._caminho_ativo))
        except OSError:
            pass  # a marca já não existe: nada a limpar

    def esta_ativo(self) -> bool:
        try:
            idade = self._relogio() - os.path.getmtime(self._caminho_ativo)
        except OSError:
            return False
        return idade <= ATIVO_VALIDADE_S


# ----------------------------------------------------------------------------
# Consumidor: roda dentro do `dl`
# ----------------------------------------------------------------------------
async def consumir(
    baixar: Callable[[list[str]], Awaitable[Any]],
    iniciais: Iterable[str] = (),
    fila: Fila | None = None,
    ao_link: Callable[[int, int, int], None] | None = None,
    problemas: Callable[[], int] | None = None,
    ao_falhar: Callable[[str], None] | None = None,
    batimento: float = BATIMENTO_S,
) -> Resultado:
    """Baixa os links dados e depois esvazia a fila, um link por vez.

    * `baixar([link])` faz o download de um link (`download_list_of_urls`).
    * `ao_link(indice, total, esperando)` avisa o banner antes de cada link.
    * `problemas()` devolve um contador que SÓ SOBE quando algo deu errado
      (faixa que falhou, álbum incompleto); se subir durante um link, o link
      conta como "não baixou".
    * Um link que levanta erro vai para `.falhou` e a fila segue.
    * Interrompido no meio (Ctrl+C, cancelamento), o link volta à fila.

    Levanta `FilaOcupada` se outro consumidor já está rodando.
    """
    f = fila or Fila()
    if f.esta_ativo():
        raise FilaOcupada(
            "Outro download da fila já está rodando "
            f"(se ele foi encerrado, aguarde {ATIVO_VALIDADE_S:.0f} s)."
        )
    voltaram = f.recuperar_andamento()
    if voltaram:
        logger.debug("fila: %d link(s) de uma execução anterior voltaram", voltaram)
    f.marcar_ativo()

    async def _bater() -> None:
        while True:
            await asyncio.sleep(batimento)
            f.marcar_ativo()

    coracao = asyncio.get_running_loop().create_task(_bater())
    resultado = Resultado()
    restantes = [str(link) for link in iniciais]
    try:
        while True:
            item: Item | None = None
            if restantes:
                link = restantes.pop(0)
            else:
                item = f.reivindicar()
                if item is None:
                    break
                link = item.link
            resultado.links += 1
            esperando = len(restantes) + f.contar_pendentes()
            if ao_link is not None:
                ao_link(resultado.links, resultado.links + esperando, esperando)
            antes = problemas() if problemas is not None else 0
            motivo = ""
            try:
                await baixar([link])
            except (asyncio.CancelledError, KeyboardInterrupt, SystemExit):
                if item is not None:
                    f.devolver(item)  # não foi baixado: continua na fila
                raise
            except Exception as exc:
                motivo = f"{type(exc).__name__}: {exc}"
                logger.warning("Falha ao baixar %s: %s", link_curto(link), exc)
            if not motivo and problemas is not None and problemas() > antes:
                motivo = "faixas com falha ou álbum incompleto"
            if motivo:
                resultado.falharam.append(link)
                if ao_falhar is not None:
                    ao_falhar(link)
                if item is not None:
                    f.falhar(item, motivo)
                else:
                    f.registrar_falho(link, motivo)
            elif item is not None:
                f.concluir(item)
    finally:
        coracao.cancel()
        f.limpar_ativo()
    return resultado


# ----------------------------------------------------------------------------
# Linha de comando:  python3 -m qobuz_dl.fila adicionar|listar|repetir|limpar
# ----------------------------------------------------------------------------
def _texto_adicao(adicao: Adicao, nome: str = "") -> str:
    rotulo = rotulo_com_nome(adicao.link, nome)
    if adicao.resultado == "invalido":
        return (
            "Link não reconhecido: só álbum, faixa, playlist, artista ou "
            f"gravadora do Qobuz.\n{link_curto(adicao.link)}"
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


def _comando_adicionar(fila: Fila, links: list[str]) -> int:
    _ultimo_erro.clear()
    adicoes = fila.adicionar_varios(links)
    nomes = fila.nomes_dos_links(
        [a.link if a.resultado != "invalido" else "" for a in adicoes]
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
        linhas.append(f"Agora: {ao_vivo['nome'] or ao_vivo['titulo']}")
        if ao_vivo["nome"] and ao_vivo["titulo"]:
            linhas.append(f"       {ao_vivo['titulo']}")
    todos = andamento + pendentes + falhos
    nomes = fila.nomes_dos_links(
        [item.link for item in todos], orcamento_s=LISTAR_ORCAMENTO_S
    )
    nome_de = {id(item): nome for item, nome in zip(todos, nomes)}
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
            extra = f" ({item.motivo})" if item.motivo else ""
            linhas.append(
                f"{n}. {rotulo_com_nome(item.link, nome_de[id(item)])}{extra}"
            )
    print("\n".join(linhas) + _aviso_sem_nome())
    return 0


def _comando_nome(fila: Fila, links: list[str]) -> int:
    """Mostra `[ ÁLBUM ] Artista — Título` de cada link (para o Atalho avisar antes)."""
    _ultimo_erro.clear()
    nomes = fila.nomes_dos_links(links)
    linhas = []
    for link, nome in zip(links, nomes):
        if chave_do_link(link) is None:
            linhas.append(f"Link não reconhecido: {link_curto(link)}")
        else:
            linhas.append(rotulo_com_nome(link, nome))
    print("\n".join(linhas) + _aviso_sem_nome())
    return 0


ACOES = ("adicionar", "listar", "nome", "repetir", "limpar")
LIMPAR_OPCOES = ("tudo", "falhos", "pendentes")


def _comando_repetir(fila: Fila) -> int:
    total = fila.repetir()
    print(f"{total} link(s) voltaram para a fila.")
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
    acao: str, argumentos: Iterable[str] = (), fila: Fila | None = None
) -> int:
    """Roda uma ação da fila e devolve o código de saída.

    É o que `qobuz-dl fila AÇÃO ...` usa (sem login nem rede, exceto a consulta
    do nome do link). `python3 -m qobuz_dl.fila` faz o mesmo pelo argparse
    daqui. Uso errado devolve 2 e escreve no stderr.
    """
    itens = [str(a) for a in argumentos]
    f = fila or Fila()
    if acao in ("adicionar", "nome"):
        if not itens:
            return _uso(f"Uso: qobuz-dl fila {acao} LINK [LINK ...]")
        return (_comando_adicionar if acao == "adicionar" else _comando_nome)(f, itens)
    if acao == "limpar":
        o_que = itens[0] if itens else "tudo"
        if len(itens) > 1 or o_que not in LIMPAR_OPCOES:
            return _uso(f"Uso: qobuz-dl fila limpar [{' | '.join(LIMPAR_OPCOES)}]")
        return _comando_limpar(f, o_que)
    if acao in ("listar", "repetir"):
        if itens:
            return _uso(f"Uso: qobuz-dl fila {acao} (sem argumentos)")
        return _comando_listar(f) if acao == "listar" else _comando_repetir(f)
    return _uso(f"Ação desconhecida: {acao}. Use: {', '.join(ACOES)}.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m qobuz_dl.fila",
        description=(
            "Fila de links do modo Atalho do iOS. Para baixar a fila: "
            "qobuz-dl dl --atalho @fila (no Atalho) ou qobuz-dl fila baixar "
            "(direto no a-Shell)"
        ),
    )
    parser.add_argument(
        "--dir", metavar="PASTA", default=None, help="pasta da fila (avançado)"
    )
    sub = parser.add_subparsers(dest="acao", required=True)
    add = sub.add_parser("adicionar", help="coloca um ou mais links na fila")
    add.add_argument("LINK", nargs="+")
    sub.add_parser("listar", help="mostra o que está na fila e o andamento")
    nm = sub.add_parser("nome", help="mostra o tipo, o artista e o título de um link")
    nm.add_argument("LINK", nargs="+")
    sub.add_parser("repetir", help="devolve à fila os links que falharam")
    lim = sub.add_parser("limpar", help="apaga links da fila")
    lim.add_argument(
        "o_que",
        nargs="?",
        choices=LIMPAR_OPCOES,
        default="tudo",
        help="o que apagar (padrão: pendentes e falhos)",
    )
    args = parser.parse_args(argv)
    fila = Fila(args.dir)
    if args.acao in ("adicionar", "nome"):
        return executar(args.acao, args.LINK, fila)
    if args.acao == "limpar":
        return executar("limpar", [args.o_que], fila)
    return executar(args.acao, (), fila)


if __name__ == "__main__":
    sys.exit(main())
