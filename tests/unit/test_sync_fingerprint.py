"""Testa qobuz_dl/sync.py::_compute_fingerprint -- o sistema de 3 níveis
de identificação de faixa duplicada (MD5 nativo do FLAC > ID universal >
metadados normalizados).

Um parse só: a fingerprint sai da sessão local da ponte
(`SessaoArquivo`), que devolve tags + duração + MD5 do mesmo objeto --
e de quebra a identidade (ISRC/título/artista/duração) para o
`duplicates --por-isrc` não reler a pasta. Os dublês trocam a sessão
por uma leitura pronta, sem abrir arquivo de áudio de verdade.
"""

from types import SimpleNamespace

from qobuz_dl import sync
from qobuz_dl.sync import _compute_fingerprint


def _sessao_falsa(tags=None, duracao=200, md5=0, formato="flac"):
    """Fábrica de sessão falsa com a leitura pedida."""
    leitura = SimpleNamespace(
        tags={chave.upper(): valores for chave, valores in (tags or {}).items()},
        duracao_s=float(duracao),
        formato=formato,
    )

    class _Sessao:
        def __init__(self, caminho, vocabulario=None, preferir_local=False):
            self.audio_completo = SimpleNamespace(
                info=SimpleNamespace(md5_signature=md5)
            )

        def leitura(self):
            return leitura

    return _Sessao


# --------------------------------------------------------------------
# Caminho FLAC
# --------------------------------------------------------------------
class TestFingerprintFlac:
    def test_md5_nativo_tem_prioridade_maxima(self, monkeypatch):
        monkeypatch.setattr(
            sync,
            "SessaoArquivo",
            _sessao_falsa(
                tags={"QOBUZTRACKID": ["deveria-ser-ignorado"]},
                duracao=180,
                md5=123456789,
            ),
        )
        duration, fp, _identidade = _compute_fingerprint("faixa.flac")
        assert duration == 180
        assert fp == "flac_audio_md5:123456789"

    def test_sem_md5_usa_qobuz_track_id(self, monkeypatch):
        monkeypatch.setattr(
            sync,
            "SessaoArquivo",
            _sessao_falsa(tags={"QOBUZTRACKID": ["abc123"]}, duracao=200),
        )
        duration, fp, _identidade = _compute_fingerprint("faixa.flac")
        assert duration == 200
        assert fp == "qobuz_id:abc123"

    def test_sem_md5_e_sem_qobuz_id_usa_isrc(self, monkeypatch):
        monkeypatch.setattr(
            sync,
            "SessaoArquivo",
            _sessao_falsa(tags={"ISRC": ["GBAYE0000001"]}, duracao=210),
        )
        duration, fp, identidade = _compute_fingerprint("faixa.flac")
        assert identidade[0] == "GBAYE0000001"
        assert duration == 210
        assert fp == "isrc:GBAYE0000001"

    def test_case_do_nome_da_extensao_nao_importa(self, monkeypatch):
        monkeypatch.setattr(sync, "SessaoArquivo", _sessao_falsa(md5=999))
        duration, fp, _identidade = _compute_fingerprint("Faixa.FLAC")
        assert fp == "flac_audio_md5:999"

    def test_flac_sem_nenhum_id_cai_pro_fallback_de_metadados(self, monkeypatch):
        # Sem MD5/ID/ISRC: assinatura pelos metadados do mesmo parse.
        monkeypatch.setattr(
            sync,
            "SessaoArquivo",
            _sessao_falsa(
                tags={"TITLE": ["Faixa"], "ARTIST": ["Artista"], "ALBUM": ["Álbum"]},
                duracao=150,
            ),
        )
        duration, fp, _identidade = _compute_fingerprint("faixa.flac")
        assert duration == 150
        assert fp.startswith("meta_hash:")


# --------------------------------------------------------------------
# Caminho MP3
# --------------------------------------------------------------------
class TestFingerprintMp3:
    def test_txxx_qobuz_track_id_tem_prioridade(self, monkeypatch):
        monkeypatch.setattr(
            sync,
            "SessaoArquivo",
            _sessao_falsa(
                tags={"QOBUZTRACKID": ["xyz789"]}, duracao=200, formato="mp3"
            ),
        )
        duration, fp, _identidade = _compute_fingerprint("faixa.mp3")
        assert fp == "qobuz_id:xyz789"
        # Duração real do mesmo parse (antes o caminho MP3 devolvia 0).
        assert duration == 200

    def test_sem_txxx_usa_tsrc_isrc(self, monkeypatch):
        monkeypatch.setattr(
            sync,
            "SessaoArquivo",
            _sessao_falsa(tags={"ISRC": ["USRC12345678"]}, formato="mp3"),
        )
        duration, fp, _identidade = _compute_fingerprint("faixa.mp3")
        assert fp == "isrc:USRC12345678"

    def test_mp3_sem_nenhum_id_cai_pro_fallback_de_metadados(self, monkeypatch):
        monkeypatch.setattr(
            sync,
            "SessaoArquivo",
            _sessao_falsa(
                tags={"TITLE": ["Faixa MP3"], "ARTIST": ["Artista"]},
                duracao=90,
                formato="mp3",
            ),
        )
        duration, fp, _identidade = _compute_fingerprint("faixa.mp3")
        assert duration == 90
        assert fp.startswith("meta_hash:")

    def test_mp3_sem_tags_nao_ganha_assinatura_so_pela_duracao(self, monkeypatch):
        # MP3 válido sem ID3: tags vazias + duração agruparia qualquer
        # faixa da mesma duração como duplicata.
        monkeypatch.setattr(
            sync, "SessaoArquivo", _sessao_falsa(tags={}, duracao=180, formato="mp3")
        )
        duration, fp, _identidade = _compute_fingerprint("faixa.mp3")
        assert duration == 180
        assert fp is None

    def test_so_titulo_ou_so_artista_tambem_nao_assina(self, monkeypatch):
        for tags in ({"TITLE": ["Intro"]}, {"ARTIST": ["Artista"]}):
            monkeypatch.setattr(
                sync,
                "SessaoArquivo",
                _sessao_falsa(tags=tags, duracao=180, formato="mp3"),
            )
            assert _compute_fingerprint("faixa.mp3")[1] is None


# --------------------------------------------------------------------
# Fallback genérico (extensão que não é .flac nem .mp3, ex.: .m4a)
# --------------------------------------------------------------------
class TestFingerprintFallbackGenerico:
    def test_metadados_normalizados_compoem_o_meta_hash(self, monkeypatch):
        monkeypatch.setattr(
            sync,
            "SessaoArquivo",
            _sessao_falsa(
                tags={
                    "ARTIST": ["Café Tacvba"],
                    "ALBUM": ["Re"],
                    "TITLE": ["Ojalá que Llueva Café"],
                },
                duracao=240,
                formato="m4a",
            ),
        )
        duration, fp, _identidade = _compute_fingerprint("faixa.m4a")
        assert duration == 240
        # Acentos removidos (NFKD -> ASCII) e tudo em minúsculo -- é isso
        # que faz duas faixas com acentuação digitada diferente (ou
        # ausente) baterem como a MESMA fingerprint.
        assert fp == "meta_hash:cafe tacvba|re|ojala que llueva cafe|240"

    def test_tags_ausentes_nao_assinam_sem_lancar(self, monkeypatch):
        monkeypatch.setattr(
            sync, "SessaoArquivo", _sessao_falsa(tags={}, duracao=30, formato="m4a")
        )
        duration, fp, _identidade = _compute_fingerprint("faixa.m4a")
        assert duration == 30
        assert fp is None

    def test_formato_fora_da_ponte_devolve_none(self):
        # .xyz não é formato da ponte: sem fingerprint, sem lançar.
        duration, fp, identidade = _compute_fingerprint("arquivo-corrompido.xyz")
        assert (duration, fp, identidade) == (None, None, None)


# --------------------------------------------------------------------
# Falhas inesperadas
# --------------------------------------------------------------------
class TestFingerprintErros:
    def test_excecao_qualquer_e_capturada_devolve_none_none(self, monkeypatch):
        def _explode(path):
            raise OSError("arquivo ilegível")

        monkeypatch.setattr(sync, "SessaoArquivo", _explode)
        duration, fp, identidade = _compute_fingerprint("faixa-corrompida.flac")
        assert (duration, fp, identidade) == (None, None, None)

    def test_erro_na_leitura_tambem_e_capturado(self, monkeypatch):
        class _SessaoQuebra:
            def __init__(self, *args, **kwargs):
                pass

            def leitura(self):
                raise RuntimeError("boom")

        monkeypatch.setattr(sync, "SessaoArquivo", _SessaoQuebra)
        duration, fp, identidade = _compute_fingerprint("faixa.m4a")
        assert (duration, fp, identidade) == (None, None, None)
