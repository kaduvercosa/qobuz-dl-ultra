"""Testa a checagem dos executaveis externos (ffmpeg, fpcalc).

BUG QUE ESTE ARQUIVO TRAVA
--------------------------
O projeto nao tinha nenhum `shutil.which`. Descobria a ausencia do ffmpeg via
`FileNotFoundError` ao rodar o subprocess dentro de `verify_audio_integrity()`
-- uma funcao que roda **por arquivo**. Um album de 14 faixas gerava 14
mensagens de falha que pareciam 14 arquivos corrompidos, quando o problema era
um so' e era de instalacao, nao de download.

Agora `checar_binarios_externos()` avisa UMA vez na inicializacao, com a
instrucao de instalacao, e `verify_audio_integrity()` consulta o cache.
"""

import logging
import os

import pytest

from qobuz_dl import utils


def _binario(pasta, nome):
    pasta.mkdir(parents=True, exist_ok=True)
    if os.name == "nt" and "." not in nome:
        nome = f"{nome}.exe"
    caminho = pasta / nome
    caminho.write_text("#!/bin/sh\n", encoding="utf-8")
    caminho.chmod(0o755)
    return caminho


class TestEncontrarBinario:
    def test_acha_binario_que_existe(self):
        """`sh` existe em qualquer Unix. Se nem isso for achado, a funcao esta
        quebrada e nao e' o ambiente que esta estranho."""
        assert utils.encontrar_binario("sh")

    def test_devolve_none_para_inexistente(self):
        assert utils.encontrar_binario("binario_que_nao_existe_zzz999") is None

    def test_memoriza_o_resultado(self, monkeypatch, tmp_path):
        """O cache existe porque `verify_audio_integrity()` roda por arquivo --
        sem ele, um album de 100 faixas faz 100 varreduras do PATH."""
        from qobuz_dl.auxiliares import ffmpeg as _ffmpeg

        utils._BINARIOS_CHECADOS.clear()
        _ffmpeg.limpar_caches()
        esperado = _binario(tmp_path / "bin", "ffmpeg")
        monkeypatch.setenv("PATH", str(tmp_path / "bin"))
        monkeypatch.delenv("APPDIR", raising=False)

        assert utils.encontrar_binario("ffmpeg") == str(esperado)
        # Some do PATH: o cache continua valendo na mesma execução.
        monkeypatch.setenv("PATH", str(tmp_path / "vazio"))
        for _ in range(4):
            assert utils.encontrar_binario("ffmpeg") == str(esperado)
        utils._BINARIOS_CHECADOS.clear()
        _ffmpeg.limpar_caches()

    def test_memoriza_tambem_a_ausencia(self, monkeypatch, tmp_path):
        """Cachear so' o sucesso deixaria o caso RUIM (binario ausente) fazendo
        uma varredura de PATH por arquivo -- exatamente o cenario lento."""
        from qobuz_dl.auxiliares import ffmpeg as _ffmpeg

        utils._BINARIOS_CHECADOS.clear()
        _ffmpeg.limpar_caches()
        monkeypatch.setenv("PATH", str(tmp_path / "vazio"))
        monkeypatch.delenv("APPDIR", raising=False)
        monkeypatch.setattr(utils, "_DIRS_EXTRA", [])

        assert utils.encontrar_binario("ffmpeg") is None
        # Aparece depois: ausência memorizada continua valendo.
        _binario(tmp_path / "vazio", "ffmpeg")
        for _ in range(4):
            assert utils.encontrar_binario("ffmpeg") is None
        utils._BINARIOS_CHECADOS.clear()
        _ffmpeg.limpar_caches()

    def test_procura_no_appdir_do_a_shell(self, monkeypatch, tmp_path):
        """O a-Shell (iPad) traz ffmpeg nativo em $APPDIR/bin, que nem sempre
        esta no PATH do processo Python. Sem esta busca extra, o usuario de
        iPad receberia "ffmpeg nao encontrado" tendo ffmpeg instalado."""
        from qobuz_dl.auxiliares import ffmpeg as _ffmpeg

        utils._BINARIOS_CHECADOS.clear()
        _ffmpeg.limpar_caches()
        falso = _binario(tmp_path / "bin", "ffmpeg")
        monkeypatch.setenv("PATH", str(tmp_path / "vazio"))
        monkeypatch.delenv("APPDIR", raising=False)
        monkeypatch.setattr(utils, "_DIRS_EXTRA", [str(tmp_path / "bin")])

        assert utils.encontrar_binario("ffmpeg") == str(falso)
        utils._BINARIOS_CHECADOS.clear()
        _ffmpeg.limpar_caches()


class TestChecarBinariosExternos:
    """Os avisos saem pela UI (`ui.warn` + `ui.wrapped`), nao pelo logging.

    A troca foi deliberada: o `logger.warning` original era uma linha unica de
    ~200 caracteres, e a ponte de logging do projeto serializa a escrita mas
    NAO quebra linha -- num terminal de 32/40 colunas o texto saia cortado no
    meio da palavra. Por isso estes testes leem `capsys`, e nao `caplog`.
    """

    def test_avisa_uma_vez_sobre_ffmpeg_ausente(self, sem_binarios, capsys):
        r = utils.checar_binarios_externos()

        saida = capsys.readouterr().out
        assert r["ffmpeg"] is None
        assert saida.count("ffmpeg nao encontrado") == 1
        # O aviso precisa ser ACIONAVEL: dizer o que instalar.
        assert "instale com" in saida.lower()

    def test_nao_cobra_fpcalc_de_quem_nao_pediu(self, sem_binarios, capsys):
        """Quem so' quer baixar um album nao deve ver aviso de Chromaprint."""
        r = utils.checar_binarios_externos(precisa_fpcalc=False)

        assert r["fpcalc"] is None
        assert "fpcalc" not in capsys.readouterr().out

    def test_cobra_fpcalc_quando_pedido(self, sem_binarios, capsys):
        utils.checar_binarios_externos(precisa_fpcalc=True)

        saida = capsys.readouterr().out
        assert "fpcalc nao encontrado" in saida
        assert "libchromaprint-tools" in saida

    def test_silencio_quando_tudo_esta_presente(self, monkeypatch, capsys, tmp_path):
        from qobuz_dl.auxiliares import ffmpeg as _ffmpeg

        utils._BINARIOS_CHECADOS.clear()
        _ffmpeg.limpar_caches()
        _binario(tmp_path / "bin", "ffmpeg")
        _binario(tmp_path / "bin", "fpcalc")
        monkeypatch.setenv("PATH", str(tmp_path / "bin"))
        monkeypatch.delenv("APPDIR", raising=False)

        r = utils.checar_binarios_externos(precisa_fpcalc=True)

        assert r["ffmpeg"] and r["fpcalc"]
        assert capsys.readouterr().out.strip() == ""
        utils._BINARIOS_CHECADOS.clear()
        _ffmpeg.limpar_caches()

    def test_cai_para_logging_sem_a_ui(self, sem_binarios, monkeypatch, caplog):
        """A funcao tem de continuar usavel fora da CLI (importada por um
        script), onde a UI pode nao estar disponivel."""
        import builtins

        real = builtins.__import__

        def bloqueia_ui(nome, *a, **k):
            if nome == "qobuz_dl" and a and a[2] and "ui" in a[2]:
                raise ImportError("ui indisponivel (simulado)")
            return real(nome, *a, **k)

        monkeypatch.setattr(builtins, "__import__", bloqueia_ui)

        with caplog.at_level(logging.WARNING, logger="qobuz_dl.utils"):
            utils.checar_binarios_externos()

        assert [x for x in caplog.records if "ffmpeg" in x.getMessage()]


class TestVerifyAudioIntegrity:
    def test_sem_ffmpeg_devolve_motivo_claro(self, sem_binarios, tmp_path):
        """ANTES: sem ffmpeg, cada arquivo levantava FileNotFoundError, o que
        na saida parecia corrupcao de audio. DEPOIS: mensagem que diz que a
        VERIFICACAO nao aconteceu -- nao que o arquivo esta ruim."""
        f = tmp_path / "faixa.flac"
        f.write_bytes(b"fLaC" + b"\x00" * 64)

        ok, motivo = utils.verify_audio_integrity(str(f))

        assert ok is None
        assert "ffmpeg" in motivo.lower()
        assert "nao verificada" in motivo.lower()

    def test_arquivo_inexistente(self, tmp_path):
        ok, motivo = utils.verify_audio_integrity(str(tmp_path / "nada.flac"))
        assert ok is False
        assert "nao encontrado" in motivo.lower()


class TestOrdemDaChecagem:
    """Trava o bug de POSICAO da chamada, nao o comportamento dela."""

    def _rodar_sem_binarios(self, args, monkeypatch, capsys):
        import sys

        from qobuz_dl import utils

        # Isola os binários com PATH vazio e sem $APPDIR
        from qobuz_dl.auxiliares import ffmpeg as _ffmpeg
        from qobuz_dl.cli import main

        monkeypatch.setenv("PATH", "")
        monkeypatch.delenv("APPDIR", raising=False)
        monkeypatch.setattr(utils, "_DIRS_EXTRA", [])
        _ffmpeg.definir_local_explicito(None)
        _ffmpeg.limpar_caches()
        utils._BINARIOS_CHECADOS.clear()

        # Injeta os argumentos direto na CLI
        monkeypatch.setattr(sys, "argv", ["qobuz-dl", *args])

        try:
            main()
        except SystemExit:
            pass

        saida = capsys.readouterr()
        return saida.out + saida.err

    @pytest.mark.slow
    def test_aviso_de_fpcalc_alcanca_find_duplicates(
        self, tmp_path, monkeypatch, capsys
    ):
        saida = self._rodar_sem_binarios(
            ["--find-duplicates", str(tmp_path)], monkeypatch, capsys
        )
        assert "fpcalc nao encontrado" in saida

    @pytest.mark.slow
    def test_aviso_de_ffmpeg_aparece_uma_vez_so(self, tmp_path, monkeypatch, capsys):
        saida = self._rodar_sem_binarios(
            ["--find-duplicates", str(tmp_path)], monkeypatch, capsys
        )
        assert saida.count("[!] ffmpeg nao encontrado") == 1

    @pytest.mark.slow
    def test_avisos_nao_estouram_terminal_estreito(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setenv("COLUMNS", "32")
        saida = self._rodar_sem_binarios(
            ["--find-duplicates", str(tmp_path)], monkeypatch, capsys
        )

        bloco = [
            linha
            for linha in saida.splitlines()
            if "nao encontrado" in linha or linha.startswith("    ")
        ]
        estouros = [linha for linha in bloco if len(linha) > 32]
        assert not estouros, "aviso estourou 32 colunas:\n" + "\n".join(estouros)
