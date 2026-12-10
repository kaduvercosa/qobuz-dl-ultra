# ============================================================================
# mxm_traducao.py -- traducao de letras do Musixmatch: leitura, alinhamento e
# VERIFICACAO. Modulo PURO (sem rede): a parte de rede fica em
# LyricsEngine._musixmatch_with_translation().
#
# Principio: a traducao so entra na letra se passar em TODAS as checagens
# abaixo. Qualquer duvida => nenhuma traducao e a letra original sincronizada
# segue como estava (nunca grava traducao parcial, no idioma errado ou de
# outra versao da letra).
#
#   1. cobertura   toda linha traduzivel da letra sincronizada precisa ter a
#                  sua traducao, achada pelo TEXTO da linha (nunca pela posicao);
#   2. versao      as linhas originais citadas pela traducao precisam existir
#                  na letra sincronizada (senao e' outra versao/gravacao);
#   3. copia       traducao igual ao original em mais de 10% das linhas e'
#                  texto nao traduzido;
#   4. tamanho     o texto traduzido nao pode ser muito menor/maior que o original;
#   5. idioma      idioma dito pelo servidor (quando vem), alfabeto esperado e,
#                  para pt/en/es/fr/de/it, deteccao por palavras comuns.
#
# O que NAO da' para garantir por codigo: que a traducao seja BOA (fiel ao
# sentido). Traducoes do Musixmatch sao feitas pela comunidade; o codigo so
# garante que ela esta completa, alinhada e no idioma pedido.
# ============================================================================
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

PAUSE_SYMBOL = "♪ ♪ ♪"

# Limites das checagens (ajuste aqui, em um lugar so').
MIN_COBERTURA = 1.0  # fracao das linhas traduziveis que precisa ter traducao
MAX_IGUAIS = 0.10  # fracao maxima de traducoes iguais ao original
MAX_SOBRAS = 0.10  # fracao maxima de linhas citadas que nao estao na letra
RAZAO_TAMANHO = (0.4, 3.0)  # texto traduzido / texto original (soma dos caracteres)
# Quando um dos lados e' CJK (japones/chines/coreano) cada caractere carrega muito
# mais que uma letra latina: a razao de caracteres pode ir bem alem dos limites acima.
RAZAO_TAMANHO_CJK = (0.1, 10.0)
MIN_EVIDENCIA_IDIOMA = 6  # palavras comuns minimas para a deteccao valer
MARGEM_IDIOMA = 1.3  # o idioma vencedor precisa superar o 2o por esta margem
MIN_EVIDENCIA_ORIGINAL = 10  # idem, para decidir que a letra ja' esta no idioma-alvo

_LRC_TAG_RE = re.compile(r"\[(\d{2,}):(\d{2})(?:\.(\d+))?\]")
_TOKEN_RE = re.compile(r"[^\W\d_]+", re.UNICODE)

# Vocalizacoes sem traducao ("oh oh", "la la la", "yeah"): nao contam como linha
# traduzivel (e' normal o Musixmatch nao traduzi-las).
_VOCABLE_RE = re.compile(
    r"^(?:o+h+|a+h+|u+h+|e+h+|oo+h*|wh?o+a+h*|woo+|yea+h*|ye+|hey+|ay+|mm+|hm+|"
    r"ha+|ho+|la+|na+|da+|doo+|ba+|sha+|yo+|ee+|ii+|aa+)+$"
)

# Palavras comuns por idioma. As compartilhadas entre idiomas somam para todos
# e se anulam; o que decide sao as exclusivas (ex.: "nao/voce" x "pero/yo").
_STOPWORDS: dict[str, frozenset[str]] = {
    "pt": frozenset(
        "de que não nao um uma uns umas os as para com por mas meu minha meus "
        "minhas você voce vocês eu ele ela eles elas é está esta estou são sao "
        "foi ser ter tenho em no na nos nas do da dos das se mais como quando "
        "ao aos seu sua seus suas só já tudo nada isso essa esse também ainda "
        "vou mim te me nem muito sem sobre até depois tão quero amor aqui lá "
        "onde porque pois cada ficar vez".split()
    ),
    "es": frozenset(
        "de que no un una unos unas los las para con por pero mi mis tu tus yo "
        "él ella ellos ellas es está estoy son fue ser tener tengo en el la lo "
        "del se más como cuando al su sus solo ya todo nada eso esa ese también "
        "aún voy mí te me nos ni mucho sin sobre hasta después tan quiero amor "
        "aquí allá donde porque pues cada quedar vez y soy eres esto".split()
    ),
    "en": frozenset(
        "the and you i to a of in it is me my that for on with this be are was "
        "not but we your all just so know love can if no when there what they "
        "he she his her him them our us have has had do does did will would "
        "from at by as an or up out down now never always tonight baby".split()
    ),
    "fr": frozenset(
        "le la les des une un et je tu il elle nous vous ils elles pas que qui "
        "dans pour avec sur est ne ce cette mon ma mes ton ta tes de du au aux "
        "en y se sa son ses plus mais ou où comme tout rien être avoir suis "
        "sont très sans même aussi".split()
    ),
    "de": frozenset(
        "der die das und ich du nicht ein eine mit für auf ist es wir sie mein "
        "dein den dem zu von im am an aus bei nach wie was wenn aber oder auch "
        "nur noch immer mich dich uns euch ihr sind bin hab hast".split()
    ),
    "it": frozenset(
        "il lo la gli le un una e io tu lui lei noi voi loro non che per con di "
        "del della dei delle è sono mio mia miei mie ti mi ci vi si come ma "
        "anche solo più tutto niente questo quella quello sei ho hai ha".split()
    ),
}

# Alfabeto esperado por idioma-alvo (prefixo do nome Unicode da letra).
_LATIN = ("LATIN",)
_SCRIPTS: dict[str, tuple[str, ...]] = {
    **dict.fromkeys(
        (
            "pt",
            "es",
            "en",
            "fr",
            "de",
            "it",
            "nl",
            "sv",
            "da",
            "no",
            "pl",
            "cs",
            "tr",
            "id",
            "ms",
            "ro",
            "hu",
            "fi",
            "ca",
            "sk",
            "hr",
            "sl",
            "vi",
        ),
        _LATIN,
    ),
    "ru": ("CYRILLIC",),
    "uk": ("CYRILLIC",),
    "bg": ("CYRILLIC",),
    "sr": ("CYRILLIC", "LATIN"),
    "ja": ("HIRAGANA", "KATAKANA", "CJK"),
    "zh": ("CJK",),
    "ko": ("HANGUL",),
    "ar": ("ARABIC",),
    "fa": ("ARABIC",),
    "ur": ("ARABIC",),
    "he": ("HEBREW",),
    "el": ("GREEK",),
    "th": ("THAI",),
    "hi": ("DEVANAGARI",),
}
MIN_SCRIPT = 0.85


# ---------------------------------------------------------------------------
# Texto
# ---------------------------------------------------------------------------
def lang_base(code: Any) -> str:
    """'pt-BR' / 'pt_br' / 'PT' -> 'pt'."""
    return str(code or "").strip().lower().replace("_", "-").split("-")[0]


def normalize_line(text: Any) -> str:
    """Chave de comparacao de uma linha: sem acento, caixa, pontuacao e espaco extra."""
    s = unicodedata.normalize("NFKD", str(text or ""))
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).casefold()
    s = re.sub(r"[\W_]+", " ", s, flags=re.UNICODE)
    return s.strip()


def is_vocable_only(text: Any) -> bool:
    """True se a linha so tem vocalizacoes ("oh", "la la la", "yeah")."""
    tokens = normalize_line(text).split()
    return bool(tokens) and all(_VOCABLE_RE.match(t) for t in tokens)


def _tokens(texts: list[str]) -> list[str]:
    return [t.casefold() for text in texts for t in _TOKEN_RE.findall(text)]


def detect_language(texts: list[str]) -> tuple[str | None, int]:
    """(idioma, evidencia) entre pt/en/es/fr/de/it por palavras comuns.

    Idioma None quando nao ha' evidencia suficiente ou ha' empate proximo.
    `evidencia` e' quantas palavras comuns do idioma vencedor apareceram.
    """
    tokens = _tokens(texts)
    if not tokens:
        return None, 0
    scores = {
        lang: sum(1 for t in tokens if t in words) for lang, words in _STOPWORDS.items()
    }
    ranking = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    (best, best_score), (_, second_score) = ranking[0], ranking[1]
    if best_score == 0 or best_score < second_score * MARGEM_IDIOMA:
        return None, best_score
    return best, best_score


def _is_cjk(texts: list[str]) -> bool:
    """True se a maior parte das letras e' japones, chines ou coreano."""
    return any((script_share(texts, lang) or 0.0) > 0.5 for lang in ("ja", "zh", "ko"))


def script_share(texts: list[str], target: str) -> float | None:
    """Fracao das letras que esta' no alfabeto esperado do idioma-alvo.

    None quando o alfabeto do idioma-alvo nao e' conhecido.
    """
    wanted = _SCRIPTS.get(lang_base(target))
    if wanted is None:
        return None
    total = good = 0
    for ch in "".join(texts):
        if not ch.isalpha():
            continue
        total += 1
        name = unicodedata.name(ch, "")
        if any(name.startswith(prefix) for prefix in wanted):
            good += 1
    return (good / total) if total else None


# ---------------------------------------------------------------------------
# Respostas do Musixmatch
# ---------------------------------------------------------------------------
@dataclass
class Par:
    """Uma traducao devolvida pelo Musixmatch: linha original -> texto traduzido."""

    original: str
    texto: str
    idioma: str | None = None


def status_entries(data: Any) -> list[dict] | None:
    """Lista `track_lyrics_translation_status` achada em qualquer ponto da resposta.

    None quando a resposta nao traz essa lista (ou seja: nao se sabe).
    """
    if isinstance(data, dict):
        found = data.get("track_lyrics_translation_status")
        if isinstance(found, list):
            return [e for e in found if isinstance(e, dict)]
        for value in data.values():
            result = status_entries(value)
            if result is not None:
                return result
    elif isinstance(data, list):
        for item in data:
            result = status_entries(item)
            if result is not None:
                return result
    return None


def _as_fraction(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number / 100.0 if number > 1.0 else number


def status_allows(entries: list[dict] | None, target: str) -> bool | None:
    """O que o proprio Musixmatch diz sobre a traducao para `target`.

    True  = existe e (se ele informa o percentual) esta' 100% pronta;
    False = nao existe nesse idioma ou ele mesmo diz que esta' incompleta;
    None  = a resposta nao trouxe o status, ou trouxe a lista VAZIA (nao se sabe;
            segue para a verificacao). Lista vazia nao prova que nao ha' traducao:
            numa faixa real ("Starboy") ela veio [] e o servidor devolveu 56 traducoes
            completas logo depois. Quem decide e' `verify`, nao este aviso.
    """
    if not entries:
        return None
    base = lang_base(target)
    match = [e for e in entries if lang_base(e.get("to")) == base]
    if not match:
        return False
    percentuais = [f for e in match if (f := _as_fraction(e.get("perc"))) is not None]
    if percentuais and max(percentuais) < 0.999:
        return False
    return True


def _primeiro(d: dict, *chaves: str) -> str:
    """Primeiro valor preenchido entre `chaves` (texto sem espacos nas pontas)."""
    for chave in chaves:
        if d.get(chave):
            return str(d[chave]).strip()
    return ""


def _par_do_item(item: Any) -> Par | None:
    """Um item de `translations_list` -> Par (None se faltar texto ou original)."""
    d = item.get("translation", item) if isinstance(item, dict) else None
    if not isinstance(d, dict):
        return None
    texto = _primeiro(d, "description")
    original = _primeiro(
        d, "subtitle_matched_line", "matched_line", "lyrics_matched_line"
    )
    if not texto or not original:
        return None
    idioma = _primeiro(d, "selected_language", "lang", "language")
    return Par(original, texto, idioma or None)


def parse_translation_list(data: Any) -> list[Par]:
    """Pares (linha original, traducao) de `crowd.track.translations.get`."""
    try:
        items = data["message"]["body"]["translations_list"]
    except (KeyError, TypeError):
        return []
    return [par for item in items or [] if (par := _par_do_item(item)) is not None]


# ---------------------------------------------------------------------------
# LRC
# ---------------------------------------------------------------------------
@dataclass
class Linha:
    tag: str  # "[00:12.34]" exatamente como veio
    texto: str


def parse_lrc(lrc: str) -> list[Linha]:
    """Linhas com marca de tempo (uma entrada por marca); metadados sao ignorados."""
    linhas: list[Linha] = []
    for raw in str(lrc or "").splitlines():
        tags = [m.group(0) for m in _LRC_TAG_RE.finditer(raw)]
        if not tags:
            continue
        texto = _LRC_TAG_RE.sub("", raw).strip()
        for tag in tags:
            linhas.append(Linha(tag, texto))
    return linhas


# ---------------------------------------------------------------------------
# Veredito
# ---------------------------------------------------------------------------
@dataclass
class Veredito:
    ok: bool
    motivo: str  # por que passou ou por que foi recusada (para log/diagnostico)
    lrc: str | None = None  # LRC so' com as traducoes, nos tempos da letra original
    ja_no_idioma: bool = False  # a letra ja' esta' no idioma-alvo: nao precisa traduzir
    idioma_original: str | None = None
    metricas: dict[str, Any] = field(default_factory=dict)


def _recusa(motivo: str, **metricas: Any) -> Veredito:
    return Veredito(False, motivo, metricas=metricas)


@dataclass
class _Ctx:
    """O que as checagens compartilham sobre uma letra e suas traducoes."""

    alvo: str
    linhas: list[Linha]
    com_texto: list[Linha]
    traduziveis: list[Linha]
    mapa: dict[str, str]
    servidor_confirma: bool
    idioma_original: str | None = None
    achadas: list[Linha] = field(default_factory=list)
    metricas: dict[str, Any] = field(default_factory=dict)

    def traduzida(self, ln: Linha) -> str:
        return self.mapa[normalize_line(ln.texto)]

    @property
    def traduzidas(self) -> list[str]:
        return [self.traduzida(ln) for ln in self.achadas]


def _linhas_da_letra(synced_lrc: str) -> tuple[list[Linha], list[Linha], list[Linha]]:
    """(todas, com texto, traduziveis) da letra sincronizada."""
    linhas = parse_lrc(synced_lrc)
    com_texto = [ln for ln in linhas if ln.texto and ln.texto != PAUSE_SYMBOL]
    traduziveis = [
        ln
        for ln in com_texto
        if normalize_line(ln.texto) and not is_vocable_only(ln.texto)
    ]
    return linhas, com_texto, traduziveis


def _ja_no_idioma(com_texto: list[Linha], alvo: str) -> Veredito | None:
    """Letra que ja' esta' no idioma-alvo nao precisa (nem deve) ser traduzida."""
    idioma, evidencia = detect_language([ln.texto for ln in com_texto])
    if idioma == alvo and evidencia >= MIN_EVIDENCIA_ORIGINAL:
        return Veredito(
            False,
            f"a letra ja' esta' em {alvo}",
            ja_no_idioma=True,
            idioma_original=idioma,
        )
    return None


def _mapa_de(pares: list[Par]) -> dict[str, str]:
    mapa: dict[str, str] = {}
    for p in pares:
        chave = normalize_line(p.original)
        if chave and chave not in mapa:
            mapa[chave] = p.texto
    return mapa


def _preparar(synced_lrc: str, pares: list[Par], target: str) -> _Ctx | Veredito:
    """Monta o contexto das checagens ou ja' devolve a recusa (casos sem o que checar)."""
    alvo = lang_base(target)
    if not alvo:
        return _recusa("sem idioma-alvo")
    linhas, com_texto, traduziveis = _linhas_da_letra(synced_lrc)
    if not traduziveis:
        return _recusa("a letra nao tem linhas traduziveis")
    if (ja := _ja_no_idioma(com_texto, alvo)) is not None:
        return ja
    if not pares:
        return _recusa("o Musixmatch nao devolveu nenhuma traducao")
    # Idioma dito pelo servidor, quando ele diz.
    declarados = {lang_base(p.idioma) for p in pares if p.idioma}
    if declarados - {alvo}:
        return _recusa(
            f"idioma declarado pelo servidor: {sorted(declarados)} (pedido: {alvo})"
        )
    return _Ctx(
        alvo,
        linhas,
        com_texto,
        traduziveis,
        _mapa_de(pares),
        servidor_confirma=declarados == {alvo},
        idioma_original=detect_language([ln.texto for ln in com_texto])[0],
    )


def _ck_cobertura(c: _Ctx) -> Veredito | None:
    """Toda linha traduzivel precisa ter traducao (achada pelo texto)."""
    c.achadas = [ln for ln in c.traduziveis if normalize_line(ln.texto) in c.mapa]
    cobertura = len(c.achadas) / len(c.traduziveis)
    c.metricas.update(cobertura=cobertura, linhas=len(c.achadas))
    if cobertura >= MIN_COBERTURA:
        return None
    faltando = [
        ln.texto for ln in c.traduziveis if normalize_line(ln.texto) not in c.mapa
    ]
    return _recusa(
        f"traducao incompleta: {len(c.achadas)}/{len(c.traduziveis)} linhas "
        f"({cobertura:.0%}); faltam: {'; '.join(faltando[:3])}",
        cobertura=cobertura,
    )


def _ck_versao(c: _Ctx) -> Veredito | None:
    """As linhas citadas pela traducao precisam existir na letra sincronizada."""
    todas = {normalize_line(ln.texto) for ln in c.com_texto}
    sobras = [k for k in c.mapa if k not in todas]
    c.metricas["sobras"] = len(sobras)
    if c.mapa and len(sobras) / len(c.mapa) > MAX_SOBRAS:
        return _recusa(
            f"a traducao cita {len(sobras)} de {len(c.mapa)} linhas que nao estao "
            "na letra sincronizada (outra versao da letra)"
        )
    return None


def _ck_copia(c: _Ctx) -> Veredito | None:
    """Traducao igual ao original e' texto que nao foi traduzido."""
    iguais = sum(
        1
        for ln in c.achadas
        if normalize_line(c.traduzida(ln)) == normalize_line(ln.texto)
    )
    c.metricas["iguais"] = iguais
    if iguais / len(c.achadas) > MAX_IGUAIS:
        return _recusa(
            f"{iguais} de {len(c.achadas)} linhas traduzidas sao iguais ao original "
            "(texto nao traduzido)"
        )
    return None


def _ck_tamanho(c: _Ctx) -> Veredito | None:
    originais = [ln.texto for ln in c.achadas]
    razao = sum(len(t) for t in c.traduzidas) / max(1, sum(len(o) for o in originais))
    c.metricas["razao_tamanho"] = razao
    cjk = _is_cjk(originais) or _is_cjk(c.traduzidas)
    minimo, maximo = RAZAO_TAMANHO_CJK if cjk else RAZAO_TAMANHO
    if minimo <= razao <= maximo:
        return None
    return _recusa(f"tamanho suspeito: a traducao tem {razao:.2f}x o texto original")


def _ck_alfabeto(c: _Ctx) -> Veredito | None:
    alfabeto = script_share(c.traduzidas, c.alvo)
    c.metricas["alfabeto"] = alfabeto
    if alfabeto is not None and alfabeto < MIN_SCRIPT:
        return _recusa(
            f"alfabeto errado: so' {alfabeto:.0%} das letras sao do alfabeto de {c.alvo}"
        )
    return None


def _ck_idioma(c: _Ctx) -> Veredito | None:
    """Idioma da traducao: palavras comuns (pt/en/es/fr/de/it) ou alfabeto + servidor."""
    detectado, evidencia = detect_language(c.traduzidas)
    c.metricas.update(
        idioma_detectado=detectado,
        evidencia_idioma=evidencia,
        servidor_confirma_idioma=c.servidor_confirma,
    )
    if c.alvo not in _STOPWORDS:
        if c.metricas["alfabeto"] is None and not c.servidor_confirma:
            return _recusa(
                f"nao ha' como confirmar o idioma {c.alvo} (alfabeto desconhecido)"
            )
        return None
    if detectado is not None and evidencia >= MIN_EVIDENCIA_IDIOMA:
        if detectado == c.alvo:
            return None
        return _recusa(f"idioma da traducao parece ser {detectado}, nao {c.alvo}")
    if c.servidor_confirma:
        return None
    return _recusa(
        f"nao foi possivel confirmar que a traducao esta' em {c.alvo} "
        f"(poucas palavras para detectar: {evidencia})"
    )


_CHECAGENS = (
    _ck_cobertura,
    _ck_versao,
    _ck_copia,
    _ck_tamanho,
    _ck_alfabeto,
    _ck_idioma,
)


def _aprovar(c: _Ctx) -> Veredito:
    """Tudo certo: a traducao herda o tempo EXATO da linha original."""
    rows = [
        f"{ln.tag}{c.mapa[normalize_line(ln.texto)]}"
        for ln in c.linhas
        if ln.texto
        and ln.texto != PAUSE_SYMBOL
        and normalize_line(ln.texto) in c.mapa
        and not is_vocable_only(ln.texto)
    ]
    return Veredito(
        True,
        f"traducao completa ({len(c.achadas)} linhas, {c.alvo})",
        lrc="\n".join(rows),
        idioma_original=c.idioma_original,
        metricas=dict(c.metricas),
    )


def verify(synced_lrc: str, pares: list[Par], target: str) -> Veredito:
    """Alinha `pares` a letra sincronizada e aplica todas as checagens.

    So' devolve `ok=True` (com `lrc`) quando a traducao esta' completa, alinhada
    pelo texto, sem copia do original e no idioma pedido. Cada checagem e' uma
    funcao `_ck_*` que devolve a recusa (ou None se passou).
    """
    ctx = _preparar(synced_lrc, pares, target)
    if isinstance(ctx, Veredito):
        return ctx
    for checagem in _CHECAGENS:
        recusa = checagem(ctx)
        if recusa is not None:
            return recusa
    return _aprovar(ctx)
