"""Assistente de primeira configuração em 6 etapas (desenho aprovado).

Espelha o tidal-dl-ultra 0.5.1: cor primeiro já valendo nas telas
seguintes, login embutido (OAuth/manual/pular), uma pergunta por bloco,
resumo com confirmação e retomada sem repetir cor/login.
"""

import asyncio
import builtins
import configparser
import json

import pytest

from qobuz_dl import assistente, ui

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _terminal_limpo(monkeypatch):
    monkeypatch.delenv("QOBUZ_DL_PROFILE", raising=False)
    monkeypatch.delenv("QOBUZ_DL_DISABLE_KEYRING", raising=False)
    ui.configure(color=False, accent="95;168;211")
    yield
    ui.configure(color=False, accent="95;168;211")


def _responder(monkeypatch, respostas):
    fila = iter(respostas)

    def _input(prompt=""):
        try:
            return next(fila)
        except StopIteration:
            raise EOFError from None

    monkeypatch.setattr(builtins, "input", _input)


def _ler(caminho):
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(caminho, encoding="utf-8")
    return cfg


def _rodar(caminho, **kwargs):
    kwargs.setdefault("escolher_cor_fn", lambda atual: "95;168;211")
    return asyncio.run(assistente.executar(str(caminho), **kwargs))


# Começar, login pulado, pasta, qualidade, nomes, preferências
# (letras + formato + local + tradução + Genius + paralelos + layout), resumo.
_PADRAO = ["", "3", "", "", "", "", "", "", "", "", "", "", "", ""]


def test_fluxo_completo_pulando_login(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    caminho = tmp_path / "config.ini"
    _responder(monkeypatch, list(_PADRAO))
    assert _rodar(caminho) == 0
    out = capsys.readouterr().out
    for trecho in (
        "PRIMEIRA CONFIGURAÇÃO",
        "1  Cor de destaque",
        "[ ETAPA 2 DE 6 · LOGIN ]",
        "[ ETAPA 3 DE 6 · PASTA DE DOWNLOADS ]",
        "[ ETAPA 4 DE 6 · QUALIDADE ]",
        "[ ETAPA 5 DE 6 · NOMES DAS PASTAS E FAIXAS ]",
        "Exemplo: Album/Pink Floyd - The Wall (1979) [FLAC 24/96]",
        "[ ETAPA 6 DE 6 · PREFERÊNCIAS ]",
        "genius.com/api-clients",
        "RESUMO",
        "Próximos passos:",
        "qobuz-dl search pink floyd",
    ):
        assert trecho in out, trecho
    # Sem login, a tradução não presume pt.
    assert "tradução das letras em pt" not in out
    salvo = _ler(caminho)
    assert salvo.get("qobuz", "accent_color") == "95;168;211"
    assert salvo.get("qobuz", "directory") == "Qobuz Downloads"
    assert salvo.get("qobuz", "default_quality") == "27"
    assert salvo.getboolean("qobuz", "fetch_translation") is False
    # Padrão aprovado da letra: lrc + embutida (sem sidecar).
    assert salvo.get("qobuz", "lyrics_format") == "lrc"
    assert salvo.get("qobuz", "lyrics_location") == "embutida"
    assert salvo.getboolean("qobuz", "save_lrc") is False
    assert "Formato da letra:" in out
    assert "Onde gravar a letra:" in out
    assert not salvo.has_option("qobuz", "assistente_incompleto")
    # Chaves silenciosas continuam gravadas via preencher.
    assert salvo.has_option("qobuz", "musicbrainz")
    assert salvo.has_option("qobuz", "max_workers")


def test_login_oauth_embutido_com_armazenamento(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    caminho = tmp_path / "config.ini"

    async def oauth_ok():
        creds = {
            "email": "conta@example.com",
            "user_auth_token": "oauth-token",
            "app_id": "304027809",
            "app_secret": "oauth-secret",
            "user_id": "42",
            "display_name": "Conta",
        }
        return creds, {"language_code": "pt"}

    # Começar, OAuth, armazenamento=arquivo, resto no padrão.
    _responder(
        monkeypatch,
        ["", "1", "2", "", "", "", "", "", "", "", "", "", "", "", "", "", ""],
    )
    assert _rodar(caminho, obter_oauth=oauth_ok) == 0
    out = capsys.readouterr().out
    assert "Onde guardar o token?" in out
    assert "Conta: conta@example.com · idioma pt · pelo navegador" in out
    assert "tradução das letras em pt" in out
    salvo = _ler(caminho)
    assert salvo.get("qobuz", "auth_method") == "oauth"
    assert salvo.getboolean("qobuz", "disable_keyring") is True
    assert salvo.get("qobuz", "account_language") == "pt"
    assert salvo.getboolean("qobuz", "fetch_translation") is True
    assert not salvo.has_option("qobuz", "user_auth_token")
    credenciais = json.loads(
        (tmp_path / "credentials.json").read_text(encoding="utf-8")
    )
    assert credenciais["user_auth_token"] == "oauth-token"


def test_login_manual_falho_troca_para_pular(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    caminho = tmp_path / "config.ini"

    async def manual_falha(email, token):
        raise RuntimeError("token recusado")

    respostas = [
        "",  # começar
        "2",  # manual
        "conta@example.com",
        "token-errado",
        "n",  # não tentar de novo: segue sem login
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",  # etapas 3-6 + resumo
    ]
    _responder(monkeypatch, respostas)
    assert _rodar(caminho, validar_manual=manual_falha) == 0
    out = capsys.readouterr().out
    assert "LOGIN COM TOKEN DO WEB PLAYER" in out
    assert "Falha ao logar" in out
    salvo = _ler(caminho)
    # Credencial quebrada não é salva.
    assert not (tmp_path / "credentials.json").exists()
    assert salvo.get("qobuz", "auth_method") == ""


def test_login_existente_mantido_e_valores_atuais(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    caminho = tmp_path / "config.ini"
    caminho.write_text(
        "[qobuz]\n"
        "accent_color = 180;140;255\n"
        "email = conta@example.com\n"
        "app_id = 304027809\n"
        "secrets = oauth-secret\n"
        "auth_method = oauth\n"
        "account_language = en\n"
        "directory = Minha Biblioteca\n"
        "default_quality = 6\n"
        "disable_keyring = true\n"
        "max_workers = 5\n",
        encoding="utf-8",
    )
    (tmp_path / "credentials.json").write_text(
        json.dumps(
            {
                "user_auth_token": "token-salvo",
                "genius_token": "genius-salvo",
                "auth_method": "oauth",
            }
        ),
        encoding="utf-8",
    )
    # Começar, manter login, resto Enter (valores atuais como padrão).
    _responder(
        monkeypatch, ["", "", "", "", "", "", "", "", "", "", "", "", "", "", "", ""]
    )
    assert _rodar(caminho) == 0
    out = capsys.readouterr().out
    assert "Você já está logado (conta@example.com, pelo navegador)" in out
    assert "Pasta [Minha Biblioteca]" in out
    assert "Qualidade [Enter = 6]" in out
    assert "tradução das letras em en" in out
    assert "Já há um token salvo; Enter mantém." in out
    salvo = _ler(caminho)
    assert salvo.get("qobuz", "directory") == "Minha Biblioteca"
    assert salvo.get("qobuz", "default_quality") == "6"
    assert salvo.get("qobuz", "max_workers") == "5"
    credenciais = json.loads(
        (tmp_path / "credentials.json").read_text(encoding="utf-8")
    )
    assert credenciais["user_auth_token"] == "token-salvo"
    assert credenciais["genius_token"] == "genius-salvo"


def test_interrupcao_retoma_sem_repetir_cor_e_login(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    caminho = tmp_path / "config.ini"
    # Começar, pular login, EOF na pasta.
    _responder(monkeypatch, ["", "3"])
    assert _rodar(caminho) == 130
    out = capsys.readouterr().out
    assert "Configuração interrompida" in out
    assert assistente.etapa_pendente(str(caminho)) == 3
    salvo = _ler(caminho)
    assert salvo.get("qobuz", "accent_color") == "95;168;211"

    def cor_nao_repete(atual):
        raise AssertionError("cor não pode se repetir na retomada")

    # Retomada: começar + etapas 3-6 + resumo, sem cor nem login.
    _responder(
        monkeypatch, ["", "", "", "", "", "", "", "", "", "", "", "", "", "", ""]
    )
    assert _rodar(caminho, escolher_cor_fn=cor_nao_repete) == 0
    out = capsys.readouterr().out
    assert "Retomando da etapa 3" in out
    assert "[ ETAPA 2 DE 6" not in out
    assert assistente.etapa_pendente(str(caminho)) == 0


def test_resumo_recusado_guarda_cor_e_login(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    caminho = tmp_path / "config.ini"
    _responder(monkeypatch, [*_PADRAO[:-1], "n"])
    assert _rodar(caminho) == 130
    assert assistente.etapa_pendente(str(caminho)) == 3


def test_qualidade_e_formato_invalidos_repetem(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    caminho = tmp_path / "config.ini"
    respostas = [
        "",
        "3",  # começar, pular login
        "",  # pasta
        "99",
        "7",  # qualidade inválida, depois válida
        "{desconhecido}",
        "",  # formato pasta inválido, depois padrão
        "",  # formato faixa
        "n",  # letras não: some .lrc/tradução/Genius
        "99",
        "2",  # paralelos inválido, depois válido
        "errado",
        "compacto",  # layout inválido, depois válido
        "",  # resumo
    ]
    _responder(monkeypatch, respostas)
    assert _rodar(caminho) == 0
    out = capsys.readouterr().out
    assert "Placeholder desconhecido: {desconhecido}" in out
    assert "Token do Genius" not in out
    salvo = _ler(caminho)
    assert salvo.get("qobuz", "default_quality") == "7"
    assert salvo.getboolean("qobuz", "fetch_lyrics") is False
    assert salvo.get("qobuz", "max_workers") == "2"
    assert salvo.get("qobuz", "interactive_layout") == "compacto"


def test_pasta_invalida_repete(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    arquivo = tmp_path / "arquivo.txt"
    arquivo.write_text("x", encoding="utf-8")
    caminho = tmp_path / "config.ini"
    respostas = [
        "",
        "3",
        str(arquivo),
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
    ]
    _responder(monkeypatch, respostas)
    assert _rodar(caminho) == 0
    assert _ler(caminho).get("qobuz", "directory") == "Qobuz Downloads"


def test_perfil_novo_na_boas_vindas(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("QOBUZ_DL_PROFILE", "casa")
    caminho = tmp_path / "config.ini"
    _responder(monkeypatch, list(_PADRAO))
    assert _rodar(caminho) == 0
    assert "Perfil: casa (novo)" in capsys.readouterr().out


def test_cor_nas_etapas_seguintes(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    ui.configure(color=True, accent="95;168;211")
    caminho = tmp_path / "config.ini"
    _responder(monkeypatch, list(_PADRAO))
    assert _rodar(caminho, escolher_cor_fn=lambda atual: "180;140;255") == 0
    out = capsys.readouterr().out
    # Título da etapa 2 e comando em accent (Roxo Lavanda), explicação não.
    assert "\033[38;2;180;140;255m" in out
    etapa2 = out.split("[ ETAPA 2 DE 6")[0]
    assert "\033[38;2;180;140;255m" in etapa2


@pytest.mark.parametrize(
    "valor, esperado",
    [
        ("", "Azul Aço (padrão)"),
        ("95;168;211", "Azul Aço"),
        ("red", "red (255;0;0)"),
        ("vermelho", "vermelho (255;0;0)"),
        ("1;2;3", "Personalizada (1;2;3)"),
        ("lixo", "inválida (lixo) -- vale a padrão"),
    ],
)
def test_nome_cor_no_resumo(valor, esperado):
    # O resumo diz a verdade: nome válido com o RGB que vale, inválido
    # marcado como inválido (vale a padrão, sem bloquear o assistente).
    assert assistente._nome_cor(valor) == esperado
