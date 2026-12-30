"""Pure SSO identity binding, OIDC config validation, PKCE, and revocation policy.

No database, HTTP, or process-global access lives here so every access-control
invariant can be verified deterministically in pure unit tests.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping, Sequence
import hashlib
import ipaddress
import re
import secrets
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from app.config_models import AuthSettings

SsoProvider = Literal["google", "github", "oidc"]
SUPPORTED_SSO_PROVIDERS: tuple[SsoProvider, ...] = ("google", "github", "oidc")

DEFAULT_OIDC_DISPLAY_NAME = "OpenID Connect"
MAX_OIDC_DISPLAY_NAME_LENGTH = 60
DEFAULT_OIDC_SCOPES = "openid email profile"
MAX_OIDC_SCOPES_LENGTH = 256
DEFAULT_OIDC_GROUP_CLAIM = "groups"
MAX_OIDC_GROUP_CLAIM_LENGTH = 128

_EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")
_SUBJECT_RE = re.compile(r"^[^\s]{1,255}$")
_GITHUB_NUMERIC_ID_RE = re.compile(r"^[0-9]{1,20}$")
_OIDC_SCOPE_TOKEN_RE = re.compile(r"^[!#-\[\]-~]+$")
_OIDC_GROUP_CLAIM_RE = re.compile(r"^[^\s]{1,128}$")

_CLOUD_METADATA_HOSTS = frozenset(
    {
        "metadata.google.internal",
        "metadata.goog",
        "metadata",
        "instance-data",
        "instance-data.ec2.internal",
    }
)
_ALIBABA_METADATA_NETWORK = ipaddress.ip_network("100.100.100.200/32")
_AWS_IMDS_V6_NETWORK = ipaddress.ip_network("fd00:ec2::254/128")
_GCP_IMDS_V6_NETWORK = ipaddress.ip_network("fd20:ce::254/128")
_IPV4_LINK_LOCAL_NETWORK = ipaddress.ip_network("169.254.0.0/16")
_IPV6_LINK_LOCAL_NETWORK = ipaddress.ip_network("fe80::/10")
_NAT64_WELL_KNOWN_NETWORK = ipaddress.ip_network("64:ff9b::/96")
_NAT64_LOCAL_NETWORK = ipaddress.ip_network("64:ff9b:1::/48")

RESERVED_OIDC_GROUP_CLAIMS: frozenset[str] = frozenset(
    {
        "aud",
        "azp",
        "email",
        "email_verified",
        "family_name",
        "given_name",
        "iss",
        "mail",
        "name",
        "nickname",
        "picture",
        "preferred_username",
        "sub",
        "unique_name",
        "upn",
        "username",
    }
)

_UNICODE_DOT_TRANSLATION = str.maketrans({"\u3002": ".", "\uff0e": ".", "\uff61": "."})


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _has_surrogates(value: str) -> bool:
    return any(0xD800 <= ord(ch) <= 0xDFFF for ch in value)


def _safe_utf8_bytes(value: str) -> bytes | None:
    try:
        return value.encode("utf-8")
    except UnicodeEncodeError:
        return None


def _parse_numeric_ipv4_part(part: str) -> int | None:
    if not part:
        return None
    lower = part.lower()
    try:
        if lower.startswith("0x"):
            return int(lower, 16)
        if lower.startswith("0") and len(lower) > 1 and all(ch in "01234567" for ch in lower):
            return int(lower, 8)
        if lower.isdigit():
            return int(lower, 10)
    except ValueError:
        return None
    return None


def _is_obfuscated_numeric_ipv4(host: str) -> bool:
    """Detect legacy integer/hex/octal IPv4 forms (e.g. 2852039166 or 0xa9fea9fe)."""
    parts = host.split(".")
    if not (1 <= len(parts) <= 4):
        return False
    return all(_parse_numeric_ipv4_part(part) is not None for part in parts)


def is_blocked_oidc_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True when an IP targets link-local, cloud metadata, unspecified, or multicast ranges."""
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None and is_blocked_oidc_ip(ip.ipv4_mapped):
            return True
        if ip.sixtofour is not None and is_blocked_oidc_ip(ip.sixtofour):
            return True
        if ip.teredo is not None:
            server_ip, client_ip = ip.teredo
            if is_blocked_oidc_ip(server_ip) or is_blocked_oidc_ip(client_ip):
                return True
        if ip in _NAT64_WELL_KNOWN_NETWORK or ip in _NAT64_LOCAL_NETWORK:
            embedded_v4 = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
            if is_blocked_oidc_ip(embedded_v4):
                return True
        if ip in _AWS_IMDS_V6_NETWORK or ip in _GCP_IMDS_V6_NETWORK or ip in _IPV6_LINK_LOCAL_NETWORK:
            return True
    elif ip in _IPV4_LINK_LOCAL_NETWORK or ip in _ALIBABA_METADATA_NETWORK:
        return True
    return ip.is_link_local or ip.is_unspecified or ip.is_multicast


def _normalize_oidc_hostname(hostname: str, *, label: str) -> tuple[str, bool]:
    """Normalize an OIDC hostname via IDNA/ASCII before metadata and IP checks.

    Returns ``(normalized_host, is_ipv6_literal)``.
    """
    translated = hostname.translate(_UNICODE_DOT_TRANSLATION).strip().lower()
    bare = translated.rstrip(".")
    if not bare:
        raise ValueError(f"{label} must include a valid hostname")

    if ":" in bare:
        try:
            ip = ipaddress.ip_address(bare)
        except ValueError as exc:
            raise ValueError(f"{label} has an invalid IPv6 address") from exc
        if is_blocked_oidc_ip(ip):
            raise ValueError(f"{label} cannot point to a link-local, metadata, or unspecified address")
        return str(ip), True

    try:
        ascii_host = bare.encode("idna").decode("ascii").lower().rstrip(".")
    except UnicodeError as exc:
        raise ValueError(f"{label} has an invalid hostname") from exc
    if not ascii_host:
        raise ValueError(f"{label} must include a valid hostname")

    if ascii_host in _CLOUD_METADATA_HOSTS:
        raise ValueError(f"{label} cannot point to a cloud metadata address")

    try:
        ip = ipaddress.ip_address(ascii_host)
    except ValueError:
        if _is_obfuscated_numeric_ipv4(ascii_host):
            raise ValueError(f"{label} must use a standard hostname or IP address") from None
    else:
        if is_blocked_oidc_ip(ip):
            raise ValueError(f"{label} cannot point to a link-local, metadata, or unspecified address")

    return ascii_host, False


def validate_oidc_http_url(
    value: str | None,
    *,
    label: str = "OIDC URL",
    require_https: bool = False,
    allow_query: bool = False,
) -> str:
    """Validate an OIDC issuer or endpoint URL and block link-local cloud metadata targets."""
    if not isinstance(value, str):
        raise ValueError(f"{label} must be text")
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{label} is required")
    if len(stripped) > 2048:
        raise ValueError(f"{label} is too long")
    if _has_control_chars(stripped) or _has_surrogates(stripped) or any(ch.isspace() for ch in stripped):
        raise ValueError(f"{label} must not contain whitespace, control characters, or invalid Unicode")
    if "#" in stripped:
        raise ValueError(f"{label} must not contain a fragment")
    if not allow_query and "?" in stripped:
        raise ValueError(f"{label} must not contain a query string")

    try:
        parsed = urlsplit(stripped)
        port = parsed.port
    except ValueError as exc:
        raise ValueError(f"{label} is not a valid URL") from exc

    scheme = parsed.scheme.lower()
    if require_https:
        if scheme != "https":
            raise ValueError(f"{label} must use https://")
    elif scheme not in {"http", "https"}:
        raise ValueError(f"{label} must start with https:// or http://")

    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ValueError(f"{label} must not contain embedded credentials")

    hostname = (parsed.hostname or "").strip()
    if not hostname:
        raise ValueError(f"{label} must include a hostname")

    normalized_host, is_ipv6 = _normalize_oidc_hostname(hostname, label=label)

    formatted_host = f"[{normalized_host}]" if is_ipv6 else normalized_host
    netloc = f"{formatted_host}:{port}" if port is not None else formatted_host
    query_suffix = f"?{parsed.query}" if allow_query and parsed.query else ""
    return f"{scheme}://{netloc}{parsed.path}{query_suffix}"


def normalize_oidc_issuer_url(value: str | None) -> str | None:
    """Validate and normalize an optional OIDC issuer URL, preserving any trailing slash."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("OIDC issuer URL must be text")
    stripped = value.strip()
    if not stripped:
        return None
    normalized = validate_oidc_http_url(stripped, label="OIDC issuer URL", require_https=False, allow_query=False)
    path = urlsplit(normalized).path.rstrip("/").lower()
    if path.endswith("/.well-known/openid-configuration"):
        raise ValueError("Enter the OIDC issuer URL without /.well-known/openid-configuration")
    return normalized


def normalize_oidc_display_name(value: str | None) -> str:
    """Normalize the custom OIDC button label, defaulting cleanly when blank."""
    if value is None:
        return DEFAULT_OIDC_DISPLAY_NAME
    if not isinstance(value, str):
        raise ValueError("Display name must be text")
    if _has_control_chars(value) or _has_surrogates(value):
        raise ValueError("Display name cannot contain control characters")
    collapsed = " ".join(value.split())
    if not collapsed:
        return DEFAULT_OIDC_DISPLAY_NAME
    if len(collapsed) > MAX_OIDC_DISPLAY_NAME_LENGTH:
        raise ValueError(f"Display name must be {MAX_OIDC_DISPLAY_NAME_LENGTH} characters or fewer")
    return collapsed


def resolve_oidc_display_name(auth: AuthSettings) -> str:
    """Return a sanitized non-empty display label for public auth status discovery."""
    raw = getattr(auth, "sso_oidc_display_name", None)
    if not isinstance(raw, str):
        return DEFAULT_OIDC_DISPLAY_NAME
    cleaned = "".join(ch for ch in raw if ord(ch) >= 32 and ord(ch) != 127 and not (0xD800 <= ord(ch) <= 0xDFFF))
    collapsed = " ".join(cleaned.split())
    if not collapsed:
        return DEFAULT_OIDC_DISPLAY_NAME
    return collapsed[:MAX_OIDC_DISPLAY_NAME_LENGTH]


def normalize_oidc_scopes(value: str | None) -> str:
    """Normalize space-separated OIDC scopes and enforce the required openid scope."""
    if value is None:
        return DEFAULT_OIDC_SCOPES
    if not isinstance(value, str):
        raise ValueError("OIDC scopes must be text")
    if _has_control_chars(value) or _has_surrogates(value):
        raise ValueError("OIDC scopes cannot contain control characters")
    tokens = [token.strip() for token in value.split() if token.strip()]
    if not tokens:
        return DEFAULT_OIDC_SCOPES
    deduped: list[str] = []
    seen: set[str] = set()
    for token in tokens:
        if not _OIDC_SCOPE_TOKEN_RE.fullmatch(token):
            raise ValueError("OIDC scopes must contain space-separated scope names")
        if token not in seen:
            seen.add(token)
            deduped.append(token)
    if "openid" not in seen:
        raise ValueError("OIDC scopes must include openid")
    joined = " ".join(deduped)
    if len(joined) > MAX_OIDC_SCOPES_LENGTH:
        raise ValueError(f"OIDC scopes must be {MAX_OIDC_SCOPES_LENGTH} characters or fewer")
    return joined


def normalize_oidc_group_claim(value: str | None) -> str:
    """Normalize the OIDC claim name used for group:<name> allow-list matching."""
    if value is None:
        return DEFAULT_OIDC_GROUP_CLAIM
    if not isinstance(value, str):
        raise ValueError("OIDC group claim must be text")
    if _has_control_chars(value) or _has_surrogates(value):
        raise ValueError("OIDC group claim cannot contain control characters")
    stripped = value.strip()
    if not stripped:
        return DEFAULT_OIDC_GROUP_CLAIM
    if len(stripped) > MAX_OIDC_GROUP_CLAIM_LENGTH or not _OIDC_GROUP_CLAIM_RE.fullmatch(stripped):
        raise ValueError("OIDC group claim must be a single claim name with no spaces")
    if stripped.lower() in RESERVED_OIDC_GROUP_CLAIMS:
        raise ValueError("OIDC group claim cannot be a standard identity claim")
    return stripped


def is_valid_email_address(value: str | None) -> bool:
    """Return True when value is a syntactically safe single ASCII email address."""
    if not isinstance(value, str):
        return False
    stripped = value.strip()
    if not stripped or len(stripped) > 254 or _has_control_chars(stripped) or _has_surrogates(stripped):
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
    OIDC accepts a verified email address, ``sub:<subject>``, or ``group:<group_name>``.
    Bare usernames/handles are rejected because handles can be renamed or recycled.
    """
    if not isinstance(raw, str):
        raise ValueError("Allowed identity entries must be text")
    if _has_control_chars(raw) or _has_surrogates(raw):
        raise ValueError("Allowed identity entries cannot contain control characters")
    stripped = raw.strip()
    if not stripped:
        raise ValueError("Allowed identity entries cannot be empty")

    if provider in {"google", "oidc"} and stripped.lower().startswith("sub:"):
        subject = stripped[4:]
        if not subject or not _SUBJECT_RE.fullmatch(subject):
            label = "Google" if provider == "google" else "OIDC"
            raise ValueError(f"{label} subject entries must use sub:<subject_id> with no spaces")
        return f"sub:{subject}"

    if provider == "oidc" and stripped.lower().startswith("group:"):
        group_name = stripped[6:].strip()
        if not group_name or len(group_name) > 255:
            raise ValueError("OIDC group entries must use group:<group_name>")
        return f"group:{group_name}"

    if provider == "github" and stripped.lower().startswith("id:"):
        user_id = stripped[3:]
        if not user_id or not _GITHUB_NUMERIC_ID_RE.fullmatch(user_id):
            raise ValueError("GitHub user ID entries must use id:<numeric_id>")
        return f"id:{user_id}"

    if is_valid_email_address(stripped):
        return stripped.lower()

    if provider == "google":
        raise ValueError("Use a verified email address or sub:<google_subject_id>")
    if provider == "oidc":
        raise ValueError("Use a verified email address, sub:<subject_id>, or group:<group_name>")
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
        text = str(item)
        if not text.strip():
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
    if provider == "oidc":
        if not auth.sso_oidc_enabled:
            return False
        if not (auth.sso_oidc_client_id or "").strip():
            return False
        try:
            issuer = normalize_oidc_issuer_url(auth.sso_oidc_issuer_url)
            normalize_oidc_scopes(auth.sso_oidc_scopes)
            normalize_oidc_group_claim(auth.sso_oidc_group_claim)
        except ValueError:
            return False
        return bool(issuer and _safe_identities("oidc", auth.sso_oidc_allowed_identities))
    return False


def available_sso_providers(auth: AuthSettings) -> list[SsoProvider]:
    """Return enabled and fully configured SSO providers in display order."""
    return [provider for provider in SUPPORTED_SSO_PROVIDERS if is_sso_provider_ready(auth, provider)]


def _in_allowlist(candidate: str, allowed: Sequence[str]) -> bool:
    candidate_bytes = _safe_utf8_bytes(candidate)
    if candidate_bytes is None:
        return False
    matched = False
    for entry in allowed:
        entry_bytes = _safe_utf8_bytes(entry)
        if entry_bytes is not None and secrets.compare_digest(candidate_bytes, entry_bytes):
            matched = True
    return matched


def _find_allowlist_match(candidate: str, allowed: Sequence[str]) -> str | None:
    candidate_bytes = _safe_utf8_bytes(candidate)
    if candidate_bytes is None:
        return None
    matched_entry: str | None = None
    for entry in allowed:
        entry_bytes = _safe_utf8_bytes(entry)
        if entry_bytes is not None and secrets.compare_digest(candidate_bytes, entry_bytes):
            matched_entry = entry
    return matched_entry


def _partition_allowlist(allowed: Sequence[str]) -> tuple[list[str], list[str], list[str], list[str]]:
    """Separate canonical allow-list entries by type so one claim class can never match another."""
    emails: list[str] = []
    subjects: list[str] = []
    groups: list[str] = []
    github_ids: list[str] = []
    for entry in allowed:
        if entry.startswith("sub:"):
            subjects.append(entry)
        elif entry.startswith("group:"):
            groups.append(entry)
        elif entry.startswith("id:"):
            github_ids.append(entry)
        else:
            emails.append(entry)
    return emails, subjects, groups, github_ids


def _normalize_claim_email(raw_email: Any) -> str | None:
    """Validate an email claim strictly BEFORE lowercasing to block prefix confusion and Unicode fold tricks."""
    if not isinstance(raw_email, str):
        return None
    stripped = raw_email.strip()
    if not stripped or not is_valid_email_address(stripped):
        return None
    return stripped.lower()


def is_identity_in_provider_allowlist(auth: AuthSettings, provider: SsoProvider, identity_entry: str | None) -> bool:
    """Re-verify that a previously matched canonical identity entry is still allowed."""
    if not identity_entry or not is_sso_provider_ready(auth, provider):
        return False
    if provider == "google":
        raw_allowed = auth.sso_google_allowed_identities
    elif provider == "github":
        raw_allowed = auth.sso_github_allowed_identities
    else:
        raw_allowed = auth.sso_oidc_allowed_identities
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

    email_entries, subject_entries, _group_entries, _github_ids = _partition_allowlist(allowed)

    if isinstance(subject, str) and subject:
        matched = _find_allowlist_match(f"sub:{subject}", subject_entries)
        if matched is not None:
            return True, "matched_subject", matched

    normalized_email = _normalize_claim_email(email)
    if normalized_email:
        if email_verified is not True:
            return False, "unverified_email", None
        matched = _find_allowlist_match(normalized_email, email_entries)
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
    """Extract only strictly verified valid email addresses from GitHub's /user/emails payload."""
    if not isinstance(payload, list):
        return []
    emails: list[str] = []
    seen: set[str] = set()
    for entry in payload:
        if not isinstance(entry, dict):
            continue
        if entry.get("verified") is not True:
            continue
        normalized = _normalize_claim_email(entry.get("email"))
        if not normalized:
            continue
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

    email_entries, _subject_entries, _group_entries, github_id_entries = _partition_allowlist(allowed)

    valid_user_id = isinstance(user_id, int) and not isinstance(user_id, bool) and user_id > 0
    if valid_user_id:
        matched = _find_allowlist_match(f"id:{user_id}", github_id_entries)
        if matched is not None:
            return True, "matched_user_id", matched

    raw_non_empty_emails = [
        raw_email.strip() for raw_email in verified_emails if isinstance(raw_email, str) and raw_email.strip()
    ]
    normalized_emails = [
        normalized
        for raw_email in raw_non_empty_emails
        if (normalized := _normalize_claim_email(raw_email)) is not None
    ]
    for email in normalized_emails:
        matched = _find_allowlist_match(email, email_entries)
        if matched is not None:
            return True, "matched_verified_email", matched

    if valid_user_id and not raw_non_empty_emails:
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


def extract_oidc_groups(claims: Mapping[str, Any] | None, group_claim: str = DEFAULT_OIDC_GROUP_CLAIM) -> list[str]:
    """Extract non-empty string group names verbatim from a string or list-of-strings OIDC claim."""
    if not isinstance(claims, Mapping):
        return []
    claim_name = (group_claim or "").strip() or DEFAULT_OIDC_GROUP_CLAIM
    raw_value = claims.get(claim_name)
    if isinstance(raw_value, str):
        return [raw_value] if raw_value.strip() else []
    if isinstance(raw_value, (list, tuple)):
        groups: list[str] = []
        seen: set[str] = set()
        for item in raw_value:
            if not isinstance(item, str) or not item.strip():
                continue
            if item not in seen:
                seen.add(item)
                groups.append(item)
        return groups
    return []


def match_oidc_identity_entry(
    allowed_identities: Sequence[str],
    *,
    subject: str | None,
    email: str | None,
    email_verified: Any,
    groups: Sequence[str] = (),
) -> tuple[bool, str, str | None]:
    """Check verified OIDC claims against the allow-list and return (matched, reason, canonical_entry)."""
    allowed = _safe_identities("oidc", allowed_identities)
    if not allowed:
        return False, "empty_allowlist", None

    email_entries, subject_entries, group_entries, _github_ids = _partition_allowlist(allowed)

    if isinstance(subject, str) and subject:
        matched = _find_allowlist_match(f"sub:{subject}", subject_entries)
        if matched is not None:
            return True, "matched_subject", matched

    had_unverified_email = False
    normalized_email = _normalize_claim_email(email)
    if normalized_email:
        if email_verified is True:
            matched = _find_allowlist_match(normalized_email, email_entries)
            if matched is not None:
                return True, "matched_verified_email", matched
        else:
            had_unverified_email = True

    for group in groups:
        if not isinstance(group, str) or not group:
            continue
        matched = _find_allowlist_match(f"group:{group}", group_entries)
        if matched is not None:
            return True, "matched_group", matched

    if had_unverified_email:
        return False, "unverified_email", None
    return False, "identity_not_allowed", None


def match_oidc_identity(
    allowed_identities: Sequence[str],
    *,
    subject: str | None,
    email: str | None,
    email_verified: Any,
    groups: Sequence[str] = (),
) -> tuple[bool, str]:
    """Check verified OIDC claims against the owner's explicit allow-list."""
    matched, reason, _entry = match_oidc_identity_entry(
        allowed_identities,
        subject=subject,
        email=email,
        email_verified=email_verified,
        groups=groups,
    )
    return matched, reason


def sso_access_revoked(current: AuthSettings, candidate: AuthSettings) -> bool:
    """Return True when an update disables an SSO provider, changes OIDC binding, or removes an allowed identity."""
    if current.sso_google_enabled and not candidate.sso_google_enabled:
        return True
    if current.sso_github_enabled and not candidate.sso_github_enabled:
        return True
    if current.sso_oidc_enabled and not candidate.sso_oidc_enabled:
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
    if current.sso_oidc_enabled:
        if (current.sso_oidc_issuer_url or "").strip() != (candidate.sso_oidc_issuer_url or "").strip():
            return True
        if (current.sso_oidc_client_id or "").strip() != (candidate.sso_oidc_client_id or "").strip():
            return True
        old_group_claim = (current.sso_oidc_group_claim or "").strip() or DEFAULT_OIDC_GROUP_CLAIM
        new_group_claim = (candidate.sso_oidc_group_claim or "").strip() or DEFAULT_OIDC_GROUP_CLAIM
        if old_group_claim != new_group_claim:
            return True
        old_oidc = set(_safe_identities("oidc", current.sso_oidc_allowed_identities))
        new_oidc = set(_safe_identities("oidc", candidate.sso_oidc_allowed_identities))
        if old_oidc - new_oidc:
            return True
    return False


def generate_pkce_pair() -> tuple[str, str]:
    """Generate an RFC 7636 PKCE (code_verifier, S256 code_challenge) pair."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge
