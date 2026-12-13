# MÓDULO: apple_certeza.py
# DESCRIÇÃO: "prova de identidade" da capa Apple/iTunes. A busca de capa só pode
#   trocar a capa original quando houver certeza de que é a MESMA gravação, do
#   MESMO artista, na MESMA versão e edição. Similaridade de texto sozinha não
#   dá essa garantia ("Part 1" e "Part 2" têm 94% de semelhança), então este
#   módulo reúne as provas que o texto não dá:
#     - números do título iguais (Part 1 x Part 2, Vol. 1 x Vol. 2, ano do remaster);
#     - tudo que está entre parênteses igual (Radio Edit, Mono, Spanish Version...);
#     - duração da faixa (tolerância de 3 s), posição da faixa e nº de faixas do álbum;
#     - a própria imagem: a arte da Qobuz e a da Apple têm de ser a mesma (hash
#       perceptual + cor, precisa do Pillow; sem ele a imagem fica "não verificada").
# ONDE PROCURAR: veto de título -> `veto_titulo`; duração/posição/contagem ->
#   `duracao_confere`/`posicao_confere`/`contagem_confere`; imagem ->
#   `comparar_imagens`; modo (estrito/normal) -> `modo`. Quem usa tudo isso é
#   `apple_cover.get_apple_hq_cover`. Os erros viram anotação em `apple_memoria.py`.
#
# Todas as funções de decisão são puras (sem rede). Só `comparar_imagens` baixa
# duas imagens pequenas. Divergência = recusa = a capa original fica.

from __future__ import annotations

import asyncio
import difflib
import io
import logging
import os
import re
from typing import Any, Optional

from qobuz_dl import apple_cover as _ac

logger = logging.getLogger(__name__)

# `estrito` (padrão) aplica a prova de identidade; `normal` volta ao
# comportamento anterior (só similaridade de texto).
ENV_MODO = "QOBUZ_DL_APPLE_COVER_MATCH"
MODO_ESTRITO = "estrito"
MODO_NORMAL = "normal"

# Sobe quando as regras mudam: anotações de erro antigas deixam de valer.
REGRA_VERSAO = 1

DURACAO_TOLERANCIA_S = 3.0
IMAGEM_DISTANCIA_HASH_MAX = 10  # de 64 bits
IMAGEM_DIFERENCA_COR_MAX = 30.0  # média por canal (0-255) numa grade 4x4
_IMAGEM_BYTES_MAX = 4 * 1024 * 1024
_IMAGEM_LADO = 300


def modo() -> str:
    valor = os.environ.get(ENV_MODO, "").strip().lower()
    if valor in ("normal", "off", "0", "false", "nao", "não", "desligado"):
        return MODO_NORMAL
    return MODO_ESTRITO


def estrito_ativo(prova_identidade: Optional[bool] = None) -> bool:
    """`prova_identidade` explícito vence; sem ele vale o modo do ambiente."""
    if prova_identidade is not None:
        return bool(prova_identidade)
    return modo() == MODO_ESTRITO


# ---------------------------------------------------------------------------
# Título: números e parênteses
# ---------------------------------------------------------------------------

_TITULO_RESIDUO_IGNORADO = frozenset(
    {
        "version", "versao", "explicit", "explicito", "clean", "edited",
        "censored", "bonus", "track", "tracks", "faixa", "the", "a", "an",
        "of", "de", "da", "do", "and", "e",
        # A edição do ÁLBUM (Deluxe, Expanded...) é conferida à parte, por
        # `apple_cover.edicao_album`; aqui só atrapalharia ("Deluxe - Explicit").
        "deluxe", "expanded", "edition", "edicao",
    }
)  # fmt: skip

_CANONICOS = (
    (re.compile(r"\b(?:ao vivo|en vivo|en directo)\b"), "live"),
    (re.compile(r"\b(?:unplugged|acustico|acustica)\b"), "acoustic"),
    (re.compile(r"\brmx\b"), "remix"),
    (re.compile(r"\b(?:remastered|remasterizado|remasterizada)\b"), "remaster"),
    (re.compile(r"\bmonophonic\b"), "mono"),
)

_FINAL_COM_TRACO = re.compile(r"\s[-–—]\s+([^()\[\]]+?)\s*$")
_TRACO_QUE_NAO_E_VERSAO = re.compile(r"^(?:single|ep|sencillo|sencilla)$", re.I)


def _traco_final_vira_parenteses(texto: str) -> str:
    """ "Song - Radio Edit" vira "Song (Radio Edit)": a Apple usa os dois jeitos."""
    t = texto or ""
    achado = _FINAL_COM_TRACO.search(t)
    if achado and not _TRACO_QUE_NAO_E_VERSAO.match(achado.group(1).strip()):
        t = f"{t[: achado.start()]} ({achado.group(1)})"
    return t


def numeros_do_titulo(texto: str) -> tuple:
    """Todos os números do título comparável (inclui o ano do remaster)."""
    return _ac.numeros_do_titulo(texto)


def residuo_do_titulo(texto: str) -> frozenset:
    """Palavras que estão entre parênteses e que MUDAM a gravação.

    Tira o que não muda (Explicit, Bonus Track, Deluxe, "From ...") e "feat.";
    sobra o que identifica a versão: Radio Edit, Mono, Spanish Version,
    Remastered 2009, Sped Up... Comparado como conjunto de palavras.
    """
    t = _ac.extrair_titulo_completo(_traco_final_vira_parenteses(texto))
    for _ in range(4):
        novo = _ac._SUFIXO_EDICAO_INOFENSIVO.sub(" ", t)
        novo = re.sub(r"\s+", " ", novo).strip()
        if novo == t:
            break
        t = novo
    palavras: set = set()
    for grupo in re.findall(r"\(([^()]*)\)", t):
        for regra, canonico in _CANONICOS:
            grupo = regra.sub(canonico, grupo)
        for palavra in re.split(r"[^0-9a-z]+", grupo):
            if palavra and palavra not in _TITULO_RESIDUO_IGNORADO:
                palavras.add(palavra)
    return frozenset(palavras)


def veto_titulo(
    pedido: str,
    candidato: str,
    album_pedido: str = "",
    album_candidato: str = "",
) -> Optional[str]:
    """Motivo da recusa se os títulos não são DA MESMA versão; None se conferem.

    Compara números e palavras entre parênteses. Para faixa, o título do álbum
    entra junto (um "(Remastered)" no álbum vale para as faixas dele).
    """
    num_p, num_c = numeros_do_titulo(pedido), numeros_do_titulo(candidato)
    if num_p != num_c:
        return (
            f"números diferentes no título (pedido={list(num_p)}, "
            f"Apple={list(num_c)}; {pedido!r} x {candidato!r})"
        )
    res_p = residuo_do_titulo(pedido) | residuo_do_titulo(album_pedido)
    res_c = residuo_do_titulo(candidato) | residuo_do_titulo(album_candidato)
    if res_p != res_c:
        return (
            f"versão diferente (pedido={sorted(res_p) or 'padrão'}, "
            f"Apple={sorted(res_c) or 'padrão'}; {pedido!r} x {candidato!r})"
        )
    return None


# ---------------------------------------------------------------------------
# Artistas
# ---------------------------------------------------------------------------

_ARTISTA_SIMILARIDADE_MIN = 0.9


def artistas_do_texto(texto: str) -> frozenset:
    """Cada artista individual, normalizado, de "A, B" / "A & B" / "A, B & C".

    A Qobuz separa por vírgula ("A1, A2, A3") e a Apple põe "&" antes do último
    ("A1, A2 & A3"): o separador não importa, só QUEM são os artistas. Os dois
    lados são cortados do mesmo jeito, então um nome com "&" ou vírgula
    ("Earth, Wind & Fire") continua igual a si mesmo.
    """
    partes = (
        _ac.extrair_essencia(parte)
        for parte in _ac._SEPARADORES_ARTISTAS.split(texto or "")
    )
    return frozenset(parte for parte in partes if parte)


def _mesmo_artista(a: str, b: str) -> bool:
    if a == b:
        return True
    return (
        max(
            difflib.SequenceMatcher(None, a, b).ratio(),
            difflib.SequenceMatcher(
                None, a.replace(" ", ""), b.replace(" ", "")
            ).ratio(),
        )
        >= _ARTISTA_SIMILARIDADE_MIN
    )


def veto_artista(pedido: str, candidato: str) -> Optional[str]:
    """Motivo da recusa se os ARTISTAS não são os mesmos; None se conferem.

    `score_artista` (apple_cover) pergunta se ALGUM artista de um lado parece
    com ALGUM do outro; "A1, A2" x "A1" e "A1, A2" x "A1 & A3" davam 1.00.
    Aqui o conjunto inteiro conta:
      - todo artista da Qobuz tem de estar na Apple;
      - se a Qobuz lista 2 ou mais, a Apple não pode ter outro a mais;
      - se a Qobuz lista só 1, a Apple pode listar colaboradores (a Qobuz
        costuma guardar só o principal: "Cardi B" x "Cardi B & Bruno Mars").
    """
    pedidos, achados = artistas_do_texto(pedido), artistas_do_texto(candidato)
    if not pedidos or not achados:
        return None
    faltam = sorted(
        p for p in pedidos if not any(_mesmo_artista(p, c) for c in achados)
    )
    if faltam:
        return f"artista(s) da Qobuz que a Apple não tem: {faltam} (Apple: {sorted(achados)})"
    if len(pedidos) >= 2:
        a_mais = sorted(
            c for c in achados if not any(_mesmo_artista(c, p) for p in pedidos)
        )
        if a_mais:
            return (
                f"a Apple lista artista(s) a mais: {a_mais} (Qobuz: {sorted(pedidos)})"
            )
    return None


# ---------------------------------------------------------------------------
# Duração, posição, contagem
# ---------------------------------------------------------------------------


def _numero(valor: Any) -> Optional[float]:
    try:
        numero = float(valor)
    except (TypeError, ValueError):
        return None
    return numero if numero > 0 else None


def duracao_confere(
    segundos_pedidos: Any,
    milissegundos_apple: Any,
    tolerancia: float = DURACAO_TOLERANCIA_S,
) -> Optional[bool]:
    """True/False; None quando um dos lados não informa a duração."""
    pedida, apple = _numero(segundos_pedidos), _numero(milissegundos_apple)
    if pedida is None or apple is None:
        return None
    return abs(pedida - apple / 1000.0) <= tolerancia


def contagem_confere(qobuz: Any, apple: Any) -> Optional[bool]:
    a, b = _numero(qobuz), _numero(apple)
    if a is None or b is None:
        return None
    return int(a) == int(b)


def posicao_confere(
    faixa_pedida: Any,
    disco_pedido: Any,
    faixa_apple: Any,
    disco_apple: Any,
) -> Optional[bool]:
    """Mesma posição (disco, faixa) no álbum; None sem dados para comparar."""
    fp, fa = _numero(faixa_pedida), _numero(faixa_apple)
    if fp is None or fa is None:
        return None
    dp, da = _numero(disco_pedido), _numero(disco_apple)
    if dp is not None and da is not None:
        return (int(dp), int(fp)) == (int(da), int(fa))
    if dp is not None and int(dp) > 1:
        return None  # numeração por disco x contínua: não dá para afirmar
    return int(fp) == int(fa)


# ---------------------------------------------------------------------------
# Imagem
# ---------------------------------------------------------------------------

_cache_assinaturas: dict = {}
_CACHE_MAX = 256


def _pillow() -> Any:
    try:
        from PIL import Image

        return Image
    except Exception:  # pragma: no cover - Pillow é extra opcional
        return None


def _pixels(imagem):
    """Pixels da imagem, sem o aviso de depreciação do Pillow novo.

    ``get_flattened_data`` substitui ``getdata`` no Pillow recente; o do
    a-Shell pode ser antigo e só ter o nome velho.
    """
    metodo = getattr(imagem, "get_flattened_data", None) or imagem.getdata
    return metodo()


def assinatura_imagem(dados: bytes) -> Optional[tuple]:
    """(hash de 64 bits, cores 4x4) da imagem; None sem Pillow ou imagem ruim."""
    Image = _pillow()
    if Image is None or not dados:
        return None
    try:
        filtro = getattr(Image, "Resampling", Image).LANCZOS
        with Image.open(io.BytesIO(dados)) as original:
            rgb = original.convert("RGB")
            cinza = list(_pixels(rgb.convert("L").resize((9, 8), filtro)))
            cores = tuple(
                canal
                for pixel in _pixels(rgb.resize((4, 4), filtro))
                for canal in pixel
            )
    except Exception as exc:
        logger.debug("Imagem ilegível na prova de identidade: %s", exc)
        return None
    bits = 0
    for linha in range(8):
        for coluna in range(8):
            esquerda, direita = cinza[linha * 9 + coluna], cinza[linha * 9 + coluna + 1]
            bits = (bits << 1) | (1 if esquerda > direita else 0)
    return bits, cores


def mesma_arte(a: tuple, b: tuple) -> tuple[bool, int, float]:
    """(é a mesma arte?, bits diferentes de 64, diferença média de cor)."""
    distancia = bin(a[0] ^ b[0]).count("1")
    diferencas = [abs(x - y) for x, y in zip(a[1], b[1])]
    cor = sum(diferencas) / len(diferencas) if diferencas else 255.0
    igual = distancia <= IMAGEM_DISTANCIA_HASH_MAX and cor <= IMAGEM_DIFERENCA_COR_MAX
    return igual, distancia, cor


def url_pequena_qobuz(url: str) -> str:
    return re.sub(r"_(?:50|100|150|230|300|600|max|org)\.", f"_{_IMAGEM_LADO}.", url)


def url_pequena_apple(url: str) -> str:
    return re.sub(
        r"\d+x\d+(bb|cc|sr)", rf"{_IMAGEM_LADO}x{_IMAGEM_LADO}\1", url, count=1
    )


async def _baixar(client: Any, url: str, headers: Optional[dict]) -> Optional[bytes]:
    try:
        resposta = await client.get(
            url, headers=headers, timeout=8, follow_redirects=True
        )
    except Exception as exc:
        logger.debug("Falha ao baixar imagem da prova de identidade: %s", exc)
        return None
    if getattr(resposta, "status_code", None) != 200:
        return None
    conteudo = getattr(resposta, "content", b"") or b""
    if not conteudo or len(conteudo) > _IMAGEM_BYTES_MAX:
        return None
    return conteudo


async def _assinatura_de(
    client: Any, url: str, headers: Optional[dict]
) -> Optional[tuple]:
    if url in _cache_assinaturas:
        return _cache_assinaturas[url]
    dados = await _baixar(client, url, headers)
    if dados is None:
        return None
    assinatura = await asyncio.to_thread(assinatura_imagem, dados)
    if assinatura is not None:
        if len(_cache_assinaturas) >= _CACHE_MAX:
            _cache_assinaturas.pop(next(iter(_cache_assinaturas)))
        _cache_assinaturas[url] = assinatura
    return assinatura


async def comparar_imagens(
    client: Any,
    url_referencia: str,
    url_apple: str,
    headers: Optional[dict] = None,
) -> tuple[Optional[bool], str]:
    """A arte da Apple é a mesma da Qobuz?

    Devolve (True|False|None, detalhe). None = não deu para verificar (sem
    Pillow, sem rede, imagem ilegível): nesse caso a imagem não prova nada, mas
    também não veta.
    """
    if _pillow() is None:
        return None, "Pillow não instalado; imagem não verificada"
    ref = await _assinatura_de(client, url_pequena_qobuz(url_referencia), headers)
    apple = await _assinatura_de(client, url_pequena_apple(url_apple), headers)
    if ref is None or apple is None:
        return None, "imagem não pôde ser baixada/lida"
    igual, distancia, cor = mesma_arte(ref, apple)
    return igual, f"hash {distancia}/64 bits, cor {cor:.0f}"
