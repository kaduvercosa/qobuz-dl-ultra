"""Testa a árvore de decisão de process_retroactive_lyrics_async e o ponto de
entrada inject_lyrics_retroactively (retro_tagger.py).

Tudo que toca rede, disco de áudio ou engine de letras é substituído:
FLAC/ID3 (tags), extract_track_id, inspect_existing_lyrics (estado atual da
letra), fetch_qobuz_lyrics_raw (resposta do Qobuz) e LyricsEngine. O que se
verifica é a DECISÃO: qual status vai pro relatório e o que foi injetado.
"""

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from mutagen import id3

from qobuz_dl import retro_tagger as rt

pytestmark = pytest.mark.unit


def _estado(
    has=False,
    bilingue=False,
    lang=None,
    lrc=False,
    content="letra",
    sync=None,
    source=None,
):
    """Estado atual da letra. `sync`: a letra do arquivo já tem marcas de tempo
    (independente de existir um .lrc ao lado -- `lrc`); se omitido, segue `lrc`
    (nos testes antigos, "tem .lrc" já queria dizer "letra sincronizada").
    `source`: de onde ela veio (None = origem não registrada, arquivo antigo)."""
    if sync is None:
        sync = lrc
    return {
        "has_lyrics": has,
        "is_bilingual": bilingue,
        "is_synced": sync,
        "source": source,
        "content": content if has else "",
        "lrc_exists": lrc,
        "language": lang,
    }


def _orig(lang="pt", sync=True):
    """Resposta do Qobuz. Só letra SINCRONIZADA vale (sync=False = só texto)."""
    linha = {"start": 1.0, "text": "x"} if sync else {"text": "x"}
    return {"original": {"lang": lang, "lines": [linha]}}


class _Engine:
    instancias = []

    def __init__(self, genius_token=None, settings=None):
        self.chamadas = []
        self.fechada = False
        self.sucesso = True
        _Engine.instancias.append(self)

    # Campos extras do retorno (fonte, idioma...) que um teste queira simular.
    extra: dict = {}

    def fetch_and_inject(self, **kwargs):
        self.chamadas.append(kwargs)
        return {"success": self.sucesso, **self.extra}

    def close(self):
        self.fechada = True


class _Cliente:
    def __init__(self, itens=None, erro=None):
        self.itens, self.erro, self.buscas = itens or [], erro, []

    async def search_tracks(self, query, limit=5):
        self.buscas.append(query)
        if self.erro:
            raise self.erro
        return {"tracks": {"items": self.itens}}


@pytest.fixture
def ambiente(tmp_path, monkeypatch):
    """Monta o ambiente e devolve `rodar(**cenario)`."""
    saida = []
    _Engine.instancias = []
    monkeypatch.setattr(rt.ui, "emit", lambda texto="", end="\n": saida.append(texto))
    monkeypatch.setattr(rt, "LyricsEngine", _Engine)

    async def rodar(
        *,
        track_id="100",
        estados=None,
        resposta_orig=None,
        resposta_trad=None,
        target="pt",
        sucesso=True,
        client="padrao",
        arquivo="Artista - Faixa.flac",
        tags=None,
        falhas_qobuz=None,
        force=False,
        dry_run=False,
    ):
        caminho = tmp_path / arquivo
        caminho.write_bytes(b"x")
        fila = list(estados or [_estado()])

        def inspecionar(_, *_a):
            return fila.pop(0) if len(fila) > 1 else fila[0]

        async def buscar_letra(cli, tid, language=None):
            # `falhas_qobuz`: o que a consulta real registraria ao continuar
            # recusada depois dos retries ("limite" ou "indisponivel").
            for chave, quantas in (falhas_qobuz or {}).items():
                for _ in range(quantas):
                    rt._registrar_qobuz(chave)
            return resposta_trad if language else resposta_orig

        monkeypatch.setattr(rt, "extract_track_id", lambda p: track_id)
        monkeypatch.setattr(rt, "inspect_existing_lyrics", inspecionar)
        monkeypatch.setattr(rt, "fetch_qobuz_lyrics_raw", buscar_letra)

        def abrir_flac(p):
            if isinstance(tags, Exception):
                raise tags
            if tags is not None:
                return tags
            return {"TITLE": ["Faixa"], "ARTIST": ["Artista"]}

        monkeypatch.setattr(rt, "FLAC", abrir_flac)
        original_init = _Engine.__init__

        def init(self, *a, **k):
            original_init(self, *a, **k)
            self.sucesso = sucesso

        monkeypatch.setattr(_Engine, "__init__", init)

        settings = SimpleNamespace(
            lyrics_translation_lang=target, lrc_files=True, embed_lyrics=True
        )
        await rt.process_retroactive_lyrics_async(
            str(tmp_path),
            _Cliente() if client == "padrao" else client,
            settings=settings,
            force=force,
            dry_run=dry_run,
        )

    rodar.saida = saida
    # Descrições longas quebram de linha conforme a largura do terminal; a
    # continuação sempre começa com 10 espaços, então rejunta para os testes não
    # dependerem da largura.
    rodar.texto = lambda: " ".join("\n".join(saida).replace("│", " ").split())
    return rodar


def _engine():
    return _Engine.instancias[-1]


# --------------------------------------------------------------------------
# Letra nativa já no idioma alvo
# --------------------------------------------------------------------------
async def test_idioma_alvo_sem_letra_insere_original(ambiente):
    await ambiente(resposta_orig=_orig("pt"))
    assert "Alterada -- letra inserida" in ambiente.texto()
    (chamada,) = _engine().chamadas
    assert chamada["qobuz_translation_response"] is None
    assert chamada["artist"] == "Artista" and chamada["track"] == "Faixa"


async def test_idioma_alvo_letra_em_outro_idioma_e_corrigida(ambiente):
    await ambiente(
        resposta_orig=_orig("pt"), estados=[_estado(has=True, lang="en", lrc=True)]
    )
    assert "Alterada -- letra trocada pela nativa do Qobuz" in ambiente.texto()
    assert len(_engine().chamadas) == 1


async def test_idioma_alvo_texto_simples_vira_sincronizada(ambiente):
    await ambiente(
        resposta_orig=_orig("pt", sync=True),
        estados=[_estado(has=True, lang="pt", lrc=False)],
    )
    assert "texto simples → sincronizada" in ambiente.texto()


async def test_idioma_alvo_ja_correto_nao_altera(ambiente):
    await ambiente(
        resposta_orig=_orig("pt"), estados=[_estado(has=True, lang="pt", lrc=True)]
    )
    assert _engine().chamadas == []
    assert "já presente e em PT" in ambiente.texto()


async def test_idioma_alvo_id_nao_confiavel_nao_sobrescreve(ambiente):
    cliente = _Cliente([{"id": 7, "title": "Faixa", "performer": {"name": "Artista"}}])
    await ambiente(
        track_id=None,
        client=cliente,
        resposta_orig=_orig("pt"),
        estados=[_estado(has=True, lang="en")],
    )
    assert _engine().chamadas == []


async def test_idioma_alvo_falha_ao_inserir(ambiente):
    await ambiente(resposta_orig=_orig("pt"), sucesso=False)
    assert "Erro -- não foi possível gravar a letra" in ambiente.texto()


async def test_idioma_alvo_falha_ao_corrigir(ambiente):
    await ambiente(
        resposta_orig=_orig("pt"),
        estados=[_estado(has=True, lang="en")],
        sucesso=False,
    )
    assert "Falha ao corrigir letra (Qobuz)" in ambiente.texto()


# --------------------------------------------------------------------------
# Qobuz só tem o original (sem tradução)
# --------------------------------------------------------------------------
async def test_sem_traducao_sem_letra_insere_original(ambiente):
    await ambiente(resposta_orig=_orig("en"))
    assert "Letra original (EN) inserida" in ambiente.texto()


async def test_sem_traducao_corrige_idioma_errado(ambiente):
    await ambiente(
        resposta_orig=_orig("en"), estados=[_estado(has=True, lang="fr", lrc=True)]
    )
    assert "Alterada -- letra trocada pela nativa do Qobuz" in ambiente.texto()


async def test_sem_traducao_upgrade_para_sincronizada(ambiente):
    await ambiente(
        resposta_orig=_orig("en", sync=True),
        estados=[_estado(has=True, lang="en", lrc=False)],
    )
    assert "texto simples → sincronizada" in ambiente.texto()


async def test_sem_traducao_letra_ok_nao_altera(ambiente):
    await ambiente(
        resposta_orig=_orig("en"), estados=[_estado(has=True, lang="en", lrc=True)]
    )
    assert _engine().chamadas == []
    assert "sem tradução no Qobuz no momento" in ambiente.texto()


@pytest.mark.parametrize(
    "estados, esperado",
    [
        ([_estado()], "Falha ao inserir letra original"),
        ([_estado(has=True, lang="fr")], "Falha ao corrigir letra original"),
    ],
)
async def test_sem_traducao_falhas(ambiente, estados, esperado):
    await ambiente(resposta_orig=_orig("en"), estados=estados, sucesso=False)
    assert esperado in ambiente.texto()


# --------------------------------------------------------------------------
# Qobuz tem original + tradução
# --------------------------------------------------------------------------
# Tradução sincronizada (só ela vale); `_TRAD_PLANA` não tem marcas de tempo.
_TRAD = {"lines": [{"start": 1.0, "text": "t"}]}
_TRAD_PLANA = {"lines": [{"text": "t"}]}


async def test_bilingue_direto_quando_nao_ha_letra(ambiente):
    await ambiente(resposta_orig=_orig("en"), resposta_trad={"translation": _TRAD})
    (chamada,) = _engine().chamadas
    assert chamada["qobuz_translation_response"] == _TRAD
    assert "Alterada -- letra inserida" in ambiente.texto()


async def test_bilingue_corrige_idioma_errado(ambiente):
    await ambiente(
        resposta_orig=_orig("en"),
        resposta_trad={"translation": _TRAD},
        estados=[_estado(has=True, lang="pt", lrc=True)],
    )
    assert "letra trocada pela versão bilíngue do Qobuz" in ambiente.texto()


async def test_bilingue_upgrade_para_sincronizada(ambiente):
    await ambiente(
        resposta_orig=_orig("en", sync=True),
        resposta_trad={"translation": _TRAD},
        estados=[_estado(has=True, lang="en+pt", lrc=False)],
    )
    assert "texto simples → sincronizada bilíngue" in ambiente.texto()


async def test_letra_existente_nao_bilingue_ganha_traducao(ambiente):
    await ambiente(
        resposta_orig=_orig("en"),
        resposta_trad={"translation": _TRAD},
        estados=[_estado(has=True, lang="en+pt", bilingue=False, lrc=True)],
    )
    assert "tradução adicionada (agora bilíngue)" in ambiente.texto()


async def test_nao_bilingue_com_id_nao_confiavel_e_pulada(ambiente):
    cliente = _Cliente([{"id": 9, "title": "Faixa", "performer": {"name": "Artista"}}])
    await ambiente(
        track_id=None,
        client=cliente,
        resposta_orig=_orig("en"),
        resposta_trad={"translation": _TRAD},
        estados=[_estado(has=True, lang="en+pt", bilingue=False, lrc=True)],
    )
    assert _engine().chamadas == []
    assert "não confiável" in ambiente.texto()


async def test_ja_bilingue_nao_altera(ambiente):
    await ambiente(
        resposta_orig=_orig("en"),
        resposta_trad={"translation": _TRAD},
        estados=[_estado(has=True, lang="en+pt", bilingue=True, lrc=True)],
    )
    assert _engine().chamadas == []
    assert "já possui letra bilíngue completa" in ambiente.texto()


@pytest.mark.parametrize(
    "estados, esperado",
    [
        ([_estado()], "Erro -- não foi possível gravar a letra"),
        ([_estado(has=True, lang="pt")], "Falha ao corrigir para bilíngue"),
        (
            [_estado(has=True, lang="en+pt", bilingue=False, lrc=True)],
            "Falha ao atualizar para bilíngue",
        ),
    ],
)
async def test_bilingue_falhas(ambiente, estados, esperado):
    await ambiente(
        resposta_orig=_orig("en"),
        resposta_trad={"translation": _TRAD},
        estados=estados,
        sucesso=False,
    )
    assert esperado in ambiente.texto()


# --------------------------------------------------------------------------
# Sem resposta do Qobuz -> fallbacks
# --------------------------------------------------------------------------
async def test_fallback_insere_letra_quando_qobuz_nao_tem(ambiente):
    await ambiente(resposta_orig=None, estados=[_estado(), _estado(has=True)])
    assert "letra inserida por outro provedor" in ambiente.texto()
    assert _engine().chamadas[0]["qobuz_lyrics_response"] is None


async def test_fallback_sem_resultado_vira_nao_encontrado(ambiente):
    await ambiente(resposta_orig=None, estados=[_estado()], sucesso=False)
    assert "Atenção -- nenhuma letra encontrada" in ambiente.texto()


async def test_sem_qobuz_mas_com_letra_nao_altera(ambiente):
    await ambiente(resposta_orig=None, estados=[_estado(has=True, sync=True)])
    assert _engine().chamadas == []
    assert "Nenhuma fonte tem tradução sincronizada no idioma alvo" in ambiente.texto()


async def test_sem_client_nao_consulta_qobuz(ambiente):
    await ambiente(client=None, resposta_orig=_orig("pt"))
    assert "sem Track ID" not in ambiente.texto()
    assert _engine().chamadas[0]["qobuz_lyrics_response"] is None


async def test_sem_idioma_alvo_nao_busca_traducao(ambiente):
    await ambiente(resposta_orig=_orig("en"), target="")
    assert "ORIGINAL (Sem traducao forcada)" in ambiente.texto()
    assert "Letra original (EN) inserida" in ambiente.texto()


# --------------------------------------------------------------------------
# Casamento textual quando o arquivo não tem Track ID
# --------------------------------------------------------------------------
async def test_busca_textual_acha_faixa_com_titulo_e_artista(ambiente):
    cliente = _Cliente(
        [
            {"id": 1, "title": "Outra", "performer": {"name": "Outro"}},
            {"id": 55, "title": "Faixa", "performer": {"name": "Artista"}},
        ]
    )
    await ambiente(track_id=None, client=cliente, resposta_orig=_orig("pt"))
    assert cliente.buscas == ["Artista Faixa"]
    assert "Track ID: 55 (achado por busca" in ambiente.texto()


async def test_busca_textual_rejeita_artista_diferente(ambiente):
    cliente = _Cliente(
        [{"id": 1, "title": "Faixa", "performer": {"name": "Totalmente Outro"}}]
    )
    await ambiente(track_id=None, client=cliente, resposta_orig=None)
    assert "sem Track ID" in ambiente.texto()


async def test_busca_textual_com_erro_e_ignorada(ambiente):
    cliente = _Cliente(erro=RuntimeError("rede"))
    await ambiente(track_id=None, client=cliente, resposta_orig=None)
    assert "sem Track ID" in ambiente.texto()


# --------------------------------------------------------------------------
# Leitura de tags, relatório e limpeza
# --------------------------------------------------------------------------
async def test_titulo_cai_para_nome_do_arquivo_sem_tags(ambiente):
    await ambiente(arquivo="Nome do Arquivo.flac", tags={}, resposta_orig=None)
    assert "Nome do Arquivo" in ambiente.texto()


async def test_flac_ilegivel_nao_derruba_o_processamento(ambiente):
    await ambiente(
        arquivo="corrompido.flac", tags=ValueError("corrompido"), resposta_orig=None
    )
    assert "corrompido" in ambiente.texto()


async def test_mp3_le_titulo_artista_e_album_das_tags_id3(ambiente, monkeypatch):
    tags = id3.ID3()
    tags.add(id3.TIT2(encoding=3, text=["Titulo MP3"]))
    tags.add(id3.TPE1(encoding=3, text=["Artista MP3"]))
    tags.add(id3.TALB(encoding=3, text=["Album MP3"]))
    monkeypatch.setattr(rt.id3, "ID3", lambda p: tags)
    await ambiente(arquivo="faixa.mp3", resposta_orig=None)
    assert "Artista MP3 - Titulo MP3" in ambiente.texto()
    assert _engine().chamadas[0]["album"] == "Album MP3"


async def test_arquivos_nao_de_audio_sao_ignorados(ambiente, tmp_path):
    (tmp_path / "capa.jpg").write_bytes(b"x")
    await ambiente(resposta_orig=None)
    assert re.search(r"Arquivos analisados\s*: 1\b", ambiente.texto())


async def test_resumo_conta_atualizacoes(ambiente):
    await ambiente(resposta_orig=_orig("pt"))
    texto = ambiente.texto()
    assert "Resumo:" in texto
    assert re.search(r"Atualizados\s*: 1\b", texto)
    assert re.search(r"letras novas inseridas\s*: 1\b", texto)


def _texto_plano(linhas):
    """Saída sem códigos ANSI e com espaços/quebras normalizados."""
    texto = re.sub(r"\x1b\[[0-9;]*m", "", "\n".join(linhas))
    return " ".join(texto.split())


async def test_engine_e_fechada_mesmo_quando_ocorre_erro(tmp_path, monkeypatch, caplog):
    """Erro numa faixa não derruba a execução: vira FALHA no relatório, a
    engine é fechada e as próximas faixas continuam."""
    _Engine.instancias = []
    (tmp_path / "a.flac").write_bytes(b"x")
    saida = []

    def explode(_, *_a):
        raise RuntimeError("falha inesperada")

    monkeypatch.setattr(rt.ui, "emit", lambda t="", end="\n": saida.append(t))
    monkeypatch.setattr(rt, "LyricsEngine", _Engine)
    monkeypatch.setattr(rt, "extract_track_id", lambda p: None)
    monkeypatch.setattr(rt, "FLAC", lambda p: {})
    monkeypatch.setattr(rt, "inspect_existing_lyrics", explode)

    with caplog.at_level("ERROR", logger="qobuz_dl.retro_tagger"):
        stats = await rt.process_retroactive_lyrics_async(
            str(tmp_path), None, settings=SimpleNamespace()
        )

    assert _engine().fechada
    assert stats["not_found"] == 1
    texto = _texto_plano(saida)
    assert "as próximas continuam: falha inesperada" in texto
    assert re.search(r"Sem letra / com falha\s*: 1\b", texto)
    assert "Falha inesperada ao processar a faixa 1" in caplog.text


async def test_biblioteca_vazia_avisa_e_fecha_a_engine(tmp_path, monkeypatch):
    saida = []
    _Engine.instancias = []
    monkeypatch.setattr(rt.ui, "emit", lambda t="", end="\n": saida.append(t))
    monkeypatch.setattr(rt, "LyricsEngine", _Engine)
    await rt.process_retroactive_lyrics_async(
        str(tmp_path), None, settings=SimpleNamespace()
    )
    assert "Nenhum arquivo .flac/.mp3 encontrado" in "\n".join(saida)
    assert _engine().fechada


# --------------------------------------------------------------------------
# inject_lyrics_retroactively
# --------------------------------------------------------------------------
@pytest.fixture
def espiao(monkeypatch):
    chamadas, saida = [], []

    async def fake(**kwargs):
        chamadas.append(kwargs)

    monkeypatch.setattr(rt, "process_retroactive_lyrics_async", fake)
    monkeypatch.setattr(rt.ui, "emit", lambda t="", end="\n": saida.append(t))
    monkeypatch.setattr(rt.ui, "error", lambda t="": saida.append(str(t)))
    monkeypatch.setattr(rt.ui, "warn", lambda t="": saida.append(str(t)))
    monkeypatch.setattr(rt.ui, "emit_always", lambda t="", end="\n": saida.append(t))
    return SimpleNamespace(chamadas=chamadas, saida=saida)


async def test_inject_usa_pasta_informada(tmp_path, espiao):
    await rt.inject_lyrics_retroactively(
        directory_path=str(tmp_path),
        client="cli",
        genius_token="tok",
        settings=SimpleNamespace(),
    )
    (c,) = espiao.chamadas
    assert c["directory_path"] == str(tmp_path)
    assert c["client"] == "cli" and c["genius_token"] == "tok"


async def test_inject_usa_default_folder_das_settings(tmp_path, espiao):
    await rt.inject_lyrics_retroactively(
        settings=SimpleNamespace(default_folder=str(tmp_path))
    )
    assert espiao.chamadas[0]["directory_path"] == str(tmp_path)


async def test_inject_pasta_inexistente_avisa_e_nao_processa(tmp_path, espiao):
    await rt.inject_lyrics_retroactively(
        directory_path=str(tmp_path / "nao_existe"), settings=SimpleNamespace()
    )
    assert espiao.chamadas == []
    assert "Pasta não encontrada" in "\n".join(espiao.saida)


async def test_inject_expande_til_do_home(tmp_path, espiao, monkeypatch, home_nao_ios):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    (tmp_path / "Musicas").mkdir()
    await rt.inject_lyrics_retroactively(
        directory_path="~/Musicas", settings=SimpleNamespace()
    )
    assert Path(espiao.chamadas[0]["directory_path"]) == tmp_path / "Musicas"


async def test_inject_propaga_erro_apos_avisar(tmp_path, monkeypatch):
    saida = []

    async def explode(**kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(rt, "process_retroactive_lyrics_async", explode)
    monkeypatch.setattr(rt.ui, "emit", lambda t="", end="\n": saida.append(t))
    monkeypatch.setattr(rt.ui, "error", lambda t="": saida.append(str(t)))
    with pytest.raises(RuntimeError, match="boom"):
        await rt.inject_lyrics_retroactively(
            directory_path=str(tmp_path), settings=SimpleNamespace()
        )
    assert "falhou" in "\n".join(saida)


# --------------------------------------------------------------------------
# Letra JÁ sincronizada (de qualquer provedor) não é "texto simples"
# --------------------------------------------------------------------------
# Regressão: o "upgrade para sincronizada" era decidido por "não existe .lrc ao
# lado do áudio", não pelo conteúdo da letra. Uma letra sincronizada de outro
# provedor, embutida na tag e sem .lrc, era tratada como texto simples e
# sobrescrita com o rótulo "UPGRADE -> SYNC".
async def test_ja_sincronizada_no_idioma_alvo_sem_lrc_nao_e_upgrade(ambiente):
    await ambiente(
        resposta_orig=_orig("pt", sync=True),
        estados=[_estado(has=True, lang="pt", lrc=False, sync=True)],
    )
    assert _engine().chamadas == []
    assert "texto simples" not in ambiente.texto()
    assert "Sem alterações" in ambiente.texto()


async def test_ja_sincronizada_sem_traducao_sem_lrc_nao_e_upgrade(ambiente):
    await ambiente(
        resposta_orig=_orig("en", sync=True),
        estados=[_estado(has=True, lang="en", lrc=False, sync=True)],
    )
    assert _engine().chamadas == []
    assert "Sem alterações" in ambiente.texto()


async def test_ja_sincronizada_e_bilingue_sem_lrc_nao_e_sobrescrita(ambiente):
    # O caso que apareceu como "UPGRADE -> SYNC (Original + Tradução)".
    await ambiente(
        resposta_orig=_orig("en", sync=True),
        resposta_trad={"translation": _TRAD},
        estados=[_estado(has=True, lang="en+pt", bilingue=True, lrc=False, sync=True)],
    )
    assert _engine().chamadas == []
    assert "já possui letra bilíngue completa" in ambiente.texto()
    assert "texto simples" not in ambiente.texto()


async def test_sincronizada_de_outro_provedor_ganha_traducao_sem_dizer_que_era_texto(
    ambiente,
):
    await ambiente(
        resposta_orig=_orig("en", sync=True),
        resposta_trad={"translation": _TRAD},
        estados=[_estado(has=True, lang="en", bilingue=False, lrc=False, sync=True)],
    )
    texto = ambiente.texto()
    assert len(_engine().chamadas) == 1
    assert "tradução adicionada (agora bilíngue)" in texto
    assert "texto simples" not in texto
    assert "Antes : sincronizada · EN" in texto


async def test_sincronizada_com_idioma_desconhecido_e_trocada_e_diz_o_motivo(ambiente):
    await ambiente(
        resposta_orig=_orig("pt", sync=True),
        estados=[_estado(has=True, lang="unknown", lrc=False, sync=True)],
    )
    texto = ambiente.texto()
    assert len(_engine().chamadas) == 1
    assert "Alterada -- letra trocada pela nativa do Qobuz" in texto
    assert "Idioma da letra atual não identificado" in texto
    assert "texto simples → sincronizada" not in texto


async def test_qobuz_so_com_texto_simples_nao_vale_e_busca_outras_fontes(ambiente):
    await ambiente(
        resposta_orig=_orig("pt", sync=False),
        estados=[_estado(has=True, lang="pt", lrc=False, sync=False)],
    )
    (chamada,) = _engine().chamadas
    assert chamada["qobuz_lyrics_response"] is None  # a do Qobuz é descartada
    assert chamada["better_than"] is None  # texto simples: qualquer fonte vence


async def test_id_nao_confiavel_nao_sobrescreve_e_explica_o_motivo(ambiente):
    cliente = _Cliente([{"id": 7, "title": "Faixa", "performer": {"name": "Artista"}}])
    await ambiente(
        track_id=None,
        client=cliente,
        resposta_orig=_orig("pt"),
        estados=[_estado(has=True, lang="en")],
    )
    assert _engine().chamadas == []
    # A descrição quebra de linha conforme a largura do terminal: normaliza.
    assert "pulado por segurança" in " ".join(ambiente.texto().split())
    assert "Já presente e em PT" not in ambiente.texto()


# --------------------------------------------------------------------------
# Organização da saída (mesmo padrão do comando `tags`)
# --------------------------------------------------------------------------
async def test_cada_faixa_mostra_o_indice_geral_com_zeros_a_esquerda(
    ambiente, tmp_path
):
    for i in range(11):
        (tmp_path / f"extra{i:02d}.flac").write_bytes(b"x")  # + 1 do fixture = 12
    await ambiente(resposta_orig=None, estados=[_estado(has=True, lang="pt")])
    texto = ambiente.texto()
    indices = re.findall(r"\[(\d+)/12\]", texto)
    assert indices == [f"{n:02d}" for n in range(1, 13)]
    assert "12 arquivo(s) para verificar" in texto


async def test_cabecalho_do_album_sai_uma_vez_por_pasta(ambiente, tmp_path):
    for pasta in ("A", "B"):
        (tmp_path / pasta).mkdir()
        (tmp_path / pasta / "x.flac").write_bytes(b"x")
        (tmp_path / pasta / "y.flac").write_bytes(b"x")
    tags = {
        "TITLE": ["Faixa"],
        "ARTIST": ["Artista"],
        "ALBUM": ["Meu Álbum"],
        "ALBUMARTIST": ["Banda"],
    }
    await ambiente(
        resposta_orig=None, estados=[_estado(has=True, lang="pt")], tags=tags
    )
    texto = ambiente.texto()
    assert texto.count("ÁLBUM") == 3  # A, B e a pasta raiz (o arquivo do fixture)
    assert texto.count("Meu Álbum") == 3
    assert len(re.findall(r"Artista\s*: Banda", texto)) == 3
    # A e B têm 2 faixas; a pasta raiz, 1 (o arquivo do fixture).
    assert len(re.findall(r"Faixas\s*: 2\b", texto)) == 2
    assert len(re.findall(r"Faixas\s*: 1\b", texto)) == 1
    # O nome das faixas usa o artista do ÁLBUM, não o de cada faixa.
    assert "Banda - Faixa" in texto and "Artista - Faixa" not in texto


async def test_mostra_legenda_de_cores_e_destino_da_gravacao(ambiente):
    await ambiente(resposta_orig=None, estados=[_estado(has=True, lang="pt")])
    texto = ambiente.texto()
    assert "Legenda das cores:" in texto
    assert "Gravação : LRC embutida + arquivo .lrc" in texto


async def test_engine_recebe_indice_da_faixa_e_modo_silencioso(ambiente):
    await ambiente(resposta_orig=_orig("pt"))
    (chamada,) = _engine().chamadas
    assert chamada["track_number"] == 1
    assert chamada["quiet"] is True


async def test_bloco_de_faixa_alterada_mostra_antes_e_agora(ambiente, monkeypatch):
    class _EngineDetalhado(_Engine):
        def fetch_and_inject(self, **kwargs):
            super().fetch_and_inject(**kwargs)
            return {
                "success": True,
                "source": "Qobuz",
                "language": "pt",
                "synchronized": True,
                "bilingual": False,
            }

    monkeypatch.setattr(rt, "LyricsEngine", _EngineDetalhado)
    await ambiente(
        resposta_orig=_orig("pt", sync=True),
        estados=[_estado(has=True, lang="pt", lrc=False, sync=False)],
    )
    texto = ambiente.texto()
    assert "Antes : texto simples · PT" in texto
    assert "Agora : sincronizada · PT · via Qobuz" in texto


# --------------------------------------------------------------------------
# Prioridade: Qobuz bilíngue > Qobuz > BiniLyrics > Musixmatch > LRCLIB
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "origem, prioridade",
    # Musixmatch COM traducao (bilingue) vale como o BiniLyrics: prioridade 3.
    [("BiniLyrics", 3), ("Musixmatch", 3), ("LRCLIB", 5)],
)
async def test_letra_de_fonte_inferior_e_trocada_pela_qobuz_bilingue(
    ambiente, monkeypatch, origem, prioridade
):
    monkeypatch.setattr(
        _Engine,
        "extra",
        {
            "source": "Qobuz",
            "language": "en+pt",
            "synchronized": True,
            "bilingual": True,
        },
    )
    await ambiente(
        resposta_orig=_orig("en"),
        resposta_trad={"translation": _TRAD},
        estados=[
            _estado(
                has=True,
                lang="en+pt",
                bilingue=True,
                lrc=True,
                sync=True,
                source=origem,
            )
        ],
        dry_run=True,
    )
    texto = ambiente.texto()
    assert len(_engine().chamadas) == 1
    assert "origem trocada por uma de maior prioridade" in texto
    assert f"via {origem}" in texto  # a origem anterior aparece em "Antes"
    assert "via Qobuz" in texto  # e a nova em "Agora"
    assert f"prioridade {prioridade}" in texto


async def test_binilyrics_sincronizada_perde_para_a_qobuz_sem_traducao(ambiente):
    await ambiente(
        resposta_orig=_orig("en"),
        estados=[
            _estado(has=True, lang="en", lrc=True, sync=True, source="BiniLyrics")
        ],
    )
    assert len(_engine().chamadas) == 1
    assert "origem trocada por uma de maior prioridade" in ambiente.texto()


async def test_qobuz_sem_traducao_ganha_a_traducao_quando_ela_aparece(ambiente):
    await ambiente(
        resposta_orig=_orig("en"),
        resposta_trad={"translation": _TRAD},
        estados=[_estado(has=True, lang="en", lrc=True, sync=True, source="Qobuz")],
    )
    texto = ambiente.texto()
    assert len(_engine().chamadas) == 1
    assert "tradução adicionada (agora bilíngue)" in texto
    assert "origem trocada" not in texto


async def test_qobuz_bilingue_nunca_e_trocada_por_uma_pior(ambiente):
    # O Qobuz agora só tem a original (prioridade 2), mas o arquivo já tem a
    # bilíngue do Qobuz (prioridade 1): fica como está.
    await ambiente(
        resposta_orig=_orig("en"),
        estados=[
            _estado(
                has=True,
                lang="en+pt",
                bilingue=True,
                lrc=True,
                sync=True,
                source="Qobuz",
            )
        ],
    )
    assert _engine().chamadas == []
    assert "Sem alterações" in ambiente.texto()


async def test_traducao_do_qobuz_sem_marcas_de_tempo_nao_vira_bilingue(ambiente):
    await ambiente(
        resposta_orig=_orig("en"), resposta_trad={"translation": _TRAD_PLANA}
    )
    (chamada,) = _engine().chamadas
    assert chamada["qobuz_translation_response"] is None
    assert "sem tradução no Qobuz" in ambiente.texto()


async def test_sem_qobuz_letra_da_lrclib_e_trocada_por_fonte_melhor(ambiente):
    await ambiente(
        resposta_orig=None,
        estados=[_estado(has=True, lang="unknown", sync=True, source="LRCLIB")],
    )
    (chamada,) = _engine().chamadas
    assert chamada["better_than"] == 5  # só consulta fontes melhores que a LRCLIB
    assert chamada["qobuz_lyrics_response"] is None
    assert "origem trocada por uma de maior prioridade" in ambiente.texto()


async def test_sem_qobuz_letra_do_musixmatch_so_aceita_binilyrics(ambiente):
    await ambiente(
        resposta_orig=None,
        estados=[_estado(has=True, lang="unknown", sync=True, source="Musixmatch")],
    )
    (chamada,) = _engine().chamadas
    assert chamada["better_than"] == 4


async def test_sem_qobuz_letra_da_binilyrics_nao_e_tocada(ambiente):
    await ambiente(
        resposta_orig=None,
        estados=[_estado(has=True, lang="en", sync=True, source="BiniLyrics")],
    )
    assert _engine().chamadas == []
    assert "Sem alterações" in ambiente.texto()


async def test_sem_qobuz_sem_fonte_melhor_mantem_a_letra(ambiente):
    await ambiente(
        resposta_orig=None,
        estados=[_estado(has=True, lang="unknown", sync=True, source="LRCLIB")],
        sucesso=False,
    )
    texto = ambiente.texto()
    assert "Sem alterações" in texto
    assert "Nenhuma fonte de maior prioridade que LRCLIB" in texto


async def test_sem_qobuz_texto_simples_aceita_qualquer_fonte_sincronizada(ambiente):
    await ambiente(
        resposta_orig=None, estados=[_estado(has=True, lang="en", sync=False)]
    )
    (chamada,) = _engine().chamadas
    assert chamada["better_than"] is None
    assert "texto simples → sincronizada" in ambiente.texto()


async def test_sem_qobuz_id_nao_confiavel_nao_troca_letra_existente(ambiente):
    await ambiente(
        track_id=None,
        client=None,
        resposta_orig=None,
        estados=[_estado(has=True, lang="unknown", sync=True, source="LRCLIB")],
    )
    assert _engine().chamadas == []


async def test_antes_mostra_a_origem_ou_avisa_que_nao_foi_registrada(ambiente):
    await ambiente(
        resposta_orig=_orig("en"),
        resposta_trad={"translation": _TRAD},
        estados=[_estado(has=True, lang="en", sync=True, source=None)],
    )
    assert "origem não registrada" in ambiente.texto()


async def test_cabecalho_mostra_a_ordem_de_prioridade(ambiente):
    # Cascata real do núcleo, na ordem, e o estado do só-sincronizada.
    await ambiente(resposta_orig=None, estados=[_estado(has=True, sync=True)])
    texto = ambiente.texto()
    assert (
        "Qobuz > LrcRed > BetterLyrics > BiniLyrics > Musixmatch > Unison "
        "> LyricsPlus > SimpMusic > LRCLIB > KuGou > Megalobiz" in texto
    )
    assert "Sincronia : só letra sincronizada" in texto


# --------------------------------------------------------------------------
# Texto simples -> sincronizada: troca, mantém se não achar, não rebaixa
# --------------------------------------------------------------------------
async def test_texto_simples_sem_sincronizada_em_fonte_nenhuma_e_mantido(ambiente):
    await ambiente(
        resposta_orig=_orig("en", sync=False),
        estados=[_estado(has=True, lang="en", sync=False)],
        sucesso=False,
    )
    texto = ambiente.texto()
    assert "Sem alterações" in texto
    assert "nenhuma fonte tem versão sincronizada; mantida como está" in texto


async def test_force_texto_simples_aceita_qualquer_sincronizada(ambiente):
    await ambiente(
        resposta_orig=None,
        estados=[_estado(has=True, lang="en", sync=False)],
        force=True,
    )
    (chamada,) = _engine().chamadas
    assert chamada["better_than"] is None
    assert "texto simples → sincronizada" in ambiente.texto()


async def test_force_letra_boa_sem_qobuz_nao_aceita_fonte_pior(ambiente):
    # BiniLyrics (prioridade 3) com --force e sem Qobuz: o teto é 4
    # (igual/melhor entra, Musixmatch/LRCLIB não rebaixam a boa).
    _Engine.extra = {"source": "BiniLyrics"}
    try:
        await ambiente(
            resposta_orig=None,
            estados=[_estado(has=True, lang="en", sync=True, source="BiniLyrics")],
            force=True,
            dry_run=True,
        )
    finally:
        _Engine.extra = {}
    (chamada,) = _engine().chamadas
    assert chamada["better_than"] == 4
    assert "prioridade igual ou melhor" in ambiente.texto()


async def test_force_sem_fonte_igual_ou_melhor_mantem_a_boa(ambiente):
    await ambiente(
        resposta_orig=None,
        estados=[_estado(has=True, lang="en", sync=True, source="BiniLyrics")],
        force=True,
        sucesso=False,
    )
    texto = ambiente.texto()
    assert "Sem alterações" in texto
    assert "a atual foi mantida" in texto


async def test_force_nao_rebaixa_bilingue_do_qobuz_por_original(ambiente):
    # Existente bilíngue do Qobuz (prioridade 1); agora o Qobuz só tem a
    # original sem tradução: --force não troca por uma pior.
    await ambiente(
        resposta_orig=_orig("en"),
        estados=[
            _estado(has=True, lang="en+pt", bilingue=True, sync=True, source="Qobuz")
        ],
        force=True,
    )
    assert _engine().chamadas == []
    assert "Sem alterações" in ambiente.texto()


async def test_pt_br_aceita_resposta_do_provedor_em_pt(ambiente):
    _Engine.extra = {
        "source": "Musixmatch",
        "language": "en+pt",
        "bilingual": True,
        "synchronized": True,
        "translation_kind": "humana",
    }
    try:
        await ambiente(
            resposta_orig=_orig("en"),
            estados=[_estado(has=True, lang="en", sync=True, source="Qobuz")],
            target="pt-BR",
            dry_run=True,
        )
    finally:
        _Engine.extra = {}

    assert len(_engine().chamadas) == 1
    assert "ganharam a tradução (bilíngue): 1" in ambiente.texto()


async def test_force_bilingue_com_qobuz_tenta_fallback_sem_rebaixar(ambiente):
    _Engine.extra = {
        "source": "Musixmatch",
        "language": "en+pt",
        "bilingual": True,
        "synchronized": True,
        "translation_kind": "humana",
    }
    try:
        await ambiente(
            resposta_orig=_orig("en"),
            estados=[
                _estado(
                    has=True,
                    bilingue=True,
                    lang="en+pt",
                    sync=True,
                    source="Qobuz",
                )
            ],
            force=True,
            dry_run=True,
        )
    finally:
        _Engine.extra = {}

    assert len(_engine().chamadas) == 1
    assert "Sem alterações" in ambiente.texto()


async def test_force_permite_provedor_da_mesma_prioridade(ambiente):
    _Engine.extra = {
        "source": "Musixmatch",
        "language": "en+pt",
        "bilingual": True,
        "synchronized": True,
        "translation_kind": "humana",
    }
    try:
        await ambiente(
            resposta_orig=_orig("en"),
            estados=[
                _estado(
                    has=True,
                    bilingue=True,
                    lang="en+pt",
                    sync=True,
                    source="Musixmatch",
                )
            ],
            force=True,
            dry_run=True,
        )
    finally:
        _Engine.extra = {}

    (chamada,) = _engine().chamadas
    assert chamada["better_than"] == 4


# --------------------------------------------------------------------------
# Qobuz recusando consultas (sobrou limite/indisponibilidade após os retries)
# --------------------------------------------------------------------------
async def test_qobuz_recusou_por_limite_adia_a_faixa_sem_mexer_no_arquivo(ambiente):
    await ambiente(
        resposta_orig=_orig("pt"),
        falhas_qobuz={"limite": 1},
        estados=[_estado(has=True, lang="unknown", sync=True, source="LRCLIB")],
    )
    texto = ambiente.texto()
    assert _engine().chamadas == []  # nada é gravado
    assert "Atenção -- Qobuz indisponível; faixa adiada" in texto
    assert "limite de requisições" in texto
    assert re.search(r"Adiadas \(Qobuz\)\s*: 1\b", texto)
    assert "1 faixa(s) adiada(s)" in texto


async def test_qobuz_indisponivel_tambem_adia(ambiente):
    await ambiente(
        resposta_orig=None,
        falhas_qobuz={"indisponivel": 1},
        estados=[_estado()],  # sem letra: sem o Qobuz, não cai nas outras fontes
    )
    assert _engine().chamadas == []
    assert "ficou indisponível" in ambiente.texto()


async def test_sem_falhas_o_resumo_mostra_zero_adiadas(ambiente):
    await ambiente(resposta_orig=_orig("pt"))
    texto = ambiente.texto()
    assert len(_engine().chamadas) == 1
    assert re.search(r"Adiadas \(Qobuz\)\s*: 0\b", texto)
    assert "adiada(s)" not in texto


# --------------------------------------------------------------------------
# ISRC/UPC: letra certa da gravação exata
# --------------------------------------------------------------------------
def test_hints_le_isrc_upc_e_duracao_das_tags(monkeypatch):
    leitura = SimpleNamespace(
        tags={"ISRC": ["BRX6F1900014"], "BARCODE": ["0060244500000"]},
        duracao_s=213.6,
    )
    monkeypatch.setattr(rt, "leitura_cacheada_ou_none", lambda *a: leitura)
    assert rt._lyrics_lookup_hints("Faixa.flac") == {
        "isrc": "BRX6F1900014",
        "upc": "0060244500000",
        "duration": 214,
    }


async def test_fallback_recebe_isrc_upc_e_duracao(ambiente, monkeypatch):
    monkeypatch.setattr(
        rt,
        "_lyrics_lookup_hints",
        lambda p: {"isrc": "BRX6F1900014", "upc": "0060244500000", "duration": 214},
    )
    await ambiente(
        resposta_orig=_orig("en", sync=False),
        estados=[_estado(has=True, lang="en", sync=False)],
        force=True,
    )
    (chamada,) = _engine().chamadas
    assert chamada["isrc"] == "BRX6F1900014"
    assert chamada["upc"] == "0060244500000"
    assert chamada["duration"] == 214


async def test_force_origem_desconhecida_respeita_provedor_escolhido(ambiente):
    # Sincronizada sem origem registrada + --force: sem rank não há teto
    # inventado; a fonte escolhida pelo usuário pode substituir.
    await ambiente(
        resposta_orig=_orig("en", sync=False),
        estados=[_estado(has=True, lang="en", sync=True, source=None)],
        force=True,
    )
    (chamada,) = _engine().chamadas
    assert chamada["better_than"] is None


async def test_force_musixmatch_bilingue_passa_tipo_traducao(ambiente, monkeypatch):
    class _EngineComTipo(_Engine):
        def fetch_and_inject(self, current_translation_kind="", **kwargs):
            return super().fetch_and_inject(
                current_translation_kind=current_translation_kind, **kwargs
            )

    class _Wrapper(_EngineComTipo):
        def fetch_and_inject(self, *args, **kwargs):
            return super().fetch_and_inject(*args, **kwargs)

    monkeypatch.setattr(rt, "LyricsEngine", _Wrapper)
    _Engine.extra = {
        "source": "Musixmatch",
        "bilingual": True,
        "translation_kind": "humana",
    }
    # current_translation_kind precisa chegar ao motor mesmo atrás do
    # wrapper *args/**kwargs, senão a própria fonte bilíngue é filtrada.
    await ambiente(
        resposta_orig=_orig("en", sync=False),
        estados=[
            {
                **_estado(has=True, lang="en", sync=True, source="Musixmatch"),
                "is_bilingual": True,
                "translation_kind": "humana",
            }
        ],
        force=True,
        dry_run=True,
    )
    _Engine.extra = {}
    (chamada,) = _engine().chamadas
    assert chamada["better_than"] == 4
    assert chamada.get("current_translation_kind") == "humana"


async def test_force_nao_aceita_fonte_pior_com_traducao_automatica(ambiente):
    # Musixmatch monolíngue (rank 4) + --force: LRCLIB (5) com tradução
    # automática não pode sobrescrever, mesmo com o teto rank+1.
    _Engine.extra = {
        "source": "LRCLIB",
        "bilingual": True,
        "translation_kind": "automatica",
    }
    try:
        await ambiente(
            resposta_orig=_orig("en", sync=False),
            estados=[_estado(has=True, lang="en", sync=True, source="Musixmatch")],
            force=True,
            dry_run=True,
        )
    finally:
        _Engine.extra = {}
    assert "Sem alterações" in ambiente.texto()


async def test_force_aceita_mesma_fonte(ambiente):
    _Engine.extra = {
        "source": "Musixmatch",
        "bilingual": False,
        "synchronized": True,
    }
    try:
        await ambiente(
            resposta_orig=_orig("en", sync=False),
            estados=[_estado(has=True, lang="en", sync=True, source="Musixmatch")],
            force=True,
            dry_run=True,
        )
    finally:
        _Engine.extra = {}
    assert "substituída com --force" in ambiente.texto()
