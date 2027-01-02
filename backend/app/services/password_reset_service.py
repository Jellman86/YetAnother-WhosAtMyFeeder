"""Self-service owner password reset workflow using hashed single-use tokens and Email/SMTP."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import os
import secrets
from typing import Any

import aiofiles
import aiosqlite
from jinja2 import Environment
import structlog

from app.auth import hash_password
from app.config import Settings, settings
from app.config_models import EmailSettings
from app.database import get_db
from app.repositories.password_reset_repository import PasswordResetRepository
from app.services.notification_links import configured_public_base
from app.services.settings_update import persist_alongside, run_settings_writer
from app.services.smtp_service import smtp_service
from app.utils.diagnostic_redaction import safe_error_message
from app.utils.font_theme import get_email_font_family

log = structlog.get_logger()

PASSWORD_RESET_TOKEN_TTL_MINUTES = 15
PASSWORD_RESET_COOLDOWN_SECONDS = 60
_MAX_PENDING_RESET_TASKS = 16
_TEMPLATE_DIR = os.path.join(os.path.dirname(__file__), "..", "templates", "email")
_HTML_ENV = Environment(autoescape=True)
_TEXT_ENV = Environment(autoescape=False)
_reset_request_lock = asyncio.Lock()
_pending_reset_tasks: set[asyncio.Task[Any]] = set()


class _InvalidResetToken(Exception):
    """Internal signal to roll back a paired settings write if token consumption fails."""


def hash_reset_token(raw_token: str) -> str:
    """Return the SHA-256 hex digest persisted in SQLite for a reset token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def hash_recovery_email(email: str) -> str:
    """Return the normalized SHA-256 hex digest binding a reset token to a recovery mailbox."""
    return hashlib.sha256(email.strip().lower().encode("utf-8")).hexdigest()


def resolve_configured_public_base_url(current: Settings = settings) -> str | None:
    """Return the owner-configured public base URL or None. Never trusts request Host headers."""
    return configured_public_base(
        current.notifications,
        current.public_access.external_base_url,
    )


def is_email_transport_configured(email_config: EmailSettings) -> bool:
    """Return True when the Email channel is enabled and holds transport configuration."""
    if not email_config.enabled:
        return False
    if email_config.use_oauth and email_config.oauth_provider:
        return True
    return bool((email_config.smtp_host or "").strip() and (email_config.from_email or "").strip())


async def is_password_reset_available() -> bool:
    """Return True when self-service password reset can actually deliver a recovery email."""
    if not settings.auth.enabled or not settings.auth.password_hash:
        return False
    if not (settings.auth.recovery_email or "").strip():
        return False
    email_config = settings.notifications.email
    if not is_email_transport_configured(email_config):
        return False
    if email_config.use_oauth and email_config.oauth_provider:
        try:
            oauth_status = await smtp_service.get_oauth_status(email_config.oauth_provider)
        except Exception:
            return False
        return oauth_status is not None
    return True


def _identifier_matches_owner(identifier: str, username: str, recovery_email: str) -> bool:
    normalized = identifier.strip()
    if not normalized:
        return False
    try:
        normalized_bytes = normalized.encode("utf-8")
        normalized_lower_bytes = normalized.lower().encode("utf-8")
    except UnicodeEncodeError:
        return False
    username_match = secrets.compare_digest(
        normalized_bytes,
        username.strip().encode("utf-8"),
    )
    email_match = secrets.compare_digest(
        normalized_lower_bytes,
        recovery_email.strip().lower().encode("utf-8"),
    )
    return username_match or email_match


async def _render_reset_email(
    *, username: str, reset_url: str | None, raw_token: str, expires_minutes: int
) -> tuple[str, str]:
    async with aiofiles.open(os.path.join(_TEMPLATE_DIR, "password_reset.html"), "r") as handle:
        html_template = _HTML_ENV.from_string(await handle.read())
    async with aiofiles.open(os.path.join(_TEMPLATE_DIR, "password_reset.txt"), "r") as handle:
        text_template = _TEXT_ENV.from_string(await handle.read())

    font_family = get_email_font_family(
        getattr(settings, "appearance", None).font_theme if getattr(settings, "appearance", None) else "classic",
        settings.accessibility.dyslexia_font,
    )
    context = {
        "username": username,
        "reset_url": reset_url,
        "reset_code": raw_token,
        "expires_minutes": expires_minutes,
        "font_family": font_family,
    }
    return html_template.render(**context), text_template.render(**context)


def dispatch_password_reset_request(
    identifier: str,
    *,
    client_ip: str | None = None,
) -> None:
    """Schedule password reset matching and SMTP delivery off the request path.

    Detached from the HTTP response so slow SMTP delivery never creates a timing
    oracle behind Starlette BaseHTTPMiddleware.
    """
    if len(_pending_reset_tasks) >= _MAX_PENDING_RESET_TASKS:
        log.warning(
            "AUTH_AUDIT: Password reset dispatch skipped due to saturated background queue",
            event_type="password_reset_queue_full",
            client_ip=client_ip,
        )
        return

    task = asyncio.create_task(
        request_password_reset(
            identifier,
            client_ip=client_ip,
        )
    )
    _pending_reset_tasks.add(task)

    def _on_done(done_task: asyncio.Task[Any]) -> None:
        _pending_reset_tasks.discard(done_task)
        if done_task.cancelled():
            return
        exc = done_task.exception()
        if exc is not None:
            log.error(
                "AUTH_AUDIT: Password reset background task failed",
                event_type="password_reset_delivery_failed",
                error=safe_error_message(exc),
                client_ip=client_ip,
            )

    task.add_done_callback(_on_done)


async def drain_pending_password_reset_tasks(*, timeout: float | None = None) -> None:
    """Wait for any in-flight background password reset tasks to finish."""
    while _pending_reset_tasks:
        pending = list(_pending_reset_tasks)
        gather = asyncio.gather(*pending, return_exceptions=True)
        if timeout is None:
            await gather
        else:
            try:
                await asyncio.wait_for(gather, timeout=timeout)
            except asyncio.TimeoutError:
                log.warning(
                    "Timed out draining pending password reset tasks during shutdown",
                    remaining=len(_pending_reset_tasks),
                )
                return


async def request_password_reset(
    identifier: str,
    *,
    client_ip: str | None = None,
) -> bool:
    """Issue and email a password reset token when the identifier matches the owner.

    Always returns quietly without leaking whether an account or recovery email exists.
    Returns True only when a reset email was dispatched.
    """
    recovery_email = (settings.auth.recovery_email or "").strip()
    email_config = settings.notifications.email
    can_attempt = bool(
        settings.auth.enabled
        and settings.auth.password_hash
        and recovery_email
        and is_email_transport_configured(email_config)
    )
    matched = bool(can_attempt and _identifier_matches_owner(identifier, settings.auth.username, recovery_email))

    if not matched:
        log.info(
            "AUTH_AUDIT: Password reset requested",
            event_type="password_reset_requested",
            matched=False,
            email_sent=False,
            client_ip=client_ip,
        )
        return False

    raw_token = secrets.token_urlsafe(32)
    token_hash = hash_reset_token(raw_token)
    username = settings.auth.username
    session_version = settings.auth.session_version
    recovery_email_hash = hash_recovery_email(recovery_email)

    async with _reset_request_lock:
        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(minutes=PASSWORD_RESET_TOKEN_TTL_MINUTES)
        async with get_db() as db:
            repo = PasswordResetRepository(db)
            if PASSWORD_RESET_COOLDOWN_SECONDS > 0:
                latest = await repo.latest_unused_created_at(
                    username=username,
                    session_version=session_version,
                    recovery_email_hash=recovery_email_hash,
                    now=now,
                )
                if latest is not None and (now - latest).total_seconds() < PASSWORD_RESET_COOLDOWN_SECONDS:
                    log.info(
                        "AUTH_AUDIT: Password reset request throttled by per-account cooldown",
                        event_type="password_reset_cooldown",
                        client_ip=client_ip,
                    )
                    return False

            await repo.create_token(
                token_hash=token_hash,
                username=username,
                session_version=session_version,
                recovery_email_hash=recovery_email_hash,
                expires_at=expires_at,
                requested_ip=client_ip,
                now=now,
            )

    base_url = resolve_configured_public_base_url(settings)
    reset_url = f"{base_url}/#reset_token={raw_token}" if base_url else None
    html_body, plain_body = await _render_reset_email(
        username=username,
        reset_url=reset_url,
        raw_token=raw_token,
        expires_minutes=PASSWORD_RESET_TOKEN_TTL_MINUTES,
    )
    subject = "Reset your YA-WAMF password"

    sent = False
    try:
        if email_config.use_oauth and email_config.oauth_provider:
            coro = smtp_service.send_email_oauth(
                provider=email_config.oauth_provider,
                to_email=recovery_email,
                subject=subject,
                html_body=html_body,
                plain_body=plain_body,
            )
        else:
            coro = smtp_service.send_email_password(
                smtp_host=email_config.smtp_host or "",
                smtp_port=email_config.smtp_port,
                username=email_config.smtp_username,
                password=email_config.smtp_password,
                from_email=email_config.from_email or "",
                to_email=recovery_email,
                subject=subject,
                html_body=html_body,
                plain_body=plain_body,
                use_tls=email_config.smtp_use_tls,
            )
        sent = bool(await asyncio.wait_for(coro, timeout=30))
    except Exception as exc:
        log.error(
            "AUTH_AUDIT: Password reset email delivery failed",
            event_type="password_reset_delivery_failed",
            error=safe_error_message(exc),
            client_ip=client_ip,
        )
        sent = False

    if not sent:
        try:
            async with get_db() as db:
                await PasswordResetRepository(db).delete_by_token_hash(token_hash)
        except aiosqlite.OperationalError:
            pass

    log.info(
        "AUTH_AUDIT: Password reset requested",
        event_type="password_reset_requested",
        matched=True,
        email_sent=sent,
        link_included=bool(reset_url),
        client_ip=client_ip,
    )
    return sent


async def confirm_password_reset(
    raw_token: str,
    new_password: str,
    *,
    client_ip: str | None = None,
    current: Settings = settings,
) -> bool:
    """Validate and consume a reset token, update the password hash, and revoke prior sessions."""
    stripped = raw_token.strip()
    if not stripped or not current.auth.enabled or not current.auth.password_hash:
        log.warning(
            "AUTH_AUDIT: Password reset failed",
            event_type="password_reset_failed",
            reason="invalid_or_expired_token",
            client_ip=client_ip,
        )
        return False

    try:
        token_hash = hash_reset_token(stripped)
    except UnicodeEncodeError:
        log.warning(
            "AUTH_AUDIT: Password reset failed",
            event_type="password_reset_failed",
            reason="invalid_or_expired_token",
            client_ip=client_ip,
        )
        return False

    async def apply_reset() -> bool:
        now = datetime.now(timezone.utc)
        username = current.auth.username
        session_version = current.auth.session_version
        recovery_email = (current.auth.recovery_email or "").strip()
        if not recovery_email:
            return False
        recovery_email_hash = hash_recovery_email(recovery_email)
        async with get_db() as db:
            repo = PasswordResetRepository(db)
            if not await repo.has_valid_token(
                token_hash=token_hash,
                username=username,
                session_version=session_version,
                recovery_email_hash=recovery_email_hash,
                now=now,
            ):
                return False

        candidate = current.model_copy(deep=True)
        candidate.auth.password_hash = hash_password(new_password)
        candidate.auth.session_version = session_version + 1

        async def commit_consumption() -> None:
            async with get_db() as db:
                consumed = await PasswordResetRepository(db).consume_token(
                    token_hash=token_hash,
                    username=username,
                    session_version=session_version,
                    recovery_email_hash=recovery_email_hash,
                    now=datetime.now(timezone.utc),
                )
                if not consumed:
                    raise _InvalidResetToken()

        try:
            await persist_alongside(current, candidate, commit_consumption)
        except _InvalidResetToken:
            return False
        return True

    completed = await run_settings_writer(apply_reset)
    if completed:
        log.info(
            "AUTH_AUDIT: Password reset completed",
            event_type="password_reset_completed",
            username=current.auth.username,
            client_ip=client_ip,
        )
    else:
        log.warning(
            "AUTH_AUDIT: Password reset failed",
            event_type="password_reset_failed",
            reason="invalid_or_expired_token",
            client_ip=client_ip,
        )
    return completed


async def invalidate_outstanding_reset_tokens() -> None:
    """Clear unconsumed reset tokens after password, recovery email, or auth changes.

    Best-effort cleanup only: tokens are also cryptographically bound to both
    ``session_version`` and ``recovery_email_hash``, so transient DB errors here
    cannot leave old tokens usable or fail an already-persisted settings save.
    """
    try:
        async with get_db() as db:
            await PasswordResetRepository(db).invalidate_all_unused()
    except Exception as exc:
        log.warning(
            "Failed to clear outstanding password reset tokens after auth update",
            error=safe_error_message(exc),
        )


async def cleanup_expired_password_reset_tokens() -> int:
    """Prune expired and used reset tokens during scheduled cleanup."""
    try:
        async with get_db() as db:
            return await PasswordResetRepository(db).delete_expired()
    except aiosqlite.OperationalError:
        return 0
