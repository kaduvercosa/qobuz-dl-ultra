"""Código de idioma do frame USLT (ID3v2).

O campo de idioma do USLT é ISO 639-2 em minúsculas (3 letras); ``xxx`` quando
o idioma é desconhecido. O ``language`` interno do projeto é livre (``en``,
``pt-br``, ``en+pt``, ``unknown``), então aqui ele vira esse código.
Usamos os códigos de terminologia (``deu``, ``fra``, ``zho``); a especificação
aceita tanto estes quanto os bibliográficos (``ger``, ``fre``, ``chi``).
"""

from __future__ import annotations

DESCONHECIDO = "xxx"

_ISO_639_1_PARA_2 = {
    "af": "afr", "ar": "ara", "bg": "bul", "bn": "ben", "ca": "cat",
    "cs": "ces", "cy": "cym", "da": "dan", "de": "deu", "el": "ell",
    "en": "eng", "es": "spa", "eu": "eus", "fa": "fas", "fi": "fin",
    "fr": "fra", "ga": "gle", "gl": "glg", "he": "heb", "hi": "hin",
    "hr": "hrv", "hu": "hun", "hy": "hye", "id": "ind", "is": "isl",
    "it": "ita", "iw": "heb", "ja": "jpn", "ka": "kat", "ko": "kor",
    "la": "lat", "ms": "msa", "nb": "nob", "nl": "nld", "no": "nor",
    "pl": "pol", "pt": "por", "ro": "ron", "ru": "rus", "sk": "slk",
    "sr": "srp", "sv": "swe", "sw": "swa", "ta": "tam", "th": "tha",
    "tl": "tgl", "tr": "tur", "uk": "ukr", "ur": "urd", "vi": "vie",
    "zh": "zho",
}  # fmt: skip

# Valores que dizem "não sei": viram ``xxx`` em vez de serem copiados.
_INDEFINIDOS = {"und", "unk", "zxx"}


def uslt_lang(language: object = None, bilingual: bool = False) -> str:
    """Idioma do USLT para ``language`` (``None``/``unknown`` -> ``xxx``).

    Letra bilíngue (original + tradução no mesmo texto) não pertence a um só
    idioma: usa ``xxx``, o valor "neutro" da especificação.
    """
    texto = str(language or "").strip().lower().replace("_", "-")
    if bilingual or "+" in texto:
        return DESCONHECIDO
    base = texto.split("-")[0]
    if base in _ISO_639_1_PARA_2:
        return _ISO_639_1_PARA_2[base]
    if (
        len(base) == 3
        and base.isascii()
        and base.isalpha()
        and base not in _INDEFINIDOS
    ):
        return base
    return DESCONHECIDO
