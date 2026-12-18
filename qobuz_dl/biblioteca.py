"""Vocabulário Qobuz da biblioteca compartilhada (Fase 3 do núcleo).

A organização em disco e os arquivos de estado (``library.db``, banco de
dedup ``qobuz_dl.db``, sentinela ``.streamrip.json``, nomes e scan) vivem
no pacote `ultra-core` (``ultra_core.biblioteca``, ultra-core 0.3.0),
compartilhados com o tidal-dl-ultra. Aqui fica só o que é deste
programa, no mesmo espírito de ``link_tags.VOCABULARIO`` (tags):

- ``source="qobuz"``: valor gravado em ``albums.source``/``sync_runs`` e
  no campo ``source`` da sentinela;
- chaves de ID de álbum lidas pelo scan: ``QDL_ALBUM_ID`` (legada) e
  ``QOBUZALBUMID`` -- ``TIDALALBUMID`` NÃO entra: ID de outro serviço
  não casa com o catálogo deste (biblioteca mista na mesma árvore);
- nome do arquivo de dedup ``qobuz_dl.db`` (o tidal usa
  ``tidal_dl.db``; os registros não se misturam na mesma pasta);
- qualidade assumida ao migrar o banco de dedup v1 (só ``id``): 27,
  como o ``db.py`` antigo já fazia.

Os módulos históricos (``library_db``, ``sentinel``, ``db``,
``library_scan``, ``constants``) viraram shims/wrappers sobre o núcleo
com este vocabulário, preservando imports e comportamento.
"""

from __future__ import annotations

from ultra_core.biblioteca import VocabularioBiblioteca

VOCABULARIO = VocabularioBiblioteca(
    source="qobuz",
    chaves_id_album=("QDL_ALBUM_ID", "QOBUZALBUMID"),
    nome_arquivo_dedup="qobuz_dl.db",
    qualidade_padrao_legado=27,
)

__all__ = ["VOCABULARIO", "VocabularioBiblioteca"]
