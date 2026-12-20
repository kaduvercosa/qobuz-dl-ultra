"""Testa qobuz_dl/config_padroes.py e `qobuz-dl config completar`.

O teste mais importante é o primeiro: ele varre o código e falha quando alguém
passa a ler uma opção do config.ini que não está na tabela de padrões (foi assim
que opções novas deixaram de aparecer no arquivo gerado pelo `-r`).
"""

import configparser
import glob
import json
import os
import re
from types import SimpleNamespace

import pytest

from qobuz_dl import config_cmd, config_padroes

RAIZ = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SENSIVEIS = frozenset({"email", "password", "user_auth_token"})

# `config.get(section, "chave"...)`, `getboolean`, `getint`... com a seção do projeto.
_LEITURA = re.compile(
    r"""(?:getboolean|getint|getfloat|get)\(\s*
        (?:section|SECTION|_sec|"qobuz"|'qobuz')\s*,\s*["'](\w+)["']""",
    re.X,
)


def _fonte(*partes: str) -> str:
    with open(os.path.join(RAIZ, *partes), encoding="utf-8") as arquivo:
        return arquivo.read()


def _chaves_lidas() -> set[str]:
    achadas: set[str] = set()
    for caminho in glob.glob(
        os.path.join(RAIZ, "qobuz_dl", "**", "*.py"), recursive=True
    ):
        with open(caminho, encoding="utf-8") as arquivo:
            achadas |= set(_LEITURA.findall(arquivo.read()))
    return achadas


def _chaves_do_assistente() -> set[str]:
    fonte = _fonte("qobuz_dl", "auxiliares", "assistente.py")
    chaves = set(re.findall(r'\.set\("(\w+)"', fonte))
    chaves |= set(re.findall(r'secao\.setdefault\("(\w+)"', fonte))
    chaves |= set(re.findall(r'config\[SECAO\]\["(\w+)"\]', fonte))
    chaves |= set(
        re.findall(
            r'\("(\w+)",\s*"', fonte.split("_completar_minimo")[1].split("preencher")[0]
        )
    )
    return chaves


# --- a tabela cobre o código -------------------------------------------------


def test_toda_opcao_lida_no_codigo_esta_na_tabela():
    cobertas = set(config_padroes.CONFIG_PADROES) | config_padroes.FORA_DA_TABELA
    faltando = sorted(_chaves_lidas() - cobertas)
    assert not faltando, (
        f"opções lidas do config.ini e ausentes de config_padroes.py: {faltando}. "
        "Acrescente em CONFIG_PADROES (com o mesmo fallback do código)."
    )


def test_toda_opcao_do_assistente_esta_na_tabela():
    cobertas = set(config_padroes.CONFIG_PADROES) | config_padroes.FORA_DA_TABELA
    assert not (_chaves_do_assistente() - cobertas)


def test_tabela_e_lista_de_fora_nao_se_misturam():
    assert not set(config_padroes.CONFIG_PADROES) & config_padroes.FORA_DA_TABELA


def test_credenciais_e_nome_obsoleto_nunca_entram_na_tabela():
    for chave in (
        "email",
        "password",
        "user_token",
        "user_auth_token",
        "auth_token",
        "genius_token",
        "secrets",
        "app_id",
        "default_folder",
        "directory",
    ):
        assert chave not in config_padroes.CONFIG_PADROES


def test_valores_da_tabela_sobrevivem_ao_ida_e_volta_no_ini():
    cfg = configparser.ConfigParser(interpolation=None)
    cfg["qobuz"] = {}
    config_padroes.preencher(cfg["qobuz"])
    caminho_texto = []
    import io

    saida = io.StringIO()
    cfg.write(saida)
    caminho_texto.append(saida.getvalue())
    lido = configparser.ConfigParser(interpolation=None)
    lido.read_string(caminho_texto[0])
    for chave, valor in config_padroes.CONFIG_PADROES.items():
        assert lido.get("qobuz", chave) == valor


def test_booleanos_da_tabela_sao_validos_para_getboolean():
    cfg = configparser.ConfigParser(interpolation=None)
    cfg["qobuz"] = {}
    config_padroes.preencher(cfg["qobuz"])
    for chave, valor in config_padroes.CONFIG_PADROES.items():
        if valor in ("true", "false"):
            assert cfg.getboolean("qobuz", chave) is (valor == "true")


# --- preencher / faltando -----------------------------------------------------


def test_preencher_nao_troca_valor_existente():
    cfg = configparser.ConfigParser(interpolation=None)
    cfg["qobuz"] = {"max_workers": "5", "og_cover": "false"}
    acrescentadas = config_padroes.preencher(cfg["qobuz"])
    assert cfg["qobuz"]["max_workers"] == "5"
    assert cfg["qobuz"]["og_cover"] == "false"
    assert "max_workers" not in acrescentadas
    assert "musicbrainz" in acrescentadas


def test_preencher_inclui_as_opcoes_que_faltavam_no_reset():
    cfg = configparser.ConfigParser(interpolation=None)
    cfg["qobuz"] = {}
    config_padroes.preencher(cfg["qobuz"])
    for chave in (
        "adaptive_workers",
        "lyrics_word_sync",
        "musicbrainz",
        "no_work_tag",
        "pipeline",
        "verify_after_download",
        "write_sentinel",
        "various_artists_aliases",
    ):
        assert cfg.has_option("qobuz", chave)
    # as desligadas aparecem como false, não somem
    assert cfg["qobuz"]["musicbrainz"] == "false"


# --- config completar ----------------------------------------------------------

INI = """\
# comentário do topo
[qobuz]
email = eu@exemplo.com
user_auth_token = segredo-abc
default_quality = 27
# número de downloads ao mesmo tempo
max_workers = 4
musicbrainz = true
directory = Qobuz Downloads

[outra]
x = 1
"""


@pytest.fixture
def ini(tmp_path):
    caminho = tmp_path / "config.ini"
    caminho.write_text(INI, encoding="utf-8")
    return str(caminho)


def _rodar(ini, **kw):
    args = dict(action="completar", key=None, value=None, nova=False, json=False)
    args.update(kw)
    return config_cmd.cmd_config(
        SimpleNamespace(**args),
        config_file=ini,
        db_path="/tmp/db.sqlite",
        library_db="/tmp/lib.sqlite",
        sensiveis=SENSIVEIS,
    )


def test_completar_acrescenta_so_o_que_falta(ini):
    assert _rodar(ini) == 0
    cfg = config_cmd.ler_config(ini)
    for chave in config_padroes.CONFIG_PADROES:
        assert cfg.has_option("qobuz", chave), chave
    # valores que já existiam ficam como estavam
    assert cfg.get("qobuz", "max_workers") == "4"
    assert cfg.get("qobuz", "musicbrainz") == "true"
    assert cfg.get("qobuz", "directory") == "Qobuz Downloads"
    assert cfg.get("qobuz", "user_auth_token") == "segredo-abc"
    # outra seção intacta
    assert cfg.get("outra", "x") == "1"


def test_completar_preserva_texto_e_comentarios(ini):
    _rodar(ini)
    texto = open(ini, encoding="utf-8").read()
    assert texto.startswith("# comentário do topo\n[qobuz]\n")
    assert "# número de downloads ao mesmo tempo\nmax_workers = 4\n" in texto
    assert texto.rstrip().endswith("[outra]\nx = 1")


def test_completar_nao_cria_credencial_nem_default_folder(ini):
    _rodar(ini)
    cfg = config_cmd.ler_config(ini)
    for chave in (
        "password",
        "user_token",
        "auth_token",
        "genius_token",
        "default_folder",
    ):
        assert not cfg.has_option("qobuz", chave)


def test_completar_e_idempotente(ini):
    _rodar(ini)
    primeiro = open(ini, encoding="utf-8").read()
    assert _rodar(ini) == 0
    assert open(ini, encoding="utf-8").read() == primeiro


def test_completar_nao_muda_o_comportamento_do_programa(ini):
    """Cada valor acrescentado é o mesmo que o código já assumia quando faltava."""
    antes = config_cmd.ler_config(ini)
    previstos = config_padroes.faltando(antes, "qobuz")
    _rodar(ini)
    depois = config_cmd.ler_config(ini)
    for chave, valor in previstos.items():
        assert depois.get("qobuz", chave) == valor


def test_completar_json(ini, capsys):
    assert _rodar(ini, json=True) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["secao"] == "qobuz"
    assert "musicbrainz" not in dados["acrescentadas"]  # já existia
    assert "adaptive_workers" in dados["acrescentadas"]


def test_completar_arquivo_ausente_cria_minimo(tmp_path, capsys):
    # Lote 2: completar canônico (igual ao tidal) cria o mínimo e completa.
    alvo = tmp_path / "nao-existe.ini"
    assert _rodar(str(alvo)) == 0
    assert alvo.exists() and "quality" in alvo.read_text()


def test_completar_aceita_zero_opcoes_faltando(ini):
    _rodar(ini)
    assert _rodar(ini) == 0
    assert os.path.getsize(ini) > 0


# --- o assistente (-r) grava tudo ---------------------------------------------


async def test_reset_grava_todas_as_opcoes_inclusive_as_desligadas(
    tmp_path, monkeypatch
):
    """Mesmo roteiro do teste do OAuth: o arquivo novo lista TODAS as opções."""
    from unittest.mock import AsyncMock

    from qobuz_dl import cli

    creds = {
        "email": "conta@example.com",
        "user_auth_token": "oauth-token",
        "app_id": "304027809",
        "app_secret": "oauth-secret",
    }
    monkeypatch.setattr(
        cli,
        "_obter_oauth_validado",
        AsyncMock(return_value=(creds, {"language_code": "pt"})),
    )
    from qobuz_dl import assistente

    monkeypatch.setattr(assistente, "escolher_cor", lambda atual="": "")
    monkeypatch.setattr(cli.ui, "width", lambda: 80)
    monkeypatch.setattr(cli.ui, "c", lambda value: value)
    monkeypatch.setattr(assistente, "ensure_directory_ready", lambda *_args: None)
    # começar, OAuth (armazenamento já definido no ambiente de teste),
    # nomes, letras=n, paralelos, layout, resumo
    respostas = iter(["", "1", "", "", "", "", "n", "", "", ""])
    monkeypatch.setattr("builtins.input", lambda *_args: next(respostas))

    caminho = tmp_path / "config.ini"
    await cli._reset_config(str(caminho))

    salvo = configparser.ConfigParser(interpolation=None)
    salvo.read(caminho, encoding="utf-8")
    for chave in config_padroes.CONFIG_PADROES:
        assert salvo.has_option("qobuz", chave), chave
    # o que o assistente definiu continua valendo (a tabela não sobrescreve)
    assert salvo.get("qobuz", "max_workers") == "3"
    assert salvo.get("qobuz", "default_limit") == "500"
    assert salvo.get("qobuz", "directory") == "Qobuz Downloads"
    # as desligadas aparecem como false
    assert salvo.getboolean("qobuz", "musicbrainz") is False
    assert salvo.getboolean("qobuz", "verify_after_download") is False
    # e a tabela não cria a opção obsoleta
    assert not salvo.has_option("qobuz", "default_folder")


@pytest.mark.parametrize(
    "valor, esperado",
    [
        ("red", "255;0;0"),
        ("vermelho", "255;0;0"),
        ("10;20;30", "10;20;30"),
        # Inválido nunca bloqueia: vale a cor padrão.
        ("lixo", "95;168;211"),
        ("", None),
    ],
)
def test_valor_tipado_accent_color(valor, esperado):
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read_string(f"[qobuz]\naccent_color = {valor}\n")
    assert config_padroes.valor_tipado(cfg, "qobuz", "accent_color") == esperado
