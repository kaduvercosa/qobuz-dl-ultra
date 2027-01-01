# QOBUZ-DL ULTRA

[![PyPI version](https://img.shields.io/pypi/v/qobuz-dl-ultra.svg)](https://pypi.org/project/qobuz-dl-ultra/) [![codecov](https://codecov.io/gh/kaduvercosa/qobuz-dl-ultra/branch/master/graph/badge.svg)](https://codecov.io/gh/kaduvercosa/qobuz-dl-ultra)

**Search, explore and download Lossless and Hi-Res music from [Qobuz](https://www.qobuz.com/).**

🇧🇷 Português: [README.md](README.md)

> This is the English overview. The full documentation (command reference, library tools, interactive mode, iOS, hooks, development) is written in Brazilian Portuguese and lives in [`docs/`](docs/COMANDOS.md). The command reference, [`docs/COMANDOS.md`](docs/COMANDOS.md), is generated from the program itself, and `qobuz-dl <command> -h` shows help in the terminal.

`qobuz-dl-ultra` is a fork of `qobuz-dl` for the terminal (CLI plus a full-screen interactive mode). It runs on Windows, macOS, Linux, Android, Docker/NAS and on iOS/iPadOS through a-Shell. A Qobuz subscription is required.

## Quick start

```bash
pip install qobuz-dl-ultra
qobuz-dl                          # home screen: commands, global flags, quick start
qobuz-dl dl "<QOBUZ_URL>"         # album, track, artist, label or playlist
qobuz-dl i                        # interactive search (also: fun)
```

The first run opens a setup assistant that creates `config.ini`. The command is also available as `qdl` and `python -m qobuz_dl`. Python 3.10 or newer is required.

Optional features are extras, so the core stays pure Python (important for a-Shell): `pip install "qobuz-dl-ultra[all]"` installs everything, or pick one (`speed`, `covers`, `watch`, `duplicates`, `genius`, `analyze`, `enhanced`). Run `qobuz-dl doctor` to see what your environment has. A Docker image and a `docker-compose.yml` are provided for NAS and servers.

## What it does

* **Rich metadata.** FLAC and MP3 tags, embedded and saved covers, ReplayGain, MusicBrainz IDs by ISRC (optional), classical-music tags, production credits, a clickable `QOBUZ ALBUM URL` tag, digital booklets and goodies. Synced lyrics (LRC) come from Qobuz, BiniLyrics, Musixmatch, LRCLIB and Genius, with bilingual and word-by-word options.
* **Resilient downloads.** Atomic, resumable files with size checks, quality fallback, segmented downloads, free-space check before starting, per-album `.report.json` with a generated `report.html`, and folder states (`[IN PROGRESS]`, `[INCOMPLETE]`, then the clean name only at 100% success).
* **Lyrics format and location (since 2.8.3, published on PyPI on 2026-12-25).** Two independent axes: `lyrics_format = lrc|ttml|ambos` and `lyrics_location = embutida|arquivo|ambos` (flags `--lyrics-format`/`--lyrics-location`, setup assistant and `config preferencias`). The default is `lrc` + `embutida`: the main lyric stays interleaved LRC with original and translation at the same timestamp, with no duplicated `LYRICS-<LANG>` field (`lyrics_translation_layout = juntas`, the de facto player standard; `separadas` is opt-in -- `LYRICS` original only and `LYRICS-<LANG>` translation only, never duplicated, with the warning that no common player reads the field so the translation is invisible in most players, Neutron showing the original only; the `.lrc` sidecar stays juntas and TTML carries the translation in its header; migrating existing files takes `--force`, juntas removing only the exact duplicate field and preserving alternatives; the core's `lyrics_separate_translation` is compatibility, explicit layout wins; on the unreleased `master`, PyPI 2.8.3 is unchanged). TTML is optional — embedded in the `LYRICS_TTML` field or as a `.ttml` sidecar, translation in the header — and `lyrics_word_sync=false` is the default in every mode (missing = off, line by line; an explicit `true` is preserved and only then delivers word by word when the source offers it, translation at the same timestamp). A destination outside the matrix never deletes an existing lyric/field/sidecar; invalid values fail clearly with the accepted values. Old configs migrate on their own: `lyrics_ttml = true` means `ambos`/`ambos` on unset axes, explicit `lyrics`/`save_lrc` derive the location, and the legacy `--no-lrc-files`/`--no-embed-lyrics` flags remove the matching destination. The retroactive `lyrics` command completes missing destinations of an already-written lyric without network (undo covers `.lrc`/`.ttml`), and `organize` moves both sidecars with the track. On the unreleased `master`, the default holds for real: `fetch_lyrics` starts on (only an explicit `false` turns it off), an existing monolingual lyric rises to the interleaved bilingual main lyric at equal timestamps (synced translation from another source, or local conversion of TTML/separate field/sidecar, including under `--force` when the new candidate does not serve, never downgrading), and existing TTML outside the chosen destinations is preserved.
* **Synced lyrics only, absolute rule (unreleased `master`; 2.8.3 on PyPI, published 2026-12-25, is unchanged).** Plain lyrics are never written, under any circumstances: direct downloads, queue/`retry`/delegated items (through the owning program's config), retroactive `lyrics`/`--force`, `watch`, existing lyrics, `.lrc`/`.ttml`/`.txt` sidecars, translation fields and `UNSYNCEDLYRICS`. An old `only_synced_lyrics=false` in `config.ini` and the legacy `--no-only-synced-lyrics` flag (accepted, no effect) do not reopen plain; `config set`/`config preferencias`/assistant/`doctor` only show effective `true`. With no synced lyric, no lyric is written and the existing one is never deleted/downgraded; existing plain only leaves through a safe upgrade, when the synced lyric enters the same chosen destination (destinations outside the format x location matrix stay untouched, and `tags` alone only flags plain pointing to `lyrics`). On LrcRed, strong composite identity (exact ISRC/UPC + title/version + artist) beats a divergent catalog duration (e.g. a 2:12 track against a 2:28 candidate); without strong identity, the duration tolerance refuses.
* **Pause markers in lyrics.** Qobuz synced lyrics get a `♪ ♪ ♪` line only for real instrumental breaks: Qobuz must mark the pause **and** the silence between two lines must be at least 3 s (`MIN_PAUSE_DURATION_MS` in `qobuz_dl/lyrics_engine.py`); if the previous line has no `end` time, no marker is written. From a source checkout, `python3 -m tests.manual.ver_pausas_qobuz LINK` shows how each pause of a track was decided (`--so-pausas`, `--min SEC`, `--no-color`). To fix pauses already written in your library, `qobuz-dl lyrics --refazer-pausas [--dry-run] FOLDER` only looks at files whose Qobuz lyrics already contain `♪ ♪ ♪` and rewrites only those whose markers change (undo with `lyrics --undo`).
* **Never downloads twice.** A track already on disk at the requested quality or better (matched by Qobuz track ID, not by name) is not downloaded again, for single tracks, albums and playlists.
* **Streaming `tags` (on the unreleased `master`; 2.8.3 on PyPI is unchanged).** Each file's block is flushed as soon as it finishes — with the API too, without waiting for the album to close — in `--max-workers` completion order, with a `[03/16]` batch index and the `ÁLBUM` panel once per album next to its first finished item, even when interleaved. After 5 s without a block, a transient live line shows stage/provider/elapsed (and the cap when there is one, e.g. Apple cover 30 s) and disappears on the next block, with no permanent delay line; `--quiet`/Shortcut/JSON get neither the presentation nor the live line.
* **Exact title/album sorting (on the unreleased `master`; 2.8.3 on PyPI is unchanged).** `TITLESORT` is an exact copy of the final `TITLE` and `ALBUMSORT` an exact copy of the final `ALBUM`, with no sort code of their own — so "Die On This Hill" sorts under D, not O (players that read "Die" as a German article). Applies to downloads, `--tag-only` and retroactive `tags` (catalog and `--offline`, fixing wrong/duplicated/legacy codes); turning the title off (`no_track_title_tag`/`no_album_title_tag`) removes the sort tag too. `ARTISTSORT`/`ALBUMARTISTSORT` are unchanged.
* **Single 🅴 explicit marker (on the unreleased `master`; 2.8.3 on PyPI is unchanged).** An explicit track carries exactly one trailing `🅴` in the file name (after album/ID/ISRC suffixes, playlist and multi-disc included) and in `TITLE`/`TITLESORT`; a clean track keeps no `🅴`/`[E]` from the API title. `organize` is idempotent and never drops the marker when only `RATING=Explicit` or only the `🅴` in `TITLE` proves it; `tags` renames only the marker (sidecars and known `.m3u`/`.m3u8`/`.playlist_links.json` references follow, `--dry-run` shows it, `--undo` restores name, tags and references), `tags --offline` reconciles TITLE×advisory from the file itself without inventing or downgrading, and an existing markerless file with a proven ID/ISRC is adopted instead of downloading a duplicate. Search/tracklist still show `[E]`; folders and `COMMENT` are unchanged.
* **Local library tools.** `tags` rewrites tags and covers of files you already have, `lyrics` adds lyrics retroactively, `organize` reapplies folder and file name formats, `scan` and `sync-favorites` match your disk against your Qobuz account, `duplicates`, `cleanup`, `stats`, `inspect` (technical report of a file or folder) and `doctor`.
* **Playlists.** `import-playlist` reads TXT, CSV and JSON exports (Exportify, Soundiiz, TuneMyMusic, Last.fm, ListenBrainz) or the link of a public ListenBrainz or Deezer playlist, matches the tracks on Qobuz (fuzzy matching) and downloads them or creates the playlist in your account. `sync-playlist` keeps a Qobuz playlist and a local folder in sync.
* **Interactive mode.** Browse favorites and search results, select many releases with the space bar, adaptive layouts for phones, tablets and desktops (`--ui auto|compact|comfortable`).
* **Automation.** `--json` output on several commands, JSON progress events (`--events`), post-download hooks (`--on-complete`, `--webhook`, `--ntfy`) and library rescans for Navidrome, Plex and Jellyfin.

## Commands

| Command | What it does |
| :--- | :--- |
| `dl` | Download by URL (or a `.txt` file of URLs; finished ones are marked `[DONE]`) |
| `interactive` (`i`, `fun`) | Interactive search and favorites |
| `lucky` | Download the first N results of a search |
| `import-playlist` (`ip`) | Import a playlist from a file or a public link |
| `sync-playlist` (`sp`), `sync-favorites` (`sf`) | Keep a playlist or your favorites in sync with local files |
| `tags`, `lyrics`, `organize` | Fix tags, covers, lyrics and names of files already downloaded |
| `scan`, `library`, `artists`, `retry` | Local catalog, artist review and retrying skipped tracks |
| `inspect`, `stats`, `doctor` | Look at files, library statistics and environment checks |
| `config`, `auth` | Read and change `config.ini`, show the account |
| `duplicates`, `cleanup`, `sync-db`, `watch` | Library maintenance |
| `fila` | The iOS Shortcut link queue from the terminal: `fila adicionar`, `listar`, `repetir`, `limpar` and `fila baixar` (same as `dl @fila`) |
| `adicionar` | Shortcut for `fila adicionar`: queue Qobuz/Tidal links and confirm with the name (`--simular` writes nothing) |
| `update` | Check PyPI and update the program |
| `completion` | Shell completion for bash, zsh and fish |

Quality values: `5` MP3 320, `6` FLAC 16-bit/44.1 kHz, `7` FLAC 24-bit up to 96 kHz, `27` FLAC 24-bit above 96 kHz (`-q`, or `default_quality` in `config.ini`).

## Accounts, proxy and bandwidth

```bash
qobuz-dl --perfil work dl "<QOBUZ_URL>"            # separate config, token and databases per profile
qobuz-dl config perfis                             # list profiles (QOBUZ_DL_PROFILE also works)
qobuz-dl --proxy http://127.0.0.1:8080 dl "<URL>"  # http, https, socks5 (needs httpx[socks]); QOBUZ_DL_PROXY
qobuz-dl dl --limit-rate 2M "<URL>"                # total speed cap, curl style: 500k, 2M; 0 turns it off
qobuz-dl update --check                            # exit code 10 when a newer version exists
eval "$(qobuz-dl completion bash)"                 # in ~/.bashrc (zsh and fish also supported)
```

`--limit-rate` can also be set as `limit_rate` in `config.ini` or `QOBUZ_DL_LIMIT_RATE`; the flag wins over the variable, which wins over the file. `--profile` is accepted as an alias of `--perfil`.

## Configuration

`config.ini` lives in the user config directory (`CONFIG_DIR` overrides it); `qobuz-dl config path` prints it and `qobuz-dl config show` lists the values with credentials hidden. A commented model is in [`docs/config.example.ini`](docs/config.example.ini). The auth token goes to the OS keyring (or to `config.ini` with `disable_keyring = true`, for headless servers). Folder and file name formats are documented in [`docs/TEMPLATES.md`](docs/TEMPLATES.md).

The configured download directory is created and write-tested before a download begins. If it is unavailable at that point, the program may use the platform's canonical default for this operation only; it does not change `config.ini`. A local disk failure after an album has started (for example, `ENOSPC` after chunks were written) stops that track with its error and `errno`: it does not trigger segmented network recovery, lower the quality tier, or migrate/restart the album in another directory. This avoids splitting album state between destinations. Fix or free storage, then rerun the same command and destination to resume through the normal completed-track mechanism; incomplete temporary files are never promoted as completed tracks.

## Development

```bash
git clone https://github.com/kaduvercosa/qobuz-dl-ultra.git
cd qobuz-dl-ultra
pip install -r requirements-dev.txt     # editable install plus the pytest extras
pytest -m "not slow"
```

More in [`docs/DESENVOLVIMENTO.md`](docs/DESENVOLVIMENTO.md) (Portuguese). The project is licensed under GPL-3.0-or-later.

## Disclaimer

* This tool was developed for educational purposes.
* `qobuz-dl` is not affiliated with Qobuz.


## iOS Shortcut summary names every item (since 2.8.0)

With `--atalho`, the final plain-text summary names **every item** as `Artist — Title` (a playlist by its name) — a single track downloaded directly (`dl --atalho "LINK"`), album, playlist and delegated video, through the queue (`adicionar`/`baixar`), `retry` and `udl` delegation, on success, partial, failure or already-exists. A single track never comes back as a bare count (`✓ 1 faixa`). Live progress stays on the iOS banner as stepped screens of item name + whole stage in at most 32 characters, 1 s per screen (`[01/10] Name - Download` → Cover → Lyrics → provider + synchronized on a single screen (`LRCRED - sincronizada`; with translation, `Musixmatch sync/tradução`) → Tags → Ready/Failure); since 2.8.2 (published on PyPI on 2026-12-25) each item — track or video, same overall `[NN/TT]` numbering — is shown step by step and complete, in total album/playlist/queue order, never interleaved in parallel and never blocking the download, with no stage dropped for buffer lag and the ring/heartbeat advancing while the buffer waits (stepped screens since 2.8.1, published on PyPI on 2026-12-25); no progress bar, warning or log leaks into the returned text. The banner ring is cumulative across the whole run (queue/`retry`/delegated links add an offset and never reset between links), so a-Shell does not reject a smaller `done` and iOS does not cancel the Long Command on timeout (since 2.8.1, published on PyPI on 2026-12-25).

## Delay notice (since 2.8.0)

No possible wait stays silent: nothing for 0–4 s, a live line at 5 s (operation, service, item, elapsed, attempt, reason, next attempt), immediate countdown for known waits of 4 s or more (Retry-After/429, cooldown, configured pause), a permanent `[!]` line at 30 s and at most one per minute after that, plus a closing summary. Parallel work gets one aggregate notice; a bar with no bytes for 5 s shows `sem dados há Xs`. Narrow iPhone screens abbreviate, non-TTY gets permanent lines only, `--json` gets a structured event on stderr, `--quiet` stays silent until 60 s, and the iOS Shortcut keeps its 32-character heartbeat; in the terminal, download/queue/`retry` print no whole-mode heartbeat interleaved with the parallel tree (heartbeat belongs to the Shortcut; real inner waits still warn). Tokens and signed URLs never appear. No new thread (a-Shell). The Apple cover search shows its named cap in the live line (`teto de 30s (cai em Xs)`; the whole search is capped at 30 s and then falls back to the Qobuz cover with a notice). `QOBUZ_DL_DEMORA=off|quiet|json` adjusts it. The learning error diary (`diario_erros.json`, next to `apple_cover_erros.json`) records cover/lyrics/download failures by hashed key so a repeatedly failing source is skipped or given a shorter cap next time; success clears it, nothing is downgraded, `--force` is never skipped, and `QOBUZ_DL_DIARIO_ERROS=off` (or `ULTRA_DIARIO_ERROS=off`) disables it.
