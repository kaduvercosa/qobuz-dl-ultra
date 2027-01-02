# # ============================================================================
# # metadata.py -- normalização, tagging, arte e informações de áudio.
# # Fluxo principal: _get_tags_to_add() cria tags; tag_flac()/tag_mp3() grava-as.
# # Também cuida de capas embutidas, gêneros, IDs Qobuz, ReplayGain e tags clássicas.
# #
# # Fase 2 do núcleo compartilhado (ultra-core 0.2.0): a ESCRITA final das tags
# # (campos, multi-value, tags de link derivadas do COMMENT, preservação do que
# # já estava no arquivo) é do `ultra_core.tags.gravar_tags`, com o vocabulário
# # Qobuz+Apple de `link_tags.VOCABULARIO`. Aqui continuam a montagem do
# # dicionário/COMMENT a partir da API e os trechos cujo comportamento o núcleo
# # não reproduz sem parâmetro novo, documentados onde ficam: capa embutida
# # (mime detectado dos bytes, encolhimento >16MB no FLAC, falha limpando a capa),
# # vendor="" e padding 8192 do FLAC, e os caminhos que precisam saber se algo
# # mudou sem salvar à toa (`replace_cover_only`/`update_service_links_only`).
# # O COMMENT tem endereço fixo por categoria/slot (01 ORIGEM ... 08 NOTAS,
# # cabeçalho só no painel, slot vazio colapsa, nota sempre no fim): quem
# # monta/mescla é a ponte `qobuz_dl.tags.comentario` (núcleo novo quando
# # presente, reserva local por detecção de recurso) -- aqui só se entregam
# # os valores dos slots que esta execução realmente trouxe.
# # ============================================================================
import io
import logging
import os
import re
import threading
import unicodedata
from typing import Any, Optional, cast

import humanize
import mutagen.id3 as id3
from mutagen.flac import FLAC, Picture, VCFLACDict
from mutagen.id3 import ID3NoHeaderError
from ultra_core.tags import (
    CAMPOS_MULTI_VALOR_PADRAO,
    NOMES_COM_VIRGULA_PADRAO,
    OpcoesTags,
    dimensoes_imagem,
    dividir_multi,
    imagem_quadrada,
)

from qobuz_dl.apple import links as apple_links
from qobuz_dl.auxiliares.marcador_explicito import titulo_versao_canonico
from qobuz_dl.auxiliares.plataforma import mtime_assinatura_confiavel
from qobuz_dl.auxiliares.utils import (
    classify_release_type,
    encontrar_binario,
    get_album_artist,
)
from qobuz_dl.configuracao.settings import QobuzDLSettings
from qobuz_dl.letras import lyrics_comment
from qobuz_dl.tags import comentario as _comentario
from qobuz_dl.tags import link_tags
from qobuz_dl.tags.sessao_arquivo import (
    SessaoArquivo,
    assinatura_arquivo,
    guardar_leitura_cache,
    leitura_cacheada_ou_none,
)

logger = logging.getLogger(__name__)

# # Campos que podem conter vários créditos (ex.: "A, B") e que, com
# # multi_value_tags, viram tags DE VERDADE multivaloradas (uma entrada por
# # valor), em vez de um texto único com separador trocado. A lista é a padrão
# # do núcleo (`ultra_core.tags.CAMPOS_MULTI_VALOR_PADRAO`, a mesma de antes);
# # quem decide quebrar continua sendo `_valores_multi` (lista exata do
# # `_get_tags_to_add`), não o núcleo -- ver `_tags_para_nucleo`.
MULTI_VALUE_FIELDS = set(CAMPOS_MULTI_VALOR_PADRAO)


# # Campos multivalorados: com multi_value_tags, cada campo de
# # MULTI_VALUE_FIELDS (ARTIST, ALBUMARTIST, COMPOSER, GENRE e os *SORT) é
# # gravado como VÁRIOS valores no próprio campo (ARTIST=["A", "B"]); não há
# # campos plurais separados (ARTISTS, ALBUMARTISTS...).


def _split_multi_value(value: str) -> list:
    """Quebra um texto unido por ", " em uma lista de valores individuais.

    Usado para gravar tags multivaloradas de verdade (FLAC: múltiplas
    entradas VORBIS_COMMENT com a mesma chave; ID3v2.4: múltiplos valores
    de texto no mesmo frame), em vez de apenas trocar o separador dentro de
    uma única string -- que era o bug original (tudo virava "A ; B" num só
    campo, sem nenhuma separação real).

    Delega ao núcleo SEM nomes protegidos: este é o fallback legado de
    `_valores_multi` (quando não há lista exata), que sempre quebrou sem
    proteção; proteger aqui mudaria o resultado.
    """
    return dividir_multi(value, ())


# # Nomes que TÊM vírgula no próprio nome. Sem proteção, "Tyler, The Creator"
# # virava dois artistas ("Tyler" e "The Creator"), porque a API do Qobuz
# # entrega créditos como texto separado por vírgula ("Nome, Papel, Papel").
# # Nomes extras podem ser informados em config.ini (artists_with_comma, separados
# # por ";"); nomes estruturados vindos da própria API (lista "artists") também
# # são protegidos automaticamente. A lista embutida é a padrão do núcleo
# # (`ultra_core.tags.NOMES_COM_VIRGULA_PADRAO`, a mesma de antes).
NOMES_COM_VIRGULA = NOMES_COM_VIRGULA_PADRAO

_PH_ABRE, _PH_FECHA = "", ""


def _nomes_protegidos(
    qobuz_album: Any = None, qobuz_item: Any = None, settings: Any = None
) -> list:
    """Nomes com vírgula que não devem ser quebrados, do mais longo ao mais curto.

    União de: lista embutida, config (settings.artists_with_comma) e nomes de
    artistas ESTRUTURADOS da API (lista "artists": cada entrada é UMA pessoa/grupo
    com seus papéis, então uma vírgula ali faz parte do nome). Os campos de texto
    "artist"/"performer" não entram: neles o Qobuz às vezes junta "A, B" de verdade.
    """
    nomes = set(NOMES_COM_VIRGULA)
    for extra in getattr(settings, "artists_with_comma", None) or ():
        if isinstance(extra, str) and "," in extra:
            nomes.add(extra.strip())
    for fonte in (qobuz_album, qobuz_item):
        if not isinstance(fonte, dict):
            continue
        lista = fonte.get("artists")
        if not isinstance(lista, list):
            continue
        for artista in lista:
            nome = artista.get("name") if isinstance(artista, dict) else None
            if isinstance(nome, str) and "," in nome:
                nomes.add(nome.strip())
    return sorted(nomes, key=len, reverse=True)


def _split_protegido(texto: Any, sep: str, protegidos: Any) -> list:
    """Como ``texto.split(sep)``, mas sem quebrar nomes protegidos.

    Cada nome protegido (sem diferenciar maiúsculas, só como palavra inteira) é
    trocado por um marcador antes de quebrar e restaurado depois. Devolve as
    partes sem espaços nas pontas e sem vazios.

    Fica local (não delega a `ultra_core.tags.dividir_multi`): aqui o
    separador é arbitrário (a leitura dos créditos da API quebra em ","),
    enquanto o núcleo só quebra campos multivalorados em ", ".
    """
    if not texto or not isinstance(texto, str):
        return []
    restaurar: dict[str, str] = {}
    trabalho = texto
    for nome in protegidos or ():
        padrao = re.compile(r"(?<!\w)" + re.escape(nome) + r"(?!\w)", re.IGNORECASE)

        def _troca(m: Any) -> Any:
            marcador = f"{_PH_ABRE}{len(restaurar)}{_PH_FECHA}"
            restaurar[marcador] = m.group(0)
            return marcador

        trabalho = padrao.sub(_troca, trabalho)
    partes = []
    for parte in trabalho.split(sep):
        parte = parte.strip()
        for marcador, original in restaurar.items():
            parte = parte.replace(marcador, original)
        if parte:
            partes.append(parte)
    return partes


def _valores_multi(chave: str, valor: Any, multi_out: Any = None) -> Any:
    """Lista a gravar numa tag multivalorada (ou None se não é multivalorada).

    Prefere a lista EXATA montada em ``_get_tags_to_add`` (que sabe que
    "Tyler, The Creator" é um artista só); cai no split por ", " só se não houver
    lista ou se o texto da tag já não corresponde a ela.
    """
    if chave not in MULTI_VALUE_FIELDS or not isinstance(valor, str):
        return None
    lista = (multi_out or {}).get(chave)
    if lista and ", ".join(lista) == valor:
        return list(lista)
    if ", " in valor:
        return _split_multi_value(valor)
    return None


COPYRIGHT, PHON_COPYRIGHT = "\u00a9", "\u2117"
# ANTES: os dois valores estavam trocados ("\u2117", "\u00a9") -- COPYRIGHT
# (usado pro marcador "(C)") recebia o símbolo de copyright FONOGRÁFICO
# (℗), e PHON_COPYRIGHT (usado pro marcador "(P)") recebia o símbolo de
# copyright comum (©). O oposto do que os nomes das variáveis dizem, e do
# padrão real: (C) = © (obra), (P) = ℗ (gravação sonora). Achado
# escrevendo teste pra _format_copyright().
# # Limite máximo de um bloco de metadados FLAC: 0xFFFFFF bytes.
FLAC_MAX_BLOCKSIZE = 16777215

# # Chaves do dicionário que o MP3 grava (e em qual frame). A escrita é do
# # núcleo (`gravar_tags`, cujo mapeamento ID3 coincide com este para estas
# # chaves); esta tabela continua sendo o FILTRO do MP3 em `tag_mp3`: chave
# # fora dela não vira frame, como sempre foi -- o núcleo gravaria tudo
# # em TXXX/frames próprios, o que mudaria o arquivo. IDs do MusicBrainz
# # entram à parte (padrão Picard, que o núcleo também grava).
ID3_LEGEND = {
    "albumartist": id3.TPE2,
    "album": id3.TALB,
    "artist": id3.TPE1,
    "title": id3.TIT2,
    "date": id3.TDRC,
    "mediatype": id3.TMED,
    "releasetype": id3.TXXX,
    "genre": id3.TCON,
    "composer": id3.TCOM,
    "itunesadvisory": id3.TXXX,
    "copyright": id3.TCOP,
    "label": id3.TPUB,
    "barcode": id3.TXXX,
    "isrc": id3.TSRC,
    "comment": id3.COMM,
    "year": id3.TYER,
    "performer": id3.TOPE,
    # IDs usados por sync-playlist, .m3u e pela identificação de faixas na
    # pasta única de playlist. Sem estas chaves o MP3 não gravava o ID.
    "QOBUZTRACKID": id3.TXXX,
    "QOBUZALBUMID": id3.TXXX,
    "QOBUZ TRACK ID": id3.TXXX,
    "QOBUZ ALBUM ID": id3.TXXX,
    "QOBUZ ALBUM URL": id3.TXXX,
    "replaygain_track_gain": id3.TXXX,
    "replaygain_track_peak": id3.TXXX,
    "conductor": id3.TPE3,
    "lyricist": id3.TEXT,
    "producer": id3.TXXX,
    "mixer": id3.TXXX,
    "engineer": id3.TXXX,
    "arranger": id3.TXXX,
    "ensemble": id3.TXXX,
    "work": id3.TIT1,
    "artistsort": id3.TSOP,
    "albumartistsort": id3.TSO2,
    "titlesort": id3.TSOT,
    "albumsort": id3.TSOA,
    "compilation": id3.TCMP,
    "explicit": id3.TXXX,
    "rating": id3.TXXX,
    "cover_source": id3.TXXX,
    "replaygain_album_gain": id3.TXXX,
    "replaygain_album_peak": id3.TXXX,
}

EMB_COVER_NAME = "embed_cover.jpg"
COVER_SOURCE_TAG = "COVER_SOURCE"
COVER_SOURCE_APPLE = "Apple/iTunes"  # mesmo texto do comando `tags` e da busca Apple
COVER_SOURCE_QOBUZ = "Qobuz"
COVER_SOURCE_UNKNOWN = "Desconhecida"

# # Gêneros que o Qobuz às vezes devolve em francês, traduzidos para o inglês
# # padrão para a biblioteca não ficar com "Jazz vocal" e "Vocal Jazz" juntos.
# # Fonte das chaves: a árvore de gêneros da loja do Qobuz em francês (nível
# # principal e subgêneros). Gêneros que já são iguais em inglês (Jazz, Metal,
# # Reggae, House, Techno...) não entram. Use `translate_genre()` para consultar:
# # ela ignora caixa, acento e pontuação, então "Jazz vocal" e "jazz Vocal" valem.
LOCAL_GENRE_MAP = {
    # --- entradas originais ---
    "Électronique": "Electronic",
    "Ambiance": "Ambient",
    "Classique": "Classical",
    "Musique de chambre": "Chamber Music",
    "Opéra": "Opera",
    "Chorale": "Choral",
    "Symphonique": "Symphonic",
    "Bande Originale": "Soundtrack",
    "Musique de film": "Soundtrack",
    "Comédie Musicale": "Musical",
    "Bande originale de jeu vidéo": "Video Game Soundtrack",
    "Jazz Vocal": "Vocal Jazz",
    "Jazz Contemporain": "Contemporary Jazz",
    "Musiques du monde": "World",
    "Musique celtique": "Celtic",
    "Musique latine": "Latin",
    "Variété Française": "French Pop",
    "Alternatif et Indé": "Alternative & Indie",
    "Enfants": "Children's Music",
    "Berceuses": "Lullabies",
    "Poésie et Littérature": "Spoken Word",
    "Livres Audio": "Audiobooks",
    "Humour": "Comedy",
    "Religieux": "Religious",
    "Détente": "Relaxation",
    "Fêtes": "Holiday",
    # --- Nível principal ---
    "Chanson française": "French Chanson",
    "Chanson francophone": "French Chanson",
    "Bandes originales": "Soundtrack",
    # --- Pop/Rock ---
    "Variété internationale": "International Pop",
    "Rock progressif": "Progressive Rock",
    "Rock français": "French Rock",
    "Pop indé": "Indie Pop",
    # --- Chanson ---
    "Chanson française rétro": "Retro French Chanson",
    "Chanson francophone rétro": "Retro French Chanson",
    "Interprètes de chanson française": "French Chanson Performers",
    "Interprètes de chanson francophone": "French Chanson Performers",
    # --- Jazz ---
    "Be Bop": "Bebop",
    "Jazz manouche": "Gypsy Jazz",
    "Jazz traditionnel & New Orleans": "Traditional Jazz & New Orleans",
    # --- Classique ---
    "Électronique ou concrète": "Electronic or Concrete Music",
    "Mélodies & Lieder": "Art Song & Lieder",
    "Musique concertante": "Concertos",
    "Musique symphonique": "Symphonic",
    "Musique chorale (pour chœur)": "Choral",
    "Musique vocale (profane et sacrée)": "Vocal Music (Secular & Sacred)",
    "Musique vocale profane": "Secular Vocal Music",
    "Musique vocale sacrée": "Sacred Vocal Music",
    "Opérette": "Operetta",
    "Extraits d'opéra": "Opera Excerpts",
    "Piano solo": "Solo Piano",
    "Lieder (Allemagne)": "Lieder (Germany)",
    # --- Bandes originales ---
    "Bandes originales de films": "Film Soundtrack",
    "Musiques pour le cinéma": "Film Music",
    "Comédies musicales": "Musical",
    "Jeux vidéo": "Video Game Soundtrack",
    "Séries TV": "TV Soundtrack",
    # --- Musiques du monde ---
    "Afrique": "Africa",
    "Amérique du Nord": "North America",
    "Brésil": "Brazil",
    "Allemagne": "Germany",
}


def _chave_genero(nome: Any) -> str:
    """Minúsculas, sem acento nem pontuação: 'Jazz vocal' == 'jazzvocal'."""
    base = unicodedata.normalize("NFKD", str(nome or ""))
    sem_acento = "".join(c for c in base if not unicodedata.combining(c))
    return re.sub(r"[\W_]+", "", sem_acento.casefold())


_GENRE_MAP_NORMALIZADO = {_chave_genero(k): v for k, v in LOCAL_GENRE_MAP.items()}


def translate_genre(nome: Any) -> Any:
    """Traduz um gênero do francês para o inglês pelo LOCAL_GENRE_MAP.

    Acha a entrada mesmo que a caixa, os acentos ou a pontuação mudem ("jazz
    vocal", "Electronique", "Extraits d’opéra"). Sem entrada, devolve o gênero
    como veio; vazio ou None também voltam como vieram.
    """
    if not nome:
        return nome
    return LOCAL_GENRE_MAP.get(nome) or _GENRE_MAP_NORMALIZADO.get(
        _chave_genero(nome), nome
    )


# # Move artigos iniciais para o final: "The Beatles" -> "Beatles, The".
def _make_sort_name(name: Any) -> str:
    """
    Deriva o nome de ordenacao movendo artigos iniciais pro fim.
    "The Beatles" -> "Beatles, The"
    Suporta listas de artistas.
    """
    if not name:
        return ""

    if isinstance(name, list):
        return ", ".join(_make_sort_name(n) for n in name if n)

    name = str(name)
    articles = (
        "The ",
        "A ",
        "An ",
        "Os ",
        "As ",
        "O ",
        "A ",
        "Los ",
        "Las ",
        "El ",
        "La ",
        "Les ",
        "Le ",
        "L'",
        "Die ",
        "Das ",
        "Der ",
        "Gli ",
        "Le ",
        "I ",
        "Il ",
    )
    for art in articles:
        if name.startswith(art):
            return name[len(art) :].strip() + ", " + art.strip()
    return name


# # Acrescenta a versão sem duplicá-la quando ela já faz parte do título.
def _get_title_with_version(title: str = "", version: str = "") -> str:
    """Título com versão, sem duplicar sufixo explícito.

    ``Live Forever`` + ``Live`` ganha ``(Live)``; ``Song (Live)``
    + ``Live`` não duplica (palavra solta não é versão).
    """
    from qobuz_dl.auxiliares.marcador_explicito import titulo_ja_traz_versao

    if version and not titulo_ja_traz_versao(title, version):
        return f"{title} ({version})"
    return title


# # Monta o título de uma faixa, incluindo versão e obra clássica quando existir.
def _get_title(track_dict: Any) -> Any:
    """Get base track title without version."""
    title = track_dict["title"]
    version = track_dict.get("version")
    if version:
        title = f"{title} ({version})"
    if track_dict.get("work"):
        title = f"{track_dict['work']}: {title}"

    return title


# # Converte marcadores (P)/(C) nos símbolos Unicode usados nas tags.
def _format_copyright(s: str) -> str:
    """Format copyright string for tags.

    Sem copyright é ausência, nunca o literal "n/a" (igual ao tidal).
    """
    if s and s.strip().lower() == "n/a":
        return ""
    if s:
        s = s.replace("(P)", PHON_COPYRIGHT)
        s = s.replace("(C)", COPYRIGHT)
    return s


def _eh_various_artists(qobuz_album: dict, settings: Any = None) -> bool:
    """True se o álbum-artista está na lista de coletâneas (various_artists_aliases)."""
    aliases = getattr(settings, "various_artists_aliases", None) or frozenset()
    if not aliases:
        return False
    nomes = get_album_artist(qobuz_album) or []
    return any(str(n).strip().casefold() in aliases for n in nomes)


def _tracktotal_do_disco(qobuz_album: dict, qobuz_item: dict) -> str:
    """TRACKTOTAL por disco: total de faixas do disco atual, não do álbum inteiro.

    Só aplica quando o álbum tem mais de um disco e a lista de faixas está
    completa; caso contrário, mantém o total do álbum (faixa avulsa, playlist,
    álbum parcialmente listado).
    """
    total = qobuz_album.get("tracks_count") or 1
    items = (qobuz_album.get("tracks") or {}).get("items") or []
    if (qobuz_album.get("media_count") or 1) > 1 and len(items) == total:
        disco = qobuz_item.get("media_number", 1)
        no_disco = sum(1 for t in items if t.get("media_number", 1) == disco)
        if no_disco:
            return str(no_disco)
    return str(total)


def _numeracao_continua(qobuz_album: dict, qobuz_item: dict) -> Any:
    """Numeração contínua (1..N) das faixas de um álbum com vários discos.

    Retorna (numero, total) quando o álbum tem mais de um disco E a lista de
    faixas está completa (len(items) == tracks_count) E a faixa atual está
    nessa lista. Nos demais casos (disco único, faixa avulsa, playlist, lista
    parcial) retorna None e o chamador mantém o comportamento anterior.

    Só é usada com `continuous_track_numbers` ligado (padrão: desligado, e o
    TRACKNUMBER fica por disco). Só afeta TRACKNUMBER/TRACKTOTAL/TRCK. DISCNUMBER/DISCTOTAL/TPOS continuam
    sendo gravados (é por eles que o player divide a lista por disco) e o nome
    do arquivo continua usando o número por disco.
    """
    total = qobuz_album.get("tracks_count") or 0
    items = (qobuz_album.get("tracks") or {}).get("items") or []
    if (qobuz_album.get("media_count") or 1) <= 1 or not total:
        return None
    if len(items) != total:
        return None

    def _ordem(t: Any) -> Any:
        try:
            disco = int(t.get("media_number") or 1)
        except (TypeError, ValueError):
            disco = 1
        try:
            faixa = int(t.get("track_number") or 0)
        except (TypeError, ValueError):
            faixa = 0
        return (disco, faixa)

    ordenadas = sorted(items, key=_ordem)
    atual = qobuz_item.get("id")
    posicao = None
    if atual is not None:
        for i, t in enumerate(ordenadas, 1):
            if t.get("id") == atual:
                posicao = i
                break
    if posicao is None:
        chave = _ordem(qobuz_item)
        for i, t in enumerate(ordenadas, 1):
            if _ordem(t) == chave:
                posicao = i
                break
    if posicao is None:
        return None
    return posicao, total


# # Remove caminhos/setas de gênero e elimina gêneros repetidos.
def _format_genres(genres: list) -> str:
    """Format genre list for tags."""
    genres = re.findall(r"([^\u2192\/]+)", "/".join(genres))
    no_repeats = []
    for g in genres:
        if g not in no_repeats:
            no_repeats.append(g)
    return ", ".join(no_repeats)


# # Procura a imagem temporária de embed na pasta atual e na pasta pai.
# Funções do campo `performers` da API -> tag de crédito. As funções são
# comparadas sem maiúsculas/símbolos ("Mixing Engineer" == "MixingEngineer").
_CREDIT_ROLES = {
    "LYRICIST": {"lyricist", "composerlyricist"},
    "PRODUCER": {"producer", "coproducer", "executiveproducer"},
    "MIXER": {"mixer", "mixingengineer"},
    "ENGINEER": {"engineer", "recordingengineer", "soundengineer"},
    "ARRANGER": {"arranger"},
}


def _extract_credits(performers_str: Any, protegidos: Any = ()) -> dict:
    """Extrai créditos de produção do texto `performers` da API.

    O texto vem como "Nome, Funcao1, Funcao2 - Outro Nome, Funcao". Devolve
    {TAG: [nomes]} só para as tags que têm pelo menos um nome.
    """
    if not performers_str or not isinstance(performers_str, str):
        return {}
    encontrados: dict = {tag: [] for tag in _CREDIT_ROLES}
    for bloco in performers_str.split(" - "):
        partes = _split_protegido(bloco, ",", protegidos)
        if len(partes) <= 1:
            continue
        nome = partes[0].strip()
        if not nome:
            continue
        funcoes = {re.sub(r"[^a-z]", "", f.lower()) for f in partes[1:]}
        for tag, aceitas in _CREDIT_ROLES.items():
            if funcoes & aceitas and nome not in encontrados[tag]:
                encontrados[tag].append(nome)
    return {tag: nomes for tag, nomes in encontrados.items() if nomes}


def track_artist_names(qobuz_album: dict, qobuz_item: dict) -> list:
    """Lista de artistas da faixa (principal + participações), como na tag ARTIST."""
    multi: dict = {}
    _get_tags_to_add(qobuz_album, qobuz_item, QobuzDLSettings(), multi_out=multi)
    return list(multi.get("ARTIST") or [])


def _tem_valor(valor: Any) -> bool:
    """True se a API trouxe um valor utilizável (None e texto vazio não contam)."""
    return valor is not None and str(valor).strip() != ""


def _get_cover_path(root_dir: Any, override: Any = None) -> Any:
    """
    Auxiliary function to locate the embedded cover art path.
    """
    if override and os.path.isfile(override):
        return override
    emb_image = os.path.join(root_dir, EMB_COVER_NAME)
    multi_emb_image = os.path.join(
        os.path.abspath(os.path.join(root_dir, os.pardir)), EMB_COVER_NAME
    )
    if os.path.isfile(emb_image):
        return emb_image
    elif os.path.isfile(multi_emb_image):
        return multi_emb_image
    return None


# # Normaliza nomes para comparação de duplicidade sem diferença de acentos/caixa.
def _normalize_name(name: Any) -> str:
    """Removes accents, invisible spaces, and converts to lowercase for strict duplicate checking."""
    if isinstance(name, list):
        name = ", ".join(str(n) for n in name if n)
    return (
        unicodedata.normalize("NFKD", str(name))
        .encode("ASCII", "ignore")
        .decode("utf-8")
        .lower()
        .strip()
    )


# # Sem Pillow (a-Shell): recompacta com o ffmpeg, que o projeto já usa.
# -q:v do encoder MJPEG: 2 = melhor qualidade, 31 = pior. Espelha 95 -> 50 do Pillow.
_FFMPEG_QUALITIES = (2, 3, 4, 5, 7, 9, 12, 16)
_FFMPEG_SCALES = (0.9, 0.8, 0.7, 0.6, 0.5, 0.4, 0.3, 0.2)


def _run_ffmpeg_jpeg(
    ffmpeg: Any, image_path: Any, out_path: Any, quality: Any, scale: Any = None
) -> Any:
    """Roda o ffmpeg uma vez e devolve os bytes do JPEG gerado (ou None)."""
    import subprocess

    filters = ["-vf", f"scale=trunc(iw*{scale}):trunc(ih*{scale})"] if scale else []
    from qobuz_dl.auxiliares.ffmpeg import argv_para

    try:
        subprocess.run(
            argv_para(
                ffmpeg,
                [
                    "-nostdin",
                    "-y",
                    "-loglevel",
                    "error",
                    "-i",
                    image_path,
                    "-frames:v",
                    "1",
                    *filters,
                    "-q:v",
                    str(quality),
                    out_path,
                ],
            ),
            check=True,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=120,
        )
        with open(out_path, "rb") as handle:
            return handle.read()
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("ffmpeg não conseguiu recompactar a capa: %s", exc)
        return None


def _shrink_with_ffmpeg(image_path: Any, max_bytes: Any) -> Any:
    """Mesma estratégia do Pillow (qualidade primeiro, depois dimensões), via ffmpeg.

    Devolve os bytes do JPEG ou None se não houver ffmpeg, se ele falhar ou se
    nem na menor escala a imagem couber.
    """
    ffmpeg = encontrar_binario("ffmpeg")
    if not ffmpeg:
        return None
    import tempfile

    with tempfile.TemporaryDirectory(prefix="qdl_cover_") as workdir:
        out_path = os.path.join(workdir, "capa.jpg")
        for quality in _FFMPEG_QUALITIES:
            data = _run_ffmpeg_jpeg(ffmpeg, image_path, out_path, quality)
            if data is None:
                return None  # o ffmpeg em si falhou: não adianta insistir
            if len(data) <= max_bytes:
                return data
        for scale in _FFMPEG_SCALES:
            data = _run_ffmpeg_jpeg(ffmpeg, image_path, out_path, 4, scale)
            if data is None:
                return None
            if len(data) <= max_bytes:
                return data
    return None


# # Recompacta a capa em memória para respeitar o limite do bloco FLAC.
def _shrink_image_to_fit(image_path: Any, max_bytes: Any) -> Any:
    """
    Recompacta/redimensiona uma imagem ate' caber em max_bytes, priorizando
    a qualidade -- so' reduz o minimo necessario pra caber no limite.

    Estrategia em 2 fases, sempre tentando a opcao menos destrutiva primeiro:
      1. Mantem a resolucao original, so' reduz a qualidade de compressao
         JPEG em passos (95 -> 50). Isso sozinho ja resolve a grande maioria
         dos casos sem perda perceptivel nenhuma, porque a capa "org" da
         Qobuz normalmente nao vem no JPEG mais compacto possivel.
      2. So' se a fase 1 nao for suficiente (imagem com resolucao MUITO
         alta), reduz as dimensoes gradualmente (90% -> 20%, em passos de
         10%) mantendo qualidade 85, ate' caber.

    Retorna os bytes da imagem re-encodada (JPEG), ou None se o Pillow nao
    estiver disponivel ou a imagem nao puder ser processada -- nesses casos
    o chamador decide o que fazer (ex: pular o embed, como ja fazia antes).
    """
    try:
        from PIL import Image

        Image.new("RGB", (1, 1))  # no a-Shell o import passa e o núcleo C falha aqui
    except Exception:  # noqa: BLE001 -- ImportError, OSError do dlopen etc.
        data = _shrink_with_ffmpeg(image_path, max_bytes)
        if data is not None:
            logger.info("Capa recompactada com o ffmpeg (Pillow indisponível).")
            return data
        logger.warning(
            "Nao e' possivel recompactar a capa que excede o limite de 16MB do "
            "FLAC: o Pillow nao esta disponivel e o ffmpeg nao conseguiu. "
            "Instale o ffmpeg ou o Pillow (pip install Pillow)."
        )
        return None

    try:
        with Image.open(image_path) as src:
            image: Image.Image = src
            if image.mode not in ("RGB", "L"):
                image = image.convert("RGB")
            resampling = getattr(Image, "Resampling", Image)
            lanczos = resampling.LANCZOS

            for quality in (95, 90, 85, 80, 75, 70, 60, 50):
                buf = io.BytesIO()
                image.save(buf, format="JPEG", quality=quality, optimize=True)
                if buf.tell() <= max_bytes:
                    return buf.getvalue()

            width, height = image.size
            scale = 0.9
            while scale > 0.19:
                new_size = (max(1, int(width * scale)), max(1, int(height * scale)))
                resized = image.resize(new_size, lanczos)
                buf = io.BytesIO()
                resized.save(buf, format="JPEG", quality=85, optimize=True)
                if buf.tell() <= max_bytes:
                    return buf.getvalue()
                scale -= 0.1

            return None
    except Exception as e:
        logger.error(f"Falha ao recompactar a capa: {e}", exc_info=True)
        return None


def _get_cover_source(tags: Any) -> str:
    """Lê a origem da capa armazenada nas tags"""
    if not tags:
        return COVER_SOURCE_UNKNOWN

    value = tags.get(COVER_SOURCE_TAG)

    if isinstance(value, (list, tuple)):
        value = value[0] if value else ""

    return str(value or COVER_SOURCE_UNKNOWN).strip()


def _set_cover_source(tags: Any, source: Optional[str]) -> None:
    """Grava ou remove a origem da capa"""
    if source:
        tags[COVER_SOURCE_TAG] = str(source).strip()
    else:
        tags.pop(COVER_SOURCE_TAG, None)


def _id_do_artista(qobuz_album: Any, qobuz_item: Any) -> Any:
    """ID do artista principal: o do álbum e, na falta dele, o da faixa."""
    for dono, chave in ((qobuz_album, "artist"), (qobuz_item, "performer")):
        achado = ((dono or {}).get(chave) or {}).get("id")
        if achado:
            return achado
    return None


def _linhas_links_qobuz(
    track_id: object, album_id: object, artist_id: object = None
) -> list[str]:
    """Linhas do COMMENT com os links open.qobuz.com da faixa, álbum e artista.

    Esses links abrem direto no app do Qobuz. Sem ID (ausente ou "?"), a linha
    correspondente não é gerada.
    """
    linhas: list[str] = []
    for rotulo, tipo, ident in (
        ("Faixa Qobuz", "track", track_id),
        ("Álbum Qobuz", "album", album_id),
        ("Artista Qobuz", "artist", artist_id),
    ):
        ident_txt = str(ident if ident is not None else "").strip()
        if ident_txt and ident_txt != "?":
            linhas.append(f"{rotulo}: https://open.qobuz.com/{tipo}/{ident_txt}")
    return linhas


def _linhas_links_servicos_existentes(comentario: Any) -> list[str]:
    """Extrai links Qobuz/Apple existentes sem os consultar ou reescrever.

    Pelo slot do registro (04/05), legado inclusive (``Track Qobuz:``,
    ``Álbum na Apple Music:``), com o texto como estava no arquivo.
    """
    linhas: list[str] = []
    for linha in _comentario.analisar_comentario(comentario):
        if (
            linha.slot
            in (
                "faixa_servico",
                "album_servico",
                "artista_servico",
                "faixa_apple",
                "album_apple",
            )
            and linha.valor
            and linha.texto not in linhas
        ):
            linhas.append(linha.texto)
    return linhas


def _aplicar_links_flac(audio: Any, comentario: Any, settings: Any = None) -> bool:
    """Grava no FLAC a URL pura de cada link do COMMENT (`link_tags.LINKS`).

    As tags seguem o COMMENT: link novo ou trocado atualiza a tag, e link que
    saiu do COMMENT (por exemplo, a faixa Apple de uma edição antiga) remove a
    tag, porque link errado é pior que link ausente. Devolve True se mudou algo.

    Fica local só para `replace_cover_only`/`update_service_links_only`, que
    precisam do "mudou?" para não salvar à toa (o `gravar_tags` do núcleo
    sempre salva e não devolve isso). Em `tag_flac`/`tag_mp3` quem aplica os
    links é o núcleo, com o mesmo vocabulário.

    Com `no_link_tags`, as tags de link que já estão no arquivo são
    REMOVIDAS (desligar a opção não é só "não gravar de novo": quem desligou
    não quer a tag no arquivo), igual aos demais toggles `no_*_tag`.
    """
    if getattr(settings, "no_link_tags", False):
        mudou = False
        for campo in link_tags.CAMPOS_VORBIS:
            if audio.get(campo):
                del audio[campo]
                mudou = True
        return mudou
    urls = link_tags.urls_do_comentario(comentario)
    mudou = False
    for campo in link_tags.CAMPOS_VORBIS:
        atual = audio.get(campo) or []
        atual = [atual] if isinstance(atual, str) else list(atual)
        if campo in urls:
            if atual != [urls[campo]]:
                audio[campo] = urls[campo]
                mudou = True
        elif atual:
            del audio[campo]
            mudou = True
    return mudou


def _aplicar_links_id3(audio: Any, comentario: Any, settings: Any = None) -> bool:
    """Como `_aplicar_links_flac`, em frames `WXXX` (URL definida pelo usuário)."""
    if getattr(settings, "no_link_tags", False):
        mudou = False
        for _prefixo, _campo, descricao in link_tags.LINKS:
            if audio.pop(f"WXXX:{descricao}", None) is not None:
                mudou = True
        return mudou
    urls = link_tags.urls_do_comentario(comentario)
    mudou = False
    for _prefixo, campo, descricao in link_tags.LINKS:
        chave = f"WXXX:{descricao}"
        existente = audio.get(chave)
        url = urls.get(campo)
        if url:
            try:
                url.encode("latin-1")  # o ID3 grava a URL em Latin-1
            except UnicodeEncodeError:
                url = None
        if url:
            if existente is None or str(existente.url) != url:
                audio.pop(chave, None)
                audio.add(id3.WXXX(encoding=3, desc=descricao, url=url))
                mudou = True
        elif existente is not None:
            audio.pop(chave, None)
            mudou = True
    return mudou


def _linhas_links_apple(
    qobuz_album: Any, qobuz_item: Any, comentario_atual: Any
) -> list[str]:
    """Linhas "Faixa/Álbum Apple Music" do COMMENT (ver apple_links.py).

    Usa o que a busca da capa achou nesta execução e mantém as linhas que o
    arquivo já tinha quando a Apple não foi consultada ou não achou.
    """
    try:
        return apple_links.linhas_para(
            (qobuz_album or {}).get("id"), qobuz_item, comentario_atual
        )
    except Exception:  # os links são um bônus: nunca derrubam a gravação das tags
        logger.debug("Falha ao montar os links do Apple Music", exc_info=True)
        return []


def _cover_comment_line(source: Optional[str]) -> str:
    """Gera a linha legível da origem da capa"""
    return f"Capa: {source or COVER_SOURCE_UNKNOWN}"


def _slots_de_linhas(linhas: Any) -> dict[str, str]:
    """Linhas prontas ("Faixa Qobuz: https://...") -> {slot: valor}."""
    valores: dict[str, str] = {}
    for linha in _comentario.analisar_comentario(list(linhas or [])):
        if linha.tecnica and linha.valor:
            valores.setdefault(linha.slot, linha.valor)
    return valores


def _valores_links_apple(
    qobuz_album: Any, qobuz_item: Any, comentario_atual: Any
) -> dict[str, str]:
    """{slot: URL} Apple desta execução (registro + preservado do arquivo).

    Falha na montagem devolve ``{}``: sem valor novo, o mesclar mantém
    os slots Apple que o arquivo já tinha (vazio nunca apaga).
    """
    return _slots_de_linhas(
        _linhas_links_apple(qobuz_album, qobuz_item, comentario_atual)
    )


def _valores_capa(size_text: str, req_size: Any, fonte_capa: str) -> dict[str, str]:
    """Slots 06.1/06.2 da capa nova, no mesmo formato FLAC e MP3.

    O MP3 não grava mais o ``Cover:`` legado do ``--covers-only``:
    capa nova sai sempre ``Capa embutida:`` + ``Capa:`` (rótulo único);
    o ``Cover:`` antigo continua sendo lido pelo slot 06.1.
    """
    cover_kind = "Original" if req_size == "org" else "Redimensionada"
    return {
        "capa_embutida": f"{size_text} | {cover_kind} | Solicitada: {req_size}",
        "capa": fonte_capa,
    }


# Trechos do formato antigo do MP3 ("Qobuz | 24b/96kHz | Estéreo |
# Trk ID: 1"): gerenciados também, mas só contam como tal num comentário
# que tem alguma linha técnica de verdade (senão "Estéreo" sozinho
# poderia ser nota do usuário). No caminho completo eles saem (a
# qualidade/canais novos entram nos slots 02); nos parciais ficam.
_TRECHOS_COMMENT_ANTIGO = frozenset(
    {"Qobuz", "Mono", "Estéreo", "4.0", "5.1", "7.1", "Original", "Redimensionada"}
)
_RE_QUALIDADE_ANTIGA = re.compile(r"^\d+b/[\d.,]+kHz$")


def _eh_fragmento_legado(texto: str) -> bool:
    """Fragmento gerenciado do MP3 antigo, inclusive composto.

    "Qobuz | 24b/96kHz | Estéreo" chega como um trecho só (o corte
    legado só parte diante de rótulo técnico): é fragmento quando
    todas as partes por ``" | "`` são gerenciadas.
    """
    partes = [parte.strip() for parte in str(texto).split(" | ") if parte.strip()]
    return bool(partes) and all(
        parte in _TRECHOS_COMMENT_ANTIGO
        or _RE_QUALIDADE_ANTIGA.match(parte)
        or parte.startswith("Solicitada:")
        for parte in partes
    )


def _filtrar_comentario_antigo(
    comentario: Any, remover: Any = (), completo: bool = False
) -> str:
    """COMMENT antigo pronto para mesclar: sem os slots a remover.

    ``remover`` é só para slot que esta execução sabe que ficou vazio
    (ex.: ``Máx. no Qobuz`` quando o arquivo já está no máximo, ou
    ``Hi-res:`` do MP3 quando o probe deu certo) -- o mesclar, por
    contrato, nunca apaga com vazio. ``completo`` (download/retag)
    também tira os fragmentos gerenciados do formato antigo.
    """
    linhas = _comentario.analisar_comentario(comentario)
    tem_tecnica = any(linha.tecnica for linha in linhas)
    remover_set = set(remover or ())
    mantidas: list[str] = []
    for linha in linhas:
        if linha.slot in remover_set:
            continue
        if (
            completo
            and tem_tecnica
            and not linha.tecnica
            and _eh_fragmento_legado(linha.texto)
        ):
            continue
        mantidas.append(linha.texto)
    return "\n".join(mantidas)


def _montar_comentario_final(
    comentario_atual: Any,
    valores: dict[str, str],
    remover: Any = (),
    completo: bool = False,
) -> str:
    """COMMENT final pelo registro: troca no slot, mantém o resto.

    Valor igual ao que já está no slot não entra como explícito: a
    linha antiga fica com o texto dela (legado preservado até a parte
    ser reescrita por outro motivo). Slot sem valor novo mantém o
    antigo -- capa, letra, links e nota (08) inclusive.
    """
    base = _filtrar_comentario_antigo(
        comentario_atual, remover=remover, completo=completo
    )
    diferentes = {
        slot: valor
        for slot, valor in (valores or {}).items()
        if valor and _comentario.valor_do_slot_comentario(base, slot) != valor
    }
    return _comentario.mesclar_comentario(base, diferentes, servico="Qobuz")


def _separador_mp3(comentario_atual: Any, comentario_novo: str) -> str:
    """Separador ao regravar o COMM: formato do arquivo, nota em 08 à parte.

    Com nota do usuário sai uma linha por item mesmo no formato
    antigo: ``Letra: X | minha nota`` seria relido como valor da
    letra e a nota sumiria na troca seguinte.
    """
    tem_nota = any(
        not linha.tecnica for linha in _comentario.analisar_comentario(comentario_novo)
    )
    if tem_nota:
        return "\n"
    return lyrics_comment.separator_of(
        comentario_atual if isinstance(comentario_atual, str) else ""
    )


# Linhas de capa do COMMENT são os slots 06.1/06.2 do registro
# ("Capa embutida:"/"Capa:"; o "Cover:" legado do MP3 é o 06.1).
def _linhas_de_capa(comentario: Any) -> list:
    linhas: list = []
    for linha in _comentario.analisar_comentario(comentario):
        if linha.slot in ("capa_embutida", "capa") and linha.texto not in linhas:
            linhas.append(linha.texto)
    return linhas


def _extract_flac_cover_comment_lines(values: Any) -> list:
    """Linhas de capa de um COMMENT Vorbis (str ou lista de str)."""
    return _linhas_de_capa(values)


def _extract_mp3_cover_comment_segments(text: Any) -> list:
    """Trechos de capa de um COMM ID3 (novo ou legado por ' | ')."""
    return _linhas_de_capa(text)


def _id3_comment_frame(audio: Any) -> Any:
    """Primeiro frame COMM com texto (None se não houver)."""
    try:
        frames = audio.getall("COMM")
    except Exception:
        return None
    for frame in frames:
        for part in getattr(frame, "text", None) or []:
            if str(part).strip():
                return frame
    return None


def _id3_comment_text(audio: Any) -> str:
    """Texto do primeiro frame COMM não vazio ('' se não houver)."""
    frame = _id3_comment_frame(audio)
    if frame is None:
        return ""
    for part in frame.text:
        if str(part).strip():
            return str(part)
    return ""


def _linhas_customizadas_comment(partes: Any) -> list[str]:
    """Linhas do usuário (categoria 08), na ordem relativa dele.

    Linha técnica (slot 01--07, legado inclusive) não é nota; os
    fragmentos gerenciados do formato antigo só saem quando há linha
    técnica de verdade no mesmo COMMENT.
    """
    linhas = _comentario.analisar_comentario(list(partes or []))
    tem_tecnica = any(linha.tecnica for linha in linhas)
    customizadas: list[str] = []
    for linha in linhas:
        if linha.tecnica:
            continue
        if tem_tecnica and _eh_fragmento_legado(linha.texto):
            continue
        if linha.texto not in customizadas:
            customizadas.append(linha.texto)
    return customizadas


def _customizadas_flac(audio: Any) -> list[str]:
    """Linhas do usuário num COMMENT Vorbis (str ou lista de str)."""
    return _linhas_customizadas_comment(audio.get("COMMENT") or [])


def _customizadas_mp3(audio: Any) -> list[str]:
    """Trechos do usuário num COMM ID3 (formato novo ou antigo)."""
    return _linhas_customizadas_comment(_id3_comment_text(audio))


# # Embute a capa no FLAC; se necessário, usa uma cópia recompactada sem alterar cover.jpg.
def _dimensions_from_header(data: Any) -> Any:
    """(largura, altura) lidas só do cabeçalho de JPEG, PNG, GIF ou WebP.

    Python puro, sem Pillow: no a-Shell o Pillow é opcional (usa-se o que já vem
    instalado) e o comando `tags` não pode deixar de comparar capas por causa
    dele. Devolve None para dados truncados, corrompidos ou de outro formato.
    A leitura é a do núcleo (`ultra_core.tags.dimensoes_imagem`, extraída
    daqui na Fase 2a).
    """
    return dimensoes_imagem(data)


def _image_dimensions(image_data: Any) -> Any:
    """Retorna (largura, altura) de bytes de imagem; None se inválidos.

    Usa o Pillow quando ele funciona e, sem ele, lê o cabeçalho direto
    (`_dimensions_from_header`): Pillow é opcional e a comparação de capas do
    `tags` não depende dele.
    """
    try:
        from PIL import Image

        with Image.open(io.BytesIO(image_data)) as image:
            return image.size
    except Exception:
        return _dimensions_from_header(image_data)


_COVER_COMPARE = threading.local()
# Dimensões da capa candidata por assinatura (mtime+tamanho+inode):
# a mesma capa do álbum é comparada faixa a faixa sem reler o arquivo
# nem reabrir a imagem a cada vez. Assinatura recente não vale (mtime
# grosseiro do Windows/FAT repete o carimbo numa regravação rápida da
# candidata, mesmo tamanho): relê até o mtime envelhecer -- ver
# ``mtime_assinatura_confiavel``.
_DIMS_CANDIDATA: dict[tuple[str, Any], Any] = {}
_DIMS_TRAVA = threading.Lock()
_SQUARE_TOLERANCE = 0.03  # 3% de diferença entre largura e altura ainda é "quadrada"


def _is_square(dimensions: Any) -> bool:
    """True se (largura, altura) é praticamente quadrada (núcleo de tags)."""
    return imagem_quadrada(dimensions, _SQUARE_TOLERANCE)


def last_cover_compare_reason() -> Optional[str]:
    """Motivo da última comparação de capas NESTA thread, quando não decisiva.

    "unreadable": não deu para ler as dimensões (da candidata ou da capa atual),
    então a comparação não pôde ser feita e a capa atual foi preservada.
    "not_square": a candidata não é quadrada e a capa atual é. None: a
    comparação foi feita normalmente (trocou ou a atual já era melhor).
    """
    return getattr(_COVER_COMPARE, "reason", None)


def should_replace_embedded_cover(filename: Any, candidate_path: Any) -> Any:
    """Decide se a capa candidata tem resolução superior à já embutida.

    A política é conservadora: se já existe uma capa e não for possível
    comparar as dimensões com segurança, preserva a existente. Uma candidata
    só substitui a capa atual quando tem mais pixels (área total).
    Quando a comparação não é possível, ``last_cover_compare_reason()`` devolve
    "unreadable" (para o log não dizer que a atual "já é melhor").
    """
    _COVER_COMPARE.reason = None
    if not candidate_path or not os.path.isfile(candidate_path):
        return False

    try:
        assinatura = assinatura_arquivo(candidate_path)
        chave_dims = (os.path.abspath(str(candidate_path)), assinatura)
        # False = ainda não lido (miss ou assinatura recente demais).
        candidate_dimensions: Any = False
        if assinatura is not None and mtime_assinatura_confiavel(assinatura[0]):
            with _DIMS_TRAVA:
                candidate_dimensions = _DIMS_CANDIDATA.get(chave_dims, False)
        if candidate_dimensions is False:
            with open(candidate_path, "rb") as cover_file:
                candidate_dimensions = _image_dimensions(cover_file.read())
            if assinatura is not None:
                with _DIMS_TRAVA:
                    if len(_DIMS_CANDIDATA) > 64:
                        _DIMS_CANDIDATA.clear()
                    _DIMS_CANDIDATA[chave_dims] = candidate_dimensions
        if not candidate_dimensions:
            _COVER_COMPARE.reason = "unreadable"
            return False

        extension = os.path.splitext(filename)[1].lower()
        existing_images = []
        # Capas atuais da leitura cacheada (pré-varredura do `tags`
        # já parseou a faixa): sem reabrir o arquivo por faixa. Sem
        # leitura (arquivo ilegível/formato fora da ponte), vale o
        # caminho direto de sempre.
        leitura = (
            leitura_cacheada_ou_none(filename, link_tags.VOCABULARIO)
            if extension in (".flac", ".mp3", ".m4a")
            else None
        )
        if leitura is not None:
            existing_images = [capa for capa in leitura.capas if capa]
        elif extension == ".mp3":
            try:
                existing_tags = id3.ID3(filename)
                existing_images = [
                    getattr(frame, "data", b"")
                    for frame in existing_tags.values()
                    if isinstance(frame, id3.APIC) and getattr(frame, "data", None)
                ]
            except (ID3NoHeaderError, OSError):
                existing_images = []
        else:
            try:
                existing_audio = FLAC(filename)
                existing_images = [
                    pic.data for pic in existing_audio.pictures if pic.data
                ]
            except Exception:
                existing_images = []

        # Sem capa atual, a candidata pode ser embutida normalmente.
        if not existing_images:
            return True

        candidate_area = candidate_dimensions[0] * candidate_dimensions[1]
        existing_areas = []
        existing_square = False
        for image_data in existing_images:
            dimensions = _image_dimensions(image_data)
            if not dimensions:
                # Não destrói uma capa existente cuja qualidade não pôde ser lida.
                _COVER_COMPARE.reason = "unreadable"
                return False
            existing_areas.append(dimensions[0] * dimensions[1])
            existing_square = existing_square or _is_square(dimensions)

        # Capa de álbum é quadrada: uma candidata cortada/esticada não troca uma
        # capa atual quadrada, mesmo tendo mais pixels.
        if existing_square and not _is_square(candidate_dimensions):
            _COVER_COMPARE.reason = "not_square"
            return False

        # Só substitui se superar todas as capas já embutidas.
        return candidate_area > max(existing_areas)
    except Exception as exc:
        logger.debug("Não foi possível comparar capas de '%s': %s", filename, exc)
        _COVER_COMPARE.reason = "unreadable"
        return False


def _candidata_substitui_capa(existentes: list[bytes], candidate_path: Any) -> bool:
    """Candidata só troca capa válida se for realmente melhor.

    Sem capa atual, embute. Com capa atual: candidata ilegível,
    menor/igual em área, ou não quadrada contra atual quadrada
    preserva a existente (nunca rebaixa embed_cover/COMMENT).
    """
    if not candidate_path or not os.path.isfile(candidate_path):
        return False
    atuais = [dados for dados in existentes if dados]
    if not atuais:
        return True
    try:
        with open(candidate_path, "rb") as arquivo:
            candidata = _image_dimensions(arquivo.read())
    except OSError:
        return False
    if not candidata:
        return False
    areas: list[int] = []
    atual_quadrada = False
    for dados in atuais:
        dims = _image_dimensions(dados)
        if not dims:
            return False
        areas.append(dims[0] * dims[1])
        atual_quadrada = atual_quadrada or _is_square(dims)
    if atual_quadrada and not _is_square(candidata):
        return False
    return candidata[0] * candidata[1] > max(areas)


def _embed_flac_img(
    root_dir: Any, audio: FLAC, cover_override: Any = None, *, force: bool = False
) -> bool:
    """Embed cover art in FLAC file; True só se a capa trocou."""
    cover_image = _get_cover_path(root_dir, override=cover_override)

    if not cover_image or not os.path.isfile(cover_image):
        logger.warning(
            "Capa não embutida: arquivo de capa não encontrado "
            f"(procurado em '{root_dir}' e na pasta pai) -- faixa segue sem capa."
        )
        return False
    if not force and not _candidata_substitui_capa(
        [pic.data for pic in audio.pictures if pic.data], cover_image
    ):
        return False

    try:
        # Remove imagens anteriores para não acumular capas duplicadas
        audio.clear_pictures()

        original_size = os.path.getsize(cover_image)
        image_data = None

        # # O arquivo salvo continua original; somente os bytes enviados ao embed são reduzidos.
        if original_size > FLAC_MAX_BLOCKSIZE:
            logger.info(
                f"Capa ({humanize.naturalsize(original_size, binary=True)}) "
                "excede o limite de 16MB de embed do FLAC -- recompactando apenas "
                "os bytes enviados ao embed."
            )
            image_data = _shrink_image_to_fit(cover_image, FLAC_MAX_BLOCKSIZE)
            if image_data is None:
                raise RuntimeError("falha ao recompactar a capa para o limite do FLAC")
        else:
            with open(cover_image, "rb") as image_file:
                image_data = image_file.read()

        image = Picture()
        image.type = 3
        image.mime = _mime_da_capa(image_data)
        image.desc = "cover"
        image.data = image_data
        audio.add_picture(image)
        return True
    except Exception as e:
        logger.error(f"Erro ao substituir capa no FLAC: {e}", exc_info=True)
        return False


def _mime_da_capa(dados: bytes) -> str:
    """Mime real da capa pelos magic bytes (igual ao núcleo/tidal)."""
    if dados.startswith(b"\x89PNG"):
        return "image/png"
    if dados.startswith(b"GIF"):
        return "image/gif"
    if dados[:4] == b"RIFF" and dados[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


# # Adiciona a capa como frame APIC no ID3 do MP3.
def _embed_id3_img(
    root_dir: Any, audio: id3.ID3, cover_override: Any = None, *, force: bool = False
) -> bool:
    """Embed cover art in MP3 file; True só se a capa trocou."""
    cover_image = _get_cover_path(root_dir, override=cover_override)

    if not cover_image or not os.path.isfile(cover_image):
        logger.warning(
            "Capa não embutida: arquivo de capa não encontrado "
            f"(procurado em '{root_dir}' e na pasta pai) -- faixa segue sem capa."
        )
        return False
    _existentes = [
        getattr(frame, "data", b"")
        for frame in audio.values()
        if isinstance(frame, id3.APIC) and getattr(frame, "data", None)
    ]
    if not force and not _candidata_substitui_capa(_existentes, cover_image):
        return False

    try:
        for key in list(audio.keys()):
            if key.startswith("APIC"):
                del audio[key]

        with open(cover_image, "rb") as cover_file:
            dados_capa = cover_file.read()
            audio.add(
                id3.APIC(
                    encoding=3,
                    mime=_mime_da_capa(dados_capa),
                    type=3,
                    desc="cover",
                    data=dados_capa,
                )
            )
        return True
    except OSError as e:
        logger.warning(f"Capa não embutida: falha ao ler '{cover_image}': {e}")
        return False


# # Aplica tags Vorbis, comentário técnico, capa e salva o FLAC final.
def _khz_label(rate: Any) -> str:
    """Taxa em kHz no COMMENT: 96.0 -> '96'; 44.1 -> '44,1' (pt-BR)."""
    try:
        if float(rate).is_integer():
            return str(int(float(rate)))
    except (TypeError, ValueError):
        # A taxa pode vir ausente ou em formato não numérico; nesse caso,
        # preservamos sua representação original em vez de interromper as tags.
        pass
    return str(rate).replace(".", ",")


def _flac_real_quality(audio: Any) -> tuple[Optional[int], Optional[float]]:
    """Retorna bits e taxa reais do FLAC, ou (None, None) sem dados confiáveis."""
    info = getattr(audio, "info", None)
    bits = getattr(info, "bits_per_sample", None)
    rate = getattr(info, "sample_rate", None)
    if not isinstance(bits, int) or not isinstance(rate, (int, float)):
        return None, None
    if not bits or not rate:
        return None, None
    return bits, rate / 1000


def _mp3_real_bitrate_kbps(filename: Any) -> Optional[int]:
    """Bitrate real do MP3 no disco, em kbps.

    Da leitura cacheada quando ela existe (a sessão do ``tag_mp3``
    semeia a cache com o parse que já fez): sem abrir o MP3 de novo
    só para o bitrate.
    """
    leitura = leitura_cacheada_ou_none(filename, link_tags.VOCABULARIO)
    if leitura is not None:
        qualidade = leitura.qualidade
        return qualidade.bitrate_kbps if qualidade is not None else None
    try:
        from mutagen.mp3 import MP3

        info = MP3(filename).info
        bitrate = getattr(info, "bitrate", None)
    except Exception:
        return None

    if not isinstance(bitrate, (int, float)) or not bitrate:
        return None
    return round(bitrate / 1000)


def _maximo_do_catalogo(qobuz_item: Any) -> tuple[Any, Any]:
    """(bits, taxa kHz) MÁXIMOS do catálogo, ou (None, None) sem o dado.

    Sem default inventado (16/44,1): máximo ausente não vira linha
    "Máx. no Qobuz" nem qualidade entregue.
    """
    item = qobuz_item if isinstance(qobuz_item, dict) else {}
    bits = item.get("maximum_bit_depth")
    taxa = item.get("maximum_sampling_rate")
    try:
        bits_ok = int(bits) if bits else None
        taxa_ok = float(taxa) if taxa else None
    except (TypeError, ValueError):
        return None, None
    if not bits_ok or not taxa_ok:
        return None, None
    return bits_ok, taxa_ok


def _linha_qualidade_existente(partes: Any) -> Optional[str]:
    """Linha ``Qualidade: ...`` já gravada com valor real, ou None.

    Regra de preservação: se o probe falhar agora, a qualidade real
    já registrada no COMMENT não é apagada por "desconhecida". Linha
    antiga com ponto decimal (44.1 kHz) sai normalizada (44,1 kHz).
    """
    for parte in partes or []:
        linha = str(parte).strip()
        if linha.startswith("Qualidade:") and "desconhecida" not in linha:
            return re.sub(r"(\d)\.(\d+ kHz)", r"\1,\2", linha)
    return None


def _same_quality(real_bit: Any, real_rate: Any, max_bit: Any, max_rate: Any) -> bool:
    """True quando o arquivo baixado já está na qualidade máxima do catálogo."""
    try:
        return (
            int(real_bit) == int(max_bit)
            and abs(float(real_rate) - float(max_rate)) < 0.01
        )
    except (TypeError, ValueError):
        return True


# Tags booleanas: a AUSÊNCIA é o valor ("não é explícita", "não é
# coletânea"). Vazio aqui não é "sem dado": é ordem de remover, senão um
# EXPLICIT=1/COMPILATION de uma gravação anterior sobrevive para sempre a
# retags da faixa corrigida. É a exceção à regra "nunca apagar valor
# existente com vazio" -- nestas chaves o programa sabe o valor certo (o
# vazio), igual ao tidal-dl-ultra.
_CHAVES_BOOLEANAS = frozenset({"EXPLICIT", "ITUNESADVISORY", "RATING", "COMPILATION"})

# Toggle `no_*_tag` ligado => a tag sai do arquivo (remover_chaves do
# núcleo), não é só "não gravar de novo": quem desligou a tag não a quer
# no arquivo, inclusive a que uma gravação anterior deixou lá.
_TOGGLES_REMOVER: dict[str, tuple[str, ...]] = {
    "no_album_artist_tag": ("ALBUMARTIST", "ALBUMARTISTSORT"),
    "no_album_title_tag": ("ALBUM", "ALBUMSORT"),
    "no_track_artist_tag": ("ARTIST", "ARTISTSORT"),
    "no_track_title_tag": ("TITLE", "TITLESORT"),
    "no_release_date_tag": ("DATE",),
    "no_media_type_tag": ("MEDIATYPE",),
    "no_release_type_tag": ("RELEASETYPE",),
    "no_link_tags": link_tags.CAMPOS_VORBIS,
    "no_genre_tag": ("GENRE",),
    "no_track_number_tag": ("TRACKNUMBER",),
    "no_track_total_tag": ("TRACKTOTAL",),
    "no_disc_number_tag": ("DISCNUMBER",),
    "no_disc_total_tag": ("DISCTOTAL",),
    "no_composer_tag": ("COMPOSER",),
    "no_conductor_tag": ("CONDUCTOR",),
    "no_credits_tag": ("LYRICIST", "PRODUCER", "MIXER", "ENGINEER", "ARRANGER"),
    "no_ensemble_tag": ("ENSEMBLE",),
    "no_work_tag": ("WORK",),
    "no_explicit_tag": ("EXPLICIT", "ITUNESADVISORY", "RATING"),
    "no_copyright_tag": ("COPYRIGHT",),
    "no_label_tag": ("LABEL",),
    "no_upc_tag": ("BARCODE",),
    "no_isrc_tag": ("ISRC",),
    "no_replaygain_tag": (
        "REPLAYGAIN_TRACK_GAIN",
        "REPLAYGAIN_TRACK_PEAK",
        "REPLAYGAIN_ALBUM_GAIN",
        "REPLAYGAIN_ALBUM_PEAK",
    ),
    "no_album_url_tag": ("QOBUZ ALBUM URL",),
}


def _chaves_removidas_por_toggle(settings: Any) -> tuple[str, ...]:
    """Chaves a apagar do arquivo pelos toggles `no_*_tag` ligados."""
    removidas: list[str] = []
    for toggle, chaves in _TOGGLES_REMOVER.items():
        if getattr(settings, toggle, False):
            removidas.extend(chaves)
    return tuple(removidas)


# TITLESORT/ALBUMSORT são cópia exata do TITLE/ALBUM que fica no
# arquivo, sem código de ordenação próprio: gerar código tirando
# artigo inicial fazia o player ordenar "Die On This Hill" na letra
# O ("Die" lido como artigo alemão). ARTISTSORT/ALBUMARTISTSORT
# seguem como sempre foram (nome de ordenação do artista).
_CAMPOS_SORT_EXATO = (
    ("TITLESORT", "TITLE", "TIT2", "no_track_title_tag"),
    ("ALBUMSORT", "ALBUM", "TALB", "no_album_title_tag"),
)


def _primeiro_valor(valores: Any) -> str:
    for valor in valores or []:
        if str(valor).strip():
            return str(valor)
    return ""


def _fontes_sort_do_objeto(audio: Any, formato: str) -> dict[str, list[str] | None]:
    """TITLE/ALBUM locais por campo de ordenação, do objeto já aberto.

    Representação canônica presente manda (chave Vorbis, TIT2/TALB,
    ©nam/©alb); sem ela, vale a última tag livre equivalente
    (``TXXX:TITLE``/freeform em qualquer caixa/namespace), que é a
    que a leitura da biblioteca exibe. A lista é a COMPLETA (título
    original + traduzido, por exemplo): quem regrava a fonte não
    pode truncar p/ o primeiro valor -- só o sort é escalar (o
    primeiro não vazio). ``None`` = canônica presente mas vazia (o
    TITLE/ALBUM final é vazio: não inventar sort nem apagar o
    existente); ``[]`` = sem fonte nenhuma.
    """
    fontes: dict[str, list[str] | None] = {}
    for campo_sort, campo_fonte, quadro, _toggle in _CAMPOS_SORT_EXATO:
        valores: list[str] | None = None
        if formato == "flac":
            if campo_fonte in audio:
                valores = [str(v) for v in audio[campo_fonte]]
        elif formato == "m4a":
            atomo = "\xa9nam" if campo_fonte == "TITLE" else "\xa9alb"
            tags_m4a = audio.tags or {}
            if atomo in tags_m4a:
                valores = [str(v) for v in tags_m4a[atomo]]
            else:
                livres = [
                    [
                        v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v)
                        for v in tags_m4a[chave]
                    ]
                    for chave in tags_m4a
                    if str(chave).startswith("----:")
                    and str(chave).rsplit(":", 1)[-1].upper() == campo_fonte
                ]
                valores = livres[-1] if livres else None
        else:  # mp3: ``audio`` é o ID3
            frame = audio.get(quadro)
            if frame is not None:
                valores = [str(v) for v in frame.text]
            else:
                livres_mp3 = [
                    [str(v) for v in quadro_livre.text]
                    for quadro_livre in audio.getall("TXXX")
                    if str(getattr(quadro_livre, "desc", "")).upper() == campo_fonte
                ]
                valores = livres_mp3[-1] if livres_mp3 else None
        if valores is None:
            fontes[campo_sort] = []
        else:
            fontes[campo_sort] = valores if _primeiro_valor(valores) else None
    return fontes


def fontes_sort_locais(caminho: Any) -> dict[str, list[str] | None]:
    """Como :func:`_fontes_sort_do_objeto`, abrindo o arquivo pelo caminho.

    Para o retroativo offline, cuja leitura de antes pode vir do
    núcleo (que funde canônica e legada sem precedência): a fonte do
    sort tem que ser o TITLE/ALBUM canônico que fica no arquivo.
    Arquivo ilegível devolve fontes vazias (nada é inventado).
    """
    extensao = os.path.splitext(str(caminho))[1].lower()
    try:
        if extensao == ".flac":
            return _fontes_sort_do_objeto(FLAC(str(caminho)), "flac")
        if extensao in (".m4a", ".mp4"):
            from mutagen.mp4 import MP4

            return _fontes_sort_do_objeto(MP4(str(caminho)), "m4a")
        if extensao == ".mp3":
            return _fontes_sort_do_objeto(id3.ID3(str(caminho)), "mp3")
    except Exception:
        pass
    return {campo_sort: [] for campo_sort, *_resto in _CAMPOS_SORT_EXATO}


def _completar_sort_fonte_local(
    tags: dict, audio: Any, formato: str, settings: Any
) -> None:
    """Preenche TITLESORT/ALBUMSORT ausentes pela fonte local.

    Catálogo sem título/álbum não apaga o TITLE/ALBUM do arquivo
    (vazio nunca apaga, inclusive só-espaços, que a normalização
    leria como ordem de remover); o sort é cópia exata do que fica.
    Toggle de título ligado não grava sort (a remoção é do
    ``_TOGGLES_REMOVER``).
    """
    fontes = _fontes_sort_do_objeto(audio, formato)
    for campo_sort, campo_fonte, _quadro, toggle in _CAMPOS_SORT_EXATO:
        if getattr(settings, toggle, False):
            continue
        if campo_fonte in tags and not str(tags[campo_fonte]).strip():
            del tags[campo_fonte]
        atual = tags.get(campo_sort)
        if atual and str(atual).strip():
            continue
        if campo_sort in tags:
            del tags[campo_sort]
        fonte = _primeiro_valor(fontes.get(campo_sort))
        if fonte:
            tags[campo_sort] = fonte


def _tags_para_nucleo(tags: dict, multi_out: Any, settings: Any) -> dict:
    """Dicionário pronto para `ultra_core.tags.gravar_tags`.

    - Valor vazio fica FORA: aqui ele significa "sem dado novo" e o que já
      estava no arquivo sobrevive (nunca apagar valor existente com vazio;
      só substituir com valor novo). No núcleo, chave com valor vazio
      significa "remover esta chave" -- por isso omitir.
    - Exceção: as booleanas de `_CHAVES_BOOLEANAS` vão vazias de propósito,
      porque nelas a ausência é o valor certo e o resíduo tem que sair.
    - Multi-value: com `multi_value_tags`, campo com lista exata de mais de um
      valor vai como lista (o núcleo grava uma entrada por valor); nos demais
      casos vai o texto como está. O núcleo recebe `multi_value_fields`
      vazio (ver `_opcoes_tags`) para nunca quebrar um texto por conta
      própria -- quem decide quebrar é `_valores_multi`, como antes.
    """
    resultado: dict = {}
    for chave, valor in tags.items():
        if not valor:
            if chave in _CHAVES_BOOLEANAS:
                resultado[chave] = ""
            continue
        multi_values = (
            _valores_multi(chave, valor, multi_out)
            if getattr(settings, "multi_value_tags", False)
            else None
        )
        if multi_values and len(multi_values) > 1:
            resultado[chave] = multi_values
        else:
            resultado[chave] = valor
    return resultado


def _opcoes_tags(
    settings: Any,
    remover_chaves: Any = (),
    id3_v2_version: Optional[int] = None,
) -> OpcoesTags:
    """Opções do núcleo que reproduzem o comportamento deste programa.

    `preservar_desconhecidas=True` é o que já acontecia (nunca se limpou o
    arquivo: tags fora do dicionário, inclusive de outro vocabulário como
    TIDALTRACKID, e a capa existente sobrevivem). `aplicar_link_tags` segue
    o `no_link_tags`. `id3_v2_version` é explícito porque aqui a versão
    depende da OPÇÃO `multi_value_tags`, não de haver multi de verdade.
    """
    kwargs: dict[str, Any] = {}
    # Layout da tradução p/ o núcleo novo: juntas (padrão) não
    # deriva campo duplicado nas tags; separadas (opt-in) deriva
    # LYRICS-<LANG> da principal. Núcleo antigo sem o campo recebe
    # as opções de sempre (ponte local na letra aplica o layout).
    try:
        import dataclasses

        campos = {campo.name for campo in dataclasses.fields(OpcoesTags)}
    except Exception:
        campos = set()
    if "lyrics_separate_translation" in campos:
        layout = (
            str(getattr(settings, "lyrics_translation_layout", "") or "")
            .strip()
            .lower()
        )
        kwargs["lyrics_separate_translation"] = layout == "separadas" or (
            layout not in ("juntas", "separadas")
            and bool(getattr(settings, "lyrics_separate_translation", False))
        )
    if "lyrics_word_sync" in campos:
        kwargs["lyrics_word_sync"] = bool(getattr(settings, "lyrics_word_sync", False))
    return OpcoesTags(
        multi_value_fields=frozenset(),
        preservar_desconhecidas=True,
        remover_chaves=frozenset(remover_chaves),
        aplicar_link_tags=not getattr(settings, "no_link_tags", False),
        id3_v2_version=id3_v2_version,
        **kwargs,
    )


def tag_flac(
    filename: Any,
    root_dir: Any,
    final_name: Any,
    d: dict,
    album: Any,
    istrack: bool = True,
    em_image: bool = False,
    settings: Optional[QobuzDLSettings] = None,
    embed_cover_path: Any = None,
    musicbrainz_ids: Any = None,
    cover_source: Optional[str] = None,
    preserve_cover_info: bool = False,
    include_service_links: bool = True,
    resultado_out: Any = None,
) -> None:
    """Apply tags to FLAC file.

    preserve_cover_info: compatibilidade -- sem capa nova os slots de
    capa (06) já existentes são sempre mantidos (sem valor novo, mantém
    o antigo; vazio nunca apaga), igual a letra, links e nota.

    Um parse e um save só (sessão local da ponte): probe de qualidade,
    COMMENT atual, tags, capa, links legados, vendor="" e padding
    8192 acontecem no mesmo objeto aberto -- sem o segundo save
    completo que vendor/padding exigiam. ``resultado_out`` (dict
    opcional) recebe ``qualidade`` real e ``snapshot`` pós-gravação
    do mesmo objeto, para o chamador não sondar/relêr de novo.
    """
    sessao = SessaoArquivo(
        filename, link_tags.VOCABULARIO, preferir_local=True, formato="flac"
    )
    audio = sessao.audio
    if settings is None:
        settings = QobuzDLSettings()

    if istrack:
        qobuz_item = d
        qobuz_album = d.get("album", {})
    else:
        qobuz_item = d
        qobuz_album = album

    # # Centraliza a montagem para manter FLAC e MP3 com o mesmo conteúdo lógico.
    multi_out: dict = {}
    tags = _get_tags_to_add(
        qobuz_album,
        qobuz_item,
        settings=settings,
        musicbrainz_ids=musicbrainz_ids,
        multi_out=multi_out,
        istrack=istrack,
    )
    # Catálogo sem título/álbum: sort exato do TITLE/ALBUM local.
    _completar_sort_fonte_local(tags, audio, "flac", settings)
    # COVER_SOURCE é decidido junto do COMMENT (abaixo), quando se sabe se
    # há capa de fato para embutir.

    # Numeracao so e' gravada quando a API informou o valor: um "1" inventado
    # seria um dado errado, pior que tag ausente.
    # Álbum com vários discos e lista completa: o player mostra 1..N, e
    # DISCNUMBER/DISCTOTAL (abaixo) continuam dividindo a lista por disco.
    continua = (
        _numeracao_continua(qobuz_album, qobuz_item)
        if getattr(settings, "continuous_track_numbers", False)
        else None
    )
    if continua:
        if not settings.no_track_number_tag:
            tags["TRACKNUMBER"] = str(continua[0])
        if not settings.no_track_total_tag:
            tags["TRACKTOTAL"] = str(continua[1])
    else:
        if not settings.no_track_number_tag and _tem_valor(
            qobuz_item.get("track_number")
        ):
            tags["TRACKNUMBER"] = str(qobuz_item["track_number"])
        if not settings.no_track_total_tag and _tem_valor(
            qobuz_album.get("tracks_count")
        ):
            tags["TRACKTOTAL"] = _tracktotal_do_disco(qobuz_album, qobuz_item)
    if not settings.no_disc_number_tag and _tem_valor(qobuz_item.get("media_number")):
        tags["DISCNUMBER"] = str(qobuz_item["media_number"])
    if not settings.no_disc_total_tag and _tem_valor(qobuz_album.get("media_count")):
        tags["DISCTOTAL"] = str(qobuz_album["media_count"])

    _bit, _rate = _maximo_do_catalogo(qobuz_item)

    _ch = getattr(getattr(audio, "info", None), "channels", None) or qobuz_item.get(
        "maximum_channel_count", 2
    )
    _ch_map = {1: "Mono", 2: "Estéreo", 4: "4.0", 6: "5.1", 8: "7.1"}
    _channels = _ch_map.get(_ch, f"{_ch}ch")

    _hires = "sim" if qobuz_item.get("hires_streamable") else "nao"

    _dur_s = int(qobuz_item.get("duration") or 0)
    _duration = f"{_dur_s // 60}:{_dur_s % 60:02d}" if _dur_s else "?"

    # BUGFIX: usava qobuz_album.get("release_type") cru -- esse campo
    # vem errado da API com frequencia (mesmo motivo que existe
    # classify_release_type() em utils.py). So' aparece num log
    # verboso ("Tipo: ..."), mas o valor errado aqui e' exatamente o
    # tipo de coisa que classify_release_type() foi feito pra evitar.
    _rtype = classify_release_type(
        title=qobuz_album.get("title"),
        version=qobuz_album.get("version"),
        track_count=qobuz_album.get("tracks_count", 0),
        duration_seconds=qobuz_album.get("duration", 0),
        api_release_type=qobuz_album.get("release_type"),
    )

    _raw_date = qobuz_album.get("release_date_original", "") or ""
    try:
        if "-" in _raw_date and len(_raw_date) >= 10:
            _y, _m, _d = _raw_date[:10].split("-")
            _rel_date = f"{_d}/{_m}/{_y}"
        else:
            _rel_date = _raw_date or "?"
    except Exception:
        _rel_date = _raw_date or "?"

    _trk_id = qobuz_item.get("id", "?")

    _real_bit, _real_rate = _flac_real_quality(audio)
    _linha_qualidade = None
    if _real_bit is not None and _real_rate is not None:
        _quality = f"FLAC {_real_bit}-bit / {_khz_label(_real_rate)} kHz"
        _same = _same_quality(_real_bit, _real_rate, _bit, _rate)
    else:
        # Probe falhou: NUNCA afirmar o máximo do catálogo como
        # qualidade entregue. Preserva a linha real já gravada; sem
        # ela, "qualidade desconhecida" + máximo rotulado à parte.
        _valores_comment = audio.get("COMMENT") or []
        if isinstance(_valores_comment, str):
            _valores_comment = [_valores_comment]
        _linha_qualidade = _linha_qualidade_existente(
            linha for valor in _valores_comment for linha in str(valor).splitlines()
        )
        _quality = "qualidade desconhecida"
        _same = False

    # Valores dos slots que esta execução trouxe; o resto do COMMENT
    # (capa sem capa nova, letra, links sem ID novo, nota em 08) fica
    # no endereço dele pelo mesclar da ponte. Slot vazio colapsa:
    # duração/lançamento/Trk ID desconhecidos não viram "?" -- sem
    # valor novo vale o antigo, e sem antigo o slot simplesmente some.
    valores_comment: dict[str, str] = {
        "fonte": "Qobuz",
        "qualidade": (
            _linha_qualidade.split(": ", 1)[1]
            if _linha_qualidade
            else f"{_quality} / {_channels}"
        ),
        "hi_res": "Sim" if qobuz_item.get("hires_streamable") else "Não",
        "tipo": str(_rtype).capitalize(),
    }
    # Só a qualidade real entregue no COMMENT: o slot 02.2 fica vazio
    # (colapsa), inclusive removendo um antigo gravado por versão
    # anterior.
    remover_slots: list[str] = ["maximo_servico"]
    if _dur_s:
        valores_comment["duracao"] = _duration
    if _rel_date != "?":
        valores_comment["lancamento"] = _rel_date
    if str(_trk_id).strip() not in ("", "?"):
        valores_comment["trk_id"] = str(_trk_id)
    if include_service_links:
        valores_comment.update(
            _slots_de_linhas(
                _linhas_links_qobuz(
                    _trk_id,
                    qobuz_album.get("id"),
                    _id_do_artista(qobuz_album, qobuz_item),
                )
            )
        )
        valores_comment.update(
            _valores_links_apple(qobuz_album, qobuz_item, audio.get("COMMENT"))
        )
    if em_image:
        cover_path = _get_cover_path(root_dir, override=embed_cover_path)
        if cover_path and _candidata_substitui_capa(
            [pic.data for pic in audio.pictures if pic.data], cover_path
        ):
            img_size_bytes = os.path.getsize(cover_path)
            req_size = getattr(settings, "embedded_art_size", "unknown")
            # Capa nova embutida: tag e linha acompanham sempre -- a fonte
            # informada ou "Desconhecida". Fonte antiga mentindo sobre a
            # capa nova (ou linha sumindo sem critério) é o bug que isto
            # evita. Sem capa para embutir, nada se afirma.
            fonte_capa = cover_source or COVER_SOURCE_UNKNOWN
            _set_cover_source(tags, fonte_capa)
            valores_comment.update(
                _valores_capa(
                    humanize.naturalsize(img_size_bytes, binary=True),
                    req_size,
                    fonte_capa,
                )
            )
    tags["COMMENT"] = _montar_comentario_final(
        audio.get("COMMENT"),
        valores_comment,
        remover=remover_slots,
        completo=True,
    )

    # # Escrita final na sessão aberta: campos (com multi-value de
    # # verdade quando a lista exata tem mais de um valor), tags de link
    # # derivadas do COMMENT recém-montado e remoção dos resíduos de
    # # encoder -- mesma semântica do gravar_tags do núcleo, aplicada
    # # no objeto já parseado. O que já estava no arquivo e não está
    # # no dicionário é preservado.
    sessao.aplicar_tags(
        _tags_para_nucleo(tags, multi_out, settings),
        opcoes=_opcoes_tags(
            settings,
            remover_chaves=(
                "ENCODER",
                "ENCODED-BY",
                "ENCODED_BY",
                *_CHAVES_BOOLEANAS,
                *_chaves_removidas_por_toggle(settings),
            ),
        ),
        vocabulario=link_tags.VOCABULARIO,
    )
    # # No mesmo objeto: capa embutida (mime detectado dos bytes,
    # # encolhimento acima de 16MB, falha limpando as pictures),
    # # links legados que a extração do núcleo publicado não
    # # reconhece ("Track Qobuz:"), vendor="" e padding de 8192 --
    # # um save só, sem reabrir nem regravar o arquivo inteiro de novo.
    if em_image:
        _embed_flac_img(root_dir, audio, cover_override=embed_cover_path)
    _aplicar_links_flac(audio, tags["COMMENT"], settings)
    if audio.tags is not None:
        cast(VCFLACDict, audio.tags).vendor = ""
    sessao.salvar(padding=lambda info: 8192)
    if resultado_out is not None:
        leitura_final = sessao.leitura()
        resultado_out["qualidade"] = leitura_final.qualidade
        resultado_out["snapshot"] = {
            "text": leitura_final.snapshot_texto or {},
            "art": list(leitura_final.arte),
        }
    # Origem == destino quando o arquivo e' retagueado no lugar (retro_tags).
    if os.path.abspath(str(filename)) != os.path.abspath(str(final_name)):
        os.rename(filename, final_name)


# # Aplica frames ID3, comentário técnico, capa e salva o MP3 final.
def tag_mp3(
    filename: Any,
    root_dir: Any,
    final_name: Any,
    d: Any,
    album: Any,
    istrack: bool = True,
    em_image: bool = False,
    settings: Optional[QobuzDLSettings] = None,
    embed_cover_path: Any = None,
    musicbrainz_ids: Any = None,
    cover_source: Optional[str] = None,
    preserve_cover_info: bool = False,
    include_service_links: bool = True,
    resultado_out: Any = None,
) -> None:
    """Apply tags to MP3 file (preserve_cover_info: ver tag_flac).

    Um parse e um save só (sessão local da ponte): o objeto completo
    dá bitrate real e frames ID3 juntos, e tags+capa+links legados
    gravam de uma vez. ``resultado_out`` recebe ``qualidade`` real e
    ``snapshot`` pós-gravação do mesmo objeto.
    """
    if settings is None:
        settings = QobuzDLSettings()
    sessao = SessaoArquivo(
        filename, link_tags.VOCABULARIO, preferir_local=True, formato="mp3"
    )
    audio = sessao.audio
    # Semeia a cache com este parse: o probe de bitrate abaixo (e
    # qualquer consumidor seguinte) reaproveita sem reabrir o MP3.
    try:
        guardar_leitura_cache(sessao.leitura(), link_tags.VOCABULARIO)
    except Exception:
        pass  # arquivo sem áudio nem ID3: probe devolve None, como antes

    if istrack:
        qobuz_item = d
        qobuz_album = d.get("album", {})
    else:
        qobuz_item = d
        qobuz_album = album

    # # Centraliza a montagem para manter FLAC e MP3 com o mesmo conteúdo lógico.
    multi_out: dict = {}
    tags = _get_tags_to_add(
        qobuz_album,
        qobuz_item,
        settings=settings,
        musicbrainz_ids=musicbrainz_ids,
        multi_out=multi_out,
        istrack=istrack,
    )
    # Catálogo sem título/álbum: sort exato do TITLE/ALBUM local.
    _completar_sort_fonte_local(tags, audio, "mp3", settings)
    # COVER_SOURCE é decidido junto do COMMENT (abaixo), quando se sabe se
    # há capa de fato para embutir -- igual ao FLAC.

    _bit, _rate = _maximo_do_catalogo(qobuz_item)

    _ch = qobuz_item.get("maximum_channel_count", 2)
    _ch_map = {1: "Mono", 2: "Estéreo", 4: "4.0", 6: "5.1", 8: "7.1"}
    _channels = _ch_map.get(_ch, f"{_ch}ch")

    _hires = "Sim" if qobuz_item.get("hires_streamable") else "Não"

    _dur_s = int(qobuz_item.get("duration") or 0)
    _duration = f"{_dur_s // 60}:{_dur_s % 60:02d}" if _dur_s else "?"

    # BUGFIX: usava qobuz_album.get("release_type") cru -- esse campo
    # vem errado da API com frequencia (mesmo motivo que existe
    # classify_release_type() em utils.py). So' aparece num log
    # verboso ("Tipo: ..."), mas o valor errado aqui e' exatamente o
    # tipo de coisa que classify_release_type() foi feito pra evitar.
    _rtype = classify_release_type(
        title=qobuz_album.get("title"),
        version=qobuz_album.get("version"),
        track_count=qobuz_album.get("tracks_count", 0),
        duration_seconds=qobuz_album.get("duration", 0),
        api_release_type=qobuz_album.get("release_type"),
    )

    _raw_date = qobuz_album.get("release_date_original", "") or ""
    try:
        if "-" in _raw_date and len(_raw_date) >= 10:
            _y, _m, _d = _raw_date[:10].split("-")
            _rel_date = f"{_d}/{_m}/{_y}"
        else:
            _rel_date = _raw_date or "?"
    except Exception:
        _rel_date = _raw_date or "?"

    _trk_id = qobuz_item.get("id", "?")

    # Comentário técnico por slot, igual ao FLAC (endereço fixo).
    # Probe falhou: qualidade desconhecida (preservando a linha real
    # já gravada), nunca o máximo do catálogo como entregue; o
    # "Hi-res:" do MP3 só entra nesse caso -- com probe certo o slot
    # 02.3 colapsa (inclusive removendo um antigo).
    existing_comment = _id3_comment_text(audio)
    _mp3_kbps = _mp3_real_bitrate_kbps(filename)
    valores_comment: dict[str, str] = {
        "fonte": "Qobuz",
        "tipo": str(_rtype).capitalize(),
    }
    remover_slots: list[str] = []
    if _mp3_kbps:
        valores_comment["qualidade"] = f"MP3 {_mp3_kbps} kbps / {_channels}"
        remover_slots.append("hi_res")
    else:
        _linha_antiga = _linha_qualidade_existente(
            lyrics_comment.split_segments(existing_comment)
        )
        valores_comment["qualidade"] = (
            _linha_antiga.split(": ", 1)[1]
            if _linha_antiga
            else f"MP3 · qualidade desconhecida / {_channels}"
        )
        valores_comment["hi_res"] = _hires
    remover_slots.append("maximo_servico")
    if _dur_s:
        valores_comment["duracao"] = _duration
    if _rel_date != "?":
        valores_comment["lancamento"] = _rel_date
    if str(_trk_id).strip() not in ("", "?"):
        valores_comment["trk_id"] = str(_trk_id)
    if include_service_links:
        valores_comment.update(
            _slots_de_linhas(
                _linhas_links_qobuz(
                    _trk_id,
                    qobuz_album.get("id"),
                    _id_do_artista(qobuz_album, qobuz_item),
                )
            )
        )
        valores_comment.update(
            _valores_links_apple(qobuz_album, qobuz_item, existing_comment)
        )
    if em_image:
        cover_path = _get_cover_path(root_dir, override=embed_cover_path)
        if cover_path and _candidata_substitui_capa(
            [
                getattr(frame, "data", b"")
                for frame in audio.values()
                if isinstance(frame, id3.APIC) and getattr(frame, "data", None)
            ],
            cover_path,
        ):
            img_size_bytes = os.path.getsize(cover_path)
            req_size = getattr(settings, "embedded_art_size", "unknown")
            # Capa nova embutida: TXXX COVER_SOURCE e linha acompanham
            # sempre -- a fonte informada ou "Desconhecida" (igual ao FLAC;
            # antes o MP3 trocava a capa e a tag continuava com a fonte
            # antiga, e sem fonte a linha sumia).
            fonte_capa = cover_source or COVER_SOURCE_UNKNOWN
            _set_cover_source(tags, fonte_capa)
            valores_comment.update(
                _valores_capa(
                    humanize.naturalsize(img_size_bytes, binary=True),
                    req_size,
                    fonte_capa,
                )
            )
    # Sem capa nova, letra nova ou link novo, os slots 05/06/07 e a
    # nota (08) que o arquivo já tinha ficam onde estavam.
    tags["COMMENT"] = _montar_comentario_final(
        existing_comment,
        valores_comment,
        remover=remover_slots,
        completo=True,
    )

    # # Escrita final no núcleo compartilhado. O dicionário é filtrado pelo
    # # ID3_LEGEND (chave fora dele não vira frame, como sempre foi) e os IDs
    # # do MusicBrainz vão junto: o núcleo os grava no padrão do Picard
    # # (UFID + TXXX), igual ao caminho local anterior. Tags de link (WXXX)
    # # são derivadas do COMMENT recém-montado pelo núcleo, e o que já estava
    # # no arquivo fora do dicionário (inclusive outro vocabulário, ex.
    # # TIDALTRACKID em TXXX) é preservado.
    tags_nucleo = {
        chave: valor
        for chave, valor in _tags_para_nucleo(tags, multi_out, settings).items()
        if chave.lower() in ID3_LEGEND
        or chave in ID3_LEGEND
        or chave.startswith("MUSICBRAINZ_")
    }

    # # TRCK/TPOS: mesmas regras do FLAC. Só entra lado que a API informou
    # # (e que o toggle não desligou); lado ausente é OMITIDO, e o núcleo
    # # preserva o lado já existente do par. Antes o MP3 inventava
    # # TRACKNUMBER "1" sem track_number e mandava total "" explícito, que
    # # apagava o total existente quando faltava media_count.
    continua = (
        _numeracao_continua(qobuz_album, qobuz_item)
        if getattr(settings, "continuous_track_numbers", False)
        else None
    )
    if continua:
        # Multi-disco completo: TRCK 1..N; o TPOS (abaixo) segue dividindo por disco.
        if not settings.no_track_number_tag:
            tags_nucleo["TRACKNUMBER"] = str(continua[0])
        if not settings.no_track_total_tag:
            tags_nucleo["TRACKTOTAL"] = str(continua[1])
    else:
        if not settings.no_track_number_tag and _tem_valor(
            qobuz_item.get("track_number")
        ):
            tags_nucleo["TRACKNUMBER"] = str(qobuz_item["track_number"])
        if not settings.no_track_total_tag and _tem_valor(
            qobuz_album.get("tracks_count")
        ):
            tags_nucleo["TRACKTOTAL"] = _tracktotal_do_disco(qobuz_album, qobuz_item)
    if not settings.no_disc_number_tag and _tem_valor(qobuz_item.get("media_number")):
        tags_nucleo["DISCNUMBER"] = str(qobuz_item["media_number"])
    if not settings.no_disc_total_tag and _tem_valor(qobuz_album.get("media_count")):
        tags_nucleo["DISCTOTAL"] = str(qobuz_album["media_count"])

    # # v2.4 só quando multi_value_tags está ativo (precisa dele para frames
    # # de texto multivalor de verdade). Sem essa opção, mantém v2.3 para não
    # # mudar a compatibilidade padrão com players antigos. TENC/TSSE saem
    # # via remover_chaves (ENCODER é o TENC; TSSE é o próprio frame).
    versao_id3 = 4 if getattr(settings, "multi_value_tags", False) else 3
    # Save único: capa legível JPEG/PNG vai junto na aplicação das
    # tags (mime detectado dos bytes, APIC substituído); se a leitura
    # falhar ou o formato não for JPEG/PNG, embute no mesmo objeto
    # aberto (que limpa o APIC antigo ao tentar) -- sem salvar,
    # reabrir e salvar de novo.
    capa_bytes: bytes | None = None
    if em_image:
        _capa_path = _get_cover_path(root_dir, override=embed_cover_path)
        if (
            _capa_path
            and os.path.isfile(_capa_path)
            and _candidata_substitui_capa(
                [
                    getattr(frame, "data", b"")
                    for frame in audio.values()
                    if isinstance(frame, id3.APIC) and getattr(frame, "data", None)
                ],
                _capa_path,
            )
        ):
            try:
                with open(_capa_path, "rb") as _f:
                    _dados = _f.read()
                if _dados.startswith(b"\xff\xd8") or _dados.startswith(b"\x89PNG"):
                    capa_bytes = _dados
            except OSError:
                capa_bytes = None
    sessao.aplicar_tags(
        tags_nucleo,
        capa=capa_bytes,
        opcoes=_opcoes_tags(
            settings,
            remover_chaves=(
                "ENCODER",
                "TSSE",
                *_CHAVES_BOOLEANAS,
                *_chaves_removidas_por_toggle(settings),
            ),
            id3_v2_version=versao_id3,
        ),
        vocabulario=link_tags.VOCABULARIO,
    )
    if em_image and capa_bytes is None:
        _embed_id3_img(root_dir, audio, cover_override=embed_cover_path)
    # Tags de link derivadas do COMMENT final (legado inclusive) no
    # mesmo objeto: link que a extração do núcleo publicado não
    # reconhece ("Track Qobuz:" preservado) entra sem segundo save.
    _aplicar_links_id3(audio, tags["COMMENT"], settings)
    sessao.salvar(v2_version=versao_id3)
    if resultado_out is not None:
        leitura_final = sessao.leitura()
        resultado_out["qualidade"] = leitura_final.qualidade
        resultado_out["snapshot"] = {
            "text": leitura_final.snapshot_texto or {},
            "art": list(leitura_final.arte),
        }
    # Origem == destino quando o arquivo e' retagueado no lugar (retro_tags).
    if os.path.abspath(str(filename)) != os.path.abspath(str(final_name)):
        os.rename(filename, final_name)


def aplicar_link_tags_do_comentario(filename: Any, settings: Any = None) -> bool:
    """Deriva as tags de link do COMMENT que já está no arquivo.

    Para caminhos que gravam pelo núcleo publicado (offline): a
    extração dele não reconhece link legado preservado, então a ponte
    completa a partir do COMMENT final. Devolve True se salvou algo.
    Um parse só (sessão local); save só se algum link mudou.
    """
    extension = os.path.splitext(str(filename))[1].lower()
    if extension == ".flac":
        try:
            sessao = SessaoArquivo(filename, link_tags.VOCABULARIO, preferir_local=True)
        except Exception:
            return False
        audio = sessao.audio
        if _aplicar_links_flac(audio, audio.get("COMMENT"), settings):
            sessao.salvar(padding=lambda info: 8192)
            return True
        return False
    if extension == ".mp3":
        try:
            sessao = SessaoArquivo(filename, link_tags.VOCABULARIO, preferir_local=True)
        except Exception:
            return False
        audio_id3 = sessao.audio
        if _aplicar_links_id3(audio_id3, _id3_comment_text(audio_id3), settings):
            version = audio_id3.version[1]
            sessao.salvar(v2_version=version if version in (3, 4) else 4)
            return True
        return False
    return False


def _comentario_so_capa(comentario_atual: Any, valores: dict) -> str:
    """COMMENT com SÓ os slots de capa (06.1/06.2) trocados no lugar.

    Todo o resto fica exatamente como estava -- mesma ordem, mesmo
    texto, sem canonicalizar nem tocar links/letra/nota: o modo só
    capas não regrava tag nenhuma além do trecho da capa no COMMENT.
    Slot de capa ausente entra no fim; duplicata de capa sai.
    """
    linhas: list[str] = []
    enderecos: list[str] = []
    vistos: set[str] = set()
    for linha in _comentario.analisar_comentario(comentario_atual):
        slot = getattr(linha, "slot", "")
        if slot in valores:
            if slot in vistos:
                continue
            vistos.add(slot)
            rotulo = _comentario.rotulo_do_slot(slot, servico="Qobuz")
            linhas.append(f"{rotulo}: {valores[slot]}")
            enderecos.append("06")
        elif str(getattr(linha, "texto", "") or "").strip():
            linhas.append(str(linha.texto))
            enderecos.append(str(getattr(linha, "endereco", "") or "08")[:2])
    for slot in ("capa_embutida", "capa"):
        if slot in valores and slot not in vistos:
            rotulo = _comentario.rotulo_do_slot(slot, servico="Qobuz")
            # Slot ausente entra junto do outro slot de capa, se
            # houver; senão no endereço dele (antes da letra 07 e da
            # nota 08 do fim), sem reordenar linha que já existia.
            capa_existente = [
                i for i, endereco in enumerate(enderecos) if endereco == "06"
            ]
            if capa_existente:
                posicao = (
                    capa_existente[0]
                    if slot == "capa_embutida"
                    else capa_existente[-1] + 1
                )
            else:
                posicao = next(
                    (
                        i
                        for i, endereco in enumerate(enderecos)
                        if endereco in ("07", "08")
                    ),
                    len(linhas),
                )
            linhas.insert(posicao, f"{rotulo}: {valores[slot]}")
            enderecos.insert(posicao, "06")
    return "\n".join(linhas)


def _embutir_forcado(funcao: Any, root_dir: Any, audio: Any, cover_path: Any) -> Any:
    """Chama embed com ``force`` só se a assinatura declarar (mocks/clones)."""
    import inspect

    parametros: Any = {}
    try:
        parametros = inspect.signature(funcao).parameters
    except (TypeError, ValueError):
        pass
    if "force" in parametros:
        return funcao(root_dir, audio, cover_override=cover_path, force=True)
    return funcao(root_dir, audio, cover_override=cover_path)


def replace_cover_only(
    filename: Any,
    cover_path: Any,
    cover_source: Optional[str] = None,
    settings: Optional[QobuzDLSettings] = None,
    qobuz_album: Any = None,
    qobuz_item: Any = None,
) -> bool:
    """Troca SOMENTE a imagem embutida (modo `tags --covers-only`).

    Nenhuma tag é regravada -- nem links Qobuz/Apple, nem
    ``COVER_SOURCE``: só acompanha a capa o trecho dela no COMMENT
    (slots 06.1/06.2, trocados no lugar; o resto do COMMENT fica
    byte a byte). Sem capa nova, nada é aberto nem salvo.
    ``qobuz_album``/``qobuz_item`` ficam aceitos por compatibilidade
    e são ignorados. Devolve True se a capa trocou.
    """
    del qobuz_album, qobuz_item  # só capas: links não entram neste modo
    if not cover_path or not os.path.isfile(cover_path):
        return False

    req_size = getattr(settings, "embedded_art_size", "unknown")
    size_text = humanize.naturalsize(os.path.getsize(cover_path), binary=True)
    root_dir = os.path.dirname(os.path.abspath(filename))
    extension = os.path.splitext(filename)[1].lower()
    fonte_capa = cover_source or COVER_SOURCE_UNKNOWN
    valores = _valores_capa(size_text, req_size, fonte_capa)

    if extension == ".mp3":
        sessao = SessaoArquivo(filename, link_tags.VOCABULARIO, preferir_local=True)
        audio = sessao.audio
        previous_apic = [f for k, f in audio.items() if k.startswith("APIC")]
        _trocou = _embutir_forcado(_embed_id3_img, root_dir, audio, cover_path)
        if not [k for k in audio.keys() if k.startswith("APIC")]:
            # Falha ao ler a nova imagem: devolve a capa que já
            # existia e não salva nada.
            for frame in previous_apic:
                audio.add(frame)
            return False
        if _trocou is False:
            return False
        comentario_atual = _id3_comment_text(audio)
        # Sem "Cover:" novo: capa nova sai "Capa embutida:" (06.1),
        # igual ao FLAC; o legado continua lido pelo slot.
        novo = _comentario_so_capa(comentario_atual, valores)
        if novo != comentario_atual:
            novo = _separador_mp3(comentario_atual, novo).join(novo.splitlines())
            comm_frame = _id3_comment_frame(audio)
            if comm_frame is not None:
                comm_frame.text = [novo]
            else:
                audio.add(id3.COMM(encoding=3, lang="eng", desc="", text=[novo]))
        # Mantém a versão ID3 do arquivo: baixar de v2.4 para v2.3 mexeria nos
        # frames multivalorados.
        version = audio.version[1] if sessao.tinha_cabecalho_id3 else 3
        sessao.salvar(v2_version=version if version in (3, 4) else 4)
        return True

    sessao = SessaoArquivo(filename, link_tags.VOCABULARIO, preferir_local=True)
    flac_audio = sessao.audio
    previous_pictures = list(flac_audio.pictures)
    _trocou = _embutir_forcado(_embed_flac_img, root_dir, flac_audio, cover_path)
    if not flac_audio.pictures:
        # _embed_flac_img limpa as imagens antes de embutir; se
        # falhou, restaura e não salva nada.
        for picture in previous_pictures:
            flac_audio.add_picture(picture)
        return False
    if _trocou is False:
        return False
    comentario_flac: Any = flac_audio.get("COMMENT") or []
    texto_atual = _texto_como_estava(comentario_flac)
    novo_comentario = _comentario_so_capa(comentario_flac, valores)
    if novo_comentario != texto_atual:
        flac_audio["COMMENT"] = novo_comentario
    sessao.salvar(padding=lambda info: 8192)
    return True


def update_service_links_only(
    filename: Any, qobuz_album: Any, qobuz_item: Any, settings: Any = None
) -> bool:
    """Atualiza somente links Qobuz/Apple no COMMENT, preservando o restante.

    Compatibilidade: o ``tags --covers-only`` não usa mais este
    caminho (só capas não regrava links); quem chama é teste/legado.
    Links Qobuz (04) são montados pelos IDs já presentes nos metadados;
    links Apple (05) vêm da mesma busca de capa (sem uma segunda
    consulta) ou são preservados. Cada link troca no slot dele; link
    sem ID válido agora mantém a linha antiga (vazio nunca apaga).
    Só reordenar não regrava neste caminho parcial: sem valor novo de
    link, o COMMENT fica como está (quem força a ordem canônica é o
    ``tags`` retroativo completo). As tags de link acompanham o
    COMMENT final, inclusive quando ele não muda mas o arquivo ainda
    não tinha as tags.
    """
    if not filename or not os.path.isfile(filename):
        return False
    extension = os.path.splitext(filename)[1].lower()
    album_id = (qobuz_album or {}).get("id")
    track_id = (qobuz_item or {}).get("id")

    def atualizar(comentario: Any) -> str:
        valores = _slots_de_linhas(
            _linhas_links_qobuz(
                track_id, album_id, _id_do_artista(qobuz_album, qobuz_item)
            )
        )
        valores.update(_valores_links_apple(qobuz_album, qobuz_item, comentario))
        novo = _montar_comentario_final(comentario, valores)
        # Reordenação pura não é alteração aqui: devolve o texto como
        # estava (as tags de link ainda podem precisar completar).
        if _comentario.comentarios_equivalentes(comentario, novo):
            return _texto_como_estava(comentario)
        return novo

    if extension == ".mp3":
        sessao = SessaoArquivo(filename, link_tags.VOCABULARIO, preferir_local=True)
        audio = sessao.audio
        had_header = sessao.tinha_cabecalho_id3
        frame = _id3_comment_frame(audio)
        comentario = _id3_comment_text(audio)
        novo = atualizar(comentario)
        if novo != comentario:
            novo = _separador_mp3(comentario, novo).join(novo.splitlines())
        links_mudaram = _aplicar_links_id3(audio, novo, settings)
        if novo == comentario and not links_mudaram:
            return False
        if novo != comentario:
            if frame is not None:
                frame.text = [novo]
            else:
                audio.add(id3.COMM(encoding=3, lang="eng", desc="", text=[novo]))
        version = audio.version[1] if had_header else 3
        sessao.salvar(v2_version=version if version in (3, 4) else 4)
        return True

    if extension == ".flac":
        sessao = SessaoArquivo(filename, link_tags.VOCABULARIO, preferir_local=True)
        flac_audio = sessao.audio
        valores_atuais = flac_audio.get("COMMENT") or []
        comentario = (
            valores_atuais
            if isinstance(valores_atuais, str)
            else "\n".join(str(v) for v in valores_atuais)
        )
        novo = atualizar(comentario)
        links_mudaram = _aplicar_links_flac(flac_audio, novo, settings)
        if novo == comentario and not links_mudaram:
            return False
        if novo != comentario:
            flac_audio["COMMENT"] = novo
        sessao.salvar(padding=lambda info: 8192)
        return True
    return False


def _texto_como_estava(comentario: Any) -> str:
    """COMMENT como texto único, sem reordenar nem reescrever nada."""
    if isinstance(comentario, str):
        return comentario
    return "\n".join(str(valor) for valor in comentario or [])


# Compatibilidade com chamadas antigas e testes existentes.
update_apple_links_only = update_service_links_only


# # Constrói o dicionário unificado de tags a partir dos metadados Qobuz.
def _tag_release_type(qobuz_album: dict, settings: Any) -> dict[str, str]:
    """RELEASETYPE (album, single, ep, compilation, live), como o MusicBrainz.

    Usa a mesma classificação do `{release_type}` do nome da pasta, que olha a
    contagem real de faixas e não a tag da API (que vem errada com frequência).
    Sem tipo reconhecido, não grava nada.
    """
    if getattr(settings, "no_release_type_tag", False):
        return {}
    tipo = classify_release_type(
        title=qobuz_album.get("title"),
        version=qobuz_album.get("version"),
        track_count=qobuz_album.get("tracks_count", 0),
        duration_seconds=qobuz_album.get("duration", 0),
        api_release_type=qobuz_album.get("release_type"),
    )
    if not tipo or tipo == "unknown":
        return {}
    return {"RELEASETYPE": tipo}


def _get_tags_to_add(
    qobuz_album: dict,
    qobuz_item: dict,
    settings: Optional[QobuzDLSettings] = None,
    musicbrainz_ids: Any = None,
    multi_out: Optional[dict] = None,
    istrack: bool = True,
) -> Any:
    """Build dictionary of tags to add based on settings.

    multi_out: se informado (dict), recebe as LISTAS exatas dos campos
    multivalorados (ARTIST, ALBUMARTIST, COMPOSER, GENRE e *SORT). As tags de
    texto continuam "A, B" (compatível); a lista evita que um nome com vírgula,
    como "Tyler, The Creator", seja quebrado ao gravar multi-tags.
    """
    tags: dict[str, Any] = {}
    if multi_out is None:
        multi_out = {}
    if settings is None:
        settings = QobuzDLSettings()
    if not qobuz_album or not qobuz_item:
        return tags

    protegidos = _nomes_protegidos(qobuz_album, qobuz_item, settings)

    if not settings.no_album_title_tag:
        # Marcador é da faixa, não do álbum: título de álbum vindo da
        # API com 🅴/[E] final não carrega o símbolo para ALBUM/
        # ALBUMSORT (pasta não é tocada aqui).
        tags["ALBUM"] = titulo_versao_canonico(
            qobuz_album.get("title", ""), qobuz_album.get("version", ""), False
        )
        # Ordenação exata: cópia do ALBUM final, sem código próprio
        # (tirar artigo inicial ordenava "Die ..." na letra errada).
        if str(tags["ALBUM"]).strip():
            tags["ALBUMSORT"] = tags["ALBUM"]

    # Flag de conteúdo explícito SOMENTE da faixa atual
    is_explicit_track = bool(qobuz_item.get("parental_warning", False))

    if not settings.no_track_title_tag:
        # Exatamente um 🅴 final se explícita (título da API já com
        # 🅴/[E] não duplica); limpa não mantém símbolo final da API.
        track_title = titulo_versao_canonico(
            qobuz_item.get("title", ""),
            qobuz_item.get("version", ""),
            is_explicit_track,
        )
        tags["TITLE"] = track_title
        # Ordenação exata: cópia do TITLE final (versão e 🅴 inclusos).
        if str(track_title).strip():
            tags["TITLESORT"] = track_title

    if not settings.no_album_artist_tag:
        # Faixa individual: prioriza o performer da faixa.
        # Álbum completo: usa o artista principal do álbum, sem herdar o performer.
        _performer = (qobuz_item.get("performer") or {}).get("name", "")
        if _tem_valor(_performer) and (
            istrack or _eh_various_artists(qobuz_album, settings)
        ):
            _albumartist_values = [_performer.strip()]
        else:
            _albumartist_values = get_album_artist(qobuz_album)
        _albumartist_text = ", ".join(
            str(value).strip() for value in _albumartist_values if str(value).strip()
        )
        tags["ALBUMARTIST"] = _albumartist_text
        tags["ALBUMARTISTSORT"] = ", ".join(
            _make_sort_name(value)
            for value in _albumartist_values
            if str(value).strip()
        )
        multi_out["ALBUMARTIST"] = [
            str(value).strip() for value in _albumartist_values if str(value).strip()
        ]
        multi_out["ALBUMARTISTSORT"] = [
            _make_sort_name(str(value).strip())
            for value in _albumartist_values
            if str(value).strip()
        ]

    if not settings.no_track_artist_tag:
        artists = []
        seen_artists = set()

        structured_artist_lookup = {}
        for artist_source in (
            qobuz_album.get("artists"),
            qobuz_item.get("artists"),
        ):
            if not isinstance(artist_source, list):
                continue

            for artist_data in artist_source:
                if not isinstance(artist_data, dict):
                    continue

                artist_name = artist_data.get("name")
                if not isinstance(artist_name, str):
                    continue
                if not artist_name.strip():
                    continue

                normalized_name = _normalize_name(artist_name)
                if normalized_name and normalized_name not in structured_artist_lookup:
                    structured_artist_lookup[normalized_name] = artist_name.strip()

        def restore_artist_spelling(name: Any) -> Any:
            """Restores accents from structured Qobuz artist data."""
            clean_name = name.strip()
            normalized_name = _normalize_name(clean_name)
            return structured_artist_lookup.get(normalized_name, clean_name)

        def add_unique_artist(name: Any) -> None:
            """Adds an artist once while preserving API spelling."""
            if not name or not name.strip():
                return

            restored_name = restore_artist_spelling(name)
            normalized_name = _normalize_name(restored_name)

            if normalized_name and normalized_name not in seen_artists:
                seen_artists.add(normalized_name)
                artists.append(restored_name)

        main_artist_raw = qobuz_item.get("performer", {}).get(
            "name", ""
        ) or qobuz_album.get("artist", {}).get("name", "")

        if main_artist_raw:
            for part in _split_protegido(main_artist_raw, ",", protegidos):
                add_unique_artist(part)

        performers_str = qobuz_item.get("performers", "")
        if performers_str:
            for performer_block in performers_str.split(" - "):
                parts = _split_protegido(performer_block, ",", protegidos)
                if len(parts) <= 1:
                    continue

                name = parts[0]
                roles = parts[1:]

                if (
                    "FeaturedArtist" in roles
                    or "MainArtist" in roles
                    or "PrimaryArtist" in roles
                ):
                    add_unique_artist(name)

        if artists:
            tags["ARTIST"] = ", ".join(artists)
            tags["ARTISTSORT"] = ", ".join(
                _make_sort_name(artist) for artist in artists
            )
            multi_out["ARTIST"] = list(artists)
            multi_out["ARTISTSORT"] = [_make_sort_name(a) for a in artists]
        else:
            tags["ARTIST"] = ""

    if not settings.no_composer_tag:
        composers = []
        performers_str = qobuz_item.get("performers", "")

        if performers_str:
            for performer_block in performers_str.split(" - "):
                parts = _split_protegido(performer_block, ",", protegidos)
                if len(parts) > 1:
                    name = parts[0]
                    roles = parts[1:]

                    if "Composer" in roles or "ComposerLyricist" in roles:
                        if name not in composers:
                            composers.append(name)

        if not composers:
            main_composer = qobuz_item.get("composer", {}).get("name", "")
            if main_composer:
                composers.append(main_composer)

        if len(composers) > 0:
            tags["COMPOSER"] = ", ".join(composers)
            multi_out["COMPOSER"] = list(composers)
        else:
            tags["COMPOSER"] = ""

    release_date = qobuz_album.get("release_date_original", "")
    if not settings.no_release_date_tag:
        tags["DATE"] = release_date
    if not settings.no_genre_tag:
        # # Substitui o gênero principal pelo equivalente LOCAL_GENRE_MAP antes de juntar a lista.
        raw_main_genre = qobuz_album.get("genre", {}).get("name")
        main_genre = translate_genre(raw_main_genre) if raw_main_genre else None

        # Fallback: usa o último nome do primeiro caminho de genres.list
        if not main_genre:
            lista = qobuz_item.get("genres_list") or []
            primeiro = str(lista[0]).strip() if lista else ""
            primeiro = primeiro.split("\u2192")[-1].strip()
            main_genre = translate_genre(primeiro) or None

        if main_genre:
            tags["GENRE"] = main_genre
            multi_out["GENRE"] = [main_genre]
    if not settings.no_copyright_tag:
        tags["COPYRIGHT"] = _format_copyright(qobuz_album.get("copyright") or "")
    if not settings.no_label_tag:
        tags["LABEL"] = re.sub(
            r"\s+", " ", qobuz_album.get("label", {}).get("name", "")
        )
    if not settings.no_isrc_tag:
        tags["ISRC"] = qobuz_item.get("isrc", "")
    if not settings.no_upc_tag:
        tags["BARCODE"] = qobuz_album.get("upc", "")

    if not settings.no_media_type_tag:
        tags["MEDIATYPE"] = qobuz_album.get("product_type", "").upper()
    tags.update(_tag_release_type(qobuz_album, settings))
    if not settings.no_explicit_tag:
        tags["ITUNESADVISORY"] = "1" if is_explicit_track else ""
        # EXPLICIT E RATING garantem suporte do icone nativo E em players FLAC
        tags["EXPLICIT"] = "1" if is_explicit_track else ""
        tags["RATING"] = "Explicit" if is_explicit_track else ""

    # BUGFIX: antes lia qobuz_album.get("release_type") cru -- o mesmo
    # campo que classify_release_type() existe justamente pra corrigir
    # (a API erra esse campo com frequência). Isso podia deixar a tag
    # COMPILATION do arquivo em desacordo com a pasta onde ele é salvo
    # (que já usa a versão corrigida via format_release_type() em
    # downloader.py) -- uma coletânea podia ir pra pasta "Compilation/"
    # e mesmo assim não ganhar COMPILATION=1 no arquivo, ou vice-versa.
    release_type = classify_release_type(
        title=qobuz_album.get("title"),
        version=qobuz_album.get("version"),
        track_count=qobuz_album.get("tracks_count", 0),
        duration_seconds=qobuz_album.get("duration", 0),
        api_release_type=qobuz_album.get("release_type"),
    )
    # Booleana (ver `_CHAVES_BOOLEANAS`): não-coletânea vai vazia para o
    # COMPILATION=1 de uma gravação anterior sair do arquivo no retag.
    tags["COMPILATION"] = (
        "1"
        if _eh_various_artists(qobuz_album, settings) or release_type == "compilation"
        else ""
    )

    if not getattr(settings, "no_replaygain_tag", False):
        audio_info = qobuz_item.get("audio_info", {})
        if audio_info:
            rg_gain = audio_info.get("replaygain_track_gain")
            rg_peak = audio_info.get("replaygain_track_peak")

            if rg_gain is not None:
                tags["REPLAYGAIN_TRACK_GAIN"] = f"{rg_gain} dB"
            if rg_peak is not None:
                tags["REPLAYGAIN_TRACK_PEAK"] = str(rg_peak)

            rg_album_gain = audio_info.get("replaygain_album_gain")
            rg_album_peak = audio_info.get("replaygain_album_peak")
            if rg_album_gain is not None:
                tags["REPLAYGAIN_ALBUM_GAIN"] = f"{rg_album_gain} dB"
            if rg_album_peak is not None:
                tags["REPLAYGAIN_ALBUM_PEAK"] = str(rg_album_peak)

    work = qobuz_item.get("work")
    if work and not getattr(settings, "no_work_tag", False):
        tags["WORK"] = work

    conductors = []
    ensembles = []
    performers_str = qobuz_item.get("performers", "")

    if performers_str:
        for performer_block in performers_str.split(" - "):
            parts = _split_protegido(performer_block, ",", protegidos)
            if len(parts) > 1:
                name = parts[0]
                roles = parts[1:]

                if "Conductor" in roles:
                    conductors.append(name)
                if any(role in roles for role in ["Orchestra", "Ensemble", "Choir"]):
                    ensembles.append(name)

    if not getattr(settings, "no_credits_tag", False):
        for _tag, _nomes in _extract_credits(performers_str, protegidos).items():
            tags[_tag] = ", ".join(_nomes)
            multi_out[_tag] = list(_nomes)

    if conductors and not getattr(settings, "no_conductor_tag", False):
        tags["CONDUCTOR"] = conductors if len(conductors) > 1 else conductors[0]
    if ensembles and not getattr(settings, "no_ensemble_tag", False):
        tags["ENSEMBLE"] = ensembles if len(ensembles) > 1 else ensembles[0]

    # # IDs são persistidos para sincronização posterior com o banco de dados.
    track_id = qobuz_item.get("id")
    if track_id:
        tags["QOBUZTRACKID"] = str(track_id)

    album_id = qobuz_album.get("id")
    if album_id:
        tags["QOBUZALBUMID"] = str(album_id)

    if not getattr(settings, "no_album_url_tag", False):
        if album_id:
            raw_title = str(qobuz_album.get("title", "album"))
            slug = re.sub(r"[^a-z0-9]+", "-", raw_title.lower()).strip("-")
            tags["QOBUZ ALBUM URL"] = f"https://www.qobuz.com/album/{slug}/{album_id}"

    # IDs do MusicBrainz (modo --musicbrainz): so' chegam aqui se a busca
    # estrita confirmou titulo, versao, album e artista.
    if musicbrainz_ids:
        if musicbrainz_ids.get("track"):
            tags["MUSICBRAINZ_TRACKID"] = str(musicbrainz_ids["track"])
        if musicbrainz_ids.get("album"):
            tags["MUSICBRAINZ_ALBUMID"] = str(musicbrainz_ids["album"])
        _ids_artistas = [str(a) for a in musicbrainz_ids.get("artists") or [] if a]
        if _ids_artistas:
            tags["MUSICBRAINZ_ARTISTID"] = (
                _ids_artistas if len(_ids_artistas) > 1 else _ids_artistas[0]
            )

    for _k in MULTI_VALUE_FIELDS:
        _v = tags.get(_k)
        if isinstance(_v, (list, tuple)):
            multi_out[_k] = [str(p).strip() for p in _v if str(p).strip()]
            tags[_k] = ", ".join(multi_out[_k])

    return tags
