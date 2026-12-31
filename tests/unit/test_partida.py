"""Avisos da partida do modo Atalho (_partida.py): progresso antes do login."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys

import pytest

from qobuz_dl import _partida


class _Gravador:
    def __init__(self, retorno: int = 0) -> None:
        self.comandos: list[str] = []
        self.retorno = retorno

    def __call__(self, comando: str) -> int:
        self.comandos.append(comando)
        return self.retorno


def _limpo() -> None:
    _partida.reiniciar()


def test_ligar_avisa_na_hora_e_ja_mexe_o_anel() -> None:
    _limpo()
    g = _Gravador()
    assert _partida.ligar(executar=g) is True
    assert g.comandos[0].startswith("progress --title 'Qobuz · carregando · ")
    assert g.comandos[1] == "progress 1/7"  # o anel nunca fica vazio na partida
    _limpo()


def test_fora_do_ios_nao_liga_nem_chama_nada() -> None:
    _limpo()
    assert _partida.ligar(plataforma="linux") is False
    assert not _partida.ligado()
    _partida.fase("entrando na conta")  # sem efeito, sem erro
    _limpo()


def test_ligar_duas_vezes_nao_repete_o_aviso() -> None:
    _limpo()
    g = _Gravador()
    _partida.ligar(executar=g)
    total = len(g.comandos)
    assert _partida.ligar(executar=g) is True
    assert len(g.comandos) == total
    _limpo()


def test_fase_troca_o_titulo_so_quando_muda() -> None:
    _limpo()
    g = _Gravador()
    _partida.ligar(executar=g)
    g.comandos.clear()
    _partida.fase("entrando na conta")
    assert len(g.comandos) == 2  # título + anel
    assert "entrando na conta" in g.comandos[0]
    assert g.comandos[1] == "progress 4/7"
    _partida.fase("entrando na conta")  # igual: não repete
    assert len(g.comandos) == 2
    _limpo()


def test_anel_avanca_a_cada_etapa_e_nunca_fecha() -> None:
    _limpo()
    g = _Gravador()
    _partida.ligar(executar=g)
    for etapa in _partida.ETAPAS[1:]:
        _partida.fase(etapa)
    aneis = [c for c in g.comandos if c.startswith("progress ") and "/" in c]
    assert aneis == [f"progress {n}/7" for n in range(1, 7)]
    _limpo()


def test_titulo_traz_a_fase_e_os_segundos(monkeypatch: pytest.MonkeyPatch) -> None:
    _limpo()
    # T0 redondo: com o uptime real do runner, `(T0 + 2.0) - T0` podia dar 1,999...
    # (T0 perto de uma potência de 2) e a fronteira exata de 2 s falhava ao acaso.
    monkeypatch.setattr(_partida, "T0", 1000.0)
    _partida.fase("lendo o link")
    texto = _partida.titulo(_partida.T0 + 13.4)
    assert texto == "Qobuz · lendo o link · 12 s"
    assert _partida.segundos(_partida.T0 + 1.9) == 0
    assert _partida.segundos(_partida.T0 + 2.0) == 2
    _limpo()


def test_sem_progress_desiste_sem_erro() -> None:
    _limpo()
    g = _Gravador(retorno=127)
    _partida.ligar(executar=g)
    assert not _partida.ligado()
    n = len(g.comandos)
    _partida.fase("entrando na conta")
    assert len(g.comandos) == n  # parou de tentar
    _limpo()


def test_executar_que_levanta_erro_nao_derruba_a_partida() -> None:
    _limpo()

    def explode(_c: str) -> int:
        raise OSError("sem ios_system")

    _partida.ligar(executar=explode)
    assert not _partida.ligado()
    _limpo()


def test_batimento_renova_o_titulo_com_os_segundos() -> None:
    _limpo()
    g = _Gravador()
    # T0 logo abaixo de uma potência de 2: lá, `(T0 + 6) - T0` dá 5,999999999999972
    # e o `int()` do título cairia para "4 s". Num runner recém-iniciado o T0 real
    # (uptime) cai nessa faixa de vez em quando, e o teste ficava intermitente.
    t0_real = _partida.T0
    _partida.T0 = 255.6883819514001
    relogio = [_partida.T0]
    real = _partida._relogio
    _partida._relogio = lambda: relogio[0]
    antigo = _partida.INTERVALO_S
    _partida.INTERVALO_S = 0.01

    async def roda() -> None:
        _partida.ligar(executar=g)
        _partida.iniciar_batimento()
        for segundos in (2, 4, 6):
            # meio segundo de folga: o título arredonda para baixo (de 2 em 2 s)
            relogio[0] = _partida.T0 + segundos + 0.5
            for _ in range(200):  # até 2 s, sem depender da velocidade do runner
                if any(f"· {segundos} s" in c for c in g.comandos):
                    break
                await asyncio.sleep(0.01)
        _partida.parar()

    try:
        asyncio.run(roda())
    finally:
        _partida._relogio = real
        _partida.INTERVALO_S = antigo
        _partida.T0 = t0_real
    titulos = [c for c in g.comandos if c.startswith("progress --title")]
    assert any("· 2 s" in t for t in titulos)
    assert any("· 6 s" in t for t in titulos)
    _limpo()


def test_parar_para_os_avisos() -> None:
    _limpo()
    g = _Gravador()
    _partida.ligar(executar=g)
    _partida.parar()
    n = len(g.comandos)
    _partida.fase("lendo o link")
    assert len(g.comandos) == n
    assert not _partida.ligado()
    _limpo()


@pytest.mark.skipif(
    sys.platform == "ios",
    reason="abre um processo python; no iOS/a-Shell o filho roda dentro do "
    "pytest e encerra o app",
)
def test_pacote_nao_avisa_sem_a_flag_atalho() -> None:
    """Importar o pacote sem `--atalho` não toca no `progress`."""
    codigo = (
        "import sys; sys.argv=['qobuz-dl','dl','x'];"
        "import qobuz_dl; from qobuz_dl import _partida;"
        "print(_partida.ligado())"
    )
    saida = subprocess.run(
        [sys.executable, "-c", codigo],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        cwd=os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
        check=True,
    ).stdout.strip()
    assert saida == "False"


class _Intermitente:
    """`progress` que funciona, falha uma vez (passageira) e volta a funcionar."""

    def __init__(self, falhar_na_chamada: int) -> None:
        self.comandos: list[str] = []
        self.falhar = falhar_na_chamada

    def __call__(self, comando: str) -> int:
        self.comandos.append(comando)
        return 1 if len(self.comandos) == self.falhar else 0


def test_falha_passageira_depois_de_funcionar_nao_desliga_o_banner() -> None:
    _limpo()
    g = _Intermitente(falhar_na_chamada=3)  # 1-2: partida ok; 3: falha
    _partida.ligar(executar=g)
    _partida.fase("entrando na conta")  # chamada 3: falha
    assert _partida.ligado()  # continua ligado
    _partida.fase("lendo o link")  # volta a funcionar
    assert any(
        c.startswith("progress --title 'Qobuz · lendo o link") for c in g.comandos[-2:]
    )
    _limpo()


def test_barra_indeterminada_que_falha_nao_derruba_o_titulo() -> None:
    _limpo()
    g = _Intermitente(falhar_na_chamada=2)  # o título saiu; só a barra falhou
    _partida.ligar(executar=g)
    assert _partida.ligado()
    _limpo()


def test_progress_que_nunca_funcionou_continua_desistindo() -> None:
    _limpo()
    _partida.ligar(executar=_Gravador(retorno=1))
    assert not _partida.ligado()
    _limpo()


def _rodar_partida_antecipada(monkeypatch, argv: list[str], ambiente: str | None):
    """Roda `cli._partida_antecipada` com um `progress` falso; devolve os comandos."""
    from qobuz_dl import cli

    _limpo()
    g = _Gravador()
    monkeypatch.setattr(sys, "argv", ["qobuz-dl", *argv])
    if ambiente is None:
        monkeypatch.delenv("QOBUZ_DL_ATALHO", raising=False)
    else:
        monkeypatch.setenv("QOBUZ_DL_ATALHO", ambiente)
    ligar_real = _partida.ligar
    monkeypatch.setattr(_partida, "ligar", lambda *a, **k: ligar_real(executar=g))

    async def _rodar() -> None:
        cli._partida_antecipada()
        _partida.parar()

    asyncio.run(_rodar())
    _limpo()
    return g.comandos


def test_partida_antecipada_com_a_flag_mostra_a_leitura_do_config(
    monkeypatch,
) -> None:
    cmds = _rodar_partida_antecipada(monkeypatch, ["dl", "--atalho", "L"], None)
    assert any("lendo a configuração" in c for c in cmds)


def test_partida_antecipada_vale_para_o_ambiente_sem_a_flag(monkeypatch) -> None:
    cmds = _rodar_partida_antecipada(monkeypatch, ["dl", "L"], "1")
    assert any("lendo a configuração" in c for c in cmds)


def test_partida_antecipada_nao_mexe_em_comando_que_nao_baixa(monkeypatch) -> None:
    assert _rodar_partida_antecipada(monkeypatch, ["stats"], "1") == []


def test_partida_antecipada_desligada_nao_faz_nada(monkeypatch) -> None:
    assert _rodar_partida_antecipada(monkeypatch, ["dl", "L"], None) == []


def test_anel_da_partida_nao_encolhe_na_indexacao_nem_em_fase_nova() -> None:
    # Sequência real da CLI: login -> indexando a biblioteca -> lendo o
    # link. A indexação fora do mapa inflava o total (5/10) e ele
    # encolhia no passo seguinte (5/6); fase desconhecida mantém o
    # passo em vez de recalcular um total temporário.
    _limpo()
    g = _Gravador()
    _partida.ligar(executar=g)
    for etapa in (
        "lendo a configuração",
        "preparando",
        "entrando na conta",
        "indexando a biblioteca",
        "fase que ainda não existe",
        "lendo o link",
    ):
        _partida.fase(etapa)
    aneis = [c for c in g.comandos if c.startswith("progress ") and "/" in c]
    assert aneis == [f"progress {n}/7" for n in range(1, 7)]
    _limpo()


def test_delegado_escreve_telas_no_arquivo_do_pai(tmp_path, monkeypatch) -> None:
    # Rota udl -> qobuz: o banner é do pai (primeira thread);
    # partida e emissor anexam cada `progress` no arquivo do
    # consumidor, que reemite na thread principal. Sem arquivo, o
    # nativo da thread do filho se perdia (0% com timeout).
    from qobuz_dl.auxiliares.atalho import _executar_progress

    arquivo = tmp_path / "progresso.log"
    monkeypatch.setenv("ULTRA_DL_FILA_PROGRESSO", str(arquivo))
    _limpo()
    assert _partida.ligar() is True  # arquivo herdado liga fora do iOS
    assert _executar_progress("progress --title '[01/01] Nome - Download'") == 0
    linhas = arquivo.read_text(encoding="utf-8").splitlines()
    assert linhas[0].startswith("progress --title 'Qobuz · carregando")
    assert f"progress 1/{len(_partida.ETAPAS) + 1}" in linhas
    assert linhas[-1] == "progress --title '[01/01] Nome - Download'"
    _limpo()


def test_comando_baixa_filtra_consulta_e_aceita_download() -> None:
    # Filtro leve da importação (devin): só comando que baixa liga a
    # partida; consulta com o ambiente herdado não grava andamento.
    assert _partida.comando_baixa(["dl", "LINK", "--atalho"])
    assert _partida.comando_baixa(["--perfil", "casa", "dl", "LINK"])
    assert _partida.comando_baixa(["fila", "baixar"])
    assert _partida.comando_baixa(["fila", "retry"])
    assert _partida.comando_baixa(["retry"])
    assert not _partida.comando_baixa(["fila", "listar"])
    assert not _partida.comando_baixa(["fila", "adicionar", "LINK"])
    assert not _partida.comando_baixa(["stats"])
    assert not _partida.comando_baixa(["dl", "--help"])
    assert not _partida.comando_baixa(["--version"])
    # Ajuda/versão global antes do comando: terminal, sem banner
    # (igual ao repasse do udl; abreviação --he/--vers idem).
    assert not _partida.comando_baixa(["--help", "dl", "--atalho", "LINK"])
    assert not _partida.comando_baixa(["--version", "dl", "--atalho", "LINK"])
    assert not _partida.comando_baixa(["--he", "dl", "--atalho", "LINK"])
    assert not _partida.comando_baixa(["--vers", "dl", "--atalho", "LINK"])


def test_partida_darwin_do_ashell_liga_e_macos_comum_nao(monkeypatch) -> None:
    # a-Shell `darwin` com HOME no container é iOS (critério leve
    # igual ultra-core); macOS comum não liga.
    _limpo()
    comandos: list[str] = []
    monkeypatch.setattr(_partida, "_executar_padrao", lambda c: comandos.append(c) or 0)
    monkeypatch.delenv("ULTRA_DL_FILA_PROGRESSO", raising=False)
    casa_ios = "/var/mobile/Containers/Data/Application/ABC-123"
    assert _partida.ligar(plataforma="darwin", casa=casa_ios)
    assert comandos and "Qobuz · carregando" in comandos[0]
    _limpo()
    comandos.clear()
    assert not _partida.ligar(plataforma="darwin", casa="/Users/eduardo")
    assert comandos == []
    _limpo()


@pytest.mark.skipif(
    sys.platform == "ios",
    reason="abre um processo python; no iOS/a-Shell o filho roda dentro do pytest e encerra o app",
)
def test_import_consulta_com_ambiente_nao_grava_andamento(tmp_path) -> None:
    # Regressão (devin): `QOBUZ_DL_ATALHO=1 fila listar` importava o pacote,
    # ligava a partida e gravava andamento falso na fila. Consulta
    # não emite progress nem andamento; download liga a partida.
    for argv, esperado in (
        (["fila", "listar"], False),
        (["dl", "LINK"], True),
    ):
        registro = tmp_path / ("download.txt" if esperado else "consulta.txt")
        fila_dir = tmp_path / ("fila-download" if esperado else "fila-consulta")
        # iOS simulado como o a-Shell `darwin` real (HOME no
        # container): `sys.platform='ios'` quebra no Python 3.13+
        # fora do iOS (`platform.ios_ver` carrega libobjc no uuid).
        codigo = (
            "import os, sys\n"
            "import platform, urllib.request, uuid\n"
            "sys.platform = 'darwin'\n"
            "def _sistema(c):\n"
            f"    open({str(registro)!r}, 'a', encoding='utf-8').write(c + chr(10))\n"
            "    return 0\n"
            "os.system = _sistema\n"
            f"sys.argv = {['qobuz-dl', *argv]!r}\n"
            "import qobuz_dl\n"
            "from qobuz_dl import _partida\n"
            "print(_partida.ligado())\n"
        )
        ambiente = {
            **os.environ,
            "QOBUZ_DL_ATALHO": "1",
            "ULTRA_DL_FILA_DIR": str(fila_dir),
            "HOME": str(tmp_path / "Containers" / "Data" / "Application" / "ABC-123"),
            "USERPROFILE": str(
                tmp_path / "Containers" / "Data" / "Application" / "ABC-123"
            ),
        }
        ambiente.pop("ULTRA_DL_FILA_PROGRESSO", None)
        resultado = subprocess.run(
            [sys.executable, "-c", codigo],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=ambiente,
            cwd=os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
            timeout=60,
            check=False,
        )
        assert resultado.returncode == 0, resultado.stderr
        assert resultado.stdout.strip() == str(esperado), (argv, resultado.stdout)
        linhas = (
            registro.read_text(encoding="utf-8").splitlines()
            if registro.exists()
            else []
        )
        assert bool(linhas) is esperado, (argv, linhas)
        andamento = list(fila_dir.rglob("*andamento*")) if fila_dir.exists() else []
        assert bool(andamento) is esperado, (argv, andamento)


def test_comando_baixa_opcoes_globais_e_simulacao() -> None:
    # Opção global com valor antes do subcomando não é comando
    # (`--ui compact dl` suprimia a partida); `--opt=valor` idem;
    # ação global/desconhecida/consulta não liga; simulação é só
    # leitura, sem banner nem andamento falso (devin).
    assert _partida.comando_baixa(["--ui", "compact", "dl", "LINK", "--atalho"])
    assert _partida.comando_baixa(["--ui=compact", "dl", "LINK"])
    assert _partida.comando_baixa(["--layout", "stats", "dl", "LINK"])
    assert _partida.comando_baixa(["--perfil", "stats", "dl", "LINK"])
    assert _partida.comando_baixa(["-v", "--quiet", "dl", "LINK"])
    assert _partida.comando_baixa(["--log-level", "debug", "fila", "baixar"])
    assert not _partida.comando_baixa(["--ui", "compact", "stats"])
    assert not _partida.comando_baixa(["--sync-db", "pasta"])
    assert not _partida.comando_baixa(["--reset"])
    assert not _partida.comando_baixa(["--desconhecida", "dl", "LINK"])
    assert not _partida.comando_baixa(["retry", "--simular"])
    assert not _partida.comando_baixa(["fila", "retry", "--simular", "--atalho"])
    assert not _partida.comando_baixa(["--ui"])  # valor faltando: erro de uso
    # Verbose repetido/combinado do argparse; com ação global não.
    assert _partida.comando_baixa(["-vv", "dl", "LINK", "--atalho"])
    assert _partida.comando_baixa(["-vvv", "--verbose", "-v", "dl", "LINK"])
    assert not _partida.comando_baixa(["-vr", "dl", "LINK"])
    assert not _partida.comando_baixa(["-vp", "dl", "LINK"])
    assert not _partida.comando_baixa(["-vsc"])
    assert not _partida.comando_baixa(["dl", "LINK", "--dry-run", "--atalho"])
    # Referência pelada sem subcomando é erro de uso do parser
    # (quem aceita forma sem `dl` é o udl): sem banner (devin).
    for ref in (
        "tidal.com/browse/track/9",
        "open.tidal.com/track/9",
        "play.qobuz.com/track/1",
        "open.qobuz.com/track/1",
        "qobuz.com/track/1",
        "open.deezer.com/track/3135556",
        "deezer.page.link/abc",
        "deezer://track/3135556",
        "tidal://track/9",
        "qobuz:123",
        "tidal:9",
        "deezer:3135556",
        "@fila",
    ):
        assert not _partida.comando_baixa([ref, "--atalho"]), ref
    assert not _partida.comando_baixa(["https://example.com/track/1", "--atalho"])
    # `--` conforme o parser plano: antes do subcomando é erro de
    # uso; antes da ação da fila a ação continua; opção depois da
    # ação com item atrás é erro do argparse (items nargs="*").
    assert _partida.comando_baixa(["dl", "--atalho", "--", "LINK"])
    assert not _partida.comando_baixa(["--", "dl", "LINK", "--atalho"])
    assert not _partida.comando_baixa(["--atalho", "dl", "LINK"])
    assert _partida.comando_baixa(["fila", "--", "baixar", "--atalho"])
    assert _partida.comando_baixa(
        ["fila", "baixar", "--", "https://open.qobuz.com/track/1"]
    )
    assert _partida.comando_baixa(["fila", "retry", "--", "1"])
    assert not _partida.comando_baixa(["fila", "retry", "--", "1", "--atalho"])
    assert not _partida.comando_baixa(["fila", "baixar", "--atalho", "LINK"])
    assert not _partida.comando_baixa(["fila", "baixar", "--atalho", "--", "LINK"])
    assert not _partida.comando_baixa(["dl", "LINK", "--simular", "--atalho"])
    # Fila: opção válida antes/depois da ação (parser plano).
    assert _partida.comando_baixa(["fila", "--max-workers", "2", "baixar", "--atalho"])
    assert _partida.comando_baixa(["fila", "--atalho", "baixar"])
    assert _partida.comando_baixa(["fila", "-vv", "retry", "--atalho"])
    assert not _partida.comando_baixa(["fila", "--force", "baixar"])  # qobuz não tem
    assert not _partida.comando_baixa(["fila", "baixar", "--force"])
    assert not _partida.comando_baixa(["fila", "--limit-rate", "1M", "baixar"])
    assert not _partida.comando_baixa(["fila", "--simular", "baixar", "--atalho"])


def test_emissor_darwin_do_ashell_emite_e_macos_comum_nao(monkeypatch) -> None:
    # Mesmo critério da partida no emissor: a-Shell `darwin` com
    # HOME no container emite `progress` (banner não congela depois
    # da partida); macOS comum não (devin).
    from qobuz_dl.auxiliares import atalho as atalho_mod

    monkeypatch.delenv("ULTRA_DL_FILA_PROGRESSO", raising=False)
    monkeypatch.setattr(sys, "platform", "darwin")
    casa = "/var/mobile/Containers/Data/Application/ABC-123"
    monkeypatch.setenv("HOME", casa)
    monkeypatch.setenv("USERPROFILE", casa)
    assert atalho_mod.Atalho()._executar is not None
    monkeypatch.setenv("HOME", "/Users/eduardo")
    monkeypatch.setenv("USERPROFILE", "/Users/eduardo")
    assert atalho_mod.Atalho()._executar is None


def test_finalizar_sem_done_do_consumidor_nao_fecha_banner(monkeypatch) -> None:
    # Consumidor dono do banner fecha só no fim da rodada.
    from qobuz_dl.auxiliares import atalho as atalho_mod

    comandos: list[str] = []
    monkeypatch.setenv("ULTRA_DL_FILA_SEM_DONE", "1")
    a = atalho_mod.Atalho(executar=lambda c: comandos.append(c) or 0)
    a.sem_resumo = True
    a.finalizar(True)
    assert "progress --done" not in comandos
    monkeypatch.delenv("ULTRA_DL_FILA_SEM_DONE", raising=False)
    b = atalho_mod.Atalho(executar=lambda c: comandos.append(c) or 0)
    b.sem_resumo = True
    b.finalizar(True)
    assert "progress --done" in comandos
    # Sessão de consumidor antigo, posição ambígua 1/2 sem sinal:
    # fecha aqui (retry único não pendura). Com EXECUTADOS 1/3
    # ainda tem item depois: não fecha. EXECUTADOS 1/1 fecha.
    monkeypatch.setenv("ULTRA_DL_FILA_SESSAO", "1")
    monkeypatch.setenv("ULTRA_DL_FILA_POSICAO", "1/2")
    monkeypatch.delenv("ULTRA_DL_FILA_EXECUTADOS", raising=False)
    comandos.clear()
    c = atalho_mod.Atalho(executar=lambda c_: comandos.append(c_) or 0)
    c.sem_resumo = True
    c.finalizar(True)
    assert "progress --done" in comandos
    monkeypatch.setenv("ULTRA_DL_FILA_EXECUTADOS", "1/3")
    comandos.clear()
    d = atalho_mod.Atalho(executar=lambda c_: comandos.append(c_) or 0)
    d.sem_resumo = True
    d.finalizar(True)
    assert "progress --done" not in comandos
    monkeypatch.setenv("ULTRA_DL_FILA_EXECUTADOS", "1/1")
    comandos.clear()
    e = atalho_mod.Atalho(executar=lambda c_: comandos.append(c_) or 0)
    e.sem_resumo = True
    e.finalizar(True)
    assert "progress --done" in comandos


def test_fechar_partida_erro_inicial_e_dry_sem_telas(monkeypatch) -> None:
    # Erro inicial depois da partida: fechar manda --done uma vez;
    # delegado (SEM_DONE) não fecha no meio da rodada.
    from qobuz_dl.auxiliares import atalho as atalho_mod

    _limpo()
    comandos: list[str] = []
    monkeypatch.delenv("ULTRA_DL_FILA_PROGRESSO", raising=False)
    monkeypatch.delenv("ULTRA_DL_FILA_SEM_DONE", raising=False)
    assert _partida.ligar(executar=lambda c: comandos.append(c) or 0)
    _partida.fechar()
    _partida.fechar()
    assert comandos.count("progress --done") == 1
    monkeypatch.setenv("ULTRA_DL_FILA_SEM_DONE", "1")
    comandos.clear()
    assert _partida.ligar(executar=lambda c: comandos.append(c) or 0)
    _partida.fechar()
    assert "progress --done" not in comandos
    _limpo()
    # Dry-run: banner=False não emite tela/andamento/done.
    monkeypatch.delenv("ULTRA_DL_FILA_SEM_DONE", raising=False)
    comandos.clear()
    a = atalho_mod.Atalho(executar=lambda c: comandos.append(c) or 0, banner=False)
    a.sem_resumo = True
    a.finalizar(True)
    assert comandos == []


def test_abreviacao_longa_e_banner_aberto_fecha_uma_vez(monkeypatch) -> None:
    # allow_abbrev do argparse: --dry/--sim/--per/--max valem como
    # as formas cheias (dry-run abreviado não abre banner).
    assert not _partida.comando_baixa(["dl", "--atalho", "--dry", "LINK"])
    assert not _partida.comando_baixa(["fila", "retry", "--sim", "--atalho"])
    assert _partida.comando_baixa(["--per", "casa", "dl", "LINK", "--atalho"])
    assert _partida.comando_baixa(["fila", "--max", "2", "baixar", "--atalho"])
    assert _partida.comando_baixa(["fila", "baixar", "--atalho-j"])
    # Banner já aberto + emissor dry-run (banner=False): finalizar
    # não confirma a posse; o fechamento final manda --done 1x.
    from qobuz_dl.auxiliares import atalho as atalho_mod

    _limpo()
    comandos: list[str] = []
    monkeypatch.delenv("ULTRA_DL_FILA_PROGRESSO", raising=False)
    monkeypatch.delenv("ULTRA_DL_FILA_SEM_DONE", raising=False)
    assert _partida.ligar(executar=lambda c: comandos.append(c) or 0)
    _partida.parar()  # modo completo assume (dry-run: sem banner)
    a = atalho_mod.Atalho(executar=lambda c: comandos.append(c) or 0, banner=False)
    a.sem_resumo = True
    a.finalizar(True)
    a.finalizar(True)  # idempotente
    assert "progress --done" not in comandos
    _partida.fechar()
    _partida.fechar()
    assert comandos.count("progress --done") == 1
    _limpo()
