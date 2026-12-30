"""Pure unit tests for SSO identity binding policy, PKCE, and state/exchange stores."""

import base64
import hashlib

import pytest

from app.config_models import AuthSettings
from app.services.sso_policy import (
    DEFAULT_OIDC_DISPLAY_NAME,
    DEFAULT_OIDC_GROUP_CLAIM,
    DEFAULT_OIDC_SCOPES,
    available_sso_providers,
    extract_oidc_groups,
    extract_verified_github_emails,
    generate_pkce_pair,
    is_identity_in_provider_allowlist,
    is_sso_provider_ready,
    match_github_identity,
    match_google_identity,
    match_oidc_identity,
    match_oidc_identity_entry,
    normalize_oidc_display_name,
    normalize_oidc_group_claim,
    normalize_oidc_scopes,
    normalize_sso_identities,
    normalize_sso_identity,
    resolve_oidc_display_name,
    sso_access_revoked,
)
from app.services.sso_state import SsoExchangeStore, SsoStateStore


def test_normalize_google_identities_accepts_emails_and_subjects():
    assert normalize_sso_identity("google", " Owner@Example.COM ") == "owner@example.com"
    assert normalize_sso_identity("google", " sub:109876543210 ") == "sub:109876543210"
    assert normalize_sso_identities("google", ["Owner@Example.com", "owner@example.com", "sub:abc123", ""]) == [
        "owner@example.com",
        "sub:abc123",
    ]


@pytest.mark.parametrize(
    "bad", ["", "   ", "not-an-email", "sub:", "sub:has space", "id:12345", "a@b", "user@host..com"]
)
def test_normalize_google_identity_rejects_invalid_entries(bad):
    with pytest.raises(ValueError):
        normalize_sso_identity("google", bad)


def test_normalize_github_identities_accepts_emails_and_numeric_ids():
    assert normalize_sso_identity("github", " Owner@Example.COM ") == "owner@example.com"
    assert normalize_sso_identity("github", " id:424242 ") == "id:424242"
    assert normalize_sso_identities("github", ["ID:123", "id:123", "dev@example.org"]) == [
        "id:123",
        "dev@example.org",
    ]


@pytest.mark.parametrize("bad", ["", "octocat", "id:", "id:octocat", "sub:123", "bad email@example.com"])
def test_normalize_github_identity_rejects_handles_and_malformed_entries(bad):
    with pytest.raises(ValueError):
        normalize_sso_identity("github", bad)


def test_sso_provider_readiness_fails_closed_unless_fully_configured():
    base = AuthSettings(
        enabled=True,
        password_hash="$2b$12$abcdefghijklmnopqrstuuABCDEFGHIJKLMNOPQRSTUVWXYZ01234",
        sso_google_enabled=True,
        sso_google_client_id="client-id",
        sso_google_client_secret="client-secret",
        sso_google_allowed_identities=["owner@example.com"],
        sso_github_enabled=False,
    )
    assert is_sso_provider_ready(base, "google") is True
    assert is_sso_provider_ready(base, "github") is False
    assert available_sso_providers(base) == ["google"]

    # Fail closed if auth disabled, no password hash, empty allowlist, or missing secret/id.
    assert is_sso_provider_ready(base.model_copy(update={"enabled": False}), "google") is False
    assert is_sso_provider_ready(base.model_copy(update={"password_hash": None}), "google") is False
    assert is_sso_provider_ready(base.model_copy(update={"sso_google_allowed_identities": []}), "google") is False
    assert is_sso_provider_ready(base.model_copy(update={"sso_google_client_id": ""}), "google") is False
    assert is_sso_provider_ready(base.model_copy(update={"sso_google_client_secret": None}), "google") is False


def test_match_google_identity_requires_verified_email_or_explicit_subject():
    allowed = ["owner@example.com", "sub:google-sub-42"]
    assert match_google_identity(allowed, subject="other", email="Owner@Example.com", email_verified=True) == (
        True,
        "matched_verified_email",
    )
    assert match_google_identity(allowed, subject="google-sub-42", email=None, email_verified=False) == (
        True,
        "matched_subject",
    )
    # Unverified email MUST fail closed even when email matches allow-list.
    assert match_google_identity(allowed, subject="other", email="owner@example.com", email_verified=False) == (
        False,
        "unverified_email",
    )
    assert match_google_identity(allowed, subject="other", email="owner@example.com", email_verified="true") == (
        False,
        "unverified_email",
    )
    assert match_google_identity(allowed, subject="other", email="intruder@example.com", email_verified=True) == (
        False,
        "identity_not_allowed",
    )
    assert match_google_identity([], subject="google-sub-42", email="owner@example.com", email_verified=True) == (
        False,
        "empty_allowlist",
    )


def test_match_github_identity_requires_verified_email_or_numeric_id():
    allowed = ["owner@example.com", "id:98765"]
    verified = extract_verified_github_emails(
        [
            {"email": "unverified@example.com", "verified": False, "primary": False},
            {"email": "Owner@Example.com", "verified": True, "primary": True},
            {"email": "string-bool@example.com", "verified": "true", "primary": False},
        ]
    )
    assert verified == ["owner@example.com"]
    assert match_github_identity(allowed, user_id=111, verified_emails=verified) == (True, "matched_verified_email")
    assert match_github_identity(allowed, user_id=98765, verified_emails=[]) == (True, "matched_user_id")
    assert match_github_identity(allowed, user_id=True, verified_emails=[]) == (False, "identity_not_allowed")
    assert match_github_identity(allowed, user_id=111, verified_emails=[]) == (False, "unverified_email")
    assert match_github_identity(allowed, user_id=111, verified_emails=["other@example.com"]) == (
        False,
        "identity_not_allowed",
    )
    assert match_github_identity([], user_id=98765, verified_emails=["owner@example.com"]) == (
        False,
        "empty_allowlist",
    )


def test_sso_access_revoked_detects_disable_or_removed_identity_only():
    base = AuthSettings(
        sso_google_enabled=True,
        sso_google_allowed_identities=["a@example.com", "b@example.com"],
        sso_github_enabled=False,
        sso_github_allowed_identities=[],
    )
    # Adding GitHub or adding another Google email does not revoke existing sessions.
    assert (
        sso_access_revoked(
            base,
            base.model_copy(
                update={
                    "sso_google_allowed_identities": ["a@example.com", "b@example.com", "c@example.com"],
                    "sso_github_enabled": True,
                    "sso_github_allowed_identities": ["id:1"],
                }
            ),
        )
        is False
    )
    # Disabling Google SSO revokes.
    assert sso_access_revoked(base, base.model_copy(update={"sso_google_enabled": False})) is True
    # Removing an allowed identity revokes.
    assert (
        sso_access_revoked(base, base.model_copy(update={"sso_google_allowed_identities": ["a@example.com"]})) is True
    )


def test_generate_pkce_pair_produces_valid_s256_challenge():
    verifier, challenge = generate_pkce_pair()
    assert 43 <= len(verifier) <= 128
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
    assert challenge == expected
    assert "=" not in challenge


def test_match_google_identity_handles_non_ascii_email_without_crashing():
    allowed = ["owner@example.com"]
    assert match_google_identity(allowed, subject="sub-1", email="jürgen@example.com", email_verified=True) == (
        False,
        "identity_not_allowed",
    )
    assert match_google_identity(allowed, subject="jürgen-sub", email="owner@example.com", email_verified=True) == (
        True,
        "matched_verified_email",
    )


def test_match_github_identity_handles_non_ascii_email_without_crashing():
    allowed = ["owner@example.com"]
    assert match_github_identity(allowed, user_id=42, verified_emails=["jürgen@example.com"]) == (
        False,
        "identity_not_allowed",
    )


def test_sso_state_store_enforces_provider_nonce_expiry_and_single_use():
    store = SsoStateStore(ttl_seconds=300, max_pending=2)
    issued = store.issue(
        "google",
        code_verifier="verifier-1",
        redirect_uri="https://feeder.example.com/api/auth/sso/google/callback",
        session_version=7,
        now=100.0,
    )
    # Raw state and browser nonce are never stored directly in keys.
    assert issued.state not in store.outstanding_keys()
    # Wrong provider cannot consume it.
    assert store.consume("github", issued.state, issued.browser_nonce, now=101.0) is None
    # Wrong or missing browser nonce fails closed without consuming the legitimate flow.
    assert store.consume("google", issued.state, "wrong-nonce", now=101.0) is None
    assert store.consume("google", issued.state, None, now=101.0) is None
    # Correct provider + state + nonce consumes once and preserves session_version.
    consumed = store.consume("google", issued.state, issued.browser_nonce, now=102.0)
    assert consumed is not None
    assert consumed.code_verifier == "verifier-1"
    assert consumed.redirect_uri == "https://feeder.example.com/api/auth/sso/google/callback"
    assert consumed.session_version == 7
    # Replay fails.
    assert store.consume("google", issued.state, issued.browser_nonce, now=103.0) is None

    # Expiry boundary fails closed.
    expiring = store.issue("github", code_verifier="v2", redirect_uri="https://x/cb", session_version=7, now=200.0)
    assert store.consume("github", expiring.state, expiring.browser_nonce, now=500.0) is None


def test_sso_exchange_store_enforces_nonce_session_version_and_single_use():
    store = SsoExchangeStore(ttl_seconds=60, max_pending=2)
    issued = store.issue(
        username="admin",
        provider="google",
        session_version=3,
        matched_identity="owner@example.com",
        now=10.0,
    )
    assert issued.code not in store.outstanding_keys()
    # Wrong browser nonce rejected.
    assert store.redeem(issued.code, "wrong-nonce", current_session_version=3, now=20.0) is None
    # Session version bump invalidates pending exchange code.
    assert store.redeem(issued.code, issued.browser_nonce, current_session_version=4, now=20.0) is None

    fresh = store.issue(
        username="admin",
        provider="github",
        session_version=4,
        matched_identity="id:42",
        now=30.0,
    )
    grant = store.redeem(fresh.code, fresh.browser_nonce, current_session_version=4, now=40.0)
    assert grant is not None
    assert grant.username == "admin"
    assert grant.provider == "github"
    assert grant.matched_identity == "id:42"
    # Single-use replay rejected.
    assert store.redeem(fresh.code, fresh.browser_nonce, current_session_version=4, now=41.0) is None


def test_normalize_oidc_identities_accepts_emails_subjects_and_groups():
    assert normalize_sso_identity("oidc", " Owner@Example.COM ") == "owner@example.com"
    assert normalize_sso_identity("oidc", " SUB:oidc-sub-42 ") == "sub:oidc-sub-42"
    assert normalize_sso_identity("oidc", " GROUP:authentik Admins ") == "group:authentik Admins"
    assert normalize_sso_identities(
        "oidc",
        ["Owner@Example.com", "owner@example.com", "sub:abc-1", "group:Bird Owners", "GROUP:Bird Owners", ""],
    ) == [
        "owner@example.com",
        "sub:abc-1",
        "group:Bird Owners",
    ]


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "   ",
        "bare-username",
        "sub:",
        "sub:has space",
        "group:",
        "group:   ",
        "id:12345",
        "group:bad\nline",
        "sub:bad\x00sub",
    ],
)
def test_normalize_oidc_identity_rejects_invalid_entries(bad):
    with pytest.raises(ValueError):
        normalize_sso_identity("oidc", bad)


def test_normalize_oidc_settings_helpers_validate_display_name_scopes_and_group_claim():
    assert normalize_oidc_display_name(None) == DEFAULT_OIDC_DISPLAY_NAME
    assert normalize_oidc_display_name("   ") == DEFAULT_OIDC_DISPLAY_NAME
    assert normalize_oidc_display_name("  Authentik  SSO  ") == "Authentik SSO"
    with pytest.raises(ValueError):
        normalize_oidc_display_name("x" * 61)
    with pytest.raises(ValueError):
        normalize_oidc_display_name("bad\nname")

    assert normalize_oidc_scopes(None) == DEFAULT_OIDC_SCOPES
    assert normalize_oidc_scopes("  openid   email   groups   email ") == "openid email groups"
    with pytest.raises(ValueError):
        normalize_oidc_scopes("email profile")
    with pytest.raises(ValueError):
        normalize_oidc_scopes("OPENID email")

    assert normalize_oidc_group_claim(None) == DEFAULT_OIDC_GROUP_CLAIM
    assert normalize_oidc_group_claim("  roles  ") == "roles"
    with pytest.raises(ValueError):
        normalize_oidc_group_claim("bad claim")


def test_oidc_provider_readiness_supports_public_pkce_and_confidential_clients_and_fails_closed():
    public_client = AuthSettings(
        enabled=True,
        password_hash="$2b$12$abcdefghijklmnopqrstuuABCDEFGHIJKLMNOPQRSTUVWXYZ01234",
        sso_oidc_enabled=True,
        sso_oidc_display_name="Pocket ID",
        sso_oidc_issuer_url="https://id.example.com",
        sso_oidc_client_id="pocket-client",
        sso_oidc_client_secret=None,
        sso_oidc_scopes="openid email profile",
        sso_oidc_group_claim="groups",
        sso_oidc_allowed_identities=["owner@example.com"],
    )
    assert is_sso_provider_ready(public_client, "oidc") is True
    assert available_sso_providers(public_client) == ["oidc"]
    assert resolve_oidc_display_name(public_client) == "Pocket ID"
    assert is_identity_in_provider_allowlist(public_client, "oidc", "owner@example.com") is True
    assert is_identity_in_provider_allowlist(public_client, "oidc", "other@example.com") is False

    # Confidential client also ready
    confidential = public_client.model_copy(update={"sso_oidc_client_secret": "oidc-secret"})
    assert is_sso_provider_ready(confidential, "oidc") is True

    # Fail closed on missing/invalid settings
    assert is_sso_provider_ready(public_client.model_copy(update={"enabled": False}), "oidc") is False
    assert is_sso_provider_ready(public_client.model_copy(update={"password_hash": None}), "oidc") is False
    assert is_sso_provider_ready(public_client.model_copy(update={"sso_oidc_enabled": False}), "oidc") is False
    assert is_sso_provider_ready(public_client.model_copy(update={"sso_oidc_issuer_url": None}), "oidc") is False
    assert (
        is_sso_provider_ready(
            public_client.model_copy(update={"sso_oidc_issuer_url": "http://169.254.169.254"}), "oidc"
        )
        is False
    )
    assert is_sso_provider_ready(public_client.model_copy(update={"sso_oidc_client_id": ""}), "oidc") is False
    assert is_sso_provider_ready(public_client.model_copy(update={"sso_oidc_scopes": "email profile"}), "oidc") is False
    assert is_sso_provider_ready(public_client.model_copy(update={"sso_oidc_allowed_identities": []}), "oidc") is False


def test_match_oidc_identity_supports_verified_email_subject_group_and_non_ascii():
    allowed = ["owner@example.com", "sub:oidc-sub-7", "group:authentik Admins", "group:Vögel"]

    assert match_oidc_identity_entry(
        allowed, subject="other", email="Owner@Example.com", email_verified=True, groups=[]
    ) == (True, "matched_verified_email", "owner@example.com")
    assert match_oidc_identity_entry(allowed, subject="oidc-sub-7", email=None, email_verified=False, groups=[]) == (
        True,
        "matched_subject",
        "sub:oidc-sub-7",
    )
    assert match_oidc_identity_entry(
        allowed, subject="other", email="unverified@example.com", email_verified=False, groups=["authentik Admins"]
    ) == (True, "matched_group", "group:authentik Admins")
    assert match_oidc_identity_entry(
        allowed, subject="other", email="jürgen@example.com", email_verified=True, groups=["Vögel"]
    ) == (True, "matched_group", "group:Vögel")

    # Unverified email must fail closed when neither sub nor group matches
    assert match_oidc_identity(
        ["owner@example.com"], subject="other", email="owner@example.com", email_verified=False, groups=[]
    ) == (False, "unverified_email")
    assert match_oidc_identity(
        ["owner@example.com"], subject="other", email="owner@example.com", email_verified="true", groups=[]
    ) == (False, "unverified_email")
    assert match_oidc_identity(
        ["owner@example.com"], subject="other", email="owner@example.com", email_verified=1, groups=[]
    ) == (False, "unverified_email")
    assert match_oidc_identity(
        [], subject="oidc-sub-7", email="owner@example.com", email_verified=True, groups=["authentik Admins"]
    ) == (False, "empty_allowlist")

    assert extract_oidc_groups({"groups": "single-group"}, "groups") == ["single-group"]
    assert extract_oidc_groups({"roles": ["owner", 42, "  ", "owner"]}, "roles") == ["owner"]


def test_sso_access_revoked_detects_oidc_config_and_allowlist_changes():
    base = AuthSettings(
        sso_oidc_enabled=True,
        sso_oidc_display_name="Authentik",
        sso_oidc_issuer_url="https://auth.example.com/application/o/yawamf/",
        sso_oidc_client_id="client-1",
        sso_oidc_group_claim="groups",
        sso_oidc_allowed_identities=["owner@example.com", "group:owners"],
    )
    # Non-revoking changes: display name update or adding another identity
    assert (
        sso_access_revoked(
            base,
            base.model_copy(
                update={
                    "sso_oidc_display_name": "Home SSO",
                    "sso_oidc_allowed_identities": ["owner@example.com", "group:owners", "sub:2"],
                }
            ),
        )
        is False
    )
    # Revoking changes
    assert sso_access_revoked(base, base.model_copy(update={"sso_oidc_enabled": False})) is True
    assert (
        sso_access_revoked(
            base, base.model_copy(update={"sso_oidc_issuer_url": "https://other.example.com/application/o/yawamf/"})
        )
        is True
    )
    assert sso_access_revoked(base, base.model_copy(update={"sso_oidc_client_id": "client-2"})) is True
    assert sso_access_revoked(base, base.model_copy(update={"sso_oidc_group_claim": "roles"})) is True
    assert (
        sso_access_revoked(base, base.model_copy(update={"sso_oidc_allowed_identities": ["owner@example.com"]})) is True
    )


def test_sso_state_store_generates_and_preserves_oidc_nonce():
    store = SsoStateStore(ttl_seconds=300, max_pending=4)
    issued = store.issue(
        "oidc",
        code_verifier="verifier-oidc",
        redirect_uri="https://feeder.example.com/api/auth/sso/oidc/callback",
        session_version=2,
        now=100.0,
    )
    assert issued.oidc_nonce is not None
    assert len(issued.oidc_nonce) >= 32
    consumed = store.consume("oidc", issued.state, issued.browser_nonce, now=105.0)
    assert consumed is not None
    assert consumed.oidc_nonce == issued.oidc_nonce


def test_allowlist_matching_prevents_prefix_confusion_and_kelvin_unicode_folding():
    # P1-1: email claim containing "sub:..." or "group:..." MUST NEVER match subject/group entries!
    assert match_oidc_identity_entry(
        ["sub:owner-uuid"],
        subject="attacker",
        email="sub:owner-uuid",
        email_verified=True,
        groups=[],
    ) == (False, "identity_not_allowed", None)
    assert match_oidc_identity_entry(
        ["group:owners"],
        subject="attacker",
        email="group:owners",
        email_verified=True,
        groups=[],
    ) == (False, "identity_not_allowed", None)
    assert match_google_identity(
        ["sub:google-owner-1"],
        subject="attacker",
        email="sub:google-owner-1",
        email_verified=True,
    ) == (False, "identity_not_allowed")

    # P1-1: Unicode Kelvin sign (U+212A) folds to 'k' under .lower(), MUST be rejected!
    assert match_oidc_identity(
        ["kate@example.com"],
        subject="attacker",
        email="\u212aate@example.com",
        email_verified=True,
        groups=[],
    ) == (False, "identity_not_allowed")
    assert match_google_identity(
        ["kate@example.com"],
        subject="attacker",
        email="\u212aate@example.com",
        email_verified=True,
    ) == (False, "identity_not_allowed")
    assert extract_verified_github_emails([{"email": "\u212aate@example.com", "verified": True}]) == []
    assert match_github_identity(
        ["kate@example.com"],
        user_id=999,
        verified_emails=["\u212aate@example.com"],
    ) == (False, "identity_not_allowed")


def test_allowlist_matching_handles_lone_surrogates_without_unicode_encode_error():
    # P2-7: Malformed lone surrogates in claims must fail closed cleanly, never raise UnicodeEncodeError.
    assert match_oidc_identity(
        ["owner@example.com", "sub:owner-1", "group:owners"],
        subject="bad\ud800sub",
        email="bad\ud800@example.com",
        email_verified=True,
        groups=["bad\ud800group"],
    ) == (False, "identity_not_allowed")
    assert match_google_identity(
        ["owner@example.com", "sub:owner-1"],
        subject="bad\ud800sub",
        email="bad\ud800@example.com",
        email_verified=True,
    ) == (False, "identity_not_allowed")


@pytest.mark.parametrize(
    "reserved_claim",
    [
        "aud",
        "azp",
        "email",
        "EMAIL",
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
    ],
)
def test_oidc_group_claim_rejects_identity_claims(reserved_claim):
    # P2-8 / N6: Prevent aliasing group: matching onto identity or client-wide token claims.
    with pytest.raises(ValueError):
        normalize_oidc_group_claim(reserved_claim)

    bad_auth = AuthSettings(
        enabled=True,
        password_hash="$2b$12$abcdefghijklmnopqrstuuABCDEFGHIJKLMNOPQRSTUVWXYZ01234",
        sso_oidc_enabled=True,
        sso_oidc_issuer_url="https://id.example.com",
        sso_oidc_client_id="cid",
        sso_oidc_group_claim=reserved_claim,
        sso_oidc_allowed_identities=["group:owners"],
    )
    assert is_sso_provider_ready(bad_auth, "oidc") is False


def test_allowlist_matching_does_not_trim_padded_subject_or_group_claims():
    # N5: Saved allow-list entries are trimmed, so claim values must match verbatim without stripping.
    assert match_oidc_identity(
        ["sub:owner-uuid", "group:owners"],
        subject=" owner-uuid",
        email=None,
        email_verified=False,
        groups=[],
    ) == (False, "identity_not_allowed")
    assert match_oidc_identity(
        ["sub:owner-uuid", "group:owners"],
        subject="other",
        email=None,
        email_verified=False,
        groups=[" owners", "owners "],
    ) == (False, "identity_not_allowed")
    assert extract_oidc_groups({"groups": [" owners", "owners "]}, "groups") == [" owners", "owners "]
    assert match_google_identity(
        ["sub:google-owner-1"],
        subject=" google-owner-1",
        email=None,
        email_verified=False,
    ) == (False, "identity_not_allowed")
