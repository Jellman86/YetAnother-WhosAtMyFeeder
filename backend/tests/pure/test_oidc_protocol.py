"""Pure unit tests for OIDC URL validation, discovery verification, and JWT verification."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
import jwt
import pytest

from app.services.oidc_protocol import (
    OidcProtocolError,
    OidcUnknownKeyError,
    merge_oidc_claims_with_userinfo,
    oidc_needs_userinfo,
    parse_oidc_discovery_document,
    validate_oidc_endpoint_url,
    verify_oidc_id_token,
)
from app.services.sso_policy import normalize_oidc_issuer_url


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _make_jwk(private_key, alg: str, kid: str = "key-1", use: str = "sig") -> dict:
    algo = jwt.algorithms.get_default_algorithms()[alg]
    jwk_dict = json.loads(algo.to_jwk(private_key.public_key()))
    jwk_dict["kid"] = kid
    if use:
        jwk_dict["use"] = use
    return jwk_dict


@pytest.fixture(scope="module")
def rsa_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="module")
def ec_key():
    return ec.generate_private_key(ec.SECP256R1())


@pytest.fixture(scope="module")
def ed_key():
    return ed25519.Ed25519PrivateKey.generate()


class TestOidcUrlValidation:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            (
                "https://AUTH.Example.COM/application/o/yawamf/",
                "https://auth.example.com/application/o/yawamf/",
            ),
            (
                "https://keycloak.example.com/realms/home",
                "https://keycloak.example.com/realms/home",
            ),
            (
                "http://idp.local:9000/application/o/yawamf/",
                "http://idp.local:9000/application/o/yawamf/",
            ),
            (
                "https://192.168.1.50:9443/oidc",
                "https://192.168.1.50:9443/oidc",
            ),
            (
                "http://127.0.0.1:8080",
                "http://127.0.0.1:8080",
            ),
        ],
    )
    def test_accepts_valid_issuer_urls_and_preserves_trailing_slash(self, raw, expected):
        assert normalize_oidc_issuer_url(raw) == expected

    @pytest.mark.parametrize(
        "bad",
        [
            "ftp://auth.example.com",
            "file:///etc/passwd",
            "javascript:alert(1)",
            "https://" + "alice" + ":" + "redacted" + "@auth.example.com",
            "https://alice@auth.example.com",
            "https://auth.example.com?foo=bar",
            "https://auth.example.com#frag",
            "https://auth.example.com/.well-known/openid-configuration",
            "http://169.254.169.254",
            "https://169.254.169.254/latest/meta-data",
            "http://169.254.170.2/v2/credentials",
            "http://169\u3002254\u3002169\u3002254/latest",
            "http://100.100.100.200/latest/meta-data",
            "http://[fd00:ec2::254]/latest",
            "http://[fd20:ce::254]/latest",
            "https://[fd20:ce::254]/oidc",
            "http://[fe80::1]/oidc",
            "http://[::ffff:169.254.169.254]/latest",
            "http://[::ffff:100.100.100.200]/latest",
            "http://[64:ff9b::169.254.169.254]/latest",
            "http://[64:ff9b::100.100.100.200]/latest",
            "http://[2002:a9fe:a9fe::1]/latest",
            "http://metadata.google.internal/computeMetadata/v1",
            "http://metadata.goog/",
            "http://0.0.0.0:8080",
            "http://[::]:8080",
            "http://2852039166/latest",
            "http://0xa9fea9fe/latest",
            "http://0251.0376.0251.0376/latest",
            "https://auth.example.com\n/evil",
            "https://auth.example.com/\ud800",
        ],
    )
    def test_rejects_unsafe_or_malformed_issuer_urls(self, bad):
        with pytest.raises(ValueError):
            normalize_oidc_issuer_url(bad)

    def test_endpoint_validation_blocks_https_to_http_downgrade(self):
        with pytest.raises(OidcProtocolError):
            validate_oidc_endpoint_url(
                "http://auth.example.com/token",
                label="token_endpoint",
                require_https=True,
            )
        assert (
            validate_oidc_endpoint_url(
                "https://auth.example.com/token",
                label="token_endpoint",
                require_https=True,
            )
            == "https://auth.example.com/token"
        )


class TestOidcDiscoveryValidation:
    def test_parses_valid_discovery_document_with_exact_issuer_match(self):
        issuer = "https://auth.example.com/application/o/yawamf/"
        doc = {
            "issuer": issuer,
            "authorization_endpoint": "https://auth.example.com/application/o/authorize/",
            "token_endpoint": "https://auth.example.com/application/o/token/",
            "jwks_uri": "https://auth.example.com/application/o/yawamf/jwks/",
            "userinfo_endpoint": "https://auth.example.com/application/o/userinfo/",
            "token_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post"],
        }
        meta = parse_oidc_discovery_document(doc, expected_issuer=issuer)
        assert meta.issuer == issuer
        assert meta.authorization_endpoint == doc["authorization_endpoint"]
        assert meta.token_endpoint == doc["token_endpoint"]
        assert meta.jwks_uri == doc["jwks_uri"]
        assert meta.userinfo_endpoint == doc["userinfo_endpoint"]
        assert meta.token_endpoint_auth_methods_supported == ("client_secret_basic", "client_secret_post")

    def test_rejects_issuer_mismatch_and_trailing_slash_drift(self):
        doc = {
            "issuer": "https://auth.example.com/application/o/yawamf",
            "authorization_endpoint": "https://auth.example.com/authorize",
            "token_endpoint": "https://auth.example.com/token",
            "jwks_uri": "https://auth.example.com/jwks",
        }
        with pytest.raises(OidcProtocolError, match="issuer"):
            parse_oidc_discovery_document(doc, expected_issuer="https://auth.example.com/application/o/yawamf/")

        with pytest.raises(OidcProtocolError, match="issuer"):
            parse_oidc_discovery_document(doc, expected_issuer="https://evil.example.com/application/o/yawamf")

    @pytest.mark.parametrize("field", ["authorization_endpoint", "token_endpoint", "jwks_uri", "userinfo_endpoint"])
    def test_rejects_scheme_downgrade_or_metadata_address_in_discovered_endpoints(self, field):
        issuer = "https://auth.example.com"
        base_doc = {
            "issuer": issuer,
            "authorization_endpoint": "https://auth.example.com/authorize",
            "token_endpoint": "https://auth.example.com/token",
            "jwks_uri": "https://auth.example.com/jwks",
            "userinfo_endpoint": "https://auth.example.com/userinfo",
        }

        downgraded = {**base_doc, field: "http://auth.example.com/downgraded"}
        with pytest.raises(OidcProtocolError):
            parse_oidc_discovery_document(downgraded, expected_issuer=issuer)

        ssrf = {**base_doc, field: "https://169.254.169.254/latest/meta-data"}
        with pytest.raises(OidcProtocolError):
            parse_oidc_discovery_document(ssrf, expected_issuer=issuer)

        ssrf_v6 = {**base_doc, field: "https://[fd00:ec2::254]/latest"}
        with pytest.raises(OidcProtocolError):
            parse_oidc_discovery_document(ssrf_v6, expected_issuer=issuer)


class TestOidcIdTokenVerification:
    def _base_claims(self, now: int) -> dict:
        return {
            "iss": "https://auth.example.com/application/o/yawamf/",
            "sub": "user-123",
            "aud": "yawamf-client",
            "exp": now + 300,
            "iat": now,
            "nonce": "expected-nonce-value",
            "email": "owner@example.com",
            "email_verified": True,
            "groups": ["bird-owners"],
        }

    def test_verifies_valid_rs256_ps256_es256_and_eddsa_tokens(self, rsa_key, ec_key, ed_key):
        now = int(time.time())
        cases = [
            ("RS256", rsa_key, "rsa-1"),
            ("PS256", rsa_key, "ps-1"),
            ("ES256", ec_key, "ec-1"),
            ("EdDSA", ed_key, "ed-1"),
        ]
        for alg, key, kid in cases:
            claims = self._base_claims(now)
            token = jwt.encode(claims, key, algorithm=alg, headers={"kid": kid})
            jwks = {"keys": [_make_jwk(key, alg, kid=kid)]}
            verified = verify_oidc_id_token(
                token,
                jwks=jwks,
                expected_issuer=claims["iss"],
                client_id="yawamf-client",
                expected_nonce="expected-nonce-value",
            )
            assert verified["sub"] == "user-123"
            assert verified["email"] == "owner@example.com"

    def test_rejects_alg_none_and_hs256_algorithm_confusion(self, rsa_key):
        now = int(time.time())
        claims = self._base_claims(now)
        jwks = {"keys": [_make_jwk(rsa_key, "RS256", kid="rsa-1")]}

        # alg: none unsigned token
        none_header = _b64url(json.dumps({"alg": "none", "typ": "JWT"}).encode("utf-8"))
        none_payload = _b64url(json.dumps(claims).encode("utf-8"))
        none_token = f"{none_header}.{none_payload}."
        with pytest.raises(OidcProtocolError, match="algorithm"):
            verify_oidc_id_token(
                none_token,
                jwks=jwks,
                expected_issuer=claims["iss"],
                client_id="yawamf-client",
                expected_nonce="expected-nonce-value",
            )

        # HS256 signed with RSA public key PEM (classic algorithm confusion attack)
        pub_pem = rsa_key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        hs_header = _b64url(json.dumps({"alg": "HS256", "typ": "JWT", "kid": "rsa-1"}).encode("utf-8"))
        hs_payload = _b64url(json.dumps(claims).encode("utf-8"))
        signing_input = f"{hs_header}.{hs_payload}".encode("ascii")
        hs_sig = _b64url(hmac.new(pub_pem, signing_input, hashlib.sha256).digest())
        hs_token = f"{hs_header}.{hs_payload}.{hs_sig}"
        with pytest.raises(OidcProtocolError, match="algorithm"):
            verify_oidc_id_token(
                hs_token,
                jwks=jwks,
                expected_issuer=claims["iss"],
                client_id="yawamf-client",
                expected_nonce="expected-nonce-value",
            )

        # Symmetric oct JWK in JWKS must never verify HS256 either
        oct_jwks = {"keys": [{"kty": "oct", "k": _b64url(b"shared-secret-value-at-least-32-bytes!"), "kid": "sym-1"}]}
        hs_sym_token = jwt.encode(
            claims,
            "shared-secret-value-at-least-32-bytes!",
            algorithm="HS256",
            headers={"kid": "sym-1"},
        )
        with pytest.raises(OidcProtocolError, match="algorithm"):
            verify_oidc_id_token(
                hs_sym_token,
                jwks=oct_jwks,
                expected_issuer=claims["iss"],
                client_id="yawamf-client",
                expected_nonce="expected-nonce-value",
            )

    def test_enforces_iss_aud_azp_nonce_exp_nbf_and_unknown_kid(self, rsa_key):
        now = int(time.time())
        jwks = {"keys": [_make_jwk(rsa_key, "RS256", kid="rsa-1")]}

        def encode(overrides: dict, *, kid: str = "rsa-1") -> str:
            payload = {**self._base_claims(now), **overrides}
            return jwt.encode(payload, rsa_key, algorithm="RS256", headers={"kid": kid})

        issuer = "https://auth.example.com/application/o/yawamf/"

        # Wrong issuer
        with pytest.raises(OidcProtocolError):
            verify_oidc_id_token(
                encode({"iss": "https://other.example.com/"}),
                jwks=jwks,
                expected_issuer=issuer,
                client_id="yawamf-client",
                expected_nonce="expected-nonce-value",
            )

        # Wrong audience
        with pytest.raises(OidcProtocolError):
            verify_oidc_id_token(
                encode({"aud": "other-client"}),
                jwks=jwks,
                expected_issuer=issuer,
                client_id="yawamf-client",
                expected_nonce="expected-nonce-value",
            )

        # Multi-audience requires matching azp
        valid_multi = verify_oidc_id_token(
            encode({"aud": ["yawamf-client", "other-app"], "azp": "yawamf-client"}),
            jwks=jwks,
            expected_issuer=issuer,
            client_id="yawamf-client",
            expected_nonce="expected-nonce-value",
        )
        assert valid_multi["sub"] == "user-123"

        with pytest.raises(OidcProtocolError, match="azp"):
            verify_oidc_id_token(
                encode({"aud": ["yawamf-client", "other-app"]}),
                jwks=jwks,
                expected_issuer=issuer,
                client_id="yawamf-client",
                expected_nonce="expected-nonce-value",
            )

        with pytest.raises(OidcProtocolError, match="azp"):
            verify_oidc_id_token(
                encode({"aud": ["yawamf-client", "other-app"], "azp": "other-app"}),
                jwks=jwks,
                expected_issuer=issuer,
                client_id="yawamf-client",
                expected_nonce="expected-nonce-value",
            )

        # Wrong or missing nonce
        with pytest.raises(OidcProtocolError, match="nonce"):
            verify_oidc_id_token(
                encode({"nonce": "wrong-nonce"}),
                jwks=jwks,
                expected_issuer=issuer,
                client_id="yawamf-client",
                expected_nonce="expected-nonce-value",
            )

        no_nonce_claims = self._base_claims(now)
        del no_nonce_claims["nonce"]
        no_nonce_token = jwt.encode(no_nonce_claims, rsa_key, algorithm="RS256", headers={"kid": "rsa-1"})
        with pytest.raises(OidcProtocolError, match="nonce"):
            verify_oidc_id_token(
                no_nonce_token,
                jwks=jwks,
                expected_issuer=issuer,
                client_id="yawamf-client",
                expected_nonce="expected-nonce-value",
            )

        # Expired token beyond leeway
        with pytest.raises(OidcProtocolError):
            verify_oidc_id_token(
                encode({"exp": now - 600}),
                jwks=jwks,
                expected_issuer=issuer,
                client_id="yawamf-client",
                expected_nonce="expected-nonce-value",
            )

        # Not-before in future beyond leeway
        with pytest.raises(OidcProtocolError):
            verify_oidc_id_token(
                encode({"nbf": now + 600}),
                jwks=jwks,
                expected_issuer=issuer,
                client_id="yawamf-client",
                expected_nonce="expected-nonce-value",
            )

        # Unknown kid raises OidcUnknownKeyError for rotation refresh handling
        with pytest.raises(OidcUnknownKeyError):
            verify_oidc_id_token(
                encode({}, kid="rotated-key-2"),
                jwks=jwks,
                expected_issuer=issuer,
                client_id="yawamf-client",
                expected_nonce="expected-nonce-value",
            )


class TestOidcUserInfoMerge:
    def test_merges_missing_email_and_groups_only_when_sub_matches(self):
        id_claims = {"sub": "sub-1"}
        userinfo = {
            "sub": "sub-1",
            "email": "owner@example.com",
            "email_verified": True,
            "groups": ["authentik Admins", "yawamf-owners"],
        }
        subject, email, email_verified, groups = merge_oidc_claims_with_userinfo(
            id_claims,
            userinfo,
            group_claim="groups",
        )
        assert subject == "sub-1"
        assert email == "owner@example.com"
        assert email_verified is True
        assert groups == ["authentik Admins", "yawamf-owners"]

    def test_fails_closed_when_userinfo_sub_differs_from_id_token_sub(self):
        with pytest.raises(OidcProtocolError, match="subject"):
            merge_oidc_claims_with_userinfo(
                {"sub": "sub-1"},
                {"sub": "sub-2", "email": "owner@example.com", "email_verified": True},
                group_claim="groups",
            )

    def test_never_splices_email_from_id_token_with_verified_flag_from_different_userinfo_email(self):
        subject, email, email_verified, _groups = merge_oidc_claims_with_userinfo(
            {"sub": "sub-1", "email": "unverified@example.com", "email_verified": False},
            {"sub": "sub-1", "email": "verified@example.com", "email_verified": True},
            group_claim="groups",
        )
        assert subject == "sub-1"
        assert email == "verified@example.com"
        assert email_verified is True

    def test_skips_userinfo_when_id_token_already_satisfies_allowlist(self):
        # P2-9: Already matched group in id_token skips UserInfo even when email_verified is False.
        assert (
            oidc_needs_userinfo(
                {"sub": "u1", "email": "u@example.com", "email_verified": False, "groups": ["owners"]},
                group_claim="groups",
                allowed_identities=["group:owners"],
            )
            is False
        )
        # Already matched subject skips UserInfo.
        assert (
            oidc_needs_userinfo(
                {"sub": "u1"},
                group_claim="groups",
                allowed_identities=["sub:u1"],
            )
            is False
        )
        # Subject-only allow-list never benefits from UserInfo when sub did not match.
        assert (
            oidc_needs_userinfo(
                {"sub": "other"},
                group_claim="groups",
                allowed_identities=["sub:u1"],
            )
            is False
        )
        # Missing groups when allow-list has group: entry still calls UserInfo.
        assert (
            oidc_needs_userinfo(
                {"sub": "u1", "email": "u@example.com", "email_verified": True},
                group_claim="groups",
                allowed_identities=["group:owners"],
            )
            is True
        )
        # Missing verified email when allow-list has email entry still calls UserInfo.
        assert (
            oidc_needs_userinfo(
                {"sub": "u1", "groups": ["other"]},
                group_claim="groups",
                allowed_identities=["owner@example.com"],
            )
            is True
        )
