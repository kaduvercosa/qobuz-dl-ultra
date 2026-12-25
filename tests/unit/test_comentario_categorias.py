"""COMMENT com categorias e endereço fixo (01-08) no qobuz-dl-ultra.

Contrato aprovado: cabeçalho de categoria só no painel (na tag vão as
linhas de sempre, em ordem canônica), slot vazio colapsa, nota do
usuário na categoria 08, sem valor novo mantém o antigo (vazio nunca
apaga) e o `tags` retroativo FORÇA a ordem canônica mesmo quando só
reordena. A ponte `qobuz_dl.tags.comentario` delega ao registro do
ultra-core novo quando presente e usa a reserva local testada aqui
com o núcleo publicado.
"""

import asyncio

import mutagen.id3 as id3
import pytest
from mutagen.flac import FLAC

from qobuz_dl import lyrics_comment, metadata, retro_tags, ui
from qobuz_dl.settings import QobuzDLSettings
from qobuz_dl.tags import comentario, link_tags

from .test_metadata_cover_info import _album, _item
from .test_metadata_tagging import _flac_minimo, _mp3_minimo

pytestmark = pytest.mark.unit

ESPINHA = (
    "Fonte: Qobuz\n"
    "Qualidade: FLAC 24-bit / 96 kHz / Estéreo\n"
    "Máx. no Qobuz: 24-bit / 192 kHz\n"
    "Hi-res: Sim\n"
    "Duração: 4:05\n"
    "Tipo: Album\n"
    "Lançamento: 2024-05-01\n"
    "Trk ID: 555\n"
    "Faixa Qobuz: https://open.qobuz.com/track/555\n"
    "Álbum Qobuz: https://open.qobuz.com/album/999\n"
    "Artista Qobuz: https://open.qobuz.com/artist/7\n"
    "Faixa Apple Music: https://music.apple.com/br/album/x/1?i=2\n"
    "Álbum Apple Music: https://music.apple.com/br/album/x/1\n"
    "Capa embutida: 1 MiB | Original | Solicitada: org\n"
    "Capa: Apple/iTunes\n"
    "Letra: Qobuz (sincronizada, EN)\n"
    "minha nota"
)


class TestRegistro:
    def test_ordem_e_cabecalhos(self):
        grupos = comentario.agrupar_comentario(ESPINHA)
        assert [g.cabecalho for g in grupos] == [
            "01 ORIGEM",
            "02 QUALIDADE",
            "03 FAIXA",
            "04 LINKS DO SERVIÇO",
            "05 LINKS EXTERNOS",
            "06 CAPA",
            "07 LETRA",
            "08 NOTAS",
        ]
        # Cabeçalho é só do painel: a tag não tem "01 ORIGEM".
        assert comentario.ordenar_comentario(ESPINHA) == ESPINHA
        assert "01 ORIGEM" not in ESPINHA

    def test_slot_vazio_colapsa_e_coluna_fixa(self):
        texto = comentario.montar_comentario(
            {"fonte": "Qobuz", "qualidade": "FLAC 16-bit / 44.1 kHz / Estéreo"},
            servico="Qobuz",
        )
        assert texto.splitlines() == [
            "Fonte: Qobuz",
            "Qualidade: FLAC 16-bit / 44.1 kHz / Estéreo",
        ]
        # Sem "Máx. no Qobuz" a coluna não anda: largura do registro.
        assert comentario.largura_rotulo_comentario("Qobuz") == 17

    def test_reserva_espelha_o_registro(self):
        # A reserva local (núcleo publicado) é testada direto, para
        # continuar válida mesmo quando o núcleo novo estiver presente.
        linhas = comentario._reserva_analisar(ESPINHA)
        assert [linha.slot for linha in linhas] == list(
            comentario.CHAVES_SLOTS_COMENTARIO
        )
        assert comentario._reserva_largura_rotulo("Qobuz") == 17


class TestMesclar:
    def test_troca_no_slot_e_nota_fica_no_fim(self):
        antigo = "minha nota\nLetra: antiga\nFonte: Qobuz\nCapa: Qobuz"
        novo = comentario.mesclar_comentario(
            antigo, {"letra": "nova (sincronizada)"}, servico="Qobuz"
        )
        assert novo.splitlines() == [
            "Fonte: Qobuz",
            "Capa: Qobuz",
            "Letra: nova (sincronizada)",
            "minha nota",
        ]

    def test_sem_valor_novo_mantem_capa_letra_apple_e_nota(self):
        novo = comentario.mesclar_comentario(
            ESPINHA, {"qualidade": "FLAC 24-bit / 192 kHz / Estéreo"}
        )
        assert "Capa: Apple/iTunes" in novo
        assert "Letra: Qobuz (sincronizada, EN)" in novo
        assert "Faixa Apple Music:" in novo
        assert novo.endswith("minha nota")

    def test_fragmento_so_capa_letra_preenche_depois(self):
        fragmento = "Capa: Qobuz\nLetra: Qobuz (sync)\nnota"
        novo = comentario.mesclar_comentario(
            fragmento,
            {"fonte": "Qobuz", "trk_id": "555"},
            servico="Qobuz",
        )
        assert novo.splitlines() == [
            "Fonte: Qobuz",
            "Trk ID: 555",
            "Capa: Qobuz",
            "Letra: Qobuz (sync)",
            "nota",
        ]

    def test_duplicata_primeira_ocorrencia_e_explicito_vence(self):
        antigo = "Fonte: Qobuz\nCapa: Qobuz\nCapa: Apple/iTunes"
        assert comentario.valor_do_slot_comentario(antigo, "capa") == "Qobuz"
        novo = comentario.mesclar_comentario(antigo, {"capa": "Apple/iTunes"})
        assert novo.count("Capa:") == 1 and "Capa: Apple/iTunes" in novo

    def test_album_apple_novo_derruba_faixa_antiga(self):
        antigo = (
            "Faixa Apple Music: https://music.apple.com/br/album/x/1?i=2\n"
            "Álbum Apple Music: https://music.apple.com/br/album/x/1"
        )
        novo = comentario.mesclar_comentario(
            antigo,
            {"album_apple": "https://music.apple.com/br/album/y/9"},
        )
        assert "Faixa Apple Music" not in novo
        assert "album/y/9" in novo

    def test_legado_reconhecido_e_texto_preservado(self):
        legado = (
            "Qobuz | Trk ID: 1 | Cover: 10 KiB (Req: org, Org: YES)"
            " | Álbum na Apple Music: https://music.apple.com/br/album/x/1"
            " | Track Qobuz: https://open.qobuz.com/track/1"
        )
        ordenado = comentario.ordenar_comentario(legado)
        # Formato antigo continua uma linha só, segmentos na ordem
        # canônica e texto legado preservado.
        segmentos = ordenado.split(" | ")
        assert segmentos[0] == "Qobuz"
        assert segmentos.index("Trk ID: 1") < segmentos.index(
            "Track Qobuz: https://open.qobuz.com/track/1"
        )
        assert "Álbum na Apple Music:" in ordenado
        assert "Cover: 10 KiB" in ordenado
        # Equivalente por slot ao canônico, mas precisa canonicalizar
        # a ordem (o texto legado em si é preservado até reescrever).
        assert comentario.precisa_canonicalizar_comentario(legado)
        assert not comentario.precisa_canonicalizar_comentario(ordenado)

    def test_nota_parecida_com_link_nao_some(self):
        antigo = "Fonte: Qobuz\nouça Faixa Qobuz: depois eu conto"
        novo = comentario.mesclar_comentario(antigo, {"trk_id": "1"})
        assert novo.endswith("ouça Faixa Qobuz: depois eu conto")

    def test_nota_apos_campo_no_legado_pipe_nao_some(self):
        antigo = "Qobuz | 24b/96kHz | Trk ID: 1 | Minha nota pessoal"
        novo = comentario.mesclar_comentario(
            antigo, {"fonte": "Qobuz", "trk_id": "555"}, servico="Qobuz"
        )
        assert novo.endswith("Minha nota pessoal")
        assert "Trk ID: 555" in novo

    def test_pipe_dentro_de_valor_nao_canonicaliza_para_sempre(self):
        texto = (
            "Fonte: Qobuz\n"
            "Capa embutida: 1 MiB | Original | Solicitada: org\n"
            "nota com | pipe"
        )
        assert not comentario.precisa_canonicalizar_comentario(texto)
        assert comentario.ordenar_comentario(texto) == texto


class TestLetras:
    def test_merge_flac_troca_07_antes_da_nota(self):
        antigo = ["minha nota", "Letra: antiga", "Fonte: Qobuz"]
        novo = lyrics_comment.merge_flac(antigo, "Letra: nova")
        assert novo.splitlines() == ["Fonte: Qobuz", "Letra: nova", "minha nota"]

    def test_merge_mp3_legado_com_nota_vira_multilinha(self):
        antigo = "Fonte: Qobuz | Letra: antiga | minha nota"
        novo = lyrics_comment.merge_mp3(antigo, "Letra: nova")
        assert novo.splitlines() == ["Fonte: Qobuz", "Letra: nova", "minha nota"]
        # Segunda troca não engole a nota.
        assert lyrics_comment.merge_mp3(novo, "Letra: outra") == (
            "Fonte: Qobuz\nLetra: outra\nminha nota"
        )


class TestLinkTagsLegadas:
    def test_deriva_do_comentario_final_legado(self):
        comentario_legado = (
            "Track Qobuz: https://open.qobuz.com/track/1\n"
            "Álbum na Apple Music: https://music.apple.com/br/album/x/1\n"
            "Faixa Tidal: https://tidal.com/track/9"
        )
        urls = link_tags.urls_do_comentario(comentario_legado)
        assert urls["QOBUZ_APP_TRACK_URL"] == "https://open.qobuz.com/track/1"
        assert urls["APPLE_MUSIC_ALBUM_URL"].endswith("/album/x/1")
        # Link de outro serviço não alimenta a tag do Qobuz.
        assert "tidal.com" not in str(urls)


class TestTagsForcaOrdemCanonica:
    """TESTE EXATO da decisão: fora de ordem, sem valor novo, o `tags`
    regrava canônico e conta como alteração; a 2ª execução não muda."""

    def test_offline_regrava_canonico_e_segunda_vez_sem_mudanca(self, tmp_path):
        origem = _flac_minimo(tmp_path / "a.flac")
        audio = FLAC(origem)
        audio["TITLE"] = "Faixa"
        # Mesmos valores, fora de ordem, nota no meio: nenhum valor novo.
        audio["COMMENT"] = (
            "minha nota\n"
            "Letra: Qobuz (sync)\n"
            "Capa: Apple/iTunes\n"
            "Faixa Qobuz: https://open.qobuz.com/track/555\n"
            "Trk ID: 555\n"
            "Fonte: Qobuz"
        )
        audio.save()

        primeiro = asyncio.run(
            retro_tags._normalizar_offline(origem, QobuzDLSettings())
        )
        assert primeiro["changed"] is True
        assert "COMMENT" in primeiro["changed_keys"]
        gravado = FLAC(origem)["COMMENT"][0]
        assert gravado.splitlines() == [
            "Fonte: Qobuz",
            "Trk ID: 555",
            "Faixa Qobuz: https://open.qobuz.com/track/555",
            "Capa: Apple/iTunes",
            "Letra: Qobuz (sync)",
            "minha nota",
        ]

        segundo = asyncio.run(retro_tags._normalizar_offline(origem, QobuzDLSettings()))
        assert segundo["changed"] is False
        assert segundo["changed_keys"] == []
        assert FLAC(origem)["COMMENT"][0] == gravado

    def test_retag_completo_conta_so_reordenar(self, tmp_path):
        # Caminho completo do `tags` (tag_flac): mesmos valores que o
        # retag produziria, só fora de ordem -> COMMENT conta.
        origem = _flac_minimo(tmp_path / "a.flac")
        metadata.tag_flac(
            origem,
            str(tmp_path),
            origem,
            _item(),
            _album(),
            istrack=False,
            em_image=False,
            settings=QobuzDLSettings(),
        )
        canonico = FLAC(origem)["COMMENT"][0]
        fora_de_ordem = "\n".join(reversed(canonico.splitlines()))
        audio = FLAC(origem)
        audio["COMMENT"] = fora_de_ordem
        audio.save()
        antes = retro_tags.snapshot_tags(origem)["text"]

        metadata.tag_flac(
            origem,
            str(tmp_path),
            origem,
            _item(),
            _album(),
            istrack=False,
            em_image=False,
            settings=QobuzDLSettings(),
        )
        depois = retro_tags.snapshot_tags(origem)["text"]
        assert FLAC(origem)["COMMENT"][0] == canonico
        assert "COMMENT" in retro_tags.changed_tag_keys(antes, depois)

        # Segunda execução: sem mudança.
        metadata.tag_flac(
            origem,
            str(tmp_path),
            origem,
            _item(),
            _album(),
            istrack=False,
            em_image=False,
            settings=QobuzDLSettings(),
        )
        terceiro = retro_tags.snapshot_tags(origem)["text"]
        assert retro_tags.changed_tag_keys(depois, terceiro) == []


class TestCaminhosParciais:
    def test_links_only_troca_no_lugar_sem_reordenar_a_forca(self, tmp_path):
        origem = _flac_minimo(tmp_path / "a.flac")
        audio = FLAC(origem)
        audio["COMMENT"] = (
            "minha nota\nFaixa Qobuz: https://open.qobuz.com/track/1\nFonte: Qobuz"
        )
        audio.save()
        # Mesmo link: só reordenar não regrava o COMMENT neste caminho
        # parcial (completa só as tags de link que faltavam).
        metadata.update_service_links_only(
            origem, {"id": None}, {"id": 1}, QobuzDLSettings()
        )
        assert FLAC(origem)["COMMENT"][0].startswith("minha nota")
        assert (
            metadata.update_service_links_only(
                origem, {"id": None}, {"id": 1}, QobuzDLSettings()
            )
            is False
        )
        # Link novo troca no slot 04 e a nota continua em 08.
        assert metadata.update_service_links_only(
            origem, {"id": 999}, {"id": 555}, QobuzDLSettings()
        )
        linhas = FLAC(origem)["COMMENT"][0].splitlines()
        assert linhas[-1] == "minha nota"
        assert "Faixa Qobuz: https://open.qobuz.com/track/555" in linhas
        assert "Álbum Qobuz: https://open.qobuz.com/album/999" in linhas
        assert linhas.index("Fonte: Qobuz") < linhas.index(
            "Faixa Qobuz: https://open.qobuz.com/track/555"
        )

    def test_covers_only_mp3_sem_cover_legado_novo(self, tmp_path):
        origem = _mp3_minimo(tmp_path / "a.mp3")
        audio = id3.ID3(origem)
        audio.add(
            id3.COMM(
                encoding=3,
                lang="eng",
                desc="",
                text=["Fonte: Qobuz\nLetra: Qobuz (sync)\nminha nota"],
            )
        )
        audio.save(origem)
        capa = tmp_path / "capa.jpg"
        # JPEG mínimo válido para o mutagen embutir.
        capa.write_bytes(
            b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
            b"\xff\xdb\x00C\x00" + bytes(64) + b"\xff\xd9"
        )
        assert metadata.replace_cover_only(
            origem,
            str(capa),
            cover_source="Apple/iTunes",
            settings=QobuzDLSettings(),
        )
        texto = id3.ID3(origem).getall("COMM")[0].text[0]
        assert "Cover:" not in texto
        linhas = texto.splitlines()
        assert linhas[0] == "Fonte: Qobuz"
        assert any(linha.startswith("Capa embutida:") for linha in linhas)
        assert "Capa: Apple/iTunes" in linhas
        assert linhas.index("Capa: Apple/iTunes") < linhas.index("Letra: Qobuz (sync)")
        assert linhas[-1] == "minha nota"


class TestApiDaPonte:
    def test_atualizar_e_linhas_mescladas(self):
        antigo = "Capa: Qobuz\nnota"
        assert comentario.atualizar_comentario(
            antigo, servico="Qobuz", fonte="Qobuz", letra="Qobuz (sync)"
        ).splitlines() == ["Fonte: Qobuz", "Capa: Qobuz", "Letra: Qobuz (sync)", "nota"]
        assert (
            comentario.linhas_mescladas_comentario(antigo, {"fonte": "Qobuz"})[0]
            == "Fonte: Qobuz"
        )

    def test_montar_com_notas_e_valor_com_rotulo(self):
        texto = comentario.montar_comentario(
            {"fonte": "Fonte: Qobuz", "notas": ["uma", "duas"]},
            servico="Qobuz",
            notas="tres",
        )
        assert texto.splitlines() == ["Fonte: Qobuz", "uma", "duas", "tres"]

    def test_comparar_equivalentes_e_forcar(self):
        fora = "Capa: Qobuz\nFonte: Qobuz\nCapa: Apple/iTunes"
        canonico = comentario.forcar_ordem_canonica_comentario(fora)
        assert canonico == "Fonte: Qobuz\nCapa: Qobuz"
        assert comentario.comentarios_equivalentes(fora, canonico)
        assert comentario.precisa_canonicalizar_comentario(fora)
        assert not comentario.precisa_canonicalizar_comentario(canonico)
        diferencas = comentario.comparar_comentarios(
            canonico, "Fonte: Qobuz\nCapa: Apple/iTunes\nLetra: nova"
        )
        assert [(d.slot, d.antigo, d.novo) for d in diferencas] == [
            ("capa", "Qobuz", "Apple/iTunes"),
            ("letra", None, "nova"),
        ]

    def test_valor_do_slot_e_chave_do_rotulo(self):
        assert comentario.valor_do_slot_comentario(ESPINHA, "notas") == "minha nota"
        assert comentario.valor_do_slot_comentario(ESPINHA, "fonte") == "Qobuz"
        assert comentario.valor_do_slot_comentario("Fonte: Qobuz", "capa") is None
        with pytest.raises(ValueError, match="desconhecido"):
            comentario._reserva_valor_do_slot(ESPINHA, "inexistente")
        assert comentario.chave_do_rotulo("Faixa no Qobuz", "https://x") == (
            "faixa_servico"
        )
        assert comentario.chave_do_rotulo("Álbum na Apple Music", "https://x") == (
            "album_apple"
        )
        assert comentario.chave_do_rotulo("Cover", "10 KiB") == "capa_embutida"
        assert comentario.chave_do_rotulo("Faixa bônus", "ao vivo") is None
        assert comentario.chave_do_rotulo("Máx. no volume", "alto") is None
        assert comentario.categoria_do_slot("letra") == ("07", "letra", "LETRA")
        assert comentario.cabecalho_da_categoria("capa") == "06 CAPA"
        assert comentario.rotulo_do_slot("faixa_servico", "Tidal") == "Faixa Tidal"
        assert comentario.rotulo_do_slot("desconhecido") == "desconhecido"

    def test_agrupar_mantem_duplicata_e_colapsa_vazio(self):
        grupos = comentario.agrupar_comentario(
            "Capa: Qobuz\nFonte: Qobuz\nCapa: Apple/iTunes\nnota"
        )
        assert [g.cabecalho for g in grupos] == ["01 ORIGEM", "06 CAPA", "08 NOTAS"]
        capa = next(g for g in grupos if g.cabecalho == "06 CAPA")
        assert [linha.valor for linha in capa.linhas] == ["Qobuz", "Apple/iTunes"]

    def test_reserva_entradas_variadas(self):
        assert comentario._reserva_analisar(None) == []
        assert comentario._reserva_analisar(b"Fonte: Qobuz")[0].slot == "fonte"
        assert comentario._reserva_mesclar(None, {"fonte": "Qobuz"}) == "Fonte: Qobuz"
        assert comentario._reserva_mesclar("Fonte: Qobuz", "Letra: nova\nnota") == (
            "Fonte: Qobuz\nLetra: nova\nnota"
        )
        with pytest.raises(ValueError, match="desconhecido"):
            comentario._reserva_mesclar("Fonte: Qobuz", {"inexistente": "x"})
        # Nota nova soma sem duplicar; vazio nunca apaga.
        assert (
            comentario._reserva_mesclar(
                "Fonte: Qobuz\nnota", {"notas": ["nota", "outra"], "capa": ""}
            )
            == "Fonte: Qobuz\nnota\noutra"
        )

    def test_diff_campos_agrupado_e_reordenacao(self):
        diffs = retro_tags.diff_campos(
            {"COMMENT": ["Fonte: Qobuz\nCapa: Qobuz"]},
            {"COMMENT": ["Fonte: Qobuz\nCapa: Apple/iTunes"]},
        )
        assert len(diffs) == 1
        # Sem cabeçalho próprio no valor: quem põe "06 CAPA" (uma vez
        # por lado) é o renderizador; aqui só o slot que mudou.
        assert diffs[0].novos == ("Capa             : Apple/iTunes",)
        assert all("06 CAPA" not in linha for linha in diffs[0].antigos)
        reordenado = retro_tags.diff_campos(
            {"COMMENT": ["Capa: Qobuz\nFonte: Qobuz"]},
            {"COMMENT": ["Fonte: Qobuz\nCapa: Qobuz"]},
        )
        assert any("ordem canônica" in linha for linha in reordenado[0].novos)

    def test_diff_renderizado_cabecalho_uma_vez_tela_estreita_e_larga(self):
        # Regressão: cabeçalho nosso + um valor por slot fazia o
        # renderizador repetir "04 LINKS DO SERVIÇO" antes de cada
        # link (e o cabeçalho saía duas vezes seguidas). Só slots
        # alterados, link inteiro, nas duas larguras.
        link_antes = "https://open.qobuz.com/track/" + "1" * 90
        link_depois = "https://open.qobuz.com/track/" + "2" * 90
        antes = {
            "COMMENT": (
                "Fonte: Qobuz\nQualidade: 16b/44.1kHz\n"
                f"Faixa Qobuz: {link_antes}\n"
                "Álbum Qobuz: https://open.qobuz.com/album/aaa\n"
                "Letra: LRCLIB (sincronizada)"
            )
        }
        depois = {
            "COMMENT": (
                "Fonte: Qobuz\nQualidade: 24b/96kHz\n"
                f"Faixa Qobuz: {link_depois}\n"
                "Álbum Qobuz: https://open.qobuz.com/album/bbb\n"
                "Letra: Musixmatch (sincronizada)"
            )
        }
        diffs = retro_tags.diff_campos(antes, depois)
        for largura in (40, 100):
            linhas = ui.Apresentacao(largura=largura).bloco_item(
                ui.BlocoItem("Faixa teste", status="alterado", diffs=diffs)
            )
            texto = "\n".join(linhas)
            for cabecalho in ("02 QUALIDADE", "04 LINKS DO SERVIÇO", "07 LETRA"):
                # Uma vez no lado "-" e uma no "+": nunca duplicado.
                assert texto.count(cabecalho) == 2, (largura, cabecalho, texto)
            assert "01 ORIGEM" not in texto  # Fonte não mudou: fora do diff
            assert "Fonte" not in texto
            # Link inteiro e copiável (pode quebrar de linha no
            # estreito, mas sem "…" nem pedaço faltando).
            assert "…" not in texto
            assert link_antes in texto.replace("\n", "").replace(" ", "")
            assert link_depois in texto.replace("\n", "").replace(" ", "")
        # format_tag_diff (texto puro): mesmo contrato.
        puro = "\n".join(retro_tags.format_tag_diff(antes, depois))
        assert puro.count("04 LINKS DO SERVIÇO") == 1
        assert link_antes in puro and link_depois in puro
        assert "Fonte" not in puro

    def test_diff_reordenacao_explicativa_uma_vez_renderizado(self):
        diffs = retro_tags.diff_campos(
            {"COMMENT": "Capa: Qobuz\nFonte: Qobuz"},
            {"COMMENT": "Fonte: Qobuz\nCapa: Qobuz"},
        )
        for largura in (40, 100):
            texto = "\n".join(
                ui.Apresentacao(largura=largura).bloco_item(
                    ui.BlocoItem("Faixa", status="alterado", diffs=diffs)
                )
            )
            assert texto.count("ordem canônica aplicada") == 1
            assert "06 CAPA" not in texto and "01 ORIGEM" not in texto

    def test_aplicar_link_tags_arquivo_invalido_nao_quebra(self, tmp_path):
        falso = tmp_path / "a.flac"
        falso.write_bytes(b"nao-e-flac")
        assert metadata.aplicar_link_tags_do_comentario(str(falso)) is False
        outro = tmp_path / "a.ogg"
        outro.write_bytes(b"x")
        assert metadata.aplicar_link_tags_do_comentario(str(outro)) is False


class TestAchadosDevinPr97:
    def test_nota_com_link_nao_ocupa_slot_do_link_oficial(self):
        antigo = (
            "Faixa Qobuz: https://open.qobuz.com/track/1\n"
            "Faixa bônus: https://example.org/bonus"
        )
        novo = comentario.forcar_ordem_canonica_comentario(antigo)
        assert "Faixa Qobuz: https://open.qobuz.com/track/1" in novo
        assert novo.endswith("Faixa bônus: https://example.org/bonus")

    def test_nota_apos_cover_legado_sobrevive_a_troca_de_capa(self, tmp_path):
        origem = _mp3_minimo(tmp_path / "a.mp3")
        audio = id3.ID3(origem)
        audio.add(
            id3.COMM(
                encoding=3,
                lang="eng",
                desc="",
                text=[
                    "Fonte: Qobuz | Cover: 10 KiB (Req: org, Org: YES)"
                    " | Minha nota pessoal"
                ],
            )
        )
        audio.save(origem)
        capa = tmp_path / "capa.jpg"
        capa.write_bytes(
            b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
            b"\xff\xdb\x00C\x00" + bytes(64) + b"\xff\xd9"
        )
        assert metadata.replace_cover_only(
            origem,
            str(capa),
            cover_source="Apple/iTunes",
            settings=QobuzDLSettings(),
        )
        texto = id3.ID3(origem).getall("COMM")[0].text[0]
        assert "Minha nota pessoal" in texto
        assert "Cover:" not in texto

    def test_cabecalho_legado_sem_rotulos_continua_separado(self):
        from qobuz_dl.auxiliares import inspect_data

        legado = "Qobuz | 24b/96kHz | Estéreo | Trk ID: 1"
        antes = inspect_data.destrinchar_comentario(legado)
        normalizado = comentario.forcar_ordem_canonica_comentario(legado)
        depois = inspect_data.destrinchar_comentario(normalizado)
        assert ("Fonte", "Qobuz") in antes and ("Fonte", "Qobuz") in depois
        # Na forma regravada os canais moram no valor da Qualidade
        # (02), como no COMMENT moderno -- nunca como nota (08).
        assert ("Qualidade", "24b/96kHz / Estéreo") in depois
        assert ("Trk ID", "1") in depois
        assert not any(rotulo == "Nota" for rotulo, _valor in depois)
        assert comentario.forcar_ordem_canonica_comentario(normalizado) == normalizado

    def test_link_legado_anterior_vence_canonico_posterior(self):
        urls = link_tags.urls_do_comentario(
            "Track Qobuz: https://open.qobuz.com/track/1\n"
            "Faixa Qobuz: https://open.qobuz.com/track/2"
        )
        assert urls["QOBUZ_APP_TRACK_URL"].endswith("/track/1")

    def test_cabecalho_legado_como_nota_apos_campos_modernos_fica(self):
        antigo = (
            "Fonte: Qobuz\n"
            "Qualidade: FLAC 24-bit / 192 kHz / Estéreo\n"
            "Tidal | 16b/44.1kHz | Estéreo"
        )
        novo = comentario.forcar_ordem_canonica_comentario(antigo)
        assert novo == antigo

    def test_link_legado_com_nota_em_outra_linha(self):
        antigo = (
            "Qobuz | 24b/96kHz | Estéreo"
            " | Faixa Qobuz: https://open.qobuz.com/track/1\n"
            "Minha nota"
        )
        urls = link_tags.urls_do_comentario(antigo)
        assert urls["QOBUZ_APP_TRACK_URL"].endswith("/track/1")
        novo = comentario.forcar_ordem_canonica_comentario(antigo)
        assert "Fonte: Qobuz" in novo
        assert "Qualidade: 24b/96kHz / Estéreo" in novo
        assert "Faixa Qobuz: https://open.qobuz.com/track/1" in novo
        assert novo.endswith("Minha nota")

    def test_link_canonico_sem_espaco_apos_dois_pontos(self):
        urls = link_tags.urls_do_comentario(
            "Faixa Qobuz:https://open.qobuz.com/track/1"
        )
        assert urls["QOBUZ_APP_TRACK_URL"].endswith("/track/1")

    def test_nota_com_pipe_e_rotulo_tecnico_nao_e_partida(self):
        antigo = "Tipo: Álbum\nFavorita da coletânea | Tipo: trilha sonora"
        assert comentario.forcar_ordem_canonica_comentario(antigo) == antigo

    def test_link_legado_com_tabulacoes_e_nota_em_outra_linha(self):
        antigo = "Qobuz\t|\tFaixa Qobuz: https://open.qobuz.com/track/1\nMinha nota"
        urls = link_tags.urls_do_comentario(antigo)
        assert urls["QOBUZ_APP_TRACK_URL"].endswith("/track/1")
        cabecalho = "Qobuz\t|\t24b/96kHz\t|\tEstéreo\t|\tTrk ID: 1"
        novo = comentario.forcar_ordem_canonica_comentario(cabecalho)
        assert "Fonte: Qobuz" in novo
        assert "Qualidade: 24b/96kHz / Estéreo" in novo

    def test_nota_com_servico_e_pipe_apos_campo_moderno_fica(self):
        antigo = "Tipo: Álbum\nQobuz\t|\tTipo: trilha sonora"
        assert comentario.forcar_ordem_canonica_comentario(antigo) == antigo

    def test_link_legado_apos_outro_campo_continua_link(self):
        antigo = "Tipo: Álbum\nQobuz | Faixa Qobuz: https://open.qobuz.com/track/1"
        urls = link_tags.urls_do_comentario(antigo)
        assert urls["QOBUZ_APP_TRACK_URL"].endswith("/track/1")
        novo = comentario.forcar_ordem_canonica_comentario(antigo)
        assert "Faixa Qobuz: https://open.qobuz.com/track/1" in novo

    def test_nota_com_link_comentado_sobrevive_a_normalizacao(self):
        antigo = (
            "Faixa Qobuz: https://open.qobuz.com/track/1\n"
            "Qobuz | Faixa Qobuz: https://open.qobuz.com/track/2"
            " (ouvir depois)"
        )
        assert comentario.forcar_ordem_canonica_comentario(antigo) == antigo

    def test_cabecalho_legado_com_campo_vazio_entre_barras(self):
        novo = comentario.forcar_ordem_canonica_comentario(
            "Qobuz |  | 24b/96kHz | Estéreo | Trk ID: 1"
        )
        assert "Fonte: Qobuz" in novo
        assert "Qualidade: 24b/96kHz / Estéreo" in novo
        assert "Trk ID: 1" in novo

    def test_nota_apos_letra_sem_espaco_sobrevive_a_troca(self):
        novo = comentario.mesclar_comentario(
            "Letra:Qobuz (sync) | Minha nota", {"letra": "Qobuz (plain)"}
        )
        assert novo == "Letra: Qobuz (plain)\nMinha nota"
