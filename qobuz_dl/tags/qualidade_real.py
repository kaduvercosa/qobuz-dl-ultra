"""Qualidade real do conteúdo no vocabulário do Qobuz.

Regra aprovada pelo Eduardo (fatia "qualidade real em tudo",
2026-12-15): bits/taxa/bitrate só aparecem quando são reais e
conhecidos da faixa -- probe do arquivo (``sondar_qualidade`` do
núcleo) ou o stream que o Qobuz realmente entregou. Nunca o teto do
nível configurado (o "192 kHz" do tier 27) nem o máximo do catálogo
disfarçado de qualidade entregue; sem fonte confiável, a qualidade é
desconhecida e a pasta não ganha qualidade falsa.

Este módulo traduz as fontes do Qobuz para o
:class:`ultra_core.qualidade.QualidadeReal` do núcleo (rótulos,
agregação de álbum/playlist misto e probe), e de volta para os
formatos que o programa grava (banco, sentinela, histórico,
templates). Quem decide o fluxo (cabeçalho, pasta corrigida no fim,
resumo) é o ``downloader.py``; aqui só ficam as conversões puras.
"""

from __future__ import annotations

from typing import Any, Optional

from ultra_core import qualidade as _qualidade_nucleo
from ultra_core.qualidade import (
    AgregadoQualidade,
    QualidadeReal,
    agregar_qualidades,
    sondar_qualidade,
)

# Cálculo de pasta do ultra-core #137 (``[FLAC 24/48]`` uniforme,
# misto listando as distintas sem prometer teto, organize sondando
# os arquivos): com o núcleo novo quem calcula é ele; sem ele
# (pin/publicado), a reserva local equivalente abaixo mantém o
# mesmo resultado -- clone desencontrado não quebra nem promete.
_valores_faixa_nucleo = getattr(_qualidade_nucleo, "valores_template_faixa", None)
_valores_agregado_nucleo = getattr(_qualidade_nucleo, "valores_template_agregado", None)
_registro_nucleo = getattr(_qualidade_nucleo, "qualidade_de_registro", None)
_taxa_nucleo = getattr(_qualidade_nucleo, "taxa_para_hz", None)
_agregar_arquivos_nucleo = getattr(
    _qualidade_nucleo, "agregar_qualidades_de_arquivos", None
)


class VazioFormatavel(str):
    """Campo ausente que aceita qualquer especificador de formato.

    ``{sampling_rate:.1f}`` num álbum misto (sem taxa única) rende
    vazio, em vez de ``ValueError`` que deixava o álbum fora do
    organize -- sem inventar zero nem a maior taxa do álbum.
    """

    def __format__(self, spec: str) -> str:
        # Especificador que string vazia aceita (preenchimento,
        # alinhamento) vale normalmente; só o numérico incompatível
        # rende vazio.
        try:
            return super().__format__(spec)
        except ValueError:
            return ""


class VazioNumerico(VazioFormatavel):
    """Qualidade numérica ausente: vazia com qualquer especificador.

    ``{bit_depth:02}`` em álbum misto rende vazio (a parte some do
    caminho), nunca ``00`` -- subpasta de qualidade fictícia.
    """

    def __format__(self, spec: str) -> str:
        return ""


_CAMPOS_NUMERICOS = frozenset({"bit_depth", "sampling_rate", "bitrate_kbps", "quality"})


def vazio_para_campo(chave: str) -> VazioFormatavel:
    """Vazio certo p/ o campo: numérico de qualidade x textual."""
    return VazioNumerico() if chave in _CAMPOS_NUMERICOS else VazioFormatavel()


def _vazios_formataveis(valores: dict[str, Any]) -> dict[str, Any]:
    return {
        chave: vazio_para_campo(chave) if valor == "" else valor
        for chave, valor in valores.items()
    }


__all__ = [
    "VazioFormatavel",
    "VazioNumerico",
    "vazio_para_campo",
    "AgregadoQualidade",
    "QualidadeReal",
    "agregado_de_arquivos",
    "agregado_para_dict",
    "agregar_qualidades",
    "aplicar_agregado",
    "qualidade_de_dict",
    "qualidade_de_registro",
    "qualidade_de_stream",
    "qualidade_do_arquivo",
    "qualidade_do_catalogo",
    "qualidade_limitada_ao_tier",
    "qualidade_para_dict",
    "rotulo_resumo",
    "sondar_qualidade",
    "taxa_para_hz",
    "tier_da_qualidade",
    "valores_template_agregado",
    "valores_template_faixa",
]

# Tiers do Qobuz (format_id): 5=MP3, 6=CD 16/44,1, 7=24 até 96,
# 27=24 acima de 96. É o vocabulário do banco/dedup e do placeholder
# {quality}; a qualidade REAL continua sendo bits/taxa/bitrate.
TIER_MP3 = 5
TIER_CD = 6
TIER_HIRES_96 = 7
TIER_HIRES_MAX = 27


def _numero(valor: Any) -> Optional[float]:
    """Número positivo de verdade, ou ``None`` (lixo não vira qualidade)."""
    if isinstance(valor, bool):
        return None
    try:
        numero = float(str(valor).replace(",", "."))
    except (TypeError, ValueError):
        return None
    return numero if numero > 0 else None


def taxa_para_hz(valor: Any) -> Optional[int]:
    """Taxa em kHz (``96``, ``44.1``) ou Hz (``96000``) -> Hz inteiro.

    A API normalizada do qopy entrega kHz, mas registros antigos e
    testes guardam Hz; acima de 1000 só pode ser Hz.
    """
    if _taxa_nucleo is not None:
        resultado: Optional[int] = _taxa_nucleo(valor)
        return resultado
    numero = _numero(valor)
    if numero is None:
        return None
    if numero > 1000:
        return int(round(numero))
    return int(round(numero * 1000))


def _khz_numero(taxa_hz: Optional[int]) -> Any:
    """48000 -> ``48``; 44100 -> ``44.1`` (placeholder ``{sampling_rate}``).

    Numérico de verdade, igual ao núcleo #137: template com
    especificação ``{sampling_rate:.1f}`` funciona e o padrão
    renderiza ``48`` sem zero à direita; desconhecida sai vazia.
    """
    if not taxa_hz:
        return ""
    khz = taxa_hz / 1000
    return int(khz) if khz.is_integer() else khz


def qualidade_de_stream(stream: Any, tier: Any = None) -> QualidadeReal:
    """Qualidade do stream que o Qobuz entregou (``get_track_url``).

    ``bit_depth``/``sampling_rate`` da resposta são da faixa pedida
    naquele tier -- é a fonte real pré-download. Tier 5 é MP3: o
    bitrate só entra se a resposta o trouxer (não se inventa 320);
    o probe do arquivo confirma depois. Resposta sem os campos
    devolve qualidade desconhecida (só o formato, quando o tier o
    define), nunca o máximo do catálogo.
    """
    dados = stream if isinstance(stream, dict) else {}
    try:
        tier_int = int(tier) if tier is not None else None
    except (TypeError, ValueError):
        tier_int = None
    bits = _numero(dados.get("bit_depth") or dados.get("bits_depth"))
    taxa_hz = taxa_para_hz(dados.get("sampling_rate"))
    if tier_int == TIER_MP3:
        bitrate = _numero(dados.get("bitrate_kbps"))
        return QualidadeReal(
            formato="MP3",
            bitrate_kbps=int(bitrate) if bitrate else None,
        )
    if bits is not None or taxa_hz is not None:
        return QualidadeReal(
            formato="FLAC",
            bits=int(bits) if bits else None,
            taxa_hz=taxa_hz,
        )
    # Sem bits/taxa não há qualidade conhecida: só o formato FLAC
    # criaria um grupo "distinto" falso ao lado de faixas 24/96.
    return QualidadeReal()


def qualidade_do_catalogo(meta: Any) -> QualidadeReal:
    """MÁXIMO do catálogo da faixa/álbum (``maximum_*``), rotulado como tal.

    Serve para estimar a qualidade do cabeçalho (pedido → real) e a
    pasta provisória -- nunca como qualidade entregue.
    """
    dados = meta if isinstance(meta, dict) else {}
    bits = _numero(dados.get("maximum_bit_depth"))
    taxa_hz = taxa_para_hz(dados.get("maximum_sampling_rate"))
    if bits is None and taxa_hz is None:
        return QualidadeReal()
    return QualidadeReal(
        formato="FLAC",
        bits=int(bits) if bits else None,
        taxa_hz=taxa_hz,
    )


def qualidade_limitada_ao_tier(qualidade: QualidadeReal, tier: Any) -> QualidadeReal:
    """O que o tier pedido entregaria de uma faixa com este máximo.

    Estimativa para a pasta provisória do álbum (a definitiva sai do
    agregado real no fim): tier 6 limita a 16/44,1, tier 7 a 24/96,
    tier 5 vira MP3, tier 27 não limita. Máximo desconhecido continua
    desconhecido -- não se promete o teto do tier.
    """
    try:
        tier_int = int(tier)
    except (TypeError, ValueError):
        return qualidade
    if tier_int == TIER_MP3:
        return QualidadeReal(formato="MP3")
    if not qualidade.conhecida or qualidade.atmos:
        return qualidade
    bits, taxa_hz = qualidade.bits, qualidade.taxa_hz
    if tier_int == TIER_CD:
        bits = min(bits, 16) if bits else bits
        taxa_hz = min(taxa_hz, 44100) if taxa_hz else taxa_hz
    elif tier_int == TIER_HIRES_96:
        bits = min(bits, 24) if bits else bits
        taxa_hz = min(taxa_hz, 96000) if taxa_hz else taxa_hz
    return QualidadeReal(
        formato=qualidade.formato or "FLAC", bits=bits, taxa_hz=taxa_hz
    )


def qualidade_de_registro(
    formato: Any = None,
    bit_depth: Any = None,
    sampling_rate: Any = None,
    bitrate_kbps: Any = None,
    *,
    atmos: bool = False,
) -> QualidadeReal:
    """Qualidade gravada (banco/sentinela antiga) -> ``QualidadeReal``.

    ``sampling_rate`` aceita kHz ou Hz (registros dos dois programas).
    MP3 não ganha bits/taxa do PCM de origem. Cálculo do núcleo
    #137 quando presente (``UNKNOWN``/vazio é desconhecida, nunca
    teto); reserva local equivalente sem ele.
    """
    if _registro_nucleo is not None:
        resultado_registro: QualidadeReal = _registro_nucleo(
            formato, bit_depth, sampling_rate, bitrate_kbps, atmos=atmos
        )
        return resultado_registro
    if atmos:
        return QualidadeReal(atmos=True)
    fmt = str(formato or "").strip().upper() or None
    if fmt == "UNKNOWN":
        return QualidadeReal()
    bits = _numero(bit_depth)
    bitrate = _numero(bitrate_kbps)
    if fmt in ("MP3", "AAC"):
        return QualidadeReal(
            formato=fmt, bitrate_kbps=int(bitrate) if bitrate else None
        )
    return QualidadeReal(
        formato=fmt,
        bits=int(bits) if bits else None,
        taxa_hz=taxa_para_hz(sampling_rate),
        bitrate_kbps=int(bitrate) if bitrate else None,
    )


def qualidade_do_arquivo(caminho: Any) -> Optional[QualidadeReal]:
    """Probe do arquivo real (mutagen, sem ffprobe); ``None`` se ilegível.

    Da leitura cacheada (assinatura mtime+tamanho+inode) quando o
    formato é da ponte: probe repetido do mesmo arquivo -- staging,
    agregado do álbum, faixa avulsa -- não reparseia. Formato fora
    da ponte ou leitura falhando: sondagem do núcleo de sempre.
    """
    if not caminho:
        return None
    texto = str(caminho)
    if texto.lower().endswith((".flac", ".mp3", ".m4a")):
        from qobuz_dl.tags.sessao_arquivo import leitura_cacheada_ou_none

        leitura = leitura_cacheada_ou_none(texto)
        if leitura is not None:
            return leitura.qualidade
    return sondar_qualidade(texto)


def tier_da_qualidade(qualidade: Optional[QualidadeReal]) -> Optional[int]:
    """Tier do Qobuz equivalente à qualidade real, ou ``None``.

    FLAC 24 acima de 96 kHz -> 27; 24 até 96 -> 7; 16 -> 6; MP3 -> 5.
    Desconhecida/parcial sem bits não vira tier inventado.
    """
    if qualidade is None or not qualidade.conhecida:
        return None
    if qualidade.formato == "MP3":
        return TIER_MP3
    if qualidade.bits is None:
        return None
    if qualidade.bits > 16:
        if qualidade.taxa_hz and qualidade.taxa_hz > 96000:
            return TIER_HIRES_MAX
        return TIER_HIRES_96
    return TIER_CD


def rotulo_resumo(qualidade: Optional[QualidadeReal]) -> str:
    """``FLAC 24bit/96kHz`` / ``MP3 320 kbps`` / ``qualidade desconhecida``."""
    if qualidade is None or not qualidade.conhecida:
        return "qualidade desconhecida"
    rotulo = qualidade.rotulo_curto
    if qualidade.formato and rotulo != qualidade.formato:
        if qualidade.formato not in ("MP3", "AAC") or qualidade.bitrate_kbps is None:
            if not rotulo.startswith(qualidade.formato):
                return f"{qualidade.formato} {rotulo}"
    return rotulo


def qualidade_para_dict(qualidade: Optional[QualidadeReal]) -> dict[str, Any]:
    """Dict gravável (sentinela/report): só campos conhecidos + rótulos.

    Mantém as chaves históricas da sentinela (``format``/``bit_depth``/
    ``sampling_rate`` em kHz) ao lado das explícitas do núcleo
    (``formato``/``bits``/``taxa_hz``/``bitrate_kbps``), para leitura
    antiga e nova conviverem. Desconhecida vira ``{}`` -- nada de
    qualidade falsa gravada.
    """
    if qualidade is None or not qualidade.conhecida:
        return {}
    dados: dict[str, Any] = {
        "rotulo": rotulo_resumo(qualidade),
        "quality_tag": qualidade.rotulo_pasta,
    }
    if qualidade.formato:
        dados["format"] = qualidade.formato
        dados["formato"] = qualidade.formato
    if qualidade.bits is not None:
        dados["bit_depth"] = qualidade.bits
        dados["bits"] = qualidade.bits
    if qualidade.taxa_hz is not None:
        dados["sampling_rate"] = qualidade.taxa_hz / 1000
        dados["taxa_hz"] = qualidade.taxa_hz
    if qualidade.bitrate_kbps is not None:
        dados["bitrate_kbps"] = qualidade.bitrate_kbps
    if qualidade.atmos:
        dados["atmos"] = True
    tier = tier_da_qualidade(qualidade)
    if tier is not None:
        dados["tier"] = tier
    return dados


def qualidade_de_dict(dados: Any) -> QualidadeReal:
    """Lê o dict gravado (novo ou antigo) de volta como ``QualidadeReal``.

    Aceita as chaves do núcleo (``formato``/``bits``/``taxa_hz``) e as
    históricas da sentinela/banco (``format``/``bit_depth``/
    ``sampling_rate``). Registro antigo só com ``tier`` NÃO vira
    bits/taxa: o tier é o teto pedido, não o conteúdo.
    """
    if not isinstance(dados, dict) or not dados:
        return QualidadeReal()
    if dados.get("atmos"):
        return QualidadeReal(atmos=True)
    taxa_hz = dados.get("taxa_hz")
    if taxa_hz is None:
        taxa_hz = taxa_para_hz(dados.get("sampling_rate"))
    bits = _numero(dados.get("bits", dados.get("bit_depth")))
    bitrate = _numero(dados.get("bitrate_kbps"))
    return QualidadeReal(
        formato=dados.get("formato") or dados.get("format"),
        bits=int(bits) if bits else None,
        taxa_hz=int(_numero(taxa_hz) or 0) or None,
        bitrate_kbps=int(bitrate) if bitrate else None,
    )


def agregado_para_dict(agregado: AgregadoQualidade) -> dict[str, Any]:
    """Agregado explícito p/ sentinela: grupos, misto e tag da pasta."""
    return {
        "quality_tag": agregado.quality_tag,
        "misto": agregado.misto,
        "uniforme": agregado.uniforme,
        "tem_desconhecida": agregado.tem_desconhecida,
        "grupos": [
            {**qualidade_para_dict(qualidade), "faixas": contagem}
            if qualidade.conhecida
            else {"rotulo": "qualidade desconhecida", "faixas": contagem}
            for qualidade, contagem in agregado.grupos
        ],
        "resumo": list(agregado.linhas_resumo()),
    }


def _formato_comum(agregado: AgregadoQualidade) -> str:
    """Formato quando TODAS as conhecidas são dele (misto FLAC continua FLAC)."""
    formatos = {q.formato for q in agregado.distintas if q.formato}
    if len(formatos) == 1 and len(formatos) == len(
        {q.formato for q in agregado.distintas}
    ):
        return next(iter(formatos))
    return ""


def valores_template_agregado(agregado: AgregadoQualidade) -> dict[str, Any]:
    """Placeholders de qualidade da pasta a partir do agregado real.

    - ``{quality_tag}``: ``FLAC 24/96`` uniforme, ``FLAC 24/192 ·
      24/96`` misto (maior -> menor), ``FLAC misto`` acima de 3
      distintas, ``""`` sem nenhuma conhecida (a limpeza do template
      tira o ``[]`` órfão);
    - ``{bit_depth}``/``{sampling_rate}``: só quando uniforme -- misto
      ou com desconhecida saem vazios, sem prometer a faixa maior;
    - ``{format}``: formato comum a todas as conhecidas;
    - ``{quality}``: tier real quando uniforme, ``MIXED`` quando há
      mais de uma qualidade (ou desconhecida ao lado de conhecida),
      ``""`` sem nenhuma conhecida.

    Com ``tem_desconhecida`` a tag descreve as conhecidas (decisão
    documentada da fatia): a pasta não esconde que há desconhecida no
    resumo/sentinela, mas também não apaga a qualidade que se sabe.

    O cálculo (``quality_tag``/``format``/bits/taxa/bitrate) é do
    núcleo #137 quando presente; aqui só entra o ``{quality}`` no
    vocabulário de tier do Qobuz, que o núcleo não conhece.
    """
    if _valores_agregado_nucleo is not None:
        valores: dict[str, Any] = dict(_valores_agregado_nucleo(agregado))
        if not agregado.distintas:
            valores["quality"] = ""
        else:
            tier = (
                tier_da_qualidade(agregado.distintas[0]) if agregado.uniforme else None
            )
            valores["quality"] = tier if tier is not None else "MIXED"
        return _vazios_formataveis(valores)
    if not agregado.distintas:
        return _vazios_formataveis(
            {
                "quality_tag": "",
                "bit_depth": "",
                "sampling_rate": "",
                "format": "",
                "quality": "",
            }
        )
    tier = tier_da_qualidade(agregado.distintas[0]) if agregado.uniforme else None
    return _vazios_formataveis(
        {
            "quality_tag": agregado.quality_tag,
            "bit_depth": agregado.bit_depth if agregado.bit_depth is not None else "",
            "sampling_rate": _khz_numero(agregado.taxa_hz),
            "format": _formato_comum(agregado),
            "quality": tier if tier is not None else "MIXED",
        }
    )


def valores_template_faixa(qualidade: Optional[QualidadeReal]) -> dict[str, Any]:
    """Placeholders de qualidade do nome da faixa, pela real dela.

    Cálculo do núcleo #137 quando presente; ``{quality}`` (tier do
    Qobuz) é o acréscimo local, igual nas duas versões.
    """
    if _valores_faixa_nucleo is not None:
        valores_faixa: dict[str, Any] = dict(_valores_faixa_nucleo(qualidade))
        tier_faixa = tier_da_qualidade(qualidade)
        valores_faixa["quality"] = tier_faixa if tier_faixa is not None else ""
        return _vazios_formataveis(valores_faixa)
    if qualidade is None or not qualidade.conhecida:
        return _vazios_formataveis(
            {
                "quality_tag": "",
                "bit_depth": "",
                "sampling_rate": "",
                "format": "",
                "quality": "",
            }
        )
    tier = tier_da_qualidade(qualidade)
    return _vazios_formataveis(
        {
            "quality_tag": qualidade.rotulo_pasta,
            "bit_depth": qualidade.bits if qualidade.bits is not None else "",
            "sampling_rate": _khz_numero(qualidade.taxa_hz),
            "format": qualidade.formato or "",
            "quality": tier if tier is not None else "",
        }
    )


def aplicar_agregado(
    attr: dict[str, Any], agregado: AgregadoQualidade
) -> dict[str, Any]:
    """Cópia do dict de template com os placeholders do agregado real."""
    novo = dict(attr)
    novo.update(valores_template_agregado(agregado))
    return novo


def agregado_de_arquivos(caminhos: Any, sondar: Any = None) -> AgregadoQualidade:
    """Agregado do álbum sondando os arquivos que estão no disco.

    É o cálculo da pasta no ``organize`` (núcleo #137): uniforme
    ``[FLAC 24/48]``, misto lista as qualidades reais distintas sem
    prometer a maior e sem dividir o álbum, ilegível conta como
    desconhecida. ``sondar`` injetável p/ probe já cacheado (a
    leitura de tags do organize); o padrão sonda o arquivo real.
    Sem o núcleo novo, agrega localmente com a mesma regra.
    """
    probe = sondar if sondar is not None else qualidade_do_arquivo
    if _agregar_arquivos_nucleo is not None:
        resultado: AgregadoQualidade = _agregar_arquivos_nucleo(caminhos, sondar=probe)
        return resultado
    return agregar_qualidades(probe(caminho) for caminho in caminhos)
