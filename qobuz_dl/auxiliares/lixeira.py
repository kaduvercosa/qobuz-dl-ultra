"""Limpeza automática segura da lixeira do a-Shell/iOS (``.Trash``).

Ponte no desenho das outras (``plataforma``, ``demora``): se o
ultra-core instalado trouxer ``ultra_core.lixeira``, ele vence; com o
núcleo publicado 0.10.6 (pin ``>=0.10.6,<0.11``, ainda sem o módulo)
vale esta reserva local idêntica, por detecção de recurso -- instalar
com o núcleo publicado nunca quebra.

Regras (iguais nos três programas):

* só age em iOS/a-Shell detectado; fora disso é no-op;
* candidatos ``~/Documents/.Trash`` e ``~/.Trash`` deduplicados,
  validados (existe, diretório, não-symlink, nome ``.Trash``, pai
  resolvido confere); symlink interno nunca é seguido (apaga só o
  link) e a pasta ``.Trash`` nunca é apagada -- a unidade é a
  entrada de primeiro nível;
* apaga entradas mais velhas que a retenção; se o total passar do
  teto, apaga as mais antigas até caber; entrada com menos de 1 h
  (graça) nunca é apagada;
* automática no máximo 1x/24 h (marcador compartilhado
  ``~/Documents/.ultra-dl/.trash-auto-clean``), exceto com espaço
  livre < 2 GiB ou força (``doctor --fix``/``cleanup --apagar``);
* erro por entrada é coletado e nunca derruba o comando; falha ao
  gravar o marcador também não.
"""

from __future__ import annotations

import configparser
import importlib
import os
import shutil
import stat
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

try:  # núcleo novo com a fatia da lixeira: o import dele vence
    _nucleo: Any = importlib.import_module("ultra_core.lixeira")
except ImportError:  # núcleo publicado 0.10.6: reserva local abaixo
    _nucleo = None

TEM_LIXEIRA_NUCLEO = _nucleo is not None and hasattr(_nucleo, "limpar_lixeira")

GRACA_SEGUNDOS = 3600.0
THROTTLE_SEGUNDOS = 24 * 3600.0
ESPACO_LIVRE_MINIMO = 2 * 1024**3
RETENCAO_PADRAO_DIAS = 7
TETO_PADRAO_MB = 1024

__all__ = [
    "ESPACO_LIVRE_MINIMO",
    "GRACA_SEGUNDOS",
    "RETENCAO_PADRAO_DIAS",
    "TEM_LIXEIRA_NUCLEO",
    "TETO_PADRAO_MB",
    "THROTTLE_SEGUNDOS",
    "ResultadoLixeira",
    "candidatos_lixeira",
    "eh_ios",
    "formatar_bytes",
    "limpar_automatico",
    "limpar_lixeira",
    "linha_resumo",
    "resolver_config_lixeira",
    "validar_candidato",
]


@dataclass
class ResultadoLixeira:
    """O que a limpeza fez (ou faria, em simulação)."""

    aplicavel: bool = False
    automatica: bool = True
    retencao_dias: int = RETENCAO_PADRAO_DIAS
    teto_mb: int = TETO_PADRAO_MB
    total_bytes: int = 0
    itens: int = 0
    liberados_bytes: int = 0
    liberados_itens: int = 0
    liberaria_bytes: int = 0
    liberaria_itens: int = 0
    executou: bool = False
    simulacao: bool = False
    motivo: str = "fora_ios"
    erros: list[str] = field(default_factory=list)
    caminhos: list[str] = field(default_factory=list)

    def para_dict(self) -> dict[str, Any]:
        """Objeto ``trash`` do ``doctor --json``."""
        return {
            "aplicavel": self.aplicavel,
            "automatica": self.automatica,
            "retencao_dias": self.retencao_dias,
            "teto_mb": self.teto_mb,
            "total_bytes": self.total_bytes,
            "itens": self.itens,
            "liberados_bytes": self.liberados_bytes,
            "liberados_itens": self.liberados_itens,
            "liberaria_bytes": self.liberaria_bytes,
            "liberaria_itens": self.liberaria_itens,
            "executou": self.executou,
            "simulacao": self.simulacao,
            "motivo": self.motivo,
            "erros": list(self.erros),
            "caminhos": list(self.caminhos),
        }


def formatar_bytes(n: int) -> str:
    """Bytes em pt-BR: ``0 B``, ``1,5 KB``, ``13,0 GB``."""
    valor = float(max(int(n), 0))
    for unidade in ("B", "KB", "MB", "GB", "TB"):
        if valor < 1024 or unidade == "TB":
            if unidade == "B":
                return f"{int(valor)} B"
            return f"{valor:.1f}".replace(".", ",") + f" {unidade}"
        valor /= 1024
    return f"{valor:.1f}".replace(".", ",") + " TB"  # pragma: no cover


def eh_ios(
    *,
    casa: Optional[str] = None,
    sistema: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> bool:
    """iOS/a-Shell: dispositivo do núcleo, ``sys.platform`` ou container."""
    lar = os.path.expanduser("~") if casa is None else casa
    plataforma = sys.platform if sistema is None else sistema
    if plataforma == "ios" or "/Containers/Data/Application/" in lar:
        return True
    try:
        from qobuz_dl.auxiliares.plataforma import detectar_dispositivo

        return detectar_dispositivo(env, sistema, casa) == "ios"
    except Exception:
        return False


def candidatos_lixeira(casa: str) -> list[tuple[str, str]]:
    """``[(caminho, pai_esperado)]`` deduplicados, na ordem de preferência."""
    vistos: set[str] = set()
    saida: list[tuple[str, str]] = []
    for pai in (os.path.join(casa, "Documents"), casa):
        caminho = os.path.join(pai, ".Trash")
        chave = os.path.normpath(caminho)
        if chave in vistos:
            continue
        vistos.add(chave)
        saida.append((caminho, pai))
    return saida


def validar_candidato(caminho: str, pai_esperado: str) -> Optional[str]:
    """Caminho validado ou None: existe, diretório, não-symlink, ``.Trash``.

    O pai resolvido tem de conferir com o esperado resolvido: um
    ``.Trash`` que na verdade mora em outro lugar (link no caminho)
    é recusado inteiro, sem tocar em nada.
    """
    if os.path.basename(os.path.normpath(caminho)) != ".Trash":
        return None
    try:
        info = os.lstat(caminho)
    except OSError:
        return None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        return None
    pai_real = os.path.realpath(os.path.dirname(os.path.normpath(caminho)))
    if pai_real != os.path.realpath(pai_esperado):
        return None
    return caminho


def _tamanho_entrada(caminho: str, erros: list[str]) -> int:
    """Tamanho recursivo sem seguir symlink (link conta o próprio lstat)."""
    try:
        info = os.lstat(caminho)
    except OSError as exc:
        erros.append(f"{caminho}: {exc}")
        return 0
    if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
        return int(info.st_size)
    total = 0
    try:
        with os.scandir(caminho) as it:
            filhos = list(it)
    except OSError as exc:
        erros.append(f"{caminho}: {exc}")
        return 0
    for filho in filhos:
        total += _tamanho_entrada(filho.path, erros)
    return total


def _referencia_entrada(info: os.stat_result) -> float:
    """Quando a entrada chegou à lixeira (aproximação conservadora).

    Mover p/ a lixeira preserva o ``mtime`` do conteúdo, mas atualiza
    o ``ctime`` (mudança de inode no POSIX/iOS): arquivo antigo
    recém-descartado tem mtime velho e ctime novo. A referência é o
    mais recente dos dois, então a graça de 1 h conta da chegada,
    não da última edição do conteúdo.
    """
    return max(float(info.st_mtime), float(info.st_ctime))


@dataclass
class _Entrada:
    caminho: str
    mtime: float
    tamanho: int
    referencia: float = 0.0


def _listar(lixeiras: list[str], erros: list[str]) -> list[_Entrada]:
    entradas: list[_Entrada] = []
    for lixeira in lixeiras:
        try:
            with os.scandir(lixeira) as it:
                filhos = list(it)
        except OSError as exc:
            erros.append(f"{lixeira}: {exc}")
            continue
        for filho in filhos:
            try:
                info = os.lstat(filho.path)
            except OSError as exc:
                erros.append(f"{filho.path}: {exc}")
                continue
            entradas.append(
                _Entrada(
                    caminho=filho.path,
                    mtime=float(info.st_mtime),
                    tamanho=_tamanho_entrada(filho.path, erros),
                    referencia=_referencia_entrada(info),
                )
            )
    entradas.sort(key=lambda e: e.referencia)
    return entradas


def _apagar_entrada(entrada: _Entrada, lixeiras: list[str]) -> None:
    """Apaga uma entrada de primeiro nível; symlink interno: só o link."""
    pai = os.path.dirname(os.path.normpath(entrada.caminho))
    if pai not in [os.path.normpath(p) for p in lixeiras]:
        raise OSError(f"fora da lixeira validada: {entrada.caminho}")
    if os.path.basename(os.path.normpath(entrada.caminho)) == ".Trash":
        raise OSError("a pasta .Trash nunca é apagada")
    info = os.lstat(entrada.caminho)
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        os.unlink(entrada.caminho)
    else:
        # rmtree não segue symlink interno: link para pasta é
        # removido como link, o alvo fica intacto.
        shutil.rmtree(entrada.caminho)


def _marcador(casa: str) -> str:
    return os.path.join(casa, "Documents", ".ultra-dl", ".trash-auto-clean")


def _gravar_marcador(casa: str) -> None:
    try:
        caminho = _marcador(casa)
        os.makedirs(os.path.dirname(caminho), exist_ok=True)
        with open(caminho, "w", encoding="utf-8") as fh:
            fh.write(f"{time.time():.0f}\n")
    except OSError:
        pass  # falha ao gravar o marcador não quebra o comando


def _espaco_livre(casa: str) -> Optional[int]:
    for alvo in (os.path.join(casa, "Documents"), casa):
        try:
            return int(shutil.disk_usage(alvo).free)
        except OSError:
            continue
    return None


def resolver_config_lixeira(
    cfg: Optional[configparser.ConfigParser] = None,
    secao: str = "DEFAULT",
    *,
    env: Optional[Mapping[str, str]] = None,
) -> tuple[bool, int, int]:
    """``(automática, retenção_dias, teto_mb)`` do config + ambiente.

    Padrões: ligada, 7 dias (0-365), teto 1024 MB (0 = sem teto).
    Valor inválido cai no padrão (nunca derruba o comando);
    ``ULTRA_TRASH_AUTO_CLEAN=0/1`` sobrescreve a automática.
    """
    automatica, dias, teto = True, RETENCAO_PADRAO_DIAS, TETO_PADRAO_MB
    if cfg is not None:
        try:
            automatica = cfg.getboolean(secao, "trash_auto_clean", fallback=True)
        except (ValueError, configparser.Error):
            automatica = True
        try:
            dias = cfg.getint(secao, "trash_retention_days", fallback=dias)
        except (ValueError, configparser.Error):
            dias = RETENCAO_PADRAO_DIAS
        try:
            teto = cfg.getint(secao, "trash_max_size_mb", fallback=teto)
        except (ValueError, configparser.Error):
            teto = TETO_PADRAO_MB
    dias = min(max(int(dias), 0), 365)
    teto = max(int(teto), 0)
    ambiente = os.environ if env is None else env
    bruto = str(ambiente.get("ULTRA_TRASH_AUTO_CLEAN", "")).strip()
    if bruto in ("0", "1"):
        automatica = bruto == "1"
    return automatica, dias, teto


def limpar_lixeira(
    *,
    casa: Optional[str] = None,
    sistema: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    automatica: bool = True,
    retencao_dias: int = RETENCAO_PADRAO_DIAS,
    teto_mb: int = TETO_PADRAO_MB,
    forcar: bool = False,
    dry_run: bool = False,
    relatorio: bool = False,
    agora: Optional[float] = None,
    espaco_livre: Optional[int] = None,
) -> ResultadoLixeira:
    """Limpa (ou só relata) a lixeira; nunca levanta por entrada ruim.

    ``relatorio`` varre e calcula o que liberaria mesmo desligada ou
    em throttle (doctor/cleanup); sem ele, desligada/throttle é
    no-op barato no início do download. ``dry_run`` nunca apaga nem
    grava marcador.
    """
    if TEM_LIXEIRA_NUCLEO:
        return _nucleo.limpar_lixeira(
            casa=casa,
            sistema=sistema,
            env=env,
            automatica=automatica,
            retencao_dias=retencao_dias,
            teto_mb=teto_mb,
            forcar=forcar,
            dry_run=dry_run,
            relatorio=relatorio,
            agora=agora,
            espaco_livre=espaco_livre,
        )
    lar = os.path.expanduser("~") if casa is None else casa
    resultado = ResultadoLixeira(
        automatica=bool(automatica),
        retencao_dias=min(max(int(retencao_dias), 0), 365),
        teto_mb=max(int(teto_mb), 0),
        simulacao=bool(dry_run),
    )
    if not eh_ios(casa=lar, sistema=sistema, env=env):
        resultado.motivo = "fora_ios"
        return resultado
    resultado.aplicavel = True
    momento = time.time() if agora is None else float(agora)
    lixeiras = [
        validada
        for caminho, pai in candidatos_lixeira(lar)
        if (validada := validar_candidato(caminho, pai)) is not None
    ]
    resultado.caminhos = list(lixeiras)

    if not automatica and not forcar:
        resultado.motivo = "desligada"
        if not relatorio and not dry_run:
            return resultado
    elif not forcar and not dry_run:
        livre = _espaco_livre(lar) if espaco_livre is None else espaco_livre
        if livre is None or livre >= ESPACO_LIVRE_MINIMO:
            try:
                idade_marcador = momento - os.path.getmtime(_marcador(lar))
            except OSError:
                idade_marcador = None
            if idade_marcador is not None and idade_marcador < THROTTLE_SEGUNDOS:
                resultado.motivo = "throttle"
                if not relatorio:
                    return resultado
                # Relatório varre p/ mostrar tamanho/liberaria, sem apagar.
                dry_run = True
                resultado.simulacao = True

    entradas = _listar(lixeiras, resultado.erros)
    resultado.itens = len(entradas)
    resultado.total_bytes = sum(e.tamanho for e in entradas)

    corte_retencao = momento - resultado.retencao_dias * 86400.0
    teto_bytes = resultado.teto_mb * 1024 * 1024
    selecionadas: list[_Entrada] = []
    restantes: list[_Entrada] = []
    for entrada in entradas:  # mais antigas primeiro
        velha = entrada.mtime < corte_retencao
        graca = momento - entrada.referencia < GRACA_SEGUNDOS
        if velha and not graca:
            selecionadas.append(entrada)
        else:
            restantes.append(entrada)
    if teto_bytes > 0:
        total_restante = sum(e.tamanho for e in restantes)
        ainda: list[_Entrada] = []
        for entrada in restantes:  # mais antigas primeiro
            graca = momento - entrada.referencia < GRACA_SEGUNDOS
            if total_restante > teto_bytes and not graca:
                selecionadas.append(entrada)
                total_restante -= entrada.tamanho
            else:
                ainda.append(entrada)
        restantes = ainda
    resultado.liberaria_bytes = sum(e.tamanho for e in selecionadas)
    resultado.liberaria_itens = len(selecionadas)

    pode_apagar = not dry_run and (automatica or forcar)
    if not pode_apagar:
        if resultado.motivo == "fora_ios":
            resultado.motivo = "simulacao" if dry_run else "relatorio"
        return resultado

    resultado.executou = True
    resultado.motivo = "ok"
    for entrada in selecionadas:
        try:
            _apagar_entrada(entrada, lixeiras)
        except OSError as exc:
            resultado.erros.append(f"{entrada.caminho}: {exc}")
            continue
        resultado.liberados_bytes += entrada.tamanho
        resultado.liberados_itens += 1
    resultado.total_bytes -= resultado.liberados_bytes
    resultado.itens -= resultado.liberados_itens
    _gravar_marcador(lar)
    return resultado


def linha_resumo(resultado: ResultadoLixeira) -> str:
    """Linha humana concisa (só quando liberou algo)."""
    return (
        f"liberou {formatar_bytes(resultado.liberados_bytes)} "
        f"({resultado.liberados_itens} item(ns)); restam "
        f"{formatar_bytes(resultado.total_bytes)} em "
        f"{resultado.itens} item(ns)."
    )


def limpar_automatico(
    config_file: Optional[str] = None,
    *,
    forcar: bool = False,
    dry_run: bool = False,
    relatorio: bool = False,
    silencioso: bool = False,
    casa: Optional[str] = None,
    sistema: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> ResultadoLixeira:
    """Gatilho dos comandos: lê o config, limpa e avisa se liberou.

    Nunca levanta: qualquer falha vira resultado com erro coletado.
    ``silencioso`` (``--quiet``/``--json``/``--atalho``/
    ``progress_json``) suprime a linha humana; o retorno continua
    completo p/ quem precisa (doctor/cleanup).
    """
    cfg: Optional[configparser.ConfigParser] = None
    secao = "DEFAULT"
    erro_config = False
    if config_file and os.path.isfile(config_file):
        cfg = configparser.ConfigParser(interpolation=None)
        try:
            cfg.read(config_file, encoding="utf-8")
            secao = "qobuz" if cfg.has_section("qobuz") else "DEFAULT"
        except configparser.Error:
            cfg = None
            erro_config = True
    automatica, dias, teto = resolver_config_lixeira(cfg, secao, env=env)
    if erro_config:
        # INI ilegível pode esconder um trash_auto_clean=false:
        # sem ler a escolha, a automática não apaga (só força
        # explícita ou ULTRA_TRASH_AUTO_CLEAN=1 ligam).
        ambiente = os.environ if env is None else env
        if str(ambiente.get("ULTRA_TRASH_AUTO_CLEAN", "")).strip() != "1":
            automatica = False
    try:
        # Demora nunca silenciosa: a varredura/apagamento de uma
        # lixeira grande passa pelo vigia (linha viva aos 5 s).
        from qobuz_dl.auxiliares.demora import vigiar

        with vigiar("limpando a lixeira", motivo="processando"):
            resultado = limpar_lixeira(
                casa=casa,
                sistema=sistema,
                env=env,
                automatica=automatica,
                retencao_dias=dias,
                teto_mb=teto,
                forcar=forcar,
                dry_run=dry_run,
                relatorio=relatorio,
            )
    except Exception as exc:  # gatilho nunca derruba o comando
        resultado = ResultadoLixeira(
            automatica=automatica,
            retencao_dias=dias,
            teto_mb=teto,
            motivo="erro",
            erros=[str(exc)],
        )
    if resultado.liberados_bytes > 0 and not silencioso:
        try:
            from qobuz_dl import ui
            from qobuz_dl.ui.color import HIGHLIGHT, RESET

            ui.blank()
            ui.emit(f"{ui.c(HIGHLIGHT)}Lixeira:{ui.c(RESET)} {linha_resumo(resultado)}")
            ui.blank()
        except Exception:
            pass
    return resultado
