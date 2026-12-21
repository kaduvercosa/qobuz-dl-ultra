"""Painéis ``LINKS``/``COMMENT`` clicáveis da ponte local ``ui/links.py``.

Captura a saída em 40, 72 e 80 colunas: o retângulo mantém a largura
única (não alarga para caber a URL), o rótulo legível fica em accent
e a URL sai inteira numa linha lógica só dentro da caixa -- sem
segmentos de linhas duras, que cortavam o clique no a-Shell (ele não
entende OSC 8 e detecta a URL pelo texto visível). Sem cor/TTY, sai
texto puro com a URL inteira. O COMMENT do ``inspect`` é
destrinchado: cada parte na sua linha, links em linhas próprias.
"""

import re

import pytest

from qobuz_dl import inspect_data, inspector, ui
from qobuz_dl.ui.links import (
    eh_url,
    link_clicavel,
    painel_com_links,
    painel_comentario,
    painel_links,
)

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


def _osc8(texto, url):
    """Textos visíveis envolvidos em OSC 8 para ``url`` (um por link)."""
    return [visivel for destino, visivel in _OSC8.findall(texto) if destino == url]


@pytest.fixture
def terminal(monkeypatch):
    blocos = []
    monkeypatch.setattr(ui, "emit", lambda texto="", end="\n": blocos.append(texto))
    monkeypatch.delenv("QOBUZ_DL_BOX", raising=False)
    monkeypatch.delenv("QOBUZ_DL_BOX_WIDTH", raising=False)
    ui.configure(color=True, unicode=True)
    return blocos


@pytest.mark.parametrize("largura", [40, 72, 80])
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
    # O painel não alarga para caber a URL: topo, fundo e linhas sem
    # URL têm exatamente a largura única da apresentação.
    assert ap.largura == min(72, largura - 1)
    assert ui._cell_width(visiveis[0]) == ap.largura
    assert ui._cell_width(visiveis[-1]) == ap.largura
    for linha in visiveis[1:-1]:
        if "https://" not in linha:
            assert ui._cell_width(linha) == ap.largura

    # Rótulos legíveis, iguais aos do tidal, dentro da caixa.
    assert any("Faixa no Qobuz:" in linha for linha in visiveis)
    assert any("Álbum na Apple Music:" in linha for linha in visiveis)

    # Cada URL é UMA linha lógica só, inteira entre as bordas, num
    # único OSC 8: nada de segmentos em linhas duras (no a-Shell, sem
    # OSC 8, tocar num segmento abria só aquele pedaço). Quem quebra
    # visualmente é o terminal, sobre a mesma linha lógica.
    for _rotulo, url in _LINKS:
        assert _osc8(texto, url) == [url]
        linhas_url = [linha for linha in visiveis if url in linha]
        assert len(linhas_url) == 1
        assert linhas_url[0].startswith(f"│ {url}")
        assert linhas_url[0].endswith("│")
        if len(url) > ap.largura - 4:
            # Mais larga que o painel: sem preenchimento nem quebra,
            # a borda fecha a linha lógica depois da URL inteira.
            assert linhas_url == [f"│ {url} │"]


@pytest.mark.parametrize("largura", [40, 72, 80])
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
        assert _osc8(texto, url) == [url]
    # Nada de link fora da caixa nem partido: toda linha visível com
    # URL é a linha lógica inteira do painel, entre as bordas.
    for linha in visivel.splitlines():
        if "https://" in linha:
            assert linha.startswith("│ https://") and linha.endswith(" │")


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


@pytest.mark.parametrize("largura", [40, 72, 80])
def test_painel_com_links_mantem_pares_e_url_clicavel(terminal, monkeypatch, largura):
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
    assert ui._cell_width(visiveis[0]) == ap.largura
    assert ui._cell_width(visiveis[-1]) == ap.largura
    url = "https://play.qobuz.com/playlist/123456789"
    assert _osc8(texto, url) == [url]
    linhas_url = [linha for linha in visiveis if url in linha]
    assert len(linhas_url) == 1
    assert linhas_url[0].startswith(f"│ {url}") and linhas_url[0].endswith("│")
    assert any("Playlist:" in linha for linha in visiveis)


_COMMENT = "\n".join(
    [
        "Fonte: Qobuz",
        "Qualidade: FLAC 24-bit / 96 kHz / Estéreo",
        "Máx. no Qobuz: 24-bit / 192 kHz",
        "Hi-res: Sim",
        "Duração: 3:45",
        "Tipo: Álbum",
        "Lançamento: 01/01/2020",
        "Trk ID: 123456789",
        f"Faixa Qobuz: {_URL_FAIXA}",
        "Álbum Qobuz: https://open.qobuz.com/album/abcdef123456",
        f"Faixa Apple Music: {_URL_ALBUM}",
        "Capa embutida: 1.2 MiB | Original | Solicitada: org",
        "Capa: Apple Music",
        "Letra: Qobuz (sincronizada)",
        "Nota pessoal: ouvir no fone",
        "ouvir de novo amanhã",
    ]
)


def test_destrinchar_comentario_parte_por_parte():
    partes = inspect_data.destrinchar_comentario(_COMMENT)
    assert partes[:3] == [
        ("Fonte", "Qobuz"),
        ("Qualidade", "FLAC 24-bit / 96 kHz / Estéreo"),
        ("Máx. no Qobuz", "24-bit / 192 kHz"),
    ]
    # Link ganha o rótulo legível do painel LINKS e fica inteiro.
    assert ("Faixa no Qobuz", _URL_FAIXA) in partes
    assert ("Faixa na Apple Music", _URL_ALBUM) in partes
    # O " | " da capa é texto da parte, não separador (formato atual).
    assert ("Capa embutida", "1.2 MiB | Original | Solicitada: org") in partes
    assert partes[-2:] == [
        ("Nota pessoal", "ouvir no fone"),
        ("Nota", "ouvir de novo amanhã"),
    ]
    # Formato antigo do MP3: linha única separada por " | ".
    antigo = (
        "Fonte: Qobuz | Qualidade: MP3 320 kbps / Estéreo | Trk ID: 42 | "
        f"Faixa Qobuz: {_URL_FAIXA}"
    )
    assert inspect_data.destrinchar_comentario(antigo) == [
        ("Fonte", "Qobuz"),
        ("Qualidade", "MP3 320 kbps / Estéreo"),
        ("Trk ID", "42"),
        ("Faixa no Qobuz", _URL_FAIXA),
    ]
    assert inspect_data.destrinchar_comentario("Qobuz | 24b/96kHz | Estéreo") == [
        ("Nota", "Qobuz | 24b/96kHz | Estéreo")
    ]
    # URL no meio do texto sai como link próprio, sem perder o texto.
    assert inspect_data.destrinchar_comentario(f"Veja: {_URL_FAIXA} depois") == [
        ("Link", _URL_FAIXA),
        ("Veja", "depois"),
    ]
    # Vários links na mesma nota: todos clicáveis, texto preservado.
    assert inspect_data.destrinchar_comentario(
        "Nota: encarte em https://example.org/booklet e créditos em "
        "https://example.org/credits no fim"
    ) == [
        ("Nota", "encarte em"),
        ("Link", "https://example.org/booklet"),
        ("Nota", "e créditos em"),
        ("Link", "https://example.org/credits"),
        ("Nota", "no fim"),
    ]
    # Parêntese balanceado é da URL; o da frase, não.
    assert inspect_data.destrinchar_comentario(
        "Nota: (veja https://example.org/a_(b))"
    ) == [("Nota", "(veja"), ("Link", "https://example.org/a_(b)")]
    # COMMENT repetido fundido com " / " separa de novo nos prefixos.
    assert inspect_data.destrinchar_comentario(
        "Fonte: Qobuz\nTipo: Álbum / Capa: Apple Music"
    ) == [("Fonte", "Qobuz"), ("Tipo", "Álbum"), ("Capa", "Apple Music")]
    # Vários COMM (idiomas) entram todos, sem duplicar o mesmo inteiro.
    grupos = inspect_data.agrupar_tags(
        {"comentario": "Fonte: Qobuz"},
        {
            "COMM::eng": "Fonte: Qobuz",
            "COMM::por": "Nota: segunda língua",
            "COMMENT": "Fonte: Qobuz",
        },
    )
    assert dict(grupos)["COMMENT"] == [
        ("Fonte", "Qobuz"),
        ("Nota", "segunda língua"),
    ]
    assert inspect_data.destrinchar_comentario(None) == []
    assert inspect_data.destrinchar_comentario("") == []


@pytest.mark.parametrize("largura", [40, 72, 80])
def test_inspect_destrincha_comment_no_painel(terminal, monkeypatch, largura):
    monkeypatch.setattr(ui, "raw_width", lambda *a, **k: largura)
    # Accent visível no teste (sem COLOR_ON ele nasce vazio).
    monkeypatch.setattr(ui, "HIGHLIGHT", "\x1b[38;2;1;2;3m")
    grupos = inspect_data.agrupar_tags(
        {"titulo": "Exemplo", "comentario": _COMMENT},
        {"TITLE": "Exemplo", "COMMENT": _COMMENT},
    )
    # O COMMENT não cai mais no bloco único de OUTRAS TAGS.
    assert [titulo for titulo, _ in grupos] == ["IDENTIFICAÇÃO", "COMMENT"]
    detalhes = {
        "tecnico": {"Arquivo": "faixa.flac"},
        "tags": {"TITLE": "Exemplo", "COMMENT": _COMMENT},
        "grupos": grupos,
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
    linhas = visivel.splitlines()
    ap = ui.apresentacao()
    assert ap.largura == min(72, largura - 1)

    ini = next(i for i, linha in enumerate(linhas) if "╭─ COMMENT " in linha)
    fim = next(i for i, linha in enumerate(linhas) if i > ini and linha.startswith("╰"))
    painel = linhas[ini : fim + 1]
    # Mesma largura dos demais painéis: não alarga para caber a URL.
    assert ui._cell_width(painel[0]) == ap.largura
    assert ui._cell_width(painel[-1]) == ap.largura
    for linha in painel[1:-1]:
        if "https://" not in linha:
            assert ui._cell_width(linha) == ap.largura
    # Cada parte na sua linha, com o rótulo próprio.
    for rotulo in (
        "Fonte",
        "Qualidade",
        "Máx. no Qobuz",
        "Hi-res",
        "Duração",
        "Tipo",
        "Lançamento",
        "Trk ID",
        "Capa embutida",
        "Capa",
        "Letra",
        "Nota pessoal",
    ):
        assert any(linha.startswith(f"│ {rotulo}") for linha in painel), rotulo
    assert any("Qobuz (sincronizada)" in linha for linha in painel)
    # Links em linhas próprias: rótulo legível, URL inteira na
    # seguinte, uma linha lógica só dentro do retângulo.
    for rotulo, url in (
        ("Faixa no Qobuz", _URL_FAIXA),
        ("Álbum no Qobuz", "https://open.qobuz.com/album/abcdef123456"),
        ("Faixa na Apple Music", _URL_ALBUM),
    ):
        assert any(linha.startswith(f"│ {rotulo}:") for linha in painel)
        linhas_url = [linha for linha in painel if url in linha]
        assert len(linhas_url) == 1
        assert linhas_url[0].startswith(f"│ {url}")
        assert linhas_url[0].endswith("│")
        if len(url) > ap.largura - 4:
            assert linhas_url == [f"│ {url} │"]
        assert _osc8(texto, url) == [url]
    # Rótulos em accent_color (o escape do accent abre a linha do
    # rótulo, tanto no par quanto no link).
    accent = ui.apresentacao().terminal.accent.escape
    assert accent
    brutas = texto.splitlines()
    assert any(accent in linha and "Fonte" in _sem_ansi(linha) for linha in brutas)
    assert any(
        accent in linha and "Faixa no Qobuz:" in _sem_ansi(linha) for linha in brutas
    )


def test_comment_sem_cor_url_inteira_texto_puro(terminal, monkeypatch):
    monkeypatch.setattr(ui, "raw_width", lambda *a, **k: 40)
    ui.configure(color=False)
    linhas = painel_comentario(
        ui.apresentacao(), inspect_data.destrinchar_comentario(_COMMENT)
    )
    texto = "\n".join(linhas)
    assert "\x1b" not in texto
    assert linhas[0] == "COMMENT"
    assert "Fonte: Qobuz" in linhas
    assert "Qualidade: FLAC 24-bit / 96 kHz / Estéreo" in linhas
    # Sem clique (NO_COLOR/sem TTY): cada URL inteira, numa linha só.
    assert _URL_FAIXA in linhas
    assert _URL_ALBUM in linhas
    assert not any("│" in linha for linha in linhas if "https://" in linha)
