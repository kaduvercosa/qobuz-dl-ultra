"""Ponte cross-platform: adota ``ultra_core.plataforma`` (PR #34 do núcleo).

Este módulo delega ao núcleo quando ele tem as primitivas e usa uma
reserva local equivalente (mesmas assinaturas e regras) enquanto não
tem -- é o mesmo desenho da ponte de links. Duas exceções deliberadas
com o núcleo 0.9.3 publicado: ``ajustar_caminho_total`` e
``backup_config_sem_segredos`` ficam sempre na reserva local. O
``ajustar_caminho_total`` do núcleo entra em laço infinito com
componente multibyte com ponto (o corte forçado preserva a "extensão"
longa e o componente não encolhe), travando a suíte inteira; e o
``backup_sem_segredos`` do núcleo usa outro nome de arquivo
(``config-backup-<carimbo>.ini``) e outra redação, quebrando o
contrato daqui (``config.ini.backup.ini``, sufixo sem sobrescrever,
proxy/webhook/ntfy e continuação multilinha redigidos). Quando o
núcleo corrigir os dois, a delegação volta sem mudar chamador nenhum.

Regras adotadas (iguais ao núcleo): orçamento de caminho total no
Windows (260) e componente em 255 **bytes**, colisão
case-insensitive/NFC-NFD com sufixo `` (2)``, Termux com destino
``~/storage/shared/Download``, terminal UTF-8 + VT no Windows,
notificação só opt-in e SIGTERM/SIGINT com código 143/130.
"""

from __future__ import annotations

import contextlib
import importlib
import os
import re
import signal
import subprocess
import sys
import threading
import time
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from typing import Any

from qobuz_dl.auxiliares.marcador_explicito import (
    MARCADOR,
    sem_marcadores,
    stem_com_marcador,
    tem_marcador,
)

try:  # núcleo com a fatia cross-platform (pós-PR #34, ainda sem publicar)
    _nucleo: Any = importlib.import_module("ultra_core.plataforma")
except ImportError:  # núcleo publicado 0.9.2: reserva local abaixo
    _nucleo = None

TEM_PLATAFORMA_NUCLEO = _nucleo is not None

LIMITE_CAMINHO_WINDOWS = 260
LIMITE_COMPONENTE_BYTES = 255

_ROTULOS = {
    "ios": "iOS/a-Shell",
    "termux": "Android/Termux",
    "windows": "Windows",
    "macos": "macOS",
    "linux": "Linux",
    "outro": "este dispositivo",
}

__all__ = [
    "LIMITE_CAMINHO_WINDOWS",
    "LIMITE_COMPONENTE_BYTES",
    "TEM_PLATAFORMA_NUCLEO",
    "abrir_pasta",
    "ajustar_caminho_total",
    "ajustar_candidatos_faixa",
    "ajustar_nome_faixa",
    "backup_config_sem_segredos",
    "chave_colisao",
    "comando_abrir_pasta",
    "comando_notificacao",
    "detectar_dispositivo",
    "eh_windows",
    "entradas_pasta_cacheadas",
    "estado_terminal",
    "exemplos_hooks",
    "invalidar_cache_pasta",
    "limpar_cache_pastas",
    "mtime_assinatura_confiavel",
    "nomes_pasta_cacheados",
    "notificar",
    "pasta_downloads_padrao",
    "preparar_terminal",
    "resolver_colisao",
    "rotulo_dispositivo",
    "sinais_encerramento",
    "truncar_componente_bytes",
]


def eh_windows(sistema: str | None = None) -> bool:
    if _nucleo is not None:
        return bool(_nucleo.eh_windows(sistema))
    return (sys.platform if sistema is None else sistema).startswith("win")


def detectar_dispositivo(
    env: Mapping[str, str] | None = None,
    sistema: str | None = None,
    casa: str | None = None,
) -> str:
    """ios/termux/windows/macos/linux/outro (simulável por parâmetro)."""
    if _nucleo is not None:
        return str(_nucleo.detectar_dispositivo(env, sistema, casa))
    ambiente = os.environ if env is None else env
    plataforma = sys.platform if sistema is None else sistema
    lar = os.path.expanduser("~") if casa is None else casa
    if plataforma == "ios" or (
        plataforma == "darwin" and "/Containers/Data/Application/" in lar
    ):
        return "ios"
    if (
        plataforma == "android"
        or ambiente.get("TERMUX_VERSION")
        or "com.termux" in ambiente.get("PREFIX", "")
        or "com.termux" in lar
    ):
        return "termux"
    if plataforma.startswith("win"):
        return "windows"
    if plataforma == "darwin":
        return "macos"
    if plataforma.startswith("linux"):
        return "linux"
    return "outro"


def rotulo_dispositivo(dispositivo: str) -> str:
    if _nucleo is not None:
        return str(_nucleo.rotulo_dispositivo(dispositivo))
    return _ROTULOS.get(dispositivo, _ROTULOS["outro"])


def pasta_downloads_padrao(
    *,
    env: Mapping[str, str] | None = None,
    sistema: str | None = None,
    casa: str | None = None,
    dispositivo: str | None = None,
) -> str:
    """Destino padrão sugerido (não cria): Termux/iOS/Windows/macOS/Linux."""
    if _nucleo is not None:
        return str(
            _nucleo.pasta_downloads_padrao(
                env=env, sistema=sistema, casa=casa, dispositivo=dispositivo
            )
        )
    ambiente = os.environ if env is None else env
    aparelho = dispositivo or detectar_dispositivo(ambiente, sistema, casa)
    lar = casa or ambiente.get("HOME") or os.path.expanduser("~")
    if aparelho == "ios":
        return os.path.join(lar, "Documents")
    if aparelho == "termux":
        if os.path.isdir(os.path.join(lar, "storage")):
            return os.path.join(lar, "storage", "shared", "Download")
        return os.path.join(lar, "Downloads")
    if aparelho == "linux":
        xdg = ambiente.get("XDG_DOWNLOAD_DIR", "").strip()
        if xdg:
            return os.path.expanduser(xdg.replace("$HOME", lar))
    return os.path.join(lar, "Downloads")


def _bytes(texto: str) -> int:
    return len(texto.encode("utf-8"))


def _unidades_utf16(texto: str) -> int:
    """Comprimento em unidades UTF-16, como o Windows mede caminhos.

    ``len`` conta pontos de código: o marcador 🅴 (e qualquer
    caractere astral) é 1 em Python e 2 no orçamento de 260 do
    Windows -- medir com ``len`` deixava o caminho 1 unidade acima
    do teto mesmo depois do corte.
    """
    return len(str(texto).encode("utf-16-le", "surrogatepass")) // 2


def _cortar_bytes(texto: str, limite: int) -> str:
    if limite <= 0:
        return ""
    cortado = texto.encode("utf-8")[:limite].decode("utf-8", errors="ignore")
    while cortado and unicodedata.combining(cortado[-1]):
        cortado = cortado[:-1]
    return cortado.rstrip(" .")


def truncar_componente_bytes(nome: str, limite: int = LIMITE_COMPONENTE_BYTES) -> str:
    """Componente em ``limite`` bytes UTF-8, extensão e fim preservados."""
    if _nucleo is not None:
        return str(_nucleo.truncar_componente_bytes(nome, limite))
    texto = unicodedata.normalize("NFC", str(nome))
    if _bytes(texto) <= limite:
        return texto
    raiz, ext = os.path.splitext(texto)
    if not ext or _bytes(ext) > 16 or raiz in ("", "."):
        raiz, ext = texto, ""
    orcamento = limite - _bytes(ext) - 3
    if orcamento < 8:
        return _cortar_bytes(texto, limite) or "_"
    inicio = _cortar_bytes(raiz, (orcamento * 2) // 3)
    resto = orcamento - _bytes(inicio)
    fim = (
        raiz.encode("utf-8")[-resto:].decode("utf-8", errors="ignore").lstrip(" .")
        if resto > 0
        else ""
    )
    while fim and unicodedata.combining(fim[0]):
        fim = fim[1:]
    resultado = f"{inicio}...{fim}{ext}" if fim else f"{inicio}...{ext}"
    return (
        resultado if _bytes(resultado) <= limite else _cortar_bytes(resultado, limite)
    )


def chave_colisao(caminho: str) -> str:
    """NFC + casefold: NFC/NFD/caixa trocada são o mesmo arquivo."""
    if _nucleo is not None:
        return str(_nucleo.chave_colisao(caminho))
    texto = unicodedata.normalize("NFC", str(caminho)).replace("\\", "/")
    return "/".join(parte.casefold() for parte in texto.split("/"))


# ---------------------------------------------------------------------------
# Cache de listagem de pasta (raiz de downloads / pasta do artista)
#
# Renderizar o formato da pasta relistava a raiz a cada chamada e a
# resolução do destino relistava a pasta do artista 4× por álbum (uma
# por sufixo de homônimo), com um ``isdir`` por nome. A listagem fica em
# cache por caminho, validada pela ASSINATURA da pasta (inode + mtime_ns
# + tamanho): criar/apagar/renomear entrada muda a assinatura e a
# próxima leitura relista. Quem cria/renomeia pasta neste processo pode
# invalidar explicitamente (``invalidar_cache_pasta``). A assinatura é
# conferida antes E depois do ``scandir``: se a pasta mudou no meio da
# listagem, o resultado não entra no cache.
#
# Assinatura RECENTE não é confiável ("racily clean", como no git): o
# relógio do Windows avança em tiques de ~16 ms e o FAT grava mtime com
# granularidade de 2 s, então criar uma entrada logo depois de listar
# pode deixar o mtime idêntico e o cache devolveria a listagem velha
# (foi o que quebrou o CI Windows do PR #99). Enquanto o mtime da pasta
# tiver menos de 2 s, a listagem é refeita; passado isso, qualquer
# mudança nova carimba um mtime necessariamente diferente. Pasta de
# downloads/artista antiga (o caso comum) continua com 1 listagem só.
# ---------------------------------------------------------------------------

_JANELA_MTIME_NS = 2_000_000_000


def mtime_assinatura_confiavel(mtime_ns: int, agora_ns: int | None = None) -> bool:
    """True se um mtime já é velho o bastante para validar um cache.

    Mtime recente (ou no futuro, relógio torto) pode se repetir numa
    mudança feita logo em seguida em sistema de arquivos de mtime
    grosseiro; nesse caso quem chama relê em vez de confiar.
    """
    agora = time.time_ns() if agora_ns is None else agora_ns
    return agora - mtime_ns >= _JANELA_MTIME_NS


_CACHE_PASTAS_MAX = 128
_cache_pastas: dict[str, tuple[tuple[int, int, int], tuple[tuple[str, bool], ...]]] = {}
_cache_pastas_trava = threading.Lock()


def _assinatura_pasta(pasta: str) -> tuple[int, int, int] | None:
    try:
        st = os.stat(pasta)
    except OSError:
        return None
    return (st.st_ino, st.st_mtime_ns, st.st_size)


def entradas_pasta_cacheadas(
    pasta: str | os.PathLike[str],
) -> tuple[tuple[str, bool], ...] | None:
    """``((nome, é_pasta), ...)`` da pasta, ou None se ela não é legível.

    ``é_pasta`` segue link simbólico, como ``os.path.isdir`` fazia.
    A ordem é a do ``scandir`` (a mesma família de ordem do
    ``os.listdir``); quem precisa de ordem estável ordena.
    """
    caminho = os.fspath(pasta)
    chave = os.path.normcase(os.path.abspath(caminho))
    assinatura = _assinatura_pasta(caminho)
    if assinatura is None:
        with _cache_pastas_trava:
            _cache_pastas.pop(chave, None)
        return None
    with _cache_pastas_trava:
        guardado = _cache_pastas.get(chave)
        if (
            guardado is not None
            and guardado[0] == assinatura
            and mtime_assinatura_confiavel(assinatura[1])
        ):
            # Recência: move para o fim (despejo do mais antigo).
            _cache_pastas[chave] = _cache_pastas.pop(chave)
            return guardado[1]
    try:
        with os.scandir(caminho) as iterador:
            entradas = tuple((entrada.name, _eh_pasta(entrada)) for entrada in iterador)
    except OSError:
        return None
    if _assinatura_pasta(caminho) == assinatura:
        with _cache_pastas_trava:
            _cache_pastas[chave] = (assinatura, entradas)
            while len(_cache_pastas) > _CACHE_PASTAS_MAX:
                _cache_pastas.pop(next(iter(_cache_pastas)))
    return entradas


def _eh_pasta(entrada: os.DirEntry[str]) -> bool:
    try:
        return entrada.is_dir(follow_symlinks=True)
    except OSError:
        return False


def nomes_pasta_cacheados(
    pasta: str | os.PathLike[str],
) -> tuple[str, ...] | None:
    """Só os nomes da pasta (cacheada), ou None se ela não é legível."""
    entradas = entradas_pasta_cacheadas(pasta)
    if entradas is None:
        return None
    return tuple(nome for nome, _pasta in entradas)


def invalidar_cache_pasta(*pastas: str | os.PathLike[str]) -> None:
    """Esquece a listagem destas pastas (criou/renomeou/apagou entrada)."""
    with _cache_pastas_trava:
        for pasta in pastas:
            if pasta:
                chave = os.path.normcase(os.path.abspath(os.fspath(pasta)))
                _cache_pastas.pop(chave, None)


def limpar_cache_pastas() -> None:
    """Esvazia o cache de listagens (testes e troca de raiz)."""
    with _cache_pastas_trava:
        _cache_pastas.clear()


def resolver_colisao(caminho: str, existentes: Iterable[str] | None = None) -> str:
    """Caminho livre de colisão, com `` (2)``/`` (3)`` sem apagar nada."""
    if _nucleo is not None:
        return str(_nucleo.resolver_colisao(caminho, existentes))
    destino = unicodedata.normalize("NFC", str(caminho))
    if existentes is None:
        pasta = os.path.dirname(os.path.abspath(destino))
        nomes = nomes_pasta_cacheados(pasta) or ()
        ocupados = {chave_colisao(os.path.join(pasta, nome)) for nome in nomes}
        alvo = chave_colisao(os.path.abspath(destino))
    else:
        lista = list(existentes)
        ocupados = {chave_colisao(item) for item in lista}
        ocupados |= {chave_colisao(os.path.basename(item)) for item in lista}
        alvo = chave_colisao(destino)
        if chave_colisao(os.path.basename(destino)) in ocupados:
            alvo = chave_colisao(os.path.basename(destino))
    if alvo not in ocupados:
        return destino
    raiz, ext = os.path.splitext(destino)
    for numero in range(2, 1000):
        candidato = f"{raiz} ({numero}){ext}"
        chaves = {chave_colisao(candidato), chave_colisao(os.path.basename(candidato))}
        if not chaves & ocupados:
            return candidato
    return f"{raiz} (copia){ext}"


def ajustar_caminho_total(
    base: str,
    relativo: str,
    *,
    limite_total: int | None = None,
    sistema: str | None = None,
    limite_componente: int = LIMITE_COMPONENTE_BYTES,
) -> str:
    """``base/relativo`` no orçamento: componente em bytes; total 260 no Windows.

    Base sozinha longa demais é ``ValueError`` claro -- nunca truncar a
    base e baixar em outra pasta em silêncio.
    """
    # Sem delegar ao núcleo 0.9.3: lá o corte forçado multibyte não
    # garante progresso e o laço abaixo vira infinito (ver topo do
    # módulo). A reserva local força redução estrita em caracteres.
    win = eh_windows(sistema)
    teto = (
        limite_total
        if limite_total is not None
        else (LIMITE_CAMINHO_WINDOWS if win else None)
    )
    base_limpa = str(base).rstrip("/\\") or str(base)
    partes = [
        truncar_componente_bytes(parte, limite_componente)
        for parte in str(relativo).replace("\\", "/").split("/")
        if parte not in ("", ".")
    ]
    if not partes:
        return base_limpa
    separador = "\\" if win else os.path.sep

    def montar() -> str:
        return separador.join([base_limpa, *partes])

    if teto is None:
        return montar()
    # Windows mede o caminho em unidades UTF-16 (🅴 vale 2); limite
    # explícito fora do Windows continua em caracteres.
    medida = _unidades_utf16 if win else len
    if medida(base_limpa) + 1 + len(partes) > teto:
        raise ValueError(
            f"pasta base longa demais para o limite de {teto} caracteres: "
            f"{base_limpa!r}; escolha uma pasta mais curta"
        )
    while medida(montar()) > teto:
        indice = max(range(len(partes)), key=lambda i: medida(partes[i]))
        atual = partes[indice]
        if medida(atual) <= 8:
            raise ValueError(f"caminho não cabe em {teto} caracteres: {montar()!r}")
        excesso = medida(montar()) - teto
        novo = truncar_componente_bytes(atual, max(8, _bytes(atual) - excesso))
        if medida(novo) >= medida(atual):
            # Corte em bytes pode não encolher na medida (multibyte/
            # astral): força redução estrita, sem tratar sufixo de
            # pasta como extensão. Sem progresso possível, erro claro --
            # nunca laço infinito recalculando o mesmo caminho.
            corte = max(1, len(atual) - excesso - 3)
            novo = f"{atual[:corte]}..."
            if medida(novo) >= medida(atual):
                novo = atual[: max(1, len(atual) - excesso)]
            while novo and medida(novo) >= medida(atual):
                novo = novo[:-1]
        if not novo or medida(novo) >= medida(atual):
            raise ValueError(f"caminho não cabe em {teto} caracteres: {montar()!r}")
        partes[indice] = novo
    return montar()


def ajustar_nome_faixa(
    pasta: str,
    relativo: str,
    *,
    track_id: str = "",
    sistema: str | None = None,
) -> str:
    """Caminho da faixa no orçamento Windows, sem perder extensão nem identidade.

    Fora do Windows devolve ``pasta/relativo`` como veio. No Windows,
    se o total passa de 260, encurta só o nome base preservando a
    extensão de áudio e acrescenta ``[id]`` estável da faixa: dois
    títulos que só diferem no meio não colidem no mesmo arquivo. O
    marcador 🅴 final de faixa explícita é reservado no orçamento e
    recolocado depois do ``[id]`` (``... [id] 🅴.flac``), nunca
    cortado nem deixado no meio do nome.
    """
    # Marcador sempre como último token do stem, mesmo fora do
    # Windows e mesmo cabendo: legado ``X 🅴 (Álbum) [123].flac``
    # sai ``X (Álbum) [123] 🅴.flac``; sem marcador, nome intacto.
    subpasta, nome = os.path.split(relativo)
    raiz, ext = os.path.splitext(nome)
    explicita = tem_marcador(raiz)
    if explicita:
        relativo = os.path.join(subpasta, stem_com_marcador(raiz, True) + ext)
        raiz, ext = os.path.splitext(os.path.basename(relativo))
    destino = os.path.join(pasta, relativo)
    # Orçamento em unidades UTF-16: 🅴 vale 2, não 1 (ver
    # ``_unidades_utf16``) -- na fronteira, ``len`` aprovava caminho
    # que o Windows recusa.
    if not eh_windows(sistema) or _unidades_utf16(destino) <= LIMITE_CAMINHO_WINDOWS:
        return destino
    # Subpasta relativa (disco) fica intacta: só o nome do arquivo
    # encurta, com a subpasta contada no orçamento.
    raiz_base = sem_marcadores(raiz) if explicita else raiz
    sufixo_marcador = f" {MARCADOR}" if explicita else ""
    # Sufixo de colisão `` (2)``/`` (10)`` é identidade do candidato
    # alternativo: reservado no orçamento como o [id]/marcador --
    # cortá-lo fazia toda alternativa virar o mesmo nome ocupado e
    # o resolvedor de colisão girar sem fim na pasta longa.
    _colisao = re.search(r"^(.*)( \(\d+\))$", raiz_base)
    sufixo_colisao = ""
    if _colisao and _colisao.group(1).strip():
        raiz_base = _colisao.group(1)
        sufixo_colisao = _colisao.group(2)
    # Candidato já traz o ``[id]`` no stem (playlist/retomada):
    # ele é identidade reservada fora do trecho truncável, nunca
    # cortado -- cortar apagava o que distingue homônimas.
    sufixo_id = ""
    if track_id:
        _marca_id = f"[{track_id}]"
        if raiz_base.rstrip().endswith(_marca_id):
            raiz_base = raiz_base.rstrip()[: -len(_marca_id)].rstrip()
            sufixo_id = f" {_marca_id}"
        elif _marca_id not in raiz_base:
            sufixo_id = f" {_marca_id}"
    prefixo = os.path.join(pasta, subpasta) if subpasta else pasta

    def orcamento_para(sufixo: str) -> int:
        return (
            LIMITE_CAMINHO_WINDOWS
            - _unidades_utf16(prefixo)
            - 1
            - _unidades_utf16(ext)
            - _unidades_utf16(sufixo)
            - _unidades_utf16(sufixo_colisao)
            - _unidades_utf16(sufixo_marcador)
        )

    orcamento = orcamento_para(sufixo_id)
    if orcamento < 1 and sufixo_id:
        # Extensão manda mais que o [id] inteiro, mas identidade não
        # pode sumir (duas faixas colidiriam): sufixo curto estável
        # derivado do id + título.
        import hashlib

        curto = hashlib.sha256(f"{track_id}:{raiz_base}".encode()).hexdigest()[:6]
        sufixo_id = f" [{curto}]"
        orcamento = orcamento_para(sufixo_id)
        if orcamento < 1:
            sufixo_id = f"[{curto}]"
            orcamento = orcamento_para(sufixo_id)
        if orcamento < 1:
            # Só a identidade cabe: nome é o hash curto + extensão.
            destino_curto = os.path.join(
                prefixo, f"{curto}{sufixo_colisao}{sufixo_marcador}{ext}"
            )
            if _unidades_utf16(destino_curto) <= LIMITE_CAMINHO_WINDOWS:
                return destino_curto
            if orcamento_para("") >= 1:
                # Nem o hash cabe, mas um nome curto sem identidade
                # cabe (colisão é resolvida pelo candidato (2)):
                # melhor baixar encurtado que recusar na fronteira
                # em que só o marcador estourava o teto.
                sufixo_id = ""
                orcamento = orcamento_para("")
            else:
                raise ValueError(
                    f"pasta longa demais para o limite de {LIMITE_CAMINHO_WINDOWS} "
                    f"caracteres: {pasta!r}; escolha uma pasta mais curta"
                )
    if orcamento < 1:
        raise ValueError(
            f"pasta longa demais para o limite de {LIMITE_CAMINHO_WINDOWS} "
            f"caracteres: {pasta!r}; escolha uma pasta mais curta"
        )
    base = truncar_componente_bytes(raiz_base, orcamento)
    while _unidades_utf16(base) > orcamento:
        base = base[:-1].rstrip(" .") or base[:-1]
    return os.path.join(
        prefixo, f"{base}{sufixo_id}{sufixo_colisao}{sufixo_marcador}{ext}"
    )


def ajustar_candidatos_faixa(
    pasta: str,
    relativos: Iterable[str],
    *,
    track_id: str = "",
    sistema: str | None = None,
) -> list[str]:
    """Todos os candidatos no orçamento Windows, sem duplicata.

    Playlist em pasta única gera candidatos (simples, com álbum, com
    álbum+ID): ajustar só o primeiro e usar os demais crus deixava o
    marcador 🅴 empurrar o candidato escolhido p/ além dos 260.
    Cada candidato passa pelo mesmo ajuste e duplicatas que o corte
    produz (caixa/NFC dobradas) saem, preservando a ordem -- o
    primeiro continua o mais simples que cabe.
    """
    ajustados: list[str] = []
    vistos: set[str] = set()
    for relativo in relativos:
        caminho = ajustar_nome_faixa(
            pasta, relativo, track_id=track_id, sistema=sistema
        )
        chave = unicodedata.normalize(
            "NFC", os.path.normcase(os.path.abspath(caminho))
        ).casefold()
        if chave not in vistos:
            vistos.add(chave)
            ajustados.append(caminho)
    return ajustados


def _habilitar_vt_windows() -> bool:
    try:
        import ctypes

        # ``ctypes.windll`` só existe no Windows: acesso dinâmico
        # (getattr) tipa em qualquer plataforma, sem ignore.
        windll = getattr(ctypes, "windll", None)
        if windll is None:
            return False
        kernel32 = windll.kernel32
        for handle_id in (-11, -12):
            handle = kernel32.GetStdHandle(handle_id)
            modo = ctypes.c_ulong()
            if kernel32.GetConsoleMode(handle, ctypes.byref(modo)):
                kernel32.SetConsoleMode(handle, modo.value | 0x0004)
        return True
    except Exception:  # sem console: cor degrada, nunca quebra
        return False


def preparar_terminal(
    *,
    sistema: str | None = None,
    fluxos: Sequence[Any] | None = None,
    habilitar_vt: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """UTF-8 (``errors="replace"``) nos fluxos + VT no Windows. Idempotente."""
    if _nucleo is not None:
        return dict(
            _nucleo.preparar_terminal(
                sistema=sistema, fluxos=fluxos, habilitar_vt=habilitar_vt
            )
        )
    win = eh_windows(sistema)
    vt = (habilitar_vt or _habilitar_vt_windows)() if win else False
    utf8 = True
    for fluxo in fluxos if fluxos is not None else (sys.stdout, sys.stderr):
        reconfigurar = getattr(fluxo, "reconfigure", None)
        if reconfigurar is None:
            continue
        try:
            reconfigurar(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            utf8 = False
    return {"windows": win, "vt": vt, "utf8": utf8}


def estado_terminal(
    *,
    env: Mapping[str, str] | None = None,
    sistema: str | None = None,
    fluxo: Any = None,
) -> dict[str, Any]:
    """Estado do terminal para o doctor (sem tocar em nada)."""
    if _nucleo is not None:
        return dict(_nucleo.estado_terminal(env=env, sistema=sistema, fluxo=fluxo))
    ambiente = os.environ if env is None else env
    saida = sys.stdout if fluxo is None else fluxo
    encoding = str(getattr(saida, "encoding", "") or "")
    return {
        "tty": bool(getattr(saida, "isatty", lambda: False)()),
        "encoding": encoding,
        "utf8": encoding.lower().replace("-", "") == "utf8",
        "no_color": "NO_COLOR" in ambiente,
        "term": ambiente.get("TERM", ""),
        "vt": bool(
            ambiente.get("WT_SESSION")
            or ambiente.get("ANSICON")
            or ambiente.get("TERM_PROGRAM")
            or not eh_windows(sistema)
        ),
    }


def comando_notificacao(
    titulo: str,
    mensagem: str,
    *,
    dispositivo: str | None = None,
    env: Mapping[str, str] | None = None,
    sistema: str | None = None,
    casa: str | None = None,
) -> list[str] | None:
    if _nucleo is not None:
        comando = _nucleo.comando_notificacao(
            titulo,
            mensagem,
            dispositivo=dispositivo,
            env=env,
            sistema=sistema,
            casa=casa,
        )
        return list(comando) if comando else None
    aparelho = dispositivo or detectar_dispositivo(env, sistema, casa)
    if aparelho == "termux":
        return ["termux-notification", "--title", titulo, "--content", mensagem]
    if aparelho == "macos":
        seguro = mensagem.replace('"', "'")
        titulo_seguro = titulo.replace('"', "'")
        return [
            "osascript",
            "-e",
            f'display notification "{seguro}" with title "{titulo_seguro}"',
        ]
    if aparelho == "linux":
        return ["notify-send", titulo, mensagem]
    if aparelho == "windows":
        titulo_ps = titulo.replace("'", "''")
        mensagem_ps = mensagem.replace("'", "''")
        script = (
            "[Windows.UI.Notifications.ToastNotificationManager, "
            "Windows.UI.Notifications, ContentType = WindowsRuntime] > $null; "
            "$xml = [Windows.UI.Notifications.ToastNotificationManager]::"
            "GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::"
            "ToastText02); $textos = $xml.GetElementsByTagName('text'); "
            f"$textos.Item(0).AppendChild($xml.CreateTextNode('{titulo_ps}')) "
            "> $null; "
            f"$textos.Item(1).AppendChild($xml.CreateTextNode('{mensagem_ps}')) "
            "> $null; [Windows.UI.Notifications.ToastNotificationManager]::"
            "CreateToastNotifier('qobuz-dl-ultra').Show([Windows.UI."
            "Notifications.ToastNotification]::new($xml))"
        )
        return ["powershell", "-NoProfile", "-Command", script]
    return None


def notificar(
    titulo: str,
    mensagem: str,
    *,
    habilitado: bool = False,
    dispositivo: str | None = None,
    env: Mapping[str, str] | None = None,
    runner: Callable[..., Any] | None = None,
) -> bool:
    """Notifica **só** com opt-in explícito; falha nunca levanta."""
    if not habilitado:
        return False
    if _nucleo is not None:
        return bool(
            _nucleo.notificar(
                titulo,
                mensagem,
                habilitado=habilitado,
                dispositivo=dispositivo,
                env=env,
                runner=runner,
            )
        )
    comando = comando_notificacao(titulo, mensagem, dispositivo=dispositivo, env=env)
    if comando is None:
        return False
    try:
        resultado = (runner or subprocess.run)(
            comando,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return getattr(resultado, "returncode", 1) == 0


@contextlib.contextmanager
def sinais_encerramento(
    callback: Callable[[int], None],
    *,
    sinais: Sequence[int] | None = None,
) -> Iterator[None]:
    """SIGTERM/SIGINT chamam ``callback(sinal)``; fora da thread principal, no-op.

    Sinal repetido na lista entra uma vez só: na segunda instalação o
    "anterior" seria o próprio handler daqui e a restauração o deixaria
    instalado para sempre.
    """
    alvos = (
        list(dict.fromkeys(sinais))
        if sinais is not None
        else [signal.SIGTERM, signal.SIGINT]
    )
    if _nucleo is not None:
        with _nucleo.sinais_encerramento(callback, sinais=alvos):
            yield
        return
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    anteriores: dict[int, Any] = {}

    def _handler(numero: int, _frame: Any) -> None:
        callback(numero)

    try:
        for numero in alvos:
            with contextlib.suppress(OSError, ValueError, AttributeError):
                anteriores[numero] = signal.signal(numero, _handler)
        yield
    finally:
        for numero, anterior in anteriores.items():
            with contextlib.suppress(OSError, ValueError):
                if signal.getsignal(numero) is _handler and anterior is not None:
                    signal.signal(numero, anterior)


def exemplos_hooks() -> str:
    """Exemplos de hook por shell; caminho vai por variável, nunca interpolado."""
    if _nucleo is not None:
        return str(_nucleo.exemplos_hooks())
    return "\n".join(
        [
            "Hooks são comandos seus rodados ao fim de cada lançamento; o",
            "programa passa os dados por variáveis de ambiente (QOBUZ_DL_*)",
            "e pelo stdin, nunca interpolados na linha de comando.",
            "",
            "PowerShell (Windows):",
            "  qobuz-dl dl <url> --on-finish 'powershell -NoProfile -Command "
            '"Add-Content $HOME\\qobuz.log $env:QOBUZ_DL_PASTA"\'',
            "",
            "CMD (Windows):",
            '  qobuz-dl dl <url> --on-finish "cmd /c echo %QOBUZ_DL_PASTA% '
            '>> %USERPROFILE%\\qobuz.log"',
            "",
            "bash/zsh (macOS/Linux):",
            '  qobuz-dl dl <url> --on-finish \'printf "%s\\n" '
            '"$QOBUZ_DL_PASTA" >> ~/qobuz.log\'',
            "",
            "Termux (Android, com Termux:API):",
            "  qobuz-dl dl <url> --on-finish 'termux-notification "
            '--title qobuz-dl --content "$QOBUZ_DL_PASTA"\'',
            "",
            "Caminho com espaço/aspas vai só na variável: hook que cola o",
            "caminho no texto do comando quebra no primeiro álbum com aspa.",
        ]
    )


def comando_abrir_pasta(
    pasta: str,
    *,
    dispositivo: str | None = None,
    env: Mapping[str, str] | None = None,
    sistema: str | None = None,
    casa: str | None = None,
) -> list[str] | None:
    """Comando do gerenciador de arquivos do sistema (``None`` sem rota)."""
    aparelho = dispositivo or detectar_dispositivo(env, sistema, casa)
    if aparelho == "windows":
        return ["explorer", pasta]
    if aparelho == "macos":
        return ["open", pasta]
    if aparelho == "termux":
        return ["termux-open", pasta]
    if aparelho == "linux":
        return ["xdg-open", pasta]
    return None  # iOS/a-Shell: sem gerenciador para abrir de fora


def abrir_pasta(
    pasta: str,
    *,
    dispositivo: str | None = None,
    runner: Callable[..., Any] | None = None,
) -> bool:
    """Abre ``pasta`` no gerenciador de arquivos; falha nunca levanta."""
    if not pasta or not os.path.isdir(pasta):
        return False
    comando = comando_abrir_pasta(pasta, dispositivo=dispositivo)
    if comando is None:
        return False
    try:
        resultado = (runner or subprocess.run)(
            comando,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    # explorer devolve 1 mesmo abrindo certo; sucesso é não ter explodido.
    return comando[0] == "explorer" or getattr(resultado, "returncode", 1) == 0


# Opções reais do config.ini: linha indentada com uma destas é opção
# nova, não continuação de segredo multilinha.
_CHAVES_CONHECIDAS = frozenset(
    {
        "quality",
        "directory",
        "folder_format",
        "track_format",
        "max_workers",
        "accent_color",
        "disable_keyring",
        "notificar",
        "webhook_events",
        "ntfy_events",
        "on_complete",
        "on_finish",
        "on_error",
        "rescan",
        "delay",
        "default_quality",
        "lyrics",
        "save_lrc",
        "embed_art",
        "cover_size",
        "interactive_layout",
    }
)
_SENSIVEL = re.compile(
    r"(password|senha|token|secret|api[_-]?key|auth|cookie|credential|"
    r"^\s*(proxy|webhook_url|webhook_secret|ntfy|ntfy_token|app_id|"
    r"secrets|email)\s*$)",
    re.IGNORECASE,
)


def backup_config_sem_segredos(config_file: str, destino: str | None = None) -> str:
    """Backup do config com segredos redigidos, sem sobrescrever anterior.

    Sempre a reserva local, sem delegar ao núcleo 0.9.3 (nome de
    arquivo e redação diferentes; ver topo do módulo): valor de chave
    sensível vira ``<redacted>``, gravação privada (0600) e destino
    ocupado ganha sufixo em vez de ser sobrescrito.
    """
    with open(config_file, encoding="utf-8") as arquivo:
        linhas = arquivo.read().splitlines(keepends=True)
    saida: list[str] = []
    continuacao_sensivel = False
    indent_sensivel = 0
    for linha in linhas:
        # Continuação indentada de valor sensível (INI multilinha)
        # também é segredo: redige a linha inteira.
        _chave_indentada = re.match(r"^\s*([A-Za-z0-9_.-]+)\s*[:=]", linha)
        _opcao_conhecida = bool(
            _chave_indentada and _chave_indentada.group(1).lower() in _CHAVES_CONHECIDAS
        )
        # ConfigParser: continuação é indentada MAIS que a opção;
        # mesma indentação é opção nova (mesmo fora da lista conhecida).
        _indent = len(linha) - len(linha.lstrip())  # recuo Unicode conta
        if (
            continuacao_sensivel
            and linha.strip()
            and _indent > indent_sensivel
            and not _opcao_conhecida
        ):
            fim = "\n" if linha.endswith("\n") else ""
            # Recuo maior que o da chave: com 4 espaços fixos, chave já
            # recuada gerava backup que o leitor de INI rejeitava.
            saida.append(f"{' ' * (indent_sensivel + 4)}<redacted>{fim}")
            continue
        continuacao_sensivel = False
        # INI aceita ":" como separador: segredo com dois-pontos também
        # é redigido (devin-ai no PR #93), sem tocar em URL de valor
        # não sensível -- a chave é o primeiro token da linha.
        achou = re.match(r"^(\s*[A-Za-z0-9_.-]+)(\s*[:=]\s*)(.*?)(\r?\n)?$", linha)
        if achou and _SENSIVEL.search(achou.group(1)):
            continuacao_sensivel = True
            indent_sensivel = _indent
            if achou.group(3).strip():
                fim = achou.group(4) or "\n"
                saida.append(f"{achou.group(1)}{achou.group(2)}<redacted>{fim}")
                continue
        saida.append(linha)
    alvo = destino or f"{config_file}.backup.ini"
    raiz, ext = os.path.splitext(alvo)
    candidato, numero = alvo, 2
    while os.path.exists(candidato):
        candidato = f"{raiz} ({numero}){ext}"
        numero += 1
    pasta = os.path.dirname(os.path.abspath(candidato))
    os.makedirs(pasta, exist_ok=True)
    fd = os.open(candidato, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as arquivo:
        arquivo.writelines(saida)
    return candidato
