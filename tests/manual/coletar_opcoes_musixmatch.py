# PARA TESTAR USE: python3 -m tests.manual.coletar_opcoes_musixmatch
"""Roda `listar_opcoes_musixmatch` para várias músicas e guarda tudo num arquivo.

Feito para o a-Shell (sem bash, sem subprocess): chama o listador dentro do
próprio Python e copia a saída para a tela e para o arquivo.

Opções:
  --saida CAMINHO   arquivo de saída (padrão: ~/Documents/opcoes_musixmatch.txt,
                    ou o diretório atual se essa pasta não existir)
  --pausa SEG       espera entre músicas (padrão: 5; evita bloqueio do Musixmatch)
"""

import argparse
import contextlib
import io
import os
import sys
import time

from tests.manual import listar_opcoes_musixmatch as lo

# (artista, título, álbum, duração aproximada em segundos)
MUSICAS = [
    ("Ed Sheeran", "Shape of You", "÷ (Deluxe)", 233),
    ("Billie Eilish", "bad guy", "WHEN WE ALL FALL ASLEEP, WHERE DO WE GO?", 194),
    ("Adele", "Hello", "25", 295),
    ("Coldplay", "Viva La Vida", "Viva la Vida or Death and All His Friends", 242),
    ("Luis Fonsi", "Despacito", "Vida", 228),
    ("Harry Styles", "As It Was", "Harry's House", 167),
]


class _Tee(io.TextIOBase):
    """Escreve na tela e no arquivo ao mesmo tempo."""

    def __init__(self, *destinos):
        self.destinos = destinos

    def write(self, texto):
        for d in self.destinos:
            d.write(texto)
            d.flush()
        return len(texto)


def _saida_padrao() -> str:
    docs = os.path.expanduser("~/Documents")
    pasta = docs if os.path.isdir(docs) else os.getcwd()
    return os.path.join(pasta, "opcoes_musixmatch.txt")


def rodar_uma(artista: str, titulo: str, album: str, duracao: int) -> int:
    """Roda o listador para uma música sem deixar um erro dela parar as outras."""
    argv_antigo = sys.argv
    sys.argv = [
        "listar_opcoes_musixmatch",
        artista,
        titulo,
        "--album",
        album,
        "--duracao",
        str(duracao),
        "--max",
        "6",
    ]
    try:
        return lo.main()
    except SystemExit as e:
        return int(e.code or 0)
    except Exception as e:  # rede caiu, resposta estranha...
        print(f"ERRO em {artista} -- {titulo}: {e!r}")
        return 1
    finally:
        sys.argv = argv_antigo


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--saida", default=None)
    ap.add_argument("--pausa", type=float, default=5.0)
    a = ap.parse_args()
    caminho = a.saida or _saida_padrao()
    with open(caminho, "w", encoding="utf-8") as arq:
        with contextlib.redirect_stdout(_Tee(sys.stdout, arq)):
            for i, (artista, titulo, album, duracao) in enumerate(MUSICAS):
                if i:
                    time.sleep(a.pausa)
                print(f"\n##### {artista} -- {titulo} #####")
                rodar_uma(artista, titulo, album, duracao)
    print(f"\nPronto. Resultado salvo em: {caminho}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
