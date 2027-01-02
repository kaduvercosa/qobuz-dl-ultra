"""Marcador de explícito (🅴) único em título, tag e nome de arquivo.

Regra da fatia: faixa explícita leva EXATAMENTE um ``🅴`` como
ÚLTIMO token do TITLE/TITLESORT e do nome do arquivo (álbum, faixa
avulsa, playlist e multi-disco), independente de template
customizado ou de onde ``{explicit}``/versão/ISRC/ID/qualidade
estejam no formato -- marcador no meio é movido p/ o fim, nunca
duplicado; faixa limpa não leva marcador nenhum, mesmo quando o
título da API já vem com ``🅴``/``[E]`` colado ou antes da versão.
O ultra-core na base só tem ``marcador_explicito`` (placeholder
``{explicit}``); a
canonicalização mora aqui, fina e pura, até o núcleo ganhá-la.

Busca/tracklist também saem com ``🅴`` final (nunca ``[E]`` novo:
``[E]`` é só legado de entrada, deduplicado/movido p/ ``🅴`` no fim
ou removido se limpo). Não mexe em nome de pasta nem no COMMENT.
"""

from __future__ import annotations

import os
import re
import unicodedata
from typing import Any, Mapping, Optional

MARCADOR = "🅴"

# Marcador final repetido, nas duas grafias que a API/arquivo usam.
_MARCADOR_FINAL = re.compile(r"(?:\s*(?:🅴|\[E\]))+\s*$", re.IGNORECASE)

# Marcador conhecido em qualquer posição do stem/título: no fim ou
# antes de um sufixo de nome (``X 🅴 (Álbum)``, ``X 🅴 [ISRC]``,
# ``X 🅴 [123]``, ``X 🅴 (Remix)``) ou de separador de template
# colado (``{track_title}-[{isrc}]`` renderiza ``X 🅴-[ISRC]`` e
# ``{track_title}_{isrc}`` pode renderizar ``X🅴_US...``: o marcador
# que o próprio título inseriu não pode duplicar com o final nem
# ficar no meio). Só token solto: seguido de espaço/fim/fecho,
# precedido de espaço e seguido de pontuação separadora, ou colado
# a separador seguido de sufixo (ISRC/ID/versão). Símbolo colado
# numa palavra (``X🅴Y``) é conteúdo do título, não marcador.
_MARCADOR_TOKEN = re.compile(
    r"(?:\s*(?:🅴|\[E\]))+(?=\s|$|[)\]])"
    r"|(?:\s+(?:🅴|\[E\]))+(?=[\-–—_.,;:!?~])"
    r"|(?:🅴|\[E\])+(?=[\-_–—][A-Za-z0-9\[(])",
    re.IGNORECASE,
)

# Capas compartilhadas do álbum: nunca são sidecar de faixa, mesmo se
# uma faixa se chamar ``Cover.flac`` (mesma lista do organize, que a
# importa daqui -- fonte única).
CAPAS_ALBUM_RESERVADAS = frozenset(
    f"{nome}{ext}"
    for nome in ("cover", "folder", "front", "back")
    for ext in (".jpg", ".jpeg", ".png", ".webp")
)

# Relacionados da faixa que acompanham uma renomeação só de marcador
# (mesmo stem; espelha SIDECAR_SUFFIXES do organize + capa da faixa).
_SUFIXOS_RELACIONADOS = (
    ".missing.txt",
    ".lrc",
    ".ttml",
    ".txt",
    ".cue",
    ".log",
    ".nfo",
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
)

_VALORES_EXPLICITOS = {"1", "true", "yes", "explicit", "🅴"}
_VALORES_LIMPOS = {"0", "false", "no", "clean"}


def sem_marcador_final(texto: Any) -> str:
    """Texto sem ``🅴``/``[E]`` final (repetido inclusive), sem espaços sobrando."""
    return _MARCADOR_FINAL.sub("", str(texto or "")).rstrip()


def tem_marcador_final(texto: Any) -> bool:
    """True se o texto termina em ``🅴`` ou ``[E]``."""
    return bool(_MARCADOR_FINAL.search(str(texto or "")))


def tem_marcador(texto: Any) -> bool:
    """True se há marcador conhecido em qualquer posição (token solto).

    ``X 🅴 (Remix)`` e ``X🅴_US...`` contam; símbolo colado numa
    palavra (``X🅴Y``, conteúdo literal) não.
    """
    return bool(_MARCADOR_TOKEN.search(str(texto or "")))


def sem_marcadores(texto: Any) -> str:
    """Texto sem marcador conhecido em posição nenhuma do stem.

    Remove o token solto ``🅴``/``[E]`` também antes de sufixo de
    nome (``Artista - X 🅴 (Álbum)`` -> ``Artista - X (Álbum)``,
    ``01. X 🅴 [ISRC]`` -> ``01. X [ISRC]``). Só o espaço adjacente
    ao marcador sai junto: espaçamento personalizado do resto do
    nome é preservado (``01.  Faixa (Ao Vivo )`` limpa, sem
    marcador, não é renomeada só p/ compactar espaços). É a base
    sobre a qual o marcador único final é recolocado (explícita)
    ou não (limpa).
    """
    return _MARCADOR_TOKEN.sub("", str(texto or "")).strip()


def titulo_com_marcador(texto: Any, explicito: Optional[bool]) -> str:
    """Título com exatamente um ``🅴`` final, ou nenhum.

    ``explicito=None`` (sem evidência): não inventa nem apaga -- só
    move o marcador presente p/ o fim como token único (``X 🅴
    (Remix)`` vira ``X (Remix) 🅴``). Título vazio continua vazio
    (nunca apagar nem inventar com vazio).
    """
    bruto = str(texto or "").strip()
    if not bruto:
        return bruto
    base = sem_marcadores(bruto)
    if explicito is True:
        return f"{base} {MARCADOR}" if base else MARCADOR
    if explicito is False:
        return base
    if tem_marcador(bruto):
        return f"{base} {MARCADOR}" if base else MARCADOR
    return bruto


def versao_sem_envoltorio(versao: Any) -> str:
    """Versão limpa p/ ``({version})``: ``"(Remix)"`` vira ``Remix``."""
    texto = sem_marcadores(versao).strip()
    if len(texto) >= 2 and (
        (texto.startswith("(") and texto.endswith(")"))
        or (texto.startswith("[") and texto.endswith("]"))
    ):
        texto = texto[1:-1].strip()
    return texto


def titulo_ja_traz_versao(titulo: Any, versao: Any) -> bool:
    """O título já termina com a versão como sufixo explícito?

    Só sufixo delimitado conta -- ``(Remix)``, ``[Remix]``,
    ``- Remix``/``– Remix``/``— Remix`` no fim (caixa ignorada).
    Palavra solta não é versão: ``Live Forever`` com versão
    ``Live`` continua ganhando o ``(Live)`` do padrão.
    """
    texto = sem_marcadores(titulo).strip()
    alvo = versao_sem_envoltorio(versao)
    if not texto or not alvo:
        return False
    baixo, alvo_baixo = texto.lower(), alvo.lower()
    return any(
        baixo.endswith(sufixo)
        for sufixo in (
            f"({alvo_baixo})",
            f"[{alvo_baixo}]",
            f"- {alvo_baixo}",
            f"– {alvo_baixo}",
            f"— {alvo_baixo}",
        )
    )


def separar_versao_titulo(titulo: Any, versao: Any = None) -> tuple[str, str]:
    """``(base, versão)`` sem duplicar sufixo explícito.

    Com versão conhecida: sufixo igual no título sai da base e a
    versão volta uma vez (``Song (Live)`` + ``Live`` ->
    ``("Song", "Live")``; ``Live Forever`` + ``Live`` mantém os
    dois). Sem versão conhecida (organize sem tag VERSION):
    extrai o sufixo entre parênteses/colchetes do TITLE.
    """
    base = sem_marcadores(titulo).strip()
    conhecida = versao_sem_envoltorio(versao)
    if conhecida:
        if titulo_ja_traz_versao(base, conhecida):
            padrao = re.compile(
                r"\s*(?:\("
                + re.escape(conhecida)
                + r"\)|\["
                + re.escape(conhecida)
                + r"\]|[-–—]\s*"
                + re.escape(conhecida)
                + r")\s*$",
                re.IGNORECASE,
            )
            base = padrao.sub("", base).rstrip()
        return base, conhecida
    achado = re.match(r"^(.*\S)\s*[\(\[]([^\(\)\[\]]+)[\)\]]\s*$", base)
    if achado:
        return achado.group(1).rstrip(), achado.group(2).strip()
    return base, ""


def titulo_versao_canonico(titulo: Any, versao: Any, explicito: Optional[bool]) -> str:
    """``Título (Versão) 🅴``: marcador da API sai da base, um só no fim.

    A versão só entra se ainda não for sufixo explícito do título
    (``Live Forever`` + ``Live`` ganha ``(Live)``; ``Song (Live)``
    + ``Live`` não duplica); marcador colado na versão também não
    duplica e o 🅴 é o último token.
    """
    base = sem_marcadores(titulo)
    versao_limpa = versao_sem_envoltorio(versao)
    if versao_limpa and not titulo_ja_traz_versao(base, versao_limpa):
        base = f"{base} ({versao_limpa})" if base else f"({versao_limpa})"
    return titulo_com_marcador(base, explicito)


def _valores(valor: Any) -> list[str]:
    if isinstance(valor, (list, tuple)):
        return [str(item).strip() for item in valor if str(item).strip()]
    texto = str(valor or "").strip()
    return [texto] if texto else []


def evidencia_explicita(tags: Mapping[str, Any]) -> Optional[bool]:
    """Evidência de explícito nas tags do arquivo, sem inventar.

    True se qualquer sinal diz explícito (marcador no
    TITLE/TITLESORT em qualquer posição -- ``X 🅴 (Remix)`` também
    prova --, ``EXPLICIT``/``ITUNESADVISORY``=1,
    ``RATING``=Explicit); False só com sinal limpo explícito
    (0/false/clean, ITUNESADVISORY=2); None sem sinal nenhum.
    Sinal explícito vence sinal limpo contraditório: reconciliar
    nunca rebaixa.
    """
    limpo = False
    for chave in ("TITLE", "TITLESORT"):
        for valor in _valores(tags.get(chave)):
            if tem_marcador(valor):
                return True
    for chave in ("EXPLICIT", "ITUNESADVISORY", "RATING"):
        for valor in _valores(tags.get(chave)):
            texto = valor.strip().lower()
            if texto in _VALORES_EXPLICITOS:
                return True
            if texto in _VALORES_LIMPOS or (chave == "ITUNESADVISORY" and texto == "2"):
                limpo = True
    return False if limpo else None


def stem_com_marcador(stem: Any, explicito: Optional[bool]) -> str:
    """Stem de arquivo com exatamente um ``🅴`` final (ou nenhum).

    O marcador vai DEPOIS de todos os sufixos do nome: candidato de
    playlist ``Artista - X 🅴 (Álbum) [123]`` vira
    ``Artista - X (Álbum) [123] 🅴`` e template com ISRC
    ``01. X 🅴 [US...]`` vira ``01. X [US...] 🅴``. Limpa perde o
    marcador conhecido em qualquer posição. Sem evidência
    (``None``), marcador presente é só recolocado no fim (um só);
    ausente, nada é inventado nem apagado.
    """
    bruto = str(stem or "").rstrip()
    if not bruto:
        return bruto
    base = sem_marcadores(bruto)
    if explicito is True:
        return f"{base} {MARCADOR}" if base else MARCADOR
    if explicito is False:
        return base
    if tem_marcador(bruto):
        return f"{base} {MARCADOR}" if base else MARCADOR
    return bruto


def mesmo_stem_sem_marcador(a: Any, b: Any) -> bool:
    """Stems iguais a menos do marcador (caixa/NFC insensível).

    Ignora o marcador em qualquer posição conhecida: o legado
    ``Artista - X 🅴 (Álbum)``, o canônico
    ``Artista - X (Álbum) 🅴`` e o sem marcador
    ``Artista - X (Álbum)`` são o mesmo stem.
    """

    def chave(texto: Any) -> str:
        normalizado = unicodedata.normalize("NFC", sem_marcadores(texto))
        return " ".join(normalizado.split()).casefold()

    return bool(chave(a)) and chave(a) == chave(b)


def caminho_com_marcador(caminho: str, explicito: Optional[bool]) -> str:
    """Mesmo caminho com o stem canonicalizado (pasta/extensão intactas)."""
    pasta, nome = os.path.split(str(caminho))
    stem, extensao = os.path.splitext(nome)
    novo_stem = stem_com_marcador(stem, explicito)
    return os.path.join(pasta, novo_stem + extensao) if pasta else novo_stem + extensao


_EXTENSOES_AUDIO = (".flac", ".mp3")


def _relacionados(caminho: str, destino: str) -> list[tuple[str, str]]:
    """Sidecars do mesmo stem que acompanhariam a renomeação.

    Pareamento pela grafia exata quando a caixa distingue faixas:
    com ``Faixa.flac`` e ``faixa.flac`` na mesma pasta (volume
    sensível), cada letra (``Faixa.lrc``/``faixa.lrc``) é da sua
    faixa -- agrupar os dois pela caixa dobrada movia os dois p/ o
    mesmo destino e o segundo sobrescrevia o primeiro. Sem faixa
    rival e sem duplicata do mesmo sufixo, sidecar único com caixa
    diferente continua acompanhando (``faixa.lrc`` de ``Faixa.flac``).
    """
    pasta = os.path.dirname(caminho)
    stem = os.path.splitext(os.path.basename(caminho))[0]
    destino_stem = os.path.splitext(destino)[0]
    try:
        nomes = os.listdir(pasta or ".")
    except OSError:
        return []
    # Outra faixa cujo stem só difere na caixa: sidecar de grafia
    # diferente é dela, não desta.
    rival = any(
        nome.casefold().endswith(_EXTENSOES_AUDIO)
        and os.path.splitext(nome)[0] != stem
        and os.path.splitext(nome)[0].casefold() == stem.casefold()
        for nome in nomes
    )
    candidatos: list[tuple[str, str, str]] = []
    for nome in sorted(nomes):
        dobrado = nome.casefold()
        if dobrado in CAPAS_ALBUM_RESERVADAS:
            continue  # capa do álbum, não da faixa (ex.: ``Cover.flac``)
        for sufixo in _SUFIXOS_RELACIONADOS:
            if dobrado.endswith(sufixo) and len(nome) > len(sufixo):
                resto = nome[len(nome) - len(sufixo) :]
                stem_sidecar = nome[: len(nome) - len(sufixo)]
                if stem_sidecar.casefold() == stem.casefold():
                    candidatos.append((nome, resto, stem_sidecar))
                break
    # Duplicata do mesmo sufixo com grafias distintas (``Faixa.lrc``
    # e ``faixa.lrc``): só o de grafia exata acompanha, mesmo sem a
    # faixa rival existir -- o outro fica onde está, sem sobrescrever.
    grafias_por_sufixo: dict[str, set[str]] = {}
    for _nome, resto, stem_sidecar in candidatos:
        grafias_por_sufixo.setdefault(resto.casefold(), set()).add(stem_sidecar)
    achados: list[tuple[str, str]] = []
    for nome, resto, stem_sidecar in candidatos:
        if stem_sidecar != stem and (
            rival or len(grafias_por_sufixo[resto.casefold()]) > 1
        ):
            continue
        achados.append((os.path.join(pasta, nome), destino_stem + resto))
    return achados


def renomear_para_destino(
    caminho: str, destino: str, *, dry_run: bool = False
) -> tuple[Optional[str], list[tuple[str, str]], str]:
    """Renomeia p/ ``destino`` (mesma pasta/extensão), com proteções.

    Devolve ``(destino, relacionados_movidos, motivo)``: destino
    ``None`` = nada a renomear (motivo vazio) ou renomeação recusada
    (motivo explica; o arquivo fica como está). Proteções: origem
    symlink nunca move; destino ocupado (inclusive sidecar) recusa
    tudo sem mover nada; stem vazio/nome longo demais recusa;
    falha no meio desfaz o que já moveu. ``dry_run`` só confere e
    devolve o destino que seria usado, sem tocar no disco.
    """
    if os.path.normcase(os.path.abspath(destino)) == os.path.normcase(
        os.path.abspath(caminho)
    ):
        return None, [], ""
    if (
        os.path.dirname(os.path.abspath(destino))
        != os.path.dirname(os.path.abspath(caminho))
        or os.path.splitext(destino)[1].lower() != os.path.splitext(caminho)[1].lower()
    ):
        return None, [], "destino fora da pasta ou com outra extensão"
    if os.path.islink(caminho):
        return None, [], "arquivo é link simbólico"
    if not os.path.isfile(caminho):
        return None, [], "arquivo não encontrado para renomear"
    stem_destino = os.path.splitext(os.path.basename(destino))[0]
    if not stem_destino.strip():
        return None, [], "nome ficaria vazio sem o marcador"
    if len(os.path.basename(destino).encode("utf-8", "surrogateescape")) > 255:
        return None, [], "nome com o marcador passaria do limite do sistema"
    relacionados = _relacionados(caminho, destino)
    # Plano com destinos equivalentes (caixa/NFC dobradas, como o
    # volume Windows/APFS os enxerga) recusado inteiro: mover em
    # sequência sobrescreveria o primeiro com o segundo.
    destinos_vistos: set[str] = set()
    for _origem, alvo in [(caminho, destino), *relacionados]:
        chave = unicodedata.normalize(
            "NFC", os.path.normcase(os.path.abspath(alvo))
        ).casefold()
        if chave in destinos_vistos:
            return None, [], f"destino repetido no plano: {os.path.basename(alvo)}"
        destinos_vistos.add(chave)
    for origem, alvo in [(caminho, destino), *relacionados]:
        if os.path.islink(origem):
            return None, [], f"relacionado é link simbólico: {os.path.basename(origem)}"
        if os.path.lexists(alvo):
            return None, [], f"destino já existe: {os.path.basename(alvo)}"
    if dry_run:
        return destino, relacionados, ""
    movidos: list[tuple[str, str]] = []
    try:
        for origem, alvo in [*relacionados, (caminho, destino)]:
            os.rename(origem, alvo)
            movidos.append((origem, alvo))
    except OSError as exc:
        for origem, alvo in reversed(movidos):
            try:
                os.rename(alvo, origem)
            except OSError:
                pass  # melhor esforço: o erro original é o que importa
        return None, [], f"falha ao renomear: {exc}"
    return destino, relacionados, ""


def renomear_so_marcador(
    caminho: str, explicito: Optional[bool], *, dry_run: bool = False
) -> tuple[Optional[str], list[tuple[str, str]], str]:
    """Renomeia só o marcador final do stem (ver ``renomear_para_destino``)."""
    return renomear_para_destino(
        caminho, caminho_com_marcador(caminho, explicito), dry_run=dry_run
    )


def normalizar_isrc(valor: Any) -> str:
    """ISRC comparável (só alfanumérico, maiúsculas); vazio se ausente."""
    return "".join(ch for ch in str(valor or "") if ch.isalnum()).upper()


__all__ = [
    "CAPAS_ALBUM_RESERVADAS",
    "MARCADOR",
    "caminho_com_marcador",
    "evidencia_explicita",
    "mesmo_stem_sem_marcador",
    "normalizar_isrc",
    "renomear_para_destino",
    "renomear_so_marcador",
    "separar_versao_titulo",
    "sem_marcador_final",
    "sem_marcadores",
    "stem_com_marcador",
    "tem_marcador",
    "tem_marcador_final",
    "titulo_com_marcador",
    "titulo_ja_traz_versao",
    "versao_sem_envoltorio",
    "titulo_versao_canonico",
]
