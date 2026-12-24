"""Testa qobuz_dl/commands.py -- a montagem inteira do argparse (821 linhas,
zero teste até agora). Foco: cada subcomando registra os defaults/flags
certos, aliases funcionam, e a distribuição de `add_common_arg`/
`add_output_args` entre subparsers está correta (é fácil esquecer de
adicionar um subcomando novo numa dessas listas e ele silenciosamente não
ganhar as flags esperadas).
"""

import io

import pytest

from qobuz_dl.commands import (
    ColoredArgumentParser,
    CustomHelpFormatter,
    _default_download_folder,
    qobuz_dl_args,
)


# --------------------------------------------------------------------
# _default_download_folder
# --------------------------------------------------------------------
class TestDefaultDownloadFolder:
    def test_sem_variavel_de_ambiente_usa_pasta_relativa(self, monkeypatch):
        monkeypatch.delenv("QOBUZ_DL_IOS_HOME", raising=False)
        assert _default_download_folder() == "QobuzDownloads"

    def test_com_variavel_ios_junta_o_caminho(self, monkeypatch):
        monkeypatch.setenv("QOBUZ_DL_IOS_HOME", "/private/var/mobile/App")
        resultado = _default_download_folder()
        assert resultado.endswith("QobuzDownloads")
        assert "/private/var/mobile/App" in resultado


# --------------------------------------------------------------------
# CustomHelpFormatter
# --------------------------------------------------------------------
class TestCustomHelpFormatter:
    def test_usa_a_largura_do_terminal_quando_disponivel(self, monkeypatch):
        from qobuz_dl import ui

        # A largura vem de `ui.raw_width` (a mesma do resto do programa).
        monkeypatch.setattr(ui, "raw_width", lambda fallback=(100, 24): 120)
        formatter = CustomHelpFormatter(prog="qobuz-dl")
        assert formatter._width == 120

    def test_pede_o_fallback_100_colunas_ao_ui(self, monkeypatch):
        from qobuz_dl import ui

        pedidos = []

        def _largura(fallback=(80, 24)):
            pedidos.append(fallback)
            return fallback[0]

        monkeypatch.setattr(ui, "raw_width", _largura)
        formatter = CustomHelpFormatter(prog="qobuz-dl")
        assert pedidos == [(100, 24)]
        assert formatter._width == 100

    def test_cai_pro_fallback_100_se_a_largura_falhar(self, monkeypatch):
        from qobuz_dl import ui

        def _explode(*args, **kwargs):
            raise OSError("sem terminal")

        monkeypatch.setattr(ui, "raw_width", _explode)
        formatter = CustomHelpFormatter(prog="qobuz-dl")
        assert formatter._width == 100


# --------------------------------------------------------------------
# qobuz_dl_args -- montagem completa do parser
# --------------------------------------------------------------------
@pytest.fixture
def parser():
    return qobuz_dl_args(
        default_quality=6, default_limit=20, default_folder="MinhaMusica"
    )


class TestParserPrincipal:
    def test_todos_os_subcomandos_esperados_existem(self, parser):
        args = parser.parse_args(["dl", "URL"])
        assert args.command == "dl"

        # Argumentos mínimos que cada subcomando aceita sem lançar
        # SystemExit por "invalid choice" ou argumento obrigatório
        # faltando -- confirma que o subcomando de fato foi registrado.
        minimos = {
            "interactive": [],
            "lucky": ["termo de busca"],
            "import-playlist": ["/caminho/playlist.m3u"],
            "lyrics": [],
            "tags": [],
            "organize": [],
            "sync-playlist": ["https://play.qobuz.com/playlist/12345"],
            "stats": [],
            "inspect": [],
            "retry": [],
            "auth": [],
            "user": [],
            "tidal-login": [],
            "tidal-logout": [],
        }
        for comando, args_extra in minimos.items():
            resultado = parser.parse_args([comando, *args_extra])
            assert resultado.command == comando, f"subcomando '{comando}' não registrou"

        export = parser.parse_args(
            [
                "export-playlist",
                "https://play.qobuz.com/playlist/12345",
                "--output",
                "mix.json",
            ]
        )
        assert export.command == "export-playlist"
        assert export.output == "mix.json"
        assert export.force is False
        assert (
            parser.parse_args(
                [
                    "export-playlist",
                    "https://play.qobuz.com/playlist/12345",
                    "-o",
                    "mix.json",
                    "--force",
                ]
            ).force
            is True
        )

    def test_import_playlist_aceita_previa_dry_run(self, parser):
        args = parser.parse_args(["import-playlist", "--dry-run", "lista.csv"])
        assert args.dry_run is True
        assert args.SOURCE == "lista.csv"

    def test_retry_aceita_pasta_opcional(self, parser):
        # Sem argumento: DIR None (fila se houver falho; senão sentinela
        # na pasta do config, resolvida no cli).
        assert parser.parse_args(["retry"]).DIR is None
        assert parser.parse_args(["retry", "/musica"]).DIR == "/musica"
        assert parser.parse_args(["retry", "2", "--simular"]).DIR == "2"
        assert parser.parse_args(["retry", "--atalho"]).atalho is True

    def test_inspect_auditar(self, parser):
        assert parser.parse_args(["inspect", "/musica"]).auditar is False
        assert parser.parse_args(["inspect", "/musica", "--auditar"]).auditar is True

    def test_tags_multi_tags_e_no_multi_tags(self, parser):
        sem_flag = parser.parse_args(["tags"])
        assert not hasattr(sem_flag, "multi_value_tags")  # cai no config.ini
        assert sem_flag.no_multi_tags is False

        ligado = parser.parse_args(["tags", "--multi-tags", "/musicas"])
        assert ligado.multi_value_tags is True
        assert ligado.DIR == "/musicas"

        desligado = parser.parse_args(["tags", "--no-multi-tags"])
        assert desligado.no_multi_tags is True

        with pytest.raises(SystemExit):  # as duas juntas se contradizem
            parser.parse_args(["tags", "--multi-tags", "--no-multi-tags"])

    def test_tags_covers_only(self, parser):
        assert parser.parse_args(["tags"]).covers_only is False
        so_capas = parser.parse_args(["tags", "--covers-only", "/musicas"])
        assert so_capas.covers_only is True
        assert so_capas.DIR == "/musicas"

    def test_tags_so_tags_e_ambos(self, parser):
        padrao = parser.parse_args(["tags"])
        assert (padrao.tags_only, padrao.covers_only, padrao.both) == (
            False,
            False,
            False,
        )
        so_tags = parser.parse_args(["tags", "--tags-only", "/musicas"])
        assert so_tags.tags_only is True and so_tags.covers_only is False
        assert so_tags.DIR == "/musicas"
        assert parser.parse_args(["tags", "--both"]).both is True

    def test_tags_modos_de_alteracao_sao_excludentes(self, parser):
        for combinacao in (
            ["--tags-only", "--covers-only"],
            ["--tags-only", "--both"],
            ["--covers-only", "--both"],
        ):
            with pytest.raises(SystemExit):
                parser.parse_args(["tags", *combinacao])

    def test_tags_dry_run_e_desfazer(self, parser):
        padrao = parser.parse_args(["tags"])
        assert padrao.dry_run is False and padrao.no_undo is False
        assert padrao.undo is None and padrao.undo_list is False
        assert padrao.undo_force is False

        simulado = parser.parse_args(["tags", "--dry-run", "/musicas"])
        assert simulado.dry_run is True and simulado.DIR == "/musicas"
        assert parser.parse_args(["tags", "--no-undo"]).no_undo is True

    def test_tags_calcular_replaygain_e_opcional(self, parser):
        assert parser.parse_args(["tags"]).calcular_replaygain is False
        opcoes = parser.parse_args(
            ["tags", "--offline", "--calcular-replaygain", "--dry-run"]
        )
        assert opcoes.offline is True
        assert opcoes.calcular_replaygain is True
        assert opcoes.dry_run is True

    def test_flags_de_tags_de_musica_classica_e_releasetype(self, parser):
        flags = [
            "no_conductor_tag",
            "no_ensemble_tag",
            "no_work_tag",
            "no_credits_tag",
            "no_release_type_tag",
            "no_link_tags",
        ]
        padrao = parser.parse_args(["dl", "https://play.qobuz.com/album/1"])
        assert all(getattr(padrao, f) is False for f in flags)

        args = ["dl", "https://play.qobuz.com/album/1"] + [
            "--" + f.replace("_", "-") for f in flags
        ]
        ligadas = parser.parse_args(args)
        assert all(getattr(ligadas, f) is True for f in flags)

    def test_lyrics_refazer_pausas(self, parser):
        assert parser.parse_args(["lyrics"]).refazer_pausas is False
        refeito = parser.parse_args(["lyrics", "--refazer-pausas", "--dry-run", "/m"])
        assert refeito.refazer_pausas is True
        assert refeito.dry_run is True and refeito.DIR == "/m"

    def test_tags_undo_com_e_sem_id(self, parser):
        assert parser.parse_args(["tags", "--undo"]).undo == "last"
        com_id = parser.parse_args(["tags", "--undo", "20261013_190000"])
        assert com_id.undo == "20261013_190000"
        assert parser.parse_args(["tags", "--undo-list"]).undo_list is True
        forcado = parser.parse_args(["tags", "--undo", "--undo-force", "--dry-run"])
        assert forcado.undo == "last" and forcado.undo_force and forcado.dry_run

    def test_tags_undo_e_undo_list_sao_excludentes(self, parser):
        with pytest.raises(SystemExit):
            parser.parse_args(["tags", "--undo", "--undo-list"])

    def test_organize_dry_run_formatos_e_undo(self, parser):
        padrao = parser.parse_args(["organize"])
        assert padrao.DIR is None
        assert padrao.dry_run is False
        assert padrao.show_files is False
        assert padrao.undo is None and padrao.undo_list is False
        assert padrao.include_playlists is False and padrao.no_undo is False

        simulado = parser.parse_args(
            [
                "organize",
                "--dry-run",
                "-ff",
                "{album_artist}/{album_title}",
                "-tf",
                "{track_number} - {track_title}",
                "/music",
            ]
        )
        assert simulado.dry_run is True and simulado.DIR == "/music"
        assert simulado.folder_format == "{album_artist}/{album_title}"
        assert simulado.track_format == "{track_number} - {track_title}"
        assert parser.parse_args(["organize", "--dry-run", "--show-files"]).show_files
        assert parser.parse_args(["rename", "--undo"]).undo == "last"
        assert (
            parser.parse_args(["organize", "--undo", "20261028_211500"]).undo
            == "20261028_211500"
        )
        assert parser.parse_args(["organize", "--undo-list"]).undo_list is True
        with pytest.raises(SystemExit):
            parser.parse_args(["organize", "--undo", "--undo-list"])

    def test_organize_help_explica_previa_backup_e_playlists(self, parser, capsys):
        with pytest.raises(SystemExit) as raised:
            parser.parse_args(["organize", "--help"])

        assert raised.value.code == 0
        output = " ".join(capsys.readouterr().out.replace("│", " ").split())
        assert "--show-files" in output
        assert "--include-playlists" in output
        assert "cópia independente" in output
        assert "não é backup dos arquivos" in output
        assert "Destinos já existentes não são sobrescritos" in output

    def test_flags_de_nivel_superior_existem(self, parser):
        args = parser.parse_args(["--reset", "dl", "URL"])
        assert args.reset is True
        assert args.purge is False

    def test_opcoes_com_default_no_config_nao_sobrescrevem_config_ini(self, parser):
        """Arte salva e prefixo de disco precisam chegar como None sem flag.

        Se o argparse preencher esses campos com ``org``/``CD``, a camada de
        settings nunca consegue enxergar os valores personalizados do INI.
        """
        args = parser.parse_args(["dl", "URL"])

        assert args.saved_art_size is None
        assert args.multiple_disc_prefix is None

    def test_sync_db_aceita_valor_opcional_com_default_const(self, parser):
        # NOTA: --sync-db (nargs="?") consome avidamente o próximo token
        # como valor se ele não começar com "-" -- por isso o teste usa
        # a flag SOZINHA, sem um subcomando logo depois. Combinar os dois
        # (`--sync-db dl URL`) faz `--sync-db` engolir "dl" como se fosse
        # o path, sobrando "URL" pra tentar virar subcomando -> SystemExit.
        # É comportamento real do argparse pra nargs="?", não um bug.
        args = parser.parse_args(["--sync-db"])
        assert args.sync_db == "DEFAULT"

        args = parser.parse_args(["--sync-db", "/caminho/custom"])
        assert args.sync_db == "/caminho/custom"

    def test_sem_nenhum_comando_nao_lanca_e_command_fica_none(self, parser):
        args = parser.parse_args([])
        assert args.command is None


class TestAliasesDeSubcomando:
    @pytest.mark.parametrize("alias", ["interactive", "i", "fun"])
    def test_aliases_do_interactive(self, parser, alias):
        args = parser.parse_args([alias])
        assert args.command == alias

    @pytest.mark.parametrize("alias", ["auth", "login"])
    def test_aliases_do_auth(self, parser, alias):
        args = parser.parse_args([alias])
        assert args.command == alias

    @pytest.mark.parametrize("alias", ["user", "account", "profile", "me", "info"])
    def test_aliases_do_user(self, parser, alias):
        args = parser.parse_args([alias])
        assert args.command == alias


class TestSubcomandoDl:
    def test_source_e_obrigatorio(self, parser):
        with pytest.raises(SystemExit):
            parser.parse_args(["dl"])

    def test_aceita_multiplas_urls(self, parser):
        args = parser.parse_args(["dl", "URL1", "URL2", "URL3"])
        assert args.SOURCE == ["URL1", "URL2", "URL3"]

    def test_defaults_das_flags_booleanas(self, parser):
        args = parser.parse_args(["dl", "URL"])
        assert args.dry_run is False
        assert args.tag_only is False
        assert args.musicbrainz is False
        assert args.blacklist is None
        assert args.since is None
        assert args.before is None

    def test_flags_booleanas_ligam_com_store_true(self, parser):
        args = parser.parse_args(["dl", "URL", "--dry-run", "--musicbrainz"])
        assert args.dry_run is True
        assert args.musicbrainz is True
        assert args.tag_only is False  # as outras continuam desligadas


class TestSubcomandoStats:
    def test_default_artistas_e_false(self, parser):
        args = parser.parse_args(["stats"])
        assert args.artistas is False

    def test_flag_artistas_liga(self, parser):
        args = parser.parse_args(["stats", "--artistas"])
        assert args.artistas is True


class TestSubcomandoInspect:
    def test_caminho_default_e_none(self, parser):
        # Regressão documentada no próprio commands.py: caminho tinha que
        # ficar None quando não informado, pra detecção automática por
        # dispositivo em inspector.py rodar -- não pré-preenchido com a
        # pasta de DOWNLOADS.
        args = parser.parse_args(["inspect"])
        assert args.caminho is None

    def test_caminho_explicito_e_respeitado(self, parser):
        args = parser.parse_args(["inspect", "/minha/biblioteca"])
        assert args.caminho == "/minha/biblioteca"


class TestSubcomandoUser:
    def test_default_json_e_false(self, parser):
        args = parser.parse_args(["user"])
        assert args.json is False

    def test_flag_json_liga(self, parser):
        args = parser.parse_args(["user", "--json"])
        assert args.json is True


class TestDistribuicaoDeFlagsComuns:
    """`add_common_arg` (quality/folder/etc.) só é aplicada a
    interactive/dl/lucky/sync-playlist -- confirma que a lista não foi
    editada por engano removendo um desses, ou que um subcomando que NÃO
    devia ganhar essas flags não ganhou."""

    @pytest.mark.parametrize(
        "comando,args_extra",
        [
            ("interactive", []),
            ("dl", ["URL"]),
            ("lucky", ["termo de busca"]),
            ("sync-playlist", ["https://play.qobuz.com/playlist/12345"]),
        ],
    )
    def test_subcomandos_com_add_common_arg_tem_quality(
        self, parser, comando, args_extra
    ):
        args = parser.parse_args([comando, *args_extra])
        assert hasattr(args, "quality")

    @pytest.mark.parametrize(
        "comando,args_extra",
        [
            ("auth", []),
            ("user", []),
            ("stats", []),
            ("inspect", []),
        ],
    )
    def test_subcomandos_sem_add_common_arg_nao_tem_quality(
        self, parser, comando, args_extra
    ):
        args = parser.parse_args([comando, *args_extra])
        assert not hasattr(args, "quality")

    def test_flag_antes_do_subcomando_sobrevive_ao_default_do_subcomando(self, parser):
        # O parser PRINCIPAL já registra -v/--verbose sem suprimir (por
        # isso hasattr(args, "verbose") é sempre True, não é isso que
        # `suppress=True` no subcomando garante). O que o suppress
        # garante de verdade: se "stats" registrasse --verbose SEM
        # suprimir, o parse do subcomando reescreveria verbose=False por
        # cima do que já tinha sido setado antes do subcomando -- com
        # suppress=True, o subcomando só define verbose se você passar a
        # flag DEPOIS dele; antes disso, o valor do nível principal
        # sobrevive intacto.
        args = parser.parse_args(["--verbose", "stats"])
        assert args.verbose is True

    def test_flag_depois_do_subcomando_tambem_funciona(self, parser):
        args = parser.parse_args(["stats", "--verbose"])
        assert args.verbose is True


# --------------------------------------------------------------------
# ColoredArgumentParser.print_help
# --------------------------------------------------------------------
class TestColoredArgumentParserPrintHelp:
    def test_sem_file_usa_stdout(self, capsys):
        parser = ColoredArgumentParser(prog="qobuz-dl")
        parser.print_help()
        assert "qobuz-dl" in capsys.readouterr().out

    def test_com_file_explicito_escreve_nele_em_vez_de_stdout(self, capsys):
        # Cobre o ramo em que `file` já vem preenchido -- print_help() não
        # deve criar/usar sys.stdout nesse caso.
        parser = ColoredArgumentParser(prog="qobuz-dl")
        destino = io.StringIO()

        parser.print_help(file=destino)

        assert "qobuz-dl" in destino.getvalue()
        assert capsys.readouterr().out == ""
