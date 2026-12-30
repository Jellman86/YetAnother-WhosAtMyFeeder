"""Pure SSO identity binding, PKCE, and revocation policy.

No database, HTTP, or process-global access lives here so every access-control
invariant can be verified deterministically in pure unit tests.
"""

from __future__ import annotations

import base64
from collections.abc import Sequence
import hashlib
import re
import secrets
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from app.config_models import AuthSettings

SsoProvider = Literal["google", "github"]
SUPPORTED_SSO_PROVIDERS: tuple[SsoProvider, ...] = ("google", "github")

_EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")
_GOOGLE_SUBJECT_RE = re.compile(r"^[^\s]{1,255}$")
_GITHUB_NUMERIC_ID_RE = re.compile(r"^[0-9]{1,20}$")


def is_valid_email_address(value: str | None) -> bool:
    """Return True when value is a syntactically safe single email address."""
    if not isinstance(value, str):
        return False
    stripped = value.strip()
    if not stripped or len(stripped) > 254 or any(ord(ch) < 32 for ch in stripped):
        return False
    if ".." in stripped:
        return False
    local, sep, domain = stripped.partition("@")
    if not sep or not local or len(local) > 64 or local.startswith(".") or local.endswith("."):
        return False
    if domain.startswith(".") or domain.endswith("."):
        return False
    return bool(_EMAIL_RE.fullmatch(stripped))


def normalize_recovery_email(value: str | None) -> str | None:
    """Normalize an optional recovery email, raising ValueError if non-empty and invalid."""
    if value is None:
        return None
    stripped = value.strip()
    if not stripped:
        return None
    if not is_valid_email_address(stripped):
        raise ValueError("Enter a valid email address")
    return stripped.lower()


def normalize_sso_identity(provider: SsoProvider, raw: str) -> str:
    """Validate and normalize one owner-allowed SSO identity entry.

    Google accepts a verified email address or ``sub:<subject>``.
    GitHub accepts a verified email address or ``id:<numeric_user_id>``.
    Bare usernames/handles are rejected because handles can be renamed or recycled.
    """
    if not isinstance(raw, str):
        raise ValueError("Allowed identity entries must be text")
    stripped = raw.strip()
    if not stripped:
        raise ValueError("Allowed identity entries cannot be empty")

    if provider == "google" and stripped.lower().startswith("sub:"):
        subject = stripped[4:]
        if not subject or not _GOOGLE_SUBJECT_RE.fullmatch(subject):
            raise ValueError("Google subject entries must use sub:<subject_id> with no spaces")
        return f"sub:{subject}"

    if provider == "github" and stripped.lower().startswith("id:"):
        user_id = stripped[3:]
        if not user_id or not _GITHUB_NUMERIC_ID_RE.fullmatch(user_id):
            raise ValueError("GitHub user ID entries must use id:<numeric_id>")
        return f"id:{user_id}"

    if is_valid_email_address(stripped):
        return stripped.lower()

    if provider == "google":
        raise ValueError("Use a verified email address or sub:<google_subject_id>")
    raise ValueError("Use a verified email address or id:<github_numeric_user_id>")


def normalize_sso_identities(provider: SsoProvider, raw_values: Sequence[str] | None) -> list[str]:
    """Normalize, validate, and deduplicate a provider's allowed owner identities."""
    if not raw_values:
        return []
    normalized: list[str] = []
    seen: set[str] = set()
    for item in raw_values:
        if item is None:
            continue
        text = str(item).strip()
        if not text:
            continue
        canonical = normalize_sso_identity(provider, text)
        if canonical not in seen:
            seen.add(canonical)
            normalized.append(canonical)
    return normalized


def _safe_identities(provider: SsoProvider, raw_values: Sequence[str] | None) -> list[str]:
    if not raw_values:
        return []
    valid: list[str] = []
    seen: set[str] = set()
    for item in raw_values:
        if not isinstance(item, str) or not item.strip():
            continue
        try:
            canonical = normalize_sso_identity(provider, item)
        except ValueError:
            continue
        if canonical not in seen:
            seen.add(canonical)
            valid.append(canonical)
    return valid


def is_sso_provider_ready(auth: AuthSettings, provider: SsoProvider) -> bool:
    """Fail closed unless auth is enabled and the provider has credentials plus an allow-list."""
    if not auth.enabled or not auth.password_hash:
        return False
    if provider == "google":
        return bool(
            auth.sso_google_enabled
            and (auth.sso_google_client_id or "").strip()
            and (auth.sso_google_client_secret or "").strip()
            and _safe_identities("google", auth.sso_google_allowed_identities)
        )
    if provider == "github":
        return bool(
            auth.sso_github_enabled
            and (auth.sso_github_client_id or "").strip()
            and (auth.sso_github_client_secret or "").strip()
            and _safe_identities("github", auth.sso_github_allowed_identities)
        )
    return False


def available_sso_providers(auth: AuthSettings) -> list[SsoProvider]:
    """Return enabled and fully configured SSO providers in display order."""
    return [provider for provider in SUPPORTED_SSO_PROVIDERS if is_sso_provider_ready(auth, provider)]


def _in_allowlist(candidate: str, allowed: Sequence[str]) -> bool:
    candidate_bytes = candidate.encode("utf-8")
    matched = False
    for entry in allowed:
        if secrets.compare_digest(candidate_bytes, entry.encode("utf-8")):
            matched = True
    return matched


def _find_allowlist_match(candidate: str, allowed: Sequence[str]) -> str | None:
    candidate_bytes = candidate.encode("utf-8")
    matched_entry: str | None = None
    for entry in allowed:
        if secrets.compare_digest(candidate_bytes, entry.encode("utf-8")):
            matched_entry = entry
    return matched_entry


def is_identity_in_provider_allowlist(auth: AuthSettings, provider: SsoProvider, identity_entry: str | None) -> bool:
    """Re-verify that a previously matched canonical identity entry is still allowed."""
    if not identity_entry or not is_sso_provider_ready(auth, provider):
        return False
    raw_allowed = auth.sso_google_allowed_identities if provider == "google" else auth.sso_github_allowed_identities
    allowed = _safe_identities(provider, raw_allowed)
    return _in_allowlist(identity_entry, allowed)


def match_google_identity_entry(
    allowed_identities: Sequence[str],
    *,
    subject: str | None,
    email: str | None,
    email_verified: Any,
) -> tuple[bool, str, str | None]:
    """Check Google claims against the allow-list and return (matched, reason, canonical_entry)."""
    allowed = _safe_identities("google", allowed_identities)
    if not allowed:
        return False, "empty_allowlist", None

    if isinstance(subject, str) and subject.strip():
        matched = _find_allowlist_match(f"sub:{subject.strip()}", allowed)
        if matched is not None:
            return True, "matched_subject", matched

    normalized_email = email.strip().lower() if isinstance(email, str) and email.strip() else None
    if normalized_email:
        if email_verified is not True:
            return False, "unverified_email", None
        matched = _find_allowlist_match(normalized_email, allowed)
        if matched is not None:
            return True, "matched_verified_email", matched

    return False, "identity_not_allowed", None


def match_google_identity(
    allowed_identities: Sequence[str],
    *,
    subject: str | None,
    email: str | None,
    email_verified: Any,
) -> tuple[bool, str]:
    """Check a Google userinfo payload against the owner's explicit allow-list.

    Fails closed when the allow-list is empty or when ``email_verified`` is not
    strictly boolean ``True``.
    """
    matched, reason, _entry = match_google_identity_entry(
        allowed_identities,
        subject=subject,
        email=email,
        email_verified=email_verified,
    )
    return matched, reason


def extract_verified_github_emails(payload: Any) -> list[str]:
    """Extract only strictly verified email addresses from GitHub's /user/emails payload."""
    if not isinstance(payload, list):
        return []
    emails: list[str] = []
    seen: set[str] = set()
    for entry in payload:
        if not isinstance(entry, dict):
            continue
        if entry.get("verified") is not True:
            continue
        raw_email = entry.get("email")
        if not isinstance(raw_email, str) or not raw_email.strip():
            continue
        normalized = raw_email.strip().lower()
        if normalized not in seen:
            seen.add(normalized)
            emails.append(normalized)
    return emails


def match_github_identity_entry(
    allowed_identities: Sequence[str],
    *,
    user_id: Any,
    verified_emails: Sequence[str],
) -> tuple[bool, str, str | None]:
    """Check GitHub claims against the allow-list and return (matched, reason, canonical_entry)."""
    allowed = _safe_identities("github", allowed_identities)
    if not allowed:
        return False, "empty_allowlist", None

    valid_user_id = isinstance(user_id, int) and not isinstance(user_id, bool) and user_id > 0
    if valid_user_id:
        matched = _find_allowlist_match(f"id:{user_id}", allowed)
        if matched is not None:
            return True, "matched_user_id", matched

    normalized_emails = [email.strip().lower() for email in verified_emails if isinstance(email, str) and email.strip()]
    for email in normalized_emails:
        matched = _find_allowlist_match(email, allowed)
        if matched is not None:
            return True, "matched_verified_email", matched

    if valid_user_id and not normalized_emails:
        return False, "unverified_email", None
    return False, "identity_not_allowed", None


def match_github_identity(
    allowed_identities: Sequence[str],
    *,
    user_id: Any,
    verified_emails: Sequence[str],
) -> tuple[bool, str]:
    """Check a GitHub user ID and verified emails against the owner's explicit allow-list."""
    matched, reason, _entry = match_github_identity_entry(
        allowed_identities,
        user_id=user_id,
        verified_emails=verified_emails,
    )
    return matched, reason


def sso_access_revoked(current: AuthSettings, candidate: AuthSettings) -> bool:
    """Return True when an update disables an SSO provider or removes an allowed identity."""
    if current.sso_google_enabled and not candidate.sso_google_enabled:
        return True
    if current.sso_github_enabled and not candidate.sso_github_enabled:
        return True
    if current.sso_google_enabled:
        old_google = set(_safe_identities("google", current.sso_google_allowed_identities))
        new_google = set(_safe_identities("google", candidate.sso_google_allowed_identities))
        if old_google - new_google:
            return True
    if current.sso_github_enabled:
        old_github = set(_safe_identities("github", current.sso_github_allowed_identities))
        new_github = set(_safe_identities("github", candidate.sso_github_allowed_identities))
        if old_github - new_github:
            return True
    return False


def generate_pkce_pair() -> tuple[str, str]:
    """Generate an RFC 7636 PKCE (code_verifier, S256 code_challenge) pair."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge
