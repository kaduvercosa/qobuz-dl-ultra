"""COMMENT com categorias e endereço fixo: ponte para o ultra-core.

O registro único (categorias 01--08 e slots) vive no núcleo
compartilhado (``ultra_core.comentario``, PR #45 do ultra-core):
cabeçalho de categoria só no painel (na tag vão as linhas de sempre,
na ordem canônica, sem ``01 ORIGEM``), slot vazio colapsa (sem
placeholder) e nota do usuário mora sempre na categoria 08, no fim.

O pin atual é ``ultra-core>=0.10.4,<0.11`` (faixa 0.10 desde a 2.8.0) e o núcleo
publicado tem esse registro. Este módulo segue como **ponte com
reserva local mínima** por detecção de recurso: com o núcleo da
faixa ele delega tudo a ``ultra_core.comentario``; com núcleo
anterior fora da faixa, a reserva abaixo reproduz o mesmo contrato
só para os slots que este programa grava/lê -- os
chamadores (``metadata``, ``retro_tags``, ``lyrics_comment``,
``link_tags``, painel do ``inspect``) já falam só com esta ponte.

Contrato (igual ao do núcleo, todos os caminhos -- download, ``tags``
retroativo, ``--covers-only``, ``--tags-only``/links, ``lyrics``,
offline; ninguém anexa no fim à mão):

- troca no slot: valor novo explícito troca o endereço dele no lugar;
- sem valor novo, mantém o antigo: vazio/``None``/ausente nunca apaga
  (capa, letra e links Apple inclusive num re-download sem eles);
- duplicata de slot: com valor novo o novo vence; sem novo, a
  primeira ocorrência;
- legado reconhecido pelo slot (``Cover:`` -> 06.1, ``Álbum na Apple
  Music:`` -> 05.2, rótulos EN ``Track/Album/Artist`` -> 04, MP3
  antigo de linha única por ``" | "``, primeiro trecho sem rótulo
  ``Qobuz`` -> 01.1), com o texto antigo preservado até a parte ser
  reescrita (aí sai o rótulo canônico);
- só reordenar não é diff por slot (``comparar_comentarios``), mas o
  modo retroativo ``tags`` **força** a ordem canônica mesmo quando a
  única mudança é reordenar (decisão de Eduardo, 2026-12-23):
  ``precisa_canonicalizar_comentario``/``forcar_ordem_canonica_comentario``
  são a decisão e a forma dessa regravação, e a segunda execução, já
  canônica, não muda nada;
- fragmento (só capa/letra) é lido por slot e o próximo caminho
  completo preenche os slots que faltam no lugar certo;
- álbum Apple novo sem faixa Apple nova derruba a faixa antiga (ela
  apontaria para o álbum errado);
- nota nova explícita soma às antigas, sem duplicar; omitir nota
  nunca apaga nota.

Este módulo é puro (só stdlib): roda no a-Shell e em Python
3.10--3.15.
"""

from __future__ import annotations

import importlib
import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

__all__ = [
    "CATEGORIAS_COMENTARIO",
    "CHAVES_SLOTS_COMENTARIO",
    "USANDO_NUCLEO",
    "agrupar_comentario",
    "analisar_comentario",
    "atualizar_comentario",
    "cabecalho_da_categoria",
    "categoria_do_slot",
    "chave_do_rotulo",
    "comentarios_equivalentes",
    "comparar_comentarios",
    "forcar_ordem_canonica_comentario",
    "largura_rotulo_comentario",
    "linhas_mescladas_comentario",
    "mesclar_comentario",
    "montar_comentario",
    "ordenar_comentario",
    "precisa_canonicalizar_comentario",
    "rotulo_do_slot",
    "valor_do_slot_comentario",
]

# (endereço, chave da categoria, título do painel, slots na ordem)
# -- o mesmo registro do núcleo; aqui só como dado para o painel e
# para a reserva, sem redefinir a ordem em outro lugar do programa.
CATEGORIAS_COMENTARIO: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    ("01", "origem", "ORIGEM", ("fonte",)),
    ("02", "qualidade", "QUALIDADE", ("qualidade", "maximo_servico", "hi_res")),
    ("03", "faixa", "FAIXA", ("duracao", "tipo", "lancamento", "trk_id")),
    (
        "04",
        "links_servico",
        "LINKS DO SERVIÇO",
        ("faixa_servico", "album_servico", "artista_servico"),
    ),
    ("05", "links_externos", "LINKS EXTERNOS", ("faixa_apple", "album_apple")),
    ("06", "capa", "CAPA", ("capa_embutida", "capa")),
    ("07", "letra", "LETRA", ("letra",)),
    ("08", "notas", "NOTAS", ("notas",)),
)

CHAVES_SLOTS_COMENTARIO: tuple[str, ...] = tuple(
    slot
    for _endereco, _chave, _titulo, slots in CATEGORIAS_COMENTARIO
    for slot in slots
)

_CATEGORIA_DO_SLOT = {
    slot: (endereco, chave, titulo)
    for endereco, chave, titulo, slots in CATEGORIAS_COMENTARIO
    for slot in slots
}
_ORDEM_SLOT = {slot: indice for indice, slot in enumerate(CHAVES_SLOTS_COMENTARIO)}


ROTULOS_SLOTS_COMENTARIO = {
    "fonte": "Fonte",
    "qualidade": "Qualidade",
    "maximo_servico": "Máx. no Qobuz",
    "hi_res": "Hi-res",
    "duracao": "Duração",
    "tipo": "Tipo",
    "lancamento": "Lançamento",
    "trk_id": "Trk ID",
    "faixa_servico": "Faixa Qobuz",
    "album_servico": "Álbum Qobuz",
    "artista_servico": "Artista Qobuz",
    "faixa_apple": "Faixa Apple Music",
    "album_apple": "Álbum Apple Music",
    "capa_embutida": "Capa embutida",
    "capa": "Capa",
    "letra": "Letra",
    "notas": "Nota",
}


def rotulo_do_slot(slot: str, servico: str | None = None) -> str:
    """Rótulo canônico do slot (diff/painel), com o serviço trocado."""
    rotulo = ROTULOS_SLOTS_COMENTARIO.get(slot, slot)
    if servico and servico != "Qobuz":
        rotulo = rotulo.replace("Qobuz", servico)
    return rotulo


def categoria_do_slot(slot: str) -> tuple[str, str, str]:
    """(endereço, chave, título) da categoria do slot."""
    return _CATEGORIA_DO_SLOT[slot]


def cabecalho_da_categoria(slot: str) -> str:
    """``"04 LINKS DO SERVIÇO"`` -- cabeçalho só do painel, nunca da tag."""
    endereco, _chave, titulo = _CATEGORIA_DO_SLOT[slot]
    return f"{endereco} {titulo}"


try:  # núcleo com o registro único: delega se ele preservar o legado
    _nucleo: Any = importlib.import_module("ultra_core.comentario")
except ImportError:  # núcleo sem o registro: reserva local abaixo
    _nucleo = None


def _nucleo_preserva_legado(modulo: Any) -> bool:
    """Sonda: o núcleo 0.10.0 perde nota após campo legado (devin PR #97).

    A reserva local já trata os legados (nota após Cover, cabeçalho
    sem rótulos, link com tabulações/sem espaço); delegar a um núcleo
    que os perde apagaria nota do usuário na regravada. Só delega
    quando a sonda passa -- núcleo corrigido volta a assumir sozinho.
    """
    try:
        forcado = modulo.forcar_ordem_canonica_comentario(
            "Qobuz | 24b/96kHz | Estéreo | Trk ID: 1"
        )
    except Exception:  # noqa: BLE001 -- sonda: qualquer falha = reserva
        return False
    texto = str(forcado)
    return "Fonte: Qobuz" in texto and "Qualidade: 24b/96kHz / Estéreo" in texto


if _nucleo is not None and not _nucleo_preserva_legado(_nucleo):
    _nucleo = None

USANDO_NUCLEO = _nucleo is not None


# ---------------------------------------------------------------------------
# Reserva local (ultra-core publicado, sem o registro): mesmo contrato,
# só os slots deste programa. Aposenta quando o núcleo novo publicar.
# ---------------------------------------------------------------------------
_ROTULOS_SLOT = {
    "fonte": "Fonte",
    "qualidade": "Qualidade",
    "maximo_servico": "Máx. no {servico}",
    "hi_res": "Hi-res",
    "duracao": "Duração",
    "tipo": "Tipo",
    "lancamento": "Lançamento",
    "trk_id": "Trk ID",
    "faixa_servico": "Faixa {servico}",
    "album_servico": "Álbum {servico}",
    "artista_servico": "Artista {servico}",
    "faixa_apple": "Faixa Apple Music",
    "album_apple": "Álbum Apple Music",
    "capa_embutida": "Capa embutida",
    "capa": "Capa",
    "letra": "Letra",
    "notas": "",
}

_SERVICOS_CONHECIDOS = {
    "qobuz": "Qobuz",
    "tidal": "Tidal",
    "amazon music": "Amazon Music",
    "amazon": "Amazon Music",
    "deezer": "Deezer",
}


@dataclass(frozen=True)
class _LinhaReserva:
    """Uma linha classificada (mesmos atributos da linha do núcleo)."""

    slot: str
    categoria: str
    endereco: str
    rotulo: str
    valor: str
    texto: str
    indice: int = 0
    servico_detectado: str = ""

    @property
    def tecnica(self) -> bool:
        return self.slot != "notas"


@dataclass(frozen=True)
class _GrupoReserva:
    """Uma categoria presente, com as linhas dela (painel)."""

    cabecalho: str
    linhas: tuple[_LinhaReserva, ...]


@dataclass(frozen=True)
class _DiferencaReserva:
    """Um slot que mudou (comparação por valor, não por posição)."""

    slot: str
    endereco: str
    antigo: str | None
    novo: str | None


def _endereco_slot(slot: str) -> str:
    endereco, _chave, _titulo = _CATEGORIA_DO_SLOT[slot]
    if slot == "notas":
        return endereco
    slots = next(s for e, _c, _t, s in CATEGORIAS_COMENTARIO if e == endereco)
    return f"{endereco}.{slots.index(slot) + 1}"


def _rotulo_canonico(slot: str, servico: str | None = None) -> str:
    modelo = _ROTULOS_SLOT[slot]
    if "{servico}" not in modelo:
        return modelo
    nome = str(servico or "").strip()
    if nome:
        return modelo.replace("{servico}", nome)
    return re.sub(r"\s+(?:no\s+)?\{servico\}", "", modelo).strip()


def _normalizar_rotulo(rotulo: str) -> str:
    texto = unicodedata.normalize("NFKD", str(rotulo or ""))
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return " ".join(texto.casefold().split()).strip(" :")


_ROTULOS_EXATOS = {
    "fonte": "fonte",
    "source": "fonte",
    "qualidade": "qualidade",
    "quality": "qualidade",
    "max": "maximo_servico",
    "max.": "maximo_servico",
    "maximo": "maximo_servico",
    "hi-res": "hi_res",
    "hi res": "hi_res",
    "hires": "hi_res",
    "hi-resolution": "hi_res",
    "duracao": "duracao",
    "duration": "duracao",
    "tipo": "tipo",
    "type": "tipo",
    "lancamento": "lancamento",
    "data de lancamento": "lancamento",
    "release": "lancamento",
    "release date": "lancamento",
    "trk id": "trk_id",
    "track id": "trk_id",
    "faixa apple music": "faixa_apple",
    "faixa na apple music": "faixa_apple",
    "track apple music": "faixa_apple",
    "track on apple music": "faixa_apple",
    "apple music track": "faixa_apple",
    "album apple music": "album_apple",
    "album na apple music": "album_apple",
    "album on apple music": "album_apple",
    "apple music album": "album_apple",
    "capa embutida": "capa_embutida",
    "capa incorporada": "capa_embutida",
    "embedded cover": "capa_embutida",
    "cover": "capa_embutida",  # legado do --covers-only (06.1)
    "capa": "capa",
    "fonte da capa": "capa",
    "cover source": "capa",
    "letra": "letra",
    "lyrics": "letra",
    "lyric": "letra",
}

# Rótulo legível do painel ("Faixa no Qobuz") -> slot: só para
# classificar partes já destrinchadas na exibição.
_ROTULOS_PAINEL = {
    "faixa no qobuz": "faixa_servico",
    "album no qobuz": "album_servico",
    "artista no qobuz": "artista_servico",
    "faixa na apple music": "faixa_apple",
    "album na apple music": "album_apple",
}

_PREFIXOS_SERVICO = (
    ("max. no ", "maximo_servico", 2),
    ("max no ", "maximo_servico", 2),
    ("maximo no ", "maximo_servico", 2),
    ("maximum on ", "maximo_servico", 2),
    ("maximum in ", "maximo_servico", 2),
    ("faixa ", "faixa_servico", 1),
    ("album ", "album_servico", 1),
    ("artista ", "artista_servico", 1),
    ("track ", "faixa_servico", 1),
    ("artist ", "artista_servico", 1),
)

_ROTULOS_LINK_PELADOS = {
    "faixa": "faixa_servico",
    "track": "faixa_servico",
    "album": "album_servico",
    "artista": "artista_servico",
    "artist": "artista_servico",
}


def _classificar_rotulo(rotulo: str, valor: str = "") -> tuple[str, str]:
    """(slot, serviço detectado); ``notas`` se desconhecido.

    Nota com rótulo parecido ("Faixa bônus: https://...") não é
    link: slot de link exige serviço conhecido no sufixo -- URL no
    valor não basta, senão a nota ocupava o slot do link oficial e
    sumia na deduplicação. "Máx. no volume: alto" idem (serviço
    conhecido ou valor com cara de qualidade).
    """
    normalizado = _normalizar_rotulo(rotulo)
    if not normalizado or normalizado in ("http", "https"):
        return "notas", ""
    exato = _ROTULOS_EXATOS.get(normalizado)
    if exato:
        return exato, ""
    for prefixo, slot, palavras in _PREFIXOS_SERVICO:
        if normalizado.startswith(prefixo) and len(normalizado) > len(prefixo):
            sufixo = " ".join(str(rotulo).split()[palavras:]).strip()
            if _normalizar_rotulo(sufixo).split(" ")[0] in ("na", "no", "on", "in"):
                return "notas", ""
            servico_conhecido = _normalizar_rotulo(sufixo) in _SERVICOS_CONHECIDOS
            if slot == "maximo_servico":
                qualidade = any(
                    marca in _normalizar_rotulo(valor)
                    for marca in ("flac", "mp3", "aac", "khz", "kbps", "-bit", "bit /")
                )
                if not (servico_conhecido or qualidade):
                    return "notas", ""
            elif not servico_conhecido:
                return "notas", ""
            return slot, sufixo
    pelado = _ROTULOS_LINK_PELADOS.get(normalizado)
    if pelado and str(valor).strip().startswith(("http://", "https://")):
        return pelado, ""
    return "notas", ""


_ROTULOS_LEGADO = (
    r"(?:Fonte|Source|Qualidade|Quality|M[áa]x\.?\s+no\s+[^:|/]{1,24}?|"
    r"Hi-?res|Dura[çc][ãa]o|Duration|Tipo|Type|Lan[çc]amento|Release|"
    r"Trk ID|Track ID|Faixa\s+[^:|/]{1,30}?|[ÁA]lbum\s+[^:|/]{1,30}?|"
    r"Artista\s+[^:|/]{1,30}?|Track\s+[^:|/]{1,30}?|Album\s+[^:|/]{1,30}?|"
    r"Artist\s+[^:|/]{1,30}?|Capa(?:\s+embutida)?|Cover(?:\s+source)?|"
    r"Letra|Lyrics)"
)
_RE_CORTE_LEGADO = re.compile(rf"\s+\|\s+(?={_ROTULOS_LEGADO}:)", re.IGNORECASE)
# Rótulo canônico também sem espaço após os dois-pontos
# ("Faixa Qobuz:https://..."), como o núcleo publicado reconhece.
_RE_LINHA_ROTULADA = re.compile(r"^([^:/|]{1,48}?):(?:\s*(.*))?$", re.DOTALL)
_RE_NOTA_APOS_LINK = re.compile(
    r"^([^:/|]{1,48}?):\s*(https?://\S+)\s+\|\s+(.+)$", re.DOTALL
)
_RE_NOTA_APOS_CAMPO = re.compile(
    r"^([^:/|]{1,48}?):\s*([^|]+?)\s+\|\s+(.+)$", re.DOTALL
)
# Descrição de capa fechada + nota: legado "Cover: 10 KiB (Req: org,
# Org: YES) | nota" e moderno "Capa embutida: 1 MiB | Original |
# Solicitada: org | nota" -- os pipes internos da descrição ficam.
_RE_NOTA_APOS_CAPA = re.compile(
    r"^((?:Cover:\s*[^|]+?\(Req:[^)]*\))"
    r"|(?:Capa embutida:\s*[^|]+?\|\s*(?:Original|Redimensionada)"
    r"\s*\|\s*Solicitada:\s*[^|]+?))\s+\|\s+(.+)$",
    re.DOTALL,
)


def _valores_entrada(comentario: Any) -> list[str]:
    if comentario is None:
        return []
    if isinstance(comentario, bytes):
        return [comentario.decode("utf-8", "replace")]
    if isinstance(comentario, str):
        return [comentario]
    if isinstance(comentario, Iterable):
        return [str(v) for v in comentario if v is not None]
    return [str(comentario)]


def _linha_tecnica_legada(linha: str, *, primeira: bool = False) -> bool:
    """Linha que é sequência técnica legada, não nota em texto livre.

    Começa com rótulo técnico conhecido, ou com serviço conhecido
    sem rótulo na posição inicial ("Qobuz | Faixa Qobuz: <URL>") ou
    com estrutura de cabeçalho legado (serviço seguido de
    qualidade/canais: "Qobuz | 24b/96kHz | ...") ou seguido de link
    do mesmo serviço com URL ("Qobuz | Faixa Qobuz: <URL>"). Serviço
    solto depois de campos modernos, sem essa estrutura ("Qobuz\\t|\\tTipo:
    trilha" como nota), não basta: nota que começa em texto livre
    ("Favorita | Tipo: trilha") também não é partida no ``" | "`` --
    o trecho após a barra é parte da nota, não duplicata de slot a
    descartar.
    """
    partes = [
        parte.strip() for parte in re.split(r"(?<=\s)\|(?=\s)", linha) if parte.strip()
    ]
    primeiro = partes[0] if partes else ""
    if _normalizar_rotulo(primeiro) in _SERVICOS_CONHECIDOS:
        if primeira:
            return True
        if len(partes) <= 1:
            return False
        if _RE_QUALIDADE_LEGADA.match(partes[1]) or (
            _normalizar_rotulo(partes[1]) in _CANAIS_LEGADOS
        ):
            return True
        # "Qobuz | Faixa Qobuz: <URL>" depois de outro campo (valores
        # de COMMENT reunidos no offline): link do mesmo serviço com
        # URL é campo técnico; "Qobuz | Tipo: trilha" continua nota.
        casamento_link = _RE_LINHA_ROTULADA.match(partes[1])
        if not casamento_link:
            return False
        rotulo_link = casamento_link.group(1).strip()
        valor_link = (casamento_link.group(2) or "").strip()
        chave_link, servico_link = _classificar_rotulo(rotulo_link, valor_link)
        return (
            chave_link
            in (
                "faixa_servico",
                "album_servico",
                "artista_servico",
                "faixa_apple",
                "album_apple",
            )
            # URL inteira, sem texto depois: "Faixa Qobuz: <URL>
            # (ouvir depois)" é nota comentada, não campo técnico --
            # classificá-la apagaria URL e texto na deduplicação.
            and re.fullmatch(r"https?://\S+", valor_link) is not None
            and _normalizar_rotulo(servico_link) == _normalizar_rotulo(primeiro)
        )
    casamento = _RE_LINHA_ROTULADA.match(primeiro)
    if not casamento:
        return False
    rotulo = casamento.group(1).strip()
    if len(rotulo.split()) > 6:
        return False
    chave, _servico = _classificar_rotulo(rotulo, (casamento.group(2) or "").strip())
    return chave != "notas"


def _segmentos_de_valor(texto: str, *, cabecalho_legado: bool = False) -> list[str]:
    """Trechos de UM valor: linhas e o legado ``" | "`` entre campos.

    O ``" | "`` só parte diante de rótulo técnico conhecido; em
    COMMENT multilinha, só em linha técnica legada (legado com nota
    em outra linha: o link da linha antiga continua link, e nota em
    texto livre não é partida); "Capa embutida: Apple | 3000x3000"
    é valor, não campo novo.

    ``cabecalho_legado`` só na posição inicial do COMMENT: o
    cabeçalho sem rótulos ("Qobuz | 24b/96kHz | Estéreo") vira os
    campos canônicos que ele é (01 Fonte, 02 Qualidade com canais),
    senão a normalização o jogava inteiro para as notas (08) e o
    inspect deixava de separar fonte/qualidade/canais depois da
    regravação. A mesma sequência depois de campos modernos, ou
    extraída como nota, é nota do usuário e fica como está --
    expandi-la a descartaria como duplicata de slot.
    """
    linhas = [
        linha.strip()
        for linha in texto.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    ]
    linhas = [linha for linha in linhas if linha]
    if len(linhas) <= 1:
        trechos = _RE_CORTE_LEGADO.split(linhas[0]) if linhas else []
    else:
        trechos = [
            trecho
            for indice, linha in enumerate(linhas)
            for trecho in (
                _RE_CORTE_LEGADO.split(linha)
                if _linha_tecnica_legada(linha, primeira=indice == 0)
                else [linha]
            )
        ]
    segmentos: list[str] = []
    for trecho in trechos:
        segmentos.extend(_partir_nota_apos_campo(trecho.strip()))
    if cabecalho_legado and segmentos:
        segmentos = [
            *_partir_cabecalho_legado(segmentos[0]),
            *segmentos[1:],
        ]
    return [segmento for segmento in segmentos if segmento]


_RE_QUALIDADE_LEGADA = re.compile(r"^\d+b/[\d.,]+kHz$")
_CANAIS_LEGADOS = {"mono", "estereo", "4.0", "5.1", "7.1"}


def _partir_cabecalho_legado(segmento: str) -> list[str]:
    # Lookaround sem consumir os espaços: campo vazio entre barras
    # ("Qobuz |  | 24b/96kHz") é descartado pelo filtro, sem a barra
    # restante grudar no trecho seguinte e rejeitar o cabeçalho.
    partes = [
        parte.strip()
        for parte in re.split(r"(?<=\s)\|(?=\s)", segmento)
        if parte.strip()
    ]
    if len(partes) < 2 or ":" in partes[0]:
        return [segmento]
    if _normalizar_rotulo(partes[0]) not in _SERVICOS_CONHECIDOS:
        return [segmento]
    if not all(
        _RE_QUALIDADE_LEGADA.match(parte)
        or _normalizar_rotulo(parte) in _CANAIS_LEGADOS
        for parte in partes[1:]
    ):
        return [segmento]
    servico = _SERVICOS_CONHECIDOS[_normalizar_rotulo(partes[0])]
    return [
        f"Fonte: {servico}",
        f"Qualidade: {' / '.join(partes[1:])}",
    ]


def _partir_nota_apos_campo(trecho: str) -> list[str]:
    """``Faixa Qobuz: https://... | Nota: x`` -> link + nota separada.

    A URL fecha o campo de link; o resto é trecho próprio. O mesmo
    vale para a linha de letra (o valor dela nunca contém ``|``) e
    para a fonte de serviço conhecido: "Letra: X | minha nota" é
    letra + nota, nunca nota engolida pelo valor. Pipe em valor
    comum ("Capa: Apple | 3000x3000") não parte nada.
    """
    casamento = _RE_NOTA_APOS_LINK.match(trecho)
    if casamento:
        rotulo, url, resto = (
            casamento.group(1).strip(),
            casamento.group(2),
            casamento.group(3).strip(),
        )
        chave, _servico = _classificar_rotulo(rotulo, url)
        if chave in (
            "faixa_servico",
            "album_servico",
            "artista_servico",
            "faixa_apple",
            "album_apple",
        ):
            return [f"{rotulo}: {url}", *_segmentos_de_valor(resto)]
        return [trecho]
    capa = _RE_NOTA_APOS_CAPA.match(trecho)
    if capa:
        return [capa.group(1).strip(), *_segmentos_de_valor(capa.group(2).strip())]
    casamento = _RE_NOTA_APOS_CAMPO.match(trecho)
    if not casamento:
        return [trecho]
    rotulo, valor, resto = (
        casamento.group(1).strip(),
        casamento.group(2).strip(),
        casamento.group(3).strip(),
    )
    chave, _servico = _classificar_rotulo(rotulo, valor)
    # Slots cujo valor nunca contém "|": o resto é nota do usuário
    # (legado "Trk ID: 1 | Minha nota" não engole a nota no valor).
    if chave in (
        "letra",
        "qualidade",
        "maximo_servico",
        "hi_res",
        "duracao",
        "tipo",
        "lancamento",
        "trk_id",
    ) or (chave == "fonte" and _normalizar_rotulo(valor) in _SERVICOS_CONHECIDOS):
        return [f"{rotulo}: {valor}", *_segmentos_de_valor(resto)]
    return [trecho]


def _linha_de_segmento(
    segmento: str, indice: int, *, primeiro: bool = False
) -> _LinhaReserva:
    # Nome de serviço solto só é fonte no PRIMEIRO trecho (o legado
    # "Qobuz | Trk ID: 1"); depois de outro campo é nota do usuário.
    servico_solto = _SERVICOS_CONHECIDOS.get(_normalizar_rotulo(segmento))
    if primeiro and servico_solto and ":" not in segmento:
        return _LinhaReserva(
            slot="fonte",
            categoria="origem",
            endereco="01.1",
            rotulo="",
            valor=segmento,
            texto=segmento,
            indice=indice,
            servico_detectado=servico_solto,
        )
    casamento = _RE_LINHA_ROTULADA.match(segmento)
    rotulo = casamento.group(1).strip() if casamento else ""
    if casamento and len(rotulo.split()) <= 6:
        valor = (casamento.group(2) or "").strip()
        chave, servico = _classificar_rotulo(rotulo, valor)
        if chave != "notas":
            return _LinhaReserva(
                slot=chave,
                categoria=_CATEGORIA_DO_SLOT[chave][1],
                endereco=_endereco_slot(chave),
                rotulo=rotulo,
                valor=valor,
                texto=segmento,
                indice=indice,
                servico_detectado=servico,
            )
        return _LinhaReserva(
            slot="notas",
            categoria="notas",
            endereco="08",
            rotulo=rotulo,
            valor=valor,
            texto=segmento,
            indice=indice,
        )
    return _LinhaReserva(
        slot="notas",
        categoria="notas",
        endereco="08",
        rotulo="",
        valor=segmento,
        texto=segmento,
        indice=indice,
    )


def _reserva_analisar(comentario: Any) -> list[_LinhaReserva]:
    linhas: list[_LinhaReserva] = []
    for valor in _valores_entrada(comentario):
        segmentos = _segmentos_de_valor(valor, cabecalho_legado=not linhas)
        for indice_segmento, segmento in enumerate(segmentos):
            # Serviço solto é fonte no primeiro trecho do COMMENT ou
            # no início de um valor independente legado de linha
            # única por " | " (multi-valor); depois de outro campo,
            # ou abrindo nota multilinha, é nota.
            legado_pipe = "\n" not in valor.strip() and " | " in valor
            primeiro = not linhas or (
                indice_segmento == 0 and len(segmentos) > 1 and legado_pipe
            )
            linhas.append(_linha_de_segmento(segmento, len(linhas), primeiro=primeiro))
    return linhas


def _primeiras_por_slot(
    linhas: Iterable[_LinhaReserva],
) -> dict[str, _LinhaReserva]:
    primeiras: dict[str, _LinhaReserva] = {}
    for linha in linhas:
        if linha.tecnica and linha.valor and linha.slot not in primeiras:
            primeiras[linha.slot] = linha
    return primeiras


def _notas_de(linhas: Iterable[_LinhaReserva]) -> list[str]:
    return [linha.texto for linha in linhas if not linha.tecnica]


def _servico_detectado(
    servico: str | None,
    *conjuntos: Iterable[_LinhaReserva],
    valores: Mapping[str, str] | None = None,
) -> str | None:
    if servico and str(servico).strip():
        return str(servico).strip()
    if valores:
        fonte = _SERVICOS_CONHECIDOS.get(_normalizar_rotulo(valores.get("fonte", "")))
        if fonte:
            return fonte
    for linhas in conjuntos:
        for linha in linhas:
            if linha.servico_detectado:
                return linha.servico_detectado
            if linha.slot == "fonte":
                conhecido = _SERVICOS_CONHECIDOS.get(_normalizar_rotulo(linha.valor))
                if conhecido:
                    return conhecido
    return None


def _reserva_valor_do_slot(comentario: Any, slot: str) -> str | None:
    if slot not in _CATEGORIA_DO_SLOT:
        raise ValueError(
            f"slot de COMMENT desconhecido: {slot!r} "
            f"(válidos: {', '.join(CHAVES_SLOTS_COMENTARIO)})"
        )
    if slot == "notas":
        notas = _notas_de(_reserva_analisar(comentario))
        return "\n".join(notas) if notas else None
    linha = _primeiras_por_slot(_reserva_analisar(comentario)).get(slot)
    return linha.valor if linha else None


def _reserva_linhas_ordenadas(comentario: Any) -> list[str]:
    linhas = _reserva_analisar(comentario)
    primeiras = _primeiras_por_slot(linhas)
    ordenadas = [
        primeiras[chave].texto
        for chave in CHAVES_SLOTS_COMENTARIO
        if chave in primeiras
    ]
    return [*ordenadas, *_notas_de(linhas)]


def _reserva_ordenar(comentario: Any) -> str:
    linhas = _reserva_linhas_ordenadas(comentario)
    valores = _valores_entrada(comentario)
    # Com nota do usuário, o separador legado reuniria nota e campo
    # técnico numa forma que a releitura não separa: uma linha por item.
    tem_nota = any(not linha.tecnica for linha in _reserva_analisar(comentario))
    if (
        not tem_nota
        and len(valores) == 1
        and "\n" not in valores[0]
        and " | " in valores[0]
    ):
        return " | ".join(linhas)
    return "\n".join(linhas)


def _reserva_agrupar(comentario: Any) -> list[_GrupoReserva]:
    linhas = [
        linha
        for linha in _reserva_analisar(comentario)
        if not linha.tecnica or linha.valor
    ]
    linhas.sort(key=lambda linha: (_ORDEM_SLOT[linha.slot], linha.indice))
    grupos: list[_GrupoReserva] = []
    for endereco, _chave, titulo, slots in CATEGORIAS_COMENTARIO:
        do_grupo = tuple(linha for linha in linhas if linha.slot in slots)
        if do_grupo:
            grupos.append(
                _GrupoReserva(cabecalho=f"{endereco} {titulo}", linhas=do_grupo)
            )
    return grupos


def _limpar_valor(slot: str, valor: Any) -> str:
    """Valor puro do slot: tira o rótulo se ele já veio na linha."""
    if valor is None:
        return ""
    texto = " ".join(str(valor).splitlines()).strip()
    if not texto:
        return ""
    linha = _linha_de_segmento(texto, 0)
    if linha.slot == slot and linha.rotulo:
        return linha.valor
    return texto


def _notas_explicitas(bruto: Any) -> list[str]:
    if bruto is None:
        return []
    if isinstance(bruto, str):
        return [linha.strip() for linha in bruto.splitlines() if linha.strip()]
    return [str(nota).strip() for nota in bruto if str(nota).strip()]


def _valores_explicitos(
    novo: Any,
) -> tuple[dict[str, str], list[str], list[_LinhaReserva]]:
    if novo is None:
        return {}, [], []
    if isinstance(novo, Mapping):
        desconhecidas = [
            str(chave) for chave in novo if str(chave) not in _CATEGORIA_DO_SLOT
        ]
        if desconhecidas:
            raise ValueError(
                f"slot(s) de COMMENT desconhecido(s): {', '.join(desconhecidas)} "
                f"(válidos: {', '.join(CHAVES_SLOTS_COMENTARIO)})"
            )
        valores: dict[str, str] = {}
        for chave, bruto in novo.items():
            if str(chave) == "notas":
                continue
            valor = _limpar_valor(str(chave), bruto)
            if valor:
                valores[str(chave)] = valor
        return valores, _notas_explicitas(novo.get("notas")), []
    linhas = _reserva_analisar(novo)
    valores = {
        chave: linha.valor for chave, linha in _primeiras_por_slot(linhas).items()
    }
    return valores, _notas_de(linhas), linhas


def _reserva_montar(
    valores: Any = None, *, servico: str | None = None, notas: Any = ()
) -> str:
    explicitos, notas_novas, linhas = _valores_explicitos(valores)
    nome = _servico_detectado(servico, linhas, valores=explicitos)
    saida = [
        f"{_rotulo_canonico(chave, nome)}: {explicitos[chave]}"
        for chave in CHAVES_SLOTS_COMENTARIO
        if chave in explicitos
    ]
    return "\n".join([*saida, *notas_novas, *_notas_explicitas(notas)])


def _reserva_linhas_mescladas(
    antigo: Any, novo: Any = None, *, servico: str | None = None
) -> list[str]:
    linhas_antigas = _reserva_analisar(antigo)
    antigas = _primeiras_por_slot(linhas_antigas)
    explicitos, notas_novas, linhas_novas = _valores_explicitos(novo)
    nome = _servico_detectado(servico, linhas_novas, linhas_antigas, valores=explicitos)
    # Álbum Apple trocou e não veio faixa Apple nova: a faixa antiga
    # apontaria para o álbum errado, sai junto.
    album_novo = explicitos.get("album_apple")
    if (
        album_novo
        and "faixa_apple" not in explicitos
        and "album_apple" in antigas
        and antigas["album_apple"].valor != album_novo
    ):
        antigas.pop("faixa_apple", None)
    saida: list[str] = []
    for chave in CHAVES_SLOTS_COMENTARIO:
        if chave in explicitos:
            saida.append(f"{_rotulo_canonico(chave, nome)}: {explicitos[chave]}")
        elif chave in antigas:
            saida.append(antigas[chave].texto)
    notas = _notas_de(linhas_antigas)
    for nota in notas_novas:
        if nota not in notas:
            notas.append(nota)
    return [*saida, *notas]


def _reserva_mesclar(
    antigo: Any, novo: Any = None, *, servico: str | None = None
) -> str:
    return "\n".join(_reserva_linhas_mescladas(antigo, novo, servico=servico))


def _mapa_comparacao(comentario: Any) -> tuple[dict[str, str], tuple[str, ...]]:
    linhas = _reserva_analisar(comentario)
    valores = {
        chave: linha.valor for chave, linha in _primeiras_por_slot(linhas).items()
    }
    return valores, tuple(_notas_de(linhas))


def _reserva_comparar(antigo: Any, novo: Any) -> tuple[_DiferencaReserva, ...]:
    valores_antigos, notas_antigas = _mapa_comparacao(antigo)
    valores_novos, notas_novas = _mapa_comparacao(novo)
    diferencas: list[_DiferencaReserva] = []
    for chave in CHAVES_SLOTS_COMENTARIO:
        if chave == "notas":
            continue
        antes, depois = valores_antigos.get(chave), valores_novos.get(chave)
        if antes != depois:
            diferencas.append(
                _DiferencaReserva(
                    slot=chave,
                    endereco=_endereco_slot(chave),
                    antigo=antes,
                    novo=depois,
                )
            )
    if notas_antigas != notas_novas:
        diferencas.append(
            _DiferencaReserva(
                slot="notas",
                endereco="08",
                antigo="\n".join(notas_antigas) if notas_antigas else None,
                novo="\n".join(notas_novas) if notas_novas else None,
            )
        )
    return tuple(diferencas)


def _texto_atual_normalizado(comentario: Any) -> str:
    """Texto gravado para comparar com a forma canônica forçada.

    No ramo que mantém o formato legado ``" | "`` (valor único, sem
    nota), normaliza pelos trechos reconhecidos -- pipe dentro de
    valor comum é valor e fica como está, senão a decisão sinalizava
    mudança para sempre. Fora dele, preserva as linhas físicas: nota
    separada por pipe na mesma linha difere da forma canônica e
    dispara a primeira gravação do ``tags``; depois, não dispara mais.
    """
    linhas = _reserva_analisar(comentario)
    valores = _valores_entrada(comentario)
    tem_nota = any(not linha.tecnica for linha in linhas)
    if (
        not tem_nota
        and len(valores) == 1
        and "\n" not in valores[0]
        and " | " in valores[0]
    ):
        return " | ".join(linha.texto for linha in linhas)
    fisicas: list[str] = []
    for valor in valores:
        fisicas.extend(
            linha.strip()
            for linha in valor.replace("\r\n", "\n").replace("\r", "\n").split("\n")
            if linha.strip()
        )
    return "\n".join(fisicas)


def _reserva_precisa_canonicalizar(comentario: Any) -> bool:
    return _reserva_ordenar(comentario) != _texto_atual_normalizado(comentario)


def _reserva_largura_rotulo(servico: str | None = None) -> int:
    candidatos = [servico] if servico else ["Qobuz", "Tidal"]
    return max(
        len(_rotulo_canonico(slot, nome))
        for nome in candidatos
        for slot in CHAVES_SLOTS_COMENTARIO
        if slot != "notas"
    )


# ---------------------------------------------------------------------------
# API pública da ponte: núcleo novo quando presente, reserva senão.
# ---------------------------------------------------------------------------
def analisar_comentario(comentario: Any) -> list[Any]:
    """Linhas classificadas, na ordem gravada (com duplicatas)."""
    if _nucleo is not None:
        return list(_nucleo.analisar_comentario(comentario))
    return list(_reserva_analisar(comentario))


def agrupar_comentario(comentario: Any) -> list[Any]:
    """Categorias presentes, em ordem (cabeçalho só do painel)."""
    if _nucleo is not None:
        return list(_nucleo.agrupar_comentario(comentario))
    return list(_reserva_agrupar(comentario))


def montar_comentario(
    valores: Any = None, *, servico: str | None = None, notas: Any = ()
) -> str:
    """COMMENT montado do zero, uma linha por item, ordem canônica."""
    if _nucleo is not None:
        return str(_nucleo.montar_comentario(valores, servico=servico, notas=notas))
    return _reserva_montar(valores, servico=servico, notas=notas)


def _normalizar_legado_pipe(antigo: Any) -> Any:
    """Legado de linha única -> linhas, sem engolir nota após campo.

    O registro do núcleo parte o ``" | "`` só diante de rótulo
    técnico; nota depois de ``Trk ID: 1 |`` ficaria dentro do valor
    e sumiria na troca do slot. Aqui os trechos já vêm separados
    (nota própria) antes de delegar; o resultado da mescla é
    multilinha de qualquer forma.
    """
    if isinstance(antigo, str) and "\n" not in antigo and " | " in antigo:
        segmentos = _segmentos_de_valor(antigo, cabecalho_legado=True)
        if len(segmentos) > 1:
            return "\n".join(segmentos)
    return antigo


def linhas_mescladas_comentario(
    antigo: Any, novo: Any = None, *, servico: str | None = None
) -> list[str]:
    """Mescla ``novo`` sobre ``antigo`` slot a slot; devolve as linhas."""
    if _nucleo is not None:
        antigo = _normalizar_legado_pipe(antigo)
        return list(_nucleo.linhas_mescladas_comentario(antigo, novo, servico=servico))
    return _reserva_linhas_mescladas(antigo, novo, servico=servico)


def mesclar_comentario(
    antigo: Any, novo: Any = None, *, servico: str | None = None
) -> str:
    """COMMENT final: ``novo`` mesclado sobre ``antigo``, ordem canônica."""
    if _nucleo is not None:
        antigo = _normalizar_legado_pipe(antigo)
        return str(_nucleo.mesclar_comentario(antigo, novo, servico=servico))
    return _reserva_mesclar(antigo, novo, servico=servico)


def atualizar_comentario(
    antigo: Any, *, servico: str | None = None, **valores: Any
) -> str:
    """``mesclar_comentario`` com os slots como palavras-chave."""
    if _nucleo is not None:
        antigo = _normalizar_legado_pipe(antigo)
        return str(_nucleo.atualizar_comentario(antigo, servico=servico, **valores))
    return _reserva_mesclar(antigo, valores, servico=servico)


def ordenar_comentario(comentario: Any) -> str:
    """COMMENT ordenado por endereço fixo, sem reescrever texto algum."""
    if _nucleo is not None:
        return str(_nucleo.ordenar_comentario(comentario))
    return _reserva_ordenar(comentario)


def comparar_comentarios(antigo: Any, novo: Any) -> tuple[Any, ...]:
    """Diferenças slot a slot (reordenação pura não é diferença)."""
    if _nucleo is not None:
        return tuple(_nucleo.comparar_comentarios(antigo, novo))
    return _reserva_comparar(antigo, novo)


def comentarios_equivalentes(antigo: Any, novo: Any) -> bool:
    """True se os dois COMMENTs têm os mesmos slots/valores/notas."""
    if _nucleo is not None:
        return bool(_nucleo.comentarios_equivalentes(antigo, novo))
    return not _reserva_comparar(antigo, novo)


def forcar_ordem_canonica_comentario(comentario: Any) -> str:
    """Ordem canônica forçada (o ``tags`` retroativo grava esta forma)."""
    if _nucleo is not None:
        return str(_nucleo.forcar_ordem_canonica_comentario(comentario))
    return _reserva_ordenar(comentario)


def precisa_canonicalizar_comentario(comentario: Any) -> bool:
    """True se forçar a ordem canônica mudaria o texto gravado."""
    if _nucleo is not None:
        return bool(_nucleo.precisa_canonicalizar_comentario(comentario))
    return _reserva_precisa_canonicalizar(comentario)


def valor_do_slot_comentario(comentario: Any, slot: str) -> str | None:
    """Valor da primeira ocorrência do slot; ``None`` se ausente."""
    if _nucleo is not None:
        resultado = _nucleo.valor_do_slot_comentario(comentario, slot)
        return None if resultado is None else str(resultado)
    return _reserva_valor_do_slot(comentario, slot)


def largura_rotulo_comentario(servico: str | None = None) -> int:
    """Largura fixa da coluna de valores do painel (maior rótulo canônico)."""
    if _nucleo is not None:
        return int(_nucleo.largura_rotulo_comentario(servico))
    return _reserva_largura_rotulo(servico)


def chave_do_rotulo(rotulo: str, valor: str = "") -> str | None:
    """Slot técnico de um rótulo (canônico, legado ou do painel).

    ``None`` se é nota/desconhecido. ``valor`` só importa para o
    rótulo pelado de link (``Faixa:`` só é 04.1 quando o valor é URL)
    e para não confundir nota parecida com link.
    """
    painel = _ROTULOS_PAINEL.get(_normalizar_rotulo(rotulo))
    if painel:
        return painel
    if _nucleo is not None:
        slot = _nucleo.slot_por_rotulo_comentario(rotulo, valor)
        return None if slot is None else str(slot.chave)
    chave, _servico = _classificar_rotulo(rotulo, valor)
    return None if chave == "notas" else chave
