# # ============================================================================
# # settings.py -- objeto central de configuração do Qobuz-DL.
# # Reúne valores da CLI e do config.ini para serem consumidos pelo restante do projeto.
# # ============================================================================
import os
from collections.abc import Sequence
from typing import Any, Optional

from qobuz_dl.config_padroes import valor_bool, valor_texto, valor_tipado
from qobuz_dl.constants import (
    DEFAULT_FOLDER,
    DEFAULT_MULTIPLE_DISC_TRACK,
    DEFAULT_TRACK,
    DEFAULT_VARIOUS_ARTISTS_ALIASES,
)
from qobuz_dl.provedores_letra import (  # noqa: F401  (reexporta para quem já importa daqui)
    PROVEDORES_DE_LETRA,
    PROVEDORES_ROTULOS,
    DestinosLetra,
    normalizar_formato_letra,
    normalizar_local_letra,
    normalizar_provedores_de_letra,
)
from qobuz_dl.utils import normalize_label_filter

_MISSING = object()
MAX_DOWNLOAD_WORKERS = 16
MAX_SEGMENT_WORKERS = 16
# Conexões de segmento que o programa pode manter abertas AO MESMO TEMPO, somando
# todas as faixas em paralelo (o cliente HTTP aceita 32 no total).
SEGMENT_CONNECTION_BUDGET = 16
# Conexões por arquivo no download em partes (opcional; 1 = fluxo único).
MAX_DOWNLOAD_PARTS = 4


def download_parts_efetivo(parts, max_workers) -> int:
    """Partes por arquivo, respeitando o orçamento de conexões entre as faixas.

    Com várias faixas ao mesmo tempo, cada uma usa no máximo
    ``SEGMENT_CONNECTION_BUDGET // max_workers`` conexões (mínimo 1), então o
    total de conexões não passa do orçamento e o a-Shell não estoura o limite
    de arquivos abertos.
    """
    try:
        pedido = int(parts)
    except (TypeError, ValueError):
        pedido = 1
    try:
        paralelas = max(1, int(max_workers))
    except (TypeError, ValueError):
        paralelas = 1
    teto = max(1, SEGMENT_CONNECTION_BUDGET // paralelas)
    return max(1, min(pedido, MAX_DOWNLOAD_PARTS, teto))


def segment_workers_default(max_workers, cpu_count=None) -> int:
    """segment_workers padrão por faixa, dividindo o orçamento de conexões.

    Sem paralelismo (max_workers = 1) é o valor de sempre: min(8, 2xCPUs), no
    mínimo 2. Com várias faixas ao mesmo tempo, cada uma recebe uma fatia do
    orçamento (16 // max_workers), nunca menos que 2: o total de conexões fica
    estável em vez de crescer com max_workers.
    """
    try:
        paralelas = max(1, int(max_workers))
    except (TypeError, ValueError):
        paralelas = 1
    base = min(8, max(2, (cpu_count or os.cpu_count() or 4) * 2))
    return max(2, min(base, SEGMENT_CONNECTION_BUDGET // paralelas))


def _bounded_workers(value, default, maximum):
    """Normaliza concorrência para impedir zero, negativos e explosão de tarefas."""
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    if parsed <= 0:
        parsed = default
    return min(parsed, maximum)


# # Resolve uma opção em que o valor da CLI, quando fornecido, substitui o config.ini.
def _parse_names_with_comma(value) -> tuple:
    """Normaliza a lista de nomes com vírgula (config.ini usa ";" como separador)."""
    if not value:
        return ()
    itens: Sequence[object]
    if isinstance(value, str):
        itens = value.split(";")
    else:
        itens = list(value)
    return tuple(
        item.strip() for item in itens if isinstance(item, str) and "," in item
    )


def _parse_various_artists_aliases(value) -> frozenset:
    """Normaliza a lista de nomes de 'Various Artists' (separados por vírgula)."""
    if not value:
        return frozenset()
    itens = value.split(",") if isinstance(value, str) else list(value)
    return frozenset(
        str(item).strip().casefold() for item in itens if str(item).strip()
    )


IDIOMA_TRADUCAO_PADRAO = "pt-BR"


def resolver_idioma_traducao(config, section) -> str:
    """Idioma da tradução: explícito > conta > ``pt-BR``.

    ``lyrics_translation_lang`` explícito no config.ini é preservado
    como está (só espaços/caixa normalizados) e NUNCA é vencido pelo
    ``account_language``: o idioma da conta só entra quando a
    preferência de tradução falta (config antigo), com ``pt``
    virando ``pt-BR``. Sem nenhum dos dois, o padrão é ``pt-BR``.
    """
    explicito = config.get(section, "lyrics_translation_lang", fallback="").strip()
    if explicito:
        return explicito.lower() if explicito.lower() != "pt-br" else "pt-BR"
    conta = config.get(section, "account_language", fallback="").strip().lower()
    if conta:
        return IDIOMA_TRADUCAO_PADRAO if conta in ("pt", "pt-br") else conta
    return IDIOMA_TRADUCAO_PADRAO


def resolver_formato_local_letra(arguments, config, section):
    """Formato/local da letra: CLI > config.ini > padrão ``lrc``+``embutida``.

    A leitura do config.ini passa pela tabela do núcleo
    (``valor_tipado``), que já migra o legado sem quebrar arquivo
    antigo: ``lyrics_ttml = true`` vira ``ambos``/``ambos`` e
    ``lyrics``/``save_lrc`` (ou ``embed_lyrics``/``no_lrc_files``)
    explícitos derivam o local. Valor inválido levanta ``ErroConfig``
    nomeando a chave e os valores aceitos -- nunca fallback silencioso.
    As flags legadas ``--no-embed-lyrics``/``--no-lrc-files`` removem
    o destino correspondente do local resolvido (as duas juntas =
    nenhum destino). ``lyrics_word_sync`` é independente dos dois.

    Devolve ``(lyrics_format, lyrics_location, lyrics_ttml,
    nenhum_destino)``.
    """
    formato_cfg = valor_tipado(config, section, "lyrics_format", None)
    local_cfg = valor_tipado(config, section, "lyrics_location", None)
    ttml_legado = valor_bool(config, section, "lyrics_ttml", False)
    formato = normalizar_formato_letra(
        getattr(arguments, "lyrics_format", None) or formato_cfg or "lrc"
    )
    local = normalizar_local_letra(
        getattr(arguments, "lyrics_location", None) or local_cfg or "embutida"
    )
    nenhum = False
    if not config.has_option(section, "lyrics_location") and not ttml_legado:
        # Legado com os dois destinos desligados (assistente com
        # letras desligadas): a migração do núcleo devolveria
        # "embutida"; aqui o destino é nenhum, como sempre foi.
        if config.has_option(section, "lyrics"):
            embutir = valor_bool(config, section, "lyrics", True)
        elif config.has_option(section, "embed_lyrics"):
            embutir = config.getboolean(section, "embed_lyrics", fallback=True)
        else:
            embutir = None
        if config.has_option(section, "save_lrc"):
            arquivo = valor_bool(config, section, "save_lrc", True)
        elif config.has_option(section, "no_lrc_files"):
            arquivo = not config.getboolean(section, "no_lrc_files", fallback=False)
        else:
            arquivo = None
        nenhum = embutir is False and arquivo is False
        # `fetch_lyrics` é só buscar no download, não destino: com
        # `embed_lyrics`/`no_lrc_files` explícitos (e sem
        # `lyrics`/`save_lrc`), o local deriva deles, não da busca
        # (senão `fetch_lyrics=false` + `embed_lyrics=true` viraria
        # só arquivo e o retroativo deixaria de embutir).
        if (
            not config.has_option(section, "lyrics")
            and not config.has_option(section, "save_lrc")
            and (embutir is not None or arquivo is not None)
            and not getattr(arguments, "lyrics_location", None)
        ):
            embutir_efetivo = True if embutir is None else embutir
            arquivo_efetivo = True if arquivo is None else arquivo
            if embutir_efetivo and arquivo_efetivo:
                local = "ambos"
            elif arquivo_efetivo:
                local = "arquivo"
            elif embutir_efetivo:
                local = "embutida"
    # Escolha explícita na CLI vence o legado sem destino.
    if getattr(arguments, "lyrics_location", None):
        nenhum = False
    # Flags legadas só REMOVEM o destino: nunca ativam o outro.
    sem_embutir = bool(getattr(arguments, "no_embed_lyrics", False))
    sem_arquivo = getattr(arguments, "lrc_files", None) is False
    if sem_embutir and sem_arquivo:
        nenhum = True
    elif sem_embutir:
        if local == "ambos":
            local = "arquivo"
        elif local == "embutida":
            nenhum = True
    elif sem_arquivo:
        if local == "ambos":
            local = "embutida"
        elif local == "arquivo":
            nenhum = True
    return formato, local, ttml_legado, nenhum


def _merge_bool_opt_out(arguments, dest, config_value):
    """Merge boolean option where CLI true overrides config true (opt-out pattern)."""
    cli_value = getattr(arguments, dest, _MISSING)
    if cli_value is _MISSING or cli_value is None:
        return bool(config_value)
    return bool(cli_value)


def _provedores_de_letra_da_config(arguments: Any, config: Any, section: str) -> tuple:
    """`--provedor` (CLI) vale mais que `lyrics_providers` do config.ini.

    Valor inválido no config.ini avisa e volta a usar todas as fontes (como o
    `interactive_layout`); na CLI o argparse já recusou antes de chegar aqui.
    """
    da_cli = getattr(arguments, "lyrics_providers", None)
    if da_cli:
        try:
            return normalizar_provedores_de_letra(da_cli)
        except ValueError:
            return ()
    texto = config.get(section, "lyrics_providers", fallback="")
    try:
        return normalizar_provedores_de_letra(texto)
    except ValueError as exc:
        from qobuz_dl import ui

        ui.warn(f"lyrics_providers no config.ini: {exc}; usando todas as fontes.")
        return ()


# # Resolve opção opt-in: no_<opção> tem prioridade para desligar, depois a CLI para ligar.
def _merge_bool_opt_in(arguments, dest, config_value):
    """Merge boolean option where CLI true overrides config false (opt-in pattern)."""
    if getattr(arguments, f"no_{dest}", False):
        return False
    if getattr(arguments, dest, False):
        return True
    return bool(config_value)


def resolver_only_synced_lyrics(arguments, config, section) -> bool:
    """``only_synced_lyrics`` efetivo: sempre ``true`` (regra absoluta).

    Só letra sincronizada entra, em qualquer modo/flag: um
    ``only_synced_lyrics = false`` antigo no ``config.ini`` e a flag
    legada ``--no-only-synced-lyrics`` são aceitos por
    compatibilidade, mas NÃO reabrem letra plana/TTML sem tempos.
    Sem sincronizada, nada de letra é gravado e a existente não é
    apagada/rebaixada; plain existente só sai por upgrade seguro
    para sincronizada no mesmo destino.
    """
    return True


def _bool_config(valor: Any, padrao: bool = False) -> bool:
    """Bool de kwarg/config sem ``"false"`` virar True por ser texto."""
    if isinstance(valor, bool):
        return valor
    if valor is None:
        return padrao
    if isinstance(valor, (int, float)):
        return bool(valor)
    texto = str(valor).strip().lower()
    if texto in {"true", "1", "yes", "on", "sim"}:
        return True
    if texto in {"false", "0", "no", "off", "nao", "não", ""}:
        return False
    return padrao


def resolver_lyrics_word_sync(arguments, config, section) -> bool:
    """``lyrics_word_sync`` efetivo: flag da sessão > config > ``false``.

    ``false`` (padrão) entrega LRC linha por linha (Neutron);
    ``true`` preserva a sincronização palavra por palavra quando a
    fonte oferece, com a tradução no mesmo timestamp da linha.
    Vale igual no download, no ``lyrics`` retroativo e no ``watch``
    (que montam settings à mão e antes perdiam a chave do config).
    """
    if getattr(arguments, "no_lyrics_word_sync", False):
        return False
    if getattr(arguments, "lyrics_word_sync", False):
        return True
    try:
        return bool(config.getboolean(section, "lyrics_word_sync", fallback=False))
    except Exception:
        return _bool_config(config.get(section, "lyrics_word_sync", fallback="false"))


LAYOUTS_TRADUCAO_LETRA = ("juntas", "separadas")


def normalizar_layout_traducao(valor) -> str:
    """Layout da tradução: ``juntas`` (padrão) ou ``separadas``.

    ``juntas``: original e tradução intercalados em ``LYRICS``, no
    mesmo timestamp (o que o Neutron mostra uma abaixo da outra),
    sem campo ``LYRICS-<LANG>`` duplicado. ``separadas``: ``LYRICS``
    só com o original sincronizado e ``LYRICS-<LANG>`` só com a
    tradução sincronizada, sem duplicar em nenhum dos dois (no
    Neutron, nesse modo, só o original aparece). Valor inválido é
    erro claro nomeando os aceitos -- nunca fallback silencioso.
    """
    texto = str(valor or "").strip().lower()
    if texto in LAYOUTS_TRADUCAO_LETRA:
        return texto
    raise ValueError(
        f"lyrics_translation_layout inválido: {valor!r} (aceitos: juntas, separadas)"
    )


def resolver_lyrics_translation_layout(arguments, config, section) -> str:
    """Layout efetivo da tradução: CLI > layout > compat > ``juntas``.

    ``--lyrics-translation-layout`` da sessão vence;
    ``lyrics_translation_layout`` explícito no config.ini vence a
    chave de compatibilidade do núcleo
    ``lyrics_separate_translation`` (``true`` = separadas,
    ``false`` = juntas); sem nenhuma das duas, o padrão é juntas.
    """
    da_cli = getattr(arguments, "lyrics_translation_layout", None)
    if da_cli:
        return normalizar_layout_traducao(da_cli)
    if config.has_option(section, "lyrics_translation_layout"):
        bruto = config.get(section, "lyrics_translation_layout", fallback="")
        if str(bruto or "").strip():
            return normalizar_layout_traducao(bruto)
    if config.has_option(section, "lyrics_separate_translation"):
        try:
            separada = bool(
                config.getboolean(
                    section, "lyrics_separate_translation", fallback=False
                )
            )
        except Exception:
            separada = _bool_config(
                config.get(section, "lyrics_separate_translation", fallback="false")
            )
        return "separadas" if separada else "juntas"
    return "juntas"


# # Estado imutável por convenção durante uma operação; downloader e tagging leem estes atributos.
def _flag_ou_config(arguments: Any, config: Any, section: str, nome: str) -> bool:
    """True se a flag foi passada na linha de comando ou ligada no config.ini."""
    return bool(
        getattr(arguments, nome, False)
        or config.getboolean(section, nome, fallback=False)
    )


class QobuzDLSettings:
    """
    Central configuration object for Qobuz-DL Ultimate Edition.
    """

    # ------------------------------------------------------------------
    # Campos. Todos são atribuídos em ``__init__`` (a partir de ``kwargs``);
    # as anotações abaixo documentam o tipo de cada um para o mypy/IDE.
    # ------------------------------------------------------------------
    # Conta e pastas
    email: Optional[str]
    password: Optional[str]
    user_auth_token: str
    app_id: Optional[str]
    secrets: Optional[list[str]]
    default_folder: str
    destino_explicito: bool  # -d na linha (pedido de pasta, não config)
    default_quality: Any  # int (6/27) ou texto vindo do config.ini
    default_limit: Any  # int ou texto vindo do config.ini
    library_root: Optional[str]  # preenchido por QobuzDL.__init__
    folder_format: Optional[str]
    fallback_folder_format: str
    track_format: Optional[str]
    multiple_disc_prefix: str
    multiple_disc_one_dir: bool
    multiple_disc_track_format: str

    # Comportamento do download
    no_m3u: bool
    playlist_dedupe: bool
    albums_only: bool
    no_fallback: bool
    no_database: bool
    smart_discography: bool
    filter_label: Any  # ver utils.normalize_label_filter
    interactive_sort_date: bool
    interactive_skip_quality: bool
    dry_run: bool
    tag_only: bool
    since_date: Optional[str]
    before_date: Optional[str]
    legacy_charmap: bool
    verify_after_download: bool
    ffmpeg_location: str
    progress_json: bool
    check_storage: bool
    write_sentinel: bool
    max_workers: int
    segment_workers: int
    download_parts: int
    progress_bar: bool
    retries: int
    requests_per_minute: int
    playlist_folder: str

    # Estado de execução do lote/playlist: zerado em ``__init__`` e atualizado
    # por core.py/downloader.py durante o download (não vem do config.ini).
    pl_success: int
    pl_existing: int
    pl_skipped: int
    pl_failed: int
    pl_partial: int

    # Tags (``no_*`` desliga a tag correspondente)
    musicbrainz: bool
    multi_value_tags: bool
    continuous_track_numbers: bool
    artists_with_comma: tuple[str, ...]
    various_artists_aliases: frozenset[str]
    no_album_artist_tag: bool
    no_album_title_tag: bool
    no_track_artist_tag: bool
    no_track_title_tag: bool
    no_release_date_tag: bool
    no_media_type_tag: bool
    no_release_type_tag: bool
    no_link_tags: bool
    no_genre_tag: bool
    no_track_number_tag: bool
    no_track_total_tag: bool
    no_disc_number_tag: bool
    no_disc_total_tag: bool
    no_composer_tag: bool
    no_conductor_tag: bool
    no_credits_tag: bool
    no_ensemble_tag: bool
    no_work_tag: bool
    no_explicit_tag: bool
    no_copyright_tag: bool
    no_label_tag: bool
    no_upc_tag: bool
    no_isrc_tag: bool
    no_replaygain_tag: bool
    no_album_url_tag: bool

    # Letras
    # Formato x local independentes (padrão lrc + embutida);
    # lrc_files/embed_lyrics são derivados da matriz, p/ compatibilidade.
    lyrics_format: str
    lyrics_location: str
    lyrics_ttml: bool  # legada: migra p/ ambos/ambos (só sobe o padrão)
    lyrics_destino_nenhum: bool
    lrc_files: bool
    embed_lyrics: bool
    _lyrics_translation_lang: str  # use a propriedade lyrics_translation_lang
    fetch_translation: bool
    pipeline: bool
    adaptive_workers: bool
    only_synced_lyrics: bool
    lyrics_word_sync: bool
    lyrics_translation_layout: str  # juntas (padrão) | separadas
    lyrics_separate_translation: bool  # compat núcleo: separadas=True
    lyrics_auto_translation: bool
    lyrics_providers: tuple[str, ...]  # () = todas as fontes da cascata

    # Capas
    embed_art: bool
    cover_og_quality: bool
    no_cover: bool
    embedded_art_size: str
    saved_art_size: str

    # # Constrói o objeto a partir de kwargs, aplicando defaults quando uma opção não foi informada.
    def __init__(self, **kwargs):
        self.email = kwargs.get("email")
        self.password = kwargs.get("password")
        self.default_folder = kwargs.get("default_folder", "QobuzDownloads")
        self.destino_explicito = bool(kwargs.get("destino_explicito", False))
        self.default_quality = kwargs.get("default_quality", 27)
        self.default_limit = kwargs.get("default_limit", 500)
        self.no_m3u = kwargs.get("no_m3u", False)
        # Ao baixar um álbum/faixa, tira das playlists a cópia duplicada e
        # deixa só a do álbum (a playlist aponta pra ela). Ver playlist_links.py.
        self.playlist_dedupe = kwargs.get("playlist_dedupe", True)
        # Raiz dos downloads; preenchida por QobuzDL.__init__.
        self.library_root = kwargs.get("library_root")
        self.albums_only = kwargs.get("albums_only", False)
        self.no_fallback = kwargs.get("no_fallback", False)
        self.no_database = kwargs.get("no_database", False)
        self.app_id = kwargs.get("app_id")
        self.secrets = kwargs.get("secrets")
        self.folder_format = kwargs.get("folder_format")
        self.fallback_folder_format = kwargs.get(
            "fallback_folder_format", DEFAULT_FOLDER
        )
        self.track_format = kwargs.get("track_format")
        self.smart_discography = kwargs.get("smart_discography", False)
        # --filter-label: só baixa lançamentos desta gravadora (nome ou ID).
        self.filter_label = kwargs.get("filter_label")
        # --sort-date / interactive_sort_date: busca interativa do mais novo ao mais antigo.
        self.interactive_sort_date = kwargs.get("interactive_sort_date", False)
        # --skip-quality / interactive_skip_quality: o interativo não pergunta a qualidade.
        self.interactive_skip_quality = kwargs.get("interactive_skip_quality", False)
        self.dry_run = kwargs.get("dry_run", False)
        self.tag_only = kwargs.get("tag_only", False)
        self.musicbrainz = kwargs.get("musicbrainz", False)
        # --since/--before (lote 3): ano isolado expande para o ano
        # inteiro (inclusivo nos dois lados). Data inválida NÃO derruba
        # a construção das settings (tags/inspect leem o mesmo config):
        # fica crua aqui e `validar_datas()` levanta no caminho do dl.
        from qobuz_dl.utils import normalizar_data_lancamento

        def _data(valor: Any, *, fim: bool = False) -> Optional[str]:
            try:
                return normalizar_data_lancamento(valor, fim=fim)
            except ValueError:
                return str(valor).strip() or None

        self.since_date = _data(kwargs.get("since_date"))
        self.before_date = _data(kwargs.get("before_date"), fim=True)
        self.legacy_charmap = kwargs.get("legacy_charmap", False)
        self.verify_after_download = kwargs.get("verify_after_download", False)
        self.ffmpeg_location = str(kwargs.get("ffmpeg_location") or "").strip()
        if self.ffmpeg_location:
            # Vale para todo uso de ffmpeg do processo (remux,
            # integridade, inspect, capa), não só o download.
            from qobuz_dl.auxiliares.ffmpeg import definir_local_explicito

            definir_local_explicito(self.ffmpeg_location, origem="config")
        self.progress_json = kwargs.get("progress_json", False)
        # Chaves canônicas ligadas no lote 2 (antes sem efeito aqui):
        # progress_bar=false/--no-progress desliga as barras tqdm;
        # retries = tentativas do download de áudio (padrão 5, o de sempre);
        # requests_per_minute limita a API (padrão 480 = 8/s, o de sempre;
        # QOBUZ_API_RATE_LIMIT continua mandando quando presente);
        # playlist_folder é o template da pasta da playlist.
        self.progress_bar = bool(kwargs.get("progress_bar", True))
        try:
            self.retries = max(1, int(kwargs.get("retries", 5) or 5))
        except (TypeError, ValueError):
            self.retries = 5
        try:
            self.requests_per_minute = max(
                0, int(kwargs.get("requests_per_minute", 480) or 0)
            )
        except (TypeError, ValueError):
            self.requests_per_minute = 480
        self.playlist_folder = str(
            kwargs.get("playlist_folder") or "Playlist/{playlist_title}"
        )
        # Itens do resumo rico de playlist/lote (título/status/qualidade),
        # preenchidos pelo downloader; zerados por quem orquestra.
        self.pl_itens: list = []
        self.check_storage = kwargs.get("check_storage", True)
        self.pl_success = 0
        self.pl_existing = 0
        self.pl_skipped = 0
        self.pl_failed = 0
        self.pl_partial = 0

        self.no_album_artist_tag = kwargs.get("no_album_artist_tag", False)
        self.no_album_title_tag = kwargs.get("no_album_title_tag", False)
        self.no_track_artist_tag = kwargs.get("no_track_artist_tag", False)
        self.no_track_title_tag = kwargs.get("no_track_title_tag", False)
        self.no_release_date_tag = kwargs.get("no_release_date_tag", False)
        self.no_media_type_tag = kwargs.get("no_media_type_tag", False)
        self.no_release_type_tag = kwargs.get("no_release_type_tag", False)
        self.no_link_tags = kwargs.get("no_link_tags", False)
        self.no_genre_tag = kwargs.get("no_genre_tag", False)
        self.no_track_number_tag = kwargs.get("no_track_number_tag", False)
        self.no_track_total_tag = kwargs.get("no_track_total_tag", False)
        self.no_disc_number_tag = kwargs.get("no_disc_number_tag", False)
        self.no_disc_total_tag = kwargs.get("no_disc_total_tag", False)
        self.no_composer_tag = kwargs.get("no_composer_tag", False)
        self.no_conductor_tag = kwargs.get("no_conductor_tag", False)
        self.no_credits_tag = kwargs.get("no_credits_tag", False)
        self.no_ensemble_tag = kwargs.get("no_ensemble_tag", False)
        self.no_work_tag = kwargs.get("no_work_tag", False)
        self.no_explicit_tag = kwargs.get("no_explicit_tag", False)
        self.no_copyright_tag = kwargs.get("no_copyright_tag", False)
        self.no_label_tag = kwargs.get("no_label_tag", False)
        self.no_upc_tag = kwargs.get("no_upc_tag", False)
        self.no_isrc_tag = kwargs.get("no_isrc_tag", False)
        self.no_replaygain_tag = kwargs.get("no_replaygain_tag", False)
        self.no_album_url_tag = kwargs.get("no_album_url_tag", False)

        # Formato/local da letra (desenho aprovado): padrão
        # lrc + embutida (principal intercalada original/tradução no
        # mesmo timestamp, como o Neutron mostra; TTML é opcional).
        # Kwargs legados lrc_files/embed_lyrics sem formato/local
        # derivam o local; lyrics_ttml=true só sobe o padrão p/
        # ambos/ambos, sem apagar destino nem sobrescrever escolha
        # explícita. Valor inválido é ValueError claro do núcleo.
        _formato_bruto = kwargs.get("lyrics_format")
        _local_bruto = kwargs.get("lyrics_location")
        _formato_explicito = _formato_bruto is not None
        _local_explicito = _local_bruto is not None
        _nenhum = bool(kwargs.get("lyrics_destino_nenhum", False))
        if (
            _formato_bruto is None
            and _local_bruto is None
            and ("lrc_files" in kwargs or "embed_lyrics" in kwargs)
        ):
            _embutir = bool(kwargs.get("embed_lyrics", True))
            _arquivo = bool(kwargs.get("lrc_files", True))
            _formato_bruto = "lrc"
            if _embutir and _arquivo:
                _local_bruto = "ambos"
            elif _arquivo:
                _local_bruto = "arquivo"
            else:
                _local_bruto = "embutida"
                _nenhum = _nenhum or not _embutir
        self.lyrics_format = normalizar_formato_letra(_formato_bruto or "lrc")
        self.lyrics_location = normalizar_local_letra(_local_bruto or "embutida")
        self.lyrics_ttml = bool(kwargs.get("lyrics_ttml", False))
        if self.lyrics_ttml:
            # Só eixo não informado sobe p/ ambos: escolha explícita
            # (inclusive lrc/embutida) manda sobre o legado.
            if not _formato_explicito and self.lyrics_format == "lrc":
                self.lyrics_format = "ambos"
            if not _local_explicito and self.lyrics_location == "embutida":
                self.lyrics_location = "ambos"
            if not (_formato_explicito and _local_explicito):
                _nenhum = False
        self.lyrics_destino_nenhum = _nenhum
        _destinos = self.destinos_da_letra()
        self.lrc_files = bool(
            (_destinos.lrc_arquivo or _destinos.ttml_arquivo) and not _nenhum
        )
        self.embed_lyrics = bool(
            (_destinos.lrc_embutida or _destinos.ttml_embutida) and not _nenhum
        )
        self.lyrics_translation_lang = kwargs.get(
            "lyrics_translation_lang", IDIOMA_TRADUCAO_PADRAO
        )
        self.fetch_translation = kwargs.get("fetch_translation", True)
        # Pipeline de download (rede e pós-processamento se sobrepõem) e teto
        # adaptativo de downloads simultâneos (opcional).
        self.pipeline = bool(kwargs.get("pipeline", True))
        self.adaptive_workers = bool(kwargs.get("adaptive_workers", False))
        # Regra absoluta: só letra sincronizada (plana/TTML sem
        # tempos descartada; existente preservada sem sincronizada).
        # Kwarg/config/flag ``false`` antigo não reabre plain.
        self.only_synced_lyrics = True
        self.lyrics_word_sync = _bool_config(kwargs.get("lyrics_word_sync", False))
        # Layout da tradução: juntas (padrão, principal intercalada
        # no mesmo timestamp p/ o Neutron, sem campo duplicado) ou
        # separadas (LYRICS só original + LYRICS-<LANG> só tradução).
        # Kwarg de compatibilidade do núcleo
        # (lyrics_separate_translation) só entra sem layout explícito.
        _layout_bruto = kwargs.get("lyrics_translation_layout")
        if _layout_bruto:
            self.lyrics_translation_layout = normalizar_layout_traducao(_layout_bruto)
        elif "lyrics_separate_translation" in kwargs:
            self.lyrics_translation_layout = (
                "separadas"
                if _bool_config(kwargs.get("lyrics_separate_translation"))
                else "juntas"
            )
        else:
            self.lyrics_translation_layout = "juntas"
        self.lyrics_separate_translation = self.lyrics_translation_layout == "separadas"
        # Opt-in: só traduz automaticamente (Google web não oficial)
        # quando ligado explicitamente; padrão desligado.
        self.lyrics_auto_translation = bool(
            kwargs.get("lyrics_auto_translation", False)
        )
        self.lyrics_providers = normalizar_provedores_de_letra(
            kwargs.get("lyrics_providers", ())
        )

        self.multi_value_tags = kwargs.get("multi_value_tags", False)
        # # Álbum com vários discos: False (padrão) = TRACKNUMBER por disco; True =
        # # numeração seguida de 1 a N (DISCNUMBER/DISCTOTAL continuam gravados).
        self.continuous_track_numbers = kwargs.get("continuous_track_numbers", False)
        # # Nomes de artista que contêm vírgula (ex.: "Tyler, The Creator") e que
        # # não podem ser quebrados em dois. Aceita lista/tupla ou texto com ";".
        self.artists_with_comma = _parse_names_with_comma(
            kwargs.get("artists_with_comma")
        )
        # Nomes de albúm-artista que marcam coletânea (COMPILATION=1)
        # Configurável em config.ini: various_artists_aliases = Various Artists, VA, Artisti Vari
        self.various_artists_aliases = _parse_various_artists_aliases(
            kwargs.get("various_artists_aliases", DEFAULT_VARIOUS_ARTISTS_ALIASES)
        )

        self.embed_art = kwargs.get("embed_art", False)
        self.cover_og_quality = kwargs.get("og_cover", True)
        self.no_cover = kwargs.get("no_cover", False)
        # # Resolução da capa que será embutida no áudio.
        self.embedded_art_size = kwargs.get("embedded_art_size", "org")
        # # Resolução da capa salva como arquivo separado.
        self.saved_art_size = kwargs.get("saved_art_size", "org")

        self.multiple_disc_prefix = kwargs.get("multiple_disc_prefix", "CD")
        self.multiple_disc_one_dir = kwargs.get("multiple_disc_one_dir", False)
        self.multiple_disc_track_format = kwargs.get(
            "multiple_disc_track_format", DEFAULT_MULTIPLE_DISC_TRACK
        )

        self.max_workers = _bounded_workers(
            kwargs.get("max_workers", 3), 1, MAX_DOWNLOAD_WORKERS
        )

        # # Workers de segmentos por faixa; sem valor explícito, divide o orçamento
        # # de conexões entre as faixas em paralelo (ver segment_workers_default).
        default_segment_workers = segment_workers_default(self.max_workers)
        self.segment_workers = _bounded_workers(
            kwargs.get("segment_workers", 0),
            default_segment_workers,
            MAX_SEGMENT_WORKERS,
        )

        # # Conexões por arquivo no download em partes (1 = desligado, como sempre foi).
        self.download_parts = _bounded_workers(
            kwargs.get("download_parts", 1), 1, MAX_DOWNLOAD_PARTS
        )

        self.user_auth_token = kwargs.get("user_auth_token", "")

        # # Sentinela .streamrip.json por álbum (dedup pelo disco; ver sentinel.py).
        self.write_sentinel = kwargs.get("write_sentinel", True)
        self.delay = float(kwargs.get("delay", 0) or 0)

    def validar_datas(self) -> None:
        """Levanta ``ValueError`` se since/before estiverem inválidos.

        Chamado só no caminho de download (cli): config com data ruim
        não quebra `tags`/`inspect`, que leem as mesmas settings.
        """
        from qobuz_dl.utils import normalizar_data_lancamento

        self.since_date = normalizar_data_lancamento(self.since_date)
        self.before_date = normalizar_data_lancamento(self.before_date, fim=True)
        if self.since_date and self.before_date and self.since_date > self.before_date:
            raise ValueError(
                f"since_date ({self.since_date}) depois de before_date "
                f"({self.before_date}): nenhum lançamento entra no intervalo"
            )

    def destinos_da_letra(self) -> DestinosLetra:
        """Matriz formato x local resolvida (quatro destinos).

        O layout separadas só muda a LRC embutida (original em
        ``LYRICS``, tradução em ``LYRICS-<LANG>``); sidecar ``.lrc``
        continua juntas (arquivo único) e TTML leva a tradução no
        cabeçalho, sem duplicar em nenhum destino. Núcleo antigo sem
        ``traducao_separada`` recebe a matriz de sempre e a ponte
        local (conversão/entrega) aplica o layout.
        """
        try:
            return DestinosLetra(
                formato=self.lyrics_format,
                local=self.lyrics_location,
                traducao_separada=bool(
                    getattr(self, "lyrics_separate_translation", False)
                ),
            )
        except TypeError:
            return DestinosLetra(formato=self.lyrics_format, local=self.lyrics_location)

    def texto_destino_letra(self) -> str:
        """Destino da letra em texto curto (cabeçalho/resumo)."""
        if self.lyrics_destino_nenhum:
            return "nada (embutida e arquivo desligados)"
        destinos = self.destinos_da_letra()
        partes = []
        if destinos.lrc_embutida:
            partes.append("LRC embutida")
        if destinos.ttml_embutida:
            partes.append("TTML embutido (LYRICS_TTML)")
        if destinos.lrc_arquivo:
            partes.append("arquivo .lrc")
        if destinos.ttml_arquivo:
            partes.append("arquivo .ttml")
        return " + ".join(partes)

    @property
    def lyrics_translation_lang(self) -> str:
        """Idioma da tradução das letras; vazio = NÃO procurar tradução.

        Só há idioma quando o usuário escolheu tradução no `qobuz-dl -r`
        (``fetch_translation``). Download, BiniLyrics e o comando `lyrics` leem
        este valor: vazio, ninguém pede nem monta letra traduzida/bilíngue.
        """
        if not self.fetch_translation:
            return ""
        return self._lyrics_translation_lang

    @lyrics_translation_lang.setter
    def lyrics_translation_lang(self, value) -> None:
        self._lyrics_translation_lang = value or ""

    # # Converte argparse + ConfigParser em kwargs normalizados para QobuzDLSettings.
    @staticmethod
    def from_arguments_configparser(arguments, config):
        # # Prefere a seção [qobuz], mas permite configparser sem essa seção usando DEFAULT.
        """Create QobuzDLSettings from argparse Namespace and ConfigParser."""
        section = "qobuz" if config.has_section("qobuz") else "DEFAULT"
        (
            _lyrics_format,
            _lyrics_location,
            _lyrics_ttml,
            _lyrics_nenhum,
        ) = resolver_formato_local_letra(arguments, config, section)

        kwargs = {
            "email": config.get(section, "email", fallback=""),
            "password": config.get(section, "password", fallback=""),
            # Chaves canônicas (directory/quality) com migração das antigas
            # (default_folder/default_quality): a nova manda quando existe.
            "default_folder": getattr(arguments, "directory", None)
            or valor_texto(config, section, "directory")
            or "QobuzDownloads",
            "destino_explicito": bool(getattr(arguments, "destino_explicito", False)),
            "default_quality": getattr(arguments, "quality", None)
            or valor_texto(config, section, "quality")
            or "27",
            "default_limit": config.get(section, "default_limit", fallback="500"),
            "no_m3u": getattr(arguments, "no_m3u", False)
            or config.getboolean(section, "no_m3u", fallback=False),
            "albums_only": getattr(arguments, "albums_only", False)
            or config.getboolean(section, "albums_only", fallback=False),
            "no_fallback": getattr(arguments, "no_fallback", False)
            or not valor_bool(config, section, "allow_quality_fallback", True),
            "no_database": getattr(arguments, "no_db", False)
            or config.getboolean(section, "no_database", fallback=False),
            "app_id": config.get(section, "app_id", fallback=""),
            # # Segredos separados por vírgula; entradas vazias são descartadas.
            "secrets": [
                s for s in config.get(section, "secrets", fallback="").split(",") if s
            ],
            "folder_format": getattr(arguments, "folder_format", None)
            or config.get(section, "folder_format", fallback=DEFAULT_FOLDER),
            "fallback_folder_format": getattr(arguments, "fallback_folder_format", None)
            or config.get(section, "fallback_folder_format", fallback=DEFAULT_FOLDER),
            "track_format": getattr(arguments, "track_format", None)
            or config.get(section, "track_format", fallback=DEFAULT_TRACK),
            "smart_discography": getattr(arguments, "smart_discography", False)
            or config.getboolean(section, "smart_discography", fallback=False),
            "filter_label": normalize_label_filter(
                getattr(arguments, "filter_label", None)
            ),
            "interactive_sort_date": _merge_bool_opt_in(
                arguments,
                "sort_date",
                config.getboolean(section, "interactive_sort_date", fallback=False),
            ),
            "interactive_skip_quality": _merge_bool_opt_in(
                arguments,
                "skip_quality",
                config.getboolean(section, "interactive_skip_quality", fallback=False),
            ),
            "dry_run": getattr(arguments, "dry_run", False),
            "tag_only": getattr(arguments, "tag_only", False),
            "since_date": getattr(arguments, "since", None)
            or config.get(section, "since_date", fallback="")
            or None,
            "before_date": getattr(arguments, "before", None)
            or config.get(section, "before_date", fallback="")
            or None,
            "verify_after_download": getattr(arguments, "verify_after_download", False)
            or config.getboolean(section, "verify_after_download", fallback=False),
            "ffmpeg_location": getattr(arguments, "ffmpeg_location", None)
            or config.get(section, "ffmpeg_location", fallback=""),
            "progress_json": getattr(arguments, "progress_json", False)
            or config.getboolean(section, "progress_json", fallback=False),
            "progress_bar": (
                False
                if getattr(arguments, "no_progress", False)
                else valor_bool(config, section, "progress_bar", True)
            ),
            "retries": valor_tipado(config, section, "retries", 5),
            "requests_per_minute": valor_tipado(
                config, section, "requests_per_minute", 480
            ),
            "playlist_folder": valor_texto(config, section, "playlist_folder")
            or "Playlist/{playlist_title}",
            "check_storage": (
                arguments.check_storage
                if hasattr(arguments, "check_storage")
                else config.getboolean(section, "check_storage", fallback=True)
            ),
            "various_artists_aliases": config.get(
                section,
                "various_artists_aliases",
                fallback=DEFAULT_VARIOUS_ARTISTS_ALIASES,
            ),
            # Dois estados na sessão: --embed-art/--og-cover ligam,
            # --no-embed-art/--no-og-cover desligam mesmo com true
            # no config.ini (paridade deezer); sem flag vale o config.
            "embed_art": _merge_bool_opt_in(
                arguments,
                "embed_art",
                config.getboolean(section, "embed_art", fallback=True),
            ),
            "og_cover": _merge_bool_opt_in(
                arguments,
                "og_cover",
                config.getboolean(section, "og_cover", fallback=True),
            ),
            # no_cover = não salvar cover.jpg (= save_cover_file invertido);
            # embed_art continua chave separada, como sempre foi aqui.
            "no_cover": getattr(arguments, "no_cover", False)
            or not valor_bool(config, section, "save_cover_file", True),
            "embedded_art_size": getattr(arguments, "embedded_art_size", None)
            or valor_texto(config, section, "embedded_art_size")
            or "org",
            "saved_art_size": getattr(arguments, "saved_art_size", None)
            or valor_texto(config, section, "saved_art_size")
            or "org",
            "multiple_disc_prefix": getattr(arguments, "multiple_disc_prefix", None)
            or config.get(section, "multiple_disc_prefix", fallback="CD"),
            "multiple_disc_one_dir": getattr(arguments, "multiple_disc_one_dir", False)
            or config.getboolean(section, "multiple_disc_one_dir", fallback=False),
            "multiple_disc_track_format": getattr(
                arguments, "multiple_disc_track_format", None
            )
            or config.get(
                section,
                "multiple_disc_track_format",
                fallback=DEFAULT_MULTIPLE_DISC_TRACK,
            ),
            "no_album_artist_tag": getattr(arguments, "no_album_artist_tag", False)
            or config.getboolean(section, "no_album_artist_tag", fallback=False),
            "no_album_title_tag": getattr(arguments, "no_album_title_tag", False)
            or config.getboolean(section, "no_album_title_tag", fallback=False),
            "no_track_artist_tag": getattr(arguments, "no_track_artist_tag", False)
            or config.getboolean(section, "no_track_artist_tag", fallback=False),
            "no_track_title_tag": getattr(arguments, "no_track_title_tag", False)
            or config.getboolean(section, "no_track_title_tag", fallback=False),
            "no_release_date_tag": getattr(arguments, "no_release_date_tag", False)
            or config.getboolean(section, "no_release_date_tag", fallback=False),
            "no_media_type_tag": getattr(arguments, "no_media_type_tag", False)
            or config.getboolean(section, "no_media_type_tag", fallback=False),
            "no_release_type_tag": _flag_ou_config(
                arguments, config, section, "no_release_type_tag"
            ),
            "no_link_tags": _flag_ou_config(arguments, config, section, "no_link_tags"),
            "no_genre_tag": getattr(arguments, "no_genre_tag", False)
            or config.getboolean(section, "no_genre_tag", fallback=False),
            "no_track_number_tag": getattr(arguments, "no_track_number_tag", False)
            or config.getboolean(section, "no_track_number_tag", fallback=False),
            "no_track_total_tag": getattr(arguments, "no_track_total_tag", False)
            or config.getboolean(section, "no_track_total_tag", fallback=False),
            "no_disc_number_tag": getattr(arguments, "no_disc_number_tag", False)
            or config.getboolean(section, "no_disc_number_tag", fallback=False),
            "no_disc_total_tag": getattr(arguments, "no_disc_total_tag", False)
            or config.getboolean(section, "no_disc_total_tag", fallback=False),
            "no_composer_tag": getattr(arguments, "no_composer_tag", False)
            or config.getboolean(section, "no_composer_tag", fallback=False),
            "no_conductor_tag": getattr(arguments, "no_conductor_tag", False)
            or config.getboolean(section, "no_conductor_tag", fallback=False),
            "no_credits_tag": getattr(arguments, "no_credits_tag", False)
            or config.getboolean(section, "no_credits_tag", fallback=False),
            "musicbrainz": getattr(arguments, "musicbrainz", False)
            or config.getboolean(section, "musicbrainz", fallback=False),
            "no_ensemble_tag": getattr(arguments, "no_ensemble_tag", False)
            or config.getboolean(section, "no_ensemble_tag", fallback=False),
            "no_work_tag": getattr(arguments, "no_work_tag", False)
            or config.getboolean(section, "no_work_tag", fallback=False),
            "no_explicit_tag": getattr(arguments, "no_explicit_tag", False)
            or config.getboolean(section, "no_explicit_tag", fallback=False),
            "no_copyright_tag": getattr(arguments, "no_copyright_tag", False)
            or config.getboolean(section, "no_copyright_tag", fallback=False),
            "no_label_tag": getattr(arguments, "no_label_tag", False)
            or config.getboolean(section, "no_label_tag", fallback=False),
            "no_upc_tag": getattr(arguments, "no_upc_tag", False)
            or config.getboolean(section, "no_upc_tag", fallback=False),
            "no_isrc_tag": getattr(arguments, "no_isrc_tag", False)
            or config.getboolean(section, "no_isrc_tag", fallback=False),
            "no_replaygain_tag": getattr(arguments, "no_replaygain_tag", False)
            or config.getboolean(section, "no_replaygain_tag", fallback=False),
            "no_album_url_tag": getattr(arguments, "no_album_url_tag", False)
            or config.getboolean(section, "no_album_url_tag", fallback=False),
            "max_workers": getattr(arguments, "max_workers", None)
            or config.get(section, "max_workers", fallback="3"),
            "segment_workers": getattr(arguments, "segment_workers", None)
            or config.get(section, "segment_workers", fallback="0"),
            "download_parts": getattr(arguments, "download_parts", None)
            or config.get(section, "download_parts", fallback="1"),
            "pipeline": not getattr(arguments, "no_pipeline", False)
            and config.getboolean(section, "pipeline", fallback=True),
            "adaptive_workers": getattr(arguments, "adaptive_workers", False)
            or config.getboolean(section, "adaptive_workers", fallback=False),
            "user_auth_token": config.get(section, "user_auth_token", fallback=""),
            # # --no-sentinel força False; senão vale write_sentinel do config.ini (padrão True).
            "write_sentinel": (
                False
                if getattr(arguments, "no_sentinel", False)
                else config.getboolean(section, "write_sentinel", fallback=True)
            ),
            # Formato/local independentes (padrão lrc+embutida);
            # legado lyrics_ttml/lyrics/save_lrc migra na leitura e
            # --no-lrc-files/--no-embed-lyrics removem o destino.
            # lrc_files/embed_lyrics derivam da matriz no __init__.
            "lyrics_format": _lyrics_format,
            "lyrics_location": _lyrics_location,
            "lyrics_ttml": _lyrics_ttml,
            "lyrics_destino_nenhum": _lyrics_nenhum,
            # Prioridade: lyrics_translation_lang explícito >
            # account_language (config antigo) > pt-BR padrão.
            "lyrics_translation_lang": resolver_idioma_traducao(config, section),
            "fetch_translation": config.getboolean(
                section, "fetch_translation", fallback=True
            ),
            # only_synced_lyrics: regra absoluta (só sincronizada;
            # plana/TTML sem tempos descartada, existente
            # preservada sem sincronizada). False antigo no
            # config/flag legada não reabre plain.
            "only_synced_lyrics": resolver_only_synced_lyrics(
                arguments, config, section
            ),
            # lyrics_word_sync: false = linha por linha (padrão);
            # true = palavra por palavra, tradução no mesmo timestamp.
            "lyrics_word_sync": resolver_lyrics_word_sync(arguments, config, section),
            # Layout da tradução: juntas (padrão) | separadas; layout
            # explícito vence lyrics_separate_translation (compat).
            "lyrics_translation_layout": resolver_lyrics_translation_layout(
                arguments, config, section
            ),
            # --lyrics-auto-translation liga só nesta sessão; senão vale
            # lyrics_auto_translation do config.ini (padrão false).
            "lyrics_auto_translation": _merge_bool_opt_in(
                arguments,
                "lyrics_auto_translation",
                config.getboolean(section, "lyrics_auto_translation", fallback=False),
            ),
            # # --provedor NOME[,NOME] restringe a busca de letras a essas fontes.
            "lyrics_providers": _provedores_de_letra_da_config(
                arguments, config, section
            ),
            # # Opcional: nomes com vírgula extras, separados por ";" (ex.:
            # # artists_with_comma = Tyler, The Creator; Earth, Wind & Fire).
            "artists_with_comma": config.get(
                section, "artists_with_comma", fallback=""
            ),
            # # --continuous-track-numbers liga a numeração 1..N em álbuns multi-disco.
            "continuous_track_numbers": _merge_bool_opt_in(
                arguments,
                "continuous_track_numbers",
                config.getboolean(section, "continuous_track_numbers", fallback=False),
            ),
            # # --no-multi-tags força False; caso contrário, CLI tem precedência sobre config.ini.
            # delay (segundos entre faixas): --delay manda; senão o config.
            "delay": getattr(arguments, "delay", 0)
            or valor_tipado(config, section, "delay", 0),
            "multi_value_tags": (
                False
                if getattr(arguments, "no_multi_tags", False)
                else getattr(
                    arguments,
                    "multi_value_tags",
                    config.getboolean(section, "multi_value_tags", fallback=False),
                )
            ),
        }

        return QobuzDLSettings(**kwargs)
