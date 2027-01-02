"""Painel/resumo/versão: respiro sincronizado, viva truncada/barra,
resumo artista+destino e filename padrão com ``({version})``.

Espírito do ``test_versao_resumo_linha_viva`` do tidal: painel que
já deixou um branco não ganha o segundo da viva, permanente
substitui a viva na mesma linha, barra tqdm suprime a transitória,
subtítulo do resumo é ``Artista — Título`` principal sem duplicar
com par Destino final, e a versão entra no nome padrão sem
duplicar sufixo explícito (``Live Forever`` + ``Live`` mantém).
"""

from __future__ import annotations

import re
import sys

from qobuz_dl import ui
from qobuz_dl.auxiliares import demora
from qobuz_dl.auxiliares.demora import ConfigDemora, VigiaDemora
from qobuz_dl.configuracao import constants
from qobuz_dl.downloads import downloader

ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))")


class Relogio:
    def __init__(self) -> None:
        self.agora = 1000.0

    def __call__(self) -> float:
        return self.agora

    def avancar(self, segundos: float) -> None:
        self.agora += segundos


def _vigia(relogio, saida, **kwargs):
    return VigiaDemora(
        ConfigDemora(
            largura=kwargs.pop("largura", 80),
            tty=kwargs.pop("tty", True),
            cor=False,
            unicode=True,
            escrever=saida.append,
            relogio=relogio,
            **kwargs,
        )
    )


# ---------------------------------------------------------------- respiro
def test_painel_branco_previo_viva_sem_segundo_branco():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida)
    # Painel imprimiu e deixou exatamente um branco depois.
    vigia.registrar_saida_permanente(ultima_vazia=True)
    assert vigia.branco_ja_impresso()
    espera = vigia.iniciar("buscando capa", servico="Apple", item="Álbum")
    relogio.avancar(5)
    vigia.tick()
    assert saida and not saida[0].startswith("\n")  # um branco só
    assert saida[0].startswith("\r\033[K[*]")
    espera.concluir()


def test_conteudo_fora_de_bloco_viva_abre_um_branco_e_em_bloco_cola():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida)
    vigia.registrar_saida_permanente(ultima_vazia=False, em_bloco=False)
    espera = vigia.iniciar("buscando capa", servico="Apple")
    relogio.avancar(5)
    vigia.tick()
    assert saida[0].startswith("\n\r\033[K")
    espera.concluir()
    saida.clear()
    # Dentro do bloco da faixa: colada, sem branco interno.
    vigia.registrar_saida_permanente(ultima_vazia=False, em_bloco=True)
    espera = vigia.iniciar("buscando letra", servico="Qobuz")
    relogio.avancar(5)
    vigia.tick()
    assert saida[0].startswith("\r\033[K")
    espera.concluir()


def test_permanente_substitui_viva_na_mesma_linha():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida)
    vigia.registrar_saida_permanente(ultima_vazia=True)
    espera = vigia.iniciar("buscando capa", servico="Apple")
    relogio.avancar(31)
    vigia.tick()  # permanente [!] na mesma linha do slot
    assert any("[!]" in linha for linha in saida)
    assert not any(linha.startswith("\n\n") for linha in saida)
    espera.concluir()


def test_emit_box_sincroniza_respiro_com_demora(capsys, monkeypatch):
    monkeypatch.setattr(ui, "_status_inline_supported", lambda: True)
    ui.emit_box("ÁLBUM", ["Título: X"])
    assert demora.branco_ja_impresso()
    ui.step_inline("Buscando capa")
    saida = capsys.readouterr().out
    assert "\n\n\n" not in saida  # painel 1 branco, viva sem segundo
    assert "Buscando capa" in saida


# ------------------------------------------------------------------- viva
def test_step_inline_trunca_celulas_largura_menos_um_piso_8(capsys, monkeypatch):
    monkeypatch.setattr(ui, "_status_inline_supported", lambda: True)
    monkeypatch.setattr(ui, "raw_width", lambda *a, **k: 20)
    ui.emit("antes")
    ui.step_inline("Título muito longo que quebraria a linha viva inteira")
    linha = ANSI.sub("", capsys.readouterr().out).splitlines()[-1]
    assert ui._cell_width(linha) <= 19
    monkeypatch.setattr(ui, "raw_width", lambda *a, **k: 5)
    ui.step_inline("Outra etapa longa demais")
    linha = ANSI.sub("", capsys.readouterr().out).splitlines()[-1]
    assert ui._cell_width(linha) <= 8  # piso 8


def test_barra_ativa_suprime_viva_e_step_inline(capsys, monkeypatch):
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida)
    vigia.definir_barra_ativa(True)
    espera = vigia.iniciar("baixando", servico="Qobuz")
    relogio.avancar(10)
    vigia.tick()
    assert saida == []  # stall é o postfix da barra
    vigia.definir_barra_ativa(False)
    vigia.tick()
    assert saida  # barra saiu, viva volta
    espera.concluir()

    monkeypatch.setattr(ui, "_status_inline_supported", lambda: True)
    demora.definir_barra_ativa(True)
    try:
        ui.step_inline("Etapa durante a barra")
        assert "Etapa durante a barra" not in capsys.readouterr().out
    finally:
        demora.definir_barra_ativa(False)
    assert not demora.barra_ativa()


def test_stdout_pipe_stderr_tty_viva_no_stderr_e_sem_tty_nada(monkeypatch):
    class Fluxo:
        def __init__(self, tty):
            self._tty = tty
            self.texto = ""

        def isatty(self):
            return self._tty

        def fileno(self):
            raise OSError("sem fd")

        def write(self, texto):
            self.texto += texto

        def flush(self):
            pass

    saida, erros = Fluxo(False), Fluxo(True)
    monkeypatch.setattr(sys, "stdout", saida)
    monkeypatch.setattr(sys, "stderr", erros)
    monkeypatch.setattr(ui, "_status_inline_supported", lambda: False)
    ui.step_inline("Buscando capa")
    assert "Buscando capa" in erros.texto
    assert "Buscando capa" not in saida.texto

    # Sem TTY nenhum: nada de transitória (etapa permanente).
    monkeypatch.setattr(sys, "stderr", Fluxo(False))
    monkeypatch.setattr(demora, "_terminal_vivo", lambda: False)
    assert demora.terminal_vivo() is False
    ui.step_inline("Outra etapa")
    assert "\r" not in saida.texto


def test_viva_tags_respeita_branco_e_barra(monkeypatch):
    from qobuz_dl.tags.retro_tags import _VivaTags

    relogio = [100.0]
    escritas = []
    viva = _VivaTags(
        escrever=escritas.append, tty=True, largura=40, relogio=lambda: relogio[0]
    )
    viva.etapa("x", "Capa", "Apple", 30.0)
    ui.estado.ultima_linha_vazia = True  # painel já deixou o branco
    relogio[0] = 105.0
    viva.tick()
    assert escritas and not escritas[0].startswith("\n")
    demora.definir_barra_ativa(True)
    try:
        viva.tick()
        assert escritas[-1] == "\r\033[K\n"  # barra dona: viva some
    finally:
        demora.definir_barra_ativa(False)
    viva.parar()


# ----------------------------------------------------------------- resumo
def test_subtitulo_resumo_artista_principal_sem_duplicar():
    assert downloader.subtitulo_resumo("Banda", "Disco") == "Banda — Disco"
    assert downloader.subtitulo_resumo("Banda", "Banda — Disco") == "Banda — Disco"
    assert downloader.subtitulo_resumo("Banda", "Banda - Disco") == "Banda - Disco"
    assert downloader.subtitulo_resumo("", "Disco") == "Disco"
    assert downloader.subtitulo_resumo("Banda", "") == "Banda"
    assert downloader.subtitulo_resumo("Banda", "Banda") == "Banda"


def test_par_destino_final_qualidade_e_incomplete(tmp_path):
    base = tmp_path / "QobuzDownloads"
    final = base / "Album" / "Banda - Disco (2026) [FLAC 24/96]"
    assert downloader._par_destino(final, base) == [
        ("Destino", "Album/Banda - Disco (2026) [FLAC 24/96]", "info")
    ]
    incompleto = base / "Album" / "[INCOMPLETE] Banda - Disco (2026) [FLAC 16/44.1]"
    rotulo = downloader._par_destino(incompleto, base)[0][1]
    assert "[INCOMPLETE]" in rotulo and "[FLAC 16/44.1]" in rotulo
    assert downloader._par_destino(None, base) == []


# ----------------------------------------------------------------- versão
def _nome_padrao(titulo, versao, explicito=False, template=None):
    attr = downloader.Download._get_filename_attr(
        "Banda",
        {
            "id": 1,
            "title": titulo,
            "version": versao,
            "parental_warning": explicito,
            "track_number": 1,
            "media_number": 1,
        },
        {"title": "Disco", "artist": {"name": "Banda"}},
    )
    from ultra_core.biblioteca.nomes import limpar_nome

    from qobuz_dl.auxiliares.marcador_explicito import stem_com_marcador

    modelo = template or constants.DEFAULT_TRACK
    limpo = dict(attr, explicit="", ExplicitFlag="")
    return stem_com_marcador(limpar_nome(modelo.format(**limpo)), explicito)


def test_padrao_com_versao_e_multi_disco():
    assert "({version})" in constants.DEFAULT_TRACK
    assert "({version})" in constants.DEFAULT_MULTIPLE_DISC_TRACK
    assert _nome_padrao("Song", "Live") == "01. Song (Live)"
    assert _nome_padrao("Song", "") == "01. Song"  # sem () nem espaço duplo
    assert _nome_padrao("Song", None) == "01. Song"
    multi = _nome_padrao(
        "Song", "Remix", template=constants.DEFAULT_MULTIPLE_DISC_TRACK
    )
    assert multi == "01.01 - Song (Remix)"


def test_versao_sufixo_explicito_nao_duplica_e_live_forever_mantem():
    assert _nome_padrao("Live Forever", "Live") == "01. Live Forever (Live)"
    assert _nome_padrao("Song (Live)", "Live") == "01. Song (Live)"
    assert _nome_padrao("Song [Live]", "live") == "01. Song (live)"
    assert _nome_padrao("Song", "(Live)") == "01. Song (Live)"


def test_versao_explicito_e_o_ultimo_token():
    assert _nome_padrao("Song", "Live", explicito=True) == "01. Song (Live) 🅴"
    assert _nome_padrao("Song (Live)", "Live", explicito=True) == "01. Song (Live) 🅴"


def test_custom_existente_preservado_como_escrito():
    # Custom sem {version}: continua sem versão no nome.
    assert (
        _nome_padrao("Song", "Live", template="{track_number}. {track_title_base}")
        == "01. Song"
    )
    # Custom com {track_title}: título completo já traz a versão.
    assert (
        _nome_padrao("Live Forever", "Live", template="{artist} - {track_title}")
        == "Banda - Live Forever (Live)"
    )


def test_playlist_track_title_nao_duplica_versao():
    attr = downloader.Download._get_filename_attr(
        "Banda",
        {
            "id": 1,
            "title": "Song (Live)",
            "version": "Live",
            "track_number": 1,
            "media_number": 1,
        },
        {"title": "Disco", "artist": {"name": "Banda"}},
    )
    assert attr["track_title"] == "Song (Live)"


def test_organize_versao_da_faixa_nao_do_album(tmp_path, monkeypatch):
    from qobuz_dl.biblioteca import library_organizer as organizer

    arquivo = tmp_path / "faixa.flac"
    arquivo.write_bytes(b"dummy")
    tags = {
        "TITLE": ["Song (Live)"],
        "ALBUM": ["Disco (Deluxe)"],
        "ARTIST": ["Banda"],
        "ALBUMARTIST": ["Banda"],
        "ALBUM_VERSION": ["Deluxe"],
        "TRACKNUMBER": ["1"],
    }
    monkeypatch.setattr(organizer, "_read_tag_values", lambda _path: (tags, None))
    attrs = organizer.metadata_for_file(str(arquivo))
    assert attrs["track_title_base"] == "Song"
    assert attrs["version"] == "Live"  # do TITLE, não o Deluxe do álbum
    assert attrs["album_version"] == "Deluxe"

    tags_sem_versao = dict(tags, TITLE=["Song"])
    monkeypatch.setattr(
        organizer, "_read_tag_values", lambda _path: (tags_sem_versao, None)
    )
    attrs = organizer.metadata_for_file(str(arquivo))
    assert attrs["version"] == ""  # não herda a versão do álbum
    assert attrs["track_title_base"] == "Song"


def test_assistente_preview_sem_parenteses_vazios():
    from qobuz_dl.auxiliares.assistente import _EXEMPLO_FAIXA, _exemplo

    assert _exemplo(constants.DEFAULT_TRACK, _EXEMPLO_FAIXA) == "01. Speak to Me"


def test_respiro_sincronizar_externa_parcial_e_reiniciar():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida)
    assert vigia.estado_linha_viva() == "desconhecido"
    assert vigia.sincronizar_respiro(branco_impresso=True) is True
    assert vigia.estado_linha_viva() == "branco"
    assert vigia.sincronizar_respiro() is True  # só consulta
    assert vigia.assumir_linha_viva("etapa") == "\r\033[K"
    # Viva ocupando: sincronizar/externa não apagam o slot.
    assert vigia.sincronizar_respiro(branco_impresso=False) is True
    assert vigia.registrar_saida_externa("texto\n") is True
    vigia.reiniciar_linha_viva()
    assert vigia.estado_linha_viva() == "desconhecido"
    assert vigia.registrar_saida_externa("parcial", fim="") is False
    assert vigia.estado_linha_viva() == "parcial"
    assert vigia.assumir_linha_viva("etapa", em_bloco=False) == "\n\n\r\033[K"
    vigia.reiniciar_linha_viva()
    vigia.registrar_saida_permanente(ultima_vazia=False, parcial=True, em_bloco=True)
    assert vigia.assumir_linha_viva("local") == "\n\r\033[K"
    vigia.reiniciar_linha_viva()
    assert vigia.registrar_saida_externa("", fim="\n") is True
    assert vigia.estado_linha_viva() == "branco"


def test_barra_ativa_contador_contexto_e_modulo():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida)
    assert vigia.definir_barra_ativa(True) is True
    assert vigia.definir_barra_ativa(True) is True
    assert vigia.definir_barra_ativa(False) is True  # aninhada segura
    assert vigia.barra_ativa()
    assert vigia.definir_barra_ativa(False) is False
    with demora.marcar_barra_ativa():
        assert demora.barra_ativa()
        with demora.marcar_barra_ativa(False):
            assert demora.barra_ativa()
    assert not demora.barra_ativa()
    demora.registrar_saida_permanente(ultima_vazia=True)
    assert demora.branco_ja_impresso()
    assert demora.estado_linha_viva() == "branco"
    assert demora.sincronizar_respiro(em_bloco=False) is True
    assert demora.registrar_saida_externa("x\n\n") is True
    assert demora.assumir_linha_viva("etapa") == "\r\033[K"
    demora.definir_etapa_ativa(False)
    assert demora.estado_linha_viva() == "slot_limpo"
    demora.reiniciar_linha_viva()
    assert demora.estado_linha_viva() == "desconhecido"


def test_com_versao_ponte_nucleo_antigo_e_novo():
    assert constants._com_versao("{track_title_base} ({version}) {explicit}") == (
        "{track_title_base} ({version}) {explicit}"
    )
    assert constants._com_versao("{track_title_base} {explicit}") == (
        "{track_title_base} ({version}) {explicit}"
    )
    assert constants._com_versao("{track_title_base}") == (
        "{track_title_base} ({version})"
    )


def test_subtitulo_resumo_usa_nome_resumo_do_nucleo(monkeypatch):
    import types

    modulo = types.ModuleType("ultra_core.ui.apresentacao")
    modulo.nome_resumo = lambda artista, titulo: f"{artista} :: {titulo}"
    monkeypatch.setitem(sys.modules, "ultra_core.ui.apresentacao", modulo)
    assert downloader.subtitulo_resumo("Banda", "Disco") == "Banda :: Disco"


def test_truncar_celulas_viva_ansi_e_largo():
    texto = "\x1b[31mTítulo muito longo demais\x1b[0m"
    cortado = ui._truncar_celulas_viva(texto, 10)
    assert ui._cell_width(cortado) <= 10
    assert cortado.endswith("\x1b[0m")
    assert ui._truncar_celulas_viva("curto", 20) == "curto"
    assert ui._cell_width(ui._truncar_celulas_viva("x" * 50, 8)) <= 8


def test_viva_tags_estreita_trunca_celulas():
    from qobuz_dl.tags.retro_tags import _VivaTags

    relogio = [100.0]
    escritas = []
    viva = _VivaTags(
        escrever=escritas.append, tty=True, largura=12, relogio=lambda: relogio[0]
    )
    viva.etapa("x", "Buscando capa do álbum", "Apple Music", 30.0)
    relogio[0] = 105.0
    viva.tick()
    linha = ANSI.sub("", escritas[-1]).strip()
    assert ui._cell_width(linha) <= 11
    viva.parar()


def test_separar_versao_titulo_tracos_e_colchetes():
    from qobuz_dl.auxiliares.marcador_explicito import separar_versao_titulo

    assert separar_versao_titulo("Song - Live", "Live") == ("Song", "Live")
    assert separar_versao_titulo("Song — Live", "live") == ("Song", "live")
    assert separar_versao_titulo("Song [Remix]") == ("Song", "Remix")
    assert separar_versao_titulo("Song", "[Remix]") == ("Song", "Remix")
    assert separar_versao_titulo("", "") == ("", "")


def test_organize_tag_version_manda_sobre_titulo(tmp_path, monkeypatch):
    from qobuz_dl.biblioteca import library_organizer as organizer

    arquivo = tmp_path / "faixa.flac"
    arquivo.write_bytes(b"dummy")
    tags = {
        "TITLE": ["Song (Live)"],
        "ALBUM": ["Disco"],
        "ARTIST": ["Banda"],
        "ALBUMARTIST": ["Banda"],
        "VERSION": ["Acoustic"],
        "TRACKNUMBER": ["1"],
    }
    monkeypatch.setattr(organizer, "_read_tag_values", lambda _path: (tags, None))
    attrs = organizer.metadata_for_file(str(arquivo))
    assert attrs["version"] == "Acoustic"
    assert attrs["track_title_base"] == "Song (Live)"
