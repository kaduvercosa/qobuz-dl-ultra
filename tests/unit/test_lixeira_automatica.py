"""Limpeza automática da lixeira (.Trash do a-Shell/iOS).

Fora do iOS é no-op; dentro, retenção/teto/graça/throttle valem
iguais nos três programas, sem seguir symlink e sem derrubar o
comando por erro de item.
"""

from __future__ import annotations

import configparser
import os
from types import SimpleNamespace

import pytest

from qobuz_dl.auxiliares import lixeira

AGORA = __import__("time").time() + 30 * 86400.0
DIA = 86400.0


def _casa_ios(tmp_path):
    casa = tmp_path / "Containers" / "Data" / "Application" / "UUID"
    (casa / "Documents" / ".Trash").mkdir(parents=True)
    return casa


def _entrada(casa, nome, *, idade_dias, conteudo=b"x" * 100):
    caminho = casa / "Documents" / ".Trash" / nome
    caminho.write_bytes(conteudo)
    mtime = AGORA - idade_dias * DIA
    os.utime(caminho, (mtime, mtime))
    return caminho


def _limpar(casa, **kwargs):
    kwargs.setdefault("agora", AGORA)
    kwargs.setdefault("espaco_livre", 100 * 1024**3)
    return lixeira.limpar_lixeira(casa=str(casa), sistema="ios", **kwargs)


def _chegada_antiga(monkeypatch):
    """Simula item que chegou à lixeira há muito (ctime velho).

    Nos testes com relógio real a entrada nasce agora (ctime novo =
    graça); a referência volta a ser o mtime p/ isolar o gatilho.
    """
    monkeypatch.setattr(
        lixeira, "_referencia_entrada", lambda info: float(info.st_mtime)
    )


def test_fora_do_ios_e_noop(tmp_path):
    casa = tmp_path / "casa"
    (casa / "Documents" / ".Trash").mkdir(parents=True)
    velho = casa / "Documents" / ".Trash" / "velho"
    velho.write_bytes(b"x" * 10)
    os.utime(velho, (AGORA - 90 * DIA, AGORA - 90 * DIA))
    resultado = lixeira.limpar_lixeira(
        casa=str(casa), sistema="linux", agora=AGORA, relatorio=True
    )
    assert resultado.aplicavel is False
    assert resultado.motivo == "fora_ios"
    assert velho.exists()


def test_retencao_apaga_velho_e_preserva_novo(tmp_path):
    casa = _casa_ios(tmp_path)
    velho = _entrada(casa, "velho", idade_dias=30)
    novo = _entrada(casa, "novo", idade_dias=1)
    resultado = _limpar(casa, retencao_dias=7)
    assert not velho.exists()
    assert novo.exists()
    assert (casa / "Documents" / ".Trash").is_dir()  # a pasta nunca sai
    assert resultado.liberados_itens == 1
    assert resultado.liberados_bytes == 100
    assert resultado.itens == 1


def test_graca_nunca_apaga_menos_de_uma_hora(tmp_path):
    import time

    casa = _casa_ios(tmp_path)
    recente = casa / "Documents" / ".Trash" / "recente"
    recente.write_bytes(b"x" * 5000)
    agora = time.time()
    os.utime(recente, (agora - 1800, agora - 1800))  # mtime de 30 min
    resultado = _limpar(casa, retencao_dias=0, teto_mb=0, agora=agora)
    assert recente.exists()
    assert resultado.liberados_itens == 0


def test_arquivo_antigo_recem_movido_tem_graca_pelo_ctime(tmp_path):
    # Mover p/ a lixeira preserva o mtime velho; a graça conta da
    # chegada (ctime), não da última edição (apontamento do devin).
    import time

    casa = _casa_ios(tmp_path)
    antigo = casa / "Documents" / ".Trash" / "antigo"
    antigo.write_bytes(b"x" * 100)
    agora = time.time()
    os.utime(antigo, (agora - 90 * DIA, agora - 90 * DIA))
    resultado = _limpar(casa, agora=agora)
    assert antigo.exists()
    assert resultado.liberados_itens == 0
    # Passada a graça da chegada, a retenção apaga normalmente.
    depois = _limpar(casa, agora=agora + 7200, forcar=True)
    assert not antigo.exists()
    assert depois.liberados_itens == 1


def test_teto_apaga_mais_antigas_ate_caber(tmp_path):
    casa = _casa_ios(tmp_path)
    # Retenção longa: só o teto manda. 3 x 600 KB, teto 1 MB.
    a = _entrada(casa, "a", idade_dias=3, conteudo=b"x" * 600_000)
    b = _entrada(casa, "b", idade_dias=2, conteudo=b"x" * 600_000)
    c = _entrada(casa, "c", idade_dias=1, conteudo=b"x" * 600_000)
    resultado = _limpar(casa, retencao_dias=365, teto_mb=1)
    assert not a.exists() and not b.exists()
    assert c.exists()
    assert resultado.total_bytes == 600_000


def test_teto_zero_sem_teto(tmp_path):
    casa = _casa_ios(tmp_path)
    grande = _entrada(casa, "grande", idade_dias=2, conteudo=b"x" * 5000)
    resultado = _limpar(casa, retencao_dias=365, teto_mb=0)
    assert grande.exists()
    assert resultado.liberados_itens == 0


def test_dry_run_nunca_apaga_e_reporta_liberaria(tmp_path):
    casa = _casa_ios(tmp_path)
    velho = _entrada(casa, "velho", idade_dias=30)
    resultado = _limpar(casa, dry_run=True, relatorio=True)
    assert velho.exists()
    assert resultado.liberaria_itens == 1
    assert resultado.liberados_itens == 0
    marcador = casa / "Documents" / ".ultra-dl" / ".trash-auto-clean"
    assert not marcador.exists()


def test_throttle_24h_e_bypass_por_forca_e_espaco(tmp_path):
    casa = _casa_ios(tmp_path)
    _entrada(casa, "velho1", idade_dias=30)
    assert _limpar(casa).liberados_itens == 1
    velho2 = _entrada(casa, "velho2", idade_dias=30)
    # Marcador recém-gravado (mtime real): ancora o agora nele.
    marcador = casa / "Documents" / ".ultra-dl" / ".trash-auto-clean"
    agora = marcador.stat().st_mtime + 7200
    os.utime(velho2, (agora - 30 * DIA, agora - 30 * DIA))
    barrado = _limpar(casa, agora=agora)
    assert barrado.motivo == "throttle"
    assert velho2.exists()
    # Espaço livre < 2 GiB fura o throttle.
    liberado = _limpar(casa, agora=agora, espaco_livre=1024**3)
    assert not velho2.exists()
    assert liberado.liberados_itens == 1
    # Força também fura.
    velho3 = _entrada(casa, "velho3", idade_dias=30)
    os.utime(velho3, (agora - 30 * DIA, agora - 30 * DIA))
    assert _limpar(casa, agora=agora, forcar=True).liberados_itens == 1
    assert not velho3.exists()


def test_desligada_so_relata_e_forca_apaga(tmp_path):
    casa = _casa_ios(tmp_path)
    velho = _entrada(casa, "velho", idade_dias=30)
    resultado = _limpar(casa, automatica=False, relatorio=True)
    assert velho.exists()
    assert resultado.motivo == "desligada"
    assert resultado.liberaria_itens == 1
    forcado = _limpar(casa, automatica=False, forcar=True)
    assert not velho.exists()
    assert forcado.liberados_itens == 1


def test_symlink_da_lixeira_recusado(tmp_path):
    casa = tmp_path / "Containers" / "Data" / "Application" / "UUID"
    (casa / "Documents").mkdir(parents=True)
    fora = tmp_path / "fora"
    fora.mkdir()
    (fora / "arquivo").write_bytes(b"x" * 10)
    try:
        os.symlink(fora, casa / "Documents" / ".Trash")
    except (OSError, NotImplementedError):
        pytest.skip("sem suporte a symlink")
    resultado = _limpar(casa, relatorio=True)
    assert resultado.caminhos == []
    assert (fora / "arquivo").exists()


def test_symlink_interno_apaga_so_o_link(tmp_path):
    casa = _casa_ios(tmp_path)
    alvo = tmp_path / "alvo"
    alvo.mkdir()
    (alvo / "precioso").write_bytes(b"x" * 10)
    link = casa / "Documents" / ".Trash" / "link"
    try:
        os.symlink(alvo, link)
    except (OSError, NotImplementedError):
        pytest.skip("sem suporte a symlink")
    mtime = AGORA - 30 * DIA
    try:
        os.utime(link, (mtime, mtime), follow_symlinks=False)
    except (OSError, NotImplementedError):
        pass  # referência (ctime) já é velha rel. ao AGORA simulado
    resultado = _limpar(casa)
    assert not os.path.lexists(link)
    assert (alvo / "precioso").exists()
    assert resultado.liberados_itens == 1


def test_erro_por_entrada_coletado_sem_derrubar(tmp_path, monkeypatch):
    casa = _casa_ios(tmp_path)
    ruim = _entrada(casa, "ruim", idade_dias=30)
    bom = _entrada(casa, "bom", idade_dias=29)
    original = lixeira._apagar_entrada

    def falhar(entrada, lixeiras):
        if entrada.caminho.endswith("ruim"):
            raise OSError("sem permissão")
        return original(entrada, lixeiras)

    monkeypatch.setattr(lixeira, "_apagar_entrada", falhar)
    resultado = _limpar(casa)
    assert ruim.exists() and not bom.exists()
    assert len(resultado.erros) == 1
    assert resultado.liberados_itens == 1


def test_config_padroes_env_e_limites():
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read_string("[qobuz]\ntrash_retention_days = 999\n")
    automatica, dias, teto = lixeira.resolver_config_lixeira(cfg, "qobuz", env={})
    assert (automatica, dias, teto) == (True, 365, 1024)
    automatica, _dias, _teto = lixeira.resolver_config_lixeira(
        cfg, "qobuz", env={"ULTRA_TRASH_AUTO_CLEAN": "0"}
    )
    assert automatica is False
    cfg2 = configparser.ConfigParser(interpolation=None)
    cfg2.read_string("[qobuz]\ntrash_auto_clean = false\ntrash_max_size_mb = 0\n")
    assert lixeira.resolver_config_lixeira(
        cfg2, "qobuz", env={"ULTRA_TRASH_AUTO_CLEAN": "1"}
    ) == (True, 7, 0)


def test_config_completar_so_faltante_sem_sobrescrever():
    from qobuz_dl.config_padroes import CONFIG_PADROES, faltando, preencher

    assert CONFIG_PADROES["trash_auto_clean"] == "true"
    assert CONFIG_PADROES["trash_retention_days"] == "7"
    assert CONFIG_PADROES["trash_max_size_mb"] == "1024"
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read_string("[qobuz]\ntrash_auto_clean = false\n")
    faltam = faltando(cfg, "qobuz")
    assert "trash_auto_clean" not in faltam
    assert faltam["trash_retention_days"] == "7"
    acrescentadas = preencher(cfg["qobuz"])
    assert "trash_auto_clean" not in acrescentadas
    assert cfg["qobuz"]["trash_auto_clean"] == "false"  # escolha preservada
    assert cfg["qobuz"]["trash_max_size_mb"] == "1024"


def test_fallback_sem_ultra_core_lixeira():
    # O núcleo publicado 0.10.6 não tem o módulo: a reserva local vale.
    assert lixeira.TEM_LIXEIRA_NUCLEO is False


def test_doctor_humano_e_json(tmp_path):
    from qobuz_dl import doctor

    casa = _casa_ios(tmp_path)
    _entrada(casa, "velho", idade_dias=30)
    resultado = _limpar(casa, dry_run=True, relatorio=True)
    checks = doctor.check_lixeira(resultado)
    assert checks[0].name == "Lixeira"
    assert "automática ligada" in checks[0].detail
    assert "retenção 7 dia(s)" in checks[0].detail
    assert "liberaria" in checks[0].detail
    objeto = resultado.para_dict()
    assert objeto["aplicavel"] is True
    assert objeto["liberaria_itens"] == 1
    # Fora do iOS: informativo, sem WARN.
    fora = doctor.check_lixeira(
        lixeira.ResultadoLixeira(aplicavel=False, motivo="fora_ios")
    )
    assert fora[0].level == doctor.PASS
    assert "não se aplica" in fora[0].detail


def test_gatilho_dl_sem_poluir_quiet_json_atalho(tmp_path, monkeypatch, capsys):
    from qobuz_dl.cli import _limpar_lixeira_gatilho

    casa = _casa_ios(tmp_path)
    _entrada(casa, "velho", idade_dias=60)
    _chegada_antiga(monkeypatch)
    monkeypatch.setattr(lixeira, "eh_ios", lambda **kwargs: True)
    monkeypatch.setenv("HOME", str(casa))
    # HOME falso não muda expanduser em todo SO: ancora via casa do módulo.
    original = lixeira.limpar_lixeira

    def ancorado(**kwargs):
        kwargs.setdefault("casa", str(casa))
        kwargs.setdefault("sistema", "ios")
        return original(**kwargs)

    monkeypatch.setattr(lixeira, "limpar_lixeira", ancorado)
    for flags in (
        dict(quiet=True),
        dict(json=True),
        dict(atalho=True),
        dict(progress_json=True),
    ):
        base = dict(
            dry_run=False,
            simular=False,
            quiet=False,
            json=False,
            atalho=False,
            progress_json=False,
        )
        base.update(flags)
        args = SimpleNamespace(**base)
        _limpar_lixeira_gatilho(args)
        assert "Lixeira" not in capsys.readouterr().out
    # Já limpou na primeira chamada silenciosa.
    assert not (casa / "Documents" / ".Trash" / "velho").exists()


def test_gatilho_dry_run_nunca_apaga(tmp_path, monkeypatch):
    from qobuz_dl.cli import _limpar_lixeira_gatilho

    casa = _casa_ios(tmp_path)
    velho = _entrada(casa, "velho", idade_dias=60)
    _chegada_antiga(monkeypatch)
    original = lixeira.limpar_lixeira

    def ancorado(**kwargs):
        kwargs.setdefault("casa", str(casa))
        kwargs.setdefault("sistema", "ios")
        return original(**kwargs)

    monkeypatch.setattr(lixeira, "limpar_lixeira", ancorado)
    args = SimpleNamespace(
        dry_run=True,
        simular=False,
        quiet=False,
        json=False,
        atalho=False,
        progress_json=False,
    )
    _limpar_lixeira_gatilho(args)
    assert velho.exists()


@pytest.mark.asyncio
async def test_cleanup_reporta_e_force_sozinho_nao_apaga(tmp_path, monkeypatch, capsys):
    from qobuz_dl.biblioteca import library_cleanup as lc

    casa = _casa_ios(tmp_path)
    velho = _entrada(casa, "velho", idade_dias=60)
    _chegada_antiga(monkeypatch)
    original = lixeira.limpar_automatico

    def ancorado(config_file=None, **kwargs):
        kwargs.setdefault("casa", str(casa))
        kwargs.setdefault("sistema", "ios")
        return original(config_file, **kwargs)

    monkeypatch.setattr(lixeira, "limpar_automatico", ancorado)
    biblioteca = tmp_path / "biblioteca"
    biblioteca.mkdir()
    args = SimpleNamespace(apagar=False, idade=None, force=True)
    assert await lc.cmd_cleanup(args, directory=str(biblioteca)) == 0
    assert velho.exists()  # --force sozinho nunca apaga
    assert "Lixeira" in capsys.readouterr().out
    args = SimpleNamespace(apagar=True, idade=None, force=False)
    assert await lc.cmd_cleanup(args, directory=str(biblioteca)) == 0
    assert not velho.exists()  # --apagar força a lixeira


def test_marcador_falha_nao_quebra(tmp_path, monkeypatch):
    casa = _casa_ios(tmp_path)
    velho = _entrada(casa, "velho", idade_dias=60)
    _chegada_antiga(monkeypatch)
    # .ultra-dl como arquivo: gravar o marcador falha, limpar não.
    (casa / "Documents" / ".ultra-dl").write_bytes(b"x")
    resultado = lixeira.limpar_automatico(
        None, casa=str(casa), sistema="ios", silencioso=True
    )
    assert resultado.motivo == "ok"
    assert not velho.exists()


def test_ini_com_erro_nao_reativa_limpeza_desligada(tmp_path, monkeypatch):
    casa = _casa_ios(tmp_path)
    velho = _entrada(casa, "velho", idade_dias=60)
    _chegada_antiga(monkeypatch)
    ini = tmp_path / "config.ini"
    ini.write_text("[qobuz\ntrash_auto_clean = false\n", encoding="utf-8")
    resultado = lixeira.limpar_automatico(
        str(ini), casa=str(casa), sistema="ios", silencioso=True, env={}
    )
    assert velho.exists()
    assert resultado.automatica is False
    assert resultado.motivo == "desligada"


def test_fila_retry_invalido_nao_dispara_limpeza(monkeypatch):
    from qobuz_dl import cli

    chamou = []
    monkeypatch.setattr(lixeira, "limpar_automatico", lambda *a, **k: chamou.append(1))
    args = SimpleNamespace(command="fila", action="retry", items=["abc"])
    cli._limpar_lixeira_gatilho(args)
    assert chamou == []


def test_formatar_bytes_e_linha_resumo():
    assert lixeira.formatar_bytes(0) == "0 B"
    assert lixeira.formatar_bytes(1536) == "1,5 KB"
    assert lixeira.formatar_bytes(13 * 1024**3) == "13,0 GB"
    resultado = lixeira.ResultadoLixeira(
        liberados_bytes=2048, liberados_itens=2, total_bytes=1024, itens=1
    )
    assert "liberou 2,0 KB (2 item(ns))" in lixeira.linha_resumo(resultado)


def test_validar_candidato_recusa_nome_e_ausente(tmp_path):
    assert lixeira.validar_candidato(str(tmp_path / "outra"), str(tmp_path)) is None
    assert lixeira.validar_candidato(str(tmp_path / ".Trash"), str(tmp_path)) is None
    assert lixeira.eh_ios(casa="/x/Containers/Data/Application/U/Documents")
    assert not lixeira.eh_ios(casa=str(tmp_path), sistema="linux", env={})
