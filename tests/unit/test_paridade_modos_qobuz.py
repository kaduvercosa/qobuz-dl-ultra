"""Paridade de modos com o tidal: --concurrency, completion e retroativos.

Furo 6 da verificação de modos: `--concurrency` como alias de
`--max-workers` (download, fila, tags e lyrics) e `completion` exigindo o
shell, igual ao tidal. Bônus (furo inverso): `tags --offline/--limit` e
`lyrics --force/--limit`, espelhando o tidal.
"""

import asyncio
from types import SimpleNamespace

import pytest

from qobuz_dl import cli, commands, retro_tagger, retro_tags

pytestmark = pytest.mark.unit


def _parse(*argv):
    return commands.qobuz_dl_args().parse_args(list(argv))


class TestConcurrency:
    @pytest.mark.parametrize(
        "argv",
        [
            ("dl", "--concurrency", "5", "https://play.qobuz.com/album/x"),
            ("search", "--concurrency", "5"),
            ("tags", "--concurrency", "2", "/musica"),
            ("lyrics", "--concurrency", "2", "/musica"),
            ("fila", "baixar", "--concurrency", "4"),
        ],
    )
    def test_alias_de_max_workers(self, argv):
        assert _parse(*argv).max_workers == int(argv[argv.index("--concurrency") + 1])

    def test_max_workers_continua_valendo(self):
        assert _parse("tags", "--max-workers", "2", "/musica").max_workers == 2


class TestCompletion:
    def test_sem_shell_e_erro_como_no_tidal(self):
        with pytest.raises(SystemExit):
            _parse("completion")

    @pytest.mark.parametrize("shell", ["bash", "zsh", "fish"])
    def test_com_shell(self, shell):
        assert _parse("completion", shell).shell == shell


class TestParserRetroativos:
    def test_tags_offline_e_limit(self):
        args = _parse("tags", "--offline", "--limit", "7", "/musica")
        assert args.offline is True
        assert args.limit == 7

    def test_tags_padrao_sem_offline_nem_limit(self):
        args = _parse("tags", "/musica")
        assert args.offline is False
        assert args.limit is None

    def test_lyrics_force_e_limit(self):
        args = _parse("lyrics", "--force", "--limit", "3", "/musica")
        assert args.force is True
        assert args.limit == 3

    def test_lyrics_padrao_sem_force_nem_limit(self):
        args = _parse("lyrics", "/musica")
        assert args.force is False
        assert args.limit is None

    def test_tags_offline_dispensa_assistente(self):
        assert cli._dispensa_assistente(["tags", "--offline", "/musica"]) is True
        assert cli._dispensa_assistente(["tags", "/musica"]) is False


def _settings(**kw):
    base = {"max_workers": 1, "multi_value_tags": False, "no_link_tags": False}
    base.update(kw)
    return SimpleNamespace(**base)


class TestTagsOffline:
    def test_normaliza_local_sem_cliente_nem_rede(self, tmp_path, monkeypatch):
        pasta = tmp_path / "album"
        pasta.mkdir()
        arquivo = pasta / "01.flac"
        arquivo.write_bytes(b"flac-falso")
        gravados = {}

        monkeypatch.setattr(retro_tags, "find_audio_files", lambda _p: [str(arquivo)])

        def _ler_tags(path, vocabulario):
            return {
                "TITLE": ["Song"],
                "ARTIST": ["A, B"],
                "TRACKNUMBER": ["1/10"],
                "COMMENT": ["Faixa Qobuz: https://open.qobuz.com/track/123"],
            }

        def _gravar_tags(path, tags, capa=None, opcoes=None, vocabulario=None):
            gravados.update(tags)
            gravados["_capa"] = capa

        import ultra_core.tags as tags_nucleo

        monkeypatch.setattr(tags_nucleo, "ler_tags", _ler_tags)
        monkeypatch.setattr(tags_nucleo, "gravar_tags", _gravar_tags)
        monkeypatch.setattr(
            retro_tags,
            "snapshot_tags",
            lambda _p: {"text": {"TITLE": ["Song"]}, "art": []},
        )

        stats = asyncio.run(
            retro_tags.retag_directory(str(pasta), None, _settings(), offline=True)
        )
        assert stats["updated"] + stats["unchanged"] == 1
        assert stats["errors"] == 0
        assert gravados["TITLE"] == "Song" or gravados["TITLE"] == ["Song"]
        # Sem --multi-tags: texto único, como no download e no tidal.
        assert gravados["ARTIST"] in ("A, B", ["A, B"])
        assert gravados["_capa"] is None

    def test_limit_corta_a_lista(self, tmp_path, monkeypatch):
        pasta = tmp_path / "album"
        pasta.mkdir()
        arquivos = []
        for i in range(3):
            f = pasta / f"0{i}.flac"
            f.write_bytes(b"x")
            arquivos.append(str(f))
        monkeypatch.setattr(retro_tags, "find_audio_files", lambda _p: arquivos)
        vistos = []

        async def _offline_um(*args, **kwargs):
            vistos.append(args[0] if args else kwargs.get("file_path"))
            return {"changed": False}

        monkeypatch.setattr(retro_tags, "_normalizar_offline", _offline_um)
        stats = asyncio.run(
            retro_tags.retag_directory(
                str(pasta), None, _settings(), offline=True, limit=2
            )
        )
        assert len(vistos) == 2
        assert stats["total"] == 3


class TestLyricsLimitForce:
    def _rodar(self, tmp_path, monkeypatch, **kw):
        pasta = tmp_path / "album"
        pasta.mkdir()
        arquivos = []
        for i in range(3):
            f = pasta / f"0{i}.flac"
            f.write_bytes(b"x")
            arquivos.append(str(f))
        monkeypatch.setattr(retro_tagger, "_collect_audio_files", lambda _p: arquivos)
        vistos = []

        class _Engine:
            def __init__(self, *a, **k):
                pass

            def close(self):
                pass

        monkeypatch.setattr(retro_tagger, "LyricsEngine", _Engine)
        monkeypatch.setattr(
            retro_tagger,
            "_read_basic_tags",
            lambda p, ext: ("Song", "Art", "Alb"),
        )
        monkeypatch.setattr(retro_tagger, "_lyrics_lookup_hints", lambda p: {})
        monkeypatch.setattr(
            retro_tagger,
            "inspect_existing_lyrics",
            lambda p, *_a: {
                "has_lyrics": True,
                "is_synced": True,
                "is_bilingual": False,
                "language": "pt",
                "source": "Qobuz",
                "content": "[00:01.00]ola",
            },
        )
        monkeypatch.setattr(retro_tagger, "extract_track_id", lambda p: "123")

        async def _fetch(client, track_id, language=None):
            vistos.append(track_id)
            return {
                "original": {
                    "lang": "pt",
                    "lines": [{"start": 1000, "text": "ola"}],
                }
            }

        monkeypatch.setattr(retro_tagger, "fetch_qobuz_lyrics_raw", _fetch)
        settings = SimpleNamespace(
            lyrics_translation_lang="pt",
            lrc_files=True,
            embed_lyrics=True,
            max_workers=1,
            lyrics_providers=(),
        )
        stats = asyncio.run(
            retro_tagger.process_retroactive_lyrics_async(
                str(pasta),
                client=object(),
                genius_token=None,
                settings=settings,
                **kw,
            )
        )
        return stats, vistos

    def test_limit_corta_a_lista(self, tmp_path, monkeypatch):
        stats, _vistos = self._rodar(tmp_path, monkeypatch, limit=2)
        assert stats["total"] == 2

    def test_sem_force_nao_consulta_quem_ja_tem_letra_pt(self, tmp_path, monkeypatch):
        _stats, vistos = self._rodar(tmp_path, monkeypatch)
        assert vistos == []

    def test_force_consulta_e_substitui(self, tmp_path, monkeypatch):
        _stats, vistos = self._rodar(tmp_path, monkeypatch, force=True)
        assert len(vistos) == 3
