"""Uma correção de qualidade não pode apagar outra faixa concorrente."""

from concurrent.futures import ThreadPoolExecutor

from qobuz_dl.downloads.downloader import _renomear_sem_sobrescrever


def test_duas_faixas_convergentes_reservam_o_nome_sem_perda(tmp_path):
    origem_a = tmp_path / "faixa-a.tmp"
    origem_b = tmp_path / "faixa-b.tmp"
    destino = tmp_path / "Intro [CD].flac"
    origem_a.write_bytes(b"audio-a")
    origem_b.write_bytes(b"audio-b")

    with ThreadPoolExecutor(max_workers=2) as pool:
        resultados = list(
            pool.map(
                lambda origem: _renomear_sem_sobrescrever(str(origem), str(destino)),
                (origem_a, origem_b),
            )
        )

    assert sorted(resultados) == [False, True]
    assert destino.read_bytes() in {b"audio-a", b"audio-b"}
    assert sum(origem.exists() for origem in (origem_a, origem_b)) == 1


def test_destino_existente_fica_intacto(tmp_path):
    origem = tmp_path / "faixa.tmp"
    destino = tmp_path / "Intro [CD].flac"
    origem.write_bytes(b"novo")
    destino.write_bytes(b"original")

    assert not _renomear_sem_sobrescrever(str(origem), str(destino))
    assert origem.read_bytes() == b"novo"
    assert destino.read_bytes() == b"original"
