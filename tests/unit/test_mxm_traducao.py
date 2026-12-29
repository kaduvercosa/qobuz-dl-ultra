"""Traducao do Musixmatch: so' entra se estiver completa, alinhada e no idioma certo."""

import pytest

from qobuz_dl import mxm_traducao as mt

# Letra em ingles, com 12 linhas (palavras comuns de sobra para detectar idioma).
ORIG = [
    "I know that you are the one for me",
    "And I will never let you go",
    "You are all that I need tonight",
    "Oh oh oh",
    "When the night is dark and cold",
    "I just want to hold you in my arms",
    "Baby you know that I love you",
    "And I will be there for you",
    "I can not live without you",
    "This is the way that it is",
    "We are what we are",
    "And that is all I know",
]
PT = [
    "Eu sei que você é a pessoa certa para mim",
    "E eu nunca vou te deixar ir",
    "Você é tudo o que eu preciso esta noite",
    "Quando a noite é escura e fria",
    "Eu só quero te abraçar nos meus braços",
    "Amor você sabe que eu te amo",
    "E eu vou estar lá por você",
    "Eu não consigo viver sem você",
    "É assim que as coisas são",
    "Nós somos o que somos",
    "E isso é tudo o que eu sei",
]
ES = [
    "Yo sé que tú eres la persona para mí",
    "Y yo nunca te voy a dejar ir",
    "Tú eres todo lo que necesito esta noche",
    "Cuando la noche es oscura y fría",
    "Yo solo quiero abrazarte en mis brazos",
    "Amor tú sabes que yo te quiero",
    "Y yo voy a estar ahí para ti",
    "Yo no puedo vivir sin ti",
    "Así es como son las cosas",
    "Nosotros somos lo que somos",
    "Y eso es todo lo que yo sé",
]


def _lrc(linhas):
    return "\n".join(f"[00:{i * 5:02d}.00]{t}" for i, t in enumerate(linhas))


def _pares(orig, trad, idioma=None):
    """Pares (original -> traducao) ignorando as vocalizacoes."""
    return [
        mt.Par(o, t, idioma)
        for o, t in zip([x for x in orig if x != "Oh oh oh"], trad, strict=True)
    ]


# --------------------------------------------------------------------- aprovada
def test_traducao_completa_no_idioma_certo_passa_e_herda_o_tempo():
    v = mt.verify(_lrc(ORIG), _pares(ORIG, PT), "pt")
    assert v.ok, v.motivo
    linhas = v.lrc.splitlines()
    assert linhas[0] == "[00:00.00]" + PT[0]
    # a vocalizacao "Oh oh oh" nao ganha traducao; as demais seguem o tempo da original
    assert all("Oh oh oh" not in ln for ln in linhas)
    assert len(linhas) == len(PT)
    assert v.metricas["cobertura"] == 1.0


def test_pt_br_e_aceito_como_pt():
    assert mt.verify(_lrc(ORIG), _pares(ORIG, PT, "pt-BR"), "pt-BR").ok


def test_linha_repetida_recebe_a_mesma_traducao():
    orig = ORIG + [ORIG[0]]
    pares = _pares(ORIG, PT)
    v = mt.verify(_lrc(orig), pares, "pt")
    assert v.ok, v.motivo
    assert v.lrc.splitlines()[-1].endswith(PT[0])


def test_casamento_ignora_acento_caixa_e_pontuacao():
    pares = _pares(ORIG, PT)
    pares[0] = mt.Par(ORIG[0].upper() + "!!", PT[0])
    assert mt.verify(_lrc(ORIG), pares, "pt").ok


# ------------------------------------------------------------------ completude
def test_recusa_traducao_incompleta():
    pares = _pares(ORIG, PT)[:-1]  # falta a ultima linha
    v = mt.verify(_lrc(ORIG), pares, "pt")
    assert not v.ok
    assert "incompleta" in v.motivo
    assert ORIG[-1] in v.motivo  # diz quais linhas faltam


def test_recusa_sem_nenhuma_traducao():
    v = mt.verify(_lrc(ORIG), [], "pt")
    assert not v.ok


def test_posicao_nao_vale_so_o_texto():
    # traducoes na ordem trocada continuam alinhadas pelo texto da linha original
    pares = list(reversed(_pares(ORIG, PT)))
    v = mt.verify(_lrc(ORIG), pares, "pt")
    assert v.ok, v.motivo
    assert v.lrc.splitlines()[0].endswith(PT[0])


def test_recusa_traducao_de_outra_versao_da_letra():
    pares = [mt.Par(f"linha inventada numero {i}", t) for i, t in enumerate(PT)]
    v = mt.verify(_lrc(ORIG), pares, "pt")
    assert not v.ok  # nenhuma linha casa: incompleta e de outra versao


# ---------------------------------------------------------------------- idioma
def test_recusa_espanhol_quando_pediu_portugues():
    v = mt.verify(_lrc(ORIG), _pares(ORIG, ES), "pt")
    assert not v.ok
    assert "es" in v.motivo


def test_recusa_ingles_copiado_do_original():
    v = mt.verify(_lrc(ORIG), _pares(ORIG, [o for o in ORIG if o != "Oh oh oh"]), "pt")
    assert not v.ok
    assert "iguais ao original" in v.motivo


def test_recusa_quando_o_servidor_declara_outro_idioma():
    v = mt.verify(_lrc(ORIG), _pares(ORIG, PT, "es"), "pt")
    assert not v.ok
    assert "declarado" in v.motivo


def test_recusa_alfabeto_errado():
    ru = ["Привет мир и все друзья"] * 11
    v = mt.verify(_lrc(ORIG), _pares(ORIG, ru), "pt")
    assert not v.ok


def test_idioma_nao_verificavel_so_passa_se_o_servidor_confirma():
    orig = ["Lalala yeah baby", "Nanana whoa", "Shine bright diamond", "Rise up fire"]
    trad = ["Brilhe forte diamante", "Suba fogo", "Estrela", "Luz"]
    pares = [mt.Par(o, t) for o, t in zip(orig[2:] + orig[:1], trad[:3], strict=False)]
    lrc = _lrc(orig[2:] + orig[:1])
    sem_confirmacao = mt.verify(lrc, pares, "pt")
    assert not sem_confirmacao.ok
    assert "confirmar" in sem_confirmacao.motivo
    com_confirmacao = mt.verify(
        lrc, [mt.Par(p.original, p.texto, "pt") for p in pares], "pt"
    )
    # confirmado pelo servidor, mas a cobertura ainda precisa estar completa
    assert com_confirmacao.ok or "incompleta" in com_confirmacao.motivo


def test_idioma_alvo_fora_da_lista_usa_alfabeto():
    ja = ["私はあなたを愛している"] * 11
    pares = [
        mt.Par(o, t, "ja")
        for o, t in zip([x for x in ORIG if x != "Oh oh oh"], ja, strict=True)
    ]
    # textos iguais entre si nao importam aqui: nenhuma traducao e' igual ao original
    assert mt.verify(_lrc(ORIG), pares, "ja").ok


def test_letra_que_ja_esta_no_idioma_alvo_nao_precisa_de_traducao():
    v = mt.verify(_lrc(PT), [mt.Par(t, t) for t in PT], "pt")
    assert not v.ok and v.ja_no_idioma


# ------------------------------------------------------------- status do servidor
@pytest.mark.parametrize(
    "entradas, esperado",
    [
        (None, None),
        ([], None),  # vazio = o servidor nao informou (caso real: Starboy)
        ([{"from": "en", "to": "es"}], False),
        ([{"from": "en", "to": "pt"}], True),
        ([{"from": "en", "to": "pt", "perc": 1}], True),
        ([{"from": "en", "to": "pt", "perc": 100}], True),
        ([{"from": "en", "to": "pt", "perc": 0.6}], False),
        ([{"from": "en", "to": "pt", "perc": 60}], False),
    ],
)
def test_status_allows(entradas, esperado):
    assert mt.status_allows(entradas, "pt-BR") is esperado


def test_status_entries_acha_a_lista_em_qualquer_nivel():
    resp = {
        "message": {
            "body": {"x": [{"track_lyrics_translation_status": [{"to": "pt"}]}]}
        }
    }
    assert mt.status_entries(resp) == [{"to": "pt"}]
    assert mt.status_entries({"message": {"body": {}}}) is None


def test_parse_translation_list_le_os_campos_e_ignora_lixo():
    data = {
        "message": {
            "body": {
                "translations_list": [
                    {
                        "translation": {
                            "description": "Olá",
                            "subtitle_matched_line": "Hello",
                            "selected_language": "pt",
                        }
                    },
                    {
                        "translation": {
                            "description": "",
                            "subtitle_matched_line": "vazio",
                        }
                    },
                    {"translation": {"description": "sem original"}},
                    "lixo",
                ]
            }
        }
    }
    assert mt.parse_translation_list(data) == [mt.Par("Hello", "Olá", "pt")]
    assert mt.parse_translation_list(None) == []


def test_vocalizacoes():
    assert mt.is_vocable_only("Oh oh oh")
    assert mt.is_vocable_only("la la la, yeah!")
    assert not mt.is_vocable_only("Oh my love")


def test_original_cjk_traduzido_para_portugues_nao_e_recusado_por_tamanho():
    orig = ["愛してる" for _ in range(6)]
    # linhas originais distintas para o mapa nao colapsar
    orig = [f"君が好きだ{n}" for n in "一二三四五六七八"]
    trad = [
        "Eu gosto de você, não sei o que fazer",
        "Eu não consigo viver sem você agora",
        "Você é tudo o que eu preciso nesta noite",
        "E eu vou estar com você para sempre",
        "Quando a noite é escura eu penso em você",
        "Eu só quero ficar com você aqui",
        "Mas você não sabe o que eu sinto",
        "Amor, é isso que eu quero dizer",
    ]
    pares = [mt.Par(o, t) for o, t in zip(orig, trad, strict=True)]
    v = mt.verify(_lrc(orig), pares, "pt")
    assert v.ok, v.motivo


def test_shim_importa_com_nucleo_antigo_e_novo_sem_vocable_re():
    # Regressão ultra-core 0.10.8: `_VOCABLE_RE` saiu do núcleo; o shim não
    # pode importá-lo explicitamente (quebrava a coleta inteira no CI).
    assert mt.is_vocable_only("oh oh oh")
    assert not mt.is_vocable_only("I know that you are the one")
