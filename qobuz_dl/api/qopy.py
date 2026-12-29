# ============================================================================
# qopy.py -- cliente assincrono da API Qobuz com autenticacao, criptografia e fallback.
# Ponto de entrada: Client.create(...). Principais rotinas: api_call(), get_track_url().
# ============================================================================
import asyncio
import base64
import copy
import hashlib
import logging
import math
import os
import random
import time
import unicodedata
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import httpx
from tenacity import (
    AsyncRetrying,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

# Import condicional do cryptography para compatibilidade com iOS/a-Shell
#
# Os nomes são declarados como `Any` (None quando a lib falta) e preenchidos pelo
# import com alias: assim o mypy aceita o mesmo código com ou sem o cryptography
# instalado, sem depender de `# type: ignore` (que fica "sem uso" em um dos casos).
hashes: Any = None
padding: Any = None
Cipher: Any = None
algorithms: Any = None
modes: Any = None
HKDF: Any = None
_CRYPTO_AVAILABLE = False
try:
    from cryptography.hazmat.primitives import hashes as _hashes
    from cryptography.hazmat.primitives import padding as _padding
    from cryptography.hazmat.primitives.ciphers import Cipher as _Cipher
    from cryptography.hazmat.primitives.ciphers import algorithms as _algorithms
    from cryptography.hazmat.primitives.ciphers import modes as _modes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF as _HKDF

    hashes, padding, Cipher = _hashes, _padding, _Cipher
    algorithms, modes, HKDF = _algorithms, _modes, _HKDF
    _CRYPTO_AVAILABLE = True
except ImportError:
    # cryptography é opcional (iOS/a-Shell): os nomes seguem None e
    # _CRYPTO_AVAILABLE False; quem precisa de HKDF/AES checa isso antes.
    pass

# AsyncLimiter vem da ponte de utilidades (núcleo > aiolimiter do extra
# `enhanced` > reserva local): o limite da API vale sempre.
from qobuz_dl import ui
from qobuz_dl.api.namespaces import (
    CatalogNamespace,
    FavoritesNamespace,
    PlaylistsNamespace,
    StreamingNamespace,
)
from qobuz_dl.auxiliares.demora import motivo_de_status, vigiar_async
from qobuz_dl.auxiliares.executores import perguntar_async
from qobuz_dl.auxiliares.utilidades import criar_limitador
from qobuz_dl.color import GREEN, OFF, RED, RESET
from qobuz_dl.color import INFO as CYAN
from qobuz_dl.color import WARNING as YELLOW
from qobuz_dl.exceptions import (
    AuthenticationError,
    InvalidAppSecretError,
    InvalidQuality,
    NoActiveSubscriptionError,
)
from qobuz_dl.http_download import make_client
from qobuz_dl.metadata_cache import (
    MetadataCache,
    cache_key,
    cache_settings,
    default_cache_path,
)

Bundle: Any = None
try:
    from qobuz_dl.bundle import Bundle as _Bundle

    Bundle = _Bundle
except ImportError:
    # Dependência opcional ausente.
    pass

# Any: os testes desligam o limitador com AsyncLimiter = None.
AsyncLimiter: Any = criar_limitador

logger = logging.getLogger("qobuz_dl.qopy")

# App ID padrão do Qobuz-DL Ultra. Só consultamos o bundle se a API rejeitar
# explicitamente este identificador (ou se o usuário solicitar atualização manual).
DEFAULT_APP_ID = "798273057"
# OAuth uses the desktop app ID and its matching signing secret. Do not replace
# this credential pair with the Web Player bundle during automatic recovery.
OAUTH_APP_ID = "304027809"
API_BASE_URL = "https://www.qobuz.com/api.json/0.2/"


def _is_app_id_rejection(exc: httpx.HTTPStatusError) -> bool:
    """Identifica rejeição explícita do App ID sem confundir credenciais/rede.

    Alguns endpoints devolvem 400/401/403 para motivos diferentes. O status,
    isoladamente, não prova que o App ID está inválido; a resposta precisa
    mencionar o identificador da aplicação.
    """
    if exc.response.status_code not in {400, 401, 403}:
        return False
    try:
        body = exc.response.text.lower()
    except Exception:
        return False
    markers = (
        "app_id",
        "app id",
        "application id",
        "application identifier",
        "invalid application",
        "unknown application",
    )
    return any(marker in body for marker in markers)


def _resolve_user_auth_token(client: Any, token: Any = None) -> Any:
    """Resolve token de múltiplas fontes para evitar AttributeError em testes."""
    for value in (
        token,
        getattr(client, "uat", None),
        getattr(client, "user_auth_token", None),
    ):
        if value:
            return str(value).strip()
    return ""


def _startup_timing_enabled() -> bool:
    """Ativa métricas de inicialização sem alterar o comportamento normal."""
    return os.environ.get("QOBUZ_DL_STARTUP_TIMING", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _log_startup_timing(stage: str, elapsed: float) -> None:
    """Registra somente duração; nunca inclui credenciais ou respostas da API."""
    if _startup_timing_enabled():
        logger.warning("[startup-timing] %s: %.3fs", stage, elapsed)


def _retry_after_seconds(exc: BaseException, now: float | None = None) -> float | None:
    """Retorna o atraso indicado por Retry-After, se o valor for válido."""
    if not isinstance(exc, httpx.HTTPStatusError):
        return None
    value = exc.response.headers.get("Retry-After")
    if value is None:
        return None
    value = value.strip()
    try:
        seconds = float(value)
    except ValueError:
        try:
            retry_at = parsedate_to_datetime(value)
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=timezone.utc)
            current_time = time.time() if now is None else now
            seconds = max(0.0, retry_at.timestamp() - current_time)
        except (TypeError, ValueError, OverflowError):
            return None
    if not math.isfinite(seconds) or seconds < 0:
        return None
    return seconds


def _retry_wait(retry_state: Any, exponential_wait: Any) -> float:
    """Use Retry-After or jitter the exponential fallback wait."""
    outcome = retry_state.outcome
    exc = outcome.exception() if outcome is not None else None
    retry_after = _retry_after_seconds(exc) if exc is not None else None
    if retry_after is not None:
        return retry_after
    base_delay = max(0.0, exponential_wait(retry_state))
    jittered = base_delay * random.uniform(0.5, 1.5)
    return min(6.0, jittered)


class Client:
    """
    O cliente principal da API Qobuz para o Qobuz-DL Ultra Edition.
    """

    def __init__(self) -> None:
        self.session: httpx.AsyncClient | None = None
        # Valores neutros: ``Client.create`` preenche de verdade. Assim um
        # ``Client()`` recém-criado nunca fica com atributos inexistentes.
        self.id: str = ""
        self.secrets: list[str] | None = None
        self.force_english: bool = True
        self.base: str = API_BASE_URL
        self.sec: Any = None  # segredo validado (hex) usado nas assinaturas
        self.session_id: str | None = None
        self.session_infos: Any = None  # "salt.info" do session/start
        self.session_key: Any = None  # chave derivada (HKDF) da sessão
        self._session_init_lock = asyncio.Lock()
        self.user_info: dict[str, Any] = {}
        self.user_id: Any = None
        self.label: str = "Studio"
        self.uat: str | None = None
        self.user_auth_token: str | None = None
        self._api_limiter: Any = None
        # requests_per_minute do config.ini (480 = 8/s, o de sempre);
        # QOBUZ_API_RATE_LIMIT/PERIOD continuam mandando quando presentes.
        self.requests_per_minute: int = 480
        self._api_limiter_loop: Any = None
        self._api_limiter_taxa: Any = None
        # Dedup em voo de get_track_url: (id, fmt, segmentos) -> tarefa.
        self._track_url_em_voo: dict = {}
        # Dedup em voo de leituras de metadados (album/get, track/get...).
        self._meta_em_voo: dict = {}
        self._metadata_cache: MetadataCache | None = None
        if not os.environ.get("PYTEST_CURRENT_TEST") and os.environ.get(
            "QOBUZ_DL_DISABLE_METADATA_CACHE", ""
        ).strip().lower() not in {"1", "true", "yes", "on"}:
            ttl, max_entries = cache_settings()
            self._metadata_cache = MetadataCache(
                default_cache_path(), ttl=ttl, max_entries=max_entries
            )
        # Fachadas por domínio; os métodos existentes continuam como aliases
        # compatíveis e seguem responsáveis pelo transporte e pela lógica.
        self.catalog = CatalogNamespace(self)
        self.favorites = FavoritesNamespace(self)
        self.playlists = PlaylistsNamespace(self)
        self.streaming = StreamingNamespace(self)

    _CACHEABLE_ENDPOINTS = frozenset(
        {
            "album/get",
            "track/get",
            "artist/get",
            "label/get",
            "catalog/search",
        }
    )

    def _metadata_cache_key(self, epoint: Any, params: Any) -> Any:
        if epoint not in self._CACHEABLE_ENDPOINTS or self._metadata_cache is None:
            return None
        return cache_key(epoint, params)

    @classmethod
    async def create(
        cls,
        email: Any,
        pwd: Any,
        app_id: Any,
        secrets: Any,
        user_auth_token: Any = None,
        force_english: bool = True,
        **kwargs: Any,
    ) -> Any:
        """Fabrica assincrona."""
        total_started = time.perf_counter()
        self = cls()
        # Use the shared UI writer so login output does not collide with logs
        # or progress bars, and always terminates the status line cleanly.
        ui.step_inline("Logando...")
        self.secrets = secrets
        # Usa o App ID padrão quando a configuração não define outro.
        # Não comparar o ID padrão com uma condição especial para baixar bundle:
        # ele deve ser tentado primeiro como qualquer outro ID configurado.
        self.id = str(app_id or DEFAULT_APP_ID).strip()
        self.force_english = force_english

        bundle_started = time.perf_counter()
        force_bundle_refresh = os.environ.get(
            "QOBUZ_DL_FORCE_BUNDLE_REFRESH", ""
        ).strip().lower() in {"1", "true", "yes", "on"}
        # The OAuth desktop app and Web Player use different app-secret pairs.
        # A Web Player refresh would silently invalidate a valid OAuth setup.
        allow_bundle_refresh = self.id != OAUTH_APP_ID
        bundle_refreshed = False

        async def refresh_bundle(reason: str) -> bool:
            """Atualiza App ID/segredos somente quando necessário.

            Retorna True se encontrou uma configuração diferente e utilizável.
            Nunca registra os segredos no log.
            """
            nonlocal bundle_refreshed
            if not Bundle:
                logger.warning(
                    "Bundle indisponível; não foi possível atualizar a configuração."
                )
                return False
            try:
                b = await Bundle.create()
                fresh_id = str(b.get_app_id() or "").strip()
                fresh_secrets = list(
                    dict.fromkeys(
                        secret for secret in b.get_secrets().values() if secret
                    )
                )
            except Exception as exc:
                logger.warning(
                    "Falha ao atualizar App ID/segredos pelo bundle (%s).",
                    type(exc).__name__,
                )
                return False

            if not fresh_id or not fresh_secrets:
                logger.warning("Bundle não forneceu App ID e segredos utilizáveis.")
                return False

            changed = fresh_id != self.id or fresh_secrets != list(self.secrets or [])
            if changed:
                self.id = fresh_id
                self.secrets = fresh_secrets
                logger.info("Configuração de API atualizada pelo bundle (%s).", reason)
            else:
                logger.info("Bundle consultado; App ID/segredos continuam iguais.")
            bundle_refreshed = True
            return changed

        # Caminho padrão: sempre tente primeiro o App ID local/padrão.
        # O bundle NÃO é consultado só porque o ID é o padrão nem porque faltam
        # segredos: a recuperação ocorre após uma rejeição explícita da API.
        # A variável de ambiente permanece como opção de atualização manual.
        if force_bundle_refresh and allow_bundle_refresh:
            await refresh_bundle("forçada")
        elif force_bundle_refresh:
            logger.info(
                "Atualização do bundle ignorada: a autenticação usa o APP_ID OAuth."
            )
        else:
            logger.debug(
                "Usando App ID %s; bundle adiado até uma rejeição da API.", self.id
            )
        _log_startup_timing(
            "bundle/App ID inicial", time.perf_counter() - bundle_started
        )

        headers = {}
        if self.force_english:
            headers.update(
                {
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
                    "Accept": "application/json, text/plain, */*",
                    "Accept-Language": "en-US,en;q=0.9",
                    "X-App-Language": "en",
                    "X-App-Region": "US",
                    "Sec-Ch-Ua": '"Chromium";v="124", "Google Chrome";v="124", "Not-A.Brand";v="99"',
                    "Sec-Ch-Ua-Mobile": "?0",
                    "Sec-Ch-Ua-Platform": '"Windows"',
                    "Sec-Fetch-Dest": "empty",
                    "Sec-Fetch-Mode": "cors",
                    "Sec-Fetch-Site": "same-site",
                    "X-App-Id": self.id,
                }
            )
        else:
            headers.update(
                {
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                    "X-App-Id": self.id,
                }
            )

        http_client_started = time.perf_counter()
        client_timeout = httpx.Timeout(None, connect=15.0, read=90.0)
        self.session = make_client(
            headers=headers,
            timeout=client_timeout,
            max_connections=50,
            max_keepalive_connections=32,
        )
        _log_startup_timing(
            "criação do cliente HTTP", time.perf_counter() - http_client_started
        )
        self.uat = None
        self.user_auth_token = None

        try:
            auth_started = time.perf_counter()
            try:
                await self.auth(email, pwd, user_auth_token)
            except AuthenticationError:
                # Não confundir senha/token inválido com App ID desatualizado.
                raise
            except httpx.HTTPStatusError as exc:
                # Só tenta recuperar com o bundle em erros HTTP de cliente que
                # podem indicar App ID inválido. Erros de rede/servidor não
                # disparam uma busca lenta e desnecessária pelo bundle.
                if (
                    not allow_bundle_refresh
                    or not _is_app_id_rejection(exc)
                    or bundle_refreshed
                ):
                    raise
                refreshed = await refresh_bundle(
                    "rejeição explícita do App ID durante autenticação"
                )
                if not refreshed:
                    raise
                self._aplicar_app_id_no_cliente()
                self.uat = None
                self.user_auth_token = None
                await self.auth(email, pwd, user_auth_token)
            _log_startup_timing(
                "auth total (login + perfil)", time.perf_counter() - auth_started
            )

            cfg_started = time.perf_counter()
            try:
                await self.cfg_setup()
            except InvalidAppSecretError:
                # Se não há segredos locais utilizáveis, só então recorre ao
                # bundle para recuperá-los. Não atrasa o caminho normal.
                if bundle_refreshed or not allow_bundle_refresh:
                    raise
                refreshed = await refresh_bundle("segredos ausentes ou inválidos")
                if not refreshed:
                    raise
                self._aplicar_app_id_no_cliente()
                await self.cfg_setup()
            else:
                if (
                    getattr(self, "_secret_validation_all_invalid", False)
                    and not bundle_refreshed
                    and allow_bundle_refresh
                ):
                    # Só atualizar se todos os segredos foram rejeitados
                    # explicitamente; falhas de rede não disparam scraping.
                    refreshed = await refresh_bundle("segredos locais rejeitados")
                    if refreshed:
                        self._aplicar_app_id_no_cliente()
                        await self.cfg_setup()
            _log_startup_timing(
                "cfg_setup/validação dos segredos", time.perf_counter() - cfg_started
            )
        except BaseException:
            await self.close()
            raise
        _log_startup_timing("Client.create total", time.perf_counter() - total_started)
        return self

    def _aplicar_app_id_no_cliente(self) -> None:
        """Grava o App ID atual no cabeçalho do cliente HTTP (se já existir)."""
        if self.session is not None:
            self.session.headers.update({"X-App-Id": self.id})

    async def close(self) -> None:
        if self.session is not None:
            await self.session.aclose()
        cache = getattr(self, "_metadata_cache", None)
        fechar = getattr(cache, "close", None)
        if callable(fechar):
            await fechar()

    async def __aenter__(self) -> Any:
        return self

    async def __aexit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        await self.close()

    def _normalize_json_strings(self, obj: Any) -> Any:
        if isinstance(obj, str):
            if "..." in obj and "://" not in obj:
                obj = obj.replace("...", "…")
            return unicodedata.normalize("NFC", obj)
        elif isinstance(obj, dict):
            return {k: self._normalize_json_strings(v) for k, v in obj.items()}
        elif isinstance(obj, list):
            return [self._normalize_json_strings(item) for item in obj]
        else:
            return obj

    def _token_candidates(self, user_auth_token: Any = None) -> Any:
        """Retorna o token efetivo, aceitando os nomes usados pelo projeto."""
        candidates = (
            user_auth_token,
            getattr(self, "uat", None),
            getattr(self, "user_auth_token", None),
        )
        return next((str(token).strip() for token in candidates if token), "")

    async def auth(self, email: Any, pwd: Any, user_auth_token: Any = None) -> None:
        token = _resolve_user_auth_token(self, user_auth_token)
        if token:
            self.uat = token
            self.user_auth_token = token
            if self.session is not None:
                self.session.headers.update({"X-User-Auth-Token": token})
        elif len(pwd or "") > 60:
            self.uat = str(pwd).strip()
            self.user_auth_token = self.uat
            if self.session is not None:
                self.session.headers.update({"X-User-Auth-Token": self.uat})
        else:
            login_request_started = time.perf_counter()
            usr_info = await self.api_call("user/login", email=email, pwd=pwd)
            _log_startup_timing(
                "requisição user/login", time.perf_counter() - login_request_started
            )
            if not usr_info.get("user", {}).get("credential", {}).get("parameters"):
                logger.info(
                    f"{YELLOW}[!] Conta gratuita detectada ou validacao ignorada.{OFF}"
                )
            login_token: Any = usr_info["user_auth_token"]
            self.uat = login_token
            self.user_auth_token = login_token
            if self.session is not None:
                self.session.headers.update({"X-User-Auth-Token": login_token})

        try:
            # A consulta de perfil é informativa: não deve deixar o login preso
            # por até quatro tentativas longas quando o Qobuz está lento.
            raw_user_info = await self.api_call(
                "user/get",
                _request_timeout=httpx.Timeout(8.0, connect=3.0),
                _max_attempts=2,
            )
            self.user_info = raw_user_info.get("user", raw_user_info) or {}
            cred = self.user_info.get("credential") or {}
            self.label = cred.get("parameters", {}).get("short_label") or cred.get(
                "description", "Membro Qobuz"
            )
            self.user_id = self.user_info.get("id")

            sub = self.check_subscription()
            if sub["is_active"]:
                ui.ok(ui.tail("Logado", f"Assinatura: {self.label}"))
            else:
                ui.warn(
                    ui.tail("Logado, mas a assinatura está INATIVA", f"{sub['status']}")
                )
        except AuthenticationError:
            # Token explicitamente rejeitado não pode ser tratado como uma
            # simples falha informativa de perfil: o chamador precisa renovar.
            raise
        except Exception:
            ui.warn("Validação do perfil ignorada.")
            self.label = "Studio"
            self.user_id = None

    def _find_subscription(self, value: Any) -> Any:
        """Procura somente dados reais de assinatura no JSON, sem inferencia falsa."""
        if isinstance(value, dict):
            direct = value.get("subscription")
            if isinstance(direct, dict):
                return direct
            for key in ("user", "account", "profile", "credential"):
                found = self._find_subscription(value.get(key))
                if found is not None:
                    return found
        return None

    def check_subscription(self) -> dict[str, Any]:
        user_info = self.user_info or {}
        sub = self._find_subscription(user_info)
        if not isinstance(sub, dict):
            return {
                "is_active": False,
                "status": "Inativa / Sem Assinatura",
                "offer": "Nenhuma / Gratuita",
                "start_date": None,
                "end_date": None,
                "is_canceled": False,
                "periodicity": "N/A",
                "household_size_max": 1,
                "raw": {},
            }

        offer_raw = sub.get("offer") or "n/a"
        offer = str(offer_raw).capitalize()
        start_date = sub.get("start_date") or sub.get("start")
        end_date = sub.get("end_date") or sub.get("end")
        is_canceled = bool(sub.get("is_canceled", False))
        periodicity = sub.get("periodicity") or "N/A"
        household_size_max = sub.get("household_size_max", 1)

        is_free = offer.lower() in {"free", "gratuita", "gratuito", "none", "na"}
        is_active = not is_free

        if end_date:
            try:
                end_dt = datetime.strptime(str(end_date)[:10], "%Y-%m-%d").date()
                if end_dt >= date.today():
                    is_active = is_active
                else:
                    is_active = False
            except (TypeError, ValueError):
                logger.debug("Não foi possível interpretar end_date=%r", end_date)
                end_date = None

        if is_canceled:
            if end_date:
                try:
                    end_dt = datetime.strptime(str(end_date)[:10], "%Y-%m-%d").date()
                    if end_dt >= date.today():
                        status = f"Cancelada (Ativa até {end_date})"
                        is_active = True
                    else:
                        status = f"Expirada em {end_date}"
                        is_active = False
                except (TypeError, ValueError):
                    status = "Cancelada"
                    is_active = False
            else:
                status = "Cancelada"
                is_active = False
        elif end_date:
            try:
                end_dt = datetime.strptime(str(end_date)[:10], "%Y-%m-%d").date()
                if end_dt >= date.today():
                    status = f"Ativa (Renovação em {end_date})"
                else:
                    status = f"Expirada em {end_date}"
                    is_active = False
            except (TypeError, ValueError):
                status = "Ativa"
        else:
            status = "Ativa" if is_active else "Inativa"

        return {
            "is_active": is_active,
            "status": status,
            "offer": offer,
            "start_date": start_date,
            "end_date": end_date,
            "is_canceled": is_canceled,
            "periodicity": periodicity,
            "household_size_max": household_size_max,
            "raw": sub,
        }

    async def get_user_profile(self) -> dict[str, Any]:
        raw = await self.api_call("user/get")
        self.user_info = raw.get("user", raw)
        return self.user_info

    def _modern_sig(self, epoint: Any, params: Any, sec: Any) -> Any:
        object_, method = epoint.split("/")
        r_sig = [object_, method]
        for key in sorted(params):
            value = params[key]
            if key not in ("request_ts", "request_sig") and isinstance(
                value, (str, int, float)
            ):
                r_sig.extend((key, str(value)))
        r_sig.extend((str(params["request_ts"]), sec))
        return hashlib.md5("".join(r_sig).encode("utf-8")).hexdigest()

    @staticmethod
    def _b64url_decode(value: Any) -> Any:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))

    def _derive_session_key(self) -> Any:
        """Derive session key from Qobuz API response."""
        if not _CRYPTO_AVAILABLE:
            raise RuntimeError(
                "cryptography não está disponível (extra opcional): a sessão "
                "segmentada precisa dele. Instale com: "
                'pip install "qobuz-dl-ultra[crypto]"'
            )
        salt, info = self.session_infos.split(".")
        hkdf = HKDF(
            algorithm=hashes.SHA256(),
            length=16,
            salt=self._b64url_decode(salt),
            info=self._b64url_decode(info),
        )
        return hkdf.derive(bytes.fromhex(self.sec))

    def _unwrap_track_key(self, key_token: Any) -> Any:
        """Unwrap encrypted track key."""
        if not _CRYPTO_AVAILABLE:
            raise RuntimeError(
                "cryptography não está disponível (extra opcional): abrir a "
                "chave da faixa segmentada precisa dele. Instale com: "
                'pip install "qobuz-dl-ultra[crypto]"'
            )
        _, wrapped, iv = key_token.split(".")
        decryptor = Cipher(
            algorithms.AES(self.session_key), modes.CBC(self._b64url_decode(iv))
        ).decryptor()
        padded = decryptor.update(self._b64url_decode(wrapped)) + decryptor.finalize()
        unpadder = padding.PKCS7(128).unpadder()
        return unpadder.update(padded) + unpadder.finalize()

    @asynccontextmanager
    async def _api_rate_slot(self) -> Any:
        """Reserva uma vaga da API no limitador da ponte de utilidades."""
        if AsyncLimiter is None or not isinstance(self, Client):
            yield
            return
        loop = asyncio.get_running_loop()
        try:
            if "QOBUZ_API_RATE_LIMIT" in os.environ:
                rate = float(os.environ["QOBUZ_API_RATE_LIMIT"])
                period = float(os.environ.get("QOBUZ_API_RATE_PERIOD", "1"))
            elif self.requests_per_minute:
                rate, period = self.requests_per_minute / 60.0, 1.0
            else:
                rate, period = 8.0, 1.0
        except ValueError:
            rate, period = 8.0, 1.0
        taxa = (max(1.0, rate), max(0.1, period))
        # Recria quando a taxa muda: o login (Client.create) pode criar
        # o limitador com o padrão antes de o config aplicar
        # requests_per_minute -- o limite configurado tem de valer.
        if (
            self._api_limiter is None
            or self._api_limiter_loop is not loop
            or getattr(self, "_api_limiter_taxa", None) != taxa
        ):
            self._api_limiter = AsyncLimiter(*taxa)
            self._api_limiter_loop = loop
            self._api_limiter_taxa = taxa
        async with self._api_limiter:
            yield

    async def api_call(self, epoint: Any, **kwargs: Any) -> Any:
        """Chamada à API com deduplicação em voo das leituras de metadados.

        ``album/get``/``track/get``/``artist/get``/``label/get``/
        ``catalog/search`` idênticos e simultâneos (prefetch do próximo
        álbum + uso real, classificação + download, faixa repetida)
        compartilham uma requisição só. Só o voo é compartilhado — o cache
        de metadados em disco continua sendo quem guarda resultado — e
        cada chamador recebe cópia profunda, porque os metadados são
        anotados/mutados por quem baixa. Escritas nunca são deduplicadas.
        """
        # Método solto em objeto de teste (SimpleNamespace) não tem os
        # atributos da classe: resolve pela classe quando faltar no objeto.
        sem_dedup = getattr(self, "_api_call_sem_dedup", None)
        if sem_dedup is None:

            def sem_dedup(*a: Any, **k: Any) -> Any:
                return Client._api_call_sem_dedup(self, *a, **k)

        if (
            epoint
            not in getattr(self, "_CACHEABLE_ENDPOINTS", Client._CACHEABLE_ENDPOINTS)
            or "sec" in kwargs
        ):
            return await sem_dedup(epoint, **kwargs)
        chave = (
            epoint,
            tuple(sorted((k, repr(v)) for k, v in kwargs.items())),
        )
        em_voo = getattr(self, "_meta_em_voo", None)
        if em_voo is None:
            em_voo = self._meta_em_voo = {}
        tarefa = em_voo.get(chave)
        if tarefa is None:
            tarefa = asyncio.ensure_future(sem_dedup(epoint, **kwargs))
            em_voo[chave] = tarefa

            def _limpar(_t: Any, _chave: Any = chave) -> None:
                if em_voo.get(_chave) is _t:
                    em_voo.pop(_chave, None)

            tarefa.add_done_callback(_limpar)
        return copy.deepcopy(await asyncio.shield(tarefa))

    async def _api_call_sem_dedup(self, epoint: Any, **kwargs: Any) -> Any:
        """Build, sign, execute, and normalize one Qobuz API request.

        ``_request_timeout`` and ``_max_attempts`` are internal controls used by
        best-effort startup checks. They are removed before API parameters are
        built, so they can never leak into a Qobuz request.
        """
        request_timeout = kwargs.pop("_request_timeout", None)
        max_attempts = kwargs.pop("_max_attempts", 4)
        if epoint == "user/login":
            # Prioriza token do objeto (self) sobre kwargs
            token = kwargs.get("user_auth_token") or getattr(
                self, "user_auth_token", None
            )
            if token:
                params = {
                    "user_auth_token": token,
                    "app_id": self.id,
                }
            else:
                params = {
                    "email": kwargs.get("email", ""),
                    "password": kwargs.get("pwd", ""),
                    "app_id": self.id,
                }
        elif epoint == "user/get":
            token = _resolve_user_auth_token(self, kwargs.get("user_auth_token"))
            params = {
                "app_id": self.id,
                "user_auth_token": token,
            }
        elif epoint == "track/getFileUrl":
            track_id = kwargs["id"]
            fmt_id = kwargs["fmt_id"]
            if int(fmt_id) not in (5, 6, 7, 27):
                raise InvalidQuality(
                    "ID de qualidade invalido: escolha entre 5, 6, 7 or 27"
                )
            params = {
                "track_id": track_id,
                "format_id": fmt_id,
                "intent": "stream",
            }
            unix = int(time.time())
            sec_to_use = kwargs.get("sec", self.sec)
            r_sig = f"trackgetFileUrlformat_id{fmt_id}intentstreamtrack_id{track_id}{unix}{sec_to_use}"
            params["request_ts"] = unix
            params["request_sig"] = hashlib.md5(r_sig.encode()).hexdigest()
        elif epoint == "session/start":
            params = {"profile": "qbz-1"}
            params["request_ts"] = int(time.time())
            params["request_sig"] = self._modern_sig(
                epoint, params, kwargs.get("sec", self.sec)
            )
        elif epoint == "file/url":
            track_id = kwargs["id"]
            fmt_id = kwargs["fmt_id"]
            if int(fmt_id) not in (6, 7, 27):
                raise InvalidQuality(
                    "ID de qualidade invalido: escolha entre 6, 7 or 27"
                )
            params = {
                "track_id": track_id,
                "format_id": fmt_id,
                "intent": "import",
            }
            params["request_ts"] = int(time.time())
            params["request_sig"] = self._modern_sig(
                epoint, params, kwargs.get("sec", self.sec)
            )
        elif epoint == "track/lyricsUrl":
            track_id = kwargs["track_id"]
            params = {"track_id": track_id}
            params["request_ts"] = int(time.time())
            params["request_sig"] = self._modern_sig(
                epoint, params, kwargs.get("sec", self.sec)
            )
        elif epoint == "favorite/getUserFavorites":
            unix = int(time.time())
            r_sig = "favoritegetUserFavorites" + str(unix) + kwargs.get("sec", self.sec)
            r_sig_hashed = hashlib.md5(r_sig.encode("utf-8")).hexdigest()
            params = {
                "app_id": self.id,
                "user_auth_token": getattr(self, "uat", None),
                "user_id": getattr(self, "user_id", None),
                "type": kwargs.get("fav_type", "albums"),
                "limit": kwargs.get("limit", 100),
                "offset": kwargs.get("offset", 0),
                "request_ts": unix,
                "request_sig": r_sig_hashed,
            }
        elif epoint in (
            "playlist/getUserPlaylists",
            "playlist/getUserPlaylistIds",
        ):
            # Endpoints assinados. `type` e `offset` (usados pela separação
            # entre playlists próprias e favoritadas) entram em `params`
            # ANTES da assinatura, que cobre todos os parâmetros enviados.
            # `limit` só vai quando informado: getUserPlaylistIds devolve a
            # coleção inteira e é paginada localmente.
            params = {
                key: kwargs[key]
                for key in ("limit", "type", "offset")
                if kwargs.get(key) is not None
            }
            user_id = kwargs.get("user_id") or getattr(self, "user_id", None)
            if user_id:
                params["user_id"] = user_id
            params["request_ts"] = int(time.time())
            params["request_sig"] = self._modern_sig(
                epoint, params, kwargs.get("sec", self.sec)
            )
        else:
            params = {"app_id": self.id}
            if getattr(self, "force_english", True):
                params["lang"] = "en"
                params["locale"] = "en_US"
            val_id = kwargs.get("id")
            for k, v in kwargs.items():
                if k not in ["id", "sec", "fmt_id"] and v is not None:
                    params[k] = v
            if epoint == "album/get":
                params["album_id"] = val_id
            elif epoint == "track/get":
                params["track_id"] = val_id
            elif epoint == "playlist/get":
                params["playlist_id"] = val_id
                params["extra"] = "tracks"
            elif epoint == "artist/get":
                params["artist_id"] = val_id
                params["extra"] = "albums"
            elif epoint == "label/get":
                params["label_id"] = val_id
                params["extra"] = "albums"
            elif epoint == "playlist/create":
                params["user_auth_token"] = getattr(self, "uat", "")
                params["name"] = kwargs.get("name", "")
                params["description"] = kwargs.get("description", "")
                params["is_public"] = "1" if kwargs.get("is_public", False) else "0"
                params["is_collaborative"] = "0"
            elif epoint == "playlist/addTracks":
                params["user_auth_token"] = getattr(self, "uat", "")
                params["playlist_id"] = kwargs.get("playlist_id", "")
                params["track_ids"] = kwargs.get("track_ids", "")

        if epoint in [
            "user/login",
            "favorite/create",
            "playlist/create",
            "playlist/addTracks",
        ]:
            req_kwargs: dict[str, Any]
            method, req_kwargs = "post", {"data": params}
        elif epoint == "session/start":
            method, req_kwargs = (
                "post",
                {
                    "data": params,
                    "headers": {"Content-Type": "application/x-www-form-urlencoded"},
                },
            )
        else:
            method, req_kwargs = "get", {"params": params}

        mutable_endpoints = {
            "favorite/create",
            "playlist/create",
            "playlist/addTracks",
        }

        cache_key_method = getattr(self, "_metadata_cache_key", None)
        metadata_key = (
            cache_key_method(epoint, params) if callable(cache_key_method) else None
        )
        metadata_cache = getattr(self, "_metadata_cache", None)
        if metadata_key and metadata_cache is not None:
            cached = await metadata_cache.get(metadata_key)
            if cached is not None:
                logger.debug("Cache de metadados usado para '%s'.", epoint)
                return cached

        def _retryable(exc: Any) -> Any:
            if isinstance(exc, (httpx.RequestError, asyncio.TimeoutError)):
                if epoint not in mutable_endpoints:
                    return True
                return isinstance(
                    exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
                )
            if isinstance(exc, httpx.HTTPStatusError) and (
                method == "get" or epoint == "session/start"
            ):
                return (
                    exc.response.status_code == 429 or exc.response.status_code >= 500
                )
            return False

        exponential_wait = wait_exponential(multiplier=1, min=1, max=6)
        total_tentativas = max(1, int(max_attempts))
        # Aviso de demora: a chamada inteira (vaga do limitador, rede e
        # espera entre tentativas) é vigiada; o item é só o endpoint,
        # nunca parâmetro/query/token.
        async with vigiar_async(
            "consultando o Qobuz",
            servico="Qobuz",
            item=str(epoint),
            total_tentativas=total_tentativas,
        ) as espera_demora:

            def _antes_de_dormir(retry_state: Any) -> None:
                exc = (
                    retry_state.outcome.exception()
                    if retry_state.outcome is not None
                    else None
                )
                status = (
                    exc.response.status_code
                    if isinstance(exc, httpx.HTTPStatusError)
                    else 0
                )
                espera_demora.atualizar(
                    motivo=motivo_de_status(status) if status else "sem_resposta",
                    tentativa=retry_state.attempt_number + 1,
                    proxima_em=max(0.0, float(retry_state.next_action.sleep))
                    if retry_state.next_action is not None
                    else None,
                )

            async for attempt in AsyncRetrying(
                stop=stop_after_attempt(total_tentativas),
                wait=lambda retry_state: _retry_wait(retry_state, exponential_wait),
                retry=retry_if_exception(_retryable),
                before_sleep=_antes_de_dormir,
                reraise=True,
            ):
                with attempt:
                    n = attempt.retry_state.attempt_number
                    if n > 1:
                        logger.debug(f"Retentativa de rede em '{epoint}' ({n}/4)...")
                    if request_timeout is not None:
                        req_kwargs["timeout"] = request_timeout
                    http_client = self.session
                    if http_client is None:
                        raise RuntimeError("Cliente HTTP ainda não foi inicializado.")
                    async with Client._api_rate_slot(self):
                        resp = await http_client.request(
                            method, self.base + epoint, **req_kwargs
                        )
                    if epoint == "user/login" and resp.status_code == 400:
                        text = resp.text.lower()
                        # Só classifica como credencial inválida quando a resposta
                        # menciona explicitamente credenciais/login. Uma mensagem
                        # como "invalid app_id" deve continuar como HTTPStatusError
                        # para permitir a recuperação pontual via bundle.
                        credential_markers = (
                            "credential",
                            "email",
                            "password",
                            "username",
                            "user_auth_token",
                            "invalid login",
                        )
                        if "invalid" in text and any(
                            marker in text for marker in credential_markers
                        ):
                            raise AuthenticationError("Invalid email or password.")
                    elif (
                        epoint
                        in [
                            "track/getFileUrl",
                            "favorite/getUserFavorites",
                            "file/url",
                            "track/lyricsUrl",
                        ]
                        and resp.status_code == 400
                    ):
                        body = resp.json()
                        raise InvalidAppSecretError(
                            f"Invalid app secret: {body}.\n" + RESET
                        )
                    if epoint == "user/get" and resp.status_code in {400, 401, 403}:
                        body = resp.text.lower()
                        app_rejection_markers = (
                            "app_id",
                            "app id",
                            "application id",
                            "invalid application",
                            "unknown application",
                        )
                        invalid_token_markers = (
                            "invalid token",
                            "invalid user_auth_token",
                            "user_auth_token",
                            "unauthorized",
                            "authentication",
                            "token expired",
                            "token is expired",
                        )
                        app_rejected = any(
                            marker in body for marker in app_rejection_markers
                        )
                        token_rejected = any(
                            marker in body for marker in invalid_token_markers
                        )
                        if app_rejected:
                            resp.raise_for_status()
                        if token_rejected or (
                            resp.status_code in {401, 403} and not app_rejected
                        ):
                            raise AuthenticationError(
                                "O Qobuz rejeitou o token de autenticação."
                            )
                        if resp.status_code == 400:
                            return {}
                    resp.raise_for_status()
                    data = resp.json()
                    normalized = self._normalize_json_strings(data)
                    if (
                        metadata_key
                        and isinstance(normalized, dict)
                        and metadata_cache is not None
                    ):
                        await metadata_cache.set(metadata_key, normalized)
                    return normalized

    async def multi_meta(self, epoint: Any, key: Any, id: Any, type: Any) -> Any:
        offset = 0
        limit = 50
        while True:
            j = await self.api_call(
                epoint, id=id, offset=offset, limit=limit, type=type
            )
            res = j[type] if type and type in j else j
            items_key = "tracks" if "playlist" in epoint else "albums"
            items = res.get(items_key, {}).get("items", [])
            if not items:
                break
            yield res
            offset += len(items)
            total_available = res.get(items_key, {}).get("total", res.get(key, 0))
            if offset >= total_available:
                break

    async def get_track_meta(self, id: Any) -> Any:
        return await self.api_call("track/get", id=id)

    async def get_track_lyrics_url(self, id: Any) -> Any:
        return await self.api_call("track/lyricsUrl", track_id=id)

    async def get_track_ids_from_list(
        self, tracks_list: list, *, auto: bool = False
    ) -> list:
        from qobuz_dl import fuzzy

        ui.emit(
            f"{CYAN}[*] Correspondencia de faixas Last.fm com o banco de dados Qobuz (correspondencia Fuzzy e modo interativo ativado)...{OFF}"
        )
        valid_track_ids = []
        AUTO_ACCEPT_THRESHOLD = 0.75
        PROMPT_THRESHOLD = 0.60
        for item in tracks_list:
            target_artist = item["artist"].lower()
            target_title = item["title"].lower()
            query = f"{item['artist']} {item['title']}"
            try:
                search_results = await self.search_tracks(query, limit=5)
                best_match_id = None
                best_match_name = ""
                highest_ratio = 0.0
                if (
                    search_results
                    and "tracks" in search_results
                    and search_results["tracks"]["items"]
                ):
                    for q_track in search_results["tracks"]["items"]:
                        q_artist_raw = q_track.get("performer", {}).get(
                            "name", "Unknown"
                        )
                        q_title_raw = q_track.get("title", "Unknown")
                        q_artist = q_artist_raw.lower()
                        q_title = q_title_raw.lower()
                        target_str = f"{target_artist} {target_title}"
                        q_str = f"{q_artist} {q_title}"
                        ratio = fuzzy.ratio(target_str, q_str)
                        if ratio > highest_ratio:
                            highest_ratio = ratio
                            best_match_id = q_track["id"]
                            best_match_name = f"{q_artist_raw} - {q_title_raw}"
                if highest_ratio >= AUTO_ACCEPT_THRESHOLD and best_match_id:
                    valid_track_ids.append(best_match_id)
                elif highest_ratio >= PROMPT_THRESHOLD and best_match_id:
                    if auto:
                        valid_track_ids.append(best_match_id)
                        ui.emit(
                            f"{GREEN} [+] Faixa aceita automaticamente (--auto).{OFF}"
                        )
                        continue
                    ui.emit(
                        f"\n{YELLOW}[?] Correspondencia limetrofe detectada "
                        f"({highest_ratio * 100:.0f}% de semelhanca){OFF}"
                    )
                    ui.emit(f" Target (Last.fm): {item['artist']} - {item['title']}")
                    ui.emit(f" Found (Qobuz) : {best_match_name}")
                    choice = (
                        (
                            await perguntar_async(
                                f"{CYAN} Voce quer baixar esta faixa de qualquer maneira? [y/n]: {OFF}"
                            )
                        )
                        .strip()
                        .lower()
                    )
                    if choice == "y":
                        valid_track_ids.append(best_match_id)
                        ui.emit(f"{GREEN} [+] Faixa aceita manualmente.{OFF}")
                    else:
                        ui.emit(f"{RED} [-] Faixa ignorada manualmente.{OFF}")
                else:
                    ui.emit(
                        f"{YELLOW}[!] Pulando: '{query}' (A melhor combinacao foi apenas "
                        f"{highest_ratio * 100:.0f}% similar){OFF}"
                    )
            except Exception as e:
                ui.emit(f"{RED}[!] Erro ao procurar por '{query}': {e}{OFF}")
        ui.emit(
            f"\n{GREEN}[+] Combinado com sucesso {len(valid_track_ids)} "
            f"Fora de {len(tracks_list)} faixas!{OFF}"
        )
        return valid_track_ids

    async def search_by_isrc(self, isrc: str) -> Any:
        if not isrc:
            return None
        try:
            results = await self.api_call(
                "catalog/search", query=isrc.strip().upper(), type="tracks", limit=5
            )
            items = (results or {}).get("tracks", {}).get("items", [])
            expected = isrc.strip().upper()
            for item in items:
                if (
                    isinstance(item, dict)
                    and str(item.get("isrc") or "").strip().upper() == expected
                    and item.get("id")
                ):
                    return item["id"]
        except Exception as e:
            logger.debug(f"Falha na pesquisa ISRC para {isrc}: {e}")
        return None

    async def search_by_upc(self, upc: str) -> Any:
        if not upc:
            return None
        try:
            results = await self.api_call(
                "catalog/search", query=upc.strip(), type="albums", limit=1
            )
            items = (results or {}).get("albums", {}).get("items", [])
            if items:
                return items[0].get("id")
        except Exception as e:
            logger.debug(f"Falha na pesquisa UPC para {upc}: {e}")
        return None

    async def match_external_tracks(self, tracks: list, auto: bool = False) -> list:
        matched_ids = []
        isrc_hits = 0
        isrc_misses = 0
        for track in tracks:
            isrc = (track.get("isrc") or "").strip().upper()
            if isrc:
                qid = await self.search_by_isrc(isrc)
                if qid:
                    matched_ids.append(qid)
                    isrc_hits += 1
                    continue
                isrc_misses += 1
            # Avaliar uma faixa por vez preserva a ordem da playlist mesmo
            # quando outra faixa não encontra correspondência.
            fuzzy_ids = await self.get_track_ids_from_list([track], auto=auto)
            if fuzzy_ids:
                matched_ids.extend(fuzzy_ids[:1])
        if isrc_hits or isrc_misses:
            logger.info(
                f"{GREEN}[+] ISRC: {isrc_hits} match(es) exato(s){OFF}"
                + (
                    f", {YELLOW}{isrc_misses} miss(es) -> fuzzy fallback{OFF}"
                    if isrc_misses
                    else ""
                )
            )
        return matched_ids

    async def _search(self, kind: str, query: Any, limit: Any) -> Any:
        """Busca no catálogo; em erro devolve ``{}`` (nenhum resultado) e AVISA.

        Os chamadores tratam ``{}`` como "sem resultado" e seguem, então a falha
        não pode derrubar a busca. Mas ela também não pode passar por "nada
        encontrado": token vencido ou rede fora apareceriam como busca vazia.
        O aviso mostra a causa; o detalhe completo vai para o nível DEBUG.
        """
        try:
            return await self.api_call(
                "catalog/search", query=query, type=kind, limit=limit
            )
        except Exception as exc:
            logger.warning(
                "A busca de %s falhou (%s: %s); tratada como sem resultados.",
                kind,
                type(exc).__name__,
                exc,
            )
            logger.debug("Detalhe da falha na busca de %s", kind, exc_info=True)
            return {}

    async def search_albums(self, query: Any, limit: int = 20) -> Any:
        return await self._search("albums", query, limit)

    async def search_tracks(self, query: Any, limit: int = 20) -> Any:
        return await self._search("tracks", query, limit)

    async def create_qobuz_playlist(
        self, name: str, description: str = "", is_public: bool = False
    ) -> Any:
        try:
            resp = await self.api_call(
                "playlist/create",
                name=name,
                description=description,
                is_public=is_public,
            )
            pl_id = str(resp.get("id") or resp.get("playlist", {}).get("id", ""))
            if pl_id:
                logger.info(
                    f"{GREEN}[+] Playlist criada no Qobuz: '{name}' (ID: {pl_id}){OFF}"
                )
            return pl_id or None
        except Exception as e:
            logger.info(f"{RED}[!] Erro ao criar playlist no Qobuz: {e}{OFF}")
            return None

    async def add_tracks_to_qobuz_playlist(
        self, playlist_id: str, track_ids: list
    ) -> bool:
        BATCH = 50
        success = True
        for i in range(0, len(track_ids), BATCH):
            batch = track_ids[i : i + BATCH]
            try:
                await self.api_call(
                    "playlist/addTracks",
                    playlist_id=playlist_id,
                    track_ids=",".join(str(t) for t in batch),
                )
            except Exception as e:
                logger.info(
                    f"{YELLOW}[!] Erro ao adicionar faixas a playlist {playlist_id}: {e}{OFF}"
                )
                success = False
        return success

    async def search_playlists(self, query: Any, limit: int = 20) -> Any:
        return await self._search("playlists", query, limit)

    async def search_artists(self, query: Any, limit: int = 20) -> Any:
        return await self._search("artists", query, limit)

    async def get_favorites(
        self,
        fav_type: str = "albums",
        limit: int = 100,
        offset: int = 0,
        *,
        strict: bool = False,
    ) -> Any:
        """Return one page of favorites.

        Interactive browsing keeps the historical best-effort behavior. Sync
        callers can pass ``strict=True`` so a provider failure is never
        mistaken for an empty account.
        """
        try:
            return await self.api_call(
                "favorite/getUserFavorites",
                fav_type=fav_type,
                limit=limit,
                offset=offset,
            )
        except Exception as e:
            if strict:
                raise
            logger.error(f"{RED}[!] API Error fetching favorites: {e}{OFF}")
            return {}

    async def get_all_favorites(
        self,
        fav_type: str = "albums",
        *,
        page_size: int = 500,
        max_pages: int = 400,
    ) -> Any:
        """Fetch every favorites page and return ``(items, reported_total)``.

        This is intentionally strict: malformed responses and network errors
        propagate so catalog synchronization cannot interpret them as mass
        removals. The provider can occasionally return an overlapping page;
        duplicate IDs are discarded and an incomplete result is rejected
        instead of being mistaken for a complete synchronization.
        """
        try:
            page_size = int(page_size)
            max_pages = int(max_pages)
        except (TypeError, ValueError) as exc:
            raise ValueError("page_size e max_pages precisam ser inteiros") from exc
        if page_size <= 0 or max_pages <= 0:
            raise ValueError("page_size e max_pages precisam ser maiores que zero")

        items = []
        seen_ids = set()
        total = None
        offset = 0
        for _ in range(max_pages):
            response = await self.get_favorites(
                fav_type=fav_type,
                limit=page_size,
                offset=offset,
                strict=True,
            )
            block = response.get(fav_type) if isinstance(response, dict) else None
            if not isinstance(block, dict):
                raise ValueError(f"resposta sem o bloco {fav_type!r}")
            page = block.get("items") or []
            if not isinstance(page, list):
                raise ValueError(f"itens de favoritos inválidos em {fav_type!r}")
            if total is None and block.get("total") is not None:
                try:
                    total = int(block["total"])
                except (TypeError, ValueError):
                    total = None

            for item in page:
                item_id = item.get("id") if isinstance(item, dict) else None
                if item_id in (None, ""):
                    items.append(item)
                    continue
                item_key = str(item_id)
                if item_key not in seen_ids:
                    seen_ids.add(item_key)
                    items.append(item)

            if not page:
                if total is not None and len(items) < total:
                    raise RuntimeError(
                        f"paginação de favoritos incompleta: "
                        f"{len(items)} de {total} itens coletados"
                    )
                return items, total

            if total is not None and len(items) >= total:
                return items[:total], total

            offset += len(page)

            # Se o endpoint ignorou o offset ou devolveu páginas sobrepostas,
            # não continue até o limite arbitrário retornando uma lista parcial.
            if total is not None and offset >= total:
                raise RuntimeError(
                    f"paginação de favoritos incompleta: "
                    f"{len(items)} de {total} itens únicos coletados"
                )
        raise RuntimeError("paginação de favoritos excedeu o limite de segurança")

    def _playlist_user_id(self) -> Any:
        user_id = getattr(self, "user_id", None)
        user = getattr(self, "user", None)
        if user_id is None and isinstance(user, dict):
            user_id = user.get("id")
        if user_id is None or str(user_id).strip() == "":
            raise RuntimeError(
                "Identidade da conta ausente; não é possível separar playlists"
            )
        return str(user_id)

    @staticmethod
    def _playlist_matches_user(item: Any, user_id: Any, playlist_type: Any) -> Any:
        if not isinstance(item, dict) or item.get("id") is None:
            return False
        owner = item.get("owner")
        owner_id = owner.get("id") if isinstance(owner, dict) else None
        if owner_id is None:
            logger.debug("Playlist %s sem owner.id; omitida", item.get("id"))
            return False
        own = str(owner_id) == user_id
        return own if playlist_type == "owner" else not own

    async def get_user_playlists(
        self, limit: int = 100, playlist_type: str = "owner", offset: int = 0
    ) -> Any:
        """Return a relationship-filtered page, retaining raw pagination counts."""
        if playlist_type not in ("owner", "subscriber"):
            raise ValueError("playlist_type deve ser 'owner' ou 'subscriber'")
        if limit < 1 or offset < 0:
            raise ValueError("limit deve ser positivo e offset não negativo")
        user_id = self._playlist_user_id()
        response = await self.api_call(
            "playlist/getUserPlaylists",
            type=playlist_type,
            limit=limit,
            offset=offset,
            user_id=user_id,
        )
        block = response.get("playlists") if isinstance(response, dict) else None
        if isinstance(block, dict) and isinstance(block.get("items"), list):
            raw = block["items"]
            filtered = [
                item
                for item in raw
                if self._playlist_matches_user(item, user_id, playlist_type)
            ]
            return {
                **response,
                "playlists": {
                    **block,
                    "items": filtered,
                    "_raw_count": len(raw),
                },
            }
        if playlist_type == "subscriber":
            raise RuntimeError("A API não retornou playlists favoritadas")

        # Este endpoint fornece a coleção de IDs; paginar localmente uma só vez.
        id_response = await self.api_call(
            "playlist/getUserPlaylistIds",
            user_id=user_id,
        )
        playlist_ids = (
            id_response.get("playlist_ids") if isinstance(id_response, dict) else None
        )
        if not isinstance(playlist_ids, list):
            raise RuntimeError("A API não retornou IDs de playlists próprias")
        raw_ids = playlist_ids[offset : offset + limit]
        items = []
        for playlist_id in raw_ids:
            try:
                playlist = await self.api_call("playlist/get", id=playlist_id)
            except Exception as exc:
                logger.debug("Falha ao buscar playlist %s: %s", playlist_id, exc)
                continue
            if self._playlist_matches_user(playlist, user_id, "owner"):
                items.append(playlist)
        return {
            "playlists": {
                "items": items,
                "total": len(playlist_ids),
                "_raw_count": len(raw_ids),
            }
        }

    async def get_all_user_playlists(
        self, playlist_type: str = "owner", *, page_size: int = 50, max_pages: int = 100
    ) -> Any:
        """Advance by raw rows, not by the number surviving ownership filtering."""
        if playlist_type not in ("owner", "subscriber"):
            raise ValueError("playlist_type deve ser 'owner' ou 'subscriber'")
        if page_size < 1 or max_pages < 1:
            raise ValueError("page_size e max_pages devem ser positivos")
        items = []
        seen = set()
        offset = 0
        for _ in range(max_pages):
            response = await self.get_user_playlists(
                limit=page_size,
                playlist_type=playlist_type,
                offset=offset,
            )
            block = response.get("playlists", {})
            page = block.get("items", [])
            raw_count = block.get("_raw_count", len(page))
            raw_total = block.get("total")
            try:
                raw_total = int(raw_total) if raw_total is not None else None
            except (TypeError, ValueError):
                raw_total = None
            for item in page:
                if not isinstance(item, dict) or item.get("id") is None:
                    continue
                key = str(item["id"])
                if key not in seen:
                    items.append(item)
                    seen.add(key)
            offset += raw_count
            if not raw_count or (raw_total is not None and offset >= raw_total):
                return items, len(items)
        raise RuntimeError("paginação de playlists excedeu o limite de segurança")

    async def add_favorite_album(self, album_id: Any) -> Any:
        return await self.api_call(
            "favorite/create", album_ids=str(album_id), artist_ids="", track_ids=""
        )

    async def add_favorite_track(self, track_id: Any) -> Any:
        return await self.api_call(
            "favorite/create", track_ids=str(track_id), album_ids="", artist_ids=""
        )

    async def add_favorite(self, item_id: Any, item_type: str) -> Any:
        if item_type == "track":
            return await self.add_favorite_track(item_id)
        elif item_type == "album":
            return await self.add_favorite_album(item_id)
        else:
            raise ValueError(f"Tipo de favorito desconhecido: {item_type}")

    async def get_track_url(
        self, id: Any, fmt_id: Any, force_segments: bool = False
    ) -> Any:
        """URL de download da faixa, com deduplicação em voo.

        Pedidos idênticos simultâneos (faixa repetida na playlist, sonda do
        álbum sobreposta à faixa) compartilham UMA chamada à API em vez de
        N iguais. Só o voo é compartilhado: nada fica cacheado depois de
        concluir, então URL assinada nunca é servida velha e uma nova
        tentativa sempre busca URL fresca.
        """
        chave = (str(id), int(fmt_id), bool(force_segments))
        em_voo = getattr(self, "_track_url_em_voo", None)
        if em_voo is None:
            em_voo = self._track_url_em_voo = {}
        tarefa = em_voo.get(chave)
        if tarefa is None:
            tarefa = asyncio.ensure_future(
                self._get_track_url_sem_dedup(id, fmt_id, force_segments)
            )
            em_voo[chave] = tarefa

            def _limpar(_t: Any, _chave: Any = chave) -> None:
                if em_voo.get(_chave) is _t:
                    em_voo.pop(_chave, None)

            tarefa.add_done_callback(_limpar)
        resultado = await asyncio.shield(tarefa)
        # Cópia rasa: quem recebe pode anotar no dict sem contaminar os
        # outros que compartilharam o voo.
        return dict(resultado) if isinstance(resultado, dict) else resultado

    @staticmethod
    def _normalizar_resposta_track_url(track: Any) -> Any:
        """Contrato único da resposta de ``get_track_url``, venha de onde vier.

        O ``file/url`` (segmentado) manda ``bits_depth`` e a taxa em Hz
        (96000); o ``track/getFileUrl`` pode mandar o mesmo vocabulário.
        Quem consome lê ``bit_depth`` e a taxa em kHz (96.0) -- o
        ``_get_format`` do downloader indexa ``bit_depth`` direto, então
        resposta sem normalizar virava formato desconhecido. Valor vazio
        não bloqueia o fallback (``bit_depth: None`` com ``bits_depth``
        presente usa o ``bits_depth``) e taxa lixo (``None``, texto não
        numérico, bool, infinito) vira desconhecida em vez de derrubar o
        download com ``TypeError`` nem virar qualidade falsa.
        """
        if not isinstance(track, dict):
            return track
        if not track.get("bit_depth") and track.get("bits_depth"):
            track["bit_depth"] = track["bits_depth"]
        taxa = track.get("sampling_rate")
        if taxa is not None:
            numero: float | None = None
            if not isinstance(taxa, bool):
                try:
                    numero = float(str(taxa).strip().replace(",", "."))
                except (TypeError, ValueError):
                    numero = None
            if numero is None or not math.isfinite(numero) or numero <= 0:
                track["sampling_rate"] = None
            elif numero > 1000:
                track["sampling_rate"] = numero / 1000
            elif isinstance(taxa, str):
                track["sampling_rate"] = numero
        return track

    async def _get_track_url_sem_dedup(
        self, id: Any, fmt_id: Any, force_segments: bool = False
    ) -> Any:
        sub_info = self.check_subscription()
        if not sub_info["is_active"]:
            raise NoActiveSubscriptionError(
                f"Assinatura inativa ou expirada ({sub_info['status']}). Download bloqueado."
            )
        if int(fmt_id) == 5:
            return self._normalizar_resposta_track_url(
                await self.api_call("track/getFileUrl", id=id, fmt_id=fmt_id)
            )
        if not force_segments:
            try:
                track = await self.api_call("track/getFileUrl", id=id, fmt_id=fmt_id)
                if isinstance(track, dict) and "url" in track:
                    return self._normalizar_resposta_track_url(track)
            except Exception as e:
                logger.debug(f"track/getFileUrl falhou, caindo pro segmentado: {e}")
        http_client = self.session
        if http_client is None:
            raise RuntimeError("Cliente HTTP ainda não foi inicializado.")
        if self.session_id is None:
            async with self._session_init_lock:
                if self.session_id is None:
                    session = await self.api_call("session/start")
                    self.session_id = session["session_id"]
                    self.session_infos = session["infos"]
                    self.session_key = self._derive_session_key()
                    http_client.headers.update({"X-Session-Id": self.session_id})
        track = self._normalizar_resposta_track_url(
            await self.api_call("file/url", id=id, fmt_id=fmt_id)
        )
        if isinstance(track, dict) and "key" in track:
            track["raw_key"] = self._unwrap_track_key(track["key"])
        return track

    def get_artist_meta(self, id: Any) -> Any:
        return self.multi_meta("artist/get", "albums_count", id, None)

    async def get_artist_tracks(self, id: Any, limit: int = 20) -> Any:
        """Return the artist track collection, not the artist album pages."""
        response = await self.api_call(
            "artist/get", id=id, extra="tracks", limit=limit, offset=0
        )
        tracks = response.get("tracks", {}) if isinstance(response, dict) else {}
        items = tracks.get("items", []) if isinstance(tracks, dict) else []
        return items[:limit] if isinstance(items, list) else []

    def get_plist_meta(self, id: Any) -> Any:
        return self.multi_meta("playlist/get", "tracks_count", id, None)

    def get_label_meta(self, id: Any) -> Any:
        return self.multi_meta("label/get", "albums_count", id, None)

    async def get_album_meta(self, id: Any) -> Any:
        return await self.api_call("album/get", id=id)

    async def cfg_setup(self) -> None:
        """Valida os segredos em paralelo para reduzir a espera de inicialização.

        A validação é somente de leitura. Limitamos a concorrência para não
        sobrecarregar a API e cancelamos as tentativas restantes assim que um
        segredo válido for encontrado.
        """
        secrets = list(
            dict.fromkeys(secret for secret in (self.secrets or []) if secret)
        )
        if not secrets:
            raise InvalidAppSecretError("Nenhum segredo encontrado.")

        invalid_secret_errors = 0
        other_validation_errors = 0
        self._secret_validation_all_invalid = False

        async def validate(secret: Any) -> Any:
            nonlocal invalid_secret_errors, other_validation_errors
            try:
                # A validação serve apenas para escolher um segredo. Use um
                # timeout curto e uma tentativa: o fallback abaixo preserva o
                # comportamento anterior se a API estiver indisponível.
                await self.api_call(
                    "track/getFileUrl",
                    id=5966783,
                    fmt_id=5,
                    sec=secret,
                    _request_timeout=httpx.Timeout(8.0, connect=3.0),
                    _max_attempts=1,
                )
                return secret
            except asyncio.CancelledError:
                raise
            except InvalidAppSecretError:
                invalid_secret_errors += 1
                return None
            except Exception:
                other_validation_errors += 1
                return None

        # Pequeno limite de concorrência: reduz a latência sem lançar todas as
        # requisições de uma vez quando a lista de segredos for grande.
        semaphore = asyncio.Semaphore(min(4, len(secrets)))

        async def bounded_validate(secret: Any) -> Any:
            async with semaphore:
                return await validate(secret)

        tasks = [asyncio.create_task(bounded_validate(secret)) for secret in secrets]
        try:
            for completed, task in enumerate(asyncio.as_completed(tasks), start=1):
                candidate = await task
                if candidate:
                    self.sec = candidate
                    break
                logger.debug(
                    "Validacao de segredo concluida (%d/%d)", completed, len(secrets)
                )
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

        # Só buscar bundle automaticamente quando todos os segredos locais
        # foram rejeitados explicitamente. Falhas de rede/timeout não contam
        # como prova de configuração inválida.
        self._secret_validation_all_invalid = (
            not self.sec
            and invalid_secret_errors == len(secrets)
            and other_validation_errors == 0
        )

        # Mantém o fallback anterior para falhas transitórias ou endpoints que
        # não aceitam a chamada de teste, sem forçar uma consulta ao bundle.
        if not self.sec:
            self.sec = secrets[0]
