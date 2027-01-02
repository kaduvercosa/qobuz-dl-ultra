"""Qualidade real em tudo: agregado, pasta, resumo, fallback, existente.

Regra do Eduardo (2026-12-15): por faixa sempre a qualidade real dela
(probe > stream entregue); álbum misto não é apresentado pela maior
faixa; pasta corrigida no fim com bits e taxa ([FLAC 24/96], misto
[FLAC 24/192 · 24/96] maior->menor, conforme o núcleo); sem fonte
confiável, qualidade desconhecida -- nunca teto de tier nem catálogo
disfarçado de real.
"""

import json
import os
from types import SimpleNamespace

import pytest

from qobuz_dl import downloader
from qobuz_dl.qualidade_real import (
    QualidadeReal,
    agregar_qualidades,
    qualidade_de_dict,
    qualidade_de_registro,
    qualidade_de_stream,
    qualidade_do_catalogo,
    qualidade_limitada_ao_tier,
    qualidade_para_dict,
    tier_da_qualidade,
    valores_template_agregado,
    valores_template_faixa,
)

pytestmark = pytest.mark.unit

Q96 = QualidadeReal(formato="FLAC", bits=24, taxa_hz=96000)
Q192 = QualidadeReal(formato="FLAC", bits=24, taxa_hz=192000)
QCD = QualidadeReal(formato="FLAC", bits=16, taxa_hz=44100)
QMP3 = QualidadeReal(formato="MP3", bitrate_kbps=320)


# ---------------------------------------------------------------------------
# Conversões e agregado
# ---------------------------------------------------------------------------
class TestConversoes:
    def test_stream_real_da_faixa(self):
        q = qualidade_de_stream(
            {"bit_depth": 24, "sampling_rate": 96, "mime_type": "audio/flac"}, 27
        )
        assert q == Q96

    def test_stream_sem_campos_nao_inventa_teto(self):
        q = qualidade_de_stream({}, 27)
        assert not q.conhecida
        assert q.bits is None and q.taxa_hz is None

    def test_stream_mp3_sem_bitrate_nao_inventa_320(self):
        q = qualidade_de_stream({}, 5)
        assert q.formato == "MP3" and q.bitrate_kbps is None

    def test_catalogo_e_maximo_rotulado(self):
        assert (
            qualidade_do_catalogo(
                {"maximum_bit_depth": 24, "maximum_sampling_rate": 192}
            )
            == Q192
        )
        assert not qualidade_do_catalogo({}).conhecida

    def test_limitada_ao_tier_e_estimativa(self):
        assert qualidade_limitada_ao_tier(Q192, 7) == Q96
        assert qualidade_limitada_ao_tier(Q192, 6) == QCD
        assert qualidade_limitada_ao_tier(Q192, 27) == Q192
        assert qualidade_limitada_ao_tier(QCD, 27) == QCD

    def test_registro_antigo_hz_e_khz(self):
        assert qualidade_de_registro("FLAC", 24, 96000) == Q96
        assert qualidade_de_registro("FLAC", 24, 96) == Q96
        assert qualidade_de_registro("MP3", 16, 44.1).bits is None

    def test_dict_antigo_so_com_tier_nao_vira_bits(self):
        assert not qualidade_de_dict({"tier": 27}).conhecida
        assert qualidade_de_dict(qualidade_para_dict(Q96)) == Q96

    def test_tier_da_qualidade_real(self):
        assert tier_da_qualidade(Q192) == 27
        assert tier_da_qualidade(Q96) == 7
        assert tier_da_qualidade(QCD) == 6
        assert tier_da_qualidade(QMP3) == 5
        assert tier_da_qualidade(QualidadeReal()) is None


class TestAgregadoETemplates:
    def test_album_misto_14_mais_1(self):
        agregado = agregar_qualidades([Q96] * 14 + [Q192])
        assert agregado.misto
        # Maior -> menor, conforme o núcleo.
        assert agregado.tag_pasta == "[FLAC 24/192 · 24/96]"
        assert agregado.linhas_resumo() == (
            "FLAC 24bit/192kHz · 1 faixa",
            "FLAC 24bit/96kHz · 14 faixas",
        )

    def test_uniforme(self):
        agregado = agregar_qualidades([Q96] * 10)
        assert agregado.uniforme
        assert agregado.tag_pasta == "[FLAC 24/96]"
        assert agregado.linhas_resumo() == ("FLAC 24bit/96kHz · 10 faixas",)

    def test_misto_24_16_templates(self):
        valores = valores_template_agregado(agregar_qualidades([Q96, QCD]))
        assert valores["quality_tag"] == "FLAC 24/96 · 16/44.1"
        assert valores["bit_depth"] == "" and valores["sampling_rate"] == ""
        assert valores["quality"] == "MIXED"
        assert valores["format"] == "FLAC"

    def test_mais_de_tres_distintas(self):
        agregado = agregar_qualidades(
            [Q192, Q96, QCD, QualidadeReal(formato="FLAC", bits=24, taxa_hz=48000)]
        )
        assert agregado.tag_pasta == "[FLAC misto]"

    def test_desconhecida_tag_descreve_conhecidas(self):
        agregado = agregar_qualidades([Q96, QualidadeReal()])
        assert agregado.tem_desconhecida
        assert agregado.tag_pasta == "[FLAC 24/96]"
        assert "qualidade desconhecida · 1 faixa" in agregado.texto_resumo()
        assert valores_template_agregado(agregado)["quality"] == "MIXED"

    def test_nenhuma_conhecida_sem_tag_falsa(self):
        agregado = agregar_qualidades([QualidadeReal(), QualidadeReal()])
        assert agregado.tag_pasta == ""
        assert valores_template_agregado(agregado)["quality_tag"] == ""

    def test_template_da_faixa_pela_real(self):
        valores = valores_template_faixa(Q96)
        assert valores["quality_tag"] == "FLAC 24/96"
        assert valores["bit_depth"] == 24
        # Numérico (núcleo #137): {sampling_rate:.1f} funciona no template.
        assert valores["sampling_rate"] == 96
        assert valores["quality"] == 7


# ---------------------------------------------------------------------------
# Resumo agrupado
# ---------------------------------------------------------------------------
class TestResumo:
    def test_album_misto_duas_linhas(self):
        itens = [
            {"titulo": f"Faixa {i}", "status": "ok", "qualidade_real": Q96}
            for i in range(14)
        ] + [{"titulo": "Bônus", "status": "ok", "qualidade_real": Q192}]
        dados = downloader.dados_resumo(itens)
        assert dados["qualidade"] == (
            "FLAC 24bit/192kHz · 1 faixa · FLAC 24bit/96kHz · 14 faixas"
        )
        assert any(
            item.titulo == "Bônus" and "192kHz" in item.detalhe
            for item in dados["itens"]
        )

    def test_playlist_mista_agrupa_pelo_real(self):
        itens = [
            {"titulo": "A", "status": "ok", "qualidade_real": Q96},
            {"titulo": "B", "status": "ok", "qualidade_real": QCD},
            {"titulo": "C", "status": "ok", "qualidade_real": QMP3},
        ]
        dados = downloader.dados_resumo(itens)
        assert dados["qualidade"] == (
            "FLAC 24bit/96kHz · 1 faixa · FLAC 16bit/44,1kHz · 1 faixa"
            " · MP3 320 kbps · 1 faixa"
        )

    def test_baixada_sem_qualidade_e_desconhecida(self):
        dados = downloader.dados_resumo([{"titulo": "A", "status": "ok"}])
        assert dados["qualidade"] == "qualidade desconhecida · 1 faixa"


# ---------------------------------------------------------------------------
# Pasta: renomeio seguro e adoção de pasta legada
# ---------------------------------------------------------------------------
class TestPasta:
    def test_renomeio_nao_sobrescreve_destino(self, tmp_path):
        origem = tmp_path / "Album [IN PROGRESS]"
        destino = tmp_path / "Album [FLAC 24／96]"
        origem.mkdir()
        (origem / "01.flac").write_bytes(b"x")
        destino.mkdir()
        (destino / "outra.flac").write_bytes(b"y")
        resultado = downloader._renomear_pasta_seguro(str(origem), str(destino))
        assert resultado == str(origem)
        assert (destino / "outra.flac").read_bytes() == b"y"

    def test_renomeio_remove_destino_vazio(self, tmp_path):
        origem = tmp_path / "Album [IN PROGRESS]"
        destino = tmp_path / "Album [FLAC 24／96]"
        origem.mkdir()
        destino.mkdir()
        assert downloader._renomear_pasta_seguro(str(origem), str(destino)) == str(
            destino
        )
        assert destino.is_dir() and not origem.exists()

    def test_renomeio_destino_ancestral_album_misto(self, tmp_path):
        # {album_title}/{bit_depth:02}: provisório numerado, final
        # misto sem profundidade = pasta pai da de trabalho.
        origem = tmp_path / "Artista" / "Álbum" / "[IN PROGRESS] 24"
        origem.mkdir(parents=True)
        (origem / "01.flac").write_bytes(b"x")
        destino = tmp_path / "Artista" / "Álbum"
        resultado = downloader._renomear_pasta_seguro(str(origem), str(destino))
        assert resultado == str(destino)
        assert (destino / "01.flac").read_bytes() == b"x"
        assert not origem.exists()
        assert [p.name for p in (tmp_path / "Artista").iterdir()] == ["Álbum"]

    def test_renomeio_ancestral_com_conteudo_alheio_recusa(self, tmp_path):
        origem = tmp_path / "Álbum" / "[IN PROGRESS] 24"
        origem.mkdir(parents=True)
        (origem / "01.flac").write_bytes(b"x")
        (tmp_path / "Álbum" / "16").mkdir()
        destino = tmp_path / "Álbum"
        assert downloader._renomear_pasta_seguro(str(origem), str(destino)) == str(
            origem
        )
        assert (origem / "01.flac").exists()
        assert (tmp_path / "Álbum" / "16").is_dir()

    def test_renomeio_destino_descendente(self, tmp_path):
        origem = tmp_path / "Álbum"
        origem.mkdir()
        (origem / "01.flac").write_bytes(b"x")
        destino = origem / "24"
        assert downloader._renomear_pasta_seguro(str(origem), str(destino)) == str(
            destino
        )
        assert (destino / "01.flac").read_bytes() == b"x"

    def test_renomeio_incomplete_nao_deixa_ancestral_vazio(self, tmp_path):
        origem = tmp_path / "Artista" / "Álbum" / "[IN PROGRESS] 24"
        origem.mkdir(parents=True)
        (origem / "01.flac").write_bytes(b"x")
        destino = tmp_path / "Artista" / "[INCOMPLETE] Álbum"
        assert downloader._renomear_pasta_seguro(str(origem), str(destino)) == str(
            destino
        )
        assert (destino / "01.flac").exists()
        assert not (tmp_path / "Artista" / "Álbum").exists()

    def test_renomeio_ancestral_falha_restaura_origem(self, tmp_path, monkeypatch):
        origem = tmp_path / "Álbum" / "[IN PROGRESS] 24"
        origem.mkdir(parents=True)
        (origem / "01.flac").write_bytes(b"x")
        destino = tmp_path / "Álbum"
        _rename_real = downloader.os.rename
        _chamadas = {"n": 0}

        def _rename_falho(src, dst):
            _chamadas["n"] += 1
            if _chamadas["n"] == 2:
                raise OSError("falha simulada")
            return _rename_real(src, dst)

        monkeypatch.setattr(downloader.os, "rename", _rename_falho)
        assert downloader._renomear_pasta_seguro(str(origem), str(destino)) == str(
            origem
        )
        assert (origem / "01.flac").read_bytes() == b"x"
        assert [p.name for p in tmp_path.iterdir()] == ["Álbum"]

    def test_renomeio_raiz_biblioteca_nunca_move(self, tmp_path):
        # {bit_depth} misto: álbum na raiz; final uniforme não move
        # a biblioteca inteira (outro álbum fica onde estava).
        raiz = tmp_path / "Música"
        (raiz / "Outro Álbum").mkdir(parents=True)
        (raiz / "01.flac").write_bytes(b"x")
        resultado = downloader._renomear_pasta_seguro(
            str(raiz), str(raiz / "16"), raiz=str(raiz)
        )
        assert resultado == str(raiz)
        assert (raiz / "Outro Álbum").is_dir()
        assert (raiz / "01.flac").exists()
        assert not (raiz / "16").exists()
        # E o inverso: subpasta não vira a raiz.
        origem = raiz / "24"
        origem.mkdir()
        assert downloader._renomear_pasta_seguro(
            str(origem), str(raiz), raiz=str(raiz)
        ) == str(origem)

    def test_renomeio_descendente_falha_restaura_origem(self, tmp_path, monkeypatch):
        origem = tmp_path / "Álbum"
        origem.mkdir()
        (origem / "01.flac").write_bytes(b"x")
        destino = origem / "24"
        _rename_real = downloader.os.rename
        _chamadas = {"n": 0}

        def _rename_falho(src, dst):
            _chamadas["n"] += 1
            if _chamadas["n"] == 2:
                raise OSError("falha simulada")
            return _rename_real(src, dst)

        monkeypatch.setattr(downloader.os, "rename", _rename_falho)
        assert downloader._renomear_pasta_seguro(str(origem), str(destino)) == str(
            origem
        )
        assert (origem / "01.flac").read_bytes() == b"x"
        assert [p.name for p in tmp_path.iterdir()] == ["Álbum"]

    def test_renomeio_ancestral_nome_longo(self, tmp_path):
        nome = "A" * 250
        origem = tmp_path / nome / "[IN PROGRESS] 24"
        origem.mkdir(parents=True)
        (origem / "01.flac").write_bytes(b"x")
        destino = tmp_path / nome
        assert downloader._renomear_pasta_seguro(str(origem), str(destino)) == str(
            destino
        )
        assert (destino / "01.flac").exists()

    def test_renomeio_raiz_por_caminho_symlink_nunca_move(self, tmp_path):
        # Raiz configurada via pai symlink, origem pelo caminho real:
        # mesma pasta, guarda por identidade (Devin ultra-core #138).
        real = tmp_path / "ssd"
        raiz = real / "Música"
        (raiz / "Outro Álbum").mkdir(parents=True)
        (raiz / "01.flac").write_bytes(b"x")
        disco = tmp_path / "disco"
        disco.symlink_to(real, target_is_directory=True)
        destino = real / "Música [FLAC]"
        resultado = downloader._renomear_pasta_seguro(
            str(raiz), str(destino), raiz=str(disco / "Música")
        )
        assert resultado == str(raiz)
        assert (raiz / "Outro Álbum").is_dir()
        assert not destino.exists()

    def test_renomeio_descendente_com_subpasta_alheia_recusa(self, tmp_path):
        origem = tmp_path / "Álbum"
        (origem / "OutraEdicao").mkdir(parents=True)
        (origem / "01.flac").write_bytes(b"x")
        (origem / "OutraEdicao" / "alheia.flac").write_bytes(b"y")
        destino = origem / "24"
        assert downloader._renomear_pasta_seguro(str(origem), str(destino)) == str(
            origem
        )
        assert (origem / "OutraEdicao" / "alheia.flac").exists()
        assert not destino.exists()

    def test_pasta_legada_unica_e_adotada(self, tmp_path):
        legada = tmp_path / "Album [FLAC 24]"
        legada.mkdir()
        encontrada = downloader._pasta_existente_do_album(
            str(tmp_path), "Album [FLAC 24／96]"
        )
        assert encontrada == str(legada)

    def test_pasta_legada_ambigua_nao_e_adivinhada(self, tmp_path):
        (tmp_path / "Album [FLAC 24]").mkdir()
        (tmp_path / "Album [FLAC 16]").mkdir()
        assert (
            downloader._pasta_existente_do_album(str(tmp_path), "Album [FLAC 24／96]")
            is None
        )


# ---------------------------------------------------------------------------
# Faixa existente: rótulo real, sem teto
# ---------------------------------------------------------------------------
class TestExistenteSemTeto:
    def test_descricao_pela_qualidade_gravada(self):
        from qobuz_dl.faixa_existente import FaixaExistente

        # Registrada no tier 27, mas o arquivo é 24/96: o rótulo é 96.
        faixa = FaixaExistente("/x/01.flac", 27, "banco", qualidade_real=Q96)
        assert faixa.descricao == "FLAC 24bit/96kHz"
        assert "192" not in faixa.descricao

    def test_descricao_desconhecida_nao_promete(self):
        from qobuz_dl.faixa_existente import FaixaExistente

        faixa = FaixaExistente("/x/01.flac", 27, "banco")
        assert faixa.descricao == "qualidade desconhecida"


# ---------------------------------------------------------------------------
# Álbum de ponta a ponta (fakes, sem rede)
# ---------------------------------------------------------------------------
@pytest.fixture
def no_http_session(monkeypatch):
    class FakeSession:
        async def aclose(self):
            return None

    monkeypatch.setattr(downloader.httpx, "AsyncClient", lambda *a, **k: FakeSession())


def _album_meta(qualidades_catalogo):
    tracks = []
    for i, (bits, taxa) in enumerate(qualidades_catalogo, start=1):
        tracks.append(
            {
                "id": f"track-{i}",
                "title": f"Faixa {i}",
                "track_number": i,
                "media_number": 1,
                "streamable": True,
                "maximum_bit_depth": bits,
                "maximum_sampling_rate": taxa,
                "performer": {"name": "Artist"},
            }
        )
    return {
        "streamable": True,
        "title": "Album",
        "url": "album-url",
        "release_date_original": "2024-01-01",
        "artist": {"name": "Artist"},
        "image": {"large": "https://example.test/cover.jpg"},
        "tracks": {"items": tracks},
        "tracks_count": len(tracks),
        "media_count": 1,
    }


async def _rodar_album(
    monkeypatch, tmp_path, catalogo, entregues, falhas=(), qualidade=27
):
    """download_release com _process_track fake que 'baixa' arquivos."""
    meta = _album_meta(catalogo)

    async def get_album_meta(item_id):
        return meta

    obj = downloader.Download(
        SimpleNamespace(get_album_meta=get_album_meta),
        "album-1",
        str(tmp_path),
        qualidade,
        fetch_lyrics=False,
    )

    async def get_format(*args, **kwargs):
        return ("flac", True, 24, 192000)

    monkeypatch.setattr(obj, "_get_format", get_format)

    cabecalhos = []
    monkeypatch.setattr(
        downloader,
        "print_download_header",
        lambda titulo, campos: cabecalhos.append((titulo, dict(campos))),
    )
    resumos = []
    monkeypatch.setattr(
        downloader.ui,
        "summary_downloads",
        lambda *args, **kwargs: resumos.append(kwargs),
    )

    async def fake_process_track(idx, track, *, dirn, sentinel_tracks=None, **kwargs):
        album_path = dirn
        tid = str(track["id"])
        if tid in falhas:
            if sentinel_tracks is not None:
                sentinel_tracks[tid] = {"success": False}
            return False
        nome = f"{track['track_number']:02d}. {track['title']}.flac"
        caminho = os.path.join(album_path, nome)
        os.makedirs(album_path, exist_ok=True)
        with open(caminho, "wb") as arquivo:
            arquivo.write(b"fake")
        qualidade_real = entregues[tid]
        if sentinel_tracks is not None:
            sentinel_tracks[tid] = {
                "success": True,
                "path": os.path.relpath(caminho, album_path),
                "qualidade_real": qualidade_real,
                "tier_entregue": tier_da_qualidade(qualidade_real),
                "fallback": False,
            }
        return True

    monkeypatch.setattr(obj, "_process_track", fake_process_track)
    resultado = await obj.download_release()
    pastas = sorted(p.name for p in tmp_path.rglob("*") if p.is_dir())
    return resultado, cabecalhos, resumos, pastas


async def test_album_uniforme_pasta_e_resumo(monkeypatch, tmp_path, no_http_session):
    catalogo = [(24, 96)] * 3
    entregues = {f"track-{i}": Q96 for i in (1, 2, 3)}
    resultado, cabecalhos, resumos, pastas = await _rodar_album(
        monkeypatch, tmp_path, catalogo, entregues
    )
    assert resultado is True
    assert any(p.endswith("[FLAC 24／96]") for p in pastas), pastas
    titulo, campos = cabecalhos[0]
    assert campos["Qualidade pedida"] == "FLAC 24-bit acima de 96 kHz"
    assert "Máx. no catálogo" not in campos
    assert resumos[-1]["qualidade"] == "FLAC 24bit/96kHz · 3 faixas"


async def test_album_misto_nao_e_a_maior_faixa(monkeypatch, tmp_path, no_http_session):
    catalogo = [(24, 96)] * 14 + [(24, 192)]
    entregues = {f"track-{i}": Q96 for i in range(1, 15)}
    entregues["track-15"] = Q192
    resultado, cabecalhos, resumos, pastas = await _rodar_album(
        monkeypatch, tmp_path, catalogo, entregues
    )
    assert resultado is True
    assert any(p.endswith("[FLAC 24／192 · 24／96]") for p in pastas), pastas
    _titulo, campos = cabecalhos[0]
    # Pedido → agregado real misto, sem prometer 192 p/ o álbum todo.
    assert campos["Qualidade pedida"] == "FLAC 24-bit acima de 96 kHz"
    assert "Qualidade" not in campos
    assert "Máx. no catálogo" not in campos
    assert resumos[-1]["qualidade"] == (
        "FLAC 24bit/192kHz · 1 faixa · FLAC 24bit/96kHz · 14 faixas"
    )
    # Sentinela: qualidade real por faixa + agregado explícito.
    sentinelas = list(tmp_path.rglob(".streamrip.json"))
    assert sentinelas
    dados = json.loads(sentinelas[0].read_text(encoding="utf-8"))
    assert dados["quality"]["quality_tag"] == "FLAC 24/192 · 24/96"
    assert dados["quality"]["misto"] is True
    assert "bit_depth" not in dados["quality"]  # misto não promete uniforme
    por_faixa = {faixa["id"]: faixa for faixa in dados["tracks"]}
    assert por_faixa["track-15"]["qualidade"]["taxa_hz"] == 192000
    assert por_faixa["track-1"]["qualidade"]["taxa_hz"] == 96000


async def test_album_parcial_corrige_pasta(monkeypatch, tmp_path, no_http_session):
    catalogo = [(24, 96)] * 3
    entregues = {"track-1": Q96, "track-2": Q96}
    resultado, _cab, _res, pastas = await _rodar_album(
        monkeypatch, tmp_path, catalogo, entregues, falhas={"track-3"}
    )
    assert resultado is False
    assert any("[INCOMPLETE]" in p and p.endswith("[FLAC 24／96]") for p in pastas), (
        pastas
    )


def test_vazio_formatavel_preserva_preenchimento():
    from qobuz_dl.tags.qualidade_real import VazioFormatavel

    # Preenchimento que str vazia aceita vale; numérico rende vazio.
    assert "{isrc:0>12}".format(isrc=VazioFormatavel()) == "000000000000"
    assert "{sampling_rate:.1f}".format(sampling_rate=VazioFormatavel()) == ""


def test_vazio_numerico_nao_vira_zero():
    from qobuz_dl.tags.qualidade_real import vazio_para_campo

    assert "{bit_depth:02}".format(bit_depth=vazio_para_campo("bit_depth")) == ""
    assert "{isrc:0>12}".format(isrc=vazio_para_campo("isrc")) == "000000000000"
