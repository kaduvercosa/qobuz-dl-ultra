"""Falsos positivos conhecidos do Vulture.

Este arquivo nunca é importado pelo programa; ele só é lido pelo Vulture
(workflow qualidade.yml e `[tool.vulture]` do pyproject.toml).
"""

# Usado apenas dentro de anotações em texto/cast em core.como_texto_formatado,
# por isso o Vulture o enxerga como import sem uso.
AnyFormattedText  # noqa: F821

# Constante histórica do ui, lida via globals() na tradução de cores.
BG  # noqa: F821

# Parâmetro de compatibilidade de tag_flac/tag_mp3: sem capa nova o
# slot 06 antigo fica sempre (endereço fixo), então ele não decide
# mais nada, mas chamadores antigos continuam passando o argumento.
preserve_cover_info  # noqa: F821
