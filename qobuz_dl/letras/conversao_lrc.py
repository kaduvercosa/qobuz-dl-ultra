"""Conversão local da letra já gravada p/ LRC bilíngue do Neutron.

Ponte local (até o ultra-core igualar): o ``aplicar_derivados_letra``
do núcleo só acrescenta destino que falta a partir da principal/TTML
embutidos. Ele não usa o sidecar ``.lrc``/``.ttml`` como fonte, não
sobe a principal monolíngue usando o campo de tradução separado nem
o TTML gravado, e não corrige tradução intercalada com timestamps
diferentes do original -- justamente o que o Neutron não mostra
(para ele, original e tradução precisam do MESMO timestamp, na
principal LRC embutida).

Aqui a letra existente vira/atualiza para LRC intercalada com
timestamps iguais, sem rede, respeitando a matriz
``lyrics_format`` x ``lyrics_location``:

- formato ``lrc``/``ambos``: destinos LRC escolhidos são completados
  ou sobem de monolíngue p/ bilíngue; TTML existente fora da escolha
  é fonte, nunca apagado nem sobrescrito;
- formato ``ttml`` explícito: nenhum destino LRC é criado/alterado;
  destinos TTML que faltam são completados da letra existente e o
  TTML gravado nunca é substituído;
- destino fora do local escolhido nunca é tocado (``embutida`` não
  mexe no ``.lrc`` ao lado; ``arquivo`` não mexe na principal);
- valor vazio/ambíguo/sem sincronia nunca apaga nem substitui o que
  existe; segunda execução não altera nada (idempotente).
- regra absoluta: só letra sincronizada é gravada, nunca plain, em
  nenhum destino/flag (``only_synced=false`` antigo é ignorado).
  Plain existente só sai quando a sincronizada entra no mesmo
  destino escolhido (upgrade seguro); sem sincronizada, nada de
  letra é gravado nem apagado.
- layout da tradução (``lyrics_translation_layout``): ``juntas``
  (padrão) principal intercalada no mesmo timestamp, sem campo
  ``LYRICS-<LANG>`` duplicado; ``separadas`` principal só original
  e campo só tradução, sem duplicar (Neutron mostra só o original
  nesse modo). O layout só muda a LRC embutida: sidecar ``.lrc``
  continua juntas (arquivo único não separa tags) e TTML leva a
  tradução no cabeçalho, em qualquer layout. Migração de
  representação já gravada é só com ``forcar`` (ou entrega nova,
  ``migrar_layout``); sem isso, existente fica como está e só o
  upgrade sincronizado/idioma-alvo já nasce no layout escolhido.
  ``forcar`` em juntas remove só o campo exatamente igual à
  tradução já na principal; alternativa diferente, outro idioma,
  multivalor restante e word-sync só no campo são preservados.
"""

from __future__ import annotations

import logging
import os
import re
import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

import mutagen.id3 as id3
from mutagen.flac import FLAC
from ultra_core.letras.idiomas import base_do_uslt

logger = logging.getLogger(__name__)

# [mm:ss.xx] ou [mm:ss.xxx]; também aceita [mm:ss] sem fração.
_MARCA_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
_PALAVRA_RE = re.compile(r"<(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?>")
_META_RE = re.compile(
    r"^\[(ti|ar|al|by|la|offset|length|re|ve|lyrics_bilingual):", re.IGNORECASE
)
_OFFSET_RE = re.compile(r"^\[offset:\s*([+-]?\d+)\s*\]", re.IGNORECASE)


def _creditos_exclusivos(texto: str, destinos: list[str]) -> list[str]:
    """Cabeçalhos informativos de ``texto`` ausentes nos destinos.

    ``[by:]``/``[ti:]`` etc. são conteúdo: remover a cópia plain
    sem transferir apaga o único crédito. Offset/length são ajuste
    temporal da cópia antiga e não migram p/ timestamps novos.
    """
    creditos = []
    for linha in str(texto or "").splitlines():
        limpa = linha.strip()
        if (
            _META_RE.match(limpa)
            and not re.match(r"^\[(offset|length):", limpa, re.IGNORECASE)
            and all(limpa not in destino for destino in destinos)
            and limpa not in creditos
        ):
            creditos.append(limpa)
    return creditos


_CAMPO_RE = re.compile(r"LYRICS-[A-Z]{2,3}(?:-[A-Z]{4})?")


def _ms(minutos: str, segundos: str, fracao: str | None) -> int:
    return (int(minutos) * 60 + int(segundos)) * 1000 + int(
        (fracao or "0").ljust(3, "0")[:3]
    )


def _offset_lrc(texto: str) -> int | None:
    for bruta in str(texto or "").splitlines():
        casamento = _OFFSET_RE.match(bruta.strip())
        if casamento:
            return int(casamento.group(1))
    return None


def _offset_colapsou_versos(texto: str) -> bool:
    """Dois versos distintos colapsaram em 00:00 pelo offset positivo."""
    offset = _offset_lrc(texto)
    if offset is None or offset <= 0:
        return False
    vistos: dict[int, tuple[int, str]] = {}
    for bruta in str(texto or "").splitlines():
        if _META_RE.match(bruta.strip()):
            continue
        marcas = list(_MARCA_RE.finditer(bruta))
        if not marcas:
            continue
        corpo = _PALAVRA_RE.sub("", _MARCA_RE.sub("", bruta))
        corpo = re.sub(r"\s+", " ", corpo).strip()
        if not corpo:
            continue
        for marca in marcas:
            original = _ms(marca.group(1), marca.group(2), marca.group(3))
            if original >= offset:
                continue
            anterior = vistos.get(0)
            if anterior is not None and anterior[0] < offset and anterior[1] != corpo:
                return True
            vistos[0] = (original, corpo)
    return False


def _marca(ms: int) -> str:
    ms = max(0, int(ms))
    if ms % 10:
        # Precisão de ms preservada: truncar p/ centésimos mudava
        # o tempo e a duplicata exata deixava de ser exata.
        return f"[{ms // 60000:02d}:{(ms % 60000) / 1000:06.3f}]"
    return f"[{ms // 60000:02d}:{(ms % 60000) / 1000:05.2f}]"


def _marca_palavra(ms: int) -> str:
    ms = max(0, int(ms))
    return f"<{ms // 60000:02d}:{(ms % 60000) / 1000:05.2f}>"


def linhas_lrc(texto: str, *, word_sync: bool = False) -> list[tuple[int, str]]:
    """Linhas sincronizadas ``(ms, texto)``, expandindo marcas múltiplas.

    Metadados ``[ti:]``/``[by:]``/``[la:]`` etc. ficam de fora. Sem
    ``word_sync``, as marcas de palavra ``<mm:ss.xx>`` saem (principal
    por linha, o padrão); com ele, ficam como gravadas. O ajuste
    global ``[offset:]`` é incorporado aos tempos (positivo antecipa
    o verso, como no player), p/ a letra serializada sem o cabeçalho
    não ficar deslocada em relação ao áudio.
    """
    offset_ms = _offset_lrc(texto) or 0
    linhas: list[tuple[int, str]] = []
    for bruta in str(texto or "").splitlines():
        if _META_RE.match(bruta.strip()):
            continue
        marcas = list(_MARCA_RE.finditer(bruta))
        if not marcas:
            continue
        corpo = _MARCA_RE.sub("", bruta).strip()
        if not word_sync:
            corpo = _PALAVRA_RE.sub("", corpo)
            corpo = re.sub(r"\s+", " ", corpo).strip()
        elif offset_ms:
            corpo = _PALAVRA_RE.sub(
                lambda marca: _marca_palavra(
                    _ms(marca.group(1), marca.group(2), marca.group(3)) - offset_ms
                ),
                corpo,
            )
        if not corpo:
            continue
        for marca in marcas:
            linhas.append(
                (
                    _ms(marca.group(1), marca.group(2), marca.group(3)) - offset_ms,
                    corpo,
                )
            )
    return linhas


def _texto_linhas(linhas: list[tuple[int, str]]) -> str:
    return "\n".join(f"{_marca(ms)}{texto}" for ms, texto in linhas)


def _chave_texto_lrc(texto: str) -> str:
    return re.sub(r"\s+", " ", _PALAVRA_RE.sub("", texto)).strip().casefold()


def _cobertura_textos(linhas: list[tuple[int, str]]) -> Counter[str]:
    return Counter(chave for _, texto in linhas if (chave := _chave_texto_lrc(texto)))


def _cobertura_combinada(fontes: list[list[tuple[int, str]]]) -> Counter[str]:
    """Cobertura união; um mesmo texto em principal e campo conta uma vez."""
    cobertura: Counter[str] = Counter()
    for fonte in fontes:
        for texto, quantidade in _cobertura_textos(fonte).items():
            cobertura[texto] = max(cobertura[texto], quantidade)
    return cobertura


def _idioma_compativel(alvo: str, existente: str) -> bool:
    """Compara idioma-base/região sem aceitar uma escrita incompatível."""
    partes_alvo = [parte.lower() for parte in str(alvo or "").split("-") if parte]
    partes_existente = [
        parte.lower() for parte in str(existente or "").split("-") if parte
    ]
    if not partes_alvo or not partes_existente or partes_alvo[0] != partes_existente[0]:
        return False
    escrita_alvo = next(
        (parte for parte in partes_alvo[1:] if len(parte) == 4 and parte.isalpha()),
        None,
    )
    if escrita_alvo is None:
        return True
    escrita_existente = next(
        (
            parte
            for parte in partes_existente[1:]
            if len(parte) == 4 and parte.isalpha()
        ),
        None,
    )
    return escrita_existente == escrita_alvo


def _completar_lrc(
    prioridade: list[tuple[int, str]], fontes: list[list[tuple[int, str]]]
) -> list[tuple[int, str]]:
    """Acrescenta versos ausentes sem duplicar o texto já coberto."""
    saida = list(prioridade)
    presentes = _cobertura_textos(saida)
    cobertura_alvo = _cobertura_combinada(fontes)
    for fonte in fontes:
        for linha in fonte:
            chave = _chave_texto_lrc(linha[1])
            if not chave:
                continue
            if presentes[chave] < cobertura_alvo[chave]:
                saida.append(linha)
                presentes[chave] += 1
    return sorted(saida, key=lambda linha: linha[0])


def _deslocar_marcas_palavra(texto: str, deslocamento: int) -> str:
    def mover(marca: re.Match[str]) -> str:
        ms = _ms(marca.group(1), marca.group(2), marca.group(3))
        return _marca_palavra(ms + deslocamento)

    return _PALAVRA_RE.sub(mover, texto)


def _alinhar_bilingue_a_original(
    candidata: str,
    original: list[tuple[int, str]],
    *,
    word_sync: bool,
    original_bilingue: bool = False,
) -> str:
    """Mantém o relógio da letra atual e encaixa traduções nos versos."""
    if not candidata or not original:
        return candidata
    if original_bilingue:
        original = _alinhar_pares_lrc(original, word_sync=word_sync)
    original = sorted(original, key=lambda linha: linha[0])
    referencia = [
        (_chave_texto_lrc(texto), ms)
        for ms, texto in original
        if _chave_texto_lrc(texto)
    ]
    # LRC permite múltiplas marcas na mesma linha; sua expansão preserva
    # ordem textual, que pode não ser cronológica. Alinhar pelo cursor sem
    # ordenar faz um refrão futuro consumir a ocorrência que ainda vem depois.
    linhas_candidatas = sorted(
        linhas_lrc(candidata, word_sync=word_sync), key=lambda linha: linha[0]
    )
    grupos: list[list[tuple[int, str]]] = []
    for linha in linhas_candidatas:
        if grupos and grupos[-1][-1][0] == linha[0]:
            grupos[-1].append(linha)
        else:
            grupos.append([linha])

    indice_referencia = 0
    alinhadas: list[tuple[int, str]] = []
    for grupo in grupos:
        chave_original = _chave_texto_lrc(grupo[0][1])
        correspondencia = next(
            (
                indice
                for indice in range(indice_referencia, len(referencia))
                if referencia[indice][0] == chave_original
            ),
            None,
        )
        if correspondencia is None:
            alinhadas.extend(grupo)
            continue
        tempo_novo = max(0, referencia[correspondencia][1])
        indice_referencia = correspondencia + 1
        deslocamento = tempo_novo - grupo[0][0]
        for ms, texto in grupo:
            if deslocamento and word_sync:
                texto = _deslocar_marcas_palavra(texto, deslocamento)
            alinhadas.append((ms + deslocamento, texto))
    return _texto_linhas(alinhadas)


def _cabecalho_sidecar_lrc(
    texto_existente: str,
    *,
    fonte: str,
    idioma: str,
    bilingue: bool,
    mono_explicito: bool = False,
) -> list[str]:
    """Preserva os metadados do .lrc e atualiza apenas idioma/marca."""
    cabecalho: list[str] = []
    chaves: set[str] = set()
    idioma_existente = ""
    bilingue_existente = ""
    for linha in texto_existente.splitlines():
        linha = linha.strip()
        if not _META_RE.match(linha) or _OFFSET_RE.match(linha):
            continue
        chave, _, valor = linha[1:-1].partition(":")
        chave = chave.lower()
        valor = valor.strip()
        if chave == "la":
            idioma_existente = valor
            continue
        if chave == "lyrics_bilingual":
            bilingue_existente = valor
            continue
        if chave in chaves:
            continue
        cabecalho.append(linha)
        chaves.add(chave)

    if "by" not in chaves and fonte:
        cabecalho.append(f"[by:{fonte}]")
    idioma_final = idioma or idioma_existente
    if idioma_final:
        cabecalho.append(f"[la:{idioma_final}]")
    if mono_explicito:
        marcador = "0"
    elif bilingue and bilingue_existente in ("0", "1"):
        marcador = "1"
    elif bilingue_existente in ("0", "1"):
        marcador = bilingue_existente
    else:
        marcador = ""
    if marcador:
        cabecalho.append(f"[lyrics_bilingual:{marcador}]")
    return cabecalho


def tem_timestamps_iguais(linhas: list[tuple[int, str]]) -> bool:
    """Dois versos diferentes no mesmo timestamp (bilíngue intercalado)."""
    vistos: dict[int, str] = {}
    for ms, texto in linhas:
        if ms in vistos and vistos[ms] != texto:
            return True
        vistos.setdefault(ms, texto)
    return False


def intercalar(
    original: list[tuple[int, str]], traducao: list[tuple[int, str]]
) -> str | None:
    """Original + tradução no MESMO timestamp, ou ``None`` se ambíguo.

    Casa por timestamp (tradução parcial sincronizada entra nas
    linhas dela); com contagens iguais e timestamps diferentes, casa
    por ordem e a tradução herda o timestamp do original. Contagem
    diferente sem casamento por timestamp é ambígua: nada é gerado
    (nunca publicar tradução desalinhada como bilíngue).
    """
    if not original or not traducao:
        return None
    por_tempo: dict[int, list[str]] = {}
    for ms, texto in traducao:
        por_tempo.setdefault(ms, []).append(texto)
    tempos_original = {ms for ms, _ in original}
    if set(por_tempo) <= tempos_original:
        saida: list[tuple[int, str]] = []
        for ms, texto in original:
            saida.append((ms, texto))
            fila = por_tempo.get(ms)
            if fila:
                saida.append((ms, fila.pop(0)))
        if any(fila for fila in por_tempo.values()):
            return None
        return _texto_linhas(saida)
    if len(original) == len(traducao):
        saida = []
        for (ms, texto), (_ms_trad, texto_trad) in zip(original, traducao, strict=True):
            saida.append((ms, texto))
            if texto_trad != texto:
                saida.append((ms, texto_trad))
        return _texto_linhas(saida)
    return None


def normalizar_bilingue(
    linhas: list[tuple[int, str]], *, word_sync: bool = False
) -> str | None:
    """Bilíngue já intercalado (ou em blocos) -> timestamps iguais.

    Já igual: devolve como está. Intercalado com timestamps
    diferentes (original, tradução, original, tradução... em ordem
    crescente): cada tradução herda o timestamp do original dela.
    Em blocos (original inteiro, depois tradução inteira, com o
    relógio reiniciando): casa as metades por ordem. Qualquer outra
    forma é ambígua e devolve ``None``.
    """
    if not linhas:
        return None
    if tem_timestamps_iguais(linhas):
        return _texto_linhas(linhas)
    tempos = [ms for ms, _ in linhas]
    if tempos == sorted(tempos):
        alinhadas = _alinhar_pares_lrc(linhas, word_sync=word_sync)
        # Só classifica como bilíngue quando a proximidade temporal
        # sustenta ao menos um par; versos restantes ficam intactos.
        if tem_timestamps_iguais(alinhadas):
            return _texto_linhas(alinhadas)
        return None
    if len(linhas) % 2:
        return None
    metade = len(linhas) // 2
    # Blocos: um único reinício do relógio, exatamente na metade.
    reinicios = [
        indice
        for indice in range(1, len(tempos))
        if tempos[indice] < tempos[indice - 1]
    ]
    if reinicios == [metade]:
        return intercalar(linhas[:metade], linhas[metade:])
    return None


def _fontes_para_completar_lrc(
    principal: list[tuple[int, str]],
    campo: list[tuple[int, str]],
    *,
    bilingue_marcado: bool,
    principal_pode_inferir_bilingue: bool,
    quer_traducao: bool,
    word_sync: bool,
) -> list[list[tuple[int, str]]]:
    """Prepara fontes de completude sem separar a tradução do verso."""
    if not principal:
        return [campo] if quer_traducao and campo else []
    if bilingue_marcado or (
        principal_pode_inferir_bilingue and tem_timestamps_iguais(principal)
    ):
        return [_alinhar_pares_lrc(principal, word_sync=word_sync)]
    if quer_traducao and campo:
        alinhada = intercalar(principal, campo)
        if alinhada:
            return [linhas_lrc(alinhada, word_sync=word_sync)]
    return [principal]


def _alinhar_pares_lrc(
    linhas: list[tuple[int, str]], *, word_sync: bool
) -> list[tuple[int, str]]:
    """Alinha pares evidentes sem emparelhar versos monolíngues por ordem."""
    if len(linhas) < 2:
        return list(linhas)
    tempos = [ms for ms, _ in linhas]
    reinicios = [
        indice
        for indice in range(1, len(tempos))
        if tempos[indice] < tempos[indice - 1]
    ]
    metade = len(linhas) // 2
    if len(linhas) % 2 == 0 and reinicios == [metade]:
        normalizado = intercalar(linhas[:metade], linhas[metade:])
        if normalizado:
            return linhas_lrc(normalizado, word_sync=word_sync)
    if tempos != sorted(tempos):
        return list(linhas)

    alinhadas = list(linhas)
    for indice in range(len(linhas) - 1):
        ms, original = linhas[indice]
        proximo_ms, traducao = linhas[indice + 1]
        intervalo_par = proximo_ms - ms
        if intervalo_par <= 0 or original == traducao:
            continue
        intervalo_anterior = ms - tempos[indice - 1] if indice > 0 else float("inf")
        intervalo_seguinte = (
            tempos[indice + 2] - proximo_ms
            if indice + 2 < len(tempos)
            else float("inf")
        )
        if intervalo_par < intervalo_anterior and intervalo_par < intervalo_seguinte:
            alinhadas[indice + 1] = (ms, traducao)
    return alinhadas


def _ler_texto(caminho: str) -> str:
    try:
        with open(caminho, encoding="utf-8", errors="ignore") as arquivo:
            return arquivo.read()
    except OSError:
        return ""


def _tem_sincronia(texto: str) -> bool:
    """Verso com timestamp LRC (timestamp solto não é letra)."""
    return bool(linhas_lrc(str(texto or "")))


def _uslt_principal_primeiro(frames: list[Any]) -> list[Any]:
    """USLT principal (desc vazia) antes dos de tradução.

    A ordem dos quadros no arquivo não é a de gravação (o mutagen
    reordena): principal é o de descrição vazia, tradução em campo
    separado carrega descrição/idioma próprios.
    """
    return sorted(
        frames,
        key=lambda frame: bool(str(getattr(frame, "desc", "") or "").strip()),
    )


def ler_letra_gravada(file_path: str) -> dict[str, str]:
    """Principal/campo/TTML/idioma/fonte já gravados (FLAC/MP3).

    Sincronizada vence plain na leitura: ``LYRICS`` sincronizada
    não é escondida por ``UNSYNCEDLYRICS`` plain (nem o contrário
    na ordem das tags), e UNSYNCED plain fica em ``unsynced``
    separado p/ upgrade seguro só quando sincronizada entra no
    destino embutido escolhido.
    """
    dados = {
        "principal": "",
        "principal_plain": "",
        "unsynced": "",
        "campo_nome": "",
        "campo_texto": "",
        "ttml_embutido": "",
        "idioma": "",
        "bilingue": "",
        "fonte": "",
        "tipo_traducao": "",
        "unsynced_preservar": "",
        "principal_valores": "",
    }
    candidatas_principal: list[tuple[int, str, str]] = []
    candidatas_campo: list[tuple[int, str, str]] = []

    def _registrar_principal(nome: str, texto: str, fonte: str = "") -> None:
        if not texto.strip():
            return
        sincronizada = _tem_sincronia(texto)
        if nome == "UNSYNCEDLYRICS":
            if sincronizada:
                # FLAC: apagar a chave inteira perderia o valor
                # sincronizado. MP3 apaga por quadro, sem trava.
                if ext == ".flac":
                    dados["unsynced_preservar"] = "1"
            else:
                dados["unsynced"] = (
                    f"{dados['unsynced']}\n{texto}" if dados["unsynced"] else texto
                )
        # 0 sincronizada LYRICS, 1 sincronizada UNSYNCED,
        # 2 plain LYRICS, 3 plain UNSYNCED.
        if nome == "LYRICS" and not sincronizada:
            dados["principal_plain"] = (
                f"{dados['principal_plain']}\n{texto}"
                if dados["principal_plain"]
                else texto
            )
        prioridade = (0 if sincronizada else 2) + (1 if nome == "UNSYNCEDLYRICS" else 0)
        candidatas_principal.append((prioridade, texto, fonte))

    def _registrar_campo(nome: str, texto: str) -> None:
        if texto.strip():
            candidatas_campo.append((0 if _tem_sincronia(texto) else 1, nome, texto))

    ext = os.path.splitext(file_path)[1].lower()
    try:
        if ext == ".flac":
            audio = FLAC(file_path)
            tags: Any = audio.tags or {}
            for chave, valores in tags.items():
                nome = str(chave).upper()
                texto = str(valores[0]) if valores else ""
                if nome in ("LYRICS", "UNSYNCEDLYRICS") and texto.strip():
                    # FLAC multivalor: todos os valores contam p/
                    # cobertura/preservação, não só o primeiro.
                    if nome == "LYRICS":
                        dados["principal_valores"] = "\x00".join(
                            str(valor) for valor in valores or []
                        )
                    for valor in valores or []:
                        _registrar_principal(nome, str(valor))
                elif nome == "LYRICS_TTML" and texto.strip():
                    dados["ttml_embutido"] = texto
                elif _CAMPO_RE.fullmatch(nome) and texto.strip():
                    _registrar_campo(nome, texto)
                elif nome == "LYRICS_LANG":
                    dados["idioma"] = texto.strip().lower()
                elif nome == "LYRICS_BILINGUAL":
                    dados["bilingue"] = texto.strip()
                elif nome == "LYRICS_SOURCE":
                    dados["fonte"] = texto.strip()
                elif nome == "COMMENT" and any(
                    "tradução automática" in str(valor).lower()
                    or "traducao automatica" in str(valor).lower()
                    for valor in valores or []
                ):
                    dados["tipo_traducao"] = "automatica"
        elif ext == ".mp3":
            audio_id3 = id3.ID3(file_path)
            principais_uslt = 0
            for uslt in _uslt_principal_primeiro(audio_id3.getall("USLT")):
                if not (uslt.text and str(uslt.text).strip()):
                    continue
                desc = str(getattr(uslt, "desc", "") or "").strip()
                if desc.upper() == "UNSYNCEDLYRICS":
                    _registrar_principal("UNSYNCEDLYRICS", str(uslt.text))
                elif principais_uslt == 0:
                    principais_uslt += 1
                    _registrar_principal("LYRICS", str(uslt.text), desc)
                else:
                    # USLT seguinte = tradução em campo separado (o
                    # Neutron ignora): vira fonte p/ intercalar;
                    # sincronizada vence plain entre campos.
                    lang = str(getattr(uslt, "lang", "") or "").strip().lower()
                    idioma = base_do_uslt(lang)
                    _registrar_campo(
                        f"LYRICS-{idioma.upper()}" if idioma else "",
                        str(uslt.text),
                    )
            for txxx in audio_id3.getall("TXXX"):
                desc = str(getattr(txxx, "desc", "") or "").upper()
                texto = str(txxx.text[0]) if txxx.text else ""
                if desc == "LYRICS_TTML" and texto.strip():
                    dados["ttml_embutido"] = texto
                elif _CAMPO_RE.fullmatch(desc) and texto.strip():
                    _registrar_campo(desc, texto)
                elif desc == "LYRICS_LANG":
                    dados["idioma"] = texto.strip().lower()
                elif desc == "LYRICS_BILINGUAL":
                    dados["bilingue"] = texto.strip()
            for comm in audio_id3.getall("COMM"):
                texto_comm = str(getattr(comm, "text", "") or "").lower()
                if (
                    "tradução automática" in texto_comm
                    or "traducao automatica" in texto_comm
                ):
                    dados["tipo_traducao"] = "automatica"
    except Exception as exc:  # letra ilegível nunca derruba o retroativo
        logger.debug("Letra gravada ilegível em %s: %s", file_path, exc)
    if candidatas_principal:
        _prioridade, texto, fonte = min(candidatas_principal, key=lambda item: item[0])
        dados["principal"] = texto
        if fonte:
            dados["fonte"] = fonte
        if not _tem_sincronia(texto) and not dados["principal_plain"]:
            dados["principal_plain"] = texto
    if candidatas_campo:
        _prioridade, nome, texto = min(candidatas_campo, key=lambda item: item[0])
        dados["campo_nome"], dados["campo_texto"] = nome, texto
    return dados


def _gravar_tags_letra(
    file_path: str, novas: Mapping[str, str | list[str] | None]
) -> bool:
    """Grava só as tags de letra pedidas, preservando todo o resto.

    Valor ``None`` remove a chave pedida -- usado só p/ tirar
    ``UNSYNCEDLYRICS``/campo plain quando a sincronizada já entrou
    no mesmo destino embutido (upgrade seguro, nunca apagar sem
    substituta sincronizada).
    """
    if not novas:
        return False
    ext = os.path.splitext(file_path)[1].lower()
    try:
        if ext == ".flac":
            audio = FLAC(file_path)
            for chave, valor in novas.items():
                if valor is None:
                    if chave in audio:
                        del audio[chave]
                elif isinstance(valor, list):
                    # Multivalor (restantes da remoção exata) grava
                    # todos os valores, não uma lista dentro da lista.
                    audio[chave] = list(valor)
                else:
                    # Valor único convertido não apaga os outros
                    # valores sincronizados da mesma tag (alternativa
                    # manual em LYRICS/campo fica, sem duplicar).
                    existentes = [str(v) for v in (audio.get(chave) or [])]
                    audio[chave] = (
                        [valor] + [v for v in existentes if v != valor and v.strip()]
                        if len(existentes) > 1
                        else [valor]
                    )
            audio.save()
            return True
        if ext == ".mp3":
            audio_id3 = id3.ID3(file_path)
            for chave, valor in novas.items():
                if valor is None:
                    if chave == "UNSYNCEDLYRICS":
                        for frame in _uslt_principal_primeiro(
                            list(audio_id3.getall("USLT"))
                        ):
                            if str(
                                getattr(frame, "desc", "") or ""
                            ).upper() == "UNSYNCEDLYRICS" and not _tem_sincronia(
                                str(frame.text or "")
                            ):
                                audio_id3.delall(f"USLT:{frame.desc}:{frame.lang}")
                    else:
                        audio_id3.delall(f"TXXX:{chave}")
                        if _CAMPO_RE.fullmatch(chave):
                            # Campo também pode morar em USLT seguinte
                            # ao principal; a remoção só é pedida p/
                            # duplicata exata de valor único (ponte
                            # local) -- principal nunca sai.
                            idioma_campo = chave.removeprefix("LYRICS-").lower()
                            principais = 0
                            for frame in _uslt_principal_primeiro(
                                list(audio_id3.getall("USLT"))
                            ):
                                desc = str(getattr(frame, "desc", "") or "").strip()
                                if desc.upper() == "UNSYNCEDLYRICS":
                                    continue
                                if principais == 0:
                                    principais += 1
                                    continue
                                lang = base_do_uslt(
                                    str(getattr(frame, "lang", "") or "")
                                    .strip()
                                    .lower()
                                )
                                if lang == idioma_campo:
                                    audio_id3.delall(f"USLT:{frame.desc}:{frame.lang}")
                elif chave == "COMMENT":
                    # Um texto por quadro, na ordem coletada: quadro
                    # sem menção ao campo (nota do ouvinte) não é
                    # sobrescrito pelo texto do primeiro.
                    textos_comentario = (
                        list(valor) if isinstance(valor, list) else [valor]
                    )
                    comentarios = audio_id3.getall("COMM")
                    if comentarios:
                        for frame, texto_comentario in zip(
                            comentarios, textos_comentario, strict=False
                        ):
                            frame.text = [texto_comentario]
                    else:
                        audio_id3.delall("TXXX:COMMENT")
                        audio_id3.add(
                            id3.TXXX(
                                encoding=3,
                                desc="COMMENT",
                                text=textos_comentario,
                            )
                        )
                elif chave == "LYRICS":
                    existentes_uslt = _uslt_principal_primeiro(
                        [
                            frame
                            for frame in audio_id3.getall("USLT")
                            if str(getattr(frame, "desc", "") or "").upper()
                            != "UNSYNCEDLYRICS"
                        ]
                    )
                    if existentes_uslt:
                        # Só o principal muda; USLT de tradução (campo
                        # separado) fica como está, nunca apagado.
                        existentes_uslt[0].text = (
                            valor[0] if isinstance(valor, list) else valor
                        )
                    else:
                        audio_id3.add(
                            id3.USLT(
                                encoding=3,
                                lang="eng",
                                desc="",
                                text=valor[0] if isinstance(valor, list) else valor,
                            )
                        )
                elif _CAMPO_RE.fullmatch(chave) and not isinstance(valor, list):
                    # Texto único = substituição de um valor (ex.:
                    # word-sync -> linha), não lista completa:
                    # atualiza só o quadro/TXXX equivalente e
                    # preserva traduções alternativas do mesmo campo.
                    idioma_campo = chave.removeprefix("LYRICS-").lower()
                    linhas_novo = linhas_lrc(valor)

                    def _versos(texto: str) -> list[str]:
                        sincronizados = [
                            _PALAVRA_RE.sub("", verso).strip()
                            for _ms, verso in linhas_lrc(texto)
                        ]
                        if sincronizados:
                            return sincronizados
                        return [
                            linha.strip()
                            for linha in str(texto or "").splitlines()
                            if linha.strip() and not _META_RE.match(linha.strip())
                        ]

                    versos_novo = _versos(valor)

                    def _com_creditos(antigo: str, valor: str = valor) -> str:
                        # Cabeçalho informativo ([by:] etc.) do
                        # valor substituído fica; offset/length não
                        # (timestamps novos vêm de outra fonte).
                        creditos = [
                            linha.strip()
                            for linha in str(antigo or "").splitlines()
                            if _META_RE.match(linha.strip())
                            and not re.match(
                                r"^\[(offset|length):", linha.strip(), re.IGNORECASE
                            )
                            and linha.strip() not in valor
                        ]
                        return "\n".join([*creditos, valor]) if creditos else valor

                    atualizado = False
                    principais = 0
                    for frame in _uslt_principal_primeiro(
                        list(audio_id3.getall("USLT"))
                    ):
                        desc = str(getattr(frame, "desc", "") or "").strip()
                        if desc.upper() == "UNSYNCEDLYRICS":
                            continue
                        if principais == 0:
                            principais += 1
                            continue
                        lang = base_do_uslt(
                            str(getattr(frame, "lang", "") or "").strip().lower()
                        )
                        # USLT genérico não satisfaz variante de
                        # escrita pedida (zh != zh-Hant): só a chave
                        # exata que a leitura atribui ao quadro.
                        if chave != f"LYRICS-{lang.upper()}":
                            continue
                        if str(frame.text or "") == valor:
                            atualizado = True
                            break
                        if linhas_lrc(str(frame.text or "")) == (linhas_novo) or (
                            not _tem_sincronia(str(frame.text or ""))
                            and _versos(str(frame.text or "")) == versos_novo
                        ):
                            frame.text = _com_creditos(str(frame.text or ""))
                            atualizado = True
                            break
                    if not atualizado:
                        for frame in audio_id3.getall(f"TXXX:{chave}"):
                            textos = [str(v) for v in frame.text or []]
                            for indice, texto in enumerate(textos):
                                if (
                                    texto == valor
                                    or linhas_lrc(texto) == linhas_novo
                                    or (
                                        not _tem_sincronia(texto)
                                        and _versos(texto) == versos_novo
                                    )
                                ):
                                    textos[indice] = _com_creditos(texto)
                                    frame.text = textos
                                    atualizado = True
                                    break
                            if atualizado:
                                break
                    if not atualizado:
                        existentes_txxx = audio_id3.getall(f"TXXX:{chave}")
                        if existentes_txxx:
                            frame = existentes_txxx[0]
                            frame.text = [
                                *[str(v) for v in frame.text or []],
                                valor,
                            ]
                        else:
                            audio_id3.add(
                                id3.TXXX(encoding=3, desc=chave, text=[valor])
                            )
                else:
                    valores_campo = list(valor) if isinstance(valor, list) else [valor]
                    if _CAMPO_RE.fullmatch(chave):
                        # Duplicata exata pode morar em USLT seguinte
                        # ao principal e a alternativa em TXXX: remove
                        # só o USLT fora dos restantes, preserva o
                        # principal e a representação da alternativa.
                        idioma_campo = chave.removeprefix("LYRICS-").lower()
                        principais = 0
                        mantidos_uslt: list[str] = []
                        for frame in _uslt_principal_primeiro(
                            list(audio_id3.getall("USLT"))
                        ):
                            desc = str(getattr(frame, "desc", "") or "").strip()
                            if desc.upper() == "UNSYNCEDLYRICS":
                                continue
                            if principais == 0:
                                principais += 1
                                continue
                            lang = base_do_uslt(
                                str(getattr(frame, "lang", "") or "").strip().lower()
                            )
                            if chave == f"LYRICS-{lang.upper()}":
                                if str(frame.text or "") in valores_campo:
                                    mantidos_uslt.append(str(frame.text or ""))
                                else:
                                    audio_id3.delall(f"USLT:{frame.desc}:{frame.lang}")
                        valores_campo = [
                            v for v in valores_campo if v not in mantidos_uslt
                        ]
                    audio_id3.delall(f"TXXX:{chave}")
                    if valores_campo:
                        audio_id3.add(
                            id3.TXXX(
                                encoding=3,
                                desc=chave,
                                text=valores_campo,
                            )
                        )
            audio_id3.save()
            return True
    except Exception as exc:
        logger.debug("Conversão de letra não gravada em %s: %s", file_path, exc)
    return False


def remover_unsynced_plain(file_path: str) -> bool:
    """Tira ``UNSYNCEDLYRICS`` plain se já há principal sincronizada.

    Sem sincronizada embutida, nada é apagado (plain existente é
    preservada até o upgrade seguro). UNSYNCED com timestamps não
    é plain e fica.
    """
    gravada = ler_letra_gravada(file_path)
    if (
        not gravada.get("unsynced")
        or gravada.get("unsynced_preservar")
        or not _tem_sincronia(gravada.get("principal", ""))
    ):
        return False
    # Só sai se a principal sincronizada cobre todos os versos do
    # plain, incluindo repetições: tradução exclusiva guardada em
    # UNSYNCEDLYRICS nunca é apagada por monolíngue/TTML.
    cobertura = _cobertura_textos(linhas_lrc(gravada["principal"]))
    plain = [
        (0, linha.strip())
        for linha in gravada["unsynced"].splitlines()
        if linha.strip() and not linhas_lrc(linha) and not _META_RE.match(linha.strip())
    ]
    if not all(
        cobertura[texto] >= quantidade
        for texto, quantidade in _cobertura_textos(plain).items()
    ):
        return False
    creditos = _creditos_exclusivos(gravada["unsynced"], [gravada["principal"]])
    if creditos:
        valores = [
            valor
            for valor in str(gravada.get("principal_valores") or "").split("\x00")
            if valor.strip()
        ]
        principal_com_credito = "\n".join([*creditos, gravada["principal"]])
        novo_principal: str | list[str] = (
            [
                principal_com_credito,
                *[
                    valor
                    for valor in valores
                    if valor != gravada["principal"] and valor != principal_com_credito
                ],
            ]
            if len(valores) > 1
            else principal_com_credito
        )
        return _gravar_tags_letra(
            file_path, {"LYRICS": novo_principal, "UNSYNCEDLYRICS": None}
        )
    return _gravar_tags_letra(file_path, {"UNSYNCEDLYRICS": None})


def _texto_estruturada(
    letra: Any, *, word_sync: bool = False, com_traducao: bool = True
) -> str:
    """LRC da estruturada: só linhas com tempo, tradução no mesmo ms.

    ``word_sync=false``: linha por linha. ``true``: marcas de
    palavra do original quando a fonte as traz; a tradução entra
    na linha seguinte com o MESMO timestamp da linha original.
    Linha sem tempo (plain dentro do TTML) nunca é gravada.
    """
    linhas: list[str] = []
    for linha in getattr(letra, "linhas", ()) or ():
        if linha.inicio_ms is None or not str(linha.texto or "").strip():
            continue
        ms = max(0, int(linha.inicio_ms))
        palavras = getattr(linha, "palavras", ()) or ()
        if word_sync and palavras:
            corpo = "".join(
                f"{_marca_palavra(max(0, int(p.inicio_ms or ms)))}"
                f"{p.texto}{' ' if p.espaco_apos else ''}"
                for p in palavras
                if str(p.texto or "")
            ).strip()
            if not corpo:
                corpo = str(linha.texto)
        else:
            corpo = _PALAVRA_RE.sub("", str(linha.texto)).strip()
        linhas.append(f"{_marca(ms)}{corpo}")
        traducao = str(getattr(linha, "traducao", "") or "").strip()
        if com_traducao and traducao and traducao != corpo:
            linhas.append(f"{_marca(ms)}{_PALAVRA_RE.sub('', traducao).strip()}")
    return "\n".join(linhas)


def _gravar_sidecar(caminho: str, texto: str) -> bool:
    """Escrita atômica do sidecar (mesma pasta, replace no fim)."""
    from qobuz_dl.letras.lyrics_journal import _write_bytes_atomic

    try:
        _write_bytes_atomic(os.path.realpath(caminho), texto.encode("utf-8"))
        return True
    except OSError as exc:
        logger.debug("Sidecar de letra não gravado em %s: %s", caminho, exc)
        return False


def _estruturada_ttml(texto_ttml: str, idioma_traducao: str) -> Any:
    if not texto_ttml.strip():
        return None
    try:
        from ultra_core.letras.ttml import letra_de_ttml

        return letra_de_ttml(texto_ttml, idioma_traducao=idioma_traducao)
    except Exception:
        return None


def _sem_traducao(letra: Any) -> Any:
    if letra is None or not letra.tem_traducao:
        return letra
    return replace(
        letra,
        linhas=tuple(replace(linha, traducao=None) for linha in letra.linhas),
        idioma_traducao="",
        tipo_traducao="",
    )


def _filtrar_ttml_sincronizado(texto_ttml: str) -> str:
    """TTML original só com versos temporizados, traduções intactas.

    Remove ``<p>`` sem ``begin`` e referências de tradução a esses
    versos; blocos de tradução de todos os idiomas dos versos
    mantidos ficam (não só o idioma configurado).
    """
    try:
        raiz = ET.fromstring(texto_ttml)
    except ET.ParseError:
        return ""
    for prefixo, uri in (
        ("", "http://www.w3.org/ns/ttml"),
        ("itunes", "http://music.apple.com/lyric-ttml-internal"),
        ("ttm", "http://www.w3.org/ns/ttml#metadata"),
    ):
        ET.register_namespace(prefixo, uri)
    removidas: set[str] = set()
    mantidos = 0
    for pai in raiz.iter():
        for filho in list(pai):
            if filho.tag.rsplit("}", 1)[-1] != "p":
                continue
            if filho.get("begin"):
                mantidos += 1
                continue
            for chave in (
                "{http://music.apple.com/lyric-ttml-internal}key",
                "{http://www.w3.org/XML/1998/namespace}id",
                "key",
            ):
                if filho.get(chave):
                    removidas.add(str(filho.get(chave)))
            pai.remove(filho)
    if not mantidos:
        return ""
    if removidas:
        for pai in raiz.iter():
            for filho in list(pai):
                if filho.tag.rsplit("}", 1)[-1] == "text" and (
                    filho.get("for") in removidas
                ):
                    pai.remove(filho)
    return ET.tostring(raiz, encoding="unicode")


def _mesclar_traducao_ttml(
    texto_ttml: str, pares: list[tuple[int, str, str]], idioma_traducao: str
) -> str:
    """TTML filtrado + tradução do LRC, preservando spans de palavra."""
    filtrado = _filtrar_ttml_sincronizado(texto_ttml)
    if not filtrado or not pares or not idioma_traducao:
        return ""
    try:
        raiz = ET.fromstring(filtrado)
    except ET.ParseError:
        return ""
    ns = "http://www.w3.org/ns/ttml"
    ns_itunes = "http://music.apple.com/lyric-ttml-internal"
    ET.register_namespace("", ns)
    ET.register_namespace("itunes", ns_itunes)
    ET.register_namespace("ttm", "http://www.w3.org/ns/ttml#metadata")

    def _local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1]

    def _achar(pai: Any, nome: str) -> Any:
        for filho in pai:
            if _local(filho.tag) == nome:
                return filho
        return None

    def _criar(pai: Any, nome: str, namespace: str = ns) -> Any:
        filho = _achar(pai, nome)
        if filho is None:
            filho = ET.SubElement(pai, f"{{{namespace}}}{nome}")
        return filho

    head = _achar(raiz, "head")
    if head is None:
        head = ET.Element(f"{{{ns}}}head")
        raiz.insert(0, head)
    metadata = _criar(head, "metadata")
    itunes_meta = _criar(metadata, "iTunesMetadata", ns_itunes)
    translations = _criar(itunes_meta, "translations", ns_itunes)
    translation = None
    for filho in translations:
        if _local(filho.tag) == "translation" and (
            filho.get("{http://www.w3.org/XML/1998/namespace}lang") == idioma_traducao
        ):
            translation = filho
            break
    if translation is None:
        translation = ET.SubElement(
            translations, f"{{{ns_itunes}}}translation", {"type": "subtitle"}
        )
        translation.set("{http://www.w3.org/XML/1998/namespace}lang", idioma_traducao)
    versos = [
        elemento
        for elemento in raiz.iter()
        if _local(elemento.tag) == "p" and elemento.get("begin")
    ]

    def _begin_ms(valor: str) -> int | None:
        partes = valor.strip().split(":")
        try:
            if len(partes) == 1:
                return int(float(partes[0].removesuffix("s")) * 1000)
            segundos = float(partes[-1])
            minutos = int(partes[-2])
            horas = int(partes[-3]) if len(partes) > 2 else 0
            return int(((horas * 60 + minutos) * 60 + segundos) * 1000)
        except ValueError:
            return None

    def _chave(verso: Any) -> str:
        return (
            verso.get(f"{{{ns_itunes}}}key")
            or verso.get("{http://www.w3.org/XML/1998/namespace}id")
            or verso.get("key")
            or ""
        )

    reservadas = {_chave(verso) for verso in versos if _chave(verso)}
    # xml:id é único no documento inteiro, mesmo quando a chave
    # preferida do verso é itunes:key.
    reservadas.update(
        str(elemento.get("{http://www.w3.org/XML/1998/namespace}id"))
        for elemento in raiz.iter()
        if elemento.get("{http://www.w3.org/XML/1998/namespace}id")
    )
    pais = {filho: pai for pai in raiz.iter() for filho in pai}

    def idioma_efetivo(elemento: Any) -> str:
        atual = elemento
        while atual is not None:
            idioma = atual.get("{http://www.w3.org/XML/1998/namespace}lang")
            if idioma:
                return str(idioma).lower()
            atual = pais.get(atual)
        return ""

    def normalizar(texto: str, idioma: str) -> str:
        texto = unicodedata.normalize("NFC", texto)
        if idioma.split("-")[0] in ("tr", "az"):
            texto = texto.replace("İ", "i").replace("I", "ı")
        return re.sub(
            r"[^\w\u0300-\u036f\u3099\u309a]+",
            " ",
            texto.lower(),
            flags=re.UNICODE,
        ).strip()

    usados: set[int] = set()
    for ms_par, original, traducao in pares:
        candidatos = []
        for indice, verso in enumerate(versos):
            if indice in usados:
                continue
            texto_verso = " ".join("".join(verso.itertext()).split())
            # Pontuação/caixa divergentes não descartam a mesclagem
            # (perderia os tempos por palavra dos versos certos).
            idioma_verso = idioma_efetivo(verso)
            if not normalizar(original, idioma_verso) or normalizar(
                texto_verso, idioma_verso
            ) != normalizar(original, idioma_verso):
                continue
            begin = _begin_ms(str(verso.get("begin") or ""))
            distancia = abs(begin - ms_par) if begin is not None else 10**9
            candidatos.append((distancia, indice, verso))
        if not candidatos:
            return ""
        candidatos.sort(key=lambda item: item[0])
        if len(candidatos) > 1 and candidatos[0][0] == candidatos[1][0]:
            return ""
        _distancia, indice, alvo = candidatos[0]
        usados.add(indice)
        chave = _chave(alvo)
        if not chave:
            numero = 1
            while f"L{numero}" in reservadas:
                numero += 1
            chave = f"L{numero}"
            reservadas.add(chave)
            alvo.set("{http://www.w3.org/XML/1998/namespace}id", chave)
        if any(
            _local(filho.tag) == "text" and filho.get("for") == chave
            for filho in translation
        ):
            continue
        texto = ET.SubElement(translation, f"{{{ns_itunes}}}text", {"for": chave})
        texto.text = traducao
    return ET.tostring(raiz, encoding="unicode")


def _separar_pares(
    linhas: list[tuple[int, str]],
) -> tuple[list[tuple[int, str]], list[tuple[int, str]]] | None:
    """Bilíngue intercalada -> (original, tradução), ou ``None``.

    Par é dois versos diferentes consecutivos no mesmo timestamp;
    verso sem par fica no original. Mais de dois versos no mesmo
    timestamp é ambíguo: nada é separado (nunca perder verso).
    """
    original: list[tuple[int, str]] = []
    traducao: list[tuple[int, str]] = []
    indice = 0
    while indice < len(linhas):
        ms, texto = linhas[indice]
        if indice + 1 < len(linhas) and linhas[indice + 1][0] == ms:
            if indice + 2 < len(linhas) and linhas[indice + 2][0] == ms:
                return None
            _ms_par, texto_par = linhas[indice + 1]
            original.append((ms, texto))
            if texto_par != texto:
                traducao.append((ms, texto_par))
            indice += 2
        else:
            original.append((ms, texto))
            indice += 1
    if not traducao:
        return None
    return original, traducao


def _valores_campo(file_path: str) -> dict[str, list[str]]:
    """Todos os valores ``LYRICS-<LANG>`` gravados (FLAC/MP3).

    Multivalor importa na remoção exata: alternativa diferente no
    mesmo campo (ou outro idioma) nunca sai junto com a duplicata.
    MP3: TXXX do campo + USLT seguintes ao principal.
    """
    valores: dict[str, list[str]] = {}
    ext = os.path.splitext(file_path)[1].lower()
    try:
        if ext == ".flac":
            audio = FLAC(file_path)
            tags_flac: Any = audio.tags or {}
            for chave, lista in tags_flac.items():
                nome = str(chave).upper()
                if _CAMPO_RE.fullmatch(nome):
                    valores[nome] = [str(v) for v in lista if str(v).strip()]
        elif ext == ".mp3":
            audio_id3 = id3.ID3(file_path)
            principais = 0
            for uslt in _uslt_principal_primeiro(audio_id3.getall("USLT")):
                desc = str(getattr(uslt, "desc", "") or "").strip()
                if desc.upper() == "UNSYNCEDLYRICS":
                    continue
                if principais == 0:
                    principais += 1
                    continue
                idioma = base_do_uslt(
                    str(getattr(uslt, "lang", "") or "").strip().lower()
                )
                if idioma and str(uslt.text or "").strip():
                    valores.setdefault(f"LYRICS-{idioma.upper()}", []).append(
                        str(uslt.text)
                    )
            for txxx in audio_id3.getall("TXXX"):
                desc = str(getattr(txxx, "desc", "") or "").upper()
                if _CAMPO_RE.fullmatch(desc):
                    valores.setdefault(desc, []).extend(
                        str(v) for v in txxx.text if str(v).strip()
                    )
    except Exception as exc:
        logger.debug("Campos de tradução ilegíveis em %s: %s", file_path, exc)
    return {nome: lista for nome, lista in valores.items() if lista}


def _campo_exato(texto_campo: str, traducao: list[tuple[int, str]]) -> bool:
    """Campo é exatamente a tradução (tempos e versos, sem perda).

    Word-sync só no campo não é exato: as marcas de palavra do
    campo não estão na tradução da principal e seriam perdidas.
    """
    if not traducao or not _tem_sincronia(texto_campo):
        return False
    # Todo o conteúdo precisa estar representado: linha plain
    # exclusiva no campo (sem timestamp) não está na tradução
    # sincronizada da principal e seria perdida na remoção.
    for linha in str(texto_campo or "").splitlines():
        texto = linha.strip()
        if texto and not _META_RE.match(texto) and not _MARCA_RE.search(texto):
            return False
    return linhas_lrc(texto_campo, word_sync=True) == traducao


def _campos_do_idioma(
    valores: dict[str, list[str]], idioma: str
) -> dict[str, list[str]]:
    """Só campos compatíveis com o idioma da tradução principal.

    Outro idioma com o mesmo verso não é duplicata. Sem idioma
    gravado, só o campo único é identificável.
    """
    partes = str(idioma or "").lower().split("+")
    trad = partes[1] if len(partes) > 1 and partes[1] else ""
    if not trad:
        return valores if len(valores) == 1 else {}
    sub = trad.split("-")
    sufixo = trad.upper() if len(sub) > 1 and len(sub[1]) == 4 else sub[0].upper()
    return (
        {f"LYRICS-{sufixo}": valores[f"LYRICS-{sufixo}"]}
        if (f"LYRICS-{sufixo}" in valores)
        else {}
    )


def _comentario_sem_campo(file_path: str, nomes: list[str]) -> list[str] | None:
    """COMMENT sem a menção ``campo LYRICS-<LANG>`` removido.

    Ponte local (núcleo antigo sem ``remover_campo_da_linha``): campo
    que saiu não pode continuar nomeado no slot da letra.
    """
    valores: list[str] = []
    ext = os.path.splitext(file_path)[1].lower()
    try:
        if ext == ".flac":
            valores = [str(v) for v in (FLAC(file_path).get("COMMENT") or [])]
        elif ext == ".mp3":
            audio_id3 = id3.ID3(file_path)
            valores = [
                str(texto)
                for frame in audio_id3.getall("COMM")
                for texto in (frame.text or [])
            ] or [
                str(texto)
                for frame in audio_id3.getall("TXXX")
                if str(getattr(frame, "desc", "") or "").upper() == "COMMENT"
                for texto in (frame.text or [])
            ]
    except Exception:
        return None
    if not valores:
        return None
    novos = []
    for texto in valores:
        novo = texto
        for nome in nomes:
            novo = re.sub(rf",\s*campo\s+{re.escape(nome)}\b", "", novo)
            novo = re.sub(rf"campo\s+{re.escape(nome)}\s*,\s*", "", novo)
            novo = re.sub(rf"\(\s*campo\s+{re.escape(nome)}\s*\)", "", novo)
        novos.append(re.sub(r"\s+\)", ")", novo).strip())
    return novos if novos != valores else None


def _remover_campo_exato(file_path: str, *, word_sync: bool) -> bool:
    """Remove só a duplicata exata do campo (juntas + ``--force``).

    Com o núcleo novo, o plano dele decide (multivalor, outro
    idioma, USLT/freeform e sufixo do COMMENT preservados). Sem
    ele, a ponte local só remove campo de valor único exatamente
    igual à tradução intercalada na principal final.
    """
    gravada = ler_letra_gravada(file_path)
    principal = linhas_lrc(gravada["principal"], word_sync=True)
    pares = _separar_pares(principal)
    if pares is None:
        return False
    _original, traducao = pares
    valores = _valores_campo(file_path)
    if not valores:
        return False
    plano_remocao_campo_exato: Any = None
    remover_campo_da_linha: Any = None
    OpcoesTags: Any = None
    gravar_tags: Any = None
    ler_tags: Any = None
    try:
        from ultra_core.letras import comentario as _comentario_mod
        from ultra_core.letras import ttml as _ttml_mod

        _remover_campo_da_linha = getattr(
            _comentario_mod, "remover_campo_da_linha", None
        )
        _plano_remocao = getattr(_ttml_mod, "plano_remocao_campo_exato", None)
        if _remover_campo_da_linha is None or _plano_remocao is None:
            raise ImportError("núcleo sem plano de remoção de campo")
        from ultra_core.tags.escrita import OpcoesTags as _OpcoesTags
        from ultra_core.tags.escrita import gravar_tags as _gravar_tags
        from ultra_core.tags.escrita import ler_tags as _ler_tags

        plano_remocao_campo_exato = _plano_remocao
        remover_campo_da_linha = _remover_campo_da_linha
        OpcoesTags = _OpcoesTags
        gravar_tags = _gravar_tags
        ler_tags = _ler_tags
    except Exception:
        pass
    if plano_remocao_campo_exato is not None:
        try:
            tags = ler_tags(file_path)
            campos = {
                chave: [v for v in lista if v.strip()]
                for chave, lista in tags.items()
                if _CAMPO_RE.fullmatch(chave) and any(v.strip() for v in lista)
            }
            plano = plano_remocao_campo_exato(
                campos, gravada["principal"], gravada["idioma"]
            )
            if not plano:
                # Sem idioma gravado o plano do núcleo não prova;
                # a prova local continua valendo: filtra só os
                # valores exatamente iguais à tradução da
                # principal e regrava os restantes (multivalor
                # incluso), sem tocar outro campo/idioma.
                novas_locais: dict[str, Any] = {}
                for nome, lista in _campos_do_idioma(
                    valores, gravada["idioma"]
                ).items():
                    restantes = [v for v in lista if not _campo_exato(v, traducao)]
                    if len(restantes) != len(lista):
                        novas_locais[nome] = restantes or None
                if not novas_locais:
                    return False
                removidos = [n for n, v in novas_locais.items() if v is None]
                if removidos:
                    comentario = _comentario_sem_campo(file_path, removidos)
                    if comentario is not None:
                        novas_locais["COMMENT"] = comentario
                return _gravar_tags_letra(file_path, novas_locais)
            restantes_plano = {
                chave: plano.get(chave, lista) for chave, lista in campos.items()
            }
            novas: dict[str, Any] = {
                chave: lista for chave, lista in plano.items() if lista
            }
            remover = {chave for chave, lista in plano.items() if not lista}
            if not any(restantes_plano.values()):
                comentario = tags.get("COMMENT", [])
                if comentario:
                    texto = "\n".join(comentario)
                    sem_campo = texto
                    for chave in plano:
                        sem_campo = remover_campo_da_linha(sem_campo, chave)
                    if sem_campo != texto:
                        novas["COMMENT"] = sem_campo
            gravar_tags(
                file_path,
                novas,
                opcoes=OpcoesTags(
                    remover_chaves=remover,
                    lyrics_word_sync=word_sync,
                    lyrics_separate_translation=True,
                    lyrics_preserve_field_values=True,
                ),
            )
            return True
        except Exception as exc:
            logger.debug("Remoção exata do campo falhou em %s: %s", file_path, exc)
            return False
    # Ponte local (núcleo antigo): filtra só os valores
    # exatamente iguais e regrava os restantes.
    novas_locais = {}
    for nome, lista in _campos_do_idioma(valores, gravada["idioma"]).items():
        restantes = [v for v in lista if not _campo_exato(v, traducao)]
        if len(restantes) != len(lista):
            novas_locais[nome] = restantes or None
    if not novas_locais:
        return False
    removidos = [nome for nome, valor in novas_locais.items() if valor is None]
    if removidos:
        comentario = _comentario_sem_campo(file_path, removidos)
        if comentario is not None:
            novas_locais["COMMENT"] = comentario
    return _gravar_tags_letra(file_path, novas_locais)


def converter_letra_existente(
    file_path: str,
    *,
    formato: str,
    local: str,
    word_sync: bool = False,
    idioma_alvo: str = "pt",
    only_synced: bool = True,
    metadados: dict[str, bool] | None = None,
    criar_campo_ausente: bool = False,
    layout: str = "juntas",
    forcar: bool = False,
    migrar_layout: bool = False,
    remover_campo_exato: bool = False,
) -> tuple[bool, str]:
    """Completa/sobe os destinos escolhidos da letra já gravada.

    Devolve ``(alterou, descrição)``. Não busca rede e não toca
    destino fora da matriz ``formato`` x ``local``. Só sincronizada
    é gravada: ``only_synced`` é aceito por compatibilidade, mas
    ``False`` antigo não reabre plain. Plain (principal, campo,
    sidecar, TTML ou ``UNSYNCEDLYRICS``) só é substituída/removida
    quando há substituta sincronizada p/ aquele destino escolhido;
    sem sincronizada, nada é gravado nem apagado.

    ``layout`` é o ``lyrics_translation_layout``: juntas (padrão,
    principal intercalada mesmo timestamp -- padrão de fato dos
    players; nenhum player comum lê ``LYRICS-<LANG>``) ou
    separadas (opt-in: ``LYRICS`` só original, campo só tradução,
    invisível na maioria dos players). Migração da representação
    já gravada só com ``forcar``/``migrar_layout`` (entrega nova);
    sem isso o upgrade nasce no layout e o resto fica como está.
    ``remover_campo_exato`` (juntas) tira só a duplicata exatamente
    igual à tradução da principal -- o ``--force``, ou o campo que
    a entrega acabou de criar; existente sem force fica.
    """
    separadas = str(layout or "").strip().lower() == "separadas"
    only_synced = True  # regra absoluta: false antigo não reabre plain
    _word_sync_bruto: Any = word_sync
    word_sync = (
        _word_sync_bruto.strip().lower() in ("true", "1", "yes", "on", "sim")
        if isinstance(_word_sync_bruto, str)
        else bool(_word_sync_bruto)
    )
    quer_lrc_emb = formato in ("lrc", "ambos") and local in ("embutida", "ambos")
    quer_lrc_arq = formato in ("lrc", "ambos") and local in ("arquivo", "ambos")
    quer_ttml_emb = formato in ("ttml", "ambos") and local in ("embutida", "ambos")
    quer_ttml_arq = formato in ("ttml", "ambos") and local in ("arquivo", "ambos")
    if not (quer_lrc_emb or quer_lrc_arq or quer_ttml_emb or quer_ttml_arq):
        return False, ""

    gravada = ler_letra_gravada(file_path)
    if metadados is not None:
        metadados["ttml_derivado_de_lrc"] = False
    base = os.path.splitext(file_path)[0]
    caminho_lrc = f"{base}.lrc"
    caminho_ttml = f"{base}.ttml"
    sidecar_lrc = _ler_texto(caminho_lrc)
    sidecar_ttml = _ler_texto(caminho_ttml)
    ttml_origem = ""
    ttml_misto_origem = ""
    ttml_misto_bilingue = False
    offset_colapsou_principal = _offset_colapsou_versos(gravada["principal"])
    offset_colapsou_sidecar = _offset_colapsou_versos(sidecar_lrc)
    bilingue_sidecar = re.search(
        r"\[lyrics_bilingual:\s*([01])\s*\]", sidecar_lrc, re.IGNORECASE
    )
    sidecar_explicitamente_mono = (
        bilingue_sidecar is not None and bilingue_sidecar.group(1) == "0"
    )
    idioma_campo = (
        gravada["campo_nome"].removeprefix("LYRICS-").lower()
        if gravada["campo_nome"]
        else ""
    )
    # ``idioma_alvo`` vazio = tradução desligada (fetch_translation=
    # false): campo separado/TTML traduzido não são incorporados à
    # principal; bilíngue já intercalada é só preservada/normalizada.
    quer_traducao = bool(str(idioma_alvo or "").strip())
    alvo = str(idioma_alvo or "").strip().lower() if quer_traducao else ""
    campo_compativel = bool(
        quer_traducao and idioma_campo and _idioma_compativel(alvo, idioma_campo)
    )
    idioma_campo_traducao = idioma_campo if campo_compativel else ""

    principal = linhas_lrc(gravada["principal"], word_sync=word_sync)
    campo = linhas_lrc(gravada["campo_texto"], word_sync=word_sync)
    campo_traducao = campo if campo_compativel else []
    do_sidecar = linhas_lrc(sidecar_lrc, word_sync=word_sync)
    idioma_sidecar = ""
    m = re.search(r"\[la:\s*([a-zA-Z+\-]+)\s*\]", sidecar_lrc)
    if m:
        idioma_sidecar = m.group(1).strip().lower()
    bilingue_marcado_sidecar = bool(
        not sidecar_explicitamente_mono
        and (
            (bilingue_sidecar is not None and bilingue_sidecar.group(1) == "1")
            or "+" in idioma_sidecar
        )
    )
    idioma_sidecar_compativel = (
        not quer_traducao
        or not idioma_sidecar
        or any(
            _idioma_compativel(alvo, parte)
            for parte in idioma_sidecar.split("+")
            if parte
        )
    )
    fontes_embutidas = [principal, *([campo_traducao] if campo_traducao else [])]
    textos_embutidos = _cobertura_combinada(fontes_embutidas)
    textos_sidecar = _cobertura_textos(do_sidecar)
    sidecar_cobre_embutida = not textos_embutidos or all(
        textos_sidecar[texto] >= quantidade
        for texto, quantidade in textos_embutidos.items()
    )
    sidecar_pode_priorizar = (
        not textos_embutidos
        or sidecar_cobre_embutida
        or len(do_sidecar) >= sum(textos_embutidos.values())
    )
    bilingue_marcado_principal = gravada["bilingue"] == "1" or "+" in gravada["idioma"]
    principal_pode_inferir_bilingue = (
        gravada["bilingue"] != "0" and not offset_colapsou_principal
    )
    sidecar_pode_inferir_bilingue = (
        not offset_colapsou_sidecar and not sidecar_explicitamente_mono
    )
    fontes_para_completar = _fontes_para_completar_lrc(
        principal,
        campo_traducao,
        bilingue_marcado=bilingue_marcado_principal,
        principal_pode_inferir_bilingue=principal_pode_inferir_bilingue,
        quer_traducao=quer_traducao,
        word_sync=word_sync,
    )

    # Melhor texto bilíngue sincronizado derivável do que já existe,
    # na ordem: TTML embutido, TTML sidecar, principal+campo separado,
    # sidecar .lrc bilíngue, principal bilíngue (timestamps a corrigir).
    bilingue: str | None = None
    idioma_bilingue = ""
    bilingue_de_campo = False
    estruturada: Any = None
    estruturada_lrc: Any = None
    offset_colapsou_origem = False
    for texto_ttml in (gravada["ttml_embutido"], sidecar_ttml):
        candidata = _estruturada_ttml(texto_ttml, alvo)
        if candidata is None:
            continue
        if not candidata.sincronizada:
            # TTML plain nunca é fonte nem origem p/ outro destino.
            continue
        if all(linha.inicio_ms is not None for linha in candidata.linhas):
            if not ttml_origem:
                ttml_origem = texto_ttml
        elif not ttml_misto_origem:
            # Misto: filtra o XML original (traduções de todos os
            # idiomas dos versos mantidos ficam).
            ttml_misto_origem = texto_ttml
            ttml_misto_bilingue = bool(candidata.bilingue)
        estruturada = estruturada or candidata
        if estruturada_lrc is None:
            estruturada_lrc = candidata if quer_traducao else _sem_traducao(candidata)
        if candidata.bilingue and quer_traducao:
            bilingue = (
                _texto_estruturada(candidata, word_sync=word_sync, com_traducao=True)
                or None
            )
            idioma_bilingue = "+".join(
                parte
                for parte in (
                    candidata.idioma_original,
                    candidata.idioma_traducao,
                )
                if parte
            )
            estruturada = candidata
            break
    if (
        bilingue is None
        and do_sidecar
        and sidecar_pode_priorizar
        and not sidecar_explicitamente_mono
        and idioma_sidecar_compativel
        and "+" in idioma_sidecar
    ):
        # A marca de idioma identifica pares explícitos; prefira esse
        # LRC alinhado se não for menos completo que a fonte embutida.
        normalizado = normalizar_bilingue(do_sidecar, word_sync=word_sync)
        if normalizado:
            linhas_sidecar = linhas_lrc(normalizado, word_sync=word_sync)
            if not sidecar_cobre_embutida:
                linhas_sidecar = _completar_lrc(
                    linhas_sidecar,
                    fontes_para_completar,
                )
            bilingue = _texto_linhas(linhas_sidecar)
            idioma_bilingue = idioma_sidecar
            offset_colapsou_origem = offset_colapsou_sidecar
    if (
        bilingue is None
        and quer_traducao
        and principal
        and campo_traducao
        and not tem_timestamps_iguais(principal)
    ):
        # Estado separadas: principal só original (marcada bilíngue
        # porque a tradução existe no campo) + campo só tradução.
        # Se os versos do campo não estão na principal, ela é
        # monolíngue e o par é principal+campo -- tratar a
        # principal como bilíngue emparelharia original com
        # original. Campo já contido na principal é o estado
        # juntas com timestamps diferentes: aí vale o ramo abaixo.
        textos_principal = _cobertura_textos(principal)
        textos_campo = _cobertura_textos(campo_traducao)
        if not all(
            textos_principal[texto] >= quantidade
            for texto, quantidade in textos_campo.items()
        ):
            bilingue = intercalar(principal, campo_traducao)
            if bilingue:
                bilingue_de_campo = True
                original = gravada["idioma"].split("+")[0]
                idioma_bilingue = "+".join(
                    parte for parte in (original, idioma_campo_traducao) if parte
                )
                offset_colapsou_origem = offset_colapsou_principal
    if (
        bilingue is None
        and principal
        and (
            bilingue_marcado_principal
            or (principal_pode_inferir_bilingue and tem_timestamps_iguais(principal))
        )
    ):
        # Principal já bilíngue: reutiliza os pares dela; intercalar o
        # campo separado de novo duplicaria cada verso traduzido.
        bilingue = normalizar_bilingue(principal, word_sync=word_sync)
        if bilingue:
            idioma_bilingue = gravada["idioma"]
            offset_colapsou_origem = offset_colapsou_principal
    if bilingue is None and quer_traducao and principal and campo_traducao:
        bilingue = intercalar(principal, campo_traducao)
        if bilingue:
            bilingue_de_campo = True
            original = gravada["idioma"].split("+")[0]
            idioma_bilingue = "+".join(
                parte for parte in (original, idioma_campo_traducao) if parte
            )
            offset_colapsou_origem = offset_colapsou_principal
    if (
        bilingue is None
        and do_sidecar
        and sidecar_pode_priorizar
        and not sidecar_explicitamente_mono
        and idioma_sidecar_compativel
        and (
            (sidecar_pode_inferir_bilingue and tem_timestamps_iguais(do_sidecar))
            or "+" in idioma_sidecar
            # A marca bilíngue é da principal: só vale p/ o sidecar
            # quando ele é a única letra (senão sidecar monolíngue
            # viraria par original/tradução).
            or (bilingue_marcado_principal and not principal)
        )
    ):
        normalizado = normalizar_bilingue(do_sidecar, word_sync=word_sync)
        if normalizado:
            linhas_sidecar = linhas_lrc(normalizado, word_sync=word_sync)
            if not sidecar_cobre_embutida:
                linhas_sidecar = _completar_lrc(
                    linhas_sidecar,
                    fontes_para_completar,
                )
            bilingue = _texto_linhas(linhas_sidecar)
            idioma_bilingue = idioma_sidecar or gravada["idioma"]
            offset_colapsou_origem = offset_colapsou_sidecar
    if (
        bilingue is None
        and principal
        and (
            bilingue_marcado_principal
            or (principal_pode_inferir_bilingue and tem_timestamps_iguais(principal))
        )
    ):
        bilingue = normalizar_bilingue(principal, word_sync=word_sync)
        if bilingue:
            idioma_bilingue = gravada["idioma"]
            offset_colapsou_origem = offset_colapsou_principal

    # Melhor monolíngue sincronizada p/ preencher destino vazio.
    monolingue: str | None = None
    if principal:
        monolingue = _texto_linhas(principal)
        offset_colapsou_origem = offset_colapsou_principal
    elif do_sidecar:
        monolingue = _texto_linhas(do_sidecar)
        offset_colapsou_origem = offset_colapsou_sidecar
    elif estruturada_lrc is not None and estruturada_lrc.sincronizada:
        if word_sync:
            monolingue = (
                _texto_estruturada(estruturada_lrc, word_sync=True, com_traducao=False)
                or None
            )
        else:
            # Formato do núcleo (.000) só com linhas sincronizadas;
            # linha plain do TTML nunca entra na principal.
            from ultra_core.letras.ttml import texto_principal_lrc

            filtrada = replace(
                estruturada_lrc,
                linhas=tuple(
                    linha
                    for linha in estruturada_lrc.linhas
                    if linha.inicio_ms is not None and linha.texto
                ),
            )
            monolingue = texto_principal_lrc(filtrada) or None
    if only_synced and not (bilingue or monolingue):
        return False, ""
    melhor_lrc = bilingue or monolingue
    if not melhor_lrc:
        return False, ""
    if bilingue and principal:
        # O LRC existente é a referência temporal também quando o destino
        # é a tag embutida. Um TTML com os mesmos versos pode ter outro
        # relógio; ele só acrescenta a tradução, não substitui a sync do LRC.
        melhor_lrc = _alinhar_bilingue_a_original(
            bilingue,
            principal,
            word_sync=word_sync,
            original_bilingue=(
                bilingue_marcado_principal
                or (
                    principal_pode_inferir_bilingue and tem_timestamps_iguais(principal)
                )
            )
            and not bilingue_de_campo,
        )

    if word_sync and melhor_lrc and not _PALAVRA_RE.search(melhor_lrc):
        # Principal/sidecar só por linha sobe p/ palavra usando
        # TTML/estruturada ou sidecar/principal word já existentes,
        # sem perder cobertura; tradução segue no mesmo timestamp.
        cobertura_melhor = _cobertura_textos(linhas_lrc(melhor_lrc, word_sync=True))
        candidatas_word: list[str] = []
        if estruturada_lrc is not None and estruturada_lrc.sincronizada:
            candidatas_word.append(
                _texto_estruturada(
                    estruturada_lrc,
                    word_sync=True,
                    com_traducao=bool(bilingue),
                )
            )
        for bruto in (sidecar_lrc, gravada["principal"]):
            if bruto and _PALAVRA_RE.search(bruto):
                linhas_brutas = linhas_lrc(bruto, word_sync=True)
                if bilingue:
                    normalizado = normalizar_bilingue(linhas_brutas, word_sync=True)
                    if normalizado:
                        candidatas_word.append(normalizado)
                else:
                    candidatas_word.append(_texto_linhas(linhas_brutas))
        for candidata_word in candidatas_word:
            if not candidata_word or not _PALAVRA_RE.search(candidata_word):
                continue
            # Relógio do destino manda: TTML/sidecar com outro
            # relógio é alinhado verso a verso (palavras deslocam
            # junto), nunca substitui os tempos ajustados do LRC.
            candidata_word = _alinhar_bilingue_a_original(
                candidata_word,
                linhas_lrc(melhor_lrc, word_sync=True),
                word_sync=True,
                # Referência já normalizada: não reaplicar a
                # heurística de pares (verso sem tradução próximo
                # de outro original não vira tradução dele).
                original_bilingue=False,
            )
            cobertura_word = _cobertura_textos(
                linhas_lrc(candidata_word, word_sync=True)
            )
            if all(
                cobertura_word[texto] >= quantidade
                for texto, quantidade in cobertura_melhor.items()
            ):
                melhor_lrc = candidata_word
                if bilingue:
                    bilingue = candidata_word
                break

    alteracoes: list[str] = []
    novas_tags: dict[str, Any] = {}

    def _precisa_subir(
        atual: list[tuple[int, str]], *, marcado_bilingue: bool = False
    ) -> bool:
        """Só promove uma candidata que preserve toda a cobertura atual."""
        if not atual:
            return True
        if bilingue:
            atual_textos = _cobertura_textos(atual)
            candidata_textos = _cobertura_textos(
                linhas_lrc(bilingue, word_sync=word_sync)
            )
            # Uma correção de timestamp não justifica trocar a letra atual
            # por outra com os mesmos versos; promove apenas conteúdo que
            # contém tudo que já existe e acrescenta linhas/traduções. A
            # exceção é a principal já marcada bilíngue com tempos separados:
            # ela pode ser normalizada sem alterar os textos.
            preserva = all(
                candidata_textos[texto] >= quantidade
                for texto, quantidade in atual_textos.items()
            )
            adiciona_conteudo = sum(candidata_textos.values()) > sum(
                atual_textos.values()
            )
            normaliza_pares_marcados = (
                marcado_bilingue
                and candidata_textos == atual_textos
                and not tem_timestamps_iguais(atual)
            )
            sobe_word = bool(
                word_sync
                and preserva
                and _PALAVRA_RE.search(bilingue)
                and not any(_PALAVRA_RE.search(texto) for _ms, texto in atual)
            )
            return preserva and (
                adiciona_conteudo or normaliza_pares_marcados or sobe_word
            )
        if word_sync and melhor_lrc and _PALAVRA_RE.search(melhor_lrc):
            if any(_PALAVRA_RE.search(texto) for _ms, texto in atual):
                return False
            atual_textos = _cobertura_textos(atual)
            candidata_textos = _cobertura_textos(linhas_lrc(melhor_lrc, word_sync=True))
            return all(
                candidata_textos[texto] >= quantidade
                for texto, quantidade in atual_textos.items()
            )
        return False

    # Principal plain (ex.: bilíngue sem tempos) só sai se a
    # sincronizada cobre todos os versos dela; sidecar monolíngue
    # da tradução não apaga o original plain embutido.
    plain_principal = [
        (0, linha.strip())
        for fonte_plain in (
            gravada["principal"],
            gravada.get("principal_plain", "")
            if _tem_sincronia(gravada["principal"])
            else "",
        )
        for linha in str(fonte_plain or "").splitlines()
        if linha.strip() and not linhas_lrc(linha) and not _META_RE.match(linha.strip())
    ]
    cobertura_melhor = _cobertura_textos(linhas_lrc(melhor_lrc, word_sync=word_sync))
    plain_coberta = all(
        cobertura_melhor[texto] >= quantidade
        for texto, quantidade in _cobertura_textos(plain_principal).items()
    )
    principal_bilingue_existente = bool(
        principal
        and (
            bilingue_marcado_principal
            or (principal_pode_inferir_bilingue and tem_timestamps_iguais(principal))
        )
    )
    if quer_lrc_emb and separadas and bilingue and plain_coberta:
        # Separadas (opt-in): LYRICS só original, LYRICS-<LANG> só
        # tradução, sem duplicar. Migração da principal já juntas
        # só com --force/entrega nova; upgrade (principal ainda
        # monolíngue/vazia/plain) já nasce separada. Campo existente
        # diferente (alternativa) bloqueia sem perda: nada muda.
        pares = _separar_pares(linhas_lrc(melhor_lrc, word_sync=word_sync))
        partes_idioma = idioma_bilingue.split("+")
        idioma_trad = (
            partes_idioma[1].lower()
            if len(partes_idioma) > 1 and partes_idioma[1]
            else idioma_campo_traducao
            or str(getattr(estruturada, "idioma_traducao", "") or "").lower()
            or alvo
        )
        pode_migrar = bool(forcar or migrar_layout or not principal_bilingue_existente)
        if pares is not None and principal_bilingue_existente:
            # Principal bilíngue completa vence fonte parcial
            # (TTML com outro relógio/cobertura menor): os pares
            # dela mandam nos tempos e na cobertura do campo.
            normalizada = normalizar_bilingue(principal, word_sync=word_sync)
            pares_principal = (
                _separar_pares(linhas_lrc(normalizada, word_sync=word_sync))
                if normalizada
                else None
            )
            partes_principal = gravada["idioma"].split("+")
            idioma_principal = (
                partes_principal[1].lower()
                if len(partes_principal) > 1 and partes_principal[1]
                else ""
            )
            if (
                pares_principal is not None
                and idioma_principal
                and (_idioma_compativel(alvo, idioma_principal))
            ):
                # A tradução já intercalada na LRC é a que sai da
                # principal: TTML de mesmo idioma/quantidade não a
                # substitui (o TTML fica gravado, sem perda).
                pares = pares_principal
                idioma_trad = idioma_principal
            elif pares_principal is not None and not idioma_principal:
                # Sem idioma gravado, só troca se os textos provam
                # ser a mesma tradução; conflito (LRC espanhola x
                # TTML português) não rotula nem perde: não migra.
                def _sem_marcas(texto: str) -> str:
                    return _PALAVRA_RE.sub("", texto).strip()

                if pares[1] and pares_principal[1]:
                    # TTML parcial: confirma se cada par presente
                    # casa original+tradução do LRC (ocorrência a
                    # ocorrência, sem marcas de palavra); ausente
                    # não é contradição, divergente bloqueia.
                    def _limpo(texto: str) -> str:
                        return _PALAVRA_RE.sub("", texto).strip()

                    def _ocorrencias(pares_fonte):
                        # Par pelo timestamp compartilhado: verso sem
                        # tradução não desloca os seguintes.
                        originais: dict[int, list[str]] = {}
                        for ms, texto in pares_fonte[0]:
                            originais.setdefault(ms, []).append(texto)
                        resultado = []
                        for ms, trad in pares_fonte[1]:
                            if originais.get(ms):
                                resultado.append((originais[ms].pop(0), trad))
                        return resultado

                    # Alinha originais candidatos (com e sem
                    # tradução) às ocorrências do LRC em ordem:
                    # refrão repetido traduzido só no fim não
                    # confirma pela ocorrência anterior. Alinhamento
                    # ambíguo (mais de um possível) não confirma.
                    def _sequencia(pares_fonte):
                        trad_por_ms: dict[int, list[str]] = {}
                        for ms, trad in pares_fonte[1]:
                            trad_por_ms.setdefault(ms, []).append(trad)
                        sequencia = []
                        for ms, orig in pares_fonte[0]:
                            trad = (
                                trad_por_ms[ms].pop(0) if trad_por_ms.get(ms) else None
                            )
                            sequencia.append((orig, trad))
                        return sequencia

                    seq_candidata = _sequencia(pares)
                    seq_principal = _sequencia(pares_principal)

                    # Unicidade sem recursão exponencial: alinhamento
                    # mais à esquerda x mais à direita; índices
                    # divergentes = ambíguo, não confirma.
                    def _alinhamento(reverso: bool) -> list[int] | None:
                        indices: list[int] = []
                        posicao = len(seq_principal) - 1 if reverso else 0
                        ordem = (
                            range(len(seq_candidata) - 1, -1, -1)
                            if reverso
                            else range(len(seq_candidata))
                        )
                        for i in ordem:
                            achou = None
                            while 0 <= posicao < len(seq_principal):
                                if _limpo(seq_principal[posicao][0]) == _limpo(
                                    seq_candidata[i][0]
                                ):
                                    achou = posicao
                                    posicao += -1 if reverso else 1
                                    break
                                posicao += -1 if reverso else 1
                            if achou is None:
                                return None
                            indices.append(achou)
                        return list(reversed(indices)) if reverso else indices

                    esquerda = _alinhamento(False)
                    direita = _alinhamento(True)
                    alinhamento = (
                        esquerda
                        if esquerda is not None and esquerda == direita
                        else None
                    )
                    confirma = (
                        alinhamento is not None
                        and any(trad is not None for _orig, trad in seq_candidata)
                        and all(
                            trad is None
                            or (
                                seq_principal[indice][1] is not None
                                and _limpo(seq_principal[indice][1] or "")
                                == _limpo(trad)
                            )
                            for (_orig, trad), indice in zip(
                                seq_candidata, alinhamento, strict=True
                            )
                        )
                    )
                    if confirma:
                        pares = pares_principal
                    else:
                        pode_migrar = False
        if pares is not None and idioma_trad and pode_migrar:
            linhas_original_sep, linhas_traducao_sep = pares
            partes_trad = idioma_trad.split("-")
            sufixo = (
                idioma_trad.upper()
                if len(partes_trad) > 1 and len(partes_trad[1]) == 4
                else partes_trad[0].upper()
            )
            nome_campo = f"LYRICS-{sufixo}"
            valores = _valores_campo(file_path)
            existentes = valores.get(nome_campo, [])
            sincronizados = [v for v in existentes if _tem_sincronia(v)]
            cobertura_trad = _cobertura_textos(linhas_traducao_sep)

            def _valor_coberto(valor: str) -> bool:
                if _tem_sincronia(valor):
                    return _campo_exato(valor, linhas_traducao_sep)
                plain = [
                    (0, linha.strip())
                    for linha in valor.splitlines()
                    if linha.strip() and not _META_RE.match(linha.strip())
                ]
                return bool(plain) and all(
                    cobertura_trad[texto] >= quantidade
                    for texto, quantidade in _cobertura_textos(plain).items()
                )

            alternativa = any(not _valor_coberto(v) for v in existentes)
            # Cobertura sem perda: o original novo precisa cobrir
            # todos os versos sincronizados já na principal
            # (ocorrências repetidas inclusive); fonte parcial
            # (TTML incompleto) não substitui a principal completa.
            if principal_bilingue_existente:
                normalizada_cov = normalizar_bilingue(principal, word_sync=word_sync)
                pares_cov = (
                    _separar_pares(linhas_lrc(normalizada_cov, word_sync=word_sync))
                    if normalizada_cov
                    else None
                )
                versos_existentes = pares_cov[0] if pares_cov else principal
            else:
                versos_existentes = principal
            cobertura_existente = _cobertura_textos(versos_existentes)
            cobertura_nova = _cobertura_textos(linhas_original_sep)
            cobre = all(
                cobertura_nova[texto] >= quantidade
                for texto, quantidade in cobertura_existente.items()
            )
            if not alternativa and cobre:
                texto_original = _texto_linhas(linhas_original_sep)
                if linhas_lrc(texto_original, word_sync=word_sync) != principal:
                    valores_principal = [
                        valor
                        for valor in str(gravada.get("principal_valores") or "").split(
                            "\x00"
                        )
                        if valor.strip()
                    ]
                    if len(valores_principal) > 1:
                        # Substitui só o valor-fonte convertido;
                        # alternativa sincronizada fica, fonte
                        # bilíngue não sobra como segundo valor.
                        novas_tags["LYRICS"] = [
                            texto_original,
                            *[
                                valor
                                for valor in valores_principal
                                if valor != gravada["principal"]
                                and valor != texto_original
                            ],
                        ]
                    else:
                        novas_tags["LYRICS"] = texto_original
                    alteracoes.append("principal LRC só original (tradução separada)")
                if not sincronizados:
                    novas_tags[nome_campo] = _texto_linhas(linhas_traducao_sep)
                    alteracoes.append(f"campo {nome_campo} só tradução")
                if idioma_bilingue and gravada["idioma"] != idioma_bilingue:
                    novas_tags["LYRICS_LANG"] = idioma_bilingue
                if gravada["bilingue"] != "1":
                    novas_tags["LYRICS_BILINGUAL"] = "1"
    elif (
        quer_lrc_emb
        and plain_coberta
        and not (
            bilingue_de_campo
            and not forcar
            and not migrar_layout
            and gravada["bilingue"] == "1"
            and "+" in gravada["idioma"]
            and _tem_sincronia(gravada["principal"])
        )
        and _precisa_subir(principal, marcado_bilingue=bilingue_marcado_principal)
    ):
        novas_tags["LYRICS"] = melhor_lrc
        if not bilingue and offset_colapsou_origem:
            # Impede conversões futuras de interpretar empates artificiais
            # em 00:00 como original/tradução.
            novas_tags["LYRICS_BILINGUAL"] = "0"
        if bilingue:
            if idioma_bilingue:
                novas_tags["LYRICS_LANG"] = idioma_bilingue
            novas_tags["LYRICS_BILINGUAL"] = "1"
            alteracoes.append("principal LRC bilíngue (timestamps iguais)")
        else:
            alteracoes.append("principal LRC da letra existente")
    elif (
        quer_lrc_emb
        and principal
        and not word_sync
        and _PALAVRA_RE.search(gravada["principal"])
        and all(
            _cobertura_textos(principal)[texto] >= quantidade
            for texto, quantidade in _cobertura_textos(plain_principal).items()
        )
    ):
        # Word-sync desligado: principal por linha, sem marcas de palavra.
        novas_tags["LYRICS"] = _texto_linhas(principal)
        alteracoes.append("principal LRC por linha (sem word-sync)")

    if quer_lrc_arq and _precisa_subir(
        do_sidecar, marcado_bilingue=bilingue_marcado_sidecar
    ):
        idioma_arquivo = idioma_bilingue if bilingue else gravada["idioma"]
        cabecalho = _cabecalho_sidecar_lrc(
            sidecar_lrc,
            fonte=gravada["fonte"],
            idioma=idioma_arquivo,
            bilingue=bool(bilingue),
            mono_explicito=not bilingue and offset_colapsou_origem,
        )
        fonte_tempos_sidecar = do_sidecar or principal
        fonte_sidecar_bilingue = (
            bilingue_marcado_sidecar
            or (sidecar_pode_inferir_bilingue and tem_timestamps_iguais(do_sidecar))
            if do_sidecar
            else bilingue_marcado_principal
            or (principal_pode_inferir_bilingue and tem_timestamps_iguais(principal))
        )
        lrc_sidecar = (
            _alinhar_bilingue_a_original(
                bilingue,
                fonte_tempos_sidecar,
                word_sync=word_sync,
                original_bilingue=fonte_sidecar_bilingue,
            )
            if bilingue
            else melhor_lrc
        )
        texto_arquivo = "\n".join([*cabecalho, lrc_sidecar]) + "\n"
        if _gravar_sidecar(caminho_lrc, texto_arquivo):
            alteracoes.append(
                "arquivo .lrc bilíngue (timestamps iguais)"
                if bilingue
                else "arquivo .lrc da letra existente"
            )
    elif (
        quer_lrc_arq
        and do_sidecar
        and not word_sync
        and _PALAVRA_RE.search(sidecar_lrc)
    ):
        # Neutron não lê sincronia por palavra/letra: sidecar destino
        # vira LRC por linha (cabeçalhos preservados, timestamps do
        # original/tradução iguais quando bilíngue). Word-sync só
        # fica com escolha explícita (lyrics_word_sync=true).
        cabecalho = [
            linha.strip()
            for linha in sidecar_lrc.splitlines()
            if _META_RE.match(linha.strip()) and not _OFFSET_RE.match(linha.strip())
        ]
        if offset_colapsou_sidecar and not sidecar_explicitamente_mono:
            cabecalho.append("[lyrics_bilingual:0]")
        # Sem presumir bilíngue: sidecar monolíngue de versos pares
        # mantém cada verso no seu tempo (só as marcas de palavra
        # saem; o offset já entrou nos tempos de ``do_sidecar``).
        corpo = _texto_linhas(do_sidecar)
        if _gravar_sidecar(caminho_lrc, "\n".join([*cabecalho, corpo]) + "\n"):
            alteracoes.append("arquivo .lrc por linha (sem word-sync)")

    # Campo de tradução: plain só sai com substituta sincronizada
    # (ou quando a principal bilíngue sincronizada já carrega a
    # tradução); sem substituta, fica intocado. Word-sync desligado
    # também tira marcas de palavra do campo sincronizado.
    if (
        criar_campo_ausente
        and separadas
        and (forcar or migrar_layout or not principal_bilingue_existente)
        and quer_lrc_emb
        and not gravada["campo_nome"]
        and not any(nome.startswith("LYRICS-") for nome in novas_tags)
        and quer_traducao
        and bilingue
    ):
        # Campo separado ausente nasce dos pares finais já alinhados
        # à principal (mesmos timestamps/cobertura da bilíngue
        # efetiva, não do relógio nem da cobertura parcial do TTML).
        partes_bilingue = idioma_bilingue.split("+")
        idioma_trad = (
            partes_bilingue[1].lower()
            if len(partes_bilingue) > 1 and partes_bilingue[1]
            else str(getattr(estruturada, "idioma_traducao", "") or "").lower()
            if estruturada is not None
            else ""
        )

        def _pares(linhas: list[tuple[int, str]]) -> list[str]:
            return [
                f"{_marca(ms)}{_PALAVRA_RE.sub('', texto).strip()}"
                for (ms_ant, _orig), (ms, texto) in zip(
                    linhas, linhas[1:], strict=False
                )
                if ms == ms_ant and texto.strip()
            ]

        linhas_finais = linhas_lrc(melhor_lrc, word_sync=word_sync)
        linhas_traducao = _pares(linhas_finais)
        if bilingue_marcado_principal and principal:
            # Principal bilíngue completa vence fonte parcial, só
            # se o idioma dela for o alvo (es não entra em campo pt).
            partes_principal = gravada["idioma"].split("+")
            idioma_principal = (
                partes_principal[1].lower()
                if len(partes_principal) > 1 and partes_principal[1]
                else ""
            )
            traducao_principal_linhas = _pares(principal)
            if (
                idioma_principal
                and _idioma_compativel(alvo, idioma_principal)
                and len(traducao_principal_linhas) > len(linhas_traducao)
            ):
                linhas_finais = principal
                linhas_traducao = traducao_principal_linhas
                idioma_trad = idioma_principal
        # Pares inequívocos: cada timestamp repetido uma vez.
        tempos = [ms for ms, _texto in linhas_finais]
        pares_inequivocos = all(tempos.count(ms) <= 2 for ms in set(tempos))
        if (
            linhas_traducao
            and pares_inequivocos
            and idioma_trad
            and _idioma_compativel(alvo, idioma_trad)
        ):
            partes_idioma = idioma_trad.split("-")
            sufixo = (
                idioma_trad
                if len(partes_idioma) > 1 and len(partes_idioma[1]) == 4
                else partes_idioma[0]
            )
            novas_tags[f"LYRICS-{sufixo.upper()}"] = "\n".join(linhas_traducao)
            alteracoes.append("campo de tradução sincronizado criado")
    if (
        quer_lrc_emb
        and gravada["campo_nome"]
        and gravada["campo_nome"] not in novas_tags
        and gravada["campo_texto"].strip()
    ):
        campo_plain = not _tem_sincronia(gravada["campo_texto"])
        if campo_plain:
            substituta = ""
            idioma_substituta = (
                str(getattr(estruturada, "idioma_traducao", "") or "").lower()
                if estruturada is not None
                else ""
            )
            mesmo_idioma = bool(
                idioma_campo
                and idioma_substituta
                and _idioma_compativel(idioma_campo, idioma_substituta)
            )
            if estruturada is not None and estruturada.tem_traducao and mesmo_idioma:
                # Tempos da principal (relógio do destino), não os
                # do TTML: pares finais alinhados vencem; sem par
                # inequívoco p/ cada verso, o campo plain fica.
                linhas_traducao = []
                if bilingue and not principal:
                    finais = linhas_lrc(melhor_lrc, word_sync=word_sync)
                    tempos_finais = [ms for ms, _texto in finais]
                    # Dois originais simultâneos: igualdade de tempo
                    # não identifica tradução; sem vínculo explícito
                    # da estruturada, o campo plain fica.
                    if all(tempos_finais.count(ms) <= 2 for ms in set(tempos_finais)):
                        linhas_traducao = [
                            f"{_marca(ms)}{_PALAVRA_RE.sub('', texto).strip()}"
                            for (ms_ant, _orig), (ms, texto) in zip(
                                finais, finais[1:], strict=False
                            )
                            if ms == ms_ant and texto.strip()
                        ]
                if not linhas_traducao and principal:
                    # Cursor sequencial: verso repetido sem tradução
                    # consome a ocorrência dele; a tradução da 2ª
                    # ocorrência não cai no tempo da 1ª.
                    # Marcas múltiplas expandem fora de ordem:
                    # cursor sobre cópia ordenada por tempo.
                    principal_ordenada = sorted(principal, key=lambda item: item[0])
                    cursor = 0
                    consumidas: set[int] = set()
                    for indice_linha, linha in enumerate(estruturada.linhas):
                        if linha.inicio_ms is None:
                            continue
                        chave = _chave_texto_lrc(linha.texto)
                        candidatas = [
                            indice
                            for indice in range(cursor, len(principal_ordenada))
                            if indice not in consumidas
                            and _chave_texto_lrc(principal_ordenada[indice][1]) == chave
                        ]
                        # Repetição omitida no TTML: horário exato
                        # identifica a ocorrência; sem ele e com
                        # mais de um encaixe, ambíguo -- campo fica.
                        exatas = [
                            indice
                            for indice in candidatas
                            if abs(principal_ordenada[indice][0] - linha.inicio_ms)
                            <= 10
                        ]
                        restantes = sum(
                            1
                            for outra in estruturada.linhas[indice_linha:]
                            if outra.inicio_ms is not None
                            and _chave_texto_lrc(outra.texto) == chave
                        )
                        if len(candidatas) == restantes:
                            # Todas as ocorrências restantes casam
                            # pela ordem (arredondamento de ms e
                            # relógios diferentes): horário exato
                            # isolado não pula ocorrência necessária
                            # p/ encaixar a sequência inteira.
                            posicao = candidatas[0]
                        elif exatas:
                            posicao = min(
                                exatas,
                                key=lambda indice: abs(
                                    principal_ordenada[indice][0] - linha.inicio_ms
                                ),
                            )
                        elif len(candidatas) == 1:
                            posicao = candidatas[0]
                        elif candidatas and not linha.traducao:
                            posicao = candidatas[0]
                        else:
                            posicao = None
                        if posicao is None:
                            if linha.traducao:
                                linhas_traducao = []
                                break
                            continue
                        consumidas.add(posicao)
                        cursor = posicao + 1
                        if linha.traducao:
                            linhas_traducao.append(
                                f"{_marca(principal_ordenada[posicao][0])}"
                                f"{_PALAVRA_RE.sub('', str(linha.traducao)).strip()}"
                            )
                substituta = "\n".join(linhas_traducao)
            if substituta and _tem_sincronia(substituta):
                novas_tags[gravada["campo_nome"]] = substituta
                alteracoes.append("campo de tradução sincronizado")
            elif (
                bilingue
                and mesmo_idioma
                and ("LYRICS" in novas_tags or bilingue_marcado_principal)
                and estruturada is not None
                and all(
                    _cobertura_textos(
                        linhas_lrc(str(novas_tags.get("LYRICS") or ""))
                        if "LYRICS" in novas_tags
                        else principal
                    )[_chave_texto_lrc(str(linha.traducao))]
                    >= 1
                    for linha in estruturada.linhas
                    if linha.traducao
                )
            ):
                novas_tags[gravada["campo_nome"]] = None
                alteracoes.append("campo plain removido (bilíngue sincronizada)")
        elif (
            not word_sync
            and _PALAVRA_RE.search(gravada["campo_texto"])
            # Juntas + --force: word-sync só no campo é alternativa
            # a preservar (não é duplicata exata); tirar as marcas
            # perderia o que a principal não tem.
            and not (not separadas and (forcar or remover_campo_exato))
        ):
            novas_tags[gravada["campo_nome"]] = _texto_linhas(campo)
            alteracoes.append("campo de tradução por linha (sem word-sync)")

    # Destinos TTML que faltam ou estão plain: completa/substitui da
    # estruturada sincronizada existente ou derivada do melhor LRC;
    # TTML sincronizado gravado nunca é substituído, TTML plain só
    # sai com substituta sincronizada p/ o mesmo destino.
    def _ttml_sincronizado(texto_ttml: str) -> bool:
        candidata_ttml = _estruturada_ttml(texto_ttml, alvo)
        return bool(candidata_ttml is not None and candidata_ttml.sincronizada)

    ttml_emb_sincronizado = _ttml_sincronizado(gravada["ttml_embutido"])
    ttml_arq_sincronizado = _ttml_sincronizado(sidecar_ttml)
    if (quer_ttml_emb and not ttml_emb_sincronizado) or (
        quer_ttml_arq and not ttml_arq_sincronizado
    ):
        if ttml_origem:
            texto_ttml = ttml_origem
        elif ttml_misto_bilingue or not bilingue:
            texto_ttml = _filtrar_ttml_sincronizado(ttml_misto_origem)
        else:
            # Misto monolíngue + LRC bilíngue: base é o TTML
            # (spans de palavra ficam), tradução vem dos pares.
            linhas_pares = linhas_lrc(melhor_lrc, word_sync=word_sync)
            pares_texto = [
                (
                    ms,
                    _PALAVRA_RE.sub("", original).strip(),
                    _PALAVRA_RE.sub("", traducao).strip(),
                )
                for (ms_ant, original), (ms, traducao) in zip(
                    linhas_pares, linhas_pares[1:], strict=False
                )
                if ms == ms_ant and traducao.strip()
            ]
            partes_bilingue = idioma_bilingue.split("+")
            idioma_trad_ttml = (
                partes_bilingue[1]
                if len(partes_bilingue) > 1 and partes_bilingue[1]
                else alvo
            )
            texto_ttml = _mesclar_traducao_ttml(
                ttml_misto_origem, pares_texto, idioma_trad_ttml
            )
        if not texto_ttml:
            if estruturada is None or (bilingue and not estruturada.bilingue):
                try:
                    from ultra_core.letras.ttml import derivar_de_principal

                    derivada = derivar_de_principal(
                        melhor_lrc,
                        idioma=idioma_bilingue or gravada["idioma"],
                        tipo_traducao=(
                            gravada.get("tipo_traducao", "")
                            or (
                                "automatica"
                                if re.search(
                                    r"\[tr:\s*autom[aá]tica\s*\]",
                                    sidecar_lrc,
                                    re.IGNORECASE,
                                )
                                else ""
                            )
                        ),
                        traducao=(gravada["campo_texto"] or None)
                        if campo_compativel
                        and not bilingue
                        and _tem_sincronia(gravada["campo_texto"])
                        else None,
                        idioma_traducao=(
                            idioma_campo_traducao
                            if campo_compativel and not bilingue
                            else ""
                        ),
                    )
                    if derivada is not None:
                        estruturada = derivada
                        if metadados is not None:
                            metadados["ttml_derivado_de_lrc"] = True
                except Exception:
                    estruturada = None
            if estruturada is not None and estruturada.sincronizada:
                try:
                    from ultra_core.letras.ttml import renderizar_ttml

                    filtrada = replace(
                        estruturada,
                        linhas=tuple(
                            linha
                            for linha in estruturada.linhas
                            if linha.inicio_ms is not None
                        ),
                    )
                    try:
                        texto_ttml = renderizar_ttml(filtrada, fonte=gravada["fonte"])
                    except TypeError:
                        # Núcleo antigo sem ``fonte``: renderiza igual.
                        texto_ttml = renderizar_ttml(filtrada)
                except Exception:
                    texto_ttml = ""
        if texto_ttml.strip():
            if quer_ttml_emb and not ttml_emb_sincronizado:
                novas_tags["LYRICS_TTML"] = texto_ttml
                alteracoes.append(
                    "TTML embutido sincronizado (substitui plain)"
                    if gravada["ttml_embutido"].strip()
                    else "TTML embutido (LYRICS_TTML)"
                )
            if quer_ttml_arq and not ttml_arq_sincronizado:
                if _gravar_sidecar(caminho_ttml, texto_ttml):
                    alteracoes.append(
                        "arquivo .ttml sincronizado (substitui plain)"
                        if sidecar_ttml.strip()
                        else "arquivo .ttml"
                    )

    unsynced_plain = [
        (0, linha.strip())
        for linha in str(gravada.get("unsynced") or "").splitlines()
        if linha.strip() and not linhas_lrc(linha) and not _META_RE.match(linha.strip())
    ]
    if (
        quer_lrc_emb
        and gravada.get("unsynced")
        and not gravada.get("unsynced_preservar")
        and "LYRICS" in novas_tags
        and all(
            _cobertura_textos(
                linhas_lrc(
                    novas_tags["LYRICS"][0]
                    if isinstance(novas_tags["LYRICS"], list)
                    else str(novas_tags["LYRICS"])
                )
            )[texto]
            >= quantidade
            for texto, quantidade in _cobertura_textos(unsynced_plain).items()
        )
    ):
        # Upgrade seguro: a sincronizada entrou NESTA operação no
        # destino embutido escolhido e cobre o plain; só então o
        # duplicado UNSYNCED sai (formato TTML não apaga LRC).
        # Crédito exclusivo da cópia plain migra p/ a principal.
        _destinos_credito = (
            list(novas_tags["LYRICS"])
            if isinstance(novas_tags["LYRICS"], list)
            else [str(novas_tags["LYRICS"])]
        )
        _creditos = _creditos_exclusivos(
            str(gravada.get("unsynced") or ""), _destinos_credito
        )
        if _creditos:
            if isinstance(novas_tags["LYRICS"], list):
                novas_tags["LYRICS"] = [
                    "\n".join([*_creditos, novas_tags["LYRICS"][0]]),
                    *novas_tags["LYRICS"][1:],
                ]
            else:
                novas_tags["LYRICS"] = "\n".join(
                    [*_creditos, str(novas_tags["LYRICS"])]
                )
        novas_tags["UNSYNCEDLYRICS"] = None
        alteracoes.append("UNSYNCEDLYRICS plain removido")

    if novas_tags and not _gravar_tags_letra(file_path, novas_tags):
        # Tags não gravaram: só conta o que foi p/ sidecar de fato.
        alteracoes = [a for a in alteracoes if a.startswith("arquivo")]
    if (
        quer_lrc_emb
        and not separadas
        and (forcar or remover_campo_exato)
        and _remover_campo_exato(file_path, word_sync=word_sync)
    ):
        # Juntas: campo exatamente igual à tradução já intercalada
        # na principal final sai; alternativa/outro idioma/
        # multivalor restante/word-sync só no campo ficam.
        alteracoes.append("campo duplicado exato removido (juntas)")
    return bool(alteracoes), " + ".join(alteracoes)
