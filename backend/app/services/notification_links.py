"""Where a notification sends its reader: the detection here, or the tracked object in Frigate."""

from typing import Optional
from urllib.parse import quote, urlsplit

from app.config_models import NotificationSettings


def _has_control_or_surrogate(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 or 0xD800 <= ord(ch) <= 0xDFFF for ch in value)


def validate_public_base_url(url: Optional[str], *, label: str = "Address") -> Optional[str]:
    """Validate and normalize an optional public http(s) base URL for links and SSO callbacks.

    Rejects missing schemes, missing hosts, embedded credentials, query strings, fragments,
    control characters, whitespace, and backslashes so configured base addresses cannot
    inject unexpected components into OAuth redirect URIs, reset links, or notification links.
    """
    if url is None:
        return None
    stripped = url.strip()
    if not stripped:
        return None
    if _has_control_or_surrogate(stripped) or any(ch.isspace() for ch in stripped):
        raise ValueError(f"{label} must be a valid http:// or https:// address with no spaces")
    try:
        parsed = urlsplit(stripped)
        _ = parsed.port
    except ValueError as exc:
        raise ValueError(f"{label} is not a valid address") from exc
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError(f"{label} must start with http:// or https://, for example https://feeder.example.com")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ValueError(f"{label} must not include credentials (username or password)")
    if parsed.query or "?" in stripped:
        raise ValueError(f"{label} must not include a query string")
    if parsed.fragment or "#" in stripped:
        raise ValueError(f"{label} must not include a fragment")
    if "\\" in parsed.path:
        raise ValueError(f"{label} must not include backslashes")
    return stripped.rstrip("/")


def public_base(url: Optional[str]) -> Optional[str]:
    """A usable public address, or None.

    Discord rejects an embed whose `url` has no scheme and Telegram rejects a button URL that is
    not http(s); either way the whole notification is dropped, not just the link. Addresses with
    credentials, query strings, fragments, or missing schemes are treated as no address at all,
    and the settings API refuses to save them.
    """
    try:
        return validate_public_base_url(url)
    except ValueError:
        return None


def instance_base(notifications: NotificationSettings) -> Optional[str]:
    """The public address of this install, or None when the owner never set one.

    `email.dashboard_url` predates the shared setting and is honoured as a fallback, so an
    install that only ever configured email links keeps them on every channel.
    """
    for candidate in (notifications.instance_url, notifications.email.dashboard_url):
        base = public_base(candidate)
        if base:
            return base
    return None


def configured_public_base(
    notifications: NotificationSettings,
    external_base_url: Optional[str],
) -> Optional[str]:
    """The configured public address for auth links and OAuth2 SSO callbacks, or None.

    Checks `notifications.instance_url`, `public_access.external_base_url`, and legacy
    `notifications.email.dashboard_url` in that order. Never reads request Host headers.
    """
    for candidate in (notifications.instance_url, external_base_url, notifications.email.dashboard_url):
        base = public_base(candidate)
        if base:
            return base
    return None


def detection_link(base: Optional[str], frigate_event: Optional[str]) -> Optional[str]:
    """The page that shows one detection here, or the detections page when there is no event."""
    if not base:
        return None
    if not frigate_event:
        return f"{base}/events"
    return f"{base}/events?event={quote(frigate_event, safe='')}"


def frigate_link(frigate_external_url: str, frigate_event: Optional[str]) -> Optional[str]:
    """The same tracked object in Frigate's Explore page, which reads `event_id` (Frigate 0.15+).

    Frigate's own notifications deep-link by review id, which YA-WAMF never holds; the Explore
    route is the one that works from an event id. No public Frigate address means no link, never
    a fallback to the internal one, which a phone could not reach anyway.
    """
    base = public_base(frigate_external_url)
    if not base:
        return None
    if not frigate_event:
        return f"{base}/explore"
    return f"{base}/explore?event_id={quote(frigate_event, safe='')}"


def notification_link(
    notifications: NotificationSettings, frigate_external_url: str, frigate_event: Optional[str]
) -> Optional[str]:
    """The link every channel carries for this detection, honouring the owner's choice of target."""
    if notifications.link_target == "frigate":
        return frigate_link(frigate_external_url, frigate_event)
    return detection_link(instance_base(notifications), frigate_event)
