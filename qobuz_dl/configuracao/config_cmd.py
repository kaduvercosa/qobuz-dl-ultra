# ==============================================================================
# config_cmd.py
# ------------------------------------------------------------------------------
# Comando `qobuz-dl config [ação]`: consulta e edita o config.ini sem abrir um
# editor. Reúne o que antes eram flags soltas (`-sc/--show-config`, `-r/--reset`).
#
#   show   (padrão) mostra caminhos e opções, com as credenciais ocultas
#   path   imprime só o caminho do config.ini (bom para scripts)
#   get    CHAVE        imprime o valor de uma opção
#   set    CHAVE VALOR  altera uma opção existente (ou cria, com --nova)
#   reset  recria o arquivo (feito em cli.py, que tem o assistente de login)
#   completar  acrescenta as opções que faltam (com o padrão), sem mexer nas que já existem
#
# A edição é feita LINHA A LINHA (base: ultra_core.configuracao), não com
# `configparser.write`, para não perder os comentários do arquivo. Chaves
# canônicas leem as antigas migradas; a tabela é config_padroes.TABELA. Credenciais (e-mail, senha, tokens, secrets) nunca
# são impressas nem aceitas em `set`: use `qobuz-dl auth -l`.
#
# ONDE PROCURAR quando precisar mexer em algo:
#   - formato da tela                   -> `_mostrar`
#   - regras de validação do `set`      -> `validar_valor`
#   - edição preservando comentários    -> `definir_chave`
#   - opções que faltam no arquivo      -> `_completar` (tabela: config_padroes.py)
# ==============================================================================

from __future__ import annotations

import configparser
import os
import re
from typing import Any, Container, Optional

from ultra_core.configuracao import (
    ErroConfig,
    definir_no_texto,
    gravar_texto,
)
from ultra_core.configuracao import (
    completar as _completar_nucleo,
)
from ultra_core.configuracao import (
    dados_visiveis as _dados_visiveis_nucleo,
)
from ultra_core.configuracao import (
    ler_config as _ler_config_nucleo,
)
from ultra_core.configuracao import (
    secao_padrao as _secao_padrao_nucleo,
)
from ultra_core.configuracao import (
    validar_valor as _validar_tabela,
)

from qobuz_dl import perfil, ui
from qobuz_dl.config_padroes import CONFIG_PADROES, EXTRAS_QOBUZ, TABELA, valor_texto
from qobuz_dl.constants import DEFAULT_FOLDER, DEFAULT_TRACK
from qobuz_dl.ui.color import normalizar_accent

ACOES = (
    "show",
    "path",
    "get",
    "set",
    "reset",
    "completar",
    "perfis",
    "preferencias",
    "backup",
)
OCULTO = "<redacted>"

# Opções com lista fechada de valores. Além de validar o `set`, elas são criadas
# sozinhas quando o config.ini ainda não as tem (arquivos antigos): o usuário não
# precisa saber do `--nova`.
OPCOES_COM_LISTA: dict[str, tuple[str, ...]] = {
    # Só sincronizada é regra absoluta: false não é valor aceito
    # (config antigo com false é ignorado na leitura efetiva).
    "only_synced_lyrics": ("true",),
    "interactive_layout": ui.LAYOUTS_INTERATIVOS,
    "lyrics_format": ("lrc", "ttml", "ambos"),
    "lyrics_location": ("embutida", "arquivo", "ambos"),
    "lyrics_translation_layout": ("juntas", "separadas"),
}

# Preferências comuns, agrupadas por tarefa e com opções legíveis. O menu
# grava os mesmos valores que os comandos/config.ini já usam; as opções
# avançadas continuam disponíveis em `config get/set`.
_PREFERENCIAS: tuple[dict[str, Any], ...] = (
    {
        "grupo": "Downloads",
        "rotulo": "Qualidade padrão",
        "chave": "default_quality",
        "opcoes": (
            ("5", "MP3 320 kbps"),
            ("6", "FLAC Lossless 16-bit/44,1 kHz"),
            ("7", "FLAC Hi-Res até 24-bit/96 kHz"),
            ("27", "FLAC Hi-Res máximo até 24-bit/192 kHz"),
        ),
    },
    {
        "grupo": "Downloads",
        "rotulo": "Permitir outra qualidade quando necessário",
        "chave": "allow_quality_fallback",
        "opcoes": (("true", "Sim"), ("false", "Não")),
    },
    {
        "grupo": "Downloads",
        "rotulo": "Downloads simultâneos",
        "chave": "max_workers",
        "opcoes": tuple(
            (str(valor), f"{valor} por vez" if valor == 1 else f"{valor} em paralelo")
            for valor in (1, 2, 3, 4, 8, 16)
        ),
    },
    {
        "grupo": "Biblioteca e nomes",
        "rotulo": "Estrutura de pastas",
        "chave": "folder_format",
        "opcoes": (
            (DEFAULT_FOLDER, "Padrão: tipo / artista - álbum / ano / qualidade"),
            (
                "{album_artist}/{year} - {album_title}",
                "Artista / ano - álbum",
            ),
            (
                "{album_genre}/{album_artist}/{year} - {album_title}",
                "Gênero / artista / ano - álbum",
            ),
            (".", "Tudo na pasta principal"),
        ),
    },
    {
        "grupo": "Biblioteca e nomes",
        "rotulo": "Nome dos arquivos de faixa",
        "chave": "track_format",
        "opcoes": (
            (DEFAULT_TRACK, "Padrão: número. título (versão)"),
            ("{track_number} - {track_title_base}", "Número - título"),
            ("{track_title_base}", "Somente título"),
        ),
    },
    {
        "grupo": "Biblioteca e nomes",
        "rotulo": "Separar discos em subpastas",
        "chave": "multiple_disc_one_dir",
        "opcoes": (
            ("false", "Sim, uma pasta por disco"),
            ("true", "Não, juntar discos"),
        ),
    },
    {
        "grupo": "Biblioteca e nomes",
        "rotulo": "Limpar a lixeira do a-Shell automaticamente",
        "chave": "trash_auto_clean",
        "opcoes": (("true", "Sim"), ("false", "Não")),
    },
    {
        "grupo": "Playlists",
        "rotulo": "Manter a estrutura do álbum nas faixas de playlist",
        "chave": "playlist_as_albums",
        "opcoes": (("true", "Sim"), ("false", "Não")),
    },
    {
        "grupo": "Playlists",
        "rotulo": "Ignorar faixas repetidas em playlists",
        "chave": "playlist_dedupe",
        "opcoes": (("true", "Sim"), ("false", "Não")),
    },
    {
        "grupo": "Playlists",
        "rotulo": "Criar arquivo M3U para playlists",
        "chave": "no_m3u",
        "opcoes": (("false", "Sim"), ("true", "Não")),
    },
    {
        "grupo": "Tags, letras e capas",
        "rotulo": "Baixar letras",
        "chave": "lyrics",
        "opcoes": (("true", "Sim"), ("false", "Não")),
    },
    {
        "grupo": "Tags, letras e capas",
        "rotulo": "Só letras sincronizadas (regra absoluta)",
        "chave": "only_synced_lyrics",
        "opcoes": (("true", "Sim (sempre)"),),
    },
    {
        "grupo": "Tags, letras e capas",
        "rotulo": "Formato da letra",
        "chave": "lyrics_format",
        "opcoes": (
            ("lrc", "LRC (principal intercalada original + tradução)"),
            ("ttml", "TTML (tradução no cabeçalho, palavra por palavra)"),
            ("ambos", "LRC e TTML"),
        ),
    },
    {
        "grupo": "Tags, letras e capas",
        "rotulo": "Onde gravar a letra",
        "chave": "lyrics_location",
        "opcoes": (
            ("embutida", "Embutida no arquivo de áudio"),
            ("arquivo", "Arquivo separado (.lrc/.ttml ao lado)"),
            ("ambos", "Embutida e arquivo separado"),
        ),
    },
    {
        "grupo": "Tags, letras e capas",
        "rotulo": "Layout da tradução da letra",
        "chave": "lyrics_translation_layout",
        "opcoes": (
            (
                "juntas",
                "Juntas: original + tradução intercalados em LYRICS, "
                "mesmo timestamp (Neutron), sem campo duplicado",
            ),
            (
                "separadas",
                "Separadas: LYRICS só original e LYRICS-<LANG> só "
                "tradução (Neutron mostra só o original)",
            ),
        ),
    },
    {
        "grupo": "Tags, letras e capas",
        "rotulo": "Incluir sincronização palavra por palavra",
        "chave": "lyrics_word_sync",
        "opcoes": (("true", "Sim"), ("false", "Não")),
    },
    {
        "grupo": "Tags, letras e capas",
        "rotulo": (
            "Tradução automática (Google Tradutor web não oficial; "
            "as linhas da letra são enviadas ao Google; só quando "
            "nenhuma fonte traz tradução humana)"
        ),
        "chave": "lyrics_auto_translation",
        "opcoes": (("false", "Não"), ("true", "Sim")),
    },
    {
        "grupo": "Tags, letras e capas",
        "rotulo": "Embutir capa no arquivo de áudio",
        "chave": "embed_art",
        "opcoes": (("true", "Sim"), ("false", "Não")),
    },
    {
        "grupo": "Tags, letras e capas",
        "rotulo": "Salvar capa como arquivo separado",
        "chave": "save_cover_file",
        "opcoes": (("true", "Sim"), ("false", "Não")),
    },
    {
        "grupo": "Tags, letras e capas",
        "rotulo": "Gravar tag de gênero",
        "chave": "no_genre_tag",
        "opcoes": (("false", "Sim"), ("true", "Não")),
    },
    {
        "grupo": "Tags, letras e capas",
        "rotulo": "Gravar tags ReplayGain",
        "chave": "no_replaygain_tag",
        "opcoes": (("false", "Sim"), ("true", "Não")),
    },
    {
        "grupo": "Interface",
        "rotulo": "Layout das buscas interativas",
        "chave": "interactive_layout",
        "opcoes": (
            ("auto", "Automático"),
            ("cartao", "Cartões"),
            ("compacto", "Compacto"),
            ("tabela", "Tabela"),
        ),
    },
    {
        "grupo": "Interface",
        "rotulo": "Mostrar barra de progresso",
        "chave": "progress_bar",
        "opcoes": (("true", "Sim"), ("false", "Não")),
    },
)

_BOOLEANOS = {"true", "false", "1", "0", "yes", "no", "on", "off"}
# `0` e `1` são ambíguos: tanto booleano quanto número (ex.: max_workers = 1).
_BOOLEANOS_NUMERICOS = {"0", "1"}
_BOOLEANOS_EM_TEXTO = _BOOLEANOS - _BOOLEANOS_NUMERICOS


class ConfigErro(ErroConfig):
    """Pedido inválido (chave desconhecida, valor do tipo errado...)."""


def ler_config(caminho: str) -> configparser.ConfigParser:
    """Lê o INI sem interpolação (formatos de pasta usam chaves e `%`)."""
    return _ler_config_nucleo(caminho)


def secao_padrao(cfg: configparser.ConfigParser) -> str:
    """Seção usada pelo programa: `[qobuz]` quando existe, senão `[DEFAULT]`."""
    return _secao_padrao_nucleo(cfg, "qobuz")


def _valor_visivel(chave: str, valor: str, sensiveis: Container[str]) -> str:
    return OCULTO if chave.lower() in sensiveis and valor else valor


def validar_valor(antigo: Optional[str], novo: str) -> None:
    """Confere se ``novo`` combina com o tipo do valor que já estava no arquivo.

    Se o antigo era booleano em texto (`true`/`false`/`yes`/`no`/`on`/`off`), o
    novo também tem de ser booleano; se era número inteiro, o novo tem de ser
    inteiro. ``0`` e ``1`` são ambíguos (valem como número e como booleano), por
    isso aceitam as duas formas: `config set max_workers 2` funciona mesmo com
    ``max_workers = 1`` no arquivo. Texto aceita qualquer coisa. Sem valor antigo
    (chave nova) não há o que comparar.
    """
    if antigo is None or antigo == "":
        return
    velho = antigo.strip().lower()
    atual = novo.strip().lower()
    eh_inteiro = re.fullmatch(r"-?\d+", atual) is not None
    if velho in _BOOLEANOS_EM_TEXTO:
        if atual not in _BOOLEANOS:
            raise ConfigErro(
                f"o valor atual ({antigo}) é verdadeiro/falso; use true ou false."
            )
    elif velho in _BOOLEANOS_NUMERICOS:
        if atual not in _BOOLEANOS and not eh_inteiro:
            raise ConfigErro(
                f"o valor atual ({antigo}) é um número (ou verdadeiro/falso)."
            )
    elif re.fullmatch(r"-?\d+", velho):
        if not eh_inteiro:
            raise ConfigErro(f"o valor atual ({antigo}) é um número inteiro.")


def validar_opcao(chave: str, valor: str) -> None:
    """Confere o valor de uma opção com formato próprio.

    Lista fechada (ex.: ``interactive_layout``) e as opções de rede
    (``limit_rate``/``proxy``), cujo formato quem define é
    ``qobuz_dl.rede``: sem isto, ``config set limit_rate 2MBps``
    gravava um valor que o próximo download recusava.
    """
    validos = OPCOES_COM_LISTA.get(chave.lower())
    if validos and valor.strip().lower() not in validos:
        raise ConfigErro(f"valores aceitos para {chave}: {', '.join(validos)}.")
    if chave.lower() in ("limit_rate", "proxy"):
        from qobuz_dl.rede import RedeErro, interpretar_taxa, validar_proxy

        try:
            if chave.lower() == "limit_rate":
                interpretar_taxa(valor)
            else:
                validar_proxy(valor)
        except RedeErro as erro:
            raise ConfigErro(str(erro)) from erro


def definir_chave(
    texto: str, secao: str, chave: str, valor: str, *, criar: bool = False
) -> tuple[str, Optional[str]]:
    """Troca (ou cria) ``chave`` na ``secao`` do texto do INI, sem mexer no resto.

    Devolve ``(novo_texto, valor_antigo)``; ``valor_antigo`` é ``None`` quando a
    chave não existia. Comentários, linhas em branco e a ordem são preservados;
    se o valor antigo continuava em linhas recuadas, essas linhas somem junto.
    Levanta ``ConfigErro`` se a seção não existe ou, sem ``criar``, se a chave
    não existe.
    """
    try:
        return definir_no_texto(texto, secao, chave, valor, criar=criar)
    except ErroConfig as erro:
        raise ConfigErro(str(erro)) from erro


def _gravar_texto(caminho: str, texto: str) -> None:
    """Grava atomicamente e deixa o arquivo legível só pelo dono (0600)."""
    gravar_texto(caminho, texto)


def dados_visiveis(
    cfg: configparser.ConfigParser, sensiveis: Container[str]
) -> dict[str, dict[str, str]]:
    """``{seção: {chave: valor}}`` com as credenciais trocadas por ``<redacted>``."""
    return _dados_visiveis_nucleo(cfg, sensiveis)


def estado_do_arquivo(config_file: str, cfg: configparser.ConfigParser) -> str:
    """``"ausente"``, ``"vazio"`` (existe, sem nenhuma opção) ou ``"ok"``."""
    if not os.path.isfile(config_file):
        return "ausente"
    if not cfg.sections() and not cfg.defaults():
        return "vazio"
    return "ok"


_AVISO_ESTADO = {
    "ausente": "O config.ini não existe neste caminho. Crie-o com: qobuz-dl config reset",
    "vazio": "O config.ini existe, mas está vazio (sem nenhuma opção). Refaça com: qobuz-dl config reset",
}


def _valor_exibido(valor: str, chave: str = "", *, vazio: str = "") -> str:
    """Valor como o tidal mostra: booleano True/False, o resto como está.

    ``1``/``0`` só viram True/False em chave booleana da tabela (em
    ``max_workers = 1`` o valor é o número 1, não um booleano). Vazio
    sai em branco no ``config show`` e como ``(vazio)`` no Antes/Agora
    do ``config set``, onde uma linha em branco esconderia o valor.
    """
    texto = valor.strip()
    if not texto:
        return vazio
    baixo = texto.lower()
    conhecida = TABELA.get(chave.lower()) if chave else None
    eh_bool = conhecida is not None and conhecida.tipo == "bool"
    if baixo in ("true", "yes", "on") or (eh_bool and baixo == "1"):
        return "True"
    if baixo in ("false", "no", "off") or (eh_bool and baixo == "0"):
        return "False"
    return valor


def _antes_do_set(
    cfg: configparser.ConfigParser, secao: str, chave: str
) -> tuple[str, str | None]:
    """``(Antes exibido, valor efetivo anterior)`` para o ``config set``.

    O Antes é o valor que o programa realmente usava antes da troca,
    lido como o ``config get`` lê (``valor_texto``): chave canônica,
    chave antiga migrada (invertida quando a polaridade mudou, ex.:
    ``allow_quality_fallback`` vindo de ``no_fallback``) e herança da
    seção ``[DEFAULT]``. Nunca o valor de outra chave nem só o texto
    da linha editada -- com só ``default_folder`` no arquivo, o Antes
    de ``config set directory`` é essa pasta, não ``(nova)``.

    Sem valor no arquivo, vale o padrão da tabela (``3 (padrão)`` para
    ``max_workers``); chave sem padrão da tabela (``directory``,
    ``quality`` -- o padrão é do programa/serviço) ou inventada com
    ``--nova`` sai como ``(nova)``.
    """
    if chave.lower() == "only_synced_lyrics":
        return "True", "true"
    efetivo = valor_texto(cfg, secao, chave)
    if efetivo is not None:
        return _valor_exibido(efetivo, chave, vazio="(vazio)"), efetivo
    conhecida = TABELA.get(chave.lower())
    if conhecida is not None and conhecida.padrao is not None:
        padrao = _valor_exibido(conhecida.padrao, chave, vazio="(vazio)")
        return f"{padrao} (padrão)", None
    return "(nova)", None


def _mostrar(
    cfg: configparser.ConfigParser,
    config_file: str,
    db_path: str,
    library_db: str,
    sensiveis: Container[str],
    como_json: bool,
) -> int:
    """`config show`: um painel CONFIG, igual ao tidal.

    PERFIL/ARQUIVO e depois cada opção (chave em accent, valor na cor
    padrão; vazio em branco, booleano True/False). O JSON é plano:
    perfil/arquivo/opcoes, sem aninhar a seção.
    """
    dados = dados_visiveis(cfg, sensiveis)
    estado = estado_do_arquivo(config_file, cfg)
    principal = secao_padrao(cfg)
    opcoes = {
        chave: _valor_exibido(valor)
        for chave, valor in dados.get(principal, {}).items()
    }
    for secao, valores in dados.items():
        if secao != principal:
            for chave, valor in valores.items():
                opcoes[f"{secao}.{chave}"] = _valor_exibido(valor)
    if como_json:
        ui.emit_json(
            {
                "perfil": perfil.nome_ativo() or "padrao",
                "arquivo": config_file,
                "opcoes": opcoes,
            }
        )
        return 0 if estado == "ok" else 1
    pares = [
        ui.Par("PERFIL", perfil.nome_ativo() or "padrão"),
        ui.Par("ARQUIVO", config_file),
    ]
    pares += [ui.Par(chave.upper(), valor) for chave, valor in opcoes.items()]
    ap = ui.apresentacao()
    blocos = [ap.painel("CONFIG", pares=pares)]
    if estado != "ok":
        blocos.append(ap.conclusao(_AVISO_ESTADO[estado], status="erro"))
    ap.emitir(*blocos, sempre=True)
    return 0 if estado == "ok" else 1


def _completar(
    config_file: str, cfg: configparser.ConfigParser, como_json: bool
) -> int:
    """`config completar`: acrescenta ao config.ini as opções que ainda não estão lá.

    Só ACRESCENTA, com o valor que o programa já usava quando a opção faltava;
    nenhuma linha existente é alterada e os comentários ficam como estão.
    """
    secao = secao_padrao(cfg)
    try:
        with open(config_file, encoding="utf-8"):
            pass
    except OSError as erro:
        ui.error(f"Não consegui ler o config.ini: {erro}")
        return 1
    extras = EXTRAS_QOBUZ
    if cfg.has_option(secao, "lyrics_separate_translation"):
        # Compat já gravada (seção ou DEFAULT) manda na leitura;
        # completar juntas por cima trocaria separadas sem escolha.
        from dataclasses import replace as _replace

        extras = tuple(
            _replace(chave, completavel=False)
            if chave.nome == "lyrics_translation_layout"
            else chave
            for chave in EXTRAS_QOBUZ
        )
    try:
        acrescentadas = _completar_nucleo(config_file, secao, extras=extras)
    except ErroConfig as erro:
        ui.error(f"Não alterei nada: {erro}")
        return 1
    except OSError as erro:
        ui.error(f"Não consegui gravar o config.ini: {erro}")
        return 1
    novas = {
        chave: CONFIG_PADROES[chave]
        for chave in CONFIG_PADROES
        if chave in acrescentadas
    }
    if not novas:
        if como_json:
            ui.emit_json({"arquivo": config_file, "secao": secao, "acrescentadas": {}})
        else:
            ui.Painel("CONFIG COMPLETO").kv("Arquivo", config_file).detail(
                "Todas as opções já estão no config.ini. Nada foi alterado."
            ).emit()
        return 0
    if como_json:
        ui.emit_json({"arquivo": config_file, "secao": secao, "acrescentadas": novas})
        return 0
    painel = ui.Painel("CONFIG COMPLETADO")
    painel.kv("Arquivo", config_file)
    painel.kv("Seção", f"[{secao}]")
    painel.kv("Acrescentadas", str(len(novas)))
    painel.rule()
    for chave, valor in novas.items():
        painel.kv(chave, _valor_exibido(valor))
    painel.rule()
    painel.detail("Nenhuma opção que já existia foi alterada.")
    painel.emit()
    return 0


def _listar_perfis(config_file: str, como_json: bool) -> int:
    """`config perfis`: o perfil em uso e os que já têm pasta."""
    ativo = perfil.nome_ativo()
    existentes = perfil.listar_de(config_file)
    if como_json:
        ui.emit_json(
            {
                "ativo": ativo or "padrao",
                "perfis": ["padrao", *existentes],
                "pasta_dos_perfis": os.path.join(
                    perfil.raiz_do_programa(config_file), perfil.PASTA
                ),
            }
        )
        return 0
    painel = ui.Painel("PERFIS")
    painel.kv("Em uso", ativo or "padrão")
    painel.rule()
    painel.text(f"{'*' if ativo is None else ' '} padrão")
    for nome in existentes:
        painel.text(f"{'*' if nome == ativo else ' '} {nome}")
    painel.rule()
    painel.detail(
        ui.colorir_rotulo("Use outro perfil com:")
        + " "
        + ui.colorir_rotulo("qobuz-dl --perfil NOME <comando>")
    )
    painel.detail("Um perfil novo nasce na primeira vez que você o usa.")
    painel.emit()
    return 0


def _rotulo_preferencia(item: dict[str, Any], valor: str) -> str:
    for opcao, rotulo in item["opcoes"]:
        if valor == opcao:
            return rotulo
    if item["chave"] in {"folder_format", "track_format"}:
        return "Formato personalizado"
    return valor or "(vazio)"


def _valor_atual(cfg: configparser.ConfigParser, secao: str, chave: str) -> str:
    if chave.lower() == "only_synced_lyrics":
        # Efetivo absoluto: false antigo no arquivo não reabre plain.
        return "true"
    valor = valor_texto(cfg, secao, chave)
    if valor is not None:
        return valor
    conhecida = TABELA.get(chave.lower())
    return conhecida.padrao if conhecida and conhecida.padrao is not None else ""


def _preferencias(
    config_file: str,
    cfg: configparser.ConfigParser,
    como_json: bool,
) -> int:
    """Menu interativo para as escolhas mais comuns do programa."""
    if como_json:
        ui.error("A ação preferencias é interativa e não aceita --json.")
        return 1

    secao = secao_padrao(cfg)
    pendentes: dict[str, str] = {}
    ui.emit_always("PREFERÊNCIAS DO QOBUZ-DL-ULTRA")
    ui.emit_always(
        "Escolha uma opção pelo número. As alterações só serão gravadas após confirmação."
    )
    ui.emit_always("Para formatos personalizados, continue usando `config set`.")

    while True:
        ui.emit_always("")
        grupo_atual = None
        for numero, item in enumerate(_PREFERENCIAS, 1):
            if item["grupo"] != grupo_atual:
                grupo_atual = item["grupo"]
                ui.emit_always(f"{grupo_atual}:")
            valor = pendentes.get(
                item["chave"], _valor_atual(cfg, secao, item["chave"])
            )
            rotulo = _rotulo_preferencia(item, valor)
            ui.emit_always(f"  {numero:>2}. {item['rotulo']} [{rotulo}]")
        ui.emit_always("   0. Revisar e salvar")
        ui.emit_always("   q. Sair sem salvar")

        try:
            escolha = input("Opção: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            ui.emit_always("Preferências canceladas; nada foi alterado.")
            return 0

        if escolha in {"q", "sair"}:
            ui.emit_always("Preferências canceladas; nada foi alterado.")
            return 0
        if escolha == "0":
            break
        if not escolha.isdigit() or not 1 <= int(escolha) <= len(_PREFERENCIAS):
            ui.warn("Escolha um número da lista, 0 para salvar ou q para sair.")
            continue

        item = _PREFERENCIAS[int(escolha) - 1]
        valor_atual = pendentes.get(
            item["chave"], _valor_atual(cfg, secao, item["chave"])
        )
        ui.emit_always("")
        ui.emit_always(f"{item['rotulo']}:")
        for indice, (valor, rotulo) in enumerate(item["opcoes"], 1):
            marcador = " (atual)" if valor == valor_atual else ""
            ui.emit_always(f"  {indice}. {rotulo}{marcador}")
        ui.emit_always("  0. Voltar")
        try:
            resposta = input("Escolha: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            ui.emit_always("Preferências canceladas; nada foi alterado.")
            return 0
        if resposta in {"q", "sair"}:
            ui.emit_always("Preferências canceladas; nada foi alterado.")
            return 0
        if resposta == "0" or not resposta:
            continue
        if not resposta.isdigit() or not 1 <= int(resposta) <= len(item["opcoes"]):
            ui.warn("Escolha uma opção da lista ou 0 para voltar.")
            continue

        valor, rotulo = item["opcoes"][int(resposta) - 1]
        pendentes[item["chave"]] = valor
        ui.emit_always(f"Selecionado: {rotulo}.")

    if not pendentes:
        ui.emit_always("Nenhuma preferência foi alterada.")
        return 0

    ui.emit_always("")
    ui.emit_always("Alterações selecionadas:")
    itens_pendentes = [item for item in _PREFERENCIAS if item["chave"] in pendentes]
    for item in itens_pendentes:
        valor = pendentes[item["chave"]]
        ui.emit_always(f"  {item['rotulo']}: {_rotulo_preferencia(item, valor)}")
    try:
        confirmar = input("Gravar no config.ini? [s/N]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        confirmar = ""
    if confirmar not in {"s", "sim", "y", "yes"}:
        ui.emit_always("Preferências não gravadas.")
        return 0

    try:
        with open(config_file, encoding="utf-8") as arquivo:
            texto = arquivo.read()
        for item in itens_pendentes:
            chave = item["chave"]
            valor = pendentes[chave]
            antigo = cfg.get(secao, chave) if cfg.has_option(secao, chave) else None
            validar_valor(antigo, valor)
            validar_opcao(chave, valor)
            conhecida = TABELA.get(chave.lower())
            if conhecida is not None:
                try:
                    _validar_tabela(conhecida, valor)
                except ErroConfig as erro:
                    raise ConfigErro(str(erro)) from erro
            texto, _ = definir_chave(
                texto, secao, chave, valor, criar=chave.lower() in TABELA
            )
        _gravar_texto(config_file, texto)
    except ConfigErro as erro:
        ui.error(f"Não alterei nada: {erro}")
        return 1
    except OSError as erro:
        ui.error(f"Não consegui gravar as preferências: {erro}")
        return 1

    painel = ui.Painel("PREFERÊNCIAS SALVAS")
    painel.kv("Arquivo", config_file)
    painel.kv("Opções alteradas", str(len(pendentes)))
    for item in itens_pendentes:
        painel.kv(item["rotulo"], _rotulo_preferencia(item, pendentes[item["chave"]]))
    painel.emit()
    return 0


def cmd_config(
    args: Any,
    *,
    config_file: str,
    db_path: str,
    library_db: str = "",
    sensiveis: Container[str] = frozenset(),
) -> int:
    """Executa ``config show|path|get|set``; devolve o código de saída."""
    acao = getattr(args, "action", None) or "show"
    if acao == "path":
        ui.emit_always(config_file)
        return 0
    if acao == "perfis":
        return _listar_perfis(config_file, bool(getattr(args, "json", False)))

    if acao == "backup":
        # Backup sem segredos: valor sensível vira <redacted>, arquivo
        # privado e destino ocupado nunca é sobrescrito (ganha sufixo).
        from qobuz_dl.auxiliares.plataforma import backup_config_sem_segredos

        if not os.path.isfile(config_file):
            ui.error(f"config.ini não encontrado: {config_file}")
            return 1
        destino = getattr(args, "key", None)
        try:
            caminho = backup_config_sem_segredos(config_file, destino)
        except OSError as erro:
            ui.error(f"Não consegui gravar o backup: {erro}")
            return 1
        if bool(getattr(args, "json", False)):
            ui.emit_json({"backup": caminho, "segredos": "redigidos"})
        else:
            ui.ok(f"Backup sem segredos gravado: {caminho}")
        return 0

    cfg = ler_config(config_file)
    if acao == "show":
        return _mostrar(
            cfg,
            config_file,
            db_path,
            library_db,
            sensiveis,
            bool(getattr(args, "json", False)),
        )

    if acao == "completar":
        # Canônico (igual ao tidal): sem config.ini, cria um mínimo com a
        # seção e completa com os padrões -- scriptável, sem assistente.
        if estado_do_arquivo(config_file, cfg) == "ausente":
            try:
                os.makedirs(os.path.dirname(config_file) or ".", exist_ok=True)
                with open(config_file, "w", encoding="utf-8") as arquivo:
                    arquivo.write("[qobuz]\n")
            except OSError as erro:
                ui.error(f"Não consegui criar o config.ini: {erro}")
                return 1
            cfg = ler_config(config_file)
        return _completar(config_file, cfg, bool(getattr(args, "json", False)))

    estado = estado_do_arquivo(config_file, cfg)
    if estado != "ok":
        ui.error(_AVISO_ESTADO[estado])
        return 1
    if acao == "preferencias":
        return _preferencias(config_file, cfg, bool(getattr(args, "json", False)))

    chave = getattr(args, "key", None)
    if not chave:
        ui.error(f"Informe a opção: qobuz-dl config {acao} CHAVE")
        return 2
    secao = secao_padrao(cfg)

    if acao == "get":
        # Chave canônica lê a antiga migrada (quality <- default_quality,
        # allow_quality_fallback <- no_fallback invertido etc.).
        try:
            # Efetivo absoluto, mesmo com false antigo no arquivo.
            valor = (
                "true"
                if chave.lower() == "only_synced_lyrics"
                else valor_texto(cfg, secao, chave)
            )
        except ErroConfig as erro:
            ui.error(str(erro))
            return 1
        if valor is None:
            ui.error(f"A opção '{chave}' não existe na seção [{secao}].")
            return 1
        ui.emit_always(_valor_visivel(chave, valor, sensiveis))
        return 0

    if acao == "set":
        valor = getattr(args, "value", None)
        if valor is None:
            ui.error("Informe o valor: qobuz-dl config set CHAVE VALOR")
            return 2
        if chave.lower() in sensiveis:
            ui.error(
                f"'{chave}' é uma credencial e não é alterada por aqui "
                "(ela iria para o histórico do terminal). Use: qobuz-dl auth -l"
            )
            return 1
        try:
            if chave.lower() == "accent_color" and valor.strip():
                # Nome de cor vale (`red`/`vermelho`): grava na forma
                # canônica R;G;B, igual aos presets do assistente. A
                # validação do núcleo só entende R;G;B e recusava o nome.
                canonico = normalizar_accent(valor)
                if canonico is None:
                    raise ConfigErro(
                        f"accent_color inválido: {valor.strip()!r} (use um "
                        "nome de cor, ex.: red ou vermelho, ou R;G;B, "
                        "ex.: 255;0;0)"
                    )
                valor = canonico
            # Antes/Agora da mesma fonte: o valor efetivo anterior
            # (canônico, antigo migrado ou [DEFAULT]) e o valor que
            # vai ser gravado, exibidos do mesmo jeito.
            antes, antigo_ini = _antes_do_set(cfg, secao, chave)
            if chave.lower() not in TABELA:
                # Inferência pelo valor atual só para chave sem tipo
                # declarado. Em chave conhecida manda a tabela: o
                # efetivo pode vir de chave antiga de outro tipo
                # (cover_size = 600 não pode barrar embedded_art_size
                # = org, valor válido da tabela).
                validar_valor(antigo_ini, valor)
            validar_opcao(chave, valor)
            conhecida = TABELA.get(chave.lower())
            if conhecida is not None:
                try:
                    _validar_tabela(conhecida, valor)
                except ErroConfig as erro:
                    raise ConfigErro(str(erro)) from erro
            with open(config_file, encoding="utf-8") as arquivo:
                texto = arquivo.read()
            novo_texto, _antigo_linha = definir_chave(
                texto,
                secao,
                chave,
                valor,
                # Opção conhecida (tabela unificada) nasce sozinha em
                # arquivo antigo; --nova é só para chave inventada.
                criar=bool(getattr(args, "nova", False))
                or chave.lower() in TABELA
                or chave.lower() in OPCOES_COM_LISTA,
            )
        except ErroConfig as erro:
            # ConfigErro (daqui) e ErroConfig (do núcleo, ex.: chave
            # antiga migrada com booleano inválido ao ler o Antes).
            ui.error(f"Não alterei nada: {erro}")
            return 1
        except OSError as erro:
            ui.error(f"Não consegui ler o config.ini: {erro}")
            return 1
        try:
            _gravar_texto(config_file, novo_texto)
        except OSError as erro:
            ui.error(f"Não consegui gravar o config.ini: {erro}")
            return 1
        rotulo_chave = (
            chave.lower()
            if chave.lower() in TABELA or chave.lower() in OPCOES_COM_LISTA
            else chave
        )
        ui.Painel("OPÇÃO ALTERADA").kv("Opção", f"[{secao}] {rotulo_chave}").kv(
            "Antes", antes
        ).kv("Agora", _valor_exibido(valor, chave, vazio="(vazio)")).emit()
        return 0

    ui.error(f"Ação desconhecida: {acao}")
    return 2
