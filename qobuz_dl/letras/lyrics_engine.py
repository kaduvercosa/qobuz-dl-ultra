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

    def _deliver(
        self, file_path: Any, candidate: Any, result: Any, *args: Any, **kwargs: Any
    ) -> Any:
        # Tradução não pedida (`lyrics_translation_lang` vazio, ex.:
        # `fetch_translation = false`) não entra nem como campo
        # `LYRICS-<LANG>`/TTML: o núcleo preserva a única tradução
        # inequívoca do TTML da fonte na estruturada, mas aqui a
        # escolha do usuário manda. Principal já intercalada
        # (idioma ``orig+trad``) fica como está.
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
