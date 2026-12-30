"""Pure OpenID Connect discovery validation, ID token verification, and claim merging.

No HTTP client, socket, database, or process-global state lives in this module so
every cryptographic and protocol invariant can be tested deterministically in pure
unit tests without network access.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
import secrets
from typing import Any
from urllib.parse import urlsplit

import jwt
from jwt.exceptions import InvalidTokenError, PyJWKError

from app.services.sso_policy import (
    DEFAULT_OIDC_GROUP_CLAIM,
    extract_oidc_groups,
    is_valid_email_address,
    match_oidc_identity_entry,
    normalize_sso_identity,
    validate_oidc_http_url,
)

ALLOWED_OIDC_ID_TOKEN_ALGORITHMS: frozenset[str] = frozenset(
    {
        "RS256",
        "RS384",
        "RS512",
        "ES256",
        "ES384",
        "ES512",
        "PS256",
        "PS384",
        "PS512",
        "EdDSA",
    }
)
_ALGORITHM_KEY_TYPES: dict[str, str] = {
    "RS256": "RSA",
    "RS384": "RSA",
    "RS512": "RSA",
    "PS256": "RSA",
    "PS384": "RSA",
    "PS512": "RSA",
    "ES256": "EC",
    "ES384": "EC",
    "ES512": "EC",
    "EdDSA": "OKP",
}
DEFAULT_ID_TOKEN_LEEWAY_SECONDS = 60


class OidcProtocolError(RuntimeError):
    """Raised when an OIDC discovery document, ID token, or UserInfo payload fails verification."""


class OidcUnknownKeyError(OidcProtocolError):
    """Raised when the ID token signing key is not found in the cached JWKS."""


@dataclass(frozen=True)
class OidcProviderMetadata:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str
    userinfo_endpoint: str | None = None
    token_endpoint_auth_methods_supported: tuple[str, ...] = ()


def validate_oidc_endpoint_url(
    value: Any,
    *,
    label: str,
    require_https: bool,
    allow_query: bool = False,
) -> str:
    """Validate one endpoint URL returned by OIDC discovery."""
    try:
        return validate_oidc_http_url(
            value,
            label=label,
            require_https=require_https,
            allow_query=allow_query,
        )
    except ValueError as exc:
        raise OidcProtocolError(str(exc)) from exc


def _safe_constant_time_equal(left: str, right: str) -> bool:
    try:
        left_bytes = left.encode("utf-8")
        right_bytes = right.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return secrets.compare_digest(left_bytes, right_bytes)


def _has_surrogates(value: str) -> bool:
    return any(0xD800 <= ord(ch) <= 0xDFFF for ch in value)


def parse_oidc_discovery_document(payload: Any, *, expected_issuer: str) -> OidcProviderMetadata:
    """Validate an OIDC discovery payload per RFC 8414 and OpenID Connect Discovery 1.0."""
    if not isinstance(payload, Mapping):
        raise OidcProtocolError("OIDC discovery response must be a JSON object")

    doc_issuer = payload.get("issuer")
    if not isinstance(doc_issuer, str) or not doc_issuer:
        raise OidcProtocolError("OIDC discovery response is missing issuer")
    if not _safe_constant_time_equal(doc_issuer, expected_issuer):
        raise OidcProtocolError("OIDC discovery issuer does not match configured issuer URL")

    require_https = urlsplit(expected_issuer).scheme.lower() == "https"
    authorization_endpoint = validate_oidc_endpoint_url(
        payload.get("authorization_endpoint"),
        label="authorization_endpoint",
        require_https=require_https,
        allow_query=True,
    )
    token_endpoint = validate_oidc_endpoint_url(
        payload.get("token_endpoint"),
        label="token_endpoint",
        require_https=require_https,
        allow_query=False,
    )
    jwks_uri = validate_oidc_endpoint_url(
        payload.get("jwks_uri"),
        label="jwks_uri",
        require_https=require_https,
        allow_query=False,
    )

    raw_userinfo = payload.get("userinfo_endpoint")
    userinfo_endpoint: str | None = None
    if raw_userinfo is not None and raw_userinfo != "":
        userinfo_endpoint = validate_oidc_endpoint_url(
            raw_userinfo,
            label="userinfo_endpoint",
            require_https=require_https,
            allow_query=False,
        )

    raw_methods = payload.get("token_endpoint_auth_methods_supported")
    auth_methods: tuple[str, ...] = ()
    if isinstance(raw_methods, list):
        auth_methods = tuple(item.strip() for item in raw_methods if isinstance(item, str) and item.strip())

    return OidcProviderMetadata(
        issuer=doc_issuer,
        authorization_endpoint=authorization_endpoint,
        token_endpoint=token_endpoint,
        jwks_uri=jwks_uri,
        userinfo_endpoint=userinfo_endpoint,
        token_endpoint_auth_methods_supported=auth_methods,
    )


def _select_candidate_jwks(jwks: Any, *, alg: str, kid: str | None) -> list[dict[str, Any]]:
    if not isinstance(jwks, Mapping):
        raise OidcProtocolError("OIDC JWKS payload must be a JSON object")
    raw_keys = jwks.get("keys")
    if not isinstance(raw_keys, list):
        raise OidcProtocolError("OIDC JWKS payload is missing keys list")

    expected_kty = _ALGORITHM_KEY_TYPES[alg]
    matches: list[dict[str, Any]] = []
    for entry in raw_keys:
        if not isinstance(entry, Mapping):
            continue
        kty = entry.get("kty")
        # Never allow symmetric keys (kty="oct") for ID token verification.
        if kty != expected_kty:
            continue
        use = entry.get("use")
        if use is not None and use != "sig":
            continue
        key_ops = entry.get("key_ops")
        if isinstance(key_ops, list) and "verify" not in key_ops:
            continue
        jwk_alg = entry.get("alg")
        if jwk_alg is not None and jwk_alg != alg:
            continue
        if kid is not None:
            if entry.get("kid") != kid:
                continue
        matches.append(dict(entry))
    return matches


def verify_oidc_id_token(
    id_token: Any,
    *,
    jwks: Any,
    expected_issuer: str,
    client_id: str,
    expected_nonce: str,
    leeway_seconds: int = DEFAULT_ID_TOKEN_LEEWAY_SECONDS,
) -> dict[str, Any]:
    """Cryptographically verify an OIDC ID token and enforce OIDC Core 1.0 §3.1.3.7 claims."""
    if not isinstance(id_token, str) or not id_token.strip():
        raise OidcProtocolError("OIDC ID token is missing")
    if not expected_nonce:
        raise OidcProtocolError("Expected OIDC nonce is missing")

    try:
        header = jwt.get_unverified_header(id_token)
    except InvalidTokenError as exc:
        raise OidcProtocolError("OIDC ID token header is invalid") from exc

    alg = header.get("alg")
    if not isinstance(alg, str) or alg not in ALLOWED_OIDC_ID_TOKEN_ALGORITHMS:
        raise OidcProtocolError("OIDC ID token uses an unsupported or unsafe signing algorithm")

    kid = header.get("kid")
    if kid is not None and (not isinstance(kid, str) or not kid.strip()):
        raise OidcProtocolError("OIDC ID token kid header is invalid")

    candidate_jwks = _select_candidate_jwks(jwks, alg=alg, kid=kid)
    if not candidate_jwks:
        raise OidcUnknownKeyError("No matching signing key found in OIDC JWKS")

    claims: dict[str, Any] | None = None
    last_error: Exception | None = None
    # Bound candidate verification attempts when a provider omits kid.
    for jwk_dict in candidate_jwks[:8]:
        try:
            signing_key = jwt.PyJWK.from_dict(jwk_dict, algorithm=alg).key
        except (PyJWKError, InvalidTokenError, ValueError, TypeError) as exc:
            last_error = exc
            continue
        try:
            decoded = jwt.decode(
                id_token,
                key=signing_key,
                algorithms=[alg],
                issuer=expected_issuer,
                leeway=timedelta(seconds=leeway_seconds),
                options={
                    "verify_signature": True,
                    "verify_exp": True,
                    "verify_nbf": True,
                    "verify_iat": False,
                    "verify_iss": True,
                    "verify_aud": False,
                    "require": ["sub", "iss", "aud", "exp"],
                },
            )
        except InvalidTokenError as exc:
            last_error = exc
            continue
        if isinstance(decoded, dict):
            claims = decoded
            break

    if claims is None:
        raise OidcProtocolError("OIDC ID token signature or standard claims failed verification") from last_error

    _validate_oidc_id_token_claims(
        claims,
        expected_issuer=expected_issuer,
        client_id=client_id,
        expected_nonce=expected_nonce,
    )
    return claims


def _validate_oidc_id_token_claims(
    claims: Mapping[str, Any],
    *,
    expected_issuer: str,
    client_id: str,
    expected_nonce: str,
) -> None:
    iss = claims.get("iss")
    if not isinstance(iss, str) or not _safe_constant_time_equal(iss, expected_issuer):
        raise OidcProtocolError("OIDC ID token issuer mismatch")

    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub.strip() or _has_surrogates(sub):
        raise OidcProtocolError("OIDC ID token sub claim is missing")

    raw_aud = claims.get("aud")
    if isinstance(raw_aud, str) and raw_aud:
        audiences = [raw_aud]
    elif isinstance(raw_aud, list) and raw_aud and all(isinstance(item, str) and item for item in raw_aud):
        audiences = raw_aud
    else:
        raise OidcProtocolError("OIDC ID token aud claim is invalid")

    if not any(_safe_constant_time_equal(aud, client_id) for aud in audiences):
        raise OidcProtocolError("OIDC ID token audience does not include client ID")

    azp = claims.get("azp")
    if len(audiences) > 1:
        if not isinstance(azp, str) or not _safe_constant_time_equal(azp, client_id):
            raise OidcProtocolError("OIDC ID token with multiple audiences must set azp to client ID")
    elif azp is not None:
        if not isinstance(azp, str) or not _safe_constant_time_equal(azp, client_id):
            raise OidcProtocolError("OIDC ID token azp does not match client ID")

    token_nonce = claims.get("nonce")
    if not isinstance(token_nonce, str) or not token_nonce:
        raise OidcProtocolError("OIDC ID token nonce is missing")
    if not _safe_constant_time_equal(token_nonce, expected_nonce):
        raise OidcProtocolError("OIDC ID token nonce mismatch")


def oidc_needs_userinfo(
    id_claims: Mapping[str, Any],
    *,
    group_claim: str = DEFAULT_OIDC_GROUP_CLAIM,
    allowed_identities: Sequence[str] | None = None,
) -> bool:
    """Return True only when UserInfo supplementation can still satisfy a missing allow-list claim."""
    email = id_claims.get("email")
    has_verified_email = (
        isinstance(email, str) and is_valid_email_address(email.strip()) and id_claims.get("email_verified") is True
    )
    claim_name = (group_claim or "").strip() or DEFAULT_OIDC_GROUP_CLAIM
    has_group_claim = claim_name in id_claims

    if allowed_identities is None:
        return not has_verified_email or not has_group_claim

    subject = id_claims.get("sub") if isinstance(id_claims.get("sub"), str) else None
    groups = extract_oidc_groups(id_claims, claim_name)
    matched, _reason, _entry = match_oidc_identity_entry(
        allowed_identities,
        subject=subject,
        email=email if isinstance(email, str) else None,
        email_verified=id_claims.get("email_verified"),
        groups=groups,
    )
    if matched:
        return False

    has_email_rule = False
    has_group_rule = False
    for raw in allowed_identities:
        if not isinstance(raw, str) or not raw.strip():
            continue
        try:
            canonical = normalize_sso_identity("oidc", raw)
        except ValueError:
            continue
        if canonical.startswith("group:"):
            has_group_rule = True
        elif not canonical.startswith("sub:"):
            has_email_rule = True

    return (has_email_rule and not has_verified_email) or (has_group_rule and not has_group_claim)


def merge_oidc_claims_with_userinfo(
    id_claims: Mapping[str, Any],
    userinfo: Any,
    *,
    group_claim: str = DEFAULT_OIDC_GROUP_CLAIM,
) -> tuple[str, str | None, Any, list[str]]:
    """Safely supplement ID token claims with UserInfo after strictly verifying matching sub."""
    id_sub = id_claims.get("sub")
    if not isinstance(id_sub, str) or not id_sub.strip() or _has_surrogates(id_sub):
        raise OidcProtocolError("OIDC ID token subject is missing")

    email = id_claims.get("email") if isinstance(id_claims.get("email"), str) else None
    email_verified = id_claims.get("email_verified")
    groups = extract_oidc_groups(id_claims, group_claim)

    if userinfo is None:
        return id_sub, email, email_verified, groups

    if not isinstance(userinfo, Mapping):
        raise OidcProtocolError("OIDC userinfo payload must be a JSON object")

    userinfo_sub = userinfo.get("sub")
    if not isinstance(userinfo_sub, str) or not _safe_constant_time_equal(userinfo_sub, id_sub):
        raise OidcProtocolError("OIDC userinfo subject does not match ID token subject")

    ui_email = userinfo.get("email") if isinstance(userinfo.get("email"), str) else None
    ui_email_verified = userinfo.get("email_verified")

    # Never pair email from one claim source with email_verified from another.
    if not (email and email_verified is True):
        if ui_email and ui_email_verified is True:
            email = ui_email
            email_verified = True
        elif not email and ui_email:
            email = ui_email
            email_verified = ui_email_verified

    claim_name = (group_claim or "").strip() or DEFAULT_OIDC_GROUP_CLAIM
    if claim_name not in id_claims and claim_name in userinfo:
        groups = extract_oidc_groups(userinfo, claim_name)

    return id_sub, email, email_verified, groups
