# ============================================================================
# retro_tags.py -- injecao/correcao RETROATIVA de tags de metadados.
# ============================================================================
# Reescreve as tags de arquivos ja baixados a partir dos metadados atuais do
# Qobuz. Quando a Apple/iTunes encontrar uma capa validada, ela e baixada
# temporariamente, embutida no arquivo e registrada no comentario como
# "Capa: Apple/iTunes". Se a Apple nao retornar uma capa, a arte ja embutida
# e preservada (junto com as linhas de capa do comentario).
#
# Tres modos (`tags`, `tags --tags-only`, `tags --covers-only`):
#   - padrao / ambos : regrava as tags, atualiza links Qobuz/Apple e troca a
#                      capa quando a Apple valida uma imagem.
#   - so tags        : regrava as tags; NAO consulta a Apple nem atualiza links
#                      de serviços, preservando os que já existem.
#   - so capas       : preserva as tags de metadados; atualiza links Qobuz/Apple
#                      no COMMENT e troca a imagem quando necessário.
# Para cada arquivo, o log mostra o diff exato das tags alteradas.
# O COMMENT tem endereço fixo (categorias 01-08, ver
# `qobuz_dl.tags.comentario`): o `tags` retroativo FORÇA a ordem
# canônica mesmo quando só reordena -- reordenar conta como alteração
# aplicada e a segunda execução não muda nada.
#
# Exibição em streaming (desenho aprovado em vídeo, igual nos três
# programas): cabeçalho no início com um respiro antes e um depois,
# bloco de cada arquivo com flush assim que a vez dele chega --
# também com API, sem esperar o lote fechar -- na ordem certa por
# álbum (painel ÁLBUM uma vez, faixas na ordem dentro dele; quem
# conclui antes no pool espera a vez sem segurar o worker), com a
# emissão serializada e o índice `[03/16]` da posição no lote.
# Sem bloco há 5 s, uma linha viva transitória no stderr mostra
# etapa/provedor/tempo (e o teto, quando há -- capa Apple, 30 s) e
# some no bloco seguinte, sem linha permanente de demora nem resumo
# de esperas: o vigia geral fica desligado durante o comando.
# `--quiet`/Atalho/JSON não recebem a apresentação nem a viva.
# ============================================================================

import asyncio

# Sleep real da vigia (capturado no import): trocar asyncio.sleep
# no processo não pode virar busy-loop que trava o laço.
_SLEEP_REAL = asyncio.sleep
import collections
import contextlib
import difflib
import functools
import inspect
import logging
import math
import os
import re
import shutil
import sys
import tempfile
import time
from collections.abc import Mapping
from typing import Any, Optional, TypedDict

import httpx
import mutagen.id3 as id3
from mutagen.flac import FLAC
from ultra_core.pool import run_pool

from qobuz_dl import ui
from qobuz_dl.auxiliares.marcador_explicito import (
    evidencia_explicita,
    renomear_para_destino,
    renomear_so_marcador,
    titulo_com_marcador,
)
from qobuz_dl.color import GRAY, GREEN, OFF
from qobuz_dl.color import WARNING as YELLOW
from qobuz_dl.downloads.executors import escrita_executor, rodar, scan_executor
from qobuz_dl.http_download import make_client
from qobuz_dl.letras import lyrics_comment
from qobuz_dl.playlists.playlist_links import (
    aplicar_plano_referencias,
    planejar_atualizacao_referencias,
    referencias_do_plano,
    trava_referencias_playlist,
)
from qobuz_dl.tags import comentario as _comentario
from qobuz_dl.tags import link_tags, metadata
from qobuz_dl.tags.sessao_arquivo import SessaoArquivo, leitura_cacheada_ou_none


async def _aguardar_executor(loop, func, *args):
    """``run_in_executor`` aguardando a thread mesmo se cancelarem.

    Cancelar o ``await`` não para a thread que já começou a gravar
    tags: sem esperar ela terminar, o fechamento do journal comparava
    o disco antes da gravação e descartava o backup de desfazer.
    Aqui o cancelamento só propaga depois que a thread encerra.
    """
    # Pool dedicado de escrita: cópia/journal/gravação de tags não disputam
    # o executor padrão com scan, probe e SQLite.
    futuro = loop.run_in_executor(escrita_executor(), func, *args)
    try:
        return await asyncio.shield(futuro)
    except asyncio.CancelledError:
        while not futuro.done():
            try:
                await asyncio.shield(futuro)
            except asyncio.CancelledError:
                continue
            except BaseException:
                break
        raise


_LIMIAR_VIVA_TAGS_S = 5.0


class _VivaTags:
    """Linha viva do ``tags`` em streaming: só após 5 s sem bloco.

    Mostra etapa/provedor/tempo da etapa ativa há mais tempo (e o teto
    dela, quando há -- capa Apple, 30 s), em uma linha física no
    stderr sem ocupar a última coluna (guia de 40 colunas no
    iPhone/a-Shell), com accent só no rótulo e uma linha em branco
    antes/depois; os ticks seguintes atualizam a mesma linha. Some no
    bloco seguinte (:meth:`registrar_bloco` limpa e reinicia a contagem) e nunca vira
    linha permanente: o vigia de demora geral fica desligado durante
    o comando (ver ``retag_directory``). ``--quiet``/Atalho/JSON e
    pipe/log (sem TTY) não recebem linha nenhuma. Sem thread nova:
    uma tarefa do laço principal, como o vigia de demora.
    """

    def __init__(
        self,
        *,
        limiar: float = _LIMIAR_VIVA_TAGS_S,
        escrever: Any = None,
        tty: bool | None = None,
        largura: int = 80,
        cor: bool = False,
        accent: str = "",
        unicode_: bool = True,
        relogio: Any = time.monotonic,
        ativa: bool = True,
    ) -> None:
        if tty is None:
            # stdout redirecionado + stderr TTY: viva no stderr;
            # sem TTY nenhum (pipe/log): nada de transitória.
            from qobuz_dl.auxiliares.demora import terminal_vivo

            tty = terminal_vivo()
        self._ativa = bool(ativa and tty)
        self._limiar = max(0.0, float(limiar))
        self._escrever = escrever
        self._largura = max(8, int(largura or 80))
        self._cor = bool(cor)
        self._accent = accent or ""
        self._unicode = bool(unicode_)
        self._relogio = relogio
        self._ultimo_bloco = float(relogio())
        self._etapas: dict[Any, tuple[str, str, float | None, float]] = {}
        self._linha = False
        self._parada = False
        self._tarefa: asyncio.Task | None = None

    def iniciar(self) -> None:
        """Arma a tarefa do laço principal (no-op fora da superfície).

        Vigia encerrada por timeout/cancelamento é religável: a
        referência morta não bloqueia a próxima (display do `tags`
        nunca congela por vigia encerrada, contrato #137).
        """
        if not self._ativa or self._parada:
            return
        if self._tarefa is not None and not self._tarefa.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        tarefa = loop.create_task(self._vigiar())
        self._tarefa = tarefa

        def _ao_encerrar(encerrada: asyncio.Task) -> None:
            if self._tarefa is encerrada:
                self._tarefa = None
            if encerrada.cancelled():
                with contextlib.suppress(Exception):
                    self._limpar()

        tarefa.add_done_callback(_ao_encerrar)

    async def _vigiar(self) -> None:
        intervalo = max(0.01, min(1.0, self._limiar / 5 if self._limiar else 1.0))
        try:
            while not self._parada:
                # Tick/escrita falhou: a vigia sobrevive e o bloco
                # seguinte continua saindo com flush na ordem certa.
                with contextlib.suppress(Exception):
                    self.tick()
                await _SLEEP_REAL(intervalo)
        except asyncio.CancelledError:
            # Timeout/cancelamento não deixa viva congelada.
            with contextlib.suppress(Exception):
                self._limpar()
            return
        finally:
            if self._tarefa is asyncio.current_task():
                self._tarefa = None

    def etapa(
        self, chave: Any, etapa: str, provedor: str, teto: float | None = None
    ) -> None:
        """Registra a etapa corrente de um item (tempo zera ao trocar)."""
        atual = self._etapas.get(chave)
        if atual is not None and atual[:3] == (etapa, provedor, teto):
            return
        self._etapas[chave] = (etapa, provedor, teto, float(self._relogio()))

    def concluir_etapa(self, chave: Any) -> None:
        self._etapas.pop(chave, None)

    def registrar_bloco(self) -> None:
        """Bloco permanente saiu: a viva some e a contagem recomeça."""
        self._limpar()
        self._ultimo_bloco = float(self._relogio())

    def parar(self) -> None:
        """Encerra sem resíduo (fim, Ctrl+C, pipe fechado)."""
        self._parada = True
        self._limpar()
        tarefa, self._tarefa = self._tarefa, None
        if tarefa is not None and not tarefa.done():
            tarefa.cancel()

    def _limpar(self) -> None:
        if self._linha:
            # Limpar nunca segura o bloco/flush seguinte.
            with contextlib.suppress(Exception):
                self._emitir("\r\033[K\n")
            self._linha = False

    def _emitir(self, texto: str) -> None:
        if self._escrever is not None:
            self._escrever(texto)
            return
        sys.stderr.write(texto)
        sys.stderr.flush()

    def tick(self, agora: float | None = None) -> None:
        """Redesenha a viva se venceu o limiar sem bloco; senão, limpa."""
        if not self._ativa or self._parada:
            return
        instante = float(self._relogio()) if agora is None else float(agora)
        if not self._etapas or instante - self._ultimo_bloco < self._limiar:
            self._limpar()
            return
        from qobuz_dl.auxiliares.demora import (
            _duracao,
            _largura_celulas,
            _sem_acento,
            barra_ativa,
        )

        if barra_ativa():
            self._limpar()  # barra tqdm dona da linha
            return

        etapa, provedor, teto, inicio = min(
            self._etapas.values(), key=lambda item: item[3]
        )
        tempo = _duracao(instante - inicio)
        if teto:
            tempo = f"{tempo}/{teto:g}s"
        sep = " · " if self._unicode else " | "
        # Nunca a última coluna: o prefixo ``[*] `` conta na largura.
        # Etapa/provedor/tempo sobrevivem; o provedor encurta primeiro.
        limite = max(4, max(8, self._largura - 1) - 4)  # células, piso 8
        texto = f"{etapa}: {provedor}{sep}{tempo}"
        if _largura_celulas(texto) > limite:
            sobra = limite - len(etapa) - len(sep) - len(tempo) - 2
            reticencias = "…" if self._unicode else "..."
            provedor = (
                provedor[: max(1, sobra - len(reticencias))].rstrip() + reticencias
                if sobra > len(reticencias)
                else ""
            )
            texto = (
                f"{etapa}: {provedor}{sep}{tempo}" if provedor else f"{etapa}: {tempo}"
            )
            if _largura_celulas(texto) > limite:
                corte = ""
                for caractere in texto:
                    if _largura_celulas(corte + caractere) > limite:
                        break
                    corte += caractere
                texto = corte.rstrip()
        if not self._unicode:
            texto = _sem_acento(texto)
        cabeca, _, resto = texto.partition(": ")
        # Corte estreito pode comer o resto: sem ": " pendurado
        # estourando a última coluna.
        rotulo = f"[*] {cabeca}: " if resto else f"[*] {cabeca}"
        linha = (
            f"{self._accent}{rotulo}\033[0m{resto}"
            if self._cor and self._accent
            else f"{rotulo}{resto}"
        )
        # Painel/bloco que já deixou um branco: sem segundo branco.
        prefixo = "" if self._linha or ui.estado.ultima_linha_vazia else "\n"
        self._emitir(prefixo + "\r\033[K" + linha)
        self._linha = True


# Significado fixo das cores no log do `tags`:
#   verde    = alteração aplicada
#   amarelo  = atenção (algo ficou pendente ou foi removido)
#   cinza    = nada a alterar
#   vermelho = erro
# (MUTED aqui era um apelido de WARNING, ou seja, AMARELO: "sem alteração" e
# "capa substituída" saíam da mesma cor. Agora o cinza é um cinza de verdade.)
MUTED = GRAY
from qobuz_dl.retro_tagger import extract_track_id

logger = logging.getLogger(__name__)

AUDIO_EXTENSIONS = (".flac", ".mp3")


def resolve_library_dir(target_dir: str) -> str:
    """Resolve a pasta usada pelo comando tags, preservando a regra legada do iOS.

    No sandbox do iOS, ``~/...`` e caminho absoluto dentro do container sem
    Documents resolvem para dentro de Documents preservando as subpastas
    (``corrigir_caminho_ios``); caminhos relativos e absolutos sem acesso
    (por exemplo, o de um container antigo do app) são redirecionados para
    Documents usando somente o nome da pasta. Ficam onde estão: caminhos que
    já estão em Documents e pastas externas ABSOLUTAS que existem (ou cuja
    pasta-mãe existe), como o iCloud do a-Shell (``caminho_externo_usavel``).
    """
    from qobuz_dl.paths import (
        caminho_externo_usavel,
        corrigir_caminho_ios,
        resolve_library_directory,
    )

    home = os.path.expanduser(os.environ.get("HOME", ""))
    if "Containers/Data/Application" in home.replace("\\", "/"):
        documents = os.path.join(home, "Documents")
        target = corrigir_caminho_ios(target_dir) or "Qobuz Downloads"

        try:
            already_in_documents = os.path.commonpath(
                (os.path.abspath(target), os.path.abspath(documents))
            ) == os.path.abspath(documents)
        except ValueError:
            already_in_documents = False

        if already_in_documents or caminho_externo_usavel(target):
            return target

        basename = os.path.basename(target.rstrip("\\/"))
        return os.path.join(documents, basename or "Qobuz Downloads")

    return resolve_library_directory(target_dir)


def find_audio_files(directory_path: str) -> list[str]:
    """Lista arquivos FLAC/MP3 existentes, em ordem estavel."""
    found = []

    for root, _, files in os.walk(directory_path):
        for name in files:
            if name.startswith("~tmp_"):
                continue
            if name.lower().endswith(AUDIO_EXTENSIONS):
                found.append(os.path.join(root, name))

    found.sort()
    return found


def _album_id_da_leitura(tags: Mapping) -> Optional[str]:
    """ID do álbum do dicionário de tags já lido (sem reabrir)."""
    normalizadas = {
        str(chave).upper().replace(" ", "").replace("_", ""): valores
        for chave, valores in tags.items()
    }
    for tag in ("QOBUZALBUMID", "ALBUMID"):
        valores = normalizadas.get(tag) or []
        for valor in valores:
            if str(valor).strip():
                return str(valor).strip()
    for comment in tags.get("COMMENT", []):
        match = re.search(r"qobuz\.com/album/([0-9a-zA-Z]+)", str(comment))
        if match:
            return match.group(1)
    return None


def extract_album_id(file_path: str) -> Optional[str]:
    """Le o ID Qobuz do album nas tags, quando estiver disponivel.

    Da leitura cacheada da pré-varredura quando ela parseou (um
    parse por faixa para IDs, snapshot, capa e ReplayGain); sem
    leitura, o caminho direto de sempre.
    """
    extension = os.path.splitext(file_path)[1].lower()
    if extension in AUDIO_EXTENSIONS:
        leitura = leitura_cacheada_ou_none(file_path, link_tags.VOCABULARIO)
        if leitura is not None:
            return _album_id_da_leitura(leitura.tags)

    try:
        if extension == ".flac":
            audio = FLAC(file_path)

            for tag in ("QOBUZALBUMID", "QOBUZ ALBUM ID", "ALBUM_ID"):
                value = audio.get(tag)
                if value and str(value[0]).strip():
                    return str(value[0]).strip()

            for comment in audio.get("COMMENT", []):
                match = re.search(
                    r"qobuz\.com/album/([0-9a-zA-Z]+)",
                    str(comment),
                )
                if match:
                    return match.group(1)

        elif extension == ".mp3":
            audio_id3 = id3.ID3(file_path)

            for frame in audio_id3.getall("TXXX"):
                desc = frame.desc.upper().replace(" ", "").replace("_", "")
                if desc == "QOBUZALBUMID" and frame.text:
                    value = str(frame.text[0]).strip()
                    if value:
                        return value

    except Exception as exc:
        logger.debug(
            "Falha ao ler o ID do album em %s: %s",
            file_path,
            exc,
        )

    return None


def snapshot_tags(file_path: str) -> dict:
    """Captura tags e estado da capa para comparar antes/depois do retag.

    Da leitura cacheada quando ela parseou (mesmo formato de texto/
    arte); sem leitura, parse direto como antes.
    """
    extension = os.path.splitext(file_path)[1].lower()
    if extension in AUDIO_EXTENSIONS:
        leitura = leitura_cacheada_ou_none(file_path, link_tags.VOCABULARIO)
        if leitura is not None and leitura.snapshot_texto is not None:
            return {
                "text": {
                    chave: list(valores)
                    for chave, valores in leitura.snapshot_texto.items()
                },
                "art": list(leitura.arte),
            }
    snapshot: dict = {"text": {}, "art": []}

    try:
        if extension == ".flac":
            audio = FLAC(file_path)

            tags_map: Any = audio.tags or {}
            for key, values in tags_map.items():
                snapshot["text"][key.upper()] = [str(value) for value in values]

            snapshot["art"] = [
                (
                    picture.type,
                    picture.mime,
                    picture.desc,
                    len(picture.data),
                )
                for picture in audio.pictures
            ]

        elif extension == ".mp3":
            audio_id3 = id3.ID3(file_path)

            for key, frame in audio_id3.items():
                if key.startswith("APIC"):
                    continue

                text = getattr(frame, "text", None)
                url = getattr(frame, "url", None)  # WXXX: link só com a URL
                if isinstance(text, str):
                    snapshot["text"][key] = [text]
                elif text is not None:
                    snapshot["text"][key] = [str(value) for value in text]
                elif isinstance(url, str) and url:
                    snapshot["text"][key] = [url]
                else:
                    snapshot["text"][key] = [repr(frame)]

            snapshot["art"] = [
                (
                    frame.mime,
                    frame.type,
                    frame.desc,
                    len(frame.data),
                )
                for frame in audio_id3.getall("APIC")
            ]

    except Exception as exc:
        logger.debug(
            "Falha ao tirar foto das tags de %s: %s",
            file_path,
            exc,
        )

    return snapshot


def _tag_lines(value) -> list:
    """Normaliza o valor de uma tag em linhas de texto (listas e quebras de linha)."""
    items = value if isinstance(value, (list, tuple)) else [value]
    lines: list = []
    for item in items:
        lines.extend(str(item).split("\n"))
    return lines


def _short(text: str, limit: int) -> str:
    text = str(text)
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _short_vs(text: str, outros, limit: int) -> str:
    """Como `_short`, mas sem esconder a diferença entre duas linhas parecidas.

    Duas linhas longas que só divergem depois do corte (um link com `?i=111` e
    `?i=222`, por exemplo) ficariam IGUAIS na tela, como se nada tivesse mudado.
    Quando isso acontece, o trecho em comum do começo é abreviado com "…" para
    a parte que difere aparecer.
    """
    text = str(text)
    curto = _short(text, limit)
    if curto == text:
        return curto
    for outro in (str(o) for o in outros):
        if outro != text and _short(outro, limit) == curto:
            comum = 0
            for a, b in zip(text, outro):
                if a != b:
                    break
                comum += 1
            inicio = max(0, comum - 15)
            if inicio:
                return _short("…" + text[inicio:], limit)
    return curto


def _chave_de_comentario(key) -> bool:
    """True para o COMMENT do FLAC e para os COMM do MP3 (`COMM::eng`...)."""
    return str(key).upper().startswith("COMM")


def _linhas_do_comentario(value) -> list:
    """Linhas de um comentário, sem espaços nas pontas e sem linhas vazias.

    Comentário de uma linha só (MP3 e formato antigo) é separado em trechos por
    " | ", como o resto do projeto faz (`lyrics_comment.split_segments`).
    """
    linhas = [linha.strip() for linha in _tag_lines(value)]
    linhas = [linha for linha in linhas if linha]
    if len(linhas) == 1:
        return lyrics_comment.split_segments(linhas[0])
    return linhas


def _linhas_da_tag(key, value) -> list:
    """Linhas de uma tag para comparar e mostrar no diff."""
    if _chave_de_comentario(key):
        return _linhas_do_comentario(value)
    return _tag_lines(value)


def _texto_do_comentario(value) -> str:
    """COMMENT como texto único (lista Vorbis ou COMM), sem reordenar."""
    return "\n".join(_tag_lines(value))


def _tags_diferem(key, antes, depois) -> bool:
    """True se o valor da tag mudou DE VERDADE.

    No COMMENT a comparação é por slot do registro (categorias
    01-08): valor de slot que trocou conta, e o `tags` retroativo
    força a ordem canônica -- COMMENT fora de ordem, duplicado ou
    com nota no meio que sai canonicalizado conta como alteração
    mesmo sem valor novo (decisão do endereço fixo; a segunda
    execução não muda nada). Espaço nas pontas e rótulo legado já
    no endereço certo com o mesmo valor não contam. Nas outras tags
    a ordem importa (o 1º artista é o principal).
    """
    if _chave_de_comentario(key):
        texto_antes = _texto_do_comentario(antes)
        texto_depois = _texto_do_comentario(depois)
        if _comentario.comparar_comentarios(texto_antes, texto_depois):
            return True
        # Só canonicalização (mesmos valores, endereço arrumado):
        # conta quando o antes precisava e o depois já está canônico
        # no formato dele (multilinha ou " | " do MP3 antigo).
        return (
            _comentario.precisa_canonicalizar_comentario(texto_antes)
            and not _comentario.precisa_canonicalizar_comentario(texto_depois)
            and _comentario.comentarios_equivalentes(texto_antes, texto_depois)
        )
    return _tag_lines(antes) != _tag_lines(depois)


def _diff_comentario(antes, depois):
    """(grupos, só_reordenou): diff do COMMENT por slot, agrupado.

    ``grupos`` = [(cabeçalho, [(sinal, linha, outras)])] só com os
    slots que mudaram, coluna de rótulo fixa; cabeçalho de categoria
    é só exibição. ``só_reordenou`` marca a força canônica sem valor
    novo, para a tela dizer isso em vez de mostrar linhas iguais.
    """
    texto_antes = _texto_do_comentario(antes)
    texto_depois = _texto_do_comentario(depois)
    diferencas = _comentario.comparar_comentarios(texto_antes, texto_depois)
    largura = _comentario.largura_rotulo_comentario("Qobuz")
    grupos: list = []
    for diferenca in diferencas:
        cabecalho = _comentario.cabecalho_da_categoria(diferenca.slot)
        rotulo = _comentario.rotulo_do_slot(diferenca.slot)
        linha_antiga = f"{rotulo:<{largura}}: {diferenca.antigo}"
        linha_nova = f"{rotulo:<{largura}}: {diferenca.novo}"
        linhas = []
        if diferenca.antigo:
            linhas.append(("-", linha_antiga, [linha_nova]))
        if diferenca.novo:
            linhas.append(("+", linha_nova, [linha_antiga]))
        # Uma categoria, um cabeçalho: mesmo se as diferenças um dia
        # chegarem fora da ordem canônica, o grupo existente recebe
        # as linhas em vez de abrir outro cabeçalho igual.
        existente = next((g for g in grupos if g[0] == cabecalho), None)
        if existente is not None:
            existente[1].extend(linhas)
        else:
            grupos.append((cabecalho, linhas))
    return grupos, not diferencas


def _sem_ordem(antigas: list, novas: list):
    """(saíram, entraram): linhas que só existem de um lado, ignorando a ordem."""
    restantes = collections.Counter(novas)
    saiu = []
    for linha in antigas:
        if restantes[linha] > 0:
            restantes[linha] -= 1
        else:
            saiu.append(linha)
    sobras = collections.Counter(antigas)
    entrou = []
    for linha in novas:
        if sobras[linha] > 0:
            sobras[linha] -= 1
        else:
            entrou.append(linha)
    return saiu, entrou


def format_tag_diff(
    before_text,
    after_text,
    max_value: int = 100,
    max_lines: int = 60,
) -> list:
    """Linhas legíveis com o diff EXATO entre dois mapas de tags.

    Cores: verde = tag nova/alterada; amarelo = tag removida (merece atenção).

    "+ CHAVE: valor" (nova), "- CHAVE: valor" (removida) e, quando o valor
    mudou, "~ CHAVE: 'antes' → 'depois'". Valores com várias linhas (como o
    COMMENT) ou várias entradas mostram só as linhas removidas/adicionadas.
    """
    before_text = before_text if isinstance(before_text, dict) else {}
    after_text = after_text if isinstance(after_text, dict) else {}
    out: list = []

    for key in sorted(set(before_text) | set(after_text), key=str):
        in_before, in_after = key in before_text, key in after_text
        old = _linhas_da_tag(key, before_text[key]) if in_before else []
        new = _linhas_da_tag(key, after_text[key]) if in_after else []
        # Mesma regra de `changed_tag_keys`: o que não mudou de verdade
        # não aparece; no COMMENT, canonicalizar a ordem conta (força
        # canônica do `tags`), espaço nas pontas não.
        if (
            in_before
            and in_after
            and not _tags_diferem(key, before_text[key], after_text[key])
        ):
            continue

        if not in_before:
            out.append(f"{GREEN}+ {key}:{OFF} {_short(' | '.join(new), max_value)}")
        elif not in_after:
            out.append(f"{YELLOW}- {key}:{OFF} {_short(' | '.join(old), max_value)}")
        elif len(old) == 1 and len(new) == 1:
            out.append(
                f"{GREEN}~ {key}:{OFF} {_short_vs(old[0], new, max_value)!r}"
                f" → {_short_vs(new[0], old, max_value)!r}"
            )
        elif _chave_de_comentario(key):
            out.append(f"{GREEN}~ {key}:{OFF}")
            grupos, so_reordenou = _diff_comentario(before_text[key], after_text[key])
            if so_reordenou:
                out.append(
                    f"    {GREEN}~ ordem canônica aplicada "
                    f"(categorias 01–08, endereço fixo){OFF}"
                )
            for cabecalho, linhas in grupos:
                out.append(f"    {MUTED}{cabecalho}{OFF}")
                for sinal, linha, outras in linhas:
                    cor = YELLOW if sinal == "-" else GREEN
                    # Link vai inteiro (nunca cortado com "…"): é o
                    # endereço que a pessoa copia/clica.
                    exibida = (
                        linha
                        if "http://" in linha or "https://" in linha
                        else _short_vs(linha, outras, max_value)
                    )
                    out.append(f"    {cor}{sinal} {exibida}{OFF}")
        else:
            out.append(f"{GREEN}~ {key}:{OFF}")
            matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
            blocos = []
            for op, a0, a1, b0, b1 in matcher.get_opcodes():
                if op in ("replace", "delete"):
                    blocos.append(("-", YELLOW, old[a0:a1], new[b0:b1]))
                if op in ("replace", "insert"):
                    blocos.append(("+", GREEN, new[b0:b1], old[a0:a1]))
            for sinal, cor, linhas, outras in blocos:
                out.extend(
                    f"    {cor}{sinal} {_short_vs(linha, outras, max_value)}{OFF}"
                    for linha in linhas
                )

    if len(out) > max_lines:
        extra = len(out) - max_lines
        out = out[:max_lines] + [f"… (+{extra} linhas de diferença)"]
    return out


def diff_campos(before_text, after_text, max_value: int = 100) -> list:
    """Diff por campo no desenho único (``ui.DiffCampo`` do ultra-core).

    Mesma seleção de campos do ``format_tag_diff`` (só o que mudou de
    verdade); valores multi-linha mostram só o que saiu/entrou.
    """
    before_text = before_text if isinstance(before_text, dict) else {}
    after_text = after_text if isinstance(after_text, dict) else {}
    diffs = []
    for key in sorted(set(before_text) | set(after_text), key=str):
        in_before, in_after = key in before_text, key in after_text
        if (
            in_before
            and in_after
            and not _tags_diferem(key, before_text[key], after_text[key])
        ):
            continue
        old = _linhas_da_tag(key, before_text[key]) if in_before else []
        new = _linhas_da_tag(key, after_text[key]) if in_after else []
        if in_before and in_after and _chave_de_comentario(key):
            # Só os slots que mudaram, agrupados por categoria e com a
            # coluna de rótulo fixa; reordenação pura vira uma linha só.
            grupos, so_reordenou = _diff_comentario(before_text[key], after_text[key])
            if so_reordenou:
                old = ["fora da ordem canônica (endereço fixo)"]
                new = ["ordem canônica aplicada (categorias 01–08)"]
            else:
                # Um valor multilinha por lado, SEM linha de cabeçalho
                # própria: o renderizador do painel destrincha o
                # COMMENT e põe o cabeçalho de cada categoria uma vez
                # por lado; cabeçalho nosso + valor por slot duplicava
                # ("04 LINKS DO SERVIÇO" repetido antes de cada link).
                # Link vai inteiro, nunca cortado com "…".
                lados: dict[str, list[str]] = {"-": [], "+": []}
                for _cabecalho, linhas in grupos:
                    for sinal, linha, outras in linhas:
                        lados[sinal].append(
                            linha
                            if "http://" in linha or "https://" in linha
                            else _short_vs(linha, outras, max_value)
                        )
                old = ["\n".join(lados["-"])] if lados["-"] else []
                new = ["\n".join(lados["+"])] if lados["+"] else []
            diffs.append(ui.DiffCampo(str(key), antigos=old, novos=new))
            continue
        if in_before and in_after and len(old) + len(new) > 2:
            matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
            saiu, entrou = [], []
            for op, a0, a1, b0, b1 in matcher.get_opcodes():
                if op in ("replace", "delete"):
                    saiu.extend(old[a0:a1])
                if op in ("replace", "insert"):
                    entrou.extend(new[b0:b1])
            old, new = saiu, entrou
        diffs.append(
            ui.DiffCampo(
                str(key),
                antigos=[_short_vs(v, new, max_value) for v in old],
                novos=[_short_vs(v, old, max_value) for v in new],
            )
        )
    return diffs


def _status_do_estado(tags_changed: bool, cover_changed: bool, attention: bool) -> str:
    """Status semântico do bloco por item (independe de ANSI ligado)."""
    if (tags_changed or cover_changed) and attention:
        return "atencao"
    if tags_changed or cover_changed:
        return "alterado"
    return "inalterado"


def multi_tags_label(settings) -> str:
    """Texto curto com o modo multi-tags em uso."""
    return "ATIVADO" if getattr(settings, "multi_value_tags", False) else "DESATIVADO"


async def _fetch_album(client, album_id, cache: dict):
    """Busca o album uma unica vez, usando cache pelo ID.

    Com dedup em voo: faixas paralelas do mesmo álbum aguardam a mesma
    busca em vez de serializar atrás de um lock por álbum (o lock fazia
    cada faixa esperar a resolução inteira da anterior, mesmo com o
    álbum já em cache depois da primeira).
    """
    if album_id in cache:
        valor = cache[album_id]
        if isinstance(valor, asyncio.Task):
            return await asyncio.shield(valor)
        return valor

    async def _buscar():
        try:
            return await client.get_album_meta(album_id)
        except Exception as exc:
            logger.debug("Falha ao buscar o album %s: %s", album_id, exc)
            return None

    tarefa = asyncio.ensure_future(_buscar())
    cache[album_id] = tarefa
    resultado = await asyncio.shield(tarefa)
    if cache.get(album_id) is tarefa:
        cache[album_id] = resultado
    return resultado


async def _resolve_metadata(client, track_id, album_id, album_cache):
    """Devolve item, album e istrack no mesmo formato usado pelo download."""
    track_meta = None

    if not album_id:
        track_meta = await client.get_track_meta(track_id)
        album_id = (track_meta.get("album") or {}).get("id")

    if album_id:
        album_meta = await _fetch_album(client, album_id, album_cache)
        if album_meta:
            # Índice track_id -> item montado uma vez por álbum e
            # guardado junto ao cache: faixa a faixa é consulta
            # direta, sem varrer a lista de faixas do álbum.
            chave_indice = ("__indice_faixas__", album_id)
            indice = album_cache.get(chave_indice)
            if indice is None:
                indice = {}
                for item in (album_meta.get("tracks") or {}).get("items", []):
                    indice.setdefault(str(item.get("id")), item)
                album_cache[chave_indice] = indice
            item = indice.get(str(track_id))
            if item is not None:
                return item, album_meta, False

    if track_meta is None:
        track_meta = await client.get_track_meta(track_id)

    if track_meta and track_meta.get("album"):
        return track_meta, track_meta["album"], True

    return None


# Rótulos para o log (classify_release_type devolve estes valores).
_RELEASE_LABELS = {
    "single": "single",
    "ep": "EP",
    "album": "álbum",
    "live": "álbum ao vivo",
    "compilation": "coletânea",
}
# Limite conservador para consultas simultâneas de metadados e capas.
MAX_TAGS_WORKERS = 3


def _classify_album(album: dict) -> str:
    """Tipo do lançamento pela regra do projeto (<=3 single, 4-7 EP, >7 álbum)."""
    from qobuz_dl.utils import classify_release_type

    tracks = (album.get("tracks") or {}).get("items") or []
    return classify_release_type(
        title=album.get("title"),
        version=album.get("version"),
        track_count=album.get("tracks_count") or len(tracks),
        duration_seconds=album.get("duration"),
        api_release_type=album.get("release_type") or album.get("product_type"),
    )


def _release_kind(album: object) -> Optional[str]:
    """'single' ou 'full' (EP/álbum/ao vivo/coletânea); None se desconhecido.

    É o que separa a capa do single da capa do álbum onde a mesma faixa
    também aparece: são lançamentos diferentes na Qobuz (IDs diferentes) e,
    na Apple, "X - Single" é outro álbum.
    """
    if not isinstance(album, dict):
        return None
    kind = _classify_album(album)
    if kind == "single":
        return "single"
    if kind in _RELEASE_LABELS:
        return "full"
    return None


def _album_full_title(album: dict) -> str:
    title = (album.get("title") or "").strip()
    version = (album.get("version") or "").strip()
    if version and version.casefold() not in title.casefold():
        title = f"{title} ({version})"
    return title


class CoverDecision(TypedDict):
    """Capa Apple escolhida para um álbum (ver ``_decide_album_cover``)."""

    url: Optional[str]
    source: Optional[str]
    method: Optional[str]
    note: Optional[str]
    path: Optional[str]  # arquivo temporário já baixado, se houver
    used: bool
    retry: bool  # falha transitória: não finalizar no progresso incremental


class RetagStats(TypedDict):
    """Contadores do ``retag_directory`` (devolvidos ao chamador)."""

    total: int
    skipped_done: int
    updated: int
    unchanged: int
    no_id: int
    not_found: int
    errors: int
    apple_embedded: int
    apple_not_found: int
    apple_failed: int
    renamed: int  # renomeações só de marcador 🅴 (dry-run: as que faria)
    # Para o resumo final: quais campos mais mudaram e o que houve com as capas.
    field_changes: "collections.Counter[str]"
    cover_outcomes: "collections.Counter[str]"


def _apple_cover_failure_is_transient(reason: Optional[str]) -> bool:
    """Classifica só o estado de busca, nunca nomes de candidatos recusados."""
    texto = str(reason or "").strip().casefold()
    if texto.startswith(
        (
            "busca de capa apple excedeu o prazo",
            "apple api sem resposta válida:",
            "capa apple pulada pelo diário de erros",
        )
    ):
        return True
    prefixo_imagem = "url da imagem não validada ("
    if texto.startswith(prefixo_imagem):
        # A validação da URL usa HEAD no núcleo. Seu motivo estruturado pode
        # conter ReadTimeout/ConnectTimeout sem a seção geral de erros de rede.
        tipo_falha = texto[len(prefixo_imagem) :].split(")", 1)[0]
        return "timeout" in tipo_falha
    # O núcleo anexa os detalhes de candidatos em ``; exemplos:``. Considere
    # a marca explícita de erro de rede somente antes dessa seção; um álbum
    # chamado "Timeout" não é uma falha transitória.
    antes_dos_exemplos = texto.split("; exemplos:", 1)[0]
    return "; erros de rede:" in antes_dos_exemplos


async def _decide_album_cover(
    album: dict,
    http_session: httpx.AsyncClient,
    track_results: dict,
    trace: Optional[list] = None,
) -> CoverDecision:
    """Escolhe uma capa Apple por álbum, sem repetir um miss por faixa.

    Busca no nível do álbum (UPC e busca por álbum, respeitando single
    versus álbum). O chamador memoiza também o resultado negativo por ID
    do álbum e mantém a capa atual; só faixas sem identidade de álbum
    confiável podem seguir pela busca individual.
    """
    from qobuz_dl.utils import find_apple_cover

    decision: CoverDecision = {
        "url": None,
        "source": None,
        "method": None,
        "note": None,
        "path": None,
        "used": False,
        "retry": False,
    }
    artist = (album.get("artist") or {}).get("name", "")
    reason = None

    try:
        # Mesma busca do download (utils.find_apple_cover): título + versão,
        # UPC, single x álbum, lista de faixas e edição estrita.
        result: object = await find_apple_cover(
            http_session,
            album,
            artist=artist,
            trace=trace,
            # Sem Apple validada, a capa embutida atual fica (nunca
            # rebaixa): é o fallback que o diário aprende.
            fallback_capa="capa-atual",
        )
        if isinstance(result, tuple) and result and isinstance(result[0], str):
            if result[0].strip():
                decision.update(
                    {
                        "url": result[0],
                        "source": (result[1] if len(result) > 1 else None)
                        or "Apple/iTunes",
                        "method": "busca do álbum",
                    }
                )
                return decision
        if isinstance(result, tuple) and len(result) > 2:
            reason = result[2]
    except Exception as exc:
        reason = f"erro ({type(exc).__name__}: {exc})"
        decision["retry"] = True
        logger.debug("Falha na busca de capa do álbum", exc_info=True)

    decision["note"] = reason
    decision["retry"] = decision["retry"] or _apple_cover_failure_is_transient(reason)
    return decision


def _qobuz_track_title(item: dict) -> str:
    """Título da faixa na Qobuz juntando "title" e "version".

    A Qobuz separa os dois (ex.: "Fat Juicy &…" + "Radio Edit"), mas a Apple
    junta tudo no nome da faixa. Sem a versão o título pedido nunca bate.
    """
    title = (item.get("title") or "").strip()
    version = (item.get("version") or "").strip()
    if version and version.casefold() not in title.casefold():
        title = f"{title} ({version})"
    return title


async def _fetch_apple_cover_for_track(
    item: dict,
    album: dict,
    http_session: httpx.AsyncClient,
    trace: Optional[list] = None,
) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Busca URL, fonte e diagnóstico da busca Apple (mesma regra do download)."""
    from qobuz_dl.utils import find_apple_cover

    result: object = await find_apple_cover(
        http_session, album, item=item, trace=trace, fallback_capa="capa-atual"
    )

    if isinstance(result, tuple):
        url = result[0] if len(result) > 0 else None
        source = result[1] if len(result) > 1 else None
        reason = result[2] if len(result) > 2 else None
        if not isinstance(url, str) or not url.strip():
            return None, None, reason or "Apple não encontrou candidato válido"
        return url, source or "Apple/iTunes", reason

    if isinstance(result, str) and result.strip():
        return result, "Apple/iTunes", None
    return None, None, "Busca Apple sem URL de capa"


async def _download_apple_cover(
    http_session: httpx.AsyncClient,
    cover_url: str,
    directory: str,
) -> Optional[str]:
    """Baixa uma capa Apple temporaria e devolve seu caminho local."""
    path: Optional[str] = None

    try:
        response = await http_session.get(
            cover_url,
            timeout=20,
            follow_redirects=True,
        )
        response.raise_for_status()

        content_type = response.headers.get("content-type", "").lower()
        if content_type and "image/" not in content_type:
            logger.warning(
                "Apple retornou conteudo inesperado para capa: %s (%s)",
                content_type,
                cover_url,
            )
            return None

        if not response.content:
            logger.warning("Apple retornou uma capa vazia: %s", cover_url)
            return None

        path = await rodar(
            "escrita", _salvar_capa_temporaria, directory, response.content
        )

        return path

    except Exception as exc:
        logger.warning("Falha ao baixar capa Apple '%s': %s", cover_url, exc)

        if path:
            try:
                await rodar("escrita", os.remove, path)
            except OSError:
                # Limpeza best-effort: o arquivo pode já ter sumido.
                pass

        return None


def _salvar_capa_temporaria(directory: str, content: bytes) -> str:
    descriptor, path = tempfile.mkstemp(
        prefix=".apple-cover-",
        suffix=".jpg",
        dir=directory,
    )
    try:
        with os.fdopen(descriptor, "wb") as cover_file:
            cover_file.write(content)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(path)
        raise
    return path


def _discard_shared_cover(decision: CoverDecision) -> None:
    """Apaga o temporário da capa compartilhada de um álbum."""
    path = decision.get("path")
    decision["path"] = None
    if path:
        try:
            os.remove(path)
        except OSError as exc:
            logger.debug("Falha ao remover capa temporária '%s': %s", path, exc)


def _display_track_name(
    item: dict, album: dict, file_path: str, limit: int = 54
) -> str:
    """Retorna apenas artista e título/versão, sem pastas, faixa ou extensão."""
    item = item or {}
    album = album or {}
    album_data = item.get("album") or album

    performer = (
        item.get("performer") or album_data.get("artist") or album.get("artist") or {}
    )
    if isinstance(performer, dict):
        artist = performer.get("name") or performer.get("title") or ""
    elif isinstance(performer, (list, tuple)):
        artist = ", ".join(
            str(entry.get("name", "")).strip()
            if isinstance(entry, dict)
            else str(entry).strip()
            for entry in performer
            if entry
        )
    else:
        artist = str(performer).strip()

    title = str(item.get("title") or "").strip()
    version = str(item.get("version") or "").strip()
    if version and version.casefold() not in title.casefold():
        title = f"{title} ({version})" if title else version

    if not title:
        # Fallback para o nome do arquivo, sem diretório, extensão ou prefixo de faixa.
        title = os.path.splitext(os.path.basename(file_path))[0]
        title = re.sub(r"^\d{1,3}\s*[-_. ]\s*", "", title)
    if not artist:
        artist = str(
            album_data.get("artist", "")
            if isinstance(album_data.get("artist"), str)
            else ""
        ).strip()

    display = f"{artist} - {title}" if artist else title
    display = re.sub(r"\s+", " ", display).strip()
    if len(display) > limit:
        display = display[: limit - 1].rstrip() + "…"
    return display or os.path.splitext(os.path.basename(file_path))[0][:limit]


# ---------------------------------------------------------------------------
# Formatação da saída (cores com significado fixo, blocos espaçados)
# ---------------------------------------------------------------------------
# Desfechos da capa que pedem atenção do usuário (ficam em amarelo).
_COVER_ATTENTION = {
    "not_found",
    "download_failed",
    "embed_failed",
    "error",
    "no_compare",
}


def _compare_covers(file_path, cover_path):
    """(deve_trocar, motivo) -- o motivo vem da MESMA thread da comparação."""
    decision = metadata.should_replace_embedded_cover(file_path, cover_path)
    reason_getter = getattr(metadata, "last_cover_compare_reason", None)
    return decision, (reason_getter() if reason_getter else None)


def split_apple_diagnostic(text: str) -> list:
    """Separa o diagnóstico da Apple em [(rótulo, texto)].

    O motivo vem como uma frase só ("...; etapa do álbum: ...; exemplos: ...");
    em linhas separadas fica legível, em vez de uma parede de texto.
    """
    parts = re.split(
        r";\s+(?=(?:etapa do álbum|erros de rede|exemplos):\s)", text or ""
    )
    sections = [("Motivo", parts[0].strip())]
    for part in parts[1:]:
        label, _, rest = part.partition(": ")
        sections.append((label.strip().capitalize(), rest.strip()))
    return [(label, body) for label, body in sections if body]


def count_changed_tags(before_text, after_text) -> int:
    """Quantas tags (chaves) têm valor diferente entre os dois mapas."""
    before_text = before_text if isinstance(before_text, dict) else {}
    after_text = after_text if isinstance(after_text, dict) else {}
    return len(changed_tag_keys(before_text, after_text))


def changed_tag_keys(before_text, after_text) -> list:
    """Chaves de tags cujo valor mudou (nova, removida ou alterada), em ordem.

    No COMMENT, canonicalizar a ordem conta (o `tags` força o endereço
    fixo mesmo sem valor novo); espaço nas pontas e lista x texto com
    quebras de linha não contam.
    """
    before_text = before_text if isinstance(before_text, dict) else {}
    after_text = after_text if isinstance(after_text, dict) else {}
    return [
        key
        for key in sorted(set(before_text) | set(after_text), key=str)
        if _tags_diferem(key, before_text.get(key, []), after_text.get(key, []))
    ]


def _sinal_letra_plain(tags: Any) -> Any:
    """``Par`` quando há letra plain gravada (tags só sinaliza).

    Regra absoluta: plain nunca é gravada de novo pelo ``tags`` nem
    apagada sem substituta sincronizada; quem faz o upgrade seguro
    é o ``lyrics``. Sinaliza principal/UNSYNCED/campo plain.
    """
    if not isinstance(tags, dict):
        return None
    from qobuz_dl.letras.conversao_lrc import linhas_lrc

    def _valor(chave: str) -> str:
        bruto = tags.get(chave)
        if isinstance(bruto, (list, tuple)):
            bruto = bruto[0] if bruto else ""
        return str(bruto or "").strip()

    fontes = []
    if _valor("LYRICS") and not linhas_lrc(_valor("LYRICS")):
        fontes.append("principal")
    if _valor("UNSYNCEDLYRICS") and not linhas_lrc(_valor("UNSYNCEDLYRICS")):
        fontes.append("UNSYNCEDLYRICS")
    for chave in tags:
        nome = str(chave).upper()
        if nome.startswith("LYRICS-") and _valor(nome) and not linhas_lrc(_valor(nome)):
            fontes.append(f"campo {nome}")
    if not fontes:
        return None
    return ui.Par(
        "Letra",
        "plain gravada ("
        + ", ".join(fontes)
        + "): rode `lyrics` p/ upgrade seguro p/ sincronizada; "
        "o `tags` não apaga sem substituta",
    )


def _sinal_letra_fora_do_alvo(tags: Any, settings: Any) -> Any:
    """``Par`` de aviso quando a letra gravada está fora do alvo.

    O ``tags`` não mexe na letra: só sinaliza (ex.: existente
    ``es+en`` com alvo ``pt-BR``) e aponta o comando ``lyrics``,
    que sobe a letra pela hierarquia sem --force. Sem letra, sem
    idioma conhecido, tradução desligada ou alvo já presente:
    nenhum sinal.
    """
    alvo = str(getattr(settings, "lyrics_translation_lang", "") or "").strip()
    if not alvo or not getattr(settings, "fetch_translation", True):
        return None
    if not isinstance(tags, dict):
        return None

    def _valor(chave: str) -> str:
        bruto = tags.get(chave)
        if isinstance(bruto, (list, tuple)):
            bruto = bruto[0] if bruto else ""
        return str(bruto or "").strip()

    if not _valor("LYRICS"):
        return None
    idioma = _valor("LYRICS_LANG").lower()
    partes = {
        parte.strip().split("-")[0] for parte in idioma.split("+") if parte.strip()
    }
    partes.discard("unknown")
    if not partes or alvo.lower().split("-")[0] in partes:
        return None
    return ui.Par(
        "Letra",
        f"{idioma} fora do alvo {alvo}: rode `lyrics` p/ buscar tradução",
    )


def _file_state(tags_changed: bool, cover_changed: bool, attention: bool):
    """(cor, texto) do resultado do arquivo: verde / amarelo / cinza."""
    if tags_changed and cover_changed:
        what = "tags e capa"
    elif tags_changed:
        what = "somente as tags"
    elif cover_changed:
        what = "somente a capa"
    else:
        what = None

    if what and attention:
        return YELLOW, f"Alterado ({what}), mas ficou uma pendência na capa"
    if what:
        return GREEN, f"Alterado -- {what}"
    return MUTED, "Sem alterações"


def _cover_line(outcome: str, cover_changed: bool, cover_source: Optional[str]):
    """(cor, texto) da linha de capa."""
    if outcome == "replaced":
        if cover_changed:
            return GREEN, f"substituída pela capa da {cover_source or 'Apple/iTunes'}"
        return MUTED, "regravada, mas a imagem final é igual à anterior"
    if outcome == "kept":
        return (
            MUTED,
            "mantida -- a capa atual já tem resolução igual ou maior que a da Apple",
        )
    if outcome == "kept_shape":
        return (
            MUTED,
            "mantida -- a capa da Apple não é quadrada (a atual é)",
        )
    if outcome == "no_compare":
        return (
            YELLOW,
            "mantida -- não deu para comparar as resoluções (imagem ilegível)",
        )
    if outcome == "not_found":
        return YELLOW, "não encontrada na Apple -- a capa atual foi mantida"
    if outcome == "download_failed":
        return (
            YELLOW,
            "encontrada na Apple, mas o download falhou -- a capa atual foi mantida",
        )
    if outcome == "embed_failed":
        return (
            YELLOW,
            "baixada da Apple, mas não deu para embutir -- a capa atual foi mantida",
        )
    if outcome == "error":
        return YELLOW, "erro na etapa da Apple -- a capa atual foi mantida"
    return MUTED, "não pesquisada"


def _cover_detail_lines(outcome: str, cover_source, detail: str, width: int) -> list:
    """Textos de explicação abaixo da linha de capa (cor padrão).

    ``width`` fica por compatibilidade: quem quebra é o bloco por item
    da apresentação unificada.
    """
    lines = []
    if outcome == "replaced":
        lines.append(f"Fonte: {cover_source or 'Apple/iTunes'} | {detail}")
    elif outcome == "not_found":
        for label, body in split_apple_diagnostic(detail):
            if label == "Exemplos":
                lines.append("Exemplos:")
                lines.extend(f"• {example}" for example in body.split(" | "))
            else:
                lines.append(f"{label}: {body}")
    elif (
        outcome in ("download_failed", "embed_failed", "error", "no_compare") and detail
    ):
        lines.append(detail)
    return lines


def _album_header_rows(album: dict, decision) -> list:
    """Linhas (rótulo, valor) da caixa ÁLBUM e de como a capa dele foi decidida."""
    title = (album.get("title") or "").strip()
    if not title:
        return []
    rows = [("Título", title)]
    artist = ((album.get("artist") or {}).get("name") or "").strip()
    if artist:
        rows.append(("Artista", artist))
    release = _RELEASE_LABELS.get(_classify_album(album))
    if release:
        rows.append(("Tipo", release))
    items = (album.get("tracks") or {}).get("items") or []
    count = album.get("tracks_count") or len(items)
    if count:
        rows.append(("Faixas", str(count)))
    if decision and decision.get("url"):
        rows.append(
            (
                "Capa",
                f"Apple única para todas as faixas ({decision.get('method')})",
            )
        )
    elif decision is not None:
        rows.append(("Capa", "busca única sem capa validada; a capa atual foi mantida"))
    return rows


def _legend_lines() -> list:
    """Legenda de cores do desenho único (palavra colorida, resto padrão)."""
    return ui.apresentacao().legenda_cores(
        [
            ("verde", "alteração aplicada (tags e/ou capa)"),
            (
                "amarelo",
                "atenção: algo ficou pendente (ex.: capa não achada) ou tag removida",
            ),
            ("cinza", "nada a alterar"),
            ("vermelho", "erro"),
        ]
    )


# Largura da coluna de rótulos do resumo: cabe o maior rótulo ("Capas Apple não
# encontradas", 27) sem deslocar o ":" das demais linhas.
_SUMMARY_LABEL_WIDTH = 28

_COVER_OUTCOME_LABELS = (
    ("replaced", "capa trocada", "verde"),
    ("kept", "mantida (a atual já era igual ou maior)", "cinza"),
    ("kept_shape", "mantida (a da Apple não é quadrada)", "cinza"),
    ("no_compare", "mantida (não deu para comparar resoluções)", "amarelo"),
    ("not_found", "não encontrada na Apple", "amarelo"),
    ("download_failed", "achada, mas o download falhou", "amarelo"),
    ("embed_failed", "baixada, mas não deu para embutir", "amarelo"),
    ("error", "erro na etapa da Apple", "amarelo"),
)


def _summary_detail_lines(
    stats: RetagStats, tags_only: bool, dry_run: bool, top: int = 10
):
    """Linhas extras do resumo: campos mais alterados e destino das capas."""
    ap = ui.apresentacao()
    blocos = []
    fields: Mapping[str, int] = stats.get("field_changes") or {}
    if fields:
        ranked = sorted(fields.items(), key=lambda kv: (-kv[1], kv[0]))
        bloco = ap.titulo_secao(
            f"Campos {'que seriam alterados' if dry_run else 'alterados'} "
            "(faixas por campo)"
        )
        bloco += ap.pares(
            [
                ui.LinhaResumo(str(key), count, tom="verde")
                for key, count in ranked[:top]
            ]
        )
        if len(ranked) > top:
            bloco += ap.texto(f"… e mais {len(ranked) - top} campo(s)", recuo=3)
        blocos.append(bloco)
    outcomes: Mapping[str, int] = stats.get("cover_outcomes") or {}
    if outcomes and not tags_only:
        linhas = [
            ui.LinhaResumo(text, outcomes[outcome], tom=tom)
            for outcome, text, tom in _COVER_OUTCOME_LABELS
            if outcomes.get(outcome, 0)
        ]
        if linhas:
            bloco = ap.titulo_secao("Capas (o que houve em cada faixa)")
            bloco += ap.pares(linhas)
            blocos.append(bloco)
    texto = ui.juntar_blocos(*blocos)
    return texto.split("\n") if texto else []


def _ordem_exibicao(files: list, album_ids: list) -> dict:
    """Posição de exibição (1..N) de cada índice do lote, por álbum.

    Agrupa pelo ID do álbum (sem ID, pela pasta), na ordem da
    primeira aparição do álbum e, dentro dele, na ordem do lote:
    painel uma vez e faixas juntas mesmo quando o lote intercala
    álbuns (playlist) e o pool conclui fora de ordem. O índice
    ``[03/16]`` continua sendo a posição no lote.
    """
    grupos: dict[str, list[int]] = {}
    for posicao, (caminho, album_id) in enumerate(
        zip(files, album_ids, strict=False), 1
    ):
        chave = (
            f"album:{album_id}"
            if album_id
            else f"pasta:{os.path.dirname(str(caminho))}"
        )
        grupos.setdefault(chave, []).append(posicao)
    ordem: dict[int, int] = {}
    exibicao = 1
    for indices in grupos.values():
        for indice in indices:
            ordem[indice] = exibicao
            exibicao += 1
    # Arquivo sem ID lido (lista curta) mantém a posição do lote.
    for indice in range(1, len(files) + 1):
        ordem.setdefault(indice, exibicao)
        exibicao = max(exibicao, ordem[indice] + 1)
    return ordem


def resolve_mode(covers_only: bool = False, tags_only: bool = False) -> str:
    """'both' (padrão), 'tags' (só tags) ou 'covers' (só capas)."""
    if covers_only and tags_only:
        raise ValueError("covers_only e tags_only são excludentes")
    return "covers" if covers_only else "tags" if tags_only else "both"


# Campos que a normalização offline regrava: os conhecidos do vocabulário
# deste programa. Fora da lista = não mencionado = preservado intacto pelo
# núcleo (inclusive IDs/links de outro serviço, ex.: TIDALTRACKID).
_CAMPOS_NORMALIZADOS_OFFLINE = frozenset(
    {
        "TITLE",
        "ARTIST",
        "ALBUMARTIST",
        "ALBUM",
        "GENRE",
        "COMPOSER",
        "LYRICIST",
        "PRODUCER",
        "MIXER",
        "ENGINEER",
        "ARRANGER",
        "CONDUCTOR",
        "ENSEMBLE",
        "WORK",
        "PERFORMER",
        "LABEL",
        "COPYRIGHT",
        "BARCODE",
        "ISRC",
        "DATE",
        "YEAR",
        "TRACKNUMBER",
        "TRACKTOTAL",
        "DISCNUMBER",
        "DISCTOTAL",
        "ARTISTSORT",
        "ALBUMARTISTSORT",
        "ALBUMSORT",
        "TITLESORT",
        "COMPILATION",
        "EXPLICIT",
        "RATING",
        "ITUNESADVISORY",
        "RELEASETYPE",
        "MEDIATYPE",
        "COVER_SOURCE",
        "COMMENT",
        "LYRICS",
        "UNSYNCEDLYRICS",
        "LYRICS_SOURCE",
        "LYRICS_LANG",
        "LYRICS_BILINGUAL",
        "REPLAYGAIN_TRACK_GAIN",
        "REPLAYGAIN_TRACK_PEAK",
        "REPLAYGAIN_ALBUM_GAIN",
        "REPLAYGAIN_ALBUM_PEAK",
        "QOBUZTRACKID",
        "QOBUZALBUMID",
        "MUSICBRAINZ_TRACKID",
        "MUSICBRAINZ_ALBUMID",
        "MUSICBRAINZ_ARTISTID",
    }
)


def _dicionario_offline(antes, settings, caminho=None):
    """Dicionário a regravar offline, a partir das tags que já estão lá.

    Campo multivalorado com um valor só vai como texto: quem decide quebrar
    é `_tags_para_nucleo`/`_valores_multi` (multi-tags ligado), como no
    download; desligado, o texto único fica. Vários valores já gravados
    ficam como lista. O COMMENT sai na ordem canônica do endereço fixo
    (categorias 01-08), preservando valores e notas: offline também
    força a ordem, e a segunda execução não muda nada.
    TITLESORT/ALBUMSORT viram cópia exata do TITLE/ALBUM local
    (código antigo errado/duplicado corrigido; toggle de título
    ligado remove os dois, via ``remover_chaves`` de quem chama;
    fonte vazia nunca apaga o sort existente).
    """
    from ultra_core.tags import CAMPOS_MULTI_VALOR_PADRAO

    # Toggle `no_*_tag` ligado: a chave sai do dicionário E do arquivo
    # (remover_chaves em `_normalizar_offline`), como no download/retag.
    removidas = set(metadata._chaves_removidas_por_toggle(settings))
    bruto: dict[str, Any] = {}
    from qobuz_dl.letras.conversao_lrc import linhas_lrc as _linhas_lrc

    for chave, valores in antes.items():
        if (
            chave not in _CAMPOS_NORMALIZADOS_OFFLINE
            or not valores
            or chave in removidas
        ):
            continue
        if chave in ("LYRICS", "UNSYNCEDLYRICS"):
            texto_letra = str(valores[0] or "") if valores else ""
            if texto_letra.strip() and not _linhas_lrc(texto_letra):
                # Plain existente: preservada intacta (não mencionada
                # = núcleo não toca), nunca regravada como letra
                # válida nem apagada sem substituta sincronizada.
                continue
        if chave == "COMMENT":
            bruto[chave] = _comentario.forcar_ordem_canonica_comentario(
                "\n".join(str(valor) for valor in valores)
            )
        elif chave in CAMPOS_MULTI_VALOR_PADRAO and len(valores) == 1:
            bruto[chave] = valores[0]
        elif len(valores) == 1:
            bruto[chave] = valores[0]
        else:
            bruto[chave] = list(valores)
    # Sort exato da fonte que fica: com caminho, a fonte é o
    # TITLE/ALBUM canônico do arquivo (a leitura de antes pode ter
    # fundido a representação legada por cima); sem caminho, o
    # próprio dicionário. Canônica presente corrige também a fonte
    # regravada, p/ TITLE e TITLESORT não divergirem.
    fontes = metadata.fontes_sort_locais(caminho) if caminho else {}
    for campo_sort, campo_fonte, _quadro, _toggle in metadata._CAMPOS_SORT_EXATO:
        if campo_sort in removidas:
            bruto.pop(campo_sort, None)
            continue
        canonica = fontes.get(campo_sort)
        if canonica and campo_fonte not in removidas:
            # Lista canônica completa: truncar p/ o primeiro valor
            # apagaria título/álbum adicional (original + traduzido).
            bruto[campo_fonte] = list(canonica)
        fonte_final = bruto.get(campo_fonte)
        if isinstance(fonte_final, (list, tuple)):
            fonte_final = metadata._primeiro_valor(fonte_final)
        if fonte_final and str(fonte_final).strip():
            bruto[campo_sort] = str(fonte_final)
        elif campo_sort in bruto and not str(bruto[campo_sort]).strip():
            # Sort vazio não apaga o existente: fora do dicionário,
            # a chave é preservada como está.
            del bruto[campo_sort]
    # Marcador único offline, só do que já está no arquivo: evidência
    # explícita (advisory/RATING ou 🅴/[E] no TITLE) reconcilia
    # TITLE/TITLESORT com exatamente um 🅴 e completa o trio
    # EXPLICIT/ITUNESADVISORY/RATING; sem evidência nada é inventado
    # (só colapsa marcador repetido) e sinal limpo nunca rebaixa um
    # marcador presente. ALBUM perde marcador final (é da faixa).
    evidencia = evidencia_explicita(antes)

    def _canonizar_campo(chave, explicito):
        if chave not in bruto or chave in removidas:
            return
        valor = bruto[chave]
        if isinstance(valor, (list, tuple)):
            # Todos os valores (original + traduzido/alternativo), na
            # ordem e no formato multivalorado: canonicalizar só o
            # primeiro deixava ``[E]``/repetição nos demais p/ sempre.
            # Valor vazio fica como está (nunca apagar com vazio).
            bruto[chave] = [
                titulo_com_marcador(item, explicito) if str(item).strip() else str(item)
                for item in valor
            ]
        elif str(valor).strip():
            bruto[chave] = titulo_com_marcador(valor, explicito)

    _canonizar_campo("TITLE", evidencia)
    _canonizar_campo("ALBUM", False)
    if evidencia is True:
        for chave, valor in (
            ("EXPLICIT", "1"),
            ("ITUNESADVISORY", "1"),
            ("RATING", "Explicit"),
        ):
            if chave not in removidas:
                bruto[chave] = valor
    # Sort continua cópia exata do título/álbum já canonicalizado.
    for campo_sort, campo_fonte in (("TITLESORT", "TITLE"), ("ALBUMSORT", "ALBUM")):
        if campo_sort in removidas or campo_fonte in removidas:
            continue
        fonte = bruto.get(campo_fonte)
        if isinstance(fonte, (list, tuple)):
            fonte = metadata._primeiro_valor(fonte)
        if fonte and str(fonte).strip():
            bruto[campo_sort] = str(fonte)
    return metadata._tags_para_nucleo(bruto, None, settings)


_REPLAYGAIN_TRACK_FIELDS = (
    ("REPLAYGAIN_TRACK_GAIN", "replaygain_track_gain"),
    ("REPLAYGAIN_TRACK_PEAK", "replaygain_track_peak"),
)


def _numero_replaygain(valor: Any) -> Optional[float]:
    """Lê um valor ReplayGain/peak sem aceitar vazio, NaN ou infinito."""
    if isinstance(valor, (list, tuple)):
        valores = valor
    else:
        valores = (valor,)
    for item in valores:
        texto = str(item or "").strip().lower().replace("db", "").strip()
        try:
            numero = float(texto)
        except (TypeError, ValueError):
            # Uma tag não numérica não é confiável; tente o próximo valor.
            continue
        if math.isfinite(numero):
            return numero
    return None


def _replaygain_valido(chave: str, valor: Any) -> bool:
    """Zero é marcador de ausência para GAIN; PEAK precisa ser positivo."""
    numero = _numero_replaygain(valor)
    if numero is None:
        return False
    if chave == "REPLAYGAIN_TRACK_GAIN":
        return numero != 0.0
    return numero > 0.0


def _medir_replaygain(file_path: str) -> tuple[Any, str]:
    """Mede EBU R128 com o FFmpeg resolvido pelo mesmo caminho do doctor."""
    from qobuz_dl.utils import encontrar_binario

    ffmpeg = encontrar_binario("ffmpeg")
    if not ffmpeg:
        return None, "FFmpeg não encontrado"

    try:
        from ultra_core.replaygain import analisar_replaygain
    except ImportError:
        return None, "atualize o ultra-core para a versão 0.8.2 ou mais recente"

    motivos: list[str] = []
    parametros: Mapping[str, inspect.Parameter]
    try:
        try:
            parametros = inspect.signature(analisar_replaygain).parameters
        except (TypeError, ValueError):
            parametros = {}
        opcoes: dict[str, Any] = {"ffmpeg": ffmpeg}
        if "on_error" in parametros:
            opcoes["on_error"] = motivos.append
        analise = analisar_replaygain(file_path, **opcoes)
    except Exception as exc:  # medição opcional: não deve impedir a correção das tags
        logger.debug(
            "Falha ao calcular ReplayGain local em %s", file_path, exc_info=True
        )
        return None, f"{type(exc).__name__}: {exc}"
    if analise is None:
        return None, motivos[-1] if motivos else (
            "FFmpeg encontrado, mas a medição falhou ou não trouxe medidas"
        )
    return analise, ""


async def _completar_replaygain_offline(
    file_path: str,
    dicionario: dict[str, Any],
    settings: Any,
    *,
    habilitado: bool = False,
) -> str:
    """Preenche somente GAIN/PEAK ausentes ou zerados no modo offline."""
    if not habilitado:
        return ""
    if getattr(settings, "no_replaygain_tag", False):
        return "não calculado: ReplayGain desativado no config.ini"

    pendentes = [
        chave
        for chave, _api_key in _REPLAYGAIN_TRACK_FIELDS
        if not _replaygain_valido(chave, dicionario.get(chave))
    ]
    if not pendentes:
        return "valores válidos já existem; nenhuma medição necessária"

    analise, motivo = await rodar("pos", _medir_replaygain, file_path)
    if analise is None:
        return f"não calculado: {motivo}; tags preservadas"

    valores = {
        "REPLAYGAIN_TRACK_GAIN": f"{analise.ganho_db:.2f} dB",
        "REPLAYGAIN_TRACK_PEAK": f"{analise.pico:.8f}",
    }
    for chave in pendentes:
        dicionario[chave] = valores[chave]
    nomes = " e ".join(chave.removeprefix("REPLAYGAIN_TRACK_") for chave in pendentes)
    return f"{nomes} calculado(s) localmente (EBU R128, -18 LUFS)"


async def _preparar_replaygain_api(
    file_path: str,
    before_tags: dict[str, list[str]],
    item: Any,
    settings: Any,
    *,
    habilitado: bool = False,
) -> tuple[Any, str]:
    """Mantém ReplayGain válido da API/arquivo e calcula só os campos faltantes."""
    if not habilitado:
        return item, ""
    if getattr(settings, "no_replaygain_tag", False):
        return item, "não calculado: ReplayGain desativado no config.ini"
    if not isinstance(item, Mapping):
        return item, "não calculado: metadados da faixa em formato inesperado"

    item_copiado = dict(item)
    audio_info_original = item.get("audio_info")
    audio_info = (
        dict(audio_info_original) if isinstance(audio_info_original, Mapping) else {}
    )
    item_copiado["audio_info"] = audio_info
    pendentes: list[tuple[str, str]] = []

    for chave, api_key in _REPLAYGAIN_TRACK_FIELDS:
        valor_api = audio_info.get(api_key)
        if _replaygain_valido(chave, valor_api):
            continue
        valor_existente = before_tags.get(chave)
        if _replaygain_valido(chave, valor_existente):
            # A API não deve apagar um valor válido que já estava no arquivo.
            audio_info[api_key] = _numero_replaygain(valor_existente)
            continue
        pendentes.append((chave, api_key))

    if not pendentes:
        return item_copiado, "valores válidos da API/arquivo preservados"

    analise, motivo = await rodar("pos", _medir_replaygain, file_path)
    if analise is None:
        return item_copiado, f"não calculado: {motivo}; tags preservadas"

    valores = {
        "REPLAYGAIN_TRACK_GAIN": analise.ganho_db,
        "REPLAYGAIN_TRACK_PEAK": analise.pico,
    }
    for chave, api_key in pendentes:
        audio_info[api_key] = valores[chave]
    nomes = " e ".join(
        chave.removeprefix("REPLAYGAIN_TRACK_") for chave, _ in pendentes
    )
    return item_copiado, f"{nomes} calculado(s) localmente (EBU R128, -18 LUFS)"


async def _normalizar_offline(
    file_path,
    settings,
    *,
    dry_run=False,
    journal=None,
    calcular_replaygain=False,
):
    """Normalização local (sem rede) de um arquivo; devolve o desfecho.

    Espelha o caminho offline do tidal: lê as tags, regrava os campos
    conhecidos pelo núcleo (número/total, link tags do COMMENT final e
    multivalorado conforme `--multi-tags`), força a ordem canônica do
    COMMENT e preserva capa e vocabulário alheio. Na simulação grava
    numa cópia temporária e compara.

    Um parse só: a leitura cacheada dá as tags e o snapshot de antes;
    a escrita é uma sessão local (tags + links legados num save,
    forçando a ordem canônica mesmo quando só reordena -- nunca pula
    o save por equivalência) e o snapshot de depois sai do objeto
    gravado, sem reler. Sem leitura/sessão (arquivo ilegível para a
    ponte), vale o caminho do núcleo publicado de sempre.
    """
    from ultra_core.tags import gravar_tags, ler_tags

    loop = asyncio.get_running_loop()

    def _ler_antes():
        leitura = leitura_cacheada_ou_none(file_path, link_tags.VOCABULARIO)
        if leitura is not None:
            return {chave: list(valores) for chave, valores in leitura.tags.items()}
        return ler_tags(file_path, link_tags.VOCABULARIO)

    antes = await rodar("scan", _ler_antes)
    dicionario = _dicionario_offline(antes, settings, caminho=file_path)
    replaygain_detalhe = await _completar_replaygain_offline(
        file_path,
        dicionario,
        settings,
        habilitado=calcular_replaygain,
    )
    before = await loop.run_in_executor(scan_executor(), snapshot_tags, file_path)
    work_path = file_path
    work_dir = None
    journal_iniciado = False
    after: dict | None = None
    try:
        if dry_run:
            work_dir = tempfile.mkdtemp(prefix="qdl_tags_offline_")
            work_path = os.path.join(work_dir, os.path.basename(file_path))
            await _aguardar_executor(loop, shutil.copy2, file_path, work_path)
        elif journal is not None:
            journal_iniciado = True
            await _aguardar_executor(loop, journal.begin, file_path)
        try:

            def _gravar():
                opcoes = metadata._opcoes_tags(
                    settings,
                    remover_chaves=metadata._chaves_removidas_por_toggle(settings),
                )
                try:
                    sessao = SessaoArquivo(
                        work_path, link_tags.VOCABULARIO, preferir_local=True
                    )
                except Exception:
                    gravar_tags(
                        work_path,
                        dicionario,
                        capa=None,
                        opcoes=opcoes,
                        vocabulario=link_tags.VOCABULARIO,
                    )
                    # Tags de link do COMMENT final, legado inclusive.
                    metadata.aplicar_link_tags_do_comentario(work_path, settings)
                    return None
                sessao.aplicar_tags(
                    dicionario, opcoes=opcoes, vocabulario=link_tags.VOCABULARIO
                )
                audio = sessao.audio
                comentario = dicionario.get("COMMENT")
                if sessao.formato == "flac":
                    metadata._aplicar_links_flac(audio, comentario, settings)
                    sessao.salvar(padding=lambda info: 8192)
                else:
                    metadata._aplicar_links_id3(audio, comentario, settings)
                    # Sem forçar a versão antiga do arquivo: a sessão
                    # já escolheu v2.4 quando há campo multivalorado
                    # (--multi-tags); salvar em v2.3 achataria os
                    # valores num texto só.
                    sessao.salvar()
                leitura_final = sessao.leitura()
                return {
                    "text": leitura_final.snapshot_texto or {},
                    "art": list(leitura_final.arte),
                }

            after = await _aguardar_executor(loop, _gravar)
        finally:
            if journal is not None and not dry_run and journal_iniciado:
                await _aguardar_executor(loop, journal.finish, file_path)
        if after is None:
            after = await _aguardar_executor(loop, snapshot_tags, work_path)
    finally:
        if work_dir:
            # No a-Shell, executar rmtree em thread trava; manter a limpeza
            # no contexto do aparelho preserva o comportamento suportado.
            # async-audit: accept[async-bloqueio] — rmtree em thread trava no a-Shell; limpar na thread do aparelho.
            shutil.rmtree(work_dir, ignore_errors=True)
    before_text = before.get("text", before)
    after_text = after.get("text", after)
    changed = changed_tag_keys(before_text, after_text)
    return {
        "changed": bool(changed),
        "changed_keys": changed,
        "before_text": before_text,
        "after_text": after_text,
        "replaygain_detail": replaygain_detalhe,
        # Evidência do arquivo (antes da reconciliação) p/ renomear
        # só o marcador sem inventar nem rebaixar.
        "evidencia_explicita": evidencia_explicita(antes),
    }


def _renomear_marcador_sync(file_path, explicito, *, dry_run, journal, raizes=()):
    """Transação síncrona da renomeação só de marcador.

    Plano completo antes de mover: proteções do nome, referências
    conhecidas de playlist (.m3u/.m3u8/.playlist_links.json) e plano
    pendente no journal. Referência não migrável preserva o caminho
    do áudio; falha ao aplicar referências desfaz o movimento.
    """
    destino, relacionados, motivo = renomear_so_marcador(
        file_path, explicito, dry_run=True
    )
    if not destino:
        return None, motivo
    plano, motivo_refs = planejar_atualizacao_referencias(
        file_path, destino, raizes=raizes
    )
    if motivo_refs:
        return None, motivo_refs
    if dry_run:
        return destino, ""
    with trava_referencias_playlist():
        # Replaneja sob a trava: outra faixa da mesma playlist pode
        # ter renomeado (e atualizado o .m3u) desde o plano inicial.
        destino, relacionados, motivo = renomear_so_marcador(
            file_path, explicito, dry_run=True
        )
        if not destino:
            return None, motivo
        plano, motivo_refs = planejar_atualizacao_referencias(
            file_path, destino, raizes=raizes
        )
        if motivo_refs:
            return None, motivo_refs
        referencias = referencias_do_plano(plano)
        planejar_journal = getattr(journal, "plan_rename", None) if journal else None
        if planejar_journal is not None and not planejar_journal(
            file_path, destino, relacionados, referencias
        ):
            return None, (
                "não foi possível registrar a renomeação para desfazer; "
                "arquivo preservado"
            )
        destino_real, relacionados_reais, motivo = renomear_para_destino(
            file_path, destino
        )
        if not destino_real:
            cancelar = getattr(journal, "cancel_rename_plan", None) if journal else None
            if cancelar is not None:
                cancelar(file_path)
            return None, motivo
        motivo_aplicar = aplicar_plano_referencias(plano)
        if motivo_aplicar:
            volta, _rel, _motivo_volta = renomear_para_destino(destino_real, file_path)
            if volta:
                cancelar = (
                    getattr(journal, "cancel_rename_plan", None) if journal else None
                )
                if cancelar is not None:
                    cancelar(file_path)
                return None, motivo_aplicar
            return None, (
                f"{motivo_aplicar}; renomeação mantida e registrada para o --undo"
            )
        if journal is not None:
            confirmar = getattr(journal, "confirm_rename", None)
            if confirmar is not None:
                confirmar(
                    file_path,
                    destino_real,
                    relacionados_reais,
                    referencias,
                )
            else:
                registrar = getattr(journal, "record_rename", None)
                if registrar is not None:
                    registrar(file_path, destino_real, relacionados_reais)
        return destino_real, ""


async def _renomear_marcador(file_path, explicito, *, dry_run, journal, raizes=()):
    """Renomeia só o marcador do nome, depois das tags gravadas.

    Devolve ``(destino_ou_None, motivo_recusa)``. No dry-run só
    confere proteções/referências e devolve o destino que seria
    usado. A espera é protegida contra cancelamento
    (``_aguardar_executor``): Ctrl+C durante o movimento aguarda a
    thread terminar a transação inteira -- plano no journal,
    movimento, referências e confirmação -- antes de propagar.
    """
    loop = asyncio.get_running_loop()
    return await _aguardar_executor(
        loop,
        functools.partial(
            _renomear_marcador_sync,
            file_path,
            explicito,
            dry_run=dry_run,
            journal=journal,
            raizes=tuple(raizes or ()),
        ),
    )


async def retag_directory(
    directory_path,
    client,
    settings,
    covers_only=False,
    tags_only=False,
    dry_run=False,
    journal=None,
    progress=None,
    force_covers=False,
    offline=False,
    limit=None,
    calcular_replaygain=False,
    json_modo=False,
):
    """``tags`` em streaming (ver o cabeçalho do módulo).

    O vigia de demora geral fica desligado durante o comando -- no
    vigia local e, pela ponte de ``configurar_demora``, no do núcleo:
    a espera aqui é a linha viva própria (5 s sem bloco, some no
    bloco), sem linha permanente de 30 s no meio dos blocos e sem
    resumo de esperas no fim (as esperas deste comando são descartadas
    do histórico). O estado anterior volta no fim, inclusive em
    Ctrl+C/pipe fechado. ``json_modo`` é o JSON explícito do comando
    (``--json``/``--progress-json`` na linha de comando): apresentação
    e viva não saem; ``progress_json`` persistente do perfil e
    ``QOBUZ_DL_DEMORA=json`` são do progresso de download/dos avisos
    de espera e não calam a prévia/resumo do ``tags``.
    """
    from qobuz_dl.auxiliares.demora import configurar_demora, vigia_padrao

    vigia = vigia_padrao()
    anterior = vigia.config.ativo
    historico = len(vigia._historico)
    duracoes = len(vigia._duracoes)
    configurar_demora(ativo=False)
    try:
        return await _retag_directory_impl(
            directory_path,
            client,
            settings,
            covers_only=covers_only,
            tags_only=tags_only,
            dry_run=dry_run,
            journal=journal,
            progress=progress,
            force_covers=force_covers,
            offline=offline,
            limit=limit,
            calcular_replaygain=calcular_replaygain,
            json_modo=json_modo,
        )
    finally:
        # Esperas deste comando não viram resumo no fim do processo.
        del vigia._historico[historico:]
        del vigia._duracoes[duracoes:]
        configurar_demora(ativo=anterior)
        vigia.limpar_linha_viva()


async def _retag_directory_impl(
    directory_path,
    client,
    settings,
    covers_only=False,
    tags_only=False,
    dry_run=False,
    journal=None,
    progress=None,
    force_covers=False,
    offline=False,
    limit=None,
    calcular_replaygain=False,
    json_modo=False,
):
    """Reescreve tags e tenta substituir capas por versoes Apple/iTunes.

    A capa existente so e alterada quando uma imagem Apple valida e baixada.
    O terminal informa, para cada faixa, se a busca encontrou a capa, se o
    download da imagem falhou ou se nenhuma correspondencia foi aceita, e
    mostra o diff exato das tags que mudaram.

    covers_only=True: preserva as tags de metadados; atualiza os links Qobuz e
    Apple no COMMENT e troca a imagem embutida quando necessário.
    tags_only=True: regrava as tags sem consultar a Apple nem atualizar links
    de serviços; a capa e os links existentes ficam como estão.
    Os dois juntos nao fazem sentido (ValueError); nenhum dos dois = ambos.

    force_covers=True: troca a capa SEMPRE que a Apple devolver uma capa
    validada, sem comparar resolucao/formato com a atual (por conta e risco
    do usuario). Nao afeta a busca: sem candidato da Apple nada muda.

    dry_run=True: SIMULA. Faz tudo (consulta o Qobuz e a Apple) mas grava numa
    COPIA temporaria de cada arquivo e mostra o diff real; a biblioteca nao e
    tocada. journal: `tags_journal.Journal` que guarda os metadados originais
    antes de cada gravacao (para `tags --undo`); None = sem registro.

    progress: `tags_progress.Progress`. Com ``enable_skip()`` ligado, arquivos
    ja processados (e inalterados desde entao) sao pulados; cada arquivo
    concluido e marcado para `--resume`/`--incremental`. Na simulacao o
    progresso so e lido, nunca gravado.

    offline=True: nao consulta o Qobuz nem a Apple (``client`` pode ser
    None): so normaliza as tags locais, como o ``--offline`` do tidal; a
    capa nao e pesquisada. limit=N: processa no maximo N arquivos (depois
    do filtro de progresso), como o ``--limit`` do tidal.
    """
    mode = resolve_mode(covers_only, tags_only)
    covers_only, tags_only = mode == "covers", mode == "tags"
    try:
        requested_workers = int(getattr(settings, "max_workers", 1) or 1)
    except (TypeError, ValueError):
        requested_workers = 1
    worker_count = max(1, min(requested_workers, MAX_TAGS_WORKERS))

    ap = ui.apresentacao()
    # Superfície limpa: Atalho e JSON explícito não recebem
    # apresentação nem linha viva (o resultado é o resumo dele / o
    # canal estruturado); --quiet cala a apresentação pelo terminal e
    # a viva aqui. `progress_json` persistente do perfil e
    # QOBUZ_DL_DEMORA=json são do progresso de download/dos avisos de
    # espera -- não pedem JSON do tags e não calam a prévia/resumo
    # (senão o --dry-run terminaria sem mostrar o que mudaria).
    suprimir = bool(json_modo) or bool(ui.estado.atalho)
    # A viva é aviso de espera: o modo do ambiente (off/quiet/json)
    # desliga a linha em texto sem calar a apresentação em stdout.
    modo_env = (
        (os.environ.get("QOBUZ_DL_DEMORA") or os.environ.get("ULTRA_CORE_DEMORA", ""))
        .strip()
        .lower()
    )
    viva_env_off = modo_env in {"off", "0", "nao", "não", "false", "quiet", "json"}
    viva = _VivaTags(
        limiar=_LIMIAR_VIVA_TAGS_S,
        ativa=not suprimir and not ui.estado.quiet and not viva_env_off,
        largura=ap.largura,
        cor=ui.color_enabled(),
        accent=ui.padrao.accent.escape,
        unicode_=ui.unicode_enabled(),
    )

    def emitir(*blocos: Any, sempre: bool = False) -> None:
        """Bloco permanente do streaming: respiro 1, flush, viva some.

        Um respiro antes de cada bloco (cabeçalho inclusive: 1 antes e
        1 depois, pois a legenda/bloco seguinte traz o dele), flush
        mesmo em pipe p/ o bloco concluído aparecer na hora e a linha
        viva limpa antes de imprimir. Atalho/JSON não recebem nada;
        --quiet cala pelo terminal.
        """
        if suprimir:
            return
        try:
            viva.registrar_bloco()
            ui.emit("")
            ap.emitir(*blocos, sempre=sempre)
            if sempre or not ui.estado.quiet:
                sys.stdout.flush()
        except BaseException:
            viva.parar()  # pipe fechado/Ctrl+C: sem viva órfã no stderr
            raise

    if covers_only and calcular_replaygain:
        if not suprimir:
            ui.warn("--calcular-replaygain não tem efeito com --covers-only.")
        calcular_replaygain = False
    if not os.path.isdir(directory_path):
        emitir(
            ap.conclusao(f"Pasta não encontrada: {directory_path}", status="erro"),
            sempre=True,
        )
        viva.parar()
        return None

    # Scan fora do loop (pool de scan): biblioteca grande não trava a
    # tela nem a linha viva antes do cabeçalho.
    viva.etapa("scan", "Varredura", "local")
    viva.iniciar()
    try:
        all_files = await rodar("scan", find_audio_files, directory_path)
    except BaseException:
        viva.parar()
        raise
    finally:
        viva.concluir_etapa("scan")
    files = [f for f in all_files if not (progress and progress.is_done(f))]
    if limit and int(limit) > 0:
        files = files[: int(limit)]
    stats: RetagStats = {
        "total": len(all_files),
        "skipped_done": len(all_files) - len(files),
        "updated": 0,
        "unchanged": 0,
        "no_id": 0,
        "not_found": 0,
        "errors": 0,
        "apple_embedded": 0,
        "apple_not_found": 0,
        "apple_failed": 0,
        "renamed": 0,
        # Para o resumo final: quais campos mais mudaram e o que houve com as capas.
        "field_changes": collections.Counter(),
        "cover_outcomes": collections.Counter(),
    }

    # Cabeçalho no desenho único: painel com conteúdo + legenda.
    pares = [ui.Par("Pasta", directory_path), ui.Par("Arquivos", len(all_files))]
    if dry_run:
        pares.append(
            ui.Par(
                "Simulação",
                "nada será gravado na sua pasta "
                "(as alterações abaixo são o que SERIA feito)",
                tom_rotulo="amarelo",
            )
        )
    if offline:
        pares.append(
            ui.Par(
                "Modo",
                "normalizar local (--offline, sem rede; capa não pesquisada)",
            )
        )
    elif covers_only:
        pares.append(
            ui.Par(
                "Modo",
                "somente capas (nenhuma tag regravada; só a capa e o "
                "trecho dela no COMMENT)",
            )
        )
    else:
        if tags_only:
            pares.append(
                ui.Par("Modo", "somente tags (a capa não é pesquisada nem alterada)")
            )
        pares.append(ui.Par("Multi-tags", multi_tags_label(settings)))
    if offline:
        pares.append(ui.Par("Capas Apple", "não pesquisadas (modo offline)"))
    elif tags_only:
        pares.append(ui.Par("Capas Apple", "desligadas (modo só tags)"))
    else:
        pares.append(ui.Par("Capas Apple", "procurando e substituindo quando validada"))
    if calcular_replaygain:
        pares.append(
            ui.Par(
                "ReplayGain local",
                "preenche GAIN/PEAK ausentes ou zerados; preserva valores válidos",
            )
        )
    pares.append(
        ui.Par(
            "Paralelismo",
            f"{worker_count} arquivos ao mesmo tempo"
            if worker_count > 1
            else "1 arquivo por vez",
        )
    )
    # Um respiro antes do painel (a linha anterior é o login/status):
    # painel com exatamente um espaço antes e um depois, sem colar.
    emitir(ap.painel("TAGS RETROATIVAS", pares=pares), _legend_lines())

    if not all_files:
        emitir(
            ap.conclusao(
                "Nenhum arquivo .flac/.mp3 encontrado na pasta.",
                status="atencao",
            )
        )
        viva.parar()
        return stats

    if stats["skipped_done"]:
        emitir(
            ap.texto(
                f"{stats['skipped_done']} arquivo(s) já processados e sem "
                "alteração serão pulados (rode sem --incremental/--resume "
                "para refazer tudo)."
            )
        )
    if not files:
        emitir(ap.conclusao("Nada a fazer: todos os arquivos já foram processados."))
        viva.parar()
        if progress and not dry_run:
            progress.start(keep_done=True)
            progress.finish()
        return stats

    loop = asyncio.get_running_loop()
    album_cache: dict[str, Any] = {}
    # Capa decidida UMA vez por álbum Qobuz (chave = ID do álbum): single,
    # álbum, edição Deluxe e coletânea têm IDs diferentes e nunca se misturam.
    album_decisions: dict[str, CoverDecision] = {}
    album_locks: dict[str, asyncio.Lock] = {}
    track_results: dict[
        str, tuple[Optional[str], Optional[str], Optional[str]]
    ] = {}  # faixa -> (url, fonte, motivo), da votação
    track_cover_locks: dict[str, asyncio.Lock] = {}
    shared_holder: dict[str, Optional[CoverDecision]] = {"decision": None}
    # Streaming na ordem certa por álbum: o pool processa em paralelo
    # e conclui fora de ordem, mas os blocos saem agrupados por álbum
    # (painel ÁLBUM uma vez, antes das faixas dele, faixas na ordem do
    # lote dentro do álbum), com flush assim que a vez chega. Quem
    # conclui antes espera a vez SEM segurar o worker (o bloco fica
    # guardado e sai quando o anterior sai -- segurar o worker
    # travaria o pool esperando item ainda na fila). A ordem é
    # decidida pelo ID do álbum nas tags (sem ID, pela pasta) e
    # corrigida na chegada do bloco: faixa só com ID de faixa entra
    # no grupo do álbum resolvido pelo Qobuz (a mesma identidade do
    # painel), sem pré-resolver o lote inteiro antes do streaming.
    # Bloco de grupo posterior espera item ainda não recebido que
    # pode entrar em grupo anterior (sem ID local); quem conclui
    # antes espera a vez SEM segurar o worker.
    if offline:
        album_ids_lote: list = [None] * len(files)
    else:
        album_ids_lote = await rodar(
            "scan", lambda: [extract_album_id(caminho) for caminho in files]
        )
    grupo_inicial: dict[int, str] = {}
    ordem_grupo: dict[str, int] = {}
    sem_id_local: set[int] = set()
    for posicao, caminho in enumerate(files, 1):
        album_id = (
            album_ids_lote[posicao - 1] if posicao <= len(album_ids_lote) else None
        )
        if album_id:
            grupo = f"album:{album_id}"
        else:
            grupo = f"pasta:{os.path.dirname(str(caminho))}"
            if not offline:
                sem_id_local.add(posicao)
        grupo_inicial[posicao] = grupo
        ordem_grupo.setdefault(grupo, posicao)
    grupo_atual = dict(grupo_inicial)
    paineis_emitidos: set[str] = set()
    trava_emissao = asyncio.Lock()
    blocos_prontos: dict[int, tuple] = {}
    blocos_recebidos: set[int] = set()
    blocos_emitidos: set[int] = set()

    def _lock_for(locks: dict[str, asyncio.Lock], key: Any) -> asyncio.Lock:
        return locks.setdefault(str(key), asyncio.Lock())

    def _sem_marcador_no_indice(linhas: list[str]) -> list[str]:
        """Remove `[+]`/`[-]`/`[!]` antes de `[03/16]` no modo tags, mantendo a cor."""
        if not linhas:
            return linhas
        primeira = re.sub(
            r"^(\s*)((?:\x1b\[[0-9;]*m)*)\[[+\-!]\](\x1b\[0m)?\s+(\[\d+/\d+\])",
            lambda m: f"{m.group(1)}{m.group(2)}{m.group(4)}{m.group(3) or ''}",
            linhas[0],
        )
        return [primeira, *linhas[1:]]

    def _drenar_blocos() -> None:
        """Emite os blocos prontos na ordem, sem custo cúbico.

        Só o menor bloco pronto pode sair (se ele está bloqueado por
        item não recebido, os seguintes também estão); os agregados
        dos não recebidos são calculados uma vez por drenagem.
        """
        if not blocos_prontos:
            return
        primeira_ordem = min(ordem_grupo.values(), default=1)
        menor_ordem_nao_recebido = None
        menor_indice_por_ordem: dict[int, int] = {}
        sem_id_restantes = 0
        menor_sem_id = None
        for outro in range(1, len(files) + 1):
            if outro in blocos_recebidos or outro in blocos_emitidos:
                continue
            ordem_outro = ordem_grupo[grupo_inicial[outro]]
            if (
                menor_ordem_nao_recebido is None
                or ordem_outro < menor_ordem_nao_recebido
            ):
                menor_ordem_nao_recebido = ordem_outro
            atual = menor_indice_por_ordem.get(ordem_outro)
            if atual is None or outro < atual:
                menor_indice_por_ordem[ordem_outro] = outro
            if outro in sem_id_local:
                sem_id_restantes += 1
                if menor_sem_id is None or outro < menor_sem_id:
                    menor_sem_id = outro
        while blocos_prontos:
            indice = min(
                blocos_prontos,
                key=lambda i: (ordem_grupo[grupo_atual[i]], i),
            )
            ordem_i = ordem_grupo[grupo_atual[indice]]
            bloqueado = (
                menor_ordem_nao_recebido is not None
                and (
                    menor_ordem_nao_recebido < ordem_i
                    or (
                        menor_ordem_nao_recebido == ordem_i
                        and menor_indice_por_ordem[ordem_i] < indice
                    )
                )
            ) or (
                sem_id_restantes > 0
                and menor_sem_id is not None
                and (ordem_i > primeira_ordem or menor_sem_id < indice)
            )
            if bloqueado:
                return
            painel_item, linhas_item = blocos_prontos.pop(indice)
            blocos_emitidos.add(indice)
            if painel_item is not None and painel_item[0] not in paineis_emitidos:
                paineis_emitidos.add(painel_item[0])
                if painel_item[1]:
                    emitir(painel_item[1], linhas_item)
                    continue
            emitir(linhas_item)

    async def _registrar_grupo(index, album_key) -> None:
        """Identidade do álbum assim que resolvida, antes da capa.

        Faixa sem ID local deixa de bloquear grupos aos quais não
        pertence enquanto tags/capa ainda processam; a fila é
        reavaliada na hora.
        """
        if not album_key:
            return
        async with trava_emissao:
            grupo = f"album:{album_key}"
            grupo_atual[index] = grupo
            ordem_grupo[grupo] = min(ordem_grupo.get(grupo, index), index)
            sem_id_local.discard(index)
            _drenar_blocos()

    async def _bloco(index, name, status, detalhes=(), diffs=(), painel=None):
        """Bloco por faixa concluída, na ordem certa por álbum.

        ``painel=(chave_do_álbum, linhas)`` sai junto do primeiro
        bloco exibido do álbum, uma vez só, e a chave também fixa o
        grupo da faixa (álbum resolvido, não a pasta). Índice
        ``[03/16]`` da posição no lote, com zero. Bloco fora da vez
        fica guardado (worker livre p/ o próximo item) e sai com
        flush quando os anteriores saem -- streaming, sem esperar o
        lote fechar.
        """
        linhas = _sem_marcador_no_indice(
            ap.bloco_item(
                ui.BlocoItem(
                    name,
                    status=status,
                    detalhes=list(detalhes),
                    diffs=list(diffs),
                    indice=f"[{ui.format_index(index, len(files))}]",
                )
            )
        )
        async with trava_emissao:
            if index in blocos_recebidos:
                return  # erro ao emitir não duplica o bloco do item
            blocos_recebidos.add(index)
            sem_id_local.discard(index)
            if painel is not None and painel[0]:
                grupo = f"album:{painel[0]}"
                grupo_atual[index] = grupo
                ordem_grupo[grupo] = min(ordem_grupo.get(grupo, index), index)
            blocos_prontos[index] = (painel, linhas)
            _drenar_blocos()

    http_session = make_client(
        follow_redirects=True,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0 Safari/537.36"
            )
        },
    )

    work_dir = tempfile.mkdtemp(prefix="qdl_dry_" if dry_run else "qdl_tags_")
    track_progress = progress if (progress and not dry_run) else None
    if track_progress:
        # Execução completa zera a lista; retomar/incremental mantém o que já foi feito.
        track_progress.start(keep_done=track_progress._skip_enabled)
    completed = False

    try:

        async def process_file(index, file_path):
            chave_viva = f"item-{index}"

            def etapa_item(nome, provedor, teto=None):
                viva.etapa(chave_viva, nome, provedor, teto)

            etapa_item("Tags", "local" if offline else "Qobuz")
            try:
                await _process_file(index, file_path, etapa_item)
            finally:
                viva.concluir_etapa(chave_viva)

        async def _process_file(index, file_path, etapa_item):
            name = os.path.basename(file_path)

            if offline:
                # Sem rede e sem login: normaliza o que já está no arquivo
                # (capa preservada; --covers-only não tem o que fazer aqui).
                if covers_only:
                    stats["unchanged"] += 1
                    # Progresso antes do bloco: o arquivo já concluiu;
                    # se o pipe fechar ao imprimir, a retomada não repete.
                    if track_progress:
                        track_progress.mark(file_path, "not_searched")
                    await _bloco(
                        index,
                        name,
                        "inalterado",
                        [
                            ui.Par(
                                "Resultado",
                                "sem alterações (offline: capa não "
                                "pesquisada, nada a fazer no modo só capas)",
                            )
                        ],
                    )
                    return
                # Todos os caminhos em que não é definido saem por `return`;
                # o valor inicial só silencia o possibly-undefined do mypy
                # (try/except/finally).
                resultado: Any = None
                etapa_item("Gravação", "local")
                try:
                    resultado = await _normalizar_offline(
                        file_path,
                        settings,
                        dry_run=dry_run,
                        journal=journal if not dry_run else None,
                        calcular_replaygain=calcular_replaygain,
                    )
                except Exception as exc:
                    stats["errors"] += 1
                    await _bloco(
                        index,
                        name,
                        "erro",
                        [ui.Par("Erro", f"ao normalizar: {exc}")],
                    )
                    return
                changed_keys = resultado["changed_keys"]
                # Renomeia só o marcador a partir da evidência do
                # arquivo: explícita ganha um 🅴; sem evidência/limpa
                # nunca rebaixa (só colapsa repetição/[E]).
                evidencia = resultado.get("evidencia_explicita")
                destino_nome, motivo_nome = await _renomear_marcador(
                    file_path,
                    True if evidencia is True else None,
                    dry_run=dry_run,
                    journal=journal if not dry_run else None,
                    raizes=(
                        directory_path,
                        getattr(settings, "default_folder", None),
                        getattr(settings, "library_root", None),
                    ),
                )
                if destino_nome:
                    stats["renamed"] += 1
                if resultado["changed"] or destino_nome:
                    stats["updated"] += 1
                    for changed_key in changed_keys:
                        stats["field_changes"][changed_key] += 1
                else:
                    stats["unchanged"] += 1
                state_color, state_text = _file_state(
                    bool(changed_keys) or bool(destino_nome), False, bool(motivo_nome)
                )
                if dry_run:
                    state_text += " [simulação]"
                tags_text = (
                    f"normalizadas ({len(changed_keys)} campo"
                    f"{'s' if len(changed_keys) != 1 else ''})"
                    if changed_keys
                    else "já estavam normalizadas"
                )
                # Progresso antes do bloco: o arquivo já concluiu;
                # se o pipe fechar ao imprimir, a retomada não repete.
                # Renomeado marca pelo nome novo (incremental não repete).
                if track_progress:
                    track_progress.mark(
                        destino_nome if destino_nome and not dry_run else file_path,
                        "not_searched",
                    )
                await _bloco(
                    index,
                    name,
                    _status_do_estado(
                        bool(changed_keys) or bool(destino_nome),
                        False,
                        bool(motivo_nome),
                    ),
                    [
                        ui.Par("Resultado", state_text),
                        ui.Par("Tags", tags_text),
                        *(
                            [
                                ui.Par(
                                    "Arquivo",
                                    (
                                        "renomearia só o marcador: "
                                        if dry_run
                                        else "renomeado só o marcador: "
                                    )
                                    + f"{name} -> {os.path.basename(destino_nome)}",
                                )
                            ]
                            if destino_nome
                            else (
                                [
                                    ui.Par(
                                        "Arquivo",
                                        f"não renomeado ({motivo_nome})",
                                    )
                                ]
                                if motivo_nome
                                else []
                            )
                        ),
                        ui.Par("Capa", "não pesquisada (modo offline)"),
                        *(
                            [ui.Par("ReplayGain", resultado["replaygain_detail"])]
                            if calcular_replaygain
                            else []
                        ),
                        *(
                            [sinal]
                            if (
                                sinal := (
                                    _sinal_letra_plain(resultado["after_text"])
                                    or _sinal_letra_fora_do_alvo(
                                        resultado["after_text"], settings
                                    )
                                )
                            )
                            is not None
                            else []
                        ),
                    ],
                    diffs=(
                        diff_campos(resultado["before_text"], resultado["after_text"])
                        if changed_keys
                        else ()
                    ),
                )
                return

            # IDs da faixa e do álbum num job só do pool de scan (antes
            # eram dois hops ao executor padrão, um atrás do outro).
            track_id, album_id = await rodar(
                "scan",
                lambda caminho: (
                    extract_track_id(caminho),
                    extract_album_id(caminho),
                ),
                file_path,
            )

            if not track_id:
                stats["no_id"] += 1
                await _bloco(
                    index,
                    name,
                    "atencao",
                    [ui.Par("Resultado", "sem ID Qobuz nas tags")],
                )
                return

            resolved: tuple | None = None

            etapa_item("Tags", "Qobuz")
            try:
                # Sem lock por álbum: _fetch_album deduplica em voo e o
                # cliente deduplica track/get; faixas do mesmo álbum
                # resolvem em paralelo reaproveitando a mesma busca.
                resolved = await _resolve_metadata(
                    client,
                    track_id,
                    album_id,
                    album_cache,
                )
            except Exception as exc:
                stats["errors"] += 1
                await _bloco(
                    index,
                    name,
                    "erro",
                    [ui.Par("Erro", f"ao consultar o Qobuz: {exc}")],
                )
                return

            if not resolved:
                stats["not_found"] += 1
                await _bloco(
                    index,
                    name,
                    "atencao",
                    [
                        ui.Par(
                            "Resultado",
                            f"faixa {track_id} não encontrada no Qobuz",
                        )
                    ],
                )
                return

            item, album, istrack = resolved
            name = _display_track_name(item, album, file_path)
            extension = os.path.splitext(file_path)[1].lower()
            tag_function = (
                metadata.tag_mp3 if extension == ".mp3" else metadata.tag_flac
            )
            root_dir = os.path.dirname(file_path)
            # Na simulação nem a capa temporária da Apple toca a pasta do usuário.
            dl_dir = work_dir

            cover_path = None  # Optional[str]
            cover_source = None  # Optional[str]
            # cover_outcome: replaced | kept | no_compare | not_found | download_failed |
            # embed_failed | error | not_searched (define cor e texto no log);
            # cover_status: detalhe em texto, mostrado abaixo da linha de capa.
            cover_outcome = "not_searched"
            cover_status = "não pesquisada"
            apple_diagnostic = None
            shared_cover = False  # True: o arquivo pertence ao álbum, não a esta faixa
            album_key = str(album.get("id") or "")
            # Streaming: identidade conhecida já libera a fila de
            # exibição, sem esperar tags/capa desta faixa.
            await _registrar_grupo(index, album_key)

            apple_cover_url = apple_cover_source = apple_diagnostic = None
            album_cover_reused = False
            if not tags_only:
                from qobuz_dl.apple.cover import PRAZO_BUSCA_CAPA_APPLE_S

                etapa_item("Capa", "Apple", PRAZO_BUSCA_CAPA_APPLE_S)
            try:
                album_decision: Optional[CoverDecision] = None
                if album_key and not tags_only:
                    async with _lock_for(album_locks, album_key):
                        album_decision = album_decisions.get(album_key)
                        if album_decision is None:
                            album_decision = await _decide_album_cover(
                                album, http_session, track_results
                            )
                            album_decisions[album_key] = album_decision
                        cover_url = album_decision.get("url")
                        if cover_url:
                            path = album_decision.get("path")
                            album_cover_reused = bool(path and os.path.isfile(path))
                            if not album_cover_reused:
                                if worker_count == 1:
                                    previous = shared_holder["decision"]
                                    if (
                                        previous is not None
                                        and previous is not album_decision
                                    ):
                                        await rodar(
                                            "escrita", _discard_shared_cover, previous
                                        )
                                path = await _download_apple_cover(
                                    http_session, cover_url, dl_dir
                                )
                                album_decision["path"] = path
                                if worker_count == 1:
                                    shared_holder["decision"] = (
                                        album_decision if path else None
                                    )

                if album_decision and album_decision.get("url"):
                    apple_cover_url = album_decision["url"]
                    apple_cover_source = album_decision.get("source")
                    apple_diagnostic = None
                elif not tags_only and not (album_key and album_decision is not None):
                    track_key = str(item.get("id") or track_id)
                    async with _lock_for(track_cover_locks, track_key):
                        cached = track_results.get(track_key)
                        if cached is None:
                            cached = await _fetch_apple_cover_for_track(
                                item,
                                album,
                                http_session,
                            )
                            track_results[track_key] = cached
                    (
                        apple_cover_url,
                        apple_cover_source,
                        apple_diagnostic,
                    ) = cached
                    album_decision = None
                elif album_decision is not None:
                    apple_diagnostic = (
                        album_decision.get("note")
                        or "busca única por álbum sem capa validada; capa atual mantida"
                    )

                if tags_only:
                    # Modo só tags: a Apple não é consultada e a capa fica como está.
                    cover_status = "não pesquisada (modo só tags)"

                elif (
                    not isinstance(apple_cover_url, str) or not apple_cover_url.strip()
                ):
                    cover_outcome = (
                        "error"
                        if album_decision and album_decision.get("retry")
                        else "not_found"
                    )
                    cover_status = (
                        apple_diagnostic or "nenhum candidato passou pelos filtros"
                    )
                    if cover_outcome == "error":
                        stats["apple_failed"] += 1
                    else:
                        stats["apple_not_found"] += 1

                elif album_decision:
                    # Capa do álbum: baixada uma vez e reaproveitada pelas
                    # demais faixas; será removida ao fim dos workers.
                    path = album_decision.get("path")
                    reused = album_cover_reused
                    if path:
                        cover_path = path
                        shared_cover = True
                        cover_source = apple_cover_source or "Apple/iTunes"
                        size_kib = max(1, os.path.getsize(path) // 1024)
                        cover_status = (
                            f"capa do álbum reaproveitada ({size_kib} KiB)"
                            if reused
                            else f"capa do álbum baixada ({size_kib} KiB)"
                        )
                    else:
                        cover_outcome = "download_failed"
                        cover_status = (
                            "a imagem encontrada na Apple não pôde ser baixada"
                        )
                        stats["apple_failed"] += 1

                else:
                    cover_path = await _download_apple_cover(
                        http_session,
                        apple_cover_url,
                        dl_dir,
                    )

                    if cover_path:
                        cover_source = apple_cover_source or "Apple/iTunes"
                        size_kib = max(1, os.path.getsize(cover_path) // 1024)
                        cover_status = f"capa baixada ({size_kib} KiB)"
                    else:
                        cover_outcome = "download_failed"
                        cover_status = (
                            "a imagem encontrada na Apple não pôde ser baixada"
                        )
                        stats["apple_failed"] += 1

            except Exception as exc:
                cover_outcome = "error"
                cover_status = f"{type(exc).__name__}: {exc}"
                stats["apple_failed"] += 1
                logger.warning(
                    "Falha ao obter capa Apple para '%s': %s",
                    file_path,
                    exc,
                    exc_info=True,
                )

            # Preserva a capa atual quando a candidata Apple não tem resolução
            # superior. A comparação é conservadora: em caso de dúvida, não troca.
            if cover_path and force_covers:
                should_replace, compare_reason = True, None
                cover_status = (
                    f"{cover_status} | troca forçada (sem comparar com a atual)"
                )
            elif cover_path:
                should_replace, compare_reason = await rodar(
                    "pos", _compare_covers, file_path, cover_path
                )
            else:
                should_replace, compare_reason = True, None
            if cover_path and not should_replace:
                if not shared_cover:
                    try:
                        await rodar("escrita", os.remove, cover_path)
                    except OSError:
                        # Limpeza best-effort: o arquivo pode já ter sumido.
                        pass
                cover_path = None
                cover_source = None
                if compare_reason == "not_square":
                    cover_outcome = "kept_shape"
                    cover_status = (
                        "A capa da Apple não é quadrada e a atual é -- a atual "
                        "foi preservada"
                    )
                elif compare_reason == "unreadable":
                    cover_outcome = "no_compare"
                    cover_status = (
                        "Não foi possível ler as dimensões da capa (da Apple ou da "
                        "atual) -- por segurança a capa atual foi preservada"
                    )
                else:
                    cover_outcome = "kept"
                    cover_status = (
                        "Capa existente preservada (candidata não é superior)"
                    )

            before = await loop.run_in_executor(
                scan_executor(), snapshot_tags, file_path
            )
            item_para_tags = item
            replaygain_detalhe = ""
            if calcular_replaygain and not covers_only:
                try:
                    from ultra_core.tags import ler_tags

                    def _tags_rg():
                        leitura = leitura_cacheada_ou_none(
                            file_path, link_tags.VOCABULARIO
                        )
                        if leitura is not None:
                            return {
                                chave: list(valores)
                                for chave, valores in leitura.tags.items()
                            }
                        return ler_tags(file_path, link_tags.VOCABULARIO)

                    before_rg = await rodar("scan", _tags_rg)
                    item_para_tags, replaygain_detalhe = await _preparar_replaygain_api(
                        file_path,
                        before_rg,
                        item,
                        settings,
                        habilitado=True,
                    )
                except Exception as exc:
                    logger.debug(
                        "Não foi possível preparar ReplayGain local em %s",
                        file_path,
                        exc_info=True,
                    )
                    replaygain_detalhe = (
                        f"não calculado: {type(exc).__name__}: {exc}; tags preservadas"
                    )

            work_path = file_path  # arquivo que de fato recebe a gravação
            after: dict | None = None
            journal_iniciado = False

            try:
                # Journal.begin/finish são seguros em paralelo (pending por
                # arquivo): a gravação não fica mais serializada pela trava.
                if dry_run:
                    # Simulação: grava numa cópia e compara com o original.
                    assert work_dir
                    descriptor, work_path = tempfile.mkstemp(
                        prefix=f"qdl_dry_{index:05d}_",
                        suffix=os.path.splitext(file_path)[1],
                        dir=work_dir,
                    )
                    os.close(descriptor)
                    await _aguardar_executor(loop, shutil.copy2, file_path, work_path)
                elif journal is not None:
                    try:
                        journal_iniciado = True
                        await _aguardar_executor(loop, journal.begin, file_path)
                    except Exception as exc:
                        raise RuntimeError(
                            "não foi possível guardar o backup para desfazer "
                            f"({exc}); o arquivo NÃO foi alterado"
                        ) from exc

                etapa_item("Gravação", "local")
                resultado_tag: dict = {}
                if covers_only:
                    # Modo "so capas": nenhuma tag e regravada; so a imagem
                    # (e a origem da capa no comentario) quando ha capa
                    # nova, e os links Qobuz/Apple NA MESMA sessão/save
                    # -- mesmo com a capa mantida ou sem imagem nova,
                    # sem abrir/salvar o arquivo duas vezes. Falha só
                    # de links não invalida a capa (isolada lá dentro).
                    embedded = await _aguardar_executor(
                        loop,
                        functools.partial(
                            metadata.replace_cover_only,
                            work_path,
                            cover_path,
                            cover_source=cover_source,
                            settings=settings,
                            qobuz_album=album,
                            qobuz_item=item,
                        ),
                    )
                    if cover_path and not embedded:
                        cover_source = None
                        cover_outcome = "embed_failed"
                        cover_status = "a gravação da imagem no arquivo falhou"
                        stats["apple_failed"] += 1
                else:
                    await _aguardar_executor(
                        loop,
                        functools.partial(
                            tag_function,
                            work_path,
                            root_dir,
                            work_path,
                            item_para_tags,
                            album,
                            istrack,
                            bool(cover_path),
                            settings=settings,
                            embed_cover_path=cover_path,
                            cover_source=cover_source,
                            # Sem capa nova, mantem no comentario as linhas de
                            # capa que ja estavam la (senao o retag as apagava).
                            preserve_cover_info=True,
                            include_service_links=not tags_only,
                            resultado_out=resultado_tag,
                        ),
                    )

                # Snapshot de depois do objeto já gravado quando a
                # gravação o devolveu; senão, leitura (cacheada).
                after = resultado_tag.get("snapshot") or await _aguardar_executor(
                    loop, snapshot_tags, work_path
                )

            except Exception as exc:
                stats["errors"] += 1
                await _bloco(
                    index,
                    name,
                    "erro",
                    [ui.Par("Erro", f"ao gravar tags: {exc}")],
                )
                logger.debug("Falha ao gravar tags", exc_info=True)
                return

            finally:
                # Só fecha o journal quem abriu a transação (com o lock):
                # cancelado esperando o lock, fechar aqui descartaria o
                # backup do arquivo que outro worker está gravando.
                if journal is not None and not dry_run and journal_iniciado:
                    try:
                        await _aguardar_executor(loop, journal.finish, file_path)
                    except Exception as exc:  # noqa: BLE001
                        logger.debug(
                            "Falha ao fechar o registro de %s: %s", file_path, exc
                        )
                if dry_run and work_path != file_path:
                    try:
                        await rodar("escrita", os.remove, work_path)
                    except OSError:
                        # Limpeza best-effort: o arquivo pode já ter sumido.
                        pass
                if cover_path and not shared_cover:
                    try:
                        await rodar("escrita", os.remove, cover_path)
                    except OSError as exc:
                        logger.debug(
                            "Falha ao remover capa temporária '%s': %s",
                            cover_path,
                            exc,
                        )
            if cover_source:
                stats["apple_embedded"] += 1
                cover_outcome = "replaced"

            # Renomeia só o marcador pelo parental_warning da API
            # (explícita: exatamente um 🅴; limpa: nenhum), com as
            # proteções de renomear_so_marcador. Só-capas não toca
            # tags nem nome. Dry-run só mostra o que faria.
            destino_nome = None
            motivo_nome = ""
            if not covers_only:
                destino_nome, motivo_nome = await _renomear_marcador(
                    file_path,
                    bool(item.get("parental_warning")),
                    dry_run=dry_run,
                    journal=journal if not dry_run else None,
                    raizes=(
                        directory_path,
                        getattr(settings, "default_folder", None),
                        getattr(settings, "library_root", None),
                    ),
                )
                if destino_nome:
                    stats["renamed"] += 1

            # Os snapshots reais usam as chaves "text" e "art". Alguns
            # chamadores/testes podem fornecer diretamente o mapa de tags;
            # nesse caso, comparar .get("text") compara None com None e perde
            # alterações reais.
            before_text = before.get("text", before)
            after_text = after.get("text", after)
            # No modo "so capas" as tags nao sao tocadas: a unica diferenca
            # possivel no COMMENT e a origem/tamanho da capa nova.
            # Só conta mudança de VERDADE (`changed_tag_keys`): no COMMENT,
            # valor de slot novo e a canonicalização forçada do endereço
            # fixo contam; espaço nas pontas não.
            changed_keys = (
                [] if covers_only else changed_tag_keys(before_text, after_text)
            )
            tags_changed = bool(changed_keys)
            only_format = (
                not covers_only and not tags_changed and (before_text != after_text)
            )
            cover_changed = before.get("art", []) != after.get("art", [])

            if tags_changed or cover_changed or destino_nome:
                stats["updated"] += 1
            else:
                stats["unchanged"] += 1
            for changed_key in changed_keys:
                stats["field_changes"][changed_key] += 1
            if not tags_only:
                stats["cover_outcomes"][cover_outcome] += 1

            state_color, state_text = _file_state(
                tags_changed or bool(destino_nome),
                cover_changed,
                cover_outcome in _COVER_ATTENTION or bool(motivo_nome),
            )
            if dry_run:
                state_text += " [simulação]"

            # Painel do álbum no desenho único: uma vez por álbum,
            # junto do primeiro item concluído dele (ver _bloco).
            painel = None
            if album_key:
                header_rows = _album_header_rows(album, album_decisions.get(album_key))
                if header_rows:
                    painel = (album_key, ap.painel("ÁLBUM", pares=header_rows))

            if covers_only:
                tags_text = "não tocadas (modo só capas)"
            elif tags_changed:
                changed = len(changed_keys)
                tags_text = (
                    f"alteradas ({changed} campo{'s' if changed != 1 else ''})"
                    if changed
                    else "alteradas"
                )
            elif only_format:
                tags_text = "já estavam corretas (só o formato foi ajustado)"
            else:
                tags_text = "já estavam corretas"
            if tags_only:
                cover_text = "não tocada (modo só tags)"
            else:
                _cover_color, cover_text = _cover_line(
                    cover_outcome, cover_changed, cover_source
                )
            detalhes = [
                ui.Par("Resultado", state_text),
                ui.Par("Tags", tags_text),
                *(
                    [
                        ui.Par(
                            "Arquivo",
                            (
                                "renomearia só o marcador: "
                                if dry_run
                                else "renomeado só o marcador: "
                            )
                            + f"{os.path.basename(file_path)} -> "
                            f"{os.path.basename(destino_nome)}",
                        )
                    ]
                    if destino_nome
                    else (
                        [ui.Par("Arquivo", f"não renomeado ({motivo_nome})")]
                        if motivo_nome
                        else []
                    )
                ),
                ui.Par("Capa", cover_text),
            ]
            if calcular_replaygain:
                detalhes.append(ui.Par("ReplayGain", replaygain_detalhe))
            detalhes += _cover_detail_lines(
                cover_outcome, cover_source, cover_status, ap.largura
            )
            sinal_letra = _sinal_letra_plain(after_text) or _sinal_letra_fora_do_alvo(
                after_text, settings
            )
            if sinal_letra is not None:
                detalhes.append(sinal_letra)
            # Progresso antes do bloco: o arquivo já foi gravado; se o
            # pipe fechar ao imprimir, a retomada não repete o concluído.
            # Renomeado marca pelo nome novo (incremental não repete).
            if track_progress:
                track_progress.mark(
                    destino_nome if destino_nome and not dry_run else file_path,
                    None if tags_only else cover_outcome,
                )
            await _bloco(
                index,
                name,
                _status_do_estado(
                    tags_changed or bool(destino_nome),
                    cover_changed,
                    cover_outcome in _COVER_ATTENTION or bool(motivo_nome),
                ),
                detalhes,
                diffs=(
                    diff_campos(before_text, after_text)
                    if tags_changed and not covers_only
                    else ()
                ),
                painel=painel,
            )

        async def process_worker(_worker_index: int, entry: tuple[int, str]) -> None:
            index, file_path = entry
            name = os.path.basename(file_path)
            try:
                await process_file(index, file_path)
            except (asyncio.CancelledError, BrokenPipeError):
                raise
            except Exception as exc:
                stats["errors"] += 1
                await _bloco(
                    index,
                    name,
                    "erro",
                    [ui.Par("Erro", f"inesperado ao processar: {exc}")],
                )
                logger.exception("Falha inesperada ao processar %s", file_path)

        # Pool do núcleo (ultra-core 0.9.1, direto): workers fixos + fila
        # limitada com backpressure, igual aos downloads e ao retroativo
        # de letras.
        # A falha de um arquivo já é tratada dentro do worker (conta em
        # stats["errors"] e o lote segue); cancelamento propaga e pipe
        # fechado (BrokenPipe ao imprimir o bloco) é fatal: para o lote
        # em vez de regravar a pasta toda sem leitor.
        await run_pool(
            enumerate(files, 1),
            process_worker,
            workers=worker_count,
            queue_size=worker_count * 2,
            is_fatal=lambda exc: isinstance(exc, BrokenPipeError),
        )
        completed = True
        if track_progress:
            track_progress.finish()

        counts: Mapping[str, object] = stats
        linhas_resumo = []
        for text_label, key, tom, explanation in (
            (
                "Arquivos analisados",
                "total",
                "cinza",
                "faixas .flac/.mp3 encontradas na pasta",
            ),
            (
                "Seriam atualizados" if dry_run else "Atualizados",
                "updated",
                "verde",
                "faixas com tags e/ou capa alteradas",
            ),
            (
                "Já corretos",
                "unchanged",
                "cinza",
                "faixas que já estavam como deveriam",
            ),
            (
                "Pulados (já feitos)",
                "skipped_done",
                "cinza",
                "processados antes e sem alteração (--incremental/--resume)",
            ),
            (
                "Sem ID Qobuz",
                "no_id",
                "amarelo",
                "sem ID nas tags: não dá para corrigir sozinho",
            ),
            (
                "Não encontrados",
                "not_found",
                "amarelo",
                "ID não encontrado na Qobuz",
            ),
            (
                "Capas que seriam trocadas" if dry_run else "Capas Apple embutidas",
                "apple_embedded",
                "verde",
                "faixas que receberiam a capa da Apple"
                if dry_run
                else "faixas que receberam a capa da Apple",
            ),
            (
                "Capas Apple não encontradas",
                "apple_not_found",
                "amarelo",
                "sem capa válida na Apple (capa atual mantida)",
            ),
            (
                "Falhas na etapa Apple",
                "apple_failed",
                "amarelo",
                "capa achada, mas o download/gravação falhou",
            ),
            (
                "Seriam renomeados (só marcador)"
                if dry_run
                else "Renomeados (só marcador)",
                "renamed",
                "verde",
                "nome do arquivo ajustado p/ exatamente um 🅴 (ou nenhum, se limpa)",
            ),
            (
                "Erros",
                "errors",
                "vermelho",
                "falhas ao consultar o Qobuz ou gravar tags",
            ),
        ):
            if (tags_only or offline) and key.startswith("apple_"):
                continue  # sem etapa Apple neste modo
            if key in ("skipped_done", "renamed") and not counts[key]:
                continue  # só aparece quando houve pulados/renomeados
            value = counts[key]
            linhas_resumo.append(
                ui.LinhaResumo(
                    text_label,
                    value,
                    explanation,
                    tom=tom if value else "cinza",
                )
            )

        comando = ""
        rotulo_comando = "Para aplicar de verdade"
        sufixo_comando = ""
        if journal is not None and not dry_run and journal.recorded:
            comando = f"qobuz-dl tags --undo {journal.run_id}"
            rotulo_comando = "Para desfazer"
            sufixo_comando = (
                f"({journal.recorded} arquivo"
                f"{'s' if journal.recorded != 1 else ''} com backup)"
            )
        elif dry_run and stats["updated"]:
            comando = "mesmo comando, sem --dry-run"

        emitir(
            ap.resumo(
                f"Resumo{' da simulação' if dry_run else ''}",
                linhas_resumo,
                conclusao=(
                    "Simulação concluída -- nenhum arquivo foi alterado."
                    if dry_run
                    else "Correção de tags concluída."
                ),
                comando=comando,
                rotulo_comando=rotulo_comando,
                sufixo_comando=sufixo_comando,
            )
        )

        detalhes_resumo = _summary_detail_lines(stats, tags_only or offline, dry_run)
        if detalhes_resumo:
            emitir(detalhes_resumo)

        if stats["no_id"] and not offline:
            emitir(
                ap.conclusao(
                    "Arquivos sem ID Qobuz não podem ser corrigidos automaticamente.",
                    status="atencao",
                )
            )
        if journal is not None and not dry_run and journal.unbacked:
            emitir(
                ap.conclusao(
                    f"{journal.unbacked} arquivo(s) de formato não "
                    "reconhecido ficaram sem backup para desfazer.",
                    status="atencao",
                )
            )

        return stats

    finally:
        viva.parar()  # fim/Ctrl+C/pipe fechado: sem linha viva órfã
        if track_progress and not completed:
            track_progress.save()
        for decision in album_decisions.values():
            await rodar("escrita", _discard_shared_cover, decision)
        # Síncrono de propósito: `shutil.rmtree` em thread TRAVA no a-Shell.
        # async-audit: accept[async-bloqueio] — no a-Shell, rmtree em worker trava; preservar limpeza local.
        shutil.rmtree(work_dir, ignore_errors=True)
        await http_session.aclose()
