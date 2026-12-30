"""Short-lived, browser-bound, single-use state and exchange stores for owner SSO.

Kept strictly isolated from email/iNaturalist integration OAuth state so an
integration OAuth callback can never cross-consume an owner sign-in flow.
Raw state tokens, browser nonces, and exchange codes are stored only as SHA-256
digests so a process dump does not reveal redeemable credentials.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import secrets
from time import monotonic
from typing import Optional

from app.services.sso_policy import SsoProvider

SSO_NONCE_COOKIE = "yawamf_sso_nonce"
SSO_EXCHANGE_COOKIE = "yawamf_sso_exchange"
SSO_STATE_TTL_SECONDS = 300
SSO_EXCHANGE_TTL_SECONDS = 60


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _safe_digest(value: str) -> str | None:
    try:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()
    except UnicodeEncodeError:
        return None


@dataclass(frozen=True)
class IssuedSsoState:
    state: str
    browser_nonce: str
    oidc_nonce: str | None = None


@dataclass(frozen=True)
class ConsumedSsoState:
    provider: SsoProvider
    code_verifier: str
    redirect_uri: str
    session_version: int
    oidc_nonce: str | None = None


@dataclass(frozen=True)
class _PendingStateRecord:
    provider: SsoProvider
    code_verifier: str
    redirect_uri: str
    session_version: int
    nonce_hash: str
    oidc_nonce: str | None
    expires_at: float


class SsoStateStore:
    """Bounded, monotonic-TTL store for pending Google/GitHub/OIDC SSO authorizations."""

    def __init__(self, *, ttl_seconds: float = SSO_STATE_TTL_SECONDS, max_pending: int = 128) -> None:
        self._ttl_seconds = float(ttl_seconds)
        self._max_pending = int(max_pending)
        self._records: "OrderedDict[tuple[SsoProvider, str], _PendingStateRecord]" = OrderedDict()

    def issue(
        self,
        provider: SsoProvider,
        *,
        code_verifier: str,
        redirect_uri: str,
        session_version: int = 0,
        now: Optional[float] = None,
    ) -> IssuedSsoState:
        moment = monotonic() if now is None else now
        self._sweep(moment)
        state = secrets.token_urlsafe(32)
        browser_nonce = secrets.token_urlsafe(32)
        oidc_nonce = secrets.token_urlsafe(32) if provider == "oidc" else None
        key = (provider, _digest(state))
        self._records[key] = _PendingStateRecord(
            provider=provider,
            code_verifier=code_verifier,
            redirect_uri=redirect_uri,
            session_version=session_version,
            nonce_hash=_digest(browser_nonce),
            oidc_nonce=oidc_nonce,
            expires_at=moment + self._ttl_seconds,
        )
        while len(self._records) > self._max_pending:
            self._records.popitem(last=False)
        return IssuedSsoState(state=state, browser_nonce=browser_nonce, oidc_nonce=oidc_nonce)

    def consume(
        self,
        provider: SsoProvider,
        state: str | None,
        browser_nonce: str | None,
        now: Optional[float] = None,
    ) -> Optional[ConsumedSsoState]:
        if not state:
            return None
        state_digest = _safe_digest(state)
        if state_digest is None:
            return None
        moment = monotonic() if now is None else now
        key = (provider, state_digest)
        record = self._records.get(key)
        if record is None:
            return None
        if moment >= record.expires_at:
            self._records.pop(key, None)
            return None
        # Do not let a cross-browser CSRF attempt burn the owner's legitimate pending state.
        nonce_digest = _safe_digest(browser_nonce) if browser_nonce else None
        if nonce_digest is None or not secrets.compare_digest(nonce_digest, record.nonce_hash):
            return None
        self._records.pop(key, None)
        return ConsumedSsoState(
            provider=record.provider,
            code_verifier=record.code_verifier,
            redirect_uri=record.redirect_uri,
            session_version=record.session_version,
            oidc_nonce=record.oidc_nonce,
        )

    def outstanding_keys(self) -> list[str]:
        return [state_hash for _, state_hash in self._records]

    def clear(self) -> None:
        self._records.clear()

    def _sweep(self, now: float) -> None:
        expired = [key for key, record in self._records.items() if now >= record.expires_at]
        for key in expired:
            del self._records[key]


@dataclass(frozen=True)
class IssuedSsoExchange:
    code: str
    browser_nonce: str


@dataclass(frozen=True)
class SsoExchangeGrant:
    username: str
    provider: SsoProvider
    session_version: int
    matched_identity: str


@dataclass(frozen=True)
class _ExchangeRecord:
    grant: SsoExchangeGrant
    nonce_hash: str
    expires_at: float


class SsoExchangeStore:
    """Single-use, 60-second code store so an SSO callback never places a JWT in a URL."""

    def __init__(self, *, ttl_seconds: float = SSO_EXCHANGE_TTL_SECONDS, max_pending: int = 64) -> None:
        self._ttl_seconds = float(ttl_seconds)
        self._max_pending = int(max_pending)
        self._records: "OrderedDict[str, _ExchangeRecord]" = OrderedDict()

    def issue(
        self,
        *,
        username: str,
        provider: SsoProvider,
        session_version: int,
        matched_identity: str = "",
        now: Optional[float] = None,
    ) -> IssuedSsoExchange:
        moment = monotonic() if now is None else now
        self._sweep(moment)
        code = secrets.token_urlsafe(32)
        browser_nonce = secrets.token_urlsafe(32)
        self._records[_digest(code)] = _ExchangeRecord(
            grant=SsoExchangeGrant(
                username=username,
                provider=provider,
                session_version=session_version,
                matched_identity=matched_identity,
            ),
            nonce_hash=_digest(browser_nonce),
            expires_at=moment + self._ttl_seconds,
        )
        while len(self._records) > self._max_pending:
            self._records.popitem(last=False)
        return IssuedSsoExchange(code=code, browser_nonce=browser_nonce)

    def redeem(
        self,
        code: str | None,
        browser_nonce: str | None,
        *,
        current_session_version: int,
        now: Optional[float] = None,
    ) -> Optional[SsoExchangeGrant]:
        if not code:
            return None
        key = _safe_digest(code)
        if key is None:
            return None
        moment = monotonic() if now is None else now
        record = self._records.get(key)
        if record is None:
            return None
        if moment >= record.expires_at:
            self._records.pop(key, None)
            return None
        nonce_digest = _safe_digest(browser_nonce) if browser_nonce else None
        if nonce_digest is None or not secrets.compare_digest(nonce_digest, record.nonce_hash):
            return None
        self._records.pop(key, None)
        if record.grant.session_version != current_session_version:
            return None
        return record.grant

    def outstanding_keys(self) -> list[str]:
        return list(self._records)

    def clear(self) -> None:
        self._records.clear()

    def _sweep(self, now: float) -> None:
        expired = [key for key, record in self._records.items() if now >= record.expires_at]
        for key in expired:
            del self._records[key]


sso_auth_states = SsoStateStore()
sso_exchange_codes = SsoExchangeStore()
