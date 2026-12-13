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

import sys as _sys
import types as _types
from typing import Any

from ultra_core.letras import engine as _nucleo
from ultra_core.letras.engine import (
    logger as logger,
    LYRICS_NETWORK_BUDGET as LYRICS_NETWORK_BUDGET,
    ENV_MXM_TRADUCAO_LEGADO as ENV_MXM_TRADUCAO_LEGADO,
    ENV_MXM_ISRC_LEGADO as ENV_MXM_ISRC_LEGADO,
    LYRICS_MAX_COOLDOWN_WAIT as LYRICS_MAX_COOLDOWN_WAIT,
    MIN_PAUSE_DURATION_MS as MIN_PAUSE_DURATION_MS,
    _LRC_TIMESTAMP_RE as _LRC_TIMESTAMP_RE,
    has_lrc_timestamps as has_lrc_timestamps,
    RANK_QOBUZ_BILINGUAL as RANK_QOBUZ_BILINGUAL,
    RANK_QOBUZ_SYNCED as RANK_QOBUZ_SYNCED,
    RANK_BINILYRICS as RANK_BINILYRICS,
    RANK_MUSIXMATCH as RANK_MUSIXMATCH,
    RANK_LRCLIB as RANK_LRCLIB,
    RANK_PLAIN as RANK_PLAIN,
    lyrics_source_rank as lyrics_source_rank,
    _ARTIST_SPLIT_RE as _ARTIST_SPLIT_RE,
    _TITLE_FEAT_RE as _TITLE_FEAT_RE,
    _TITLE_VERSION_RE as _TITLE_VERSION_RE,
    _TITLE_VERSION_PAREN_RE as _TITLE_VERSION_PAREN_RE,
    _LRC_TS_CAPTURE_RE as _LRC_TS_CAPTURE_RE,
    _LAST_LINE_SLACK_S as _LAST_LINE_SLACK_S,
    MAX_QUERY_VARIANTS as MAX_QUERY_VARIANTS,
    artist_variants as artist_variants,
    title_variants as title_variants,
    query_variants as query_variants,
    _artist_with_ampersand as _artist_with_ampersand,
    lrc_fits_duration as lrc_fits_duration,
    PAUSE_SYMBOL as PAUSE_SYMBOL,
    _PAUSE_LINE_RE as _PAUSE_LINE_RE,
    _fim_confiavel as _fim_confiavel,
    pause_marks as pause_marks,
    LyricsQuery as LyricsQuery,
    LyricsCandidate as LyricsCandidate,
    LyricsResult as LyricsResult,
)
from ultra_core.letras.engine import (  # noqa: F401  (nomes usados via módulo)
    COMM,
    FLAC,
    ID3,
    ID3NoHeaderError,
    TXXX,
    USLT,
    lyricsgenius,
    binilyrics,
    lyrics_comment,
    mxm_traducao,
    tqdm,
)

from qobuz_dl import __version__
from qobuz_dl import ui as _ui_padrao
from qobuz_dl.http_download import make_sync_client

USER_AGENT_PADRAO = (
    f"qobuz-dl-ultra/{__version__} (https://github.com/kaduvercosa/qobuz-dl-ultra)"
)
ENV_MXM_TRADUCAO = "QOBUZ_DL_MXM_TRADUCAO"
ENV_MXM_ISRC = "QOBUZ_DL_MXM_ISRC"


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
