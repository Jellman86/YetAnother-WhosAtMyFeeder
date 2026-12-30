"""Outbound OAuth2 exchanges for opt-in Google and GitHub owner sign-in.

Provider access tokens are used ephemerally in memory solely to fetch the
verified identity claims required for owner allow-list matching and are never
persisted.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx
import structlog

from app.services.sso_policy import SsoProvider, extract_verified_github_emails
from app.utils.diagnostic_redaction import safe_error_message

log = structlog.get_logger()

GOOGLE_AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"

GITHUB_AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
GITHUB_TOKEN_URL = "https://github.com/login/oauth/access_token"
GITHUB_USER_URL = "https://api.github.com/user"
GITHUB_EMAILS_URL = "https://api.github.com/user/emails"


class SsoProviderError(RuntimeError):
    """Raised when an upstream OAuth2 token or identity exchange fails."""


@dataclass(frozen=True)
class SsoIdentity:
    provider: SsoProvider
    subject: str | None = None
    email: str | None = None
    email_verified: Any = False
    user_id: Any = None
    verified_emails: tuple[str, ...] = ()


def build_authorization_url(
    provider: SsoProvider,
    *,
    client_id: str,
    redirect_uri: str,
    state: str,
    code_challenge: str,
) -> str:
    """Build the OAuth2 authorization URL with PKCE S256 and CSRF state."""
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

    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": "read:user user:email",
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    return f"{GITHUB_AUTHORIZE_URL}?{urlencode(params)}"


async def exchange_code_and_fetch_identity(
    provider: SsoProvider,
    *,
    code: str,
    code_verifier: str,
    redirect_uri: str,
    client_id: str,
    client_secret: str,
) -> SsoIdentity:
    """Exchange an authorization code with PKCE and fetch verified identity claims."""
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            if provider == "google":
                return await _exchange_google(
                    client,
                    code=code,
                    code_verifier=code_verifier,
                    redirect_uri=redirect_uri,
                    client_id=client_id,
                    client_secret=client_secret,
                )
            return await _exchange_github(
                client,
                code=code,
                code_verifier=code_verifier,
                redirect_uri=redirect_uri,
                client_id=client_id,
                client_secret=client_secret,
            )
    except SsoProviderError:
        raise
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
