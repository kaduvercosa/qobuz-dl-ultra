"""``qobuz-dl doctor``: checagem de saúde do ambiente, do config e dos bancos.

ORIGEM DA IDEIA
---------------
Portado dos scripts de diagnóstico do libsync (``env-doctor.sh``,
``check-sentinels.sh``, ``album-status-report.sh``, ``check-dedup.sh``),
unificados num comando só. Regras herdadas:

  * SOMENTE LEITURA por padrão: não instala nada, não faz rede, não grava nada.
    Só com ``--fix`` ele corrige o que é seguro e reversível (ver ``apply_fixes``).
  * Níveis PASS / WARN / FAIL; só FAIL derruba o código de saída.
  * Nunca imprime segredo (tokens/senhas): só diz se existem.

As checagens recebem caminhos por parâmetro (nada de globais), então rodam
igual em teste e em produção -- e funcionam mesmo com o config.ini quebrado,
que é justamente quando alguém roda o ``doctor``.
"""

from __future__ import annotations

import configparser
import importlib
import os
import sqlite3
import stat
import sys
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any, Callable, Optional

if TYPE_CHECKING:
    from qobuz_dl.biblioteca.inventario import Inventario

PASS, WARN, FAIL = "PASS", "WARN", "FAIL"

REQUIRED_MODULES = [
    "pathvalidate",
    "httpx",
    "aiosqlite",
    "send2trash",
    "humanize",
    "aiofiles",
    "tenacity",
    "platformdirs",
    "charset_normalizer",
    "mutagen",
    "tqdm",
    "prompt_toolkit",
    "packaging",
    "colorama",
]
OPTIONAL_MODULES = {
    "cryptography": "sessão/download segmentado cifrado (extra 'crypto'; sem ele o resto baixa normal)",
    "keyring": "cofre de senhas do sistema (extra 'keyring'; sem ele o login fica em credentials.json 0600)",
    "rapidfuzz": "match fuzzy mais rápido no scan",
    "brotli": "respostas HTTP comprimidas",
    "PIL": "recompactar capas acima de 16MB (extra 'covers'; no a-Shell usa o já instalado)",
    "watchdog": "observar a pasta e injetar letras em arquivos novos (--watch)",
    "acoustid": "fingerprint de áudio no --find-duplicates (extra duplicates; precisa também do programa fpcalc)",
    "lyricsgenius": "letras via Genius",
    "numpy": "análise espectral no inspect (extra analyze)",
}


@dataclass
class Check:
    level: str
    name: str
    detail: str = ""


@dataclass
class Fix:
    """Resultado de uma correção tentada por ``doctor --fix``."""

    name: str
    ok: bool
    detail: str = ""


def check_python() -> Check:
    v = sys.version_info
    ver = f"{v.major}.{v.minor}.{v.micro}"
    if v < (3, 10):
        return Check(FAIL, "Python", f"{ver}: o projeto exige >= 3.10")
    return Check(PASS, "Python", ver)


def check_modules() -> list[Check]:
    out: list[Check] = []
    missing = []
    for mod in REQUIRED_MODULES:
        try:
            importlib.import_module(mod)
        except Exception:
            missing.append(mod)
    if missing:
        out.append(
            Check(
                FAIL,
                "Dependências",
                "faltando: " + ", ".join(missing) + " (pip install -U qobuz-dl-ultra)",
            )
        )
    else:
        out.append(Check(PASS, "Dependências", "todas as obrigatórias importam"))
    for mod, why in OPTIONAL_MODULES.items():
        try:
            importlib.import_module(mod)
            out.append(Check(PASS, f"Opcional: {mod}", why))
        except Exception:
            out.append(Check(WARN, f"Opcional: {mod}", f"ausente ({why})"))
    return out


def _ffmpeg_location_do_config(config_file: Optional[str]) -> Optional[str]:
    if not config_file or not os.path.isfile(config_file):
        return None
    cfg = configparser.ConfigParser(interpolation=None)
    try:
        cfg.read(config_file, encoding="utf-8")
    except configparser.Error:
        return None
    section = "qobuz" if cfg.has_section("qobuz") else "DEFAULT"
    return cfg.get(section, "ffmpeg_location", fallback="").strip() or None


def check_binaries(config_file: Optional[str] = None) -> list[Check]:
    """ffmpeg pela descoberta real (explícito > PATH sem cwd > $APPDIR).

    ffprobe é só informativo: nenhum código do programa o usa, então
    a ausência dele nunca vira aviso nem próximo passo.
    """
    from qobuz_dl.auxiliares.ffmpeg import (
        definir_local_explicito,
        encontrar_ffprobe,
        resolver_binario,
        resolver_ffmpeg,
        sondar,
    )

    out: list[Check] = []
    # O INI entra como origem "config" (flag > env > config), igual ao
    # download: passar o valor como explícito promoveria o INI acima da
    # variável de ambiente e o doctor mostraria outro ffmpeg que o remux.
    explicito = _ffmpeg_location_do_config(config_file)
    if explicito:
        definir_local_explicito(explicito, origem="config")
    info = resolver_ffmpeg()
    if info.caminho:
        sonda = sondar(info.caminho)
        relevantes = (
            "muxer:flac",
            "demuxer:mov",
            "filter:ebur128",
            "encoder:mjpeg",
        )
        faltando = [f for f in relevantes if not sonda.tem(f)]
        detalhe = (
            f"{info.caminho} (origem: {info.origem}"
            + (f", versão {sonda.versao}" if sonda.versao else "")
            + ")"
        )
        if sonda.erro:
            out.append(Check(WARN, "ffmpeg", f"{detalhe}; sonda falhou: {sonda.erro}"))
        elif faltando:
            out.append(
                Check(
                    WARN,
                    "ffmpeg",
                    f"{detalhe}; sem recurso necessário: {', '.join(faltando)}",
                )
            )
        else:
            out.append(Check(PASS, "ffmpeg", detalhe))
        for aviso in info.avisos:
            out.append(Check(WARN, "ffmpeg.wasm", aviso))
    else:
        detalhe = info.erro or (
            "ausente (opcional: remux segmentado, verificação de "
            "integridade, inspect --completo/espectral e capa sem Pillow; "
            "PATH sem a pasta atual e $APPDIR/bin conferidos)"
        )
        if info.avisos:
            detalhe = f"{detalhe}; {info.avisos[0]}"
        out.append(Check(WARN, "ffmpeg", detalhe))
    ffprobe = encontrar_ffprobe()
    out.append(
        Check(
            PASS,
            "ffprobe",
            ffprobe or "ausente (informativo: o programa não usa ffprobe)",
        )
    )
    fpcalc = resolver_binario("fpcalc")
    if fpcalc:
        out.append(Check(PASS, "fpcalc", fpcalc))
    else:
        out.append(
            Check(
                WARN,
                "fpcalc",
                "ausente (instale o Chromaprint só se for usar "
                "--find-duplicates; sem ele a flag degrada para "
                "MD5/ID/metadados)",
            )
        )
    return out


def check_config(config_file: str) -> list[Check]:
    out: list[Check] = []
    if not os.path.isfile(config_file):
        return [
            Check(
                FAIL,
                "config.ini",
                f"não encontrado: {config_file} (rode `qobuz-dl -r`)",
            )
        ]
    out.append(Check(PASS, "config.ini", config_file))
    if os.name == "posix":
        mode = stat.S_IMODE(os.stat(config_file).st_mode)
        if mode & 0o077:
            out.append(
                Check(
                    WARN,
                    "Permissão do config",
                    f"{oct(mode)}: outros usuários podem ler (chmod 600)",
                )
            )
        else:
            out.append(Check(PASS, "Permissão do config", oct(mode)))
    cfg = configparser.ConfigParser(interpolation=None)
    try:
        cfg.read(config_file, encoding="utf-8")
    except configparser.Error as exc:
        return out + [Check(FAIL, "Sintaxe do config", str(exc))]
    section = "qobuz" if cfg.has_section("qobuz") else "DEFAULT"
    from qobuz_dl.config_padroes import valor_texto

    qualidade = (valor_texto(cfg, section, "quality") or "").strip()
    if qualidade and qualidade not in ("5", "6", "7", "27"):
        out.append(
            Check(
                FAIL,
                "Valores do config",
                f"quality = {qualidade} não existe (use 5, 6, 7 ou 27)",
            )
        )
    else:
        out.append(Check(PASS, "Valores do config", "válidos"))
    accent = (valor_texto(cfg, section, "accent_color") or "").strip()
    if accent:
        from qobuz_dl.ui.color import normalizar_accent

        if normalizar_accent(accent) is None:
            # Aviso, não FAIL: accent inválido cai na cor padrão e nunca
            # bloqueia o programa (inclusive o login).
            out.append(
                Check(
                    WARN,
                    "Cor de destaque",
                    f"accent_color = {accent} não é uma cor; vale a padrão "
                    "(use um nome, ex.: red/vermelho, ou R;G;B)",
                )
            )
    # Formato/local da letra efetivos (com migração do legado
    # lyrics_ttml/lyrics/save_lrc): inválido é FAIL com os aceitos.
    try:
        from qobuz_dl.config_padroes import valor_bool
        from qobuz_dl.settings import (
            resolver_formato_local_letra,
            resolver_lyrics_translation_layout,
        )

        formato, local, legado_ttml, nenhum = resolver_formato_local_letra(
            {}, cfg, section
        )
        layout = resolver_lyrics_translation_layout({}, cfg, section)
        # Só sincronizadas é regra absoluta: o efetivo é sempre
        # true; false antigo no arquivo é ignorado (e nomeado).
        # Valor inválido continua FAIL pela leitura tipada.
        valor_bool(cfg, section, "only_synced_lyrics", True)
        bruto = ""
        try:
            bruto = cfg.get(section, "only_synced_lyrics", fallback="").strip().lower()
        except Exception:
            bruto = ""
        detalhe = (
            "nenhum destino (embutida e arquivo desligados)"
            if nenhum
            else (
                f"lyrics_format={formato}, lyrics_location={local}, "
                f"lyrics_translation_layout={layout}"
            )
        )
        if layout == "separadas":
            detalhe += (
                " (opt-in: nenhum player comum lê LYRICS-<LANG>; "
                "tradução invisível na maioria)"
            )
        detalhe += ", only_synced_lyrics=true"
        if bruto in {"false", "0", "no", "off"}:
            detalhe += " (false antigo ignorado: plain nunca entra)"
        if legado_ttml:
            detalhe += " (lyrics_ttml=true legado migrado)"
        out.append(Check(PASS, "Letras (formato/local)", detalhe))
    except Exception as exc:  # ErroConfig do núcleo / ValueError
        out.append(Check(FAIL, "Letras (formato/local)", str(exc)))
    from qobuz_dl import auth as _auth

    disable_kr = _auth.resolver_disable_keyring(cfg, section)
    segredos_ini = _auth.segredos_do_ini(cfg, section)
    # Um único check "Login": token/senha antigos no ini, credentials.json
    # ou e-mail com keyring ligado (o segredo mora no keyring; o doctor não
    # o lê). Com keyring desligado e sem segredo salvo, não há login.
    tem_login = bool(
        segredos_ini.token
        or segredos_ini.password
        or os.path.isfile(_auth.caminho_credentials(config_file))
        or (cfg.get(section, "email", fallback="").strip() and not disable_kr)
    )
    if tem_login:
        out.append(Check(PASS, "Login", "configurado"))
    else:
        out.append(Check(WARN, "Login", "não logado (rode `qobuz-dl login`)"))
    if segredos_ini.algum:
        out.append(
            Check(
                WARN,
                "Token",
                "segredo antigo em texto puro no config.ini "
                "(migra sozinho na próxima execução; ou rode `qobuz-dl login`)",
            )
        )
    credentials_file = _auth.caminho_credentials(config_file)
    if os.path.isfile(credentials_file):
        if os.name == "posix":
            mode = stat.S_IMODE(os.stat(credentials_file).st_mode)
            if mode & 0o077:
                out.append(
                    Check(
                        WARN,
                        "credentials.json",
                        f"{oct(mode)}: outros usuários podem ler (chmod 600)",
                    )
                )
            else:
                out.append(Check(PASS, "credentials.json", oct(mode)))
        else:
            out.append(Check(PASS, "credentials.json", credentials_file))
    elif not disable_kr:
        try:
            import keyring

            backend = keyring.get_keyring()
            name = f"{backend.__class__.__module__}.{backend.__class__.__name__}"
            if "fail" in name.lower() or "null" in name.lower():
                out.append(
                    Check(
                        WARN,
                        "Keyring",
                        f"sem backend seguro ({name}); use disable_keyring=true em servidores",
                    )
                )
            else:
                out.append(Check(PASS, "Keyring", name))
        except Exception as exc:
            out.append(
                Check(
                    WARN,
                    "Keyring",
                    f"indisponível: {exc} (extra opcional; instale com "
                    'pip install "qobuz-dl-ultra[keyring]" ou use '
                    "disable_keyring=true e o login fica em credentials.json)",
                )
            )
    return out


def _pasta_real(directory: str) -> str:
    """Pasta que os downloads usam de verdade (regra do iOS/a-Shell).

    Sem isto o doctor conferia/criava a raiz do container para um
    ``directory = ~/...`` -- pasta que o download nem usa (e nem pode
    criar, EPERM).
    """
    from qobuz_dl.paths import corrigir_caminho_ios, expandir_se_possivel

    return corrigir_caminho_ios(expandir_se_possivel(directory))


def check_directory(
    directory: Optional[str], inventario: Optional[Inventario] = None
) -> list[Check]:
    if not directory or not directory.strip():
        return [Check(WARN, "Pasta de downloads", "não definida")]
    directory = _pasta_real(directory)
    from qobuz_dl.paths import eh_raiz_pasta

    if eh_raiz_pasta(directory):
        return [
            Check(
                FAIL,
                "Pasta de downloads",
                f"'{directory}' é a raiz do aparelho; informe uma pasta "
                "dentro dela no directory do config.ini",
            )
        ]
    if not os.path.isdir(directory):
        return [Check(WARN, "Pasta de downloads", f"ainda não existe: {directory}")]
    out = [Check(PASS, "Pasta de downloads", directory)]
    if not os.access(directory, os.W_OK):
        out.append(Check(FAIL, "Escrita na pasta", "sem permissão de escrita"))
    if inventario is None:
        from qobuz_dl.biblioteca.inventario import inventariar

        inventario = inventariar(directory)
    leftovers = sum(
        1 for e in inventario.entradas if not e.eh_pasta and e.nome.startswith("~tmp_")
    )
    stuck = sum(
        1
        for e in inventario.entradas
        if e.eh_pasta and e.nome.startswith("[IN PROGRESS]")
    )
    if leftovers:
        out.append(
            Check(
                WARN,
                "Temporários",
                f"{leftovers} arquivo(s) ~tmp_ de downloads interrompidos",
            )
        )
    if stuck:
        out.append(
            Check(
                WARN,
                "Pastas [IN PROGRESS]",
                f"{stuck} (execução interrompida; rode o download de novo)",
            )
        )
    return out


def _ro(path: str) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def check_downloads_db(db_path: str) -> list[Check]:
    if not os.path.isfile(db_path):
        return [
            Check(WARN, "qobuz_dl.db", "ainda não existe (criado no primeiro download)")
        ]
    try:
        conn = _ro(db_path)
        try:
            integ = conn.execute("PRAGMA integrity_check").fetchone()[0]
            if integ != "ok":
                return [Check(FAIL, "qobuz_dl.db", f"integrity_check: {integ}")]
            n = conn.execute("SELECT COUNT(*) FROM downloads").fetchone()[0]
            # Itera o cursor: não carrega todos os caminhos na memória.
            stale = sum(
                1
                for (p,) in conn.execute(
                    "SELECT saved_path FROM downloads "
                    "WHERE media_type='album' AND saved_path != ''"
                )
                if not os.path.exists(p)
            )
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return [Check(FAIL, "qobuz_dl.db", str(exc))]
    out = [Check(PASS, "qobuz_dl.db", f"{n} registro(s), integridade ok")]
    if stale:
        out.append(
            Check(
                WARN,
                "Registros obsoletos",
                f"{stale} álbum(ns) apontam para pasta inexistente "
                "(o downloader os descarta sozinho ao tentar baixar)",
            )
        )
    return out


def check_library_db(lib_path: str) -> list[Check]:
    if not os.path.isfile(lib_path):
        return [
            Check(
                WARN, "library.db", "ainda não existe (rode `qobuz-dl sync-favorites`)"
            )
        ]
    try:
        conn = _ro(lib_path)
        conn.row_factory = sqlite3.Row
        try:
            total = conn.execute("SELECT COUNT(*) FROM albums").fetchone()[0]
            stuck = conn.execute(
                "SELECT COUNT(*) FROM albums WHERE download_status IN ('queued','downloading')"
            ).fetchone()[0]
            nofolder = conn.execute(
                "SELECT COUNT(*) FROM albums WHERE download_status='complete' "
                "AND (local_folder_path IS NULL OR local_folder_path='')"
            ).fetchone()[0]
            missing = sum(
                1
                for r in conn.execute(
                    "SELECT local_folder_path FROM albums WHERE download_status='complete' "
                    "AND local_folder_path IS NOT NULL AND local_folder_path != ''"
                )
                if not os.path.isdir(r["local_folder_path"])
            )
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return [Check(FAIL, "library.db", str(exc))]
    out = [Check(PASS, "library.db", f"{total} álbum(ns)")]
    if stuck:
        out.append(
            Check(
                WARN,
                "Álbuns presos",
                f"{stuck} em queued/downloading (`qobuz-dl library reset-stuck`)",
            )
        )
    if nofolder:
        out.append(
            Check(
                WARN,
                "Sem pasta registrada",
                f"{nofolder} 'complete' sem local_folder_path (`qobuz-dl scan`)",
            )
        )
    if missing:
        out.append(
            Check(
                WARN,
                "Pasta sumiu",
                f"{missing} álbum(ns) 'complete' sem pasta (`qobuz-dl library reconcile --fix`)",
            )
        )
    return out


def _problemas_sentinela(payload: dict, audios: int) -> list:
    """Espelho de ``validate_folder`` do núcleo, com a contagem pronta.

    O ``validate_folder`` varre a pasta do álbum para contar áudios;
    com o inventário único a contagem já existe. Se o núcleo passar a
    aceitar a contagem, esta ponte sai.
    """
    from qobuz_dl.sentinel import _positive_int

    try:
        expected = _positive_int(payload, "tracks_count")
        downloaded = _positive_int(payload, "tracks_downloaded")
    except Exception as exc:  # SentinelValidationError do núcleo
        return [str(exc)]
    problemas = []
    if expected is not None and audios != expected:
        problemas.append(f"esperava {expected} arquivos de áudio, achou {audios}")
    if expected is not None and downloaded is not None and downloaded != expected:
        problemas.append(
            f"sentinela registra {downloaded}/{expected} faixas baixadas (parcial)"
        )
    tracks = payload.get("tracks")
    if tracks is not None:
        if not isinstance(tracks, list):
            problemas.append("campo 'tracks' não é uma lista")
        else:
            ok_ids = [
                str(t.get("id")).strip()
                for t in tracks
                if isinstance(t, dict) and t.get("success") is True
            ]
            if len(set(ok_ids)) != len(ok_ids):
                problemas.append("IDs de faixa duplicados na sentinela")
            if expected is not None and len(ok_ids) != expected:
                problemas.append(
                    f"só {len(ok_ids)} de {expected} faixas marcadas como sucesso"
                )
    return problemas


def _sentinelas_do_inventario(inventario: Inventario, raiz: str) -> tuple[int, int]:
    """``(válidas, com_problema)`` do inventário, sem varrer de novo.

    Mesma semântica do ``discover_sentinels`` do núcleo: profundidade
    até 4, link de pasta para fora da raiz ou quebrado é problema,
    sentinela link/JSON inválido é problema, identidade inválida e
    pasta inconsistente contam como problema.
    """
    import json
    from pathlib import Path

    from qobuz_dl import sentinel as _sentinela

    raiz_resolvida = Path(raiz).resolve()
    falhas = 0
    for caminho, _erro in inventario.erros:
        relativo = os.path.relpath(caminho, raiz)
        profundidade = 0 if relativo == "." else len(relativo.split(os.sep))
        if profundidade <= 4:
            falhas += 1
    registros: list[tuple[str, dict]] = []
    for entrada in inventario.entradas:
        relativo = os.path.relpath(entrada.caminho, raiz)
        profundidade_pai = len(relativo.split(os.sep)) - 1
        if profundidade_pai > 4:
            continue
        if entrada.eh_pasta and entrada.eh_link:
            try:
                alvo = Path(entrada.caminho).resolve(strict=True)
            except OSError:
                falhas += 1
                continue
            dentro = getattr(_sentinela, "_inside", None)
            if dentro is not None:
                fora = not dentro(alvo, raiz_resolvida)
            else:
                fora = os.path.commonpath([str(alvo), str(raiz_resolvida)]) != str(
                    raiz_resolvida
                )
            if fora:
                falhas += 1
            continue
        if entrada.eh_pasta or entrada.nome != _sentinela.SENTINEL_FILENAME:
            continue
        if entrada.eh_link:
            falhas += 1
            continue
        try:
            with open(entrada.caminho, encoding="utf-8") as fh:
                payload = json.load(fh)
            if not isinstance(payload, dict):
                raise ValueError("O JSON da sentinela deve ser um objeto")
        except (OSError, UnicodeError, ValueError):
            falhas += 1
            continue
        registros.append((entrada.pasta, _sentinela.normalizar_payload(payload)))
    ruins = falhas
    for pasta, payload in registros:
        try:
            _sentinela.sentinel_identity(payload)
            audios = inventario.contar_audio_na_pasta(
                pasta, tuple(_sentinela.AUDIO_EXTENSIONS)
            )
            if _problemas_sentinela(payload, audios):
                ruins += 1
        except ValueError:
            ruins += 1
    return len(registros), ruins


def check_sentinels(
    directory: Optional[str], inventario: Optional[Inventario] = None
) -> list[Check]:
    if not directory or not os.path.isdir(_pasta_real(directory)):
        return []
    if inventario is not None:
        total, bad = _sentinelas_do_inventario(inventario, _pasta_real(directory))
        if bad:
            return [
                Check(
                    WARN,
                    "Sentinelas",
                    f"{total} válida(s) lidas, {bad} com problema (`qobuz-dl library reconcile`)",
                )
            ]
        return [
            Check(
                PASS,
                "Sentinelas",
                f"{total} álbum(ns) com sentinela consistente",
            )
        ]
    from qobuz_dl.sentinel import discover_sentinels, sentinel_identity, validate_folder

    records, failures, _ = discover_sentinels(_pasta_real(directory))
    bad = len(failures)
    for r in records:
        try:
            sentinel_identity(r.payload)
            if validate_folder(r.folder, r.payload):
                bad += 1
        except ValueError:
            bad += 1
    if bad:
        return [
            Check(
                WARN,
                "Sentinelas",
                f"{len(records)} válida(s) lidas, {bad} com problema (`qobuz-dl library reconcile`)",
            )
        ]
    return [
        Check(PASS, "Sentinelas", f"{len(records)} álbum(ns) com sentinela consistente")
    ]


def apply_fixes(*, config_file: str, directory: Optional[str]) -> list[Fix]:
    """Corrige só o que é seguro e não perde nada (``doctor --fix``).

    1. config.ini legível por outros usuários -> chmod 600 (o arquivo guarda
       e-mail e, às vezes, token);
    2. pasta de downloads configurada que ainda não existe -> cria;
    3. pasta de container iOS antigo -> regrava como ~/Documents/...

    Nunca apaga, move nem reescreve conteúdo; o resto (instalar pacote, refazer
    o login, mexer no config) continua sendo ação do usuário. Devolve uma
    entrada por coisa corrigida ou que falhou ao corrigir; nada a fazer = [].
    """
    fixes: list[Fix] = []
    if os.path.isfile(config_file):
        cfg = configparser.ConfigParser(interpolation=None)
        try:
            cfg.read(config_file, encoding="utf-8")
            from qobuz_dl.configuracao.paths import autocorrigir_container_antigo

            secao = "qobuz" if cfg.has_section("qobuz") else "DEFAULT"
            for chave, novo in autocorrigir_container_antigo(
                cfg, secao, config_file, persistir=True
            ):
                fixes.append(
                    Fix("Pasta de container antigo", True, f"{chave} = {novo}")
                )
        except configparser.Error:
            pass
    if os.name == "posix" and os.path.isfile(config_file):
        mode = stat.S_IMODE(os.stat(config_file).st_mode)
        if mode & 0o077:
            try:
                os.chmod(config_file, 0o600)
                fixes.append(Fix("Permissão do config", True, f"{oct(mode)} -> 0o600"))
            except OSError as exc:
                fixes.append(Fix("Permissão do config", False, str(exc)))
    if directory:
        pasta = _pasta_real(directory)
        if not os.path.isdir(pasta):
            try:
                os.makedirs(pasta, exist_ok=True)
                fixes.append(Fix("Pasta de downloads", True, f"criada: {pasta}"))
            except OSError as exc:
                fixes.append(Fix("Pasta de downloads", False, f"{pasta}: {exc}"))
    return fixes


def check_plataforma() -> list[Check]:
    """Dispositivo, terminal (UTF-8/VT/NO_COLOR), destino padrão e núcleo."""
    from qobuz_dl.auxiliares import plataforma as _plat

    aparelho = _plat.detectar_dispositivo()
    out = [
        Check(
            PASS,
            "Dispositivo",
            f"{_plat.rotulo_dispositivo(aparelho)} ({aparelho})",
        ),
        Check(PASS, "Destino padrão", _plat.pasta_downloads_padrao()),
    ]
    estado = _plat.estado_terminal()
    detalhe = (
        f"encoding={estado['encoding'] or '?'} tty={estado['tty']} "
        f"vt={estado['vt']} no_color={estado['no_color']}"
    )
    if estado["tty"] and not estado["utf8"]:
        out.append(
            Check(
                WARN,
                "Terminal",
                detalhe + " (sem UTF-8: acento/emoji podem quebrar; "
                "o programa reforça UTF-8 na partida)",
            )
        )
    else:
        out.append(Check(PASS, "Terminal", detalhe))
    if aparelho == "termux":
        storage = os.path.isdir(os.path.expanduser("~/storage"))
        out.append(
            Check(
                PASS if storage else WARN,
                "Termux",
                "~/storage existe (destino compartilhado)"
                if storage
                else "rode termux-setup-storage para baixar em "
                "~/storage/shared/Download; sem ele vale ~/Downloads do app. "
                "Keyring costuma não existir: use disable_keyring = true",
            )
        )
    try:
        import ultra_core

        versao = getattr(ultra_core, "__version__", "?")
    except Exception:
        versao = "não importável"
    out.append(
        Check(
            PASS,
            "ultra-core",
            f"{versao}"
            + (
                " (com plataforma cross-platform do núcleo)"
                if _plat.TEM_PLATAFORMA_NUCLEO
                else " (ponte local cross-platform; núcleo publicado ainda "
                "sem ultra_core.plataforma)"
            ),
        )
    )
    return out


def check_lixeira(
    resultado: Any = None, *, config_file: Optional[str] = None
) -> list[Check]:
    """Item Lixeira: tamanho/itens/automática/retenção/teto/liberou.

    Sem ``resultado`` (chamada direta), só relata (simulação): quem
    dispara a limpeza é o comando ``doctor`` (automática com
    throttle; ``--fix`` força; ``--dry-run`` só reporta o que
    liberaria). Fora do iOS/a-Shell é informativo, sem WARN.
    """
    if resultado is None:
        from qobuz_dl.auxiliares.lixeira import limpar_automatico

        resultado = limpar_automatico(
            config_file, dry_run=True, relatorio=True, silencioso=True
        )
    from qobuz_dl.auxiliares.lixeira import formatar_bytes

    if not resultado.aplicavel:
        return [
            Check(
                PASS,
                "Lixeira",
                "não se aplica fora do iOS/a-Shell (.Trash do a-Shell)",
            )
        ]
    teto = (
        formatar_bytes(resultado.teto_mb * 1024 * 1024)
        if resultado.teto_mb > 0
        else "sem teto"
    )
    detalhe = (
        f"{formatar_bytes(resultado.total_bytes)} em {resultado.itens} item(ns); "
        f"automática {'ligada' if resultado.automatica else 'desligada'}; "
        f"retenção {resultado.retencao_dias} dia(s); teto {teto}"
    )
    if resultado.liberados_bytes > 0:
        detalhe += f"; liberou {formatar_bytes(resultado.liberados_bytes)}"
    elif resultado.liberaria_bytes > 0:
        detalhe += f"; liberaria {formatar_bytes(resultado.liberaria_bytes)}"
    if resultado.erros:
        detalhe += f"; {len(resultado.erros)} erro(s) por item"
    acima_do_teto = (
        resultado.teto_mb > 0
        and resultado.total_bytes > resultado.teto_mb * 1024 * 1024
    )
    nivel = WARN if (acima_do_teto or resultado.erros) else PASS
    return [Check(nivel, "Lixeira", detalhe)]


def run_checks(
    *,
    config_file: str,
    downloads_db: str,
    library_db: str,
    directory: Optional[str],
    lixeira: Any = None,
) -> list[Check]:
    import platform

    results: list[Check] = [
        check_python(),
        Check(PASS, "Plataforma", platform.system().lower() or "desconhecida"),
    ]
    results += check_plataforma()
    results += check_modules()
    results += check_binaries(config_file)
    results += check_config(config_file)
    # Inventário único da pasta de downloads: temporários, pastas
    # presas e sentinelas saem da mesma varredura (antes 2 walks da
    # árvore + 1 por pasta de álbum ao validar sentinela).
    inventario = None
    if directory and directory.strip():
        real = _pasta_real(directory)
        from qobuz_dl.paths import eh_raiz_pasta

        if os.path.isdir(real) and not eh_raiz_pasta(real):
            from qobuz_dl.biblioteca.inventario import inventariar

            inventario = inventariar(real)
    results += _chamar_com_inventario(check_directory, directory, inventario)
    results += check_downloads_db(downloads_db)
    results += check_library_db(library_db)
    results += _chamar_com_inventario(check_sentinels, directory, inventario)
    results += check_lixeira(lixeira, config_file=config_file)
    return results


def _chamar_com_inventario(
    funcao: Callable[..., list[Check]],
    directory: Optional[str],
    inventario: Optional[Inventario],
) -> list[Check]:
    """Chama a checagem com o inventário, se ela aceitar (dublês antigos)."""
    import inspect

    parametros: Any
    try:
        parametros = inspect.signature(funcao).parameters
    except (TypeError, ValueError):
        parametros = {}
    if "inventario" in parametros or any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in parametros.values()
    ):
        return funcao(directory, inventario=inventario)
    return funcao(directory)


def resolve_directory(config_file: str) -> Optional[str]:
    """Lê ``directory`` (ou o legado ``default_folder``) sem exigir config válido."""
    cfg = configparser.ConfigParser(interpolation=None)
    try:
        cfg.read(config_file, encoding="utf-8")
    except configparser.Error:
        return None
    section = "qobuz" if cfg.has_section("qobuz") else "DEFAULT"
    return cfg.get(section, "directory", fallback=None) or cfg.get(
        section, "default_folder", fallback=None
    )


# Próximo passo para cada verificação que não está OK. Só entra o que o
# usuário pode de fato fazer; avisos puramente informativos (opcionais) ficam de fora.
_ACOES = (
    (
        "Python",
        "instale o Python 3.10 ou mais novo e reinstale: pip install -U qobuz-dl-ultra",
    ),
    ("Dependências", "pip install -U qobuz-dl-ultra"),
    ("config.ini", "rode: qobuz-dl -r (cria/refaz o config.ini)"),
    (
        "Sintaxe do config",
        "corrija a linha indicada no config.ini ou rode: qobuz-dl -r",
    ),
    ("Valores do config", "corrija o valor no config.ini (qobuz-dl config show)"),
    ("Permissão do config", "restrinja o acesso: chmod 600 no config.ini"),
    ("Login", "rode `qobuz-dl login`"),
    (
        "Keyring",
        "use disable_keyring = true no config.ini ou instale um backend (keyrings.alt)",
    ),
    (
        "Escrita na pasta",
        "dê permissão de escrita à pasta ou troque 'directory' no config.ini",
    ),
    ("Pasta de downloads", "crie a pasta ou ajuste 'directory' no config.ini"),
    (
        "ffmpeg",
        "instale o ffmpeg ou aponte ffmpeg_location no config.ini "
        "(pasta ou arquivo; usado no remux segmentado, na verificação "
        "de integridade e em capas grandes sem Pillow)",
    ),
    ("fpcalc", "instale o Chromaprint (fpcalc) só se for usar --find-duplicates"),
    (
        "Lixeira",
        "rode `qobuz-dl doctor --fix` ou `qobuz-dl cleanup --apagar` "
        "para limpar a .Trash agora (retenção/teto: trash_* no config.ini)",
    ),
)


def next_action(check: Check) -> Optional[str]:
    """O que fazer para resolver uma verificação com FAIL/WARN (None se nada a fazer)."""
    if check.level == PASS or check.name.startswith("Opcional:"):
        return None
    for prefix, action in _ACOES:
        if check.name == prefix or (
            prefix.endswith(":") and check.name.startswith(prefix)
        ):
            return action
    return None


def render(results: list[Check]) -> int:
    """Imprime pela camada ``ui`` e devolve o código de saída (1 se houve FAIL)."""
    from qobuz_dl import ui
    from qobuz_dl.color import (
        ANSI_BOLD,
        GREEN,
        HIGHLIGHT,
        MUTED,
        RED,
        RESET,
        YELLOW,
    )
    from qobuz_dl.home_screen import render_checks

    fails = sum(1 for r in results if r.level == FAIL)
    warns = sum(1 for r in results if r.level == WARN)
    acoes = []
    for r in results:
        action = next_action(r)
        if action:
            acoes.append((r.name, action))
    if fails:
        resumo = f"{fails} verificação(ões) FALHARAM, {warns} aviso(s)."
    else:
        resumo = f"Nenhuma falha. {warns} aviso(s) informativo(s)."

    texto = render_checks(
        "Doctor",
        [(r.level, r.name, r.detail) for r in results],
        acoes=acoes,
        resumo=resumo,
        largura=ui.width(),
        cor=bool(ui.c(RESET)),
        destaque=HIGHLIGHT,
        mudo=MUTED,
        reset=RESET,
        negrito=ui.c(ANSI_BOLD),
        verde=GREEN,
        amarelo=YELLOW,
        vermelho=RED,
    )
    ui.blank()
    ui.emit_always(texto)
    ui.blank()
    return 1 if fails else 0


def to_json(results: list[Check]) -> list[dict]:
    return [asdict(r) for r in results]


def render_fixes(fixes: list[Fix]) -> None:
    """Painel com o que o ``--fix`` fez (nada, se não havia o que corrigir)."""
    from qobuz_dl import ui

    painel = ui.Painel("CORREÇÕES")
    if not fixes:
        painel.ok("Nada a corrigir automaticamente.")
    for fix in fixes:
        linha = f"{fix.name}: {fix.detail}" if fix.detail else fix.name
        (painel.ok if fix.ok else painel.error)(linha)
    painel.emit()
