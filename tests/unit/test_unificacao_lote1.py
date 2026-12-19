"""Lote 1 da unificação qobuz × tidal (pontuais do qobuz)."""

import pytest
from qobuz_dl.commands import qobuz_dl_args
from qobuz_dl.metadata import ID3_LEGEND, _mime_da_capa
from qobuz_dl.settings import QobuzDLSettings
from qobuz_dl.utils import clean_filename

from qobuz_dl import __version__


def test_version_e_alias_search_e_delay_float(capsys):
    with pytest.raises(SystemExit) as exc:
        qobuz_dl_args().parse_args(["--version"])
    assert exc.value.code == 0
    assert __version__ in capsys.readouterr().out
    args = qobuz_dl_args().parse_args(["search"])
    assert args.command == "search"
    args = qobuz_dl_args().parse_args(
        ["dl", "https://open.qobuz.com/album/1", "--delay", "0.5"]
    )
    assert args.delay == 0.5


def test_defaults_canonicos_do_assistente():
    s = QobuzDLSettings()
    assert (s.default_quality, s.default_limit, s.max_workers) == (27, 500, 3)
    assert s.cover_og_quality is True


def test_id3_legend_e_mime_e_reservados():
    for chave in (
        "artistsort",
        "albumartistsort",
        "compilation",
        "explicit",
        "rating",
        "cover_source",
        "replaygain_album_gain",
    ):
        assert chave in ID3_LEGEND
    assert _mime_da_capa(b"\x89PNG\r\n") == "image/png"
    assert _mime_da_capa(b"\xff\xd8\xff") == "image/jpeg"
    assert clean_filename("CON") == "_CON"
    assert clean_filename("con.txt") == "_con.txt"
    assert clean_filename("Console") == "Console"
