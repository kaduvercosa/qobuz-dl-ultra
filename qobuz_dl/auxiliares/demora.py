"""Ponte/reserva do aviso de demora: nenhuma espera possível fica muda.

Desenho aprovado (2026-12-23): vigia no núcleo
(``ultra_core.demora``, ultra-core PR #59), adaptador fino nos
programas. O pin atual é ``ultra-core>=0.10.6,<0.11`` (faixa 0.10 desde a 2.8.0) e o
núcleo publicado tem ``demora``, mas o vigia dele ainda não cumpre
o contrato deste programa (quiet/desligado/postfix/Atalho/env):
a API pública segue a reserva local abaixo, com as assinaturas e
regras aprovadas, e o vigia do núcleo (esperas instrumentadas
dentro dele) recebe a mesma superfície em ``configurar_demora`` --
mas nunca escreve direto no terminal: a saída dele passa pelo
slot transitório único deste vigia (como a arbitragem do deezer),
senão os dois vigias disputam a mesma linha física, um apaga a
linha do outro e o permanente sai duplicado. Sem thread nova
(a-Shell): no caminho assíncrono uma única
tarefa do laço principal acorda 1x/s e redesenha; no síncrono quem
espera de propósito (cooldown/retry/pausa) dorme em fatias de até 1 s
e chama :meth:`VigiaDemora.tick` entre elas, e uma operação síncrona
bloqueante rodando no executor existente é vigiada pela tarefa do
laço principal (o registro é seguro entre threads). Operação síncrona
bloqueante sem laço principal nem fatias só ganha o fechamento ao
terminar se passar de 30 s -- nunca inventamos thread para isso.

Regras de exibição:

- 0--4 s sem progresso: nada. Aos 5 s, linha viva sobrescritível em
  TTY, atualizada 1x/s no mesmo lugar: operação, serviço, item,
  decorrido, tentativa, motivo e contagem para a próxima
  tentativa. Uma linha transitória só (local, núcleo e etapa
  disputam o mesmo slot, nessa prioridade) com exatamente uma
  linha em branco antes dela e respiro só entre blocos/painel:
  a permanente que a substitui (``Capa salva``) entra na mesma
  linha, sem ``\n`` extra nem branco dentro do bloco
  (``Baixando``/``Concluído``); nunca ocupa a última
  coluna (no a-Shell ela quebra e cada redesenho vira linha
  permanente repetida). No a-Shell/iPad o stderr não é TTY: vale
  stdout TTY ou iOS, desde que o stderr não seja arquivo/pipe.
- Espera conhecida >= 4 s (Retry-After/cooldown/pausa configurada):
  avisa de imediato, com contagem regressiva.
- Aos 30 s, uma linha permanente ``[!]``; depois no máximo 1/min.
  Fim após aviso permanente (ou espera >= 30 s): fechamento curto.
  :meth:`VigiaDemora.resumo` lista as esperas >= 30 s por
  serviço/motivo/total para o resumo final.
- Paralelo: um aviso agregado (``3 esperas · mais antiga: ...``),
  nunca uma linha por faixa. Barra com bytes fluindo não avisa;
  barra sem bytes há 5 s ganha o postfix ``sem dados há Xs``
  (:func:`postfix_sem_dados`).
- Tela estreita (< 60 colunas, iPhone): uma linha física abreviada,
  sem quebra. Não-TTY/pipe/log: sem linha transitória nem ANSI, só
  permanentes. JSON: stdout intocado -- nada de texto, só evento
  estruturado no canal de eventos configurado. ``quiet``: nada até
  60 s. ``NO_COLOR``/sem Unicode: ASCII.
- Login/QR/servidor (``aguardando_usuario=True``): espera do usuário
  não é demora incomum (sem permanente); a linha viva mostra a
  contagem de validade quando quem chama informa ``validade``.
- Motivo é vocabulário fechado pt-BR (:data:`MOTIVOS`); operação,
  serviço e item são limpos de URL/query/token/ANSI antes de exibir.
  Nunca token, URL com código/query ou segredo na linha.
- Rótulo em ``accent_color``, resto na cor padrão do terminal.

Uso pelos programas (adaptador fino)::

    from qobuz_dl.auxiliares.demora import configurar_demora, vigiar, vigiar_async

    configurar_demora(accent=settings.accent_color, quiet=quiet,
                      json_modo=json_modo, eventos=emitir_evento)
    async with vigiar_async("buscando capa", servico="Apple", item=album):
        ...
    with vigiar("organizando", item=pasta) as espera:
        espera.atualizar(motivo="processando", tentativa=2, total_tentativas=5)
        ...

O vigia padrão já nasce ativo escrevendo em stderr (stdout/JSON
intocados), respeitando ``NO_COLOR`` e ``QOBUZ_DL_DEMORA=off|quiet|json`` (ou ``ULTRA_CORE_DEMORA``);
quem tem superfície própria (Atalho, quiet, JSON, barra do tqdm)
configura uma vez no boot. Compatível com Python 3.10--3.15 e
a-Shell: só stdlib, nenhuma thread nova.
"""

from __future__ import annotations

import asyncio

# Sleep real da vigia (capturado no import): trocar asyncio.sleep
# no processo não pode virar busy-loop que trava o laço.
_SLEEP_REAL = asyncio.sleep
import contextlib
import os
import re
import shutil
import sys
import threading
import time
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from types import TracebackType
from typing import Any

# Sem importar ultra_core.ui aqui: a UI importa utilidades, que importa
# este módulo (trava/limitador vigiados) -- importar a UI fecharia um
# ciclo. Accent entra como objeto com ``escape`` (o Accent da UI), texto
# "R;G;B" ou tupla RGB; detecção de cor/Unicode é a regra curta abaixo.
_RESET = "\033[0m"
_ACCENT_PADRAO_RGB = (95, 168, 211)


def _escape_accent(accent: Any) -> str:
    escape = getattr(accent, "escape", None)
    if isinstance(escape, str):
        return escape
    rgb: tuple[int, int, int] | None = None
    if isinstance(accent, (tuple, list)) and len(accent) == 3:
        try:
            rgb = (int(accent[0]), int(accent[1]), int(accent[2]))
        except (TypeError, ValueError):
            rgb = None
    elif isinstance(accent, str) and accent.strip():
        partes = accent.replace(",", ";").replace(" ", ";").split(";")
        try:
            valores = [int(parte) for parte in partes if parte]
        except ValueError:
            valores = []
        if len(valores) == 3 and all(0 <= v <= 255 for v in valores):
            rgb = (valores[0], valores[1], valores[2])
    if rgb is None:
        rgb = _ACCENT_PADRAO_RGB
    return f"\033[38;2;{rgb[0]};{rgb[1]};{rgb[2]}m"


def _detectar_cor(tty: bool) -> bool:
    if "NO_COLOR" in os.environ or "--no-color" in sys.argv:
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    if os.environ.get("TERM", "").lower() in ("dumb", "") and os.name != "nt":
        return False
    return tty


def _detectar_unicode() -> bool:
    return "utf" in (getattr(sys.stderr, "encoding", None) or "").lower()


def _eh_ios() -> bool:
    """iOS/a-Shell pelo critério leve (igual ``_partida.eh_ios``)."""
    if sys.platform == "ios":
        return True
    return (
        sys.platform == "darwin"
        and "/Containers/Data/Application/" in os.path.expanduser("~")
    )


def _mesmo_canal_exibicao(fluxo: Any) -> bool:
    """``fluxo`` no canal de exibição do a-Shell (pipe sem TTY).

    No a-Shell a tela é um canal só p/ stdin/stdout/stderr; pipe
    aberto pelo usuário p/ outro comando tem inode próprio,
    diferente do canal da tela nos demais fluxos. Comparar com
    stdin e com o outro fluxo de saída separa a exibição nativa
    de ``| comando``/``2>| comando`` sem desligar o progresso do
    fluxo que continua na tela quando só o outro é redirecionado.
    """
    try:
        alvo = os.fstat(fluxo.fileno())
    except Exception:
        return False
    if not alvo.st_ino:
        return False
    for outro in (sys.stdin, sys.stdout, sys.stderr):
        if outro is fluxo:
            continue
        try:
            info = os.fstat(outro.fileno())
        except Exception:
            continue
        if (info.st_dev, info.st_ino) == (alvo.st_dev, alvo.st_ino):
            return True
    return False


def _fluxo_redirecionado(fluxo: Any) -> bool:
    """Arquivo regular (log) ou pipe do usuário: nada de transitória."""
    try:
        import stat as _stat

        modo = os.fstat(fluxo.fileno()).st_mode
    except Exception:
        return False
    if _stat.S_ISREG(modo):
        return True
    if _stat.S_ISFIFO(modo):
        return not (_eh_ios() and _mesmo_canal_exibicao(fluxo))
    return False


def _terminal_vivo() -> bool:
    """Terminal de verdade p/ a linha transitória (stderr).

    No a-Shell o stderr não é TTY (só o stdout): olhar só o stderr
    desligava a linha viva no iPhone/iPad e sobravam permanentes
    repetidas. Vale stderr/stdout TTY ou iOS, desde que o stderr
    não esteja redirecionado p/ arquivo/pipe (log sem redesenhos).
    """
    if _fluxo_redirecionado(sys.stderr):
        return False
    for fluxo in (sys.stderr, sys.stdout):
        try:
            if fluxo.isatty():
                return True
        except Exception:
            continue
    return _eh_ios()


def terminal_vivo() -> bool:
    """Há terminal p/ linha transitória no stderr (ver ``_terminal_vivo``).

    stdout redirecionado + stderr TTY: a viva vive no stderr.
    Sem TTY nenhum (pipe/log): nada de transitória, só permanente.
    """
    return _terminal_vivo()


def _largura_celulas(texto: str) -> int:
    """Largura visível aproximada (CJK=2, combinante=0), sem ANSI."""
    total = 0
    for caractere in _ANSI.sub("", texto):
        if unicodedata.combining(caractere):
            continue
        total += 2 if unicodedata.east_asian_width(caractere) in {"W", "F"} else 1
    return total


__all__ = [
    "LIMIAR_ESPERA_CONHECIDA_S",
    "LIMIAR_LINHA_VIVA_S",
    "LIMIAR_PERMANENTE_S",
    "LIMIAR_QUIET_S",
    "MOTIVOS",
    "ConfigDemora",
    "EsperaDemora",
    "EventoDemora",
    "VigiaDemora",
    "assumir_linha_viva",
    "barra_ativa",
    "branco_ja_impresso",
    "configurar_demora",
    "definir_barra_ativa",
    "definir_etapa_ativa",
    "dono_linha_viva",
    "estado_linha_viva",
    "marcar_barra_ativa",
    "registrar_saida_externa",
    "registrar_saida_permanente",
    "reiniciar_linha_viva",
    "sincronizar_respiro",
    "terminal_vivo",
    "dormir_async",
    "dormir_sync",
    "formatar_espera",
    "limpar_linha_viva",
    "motivo_de_status",
    "postfix_sem_dados",
    "reiniciar_demora_para_testes",
    "resumo_esperas",
    "tela_espera_atalho",
    "tem_linha_viva",
    "vigia_padrao",
    "vigiar",
    "vigiar_async",
]

LIMIAR_LINHA_VIVA_S = 5.0
LIMIAR_ESPERA_CONHECIDA_S = 4.0
LIMIAR_PERMANENTE_S = 30.0
LIMIAR_QUIET_S = 60.0
_INTERVALO_PERMANENTE_S = 60.0
_LARGURA_ESTREITA = 60

# Vocabulário fechado de motivos (código -> texto pt-BR exibido).
MOTIVOS: dict[str, str] = {
    "aguardando": "aguardando",
    "limite": "limite de requisições (429)",
    "servidor_instavel": "servidor instável (503)",
    "servidor_erro": "erro do servidor",
    "sem_resposta": "sem resposta",
    "reconectando": "reconectando",
    "aguardando_vaga": "aguardando vaga",
    "processando": "processando no aparelho",
    "pausa": "pausa configurada",
    "cooldown": "pausa pedida pelo serviço",
    "trava": "aguardando trava de arquivo",
    "banco": "aguardando banco de dados",
    "fila": "aguardando na fila",
    "usuario": "aguardando você",
    "sonda": "verificando o programa",
    "atualizacao": "verificando atualização",
    "hook": "executando comando configurado",
    "rede": "aguardando a rede",
}
_MOTIVOS_POR_TEXTO = {texto: codigo for codigo, texto in MOTIVOS.items()}

_URL = re.compile(r"\b[a-z][a-z0-9+.-]*://\S+", re.IGNORECASE)
_SEGREDO = re.compile(
    r"\b(token|access_token|refresh_token|code|codigo|senha|password|secret|"
    r"authorization|cookie|session|api[_-]?key)\s*[:=]\s*\S+",
    re.IGNORECASE,
)
_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))")
_CONTROLE = re.compile(r"[\x00-\x1f\x7f]+")


def _limpo(texto: object, limite: int = 60) -> str:
    """Texto exibível: sem URL/query/token/ANSI/controle, uma linha só."""
    bruto = _ANSI.sub("", str(texto or ""))
    bruto = _URL.sub("", bruto)
    bruto = _SEGREDO.sub("", bruto)
    bruto = _CONTROLE.sub(" ", bruto)
    bruto = " ".join(bruto.split()).strip(" ·|-,;:")
    if len(bruto) > limite:
        bruto = bruto[: max(1, limite - 1)].rstrip() + "…"
    return bruto


def _sem_acento(texto: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c)
    ).replace("…", "...")


def _motivo_codigo(motivo: object) -> str:
    bruto = str(motivo or "").strip().lower()
    if bruto in MOTIVOS:
        return bruto
    if bruto in _MOTIVOS_POR_TEXTO:
        return _MOTIVOS_POR_TEXTO[bruto]
    return "aguardando"


def motivo_de_status(status: int) -> str:
    """Código de motivo fechado para um status HTTP de retry."""
    if status == 429:
        return "limite"
    if status == 503:
        return "servidor_instavel"
    if status in (408, 425):
        return "sem_resposta"
    return "servidor_erro"


def _duracao(segundos: float) -> str:
    total = max(0, round(segundos))
    if total < 60:
        return f"{total}s"
    minutos, resto = divmod(total, 60)
    return f"{minutos}min{resto:02d}s" if resto else f"{minutos}min"


@dataclass
class ConfigDemora:
    """Superfície do vigia; quem chama traduz a própria CLI para isto."""

    accent: Any = None  # Accent da UI, "R;G;B" ou tupla RGB
    largura: int | None = None  # None = terminal (COLUMNS/shutil)
    tty: bool | None = None  # None = stderr.isatty()
    cor: bool | None = None  # None = detectar_cor() (NO_COLOR etc.)
    unicode: bool | None = None  # None = detectar_unicode()
    quiet: bool = False
    json_modo: bool = False
    atalho: bool = False  # texto puro do Atalho: nada de linha aqui
    ativo: bool = True
    # Etapa inline da UI (step_inline) dona da linha transitória:
    # a demora genérica não disputa o slot enquanto ela está na
    # tela (espera do usuário, ex. validade do login, ainda mostra).
    etapa_ativa: bool = False
    # Barra tqdm visível dona da linha transitória: a viva da
    # demora e o step_inline calam (o aviso de stall é o postfix
    # da própria barra, ``sem dados há Xs``).
    barra_ativa: bool = False
    escrever: Callable[[str], None] | None = None  # None = stderr
    eventos: Callable[[dict[str, Any]], None] | None = None
    relogio: Callable[[], float] = time.monotonic
    limiar_viva: float = LIMIAR_LINHA_VIVA_S
    limiar_permanente: float = LIMIAR_PERMANENTE_S
    limiar_quiet: float = LIMIAR_QUIET_S
    limiar_conhecida: float = LIMIAR_ESPERA_CONHECIDA_S


@dataclass(frozen=True)
class EventoDemora:
    """Evento estruturado (canal JSON/eventos; nunca vai ao stdout)."""

    tipo: str  # "aviso" | "permanente" | "fechamento" | "resumo"
    operacao: str
    servico: str
    item: str
    motivo: str
    decorrido_s: float
    tentativa: int | None = None
    total_tentativas: int | None = None
    proxima_em_s: float | None = None
    esperas: int = 1

    def como_dict(self) -> dict[str, Any]:
        return {
            "evento": "demora",
            "tipo": self.tipo,
            "operacao": self.operacao,
            "servico": self.servico,
            "item": self.item,
            "motivo": MOTIVOS.get(self.motivo, self.motivo),
            "decorrido_s": round(self.decorrido_s, 1),
            "tentativa": self.tentativa,
            "total_tentativas": self.total_tentativas,
            "proxima_em_s": (
                round(self.proxima_em_s, 1) if self.proxima_em_s is not None else None
            ),
            "esperas": self.esperas,
        }


@dataclass
class _Registro:
    operacao: str
    servico: str
    item: str
    motivo: str
    inicio: float
    tentativa: int | None = None
    total_tentativas: int | None = None
    espera_ate: float | None = None  # relógio em que a próxima tentativa sai
    espera_total: float = 0.0
    aguardando_usuario: bool = False
    validade_ate: float | None = None
    prazo_ate: float | None = None  # teto nomeado da operação (capa 30 s)
    prazo_total: float = 0.0
    ultimo_byte: float | None = None
    permanente_em: float | None = None  # última linha permanente
    avisou: bool = False
    agregado: bool = False  # permanente saiu no aviso agregado do grupo


class EsperaDemora:
    """Handle de uma operação vigiada; atualizar/concluir são baratos."""

    def __init__(self, vigia: VigiaDemora, registro: _Registro) -> None:
        self._vigia = vigia
        self._registro = registro
        self._fechada = False

    @property
    def decorrido(self) -> float:
        return max(0.0, self._vigia._agora() - self._registro.inicio)

    def atualizar(
        self,
        *,
        operacao: str | None = None,
        servico: str | None = None,
        item: str | None = None,
        motivo: str | None = None,
        tentativa: int | None = None,
        total_tentativas: int | None = None,
        proxima_em: float | None = None,
        validade: float | None = None,
        prazo: float | None = None,
    ) -> None:
        """Atualiza o que a linha mostra (motivo é código fechado)."""
        with self._vigia._trava:
            reg = self._registro
            if operacao is not None:
                reg.operacao = _limpo(operacao) or reg.operacao
            if servico is not None:
                reg.servico = _limpo(servico, 40)
            if item is not None:
                reg.item = _limpo(item)
            if motivo is not None:
                reg.motivo = _motivo_codigo(motivo)
            if tentativa is not None:
                reg.tentativa = max(1, int(tentativa))
            if total_tentativas is not None:
                reg.total_tentativas = max(1, int(total_tentativas))
            if proxima_em is not None:
                reg.espera_total = max(0.0, float(proxima_em))
                reg.espera_ate = self._vigia._agora() + reg.espera_total
            if validade is not None:
                reg.validade_ate = self._vigia._agora() + max(0.0, float(validade))
            if prazo is not None:
                reg.prazo_total = max(0.0, float(prazo))
                reg.prazo_ate = self._vigia._agora() + reg.prazo_total
        self._vigia.tick()

    def registrar_bytes(self) -> None:
        """Bytes fluindo: a barra anda e o postfix some."""
        with self._vigia._trava:
            self._registro.ultimo_byte = self._vigia._agora()

    def postfix(self) -> str:
        return self._vigia._postfix(self._registro)

    def concluir(self, *, falhou: bool = False) -> float:
        """Fecha a espera; devolve o decorrido. Idempotente."""
        if self._fechada:
            return self.decorrido
        self._fechada = True
        return self._vigia._fechar(self._registro, falhou=falhou)

    def __enter__(self) -> EsperaDemora:
        return self

    def __exit__(
        self,
        tipo: type[BaseException] | None,
        valor: BaseException | None,
        _rastro: TracebackType | None,
    ) -> None:
        self.concluir(falhou=tipo is not None)

    async def __aenter__(self) -> EsperaDemora:
        self._vigia._garantir_tarefa()
        return self

    async def __aexit__(
        self,
        tipo: type[BaseException] | None,
        valor: BaseException | None,
        _rastro: TracebackType | None,
    ) -> None:
        self.concluir(falhou=tipo is not None)


class VigiaDemora:
    """Registro de esperas + desenho das linhas (ver docstring do módulo)."""

    def __init__(self, config: ConfigDemora | None = None) -> None:
        self.config = config or ConfigDemora()
        self._trava = threading.Lock()
        self._ativos: dict[int, _Registro] = {}
        self._proximo_id = 0
        self._historico: list[_Registro] = []  # esperas >= permanente
        self._duracoes: list[float] = []
        self._linha_viva = False
        # Dono do slot transitório único: "" | "local" | "nucleo" |
        # "etapa". Só quem é dono apaga; redesenho troca o texto
        # no lugar.
        self._slot_dono = ""
        # Estado da tela p/ o respiro exato (mesmo contrato do
        # núcleo): "desconhecido" (nada registrado), "conteudo"/
        # "branco"/"parcial" (última saída permanente), "viva"
        # (slot ocupado), "slot_limpo" (slot apagado no lugar, o
        # branco antes dele já existe) e "demora_permanente".
        # Painel que já deixou um branco registra "branco" e a
        # viva seguinte não soma o segundo branco.
        self._estado_tela = "desconhecido"
        self._em_bloco = False
        self._barras_ativas = 0
        self._ultima_viva_em = 0.0
        self._ultimo_permanente_em: float | None = None
        self._tarefa: asyncio.Task[None] | None = None
        self._tarefa_loop: asyncio.AbstractEventLoop | None = None
        self._armado_ate = 0.0

    # -- superfície resolvida -------------------------------------------
    def _agora(self) -> float:
        return float(self.config.relogio())

    def _largura(self) -> int:
        # Piso 8 (igual ao núcleo): piso maior que a janela estreita
        # quebra a viva na última coluna e cada redesenho vira
        # permanente repetida.
        if self.config.largura:
            return max(8, int(self.config.largura))
        try:
            return max(8, shutil.get_terminal_size().columns)
        except Exception:
            return 80

    def _tty(self) -> bool:
        if self.config.tty is not None:
            return bool(self.config.tty)
        return _terminal_vivo()

    def _cor(self) -> bool:
        if self.config.cor is not None:
            return bool(self.config.cor)
        return _detectar_cor(self._tty())

    def _unicode(self) -> bool:
        if self.config.unicode is not None:
            return bool(self.config.unicode)
        return _detectar_unicode()

    def _escrever(self, texto: str) -> None:
        if self.config.escrever is not None:
            self.config.escrever(texto)
            return
        with contextlib.suppress(Exception):
            sys.stderr.write(texto)
            sys.stderr.flush()

    def _emitir_evento(self, evento: EventoDemora) -> None:
        # Desligado (QOBUZ_DL_DEMORA=off) não emite nem evento: o canal
        # estruturado é a mesma superfície do texto, só muda o formato.
        if self.config.ativo and self.config.eventos is not None:
            with contextlib.suppress(Exception):
                self.config.eventos(evento.como_dict())

    # -- respiro/slot único (contrato do núcleo, ponte local) -------------
    def estado_linha_viva(self) -> str:
        """Estado da tela p/ o respiro (ver ``_estado_tela`` no init)."""
        return self._estado_tela

    def branco_ja_impresso(self) -> bool:
        """Já há um branco antes do próximo slot/permanente?

        ``True`` com branco impresso (painel), slot limpo ou viva
        ocupando o slot: quem desenha a seguir não soma o segundo
        branco.
        """
        return self._estado_tela in ("branco", "slot_limpo", "viva")

    def registrar_saida_permanente(
        self, *, ultima_vazia: bool, parcial: bool = False, em_bloco: bool = False
    ) -> None:
        """Registra a última saída permanente (respiro do próximo slot).

        ``em_bloco``: permanente de bloco aberto (faixa
        ``Baixando``...``Concluído``); a próxima viva nasce colada,
        sem branco interno. Painel/resumo que deixa um branco
        depois registra ``ultima_vazia=True`` e a viva seguinte
        ocupa a linha desse branco, sem segundo branco.
        """
        self._em_bloco = bool(em_bloco)
        if parcial:
            self._estado_tela = "parcial"
        elif ultima_vazia:
            self._estado_tela = "branco"
        else:
            self._estado_tela = "conteudo"
        self._slot_dono = ""
        self._linha_viva = False
        self.config.etapa_ativa = False

    def sincronizar_respiro(
        self, *, branco_impresso: bool | None = None, em_bloco: bool | None = None
    ) -> bool:
        """Sincroniza o respiro com saída impressa fora da demora.

        Quem imprime painel fora do renderer chama logo após
        imprimir: ``branco_impresso=True`` registra o branco já na
        tela (a viva seguinte não soma outro), ``False`` registra
        conteúdo colado (a viva abre o branco exato, fora de
        bloco). ``None`` só consulta. Não escreve nada.
        """
        if em_bloco is not None:
            self._em_bloco = bool(em_bloco)
        if branco_impresso is not None and self._estado_tela not in (
            "viva",
            "slot_limpo",
        ):
            self.registrar_saida_permanente(
                ultima_vazia=bool(branco_impresso), em_bloco=self._em_bloco
            )
        return self.branco_ja_impresso()

    def registrar_saida_externa(
        self, texto: object = "", *, fim: str = "\n", em_bloco: bool | None = None
    ) -> bool:
        """Registra texto impresso fora da demora; devolve o branco."""
        bruto = str(texto or "") + fim
        if em_bloco is not None:
            self._em_bloco = bool(em_bloco)
        if self._estado_tela in ("viva", "slot_limpo"):
            return self.branco_ja_impresso()
        parcial = not bruto.endswith("\n") and bool(bruto.strip())
        ultima_vazia = bruto.endswith("\n\n") or (not bruto.strip() and "\n" in bruto)
        self.registrar_saida_permanente(
            ultima_vazia=ultima_vazia, parcial=parcial, em_bloco=self._em_bloco
        )
        return self.branco_ja_impresso()

    def assumir_linha_viva(
        self, dono: str = "etapa", *, em_bloco: bool | None = None
    ) -> str:
        """Ocupa o slot vivo e devolve o prefixo a escrever antes do texto.

        Branco já impresso/slot ocupado ou limpo: prefixo só apaga
        no lugar. Conteúdo colado fora de bloco: um ``\\n`` abre o
        branco exato. Em bloco aberto: colada na linha seguinte,
        sem branco interno. Parcial: termina a linha (e abre o
        branco fora de bloco).
        """
        if em_bloco is not None:
            self._em_bloco = bool(em_bloco)
        if self._estado_tela in ("viva", "slot_limpo", "branco"):
            prefixo = "\r\033[K"
        elif self._estado_tela == "parcial":
            prefixo = "\n\r\033[K" if self._em_bloco else "\n\n\r\033[K"
        elif self._em_bloco and self._estado_tela in (
            "conteudo",
            "demora_permanente",
        ):
            prefixo = "\r\033[K"
        else:  # conteudo, demora_permanente, desconhecido
            prefixo = "\n\r\033[K"
        self._slot_dono = dono
        self._estado_tela = "viva"
        self._linha_viva = dono == "local"
        if dono == "etapa":
            self.config.etapa_ativa = True
        elif dono in ("local", "nucleo"):
            self.config.etapa_ativa = False
        return prefixo

    def reiniciar_linha_viva(self) -> None:
        """Esquece slot/estado da tela (boot novo no mesmo processo)."""
        self._linha_viva = False
        self._slot_dono = ""
        self._estado_tela = "desconhecido"
        self._em_bloco = False
        self._ultima_viva_em = 0.0
        self.config.etapa_ativa = False

    def definir_barra_ativa(self, ativa: bool) -> bool:
        """Barra tqdm visível: viva/step_inline calam, postfix avisa.

        Contador (barras aninhadas/paralelas não desligam a
        supressão da outra). Ao ligar, a viva na tela some no
        lugar p/ a barra nascer limpa.
        """
        if ativa:
            self._barras_ativas += 1
        else:
            self._barras_ativas = max(0, self._barras_ativas - 1)
        self.config.barra_ativa = self._barras_ativas > 0
        if self.config.barra_ativa:
            self._limpar_slot()
        return self.config.barra_ativa

    def barra_ativa(self) -> bool:
        """Barra tqdm visível neste instante (suprime a transitória)."""
        return bool(self.config.barra_ativa or self._barras_ativas)

    # -- registro ---------------------------------------------------------
    def iniciar(
        self,
        operacao: str,
        *,
        servico: str = "",
        item: str = "",
        motivo: str = "aguardando",
        tentativa: int | None = None,
        total_tentativas: int | None = None,
        espera_conhecida: float | None = None,
        aguardando_usuario: bool = False,
        validade: float | None = None,
        prazo: float | None = None,
    ) -> EsperaDemora:
        agora = self._agora()
        registro = _Registro(
            operacao=_limpo(operacao) or "aguardando",
            servico=_limpo(servico, 40),
            item=_limpo(item),
            motivo=_motivo_codigo(motivo),
            inicio=agora,
            tentativa=tentativa,
            total_tentativas=total_tentativas,
            aguardando_usuario=bool(aguardando_usuario),
        )
        if espera_conhecida is not None:
            registro.espera_total = max(0.0, float(espera_conhecida))
            registro.espera_ate = agora + registro.espera_total
        if validade is not None:
            registro.validade_ate = agora + max(0.0, float(validade))
        if prazo is not None:
            # Teto nomeado da operação (ex.: busca de capa Apple de
            # 30 s): a linha viva mostra o teto e a contagem até cair
            # p/ o fallback, sem virar espera conhecida imediata.
            registro.prazo_total = max(0.0, float(prazo))
            registro.prazo_ate = agora + registro.prazo_total
        with self._trava:
            self._proximo_id += 1
            self._ativos[self._proximo_id] = registro
        self.tick()
        return EsperaDemora(self, registro)

    def _fechar(self, registro: _Registro, *, falhou: bool) -> float:
        agora = self._agora()
        decorrido = max(0.0, agora - registro.inicio)
        with self._trava:
            for chave, valor in list(self._ativos.items()):
                if valor is registro:
                    del self._ativos[chave]
            # Resumo segue o limiar da superfície: no quiet, espera de
            # 40 s ficou silenciosa e não aparece no resumo ao sair.
            limiar_resumo = (
                self.config.limiar_quiet
                if self.config.quiet
                else self.config.limiar_permanente
            )
            if decorrido >= limiar_resumo and not registro.aguardando_usuario:
                self._historico.append(registro)
                self._duracoes.append(decorrido)
            restantes = bool(self._ativos)
            if not restantes:
                # Limite de repetição é do grupo em andamento: grupo
                # novo (pausa sequencial seguinte) avisa de novo.
                self._ultimo_permanente_em = None
        limiar_emissao = (
            self.config.limiar_quiet
            if self.config.quiet
            else self.config.limiar_permanente
        )
        with self._trava:
            grupo_restante = any(r.agregado for r in self._ativos.values())
        if registro.agregado and grupo_restante:
            pass  # fechamento do grupo sai uma vez, no último que terminar
        elif registro.permanente_em is not None or (
            decorrido >= limiar_emissao and not registro.aguardando_usuario
        ):
            rotulo = "Demora encerrada" if not falhou else "Demora interrompida"
            self._linha_permanente(registro, agora, rotulo=rotulo, tipo="fechamento")
        elif self._linha_viva and not restantes:
            self._limpar_viva(dono="local")
        if restantes:
            self.tick()
        return decorrido

    # -- desenho ----------------------------------------------------------
    def _texto(self, registro: _Registro, agora: float, *, estreita: bool) -> str:
        decorrido = max(0.0, agora - registro.inicio)
        sep = " · " if self._unicode() else " | "
        motivo = MOTIVOS.get(registro.motivo, "aguardando")
        proxima = None
        if registro.espera_ate is not None:
            proxima = max(0.0, registro.espera_ate - agora)
        validade = None
        if registro.validade_ate is not None:
            validade = max(0.0, registro.validade_ate - agora)
        prazo_restante = None
        if registro.prazo_ate is not None:
            prazo_restante = max(0.0, registro.prazo_ate - agora)
        if estreita:
            nome = registro.servico or registro.operacao
            partes = [f"[*] {nome}: aguardando", _duracao(decorrido)]
            if validade is not None:
                partes.append(f"válido {_duracao(validade)}")
            elif prazo_restante is not None:
                partes.append(f"teto {_duracao(prazo_restante)}")
            elif proxima is not None and proxima > 0:
                partes.append(f"tenta em {_duracao(proxima)}")
            elif registro.tentativa:
                partes.append(f"tentativa {registro.tentativa}")
            return sep.join(partes)
        partes = [registro.operacao]
        if registro.servico:
            partes.append(registro.servico)
        if registro.item:
            partes.append(registro.item)
        partes.append(motivo)
        if registro.tentativa:
            total = f"/{registro.total_tentativas}" if registro.total_tentativas else ""
            partes.append(f"tentativa {registro.tentativa}{total}")
        if validade is not None:
            partes.append(f"válido por mais {_duracao(validade)}")
        elif prazo_restante is not None:
            partes.append(
                f"teto de {_duracao(registro.prazo_total)} "
                f"(cai em {_duracao(prazo_restante)})"
            )
        elif proxima is not None and proxima > 0:
            partes.append(f"próxima tentativa em {_duracao(proxima)}")
        partes.append(f"há {_duracao(decorrido)}")
        texto = sep.join(partes)
        # Não truncar justamente a contagem: item/operação cedem primeiro.
        largura = self._largura()
        if len(texto) + 14 > largura and registro.item:
            texto = sep.join([parte for parte in partes if parte != registro.item])
        if len(texto) + 14 > largura and registro.servico:
            texto = sep.join([parte for parte in partes if parte != registro.operacao])
        return texto

    def _decorar(self, texto: str, *, permanente: bool) -> str:
        if not self._unicode():
            texto = _sem_acento(texto)
        if permanente:
            rotulo, resto = "[!] ", texto
        elif texto.startswith("[*] "):
            rotulo, resto = "[*] ", texto[4:]
            # Rótulo antes de ':' em accent, resto padrão (regra da home).
            if ": " in resto:
                cabeca, resto = resto.split(": ", 1)
                rotulo = f"[*] {cabeca}: "
        elif ": " in texto:
            cabeca, resto = texto.split(": ", 1)
            rotulo = f"[*] {cabeca}: "
        else:
            rotulo, resto = "[*] ", texto
        # Nunca a última coluna: no a-Shell a linha quebra sozinha,
        # o "\r" seguinte cai na linha de baixo e cada redesenho
        # vira permanente repetida. O prefixo conta na largura e
        # os segmentos do meio cedem antes do tempo do fim.
        limite = max(8, self._largura() - 1)  # células, piso 8
        sep = " · " if self._unicode() else " | "
        # Rótulo gigante (servidor de webhook em tela estreita)
        # também cede: sem teto ele sozinho quebra a linha e o
        # redesenho só limpa a última linha física.
        teto_rotulo = max(4, limite - 8)
        if _largura_celulas(rotulo) > teto_rotulo:
            reticencias = "…" if self._unicode() else "."
            sufixo = ": " if rotulo.endswith(": ") else " "
            corte = ""
            for caractere in rotulo:
                if _largura_celulas(corte + caractere) > teto_rotulo - 3:
                    break
                corte += caractere
            rotulo = corte.rstrip() + reticencias + sufixo
        while _largura_celulas(rotulo + resto) > limite:
            partes = resto.split(sep)
            if len(partes) <= 2:
                break
            # Cai o segmento mais longo que não é o motivo nem o
            # fim (tentativa/contagem/tempo): operação/item cedem
            # antes da causa da espera.
            candidatos = [
                indice
                for indice, parte in enumerate(partes[:-2])
                if parte not in MOTIVOS.values() and not (indice == 0 and ": " in parte)
            ]
            if not candidatos:
                break
            partes.pop(max(candidatos, key=lambda i: _largura_celulas(partes[i])))
            resto = sep.join(partes)
        if _largura_celulas(rotulo + resto) > limite:
            reticencias = "…" if self._unicode() else "."
            sobra = max(1, limite - _largura_celulas(rotulo) - 1)
            corte = ""
            for caractere in resto:
                if _largura_celulas(corte + caractere) > sobra:
                    break
                corte += caractere
            resto = corte.rstrip() + reticencias
        if self._cor() and self._tty():
            escape = _escape_accent(self.config.accent)
            if escape:
                return f"{escape}{rotulo}{_RESET}{resto}"
        return f"{rotulo}{resto}"

    def _desenhar_viva(self, linha: str, dono: str) -> None:
        """Desenha no slot único com o respiro sincronizado.

        Branco antes só sem branco prévio e fora de bloco: painel
        que já deixou o branco (``registrar_saida_permanente``/
        ``sincronizar_respiro``) não ganha o segundo, bloco aberto
        nasce colado e redesenho/troca de dono sobrescreve a mesma
        linha física. Barra tqdm ativa: nada de transitória (o
        postfix da barra é o aviso).
        """
        if self.barra_ativa():
            return
        if self.config.etapa_ativa and not self._slot_dono:
            # Etapa inline na tela sem slot registrado (ponte
            # antiga): substitui na mesma linha física.
            self._estado_tela = "viva"
            self._slot_dono = "etapa"
        prefixo = self.assumir_linha_viva(dono)
        self._escrever(prefixo + linha)

    def _limpar_slot(self, dono: str | None = None, *, avancar: bool = False) -> bool:
        """Apaga o slot no lugar, sem avançar de linha.

        Quem entra depois (permanente do bloco) ocupa a mesma
        linha física; respiro é só entre blocos/painel, pelo
        separador de quem desenha o bloco seguinte.

        ``dono`` restringe a limpeza a quem desenhou (o tick local
        sem esperas não apaga a linha do núcleo, e vice-versa).
        """
        if not self._slot_dono or (dono is not None and self._slot_dono != dono):
            if dono in (None, "local"):
                self._linha_viva = False
            return False
        era_nucleo = self._slot_dono == "nucleo"
        if self._slot_dono == "etapa":
            self.config.etapa_ativa = False
        self._slot_dono = ""
        self._linha_viva = False
        # Slot apagado no lugar: o branco antes dele já existe e a
        # permanente/viva seguinte ocupa a mesma linha. Avançando,
        # fica a linha em branco e o cursor na seguinte.
        self._estado_tela = "branco" if avancar else "slot_limpo"
        # Redesenho imediato no próximo tick: quem limpa p/ imprimir
        # linha permanente não pode deixar a espera muda por ~1 s.
        self._ultima_viva_em = 0.0
        if self._tty() and not self.config.json_modo:
            self._escrever("\r\033[K" + ("\n" if avancar else ""))
        if era_nucleo and dono is None:
            self._resetar_nucleo()
        return True

    def _resetar_nucleo(self) -> None:
        """Zera a flag de linha viva do vigia do núcleo.

        Sem isto ele acha que a linha dele continua na tela e o
        próximo redesenho dele cola na permanente recém-impressa,
        sem o branco antes. A limpeza dele volta pelo escritor
        arbitrado e cai no slot já vazio (sem escrever de novo).
        """
        if globals().get("_PADRAO") is not self:
            return
        modulo = globals().get("_nucleo_demora")
        limpar = getattr(modulo, "limpar_linha_viva", None)
        if callable(limpar):
            with contextlib.suppress(Exception):
                limpar()

    def _limpar_viva(self, dono: str | None = None, *, avancar: bool = False) -> None:
        self._limpar_slot(dono, avancar=avancar)

    def limpar_linha_viva(self, *, avancar: bool = False) -> bool:
        """Limpa a linha transitória antes de uma linha permanente.

        Sem isto, o print permanente (stdout) cola no fim da linha
        viva (stderr, sem ``\n``) e confirma as duas na mesma linha
        física. A espera continua registrada e redesenha no tick
        seguinte, abaixo da linha permanente: uma linha só, sempre,
        na mesma linha física, sem ``\n`` extra nem branco dentro
        do bloco. ``avancar=True`` só p/ quem vai desenhar o
        respiro entre blocos explicitamente.
        """
        return self._limpar_slot(avancar=avancar)

    def _escrever_permanente(self, linha: str) -> None:
        """Permanente arbitrada: substitui a viva na mesma linha."""
        self._limpar_slot()
        if self.config.etapa_ativa and self._tty() and not self.config.json_modo:
            # Etapa inline na tela (stdout, sem "\n"): apaga a linha
            # dela p/ a permanente não colar no fim do texto.
            self._escrever("\r\033[K")
            self.config.etapa_ativa = False
        self._escrever(linha + "\n")
        # Permanente na mesma linha do slot: conteúdo colado p/ a
        # próxima viva (branco exato fora de bloco, colada dentro).
        self._estado_tela = "demora_permanente"
        self._slot_dono = ""
        self._linha_viva = False

    def _escrever_do_nucleo(self, texto: str) -> None:
        """Saída do vigia do núcleo arbitrada pelo slot único.

        Transitória do núcleo só desenha se o slot está livre ou já
        é dele (espera local/etapa na tela têm prioridade -- é a
        mesma espera aninhada, não duas linhas). Permanente dele
        com espera local ativa é duplicata da permanente local e
        não sai; sem espera local, sai pela permanente arbitrada.
        """
        if not self.config.ativo or self.config.atalho or self.config.json_modo:
            return
        bruto = texto[1:] if texto.startswith("\n") else texto
        if bruto.startswith("\r"):
            corpo = bruto[1:]
            for sequencia in ("\033[K", "\033[2K"):
                if corpo.startswith(sequencia):
                    corpo = corpo[len(sequencia) :]
                    break
            if not corpo.strip():
                self._limpar_slot(dono="nucleo")
                return
            if not corpo.endswith("\n"):
                # Espera local de trabalho/etapa dona da linha. Só
                # espera do usuário (watch/login, sem permanente
                # própria) não suprime a espera real do núcleo.
                local_de_trabalho = any(
                    not r.aguardando_usuario for r in self._ativos.values()
                )
                if (self._slot_dono == "local" and local_de_trabalho) or (
                    self.config.etapa_ativa and local_de_trabalho
                ):
                    return
                if self._tty():
                    self._desenhar_viva(corpo, "nucleo")
                return
            bruto = corpo
        # Permanente do núcleo só é duplicata se há espera local de
        # trabalho capaz de emitir a dela; no watch (só espera do
        # usuário, sem permanente) a do núcleo é a única e sai.
        if bruto.strip() and not any(
            not r.aguardando_usuario for r in self._ativos.values()
        ):
            self._escrever_permanente(bruto.rstrip("\n"))

    def _linha_permanente(
        self,
        registro: _Registro,
        agora: float,
        *,
        rotulo: str = "",
        tipo: str = "permanente",
    ) -> None:
        registro.avisou = True
        evento = EventoDemora(
            tipo=tipo,
            operacao=registro.operacao,
            servico=registro.servico,
            item=registro.item,
            motivo=registro.motivo,
            decorrido_s=max(0.0, agora - registro.inicio),
            tentativa=registro.tentativa,
            total_tentativas=registro.total_tentativas,
            proxima_em_s=(
                max(0.0, registro.espera_ate - agora) if registro.espera_ate else None
            ),
        )
        self._emitir_evento(evento)
        if self.config.json_modo or self.config.atalho or not self.config.ativo:
            return
        texto = self._texto(
            registro, agora, estreita=self._largura() < _LARGURA_ESTREITA
        )
        if rotulo:
            texto = f"{rotulo}: {texto}"
        self._escrever_permanente(self._decorar(texto, permanente=True))

    def _postfix(self, registro: _Registro) -> str:
        if registro.ultimo_byte is None:
            return ""
        sem = self._agora() - registro.ultimo_byte
        if sem < self.config.limiar_viva:
            return ""
        texto = f"sem dados há {_duracao(sem)}"
        return texto if self._unicode() else _sem_acento(texto)

    # -- vigia ------------------------------------------------------------
    def tick(self, agora: float | None = None) -> None:
        """Redesenha o que venceu; barato e seguro de chamar sempre."""
        if not self.config.ativo or self.config.atalho:
            return
        instante = self._agora() if agora is None else float(agora)
        with self._trava:
            ativos = list(self._ativos.values())
        if not ativos:
            self._limpar_viva(dono="local")
            return
        limiar = (
            self.config.limiar_quiet if self.config.quiet else self.config.limiar_viva
        )
        permanente = (
            self.config.limiar_quiet
            if self.config.quiet
            else self.config.limiar_permanente
        )
        devidos: list[_Registro] = []
        for registro in ativos:
            # Bytes fluindo não é demora: a barra já é o progresso.
            if (
                registro.ultimo_byte is not None
                and instante - registro.ultimo_byte < self.config.limiar_viva
            ):
                continue
            decorrido = instante - registro.inicio
            conhecida = (
                registro.espera_total >= self.config.limiar_conhecida
                and registro.espera_ate is not None
                and instante < registro.espera_ate
            )
            if (conhecida and not self.config.quiet) or decorrido >= limiar:
                devidos.append(registro)
        # Permanente: aos 30 s (60 no quiet), depois <= 1/min -- um
        # aviso só para o grupo paralelo, com limite compartilhado.
        atrasados = [
            r
            for r in ativos
            if not r.aguardando_usuario
            and instante - r.inicio >= permanente
            and not (
                r.ultimo_byte is not None
                and instante - r.ultimo_byte < self.config.limiar_viva
            )
        ]
        if atrasados and (
            self._ultimo_permanente_em is None
            or instante - self._ultimo_permanente_em >= _INTERVALO_PERMANENTE_S
        ):
            self._ultimo_permanente_em = instante
            for registro in atrasados:
                registro.permanente_em = instante
                registro.agregado = len(atrasados) > 1
            mais_antiga = min(atrasados, key=lambda r: r.inicio)
            if len(atrasados) == 1:
                self._linha_permanente(mais_antiga, instante)
            else:
                self._linha_permanente(
                    mais_antiga,
                    instante,
                    rotulo=f"{len(atrasados)} esperas longas, mais antiga",
                )
        # Espera do usuário (login/watch/modo de fundo) não polui o
        # agregado: havendo espera de trabalho, é ela que a linha mostra.
        de_trabalho = [r for r in devidos if not r.aguardando_usuario]
        if de_trabalho:
            devidos = de_trabalho
        if not devidos:
            # Nada devido (bytes voltaram, espera conhecida acabou):
            # a viva local anterior some em vez de ficar velha.
            self._limpar_viva(dono="local")
            return
        if (
            not self.config.json_modo
            and self.config.etapa_ativa
            and not all(r.aguardando_usuario for r in devidos)
        ):
            # Etapa inline dona da linha: a genérica não disputa.
            # Espera do usuário (validade do login) ainda mostra e
            # JSON nunca perde o evento por causa da etapa.
            return
        if self._slot_dono == "nucleo" and all(r.aguardando_usuario for r in devidos):
            # Watch: a espera real do núcleo é dona da linha; a
            # genérica do modo não alterna com ela a cada tick.
            return
        if self.config.json_modo:
            # Evento só no canal de eventos, no máximo 1x/s no agregado.
            if instante - self._ultima_viva_em >= 1.0:
                self._ultima_viva_em = instante
                mais_antiga = min(devidos, key=lambda r: r.inicio)
                self._emitir_evento(
                    EventoDemora(
                        tipo="aviso",
                        operacao=mais_antiga.operacao,
                        servico=mais_antiga.servico,
                        item=mais_antiga.item,
                        motivo=mais_antiga.motivo,
                        decorrido_s=max(0.0, instante - mais_antiga.inicio),
                        tentativa=mais_antiga.tentativa,
                        total_tentativas=mais_antiga.total_tentativas,
                        proxima_em_s=(
                            max(0.0, mais_antiga.espera_ate - instante)
                            if mais_antiga.espera_ate is not None
                            else None
                        ),
                        esperas=len(devidos),
                    )
                )
            return
        if self.barra_ativa():
            return  # barra tqdm dona da linha; stall é o postfix dela
        if not self._tty():
            return  # pipe/log: só permanentes, sem transitória nem ANSI
        if instante - self._ultima_viva_em < 0.9 and self._linha_viva:
            return
        self._ultima_viva_em = instante
        estreita = self._largura() < _LARGURA_ESTREITA
        if len(devidos) == 1:
            texto = self._texto(devidos[0], instante, estreita=estreita)
            if not estreita:
                texto = f"Aguardando: {texto}"
        else:
            mais_antiga = min(devidos, key=lambda r: r.inicio)
            nome = mais_antiga.servico or mais_antiga.operacao
            decorrido_txt = _duracao(instante - mais_antiga.inicio)
            if estreita:
                texto = f"[*] {len(devidos)} esperas · {nome} há {decorrido_txt}"
            else:
                detalhe = self._texto(mais_antiga, instante, estreita=False)
                texto = f"Aguardando: {len(devidos)} esperas · mais antiga: {detalhe}"
        for registro in devidos:
            registro.avisou = True
        linha = self._decorar(texto, permanente=False)
        self._desenhar_viva(linha, "local")

    def _garantir_tarefa(self) -> None:
        """Uma tarefa do laço principal (sem thread nova) enquanto há espera."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        # Carência: quem arma (executor) registra a espera no worker
        # um instante depois; sem ela a tarefa via zero ativos e morria.
        self._armado_ate = time.monotonic() + 5.0
        if (
            self._tarefa is not None
            and not self._tarefa.done()
            and self._tarefa_loop is loop
        ):
            return
        self._tarefa_loop = loop
        tarefa = loop.create_task(self._vigiar_loop())
        self._tarefa = tarefa

        def _ao_encerrar(encerrada: asyncio.Task[None]) -> None:
            # Cancelada antes do primeiro passo, o corpo nem roda:
            # sem isto a viva ficava congelada/marcada p/ sempre.
            if self._tarefa is encerrada:
                self._tarefa = None
            if encerrada.cancelled():
                with contextlib.suppress(Exception):
                    self._limpar_viva()

        tarefa.add_done_callback(_ao_encerrar)

    async def _vigiar_loop(self) -> None:
        try:
            while True:
                with self._trava:
                    tem = bool(self._ativos)
                if not tem and time.monotonic() >= self._armado_ate:
                    return
                # Tick falhou: a vigia sobrevive, display não congela.
                with contextlib.suppress(Exception):
                    self.tick()
                await _SLEEP_REAL(min(1.0, max(0.05, self.config.limiar_viva)))
        except asyncio.CancelledError:
            # Timeout/cancelamento da vigia não deixa linha viva
            # congelada na tela nem slot preso: limpa a própria e
            # a próxima espera recria a tarefa (_garantir_tarefa).
            with contextlib.suppress(Exception):
                self._limpar_viva()
            return
        finally:
            if self._tarefa is asyncio.current_task():
                self._tarefa = None

    # -- esperas conhecidas -------------------------------------------------
    def dormir_sync(self, segundos: float, espera: EsperaDemora | None = None) -> None:
        """Dorme em fatias <= 1 s tickando (cooldown/retry/pausa síncronos)."""
        restante = max(0.0, float(segundos))
        if espera is not None:
            espera.atualizar(proxima_em=restante)
        while restante > 0:
            fatia = min(1.0, restante)
            time.sleep(fatia)
            restante -= fatia
            self.tick()

    async def dormir_async(
        self, segundos: float, espera: EsperaDemora | None = None
    ) -> None:
        restante = max(0.0, float(segundos))
        if espera is not None:
            espera.atualizar(proxima_em=restante)
        self._garantir_tarefa()
        while restante > 0:
            fatia = min(1.0, restante)
            await asyncio.sleep(fatia)
            restante -= fatia
            self.tick()

    # -- resumo -------------------------------------------------------------
    def resumo(self) -> list[str]:
        """Esperas >= 30 s agrupadas por serviço/motivo/total (resumo final)."""
        grupos: dict[tuple[str, str], list[float]] = {}
        for registro, duracao in zip(self._historico, self._duracoes, strict=False):
            chave = (registro.servico or registro.operacao, MOTIVOS[registro.motivo])
            grupos.setdefault(chave, []).append(duracao)
        linhas = []
        for (servico, motivo), duracoes in sorted(grupos.items()):
            vezes = f" · {len(duracoes)}x" if len(duracoes) > 1 else ""
            linhas.append(
                f"Espera longa: {servico} · {motivo} · total {_duracao(sum(duracoes))}{vezes}"
            )
        return linhas

    def emitir_resumo(self) -> list[str]:
        linhas = self.resumo()
        for linha in linhas:
            self._emitir_evento(
                EventoDemora("resumo", linha, "", "", "aguardando", 0.0)
            )
            if (
                not self.config.json_modo
                and not self.config.atalho
                and self.config.ativo
            ):
                self._escrever_permanente(self._decorar(linha, permanente=True))
        return linhas

    @contextlib.contextmanager
    def vigiar(self, operacao: str, **kwargs: Any) -> Iterator[EsperaDemora]:
        espera = self.iniciar(operacao, **kwargs)
        try:
            yield espera
        except BaseException:
            espera.concluir(falhou=True)
            raise
        else:
            espera.concluir()

    @contextlib.contextmanager
    def pausar(self) -> Iterator[None]:
        """Pausa o vigia enquanto o usuário responde a uma pergunta.

        Sem linha viva/permanente antes da resposta e sem contar o
        tempo de pensar como demora: ao sair, o início (e os prazos)
        das esperas ativas anda o tempo pausado, então o ``Aguardando``
        não dispara na hora em que a resposta chega. O estado
        anterior de ``ativo`` volta no fim, inclusive em Ctrl+C/EOF.
        """
        anterior = self.config.ativo
        inicio_pausa = self._agora()
        self.config.ativo = False
        self._limpar_viva()
        try:
            yield
        finally:
            pausa = max(0.0, self._agora() - inicio_pausa)
            if pausa:
                with self._trava:
                    for registro in self._ativos.values():
                        registro.inicio += pausa
                        for campo in ("espera_ate", "validade_ate", "prazo_ate"):
                            valor = getattr(registro, campo, None)
                            if valor is not None:
                                setattr(registro, campo, valor + pausa)
                        if registro.ultimo_byte is not None:
                            registro.ultimo_byte += pausa
            self.config.ativo = anterior

    @contextlib.asynccontextmanager
    async def vigiar_async(self, operacao: str, **kwargs: Any):
        espera = self.iniciar(operacao, **kwargs)
        self._garantir_tarefa()
        try:
            yield espera
        except BaseException:
            espera.concluir(falhou=True)
            raise
        else:
            espera.concluir()


# ---------------------------------------------------------------------------
# Vigia padrão do processo (o que o núcleo instrumenta por dentro)
# ---------------------------------------------------------------------------

_PADRAO: VigiaDemora | None = None
_TRAVA_PADRAO = threading.Lock()


def _config_do_ambiente() -> ConfigDemora:
    modo = (
        (os.environ.get("QOBUZ_DL_DEMORA") or os.environ.get("ULTRA_CORE_DEMORA", ""))
        .strip()
        .lower()
    )
    return ConfigDemora(
        ativo=modo not in {"off", "0", "nao", "não", "false"},
        quiet=modo == "quiet",
        json_modo=modo == "json",
    )


def vigia_padrao() -> VigiaDemora:
    global _PADRAO
    with _TRAVA_PADRAO:
        if _PADRAO is None:
            _PADRAO = VigiaDemora(_config_do_ambiente())
        return _PADRAO


def configurar_demora(**kwargs: Any) -> VigiaDemora:
    """Configura a superfície do vigia padrão (uma vez, no boot).

    Aceita os campos de :class:`ConfigDemora`: ``accent``, ``largura``,
    ``tty``, ``cor``, ``unicode``, ``quiet``, ``json_modo``, ``atalho``,
    ``ativo``, ``escrever``, ``eventos``. Devolve o vigia.
    """
    vigia = vigia_padrao()
    for chave, valor in kwargs.items():
        if not hasattr(vigia.config, chave):
            raise TypeError(f"configuração de demora desconhecida: {chave}")
        setattr(vigia.config, chave, valor)
    # Sincroniza o EFETIVO (ambiente QOBUZ_DL_DEMORA já calculado no
    # vigia local), não só os kwargs: o núcleo não lê essa variável
    # e off/quiet/atalho precisam valer nas esperas dele também.
    efetivo = {
        chave: getattr(vigia.config, chave)
        for chave in (
            "accent",
            "largura",
            "tty",
            "cor",
            "unicode",
            "quiet",
            "json_modo",
            "atalho",
            "ativo",
            "escrever",
            "eventos",
            "barra_ativa",
        )
        if hasattr(vigia.config, chave)
    }
    # TTY resolvido (a-Shell: stderr sem TTY, stdout/iOS valem) e
    # escritor arbitrado pelo slot único: o vigia do núcleo nunca
    # escreve direto no terminal disputando a linha com o local.
    efetivo["tty"] = vigia._tty()
    efetivo["escrever"] = vigia._escrever_do_nucleo
    _sincronizar_nucleo(efetivo)
    return vigia


def _sincronizar_nucleo(kwargs: dict[str, Any]) -> None:
    """Mesma superfície no vigia do núcleo (esperas instrumentadas nele)."""
    modulo = globals().get("_nucleo_demora")
    if modulo is None:
        return
    aceitos = {
        chave: valor
        for chave, valor in kwargs.items()
        if chave
        in {
            "accent",
            "largura",
            "tty",
            "cor",
            "unicode",
            "quiet",
            "json_modo",
            "atalho",
            "ativo",
            "escrever",
            "eventos",
            "barra_ativa",
        }
    }
    # Núcleo antigo sem barra_ativa no ConfigDemora rejeitaria a
    # sincronização inteira: só manda o que ele declara.
    if "barra_ativa" in aceitos:
        vigia_nucleo = getattr(modulo, "vigia_padrao", None)
        config_nucleo = (
            getattr(vigia_nucleo(), "config", None) if callable(vigia_nucleo) else None
        )
        if not hasattr(config_nucleo, "barra_ativa"):
            aceitos.pop("barra_ativa")
    if aceitos.get("ativo") is False:
        # Núcleo emite fechamento sem consultar ativo: sem callback.
        aceitos["eventos"] = None
    if aceitos:
        with contextlib.suppress(Exception):
            modulo.configurar_demora(**aceitos)


def reiniciar_demora_para_testes() -> None:
    global _PADRAO
    with _TRAVA_PADRAO:
        _PADRAO = None
    modulo = globals().get("_nucleo_demora")
    reiniciar = getattr(modulo, "reiniciar_demora_para_testes", None)
    if callable(reiniciar):
        with contextlib.suppress(Exception):
            reiniciar()


@contextlib.contextmanager
def pausar_demora() -> Iterator[None]:
    """Pausa o vigia local e o do núcleo (pergunta ao usuário).

    Ver :meth:`VigiaDemora.pausar`: nada de ``Aguardando`` antes da
    resposta nem contando o tempo de pensar depois dela.
    """
    vigia = vigia_padrao()
    anterior = vigia.config.ativo
    with vigia.pausar():
        configurar_demora(ativo=False)
        try:
            yield
        finally:
            configurar_demora(ativo=anterior)


def vigiar(operacao: str, **kwargs: Any):
    """Contexto síncrono no vigia padrão: ``with vigiar(...) as espera:``."""
    return vigia_padrao().vigiar(operacao, **kwargs)


def vigiar_async(operacao: str, **kwargs: Any):
    """Contexto assíncrono no vigia padrão (tarefa no laço principal)."""
    return vigia_padrao().vigiar_async(operacao, **kwargs)


def dormir_sync(segundos: float, espera: EsperaDemora | None = None) -> None:
    vigia_padrao().dormir_sync(segundos, espera)


async def dormir_async(segundos: float, espera: EsperaDemora | None = None) -> None:
    await vigia_padrao().dormir_async(segundos, espera)


def postfix_sem_dados(
    ultimo_byte_em: float | None, *, agora: float | None = None
) -> str:
    """Postfix da barra sem bytes há >= 5 s (``sem dados há Xs``) ou ``""``."""
    if ultimo_byte_em is None:
        return ""
    config = vigia_padrao().config
    if not config.ativo or config.atalho or config.json_modo:
        return ""  # desligado/Atalho/JSON: barra sem aviso de demora
    instante = time.monotonic() if agora is None else float(agora)
    sem = instante - float(ultimo_byte_em)
    limiar = config.limiar_quiet if config.quiet else LIMIAR_LINHA_VIVA_S
    if sem < limiar:
        return ""
    return f"sem dados há {_duracao(sem)}"


def formatar_espera(
    operacao: str,
    *,
    servico: str = "",
    item: str = "",
    motivo: str = "aguardando",
    decorrido: float = 0.0,
    tentativa: int | None = None,
    total_tentativas: int | None = None,
    proxima_em: float | None = None,
    largura: int = 80,
    unicode: bool = True,
) -> str:
    """Linha de espera pura (sem ANSI), para adaptadores e testes."""
    vigia = VigiaDemora(
        ConfigDemora(largura=largura, tty=False, cor=False, unicode=unicode)
    )
    registro = _Registro(
        operacao=_limpo(operacao) or "aguardando",
        servico=_limpo(servico, 40),
        item=_limpo(item),
        motivo=_motivo_codigo(motivo),
        inicio=0.0,
        tentativa=tentativa,
        total_tentativas=total_tentativas,
    )
    if proxima_em is not None:
        registro.espera_ate = float(decorrido) + float(proxima_em)
    texto = vigia._texto(
        registro, float(decorrido), estreita=largura < _LARGURA_ESTREITA
    )
    if largura >= _LARGURA_ESTREITA:
        texto = f"[*] Aguardando: {texto}"
    if not unicode:
        texto = _sem_acento(texto)
    return texto[:largura]


def tela_espera_atalho(
    servico: str = "",
    *,
    decorrido: float = 0.0,
    proxima_em: float | None = None,
    tentativa: int = 0,
    total_tentativas: int = 0,
) -> str:
    """Heartbeat do Atalho: texto puro, <= 32 caracteres, sem ANSI/JSON."""
    # Reserva local (núcleo 0.9.4 não tem ultra_core.atalho): texto
    # puro de no máximo 32 caracteres, como as telas do Atalho.
    if proxima_em is not None and proxima_em > 0:
        texto = f"Aguardando {_duracao(proxima_em)}"
    elif tentativa:
        total = f"/{total_tentativas}" if total_tentativas else ""
        nome = _limpo(servico, 18) or "Qobuz"
        texto = f"{nome}: tentativa {tentativa}{total}"
    else:
        nome = _limpo(servico, 24) or "Qobuz"
        texto = f"{nome}: aguardando"
        if decorrido >= LIMIAR_LINHA_VIVA_S:
            texto = f"{nome}: há {_duracao(decorrido)}"
    return texto[:32]


def limpar_linha_viva(*, avancar: bool = False) -> bool:
    """Limpa a linha viva do vigia padrão (antes de linha permanente)."""
    return vigia_padrao().limpar_linha_viva(avancar=avancar)


def tem_linha_viva() -> bool:
    """Slot transitório ocupado (local ou núcleo) neste instante."""
    return bool(vigia_padrao()._slot_dono)


def dono_linha_viva() -> str:
    """Quem ocupa o slot vivo (``demora``/``etapa``/``""``).

    A vigia de faixa aberta da UI cede o slot quando a demora já
    nomeia espera/motivo: uma linha viva só, nunca duas disputando
    a mesma linha física (contrato do núcleo #137).
    """
    vigia = vigia_padrao()
    if vigia._slot_dono in ("local", "nucleo"):
        return "demora"
    if vigia._slot_dono:
        return vigia._slot_dono
    return "etapa" if vigia.config.etapa_ativa else ""


def definir_etapa_ativa(ativa: bool) -> None:
    """Etapa inline da UI dona (ou não) da linha transitória única."""
    vigia = vigia_padrao()
    vigia.config.etapa_ativa = bool(ativa)
    if not ativa and vigia._slot_dono == "etapa":
        vigia._slot_dono = ""
        vigia._estado_tela = "slot_limpo"


def _repassar_nucleo(nome: str, *args: Any, **kwargs: Any) -> None:
    """Mesmo respiro/barra no vigia do núcleo, se ele declarar a API.

    Núcleo publicado antigo não tem ``sincronizar_respiro``/
    ``definir_barra_ativa``: ``getattr`` e a ponte local manda
    sozinha, sem depender de API que ainda não existe.
    """
    modulo = globals().get("_nucleo_demora")
    funcao = getattr(modulo, nome, None)
    if callable(funcao):
        with contextlib.suppress(Exception):
            funcao(*args, **kwargs)


def estado_linha_viva() -> str:
    """Estado da tela do vigia padrão (respiro da linha viva)."""
    return vigia_padrao().estado_linha_viva()


def branco_ja_impresso() -> bool:
    """Já há branco antes do próximo slot/permanente no vigia padrão?"""
    return vigia_padrao().branco_ja_impresso()


def registrar_saida_permanente(
    *, ultima_vazia: bool, parcial: bool = False, em_bloco: bool = False
) -> None:
    """Registra a última saída permanente (painel deixa 1 branco)."""
    vigia_padrao().registrar_saida_permanente(
        ultima_vazia=ultima_vazia, parcial=parcial, em_bloco=em_bloco
    )
    _repassar_nucleo(
        "registrar_saida_permanente",
        ultima_vazia=ultima_vazia,
        parcial=parcial,
        em_bloco=em_bloco,
    )


def sincronizar_respiro(
    *, branco_impresso: bool | None = None, em_bloco: bool | None = None
) -> bool:
    """Sincroniza painel->demora: viva só prefixa sem branco prévio."""
    resultado = vigia_padrao().sincronizar_respiro(
        branco_impresso=branco_impresso, em_bloco=em_bloco
    )
    _repassar_nucleo(
        "sincronizar_respiro", branco_impresso=branco_impresso, em_bloco=em_bloco
    )
    return resultado


def registrar_saida_externa(
    texto: object = "", *, fim: str = "\n", em_bloco: bool | None = None
) -> bool:
    """Registra texto impresso fora da demora no vigia padrão."""
    resultado = vigia_padrao().registrar_saida_externa(
        texto, fim=fim, em_bloco=em_bloco
    )
    _repassar_nucleo("registrar_saida_externa", texto, fim=fim, em_bloco=em_bloco)
    return resultado


def assumir_linha_viva(dono: str = "etapa", *, em_bloco: bool | None = None) -> str:
    """Ocupa o slot vivo do vigia padrão; devolve o prefixo."""
    return vigia_padrao().assumir_linha_viva(dono, em_bloco=em_bloco)


def reiniciar_linha_viva() -> None:
    """Esquece slot/estado da tela do vigia padrão."""
    vigia_padrao().reiniciar_linha_viva()
    _repassar_nucleo("reiniciar_linha_viva")


def barra_ativa() -> bool:
    """Barra tqdm visível: viva/step_inline suprimidos."""
    return vigia_padrao().barra_ativa()


def definir_barra_ativa(ativa: bool) -> bool:
    """Marca barra tqdm visível (ou não) no vigia padrão e no núcleo."""
    resultado = vigia_padrao().definir_barra_ativa(bool(ativa))
    _repassar_nucleo("definir_barra_ativa", bool(ativa))
    if not callable(
        getattr(globals().get("_nucleo_demora"), "definir_barra_ativa", None)
    ):
        # Núcleo sem a API: a config dele (se declarar o campo)
        # recebe o efetivo pela sincronização comum.
        _sincronizar_nucleo({"barra_ativa": resultado})
    return resultado


@contextlib.contextmanager
def marcar_barra_ativa(ativa: bool = True) -> Iterator[None]:
    """Barra tqdm visível durante o bloco (desmarca ao sair)."""
    if ativa:
        definir_barra_ativa(True)
    try:
        yield
    finally:
        if ativa:
            definir_barra_ativa(False)


def resumo_esperas() -> list[str]:
    """Linhas do resumo final do vigia padrão (esperas >= 30 s)."""
    return vigia_padrao().resumo()


# ---------------------------------------------------------------------------
# Ponte: núcleo com demora assume a API inteira (vigia único agregado)
# ---------------------------------------------------------------------------

try:
    import importlib as _importlib

    _nucleo_demora: Any = _importlib.import_module("ultra_core.demora")
    if not all(
        hasattr(_nucleo_demora, nome)
        for nome in ("configurar_demora", "vigiar", "vigiar_async", "vigia_padrao")
    ):
        _nucleo_demora = None
except ImportError:  # núcleo sem demora: só a reserva local
    _nucleo_demora = None

# O vigia do núcleo 0.10.0 não cumpre o contrato deste programa
# (quiet/resumo antes de 60 s, desligado ainda emite evento,
# postfix ignora desligado/quiet, tela do Atalho diferente,
# QOBUZ_DL_DEMORA não lido): a API pública segue a reserva local,
# que cumpre o desenho aprovado. O vigia do núcleo continua
# existindo para as esperas instrumentadas dentro dele (HTTP,
# MusicBrainz, travas) e recebe a mesma superfície em
# configurar_demora/reiniciar_demora_para_testes, para quiet/off/
# Atalho/JSON valerem também lá, sem aviso duplicado do mesmo item.
USANDO_NUCLEO = False
