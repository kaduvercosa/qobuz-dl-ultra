# ==============================================================================
# config_padroes.py
# ------------------------------------------------------------------------------
# Tabela ÚNICA com todas as opções do config.ini e o valor que o programa já usa
# quando a opção não está no arquivo. Duas coisas leem esta tabela:
#
#   - o assistente (`qobuz-dl -r` / `config reset`): grava TODAS as opções,
#     inclusive as desligadas (false), em vez de depender de uma lista escrita
#     à mão dentro do assistente;
#   - `qobuz-dl config completar`: acrescenta ao config.ini já existente só as
#     opções que faltam, sem mexer em nenhum valor que o arquivo já tenha.
#
# Por isso cada valor aqui é o mesmo "fallback" que o código usa ao ler a opção:
# completar o arquivo nunca muda o comportamento do programa.
#
# QUANDO CRIAR UMA OPÇÃO NOVA no config.ini: acrescente a linha em CONFIG_PADROES
# (com o mesmo fallback do `config.get(...)` do código). O teste
# `tests/unit/test_config_padroes.py` falha se uma opção lida no código não
# estiver aqui nem em FORA_DA_TABELA.
#
# FORA_DA_TABELA: o que o assistente pergunta (pasta, qualidade, letras...), as
# credenciais e o que é obsoleto. Nada disso é completado automaticamente: pasta
# e credenciais dependem de você, e `default_folder` é o nome antigo de
# `directory` (criar `directory` sozinho passaria a mandar mais que ele).
# ==============================================================================

from __future__ import annotations

import configparser

from qobuz_dl.constants import (
    DEFAULT_FOLDER,
    DEFAULT_MULTIPLE_DISC_TRACK,
    DEFAULT_TRACK,
    DEFAULT_VARIOUS_ARTISTS_ALIASES,
)

# Ordem = ordem em que as linhas aparecem no arquivo gerado.
CONFIG_PADROES: dict[str, str] = {
    # ---- Download e comportamento -------------------------------------------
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
    "write_sentinel": "true",
    "verify_after_download": "false",
    "progress_json": "false",
    "since_date": "",
    "before_date": "",
    "blacklist": "blacklist.txt",
    "native_lang": "false",
    # ---- Desempenho e rede ---------------------------------------------------
    "max_workers": "3",
    "segment_workers": "0",
    "download_parts": "1",
    "adaptive_workers": "false",
    "pipeline": "true",
    "limit_rate": "",
    # ---- Nomes de pasta e arquivo -------------------------------------------
    "track_format": DEFAULT_TRACK,
    "fallback_folder_format": DEFAULT_FOLDER,
    "multiple_disc_prefix": "CD",
    "multiple_disc_one_dir": "false",
    "multiple_disc_track_format": DEFAULT_MULTIPLE_DISC_TRACK,
    "continuous_track_numbers": "false",
    "legacy_charmap": "false",
    # ---- Capas ----------------------------------------------------------------
    "og_cover": "true",
    "embed_art": "true",
    "no_cover": "false",
    "embedded_art_size": "org",
    "saved_art_size": "org",
    # ---- Letras ---------------------------------------------------------------
    "only_synced_lyrics": "false",
    "lyrics_word_sync": "false",
    "lyrics_providers": "",
    # ---- Tags -----------------------------------------------------------------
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
    # ---- Hooks (sem segredos; segredos ficam fora da tabela) ----------------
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

# Opções que o assistente pergunta, credenciais e nomes obsoletos: ficam fora da
# tabela de propósito (ver o cabeçalho deste arquivo).
FORA_DA_TABELA: frozenset[str] = frozenset(
    {
        # perguntadas pelo assistente
        "accent_color",
        "account_language",
        "directory",
        "folder_format",
        "default_quality",
        "fetch_lyrics",
        "embed_lyrics",
        "no_lrc_files",
        "fetch_translation",
        "lyrics_translation_lang",
        "disable_keyring",
        # credenciais
        "email",
        "password",
        "user_token",
        "user_auth_token",
        "auth_token",
        "genius_token",
        "app_id",
        "secrets",
        "auth_method",
        # segredos de hooks (nunca completar automaticamente)
        "webhook_url",
        "webhook_secret",
        "ntfy",
        "ntfy_token",
        "subsonic_password",
        "plex_token",
        "jellyfin_api_key",
        # obsoleto (nome antigo de `directory`)
        "default_folder",
    }
)


def faltando(cfg: configparser.ConfigParser, secao: str) -> dict[str, str]:
    """Opções da tabela que ainda não existem em ``secao`` (já com o padrão)."""
    return {
        chave: valor
        for chave, valor in CONFIG_PADROES.items()
        if not cfg.has_option(secao, chave)
    }


def preencher(secao_cfg: configparser.SectionProxy) -> list[str]:
    """Grava na seção as opções que faltam; devolve as chaves acrescentadas.

    Nunca troca um valor que já esteja na seção (o assistente grava as respostas
    do usuário antes de chamar isto).
    """
    acrescentadas: list[str] = []
    for chave, valor in CONFIG_PADROES.items():
        if chave not in secao_cfg:
            secao_cfg[chave] = valor
            acrescentadas.append(chave)
    return acrescentadas
