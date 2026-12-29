"""Ponte p/ o diário de erros que aprende do núcleo (``ultra_core.diario_erros``).

O núcleo novo (0.10.8 já publicado; o pin segue
``ultra-core>=0.10.6,<0.11``) aprende fonte que falhou/demorou --
operação/fonte/chave em hash, motivo sanitizado sem URL/token,
prazo, duração e fallback que funcionou -- em ``diario_erros.json``
na pasta de config, ao lado do ``apple_cover_erros.json`` (intacto).
Aqui fica só o específico deste programa: a pasta de config do
Qobuz, a variável ``QOBUZ_DL_DIARIO_ERROS`` (``=off`` desliga,
``=/caminho.json`` troca o local; sem ela, ``ULTRA_DIARIO_ERROS``
do núcleo também vale) e o teto único da busca de capa Apple.

Com o núcleo publicado antigo (0.10.6, sem ``diario_erros`` nem
``PRAZO_BUSCA_CAPA_APPLE_S``), a ponte degrada sem erro: o diário
some (``diario_qobuz()`` devolve ``None`` e registrar é no-op) e o
teto de 30 s continua valendo pelo valor local -- quem chama impõe
o prazo por fora (ver ``qobuz_dl.apple.cover``). Editável no
a-Shell com núcleo antigo ou novo: nenhum dos dois quebra.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Optional

logger = logging.getLogger(__name__)

# Variável deste programa; o nome genérico do núcleo continua valendo
# quando a do Qobuz não está definida (quem desligou p/ todos os
# programas ultra não precisa repetir por programa).
ENV_DIARIO_QOBUZ = "QOBUZ_DL_DIARIO_ERROS"
ENV_DIARIO_NUCLEO = "ULTRA_DIARIO_ERROS"

# Teto único da busca de capa Apple, igual nos três programas: 15 s
# cortava busca lenta que entregaria, e sem teto as consultas de 8 s
# somavam minutos segurando tags/lote. Com o núcleo novo o valor vem
# dele (``ultra_core.pipeline.PRAZO_BUSCA_CAPA_APPLE_S``); com o
# publicado antigo, vale o mesmo número aqui.
try:
    from ultra_core.pipeline import PRAZO_BUSCA_CAPA_APPLE_S
except Exception:  # núcleo antigo sem o teto nomeado
    PRAZO_BUSCA_CAPA_APPLE_S = 30.0

# ``Any`` de propósito: com o núcleo novo os nomes vêm tipados dele e
# com o antigo viram ``None``/reserva -- anotar com o tipo do núcleo
# novo faria o mypy (que roda com o 0.10.8 do pin) recusar o ramo
# antigo, que continua suportado no editável/a-Shell.
DiarioErros: Any = None
_diario_compartilhado: Any = None

try:
    from ultra_core.diario_erros import DiarioErros as _DiarioErrosNucleo
    from ultra_core.diario_erros import chave_segura as chave_segura
    from ultra_core.diario_erros import (
        diario_compartilhado as _diario_compartilhado_nucleo,
    )
    from ultra_core.diario_erros import sanitizar_motivo as sanitizar_motivo

    DiarioErros = _DiarioErrosNucleo
    _diario_compartilhado = _diario_compartilhado_nucleo

    _NUCLEO_TEM_DIARIO = True
except Exception:  # núcleo publicado antigo: sem diário que aprende
    _NUCLEO_TEM_DIARIO = False

    def chave_segura(*partes: Any) -> str:
        """Sem núcleo novo não há diário: chave vazia (nada aprende)."""
        return ""

    def sanitizar_motivo(motivo: Any) -> str:
        """Sem núcleo novo nada é gravado; devolve texto curto."""
        return " ".join(str(motivo or "").split())[:200]


def nucleo_tem_diario() -> bool:
    """True quando o ultra-core instalado já tem o diário que aprende."""
    return _NUCLEO_TEM_DIARIO


def env_diario_efetiva() -> str:
    """Nome da variável que manda no diário deste programa.

    ``QOBUZ_DL_DIARIO_ERROS`` definida (mesmo vazia) vence; sem ela,
    ``ULTRA_DIARIO_ERROS`` definida vale; sem nenhuma, a do Qobuz é
    o nome documentado (o arquivo mora na pasta de config).
    """
    if ENV_DIARIO_QOBUZ in os.environ:
        return ENV_DIARIO_QOBUZ
    if ENV_DIARIO_NUCLEO in os.environ:
        return ENV_DIARIO_NUCLEO
    return ENV_DIARIO_QOBUZ


def _pasta_config() -> Optional[str]:
    # Import tardio: utils importa os shims da Apple, que importam
    # esta ponte pelo vocabulário.
    try:
        from qobuz_dl.utils import get_config_paths

        return get_config_paths()["config_path"]
    except Exception:
        logger.debug("Diário de erros sem pasta de config", exc_info=True)
        return None


def diario_qobuz() -> Any:
    """Diário compartilhado do programa (capa, letras e downloads).

    ``None`` com o núcleo antigo: quem chama passa ``diario=None``
    p/ a capa/letras (o núcleo novo cria o compartilhado dele pela
    pasta/env do vocabulário) e os registros de download viram
    no-op. Nunca levanta: diário é ajuda, não derruba a busca.
    """
    if not _NUCLEO_TEM_DIARIO or _diario_compartilhado is None:
        return None
    try:
        return _diario_compartilhado(_pasta_config, env=env_diario_efetiva())
    except Exception:
        logger.debug("Diário de erros indisponível", exc_info=True)
        return None


def diario_somente_memoria() -> Any:
    """Diário só desta sessão, sem arquivo (simulação ``--dry-run``).

    A simulação promete que nada será gravado: consultar as fontes
    não pode gravar falhas nem limpar penalidades no diário
    persistente que as execuções reais consultam. ``None`` com o
    núcleo antigo (lá não há diário nenhum). Nunca levanta.
    """
    if not _NUCLEO_TEM_DIARIO or DiarioErros is None:
        return None
    try:
        return DiarioErros()
    except Exception:
        logger.debug("Diário de memória indisponível", exc_info=True)
        return None


def _tipo_falha(motivo: Any) -> str:
    texto = str(motivo or "").lower()
    if "timeout" in texto or "prazo" in texto or "demorou" in texto:
        return "prazo"
    if any(
        marca in texto
        for marca in ("429", "limite", "rate", "503", "502", "504", "conex")
    ):
        return "rede"
    return "erro"


async def consultar_download(chave: str) -> Any:
    """Decisão do diário antes de baixar a faixa (ou ``None``).

    O áudio tem uma fonte só (Qobuz): a decisão NUNCA pula a faixa
    nem rebaixa a qualidade pedida -- pular seria perder conteúdo e
    ``--force``/retry explícito mandam tentar. Ela é consultada p/
    o aprendizado ficar completo (motivo conhecido vai p/ o log) e
    p/ o registro de sucesso/falha fechar o ciclo da mesma chave.
    """
    diario = diario_qobuz()
    if diario is None or not chave:
        return None
    try:
        return await asyncio.to_thread(diario.decisao, "download", "qobuz", chave)
    except Exception:
        logger.debug("Falha ao consultar o diário de erros", exc_info=True)
        return None


async def registrar_download(
    chave: str,
    *,
    sucesso: bool,
    motivo: Any = "",
    duracao_s: Optional[float] = None,
    fallback: bool = False,
) -> None:
    """Aprende com o resultado do download da faixa, sem bloquear o laço.

    Sucesso no nível pedido limpa a penalidade da chave; falha
    temporária anota tipo/motivo sanitizado/duração (o núcleo redige
    URL/token na entrada). Outra qualidade entregue NÃO é sucesso limpo:
    é a qualidade pedida que falhou com o fallback funcionando --
    registra a falha contra o nível pedido com o fallback marcado
    (``registrar_sucesso`` apagaria a entrada antes de o fallback
    ser anotado, e sem entrada o diário não aprende nada).
    Ausência legítima (amostra, fora do intervalo, qualidade não
    atendida sem downgrade) não passa por aqui: quem chama só
    registra download tentado de verdade. Nunca levanta.
    """
    diario = diario_qobuz()
    if diario is None or not chave:
        return

    def _registrar() -> None:
        if sucesso and fallback:
            diario.registrar_falha(
                "download",
                "qobuz",
                chave,
                tipo="qualidade",
                motivo="nível pedido indisponível nesta tentativa; entregue em outra qualidade",
                duracao_s=duracao_s,
                fallback="outra-qualidade",
            )
        elif sucesso:
            diario.registrar_sucesso("download", "qobuz", chave)
        else:
            diario.registrar_falha(
                "download",
                "qobuz",
                chave,
                tipo=_tipo_falha(motivo),
                motivo=motivo,
                duracao_s=duracao_s,
                fallback="outra-qualidade" if fallback else "",
            )

    try:
        await asyncio.to_thread(_registrar)
    except Exception:
        logger.debug("Falha ao anotar no diário de erros", exc_info=True)


__all__ = [
    "ENV_DIARIO_NUCLEO",
    "ENV_DIARIO_QOBUZ",
    "PRAZO_BUSCA_CAPA_APPLE_S",
    "DiarioErros",
    "chave_segura",
    "consultar_download",
    "diario_qobuz",
    "diario_somente_memoria",
    "env_diario_efetiva",
    "nucleo_tem_diario",
    "registrar_download",
    "sanitizar_motivo",
]
