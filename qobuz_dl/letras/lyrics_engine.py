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
  `OpcoesLetra`, como antes.

As constantes `ENV_MXM_*` mantêm os nomes antigos
(`QOBUZ_DL_MXM_*`); o núcleo aceita os dois nomes. Remover este shim
numa versão futura, quando os imports apontarem direto para
`ultra_core` e os padrões forem injetados na chamada.
"""

from __future__ import annotations

import re as _re
import sys as _sys
import types as _types
from typing import Any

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
from qobuz_dl.http_download import make_sync_client
from qobuz_dl.letras import binilyrics as _binilyrics_qobuz  # noqa: F401  (guarda de duração no select_candidate do núcleo)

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


def _validar_candidata(candidate: Any, query: Any) -> Any:
    """Idioma corrigido + duração validada; divergente -> None."""
    if not _candidata_cabe_na_faixa(candidate, query):
        return None
    return corrigir_idioma_candidata(candidate)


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
        return replace(
            candidate,
            text=novo_texto,
            language=novo_idioma,
            bilingual=novo_bilingue,
            translation_kind=novo_tipo,
            estruturada=nova_estruturada,
        )
    except Exception:  # candidata falsa/duck-typed de teste: não quebra
        return candidate


class LyricsEngine(_nucleo.LyricsEngine):
    """Motor de letras do núcleo com os padrões do qobuz-dl-ultra."""

    def __init__(
        self,
        genius_token: Any = None,
        session: Any = None,
        settings: Any = None,
        user_agent: Any = None,
        terminal: Any = None,
    ) -> None:
        owns_session = session is None
        if owns_session:
            session = make_sync_client(follow_redirects=True)
        super().__init__(
            genius_token=genius_token,
            session=session,
            settings=settings,
            user_agent=user_agent or USER_AGENT_PADRAO,
            terminal=terminal or _ui_padrao,
        )
        # A sessão foi criada aqui (não veio de fora): `close()` deve
        # fechá-la, como acontecia antes da extração.
        self._owns_session = owns_session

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
        for traducao in resultado.get("translations") or []:
            if isinstance(traducao, dict):
                textos_traducao = _linhas_sem_tempo(
                    traducao.get("synced") or traducao.get("plain") or ""
                )
                detectado_traducao = _detectar_idioma(textos_traducao)
                meta_traducao = str(traducao.get("language") or "").strip().lower()
                traducao["language"] = (
                    meta_traducao
                    if detectado_traducao
                    and detectado_traducao == _base_idioma(meta_traducao)
                    else detectado_traducao
                    or (meta_traducao if _base_idioma(meta_traducao) else "unknown")
                )
        return resultado

    # Cada provedor devolve a candidata já com o idioma corrigido
    # pelo texto e a duração validada contra a faixa (ver
    # _validar_candidata): a cascata, a tradução automática e o
    # bilíngue decidem pelo idioma real, e gravação de outra
    # duração não vence como certa.
    def _provider_qobuz(self, query: Any) -> Any:
        return _validar_candidata(super()._provider_qobuz(query), query)

    def _provider_lrcred(self, query: Any) -> Any:
        return _validar_candidata(super()._provider_lrcred(query), query)

    def _provider_betterlyrics(self, query: Any) -> Any:
        return _validar_candidata(super()._provider_betterlyrics(query), query)

    def _provider_binilyrics(self, query: Any) -> Any:
        return _validar_candidata(super()._provider_binilyrics(query), query)

    def _provider_musixmatch(self, query: Any) -> Any:
        return _validar_candidata(super()._provider_musixmatch(query), query)

    def _provider_unison(self, query: Any) -> Any:
        return _validar_candidata(super()._provider_unison(query), query)

    def _provider_lyricsplus(self, query: Any) -> Any:
        return _validar_candidata(super()._provider_lyricsplus(query), query)

    def _provider_simpmusic(self, query: Any) -> Any:
        return _validar_candidata(super()._provider_simpmusic(query), query)

    def _provider_lrclib(self, query: Any) -> Any:
        return _validar_candidata(super()._provider_lrclib(query), query)

    def _provider_kugou(self, query: Any) -> Any:
        return _validar_candidata(super()._provider_kugou(query), query)

    def _provider_megalobiz(self, query: Any) -> Any:
        return _validar_candidata(super()._provider_megalobiz(query), query)

    def _deliver(
        self, file_path: Any, candidate: Any, result: Any, *args: Any, **kwargs: Any
    ) -> Any:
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
        quer_traducao = bool(
            getattr(self.settings, "lyrics_translation_lang", "") or ""
        )
        estruturada = getattr(candidate, "estruturada", None)
        idioma = str(getattr(candidate, "language", "") or "")
        if (
            not quer_traducao
            and estruturada is not None
            and getattr(estruturada, "tem_traducao", False)
            and "+" not in idioma
        ):
            from dataclasses import replace

            linhas = tuple(
                replace(linha, traducao=None) for linha in estruturada.linhas
            )
            candidate = replace(
                candidate,
                bilingual=False,
                translation_kind="",
                estruturada=replace(
                    estruturada,
                    linhas=linhas,
                    idioma_traducao="",
                    tipo_traducao="",
                ),
            )
        return super()._deliver(file_path, candidate, result, *args, **kwargs)

    def fetch_and_inject(self, *args: Any, **kwargs: Any) -> Any:
        # Quiet/Atalho da UI valem p/ as linhas da letra mesmo quando
        # quem chama não passa quiet: linha intermediária de letra não
        # vaza p/ o resultado do Atalho (só o resumo total) nem p/ o
        # log do --quiet. Erro de letra no Atalho some via
        # `ui.tagged_lines` (gate do modo), sem tocar o núcleo.
        if getattr(_ui_padrao.estado, "quiet", False) or getattr(
            _ui_padrao.estado, "atalho", False
        ):
            kwargs["quiet"] = True
        return super().fetch_and_inject(*args, **kwargs)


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
