"""Extras opcionais `crypto`/`keyring` e a ponte de utilidades.

`cryptography` e `keyring` saíram do núcleo (igual ao tidal-dl-ultra):
sem eles o programa importa, baixa o caminho comum e degrada com aviso
claro -- nunca com ImportError na partida. A ponte
(`auxiliares/utilidades.py`) cobre aiolimiter/filelock/wcwidth usando
a primitiva do ultra-core quando ele publicar a fatia, o pacote avulso
quando instalado, ou a reserva local equivalente.
"""

import asyncio
import os
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from qobuz_dl.api import auth as auth_mod
from qobuz_dl.auxiliares import doctor, utilidades
from qobuz_dl.downloads import downloader

pytestmark = pytest.mark.unit


def _segmento_cifrado() -> tuple[bytes, bytes]:
    """Segmento MP4 mínimo com um quadro marcado como cifrado."""
    uuid = bytes(range(16))
    buf = bytearray(80)
    buf[0:4] = (80).to_bytes(4, "big")
    buf[4:8] = b"uuid"
    buf[8:24] = uuid
    buf[28:32] = (64).to_bytes(4, "big")  # onde o quadro começa
    buf[32] = 8  # tamanho do contador
    buf[33:36] = (1).to_bytes(3, "big")  # um quadro
    buf[36:40] = (16).to_bytes(4, "big")  # tamanho do quadro
    buf[42:44] = (1).to_bytes(2, "big")  # flags: cifrado
    buf[64:80] = b"x" * 16
    return bytes(buf), uuid


class TestSemCryptography:
    def test_segmento_sem_uuid_nao_precisa_de_crypto(self, monkeypatch):
        monkeypatch.setattr(downloader, "Cipher", None)
        assert downloader._decrypt_qobuz_segment(b"abc", b"k" * 16, None) == b"abc"

    def test_segmento_cifrado_sem_crypto_avisa_claro(self, monkeypatch):
        monkeypatch.setattr(downloader, "Cipher", None)
        dados, uuid = _segmento_cifrado()
        with pytest.raises(RuntimeError, match=r"qobuz-dl-ultra\[crypto\]"):
            downloader._decrypt_qobuz_segment(dados, b"k" * 16, uuid)

    def test_qopy_sem_crypto_avisa_claro(self, monkeypatch):
        from qobuz_dl.api import qopy

        monkeypatch.setattr(qopy, "_CRYPTO_AVAILABLE", False)
        cliente = SimpleNamespace(session_infos="a.b", sec="00")
        with pytest.raises(RuntimeError, match=r"qobuz-dl-ultra\[crypto\]"):
            qopy.Client._derive_session_key(cliente)


class TestSemKeyring:
    def test_login_cai_para_arquivo_com_aviso_unico(
        self, tmp_path, monkeypatch, caplog
    ):
        monkeypatch.setitem(sys.modules, "keyring", None)  # import falha
        monkeypatch.setattr(auth_mod, "_AVISOU_SEM_KEYRING", False)
        caminho = str(tmp_path / "credentials.json")
        store = auth_mod.CredentialStore(caminho, use_keyring=True)
        creds = auth_mod.Credentials(user_auth_token="token-de-teste")
        with caplog.at_level("WARNING", logger=auth_mod.logger.name):
            onde = store.save(creds)
            store.save(creds)  # segunda vez não repete o aviso
        assert onde == caminho
        assert store.load().user_auth_token == "token-de-teste"
        avisos = [r for r in caplog.records if "keyring" in r.getMessage()]
        assert len(avisos) == 1
        assert "qobuz-dl-ultra[keyring]" in avisos[0].getMessage()

    def test_doctor_trata_crypto_e_keyring_como_opcionais(self):
        assert "cryptography" not in doctor.REQUIRED_MODULES
        assert "keyring" not in doctor.REQUIRED_MODULES
        assert "extra 'crypto'" in doctor.OPTIONAL_MODULES["cryptography"]
        assert "extra 'keyring'" in doctor.OPTIONAL_MODULES["keyring"]


@pytest.mark.slow
def test_programa_importa_sem_cryptography_e_sem_keyring():
    """Subprocesso com os dois pacotes bloqueados: partida sem crash."""
    codigo = """
import sys
sys.modules["cryptography"] = None
sys.modules["keyring"] = None
import qobuz_dl.cli
from qobuz_dl.downloads import downloader
from qobuz_dl.api import qopy
assert downloader.Cipher is None
assert qopy._CRYPTO_AVAILABLE is False
assert qobuz_dl.cli.keyring is None
print("ok")
"""
    resultado = subprocess.run(
        [sys.executable, "-c", codigo],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        timeout=120,
    )
    assert resultado.returncode == 0, resultado.stderr
    assert "ok" in resultado.stdout


class TestPonteUtilidades:
    def test_origens_conhecidas(self):
        assert utilidades.origem_limitador() in ("nucleo", "aiolimiter", "local")
        assert utilidades.origem_trava() in ("nucleo", "filelock", "local")
        assert utilidades.origem_largura() in ("nucleo", "wcwidth", "local")

    async def test_limitador_local_respeita_taxa(self):
        limitador = utilidades.LimitadorAssincrono(2, 0.2)
        inicio = time.monotonic()
        for _ in range(2):  # rajada inicial não espera
            async with limitador:
                pass
        assert time.monotonic() - inicio < 0.05
        async with limitador:  # terceira ficha espera a reposição
            pass
        assert time.monotonic() - inicio >= 0.08

    async def test_criar_limitador_usa_pacote_ou_reserva(self, monkeypatch):
        # Sem núcleo e sem aiolimiter: reserva local equivalente.
        monkeypatch.setitem(utilidades._sondado, "nucleo", False)
        monkeypatch.setitem(utilidades._sondado, "aiolimiter", False)
        limitador = utilidades.criar_limitador(8, 1.0)
        assert isinstance(limitador, utilidades.LimitadorAssincrono)
        async with limitador:
            pass

    def test_trava_local_exclui_e_estoura_timeout(self, tmp_path, monkeypatch):
        monkeypatch.setitem(utilidades._sondado, "nucleo", False)
        monkeypatch.setitem(utilidades._sondado, "filelock", False)
        alvo = str(tmp_path / "nomes.json")
        with utilidades.trava_de_arquivo(alvo):
            with pytest.raises(TimeoutError):
                with utilidades.trava_de_arquivo(alvo, timeout=0.1):
                    pass
        with utilidades.trava_de_arquivo(alvo, timeout=0.1):
            pass  # liberou: entra de novo

    def test_largura_texto_casos(self):
        assert utilidades.largura_texto("") == 0
        assert utilidades.largura_texto("abc") == 3
        assert utilidades.largura_texto("ção") == 3
        assert utilidades.largura_texto("á") == 1  # combinante não soma
        assert utilidades.largura_texto("中文") == 4
        assert utilidades.largura_texto("\x1b[31mabc\x1b[0m") == 3

    def test_largura_local_sem_nucleo_nem_wcwidth(self, monkeypatch):
        monkeypatch.setitem(utilidades._sondado, "nucleo", False)
        monkeypatch.setitem(utilidades._sondado, "texto_nucleo", False)
        monkeypatch.setitem(utilidades._sondado, "wcwidth", False)
        assert utilidades.origem_largura() == "local"
        assert utilidades.largura_texto("中文a") == 5

    def test_fila_guardar_nome_sob_trava_preserva_os_dois(self, tmp_path):
        from qobuz_dl.auxiliares.fila import Fila

        fila = Fila(str(tmp_path))
        fila.guardar_nome("album:1", "Um")
        fila.guardar_nome("album:2", "Dois")
        assert fila.nomes() == {"album:1": "Um", "album:2": "Dois"}
        # O arquivo da trava pode ficar (reserva local) ou sair na
        # liberação (filelock novo): o contrato é o nome preservado.

    def test_limitador_nao_bloqueia_o_loop(self):
        async def cenario():
            limitador = utilidades.LimitadorAssincrono(1, 0.05)
            async with limitador:
                pass
            tarefa = asyncio.ensure_future(limitador.acquire())
            await asyncio.sleep(0.01)
            assert not tarefa.done()  # esperando a ficha, sem travar
            await tarefa

        asyncio.run(cenario())


class TestRegressoesDevin:
    def test_trava_nao_trunca_o_arquivo_de_dados(self, tmp_path):
        # O FileLock abre o caminho literal (versões antigas truncam):
        # a ponte trava sempre o `<caminho>.lock` ao lado, nunca o dado.
        dados = tmp_path / "nomes.json"
        dados.write_text('{"album:1": "Um"}', encoding="utf-8")
        with utilidades.trava_de_arquivo(str(dados)):
            assert dados.read_text(encoding="utf-8") == '{"album:1": "Um"}'
        assert dados.read_text(encoding="utf-8") == '{"album:1": "Um"}'

    async def test_limitador_acompanha_requests_per_minute(self, monkeypatch):
        # O login pode criar o limitador com o padrão (480/min) antes de
        # o config aplicar requests_per_minute: a taxa nova tem de valer.
        from qobuz_dl.api import qopy

        taxas = []

        class LimitadorFake:
            def __init__(self, taxa, periodo):
                taxas.append((taxa, periodo))

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_exc):
                return None

        monkeypatch.delenv("QOBUZ_API_RATE_LIMIT", raising=False)
        monkeypatch.setattr(qopy, "AsyncLimiter", LimitadorFake)
        cliente = qopy.Client()
        async with cliente._api_rate_slot():
            pass
        cliente.requests_per_minute = 120
        async with cliente._api_rate_slot():
            pass
        assert taxas == [(8.0, 1.0), (2.0, 1.0)]
