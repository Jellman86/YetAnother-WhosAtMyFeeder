from __future__ import annotations

import secrets
from typing import Any, Callable

from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address

from app.auth import AuthLevel, session_cookie_allowed, session_cookie_token, verify_token
from app.config import settings


limiter = Limiter(key_func=get_remote_address, default_limits=["100/minute"])


def _guest_limit_value(*_args: Any, **_kwargs: Any) -> str:
    return f"{settings.public_access.rate_limit_per_minute}/minute"


def _is_owner_request(request: Request) -> bool:
    if not settings.auth.enabled:
        return True

    token = None
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:]
    if not token:
        token = request.query_params.get("token")

    if token:
        try:
            token_data = verify_token(token)
            if token_data.auth_level == AuthLevel.OWNER:
                return True
        except Exception:
            pass

    if session_cookie_allowed(request):
        cookie_session = session_cookie_token(request)
        if cookie_session is not None and cookie_session.auth_level == AuthLevel.OWNER:
            return True

    legacy_key = settings.api_key
    if legacy_key:
        header_key = request.headers.get("X-API-Key")
        query_key = request.query_params.get("api_key")
        api_key = header_key or query_key
        if api_key and secrets.compare_digest(api_key, legacy_key):
            return True

    return False


def _rate_limit_key(request: Request) -> str:
    role = "owner" if _is_owner_request(request) else "guest"
    return f"{role}:{get_remote_address(request)}"


def _limit_for_key(key: str) -> str:
    if key.startswith("owner:"):
        return "1000/minute"
    return _guest_limit_value()


def guest_rate_limit() -> Callable:
    return limiter.limit(_limit_for_key, key_func=_rate_limit_key)


def _daily_summary_rate_limit_key(request: Request) -> str:
    """Keep `window=today` from consuming the rolling 24h sensor's guest budget (#1201)."""
    window = "today" if request.query_params.get("window") == "today" else "rolling"
    return f"summary:{window}:{_rate_limit_key(request)}"


def _daily_summary_limit_for_key(key: str) -> str:
    if key.startswith(("summary:rolling:owner:", "summary:today:owner:")):
        return "1000/minute"
    return _guest_limit_value()


def daily_summary_rate_limit() -> Callable:
    return limiter.limit(_daily_summary_limit_for_key, key_func=_daily_summary_rate_limit_key)


def _hls_rate_limit_key(request: Request) -> str:
    """Keep HLS asset traffic separate from ordinary API and media requests."""
    return f"hls:{_rate_limit_key(request)}"


def _hls_limit_for_key(key: str) -> str:
    if key.startswith("hls:owner:"):
        return "1000/minute"
    # One playback fetches a playlist, init fragment, and several media
    # fragments. Preserve roughly the configured clip budget without making
    # the multi-request transport exempt from abuse protection.
    return f"{min(1000, settings.public_access.rate_limit_per_minute * 10)}/minute"


def hls_rate_limit() -> Callable:
    return limiter.limit(_hls_limit_for_key, key_func=_hls_rate_limit_key)


def login_rate_limit() -> Callable:
    """
    Strict rate limiting for login endpoint to prevent brute force attacks.

    Limits:
    - 5 attempts per minute per IP
    - 20 attempts per hour per IP

    This applies regardless of authentication status since login
    attempts come from unauthenticated users.

    Uses get_remote_address to work correctly behind proxies/load balancers.
    """
    return limiter.limit("5/minute;20/hour", key_func=get_remote_address)


def share_create_rate_limit() -> Callable:
    """Rate limit video share-link creation to reduce abuse/noise."""
    return limiter.limit("10/minute;60/hour", key_func=get_remote_address)


def password_reset_request_rate_limit() -> Callable:
    """Strict rate limiting for password reset email requests."""
    return limiter.limit("3/minute;10/hour", key_func=get_remote_address)


def password_reset_confirm_rate_limit() -> Callable:
    """Strict rate limiting for password reset token confirmations."""
    return limiter.limit("5/minute;20/hour", key_func=get_remote_address)
