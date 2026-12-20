"""Testa qobuz_dl/config_cmd.py: show/path/get/set sem perder comentários."""

import json
import os
import stat
from types import SimpleNamespace

import pytest

from qobuz_dl import config_cmd

SENSIVEIS = frozenset({"email", "password", "user_auth_token"})

INI = """\
# comentário do topo
[qobuz]
email = eu@exemplo.com
password =
user_auth_token = segredo-abc
default_quality = 27
# qualidade acima; abaixo, o resto
no_lrc_files = false
directory = Qobuz Downloads

[outra]
x = 1
"""


@pytest.fixture
def ini(tmp_path):
    caminho = tmp_path / "config.ini"
    caminho.write_text(INI, encoding="utf-8")
    return str(caminho)


def _args(**kw):
    base = dict(action="show", key=None, value=None, nova=False, json=False)
    base.update(kw)
    return SimpleNamespace(**base)


def _rodar(ini, **kw):
    return config_cmd.cmd_config(
        _args(**kw),
        config_file=ini,
        db_path="/tmp/db.sqlite",
        library_db="/tmp/lib.sqlite",
        sensiveis=SENSIVEIS,
    )


# --- definir_chave ---------------------------------------------------------


def test_definir_chave_troca_so_a_linha_alvo():
    novo, antigo = config_cmd.definir_chave(INI, "qobuz", "default_quality", "6")
    assert antigo == "27"
    assert novo == INI.replace("default_quality = 27", "default_quality = 6")


def test_definir_chave_preserva_comentarios_e_ordem():
    novo, _ = config_cmd.definir_chave(INI, "qobuz", "directory", "Musicas")
    assert "# comentário do topo" in novo
    assert "# qualidade acima; abaixo, o resto" in novo
    assert novo.endswith("x = 1\n")


def test_definir_chave_ignora_mesma_chave_em_outra_secao():
    texto = "[a]\nx = 1\n[b]\nx = 2\n"
    novo, antigo = config_cmd.definir_chave(texto, "b", "x", "9")
    assert antigo == "2"
    assert novo == "[a]\nx = 1\n[b]\nx = 9\n"


def test_definir_chave_e_insensivel_a_maiusculas_na_chave_e_secao():
    novo, antigo = config_cmd.definir_chave(INI, "QOBUZ", "DEFAULT_QUALITY", "5")
    assert antigo == "27"
    assert "default_quality = 5" in novo


def test_definir_chave_inexistente_sem_nova_levanta():
    with pytest.raises(config_cmd.ConfigErro, match="--nova"):
        config_cmd.definir_chave(INI, "qobuz", "nao_existe", "1")


def test_definir_chave_nova_entra_no_fim_da_secao():
    novo, antigo = config_cmd.definir_chave(INI, "qobuz", "nova_opcao", "1", criar=True)
    assert antigo is None
    linhas = novo.splitlines()
    assert (
        linhas.index("nova_opcao = 1")
        == linhas.index("directory = Qobuz Downloads") + 1
    )


def test_definir_chave_secao_inexistente_levanta():
    with pytest.raises(config_cmd.ConfigErro, match="seção"):
        config_cmd.definir_chave(INI, "fantasma", "x", "1", criar=True)


def test_definir_chave_remove_continuacao_do_valor_antigo():
    texto = "[s]\nlista = a\n  b\n  c\nfim = 1\n"
    novo, antigo = config_cmd.definir_chave(texto, "s", "lista", "z")
    assert novo == "[s]\nlista = z\nfim = 1\n"
    assert antigo == "a"


def test_definir_chave_mantem_ausencia_de_quebra_final():
    novo, _ = config_cmd.definir_chave("[s]\nx = 1", "s", "x", "2")
    assert novo == "[s]\nx = 2"


# --- validar_valor ---------------------------------------------------------


@pytest.mark.parametrize("antigo,novo", [("false", "true"), ("True", "0"), ("1", "no")])
def test_validar_booleano_aceita_booleano(antigo, novo):
    config_cmd.validar_valor(antigo, novo)


def test_validar_booleano_rejeita_texto():
    with pytest.raises(config_cmd.ConfigErro, match="true ou false"):
        config_cmd.validar_valor("false", "talvez")


def test_validar_inteiro_rejeita_texto():
    with pytest.raises(config_cmd.ConfigErro, match="inteiro"):
        config_cmd.validar_valor("27", "alta")


@pytest.mark.parametrize("antigo", [None, "", "texto qualquer"])
def test_validar_sem_tipo_definido_aceita_qualquer_coisa(antigo):
    config_cmd.validar_valor(antigo, "qualquer coisa")


# --- cmd_config ------------------------------------------------------------


def test_path_imprime_so_o_caminho(ini, capsys):
    assert _rodar(ini, action="path") == 0
    assert capsys.readouterr().out.strip() == ini


def test_show_oculta_credenciais(ini, capsys):
    assert _rodar(ini) == 0
    saida = capsys.readouterr().out
    assert "segredo-abc" not in saida
    assert "eu@exemplo.com" not in saida
    assert "<redacted>" in saida
    assert "DEFAULT_QUALITY" in saida  # rótulos saem em maiúsculas no painel


def test_show_json_e_valido_e_sem_segredos(ini, capsys):
    assert _rodar(ini, json=True) == 0
    bruto = capsys.readouterr().out
    dados = json.loads(bruto)
    assert dados["arquivo"] == ini
    assert dados["opcoes"]["default_quality"] == "27"
    assert dados["opcoes"]["user_auth_token"] == "<redacted>"
    assert "segredo-abc" not in bruto


def test_get_devolve_o_valor(ini, capsys):
    assert _rodar(ini, action="get", key="default_quality") == 0
    assert capsys.readouterr().out.strip() == "27"


def test_get_credencial_sai_oculta(ini, capsys):
    assert _rodar(ini, action="get", key="user_auth_token") == 0
    assert capsys.readouterr().out.strip() == "<redacted>"


def test_get_chave_inexistente_falha(ini, capsys):
    assert _rodar(ini, action="get", key="nada") == 1


def test_get_sem_chave_e_erro_de_uso(ini):
    assert _rodar(ini, action="get") == 2


def test_set_altera_e_preserva_o_resto(ini):
    assert _rodar(ini, action="set", key="default_quality", value="6") == 0
    texto = open(ini, encoding="utf-8").read()
    assert texto == INI.replace("default_quality = 27", "default_quality = 6")


@pytest.mark.skipif(os.name != "posix", reason="permissões POSIX")
def test_set_deixa_o_arquivo_com_permissao_0600(ini):
    os.chmod(ini, 0o644)
    assert _rodar(ini, action="set", key="default_quality", value="6") == 0
    assert stat.S_IMODE(os.stat(ini).st_mode) == 0o600


def test_set_nao_deixa_temporarios_na_pasta(ini):
    _rodar(ini, action="set", key="default_quality", value="6")
    assert os.listdir(os.path.dirname(ini)) == ["config.ini"]


def test_set_rejeita_credencial(ini):
    antes = open(ini, encoding="utf-8").read()
    assert _rodar(ini, action="set", key="user_auth_token", value="novo") == 1
    assert open(ini, encoding="utf-8").read() == antes


def test_set_tipo_errado_nao_grava(ini):
    antes = open(ini, encoding="utf-8").read()
    assert _rodar(ini, action="set", key="no_lrc_files", value="talvez") == 1
    assert open(ini, encoding="utf-8").read() == antes


def test_set_chave_inexistente_pede_nova(ini):
    antes = open(ini, encoding="utf-8").read()
    assert _rodar(ini, action="set", key="inventada", value="1") == 1
    assert open(ini, encoding="utf-8").read() == antes


def test_set_com_nova_cria_a_opcao(ini):
    assert _rodar(ini, action="set", key="inventada", value="1", nova=True) == 0
    assert "inventada = 1" in open(ini, encoding="utf-8").read()


@pytest.mark.parametrize(
    "valor, gravado",
    [
        ("red", "255;0;0"),
        ("vermelho", "255;0;0"),
        ("AZUL", "0;0;255"),
        ("10,20,30", "10;20;30"),
        ("10;20;30", "10;20;30"),
    ],
)
def test_set_accent_color_nomeado_grava_canonico(ini, valor, gravado):
    # Regressão: `config set accent_color red` era recusado pela validação
    # do núcleo (só R;G;B). Nome válido entra e grava na forma canônica,
    # igual aos presets do assistente.
    assert _rodar(ini, action="set", key="accent_color", value=valor) == 0
    assert f"accent_color = {gravado}" in open(ini, encoding="utf-8").read()


def test_set_accent_color_invalido_nao_grava_e_explica(ini, capsys):
    antes = open(ini, encoding="utf-8").read()
    assert _rodar(ini, action="set", key="accent_color", value="lixo") == 1
    assert open(ini, encoding="utf-8").read() == antes
    saida = capsys.readouterr().out
    assert "accent_color inválido" in saida
    assert "red ou vermelho" in saida


def test_preferencias_salva_opcoes_de_categorias_diferentes(ini, monkeypatch):
    respostas = iter(["1", "2", "4", "2", "0", "s"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(respostas))

    assert _rodar(ini, action="preferencias") == 0

    texto = open(ini, encoding="utf-8").read()
    assert "default_quality = 6" in texto
    assert "folder_format = {album_artist}/{year} - {album_title}" in texto
    assert "# qualidade acima; abaixo, o resto" in texto


def test_preferencias_canceladas_nao_gravam_alteracoes(ini, monkeypatch):
    respostas = iter(["1", "2", "q"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(respostas))
    antes = open(ini, encoding="utf-8").read()

    assert _rodar(ini, action="preferencias") == 0

    assert open(ini, encoding="utf-8").read() == antes


def test_preferencias_exigem_confirmacao_para_gravar(ini, monkeypatch):
    respostas = iter(["2", "2", "0", "n"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(respostas))
    antes = open(ini, encoding="utf-8").read()

    assert _rodar(ini, action="preferencias") == 0

    assert open(ini, encoding="utf-8").read() == antes


def test_preferencias_nao_aceitam_json(ini, capsys):
    assert _rodar(ini, action="preferencias", json=True) == 1
    assert "não aceita --json" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("chave", "valor", "esperado"),
    [
        ("folder_format", "{artist}/{album}", "Formato personalizado"),
        ("track_format", "{track_title}", "Formato personalizado"),
        ("allow_quality_fallback", "", "(vazio)"),
    ],
)
def test_rotulo_preferencia_mostra_formato_personalizado_ou_vazio(
    chave, valor, esperado
):
    item = {"chave": chave, "opcoes": ()}
    assert config_cmd._rotulo_preferencia(item, valor) == esperado


def test_preferencias_saida_por_eof_cancela_sem_gravar(ini, monkeypatch, capsys):
    def encerrar(_prompt=""):
        raise EOFError

    monkeypatch.setattr("builtins.input", encerrar)
    antes = open(ini, encoding="utf-8").read()

    assert _rodar(ini, action="preferencias") == 0

    assert open(ini, encoding="utf-8").read() == antes
    assert "canceladas" in capsys.readouterr().out


def test_preferencias_ignoram_entradas_invalidas_e_voltam(ini, monkeypatch, capsys):
    respostas = iter(["x", "99", "1", "99", "", "0", "0"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(respostas))

    assert _rodar(ini, action="preferencias") == 0

    saida = capsys.readouterr().out
    assert "Escolha um número da lista" in saida
    assert "Escolha uma opção da lista" in saida
    assert "Nenhuma preferência foi alterada" in saida


def test_preferencias_eof_no_submenu_cancela_sem_gravar(ini, monkeypatch, capsys):
    respostas = iter(["1"])

    def entrada(_prompt=""):
        try:
            return next(respostas)
        except StopIteration as erro:
            raise EOFError from erro

    monkeypatch.setattr("builtins.input", entrada)
    antes = open(ini, encoding="utf-8").read()

    assert _rodar(ini, action="preferencias") == 0

    assert open(ini, encoding="utf-8").read() == antes
    assert "canceladas" in capsys.readouterr().out


def test_preferencias_sair_no_submenu_descarta(ini, monkeypatch, capsys):
    respostas = iter(["1", "q"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(respostas))
    antes = open(ini, encoding="utf-8").read()

    assert _rodar(ini, action="preferencias") == 0

    assert open(ini, encoding="utf-8").read() == antes
    assert "canceladas" in capsys.readouterr().out


def test_preferencias_eof_na_confirmacao_descarta(ini, monkeypatch, capsys):
    respostas = iter(["1", "2", "0"])

    def entrada(_prompt=""):
        try:
            return next(respostas)
        except StopIteration as erro:
            raise EOFError from erro

    monkeypatch.setattr("builtins.input", entrada)
    antes = open(ini, encoding="utf-8").read()

    assert _rodar(ini, action="preferencias") == 0

    assert open(ini, encoding="utf-8").read() == antes
    assert "Preferências não gravadas" in capsys.readouterr().out


def test_preferencias_nao_grava_se_validacao_rejeitar(ini, monkeypatch, capsys):
    respostas = iter(["1", "2", "0", "s"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(respostas))

    def rejeitar(*_args):
        raise config_cmd.ErroConfig("valor inválido para teste")

    monkeypatch.setattr(config_cmd, "_validar_tabela", rejeitar)
    antes = open(ini, encoding="utf-8").read()

    assert _rodar(ini, action="preferencias") == 1

    assert open(ini, encoding="utf-8").read() == antes
    assert "Não alterei nada: valor inválido para teste" in capsys.readouterr().out


def test_preferencias_aceita_chave_sem_regra_da_tabela(ini, monkeypatch):
    respostas = iter(["1", "2", "0", "s"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(respostas))
    tabela = dict(config_cmd.TABELA)
    tabela.pop("default_quality")
    monkeypatch.setattr(config_cmd, "TABELA", tabela)

    assert _rodar(ini, action="preferencias") == 0

    assert "default_quality = 6" in open(ini, encoding="utf-8").read()


def test_preferencias_informa_falha_ao_gravar(ini, monkeypatch, capsys):
    respostas = iter(["1", "2", "0", "s"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(respostas))

    def falhar_gravacao(*_args):
        raise PermissionError("sem permissão")

    monkeypatch.setattr(config_cmd, "_gravar_texto", falhar_gravacao)

    assert _rodar(ini, action="preferencias") == 1

    assert (
        "Não consegui gravar as preferências: sem permissão" in capsys.readouterr().out
    )


def test_set_sem_valor_e_erro_de_uso(ini):
    assert _rodar(ini, action="set", key="default_quality") == 2


def test_resultado_do_set_e_legivel_pelo_configparser(ini):
    _rodar(ini, action="set", key="directory", value="Minha Música")
    cfg = config_cmd.ler_config(ini)
    assert cfg.get("qobuz", "directory") == "Minha Música"
    assert cfg.get("outra", "x") == "1"


# --- arquivo ausente ou vazio ----------------------------------------------------


def test_show_arquivo_ausente_avisa_e_falha(tmp_path, capsys):
    caminho = str(tmp_path / "nao-existe.ini")
    assert _rodar(caminho) == 1
    saida = capsys.readouterr().out
    assert "não existe" in saida and "reset" in saida


def test_show_arquivo_vazio_avisa_e_falha(tmp_path, capsys):
    caminho = tmp_path / "config.ini"
    caminho.write_text("", encoding="utf-8")
    assert _rodar(str(caminho)) == 1
    assert "vazio" in capsys.readouterr().out


def test_show_json_plano_e_codigo_por_estado(tmp_path, capsys):
    # JSON plano igual ao tidal: perfil/arquivo/opcoes, sem "estado";
    # o estado vai no código de saída.
    ausente = str(tmp_path / "x.ini")
    assert _rodar(ausente, json=True) == 1
    dados = json.loads(capsys.readouterr().out)
    assert set(dados) == {"perfil", "arquivo", "opcoes"}

    vazio = tmp_path / "v.ini"
    vazio.write_text("\n", encoding="utf-8")
    assert _rodar(str(vazio), json=True) == 1
    json.loads(capsys.readouterr().out)


def test_show_json_arquivo_bom_sai_0(ini, capsys):
    assert _rodar(ini, json=True) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["perfil"] and dados["opcoes"]


@pytest.mark.parametrize("acao", ["get", "set"])
def test_get_e_set_com_arquivo_ausente_nao_criam_nada(tmp_path, acao, capsys):
    caminho = tmp_path / "x.ini"
    assert _rodar(str(caminho), action=acao, key="k", value="v") == 1
    assert not caminho.exists()
    assert "não existe" in capsys.readouterr().out


def test_path_funciona_mesmo_sem_arquivo(tmp_path, capsys):
    caminho = str(tmp_path / "x.ini")
    assert _rodar(caminho, action="path") == 0
    assert capsys.readouterr().out.strip() == caminho
