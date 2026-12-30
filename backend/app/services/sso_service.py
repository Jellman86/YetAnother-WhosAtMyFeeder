"""Outbound OAuth2 and OpenID Connect exchanges for opt-in owner sign-in.

Provider tokens are used ephemerally in memory solely to verify the signing-in
account's identity claims for owner allow-list matching and are never persisted.
"""

from __future__ import annotations

import asyncio
import base64
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass
import ipaddress
import json
import re
import socket
from time import monotonic
from typing import Any
from urllib.parse import parse_qsl, quote_plus, urlencode, urlsplit, urlunsplit

import httpx
import structlog

from app.services.oidc_protocol import (
    OidcProtocolError,
    OidcProviderMetadata,
    OidcUnknownKeyError,
    merge_oidc_claims_with_userinfo,
    oidc_needs_userinfo,
    parse_oidc_discovery_document,
    verify_oidc_id_token,
)
from app.services.sso_policy import (
    DEFAULT_OIDC_GROUP_CLAIM,
    DEFAULT_OIDC_SCOPES,
    SsoProvider,
    extract_verified_github_emails,
    is_blocked_oidc_ip,
    normalize_oidc_group_claim,
    normalize_oidc_issuer_url,
    normalize_oidc_scopes,
)
from app.utils.diagnostic_redaction import safe_error_message

log = structlog.get_logger()

GOOGLE_AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"

GITHUB_AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
GITHUB_TOKEN_URL = "https://github.com/login/oauth/access_token"
GITHUB_USER_URL = "https://api.github.com/user"
GITHUB_EMAILS_URL = "https://api.github.com/user/emails"

OIDC_DISCOVERY_CACHE_TTL_SECONDS = 300.0
OIDC_DISCOVERY_CACHE_MAX = 16
OIDC_JWKS_CACHE_TTL_SECONDS = 300.0
OIDC_JWKS_CACHE_MAX = 16
OIDC_JWKS_REFRESH_COOLDOWN_SECONDS = 30.0
OIDC_DNS_TIMEOUT_SECONDS = 3.0
OIDC_DISCOVERY_TIMEOUT_SECONDS = 10.0
OIDC_EXCHANGE_TIMEOUT_SECONDS = 15.0
OIDC_MAX_RESPONSE_BYTES = 256 * 1024
_OAUTH_ERROR_CODE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


class SsoProviderError(RuntimeError):
    """Raised when an upstream OAuth2 or OIDC discovery, token, or identity exchange fails."""


@dataclass(frozen=True)
class SsoIdentity:
    provider: SsoProvider
    subject: str | None = None
    email: str | None = None
    email_verified: Any = False
    user_id: Any = None
    verified_emails: tuple[str, ...] = ()
    groups: tuple[str, ...] = ()


@dataclass(frozen=True)
class _CachedDiscovery:
    metadata: OidcProviderMetadata
    expires_at: float


@dataclass(frozen=True)
class _CachedJwks:
    jwks: dict[str, Any]
    expires_at: float
    last_forced_refresh_at: float | None = None


_oidc_discovery_cache: "OrderedDict[str, _CachedDiscovery]" = OrderedDict()
_oidc_jwks_cache: "OrderedDict[str, _CachedJwks]" = OrderedDict()


def clear_oidc_caches() -> None:
    """Clear in-memory OIDC discovery and JWKS caches."""
    _oidc_discovery_cache.clear()
    _oidc_jwks_cache.clear()


def _extract_oauth_error_code(payload: Any) -> str | None:
    if isinstance(payload, dict):
        raw_error = payload.get("error")
        if isinstance(raw_error, str):
            candidate = raw_error.strip()
            if _OAUTH_ERROR_CODE_RE.fullmatch(candidate):
                return candidate
    return None


async def _verify_resolved_oidc_host_safe(url: str) -> None:
    """Resolve the endpoint hostname and block cloud metadata / link-local IPs before connecting."""
    parsed = urlsplit(url)
    hostname = (parsed.hostname or "").strip().rstrip(".")
    if not hostname:
        raise SsoProviderError("OIDC endpoint URL is missing a hostname")

    try:
        literal_ip = ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        if is_blocked_oidc_ip(literal_ip):
            raise SsoProviderError("OIDC endpoint points to a blocked address")
        return

    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    loop = asyncio.get_running_loop()
    try:
        infos = await asyncio.wait_for(
            loop.getaddrinfo(hostname, port, type=socket.SOCK_STREAM),
            timeout=OIDC_DNS_TIMEOUT_SECONDS,
        )
    except socket.gaierror:
        # Defer unresolvable hosts to httpx so real unreachable hosts fail closed and
        # mocked transport tests using synthetic domains continue to work.
        return
    except asyncio.TimeoutError as exc:
        raise SsoProviderError("OIDC endpoint DNS lookup timed out") from exc

    for info in infos:
        sockaddr = info[4]
        if not sockaddr or not isinstance(sockaddr[0], str):
            continue
        ip_text = sockaddr[0].split("%", 1)[0]
        try:
            resolved_ip = ipaddress.ip_address(ip_text)
        except ValueError:
            continue
        if is_blocked_oidc_ip(resolved_ip):
            raise SsoProviderError("OIDC endpoint resolved to a blocked address")


async def _request_bounded_json(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    label: str,
    max_bytes: int = OIDC_MAX_RESPONSE_BYTES,
    timeout_seconds: float = OIDC_DISCOVERY_TIMEOUT_SECONDS,
    headers: dict[str, str] | None = None,
    data: dict[str, str] | None = None,
    return_error_body: bool = False,
) -> tuple[int, Any]:
    """Fetch a JSON OIDC response with pre-connect DNS guard, identity encoding, streaming byte cap, and hard deadline."""
    await _verify_resolved_oidc_host_safe(url)
    req_headers = {
        "Accept": "application/json",
        "Accept-Encoding": "identity",
        **(headers or {}),
    }

    async def _stream_request() -> tuple[int, bytearray]:
        async with client.stream(
            method,
            url,
            headers=req_headers,
            data=data,
            follow_redirects=False,
            timeout=timeout_seconds,
        ) as response:
            for raw_encoding in response.headers.get_list("content-encoding"):
                for token in raw_encoding.split(","):
                    encoding = token.strip().lower()
                    if encoding and encoding != "identity":
                        raise SsoProviderError(f"{label} returned unsupported content encoding")
            raw_length = response.headers.get("content-length")
            if raw_length is not None:
                try:
                    if int(raw_length) > max_bytes:
                        raise SsoProviderError(f"{label} response exceeded maximum allowed size")
                except ValueError:
                    pass
            chunks = bytearray()
            async for chunk in response.aiter_bytes():
                chunks.extend(chunk)
                if len(chunks) > max_bytes:
                    raise SsoProviderError(f"{label} response exceeded maximum allowed size")
            return response.status_code, chunks

    try:
        status_code, raw_bytes = await asyncio.wait_for(_stream_request(), timeout=timeout_seconds)
    except asyncio.TimeoutError as exc:
        raise SsoProviderError(f"{label} request timed out") from exc

    if status_code != 200:
        if not return_error_body:
            return status_code, None
        try:
            return status_code, json.loads(raw_bytes.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return status_code, None

    try:
        return status_code, json.loads(raw_bytes.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise SsoProviderError(f"{label} returned invalid JSON") from exc


def _basic_auth_header(client_id: str, client_secret: str) -> str:
    # RFC 6749 §2.3.1 requires form-urlencoded client_id and client_secret before Base64.
    encoded_pair = f"{quote_plus(client_id)}:{quote_plus(client_secret)}".encode("utf-8")
    return f"Basic {base64.b64encode(encoded_pair).decode('ascii')}"


async def discover_oidc_provider(
    issuer_url: str,
    *,
    client: httpx.AsyncClient | None = None,
    now: float | None = None,
) -> OidcProviderMetadata:
    """Fetch, strictly verify, and cache an OIDC provider's discovery metadata."""
    try:
        normalized_issuer = normalize_oidc_issuer_url(issuer_url)
    except ValueError as exc:
        raise SsoProviderError(str(exc)) from exc
    if not normalized_issuer:
        raise SsoProviderError("OIDC issuer URL is missing")

    moment = monotonic() if now is None else now
    cached = _oidc_discovery_cache.get(normalized_issuer)
    if cached is not None and moment < cached.expires_at:
        _oidc_discovery_cache.move_to_end(normalized_issuer)
        return cached.metadata
    if cached is not None:
        _oidc_discovery_cache.pop(normalized_issuer, None)

    discovery_url = f"{normalized_issuer.rstrip('/')}/.well-known/openid-configuration"
    try:
        if client is not None:
            status_code, payload = await _request_bounded_json(
                client,
                "GET",
                discovery_url,
                label="OIDC discovery",
                max_bytes=64 * 1024,
                timeout_seconds=OIDC_DISCOVERY_TIMEOUT_SECONDS,
            )
        else:
            async with httpx.AsyncClient(
                timeout=OIDC_DISCOVERY_TIMEOUT_SECONDS,
                follow_redirects=False,
            ) as owned_client:
                status_code, payload = await _request_bounded_json(
                    owned_client,
                    "GET",
                    discovery_url,
                    label="OIDC discovery",
                    max_bytes=64 * 1024,
                    timeout_seconds=OIDC_DISCOVERY_TIMEOUT_SECONDS,
                )

        if status_code != 200:
            raise SsoProviderError(f"OIDC discovery returned HTTP {status_code}")
        metadata = parse_oidc_discovery_document(payload, expected_issuer=normalized_issuer)
    except (SsoProviderError, OidcProtocolError) as exc:
        log.warning("sso_oidc_discovery_failed", error=safe_error_message(exc))
        raise SsoProviderError("OIDC discovery failed") from exc
    except Exception as exc:
        log.warning("sso_oidc_discovery_failed", error=safe_error_message(exc))
        raise SsoProviderError("OIDC discovery failed") from exc

    _oidc_discovery_cache[normalized_issuer] = _CachedDiscovery(
        metadata=metadata,
        expires_at=moment + OIDC_DISCOVERY_CACHE_TTL_SECONDS,
    )
    _oidc_discovery_cache.move_to_end(normalized_issuer)
    while len(_oidc_discovery_cache) > OIDC_DISCOVERY_CACHE_MAX:
        _oidc_discovery_cache.popitem(last=False)
    return metadata


async def _fetch_oidc_jwks(
    jwks_uri: str,
    *,
    client: httpx.AsyncClient,
    force_refresh: bool = False,
    now: float | None = None,
) -> dict[str, Any]:
    moment = monotonic() if now is None else now
    cached = _oidc_jwks_cache.get(jwks_uri)
    if not force_refresh and cached is not None and moment < cached.expires_at:
        _oidc_jwks_cache.move_to_end(jwks_uri)
        return cached.jwks

    if (
        force_refresh
        and cached is not None
        and cached.last_forced_refresh_at is not None
        and (moment - cached.last_forced_refresh_at) < OIDC_JWKS_REFRESH_COOLDOWN_SECONDS
    ):
        raise SsoProviderError("OIDC JWKS refresh is on cooldown")

    status_code, payload = await _request_bounded_json(
        client,
        "GET",
        jwks_uri,
        label="OIDC JWKS",
        max_bytes=OIDC_MAX_RESPONSE_BYTES,
        timeout_seconds=OIDC_DISCOVERY_TIMEOUT_SECONDS,
    )
    if status_code != 200:
        raise SsoProviderError(f"OIDC JWKS endpoint returned HTTP {status_code}")
    if not isinstance(payload, dict) or not isinstance(payload.get("keys"), list):
        raise SsoProviderError("OIDC JWKS payload was invalid")

    _oidc_jwks_cache[jwks_uri] = _CachedJwks(
        jwks=payload,
        expires_at=moment + OIDC_JWKS_CACHE_TTL_SECONDS,
        last_forced_refresh_at=moment if force_refresh else (cached.last_forced_refresh_at if cached else None),
    )
    _oidc_jwks_cache.move_to_end(jwks_uri)
    while len(_oidc_jwks_cache) > OIDC_JWKS_CACHE_MAX:
        _oidc_jwks_cache.popitem(last=False)
    return payload


def build_authorization_url(
    provider: SsoProvider,
    *,
    client_id: str,
    redirect_uri: str,
    state: str,
    code_challenge: str,
) -> str:
    """Build the OAuth2 authorization URL with PKCE S256 and CSRF state for Google or GitHub."""
    if provider == "google":
        params = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email",
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "prompt": "select_account",
        }
        return f"{GOOGLE_AUTHORIZE_URL}?{urlencode(params)}"

    if provider == "github":
        params = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": "read:user user:email",
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        return f"{GITHUB_AUTHORIZE_URL}?{urlencode(params)}"

    raise SsoProviderError("Use build_oidc_authorization_url for generic OIDC providers")


def build_oidc_authorization_url(
    metadata: OidcProviderMetadata,
    *,
    client_id: str,
    redirect_uri: str,
    state: str,
    code_challenge: str,
    nonce: str,
    scopes: str = DEFAULT_OIDC_SCOPES,
) -> str:
    """Build the OIDC authorization URL with PKCE S256, CSRF state, and OIDC nonce."""
    try:
        normalized_scopes = normalize_oidc_scopes(scopes)
    except ValueError as exc:
        raise SsoProviderError(str(exc)) from exc

    parsed = urlsplit(metadata.authorization_endpoint)
    existing_params = parse_qsl(parsed.query, keep_blank_values=True)
    oidc_params = [
        ("client_id", client_id),
        ("redirect_uri", redirect_uri),
        ("response_type", "code"),
        ("scope", normalized_scopes),
        ("state", state),
        ("nonce", nonce),
        ("code_challenge", code_challenge),
        ("code_challenge_method", "S256"),
    ]
    merged_query = urlencode(existing_params + oidc_params)
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, merged_query, ""))


async def exchange_code_and_fetch_identity(
    provider: SsoProvider,
    *,
    code: str,
    code_verifier: str,
    redirect_uri: str,
    client_id: str,
    client_secret: str,
    oidc_issuer_url: str | None = None,
    oidc_nonce: str | None = None,
    oidc_group_claim: str = DEFAULT_OIDC_GROUP_CLAIM,
    oidc_allowed_identities: Sequence[str] | None = None,
) -> SsoIdentity:
    """Exchange an authorization code with PKCE and fetch verified identity claims."""
    try:
        async with httpx.AsyncClient(timeout=OIDC_EXCHANGE_TIMEOUT_SECONDS, follow_redirects=False) as client:
            if provider == "google":
                return await _exchange_google(
                    client,
                    code=code,
                    code_verifier=code_verifier,
                    redirect_uri=redirect_uri,
                    client_id=client_id,
                    client_secret=client_secret,
                )
            if provider == "github":
                return await _exchange_github(
                    client,
                    code=code,
                    code_verifier=code_verifier,
                    redirect_uri=redirect_uri,
                    client_id=client_id,
                    client_secret=client_secret,
                )
            return await _exchange_oidc(
                client,
                code=code,
                code_verifier=code_verifier,
                redirect_uri=redirect_uri,
                client_id=client_id,
                client_secret=client_secret,
                issuer_url=oidc_issuer_url,
                expected_nonce=oidc_nonce,
                group_claim=oidc_group_claim,
                allowed_identities=oidc_allowed_identities,
            )
    except SsoProviderError:
        raise
    except OidcProtocolError as exc:
        log.warning("sso_oidc_verification_failed", error=safe_error_message(exc))
        raise SsoProviderError("OIDC identity verification failed") from exc
    except Exception as exc:
        log.warning("sso_provider_exchange_failed", provider=provider, error=safe_error_message(exc))
        raise SsoProviderError("OAuth provider exchange failed") from exc


async def _exchange_google(
    client: httpx.AsyncClient,
    *,
    code: str,
    code_verifier: str,
    redirect_uri: str,
    client_id: str,
    client_secret: str,
) -> SsoIdentity:
    token_resp = await client.post(
        GOOGLE_TOKEN_URL,
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "code_verifier": code_verifier,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        },
        headers={"Accept": "application/json"},
    )
    token_resp.raise_for_status()
    token_payload = token_resp.json()
    access_token = token_payload.get("access_token") if isinstance(token_payload, dict) else None
    if not isinstance(access_token, str) or not access_token:
        raise SsoProviderError("Google token response did not contain an access token")

    userinfo_resp = await client.get(
        GOOGLE_USERINFO_URL,
        headers={"Authorization": f"Bearer {access_token}"},
    )
    userinfo_resp.raise_for_status()
    userinfo = userinfo_resp.json()
    if not isinstance(userinfo, dict):
        raise SsoProviderError("Google userinfo payload was invalid")

    subject = userinfo.get("sub")
    email = userinfo.get("email")
    return SsoIdentity(
        provider="google",
        subject=subject if isinstance(subject, str) else None,
        email=email if isinstance(email, str) else None,
        email_verified=userinfo.get("email_verified"),
    )


async def _exchange_github(
    client: httpx.AsyncClient,
    *,
    code: str,
    code_verifier: str,
    redirect_uri: str,
    client_id: str,
    client_secret: str,
) -> SsoIdentity:
    token_resp = await client.post(
        GITHUB_TOKEN_URL,
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "code_verifier": code_verifier,
            "redirect_uri": redirect_uri,
        },
        headers={"Accept": "application/json"},
    )
    token_resp.raise_for_status()
    token_payload = token_resp.json()
    access_token = token_payload.get("access_token") if isinstance(token_payload, dict) else None
    if not isinstance(access_token, str) or not access_token:
        raise SsoProviderError("GitHub token response did not contain an access token")

    gh_headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "YA-WAMF",
    }
    user_resp = await client.get(GITHUB_USER_URL, headers=gh_headers)
    user_resp.raise_for_status()
    user_payload = user_resp.json()
    if not isinstance(user_payload, dict):
        raise SsoProviderError("GitHub user payload was invalid")

    emails_resp = await client.get(GITHUB_EMAILS_URL, headers=gh_headers)
    emails_resp.raise_for_status()
    verified_emails = extract_verified_github_emails(emails_resp.json())

    return SsoIdentity(
        provider="github",
        user_id=user_payload.get("id"),
        verified_emails=tuple(verified_emails),
    )


async def _post_oidc_token_request(
    client: httpx.AsyncClient,
    *,
    metadata: OidcProviderMetadata,
    code: str,
    code_verifier: str,
    redirect_uri: str,
    client_id: str,
    client_secret: str,
) -> dict[str, Any]:
    base_form = {
        "grant_type": "authorization_code",
        "code": code,
        "code_verifier": code_verifier,
        "redirect_uri": redirect_uri,
    }

    if not client_secret:
        # PKCE-only public client (e.g. Pocket ID, Kanidm): never send client_secret or Basic auth.
        status_code, payload = await _request_bounded_json(
            client,
            "POST",
            metadata.token_endpoint,
            label="OIDC token",
            max_bytes=OIDC_MAX_RESPONSE_BYTES,
            timeout_seconds=OIDC_EXCHANGE_TIMEOUT_SECONDS,
            data={**base_form, "client_id": client_id},
            return_error_body=True,
        )
    else:
        supported = set(metadata.token_endpoint_auth_methods_supported)
        prefer_post = "client_secret_post" in supported and "client_secret_basic" not in supported
        if prefer_post:
            status_code, payload = await _request_bounded_json(
                client,
                "POST",
                metadata.token_endpoint,
                label="OIDC token",
                max_bytes=OIDC_MAX_RESPONSE_BYTES,
                timeout_seconds=OIDC_EXCHANGE_TIMEOUT_SECONDS,
                data={**base_form, "client_id": client_id, "client_secret": client_secret},
                return_error_body=True,
            )
        else:
            status_code, payload = await _request_bounded_json(
                client,
                "POST",
                metadata.token_endpoint,
                label="OIDC token",
                max_bytes=OIDC_MAX_RESPONSE_BYTES,
                timeout_seconds=OIDC_EXCHANGE_TIMEOUT_SECONDS,
                headers={"Authorization": _basic_auth_header(client_id, client_secret)},
                data=base_form,
                return_error_body=True,
            )
            # Some providers advertise both methods while registering a specific client as client_secret_post.
            if (
                status_code in {400, 401}
                and (not supported or "client_secret_post" in supported)
                and _extract_oauth_error_code(payload) == "invalid_client"
            ):
                status_code, payload = await _request_bounded_json(
                    client,
                    "POST",
                    metadata.token_endpoint,
                    label="OIDC token",
                    max_bytes=OIDC_MAX_RESPONSE_BYTES,
                    timeout_seconds=OIDC_EXCHANGE_TIMEOUT_SECONDS,
                    data={**base_form, "client_id": client_id, "client_secret": client_secret},
                    return_error_body=True,
                )

    if status_code != 200:
        log.warning(
            "sso_oidc_token_exchange_failed",
            status_code=status_code,
            oauth_error=_extract_oauth_error_code(payload) or "unknown",
        )
        raise SsoProviderError(f"OIDC token endpoint returned HTTP {status_code}")
    if not isinstance(payload, dict):
        raise SsoProviderError("OIDC token payload was invalid")
    return payload


async def _exchange_oidc(
    client: httpx.AsyncClient,
    *,
    code: str,
    code_verifier: str,
    redirect_uri: str,
    client_id: str,
    client_secret: str,
    issuer_url: str | None,
    expected_nonce: str | None,
    group_claim: str,
    allowed_identities: Sequence[str] | None = None,
) -> SsoIdentity:
    if not issuer_url:
        raise SsoProviderError("OIDC issuer URL is missing")
    if not expected_nonce:
        raise SsoProviderError("OIDC nonce is missing")
    try:
        normalized_group_claim = normalize_oidc_group_claim(group_claim)
    except ValueError as exc:
        raise SsoProviderError(str(exc)) from exc

    metadata = await discover_oidc_provider(issuer_url, client=client)
    token_payload = await _post_oidc_token_request(
        client,
        metadata=metadata,
        code=code,
        code_verifier=code_verifier,
        redirect_uri=redirect_uri,
        client_id=client_id,
        client_secret=client_secret,
    )

    id_token = token_payload.get("id_token")
    if not isinstance(id_token, str) or not id_token.strip():
        raise SsoProviderError("OIDC token response did not contain an id_token")

    jwks = await _fetch_oidc_jwks(metadata.jwks_uri, client=client)
    try:
        id_claims = verify_oidc_id_token(
            id_token,
            jwks=jwks,
            expected_issuer=metadata.issuer,
            client_id=client_id,
            expected_nonce=expected_nonce,
        )
    except OidcUnknownKeyError:
        refreshed_jwks = await _fetch_oidc_jwks(metadata.jwks_uri, client=client, force_refresh=True)
        id_claims = verify_oidc_id_token(
            id_token,
            jwks=refreshed_jwks,
            expected_issuer=metadata.issuer,
            client_id=client_id,
            expected_nonce=expected_nonce,
        )

    userinfo_payload: Any = None
    access_token = token_payload.get("access_token")
    if (
        metadata.userinfo_endpoint
        and isinstance(access_token, str)
        and access_token
        and oidc_needs_userinfo(
            id_claims,
            group_claim=normalized_group_claim,
            allowed_identities=allowed_identities,
        )
    ):
        status_code, userinfo_payload = await _request_bounded_json(
            client,
            "GET",
            metadata.userinfo_endpoint,
            label="OIDC userinfo",
            max_bytes=OIDC_MAX_RESPONSE_BYTES,
            timeout_seconds=OIDC_EXCHANGE_TIMEOUT_SECONDS,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if status_code != 200:
            raise SsoProviderError(f"OIDC userinfo endpoint returned HTTP {status_code}")

    subject, email, email_verified, groups = merge_oidc_claims_with_userinfo(
        id_claims,
        userinfo_payload,
        group_claim=normalized_group_claim,
    )
    return SsoIdentity(
        provider="oidc",
        subject=subject,
        email=email,
        email_verified=email_verified,
        groups=tuple(groups),
    )
