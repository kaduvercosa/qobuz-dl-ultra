"""tools/ajustes_icloud.py: só ajustes sem segredo vão para o iCloud; pull faz .bak."""

import importlib.util
import os
import pathlib

import pytest

pytestmark = pytest.mark.unit

_ARQ = pathlib.Path(__file__).resolve().parents[2] / "tools" / "ajustes_icloud.py"
_spec = importlib.util.spec_from_file_location("ajustes_icloud", _ARQ)
aj = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(aj)

CONFIG = """[qobuz]
email = eu@x.com
password = S3nh4Real
user_token = TOKEN
user_auth_token = TOKEN
auth_token = TOKEN
secrets = a,b
app_id = 123
auth_method = oauth
genius_token = G
ntfy = meu-topico
webhook_url = http://x
directory = /caminho/do/aparelho
max_workers = 3
segment_workers = 3
download_parts = 4
default_quality = 27
folder_format = {album_artist} - {album_title}
embed_lyrics = true
lyrics_translation_lang = pt
"""


@pytest.fixture
def pastas(tmp_path):
    local = tmp_path / "local"
    nuvem = tmp_path / "icloud"
    local.mkdir()
    cfg = local / "config.ini"
    cfg.write_text(CONFIG, encoding="utf-8")
    (local / "blacklist.txt").write_text("123\n", encoding="utf-8")
    return str(cfg), str(nuvem)


@pytest.mark.parametrize(
    "chave,esperado",
    [
        ("default_quality", True),
        ("folder_format", True),
        ("email", False),
        ("password", False),
        ("user_token", False),
        ("secrets", False),
        ("genius_token", False),
        ("ntfy", False),
        ("ntfy_events", False),
        ("webhook_secret", False),
        ("plex_token", False),
        ("directory", False),
        ("max_workers", False),
        ("limit_rate", False),
    ],
)
def test_compartilhavel(chave, esperado):
    assert aj.compartilhavel(chave) is esperado


def test_push_nao_leva_segredos_nem_caminhos(pastas):
    cfg, nuvem = pastas
    aj.push(cfg, nuvem)
    texto = open(os.path.join(nuvem, "ajustes.ini"), encoding="utf-8").read()
    for proibido in (
        "S3nh4Real",
        "TOKEN",
        "eu@x.com",
        "meu-topico",
        "/caminho",
        "max_workers",
    ):
        assert proibido not in texto
    assert "default_quality = 27" in texto and "embed_lyrics" in texto
    assert os.path.isfile(os.path.join(nuvem, "blacklist.txt"))


def test_pull_aplica_so_ajustes_e_mantem_o_resto(pastas, tmp_path):
    cfg, nuvem = pastas
    aj.push(cfg, nuvem)
    outro = tmp_path / "outro"
    outro.mkdir()
    cfg2 = outro / "config.ini"
    cfg2.write_text(
        "[qobuz]\nemail = outro@x.com\ndirectory = /meu/ipad\ndefault_quality = 6\n"
    )
    aj.pull(str(cfg2), nuvem)
    novo = aj._ler(str(cfg2))["qobuz"]
    assert novo["default_quality"] == "27"
    assert novo["email"] == "outro@x.com" and novo["directory"] == "/meu/ipad"
    assert "user_token" not in novo
    assert (outro / "config.ini.bak").is_file()
    assert (outro / "blacklist.txt").read_text() == "123\n"


def test_pull_ignora_segredo_plantado_no_icloud(pastas):
    cfg, nuvem = pastas
    os.makedirs(nuvem)
    open(os.path.join(nuvem, "ajustes.ini"), "w", encoding="utf-8").write(
        "[qobuz]\ndefault_quality = 7\nuser_token = INTRUSO\ndirectory = /x\n"
    )
    aj.pull(cfg, nuvem)
    novo = aj._ler(cfg)["qobuz"]
    assert novo["default_quality"] == "7"
    assert novo["user_token"] == "TOKEN" and novo["directory"] == "/caminho/do/aparelho"


def test_status_e_diferencas(pastas):
    cfg, nuvem = pastas
    assert aj.diferencas(cfg, nuvem)  # iCloud vazio: tudo difere
    aj.push(cfg, nuvem)
    assert aj.diferencas(cfg, nuvem) == []


def test_pull_sem_nada_no_icloud_nao_mexe(pastas):
    cfg, nuvem = pastas
    antes = open(cfg, encoding="utf-8").read()
    assert aj.pull(cfg, nuvem) == []
    assert open(cfg, encoding="utf-8").read() == antes


def test_push_sem_flag_nao_cria_credenciais(pastas):
    cfg, nuvem = pastas
    aj.push(cfg, nuvem)
    assert not os.path.exists(os.path.join(nuvem, "credenciais.ini"))


def test_push_com_flag_leva_so_o_login_do_qobuz(pastas):
    cfg, nuvem = pastas
    aj.push(cfg, nuvem, credenciais=True)
    alvo = os.path.join(nuvem, "credenciais.ini")
    texto = open(alvo, encoding="utf-8").read()
    assert "user_auth_token = TOKEN" in texto and "email = eu@x.com" in texto
    for fora in ("ntfy", "webhook", "directory", "max_workers", "default_quality"):
        assert fora not in texto
    assert os.name == "nt" or (os.stat(alvo).st_mode & 0o777) == 0o600


def test_pull_com_flag_traz_o_login_e_mantem_o_resto(pastas, tmp_path):
    cfg, nuvem = pastas
    aj.push(cfg, nuvem, credenciais=True)
    outro = tmp_path / "ipad"
    outro.mkdir()
    cfg2 = outro / "config.ini"
    cfg2.write_text("[qobuz]\ndirectory = /meu/ipad\nntfy = topico-do-ipad\n")
    aj.pull(str(cfg2), nuvem, credenciais=True)
    novo = aj._ler(str(cfg2))["qobuz"]
    # Lote 7: token vai para credentials.json 0600, não para o config.ini.
    assert "user_auth_token" not in novo and novo["email"] == "eu@x.com"
    import json as _json

    cred = _json.loads((outro / "credentials.json").read_text(encoding="utf-8"))
    assert cred["user_auth_token"] == "TOKEN"
    assert novo["directory"] == "/meu/ipad" and novo["ntfy"] == "topico-do-ipad"


def test_pull_sem_flag_nao_traz_login(pastas, tmp_path):
    cfg, nuvem = pastas
    aj.push(cfg, nuvem, credenciais=True)
    outro = tmp_path / "ipad"
    outro.mkdir()
    cfg2 = outro / "config.ini"
    cfg2.write_text("[qobuz]\ndirectory = /meu/ipad\n")
    aj.pull(str(cfg2), nuvem)
    assert "user_auth_token" not in aj._ler(str(cfg2))["qobuz"]


def test_pull_com_flag_ignora_chave_fora_da_lista(pastas):
    cfg, nuvem = pastas
    os.makedirs(nuvem)
    open(os.path.join(nuvem, "credenciais.ini"), "w", encoding="utf-8").write(
        "[qobuz]\nuser_token = NOVO\nntfy = invasor\ndirectory = /x\n"
    )
    aj.pull(cfg, nuvem, credenciais=True)
    novo = aj._ler(cfg)["qobuz"]
    # O user_token antigo que já estava no INI local sai na migração da
    # próxima execução do programa; o pull não grava segredo novo nele.
    import json as _json

    cred = _json.loads(
        open(
            os.path.join(os.path.dirname(cfg), "credentials.json"), encoding="utf-8"
        ).read()
    )
    assert cred["user_auth_token"] == "NOVO"
    assert novo["ntfy"] == "meu-topico" and novo["directory"] == "/caminho/do/aparelho"


def test_status_de_credenciais_so_mostra_nomes(pastas, capsys):
    cfg, nuvem = pastas
    assert aj.main(["status", "--credenciais", "--config", cfg, "--icloud", nuvem]) == 0
    saida = capsys.readouterr().out
    assert "Credenciais diferem em:" in saida and "user_token" in saida
    assert (
        "TOKEN\n" not in saida and "S3nh4Real" not in saida and "eu@x.com" not in saida
    )


def test_remover_credenciais(pastas):
    cfg, nuvem = pastas
    aj.push(cfg, nuvem, credenciais=True)
    assert aj.remover_credenciais(nuvem) is True
    assert aj.remover_credenciais(nuvem) is False
