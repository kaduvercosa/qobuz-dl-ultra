# ============================================================================
# downloader.py -- motor de download do qobuz_dl.
# Aqui mora a classe Download (baixa album/faixa/playlist), a logica de
# fallback de qualidade, o download segmentado (bypass de bloqueio Akamai)
# e as funcoes de apoio (capa, booklet, letras, nomes de arquivo/pasta).
# Ponto de entrada tipico: Download(...).download_id_by_type(...).
# ============================================================================
import asyncio
import contextlib
import errno
import logging
import os
import re
import shutil
import signal
import sys
import threading
import time
from contextlib import asynccontextmanager, nullcontext
from typing import Any, AsyncIterator, Optional

import aiofiles
import httpx
from pathvalidate import sanitize_filename
from tenacity import (
    AsyncRetrying,
    retry_if_not_exception_type,
    stop_after_attempt,
    wait_exponential,
)
from tqdm import tqdm
from ultra_core.biblioteca.nomes import (
    TEMPLATE_FAIXA_PLAYLIST,
    limpar_nome,
    marcador_explicito,
    pasta_disco,
    sufixo_qualidade,
    truncar_nome_faixa,
)
from ultra_core.pool import run_pool

# cryptography é extra opcional (``crypto``): só o download segmentado
# com quadros cifrados precisa dele. Sem o pacote o programa importa e
# baixa normal; o segmento cifrado falha com aviso claro (ver
# ``_decrypt_qobuz_segment``), nunca com ImportError na partida.
Cipher: Any = None
algorithms: Any = None
modes: Any = None
try:
    from cryptography.hazmat.primitives.ciphers import Cipher as _Cipher
    from cryptography.hazmat.primitives.ciphers import algorithms as _algorithms
    from cryptography.hazmat.primitives.ciphers import modes as _modes

    Cipher, algorithms, modes = _Cipher, _algorithms, _modes
except ImportError:
    pass  # extra `crypto` ausente: degrada no segmento cifrado

from qobuz_dl import rede, ui
from qobuz_dl.api import musicbrainz
from qobuz_dl.apple import links as apple_links
from qobuz_dl.auxiliares import events, postprocess, vigia
from qobuz_dl.auxiliares.demora import (
    definir_barra_ativa,
    marcar_barra_ativa,
    postfix_sem_dados,
    vigia_padrao,
    vigiar,
    vigiar_async,
)
from qobuz_dl.auxiliares.diario_erros import (
    PRAZO_BUSCA_CAPA_APPLE_S,
    chave_segura,
    consultar_download,
    registrar_download,
)
from qobuz_dl.auxiliares.ffmpeg import ErroFFmpeg, preflight, remux_flac_async
from qobuz_dl.auxiliares.marcador_explicito import (
    sem_marcadores,
    separar_versao_titulo,
    stem_com_marcador,
    tem_marcador,
    titulo_com_marcador,
    titulo_versao_canonico,
)
from qobuz_dl.auxiliares.utils import (
    album_titulo_completo,
    classify_release_type,
    data_no_intervalo,
    get_apple_hq_cover,
    qobuz_provas_de_identidade,
    qobuz_release_kind,
    qobuz_track_title,
    verify_audio_integrity,
)
from qobuz_dl.biblioteca import historico
from qobuz_dl.biblioteca.db import handle_download_id
from qobuz_dl.configuracao.constants import (
    DEFAULT_FOLDER,
    DEFAULT_MULTIPLE_DISC_TRACK,
    DEFAULT_TRACK,
)
from qobuz_dl.configuracao.settings import QobuzDLSettings, download_parts_efetivo
from qobuz_dl.downloads.completude import (
    CompletudeAlbum,
    agregar_motivos,
    auditar_faixa_existente,
    finalizar_pasta_album,
    motivo_incompletudes,
)
from qobuz_dl.downloads.executors import heavy_executor, lyrics_executor, rodar
from qobuz_dl.downloads.fileio import remove_com_retry, replace_atomic
from qobuz_dl.downloads.pipeline import (
    build_slots,
    current_handoff,
    resolve_pending,
)
from qobuz_dl.downloads.reuso import (
    adotar_copia_com_origem,
    esperado_do_qobuz,
    pasta_de_origem,
)
from qobuz_dl.downloads.storage import (
    InsufficientStorageError,
    ensure_free_space,
    estimate_audio_bytes,
    format_bytes,
)
from qobuz_dl.downloads.track_identity import (
    STATE_EXISTING,
    STATE_IN_PROGRESS,
    STATE_NEW,
    adotar_existente_variante_marcador,
    build_name_stems,
    release_claims,
    resolve_output_path,
)
from qobuz_dl.letras.lyrics_engine import LYRICS_NETWORK_BUDGET, LyricsEngine
from qobuz_dl.nucleo.exceptions import NonStreamable
from qobuz_dl.playlists.playlist_links import (
    absorb_playlist_copies,
    read_track_id,
    scan_dest_folder,
    scan_track_paths,
)
from qobuz_dl.rede.concurrency import falha_de_item_nao_eh_fatal, run_bounded
from qobuz_dl.rede.http_download import (
    DownloadAborted,
    DownloadError,
    LocalDownloadIOError,
    adquirir_cliente_compartilhado,
    download_file,
    http2_ativo,
    liberar_cliente_compartilhado,
    local_io_call,
    make_client,
)
from qobuz_dl.rede.http_download import (
    PermanentDownloadError as HttpPermanentDownloadError,
)
from qobuz_dl.rede.resilient_http import http_budget, request_async
from qobuz_dl.tags import metadata
from qobuz_dl.tags.qualidade_real import (
    QualidadeReal,
    agregado_para_dict,
    agregar_qualidades,
    aplicar_agregado,
    qualidade_de_registro,
    qualidade_de_stream,
    qualidade_do_arquivo,
    qualidade_do_catalogo,
    qualidade_limitada_ao_tier,
    qualidade_para_dict,
    rotulo_resumo,
    tier_da_qualidade,
    valores_template_agregado,
    valores_template_faixa,
)
from qobuz_dl.ui import progresso_bytes
from qobuz_dl.ui.color import (
    OFF,
    RED,
    RESET,
)
from qobuz_dl.ui.color import (
    WARNING as YELLOW,
)

# Ordem de fallback de qualidade quando o tier pedido falha por motivo de rede/servidor (NAO usado para faixas indisponiveis -- ver _PermanentDownloadError). 27=Hi-Res >96kHz | 7=Hi-Res 96kHz | 6=CD 16bit/44.1kHz | 5=MP3 320kbps
FALLBACK_TIERS = [27, 7, 6, 5]

# Downloads fatiados (hi-res em segmentos): sem retomada no meio do arquivo, então
# cada trecho precisa aguentar quedas curtas da rede (celular, tela bloqueada)
# antes de a faixa inteira falhar.
SEGMENTO_TENTATIVAS = 8
SEGMENTO_LEITURA_S = 60.0  # espera por dados de um trecho antes de reconectar
SEGMENTO_PRIMEIRO_BYTE_S = 30.0  # teto p/ o 1º byte do segmento (200 sem áudio)


class _SemAudioSegmento(ConnectionError):
    """Segmento HTTP 200 sem áudio: repetir o MESMO link não recupera.

    Fora do retry do segmento (tenacity): sobe na hora p/ quem chama
    pedir descritor novo do mesmo tier e reiniciar o conjunto de
    segmentos com link fresco.
    """


SEGMENTO_CONEXAO_S = 15.0
SEGMENTO_ESPERA_MAX_S = 60  # espera máxima entre uma tentativa e a seguinte
# Consulta de tamanho (HEAD) dos segmentos: com HTTP/2 todas as consultas viajam
# multiplexadas na mesma conexão, então lotes maiores não abrem conexões novas.
HEAD_LOTE_H2 = 16

# Redraw da barra no máximo 10x/s: em CDN rápida, bar.update por pedaço
# (milhares) gastava loop/terminal sem mudar o desenho. O total final é
# sempre descarregado (flush) antes de fechar a barra.
BARRA_INTERVALO_S = 0.1


def _barra_desligada(progress_bar: bool) -> bool:
    """Barra tqdm fora do ar: config/flag, --quiet ou modo Atalho.

    A barra escreve no stderr; no Long Command do Atalho o stderr volta
    como resultado (linhas 0%...100% antes do resumo, faixa avulsa
    sequencial) e no --quiet polui o log. O progresso ao vivo do
    Atalho é o banner; o do terminal normal continua igual.
    """
    return (
        not progress_bar
        or bool(getattr(ui.estado, "quiet", False))
        or bool(getattr(ui.estado, "atalho", False))
    )


class _BarraComThrottle:
    """Acumula deltas e só redesenha a barra a cada ``BARRA_INTERVALO_S``."""

    def __init__(self, bar: Any) -> None:
        self._bar = bar
        self._pendente = 0
        self._ultimo = 0.0
        # Desde a criação: barra que nunca recebe byte também avisa.
        self._ultimo_byte: float | None = time.monotonic()
        self._postfix_atual = ""

    @property
    def efetivo(self) -> int:
        """Bytes já contados (desenhados + pendentes)."""
        return int(self._bar.n) + self._pendente

    def somar(self, delta: int, *, forcar: bool = False) -> None:
        if not delta:
            return
        self._pendente += delta
        agora = time.monotonic()
        if forcar or delta < 0 or agora - self._ultimo >= BARRA_INTERVALO_S:
            self.flush()

    def atualizar_postfix(self) -> None:
        """Redesenha o "sem dados há Xs" durante a pausa (sem bytes).

        Chamado 1x/s pela tarefa vigia do download: sem isto o aviso
        só era calculado quando chegavam mais bytes, ou seja, nunca
        durante a pausa que ele deveria anunciar.
        """
        postfix = postfix_sem_dados(self._ultimo_byte)
        if postfix != self._postfix_atual and hasattr(self._bar, "set_postfix_str"):
            self._postfix_atual = postfix
            self._bar.set_postfix_str(postfix, refresh=True)

    def flush(self) -> None:
        if self._pendente:
            # Postfix "sem dados há Xs" quando houve um buraco >= 5 s
            # sem bytes; some quando o fluxo volta ao normal.
            postfix = postfix_sem_dados(self._ultimo_byte)
            if hasattr(self._bar, "set_postfix_str"):
                self._bar.set_postfix_str(postfix, refresh=False)
                self._postfix_atual = postfix
            self._ultimo_byte = time.monotonic()
            self._bar.update(self._pendente)
            self._pendente = 0
        self._ultimo = time.monotonic()


def _quality_tag(file_format: Any, bit_depth: Any, sampling_rate: Any = None) -> Any:
    """``{quality_tag}`` da pasta: ``FLAC 24/96`` (bits E taxa), só ``MP3``.

    Qualidade real em tudo (aprovado pelo Eduardo): a pasta carrega
    bits e taxa reais, não só os bits como antes (``[FLAC 24]``). Sem
    taxa conhecida sai ``FLAC 24``; sem nada conhecido, ``""`` -- a
    limpeza do template tira o ``[]`` órfão em vez de prometer o teto
    do tier. Formato fora de FLAC/MP3 (o ``"Unknown"`` quando a
    consulta de formato falha) não inventa qualidade.
    """
    fmt = str(file_format or "").strip().upper()
    if fmt in ("FLAC", "MP3"):
        qualidade = qualidade_de_registro(fmt, bit_depth, sampling_rate)
        return qualidade.rotulo_pasta
    if fmt in ("", "UNKNOWN"):
        return ""
    return sufixo_qualidade(file_format, bit_depth)


def _flatten_artists(artist_data: Any) -> str:
    """Só o 1º artista principal da lista estruturada da API.

    É o valor de ``{artist}``/``{album_artist}`` na PASTA (álbum,
    faixa avulsa e playlist como álbuns): pasta com um artista só,
    sem cortar texto na vírgula -- nome com vírgula (ex.: Tyler, The
    Creator) é uma entrada da lista e fica intacto, e compilação
    continua ``Various Artists``. Tags, créditos, relatório e nome
    do arquivo seguem com todos os artistas.
    """
    if isinstance(artist_data, list) and artist_data:
        return str(artist_data[0])
    return str(artist_data) if artist_data else ""


from qobuz_dl.download_utils import (
    _artist_label,
    _clean_format_str,
    _desc_budget,  # noqa: F401 -- usado só em testes
    _get_safe_ncols,
    _PositionPool,
    _safe_get,
    _short_track_name,
    audio_bytes,
    create_missing_placeholder,
    format_release_type,
    format_track_label,
    get_album_artist,
    is_track_streamable,
    process_folder_format_with_subdirs,
    remove_missing_placeholder,  # noqa: F401 -- usado pelo comando retry
    resposta_e_amostra,
)

# ANTES: as 10 funções/classe acima estavam definidas aqui direto. Movidas
# pra qobuz_dl/download_utils.py (passo 1 de quebrar este arquivo em
# módulos menores -- downloader.py tinha 2526 linhas) porque eram
# exatamente as que já tinham cobertura real em
# tests/unit/test_downloader_pure.py antes da extração. Reimportadas aqui
# pra manter todo o resto deste arquivo (e qualquer código externo que já
# fazia `from qobuz_dl.downloader import format_release_type` etc.)
# funcionando sem precisar mudar uma linha.


class _PermanentDownloadError(Exception):
    """
    Erro de download que NÃO deve ser tentado de novo -- 401 (nao
    autenticado), 403 (sem licenca/regiao bloqueada), 404 (não existe),
    451 (indisponivel por motivo legal). Tentar de novo um desses e'
    tempo perdido, sempre vai falhar do mesmo jeito -- diferente de um
    timeout ou erro 5xx, que pode ser so' uma soneca passageira do
    servidor.
    """

    pass


print_lock = ui.print_lock

abort_event = threading.Event()


_dir_locks: dict = {}


def _get_dir_lock(dirn: str) -> asyncio.Lock:
    """Get or create a lock for a directory to prevent concurrent access."""
    return _dir_locks.setdefault(dirn, asyncio.Lock())


def safe_print(*args: Any, **kwargs: Any) -> None:
    """
    Funcao de print thread-safe. Evita falhas visuais na interface
    ("guerra de cursores") quando varias threads de download tentam
    escrever no terminal ao mesmo tempo.

    Delega para ``ui.emit()``, o unico ponto real de escrita no terminal
    do projeto -- assim ``--quiet``, deteccao de TTY e o fallback para
    terminais nao-UTF-8 valem tambem aqui.
    """
    text = " ".join(map(str, args))
    ui.emit(text, end=kwargs.get("end", "\n"))


_QUALIDADE_PEDIDA = {
    5: "MP3 320 kbps",
    6: "FLAC 16-bit/44,1 kHz",
    7: "FLAC 24-bit até 96 kHz",
    27: "FLAC 24-bit acima de 96 kHz",
}

# Rotulo mostrado no cabecalho para cada tipo de lancamento (a classificacao
# interna e' em ingles e sem acento).
_TIPO_LANCAMENTO_ROTULO = {
    "Album": "Álbum",
    "Live": "Ao vivo",
    "Compilation": "Coletânea",
}


def quality_request_label(quality: Any) -> str:
    """Qualidade PEDIDA (1 a 27) em texto, para cabecalhos de playlist/lote."""
    try:
        return _QUALIDADE_PEDIDA.get(int(quality), "")
    except (TypeError, ValueError):
        return ""


def release_type_label(tipo: Any) -> str:
    """Tipo do lancamento para o cabecalho ('Álbum', 'EP', 'Single'...)."""
    tipo = str(tipo or "").strip()
    if not tipo or tipo == "Desconhecido":
        return ""
    return _TIPO_LANCAMENTO_ROTULO.get(tipo, tipo)


def clock_label(seconds: Any) -> str:
    """Duracao em ``MM:SS`` ou ``HH:MM:SS``; vazio quando nao ha dado."""
    return ui.format_clock(seconds)


def destination_label(path: Any, base: Any = None) -> str:
    """Pasta de destino para o cabecalho: relativa a ``base`` quando couber."""
    if not path:
        return ""
    path = str(path)
    if base:
        try:
            rel = os.path.relpath(path, str(base))
        except ValueError:  # outro drive no Windows
            return path
        if rel != "." and not rel.startswith(".."):
            return rel
    return path


def subtitulo_resumo(artista: Any, titulo: Any) -> str:
    """Subtítulo do resumo: ``Artista — Título``, sem duplicar.

    Artista principal (álbum: o da pasta; faixa: performer
    principal). Título que já começa pelo artista (ou igual a
    ele) não repete; sem artista/título sai o que houver. Helper
    do núcleo novo, se existir, manda (getattr, sem depender de
    API que ainda não existe no publicado).
    """
    artista_txt = str(artista or "").strip()
    titulo_txt = str(titulo or "").strip()
    try:
        import importlib

        for nome_modulo in (
            "ultra_core.ui.apresentacao",
            "ultra_core.ui.terminal",
            "ultra_core.ui",
        ):
            modulo = importlib.import_module(nome_modulo)
            for nome in (
                "nome_resumo",
                "subtitulo_resumo",
                "resumo_subtitulo",
                "subtitulo_artista_titulo",
                "titulo_resumo_artista",
            ):
                funcao = getattr(modulo, nome, None)
                if callable(funcao):
                    resultado = funcao(artista_txt, titulo_txt)
                    if isinstance(resultado, str) and resultado.strip():
                        return resultado.strip()
    except Exception:
        pass
    if not artista_txt:
        return titulo_txt
    if not titulo_txt or titulo_txt.casefold() == artista_txt.casefold():
        return artista_txt if not titulo_txt else titulo_txt
    for separador in (" — ", " – ", " - "):
        if titulo_txt.casefold().startswith((artista_txt + separador).casefold()):
            return titulo_txt
    return f"{artista_txt} — {titulo_txt}"


def _par_destino(path: Any, base: Any = None) -> list[tuple[str, str, str]]:
    """Par ``Destino`` do resumo: pasta final, qualidade/[INCOMPLETE]."""
    rotulo = destination_label(path, base)
    return [("Destino", rotulo, "info")] if rotulo else []


def _album_duration_seconds(album_meta: Any) -> float:
    """Duracao total do album: campo da API ou soma das faixas."""
    try:
        duration = album_meta.get("duration")
        if duration:
            return float(duration)
        tracks = album_meta.get("tracks", {}).get("items", [])
        return sum(float(track.get("duration") or 0) for track in tracks)
    except (TypeError, ValueError, AttributeError):
        return 0.0


def print_download_header(kind: str, rows: list) -> None:
    """
    Cabecalho padronizado impresso uma unica vez no inicio de qualquer
    download (album, faixa unica, playlist ou lote de urls).

    Linhas sem valor (None ou texto vazio) nao aparecem: assim os campos
    novos que a API as vezes nao traz (gravadora, genero, ISRC...) somem em
    vez de sair como uma linha em branco.
    """
    shown = [(label, value) for label, value in rows if value not in (None, "")]
    ui.header(kind, shown)


# Nomes antigos do --progress-json -> canônicos (iguais ao tidal, lote 2).
_EVENTOS_PROGRESSO = {
    "track_start": "faixa_iniciada",
    "track_done": "faixa_concluida",
    "track_failed": "faixa_falhou",
    "track_skipped": "faixa_pulada",
    "summary": "resumo",
}


def emit_progress_json(settings: Any, event: Any, **fields: Any) -> None:
    """
    Emite uma linha JSON em stdout por evento de progresso, para frontends
    externos acompanharem downloads sem parsear o terminal.

    Formato único nos dois programas: ``evento``
    (faixa_iniciada/faixa_concluida/faixa_falhou/faixa_pulada/resumo),
    ``ts`` epoch e os mesmos nomes de campo (track_id/indice/titulo/
    artista/qualidade/formato/bytes/erro/caminho). Os nomes antigos em
    inglês (track_start etc.) são traduzidos aqui. Só emite algo se
    settings.progress_json estiver ligado.
    """
    # Fase em voo p/ o banner do Atalho (mapa curto), mesmo sem
    # --progress-json: é evento interno, nunca texto do resultado.
    if event in ("faixa_iniciada", "track_start"):
        events.fase(
            numero=fields.get("indice") or fields.get("numero") or "",
            item_id=fields.get("track_id") or "",
            titulo=str(fields.get("titulo") or ""),
            fase="baixando",
        )
    if not getattr(settings, "progress_json", False):
        return
    # Resultado do Atalho é só texto puro: JSON de progresso não vaza
    # para o stdout que o Atalho devolve (o banner é o canal ao vivo).
    if getattr(ui.estado, "atalho", False):
        return
    try:
        from qobuz_dl.auxiliares import atalho as _atalho

        if _atalho.ativo() is not None:
            return
    except Exception:
        pass
    import json as _json

    payload = {
        "evento": _EVENTOS_PROGRESSO.get(event, event),
        "ts": round(time.time(), 3),
        **{k: v for k, v in fields.items() if v is not None},
    }
    with print_lock:
        print(_json.dumps(payload, ensure_ascii=False, default=str), flush=True)


def qualidade_texto(file_format: Any, bit_depth: Any, sampling_rate: Any) -> str:
    """``FLAC 24-bit/96 kHz`` (ou só o formato, sem inventar dado).

    ``sampling_rate`` aceita kHz (API) ou Hz (registros antigos).
    Sem bits/taxa conhecidos devolve só o formato -- nunca o teto
    do tier configurado.
    """
    qualidade = qualidade_de_registro(file_format, bit_depth, sampling_rate)
    if qualidade.bits and qualidade.taxa_hz:
        taxa_txt = f"{qualidade.taxa_hz / 1000:g}".replace(".", ",")
        return f"{qualidade.formato or file_format} {qualidade.bits}-bit/{taxa_txt} kHz"
    return str(file_format or "?")


# Alvo por código de qualidade do Qobuz (o "alvo" do resumo rico).
ALVO_QUALIDADE = {
    27: "FLAC 24-bit acima de 96 kHz",
    7: "FLAC 24-bit até 96 kHz",
    6: "FLAC 16-bit/44,1 kHz",
    5: "MP3 320 kbps",
}


# Pedido curto p/ o formato pedido → real (ex.: 24b → 16b).
_PEDIDO_CURTO = {5: "MP3 320kbps", 6: "16b/44,1kHz", 7: "24b/96kHz", 27: "24b/192kHz"}


def qualidade_pedido_real(pedido: Any, entregue: str) -> str:
    """``pedido → real``: só a qualidade real entregue depois da setinha.

    Sem máximo do catálogo, sem menor/rebaixada e sem prometer o
    teto do nível: pedido 27 e entregue 7 sai ``24b/192kHz →
    24b/96kHz``; pedido igual ao entregue sai só o entregue.
    """
    entregue = str(entregue or "").strip()
    try:
        pedido_int = int(pedido)
        curto = _PEDIDO_CURTO.get(pedido_int, "")
    except (TypeError, ValueError):
        return entregue
    if not curto or not entregue:
        return entregue
    # Nível é faixa, não valor exato: 24b/88,2kHz atende ao pedido 7
    # (até 96) e 24b/176,4kHz ao 27 (acima de 96) -- sem setinha.
    # No misto, só some a setinha se todo grupo real está no nível.
    tiers = set()
    for bits_txt, taxa_txt in re.findall(
        r"(\d+)\s*(?:-bit|bit|b)\s*/\s*([\d.,]+)\s*kHz", entregue
    ):
        bits, taxa = int(bits_txt), float(taxa_txt.replace(",", "."))
        tiers.add(27 if bits >= 24 and taxa > 96 else 7 if bits >= 24 else 6)
    if "MP3" in entregue:
        tiers.add(5)
    if tiers and tiers == {pedido_int}:
        return entregue
    return f"{curto} → {entregue}"


def diagnostico_qualidade(
    n_faixas: int,
    *,
    houve_outra_qualidade: bool,
    quality_met: bool,
    pedido: Any,
    entregue: str,
) -> str:
    """Frase do resumo: ``N faixa(s): pedido → real`` e nada além.

    Só aparece quando o entregue difere do pedido (outro nível
    tentado ou conteúdo sem o nível pedido); a qualidade mostrada
    depois da setinha é sempre a real entregue/sondada.
    """
    if houve_outra_qualidade or not quality_met:
        # Grupos do diagnóstico são os das faixas desta execução; a
        # árvore do resumo pode incluir existentes de outro conjunto,
        # então o diagnóstico mantém os grupos dele (quebra na tela
        # estreita sem cortar qualidade/contagem).
        return f"{n_faixas} faixa(s): {qualidade_pedido_real(pedido, entregue)}"
    return ""


def _qualidades_fallback_baixadas(
    itens: list[dict[str, Any]],
    resultados: list[Any],
    sentinel_tracks: dict[str, dict[str, Any]],
    qualidade_por_id: dict[str, Any],
) -> list[Any]:
    """Qualidade real só das faixas baixadas neste run com fallback."""
    qualidades: list[Any] = []
    for meta, resultado in zip(itens, resultados):
        if resultado is not True or not isinstance(meta, dict):
            continue
        track_id = str(meta.get("id") or "")
        entrada = sentinel_tracks.get(track_id, {})
        qualidade = qualidade_por_id.get(track_id)
        if entrada.get("fallback") and qualidade is not None:
            qualidades.append(qualidade)
    return qualidades


def qualidade_catalogo_album(album_meta: Any) -> QualidadeReal:
    """Máximo do catálogo do álbum (maior faixa), p/ rotular no cabeçalho.

    É o teto que o catálogo anuncia, NÃO a qualidade do álbum: num
    álbum misto (14 faixas 24/96 + 1 bônus 24/192) o máximo é 192,
    mas apresentar isso como qualidade do álbum inteiro era o erro
    corrigido nesta fatia. Só serve de estimativa interna.
    """
    meta = album_meta if isinstance(album_meta, dict) else {}
    faixas = (meta.get("tracks") or {}).get("items") or []
    candidatas = [
        qualidade_do_catalogo(faixa) for faixa in faixas if isinstance(faixa, dict)
    ]
    candidatas = [q for q in candidatas if q.conhecida]
    if candidatas:
        return max(candidatas)
    return qualidade_do_catalogo(meta)


def agregado_catalogo_album(album_meta: Any, tier: Any) -> Any:
    """Agregado ESTIMADO do álbum pelo catálogo, limitado ao tier pedido.

    Só para a pasta provisória ([IN PROGRESS]) e para saber se o
    catálogo é misto no cabeçalho. A pasta definitiva e o resumo
    saem do agregado REAL (probe/stream de cada faixa) no fim --
    fallback e restrição mudam o entregue sem mudar o catálogo.
    """
    meta = album_meta if isinstance(album_meta, dict) else {}
    faixas = (meta.get("tracks") or {}).get("items") or []
    qualidades = [
        qualidade_limitada_ao_tier(qualidade_do_catalogo(faixa), tier)
        for faixa in faixas
        if isinstance(faixa, dict)
    ]
    if not qualidades:
        qualidades = [qualidade_limitada_ao_tier(qualidade_do_catalogo(meta), tier)]
    return agregar_qualidades(qualidades)


class _FaixaLocalRetomada(Exception):
    """Controle interno: faixa da retomada já está no disco."""


_MARCADOR_ESTADO_RE = re.compile(r"^\s*\[(IN PROGRESS|INCOMPLETE)\]\s*", re.IGNORECASE)


def _estado_marcador_pasta(nome: Any) -> str:
    """``incomplete``/``in_progress``/``ok`` do marcador da pasta.

    Mesma regra do núcleo (ultra-core #131: variantes de caixa e
    sem espaço após o marcador valem, marcador no fim do título
    não é estado), replicada aqui p/ núcleo publicado antigo sem
    ``estado_marcador_pasta`` não quebrar a retomada.
    """
    achado = _MARCADOR_ESTADO_RE.match(str(nome or ""))
    if not achado:
        return "ok"
    return "in_progress" if achado.group(1).upper() == "IN PROGRESS" else "incomplete"


def _nome_sem_marcador_estado(nome: Any) -> str:
    """Nome final da pasta, sem ``[INCOMPLETE]``/``[IN PROGRESS]``."""
    return _MARCADOR_ESTADO_RE.sub("", str(nome or ""), count=1)


def _sem_tag_qualidade(nome: str) -> str:
    """Nome da pasta sem marcador de estado nem ``[tag de qualidade]`` final.

    Para reconhecer a pasta que já existe com a tag antiga (``[FLAC
    24]``), a provisória ou a corrigida como a MESMA pasta do álbum.
    """
    limpo = _nome_sem_marcador_estado(nome)
    limpo = re.sub(
        r"\s*\[(?:FLAC|MP3|AAC|ALAC|ATMOS|misto)[^\]]*\]\s*$",
        "",
        limpo,
        flags=re.IGNORECASE,
    )
    return limpo.strip().casefold()


def _pasta_existente_do_album(
    base_path: str, folder_name: str, album_id: Any = None
) -> Optional[str]:
    """Pasta irmã que já é este álbum com outra tag de qualidade, ou None.

    Migração ``[FLAC 24]`` -> ``[FLAC 24/96]`` (e misto): sem isto, o
    download criaria pasta nova e baixaria tudo de novo. Só adota
    quando há UM candidato inequívoco (mesmo nome sem a tag/marcador
    de estado); com vários, a identidade confirmada (sentinela/tag
    ``QOBUZALBUMID`` igual a ``album_id``) desempata -- sem ela, não
    adivinha e devolve None. Candidato de OUTRO álbum nunca é
    adotado quando o ID é conhecido.
    """
    alvo = _sem_tag_qualidade(folder_name)
    if not alvo:
        return None
    # Listagem cacheada da pasta do artista: a resolução do destino
    # chama isto 4× por álbum (um sufixo de homônimo por vez) e antes
    # relistava a pasta inteira, com um isdir por nome, a cada chamada.
    from qobuz_dl.auxiliares.plataforma import entradas_pasta_cacheadas

    entradas = entradas_pasta_cacheadas(base_path)
    if entradas is None:
        return None
    candidatos = []
    for nome, eh_pasta in entradas:
        if eh_pasta and _sem_tag_qualidade(nome) == alvo:
            candidatos.append(os.path.join(base_path, nome))
    album_id = str(album_id or "").strip()
    if album_id and candidatos:
        confirmados = [
            pasta
            for pasta in candidatos
            if _identidade_album_da_pasta(pasta) == album_id
        ]
        if len(confirmados) == 1:
            return confirmados[0]
        if confirmados:
            # Mesmo álbum em mais de uma pasta (limpa + incompleta):
            # a incompleta é a retomada; a limpa não é mesclada nem
            # apagada aqui.
            incompletas = [
                pasta
                for pasta in confirmados
                if _estado_marcador_pasta(os.path.basename(pasta)) != "ok"
            ]
            if len(incompletas) == 1:
                return incompletas[0]
            return None
        if len(candidatos) == 1:
            identidade = _identidade_album_da_pasta(candidatos[0])
            if identidade is not None:
                return None  # pasta de outro álbum: nunca adotar
    if len(candidatos) != 1:
        return None
    return candidatos[0]


def _album_id_da_tag(caminho_audio: str) -> Optional[str]:
    """ID do álbum Qobuz gravado na tag do arquivo, ou None.

    Mesma precedência da sincronização da biblioteca
    (``biblioteca/sync.py``): ``QDL_ALBUM_ID`` (legada) antes de
    ``QOBUZALBUMID``, nos dois formatos.
    """
    try:
        if caminho_audio.lower().endswith(".flac"):
            from mutagen.flac import FLAC

            audio = FLAC(caminho_audio)
            for tag in ("QDL_ALBUM_ID", "QOBUZALBUMID", "QOBUZ ALBUM ID", "ALBUM_ID"):
                valor = audio.get(tag)
                if valor and str(valor[0]).strip():
                    return str(valor[0]).strip()
        elif caminho_audio.lower().endswith(".mp3"):
            from mutagen.id3 import ID3

            frames: dict[str, str] = {}
            for frame in ID3(caminho_audio).getall("TXXX"):
                desc = frame.desc.upper().replace(" ", "").replace("_", "")
                if desc in ("QDLALBUMID", "QOBUZALBUMID") and frame.text:
                    valor = str(frame.text[0]).strip()
                    if valor:
                        frames.setdefault(desc, valor)
            return frames.get("QDLALBUMID") or frames.get("QOBUZALBUMID")
    except Exception as exc:  # arquivo parcial/corrompido/sem tags
        logger.debug("Falha ao ler QOBUZALBUMID de %s: %s", caminho_audio, exc)
    return None


def _identidade_e_audio_da_pasta(
    pasta: str, *, precisa_audio: bool = False
) -> tuple[Optional[str], bool]:
    """``(identidade, tem_áudio)`` da pasta numa varredura só.

    Primeiro a sentinela ``.streamrip.json`` da pasta; sem ela, a tag
    ``QOBUZALBUMID`` do primeiro áudio que a trouxer (inclui subpastas de
    disco). Sentinela de outra fonte devolve ``"fonte:id"`` -- nunca casa
    com um ID do Qobuz, então a pasta não é adotada por engano. Pasta sem
    sentinela nem tag de ID devolve None: identidade desconhecida não é
    prova de outro álbum (biblioteca antiga continua sendo adotada).
    ``tem_áudio`` sai da mesma varredura (antes ``_pasta_tem_audio``
    varria a pasta de novo quando a identidade era desconhecida).
    """
    identidade: Optional[str] = None
    try:
        from qobuz_dl import sentinel as _sentinel

        payload = _sentinel.read_sentinel(pasta)
        if payload:
            fonte, album_id = _sentinel.sentinel_identity(payload)
            if album_id:
                identidade = (
                    str(album_id) if fonte == "qobuz" else f"{fonte}:{album_id}"
                )
    except Exception as exc:
        logger.debug("Falha ao ler a sentinela de %s: %s", pasta, exc)
    if identidade is not None and not precisa_audio:
        return identidade, False
    tem_audio = False
    try:
        for raiz, _dirs, arquivos in os.walk(pasta):
            for nome in sorted(arquivos):
                if not nome.lower().endswith((".flac", ".mp3")):
                    continue
                tem_audio = True
                if identidade is None:
                    album_id = _album_id_da_tag(os.path.join(raiz, nome))
                    if album_id:
                        identidade = album_id
            if tem_audio and identidade is not None:
                break
    except OSError as exc:
        logger.debug("Falha ao varrer %s p/ identidade do álbum: %s", pasta, exc)
    return identidade, tem_audio


def _identidade_album_da_pasta(pasta: str) -> Optional[str]:
    """ID do álbum ao qual ``pasta`` já pertence, ou None se não der p/ saber."""
    return _identidade_e_audio_da_pasta(pasta)[0]


def _com_sufixo_homonimo(folder_name: str, sufixo: str) -> str:
    """``folder_name`` com o sufixo de homônimo ANTES da tag de qualidade.

    ``Album [FLAC 24/96]`` + `` [123]`` vira ``Album [123] [FLAC 24/96]``:
    a tag de qualidade continua no fim, então ``_sem_tag_qualidade`` e a
    correção de pasta no fim do download reconhecem a pasta nas próximas
    execuções.
    """
    if not sufixo:
        return folder_name
    m = re.search(
        r"(\s*\[(?:FLAC|MP3|AAC|ALAC|ATMOS|misto)[^\]]*\]\s*)$",
        folder_name,
        flags=re.IGNORECASE,
    )
    if m:
        return folder_name[: m.start()] + sufixo + m.group(1)
    return folder_name + sufixo


# Reserva de pasta por ID do álbum, neste processo: na playlist como
# álbuns em paralelo, o primeiro worker cria a pasta antes de gravar
# qualquer identificação (tag/sentinela); sem reserva, o segundo worker
# adota a pasta ainda sem identidade e mistura os homônimos. A reserva
# vincula o caminho ao ID na mesma operação que escolhe o destino,
# antes de qualquer espera; a identidade persistente continua sendo a
# sentinela/tag quando o áudio chega.
_PASTAS_RESERVADAS: dict[str, str] = {}
_PASTAS_RESERVADAS_TRAVA = threading.Lock()


def _chave_pasta(caminho: str) -> str:
    return os.path.normcase(os.path.abspath(caminho)).casefold()


def _sufixo_da_pasta_forcada(
    folder_name: str, album_id: Any, nome_renderizado: str = ""
) -> str:
    """Sufixo de homônimo já presente no nome (``retry``), ou ``""``.

    Se o próprio formato já traz o ID (``{album} [{album_id}]``), o
    ``[ID]`` da pasta veio do formato, não da desambiguação: devolver
    sufixo duplicaria o ID na finalização.
    """
    album_id = str(album_id or "").strip()
    if not album_id or f"[{album_id}]" in nome_renderizado:
        return ""
    for sufixo in (f" [{album_id}] (3)", f" [{album_id}] (2)", f" [{album_id}]"):
        if sufixo in folder_name:
            return sufixo
    return ""


def _registrar_identidade_pasta(
    pasta: str, album_id: Any, titulo: str, artista: str, total_faixas: int
) -> None:
    """Sentinela de identidade numa pasta criada sem áudio (só encarte).

    Sem ela, a pasta do ``--booklet-only`` fica sem identificação e um
    download posterior de álbum homônimo pode reaproveitá-la. As faixas
    entram como não baixadas: é identidade, não conclusão. Nunca
    substitui sentinela existente (registro rico de álbum já baixado) e
    não grava em pasta com áudio: atribuir o ID do encarte a áudio
    preexistente sem identidade verificável marcaria a pasta como do
    álbum errado. O destino do ``--booklet-only`` já é separado nesse
    caso (``exigir_identidade`` no resolvedor).
    """
    try:
        from qobuz_dl import sentinel as _sentinel

        if os.path.exists(os.path.join(pasta, _sentinel.SENTINEL_FILENAME)):
            return
        for _raiz, _dirs, arquivos in os.walk(pasta):
            if any(nome.lower().endswith((".flac", ".mp3")) for nome in arquivos):
                return

        _sentinel.write_sentinel(
            pasta,
            _sentinel.build_payload(
                "qobuz",
                album_id,
                titulo,
                artista,
                total_faixas,
                [],
            ),
        )
    except Exception as exc:
        logger.debug("Sentinela de identidade nao gravada em %s: %s", pasta, exc)


def _resolver_destino_album(
    base_path: str,
    folder_name: str,
    album_id: Any,
    exigir_identidade: bool = False,
) -> tuple[str, str]:
    """Destino do álbum sem misturar álbuns homônimos; ``(pasta, sufixo)``.

    Com ``{artist}/{album}`` (pasta só com o 1º artista principal), um
    disco solo e uma colaboração de mesmo título e primeiro artista
    calculam a MESMA pasta. Antes de adotar uma pasta existente, confirma
    a identidade dela (sentinela ou tag ``QOBUZALBUMID``): sendo de OUTRO
    álbum, o destino ganha sufixo estável com o ID deste álbum
    (``Album [123]``), e o mesmo sufixo vale na finalização -- o segundo
    download não trata arquivo do primeiro como já baixado nem substitui
    a sentinela dele. Considera também as variantes ``[IN PROGRESS]`` /
    ``[INCOMPLETE]`` e a pasta legada com outra tag de qualidade. A
    escolha reserva o caminho para este ID neste processo (workers
    paralelos da playlist como álbuns não adotam pasta recém-criada e
    ainda sem identidade de outro homônimo). Com
    ``exigir_identidade`` (``--booklet-only``), pasta existente com
    áudio e sem identidade verificável também é conflito: o encarte
    vai para destino separado em vez de atribuir a pasta ao álbum
    pedido sem prova. Entre os destinos válidos, um com identidade
    CONFIRMADA deste ID vence um sem identidade: depois do encarte na
    pasta separada, o download completo reencontra essa pasta em vez
    de adotar a antiga desconhecida (que pode ser do homônimo).
    """
    album_id = str(album_id or "").strip()
    if not album_id or not folder_name:
        return os.path.join(base_path, folder_name), ""
    with _PASTAS_RESERVADAS_TRAVA:
        return _resolver_destino_album_com_trava(
            base_path, folder_name, album_id, exigir_identidade
        )


def _resolver_destino_album_com_trava(
    base_path: str,
    folder_name: str,
    album_id: str,
    exigir_identidade: bool = False,
) -> tuple[str, str]:
    avaliados = []
    # A mesma pasta candidata pode reaparecer entre sufixos (legada):
    # identidade/tem-áudio dela só se varre uma vez por resolução.
    identidade_por_pasta: dict[str, tuple[Optional[str], bool]] = {}
    for sufixo in ("", f" [{album_id}]", f" [{album_id}] (2)", f" [{album_id}] (3)"):
        nome = _com_sufixo_homonimo(folder_name, sufixo)
        candidatas = [
            os.path.join(base_path, nome),
            os.path.join(base_path, f"[INCOMPLETE] {nome}"),
            os.path.join(base_path, f"[IN PROGRESS] {nome}"),
        ]
        legada = _pasta_existente_do_album(base_path, nome, album_id)
        if legada and legada not in candidatas:
            candidatas.append(legada)
        reservado_outro = any(
            _PASTAS_RESERVADAS.get(_chave_pasta(pasta)) not in (None, album_id)
            for pasta in candidatas
        )
        existentes = [p for p in candidatas if os.path.isdir(p)]
        conflito = reservado_outro
        confirmado = False
        for pasta in existentes:
            if pasta not in identidade_por_pasta:
                identidade_por_pasta[pasta] = _identidade_e_audio_da_pasta(
                    pasta, precisa_audio=exigir_identidade
                )
            identidade, tem_audio = identidade_por_pasta[pasta]
            if identidade == album_id:
                confirmado = True
            elif identidade is not None:
                conflito = True
            elif exigir_identidade and tem_audio:
                conflito = True
        avaliados.append((sufixo, nome, candidatas, conflito, confirmado))
    # Identidade confirmada primeiro; sem nenhuma, o primeiro destino
    # válido (pasta antiga desconhecida continua adotada).
    for exigir_confirmado in (True, False):
        for sufixo, nome, candidatas, conflito, confirmado in avaliados:
            if conflito or (exigir_confirmado and not confirmado):
                continue
            for pasta in candidatas:
                _PASTAS_RESERVADAS[_chave_pasta(pasta)] = album_id
            return os.path.join(base_path, nome), sufixo
    # Três homônimos com o mesmo ID de sufixo ocupados por outros álbuns:
    # não adivinha nem mistura -- devolve o último candidato e o fluxo
    # normal avisa que o destino já existe sem sobrescrever.
    nome = _com_sufixo_homonimo(folder_name, f" [{album_id}] (3)")
    return os.path.join(base_path, nome), f" [{album_id}] (3)"


def _invalidar_cache_renomeio(origem: str, destino: str) -> None:
    from qobuz_dl.auxiliares.plataforma import invalidar_cache_pasta

    invalidar_cache_pasta(
        os.path.dirname(origem), os.path.dirname(destino), origem, destino
    )


def _renomear_pasta_aninhada(origem: str, destino: str, *, ancestral: bool) -> str:
    """Troca origem/destino aninhados via temporária irmã (ver acima)."""
    _origem_abs = os.path.abspath(origem)
    _destino_abs = os.path.abspath(destino)
    if ancestral:
        # Cadeia destino -> ... -> pai da origem: cada nível só pode
        # conter o próximo, senão há conteúdo alheio no destino.
        _rel = os.path.relpath(_origem_abs, _destino_abs).split(os.sep)
        _nivel = _destino_abs
        for _parte in _rel:
            try:
                if os.listdir(_nivel) != [_parte]:
                    ui.warn(
                        "Pasta de destino já existe e não foi sobrescrita: "
                        f"{os.path.basename(destino)} (mantida "
                        f"{os.path.basename(origem)})"
                    )
                    return origem
            except OSError:
                return origem
            _nivel = os.path.join(_nivel, _parte)
        _base_temp = os.path.dirname(_destino_abs)
    else:
        if os.path.exists(destino) and (
            not os.path.isdir(destino) or os.listdir(destino)
        ):
            ui.warn(
                "Pasta de destino já existe e não foi sobrescrita: "
                f"{os.path.basename(destino)} (mantida "
                f"{os.path.basename(origem)})"
            )
            return origem
        # Subpasta da origem que não é de disco (CD 01) nem o próprio
        # destino vazio é conteúdo de outra edição/coleção morando
        # na pasta: a troca inteira o deslocaria p/ dentro do álbum
        # (mesma regra do renomear_pasta_seguro do núcleo, Devin
        # ultra-core #138). Recusa sem tocar em nada.
        _rel_destino = os.path.relpath(_destino_abs, _origem_abs).split(os.sep)
        try:
            _subpastas = [
                nome
                for nome in os.listdir(_origem_abs)
                if os.path.isdir(os.path.join(_origem_abs, nome))
                and nome != _rel_destino[0]
                # Rótulo de disco estrito (eh_pasta_disco(estrito) do
                # núcleo): CD 01, CD-01, Disc/Disco/Disk 2, DVD 1 --
                # "DVD 1 - Ao vivo" é coleção independente.
                and not re.fullmatch(r"(?i)(?:cd|dis[ck]o?|dvd)[\s._-]*\d+", nome)
            ]
        except OSError:
            return origem
        if _subpastas:
            ui.warn(
                "Pasta de destino já existe e não foi sobrescrita: "
                f"{os.path.basename(destino)} (mantida "
                f"{os.path.basename(origem)})"
            )
            return origem
        _base_temp = os.path.dirname(_origem_abs)
    if not _base_temp or _base_temp == os.sep:
        return origem
    # Nome temporário curto e independente do álbum (nome de 250
    # bytes + sufixo estouraria o limite do volume), reservado de
    # forma exclusiva com mkdir antes da troca.
    _temp = ""
    for _n in range(1, 100):
        _candidato = os.path.join(_base_temp, f".renomeando-{os.getpid()}-{_n}")
        try:
            os.mkdir(_candidato)
        except FileExistsError:
            continue
        except OSError:
            return origem
        _temp = _candidato
        break
    if not _temp:
        return origem
    _movido = False
    try:
        os.rmdir(_temp)
        os.rename(_origem_abs, _temp)
        _movido = True
        if ancestral:
            _nivel = os.path.dirname(_origem_abs)
            while True:
                os.rmdir(_nivel)
                if _nivel == _destino_abs:
                    break
                _nivel = os.path.dirname(_nivel)
        else:
            os.makedirs(os.path.dirname(_destino_abs), exist_ok=True)
        os.rename(_temp, _destino_abs)
    except OSError as e:
        # Recuperação: conteúdo nunca fica na temporária sem aviso.
        # No descendente a origem foi recriada vazia como pai do
        # destino: remove a cadeia vazia recriada (só rmdir, de
        # baixo p/ cima) antes de restaurar; se algo não sair com
        # segurança, devolve a temporária nomeada.
        if _movido and os.path.isdir(_temp):
            try:
                if not ancestral:
                    # Nível que o makedirs falho nem criou não pode
                    # travar a restauração: rmdir só no que existe,
                    # subindo até a origem mesmo com buraco no meio.
                    _nivel = os.path.dirname(_destino_abs)
                    while True:
                        with contextlib.suppress(OSError):
                            os.rmdir(_nivel)
                        if _nivel == _origem_abs:
                            break
                        _nivel = os.path.dirname(_nivel)
                if not os.path.exists(_origem_abs):
                    os.makedirs(os.path.dirname(_origem_abs), exist_ok=True)
                    os.rename(_temp, _origem_abs)
                else:
                    raise OSError("origem recriada com conteúdo")
            except OSError:
                if os.path.isdir(_temp):
                    ui.warn(
                        "Não foi possível corrigir o nome da pasta; conteúdo "
                        f"preservado em {_temp} ({e})"
                    )
                    return _temp
        if not _movido:
            with contextlib.suppress(OSError):
                os.rmdir(_temp)
        ui.warn(f"Não foi possível corrigir o nome da pasta ({e})")
        return origem
    _invalidar_cache_renomeio(origem, destino)
    return destino


def _renomear_pasta_seguro(
    origem: str, destino: str, *, raiz: str | None = None
) -> str:
    """Renomeia a pasta sem sobrescrever destino; devolve o caminho final.

    Destino igual à origem: nada a fazer. Destino existente vazio:
    remove e renomeia. Destino existente com conteúdo: NÃO mescla
    nem apaga -- mantém a origem e avisa (a qualidade real continua
    no resumo/sentinela; a pasta fica com o nome anterior).

    Destino ancestral da origem (ex.: ``{album_title}/{bit_depth:02}``
    provisório ``Álbum/[IN PROGRESS] 24``, final misto ``Álbum``) ou
    descendente dela: troca via pasta temporária irmã, só quando a
    cadeia entre os dois contém apenas a própria origem -- conteúdo
    alheio no caminho recusa sem tocar em nada. Falha no meio tenta
    restaurar a origem no lugar.
    """
    if not origem or not destino or os.path.abspath(origem) == os.path.abspath(destino):
        return origem
    if not os.path.isdir(origem):
        return origem
    _origem_abs = os.path.abspath(origem)
    _destino_abs = os.path.abspath(destino)
    # Identidade, não texto: raiz configurada por caminho com pai
    # symlink e origem pelo caminho real são a mesma pasta --
    # comparar só abspath deixava renomear a biblioteca inteira
    # (mesma regra do núcleo, Devin ultra-core #138).
    _origem_real = os.path.realpath(origem)
    _destino_real = os.path.realpath(destino)
    if raiz and os.path.realpath(str(raiz)) in (_origem_real, _destino_real):
        # Template sem componente (ex.: {bit_depth} misto) põe o
        # álbum na raiz da biblioteca: renomear a raiz inteira
        # moveria os outros álbuns junto -- nunca.
        ui.warn(
            "Pasta é a raiz da biblioteca e não foi renomeada: "
            f"{os.path.basename(origem) or origem} (mantida)"
        )
        return origem
    _ancestral = _origem_real.startswith(_destino_real + os.sep)
    _descendente = _destino_real.startswith(_origem_real + os.sep)
    if (_ancestral or _descendente) and (
        os.path.islink(origem) or os.path.islink(destino)
    ):
        # Troca aninhada no alvo real quebraria o link do último
        # componente: recusa sem tocar (renomear o link em si é o
        # caminho irmão).
        ui.warn(
            "Pasta de destino já existe e não foi sobrescrita: "
            f"{os.path.basename(destino)} (mantida "
            f"{os.path.basename(origem)})"
        )
        return origem
    if _ancestral or _descendente:
        _final = _renomear_pasta_aninhada(
            _origem_real, _destino_real, ancestral=_ancestral
        )
        if _final == _destino_real:
            return destino
        if _final == _origem_real:
            return origem
        return _final
    if os.path.exists(destino):
        try:
            if os.path.isdir(destino) and not os.listdir(destino):
                os.rmdir(destino)
            else:
                ui.warn(
                    "Pasta de destino já existe e não foi sobrescrita: "
                    f"{os.path.basename(destino)} (mantida "
                    f"{os.path.basename(origem)})"
                )
                return origem
        except OSError:
            return origem
    try:
        os.makedirs(os.path.dirname(destino) or ".", exist_ok=True)
        os.rename(origem, destino)
        # Destino irmão de um ancestral da origem (ex.: final
        # [INCOMPLETE] ao lado de Álbum/, trabalho em Álbum/24):
        # a cadeia que só continha a origem não fica vazia p/ trás.
        _pai_destino = os.path.dirname(_destino_abs)
        _nivel = os.path.dirname(_origem_abs)
        while _nivel != _pai_destino and _nivel.startswith(_pai_destino + os.sep):
            try:
                os.rmdir(_nivel)
            except OSError:
                break
            _nivel = os.path.dirname(_nivel)
        _invalidar_cache_renomeio(origem, destino)
        return destino
    except OSError as e:
        ui.warn(f"Não foi possível corrigir o nome da pasta ({e})")
        return origem


def dados_resumo(itens: list[dict], diagnostico: list[str] | None = None) -> dict:
    """Seções estruturadas do resumo final (desenho único do núcleo).

    Devolve kwargs para `ui.summary_downloads` (`itens`/`qualidade`/
    `diagnostico`), no lugar das notas em texto livre de antes -- quem
    desenha (largura, respiro, itens resumidos, cores) é o ultra-core.

    ``itens``: dicts com titulo/status (ok|existing|skipped|failed) e,
    quando houver, ``indice`` pronto (o mesmo índice da árvore/barra,
    de ``ui.index_from_meta``: "01/03" álbum de 1 disco, "01.01"
    multi-disco, "01/20" playlist, "03/12"/"03" faixa avulsa),
    ``qualidade_real`` (``QualidadeReal`` da faixa:
    probe/stream entregue), alvo e erro. Sem ``indice`` pronto, cai
    para a posição no lote com zero à esquerda ("01/03", nunca
    "1/3"). A seção de qualidade é o
    AGREGADO real das faixas baixadas/existentes, agrupado pelo
    núcleo: uniforme vira uma linha ("FLAC 24bit/96kHz · 15
    faixas"), misto vira uma linha por qualidade com contagem
    ("FLAC 24bit/192kHz · 1 faixa · FLAC 24bit/96kHz · 14 faixas"),
    desconhecida entra como grupo próprio -- nunca a maior faixa
    apresentada como o álbum inteiro. Item ``qualidade`` em texto
    (chamadores antigos) continua aceito pelo caminho legado.
    Falhas e puladas saem sempre todas (regra do núcleo), com o
    motivo no detalhe.
    """
    reais = [
        item.get("qualidade_real")
        for item in itens
        if item.get("status") in ("ok", "existing", "partial")
        and isinstance(item.get("qualidade_real"), QualidadeReal)
    ]
    # Faixa baixada sem qualidade real registrada conta como
    # desconhecida no agregado (não some do resumo nem ganha a
    # qualidade das outras).
    sem_real = sum(
        1
        for item in itens
        if item.get("status") == "ok"
        and not isinstance(item.get("qualidade_real"), QualidadeReal)
        and not item.get("qualidade")
    )
    agregado = (
        agregar_qualidades([*reais, *([None] * sem_real)])
        if reais or sem_real
        else None
    )
    entregues = [
        i["qualidade"] for i in itens if i.get("status") == "ok" and i.get("qualidade")
    ]
    uniforme_legado = (
        len(set(entregues)) == 1
        and all(i.get("status") in ("ok", "existing") for i in itens)
        and len(entregues) == sum(1 for i in itens if i.get("status") == "ok")
        and bool(entregues)
    )
    # Detalhe por item só quando a qualidade varia (misto/legado
    # variado): uniforme já está na seção de qualidade.
    detalhar = bool(
        (agregado is not None and not agregado.uniforme and agregado.total)
        or (agregado is None and entregues and not uniforme_legado)
    )
    # Parcial só com o status do núcleo novo; no antigo, status
    # desconhecido viraria glifo de ok -- aí sai como falha com o
    # motivo, nunca como concluída.
    _parcial_nucleo = (
        "parcial" if getattr(ui, "_RendererNucleo", None) is not None else "falha"
    )
    status_nucleo = {
        "ok": "ok",
        "existing": "existente",
        "skipped": "pulada",
        "failed": "falha",
        "partial": _parcial_nucleo,
        "parcial": _parcial_nucleo,
    }
    itens_resumo: list[ui.ItemResumo] = []
    for pos, item in enumerate(itens, start=1):
        status = item.get("status")
        detalhe = ""
        qualidade_item = item.get("qualidade_real")
        texto_item = (
            rotulo_resumo(qualidade_item)
            if isinstance(qualidade_item, QualidadeReal)
            else item.get("qualidade")
        )
        if status == "ok" and detalhar and texto_item:
            if item.get("alvo") and item["alvo"] != texto_item:
                detalhe = f"alvo {item['alvo']} → entregue {texto_item}"
            else:
                detalhe = f"entregue {texto_item}"
        elif status == "existing":
            detalhe = "já existia"
            if detalhar and texto_item:
                detalhe = f"já existia · {texto_item}"
        elif status == "skipped":
            detalhe = "pulada"
        elif status in ("partial", "parcial"):
            detalhe = item.get("erro") or item.get("motivo") or "por completar"
            if detalhar and texto_item:
                detalhe = f"{detalhe} · {texto_item}"
        elif status not in ("ok",):
            detalhe = item.get("erro") or "falhou"
        # Índice pronto por item (o mesmo da árvore/barra): o resumo
        # não recalcula posição/total do lote, que perdia o disco e o
        # zero à esquerda ([1/6] em vez de [01.01]). Sem índice
        # pronto, posição no lote pelo format_index ([01/03]).
        bruto = item.get("indice")
        if isinstance(bruto, (tuple, list)) and len(bruto) == 2:
            indice = ui.format_index(bruto[0], bruto[1])
        elif bruto:
            indice = str(bruto).strip().strip("[]").strip()
        else:
            # Prefixo histórico "[faixa 01/01]" de chamador antigo.
            achado = re.search(r"(\d+)\s*/\s*(\d+)", str(item.get("prefixo") or ""))
            indice = (
                ui.format_index(int(achado.group(1)), int(achado.group(2)))
                if achado
                else ui.format_index(pos, len(itens))
            )
        itens_resumo.append(
            ui.ItemResumo(
                titulo=str(item.get("titulo") or "?"),
                status=status_nucleo.get(str(status), "falha"),
                indice=indice,
                detalhe=detalhe,
            )
        )
    qualidade = ""
    if agregado is not None and agregado.total:
        qualidade = agregado.texto_resumo()
    elif uniforme_legado:
        unidade = "faixa" if len(entregues) == 1 else "faixas"
        qualidade = f"{entregues[0]} · {len(entregues)} {unidade}"
    return {
        "itens": itens_resumo,
        "qualidade": qualidade,
        "diagnostico": " ".join(
            str(linha).strip() for linha in (diagnostico or []) if str(linha).strip()
        ),
    }


def _indice_da_faixa(
    track_meta: dict, playlist_index: Any = None, playlist_total: Any = None
) -> str:
    """Índice único de exibição de uma faixa avulsa/playlist/lote.

    Playlist (posição conhecida): "01/20". Sem posição (faixa avulsa,
    lote, playlist como álbuns): o índice do álbum dela, "03/12" com
    total conhecido, "01.01" multi-disco, "03" sem total. É o mesmo
    índice na árvore, na barra de progresso e no resumo.
    """
    return ui.index_from_meta(track_meta, track_meta, playlist_index, playlist_total)


def _build_letras_report(
    resultado: Optional[dict],
    translation_lang: Optional[str],
    qobuz_translation_response: Any,
) -> dict:
    """
    Traduz o dict de retorno de LyricsEngine.fetch_and_inject() pro
    schema "letras" do report.json (situacao/sincronizada/bilingue/
    idioma_original/traducao_disponivel/fonte/destino/observacao).

    `qobuz_translation_response` decide "traducao_disponivel" -- e o
    resultado da consulta de traducao feita ANTES de chamar fetch_and_inject
    (ver _download_and_tag), mais confiavel que tentar deduzir isso do
    "language" combinado (ex.: "en+pt") que fetch_and_inject devolve,
    porque continua valendo mesmo quando a faixa acabou saindo por outra
    fonte (Musixmatch/LRCLIB/Genius, que nao sabem de traducao).
    """
    if not resultado:
        return {}

    if resultado.get("success"):
        situacao = "sucesso"
    elif resultado.get("error"):
        situacao = "falha"
    else:
        situacao = "nao_encontrada"

    idioma_original = ""
    lang = str(resultado.get("language") or "").strip().lower()
    partes_idioma = [parte for parte in lang.split("+") if parte and parte != "unknown"]
    if partes_idioma and lang.split("+")[0] != "unknown":
        idioma_original = partes_idioma[0]
    # Mesma língua dos dois lados não é bilíngue no report.
    bilingue_report = (
        bool(resultado.get("bilingual"))
        and len({parte.split("-")[0] for parte in partes_idioma}) > 1
    )

    destino_partes = []
    if resultado.get("embedded_lrc") or (
        resultado.get("embedded") and not resultado.get("embedded_ttml")
    ):
        destino_partes.append("metadata")
    if resultado.get("embedded_ttml"):
        destino_partes.append("TTML embutido")
    if resultado.get("saved_external"):
        destino_partes.append(".lrc/.txt")
    if resultado.get("saved_ttml"):
        destino_partes.append(".ttml")

    return {
        "situacao": situacao,
        "sincronizada": bool(resultado.get("synchronized")),
        "bilingue": bilingue_report,
        "tipo_traducao": resultado.get("translation_kind") or "",
        "idioma_original": idioma_original,
        "traducao_disponivel": (
            bool(qobuz_translation_response) if translation_lang else None
        ),
        "fonte": resultado.get("source") or "",
        "destino": " + ".join(destino_partes),
        "formato": resultado.get("lyrics_format") or "",
        "local": resultado.get("lyrics_location") or "",
        "campo_traducao": resultado.get("translation_field") or "",
        "observacao": resultado.get("error") or "",
    }


def _resultado_letra_evento(resultado: Any) -> dict[str, Any]:
    """Campos do evento ``fase=letra`` com o resultado, num evento só.

    O banner do Atalho mostra provedor + sincronia (+ tradução) na
    mesma tela (``LRCRED - sincronizada``), nunca fonte numa tela e
    sincronia noutra. Sem letra entregue, ``detalhe="sem_letra"`` e
    nenhum provedor inventado. Tradução só quando a letra entregue é
    bilíngue; o tipo (humana/automática) vai junto p/ quem consome o
    evento, sem o banner precisar caber os dois nomes.
    """
    if not isinstance(resultado, dict) or not resultado.get("success"):
        return {"detalhe": "sem_letra"}
    provedor = str(resultado.get("source") or "").strip()
    traducao = ""
    if resultado.get("bilingual"):
        traducao = str(resultado.get("translation_kind") or "").strip() or "sim"
    return {
        "detalhe": provedor,
        "provedor": provedor,
        "sincronizada": bool(resultado.get("synchronized")),
        "traducao": traducao,
    }


legacy_flag = False


QL_DOWNGRADE = "FormatRestrictedByFormatAvailability"
DEFAULT_FORMATS = {
    "MP3": [
        "{album_artist} - {album_title} ({year}) [MP3]",
        "{track_number} - {track_title}",
    ],
    "Unknown": [
        "{album_artist} - {album_title}",
        "{track_number} - {track_title}",
    ],
}

EMB_COVER_NAME = "embed_cover.jpg"
# Capa primeiro: o áudio só larga depois de a capa resolver (e a
# informação dela sair), mas capa demorada não trava o lote --
# vencido este prazo nomeado, o áudio começa e a busca segue. É o
# mesmo teto da busca Apple (30 s, igual nos três programas): a
# busca em si também vence aos 30 s e cai p/ a capa do Qobuz com
# motivo nomeado, sem segurar tags/lote além do teto.
PRAZO_CAPA_ANTES_AUDIO_S = PRAZO_BUSCA_CAPA_APPLE_S


async def aguardar_capa_antes_audio(cover_task: Any) -> Any:
    """Espera a capa antes do áudio, com prazo; devolve a origem.

    Informação da capa primeiro (a tarefa imprime ``Capa salva``/
    fallback uma vez); falha não derruba e demora além de
    ``PRAZO_CAPA_ANTES_AUDIO_S`` avisa uma vez e libera o áudio --
    a tarefa segue e cada faixa a aguarda nas tags, como antes.
    ``None`` = ainda não resolveu/sem capa (origem vem depois).
    """
    if cover_task is None:
        return None
    if cover_task.done():
        try:
            return cover_task.result()
        except Exception:
            return None
    try:
        return await asyncio.wait_for(
            asyncio.shield(cover_task), timeout=PRAZO_CAPA_ANTES_AUDIO_S
        )
    except asyncio.TimeoutError:
        ui.skip(
            f"Capa: demorou mais de {PRAZO_CAPA_ANTES_AUDIO_S:g}s; seguindo sem esperar"
        )
        return None
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.debug("Capa antes do áudio falhou", exc_info=True)
        return None


# Limite de tamanho pra capa (bytes). Capa da Apple em 10000x10000 pode vir pesada demais em raras excecoes (albuns com arte muito detalhada); acima disso a gente reduz a resolucao em cascata em vez de usar essa versao. 16MB cobre folgado o tamanho tipico de uma APIC embutida sem deixar o arquivo de audio inchado por causa da capa.
MAX_COVER_BYTES = 16 * 1024 * 1024

# Cascata de resolucoes da Apple, da maior pra menor, usada quando a 10000x10000bb estoura MAX_COVER_BYTES. artworkUrl100 troca livremente "100x100bb" por qualquer "NxNbb" na URL.
_APPLE_COVER_SIZES = [
    "10000x10000bb",
    "6000x6000bb",
    "3000x3000bb",
    "1200x1200bb",
    "600x600bb",
]

# Rotulos de origem da capa gravados nas tags ("Capa: ..."). Definidos em
# metadata.py e iguais aos do comando `tags` (retro_tags).
COVER_SOURCE_APPLE_LABEL = metadata.COVER_SOURCE_APPLE
COVER_SOURCE_QOBUZ_LABEL = metadata.COVER_SOURCE_QOBUZ

# Origem das capas ja' gravadas NESTA execucao, por caminho do arquivo (embed,
# ou salva quando nao ha' embed). Faixas seguintes do mesmo album reaproveitam
# o arquivo e precisam saber de onde ele veio.
_COVER_SOURCES: dict = {}

# Notas curtas (ex.: "capa Apple (HQ)") que a faixa de playlist/lote deixa para a
# linha "Em Progresso" dela, indexadas pelo mesmo rótulo "[índice] título" que essa
# linha usa. Em playlist/lote a capa não ganha linhas próprias: várias faixas
# rodam ao mesmo tempo e as linhas de capa se misturariam com as das outras.
_PROGRESS_NOTES: dict = {}


def _progress_tail(track_name: Any, size_mb: Any = None) -> str:
    """Métricas da linha "Em Progresso": tamanho (se conhecido) + nota da capa."""
    tamanho = f"{size_mb:.1f} MB" if size_mb is not None else ""
    return ui.join_meta(tamanho, _PROGRESS_NOTES.get(track_name, ""))


def _renomear_sem_sobrescrever(origem: str, destino: str) -> bool:
    """Reserva o destino atomicamente antes de publicar o áudio renomeado.

    ``os.rename`` substitui um arquivo existente em POSIX. A reserva com
    ``O_EXCL`` fecha a corrida entre a checagem e a renomeação de duas faixas
    paralelas que convergem para o mesmo nome final.
    """
    try:
        fd = os.open(destino, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return False
    try:
        reservado = os.fstat(fd)
    finally:
        os.close(fd)

    try:
        os.replace(origem, destino)
    except BaseException:
        # Só remove o marcador que esta chamada reservou; não toca em um
        # destino que outro processo tenha substituído nesse intervalo.
        try:
            atual = os.stat(destino, follow_symlinks=False)
            if (atual.st_dev, atual.st_ino) == (reservado.st_dev, reservado.st_ino):
                os.unlink(destino)
        except OSError:
            pass
        raise
    return True


logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


TIERS_QUALIDADE = [27, 7, 6, 5]


def tiers_para_tentar(qualidade: Any, *, permitir_fallback: bool) -> list:
    """Qualidades tentadas no download de uma faixa, da pedida para baixo.

    Sem fallback (``allow_quality_fallback=false``/``--no-fallback``),
    só a qualidade pedida: falha de rede/servidor não desce o tier em
    silêncio. Antes o loop tentava todos os tiers abaixo mesmo com o
    fallback desligado -- a config só valia para pular o álbum/faixa
    cuja qualidade máxima já não atendia ao pedido.
    """
    try:
        inicio = TIERS_QUALIDADE.index(int(qualidade))
    except (TypeError, ValueError):
        inicio = 0
    tiers = TIERS_QUALIDADE[inicio:]
    return tiers if permitir_fallback else tiers[:1]


class Download:
    """
    O motor principal de Download, responsavel por buscar os arquivos de
    audio, booklets e metadados. Uma instancia = 1 item (album, faixa ou
    faixa de playlist). Ponto de entrada publico: download_id_by_type().
    """

    # Opcionais, preenchidos por quem usa o `retry` (core.py) depois de criar a
    # instancia; os valores padrao mantem o fluxo normal inalterado.
    force_album_dir: Optional[str] = None
    only_track_ids: Optional[set[str]] = None
    suppress_album_summary: bool = False
    # Retomada do mesmo álbum: a pasta de origem tinha marcador
    # [INCOMPLETE]/[IN PROGRESS]. Faixa já entregue não baixa de
    # novo nem rebaixa: completa tags/capa/letra no mesmo arquivo.
    retomada_incompleta: bool = False
    # Force interno (sem flag nova de download): sobrescreve a
    # faixa existente no mesmo lugar, sem cópia ao lado.
    force_download: bool = False
    # Cópia já localizada na biblioteca (playlist): completa nela,
    # sem duplicar na pasta da playlist.
    existente_para_completar: Optional[str] = None

    def __init__(
        self,
        client: Any,
        item_id: str,
        path: str,
        quality: int,
        embed_art: bool = False,
        albums_only: bool = False,
        # downgrade_quality = allow_quality_fallback (padrão ligado,
        # como no config; desligado, o loop de tiers não desce).
        downgrade_quality: bool = True,
        cover_og_quality: bool | None = None,
        no_cover: bool = False,
        folder_format: Any = None,
        track_format: Any = None,
        fetch_lyrics: bool = True,
        no_lrc_files: bool = False,
        genius_token: Optional[str] = None,
        no_credits: bool = False,
        settings: Optional[QobuzDLSettings] = None,
        download_db: Any = None,
        is_playlist: bool = False,
        playlist_track_number: Optional[int] = None,
        playlist_total: Optional[int] = None,
        booklet_only: bool = False,
        playlist_as_albums: bool = False,
        playlist_title: Optional[str] = None,
        playlist_id: Optional[str] = None,
        cover_cache: Any = None,
        letras_cache: Any = None,
    ) -> None:
        """Initialize downloader with client, item ID, quality settings, and formatting options."""
        self.client = client
        self.item_id = item_id
        self.path = path
        self.quality = quality
        self.albums_only = albums_only
        self.embed_art = embed_art
        self.downgrade_quality = downgrade_quality
        # og_cover: quem não passa explicitamente herda das settings
        # (padrão ligado = capa Apple HQ primeiro, igual ao tidal).
        self.cover_og_quality = (
            bool(getattr(settings, "cover_og_quality", True))
            if cover_og_quality is None
            else cover_og_quality
        )
        self.no_cover = no_cover
        self.folder_format = folder_format or DEFAULT_FOLDER
        self.track_format = track_format or DEFAULT_TRACK
        self.no_credits = no_credits
        self.booklet_only = booklet_only
        # Cliente HTTP compartilhado pelo lote (keepalive entre faixas e
        # álbuns): quem cria um Download por item não refaz DNS/TLS a cada
        # item. ``close_session`` devolve a referência; o cliente só fecha
        # quando o último item do lote termina.
        self.http_session, self._http_compartilhado = adquirir_cliente_compartilhado(
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept": "audio/webm,audio/ogg,audio/wav,audio/*;q=0.9,*/*;q=0.5",
                "Connection": "keep-alive",
            },
            fabrica=make_client,
        )
        self._sessao_fechada = False
        self._sessao_adquirida = self.http_session
        self._stream_sondado: Any = None
        # Cache de capa do LOTE (álbum -> bytes/origem), compartilhado entre
        # os Download do mesmo lote quando quem chama passa o mesmo dict:
        # playlist agrupa por álbum, álbum busca uma vez, faixa avulsa só a
        # dela. Sem dict do chamador, cada item tem o seu (álbum já busca
        # uma vez para todas as faixas).
        self.cover_cache: dict = cover_cache if cover_cache is not None else {}
        # Dedup de letras do Qobuz no lote (faixa repetida entre itens
        # da playlist/retry): (track_id, idioma) -> tarefa compartilhada,
        # resultado negativo incluído, sem repetir rede nem mudar a
        # ordem original/tradução. Quem chama pode passar o mesmo dict
        # entre itens, como o cover_cache.
        self._letras_qobuz_cache: dict = (
            letras_cache if letras_cache is not None else {}
        )

        self.settings = settings or QobuzDLSettings()
        self.download_db = download_db

        self.fetch_lyrics = fetch_lyrics
        self.no_lrc_files = no_lrc_files
        if self.fetch_lyrics:
            self.lyrics_engine = LyricsEngine(
                genius_token,
                settings=self.settings,
            )

        self.is_playlist = is_playlist
        self.playlist_track_number = playlist_track_number
        # Total da playlist, só para o índice de exibição ([01/20]).
        self.playlist_total = playlist_total
        self.playlist_as_albums = playlist_as_albums
        self.playlist_title = playlist_title
        self.playlist_id = playlist_id

        self._original_folder_format = folder_format or DEFAULT_FOLDER
        self._original_track_format = track_format or DEFAULT_TRACK
        self._original_multiple_disc_track_format = (
            settings.multiple_disc_track_format
            if settings is not None
            else DEFAULT_MULTIPLE_DISC_TRACK
        )

    async def download_id_by_type(
        self,
        track: bool = True,
        is_parallel: bool = False,
        position_pool: Any = None,
        suppress_header: bool = False,
        suppress_track_summary: bool = False,
    ) -> Any:
        """Download an item by ID and type (album, track, artist, etc.)."""
        self.folder_format = self._original_folder_format
        self.track_format = self._original_track_format
        self.settings.multiple_disc_track_format = (
            self._original_multiple_disc_track_format
        )

        try:
            if not track:
                return await self.download_release(suppress_header=suppress_header)
            else:
                return await self.download_track(
                    is_parallel=is_parallel,
                    position_pool=position_pool,
                    suppress_header=suppress_header,
                    suppress_track_summary=suppress_track_summary,
                )
        finally:
            await self.close_session()

    async def close_session(self) -> None:
        """Close the HTTP session and release resources."""
        # Pré-buscas de letra ainda em voo (faixa falhou/pulada): cancela
        # a espera; a thread do executor termina sozinha, em silêncio
        # (quiet), sem segurar o fechamento nem vazar linha.
        for _tarefa in list(getattr(self, "_prefetch_letra_tasks", ()) or ()):
            _tarefa.cancel()
        if hasattr(self, "lyrics_engine"):
            try:
                self.lyrics_engine.close()
            except Exception as e:
                logger.debug(f"Falha ao fechar lyrics_engine (ignorado): {e}")

        session: Any = getattr(self, "http_session", None)
        if session is not None and not getattr(self, "_sessao_fechada", False):
            self._sessao_fechada = True
            adquirida: Any = getattr(self, "_sessao_adquirida", None)
            try:
                if (
                    getattr(self, "_http_compartilhado", False)
                    and adquirida is not None
                ):
                    await liberar_cliente_compartilhado(adquirida)
                if session is not adquirida:
                    await session.aclose()
                elif not getattr(self, "_http_compartilhado", False):
                    await session.aclose()
            except Exception as e:
                logger.debug(f"Falha ao fechar http_session (ignorado): {e}")

    async def _scan_local_cacheado(self, dirn: str) -> dict:
        """Scan da pasta uma vez por álbum (existente não rescaneia por faixa)."""
        cache = self.__dict__.setdefault("_scan_local_cache", {})
        chave = os.path.abspath(str(dirn))
        if chave in cache:
            return cache[chave]
        travas = self.__dict__.setdefault("_scan_local_travas", {})
        trava = travas.setdefault(chave, asyncio.Lock())
        async with trava:
            if chave not in cache:
                try:
                    cache[chave] = await rodar("scan", scan_dest_folder, dirn)
                except Exception:
                    logger.debug("Scan local falhou", exc_info=True)
                    cache[chave] = {}
            return cache[chave]

    async def _process_track(
        self,
        idx: Any,
        i: Any,
        *,
        dirn: Any,
        album_meta: Any,
        is_multiple: Any,
        is_parallel: Any,
        position_pool: Any,
        semaphore: Any,
        report_track: Any,
        cover_source: Any = None,
        cover_task: Any = None,
        pipeline: Any = None,
        sentinel_tracks: Optional[dict] = None,
    ) -> Any:
        """Processa e baixa UMA faixa do álbum.

        Decide se a faixa é pulada (não-streamable ou apenas amostra),
        tenta obter a URL de stream, baixa+tageia, e reporta o resultado
        via `report_track` (callback assíncrono).

        EXTRAÍDO de dentro de `download_release()`, onde antes vivia como
        uma função aninhada chamada `process_track` -- fechava sobre
        `dirn`/`album_meta`/`semaphore`/etc. em vez de recebê-los como
        parâmetro, o que tornava impossível chamar/testar essa lógica sem
        rodar `download_release()` inteiro (metadados do álbum, formato,
        diretórios, handler de SIGINT, capa...). Comportamento idêntico
        ao original -- só trocou closure por parâmetros explícitos; o
        `download_release()` agora só tem um `process_track(idx, i)`
        fininho que repassa pra cá (ver mais abaixo).
        """

        def _registrar_sentinela(
            success: bool,
            caminho: Any = None,
            qualidade_real: Any = None,
            tier_entregue: Any = None,
            fallback: bool = False,
            incompletudes: Any = None,
            motivo: str = "",
        ) -> None:
            # Sucesso REAL + caminho + qualidade REAL da faixa p/ a
            # sentinela (payload único do núcleo) e para o agregado
            # do álbum (resumo/pasta/banco); quem monta o payload é
            # o download_release.
            if sentinel_tracks is not None:
                entrada: dict[str, Any] = {"success": success}
                if caminho:
                    entrada["path"] = os.path.relpath(caminho, dirn)
                if isinstance(qualidade_real, QualidadeReal):
                    entrada["qualidade_real"] = qualidade_real
                if tier_entregue is not None:
                    entrada["tier_entregue"] = tier_entregue
                if fallback:
                    entrada["fallback"] = True
                if incompletudes:
                    entrada["incompletudes"] = list(incompletudes)
                if motivo:
                    entrada["motivo"] = motivo
                sentinel_tracks[str(i.get("id"))] = entrada

        if abort_event.is_set():
            _registrar_sentinela(False)
            return False
        async with semaphore:
            # Índice único da faixa ([01/03] / [01.01]): árvore, barra
            # e resumo mostram o mesmo.
            _indice = ui.index_from_meta(i, album_meta)
            ui.set_track_index(_indice)

            t_num = str(i.get("track_number", idx + 1)).zfill(2)
            _media_count = album_meta.get("media_count", 1)
            t_label = _indice or format_track_label(i, _media_count, default=idx + 1)
            t_title = i.get("title", "Faixa Desconhecida")

            # Existente no disco (identidade por ID, pasta limpa ou
            # [INCOMPLETE]): audita/completa sem pedir stream -- sem
            # rede à toa p/ pular completa, e catálogo virado amostra
            # não derruba o áudio local válido.
            _local_retomada = False
            if not getattr(self, "force_download", False) and not getattr(
                getattr(self, "settings", None), "force_download", False
            ):
                _scan = getattr(self, "_scan_local_cacheado", None)
                if _scan is not None:
                    _no_disco = await _scan(dirn)
                else:
                    try:
                        _no_disco = await rodar("scan", scan_dest_folder, dirn)
                    except Exception:
                        logger.debug("Scan local falhou", exc_info=True)
                        _no_disco = {}
                _tid = str(i.get("id") or "")
                _caminho_local = _no_disco.get(_tid) or _no_disco.get(
                    int(_tid) if _tid.isdigit() else _tid
                )
                _local_retomada = bool(
                    _caminho_local and os.path.isfile(_caminho_local)
                )
                if _local_retomada and getattr(
                    self.settings, "verify_after_download", False
                ):
                    # Corrompido com tags legíveis não entra no
                    # atalho sem URL: volta ao fluxo normal, que
                    # isola o arquivo e baixa a reposição.
                    (
                        _ok_integridade,
                        _msg,
                    ) = await asyncio.get_running_loop().run_in_executor(
                        heavy_executor(getattr(self.settings, "max_workers", 1)),
                        lambda: verify_audio_integrity(_caminho_local),
                    )
                    if _ok_integridade is False:
                        _local_retomada = False
            streamable, reason = is_track_streamable(i)
            if not streamable and not _local_retomada:
                ui.skip(f"Indisponível: {t_title} ({reason})")
                create_missing_placeholder(i, dirn, reason, _media_count)
                await report_track(i, t_num, "pulada", reason)
                _registrar_sentinela(False)
                return "skipped"

            parse: Any = {}
            try:
                if _local_retomada:
                    raise _FaixaLocalRetomada
                _sondado = getattr(self, "_stream_sondado", None)
                if _sondado and _sondado[0] == str(i.get("id")):
                    self._stream_sondado = None
                    parse = _sondado[1]
                else:
                    parse = await self.client.get_track_url(
                        i["id"], fmt_id=self.quality
                    )
            except _FaixaLocalRetomada:
                parse = {}
            except Exception as e:
                ui.error(f"Erro de API na faixa [{t_label}] (ID: {i['id']}): {e}")
                create_missing_placeholder(i, dirn, f"Erro de API: {e}", _media_count)
                await report_track(i, t_num, "falha", f"Erro de API: {e}")
                _registrar_sentinela(False)
                return False

            if _local_retomada or not resposta_e_amostra(parse):
                is_mp3 = True if int(self.quality) == 5 else False
                letras_info: dict[str, object] = {}

                async def _baixar_e_marcar() -> Any:
                    # Resultado POR CHAMADA (como `letras_out`): um atributo
                    # único no objeto era sobrescrito por outra faixa em
                    # paralelo e, nos caminhos de falha que não o definiam,
                    # deixava valer o resultado da faixa anterior.
                    resultado_info: dict[str, Any] = {}
                    res = await self._download_and_tag(
                        dirn,
                        idx,
                        parse,
                        i,
                        album_meta,
                        False,
                        is_mp3,
                        i.get("media_number") if is_multiple else None,
                        is_parallel=is_parallel,
                        position_pool=position_pool,
                        letras_out=letras_info,
                        cover_source=cover_source,
                        cover_task=cover_task,
                        outcome_out=resultado_info,
                    )
                    outcome = resultado_info.get("outcome")
                    if outcome is None:
                        outcome = "downloaded" if res is True else "failed"
                    elif res is not True and outcome not in ("skipped", "partial"):
                        # Retorno diferente de True é falha (parcial é
                        # áudio presente por completar, não falha total).
                        outcome = "failed"

                    status = {
                        "downloaded": "ok",
                        "existing": "ok",
                        "partial": "parcial",
                        "skipped": "pulada",
                        "failed": "falha",
                    }.get(outcome, "falha")

                    motivo = (
                        "Arquivo já existente"
                        if outcome == "existing"
                        else (
                            str(resultado_info.get("motivo") or "")
                            or "Faixa indisponível ou ignorada"
                            if outcome in ("skipped", "failed", "partial")
                            else ""
                        )
                    )

                    await report_track(i, t_num, status, motivo, letras=letras_info)
                    # Qualidade real da faixa: a que o download
                    # registrou (probe/stream entregue, fallback
                    # incluído); sem registro, o stream desta faixa
                    # -- nunca o máximo do catálogo nem o teto do tier.
                    _qualidade_faixa = resultado_info.get("qualidade_real")
                    if not isinstance(_qualidade_faixa, QualidadeReal):
                        _qualidade_faixa = qualidade_de_stream(parse, self.quality)
                    _registrar_sentinela(
                        outcome in ("downloaded", "existing"),
                        resultado_info.get("path"),
                        qualidade_real=_qualidade_faixa,
                        tier_entregue=resultado_info.get("tier_entregue"),
                        fallback=bool(resultado_info.get("fallback")),
                        incompletudes=resultado_info.get("incompletudes"),
                        motivo=motivo if outcome == "partial" else "",
                    )

                    if outcome == "partial":
                        return "partial"
                    if outcome == "existing":
                        return "existing"
                    if outcome == "skipped":
                        return "skipped"
                    if outcome == "failed":
                        return False

                    return True

                if pipeline is None:
                    return await _baixar_e_marcar()
                # Pipeline: volta assim que o download termina e devolve a tarefa
                # (pós-processamento em andamento); o download_release a aguarda
                # depois, com resolve_pending.
                return await pipeline.run(_baixar_e_marcar)
            else:
                ui.skip(f"Pulada: {t_title} (Apenas amostra/demo)")
                create_missing_placeholder(
                    i, dirn, "Apenas amostra/demo (30s)", _media_count
                )
                await report_track(i, t_num, "pulada", "Apenas amostra/demo (30s)")
                _registrar_sentinela(False)
                return "skipped"

    async def _absorb_playlist_copies(
        self, dest_files: Any = None, dest_dir: Any = None, **reg: Any
    ) -> None:
        """Álbum/faixa avulsa concluído: tira das playlists a cópia duplicada.

        `dest_files`: {id da faixa: caminho do arquivo no álbum}; ou
        `dest_dir`: pasta do álbum, varrida aqui (só se o recurso estiver
        ligado). Nunca derruba o download (erro vira log de debug).
        """
        if getattr(self, "is_playlist", False):
            return
        cfg = getattr(self, "settings", None)
        root = getattr(cfg, "library_root", None)
        if not root:
            return
        # Com playlist_dedupe desligado as playlists não são tocadas, mas as
        # faixas continuam sendo REGISTRADAS no banco (é o que evita baixá-las
        # de novo depois).
        dedupe = bool(getattr(cfg, "playlist_dedupe", True))
        try:
            if dest_files is None and dest_dir:
                dest_files = await rodar("scan", scan_dest_folder, dest_dir)
            if not dest_files:
                return
            stats = await absorb_playlist_copies(
                root,
                self.download_db,
                dest_files,
                reg={"quality": self.quality, **reg},
                dedupe=dedupe,
            )
        except Exception as e:
            logger.debug(f"Limpeza de duplicatas playlist/álbum falhou: {e}")
            return
        n = len(stats["absorbed"])
        if n:
            ui.ok(
                f"{n} faixa(s) que já existiam em outra pasta (playlist ou "
                "faixa avulsa) agora ficam só neste álbum:"
            )
            for _tid, antigo, novo in stats["absorbed"][:12]:
                ui.info(
                    f"    · {os.path.basename(novo)}  ←  "
                    f"{pasta_de_origem(antigo, root)}"
                )
            if n > 12:
                ui.info(f"    … e mais {n - 12} faixa(s)")
        for kept in stats["kept"]:
            ui.skip(
                "Cópia existente mantida (qualidade maior que a do álbum): "
                f"{os.path.basename(kept)} (em {pasta_de_origem(kept, root)})"
            )

    async def download_release(self, suppress_header: bool = False) -> Any:
        """Download a full album/release with all tracks."""
        album_meta = await self.client.get_album_meta(self.item_id)

        if not album_meta.get("streamable"):
            raise NonStreamable("Este lançamento nao está disponível para streaming")

        if self.albums_only and (
            album_meta.get("release_type") != "album"
            or album_meta.get("artist").get("name") == "Various Artists"
        ):
            ui.skip(f"Ignorando Single/EP/VA: {album_meta.get('title', 'n/a')}")
            return

        album_title = _get_title(album_meta)
        url = album_meta.get("url", "")
        release_date = album_meta.get("release_date_original", "")

        # --since/--before (lote 3): fora do intervalo pula sem contar
        # como falha (True), diferente do albums_only acima.
        _since = getattr(self.settings, "since_date", None)
        _before = getattr(self.settings, "before_date", None)
        if (_since or _before) and not data_no_intervalo(release_date, _since, _before):
            ui.skip(
                f"Fora do intervalo de datas: {album_title} "
                f"({release_date or 'sem data'}; {_since or '...'} a {_before or '...'})"
            )
            return True

        format_info = await self._get_format(album_meta)
        file_format, quality_met, bit_depth, sampling_rate = format_info

        if not self.downgrade_quality and not quality_met:
            ui.skip(
                f"Pulando {album_title}: qualidade pedida não disponível "
                "para este álbum"
            )
            return

        if getattr(self.settings, "check_storage", False):
            tracks = album_meta.get("tracks", {}).get("items", [])
            duration = album_meta.get("duration") or sum(
                float(track.get("duration") or 0) for track in tracks
            )
            estimate = estimate_audio_bytes(
                duration,
                self.quality,
                bit_depth=bit_depth,
                sampling_rate=sampling_rate,
            )
            if estimate:
                try:
                    ensure_free_space(self.path, estimate)
                except InsufficientStorageError as exc:
                    ui.error(str(exc))
                    ui.detail(
                        f"Estimativa do álbum {album_title}: {format_bytes(estimate)}."
                    )
                    return False

        track_count = len(album_meta.get("tracks", {}).get("items", []))
        artist_name = _safe_get(album_meta, "artist", "name", default="")
        # Usado so pro report.json (cabecalho + campo por faixa) -- mais
        # preciso que `artist_name` pra releases com mais de um main-artist
        # oficial, mas nao mexe em nomeacao de pasta/arquivo/tags, que
        # continuam usando `artist_name` como sempre usaram.
        report_artist_name = _artist_label(album_meta, fallback=artist_name)
        # Classificacao Single/EP/Album do release (regra por contagem real
        # de faixas -- ver `classify_release_type` em utils.py). Como e o
        # MESMO release pra toda faixa deste download, calcula uma vez so
        # e usa tanto no cabecalho quanto (repetido) em cada faixa.
        report_tipo_lancamento = format_release_type(
            album_meta.get("release_type"),
            track_count=album_meta.get("track_count", track_count),
            title=album_title,
            version=album_meta.get("version"),
            duration_seconds=album_meta.get("duration"),
        )
        release_year = str(album_meta.get("release_date_original", ""))[:4]

        # Qualidade real em tudo: a sondagem da faixa de maior
        # qualidade (_get_format) é só ESTIMATIVA (quality_met,
        # espaço, formato provável) -- não é a qualidade do álbum.
        # A pasta provisória sai do agregado do CATÁLOGO limitado ao
        # tier pedido (misto já nasce misto) e é corrigida no fim
        # pelo agregado real das faixas; o cabeçalho mostra a pedida
        # e o máximo do catálogo rotulado como máximo.
        _agregado_catalogo = agregado_catalogo_album(album_meta, self.quality)
        _max_catalogo = qualidade_catalogo_album(album_meta)
        album_attr = self._get_album_attr(
            album_meta, album_title, file_format, bit_depth, sampling_rate
        )
        album_attr.update(valores_template_agregado(_agregado_catalogo))

        self._determine_formats(
            album_meta=album_meta,
            album_attr=album_attr,
            tracks_meta=album_meta["tracks"]["items"],
            track_attr=None,
            is_track=False,
            file_format=file_format,
            settings=self.settings,
        )

        legacy_flag = (
            getattr(self.settings, "legacy_charmap", False)
            if hasattr(self, "settings")
            else False
        )

        target_dirn = process_folder_format_with_subdirs(
            self.folder_format, album_attr, self.path, legacy_charmap=legacy_flag
        )
        # `retry`: repete faixas NA PASTA onde o álbum já está, mesmo que o
        # folder_format tenha mudado desde então (senão criaria outra pasta e
        # baixaria o álbum inteiro de novo).
        _pasta_forcada = getattr(self, "force_album_dir", None)
        _nome_renderizado = os.path.basename(target_dirn)
        if _pasta_forcada:
            target_dirn = _pasta_forcada

        base_path, folder_name = os.path.split(target_dirn)

        incomplete_dirn = os.path.join(base_path, f"[INCOMPLETE] {folder_name}")
        inprogress_dirn = os.path.join(base_path, f"[IN PROGRESS] {folder_name}")

        is_standard_album = not getattr(self, "is_playlist", False)
        # Formato sem subpasta ("." ou vazio): o destino é a raiz da
        # biblioteca -- nunca renomear a raiz como pasta de trabalho/
        # incompleta do álbum.
        _eh_raiz = not folder_name or os.path.normpath(target_dirn) == os.path.normpath(
            str(self.path)
        )
        if _eh_raiz:
            target_dirn = str(self.path)
            working_dirn = target_dirn
            incomplete_dirn = target_dirn
            inprogress_dirn = target_dirn

        # Álbuns homônimos (mesmo título e 1º artista, IDs diferentes)
        # calculam a mesma pasta: se a pasta existente é de OUTRO álbum
        # (sentinela/tag), este ganha destino estável com sufixo de ID,
        # preservado também na correção de pasta da finalização. O
        # `retry` (pasta forçada) já sabe onde o álbum está: não mexe.
        _sufixo_homonimo = ""
        if _pasta_forcada and not _eh_raiz:
            # `retry` de homônimo: a pasta forçada já traz o sufixo de
            # ID; preservá-lo na renderização final, senão a pasta
            # concluída tenta voltar ao nome do outro álbum e fica
            # marcada [IN PROGRESS].
            _sufixo_homonimo = _sufixo_da_pasta_forcada(
                folder_name, album_meta.get("id") or self.item_id, _nome_renderizado
            )
        if not _eh_raiz and not _pasta_forcada:
            target_dirn, _sufixo_homonimo = _resolver_destino_album(
                base_path,
                folder_name,
                album_meta.get("id") or self.item_id,
                exigir_identidade=bool(getattr(self, "booklet_only", False)),
            )
            if _sufixo_homonimo:
                base_path, folder_name = os.path.split(target_dirn)
                incomplete_dirn = os.path.join(base_path, f"[INCOMPLETE] {folder_name}")
                inprogress_dirn = os.path.join(
                    base_path, f"[IN PROGRESS] {folder_name}"
                )
                ui.warn(
                    "Já existe uma pasta com esse nome de outro álbum; "
                    f"este vai para '{folder_name}' para não misturar."
                )

        # Retomada do mesmo álbum: pasta [INCOMPLETE]/[IN PROGRESS]
        # (variantes de caixa/espaço e tag de qualidade antiga
        # incluídas) é ESTE álbum incompleto, nunca uma pasta nova.
        # Faixa já entregue completa tags/capa/letra sem baixar o
        # áudio de novo; o marcador só sai na finalização completa.
        self.retomada_incompleta = False
        _album_id_retomada = album_meta.get("id") or self.item_id
        if is_standard_album and not _eh_raiz:
            working_dirn = inprogress_dirn
            _origem_retomada: Optional[str] = None
            try:
                if await rodar("scan", os.path.isdir, inprogress_dirn):
                    # Interrupção anterior já deixou a pasta de
                    # trabalho: continua nela, sem renomear a
                    # incompleta por cima nem criar outra.
                    _origem_retomada = inprogress_dirn
                elif await rodar("scan", os.path.isdir, incomplete_dirn):
                    _origem_retomada = incomplete_dirn
                    await rodar("escrita", os.rename, incomplete_dirn, working_dirn)
                else:
                    # Variante do marcador/tag antiga ou pasta limpa
                    # já existente: mesma pasta do álbum (identidade
                    # confirmada desempata homônimos/qualidades).
                    _existente = await rodar(
                        "scan",
                        _pasta_existente_do_album,
                        base_path,
                        folder_name,
                        _album_id_retomada,
                    )
                    if _existente:
                        _origem_retomada = _existente
                        await rodar("escrita", os.rename, _existente, working_dirn)
                    elif await rodar("scan", os.path.isdir, target_dirn):
                        _origem_retomada = target_dirn
                        await rodar("escrita", os.rename, target_dirn, working_dirn)
            except OSError as e:
                ui.warn(
                    "Não foi possível renomear a pasta existente para [IN PROGRESS]. "
                    f"Operando na pasta existente, sem duplicar. ({e})"
                )
                # Renomear falhou: trabalha onde o álbum já está,
                # nunca numa pasta limpa nova ao lado da incompleta.
                working_dirn = (
                    _origem_retomada
                    if _origem_retomada and os.path.isdir(_origem_retomada)
                    else target_dirn
                )
            if (
                _origem_retomada
                and _estado_marcador_pasta(os.path.basename(_origem_retomada)) != "ok"
            ):
                self.retomada_incompleta = True
        else:
            working_dirn = target_dirn
            if (
                not await rodar("scan", os.path.exists, working_dirn)
                and not _pasta_forcada
            ):
                _existente = await rodar(
                    "scan",
                    _pasta_existente_do_album,
                    base_path,
                    folder_name,
                    _album_id_retomada,
                )
                if _existente:
                    if _estado_marcador_pasta(os.path.basename(_existente)) != "ok":
                        self.retomada_incompleta = True
                    working_dirn = await rodar(
                        "escrita",
                        _renomear_pasta_seguro,
                        _existente,
                        target_dirn,
                        raiz=str(self.path),
                    )

        try:
            await rodar("escrita", os.makedirs, working_dirn, exist_ok=True)
        except OSError as e:
            # Pasta não criável (ex.: EPERM no sandbox do iOS) é falha
            # DESTE álbum, com a causa na tela -- não exceção genérica
            # derrubando o lote inteiro.
            ui.error(f"Não foi possível criar a pasta do álbum '{working_dirn}': {e}")
            return False
        dirn = working_dirn

        media_count = album_meta.get("media_count", 1)
        is_multiple = True if media_count > 1 else False

        delay_time = getattr(self.settings, "delay", 0)
        if delay_time == 0 and "--delay" in sys.argv:
            try:
                delay_time = float(sys.argv[sys.argv.index("--delay") + 1])
            except (ValueError, IndexError) as e:
                logger.debug(f"--delay com valor invalido, ignorando: {e}")

        active_workers = max(1, int(getattr(self.settings, "max_workers", 1)))
        is_parallel = False
        mode_label = "Sequencial"

        if delay_time > 0:
            active_workers = 1
            mode_label = "Sequencial (Safety Delay ativo)"
        elif active_workers > 1 and track_count > 1:
            is_parallel = True
            mode_label = f"Paralelo ({active_workers} workers)"

        # Relogio do "Tempo total" do resumo: comeca quando o cabecalho sai.
        _album_started = time.monotonic()

        if not suppress_header:
            _faixas_label = str(track_count)
            if is_multiple:
                _faixas_label += f" · {media_count} discos"
            print_download_header(
                "ÁLBUM",
                [
                    ("Título", album_title),
                    ("Artista", artist_name),
                    ("Tipo", release_type_label(report_tipo_lancamento)),
                    ("Ano", release_year or "--"),
                    (
                        "Gravadora",
                        _safe_get(album_meta, "label", "name", default=""),
                    ),
                    ("Gênero", _safe_get(album_meta, "genre", "name", default="")),
                    ("Faixas", _faixas_label),
                    ("Duração", clock_label(_album_duration_seconds(album_meta))),
                    # Antes de baixar não há qualidade entregue: só a
                    # pedida. Pedido → real é do resumo, com o
                    # agregado sondado/entregue de verdade.
                    ("Qualidade pedida", quality_request_label(self.quality)),
                    ("Modo", mode_label),
                    ("Destino", destination_label(target_dirn, self.path)),
                ],
            )

        position_pool = _PositionPool(active_workers) if is_parallel else None

        failed_tracks = 0
        aborted_by_user = False
        # Lido no `finally` (resumo); sem valor inicial, um cancelamento antes
        # da medição escondia o CancelledError com um UnboundLocalError.
        _bytes_baixados = 0
        cancelled_by_task = False
        results: list[Any] = []
        # Sucesso real + caminho de cada faixa p/ a sentinela.
        sentinel_tracks: dict[str, dict] = {}
        cover_source: Any = None
        abort_event.clear()

        original_sigint = None
        sigint_instalado = False

        def custom_sigint_handler(_sig: Any, _frame: Any) -> None:
            """Handle Ctrl+C during downloads."""
            abort_event.set()
            raise KeyboardInterrupt

        try:
            original_sigint = signal.getsignal(signal.SIGINT)
            signal.signal(signal.SIGINT, custom_sigint_handler)
            sigint_instalado = True
        except Exception as e:
            logger.debug(f"Nao foi possivel instalar handler de SIGINT: {e}")

        try:
            # Informação da capa PRIMEIRO na preparação do álbum, acima
            # do Digital Booklet: a capa é procurada (uma vez) e
            # aguardada com prazo antes de booklet/goodies/áudios.
            if self.settings.no_cover:
                ui.skip("Pulando capa")

            # None = origem desconhecida/sem capa: nenhuma linha "Capa: ..." e'
            # gravada (antes ficava sem valor e levantava NameError).
            cover_source = None
            cover_task = None
            _capa_aguardada = False
            if self.settings.no_cover and not self.settings.embed_art:
                pass
            else:
                # Capa primeiro: tarefa lançada já e aguardada antes
                # da largada das faixas (prazo nomeado, ver
                # ``aguardar_capa_antes_audio``); letra segue em
                # paralelo. Guarda os links do Apple Music achados
                # junto com a capa.
                async def _buscar_capa_album() -> Any:
                    _apple_cap = apple_links.iniciar_captura()
                    try:
                        return await _get_cover_and_embed(
                            album_meta["image"]["large"],
                            dirn,
                            save_cover=not self.settings.no_cover,
                            embed_art=self.settings.embed_art,
                            saved_name="cover.jpg",
                            embed_name=EMB_COVER_NAME,
                            saved_art_size=self.settings.saved_art_size,
                            embedded_art_size=self.settings.embedded_art_size,
                            session=self.http_session,
                            is_parallel=is_parallel,
                            position_pool=position_pool,
                            artist=_artist_label(
                                album_meta,
                                fallback=album_meta.get("artist", {}).get("name", ""),
                            ),
                            # Título + versão: "Rare" + "Deluxe" -> "Rare (Deluxe)".
                            # Só o título buscava a capa da edição padrão.
                            album=album_titulo_completo(album_meta),
                            upc=album_meta.get("upc", ""),
                            release_kind=_apple_release_kind(album_meta),
                            # Lista de faixas: é o que separa Deluxe de padrão.
                            album_tracks=[
                                qobuz_track_title(t)
                                for t in (album_meta.get("tracks") or {}).get("items")
                                or []
                            ]
                            or None,
                            identidade=qobuz_provas_de_identidade(album_meta),
                            og_cover=self.cover_og_quality,
                            cache=getattr(self, "cover_cache", None),
                            chave_cache=str(
                                album_meta.get("id") or album_meta.get("upc") or ""
                            ),
                        )
                    finally:
                        apple_links.finalizar_captura(_apple_cap, album_meta.get("id"))

                cover_task = asyncio.create_task(_buscar_capa_album())

            # Aguarda a capa (prazo nomeado) ANTES do booklet: a linha
            # da capa (`Capa salva`/fallback/sem-capa/aviso de demora)
            # sai acima de `Gerando Digital Booklet...`, sempre. Vencido
            # o prazo, o aviso já saiu primeiro e a busca segue; a
            # espera não se repete antes das faixas.
            _origem_capa_prep = await aguardar_capa_antes_audio(cover_task)
            _capa_aguardada = cover_task is not None
            if _origem_capa_prep is not None:
                cover_source = _origem_capa_prep

            self._generate_tracklist(
                album_meta,
                dirn,
                album_title,
                file_format,
                bit_depth,
                sampling_rate,
                qualidade_rotulo=(
                    _agregado_catalogo.texto_resumo()
                    if _agregado_catalogo.distintas
                    else quality_request_label(self.quality)
                ),
            )

            if "goodies" in album_meta:
                await _download_goodies(
                    album_meta,
                    dirn,
                    session=self.http_session,
                    is_parallel=is_parallel,
                    position_pool=position_pool,
                )

            if getattr(self, "booklet_only", False):
                if cover_task is not None:
                    with contextlib.suppress(Exception):
                        cover_source = await cover_task
                ui.skip("Flag --booklet-only ativa. Pulando faixas de audio.")
                if getattr(self.settings, "write_sentinel", True):
                    # Pasta sem áudio precisa de identidade persistente,
                    # senão um homônimo posterior pode reaproveitá-la.
                    await rodar(
                        "escrita",
                        _registrar_identidade_pasta,
                        working_dirn,
                        album_meta.get("id") or self.item_id,
                        album_title,
                        artist_name,
                        track_count,
                    )
                if is_standard_album and working_dirn == inprogress_dirn:
                    try:
                        await rodar("escrita", os.rename, working_dirn, incomplete_dirn)
                    except OSError as e:
                        logger.warning(
                            f"    {YELLOW}[!] Não foi possível renomear a pasta para [INCOMPLETE]. ({e}){OFF}"
                        )
                return True

            # Respiro do renderer #137: um branco entre a seção da
            # preparação (Concluído do Digital Booklet) e o primeiro
            # Baixando; nenhum branco entre blocos de faixa e painel
            # com um branco antes/depois.

            semaphore, pipeline_ctx = build_slots(
                active_workers, self.settings, parallel=is_parallel
            )
            pipeline_kw = {"pipeline": pipeline_ctx} if pipeline_ctx is not None else {}

            async def _report_track(
                i: Any, t_num: Any, status: Any, motivo: str = "", letras: Any = None
            ) -> None:
                """Report track download result to JSON progress stream."""
                await postprocess.update_track_status(
                    dirn,
                    numero=t_num,
                    item_id=i.get("id"),
                    titulo=i.get("title", "Faixa Desconhecida"),
                    status=status,
                    artista=_artist_label(
                        i,
                        fallback=_safe_get(
                            i, "performer", "name", default=report_artist_name
                        ),
                    ),
                    artista_album=report_artist_name,
                    tipo_lancamento=report_tipo_lancamento,
                    motivo=motivo,
                    isrc=i.get("isrc", ""),
                    compositor=_safe_get(i, "composer", "name", default=""),
                    letras=letras,
                )

            async def process_track(idx: Any, i: Any) -> Any:
                """Repassa pra `self._process_track` (ver docstring dela --
                extraída daqui pra ser testável isoladamente). Só existe
                como função aninhada ainda porque fecha sobre variáveis
                locais deste método (`dirn`, `album_meta`, etc.) e sobre
                `_report_track`, que continua aninhada logo acima."""
                return await self._process_track(
                    idx,
                    i,
                    dirn=dirn,
                    album_meta=album_meta,
                    is_multiple=is_multiple,
                    is_parallel=is_parallel,
                    position_pool=position_pool,
                    semaphore=semaphore,
                    report_track=_report_track,
                    cover_source=cover_source,
                    cover_task=cover_task,
                    sentinel_tracks=sentinel_tracks,
                    **pipeline_kw,
                )

            faixas_previstas = []
            for idx, i in enumerate(album_meta["tracks"]["items"]):
                faixas_previstas.append(
                    {
                        "numero": str(i.get("track_number", idx + 1)).zfill(2),
                        "id": i.get("id"),
                        "titulo": i.get("title", "Faixa"),
                        "artista": _artist_label(
                            i,
                            fallback=_safe_get(
                                i, "performer", "name", default=report_artist_name
                            ),
                        ),
                        "artista_album": report_artist_name,
                        "tipo_lancamento": report_tipo_lancamento,
                        "isrc": i.get("isrc", ""),
                        "compositor": _safe_get(i, "composer", "name", default=""),
                    }
                )
            await postprocess.init_report(
                dirn,
                tipo="album",
                titulo=album_title,
                artista=report_artist_name,
                tipo_lancamento=report_tipo_lancamento,
                item_id=self.item_id,
                extra={
                    "rotulo": _safe_get(album_meta, "label", "name", default=""),
                    "genero": _safe_get(album_meta, "genre", "name", default=""),
                    "upc": album_meta.get("upc", ""),
                    "url": url,
                    # Pedida rotulada como tal; a qualidade entregue
                    # (agregado real) entra no fim, em
                    # `qualidade`/`extra.qualidade_real`.
                    "qualidade_pedida": quality_request_label(self.quality),
                },
                # Antes de baixar não há qualidade entregue: bits/
                # taxa só quando o catálogo limitado ao tier é
                # uniforme (estimativa), nunca a maior faixa como
                # se fosse o álbum misto inteiro.
                qualidade={
                    "formato": valores_template_agregado(_agregado_catalogo)["format"]
                    or file_format,
                    "bit_depth": _agregado_catalogo.bit_depth,
                    "sampling_rate": _agregado_catalogo.sampling_rate_khz,
                },
                faixas_previstas=faixas_previstas,
            )

            album_tracks = album_meta["tracks"]["items"]
            _bytes_antes = await rodar("scan", audio_bytes, dirn)
            # Sem atalho por relatório: "concluída" gravada não prova
            # tags/capa/letra/COMMENT. Toda existente passa pela
            # auditoria local (sem stream/rede se completa).
            self.__dict__.pop("_scan_local_cache", None)
            self.__dict__.pop("_scan_local_travas", None)
            results = [None] * len(album_tracks)
            album_track_items = list(enumerate(album_tracks))

            async def _bounded_process_track(_worker_index: Any, entry: Any) -> Any:
                idx, track = entry
                # `retry`: só as faixas pedidas baixam; na retomada
                # incompleta as demais também passam pelo completar
                # (tags/capa/letra, sem áudio novo), nunca duplicam.
                _so_estas = getattr(self, "only_track_ids", None)
                if (
                    _so_estas is not None
                    and str(track.get("id", "")) not in _so_estas
                    and not getattr(self, "retomada_incompleta", False)
                ):
                    return "existing"
                return await process_track(idx, track)

            try:
                # A capa já foi aguardada na preparação (antes do
                # booklet); aqui só espera de novo quem não aguardou.
                # Dentro do try: Ctrl+C na espera marca o álbum
                # abortado, nunca completo (devin PR #142).
                _so_estas_album = getattr(self, "only_track_ids", None)
                if not _capa_aguardada and any(
                    _so_estas_album is None
                    or str(t.get("id", "")) in _so_estas_album
                    or getattr(self, "retomada_incompleta", False)
                    for t in album_tracks
                ):
                    _origem_capa = await aguardar_capa_antes_audio(cover_task)
                    if _origem_capa is not None:
                        cover_source = _origem_capa
                # Paralelo SEM ordenação/fila de exibição (renderer
                # #137): Baixando/Concluído de cada faixa saem com
                # flush à medida que acontecem, na ordem em que
                # acontecerem entre faixas -- faixa travada não
                # segura o terminal. Só a coerência da MESMA faixa
                # é garantida (Baixando antes do Concluído). A
                # ordenação por álbum continua só no `tags`.
                pending_results = await run_bounded(
                    album_track_items,
                    _bounded_process_track,
                    limit=max(1, active_workers),
                )
                # Faixas que ainda estão no pós-processamento (pipeline).
                pending_results = await resolve_pending(pending_results)
                for (idx, _track), result in zip(album_track_items, pending_results):
                    results[idx] = result
            except (KeyboardInterrupt, asyncio.CancelledError) as exc:
                abort_event.set()
                aborted_by_user = True
                cancelled_by_task = isinstance(exc, asyncio.CancelledError)
                if pipeline_ctx is not None:
                    await pipeline_ctx.cancel_all()
                try:
                    # Devolve a referência do cliente compartilhado (fecha
                    # só se for a última): cancelar ESTE álbum não pode
                    # derrubar os downloads vizinhos do lote.
                    await self.close_session()
                except Exception as e:
                    # Encerrando por CTRL+C/cancelamento -- fechar a sessao
                    # e' limpeza best-effort, nao pode impedir o `raise`
                    # abaixo de propagar a interrupcao.
                    logger.debug(
                        f"Falha ao fechar http_session durante cancelamento: {e}"
                    )
                raise

            _bytes_baixados = max(
                0, await rodar("scan", audio_bytes, dirn) - _bytes_antes
            )
            for track_meta, result in zip(album_meta["tracks"]["items"], results):
                if isinstance(result, BaseException):
                    _indice_erro = ui.index_from_meta(track_meta, album_meta)
                    ui.error(
                        f"Faixa [{_indice_erro or '?'}] -- "
                        f"{track_meta.get('title', 'Faixa Desconhecida')}: "
                        f"{type(result).__name__}: {result}"
                    )
                    logger.error(
                        "Exceção na faixa %s",
                        track_meta.get("id"),
                        exc_info=(type(result), result, result.__traceback__),
                    )
            # Histórico: registrado no `finally`, depois da pasta
            # corrigida, com a qualidade real de cada faixa baixada.
            failed_tracks = sum(
                res is False or res == "partial" or isinstance(res, BaseException)
                for res in results
            )

            if cover_task is not None and not cover_task.done():
                # Todas as faixas já existiam/puladas: a capa paralela
                # ainda pode estar gravando; espera antes da limpeza.
                with contextlib.suppress(Exception):
                    cover_source = await cover_task
            if not abort_event.is_set():
                await rodar("escrita", _clean_embed_art, dirn, self.settings)
                if getattr(self, "fetch_lyrics", False) and not self.no_credits:
                    await rodar(
                        "escrita",
                        self._append_lyrics_to_booklet,
                        dirn,
                        album_title,
                        bool(album_meta.get("parental_warning")),
                    )

        except (KeyboardInterrupt, SystemExit) as _interrupcao:
            abort_event.set()
            aborted_by_user = True
            if isinstance(_interrupcao, SystemExit) and _interrupcao.code == 143:
                # SIGTERM: preserva o código 143 até a saída (não vira
                # o 130 do Ctrl+C na finalização do álbum).
                self._codigo_interrupcao = 143
                ui.error("SIGTERM: Protegendo arquivos e pastas...")
            else:
                ui.error("CTRL+C Interceptado: Protegendo arquivos e pastas...")
        finally:
            try:
                # `is not None`, nunca verdade: SIG_DFL é 0 e o teste
                # antigo não restaurava, vazando o handler do download
                # para o resto do processo. Só restaura se o atual
                # ainda é o daqui (outro handler não é atropelado).
                if (
                    sigint_instalado
                    and original_sigint is not None
                    and signal.getsignal(signal.SIGINT) is custom_sigint_handler
                ):
                    signal.signal(signal.SIGINT, original_sigint)
            except Exception as e:
                logger.debug(
                    f"Não foi possível restaurar handler de SIGINT original: {e}"
                )

            if aborted_by_user:
                # dá tempo das threads de download terminarem sem congelar o loop
                await asyncio.sleep(1.5)

            # ---- Qualidade real do álbum (agregado das faixas) ----
            # Cada faixa baixada/existente contribui com a qualidade
            # REAL dela (probe/stream entregue, fallback incluído).
            # Faixa que não passou pelo _process_track (retomada/
            # retry/existente) é sondada no disco pela tag. Falha/
            # pulada não entra: não está na pasta. Desconhecida entra
            # como desconhecida -- a tag da pasta descreve as
            # conhecidas e o resumo/sentinela mostram o grupo dela.
            _items_album = (album_meta.get("tracks") or {}).get("items") or []
            _qualidades_presentes: list[Any] = []
            _qualidade_por_id: dict[str, QualidadeReal] = {}
            _precisa_scan = any(
                _res is True or _res in ("existing", "partial")
                for _t, _res in zip(_items_album, results)
                if not isinstance(
                    sentinel_tracks.get(str(_t.get("id")), {}).get("qualidade_real"),
                    QualidadeReal,
                )
                or not sentinel_tracks.get(str(_t.get("id")), {}).get("path")
            )
            _no_disco: dict[str, Any] = {}
            _scan_ok = False
            if _precisa_scan and os.path.isdir(working_dirn):
                try:
                    _no_disco = await rodar("scan", scan_dest_folder, working_dirn)
                    _scan_ok = True
                except Exception:
                    _no_disco = {}
            for _t, _res in zip(_items_album, results):
                if not (_res is True or _res in ("existing", "partial")):
                    continue
                _entrada = sentinel_tracks.get(str(_t.get("id")), {})
                _q = _entrada.get("qualidade_real")
                if not isinstance(_q, QualidadeReal) or not _q.conhecida:
                    _caminho_q = None
                    if _entrada.get("path"):
                        _caminho_q = os.path.join(working_dirn, _entrada["path"])
                    elif _no_disco.get(str(_t.get("id"))):
                        _caminho_q = _no_disco[str(_t.get("id"))]
                    _sondada = (
                        await rodar("scan", qualidade_do_arquivo, _caminho_q)
                        if _caminho_q
                        else None
                    )
                    if _sondada is not None and _sondada.conhecida:
                        _q = _sondada
                    elif not isinstance(_q, QualidadeReal):
                        _q = QualidadeReal()
                _qualidades_presentes.append(_q)
                _qualidade_por_id[str(_t.get("id"))] = _q
                if str(_t.get("id")) not in sentinel_tracks:
                    sentinel_tracks[str(_t.get("id"))] = {"success": True}
                sentinel_tracks[str(_t.get("id"))]["qualidade_real"] = _q
                if _no_disco.get(str(_t.get("id"))) and not sentinel_tracks[
                    str(_t.get("id"))
                ].get("path"):
                    sentinel_tracks[str(_t.get("id"))]["path"] = os.path.relpath(
                        _no_disco[str(_t.get("id"))], working_dirn
                    )
            _agregado_real = agregar_qualidades(_qualidades_presentes)
            # Auditoria de completude do álbum: marcador só sai com
            # letras/tags/capa/booklet provados. Parcial/falha de
            # qualquer faixa, capa salva ausente ou booklet ausente
            # mantém/restaura [INCOMPLETE] e resumo parcial honesto.
            _incompletudes_album: list[str] = []
            for _entrada_inc in sentinel_tracks.values():
                _incompletudes_album.extend(_entrada_inc.get("incompletudes") or [])
            # cover.jpg ausente só é incompletude se havia capa p/
            # salvar (origem conhecida) e ela não pousou; sem fonte
            # provada, ausência de capa não prende o marcador (a
            # capa embutida já foi auditada por faixa).
            _capa_album_ok = bool(
                self.settings.no_cover
                or os.path.isfile(os.path.join(working_dirn, "cover.jpg"))
                or not cover_source
            )
            if not _capa_album_ok:
                _incompletudes_album.append("capa")
            _booklet_ok = bool(self.no_credits) or any(
                nome.lower().endswith("tracklist.txt")
                or "digital booklet" in nome.lower()
                for nome in (
                    os.listdir(working_dirn) if os.path.isdir(working_dirn) else []
                )
            )
            if not _booklet_ok:
                _incompletudes_album.append("booklet")
            _completude = CompletudeAlbum(
                letras="letras" not in _incompletudes_album and failed_tracks == 0,
                tags=not any(
                    x in _incompletudes_album for x in ("tags", "comment", "ordenação")
                )
                and failed_tracks == 0,
                capa=_capa_album_ok and "capa" not in _incompletudes_album,
                booklet=_booklet_ok,
            )
            _completo = bool(
                results
                and failed_tracks == 0
                and not aborted_by_user
                and _completude.completo
            )
            _houve_fallback = any(
                entrada.get("fallback") for entrada in sentinel_tracks.values()
            )
            _quality_met_final = bool(quality_met) and not _houve_fallback
            _valores_agregado = valores_template_agregado(_agregado_real)
            _formato_agregado = _valores_agregado["format"] or file_format

            # ---- Pasta corrigida pelo agregado real ----
            # Completo, parcial ou retry: havendo ao menos uma faixa
            # com qualidade real conhecida, a pasta final carrega a
            # tag do agregado ([FLAC 24/96], [FLAC 24/192 · 24/96],
            # [FLAC misto]). Playlist normal não ganha qualidade na
            # pasta (folder_format é a pasta da playlist).
            final_dirn = working_dirn
            _corrigir_pasta = bool(_agregado_real.distintas) and not (
                getattr(self, "is_playlist", False)
                and not getattr(self, "playlist_as_albums", False)
            )
            if _corrigir_pasta:
                _renderizado = process_folder_format_with_subdirs(
                    self.folder_format,
                    aplicar_agregado(album_attr, _agregado_real),
                    self.path,
                    legacy_charmap=legacy_flag,
                )
                if _pasta_forcada:
                    _renderizado = os.path.join(
                        os.path.dirname(_pasta_forcada),
                        os.path.basename(_renderizado),
                    )
                if _sufixo_homonimo:
                    # O sufixo de homônimo sobrevive à correção pela
                    # qualidade real: sem ele a pasta final voltaria a
                    # colidir com a do outro álbum.
                    _base_render, _nome_render = os.path.split(_renderizado)
                    _renderizado = os.path.join(
                        _base_render,
                        _com_sufixo_homonimo(_nome_render, _sufixo_homonimo),
                    )
                if is_standard_album and not _completo:
                    _destino_final = os.path.join(
                        os.path.dirname(_renderizado),
                        f"[INCOMPLETE] {os.path.basename(_renderizado)}",
                    )
                else:
                    _destino_final = _renderizado
                final_dirn = await rodar(
                    "escrita",
                    _renomear_pasta_seguro,
                    working_dirn,
                    _destino_final,
                    raiz=str(self.path),
                )
                if final_dirn == working_dirn and is_standard_album and not _completo:
                    # Destino corrigido ocupado: mantém o marcador
                    # [INCOMPLETE] no nome provisório, sem sobrescrever.
                    final_dirn = await rodar(
                        "escrita",
                        _renomear_pasta_seguro,
                        working_dirn,
                        incomplete_dirn,
                        raiz=str(self.path),
                    )
                elif final_dirn == working_dirn and is_standard_album and _completo:
                    # Correção de qualidade bloqueada (destino ocupado):
                    # finaliza no destino calculado sem o marcador de
                    # trabalho, em vez de deixar [IN PROGRESS] p/ trás.
                    final_dirn = await rodar(
                        "escrita",
                        _renomear_pasta_seguro,
                        working_dirn,
                        target_dirn,
                        raiz=str(self.path),
                    )
            elif is_standard_album and working_dirn == inprogress_dirn:
                final_dirn = target_dirn if _completo else incomplete_dirn
                final_dirn = await rodar(
                    "escrita",
                    _renomear_pasta_seguro,
                    working_dirn,
                    final_dirn,
                    raiz=str(self.path),
                )
            dirn = final_dirn

            if aborted_by_user:
                ui.warn(
                    "Download abortado. Pasta marcada com sucesso como [INCOMPLETE]."
                )
            elif not _completo and is_standard_album and results:
                ui.warn(
                    "Álbum parcial (por completar). Pasta marcada como [INCOMPLETE]."
                )

            # Histórico: só faixa baixada DE VERDADE (`True`), com a
            # qualidade real dela e a pasta já corrigida.
            _historico_lote = []
            for faixa_meta, resultado in zip(_items_album, results):
                if resultado is True:
                    _q_hist = _qualidade_por_id.get(
                        str(faixa_meta.get("id")), QualidadeReal()
                    )
                    _historico_lote.append(
                        (
                            faixa_meta.get("id", self.item_id),
                            faixa_meta.get("isrc"),
                            _get_title(faixa_meta),
                            _artist_label(
                                faixa_meta,
                                fallback=_safe_get(
                                    faixa_meta,
                                    "performer",
                                    "name",
                                    default=report_artist_name,
                                ),
                            ),
                            _q_hist.formato or file_format,
                            _q_hist.bits,
                            _q_hist.taxa_hz / 1000 if _q_hist.taxa_hz else None,
                            final_dirn,
                        )
                    )
            if _historico_lote and self.download_db:
                try:
                    await rodar(
                        "scan",
                        historico.registrar_lote,
                        self.download_db,
                        _historico_lote,
                    )
                except Exception as e:
                    logger.debug(f"Falha ao gravar o histórico do álbum: {e}")

            if aborted_by_user and not cancelled_by_task:
                # Ctrl+C deve continuar sendo uma interrupção de usuário. Já um
                # cancelamento programático (Task.cancel) deve propagar
                # CancelledError, sem ser convertido em KeyboardInterrupt.
                # SIGTERM preserva o 143.
                if getattr(self, "_codigo_interrupcao", None) == 143:
                    raise SystemExit(143)
                raise KeyboardInterrupt

            db_artist = album_attr.get("album_artist", "Unknown")
            db_album = album_attr.get("album_title", "Unknown")
            if _completo:
                # Banco: bits/taxa só quando o agregado é uniforme;
                # misto grava formato comum + quality_met real e o
                # agregado explícito fica na sentinela (a coluna
                # única não representa misto sem mentir).
                await handle_download_id(
                    db_path=self.download_db,
                    item_id=self.item_id,
                    add_id=True,
                    media_type="album",
                    quality=self.quality,
                    file_format=_formato_agregado,
                    quality_met=_quality_met_final,
                    bit_depth=_agregado_real.bit_depth,
                    sampling_rate=_agregado_real.sampling_rate_khz,
                    saved_path=final_dirn,
                    url=url,
                    release_date=release_date,
                    artist=db_artist,
                    album=db_album,
                )

                # Reaproveita a varredura já feita (caminhos remapeados da
                # pasta provisória para a final): sem varrer o álbum de novo.
                _dest_files_scan = None
                if _scan_ok and _no_disco:
                    _dest_files_scan = {
                        tid: os.path.join(
                            final_dirn, os.path.relpath(caminho, working_dirn)
                        )
                        for tid, caminho in _no_disco.items()
                    }
                await self._absorb_playlist_copies(
                    dest_files=_dest_files_scan,
                    dest_dir=final_dirn,
                    file_format=_formato_agregado,
                    quality_met=_quality_met_final,
                    bit_depth=_agregado_real.bit_depth,
                    sampling_rate=_agregado_real.sampling_rate_khz,
                    release_date=release_date,
                    artist=db_artist,
                    album=db_album,
                    qualidades_por_id={
                        tid: {
                            **qualidade_para_dict(q),
                            "quality": tier_da_qualidade(q) or self.quality,
                        }
                        for tid, q in _qualidade_por_id.items()
                    },
                )

                # Registrar/Atualizar também no library.db para que qualquer download seja mantido no catálogo local
                try:
                    from qobuz_dl.library_cmd import library_db_path
                    from qobuz_dl.library_db import LibraryDB
                    from qobuz_dl.library_scan import mark_album_downloaded

                    lib_db = LibraryDB(library_db_path())
                    lib_id = await rodar(
                        "escrita",
                        lib_db.upsert_album,
                        "qobuz",
                        self.item_id,
                        db_album,
                        db_artist,
                        track_count=track_count,
                        bit_depth=_agregado_real.bit_depth,
                        sample_rate=_agregado_real.sampling_rate_khz,
                        release_date=release_date,
                    )
                    await rodar(
                        "escrita",
                        mark_album_downloaded,
                        lib_db,
                        lib_id,
                        folder=final_dirn,
                        # A sentinela rica é gravada uma única vez abaixo.
                        sentinel_enabled=False,
                    )
                except Exception as _lib_exc:
                    logger.debug(f"Falha ao registrar no library.db: {_lib_exc}")

            # Sentinela .streamrip.json (dedup pelo disco), também no
            # parcial: success/caminho/qualidade REAIS por faixa +
            # agregado explícito. Best-effort: nunca derruba o download.
            if (
                results
                and not aborted_by_user
                and _qualidades_presentes
                and getattr(self.settings, "write_sentinel", True)
            ):
                try:
                    from qobuz_dl import sentinel as _sentinel

                    _faixas_sentinela = []
                    for _t, _res in zip(_items_album, results):
                        _entrada = sentinel_tracks.get(str(_t.get("id")), {})
                        _faixa: dict[str, Any] = {
                            "id": str(_t.get("id")),
                            "title": _t.get("title", ""),
                            "success": _res is True or _res == "existing",
                        }
                        if _entrada.get("path"):
                            _faixa["path"] = _entrada["path"]
                        if _entrada.get("incompletudes"):
                            _faixa["incompletudes"] = list(_entrada["incompletudes"])
                            _faixa["parcial"] = True
                        if _entrada.get("motivo"):
                            _faixa["motivo"] = _entrada["motivo"]
                        _q_faixa = _qualidade_por_id.get(str(_t.get("id")))
                        if _q_faixa is not None and _q_faixa.conhecida:
                            _faixa["qualidade"] = qualidade_para_dict(_q_faixa)
                        _faixas_sentinela.append(_faixa)
                    _payload_sentinela = _sentinel.build_payload(
                        "qobuz",
                        self.item_id,
                        db_album,
                        db_artist,
                        album_meta.get("tracks_count") or len(_items_album),
                        _faixas_sentinela,
                        release_date=release_date,
                        quality=_sentinel.montar_qualidade(
                            format=_formato_agregado,
                            bit_depth=_agregado_real.bit_depth,
                            sampling_rate=_agregado_real.sampling_rate_khz,
                            tier=(
                                tier_da_qualidade(_agregado_real.distintas[0])
                                if _agregado_real.uniforme
                                else None
                            ),
                            quality_tag=_agregado_real.quality_tag or None,
                            misto=_agregado_real.misto or None,
                            agregado=agregado_para_dict(_agregado_real),
                        ),
                    )
                    if _incompletudes_album:
                        _payload_sentinela["incompletudes"] = sorted(
                            set(_incompletudes_album)
                        )
                        _payload_sentinela["parcial"] = True
                    await rodar(
                        "escrita",
                        _sentinel.write_sentinel,
                        final_dirn,
                        _payload_sentinela,
                    )
                except Exception as _exc:
                    logger.debug(f"Sentinela nao gravada: {_exc}")

            if results and not aborted_by_user:
                # Agregado real no report (bits/taxa só uniforme) na mesma
                # gravação do finalize: uma leitura/gravação só, HTML incluído.
                # Parcial também finaliza (completo=False): HTML/evento
                # de encerramento honestos, sem índice de completo.
                await postprocess.finalize_report(
                    final_dirn,
                    completo=_completo,
                    qualidade_atingida=_quality_met_final,
                    qualidade_real={
                        "formato": _formato_agregado,
                        "bit_depth": _agregado_real.bit_depth,
                        "sampling_rate": _agregado_real.sampling_rate_khz,
                        "agregado": agregado_para_dict(_agregado_real),
                    },
                )
                if _completo and self.download_db:
                    postprocess.generate_index_entry(
                        self.download_db,
                        self.item_id,
                        album_title,
                        artist_name,
                        final_dirn,
                        _formato_agregado,
                        _agregado_real.bit_depth,
                        _agregado_real.sampling_rate_khz,
                        release_date,
                        url,
                    )

            skipped_count = sum(1 for r in results if r == "skipped")
            partial_count = sum(1 for r in results if r == "partial")
            existing_count = sum(1 for r in results if r == "existing")
            real_failed = sum(
                1 for r in results if r is False or isinstance(r, BaseException)
            )
            downloaded_count = sum(1 for r in results if r is True)

            if not getattr(self, "suppress_album_summary", False):
                _alvo = (
                    ALVO_QUALIDADE.get(int(self.quality))
                    if str(self.quality).isdigit()
                    else None
                )
                _itens = []
                for _meta, _res in zip(_items_album, results):
                    if _res is True:
                        _status = "ok"
                    elif _res == "existing":
                        _status = "existing"
                    elif _res == "partial":
                        _status = "partial"
                    elif _res == "skipped":
                        _status = "skipped"
                    else:
                        _status = "failed"
                    _entrada_item = sentinel_tracks.get(str(_meta.get("id")), {})
                    _itens.append(
                        {
                            "titulo": _get_title(_meta),
                            "status": _status,
                            # Índice pronto, o mesmo da árvore/barra
                            # ([01/03] / [01.01]); o resumo não
                            # recalcula posição/total do lote.
                            "indice": ui.index_from_meta(_meta, album_meta),
                            "qualidade_real": _qualidade_por_id.get(
                                str(_meta.get("id"))
                            )
                            if _status in ("ok", "existing", "partial")
                            else None,
                            # Alvo só quando houve tentativa em outro
                            # nível; máximo do catálogo abaixo do
                            # pedido não é alvo não atingido.
                            "alvo": _alvo if _entrada_item.get("fallback") else None,
                            "erro": (
                                f"{type(_res).__name__}: {_res}"
                                if isinstance(_res, BaseException)
                                else _entrada_item.get("motivo")
                                if _status == "partial"
                                else None
                            ),
                            "motivo": _entrada_item.get("motivo") or "",
                        }
                    )
                # Diagnóstico só com divergência REAL: fallback de
                # tier ou restrição do Qobuz. Álbum misto do catálogo
                # ou máximo abaixo do pedido, sem fallback, não é
                # diagnóstico -- é o conteúdo que existe.
                _diagnostico = []
                _baixadas_q = [
                    _qualidade_por_id[str(_meta.get("id"))]
                    for _meta, _res in zip(_items_album, results)
                    if _res is True and str(_meta.get("id")) in _qualidade_por_id
                ]
                _baixadas_fallback_q = _qualidades_fallback_baixadas(
                    _items_album, results, sentinel_tracks, _qualidade_por_id
                )
                if _houve_fallback and _baixadas_fallback_q:
                    _n_fallback = len(_baixadas_fallback_q)
                    _qualidade_fallback = agregar_qualidades(
                        _baixadas_fallback_q
                    ).texto_resumo()
                    _diagnostico.append(
                        diagnostico_qualidade(
                            _n_fallback,
                            houve_outra_qualidade=True,
                            quality_met=quality_met,
                            pedido=self.quality,
                            entregue=_qualidade_fallback,
                        )
                    )
                elif not _houve_fallback and not quality_met and downloaded_count:
                    _diagnostico.append(
                        diagnostico_qualidade(
                            downloaded_count,
                            houve_outra_qualidade=False,
                            quality_met=quality_met,
                            pedido=self.quality,
                            entregue=agregar_qualidades(_baixadas_q).texto_resumo(),
                        )
                    )
                _motivos_parciais = [
                    str(sentinel_tracks.get(str(_m.get("id")), {}).get("motivo") or "")
                    for _m, _r in zip(_items_album, results)
                    if _r == "partial"
                ]
                _diagnostico.extend(agregar_motivos(_motivos_parciais))
                _pares_resumo = (
                    [("Lista das puladas", ".missing.txt", "warn")]
                    if skipped_count > 0
                    else []
                )
                if partial_count:
                    _pares_resumo.append(
                        ("Parciais (por completar)", str(partial_count), "warn")
                    )
                # Destino FINAL (qualidade real/[INCOMPLETE] já no
                # nome), não o provisório do cabeçalho.
                _pares_resumo.extend(_par_destino(final_dirn, self.path))
                ui.summary_downloads(
                    "DO ÁLBUM",
                    subtitulo_resumo(
                        album_attr.get("album_artist") or artist_name, album_title
                    ),
                    downloaded_count,
                    track_count,
                    skipped=skipped_count,
                    failed=real_failed,
                    existing=existing_count,
                    partial=partial_count,
                    pares=_pares_resumo,
                    elapsed=time.monotonic() - _album_started,
                    total_bytes=_bytes_baixados,
                    **dados_resumo(_itens, _diagnostico),
                )
                emit_progress_json(
                    self.settings,
                    "resumo",
                    tipo="álbum",
                    titulo=album_title,
                    baixadas=downloaded_count,
                    total=track_count,
                    ja_existentes=existing_count,
                    falhas=real_failed,
                    parciais=partial_count,
                    incompleto=not _completo,
                    parcial=bool(partial_count) or not _completo,
                    faltaram=sorted(set(_incompletudes_album)) or None,
                    qualidade=_agregado_real.texto_resumo() or None,
                    pasta=final_dirn,
                    bytes=_bytes_baixados or None,
                    tempo_s=round(time.monotonic() - _album_started, 3),
                )

        return bool(results) and _completo

    async def _avisar_isrc_repetido(self, track_meta: Any) -> None:
        """Avisa se a MESMA gravação (ISRC) já foi baixada com outro ID.

        Só informa; o download segue. Qualquer erro aqui é ignorado.
        """
        if not self.download_db:
            return
        try:
            anterior = await rodar(
                "scan",
                historico.ultima_com_isrc,
                self.download_db,
                track_meta.get("isrc"),
                self.item_id,
            )
            if anterior is not None:
                historico.mostrar_aviso(anterior, self.item_id)
        except Exception as e:
            logger.debug(f"Falha ao checar o ISRC no histórico: {e}")

    async def _registrar_historico(
        self,
        track_meta: Any,
        artista: Any,
        file_format: Any,
        bit_depth: Any,
        sampling_rate: Any,
        pasta: Any,
    ) -> None:
        """Anota no histórico uma faixa recém-baixada (melhor esforço)."""
        if not self.download_db:
            return
        try:
            await rodar(
                "scan",
                historico.registrar,
                self.download_db,
                track_meta.get("id", self.item_id),
                track_meta.get("isrc"),
                _get_title(track_meta),
                artista,
                file_format,
                bit_depth,
                sampling_rate,
                pasta,
            )
        except Exception as e:
            logger.debug(f"Falha ao gravar o histórico: {e}")

    async def download_track(
        self,
        is_parallel: bool = False,
        position_pool: Any = None,
        suppress_header: bool = False,
        suppress_track_summary: bool = False,
    ) -> Any:
        """Download a single track file from Qobuz."""
        _track_started = time.monotonic()  # "Tempo total" do resumo da faixa
        track_meta = await self.client.get_track_meta(self.item_id)
        track_title = _get_title(track_meta)

        # --since/--before: confere antes de pedir a URL do stream.
        _since = getattr(self.settings, "since_date", None)
        _before = getattr(self.settings, "before_date", None)
        _data = (track_meta.get("album", {}) or {}).get(
            "release_date_original"
        ) or track_meta.get("release_date_original")
        if (_since or _before) and not data_no_intervalo(_data, _since, _before):
            ui.skip(
                f"Fora do intervalo de datas: {track_title} "
                f"({_data or 'sem data'}; {_since or '...'} a {_before or '...'})"
            )
            if hasattr(self, "settings") and self.settings is not None:
                self.settings.pl_skipped = getattr(self.settings, "pl_skipped", 0) + 1
            return True

        parse = await self.client.get_track_url(self.item_id, self.quality)

        success = False
        track_attr: dict[str, object] | None = None
        file_format = "Unknown"
        quality_met = False
        bit_depth: object | None = None
        sampling_rate: str | int | float | None = None
        dirn: str | None = None
        _sufixo_homonimo_faixa = ""
        url = ""
        release_date = ""
        # Qualidade real da faixa: stream entregue (cabeçalho/pasta
        # provisória) e, no fim, probe do arquivo (fallback incluído).
        _qualidade_stream = qualidade_de_stream(parse, self.quality)
        _resultado_faixa: dict[str, Any] = {}
        _qualidade_real_final: QualidadeReal = _qualidade_stream
        _tier_entregue: Any = None
        _fallback_faixa = False
        _parcial_faixa = False
        _motivo_parcial = ""

        is_sample_only = resposta_e_amostra(parse)

        if is_sample_only:
            ui.skip(f"{track_title} (Apenas amostra/demo (30s))")
            success = False
            track_attr = None
            if hasattr(self, "settings") and self.settings is not None:
                self.settings.pl_skipped = getattr(self.settings, "pl_skipped", 0) + 1
        else:
            # Posição da faixa NA PLAYLIST. Serve só para exibição (barra de
            # progresso, logs). NÃO sobrescreve track_meta["track_number"]:
            # essa chave é o número da faixa no ÁLBUM e é o que vai para a
            # tag TRACKNUMBER/TRCK. O QOBUZTRACKID (id da faixa) também
            # continua vindo de track_meta["id"], intocado.
            playlist_index = None
            playlist_total = None
            if (
                getattr(self, "is_playlist", False)
                and not getattr(self, "playlist_as_albums", False)
                and self.playlist_track_number
            ):
                playlist_index = self.playlist_track_number
                playlist_total = getattr(self, "playlist_total", None)

            track_album = track_meta.get("album", {})
            artist = _artist_label(
                track_meta, fallback=_safe_get(track_meta, "performer", "name") or ""
            )
            album_name = track_album.get("title", "--")
            # Artista "oficial" do release desta faixa (nao o performer da
            # faixa isolada) -- usado so pro cabecalho do report.json, pra
            # nao confundir "essa faixa tem um feat." com "esse release e
            # de mais de um artista de verdade". Ver `_artist_label`.
            report_track_artist = _artist_label(track_album, fallback=artist)
            # Classificacao Single/EP/Album do release ao qual ESTA FAIXA
            # pertence (nao de quantas faixas estao sendo baixadas nesta
            # sessao -- uma faixa avulsa de um album de 15 faixas continua
            # sendo, de fato, uma faixa de um Album, mesmo baixando so ela).
            report_track_tipo_lancamento = format_release_type(
                track_album.get("release_type"),
                track_count=track_album.get("track_count"),
                title=_get_title(track_album) if track_album.get("title") else None,
                version=track_album.get("version"),
                duration_seconds=track_album.get("duration"),
            )

            url = track_album.get("url", "")
            release_date = track_meta.get("release_date_original", "")
            format_info = await self._get_format(
                track_meta, is_track_id=True, track_url_dict=parse
            )
            file_format, quality_met, bit_depth, sampling_rate = format_info

            if not suppress_header:
                _num_faixa = track_meta.get("track_number")
                _total_faixas = track_album.get("tracks_count") or track_album.get(
                    "track_count"
                )
                if _num_faixa and _total_faixas:
                    _faixa_label = f"{_num_faixa} de {_total_faixas}"
                else:
                    _faixa_label = str(_num_faixa) if _num_faixa else ""
                print_download_header(
                    "FAIXA",
                    [
                        ("Título", track_title),
                        ("Artista", artist),
                        ("Álbum", album_name),
                        ("Faixa", _faixa_label),
                        ("Ano", str(release_date or "")[:4]),
                        ("Duração", clock_label(track_meta.get("duration"))),
                        (
                            "Gênero",
                            _safe_get(track_album, "genre", "name", default=""),
                        ),
                        (
                            "Gravadora",
                            _safe_get(track_album, "label", "name", default=""),
                        ),
                        ("ISRC", track_meta.get("isrc") or ""),
                        (
                            "Qualidade",
                            qualidade_pedido_real(
                                self.quality,
                                qualidade_texto(file_format, bit_depth, sampling_rate)
                                if bit_depth and sampling_rate is not None
                                else rotulo_resumo(_qualidade_stream),
                            ),
                        ),
                    ],
                )

            emit_progress_json(
                self.settings,
                "faixa_iniciada",
                track_id=self.item_id,
                titulo=track_title,
                artista=artist,
            )

            folder_format, track_format = _clean_format_str(
                self.folder_format, self.track_format, str(bit_depth)
            )

            if not self.downgrade_quality and not quality_met:
                ui.skip(
                    f"Pulando {track_title}: qualidade pedida não disponível "
                    "para esta faixa"
                )
                success = False
                track_attr = None
            else:
                track_attr = self._get_track_attr(
                    track_meta, track_title, bit_depth, sampling_rate, file_format
                )
                # Pasta provisória pela qualidade do stream DESTA
                # faixa ([FLAC 24/96]); corrigida no fim pelo probe
                # se houver fallback.
                track_attr.update(valores_template_faixa(_qualidade_stream))
                await self._avisar_isrc_repetido(track_meta)

                self._determine_formats(
                    album_meta=track_meta.get("album", {}),
                    album_attr=None,
                    tracks_meta=[track_meta],
                    track_attr=track_attr,
                    is_track=True,
                    file_format=file_format,
                    settings=self.settings,
                )

                legacy_flag = (
                    getattr(self.settings, "legacy_charmap", False)
                    if hasattr(self, "settings")
                    else False
                )

                dirn = process_folder_format_with_subdirs(
                    self.folder_format,
                    track_attr,
                    self.path,
                    legacy_charmap=legacy_flag,
                )
                if dirn is None:
                    raise ValueError(
                        "Não foi possivel determinar a pasta de destino da faixa."
                    )
                # Faixa avulsa/lote (não playlist normal): a pasta é a do
                # álbum dela, então álbum homônimo de outro ID não pode
                # ser adotado -- destino com sufixo de ID, como no álbum.
                if not (
                    getattr(self, "is_playlist", False)
                    and not getattr(self, "playlist_as_albums", False)
                ):
                    _base_pasta, _nome_pasta = os.path.split(dirn)
                    if _nome_pasta and os.path.normpath(dirn) != os.path.normpath(
                        str(self.path)
                    ):
                        dirn, _sufixo_homonimo_faixa = _resolver_destino_album(
                            _base_pasta,
                            _nome_pasta,
                            (track_meta.get("album") or {}).get("id"),
                        )
                        if _sufixo_homonimo_faixa:
                            ui.warn(
                                "Já existe uma pasta com esse nome de outro "
                                f"álbum; esta faixa vai para "
                                f"'{os.path.basename(dirn)}' para não misturar."
                            )
                if not await rodar("scan", os.path.exists, dirn) and not getattr(
                    self, "is_playlist", False
                ):
                    # Pasta legada [FLAC 24] é a mesma pasta: adotar
                    # em vez de criar [FLAC 24/96] e baixar de novo.
                    _base_pasta, _nome_pasta = os.path.split(dirn)
                    _existente = await rodar(
                        "scan",
                        _pasta_existente_do_album,
                        _base_pasta,
                        _nome_pasta,
                        (track_meta.get("album") or {}).get("id"),
                    )
                    if _existente:
                        if _estado_marcador_pasta(os.path.basename(_existente)) != "ok":
                            # Faixa avulsa no álbum incompleto:
                            # existente completa, não baixa de novo.
                            # A pasta fica como está, com o marcador:
                            # uma faixa só não promove o álbum inteiro
                            # a limpo -- quem remove é a finalização
                            # do álbum completo.
                            self.retomada_incompleta = True
                            dirn = _existente
                        else:
                            dirn = await rodar(
                                "escrita",
                                _renomear_pasta_seguro,
                                _existente,
                                dirn,
                                raiz=str(self.path),
                            )
                try:
                    await rodar("escrita", os.makedirs, dirn, exist_ok=True)
                except OSError as e:
                    # Idem álbum: falha desta faixa, com a causa na tela.
                    ui.error(f"Não foi possível criar a pasta da faixa '{dirn}': {e}")
                    if getattr(self, "is_playlist", False):
                        self.settings.pl_failed = (
                            getattr(self.settings, "pl_failed", 0) + 1
                        )
                    return False

                # Em playlist/lote várias faixas rodam juntas: a capa não ganha
                # linhas próprias, vira uma nota na linha "Em Progresso" da faixa
                # (o rótulo "[índice] título" é o mesmo que essa linha usa:
                # "[01/20] título" na playlist, "[03/12] título" no lote).
                notas_capa: list[str] | None = (
                    [] if getattr(self, "is_playlist", False) else None
                )
                rotulo_faixa = ""
                if notas_capa is not None:
                    _no = _indice_da_faixa(
                        track_meta, playlist_index, playlist_total
                    ) or format_track_label(
                        track_meta, track_meta.get("media_count", 1)
                    )
                    rotulo_faixa = f"[{_no}] {_get_title(track_meta)}"

                skip_saved_cover = getattr(self, "is_playlist", False) and not getattr(
                    self, "playlist_as_albums", False
                )

                if skip_saved_cover:
                    if getattr(self, "playlist_track_number", 1) == 1:
                        ui.skip(
                            "Pulando salvamento padrao de capa para manter a pasta da playlist limpa"
                        )
                elif self.settings.no_cover:
                    if notas_capa is None:
                        ui.skip("Pulando capa")

                embed_cover_path = None
                if self.settings.embed_art:
                    # Único por ocorrência: faixa repetida em
                    # playlist paralela não apaga o embed da outra
                    # ao ser descartada como duplicata (devin #142).
                    unique_embed_name = f".embed_{self.item_id}_{id(self):x}.jpg"
                    embed_cover_path = os.path.join(dirn, unique_embed_name)
                elif notas_capa is None:
                    ui.skip("Pulando arte incorporada")

                save_cover_now = not skip_saved_cover and not self.settings.no_cover
                cover_source = None
                cover_task = None
                if save_cover_now or self.settings.embed_art:

                    async def _buscar_capa_faixa() -> Any:
                        cover_source_local = None
                        # O lock da pasta só protege a gravação do cover.jpg
                        # compartilhado. Em playlist (só embed, arquivo único por
                        # faixa) ele serializava a busca de capa de TODAS as
                        # faixas — inclusive álbuns diferentes — atrás uma da
                        # outra; sem ele, o cache por álbum deduplica o mesmo
                        # álbum e álbuns distintos buscam em paralelo.
                        _trava_capa = (
                            _get_dir_lock(str(dirn))
                            if save_cover_now
                            else nullcontext()
                        )
                        # A capa deste álbum já estava no cache do lote? Então
                        # a busca Apple desta faixa não rodou (ver link abaixo).
                        _chave_capa = str(
                            (track_meta.get("album") or {}).get("id")
                            or (track_meta.get("album") or {}).get("upc")
                            or ""
                        )
                        _entrada_capa = (getattr(self, "cover_cache", None) or {}).get(
                            _chave_capa
                        ) or {}
                        _capa_veio_do_cache = "apple" in (
                            _entrada_capa.get("itens") or {}
                        )
                        async with _trava_capa:
                            # Guarda os links do Apple Music achados junto com a capa.
                            _apple_cap = apple_links.iniciar_captura()
                            cover_source_local = await _get_cover_and_embed(
                                track_meta["album"]["image"]["large"],
                                dirn,
                                save_cover=save_cover_now,
                                embed_art=self.settings.embed_art,
                                saved_name="cover.jpg",
                                embed_name=(
                                    embed_cover_path
                                    and os.path.basename(embed_cover_path)
                                )
                                or "",
                                saved_art_size=self.settings.saved_art_size,
                                embedded_art_size=self.settings.embedded_art_size,
                                session=self.http_session,
                                is_parallel=is_parallel,
                                position_pool=position_pool,
                                artist=_artist_label(
                                    track_meta,
                                    fallback=track_meta.get("album", {})
                                    .get("artist", {})
                                    .get("name", ""),
                                ),
                                album=album_titulo_completo(
                                    track_meta.get("album", {})
                                ),
                                upc=track_meta.get("album", {}).get("upc", ""),
                                isrc=track_meta.get("isrc", ""),
                                release_kind=_apple_release_kind(
                                    track_meta.get("album", {})
                                ),
                                track_title=track_meta.get("title", ""),
                                notas=notas_capa,
                                identidade=qobuz_provas_de_identidade(
                                    track_meta.get("album", {}), track_meta
                                ),
                                og_cover=self.cover_og_quality,
                                cache=getattr(self, "cover_cache", None),
                                chave_cache=str(
                                    (track_meta.get("album") or {}).get("id")
                                    or (track_meta.get("album") or {}).get("upc")
                                    or ""
                                ),
                            )
                            apple_links.finalizar_captura(
                                _apple_cap,
                                (track_meta.get("album") or {}).get("id"),
                                track_meta.get("id"),
                            )
                            if (
                                _capa_veio_do_cache
                                and cover_source_local == COVER_SOURCE_APPLE_LABEL
                            ):
                                # Cache de capa por álbum: os bytes vieram da
                                # busca de outra faixa e o link DIRETO desta
                                # pode não estar no registro (lista do álbum
                                # sem ela). Sem link resolvível, consulta só
                                # o link desta faixa — nunca reaproveita o
                                # link direto da outra.
                                _album_id_links = (track_meta.get("album") or {}).get(
                                    "id"
                                )
                                _link_faixa, _link_album = apple_links.obter(
                                    _album_id_links, track_meta
                                )
                                if not _link_faixa:
                                    _cap_link = apple_links.iniciar_captura()
                                    try:
                                        await _try_apple_cover_bytes(
                                            self.http_session,
                                            artist=_artist_label(
                                                track_meta,
                                                fallback=track_meta.get("album", {})
                                                .get("artist", {})
                                                .get("name", ""),
                                            ),
                                            album=album_titulo_completo(
                                                track_meta.get("album", {})
                                            ),
                                            upc=track_meta.get("album", {}).get(
                                                "upc", ""
                                            ),
                                            isrc=track_meta.get("isrc", ""),
                                            release_kind=_apple_release_kind(
                                                track_meta.get("album", {})
                                            ),
                                            track_title=track_meta.get("title", ""),
                                            identidade=qobuz_provas_de_identidade(
                                                track_meta.get("album", {}), track_meta
                                            ),
                                        )
                                    except Exception:
                                        logger.debug(
                                            "Busca do link Apple da faixa falhou",
                                            exc_info=True,
                                        )
                                    finally:
                                        apple_links.finalizar_captura(
                                            _cap_link,
                                            _album_id_links,
                                            track_meta.get("id"),
                                        )
                        if notas_capa:
                            _PROGRESS_NOTES[rotulo_faixa] = ui.join_meta(
                                *dict.fromkeys(notas_capa)
                            )
                        return cover_source_local

                    # Capa primeiro: aguardada logo abaixo, antes do
                    # áudio, com prazo nomeado (playlist: uma espera
                    # por álbum, cache deduplica as próximas).
                    cover_task = asyncio.create_task(_buscar_capa_faixa())
                if notas_capa:
                    _PROGRESS_NOTES[rotulo_faixa] = ui.join_meta(
                        *dict.fromkeys(notas_capa)
                    )

                is_mp3 = True if int(self.quality) == 5 else False

                letras_info: dict[str, object] = {}
                _origem_capa = await aguardar_capa_antes_audio(cover_task)
                if _origem_capa is not None:
                    cover_source = _origem_capa

                # Faixa avulsa igual ao álbum: capa primeiro e o
                # respiro de seção antes do primeiro Baixando
                # (renderer #137; painel um antes/depois).
                try:
                    success = await self._download_and_tag(
                        dirn,
                        self.item_id,
                        parse,
                        track_meta,
                        track_meta,
                        True,
                        is_mp3,
                        False,
                        is_parallel=is_parallel,
                        position_pool=position_pool,
                        embed_cover_path=embed_cover_path,
                        letras_out=letras_info,
                        cover_source=cover_source,
                        cover_task=cover_task,
                        display_index=playlist_index,
                        display_total=playlist_total,
                        suppress_track_summary=suppress_track_summary,
                        outcome_out=_resultado_faixa,
                    )
                finally:
                    _PROGRESS_NOTES.pop(rotulo_faixa, None)
                    if cover_task is not None and not cover_task.done():
                        if (
                            locals().get("success")
                            or _resultado_faixa.get("outcome")
                            in ("partial", "existing", "downloaded")
                        ) and save_cover_now:
                            # Faixa já existia: o cover.jpg externo
                            # continua sendo restaurado (como antes da
                            # capa paralela), sem baixar o áudio de novo.
                            with contextlib.suppress(Exception):
                                cover_source = await cover_task
                        else:
                            # Falha/pulo: não espera a capa, cancela p/
                            # não deixar embed órfão depois.
                            cover_task.cancel()
                            with contextlib.suppress(BaseException):
                                await cover_task

                if embed_cover_path and await rodar(
                    "scan", os.path.isfile, embed_cover_path
                ):
                    try:
                        await rodar("escrita", os.remove, embed_cover_path)
                    except OSError:
                        # Limpeza best-effort: o arquivo pode já ter sumido.
                        pass

                _parcial_faixa = _resultado_faixa.get("outcome") == "partial"
                _motivo_parcial = str(_resultado_faixa.get("motivo") or "")
                if success or _parcial_faixa:
                    _q_final = _resultado_faixa.get("qualidade_real")
                    if (
                        not isinstance(_q_final, QualidadeReal)
                        or not _q_final.conhecida
                    ):
                        _arquivo_final = _resultado_faixa.get("path") or getattr(
                            self, "last_downloaded_file", None
                        )
                        _sondada = (
                            await rodar("scan", qualidade_do_arquivo, _arquivo_final)
                            if _arquivo_final
                            else None
                        )
                        _q_final = (
                            _sondada
                            if _sondada is not None and _sondada.conhecida
                            else _qualidade_stream
                        )
                    _qualidade_real_final = _q_final
                    _tier_entregue = _resultado_faixa.get("tier_entregue")
                    _fallback_faixa = bool(_resultado_faixa.get("fallback"))
                    # Faixa avulsa: pasta corrigida pela qualidade
                    # real (fallback não fica com a tag do stream
                    # pedido). Playlist/lote não renomeia pasta
                    # compartilhada.
                    if (
                        not getattr(self, "is_playlist", False)
                        and not suppress_track_summary
                        and _qualidade_real_final.conhecida
                        and track_attr is not None
                    ):
                        _attr_real = dict(track_attr)
                        _attr_real.update(valores_template_faixa(_qualidade_real_final))
                        _dirn_real = process_folder_format_with_subdirs(
                            self.folder_format,
                            _attr_real,
                            self.path,
                            legacy_charmap=legacy_flag,
                        )
                        if _dirn_real and _sufixo_homonimo_faixa:
                            _base_real, _nome_real = os.path.split(_dirn_real)
                            _dirn_real = os.path.join(
                                _base_real,
                                _com_sufixo_homonimo(
                                    _nome_real, _sufixo_homonimo_faixa
                                ),
                            )
                        if _dirn_real and os.path.abspath(
                            _dirn_real
                        ) != os.path.abspath(dirn):
                            _novo_dirn = await rodar(
                                "escrita",
                                _renomear_pasta_seguro,
                                dirn,
                                _dirn_real,
                                raiz=str(self.path),
                            )
                            if _novo_dirn != dirn:
                                _arquivo = getattr(self, "last_downloaded_file", None)
                                if _arquivo and os.path.abspath(_arquivo).startswith(
                                    os.path.abspath(dirn) + os.sep
                                ):
                                    self.last_downloaded_file = os.path.join(
                                        _novo_dirn,
                                        os.path.relpath(_arquivo, dirn),
                                    )
                                dirn = _novo_dirn

                # Vale pra faixa avulsa, lote de faixas E faixa de playlist:
                # a pasta (`dirn`) so existe a partir daqui, entao e aqui que
                # o report.json compartilhado da pasta e atualizado. Faz
                # upsert por id e reordena por numero -- se `dirn` for a
                # pasta de uma playlist (varias chamadas de download_track,
                # uma por faixa) o arquivo vai se completando na ordem certa
                # nao importa a ordem de conclusao entre elas.
                numero_report = (
                    self.playlist_track_number
                    if getattr(self, "is_playlist", False)
                    and getattr(self, "playlist_track_number", None)
                    else track_meta.get("track_number", 1)
                )
                tipo_report = (
                    "playlist" if getattr(self, "is_playlist", False) else "faixa"
                )
                await postprocess.update_track_status(
                    dirn,
                    numero=numero_report,
                    item_id=self.item_id,
                    titulo=track_title,
                    status=(
                        "ok" if success else "parcial" if _parcial_faixa else "falha"
                    ),
                    artista=artist,
                    artista_album=report_track_artist,
                    tipo_lancamento=report_track_tipo_lancamento,
                    # Reaproveitada não é nova: mesmo motivo do fluxo de
                    # álbum p/ o evento/resumo não contar como baixada.
                    motivo=(
                        "Arquivo já existente"
                        if success and _resultado_faixa.get("outcome") == "existing"
                        else ""
                        if success
                        else str(
                            _resultado_faixa.get("motivo")
                            or (
                                "por completar" if _parcial_faixa else "Falha ou Pulada"
                            )
                        )
                    ),
                    isrc=track_meta.get("isrc", ""),
                    compositor=_safe_get(track_meta, "composer", "name", default=""),
                    letras=letras_info,
                    tipo_default=tipo_report,
                    # titulo do CABECALHO da pasta (nao da faixa em si): usa
                    # o nome do album mesmo pra faixa avulsa/lote, porque a
                    # pasta e a pasta do album (pode receber outras faixas
                    # depois, inclusive o album completo) -- ver init_report
                    # em postprocess.py pra como isso e promovido quando o
                    # album completo chega depois.
                    titulo_default=(
                        (self.playlist_title or album_name)
                        if tipo_report == "playlist"
                        else album_name
                    ),
                    id_default=(
                        (self.playlist_id or "") if tipo_report == "playlist" else ""
                    ),
                )

        if (success or _parcial_faixa) and track_attr is not None and dirn is not None:
            db_artist = track_attr.get("artist", "Unknown")
            db_album = track_attr.get("album", "Unknown")
            # Banco/histórico com a qualidade REAL entregue: tier do
            # conteúdo (fallback não fica registrado como o pedido),
            # bits/taxa do probe/stream.
            _tier_real = (
                _tier_entregue
                or tier_da_qualidade(_qualidade_real_final)
                or self.quality
            )
            _formato_real = _qualidade_real_final.formato or file_format
            _bits_real = _qualidade_real_final.bits
            _taxa_real = (
                _qualidade_real_final.taxa_hz / 1000
                if _qualidade_real_final.taxa_hz
                else None
            )
            _quality_met_real = bool(quality_met) and not _fallback_faixa

            await handle_download_id(
                db_path=self.download_db,
                item_id=self.item_id,
                add_id=True,
                media_type="track",
                quality=_tier_real,
                file_format=_formato_real,
                quality_met=_quality_met_real,
                bit_depth=_bits_real,
                sampling_rate=_taxa_real,
                saved_path=getattr(self, "last_downloaded_file", dirn),
                url=url,
                release_date=release_date,
                artist=db_artist,
                album=db_album,
            )
            await self._registrar_historico(
                track_meta,
                db_artist,
                _formato_real,
                _bits_real,
                _taxa_real,
                getattr(self, "last_downloaded_file", dirn),
            )

            # Faixa avulsa (não playlist): se ela também está numa playlist,
            # fica só esta cópia (ver playlist_links.py).
            _file = getattr(self, "last_downloaded_file", None)
            if _file and os.path.isfile(_file):
                await self._absorb_playlist_copies(
                    dest_files={str(self.item_id): _file},
                    file_format=_formato_real,
                    quality_met=_quality_met_real,
                    bit_depth=_bits_real,
                    sampling_rate=_taxa_real,
                    qualidades_por_id={
                        str(self.item_id): {
                            **qualidade_para_dict(_qualidade_real_final),
                            "quality": _tier_real,
                        }
                    },
                    release_date=release_date,
                    artist=db_artist,
                    album=db_album,
                )

        is_batch_or_playlist = (
            getattr(self, "is_playlist", False) or suppress_track_summary
        )

        if not is_batch_or_playlist:
            # Faixa avulsa de verdade (nao playlist, nao lote): esta e a
            # unica faixa daquela pasta, entao ja da pra fechar o report.
            if dirn is not None:
                await postprocess.finalize_report(
                    dirn,
                    completo=bool(success) and not _parcial_faixa,
                    qualidade_atingida=bool(quality_met) and not _fallback_faixa
                    if success or _parcial_faixa
                    else None,
                    qualidade_real={
                        "formato": _qualidade_real_final.formato or file_format,
                        "bit_depth": _qualidade_real_final.bits,
                        "sampling_rate": (
                            _qualidade_real_final.taxa_hz / 1000
                            if _qualidade_real_final.taxa_hz
                            else None
                        ),
                        "agregado": agregado_para_dict(
                            agregar_qualidades([_qualidade_real_final])
                        ),
                    }
                    if success or _parcial_faixa
                    else None,
                )
            try:
                _qualidade = rotulo_resumo(_qualidade_real_final)
                _alvo = (
                    ALVO_QUALIDADE.get(int(self.quality))
                    if str(self.quality).isdigit()
                    else None
                )
                _diagnostico = []
                if (success or _parcial_faixa) and (_fallback_faixa or not quality_met):
                    _diagnostico.append(
                        diagnostico_qualidade(
                            1,
                            houve_outra_qualidade=_fallback_faixa,
                            quality_met=quality_met,
                            pedido=self.quality,
                            entregue=_qualidade,
                        )
                    )
                if _parcial_faixa and _motivo_parcial:
                    _diagnostico.append(_motivo_parcial)
                ui.summary_downloads(
                    "DA FAIXA",
                    subtitulo_resumo(
                        _safe_get(track_meta, "performer", "name")
                        or locals().get("artist", ""),
                        track_title,
                    ),
                    1 if success or _parcial_faixa else 0,
                    1,
                    failed=0 if success or _parcial_faixa else 1,
                    partial=1 if _parcial_faixa else 0,
                    pares=(
                        (
                            [("Parciais (por completar)", "1", "warn")]
                            if _parcial_faixa
                            else []
                        )
                        + _par_destino(dirn, self.path)
                    ),
                    elapsed=time.monotonic() - _track_started,
                    **dados_resumo(
                        [
                            {
                                "titulo": track_title,
                                "status": (
                                    "ok"
                                    if success
                                    else "partial"
                                    if _parcial_faixa
                                    else "failed"
                                ),
                                "qualidade_real": _qualidade_real_final
                                if success or _parcial_faixa
                                else None,
                                "alvo": _alvo if _fallback_faixa else None,
                                "indice": _indice_da_faixa(track_meta),
                                "motivo": _motivo_parcial,
                                "erro": _motivo_parcial if _parcial_faixa else None,
                            }
                        ],
                        _diagnostico,
                    ),
                )
                emit_progress_json(
                    self.settings,
                    "resumo",
                    tipo="faixa",
                    titulo=track_title,
                    baixadas=1 if success or _parcial_faixa else 0,
                    total=1,
                    ja_existentes=0,
                    falhas=0 if success or _parcial_faixa else 1,
                    parciais=1 if _parcial_faixa else 0,
                    incompleto=_parcial_faixa,
                    parcial=_parcial_faixa,
                    faltaram=list(_resultado_faixa.get("incompletudes") or []) or None,
                    tempo_s=round(time.monotonic() - _track_started, 3),
                )
            except Exception as e:
                ui.error(f"Erro ao gerar painel de resumo da Faixa: {e}")
        else:
            # Lote/playlist: quem sabe quando a ULTIMA faixa terminou e o
            # orquestrador externo que chama download_track() em loop (fora
            # deste arquivo). Ele deve chamar
            # `await postprocess.finalize_report(dirn_da_pasta, completo=True)`
            # depois do loop terminar, senao o report fica "em_andamento" para
            # sempre. Para lote de faixas em pastas separadas isso e inofensivo
            # (so nao fecha o estado); para playlist convem fazer essa chamada.
            if success:
                self.settings.pl_success = getattr(self.settings, "pl_success", 0) + 1
            elif _parcial_faixa:
                self.settings.pl_partial = getattr(self.settings, "pl_partial", 0) + 1
            else:
                self.settings.pl_skipped = getattr(self.settings, "pl_skipped", 0) + 1
            # Item do resumo rico da playlist/lote (quem orquestra imprime),
            # com o índice pronto: posição/total na playlist ([01/20]) ou
            # o índice do álbum no lote ([03/12]) -- o mesmo da árvore e
            # da barra, mesmo se a faixa terminar fora de ordem.
            _pos_playlist = (
                self.playlist_track_number
                if getattr(self, "is_playlist", False)
                and not getattr(self, "playlist_as_albums", False)
                else None
            )
            _itens = getattr(self.settings, "pl_itens", None)
            if _itens is None:
                _itens = self.settings.pl_itens = []
            _itens.append(
                {
                    "titulo": track_title,
                    "artista": _safe_get(track_meta, "performer", "name") or "",
                    "pasta": dirn,
                    "album_id": str(
                        (track_meta.get("album", {}) or {}).get("id") or ""
                    ),
                    "status": (
                        "ok" if success else "partial" if _parcial_faixa else "failed"
                    ),
                    "motivo": _motivo_parcial,
                    "erro": _motivo_parcial if _parcial_faixa else None,
                    "indice": _indice_da_faixa(
                        track_meta,
                        _pos_playlist,
                        getattr(self, "playlist_total", None)
                        if _pos_playlist
                        else None,
                    ),
                    "qualidade_real": (
                        _qualidade_real_final if success or _parcial_faixa else None
                    ),
                    "alvo": (
                        ALVO_QUALIDADE.get(int(self.quality))
                        if _fallback_faixa and str(self.quality).isdigit()
                        else None
                    ),
                }
            )

        return bool(success) and not _parcial_faixa

    async def _com_lista_completa_de_faixas(self, track_metadata: dict) -> dict:
        """Faixa avulsa/playlist de álbum multi-disco: completa a lista de faixas.

        Só age com `continuous_track_numbers` ligado (numeração 1..N).

        A API da faixa (`track/get`) não traz a lista de faixas do álbum, e sem
        ela não dá para numerar 1..N. Busca o álbum uma vez (cache por id) e
        devolve uma CÓPIA de `track_metadata` com `album.tracks` preenchido. Em
        qualquer falha devolve o original e a faixa segue com a numeração por
        disco (comportamento anterior).
        """
        if not getattr(self.settings, "continuous_track_numbers", False):
            return track_metadata
        album = track_metadata.get("album") or {}
        total = album.get("tracks_count") or 0
        itens = (album.get("tracks") or {}).get("items") or []
        album_id = album.get("id")
        if (album.get("media_count") or 1) <= 1 or not total or not album_id:
            return track_metadata
        if len(itens) == total:
            return track_metadata

        cache = self.__dict__.setdefault("_cache_faixas_album", {})
        travas = self.__dict__.setdefault("_travas_faixas_album", {})
        chave = str(album_id)
        trava = travas.setdefault(chave, asyncio.Lock())
        async with trava:
            if chave not in cache:
                try:
                    meta = await self.client.get_album_meta(album_id)
                    cache[chave] = (meta.get("tracks") or {}).get("items") or []
                except Exception:
                    # Sem a lista, a faixa mantém a numeração por disco.
                    logger.debug(
                        "Falha ao buscar a lista de faixas do álbum %s",
                        album_id,
                        exc_info=True,
                    )
                    cache[chave] = []
        itens_completos = cache[chave]
        if len(itens_completos) != total:
            return track_metadata
        novo_album = {**album, "tracks": {"items": itens_completos}}
        return {**track_metadata, "album": novo_album}

    async def _download_and_tag(
        self, *args: Any, suppress_track_summary: bool = False, **kwargs: Any
    ) -> bool:
        """Apply tags and present a final status only after all processing."""
        claimed_paths: list[str] = []
        track_meta = args[3] if len(args) > 3 else kwargs.get("track_metadata", {})
        album_meta = (
            args[4] if len(args) > 4 else kwargs.get("album_or_track_metadata", {})
        )
        display_index = kwargs.get(
            "display_index", args[13] if len(args) > 13 else None
        )
        display_total = kwargs.get(
            "display_total", args[14] if len(args) > 14 else None
        )
        parallel = kwargs.get("is_parallel", args[8] if len(args) > 8 else False)
        # Índice único da faixa na árvore ([01/03] / [01.01] / [01/20]).
        token = ui.set_track_index(
            ui.index_from_meta(track_meta, album_meta, display_index, display_total)
        )
        view_token = ui.begin_track_view(parallel, titulo=_get_title(track_meta))
        try:
            call_kwargs = dict(kwargs)
            call_kwargs.pop("_claimed", None)
            call_kwargs["_claimed"] = claimed_paths
            # Outcome sempre coletado: a árvore mostra a qualidade
            # REAL da faixa ao concluir (rótulo em accent, valor na
            # cor padrão -- desenho único do núcleo).
            _outcome = call_kwargs.get("outcome_out")
            if not isinstance(_outcome, dict):
                _outcome = {}
                call_kwargs["outcome_out"] = _outcome
            # Diário de erros que aprende (núcleo novo): decisão antes
            # e registro depois, por chave em hash (sem URL/token).
            # Fonte única (Qobuz): a decisão nunca pula a faixa nem
            # rebaixa a qualidade -- --force/retry explícito tentam
            # sempre; sucesso limpa, falha temporária anota, tier
            # menor entregue é o fallback aprendido. Existente e
            # ausência legítima (amostra/indisponível) não penalizam.
            # Qualidade pedida na chave: sucesso em CD não apaga a
            # falha de hi-res da mesma faixa (nem o contrário).
            _chave_diario = chave_segura(
                (track_meta or {}).get("id"),
                (track_meta or {}).get("isrc"),
                _get_title(track_meta),
                getattr(self, "quality", None),
            )
            _decisao = await consultar_download(_chave_diario)
            if _decisao is not None and getattr(_decisao, "acao", "tentar") != "tentar":
                logger.debug(
                    "Diário de erros: download já falhou %sx (%s: %s); "
                    "tentando de novo sem rebaixar a qualidade",
                    getattr(_decisao, "vezes", 0),
                    getattr(_decisao, "tipo", ""),
                    getattr(_decisao, "motivo", ""),
                )
            _inicio_download = time.monotonic()
            try:
                success = await self._download_and_tag_impl(*args, **call_kwargs)
            except asyncio.CancelledError:
                raise
            except Exception as _erro_download:
                await registrar_download(
                    _chave_diario,
                    sucesso=False,
                    motivo=f"{type(_erro_download).__name__}: {_erro_download}",
                    duracao_s=time.monotonic() - _inicio_download,
                )
                raise
            if _outcome.get("outcome") == "downloaded":
                await registrar_download(
                    _chave_diario,
                    sucesso=True,
                    duracao_s=time.monotonic() - _inicio_download,
                    fallback=bool(_outcome.get("fallback")),
                )
            elif _outcome.get("outcome") == "partial":
                # Parcial não é sucesso no diário nem fecha a árvore
                # como Concluído; áudio presente segue p/ completar.
                pass
            elif success is not True and _outcome.get("outcome") != "skipped":
                await registrar_download(
                    _chave_diario,
                    sucesso=False,
                    motivo=_outcome.get("motivo") or "download não concluído",
                    duracao_s=time.monotonic() - _inicio_download,
                    fallback=bool(_outcome.get("fallback")),
                )
            _q_arvore = _outcome.get("qualidade_real")
            if (
                success is True
                and _outcome.get("outcome") == "downloaded"
                and isinstance(_q_arvore, QualidadeReal)
            ):
                ui.anotar_ramo("Qualidade", rotulo_resumo(_q_arvore))
            _parcial = _outcome.get("outcome") == "partial"
            ui.finish_track_view(
                _get_title(track_meta), success is True and not _parcial
            )
            return False if _parcial else success
        finally:
            try:
                release_claims(claimed_paths)
            finally:
                ui.end_track_view(view_token)
                ui.reset_track_index(token)

    async def _completar_faixa_existente(
        self,
        final_file: str,
        root_dir: str,
        track_metadata: dict,
        album_or_track_metadata: dict,
        *,
        is_track: bool,
        embed_cover_path: Any = None,
        cover_source: Any = None,
        cover_task: Any = None,
        letras_out: Optional[dict] = None,
        is_parallel: bool = False,
        incompletudes_out: Optional[list] = None,
    ) -> bool:
        """Completa tags/capa/letra da faixa já entregue, sem baixar áudio.

        Existente (retomada ``[INCOMPLETE]`` ou pasta limpa) é o áudio
        final: qualidade real dele manda, nunca rebaixa nem duplica.
        Tags/COMMENT/ordenação reaplicam no mesmo arquivo, capa
        embutida válida não rebaixa e a letra sobe de classe/rank
        (PT humana > PT automática opt-in > EN humana), nunca rebaixa.
        Devolve ``True`` só com auditoria final completa provada;
        erro de letra/capa/tags devolve ``False`` com as
        incompletudes em ``incompletudes_out`` -- parcial honesto,
        nunca ``Concluído`` completo. Ausência de letra só prova
        completude quando a cascata terminou sem erro/limite.
        """

        def _registrar(faltando: Any) -> bool:
            if incompletudes_out is not None:
                incompletudes_out[:] = list(faltando)
            return not faltando

        _erro_capa = False
        loop = asyncio.get_running_loop()
        if cover_task is not None:
            try:
                cover_source = await cover_task
            except Exception as _exc_capa:
                _erro_capa = True
                logger.debug("Busca de capa na retomada falhou", exc_info=True)
                ui.warn(
                    f"Capa não obtida ({_motivo_curto_da_falha(_exc_capa)}); "
                    "seguindo sem capa nova"
                )
                cover_source = None
        tag_function = (
            metadata.tag_mp3
            if final_file.lower().endswith(".mp3")
            else metadata.tag_flac
        )
        # Numeração contínua (faixa avulsa/playlist) precisa da
        # lista completa do álbum, como no pós normal.
        track_metadata = await self._com_lista_completa_de_faixas(track_metadata)
        events.fase(
            root_dir,
            "",
            track_metadata.get("id") or "",
            _get_title(track_metadata),
            fase="tags",
        )
        try:
            await loop.run_in_executor(
                heavy_executor(getattr(self.settings, "max_workers", 1)),
                lambda: tag_function(
                    final_file,
                    root_dir,
                    final_file,
                    track_metadata,
                    album_or_track_metadata,
                    is_track,
                    self.embed_art,
                    settings=self.settings,
                    embed_cover_path=embed_cover_path,
                    cover_source=cover_source,
                ),
            )
        except Exception as e:
            ui.error(f"Erro ao aplicar tags: {e}")
            logger.debug("Falha ao completar tags da existente", exc_info=True)
            return _registrar(("tags",))
        _quer_letra = bool(
            getattr(self, "fetch_lyrics", False)
            and hasattr(self, "lyrics_engine")
            and not abort_event.is_set()
            and not getattr(self.settings, "lyrics_destino_nenhum", False)
        )
        if not _quer_letra:
            faltando = await self._auditar_existente(
                final_file, track_metadata.get("id"), fetch_lyrics=False
            )
            if _erro_capa and "capa" not in faltando:
                faltando = (*faltando, "capa")
            return _registrar(faltando)
        idioma = getattr(self.settings, "lyrics_translation_lang", "pt-BR") or "pt-BR"
        _erro_busca_letra = False
        try:
            qobuz_lyrics_response = await self._fetch_qobuz_lyrics_json(
                track_metadata["id"]
            )
            qobuz_translation_response = (
                await self._fetch_qobuz_lyrics_json(
                    track_metadata["id"], language=idioma
                )
                if idioma
                else None
            )
        except Exception:
            _erro_busca_letra = True
            logger.debug("Letra do Qobuz na retomada falhou", exc_info=True)
            qobuz_lyrics_response = None
            qobuz_translation_response = None
        # Idioma da letra gravada p/ hierarquia no núcleo sem
        # classes: sem ele, es+en humana conta como do alvo e
        # bloqueia a PT de fonte menos prioritária.
        _idioma_gravada = ""
        try:
            from qobuz_dl.letras.retro_tagger import inspect_existing_lyrics

            _estado_letra = await rodar(
                "scan",
                inspect_existing_lyrics,
                final_file,
                idioma,
                bool(getattr(self.settings, "lyrics_auto_translation", False)),
            )
            if _estado_letra.get("has_lyrics"):
                _idioma_gravada = str(_estado_letra.get("language") or "")
        except Exception:
            logger.debug("Inspecionar letra gravada falhou", exc_info=True)
        album_artist = _safe_get(track_metadata, "album", "artist", "name")
        performer_name = _safe_get(track_metadata, "performer", "name") or _safe_get(
            track_metadata, "artist", "name", default="Unknown"
        )
        search_artist = (
            performer_name
            if album_artist in [None, "Various Artists"]
            else album_artist
        )
        search_album = _safe_get(
            track_metadata, "album", "title", default=""
        ) or album_or_track_metadata.get("title", "")
        track_title = _get_title(track_metadata)

        def _inject() -> Any:
            try:
                self.settings.only_synced_lyrics = True
            except Exception:
                pass
            with vigiar("buscando letra", item=track_title, motivo="aguardando"):
                resultado = self.lyrics_engine.fetch_and_inject(
                    file_path=final_file,
                    artist=search_artist,
                    track=track_title,
                    album=search_album,
                    lyrics_format=getattr(self.settings, "lyrics_format", "lrc"),
                    lyrics_location=getattr(
                        self.settings, "lyrics_location", "embutida"
                    ),
                    qobuz_lyrics_response=qobuz_lyrics_response,
                    qobuz_translation_response=qobuz_translation_response,
                    isrc=track_metadata.get("isrc"),
                    upc=_safe_get(track_metadata, "album", "upc")
                    or album_or_track_metadata.get("upc"),
                    duration=track_metadata.get("duration"),
                    video_id=(
                        track_metadata.get("youtube_video_id")
                        or track_metadata.get("video_id")
                    ),
                    buffer_output=bool(is_parallel),
                    network_budget=LYRICS_NETWORK_BUDGET,
                    current_language=_idioma_gravada,
                )
            if isinstance(resultado, dict) and resultado.get("success"):
                from qobuz_dl.letras.conversao_lrc import (
                    converter_letra_existente,
                )

                converter_letra_existente(
                    final_file,
                    formato=str(
                        getattr(self.settings, "lyrics_format", "lrc") or "lrc"
                    ),
                    local=str(
                        getattr(self.settings, "lyrics_location", "embutida")
                        or "embutida"
                    ),
                    word_sync=bool(getattr(self.settings, "lyrics_word_sync", False)),
                    idioma_alvo=str(idioma or ""),
                    only_synced=True,
                    layout=str(
                        getattr(self.settings, "lyrics_translation_layout", "juntas")
                        or "juntas"
                    ),
                    migrar_layout=True,
                )
            return resultado

        events.fase(
            root_dir,
            "",
            track_metadata.get("id") or "",
            track_title,
            fase="letra",
        )
        resultado_letras = await ui.run_in_executor(
            loop,
            lyrics_executor(getattr(self.settings, "max_workers", 1)),
            _inject,
        )
        events.fase(
            root_dir,
            "",
            track_metadata.get("id") or "",
            track_title,
            fase="letra",
            **_resultado_letra_evento(resultado_letras),
        )
        if letras_out is not None and isinstance(resultado_letras, dict):
            letras_out.update(
                _build_letras_report(
                    resultado_letras, idioma, qobuz_translation_response
                )
            )
        _res = resultado_letras if isinstance(resultado_letras, dict) else {}
        _ausencia_provada = bool(
            not _res.get("success")
            and not _res.get("incompleto")
            and not _res.get("parcial")
            and not _res.get("error")
            and not _erro_busca_letra
        )
        faltando = await self._auditar_existente(
            final_file,
            track_metadata.get("id"),
            fetch_lyrics=True,
            letra_ausencia_provada=_ausencia_provada,
            idioma_alvo=str(idioma or "pt-BR"),
        )
        faltando_lista = list(faltando)
        if (
            _res.get("incompleto") or _res.get("parcial") or _res.get("error")
        ) and "letras" not in faltando_lista:
            # Erro da cascata com letra antiga gravada: não prova que
            # a melhor (PT) foi buscada -- segue por completar.
            if not _res.get("success"):
                faltando_lista.insert(0, "letras")
        if _erro_capa and "capa" not in faltando_lista:
            faltando_lista.append("capa")
        return _registrar(tuple(faltando_lista))

    async def _auditar_existente(
        self,
        caminho: str,
        track_id: Any = "",
        *,
        fetch_lyrics: bool = True,
        letra_ausencia_provada: bool = False,
        idioma_alvo: str = "pt-BR",
    ) -> tuple[str, ...]:
        """Auditoria local do existente (sem rede), fora do loop."""
        return await rodar(
            "scan",
            auditar_faixa_existente,
            caminho,
            track_id,
            embed_art=bool(getattr(self, "embed_art", True)),
            fetch_lyrics=bool(
                fetch_lyrics
                and getattr(self, "fetch_lyrics", False)
                and not getattr(self.settings, "lyrics_destino_nenhum", False)
            ),
            letra_ausencia_provada=letra_ausencia_provada,
            idioma_alvo=idioma_alvo
            or str(getattr(self.settings, "lyrics_translation_lang", "") or "pt-BR"),
            settings=getattr(self, "settings", None),
        )

    async def _download_and_tag_impl(
        self,
        root_dir: Any,
        tmp_count: Any,
        track_url_dict: Any,
        track_metadata: Any,
        album_or_track_metadata: Any,
        is_track: Any,
        is_mp3: Any,
        multiple: Any = None,
        is_parallel: bool = False,
        position_pool: Any = None,
        embed_cover_path: Any = None,
        letras_out: Optional[dict] = None,
        cover_source: Any = None,
        cover_task: Any = None,
        display_index: Optional[int] = None,
        display_total: Optional[int] = None,
        _claimed: Optional[list] = None,
        outcome_out: Optional[dict] = None,
    ) -> bool:
        """Download audio file and apply ID3/FLAC tags.

        ``outcome_out``: dict opcional que recebe ``{"outcome": ...}`` com
        "downloaded", "existing" ou "skipped" quando a faixa chega a esse
        ponto, mais ``path``, ``qualidade_real`` (probe/stream entregue,
        fallback incluído), ``tier_entregue`` e ``fallback``. Sem chave
        = nenhum resultado registrado (o chamador trata o retorno
        ``False`` como falha).
        """
        extension = ".mp3" if is_mp3 else ".flac"
        loop = asyncio.get_running_loop()

        if outcome_out is not None:
            for _chave in (
                "outcome",
                "path",
                "qualidade_real",
                "tier_entregue",
                "fallback",
                "motivo",
                "incompletudes",
            ):
                outcome_out.pop(_chave, None)

        def _anotar_motivo(texto: Any) -> None:
            """Causa da falha p/ relatório/resumo parcial (última vence)."""
            if outcome_out is not None and str(texto or "").strip():
                outcome_out["motivo"] = str(texto).strip()

        def _registrar_resultado(
            valor: str,
            caminho: Any = None,
            qualidade_real: Any = None,
            tier_entregue: Any = None,
            fallback: bool = False,
            incompletudes: Any = None,
        ) -> None:
            if outcome_out is not None:
                outcome_out["outcome"] = valor
                if valor in ("downloaded", "existing"):
                    outcome_out.pop("motivo", None)  # erro de tier anterior não fica
                    outcome_out.pop("incompletudes", None)
                if incompletudes:
                    outcome_out["incompletudes"] = list(incompletudes)
                if caminho:
                    outcome_out["path"] = caminho
                if isinstance(qualidade_real, QualidadeReal):
                    outcome_out["qualidade_real"] = qualidade_real
                if tier_entregue is not None:
                    outcome_out["tier_entregue"] = tier_entregue
                if fallback:
                    outcome_out["fallback"] = True

        async def _existente_resultado(
            caminho: str,
            qualidade: Any = None,
            *,
            embed_cover_path: Any = None,
            cover_source: Any = None,
            cover_task: Any = None,
            letras_out: Any = None,
            is_parallel: bool = False,
            is_track: bool = False,
        ) -> str:
            """Existente auditado: completa o que falta, parcial se não prova.

            Completa provada não busca capa/letra na rede (auditoria
            local primeiro); incompleta completa no mesmo arquivo sem
            rebaixar/duplicar. Devolve ``existing`` ou ``partial`` e
            registra outcome/motivo/incompletudes.
            """
            faltando = await self._auditar_existente(caminho, track_metadata.get("id"))
            if faltando:
                incompletudes: list = []
                completou = await self._completar_faixa_existente(
                    caminho,
                    root_dir,
                    track_metadata,
                    album_or_track_metadata,
                    is_track=is_track,
                    embed_cover_path=embed_cover_path,
                    cover_source=cover_source,
                    cover_task=cover_task,
                    letras_out=letras_out,
                    is_parallel=is_parallel,
                    incompletudes_out=incompletudes,
                )
                faltando = (
                    tuple(incompletudes)
                    if incompletudes
                    else (() if completou else faltando)
                )
            q = qualidade
            if not isinstance(q, QualidadeReal) or not q.conhecida:
                q = (
                    await rodar("scan", qualidade_do_arquivo, caminho)
                    or QualidadeReal()
                )
            self.last_downloaded_file = caminho
            if faltando:
                _anotar_motivo(motivo_incompletudes(faltando))
                _registrar_resultado(
                    "partial",
                    caminho,
                    qualidade_real=q,
                    tier_entregue=tier_da_qualidade(q),
                    incompletudes=faltando,
                )
                ui.warn(
                    f"{os.path.basename(caminho)} ({motivo_incompletudes(faltando)})"
                )
                return "partial"
            _registrar_resultado(
                "existing",
                caminho,
                qualidade_real=q,
                tier_entregue=tier_da_qualidade(q),
            )
            return "existing"

        # Qualidade do stream DESTA faixa (não o máximo do catálogo):
        # placeholders do nome do arquivo saem dela.
        _qualidade_stream = qualidade_de_stream(
            track_url_dict, getattr(self, "quality", None)
        )
        track_artist = _safe_get(track_metadata, "performer", "name")
        filename_attr = self._get_filename_attr(
            track_artist,
            track_metadata,
            (
                album_or_track_metadata.get("album", {})
                if is_track
                else album_or_track_metadata
            ),
            stream=track_url_dict,
            tier=getattr(self, "quality", None),
        )

        legacy_flag = (
            getattr(self.settings, "legacy_charmap", False)
            if hasattr(self, "settings")
            else False
        )

        # Nomes candidatos (do mais simples ao mais específico) para a pasta
        # única de playlist. Preenchido só nesse modo. Veja `track_identity`.
        candidate_stems = None
        candidate_files: list[str] = []
        formatted_path = ""
        track_id_str = str(track_metadata.get("id") or "").strip()
        # Prefixo "[01/20] " (posição/total na playlist) nos avisos de pulo.
        _skip_pfx = (
            f"[{ui.format_index(display_index, display_total)}] "
            if display_index
            else ""
        )

        def _attr_sem_marcador(attr: dict) -> dict:
            # Template renderiza sem o marcador que {track_title}/
            # {explicit} inserem no meio (``{track_title}-[{isrc}]``
            # viraria ``X 🅴-[ISRC]``): stem_com_marcador recoloca
            # exatamente um 🅴 no fim, depois dos sufixos.
            limpo = dict(attr)
            # Toda chave que pode carregar o marcador (título, base,
            # álbum, versão) renderiza sem ele: o 🅴 é recolocado
            # como último token do stem, depois de qualquer sufixo
            # do template customizado (ISRC/ID/qualidade/versão).
            for chave in (
                "track_title",
                "tracktitle",
                "track_title_base",
                "album_title",
                "album_title_base",
                "version",
            ):
                if limpo.get(chave):
                    limpo[chave] = sem_marcadores(limpo[chave])
            limpo["explicit"] = ""
            limpo["ExplicitFlag"] = ""
            return limpo

        if getattr(self, "is_playlist", False) and not getattr(
            self, "playlist_as_albums", False
        ):
            # Template de faixa de playlist do núcleo: artista - título,
            # sem índice (mesma organização nos dois programas).
            clean_playlist_format = TEMPLATE_FAIXA_PLAYLIST

            def _safe_name(text: Any) -> Any:
                """Torna um trecho seguro para uso em nome de arquivo."""
                return limpar_nome(text, legacy_charmap=legacy_flag)

            # Playlist não perde o marcador: {track_title} já vem
            # canônico e o stem simples leva exatamente um 🅴 final
            # (limpa: nenhum). Nos candidatos com álbum/ID o marcador
            # vai depois dos sufixos, nunca no meio do nome.
            playlist_base_name = stem_com_marcador(
                clean_playlist_format.format(**_attr_sem_marcador(filename_attr)),
                bool(filename_attr.get("explicit")),
            )
            formatted_path = _safe_name(playlist_base_name)
            if track_id_str:
                # O nome só pelo "artista - título" não identifica uma faixa:
                # o mesmo par pode existir em álbuns diferentes. Os
                # candidatos adicionam álbum e, por fim, o ID da faixa.
                candidate_stems = build_name_stems(
                    playlist_base_name,
                    filename_attr.get("album_title"),
                    track_id_str,
                    sanitize=_safe_name,
                    explicito=bool(filename_attr.get("explicit")),
                )

        def _formatar_nome_faixa(attr: dict) -> str:
            """Nome da faixa pelo template (reusado na correção pós-fallback).

            O stem sai com exatamente um 🅴 se explícita (nenhum se
            limpa), mesmo com template salvo antigo sem {explicit}
            (multi-disco) ou com {track_title} + {explicit} somando
            dois.
            """
            _explicita = bool(attr.get("explicit"))
            attr = _attr_sem_marcador(attr)
            if multiple and self.settings.multiple_disc_one_dir:
                caminho = stem_com_marcador(
                    limpar_nome(
                        self.settings.multiple_disc_track_format.format(**attr),
                        legacy_charmap=legacy_flag,
                    ),
                    _explicita,
                )
            else:
                base = stem_com_marcador(
                    limpar_nome(
                        self.track_format.format(**attr),
                        legacy_charmap=legacy_flag,
                    ),
                    _explicita,
                )
                total_discos = album_or_track_metadata.get("media_count", 1)
                if multiple and total_discos > 1:
                    try:
                        d_num = int(multiple) if not isinstance(multiple, bool) else 1
                    except (ValueError, TypeError):
                        d_num = 1
                    disc_folder = pasta_disco(
                        d_num, prefixo=self.settings.multiple_disc_prefix
                    )
                    caminho = os.path.join(disc_folder, base)
                else:
                    caminho = base
            # Truncamento no meio do núcleo (110...60, limite 180).
            return truncar_nome_faixa(caminho)

        if not (
            getattr(self, "is_playlist", False)
            and not getattr(self, "playlist_as_albums", False)
        ):
            formatted_path = _formatar_nome_faixa(filename_attr)

        final_file = os.path.join(root_dir, formatted_path) + extension
        # Orçamento Windows também na faixa (a pasta de trabalho já
        # leva "[IN PROGRESS] " e o temporário é curto ~tmp_NN.tmp):
        # encurta o nome base preservando extensão e identidade [id].
        from qobuz_dl.auxiliares.plataforma import ajustar_nome_faixa

        final_file = ajustar_nome_faixa(
            root_dir,
            os.path.relpath(final_file, root_dir),
            track_id=track_id_str,
        )

        if candidate_stems:
            # Escolha ATÔMICA do nome (vale também para o modo paralelo, em
            # que o arquivo final só aparece em disco no fim do download):
            #  - existente com o ID desta faixa  -> segue o fluxo "já existe";
            #  - reservado por outra tarefa p/ ESTA mesma faixa -> duplicada
            #    dentro da playlist, nada a baixar;
            #  - senão, primeiro nome livre, reservado até o fim da tarefa.
            # Todos os candidatos no orçamento Windows (UTF-16) e sem
            # duplicata do corte: ajustar só o ``final_file`` e usar
            # o candidato cru deixava o 🅴 passar dos 260 na playlist.
            from qobuz_dl.auxiliares.plataforma import ajustar_candidatos_faixa

            candidate_files = ajustar_candidatos_faixa(
                root_dir,
                [stem + extension for stem in candidate_stems],
                track_id=track_id_str,
            )
            final_file, name_state = await rodar(
                "scan", resolve_output_path, candidate_files, track_id_str, _claimed
            )
            if name_state == STATE_IN_PROGRESS:
                ui.skip(
                    f"{_skip_pfx}Pulando: {os.path.basename(final_file)} "
                    "(mesma faixa repetida na playlist)"
                )
                self.last_downloaded_file = final_file
                _registrar_resultado("existing", final_file)
                return True
            if name_state == STATE_NEW and final_file != candidate_files[0]:
                ui.step(
                    "Outra faixa já usa esse nome; salvando como "
                    f"{os.path.basename(final_file)}"
                )

        _existente_biblioteca = getattr(self, "existente_para_completar", None)
        if _existente_biblioteca and await rodar(
            "scan", os.path.isfile, _existente_biblioteca
        ):
            final_file = _existente_biblioteca

        if not await rodar("scan", os.path.exists, final_file):
            # Existente sem o marcador (ou com marcador a mais) na
            # mesma pasta não baixa duplicado: só adota com prova
            # forte de ID/ISRC, renomeando p/ o nome canônico.
            _destinos = candidate_files if candidate_stems else [final_file]
            _adotado = await rodar(
                "escrita",
                lambda: adotar_existente_variante_marcador(
                    _destinos,
                    track_id_str,
                    str(track_metadata.get("isrc") or ""),
                    _claimed,
                    # Cópia inferior ao stream entregue não é adotada:
                    # o upgrade baixa em vez de pular com o CD antigo
                    # (nem 24/96 no lugar do 24/192 entregue).
                    tier_minimo=tier_da_qualidade(_qualidade_stream),
                    qualidade_minima=_qualidade_stream,
                    # Playlist antiga que cita a cópia reaponta junto
                    # com a renomeação da adoção.
                    raizes=(
                        root_dir,
                        getattr(self.settings, "default_folder", None),
                        getattr(self.settings, "library_root", None),
                    ),
                ),
            )
            if _adotado:
                final_file = _adotado

        _forcar_download = bool(
            getattr(self, "force_download", False)
            or getattr(self.settings, "force_download", False)
            or getattr(self.settings, "overwrite", False)
        )
        _existente_outro_formato: Optional[str] = None
        if (
            not candidate_stems
            and track_id_str
            and not await rodar("scan", os.path.exists, final_file)
        ):
            # Mesma faixa já entregue com outro nome/extensão (ex.:
            # FLAC gravado e config agora em MP3): identidade por
            # QOBUZTRACKID manda. Retomada adota e completa sem
            # baixar/rebaixar/duplicar; force baixa por cima e só
            # remove a cópia antiga depois do sucesso.
            try:
                _no_disco = await rodar("scan", scan_dest_folder, root_dir)
            except Exception:
                logger.debug("Scan da retomada falhou", exc_info=True)
                _no_disco = {}
            _caminho_existente = _no_disco.get(track_id_str) or _no_disco.get(
                int(track_id_str) if track_id_str.isdigit() else track_id_str
            )
            if (
                _caminho_existente
                and os.path.isfile(_caminho_existente)
                and os.path.splitext(_caminho_existente)[1].lower() in (".flac", ".mp3")
            ):
                if _forcar_download:
                    _existente_outro_formato = _caminho_existente
                else:
                    final_file = _caminho_existente

        if (
            not candidate_stems
            and track_id_str
            and await rodar("scan", os.path.exists, final_file)
        ):
            # Mesmo nome de outra faixa (ex.: dois "Intro" com
            # track_format={track_title}): o ocupante não recebe as
            # tags desta faixa nem conta como ela. Procura esta por
            # ID; faltando, nome distinto sem sobrescrever o ocupante.
            try:
                _ocupante_id = await rodar("scan", read_track_id, final_file)
            except Exception:
                _ocupante_id = None
            if _ocupante_id and str(_ocupante_id) != track_id_str:
                try:
                    _no_disco = await rodar("scan", scan_dest_folder, root_dir)
                except Exception:
                    _no_disco = {}
                _caminho_existente = _no_disco.get(track_id_str) or _no_disco.get(
                    int(track_id_str) if track_id_str.isdigit() else track_id_str
                )
                if _caminho_existente and os.path.isfile(_caminho_existente):
                    if _forcar_download:
                        _existente_outro_formato = _caminho_existente
                        from qobuz_dl.auxiliares.plataforma import (
                            ajustar_nome_faixa,
                        )

                        _base, _ext = os.path.splitext(final_file)
                        final_file = ajustar_nome_faixa(
                            root_dir,
                            os.path.relpath(
                                f"{_base} [{track_id_str}]{_ext}", root_dir
                            ),
                            track_id=track_id_str,
                        )
                    else:
                        final_file = _caminho_existente
                else:
                    from qobuz_dl.auxiliares.plataforma import ajustar_nome_faixa

                    _base, _ext = os.path.splitext(final_file)

                    def _candidato(sufixo: str) -> str:
                        # Orçamento Windows recalculado com o sufixo
                        # (ID/contador preservados no ajuste).
                        return ajustar_nome_faixa(
                            root_dir,
                            os.path.relpath(f"{_base}{sufixo}{_ext}", root_dir),
                            track_id=track_id_str,
                        )

                    _candidatos = []
                    for _sufixo in [f" [{track_id_str}]"] + [
                        f" [{track_id_str}] ({_n})" for _n in range(2, 12)
                    ]:
                        try:
                            _candidatos.append(_candidato(_sufixo))
                        except ValueError:
                            continue  # alternativo não cabe: descarta
                    if not _candidatos:
                        raise ValueError(
                            "nenhum nome alternativo cabe no limite de caminho"
                        )
                    # Reserva atômica (paralelo): homônimas não
                    # escolhem o mesmo destino ainda livre.
                    final_file, _estado_nome = await rodar(
                        "scan",
                        resolve_output_path,
                        _candidatos,
                        track_id_str,
                        _claimed,
                    )

        async def _existente_com_qualidade_real() -> QualidadeReal:
            """Probe do arquivo que já existe: rótulo é o gravado, sem teto."""
            sondada = await rodar("scan", qualidade_do_arquivo, final_file)
            return sondada if sondada is not None else QualidadeReal()

        if await rodar("scan", os.path.exists, final_file) and not _forcar_download:
            _integridade_ok: Any = True
            if getattr(self.settings, "verify_after_download", False):
                ok, message = await loop.run_in_executor(
                    heavy_executor(getattr(self.settings, "max_workers", 1)),
                    lambda: verify_audio_integrity(final_file),
                )
                if ok is False:
                    try:
                        await rodar(
                            "escrita",
                            replace_atomic,
                            final_file,
                            f"{final_file}.corrupt",
                        )
                    except OSError as e:
                        logger.error(
                            "Arquivo existente falhou na integridade e não pôde ser "
                            "isolado (%s): %s",
                            final_file,
                            e,
                        )
                        return False
                    ui.warn(
                        f"Arquivo existente inválido isolado ({message}); "
                        "baixando novamente."
                    )
                    _integridade_ok = False
                    # Outra cópia íntegra da mesma faixa na pasta:
                    # completa no lugar, nunca destino de escrita
                    # da reposição (sobrescreveria a cópia boa).
                    try:
                        _copias = await rodar("scan", scan_track_paths, root_dir)
                    except Exception:
                        _copias = {}
                    _lista_copias = (
                        _copias.get(track_id_str)
                        or _copias.get(
                            int(track_id_str)
                            if track_id_str.isdigit()
                            else track_id_str
                        )
                        or []
                    )
                    for _copia in _lista_copias:
                        if not os.path.isfile(_copia):
                            continue
                        _ok_copia, _msg_copia = await loop.run_in_executor(
                            heavy_executor(getattr(self.settings, "max_workers", 1)),
                            verify_audio_integrity,
                            _copia,
                        )
                        if _ok_copia is False:
                            continue
                        _q_copia_check = await rodar(
                            "scan", qualidade_do_arquivo, _copia
                        )
                        _tier_copia = tier_da_qualidade(_q_copia_check)
                        _tier_stream = tier_da_qualidade(_qualidade_stream)
                        if (
                            _tier_copia is not None
                            and _tier_stream is not None
                            and _tier_copia < _tier_stream
                        ):
                            # Cópia inferior ao stream disponível
                            # (MP3 íntegro x FLAC pedido): não
                            # encerra o reparo; reposição baixa sem
                            # sobrescrever a cópia.
                            continue
                        final_file = _copia
                        await _existente_resultado(
                            final_file,
                            embed_cover_path=embed_cover_path,
                            cover_source=cover_source,
                            cover_task=cover_task,
                            letras_out=letras_out,
                            is_parallel=is_parallel,
                            is_track=is_track,
                        )
                        return True
                    if os.path.splitext(final_file)[1].lower() != extension:
                        # Reposição sai na extensão do formato
                        # entregue, nunca no caminho .flac antigo
                        # recebendo áudio MP3 (nem vice-versa):
                        # destino livre/reservado, ocupante intacto.
                        from qobuz_dl.auxiliares.plataforma import (
                            ajustar_nome_faixa,
                        )

                        _base_rep, _ext_rep = os.path.splitext(final_file)
                        _cands_rep = []
                        for sufixo in ["", f" [{track_id_str}]"] + [
                            f" [{track_id_str}] ({_n})" for _n in range(2, 12)
                        ]:
                            try:
                                _cands_rep.append(
                                    ajustar_nome_faixa(
                                        root_dir,
                                        os.path.relpath(
                                            f"{_base_rep}{sufixo}{extension}",
                                            root_dir,
                                        ),
                                        track_id=track_id_str,
                                    )
                                )
                            except ValueError:
                                continue
                        if _cands_rep:
                            final_file, _estado_rep = await rodar(
                                "scan",
                                resolve_output_path,
                                _cands_rep,
                                track_id_str,
                                _claimed,
                            )
                            if _estado_rep == STATE_EXISTING:
                                # Cópia íntegra da mesma faixa já
                                # existe: completa no lugar, nunca
                                # destino de escrita da reposição.
                                await _existente_resultado(
                                    final_file,
                                    embed_cover_path=embed_cover_path,
                                    cover_source=cover_source,
                                    cover_task=cover_task,
                                    letras_out=letras_out,
                                    is_parallel=is_parallel,
                                    is_track=is_track,
                                )
                                return True
                elif ok is None:
                    ui.warn(
                        "Integridade não verificada (ffmpeg indisponível); "
                        "mantendo o arquivo existente."
                    )
            if _integridade_ok:
                # Existente não prova completude (pasta limpa ou
                # [INCOMPLETE]): audita local, completa o que falta
                # no mesmo arquivo e só pula como já existe com a
                # auditoria completa; senão parcial honesto.
                _q_existente = await _existente_com_qualidade_real()
                _resultado_existente = await _existente_resultado(
                    final_file,
                    _q_existente,
                    embed_cover_path=embed_cover_path,
                    cover_source=cover_source,
                    cover_task=cover_task,
                    letras_out=letras_out,
                    is_parallel=is_parallel,
                    is_track=is_track,
                )
                if _resultado_existente == "existing":
                    ui.skip(
                        f"{_skip_pfx}Pulando: {os.path.basename(final_file)} "
                        f"(Já existe · {rotulo_resumo(_q_existente)})"
                    )
                return True

        if abort_event.is_set():
            return False

        # Sem pausa fixa por faixa: quem espaça é o stagger do lote, o
        # limitador da API e o --delay que o usuário configurou (aplicado
        # uma vez, no fim da faixa). A pausa escondida de 1 s somava
        # 1 s x N faixas mesmo com --delay 0.
        handoff = current_handoff.get()
        if not (
            isinstance(track_url_dict, dict)
            and (track_url_dict.get("url") or track_url_dict.get("url_template"))
        ):
            ui.skip("Faixa não disponível para download")
            _anotar_motivo("faixa indisponível para download")
            return False

        total_discs = album_or_track_metadata.get("media_count", 1)
        if multiple and total_discs > 1 and (not self.settings.multiple_disc_one_dir):
            try:
                d_num = int(multiple) if not isinstance(multiple, bool) else 1
            except (ValueError, TypeError):
                d_num = 1
            root_dir = os.path.join(
                root_dir, f"{self.settings.multiple_disc_prefix} {d_num:02}"
            )
        try:
            await rodar("escrita", os.makedirs, root_dir, exist_ok=True)
        except OSError as e:
            ui.error(f"Não foi possível criar a pasta '{root_dir}': {e}")
            _anotar_motivo(f"falha ao criar a pasta: {e}")
            return False

        filename = os.path.join(root_dir, f"~tmp_{tmp_count:02}.tmp")
        track_title = _get_title(track_metadata)
        # Índice único de exibição na barra de progresso (transitória,
        # inclusive no paralelo): o mesmo da árvore e do resumo --
        # [01/03] álbum de 1 disco, [01.01] multi-disco, [01/20]
        # playlist, [03/12]/[03] faixa avulsa. Em playlist é a posição
        # (display_index/display_total); as tags continuam usando o
        # track_number do álbum em track_metadata.
        track_no = ui.index_from_meta(
            track_metadata,
            album_or_track_metadata,
            display_index,
            display_total,
        ) or format_track_label(track_metadata, total_discs)
        desc = f"[{track_no}] {track_title}"
        # Etapa Download da fila escalonada do Atalho (nome + etapa):
        # vale p/ álbum, playlist (posição nela) e faixa avulsa.
        events.fase(
            root_dir,
            track_no,
            track_metadata.get("id") or "",
            track_title,
            fase="baixando",
        )

        FALLBACK_TIERS_LOCAL = TIERS_QUALIDADE
        # Nomes dos tiers TENTADOS (teto do nível, rotulado como
        # tentativa -- a qualidade entregue sai do probe/stream).
        TIER_NAMES = {
            27: "24-bit acima de 96 kHz",
            7: "24-bit até 96 kHz",
            6: "16-bit/44,1 kHz (CD)",
            5: "MP3",
        }

        qualities_to_try = tiers_para_tentar(
            self.quality, permitir_fallback=bool(self.downgrade_quality)
        )
        # Fallback de qualidade só com setinha explícita + motivo
        # (24b -> 16b): nunca descer de tier em silêncio.
        _motivo_tier_anterior: list = []
        success = False
        final_fmt = int(self.quality)
        # Stream que realmente entregou (fallback incluído).
        _stream_entregue: Any = None

        # MusicBrainz (opcional) roda junto com o download, sem atrasá-lo. A
        # tarefa nunca levanta exceção; se a faixa for descartada antes da
        # etiquetagem ela simplesmente termina sozinha.
        mb_task = None
        if getattr(self.settings, "musicbrainz", False):
            _album_mb = (
                track_metadata.get("album") or {}
                if is_track
                else album_or_track_metadata
            )
            mb_task = asyncio.create_task(_musicbrainz_ids(track_metadata, _album_mb))

        # Pré-buscas do pós, junto do download (rede × rede/disco, sem
        # segurar a vaga de pós depois): a lista completa de faixas para a
        # numeração das tags e as letras do Qobuz (original e tradução em
        # paralelo, não em série). Nenhuma levanta exceção; se a faixa for
        # descartada antes do pós, terminam sozinhas como a do MusicBrainz.
        async def _lista_para_tags() -> tuple:
            try:
                if is_track:
                    return (
                        await self._com_lista_completa_de_faixas(track_metadata),
                        album_or_track_metadata,
                    )
                album_completo = (
                    await self._com_lista_completa_de_faixas(
                        {"album": album_or_track_metadata}
                    )
                )["album"]
                return track_metadata, album_completo
            except Exception:
                # Sem a lista, numeração por disco (comportamento anterior).
                logger.debug("Falha ao completar lista de faixas", exc_info=True)
                return track_metadata, album_or_track_metadata

        lista_task = asyncio.create_task(_lista_para_tags())

        letras_task = None
        if getattr(self, "fetch_lyrics", False) and hasattr(self, "lyrics_engine"):

            async def _letras_qobuz() -> tuple:
                idioma = getattr(self.settings, "lyrics_translation_lang", "pt-BR")
                if idioma:
                    original, traducao_json = await asyncio.gather(
                        self._fetch_qobuz_lyrics_json(track_metadata["id"]),
                        self._fetch_qobuz_lyrics_json(
                            track_metadata["id"], language=idioma
                        ),
                    )
                    traducao = (
                        traducao_json.get("translation")
                        if isinstance(traducao_json, dict)
                        else None
                    )
                    return original, traducao, idioma
                return (
                    await self._fetch_qobuz_lyrics_json(track_metadata["id"]),
                    None,
                    idioma,
                )

            letras_task = asyncio.create_task(_letras_qobuz())

        # Pré-busca da letra EXTERNA junto do áudio (paridade tidal):
        # a cascata de provedores + tradução roda enquanto o áudio
        # baixa; no pós só a entrega espera. Antes, só o JSON do
        # Qobuz era paralelo e a cascata somava inteira depois do
        # download, no sequencial e no paralelo. Falha da pré-busca
        # nunca derruba a faixa: captura None cai no caminho normal.
        prefetch_letra_task = None
        if (
            letras_task is not None
            and not getattr(self.settings, "lyrics_destino_nenhum", False)
            and hasattr(self.lyrics_engine, "buscar_letra_prefetch")
        ):
            _album_artist_pf = _safe_get(track_metadata, "album", "artist", "name")
            _performer_pf = _safe_get(track_metadata, "performer", "name") or _safe_get(
                track_metadata, "artist", "name", default="Unknown"
            )
            _search_artist_pf = (
                _performer_pf
                if _album_artist_pf in [None, "Various Artists"]
                else _album_artist_pf
            )
            _search_album_pf = _safe_get(track_metadata, "album", "title", default="")

            async def _prefetch_letra() -> Any:
                try:
                    resp, resp_trad, _idioma = await letras_task
                    return await ui.run_in_executor(
                        loop,
                        lyrics_executor(getattr(self.settings, "max_workers", 1)),
                        lambda: self.lyrics_engine.buscar_letra_prefetch(
                            file_path=final_file,
                            artist=_search_artist_pf,
                            track=track_title,
                            album=_search_album_pf,
                            lyrics_format=getattr(
                                self.settings, "lyrics_format", "lrc"
                            ),
                            lyrics_location=getattr(
                                self.settings, "lyrics_location", "embutida"
                            ),
                            qobuz_lyrics_response=resp,
                            qobuz_translation_response=resp_trad,
                            track_number=track_no,
                            isrc=track_metadata.get("isrc"),
                            upc=_safe_get(track_metadata, "album", "upc"),
                            duration=track_metadata.get("duration"),
                            video_id=(
                                track_metadata.get("youtube_video_id")
                                or track_metadata.get("video_id")
                            ),
                            network_budget=LYRICS_NETWORK_BUDGET,
                        ),
                    )
                except Exception:
                    logger.debug("Pré-busca de letra falhou", exc_info=True)
                    return None

            prefetch_letra_task = asyncio.create_task(_prefetch_letra())
            _prefetches: set = getattr(self, "_prefetch_letra_tasks", None) or set()
            self._prefetch_letra_tasks = _prefetches
            _prefetches.add(prefetch_letra_task)
            prefetch_letra_task.add_done_callback(_prefetches.discard)

        # Faixa já baixada em OUTRA pasta (típico: veio por uma playlist)? Só copia o
        # arquivo em vez de baixar de novo DEPOIS de conferir com o Qobuz (ID,
        # duração, formato, bit depth e taxa) e de verificar a integridade (ffmpeg).
        # Qualquer dúvida => baixa normal e explica o motivo. Sem banco (`--no-db`):
        # baixa normal.
        formato_reaproveitado: Optional[int] = None
        if not getattr(self, "is_playlist", False):
            _raiz_biblioteca = getattr(
                getattr(self, "settings", None), "library_root", None
            )

            async def _integridade(caminho: str) -> Any:
                return await loop.run_in_executor(
                    heavy_executor(getattr(self.settings, "max_workers", 1)),
                    verify_audio_integrity,
                    caminho,
                    120,
                )

            reaproveitada = await adotar_copia_com_origem(
                self.download_db,
                track_id_str,
                self.quality,
                filename,
                esperado_do_qobuz(track_url_dict, track_metadata),
                _integridade,
                raiz_biblioteca=_raiz_biblioteca,
            )
            if reaproveitada.formato is not None:
                formato_reaproveitado = reaproveitada.formato
                ui.step(
                    f"{_skip_pfx}Reaproveitando: {os.path.basename(final_file)} "
                    f"(já baixada em {pasta_de_origem(reaproveitada.origem, _raiz_biblioteca)}; "
                    f"{reaproveitada.detalhes}; sem novo download)"
                )
                success = True
                final_fmt = reaproveitada.formato
            elif reaproveitada.motivo:
                ui.warn(
                    f"{_skip_pfx}Faixa já existe em "
                    f"{pasta_de_origem(reaproveitada.origem, _raiz_biblioteca)}, mas não foi "
                    f"reaproveitada: {reaproveitada.motivo}. Baixando do Qobuz."
                )

        for attempt_fmt in (
            [] if formato_reaproveitado is not None else qualities_to_try
        ):
            if abort_event.is_set():
                return False

            if attempt_fmt != int(self.quality):
                ui.warn(
                    _aviso_fallback_qualidade(
                        self.quality,
                        attempt_fmt,
                        _motivo_tier_anterior[-1] if _motivo_tier_anterior else None,
                    )
                )

            async def get_fresh_url(
                fmt: Any = attempt_fmt, force_segments: bool = False
            ) -> Any:
                """Obtain a fresh download URL from Qobuz API."""
                return await self.client.get_track_url(
                    track_metadata["id"], fmt_id=fmt, force_segments=force_segments
                )

            # No tier pedido, reaproveita o stream que já veio (sonda do
            # álbum/faixa avulsa/playlist): pedir outra URL igual à API
            # antes de baixar era uma chamada inteira jogada fora por
            # faixa. URL fresca só em fallback de tier, no segmentado ou
            # se o download com a reaproveitada falhar (renova uma vez).
            # ``track_url_dict`` já foi provado dict na guarda de
            # disponibilidade acima (sem reatribuição até aqui).
            _reaproveitou_inicial = attempt_fmt == int(self.quality) and bool(
                track_url_dict.get("url")
                or track_url_dict.get("url_template")
                or track_url_dict.get("sample")
            )

            def _fonte_url_fresca(
                stream_inicial: Any, _get_fresh: Any = get_fresh_url
            ) -> Any:
                """Fonte de URL p/ o direto: 1ª tentativa usa o link já
                sondado; cada retry pede LINK NOVO à API (URL fresca),
                inclusive após HTTP 200 sem áudio (corpo vazio/nenhum
                byte) -- repetir o mesmo link assinado não recupera.
                ``holder["dict"]`` guarda o stream que entregou."""
                holder: dict = {"dict": stream_inicial, "primeira": True}

                async def _fonte() -> Any:
                    if holder["primeira"]:
                        holder["primeira"] = False
                        return holder["dict"]["url"]
                    renovado = await _get_fresh(force_segments=False)
                    if renovado.get("sample") or not renovado.get("url"):
                        raise RuntimeError("link novo sem áudio direto neste tier")
                    holder["dict"] = renovado
                    return renovado["url"]

                return holder, _fonte  # noqa: B023 -- fábrica por tier, holder próprio

            async def _baixar_segmentado(stream: Any) -> Any:
                """Segmentado com link novo se vier 200 sem áudio."""

                async def _baixar(descritor: Any) -> None:
                    await tqdm_download_segments(
                        descritor,
                        filename,
                        desc,
                        is_parallel=is_parallel,
                        session=self.http_session,
                        segment_workers=getattr(self.settings, "segment_workers", None),
                        position_pool=position_pool,
                        progress_bar=getattr(self.settings, "progress_bar", True),
                    )

                return await _segmentado_com_link_novo(
                    stream,
                    _baixar,
                    lambda: get_fresh_url(force_segments=True),
                )

            async def _renovar_e_baixar(_fmt: Any = attempt_fmt) -> Any:
                """Renova a URL reaproveitada UMA vez e tenta o direto de novo.

                Devolve o stream renovado em caso de sucesso, ``False`` se a
                renovação falhou de forma genérica (quem chama segue para o
                segmentado) e relança erro permanente/local da URL NOVA —
                aí a rejeição é definitiva, não expiração da sondada.
                """
                try:
                    renovado = await get_fresh_url(force_segments=False)
                    if renovado.get("sample"):
                        return False
                    if not renovado.get("url"):
                        # A renovação pode devolver stream segmentado
                        # (sem url, com url_template) mesmo sem
                        # force_segments: baixa por ele em vez de
                        # descartar a faixa como indisponível.
                        if "url_template" not in renovado:
                            return False
                        return await _baixar_segmentado(renovado)
                    _holder_r, _fonte_r = _fonte_url_fresca(renovado)
                    await tqdm_download(
                        _fonte_r,
                        filename,
                        desc,
                        is_parallel=is_parallel,
                        session=self.http_session,
                        position_pool=position_pool,
                        parts=download_parts_efetivo(
                            getattr(self.settings, "download_parts", 1),
                            getattr(self.settings, "max_workers", 1),
                        ),
                        progress_bar=getattr(self.settings, "progress_bar", True),
                        retries=getattr(self.settings, "retries", 5),
                    )
                    return _holder_r["dict"]
                except (_PermanentDownloadError, LocalDownloadIOError):
                    raise
                except Exception as renova_e:
                    logger.debug(
                        "Download direto com URL renovada também "
                        f"falhou (tier {_fmt}): {renova_e}"
                    )
                    return False

            try:
                fresh_track_dict = (
                    track_url_dict
                    if _reaproveitou_inicial
                    else await get_fresh_url(force_segments=False)
                )

                if fresh_track_dict.get("sample") is True:
                    ui.skip(
                        f"Faixa [{track_no}] - {track_title} (URL retornada e apenas amostra)"
                    )
                    create_missing_placeholder(
                        track_metadata,
                        root_dir,
                        "URL retornada é apenas amostra",
                        total_discs,
                    )
                    _registrar_resultado("skipped")
                    return False

                if "url" not in fresh_track_dict and "url_template" in fresh_track_dict:
                    _stream_entregue = await _baixar_segmentado(fresh_track_dict)
                    success = True
                    final_fmt = attempt_fmt
                    break

                if "url" in fresh_track_dict:
                    try:
                        _holder, _fonte = _fonte_url_fresca(fresh_track_dict)
                        await tqdm_download(
                            _fonte,
                            filename,
                            desc,
                            is_parallel=is_parallel,
                            session=self.http_session,
                            position_pool=position_pool,
                            parts=download_parts_efetivo(
                                getattr(self.settings, "download_parts", 1),
                                getattr(self.settings, "max_workers", 1),
                            ),
                            progress_bar=getattr(self.settings, "progress_bar", True),
                            retries=getattr(self.settings, "retries", 5),
                        )
                        success = True
                        final_fmt = attempt_fmt
                        _stream_entregue = _holder["dict"]
                        break
                    except _PermanentDownloadError as e:
                        if abort_event.is_set():
                            return False
                        if _reaproveitou_inicial:
                            # 403 da CDN também é URL sondada expirada:
                            # renova uma vez antes de classificar a faixa
                            # como indisponível (senão o álbum fechava
                            # "completo" sem ela). Permanente na URL nova
                            # continua pulando, como antes.
                            try:
                                _renovado = await _renovar_e_baixar()
                            except _PermanentDownloadError as _perm:
                                ui.warn(f"Faixa indisponivel, pulando: {_perm}")
                                _anotar_motivo(_perm)
                                _registrar_resultado("skipped")
                                return False
                            except LocalDownloadIOError as _local:
                                ui.error(
                                    "Falha local de disco ao baixar a faixa "
                                    f"[{track_no}]: {_local} "
                                    f"(errno={_local.errno})"
                                )
                                _anotar_motivo(_local)
                                return False
                            if _renovado:
                                success = True
                                final_fmt = attempt_fmt
                                _stream_entregue = _renovado
                                break
                        ui.warn(f"Faixa indisponivel, pulando: {e}")
                        _anotar_motivo(e)
                        _registrar_resultado("skipped")
                        return False
                    except LocalDownloadIOError as e:
                        ui.error(
                            f"Falha local de disco ao baixar a faixa [{track_no}]: "
                            f"{e} (errno={e.errno})"
                        )
                        _anotar_motivo(e)
                        return False
                    except Exception as e:
                        # [FIX] Antes este bloco so' avisava sobre "bloqueio Akamai"
                        # e tentava o caminho segmentado; agora tambem loga o
                        # motivo real da primeira falha, pra facilitar debug.
                        if abort_event.is_set():
                            return False
                        logger.debug(
                            f"Falha no download direto (tier {attempt_fmt}): {e}"
                        )
                        if _reaproveitou_inicial:
                            # A URL reaproveitada pode ter expirado entre a
                            # sonda e o download: renova UMA vez e tenta o
                            # direto de novo antes do segmentado.
                            try:
                                _renovado = await _renovar_e_baixar()
                            except _PermanentDownloadError as _perm:
                                if abort_event.is_set():
                                    return False
                                ui.warn(f"Faixa indisponivel, pulando: {_perm}")
                                _anotar_motivo(_perm)
                                _registrar_resultado("skipped")
                                return False
                            except LocalDownloadIOError as _local:
                                ui.error(
                                    "Falha local de disco ao baixar a faixa "
                                    f"[{track_no}]: {_local} "
                                    f"(errno={_local.errno})"
                                )
                                _anotar_motivo(_local)
                                return False
                            if _renovado:
                                success = True
                                final_fmt = attempt_fmt
                                _stream_entregue = _renovado
                                break
                        if handoff is not None:
                            handoff.report_throttle(
                                "falha de rede ou bloqueio do servidor"
                            )
                        ui.warn(
                            f"Download direto falhou ({_motivo_curto_da_falha(e)}). "
                            "Tentando o modo segmentado..."
                        )
                        fresh_track_dict = await get_fresh_url(force_segments=True)

                        if "url_template" in fresh_track_dict:
                            try:
                                _stream_entregue = await _baixar_segmentado(
                                    fresh_track_dict
                                )
                                success = True
                                final_fmt = attempt_fmt
                                break
                            except LocalDownloadIOError as seg_e:
                                ui.error(
                                    "Falha local de disco no download segmentado "
                                    f"da faixa [{track_no}]: {seg_e} "
                                    f"(errno={seg_e.errno})"
                                )
                                _anotar_motivo(seg_e)
                                return False
                            except Exception as seg_e:
                                # [FIX] Antes esse erro era engolido em silencio pelo
                                # "except Exception: pass" la embaixo -- agora e'
                                # sempre reportado ao usuario, com o motivo real.
                                logger.debug(
                                    f"Download segmentado falhou (tier {attempt_fmt}): {seg_e}"
                                )
                                ui.error(
                                    "Download segmentado falhou no tier "
                                    f"{TIER_NAMES.get(attempt_fmt, attempt_fmt)}: {seg_e}"
                                )
                                _anotar_motivo(seg_e)
                                _motivo_tier_anterior.append(seg_e)
                                continue
                        else:
                            ui.error(
                                "Nenhum formato valido retornado pelo servidor "
                                f"para o tier {TIER_NAMES.get(attempt_fmt, attempt_fmt)}."
                            )
                            _motivo_tier_anterior.append(
                                "servidor sem formato válido neste tier"
                            )
                            continue

            except LocalDownloadIOError as e:
                ui.error(
                    f"Falha local de disco ao preparar a faixa [{track_no}]: "
                    f"{e} (errno={e.errno})"
                )
                _anotar_motivo(e)
                return False
            except _PermanentDownloadError as e:
                if abort_event.is_set():
                    return False
                ui.warn(f"Faixa indisponível, pulando: {e}")
                _anotar_motivo(e)
                _registrar_resultado("skipped")
                return False
            except Exception as e:
                # [FIX] Agora reporta o motivo em vez de "pass" silencioso, para
                # que falhas ao obter a URL fresca (get_fresh_url) do tier atual
                # fiquem visiveis antes de tentar o proximo tier.
                logger.debug(f"Falha ao processar tier {attempt_fmt}: {e}")
                ui.warn(
                    f"Falha no tier {TIER_NAMES.get(attempt_fmt, attempt_fmt)}: {e}"
                )
                _anotar_motivo(e)
                _motivo_tier_anterior.append(e)
                continue

        if not success and not abort_event.is_set():
            ui.error(
                f"FAIXA [{track_no}] DESCARTADA DEFINITIVAMENTE APOS TODAS AS TENTATIVAS."
            )
            ui.skip("Pulando para a proxima faixa...")
            return False

        if abort_event.is_set():
            return False

        # Fim do estágio de rede: libera a vaga de download (a próxima faixa já
        # começa) e entra na fila do pós-processamento (tags, letras, verificação).
        if handoff is not None:
            await handoff.downloaded()

        is_mp3 = True if final_fmt == 5 else False
        extension = ".mp3" if is_mp3 else ".flac"
        if os.path.splitext(final_file)[1].lower() != extension:
            # Fallback entregou outro formato: destino definitivo
            # só agora, com a extensão entregue, livre/reservado e
            # sem sobrescrever homônima ocupada.
            from qobuz_dl.auxiliares.plataforma import ajustar_nome_faixa

            _base_ent, _ext_ent = os.path.splitext(final_file)
            _cands_ent = []
            for _sufixo in ["", f" [{track_id_str}]"] + [
                f" [{track_id_str}] ({_n})" for _n in range(2, 12)
            ]:
                try:
                    _cands_ent.append(
                        ajustar_nome_faixa(
                            root_dir,
                            os.path.relpath(
                                f"{_base_ent}{_sufixo}{extension}", root_dir
                            ),
                            track_id=track_id_str,
                        )
                    )
                except ValueError:
                    continue
            if _cands_ent:
                final_file, _estado_ent = await rodar(
                    "scan",
                    resolve_output_path,
                    _cands_ent,
                    track_id_str,
                    _claimed,
                )
                if _estado_ent == STATE_EXISTING and not _forcar_download:
                    # Cópia existente da mesma faixa: sem
                    # sobrescrita explícita, reaproveita (verifica
                    # conforme config) e descarta o temporário.
                    _ok_ent: Any = True
                    if getattr(self.settings, "verify_after_download", False):
                        _ok_ent, _msg_ent = await loop.run_in_executor(
                            heavy_executor(getattr(self.settings, "max_workers", 1)),
                            lambda: verify_audio_integrity(final_file),
                        )
                    if _ok_ent is not False:
                        try:
                            await rodar("escrita", remove_com_retry, filename)
                        except OSError:
                            pass
                        await _existente_resultado(
                            final_file,
                            embed_cover_path=embed_cover_path,
                            cover_source=cover_source,
                            cover_task=cover_task,
                            letras_out=letras_out,
                            is_parallel=is_parallel,
                            is_track=is_track,
                        )
                        return True
                    # Cópia corrompida: isola e publica a reposição
                    # já baixada no mesmo caminho.
                    try:
                        await rodar(
                            "escrita",
                            replace_atomic,
                            final_file,
                            f"{final_file}.corrupt",
                        )
                    except OSError as e:
                        logger.debug("Isolar cópia corrompida falhou: %s", e)

        tag_function = metadata.tag_mp3 if is_mp3 else metadata.tag_flac
        # Faixa avulsa/playlist: busca a lista de faixas do álbum para a
        # numeração contínua (1..N) das tags em álbuns com vários discos.
        tag_track_metadata, tag_album_metadata = await lista_task
        mb_ids = await mb_task if mb_task is not None else None
        # So' passa o argumento quando há IDs confirmados: sem --musicbrainz a
        # chamada continua idêntica à de antes.
        _mb_kwargs = {"musicbrainz_ids": mb_ids} if mb_ids else {}
        # Qualidade real e snapshot do MESMO parse das tags: o probe
        # final abaixo só roda se ela vier desconhecida.
        _resultado_tags: dict = {}
        if cover_task is not None:
            # Capa buscada em paralelo com o áudio: só aqui, antes das
            # tags, ela precisa estar pronta. Falha da capa não derruba
            # a faixa baixada: segue sem capa nova, com aviso conciso.
            try:
                cover_source = await cover_task
            except Exception as _erro_capa:
                logger.debug("Busca de capa em paralelo falhou", exc_info=True)
                ui.warn(
                    f"Capa não obtida ({_motivo_curto_da_falha(_erro_capa)}); seguindo sem capa nova"
                )
                cover_source = None
        events.fase(
            root_dir,
            track_no,
            track_metadata.get("id") or "",
            _get_title(track_metadata),
            fase="tags",
        )
        try:
            await loop.run_in_executor(
                heavy_executor(getattr(self.settings, "max_workers", 1)),
                lambda: tag_function(
                    filename,
                    root_dir,
                    final_file,
                    tag_track_metadata,
                    tag_album_metadata,
                    is_track,
                    self.embed_art,
                    settings=self.settings,
                    embed_cover_path=embed_cover_path,
                    cover_source=cover_source,
                    resultado_out=_resultado_tags,
                    **_mb_kwargs,
                ),
            )
        except Exception as e:
            ui.error(f"Erro ao aplicar tags: {e}")
            _anotar_motivo(f"erro ao aplicar tags: {e}")
            logger.debug("Falha ao aplicar tags", exc_info=True)
            return False

        if (
            getattr(self, "fetch_lyrics", False)
            and hasattr(self, "lyrics_engine")
            and not abort_event.is_set()
        ):
            album_artist = _safe_get(track_metadata, "album", "artist", "name")
            performer_name = _safe_get(
                track_metadata, "performer", "name"
            ) or _safe_get(track_metadata, "artist", "name", default="Unknown")
            search_artist = (
                performer_name
                if album_artist in [None, "Various Artists"]
                else album_artist
            )
            search_album = _safe_get(track_metadata, "album", "title", default="")

            # Buscado em paralelo junto do download (ver letras_task; a
            # condição acima é a mesma que criou a tarefa).
            assert letras_task is not None
            (
                qobuz_lyrics_response,
                qobuz_translation_response,
                translation_lang,
            ) = await letras_task

            # Captura da pré-busca lançada junto do áudio. Se ela ainda
            # estiver rodando (letra mais lenta que o download), a
            # espera no pós é vigiada: linha transitória única com
            # motivo, some ao terminar -- nunca demora muda.
            captura_prefetch = None
            if prefetch_letra_task is not None:
                if prefetch_letra_task.done():
                    captura_prefetch = prefetch_letra_task.result()
                else:
                    async with vigiar_async(
                        "buscando letra", item=track_title, motivo="aguardando"
                    ):
                        captura_prefetch = await prefetch_letra_task

            translation_note = None
            if (
                translation_lang
                and not qobuz_translation_response
                and isinstance(qobuz_lyrics_response, dict)
            ):
                original_block = qobuz_lyrics_response.get("original")
                original_lang = (
                    original_block.get("lang")
                    if isinstance(original_block, dict)
                    else None
                )
                if original_lang:
                    if original_lang.lower() == translation_lang.lower():
                        translation_note = (
                            f"já em {translation_lang.upper()}, sem tradução"
                        )
                    else:
                        translation_note = (
                            f"sem tradução em {translation_lang.upper()} no Qobuz"
                        )

            def _inject_lyrics_and_print() -> Any:
                """Inject lyrics into audio file and print status.

                A busca de letras e' rede com esperas (cooldown de 429). Ela
                NAO roda mais dentro do `print_lock`: segurar o lock durante a
                rede travava as outras faixas e o proprio loop (que imprime
                pelo mesmo lock). O motor guarda as linhas da faixa e as
                escreve juntas no fim; cada fonte tem um orcamento de espera
                e e' pulada se passar dele.
                """
                if getattr(self.settings, "lyrics_destino_nenhum", False):
                    # Embutida e arquivo desligados: nenhum destino,
                    # nenhuma busca (e nada existente é apagado).
                    return {
                        "success": False,
                        "source": None,
                        "language": None,
                        "synchronized": False,
                        "bilingual": False,
                        "translation_kind": "",
                        "embedded": False,
                        "saved_external": False,
                        "saved_ttml": False,
                        "embedded_lrc": False,
                        "embedded_ttml": False,
                        "lyrics_format": getattr(self.settings, "lyrics_format", "lrc"),
                        "lyrics_location": getattr(
                            self.settings, "lyrics_location", "embutida"
                        ),
                        "translation_field": None,
                        "error": None,
                    }
                try:
                    self.settings.only_synced_lyrics = True
                except Exception:
                    pass
                if captura_prefetch is not None:
                    # Entrega da pré-busca: grava e imprime as linhas de
                    # sempre, sem repetir a rede da cascata.
                    resultado_letras = self.lyrics_engine.entregar_letra_prefetch(
                        captura_prefetch,
                        file_path=final_file,
                        buffer_output=bool(is_parallel),
                    )
                else:
                    with vigiar(
                        "buscando letra", item=track_title, motivo="aguardando"
                    ):
                        resultado_letras = self.lyrics_engine.fetch_and_inject(
                            file_path=final_file,
                            artist=search_artist,
                            track=track_title,
                            album=search_album,
                            lyrics_format=getattr(
                                self.settings, "lyrics_format", "lrc"
                            ),
                            lyrics_location=getattr(
                                self.settings, "lyrics_location", "embutida"
                            ),
                            qobuz_lyrics_response=qobuz_lyrics_response,
                            qobuz_translation_response=qobuz_translation_response,
                            track_number=track_no,
                            isrc=track_metadata.get("isrc"),
                            upc=_safe_get(track_metadata, "album", "upc"),
                            duration=track_metadata.get("duration"),
                            video_id=(
                                track_metadata.get("youtube_video_id")
                                or track_metadata.get("video_id")
                            ),
                            buffer_output=bool(is_parallel),
                            network_budget=LYRICS_NETWORK_BUDGET,
                        )
                if resultado_letras.get("success"):
                    # Padrão Neutron também na candidata do download:
                    # sem word-sync explícito, marcas por palavra/letra
                    # saem e fica LRC por linha, original/tradução no
                    # mesmo timestamp (conversão local idempotente).
                    from qobuz_dl.letras.conversao_lrc import (
                        converter_letra_existente,
                    )

                    converter_letra_existente(
                        final_file,
                        formato=str(
                            getattr(self.settings, "lyrics_format", "lrc") or "lrc"
                        ),
                        local=str(
                            getattr(self.settings, "lyrics_location", "embutida")
                            or "embutida"
                        ),
                        word_sync=str(getattr(self.settings, "lyrics_word_sync", False))
                        .strip()
                        .lower()
                        in ("true", "1", "yes", "on", "sim")
                        if isinstance(
                            getattr(self.settings, "lyrics_word_sync", False), str
                        )
                        else bool(getattr(self.settings, "lyrics_word_sync", False)),
                        idioma_alvo=str(
                            getattr(self.settings, "lyrics_translation_lang", "pt-BR")
                            or ""
                        ),
                        only_synced=True,  # regra absoluta: plain nunca entra
                        layout=str(
                            getattr(
                                self.settings,
                                "lyrics_translation_layout",
                                "juntas",
                            )
                            or "juntas"
                        ),
                        migrar_layout=True,
                    )
                if translation_note and not _barra_desligada(True):
                    # Dentro do print_lock (não reentrante): formata com o
                    # ui e escreve por tqdm.write, como o motor de letras.
                    # Quiet/Atalho: linha intermediária não sai (no Atalho
                    # o resultado é só o resumo total).
                    with print_lock:
                        for linha in ui.tagged_lines(
                            "lyrics_note",
                            ui.tail(
                                f" {ui.tree_last()} Letras: {desc}", translation_note
                            ),
                        ):
                            tqdm.write(linha)
                return resultado_letras

            events.fase(
                root_dir,
                track_no,
                track_metadata.get("id") or "",
                track_title,
                fase="letra",
            )
            resultado_letras = await ui.run_in_executor(
                loop,
                lyrics_executor(getattr(self.settings, "max_workers", 1)),
                _inject_lyrics_and_print,
            )
            # Provedor/sincronia/tradução só quando o resultado chega
            # (nunca antes) e num evento só: a tela escalonada é
            # `LRCRED - sincronizada`, não fonte e depois sincronia
            # em telas separadas. Sem letra: `Sem letra`, sem provedor.
            events.fase(
                root_dir,
                track_no,
                track_metadata.get("id") or "",
                track_title,
                fase="letra",
                **_resultado_letra_evento(resultado_letras),
            )
            if letras_out is not None:
                letras_out.update(
                    _build_letras_report(
                        resultado_letras, translation_lang, qobuz_translation_response
                    )
                )

        # Qualidade real do parse das tags (a letra injetada depois
        # não muda bits/taxa/bitrate): probe final só se desconhecida.
        # Quando roda, vai junto da verificação; se ela reprovar, o
        # probe é descartado.
        _qualidade_tags = _resultado_tags.get("qualidade")
        _probe_task: asyncio.Task
        if isinstance(_qualidade_tags, QualidadeReal) and _qualidade_tags.conhecida:
            _probe_task = asyncio.ensure_future(
                asyncio.sleep(0, result=_qualidade_tags)
            )
        else:
            _probe_task = asyncio.ensure_future(
                rodar("scan", qualidade_do_arquivo, final_file)
            )
        if (
            getattr(self.settings, "verify_after_download", False)
            and not abort_event.is_set()
        ):

            def _run_verify() -> Any:
                """Run post-download audio integrity verification."""
                return verify_audio_integrity(final_file)

            ok, verify_message = await loop.run_in_executor(
                heavy_executor(getattr(self.settings, "max_workers", 1)), _run_verify
            )
            if ok is False:
                # ui.warn (não tqdm.write): respeita quiet/Atalho -- no
                # Atalho a falha entra no resumo, não como linha solta.
                ui.warn(
                    f"Verificação de integridade falhou para "
                    f"{os.path.basename(final_file)}: {verify_message}"
                )
                logger.debug(f"Falha de integridade em {final_file}: {verify_message}")
                corrupt_path = f"{final_file}.corrupt"
                remaining_path = corrupt_path
                # O probe de qualidade roda em thread e pode estar com o
                # arquivo aberto: no Windows o replace falharia com
                # WinError 32 e o .corrupt nunca nasceria. Cancelar não
                # fecha o arquivo da thread; espera ela terminar de ler.
                with contextlib.suppress(Exception):
                    await _probe_task
                try:
                    replace_atomic(final_file, corrupt_path)
                    ui.warn(
                        f"Arquivo inválido preservado para diagnóstico como "
                        f"{os.path.basename(corrupt_path)}"
                    )
                except OSError as e:
                    logger.debug(
                        "Não foi possível isolar o arquivo corrompido %s: %s. "
                        "Tentando removê-lo.",
                        final_file,
                        e,
                    )
                    try:
                        remove_com_retry(final_file)
                        remaining_path = ""
                    except OSError as remove_error:
                        remaining_path = final_file
                        logger.error(
                            "Arquivo inválido ainda permanece em %s: %s",
                            final_file,
                            remove_error,
                        )
                emit_progress_json(
                    self.settings,
                    "faixa_falhou",
                    track_id=self.item_id,
                    caminho=remaining_path or None,
                    erro=verify_message,
                )
                return False
            if ok is None:
                ui.warn(f"Integridade do áudio não verificada: {verify_message}")

        # Qualidade REAL entregue: probe do arquivo final; sem probe,
        # o stream que entregou (fallback incluído); sem nenhum dos
        # dois, só o formato do tier entregue -- nunca o pedido.
        _sondada_final = await _probe_task
        if _sondada_final is not None and _sondada_final.conhecida:
            _qualidade_final = _sondada_final
        elif _stream_entregue is not None:
            _qualidade_final = qualidade_de_stream(_stream_entregue, final_fmt)
        elif formato_reaproveitado is not None:
            _qualidade_final = qualidade_de_stream(track_url_dict, final_fmt)
        else:
            _qualidade_final = QualidadeReal(
                formato="MP3" if final_fmt == 5 else "FLAC"
            )
        _tier_entregue_final = tier_da_qualidade(_qualidade_final) or final_fmt
        _fallback_final = int(final_fmt) < int(self.quality)

        # Nome do arquivo com placeholder de qualidade: se o real
        # (fallback/probe) difere do stream usado no nome, corrige o
        # nome sem sobrescrever destino existente.
        if not candidate_stems and _qualidade_final.conhecida:
            _attr_real = dict(filename_attr)
            _attr_real.update(valores_template_faixa(_qualidade_final))
            try:
                _novo_nome = os.path.basename(_formatar_nome_faixa(_attr_real))
            except Exception:
                _novo_nome = ""
            from qobuz_dl.auxiliares.plataforma import ajustar_nome_faixa

            try:
                _novo_arquivo = ajustar_nome_faixa(
                    os.path.dirname(final_file),
                    _novo_nome + extension,
                    track_id=str(track_metadata.get("id") or ""),
                )
            except ValueError:
                # Áudio já gravado: nome corrigido que não cabe não
                # transforma sucesso em falha; mantém o nome atual.
                _novo_arquivo = final_file
            if _novo_nome and os.path.abspath(_novo_arquivo) != os.path.abspath(
                final_file
            ):
                try:
                    renomeou = await rodar(
                        "escrita",
                        _renomear_sem_sobrescrever,
                        final_file,
                        _novo_arquivo,
                    )
                    if renomeou:
                        final_file = _novo_arquivo
                    else:
                        ui.warn(
                            "Nome corrigido pela qualidade real já existe e não "
                            f"foi sobrescrito: {os.path.basename(_novo_arquivo)}"
                        )
                except OSError as e:
                    logger.debug(f"Renomear pela qualidade real falhou: {e}")

        delay_time = getattr(self.settings, "delay", 0)
        if delay_time == 0 and "--delay" in sys.argv:
            try:
                delay_time = float(sys.argv[sys.argv.index("--delay") + 1])
            except (ValueError, IndexError) as e:
                logger.debug(f"--delay com valor invalido, ignorando: {e}")

        if delay_time > 0 and not abort_event.is_set():
            ui.step(f"Aguardando {delay_time} segundos para evitar rate limiting...")
            async with vigiar_async(
                "pausa entre faixas",
                motivo="pausa",
                espera_conhecida=float(delay_time),
            ) as espera_demora:
                await vigia_padrao().dormir_async(float(delay_time), espera_demora)

        if (
            _existente_outro_formato
            and os.path.abspath(_existente_outro_formato) != os.path.abspath(final_file)
            and os.path.isfile(_existente_outro_formato)
        ):
            # Force sobrescreve sem duplicar: a cópia antiga (outro
            # formato/nome, mesma faixa) só sai após o sucesso.
            try:
                await rodar("escrita", remove_com_retry, _existente_outro_formato)
            except OSError as e:
                logger.debug("Remover cópia antiga no force falhou: %s", e)
                ui.warn(
                    "Cópia antiga da faixa não pôde ser removida: "
                    f"{os.path.basename(_existente_outro_formato)}"
                )
        self.last_downloaded_file = final_file
        # Auditoria final da faixa baixada: erro de letra/capa ou
        # tags/COMMENT/ordenação faltando é parcial honesto, nunca
        # "Concluído" completo. Ausência de letra provada na cascata
        # (sem erro/limite) não é incompletude.
        _res_letra = locals().get("resultado_letras")
        _res_letra = _res_letra if isinstance(_res_letra, dict) else {}
        _ausencia_letra = bool(
            _res_letra
            and not _res_letra.get("success")
            and not _res_letra.get("incompleto")
            and not _res_letra.get("parcial")
            and not _res_letra.get("error")
        )
        _faltando_final = [
            parte
            for parte in await self._auditar_existente(
                final_file,
                track_metadata.get("id"),
                letra_ausencia_provada=_ausencia_letra,
            )
            if parte in ("letras", "capa")
        ]
        if (
            (
                _res_letra.get("incompleto")
                or _res_letra.get("parcial")
                or _res_letra.get("error")
            )
            and not _res_letra.get("success")
            and "letras" not in _faltando_final
        ):
            _faltando_final.insert(0, "letras")
        emit_progress_json(
            self.settings,
            "faixa_parcial" if _faltando_final else "faixa_concluida",
            track_id=self.item_id,
            titulo=_get_title(track_metadata),
            caminho=final_file,
            qualidade=rotulo_resumo(_qualidade_final),
            parcial=bool(_faltando_final),
            motivo=motivo_incompletudes(_faltando_final) or None,
            bytes=await rodar(
                "scan",
                lambda: (
                    os.path.getsize(final_file) if os.path.isfile(final_file) else None
                ),
            ),
        )
        if _faltando_final:
            _anotar_motivo(motivo_incompletudes(_faltando_final))
            _registrar_resultado(
                "partial",
                final_file,
                qualidade_real=_qualidade_final,
                tier_entregue=_tier_entregue_final,
                fallback=_fallback_final,
                incompletudes=_faltando_final,
            )
            return True
        _registrar_resultado(
            "downloaded",
            final_file,
            qualidade_real=_qualidade_final,
            tier_entregue=_tier_entregue_final,
            fallback=_fallback_final,
        )
        return True

    @staticmethod
    def _get_filename_attr(
        track_artist: Any,
        track_metadata: dict,
        album_metadata: dict,
        stream: Any = None,
        tier: Any = None,
    ) -> dict[str, Any]:
        """Atributos do nome da faixa; qualidade pela real dela.

        Com ``stream`` (resposta do get_track_url desta faixa), os
        placeholders de qualidade são do stream entregue -- não do
        máximo do catálogo (``maximum_*``), que prometia 24/192 numa
        faixa baixada em CD. Sem stream (validação de template),
        saem vazios: nome nenhum é montado a partir daí.
        """
        album_artist_raw = get_album_artist(album_metadata)
        album_artist_str = (
            _flatten_artists(album_artist_raw) if album_artist_raw else track_artist
        )
        _valores_q = valores_template_faixa(
            qualidade_de_stream(stream, tier) if stream is not None else None
        )
        # Marcador único: título da API com 🅴/[E] não duplica com o
        # {explicit} do template, e faixa limpa não mantém o símbolo.
        # track_title já leva o 🅴 (playlist usa {track_title});
        # track_title_base é a base limpa p/ "{track_title_base}
        # {explicit}" somar exatamente um.
        _explicita = bool(track_metadata.get("parental_warning"))
        _titulo_faixa = titulo_versao_canonico(
            track_metadata.get("title"),
            track_metadata.get("version"),
            _explicita,
        )
        _titulo_album = titulo_versao_canonico(
            album_metadata.get("title"), album_metadata.get("version"), False
        )

        return {
            "artist": track_artist,
            "albumartist": album_artist_str,
            "tracktitle": _titulo_faixa,
            "album_title": _titulo_album,
            "album_title_base": sem_marcadores(album_metadata.get("title")),
            "album_artist": album_artist_str,
            "track_id": track_metadata.get("id"),
            "track_artist": track_artist,
            "track_composer": _safe_get(track_metadata, "composer", "name"),
            "track_number": f"{track_metadata.get('track_number', 0):02}",
            "isrc": track_metadata.get("isrc"),
            "bit_depth": _valores_q["bit_depth"],
            "sampling_rate": _valores_q["sampling_rate"],
            "quality_tag": _valores_q["quality_tag"],
            "format": _valores_q["format"],
            "quality": _valores_q["quality"],
            "track_title": _titulo_faixa,
            # Base/versão separadas sem duplicar sufixo explícito:
            # padrão "({version})" rende uma vez (Live Forever +
            # Live mantém; Song (Live) + Live não duplica) e
            # custom sem {version} sai como escrito.
            "track_title_base": separar_versao_titulo(
                track_metadata.get("title"), track_metadata.get("version")
            )[0],
            "version": separar_versao_titulo(
                track_metadata.get("title"), track_metadata.get("version")
            )[1],
            "year": track_metadata.get("release_date_original", "").split("-")[0],
            "disc_number": f"{track_metadata.get('media_number'):02}",
            "release_date": track_metadata.get("release_date_original"),
            "ExplicitFlag": marcador_explicito(track_metadata.get("parental_warning")),
            "explicit": marcador_explicito(track_metadata.get("parental_warning")),
        }

    @staticmethod
    def _get_track_attr(
        meta: Any,
        track_title: Any,
        bit_depth: Any,
        sampling_rate: Any,
        file_format: Any,
    ) -> dict[str, Any]:
        """Get a track attribute with fallback chain."""
        album_meta = meta.get("album", {})

        album_artist_raw = get_album_artist(album_meta)
        album_artist_str = (
            _flatten_artists(album_artist_raw)
            if album_artist_raw
            else _safe_get(meta, "performer", "name")
        )

        # Classificação unificada (mesma usada no nome da pasta e na busca/
        # TUI -- ver classify_release_type em utils.py), calculada uma vez
        # e reaproveitada tanto em "release_type" quanto em "media_type".
        #
        # BUGFIX: "media_type" usava meta.get("product_type", "").capitalize()
        # -- o valor CRU da API, sem passar pela correção. Isso podia fazer
        # o mesmo relatório mostrar "media_type": "Single" e "release_type":
        # "Ep" pro MESMO álbum (ex.: um lançamento de 5 faixas que a
        # gravadora rotulou errado como "Single" na API), porque só um dos
        # dois campos usava a heurística de correção. Agora os dois vêm do
        # mesmo cálculo. Ver tests/regression/test_release_type.py.
        _tipo_lancamento = format_release_type(
            album_meta.get("release_type"),
            track_count=meta.get("track_count", ""),
            title=_get_title(album_meta),
            version=album_meta.get("version"),
            duration_seconds=album_meta.get("duration"),
        )

        return {
            "album": _get_title(album_meta),
            "artist": album_artist_str,
            "tracktitle": track_title,
            "track_title": track_title,
            "track_title_base": meta.get("title", ""),
            "album_id": meta.get("id", ""),
            "album_url": meta.get("url", ""),
            "album_title": _get_title(album_meta),
            "album_title_base": album_meta.get("title", ""),
            "album_artist": album_artist_str,
            "album_genre": meta.get("genre", {}).get("name", ""),
            "album_composer": meta.get("composer", {}).get("name", ""),
            "label": re.sub(
                r"\s*[\;\/]\s*|\s+\-\s+",
                " / ",
                " ".join(meta.get("label", {}).get("name", "").split()),
            ).strip(),
            "copyright": meta.get("copyright", ""),
            "upc": meta.get("upc", ""),
            "barcode": meta.get("upc", ""),
            "release_date": meta.get("release_date_original", ""),
            "year": meta.get("release_date_original", "").split("-")[0],
            "media_type": _tipo_lancamento,
            "format": file_format,
            "bit_depth": bit_depth,
            "sampling_rate": sampling_rate,
            "quality_tag": _quality_tag(file_format, bit_depth, sampling_rate),
            "quality": tier_da_qualidade(
                qualidade_de_registro(file_format, bit_depth, sampling_rate)
            )
            or "",
            "album_version": meta.get("version", ""),
            "version_tag": f" - {meta.get('version')}" if meta.get("version") else "",
            "disc_count": meta.get("media_count", ""),
            "track_count": meta.get("track_count", ""),
            "ExplicitFlag": marcador_explicito(album_meta.get("parental_warning")),
            "explicit": marcador_explicito(album_meta.get("parental_warning")),
            "release_type": _tipo_lancamento,
        }

    @staticmethod
    def _get_album_attr(
        meta: Any,
        album_title: Any,
        file_format: Any,
        bit_depth: Any,
        sampling_rate: Any,
    ) -> dict[str, Any]:
        """Get an album attribute with fallback chain."""

        album_artist_raw = get_album_artist(meta)
        album_artist_str = _flatten_artists(album_artist_raw)

        # Mesma correção do bloco de _get_track_attr acima: "media_type" e
        # "release_type" vêm do MESMO cálculo classificado, em vez de
        # "media_type" usar o product_type cru da API sem correção.
        _tipo_lancamento = format_release_type(
            meta.get("release_type"),
            track_count=meta.get("track_count"),
            title=album_title,
            version=meta.get("version"),
            duration_seconds=meta.get("duration"),
        )

        return {
            # {artist} da pasta = 1º artista principal da lista
            # estruturada, igual a {album_artist}; o artist.name cru
            # da API pode vir unido ("Artista A, Artista B").
            "artist": album_artist_str or meta.get("artist", {}).get("name", ""),
            "album": album_title,
            "album_id": meta.get("id", ""),
            "album_url": meta.get("url", ""),
            "album_title": album_title,
            "album_title_base": meta.get("title", ""),
            "album_artist": album_artist_str,
            "album_genre": meta.get("genre", {}).get("name", ""),
            "album_composer": meta.get("composer", {}).get("name", ""),
            "label": re.sub(
                r"\s*[\;\/]\s*|\s+\-\s+",
                " / ",
                " ".join(meta.get("label", {}).get("name", "").split()),
            ).strip(),
            "copyright": meta.get("copyright", ""),
            "upc": meta.get("upc", ""),
            "barcode": meta.get("upc", ""),
            "release_date": meta.get("release_date_original", ""),
            "year": meta.get("release_date_original", "").split("-")[0],
            "media_type": _tipo_lancamento,
            "format": file_format,
            "bit_depth": bit_depth,
            "sampling_rate": sampling_rate,
            "quality_tag": _quality_tag(file_format, bit_depth, sampling_rate),
            "quality": tier_da_qualidade(
                qualidade_de_registro(file_format, bit_depth, sampling_rate)
            )
            or "",
            "album_version": meta.get("version", ""),
            "version_tag": f" - {meta.get('version')}" if meta.get("version") else "",
            "disc_count": meta.get("media_count", 1),
            "track_count": meta.get("track_count", 1),
            "ExplicitFlag": marcador_explicito(meta.get("parental_warning")),
            "explicit": marcador_explicito(meta.get("parental_warning")),
            "release_type": _tipo_lancamento,
        }

    async def _get_format(
        self, item_dict: Any, is_track_id: bool = False, track_url_dict: Any = None
    ) -> Any:
        """Formato/quality_met e ESTIMATIVA de bits/taxa.

        Álbum: sonda a faixa de maior qualidade do catálogo só para
        ``quality_met`` (restrição), formato provável e estimativa
        de espaço. Isso NÃO é a qualidade do álbum (misto!) -- quem
        apresenta usa o agregado do catálogo rotulado e, no fim, o
        agregado real. Faixa avulsa: stream da própria faixa.
        """
        if not is_track_id:
            if "tracks" not in item_dict or not item_dict["tracks"].get("items"):
                raise NonStreamable(
                    "Este lancamento nao tem faixas disponiveis (possivelmente "
                    "bloqueado por região ou removido)"
                )

        track_dict = (
            item_dict
            if is_track_id
            else _faixa_de_maior_qualidade(item_dict["tracks"]["items"])
        )
        quality_met = True

        try:
            new_track_dict = (
                await self.client.get_track_url(track_dict["id"], fmt_id=self.quality)
                if not track_url_dict
                else track_url_dict
            )

            if not new_track_dict:
                raise KeyError("Nenhuma URL retornada pela API")

            if not is_track_id and not track_url_dict:
                # Guarda o stream sondado: quando essa faixa for baixar,
                # ela reaproveita esta resposta em vez de pedir outra URL
                # igual à API (antes: sonda + faixa + URL fresca = 3
                # chamadas para a mesma faixa no mesmo tier).
                self._stream_sondado = (str(track_dict.get("id")), new_track_dict)

            restrictions = new_track_dict.get("restrictions")
            if isinstance(restrictions, list):
                if any(
                    restriction.get("code") == QL_DOWNGRADE
                    for restriction in restrictions
                ):
                    quality_met = False

            actual_format = "MP3" if int(self.quality) == 5 else "FLAC"

            return (
                actual_format,
                quality_met,
                new_track_dict["bit_depth"],
                new_track_dict["sampling_rate"],
            )
        except Exception as e:
            logger.debug(f"Não foi possível determinar o formato real: {e}")
            return ("Unknown", quality_met, None, None)

    def _determine_formats(
        self,
        album_meta: Any,
        album_attr: Any,
        tracks_meta: Any,
        track_attr: Any,
        is_track: Any,
        file_format: Any,
        settings: QobuzDLSettings,
    ) -> None:
        """Determine folder and track filename formats."""
        format_combinations = [
            (
                self._original_folder_format,
                self._original_track_format,
                self._original_multiple_disc_track_format,
            ),
            (
                settings.fallback_folder_format,
                self._original_track_format,
                self._original_multiple_disc_track_format,
            ),
            (
                settings.fallback_folder_format,
                DEFAULT_TRACK,
                DEFAULT_MULTIPLE_DISC_TRACK,
            ),
            (DEFAULT_FOLDER, DEFAULT_TRACK, DEFAULT_MULTIPLE_DISC_TRACK),
        ]

        media_count = album_meta.get("media_count", 1)
        is_multiple = True if media_count > 1 else False
        _extension = ".flac" if file_format.lower() == "flac" else ".mp3"

        legacy_flag = getattr(settings, "legacy_charmap", False)

        for folder_fmt, track_fmt, multi_disc_fmt in format_combinations:
            folder_fmt, track_fmt = _clean_format_str(
                folder_fmt, track_fmt, file_format
            )

            valid_combination = True

            try:
                if is_track:
                    root_dir = process_folder_format_with_subdirs(
                        folder_fmt, track_attr, legacy_charmap=legacy_flag
                    )
                else:
                    root_dir = process_folder_format_with_subdirs(
                        folder_fmt, album_attr, legacy_charmap=legacy_flag
                    )

                for track_metadata in tracks_meta:
                    track_artist = _safe_get(track_metadata, "performer", "name")
                    filename_attr = self._get_filename_attr(
                        track_artist, track_metadata, album_meta
                    )

                    if is_multiple and self.settings.multiple_disc_one_dir:
                        _track_path = limpar_nome(
                            multi_disc_fmt.format(**filename_attr),
                            legacy_charmap=legacy_flag,
                        )
                    else:
                        if is_multiple and not self.settings.multiple_disc_one_dir:
                            _mnum = track_metadata["media_number"]
                            disc_dir = pasta_disco(
                                _mnum,
                                prefixo=self.settings.multiple_disc_prefix,
                            )
                            os.path.join(root_dir, disc_dir)

                        _track_path = limpar_nome(
                            track_fmt.format(**filename_attr),
                            legacy_charmap=legacy_flag,
                        )
            except (KeyError, ValueError):
                valid_combination = False
                continue

            if valid_combination:
                self.folder_format = folder_fmt
                self.track_format = track_fmt
                self.settings.multiple_disc_track_format = multi_disc_fmt
                return

        self.folder_format = DEFAULT_FOLDER
        self.track_format = DEFAULT_TRACK

    def _generate_tracklist(
        self,
        meta: Any,
        dirn: Any,
        album_title: Any,
        file_format: Any,
        bit_depth: Any,
        sampling_rate: Any,
        qualidade_rotulo: Any = None,
    ) -> None:
        """Generate a text file listing all tracks in the release.

        A geração mora no núcleo (``ultra_core.auxiliares.tracklist``, lote 4
        da paridade com o tidal-dl-ultra); aqui só o adaptador do meta do
        Qobuz p/ o dict neutro, com os mesmos textos de ausência e a mesma
        sanitização de nome (pathvalidate) de antes.
        """
        if self.no_credits or abort_event.is_set():
            return

        from ultra_core.auxiliares import tracklist as _tracklist

        # Nome do booklet estável (como antes, sem ganhar marcador
        # novo no meio do nome): [E] legado vira 🅴 se já havia
        # marcador e o álbum é explícito; limpo sai sem marcador.
        # O conteúdo (cabeçalho/faixas) leva 🅴 final sempre que
        # explícito -- ver album/faixas abaixo. Mesmo cálculo em
        # _append_lyrics_to_booklet (um lugar só).
        nome_booklet = Download._nome_booklet(
            album_title, bool(meta.get("parental_warning"))
        )
        caminho_booklet = _tracklist.caminho_tracklist(
            dirn, nome_booklet, sanitize_filename
        )
        if os.path.isfile(caminho_booklet):
            return

        ui.step("Gerando Digital Booklet...")

        artist_name = _safe_get(meta, "artist", "name", default="Unknown Artist")
        raw_genre = _safe_get(meta, "genre", "name", default="Unknown Genre")
        genre = (
            metadata.translate_genre(raw_genre)
            if raw_genre != "Unknown Genre"
            else raw_genre
        )
        tracks = meta.get("tracks", {}).get("items", [])
        # Saída nova é sempre 🅴 como último token, nunca [E].
        # Núcleo novo canonicaliza a partir do bool; núcleo do pin
        # formata [E] do bool, então lá o marcador vai no título e
        # o bool desligado. Detecção pelo módulo, clones desencontrados.
        album = {
            "titulo": titulo_com_marcador(
                album_title, bool(meta.get("parental_warning"))
            ),
            "artista": artist_name,
            "compositor": _safe_get(meta, "composer", "name", default="N/A"),
            "rotulo": _safe_get(meta, "label", "name", default="Independent"),
            "genero": genre,
            "data_lancamento": meta.get("release_date_original", "Unknown Date"),
            # Rótulo do agregado do catálogo limitado ao tier (misto
            # agrupado), nunca a maior faixa como o álbum inteiro.
            "qualidade": qualidade_rotulo
            or f"{file_format} ({bit_depth}-Bit / {sampling_rate} kHz)",
            "explicito": bool(meta.get("parental_warning"))
            if hasattr(_tracklist, "titulo_com_marcador_explicito")
            or hasattr(_tracklist, "_titulo_tracklist")
            else False,
            "total_discos": meta.get("media_count") or 1,
            "descricao": meta.get("description"),
            "faixas": [
                {
                    "numero": track.get("track_number", 0),
                    "disco": track.get("media_number", 1),
                    "titulo": titulo_com_marcador(
                        track.get("title", "Unknown Title"),
                        bool(track.get("parental_warning")),
                    ),
                    "explicito": bool(track.get("parental_warning"))
                    if hasattr(_tracklist, "titulo_com_marcador_explicito")
                    or hasattr(_tracklist, "_titulo_tracklist")
                    else False,
                    "duracao": int(track.get("duration", 0)),
                    "creditos": [
                        line.strip()
                        for line in re.split(
                            r"\r?\n|\s+-\s+", str(track.get("performers", ""))
                        )
                        if line.strip()
                    ]
                    if track.get("performers")
                    else [],
                    "artista": _safe_get(
                        track, "performer", "name", default=artist_name
                    ),
                }
                for track in tracks
            ],
        }
        try:
            gerado = _tracklist.gerar_tracklist(
                dirn, album, sanitizar=sanitize_filename
            )
            # O gerador nomeia pelo título (com 🅴); devolve ao nome
            # estável do booklet p/ anexar_letras e a próxima
            # execução acharem o mesmo arquivo.
            if gerado and gerado != caminho_booklet:
                if os.path.isfile(caminho_booklet):
                    os.remove(gerado)
                else:
                    os.replace(gerado, caminho_booklet)
            ui.ok(
                f" {ui.tree_last()} Concluído: Digital Booklet.txt (Credits & Review)"
            )
        except Exception as e:
            ui.error(f"Erro criando booklet: {e}")

    async def _fetch_qobuz_lyrics_json(
        self, track_id: Any, language: Any = None
    ) -> Any:
        """Fetch lyrics JSON from Qobuz API, com dedup neste item.

        Mesma faixa+idioma em voo ou já consultada (inclusive sem
        letra) compartilha a consulta; original e tradução continuam
        chaves distintas, na mesma ordem de sempre.
        """
        cache = getattr(self, "_letras_qobuz_cache", None)
        if cache is None:
            cache = self._letras_qobuz_cache = {}
        chave = (str(track_id), language or None)
        tarefa = cache.get(chave)
        if tarefa is not None and tarefa.get_loop() is not asyncio.get_running_loop():
            # Cache compartilhado entre execuções/loops: tarefa de outro
            # loop não pode ser aguardada aqui; consulta de novo.
            tarefa = None
        if tarefa is None:
            tarefa = asyncio.ensure_future(
                fetch_qobuz_lyrics_json(
                    self.client, self.http_session, track_id, language
                )
            )
            cache[chave] = tarefa
        return await asyncio.shield(tarefa)

    @staticmethod
    def _nome_booklet(album_title: Any, explicito: bool) -> str:
        """Nome-base do booklet: [E] legado vira 🅴 final se explícito."""
        if explicito and tem_marcador(str(album_title)):
            return titulo_com_marcador(album_title, True)
        return sem_marcadores(str(album_title))

    def _append_lyrics_to_booklet(
        self, dirn: Any, album_title: Any, explicito: bool = False
    ) -> None:
        """Append lyrics to digital booklet text file (geração no núcleo)."""
        if abort_event.is_set():
            return

        from ultra_core.auxiliares import tracklist as _tracklist

        try:
            # Mesmo nome-base da geração: procurar pelo título cru
            # (``Álbum [E]``) não achava o booklet novo
            # (``Álbum 🅴 - Tracklist.txt``) e a letra ficava fora.
            # Booklet legado com o nome cru continua achável.
            nome_booklet = Download._nome_booklet(album_title, explicito)
            anexou = _tracklist.anexar_letras(
                dirn, nome_booklet, sanitizar=sanitize_filename
            )
            if not anexou and nome_booklet != str(album_title):
                anexou = _tracklist.anexar_letras(
                    dirn, album_title, sanitizar=sanitize_filename
                )
            if anexou:
                ui.ok("Letras formatadas e anexadas ao Digital Booklet.")
        except Exception as e:
            # Anexar letras ao booklet e' um extra; o booklet em si ja'
            # foi gravado antes disto rodar, entao uma falha aqui nao
            # deve ser tratada como falha do download.
            logger.debug(f"Falha ao anexar letras ao Digital Booklet: {e}")


def _get_description(item: dict, track_title: Any, multiple: Any = None) -> Any:
    """Get album description from metadata."""
    downloading_title = (
        f"{track_title} [{item.get('bit_depth', '')}/{item.get('sampling_rate', '')}]"
    )
    if multiple:
        downloading_title = f"[CD {multiple}] {downloading_title}"
    return downloading_title


async def _tqdm_download_atomic(
    url_or_callable: Any,
    fname: Any,
    track_name: Any,
    *,
    is_parallel: bool = False,
    session: Any = None,
    position_pool: Any = None,
    parts: int = 1,
    progress_bar: bool = True,
    retries: int = 5,
) -> None:
    """Baixa áudio em ``.part`` e promove atomicamente após validar o corpo."""
    if abort_event.is_set():
        return
    started = time.monotonic()
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "audio/webm,audio/ogg,audio/wav,audio/*;q=0.9,*/*;q=0.5",
        "Connection": "keep-alive",
    }
    owns_session = session is None
    timeout_cfg = httpx.Timeout(60.0, connect=10.0)
    http = session or make_client(follow_redirects=True, timeout=timeout_cfg)
    bar = None
    _barra_marcada = False

    if not is_parallel:
        ui.progress(ui.tail(f"Em Progresso: {track_name}", _progress_tail(track_name)))
        bar = tqdm(
            disable=_barra_desligada(progress_bar),
            total=0,
            unit="iB",
            unit_scale=True,
            unit_divisor=1024,
            desc=f"  {RESET}⬇️{RESET}",
            bar_format=(
                "{desc}: {percentage:3.0f}%|{bar}| "
                "{n_fmt}/{total_fmt} [{elapsed}<{remaining}] {postfix}"
            ),
            dynamic_ncols=True,
            leave=False,
        )
        if not _barra_desligada(progress_bar):
            # Barra visível dona da linha: viva/step_inline calam,
            # stall sai no postfix dela.
            definir_barra_ativa(True)
            _barra_marcada = True
    elif position_pool:
        ui.progress(ui.tail(f"Em Progresso: {track_name}", _progress_tail(track_name)))

    barra = _BarraComThrottle(bar) if bar is not None else None

    def on_progress(downloaded: int, total: int | None) -> None:
        vigia.pulso()  # bytes chegando = não está travado (vigia do modo Atalho)
        progresso_bytes.registrar(str(fname), downloaded, total)  # anel do Atalho
        if bar is None or barra is None:
            return
        if total is not None and bar.total != total:
            bar.total = total
        delta = downloaded - barra.efetivo
        if delta > 0:
            barra.somar(delta, forcar=total is not None and downloaded >= total)

    async def _vigiar_barra() -> None:
        while True:
            await asyncio.sleep(1.0)
            if barra is not None:
                barra.atualizar_postfix()

    _tarefa_barra = asyncio.ensure_future(_vigiar_barra()) if barra else None
    try:
        result = await download_file(
            http,
            url_or_callable,
            fname,
            headers=headers,
            timeout=timeout_cfg,
            max_attempts=max(1, int(retries or 5)),
            backoff_base=2.0,
            backoff_max=32.0,
            chunk_size=1024 * 1024,
            on_progress=on_progress,
            should_abort=abort_event.is_set,
            parts=parts,
        )
        if bar is not None and barra is not None:
            barra.flush()
            bar.close()
            bar = None
            if _barra_marcada:
                definir_barra_ativa(False)
                _barra_marcada = False
        if result.parts_note:
            ui.warn(
                f"Partes indisponíveis ({result.parts_note}); baixei em uma conexão"
            )
        metricas = ui.stats_text(
            result.size,
            time.monotonic() - started,
            transferred=result.transferred,
        )
        if result.parts > 1:
            metricas = ui.join_meta(metricas, f"{result.parts} conexões")
        ui.done(ui.tail(f" Concluído: {track_name}", metricas))
    except HttpPermanentDownloadError as exc:
        ui.warn(f"Indisponível: {track_name} ({exc})")
        raise _PermanentDownloadError(str(exc)) from exc
    except DownloadAborted:
        abort_event.set()
    except (KeyboardInterrupt, SystemExit):
        abort_event.set()
    except DownloadError as exc:
        raise RuntimeError(
            f"Falha definitiva após {max(1, int(retries or 5))} tentativas: {exc}"
        ) from exc
    finally:
        if _tarefa_barra is not None:
            _tarefa_barra.cancel()
        progresso_bytes.concluir(str(fname))
        if bar is not None:
            if barra is not None:
                barra.flush()
            bar.close()
        if _barra_marcada:
            definir_barra_ativa(False)
            _barra_marcada = False
        if owns_session:
            try:
                await http.aclose()
            except Exception as exc:
                logger.debug("Falha ao fechar client HTTP: %s", exc)


def _faixa_de_maior_qualidade(faixas: Any) -> Any:
    """Faixa de maior qualidade do catálogo, p/ sondagem/estimativa.

    Edições mistas fazem a faixa 1 enganar o formato, a estimativa
    de espaço e o teste "atende à qualidade?". Escolhe a que pode
    ser transmitida e tem a maior resolução máxima (bits, depois
    taxa); em empate fica a mais antiga na lista. O resultado é
    ESTIMATIVA/máximo do catálogo -- nunca apresentado como a
    qualidade do álbum inteiro (a real é o agregado por faixa).
    """

    def chave(faixa: Any) -> tuple[bool, float, float]:
        if not isinstance(faixa, dict):
            return (False, 0.0, 0.0)
        return (
            bool(faixa.get("streamable", True)),
            _numero(faixa.get("maximum_bit_depth")),
            _numero(faixa.get("maximum_sampling_rate")),
        )

    return max(faixas, key=chave)


def _numero(valor: Any) -> float:
    """Número do metadado, ou 0 se faltar ou vier em formato estranho."""
    try:
        return float(valor or 0)
    except (TypeError, ValueError):
        return 0.0


TIER_SETA = {27: "24b >96kHz", 7: "24b até 96kHz", 6: "16b/44.1kHz", 5: "MP3"}


def _aviso_fallback_qualidade(pedido: Any, tentativa: Any, motivo: Any) -> str:
    """Setinha explícita do fallback: ``24b -> 16b/44.1kHz (motivo)``.

    Descer de tier nunca é silencioso: o aviso nomeia de onde para
    onde e por quê (ex.: HTTP 200 sem áudio persistindo no tier
    pedido, mesmo com link novo a cada retry).
    """
    motivo_curto = _motivo_curto_da_falha(motivo) if motivo else "tier anterior falhou"
    return (
        "Qualidade menor: "
        f"{TIER_SETA.get(int(pedido), pedido)} -> "
        f"{TIER_SETA.get(int(tentativa), tentativa)} "
        f"({motivo_curto}); tentando..."
    )


def _motivo_curto_da_falha(exc: BaseException, limite: int = 70) -> str:
    """Só o último motivo da falha, sem o texto repetido das tentativas.

    O erro chega como "Falha definitiva após 5 tentativas: Falha após 5
    tentativas. Último erro: RemoteProtocolError: Server disconnected ..."; o
    aviso mostra só o que vem depois de "Último erro:" e não afirma a causa (a
    CDN derrubar a conexão e a rede instável dão o mesmo erro).
    """
    texto = " ".join(str(exc).split())
    if "Último erro:" in texto:
        texto = texto.rsplit("Último erro:", 1)[1].strip()
    if len(texto) > limite:
        texto = texto[: limite - 1] + "…"
    return texto or type(exc).__name__


async def tqdm_download(
    url_or_callable: Any,
    fname: Any,
    track_name: Any,
    is_parallel: bool = False,
    session: Any = None,
    position_pool: Any = None,
    parts: int = 1,
    progress_bar: bool = True,
    retries: int = 5,
) -> Any:
    """Download file with tqdm progress bar and atomic finalization.

    ``progress_bar=False`` (progress_bar=false/--no-progress) desliga a
    barra; ``retries`` é o número de tentativas (chave retries).
    """
    return await _tqdm_download_atomic(
        url_or_callable,
        fname,
        track_name,
        is_parallel=is_parallel,
        session=session,
        position_pool=position_pool,
        parts=parts,
        progress_bar=progress_bar,
        retries=retries,
    )


async def fetch_qobuz_lyrics_json(
    client: Any, http_session: Any, track_id: Any, language: Any = None
) -> Any:
    """Fetch lyrics JSON from Qobuz API.

    Letra e' um extra: se o Qobuz pedir uma pausa longa (429), o orcamento de
    espera faz a busca desistir em vez de segurar o worker da faixa; sem a
    letra do Qobuz o motor de letras tenta as outras fontes.
    """
    try:
        params = {"track_id": track_id}
        if language:
            params["language"] = language
        params["request_ts"] = int(time.time())
        params["request_sig"] = client._modern_sig(
            "track/lyricsUrl", params, client.sec
        )

        with http_budget(20.0, max_cooldown_wait=8.0):
            r = await request_async(
                client.session, "GET", client.base + "track/lyricsUrl", params=params
            )
            if r.status_code != 200:
                return None
            lyrics_url_meta = r.json()

            lyrics_json_url = None
            if isinstance(lyrics_url_meta, dict):
                lyrics_json_url = lyrics_url_meta.get("url") or lyrics_url_meta.get(
                    "lyrics_url"
                )
                if not lyrics_json_url:
                    for k, v in lyrics_url_meta.items():
                        if "url" in k.lower() and isinstance(v, str):
                            lyrics_json_url = v
                            break

            if not lyrics_json_url:
                return None

            resp = await request_async(http_session, "GET", lyrics_json_url, timeout=12)
            if resp.status_code in (403, 404):
                return None
            resp.raise_for_status()
            return resp.json()
    except Exception:
        # Letra é opcional: o download segue sem ela, mas o motivo fica no DEBUG.
        logger.debug("Falha ao buscar o JSON de letras do Qobuz", exc_info=True)
        return None


def _get_title(item_dict: Any) -> Any:
    """Título com versão, sem duplicar sufixo explícito.

    Palavra solta não conta: ``Live Forever`` + versão ``Live``
    ganha ``(Live)``; ``Song (Live)`` + ``Live`` não duplica.
    """
    from qobuz_dl.auxiliares.marcador_explicito import titulo_ja_traz_versao

    item_title = item_dict.get("title")
    version = item_dict.get("version")
    if version and not titulo_ja_traz_versao(item_title, version):
        item_title = f"{item_title} ({version})"
    return item_title


def _resolve_art_url(item: Any, art_size: Any, og_quality: bool = False) -> Any:
    """
    Aplica a mesma substituicao de resolucao que sempre foi feita
    internamente (troca o "_600." da URL pelo tamanho pedido). Extraida
    como funcao separada para permitir COMPARAR duas URLs resolvidas --
    por exemplo, saved_art_size vs embedded_art_size -- sem duplicar essa
    logica em outro lugar.
    """
    if og_quality:
        art_size = "org"
    if art_size in ["50", "100", "150", "300", "600", "max", "org"]:
        return item.replace("_600.", f"_{art_size}.")
    return item


async def _get_extra(
    item: Any,
    dirn: Any,
    extra: str = "cover.jpg",
    art_size: Any = None,
    og_quality: bool = False,
    session: Any = None,
    label: str = "file",
    is_parallel: bool = False,
    position_pool: Any = None,
) -> None:
    """Get extra/description from goodies metadata."""
    if abort_event.is_set():
        return
    extra_file = os.path.join(dirn, extra)
    if os.path.isfile(extra_file):
        ui.skip(f"Pulando {label}: {extra} (Já baixado)")
        return

    item = _resolve_art_url(item, art_size, og_quality)

    try:
        await tqdm_download(
            item,
            extra_file,
            extra,
            is_parallel=is_parallel,
            session=session,
            position_pool=position_pool,
        )
    except Exception as e:
        ui.skip(f"Pulando {label} '{extra}': URL inacessível ({e})")


async def _download_bytes_with_limit(
    url: Any, session: Any, max_bytes: Any, headers: Any = None
) -> Any:
    """
    Baixa uma URL inteira em memoria, abortando cedo se passar de
    max_bytes (sem gastar banda/tempo baixando o resto de uma imagem
    que a gente ja sabe que vai descartar). Devolve os bytes, ou None se
    a resposta veio vazia, deu erro, ou estourou o limite.

    Usada so' para capas (arquivos pequenos, cabe tudo em memoria) --
    NAO usar isso pra audio, que continua no fluxo de streaming em disco
    de tqdm_download (com retry/resume por Range).
    """
    owns_session = session is None
    http = session or make_client(follow_redirects=True)
    try:
        async with http.stream(
            "GET", url, headers=headers, timeout=httpx.Timeout(20.0, connect=10.0)
        ) as r:
            if r.status_code != 200:
                return None
            content_length = int(r.headers.get("content-length", 0) or 0)
            if content_length and content_length > max_bytes:
                return None
            chunks = []
            total = 0
            async for chunk in r.aiter_bytes():
                total += len(chunk)
                if total > max_bytes:
                    return None
                chunks.append(chunk)
            if total == 0:
                return None
            return b"".join(chunks)
    except Exception as e:
        logger.debug(f"Falha ao baixar capa em memoria ({url}): {e}")
        return None
    finally:
        if owns_session:
            await http.aclose()


_APPLE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/113.0.0.0 Safari/537.36"
    )
}


def _apple_release_kind(album: Any) -> Any:
    """Atalho para utils.qobuz_release_kind (mesma regra do comando `tags`)."""
    return qobuz_release_kind(album)


async def _try_apple_cover_bytes(
    session: Any,
    artist: Any = None,
    album: Any = None,
    upc: Any = None,
    isrc: Any = None,
    track_title: Any = None,
    release_kind: Any = None,
    album_tracks: Any = None,
    identidade: Any = None,
) -> Any:
    """
    Tenta achar E baixar a capa da Apple, em cascata de resolucoes ate
    caber em MAX_COVER_BYTES. Devolve os bytes prontos, ou None se a
    Apple nao tiver o album/faixa com confianca suficiente, ou se
    nenhuma resolucao coube no limite -- em ambos os casos quem chamou
    deve cair pro Qobuz.

    Uma unica capa da Apple serve tanto a versao "salva" quanto a "de
    embed": diferente da Qobuz, a resolucao aqui nao segue
    saved_art_size/embedded_art_size (que sao conceitos especificos da
    Qobuz) -- e' sempre a maior que couber no limite de tamanho.
    """
    if not (artist and album):
        return None

    try:
        async with vigiar_async(
            "buscando capa",
            servico="Apple",
            item=str(album or track_title or ""),
            prazo=PRAZO_BUSCA_CAPA_APPLE_S,
        ):
            resultado = await get_apple_hq_cover(
                session=session,
                upc=upc,
                isrc=isrc,
                artist=artist,
                album=album,
                track_title=track_title,
                release_kind=release_kind,
                # Mesmos critérios do comando `tags`: edição estrita (sem presumir
                # Deluxe/padrão) e, no álbum, confirmação pela lista de faixas.
                strict_edition=True,
                album_tracks=album_tracks,
                deep_album_search=bool(album_tracks),
                fallback_countries=bool(album_tracks),
                # Teto total nomeado + fallback que o diário aprende:
                # sem Apple em 30 s, a capa é a do Qobuz (origem no
                # COMMENT), sem travar áudio/tags/lote.
                prazo_s=PRAZO_BUSCA_CAPA_APPLE_S,
                fallback_capa="qobuz",
                # Prova de identidade (duração, posição, nº de faixas, capa da
                # Qobuz como referência): ver apple_certeza.py.
                **(identidade or {}),
            )
    except Exception as e:
        logger.debug(f"Busca de capa na Apple falhou, indo pra Qobuz: {e}")
        return None

    # get_apple_hq_cover devolve (url, fonte, motivo); tratar o retorno como
    # texto fazia re.sub() levantar TypeError e derrubava a etapa de capa.
    resultado_compat: object = resultado
    if isinstance(resultado_compat, tuple):
        apple_url = resultado_compat[0] if resultado_compat else None
        motivo = resultado_compat[2] if len(resultado_compat) > 2 else None
    else:
        apple_url, motivo = resultado_compat, None

    if not isinstance(apple_url, str) or not apple_url.strip():
        if motivo:
            logger.debug(f"Capa da Apple nao usada, indo pra Qobuz: {motivo}")
        return None

    for tamanho in _APPLE_COVER_SIZES:
        url_tentativa = re.sub(r"\d+x\d+bb", tamanho, apple_url)
        dados = await _download_bytes_with_limit(
            url_tentativa, session, MAX_COVER_BYTES, headers=_APPLE_HEADERS
        )
        if dados:
            return dados

    logger.debug(
        "    ℹ️ Capa da Apple encontrada mas nenhuma resolucao coube em "
        f"    {MAX_COVER_BYTES // (1024 * 1024)}MB, usando Qobuz."
    )
    return None


async def _fetch_qobuz_cover_bytes(qobuz_item: Any, art_size: Any, session: Any) -> Any:
    """Fetch cover art bytes from Qobuz CDN."""
    qobuz_url = _resolve_art_url(qobuz_item, art_size)
    return await _download_bytes_with_limit(
        qobuz_url, session, MAX_COVER_BYTES, headers=_APPLE_HEADERS
    )


# Cache de capa por álbum, dentro do lote: álbum busca uma vez e reutiliza
# em todas as faixas (já era assim), playlist agrupa as faixas pelo álbum
# (antes cada faixa repetia a busca na Apple + o download da imagem, mesmo
# sendo a mesma capa) e faixa avulsa busca só a dela. O cache guarda os
# BYTES (Apple e Qobuz por URL) com deduplicação em voo: faixas paralelas do
# mesmo álbum esperam a mesma busca em vez de disparar N buscas iguais.
# Falha sem nenhuma capa entregue não fica cacheada (a próxima faixa tenta
# de novo; só o voo é compartilhado). Com a Qobuz entregando, a negativa da
# Apple vale p/ os mesmos critérios (ISRC/título) e o fallback do álbum
# fecha após 2 critérios distintos sem resultado. O total em memória tem teto
# em bytes, com despejo do álbum mais antigo já concluído; o teto de álbuns
# é alto para playlist intercalada (A B A B...) continuar agrupando.
CAPA_CACHE_MAX_ALBUNS = 64
CAPA_CACHE_MAX_BYTES = 32 * 1024 * 1024


def _capa_cache_total(cache: dict) -> int:
    return sum(
        int(entrada.get("bytes") or 0)
        for entrada in cache.values()
        if isinstance(entrada, dict)
    )


def _capa_cache_despejar(cache: dict, preservar: Any) -> None:
    """Despeja álbuns antigos concluídos até caber nos tetos do cache."""
    while len(cache) > CAPA_CACHE_MAX_ALBUNS or (
        _capa_cache_total(cache) > CAPA_CACHE_MAX_BYTES and len(cache) > 1
    ):
        for chave in list(cache):
            if chave == preservar:
                continue
            if (cache.get(chave) or {}).get("em_voo"):
                continue
            cache.pop(chave, None)
            break
        else:
            return


async def _capa_cache_buscar_info(
    cache: dict | None, chave_album: Any, chave_fina: str, buscar: Any
) -> tuple[Any, bool]:
    """Bytes da capa (Apple ou Qobuz) com dedup em voo por álbum.

    ``buscar`` é uma fábrica de corrotina: só quem ganha a corrida a chama;
    as outras faixas do mesmo álbum aguardam a mesma tarefa. Resultado
    vazio sai do cache ao concluir (quem esperava recebe o mesmo vazio, a
    próxima faixa tenta de novo) — falha transitória não condena o álbum.
    """
    if cache is None or not chave_album:
        return await buscar(), False
    entrada = cache.setdefault(chave_album, {"bytes": 0, "em_voo": 0, "itens": {}})
    itens = entrada["itens"]
    if chave_fina in itens:
        valor = itens[chave_fina]
        if isinstance(valor, asyncio.Task):
            return await asyncio.shield(valor), True
        return valor, True
    tarefa = asyncio.ensure_future(buscar())
    itens[chave_fina] = tarefa
    entrada["em_voo"] = int(entrada.get("em_voo") or 0) + 1
    try:
        dados = await asyncio.shield(tarefa)
    except BaseException:
        if itens.get(chave_fina) is tarefa:
            itens.pop(chave_fina, None)
        raise
    finally:
        entrada["em_voo"] = max(0, int(entrada.get("em_voo") or 1) - 1)
    if dados:
        if itens.get(chave_fina) is tarefa:
            itens[chave_fina] = dados
            entrada["bytes"] = int(entrada.get("bytes") or 0) + len(dados)
            _capa_cache_despejar(cache, chave_album)
    elif itens.get(chave_fina) is tarefa:
        itens.pop(chave_fina, None)
    return dados, False


async def _capa_cache_buscar(
    cache: dict | None, chave_album: Any, chave_fina: str, buscar: Any
) -> Any:
    dados, _reutilizada = await _capa_cache_buscar_info(
        cache, chave_album, chave_fina, buscar
    )
    return dados


async def _get_cover_and_embed(
    item: Any,
    dirn: Any,
    save_cover: Any,
    embed_art: Any,
    saved_name: Any,
    embed_name: Any,
    saved_art_size: Any,
    embedded_art_size: Any,
    session: Any = None,
    is_parallel: bool = False,
    position_pool: Any = None,
    artist: Any = None,
    album: Any = None,
    upc: Any = None,
    isrc: Any = None,
    track_title: Any = None,
    release_kind: Any = None,
    notas: Any = None,
    album_tracks: Any = None,
    identidade: Any = None,
    og_cover: bool = True,
    cache: dict | None = None,
    chave_cache: Any = None,
) -> Any:
    """
    Baixa a capa salva (cover.jpg) e a capa de embed.

    Com ``og_cover`` ligado (padrão, igual ao tidal-dl-ultra),
    prioridade: capa em alta resolucao da Apple (com cascata de
    resolucoes ate caber em MAX_COVER_BYTES) -- so' cai pra Qobuz se a
    Apple nao encontrar o album/faixa com confianca suficiente, ou se
    nenhuma resolucao da Apple coube no limite de tamanho.

    Como a origem final so' e' conhecida depois de tentar baixar (Apple
    pode falhar em tempo real por rede, mesmo tendo achado a URL), a
    capa "salva" e a "de embed" sao resolvidas em uma unica tentativa e
    reaproveitadas uma pra outra sempre que possivel -- evita bater na
    Apple/Qobuz duas vezes pra' baixar essencialmente a mesma imagem.

    Devolve a ORIGEM da imagem usada ("Apple/iTunes" ou "Qobuz") para
    ser gravada nas tags (`Capa: ...`). Quando as capas ja' existiam em
    disco, devolve a origem lembrada desta execucao; se nao ha' como
    saber (arquivo de uma execucao anterior) ou nada foi gravado,
    devolve None -- e nenhuma linha "Capa: ..." e' escrita, em vez de
    afirmar uma origem que pode estar errada.

    ``notas`` (lista) liga o modo playlist/lote: em vez de escrever linhas de
    capa, a função acrescenta notas curtas à lista (``"capa Apple (HQ)"``,
    ``"capa já baixada"``, ``"sem capa"``) e o chamador as põe na linha
    "Em Progresso" da faixa. Falhas ao gravar continuam saindo como aviso.
    """
    if abort_event.is_set():
        return None

    if not save_cover and not embed_art:
        return None

    saved_file = os.path.join(dirn, saved_name)
    embed_file = os.path.join(dirn, embed_name) if embed_name else None
    chave_origem = os.path.abspath(embed_file or saved_file)

    precisa_salva = save_cover and not os.path.isfile(saved_file)
    precisa_embed = embed_art and embed_file and not os.path.isfile(embed_file)

    if save_cover and not precisa_salva:
        if notas is not None:
            notas.append("capa já baixada")
        else:
            ui.skip(f"Pulando cover art: {saved_name} (Já baixado)")
    if embed_art and embed_file and not precisa_embed:
        if notas is not None:
            notas.append("capa já baixada")
        else:
            ui.skip(f"Ignorando arte da capa incorporada: {embed_name} (Já baixado)")

    if not precisa_salva and not precisa_embed:
        return _COVER_SOURCES.get(chave_origem)

    # Nome da tela é o ÁLBUM (não a faixa): na playlist, faixas do
    # mesmo álbum reusam a capa do cache e o Atalho deduplica por
    # pasta+álbum -- título da faixa repetiria a tela Capa à toa.
    events.fase(
        str(dirn),
        "",
        str(chave_cache or upc or ""),
        str(album or track_title or ""),
        fase="capa",
        detalhe="Consultando Apple · capa" if og_cover else "Buscando capa",
    )

    _avisos_capa: set[str] = set()

    def _reivindicar_aviso(chave_aviso: str) -> bool:
        """True só na primeira vez por álbum/fonte: avisa o reuso uma vez,
        sem repetir a nota em cada faixa do mesmo álbum."""
        if cache is not None and chave_cache:
            entrada = cache.setdefault(
                chave_cache, {"bytes": 0, "em_voo": 0, "itens": {}}
            )
            avisos = entrada.setdefault("avisos", set())
            if chave_aviso in avisos:
                return False
            avisos.add(chave_aviso)
            return True
        if chave_aviso in _avisos_capa:
            return False
        _avisos_capa.add(chave_aviso)
        return True

    async def _gravar(
        caminho: Any,
        dados: Any,
        rotulo: Any,
        rotulo_origem: Any,
        reutilizada: bool = False,
    ) -> bool:
        """Write cover image bytes to disk."""
        try:
            async with aiofiles.open(caminho, "wb") as f:
                await f.write(dados)
            if reutilizada:
                # Avisa o reuso uma única vez por álbum; as demais faixas
                # não repetem a nota (parecia um download de capa por faixa).
                if _reivindicar_aviso(f"reuso:{rotulo_origem}"):
                    if notas is not None:
                        notas.append(f"capa reutilizada do álbum · {rotulo_origem}")
                    else:
                        ui.ok(
                            ui.tail(
                                "Capa reutilizada do álbum",
                                ui.join_meta(os.path.basename(caminho), rotulo_origem),
                            )
                        )
            elif notas is not None:
                if _reivindicar_aviso(f"nova:{rotulo_origem}"):
                    notas.append(f"capa {rotulo_origem}")
            else:
                ui.ok(
                    ui.tail(
                        rotulo,
                        ui.join_meta(os.path.basename(caminho), rotulo_origem),
                    )
                )
            return True
        except OSError as e:
            ui.warn(f"Falha ao salvar {os.path.basename(caminho)}: {e}")
            return False

    # 1) Tenta a Apple uma unica vez -- se achar, a mesma imagem serve
    # tanto a versao salva quanto a de embed (nao ha' distincao de
    # "saved_art_size" vs "embedded_art_size" pra' capa da Apple).
    # Com og_cover desligado (--og-cover/config), a Apple nem é
    # consultada e a capa é a do Qobuz, igual ao tidal.
    apple_bytes = None
    apple_reutilizada = False
    # Negativa da Apple neste lote: a busca da faixa usa ISRC/título dela,
    # então um "não achou" não prova que o álbum não está na Apple — outra
    # faixa pode confirmar. Reusa a negativa só nos mesmos critérios e só
    # decide o fallback do álbum após 2 critérios distintos sem resultado
    # (com a Qobuz já entregando): nem N buscas, nem bloquear o 2º ISRC.
    _criterio_apple = (str(isrc or ""), str(track_title or ""))
    _entrada_decisao = (
        (cache or {}).get(chave_cache) if cache is not None and chave_cache else None
    ) or {}
    _negativas_apple = _entrada_decisao.get("apple_sem_criterios") or set()
    _fallback_decidido = (
        _criterio_apple in _negativas_apple or len(_negativas_apple) >= 2
    ) and any(
        str(chave).startswith("qobuz:")
        for chave in (_entrada_decisao.get("itens") or {})
    )
    if og_cover and not _fallback_decidido:
        apple_bytes, apple_reutilizada = await _capa_cache_buscar_info(
            cache,
            chave_cache,
            "apple",
            lambda: _try_apple_cover_bytes(
                session,
                artist=artist,
                album=album,
                upc=upc,
                isrc=isrc,
                track_title=track_title,
                release_kind=release_kind,
                album_tracks=album_tracks,
                identidade=identidade,
            ),
        )
    if apple_bytes:
        if precisa_salva:
            await _gravar(
                saved_file, apple_bytes, "Capa salva", "Apple (HQ)", apple_reutilizada
            )
        if precisa_embed:
            await _gravar(
                embed_file,
                apple_bytes,
                "Capa de embed",
                "Apple (HQ)",
                apple_reutilizada,
            )
        _COVER_SOURCES[chave_origem] = COVER_SOURCE_APPLE_LABEL
        return COVER_SOURCE_APPLE_LABEL

    # 2) Fallback: Qobuz, respeitando saved_art_size/embedded_art_size separadamente (igual ao comportamento original), reaproveitando o arquivo salvo pro embed quando os dois tamanhos resolvem pra' mesma URL -- evita baixar a mesma imagem duas vezes no caso mais comum.
    saved_url = _resolve_art_url(item, saved_art_size) if precisa_salva else None
    embed_url = _resolve_art_url(item, embedded_art_size) if precisa_embed else None

    gravou_qobuz = False

    def _origem_qobuz() -> str | None:
        # So' afirma "Qobuz" se alguma imagem da Qobuz foi de fato gravada.
        if not gravou_qobuz:
            return _COVER_SOURCES.get(chave_origem)
        if og_cover and not apple_bytes and cache is not None and chave_cache:
            # Registra a negativa destes critérios (ISRC/título da faixa);
            # a decisão do álbum só fecha com 2 critérios distintos.
            entrada = cache.setdefault(
                chave_cache, {"bytes": 0, "em_voo": 0, "itens": {}}
            )
            entrada.setdefault("apple_sem_criterios", set()).add(_criterio_apple)
        _COVER_SOURCES[chave_origem] = COVER_SOURCE_QOBUZ_LABEL
        return COVER_SOURCE_QOBUZ_LABEL

    def _avisar_sem_capa(mensagem: str) -> None:
        # Aviso único por álbum: sem capa não repete nota/linha em cada faixa.
        if not _reivindicar_aviso("sem-capa"):
            return
        if notas is not None:
            notas.append("sem capa")
        else:
            ui.skip(mensagem)

    if precisa_salva:
        dados, reutilizada = await _capa_cache_buscar_info(
            cache,
            chave_cache,
            f"qobuz:{saved_url}",
            lambda: _fetch_qobuz_cover_bytes(item, saved_art_size, session),
        )
        if dados:
            await _gravar(saved_file, dados, "Capa salva", "Qobuz", reutilizada)
            gravou_qobuz = True
        else:
            _avisar_sem_capa("Pulando capa: nenhuma fonte disponível")

    if not precisa_embed:
        return _origem_qobuz()

    if (
        precisa_salva
        and saved_url == embed_url
        and os.path.isfile(saved_file)
        and embed_file is not None
    ):
        try:
            await rodar("escrita", shutil.copyfile, saved_file, embed_file)
            if notas is None:  # em playlist/lote a nota da capa salva já cobre
                ui.ok(ui.tail("Capa de embed", f"reaproveitada de {saved_name}"))
            gravou_qobuz = True
            return _origem_qobuz()
        except OSError as e:
            logger.debug(f"Falha ao copiar cover.jpg pra embed: {e}")

    dados, reutilizada = await _capa_cache_buscar_info(
        cache,
        chave_cache,
        f"qobuz:{embed_url}",
        lambda: _fetch_qobuz_cover_bytes(item, embedded_art_size, session),
    )
    if dados:
        await _gravar(embed_file, dados, "Capa de embed", "Qobuz", reutilizada)
        gravou_qobuz = True
    else:
        _avisar_sem_capa("Pulando arte incorporada: nenhuma fonte disponível")
    return _origem_qobuz()


# HEAD de TODOS os segmentos antes de baixar o primeiro byte custava uma
# requisição por segmento (faixa longa = centenas) só para somar o total da
# barra. Agora amostra poucos segmentos e estima o total: segmentos de
# mídia têm duração uniforme, então a média da amostra estima bem; o total
# exibido ao concluir usa os bytes REAIS transferidos, nunca a estimativa.
HEAD_AMOSTRA_MAX = 6


def _segmentos_para_amostrar(n_segments: int) -> list[int]:
    """Segmentos cujos tamanhos serão consultados via HEAD (amostra)."""
    total = max(0, int(n_segments)) + 1  # segmentos 0..n_segments
    if total <= HEAD_AMOSTRA_MAX + 2:
        return list(range(total))
    # 0/1 (init/UUID), três de mídia espalhados e o último (costuma ser
    # menor): no máximo HEAD_AMOSTRA_MAX requisições, qualquer que seja o
    # tamanho da faixa.
    candidatos = {0, 1, 2, total // 2, total - 2, total - 1}
    return sorted(c for c in candidatos if 0 <= c < total)


def _estimar_total_segmentos(n_segments: int, tamanhos: dict) -> int:
    """Total estimado a partir dos tamanhos amostrados (0 = sem estimativa)."""
    total = max(0, int(n_segments)) + 1
    conhecidos = {
        int(seg): int(tam)
        for seg, tam in (tamanhos or {}).items()
        if isinstance(tam, int) and tam > 0
    }
    if not conhecidos:
        return 0
    if len(conhecidos) >= total:
        return sum(conhecidos.values())
    # Média dos segmentos de mídia amostrados (2..n-1); o último entra pelo
    # tamanho real quando amostrado, 0/1 também.
    midia = [tam for seg, tam in conhecidos.items() if 2 <= seg < total - 1]
    if not midia:
        midia = list(conhecidos.values())
    media = sum(midia) / len(midia)
    estimativa = 0.0
    for seg in range(total):
        estimativa += conhecidos.get(seg, media)
    return int(round(estimativa))


async def _segmentado_com_link_novo(stream: Any, baixar: Any, renovar: Any) -> Any:
    """Baixa segmentado; 200 sem áudio renova o descritor UMA vez.

    O conjunto inteiro reinicia com o link novo do mesmo tier
    (template/chave/segmentos coerentes entre si), em vez de repetir
    o link que não entregou áudio. Devolve o stream que entregou.
    """
    try:
        await baixar(stream)
        return stream
    except _SemAudioSegmento:
        novo = await renovar()
        if not isinstance(novo, dict) or "url_template" not in novo:
            raise
        await baixar(novo)
        return novo


async def tqdm_download_segments(
    track_url_dict: Any,
    fname: Any,
    track_name: Any,
    is_parallel: bool = False,
    session: Any = None,
    segment_workers: Any = None,
    position_pool: Any = None,
    progress_bar: bool = True,
) -> None:
    """Download file using segmented approach with progress bar."""
    if abort_event.is_set():
        return
    # Preflight do remux ANTES de baixar os segmentos: sem ffmpeg
    # (ou sem muxer FLAC) falhar agora, com motivo claro, em vez de
    # baixar tudo e descobrir no remux com "ffmpeg" pelado.
    try:
        _info_ffmpeg, _sonda_ffmpeg = await rodar(
            "pos", preflight, ("muxer:flac", "demuxer:mov")
        )
    except ErroFFmpeg as exc:
        raise ConnectionError(
            f"Download segmentado precisa do ffmpeg para o remux FLAC: {exc.mensagem}"
        ) from exc
    R = RESET
    _t0 = time.monotonic()

    tmp_fname = fname + ".mp4"
    remux_tmp_fname = fname + ".part"
    n_segments = track_url_dict["n_segments"]
    url_template = track_url_dict["url_template"]
    raw_key = track_url_dict["raw_key"]

    workers = segment_workers if segment_workers else 4

    owns_session = session is None
    timeout_cfg = httpx.Timeout(60.0, connect=10.0)
    http = session or make_client(follow_redirects=True, timeout=timeout_cfg)

    async def get_seg_size(seg_num: Any) -> Any:
        """Get optimal segment size for segmented downloads."""
        url = url_template.replace("$SEGMENT$", str(seg_num))
        try:
            async for attempt in AsyncRetrying(
                stop=stop_after_attempt(3),
                wait=wait_exponential(multiplier=1, min=1, max=10),
                retry=retry_if_not_exception_type(
                    (KeyboardInterrupt, SystemExit, asyncio.CancelledError)
                ),
                reraise=True,
            ):
                with attempt:
                    if abort_event.is_set():
                        return 0
                    r = await http.head(url, timeout=5)
                    return int(r.headers.get("content-length", 0))
        except Exception as e:
            logger.debug(f"HEAD falhou para segmento (assumindo tamanho 0): {e}")
            return 0

    # Consulta tamanhos pelo pool do núcleo (ultra-core 0.9.1, direto):
    # workers fixos + fila limitada com backpressure. Criar uma task por segmento
    # de uma faixa longa causava uma rajada de conexões antes mesmo do
    # download. get_seg_size nunca levanta (falha vira tamanho 0), então
    # o resultado é só a lista de tamanhos na ordem dos segmentos.
    # Amostra de HEADs (ver _segmentos_para_amostrar): o total da barra é
    # estimado a partir de poucos segmentos em vez de consultar todos
    # antes do primeiro byte. Faixa curta continua com total exato.
    amostra = _segmentos_para_amostrar(n_segments)
    tamanho_lote = max(workers, HEAD_LOTE_H2) if http2_ativo(http) else workers

    async def _tamanho_do_segmento(_worker_index: int, seg_num: int) -> int:
        return await get_seg_size(seg_num)

    sizes = await run_pool(
        amostra,
        _tamanho_do_segmento,
        workers=max(1, min(tamanho_lote, len(amostra) or 1)),
        queue_size=max(1, len(amostra)) * 2,
        is_fatal=falha_de_item_nao_eh_fatal,
    )
    # get_seg_size não levanta Exception (falha vira 0); o isinstance
    # só separa o tipo do pool (resultado ou exceção por item).
    total_size = _estimar_total_segmentos(
        n_segments,
        {
            seg: tamanho
            for seg, tamanho in zip(amostra, sizes)
            if isinstance(tamanho, int)
        },
    )

    position = position_pool.acquire() if (is_parallel and position_pool) else 0

    if is_parallel:
        size_mb = total_size / (1024 * 1024) if total_size else 0
        ui.progress(
            ui.tail(f"Em Progresso: {track_name}", _progress_tail(track_name, size_mb))
        )
        desc_len = position_pool.desc_len if position_pool else 14
        short_name = _short_track_name(track_name, desc_len)
        tqdm_desc = f" {short_name}"
        b_format = "{desc}: {percentage:3.0f}%|{bar}| {n_fmt}/{total_fmt} {postfix}"
        ncols = position_pool.ncols if position_pool else _get_safe_ncols()
        dynamic_ncols = False
    else:
        ui.progress(ui.tail(f"Em Progresso: {track_name}", _progress_tail(track_name)))
        tqdm_desc = f"  {R}↪️{R}"
        b_format = "{desc}: {percentage:3.0f}%|{bar}| {n_fmt}/{total_fmt} [{elapsed}<{remaining}] {postfix}"
        ncols = None
        dynamic_ncols = True

    _baixados = [0]  # bytes já baixados (o tqdm desligado do modo paralelo não conta)

    _barra_ref: list = []  # _BarraComThrottle, criada junto da barra
    _tarefa_barra_seg: Any = None

    def _contar_bytes(delta: int) -> None:
        _baixados[0] = max(_baixados[0] + delta, 0)
        progresso_bytes.registrar(str(fname), _baixados[0], total_size or None)

    async def fetch_segment_fluid(seg_num: Any) -> Any:
        """Fetch a single segment with retries and error handling."""
        url = url_template.replace("$SEGMENT$", str(seg_num))
        seg_data = bytearray()

        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(SEGMENTO_TENTATIVAS),
            wait=wait_exponential(multiplier=2, min=2, max=SEGMENTO_ESPERA_MAX_S),
            retry=retry_if_not_exception_type(
                (
                    KeyboardInterrupt,
                    SystemExit,
                    asyncio.CancelledError,
                    _SemAudioSegmento,
                )
            ),
            reraise=True,
        ):
            with attempt:
                if abort_event.is_set():
                    return bytearray()

                if attempt.retry_state.attempt_number > 1:
                    if seg_data:
                        if _barra_ref:
                            _barra_ref[0].somar(-len(seg_data), forcar=True)
                        _contar_bytes(-len(seg_data))
                    _n = attempt.retry_state.attempt_number
                    ui.warn(
                        f"Reconectando segmento {seg_num}. "
                        f"Tentativa {_n}/{SEGMENTO_TENTATIVAS} para {track_name}"
                    )

                seg_data.clear()
                async with http.stream(
                    "GET",
                    url,
                    timeout=httpx.Timeout(
                        SEGMENTO_LEITURA_S, connect=SEGMENTO_CONEXAO_S
                    ),
                ) as r:
                    r.raise_for_status()
                    # 200 sem áudio no segmento: teto p/ o primeiro
                    # byte e corpo vazio viram falha NOMEADA dentro
                    # da tentativa (tenacity retenta), nunca segmento
                    # vazio seguindo p/ o decrypt/UUID.
                    # Chunk pequeno: aiter_bytes agrega até chunk_size
                    # -- com 512 KiB o teto mediria o bloco cheio, não
                    # o primeiro byte, e conexão lenta mas entregando
                    # áudio seria descartada como "sem áudio".
                    _iter_seg = r.aiter_bytes(chunk_size=8192).__aiter__()
                    try:
                        _primeiro = await asyncio.wait_for(
                            _iter_seg.__anext__(), SEGMENTO_PRIMEIRO_BYTE_S
                        )
                    except StopAsyncIteration:
                        raise _SemAudioSegmento(
                            f"HTTP {r.status_code} sem áudio no segmento "
                            f"{seg_num} (corpo vazio)"
                        ) from None
                    except asyncio.TimeoutError:
                        raise _SemAudioSegmento(
                            f"HTTP {r.status_code} sem áudio no segmento "
                            f"{seg_num}: nenhum byte em "
                            f"{SEGMENTO_PRIMEIRO_BYTE_S:g}s"
                        ) from None

                    async def _chunks_segmento(
                        _primeiro: Any = _primeiro, _iter_seg: Any = _iter_seg
                    ) -> Any:
                        yield _primeiro
                        async for _chunk in _iter_seg:
                            yield _chunk

                    async for chunk in _chunks_segmento():
                        if abort_event.is_set():
                            return bytearray()
                        seg_data.extend(chunk)
                        vigia.pulso()
                        if _barra_ref:
                            _barra_ref[0].somar(len(chunk))
                        _contar_bytes(len(chunk))
                        await rede.consumir(len(chunk))  # --limit-rate
                if not seg_data and not abort_event.is_set():
                    raise _SemAudioSegmento(
                        f"HTTP 200 sem áudio no segmento {seg_num} (corpo vazio)"
                    )
                return seg_data

    async def write_segment_file(file: Any, data: bytes) -> None:
        """Disco cheio/permissão é erro local, nunca motivo de retry de rede."""
        try:
            await file.write(data)
        except LocalDownloadIOError:
            raise
        except OSError as error:
            raise LocalDownloadIOError(
                error, "gravar segmento descriptografado"
            ) from error

    @asynccontextmanager
    async def open_segment_file() -> AsyncIterator[Any]:
        opened = False
        try:
            async with aiofiles.open(tmp_fname, "wb") as file:
                opened = True
                yield file
        except LocalDownloadIOError:
            raise
        except OSError as error:
            if opened:
                raise
            raise LocalDownloadIOError(
                error, "abrir arquivo segmentado temporário"
            ) from error

    try:
        async with open_segment_file() as file:
            with (
                tqdm(
                    total=total_size,
                    unit="iB",
                    unit_scale=True,
                    unit_divisor=1024,
                    desc=tqdm_desc,
                    bar_format=b_format,
                    position=position,
                    leave=False,
                    ncols=ncols,
                    dynamic_ncols=dynamic_ncols,
                    disable=is_parallel or _barra_desligada(progress_bar),
                ) as bar,
                marcar_barra_ativa(not (is_parallel or _barra_desligada(progress_bar))),
            ):
                _barra_ref.append(_BarraComThrottle(bar))

                async def _vigiar_barra_segmentos() -> None:
                    while True:
                        await asyncio.sleep(1.0)
                        _barra_ref[0].atualizar_postfix()

                _tarefa_barra_seg = (
                    None
                    if (is_parallel or _barra_desligada(progress_bar))
                    else asyncio.ensure_future(_vigiar_barra_segmentos())
                )
                segment_uuid = None

                for i in range(2):
                    seg_data = await fetch_segment_fluid(i)
                    if abort_event.is_set():
                        return
                    if i == 1:
                        segment_uuid = _get_qobuz_segment_uuid(seg_data)
                        if segment_uuid is None:
                            raise ConnectionError(
                                f"Não foi possivel encontrar o UUID do segmento para {fname}"
                            )

                    decrypted_data = await rodar(
                        "pos",
                        _decrypt_qobuz_segment,
                        seg_data,
                        raw_key,
                        segment_uuid,
                    )
                    await write_segment_file(file, decrypted_data)

                if n_segments >= 2:
                    # Janela deslizante: no máximo ``workers`` buscas em voo
                    # e ``2 * workers`` segmentos em memória (em voo +
                    # prontos aguardando a vez de gravar). Antes era uma
                    # barreira por janela: um segmento lento deixava os
                    # outros workers ociosos até a janela inteira fechar, e
                    # decrypt+escrita só começavam depois. Agora cada
                    # segmento é descriptografado ao chegar (semáforo de
                    # ``workers``) e gravado em ordem assim que os anteriores
                    # saem; uma vaga de busca libera sem esperar a janela.
                    # Falha de um segmento cancela os demais e relança -- sem
                    # task órfã escrevendo na barra.
                    teto_memoria = max(1, workers) * 2
                    semaforo_decrypt = asyncio.Semaphore(max(1, workers))

                    async def _busca_e_descriptografa(seg_num: int) -> Any:
                        # BaseException vira VALOR: SystemExit/KeyboardInterrupt
                        # dentro de uma task crua derruba o loop em vez de
                        # propagar para quem espera (contrato do pool do
                        # núcleo, que a janela deslizante precisa manter).
                        try:
                            seg_data = await fetch_segment_fluid(seg_num)
                            async with semaforo_decrypt:
                                return await rodar(
                                    "pos",
                                    _decrypt_qobuz_segment,
                                    seg_data,
                                    raw_key,
                                    segment_uuid,
                                )
                        except BaseException as exc:
                            return exc

                    proximo_buscar = 2
                    proximo_gravar = 2
                    em_voo: dict[int, asyncio.Task] = {}
                    prontos: dict[int, bytes] = {}
                    try:
                        while proximo_gravar <= n_segments:
                            if abort_event.is_set():
                                return
                            while (
                                proximo_buscar <= n_segments
                                and len(em_voo) < max(1, workers)
                                and len(em_voo) + len(prontos) < teto_memoria
                            ):
                                em_voo[proximo_buscar] = asyncio.ensure_future(
                                    _busca_e_descriptografa(proximo_buscar)
                                )
                                proximo_buscar += 1
                            if proximo_gravar in prontos:
                                await write_segment_file(
                                    file, prontos.pop(proximo_gravar)
                                )
                                proximo_gravar += 1
                                continue
                            if not em_voo:  # pragma: no cover - teto >= 1
                                break
                            concluidas, _pendentes = await asyncio.wait(
                                set(em_voo.values()),
                                return_when=asyncio.FIRST_COMPLETED,
                            )
                            for seg_num, tarefa in list(em_voo.items()):
                                if tarefa in concluidas:
                                    del em_voo[seg_num]
                                    resultado = tarefa.result()
                                    if isinstance(resultado, BaseException):
                                        raise resultado
                                    prontos[seg_num] = resultado
                    except BaseException:
                        for tarefa in em_voo.values():
                            tarefa.cancel()
                        if em_voo:
                            await asyncio.gather(
                                *em_voo.values(), return_exceptions=True
                            )
                        raise
                    finally:
                        # Abort/retorno também cancela quem ficou em voo.
                        if em_voo:
                            for tarefa in em_voo.values():
                                tarefa.cancel()
                            await asyncio.gather(
                                *em_voo.values(), return_exceptions=True
                            )
                            em_voo.clear()
                        if _barra_ref:
                            _barra_ref[0].flush()

        if abort_event.is_set():
            return
        if not is_parallel:
            ui.step(f" {ui.tree_last()} Montando o arquivo FLAC final")

        try:
            local_io_call("remover remux temporário antigo", os.remove, remux_tmp_fname)
        except LocalDownloadIOError as error:
            if error.errno != errno.ENOENT:
                raise
            # Primeira tentativa ou temporário já limpo: nada a remover.
            pass

        try:
            await remux_flac_async(tmp_fname, remux_tmp_fname, info=_info_ffmpeg)
        except ErroFFmpeg as exc:
            stderr_text = exc.stderr or exc.mensagem
            io_failures = (
                ("no space left on device", errno.ENOSPC),
                ("disk quota exceeded", getattr(errno, "EDQUOT", errno.ENOSPC)),
                ("permission denied", errno.EACCES),
                ("read-only file system", errno.EROFS),
                ("input/output error", errno.EIO),
            )
            for marker, error_number in io_failures:
                if marker in stderr_text.lower():
                    cause = OSError(error_number, stderr_text.strip(), remux_tmp_fname)
                    raise LocalDownloadIOError(
                        cause, "gravar FLAC temporário"
                    ) from cause
            raise ConnectionError(
                f"Falha no remux do FFmpeg para {fname}: {exc.mensagem}"
            ) from exc
        if not os.path.isfile(remux_tmp_fname) or os.path.getsize(remux_tmp_fname) == 0:
            raise ConnectionError(f"Remux do FFmpeg não gerou um FLAC válido: {fname}")
        local_io_call(
            "promover FLAC segmentado", replace_atomic, remux_tmp_fname, fname
        )

        ui.done(
            ui.tail(
                f"Concluído: {track_name}",
                ui.stats_text(
                    # Tamanho REAL transferido; total_size pode ser só a
                    # estimativa da amostra de HEADs.
                    _baixados[0] or total_size,
                    time.monotonic() - _t0,
                    transferred=_baixados[0],
                ),
            )
        )

    except (KeyboardInterrupt, SystemExit):
        # Ctrl+C não é falha da faixa: sinaliza o abort e propaga --
        # engolir aqui fazia o `dl` de faixa avulsa sair com código 0
        # sem baixar (o finally limpa os temporários).
        abort_event.set()
        raise

    except LocalDownloadIOError:
        raise

    except Exception as e:
        if not abort_event.is_set():
            raise Exception(f"Download fatiado falhou: {e}") from e

    finally:
        if _tarefa_barra_seg is not None:
            _tarefa_barra_seg.cancel()
        progresso_bytes.concluir(str(fname))
        if await rodar("scan", os.path.isfile, tmp_fname):
            try:
                await rodar("escrita", os.remove, tmp_fname)
            except OSError:
                # Limpeza best-effort: o arquivo pode já ter sumido.
                pass
        if await rodar("scan", os.path.isfile, remux_tmp_fname):
            try:
                await rodar("escrita", os.remove, remux_tmp_fname)
            except OSError:
                # Falha de limpeza não deve mascarar o erro principal do download.
                pass
        if owns_session:
            try:
                await http.aclose()
            except Exception as e:
                logger.debug(
                    f"Falha ao fechar sessão HTTP no cleanup final (ignorado): {e}"
                )
        if is_parallel and position_pool:
            position_pool.release(position)


def _get_qobuz_segment_uuid(segment_data: Any) -> bytes | None:
    """Extract UUID from Qobuz streaming URL."""
    pos = 0
    while pos + 24 <= len(segment_data):
        size = int.from_bytes(segment_data[pos : pos + 4], "big")
        if size <= 0 or pos + size > len(segment_data):
            break
        if bytes(segment_data[pos + 4 : pos + 8]) == b"uuid":
            return bytes(segment_data[pos + 8 : pos + 24])
        pos += size
    return None


def _decrypt_qobuz_segment(segment_data: Any, raw_key: Any, segment_uuid: Any) -> bytes:
    """Decrypt a Qobuz audio segment using AES."""
    if segment_uuid is None:
        return bytes(segment_data)

    buf = bytearray(segment_data)
    pos = 0
    while pos + 8 <= len(buf):
        size = int.from_bytes(buf[pos : pos + 4], "big")
        if size <= 0 or pos + size > len(buf):
            break

        if (
            bytes(buf[pos + 4 : pos + 8]) == b"uuid"
            and bytes(buf[pos + 8 : pos + 24]) == segment_uuid
        ):
            pointer = pos + 28
            data_end = pos + int.from_bytes(buf[pointer : pointer + 4], "big")
            pointer += 4
            counter_len = buf[pointer]
            pointer += 1
            frame_count = int.from_bytes(buf[pointer : pointer + 3], "big")
            pointer += 3

            for _ in range(frame_count):
                frame_len = int.from_bytes(buf[pointer : pointer + 4], "big")
                pointer += 6
                flags = int.from_bytes(buf[pointer : pointer + 2], "big")
                pointer += 2
                frame_start, data_end = data_end, data_end + frame_len

                if flags:
                    if Cipher is None:
                        raise RuntimeError(
                            "cryptography não está disponível (extra "
                            "opcional): o download segmentado cifrado "
                            "precisa dele. Instale com: "
                            'pip install "qobuz-dl-ultra[crypto]"'
                        )
                    counter = bytes(buf[pointer : pointer + counter_len]) + (
                        b"\x00" * (16 - counter_len)
                    )
                    decryptor = Cipher(
                        algorithms.AES(raw_key), modes.CTR(counter)
                    ).decryptor()
                    plaintext = (
                        decryptor.update(bytes(buf[frame_start:data_end]))
                        + decryptor.finalize()
                    )
                    buf[frame_start:data_end] = plaintext
                pointer += counter_len
        pos += size
    return bytes(buf)


async def _download_goodies(
    album_meta: Any,
    dirn: Any,
    session: Any = None,
    is_parallel: bool = False,
    position_pool: Any = None,
) -> None:
    """Download digital booklets and bonus PDFs."""
    if abort_event.is_set():
        return
    try:
        for goody in album_meta.get("goodies", []):
            if abort_event.is_set():
                break
            if not goody.get("url"):
                continue
            goody_name = sanitize_filename(
                limpar_nome(f"{album_meta.get('title')} ({goody.get('id')}).pdf")
            )
            await _get_extra(
                goody.get("url"),
                dirn,
                extra=goody_name,
                session=session,
                label="booklet PDF",
                is_parallel=is_parallel,
                position_pool=position_pool,
            )
    except Exception as e:
        logger.error(f"{RED}Erro ao baixar goodies: {e}", exc_info=True)


async def _musicbrainz_ids(track_metadata: dict, album_meta: dict) -> Any:
    """IDs do MusicBrainz só se título, versão, álbum e artista conferirem.

    Nunca levanta exceção: qualquer problema vira None (a faixa é tagueada
    normalmente, só sem os IDs).
    """
    try:
        album_meta = album_meta or {}
        artistas = metadata.track_artist_names(album_meta, track_metadata)
        async with vigiar_async(
            "consultando MusicBrainz",
            servico="MusicBrainz",
            item=str(track_metadata.get("title") or ""),
            motivo="aguardando_vaga",
        ):
            achados = await musicbrainz.lookup_matching(
                isrc=track_metadata.get("isrc") or "",
                title=track_metadata.get("title") or "",
                version=track_metadata.get("version") or "",
                album=album_meta.get("title") or "",
                album_version=album_meta.get("version") or "",
                artists=artistas,
                upc=album_meta.get("upc") or "",
                duration=track_metadata.get("duration"),
                artist_text=_safe_get(track_metadata, "performer", "name") or "",
            )
        if not achados:
            logger.debug(
                "MusicBrainz: sem correspondência estrita para a faixa %s",
                track_metadata.get("id"),
            )
        return achados
    except Exception:
        logger.debug("MusicBrainz: falha ao buscar IDs", exc_info=True)
        return None


def _clean_embed_art(dirn: Any, settings: Any = None) -> None:
    """Clean and optimize embedded artwork for size/quality."""
    embed_file = os.path.join(dirn, EMB_COVER_NAME)
    if os.path.exists(embed_file):
        try:
            time.sleep(0.5)
            os.remove(embed_file)
        except OSError:
            # Capa embutida já removida ou em uso: segue sem remover.
            pass
