"""Pure sanitization, bounding, timestamp normalization, and merge helpers for capture diagnostics."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone
import json
import math
import re
from typing import Any, Literal

from app.models.capture_diagnostics import CaptureDiagnosticStep
from app.utils.diagnostic_redaction import (
    REDACTED_VALUE,
    redact_connection_error,
    redact_text,
    sensitive_key,
)

MAX_STEP_DATA_BYTES = 8192
MAX_STEP_TITLE_CHARS = 256
MAX_STEP_SUMMARY_CHARS = 1024
MAX_STRING_VALUE_CHARS = 1024
REDACTED_PATH = "[redacted-path]"

_EXTRA_SENSITIVE_KEYS = frozenset(
    {
        "auth",
        "bearer",
        "jwt",
        "passwd",
        "passphrase",
        "private_key",
        "secret_key",
        "signing_key",
        "encryption_key",
        "access_key",
        "refresh_token",
        "session_id",
        "webhook",
        "x_auth_token",
    }
)
_EXTRA_SENSITIVE_SUFFIXES = (
    "_api_key",
    "_secret_key",
    "_private_key",
    "_auth",
    "_cookie",
    "_credential",
    "_credentials",
    "_webhook",
)

_FILE_URI_PATTERN = re.compile(r"file://[^\s'\"<>|;,)]+", re.IGNORECASE)
_INTERNAL_PATH_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_:/.-])/(?:config|data|mnt|app|tmp|var|home|Users)(?:/[^\s'\"<>|;,)]*)*",
    re.IGNORECASE,
)


def _is_sensitive_key(key: str) -> bool:
    normalized = key.lower().replace("-", "_")
    return sensitive_key(key) or normalized in _EXTRA_SENSITIVE_KEYS or normalized.endswith(_EXTRA_SENSITIVE_SUFFIXES)


def strip_internal_paths(text: str) -> str:
    """Replace internal container/host filesystem paths without altering URLs or API routes."""
    cleaned = _FILE_URI_PATTERN.sub(REDACTED_PATH, text)
    return _INTERNAL_PATH_PATTERN.sub(REDACTED_PATH, cleaned)


def sanitize_diagnostic_text(
    text: str,
    *,
    secrets: Sequence[str] = (),
    max_length: int = MAX_STRING_VALUE_CHARS,
) -> str:
    """Redact credentials, URL userinfo/paths, known secrets, and internal filesystem paths."""
    cleaned = redact_connection_error(text, secrets)
    cleaned = redact_text(cleaned, secrets)
    cleaned = strip_internal_paths(cleaned)
    if len(cleaned) > max_length:
        return cleaned[: max(0, max_length - 1)] + "…"
    return cleaned


def sanitize_diagnostic_payload(
    value: Any,
    *,
    secrets: Sequence[str] = (),
    max_depth: int = 8,
    max_nodes: int = 512,
    max_items: int = 64,
    max_string_chars: int = MAX_STRING_VALUE_CHARS,
) -> Any:
    """Recursively sanitize arbitrary structured diagnostic payloads."""
    remaining = max_nodes

    def _walk(item: Any, depth: int) -> Any:
        nonlocal remaining
        remaining -= 1
        if remaining < 0 or depth > max_depth:
            return "[truncated]"
        if item is None or isinstance(item, (bool, int)):
            return item
        if isinstance(item, float):
            return item if math.isfinite(item) else None
        if isinstance(item, datetime):
            return format_utc_z(item)
        if isinstance(item, str):
            return sanitize_diagnostic_text(item, secrets=secrets, max_length=max_string_chars)
        if isinstance(item, dict):
            out: dict[str, Any] = {}
            for idx, (raw_key, child) in enumerate(item.items()):
                if idx >= max_items or remaining <= 0:
                    out["_truncated"] = True
                    break
                key = str(raw_key) if not isinstance(raw_key, str) else raw_key
                safe_key = sanitize_diagnostic_text(key, secrets=secrets, max_length=128)
                if _is_sensitive_key(key) and child not in (None, "", [], {}):
                    out[safe_key] = REDACTED_VALUE
                else:
                    out[safe_key] = _walk(child, depth + 1)
            return out
        if isinstance(item, (list, tuple, set)):
            out_list: list[Any] = []
            for idx, child in enumerate(item):
                if idx >= max_items or remaining <= 0:
                    out_list.append("[truncated]")
                    break
                out_list.append(_walk(child, depth + 1))
            return out_list
        return sanitize_diagnostic_text(f"[{type(item).__name__}]", secrets=secrets, max_length=128)

    return _walk(value, 0)


def serialize_bounded_step_data(
    data: dict[str, Any] | None,
    *,
    secrets: Sequence[str] = (),
    max_bytes: int = MAX_STEP_DATA_BYTES,
) -> str:
    """Sanitize and serialize step ``data`` to UTF-8 JSON guaranteed to fit within ``max_bytes``."""
    sanitized = sanitize_diagnostic_payload(data or {}, secrets=secrets)
    if not isinstance(sanitized, dict):
        sanitized = {"value": sanitized}

    def _dump(obj: dict[str, Any]) -> str:
        return json.dumps(obj, separators=(",", ":"), ensure_ascii=False, sort_keys=True)

    encoded = _dump(sanitized)
    if len(encoded.encode("utf-8")) <= max_bytes:
        return encoded

    # Progressively tighten string/collection limits before dropping trailing keys.
    for string_cap, item_cap in ((256, 24), (128, 12), (64, 6)):
        tighter = sanitize_diagnostic_payload(
            data or {},
            secrets=secrets,
            max_depth=4,
            max_nodes=128,
            max_items=item_cap,
            max_string_chars=string_cap,
        )
        if not isinstance(tighter, dict):
            tighter = {"value": tighter}
        tighter["_truncated"] = True
        encoded = _dump(tighter)
        if len(encoded.encode("utf-8")) <= max_bytes:
            return encoded

    # Keep as many sanitized entries as fit alongside `_truncated: true`.
    bounded: dict[str, Any] = {"_truncated": True}
    for key, val in sanitized.items():
        if key == "_truncated":
            continue
        candidate = {**bounded, key: val}
        if len(_dump(candidate).encode("utf-8")) <= max_bytes:
            bounded = candidate
        else:
            break
    return _dump(bounded)


def format_utc_z(value: datetime | str | None, *, fallback: datetime | None = None) -> str:
    """Format a datetime or ISO-8601 string as UTC ISO-8601 ending in ``Z``."""
    dt: datetime | None = None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        raw = value.strip()
        if raw:
            normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
            try:
                dt = datetime.fromisoformat(normalized)
            except ValueError:
                dt = None
    if dt is None:
        dt = fallback or datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.isoformat().replace("+00:00", "Z")


def _sort_timestamp_key(timestamp: str) -> tuple[float, str]:
    try:
        normalized = timestamp[:-1] + "+00:00" if timestamp.endswith("Z") else timestamp
        return (datetime.fromisoformat(normalized).astimezone(timezone.utc).timestamp(), timestamp)
    except ValueError:
        return (0.0, timestamp)


def merge_diagnostic_steps(
    recorded: Sequence[CaptureDiagnosticStep],
    reconstructed: Sequence[CaptureDiagnosticStep],
) -> tuple[Literal["recorded", "reconstructed", "hybrid"], list[CaptureDiagnosticStep]]:
    """Combine recorded trace steps with reconstructed fallback steps without duplicating stages."""
    if not recorded:
        ordered = sorted(
            enumerate(reconstructed),
            key=lambda item: (_sort_timestamp_key(item[1].timestamp), item[0]),
        )
        return "reconstructed", [step for _, step in ordered]

    recorded_stages = {step.stage for step in recorded}
    supplements = [step for step in reconstructed if step.stage not in recorded_stages]
    combined = [*recorded, *supplements]
    ordered = sorted(
        enumerate(combined),
        key=lambda item: (_sort_timestamp_key(item[1].timestamp), item[0]),
    )
    source: Literal["recorded", "hybrid"] = "hybrid" if supplements else "recorded"
    return source, [step for _, step in ordered]
