"""Diário de erros da capa Apple (apple_memoria.py)."""

import json
import os

import pytest

from qobuz_dl import apple_certeza
from qobuz_dl import apple_memoria as memoria

pytestmark = pytest.mark.unit


@pytest.fixture
def diario(tmp_path, monkeypatch):
    arquivo = tmp_path / "apple_cover_erros.json"
    monkeypatch.setenv(memoria.ENV_ARQUIVO, str(arquivo))
    return arquivo


def _entrada(chave="k1", candidato="c1t1", **extra):
    base = {
        "chave": chave,
        "candidato": candidato,
        "tipo": "identidade",
        "motivo": "números diferentes no título",
        "pedido": "Artista | Álbum | Faixa 1",
        "achado": "album='Álbum', track='Faixa 2'",
    }
    base.update(extra)
    return base


class TestChaveEIds:
    def test_chave_ignora_caixa_e_versao_inofensiva(self):
        a = memoria.chave("0602", "Jão", "Anti-Herói", "Pele")
        b = memoria.chave("0602", "JÃO", "Anti-Herói (Explicit)", "Pele")
        assert a == b

    def test_chave_muda_com_a_faixa(self):
        assert memoria.chave("1", "A", "B", "Faixa 1") != memoria.chave(
            "1", "A", "B", "Faixa 2"
        )

    def test_id_do_candidato(self):
        assert memoria.id_candidato({"collectionId": 10, "trackId": 20}) == "c10t20"
        assert memoria.id_candidato({"collectionId": 10}) == "c10"
        assert memoria.id_candidato({"artworkUrl100": "u"}) == "u"


class TestAnotar:
    def test_grava_e_le_de_volta(self, diario):
        assert memoria.anotar([_entrada()]) == 1
        erros = memoria.erros_do_pedido("k1")
        assert list(erros) == ["c1t1"]
        e = erros["c1t1"]
        assert e["tipo"] == "identidade" and e["vezes"] == 1
        assert e["regra"] == apple_certeza.REGRA_VERSAO
        assert "primeira_vez" in e and "ultima_vez" in e

    def test_repetir_soma_as_vezes_sem_duplicar(self, diario):
        memoria.anotar([_entrada()])
        memoria.anotar([_entrada(motivo="outro motivo")])
        e = memoria.erros_do_pedido("k1")["c1t1"]
        assert e["vezes"] == 2 and e["motivo"] == "outro motivo"
        assert len(memoria.listar()) == 1

    def test_pedidos_diferentes_nao_se_misturam(self, diario):
        memoria.anotar([_entrada("k1", "a"), _entrada("k2", "b")])
        assert list(memoria.erros_do_pedido("k1")) == ["a"]
        assert list(memoria.erros_do_pedido("k2")) == ["b"]
        assert memoria.erros_do_pedido("k3") == {}

    def test_arquivo_e_json_legivel(self, diario):
        memoria.anotar([_entrada()])
        dados = json.loads(diario.read_text(encoding="utf-8"))
        assert dados["formato"] == memoria.FORMATO
        assert dados["erros"]["k1"]["c1t1"]["motivo"].startswith("números")

    def test_cria_a_pasta_se_nao_existir(self, tmp_path, monkeypatch):
        arquivo = tmp_path / "nova" / "pasta" / "erros.json"
        monkeypatch.setenv(memoria.ENV_ARQUIVO, str(arquivo))
        assert memoria.anotar([_entrada()]) == 1
        assert arquivo.exists()

    def test_lista_vazia_nao_cria_arquivo(self, diario):
        assert memoria.anotar([]) == 0
        assert not diario.exists()


class TestValidade:
    def test_regra_antiga_nao_vale(self, diario):
        memoria.anotar([_entrada()])
        dados = json.loads(diario.read_text(encoding="utf-8"))
        dados["erros"]["k1"]["c1t1"]["regra"] = apple_certeza.REGRA_VERSAO - 1
        diario.write_text(json.dumps(dados), encoding="utf-8")
        assert memoria.erros_do_pedido("k1") == {}

    def test_entrada_velha_expira(self, diario):
        memoria.anotar([_entrada()])
        dados = json.loads(diario.read_text(encoding="utf-8"))
        dados["erros"]["k1"]["c1t1"]["ultima_vez"] = "2020-01-01 00:00:00"
        diario.write_text(json.dumps(dados), encoding="utf-8")
        assert memoria.erros_do_pedido("k1") == {}

    def test_anotar_de_novo_uma_entrada_vencida_recomeca_a_contagem(self, diario):
        memoria.anotar([_entrada()])
        dados = json.loads(diario.read_text(encoding="utf-8"))
        dados["erros"]["k1"]["c1t1"]["ultima_vez"] = "2020-01-01 00:00:00"
        dados["erros"]["k1"]["c1t1"]["vezes"] = 9
        diario.write_text(json.dumps(dados), encoding="utf-8")
        memoria.anotar([_entrada()])
        assert memoria.erros_do_pedido("k1")["c1t1"]["vezes"] == 1


class TestRobustez:
    def test_arquivo_corrompido_vira_backup_e_nao_levanta(self, diario):
        diario.write_text("{isto não é json", encoding="utf-8")
        assert memoria.erros_do_pedido("k1") == {}
        assert os.path.exists(str(diario) + ".corrompido")
        assert memoria.anotar([_entrada()]) == 1
        assert list(memoria.erros_do_pedido("k1")) == ["c1t1"]

    def test_estrutura_errada_tambem_e_ignorada(self, diario):
        diario.write_text(json.dumps(["lista", "errada"]), encoding="utf-8")
        assert memoria.erros_do_pedido("k1") == {}

    @pytest.mark.parametrize("valor", ["off", "0", "NONE", "não"])
    def test_desligado_por_ambiente(self, tmp_path, monkeypatch, valor):
        monkeypatch.setenv(memoria.ENV_ARQUIVO, valor)
        assert memoria.caminho() is None
        assert memoria.anotar([_entrada()]) == 0
        assert memoria.erros_do_pedido("k1") == {}
        assert memoria.listar() == []

    def test_limite_descarta_as_mais_antigas(self, diario, monkeypatch):
        monkeypatch.setattr(memoria, "MAX_ENTRADAS", 3)
        for i in range(5):
            memoria.anotar([_entrada("k", f"c{i}")])
        restantes = {x["candidato"] for x in memoria.listar()}
        assert len(restantes) == 3


class TestListar:
    def test_mais_recentes_primeiro(self, diario):
        memoria.anotar([_entrada("k", "velho")])
        dados = json.loads(diario.read_text(encoding="utf-8"))
        dados["erros"]["k"]["velho"]["ultima_vez"] = "2026-01-01 00:00:00"
        diario.write_text(json.dumps(dados), encoding="utf-8")
        memoria.anotar([_entrada("k", "novo")])
        assert [x["candidato"] for x in memoria.listar()] == ["novo", "velho"]
