#!/usr/bin/env python3
"""Sincroniza AJUSTES (não músicas, não credenciais) entre aparelhos pelo iCloud.

As faixas ficam em cada aparelho: o próprio programa confere o que existe no disco
dele. O que vale ter igual nos dois vai para uma pasta do iCloud:

  - ajustes.ini   as opções de [qobuz] que NÃO são segredo nem dependem do aparelho;
  - blacklist.txt cópia do arquivo, se existir na pasta de config.

Por padrão NÃO vão para o iCloud: e-mail, senha, tokens, segredos, ntfy/webhook (o
tópico funciona como senha), pasta de downloads (`directory`) e o ajuste de
desempenho de cada aparelho (workers, partes, limite de banda). Os bancos (.db)
ficam locais.

Para usar a MESMA conta nos dois aparelhos, é opcional e explícito:
    --credenciais   inclui credenciais.ini (login/token do Qobuz) em push/pull/status.
Esse arquivo fica em TEXTO PURO no iCloud: quem acessar seu iCloud/Arquivos lê o
token. `remover-credenciais` apaga a cópia do iCloud quando não precisar mais.

Uso (a-Shell):
    python3 tools/ajustes_icloud.py status
    python3 tools/ajustes_icloud.py push   # este aparelho -> iCloud
    python3 tools/ajustes_icloud.py pull   # iCloud -> este aparelho (faz .bak)
    python3 tools/ajustes_icloud.py push --credenciais   # leva também o login
    python3 tools/ajustes_icloud.py pull --credenciais   # traz o login
    python3 tools/ajustes_icloud.py remover-credenciais  # apaga do iCloud
"""

from __future__ import annotations

import argparse
import configparser
import json
import os
import shutil
import sys
import tempfile
import time

ICLOUD_PADRAO = (
    "/private/var/mobile/Library/Mobile Documents/"
    "iCloud~AsheKube~app~a-Shell/Documents/qobuz-dl-ajustes"
)
ARQUIVO_AJUSTES = "ajustes.ini"
ARQUIVO_CREDENCIAIS = "credenciais.ini"
# Só o login do Qobuz (o mesmo em qualquer aparelho). Fora: ntfy/webhook/Plex etc.
CREDENCIAIS = frozenset(
    {
        "email",
        "password",
        "user_token",
        "user_auth_token",
        "auth_token",
        "secrets",
        "app_id",
        "auth_method",
        "genius_token",
    }
)
ARQUIVOS_COPIA = ("blacklist.txt",)
SECAO = "qobuz"

# Dependem do aparelho (caminho, desempenho) ou da conta (identidade do login).
EXCLUIDAS = frozenset(
    {
        "directory",
        "default_folder",
        "app_id",
        "auth_method",
        "disable_keyring",
        "max_workers",
        "segment_workers",
        "download_parts",
        "adaptive_workers",
        "limit_rate",
        "blacklist",
    }
)
PREFIXOS_SENSIVEIS = (
    "user_",
    "auth",
    "email",
    "genius",
    "ntfy",
    "webhook",
    "subsonic",
    "plex",
    "jellyfin",
)
PEDACOS_SENSIVEIS = ("token", "secret", "password", "senha", "api_key")


def compartilhavel(chave: str) -> bool:
    """True se a opção pode ir para o iCloud (não é segredo nem do aparelho)."""
    k = chave.strip().lower()
    if not k or k in EXCLUIDAS or k.startswith(PREFIXOS_SENSIVEIS):
        return False
    return not any(p in k for p in PEDACOS_SENSIVEIS)


def _ler(caminho: str) -> configparser.ConfigParser:
    cfg = configparser.ConfigParser(interpolation=None)
    if os.path.isfile(caminho):
        cfg.read(caminho, encoding="utf-8")
    return cfg


def _secao(cfg: configparser.ConfigParser) -> str:
    return SECAO if cfg.has_section(SECAO) else "DEFAULT"


def _itens(caminho: str, aceita) -> dict[str, str]:
    cfg = _ler(caminho)
    sec = _secao(cfg)
    itens = cfg.items(sec) if sec != "DEFAULT" else list(cfg.defaults().items())
    return {k: v for k, v in itens if aceita(k)}


def ajustes_de(caminho: str) -> dict[str, str]:
    """{chave: valor} das opções compartilháveis de um .ini (vazio se não existe)."""
    return _itens(caminho, compartilhavel)


# Chaves do login que hoje moram em credentials.json (auth.py), não no INI.
# user_token/auth_token são os nomes antigos do mesmo token.
_DO_CREDENTIALS_JSON = (
    "user_auth_token",
    "user_token",
    "auth_token",
    "genius_token",
    "password",
)


def credenciais_de(caminho: str) -> dict[str, str]:
    """{chave: valor} do login do Qobuz (só as não vazias).

    E-mail/app_id/secrets/auth_method vêm do config.ini; token, genius e
    senha vêm do `credentials.json` ao lado dele (formato atual) ou, por
    compatibilidade, de um config.ini/credenciais.ini antigo.
    """
    achadas = _itens(caminho, lambda k: k.strip().lower() in CREDENCIAIS)
    achadas = {k: v for k, v in achadas.items() if v.strip()}
    vizinho = os.path.join(
        os.path.dirname(os.path.abspath(caminho)), "credentials.json"
    )
    try:
        with open(vizinho, encoding="utf-8") as fh:
            dados = json.load(fh)
    except (OSError, ValueError):
        dados = {}
    if isinstance(dados, dict):
        for chave in _DO_CREDENTIALS_JSON:
            valor = str(dados.get(chave) or "").strip()
            if valor:
                achadas[chave] = valor
        if str(dados.get("auth_method") or "").strip():
            achadas.setdefault("auth_method", str(dados["auth_method"]).strip())
    return achadas


def _gravar_credentials_json(config_ini: str, login: dict[str, str]) -> str | None:
    """Grava token/genius/senha do pull em credentials.json 0600."""
    segredos = {
        chave: login[chave]
        for chave in ("genius_token", "password")
        if login.get(chave)
    }
    token = (
        login.get("user_auth_token")
        or login.get("user_token")
        or login.get("auth_token")
    )
    if token:
        segredos["user_auth_token"] = token
    if not segredos:
        return None
    destino = os.path.join(
        os.path.dirname(os.path.abspath(config_ini)), "credentials.json"
    )
    atuais: dict = {}
    try:
        with open(destino, encoding="utf-8") as fh:
            lido = json.load(fh)
        if isinstance(lido, dict):
            atuais = lido
    except (OSError, ValueError):
        pass
    atuais.update(segredos)
    if login.get("auth_method"):
        atuais["auth_method"] = login["auth_method"]
    texto = json.dumps(atuais, ensure_ascii=False) + "\n"
    _gravar_atomico(destino, lambda f: f.write(texto), 0o600)
    return destino


def _gravar_atomico(destino: str, escrever, modo: int = 0o600) -> None:
    pasta = os.path.dirname(os.path.abspath(destino))
    os.makedirs(pasta, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".ajustes.", dir=pasta, text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            escrever(f)
            f.flush()
            os.fsync(f.fileno())
        for tentativa in range(50):
            try:
                os.replace(tmp, destino)
                break
            except OSError as exc:
                if (
                    os.name != "nt"
                    or getattr(exc, "winerror", None) not in {5, 32, 33}
                    or tentativa == 49
                ):
                    raise
                time.sleep(min(0.01 * (tentativa + 1), 0.1))
        try:
            if os.name != "nt":
                os.chmod(destino, modo)
        except OSError:
            # Sistema de arquivos sem chmod (alguns provedores de arquivos).
            pass
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def diferencas(
    config_ini: str, icloud: str
) -> list[tuple[str, str | None, str | None]]:
    """[(chave, valor_local, valor_icloud)] só das opções que diferem."""
    local = ajustes_de(config_ini)
    nuvem = ajustes_de(os.path.join(icloud, ARQUIVO_AJUSTES))
    saida = []
    for chave in sorted(set(local) | set(nuvem)):
        if local.get(chave) != nuvem.get(chave):
            saida.append((chave, local.get(chave), nuvem.get(chave)))
    return saida


def chaves_credenciais_diferentes(config_ini: str, icloud: str) -> list[str]:
    """Nomes (nunca valores) das credenciais que diferem do iCloud."""
    local = credenciais_de(config_ini)
    nuvem = credenciais_de(os.path.join(icloud, ARQUIVO_CREDENCIAIS))
    return sorted(k for k in set(local) | set(nuvem) if local.get(k) != nuvem.get(k))


def push(config_ini: str, icloud: str, credenciais: bool = False) -> list[str]:
    """Este aparelho -> iCloud. Devolve os arquivos gravados."""
    gravados = []
    ajustes = ajustes_de(config_ini)
    cfg = configparser.ConfigParser(interpolation=None)
    cfg[SECAO] = ajustes

    def escrever(f) -> None:
        f.write("; Gerado por tools/ajustes_icloud.py (sem segredos nem caminhos).\n")
        cfg.write(f)

    destino = os.path.join(icloud, ARQUIVO_AJUSTES)
    _gravar_atomico(destino, escrever, 0o644)
    gravados.append(destino)
    pasta_local = os.path.dirname(os.path.abspath(config_ini))
    for nome in ARQUIVOS_COPIA:
        origem = os.path.join(pasta_local, nome)
        if os.path.isfile(origem):
            shutil.copyfile(origem, os.path.join(icloud, nome))
            gravados.append(os.path.join(icloud, nome))
    if credenciais:
        login = credenciais_de(config_ini)
        if login:
            cred = configparser.ConfigParser(interpolation=None)
            cred[SECAO] = login
            alvo = os.path.join(icloud, ARQUIVO_CREDENCIAIS)
            _gravar_atomico(alvo, cred.write, 0o600)
            gravados.append(alvo)
    return gravados


def remover_credenciais(icloud: str) -> bool:
    """Apaga credenciais.ini do iCloud. True se havia o que apagar."""
    alvo = os.path.join(icloud, ARQUIVO_CREDENCIAIS)
    if os.path.isfile(alvo):
        os.remove(alvo)
        return True
    return False


def pull(config_ini: str, icloud: str, credenciais: bool = False) -> list[str]:
    """iCloud -> este aparelho. Faz .bak do que for sobrescrito."""
    alterados = []
    ajustes = ajustes_de(os.path.join(icloud, ARQUIVO_AJUSTES))
    login: dict[str, str] = {}
    if credenciais:
        login = credenciais_de(os.path.join(icloud, ARQUIVO_CREDENCIAIS))
        # Token/genius/senha NÃO voltam para o config.ini: vão para o
        # credentials.json 0600 ao lado dele (modelo atual do login).
        ajustes.update(
            {k: v for k, v in login.items() if k not in _DO_CREDENTIALS_JSON}
        )
    if ajustes:
        cfg = _ler(config_ini)
        if not cfg.has_section(SECAO):
            cfg.add_section(SECAO)
        if os.path.isfile(config_ini):
            shutil.copyfile(config_ini, config_ini + ".bak")
        for chave, valor in ajustes.items():
            cfg.set(SECAO, chave, valor)
        _gravar_atomico(config_ini, cfg.write)
        alterados.append(config_ini)
    if login:
        destino = _gravar_credentials_json(config_ini, login)
        if destino:
            alterados.append(destino)
    pasta_local = os.path.dirname(os.path.abspath(config_ini))
    for nome in ARQUIVOS_COPIA:
        origem = os.path.join(icloud, nome)
        if os.path.isfile(origem):
            destino = os.path.join(pasta_local, nome)
            if os.path.isfile(destino):
                shutil.copyfile(destino, destino + ".bak")
            shutil.copyfile(origem, destino)
            alterados.append(destino)
    return alterados


def _config_padrao() -> str:
    from qobuz_dl.utils import get_config_paths

    return get_config_paths()["config_file"]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("acao", choices=("status", "push", "pull", "remover-credenciais"))
    ap.add_argument(
        "--credenciais",
        action="store_true",
        help="inclui o login do Qobuz (texto puro no iCloud!)",
    )
    ap.add_argument(
        "--icloud", default=os.environ.get("QOBUZ_DL_ICLOUD", ICLOUD_PADRAO)
    )
    ap.add_argument("--config", default=None, help="config.ini (padrão: o do programa)")
    args = ap.parse_args(argv)
    config_ini = args.config or _config_padrao()

    if args.acao == "remover-credenciais":
        if remover_credenciais(args.icloud):
            print("ok: credenciais.ini apagado do iCloud.")
        else:
            print("O iCloud não tem credenciais.ini.")
        return 0
    if args.acao == "status":
        dif = diferencas(config_ini, args.icloud)
        if not dif:
            print("Ajustes iguais neste aparelho e no iCloud.")
        else:
            print(f"{'opção':28} {'este aparelho':20} iCloud")
            for chave, a, b in dif:
                print(
                    f"{chave:28} {a if a is not None else '-':20} "
                    f"{b if b is not None else '-'}"
                )
        if args.credenciais:
            nomes = chaves_credenciais_diferentes(config_ini, args.icloud)
            # Só os NOMES: valor de credencial nunca é impresso.
            print(
                "Credenciais iguais."
                if not nomes
                else "Credenciais diferem em: " + ", ".join(nomes)
            )
        return 0
    feitos = (push if args.acao == "push" else pull)(
        config_ini, args.icloud, credenciais=args.credenciais
    )
    for caminho in feitos:
        print(f"ok: {caminho}")
    if not feitos:
        print(
            "Nada a fazer (o iCloud ainda não tem ajustes? rode push no outro aparelho)."
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
