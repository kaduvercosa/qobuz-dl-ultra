# ==============================================================================
# MÓDULO: assistente.py (QOBUZ-DL-ULTRA)
# DESCRIÇÃO: Primeira configuração em 6 etapas, espelhando o assistente do
#   tidal-dl-ultra 0.5.1 (desenho aprovado pelo dono): boas-vindas em caixa,
#   1 cor de destaque (já aplicada e gravada), 2 login embutido (OAuth pelo
#   navegador / e-mail + token do Web Player / pular), 3 pasta validada,
#   4 qualidade, 5 nomes com exemplo, 6 preferências (letras formato/local/tradução/
#   Genius/paralelos/layout), com resumo e confirmação no fim e próximos
#   passos curtos -- sem despejar a home.
#
# DECISÕES:
#   - Uma pergunta por bloco, prompt "- " na linha seguinte; título de
#     etapa, comandos e rótulos antes de ":" em accent_color, explicações
#     na cor padrão do terminal (regra do dono, igual à home/ajuda).
#   - Interromper (Ctrl+C/EOF) sai limpo com 130, sem traceback -- inclusive
#     dentro do OAuth, que antes engolia o Ctrl+C e caía no manual. Cor e
#     login já concluídos ficam gravados e a chave `assistente_incompleto`
#     guarda a próxima etapa (2 ou 3): a execução seguinte retoma sem
#     repetir cor nem login. As respostas das etapas 3-6 só gravam no
#     resumo confirmado.
#   - Reset parte dos valores atuais (antes zerava tudo) e a etapa 2
#     reconhece o login existente, oferecendo manter. Nenhuma chave muda de
#     nome ou padrão; as silenciosas continuam via config_padroes.preencher.
#   - Armazenamento do token (keyring x credentials.json) é perguntado em
#     português, só depois do login válido e só se a escolha ainda não foi
#     feita (INI/ambiente); no a-Shell, nota de uma linha.
#   - Tradução usa o idioma detectado na conta; sem login, não presume pt.
#   - `qobuz-dl login` continua direto, sem assistente; se houver
#     assistente incompleto, ele avisa que falta o resto (cli.py).
# ==============================================================================
from __future__ import annotations

import configparser
import dataclasses
import os
import string
from typing import Any, Awaitable, Callable, Optional

import httpx

from qobuz_dl import auth as _auth
from qobuz_dl import perfil, ui
from qobuz_dl.auxiliares.executores import perguntar_async
from qobuz_dl.config_padroes import preencher
from qobuz_dl.constants import DEFAULT_FOLDER, DEFAULT_TRACK
from qobuz_dl.paths import (
    DirectoryNotUsable,
    corrigir_caminho_ios,
    ensure_directory_ready,
    expandir_se_possivel,
)

CHAVE_INCOMPLETO = "assistente_incompleto"
SECAO = "qobuz"

QUALIDADES = {
    "5": "MP3 320 kbps",
    "6": "FLAC 16-bit/44.1 kHz (Lossless)",
    "7": "FLAC Hi-Res 24-bit até 96 kHz",
    "27": "FLAC Hi-Res máximo (24-bit até 192 kHz)",
}

# Placeholders aceitos nos formatos (a mesma lista de cli.validate_config_formats).
_PLACEHOLDERS = frozenset(
    {
        "artist",
        "album",
        "album_id",
        "album_url",
        "album_title",
        "album_title_base",
        "album_artist",
        "album_genre",
        "album_composer",
        "label",
        "copyright",
        "upc",
        "barcode",
        "release_date",
        "year",
        "media_type",
        "format",
        "bit_depth",
        "sampling_rate",
        "quality_tag",
        "quality",
        "album_version",
        "version_tag",
        "disc_count",
        "track_count",
        "ExplicitFlag",
        "explicit",
        "release_type",
        "tracktitle",
        "track_title",
        "track_title_base",
        "track_id",
        "track_artist",
        "track_composer",
        "track_number",
        "isrc",
        "version",
        "disc_number",
    }
)

_EXEMPLO_PASTA = {
    "release_type": "Album",
    "album_artist": "Pink Floyd",
    "album_title": "The Wall",
    "album_title_base": "The Wall",
    "album": "The Wall",
    "artist": "Pink Floyd",
    "year": "1979",
    "quality_tag": "FLAC 24/96",
    "quality": "7",
    "album_genre": "Rock",
    "label": "Columbia",
    "album_composer": "Roger Waters",
    "disc_count": "2",
    "track_count": "26",
    "release_date": "1979-11-30",
    "media_type": "Album",
    "format": "FLAC",
    "bit_depth": "24",
    "sampling_rate": "96",
    "explicit": "",
    "ExplicitFlag": "",
}
_EXEMPLO_FAIXA = {
    "track_number": "01",
    "track_title_base": "Speak to Me",
    "track_title": "Speak to Me",
    "tracktitle": "Speak to Me",
    "version": "",
    "explicit": "",
    "ExplicitFlag": "",
    "artist": "Pink Floyd",
    "track_artist": "Pink Floyd",
    "album_artist": "Pink Floyd",
    "album_title": "The Wall",
    "disc_number": "1",
    "year": "1979",
    "bit_depth": "24",
    "sampling_rate": "96",
    "isrc": "GBN9Y1100030",
}


class _Interrompido(Exception):
    """Ctrl+C/EOF/recusa no assistente: saída limpa, código 130."""


# ---------------------------------------------------------------------------
# Marca de assistente incompleto (retomada sem repetir cor/login)
# ---------------------------------------------------------------------------


def etapa_pendente(config_file: str) -> int:
    """Próxima etapa a retomar (2 ou 3), ou 0 se o assistente terminou."""
    try:
        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read(config_file, encoding="utf-8")
        valor = cfg.get(SECAO, CHAVE_INCOMPLETO, fallback="", raw=True)
        etapa = int(str(valor).strip())
    except (configparser.Error, OSError, ValueError):
        return 0
    return etapa if etapa in (2, 3) else 0


def _gravar_config(config: configparser.ConfigParser, config_file: str) -> None:
    """Grava o INI atômico 0600 (mesma escrita segura do cli)."""
    from qobuz_dl.cli import _write_config_secure

    _write_config_secure(config, config_file)


def _gravar_parcial(
    config: configparser.ConfigParser, config_file: str, proxima_etapa: int
) -> None:
    """Grava o config atual + a marca de retomada (cor/login já feitos).

    O arquivo parcial já nasce utilizável (padrões preenchidos), para os
    comandos scriptáveis não quebrarem entre uma execução e outra.
    """
    _completar_minimo(config)
    config[SECAO][CHAVE_INCOMPLETO] = str(proxima_etapa)
    _gravar_config(config, config_file)


def _completar_minimo(config: configparser.ConfigParser) -> None:
    """Chaves que o resto do programa exige + as silenciosas (preencher)."""
    secao = config[SECAO]
    for chave, valor in (
        ("email", ""),
        ("app_id", ""),
        ("secrets", ""),
        ("auth_method", ""),
        ("directory", "Qobuz Downloads"),
        ("default_quality", "27"),
        ("folder_format", DEFAULT_FOLDER),
        ("track_format", DEFAULT_TRACK),
        ("fetch_lyrics", "true"),
        ("embed_lyrics", "true"),
        ("no_lrc_files", "true"),
        ("fetch_translation", "true"),
    ):
        secao.setdefault(chave, valor)
    preencher(secao)


# ---------------------------------------------------------------------------
# Desenho: título de etapa, rótulos e comandos em accent, resto padrão
# ---------------------------------------------------------------------------


def _escape_accent() -> str:
    """Escape do accent atual (o de color.py nasce vazio sem TTY)."""
    if not ui.color_enabled():
        return ""
    from ultra_core.ui.cor import escape_rgb

    return escape_rgb(ui.padrao.accent.rgb)


def _accent(texto: str) -> str:
    from ultra_core.ui.cor import RESET

    return f"{_escape_accent()}{texto}{ui.c(RESET)}"


def _rotulo(texto: str) -> str:
    """``Rótulo: resto`` com o trecho antes dos ``:`` em accent."""
    cabeca, sep, cauda = texto.partition(":")
    if not sep:
        return texto
    return _accent(cabeca + ":") + cauda


def _titulo_etapa(numero: int, nome: str) -> None:
    from ultra_core.ui.cor import NEGRITO, RESET

    ui.emit_always("")
    ui.emit_always(
        f"{_escape_accent()}{ui.c(NEGRITO)}"
        f"[ ETAPA {numero} DE 6 · {nome} ]{ui.c(RESET)}"
    )
    ui.emit_always("")


def _caixa(titulo: str, linhas: list[str]) -> None:
    for linha in ui.padrao.caixa(titulo, linhas, cor_borda=_escape_accent()):
        ui.emit_always(linha)


def _perguntar(*linhas: str) -> str:
    """Um bloco de pergunta: texto e prompt ``- `` na linha seguinte.

    EOF/Ctrl+C viram :class:`_Interrompido` (sem traceback).
    """
    for linha in linhas:
        ui.emit_always(linha)
    try:
        return input(_accent("- ")).strip()
    except (EOFError, KeyboardInterrupt) as exc:
        raise _Interrompido from exc


async def _perguntar_async(*linhas: str) -> str:
    """Mesma pergunta que ``_perguntar``, mas sem bloquear o event loop."""
    for linha in linhas:
        ui.emit_always(linha)
    try:
        return (await perguntar_async(_accent("- "))).strip()
    except (EOFError, KeyboardInterrupt) as exc:
        raise _Interrompido from exc


def _escolha(pergunta: list[str], opcoes: dict[str, str], padrao: str) -> str:
    """Pergunta de escolha numerada; repete até uma opção válida."""
    while True:
        resposta = _perguntar(*pergunta) or padrao
        if resposta in opcoes:
            return resposta
        ui.emit_always("")
        ui.warn(f"Digite um número de {min(opcoes, key=int)} a {max(opcoes, key=int)}.")
        ui.emit_always("")


def _sim_nao(pergunta: str, padrao_sim: bool = True) -> bool:
    resposta = _perguntar(pergunta).lower()
    if not resposta:
        return padrao_sim
    return resposta.startswith(("s", "y"))


# ---------------------------------------------------------------------------
# Estado: valores atuais do config.ini como padrão de cada pergunta
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class _Estado:
    config: configparser.ConfigParser
    config_file: str
    # Login (etapa 2)
    email: str = ""
    metodo_login: str = ""  # oauth | web_player | "" (pulado/sem login)
    idioma_conta: str = ""
    idioma_detectado: bool = False
    genius_token: str = ""
    genius_existente: bool = False
    armazenamento_definido: bool = False
    # Respostas das etapas 3-6 (só gravam no resumo confirmado)
    pasta: str = "Qobuz Downloads"
    qualidade: str = "27"
    formato_pasta: str = DEFAULT_FOLDER
    formato_faixa: str = DEFAULT_TRACK
    letras: bool = True
    salvar_lrc: bool = False
    formato_letra: str = "lrc"
    local_letra: str = "embutida"
    layout_traducao: str = "juntas"
    traducao: bool = True
    traducao_automatica: bool = False
    # Só sincronizadas: padrão ligado; false explícito é preservado.
    so_sincronizadas: bool = True
    paralelos: int = 3
    layout: str = "auto"

    def get(self, chave: str, padrao: str = "") -> str:
        valor = self.config.get(SECAO, chave, fallback=None, raw=True)
        if valor is None:
            valor = self.config.defaults().get(chave)
        return padrao if valor is None else str(valor)

    def get_bool(self, chave: str, padrao: bool) -> bool:
        texto = self.get(chave, "").strip().lower()
        if texto in ("true", "1", "yes", "sim", "s", "on"):
            return True
        if texto in ("false", "0", "no", "nao", "não", "n", "off"):
            return False
        return padrao

    def set(self, chave: str, valor: str) -> None:
        self.config[SECAO][chave] = valor


def _carregar_estado(config_file: str) -> _Estado:
    config = configparser.ConfigParser(interpolation=None)
    if os.path.isfile(config_file):
        try:
            config.read(config_file, encoding="utf-8")
        except configparser.Error:
            config = configparser.ConfigParser(interpolation=None)
    if not config.has_section(SECAO):
        config.add_section(SECAO)
    estado = _Estado(config=config, config_file=config_file)
    estado.email = estado.get("email").strip()
    estado.metodo_login = estado.get("auth_method").strip().lower()
    estado.idioma_conta = estado.get("account_language").strip().lower()
    estado.idioma_detectado = bool(estado.idioma_conta)
    estado.armazenamento_definido = (
        _auth.ENV_DISABLE_KEYRING in os.environ
        or config.has_option(SECAO, "disable_keyring")
        or "disable_keyring" in config.defaults()
    )
    estado.pasta = estado.get("directory", "Qobuz Downloads") or "Qobuz Downloads"
    qualidade = estado.get("quality") or estado.get("default_quality", "27")
    estado.qualidade = qualidade if qualidade in QUALIDADES else "27"
    estado.formato_pasta = estado.get("folder_format", DEFAULT_FOLDER) or DEFAULT_FOLDER
    estado.formato_faixa = estado.get("track_format", DEFAULT_TRACK) or DEFAULT_TRACK
    # `lyrics` canônico manda; sem ele, o fetch_lyrics antigo.
    if config.has_option(SECAO, "lyrics"):
        estado.letras = estado.get_bool("lyrics", True)
    else:
        estado.letras = estado.get_bool("fetch_lyrics", True)
    if config.has_option(SECAO, "save_lrc"):
        estado.salvar_lrc = estado.get_bool("save_lrc", False)
    else:
        estado.salvar_lrc = not estado.get_bool("no_lrc_files", True)
    # Formato/local efetivos (migração do legado); inválido cai no
    # padrão da pergunta -- o erro claro aparece nos comandos/doctor.
    try:
        from qobuz_dl.settings import resolver_formato_local_letra

        formato, local, _legado, nenhum = resolver_formato_local_letra(
            {}, config, SECAO
        )
        estado.formato_letra = formato
        estado.local_letra = local
        from qobuz_dl.settings import resolver_lyrics_translation_layout

        estado.layout_traducao = resolver_lyrics_translation_layout({}, config, SECAO)
        if nenhum:
            estado.letras = False
    except Exception:  # ErroConfig: erro claro fica p/ comandos/doctor
        estado.formato_letra, estado.local_letra = "lrc", "embutida"
        estado.layout_traducao = "juntas"
    estado.traducao = estado.get_bool("fetch_translation", True)
    estado.traducao_automatica = estado.get_bool("lyrics_auto_translation", False)
    # Regra absoluta: false antigo não reabre plain; o assistente
    # normaliza p/ true ao salvar (sem tocar no resto do config).
    estado.so_sincronizadas = True
    try:
        estado.paralelos = min(16, max(1, int(estado.get("max_workers", "3"))))
    except ValueError:
        estado.paralelos = 3
    layout = estado.get("interactive_layout", "auto").strip().lower()
    estado.layout = layout if layout in ui.LAYOUTS_INTERATIVOS else "auto"
    return estado


# ---------------------------------------------------------------------------
# Etapa 1: cor de destaque (seletor do ultra-core, título da etapa)
# ---------------------------------------------------------------------------


def escolher_cor(atual: str = "") -> str:
    """Seletor de ``accent_color`` do ultra-core, já no desenho das etapas.

    Presets + RGB personalizado + preview escuro/claro; Enter mantém o
    preset atual quando a cor já é um deles. A cor escolhida já vale na
    sessão para as etapas seguintes.
    """
    from ultra_core.ui import PRESETS_ACCENT
    from ultra_core.ui.cor import escolher_accent

    from qobuz_dl import color as _color

    atual_idx = next(
        (i for i, preset in enumerate(PRESETS_ACCENT, 1) if preset.rgb == atual),
        0,
    )
    escolha: dict[str, Any] = {}

    def ler(prompt: str) -> str:
        texto = prompt.strip().rstrip(":").strip()
        if prompt.startswith("Escolha"):
            if atual_idx:
                texto = texto.replace(
                    "[Enter = 1 padrão]", f"[Enter = {atual_idx} atual]"
                )
            resposta = _perguntar("", texto) or str(atual_idx or 1)
            if resposta.isdigit() and 1 <= int(resposta) <= len(PRESETS_ACCENT):
                escolha["idx"] = int(resposta)
            return resposta
        if prompt.startswith(" Código RGB"):
            resposta = _perguntar("", texto)
            bruto = resposta.replace(",", ";").replace(" ", ";")
            partes = [x for x in bruto.split(";") if x]
            if len(partes) == 3 and all(
                x.isdigit() and 0 <= int(x) <= 255 for x in partes
            ):
                escolha["rgb"] = ";".join(str(int(x)) for x in partes)
            return resposta
        if prompt.startswith(" Confirmar"):
            resposta = _perguntar("", texto)
            if resposta.strip().lower() == "não":
                return ""  # histórico: só n/nao/no recomeçam no núcleo
            return resposta
        return _perguntar("", texto)

    def escrever(texto: str) -> None:
        for linha in texto.splitlines():
            limpa = linha.strip()
            if limpa.startswith("[ COR DE DESTAQUE"):
                _titulo_etapa(1, "COR DE DESTAQUE")
            elif limpa.startswith("Aparece em nomes de faixas"):
                ui.emit_always("    Aparece em comandos, títulos e rótulos.")
                ui.emit_always("    As explicações ficam na cor padrão do terminal.")
            elif (
                not _color.COLOR_ON
                and linha[:1] == " "
                and linha[1:4].strip().isdigit()
            ):
                idx = int(linha[1:4])
                ui.emit_always(f" {idx:2}. {PRESETS_ACCENT[idx - 1].nome}")
            elif limpa.startswith("Cor salva:"):
                # A linha final histórica, em verde com a amostra da cor.
                from qobuz_dl.color import ACCENT_PRESETS, OFF

                nome, _rgb, escape = ACCENT_PRESETS[escolha.get("idx", 1) - 1]
                if _rgb is None:  # personalizada: escape do RGB digitado
                    r, g, b = escolha.get("rgb", "95;168;211").split(";")
                    escape = ui.c(f"\033[38;2;{r};{g};{b}m")
                ui.emit_always(
                    f" {ui.colorir_rotulo('Cor salva:')} {escape}━━ {nome.strip()}{OFF}"
                )
            else:
                ui.emit_always(linha)

    try:
        escolhida = escolher_accent(
            ler=ler,
            escrever=escrever,
            cor=ui.color_enabled(),
            largura=ui.raw_width(),
        )
    except (EOFError, KeyboardInterrupt) as exc:
        raise _Interrompido from exc
    if escolhida:
        ui.configure(accent=escolhida)
    return escolhida


def _nome_cor(rgb: str) -> str:
    from ultra_core.ui import PRESETS_ACCENT

    from qobuz_dl.ui.color import normalizar_accent

    bruto = (rgb or "").strip()
    if not bruto:
        return "Azul Aço (padrão)"
    canonico = normalizar_accent(bruto)
    if canonico is None:
        # Inválido não bloqueia: o resumo diz a verdade (vale a padrão).
        return f"inválida ({bruto}) -- vale a padrão"
    for preset in PRESETS_ACCENT:
        if preset.rgb == canonico:
            return preset.nome.replace(" (padrão)", "").strip()
    if bruto != canonico:
        return f"{bruto} ({canonico})"
    return f"Personalizada ({canonico})"


# ---------------------------------------------------------------------------
# Etapa 2: login embutido
# ---------------------------------------------------------------------------


def _store(estado: _Estado) -> _auth.CredentialStore:
    """Store desta conta/perfil; a leitura também enxerga o keyring mesmo
    se o INI desliga o keyring (login antigo não some da etapa 2)."""
    _keyring: Any = None
    try:
        import keyring as _keyring_module

        _keyring = _keyring_module
    except Exception:
        pass  # keyring é opcional (a-Shell): sem ele, vale o arquivo 0600
    return _auth.CredentialStore(
        _auth.caminho_credentials(estado.config_file),
        use_keyring=(
            not _auth.resolver_disable_keyring(estado.config, SECAO)
            or not _auth.is_ios()
        ),
        keyring_module=_keyring,
    )


def _login_existente(estado: _Estado) -> Optional[_auth.Credentials]:
    try:
        creds = _store(estado).load()
    except Exception:
        creds = None
    if creds is not None and creds.tem_login:
        return creds
    segredos = _auth.segredos_do_ini(estado.config, SECAO)
    if segredos.token or segredos.password:
        return _auth.Credentials(
            user_auth_token=segredos.token,
            genius_token=segredos.genius_token,
            password=segredos.password,
            auth_method=estado.metodo_login,
        )
    return None


def _idioma_do_perfil(perfil: Any) -> str:
    if not isinstance(perfil, dict):
        return ""
    conta = perfil.get("user", perfil)
    if isinstance(conta, dict):
        codigo = conta.get("language_code")
        if isinstance(codigo, str) and codigo.strip():
            return codigo.strip().lower()
    return ""


async def _obter_oauth() -> tuple[dict[str, str], dict[str, Any]]:
    """OAuth validado, sem gravar nada (o miolo de sempre do cli)."""
    from qobuz_dl.cli import _obter_oauth_validado

    accent = _escape_accent() or None
    return await _obter_oauth_validado(confirm=True, accent=accent)


async def _validar_manual(
    email: str, token: str
) -> tuple[str, list[str], dict[str, Any]]:
    """Bundle do Web Player + teste de login. Devolve (app_id, secrets, perfil).

    Levanta exceção em qualquer falha: quem chama oferece tentar de novo,
    trocar para OAuth ou seguir sem login -- sem salvar credencial quebrada.
    """
    from qobuz_dl.bundle import Bundle
    from qobuz_dl.qopy import Client

    ui.emit_always("")
    ui.step("Obtendo credenciais da API via bundle.js. Por favor, aguarde...")
    bundle = await Bundle.create()
    app_id = str(bundle.get_app_id())
    secrets = [s for s in bundle.get_secrets().values() if s]
    if not app_id or not secrets:
        raise RuntimeError("O bundle não retornou credenciais utilizáveis.")
    ui.step("Testando login com o e-mail e o token informados...")
    cliente = await Client.create(email, "", app_id, secrets, user_auth_token=token)
    try:
        perfil = getattr(cliente, "user_info", {}) or {}
        if not _idioma_do_perfil(perfil):
            try:
                bruto = await cliente.api_call(
                    "user/get",
                    _request_timeout=httpx.Timeout(8.0, connect=3.0),
                    _max_attempts=1,
                )
                if isinstance(bruto, dict) and _idioma_do_perfil(bruto):
                    perfil = bruto
            except Exception:
                pass  # idioma é bônus: sem ele, a tradução não presume pt
        return app_id, secrets, perfil if isinstance(perfil, dict) else {}
    finally:
        await cliente.close()


def _perguntar_armazenamento(estado: _Estado) -> None:
    """Keyring x credentials.json, em português, depois do login válido."""
    if _auth.is_ios():
        estado.set("disable_keyring", "true")
        ui.emit_always("")
        ui.emit_always(
            "No a-Shell não há cofre de senhas: o token fica em "
            "credentials.json (0600), dentro do sandbox do app."
        )
        return
    if estado.armazenamento_definido:
        return
    atual = _auth.resolver_disable_keyring(estado.config, SECAO)
    padrao = "2" if atual else "1"
    ui.emit_always("")
    escolha = _escolha(
        [
            "Onde guardar o token?",
            "",
            "  1  Cofre de senhas do sistema (recomendado)",
            "  2  Arquivo credentials.json (permissão 0600)",
            "     Para Linux sem interface gráfica, Docker e NAS.",
            "",
            f"Escolha (1-2) [Enter = {padrao}]",
        ],
        {"1": "keyring", "2": "arquivo"},
        padrao,
    )
    estado.set("disable_keyring", "true" if escolha == "2" else "false")


def _salvar_login_novo(
    estado: _Estado,
    *,
    token: str,
    metodo: str,
    user_id: str = "",
    display_name: str = "",
) -> str:
    """Grava o login no store (preservando o Genius) e limpa segredo do INI."""
    store = _store(estado)
    # O store precisa respeitar a escolha recém-feita de armazenamento.
    store.use_keyring = not _auth.resolver_disable_keyring(estado.config, SECAO)
    atuais = store.load() or _auth.Credentials()
    novas = dataclasses.replace(
        atuais,
        user_auth_token=token,
        password="",
        auth_method=metodo,
        user_id=user_id or atuais.user_id,
        display_name=display_name or atuais.display_name,
    )
    onde = store.save(novas)
    _auth.limpar_segredos_ini(estado.config, SECAO)
    return onde


def _mostrar_login_feito(estado: _Estado, onde: str) -> None:
    ui.emit_always("")
    ui.ok("Login feito.")
    conta = estado.email or "conta Qobuz"
    detalhes = [conta]
    if estado.idioma_detectado and estado.idioma_conta:
        detalhes.append(f"idioma {estado.idioma_conta}")
    detalhes.append(
        "pelo navegador" if estado.metodo_login == "oauth" else "pelo Web Player"
    )
    ui.emit_always("    " + _rotulo("Conta: " + " · ".join(detalhes)))
    onde_txt = "cofre de senhas do sistema" if onde == "keyring" else onde
    ui.emit_always("    " + _rotulo(f"Token salvo em: {onde_txt}"))


async def _tentar_oauth(
    estado: _Estado,
    obter_oauth: Callable[[], Awaitable[tuple[dict[str, str], dict[str, Any]]]],
) -> bool:
    """Uma tentativa OAuth. True = login feito e gravado."""
    from qobuz_dl.oauth import OAuthSkipped, OAuthURLError

    try:
        creds, perfil = await obter_oauth()
    except OAuthSkipped:
        ui.emit_always("")
        ui.warn("OAuth pulado.")
        return False
    except (KeyboardInterrupt, EOFError) as exc:
        raise _Interrompido from exc
    except Exception as exc:
        ui.emit_always("")
        if isinstance(exc, OAuthURLError):
            ui.warn(str(exc))
        else:
            ui.warn(f"Não foi possível concluir o OAuth ({type(exc).__name__}).")
        return False
    estado.email = (creds.get("email") or estado.email).strip()
    estado.metodo_login = "oauth"
    idioma = _idioma_do_perfil(perfil)
    if idioma:
        estado.idioma_conta = idioma
        estado.idioma_detectado = True
    estado.set("email", estado.email)
    estado.set("app_id", creds["app_id"])
    estado.set("secrets", creds["app_secret"])
    estado.set("auth_method", "oauth")
    _perguntar_armazenamento(estado)
    onde = _salvar_login_novo(
        estado,
        token=creds["user_auth_token"],
        metodo="oauth",
        user_id=str(creds.get("user_id") or ""),
        display_name=str(creds.get("display_name") or ""),
    )
    _mostrar_login_feito(estado, onde)
    return True


async def _tentar_manual(
    estado: _Estado,
    validar_manual: Callable[
        [str, str], Awaitable[tuple[str, list[str], dict[str, Any]]]
    ],
) -> bool:
    """Uma tentativa e-mail + token do Web Player, validada na etapa."""
    _caixa(
        "LOGIN COM TOKEN DO WEB PLAYER",
        [
            "1  Abra o Qobuz no navegador e entre.",
            "2  Aperte F12 e vá em Application/Storage",
            "   > Local Storage.",
            "3  Copie o valor de token.",
        ],
    )
    ui.emit_always("")
    email = (
        await _perguntar_async(
            f"E-mail da conta Qobuz [{estado.email}]"
            if estado.email
            else "E-mail da conta Qobuz"
        )
    ) or estado.email
    ui.emit_always("")
    token = await _perguntar_async("Token do Web Player")
    if not email or not token:
        ui.emit_always("")
        ui.warn("E-mail e token são necessários para o login manual.")
        return False
    try:
        app_id, secrets, perfil = await validar_manual(email, token)
    except (KeyboardInterrupt, EOFError) as exc:
        raise _Interrompido from exc
    except Exception as exc:
        ui.emit_always("")
        ui.warn(f"Falha ao logar com este e-mail/token ({type(exc).__name__}).")
        return False
    estado.email = email
    estado.metodo_login = "web_player"
    idioma = _idioma_do_perfil(perfil)
    if idioma:
        estado.idioma_conta = idioma
        estado.idioma_detectado = True
    estado.set("email", email)
    estado.set("app_id", app_id)
    estado.set("secrets", ",".join(secrets))
    estado.set("auth_method", "web_player")
    _perguntar_armazenamento(estado)
    onde = _salvar_login_novo(estado, token=token, metodo="web_player")
    _mostrar_login_feito(estado, onde)
    return True


async def _etapa_login(
    estado: _Estado,
    *,
    obter_oauth: Callable[[], Awaitable[tuple[dict[str, str], dict[str, Any]]]],
    validar_manual: Callable[
        [str, str], Awaitable[tuple[str, list[str], dict[str, Any]]]
    ],
) -> None:
    _titulo_etapa(2, "LOGIN")
    existente = _login_existente(estado)
    if existente is not None:
        estado.genius_existente = bool(existente.genius_token)
        metodo = existente.auth_method or estado.metodo_login
        metodo_txt = "pelo navegador" if metodo == "oauth" else "pelo Web Player"
        quem = estado.email or existente.display_name or "conta Qobuz"
        ui.emit_always(f"Você já está logado ({quem}, {metodo_txt}).")
        ui.emit_always("")
        if _sim_nao("Manter este login? [Enter = sim, n = trocar]"):
            estado.metodo_login = metodo
            return
        ui.emit_always("")
    while True:
        escolha = _escolha(
            [
                "Como você quer entrar na sua conta Qobuz?",
                "",
                "  1  Pelo navegador (OAuth, recomendado)",
                "     Abre o site do Qobuz e volta sozinho.",
                "  2  Com e-mail e token do Web Player",
                "     Para quando o OAuth não funciona.",
                "  3  Pular por enquanto",
                "     Você configura o resto e entra depois com: "
                + _accent("qobuz-dl login"),
                "",
                "Escolha (1-3) [Enter = 1]",
            ],
            {"1": "oauth", "2": "manual", "3": "pular"},
            "1",
        )
        ui.emit_always("")
        if escolha == "3":
            estado.metodo_login = ""
            ui.emit_always(
                "Sem login por enquanto. Para entrar depois: "
                + _accent("qobuz-dl login")
            )
            return
        feito = (
            await _tentar_oauth(estado, obter_oauth)
            if escolha == "1"
            else await _tentar_manual(estado, validar_manual)
        )
        if feito:
            return
        # Falhou: tentar de novo (volta à escolha, podendo trocar de
        # método) ou seguir sem login -- nunca salva credencial quebrada.
        ui.emit_always("")
        if not _sim_nao(
            "Tentar de novo ou trocar de método? [Enter = sim, n = seguir sem login]"
        ):
            estado.metodo_login = ""
            return
        ui.emit_always("")


# ---------------------------------------------------------------------------
# Etapas 3-6
# ---------------------------------------------------------------------------


def _etapa_pasta(estado: _Estado) -> None:
    _titulo_etapa(3, "PASTA DE DOWNLOADS")
    ui.emit_always("Onde os álbuns baixados vão ficar?")
    ui.emit_always("")
    while True:
        valor = _perguntar(f"Pasta [{estado.pasta}]") or estado.pasta
        try:
            ensure_directory_ready(valor)
        except DirectoryNotUsable as erro:
            ui.emit_always("")
            ui.warn(str(erro))
            ui.emit_always("")
            continue
        # No iOS, ~/... vira Documents/... já no config gravado: o
        # resumo da etapa mostra a pasta de verdade, não a do container.
        corrigida = corrigir_caminho_ios(valor)
        estado.pasta = corrigida if corrigida != expandir_se_possivel(valor) else valor
        return


def _etapa_qualidade(estado: _Estado) -> None:
    _titulo_etapa(4, "QUALIDADE")
    linhas = [f"  {codigo:<3} {nome}" for codigo, nome in QUALIDADES.items()]
    estado.qualidade = _escolha(
        [*linhas, "", f"Qualidade [Enter = {estado.qualidade}]"],
        dict.fromkeys(QUALIDADES, ""),
        estado.qualidade,
    )


def _exemplo(formato: str, valores: dict[str, str]) -> str:
    try:
        texto = string.Formatter().vformat(formato, (), _Exemplo(valores))
    except (ValueError, KeyError, IndexError):
        return formato
    # Preview igual ao nome real: "({version})" sem versão some
    # sem "()" nem espaço duplo.
    texto = texto.replace("()", "").replace("[]", "")
    return " ".join(texto.split()).strip()


class _Exemplo(dict):
    def __missing__(self, chave: str) -> str:
        return "{" + chave + "}"


def _formato(pergunta: str, atual: str, valores: dict[str, str]) -> str:
    while True:
        valor = (
            _perguntar(
                pergunta,
                "  " + _rotulo(f"Atual: {atual}"),
                "  " + _rotulo(f"Exemplo: {_exemplo(atual, valores)}"),
            )
            or atual
        )
        ruins: list[str] = []
        try:
            for _texto, campo, _spec, _conv in string.Formatter().parse(valor):
                if campo is None:
                    continue
                base = campo.split(":")[0].split("!")[0].split(".")[0].split("[")[0]
                if base not in _PLACEHOLDERS and base not in ruins:
                    ruins.append(base)
        except ValueError as exc:
            ui.emit_always("")
            ui.warn(f"Formato inválido: {exc}")
            ui.emit_always("")
            continue
        if valor.strip() and not ruins:
            ui.emit_always("")
            return valor
        ui.emit_always("")
        if ruins:
            ui.warn(
                "Placeholder desconhecido: "
                + ", ".join("{" + r + "}" for r in ruins)
                + ". Válidos: "
                + ", ".join(sorted(_PLACEHOLDERS))
            )
        else:
            ui.warn("O formato não pode ficar vazio.")
        ui.emit_always("")


def _etapa_nomes(estado: _Estado) -> None:
    _titulo_etapa(5, "NOMES DAS PASTAS E FAIXAS")
    estado.formato_pasta = _formato(
        "Formato da pasta do álbum", estado.formato_pasta, _EXEMPLO_PASTA
    )
    estado.formato_faixa = _formato(
        "Formato da faixa", estado.formato_faixa, _EXEMPLO_FAIXA
    )


def _etapa_preferencias(estado: _Estado) -> None:
    _titulo_etapa(6, "PREFERÊNCIAS")
    estado.letras = _sim_nao(
        "Baixar letras junto com as faixas? (s/n) "
        f"[Enter = {'s' if estado.letras else 'n'}]",
        padrao_sim=estado.letras,
    )
    ui.emit_always("")
    if estado.letras:
        formatos = {"1": "lrc", "2": "ttml", "3": "ambos"}
        padrao_formato = next(
            (n for n, v in formatos.items() if v == estado.formato_letra), "1"
        )
        escolha = _escolha(
            [
                "Formato da letra:",
                "  1. LRC (principal intercalada original + tradução)",
                "  2. TTML (tradução no cabeçalho, palavra por palavra)",
                "  3. Ambos (LRC e TTML)",
                f"  [Enter = {padrao_formato}]",
            ],
            formatos,
            padrao_formato,
        )
        estado.formato_letra = formatos[escolha]
        ui.emit_always("")
        locais = {"1": "embutida", "2": "arquivo", "3": "ambos"}
        padrao_local = next(
            (n for n, v in locais.items() if v == estado.local_letra), "1"
        )
        escolha = _escolha(
            [
                "Onde gravar a letra:",
                "  1. Embutida no arquivo de áudio",
                "  2. Arquivo separado (.lrc/.ttml ao lado)",
                "  3. Ambos (embutida e arquivo separado)",
                f"  [Enter = {padrao_local}]",
            ],
            locais,
            padrao_local,
        )
        estado.local_letra = locais[escolha]
        estado.salvar_lrc = estado.local_letra in ("arquivo", "ambos")
        ui.emit_always("")
        if estado.idioma_detectado and estado.idioma_conta:
            estado.traducao = _sim_nao(
                f"Incluir a tradução das letras em {estado.idioma_conta}? (s/n) "
                f"[Enter = {'s' if estado.traducao else 'n'}]",
                padrao_sim=estado.traducao,
            )
        else:
            # Sem login/idioma detectado: não presume pt.
            estado.traducao = _sim_nao(
                "Incluir a tradução das letras? (s/n) [Enter = n]",
                padrao_sim=False,
            )
        ui.emit_always("")
        if estado.traducao:
            # Desenho aprovado: padrão Não, aviso explícito antes.
            ui.emit_always(
                "  Tradução automática usa o Google Tradutor web não oficial:"
            )
            ui.emit_always("  as linhas da letra são enviadas ao Google e ela só entra")
            ui.emit_always("  quando nenhuma fonte traz tradução humana.")
            estado.traducao_automatica = _sim_nao(
                "Tradução automática: [ Não ] Sim (s/n) "
                f"[Enter = {'s' if estado.traducao_automatica else 'n'}]",
                padrao_sim=estado.traducao_automatica,
            )
            ui.emit_always("")
        else:
            estado.traducao_automatica = False
        if estado.traducao:
            layouts = {"1": "juntas", "2": "separadas"}
            padrao_layout = next(
                (n for n, v in layouts.items() if v == estado.layout_traducao),
                "1",
            )
            escolha = _escolha(
                [
                    "Layout da tradução:",
                    "  1. Juntas: original + tradução intercalados em "
                    "LYRICS, mesmo timestamp (Neutron; padrão)",
                    "  2. Separadas: LYRICS só original e LYRICS-<LANG> "
                    "só tradução (aviso: nenhum player comum lê o "
                    "campo; tradução invisível na maioria)",
                    f"  [Enter = {padrao_layout}]",
                ],
                layouts,
                padrao_layout,
            )
            estado.layout_traducao = layouts[escolha]
            ui.emit_always("")
        linhas = ["Token do Genius (opcional)"]
        if estado.genius_existente:
            linhas.append("  Já há um token salvo; Enter mantém.")
        linhas += [
            "  Só é usado quando nenhum outro provedor acha a letra.",
            "  Pegue em genius.com/api-clients. Enter pula.",
        ]
        estado.genius_token = _perguntar(*linhas)
        ui.emit_always("")
    while True:
        bruto = _perguntar(
            "Downloads ao mesmo tempo (1 a 16)",
            "  1 baixa um por vez, com barra de progresso.",
            "  Mais que 1 baixa em paralelo, com a árvore de faixas. "
            f"[Enter = {estado.paralelos}]",
        ) or str(estado.paralelos)
        if bruto.isdigit() and 1 <= int(bruto) <= 16:
            estado.paralelos = int(bruto)
            break
        ui.emit_always("")
        ui.warn("Digite um número de 1 a 16.")
        ui.emit_always("")
    ui.emit_always("")
    while True:
        layout = (
            (
                _perguntar(
                    "Layout da busca interativa: auto, cartao, compacto ou "
                    f"tabela [Enter = {estado.layout}]"
                )
                or estado.layout
            )
            .strip()
            .lower()
        )
        if layout in ui.LAYOUTS_INTERATIVOS:
            estado.layout = layout
            break
        ui.emit_always("")
        ui.warn("Digite auto, cartao, compacto ou tabela.")
        ui.emit_always("")


# ---------------------------------------------------------------------------
# Boas-vindas, resumo e o assistente inteiro
# ---------------------------------------------------------------------------


def _boas_vindas(retomando: int) -> None:
    linhas: list[str] = []
    nome_perfil = perfil.nome_ativo()
    if nome_perfil:
        linhas.append(_rotulo(f"Perfil: {nome_perfil} (novo)"))
        linhas.append("")
    linhas.append("São 6 etapas rápidas:")
    linhas.append("")
    for numero, nome in (
        (1, "Cor de destaque"),
        (2, "Login na sua conta Qobuz"),
        (3, "Pasta de downloads"),
        (4, "Qualidade"),
        (5, "Nomes das pastas e faixas"),
        (6, "Preferências"),
    ):
        linhas.append(f"  {numero}  {nome}")
    linhas.append("")
    linhas.append("Enter aceita o valor sugerido.")
    linhas.append("Ctrl+C sai sem perder o que já foi feito.")
    if retomando:
        linhas.append("")
        linhas.append(
            f"Retomando da etapa {retomando}: cor e login já feitos não se repetem."
        )
    _caixa("QOBUZ-DL-ULTRA · PRIMEIRA CONFIGURAÇÃO", linhas)
    ui.emit_always("")
    if not _sim_nao("Começar? [Enter = sim]"):
        raise _Interrompido


def _resumo(estado: _Estado) -> bool:
    if estado.metodo_login:
        login_txt = estado.email or "conta Qobuz"
        login_txt += " · " + (
            "OAuth" if estado.metodo_login == "oauth" else "Web Player"
        )
    else:
        login_txt = "depois, com " + _accent("qobuz-dl login")
    if estado.letras:
        letras_txt = f"sim ({estado.formato_letra} em {estado.local_letra})"
        if estado.traducao and estado.idioma_conta:
            letras_txt += f", com tradução em {estado.idioma_conta}"
        elif estado.traducao:
            letras_txt += ", com tradução"
        if estado.traducao and estado.traducao_automatica:
            letras_txt += " (automática opt-in)"
        if estado.traducao:
            letras_txt += f", tradução {estado.layout_traducao}"
        if estado.so_sincronizadas:
            letras_txt += ", só sincronizadas"
    else:
        letras_txt = "não"
    genius_txt = (
        "configurado" if estado.genius_token or estado.genius_existente else "não"
    )
    pares = [
        ("Cor:", _nome_cor(estado.get("accent_color"))),
        ("Login:", login_txt),
        ("Pasta:", estado.pasta),
        (
            "Qualidade:",
            f"{estado.qualidade} = " + QUALIDADES[estado.qualidade].split(" (")[0],
        ),
        ("Nomes:", _exemplo(estado.formato_pasta, _EXEMPLO_PASTA)),
        ("Letras:", letras_txt),
        ("Genius:", genius_txt),
        ("Paralelos:", str(estado.paralelos)),
        ("Layout:", estado.layout),
    ]
    linhas = [f"{_accent(rotulo.ljust(12))}{valor}" for rotulo, valor in pares]
    ui.emit_always("")
    _caixa("RESUMO", linhas)
    ui.emit_always("")
    return _sim_nao("Salvar esta configuração? [Enter = sim, n = sair sem salvar]")


def _aplicar_respostas(estado: _Estado) -> None:
    """Grava as respostas das etapas 3-6 + silenciosas no config (memória)."""
    estado.set("directory", estado.pasta)
    estado.set("default_quality", estado.qualidade)
    estado.set("folder_format", estado.formato_pasta)
    estado.set("track_format", estado.formato_faixa)
    estado.set("lyrics", "true" if estado.letras else "false")
    estado.set("fetch_lyrics", "true" if estado.letras else "false")
    # Só sincronizada é regra absoluta: sempre true.
    estado.set("only_synced_lyrics", "true")
    estado.set("lyrics_format", estado.formato_letra)
    estado.set("lyrics_location", estado.local_letra)
    estado.set("lyrics_translation_layout", estado.layout_traducao)
    embutir = estado.letras and estado.local_letra in ("embutida", "ambos")
    arquivo = estado.letras and estado.local_letra in ("arquivo", "ambos")
    estado.set("embed_lyrics", "true" if embutir else "false")
    estado.set("save_lrc", "true" if arquivo else "false")
    estado.set("no_lrc_files", "false" if arquivo else "true")
    estado.set(
        "fetch_translation",
        "true" if (estado.letras and estado.traducao) else "false",
    )
    estado.set(
        "lyrics_auto_translation",
        "true"
        if (estado.letras and estado.traducao and estado.traducao_automatica)
        else "false",
    )
    if estado.idioma_conta:
        estado.set("account_language", estado.idioma_conta)
        # Preferência de tradução explícita nunca é sobrescrita pelo
        # idioma da conta; sem ela, nasce do idioma da conta (pt vira
        # pt-BR, o padrão do programa).
        if not estado.get("lyrics_translation_lang").strip():
            estado.set(
                "lyrics_translation_lang",
                "pt-BR"
                if estado.idioma_conta in ("pt", "pt-br")
                else estado.idioma_conta,
            )
    estado.set("max_workers", str(estado.paralelos))
    estado.set("interactive_layout", estado.layout)
    estado.set("email", estado.email)
    if estado.metodo_login:
        estado.set("auth_method", estado.metodo_login)
    _completar_minimo(estado.config)
    estado.config.remove_option(SECAO, CHAVE_INCOMPLETO)


def _proximos_passos(config_file: str) -> None:
    ui.emit_always("")
    ui.ok(f"Configuração salva em {config_file}")
    ui.emit_always("")
    ui.emit_always(_rotulo("Próximos passos:"))
    for comando, texto in (
        ("qobuz-dl search pink floyd", "procura e baixa pelo menu"),
        ("qobuz-dl dl <URL do Qobuz>", "baixa direto pelo link"),
        ("qobuz-dl doctor", "confere se está tudo certo"),
    ):
        ui.emit_always(f"  {_accent(comando.ljust(30))}{texto}")


async def executar(
    config_file: str,
    *,
    obter_oauth: Optional[
        Callable[[], Awaitable[tuple[dict[str, str], dict[str, Any]]]]
    ] = None,
    validar_manual: Optional[
        Callable[[str, str], Awaitable[tuple[str, list[str], dict[str, Any]]]]
    ] = None,
    escolher_cor_fn: Optional[Callable[[str], str]] = None,
) -> int:
    """Roda o assistente de 6 etapas. 0 = salvo, 130 = interrompido."""
    retomando = etapa_pendente(config_file)
    estado = _carregar_estado(config_file)
    cor_atual = estado.get("accent_color").strip()
    if cor_atual:
        ui.configure(accent=cor_atual)
    try:
        _boas_vindas(retomando)
        if retomando <= 1:
            escolher = escolher_cor_fn or escolher_cor
            try:
                cor = escolher(cor_atual)
            except (EOFError, KeyboardInterrupt) as exc:
                raise _Interrompido from exc
            if cor:
                estado.set("accent_color", cor)
                ui.configure(accent=cor)
            _gravar_parcial(estado.config, config_file, proxima_etapa=2)
        if retomando <= 2:
            await _etapa_login(
                estado,
                obter_oauth=obter_oauth or _obter_oauth,
                validar_manual=validar_manual or _validar_manual,
            )
            if estado.idioma_conta:
                estado.set("account_language", estado.idioma_conta)
            _gravar_parcial(estado.config, config_file, proxima_etapa=3)
        else:
            # Retomada depois do login: reconhece o que já está salvo
            # para o resumo/Genius, sem pedir login de novo.
            existente = _login_existente(estado)
            if existente is not None:
                estado.genius_existente = bool(existente.genius_token)
                estado.metodo_login = existente.auth_method or estado.metodo_login
            else:
                estado.metodo_login = ""
        _etapa_pasta(estado)
        _etapa_qualidade(estado)
        _etapa_nomes(estado)
        _etapa_preferencias(estado)
        if not _resumo(estado):
            ui.emit_always("")
            ui.info(
                "Nada mais foi salvo. Cor e login já feitos ficam "
                "guardados; rode qobuz-dl -r para continuar."
            )
            return 130
        _aplicar_respostas(estado)
        if estado.genius_token:
            # Genius segue o mesmo store do login; se a gravação falhar,
            # o config.ini salva mesmo assim e o token não vai para o INI.
            try:
                store = _store(estado)
                store.use_keyring = not _auth.resolver_disable_keyring(
                    estado.config, SECAO
                )
                atuais = store.load() or _auth.Credentials()
                store.save(
                    dataclasses.replace(atuais, genius_token=estado.genius_token)
                )
                _auth.limpar_segredos_ini(estado.config, SECAO)
            except OSError as exc:
                ui.warn(
                    "Não foi possível salvar o token do Genius "
                    f"({type(exc).__name__}); ele não foi gravado."
                )
        _gravar_config(estado.config, config_file)
        ui.configure(layout_interativo=estado.layout)
        _proximos_passos(config_file)
        return 0
    except _Interrompido:
        ui.emit_always("")
        ui.warn("Configuração interrompida. Rode qobuz-dl -r para continuar.")
        return 130


__all__ = [
    "CHAVE_INCOMPLETO",
    "QUALIDADES",
    "escolher_cor",
    "etapa_pendente",
    "executar",
]
