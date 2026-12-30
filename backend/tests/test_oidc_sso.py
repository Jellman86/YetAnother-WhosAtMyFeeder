"""Integration tests for optional generic OpenID Connect (OIDC) owner SSO."""

from __future__ import annotations

import base64
from contextlib import asynccontextmanager, closing
import hashlib
import hmac
import json
import os
import sqlite3
import time
from urllib.parse import parse_qs, urlsplit

import aiosqlite
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
import httpx
import jwt
import pytest
import pytest_asyncio

import app.config as config_module
from app.auth import AuthLevel, create_access_token, hash_password
from app.config import settings
from app.main import app
from app.services.settings_update import publish_settings
from app.services.sso_service import clear_oidc_caches
from app.services.sso_state import sso_auth_states, sso_exchange_codes


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _jwk_from_key(private_key, alg: str, kid: str) -> dict:
    algo = jwt.algorithms.get_default_algorithms()[alg]
    jwk = json.loads(algo.to_jwk(private_key.public_key()))
    jwk["kid"] = kid
    jwk["use"] = "sig"
    return jwk


@pytest.fixture(scope="module")
def oidc_keys():
    rsa_1 = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    rsa_2 = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ec_1 = ec.generate_private_key(ec.SECP256R1())
    return {
        "rsa_1": rsa_1,
        "rsa_2": rsa_2,
        "ec_1": ec_1,
        "jwk_rsa_1": _jwk_from_key(rsa_1, "RS256", "rsa-key-1"),
        "jwk_rsa_2": _jwk_from_key(rsa_2, "RS256", "rsa-key-2"),
        "jwk_ec_1": _jwk_from_key(ec_1, "ES256", "ec-key-1"),
    }


@pytest_asyncio.fixture
async def oidc_env(tmp_path, monkeypatch):
    """Provide isolated SQLite DB, config file, clean caches, and restored settings."""
    snapshot = settings.model_copy(deep=True)
    db_path = tmp_path / "oidc_test.db"
    cfg_path = tmp_path / "config.json"

    with closing(sqlite3.connect(os.environ["DB_PATH"])) as source, closing(sqlite3.connect(db_path)) as target:
        source.backup(target)
        target.execute("DELETE FROM oauth_tokens")
        target.execute("DELETE FROM password_reset_tokens")
        target.commit()

    @asynccontextmanager
    async def database():
        async with aiosqlite.connect(db_path) as db:
            yield db

    monkeypatch.setattr(config_module, "CONFIG_PATH", cfg_path)
    monkeypatch.setattr("app.services.password_reset_service.get_db", database)
    monkeypatch.setattr("app.services.smtp_service.get_db", database)

    sso_auth_states.clear()
    sso_exchange_codes.clear()
    clear_oidc_caches()

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://feeder.test") as client:
        try:
            yield client, db_path, cfg_path
        finally:
            sso_auth_states.clear()
            sso_exchange_codes.clear()
            clear_oidc_caches()
            publish_settings(settings, snapshot)


def _configure_oidc(
    *,
    allowed: list[str],
    issuer: str = "https://auth.example.test/application/o/yawamf/",
    client_id: str = "yawamf-oidc-client",
    client_secret: str | None = "oidc-super-secret",
    display_name: str = "Authentik",
    scopes: str = "openid email profile groups",
    group_claim: str = "groups",
    base_url: str | None = "https://birds.example.com",
) -> None:
    settings.auth.enabled = True
    settings.auth.initial_setup_complete = True
    settings.auth.username = "owner"
    settings.auth.password_hash = hash_password("OwnerPass123")
    settings.auth.sso_oidc_enabled = True
    settings.auth.sso_oidc_display_name = display_name
    settings.auth.sso_oidc_issuer_url = issuer
    settings.auth.sso_oidc_client_id = client_id
    settings.auth.sso_oidc_client_secret = client_secret
    settings.auth.sso_oidc_scopes = scopes
    settings.auth.sso_oidc_group_claim = group_claim
    settings.auth.sso_oidc_allowed_identities = allowed
    settings.notifications.instance_url = base_url
    settings.public_access.external_base_url = None
    settings.notifications.email.dashboard_url = None


class _FakeOidcProvider:
    """Configurable Authentik-style OIDC provider backed by real asymmetric keys."""

    def __init__(self, keys: dict, *, issuer: str = "https://auth.example.test/application/o/yawamf/"):
        self.keys = keys
        self.issuer = issuer
        self.discovery_issuer = issuer
        self.authorize_url = "https://auth.example.test/application/o/authorize/"
        self.token_url = "https://auth.example.test/application/o/token/"
        self.jwks_url = "https://auth.example.test/application/o/yawamf/jwks/"
        self.userinfo_url: str | None = "https://auth.example.test/application/o/userinfo/"
        self.auth_methods: list[str] = ["client_secret_basic", "client_secret_post"]
        self.require_post_auth = False
        self.jwks_keys = [keys["jwk_rsa_1"], keys["jwk_ec_1"]]
        self.signing_key = keys["rsa_1"]
        self.signing_alg = "RS256"
        self.signing_kid = "rsa-key-1"
        self.id_token_claims: dict = {}
        self.id_token_override: str | None = None
        self.token_status: int = 200
        self.token_error: dict | None = None
        self.userinfo_payload: dict | None = {}
        self.on_token_request = None
        self.calls: list[dict] = []

    def discovery_doc(self) -> dict:
        doc: dict = {
            "issuer": self.discovery_issuer,
            "authorization_endpoint": self.authorize_url,
            "token_endpoint": self.token_url,
            "jwks_uri": self.jwks_url,
            "token_endpoint_auth_methods_supported": self.auth_methods,
        }
        if self.userinfo_url:
            doc["userinfo_endpoint"] = self.userinfo_url
        return doc

    def install(self, monkeypatch) -> None:
        original_send = httpx.AsyncClient.send

        async def mock_send(session, request, **kwargs):
            if request.url.host == "feeder.test":
                return await original_send(session, request, **kwargs)
            url = str(request.url)
            body = parse_qs(request.content.decode("utf-8")) if request.content else {}
            self.calls.append(
                {
                    "method": request.method,
                    "url": url,
                    "headers": dict(request.headers),
                    "body": body,
                }
            )
            if url == f"{self.issuer.rstrip('/')}/.well-known/openid-configuration":
                return httpx.Response(200, json=self.discovery_doc(), request=request)
            if url == self.jwks_url:
                return httpx.Response(200, json={"keys": list(self.jwks_keys)}, request=request)
            if url == self.token_url:
                if self.on_token_request is not None:
                    self.on_token_request(request, body)
                auth_header = request.headers.get("authorization", "")
                if self.require_post_auth and auth_header.startswith("Basic "):
                    return httpx.Response(401, json={"error": "invalid_client"}, request=request)
                if self.token_status != 200:
                    return httpx.Response(
                        self.token_status, json=self.token_error or {"error": "server_error"}, request=request
                    )
                token = self.id_token_override
                if token is None:
                    now = int(time.time())
                    claims = {
                        "iss": self.issuer,
                        "sub": "authentik-user-42",
                        "aud": "yawamf-oidc-client",
                        "exp": now + 300,
                        "iat": now,
                        **self.id_token_claims,
                    }
                    token = jwt.encode(
                        claims,
                        self.signing_key,
                        algorithm=self.signing_alg,
                        headers={"kid": self.signing_kid},
                    )
                return httpx.Response(
                    200,
                    json={
                        "access_token": "oidc-ephemeral-access-token",
                        "token_type": "Bearer",
                        "id_token": token,
                    },
                    request=request,
                )
            if self.userinfo_url and url == self.userinfo_url:
                if self.userinfo_payload is None:
                    return httpx.Response(
                        200,
                        content=b"not-json-signed-userinfo",
                        headers={"content-type": "application/jwt"},
                        request=request,
                    )
                return httpx.Response(200, json=self.userinfo_payload, request=request)
            raise AssertionError(f"Unexpected outbound call: {request.method} {url}")

        monkeypatch.setattr(httpx.AsyncClient, "send", mock_send)


class TestGenericOidcFlow:
    @pytest.mark.asyncio
    async def test_oidc_off_by_default_and_status_hides_display_name_until_ready(self, oidc_env):
        client, _db_path, _cfg_path = oidc_env
        settings.auth.enabled = True
        settings.auth.password_hash = hash_password("OwnerPass123")
        settings.auth.sso_oidc_display_name = "Private Corp SSO"

        status = (await client.get("/api/auth/status")).json()
        assert "oidc" not in status["sso_providers"]
        assert status["sso_oidc_display_name"] is None
        assert (await client.get("/api/auth/sso/oidc/authorize")).status_code == 400

        # Missing base URL fails closed and hides display name.
        _configure_oidc(allowed=["owner@example.com"], display_name="Authentik", base_url=None)
        status_no_base = (await client.get("/api/auth/status")).json()
        assert status_no_base["sso_providers"] == []
        assert status_no_base["sso_oidc_display_name"] is None
        assert (await client.get("/api/auth/sso/oidc/authorize", headers={"Host": "evil.example"})).status_code == 400

    @pytest.mark.asyncio
    async def test_authentik_style_flow_with_email_sub_group_and_userinfo_supplementation(
        self, oidc_env, oidc_keys, monkeypatch
    ):
        client, db_path, _cfg_path = oidc_env
        provider = _FakeOidcProvider(oidc_keys)
        provider.install(monkeypatch)

        # 1) Verified email directly in ID token (confidential client with Basic auth)
        _configure_oidc(allowed=["owner@example.com"], display_name="Authentik")
        status = (await client.get("/api/auth/status")).json()
        assert status["sso_providers"] == ["oidc"]
        assert status["sso_oidc_display_name"] == "Authentik"

        start = await client.get("/api/auth/sso/oidc/authorize")
        assert start.status_code == 200
        start_data = start.json()
        parsed_auth = urlsplit(start_data["authorization_url"])
        auth_query = parse_qs(parsed_auth.query)
        assert parsed_auth.netloc == "auth.example.test"
        assert auth_query["redirect_uri"] == ["https://birds.example.com/api/auth/sso/oidc/callback"]
        assert auth_query["code_challenge_method"] == ["S256"]
        assert auth_query["scope"] == ["openid email profile groups"]
        nonce = auth_query["nonce"][0]
        assert len(nonce) >= 32

        provider.id_token_claims = {
            "sub": "authentik-user-42",
            "nonce": nonce,
            "email": "Owner@Example.com",
            "email_verified": True,
            "groups": ["regular-users"],
        }

        cb = await client.get(
            "/api/auth/sso/oidc/callback",
            params={"code": "oidc-code-1", "state": start_data["state"]},
            follow_redirects=False,
        )
        assert cb.status_code == 303
        assert cb.headers["location"].startswith("/#sso_code=")
        assert "eyJ" not in cb.headers["location"]
        sso_code = cb.headers["location"].split("#sso_code=", 1)[1]

        # Confidential token call sent Basic auth + PKCE verifier + fixed redirect_uri.
        token_call = [c for c in provider.calls if c["url"] == provider.token_url][-1]
        assert token_call["headers"]["authorization"].startswith("Basic ")
        assert token_call["body"]["code_verifier"][0]
        assert token_call["body"]["redirect_uri"] == ["https://birds.example.com/api/auth/sso/oidc/callback"]
        assert "client_secret" not in token_call["body"]

        # Provider tokens are never persisted.
        with sqlite3.connect(db_path) as conn:
            assert conn.execute("SELECT COUNT(*) FROM oauth_tokens").fetchone()[0] == 0

        # Exchange code produces working owner JWT and sets media cookie.
        exchanged = await client.post("/api/auth/sso/exchange", json={"code": sso_code})
        assert exchanged.status_code == 200
        owner_jwt = exchanged.json()["access_token"]
        assert "yawamf_session" in exchanged.cookies
        assert (await client.get("/api/settings", headers={"Authorization": f"Bearer {owner_jwt}"})).status_code == 200
        # Replay rejected.
        assert (await client.post("/api/auth/sso/exchange", json={"code": sso_code})).status_code == 401

        # 2) Group membership from ID token directly (no UserInfo needed when email_verified & groups present)
        _configure_oidc(allowed=["group:authentik Admins"], display_name="Authentik")
        s2 = await client.get("/api/auth/sso/oidc/authorize")
        n2 = parse_qs(urlsplit(s2.json()["authorization_url"]).query)["nonce"][0]
        provider.id_token_claims = {
            "sub": "authentik-user-99",
            "nonce": n2,
            "email": "someone@example.com",
            "email_verified": True,
            "groups": ["authentik Admins"],
        }
        c2 = await client.get(
            "/api/auth/sso/oidc/callback",
            params={"code": "oidc-code-2", "state": s2.json()["state"]},
            follow_redirects=False,
        )
        assert c2.status_code == 303
        assert c2.headers["location"].startswith("/#sso_code=")

        # 3) Group membership supplemented via UserInfo when missing from ID token
        _configure_oidc(allowed=["group:Feeder Owners"], group_claim="roles")
        s3 = await client.get("/api/auth/sso/oidc/authorize")
        n3 = parse_qs(urlsplit(s3.json()["authorization_url"]).query)["nonce"][0]
        provider.id_token_claims = {"sub": "authentik-user-77", "nonce": n3}
        provider.userinfo_payload = {
            "sub": "authentik-user-77",
            "email": "feeder@example.com",
            "email_verified": True,
            "roles": ["Feeder Owners"],
        }
        c3 = await client.get(
            "/api/auth/sso/oidc/callback",
            params={"code": "oidc-code-3", "state": s3.json()["state"]},
            follow_redirects=False,
        )
        assert c3.status_code == 303
        assert c3.headers["location"].startswith("/#sso_code=")

        # 4) Explicit subject ID match (sub:...)
        _configure_oidc(allowed=["sub:stable-sub-555"])
        s4 = await client.get("/api/auth/sso/oidc/authorize")
        n4 = parse_qs(urlsplit(s4.json()["authorization_url"]).query)["nonce"][0]
        provider.id_token_claims = {"sub": "stable-sub-555", "nonce": n4, "groups": []}
        provider.userinfo_payload = {"sub": "stable-sub-555"}
        c4 = await client.get(
            "/api/auth/sso/oidc/callback",
            params={"code": "oidc-code-4", "state": s4.json()["state"]},
            follow_redirects=False,
        )
        assert c4.status_code == 303
        assert c4.headers["location"].startswith("/#sso_code=")

    @pytest.mark.asyncio
    async def test_public_pkce_client_and_confidential_client_secret_post_fallback(
        self, oidc_env, oidc_keys, monkeypatch
    ):
        client, _db_path, _cfg_path = oidc_env
        provider = _FakeOidcProvider(oidc_keys)
        provider.signing_key = oidc_keys["ec_1"]
        provider.signing_alg = "ES256"
        provider.signing_kid = "ec-key-1"
        provider.install(monkeypatch)

        # Public PKCE-only client (e.g. Pocket ID / Kanidm): NO client_secret sent at all.
        _configure_oidc(allowed=["owner@example.com"], client_secret=None, display_name="Pocket ID")
        s1 = await client.get("/api/auth/sso/oidc/authorize")
        n1 = parse_qs(urlsplit(s1.json()["authorization_url"]).query)["nonce"][0]
        provider.id_token_claims = {
            "sub": "pocket-user-1",
            "nonce": n1,
            "email": "owner@example.com",
            "email_verified": True,
            "groups": [],
        }
        c1 = await client.get(
            "/api/auth/sso/oidc/callback",
            params={"code": "pkce-code", "state": s1.json()["state"]},
            follow_redirects=False,
        )
        assert c1.status_code == 303
        assert c1.headers["location"].startswith("/#sso_code=")
        token_call = [c for c in provider.calls if c["url"] == provider.token_url][-1]
        assert "authorization" not in token_call["headers"]
        assert "client_secret" not in token_call["body"]
        assert token_call["body"]["client_id"] == ["yawamf-oidc-client"]
        assert token_call["body"]["code_verifier"][0]

        # Confidential client configured for client_secret_post on IdP falls back cleanly after invalid_client.
        provider.require_post_auth = True
        _configure_oidc(allowed=["owner@example.com"], client_secret="post-secret", display_name="Authelia")
        s2 = await client.get("/api/auth/sso/oidc/authorize")
        n2 = parse_qs(urlsplit(s2.json()["authorization_url"]).query)["nonce"][0]
        provider.id_token_claims["nonce"] = n2
        c2 = await client.get(
            "/api/auth/sso/oidc/callback",
            params={"code": "post-code", "state": s2.json()["state"]},
            follow_redirects=False,
        )
        assert c2.status_code == 303
        assert c2.headers["location"].startswith("/#sso_code=")
        post_call = [c for c in provider.calls if c["url"] == provider.token_url][-1]
        assert "authorization" not in post_call["headers"]
        assert post_call["body"]["client_secret"] == ["post-secret"]

    @pytest.mark.asyncio
    async def test_oidc_rejects_bad_claims_alg_confusion_and_userinfo_sub_mismatch(
        self, oidc_env, oidc_keys, monkeypatch
    ):
        client, _db_path, _cfg_path = oidc_env
        provider = _FakeOidcProvider(oidc_keys)
        provider.install(monkeypatch)
        _configure_oidc(allowed=["owner@example.com"])

        async def run_flow(setup_fn) -> str:
            provider.id_token_override = None
            provider.userinfo_payload = {}
            start = await client.get("/api/auth/sso/oidc/authorize")
            nonce = parse_qs(urlsplit(start.json()["authorization_url"]).query)["nonce"][0]
            setup_fn(nonce)
            cb = await client.get(
                "/api/auth/sso/oidc/callback",
                params={"code": "c", "state": start.json()["state"]},
                follow_redirects=False,
            )
            assert cb.status_code == 303
            return cb.headers["location"]

        # 1) Wrong iss
        assert (
            await run_flow(
                lambda n: provider.id_token_claims.update(
                    {
                        "iss": "https://wrong.example.test/",
                        "nonce": n,
                        "email": "owner@example.com",
                        "email_verified": True,
                    }
                )
            )
            == "/#sso_error=provider_error"
        )

        # 2) Wrong aud
        assert (
            await run_flow(
                lambda n: provider.id_token_claims.update(
                    {
                        "iss": provider.issuer,
                        "aud": "other-client",
                        "nonce": n,
                        "email": "owner@example.com",
                        "email_verified": True,
                    }
                )
            )
            == "/#sso_error=provider_error"
        )

        # 3) Multi-aud with wrong azp
        assert (
            await run_flow(
                lambda n: provider.id_token_claims.update(
                    {
                        "iss": provider.issuer,
                        "aud": ["yawamf-oidc-client", "second-client"],
                        "azp": "second-client",
                        "nonce": n,
                        "email": "owner@example.com",
                        "email_verified": True,
                    }
                )
            )
            == "/#sso_error=provider_error"
        )

        # 4) Wrong nonce
        assert (
            await run_flow(
                lambda _n: provider.id_token_claims.update(
                    {
                        "iss": provider.issuer,
                        "aud": "yawamf-oidc-client",
                        "azp": "yawamf-oidc-client",
                        "nonce": "tampered-nonce",
                        "email": "owner@example.com",
                        "email_verified": True,
                    }
                )
            )
            == "/#sso_error=provider_error"
        )

        # 5) alg: none token
        def make_none_token(n: str) -> None:
            now = int(time.time())
            header = _b64url(json.dumps({"alg": "none", "typ": "JWT"}).encode("utf-8"))
            payload = _b64url(
                json.dumps(
                    {
                        "iss": provider.issuer,
                        "sub": "u1",
                        "aud": "yawamf-oidc-client",
                        "exp": now + 300,
                        "nonce": n,
                        "email": "owner@example.com",
                        "email_verified": True,
                    }
                ).encode("utf-8")
            )
            provider.id_token_override = f"{header}.{payload}."

        assert await run_flow(make_none_token) == "/#sso_error=provider_error"

        # 6) HS256 algorithm confusion signed with RSA public key PEM
        def make_hs256_token(n: str) -> None:
            now = int(time.time())
            pub_pem = (
                oidc_keys["rsa_1"]
                .public_key()
                .public_bytes(
                    encoding=serialization.Encoding.PEM,
                    format=serialization.PublicFormat.SubjectPublicKeyInfo,
                )
            )
            header = _b64url(json.dumps({"alg": "HS256", "kid": "rsa-key-1"}).encode("utf-8"))
            payload = _b64url(
                json.dumps(
                    {
                        "iss": provider.issuer,
                        "sub": "u1",
                        "aud": "yawamf-oidc-client",
                        "exp": now + 300,
                        "nonce": n,
                        "email": "owner@example.com",
                        "email_verified": True,
                    }
                ).encode("utf-8")
            )
            sig = _b64url(hmac.new(pub_pem, f"{header}.{payload}".encode("ascii"), hashlib.sha256).digest())
            provider.id_token_override = f"{header}.{payload}.{sig}"

        assert await run_flow(make_hs256_token) == "/#sso_error=provider_error"

        # 7) UserInfo sub != id_token sub MUST fail closed
        def make_sub_mismatch(n: str) -> None:
            provider.id_token_claims = {
                "iss": provider.issuer,
                "sub": "real-sub",
                "aud": "yawamf-oidc-client",
                "nonce": n,
            }
            provider.userinfo_payload = {
                "sub": "impersonated-sub",
                "email": "owner@example.com",
                "email_verified": True,
            }

        assert await run_flow(make_sub_mismatch) == "/#sso_error=provider_error"

        # 8) email_verified: False and email_verified: "true" rejected
        def make_unverified(n: str, verified_val) -> None:
            provider.id_token_claims = {
                "iss": provider.issuer,
                "sub": "real-sub",
                "aud": "yawamf-oidc-client",
                "nonce": n,
                "email": "owner@example.com",
                "email_verified": verified_val,
                "groups": [],
            }
            provider.userinfo_payload = {
                "sub": "real-sub",
                "email": "owner@example.com",
                "email_verified": verified_val,
            }

        assert await run_flow(lambda n: make_unverified(n, False)) == "/#sso_error=not_authorized"
        assert await run_flow(lambda n: make_unverified(n, "true")) == "/#sso_error=not_authorized"

    @pytest.mark.asyncio
    async def test_unknown_kid_triggers_one_jwks_rotation_refresh_with_cooldown(self, oidc_env, oidc_keys, monkeypatch):
        client, _db_path, _cfg_path = oidc_env
        provider = _FakeOidcProvider(oidc_keys)
        provider.jwks_keys = [oidc_keys["jwk_rsa_1"]]
        provider.install(monkeypatch)
        _configure_oidc(allowed=["owner@example.com"])

        # Prime JWKS cache with rsa-key-1
        s1 = await client.get("/api/auth/sso/oidc/authorize")
        n1 = parse_qs(urlsplit(s1.json()["authorization_url"]).query)["nonce"][0]
        provider.id_token_claims = {
            "sub": "u1",
            "nonce": n1,
            "email": "owner@example.com",
            "email_verified": True,
            "groups": [],
        }
        c1 = await client.get(
            "/api/auth/sso/oidc/callback",
            params={"code": "c1", "state": s1.json()["state"]},
            follow_redirects=False,
        )
        assert c1.headers["location"].startswith("/#sso_code=")
        assert sum(1 for c in provider.calls if c["url"] == provider.jwks_url) == 1

        # IdP rotates to rsa-key-2 -> unknown kid refreshes JWKS ONCE and succeeds!
        provider.jwks_keys = [oidc_keys["jwk_rsa_2"]]
        provider.signing_key = oidc_keys["rsa_2"]
        provider.signing_kid = "rsa-key-2"
        s2 = await client.get("/api/auth/sso/oidc/authorize")
        n2 = parse_qs(urlsplit(s2.json()["authorization_url"]).query)["nonce"][0]
        provider.id_token_claims["nonce"] = n2
        c2 = await client.get(
            "/api/auth/sso/oidc/callback",
            params={"code": "c2", "state": s2.json()["state"]},
            follow_redirects=False,
        )
        assert c2.headers["location"].startswith("/#sso_code=")
        assert sum(1 for c in provider.calls if c["url"] == provider.jwks_url) == 2

        # Repeated unknown kid immediately after forced refresh is throttled by cooldown (no 3rd JWKS fetch)
        provider.signing_kid = "unknown-kid-3"
        s3 = await client.get("/api/auth/sso/oidc/authorize")
        n3 = parse_qs(urlsplit(s3.json()["authorization_url"]).query)["nonce"][0]
        provider.id_token_claims["nonce"] = n3
        c3 = await client.get(
            "/api/auth/sso/oidc/callback",
            params={"code": "c3", "state": s3.json()["state"]},
            follow_redirects=False,
        )
        assert c3.headers["location"] == "/#sso_error=provider_error"
        assert sum(1 for c in provider.calls if c["url"] == provider.jwks_url) == 2

    @pytest.mark.asyncio
    async def test_mid_login_revocation_before_callback_and_before_exchange_fails_closed(
        self, oidc_env, oidc_keys, monkeypatch
    ):
        client, _db_path, _cfg_path = oidc_env
        provider = _FakeOidcProvider(oidc_keys)
        provider.install(monkeypatch)
        _configure_oidc(allowed=["owner@example.com", "backup@example.com"])

        # Case 1: Identity removed mid-exchange
        def revoke_mid_flight(_req, _body):
            settings.auth.sso_oidc_allowed_identities = ["backup@example.com"]
            settings.auth.session_version += 1

        provider.on_token_request = revoke_mid_flight
        s1 = await client.get("/api/auth/sso/oidc/authorize")
        n1 = parse_qs(urlsplit(s1.json()["authorization_url"]).query)["nonce"][0]
        provider.id_token_claims = {
            "sub": "u1",
            "nonce": n1,
            "email": "owner@example.com",
            "email_verified": True,
            "groups": [],
        }
        c1 = await client.get(
            "/api/auth/sso/oidc/callback",
            params={"code": "c1", "state": s1.json()["state"]},
            follow_redirects=False,
        )
        assert c1.headers["location"] == "/#sso_error=not_authorized"

        # Case 2: Callback completes, then group entry removed before /auth/sso/exchange
        provider.on_token_request = None
        _configure_oidc(allowed=["group:owners", "backup@example.com"])
        s2 = await client.get("/api/auth/sso/oidc/authorize")
        n2 = parse_qs(urlsplit(s2.json()["authorization_url"]).query)["nonce"][0]
        provider.id_token_claims = {
            "sub": "u1",
            "nonce": n2,
            "email": "someone@example.com",
            "email_verified": False,
            "groups": ["owners"],
        }
        provider.userinfo_payload = {
            "sub": "u1",
            "email": "someone@example.com",
            "email_verified": False,
        }
        c2 = await client.get(
            "/api/auth/sso/oidc/callback",
            params={"code": "c2", "state": s2.json()["state"]},
            follow_redirects=False,
        )
        assert c2.headers["location"].startswith("/#sso_code=")
        sso_code = c2.headers["location"].split("#sso_code=", 1)[1]
        settings.auth.sso_oidc_allowed_identities = ["backup@example.com"]
        assert (await client.post("/api/auth/sso/exchange", json={"code": sso_code})).status_code == 401


class TestOidcSettingsRedactionAndBackup:
    @pytest.mark.asyncio
    async def test_oidc_settings_validation_ssrf_redaction_and_revocation(self, oidc_env):
        client, _db_path, _cfg_path = oidc_env
        settings.auth.enabled = True
        settings.auth.initial_setup_complete = True
        settings.auth.username = "owner"
        settings.auth.password_hash = hash_password("OwnerPass123")
        token = create_access_token("owner", AuthLevel.OWNER)
        headers = {"Authorization": f"Bearer {token}"}

        # Missing required fields / base URL -> 422
        assert (
            await client.post("/api/settings", headers=headers, json={"auth_sso_oidc_enabled": True})
        ).status_code == 422

        # SSRF cloud metadata issuer URL rejected with 422
        for bad_issuer in (
            "http://169.254.169.254/latest/meta-data",
            "https://[fd00:ec2::254]/oidc",
            "http://metadata.google.internal",
            "https://" + "alice" + ":" + "redacted" + "@auth.example.com",
            "https://auth.example.com?foo=bar",
        ):
            resp = await client.post(
                "/api/settings",
                headers=headers,
                json={
                    "notifications_instance_url": "https://birds.example.com",
                    "auth_sso_oidc_enabled": True,
                    "auth_sso_oidc_issuer_url": bad_issuer,
                    "auth_sso_oidc_client_id": "cid",
                    "auth_sso_oidc_allowed_identities": ["owner@example.com"],
                },
            )
            assert resp.status_code == 422, f"Expected 422 for {bad_issuer}"

        # Valid confidential OIDC save succeeds and preserves trailing slash on issuer URL.
        ok = await client.post(
            "/api/settings",
            headers=headers,
            json={
                "notifications_instance_url": "https://birds.example.com",
                "auth_sso_oidc_enabled": True,
                "auth_sso_oidc_display_name": "Authentik",
                "auth_sso_oidc_issuer_url": "https://auth.example.com/application/o/yawamf/",
                "auth_sso_oidc_client_id": "oidc-client-1",
                "auth_sso_oidc_client_secret": "oidc-secret-value",
                "auth_sso_oidc_scopes": "openid email profile groups",
                "auth_sso_oidc_group_claim": "groups",
                "auth_sso_oidc_allowed_identities": ["owner@example.com", "group:authentik Admins"],
            },
        )
        assert ok.status_code == 200, ok.text

        fetched = (await client.get("/api/settings", headers=headers)).json()
        assert fetched["auth_sso_oidc_enabled"] is True
        assert fetched["auth_sso_oidc_display_name"] == "Authentik"
        assert fetched["auth_sso_oidc_issuer_url"] == "https://auth.example.com/application/o/yawamf/"
        assert fetched["auth_sso_oidc_client_secret"] == "***REDACTED***"
        assert "oidc-secret-value" not in str(fetched)

        # Partial update with placeholder preserves stored secret.
        partial = await client.post(
            "/api/settings",
            headers=headers,
            json={"auth_sso_oidc_client_secret": "***REDACTED***", "auth_sso_oidc_display_name": "Home Authentik"},
        )
        assert partial.status_code == 200
        assert settings.auth.sso_oidc_client_secret == "oidc-secret-value"

        # Changing sso_oidc_group_claim increments session_version and revokes existing session!
        revoke_resp = await client.post(
            "/api/settings",
            headers=headers,
            json={"auth_sso_oidc_group_claim": "roles"},
        )
        assert revoke_resp.status_code == 200
        assert (await client.get("/api/settings", headers=headers)).status_code == 401

        # Re-authenticate with fresh token and verify redacted backup excludes auth secrets and rejects SSRF imports.
        fresh_headers = {"Authorization": f"Bearer {create_access_token('owner', AuthLevel.OWNER)}"}
        redacted_backup = (await client.get("/api/settings/export?include_secrets=false", headers=fresh_headers)).json()
        assert "auth" not in redacted_backup["config"]
        assert "oidc-secret-value" not in json.dumps(redacted_backup)

        full_backup = (await client.get("/api/settings/export", headers=fresh_headers)).json()
        full_backup["config"]["auth"]["sso_oidc_issuer_url"] = "http://169.254.169.254/latest"
        bad_import = await client.post("/api/settings/import", headers=fresh_headers, json=full_backup)
        assert bad_import.status_code == 422

        # Backup with OIDC enabled while auth.enabled is False rejected with 422.
        full_backup["config"]["auth"]["sso_oidc_issuer_url"] = "https://auth.example.com/application/o/yawamf/"
        full_backup["config"]["auth"]["enabled"] = False
        bad_auth_import = await client.post("/api/settings/import", headers=fresh_headers, json=full_backup)
        assert bad_auth_import.status_code == 422

        # Enabling OIDC via Settings API while auth.enabled is False fails closed with 422.
        settings.auth.enabled = False
        settings.auth.sso_oidc_enabled = False
        bad_settings_save = await client.post(
            "/api/settings",
            json={
                "notifications_instance_url": "https://birds.example.com",
                "auth_enabled": False,
                "auth_sso_oidc_enabled": True,
                "auth_sso_oidc_issuer_url": "https://auth.example.com/application/o/yawamf/",
                "auth_sso_oidc_client_id": "cid",
                "auth_sso_oidc_allowed_identities": ["owner@example.com"],
            },
        )
        assert bad_settings_save.status_code == 422

    @pytest.mark.asyncio
    async def test_discovery_rejects_redirect_and_scheme_downgrade(self, oidc_env, monkeypatch):
        client, _db_path, _cfg_path = oidc_env
        _configure_oidc(allowed=["owner@example.com"])

        original_send = httpx.AsyncClient.send
        mode = {"value": "redirect"}

        async def mock_send(session, request, **kwargs):
            if request.url.host == "feeder.test":
                return await original_send(session, request, **kwargs)
            if mode["value"] == "redirect":
                return httpx.Response(
                    302,
                    headers={"Location": "http://169.254.169.254/latest/meta-data"},
                    request=request,
                )
            return httpx.Response(
                200,
                json={
                    "issuer": settings.auth.sso_oidc_issuer_url,
                    "authorization_endpoint": "https://auth.example.test/authorize",
                    "token_endpoint": "http://auth.example.test/token",
                    "jwks_uri": "https://auth.example.test/jwks",
                },
                request=request,
            )

        monkeypatch.setattr(httpx.AsyncClient, "send", mock_send)

        # Redirect refused (follow_redirects=False) -> 502 on authorize.
        assert (await client.get("/api/auth/sso/oidc/authorize")).status_code == 502

        # HTTPS issuer downgrading token_endpoint to HTTP refused -> 502 on authorize.
        clear_oidc_caches()
        mode["value"] = "downgrade"
        assert (await client.get("/api/auth/sso/oidc/authorize")).status_code == 502

    @pytest.mark.asyncio
    async def test_prefix_confusion_email_claim_cannot_bypass_sub_or_group_allowlist(
        self, oidc_env, oidc_keys, monkeypatch
    ):
        client, _db_path, _cfg_path = oidc_env
        provider = _FakeOidcProvider(oidc_keys)
        provider.install(monkeypatch)
        _configure_oidc(allowed=["sub:owner-uuid", "group:owners"])

        for forged_email in ("sub:owner-uuid", "group:owners", "\u212aate@example.com"):
            start = await client.get("/api/auth/sso/oidc/authorize")
            nonce = parse_qs(urlsplit(start.json()["authorization_url"]).query)["nonce"][0]
            provider.id_token_claims = {
                "sub": "attacker",
                "nonce": nonce,
                "email": forged_email,
                "email_verified": True,
                "groups": [],
            }
            provider.userinfo_payload = {"sub": "attacker", "email": forged_email, "email_verified": True}
            cb = await client.get(
                "/api/auth/sso/oidc/callback",
                params={"code": "c", "state": start.json()["state"]},
                follow_redirects=False,
            )
            assert cb.status_code == 303
            assert cb.headers["location"] == "/#sso_error=not_authorized"

    @pytest.mark.asyncio
    async def test_changing_issuer_clears_stored_secret_and_explicit_clear_switches_to_pkce(self, oidc_env):
        client, _db_path, _cfg_path = oidc_env
        settings.auth.enabled = True
        settings.auth.initial_setup_complete = True
        settings.auth.username = "owner"
        settings.auth.password_hash = hash_password("OwnerPass123")
        headers = {"Authorization": f"Bearer {create_access_token('owner', AuthLevel.OWNER)}"}

        # Save initial confidential OIDC setup
        ok = await client.post(
            "/api/settings",
            headers=headers,
            json={
                "notifications_instance_url": "https://birds.example.com",
                "auth_sso_oidc_enabled": True,
                "auth_sso_oidc_issuer_url": "https://idp-a.example.com",
                "auth_sso_oidc_client_id": "cid-a",
                "auth_sso_oidc_client_secret": "idp-a-secret",
                "auth_sso_oidc_allowed_identities": ["owner@example.com"],
            },
        )
        assert ok.status_code == 200
        assert settings.auth.sso_oidc_client_secret == "idp-a-secret"

        # Changing issuer URL without supplying a new secret MUST clear the old secret!
        r_change = await client.post(
            "/api/settings",
            headers=headers,
            json={
                "auth_sso_oidc_issuer_url": "https://idp-b.example.com",
                "auth_sso_oidc_client_secret": "***REDACTED***",
            },
        )
        assert r_change.status_code == 200
        assert settings.auth.sso_oidc_issuer_url == "https://idp-b.example.com"
        assert settings.auth.sso_oidc_client_secret is None

        # Re-authenticate after issuer-change revocation, save a new secret, then explicitly clear it.
        headers = {"Authorization": f"Bearer {create_access_token('owner', AuthLevel.OWNER)}"}
        r_set = await client.post(
            "/api/settings",
            headers=headers,
            json={"auth_sso_oidc_client_secret": "idp-b-secret"},
        )
        assert r_set.status_code == 200
        assert settings.auth.sso_oidc_client_secret == "idp-b-secret"

        r_clear = await client.post(
            "/api/settings",
            headers=headers,
            json={"auth_sso_oidc_clear_client_secret": True},
        )
        assert r_clear.status_code == 200
        assert settings.auth.sso_oidc_client_secret is None
        fetched = (await client.get("/api/settings", headers=headers)).json()
        assert fetched["auth_sso_oidc_client_secret"] is None

    @pytest.mark.asyncio
    async def test_incomplete_oidc_config_does_not_block_unrelated_settings_saves(self, oidc_env):
        client, _db_path, _cfg_path = oidc_env
        settings.auth.enabled = True
        settings.auth.initial_setup_complete = True
        settings.auth.username = "owner"
        settings.auth.password_hash = hash_password("OwnerPass123")
        # Simulate AUTH__SSO_OIDC_ENABLED=true without issuer/client_id/allow-list/base_url
        settings.auth.sso_oidc_enabled = True
        settings.auth.sso_oidc_issuer_url = None
        settings.auth.sso_oidc_client_id = None
        settings.auth.sso_oidc_allowed_identities = []
        settings.notifications.instance_url = None
        headers = {"Authorization": f"Bearer {create_access_token('owner', AuthLevel.OWNER)}"}

        # Saving an unrelated setting MUST succeed (200), not fail with 422.
        resp = await client.post("/api/settings", headers=headers, json={"retention_days": 30})
        assert resp.status_code == 200, resp.text
        assert settings.maintenance.retention_days == 30

        # Rotating the owner password MUST succeed (200) even while OIDC env config is incomplete.
        pw_resp = await client.post("/api/settings", headers=headers, json={"auth_password": "test-pass-2"})
        assert pw_resp.status_code == 200, pw_resp.text
        headers = {"Authorization": f"Bearer {create_access_token('owner', AuthLevel.OWNER)}"}

        # Saving notifications_instance_url alone (setup step 1) MUST succeed (200).
        base_resp = await client.post(
            "/api/settings",
            headers=headers,
            json={"notifications_instance_url": "https://birds.example.com"},
        )
        assert base_resp.status_code == 200, base_resp.text
        assert settings.notifications.instance_url == "https://birds.example.com"

        # Importing a preferences-only backup (no auth section) MUST succeed (200).
        prefs_backup = (await client.get("/api/settings/export?include_secrets=false", headers=headers)).json()
        assert "auth" not in prefs_backup["config"]
        prefs_backup["config"]["maintenance"]["retention_days"] = 45
        import_resp = await client.post("/api/settings/import", headers=headers, json=prefs_backup)
        assert import_resp.status_code == 200, import_resp.text
        assert settings.maintenance.retention_days == 45

        # Touching an OIDC field while incomplete MUST still fail closed with 422.
        oidc_edit = await client.post(
            "/api/settings",
            headers=headers,
            json={"retention_days": 45, "auth_sso_oidc_display_name": "Authentik"},
        )
        assert oidc_edit.status_code == 422

        # Runtime OIDC still fails closed.
        assert (await client.get("/api/auth/status")).json()["sso_providers"] == []
        assert (await client.get("/api/auth/sso/oidc/authorize")).status_code == 400

    @pytest.mark.asyncio
    async def test_skips_userinfo_when_id_token_group_already_matches_with_unverified_email(
        self, oidc_env, oidc_keys, monkeypatch
    ):
        client, _db_path, _cfg_path = oidc_env
        provider = _FakeOidcProvider(oidc_keys)
        provider.install(monkeypatch)
        # Authentik 2025.10+ pattern: email_verified=False, groups present in id_token,
        # and userinfo returns non-JSON (e.g. signed JWT) if called!
        _configure_oidc(allowed=["group:authentik Admins"])
        provider.userinfo_payload = None  # would fail if called

        start = await client.get("/api/auth/sso/oidc/authorize")
        nonce = parse_qs(urlsplit(start.json()["authorization_url"]).query)["nonce"][0]
        provider.id_token_claims = {
            "sub": "authentik-u1",
            "nonce": nonce,
            "email": "owner@example.com",
            "email_verified": False,
            "groups": ["authentik Admins"],
        }
        cb = await client.get(
            "/api/auth/sso/oidc/callback",
            params={"code": "c", "state": start.json()["state"]},
            follow_redirects=False,
        )
        assert cb.status_code == 303
        assert cb.headers["location"].startswith("/#sso_code=")
        assert not any(c["url"] == provider.userinfo_url for c in provider.calls)

    @pytest.mark.asyncio
    async def test_authorize_rechecks_readiness_after_discovery_and_blocks_dns_metadata_and_streaming_overflow(
        self, oidc_env, monkeypatch
    ):
        client, _db_path, _cfg_path = oidc_env
        _configure_oidc(allowed=["owner@example.com"])

        # 1) DNS resolving to metadata IP blocks request before httpx.AsyncClient.send is ever invoked.
        outbound_called = {"count": 0}
        original_send = httpx.AsyncClient.send

        async def spy_send(session, request, **kwargs):
            if request.url.host == "feeder.test":
                return await original_send(session, request, **kwargs)
            outbound_called["count"] += 1
            return httpx.Response(500, request=request)

        async def fake_getaddrinfo(_host, _port, *args, **kwargs):
            return [(2, 1, 6, "", ("169.254.169.254", 443))]

        monkeypatch.setattr(httpx.AsyncClient, "send", spy_send)
        import asyncio

        loop = asyncio.get_running_loop()
        monkeypatch.setattr(loop, "getaddrinfo", fake_getaddrinfo)
        assert (await client.get("/api/auth/sso/oidc/authorize")).status_code == 502
        assert outbound_called["count"] == 0

        # 2) Streaming response exceeding discovery byte cap is aborted and rejected.
        clear_oidc_caches()

        async def safe_getaddrinfo(_host, _port, *args, **kwargs):
            return [(2, 1, 6, "", ("93.184.216.34", 443))]

        monkeypatch.setattr(loop, "getaddrinfo", safe_getaddrinfo)

        class _HugeStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                for _ in range(10):
                    yield b"x" * (16 * 1024)  # 160 KiB > 64 KiB discovery cap

            async def aclose(self):
                pass

        async def huge_send(session, request, **kwargs):
            if request.url.host == "feeder.test":
                return await original_send(session, request, **kwargs)
            assert request.headers.get("accept-encoding") == "identity"
            return httpx.Response(200, stream=_HugeStream(), request=request)

        monkeypatch.setattr(httpx.AsyncClient, "send", huge_send)
        assert (await client.get("/api/auth/sso/oidc/authorize")).status_code == 502

        # 2b) Compressed Content-Encoding (e.g. gzip bomb ignoring Accept-Encoding: identity)
        # MUST be rejected BEFORE any body bytes are read or decompressed.
        import gzip

        for bad_encoding in ("gzip", "gzip, gzip", "deflate", "br", "identity, gzip"):
            clear_oidc_caches()
            body_read = {"started": False}
            compressed_payload = gzip.compress(b'{"issuer":"https://auth.example.test"}' + b" " * 1024)

            class _CompressedStream(httpx.AsyncByteStream):
                async def __aiter__(self):
                    body_read["started"] = True
                    yield compressed_payload

                async def aclose(self):
                    pass

            async def compressed_send(session, request, _enc=bad_encoding, **kwargs):
                if request.url.host == "feeder.test":
                    return await original_send(session, request, **kwargs)
                return httpx.Response(
                    200,
                    headers={"content-encoding": _enc, "content-type": "application/json"},
                    stream=_CompressedStream(),
                    request=request,
                )

            monkeypatch.setattr(httpx.AsyncClient, "send", compressed_send)
            assert (await client.get("/api/auth/sso/oidc/authorize")).status_code == 502
            assert body_read["started"] is False, f"Body was read for Content-Encoding: {bad_encoding}"

        # 3) Overall deadline (asyncio.wait_for) cancels a stalled slow-drip discovery response.
        clear_oidc_caches()
        monkeypatch.setattr("app.services.sso_service.OIDC_DISCOVERY_TIMEOUT_SECONDS", 0.05)

        class _SlowStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'{"issuer":'
                await asyncio.sleep(0.5)
                yield b'"https://auth.example.test"}'

            async def aclose(self):
                pass

        async def slow_send(session, request, **kwargs):
            if request.url.host == "feeder.test":
                return await original_send(session, request, **kwargs)
            return httpx.Response(200, stream=_SlowStream(), request=request)

        monkeypatch.setattr(httpx.AsyncClient, "send", slow_send)
        assert (await client.get("/api/auth/sso/oidc/authorize")).status_code == 502
        monkeypatch.setattr("app.services.sso_service.OIDC_DISCOVERY_TIMEOUT_SECONDS", 10.0)

        # 4) Disabling OIDC while discovery is in flight causes /authorize to fail closed with 400.
        clear_oidc_caches()

        async def disable_during_discovery(session, request, **kwargs):
            if request.url.host == "feeder.test":
                return await original_send(session, request, **kwargs)
            settings.auth.sso_oidc_enabled = False
            settings.auth.session_version += 1
            return httpx.Response(
                200,
                json={
                    "issuer": settings.auth.sso_oidc_issuer_url,
                    "authorization_endpoint": "https://auth.example.test/authorize",
                    "token_endpoint": "https://auth.example.test/token",
                    "jwks_uri": "https://auth.example.test/jwks",
                },
                request=request,
            )

        monkeypatch.setattr(httpx.AsyncClient, "send", disable_during_discovery)
        assert (await client.get("/api/auth/sso/oidc/authorize")).status_code == 400
        assert sso_auth_states.outstanding_keys() == []

    @pytest.mark.asyncio
    async def test_token_endpoint_failure_logs_sanitized_oauth_error_without_secret_or_description(
        self, oidc_env, oidc_keys, monkeypatch
    ):
        client, _db_path, _cfg_path = oidc_env
        provider = _FakeOidcProvider(oidc_keys)
        provider.install(monkeypatch)
        _configure_oidc(allowed=["owner@example.com"], client_secret="super-secret-value")

        warnings: list[tuple[str, dict]] = []

        def capture_warning(event: str, **kwargs):
            warnings.append((event, kwargs))

        monkeypatch.setattr("app.services.sso_service.log.warning", capture_warning)

        start = await client.get("/api/auth/sso/oidc/authorize")
        provider.token_status = 400
        provider.token_error = {
            "error": "invalid_grant",
            "error_description": "bad code with super-secret-value leaked",
        }
        cb = await client.get(
            "/api/auth/sso/oidc/callback",
            params={"code": "bad", "state": start.json()["state"]},
            follow_redirects=False,
        )
        assert cb.status_code == 303
        assert cb.headers["location"] == "/#sso_error=provider_error"
        token_logs = [kw for ev, kw in warnings if ev == "sso_oidc_token_exchange_failed"]
        assert len(token_logs) == 1
        assert token_logs[0]["status_code"] == 400
        assert token_logs[0]["oauth_error"] == "invalid_grant"
        assert "super-secret-value" not in str(warnings)
        assert "error_description" not in str(token_logs[0])
