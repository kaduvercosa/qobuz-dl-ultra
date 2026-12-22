"""Lote 7: login no modelo do tidal (keyring ou credentials.json 0600),
migração do segredo antigo do config.ini, logout, aliases e proxy no INI.

Tudo offline e com config fictício: nenhum token de verdade, nenhum keyring
de verdade (o falso abaixo guarda em dict).
"""

import configparser
import json
import os
import stat

import pytest

from qobuz_dl import auth, cli, rede
from qobuz_dl.commands import qobuz_dl_args

pytestmark = pytest.mark.unit

TOKEN = "token-ficticio-" + "x" * 60


class KeyringFalso:
    def __init__(self, falha=False):
        self.dados = {}
        self.falha = falha

    def set_password(self, servico, chave, valor):
        if self.falha:
            raise RuntimeError("sem backend")
        self.dados[(servico, chave)] = valor

    def get_password(self, servico, chave):
        if self.falha:
            raise RuntimeError("sem backend")
        return self.dados.get((servico, chave))

    def delete_password(self, servico, chave):
        if self.falha or (servico, chave) not in self.dados:
            raise RuntimeError("não existe")
        del self.dados[(servico, chave)]


def _config(tmp_path, texto):
    caminho = tmp_path / "config.ini"
    caminho.write_text(texto, encoding="utf-8")
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(caminho, encoding="utf-8")
    return caminho, cfg


def _gravar(caminho):
    return lambda cfg: cli._write_config_secure(cfg, str(caminho))


# ---------------------------------------------------------------------------
# CredentialStore: arquivo 0600 e keyring
# ---------------------------------------------------------------------------


def test_store_arquivo_0600_e_releitura(tmp_path):
    caminho = tmp_path / "sub" / "credentials.json"
    store = auth.CredentialStore(str(caminho), use_keyring=False)
    onde = store.save(auth.Credentials(user_auth_token=TOKEN, auth_method="oauth"))
    assert onde == str(caminho)
    if os.name == "posix":
        assert os.name == "nt" or stat.S_IMODE(os.stat(caminho).st_mode) == 0o600
    lido = store.load()
    assert lido is not None and lido.user_auth_token == TOKEN
    assert lido.auth_method == "oauth"


def test_store_keyring_apaga_arquivo_e_chaves_antigas(tmp_path):
    kr = KeyringFalso()
    caminho = tmp_path / "credentials.json"
    caminho.write_text('{"user_auth_token": "velho"}', encoding="utf-8")
    kr.dados[("qobuz-dl", "auth_token")] = "legado"
    kr.dados[("qobuz-dl", "genius_token")] = "legado-genius"
    store = auth.CredentialStore(
        str(caminho), use_keyring=True, servico="qobuz-dl", keyring_module=kr
    )
    assert store.save(auth.Credentials(user_auth_token=TOKEN)) == "keyring"
    assert not caminho.exists()
    assert ("qobuz-dl", "auth_token") not in kr.dados
    assert ("qobuz-dl", "genius_token") not in kr.dados
    assert store.load().user_auth_token == TOKEN


def test_store_le_chaves_antigas_do_keyring(tmp_path):
    kr = KeyringFalso()
    kr.dados[("qobuz-dl", "auth_token")] = TOKEN
    kr.dados[("qobuz-dl", "genius_token")] = "genius-ficticio"
    store = auth.CredentialStore(
        str(tmp_path / "credentials.json"),
        use_keyring=True,
        servico="qobuz-dl",
        keyring_module=kr,
    )
    lido = store.load()
    assert lido.user_auth_token == TOKEN and lido.genius_token == "genius-ficticio"


def test_store_keyring_quebrado_cai_para_arquivo(tmp_path):
    kr = KeyringFalso(falha=True)
    caminho = tmp_path / "credentials.json"
    store = auth.CredentialStore(
        str(caminho), use_keyring=True, servico="qobuz-dl", keyring_module=kr
    )
    assert store.save(auth.Credentials(user_auth_token=TOKEN)) == str(caminho)
    assert store.load().user_auth_token == TOKEN


def test_store_delete_apaga_tudo_mesmo_sem_keyring_no_config(tmp_path):
    kr = KeyringFalso()
    caminho = tmp_path / "credentials.json"
    caminho.write_text('{"user_auth_token": "x"}', encoding="utf-8")
    kr.dados[("qobuz-dl", "credentials")] = '{"user_auth_token": "x"}'
    kr.dados[("qobuz-dl", "auth_token")] = "legado"
    store = auth.CredentialStore(
        str(caminho), use_keyring=False, servico="qobuz-dl", keyring_module=kr
    )
    assert store.delete() is True
    assert not caminho.exists() and kr.dados == {}
    assert store.delete() is False


# ---------------------------------------------------------------------------
# Migração do config.ini antigo
# ---------------------------------------------------------------------------


def test_migracao_token_do_ini_para_credentials_e_limpa_ini(tmp_path):
    caminho, cfg = _config(
        tmp_path,
        "[qobuz]\n"
        "email = pessoa@example.com\n"
        f"user_token = {TOKEN}\n"
        f"user_auth_token = {TOKEN}\n"
        "genius_token = genius-ficticio\n"
        "disable_keyring = true\n"
        "directory = /musicas\n",
    )
    store = auth.CredentialStore(str(tmp_path / "credentials.json"))
    resultado = auth.migrar_do_ini(
        cfg, "qobuz", store, gravar_ini=_gravar(caminho), config_file=str(caminho)
    )
    assert resultado.migrou is True and resultado.erro == ""
    assert resultado.credenciais.user_auth_token == TOKEN
    assert resultado.credenciais.genius_token == "genius-ficticio"
    texto = caminho.read_text(encoding="utf-8")
    assert TOKEN not in texto and "genius-ficticio" not in texto
    assert "email = pessoa@example.com" in texto
    assert "directory = /musicas" in texto
    if os.name == "posix":
        cred = tmp_path / "credentials.json"
        assert os.name == "nt" or stat.S_IMODE(os.stat(cred).st_mode) == 0o600
    # Backup existe, mas redigido: não é uma segunda cópia do segredo.
    backup = tmp_path / "config.ini.bak-migracao"
    assert backup.exists() and TOKEN not in backup.read_text(encoding="utf-8")


def test_migracao_senha_e_token_legado_no_password(tmp_path):
    caminho, cfg = _config(
        tmp_path,
        "[qobuz]\nemail = pessoa@example.com\n"
        f"password = {TOKEN}\ndisable_keyring = true\n",
    )
    store = auth.CredentialStore(str(tmp_path / "credentials.json"))
    resultado = auth.migrar_do_ini(
        cfg, "qobuz", store, gravar_ini=_gravar(caminho), config_file=str(caminho)
    )
    assert resultado.migrou is True
    assert resultado.credenciais.user_auth_token == TOKEN
    assert resultado.credenciais.password == ""
    assert TOKEN not in caminho.read_text(encoding="utf-8")


def test_migracao_senha_de_verdade_tambem_sai_do_ini(tmp_path):
    caminho, cfg = _config(
        tmp_path,
        "[qobuz]\nemail = pessoa@example.com\n"
        "password = senha-ficticia\ndisable_keyring = true\n",
    )
    store = auth.CredentialStore(str(tmp_path / "credentials.json"))
    resultado = auth.migrar_do_ini(
        cfg, "qobuz", store, gravar_ini=_gravar(caminho), config_file=str(caminho)
    )
    assert resultado.migrou is True
    assert resultado.credenciais.password == "senha-ficticia"
    assert "senha-ficticia" not in caminho.read_text(encoding="utf-8")


def test_migracao_sem_segredo_no_ini_nao_reescreve(tmp_path):
    caminho, cfg = _config(
        tmp_path, "[qobuz]\nemail = pessoa@example.com\ndirectory = /musicas\n"
    )
    antes = caminho.read_text(encoding="utf-8")
    store = auth.CredentialStore(str(tmp_path / "credentials.json"))
    resultado = auth.migrar_do_ini(
        cfg, "qobuz", store, gravar_ini=_gravar(caminho), config_file=str(caminho)
    )
    assert resultado.migrou is False and resultado.erro == ""
    assert caminho.read_text(encoding="utf-8") == antes
    assert not (tmp_path / "config.ini.bak-migracao").exists()


def test_migracao_falha_no_destino_preserva_ini_e_login(tmp_path):
    caminho, cfg = _config(
        tmp_path,
        f"[qobuz]\nemail = pessoa@example.com\nauth_token = {TOKEN}\n",
    )
    # Destino impossível: credentials.json dentro de um arquivo comum.
    bloqueio = tmp_path / "arquivo"
    bloqueio.write_text("x", encoding="utf-8")
    store = auth.CredentialStore(str(bloqueio / "credentials.json"))
    resultado = auth.migrar_do_ini(
        cfg, "qobuz", store, gravar_ini=_gravar(caminho), config_file=str(caminho)
    )
    assert resultado.migrou is False and resultado.erro
    assert TOKEN not in resultado.erro
    assert resultado.credenciais.user_auth_token == TOKEN  # login não se perde
    assert TOKEN in caminho.read_text(encoding="utf-8")  # INI intacto


def test_migracao_ini_vence_store_antigo(tmp_path):
    caminho, cfg = _config(
        tmp_path,
        f"[qobuz]\nemail = pessoa@example.com\nuser_auth_token = {TOKEN}\n"
        "disable_keyring = true\n",
    )
    store = auth.CredentialStore(str(tmp_path / "credentials.json"))
    store.save(auth.Credentials(user_auth_token="token-velho"))
    resultado = auth.migrar_do_ini(
        cfg, "qobuz", store, gravar_ini=_gravar(caminho), config_file=str(caminho)
    )
    assert resultado.migrou is True
    assert store.load().user_auth_token == TOKEN


# ---------------------------------------------------------------------------
# disable_keyring: mesmo padrão/semântica do tidal
# ---------------------------------------------------------------------------


def test_disable_keyring_padrao_ios_e_desktop():
    ios = {"QOBUZ_DL_IOS_HOME": "/docs", "HOME": "/home/x"}
    assert auth.resolver_disable_keyring(None, ambiente=ios) is True
    assert auth.resolver_disable_keyring(None, ambiente={"HOME": "/home/x"}) is False
    a_shell = {"HOME": "/var/mobile/Containers/Data/Application/UUID"}
    assert auth.resolver_disable_keyring(None, ambiente=a_shell) is True


def test_disable_keyring_ambiente_vence_ini():
    cfg = configparser.ConfigParser(interpolation=None)
    cfg["qobuz"] = {"disable_keyring": "false"}
    env = {"HOME": "/home/x", "QOBUZ_DL_DISABLE_KEYRING": "1"}
    assert auth.resolver_disable_keyring(cfg, "qobuz", ambiente=env) is True
    cfg["qobuz"] = {"disable_keyring": "true"}
    env = {"HOME": "/home/x", "QOBUZ_DL_DISABLE_KEYRING": "0"}
    assert auth.resolver_disable_keyring(cfg, "qobuz", ambiente=env) is False


# ---------------------------------------------------------------------------
# Logout e superfície login/logout/user/auth
# ---------------------------------------------------------------------------


def test_logout_apaga_store_e_segredo_do_ini(tmp_path, monkeypatch):
    caminho, _cfg = _config(
        tmp_path,
        "[qobuz]\nemail = pessoa@example.com\n"
        f"auth_token = {TOKEN}\ndisable_keyring = true\n",
    )
    cred = tmp_path / "credentials.json"
    cred.write_text(json.dumps({"user_auth_token": TOKEN}), encoding="utf-8")
    kr = KeyringFalso()
    monkeypatch.setattr(cli, "keyring", kr)
    assert cli._logout_command(str(caminho)) == 0
    assert not cred.exists()
    texto = caminho.read_text(encoding="utf-8")
    assert TOKEN not in texto and "pessoa@example.com" in texto
    # Idempotente: segundo logout não é erro.
    assert cli._logout_command(str(caminho)) == 0


def test_logout_sem_config_nem_login(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "keyring", KeyringFalso())
    assert cli._logout_command(str(tmp_path / "config.ini")) == 0


def test_superficie_login_logout_user_auth():
    parser = qobuz_dl_args(default_quality=6, default_limit=20, default_folder="M")
    for nome in ("auth", "login", "user", "account", "profile", "me", "info"):
        args = parser.parse_args([nome])
        assert args.command == nome
        assert parser.parse_args([nome, "--manual"]).manual is True
        assert parser.parse_args([nome, "-l"]).login is True
    assert parser.parse_args(["logout"]).command == "logout"
    comandos = {n for n, _a, _h in cli._extract_subcommands(parser)}
    assert "logout" in comandos and "auth" in comandos
    assert "logout" in cli._COMMAND_DESCRIPTIONS_PT


def test_login_bare_dispensa_assistente_e_manual_nao():
    assert cli._dispensa_assistente(["login"]) is True
    assert cli._dispensa_assistente(["login", "--manual"]) is False
    assert cli._dispensa_assistente(["logout"]) is True


# ---------------------------------------------------------------------------
# Proxy: chave no INI, precedência flag > env > INI
# ---------------------------------------------------------------------------


def test_proxy_precedencia_flag_env_ini(monkeypatch):
    for nome in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.delenv(nome, raising=False)
        monkeypatch.delenv(nome.lower(), raising=False)
    resultado = rede.configurar(proxy=None, proxy_config="http://ini:3128", ambiente={})
    assert resultado["proxy"] == "http://ini:3128"
    resultado = rede.configurar(
        proxy=None,
        proxy_config="http://ini:3128",
        ambiente={"QOBUZ_DL_PROXY": "http://env:3128"},
    )
    assert resultado["proxy"] == "http://env:3128"
    resultado = rede.configurar(
        proxy="http://flag:3128",
        proxy_config="http://ini:3128",
        ambiente={"QOBUZ_DL_PROXY": "http://env:3128"},
    )
    assert resultado["proxy"] == "http://flag:3128"


def test_proxy_e_chave_completavel_do_config():
    from qobuz_dl import config_padroes

    assert config_padroes.CONFIG_PADROES["proxy"] == ""
    assert "proxy" in config_padroes.TABELA
