"""Testa a declaracao de dependencias -- a parte do projeto que mais divergiu.

HISTORICO DE PROBLEMAS REAIS QUE ESTE ARQUIVO TRAVA
---------------------------------------------------
1. TRES fontes de verdade concorrentes (pyproject.toml, setup.py,
   requirements.txt) que JA' divergiram: `Pillow>10.0.0` num arquivo e
   `Pillow>=10.0.0` nos outros -- e o primeiro EXCLUI a propria 10.0.0.
2. `beautifulsoup4` declarado como dependencia sem NENHUM uso no codigo.
3. `lyricsgenius` usado em lyrics_engine.py mas declarado em lugar nenhum --
   a busca de letras no Genius nunca funcionava numa instalacao limpa, e
   falhava em silencio (o import estava num try/except).
4. Pacotes COMPILADOS no nucleo (rapidfuzz, Pillow, watchdog, brotli), o que
   torna `pip install qobuz-dl-ultra` impossivel no a-Shell do iPad, que so'
   instala pacotes Python puros.
"""

import importlib.util
import re
import sys
from pathlib import Path

import pytest

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib  # type: ignore


def _achar_raiz(inicio: Path) -> Path:
    """Sobe os diretórios até achar o pyproject.toml da raiz do projeto.

    Substitui o `parent.parent` fixo, que quebrava sempre que os testes
    eram reorganizados em subpastas (ex: tests/regression/) porque a
    profundidade até a raiz do projeto deixava de ser constante.
    """
    atual = inicio
    for _ in range(6):  # limite de segurança contra loop infinito
        if (atual / "pyproject.toml").is_file():
            return atual
        atual = atual.parent
    raise RuntimeError(f"Não achei pyproject.toml subindo a partir de {inicio}")


RAIZ = _achar_raiz(Path(__file__).resolve().parent)
PYPROJECT = RAIZ / "pyproject.toml"
PACOTE = RAIZ / "qobuz_dl"


@pytest.fixture(scope="module")
def meta():
    with PYPROJECT.open("rb") as f:
        return tomllib.load(f)["project"]


class TestFonteDeVerdadeUnica:
    def test_setup_py_nao_duplica_dependencias(self):
        """O setup.py virou shim. Se alguem reintroduzir `install_requires`
        ali, as duas listas voltam a poder divergir em silencio."""
        texto = (RAIZ / "setup.py").read_text(encoding="utf-8")
        codigo = "\n".join(
            linha for linha in texto.splitlines() if not linha.strip().startswith("#")
        )
        # Ignora a docstring, que MENCIONA install_requires ao explicar o
        # historico -- so' o codigo executavel importa aqui.
        codigo = re.sub(r'""".*?"""', "", codigo, flags=re.DOTALL)
        assert "install_requires" not in codigo
        assert "python_requires" not in codigo

    def test_requirements_txt_em_sincronia_com_pyproject(self, monkeypatch, capsys):
        """Roda o proprio verificador do projeto. Falha aqui = requirements.txt
        editado a mao; rode `python tools/gerar_requirements.py`.

        Roda EM PROCESSO (carrega o script e chama `main()`), nao num
        subprocesso: no a-Shell (iOS) um `python3` filho trava com
        `pyinit_core_reconfigure` / segfault, e isso nao tem relacao com o
        requirements.txt. O comportamento testado e' o mesmo do `--check`."""
        script = RAIZ / "tools" / "gerar_requirements.py"
        spec = importlib.util.spec_from_file_location("gerar_requirements", script)
        gerador = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gerador)
        monkeypatch.setattr(sys, "argv", ["gerar_requirements.py", "--check"])
        codigo = gerador.main()
        assert codigo == 0, capsys.readouterr().err


class TestNucleoInstalavelEmAmbienteRestrito:
    """O a-Shell (iOS/iPadOS) so' instala pacotes Python PUROS via pip.

    Cada pacote compilado no nucleo torna o programa impossivel de instalar
    la'. Nem o `cryptography` fica mais no nucleo: virou o extra `crypto`
    (igual ao tidal), com degradacao elegante sem ele.
    """

    COMPILADOS = {
        "rapidfuzz",
        "pillow",
        "watchdog",
        "brotli",
        "pyacoustid",
        "cryptography",
    }
    EXCECAO_JUSTIFICADA: set = set()

    def test_sem_pacote_compilado_desnecessario_no_nucleo(self, meta):
        nomes = {
            re.split(r"[<>=!\[; ]", d)[0].strip().lower() for d in meta["dependencies"]
        }
        infratores = (nomes & self.COMPILADOS) - self.EXCECAO_JUSTIFICADA
        assert not infratores, (
            f"pacote compilado voltou pro nucleo: {sorted(infratores)}. "
            "Isso quebra `pip install` no a-Shell -- mova pra um extra."
        )

    def test_cryptography_sem_piso_de_versao(self, meta):
        """DE PROPOSITO. O a-Shell embute o cryptography numa versao antiga e
        forcar upgrade la' instala um wheel que falha no dlopen
        (github.com/holzschu/a-shell/issues/797). Sem piso, o pip aceita o que
        ja' esta instalado."""
        assert not [
            d for d in meta["dependencies"] if d.lower().startswith("cryptography")
        ], "cryptography voltou pro nucleo: ele e o extra `crypto`"
        decl = meta["optional-dependencies"]["crypto"]
        assert decl == ["cryptography<52"], (
            f"cryptography ganhou piso ou perdeu o teto <52: {decl}. "
            "Ver o comentario no pyproject.toml antes de mudar isso."
        )

    def test_keyring_e_extra_e_httpx_traz_socks(self, meta):
        nucleo = meta["dependencies"]
        assert not [d for d in nucleo if d.lower().startswith("keyring")], (
            "keyring voltou pro nucleo: ele e extra opcional (igual ao tidal)"
        )
        assert meta["optional-dependencies"]["keyring"] == ["keyring"]
        assert "httpx[http2,socks]>=0.29,<1" in nucleo, (
            "proxy socks5 precisa do socksio ja no nucleo (httpx[http2,socks])"
        )
        # Pin do nucleo: faixa estreita do minor publicado; piso
        # 0.10.6 (nucleo primeiro) na 2.8.3, rodada do
        # lyrics_format/lyrics_location + TTML opcional.
        assert "ultra-core>=0.10.6,<0.11" in nucleo


class TestExtras:
    def test_extras_esperados_existem(self, meta):
        extras = meta["optional-dependencies"]
        for nome in (
            "crypto",
            "keyring",
            "speed",
            "covers",
            "watch",
            "duplicates",
            "genius",
            "all",
            "dev",
            "dev-full",
            "propriedades",
        ):
            assert nome in extras, f"extra '{nome}' desapareceu"

    def test_extra_all_cobre_todos_os_outros(self, meta):
        """Se um extra novo for criado e esquecido no `all`, quem instala
        `[all]` acha que tem tudo e nao tem."""
        extras = meta["optional-dependencies"]
        declarado = extras["all"][0]
        for nome in extras:
            # dev/dev-full/propriedades são ferramentas de desenvolvimento, não features.
            if nome in ("all", "dev", "dev-full", "propriedades"):
                continue
            assert nome in declarado, f"extra '{nome}' faltando no [all]"

    def test_extra_all_nao_instala_ferramentas_de_dev(self, meta):
        """`[all]` e' para quem USA o programa: nao pode trazer ruff, mypy
        (fixado) nem pip-audit. Quem desenvolve usa `[all,dev-full]`."""
        declarado = meta["optional-dependencies"]["all"][0]
        assert "dev" not in declarado

    def test_limites_seguros_de_dependencias(self, meta):
        """Auditoria 2026-12-31: major nova não entra sem prova.

        httpx/pytest/setuptools ganham faixa da major provada;
        cryptography/Pillow seguem SEM piso (a-Shell usa o embutido),
        só com teto; vulture idem no dev-full."""
        extras = meta["optional-dependencies"]
        assert extras["covers"] == ["Pillow<14"]
        assert "pytest>=9,<10" in extras["dev"]
        assert "vulture>=2.11,<3" in extras["dev-full"]
        with PYPROJECT.open("rb") as f:
            build = tomllib.load(f)["build-system"]["requires"]
        assert "setuptools>=77,<85" in build

    def test_speed_nao_instala_compilado_no_ios(self, meta):
        """rapidfuzz/brotli nao tem wheel iOS: sem marcador, o pip do
        a-Shell cai no sdist do rapidfuzz e a instalacao com [all]/[speed]
        falha na metadata (relato 2026-12-25). No iOS o fuzzy usa difflib."""
        speed = meta["optional-dependencies"]["speed"]
        assert speed == [
            "rapidfuzz; sys_platform != 'ios'",
            "brotli; sys_platform != 'ios'",
        ], f"extra speed sem marcador iOS: {speed}"

    def test_features_opcionais_nao_estao_no_nucleo(self, meta):
        nucleo = {
            re.split(r"[<>=!\[; ]", d)[0].strip().lower() for d in meta["dependencies"]
        }
        for pkg in (
            "pillow",
            "watchdog",
            "pyacoustid",
            "rapidfuzz",
            "lyricsgenius",
            "cryptography",
            "keyring",
        ):
            assert pkg not in nucleo


class TestSemDependenciaMorta:
    def test_beautifulsoup4_nao_voltou(self, meta):
        """Estava declarado com ZERO usos no codigo -- peso morto no install."""
        todos = list(meta["dependencies"])
        for lista in meta["optional-dependencies"].values():
            todos += lista
        texto = " ".join(todos).lower()
        assert "beautifulsoup" not in texto and "bs4" not in texto

    def test_nenhum_import_de_bs4_no_codigo(self):
        """O contrario do teste acima: se alguem passar a USAR bs4, precisa
        declarar. Os dois testes juntos impedem os dois tipos de divergencia."""
        for py in PACOTE.rglob("*.py"):
            texto = py.read_text(encoding="utf-8")
            assert "import bs4" not in texto, py
            assert "from bs4" not in texto, py


class TestPisoDePython:
    def test_piso_declarado_e_3_10(self, meta):
        """O mutagen 1.48.0 removeu suporte a 3.9. Enquanto isto dizia >=3.9,
        quem instalava em 3.9 recebia silenciosamente mutagen 1.47.0 -- uma
        combinacao nunca testada."""
        assert meta["requires-python"] == ">=3.10"

    def test_classifiers_nao_mentem_sobre_3_9(self, meta):
        assert "Programming Language :: Python :: 3.9" not in meta["classifiers"]

    def test_classifiers_cobrem_o_piso(self, meta):
        assert "Programming Language :: Python :: 3.10" in meta["classifiers"]


class TestImportsDoNucleoSaoDeclarados:
    """Pega o caso `lyricsgenius`: usado no codigo, declarado em lugar nenhum."""

    def test_lyricsgenius_declarado_como_extra(self, meta):
        usa = any(
            "lyricsgenius" in p.read_text(encoding="utf-8")
            for p in PACOTE.rglob("*.py")
        )
        if not usa:
            pytest.skip("o codigo nao usa mais lyricsgenius")
        todos = " ".join(
            d for lista in meta["optional-dependencies"].values() for d in lista
        )
        assert "lyricsgenius" in todos, (
            "lyrics_engine.py importa lyricsgenius mas ele nao esta declarado "
            "em nenhum extra -- a busca no Genius falharia em silencio."
        )
