"""Diário append-only (``.jsonl``) para os progressos de ``tags``/``lyrics``.

Antes, cada gravação periódica do progresso relia e reescrevia o JSON
inteiro (todos os arquivos já processados): numa biblioteca grande isso é
quadrático e a gravação periódica vira o gargalo do retroativo. Agora cada
arquivo concluído é UMA linha anexada ao diário (custo constante, sem reler
nada) e o JSON canônico (snapshot) só é reescrito na compactação — no fim
da execução ou quando o diário cresce demais em relação ao estado.

Crash-safety:

* a linha é anexada com ``flush`` na hora; queda do processo perde no
  máximo a linha que estava sendo escrita;
* a leitura tolera a última linha rasgada/truncada — inclusive corte no
  meio de um caractere multibyte (a leitura é em bytes e cada linha é
  decodificada separadamente; linha ilegível é pulada, as anteriores
  valem);
* ao anexar depois de uma linha rasgada, uma quebra de linha isola o
  fragmento antes, para o evento novo não grudar nele e se perder junto;
* cada evento tem ``seq`` crescente e o snapshot guarda o último ``seq``
  aplicado: compactar é gravar o snapshot (atômico) e só depois esvaziar o
  diário — cair entre os dois não duplica nada, porque a releitura pula
  ``seq`` já aplicado.

Só biblioteca padrão (a-Shell intacto).
"""

from __future__ import annotations

import json
import logging
import os
import threading
from typing import Any

logger = logging.getLogger(__name__)


def ler_eventos(caminho: str) -> list[dict[str, Any]]:
    """Eventos legíveis do diário, na ordem; linha rasgada é pulada."""
    try:
        with open(caminho, "rb") as handle:
            bruto = handle.read()
    except OSError:
        return []
    eventos: list[dict[str, Any]] = []
    for linha in bruto.split(b"\n"):
        if not linha.strip():
            continue
        try:
            evento = json.loads(linha.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            # Linha truncada por queda no meio da escrita (pode ter
            # cortado um caractere multibyte): o evento se perde, os
            # anteriores continuam valendo.
            continue
        if isinstance(evento, dict):
            eventos.append(evento)
    return eventos


class DiarioAppend:
    """Anexa eventos a um ``.jsonl``, um por linha, com ``seq`` crescente."""

    def __init__(self, caminho: str, seq_inicial: int = 0) -> None:
        self.caminho = caminho
        self.seq = seq_inicial
        self.linhas = 0  # linhas já no arquivo (p/ decidir a compactação)
        self._handle: Any = None
        self._isolado = False  # já conferiu a cauda rasgada neste processo
        self._lock = threading.Lock()

    def _abrir(self) -> Any:
        if self._handle is None:
            pasta = os.path.dirname(self.caminho)
            if pasta:
                os.makedirs(pasta, exist_ok=True)
            self._handle = open(self.caminho, "ab")
            if not self._isolado:
                self._isolado = True
                # Cauda rasgada de uma queda anterior: isola o fragmento
                # com uma quebra de linha antes do primeiro evento novo.
                try:
                    tamanho = os.path.getsize(self.caminho)
                    if tamanho:
                        with open(self.caminho, "rb") as leitura:
                            leitura.seek(tamanho - 1)
                            if leitura.read(1) != b"\n":
                                self._handle.write(b"\n")
                                self._handle.flush()
                except OSError:
                    logger.debug(
                        "Não conferi a cauda do diário %s", self.caminho, exc_info=True
                    )
        return self._handle

    def anexar(self, evento: dict[str, Any]) -> int:
        """Anexa ``evento`` (com o próximo ``seq``) e devolve o ``seq``."""
        with self._lock:
            self.seq += 1
            registro = {"seq": self.seq, **evento}
            linha = json.dumps(registro, ensure_ascii=False).encode("utf-8") + b"\n"
            handle = self._abrir()
            handle.write(linha)
            handle.flush()
            self.linhas += 1
            return self.seq

    def fechar(self) -> None:
        with self._lock:
            if self._handle is not None:
                try:
                    self._handle.close()
                except OSError:
                    logger.debug("Não fechei o diário %s", self.caminho, exc_info=True)
                self._handle = None

    def esvaziar(self) -> None:
        """Apaga o diário (depois da compactação gravar o snapshot)."""
        self.fechar()
        with self._lock:
            try:
                os.remove(self.caminho)
            except OSError:
                # Já não existe: é o estado que queríamos.
                pass
            self.linhas = 0
            self._isolado = False
