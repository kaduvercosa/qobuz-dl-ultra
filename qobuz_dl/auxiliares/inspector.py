# ==============================================================================
# inspector.py -- "qobuz-dl inspect": inspeciona um arquivo de áudio local.
#
# Três partes:
#   1. Navegador de arquivos em tela cheia (prompt_toolkit) -- mesmo esquema
#      de teclas do seletor principal em core.py._tui_select() (setas/j-k,
#      PageUp/PageDown, g/G, dígitos, Enter, Esc/Ctrl-C), pra funcionar
#      identico com teclado físico (Bluetooth/Magic Keyboard) e o teclado
#      na tela do iOS/a-Shell.
#   2. Extração de TODAS as tags/metadados do arquivo escolhido -- sem
#      curadoria: cada campo que existe no arquivo aparece no relatório
#      (mesma filosofia do relatório de conta em cli.py).
#   3. Checagem heurística de "isso é genuinamente lossless/hi-res, ou é
#      upsample/transcode de uma fonte lossy disfarçado de FLAC?" via
#      análise espectral (extra opcional 'analyze': numpy).
# ==============================================================================
import asyncio
import json
import logging
import os
import subprocess
from collections import Counter
from collections.abc import Iterator, Mapping
from typing import Any, Protocol, TypedDict, cast

from qobuz_dl import inspect_data, link_tags, quality_audit, ui
from qobuz_dl.ui.links import link_clicavel, painel_comentario, painel_links
from qobuz_dl.utils import encontrar_binario, format_duration

logger = logging.getLogger(__name__)

Application: Any = None
try:
    from prompt_toolkit import Application as _Application
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout.containers import HSplit, ScrollOffsets, Window
    from prompt_toolkit.layout.controls import FormattedTextControl
    from prompt_toolkit.layout.layout import Layout

    Application = _Application
except ImportError:
    # Dependência opcional ausente.
    pass

# Reaproveita o MESMO estilo visual do seletor principal (cores, "hovered",
# etc.) -- assim o navegador de arquivos parece parte do mesmo programa,
# não um widget à parte com visual diferente.
from qobuz_dl.core import como_texto_formatado, pt_style

# O gráfico é gerado como HTML com SVG embutido (ver _gerar_grafico_html
# abaixo), não como PNG -- por isso não depende de Pillow. Motivo: um PNG
# é uma imagem estática, "congelada" no momento em que foi gerada; não
# tem como ela reagir ao modo claro/escuro do dispositivo de quem for
# ABRIR o arquivo depois (só saberia o modo de quem gerou, se soubesse
# disso). HTML + CSS resolve isso de verdade via `prefers-color-scheme`,
# que o navegador aplica automaticamente com base no modo do aparelho de
# quem está vendo -- e atualiza sozinho se a pessoa alternar o modo com o
# arquivo já aberto.

_AUDIO_EXTS = inspect_data.AUDIO_EXTS


class _EntradaDiretorio(TypedDict):
    nome: str
    caminho: str
    is_dir: bool


class _EstadoNavegador(TypedDict):
    dir: str
    entradas: list[_EntradaDiretorio]
    cursor: int
    erro: str | None


class _DadosInspecao(TypedDict, total=False):
    tecnico: dict[str, str | int]
    tags: dict[str, str]
    capas: list[str]
    _sample_rate: int
    _duracao_s: float


class _InfoMP3(Protocol):
    sample_rate: int
    channels: int
    length: float
    bitrate: int


def _obter_info_mp3(audio: object) -> _InfoMP3:
    info = getattr(audio, "info", None)
    if info is None:
        raise ValueError("Arquivo MP3 sem informações técnicas de áudio.")
    return cast(_InfoMP3, info)


def _detectar_pasta_padrao() -> str:
    """
    Decide de onde o navegador de arquivos deve abrir quando o usuário NÃO
    digita uma pasta -- olhando pra que tipo de dispositivo/SO está
    rodando o programa, não só assumindo o diretório atual.

    Segue a MESMA convenção de detecção de iOS já usada em
    `utils.get_config_paths()` (variável de ambiente QOBUZ_DL_IOS_HOME
    como override manual, depois o padrão "Containers/Data/Application"
    no $HOME pra detectar a-Shell/iOS automaticamente) -- pra não ter duas
    lógicas diferentes de "isso aqui é iOS?" no mesmo projeto.

    Ordem de prioridade:
        1. QOBUZ_DL_IOS_HOME (override manual, igual ao resto do projeto)
        2. iOS / a-Shell detectado automaticamente -> ~/Documents
        3. Android / Termux detectado automaticamente -> pasta de Música
           do armazenamento compartilhado, se existir
        4. Windows / macOS / Linux (desktop) -> ~/Music (ou ~/Música em
           instalações localizadas em português), se existir
        5. Fallback final -> diretório atual (os.getcwd())

    Cada etapa SÓ é aceita se a pasta realmente existir -- senão cai pra
    próxima da lista, terminando sempre em algo que existe de verdade.
    """
    candidatos = []

    ios_home = os.environ.get("QOBUZ_DL_IOS_HOME")
    if ios_home:
        candidatos.append(ios_home)

    home_dir = os.environ.get("HOME", "")

    # iOS / a-Shell: o próprio a-Shell expõe esse padrão de caminho no
    # $HOME (sandbox de app do iOS); "Documents" é a única pasta que o
    # Arquivos.app do iOS deixa o usuário ver/importar música de fato.
    if "Containers/Data/Application" in home_dir:
        candidatos.append(os.path.join(home_dir, "Documents"))

    # Android / Termux: Termux roda com HOME tipo
    # /data/data/com.termux/files/home, e o armazenamento compartilhado
    # do Android (onde o usuário de fato vê "Música" no gerenciador de
    # arquivos) fica montado à parte, não dentro do HOME do Termux.
    if (
        "com.termux" in home_dir
        or os.environ.get("ANDROID_ROOT")
        or os.environ.get("ANDROID_DATA")
    ):
        candidatos.append("/storage/emulated/0/Music")
        candidatos.append("/sdcard/Music")
        candidatos.append(os.path.join(home_dir, "storage", "music"))

    # Windows / macOS / Linux "de mesa": ~/Music é o nome convencional em
    # instalações em inglês; ~/Música cobre o caso comum de SO
    # localizado em português (o nome real da pasta varia por idioma do
    # sistema, então tentamos as duas grafias mais prováveis).
    candidatos.append(os.path.join(home_dir or os.path.expanduser("~"), "Music"))
    candidatos.append(os.path.join(home_dir or os.path.expanduser("~"), "Música"))

    for candidato in candidatos:
        if candidato and os.path.isdir(candidato):
            return candidato

    # Nada acima existe -- cai pro HOME (se existir) e por fim pro
    # diretório atual, igual ao comportamento anterior.
    if home_dir and os.path.isdir(home_dir):
        return home_dir
    return os.getcwd()


def _listar_diretorio(caminho: Any) -> Any:
    """
    Lista um diretório pra navegação: subpastas primeiro (ordem alfabética,
    sem contar maiúsc/minúsc), depois arquivos de áudio reconhecidos --
    tudo mais (fotos, .txt, .lrc, arquivos ocultos) fica de fora da lista,
    já que o objetivo aqui é escolher um ARQUIVO DE ÁUDIO pra inspecionar.

    Devolve uma lista de dicts {"nome", "caminho", "is_dir"}. Diretórios
    sem permissão de leitura não derrubam a navegação -- aparecem vazios
    (o usuário só não consegue entrar neles).
    """
    entradas: list[_EntradaDiretorio] = []
    try:
        with os.scandir(caminho) as it:
            brutos = list(it)
    except (PermissionError, FileNotFoundError, NotADirectoryError):
        return entradas

    pastas = sorted(
        (
            e
            for e in brutos
            if e.is_dir(follow_symlinks=False) and not e.name.startswith(".")
        ),
        key=lambda e: e.name.lower(),
    )
    arquivos = sorted(
        (
            e
            for e in brutos
            if e.is_file(follow_symlinks=False)
            and not e.name.startswith(".")
            and e.name.lower().endswith(_AUDIO_EXTS)
        ),
        key=lambda e: e.name.lower(),
    )

    for e in pastas:
        entradas.append({"nome": f"📁 {e.name}/", "caminho": e.path, "is_dir": True})
    for e in arquivos:
        entradas.append({"nome": f"🎵 {e.name}", "caminho": e.path, "is_dir": False})

    return entradas


async def _navegar_arquivos(diretorio_inicial: Any) -> Any:
    """
    Navegador de arquivos em tela cheia. Retorna o caminho do arquivo de
    áudio escolhido, ou None se o usuário cancelou (Esc/Ctrl+C).

    Atalhos (mesmo esquema de core.py._tui_select, ver comentários lá):
        ↑/↓ ou j/k       -- move o cursor
        PageUp/PageDown  -- pula 10 itens
        g / G            -- vai pro primeiro / último item
        1-9              -- pula direto pro item daquela posição
        Enter ou → ou l  -- entra na pasta / escolhe o arquivo sob o cursor
        ← ou h ou Backspace -- volta pra pasta anterior
        Ctrl+C ou Esc    -- cancela (devolve None)
    """
    if Application is None:
        ui.error("prompt_toolkit não está instalado. Rode: pip install prompt_toolkit")
        return None

    estado: _EstadoNavegador = {
        "dir": os.path.abspath(os.path.expanduser(diretorio_inicial)),
        "entradas": [],
        "cursor": 0,
        "erro": None,
    }

    def _recarregar() -> None:
        """Reload the file list in the file browser."""
        estado["entradas"] = _listar_diretorio(estado["dir"])
        estado["cursor"] = min(estado["cursor"], max(0, len(estado["entradas"]) - 1))

    _recarregar()

    bindings = KeyBindings()

    def _mover(delta: Any) -> Any:
        """Move cursor in the file browser."""

        def _fn(event: Any) -> None:
            if estado["entradas"]:
                estado["cursor"] = max(
                    0, min(len(estado["entradas"]) - 1, estado["cursor"] + delta)
                )

        return _fn

    # Setas + j/k -- as duas formas funcionam sempre, sem exigir troca de
    # layout de teclado (importante no teclado físico Bluetooth E no
    # teclado na tela do a-Shell/iSH, que às vezes esconde as setas numa
    # barra extra).
    bindings.add("up")(_mover(-1))
    bindings.add("k")(_mover(-1))
    bindings.add("down")(_mover(1))
    bindings.add("j")(_mover(1))

    @bindings.add("pageup")
    def _(event: Any) -> None:
        if estado["entradas"]:
            estado["cursor"] = max(0, estado["cursor"] - 10)

    @bindings.add("pagedown")
    def _(event: Any) -> None:
        if estado["entradas"]:
            estado["cursor"] = min(len(estado["entradas"]) - 1, estado["cursor"] + 10)

    @bindings.add("g")
    def _(event: Any) -> None:
        estado["cursor"] = 0

    @bindings.add("G")
    def _(event: Any) -> None:
        if estado["entradas"]:
            estado["cursor"] = len(estado["entradas"]) - 1

    def _make_digit_jump(n: Any) -> Any:
        def _fn(event: Any) -> None:
            idx = n - 1
            if estado["entradas"] and idx < len(estado["entradas"]):
                estado["cursor"] = idx

        return _fn

    for _digito in range(1, 10):
        bindings.add(str(_digito))(_make_digit_jump(_digito))

    def _entrar_ou_escolher(event: Any) -> None:
        """Enter directory or select file."""
        if not estado["entradas"]:
            return
        item = estado["entradas"][estado["cursor"]]
        if item["is_dir"]:
            estado["dir"] = item["caminho"]
            estado["cursor"] = 0
            estado["erro"] = None
            _recarregar()
        else:
            event.app.exit(result=item["caminho"])

    bindings.add("enter")(_entrar_ou_escolher)
    bindings.add("right")(_entrar_ou_escolher)
    bindings.add("l")(_entrar_ou_escolher)

    def _voltar(event: Any) -> None:
        """Go back to parent directory."""
        pai = os.path.dirname(estado["dir"].rstrip(os.sep))
        # Já está na raiz do sistema de arquivos (dirname("/") == "/",
        # dirname("C:\\") == "C:\\") -- não tem pra onde voltar.
        if pai and pai != estado["dir"]:
            estado["dir"] = pai
            estado["cursor"] = 0
            estado["erro"] = None
            _recarregar()

    bindings.add("left")(_voltar)
    bindings.add("h")(_voltar)
    bindings.add("backspace")(_voltar)

    @bindings.add("r")
    def _(event: Any) -> None:
        # Força redesenho -- útil se o terminal não reagir sozinho a girar
        # a tela do iPad/iPhone (mesmo atalho do seletor principal).
        _recarregar()
        event.app.invalidate()

    @bindings.add("c-c")
    def _(event: Any) -> None:
        event.app.exit(result=None)

    @bindings.add("escape")
    def _(event: Any) -> None:
        event.app.exit(result=None)

    def get_header_text() -> list[tuple[str, str]]:
        """Generate header text for file browser UI."""
        return [
            ("class:title", "\n === Escolha um arquivo de áudio ===\n\n"),
            ("class:footer", f" 📂 {estado['dir']}\n"),
            ("class:meta", ""),
        ]

    def get_list_text() -> list[tuple[str, str]]:
        """Generate list text for file browser UI."""
        res = []
        if not estado["entradas"]:
            res.append(
                ("class:footer", "\n   (pasta vazia ou sem arquivos de áudio)\n")
            )
            return res

        for i, item in enumerate(estado["entradas"]):
            hovered = i == estado["cursor"]
            estilo = (
                "class:hovered"
                if hovered
                else ("class:item_title" if item["is_dir"] else "")
            )
            prefixo = "▶ " if hovered else "  "
            res.append((estilo, f" {prefixo}{item['nome']}\n"))

        return res

    def get_footer_text() -> list[tuple[str, str]]:
        """Generate footer text for file browser UI."""
        msg = (
            " [↑↓/jk] Mover   [→/l/Enter] Entrar/Escolher   [←/h] Voltar   "
            "[1-9] Ir para   [Esc] Cancelar"
        )
        return [("class:footer", msg + "\n")]

    header_window = Window(
        content=FormattedTextControl(text=como_texto_formatado(get_header_text)),
        dont_extend_height=True,
    )
    list_window = Window(
        content=FormattedTextControl(
            text=como_texto_formatado(get_list_text), focusable=True
        ),
        scroll_offsets=ScrollOffsets(top=2, bottom=2),
        wrap_lines=False,
    )
    footer_window = Window(
        content=FormattedTextControl(text=como_texto_formatado(get_footer_text)),
        dont_extend_height=True,
    )

    layout = Layout(HSplit([header_window, list_window, footer_window]))
    app = Application(
        layout=layout,
        key_bindings=bindings,
        full_screen=True,
        style=pt_style,
        mouse_support=True,
    )

    return await app.run_async()


def _formatar_tamanho(num_bytes: Any) -> str:
    """Format file size in human-readable format."""
    for unidade in ("B", "KB", "MB", "GB"):
        if num_bytes < 1024:
            return f"{num_bytes:.1f} {unidade}" if unidade != "B" else f"{num_bytes} B"
        num_bytes /= 1024
    return f"{num_bytes:.1f} TB"


def _extrair_tudo(caminho: Any) -> Any:
    """
    Extrai TODOS os dados de um arquivo de áudio: informações técnicas do
    stream (codec, sample rate, profundidade de bits, canais, duração,
    bitrate) e CADA tag/campo de metadado presente -- sem selecionar um
    subconjunto: se o campo existe no arquivo, ele aparece aqui.

    Retorna um dict {"tecnico": {...}, "tags": {...}, "capas": [...]}.
    Lança a exceção original se o mutagen não reconhecer o arquivo --
    quem chama decide como reportar isso ao usuário.
    """
    ext = os.path.splitext(caminho)[1].lower()
    dados: _DadosInspecao = {"tecnico": {}, "tags": {}, "capas": []}

    tamanho = os.path.getsize(caminho)
    dados["tecnico"]["Arquivo"] = os.path.basename(caminho)
    dados["tecnico"]["Tamanho"] = _formatar_tamanho(tamanho)
    dados["tecnico"]["Extensão"] = ext.lstrip(".").upper()

    if ext == ".flac":
        from mutagen.flac import FLAC, VCFLACDict

        flac_audio = FLAC(caminho)
        info = flac_audio.info
        dados["tecnico"].update(
            {
                "Codec": "FLAC (lossless)",
                "Sample rate": f"{info.sample_rate} Hz",
                "Profundidade de bits": f"{info.bits_per_sample} bits",
                "Canais": info.channels,
                "Duração": format_duration(info.length),
                "Bitrate médio": (
                    f"{info.bitrate // 1000} kbps" if info.bitrate else "N/A"
                ),
            }
        )
        dados["_sample_rate"] = info.sample_rate
        dados["_duracao_s"] = info.length

        def iterar_tags_flac(tags: object) -> Iterator[tuple[str, object]]:
            if isinstance(tags, VCFLACDict):
                yield from tags
            elif isinstance(tags, list):
                # Compatibilidade com implementações que expõem os pares
                # como lista (e com os objetos de teste do extrator).
                for entrada in tags:
                    if isinstance(entrada, tuple) and len(entrada) == 2:
                        yield str(entrada[0]), entrada[1]

        for chave, valores in iterar_tags_flac(flac_audio.tags):
            atual = dados["tags"].get(chave)
            valor = str(valores)
            dados["tags"][chave] = f"{atual}, {valor}" if atual else valor

        for i, pic in enumerate(flac_audio.pictures, 1):
            dados["capas"].append(
                f"[{i}] {pic.mime}, {pic.width}x{pic.height}, {_formatar_tamanho(len(pic.data))}"
            )

    elif ext == ".mp3":
        from mutagen.id3 import APIC
        from mutagen.mp3 import MP3

        mp3_audio = MP3(caminho)
        info = _obter_info_mp3(mp3_audio)
        dados["tecnico"].update(
            {
                "Codec": "MP3",
                "Sample rate": f"{info.sample_rate} Hz",
                "Canais": info.channels,
                "Duração": format_duration(info.length),
                "Bitrate": f"{info.bitrate // 1000} kbps",
                "Modo": getattr(info, "mode", "N/A"),
            }
        )
        dados["_sample_rate"] = info.sample_rate
        dados["_duracao_s"] = info.length

        mp3_tags: object = mp3_audio.tags
        if isinstance(mp3_tags, Mapping):
            for frame_id, frame in mp3_tags.items():
                if isinstance(frame, APIC):
                    dados["capas"].append(
                        f"[{frame_id}] {getattr(frame, 'mime', 'N/A')}, "
                        f"{_formatar_tamanho(len(getattr(frame, 'data', b'')))}"
                    )
                else:
                    dados["tags"][frame_id] = str(frame)

    else:
        # Formato genérico via mutagen.File (M4A/ALAC, OGG Vorbis, Opus,
        # WAV, AIFF, APE, WavPack...).
        from mutagen import File as MutagenFile

        generic_audio = MutagenFile(caminho)
        if generic_audio is None:
            raise ValueError("Formato de áudio não reconhecido pelo mutagen.")
        info = generic_audio.info
        dados["tecnico"].update(
            {
                "Codec": type(generic_audio).__name__,
                "Sample rate": f"{getattr(info, 'sample_rate', '?')} Hz",
                "Canais": getattr(info, "channels", "?"),
                "Duração": format_duration(info.length),
                "Bitrate": (
                    f"{info.bitrate // 1000} kbps"
                    if getattr(info, "bitrate", None)
                    else "N/A"
                ),
            }
        )
        dados["_sample_rate"] = getattr(info, "sample_rate", 44100)
        dados["_duracao_s"] = info.length

        if generic_audio.tags:
            valor_tag: object

            for chave_tag, valor_tag in generic_audio.tags.items():
                if isinstance(valor_tag, list):
                    texto_tag = ", ".join(str(item) for item in valor_tag)
                else:
                    texto_tag = str(valor_tag)

                dados["tags"][str(chave_tag)] = texto_tag
    return dados


def _checar_genuinidade(
    caminho: Any, sample_rate: Any, duracao_s: Any
) -> dict[str, Any]:
    """Análise espectral opcional: falha dela nunca derruba o `inspect`.

    Sem numpy/ffmpeg ela já degradava com motivo; mas um numpy instalado
    e incompatível (visto no a-Shell: ``TypeError: descriptor '__name__'
    for 'type' objects doesn't apply to
    'numpy._ArrayFunctionDispatcher'`` no meio do cálculo) escapava e
    matava o relatório inteiro. Qualquer exceção do cálculo vira o
    mesmo ``disponivel=False`` com motivo em pt-BR -- arquivo, JSON e
    ``--completo`` saem normalmente, só sem o veredito espectral.
    """
    try:
        return _calcular_genuinidade(caminho, sample_rate, duracao_s)
    except Exception as exc:  # noqa: BLE001 -- heurística opcional degrada
        # Sem exc_info: em `inspect --json --verbose` o handler de log
        # escreve no stdout e o traceback quebraria o JSON (devin #100).
        logger.debug("análise espectral falhou: %s", exc)
        return {
            "disponivel": False,
            "motivo": (
                "Análise espectral indisponível: o 'numpy' instalado "
                f"falhou na análise espectral ({type(exc).__name__}: "
                f"{exc}). O restante do relatório não foi afetado."
            ),
        }


def _calcular_genuinidade(
    caminho: Any, sample_rate: Any, duracao_s: Any
) -> dict[str, Any]:
    """
    Heurística de "isso é genuinamente lossless/hi-res, ou é upsample de
    uma fonte lossy disfarçado de FLAC/hi-res?": decodifica algumas
    janelas do áudio via ffmpeg, roda FFT em cada uma e mede até que
    frequência o espectro realmente tem conteúdo antes de cair no piso de
    ruído -- fontes lossy (MP3/AAC) têm um corte abrupto bem abaixo do
    Nyquist real, mesmo depois de reencodadas pra FLAC/hi-res.

    IMPORTANTE: isso é uma HEURÍSTICA, não uma prova matemática. Masters
    antigos ou gravações com corte natural podem dar falso positivo; um
    transcode de bitrate muito alto pode passar despercebido. Trate como
    um indício forte, não veredito definitivo. O relatório já gera um
    gráfico de resposta em frequência (ver _gerar_grafico_html logo
    logo abaixo); se quiser o espectrograma 2D clássico do ffmpeg por
    fora, pra comparar, o comando manual é:
        ffmpeg -i arquivo.flac -lavfi showspectrumpic=s=1024x512 spec.png
    """
    try:
        import numpy as np
    except ImportError:
        return {
            "disponivel": False,
            "motivo": (
                "Pacote opcional 'numpy' não instalado -- necessário pra "
                "análise espectral. Rode: pip install 'qobuz-dl-ultra[analyze]'"
            ),
        }

    from qobuz_dl.auxiliares.ffmpeg import argv_para

    ffmpeg = encontrar_binario("ffmpeg")
    if not ffmpeg:
        return {
            "disponivel": False,
            "motivo": "ffmpeg não encontrado -- necessário pra decodificar o áudio antes da análise.",
        }

    if not sample_rate or not duracao_s or duracao_s < 3:
        return {
            "disponivel": False,
            "motivo": "Faixa curta demais ou sample rate desconhecido pra uma análise confiável.",
        }

    nyquist = sample_rate / 2
    janela_s = min(6.0, duracao_s / 4)
    espectros = []

    # 4 janelas espalhadas nos primeiros 90% da faixa -- evita fade-in/
    # fade-out (silêncio ou quase-silêncio nas pontas distorceria a média).
    for proporcao_inicio in (0.10, 0.35, 0.60, 0.85):
        inicio = duracao_s * proporcao_inicio
        if inicio + janela_s > duracao_s:
            continue
        try:
            resultado = subprocess.run(
                argv_para(
                    ffmpeg,
                    [
                        "-nostdin",
                        "-v",
                        "error",
                        "-ss",
                        str(inicio),
                        "-t",
                        str(janela_s),
                        "-i",
                        caminho,
                        "-ac",
                        "1",
                        "-f",
                        "f32le",
                        "-",
                    ],
                ),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=30,
            )
        except (subprocess.TimeoutExpired, OSError):
            logger.debug("ffmpeg falhou na janela de %.1fs", inicio, exc_info=True)
            continue
        if resultado.returncode != 0 or not resultado.stdout:
            continue

        amostras = np.frombuffer(resultado.stdout, dtype=np.float32)
        if len(amostras) < 1024:
            continue

        janela_hann = np.hanning(len(amostras))
        espectro = np.abs(np.fft.rfft(amostras * janela_hann))
        espectros.append(espectro)

    if not espectros:
        return {
            "disponivel": False,
            "motivo": "Não foi possível decodificar amostras suficientes pra análise.",
        }

    tamanho_min = min(len(e) for e in espectros)
    media = np.mean([e[:tamanho_min] for e in espectros], axis=0)
    media_db = 20 * np.log10(media + 1e-12)
    freqs = np.linspace(0, nyquist, tamanho_min)

    pico_db = float(np.max(media_db))
    # Piso de ruído estimado pelos últimos 5% da banda (região que, em
    # qualquer fonte real, já é só ruído residual).
    fatia_topo = max(1, tamanho_min // 20)

    # Converte para uma lista pura do Python para evitar o bug do numpy.ma na mediana
    fatia_lista = media_db[-fatia_topo:].tolist()
    if isinstance(fatia_lista, list):
        # Remove eventuais valores NaN ou infinitos para evitar falhas
        fatia_limpa = [x for x in fatia_lista if not (np.isnan(x) or np.isinf(x))]
        if fatia_limpa:
            fatia_limpa.sort()
            mid = len(fatia_limpa) // 2
            piso_db = float(
                fatia_limpa[mid]
                if len(fatia_limpa) % 2 != 0
                else (fatia_limpa[mid - 1] + fatia_limpa[mid]) / 2
            )
        else:
            piso_db = float(np.min(media_db))
    else:
        piso_db = float(np.median(media_db[-fatia_topo:]))

    limiar_db = max(piso_db + 10, pico_db - 60)

    acima = np.where(media_db >= limiar_db)[0]
    corte_hz = float(freqs[acima[-1]]) if len(acima) else 0.0
    proporcao = (corte_hz / nyquist) if nyquist else 0.0

    if proporcao >= 0.90:
        veredito, cor = "genuino", "ok"
        mensagem = "  Espectro ocupa quase toda a banda declarada -- consistente com áudio genuinamente lossless/hi-res."
    elif proporcao >= 0.60:
        veredito, cor = "inconclusivo", "warn"
        mensagem = (
            "  Corte um pouco abaixo do esperado -- pode ser masterização/"
            "gravação real, ou compressão leve. Não é conclusivo sozinho."
        )
    else:
        veredito, cor = "suspeito", "error"
        mensagem = (
            f"  Corte abrupto em ~{corte_hz / 1000:.1f} kHz, bem abaixo dos "
            f"~{nyquist / 1000:.1f} kHz esperados pra {sample_rate} Hz -- "
            "padrão típico de fonte lossy (MP3/AAC) upsampleada pra "
            "parecer lossless/hi-res."
        )

    return {
        "disponivel": True,
        "veredito": veredito,
        "cor": cor,
        "mensagem": mensagem,
        "corte_hz": corte_hz,
        "nyquist_hz": nyquist,
        "proporcao": proporcao,
        # Dados brutos do espectro médio, em listas Python puras (não
        # arrays numpy) -- pra quem for desenhar o gráfico não precisar
        # depender de numpy de novo lá na frente.
        "freqs_hz": freqs.tolist(),
        "media_db": media_db.tolist(),
        "piso_db": piso_db,
        "limiar_db": limiar_db,
        "pico_db": pico_db,
    }


# --------------------------------------------------------------------------
# Paleta inspirada na linguagem visual da Nothing (preto/branco + um único
# vermelho de destaque, grid de pontinhos lembrando os componentes expostos
# do design deles) -- NÃO usa o logo, a fonte "NType" ou qualquer asset
# registrado da marca; é só a mesma ideia de "poucas cores, grid de pontos,
# tudo em caixa alta monoespaçada" aplicada a um gráfico técnico.
#
# As cores abaixo são o modo ESCURO (usado como valor inicial/`:root` no
# CSS); o modo claro é definido só como um bloco `@media
# (prefers-color-scheme: light)` que sobrescreve essas mesmas variáveis --
# ver _gerar_grafico_html() logo abaixo.
# --------------------------------------------------------------------------
_CSS_VARS_ESCURO = {
    "--cor-fundo": "#0a0a0a",
    "--cor-texto": "#f5f5f5",
    "--cor-destaque": "#e4182b",
    "--cor-secundario": "#9a9a9a",
    "--cor-grade": "#333333",
    "--cor-hachura": "#3a1216",
    "--cor-painel-fundo": "#141414",
}
_CSS_VARS_CLARO = {
    "--cor-fundo": "#fafaf8",
    "--cor-texto": "#141414",
    "--cor-destaque": "#c81023",
    "--cor-secundario": "#6e6e6e",
    "--cor-grade": "#dedede",
    "--cor-hachura": "#ffd6d9",
    "--cor-painel-fundo": "#f1f1ef",
}


def _suavizar(valores: Any, janela: int = 11) -> Any:
    # Média móvel simples -- a curva crua do FFT é serrilhada demais pra
    # quem não é engenheiro de áudio enxergar o que importa (o formato
    # geral e onde o corte acontece). Suavizar deixa só o essencial
    # visível, sem mudar a conclusão (o corte continua no mesmo lugar).
    """Smooth pixel array for cover art display."""
    n = len(valores)
    if janela <= 1 or n == 0:
        return list(valores)
    metade = janela // 2
    return [
        sum(valores[max(0, i - metade) : min(n, i + metade + 1)])
        / len(valores[max(0, i - metade) : min(n, i + metade + 1)])
        for i in range(n)
    ]


def _esc(txt: Any) -> str:
    # Escapa texto antes de embutir em HTML/SVG -- o nome da faixa vem
    # do nome do arquivo do usuário, que pode ter "&", "<", ">" etc.
    """Escape HTML special characters."""
    import html

    return html.escape(str(txt), quote=True)


def _gerar_grafico_html(caminho_audio: Any, genuinidade: Any) -> Any:
    """
    Gera um gráfico de resposta em frequência como um arquivo HTML
    autocontido (SVG embutido, CSS embutido, sem dependências externas
    nem JavaScript) -- no lugar de uma imagem PNG estática.

    POR QUÊ HTML E NÃO PNG: um PNG é "congelado" no instante em que foi
    gerado -- não existe forma de uma imagem estática reagir ao modo
    claro/escuro do dispositivo de quem for ABRIR o arquivo depois (na
    melhor das hipóteses, só saberia o modo de quem gerou o arquivo).
    HTML + CSS resolve isso de verdade: o navegador aplica a media query
    `prefers-color-scheme` com base no modo do APARELHO DE QUEM ESTÁ
    VENDO, e atualiza sozinho, ao vivo, se a pessoa alternar o modo do
    sistema com o arquivo já aberto -- sem precisar gerar o arquivo de
    novo.

    Como bônus, texto em HTML/SVG é renderizado pela fonte do sistema do
    navegador, então acentos e travessão funcionam sem o problema de
    fonte de fallback que existia na versão em PNG (Pillow, sem uma TTF
    disponível no dispositivo, caía numa fonte bitmap sem esses glifos).

    Mesma ideia visual da versão anterior: manchete em português simples
    com a conclusão, curva suavizada, área "morta" (do corte até o
    Nyquist esperado) destacada com hachura, seta apontando pro ponto do
    corte, linha de referência do limite da audição humana (~20kHz), e
    um parágrafo explicando o que aquele padrão significa.

    Salva como "<nome-da-faixa>-spec.html" na MESMA pasta do arquivo de
    áudio (confirmado via os.path.dirname(caminho_audio) -- nunca em
    outro lugar). Devolve o caminho do HTML gerado, ou None se os dados
    do espectro não estiverem disponíveis.
    """
    if not genuinidade.get("disponivel") or not genuinidade.get("freqs_hz"):
        return None

    freqs = genuinidade["freqs_hz"]
    media_db = _suavizar(genuinidade["media_db"])
    nyquist_hz = genuinidade["nyquist_hz"]
    corte_hz = genuinidade["corte_hz"]
    piso_db = genuinidade["piso_db"]
    pico_db = genuinidade["pico_db"]
    veredito = genuinidade["veredito"]
    corte_khz = corte_hz / 1000
    nyquist_khz = nyquist_hz / 1000
    nome_faixa = os.path.splitext(os.path.basename(caminho_audio))[0]

    largura = 1200
    margem_esq, margem_dir = 70, 40
    y0, y1 = 190, 560
    x0, x1 = margem_esq, largura - margem_dir

    db_min = piso_db - 10
    db_max = pico_db + 5

    def _x_px(hz: Any) -> float:
        """Calculate X position for cover art pixels."""
        return x0 + (hz / nyquist_hz) * (x1 - x0) if nyquist_hz else x0

    def _y_px(db: Any) -> float:
        """Calculate Y position for cover art pixels."""
        db_clamp = max(db_min, min(db_max, db))
        return y1 - (db_clamp - db_min) / (db_max - db_min) * (y1 - y0)

    # -- Manchete e explicação, adaptadas ao veredito --------------------
    manchete = {
        "genuino": "Este arquivo parece genuinamente Hi-Res / lossless",
        "inconclusivo": "Não dá pra confirmar com certeza -- resultado inconclusivo",
        "suspeito": "Este arquivo provavelmente NÃO é o Hi-Res genuíno que alega ser",
    }[veredito]
    explicacao = {
        "genuino": (
            f"O som continua até perto do limite máximo esperado ({nyquist_khz:.1f}kHz)",
            "sem nenhum degrau abrupto no meio do caminho.",
            "Isso é consistente com uma fonte genuinamente lossless/Hi-Res.",
            "Na prática: vale a pena manter esse arquivo na qualidade que está.",
        ),
        "inconclusivo": (
            f"O corte em {corte_khz:.1f}kHz está um pouco abaixo do esperado",
            f"({nyquist_khz:.1f}kHz), mas não o suficiente pra ter certeza sozinho.",
            "Pode ser uma gravação/masterização real, ou uma compressão leve.",
            "Na prática: não dá pra cravar upsample só com este teste -- se quiser",
            "mais certeza, compare com outra fonte da mesma faixa.",
        ),
        "suspeito": (
            f"O som para de repente em {corte_khz:.1f}kHz, bem abaixo dos",
            f"{nyquist_khz:.1f}kHz que esse arquivo deveria ter.",
            "Isso é o padrão clássico de um MP3/AAC comprimido, convertido",
            "depois pra parecer um FLAC/Hi-Res.",
            "Na prática: baixar em qualidade maior não vai trazer mais detalhe",
            "sonoro real aqui -- só ocupa mais espaço.",
        ),
    }[veredito]
    veredito_txt = {
        "genuino": "GENUÍNO",
        "inconclusivo": "INCONCLUSIVO",
        "suspeito": "SUSPEITO",
    }[veredito]

    saiba_mais = (
        (
            "O que significa \u201clossless\u201d e \u201clossy\u201d?",
            "Lossless (FLAC, ALAC, WAV) guarda o áudio sem descartar nenhuma "
            "informação do original. Lossy (MP3, AAC) descarta partes do som pra "
            "ocupar menos espaço -- geralmente as frequências mais agudas, que "
            "são as primeiras a serem cortadas.",
        ),
        (
            "O que é a \u201cfrequência de corte\u201d e o \u201cNyquist esperado\u201d?",
            "Todo áudio digital tem um limite teórico de frequência que consegue "
            "representar: a frequência de Nyquist, que é metade da taxa de "
            "amostragem (sample rate). Um arquivo de 48kHz, por exemplo, pode "
            "conter som até 24kHz. A \u201cfrequência de corte\u201d é onde o som DE "
            "VERDADE para de existir no arquivo -- se for bem menor que o "
            "Nyquist esperado, é sinal de que o conteúdo original já tinha "
            "menos informação do que o arquivo promete ter.",
        ),
        (
            "Por que alguém faria upsample e disfarçaria um arquivo?",
            "Converter um MP3 de baixa qualidade pra FLAC não adiciona nenhuma "
            "informação nova -- só reempacota o mesmo som (incluindo os cortes "
            "e perdas que já existiam) num formato que parece Hi-Res. Isso é "
            "feito às vezes pra vender ou distribuir arquivos como se fossem de "
            "qualidade maior do que realmente são.",
        ),
        (
            "Como esse teste funciona, exatamente?",
            "O inspetor decodifica pedaços do áudio, roda uma FFT (Transformada "
            "Rápida de Fourier) em cada um, e mede a energia média em cada "
            "frequência. Depois procura o ponto onde essa energia cai "
            "abruptamente pro nível de ruído de fundo -- esse é o \u201ccorte\u201d. "
            "É uma HEURÍSTICA, não uma prova matemática: masterizações antigas "
            "ou gravações com corte natural podem dar falso positivo, e um "
            "upsample de bitrate muito alto pode passar despercebido.",
        ),
    )

    # -- Elementos SVG: grade, hachura, curva, linhas de referência -------
    partes_svg = []

    px_corte = _x_px(corte_hz)
    if genuinidade["proporcao"] < 0.98:
        partes_svg.append(
            f'<rect x="{px_corte:.1f}" y="{y0}" width="{x1 - px_corte:.1f}" '
            f'height="{y1 - y0}" fill="url(#hachura)" '
            f'stroke="var(--cor-destaque)" stroke-width="1"/>'
        )

    passo_khz = 2000
    hz_atual = 0
    while hz_atual <= nyquist_hz:
        px = _x_px(hz_atual)
        partes_svg.append(
            f'<line x1="{px:.1f}" y1="{y0}" x2="{px:.1f}" y2="{y1}" '
            f'stroke="var(--cor-grade)" stroke-width="1" stroke-dasharray="1,5"/>'
        )
        partes_svg.append(
            f'<text x="{px - 16:.1f}" y="{y1 + 22}" class="rotulo-pequeno">'
            f"{hz_atual / 1000:.0f}kHz</text>"
        )
        hz_atual += passo_khz

    partes_svg.append(
        f'<rect x="{x0}" y="{y0}" width="{x1 - x0}" height="{y1 - y0}" '
        f'fill="none" stroke="var(--cor-secundario)" stroke-width="1"/>'
    )
    partes_svg.append(
        f'<text x="8" y="{y0 - 4}" class="rotulo-pequeno">MAIS SOM</text>'
    )
    partes_svg.append(
        f'<text x="8" y="{y1 + 16}" class="rotulo-pequeno">MENOS SOM</text>'
    )

    if 0 < 20000 < nyquist_hz * 1.02:
        px_20k = _x_px(20000)
        partes_svg.append(
            f'<line x1="{px_20k:.1f}" y1="{y0}" x2="{px_20k:.1f}" y2="{y1}" '
            f'stroke="var(--cor-secundario)" stroke-width="1" stroke-dasharray="2,4"/>'
        )
        partes_svg.append(
            f'<text x="{px_20k - 90:.1f}" y="{y0 - 10}" class="rotulo-pequeno">'
            f"LIMITE DA AUDIÇÃO HUMANA</text>"
        )

    pontos = " ".join(
        f"{_x_px(f):.1f},{_y_px(db):.1f}"
        for f, db in zip(freqs, media_db)
        if f <= nyquist_hz
    )
    partes_svg.append(
        f'<polyline points="{pontos}" fill="none" stroke="var(--cor-destaque)" '
        f'stroke-width="2.5" stroke-linejoin="round"/>'
    )

    partes_svg.append(
        f'<line x1="{px_corte:.1f}" y1="{y0}" x2="{px_corte:.1f}" y2="{y1}" '
        f'stroke="var(--cor-texto)" stroke-width="1.5" stroke-dasharray="4,5"/>'
    )
    idx_corte = min(range(len(freqs)), key=lambda i: abs(freqs[i] - corte_hz))
    y_curva_no_corte = _y_px(media_db[idx_corte])
    label_y = max(y0 + 30, y_curva_no_corte - 55)
    # Estimativa simples de largura de texto (monoespaçado, ~8.4px por
    # caractere em 14px de fonte) -- só pra decidir de que lado da linha
    # o rótulo cabe sem vazar da imagem, igual fazíamos com
    # multiline_textbbox no Pillow.
    texto_corte_linha1 = "AQUI O SOM PARA"
    largura_estimada = len(texto_corte_linha1) * 8.4
    if px_corte + 14 + largura_estimada > x1:
        label_x = px_corte - 14 - largura_estimada
        ancora = "start"
    else:
        label_x = px_corte + 14
        ancora = "start"
    partes_svg.append(
        f'<text x="{label_x:.1f}" y="{label_y:.1f}" text-anchor="{ancora}" '
        f'class="rotulo-corte">AQUI O SOM PARA'
        f'<tspan x="{label_x:.1f}" dy="18">({corte_khz:.1f}kHz)</tspan></text>'
    )
    origem_x = label_x + largura_estimada / 2
    partes_svg.append(
        f'<line x1="{origem_x:.1f}" y1="{label_y + 26:.1f}" x2="{px_corte:.1f}" '
        f'y2="{y_curva_no_corte:.1f}" stroke="var(--cor-texto)" stroke-width="1"/>'
    )
    partes_svg.append(
        f'<polygon points="{px_corte:.1f},{y_curva_no_corte:.1f} '
        f"{px_corte - 4:.1f},{y_curva_no_corte - 8:.1f} "
        f'{px_corte + 4:.1f},{y_curva_no_corte - 8:.1f}" fill="var(--cor-texto)"/>'
    )

    def _css(d: Any) -> str:
        """Generate CSS for cover art pixel display."""
        return ";".join(f"{k}:{v}" for k, v in d.items())

    html_doc = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_esc(nome_faixa)} -- Inspetor de Áudio</title>
<style>
  :root {{ {_css(_CSS_VARS_ESCURO)} }}
  @media (prefers-color-scheme: light) {{
    :root {{ {_css(_CSS_VARS_CLARO)} }}
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; padding: 24px 16px 40px;
    background: var(--cor-fundo); color: var(--cor-texto);
    font-family: "Menlo", "SF Mono", "Consolas", "DejaVu Sans Mono", ui-monospace, monospace;
  }}
  .container {{ max-width: 1200px; margin: 0 auto; }}
  h1 {{
    font-size: 1.6rem; margin: 0 0 4px; color: var(--cor-destaque);
    text-transform: none;
  }}
  .veredito-suspeito h1 {{ color: var(--cor-destaque); }}
  .veredito-genuino h1 {{ color: var(--cor-texto); }}
  .veredito-inconclusivo h1 {{ color: var(--cor-secundario); }}
  .subtitulo {{ color: var(--cor-secundario); font-size: 0.85rem; margin: 0 0 14px; }}
  .regua {{ border: none; border-top: 2px solid var(--cor-destaque); margin: 0 0 14px; }}
  .intro {{ color: var(--cor-secundario); font-size: 0.85rem; line-height: 1.5; margin: 0 0 18px; }}
  svg {{ width: 100%; height: auto; display: block; }}
  .rotulo-pequeno {{ fill: var(--cor-secundario); font-size: 12px; }}
  .rotulo-corte {{ fill: var(--cor-texto); font-size: 14px; font-weight: bold; }}
  .painel {{
    border: 1px solid var(--cor-grade); background: var(--cor-painel-fundo);
    border-radius: 4px; padding: 12px 16px; margin: 20px 0; font-size: 0.85rem;
    line-height: 1.7;
  }}
  .painel p:first-child {{ color: var(--cor-texto); margin: 0; }}
  .painel p {{ color: var(--cor-secundario); margin: 0; }}
  .rodape {{ display: flex; align-items: center; gap: 16px; flex-wrap: wrap; }}
  .saiba-mais {{ margin: 20px 0; }}
  .saiba-mais summary {{
    cursor: pointer; font-size: 0.9rem; font-weight: bold; color: var(--cor-texto);
    padding: 4px 0;
  }}
  .saiba-mais summary:hover {{ color: var(--cor-destaque); }}
  details {{
    border: 1px solid var(--cor-grade); border-radius: 4px; padding: 10px 16px;
    margin-bottom: 8px; background: var(--cor-painel-fundo);
  }}
  details > summary {{ list-style: none; }}
  details > summary::-webkit-details-marker {{ display: none; }}
  details > summary::before {{ content: "+ "; color: var(--cor-destaque); }}
  details[open] > summary::before {{ content: "- "; }}
  details p {{
    color: var(--cor-secundario); font-size: 0.85rem; line-height: 1.6;
    margin: 10px 0 0;
  }}
  .badge {{
    display: inline-block; padding: 8px 18px; font-weight: bold; font-size: 1rem;
    border-radius: 3px; border: 1px solid var(--cor-secundario);
  }}
  .badge-suspeito {{ background: var(--cor-destaque); color: var(--cor-fundo); border-color: var(--cor-destaque); }}
  .badge-genuino {{ background: transparent; color: var(--cor-texto); border-color: var(--cor-texto); }}
  .badge-inconclusivo {{ background: transparent; color: var(--cor-secundario); }}
  .proporcao {{ color: var(--cor-secundario); font-size: 0.85rem; }}
  .marca {{ margin-top: 30px; color: var(--cor-grade); font-size: 0.7rem; text-align: right; }}
</style>
</head>
<body class="veredito-{veredito}">
<div class="container">
  <h1>{_esc(manchete)}</h1>
  <p class="subtitulo">{_esc(nome_faixa.upper())}</p>
  <hr class="regua">
  <p class="intro">
    Este gráfico mostra o quanto de som existe em cada frequência -- graves à
    esquerda, agudos à direita. Uma faixa saudável tem som até perto do
    limite da direita, sem um degrau abrupto no meio do caminho.
  </p>
  <svg viewBox="0 0 {largura} {y1 + 40}" xmlns="http://www.w3.org/2000/svg">
    <defs>
      <pattern id="hachura" width="11" height="11" patternTransform="rotate(45)"
               patternUnits="userSpaceOnUse">
        <line x1="0" y1="0" x2="0" y2="11" stroke="var(--cor-hachura)" stroke-width="4"/>
      </pattern>
    </defs>
    {"".join(partes_svg)}
  </svg>
  <div class="painel">
    {"".join(f"<p>{_esc(linha)}</p>" for linha in explicacao)}
  </div>
  <div class="saiba-mais">
    {
        "".join(
            f"<details><summary>{_esc(titulo)}</summary><p>{_esc(corpo)}</p></details>"
            for titulo, corpo in saiba_mais
        )
    }
  </div>
  <div class="rodape">
    <span class="badge badge-{veredito}">{veredito_txt}</span>
    <span class="proporcao">{
        genuinidade["proporcao"] * 100:.0f}% da banda com som de verdade</span>
  </div>
  <p class="marca">QOBUZ-DL INSPECTOR</p>
</div>
</body>
</html>
"""

    destino = os.path.join(os.path.dirname(caminho_audio), f"{nome_faixa}-spec.html")
    with open(destino, "w", encoding="utf-8") as f:
        f.write(html_doc)
    return destino


def _mostrar_autenticidade(caminho: Any, genuinidade: Any) -> None:
    """Painel "AUTENTICIDADE": veredito da heurística espectral + gráfico em HTML."""
    painel = ui.Painel("AUTENTICIDADE (heurística espectral)")
    if genuinidade is None:
        painel.warn("Análise espectral ignorada (--sem-espectro).")
    elif not genuinidade["disponivel"]:
        painel.warn(genuinidade["motivo"])
    else:
        # Tom pela cor do dicionário de genuinidade (verde/amarelo/vermelho)
        tom = {"ok": painel.ok, "warn": painel.warn, "error": painel.error}
        tom[genuinidade["cor"]](genuinidade["mensagem"])
        painel.kv("Corte detectado", f"{genuinidade['corte_hz'] / 1000:.2f} kHz")
        painel.kv("Nyquist esperado", f"{genuinidade['nyquist_hz'] / 1000:.2f} kHz")
        painel.kv("Banda utilizada", f"{genuinidade['proporcao'] * 100:.0f}%")
        painel.rule()
        try:
            destino = _gerar_grafico_html(caminho, genuinidade)
            if destino:
                # Confere que realmente caiu na mesma pasta do áudio,
                # não em outro lugar -- garantia explícita, não só
                # confiança no que a função devolveu.
                assert os.path.dirname(destino) == os.path.dirname(caminho)
                painel.ok(f"Gráfico salvo em '{destino}' (abra no navegador)")
            else:
                painel.warn(
                    "Não havia dados de espectro suficientes pra desenhar o gráfico."
                )
        except Exception as e:
            painel.error(f"Erro ao gerar o gráfico: {e}")
    painel.emit(lead=False)


def _mostrar_capas(capas: Any) -> None:
    painel = ui.Painel(f"CAPAS EMBUTIDAS ({len(capas)})")
    if not capas:
        painel.warn("Nenhuma capa embutida no arquivo.")
    for capa in capas:
        medidas = (
            f"{capa['largura']}x{capa['altura']}" if capa["largura"] else "dimensões ?"
        )
        avisos = []
        if capa["largura"] and min(capa["largura"], capa["altura"]) < (
            inspect_data.MIN_COVER_SIDE
        ):
            avisos.append(f"pequena (< {inspect_data.MIN_COVER_SIDE}px)")
        if capa["quadrada"] is False:
            avisos.append("não quadrada")
        partes = [
            capa["origem"],
            capa["tipo"],
            capa["mime"],
            medidas,
            inspect_data.formatar_tamanho(capa["bytes"]),
        ]
        painel.text(" · ".join(p for p in partes if p))
        if avisos:
            painel.warn("atenção: " + ", ".join(avisos))
    painel.emit(lead=False)


def _mostrar_letras(letras: Any) -> None:
    painel = ui.Painel("LETRAS")
    if letras["embutida"]:
        tipo = "sincronizada" if letras["sincronizada"] else "sem sincronia"
        extra = f" · {letras['linhas']} linhas" if letras["linhas"] else ""
        painel.kv("Letra embutida", f"sim ({tipo}){extra}")
        if letras["previa"]:
            painel.kv("Começa com", letras["previa"])
    else:
        painel.kv("Letra embutida", "não")
    lrc = letras["lrc"]
    if lrc:
        tipo = "sincronizado" if lrc["sincronizada"] else "sem sincronia"
        painel.kv(
            "Arquivo .lrc ao lado",
            f"{lrc['arquivo']} ({tipo}, {lrc['linhas']} linhas)",
        )
    else:
        painel.kv("Arquivo .lrc ao lado", "nenhum")
    if letras.get("campo_traducao"):
        painel.kv("Campo de tradução", f"sim ({letras['campo_traducao']})")
    painel.kv(
        "TTML embutido (LYRICS_TTML)",
        "sim" if letras.get("ttml_embutido") else "não",
    )
    ttml = letras.get("ttml")
    if ttml:
        painel.kv(
            "Arquivo .ttml ao lado",
            f"{ttml['arquivo']} ({ttml['linhas']} linhas)",
        )
    else:
        painel.kv("Arquivo .ttml ao lado", "nenhum")
    painel.emit(lead=False)


def _mostrar_diagnostico(problemas: Any) -> None:
    painel = ui.Painel("DIAGNÓSTICO")
    if not problemas:
        painel.ok("Nada a corrigir: tags, IDs do Qobuz e capa estão completos.")
    else:
        for problema in problemas:
            painel.warn(problema["rotulo"])
            painel.detail(problema["dica"], indent=2)
        painel.detail(
            "Comando: qobuz-dl tags --dry-run PASTA (simula; depois sem --dry-run)"
        )
    painel.emit(lead=False)


def _mostrar_ffmpeg(detalhes: Any) -> None:
    painel = ui.Painel("INTEGRIDADE E VOLUME (ffmpeg)")
    integ = detalhes.get("integridade") or {}
    if integ.get("ok") is True:
        painel.ok("Áudio íntegro: decodificado por inteiro, sem erros.")
    elif integ.get("ok") is False:
        painel.error("Problema ao decodificar o áudio:")
        painel.detail(integ.get("mensagem") or "erro desconhecido", indent=2)
    else:
        painel.warn(
            f"Integridade não verificada: {integ.get('mensagem', 'sem ffmpeg')}."
        )
    volume = detalhes.get("volume")
    if not volume:
        painel.warn("Não foi possível medir o volume (ffmpeg ausente ou sem resumo).")
        painel.emit(lead=False)
        return
    if volume.get("integrado_lufs") is not None:
        painel.kv("Volume integrado", f"{volume['integrado_lufs']:.1f} LUFS")
    if volume.get("faixa_dinamica_lu") is not None:
        painel.kv("Faixa dinâmica (LRA)", f"{volume['faixa_dinamica_lu']:.1f} LU")
    pico = volume.get("pico_dbfs")
    if pico is not None:
        painel.kv("Pico (true peak)", f"{pico:.1f} dBFS")
        if pico >= -0.05:
            painel.warn(
                "Pico em 0 dBFS: o áudio pode ter clipping (distorção por volume)."
            )
    painel.emit(lead=False)


def _eh_url(valor: Any) -> bool:
    texto = str(valor).strip()
    return texto.startswith(("http://", "https://")) and not any(
        c.isspace() for c in texto
    )


def _mostrar_links(links: list) -> None:
    """Painel LINKS fechado, igual ao tidal: link dentro do retângulo.

    Cada link tem o rótulo legível em accent e a URL quebrada
    visualmente para a linha de baixo dentro do retângulo, sem vazar
    da borda e sem alargar o painel: cada segmento visual é um OSC 8
    com a URI inteira e o mesmo ``id``, então clicar em qualquer
    pedaço abre o endereço inteiro -- um link só (ponte local
    ``ui/links.py``, até o ultra-core publicar a primitiva). Sem
    cor/TTY, texto puro com a URL inteira.
    """
    if not links:
        return
    ap = ui.apresentacao()
    _emitir_bloco(painel_links(ap, links))


def _emitir_bloco(linhas: list) -> None:
    """Emite o bloco com o respiro final dos demais painéis do relatório."""
    if not linhas:
        return
    ui.apresentacao().emitir(linhas)
    ui.emit("")


_ROTULOS_LINK_TAG = {
    "qobuz_app_track_url": "Faixa no Qobuz",
    "qobuz app (faixa)": "Faixa no Qobuz",
    "qobuz_app_album_url": "Álbum no Qobuz",
    "qobuz app (álbum)": "Álbum no Qobuz",
    "qobuz_album_url": "Álbum no Qobuz",
    "qobuz_app_artist_url": "Artista no Qobuz",
    "qobuz app (artista)": "Artista no Qobuz",
    "apple_music_track_url": "Faixa na Apple Music",
    "apple music (faixa)": "Faixa na Apple Music",
    "apple_music_album_url": "Álbum na Apple Music",
    "apple music (álbum)": "Álbum na Apple Music",
}


def _rotulo_link_tag(chave: Any) -> str:
    """Rótulo legível da tag de link (o mesmo do relatório agrupado)."""
    nome = str(chave).strip()
    baixa = nome.lower()
    for prefixo in ("txxx:", "wxxx:"):
        if baixa.startswith(prefixo):
            baixa = baixa[len(prefixo) :]
            break
    return _ROTULOS_LINK_TAG.get(baixa, nome)


def _mostrar_detalhes(detalhes: Any) -> None:
    """Relatório completo organizado em painéis (tags por assunto, capas, letras...)."""
    arquivo = ui.Painel("INSPETOR DE ÁUDIO")
    for chave, valor in detalhes["tecnico"].items():
        arquivo.kv(chave, valor)
    arquivo.kv("Campos de tag", len(detalhes["tags"]))
    arquivo.emit(lead=True)
    # Links (o grupo "LINKS" e qualquer URL solta em outro grupo, como a
    # URL do álbum) saem no painel LINKS fechado, clicáveis via OSC 8.
    links: list = []
    for titulo, itens in detalhes["grupos"]:
        if "LINKS" in titulo:
            links.extend(itens)
            _mostrar_links(links)
            links = []
            continue
        if titulo == "COMMENT":
            # COMMENT destrinchado: cada parte na sua linha, rótulo em
            # accent, links em linhas próprias clicáveis inteiros.
            ap = ui.apresentacao()
            _emitir_bloco(painel_comentario(ap, itens))
            continue
        grupo = ui.Painel(titulo)
        for rotulo, valor in itens:
            if _eh_url(valor):
                links.append((rotulo, valor))
            else:
                grupo.kv(str(rotulo), valor)
        if grupo:
            grupo.emit(lead=False)
    if links:
        _mostrar_links(links)
    if not detalhes["tags"]:
        ui.Painel("TAGS").detail("(nenhuma tag encontrada no arquivo)").emit(lead=False)
    _mostrar_capas(detalhes["capas"])
    _mostrar_letras(detalhes["letras"])
    _mostrar_diagnostico(detalhes["problemas"])
    if "integridade" in detalhes:
        _mostrar_ffmpeg(detalhes)


def _mostrar_relatorio(
    caminho: Any, dados: Any, genuinidade: Any, detalhes: Any = None
) -> None:
    """Display full tag report for audio file.

    `detalhes` (de `inspect_data.ler_arquivo`) traz o relatório organizado; sem
    ele, mostra o formato simples (todas as tags numa lista só).
    """
    if detalhes is not None:
        _mostrar_detalhes(detalhes)
        _mostrar_autenticidade(caminho, genuinidade)
        return

    arquivo = ui.Painel("INSPETOR DE ÁUDIO")
    for chave, valor in dados["tecnico"].items():
        arquivo.kv(chave, valor)
    arquivo.emit(lead=True)

    tags = ui.Painel(f"TAGS ({len(dados['tags'])} campos)")
    links: list = []
    comentario: list = []
    if dados["tags"]:
        for chave, valor in dados["tags"].items():
            if str(chave).strip().lower().split(":")[0] in (
                "comment",
                "description",
                "comm",
                "©cmt",
            ):
                # COMMENT nunca é bloco único: destrinchado, cada parte
                # na sua linha e link inteiro clicável (painel próprio).
                comentario.extend(inspect_data.destrinchar_comentario(valor))
            elif _eh_url(valor):
                # URL não é par comum do painel de tags (quebraria no
                # meio sem ser clicável): vai para o painel LINKS.
                links.append((_rotulo_link_tag(chave), valor))
            else:
                tags.kv(str(chave), valor)
    else:
        tags.detail("(nenhuma tag encontrada no arquivo)")
    if tags:
        tags.emit(lead=False)
    _mostrar_links(links)
    if comentario:
        ap = ui.apresentacao()
        _emitir_bloco(painel_comentario(ap, comentario))

    if dados["capas"]:
        capas = ui.Painel(f"CAPAS EMBUTIDAS ({len(dados['capas'])})")
        for capa in dados["capas"]:
            capas.text(capa)
        capas.emit(lead=False)

    _mostrar_autenticidade(caminho, genuinidade)


def _json_autenticidade(genuinidade: Any) -> Any:
    if not genuinidade:
        return None
    chaves = ("disponivel", "motivo", "cor", "mensagem", "corte_hz", "nyquist_hz")
    saida = {k: genuinidade[k] for k in chaves if k in genuinidade}
    if "proporcao" in genuinidade:
        saida["proporcao"] = float(genuinidade["proporcao"])
    return saida


def _imprimir_json(dados: Any) -> None:
    # print() direto: a saída tem de ser só o JSON, mesmo com --quiet
    print(json.dumps(dados, ensure_ascii=False, indent=2, default=str))


def _analisar_arquivo(
    caminho: Any, completo: Any, espectro: Any, falar: bool = True
) -> Any:
    """(detalhes, genuinidade) de um arquivo; levanta a exceção se ele é ilegível.

    falar=False: sem mensagens de andamento (para a saída `--json` ficar limpa).
    """
    detalhes = inspect_data.ler_arquivo(caminho)
    if completo:
        if falar:
            ui.step("Decodificando o áudio e medindo o volume (ffmpeg)...")
        inspect_data.completar(detalhes)
    genuinidade = None
    if espectro:
        if falar:
            ui.step("Analisando o espectro de áudio (pode levar alguns segundos)...")
        genuinidade = _checar_genuinidade(
            caminho, detalhes.get("_sample_rate"), detalhes.get("_duracao_s")
        )
    return detalhes, genuinidade


def _inspecionar_pasta(
    pasta: Any, completo: Any, json_saida: Any, auditar: bool = False
) -> int:
    """`inspect PASTA --resumo`: uma entrada por faixa e os totais da pasta.

    Com `auditar`, confere também a qualidade que a pasta e o comentário de cada
    arquivo dizem contra o áudio real (só leitura; ver quality_audit.py).
    """
    arquivos = inspect_data.listar_audios(pasta)
    registros, ilegiveis = [], []
    auditoria_itens = []
    duracao_total, tamanho_total = 0.0, 0
    for caminho in arquivos:
        try:
            detalhes = inspect_data.ler_arquivo(caminho)
        except Exception as exc:  # noqa: BLE001 -- um arquivo ruim não derruba o resumo
            ilegiveis.append((caminho, str(exc).replace(caminho, "arquivo")))
            continue
        if completo:
            detalhes["integridade"] = inspect_data.verificar_integridade(caminho)
        registro = inspect_data.resumo_curto(detalhes)
        registro["caminho"] = os.path.relpath(caminho, pasta)
        if completo:
            registro["integridade"] = detalhes["integridade"]
        registros.append(registro)
        if auditar:
            auditoria_itens.append(
                quality_audit.audit_file(registro["caminho"], detalhes)
            )
        duracao_total += float(detalhes.get("_duracao_s") or 0)
        tamanho_total += os.path.getsize(caminho)

    problemas = Counter(c for r in registros for c in r["problemas"])
    formatos = Counter(f"{r['codec']} {r['qualidade']}".strip() for r in registros)
    corrompidos = [r for r in registros if r.get("integridade", {}).get("ok") is False]
    totais = {
        "arquivos": len(arquivos),
        "legiveis": len(registros),
        "ilegiveis": len(ilegiveis),
        "duracao_s": round(duracao_total),
        "tamanho_bytes": tamanho_total,
        "formatos": dict(formatos),
        "problemas": dict(problemas),
    }
    if completo:
        totais["corrompidos"] = len(corrompidos)

    auditoria = quality_audit.summarize(auditoria_itens) if auditar else None

    if json_saida:
        saida_pasta = {
            "pasta": os.path.abspath(pasta),
            "totais": totais,
            "faixas": registros,
            "ilegiveis": [{"arquivo": c, "erro": e} for c, e in ilegiveis],
        }
        if auditoria is not None:
            saida_pasta["auditoria"] = auditoria
        _imprimir_json(saida_pasta)
        return 0

    resumo = ui.Painel("RESUMO DA PASTA")
    resumo.kv("Pasta", os.path.abspath(pasta))
    resumo.kv("Arquivos de áudio", len(arquivos))
    if not arquivos:
        resumo.warn("Nenhum arquivo de áudio encontrado nesta pasta.")
        resumo.emit(lead=True)
        return 0
    resumo.emit(lead=True)

    ap = ui.apresentacao()
    blocos = []
    for n, registro in enumerate(registros, start=1):
        quem = " — ".join(x for x in (registro["artista"], registro["titulo"]) if x)
        qualidade = registro["qualidade"]
        tecnico = " · ".join(
            x
            for x in (
                registro["codec"],
                qualidade if qualidade != registro["codec"] else "",
                registro["duracao"],
                f"capa {registro['capa']}" if registro["capa"] else "sem capa",
            )
            if x
        )
        corrompido = registro.get("integridade", {}).get("ok") is False
        detalhes_faixa: list = [ui.Par("Formato", tecnico)]
        if corrompido or registro["problemas"]:
            detalhes_faixa.append(ui.Par("Arquivo", registro["caminho"]))
        if corrompido:
            detalhes_faixa.append(
                ui.Par(
                    "Erro", f"corrompido: {registro['integridade']['mensagem'][:120]}"
                )
            )
        if registro["problemas"]:
            rotulos = ", ".join(
                inspect_data.ISSUES[c][0] for c in registro["problemas"]
            )
            detalhes_faixa.append(ui.Par("Atenção", rotulos))
        blocos.append(
            ui.BlocoItem(
                quem or registro["arquivo"],
                status=(
                    "erro"
                    if corrompido
                    else "atencao"
                    if registro["problemas"]
                    else "inalterado"
                ),
                detalhes=detalhes_faixa,
                indice=(n, len(arquivos)),
            )
        )
    for caminho, erro in ilegiveis:
        blocos.append(
            ui.BlocoItem(
                os.path.relpath(caminho, pasta),
                status="erro",
                detalhes=[ui.Par("Erro", f"não foi possível ler ({erro})")],
            )
        )
    if blocos:
        ap.emitir(ap.titulo_secao("Faixas"))
        ui.emit("")
        ap.emitir(ap.blocos_itens(blocos))
        ui.emit("")

    painel_totais = ui.Painel("TOTAIS")
    painel_totais.kv("Faixas lidas", f"{len(registros)} de {len(arquivos)}")
    painel_totais.kv("Duração total", inspect_data.formatar_duracao(duracao_total))
    painel_totais.kv("Tamanho total", inspect_data.formatar_tamanho(tamanho_total))
    for formato, qtd in formatos.most_common():
        painel_totais.kv(formato, f"{qtd} faixa(s)")
    if completo:
        painel_totais.kv("Áudio corrompido", len(corrompidos))
    if not problemas:
        painel_totais.ok("Nenhum problema encontrado nas tags desta pasta.")
    painel_totais.emit(lead=False)
    if problemas:
        faltas = ui.Painel("O QUE FALTA CORRIGIR")
        for codigo, qtd in problemas.most_common():
            faltas.kv(inspect_data.ISSUES[codigo][0], f"{qtd} faixa(s)")
        faltas.detail("Comando: qobuz-dl tags --report PASTA")
        faltas.emit(lead=False)
    if auditoria is not None:
        _mostrar_auditoria(pasta, auditoria)
    return 0


def _mostrar_auditoria(pasta: Any, auditoria: Any) -> None:
    """Caixa de resumo + detalhes da auditoria de qualidade."""
    erradas = auditoria["pastas_erradas"]
    comentarios = auditoria["comentarios_errados"]
    linhas = [("Faixas conferidas", str(auditoria["conferidas"]), "ok")]
    if erradas:
        linhas.append(("Pasta com qualidade errada", str(len(erradas)), "err"))
    if comentarios:
        linhas.append(
            ("Comentários diferentes do áudio", str(len(comentarios)), "warn")
        )
    ui.summary(
        "AUDITORIA DE QUALIDADE",
        linhas,
        subtitle=os.path.basename(pasta.rstrip("/\\")),
        lead=False,
    )
    if not erradas and not comentarios:
        ui.Painel("DETALHES DA AUDITORIA").ok(
            "Pasta e comentários batem com o áudio."
        ).emit(lead=False)
        return
    detalhes = ui.Painel("DETALHES DA AUDITORIA")
    for item in erradas:
        detalhes.error(f"Pasta: {item['pasta_diz']} ({item['pasta'] or '.'})")
        detalhes.detail(f"áudio real: {item['real']}", indent=2)
    for item in comentarios:
        detalhes.warn(item["arquivo"])
        detalhes.detail(f"comentário: {item['comentario']}", indent=2)
        detalhes.detail(f"áudio real: {item['real']}", indent=2)
    if comentarios:
        detalhes.detail("Comando: qobuz-dl tags PASTA")
    detalhes.emit(lead=False)


def abrir_link_do_arquivo(caminho: str, destino: str, abridor: Any = None) -> int:
    """`inspect ARQUIVO --abrir DESTINO`: abre o link gravado no arquivo.

    Usa a tag de link (ou, em arquivo antigo, a linha do COMMENT). Devolve 0 se
    abriu e 1 se faltou o arquivo, o link ou o app/navegador.
    """
    if not os.path.isfile(caminho):
        ui.error(
            "--abrir precisa de um ARQUIVO: qobuz-dl inspect ARQUIVO --abrir qobuz"
        )
        return 1
    try:
        campos = inspect_data.ler_arquivo(caminho)["campos"]
    except Exception as e:  # noqa: BLE001 -- arquivo ilegível: avisa e sai
        ui.error(f"Não foi possível ler esse arquivo: {e}")
        return 1
    url = inspect_data.link_do_arquivo(campos, destino)
    if not url:
        ui.warn(
            f"Este arquivo não tem o link '{destino}'. Rode `qobuz-dl tags` nele "
            "para gravar os links."
        )
        return 1
    if (abridor or link_tags.abrir_url)(url):
        ui.info(f"Aberto: {link_clicavel(url)}")
        return 0
    ui.error(f"Não consegui abrir: {link_clicavel(url)}")
    return 1


async def run_inspector(
    diretorio_inicial: Any = None,
    json_saida: bool = False,
    resumo: bool = False,
    completo: bool = False,
    espectro: bool = True,
    auditar: bool = False,
    abrir: Any = None,
) -> int:
    """
    Ponto de entrada do `qobuz-dl inspect`.

    * sem caminho ou com uma pasta: abre o navegador de arquivos para escolher
      a faixa (com `--resumo` ou `--json`, resume a pasta inteira sem navegador);
    * com um arquivo: inspeciona direto, sem navegador;
    * `--json`: só o JSON na saída; `--completo`: também decodifica o áudio e
      mede o volume com o ffmpeg; `--sem-espectro`: pula a análise espectral.
    """
    # Se nenhum diretório foi informado, detecta a pasta padrão de música
    # de acordo com o dispositivo/SO (ver _detectar_pasta_padrao acima).
    informado = bool(diretorio_inicial)
    from qobuz_dl.downloads.executors import rodar

    if not diretorio_inicial:
        diretorio_inicial = await rodar("scan", _detectar_pasta_padrao)
    diretorio_inicial = os.path.expanduser(str(diretorio_inicial))
    if informado and not await rodar("scan", os.path.exists, diretorio_inicial):
        ui.error(f"Caminho não encontrado: {diretorio_inicial}")
        return 1

    if abrir:
        return abrir_link_do_arquivo(diretorio_inicial, str(abrir))

    if await rodar("scan", os.path.isfile, diretorio_inicial):
        caminho = diretorio_inicial
    else:
        if not os.path.isdir(diretorio_inicial):
            diretorio_inicial = os.getcwd()
        if resumo or json_saida or auditar:
            return _inspecionar_pasta(diretorio_inicial, completo, json_saida, auditar)
        caminho = await _navegar_arquivos(diretorio_inicial)
        if not caminho:
            ui.skip("Nenhum arquivo escolhido.")
            return 0

    if not json_saida:
        ui.step(f"Lendo tags de {os.path.basename(caminho)}...")
    try:
        detalhes, genuinidade = _analisar_arquivo(
            caminho, completo, espectro, falar=not json_saida
        )
    except Exception as e:
        ui.error(f"Não foi possível ler esse arquivo: {e}")
        return 1

    if json_saida:
        saida = inspect_data.para_json(detalhes)
        if espectro:
            saida["autenticidade"] = _json_autenticidade(genuinidade)
        _imprimir_json(saida)
        return 0

    dados = {"tecnico": detalhes["tecnico"], "tags": detalhes["tags"], "capas": []}
    _mostrar_relatorio(caminho, dados, genuinidade, detalhes=detalhes)
    return 0


async def comparar_com_qobuz(client: Any, settings: Any, caminho: Any) -> int:
    """`inspect ARQUIVO --comparar`: o que o `tags` mudaria neste arquivo (só simula).

    Roda o mesmo código do `tags --dry-run` numa cópia temporária do arquivo:
    a biblioteca não é tocada. Precisa de login (o `client` já autenticado).
    """
    import shutil
    import tempfile

    from qobuz_dl.retro_tags import AUDIO_EXTENSIONS, retag_directory

    if not os.path.isfile(caminho):
        ui.error("--comparar precisa de um ARQUIVO de áudio (não de uma pasta).")
        return 1
    if not caminho.lower().endswith(AUDIO_EXTENSIONS):
        ui.error(
            "--comparar só funciona com arquivos FLAC e MP3 (os que o `tags` corrige)."
        )
        return 1
    with tempfile.TemporaryDirectory(prefix="qdl_inspect_") as pasta:
        copia = os.path.join(pasta, os.path.basename(caminho))
        await asyncio.to_thread(shutil.copy2, caminho, copia)
        ui.step("Comparando com o Qobuz (simulação do `tags`, nada será gravado)...")
        await retag_directory(pasta, client, settings, dry_run=True)
    return 0
