"""Testa só os "guard clauses" (saídas antecipadas) de
`_checar_genuinidade()` em qobuz_dl/inspector.py -- as condições que
decidem se a análise espectral roda ou não. A análise em si (decodificar
áudio via ffmpeg + FFT com numpy) fica de fora de propósito: exigiria
arquivos de áudio reais e não dá pra verificar o resultado numérico sem
rodar de verdade, o que não é seguro fazer às cegas num teste que eu não
consigo executar aqui.

`numpy` é FAKEADO via `sys.modules` em todos os testes (mesmo nos que
"têm" numpy disponível) -- assim os testes não dependem de numpy estar
de fato instalado no ambiente que roda a suíte; só a ausência DELE no
sys.modules (forçada com `sys.modules["numpy"] = None`) importa pro
primeiro teste.
"""

import sys

import pytest

from qobuz_dl import inspector

pytestmark = pytest.mark.unit


@pytest.fixture
def numpy_fake(monkeypatch):
    """Garante que `import numpy` funcione sem precisar do pacote de
    verdade instalado -- a função só faz o import, não usa nada dele
    antes dos guard clauses que estes testes checam."""
    monkeypatch.setitem(sys.modules, "numpy", type(sys)("numpy_fake"))


class TestGuardClauses:
    def test_sem_numpy_devolve_indisponivel_com_motivo(self, monkeypatch):
        # None em sys.modules força ImportError mesmo se numpy estiver
        # de fato instalado no ambiente que roda a suíte.
        monkeypatch.setitem(sys.modules, "numpy", None)

        resultado = inspector._checar_genuinidade("faixa.flac", 44100, 200)

        assert resultado["disponivel"] is False
        assert "numpy" in resultado["motivo"].lower()

    def test_sem_ffmpeg_devolve_indisponivel_com_motivo(self, numpy_fake, monkeypatch):
        monkeypatch.setattr(inspector, "encontrar_binario", lambda nome: None)

        resultado = inspector._checar_genuinidade("faixa.flac", 44100, 200)

        assert resultado["disponivel"] is False
        assert "ffmpeg" in resultado["motivo"].lower()

    @pytest.mark.parametrize(
        "sample_rate,duracao_s",
        [
            (None, 200),
            (44100, None),
            (44100, 0),
            (44100, 2.9),  # abaixo do mínimo de 3s
        ],
    )
    def test_dados_insuficientes_devolve_indisponivel(
        self, numpy_fake, monkeypatch, sample_rate, duracao_s
    ):
        monkeypatch.setattr(
            inspector, "encontrar_binario", lambda nome: "/usr/bin/ffmpeg"
        )

        resultado = inspector._checar_genuinidade("faixa.flac", sample_rate, duracao_s)

        assert resultado["disponivel"] is False


_ERRO_ASHELL = (
    "descriptor '__name__' for 'type' objects doesn't apply to "
    "'numpy._ArrayFunctionDispatcher'"
)


def _numpy_que_explode(monkeypatch, ponto):
    """numpy falso que levanta o TypeError visto no a-Shell no meio do cálculo."""
    fake = type(sys)("numpy_quebrado")
    fake.float32 = float

    def explode(*_a, **_k):
        raise TypeError(_ERRO_ASHELL)

    if ponto == "frombuffer":
        fake.frombuffer = explode
    else:  # hanning: frombuffer devolve amostras suficientes antes
        fake.frombuffer = lambda *_a, **_k: [0.0] * 2048
        fake.hanning = explode
    monkeypatch.setitem(sys.modules, "numpy", fake)
    monkeypatch.setattr(inspector, "encontrar_binario", lambda nome: "/usr/bin/ffmpeg")
    monkeypatch.setattr(
        inspector.subprocess,
        "run",
        lambda *_a, **_k: type("R", (), {"returncode": 0, "stdout": b"\x00" * 8192})(),
    )


class TestNumpyIncompativel:
    """numpy instalado mas quebrado degrada igual a numpy ausente."""

    @pytest.mark.parametrize("ponto", ["frombuffer", "hanning"])
    def test_typeerror_no_calculo_degrada_com_motivo(self, monkeypatch, ponto):
        _numpy_que_explode(monkeypatch, ponto)

        resultado = inspector._checar_genuinidade("faixa.flac", 44100, 200)

        assert resultado["disponivel"] is False
        assert "numpy" in resultado["motivo"]
        assert "TypeError" in resultado["motivo"]
        assert "restante do relatório" in resultado["motivo"]

    def test_relatorio_e_json_saem_com_numpy_quebrado(self, monkeypatch, capsys):
        _numpy_que_explode(monkeypatch, "frombuffer")
        genuinidade = inspector._checar_genuinidade("faixa.flac", 44100, 200)

        inspector._mostrar_autenticidade("faixa.flac", genuinidade)
        saida = capsys.readouterr().out
        assert "AUTENTICIDADE" in saida
        assert "numpy" in saida

        dados_json = inspector._json_autenticidade(genuinidade)
        assert dados_json["disponivel"] is False
        assert dados_json["motivo"] == genuinidade["motivo"]

    def test_analisar_arquivo_completo_nao_derruba(self, monkeypatch):
        # Arquivo + --completo: o espectro quebra, o resto sai.
        _numpy_que_explode(monkeypatch, "frombuffer")
        detalhes = {"_sample_rate": 44100, "_duracao_s": 200}
        monkeypatch.setattr(
            inspector.inspect_data, "ler_arquivo", lambda caminho: detalhes
        )
        monkeypatch.setattr(inspector.inspect_data, "completar", lambda d: d)

        detalhes_saida, genuinidade = inspector._analisar_arquivo(
            "faixa.flac", completo=True, espectro=True, falar=False
        )

        assert detalhes_saida is detalhes
        assert genuinidade["disponivel"] is False

    def test_log_sem_traceback_para_nao_quebrar_json_verboso(self, monkeypatch, caplog):
        # devin #100: exc_info no log de debug sairia no stdout em
        # `inspect --json --verbose`, antes do JSON.
        import logging

        _numpy_que_explode(monkeypatch, "frombuffer")
        with caplog.at_level(logging.DEBUG):
            resultado = inspector._checar_genuinidade("faixa.flac", 44100, 200)
        assert resultado["disponivel"] is False
        assert all(r.exc_info is None for r in caplog.records)
