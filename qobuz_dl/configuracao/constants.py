# ==============================================================================
# MÓDULO: constants.py (QOBUZ-DL-ULTRA)
# DESCRIÇÃO: Valores padrão (fallback) usados quando o usuário não define
#            folder_format/track_format no config.ini nem via linha de
#            comando (-ff/-tf em commands.py). Também usado como valor
#            padrão do parâmetro `folder_format`/`track_format` no
#            construtor de QobuzDL (core.py).
#
# Os templates e limites vêm do núcleo compartilhado
# (`ultra_core.biblioteca.nomes`, Fase 3): mesma organização em disco no
# qobuz-dl-ultra e no tidal-dl-ultra. Só o que é deste programa fica
# aqui (template multi-disco e aliases de Various Artists).
# ==============================================================================

# DEFAULT_FOLDER: "{release_type}/{album_artist} - {album_title}
# ({year}) [{quality_tag}]" -- quality_tag é a qualidade REAL do
# agregado das faixas: "FLAC 24/96" uniforme, "FLAC 24/192 · 24/96"
# misto, "MP3 320" com bitrate conhecido (nunca bits do PCM de
# origem). Exemplo: "Album/Pink Floyd - The Wall (1979) [FLAC 24/96]".
# DEFAULT_TRACK: "{track_number}. {track_title_base} ({version})
# {explicit}" -- número + título base + versão explícita (sem
# versão o "()" some, sufixo já no título não duplica, 🅴 é o
# último token); o artista já está na pasta. Valor já salvo no
# config.ini é preservado como escrito (custom sem {version} idem).
# PLAYLIST_FOLDER: playlists em "Playlist/<nome>", como Album/EP/Single.
# OK_MAX_CHARACTER_LENGTH: teto do nome da faixa (180), truncado no meio
# pelo núcleo.
from ultra_core.biblioteca import nomes as _nomes_nucleo
from ultra_core.biblioteca.nomes import (
    DEFAULT_FOLDER as DEFAULT_FOLDER,
)
from ultra_core.biblioteca.nomes import (
    OK_MAX_CHARACTER_LENGTH as OK_MAX_CHARACTER_LENGTH,
)
from ultra_core.biblioteca.nomes import (
    PLAYLIST_FOLDER as PLAYLIST_FOLDER,
)


def _com_versao(template: str) -> str:
    """Template padrão com ``({version})`` após o título base.

    Núcleo novo já traz (``TEMPLATE_FAIXA`` com versão); núcleo
    publicado antigo não -- a ponte local insere antes do
    ``{explicit}`` sem depender de API que ainda não existe.
    """
    if "{version}" in template:
        return template
    if " {explicit}" in template:
        return template.replace(" {explicit}", " ({version}) {explicit}", 1)
    return template + " ({version})"


# DEFAULT_TRACK do núcleo (novo com versão; antigo ganha a ponte).
DEFAULT_TRACK = _com_versao(
    str(
        getattr(_nomes_nucleo, "TEMPLATE_FAIXA", None)
        or getattr(_nomes_nucleo, "DEFAULT_TRACK", "")
        or "{track_number}. {track_title_base} {explicit}"
    )
)

# Formato padrão específico para álbuns com MÚLTIPLOS DISCOS (prefixa o
# número do disco antes do número da faixa, ex: "1.03 - Nome da Faixa").
# Usado quando multiple_disc_track_format não é definido no config.ini
# (ver --multiple-disc-track-format em commands.py).
# DIVERGE do núcleo de propósito: lá o template multi-disco é o mesmo da
# faixa (quem diz o disco é a subpasta "CD 01"); aqui o padrão histórico
# prefixa o disco no nome quando `multiple_disc_one_dir` junta tudo numa
# pasta só -- trocar mudaria o nome dos arquivos de quem já usa o padrão.
DEFAULT_MULTIPLE_DISC_TRACK = (
    "{disc_number}.{track_number} - {track_title_base} ({version}) {explicit}"
)

# Nomes de álbum-artista que indicam coletânea (Various Artists).
# Usado para gravar COMPILATION=1; configurável em config.ini.
DEFAULT_VARIOUS_ARTISTS_ALIASES = (
    "Various Artists, VA, Artisti Vari, Vários Artistas, Varios Artistas"
)

__all__ = [
    "DEFAULT_FOLDER",
    "DEFAULT_MULTIPLE_DISC_TRACK",
    "DEFAULT_TRACK",
    "DEFAULT_VARIOUS_ARTISTS_ALIASES",
    "OK_MAX_CHARACTER_LENGTH",
    "PLAYLIST_FOLDER",
]
