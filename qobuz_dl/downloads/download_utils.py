# ============================================================================
# download_utils.py -- funções puras/isoladas extraídas de downloader.py.
#
# Passo 1 da quebra de downloader.py em módulos menores (downloader.py
# tinha 2526 linhas). Escopo desta extração: SÓ as funções que já tinham
# cobertura de teste real (tests/unit/test_downloader_pure.py) antes de
# mover -- é a fatia que dá pra mover com uma rede de segurança de
# verdade, não um chute. O resto de downloader.py (fetch/embed de capa,
# relatório de letras, pipeline de segmento) fica pra um passo futuro,
# ainda sem essa cobertura.
#
# `downloader.py` re-exporta tudo daqui (import direto no topo do
# arquivo) -- qualquer código que já fazia
# `from qobuz_dl.downloader import format_release_type` (ou qualquer um
# dos outros nomes abaixo) continua funcionando sem mudar nada, incluindo
# a suíte de testes já escrita pra essas funções.
# ============================================================================
import logging
import os
import re
import threading
from typing import Any

from ultra_core.biblioteca.nomes import (
    format_release_type as format_release_type,
)
from ultra_core.biblioteca.nomes import (
    limpar_nome,
    renderizar_template,
    truncar_componente_pasta,
    validar_template,
)

from qobuz_dl import ui
from qobuz_dl.auxiliares.plataforma import (
    invalidar_cache_pasta,
    nomes_pasta_cacheados,
)
from qobuz_dl.color import OFF
from qobuz_dl.color import WARNING as YELLOW
from qobuz_dl.tags.qualidade_real import vazio_para_campo
from qobuz_dl.utils import get_album_artist

logger = logging.getLogger(__name__)


def is_track_streamable(track: dict) -> tuple[bool, str]:
    """
    [OPÇÃO A] Checagem prévia se a faixa está liberada para streaming completo.
    """
    streamable = track.get("streamable", False)
    sampleable = track.get("sampleable", False)
    purchasable = track.get("purchasable", False)

    if not streamable:
        if sampleable:
            return False, "Apenas amostra/demo (30s)"
        elif purchasable:
            return False, "Disponível apenas para compra avulsa"
        return False, "Não disponível na região"

    return True, ""


def format_track_label(track: dict, media_count: Any = 1, default: int = 0) -> str:
    """Rótulo curto da faixa: "NN" ou, em álbum com vários CDs, "DD.NN".

    Ex.: álbum de 1 disco -> "03"; álbum de 2+ discos -> "01.03" (disco 1,
    faixa 3) e "02.01" (disco 2, faixa 1). NÃO é o índice de exibição do
    download (árvore/barra/resumo usam ``ui.index_from_meta``, com total:
    "01/03"/"01.01"/"01/20"); este rótulo fica para o que é gravado ou
    listado como antes (tracklist, .missing.txt) e como reserva quando
    falta o número da faixa. A tag TRACKNUMBER/DISCNUMBER e o relatório
    continuam com o número puro.
    """

    def _to_int(value: Any, fallback: int) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return fallback

    faixa = _to_int(track.get("track_number"), default)
    label = f"{faixa:02d}"
    if _to_int(media_count, 1) > 1:
        disco = _to_int(track.get("media_number"), 1)
        label = f"{disco:02d}.{label}"
    return label


def _short_track_name(track_name: str, desc_len: int) -> str:
    """Encurta o nome da faixa pra caber na barra paralela, sem perder o índice.

    O índice ("[01/03]" / "[01.02]" / "[01/20]") fica no começo do nome;
    um corte cego em `desc_len - 3` pode mutilar ele ("[01/...") quando o
    terminal é estreito e o orçamento é pequeno. Se não sobra espaço pra
    título, mostra só o índice inteiro.
    """
    if len(track_name) <= desc_len:
        return track_name
    m = re.match(r"^\[[\d./]+\]\s*", track_name)
    prefix = m.group(0).rstrip() if m else ""
    if prefix and desc_len - 3 <= len(prefix):
        return prefix
    return track_name[: desc_len - 3] + "..."


def create_missing_placeholder(
    track: dict, folder_path: str, reason: str, media_count: Any = 1
) -> None:
    """
    [OPÇÃO B] Cria o arquivo .missing.txt na pasta do álbum
    """
    file_path = ".missing.txt"
    try:
        track_num = format_track_label(track, media_count)
        title = track.get("title", "Faixa").replace("/", "-").replace("\\", "-")
        artist = track.get("performer", {}).get(
            "name", track.get("artist", {}).get("name", "Desconhecido")
        )

        filename = f"{track_num}. {title} [INDISPONÍVEL].missing.txt"
        file_path = os.path.join(folder_path, filename)

        with open(file_path, "w", encoding="utf-8") as f:
            f.write(f"Faixa: {track_num}. {title}\n")
            f.write(f"Artista: {artist}\n")
            f.write(f"Duração: {track.get('duration', 0)}s\n")
            f.write(f"Motivo: {reason}\n")
            f.write("Status: Faixa indisponível para streaming na conta/região.\n")
    except Exception as e:
        # Best-effort: o placeholder .missing.txt e' so' um marcador
        # informativo, nao deve derrubar o download por causa dele.
        logger.debug(
            f"Falha ao criar {file_path if 'file_path' in locals() else '.missing.txt'}: {e}"
        )


_AUDIO_EXTS = (".flac", ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav")


def audio_bytes(path: str | os.PathLike[str]) -> int:
    """Soma, em bytes, dos arquivos de áudio dentro de `path` (recursivo).

    Usado para medir quanto um download trouxe (tamanho depois menos antes).
    Ignora capa, booklet, parciais e qualquer erro de leitura.
    """
    # scandir + DirEntry.stat: o tamanho vem da entrada do diretório, sem
    # um stat extra por arquivo (os.walk + getsize fazia dois).
    total = 0
    pilha = [os.fspath(path)]
    while pilha:
        atual = pilha.pop()
        try:
            with os.scandir(atual) as entradas:
                for entrada in entradas:
                    try:
                        if entrada.is_dir(follow_symlinks=False):
                            pilha.append(entrada.path)
                        elif entrada.name.lower().endswith(_AUDIO_EXTS):
                            total += entrada.stat().st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def remove_missing_placeholder(folder_path: str | os.PathLike[str], title: Any) -> bool:
    """Apaga o `.missing.txt` de uma faixa que acabou de ser baixada.

    O nome vem de `create_missing_placeholder`: `<nº>. <título> [INDISPONÍVEL]`.
    Devolve True se removeu algum. Best-effort: nunca levanta erro.
    """
    seguro = str(title or "").replace("/", "-").replace("\\", "-")
    sufixo = f". {seguro} [INDISPONÍVEL].missing.txt"
    nomes = nomes_pasta_cacheados(folder_path)
    if nomes is None:
        return False
    removido = False
    for nome in nomes:
        if not nome.endswith(sufixo):
            continue
        try:
            os.remove(os.path.join(folder_path, nome))
            removido = True
        except OSError:
            continue
    if removido:
        invalidar_cache_pasta(folder_path)
    return removido


def _get_safe_ncols() -> int:
    """Delegado para ``ui.progress_ncols()`` (fonte unica de largura)."""
    return ui.progress_ncols()


def _desc_budget(ncols: int) -> int:
    """Calculate description budget for progress bar based on terminal width."""
    FIXED_OVERHEAD = 2 + 4 + 1 + 1 + 1 + 13
    MIN_BAR = 6
    return max(6, min(30, ncols - FIXED_OVERHEAD - MIN_BAR - 1))


class _PositionPool:
    def __init__(self, size: int) -> None:
        """Initialize position pool for managing parallel download progress bar positions."""
        self._lock = threading.Lock()
        self._free = list(range(max(size, 1)))
        self.ncols = _get_safe_ncols()
        self.desc_len = _desc_budget(self.ncols)

    def acquire(self) -> int:
        """Acquire a slot from the semaphore (async context manager)."""
        with self._lock:
            if self._free:
                return self._free.pop(0)
            return 0

    def release(self, pos: int) -> None:
        """Release a slot back to the semaphore."""
        with self._lock:
            if pos not in self._free:
                self._free.append(pos)
                self._free.sort()


# `format_release_type` (texto final de {release_type} na pasta:
# Album/EP/Single/Live/Compilation/Desconhecido) vem do núcleo
# (`ultra_core.biblioteca.nomes`, Fase 3), sobre a mesma classificação
# unificada da busca/TUI -- a contagem real de faixas manda (<=3 Single,
# 4-7 EP, >7 Album), não a tag da API, que vem errada com frequência.


def process_folder_format_with_subdirs(
    folder_format: str,
    attr_dict: dict,
    path: str | os.PathLike[str] | None = None,
    legacy_charmap: bool = False,
) -> str:
    """Template de pasta -> caminho (subpastas por ``/`` no template).

    Renderização, sanitização e truncamento pelo núcleo
    (``ultra_core.biblioteca.nomes``), parte a parte para preservar o
    comportamento histórico: placeholder desconhecido numa parte avisa
    e usa o texto original daquela parte (sanitizado/truncado), sem
    derrubar o resto; parte que sanitiza para vazio some.
    """
    # Campo vazio (ex.: sampling_rate de álbum misto) aceita
    # especificador numérico e rende vazio, sem ValueError.
    attr_dict = {
        chave: vazio_para_campo(chave) if valor == "" else valor
        for chave, valor in attr_dict.items()
    }
    cleaned_parts = []
    for part in folder_format.split("/"):
        if not part:
            continue
        desconhecidos = validar_template(part, attr_dict.keys())
        if desconhecidos:
            logger.warning(
                f"{YELLOW}Erro de formato ({desconhecidos[0]!r}), "
                f"usando texto original.{OFF}"
            )
            # Fallback literal: chaves escapadas para o núcleo não tentar
            # formatar o texto original de novo.
            bruto = renderizar_template(
                part,
                attr_dict,
                fallback=part.replace("{", "{{").replace("}", "}}"),
            )
        else:
            bruto = renderizar_template(part, attr_dict)
        cleaned_part = truncar_componente_pasta(
            limpar_nome(bruto, legacy_charmap=legacy_charmap)
        )
        if cleaned_part:
            cleaned_parts.append(cleaned_part)

    final_path = os.path.join(*cleaned_parts) if cleaned_parts else ""
    if path is not None:
        # Orçamento cross-platform: componente em 255 bytes e, no
        # Windows, caminho total em 260 (trunca o relativo, nunca a
        # base). Colisão case-insensitive/NFC-NFD com pasta existente
        # de outro nome ganha sufixo em vez de misturar dois álbuns.
        from qobuz_dl.auxiliares.plataforma import (
            ajustar_caminho_total,
            chave_colisao,
            resolver_colisao,
        )

        if not final_path or final_path == ".":
            # Formato sem subpasta: destino é a própria base, com o
            # separador final histórico (o downloader reconhece a raiz
            # e não a renomeia como pasta de trabalho do álbum).
            return str(path).rstrip(os.sep) + os.sep
        destino = ajustar_caminho_total(str(path), final_path)
        # Listagem da raiz em cache (assinatura da pasta): renderizar o
        # formato de novo não relista a raiz inteira.
        existentes = nomes_pasta_cacheados(path)
        if final_path and existentes is not None:
            primeiro = final_path.split(os.sep)[0] if final_path else ""
            # Só o primeiro nível é conferido aqui (a pasta do artista/
            # álbum); nome igual de verdade é o mesmo álbum (reuso).
            if primeiro and any(
                chave_colisao(nome) == chave_colisao(primeiro) and nome != primeiro
                for nome in existentes
            ):
                resolvido = os.path.basename(
                    resolver_colisao(
                        os.path.join(path, primeiro),
                        [os.path.join(path, nome) for nome in existentes],
                    )
                )
                resto = final_path.split(os.sep)[1:]
                destino = ajustar_caminho_total(
                    str(path), os.path.join(resolvido, *resto) if resto else resolvido
                )
        return destino
    return final_path


def _clean_format_str(folder: str, track: str, file_format: str) -> tuple[str, str]:
    """Clean format string by removing invalid patterns."""
    final: list[str] = []
    for _i, fs in enumerate((folder, track)):
        if fs.endswith(".mp3"):
            fs = fs[:-4]
        elif fs.endswith(".flac"):
            fs = fs[:-5]
        fs = fs.strip()
        final.append(fs)
    return final[0], final[1]


def resposta_e_amostra(parse: object) -> bool:
    """True se a resposta de `get_track_url` é só a amostra (demo de 30 s).

    ANTES o downloader testava se a CHAVE `sample` existia na resposta
    (`"sample" in parse`). Mas a API pode mandar `"sample": false` numa faixa
    completa, e a presença da chave bastava para a faixa ser pulada como "Apenas
    amostra/demo" (o mesmo que o fork do Sei969 corrigiu na 2.5.6). Agora vale o
    VALOR: `sample` verdadeiro é amostra. Sem a chave, só é amostra quando a
    resposta vem vazia (nem `url` nem `sampling_rate`).
    """
    if not isinstance(parse, dict):
        return True
    if parse.get("sample") is True:
        return True
    return not (parse.get("url") or parse.get("sampling_rate"))


def _safe_get(d: dict, *keys: str, default: Any = None) -> Any:
    """Safely get a value from dictionary with fallback."""
    curr = d
    res = default
    for key in keys:
        res = curr.get(key, default)
        if res == default or not hasattr(res, "__getitem__"):
            return res
        else:
            curr = res
    return res


def _artist_label(item_dict: dict, fallback: str = "") -> str:
    """
    Nome(s) de artista "oficial(is)" de um item da Qobuz -- faixa OU album
    -- baseado nos artistas marcados como main-artist na propria metadata
    (`get_album_artist`, ja usado pra tag de arquivo). Quando ha mais de um
    main-artist creditado na MESMA faixa/release (ex.: uma colaboracao ou
    duo genuino), junta os nomes por virgula ("Artista A, Artista B") em
    vez de usar so o performer daquela faixa isolada, que pode capturar
    so um nome mesmo quando ha colaboracao.

    Usado apenas para popular o report.json (artista por faixa e do
    cabecalho/"artista_album") -- NAO substitui `artist_name`/`artist`
    usados em nomeacao de pasta/arquivo e tags, que continuam como estavam.

    Importante: isso e diferente de "Vários Artistas", que so aparece no
    CABECALHO da pasta quando FAIXAS DE RELEASES DIFERENTES acabam juntas
    numa playlist/lote (ver `_recalc_artista` em postprocess.py) -- aqui
    estamos sempre falando dos artistas de UM release/faixa so.
    """
    try:
        nomes = [n for n in (get_album_artist(item_dict or {}) or []) if n]
    except Exception:
        nomes = []
    if nomes:
        return ", ".join(nomes)
    return fallback
