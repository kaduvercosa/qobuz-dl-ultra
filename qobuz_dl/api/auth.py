# ==============================================================================
# MÓDULO: auth.py (QOBUZ-DL-ULTRA)
# DESCRIÇÃO: Onde o login mora -- o mesmo modelo do tidal-dl-ultra
#   (`tidal_dl/auth.py`): um `Credentials` gravado no keyring do sistema
#   quando ele existe e `disable_keyring` está desligado, senão em
#   `credentials.json` (permissão 0600) ao lado do config.ini. No a-Shell
#   não há keyring: o arquivo dentro do sandbox do app é o caminho normal,
#   e por isso o padrão de `disable_keyring` lá é ligado (igual ao tidal).
#
# DECISÕES:
#   - O config.ini NÃO guarda mais segredo: `user_auth_token`, `user_token`,
#     `auth_token`, `genius_token` e `password` antigos são migrados na
#     primeira leitura (`migrar_do_ini`) e removidos do INI. E-mail, app_id,
#     secrets (par da aplicação) e auth_method continuam no INI: não são o
#     login da pessoa e outros pontos (fila, doctor, ajustes do iCloud) os
#     leem de lá.
#   - Migração sem perder login: primeiro grava no destino novo e relê para
#     conferir; só então limpa o INI (reescrita atômica 0600, com backup
#     redigido `config.ini.bak-migracao`). Se qualquer passo falhar, o INI
#     fica como estava e o login continua valendo de lá.
#   - O keyring antigo guardava chaves soltas (`auth_token`/`genius_token`
#     no serviço `qobuz-dl`, ou `qobuz-dl:<perfil>`); a leitura aceita esse
#     formato e a próxima gravação o substitui pelo item único
#     `credentials` (JSON), apagando as chaves soltas.
#   - `disable_keyring = true` significa "arquivo 0600", não "texto puro no
#     config.ini" (era o comportamento antigo). Sem backend de keyring, a
#     gravação cai para o arquivo SEM virar a chave no INI (igual ao tidal).
#   - Segredo nunca vai para log nem mensagem: erros citam só o tipo.
#
# ONDE PROCURAR quando precisar mexer em algo:
#   - Formato gravado            -> `Credentials`
#   - Keyring x arquivo          -> `CredentialStore`
#   - Migração do config.ini     -> `migrar_do_ini` / `backup_redigido`
#   - Padrão do disable_keyring  -> `resolver_disable_keyring`
# ==============================================================================
from __future__ import annotations

import configparser
import json
import logging
import os
import re
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Callable, Mapping, Optional

from qobuz_dl.configuracao import perfil
from qobuz_dl.downloads.fileio import replace_atomic

logger = logging.getLogger(__name__)

ENV_DISABLE_KEYRING = "QOBUZ_DL_DISABLE_KEYRING"
KEYRING_SERVICE = "qobuz-dl"  # base; com --perfil NOME vira "qobuz-dl:NOME"
_CHAVE_KEYRING = "credentials"
_CHAVES_KEYRING_ANTIGAS = ("auth_token", "genius_token")
# Aviso "keyring indisponível, usando arquivo" uma vez por processo.
_AVISOU_SEM_KEYRING = False

# Chaves do config.ini que guardavam segredo e migram para cá.
CHAVES_SEGREDO_INI = (
    "user_auth_token",
    "user_token",
    "auth_token",
    "genius_token",
    "password",
)
# Ordem de leitura do token no INI antigo (a mesma de sempre).
_CHAVES_TOKEN_INI = ("user_auth_token", "user_token", "auth_token")

# Um token de sessão do Qobuz tem bem mais de 60 caracteres; uma senha, não.
# É o mesmo limite que `qopy.Client.auth` usa para tratar o segundo argumento
# como token em vez de senha.
TAMANHO_MINIMO_TOKEN = 60

_VERDADEIROS = {"1", "true", "yes", "y", "on", "sim", "s"}
_FALSOS = {"0", "false", "no", "n", "off", "nao", "não", ""}


def is_ios(ambiente: Optional[Mapping[str, str]] = None) -> bool:
    """True em iOS/iPadOS (a-Shell): $HOME dentro de Containers/Data/Application.

    Mesma detecção do tidal-dl-ultra (`tidal_dl.utils.is_ios`), trocando só o
    prefixo da variável.
    """
    env = os.environ if ambiente is None else ambiente
    if env.get("QOBUZ_DL_IOS_HOME"):
        return True
    return "Containers/Data/Application" in env.get("HOME", "")


def _bool_texto(valor: Any) -> Optional[bool]:
    """Texto de config/ambiente -> bool; None se não dá para entender."""
    texto = str(valor if valor is not None else "").strip().lower()
    if texto in _VERDADEIROS:
        return True
    if texto in _FALSOS:
        return False
    return None


def resolver_disable_keyring(
    config: Optional[configparser.ConfigParser] = None,
    section: str = "qobuz",
    ambiente: Optional[Mapping[str, str]] = None,
) -> bool:
    """`disable_keyring` efetivo: ambiente > config.ini > padrão da plataforma.

    O padrão é o mesmo do tidal: ligado no iOS/a-Shell (sem keyring lá,
    o login vai para o `credentials.json` 0600), desligado no resto.
    Valor ilegível no ambiente ou no INI cai para a próxima fonte.
    """
    env = os.environ if ambiente is None else ambiente
    do_ambiente = _bool_texto(env.get(ENV_DISABLE_KEYRING))
    if env.get(ENV_DISABLE_KEYRING) is not None and do_ambiente is not None:
        return do_ambiente
    if config is not None:
        bruto = _get_ini(config, section, "disable_keyring")
        if bruto is not None:
            do_ini = _bool_texto(bruto)
            if do_ini is not None:
                return do_ini
    return is_ios(env)


def caminho_credentials(config_file: str) -> str:
    """`credentials.json` ao lado do config.ini (mesma pasta/perfil)."""
    return os.path.join(
        os.path.dirname(os.path.abspath(config_file)), "credentials.json"
    )


# ---------------------------------------------------------------------------
# Credenciais
# ---------------------------------------------------------------------------


@dataclass
class Credentials:
    """O login da pessoa (nunca o par app_id/secrets da aplicação)."""

    user_auth_token: str = ""
    genius_token: str = ""
    password: str = ""
    auth_method: str = ""  # oauth | web_player (como no config.ini)
    user_id: str = ""
    display_name: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def tem_login(self) -> bool:
        return bool(self.user_auth_token or self.password)

    @classmethod
    def from_dict(cls, dados: Any) -> "Credentials":
        if not isinstance(dados, dict):
            return cls()
        return cls(
            user_auth_token=str(
                dados.get("user_auth_token") or dados.get("access_token") or ""
            ),
            genius_token=str(dados.get("genius_token") or ""),
            password=str(dados.get("password") or ""),
            auth_method=str(dados.get("auth_method") or ""),
            user_id=str(dados.get("user_id") or ""),
            display_name=str(dados.get("display_name") or ""),
            extra=dict(dados.get("extra") or {}),
        )

    def to_dict(self) -> dict:
        return asdict(self)


def _gravar_arquivo_0600(path: str, texto: str) -> None:
    """Grava atômico (tmp + replace) já nascendo 0600, sem janela legível."""
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, mode=0o700, exist_ok=True)
    tmp = f"{path}.tmp-{os.getpid()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        if os.name == "posix":
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(texto)
            fh.flush()
            os.fsync(fh.fileno())
        replace_atomic(tmp, path)
        if os.name == "posix":
            os.chmod(path, 0o600)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass  # limpeza best-effort: o erro original é o que importa
        raise


class CredentialStore:
    """Guarda/lê ``Credentials`` (keyring opcional + arquivo 0600).

    Espelha o `CredentialStore` do tidal-dl-ultra; a diferença é só o
    formato antigo daqui (chaves soltas no keyring), lido na carga e
    apagado na próxima gravação/logout.
    """

    def __init__(
        self,
        path: str,
        *,
        use_keyring: bool = False,
        servico: Optional[str] = None,
        keyring_module: Any = None,
    ):
        self.path = path
        self.use_keyring = use_keyring
        self._servico = servico
        self._keyring_module = keyring_module

    @property
    def servico_keyring(self) -> str:
        """Um item do keyring por perfil de conta (ver perfil.py)."""
        if self._servico is None:
            self._servico = perfil.servico_keyring(KEYRING_SERVICE)
        return self._servico

    def _keyring(self, *, forcar: bool = False) -> Any:
        if not self.use_keyring and not forcar:
            return None
        try:
            if self._keyring_module is not None:
                kr = self._keyring_module
            else:
                import keyring  # noqa: PLC0415 - extra opcional

                kr = keyring
            get_keyring = getattr(kr, "get_keyring", None)
            if callable(get_keyring):
                nome = get_keyring().__class__.__name__.lower()
                if "fail" in nome or "null" in nome:
                    self._avisar_sem_keyring()
                    return None
            return kr
        except Exception:
            # Sem o extra `keyring` (ou sem backend): usa o arquivo 0600,
            # com um aviso claro uma vez por processo -- nunca crash.
            self._avisar_sem_keyring()
            return None

    def _avisar_sem_keyring(self) -> None:
        global _AVISOU_SEM_KEYRING
        if _AVISOU_SEM_KEYRING or not self.use_keyring:
            return
        _AVISOU_SEM_KEYRING = True
        logger.warning(
            "keyring não está disponível (extra opcional); o login fica em "
            "credentials.json (0600). Para usar o cofre do sistema: "
            'pip install "qobuz-dl-ultra[keyring]"; para calar o aviso, '
            "disable_keyring = true no config.ini."
        )

    def save(self, creds: Credentials) -> str:
        """Devolve onde gravou: ``"keyring"`` ou o caminho do arquivo."""
        blob = json.dumps(creds.to_dict(), ensure_ascii=False)
        kr = self._keyring()
        if kr is not None:
            try:
                kr.set_password(self.servico_keyring, _CHAVE_KEYRING, blob)
            except Exception as exc:
                logger.debug(
                    "keyring indisponível (%s); usando arquivo", type(exc).__name__
                )
            else:
                # Não deixa segredo duplicado: nem o arquivo, nem as chaves
                # soltas do formato antigo.
                try:
                    os.remove(self.path)
                except OSError:
                    pass  # arquivo já ausente: o objetivo era não duplicar
                self._apagar_chaves_antigas(kr)
                return "keyring"
        _gravar_arquivo_0600(self.path, blob + "\n")
        return self.path

    def load(self) -> Optional[Credentials]:
        kr = self._keyring()
        if kr is not None:
            try:
                blob = kr.get_password(self.servico_keyring, _CHAVE_KEYRING)
                if blob:
                    creds = Credentials.from_dict(json.loads(blob))
                    if creds.tem_login or creds.genius_token:
                        return creds
            except Exception:
                pass  # keyring ilegível: tenta o arquivo em seguida
        try:
            with open(self.path, encoding="utf-8") as fh:
                creds = Credentials.from_dict(json.load(fh))
            if creds.tem_login or creds.genius_token:
                return creds
        except (OSError, ValueError):
            pass  # sem arquivo ou JSON quebrado: tenta o formato antigo
        if kr is not None:
            # Formato antigo: token/genius em chaves soltas do keyring.
            try:
                antigas = Credentials(
                    user_auth_token=str(
                        kr.get_password(self.servico_keyring, "auth_token") or ""
                    ),
                    genius_token=str(
                        kr.get_password(self.servico_keyring, "genius_token") or ""
                    ),
                )
            except Exception:
                antigas = Credentials()
            if antigas.tem_login or antigas.genius_token:
                return antigas
        return None

    def _apagar_chaves_antigas(self, kr: Any) -> bool:
        removido = False
        for chave in _CHAVES_KEYRING_ANTIGAS:
            try:
                kr.delete_password(self.servico_keyring, chave)
                removido = True
            except Exception:
                pass  # chave antiga ausente ou keyring fora do ar
        return removido

    def delete(self) -> bool:
        """Apaga o login de TODOS os lugares (logout), mesmo com o keyring
        desligado no config: quem pede logout quer o token fora daqui."""
        removed = False
        kr = self._keyring(forcar=True)
        if kr is not None:
            try:
                kr.delete_password(self.servico_keyring, _CHAVE_KEYRING)
                removed = True
            except Exception:
                pass  # item ausente ou keyring fora do ar: segue p/ o arquivo
            removed = self._apagar_chaves_antigas(kr) or removed
        try:
            os.remove(self.path)
            removed = True
        except OSError:
            pass  # arquivo já ausente
        return removed


# ---------------------------------------------------------------------------
# Segredos no config.ini antigo: leitura, migração e limpeza
# ---------------------------------------------------------------------------


def _secoes(config: configparser.ConfigParser, section: str) -> list[str]:
    """A seção em uso e, se ela não for o DEFAULT, também o DEFAULT."""
    return [section] if section == "DEFAULT" else [section, "DEFAULT"]


def _get_ini(
    config: configparser.ConfigParser, section: str, chave: str
) -> Optional[str]:
    """Valor cru da chave na seção (ou no DEFAULT); None se ausente."""
    for secao in _secoes(config, section):
        if secao == "DEFAULT":
            if chave in config.defaults():
                return config.defaults()[chave]
        elif config.has_option(secao, chave):
            return config.get(secao, chave, raw=True)
    return None


def separar_senha_e_token(valor_password: str) -> tuple[str, str]:
    """Separa o que o campo ``password`` do config.ini antigo guardava.

    Versões antigas gravavam o token de sessão no campo ``password``.
    Devolve ``(senha, token_legado)``: se o valor tem cara de token, ele
    sai como ``token_legado`` e a senha fica vazia; senão é senha mesmo.
    """
    valor = (valor_password or "").strip()
    if len(valor) > TAMANHO_MINIMO_TOKEN:
        return "", valor
    return valor, ""


@dataclass
class SegredosIni:
    """Segredos ainda em texto puro no config.ini (valores já aparados)."""

    token: str = ""
    genius_token: str = ""
    password: str = ""

    @property
    def algum(self) -> bool:
        return bool(self.token or self.genius_token or self.password)


def segredos_do_ini(
    config: configparser.ConfigParser, section: str = "qobuz"
) -> SegredosIni:
    """Lê os segredos do INI antigo sem alterar nada."""
    token = ""
    for chave in _CHAVES_TOKEN_INI:
        token = (_get_ini(config, section, chave) or "").strip()
        if token:
            break
    senha, token_legado = separar_senha_e_token(
        _get_ini(config, section, "password") or ""
    )
    return SegredosIni(
        token=token or token_legado,
        genius_token=(_get_ini(config, section, "genius_token") or "").strip(),
        password=senha,
    )


def limpar_segredos_ini(
    config: configparser.ConfigParser, section: str = "qobuz"
) -> list[str]:
    """Remove as chaves de segredo do INI (em memória); devolve as removidas."""
    removidas: list[str] = []
    for secao in _secoes(config, section):
        for chave in CHAVES_SEGREDO_INI:
            if secao == "DEFAULT":
                padroes = config.defaults()
                if chave in padroes:
                    # defaults() devolve o dict interno (mutável) do parser.
                    del padroes[chave]  # type: ignore[attr-defined]
                    removidas.append(chave)
            elif config.remove_option(secao, chave):
                removidas.append(chave)
    return removidas


def backup_redigido(config_file: str) -> Optional[str]:
    """Copia o config.ini para ``<config>.bak-migracao`` SEM os segredos.

    O backup existe para a pessoa conferir o que a reescrita da migração
    fez com o resto do arquivo (o configparser não preserva comentários);
    os valores das chaves de segredo viram ``<redacted>`` para o backup não
    virar uma segunda cópia em texto puro do token. Só cria se ainda não
    existir (o primeiro backup é o do arquivo original). Devolve o caminho
    criado, ou None se já existia/não deu para ler.
    """
    destino = f"{config_file}.bak-migracao"
    if os.path.exists(destino):
        return None
    try:
        with open(config_file, encoding="utf-8") as fh:
            linhas = fh.read().splitlines(keepends=True)
    except OSError:
        return None
    padrao = re.compile(
        r"^(\s*(?:" + "|".join(CHAVES_SEGREDO_INI + ("secrets",)) + r")\s*[=:]).*$",
        re.IGNORECASE,
    )
    texto = "".join(
        padrao.sub(r"\1 <redacted>", linha.rstrip("\r\n"))
        + ("\n" if linha.endswith(("\n", "\r")) else "")
        for linha in linhas
    )
    try:
        _gravar_arquivo_0600(destino, texto)
    except OSError:
        return None
    return destino


@dataclass
class ResultadoMigracao:
    """O que a migração fez (``credenciais`` vale mesmo se o INI não limpou)."""

    credenciais: Credentials
    migrou: bool = False  # segredo saiu do INI
    onde: str = ""  # "keyring" ou caminho do credentials.json
    erro: str = ""  # mensagem pronta, sem segredo


def migrar_do_ini(
    config: configparser.ConfigParser,
    section: str,
    store: CredentialStore,
    *,
    gravar_ini: Callable[[configparser.ConfigParser], None],
    config_file: Optional[str] = None,
) -> ResultadoMigracao:
    """Move os segredos do config.ini antigo para o ``store``, sem perder login.

    Ordem segura: (1) grava no destino novo mesclando com o que já houver
    lá (o valor do INI vence: era ele que a migração antiga também fazia
    vencer, e edição manual no INI é intenção); (2) relê e confere;
    (3) backup redigido; (4) remove as chaves do INI e regrava atômico.
    Falha em qualquer passo deixa o INI como estava e o login valendo --
    ``erro`` explica, sem nunca citar o segredo.
    """
    ini = segredos_do_ini(config, section)
    atuais = store.load() or Credentials()
    if not ini.algum:
        return ResultadoMigracao(credenciais=atuais)
    novas = replace(
        atuais,
        user_auth_token=ini.token or atuais.user_auth_token,
        genius_token=ini.genius_token or atuais.genius_token,
        password=ini.password or atuais.password,
        auth_method=atuais.auth_method
        or (_get_ini(config, section, "auth_method") or "").strip(),
    )
    try:
        onde = store.save(novas)
    except OSError as exc:
        return ResultadoMigracao(
            credenciais=novas,
            erro=(
                "não foi possível guardar o login fora do config.ini "
                f"({type(exc).__name__}); ele continua no config.ini por enquanto."
            ),
        )
    conferidas = store.load()
    if (
        conferidas is None
        or conferidas.user_auth_token != novas.user_auth_token
        or conferidas.genius_token != novas.genius_token
        or conferidas.password != novas.password
    ):
        return ResultadoMigracao(
            credenciais=novas,
            onde=onde,
            erro=(
                "o login gravado fora do config.ini não conferiu na releitura; "
                "nada foi apagado do config.ini."
            ),
        )
    if config_file:
        backup_redigido(config_file)
    limpar_segredos_ini(config, section)
    try:
        gravar_ini(config)
    except OSError as exc:
        return ResultadoMigracao(
            credenciais=novas,
            onde=onde,
            erro=(
                "o login já está guardado fora do config.ini, mas não foi "
                f"possível limpar o segredo dele ({type(exc).__name__}); "
                "apague as chaves de token do config.ini à mão."
            ),
        )
    return ResultadoMigracao(credenciais=novas, migrou=True, onde=onde)


__all__ = [
    "CHAVES_SEGREDO_INI",
    "ENV_DISABLE_KEYRING",
    "KEYRING_SERVICE",
    "TAMANHO_MINIMO_TOKEN",
    "CredentialStore",
    "Credentials",
    "ResultadoMigracao",
    "SegredosIni",
    "backup_redigido",
    "caminho_credentials",
    "is_ios",
    "limpar_segredos_ini",
    "migrar_do_ini",
    "resolver_disable_keyring",
    "segredos_do_ini",
    "separar_senha_e_token",
]
