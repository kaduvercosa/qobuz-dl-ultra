# ============================================================================
# commands.py
# Define TODOS os comandos (subcomandos) e opções de linha de comando (CLI)
# do qobuz-dl-ultra usando argparse.
# ============================================================================

import argparse
import os
from typing import Any

from qobuz_dl import __version__, ui
from qobuz_dl.color import ANSI_BOLD
from qobuz_dl.color import RESET as OFF

# ----------------------------------------------------------------------------
# Códigos de saída (documentados; `docs/COMANDOS.md` é gerado a partir daqui)
# ----------------------------------------------------------------------------
# Regra geral de todos os comandos: 0 = deu certo, 1 = falhou (total ou em
# parte), 2 = uso errado (ação desconhecida, argumento faltando). Ctrl+C sai
# com 130 (igual ao tidal). Só entram em SAIDA_POR_COMANDO os conferidos
# no código-fonte; os demais seguem a regra geral.
CODIGOS_DE_SAIDA = (
    (0, "deu certo"),
    (1, "falhou, no todo ou em parte"),
    (2, "uso errado: ação desconhecida ou argumento que falta"),
    (130, "interrompido com Ctrl+C"),
)

SAIDA_POR_COMANDO = {
    "doctor": "1 se alguma verificação deu FAIL (avisos não contam)",
    "config": "1 se o config.ini não existe ou está vazio, a opção não existe, o valor é recusado ou o arquivo não pôde ser gravado; 2 se falta CHAVE ou VALOR",
    "duplicates": "1 se a pasta não existe, se o --desfazer deixou algo sem devolver ou se algum arquivo não pôde ser movido",
    "cleanup": "1 se a pasta não existe",
    "fila": "2 se falta o link (adicionar, nome), o argumento é inválido ou algum link adicionado não é do Qobuz; com baixar/retry, 1 se algum link não baixou (ele fica em .falhou; 'qobuz-dl retry' baixa o que faltou) ou se a fila estava ocupada por outro download; retry sem falha sai 0",
    "adicionar": "2 se falta o link ou algum link não é do Qobuz/Tidal (o mesmo que 'fila adicionar'; --simular não grava)",
    "retry": "1 se algum falho da fila continuou falho ou a fila estava ocupada; 2 se o N do retry não existe; sem falha, 0 com 'Nenhuma falha para repetir.'",
    "library": "1 em reconcile com sentinelas inválidas; 2 para ação desconhecida ou --json em reset-stuck/unmark",
    "scan": "1 se a pasta não existe",
    "sync-favorites": "1 se algum download falhou",
    "organize": "1 se houve conflito ou erro ao mover arquivos",
    "update": "1 se não conseguiu consultar o PyPI ou o pip falhou; com --check, 10 se há versão mais nova",
}


# ----------------------------------------------------------------------------
# Formatter customizado do argparse: ajusta a largura do texto de ajuda
# de acordo com o tamanho do terminal (evita quebras de linha feias).
# ----------------------------------------------------------------------------
class CustomHelpFormatter(argparse.RawTextHelpFormatter):
    def __init__(
        self,
        prog: Any,
        indent_increment: int = 2,
        max_help_position: int = 50,
        width: Any = None,
    ) -> None:
        """Initialize formatter with terminal-aware width calculation."""
        try:
            term_width = ui.raw_width(fallback=(100, 24))
            width = term_width
        except Exception:
            width = 100
            term_width = 100

        max_pos = min(50, max_help_position, max(24, int(term_width * 0.4)))
        super().__init__(prog, indent_increment, max_pos, width)


# ----------------------------------------------------------------------------
# ArgumentParser customizado: traduz textos padrão do argparse para português
# e colore títulos e flags no terminal.
# ----------------------------------------------------------------------------
class ColoredArgumentParser(argparse.ArgumentParser):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs["formatter_class"] = CustomHelpFormatter
        super().__init__(*args, **kwargs)

    def error(self, message: str) -> None:  # type: ignore[override]
        """Erro de uso no desenho único: uso curto, [!] e lista legível.

        Mesmo formato nos dois programas: rótulo/comandos em accent,
        explicação na cor padrão, lista de comandos quebrada (não uma
        linha de centenas de colunas) e saída 2.
        """
        import re
        import sys
        import textwrap

        prog = self.prog.replace(" <comando> [opções]", "").strip()
        ap = ui.apresentacao()
        if " " not in prog:
            uso = f"{prog} [FLAGS] COMANDO [ARGUMENTOS]..."
        else:
            uso = " ".join(self.format_usage().split())
            uso = re.sub(r"^(usage|Uso):\s*", "", uso)
            uso = uso.replace(" <comando> [opções]", "")
        linhas = [ui.colorir_rotulo("Uso:") + f" {uso}"]

        escolha = re.search(r"invalid choice: '([^']*)' \(choose from (.+)\)$", message)
        if escolha:
            linhas += ap.conclusao(
                f"Comando desconhecido: '{escolha.group(1)}'.", status="erro"
            )
            nomes = []
            for acao in self._actions:
                if isinstance(acao, argparse._SubParsersAction):
                    nomes = [sub.dest for sub in acao._choices_actions]
            if nomes:
                linhas.append(ui.colorir_rotulo("Comandos:"))
                for trecho in textwrap.wrap(
                    ", ".join(nomes), width=68, break_long_words=False
                ):
                    linhas.append(
                        "  "
                        + " ".join(
                            ui.colorir_rotulo(n.strip(","))
                            + ("," if n.endswith(",") else "")
                            for n in trecho.split(" ")
                        )
                    )
        else:
            texto = message
            texto = re.sub(
                r"^the following arguments are required: (.+)$",
                r"faltam argumentos: \1",
                texto,
            )
            texto = re.sub(
                r"^unrecognized arguments: (.+)$",
                r"argumentos não reconhecidos: \1",
                texto,
            )
            texto = re.sub(
                r"^argument (.+?): invalid (.+?) value: (.+)$",
                r"valor inválido para \1: \3",
                texto,
            )
            linhas += ap.conclusao(
                texto[:1].upper() + texto[1:] + ("" if texto.endswith(".") else "."),
                status="erro",
            )
        linhas += ap.comando_sugerido(
            f"{prog.split()[0]} --help", rotulo="Para ver a ajuda"
        )
        sys.stderr.write("\n".join(linhas) + "\n")
        raise SystemExit(2)

    def print_help(self, file: Any = None) -> None:
        """Imprime a ajuda em painéis (mesmo estilo da tela inicial)."""
        if file is None:
            import sys

            file = sys.stdout
        try:
            texto = self._ajuda_em_paineis()
        except Exception:
            # Rede de segurança: nunca deixar `-h` quebrar por causa do visual.
            texto = self._ajuda_argparse()
        file.write(texto.lstrip("\n") + "\n")

    # Ajuda em painéis ------------------------------------------------------
    def _ajuda_em_paineis(self) -> str:
        from qobuz_dl.color import HIGHLIGHT, MUTED
        from qobuz_dl.home_screen import EXEMPLOS, render_ajuda_comando

        formatter = self._get_formatter()
        traducao = {
            "positional arguments": "Argumentos",
            "options": "Opções",
            "optional arguments": "Opções",
        }
        grupos = []
        for grupo in self._action_groups:
            itens = []
            for acao in grupo._group_actions:
                if acao.help is argparse.SUPPRESS:
                    continue
                if isinstance(acao, argparse._SubParsersAction):
                    for sub in acao._choices_actions:
                        nomes = [
                            n
                            for n, sp in acao.choices.items()
                            if sp is acao.choices[sub.dest] and n != sub.dest
                        ]
                        rotulo = sub.dest + (f" ({', '.join(nomes)})" if nomes else "")
                        itens.append((rotulo, sub.help or ""))
                    continue
                if acao.option_strings:
                    rotulo = ", ".join(acao.option_strings)
                    if acao.nargs != 0:
                        meta = formatter._format_args(
                            acao, formatter._get_default_metavar_for_optional(acao)
                        )
                        rotulo += f" {meta}"
                else:
                    rotulo = formatter._format_args(
                        acao, formatter._get_default_metavar_for_positional(acao)
                    )
                try:
                    texto = formatter._expand_help(acao) if acao.help else ""
                except Exception:
                    texto = acao.help or ""
                texto = texto.replace(
                    "show this help message and exit",
                    "mostra esta mensagem de ajuda e sai",
                )
                itens.append((rotulo, texto))
            titulo = traducao.get(grupo.title or "", grupo.title or "Opções")
            grupos.append((titulo[:1].upper() + titulo[1:], itens))
        grupos += list(getattr(self, "paineis_extras", ()))

        uso = " ".join(self.format_usage().split())
        for prefixo in ("usage:", "Uso:"):
            if uso.startswith(prefixo):
                uso = uso[len(prefixo) :].strip()
        nome = self.prog.split()[-1]
        exemplo = (self.epilog or "").strip() or EXEMPLOS.get(nome, ("", ""))[1]
        negrito = ui.c(ANSI_BOLD)
        return render_ajuda_comando(
            uso,
            self.description or "",
            grupos,
            exemplo=exemplo,
            largura=ui.width(max_width=10_000, min_width=24),
            cor=bool(negrito),
            destaque=HIGHLIGHT,
            mudo=MUTED,
            reset=OFF,
            negrito=negrito,
        )

    def _ajuda_argparse(self) -> str:
        """Ajuda antiga (texto corrido do argparse, traduzida e colorida)."""
        help_text = self.format_help()
        help_text = help_text.replace(
            "positional arguments:", "argumentos posicionais:"
        )
        help_text = help_text.replace("options:", "opções gerais:")
        help_text = help_text.replace("optional arguments:", "opções:")
        help_text = help_text.replace(
            "show this help message and exit", "mostra esta mensagem de ajuda e sai"
        )
        help_text = help_text.replace("usage:", "Uso:")
        for titulo, itens in getattr(self, "paineis_extras", ()):
            help_text += f"\n{titulo}:\n"
            for rotulo, texto in itens:
                help_text += f"  {rotulo}: {texto}\n"
        return help_text


# ----------------------------------------------------------------------------
# Chaves dos padrões de nome (-ff, -fbff, -tf): aparecem num painel próprio no
# fim da ajuda, em vez de lotar a descrição de cada opção.
# ----------------------------------------------------------------------------
CHAVES_PASTA = (
    "album_id, album_url, album_title, album_title_base, album_artist, "
    "album_genre, album_composer, label, copyright, upc, barcode, "
    "release_date, year, release_type, media_type, format, bit_depth, "
    "sampling_rate, quality_tag, quality, album_version, disc_count, track_count"
)
CHAVES_FAIXA = (
    "album_title, album_title_base, album_artist, track_id, track_artist, "
    "track_composer, track_number, isrc, bit_depth, sampling_rate, "
    "track_title, track_title_base, version, year, disc_number, release_date, "
    "quality_tag, quality, format"
)
NOTA_RELEASE_TYPE = (
    "release_type (Album/EP/Single/Compilation/Live) é calculado com correção "
    "de heurística e é o que o padrão usa; media_type vem cru da API da Qobuz "
    "e pode divergir em alguns lançamentos -- prefira release_type."
)
PAINEL_CHAVES = (
    "Chaves de formato",
    [
        ("Pasta (-ff, -fbff)", CHAVES_PASTA),
        ("Faixa (-tf)", CHAVES_FAIXA),
        ("Nota", NOTA_RELEASE_TYPE),
    ],
)


# ----------------------------------------------------------------------------
# Pasta padrão de download.
# ----------------------------------------------------------------------------
def _default_download_folder() -> str:
    """Return the default download folder based on environment (iOS-aware)."""
    ios_home = os.environ.get("QOBUZ_DL_IOS_HOME")
    if ios_home:
        return os.path.join(ios_home, "QobuzDownloads")
    return "QobuzDownloads"


# ----------------------------------------------------------------------------
# Subcomando: "search" (aliases: "interactive", "i", "fun") -- nome
# canônico igual ao tidal-dl-ultra; os nomes antigos seguem valendo.
# ----------------------------------------------------------------------------
def fun_args(subparsers: Any, default_limit: Any) -> Any:
    """Define the 'search' subcommand and its arguments."""
    interactive = subparsers.add_parser(
        "search",
        usage="qobuz-dl search [opções]",
        description="Pesquise interativamente por faixas e álbuns.",
        help="modo de pesquisa interativa",
        aliases=["interactive", "i", "fun"],
    )
    interactive.add_argument(
        "-l",
        "--limit",
        metavar="N",
        default=default_limit,
        help=f"limite de resultados da pesquisa (padrão: {default_limit})",
    )
    interactive.add_argument(
        "-sd",
        "--sort-date",
        dest="sort_date",
        action="store_true",
        default=False,
        help="ordena os resultados da busca por data de lançamento, do mais novo ao mais antigo",
    )
    interactive.add_argument(
        "-sq",
        "--skip-quality",
        dest="skip_quality",
        action="store_true",
        default=False,
        help=(
            "não pergunta a qualidade no fim da seleção: usa a de -q ou do "
            "default_quality (também interactive_skip_quality no config.ini)"
        ),
    )
    interactive.add_argument(
        "--filter-label",
        metavar="GRAVADORA",
        type=str,
        default=None,
        help="Baixa só lançamentos desta gravadora (nome, ID numérico ou URL da gravadora no Qobuz)",
    )
    return interactive


# ----------------------------------------------------------------------------
# Subcomando: "lucky"
# ----------------------------------------------------------------------------
def lucky_args(subparsers: Any) -> Any:
    """Define the 'lucky' subcommand and its arguments."""
    lucky = subparsers.add_parser(
        "lucky",
        usage="qobuz-dl lucky [opções] <BUSCA>",
        description="Baixa os primeiros <n> resultados retornados de uma pesquisa no Qobuz.",
        help="modo de download por busca automática",
    )
    lucky.add_argument(
        "-t",
        "--type",
        metavar="TIPO",
        default="album",
        help="tipo de item a pesquisar (artist, album, track, playlist) (padrão: album)",
    )
    lucky.add_argument(
        "-n",
        "--number",
        metavar="N",
        type=int,
        default=1,
        help="número de resultados para baixar (padrão: 1)",
    )
    lucky.add_argument("QUERY", metavar="BUSCA", nargs="+", help="termo de busca")
    return lucky


# ----------------------------------------------------------------------------
# Subcomando: "dl"
# ----------------------------------------------------------------------------
def _data_de_lancamento(texto: str) -> str:
    """`type=` do --since/--before: valida na hora, com a lista do formato."""
    from qobuz_dl.utils import normalizar_data_lancamento

    try:
        normalizar_data_lancamento(texto)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None
    return texto


def dl_args(subparsers: Any) -> Any:
    """Define the 'dl' subcommand and its arguments."""
    download = subparsers.add_parser(
        "dl",
        usage="qobuz-dl dl [opções] <URL_OU_ARQUIVO>",
        description="Baixa por URL de álbum, faixa, artista, gravadora ou playlist do Qobuz, ou um arquivo de texto com uma lista dessas URLs.",
        help="modo de download direto",
    )
    download.add_argument(
        "SOURCE",
        metavar="URL_OU_ARQUIVO",
        nargs="+",
        help=(
            "uma ou mais URLs (separadas por espaço) ou um arquivo de texto; "
            "@fila baixa também a fila única compartilhada do modo Atalho "
            "(python3 -m qobuz_dl.fila adicionar LINK; Qobuz e Tidal)"
        ),
    )
    download.add_argument(
        "-b",
        "--blacklist",
        metavar="ARQUIVO",
        help="Caminho para um arquivo de texto contendo palavras-chave para ignorar (blacklist)",
        type=str,
        default=None,
    )
    download.add_argument(
        "--filter-label",
        metavar="GRAVADORA",
        type=str,
        default=None,
        help="Baixa só lançamentos desta gravadora (nome, ID numérico ou URL da gravadora no Qobuz)",
    )
    download.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Simula o que seria baixado sem fazer o download de fato.",
    )
    download.add_argument(
        "--since",
        metavar="DATA",
        type=_data_de_lancamento,
        default=None,
        help="Baixa apenas lançamentos a partir desta data, inclusive (YYYY-MM-DD ou YYYY).",
    )
    download.add_argument(
        "--before",
        metavar="DATA",
        type=_data_de_lancamento,
        default=None,
        help="Baixa apenas lançamentos até esta data, inclusive (YYYY-MM-DD ou YYYY).",
    )
    download.add_argument(
        "--tag-only",
        action="store_true",
        default=False,
        help="Reaplica as tags nos arquivos já baixados sem baixar novamente. Pula ausentes.",
    )
    download.add_argument(
        "--abrir-pasta",
        dest="abrir_pasta",
        action="store_true",
        default=False,
        help="ao terminar, abre a pasta de downloads no gerenciador de arquivos (Explorer/Finder/xdg-open; no iOS/a-Shell não há rota e nada acontece)",
    )
    download.add_argument(
        "--notificar",
        action="store_true",
        default=False,
        help="avisa o fim do download com notificação do sistema (opt-in; também notificar = true no config.ini)",
    )
    download.add_argument(
        "--no-sentinel",
        action="store_true",
        default=False,
        help="não grava o arquivo .streamrip.json (sentinela de dedup) nas pastas dos álbuns",
    )
    return download


# ----------------------------------------------------------------------------
# Subcomando: "auth" (alias: "login")
# ----------------------------------------------------------------------------
def auth_args(subparsers: Any) -> Any:
    """Define the 'auth' subcommand and its arguments."""
    auth = subparsers.add_parser(
        "auth",
        usage="qobuz-dl auth [opções]",
        description=(
            "Mostra o perfil, a assinatura, os limites e os dados da conta; com "
            "-l/--login/--manual atualiza e-mail e token manualmente; --oauth "
            "inicia a autenticação pelo navegador, com alternativa de URL "
            "colada. Também responde por login (OAuth direto, como no "
            "tidal-dl-ultra), user, account, profile, me e info. O token fica "
            "no keyring ou em credentials.json (0600), nunca no config.ini; "
            "para sair da conta, use logout."
        ),
        help="exibe a conta e a assinatura, ou atualiza as credenciais de login",
        aliases=["login", "user", "account", "profile", "me", "info"],
    )
    auth.add_argument(
        "-l",
        "--login",
        action="store_true",
        help="Atualizar e-mail e token de autenticação.",
    )
    auth.add_argument(
        "--oauth",
        action="store_true",
        help=(
            "Autenticar pela página oficial do Qobuz e capturar o token "
            "automaticamente."
        ),
    )
    auth.add_argument(
        "--oauth-no-browser",
        action="store_true",
        help=(
            "Usar OAuth sem callback local: exibe o link e aceita a URL de "
            "retorno colada (iPad/EC2)."
        ),
    )
    auth.add_argument(
        "--manual",
        action="store_true",
        help="Atualizar e-mail e token manualmente (o mesmo que -l).",
    )
    auth.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="Exibe o JSON bruto retornado pelo endpoint user/get",
    )
    return auth


def logout_args(subparsers: Any) -> Any:
    """Define o subcomando 'logout' (o mesmo nome do tidal-dl-ultra)."""
    return subparsers.add_parser(
        "logout",
        usage="qobuz-dl logout",
        description=(
            "Apaga o login salvo neste aparelho: o item do keyring, o "
            "credentials.json e qualquer segredo antigo ainda no config.ini. "
            "E-mail, preferências e a pasta de downloads ficam; para voltar, "
            "rode login. Funciona mesmo sem config.ini ou com ele quebrado."
        ),
        help="apaga o token salvo neste aparelho",
    )


# ----------------------------------------------------------------------------
# Apelidos de "auth": "user", "account", "profile", "me", "info"
# ----------------------------------------------------------------------------
# O antigo subcomando separado "user" foi unificado ao "auth" (veja auth_args).


# ----------------------------------------------------------------------------
# Subcomando: "lyrics"
# ----------------------------------------------------------------------------
def _provedor_de_letra(texto: str) -> tuple[str, ...]:
    """`type=` do --provedor: valida os nomes na hora, com a lista dos válidos."""
    from qobuz_dl.provedores_letra import normalizar_provedores_de_letra

    try:
        return normalizar_provedores_de_letra(texto)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def _add_rede_args(group: Any) -> None:
    """Opções de rede do download: o `dl` e o `fila baixar` usam as mesmas."""
    group.add_argument(
        "--max-workers",
        "--concurrency",
        dest="max_workers",
        type=int,
        metavar="N",
        help="número máximo de downloads paralelos (padrão: 3; 1 = sequencial; também lê max_workers do config.ini)",
    )
    group.add_argument(
        "--segment-workers",
        type=int,
        metavar="N",
        help="threads usadas internamente no fallback de download segmentado",
    )
    group.add_argument(
        "--download-parts",
        type=int,
        metavar="N",
        help=(
            "conexões por arquivo de áudio inteiro (1 a 4; padrão: 1 -- uma só). "
            "Divide o arquivo em faixas de bytes; se o servidor não aceitar, "
            "volta sozinho para uma conexão. Com --max-workers > 1 o total de "
            "conexões é limitado"
        ),
    )


def _add_provedor_arg(parser: Any) -> None:
    """--provedor NOME[,NOME]: restringe a busca de letras (lyrics e downloads)."""
    parser.add_argument(
        "--provedor",
        "--lyrics-provider",
        dest="lyrics_providers",
        action="extend",
        type=_provedor_de_letra,
        metavar="NOME",
        default=argparse.SUPPRESS,
        help=(
            "busca letras só nesta fonte: qobuz, lrcred, betterlyrics, binilyrics, "
            "lyricsplus, simpmusic, musixmatch, lrclib, unison, kugou ou megalobiz "
            "(vários: separe por vírgula ou repita a opção; a ordem da cascata não "
            "muda). Sem a opção, usa todas. SimpMusic requer um YouTube video ID "
            "disponível nos metadados. Também lê lyrics_providers do config.ini"
        ),
    )


def _add_only_synced_lyrics_args(parser: Any) -> None:
    """--only-synced-lyrics/--no-only-synced-lyrics: padrão ligado.

    Só letra sincronizada entra (plana/TTML sem tempos é
    descartada e letra existente não é apagada/rebaixada). A flag
    positiva liga na sessão mesmo com ``false`` no config.ini; a
    negativa desliga na sessão. Mesmo desligado, a cascata atual
    continua gravando só sincronizada -- desligar não promete
    letra plana.
    """
    parser.add_argument(
        "--only-synced-lyrics",
        dest="only_synced_lyrics",
        action="store_true",
        default=argparse.SUPPRESS,
        help=(
            "só grava letra sincronizada: letra plana ou TTML sem "
            "tempos é descartada e letra já existente é preservada "
            "(padrão ligado: only_synced_lyrics = true no config.ini; "
            "a flag liga só nesta sessão)"
        ),
    )
    parser.add_argument(
        "--no-only-synced-lyrics",
        dest="no_only_synced_lyrics",
        action="store_true",
        default=argparse.SUPPRESS,
        help=(
            "desliga only_synced_lyrics só nesta sessão (o padrão é "
            "ligado); mesmo desligado, a cascata atual continua "
            "gravando só letra sincronizada, sem letra plana"
        ),
    )


def _add_traducao_automatica_arg(parser: Any) -> None:
    """--lyrics-auto-translation: opt-in liga-só (igual ao tidal)."""
    parser.add_argument(
        "--lyrics-auto-translation",
        dest="lyrics_auto_translation",
        action="store_true",
        default=argparse.SUPPRESS,
        help=(
            "tradução automática opt-in pelo Google Tradutor web não "
            "oficial: as linhas da letra são enviadas ao Google e ela só "
            "entra quando nenhuma fonte traz tradução humana (ou "
            "lyrics_auto_translation = true no config.ini; padrão "
            "desligado)"
        ),
    )
    parser.add_argument(
        "--no-lyrics-auto-translation",
        dest="no_lyrics_auto_translation",
        action="store_true",
        default=argparse.SUPPRESS,
        help=(
            "desliga a tradução automática só nesta sessão, mesmo com "
            "lyrics_auto_translation = true no config.ini (nenhuma "
            "linha é enviada ao Google)"
        ),
    )


def _add_formato_local_letra_args(parser: Any) -> None:
    """--lyrics-format/--lyrics-location: formato x local independentes."""
    parser.add_argument(
        "--lyrics-format",
        dest="lyrics_format",
        choices=["lrc", "ttml", "ambos"],
        default=argparse.SUPPRESS,
        metavar="FORMATO",
        help=(
            "formato da letra: lrc (principal intercalada original/tradução "
            "no mesmo timestamp), ttml ou ambos (também lyrics_format no "
            "config.ini; padrão: lrc). TTML embutido vai no campo "
            "LYRICS_TTML e em arquivo é sidecar .ttml"
        ),
    )
    parser.add_argument(
        "--lyrics-location",
        dest="lyrics_location",
        choices=["embutida", "arquivo", "ambos"],
        default=argparse.SUPPRESS,
        metavar="LOCAL",
        help=(
            "local da letra: embutida (nas tags), arquivo (sidecar "
            ".lrc/.ttml ao lado do áudio) ou ambos (também "
            "lyrics_location no config.ini; padrão: embutida). Destino "
            "fora da escolha nunca apaga letra já existente"
        ),
    )


def lyrics_args(subparsers: Any, default_folder: Any = None) -> Any:
    """Define the 'lyrics' subcommand and its arguments."""
    lyrics = subparsers.add_parser(
        "lyrics",
        usage="qobuz-dl lyrics [opções] [PASTA]",
        description="Escaneia retroativamente um diretório e injeta letras ou traduções ausentes nos arquivos de áudio.",
        help="modo de injeção retroativa de letras",
    )
    lyrics.add_argument(
        "DIR",
        metavar="PASTA",
        nargs="?",
        default=None,
        help=f'O diretório local contendo os arquivos a serem escaneados (padrão: "{default_folder}")',
    )
    _add_provedor_arg(lyrics)
    _add_only_synced_lyrics_args(lyrics)
    _add_traducao_automatica_arg(lyrics)
    _add_formato_local_letra_args(lyrics)
    lyrics.add_argument(
        "--force",
        action="store_true",
        default=False,
        help="substitui letras já existentes (igual ao tidal-dl-ultra)",
    )
    lyrics.add_argument(
        "--limit",
        type=int,
        default=None,
        metavar="N",
        help="limita a N arquivos",
    )
    lyrics.add_argument(
        "--max-workers",
        "--concurrency",
        dest="max_workers",
        type=int,
        metavar="N",
        help=(
            "arquivos processados ao mesmo tempo (padrão: 3; 1 = sequencial; "
            "também lê max_workers do config.ini). O máximo efetivo é 3, "
            "porque os provedores de letra limitam requisições"
        ),
    )
    lyrics.add_argument(
        "--watch",
        dest="lyrics_watch",
        action="store_true",
        default=False,
        help=(
            "fica observando a PASTA e injeta letras nos arquivos de áudio novos "
            "que aparecerem (precisa do extra: pip install 'qobuz-dl-ultra[watch]'); "
            "é o mesmo que a flag global --watch"
        ),
    )
    # Salvaguardas iguais às do tags: simular, continuar e desfazer.
    lyrics.add_argument(
        "--dry-run",
        dest="dry_run",
        action="store_true",
        default=False,
        help=(
            "SIMULA: consulta as fontes e mostra o que seria feito em cada faixa, "
            "sem gravar letra, .lrc/.ttml nem progresso (também vale para --undo)"
        ),
    )
    skip = lyrics.add_mutually_exclusive_group()
    skip.add_argument(
        "--resume",
        dest="resume",
        action="store_true",
        default=False,
        help=(
            "continua uma execução interrompida (CTRL+C, queda de rede) e refaz "
            "as faixas adiadas ou com falha: pula as que já foram feitas"
        ),
    )
    skip.add_argument(
        "--incremental",
        dest="incremental",
        action="store_true",
        default=False,
        help=(
            "só processa arquivos novos ou alterados desde a última execução do "
            "lyrics nesta pasta (mais as adiadas ou com falha)"
        ),
    )
    lyrics.add_argument(
        "--refazer-pausas",
        dest="refazer_pausas",
        action="store_true",
        default=False,
        help=(
            "refaz as pausas ♪ ♪ ♪ das letras do Qobuz já gravadas, pela regra "
            "atual (só pausas de 3 s ou mais, com o fim do verso conhecido). "
            "Só olha arquivos cuja letra já tem o símbolo e só regrava os que "
            "mudam; não insere nem troca nenhuma outra letra. Combine com "
            "--dry-run para ver antes"
        ),
    )
    lyrics.add_argument(
        "--no-undo",
        dest="no_undo",
        action="store_true",
        default=False,
        help=(
            "não guarda o estado anterior das letras; sem isso cada execução cria "
            "um registro para desfazer (são mantidas as 5 últimas)"
        ),
    )
    undo = lyrics.add_mutually_exclusive_group()
    undo.add_argument(
        "--undo",
        dest="undo",
        nargs="?",
        const="last",
        default=None,
        metavar="ID",
        help=(
            "desfaz uma execução do lyrics (letras embutidas e .lrc/.ttml; a mais "
            "recente, ou a do ID dado; veja --undo-list) e não consulta o Qobuz"
        ),
    )
    undo.add_argument(
        "--undo-list",
        dest="undo_list",
        action="store_true",
        default=False,
        help="lista as execuções do lyrics que podem ser desfeitas",
    )
    lyrics.add_argument(
        "--undo-force",
        dest="undo_force",
        action="store_true",
        default=False,
        help="com --undo: restaura mesmo arquivos alterados depois do lyrics",
    )
    return lyrics


# ----------------------------------------------------------------------------
# Subcomando: "tags"
# ----------------------------------------------------------------------------
def tags_args(subparsers: Any, default_folder: Any = None) -> Any:
    """Define the 'tags' subcommand (retroactive metadata tag correction)."""
    tags = subparsers.add_parser(
        "tags",
        usage="qobuz-dl tags [opções] [PASTA]",
        description=(
            "Escaneia retroativamente um diretório e regrava as tags de metadados "
            "(artista, álbum, compositor, gênero, data, faixa/disco, IDs...) dos "
            "arquivos de áudio que EXISTEM no dispositivo, a partir dos metadados "
            "atuais do Qobuz. Também tenta trocar a capa embutida por uma capa "
            "em alta resolução da Apple/iTunes, mas só quando a correspondência "
            "é validada (sem certeza, a capa atual é mantida). Não busca nem "
            "apaga letras: LYRICS, LYRICS_TTML, campo de tradução e o COMMENT "
            "são preservados (letra é o comando `lyrics`). "
            "Com --calcular-replaygain, preenche localmente GAIN/PEAK ausentes ou "
            "zerados usando FFmpeg, sem substituir valores válidos. "
            "Escolha o que alterar: --tags-only (só tags), --covers-only (só capas) "
            "ou nenhuma das duas / --both (tags e capas, o padrão). Use --dry-run "
            "para simular sem gravar e --undo para desfazer a última execução."
        ),
        help="modo de correção retroativa de tags de metadados",
    )
    tags.add_argument(
        "DIR",
        metavar="PASTA",
        nargs="?",
        default=None,
        help=f'O diretório local contendo os arquivos a serem corrigidos (padrão: a pasta do config.ini, atualmente "{default_folder}")',
    )
    tags.add_argument(
        "--offline",
        action="store_true",
        default=False,
        help=(
            "não consulta o Qobuz nem a Apple: só normaliza as tags locais "
            "(sem rede e sem login; a capa não é pesquisada)"
        ),
    )
    tags.add_argument(
        "--calcular-replaygain",
        action="store_true",
        default=False,
        help=(
            "calcula com FFmpeg local apenas REPLAYGAIN_TRACK_GAIN/PEAK ausentes "
            "ou zerados (EBU R128, -18 LUFS); valores válidos do Qobuz/arquivo "
            "são preservados; também funciona com --offline"
        ),
    )
    tags.add_argument(
        "--limit",
        type=int,
        default=None,
        metavar="N",
        help="limita a N arquivos",
    )
    tags.add_argument(
        "--max-workers",
        "--concurrency",
        dest="max_workers",
        type=int,
        metavar="N",
        default=argparse.SUPPRESS,
        help=(
            "arquivos processados ao mesmo tempo (padrão: 3, ou max_workers "
            "do config.ini; máximo efetivo: 3)"
        ),
    )
    multi = tags.add_mutually_exclusive_group()
    multi.add_argument(
        "--multi-tags",
        dest="multi_value_tags",
        action="store_true",
        default=argparse.SUPPRESS,
        help="grava artistas, compositores e gêneros como tags múltiplas de verdade (sobrescreve config.ini)",
    )
    multi.add_argument(
        "--no-multi-tags",
        action="store_true",
        help='grava artistas, compositores e gêneros como texto único "A, B" (sobrescreve config.ini)',
    )
    tags.add_argument(
        "--continuous-track-numbers",
        dest="continuous_track_numbers",
        action="store_true",
        default=argparse.SUPPRESS,
        help="grava o número da faixa seguido em álbuns com vários discos (1 a 11, em vez de reiniciar em cada disco); DISCNUMBER/DISCTOTAL continuam gravados e o nome do arquivo continua por disco (ou continuous_track_numbers = true no config.ini)",
    )
    # O que alterar: só tags, só capas ou os dois (padrão).
    what = tags.add_mutually_exclusive_group()
    what.add_argument(
        "--tags-only",
        dest="tags_only",
        action="store_true",
        default=False,
        help=(
            "só regrava as tags de metadados; NÃO consulta a Apple/iTunes e a "
            "capa embutida fica como está"
        ),
    )
    what.add_argument(
        "--covers-only",
        dest="covers_only",
        action="store_true",
        default=False,
        help=(
            "só troca a capa embutida (quando a Apple/iTunes tem uma validada e "
            "de resolução maior); NÃO regrava nenhuma tag de metadados"
        ),
    )
    tags.add_argument(
        "--force-covers",
        dest="force_covers",
        action="store_true",
        default=False,
        help=(
            "troca a capa embutida SEMPRE que a Apple/iTunes devolver uma capa "
            "validada, mesmo que a atual tenha resolução igual ou maior (ou seja "
            "quadrada e a nova não). POR SUA CONTA E RISCO: se a Apple "
            "devolver uma capa de outra edição, ela será gravada. Não vale com "
            "--tags-only"
        ),
    )
    what.add_argument(
        "--both",
        dest="both",
        action="store_true",
        default=False,
        help="regrava as tags E troca a capa quando validada (é o padrão)",
    )
    tags.add_argument(
        "--dry-run",
        dest="dry_run",
        action="store_true",
        default=False,
        help=(
            "SIMULA: mostra o diff real de cada arquivo sem gravar nada na sua "
            "pasta (também vale para --undo)"
        ),
    )
    skip = tags.add_mutually_exclusive_group()
    skip.add_argument(
        "--resume",
        dest="resume",
        action="store_true",
        default=False,
        help=(
            "continua uma execução interrompida (CTRL+C, queda de rede): pula os "
            "arquivos que ela já tinha terminado"
        ),
    )
    skip.add_argument(
        "--incremental",
        dest="incremental",
        action="store_true",
        default=False,
        help=(
            "só processa arquivos novos ou alterados desde a última execução "
            "do tags nesta pasta (e neste modo)"
        ),
    )
    tags.add_argument(
        "--no-undo",
        dest="no_undo",
        action="store_true",
        default=False,
        help=(
            "não guarda os metadados originais; sem isso cada execução cria um "
            "registro para desfazer (são mantidas as 5 últimas)"
        ),
    )
    undo = tags.add_mutually_exclusive_group()
    undo.add_argument(
        "--undo",
        dest="undo",
        nargs="?",
        const="last",
        default=None,
        metavar="ID",
        help=(
            "desfaz uma execução do tags (a mais recente, ou a do ID dado; veja "
            "--undo-list) e não consulta o Qobuz"
        ),
    )
    undo.add_argument(
        "--undo-list",
        dest="undo_list",
        action="store_true",
        default=False,
        help="lista as execuções do tags que podem ser desfeitas",
    )
    tags.add_argument(
        "--suggest-names",
        dest="suggest_names",
        action="store_true",
        default=False,
        help=(
            "só lê as tags da pasta e sugere artistas com vírgula no nome (como "
            '"Tyler, The Creator") para o artists_with_comma do config.ini; '
            "não consulta o Qobuz nem grava nada"
        ),
    )
    tags.add_argument(
        "--report",
        dest="report",
        nargs="?",
        const="relatorio_biblioteca.html",
        default=None,
        metavar="ARQUIVO",
        help=(
            "só lê a pasta e gera um relatório do que está faltando (sem capa, "
            "sem ISRC, ID Qobuz inválido...): HTML, ou CSV se o nome terminar "
            "em .csv (padrão: relatorio_biblioteca.html); não consulta o Qobuz "
            "nem grava nos arquivos de música"
        ),
    )
    tags.add_argument(
        "--undo-force",
        dest="undo_force",
        action="store_true",
        default=False,
        help="com --undo: restaura mesmo arquivos alterados depois do tags",
    )
    return tags


# ----------------------------------------------------------------------------
# Subcomando: "sync-playlist" (alias: "sp")
# ----------------------------------------------------------------------------
def sync_playlist_args(subparsers: Any) -> Any:
    """Define the 'sync-playlist' subcommand and its arguments."""
    sync_pl = subparsers.add_parser(
        "sync-playlist",
        aliases=["sp"],
        usage="qobuz-dl sync-playlist [opções] <URL>",
        description="Sincroniza uma pasta local com uma playlist do Qobuz. "
        "Baixa faixas ausentes e remove faixas que não estão mais na playlist.",
        help="sincroniza uma pasta local com uma playlist do Qobuz",
    )
    sync_pl.add_argument(
        "URL",
        help="URL da playlist do Qobuz (ex. https://play.qobuz.com/playlist/12345)",
    )
    sync_pl.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="Pula o aviso de confirmação antes de deletar/baixar",
    )
    return sync_pl


# ----------------------------------------------------------------------------
# Subcomando: "import-playlist" (alias: "ip")
# ----------------------------------------------------------------------------
def import_playlist_args(subparsers: Any) -> Any:
    """Define the 'import-playlist' subcommand and its arguments."""
    ip = subparsers.add_parser(
        "import-playlist",
        aliases=["ip"],
        usage="qobuz-dl import-playlist [opções] <URL_OU_ARQUIVO>",
        description=(
            "Importa uma playlist de qualquer plataforma via link público ou arquivo "
            "exportado (TXT, CSV, JSON) e baixa/copia as faixas correspondentes do Qobuz.\n\n"
            "Fontes suportadas:\n"
            "  Link ListenBrainz: listenbrainz.org/playlist/...\n"
            "  Link Deezer      : deezer.com/playlist/... (só playlist pública)\n"
            "  Link TIDAL       : tidal.com/browse/playlist/... (OAuth somente leitura)\n"
            "  TXT : um 'Artista - Título' por linha\n"
            "  CSV : colunas 'artist,title' (Exportify/Soundiiz/TuneMyMusic)\n"
            "  JSON: Spotify (Exportify), ListenBrainz (playlist JSPF ou histórico "
            "de escutas), Last.fm e manifesto Ultra Playlist\n\n"
            "Spotify, Apple Music e YouTube não abrem por link sem login: exporte "
            "a playlist para CSV/JSON (Exportify, Soundiiz, TuneMyMusic) e importe "
            "o arquivo.\n"
        ),
        help="importa playlist por link (ListenBrainz, Deezer, TIDAL) ou arquivo",
    )
    ip.add_argument(
        "SOURCE",
        metavar="URL_OU_ARQUIVO",
        help=(
            "link de playlist pública (ListenBrainz, Deezer, TIDAL) "
            "ou arquivo exportado (.txt, .csv, .json)."
        ),
    )
    ip.add_argument(
        "--name",
        "-n",
        metavar="NOME",
        type=str,
        default=None,
        help="Nome da pasta local onde as faixas serão salvas (padrão: nome do arquivo).",
    )
    ip.add_argument(
        "--auto",
        action="store_true",
        default=False,
        help=(
            "Aceita automaticamente correspondências duvidosas "
            "(>=60%% de similaridade)."
        ),
    )
    ip.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help=(
            "consulta a origem e faz o matching, mas só mostra quantas faixas "
            "foram encontradas; não baixa nem cria playlist no Qobuz."
        ),
    )
    return ip


def export_playlist_args(subparsers: Any) -> Any:
    """Exporta metadados de playlist Qobuz para importar no TIDAL Ultra."""
    command = subparsers.add_parser(
        "export-playlist",
        usage="qobuz-dl export-playlist <URL_QOBUZ> --output <ARQUIVO.json>",
        description=(
            "Exporta os metadados de uma playlist Qobuz para o formato portátil "
            "Ultra Playlist. Não baixa áudio nem altera playlists remotas."
        ),
        help="exporta uma playlist Qobuz para importar no TIDAL Ultra",
    )
    command.add_argument("URL", help="URL de uma playlist Qobuz")
    command.add_argument(
        "--output",
        "-o",
        required=True,
        metavar="ARQUIVO",
        help="caminho do manifesto JSON de saída",
    )
    command.add_argument(
        "--force",
        action="store_true",
        help="substitui um arquivo de saída existente",
    )
    return command


def tidal_login_args(subparsers: Any) -> Any:
    """Configura OAuth PKCE TIDAL em modo somente leitura."""
    command = subparsers.add_parser(
        "tidal-login",
        usage="qobuz-dl tidal-login [--client-id ID] [--redirect-uri URI]",
        description=(
            "Autoriza leitura de playlists TIDAL com PKCE. Requer um Client ID "
            "de desenvolvedor e usa somente os escopos playlists.read e user.read."
        ),
        help="configura acesso de leitura às playlists TIDAL",
    )
    command.add_argument(
        "--client-id",
        default="",
        help="Client ID público do seu app no portal de desenvolvedores TIDAL",
    )
    command.add_argument(
        "--redirect-uri",
        default="",
        help="URI localhost cadastrada no app (padrão: http://localhost:43817/callback)",
    )
    command.add_argument(
        "--no-browser",
        action="store_true",
        help="não tenta abrir o navegador; ainda mostrará o link de autorização",
    )
    return command


def tidal_logout_args(subparsers: Any) -> Any:
    command = subparsers.add_parser(
        "tidal-logout",
        usage="qobuz-dl tidal-logout",
        help="remove as credenciais TIDAL de leitura deste perfil",
    )
    return command


# ----------------------------------------------------------------------------
# Opções de saída no terminal (-v/--verbose, --quiet, --no-color)
# ----------------------------------------------------------------------------
def add_output_args(parser: Any, suppress: bool = False) -> Any:
    """Add output control arguments (--verbose, --quiet, --no-color, --log-level) to the parser."""
    kwargs = {"default": argparse.SUPPRESS} if suppress else {}
    group = parser.add_argument_group("saída no terminal")
    group.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="mostra mensagens de diagnóstico (nível DEBUG)",
        **kwargs,
    )
    group.add_argument(
        "--quiet",
        action="store_true",
        help="mostra apenas avisos e erros, sem barra de progresso (bom para cron/scripts)",
        **kwargs,
    )
    group.add_argument(
        "--no-color",
        action="store_true",
        help="desliga as cores ANSI (respeita também a variável NO_COLOR)",
        **kwargs,
    )
    group.add_argument(
        "--ui",
        choices=["auto", "compact", "comfortable", "cartao", "compacto", "tabela"],
        default=argparse.SUPPRESS if suppress else "auto",
        help=(
            "densidade visual: auto detecta a largura; compact usa cartões para "
            "celular/iPad; comfortable privilegia detalhes "
            "(cartao|compacto|tabela, valores antigos do tidal, viram --layout)"
        ),
    )
    group.add_argument(
        "--layout",
        "--interactive-layout",
        dest="interactive_layout",
        choices=["auto", "cartao", "compacto", "tabela"],
        default=argparse.SUPPRESS if suppress else None,
        help="layout do seletor interativo (interactive_layout no config.ini)",
    )
    group.add_argument(
        "--log-level",
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        help=(
            "controle fino do logger (sobrepõe -v/--quiet). Útil pra "
            "isolar ruído de rede/retry sem ligar todo o DEBUG do programa"
        ),
        **kwargs,
    )
    return parser


def add_conexao_args(parser: Any, suppress: bool = False) -> Any:
    """Opções globais de conta e rede (--perfil, --proxy), válidas em qualquer comando.

    O `--perfil` é lido ANTES do argparse (`perfil.preparar`, chamado em `qobuz_dl/__init__.py`),
    porque decide onde ficam o config.ini e os bancos; aqui ele só existe para
    aparecer na ajuda e não ser recusado como opção desconhecida.
    """
    kwargs: dict[str, Any] = {"default": argparse.SUPPRESS if suppress else None}
    group = parser.add_argument_group("conta e rede")
    group.add_argument(
        "--perfil",
        "--profile",
        dest="perfil",
        metavar="NOME",
        help=(
            "usa outra conta: config.ini, token e bancos separados em "
            "perfis/NOME (também QOBUZ_DL_PROFILE). Sem a opção, vale o perfil padrão"
        ),
        **kwargs,
    )
    group.add_argument(
        "--proxy",
        metavar="URL",
        help=(
            "usa um proxy em todas as conexões (http://, https://, socks5://; "
            "também QOBUZ_DL_PROXY; socks5 já vem no httpx[http2,socks])"
        ),
        **kwargs,
    )
    return parser


# ----------------------------------------------------------------------------
# Opções comuns de download
# ----------------------------------------------------------------------------
class _DestinoExplicito(argparse.Action):
    """`-d` digitado marca destino_explicito (default do config não)."""

    def __call__(self, parser, namespace, values, _option_string=None):  # type: ignore[no-untyped-def]
        setattr(namespace, self.dest, values)
        namespace.destino_explicito = True


def add_common_arg(
    custom_parser: Any, default_folder: Any, default_quality: Any
) -> None:
    """Add common download arguments (quality, directory, formats, tags, etc.) to a subcommand parser."""
    custom_parser.paineis_extras = [PAINEL_CHAVES]
    custom_parser.set_defaults(destino_explicito=False)
    custom_parser.add_argument(
        "-d",
        "--directory",
        metavar="PASTA",
        action=_DestinoExplicito,
        default=default_folder,
        help=f'diretório para os downloads (padrão: "{default_folder}")',
    )
    custom_parser.add_argument(
        "--no-lrc-files",
        dest="lrc_files",
        action="store_false",
        default=argparse.SUPPRESS,
        help="não salva a letra em arquivo externo (.lrc/.ttml); vale só embutida (legado de --lyrics-location embutida)",
    )
    custom_parser.add_argument(
        "-q",
        "--quality",
        metavar="QUALIDADE",
        type=int,
        default=default_quality,
        choices=[5, 6, 7, 27],
        help=(
            '"qualidade" do áudio (5, 6, 7, 27)\n'
            f"[320, LOSSLESS, 24B<=96KHZ, 24B>96KHZ] (padrão: {default_quality})"
        ),
    )
    custom_parser.add_argument(
        "--albums-only",
        action="store_true",
        help=("não baixa singles, EPs ou lançamentos de vários artistas (VA)"),
    )
    custom_parser.add_argument(
        "--no-m3u",
        action="store_true",
        help="não cria arquivos .m3u ao baixar playlists",
    )
    custom_parser.add_argument(
        "--no-fallback",
        action="store_true",
        help="desativa o downgrade automático de qualidade (pula itens indisponíveis na qualidade definida)",
    )
    custom_parser.add_argument(
        "--no-db", action="store_true", help="ignora e não consulta o banco de dados"
    )
    custom_parser.add_argument(
        "-ff",
        "--folder-format",
        metavar="PADRÃO",
        help=(
            'padrão para formatar nomes de pastas, ex: "{album_artist} - '
            '{album_title} ({year}) {{{barcode}}}". Use "/" para criar '
            "subpastas. As chaves disponíveis estão no fim desta ajuda."
        ),
    )
    custom_parser.add_argument(
        "-fbff",
        "--fallback-folder-format",
        metavar="PADRÃO",
        help="""padrão alternativo (fallback) para pastas quando o formato principal falhar.""",
    )
    custom_parser.add_argument(
        "-tf",
        "--track-format",
        metavar="PADRÃO",
        help=(
            'padrão para formatar nomes das faixas, ex: "{track_number} - '
            '{track_title}". Não pode conter caracteres bloqueados pelo '
            "sistema operacional. As chaves disponíveis estão no fim desta ajuda."
        ),
    )
    custom_parser.add_argument(
        "-s",
        "--smart-discography",
        action="store_true",
        help="""Tenta filtrar álbuns de spam/tributos ao buscar a discografia de um artista.""",
    )
    custom_parser.add_argument(
        "--verify-download",
        dest="verify_after_download",
        action="store_true",
        default=argparse.SUPPRESS,
        help=(
            "decodifica cada faixa com ffmpeg logo após o download terminar "
            "para detectar corrupção real no áudio (e não apenas falhas nas tags)."
        ),
    )
    custom_parser.add_argument(
        "--ffmpeg-location",
        dest="ffmpeg_location",
        metavar="PASTA_OU_ARQUIVO",
        default=argparse.SUPPRESS,
        help=(
            "pasta ou arquivo do ffmpeg (estilo yt-dlp; aceita ~ e "
            "variáveis de ambiente; também vale ffmpeg_location no "
            "config.ini). Sem isso, procura no PATH (sem a pasta atual) "
            "e em $APPDIR/bin (a-Shell)"
        ),
    )
    custom_parser.add_argument(
        "--progress-json",
        dest="progress_json",
        action="store_true",
        default=argparse.SUPPRESS,
        help=(
            "progresso em JSON (uma linha por evento, com ts, p/ scripts): "
            "faixa_iniciada/faixa_concluida/faixa_falhou/faixa_pulada/resumo, "
            "o mesmo formato do tidal-dl-ultra"
        ),
    )
    custom_parser.add_argument(
        "--no-progress",
        dest="no_progress",
        action="store_true",
        default=argparse.SUPPRESS,
        help="sem barra de progresso (útil em logs/cron; o mesmo que progress_bar = false)",
    )
    custom_parser.add_argument(
        "--check-storage",
        dest="check_storage",
        action="store_true",
        default=argparse.SUPPRESS,
        help=("verifica o espaço livre antes de iniciar cada álbum (padrão)"),
    )
    custom_parser.add_argument(
        "--no-check-storage",
        dest="check_storage",
        action="store_false",
        default=argparse.SUPPRESS,
        help=("desativa a verificação automática de espaço livre antes do álbum"),
    )
    custom_parser.add_argument(
        "--limit-rate",
        dest="limit_rate",
        metavar="TAXA",
        default=argparse.SUPPRESS,
        help=(
            "limita a velocidade total de download (ex.: 500k, 2M, 1.5MiB/s; "
            "número sozinho = bytes por segundo; 0 desliga). Também "
            "limit_rate no config.ini ou QOBUZ_DL_LIMIT_RATE"
        ),
    )
    custom_parser.add_argument(
        "--delay",
        metavar="SEGUNDOS",
        type=float,
        default=0.0,
        help="Aguarda uma quantidade específica de segundos entre o download das faixas (aceita frações, ex.: 0.5).",
    )
    custom_parser.add_argument(
        "--playlist-as-albums",
        action="store_true",
        help="Baixa itens de playlist usando a estrutura de pastas do álbum de origem.",
    )
    custom_parser.add_argument(
        "--no-lyrics",
        action="store_true",
        help="desativa a busca e injeção automática de letras para esta sessão.",
    )
    custom_parser.add_argument(
        "--no-embed-lyrics",
        dest="no_embed_lyrics",
        action="store_true",
        default=argparse.SUPPRESS,
        help="não embute letras nas tags do arquivo de áudio (salva apenas em arquivo .lrc/.ttml; legado de --lyrics-location arquivo)",
    )
    _add_provedor_arg(custom_parser)
    _add_only_synced_lyrics_args(custom_parser)
    custom_parser.add_argument(
        "--lyrics-word-sync",
        dest="lyrics_word_sync",
        action="store_true",
        default=argparse.SUPPRESS,
        help=(
            "grava letras sincronizadas por palavra (LRC estendido) quando a "
            "fonte oferece (TTML de BiniLyrics, LrcRed/BetterLyrics ou LyricsPlus); "
            "a maioria dos players só lê por linha"
        ),
    )
    _add_traducao_automatica_arg(custom_parser)
    _add_formato_local_letra_args(custom_parser)
    custom_parser.add_argument(
        "--multi-tags",
        dest="multi_value_tags",
        action="store_true",
        default=argparse.SUPPRESS,
        help='grava artistas, compositores e gêneros como tags múltiplas de verdade no próprio campo (vários valores separados, sem campos plurais extras); desligado, grava texto único "A, B"',
    )
    custom_parser.add_argument(
        "--no-multi-tags",
        action="store_true",
        help="desativa temporariamente a divisão de metadados em múltiplas tags (sobrescreve config.ini)",
    )
    custom_parser.add_argument(
        "--booklet-only",
        action="store_true",
        help="baixa apenas o Encarte Digital (Digital Booklet) e os PDFs extras (pula faixas)",
    )
    custom_parser.add_argument(
        "--native-lang",
        action="store_true",
        help="não força o idioma para Inglês; obtém metadados no idioma nativo da conta",
    )
    custom_parser.add_argument(
        "--no-credits",
        action="store_true",
        help="desativa a geração do arquivo Digital Booklet.txt (Créditos e Notas do Álbum)",
    )
    custom_parser.add_argument(
        "--with-credits",
        action="store_true",
        help="força a geração do arquivo Digital Booklet.txt (sobrescreve o config.ini)",
    )

    tag_group = custom_parser.add_argument_group("opções de tags")
    tag_group.add_argument(
        "--no-album-artist-tag",
        action="store_true",
        help="não adiciona a tag do artista do álbum",
    )
    tag_group.add_argument(
        "--no-album-title-tag",
        action="store_true",
        help="não adiciona a tag de título do álbum",
    )
    tag_group.add_argument(
        "--no-track-artist-tag",
        action="store_true",
        help="não adiciona a tag do artista da faixa",
    )
    tag_group.add_argument(
        "--no-track-title-tag",
        action="store_true",
        help="não adiciona a tag de título da faixa",
    )
    tag_group.add_argument(
        "--no-release-date-tag",
        action="store_true",
        help="não adiciona a tag da data de lançamento",
    )
    tag_group.add_argument(
        "--no-media-type-tag",
        action="store_true",
        help="não adiciona a tag do tipo de mídia (media type)",
    )
    tag_group.add_argument(
        "--no-genre-tag", action="store_true", help="não adiciona a tag do gênero"
    )
    tag_group.add_argument(
        "--no-replaygain-tag",
        action="store_true",
        help="Não adiciona tags de ReplayGain nos arquivos de áudio.",
    )
    tag_group.add_argument(
        "--no-album-url-tag",
        action="store_true",
        help="Não adiciona a tag QOBUZ ALBUM URL nos arquivos de áudio.",
    )
    tag_group.add_argument(
        "--no-track-number-tag",
        action="store_true",
        help="não adiciona o número da faixa",
    )
    tag_group.add_argument(
        "--no-track-total-tag",
        action="store_true",
        help="não adiciona o total de faixas",
    )
    tag_group.add_argument(
        "--no-disc-number-tag",
        action="store_true",
        help="não adiciona o número do disco",
    )
    tag_group.add_argument(
        "--no-disc-total-tag",
        action="store_true",
        help="não adiciona o total de discos",
    )
    tag_group.add_argument(
        "--no-composer-tag",
        action="store_true",
        help="não adiciona a tag do compositor",
    )
    tag_group.add_argument(
        "--no-conductor-tag",
        action="store_true",
        help="não adiciona a tag do regente (música clássica)",
    )
    tag_group.add_argument(
        "--no-ensemble-tag",
        action="store_true",
        help="não adiciona a tag do conjunto/orquestra/coro (música clássica)",
    )
    tag_group.add_argument(
        "--no-work-tag",
        action="store_true",
        help="não adiciona a tag da obra (música clássica)",
    )
    tag_group.add_argument(
        "--no-credits-tag",
        action="store_true",
        help="não adiciona as tags de créditos (produtor, mixagem, letrista...)",
    )
    tag_group.add_argument(
        "--no-release-type-tag",
        action="store_true",
        help="não adiciona a tag RELEASETYPE (album, single, ep, compilation, live)",
    )
    tag_group.add_argument(
        "--no-link-tags",
        action="store_true",
        help=(
            "não grava os links (Qobuz e Apple Music) em tags próprias, só no "
            "COMMENT (padrão: tags QOBUZ_APP_*_URL / APPLE_MUSIC_*_URL e WXXX no MP3)"
        ),
    )
    tag_group.add_argument(
        "--no-explicit-tag",
        action="store_true",
        help="não adiciona a tag de conteúdo explícito",
    )
    tag_group.add_argument(
        "--musicbrainz",
        action="store_true",
        help=(
            "grava os IDs do MusicBrainz (faixa, álbum, artista) quando título, "
            "versão, álbum e artista conferem; adiciona cerca de 1 s por faixa"
        ),
    )
    tag_group.add_argument(
        "--no-copyright-tag",
        action="store_true",
        help="não adiciona a tag de copyright",
    )
    tag_group.add_argument(
        "--no-label-tag",
        action="store_true",
        help="não adiciona a tag da gravadora/selo",
    )
    tag_group.add_argument(
        "--no-upc-tag",
        action="store_true",
        help="não adiciona a tag do UPC/código de barras",
    )
    tag_group.add_argument(
        "--no-isrc-tag", action="store_true", help="não adiciona a tag do ISRC"
    )

    artwork_group = custom_parser.add_argument_group("opções de capa e arte")
    artwork_group.add_argument(
        "-e",
        "--embed-art",
        action="store_true",
        help="embute a capa no arquivo de áudio",
    )
    artwork_group.add_argument(
        "--og-cover",
        action="store_true",
        help="capa Apple HQ primeiro (padrão; og_cover=false no config.ini usa só a capa do Qobuz)",
    )
    artwork_group.add_argument(
        "--no-og-cover",
        dest="no_og_cover",
        action="store_true",
        default=argparse.SUPPRESS,
        help="só capa do Qobuz nesta sessão, mesmo com og_cover=true no config.ini",
    )
    artwork_group.add_argument(
        "--no-embed-art",
        dest="no_embed_art",
        action="store_true",
        default=argparse.SUPPRESS,
        help="não embute a capa nesta sessão, mesmo com embed_art=true no config.ini (cover.jpg continua)",
    )
    artwork_group.add_argument(
        "--no-cover", action="store_true", help="não baixa a arte da capa"
    )
    artwork_group.add_argument(
        "--embedded-art-size",
        choices=["50", "100", "150", "300", "600", "max", "org"],
        default=None,
        help="tamanho da arte embutida (padrão: org, ou a opção embedded_art_size do config.ini)",
    )
    artwork_group.add_argument(
        "--saved-art-size",
        choices=["50", "100", "150", "300", "600", "max", "org"],
        default=None,
        help="tamanho da capa salva no diretório (padrão: org, ou o valor do config.ini)",
    )

    multiple_disc_group = custom_parser.add_argument_group(
        "opções para múltiplos discos"
    )
    multiple_disc_group.add_argument(
        "--multiple-disc-prefix",
        default=None,
        metavar="PREFIXO",
        help="Define o prefixo para álbuns com múltiplos discos (padrão: CD, ou o valor do config.ini)",
    )
    multiple_disc_group.add_argument(
        "--multiple-disc-one-dir",
        action="store_true",
        help="armazena todos os lançamentos com discos múltiplos no mesmo diretório base",
    )
    multiple_disc_group.add_argument(
        "--continuous-track-numbers",
        dest="continuous_track_numbers",
        action="store_true",
        default=argparse.SUPPRESS,
        help="grava o número da faixa seguido em álbuns com vários discos (1 a 11, em vez de reiniciar em cada disco); DISCNUMBER/DISCTOTAL continuam gravados e o nome do arquivo continua por disco (ou continuous_track_numbers = true no config.ini)",
    )
    multiple_disc_group.add_argument(
        "--multiple-disc-track-format",
        metavar="FORMATO",
        help="formato da faixa para lançamentos com múltiplos discos",
    )

    parallel_group = custom_parser.add_argument_group("opções de download paralelo")
    _add_rede_args(parallel_group)
    parallel_group.add_argument(
        "--no-pipeline",
        dest="no_pipeline",
        action="store_true",
        default=False,
        help=(
            "desliga o pipeline de download (por padrão, com --max-workers > 1, a "
            "vaga de rede é liberada assim que o arquivo baixa e as tags, letras e "
            "verificação rodam em paralelo com os próximos downloads)"
        ),
    )
    parallel_group.add_argument(
        "--adaptive-workers",
        dest="adaptive_workers",
        action="store_true",
        default=False,
        help=(
            "ajusta o número de downloads simultâneos: corta pela metade quando "
            "há falha de rede ou bloqueio e sobe 1 a cada 4 downloads bons (nunca "
            "passa de --max-workers)"
        ),
    )

    # Eventos em JSON e hooks pós-download (--events, --on-complete, --webhook...).
    from qobuz_dl.hooks import adicionar_args as _adicionar_args_hooks

    _adicionar_args_hooks(custom_parser)

    # Modo Atalho do iOS (a-Shell "Execute Long Command"): --atalho.
    from qobuz_dl.atalho import adicionar_args as _adicionar_args_atalho

    _adicionar_args_atalho(custom_parser)


# ----------------------------------------------------------------------------
# Subcomando: "stats"
# ----------------------------------------------------------------------------
def stats_args(subparsers: Any) -> Any:
    """Define the 'stats' subcommand and its arguments."""
    stats = subparsers.add_parser(
        "stats",
        usage="qobuz-dl stats [--artistas] [--json]",
        description="Mostra estatísticas detalhadas sobre sua biblioteca.",
        help="exibe as estatísticas do banco de dados",
    )
    stats.add_argument(
        "--artistas",
        action="store_true",
        help="Mostra a lista completa de todos os artistas únicos baixados.",
    )
    stats.add_argument(
        "--json", action="store_true", default=False, help="saída em JSON"
    )
    return stats


def inspect_args(subparsers: Any) -> Any:
    """Define the 'inspect' subcommand and its arguments."""
    inspect = subparsers.add_parser(
        "inspect",
        usage="qobuz-dl inspect [opções] [ARQUIVO_OU_PASTA]",
        description=(
            "Mostra TUDO sobre uma faixa de áudio local: dados técnicos, tags "
            "organizadas por assunto, capas, letras, um diagnóstico do que falta "
            "corrigir e uma checagem heurística de autenticidade (é genuinamente "
            "lossless/hi-res ou um upsample de fonte lossy?). Sem argumento abre "
            "um navegador de arquivos; com um ARQUIVO inspeciona direto; com uma "
            "PASTA e --resumo, resume todas as faixas dela."
        ),
        help="inspeciona tags, capa, letras e autenticidade de um arquivo de áudio local",
        epilog=None,
    )
    inspect.add_argument(
        "caminho",
        nargs="?",
        default=None,
        metavar="ARQUIVO_OU_PASTA",
        # Fica None quando a pessoa não digita nada: o cli.py então usa a
        # pasta `directory` do config.ini (se configurada e existente) e, na
        # falta dela, run_inspector() detecta a pasta de música pelo
        # dispositivo (_detectar_pasta_padrao() em inspector.py).
        help=(
            "arquivo de áudio (inspeciona direto) ou pasta (onde começar a "
            "navegação; padrão: a pasta do config.ini; sem ela, detecta pelo "
            "dispositivo)"
        ),
    )
    inspect.add_argument(
        "--resumo",
        action="store_true",
        help="resume todas as faixas da pasta (formato, qualidade, capa, problemas) sem abrir o navegador",
    )
    inspect.add_argument(
        "--auditar",
        action="store_true",
        help="com PASTA: confere se o nome da pasta e o comentário de cada arquivo batem com a qualidade real do áudio (só leitura; implica --resumo)",
    )
    inspect.add_argument(
        "--json",
        action="store_true",
        help="imprime só o JSON do relatório (para scripts); com PASTA, o resumo dela",
    )
    inspect.add_argument(
        "--completo",
        action="store_true",
        help="também decodifica o áudio inteiro (integridade) e mede volume e pico com o ffmpeg",
    )
    inspect.add_argument(
        "--sem-espectro",
        dest="sem_espectro",
        action="store_true",
        help="pula a análise espectral de autenticidade (bem mais rápido, ideal no celular); sem a flag, se o numpy/ffmpeg faltar ou o numpy instalado falhar no cálculo, o painel mostra o motivo e o restante do relatório sai normalmente",
    )
    inspect.add_argument(
        "--comparar",
        action="store_true",
        help="compara o ARQUIVO com o Qobuz e mostra o que o `tags` mudaria (simulação; precisa de login)",
    )
    inspect.add_argument(
        "--abrir",
        choices=["qobuz", "album", "artista", "apple", "apple-album"],
        metavar="DESTINO",
        default=None,
        help=(
            "abre no app o link gravado no ARQUIVO: qobuz (faixa), album, artista, "
            "apple (faixa) ou apple-album; no a-Shell usa o comando `open`"
        ),
    )
    return inspect


# ----------------------------------------------------------------------------
# Subcomando: "sync-favorites" (alias: "sf")  -- portado da ideia do libsync
# ----------------------------------------------------------------------------
def retry_args(subparsers: Any, default_folder: Any = None) -> Any:
    """Define o subcomando 'retry': fila única e, sem falho, sentinela.

    `qobuz-dl retry [--atalho]` baixa de novo só o que faltou/falhou
    na fila única compartilhada (mesma do `udl retry`; `retry N` só o
    N-ésimo falho, `--simular` só lista). Sem falho na fila e sem
    --atalho/--simular, mantém o comportamento antigo: repete as
    faixas pendentes dos álbuns já baixados (.report.json) na PASTA
    dada ou na de downloads do config.ini. `retry PASTA` (não
    numérica) é sempre a sentinela."""
    retry = subparsers.add_parser(
        "retry",
        usage="qobuz-dl retry [N|PASTA] [--atalho] [--simular]",
        description=(
            "Baixa de novo só o que faltou/falhou: os itens falhos da fila "
            "única compartilhada (udl, Qobuz e Tidal), na ordem original, um "
            "por vez, delegando ao programa dono com o perfil gravado no item; "
            "as prontas são puladas, pendentes não são tocados, completou sai "
            "da fila e o que faltar de novo continua falho com o motivo. "
            "'retry N' tenta só o N-ésimo falho; '--simular' lista o que "
            "tentaria, sem baixar; '--atalho' é o Long Command do iOS (texto "
            "puro). Sem falho na fila (e sem --atalho/--simular) ou com PASTA, "
            "repete as faixas pendentes de álbuns já baixados pelo "
            ".report.json de cada álbum, como antes."
        ),
        help="baixa de novo só o que faltou/falhou na fila (sem falho: álbuns já baixados)",
    )
    retry.add_argument(
        "DIR",
        nargs="?",
        default=None,
        metavar="N|PASTA",
        help=(
            "N = só o N-ésimo falho da fila; PASTA = álbuns já baixados "
            "(sentinela); sem nada: falhos da fila, ou a pasta de downloads"
        ),
    )
    retry.add_argument(
        "--simular",
        action="store_true",
        default=False,
        help="lista os falhos que o retry tentaria, sem baixar nem mexer na fila",
    )
    from qobuz_dl.auxiliares.atalho import adicionar_args as _adicionar_args_atalho

    _adicionar_args_atalho(retry)
    return retry


def sync_favorites_args(subparsers: Any) -> Any:
    """Define the 'sync-favorites' subcommand and its arguments."""
    sf = subparsers.add_parser(
        "sync-favorites",
        aliases=["sf"],
        usage="qobuz-dl sync-favorites [opções]",
        description=(
            "Sincroniza seus álbuns favoritos do Qobuz com o catálogo local "
            "(library.db): mostra o que é novo/removido e, opcionalmente, baixa "
            "o que falta. Dica: rode `qobuz-dl scan` antes na primeira vez para "
            "marcar o que você já tem no disco."
        ),
        help="sincroniza favoritos da conta com o catálogo local",
    )
    sf.add_argument(
        "--download-new",
        action="store_true",
        default=False,
        help="baixa os álbuns favoritados desde a última sincronização",
    )
    sf.add_argument(
        "--download-missing",
        action="store_true",
        default=False,
        help="baixa TODOS os favoritos que ainda não estão completos no disco",
    )
    sf.add_argument(
        "--limit",
        metavar="N",
        type=int,
        default=None,
        help="máximo de álbuns baixados por execução",
    )
    sf.add_argument(
        "--every",
        metavar="MIN",
        type=int,
        default=None,
        help="repete a sincronização a cada MIN minutos (modo contínuo/NAS)",
    )
    sf.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="só mostra o diff (novos/removidos); não grava nem baixa",
    )
    sf.add_argument(
        "--yes",
        "-y",
        action="store_true",
        default=False,
        help="não pede confirmação antes de baixar",
    )
    sf.add_argument(
        "--no-sentinel",
        action="store_true",
        default=False,
        help="não grava o arquivo .streamrip.json nas pastas dos álbuns",
    )
    return sf


# ----------------------------------------------------------------------------
# Subcomando: "artists" -- revisão manual de artistas seguidos
# ----------------------------------------------------------------------------
def artist_review_args(subparsers: Any) -> Any:
    """Define a listagem alfabética e o sorteio de artistas para revisão."""
    artists = subparsers.add_parser(
        "artists",
        aliases=["artist-review"],
        allow_abbrev=False,
        usage=(
            "qobuz-dl artists [--modo alfabetica|sorteio] [--sem-sincronizar] "
            "[--json] [--criar-playlist-vazia --id-artista ID [--abrir-perfil]] "
            "[--sincronizar-checklist [ARQUIVO] [--espelhar] [--atualizar-seguidos]]"
        ),
        description=(
            "Sincroniza artistas seguidos e lançamentos e mostra uma tabela com "
            "checkbox. A criação da playlist pelo Atalhos é separada da conferência. "
            "Também pode espelhar a checklist exportada do Apple Notas no banco local."
        ),
        help="revisa artistas seguidos em ordem alfabética ou por sorteio",
    )
    artists.add_argument(
        "--modo",
        choices=("alfabetica", "sorteio"),
        default="alfabetica",
        help="lista todos em ordem alfabética ou sorteia um artista (padrão: alfabetica)",
    )
    artists.add_argument(
        "--sem-sincronizar",
        action="store_true",
        default=False,
        help="usa o catálogo local sem consultar favoritos e discografias no Qobuz",
    )
    artists.add_argument(
        "--json",
        action="store_true",
        help=(
            "emite os artistas como JSON (id, nome e URL), sem abrir a interface "
            "interativa nem consultar as discografias"
        ),
    )
    artists.add_argument(
        "--sincronizar-checklist",
        nargs="?",
        const=True,
        default=False,
        metavar="ARQUIVO",
        help=(
            "traz para o banco o que está marcado na checklist do Apple Notas; sem "
            "ARQUIVO usa tracklist-artists.txt junto ao config.ini. Só marca por "
            "padrão e não exige login"
        ),
    )
    artists.add_argument(
        "--espelhar",
        action="store_true",
        default=False,
        help=(
            "com --sincronizar-checklist: a Nota manda; reabre quem está conferido "
            "no banco mas desmarcado na Nota"
        ),
    )
    artists.add_argument(
        "--atualizar-seguidos",
        action="store_true",
        default=False,
        help=(
            "com --sincronizar-checklist: antes, atualiza a lista de seguidos pela "
            "API (exige login)"
        ),
    )
    artists.add_argument(
        "--criar-playlist-vazia",
        action="store_true",
        help=(
            "cria uma playlist privada e vazia com o nome do artista em maiúsculas; "
            "requer --id-artista"
        ),
    )
    artists.add_argument(
        "--id-artista",
        metavar="ID",
        help="ID Qobuz do artista para --criar-playlist-vazia",
    )
    artists.add_argument(
        "--abrir-perfil",
        action="store_true",
        help="abre o perfil do artista depois de criar a playlist vazia",
    )
    return artists


# ----------------------------------------------------------------------------
# Subcomando: "scan"  -- casa pastas do disco com o catálogo (ideia do libsync)
# ----------------------------------------------------------------------------
def scan_args(subparsers: Any) -> Any:
    """Define the 'scan' subcommand and its arguments."""
    scan = subparsers.add_parser(
        "scan",
        aliases=["library-scan"],
        usage="qobuz-dl scan [opções] [PASTA]",
        description=(
            "Varre uma pasta de música e casa cada álbum com o catálogo local "
            "(por tag QOBUZALBUMID, UPC, nome e fuzzy), marcando como baixado o "
            "que for certo e perguntando sobre os duvidosos. Funciona offline."
        ),
        help="reconcilia sua pasta de música com o catálogo de favoritos",
    )
    scan.add_argument(
        "DIR",
        metavar="PASTA",
        nargs="?",
        default=None,
        help="pasta a varrer (padrão: diretório de downloads)",
    )
    scan.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="classifica e reporta sem gravar nada",
    )
    scan.add_argument(
        "--no-sentinel",
        action="store_true",
        default=False,
        help="não grava .streamrip.json (use em montagens somente-leitura)",
    )
    scan.add_argument(
        "--no-adopt",
        action="store_true",
        default=False,
        help="não adiciona ao catálogo pastas com tag de ID que não estão nos favoritos",
    )
    scan.add_argument(
        "--no-review",
        action="store_true",
        default=False,
        help="não pergunta sobre os casos duvidosos",
    )
    scan.add_argument(
        "--rescan",
        action="store_true",
        default=False,
        help="reexamina também pastas que já têm sentinela",
    )
    scan.add_argument(
        "--max-depth",
        type=int,
        default=4,
        metavar="N",
        help="profundidade máxima de pastas (padrão: 4)",
    )
    scan.add_argument(
        "--fuzzy-threshold",
        type=float,
        default=0.85,
        metavar="0-1",
        help="similaridade mínima para sugerir um candidato (padrão: 0.85)",
    )
    scan.add_argument(
        "--json",
        metavar="ARQUIVO",
        default=None,
        help="salva o relatório completo em JSON",
    )
    return scan


# ----------------------------------------------------------------------------
# Subcomando: "library" (alias: "lib")
# ----------------------------------------------------------------------------
LIBRARY_ACTIONS = [
    "status",
    "missing",
    "list",
    "history",
    "review",
    "reconcile",
    "reset-stuck",
    "unmark",
    "exportar-favoritos",
]


def library_args(subparsers: Any) -> Any:
    """Define the 'library' subcommand and its arguments."""
    lib = subparsers.add_parser(
        "library",
        aliases=["lib"],
        usage="qobuz-dl library [ação] [opções]",
        description=(
            "Consulta e mantém o catálogo local. Ações: status (padrão), missing "
            "(favoritos não baixados), list, history (sincronizações), review "
            "(auditoria local, só leitura), reconcile "
            "(sentinelas do disco ⇄ catálogo), reset-stuck, unmark <ID>."
        ),
        help="status e manutenção do catálogo local (library.db)",
    )
    lib.add_argument(
        "action",
        nargs="?",
        default="status",
        choices=LIBRARY_ACTIONS,
        metavar="ação",
        help="uma de: " + ", ".join(LIBRARY_ACTIONS),
    )
    lib.add_argument(
        "TARGET",
        metavar="ALVO",
        nargs="?",
        default=None,
        help="pasta (reconcile) ou ID do álbum (unmark)",
    )
    lib.add_argument(
        "--limit", type=int, default=None, metavar="N", help="limita a listagem"
    )
    lib.add_argument(
        "--fix",
        action="store_true",
        default=False,
        help="reconcile: devolve a not_downloaded o que sumiu do disco",
    )
    lib.add_argument(
        "--dry-run", action="store_true", default=False, help="reconcile: só reporta"
    )
    lib.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="saída em JSON (inclui o relatório completo em review)",
    )
    lib.add_argument(
        "--report",
        dest="report",
        nargs="?",
        const="relatorio_biblioteca.html",
        default=None,
        metavar="ARQUIVO",
        help="com review, grava HTML/CSV sem sobrescrever um arquivo existente",
    )
    lib.add_argument(
        "--duplicates",
        action="store_true",
        default=False,
        help="com review, calcula duplicatas locais (pode demorar em bibliotecas grandes)",
    )
    lib.add_argument(
        "--catalog",
        action="store_true",
        default=False,
        help="com review, compara sentinelas com o catálogo local sem gravar alterações",
    )
    return lib


# ----------------------------------------------------------------------------
# Subcomando: "organize" (alias: "rename")
# ----------------------------------------------------------------------------
def organize_args(subparsers: Any) -> Any:
    """Define a reorganização local de arquivos já baixados."""
    organize = subparsers.add_parser(
        "organize",
        aliases=["rename"],
        usage="qobuz-dl organize [opções] [PASTA]",
        description=(
            "Reaplica os formatos de pasta e faixa aos arquivos locais, sem "
            "consultar o Qobuz nem alterar áudio ou tags. Use --dry-run para "
            "uma prévia somente leitura e --show-files para ver cada caminho. "
            "Destinos já existentes não são sobrescritos. A pasta Playlist é "
            "preservada por padrão; --include-playlists a inclui. "
            "Relacionados da faixa (mesmo nome: .lrc/.txt/.missing.txt/"
            ".cue/.log/.nfo e capa da faixa) acompanham renomeados; "
            "relacionados conhecidos do álbum (capa, sentinela, report, "
            "booklet, tracklist) acompanham quando a pasta inteira muda. "
            "Desconhecido e lixo de sistema (.DS_Store, Thumbs.db, .part) "
            "ficam no lugar, com aviso, mantendo a pasta. Pasta esvaziada "
            "pela execução é removida (nunca a raiz nem link simbólico); "
            "--dry-run lista as que sumiriam e as mantidas com o motivo. "
            "O journal permite --undo (recria a origem e limpa o destino "
            "vazio), mas não é backup dos arquivos: faça uma cópia "
            "independente antes da execução real."
        ),
        help="reaplica os formatos na biblioteca local (com prévia e undo)",
    )
    organize.add_argument(
        "DIR",
        metavar="PASTA",
        nargs="?",
        default=None,
        help="biblioteca a reorganizar (padrão: directory do config.ini)",
    )
    organize.add_argument(
        "-ff",
        "--folder-format",
        dest="folder_format",
        default=None,
        metavar="FORMATO",
        help="formato de pasta a aplicar (padrão: folder_format do config.ini)",
    )
    organize.add_argument(
        "-tf",
        "--track-format",
        dest="track_format",
        default=None,
        metavar="FORMATO",
        help="formato de faixa a aplicar (padrão: track_format do config.ini)",
    )
    organize.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="prévia somente leitura; não move arquivos nem cria journal",
    )
    organize.add_argument(
        "--show-files",
        action="store_true",
        default=False,
        help="com --dry-run, lista cada arquivo e os caminhos relativos",
    )
    organize.add_argument(
        "--include-playlists",
        action="store_true",
        default=False,
        help="inclui a pasta Playlist (por padrão, ela é preservada)",
    )
    organize.add_argument(
        "--no-undo",
        action="store_true",
        default=False,
        help="não registra movimentos para --undo (não recomendado)",
    )
    undo = organize.add_mutually_exclusive_group()
    undo.add_argument(
        "--undo",
        nargs="?",
        const="last",
        metavar="ID",
        default=None,
        help="restaura a última execução ou a execução informada no journal",
    )
    undo.add_argument(
        "--undo-list",
        dest="undo_list",
        action="store_true",
        default=False,
        help="lista as execuções registradas disponíveis para desfazer",
    )
    return organize


# ----------------------------------------------------------------------------
# Subcomando: "doctor" (alias: "check")  -- diagnóstico (ideia do libsync)
# ----------------------------------------------------------------------------
def doctor_args(subparsers: Any) -> Any:
    """Define the 'doctor' subcommand and its arguments."""
    doc = subparsers.add_parser(
        "doctor",
        aliases=["check"],
        usage="qobuz-dl doctor [--fix] [--dry-run] [--json]",
        description=(
            "Diagnostica ambiente, config, keyring, bancos e sentinelas, sem "
            "rede e sem nunca mostrar segredos. Somente leitura, a não ser com "
            "--fix, que corrige só o seguro: chmod 600 no config.ini, criar a "
            "pasta de downloads que falta e forçar a limpeza da lixeira "
            "(.Trash do a-Shell/iOS). Sem --fix, a limpeza automática da "
            "lixeira roda com throttle (1x/24 h); --dry-run nunca apaga e "
            "só reporta o que liberaria."
        ),
        help="verifica a saúde da instalação e da biblioteca",
    )
    doc.add_argument(
        "--fix",
        action="store_true",
        default=False,
        help="corrige o que é seguro (permissão do config, pasta de downloads, lixeira)",
    )
    doc.add_argument(
        "--dry-run",
        dest="dry_run",
        action="store_true",
        default=False,
        help="nunca apaga: só reporta o que a limpeza da lixeira liberaria",
    )
    doc.add_argument("--json", action="store_true", default=False, help="saída em JSON")
    return doc


# ----------------------------------------------------------------------------
# Subcomando: "config"  -- ver e editar o config.ini sem abrir um editor
# ----------------------------------------------------------------------------
def config_args(subparsers: Any) -> Any:
    """Define the 'config' subcommand (show, path, get, set, reset)."""
    cfg = subparsers.add_parser(
        "config",
        aliases=["cfg"],
        usage="qobuz-dl config [show|path|get|set|reset|completar|perfis|preferencias|backup] [CHAVE] [VALOR]",
        description=(
            "Mostra e altera o config.ini sem abrir um editor. 'show' (padrão) "
            "lista as opções com as credenciais ocultas; 'path' imprime só o "
            "caminho do arquivo; 'get CHAVE' lê uma opção; 'set CHAVE VALOR' "
            "altera uma opção existente preservando os comentários do arquivo "
            "(--nova cria a opção); 'reset' recria o arquivo com todas as opções; "
            "'completar' acrescenta ao arquivo atual as opções que faltam (com o "
            "padrão do programa), sem alterar as que já existem. Credenciais não "
            "são alteradas aqui: use 'qobuz-dl auth -l'. 'perfis' lista os perfis "
            "de conta (veja --perfil); 'preferencias' abre escolhas guiadas por "
            "categoria para os ajustes mais usados."
        ),
        help="mostra e altera o config.ini (show, path, get, set, reset, completar, perfis, preferencias, backup)",
    )
    cfg.add_argument(
        "action",
        nargs="?",
        default="show",
        choices=[
            "show",
            "path",
            "get",
            "set",
            "reset",
            "completar",
            "perfis",
            "preferencias",
            "backup",
        ],
        help="o que fazer (padrão: show)",
    )
    cfg.add_argument("key", nargs="?", default=None, metavar="CHAVE", help="opção")
    cfg.add_argument(
        "value", nargs="?", default=None, metavar="VALOR", help="novo valor (set)"
    )
    cfg.add_argument(
        "--nova",
        action="store_true",
        default=False,
        help="com 'set': cria a opção se ela ainda não existir",
    )
    cfg.add_argument(
        "-y",
        "--yes",
        dest="yes",
        action="store_true",
        default=False,
        help="com 'reset': não pede confirmação",
    )
    cfg.add_argument("--json", action="store_true", default=False, help="saída em JSON")
    return cfg


# ----------------------------------------------------------------------------
# Subcomando: "duplicates"  -- faixas repetidas (lista, move, desfaz)
# ----------------------------------------------------------------------------
def duplicates_args(subparsers: Any) -> Any:
    """Define the 'duplicates' subcommand."""
    dup = subparsers.add_parser(
        "duplicates",
        aliases=["dups"],
        usage=(
            "qobuz-dl duplicates [PASTA] [--por-isrc] "
            "[--mover | --desfazer | --historico | --versoes] [--json]"
        ),
        description=(
            "Acha faixas repetidas (MD5 do áudio FLAC, ID/ISRC ou metadados) e "
            "diz qual cópia ficaria: FLAC antes de outros formatos, depois o "
            "maior arquivo. Por padrão só lista. Com --mover, as sobras vão para "
            "PASTA/_duplicatas (nada é apagado); --desfazer devolve tudo. "
            "--por-isrc também junta a mesma gravação em lançamentos diferentes; "
            "--versoes só informa a mesma música em versões diferentes."
        ),
        help="acha faixas repetidas e tira as sobras do caminho (sem apagar)",
    )
    dup.add_argument(
        "DIR",
        metavar="PASTA",
        nargs="?",
        default=None,
        help="biblioteca a verificar (padrão: directory do config.ini)",
    )
    grupo = dup.add_mutually_exclusive_group()
    grupo.add_argument(
        "--mover",
        action="store_true",
        default=False,
        help="move as cópias a mais para PASTA/_duplicatas",
    )
    grupo.add_argument(
        "--desfazer",
        action="store_true",
        default=False,
        help="devolve ao lugar o que o último --mover tirou",
    )
    grupo.add_argument(
        "--historico",
        action="store_true",
        default=False,
        help="lista as faixas baixadas mais de uma vez (do histórico de downloads)",
    )
    grupo.add_argument(
        "--versoes",
        action="store_true",
        default=False,
        help=(
            "só informa a mesma música em versões diferentes (remaster, ao vivo, "
            "deluxe...), mesmo artista e título-base com ISRC diferente; nunca move"
        ),
    )
    dup.add_argument(
        "--por-isrc",
        dest="por_isrc",
        action="store_true",
        default=False,
        help=(
            "também agrupa arquivos com o mesmo ISRC (a mesma gravação em "
            "lançamentos diferentes, que o MD5 do áudio não pega)"
        ),
    )
    dup.add_argument("--json", action="store_true", default=False, help="saída em JSON")
    return dup


# ----------------------------------------------------------------------------
# Subcomando: "cleanup"  -- temporários abandonados e pastas vazias
# ----------------------------------------------------------------------------
def cleanup_args(subparsers: Any) -> Any:
    """Define the 'cleanup' subcommand."""
    clean = subparsers.add_parser(
        "cleanup",
        aliases=["clean"],
        usage="qobuz-dl cleanup [PASTA] [--apagar] [--idade HORAS] [--force]",
        description=(
            "Remove temporários de download abandonados (.part e similares, "
            "parados há mais de 24 h) e pastas que ficaram vazias. Por padrão "
            "só mostra o que seria removido; --apagar remove de verdade e "
            "força a limpeza da lixeira (.Trash do a-Shell/iOS). --force "
            "sozinho nunca apaga. Nunca toca em áudio, capas, letras ou "
            "relatórios."
        ),
        help="limpa temporários abandonados e pastas vazias (simula por padrão)",
    )
    clean.add_argument(
        "DIR",
        metavar="PASTA",
        nargs="?",
        default=None,
        help="biblioteca a limpar (padrão: directory do config.ini)",
    )
    clean.add_argument(
        "--apagar",
        action="store_true",
        default=False,
        help="remove de verdade (sem isto, só simula)",
    )
    clean.add_argument(
        "--force",
        action="store_true",
        default=False,
        help="só vale com --apagar (força a lixeira); sozinho nunca apaga",
    )
    clean.add_argument(
        "--idade",
        type=float,
        default=None,
        metavar="HORAS",
        help="idade mínima dos temporários, em horas (padrão: 24)",
    )
    return clean


# ----------------------------------------------------------------------------
# Subcomando: "fila"  -- fila de links (a mesma do Atalho do iOS)
# ----------------------------------------------------------------------------
def fila_args(subparsers: Any) -> Any:
    """Define the 'fila' subcommand."""
    fl = subparsers.add_parser(
        "fila",
        usage="qobuz-dl fila [adicionar|listar|nome|repetir|retry|limpar|baixar|remover] [LINK ...]",
        description=(
            "Fila única compartilhada (Qobuz + Tidal, a mesma do tidal-dl e "
            "do udl) do modo Atalho do iOS, usada também direto no terminal. "
            "'adicionar LINK...' coloca links dos dois serviços na fila; "
            "'listar' (padrão) mostra o que espera, baixa e falhou; 'nome "
            "LINK...' mostra artista e título; 'repetir' devolve à fila os que "
            "falharam; 'retry [N] [--atalho] [--simular]' baixa de novo só o "
            "que faltou/falhou (o mesmo que qobuz-dl retry); 'limpar "
            "[tudo|pendentes|falhos]' apaga links; 'remover "
            "POSIÇÃO|LINK' tira um item; 'baixar' esvazia a fila na ordem "
            "global, um link por vez (Qobuz nativo, Tidal delegado ao dono), "
            "com a saída normal do terminal (o mesmo que dl @fila; links dados "
            "depois de 'baixar' vão primeiro). Só 'baixar'/'retry' entram na "
            "conta (e só p/ item nativo); as demais ações não pedem login. "
            "Com --perfil NOME o perfil fica "
            "gravado no item (a fila é uma só p/ todos os perfis). "
            "No 'adicionar', flags de download depois do link (ex.: -q 27) "
            "ficam guardadas no item p/ o dono baixar com elas, e "
            "'--simular' mostra o que entraria sem gravar nem consultar o "
            "nome; o atalho 'qobuz-dl adicionar LINK...' faz exatamente o "
            "mesmo que 'fila adicionar'. "
            "O 'baixar' usa as opções do config.ini e aceita as de rede "
            "(--max-workers, --segment-workers, --download-parts); para qualidade, "
            "pasta e outras opções de download da rodada, use: qobuz-dl dl [opções] @fila."
        ),
        help="fila única (Qobuz + Tidal) do Atalho: adicionar, listar, repetir, retry, limpar, baixar e remover",
    )
    fl.add_argument(
        "action",
        nargs="?",
        default="listar",
        choices=[
            "adicionar",
            "add",
            "listar",
            "nome",
            "repetir",
            "retry",
            "limpar",
            "baixar",
            "remover",
        ],
        help="o que fazer (padrão: listar)",
    )
    fl.add_argument(
        "items",
        nargs="*",
        metavar="LINK",
        help="links do Qobuz/Tidal (adicionar, nome, baixar), o que limpar (tudo, pendentes ou falhos), posição/link p/ remover ou o N do retry",
    )
    _add_rede_args(fl.add_argument_group("opções de rede (valem só para 'baixar')"))
    fl.add_argument(
        "--simular",
        action="store_true",
        default=False,
        help="com 'adicionar': mostra o que entraria, sem gravar nem consultar o nome; com 'retry': lista o que tentaria, sem baixar nem mexer na fila",
    )
    from qobuz_dl.auxiliares.atalho import adicionar_args as _adicionar_args_atalho

    _adicionar_args_atalho(fl)
    return fl


def adicionar_args(subparsers: Any) -> Any:
    """Define o subcomando top-level 'adicionar' (= 'fila adicionar')."""
    ad = subparsers.add_parser(
        "adicionar",
        aliases=["add"],
        usage="qobuz-dl adicionar LINK [LINK ...] [--simular] [flags de download]",
        description=(
            "Atalho p/ 'qobuz-dl fila adicionar': coloca links do Qobuz ou "
            "do Tidal na fila única compartilhada (a mesma do tidal-dl e do "
            "udl), sem pedir login, e confirma em texto puro com o nome "
            "('[ QOBUZ · ÁLBUM ] Artista — Título'; sem nome, o id e o "
            "motivo curto). Com --perfil NOME o perfil fica gravado no "
            "item. Flags de download depois do link (ex.: -q 27) ficam "
            "guardadas no item p/ o programa dono baixar com elas. "
            "'--simular' mostra o que entraria, sem gravar nem consultar "
            "o nome. Para baixar a fila: qobuz-dl fila baixar (ou dl @fila)."
        ),
        help="atalho p/ fila adicionar: coloca links do Qobuz/Tidal na fila única e confirma com o nome",
    )
    ad.add_argument(
        "items",
        nargs="*",
        metavar="LINK",
        help="links do Qobuz/Tidal p/ a fila única",
    )
    _add_rede_args(ad.add_argument_group("opções de rede"))
    ad.add_argument(
        "--simular",
        action="store_true",
        default=False,
        help="mostra o que entraria, sem gravar nem consultar o nome",
    )
    from qobuz_dl.auxiliares.atalho import adicionar_args as _adicionar_args_atalho

    _adicionar_args_atalho(ad)
    return ad


# ----------------------------------------------------------------------------
# Subcomando: "update"  -- confere o PyPI e atualiza o programa
# ----------------------------------------------------------------------------
def update_args(subparsers: Any) -> Any:
    """Define the 'update' subcommand."""
    up = subparsers.add_parser(
        "update",
        aliases=["upgrade"],
        usage="qobuz-dl update [--check] [-y] [--json]",
        description=(
            "Confere no PyPI se há uma versão mais nova do qobuz-dl-ultra e, "
            "havendo, mostra (ou roda, depois de perguntar) o comando certo para "
            "o seu jeito de instalação: pip, pipx, código-fonte, Docker ou a-Shell. "
            "Com --check só confere (código de saída 10 se há versão nova)."
        ),
        help="confere o PyPI e atualiza o programa (pip, pipx, Docker, a-Shell)",
    )
    up.add_argument(
        "--check",
        action="store_true",
        default=False,
        help="só confere: código de saída 0 se está em dia, 10 se há versão nova",
    )
    up.add_argument(
        "-y",
        "--yes",
        dest="yes",
        action="store_true",
        default=False,
        help="não pergunta antes de rodar a atualização",
    )
    up.add_argument("--json", action="store_true", default=False, help="saída em JSON")
    return up


# ----------------------------------------------------------------------------
# Subcomando: "completion"  -- autocompletar do shell
# ----------------------------------------------------------------------------
def hooks_args(subparsers: Any) -> Any:
    """Define o subcomando 'hooks' (exemplos por shell)."""
    hooks = subparsers.add_parser(
        "hooks",
        usage="qobuz-dl hooks exemplos",
        description=(
            "Mostra exemplos de hook (--on-complete/--on-finish) para "
            "PowerShell, CMD, bash/zsh e Termux. Os dados do download vão "
            "por variáveis QOBUZ_DL_*, nunca interpolados no comando."
        ),
        help="exemplos de hooks por shell (PowerShell, CMD, bash, Termux)",
    )
    hooks.add_argument(
        "action",
        nargs="?",
        default="exemplos",
        choices=["exemplos"],
        help="o que mostrar (padrão: exemplos)",
    )
    return hooks


def completion_args(subparsers: Any) -> Any:
    """Define the 'completion' subcommand."""
    comp = subparsers.add_parser(
        "completion",
        usage="qobuz-dl completion bash|zsh|fish|powershell",
        description=(
            "Imprime o script de autocompletar do shell (Tab completa comandos, "
            "opções e valores fechados), gerado do próprio programa. Bash/zsh: "
            'eval "$(qobuz-dl completion bash)" no ~/.bashrc (ou zsh no ~/.zshrc). '
            "Fish: qobuz-dl completion fish | source."
        ),
        help="gera o autocompletar do shell (bash, zsh, fish, powershell)",
    )
    comp.add_argument(
        "shell",
        choices=["bash", "zsh", "fish", "powershell", "pwsh"],
        metavar="SHELL",
        help="bash, zsh, fish ou powershell (pwsh)",
    )
    return comp


# ----------------------------------------------------------------------------
# Subcomandos "sync-db" e "watch": o mesmo que as flags --sync-db e --watch
# ----------------------------------------------------------------------------
def sync_db_args(subparsers: Any) -> Any:
    """Define 'sync-db' (equivale à flag legada --sync-db)."""
    sd = subparsers.add_parser(
        "sync-db",
        usage="qobuz-dl sync-db [PASTA]",
        description=(
            "Varre uma pasta local e restaura no banco de downloads os IDs do "
            "Qobuz que estiverem faltando. Equivale a --sync-db [PASTA]."
        ),
        help="restaura no banco os IDs das faixas que já estão na pasta",
    )
    sd.add_argument(
        "DIR",
        metavar="PASTA",
        nargs="?",
        default=None,
        help="pasta a varrer (padrão: a do config.ini)",
    )
    return sd


def watch_args(subparsers: Any) -> Any:
    """Define 'watch' (equivale à flag legada --watch)."""
    wt = subparsers.add_parser(
        "watch",
        usage="qobuz-dl watch [PASTA]",
        description=(
            "Observa a pasta e injeta letras automaticamente quando aparecem "
            "arquivos novos. Equivale a --watch [PASTA]. Precisa do extra "
            "'watch'."
        ),
        help="observa a pasta e injeta letras em arquivos novos",
    )
    wt.add_argument(
        "DIR",
        metavar="PASTA",
        nargs="?",
        default=None,
        help="pasta a observar (padrão: a do config.ini)",
    )
    _add_only_synced_lyrics_args(wt)
    _add_traducao_automatica_arg(wt)
    return wt


# ----------------------------------------------------------------------------
# Montagem do parser principal
# ----------------------------------------------------------------------------
def qobuz_dl_args(
    default_quality: int | str = 27,
    default_limit: int | str = 500,
    default_folder: Any = None,
) -> argparse.ArgumentParser:
    """Build and return the main ArgumentParser with all subcommands and global flags."""
    if default_folder is None:
        default_folder = _default_download_folder()

    parser = ColoredArgumentParser(
        prog="qobuz-dl",
        usage="qobuz-dl <comando> [opções]",
        description=(
            "O baixador definitivo de músicas do Qobuz.\nVeja exemplos de uso "
            "em https://github.com/kaduvercosa/qobuz-dl-ultra"
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"qobuz-dl-ultra {__version__}",
        help="mostra a versão e sai",
    )
    parser.add_argument(
        "-r",
        "--reset",
        action="store_true",
        help="cria/reseta o arquivo de configuração",
    )
    parser.add_argument(
        "-p",
        "--purge",
        action="store_true",
        help="apaga o banco de dados de IDs baixados",
    )
    parser.add_argument(
        "--sync-db",
        metavar="PASTA",
        nargs="?",
        const="DEFAULT",
        help="escaneia um diretório local para restaurar IDs ausentes do Qobuz no banco de dados",
    )
    parser.add_argument(
        "--find-duplicates",
        metavar="PASTA",
        nargs="?",
        const="DEFAULT",
        help=(
            "escaneia o diretório local em busca de faixas duplicadas por impressão digital de áudio "
            "(Chromaprint/AcoustID), não apenas tags"
        ),
    )
    parser.add_argument(
        "--watch",
        metavar="PASTA",
        nargs="?",
        const="DEFAULT",
        help=(
            "observa o diretório local e executa a retro-marcação (injeção de letras) automaticamente "
            "sempre que novos arquivos de áudio aparecerem"
        ),
    )
    parser.add_argument(
        "-sc", "--show-config", action="store_true", help="mostra a configuração atual"
    )

    add_output_args(parser)
    add_conexao_args(parser)

    subparsers = parser.add_subparsers(
        title="comandos",
        description="rode qobuz-dl <comando> --help para mais opções e detalhes\n(ex. qobuz-dl search --help)",
        dest="command",
        parser_class=ColoredArgumentParser,
    )

    interactive = fun_args(subparsers, default_limit)
    download = dl_args(subparsers)
    import_playlist = import_playlist_args(subparsers)
    export_playlist = export_playlist_args(subparsers)
    tidal_login = tidal_login_args(subparsers)
    tidal_logout = tidal_logout_args(subparsers)
    lucky = lucky_args(subparsers)
    lyrics_cmd = lyrics_args(subparsers, default_folder=default_folder)
    tags_cmd = tags_args(subparsers, default_folder=default_folder)
    sync_pl_cmd = sync_playlist_args(subparsers)
    stats = stats_args(subparsers)
    inspect_cmd = inspect_args(subparsers)
    auth_cmd = auth_args(subparsers)
    logout_cmd = logout_args(subparsers)
    retry_cmd = retry_args(subparsers, default_folder=default_folder)
    sync_fav_cmd = sync_favorites_args(subparsers)
    artists_cmd = artist_review_args(subparsers)
    scan_cmd = scan_args(subparsers)
    library_cmd = library_args(subparsers)
    organize_cmd = organize_args(subparsers)
    doctor_cmd = doctor_args(subparsers)
    config_cmd = config_args(subparsers)
    duplicates_cmd = duplicates_args(subparsers)
    cleanup_cmd = cleanup_args(subparsers)
    fila_cmd = fila_args(subparsers)
    adicionar_cmd = adicionar_args(subparsers)
    sync_db_cmd = sync_db_args(subparsers)
    watch_cmd = watch_args(subparsers)
    update_cmd = update_args(subparsers)
    completion_cmd = completion_args(subparsers)
    hooks_cmd = hooks_args(subparsers)

    for subparser in (interactive, download, lucky, sync_pl_cmd, sync_fav_cmd):
        add_common_arg(subparser, default_folder, default_quality)

    for subparser in (
        interactive,
        download,
        import_playlist,
        export_playlist,
        tidal_login,
        tidal_logout,
        lucky,
        lyrics_cmd,
        tags_cmd,
        sync_pl_cmd,
        stats,
        inspect_cmd,
        auth_cmd,
        logout_cmd,
        retry_cmd,
        sync_fav_cmd,
        artists_cmd,
        scan_cmd,
        library_cmd,
        organize_cmd,
        doctor_cmd,
        config_cmd,
        duplicates_cmd,
        cleanup_cmd,
        fila_cmd,
        adicionar_cmd,
        sync_db_cmd,
        watch_cmd,
        update_cmd,
        completion_cmd,
        hooks_cmd,
    ):
        add_output_args(subparser, suppress=True)
        add_conexao_args(subparser, suppress=True)

    return parser
