"""Renderizacao do comando ``qobuz-dl stats``.

Este codigo vivia inline dentro de ``cli.async_main()`` -- cerca de 130 linhas
de layout de terminal no meio da funcao de roteamento de comandos, que ainda
por cima faziam parsing manual de ``sys.argv[2] == "--artistas"`` mesmo com o
argparse (``commands.stats_args``) ja' registrando essa flag corretamente.

Agora e' um modulo proprio que:
  * recebe os argumentos ja' parseados pelo argparse (sem tocar em sys.argv);
  * desenha tudo pela camada unica ``qobuz_dl.ui`` (uma largura, um conjunto
    de breakpoints, um lock de terminal);
  * retorna o codigo de saida em vez de chamar ``sys.exit()`` por conta
    propria, o que torna a funcao testavel.
"""

from typing import Any

from qobuz_dl import ui
from qobuz_dl.db import get_stats

# Largura dos paineis: o mesmo desenhista de caixas do resto do programa
# (`ui.header`/`ui.emit_box`), com teto proprio; em terminal estreito a caixa
# encolhe sozinha. Rotulos curtos: abaixo de ~40 colunas o painel limita o
# rotulo a metade da largura interna.
_COLS_PAINEL = ui.PAINEL_COLS
_NOME_MIN = 14  # abaixo disso o nome do artista fica pequeno demais: empilha
_GLIFO_LISTA = "\u00b7"


def _fmt_date(value: Any) -> Any:
    """``2019-05-31T...`` -> ``31/05/2019`` (ou ``?`` quando ausente)."""
    if not value:
        return "?"
    try:
        year, month, day = value[:10].split("-")
        return f"{day}/{month}/{year}"
    except (ValueError, AttributeError):
        return value


def _painel(titulo: str, linhas: list, primeiro: bool = False) -> list:
    """Painel de pares rotulo/valor no desenho unico (linhas prontas)."""
    return ui.apresentacao().painel(titulo, pares=linhas)


def _linhas_top_artistas(top: list) -> list:
    """Linhas do ranking: nome + barra na mesma linha, ou empilhadas se estreito."""
    inner = ui.box_width(_COLS_PAINEL) - 4
    peak = top[0][1] or 1
    largura_contagem = len(str(max(count for _, count in top)))
    blocos = max(6, min(20, inner // 4))
    # "NN. " + nome + " " + barra + " " + contagem
    nome_col = inner - 4 - 1 - blocos - 1 - largura_contagem
    linhas = []
    for rank, (artist, count) in enumerate(top, 1):
        if nome_col >= _NOME_MIN:
            gauge = ui.bar_gauge(count, peak, max_blocks=blocos)
            nome = ui.pad_cells(ui.truncate(artist, nome_col), nome_col)
            linhas.append(f"{rank:>2}. {nome} {gauge} {count}")
        else:
            # Nome numa linha, barra recuada na linha de baixo.
            blocos_estreito = max(3, inner - 4 - 1 - largura_contagem)
            gauge = ui.bar_gauge(count, peak, max_blocks=min(20, blocos_estreito))
            linhas.append(f"{rank:>2}. {ui.truncate(artist, inner - 4)}")
            linhas.append(f"    {gauge} {count}")
    return linhas


def render_stats(
    db_path: Any, show_all_artists: bool = False, como_json: bool = False
) -> int:
    """Imprime o relatorio de estatisticas. Retorna o codigo de saida.

    Com ``como_json`` sai so o JSON das estatisticas (as mesmas chaves de
    ``db.get_stats``; ``artist_list`` so entra com ``show_all_artists``). Banco
    vazio ou ausente vira o dicionario zerado, nunca texto.
    """
    stats = get_stats(db_path)

    if como_json:
        dados = dict(stats or {})
        if not show_all_artists:
            dados.pop("artist_list", None)
        ui.emit_json(dados)
        return 0

    ap = ui.apresentacao()
    if not stats or stats.get("total", 0) == 0:
        ap.emitir(
            ap.painel(
                "ESTATÍSTICAS",
                linhas=[
                    "[!] Nenhum dado encontrado. Comece a baixar para "
                    "popular as estatísticas."
                ],
            )
        )
        return 0

    total = stats["total"] or 1
    blocos = []

    # --- Totais gerais (mesmo conteúdo nos dois programas) ---
    blocos.append(
        _painel(
            "BIBLIOTECA",
            [
                ("Downloads", str(stats["total"])),
                ("Álbuns", str(stats["albums"])),
                ("Avulsas", str(stats["tracks"])),
                ("Artistas", str(stats["unique_artists"])),
                ("Álbuns únicos", str(stats["unique_albums"])),
            ],
        )
    )

    # --- Qualidade ---
    hires_pct = stats["hires"] * 100 // total
    met_pct = stats["quality_met"] * 100 // total
    qualidade = [
        ("Hi-Res ≥24bit", f"{stats['hires']} ({hires_pct}%)"),
        ("Meta atingida", f"{stats['quality_met']} ({met_pct}%)"),
        ("Reduzida", str(stats["quality_not_met"])),
    ]
    if stats.get("bit_depths"):
        depths = " / ".join(
            f"{k}bit→{v}" for k, v in list(stats["bit_depths"].items())[:5]
        )
        qualidade.append(("Bit depths", depths))
    if stats.get("sample_rates"):
        rates = " / ".join(
            f"{k}kHz→{v}" for k, v in list(stats["sample_rates"].items())[:5]
        )
        qualidade.append(("Sample rates", rates))
    blocos.append(_painel("QUALIDADE DE ÁUDIO", qualidade))

    # --- Formatos (contagem do núcleo, igual nos dois) ---
    if stats.get("formats"):
        blocos.append(
            _painel(
                "FORMATOS",
                [
                    (fmt, f"{count} ({count * 100 // total}%)")
                    for fmt, count in stats["formats"].items()
                ],
            )
        )

    # --- Álbuns por ano ---
    anos = stats.get("by_year") or {}
    if anos:
        pico = max(anos.values()) or 1
        blocos.append(
            ap.painel(
                "ÁLBUNS POR ANO",
                linhas=[
                    f"{ano}  {ui.bar_gauge(qtd, pico, max_blocks=20)} {qtd}"
                    for ano, qtd in sorted(anos.items(), reverse=True)
                ],
            )
        )

    # --- Datas ---
    if stats.get("oldest") or stats.get("newest"):
        blocos.append(
            _painel(
                "PERÍODO",
                [
                    ("Mais antigo", _fmt_date(stats["oldest"])),
                    ("Mais recente", _fmt_date(stats["newest"])),
                ],
            )
        )

    # --- Top artistas ---
    if stats.get("top_artists"):
        blocos.append(
            ap.painel("TOP ARTISTAS", linhas=_linhas_top_artistas(stats["top_artists"]))
        )

    # --- Últimos downloads ---
    ultimos = stats.get("latest") or []
    if ultimos:
        linhas_ultimos = []
        for item in ultimos[:10]:
            if isinstance(item, dict):
                artista = item.get("artist") or item.get("artista") or ""
                titulo = (
                    item.get("album") or item.get("title") or item.get("titulo") or ""
                )
                texto = " - ".join(x for x in (artista, titulo) if x)
            else:
                texto = str(item)
            if texto:
                linhas_ultimos.append(texto)
        if linhas_ultimos:
            blocos.append(ap.painel("ÚLTIMOS", linhas=linhas_ultimos))

    # --- Lista completa de artistas ---
    if show_all_artists:
        blocos.append(
            ap.painel(
                f"TODOS OS ARTISTAS ({stats['unique_artists']})",
                linhas=[str(artist) for artist in stats["artist_list"]],
            )
        )
    else:
        blocos.append(
            ap.comando_sugerido(
                "qobuz-dl stats --artistas",
                rotulo="Para ver todos",
            )
        )

    ap.emitir(*blocos)
    return 0
