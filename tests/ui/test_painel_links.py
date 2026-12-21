"""Painel ``LINKS`` clicável (OSC 8) da ponte local ``ui/links.py``.

Captura a saída em 40 e 80 colunas: o retângulo fecha nas duas
larguras, o rótulo legível fica em accent, a URL quebra só
visualmente (segmentos OSC 8 com o mesmo destino, concatenação exata,
sem espaço/quebra dentro da URL) e, sem cor, sai texto puro.
"""

import re

import pytest

from qobuz_dl import inspector, ui
from qobuz_dl.ui.links import eh_url, link_clicavel, painel_com_links, painel_links

pytestmark = pytest.mark.ui

_URL_FAIXA = "https://open.qobuz.com/track/123456789"
_URL_ALBUM = (
    "https://music.apple.com/br/album/exemplo-muito-longo/1234567890?i=987654321"
)
_LINKS = [
    ("Faixa no Qobuz", _URL_FAIXA),
    ("Álbum na Apple Music", _URL_ALBUM),
]
_OSC8 = re.compile(r"\x1b\]8;;([^\x1b]*)\x1b\\([^\x1b]*)\x1b\]8;;\x1b\\")
_ANSI = re.compile(r"\x1b(?:\[[0-9;]*m|\]8;;[^\x1b]*\x1b\\)")


def _sem_ansi(texto):
    return _ANSI.sub("", texto)


def _segmentos(texto, url):
    return [visivel for destino, visivel in _OSC8.findall(texto) if destino == url]


@pytest.fixture
def terminal(monkeypatch):
    blocos = []
    monkeypatch.setattr(ui, "emit", lambda texto="", end="\n": blocos.append(texto))
    monkeypatch.delenv("QOBUZ_DL_BOX", raising=False)
    monkeypatch.delenv("QOBUZ_DL_BOX_WIDTH", raising=False)
    ui.configure(color=True, unicode=True)
    return blocos


@pytest.mark.parametrize("largura", [40, 80])
def test_painel_links_retangulo_e_url_inteira(terminal, monkeypatch, largura):
    monkeypatch.setattr(ui, "raw_width", lambda *a, **k: largura)
    ap = ui.apresentacao()
    linhas = painel_links(ap, _LINKS)
    texto = "\n".join(linhas)
    visiveis = [_sem_ansi(linha) for linha in linhas]

    # Retângulo fechado na largura da apresentação (teto 72, terminal-1).
    assert visiveis[0].startswith("╭─ LINKS ")
    assert visiveis[0].endswith("╮")
    assert visiveis[-1].startswith("╰") and visiveis[-1].endswith("╯")
    assert all(
        linha.startswith("│") and linha.endswith("│") for linha in visiveis[1:-1]
    )
    assert all(ui._cell_width(linha) == ap.largura for linha in visiveis)
    assert ap.largura == min(72, largura - 1)

    # Rótulos legíveis, iguais aos do tidal, dentro da caixa.
    assert any("Faixa no Qobuz:" in linha for linha in visiveis)
    assert any("Álbum na Apple Music:" in linha for linha in visiveis)

    # Cada URL é uma linha lógica clicável: os segmentos visuais são
    # OSC 8 para o mesmo destino e concatenam a URL exata, sem espaço.
    for _rotulo, url in _LINKS:
        segmentos = _segmentos(texto, url)
        assert segmentos
        assert "".join(segmentos) == url
        assert all(" " not in segmento for segmento in segmentos)
    if largura == 40:
        # No estreito a URL longa quebra visualmente em vários segmentos.
        assert len(_segmentos(texto, _URL_ALBUM)) > 1


@pytest.mark.parametrize("largura", [40, 80])
def test_inspect_mostra_links_dentro_do_painel(terminal, monkeypatch, largura):
    monkeypatch.setattr(ui, "raw_width", lambda *a, **k: largura)
    detalhes = {
        "tecnico": {"Arquivo": "faixa.flac"},
        "tags": {"TITLE": "Exemplo"},
        "grupos": [
            ("IDS DO QOBUZ", [("URL do álbum", "https://open.qobuz.com/album/42")]),
            ("LINKS", _LINKS),
        ],
        "capas": [],
        "letras": {
            "embutida": False,
            "sincronizada": False,
            "linhas": 0,
            "previa": "",
            "lrc": None,
        },
        "problemas": [],
    }
    inspector._mostrar_detalhes(detalhes)
    texto = "\n".join(str(bloco) for bloco in terminal)
    visivel = _sem_ansi(texto)

    assert "╭─ LINKS " in visivel
    # A URL solta do grupo de IDs entra no mesmo painel, com o rótulo dela.
    assert "URL do álbum:" in visivel
    for url in (_URL_FAIXA, _URL_ALBUM, "https://open.qobuz.com/album/42"):
        assert "".join(_segmentos(texto, url)) == url
    # Nada de link fora da caixa: toda linha visível com URL é de painel.
    for linha in visivel.splitlines():
        if "https://" in linha:
            assert linha.startswith("│") and linha.endswith("│")


def test_sem_cor_sai_texto_puro_sem_osc8(terminal, monkeypatch):
    monkeypatch.setattr(ui, "raw_width", lambda *a, **k: 40)
    ui.configure(color=False)
    linhas = painel_links(ui.apresentacao(), _LINKS)
    texto = "\n".join(linhas)
    assert "\x1b]8" not in texto
    # Sem clique, cada URL sai inteira numa linha só, fora do
    # retângulo, pronta para copiar (nada de remontar segmentos).
    assert _URL_FAIXA in linhas
    assert _URL_ALBUM in linhas
    assert not any("│" in linha for linha in linhas if "https://" in linha)


def test_espelho_do_atalho_nao_recebe_osc8(terminal, monkeypatch):
    monkeypatch.setattr(ui, "raw_width", lambda *a, **k: 80)
    monkeypatch.setattr(ui.estado, "espelho", lambda texto: None)
    assert link_clicavel(_URL_FAIXA) == _URL_FAIXA


def test_valor_que_nao_e_url_nao_vira_osc8(terminal, monkeypatch):
    monkeypatch.setattr(ui, "raw_width", lambda *a, **k: 80)
    assert not eh_url("qobuz:track:123")
    assert not eh_url("https://exemplo.com/com espaço")
    assert not eh_url("https://exemplo.com/\x1b]8;;https://mal.example")
    linhas = painel_links(ui.apresentacao(), [("Referência", "texto livre sem link")])
    texto = "\n".join(linhas)
    assert "\x1b]8" not in texto
    assert "texto livre sem link" in _sem_ansi(texto)


def test_painel_sem_links_e_vazio(terminal):
    assert painel_links(ui.apresentacao(), []) == []
    assert painel_links(ui.apresentacao(), [("Faixa no Qobuz", "  ")]) == []


@pytest.mark.parametrize("largura", [40, 80])
def test_painel_com_links_mantem_pares_e_url_clicavel(
    terminal, monkeypatch, largura
):
    # O desenho do sync-playlist: um retângulo só, URL primeiro.
    monkeypatch.setattr(ui, "raw_width", lambda *a, **k: largura)
    ap = ui.apresentacao()
    linhas = painel_com_links(
        ap,
        "SINCRONIZAÇÃO DE PLAYLIST",
        pares=[("Playlist", "Exemplo"), ("Faixas", 3), ("Pasta", "Musicas")],
        links=[("URL", "https://play.qobuz.com/playlist/123456789")],
        links_antes=True,
    )
    texto = "\n".join(linhas)
    visiveis = [_sem_ansi(linha) for linha in linhas]
    assert visiveis[0].startswith("╭─ SINCRONIZAÇÃO DE PLAYLIST ")
    assert all(ui._cell_width(linha) == ap.largura for linha in visiveis)
    url = "https://play.qobuz.com/playlist/123456789"
    assert "".join(_segmentos(texto, url)) == url
    assert any("Playlist:" in linha for linha in visiveis)
