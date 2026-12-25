"""Dados do `qobuz-dl inspect`: lê UM arquivo de áudio e devolve tudo organizado.

Este módulo não imprime nada (quem mostra é o `inspector.py`), então dá para
testar com arquivos de verdade e também usar na saída `--json`.

O que sai de `ler_arquivo(caminho)`:

* ``tecnico``  -- codec, qualidade, bitrate real, encoder, MD5 do FLAC...
* ``campos``   -- as tags que o programa entende (título, ISRC, ID Qobuz...),
                  iguais para FLAC, MP3, M4A e Ogg/Opus (cada formato chama a
                  mesma coisa de um jeito: ``TITLE``, ``TIT2``, ``©nam``).
* ``tags``     -- TODAS as tags como estão no arquivo (nada é descartado).
* ``capas``    -- cada imagem embutida (tipo, formato, dimensões, quadrada?).
* ``letras``   -- se há letra embutida, se é sincronizada e se há `.lrc` ao lado.
* ``problemas``-- os mesmos avisos do `tags --report` para esta faixa.
"""

from __future__ import annotations

import base64
import logging
import os
import re
import time
from typing import Optional

from qobuz_dl.library_report import ISSUES, MIN_COVER_SIDE, diagnose
from qobuz_dl.tags import comentario as _comentario

logger = logging.getLogger(__name__)

AUDIO_EXTS = (
    ".flac",
    ".mp3",
    ".m4a",
    ".alac",
    ".ogg",
    ".opus",
    ".wav",
    ".aiff",
    ".ape",
    ".wv",
)

# Formatos "sem perdas" (o resto é com perdas).
_LOSSLESS = {"FLAC", "WAVE", "AIFF", "MonkeysAudio", "WavPack", "TrueAudio"}

_CODEC_NOMES = {
    "FLAC": "FLAC",
    "MP3": "MP3",
    "OggVorbis": "Ogg Vorbis",
    "OggOpus": "Opus",
    "OggFLAC": "Ogg FLAC",
    "WAVE": "WAV (PCM)",
    "AIFF": "AIFF (PCM)",
    "MonkeysAudio": "Monkey's Audio",
    "WavPack": "WavPack",
}

# nome canônico -> nomes que cada formato usa (minúsculos)
_ALIASES = {
    "titulo": ("title", "tit2", "©nam"),
    "artista": ("artist", "tpe1", "©art"),
    "albumartista": ("albumartist", "album artist", "album_artist", "tpe2", "aart"),
    "album": ("album", "talb", "©alb"),
    "data": ("date", "year", "originaldate", "tdrc", "tyer", "tdor", "©day"),
    "genero": ("genre", "tcon", "©gen"),
    "compositor": ("composer", "tcom", "©wrt"),
    "faixa": ("tracknumber", "track", "trck", "trkn"),
    "faixa_total": ("tracktotal", "totaltracks", "track_total"),
    "disco": ("discnumber", "disc", "tpos", "disk"),
    "disco_total": ("disctotal", "totaldiscs", "disc_total"),
    "tipo_midia": ("mediatype", "media", "tmed"),
    "isrc": ("isrc", "tsrc"),
    "upc": ("upc", "barcode"),
    "gravadora": ("label", "organization", "publisher", "tpub"),
    "copyright": ("copyright", "tcop", "cprt"),
    "track_id": ("qobuztrackid", "qobuz track id", "qobuz_track_id", "track_id"),
    "album_id": ("qobuzalbumid", "qobuz album id", "album_id"),
    "album_url": ("qobuz album url", "qobuz_album_url", "qobuzalbumurl"),
    # Links em tags próprias (`link_tags`): campo do FLAC e descrição do WXXX.
    "link_qobuz_faixa": ("qobuz_app_track_url", "qobuz app (faixa)"),
    "link_qobuz_album": ("qobuz_app_album_url", "qobuz app (álbum)"),
    "link_qobuz_artista": ("qobuz_app_artist_url", "qobuz app (artista)"),
    "link_apple_faixa": ("apple_music_track_url", "apple music (faixa)"),
    "link_apple_album": ("apple_music_album_url", "apple music (álbum)"),
    "rg_faixa_ganho": ("replaygain_track_gain",),
    "rg_faixa_pico": ("replaygain_track_peak",),
    "rg_album_ganho": ("replaygain_album_gain",),
    "rg_album_pico": ("replaygain_album_peak",),
    "letra": ("lyrics", "unsyncedlyrics", "uslt", "©lyr"),
    "letra_sinc": ("syncedlyrics", "sylt"),
    "comentario": ("comment", "description", "comm", "©cmt"),
}
_REVERSE = {nome: canon for canon, nomes in _ALIASES.items() for nome in nomes}

# Grupos do relatório: (título, [(campo canônico, rótulo)]).
GRUPOS = [
    (
        "IDENTIFICAÇÃO",
        [
            ("titulo", "Título"),
            ("artista", "Artista"),
            ("albumartista", "Artista do álbum"),
            ("album", "Álbum"),
            ("data", "Data"),
            ("genero", "Gênero"),
            ("compositor", "Compositor"),
        ],
    ),
    (
        "FAIXA E DISCO",
        [("faixa", "Faixa"), ("disco", "Disco"), ("tipo_midia", "Tipo de mídia")],
    ),
    (
        "CÓDIGOS E SELOS",
        [
            ("isrc", "ISRC"),
            ("upc", "Código de barras (UPC)"),
            ("gravadora", "Gravadora"),
            ("copyright", "Copyright"),
        ],
    ),
    (
        "IDS DO QOBUZ",
        [
            ("track_id", "ID da faixa"),
            ("album_id", "ID do álbum"),
            ("album_url", "URL do álbum"),
        ],
    ),
    (
        "LINKS",
        [
            ("link_qobuz_faixa", "Faixa no Qobuz"),
            ("link_qobuz_album", "Álbum no Qobuz"),
            ("link_qobuz_artista", "Artista no Qobuz"),
            ("link_apple_faixa", "Faixa na Apple Music"),
            ("link_apple_album", "Álbum na Apple Music"),
        ],
    ),
    (
        "VOLUME (REPLAYGAIN)",
        [
            ("rg_faixa_ganho", "Ganho da faixa"),
            ("rg_faixa_pico", "Pico da faixa"),
            ("rg_album_ganho", "Ganho do álbum"),
            ("rg_album_pico", "Pico do álbum"),
        ],
    ),
]
# Campos tratados em seções próprias (letras têm seção própria; o
# COMMENT entra destrinchado no grupo "COMMENT", ver `agrupar_tags`).
_CAMPOS_AGRUPADOS = {c for _, itens in GRUPOS for c, _ in itens} | {
    "faixa_total",
    "disco_total",
}

_TIPOS_CAPA = {0: "outra", 3: "frente", 4: "verso", 5: "encarte", 6: "disco"}
_LRC = re.compile(r"^\s*\[\d{1,3}:\d{2}(?:[.:]\d{1,3})?\]", re.MULTILINE)


def formatar_tamanho(num_bytes) -> str:
    """Tamanho legível: 1536 -> '1.5 KB'."""
    num_bytes = float(num_bytes)
    for unidade in ("B", "KB", "MB", "GB"):
        if num_bytes < 1024:
            return (
                f"{int(num_bytes)} B"
                if unidade == "B"
                else f"{num_bytes:.1f} {unidade}"
            )
        num_bytes /= 1024
    return f"{num_bytes:.1f} TB"


def formatar_duracao(segundos) -> str:
    """HH:MM:SS (ou MM:SS abaixo de 1 hora)."""
    try:
        total = int(round(float(segundos)))
    except (TypeError, ValueError):
        return "?"
    horas, resto = divmod(total, 3600)
    minutos, seg = divmod(resto, 60)
    return f"{horas}:{minutos:02d}:{seg:02d}" if horas else f"{minutos}:{seg:02d}"


# --------------------------------------------------------------------------
# Tags
# --------------------------------------------------------------------------
def _chave_canonica(chave) -> Optional[str]:
    """'TITLE' / 'TIT2' / 'TXXX:ISRC' / '----:com.apple.iTunes:ISRC' -> 'titulo'..."""
    baixa = str(chave).strip().lower()
    if baixa.startswith("txxx:"):
        baixa = baixa[5:]
    elif baixa.startswith("wxxx:"):
        baixa = baixa[5:]
    elif baixa.startswith("----:"):
        baixa = baixa.rsplit(":", 1)[-1]
    elif baixa.split(":", 1)[0] in ("comm", "uslt", "sylt"):
        baixa = baixa.split(":", 1)[0]
    return _REVERSE.get(baixa)


def _texto(valor) -> str:
    if isinstance(valor, bytes):
        return valor.decode("utf-8", "replace")
    if isinstance(valor, bool):
        return "sim" if valor else "não"
    if (
        isinstance(valor, tuple)
        and len(valor) == 2
        and all(isinstance(v, int) for v in valor)
    ):
        return f"{valor[0]}/{valor[1]}" if valor[1] else str(valor[0])
    if isinstance(valor, (list, tuple)):
        return " / ".join(_texto(v) for v in valor)
    return str(valor)


def _tags_brutas(audio) -> list:
    """Todas as tags como [(chave, texto)], sem as imagens (essas vão em `capas`)."""
    tags = getattr(audio, "tags", None)
    if not tags:
        return []
    saida = []
    if hasattr(tags, "getall"):  # ID3
        for chave, frame in tags.items():
            if chave.startswith("APIC"):
                continue
            if chave.startswith("SYLT"):
                texto = f"({len(getattr(frame, 'text', []))} linhas sincronizadas)"
            elif hasattr(frame, "text"):
                texto = _texto(frame.text)
            elif hasattr(frame, "url"):
                texto = str(frame.url)
            elif chave.startswith("PRIV"):
                texto = f"<{len(getattr(frame, 'data', b''))} bytes>"
            else:
                texto = str(frame)[:200]
            saida.append((chave, texto))
        return saida
    for chave, valor in tags.items():
        nome = str(chave)
        if nome == "covr" or nome.lower() == "metadata_block_picture":
            continue  # imagens
        saida.append((nome, _texto(valor)))
    return saida


def _fundir(tags: list) -> dict:
    """[(chave, texto)] -> {chave: texto}; chaves repetidas viram 'a / b'."""
    saida: dict = {}
    for chave, texto in tags:
        saida[chave] = f"{saida[chave]} / {texto}" if chave in saida else texto
    return saida


def _numero_total(texto: str):
    """'3/12' -> ('3', '12'); '3' -> ('3', '')."""
    atual, _, total = str(texto).partition("/")
    return atual.strip(), total.strip()


def _campos(tags: dict) -> dict:
    """Tags -> campos canônicos (os que o programa entende)."""
    campos = {}
    for chave, texto in tags.items():
        canon = _chave_canonica(chave)
        if canon and texto.strip() and canon not in campos:
            campos[canon] = texto.strip()
    for item in ("faixa", "disco"):
        if item in campos:
            atual, total = _numero_total(campos[item])
            campos[item] = atual
            if total and f"{item}_total" not in campos:
                campos[f"{item}_total"] = total
    return campos


# Rótulos de link do COMMENT -> rótulo legível do painel (o mesmo do
# grupo LINKS): no arquivo é "Faixa Qobuz:", na tela é "Faixa no Qobuz:".
_ROTULOS_LINK_COMMENT = {
    "faixa qobuz": "Faixa no Qobuz",
    "álbum qobuz": "Álbum no Qobuz",
    "album qobuz": "Álbum no Qobuz",
    "artista qobuz": "Artista no Qobuz",
    "faixa apple music": "Faixa na Apple Music",
    "álbum apple music": "Álbum na Apple Music",
    "album apple music": "Álbum na Apple Music",
}
# Prefixos que identificam o COMMENT antigo do MP3 (linha única
# separada por " | "): só nesse formato o " | " separa partes; no
# formato atual (uma linha por parte) ele é texto da parte, como em
# "Capa embutida: 1.2 MiB | Original | Solicitada: org".
_PREFIXOS_COMMENT = (
    "Fonte:",
    "Qualidade:",
    "Máx. no Qobuz:",
    "Hi-res:",
    "Duração:",
    "Tipo:",
    "Lançamento:",
    "Trk ID:",
    "Capa embutida:",
    "Capa:",
    "Cover:",
    "Letra:",
    "Faixa Qobuz:",
    "Álbum Qobuz:",
    "Artista Qobuz:",
    "Faixa Apple Music:",
    "Álbum Apple Music:",
)
_URL_NO_TEXTO = re.compile(r"https?://[^\s<>\"']+")
_QUALIDADE_ANTIGA = re.compile(r"^\d+b/[\d.,]+kHz$")


def _url_sem_pontuacao_final(url: str) -> str:
    """Tira pontuação da frase colada na URL, sem cortar a URL de verdade.

    ``(veja https://exemplo.com/a)`` perde o ``)`` da frase, mas
    ``https://exemplo.com/a_(b)`` mantém o parêntese balanceado que
    faz parte do endereço (idem ``[``/``]``).
    """
    while url and url[-1] in ".,;":
        url = url[:-1]
    for abre, fecha in (("(", ")"), ("[", "]")):
        while url.endswith(fecha) and url.count(fecha) > url.count(abre):
            url = url[:-1].rstrip(".,;")
    return url


def _trecho_entre_links(trecho: str) -> str:
    """Texto entre URLs sem os delimitadores da frase, sem comer sinal.

    Tira espaços, pontuação de ligação (``:;,)]``) e travessão
    separador (``- texto``/``texto -``), mas preserva o hífen colado
    em número: ``-3 dBTP`` continua ``-3 dBTP``.
    """
    trecho = trecho.strip(" :;,)]")
    if trecho in ("-", "–", "—"):
        return ""
    trecho = re.sub(r"^[-–—]\s+", "", trecho)
    trecho = re.sub(r"\s+[-–—]$", "", trecho)
    return trecho.strip(" :;,)]")


def _parte_comentario(parte: str) -> list:
    """Uma parte do COMMENT -> [(rótulo, valor)] (link sai separado)."""
    texto = parte.strip()
    if not texto:
        return []
    if _URL_NO_TEXTO.fullmatch(texto):
        return [("Link", texto)]
    # Formato antigo do MP3, sem rótulo: "Qobuz | 24b/96kHz | Estéreo".
    if texto == "Qobuz":
        return [("Fonte", "Qobuz")]
    if _QUALIDADE_ANTIGA.match(texto):
        return [("Qualidade", texto)]
    if texto in ("Mono", "Estéreo", "4.0", "5.1", "7.1"):
        return [("Canais", texto)]
    rotulo, separador, valor = texto.partition(": ")
    if not separador or len(rotulo) > 40 or "http" in rotulo:
        rotulo, valor = "Nota", texto
    rotulo = rotulo.strip().rstrip(":")
    valor = valor.strip()
    if _URL_NO_TEXTO.fullmatch(valor):
        return [(_ROTULOS_LINK_COMMENT.get(rotulo.lower(), rotulo), valor)]
    if _URL_NO_TEXTO.search(valor):
        # URLs no meio do texto: cada uma sai como link próprio
        # (inteira, clicável), na ordem, sem perder os trechos de
        # texto entre elas.
        partes = []
        posicao = 0
        rotulo_texto = rotulo
        for achado in _URL_NO_TEXTO.finditer(valor):
            url = _url_sem_pontuacao_final(achado.group(0))
            trecho = _trecho_entre_links(valor[posicao : achado.start()])
            if trecho:
                partes.append((rotulo_texto, trecho))
                rotulo_texto = "Nota"
            partes.append((_ROTULOS_LINK_COMMENT.get(rotulo.lower(), "Link"), url))
            posicao = achado.start() + len(url)
        trecho = _trecho_entre_links(valor[posicao:])
        if trecho:
            partes.append((rotulo_texto, trecho))
        return partes
    return [(rotulo, valor)]


def destrinchar_comentario(comentario) -> list:
    """COMMENT -> [(rótulo, valor)] em ordem canônica, uma parte por item.

    O COMMENT que o programa grava já é uma parte por linha
    (``Fonte:``, ``Qualidade:``, ``Faixa Qobuz: <URL>``...); o antigo
    do MP3 é uma linha só separada por ``" | "``. Parte sem rótulo
    (nota do usuário) vira ``Nota`` e URL solta ou no meio do texto
    vira parte própria, para a tela mostrar cada parte na sua linha
    com o rótulo em accent e cada link inteiro e clicável -- em vez
    do bloco único que quebrava as URLs no meio da caixa. A ordem é a
    do registro de categorias (01-08, endereço fixo), mesmo se o
    arquivo estiver fora de ordem; duplicatas aparecem e notas vão
    para o fim (08), na ordem relativa delas.
    """
    if comentario is None:
        return []
    valores = (
        list(comentario) if isinstance(comentario, (list, tuple)) else [comentario]
    )
    linhas = [
        linha for valor in valores for linha in str(valor).splitlines() if linha.strip()
    ]
    # COMMENT repetido chega fundido com " / " (ver `_texto`/`_fundir`):
    # separa de novo só antes de prefixo conhecido, sem partir valor
    # legítimo como "FLAC 24-bit / 96 kHz".
    separador = re.compile(
        r" / (?=(?:" + "|".join(re.escape(p) for p in _PREFIXOS_COMMENT) + r"))"
    )
    linhas = [parte for linha in linhas for parte in separador.split(linha)]
    if len(linhas) == 1 and " | " in linhas[0]:
        segmentos = [seg.strip() for seg in linhas[0].split(" | ") if seg.strip()]
        if any(seg.startswith(_PREFIXOS_COMMENT) for seg in segmentos):
            linhas = segmentos
    partes: list = []
    for linha in linhas:
        partes.extend(_parte_comentario(linha))
    ordem = {
        slot: indice for indice, slot in enumerate(_comentario.CHAVES_SLOTS_COMENTARIO)
    }

    def chave(parte):
        rotulo, valor = parte
        if rotulo == "Canais":
            return ordem["qualidade"] + 0.5
        slot = _comentario.chave_do_rotulo(rotulo, valor)
        return ordem.get(slot or "notas", len(ordem))

    # Ordenação estável: duplicatas e notas mantêm a ordem relativa.
    return sorted(partes, key=chave)


def agrupar_tags(campos: dict, tags: dict) -> list:
    """[(título do grupo, [(rótulo, valor)])] com TODAS as tags do arquivo.

    O que o programa entende vai para os grupos (Identificação, Faixa e disco,
    Códigos, IDs do Qobuz, Links, ReplayGain); o COMMENT entra destrinchado
    no grupo "COMMENT" (cada parte na sua linha, links próprios); o resto,
    sem exceção, vai para "Outras".
    """
    grupos = []
    for titulo, itens in GRUPOS:
        linhas = []
        for campo, rotulo in itens:
            valor = campos.get(campo)
            if not valor:
                continue
            if campo in ("faixa", "disco") and campos.get(f"{campo}_total"):
                valor = f"{valor} de {campos[f'{campo}_total']}"
            linhas.append((rotulo, valor))
        if linhas:
            grupos.append((titulo, linhas))
    # Todos os COMMENT/COMM do arquivo (vários idiomas/entradas), sem
    # repetir o mesmo comentário inteiro duas vezes: nada some.
    comentario: list = []
    vistos: set = set()
    valores_comment = [
        valor for chave, valor in tags.items() if _chave_canonica(chave) == "comentario"
    ] or [campos.get("comentario")]
    for valor in valores_comment:
        partes = destrinchar_comentario(valor)
        chave_partes = tuple(partes)
        if partes and chave_partes not in vistos:
            vistos.add(chave_partes)
            comentario.extend(partes)
    if comentario:
        grupos.append(("COMMENT", comentario))
    # "Outras": tudo que não virou campo de grupo (nem letras/comentário,
    # que têm seção própria)
    usados = set()
    for chave in tags:
        canon = _chave_canonica(chave)
        nome = str(chave).upper().rsplit(":", 1)[-1]
        if (
            canon in _CAMPOS_AGRUPADOS
            or canon in ("letra", "letra_sinc", "comentario")
            or nome == "LYRICS_TTML"
            or re.fullmatch(r"LYRICS-[A-Z]{2,3}(?:-[A-Z]{4})?", nome)
        ):
            usados.add(chave)
    outras = [(chave, valor) for chave, valor in tags.items() if chave not in usados]
    if outras:
        grupos.append((f"OUTRAS TAGS ({len(outras)})", outras))
    return grupos


# --------------------------------------------------------------------------
# Capas
# --------------------------------------------------------------------------
def _dimensoes(dados: bytes):
    from qobuz_dl.metadata import _image_dimensions

    try:
        return _image_dimensions(dados)
    except Exception:  # noqa: BLE001 -- imagem estranha: sem dimensões
        return None


def _capa(origem: str, tipo: str, mime: str, dados: bytes, dims=None) -> dict:
    dims = dims or _dimensoes(dados)
    capa = {
        "origem": origem,
        "tipo": tipo,
        "mime": mime,
        "bytes": len(dados),
        "largura": dims[0] if dims else None,
        "altura": dims[1] if dims else None,
        "quadrada": None,
    }
    if dims:
        capa["quadrada"] = abs(dims[0] - dims[1]) <= 0.03 * max(dims)
    return capa


def _capas(audio) -> list:
    capas = []
    nome = type(audio).__name__
    if nome == "FLAC":
        for i, pic in enumerate(audio.pictures, 1):
            dims = (pic.width, pic.height) if pic.width and pic.height else None
            tipo = _TIPOS_CAPA.get(pic.type, f"tipo {pic.type}")
            capas.append(_capa(f"[{i}]", tipo, pic.mime, bytes(pic.data), dims))
        return capas
    tags = getattr(audio, "tags", None)
    if not tags:
        return capas
    if hasattr(tags, "getall"):  # ID3
        for frame in tags.getall("APIC"):
            tipo = _TIPOS_CAPA.get(int(frame.type), f"tipo {int(frame.type)}")
            capas.append(_capa("APIC", tipo, frame.mime, bytes(frame.data)))
    elif "covr" in tags:  # MP4
        for i, cover in enumerate(tags["covr"], 1):
            mime = (
                "image/png" if getattr(cover, "imageformat", 13) == 14 else "image/jpeg"
            )
            capas.append(_capa(f"[{i}]", "frente", mime, bytes(cover)))
    else:  # Ogg/Opus: imagem FLAC em base64 numa tag
        from mutagen.flac import Picture

        for i, bruto in enumerate(tags.get("metadata_block_picture", []), 1):
            try:
                pic = Picture(base64.b64decode(bruto))
            except Exception:  # noqa: BLE001
                logger.debug("Capa embutida [%d] ilegível; ignorada", i, exc_info=True)
                continue
            tipo = _TIPOS_CAPA.get(pic.type, f"tipo {pic.type}")
            capas.append(_capa(f"[{i}]", tipo, pic.mime, bytes(pic.data)))
    return capas


# --------------------------------------------------------------------------
# Técnico
# --------------------------------------------------------------------------
def _canais(n) -> str:
    nomes = {1: "mono", 2: "estéreo"}
    return f"{n} ({nomes[n]})" if n in nomes else str(n)


def _tecnico(audio, caminho: str, ext: str) -> dict:
    info = audio.info
    nome = type(audio).__name__
    tamanho = os.path.getsize(caminho)
    duracao = float(getattr(info, "length", 0) or 0)

    codec = _CODEC_NOMES.get(nome, nome)
    sem_perdas = nome in _LOSSLESS
    if nome == "MP4":
        cod = str(getattr(info, "codec", "") or "").lower()
        if cod == "alac":
            codec, sem_perdas = "ALAC", True
        else:
            codec = "AAC"
    tecnico = {
        "Arquivo": os.path.basename(caminho),
        "Tamanho": formatar_tamanho(tamanho),
        "Extensão": ext.lstrip(".").upper(),
        "Codec": codec,
        "Compressão": "sem perdas (lossless)" if sem_perdas else "com perdas (lossy)",
    }
    taxa = getattr(info, "sample_rate", None)
    bits = getattr(info, "bits_per_sample", None)
    if taxa:
        tecnico["Sample rate"] = f"{taxa} Hz"
    if bits:
        tecnico["Profundidade de bits"] = f"{bits} bits"
    canais = getattr(info, "channels", None)
    if canais:
        tecnico["Canais"] = _canais(canais)
    if duracao:
        tecnico["Duração"] = formatar_duracao(duracao)
    informado = getattr(info, "bitrate", 0) or 0
    if informado:
        tecnico["Bitrate informado"] = f"{int(informado) // 1000} kbps"
    if duracao > 0:
        tecnico["Bitrate real (arquivo)"] = f"{int(tamanho * 8 / duracao / 1000)} kbps"
    modo = getattr(info, "bitrate_mode", None)
    if modo is not None and getattr(modo, "name", "") not in ("", "UNKNOWN"):
        tecnico["Modo do bitrate"] = modo.name
    encoder = getattr(info, "encoder_info", "") or ""
    if not encoder:
        encoder = getattr(getattr(audio, "tags", None), "vendor", "") or ""
    if encoder:
        tecnico["Encoder"] = str(encoder)
    if nome == "FLAC":
        md5 = getattr(info, "md5_signature", 0)
        tecnico["Assinatura MD5 do áudio"] = (
            "presente" if md5 else "ausente (não dá para verificar o conteúdo)"
        )
        if getattr(info, "total_samples", 0):
            tecnico["Total de amostras"] = f"{info.total_samples:,}".replace(",", ".")
    if sem_perdas and taxa and bits:
        tecnico["Qualidade"] = f"{bits} bits / {taxa / 1000:g} kHz"
    elif informado:
        tecnico["Qualidade"] = f"{int(informado) // 1000} kbps"
    return tecnico


# --------------------------------------------------------------------------
# Letras
# --------------------------------------------------------------------------
def _letras(caminho: str, campos: dict, tags: Optional[dict] = None) -> dict:
    texto = campos.get("letra", "")
    sinc = bool(campos.get("letra_sinc")) or len(_LRC.findall(texto)) >= 2
    previa = next((l.strip() for l in texto.splitlines() if l.strip()), "")
    previa = re.sub(r"^\[[^\]]*\]\s*", "", previa)
    base = os.path.splitext(caminho)[0]

    def _lado(extensao: str):
        caminho_lado = base + extensao
        if not os.path.isfile(caminho_lado):
            return None
        try:
            with open(caminho_lado, encoding="utf-8", errors="replace") as arq:
                conteudo = arq.read()
        except OSError:
            conteudo = ""
        return {
            "arquivo": os.path.basename(caminho_lado),
            "linhas": len([l for l in conteudo.splitlines() if l.strip()]),
            "sincronizada": len(_LRC.findall(conteudo)) >= 2
            or "<tt" in conteudo[:2000].lower(),
        }

    ttml_embutido = False
    campo_traducao = ""
    for chave, valor in (tags or {}).items():
        nome = str(chave).upper().rsplit(":", 1)[-1]
        if nome == "LYRICS_TTML" and str(valor).strip():
            ttml_embutido = True
        elif (
            re.fullmatch(r"LYRICS-[A-Z]{2,3}(?:-[A-Z]{4})?", nome)
            and str(valor).strip()
        ):
            campo_traducao = nome
    return {
        "embutida": bool(texto or campos.get("letra_sinc")),
        "sincronizada": sinc,
        "linhas": len([l for l in texto.splitlines() if l.strip()]),
        "previa": previa[:80],
        "lrc": _lado(".lrc"),
        "ttml": _lado(".ttml"),
        "ttml_embutido": ttml_embutido,
        "campo_traducao": campo_traducao,
    }


# --------------------------------------------------------------------------
# Diagnóstico
# --------------------------------------------------------------------------
def _ids_das_tags(tags: dict, campos: dict) -> tuple[str, str]:
    """(track_id, album_id) das tags JÁ lidas, sem reabrir o arquivo.

    Mesmas fontes dos leitores do `tags`/`lyrics`: tags Qobuz (com
    caixa/espaço/sublinhado normalizados, inclusive TXXX do MP3) e o
    COMMENT ("Trk ID: ..." / URL do álbum).
    """
    normalizadas: dict[str, str] = {}
    for chave, texto in (tags or {}).items():
        nome = str(chave)
        if ":" in nome:
            nome = nome.split(":", 1)[1] if nome.upper().startswith("TXXX:") else nome
        nome = nome.upper().replace(" ", "").replace("_", "")
        if texto and str(texto).strip() and nome not in normalizadas:
            normalizadas[nome] = str(texto).strip()
    track_id = campos.get("track_id", "") or next(
        (
            normalizadas[tag]
            for tag in ("QOBUZTRACKID", "TRACKID", "QOBUZTRACK")
            if normalizadas.get(tag)
        ),
        "",
    )
    album_id = campos.get("album_id", "") or next(
        (
            normalizadas[tag]
            for tag in ("QOBUZALBUMID", "ALBUMID")
            if normalizadas.get(tag)
        ),
        "",
    )
    comentario = str(campos.get("comentario") or "")
    if not track_id:
        achou = re.search(r"Trk ID:\s*([0-9a-zA-Z]+)", comentario, re.IGNORECASE)
        track_id = achou.group(1) if achou else ""
    if not album_id:
        achou = re.search(r"qobuz\.com/album/([0-9a-zA-Z]+)", comentario)
        album_id = achou.group(1) if achou else ""
    return track_id, album_id


def _diagnostico(
    caminho: str,
    campos: dict,
    capas: list,
    letras: Optional[dict] = None,
    tags: Optional[dict] = None,
) -> list:
    # IDs das tags que ler_arquivo já parseou: sem os 2 parses extras
    # dos extractores por arquivo (pasta e --json idem).
    track_id, album_id = _ids_das_tags(tags or {}, campos)
    maior = max(
        (c for c in capas if c["largura"]),
        key=lambda c: c["largura"] * c["altura"],
        default=None,
    )
    campos_lib = {
        "artist": campos.get("artista", ""),
        "albumartist": campos.get("albumartista", ""),
        "album": campos.get("album", ""),
        "title": campos.get("titulo", ""),
        "date": campos.get("data", ""),
        "tracknumber": campos.get("faixa", ""),
        "isrc": campos.get("isrc", ""),
    }
    codigos = diagnose(
        campos_lib,
        track_id,
        album_id,
        bool(capas),
        (maior["largura"], maior["altura"]) if maior else None,
        has_lyrics=bool(
            letras
            and (
                letras.get("embutida")
                or letras.get("ttml_embutido")
                or letras.get("campo_traducao")
                or (letras.get("lrc") or {}).get("linhas", 0) > 0
                or (letras.get("ttml") or {}).get("linhas", 0) > 0
            )
        ),
    )
    return [
        {"codigo": c, "rotulo": ISSUES[c][0], "dica": ISSUES[c][1]} for c in codigos
    ]


# --------------------------------------------------------------------------
# Leitura completa de um arquivo
# --------------------------------------------------------------------------
def ler_arquivo(caminho: str) -> dict:
    """Lê TUDO de um arquivo de áudio. Levanta a exceção original se ele é ilegível."""
    from mutagen import File as MutagenFile

    ext = os.path.splitext(caminho)[1].lower()
    audio = MutagenFile(caminho)
    if audio is None or getattr(audio, "info", None) is None:
        raise ValueError("Formato de áudio não reconhecido pelo mutagen.")

    brutas = _tags_brutas(audio)
    tags = _fundir(brutas)
    campos = _campos(tags)
    capas = _capas(audio)
    letras = _letras(caminho, campos, tags)
    tecnico = _tecnico(audio, caminho, ext)
    info = audio.info
    return {
        "caminho": os.path.abspath(caminho),
        "tecnico": tecnico,
        "campos": campos,
        "tags": tags,
        "grupos": agrupar_tags(campos, tags),
        "capas": capas,
        "letras": letras,
        "problemas": _diagnostico(caminho, campos, capas, letras, tags),
        "_sample_rate": getattr(info, "sample_rate", None),
        "_bits": getattr(info, "bits_per_sample", None),
        "_bitrate": getattr(info, "bitrate", None),
        "_duracao_s": getattr(info, "length", None),
    }


def resumo_curto(dados: dict) -> dict:
    """Linha de resumo de uma faixa (para `inspect PASTA --resumo`)."""
    campos, tec = dados["campos"], dados["tecnico"]
    maior = max(
        (c for c in dados["capas"] if c["largura"]),
        key=lambda c: c["largura"] * c["altura"],
        default=None,
    )
    return {
        "arquivo": tec["Arquivo"],
        "faixa": campos.get("faixa", ""),
        "titulo": campos.get("titulo", ""),
        "artista": campos.get("artista", ""),
        "album": campos.get("album", ""),
        "codec": tec["Codec"],
        "qualidade": tec.get("Qualidade", ""),
        "duracao": tec.get("Duração", ""),
        "capa": f"{maior['largura']}x{maior['altura']}" if maior else "",
        "problemas": [p["codigo"] for p in dados["problemas"]],
    }


# Destino de `inspect ARQUIVO --abrir DESTINO` -> (campo canônico, campo `link_tags`)
DESTINOS_LINK = {
    "qobuz": ("link_qobuz_faixa", "QOBUZ_APP_TRACK_URL"),
    "album": ("link_qobuz_album", "QOBUZ_APP_ALBUM_URL"),
    "artista": ("link_qobuz_artista", "QOBUZ_APP_ARTIST_URL"),
    "apple": ("link_apple_faixa", "APPLE_MUSIC_TRACK_URL"),
    "apple-album": ("link_apple_album", "APPLE_MUSIC_ALBUM_URL"),
}


def link_do_arquivo(campos: dict, destino: str) -> str:
    """URL do `destino` (chave de DESTINOS_LINK) ou "" se o arquivo não tem.

    Procura primeiro na tag própria; arquivo antigo, que só tem o link no
    COMMENT, também funciona (`link_tags.urls_do_comentario`).
    """
    from qobuz_dl import link_tags

    if destino not in DESTINOS_LINK:
        return ""
    canonico, campo = DESTINOS_LINK[destino]
    url = str(campos.get(canonico) or "").strip()
    if url.startswith(("http://", "https://")):
        return url.split(" / ")[0]
    return link_tags.urls_do_comentario(campos.get("comentario")).get(campo, "")


def listar_audios(pasta: str) -> list:
    """Todos os arquivos de áudio da pasta e subpastas, em ordem."""
    achados = []
    for raiz, subpastas, arquivos in os.walk(pasta):
        subpastas.sort()
        for nome in sorted(arquivos):
            if nome.lower().endswith(AUDIO_EXTS) and not nome.startswith("."):
                achados.append(os.path.join(raiz, nome))
    return achados


# --------------------------------------------------------------------------
# ffmpeg (opcional): integridade e volume
# --------------------------------------------------------------------------
def verificar_integridade(caminho: str, timeout: int = 180) -> dict:
    """Decodifica o arquivo inteiro. ok=None quando o ffmpeg não está disponível."""
    from qobuz_dl.utils import encontrar_binario, verify_audio_integrity

    if not encontrar_binario("ffmpeg"):
        return {"ok": None, "mensagem": "ffmpeg não encontrado"}
    ok, mensagem = verify_audio_integrity(caminho, timeout=timeout)
    return {"ok": ok, "mensagem": "" if ok is True else str(mensagem)}


_NUM = r"(-?\d+(?:\.\d+)?|-inf)"
_REGEXES_VOLUME = {
    "integrado_lufs": re.compile(rf"\bI:\s*{_NUM}\s*LUFS"),
    "faixa_dinamica_lu": re.compile(rf"\bLRA:\s*{_NUM}\s*LU\b"),
    "pico_dbfs": re.compile(rf"\bPeak:\s*{_NUM}\s*dBFS"),
}


def medir_volume(caminho: str, timeout: int = 300) -> Optional[dict]:
    """Loudness integrado (LUFS), faixa dinâmica (LU) e pico (dBFS) via ffmpeg ebur128.

    None se o ffmpeg não existe, deu erro ou não devolveu o resumo.
    """
    from qobuz_dl.utils import encontrar_binario

    ffmpeg = encontrar_binario("ffmpeg")
    if not ffmpeg:
        return None
    from qobuz_dl.auxiliares.ffmpeg import ErroFFmpeg, executar_sync

    try:
        resultado = executar_sync(
            ffmpeg,
            [
                "-nostdin",
                "-hide_banner",
                "-nostats",
                "-i",
                caminho,
                "-filter_complex",
                "ebur128=peak=true",
                "-f",
                "null",
                "-",
            ],
            timeout=timeout,
        )
    except ErroFFmpeg:
        return None
    saida = resultado.stderr or ""
    # só o bloco "Summary" (o resto são medições a cada 100 ms)
    resumo = saida.rsplit("Summary:", 1)[-1] if "Summary:" in saida else ""
    medidas = {}
    for chave, regex in _REGEXES_VOLUME.items():
        achou = regex.search(resumo)
        if achou:
            texto = achou.group(1)
            medidas[chave] = None if texto == "-inf" else float(texto)
    return medidas or None


_RE_PICO_CANAL = re.compile(r"^lavfi\.r128\.true_peaks?_ch\d+$")


def _volume_da_metadata(saida: str) -> Optional[dict]:
    """Volume do metadata do ebur128 (último frame), como o Summary.

    ``lavfi.r128.I``/``LRA`` em LUFS/LU e pico linear (0 = silêncio ->
    pico None, igual ao ``-inf`` do resumo). O pico global é
    ``lavfi.r128.true_peak`` no ffmpeg novo e um por canal
    (``true_peaks_ch0``/``ch1``...) no 4.4: vale o MAIOR entre todos
    os quadros e canais, não só o do último quadro.
    """
    import math

    valores: dict[str, float] = {}
    pico: Optional[float] = None
    for linha in (saida or "").splitlines():
        chave, sep, valor = linha.partition("=")
        if not sep or not chave.startswith("lavfi.r128."):
            continue
        try:
            numero = float(valor)
        except ValueError:
            continue
        if not math.isfinite(numero):
            continue
        valores[chave] = numero
        if chave == "lavfi.r128.true_peak" or _RE_PICO_CANAL.match(chave):
            pico = numero if pico is None else max(pico, numero)
    if "lavfi.r128.I" not in valores:
        return None
    medidas: dict[str, Optional[float]] = {
        "integrado_lufs": round(valores["lavfi.r128.I"], 1)
    }
    if "lavfi.r128.LRA" in valores:
        medidas["faixa_dinamica_lu"] = round(valores["lavfi.r128.LRA"], 1)
    if pico is not None:
        medidas["pico_dbfs"] = round(20 * math.log10(pico), 1) if pico > 0 else None
    return medidas


def completar(dados: dict) -> dict:
    """Acrescenta integridade e volume (ffmpeg) aos dados de `ler_arquivo`.

    Um decode só: o mesmo passe que decodifica o arquivo inteiro
    (integridade: retorno/stderr com ``-v error``) mede o volume via
    metadata do ebur128 -- antes eram duas decodificações completas.
    Sem metadata (ffmpeg antigo sem a opção, arquivo que nem abre),
    cai para os dois passes de sempre, que decidem com a semântica
    original em vez de marcar corrompido por erro de filtro.
    """
    from qobuz_dl.utils import encontrar_binario

    inicio = time.perf_counter()
    caminho = dados["caminho"]
    ffmpeg = encontrar_binario("ffmpeg")
    if not ffmpeg:
        dados["integridade"] = {"ok": None, "mensagem": "ffmpeg não encontrado"}
        dados["volume"] = None
        dados["_ffmpeg_s"] = round(time.perf_counter() - inicio, 1)
        return dados
    if not os.path.isfile(caminho):
        dados["integridade"] = {"ok": False, "mensagem": "Arquivo nao encontrado."}
        dados["volume"] = None
        dados["_ffmpeg_s"] = round(time.perf_counter() - inicio, 1)
        return dados
    from qobuz_dl.auxiliares.ffmpeg import ErroFFmpeg, executar_sync

    try:
        resultado = executar_sync(
            ffmpeg,
            [
                "-nostdin",
                "-v",
                "error",
                "-i",
                caminho,
                "-filter_complex",
                "ebur128=peak=true:metadata=1,ametadata=mode=print:file=-",
                "-f",
                "null",
                "-",
            ],
            timeout=300,
            capturar_stdout=True,
        )
    except ErroFFmpeg as exc:
        if exc.tipo == "timeout":
            # Timeout não é corrupção: não verificado.
            dados["integridade"] = {
                "ok": None,
                "mensagem": "Verificacao excedeu o tempo limite de 300s "
                "-- integridade nao verificada.",
            }
            dados["volume"] = None
            dados["_ffmpeg_s"] = round(time.perf_counter() - inicio, 1)
            return dados
        dados["integridade"] = verificar_integridade(caminho)
        dados["volume"] = medir_volume(caminho)
        dados["_ffmpeg_s"] = round(time.perf_counter() - inicio, 1)
        return dados
    except OSError:
        dados["integridade"] = verificar_integridade(caminho)
        dados["volume"] = medir_volume(caminho)
        dados["_ffmpeg_s"] = round(time.perf_counter() - inicio, 1)
        return dados
    volume = _volume_da_metadata(resultado.stdout or "")
    if volume is None and (
        resultado.returncode != 0 or (resultado.stderr or "").strip()
    ):
        # Sem metadata para provar que o filtro rodou: erro pode ser
        # do filtro/ffmpeg antigo, não do áudio. Dois passes decidem.
        dados["integridade"] = verificar_integridade(caminho)
        dados["volume"] = medir_volume(caminho)
    else:
        erro = (resultado.stderr or "").strip()
        ok = resultado.returncode == 0 and not erro
        dados["integridade"] = {
            "ok": ok,
            "mensagem": ""
            if ok
            else erro or f"ffmpeg saiu com codigo {resultado.returncode}.",
        }
        if ok and (volume is None or "pico_dbfs" not in volume):
            # Decode íntegro mas sem quadro de metadata (áudio curto
            # demais) ou sem pico: o resumo do ebur128 decide, num
            # segundo passe só neste caso de borda.
            resumo = medir_volume(caminho)
            if resumo:
                volume = {**(volume or {}), **resumo}
        dados["volume"] = volume
    dados["_ffmpeg_s"] = round(time.perf_counter() - inicio, 1)
    return dados


def para_json(dados: dict) -> dict:
    """Versão do relatório sem campos internos e com tudo serializável."""
    return {chave: valor for chave, valor in dados.items() if not chave.startswith("_")}


__all__ = [
    "AUDIO_EXTS",
    "GRUPOS",
    "MIN_COVER_SIDE",
    "agrupar_tags",
    "completar",
    "destrinchar_comentario",
    "formatar_duracao",
    "formatar_tamanho",
    "ler_arquivo",
    "listar_audios",
    "medir_volume",
    "para_json",
    "resumo_curto",
    "verificar_integridade",
]
