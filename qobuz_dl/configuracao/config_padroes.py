# ==============================================================================
# config_padroes.py -- tabela de configuração do qobuz-dl-ultra (Fase 4)
# ------------------------------------------------------------------------------
# A base é a tabela unificada do núcleo (`ultra_core.configuracao`:
# CHAVES_COMUNS com nome/polaridade/default únicos + migração das chaves
# antigas). Aqui ficam só as chaves deste programa (tags, hooks, desempenho)
# como "extras" e os overrides onde o padrão histórico daqui manda:
#
# - `multiple_disc_track_format`: padrão histórico (prefixa o disco), NÃO o
#   do núcleo -- trocar renomearia arquivos de quem usa o padrão;
# - `embed_art` NÃO migra de `no_cover`: aqui no_cover é "não salvar o
#   cover.jpg" (= `save_cover_file` do núcleo, invertido), e embutir a capa
#   é outra chave. A migração do núcleo (embed_art <- no_cover) mudaria o
#   comportamento de quem tem só no_cover=true;
# - chaves canônicas ligadas no lote 2 (`progress_bar`, `retries`,
#   `requests_per_minute` com padrão histórico 480/min = 8/s,
#   `playlist_folder`) são completáveis; as que o assistente pergunta
#   (`accent_color`, `folder_format`, `lyrics_translation_lang`,
#   `disable_keyring`) são aceitas/validadas no `config get/set`, mas NÃO
#   completáveis: `config completar` continua acrescentando exatamente as
#   mesmas opções de antes (CONFIG_PADROES), com os mesmos valores.
#   `delay` é lido do config (flag --delay manda), mas também não completa.
#
# Leitura com migração: a chave nova manda quando existe; a antiga continua
# sendo lida (invertida quando a polaridade mudou) quando é a única
# presente. Nenhum config.ini existente precisa mudar.
# ==============================================================================
from __future__ import annotations

import configparser
from dataclasses import replace
from typing import Any

from ultra_core.configuracao import (
    CHAVES_COMUNS,
    ChaveConfig,
    ErroConfig,
    tabela_completa,
    valor_bruto,
)
from ultra_core.configuracao import (
    faltando as _faltando_nucleo,
)
from ultra_core.configuracao import (
    validar_valor as _validar_nucleo,
)

from qobuz_dl.constants import (
    DEFAULT_FOLDER,
    DEFAULT_MULTIPLE_DISC_TRACK,
    DEFAULT_TRACK,
    DEFAULT_VARIOUS_ARTISTS_ALIASES,
)

# Ordem histórica = ordem das linhas no arquivo gerado/completado, com o
# valor que o programa já usa quando a opção falta (completar nunca muda
# comportamento). As chaves comuns ao núcleo herdam tipo/default dele;
# este dict fixa ordem e os valores deste programa.
_PADROES_QOBUZ: dict[str, str] = {
    "default_limit": "500",
    "interactive_layout": "auto",
    "interactive_sort_date": "false",
    "interactive_skip_quality": "false",
    "no_m3u": "false",
    "albums_only": "false",
    "no_fallback": "false",
    "no_database": "false",
    "smart_discography": "false",
    "playlist_dedupe": "true",
    "playlist_as_albums": "false",
    "check_storage": "true",
    # Lixeira do a-Shell/iOS (.Trash): limpeza automática segura
    # (só em iOS/a-Shell; fora disso no-op). Retenção 0-365 dias;
    # teto em MB, 0 = sem teto. ULTRA_TRASH_AUTO_CLEAN=0/1
    # sobrescreve a automática. Escolha existente nunca é
    # sobrescrita pelo completar (só completa o que falta).
    "trash_auto_clean": "true",
    "trash_retention_days": "7",
    "trash_max_size_mb": "1024",
    "write_sentinel": "true",
    "verify_after_download": "false",
    # Pasta ou arquivo do ffmpeg (estilo yt-dlp); vazio = descoberta
    # automática (PATH sem cwd, depois $APPDIR/bin no a-Shell).
    "ffmpeg_location": "",
    "progress_json": "false",
    "progress_bar": "true",
    "retries": "5",
    "requests_per_minute": "480",
    "playlist_folder": "Playlist/{playlist_title}",
    "since_date": "",
    "before_date": "",
    "blacklist": "blacklist.txt",
    "native_lang": "false",
    "max_workers": "3",
    "segment_workers": "0",
    "download_parts": "1",
    "adaptive_workers": "false",
    "pipeline": "true",
    "limit_rate": "",
    "track_format": DEFAULT_TRACK,
    "fallback_folder_format": DEFAULT_FOLDER,
    "multiple_disc_prefix": "CD",
    "multiple_disc_one_dir": "false",
    "multiple_disc_track_format": DEFAULT_MULTIPLE_DISC_TRACK,
    "continuous_track_numbers": "false",
    "legacy_charmap": "false",
    "og_cover": "true",
    "embed_art": "true",
    "no_cover": "false",
    "embedded_art_size": "org",
    "saved_art_size": "org",
    # Só letras sincronizadas é regra absoluta: plana/TTML sem
    # tempos é descartada, sem sincronizada nada de letra é
    # gravado e a existente não é apagada/rebaixada. Um `false`
    # antigo no config.ini não reabre plain (o completar só
    # acrescenta `true` quando a chave falta; o assistente
    # normaliza ao salvar e o `config set` só aceita `true`).
    "only_synced_lyrics": "true",
    # Formato x local da letra, independentes (padrão aprovado
    # lrc + embutida; TTML opcional). lyrics_ttml=true legado migra
    # p/ ambos/ambos na leitura e não entra no completar.
    "lyrics_format": "lrc",
    "lyrics_location": "embutida",
    "lyrics_word_sync": "false",
    # Layout da tradução: juntas (padrão; original+tradução
    # intercalados em LYRICS, mesmo timestamp, Neutron, sem campo
    # duplicado) ou separadas (LYRICS só original, LYRICS-<LANG> só
    # tradução). A chave de compatibilidade do núcleo
    # lyrics_separate_translation (true=separadas, false=juntas) é
    # aceita na leitura, mas quem completa é o layout -- e ele não
    # nasce por cima de um lyrics_separate_translation já gravado.
    "lyrics_translation_layout": "juntas",
    # Tradução automática opt-in (Google Tradutor web não oficial;
    # padrão desligado, igual ao tidal-dl-ultra). Com o ultra-core
    # publicado 0.9.2 a chave é extra local; no núcleo novo ela é comum.
    "lyrics_auto_translation": "false",
    "lyrics_providers": "",
    "musicbrainz": "false",
    "multi_value_tags": "false",
    "artists_with_comma": "",
    "various_artists_aliases": DEFAULT_VARIOUS_ARTISTS_ALIASES,
    "no_album_artist_tag": "false",
    "no_album_title_tag": "false",
    "no_track_artist_tag": "false",
    "no_track_title_tag": "false",
    "no_release_date_tag": "false",
    "no_media_type_tag": "false",
    "no_release_type_tag": "false",
    "no_link_tags": "false",
    "no_genre_tag": "false",
    "no_track_number_tag": "false",
    "no_track_total_tag": "false",
    "no_disc_number_tag": "false",
    "no_disc_total_tag": "false",
    "no_composer_tag": "false",
    "no_conductor_tag": "false",
    "no_ensemble_tag": "false",
    "no_work_tag": "false",
    "no_replaygain_tag": "false",
    "no_album_url_tag": "false",
    "no_explicit_tag": "false",
    "no_copyright_tag": "false",
    "no_label_tag": "false",
    "no_credits": "false",
    "no_credits_tag": "false",
    "no_upc_tag": "false",
    "no_isrc_tag": "false",
    "proxy": "",
    "events_file": "",
    "on_complete": "",
    "on_error": "",
    "on_finish": "",
    "hook_timeout": "60",
    "hook_http_timeout": "10",
    "webhook_events": "",
    "ntfy_events": "",
    "rescan": "",
    "subsonic_url": "",
    "subsonic_user": "",
    "plex_url": "",
    "plex_section": "",
    "jellyfin_url": "",
}

_COMUNS = {chave.nome: chave for chave in CHAVES_COMUNS}


def _tipo_de(valor: str) -> str:
    if valor in ("true", "false"):
        return "bool"
    if valor.isdigit():
        return "int"
    return "texto"


# Chaves só deste programa (completáveis) + nomes antigos/fora da tabela
# (aceitos no get/set e na migração, nunca completados sozinhos).
_EXTRAS_QOBUZ: tuple[ChaveConfig, ...] = tuple(
    ChaveConfig(
        nome,
        _tipo_de(valor),
        valor,
        minimo=0 if _tipo_de(valor) == "int" else None,
        maximo=365 if nome == "trash_retention_days" else None,
    )
    for nome, valor in _PADROES_QOBUZ.items()
    if nome not in _COMUNS and nome != "lyrics_translation_layout"
) + (
    # Overrides de chaves comuns (ver cabeçalho): herdam tipo/validação
    # do núcleo, mudando só default/completável/migração onde anotado.
    replace(_COMUNS["accent_color"], completavel=False),
    replace(_COMUNS["folder_format"], completavel=False),
    # track_format: padrão novo com ({version}); núcleo antigo
    # traz o template sem versão na chave comum e o completar
    # gravaria o velho por cima do padrão local.
    replace(_COMUNS["track_format"], padrao=DEFAULT_TRACK),
    replace(
        _COMUNS["multiple_disc_track_format"],
        padrao=DEFAULT_MULTIPLE_DISC_TRACK,
    ),
    replace(_COMUNS["embed_art"], antigas=()),
    replace(
        _COMUNS["save_cover_file"],
        antigas=(("no_cover", True),),
        completavel=False,
    ),
    replace(_COMUNS["allow_quality_fallback"], completavel=False),
    # only_synced_lyrics: com o ultra-core publicado ela é extra
    # local (gerada de _PADROES_QOBUZ acima, padrão true); se um
    # núcleo novo a trouxer como chave comum, o override abaixo
    # substitui a comum sem duplicar a chave, fixando o padrão
    # local true e completável (config completar acrescenta true
    # só quando falta; false antigo é ignorado na leitura).
    *(
        (replace(_COMUNS["only_synced_lyrics"], padrao="true", completavel=True),)
        if "only_synced_lyrics" in _COMUNS
        else ()
    ),
    # Lixeira: com o ultra-core publicado são extras locais (acima);
    # se um núcleo novo as trouxer como comuns, o override fixa
    # padrão/completável/limites locais sem duplicar a chave.
    *(
        (
            replace(_COMUNS["trash_auto_clean"], padrao="true", completavel=True),
            replace(
                _COMUNS["trash_retention_days"],
                padrao="7",
                completavel=True,
                minimo=0,
                maximo=365,
            ),
            replace(
                _COMUNS["trash_max_size_mb"],
                padrao="1024",
                completavel=True,
                minimo=0,
            ),
        )
        if {"trash_auto_clean", "trash_retention_days", "trash_max_size_mb"}
        <= set(_COMUNS)
        else ()
    ),
    # Layout da tradução (juntas|separadas): lista fechada validada
    # no get/set; separadas só muda a LRC embutida (sidecar .lrc
    # continua juntas, TTML leva a tradução no cabeçalho).
    ChaveConfig(
        "lyrics_translation_layout",
        "escolha",
        "juntas",
        opcoes=("juntas", "separadas"),
        descricao=(
            "layout da tradução: juntas (principal intercalada, "
            "Neutron) ou separadas (LYRICS original + LYRICS-<LANG> tradução)"
        ),
    ),
    # Compatibilidade do núcleo: true=separadas, false=juntas.
    # Aceita no get/set e na leitura; nunca completada sozinha
    # (quem completa é lyrics_translation_layout). Com núcleo novo
    # ela já é comum e o override só fixa não-completável.
    *(
        (replace(_COMUNS["lyrics_separate_translation"], completavel=False),)
        if "lyrics_separate_translation" in _COMUNS
        else (
            ChaveConfig(
                "lyrics_separate_translation",
                "bool",
                "false",
                completavel=False,
                descricao=(
                    "compatibilidade: true = separadas, false = juntas "
                    "(lyrics_translation_layout explícito vence)"
                ),
            ),
        )
    ),
    replace(_COMUNS["lyrics"], completavel=False),
    replace(_COMUNS["save_lrc"], completavel=False),
    replace(_COMUNS["lyrics_translation_lang"], padrao="pt-BR", completavel=False),
    replace(_COMUNS["disable_keyring"], completavel=False),
    # Ligadas no lote 2: completáveis, com o padrão histórico daqui
    # (requests_per_minute 480 = os 8/s de sempre, não os 240 do núcleo).
    replace(_COMUNS["delay"], completavel=False),
    replace(_COMUNS["requests_per_minute"], padrao="480"),
    # Nomes antigos e opções do assistente (fora da tabela de completar).
    ChaveConfig("fetch_lyrics", "bool", "true", completavel=False),
    ChaveConfig("embed_lyrics", "bool", "true", completavel=False),
    ChaveConfig("no_lrc_files", "bool", "false", completavel=False),
    # fetch_translation/account_language não têm equivalente no núcleo:
    # tradução continua decisão deste programa (explícito > conta > pt-BR).
    ChaveConfig("fetch_translation", "bool", "true", completavel=False),
    ChaveConfig("account_language", "texto", "", completavel=False),
    ChaveConfig("default_quality", "int", None, minimo=0, completavel=False),
    ChaveConfig("default_folder", "texto", None, completavel=False),
    ChaveConfig("cover_size", "texto", "org", completavel=False),
    # Notificação de fim de download: opt-in (padrão desligada, igual ao udl).
    ChaveConfig("notificar", "bool", "false", completavel=False),
)

# Tabela completa (comuns do núcleo + extras daqui), p/ get/set/completar.
EXTRAS_QOBUZ = _EXTRAS_QOBUZ
TABELA: dict[str, ChaveConfig] = tabela_completa(_EXTRAS_QOBUZ)

# O que `config completar`/o assistente gravam: exatamente o de antes.
CONFIG_PADROES: dict[str, str] = dict(_PADROES_QOBUZ)

# Opções que o assistente pergunta, credenciais e nomes obsoletos.
FORA_DA_TABELA: frozenset[str] = frozenset(
    {
        "accent_color",
        "account_language",
        "directory",
        "folder_format",
        "default_quality",
        "fetch_lyrics",
        "embed_lyrics",
        "no_lrc_files",
        "lyrics",
        "save_lrc",
        "fetch_translation",
        "lyrics_translation_lang",
        # Compatibilidade do núcleo (true=separadas): lida, nunca
        # completada -- quem completa é lyrics_translation_layout.
        "lyrics_separate_translation",
        "disable_keyring",
        "email",
        "password",
        "user_token",
        "user_auth_token",
        "auth_token",
        "genius_token",
        "app_id",
        "secrets",
        "auth_method",
        "webhook_url",
        "webhook_secret",
        "ntfy",
        "ntfy_token",
        "subsonic_password",
        "plex_token",
        "jellyfin_api_key",
        "default_folder",
        # Marca de retomada do assistente em 6 etapas (assistente.py).
        "assistente_incompleto",
    }
)


def faltando(cfg: configparser.ConfigParser, secao: str) -> dict[str, str]:
    """Opções completáveis ausentes (chave antiga presente conta como presente
    só nas migrações do núcleo, ex.: cover_size cobre os tamanhos de capa)."""
    do_nucleo = _faltando_nucleo(cfg, secao, extras=_EXTRAS_QOBUZ)
    faltam = {
        chave: CONFIG_PADROES[chave] for chave in CONFIG_PADROES if chave in do_nucleo
    }
    if cfg.has_option(secao, "lyrics_separate_translation"):
        # Compat já gravada manda na leitura (true=separadas);
        # completar juntas por cima trocaria o layout sem escolha.
        faltam.pop("lyrics_translation_layout", None)
    return faltam


def preencher(secao_cfg: configparser.SectionProxy) -> list[str]:
    """Grava na seção as opções que faltam; devolve as chaves acrescentadas.

    ``lyrics_format``/``lyrics_location`` não nascem por cima de
    legado explícito (``lyrics_ttml``/``lyrics``/``save_lrc``/
    ``embed_lyrics``/``no_lrc_files``): a leitura migra o legado e
    gravar o padrão mudaria o destino de quem já tinha escolha.
    Idem ``lyrics_translation_layout`` sobre a compatibilidade
    ``lyrics_separate_translation`` já gravada.
    """
    acrescentadas: list[str] = []
    legado_letra = any(
        chave in secao_cfg
        for chave in (
            "lyrics_ttml",
            "lyrics",
            "save_lrc",
            "embed_lyrics",
            "no_lrc_files",
            "fetch_lyrics",
        )
    )
    for chave, valor in CONFIG_PADROES.items():
        if chave in ("lyrics_format", "lyrics_location") and legado_letra:
            continue
        if (
            chave == "lyrics_translation_layout"
            and "lyrics_separate_translation" in secao_cfg
        ):
            # Compat já gravada manda na leitura; gravar juntas por
            # cima mudaria separadas de quem usa a chave do núcleo.
            continue
        if chave not in secao_cfg:
            secao_cfg[chave] = valor
            acrescentadas.append(chave)
    return acrescentadas


def valor_texto(cfg: configparser.ConfigParser, secao: str, nome: str) -> str | None:
    """Valor em texto da chave, com migração da antiga; None se ausente."""
    chave = TABELA.get(nome.lower())
    if chave is None:
        return cfg.get(secao, nome) if cfg.has_option(secao, nome) else None
    achado = valor_bruto(cfg, secao, chave)
    return achado[0] if achado is not None else None


def tem_chave(cfg: configparser.ConfigParser, secao: str, nome: str) -> bool:
    """A chave (nova ou antiga migrável) está presente no arquivo?"""
    return valor_texto(cfg, secao, nome) is not None


def valor_bool(
    cfg: configparser.ConfigParser, secao: str, nome: str, fallback: bool
) -> bool:
    """Booleano da chave com migração; inválido é ErroConfig claro."""
    texto = valor_texto(cfg, secao, nome)
    if texto is None:
        return fallback
    chave = TABELA.get(nome.lower())
    if chave is not None and chave.tipo == "bool":
        return bool(_validar_nucleo(chave, texto))
    return cfg.getboolean(secao, nome, fallback=fallback)


def valor_tipado(
    cfg: configparser.ConfigParser, secao: str, nome: str, fallback: Any = None
) -> Any:
    """Valor tipado (bool/int/float/texto) com migração, ou `fallback`."""
    texto = valor_texto(cfg, secao, nome)
    if texto is None:
        return fallback
    if nome.lower() == "accent_color":
        # Nome de cor (`red`/`vermelho`) vale e sai canônico (R;G;B);
        # inválido nunca bloqueia: vale a cor padrão (o aviso sai no
        # bootstrap da CLI, ver color.AVISO_ACCENT_INVALIDO). A validação
        # do núcleo recusaria o nome, por isso o desvio fica aqui.
        from qobuz_dl.ui.color import _DEFAULT_ACCENT_RGB, normalizar_accent

        if not texto.strip():
            return fallback
        padrao = ";".join(str(canal) for canal in _DEFAULT_ACCENT_RGB)
        return normalizar_accent(texto) or padrao
    chave = TABELA.get(nome.lower())
    if chave is None:
        return texto
    return _validar_nucleo(chave, texto)


__all__ = [
    "CONFIG_PADROES",
    "EXTRAS_QOBUZ",
    "FORA_DA_TABELA",
    "TABELA",
    "ErroConfig",
    "faltando",
    "preencher",
    "tem_chave",
    "valor_bool",
    "valor_texto",
    "valor_tipado",
]
