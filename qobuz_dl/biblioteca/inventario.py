"""Inventário único da biblioteca: uma varredura, vários consumidores.

Antes, cada modo varria a mesma árvore por conta própria: o
``library review`` fazia até 5 ``os.walk`` (relatório, temporários,
pastas vazias, duplicatas e catálogo), o ``cleanup`` fazia 2
(temporários + pastas vazias) e o ``doctor`` fazia 2 mais uma por
pasta de álbum ao validar sentinelas. Aqui a árvore é varrida UMA vez
com ``os.scandir`` (tamanho/mtime vêm da entrada do diretório, sem
``stat`` extra por arquivo) e cada consumidor deriva o que precisa
das entradas guardadas.

Semântica preservada dos ``os.walk`` antigos:

* link simbólico de pasta nunca é seguido (a entrada entra marcada
  como link, para quem conta pastas presas/sentinelas decidir);
* arquivo link simbólico entra como arquivo, com ``eh_link`` marcado
  (temporário link nunca é apagado, como antes);
* a ordem é a do ``os.walk`` de cima para baixo: arquivos de uma
  pasta antes das subpastas, subpastas na ordem do diretório;
* pasta ilegível vira um erro registrado, sem abortar o resto.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Optional

EXTENSOES_AUDIO = (".flac", ".mp3")


@dataclass(frozen=True)
class EntradaInventario:
    """Uma entrada da árvore (arquivo ou pasta)."""

    caminho: str
    eh_pasta: bool
    eh_link: bool = False
    tamanho: int = 0
    mtime: float = 0.0
    # Identidade na varredura: quem apaga confere se o arquivo ainda é
    # o mesmo (não foi trocado/retomado) antes de remover.
    inode: int = 0

    @property
    def nome(self) -> str:
        return os.path.basename(self.caminho)

    @property
    def pasta(self) -> str:
        return os.path.dirname(self.caminho)


@dataclass
class Inventario:
    """Resultado de ``inventariar``: entradas + erros de leitura."""

    raiz: str
    entradas: list[EntradaInventario] = field(default_factory=list)
    erros: list[tuple[str, str]] = field(default_factory=list)
    # Contagens de áudio agregadas por (extensões, profundidade):
    # {pasta normalizada: total}. Inventário é retrato da varredura;
    # quem mutar ``entradas`` depois deve montar outro inventário.
    _contagens_audio: dict = field(default_factory=dict, repr=False, compare=False)

    # -- derivados ------------------------------------------------------
    def arquivos(self) -> list[EntradaInventario]:
        return [e for e in self.entradas if not e.eh_pasta]

    def pastas(self) -> list[EntradaInventario]:
        return [e for e in self.entradas if e.eh_pasta]

    def arquivos_audio(
        self,
        *,
        ignorar_temporarios: bool = False,
        ignorar_pastas: frozenset = frozenset(),
    ) -> list[str]:
        """Caminhos FLAC/MP3 na ordem da varredura.

        ``ignorar_temporarios`` pula ``~tmp_*`` (regra do relatório);
        ``ignorar_pastas`` pula tudo sob pastas com esses nomes (regra
        do ``duplicates --por-isrc``, que ignora ``_duplicatas``).
        """
        achados: list[str] = []
        for entrada in self.entradas:
            if entrada.eh_pasta or not entrada.nome.lower().endswith(EXTENSOES_AUDIO):
                continue
            if ignorar_temporarios and entrada.nome.startswith("~tmp_"):
                continue
            if ignorar_pastas and self._sob_pasta_ignorada(
                entrada.caminho, ignorar_pastas
            ):
                continue
            achados.append(entrada.caminho)
        return achados

    def _sob_pasta_ignorada(self, caminho: str, ignorar: frozenset) -> bool:
        relativo = os.path.relpath(caminho, self.raiz)
        return any(parte in ignorar for parte in relativo.split(os.sep)[:-1])

    def stems_com_lrc(self) -> set[str]:
        """Stems com sidecar de letra (``.lrc``/``.ttml``) não vazio.

        O nome fica por compatibilidade. O relatório só abre o sidecar
        para conferir conteúdo quando ele existe e tem tamanho; sem
        isto, cada faixa sem letra embutida pagava um ``open`` que
        falhava.
        """
        return {
            os.path.splitext(e.caminho)[0]
            for e in self.entradas
            if not e.eh_pasta
            and e.nome.lower().endswith((".lrc", ".ttml"))
            and e.tamanho > 0
            and not e.eh_link
        }

    def pastas_vazias(self, ignorar: frozenset = frozenset()) -> list[str]:
        """Pastas sem nenhum arquivo, nem em subpastas (baixo para cima).

        Mesma regra de ``library_cleanup.pastas_vazias``: ``ignorar``
        são arquivos que serão apagados antes; link simbólico de pasta
        nunca conta como vazio nem esvazia o pai; a raiz nunca entra.
        """
        arquivos_por_pasta: dict[str, bool] = {}
        subpastas: dict[str, list[str]] = {}
        for entrada in self.entradas:
            pai = entrada.pasta
            if entrada.eh_pasta:
                subpastas.setdefault(pai, []).append(entrada.caminho)
            elif entrada.caminho not in ignorar:
                arquivos_por_pasta[pai] = True
        # Baixo para cima: pastas mais profundas primeiro.
        candidatas = sorted(
            (e.caminho for e in self.entradas if e.eh_pasta and not e.eh_link),
            key=lambda caminho: caminho.count(os.sep),
            reverse=True,
        )
        vazias: set[str] = set()
        resultado: list[str] = []
        for pasta in candidatas:
            if os.path.abspath(pasta) == os.path.abspath(self.raiz):
                continue
            if arquivos_por_pasta.get(pasta):
                continue
            if all(sub in vazias for sub in subpastas.get(pasta, [])):
                vazias.add(pasta)
                resultado.append(pasta)
        return resultado

    def contar_audio_na_pasta(
        self, pasta: str, extensoes: tuple, *, profundidade_max: int = 2
    ) -> int:
        """Áudios (não-link) na pasta e em subpastas até a profundidade.

        Equivale ao ``count_audio_files`` da sentinela (pasta do álbum
        + ``Disc N/`` abaixo), sem varrer a pasta de novo: entrada sob
        pasta link não existe no inventário, porque link nunca é
        seguido. As contagens são agregadas UMA vez por (extensões,
        profundidade) somando cada áudio à pasta dele e aos ancestrais
        até a profundidade aceita: perguntar por álbum é O(1), não
        reprocessar a biblioteca inteira por sentinela.
        """
        chave = (
            frozenset(str(ext).lower() for ext in extensoes),
            profundidade_max,
        )
        contagens = self._contagens_audio.get(chave)
        if contagens is None:
            contagens = {}
            extensoes_norm = chave[0]
            for entrada in self.entradas:
                if entrada.eh_pasta or entrada.eh_link:
                    continue
                if os.path.splitext(entrada.nome)[1].lower() not in extensoes_norm:
                    continue
                ancestral = os.path.dirname(os.path.abspath(entrada.caminho))
                for _ in range(profundidade_max + 1):
                    normalizada = os.path.normcase(ancestral)
                    contagens[normalizada] = contagens.get(normalizada, 0) + 1
                    pai = os.path.dirname(ancestral)
                    if pai == ancestral:
                        break
                    ancestral = pai
            self._contagens_audio[chave] = contagens
        return contagens.get(os.path.normcase(os.path.abspath(pasta)), 0)


def inventariar(raiz: str | os.PathLike[str]) -> Inventario:
    """Varre ``raiz`` uma vez e devolve o inventário completo."""
    raiz_texto = os.fspath(raiz)
    inventario = Inventario(raiz=raiz_texto)
    # Pilha de pastas a visitar, na ordem do os.walk de cima para
    # baixo: processa os arquivos da pasta e depois desce nas
    # subpastas na ordem em que apareceram.
    pilha: list[str] = [raiz_texto]
    while pilha:
        atual = pilha.pop()
        try:
            with os.scandir(atual) as iterador:
                entradas = list(iterador)
        except OSError as exc:
            inventario.erros.append((atual, str(exc)))
            continue
        subpastas: list[str] = []
        for entrada in entradas:
            try:
                eh_link = entrada.is_symlink()
                eh_pasta = entrada.is_dir(follow_symlinks=False) or (
                    eh_link and entrada.is_dir(follow_symlinks=True)
                )
            except OSError:
                eh_link = False
                eh_pasta = False
            tamanho = 0
            mtime = 0.0
            inode = 0
            if not eh_pasta:
                try:
                    st = entrada.stat(follow_symlinks=False)
                    tamanho = st.st_size
                    mtime = st.st_mtime
                    inode = st.st_ino
                except OSError:
                    pass
            inventario.entradas.append(
                EntradaInventario(
                    caminho=entrada.path,
                    eh_pasta=eh_pasta,
                    eh_link=eh_link,
                    tamanho=tamanho,
                    mtime=mtime,
                    inode=inode,
                )
            )
            if eh_pasta and not eh_link:
                subpastas.append(entrada.path)
        # Desce na ordem original: pilha LIFO, então empilha ao contrário.
        pilha.extend(reversed(subpastas))
    return inventario


def entradas_temporarias_abandonadas(
    inventario: Inventario,
    *,
    max_age_seconds: float,
    patterns: tuple,
    inicio: Optional[float] = None,
) -> list[EntradaInventario]:
    """Entradas de temporários velhos do inventário (regra do ``fileio``).

    Só nomes que batem com ``patterns``, fora de link simbólico e
    parados há mais de ``max_age_seconds``; com idade zero, o que foi
    criado/modificado depois do início da varredura é download em
    andamento e nunca entra. Devolve as ENTRADAS (mtime/tamanho/inode
    da varredura): quem apaga reconfere a identidade no disco antes
    de remover, porque a varredura inteira separa a seleção da
    remoção e um download pode ter retomado nesse meio-tempo.
    """
    import fnmatch
    import time

    comeco = time.time() if inicio is None else inicio
    corte = comeco - max_age_seconds
    achados: list[EntradaInventario] = []
    for entrada in inventario.entradas:
        if entrada.eh_pasta or entrada.eh_link:
            continue
        if not any(fnmatch.fnmatchcase(entrada.nome, padrao) for padrao in patterns):
            continue
        if max_age_seconds > 0:
            if entrada.mtime > corte:
                continue
        elif entrada.mtime > comeco + 0.05:
            continue
        achados.append(entrada)
    return achados


def temporarios_abandonados(
    inventario: Inventario,
    *,
    max_age_seconds: float,
    patterns: tuple,
    inicio: Optional[float] = None,
) -> list[str]:
    """Caminhos dos temporários abandonados (ver a versão com entradas)."""
    return [
        entrada.caminho
        for entrada in entradas_temporarias_abandonadas(
            inventario,
            max_age_seconds=max_age_seconds,
            patterns=patterns,
            inicio=inicio,
        )
    ]
