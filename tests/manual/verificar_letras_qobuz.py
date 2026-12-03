# PARA TESTAR USE: python3 -m tests.manual.verificar_letras_qobuz
# (letra original + tradução; para ver só as pausas use ver_pausas_qobuz)
import asyncio
import configparser
import os
import time
import urllib.parse
import urllib.request

from qobuz_dl.lyrics_engine import LyricsEngine
from qobuz_dl.qopy import Client
from qobuz_dl.resilient_http import request_async
from qobuz_dl.utils import get_url_info


def _find_url_field(data):
    """Procura, no JSON de 1o nivel, qualquer chave que pareca conter uma URL."""
    if not isinstance(data, dict):
        return None
    if isinstance(data.get("url"), str):
        return data["url"]
    for k, v in data.items():
        if "url" in k.lower() and isinstance(v, str):
            return v
    return None


def _encurtar(url):
    """Encurta a URL para o clique do terminal nao quebrar a assinatura."""
    if not url:
        return url
    try:
        api = "https://tinyurl.com/api-create.php?url="
        com_requests = urllib.parse.quote(url, safe="")
        with urllib.request.urlopen(api + com_requests, timeout=10) as resposta:
            curto = resposta.read().decode("utf-8").strip()
            return curto or url
    except Exception:
        return url


# As conversões de letra vêm do motor real (`LyricsEngine`): este laboratório
# mostra exatamente o que o download gravaria, sem uma cópia própria que
# poderia ficar desatualizada. Só os métodos puros são usados (sem rede).
_motor = LyricsEngine(session=object())


async def main():
    print("\n--- LABORATORIO INTERATIVO DE LETRAS (QOBUZ) ---")
    url = input("Cole o link da faixa do Qobuz (Track): ").strip()
    if not url:
        return

    url = url.replace("open.qobuz.com", "play.qobuz.com")

    try:
        url_type, item_id = get_url_info(url)
    except Exception:
        print("Erro: Link invalido.")
        return

    home_dir = os.environ.get("HOME", "")
    config_path = os.path.join(home_dir, "Documents", "qobuz-dl", "config.ini")
    if not os.path.exists(config_path):
        config_path = os.path.join(home_dir, ".config", "qobuz-dl", "config.ini")

    config = configparser.ConfigParser()
    config.read(config_path)

    email = config.get("qobuz", "email", fallback="")
    pwd = config.get("qobuz", "password", fallback="")
    app_id = config.get("qobuz", "app_id", fallback="")
    secrets = config.get("qobuz", "secrets", fallback="").split(",")
    token = config.get("qobuz", "auth_token", fallback="")

    client = await Client.create(email, pwd, app_id, secrets, user_auth_token=token)

    try:
        print("\n[1/3] Obtendo informacoes originais da faixa...")

        meta_orig = await client.api_call(
            "track/lyricsUrl",
            track_id=item_id,
        )

        orig_url = _find_url_field(meta_orig)

        print("\nLink das letras originais (clique):")
        print(_encurtar(orig_url))

        if not orig_url:
            print("\nA API nao retornou o link de letras originais para esta faixa.")
            return

        r_orig = await client.session.request("get", orig_url)
        content_orig = r_orig.json()

        original_lines = content_orig.get("original", {}).get("lines", [])
        lrc_original = _motor._qobuz_lines_to_lrc(original_lines)

        available_langs = content_orig.get("translation_langs", [])
        lrc_translation = None

        if not available_langs:
            print("\nNenhuma traducao disponivel no servidor para esta musica.")
            print("Seguindo apenas com a letra original.")
        else:
            print(f"\nTraducoes disponiveis encontradas: {', '.join(available_langs)}")

            escolha = (
                input("Digite a sigla (ex: pt, es, en) ou 'N' para nenhuma: ")
                .strip()
                .lower()
            )

            if escolha and escolha != "n":
                print(
                    f"\n[2/3] Baixando pacote de traducao para '{escolha.upper()}'..."
                )

                params_trans = {
                    "track_id": item_id,
                    "language": escolha,
                }
                params_trans["request_ts"] = int(time.time())
                params_trans["request_sig"] = client._modern_sig(
                    "track/lyricsUrl", params_trans, client.sec
                )

                r_meta_trans = await request_async(
                    client.session,
                    "GET",
                    client.base + "track/lyricsUrl",
                    params=params_trans,
                )
                meta_trans = r_meta_trans.json()

                trans_url = _find_url_field(meta_trans)

                print("\nLink da traducao (clique):")
                print(_encurtar(trans_url))

                if trans_url:
                    r_trans = await client.session.request("get", trans_url)
                    content_trans = r_trans.json()
                    trans_lines = content_trans.get("translation", {}).get("lines", [])

                    if trans_lines:
                        lrc_translation = _motor._qobuz_lines_to_lrc(trans_lines)
                        print("Traducao obtida com sucesso!")
                    else:
                        print(
                            "O servidor retornou a requisicao, mas o bloco 'translation' veio vazio."
                        )
                else:
                    print("A API nao retornou URL para essa traducao especifica.")

        print("\n" + "=" * 60)
        print("RESULTADO: ARQUIVO LRC FINAL")
        print("=" * 60)

        if lrc_original:
            final_lrc = _motor._build_bilingual_lrc(lrc_original, lrc_translation)
            print(final_lrc)
        else:
            print("(Letra original vazia ou com falha)")

    except Exception as e:
        print(f"\nErro durante a execucao: {e}")

    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(main())
