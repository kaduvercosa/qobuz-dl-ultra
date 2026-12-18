"""Snapshots do visual unificado (ultra-core 0.6.0), sem cor.

O desenho é o mesmo do tidal-dl-ultra: painel de 72, pares
``Rótulo: valor``, bloco por item, resumo explicado e comando sugerido.
Estes snapshots travam o texto dos modos principais para a próxima
mudança visual ser deliberada, não acidental.
"""

import re

import pytest

from qobuz_dl import ui

pytestmark = pytest.mark.ui

_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _texto(linhas):
    return "\n".join(_ANSI.sub("", linha) for linha in linhas)


@pytest.fixture(autouse=True)
def terminal_fixo(monkeypatch):
    monkeypatch.setattr(ui, "raw_width", lambda *a, **k: 80)
    monkeypatch.delenv("QOBUZ_DL_BOX", raising=False)
    monkeypatch.delenv("QOBUZ_DL_BOX_WIDTH", raising=False)


def test_snapshot_cabecalho_retroativo():
    ap = ui.apresentacao()
    texto = _texto(
        ap.painel(
            "TAGS RETROATIVAS",
            pares=[
                ui.Par("Pasta", "/musica"),
                ui.Par("Arquivos", "3"),
                ui.Par("Simulação", "sim (nada será gravado)", tom_rotulo="atencao"),
                ui.Par("Paralelismo", "3"),
            ],
        )
        + ap.legenda_cores()
    )
    assert "TAGS RETROATIVAS" in texto
    assert "Pasta" in texto and ":" in texto and "/musica" in texto
    assert "Paralelismo" in texto
    assert max(len(linha) for linha in texto.splitlines()) <= 72


def test_snapshot_bloco_com_diff():
    ap = ui.apresentacao()
    texto = _texto(
        ap.blocos_itens(
            [
                ui.BlocoItem(
                    "Song1",
                    status="alterado",
                    detalhes=[ui.Par("Resultado", "tags corrigidas")],
                    diffs=[
                        ui.DiffCampo("TITLE", antigos=("Song 1",), novos=("Song1",))
                    ],
                    indice=(1, 3),
                ),
                ui.BlocoItem(
                    "Song2",
                    status="inalterado",
                    detalhes=[ui.Par("Resultado", "já estava certo")],
                    indice=(2, 3),
                ),
            ]
        )
    )
    assert "[+] [1/3] Song1" in texto
    assert "[-] [2/3] Song2" in texto
    assert "~ TITLE:" in texto
    assert "- Song 1" in texto and "+ Song1" in texto


def test_snapshot_resumo_explicado_com_comando():
    ap = ui.apresentacao()
    texto = _texto(
        ap.resumo(
            "RESUMO",
            [
                ui.LinhaResumo("Corrigidas", "2", "faixas regravadas"),
                ui.LinhaResumo("Erros", "0", tom="inalterado"),
            ],
            conclusao="Tags retroativas concluídas.",
            comando="qobuz-dl tags --undo abc",
            rotulo_comando="Para desfazer",
        )
    )
    assert "RESUMO" in texto
    assert (
        "Corrigidas:" in texto or "Corrigidas" in texto and "faixas regravadas" in texto
    )
    assert "Erros" in texto
    assert "Para desfazer:" in texto and "qobuz-dl tags --undo abc" in texto


def test_snapshot_erro_sem_login():
    ap = ui.apresentacao()
    texto = _texto(
        ap.conclusao("Você não está logado.", status="erro")
        + ap.comando_sugerido("qobuz-dl login", rotulo="Para entrar")
    )
    assert "[!] Você não está logado." in texto
    assert "Para entrar:" in texto and "qobuz-dl login" in texto


def test_snapshot_config_um_painel():
    ap = ui.apresentacao()
    texto = _texto(
        ap.painel(
            "CONFIG",
            pares=[
                ui.Par("PERFIL", "padrão"),
                ui.Par("ARQUIVO", "/tmp/config.ini"),
                ui.Par("DIRECTORY", "Qobuz Downloads"),
                ui.Par("LYRICS", "True"),
                ui.Par("PROXY", ""),
            ],
        )
    )
    assert texto.count("╭") == 1
    assert "PERFIL" in texto and "LYRICS" in texto and "True" in texto
    assert "(vazio)" not in texto


def test_qualidade_e_indice_do_download():
    from qobuz_dl.downloader import dados_resumo, qualidade_texto

    assert qualidade_texto("FLAC", 24, 96) == "FLAC 24-bit/96 kHz"
    dados = dados_resumo(
        [{"titulo": "Song1", "status": "ok", "qualidade": "FLAC 24-bit/96 kHz"}]
    )
    assert dados["qualidade"] == "FLAC 24-bit/96 kHz · 1 faixa"
    indice = ui.index_from_meta(
        {"track_number": 1},
        {"tracks": {"items": [{}, {}, {}]}},
    )
    assert indice == "01/03"
