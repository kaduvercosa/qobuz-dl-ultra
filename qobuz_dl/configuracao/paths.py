"""Utilitários de caminho usados pela CLI.

Centraliza a validação/criação da pasta de biblioteca (a opção `directory`
do config.ini) num único lugar -- não importa se o programa foi
instalado via pip, pipx, venv ou dentro de um container Docker: o caminho
é sempre resolvido (`~`, relativos) e testado de verdade gravando e
apagando um arquivo de prova, não só lido dos bits de permissão do SO
(que podem enganar em SMB/NFS, ACLs do Windows etc.).
"""

from __future__ import annotations

import configparser
import importlib
import os
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

# Os helpers de destino vêm do ultra-core >= 0.8.4. Em versões antigas o módulo
# (ou algum dos nomes) não existe e os três ficam ``None``: o código abaixo
# testa ``is not None`` e cai na implementação local. Importar por
# ``importlib`` (em vez de ``from ... import`` + ``= None`` no ``except``) evita
# que o mypy trate os nomes como sempre presentes: isso dava "Cannot assign to
# a type" e marcava o caminho de fallback como inalcançável.
DownloadDirectoryUnavailableError: Any
_core_ensure_writable_directory: Callable[..., str] | None
_core_prepare_download_directory: Callable[..., Any] | None
try:
    _destinos = importlib.import_module("ultra_core.auxiliares.destinos")
    DownloadDirectoryUnavailableError = _destinos.DownloadDirectoryUnavailableError
    _core_ensure_writable_directory = _destinos.ensure_writable_directory
    _core_prepare_download_directory = _destinos.prepare_download_directory
except (ImportError, AttributeError):  # ultra-core < 0.8.4: usa a versão local
    DownloadDirectoryUnavailableError = None
    _core_ensure_writable_directory = None
    _core_prepare_download_directory = None


class DirectoryNotUsable(ValueError):
    """Pasta não existe e não pôde ser criada, ou existe mas não é
    legível/gravável pelo usuário atual. Subclasse de ValueError de
    propósito: qobuz_dl/cli.py já sabe converter ValueError numa mensagem
    curta pro usuário, sem precisar de mais um bloco except."""


def _sem_prefixo_windows(texto: str) -> str:
    """Remove ``\\\\?\\`` de exibição/comparação, preservando UNC.

    O prefixo estendido é detalhe de chamada ao Win32, não identidade da
    pasta: gravá-lo no config ou devolvê-lo aos chamadores quebra igualdade,
    ``commonpath`` e mensagens. ``\\\\?\\UNC\\servidor\\share`` volta à
    forma UNC comum ``\\\\servidor\\share``.
    """
    if texto.startswith("\\\\?\\UNC\\"):
        return "\\\\" + texto[8:]
    if texto.startswith("\\\\?\\"):
        return texto[4:]
    return texto


def eh_absoluto_ou_com_raiz(texto: str | os.PathLike[str]) -> bool:
    """True se o caminho é absoluto ou já nasce na raiz (nunca relativo).

    No Windows com Python 3.13+, ``ntpath.isabs("/Musica")`` e
    ``ntpath.isabs("\\Musica")`` são False: falta o drive, então o caminho
    é relativo ao drive atual -- mas NÃO é relativo à pasta atual nem ao
    container do iOS. Tratar ``/externa/Musica`` como relativo fazia o
    resolvedor remapear a pasta digitada para ``Documents/Musica`` quando
    o HOME parecia o sandbox do a-Shell (falha do CI Windows/py3.13; no
    3.10 o ``isabs`` ainda devolvia True). Quem decide "é relativo?" usa
    esta função, não ``os.path.isabs`` direto.
    """
    limpo = _sem_prefixo_windows(os.fspath(texto).strip())
    if os.path.isabs(limpo) or limpo.startswith("/"):
        return True
    # "\\pasta" só é raiz no Windows. No POSIX/a-Shell, barra invertida
    # e letra de drive ("C:/Musica" vindo de um config do Windows) são
    # nomes relativos comuns: tratá-los como absolutos fazia o
    # resolvedor pular o redirecionamento para Documents/<nome>.
    return os.name == "nt" and limpo.startswith("\\")


def caminho_para_acesso_windows(texto: str) -> str:
    """Forma estendida só na fronteira de disco, para caminho longo existente.

    Identidade/exibição/config usam a forma comum; ``os.path.isdir``/scan de
    uma biblioteca já existente acima de 260 caracteres precisa do prefixo
    quando o Windows não tem long paths habilitado. UNC vira
    ``\\\\?\\UNC\\servidor\\share``.
    """
    limpo = _sem_prefixo_windows(texto)
    if os.name != "nt" or len(limpo) < 240:
        return limpo
    if limpo.startswith("\\\\"):
        return "\\\\?\\UNC\\" + limpo[2:]
    if len(limpo) >= 3 and limpo[1] == ":" and limpo[2] in "\\/":
        return "\\\\?\\" + limpo.replace("/", "\\")
    return limpo


def _juntar(base: str, resto: str) -> str:
    """Junta subpastas digitadas com ``/`` ou ``\\`` usando o separador do SO.

    ``os.path.join(base, "Musica/Qobuz")`` no Windows devolve separadores
    mistos (``C:\\...\\Musica/Qobuz``), que quebram igualdade com o caminho
    montado por ``Path`` e a exibição. Quebrar o resto nos dois separadores
    e juntar parte a parte normaliza sem tocar em nomes com espaços.
    """
    partes = [p for p in resto.replace("\\", "/").split("/") if p not in ("", ".")]
    return os.path.join(base, *partes) if partes else base


def _expandir_til(texto: str) -> str:
    """Expande ``~`` pelo HOME do processo, inclusive no Windows/a-Shell."""
    if texto == "~" or texto.startswith(("~/", "~\\")):
        home = os.environ.get("HOME", "").strip()
        if home:
            resto = texto[1:].lstrip("/\\")
            return _juntar(home, resto) if resto else home
    return os.path.expanduser(texto)


# --------------------------------------------------------------------------
# Atalho `icloud:` -- a pasta do iCloud do a-Shell sem digitar o caminho inteiro
# --------------------------------------------------------------------------
ENV_ICLOUD = "QOBUZ_DL_ICLOUD"
CONTAINER_ICLOUD = "iCloud~AsheKube~app~a-Shell"
# `icloud:Qobuz Downloads`, `icloud:/Qobuz Downloads` ou `~iCloud/Qobuz Downloads`
# (o nome do atalho do a-Shell). `~icloudx` NÃO casa: só o nome inteiro.
_ATALHO_ICLOUD = re.compile(
    r"^(?:icloud:|~icloud(?=$|[/\\]))[/\\]*(.*)$", re.IGNORECASE
)


def _candidatos_icloud() -> list[str]:
    """Onde o iCloud do a-Shell costuma estar (iOS/iPadOS e, na ordem, macOS).

    Fora de plataforma Apple não há candidato: no Windows/Linux, só a
    variável ``QOBUZ_DL_ICLOUD`` pode apontar uma pasta sincronizada.
    """
    if str(sys.platform) not in {"darwin", "ios"}:
        return []
    return [
        os.path.join(
            "/private/var/mobile/Library/Mobile Documents",
            CONTAINER_ICLOUD,
            "Documents",
        ),
        os.path.join(
            "/var/mobile/Library/Mobile Documents", CONTAINER_ICLOUD, "Documents"
        ),
        os.path.join(
            os.path.expanduser("~"),
            "Library",
            "Mobile Documents",
            CONTAINER_ICLOUD,
            "Documents",
        ),
    ]


def pasta_icloud() -> str:
    """Pasta do iCloud do a-Shell NESTE aparelho (ou levanta ``DirectoryNotUsable``).

    Ordem: variável ``QOBUZ_DL_ICLOUD`` (vence tudo; serve para outro nome de
    atalho ou outro contêiner); o atalho ``~iCloud`` do a-Shell, se o Python o
    expandir; os caminhos usuais. O caminho do iCloud do a-Shell não tem o UUID do
    app e é o mesmo em iPhone e iPad, mas a busca evita depender disso.
    """
    env = os.environ.get(ENV_ICLOUD, "").strip()
    if env:
        env = _expandir_til(_sem_prefixo_windows(env))
        if os.path.isdir(env):
            return env
        raise DirectoryNotUsable(f"{ENV_ICLOUD} aponta para '{env}', que não existe.")
    marca = (
        os.path.expanduser("~iCloud")
        if sys.platform in {"darwin", "ios"}
        else "~iCloud"
    )
    if marca != "~iCloud" and os.path.isdir(marca):
        return marca
    for candidato in _candidatos_icloud():
        if os.path.isdir(candidato):
            return candidato
    raise DirectoryNotUsable(
        "o atalho 'icloud:' não achou o iCloud do a-Shell neste aparelho. "
        "Ligue o iCloud Drive para o a-Shell ou defina "
        f"{ENV_ICLOUD}=/caminho/da/pasta."
    )


def expandir(raw: str | os.PathLike[str]) -> str:
    """``~`` e o atalho ``icloud:`` (ou ``~iCloud/``) viram caminho de verdade.

    Qualquer outro texto passa só por ``os.path.expanduser``. Sem iCloud no
    aparelho, o atalho levanta ``DirectoryNotUsable`` (nunca cai em outra pasta
    em silêncio).
    """
    texto = os.fspath(raw).strip()
    achou = _ATALHO_ICLOUD.match(texto)
    if achou:
        resto = achou.group(1).strip()
        base = pasta_icloud()
        return _juntar(base, resto) if resto else base
    return _expandir_til(_sem_prefixo_windows(texto))


def expandir_se_possivel(raw: str | os.PathLike[str]) -> str:
    """Como ``expandir``, mas devolve o texto como veio se o iCloud não existe.

    Para ler o ``config.ini`` no início (antes de saber se o comando usa a pasta):
    o erro claro só aparece no comando que de fato precisa dela.
    """
    try:
        return expandir(raw)
    except DirectoryNotUsable:
        return os.fspath(raw)


# --------------------------------------------------------------------------
# Sandbox do iOS/a-Shell: ~/... NÃO é gravável, só ~/Documents
# --------------------------------------------------------------------------
# No a-Shell, o $HOME do Python é a raiz do container do app
# (.../Containers/Data/Application/<UUID>), um nível ACIMA de Documents.
# Um `directory = ~/Qobuz Downloads` no config.ini expandia para a raiz do
# container e o download morria com EPERM ao criar a pasta. A regra (a mesma
# do tidal-dl-ultra): no iOS, `~/...` e caminho absoluto dentro do container
# sem `/Documents` resolvem para dentro de `~/Documents`, preservando as
# subpastas (`~/Musica/Qobuz` -> `~/Documents/Musica/Qobuz`). Pasta externa
# usável (iCloud/Arquivos) e caminho já em Documents ficam onde estão.
_MARCA_CONTAINER_IOS = "Containers/Data/Application"


def _home_ios(home: str | None = None) -> str:
    """Raiz do container do app, ou ``""`` fora do sandbox do iOS."""
    if home is None:
        home = os.environ.get("HOME", "") or os.path.expanduser("~")
    home = _expandir_til(_sem_prefixo_windows(str(home or "")))
    return home if _MARCA_CONTAINER_IOS in home.replace("\\", "/") else ""


def corrigir_caminho_ios(
    raw: str | os.PathLike[str], *, home: str | None = None
) -> str:
    """``~/...``/absoluto no container sem Documents -> dentro de Documents.

    Fora do iOS devolve só o caminho expandido (``~``/atalho ``icloud:``).
    Caminho relativo e pasta externa (iCloud/Arquivos) não são mexidos aqui:
    quem resolve relativo é ``resolve_library_directory``/``resolve_library_dir``.
    Atalho ``icloud:`` sem iCloud no aparelho volta como veio, para o erro
    claro aparecer só no comando que usa a pasta.
    """
    texto = os.fspath(raw).strip()
    container = _home_ios(home)
    if container and (texto == "~" or texto.startswith(("~/", "~\\"))):
        # Sem passar pelo expanduser: o $HOME do Python é a raiz do
        # container, e é justamente esse nível que não é gravável.
        documentos = os.path.join(container, "Documents")
        resto = texto[1:].lstrip("/\\").replace("\\", "/")
        if resto == "Documents" or resto.startswith("Documents/"):
            resto = resto[len("Documents") :].lstrip("/")
        return _juntar(documentos, resto) if resto else documentos
    try:
        expandido = expandir(texto)
    except DirectoryNotUsable:
        return texto
    if not container or not eh_absoluto_ou_com_raiz(expandido):
        return expandido
    documentos = os.path.join(container, "Documents")
    alvo = os.path.abspath(_sem_prefixo_windows(expandido))
    container_abs = os.path.abspath(_sem_prefixo_windows(container))
    try:
        dentro = os.path.commonpath((alvo, container_abs))
    except ValueError:
        dentro = ""
    if os.path.normcase(dentro) == os.path.normcase(container_abs):
        resto = os.path.relpath(alvo, container_abs)
        if resto == ".":
            return documentos
        if resto == "Documents" or resto.startswith("Documents" + os.sep):
            return alvo
        return os.path.join(documentos, resto)
    # Container ANTIGO (UUID muda a cada reinstalação do app): o caminho
    # absoluto guardado no config.ini aponta para um container que não é
    # mais o deste aparelho; o resto depois do UUID é o que interessa.
    partes = alvo.replace("\\", "/").split("/")
    marca = _MARCA_CONTAINER_IOS.split("/")
    for indice in range(len(partes) - len(marca)):
        if partes[indice : indice + len(marca)] == marca:
            resto_partes = partes[indice + len(marca) + 1 :]
            if resto_partes and resto_partes[0] == "Documents":
                resto_partes = resto_partes[1:]
            resto = os.path.join(*resto_partes) if resto_partes else ""
            return os.path.join(documentos, resto) if resto else documentos
    return expandido


def _uuid_container(caminho: str) -> str:
    """UUID em ``.../Containers/Data/Application/<UUID>/...`` (ou ``""``)."""
    marcador = f"/{_MARCA_CONTAINER_IOS}/"
    normalizado = caminho.replace("\\", "/")
    if marcador not in normalizado:
        return ""
    return normalizado.rsplit(marcador, 1)[1].split("/")[0]


def caminho_portatil_container_antigo(
    caminho: str | os.PathLike[str] | None, *, home: str | None = None
) -> str | None:
    """``~/Documents/...`` se ``caminho`` é de um container iOS antigo.

    Reinstalar/atualizar o a-Shell troca o UUID do container e o
    ``config.ini`` restaurado fica com o UUID velho: o caminho gravado
    não existe mais, embora a pasta seja a mesma em ``~/Documents``.
    Quando o sufixo é ``Documents/...`` de outro container, devolve a
    forma portátil com o mesmo sufixo, para o config ser regravado uma
    vez e o aviso de destino indisponível sumir (igual ao tidal #106).

    Devolve ``None`` (valor preservado) para container atual,
    ``~/...``/relativo, container sem sufixo ``Documents``, destino
    externo (iCloud/Arquivos) mesmo indisponível e destino de outro
    container que comprovadamente existe.
    """
    container = _home_ios(home)
    if not container:
        return None
    bruto = os.fspath(caminho).strip() if caminho is not None else ""
    if not eh_absoluto_ou_com_raiz(bruto):
        return None
    normalizado = os.path.normpath(_sem_prefixo_windows(bruto))
    documentos = os.path.normpath(os.path.join(container, "Documents"))
    if os.path.normcase(normalizado) == os.path.normcase(
        documentos
    ) or os.path.normcase(normalizado).startswith(
        os.path.normcase(documentos) + os.sep
    ):
        return None
    marcador = f"/{_MARCA_CONTAINER_IOS}/"
    texto = normalizado.replace("\\", "/")
    if marcador not in texto:
        return None
    resto = texto.rsplit(marcador, 1)[1]
    partes = resto.split("/")
    if len(partes) < 2 or not partes[0] or partes[1] != "Documents":
        return None
    if partes[0] == _uuid_container(container):
        return None
    if os.path.isdir(normalizado):
        return None
    sufixo = partes[2:]
    return "~/Documents" + ("/" + "/".join(sufixo) if sufixo else "")


def _regravar_chave_ini(
    texto: str, secao: str, chave: str, valor: str
) -> tuple[str, str] | None:
    """Troca ``chave`` na seção que a declara, preservando o resto.

    A ocorrência válida é a da seção do programa; sem ela, a de
    ``[DEFAULT]`` herdada -- nunca cria cópia local por cima da
    herança. Comentários, ordem e linhas em branco ficam; só
    continuação de verdade do valor antigo sai junto. Mesmo desenho
    do tidal-dl-ultra/deezer-dl-ultra.
    """
    padrao_secao = re.compile(r"^\s*\[(?P<nome>.+)\]")
    padrao_chave = re.compile(
        r"^(?P<recuo>\s*)(?P<chave>[^\s=:#;][^=:]*?)(?P<sep>\s*[=:])(?P<valor>.*)$"
    )
    # Só LF é quebra física do INI; splitlines() também quebraria em
    # U+2028 dentro de comentário e invalidaria o arquivo regravado.
    linhas = texto.split("\n")
    if linhas and linhas[-1] == "":
        linhas.pop()
    ocorrencias: dict[str, int] = {}
    atual = ""
    recuo_opcao: int | None = None
    for i, linha in enumerate(linhas):
        if not linha.strip() or linha.lstrip()[:1] in ("#", ";"):
            continue
        recuo_linha = len(linha) - len(linha.lstrip())
        if recuo_opcao is not None and recuo_linha > recuo_opcao:
            continue
        casamento = padrao_secao.match(linha)
        if casamento:
            atual = casamento.group("nome")
            recuo_opcao = None
            continue
        casamento = padrao_chave.match(linha)
        if casamento:
            recuo_opcao = recuo_linha
            if casamento.group("chave").strip().lower() == chave and atual in (
                secao,
                "DEFAULT",
            ):
                ocorrencias.setdefault(atual, i)
    declarante = (
        secao
        if secao in ocorrencias
        else ("DEFAULT" if "DEFAULT" in ocorrencias else None)
    )
    if declarante is None:
        return None
    i = ocorrencias[declarante]
    casamento = padrao_chave.match(linhas[i])
    assert casamento is not None
    recuo = len(casamento.group("recuo"))
    remover: set[int] = set()
    for j in range(i + 1, len(linhas)):
        seguinte = linhas[j]
        if not seguinte.strip() or seguinte.lstrip()[:1] in ("#", ";"):
            continue
        if len(seguinte) - len(seguinte.lstrip()) <= recuo:
            break
        remover.add(j)
    linhas = [linha for j, linha in enumerate(linhas) if j not in remover]
    partes_valor = valor.split("\n")
    linhas[i] = (
        f"{casamento.group('recuo')}{casamento.group('chave')}"
        f"{casamento.group('sep')} {partes_valor[0]}"
    )
    continuacoes = [
        f"{casamento.group('recuo')}    {parte}" for parte in partes_valor[1:]
    ]
    linhas[i + 1 : i + 1] = continuacoes
    novo = "\n".join(linhas) + ("\n" if texto.endswith("\n") else "")
    return novo, declarante


#: Pastas gravadas no config que a autocorreção alcança (canônica e legada).
CHAVES_PASTA = ("directory", "default_folder")


def autocorrigir_container_antigo(
    cfg: configparser.ConfigParser,
    secao: str,
    caminho: str,
    *,
    persistir: bool = True,
    home: str | None = None,
) -> list[tuple[str, str]]:
    """Regrava uma vez pasta de container iOS antigo como ``~/Documents/...``.

    Só o sufixo ``Documents/...`` de outro container é corrigido;
    destino externo indisponível fica preservado, sem regravar. A
    gravação preserva comentários/ordem e acontece uma vez: na
    leitura seguinte o valor já é ``~/Documents/...``. Com
    ``persistir=False`` (``--dry-run``/leitura) a correção vale só em
    memória. Falha ao gravar nunca bloqueia o comando. Devolve as
    correções ``(chave, valor_novo)`` aplicadas.
    """
    correcoes: list[tuple[str, str]] = []
    for chave in CHAVES_PASTA:
        if not cfg.has_option(secao, chave):
            continue
        bruto = cfg.get(secao, chave)
        corrigido = caminho_portatil_container_antigo(bruto, home=home)
        if corrigido and corrigido != bruto.strip():
            correcoes.append((chave, corrigido))
    if not correcoes:
        return []
    texto = None
    if persistir:
        try:
            with open(caminho, encoding="utf-8") as arquivo:
                texto = arquivo.read()
        except OSError:
            texto = None
    for chave, corrigido in correcoes:
        declarante = secao
        if texto is not None:
            regravado = _regravar_chave_ini(texto, secao, chave, corrigido)
            if regravado is not None:
                texto, declarante = regravado
        cfg.set(declarante, chave, corrigido)
    if texto is not None:
        try:
            from ultra_core.configuracao import gravar_texto

            gravar_texto(caminho, texto)
        except Exception:
            pass  # só em memória desta vez; próxima leitura tenta de novo
    return correcoes


def eh_raiz_pasta(texto: str | os.PathLike[str]) -> bool:
    """True se ``texto`` é só a raiz, em qualquer SO.

    No Windows, ``/`` e ``\\`` são relativos ao drive atual:
    ``ntpath.isabs("/")`` é False (Python 3.13) e ``abspath("/")`` vira a
    pasta atual com drive, então a checagem antiga por ``isabs`` deixava a
    raiz passar como pasta de downloads. Raiz de drive (``C:\\``,
    ``C:/``, ``C:``) e raiz de share UNC (``\\\\servidor\\share``)
    também são raiz, não pasta de música.
    """
    limpo = _sem_prefixo_windows(os.fspath(texto).strip())
    if not limpo:
        return False
    if set(limpo) <= {"/", "\\"}:
        return True
    if re.fullmatch(r"[A-Za-z]:[\\/]*", limpo):
        return True
    # Formas equivalentes à raiz ("/.", "/var/..", "D:/.", share com
    # "/.") também são raiz: normaliza "." e ".." só no texto, sem
    # tocar o disco, e confere se não sobra componente nenhum.
    normalizado = limpo.replace("\\", "/")
    resto = None
    drive = re.match(r"^[A-Za-z]:(/.*)$", normalizado)
    # "//Volumes/Musica" no POSIX é só "/Volumes/Musica" com barra
    # dobrada, não share: UNC só com duas barras invertidas ou no
    # Windows.
    unc = (
        re.match(r"^//[^/]+/[^/]+(/.*)?$", normalizado)
        if limpo.startswith("\\\\") or os.name == "nt"
        else None
    )
    if drive:
        resto = drive.group(1)
    elif unc:
        resto = unc.group(1) or "/"
    elif normalizado.startswith("/"):
        resto = normalizado
    if resto is None:
        return False
    pilha: list[str] = []
    for parte in resto.split("/"):
        if parte in ("", "."):
            continue
        if parte == "..":
            if pilha:
                pilha.pop()
            continue
        pilha.append(parte)
    return not pilha


def validar_directory(raw: str | os.PathLike[str] | None) -> str:
    """Recusa ``directory`` vazio ou a raiz, com erro claro.

    Vazio caía em silêncio na pasta atual (ou no nome padrão) e ``/`` tentava
    baixar para a raiz do aparelho: os dois são erro de configuração, não
    pasta de música. Devolve o texto limpo quando está válido.
    """
    texto = os.fspath(raw).strip() if raw is not None else ""
    if not texto:
        raise DirectoryNotUsable(
            "a pasta de downloads (directory) está vazia no config.ini; "
            "informe uma pasta, por exemplo directory = Qobuz Downloads."
        )
    expandido = _expandir_til(_sem_prefixo_windows(texto))
    if eh_raiz_pasta(expandido):
        raise DirectoryNotUsable(
            f"'{texto}' é a raiz do aparelho, não uma pasta de downloads; "
            "informe uma pasta dentro dela, por exemplo "
            "directory = Qobuz Downloads."
        )
    return texto


def resolve_library_directory(
    explicit_directory: str | os.PathLike[str] | None = None,
    configured_directory: str | os.PathLike[str] | None = None,
    *,
    ios_home: str | None = None,
    home: str | None = None,
    windows: bool | None = None,
    env: dict[str, str] | None = None,
) -> str:
    """Resolve the single library directory used by directory-based commands.

    Precedence is explicit CLI path, then ``directory`` from config.ini, then
    the application default.  The iOS sandbox handling intentionally matches
    the historical ``lyrics`` behavior: relative paths are based on
    ``QOBUZ_DL_IOS_HOME`` when available, and relative paths outside the app's
    Documents directory are mapped by basename into that Documents directory.
    ``~/...`` and absolute paths inside the app container without
    ``/Documents`` resolve into ``~/Documents`` (see
    ``corrigir_caminho_ios``); externally mounted iOS folders (Files/iCloud)
    are never remapped (see ``caminho_externo_usavel``).

    The function does not create or validate the directory; callers decide
    whether a missing directory should be created or reported.
    """
    if explicit_directory or configured_directory:
        raw = str(explicit_directory or configured_directory)
    else:
        # Sem pasta configurada: no Termux o padrão é a pasta
        # compartilhada (~/storage/shared/Download/Qobuz Downloads,
        # visível nos outros apps); nos demais, o histórico relativo.
        from qobuz_dl.auxiliares.plataforma import (
            detectar_dispositivo,
            pasta_downloads_padrao,
        )

        ambiente = os.environ if env is None else env
        if detectar_dispositivo(ambiente, casa=home or None) == "termux":
            raw = os.path.join(
                pasta_downloads_padrao(env=ambiente, casa=home or None),
                "Qobuz Downloads",
            )
        else:
            raw = "Qobuz Downloads"
    target = expandir(raw)
    if not target:
        target = "Qobuz Downloads"

    if windows is None:
        windows = os.name == "nt"
    if home is None:
        home = os.environ.get("HOME", "")
    if ios_home is None:
        ios_home = os.environ.get("QOBUZ_DL_IOS_HOME")

    # ~/... no a-Shell expande para a raiz do container (não gravável):
    # corrige para Documents antes de decidir se o caminho é relativo.
    target = corrigir_caminho_ios(target, home=home)

    if eh_raiz_pasta(target):
        # "/" e "\\" no Windows são a raiz do drive atual, não a pasta
        # atual: abspath resolve o drive sem anexar o cwd.
        return _sem_prefixo_windows(os.path.abspath(target))
    was_relative = not eh_absoluto_ou_com_raiz(target)
    if was_relative and ios_home:
        target = os.path.join(ios_home, target)

    if was_relative and "Containers/Data/Application" in home.replace("\\", "/"):
        # Compatibility with the historical lyrics behavior: relative paths
        # outside the app's Documents directory are mapped by basename.
        docs_dir = os.path.join(home, "Documents")
        try:
            already_in_documents = os.path.commonpath(
                (os.path.abspath(target), os.path.abspath(docs_dir))
            ) == os.path.abspath(docs_dir)
        except ValueError:
            already_in_documents = False
        if not already_in_documents:
            base_name = os.path.basename(target.rstrip("\\/"))
            target = os.path.join(docs_dir, base_name or "Qobuz Downloads")
    elif was_relative and not ios_home:
        target = os.path.abspath(target)

    if windows:
        # Não devolver o prefixo estendido \\?\: ele é só para a chamada
        # Win32 em caminho longo. Como identidade da pasta ele quebra
        # comparações, config e exibição; o orçamento de caminho já mantém
        # os nomes dentro do limite comum do Windows.
        target = os.path.abspath(_sem_prefixo_windows(target))

    return _sem_prefixo_windows(target)


def caminho_externo_usavel(target: str | os.PathLike[str]) -> bool:
    """True se ``target`` é um caminho ABSOLUTO que dá para usar onde está.

    Vale quando a pasta já existe ou quando a pasta-mãe existe (assim a pasta
    pode ser criada ali). É o caso de pastas externas ao app no iOS/a-Shell, como
    o iCloud do a-Shell (``.../Mobile Documents/iCloud~AsheKube~app~a-Shell/...``)
    ou uma pasta escolhida com ``pickFolder``: elas NÃO devem ser trocadas por
    ``Documents/<nome>``. Um caminho absoluto cuja pasta-mãe não existe (por
    exemplo, o do container antigo do app, que muda a cada reinstalação) e todo
    caminho relativo devolvem False e seguem a regra antiga de ``Documents``.
    """
    texto = _expandir_til(_sem_prefixo_windows(os.fspath(target).strip()))
    if not texto or eh_raiz_pasta(texto) or not eh_absoluto_ou_com_raiz(texto):
        return False
    pasta = os.path.abspath(texto)
    if os.path.dirname(pasta) == pasta:
        # A raiz ("/" no iOS, "C:\\" no Windows) não é pasta de música: sem
        # nome, o caminho continua indo para `Documents/Qobuz Downloads`.
        return False
    return os.path.isdir(pasta) or os.path.isdir(os.path.dirname(pasta))


def ensure_directory_ready(raw_path: str) -> Path:
    """Resolve `raw_path` e garante que dá pra ler e escrever nela.

    - Se a pasta já existe: testa leitura E escrita de verdade (grava um
      arquivo de prova pequeno e apaga em seguida) -- não confia só em
      os.access(), que em alguns sistemas de arquivo de rede (SMB/NFS) ou
      com ACLs do Windows pode informar permissão que não existe de fato.
    - Se não existe: cria a pasta (e os pais que faltarem) e testa do
      mesmo jeito, deixando com as permissões padrão do processo (umask
      do sistema decide; não forçamos modo aberto).
    - Se o caminho existir e NÃO for uma pasta (por exemplo, for um
      arquivo comum), ou se a escrita falhar, levanta DirectoryNotUsable
      com uma mensagem pronta pra mostrar ao usuário -- quem chama só
      precisa capturar isso e exibir `str(erro)`.

    Retorna o Path já resolvido (absoluto, `~` expandido) em caso de
    sucesso, pra quem chamou usar exatamente o mesmo valor que foi
    validado.

    Pasta vazia ou a raiz são recusadas (``validar_directory``) e, no
    iOS/a-Shell, ``~/...``/absoluto no container sem Documents é corrigido
    para dentro de Documents antes de criar/testar -- era o EPERM do
    assistente de primeira configuração com `~/Qobuz Downloads`.
    """
    resolved = Path(corrigir_caminho_ios(validar_directory(raw_path))).resolve()

    if _core_ensure_writable_directory is not None:
        try:
            return Path(_core_ensure_writable_directory(str(resolved)))
        except (OSError, ValueError) as error:
            detail = getattr(error, "strerror", None) or str(error)
            raise DirectoryNotUsable(
                f"'{resolved}' não está disponível para escrita: {detail}"
            ) from error

    if resolved.exists() and not resolved.is_dir():
        raise DirectoryNotUsable(f"'{resolved}' já existe e não é uma pasta.")

    try:
        resolved.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        detail = error.strerror or str(error)
        raise DirectoryNotUsable(
            f"não foi possível criar '{resolved}': {detail}"
        ) from error

    probe = resolved / f".qobuz-dl-write-test-{os.getpid()}"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as error:
        detail = error.strerror or str(error)
        raise DirectoryNotUsable(
            f"'{resolved}' existe, mas sem permissão de leitura/escrita: {detail}"
        ) from error

    return resolved


def ensure_download_directory_ready(
    raw_path: str | os.PathLike[str],
    *,
    fallback_directory: str | os.PathLike[str] | None = None,
) -> tuple[Path, str | None]:
    """Prepare o destino pedido; se estiver indisponível, prepare o default.

    O default da aplicação é resolvido pelo mesmo helper que serve às demais
    operações de biblioteca (incluindo ``Documents`` no iOS/a-Shell). O valor
    solicitado nunca é regravado na configuração: o chamador recebe apenas o
    caminho efetivo desta operação e a causa do fallback, se houver.

    A inexistência não é motivo para fallback: ``ensure_directory_ready`` cria
    a pasta e seus pais primeiro. Só uma falha real de criação/acesso/escrita
    aciona o fallback. Se nem ele puder ser preparado, a exceção explicita as
    duas causas para impedir qualquer gravação fora de um destino validado.
    ``fallback_directory`` é um ponto de injeção para testes; em produção,
    deixe-o omitido para usar o default canônico de ``resolve_library_directory``.
    """
    solicitado = validar_directory(raw_path)
    if _core_prepare_download_directory is not None:
        erro_preferido: Exception | None = None
        preferido: str | None = None
        try:
            preferido = resolve_library_directory(solicitado)
        except DirectoryNotUsable as error:
            erro_preferido = error

        fallback = resolve_library_directory(fallback_directory)
        try:
            resultado = _core_prepare_download_directory(
                preferido,
                fallback,
                preferred_error=erro_preferido,
            )
        except DownloadDirectoryUnavailableError as error:
            erro_primario = error.preferred_error
            causa_primaria = (
                str(erro_primario)
                if isinstance(erro_primario, DirectoryNotUsable)
                else f"não foi possível criar '{preferido or solicitado}': {erro_primario}"
            )
            raise DirectoryNotUsable(
                f"O destino solicitado '{solicitado}' está indisponível "
                f"({causa_primaria}); o diretório padrão '{fallback}' "
                f"também não pode ser usado: {error.fallback_error}"
            ) from error
        except (OSError, ValueError) as error:
            raise DirectoryNotUsable(str(error)) from error
        reason = resultado.reason
        if resultado.fallback_used and preferido and erro_preferido is None:
            reason = f"não foi possível criar '{preferido}': {resultado.reason}"
        return Path(resultado.path), reason if resultado.fallback_used else None

    try:
        primario = resolve_library_directory(solicitado)
        return ensure_directory_ready(primario), None
    except DirectoryNotUsable as erro_primario:
        causa_primaria = str(erro_primario)

    fallback_path: str | None = None
    try:
        fallback_path = resolve_library_directory(fallback_directory)
        efetivo = ensure_directory_ready(fallback_path)
    except DirectoryNotUsable as erro_fallback:
        if fallback_path is not None:
            fallback_label = fallback_path
        elif fallback_directory is not None:
            fallback_label = os.fspath(fallback_directory)
        else:
            fallback_label = "default da plataforma/runtime"
        raise DirectoryNotUsable(
            f"O destino solicitado '{solicitado}' está indisponível "
            f"({causa_primaria}); o diretório padrão '{fallback_label}' "
            f"também não pode ser usado: {erro_fallback}"
        ) from erro_fallback

    return efetivo, causa_primaria
