"""Shim de compatibilidade: motor de letras sincronizadas.

A implementação vive no pacote `ultra-core` (núcleo compartilhado com o
tidal-dl-ultra, Fase 1): cascata de provedores, normalização, tradução e
gravação. Aqui só fica a subclasse fina que preserva os padrões do
qobuz-dl-ultra quando quem chama não injeta nada:

- `user_agent`: `qobuz-dl-ultra/<versão>` (o padrão do núcleo é
  `ultra-core/<versão>`);
- `terminal`: o `qobuz_dl.ui` (o núcleo usa um terminal neutro);
- `session`: cliente criado por `http_download.make_sync_client`, com a
  política de HTTP/2 e limites do programa (o núcleo criaria um
  `httpx.Client` mínimo);
- `settings`: continua duck-typed; sem ele valem os padrões de
  `OpcoesLetra`, como antes -- exceto a regra absoluta local:
  só letra sincronizada, nunca plain, em nenhum modo/flag;
  `only_synced_lyrics=false` antigo é forçado p/ true aqui, na
  settings, no provedor, na entrega e no existente.

As constantes `ENV_MXM_*` mantêm os nomes antigos
(`QOBUZ_DL_MXM_*`); o núcleo aceita os dois nomes. Remover este shim
numa versão futura, quando os imports apontarem direto para
`ultra_core` e os padrões forem injetados na chamada.
"""

from __future__ import annotations

import contextvars as _contextvars
import inspect as _inspect
import re as _re
import sys as _sys
import types as _types
from collections.abc import Mapping
from typing import Any, ClassVar

from ultra_core.letras import engine as _nucleo
from ultra_core.letras.engine import (
    _ARTIST_SPLIT_RE as _ARTIST_SPLIT_RE,
)
from ultra_core.letras.engine import (
    _LAST_LINE_SLACK_S as _LAST_LINE_SLACK_S,
)
from ultra_core.letras.engine import (
    _LRC_TIMESTAMP_RE as _LRC_TIMESTAMP_RE,
)
from ultra_core.letras.engine import (
    _LRC_TS_CAPTURE_RE as _LRC_TS_CAPTURE_RE,
)
from ultra_core.letras.engine import (
    _PAUSE_LINE_RE as _PAUSE_LINE_RE,
)
from ultra_core.letras.engine import (
    _TITLE_FEAT_RE as _TITLE_FEAT_RE,
)
from ultra_core.letras.engine import (
    _TITLE_VERSION_PAREN_RE as _TITLE_VERSION_PAREN_RE,
)
from ultra_core.letras.engine import (
    _TITLE_VERSION_RE as _TITLE_VERSION_RE,
)
from ultra_core.letras.engine import (  # noqa: F401  (nomes usados via módulo)
    COMM,
    FLAC,
    ID3,
    TXXX,
    USLT,
    ID3NoHeaderError,
    binilyrics,
    lyrics_comment,
    lyricsgenius,
    mxm_traducao,
    tqdm,
)
from ultra_core.letras.engine import (
    ENV_MXM_ISRC_LEGADO as ENV_MXM_ISRC_LEGADO,
)
from ultra_core.letras.engine import (
    ENV_MXM_TRADUCAO_LEGADO as ENV_MXM_TRADUCAO_LEGADO,
)
from ultra_core.letras.engine import (
    LYRICS_MAX_COOLDOWN_WAIT as LYRICS_MAX_COOLDOWN_WAIT,
)
from ultra_core.letras.engine import (
    LYRICS_NETWORK_BUDGET as LYRICS_NETWORK_BUDGET,
)
from ultra_core.letras.engine import (
    MAX_QUERY_VARIANTS as MAX_QUERY_VARIANTS,
)
from ultra_core.letras.engine import (
    MIN_PAUSE_DURATION_MS as MIN_PAUSE_DURATION_MS,
)
from ultra_core.letras.engine import (
    PAUSE_SYMBOL as PAUSE_SYMBOL,
)
from ultra_core.letras.engine import (
    RANK_BINILYRICS as RANK_BINILYRICS,
)
from ultra_core.letras.engine import (
    RANK_LRCLIB as RANK_LRCLIB,
)
from ultra_core.letras.engine import (
    RANK_MUSIXMATCH as RANK_MUSIXMATCH,
)
from ultra_core.letras.engine import (
    RANK_PLAIN as RANK_PLAIN,
)
from ultra_core.letras.engine import (
    RANK_QOBUZ_BILINGUAL as RANK_QOBUZ_BILINGUAL,
)
from ultra_core.letras.engine import (
    RANK_QOBUZ_SYNCED as RANK_QOBUZ_SYNCED,
)
from ultra_core.letras.engine import (
    LyricsCandidate as LyricsCandidate,
)
from ultra_core.letras.engine import (
    LyricsQuery as LyricsQuery,
)
from ultra_core.letras.engine import (
    LyricsResult as LyricsResult,
)
from ultra_core.letras.engine import (
    _artist_with_ampersand as _artist_with_ampersand,
)
from ultra_core.letras.engine import (
    _fim_confiavel as _fim_confiavel,
)
from ultra_core.letras.engine import (
    artist_variants as artist_variants,
)
from ultra_core.letras.engine import (
    has_lrc_timestamps as has_lrc_timestamps,
)
from ultra_core.letras.engine import (
    logger as logger,
)
from ultra_core.letras.engine import (
    lrc_fits_duration as lrc_fits_duration,
)
from ultra_core.letras.engine import (
    lyrics_source_rank as lyrics_source_rank,
)
from ultra_core.letras.engine import (
    pause_marks as pause_marks,
)
from ultra_core.letras.engine import (
    query_variants as query_variants,
)
from ultra_core.letras.engine import (
    title_variants as title_variants,
)

from qobuz_dl import __version__
from qobuz_dl import ui as _ui_padrao
from qobuz_dl.auxiliares.diario_erros import diario_qobuz, diario_somente_memoria
from qobuz_dl.http_download import make_sync_client
from qobuz_dl.letras import binilyrics as _binilyrics_qobuz  # noqa: F401  (guarda de duração no select_candidate do núcleo)
from qobuz_dl.letras.conversao_lrc import (
    _texto_estruturada as _texto_estruturada_local,
)
from qobuz_dl.letras.conversao_lrc import (
    _texto_linhas as _texto_linhas_local,
)
from qobuz_dl.letras.conversao_lrc import (
    linhas_lrc as _linhas_lrc_local,
)
from qobuz_dl.letras.conversao_lrc import (
    normalizar_bilingue as _normalizar_bilingue_local,
)
from qobuz_dl.letras.conversao_lrc import (
    remover_unsynced_plain as _remover_unsynced_plain_local,
)

USER_AGENT_PADRAO = (
    f"qobuz-dl-ultra/{__version__} (https://github.com/kaduvercosa/qobuz-dl-ultra)"
)
ENV_MXM_TRADUCAO = "QOBUZ_DL_MXM_TRADUCAO"
ENV_MXM_ISRC = "QOBUZ_DL_MXM_ISRC"


# ---------------------------------------------------------------------------
# Idioma da letra entregue: o texto manda, não o metadado do provedor.
# ---------------------------------------------------------------------------
# O núcleo publicado rotula a letra pelo metadado da fonte -- e, sem
# ``lang`` na resposta do Qobuz, assume ``en``. Letra em português saía
# como EN no COMMENT, em LYRICS_LANG, no resumo e no report. Aqui, com
# a detecção do próprio núcleo (``mxm_traducao.detect_language``, só
# com evidência mínima), o idioma é corrigido na candidata: detectado
# confiante vence o metadado; sem detecção, vale o metadado; sem
# nenhum dos dois, ``unknown`` (nunca EN chutado). Original e tradução
# são detectados separados; mesma língua dos dois lados não é
# bilíngue (sem campo LYRICS-<LANG> duplicado). Quando o núcleo novo
# corrigir na origem, esta correção vira no-op (detectado == metadado).
_IDIOMAS_INDEFINIDOS = {"", "unknown", "translated", "und", "unk", "zxx"}
# Estado da cascata em curso (idioma da letra gravada e candidata de
# reserva), por chamada: o motor é compartilhado entre faixas em
# paralelo, então nada disso pode morar na instância.
_CASCATA: _contextvars.ContextVar = _contextvars.ContextVar(
    "qobuz_cascata_letra", default=None
)
_TAG_TEMPO_RE = _re.compile(r"\[[^\]]*\]|<\d{1,3}:\d{2}(?:[.:]\d{1,3})?>")


def _base_idioma(valor: Any) -> str:
    """``pt-BR``/``EN`` -> ``pt``/``en``; indefinido -> ``""``."""
    base = str(valor or "").strip().lower().replace("_", "-").split("-")[0]
    return "" if base in _IDIOMAS_INDEFINIDOS else base


def _detectar_idioma(textos: Any) -> str:
    """Idioma detectado com evidência mínima do núcleo, ou ``""``."""
    detectar = getattr(mxm_traducao, "detect_language", None)
    if detectar is None:
        return ""
    linhas = [str(texto) for texto in textos if str(texto or "").strip()]
    if not linhas:
        return ""
    idioma, evidencia = detectar(linhas)
    minimo = int(getattr(mxm_traducao, "MIN_EVIDENCIA_IDIOMA", 6) or 6)
    return str(idioma or "") if idioma and evidencia >= minimo else ""


def _idioma_para_ttml(codigo: Any) -> str:
    """Código p/ a estruturada/TTML: PT sem região sai ``pt-br``.

    O ``xml:lang`` do TTML entregue é ``pt-BR`` para letra em
    português (nunca ``en`` do metadado errado, nem ``pt`` pelado);
    região explícita do provedor (``pt-pt``) é preservada. COMMENT,
    ``LYRICS_LANG`` e campo ``LYRICS-PT`` seguem no código da
    candidata (``pt``/``en+pt``), sem região inventada neles.
    """
    texto = str(codigo or "").strip().lower().replace("_", "-")
    if texto in ("pt", "pt-br"):
        return "pt-br"
    return "" if _base_idioma(texto) == "" else texto


def _candidata_cabe_na_faixa(candidate: Any, query: Any) -> bool:
    """False se a letra sincronizada passa do fim da faixa.

    Candidata TTML (BiniLyrics/extras) do núcleo publicado não
    passava pelo ``lrc_fits_duration``: gravação de outra duração
    vencia como certa. Aqui, último tempo (linha/palavra/fim da
    estruturada ou marca do LRC) além da duração + folga do núcleo
    rejeita a candidata e a cascata segue p/ a próxima fonte.
    Sem duração conhecida ou sem tempos, não há o que validar.
    """
    if candidate is None:
        return True
    duracao_bruta: Any = getattr(query, "duration", None)
    try:
        duracao = float(duracao_bruta)
    except (TypeError, ValueError):
        return True
    if duracao <= 0:
        return True
    if not lrc_fits_duration(getattr(candidate, "text", ""), duracao):
        return False
    estruturada = getattr(candidate, "estruturada", None)
    limite_ms = (duracao + _LAST_LINE_SLACK_S) * 1000
    for linha in getattr(estruturada, "linhas", ()) or ():
        for tempo in (
            getattr(linha, "inicio_ms", None),
            getattr(linha, "fim_ms", None),
        ):
            if tempo is not None and float(tempo) > limite_ms:
                return False
        for palavra in getattr(linha, "palavras", ()) or ():
            for tempo in (
                getattr(palavra, "inicio_ms", None),
                getattr(palavra, "fim_ms", None),
            ):
                if tempo is not None and float(tempo) > limite_ms:
                    return False
    return True


def _bool_local(valor: Any, padrao: bool = False) -> bool:
    if isinstance(valor, str):
        texto = valor.strip().lower()
        if texto in ("true", "1", "yes", "on", "sim"):
            return True
        if texto in ("false", "0", "no", "off", "não", "nao", ""):
            return False
    return padrao if valor is None else bool(valor)


def _isrc_norm(valor: Any) -> str:
    codigo = _re.sub(r"[\s-]", "", str(valor or "")).upper()
    return codigo if _re.fullmatch(r"[A-Z]{2}[A-Z0-9]{3}\d{7}", codigo) else ""


def _upc_norm(valor: Any) -> str:
    return _re.sub(r"\D", "", str(valor or "")).lstrip("0")


def _identidade_forte(candidate: Any, query: Any) -> bool:
    """Identidade forte composta: código exato + título/versão + artista.

    Forte vence duração divergente do catálogo (PRISCILLA -- HIGH:
    faixa 2:12, candidata 2:28, mesmo ISRC/título/artista). Código
    exato sozinho com título/artista divergente não é forte; busca
    só por título/artista/álbum parecidos também não. O caminho
    direto do LrcRed (``/s/<ISRC>.ttml``) é forte por construção:
    a candidata local carrega título/artista da consulta.
    """
    if candidate is None or query is None:
        return False
    isrc_q, isrc_c = (
        _isrc_norm(getattr(query, "isrc", "")),
        _isrc_norm(getattr(candidate, "isrc", "")),
    )
    upc_q, upc_c = (
        _upc_norm(getattr(query, "upc", "")),
        _upc_norm(getattr(candidate, "upc", "")),
    )
    if not ((isrc_q and isrc_q == isrc_c) or (upc_q and upc_q == upc_c)):
        return False
    titulo_q = str(getattr(query, "track", "") or "")
    artista_q = str(getattr(query, "artist", "") or "")
    titulo_c = str(getattr(candidate, "track", "") or "")
    artista_c = str(getattr(candidate, "artist", "") or "")
    if not titulo_q or not artista_q:
        return False
    if not titulo_c and not artista_c:
        # Direto por ISRC sem metadado declarado: o endereço já é
        # o ISRC exato da faixa consultada.
        return bool(
            isrc_q
            and isrc_q == isrc_c
            and str(getattr(candidate, "source", "") or "") == "LrcRed"
        )
    if not titulo_c or not artista_c:
        return False
    try:
        if _binilyrics_qobuz._title_parts(titulo_c) != _binilyrics_qobuz._title_parts(
            titulo_q
        ):
            return False
        artistas_q = _binilyrics_qobuz._artist_set(artista_q)
        artistas_c = _binilyrics_qobuz._artist_set(artista_c)
    except Exception:
        return False
    return bool(artistas_q and artistas_c and artistas_q & artistas_c)


def _estruturada_limpa(estruturada: Any) -> Any:
    """Estruturada só com linhas sincronizadas; plain nunca alimenta."""
    if estruturada is None:
        return None
    from dataclasses import replace

    linhas = []
    for linha in getattr(estruturada, "linhas", ()) or ():
        if getattr(linha, "inicio_ms", None) is None:
            continue
        if not str(getattr(linha, "texto", "") or "").strip():
            continue
        traducao = str(getattr(linha, "traducao", "") or "").strip()
        traducao = _re.sub(r"<\d{1,3}:\d{2}(?:[.:]\d{1,3})?>", "", traducao).strip()
        try:
            linhas.append(replace(linha, traducao=traducao or None))
        except Exception:
            linhas.append(linha)
    if not linhas:
        return None
    try:
        return replace(estruturada, linhas=tuple(linhas))
    except Exception:
        return estruturada


def _texto_ja_limpo(texto: Any, *, word_sync: bool, bilingue: bool = False) -> str:
    """Texto já só sincronizado, devolvido verbatim (formato da fonte).

    Evita reformatar timestamps ``.000`` p/ ``.00`` sem necessidade:
    só reconstrói quando há plain misturado, palavra fora da
    config ou tradução fora do timestamp do original.
    """
    bruto = str(texto or "").strip()
    if not bruto:
        return ""
    linhas = _linhas_lrc_local(bruto, word_sync=word_sync)
    if not linhas:
        return ""
    for linha in bruto.splitlines():
        limpa = linha.strip()
        if not limpa or _re.match(
            r"^\[(ti|ar|al|by|la|offset|length|re|ve|lyrics_bilingual):",
            limpa,
            _re.IGNORECASE,
        ):
            continue
        if not _re.search(r"\[\d{1,3}:\d{2}(?:[.:]\d{1,3})?\]", limpa):
            return ""
    tem_palavra = bool(_re.search(r"<\d{1,3}:\d{2}(?:[.:]\d{1,3})?>", bruto))
    if tem_palavra and not word_sync:
        return ""
    if bilingue:
        tempos = [ms for ms, _texto in linhas]
        if len(tempos) != len(set(tempos)) and any(
            tempos[i] == tempos[i - 1] for i in range(1, len(tempos))
        ):
            pass  # pares no mesmo timestamp
        else:
            return ""
    return bruto


def _normalizar_candidata(
    candidate: Any, query: Any = None, *, word_sync: bool = False
) -> Any:
    """Regra absoluta: só sincronizada sai daqui, nunca plain.

    Candidata plain (``synchronized=False`` ou sem verso com
    timestamp) é recusada; linhas plain misturadas saem; tradução
    só fica vinculada à linha sincronizada, no mesmo timestamp;
    ``word_sync=false`` entrega LRC por linha e ``true`` reconstrói
    palavra por palavra da estruturada quando a fonte oferece.
    Duração divergente só passa com identidade forte composta;
    sem ela, tolerância declarada e último tempo recusam.
    """
    if candidate is None:
        return None
    if getattr(candidate, "synchronized", True) is False:
        return None
    isrc_q = _isrc_norm(getattr(query, "isrc", "")) if query is not None else ""
    isrc_c = _isrc_norm(getattr(candidate, "isrc", ""))
    if isrc_q and isrc_c and isrc_q != isrc_c:
        return None
    forte = _identidade_forte(candidate, query) if query is not None else False
    if query is not None and not forte:
        try:
            duracao_q = float(getattr(query, "duration", None) or 0)
            duracao_c = float(getattr(candidate, "duration", None) or 0)
        except (TypeError, ValueError):
            duracao_q = duracao_c = 0.0
        if duracao_q > 0 and duracao_c > 0 and abs(duracao_c - duracao_q) > 4:
            return None
        if not _candidata_cabe_na_faixa(candidate, query):
            return None
    estruturada = _estruturada_limpa(getattr(candidate, "estruturada", None))
    bilingue = bool(getattr(candidate, "bilingual", False))
    texto = _texto_ja_limpo(
        getattr(candidate, "text", ""), word_sync=word_sync, bilingue=bilingue
    )
    if (
        texto
        and word_sync
        and not _re.search(r"<\d{1,3}:\d{2}", texto)
        and estruturada is not None
        and any(getattr(linha, "palavras", ()) for linha in estruturada.linhas)
    ):
        texto = ""  # sobe p/ palavra da estruturada abaixo
    if (
        not texto
        and bilingue
        and estruturada is not None
        and getattr(estruturada, "tem_traducao", False)
    ):
        texto = _texto_estruturada_local(
            estruturada, word_sync=word_sync, com_traducao=True
        )
        bilingue = bool(texto)
    elif (
        not texto
        and estruturada is not None
        and word_sync
        and any(getattr(linha, "palavras", ()) for linha in estruturada.linhas)
    ):
        texto = _texto_estruturada_local(
            estruturada, word_sync=True, com_traducao=False
        )
        bilingue = False
    if not texto:
        linhas = _linhas_lrc_local(
            str(getattr(candidate, "text", "") or ""), word_sync=word_sync
        )
        if bilingue:
            normalizado = _normalizar_bilingue_local(linhas, word_sync=word_sync)
            if normalizado:
                texto = normalizado
            elif estruturada is not None:
                # Tradução separada/plain ou desalinhada não entra:
                # fica o original sincronizado da estruturada.
                texto = _texto_estruturada_local(
                    estruturada, word_sync=word_sync, com_traducao=False
                )
                bilingue = False
            else:
                # Sem como provar pares original/tradução, não
                # publica tradução fora do timestamp do original.
                return None
        else:
            texto = _texto_linhas_local(linhas)
    if not _linhas_lrc_local(texto, word_sync=word_sync):
        return None
    if (
        estruturada is not None
        and not bilingue
        and getattr(estruturada, "tem_traducao", False)
    ):
        from dataclasses import replace as _replace

        estruturada = _replace(
            estruturada,
            linhas=tuple(
                _replace(linha, traducao=None) for linha in estruturada.linhas
            ),
            idioma_traducao="",
            tipo_traducao="",
        )
    from dataclasses import replace

    try:
        normalizada = replace(
            candidate,
            text=texto,
            synchronized=True,
            bilingual=bilingue,
            translation_kind=(
                getattr(candidate, "translation_kind", "") if bilingue else ""
            ),
            estruturada=estruturada,
        )
    except Exception:
        normalizada = candidate
        try:
            normalizada.text = texto
            normalizada.synchronized = True
            normalizada.bilingual = bilingue
            normalizada.estruturada = estruturada
        except Exception:
            return None
    # Núcleo antigo não declara identidade na candidata: ela viaja
    # como atributo e precisa sobreviver às cópias (replace só copia
    # campos declarados), senão a 2ª validação perde a prova forte.
    for chave in ("isrc", "upc", "duration", "track", "artist", "album"):
        if hasattr(candidate, chave):
            try:
                setattr(normalizada, chave, getattr(candidate, chave))
            except Exception:
                pass
    try:
        normalizada._identidade_forte = forte
    except Exception:
        pass
    return normalizada


_LRCRED_FORTE: _contextvars.ContextVar = _contextvars.ContextVar(
    "qobuz_lrcred_forte", default=None
)


def _validar_candidata(candidate: Any, query: Any, *, word_sync: bool = False) -> Any:
    """Só sincronizada + idioma corrigido + duração/identidade.

    Plain/divergente sem identidade forte -> None (nada é gravado
    e a cascata segue). Forte composta vence duração divergente.
    """
    normalizada = _normalizar_candidata(candidate, query, word_sync=word_sync)
    if normalizada is None:
        return None
    corrigida = corrigir_idioma_candidata(normalizada)
    # A correção de idioma pode reconstruir o texto: reaplica a
    # regra (plain fora, palavra conforme config, mesmo timestamp).
    return _normalizar_candidata(corrigida, query, word_sync=word_sync)


def _linhas_sem_tempo(texto: Any) -> list[str]:
    return [
        _TAG_TEMPO_RE.sub("", linha).strip()
        for linha in str(texto or "").splitlines()
        if _TAG_TEMPO_RE.sub("", linha).strip()
    ]


def _texto_original(estruturada: Any, com_palavras: bool = False) -> str:
    """LRC só do original (colapso mesma-língua), com spans de palavra."""
    linhas = []
    for linha in getattr(estruturada, "linhas", ()) or ():
        if linha.inicio_ms is None:
            continue
        ms = max(0, int(linha.inicio_ms))
        marca = f"[{ms // 60000:02d}:{(ms % 60000) / 1000:06.3f}]"
        palavras = getattr(linha, "palavras", ()) or ()
        # Tempos por palavra só voltam se a principal já os tinha:
        # colapsar tradução não liga word-sync desligado.
        if palavras and com_palavras:
            corpo = "".join(
                f"<{max(0, int(p.inicio_ms or ms)) // 60000:02d}:"
                f"{(max(0, int(p.inicio_ms or ms)) % 60000) / 1000:06.3f}>"
                f"{p.texto}{' ' if p.espaco_apos else ''}"
                for p in palavras
            ).strip()
        else:
            corpo = str(linha.texto or "")
        linhas.append(marca + corpo)
    return "\n".join(linhas)


def corrigir_idioma_candidata(candidate: Any) -> Any:
    """Corrige ``language``/estruturada da candidata pelo texto real.

    PT rotulado EN vira PT; bilíngue EN+PT de verdade continua
    EN+PT; PT+PT colapsa para PT (não bilíngue, sem campo de
    tradução); ``unknown`` só vira idioma detectado com evidência.
    """
    if candidate is None or not str(getattr(candidate, "text", "") or "").strip():
        return candidate
    from dataclasses import replace

    estruturada = getattr(candidate, "estruturada", None)
    if estruturada is not None and getattr(estruturada, "linhas", None):
        textos_original = [linha.texto for linha in estruturada.linhas]
        textos_traducao = [
            linha.traducao for linha in estruturada.linhas if linha.traducao
        ]
    else:
        textos_original = _linhas_sem_tempo(candidate.text)
        textos_traducao = []
    atual = str(getattr(candidate, "language", "") or "").strip().lower()
    partes = atual.split("+")
    # Código completo do metadado (pt-br) é preservado quando a
    # detecção confirma a mesma base; só troca quando contradiz.
    meta_original_completo = (
        partes[0]
        if partes and _base_idioma(partes[0])
        else str(getattr(estruturada, "idioma_original", "") or "")
    )
    meta_traducao_completo = (
        partes[1]
        if len(partes) > 1 and _base_idioma(partes[1])
        else str(getattr(estruturada, "idioma_traducao", "") or "")
    )
    meta_original = _base_idioma(meta_original_completo)
    meta_traducao = _base_idioma(meta_traducao_completo)
    # Bilíngue sem estruturada: o texto intercalado mistura os dois
    # idiomas e detectar o conjunto poderia colapsar um EN+PT de
    # verdade; sem separar original/tradução, não mexe (a entrega
    # deriva a estruturada quando inequívoca e corrige lá).
    bilingue = bool(getattr(candidate, "bilingual", False)) or "+" in atual
    if bilingue and not textos_traducao:
        return candidate
    detectado_original = _detectar_idioma(textos_original)
    original = (
        meta_original_completo
        if detectado_original and detectado_original == meta_original
        else detectado_original or meta_original_completo or "unknown"
    )
    traducao = ""
    if textos_traducao:
        detectado_traducao = _detectar_idioma(textos_traducao)
        traducao = (
            meta_traducao_completo
            if detectado_traducao and detectado_traducao == meta_traducao
            else detectado_traducao or meta_traducao_completo
        )
    mesma_lingua = bool(
        traducao
        and _base_idioma(original)
        and _base_idioma(traducao) == _base_idioma(original)
    )
    novo_texto = candidate.text
    nova_estruturada = estruturada
    if estruturada is not None:
        if mesma_lingua:
            nova_estruturada = replace(
                estruturada,
                linhas=tuple(
                    replace(linha, traducao=None) for linha in estruturada.linhas
                ),
                idioma_original=_idioma_para_ttml(original),
                idioma_traducao="",
                tipo_traducao="",
            )
            reconstruido = _texto_original(
                estruturada,
                com_palavras=bool(_re.search(r"<\d{1,3}:\d{2}", candidate.text)),
            )
            if reconstruido:
                novo_texto = reconstruido
        else:
            nova_estruturada = replace(
                estruturada,
                idioma_original=_idioma_para_ttml(original),
                idioma_traducao=_idioma_para_ttml(traducao),
            )
    if mesma_lingua:
        novo_idioma, novo_bilingue, novo_tipo = original, False, ""
    elif "+" in atual and traducao:
        novo_idioma = f"{original}+{traducao}"
        novo_bilingue = True
        novo_tipo = getattr(candidate, "translation_kind", "") or ""
    else:
        # Idioma único (mesmo com tradução guardada na estruturada
        # sem ter sido escolhida): preserva bilíngue/tipo como
        # vieram -- quem decide tirar a tradução não pedida é a
        # entrega, não esta correção.
        novo_idioma = original
        novo_bilingue = bool(getattr(candidate, "bilingual", False))
        novo_tipo = getattr(candidate, "translation_kind", "") or ""
    if (
        novo_idioma == atual
        and novo_bilingue == bool(getattr(candidate, "bilingual", False))
        and nova_estruturada is estruturada
        and novo_texto == candidate.text
    ):
        return candidate
    try:
        corrigida = replace(
            candidate,
            text=novo_texto,
            language=novo_idioma,
            bilingual=novo_bilingue,
            translation_kind=novo_tipo,
            estruturada=nova_estruturada,
        )
    except Exception:  # candidata falsa/duck-typed de teste: não quebra
        return candidate
    # Identidade anexada (núcleo antigo sem campos declarados)
    # sobrevive à cópia, senão a 2ª validação perde a prova forte.
    for chave in (
        "isrc",
        "upc",
        "duration",
        "track",
        "artist",
        "album",
        "_identidade_forte",
    ):
        if hasattr(candidate, chave):
            try:
                setattr(corrigida, chave, getattr(candidate, chave))
            except Exception:
                pass
    return corrigida


def _mesclar_ttml_textos(antes: str, depois: str) -> str | None:
    """Novo TTML + traduções humanas extras do anterior (ou None)."""
    import copy
    import xml.etree.ElementTree as ET

    xml_lang = "{http://www.w3.org/XML/1998/namespace}lang"
    itunes_ns = "http://music.apple.com/lyric-ttml-internal"
    ET.register_namespace("", "http://www.w3.org/ns/ttml")
    ET.register_namespace("itunes", itunes_ns)

    def local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1]

    try:
        raiz_antes = ET.fromstring(antes)
        raiz_depois = ET.fromstring(depois)
    except ET.ParseError:
        return None

    def segundos(valor: str) -> float | None:
        partes = valor.strip().split(":")
        try:
            numeros = [float(parte) for parte in partes]
        except ValueError:
            return None
        total = 0.0
        for numero in numeros:
            total = total * 60 + numero
        return total

    def texto_cantado(elemento: Any) -> str:
        # Tradução/romanização inline (ttm:role) não é verso cantado.
        partes = [elemento.text or ""]
        for filho in elemento:
            papel = str(
                filho.get("{http://www.w3.org/ns/ttml#metadata}role")
                or filho.get("role")
                or ""
            ).lower()
            if not papel.startswith(
                ("x-translation", "x-roman", "translation", "transliteration", "roman")
            ):
                partes.append(texto_cantado(filho))
            partes.append(filho.tail or "")
        return " ".join("".join(partes).split()).lower()

    def linhas(raiz: Any) -> list[tuple[str, str, float | None]]:
        resultado: list[tuple[str, str, float | None]] = []
        for elemento in raiz.iter():
            if local(elemento.tag) != "p":
                continue
            chave = (
                elemento.get(f"{{{itunes_ns}}}key")
                or elemento.get("id")
                or elemento.get("{http://www.w3.org/XML/1998/namespace}id")
            )
            if chave:
                resultado.append(
                    (
                        chave,
                        texto_cantado(elemento),
                        segundos(str(elemento.get("begin") or "")),
                    )
                )
        return resultado

    linhas_antes = linhas(raiz_antes)
    linhas_depois = linhas(raiz_depois)
    # Chave é posicional (L1, L2...): verso inserido desloca as
    # seguintes e tempos podem deslocar entre versões. Alinha pela
    # sequência de versos cantados; verso repetido exige tempo
    # próximo p/ desambiguar.
    # Alinhamento por programação dinâmica: texto igual casa,
    # diferença de tempo penaliza (repetição inserida perto não
    # rouba a ocorrência original no horário exato), lacuna custa.
    n_antes, n_depois = len(linhas_antes), len(linhas_depois)
    pontuacao = [[0.0] * (n_depois + 1) for _ in range(n_antes + 1)]
    escolha = [[""] * (n_depois + 1) for _ in range(n_antes + 1)]
    for i in range(1, n_antes + 1):
        pontuacao[i][0] = pontuacao[i - 1][0] - 3.0
        escolha[i][0] = "antes"
    for j in range(1, n_depois + 1):
        pontuacao[0][j] = pontuacao[0][j - 1] - 3.0
        escolha[0][j] = "depois"
    for i in range(1, n_antes + 1):
        _chave, texto, begin = linhas_antes[i - 1]
        for j in range(1, n_depois + 1):
            _chave_nova, texto_novo, begin_novo = linhas_depois[j - 1]
            opcoes = [
                (pontuacao[i - 1][j] - 3.0, "antes"),
                (pontuacao[i][j - 1] - 3.0, "depois"),
            ]
            if texto and texto == texto_novo:
                diferenca = (
                    abs(begin_novo - begin)
                    if begin is not None and begin_novo is not None
                    else 0.0
                )
                opcoes.append(
                    (pontuacao[i - 1][j - 1] + 10.0 - min(diferenca, 5.0), "casa")
                )
            pontuacao[i][j], escolha[i][j] = max(opcoes)
    mapa: dict[str, str] = {}
    i, j = n_antes, n_depois
    while i > 0 or j > 0:
        passo = escolha[i][j]
        if passo == "casa":
            mapa[linhas_antes[i - 1][0]] = linhas_depois[j - 1][0]
            i -= 1
            j -= 1
        elif passo == "antes":
            i -= 1
        else:
            j -= 1
    presentes = {
        str(elemento.get(xml_lang) or "").lower()
        for elemento in raiz_depois.iter()
        if local(elemento.tag) == "translation"
    }
    extras = []
    for elemento in raiz_antes.iter():
        if local(elemento.tag) != "translation":
            continue
        idioma = str(elemento.get(xml_lang) or "").lower()
        if not idioma or idioma in presentes:
            continue
        if str(elemento.get("automaticallyCreated") or "").lower() == "true":
            continue  # só humana extra é preservada
        referencias = {
            str(filho.get("for") or "")
            for filho in elemento.iter()
            if local(filho.tag) == "text" and filho.get("for")
        }
        if referencias and not referencias <= set(mapa):
            continue  # sem alinhamento seguro das linhas
        copia = copy.deepcopy(elemento)
        for filho in copia.iter():
            if local(filho.tag) == "text" and filho.get("for") in mapa:
                filho.set("for", mapa[str(filho.get("for"))])
        extras.append(copia)
    if not extras:
        return None
    container = next(
        (
            elemento
            for elemento in raiz_depois.iter()
            if local(elemento.tag) == "translations"
        ),
        None,
    )
    if container is None:
        head = next((e for e in raiz_depois.iter() if local(e.tag) == "head"), None)
        if head is None:
            return None
        metadata = ET.SubElement(head, "{http://www.w3.org/ns/ttml}metadata")
        itunes_meta = ET.SubElement(metadata, f"{{{itunes_ns}}}iTunesMetadata")
        container = ET.SubElement(itunes_meta, f"{{{itunes_ns}}}translations")
    for extra in extras:
        container.append(extra)
    return ET.tostring(raiz_depois, encoding="unicode")


class LyricsEngine(_nucleo.LyricsEngine):
    """Motor de letras do núcleo com os padrões do qobuz-dl-ultra."""

    def __init__(
        self,
        genius_token: Any = None,
        session: Any = None,
        settings: Any = None,
        user_agent: Any = None,
        terminal: Any = None,
        diario_erros: Any = None,
    ) -> None:
        owns_session = session is None
        if owns_session:
            session = make_sync_client(follow_redirects=True)
        # Diário que aprende do programa (pasta de config do Qobuz,
        # QOBUZ_DL_DIARIO_ERROS): o mesmo da capa e dos downloads.
        # Sem ele o núcleo novo aprenderia só na sessão; com o
        # núcleo publicado antigo (sem o parâmetro), nada é passado
        # e a cascata é a de sempre. --force/--provedor explícito
        # nunca são pulados pelo diário (regra do núcleo).
        # diario_erros=False é "só memória de propósito" (simulação
        # --dry-run não pode gravar no diário persistente): entrega
        # uma instância de sessão ao núcleo novo, nunca a do programa.
        if diario_erros is False:
            diario = diario_somente_memoria()
        else:
            diario = diario_erros if diario_erros is not None else diario_qobuz()
        extras: dict[str, Any] = {}
        if diario is not None:
            import inspect as _inspect

            if (
                "diario_erros"
                in _inspect.signature(_nucleo.LyricsEngine.__init__).parameters
            ):
                extras["diario_erros"] = diario
        # Regra absoluta: settings duck-typed antiga com false não
        # reabre plain em nenhum caminho do motor.
        if settings is not None:
            try:
                settings.only_synced_lyrics = True
            except Exception:
                pass
        super().__init__(
            genius_token=genius_token,
            session=session,
            settings=settings,
            user_agent=user_agent or USER_AGENT_PADRAO,
            terminal=terminal or _ui_padrao,
            **extras,
        )
        if getattr(self, "settings", None) is not None:
            try:
                setattr(self.settings, "only_synced_lyrics", True)  # noqa: B010  # OpcoesLetra read-only no mypy, duck-typed em runtime
            except Exception:
                pass
            # Layout da tradução sincronizado nos dois nomes: o
            # núcleo novo lê lyrics_separate_translation; settings
            # duck-typed só com o layout (ou só com a compat) vale
            # nos dois, layout explícito vencendo.
            try:
                layout = self._layout_traducao()
                setattr(self.settings, "lyrics_translation_layout", layout)  # noqa: B010
                setattr(  # noqa: B010
                    self.settings,
                    "lyrics_separate_translation",
                    layout == "separadas",
                )
            except Exception:
                pass
        # Acessível p/ testes/diagnóstico nas duas versões do núcleo.
        self.diario_erros = diario
        # A sessão foi criada aqui (não veio de fora): `close()` deve
        # fechá-la, como acontecia antes da extração.
        self._owns_session = owns_session
        # Captura da pré-busca por thread: criada já no construtor,
        # antes de o motor ser compartilhado entre threads do álbum
        # paralelo -- inicialização preguiçosa disputada fazia uma
        # pré-busca gravar a letra direto no disco (devin PR #138).
        import threading as _threading

        self._prefetch_local = _threading.local()

    def _somente_sincronizadas(self) -> bool:
        """Regra absoluta local: sempre só sincronizada, nunca plain."""
        return True

    def _word_sync(self) -> bool:
        return _bool_local(
            getattr(getattr(self, "settings", None), "lyrics_word_sync", False)
        )

    def _layout_traducao(self) -> str:
        """Layout efetivo: juntas (padrão) ou separadas (opt-in).

        Juntas é o padrão de fato dos players (principal
        intercalada mesmo timestamp, campo canônico); separadas
        (``LYRICS`` original + ``LYRICS-<LANG>`` tradução) nenhum
        player comum lê -- tradução invisível na maioria.
        """
        settings = getattr(self, "settings", None)
        layout = (
            str(getattr(settings, "lyrics_translation_layout", "") or "")
            .strip()
            .lower()
        )
        if layout in ("juntas", "separadas"):
            return layout
        return (
            "separadas"
            if _bool_local(getattr(settings, "lyrics_separate_translation", False))
            else "juntas"
        )

    def _validar_local(self, candidate: Any, query: Any) -> Any:
        # Bilíngue sem estruturada: deriva a do núcleo quando
        # inequívoca p/ tradução ficar no mesmo timestamp; sem
        # derivação, _normalizar recusa tradução desalinhada.
        if (
            candidate is not None
            and getattr(candidate, "bilingual", False)
            and getattr(candidate, "estruturada", None) is None
        ):
            try:
                derivada = self._estruturada_da_candidata(candidate)
            except Exception:
                derivada = None
            if derivada is not None:
                from dataclasses import replace as _replace

                try:
                    candidate = _replace(candidate, estruturada=derivada)
                except Exception:
                    pass
        return _validar_candidata(candidate, query, word_sync=self._word_sync())

    @staticmethod
    def _identidade_compativel(candidate: Any, query: Any) -> bool:
        if _identidade_forte(candidate, query):
            return True
        metodo = getattr(_nucleo.LyricsEngine, "_identidade_compativel", None)
        if callable(metodo):
            return bool(metodo(candidate, query))
        return True

    def _consultar_fonte(
        self, provider_name: str, query: Any, network_budget: Any
    ) -> Any:
        """Barreira final local: plain nunca passa; forte LrcRed sim.

        O núcleo rejeita por duração antes de identidade forte
        vencer; a candidata forte do LrcRed fica no contexto e é
        recuperada só se a rejeição foi essa (plain continua fora).
        """
        token = _LRCRED_FORTE.set(None)
        try:
            metodo = getattr(super(), "_consultar_fonte", None)
            if not callable(metodo):
                candidate = getattr(self, provider_name)(query)
                return self._validar_local(candidate, query)
            candidate = metodo(provider_name, query, network_budget)
            if candidate is not None:
                return self._validar_local(candidate, query)
            forte = _LRCRED_FORTE.get()
            if forte is not None:
                validada = self._validar_local(forte, query)
                if validada is not None and _identidade_forte(validada, query):
                    try:
                        validada.text = self._inject_instrumental_pauses(validada.text)
                    except Exception:
                        pass
                    # Pausas são linhas timestampadas; reaplica a
                    # limpeza p/ palavra/plain não voltarem.
                    return _normalizar_candidata(
                        validada, query, word_sync=self._word_sync()
                    )
            return None
        finally:
            _LRCRED_FORTE.reset(token)

    # Hierarquia de idioma da tradução (ponte local até o núcleo
    # igualar), antes do rank da fonte: alvo humana (0) > alvo
    # automática opt-in (1) > EN humana, a reserva (2) > outra
    # humana/automática fora do alvo (3) > monolíngue (4). Original
    # já no idioma alvo vale 0 (não precisa de tradução). Assim a
    # existente ``es+en`` sobe p/ PT humana/automática opt-in sem
    # --force, EN humana nunca vence PT automática opt-in e
    # --force renova sem rebaixar (penalidade maior nunca entra).
    def _tipo_candidata(self, candidate: Any, *, assumido: bool = True) -> str:
        # Bilíngue: vale o tipo REAL da tradução dela. O núcleo novo
        # devolve "automatica" p/ bilíngue fora do alvo elegível ao
        # opt-in (a entrega traduziria o original p/ o alvo), mas a
        # penalidade local é da candidata como ela é: ``es+en``
        # humana continua a reserva EN (2), não vira automática fora
        # do alvo (3) nem PT automática assumida (1) na seleção.
        # Monolíngue assumida segue o núcleo (automática opt-in
        # entra na entrega); na conferência final vale o tipo real.
        if assumido and not getattr(candidate, "bilingual", False):
            metodo = getattr(super(), "_tipo_assumido", None)
            if callable(metodo):
                return str(metodo(candidate))
        if not getattr(candidate, "bilingual", False):
            return "nenhuma"
        tipo = str(getattr(candidate, "translation_kind", "") or "").strip().lower()
        return (
            "automatica"
            if tipo in {"automatica", "automática", "automatic"}
            else "humana"
        )

    def _idioma_alvo(self) -> str:
        return _base_idioma(
            getattr(getattr(self, "settings", None), "lyrics_translation_lang", "")
        )

    def _penalidade(self, idioma: Any, tipo: str, *, original: Any = "") -> int:
        """Penalidade da hierarquia p/ (idioma da tradução, tipo)."""
        alvo = self._idioma_alvo()
        base = _base_idioma(idioma)
        tipo = str(tipo or "").strip().lower()
        if tipo in {"", "nenhuma"}:
            # Monolíngue já no alvo não precisa de tradução.
            return 0 if alvo and _base_idioma(original or idioma) == alvo else 4
        if not alvo or not base or base == alvo:
            # Sem alvo, ou tradução de idioma desconhecido vinda de
            # fonte consultada p/ o alvo: conta como do alvo.
            if tipo == "humana":
                return 0
            opt_in = bool(
                getattr(
                    getattr(self, "settings", None),
                    "lyrics_auto_translation",
                    False,
                )
            )
            return 1 if opt_in else 3
        if base == "en" and tipo == "humana":
            return 2  # reserva nomeada
        return 3

    def _penalidade_candidata(self, candidate: Any, *, assumido: bool = True) -> int:
        idioma = str(getattr(candidate, "language", "") or "").strip().lower()
        original, _, traducao = idioma.partition("+")
        tipo = self._tipo_candidata(candidate, assumido=assumido)
        if tipo != "nenhuma" and not traducao:
            # Bilíngue sem idioma da tradução no campo, ou automática
            # assumida do Google (nasce no alvo): estruturada manda
            # quando existe; sem ela, conta como do alvo.
            estruturada = getattr(candidate, "estruturada", None)
            traducao = (
                str(getattr(estruturada, "idioma_traducao", "") or "").strip().lower()
            )
        return self._penalidade(traducao, tipo, original=original)

    # A chave de prioridade da entrega no núcleo publicado é
    # ``(_PENALIDADE_TIPO[_tipo_assumido(candidata)], rank)``: sem a
    # classe de idioma nela, uma reserva EN humana do Qobuz (tipo
    # humana, rank 1) bloqueava a PT humana do BiniLyrics (rank 3)
    # na entrega e o áudio terminava ``es+en``. Devolver a classe
    # como "tipo" faz seleção e entrega compartilharem a mesma
    # chave (classe, rank); os tipos históricos ficam p/ a
    # comparação com a letra gravada no caminho de reserva do
    # núcleo. Quando o núcleo igualar a hierarquia, isto vira
    # desempate monotônico e a ponte pode sair.
    _PENALIDADE_TIPO: ClassVar[dict[str, int]] = {
        "humana": 0,
        "automatica": 1,
        "nenhuma": 2,
        "classe0": 0,
        "classe1": 1,
        "classe2": 2,
        "classe3": 3,
        "classe4": 4,
    }

    def _tipo_assumido(self, candidate: Any) -> str:
        return f"classe{self._penalidade_candidata(candidate)}"

    def _penalidade_atual(self, tipo_atual: str) -> int | None:
        tipo = str(tipo_atual or "").strip().lower()
        if tipo not in {"humana", "automatica", "nenhuma"}:
            return None  # desconhecido: comparação histórica por rank
        estado = _CASCATA.get() or {}
        idioma = str(estado.get("idioma_atual") or "").strip().lower()
        original, _, traducao = idioma.partition("+")
        if tipo == "nenhuma":
            return self._penalidade("", tipo, original=original)
        return self._penalidade(traducao, tipo, original=original)

    def _traducao_vence(
        self, candidate: Any, tipo_atual: str, *, assumido: bool = True
    ) -> bool:
        if not getattr(candidate, "synchronized", True) or not _linhas_lrc_local(
            str(getattr(candidate, "text", "") or "")
        ):
            return False
        atual = self._penalidade_atual(tipo_atual)
        if atual is None:
            return False
        return self._penalidade_candidata(candidate, assumido=assumido) < atual

    def _acao_da_candidata(
        self, candidate: Any, provider_name: str, quer_traducao: bool, tem_reserva: bool
    ) -> str:
        """Cascata/reserva pela hierarquia: só o topo entrega direto.

        PT humana (ou original já em PT) entrega; PT automática
        opt-in, EN humana e outra tradução fora do alvo ficam de
        reserva enquanto fontes seguintes podem trazer algo melhor
        -- a reserva é entregue no fim se nada melhor vier. Com
        reserva guardada, candidata de penalidade menor (mas fora
        do topo) substitui a reserva e a cascata CONTINUA: entregar
        na hora impedia a fonte seguinte com PT humana de ser
        consultada (ex.: PT automática do BiniLyrics sobre a
        monolíngue de reserva escondia a PT humana do Musixmatch).
        EN humana não substitui PT automática opt-in. Monolíngue
        de fonte que procura tradução segue de reserva, como no
        núcleo.
        """
        if (
            not candidate
            or not getattr(candidate, "synchronized", True)
            or not _linhas_lrc_local(str(getattr(candidate, "text", "") or ""))
        ):
            return "seguir"  # plain nunca entrega nem fica de reserva
        penalidade = self._penalidade_candidata(candidate)
        estado = _CASCATA.get()
        if penalidade == 0:
            return "entregar"
        if tem_reserva:
            reserva = (estado or {}).get("reserva")
            if reserva is not None:
                if penalidade < self._penalidade_candidata(reserva):
                    # Saída com TTML: substituta sem estruturada
                    # derivável (ex.: LRC com [offset:] não nulo,
                    # automática presumida) não descarta a reserva
                    # que gera TTML -- a entrega dela falharia e a
                    # reserva substituída não volta na retomada.
                    # Só TTML: mantém a reserva. Ambos: a candidata
                    # disputa o LRC (reserva nova) e a antiga fica
                    # guardada p/ completar só o TTML na entrega.
                    formato = str(
                        getattr(getattr(self, "settings", None), "lyrics_format", "")
                        or ""
                    ).lower()
                    estruturada = getattr(super(), "_estruturada_da_candidata", None)
                    if (
                        formato in {"ttml", "ambos"}
                        and callable(estruturada)
                        and estruturada(candidate) is None
                        and estruturada(reserva) is not None
                    ):
                        if formato == "ttml":
                            return "seguir"
                        if estado is not None:
                            estado["reserva_ttml"] = reserva
                            estado["reserva"] = candidate
                        return "reserva"
                    if estado is not None:
                        estado["reserva"] = candidate
                    return "reserva"
                return "seguir"
            # Reserva sem registro local: monolíngue não substitui
            # reserva desconhecida (seguir); tradução fora do topo
            # segue o critério do núcleo.
            if penalidade >= 4:
                return "seguir"
            metodo = getattr(super(), "_acao_da_candidata", None)
            if callable(metodo):
                return str(metodo(candidate, provider_name, quer_traducao, tem_reserva))
            return "seguir"
        if quer_traducao and (
            penalidade < 4 or provider_name in getattr(self, "TRANSLATION_SEEKERS", ())
        ):
            if estado is not None:
                estado["reserva"] = candidate
            return "reserva"
        return "entregar"

    @staticmethod
    def _classe_valida(classe_atual: Any) -> int | None:
        """Classe só vale como int; estranha vira ``None`` (sem classe).

        Clone/núcleo desencontrado pode passar qualquer coisa no
        kwarg novo: comparar com int derrubaria o hook (e a letra)
        em vez de cair na regra histórica.
        """
        if isinstance(classe_atual, bool) or not isinstance(classe_atual, int):
            return None
        return classe_atual

    def _super_com_forcar(
        self,
        nome: str,
        *args: Any,
        forcar: bool = False,
        classe_atual: Any = None,
    ) -> Any:
        """Chama hooks do núcleo sem passar kwargs não suportados.

        Núcleo novo (classe PT, ultra-core #128/#131) recebe
        ``forcar`` e ``classe_atual``; núcleo publicado antigo, que
        não declara ``classe_atual``, recebe só o que declara -- a
        assinatura nova daqui não quebra clone/núcleo desencontrado
        em nenhum dos dois sentidos.
        """
        metodo = getattr(super(), nome)
        try:
            parametros = list(_inspect.signature(metodo).parameters.values())
        except (TypeError, ValueError):
            parametros = []
        absorve = any(
            parametro.kind is _inspect.Parameter.VAR_KEYWORD for parametro in parametros
        )
        kwargs: dict[str, Any] = {}
        if absorve or any(p.name == "forcar" for p in parametros):
            kwargs["forcar"] = forcar
        if absorve or any(p.name == "classe_atual" for p in parametros):
            kwargs["classe_atual"] = self._classe_valida(classe_atual)
        return metodo(*args, **kwargs)

    def _classe_da_candidata(self, candidate: Any, *, assumido: bool) -> int:
        """Classe PT (0-3) da candidata, pelo núcleo quando ele a tem.

        Sem ``_classe_candidata`` (núcleo antigo), a penalidade local
        (0-4) colapsa p/ a classe: EN humana (2) e outra tradução
        (3) ficam separadas pelo desempate local em
        ``_comparar_candidata``, monolíngue (4) vira classe 3.
        """
        metodo = getattr(super(), "_classe_candidata", None)
        if callable(metodo):
            try:
                return int(metodo(candidate, assumida=assumido))
            except Exception:
                pass
        return min(3, self._penalidade_candidata(candidate, assumido=assumido))

    def _provedor_pode_melhorar(
        self,
        provider_name: str,
        better_than: Any,
        tipo_atual: str,
        forcar: bool = False,
        classe_atual: Any = None,
    ) -> bool:
        # Assinatura nova da classe PT: override que declara
        # ``classe_atual`` decide sozinho (o adaptador legado do
        # núcleo não o envolve), então a regra da classe mora aqui:
        # gravada fora do alvo/monolíngue, qualquer fonte pode
        # trazer a classe do alvo -- inclusive fonte sem tradução
        # com original já no alvo -- e não pode ser pulada pelo
        # rank/tipo históricos.
        classe_atual = self._classe_valida(classe_atual)
        if classe_atual is not None and classe_atual > 0 and self._idioma_alvo():
            return True
        if self._super_com_forcar(
            "_provedor_pode_melhorar",
            provider_name,
            better_than,
            tipo_atual,
            forcar=forcar,
            classe_atual=classe_atual,
        ):
            return True
        # Existente fora do topo da hierarquia (monolíngue,
        # automática, EN/outra humana): fonte que pode traduzir
        # vale consultar p/ subir, mesmo com rank pior que o teto.
        # Com automática opt-in ligada, qualquer fonte sincronizada
        # pode entregar bilíngue automática do alvo na entrega.
        atual = self._penalidade_atual(tipo_atual)
        if not atual:
            return False
        if provider_name in getattr(self, "TRANSLATING_PROVIDERS", ()):
            return True
        if provider_name in getattr(self, "TRANSLATION_SEEKERS", ()):
            return True
        return bool(
            atual > 1
            and getattr(self.settings, "lyrics_auto_translation", False)
            and getattr(self.settings, "lyrics_translation_lang", "")
        )

    def _comparar_candidata(
        self,
        candidate: Any,
        provider_name: str,
        better_than: Any,
        tipo_atual: str,
        forcar: bool,
        *,
        assumido: bool,
        classe_atual: Any = None,
    ) -> bool:
        if not getattr(candidate, "synchronized", True) or not _linhas_lrc_local(
            str(getattr(candidate, "text", "") or "")
        ):
            return False  # plain nunca vence, em nenhuma hipótese
        classe_atual = self._classe_valida(classe_atual)
        if classe_atual is not None:
            # Classe PT decide antes do rank/tipo locais: classe
            # melhor sobe em qualquer rank (PT humana sobre
            # ``es+en``), classe pior nunca rebaixa a gravada
            # (``es+en`` sobre PT, monolíngue sobre bilíngue).
            # Mesma classe cai no desempate fino daqui (EN humana
            # reserva acima de outra tradução, rank, --force).
            try:
                classe_nova = self._classe_da_candidata(candidate, assumido=assumido)
                if classe_nova != classe_atual:
                    return classe_nova < classe_atual
            except TypeError:
                pass
        atual = self._penalidade_atual(tipo_atual)
        if atual is None or better_than is None:
            # Sem teto ou sem tipo conhecido: quem decide é o hook
            # do núcleo, já com a classe (contrato novo preservado).
            nome = "_candidata_melhor" if assumido else "_candidata_final_melhor"
            args = (
                (candidate, provider_name, better_than, tipo_atual)
                if assumido
                else (candidate, better_than, tipo_atual)
            )
            return bool(
                self._super_com_forcar(
                    nome, *args, forcar=forcar, classe_atual=classe_atual
                )
            )
        penalidade = self._penalidade_candidata(candidate, assumido=assumido)
        if penalidade != atual:
            return penalidade < atual  # sobe sem force; nunca rebaixa
        rank = lyrics_source_rank(
            getattr(candidate, "source", ""),
            bilingual=bool(getattr(candidate, "bilingual", False)),
            translation_kind=getattr(candidate, "translation_kind", ""),
        )
        if rank is None:
            rank = getattr(self, "PROVIDER_RANKS", {}).get(provider_name, better_than)
        return rank <= better_than if forcar else rank < better_than

    def _candidata_melhor(
        self,
        candidate: Any,
        provider_name: str,
        better_than: Any,
        tipo_atual: str,
        forcar: bool = False,
        classe_atual: Any = None,
    ) -> bool:
        return self._comparar_candidata(
            candidate,
            provider_name,
            better_than,
            tipo_atual,
            forcar,
            assumido=True,
            classe_atual=classe_atual,
        )

    def _candidata_final_melhor(
        self,
        candidate: Any,
        better_than: Any,
        tipo_atual: str,
        forcar: bool = False,
        classe_atual: Any = None,
    ) -> bool:
        return self._comparar_candidata(
            candidate,
            "",
            better_than,
            tipo_atual,
            forcar,
            assumido=False,
            classe_atual=classe_atual,
        )

    def _inject_metadata(self, *args: Any, **kwargs: Any) -> Any:
        # Regra absoluta na gravação embutida: plain não entra,
        # linhas plain misturadas saem, tradução plain separada
        # não vira campo e TTML plain não é gravado. Word-sync
        # false = linha por linha; true preserva marcas da fonte.
        args_lista: list[Any] = list(args)
        if len(args_lista) >= 2:
            limpo = _texto_ja_limpo(args_lista[1], word_sync=self._word_sync())
            linhas = _linhas_lrc_local(
                str(args_lista[1] or ""), word_sync=self._word_sync()
            )
            if not linhas:
                # TTML só embutido: principal vazia + documento
                # sincronizado em texto_ttml é entrega válida.
                ttml = str(kwargs.get("texto_ttml") or "")
                if str(args_lista[1] or "").strip() or "begin=" not in ttml:
                    return False
                args_lista[1] = ""
            else:
                args_lista[1] = limpo or _texto_linhas_local(linhas)
        if kwargs.get("texto_traducao"):
            linhas_traducao = _linhas_lrc_local(
                str(kwargs["texto_traducao"]), word_sync=False
            )
            if linhas_traducao:
                kwargs["texto_traducao"] = _texto_linhas_local(linhas_traducao)
            else:
                kwargs["texto_traducao"] = None
                kwargs["campo_traducao"] = None
        if kwargs.get("texto_ttml") and "begin=" not in str(kwargs["texto_ttml"]):
            kwargs["texto_ttml"] = None
            kwargs["ttml_gravado"] = False
        # Compat. núcleo publicado (<=0.10.8): ele lia
        # `self.settings.lyrics_word_sync` sem guarda e quebrava
        # quando chamado sem instância completa (`self=None` nos
        # testes/ponte, `__new__` sem `settings`). Sem settings,
        # vale o padrão linha por linha (Neutron) via shim mínimo;
        # com settings, caminho normal do núcleo.
        if getattr(self, "settings", None) is None:
            shim = object.__new__(LyricsEngine)
            shim.settings = _types.SimpleNamespace(
                lyrics_word_sync=False,
                only_synced_lyrics=True,
                lyrics_translation_layout="juntas",
                lyrics_separate_translation=False,
            )
            shim.terminal = _ui_padrao
            resultado = _nucleo.LyricsEngine._inject_metadata(
                shim, *args_lista, **kwargs
            )
        else:
            try:
                setattr(self.settings, "only_synced_lyrics", True)  # noqa: B010  # OpcoesLetra read-only no mypy, duck-typed em runtime
            except Exception:
                pass
            resultado = super()._inject_metadata(*args_lista, **kwargs)
        if resultado and args_lista:
            # Sincronizada entrou no embutido: duplicado plain
            # UNSYNCEDLYRICS sai (upgrade seguro).
            try:
                _remover_unsynced_plain_local(str(args_lista[0]))
            except Exception:
                pass
        return resultado

    def _save_lrc_file(self, *args: Any, **kwargs: Any) -> Any:
        """Sidecar .lrc só sincronizado; plain nunca é gravado."""
        args_lista: list[Any] = list(args)
        if len(args_lista) >= 2:
            limpo = _texto_ja_limpo(args_lista[1], word_sync=self._word_sync())
            linhas = _linhas_lrc_local(
                str(args_lista[1] or ""), word_sync=self._word_sync()
            )
            if not linhas:
                # TTML só embutido: principal vazia + documento
                # sincronizado em texto_ttml é entrega válida.
                ttml = str(kwargs.get("texto_ttml") or "")
                if str(args_lista[1] or "").strip() or "begin=" not in ttml:
                    return False
                args_lista[1] = ""
            else:
                args_lista[1] = limpo or _texto_linhas_local(linhas)
        metodo = getattr(super(), "_save_lrc_file", None)
        return metodo(*args_lista, **kwargs) if callable(metodo) else False

    def extract_qobuz_lyrics(
        self, lyrics_response: Any, translation_response: Any = None
    ) -> Any:
        """Como o núcleo, mas sem assumir ``en`` sem ``lang`` do Qobuz.

        O idioma sai do texto real (detecção confiante) ou do
        metadado; sem nenhum dos dois, ``unknown`` -- letra em
        português nunca nasce rotulada EN. Idem para a tradução.
        """
        resultado = super().extract_qobuz_lyrics(lyrics_response, translation_response)
        if not isinstance(resultado, dict):
            return resultado
        original = (lyrics_response or {}).get("original") or {}
        textos = [
            str(linha.get("line") or "")
            for linha in original.get("lines") or []
            if isinstance(linha, dict)
        ]
        detectado = _detectar_idioma(textos)
        meta = str(original.get("lang") or "").strip().lower()
        resultado["lang"] = (
            meta
            if detectado and detectado == _base_idioma(meta)
            else detectado or (meta if _base_idioma(meta) else "unknown")
        )
        # Regra absoluta: plain do Qobuz nunca sai da extração,
        # nem original nem tradução; synced só com versos com
        # timestamp (linhas plain misturadas saem).
        resultado["plain"] = ""
        linhas_synced = _linhas_lrc_local(
            str(resultado.get("synced") or ""), word_sync=self._word_sync()
        )
        resultado["synced"] = _texto_ja_limpo(
            resultado.get("synced"), word_sync=self._word_sync()
        ) or (_texto_linhas_local(linhas_synced) if linhas_synced else None)
        traducoes_limpas = []
        for traducao in resultado.get("translations") or []:
            if isinstance(traducao, dict):
                traducao["plain"] = ""
                linhas_traducao = _linhas_lrc_local(
                    str(traducao.get("synced") or ""), word_sync=False
                )
                traducao["synced"] = _texto_ja_limpo(
                    traducao.get("synced"), word_sync=False
                ) or (_texto_linhas_local(linhas_traducao) if linhas_traducao else None)
                if not linhas_traducao:
                    continue
                textos_traducao = _linhas_sem_tempo(traducao.get("synced") or "")
                detectado_traducao = _detectar_idioma(textos_traducao)
                meta_traducao = str(traducao.get("language") or "").strip().lower()
                traducao["language"] = (
                    meta_traducao
                    if detectado_traducao
                    and detectado_traducao == _base_idioma(meta_traducao)
                    else detectado_traducao
                    or (meta_traducao if _base_idioma(meta_traducao) else "unknown")
                )
                traducoes_limpas.append(traducao)
        resultado["translations"] = traducoes_limpas
        return resultado

    # Cada provedor devolve a candidata já com o idioma corrigido
    # pelo texto e a duração validada contra a faixa (ver
    # _validar_candidata): a cascata, a tradução automática e o
    # bilíngue decidem pelo idioma real, e gravação de outra
    # duração não vence como certa.
    def _provider_qobuz(self, query: Any) -> Any:
        return self._validar_local(super()._provider_qobuz(query), query)

    def _provider_lrcred(self, query: Any) -> Any:
        """LrcRed local: identidade forte vence duração divergente.

        Direto por ISRC e busca ``search.json``: forte composta
        (ISRC/UPC exato + título/versão + artista) aceita mesmo
        com duração do catálogo divergente (PRISCILLA -- HIGH
        2:12 vs 2:28); sem identidade forte, a tolerância de
        duração recusa. TTML plain é recusado sempre; palavra/
        linha e tradução no mesmo timestamp valem como nas
        outras fontes (``_validar_local``).
        """
        adapter = getattr(self, "_extra_providers", None)
        if adapter is None or not hasattr(adapter, "_ttml_candidate"):
            return self._validar_local(super()._provider_lrcred(query), query)

        def _query_sem_duracao() -> Any:
            from dataclasses import replace as _replace

            try:
                return _replace(query, duration=None)
            except Exception:
                dados = dict(getattr(query, "__dict__", {}) or {})
                dados["duration"] = None
                return _types.SimpleNamespace(**dados)

        def _candidata_ttml(texto: Any, identidade: dict[str, Any], forte: bool) -> Any:
            consulta = _query_sem_duracao() if forte else query
            try:
                candidata = adapter._ttml_candidate(
                    texto, "LrcRed", consulta, identidade=identidade
                )
            except TypeError:
                candidata = adapter._ttml_candidate(texto, "LrcRed", consulta)
                if candidata is not None:
                    for chave, valor in identidade.items():
                        try:
                            setattr(candidata, chave, valor)
                        except Exception:
                            pass
            validada = self._validar_local(candidata, query)
            if validada is not None and forte and _identidade_forte(validada, query):
                _LRCRED_FORTE.set(validada)
            return validada

        isrc = _isrc_norm(getattr(query, "isrc", ""))
        if isrc:
            resposta = adapter._get(f"https://lrc.red/s/{isrc}.ttml", timeout=10)
            if getattr(resposta, "status_code", None) == 200:
                candidata = _candidata_ttml(
                    getattr(resposta, "text", ""),
                    {
                        "isrc": isrc,
                        "track": str(getattr(query, "track", "") or ""),
                        "artist": str(getattr(query, "artist", "") or ""),
                        "album": str(getattr(query, "album", "") or ""),
                    },
                    forte=True,
                )
                if candidata is not None:
                    return candidata

        resposta = adapter._get(
            "https://lrc.red/search.json",
            params={
                "q": f"{getattr(query, 'track', '')} {getattr(query, 'artist', '')}".strip()
            },
            timeout=8,
        )
        try:
            payload = adapter._json(resposta)
        except Exception:
            payload = None
        hits = payload.get("hits", []) if isinstance(payload, dict) else []
        if not isinstance(hits, list):
            return None
        try:
            duracao_q = float(getattr(query, "duration", None) or 0)
        except (TypeError, ValueError):
            duracao_q = 0.0
        ordenados: list[tuple[int, int, float, dict[str, Any]]] = []
        for hit in hits:
            if not isinstance(hit, dict):
                continue
            isrc_hit = _isrc_norm(hit.get("isrc"))
            if not isrc_hit:
                continue
            if isrc and isrc_hit != isrc:
                continue  # ISRC diferente nunca é a gravação
            titulo = str(hit.get("title") or hit.get("track_name") or "")
            artista = str(hit.get("artist") or hit.get("artist_name") or "")
            album = str(hit.get("album") or hit.get("album_name") or "")
            try:
                _duracao_hit_bruta = hit.get("duration")
                duracao_hit = (
                    float(_duracao_hit_bruta)
                    if _duracao_hit_bruta is not None
                    else None
                )
            except (TypeError, ValueError):
                duracao_hit = None
            identidade = {
                "isrc": isrc_hit,
                "upc": str(hit.get("upc") or hit.get("barcode") or ""),
                "duration": duracao_hit,
                "track": titulo,
                "artist": artista,
                "album": album,
            }
            dummy = _types.SimpleNamespace(source="LrcRed", **identidade)
            forte = _identidade_forte(dummy, query)
            if not forte:
                # Fraca: título/versão e artista compatíveis e
                # duração dentro da tolerância do LrcRed (3 s).
                try:
                    titulo_ok = bool(
                        titulo
                        and _binilyrics_qobuz._title_parts(titulo)
                        == _binilyrics_qobuz._title_parts(
                            str(getattr(query, "track", "") or "")
                        )
                    )
                    artistas_q = _binilyrics_qobuz._artist_set(
                        str(getattr(query, "artist", "") or "")
                    )
                    artistas_c = _binilyrics_qobuz._artist_set(artista)
                except Exception:
                    titulo_ok, artistas_q, artistas_c = False, set(), set()
                if not titulo_ok or not (artistas_q & artistas_c):
                    continue
                if (
                    duracao_q > 0
                    and duracao_hit is not None
                    and abs(duracao_hit - duracao_q) > 3
                ):
                    continue
            diferenca = (
                abs(duracao_hit - duracao_q)
                if duracao_q > 0 and duracao_hit is not None
                else 999.0
            )
            album_q = str(getattr(query, "album", "") or "").strip().lower()
            album_exato = bool(album and album_q and album.strip().lower() == album_q)
            ordenados.append(
                (0 if forte else 1, 0 if album_exato else 1, diferenca, identidade)
            )
        for _prioridade, _album, _diferenca, identidade in sorted(
            ordenados, key=lambda item: (item[0], item[1], item[2])
        )[:5]:
            forte = _prioridade == 0
            resposta_doc = adapter._get(
                f"https://lrc.red/s/{identidade['isrc']}.ttml", timeout=10
            )
            if getattr(resposta_doc, "status_code", None) != 200:
                continue
            candidata = _candidata_ttml(
                getattr(resposta_doc, "text", ""), identidade, forte=forte
            )
            if candidata is not None:
                return candidata
        return None

    def _provider_betterlyrics(self, query: Any) -> Any:
        return self._validar_local(super()._provider_betterlyrics(query), query)

    def _provider_binilyrics(self, query: Any) -> Any:
        return self._validar_local(super()._provider_binilyrics(query), query)

    def _provider_musixmatch(self, query: Any) -> Any:
        return self._validar_local(super()._provider_musixmatch(query), query)

    def _provider_unison(self, query: Any) -> Any:
        return self._validar_local(super()._provider_unison(query), query)

    def _provider_lyricsplus(self, query: Any) -> Any:
        return self._validar_local(super()._provider_lyricsplus(query), query)

    def _provider_simpmusic(self, query: Any) -> Any:
        return self._validar_local(super()._provider_simpmusic(query), query)

    def _provider_lrclib(self, query: Any) -> Any:
        return self._validar_local(super()._provider_lrclib(query), query)

    def _provider_kugou(self, query: Any) -> Any:
        return self._validar_local(super()._provider_kugou(query), query)

    def _provider_megalobiz(self, query: Any) -> Any:
        return self._validar_local(super()._provider_megalobiz(query), query)

    @staticmethod
    def _delivery_message(
        candidate: Any,
        embed_lyrics: Any,
        save_lrc: Any,
        ok: Any,
        ident: str = "",
        terminal: Any = None,
        save_ttml: Any = False,
        embedded_ttml: Any = False,
    ) -> Any:
        # Rótulo da letra igual em sucesso e falha: bilíngue diz
        # `BILINGUAL · sincronizadas · via X`, sem bilíngue só
        # `sincronizadas · via X`. O núcleo publicado omite o
        # BILINGUAL na falha de gravar; ponte local até o núcleo
        # igualar (sucesso continua direto do núcleo).
        if ok or not getattr(candidate, "bilingual", False):
            return _nucleo.LyricsEngine._delivery_message(
                candidate,
                embed_lyrics,
                save_lrc,
                ok,
                ident,
                terminal,
                save_ttml=save_ttml,
                embedded_ttml=embedded_ttml,
            )
        terminal = terminal or _ui_padrao
        nome = f" {ident}" if ident else ""
        ramo = f" {terminal.tree_last()} "
        return "error", terminal.tail(
            f"{ramo}Falha ao gravar letras:{nome}",
            terminal.join_meta("BILINGUAL", "sincronizadas", f"via {candidate.source}"),
        )

    def _deliver(
        self,
        file_path: Any,
        candidate: Any,
        result: Any,
        embed_lyrics: Any = True,
        save_lrc: Any = False,
        dry_run: bool = False,
        save_ttml: Any = False,
        destinos: Any = None,
        lyrics_separate_translation: bool | None = None,
        forcar: bool = False,
        **kwargs: Any,
    ) -> Any:
        # Assinatura nova explícita (destinos/layout/force do
        # núcleo): o adaptador legado do núcleo não envolve este
        # override, e núcleo antigo recebe só os parâmetros que
        # declara (filtro na chamada ao super, abaixo).
        # Tradução não pedida (`lyrics_translation_lang` vazio, ex.:
        # `fetch_translation = false`) não entra nem como campo
        # `LYRICS-<LANG>`/TTML: o núcleo preserva a única tradução
        # inequívoca do TTML da fonte na estruturada, mas aqui a
        # escolha do usuário manda. Principal já intercalada
        # (idioma ``orig+trad``) fica como está.
        # Idioma pelo texto real antes de gravar COMMENT/tags/campo/
        # TTML e de preencher o resultado (resumo/report/Atalho).
        # Sem estruturada, deriva a do núcleo quando inequívoca p/
        # separar original/tradução; candidata falsa não quebra.
        # Regra absoluta na entrega: plain não grava nada.
        if getattr(self, "settings", None) is not None:
            try:
                setattr(self.settings, "only_synced_lyrics", True)  # noqa: B010  # OpcoesLetra read-only no mypy, duck-typed em runtime
            except Exception:
                pass
        if getattr(candidate, "estruturada", None) is None:
            try:
                derivada = self._estruturada_da_candidata(candidate)
            except Exception:
                derivada = None
            if derivada is not None:
                from dataclasses import replace as _replace_candidata

                try:
                    candidate = _replace_candidata(candidate, estruturada=derivada)
                except Exception:
                    pass
        candidate = corrigir_idioma_candidata(candidate)
        candidate = _normalizar_candidata(candidate, None, word_sync=self._word_sync())
        if candidate is None:
            if isinstance(result, dict):
                result["success"] = False
                result["synchronized"] = False
            return False
        quer_traducao = bool(
            getattr(self.settings, "lyrics_translation_lang", "") or ""
        )
        estruturada = getattr(candidate, "estruturada", None)
        idioma = str(getattr(candidate, "language", "") or "")
        if (
            not quer_traducao
            and estruturada is not None
            and getattr(estruturada, "tem_traducao", False)
        ):
            from dataclasses import replace

            linhas = tuple(
                replace(linha, traducao=None) for linha in estruturada.linhas
            )
            candidate = replace(
                candidate,
                # Tradução não pedida não entra nem intercalada:
                # principal volta a ser só o original sincronizado.
                text=_texto_original(
                    estruturada,
                    com_palavras=bool(
                        self._word_sync()
                        and _re.search(r"<\d{1,3}:\d{2}", candidate.text)
                    ),
                )
                or candidate.text,
                language=idioma.split("+")[0] or candidate.language,
                bilingual=False,
                translation_kind="",
                estruturada=replace(
                    estruturada,
                    linhas=linhas,
                    idioma_traducao="",
                    tipo_traducao="",
                ),
            )
            candidate = _normalizar_candidata(
                candidate, None, word_sync=self._word_sync()
            )
            if candidate is None:
                if isinstance(result, dict):
                    result["success"] = False
                    result["synchronized"] = False
                return False
        # Campo pré-existente fica sem --force; campo que a entrega
        # criar em juntas (núcleo antigo) é duplicata gerenciada e
        # sai na conversão abaixo. Snapshot antes de gravar.
        campo_antes = False
        try:
            from qobuz_dl.letras.conversao_lrc import _valores_campo

            campo_antes = bool(_valores_campo(str(file_path)))
        except Exception:
            campo_antes = False
        _entrega: dict[str, Any] = {
            "embed_lyrics": embed_lyrics,
            "save_lrc": save_lrc,
            "dry_run": dry_run,
            "save_ttml": save_ttml,
            "destinos": destinos,
            "lyrics_separate_translation": lyrics_separate_translation,
            "forcar": forcar,
            **kwargs,
        }
        _super_deliver = super()._deliver
        try:
            _params = list(_inspect.signature(_super_deliver).parameters.values())
        except (TypeError, ValueError):
            _params = []
        if _params and not any(
            parametro.kind is _inspect.Parameter.VAR_KEYWORD for parametro in _params
        ):
            _aceitos = {parametro.name for parametro in _params}
            _entrega = {
                nome: valor for nome, valor in _entrega.items() if nome in _aceitos
            }
        resultado = _super_deliver(file_path, candidate, result, **_entrega)
        if resultado and not dry_run:
            # Upgrade seguro pós-entrega nos destinos escolhidos:
            # campo/TTML/sidecar plain só saem com substituta
            # sincronizada; UNSYNCED plain sai se o embutido
            # sincronizado entrou. Sem substituta, nada é apagado.
            try:
                from qobuz_dl.letras.conversao_lrc import (
                    converter_letra_existente,
                )

                formato = str(
                    getattr(destinos, "formato", "")
                    or getattr(self.settings, "lyrics_format", "")
                    or "lrc"
                )
                local = str(
                    getattr(destinos, "local", "")
                    or getattr(self.settings, "lyrics_location", "")
                    or "embutida"
                )
                # Reserva TTML guardada completa o TTML depois da
                # entrega do LRC: a conversão pós-entrega não pode
                # derivar um TTML da candidata com offset antes dela
                # (ele protegeria o destino e a reserva EN humana
                # nunca entraria).
                if (
                    formato == "ambos"
                    and (_CASCATA.get() or {}).get("reserva_ttml") is not None
                ):
                    formato = "lrc"
                forcar_entrega = bool(forcar)
                converter_letra_existente(
                    str(file_path),
                    formato=formato,
                    local=local,
                    word_sync=self._word_sync(),
                    idioma_alvo=str(
                        getattr(self.settings, "lyrics_translation_lang", "pt") or ""
                    ).split("-")[0],
                    only_synced=True,
                    layout=self._layout_traducao(),
                    forcar=forcar_entrega,
                    migrar_layout=True,
                    remover_campo_exato=bool(forcar_entrega or not campo_antes),
                )
                # Resultado reflete o arquivo final: em juntas o
                # campo que a entrega criou (núcleo antigo) saiu na
                # conversão -- translation_field não pode apontar
                # p/ campo que não existe mais.
                if isinstance(result, dict) and result.get("translation_field"):
                    from qobuz_dl.letras.conversao_lrc import _valores_campo

                    if str(result["translation_field"]).upper() not in _valores_campo(
                        str(file_path)
                    ):
                        result["translation_field"] = None
            except Exception:
                pass
        return resultado

    def fetch_and_inject(
        self, *args: Any, current_language: str = "", **kwargs: Any
    ) -> Any:
        if getattr(self, "settings", None) is not None:
            try:
                setattr(self.settings, "only_synced_lyrics", True)  # noqa: B010  # OpcoesLetra read-only no mypy, duck-typed em runtime
            except Exception:
                pass
        if "only_synced_lyrics" in kwargs:
            kwargs["only_synced_lyrics"] = True
        # ``current_language`` é extra local (idioma da letra já
        # gravada, ex.: ``es+en``): o núcleo só recebe o tipo, e sem
        # o idioma a hierarquia não sabe que EN humana está abaixo
        # de PT. Vai no contexto da cascata, nunca p/ o núcleo.
        token = _CASCATA.set(
            {"idioma_atual": str(current_language or ""), "reserva": None}
        )
        try:
            return self._fetch_and_inject_local(*args, **kwargs)
        finally:
            _CASCATA.reset(token)

    def _fetch_and_inject_local(self, *args: Any, **kwargs: Any) -> Any:
        # Quiet/Atalho da UI valem p/ as linhas da letra mesmo quando
        # quem chama não passa quiet: linha intermediária de letra não
        # vaza p/ o resultado do Atalho (só o resumo total) nem p/ o
        # log do --quiet. Erro de letra no Atalho some via
        # `ui.tagged_lines` (gate do modo), sem tocar o núcleo.
        if getattr(_ui_padrao.estado, "quiet", False) or getattr(
            _ui_padrao.estado, "atalho", False
        ):
            kwargs["quiet"] = True
        # API nova do núcleo (prazo total/reserva e evento de provedor,
        # ultra-core 0.10.8 já publicado): repassa só se a assinatura
        # instalada aceita; com o núcleo antigo (0.10.6) os argumentos
        # novos são descartados e vale o `network_budget` por fonte
        # de sempre, sem erro.
        # Layout da tradução p/ o núcleo novo; núcleo antigo ignora
        # (a ponte local na entrega aplica juntas/separadas).
        if "lyrics_separate_translation" not in kwargs:
            kwargs["lyrics_separate_translation"] = (
                self._layout_traducao() == "separadas"
            )
        _novos = {
            nome: kwargs.pop(nome)
            for nome in (
                "total_budget",
                "on_provider",
                "forcar",
                "lyrics_separate_translation",
            )
            if nome in kwargs
        }
        if _novos:
            import inspect as _inspect

            _params: Mapping[str, _inspect.Parameter]
            try:
                _params = _inspect.signature(super().fetch_and_inject).parameters
            except (TypeError, ValueError):  # pragma: no cover
                _params = {}
            for nome, valor in _novos.items():
                if nome in _params:
                    kwargs[nome] = valor
        return super().fetch_and_inject(*args, **kwargs)

    # ------------------------------------------------------------------
    # Pré-busca da letra junto do download do áudio (paridade tidal):
    # a cascata de provedores (rede, tradução automática incluída) roda
    # enquanto o áudio baixa; só a ENTREGA (gravar no arquivo já com
    # tags + linhas da árvore) espera o pós-processamento. Sem isso, a
    # letra externa só começava depois do áudio e somava inteira ao
    # tempo da faixa, no sequencial e no paralelo.
    #
    # Mecanismo: captura por thread dos dois pontos de saída da
    # cascata do núcleo (`_entregar_letra`/`_avisar_sem_letra`). Na
    # pré-busca nada é gravado nem impresso; a candidata vencedora (já
    # com tradução) e o resultado ficam guardados e
    # `entregar_letra_prefetch` reproduz a entrega no pós, com as
    # mesmas linhas de sempre. Núcleo sem esses pontos (versão
    # futura/antiga incompatível): a pré-busca devolve None e quem
    # chama cai no `fetch_and_inject` normal, sem erro.
    # ------------------------------------------------------------------
    def _captura_prefetch(self) -> Any:
        local = self.__dict__.get("_prefetch_local")
        if local is None:  # motor criado sem __init__ (teste/duck-type)
            import threading as _threading

            local = _threading.local()
            self.__dict__["_prefetch_local"] = local
        return local

    def _completar_ttml_reserva(
        self, file_path: Any, result: Any, reserva: Any, destino: Any
    ) -> None:
        """Grava só o TTML da reserva guardada (formato ``ambos``).

        A candidata preferida no LRC não gerava TTML (offset); sem
        isto o TTML sairia com a tradução de reserva nos dois
        formatos ou não sairia. Destino TTML fora da escolha, TTML
        já entregue ou núcleo sem destinos exatos: nada a fazer.
        """
        if reserva is None or not isinstance(result, dict):
            return
        # TTML já entregue pode ser pior que a reserva (ex.: a
        # candidata PT com offset gerou TTML só do original): a
        # proteção por destino abaixo decide, não o indicador.
        try:
            _fp, _embed, _lrc, dry, save_ttml, destinos, *_extras = destino
        except (TypeError, ValueError):
            return
        ttml_embutida = bool(getattr(destinos, "ttml_embutida", False))
        ttml_arquivo = bool(getattr(destinos, "ttml_arquivo", save_ttml))
        if not (ttml_embutida or ttml_arquivo):
            return
        exatos = getattr(_nucleo, "_DestinosExatos", None)
        entregar = getattr(super(), "_deliver", None)
        if exatos is None or not callable(entregar):
            return
        # TTML já gravado melhor/igual que a reserva (ex.: PT
        # humana do Qobuz) é preservado por destino: proteger o
        # embutido não cancela a gravação do arquivo, e vice-versa.
        protegidos = self._ttml_existente_preservar(
            file_path, reserva, ttml_embutida, ttml_arquivo
        )
        ttml_embutida = ttml_embutida and "embutida" not in protegidos
        ttml_arquivo = ttml_arquivo and "arquivo" not in protegidos
        if not (ttml_embutida or ttml_arquivo):
            return
        # Resultado separado: idioma/fonte/tipo do resultado são os
        # do LRC entregue; só os indicadores do TTML são mesclados
        # (senão o retroativo lia es+en e desfazia a melhora do LRC).
        resultado_ttml: dict[str, Any] = {
            "embedded": False,
            "saved_external": False,
            "success": False,
        }
        entregar(
            file_path,
            reserva,
            resultado_ttml,
            embed_lyrics=False,
            save_lrc=False,
            dry_run=bool(dry),
            save_ttml=True,
            destinos=exatos(
                _lrc_embutida=False,
                _lrc_arquivo=False,
                _ttml_embutida=ttml_embutida,
                _ttml_arquivo=ttml_arquivo,
                formato="ambos",
                local=str(getattr(destinos, "local", "ambos") or "ambos"),
            ),
        )
        for chave in ("saved_ttml", "embedded_ttml"):
            if resultado_ttml.get(chave):
                result[chave] = True
        if result.get("embedded_ttml"):
            result["embedded"] = True

    def _ttml_existente_preservar(
        self,
        file_path: Any,
        reserva: Any,
        ttml_embutida: bool,
        ttml_arquivo: bool,
    ) -> set[str]:
        """Destinos TTML gravados melhor/igual que a reserva."""
        textos: dict[str, list[str]] = {"embutida": [], "arquivo": []}
        caminho = str(file_path or "")
        if ttml_embutida and caminho:
            try:
                if caminho.lower().endswith(".flac"):
                    textos["embutida"].extend(
                        str(v or "") for v in (FLAC(caminho).get("LYRICS_TTML") or [])
                    )
                elif caminho.lower().endswith(".mp3"):
                    textos["embutida"].extend(
                        str(frame.text[0])
                        for frame in ID3(caminho).getall("TXXX")
                        if frame.desc == "LYRICS_TTML" and frame.text
                    )
            except Exception:
                textos["embutida"] = ["<ilegivel>"]
        if ttml_arquivo and caminho:
            try:
                with open(
                    caminho.rsplit(".", 1)[0] + ".ttml",
                    encoding="utf-8",
                    errors="ignore",
                ) as arquivo:
                    textos["arquivo"].append(arquivo.read())
            except OSError:
                pass
        classe_reserva = self._penalidade_candidata(reserva, assumido=False)
        rank_reserva = lyrics_source_rank(
            getattr(reserva, "source", ""),
            bilingual=bool(getattr(reserva, "bilingual", False)),
            translation_kind=getattr(reserva, "translation_kind", "") or "",
        )
        protegidos: set[str] = set()
        for destino_ttml, textos_destino in textos.items():
            for texto in textos_destino:
                if not texto.strip():
                    continue
                try:
                    from qobuz_dl.letras.binilyrics import (
                        parse_ttml,
                        translation_is_automatic,
                    )

                    documento = parse_ttml(texto)
                except Exception:
                    protegidos.add(destino_ttml)  # ilegível: preserva
                    break
                traducoes = [
                    idioma
                    for idioma, valores in (documento.translations or {}).items()
                    if valores
                ]
                # Documento multilíngue: vale a melhor tradução
                # (PT humana pode ser a segunda, após alemão).
                opcoes = [
                    (
                        self._penalidade(
                            idioma,
                            "automatica"
                            if translation_is_automatic(documento, idioma)
                            else "humana",
                            original=str(documento.language or ""),
                        ),
                        "automatica"
                        if translation_is_automatic(documento, idioma)
                        else "humana",
                    )
                    for idioma in traducoes
                ] or [
                    (
                        self._penalidade(
                            "", "nenhuma", original=str(documento.language or "")
                        ),
                        "nenhuma",
                    )
                ]
                classe, tipo = min(opcoes)
                if classe < classe_reserva:
                    protegidos.add(destino_ttml)
                    break
                if classe == classe_reserva:
                    marca = _re.search(r"<!--\s*ultra-core:fonte=(.*?)\s*-->", texto)
                    rank = lyrics_source_rank(
                        marca.group(1).strip() if marca else "",
                        bilingual=bool(traducoes),
                        translation_kind=tipo,
                    )
                    if rank is None or rank_reserva is None or rank <= rank_reserva:
                        protegidos.add(destino_ttml)
                        break
        return protegidos

    def _ttml_destinos_textos(self, file_path: Any, destino: Any) -> dict[str, str]:
        """Texto TTML atual por destino (embutida/arquivo)."""
        try:
            _fp, _embed, _lrc, _dry, save_ttml, destinos, *_extras = destino
        except (TypeError, ValueError):
            return {}
        caminho = str(file_path or "")
        textos: dict[str, str] = {}
        if caminho and bool(getattr(destinos, "ttml_embutida", False)):
            try:
                if caminho.lower().endswith(".flac"):
                    valores = FLAC(caminho).get("LYRICS_TTML") or []
                    if valores:
                        textos["embutida"] = str(valores[0] or "")
                elif caminho.lower().endswith(".mp3"):
                    for frame in ID3(caminho).getall("TXXX"):
                        if frame.desc == "LYRICS_TTML" and frame.text:
                            textos["embutida"] = str(frame.text[0])
                            break
            except Exception:
                pass
        if caminho and bool(getattr(destinos, "ttml_arquivo", save_ttml)):
            try:
                with open(
                    caminho.rsplit(".", 1)[0] + ".ttml",
                    encoding="utf-8",
                    errors="ignore",
                ) as arquivo:
                    textos["arquivo"] = arquivo.read()
            except OSError:
                pass
        return textos

    def _mesclar_traducoes_ttml(
        self, file_path: Any, destino: Any, antes: dict[str, str]
    ) -> None:
        """Preserva traduções humanas extras do TTML anterior.

        TTML multilíngue (pt automática + de humana) substituído
        pela versão pt humana não pode apagar a de humana: mescla
        as traduções humanas ausentes no novo documento quando as
        chaves de linha alinham.
        """
        if not antes:
            return
        depois = self._ttml_destinos_textos(file_path, destino)
        caminho = str(file_path or "")
        for nome, texto_antes in antes.items():
            texto_depois = depois.get(nome, "")
            if not texto_antes.strip() or not texto_depois.strip():
                continue
            mesclado = _mesclar_ttml_textos(texto_antes, texto_depois)
            if mesclado is None or mesclado == texto_depois:
                continue
            try:
                if nome == "arquivo":
                    from qobuz_dl.downloads.fileio import atomic_write_text

                    atomic_write_text(caminho.rsplit(".", 1)[0] + ".ttml", mesclado)
                elif caminho.lower().endswith(".flac"):
                    audio = FLAC(caminho)
                    audio["LYRICS_TTML"] = [mesclado]
                    audio.save()
                elif caminho.lower().endswith(".mp3"):
                    from mutagen.id3 import TXXX

                    tags = ID3(caminho)
                    tags.delall("TXXX:LYRICS_TTML")
                    tags.add(
                        TXXX(
                            encoding=3,
                            desc="LYRICS_TTML",
                            text=[mesclado],
                        )
                    )
                    tags.save()
            except Exception:
                continue

    def _entregar_letra(self, candidate: Any, result: Any, _tw: Any, _ident: Any, track: Any, limitadas: Any, destino: Any) -> Any:  # fmt: skip
        candidate = _normalizar_candidata(candidate, None, word_sync=self._word_sync())
        if candidate is None:
            if isinstance(result, dict):
                result["success"] = False
                result["synchronized"] = False
            return self._avisar_sem_letra(result, _tw, _ident, None, limitadas)
        captura = getattr(self._captura_prefetch(), "atual", None)
        estado = _CASCATA.get() or {}
        if captura is not None:
            captura.update(
                tipo="entrega",
                candidate=candidate,
                result=result,
                ident=_ident,
                track=track,
                limitadas=list(limitadas or []),
                destino=destino,
                reserva_ttml=estado.get("reserva_ttml"),
            )
            return result
        ttml_antes = self._ttml_destinos_textos(destino[0], destino)
        entregue = super()._entregar_letra(
            candidate, result, _tw, _ident, track, limitadas, destino
        )
        reserva_ttml = estado.pop("reserva_ttml", None)
        if reserva_ttml is not None:
            self._completar_ttml_reserva(destino[0], result, reserva_ttml, destino)
        self._mesclar_traducoes_ttml(destino[0], destino, ttml_antes)
        return entregue

    def _avisar_sem_letra(self, result: Any, _tw: Any, _ident: Any, last_error: Any, limitadas: Any) -> Any:  # fmt: skip
        captura = getattr(self._captura_prefetch(), "atual", None)
        if captura is not None:
            captura.update(
                tipo="sem_letra",
                result=result,
                ident=_ident,
                last_error=last_error,
                limitadas=list(limitadas or []),
            )
            # O resultado final carrega o erro, igual ao caminho normal
            # (o aviso em si só sai na entrega, no pós).
            if last_error is not None:
                result["error"] = str(last_error)
            return None
        return super()._avisar_sem_letra(result, _tw, _ident, last_error, limitadas)

    def buscar_letra_prefetch(self, **kwargs: Any) -> Any:
        """Busca a letra sem gravar/imprimir; devolve a captura ou None.

        Mesmos argumentos de `fetch_and_inject` (o `file_path` é só o
        destino futuro). None = pré-busca indisponível nesta versão do
        núcleo; quem chama usa o caminho normal no pós.
        """
        if not (
            hasattr(_nucleo.LyricsEngine, "_entregar_letra")
            and hasattr(_nucleo.LyricsEngine, "_avisar_sem_letra")
        ):  # pragma: no cover - núcleo incompatível
            return None
        captura: dict[str, Any] = {}
        local = self._captura_prefetch()
        anterior = getattr(local, "atual", None)
        local.atual = captura
        try:
            kwargs["quiet"] = True
            kwargs["buffer_output"] = True
            self.fetch_and_inject(**kwargs)
        finally:
            local.atual = anterior
        return captura or None

    def entregar_letra_prefetch(
        self, captura: Any, *, file_path: Any, buffer_output: bool = False
    ) -> Any:
        """Entrega a captura da pré-busca no arquivo final (pós).

        Reproduz as linhas do caminho normal (limite de requisições,
        `Letras: ... via <fonte>`, sem-letra/erro) na ordem da árvore,
        respeitando quiet/Atalho. Devolve o mesmo dict de resultado de
        `fetch_and_inject`.
        """
        linhas: list[Any] = []
        quiet = bool(
            getattr(_ui_padrao.estado, "quiet", False)
            or getattr(_ui_padrao.estado, "atalho", False)
        )

        def _tw(kind: Any, msg: Any) -> None:
            if quiet and kind != "error":
                return
            formatadas = self.terminal.tagged_lines(kind, msg)
            if buffer_output:
                linhas.extend(formatadas)
            else:
                for linha in formatadas:
                    tqdm.write(linha)

        try:
            if captura.get("tipo") == "entrega":
                candidata = _normalizar_candidata(
                    captura.get("candidate"), None, word_sync=self._word_sync()
                )
                if candidata is None:
                    resultado_sem = captura.get("result") or {}
                    if isinstance(resultado_sem, dict):
                        resultado_sem["success"] = False
                        resultado_sem["synchronized"] = False
                    super()._avisar_sem_letra(
                        resultado_sem,
                        _tw,
                        captura.get("ident", ""),
                        None,
                        captura.get("limitadas", []),
                    )
                    return resultado_sem
                # Destino do núcleo: (arquivo, embed, save_lrc, dry,
                # save_ttml, destinos[, separate, forcar]) -- só o
                # arquivo final e o dry mudam; layout/forçar da
                # captura seguem p/ a entrega.
                destino_lista = list(captura["destino"])
                destino_lista[0] = file_path
                if len(destino_lista) > 3:
                    destino_lista[3] = False
                destino = tuple(destino_lista)
                ttml_antes = self._ttml_destinos_textos(file_path, destino)
                # A reserva TTML da pré-busca precisa estar no
                # contexto durante a entrega, p/ a conversão
                # pós-entrega não derivar TTML antes dela.
                token_cascata = _CASCATA.set(
                    {
                        "idioma_atual": "",
                        "reserva": None,
                        "reserva_ttml": captura.get("reserva_ttml"),
                    }
                )
                try:
                    entregue = super()._entregar_letra(
                        candidata,
                        captura["result"],
                        _tw,
                        captura["ident"],
                        captura["track"],
                        captura["limitadas"],
                        destino,
                    )
                finally:
                    _CASCATA.reset(token_cascata)
                self._completar_ttml_reserva(
                    file_path,
                    captura["result"],
                    captura.get("reserva_ttml"),
                    destino,
                )
                self._mesclar_traducoes_ttml(file_path, destino, ttml_antes)
                return entregue
            result = captura["result"]
            super()._avisar_sem_letra(
                result,
                _tw,
                captura["ident"],
                captura.get("last_error"),
                captura["limitadas"],
            )
            return result
        finally:
            if linhas:
                with self.terminal.print_lock:
                    for linha in linhas:
                        tqdm.write(linha)


class _ModuloShim(_types.ModuleType):
    """Propaga atribuições ao módulo do núcleo.

    Quem faz `lyrics_engine.MIN_PAUSE_DURATION_MS = ...` (scripts
    manuais) ou troca `FLAC`/`ID3` em teste espera afetar o motor; como
    o motor agora vive em `ultra_core.letras.engine`, a atribuição é
    espelhada lá. Os nomes com padrão próprio do qobuz ficam de fora.
    """

    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if nome not in {
            "LyricsEngine",
            "USER_AGENT_PADRAO",
            "ENV_MXM_TRADUCAO",
            "ENV_MXM_ISRC",
        } and hasattr(_nucleo, nome):
            setattr(_nucleo, nome, valor)


_sys.modules[__name__].__class__ = _ModuloShim
