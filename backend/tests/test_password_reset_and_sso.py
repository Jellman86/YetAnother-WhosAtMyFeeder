"""Integration tests for self-service password reset and optional Google/GitHub OAuth2 SSO."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, closing
from datetime import datetime, timedelta, timezone
import hashlib
import os
import re
import sqlite3
from urllib.parse import parse_qs, urlsplit
from unittest.mock import AsyncMock

import aiosqlite
import httpx
import pytest
import pytest_asyncio

import app.config as config_module
from app.auth import AuthLevel, create_access_token, hash_password
from app.config import Settings, settings
from app.main import app
from app.services.settings_update import publish_settings


@pytest_asyncio.fixture
async def isolated_env(tmp_path, monkeypatch):
    """Provide an isolated SQLite DB, config file, and reset settings snapshot per test."""
    snapshot = settings.model_copy(deep=True)
    db_path = tmp_path / "auth_test.db"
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

    from app.services.sso_state import sso_exchange_codes, sso_auth_states

    sso_auth_states.clear()
    sso_exchange_codes.clear()

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://feeder.test") as client:
        try:
            yield client, db_path, cfg_path, database
        finally:
            sso_auth_states.clear()
            sso_exchange_codes.clear()
            publish_settings(settings, snapshot)


@pytest.fixture
def enable_rate_limiting():
    from app.ratelimit import limiter

    if hasattr(limiter, "_storage") and hasattr(limiter._storage, "reset"):
        limiter._storage.reset()
    limiter.enabled = True
    yield
    limiter.enabled = False
    if hasattr(limiter, "_storage") and hasattr(limiter._storage, "reset"):
        limiter._storage.reset()


def _extract_reset_token(email_body: str) -> str:
    match = re.search(r"#reset_token=([A-Za-z0-9_-]+)", email_body)
    assert match, f"Expected #reset_token= in email body: {email_body}"
    return match.group(1)


class TestPasswordResetFlow:
    @pytest.mark.asyncio
    async def test_request_returns_uniform_response_for_unknown_unconfigured_and_disabled(
        self, isolated_env, monkeypatch
    ):
        client, db_path, _cfg_path, _database = isolated_env
        send_mock = AsyncMock(return_value=True)
        monkeypatch.setattr("app.services.password_reset_service.smtp_service.send_email_password", send_mock)

        # Auth disabled
        settings.auth.enabled = False
        r1 = await client.post("/api/auth/password-reset/request", json={"identifier": "admin"})
        assert r1.status_code == 200

        # Auth enabled, recovery email unset
        settings.auth.enabled = True
        settings.auth.username = "admin"
        settings.auth.password_hash = hash_password("OldPass123")
        settings.auth.recovery_email = None
        r2 = await client.post("/api/auth/password-reset/request", json={"identifier": "admin"})
        assert r2.status_code == 200

        # Auth enabled + recovery email + SMTP configured, wrong identifier
        settings.auth.recovery_email = "owner@example.com"
        settings.notifications.email.enabled = True
        settings.notifications.email.smtp_host = "smtp.example.com"
        settings.notifications.email.from_email = "feeder@example.com"
        r3 = await client.post("/api/auth/password-reset/request", json={"identifier": "nobody@example.com"})
        assert r3.status_code == 200

        # All responses are identical to prevent account/email enumeration.
        assert r1.json() == r2.json() == r3.json()
        send_mock.assert_not_awaited()
        with sqlite3.connect(db_path) as conn:
            assert conn.execute("SELECT COUNT(*) FROM password_reset_tokens").fetchone()[0] == 0

    @pytest.mark.asyncio
    async def test_request_stores_hashed_token_only_and_confirm_revokes_prior_sessions(
        self, isolated_env, monkeypatch, capsys
    ):
        client, db_path, _cfg_path, _database = isolated_env
        sent_emails: list[dict] = []

        async def fake_send(**kwargs):
            sent_emails.append(kwargs)
            return True

        monkeypatch.setattr("app.services.password_reset_service.smtp_service.send_email_password", fake_send)

        settings.auth.enabled = True
        settings.auth.initial_setup_complete = True
        settings.auth.username = "owner"
        settings.auth.password_hash = hash_password("OldPass123")
        settings.auth.recovery_email = "owner@example.com"
        settings.notifications.email.enabled = True
        settings.notifications.email.smtp_host = "smtp.example.com"
        settings.notifications.email.from_email = "feeder@example.com"
        settings.notifications.instance_url = "https://birds.example.com"

        # Status exposes capability boolean without revealing the email address.
        status_resp = await client.get("/api/auth/status")
        assert status_resp.status_code == 200
        assert status_resp.json()["password_reset_available"] is True
        assert "owner@example.com" not in status_resp.text

        # Existing owner session before password reset.
        old_login = await client.post("/api/auth/login", json={"username": "owner", "password": "OldPass123"})
        assert old_login.status_code == 200
        old_token = old_login.json()["access_token"]
        assert (await client.get("/api/settings", headers={"Authorization": f"Bearer {old_token}"})).status_code == 200

        # Request reset by recovery email (case-insensitive).
        req_resp = await client.post("/api/auth/password-reset/request", json={"identifier": "OWNER@EXAMPLE.COM"})
        assert req_resp.status_code == 200
        assert len(sent_emails) == 1
        assert sent_emails[0]["to_email"] == "owner@example.com"
        raw_token = _extract_reset_token(sent_emails[0]["plain_body"])
        assert "https://birds.example.com/#reset_token=" in sent_emails[0]["plain_body"]

        # Database stores only SHA-256 hash, never plaintext token.
        expected_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        with sqlite3.connect(db_path) as conn:
            rows = conn.execute("SELECT token_hash, username, used_at FROM password_reset_tokens").fetchall()
        assert len(rows) == 1
        assert rows[0][0] == expected_hash
        assert rows[0][0] != raw_token
        assert rows[0][1] == "owner"
        assert rows[0][2] is None

        # Weak password rejected by policy without consuming token.
        weak_resp = await client.post(
            "/api/auth/password-reset/confirm",
            json={"token": raw_token, "new_password": "short"},
        )
        assert weak_resp.status_code == 422

        # Over-72-byte password rejected by policy without consuming token.
        long_resp = await client.post(
            "/api/auth/password-reset/confirm",
            json={"token": raw_token, "new_password": "A1" + ("é" * 36)},
        )
        assert long_resp.status_code == 422

        # Confirm with valid new password succeeds.
        confirm_resp = await client.post(
            "/api/auth/password-reset/confirm",
            json={"token": raw_token, "new_password": "newpass1234"},
        )
        assert confirm_resp.status_code == 200

        # Prior owner session is revoked immediately!
        revoked_check = await client.get("/api/settings", headers={"Authorization": f"Bearer {old_token}"})
        assert revoked_check.status_code == 401

        # Old password no longer works; new password works.
        assert (
            await client.post("/api/auth/login", json={"username": "owner", "password": "OldPass123"})
        ).status_code == 401
        new_login = await client.post("/api/auth/login", json={"username": "owner", "password": "newpass1234"})
        assert new_login.status_code == 200

        # Reusing the same token fails.
        replay_resp = await client.post(
            "/api/auth/password-reset/confirm",
            json={"token": raw_token, "new_password": "AnotherPass123"},
        )
        assert replay_resp.status_code == 400

        # Audit logs emitted and never leak raw token or password.
        captured = capsys.readouterr()
        logs = captured.out + captured.err
        assert "AUTH_AUDIT" in logs
        assert raw_token not in logs
        assert "newpass1234" not in logs

    @pytest.mark.asyncio
    async def test_expired_and_invalid_and_superseded_tokens_fail(self, isolated_env, monkeypatch):
        client, db_path, _cfg_path, _database = isolated_env
        sent_tokens: list[str] = []

        async def fake_send(**kwargs):
            sent_tokens.append(_extract_reset_token(kwargs["plain_body"]))
            return True

        monkeypatch.setattr("app.services.password_reset_service.smtp_service.send_email_password", fake_send)

        settings.auth.enabled = True
        settings.auth.username = "admin"
        settings.auth.password_hash = hash_password("InitialPass1")
        settings.auth.recovery_email = "owner@example.com"
        settings.notifications.email.enabled = True
        settings.notifications.email.smtp_host = "smtp.example.com"
        settings.notifications.email.from_email = "feeder@example.com"

        # Invalid token fails.
        assert (
            await client.post(
                "/api/auth/password-reset/confirm",
                json={"token": "x" * 32, "new_password": "NewPassword123"},
            )
        ).status_code == 400

        # Issue first token then supersede with second token.
        await client.post("/api/auth/password-reset/request", json={"identifier": "admin"})
        await client.post("/api/auth/password-reset/request", json={"identifier": "admin"})
        assert len(sent_tokens) == 2
        first_token, second_token = sent_tokens

        assert (
            await client.post(
                "/api/auth/password-reset/confirm",
                json={"token": first_token, "new_password": "NewPassword123"},
            )
        ).status_code == 400

        # Expire the second token in DB and verify it is rejected.
        expired_at = (datetime.now(timezone.utc) - timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M:%S")
        with sqlite3.connect(db_path) as conn:
            conn.execute("UPDATE password_reset_tokens SET expires_at = ?", (expired_at,))
            conn.commit()

        assert (
            await client.post(
                "/api/auth/password-reset/confirm",
                json={"token": second_token, "new_password": "NewPassword123"},
            )
        ).status_code == 400

    @pytest.mark.asyncio
    async def test_concurrent_confirm_consumes_token_only_once(self, isolated_env, monkeypatch):
        client, _db_path, _cfg_path, _database = isolated_env
        tokens: list[str] = []

        async def fake_send(**kwargs):
            tokens.append(_extract_reset_token(kwargs["plain_body"]))
            return True

        monkeypatch.setattr("app.services.password_reset_service.smtp_service.send_email_password", fake_send)

        settings.auth.enabled = True
        settings.auth.username = "admin"
        settings.auth.password_hash = hash_password("InitialPass1")
        settings.auth.recovery_email = "owner@example.com"
        settings.notifications.email.enabled = True
        settings.notifications.email.smtp_host = "smtp.example.com"
        settings.notifications.email.from_email = "feeder@example.com"

        await client.post("/api/auth/password-reset/request", json={"identifier": "admin"})
        token = tokens[0]

        r1, r2 = await asyncio.gather(
            client.post("/api/auth/password-reset/confirm", json={"token": token, "new_password": "FirstReset123"}),
            client.post("/api/auth/password-reset/confirm", json={"token": token, "new_password": "SecondReset123"}),
        )
        assert sorted([r1.status_code, r2.status_code]) == [200, 400]

    @pytest.mark.asyncio
    async def test_failed_config_save_preserves_token_and_settings(self, isolated_env, monkeypatch):
        client, _db_path, _cfg_path, _database = isolated_env
        tokens: list[str] = []

        async def fake_send(**kwargs):
            tokens.append(_extract_reset_token(kwargs["plain_body"]))
            return True

        monkeypatch.setattr("app.services.password_reset_service.smtp_service.send_email_password", fake_send)

        settings.auth.enabled = True
        settings.auth.username = "admin"
        settings.auth.password_hash = hash_password("InitialPass1")
        settings.auth.recovery_email = "owner@example.com"
        settings.notifications.email.enabled = True
        settings.notifications.email.smtp_host = "smtp.example.com"
        settings.notifications.email.from_email = "feeder@example.com"

        await client.post("/api/auth/password-reset/request", json={"identifier": "admin"})
        token = tokens[0]
        old_hash = settings.auth.password_hash

        monkeypatch.setattr(Settings, "save", AsyncMock(side_effect=OSError("disk full")))
        with pytest.raises(OSError, match="disk full"):
            await client.post(
                "/api/auth/password-reset/confirm",
                json={"token": token, "new_password": "RecoveredPass123"},
            )
        assert settings.auth.password_hash == old_hash

    @pytest.mark.usefixtures("enable_rate_limiting")
    @pytest.mark.asyncio
    async def test_password_reset_endpoints_enforce_rate_limits(self, isolated_env):
        client, _db_path, _cfg_path, _database = isolated_env
        settings.auth.enabled = True
        settings.auth.username = "admin"
        settings.auth.password_hash = hash_password("InitialPass1")

        for _ in range(3):
            resp = await client.post("/api/auth/password-reset/request", json={"identifier": "admin"})
            assert resp.status_code == 200
        blocked = await client.post("/api/auth/password-reset/request", json={"identifier": "admin"})
        assert blocked.status_code == 429

        for _ in range(5):
            resp = await client.post(
                "/api/auth/password-reset/confirm",
                json={"token": "x" * 32, "new_password": "ValidPassword123"},
            )
            assert resp.status_code == 400
        blocked_confirm = await client.post(
            "/api/auth/password-reset/confirm",
            json={"token": "x" * 32, "new_password": "ValidPassword123"},
        )
        assert blocked_confirm.status_code == 429


class TestOAuthSsoFlow:
    def _configure_google(self, allowed: list[str]):
        settings.auth.enabled = True
        settings.auth.initial_setup_complete = True
        settings.auth.username = "owner"
        settings.auth.password_hash = hash_password("OwnerPass123")
        settings.auth.sso_google_enabled = True
        settings.auth.sso_google_client_id = "google-client-id"
        settings.auth.sso_google_client_secret = "google-client-secret-value"
        settings.auth.sso_google_allowed_identities = allowed

    def _configure_github(self, allowed: list[str]):
        settings.auth.enabled = True
        settings.auth.initial_setup_complete = True
        settings.auth.username = "owner"
        settings.auth.password_hash = hash_password("OwnerPass123")
        settings.auth.sso_github_enabled = True
        settings.auth.sso_github_client_id = "github-client-id"
        settings.auth.sso_github_client_secret = "github-client-secret-value"
        settings.auth.sso_github_allowed_identities = allowed

    @pytest.mark.asyncio
    async def test_sso_off_by_default_and_fails_closed_with_empty_allowlist(self, isolated_env):
        client, _db_path, _cfg_path, _database = isolated_env
        settings.auth.enabled = True
        settings.auth.password_hash = hash_password("OwnerPass123")

        status_resp = await client.get("/api/auth/status")
        assert status_resp.json()["sso_providers"] == []
        assert (await client.get("/api/auth/sso/google/authorize")).status_code == 400
        assert (await client.get("/api/auth/sso/github/authorize")).status_code == 400

        # Credentials present + enabled, but empty allow-list -> MUST fail closed.
        self._configure_google(allowed=[])
        assert (await client.get("/api/auth/status")).json()["sso_providers"] == []
        assert (await client.get("/api/auth/sso/google/authorize")).status_code == 400

    @pytest.mark.asyncio
    async def test_google_sso_full_flow_pkce_state_exchange_and_replay_rejection(self, isolated_env, monkeypatch):
        client, db_path, _cfg_path, _database = isolated_env
        self._configure_google(allowed=["owner@example.com"])
        settings.notifications.instance_url = "https://birds.example.com"

        calls: list[tuple[str, dict]] = []
        original_send = httpx.AsyncClient.send

        async def mock_send(session, request, **kwargs):
            if request.url.host == "feeder.test":
                return await original_send(session, request, **kwargs)
            body = parse_qs(request.content.decode("utf-8")) if request.content else {}
            calls.append((str(request.url), body))
            if str(request.url) == "https://oauth2.googleapis.com/token":
                return httpx.Response(200, json={"access_token": "google-ephemeral-token"}, request=request)
            if str(request.url) == "https://www.googleapis.com/oauth2/v3/userinfo":
                return httpx.Response(
                    200,
                    json={"sub": "google-sub-1", "email": "Owner@Example.com", "email_verified": True},
                    request=request,
                )
            raise AssertionError(f"Unexpected outbound call: {request.url}")

        monkeypatch.setattr(httpx.AsyncClient, "send", mock_send)

        status_resp = await client.get("/api/auth/status")
        assert status_resp.json()["sso_providers"] == ["google"]

        start = await client.get("/api/auth/sso/google/authorize")
        assert start.status_code == 200
        start_data = start.json()
        parsed_auth = urlsplit(start_data["authorization_url"])
        auth_query = parse_qs(parsed_auth.query)
        assert parsed_auth.netloc == "accounts.google.com"
        assert auth_query["code_challenge_method"] == ["S256"]
        assert auth_query["code_challenge"][0]
        assert auth_query["redirect_uri"] == ["https://birds.example.com/api/auth/sso/google/callback"]
        assert auth_query["state"] == [start_data["state"]]
        assert "yawamf_sso_nonce" in client.cookies

        # Callback verifies state + nonce, exchanges code with PKCE verifier, redirects with #sso_code= (never JWT).
        cb = await client.get(
            "/api/auth/sso/google/callback",
            params={"code": "provider-code", "state": start_data["state"]},
            follow_redirects=False,
        )
        assert cb.status_code == 303
        location = cb.headers["location"]
        assert location.startswith("/#sso_code=")
        assert "eyJ" not in location  # JWT must never appear in URL!
        sso_code = location.split("#sso_code=", 1)[1]

        # Confirm token request sent code_verifier + exact redirect_uri.
        token_call = [body for url, body in calls if url == "https://oauth2.googleapis.com/token"][0]
        assert token_call["code_verifier"][0]
        assert token_call["redirect_uri"] == ["https://birds.example.com/api/auth/sso/google/callback"]

        # Provider access token is NOT persisted to oauth_tokens table.
        with sqlite3.connect(db_path) as conn:
            assert conn.execute("SELECT COUNT(*) FROM oauth_tokens").fetchone()[0] == 0

        # Exchange code without cookie fails (CSRF protection).
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://feeder.test") as other:
            assert (await other.post("/api/auth/sso/exchange", json={"code": sso_code})).status_code == 401

        # Exchange with matching browser cookie returns owner JWT and sets media session cookie.
        exchanged = await client.post("/api/auth/sso/exchange", json={"code": sso_code})
        assert exchanged.status_code == 200
        jwt_token = exchanged.json()["access_token"]
        assert exchanged.json()["username"] == "owner"
        assert "yawamf_session" in exchanged.cookies

        # Owner JWT unlocks owner-only routes.
        assert (await client.get("/api/settings", headers={"Authorization": f"Bearer {jwt_token}"})).status_code == 200

        # Exchange code replay rejected.
        assert (await client.post("/api/auth/sso/exchange", json={"code": sso_code})).status_code == 401

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "userinfo_payload",
        [
            {"sub": "other-sub", "email": "owner@example.com", "email_verified": False},
            {"sub": "other-sub", "email": "stranger@example.com", "email_verified": True},
        ],
    )
    async def test_google_sso_rejects_unverified_or_non_allowlisted_identity(
        self, isolated_env, monkeypatch, userinfo_payload
    ):
        client, _db_path, _cfg_path, _database = isolated_env
        self._configure_google(allowed=["owner@example.com"])

        original_send = httpx.AsyncClient.send

        async def mock_send(session, request, **kwargs):
            if request.url.host == "feeder.test":
                return await original_send(session, request, **kwargs)
            if "token" in str(request.url):
                return httpx.Response(200, json={"access_token": "tok"}, request=request)
            return httpx.Response(200, json=userinfo_payload, request=request)

        monkeypatch.setattr(httpx.AsyncClient, "send", mock_send)

        start = await client.get("/api/auth/sso/google/authorize")
        cb = await client.get(
            "/api/auth/sso/google/callback",
            params={"code": "provider-code", "state": start.json()["state"]},
            follow_redirects=False,
        )
        assert cb.status_code == 303
        assert cb.headers["location"] == "/#sso_error=not_authorized"
        assert "yawamf_session" not in cb.cookies

    @pytest.mark.asyncio
    async def test_github_sso_allows_verified_email_or_numeric_id_and_rejects_unverified(
        self, isolated_env, monkeypatch
    ):
        client, _db_path, _cfg_path, _database = isolated_env
        self._configure_github(allowed=["owner@example.com", "id:777001"])

        github_state = {"user": {"id": 999, "email": "owner@example.com"}, "emails": []}
        original_send = httpx.AsyncClient.send

        async def mock_send(session, request, **kwargs):
            if request.url.host == "feeder.test":
                return await original_send(session, request, **kwargs)
            if str(request.url) == "https://github.com/login/oauth/access_token":
                return httpx.Response(200, json={"access_token": "gh-ephemeral"}, request=request)
            if str(request.url) == "https://api.github.com/user":
                return httpx.Response(200, json=github_state["user"], request=request)
            if str(request.url) == "https://api.github.com/user/emails":
                return httpx.Response(200, json=github_state["emails"], request=request)
            raise AssertionError(f"Unexpected call: {request.url}")

        monkeypatch.setattr(httpx.AsyncClient, "send", mock_send)

        # Unverified email in /user/emails (even if public profile /user.email matches!) MUST be rejected.
        github_state["emails"] = [{"email": "owner@example.com", "verified": False, "primary": True}]
        s1 = await client.get("/api/auth/sso/github/authorize")
        c1 = await client.get(
            "/api/auth/sso/github/callback",
            params={"code": "gh-code", "state": s1.json()["state"]},
            follow_redirects=False,
        )
        assert c1.status_code == 303
        assert c1.headers["location"] == "/#sso_error=not_authorized"

        # Verified email in /user/emails succeeds.
        github_state["emails"] = [{"email": "owner@example.com", "verified": True, "primary": True}]
        s2 = await client.get("/api/auth/sso/github/authorize")
        c2 = await client.get(
            "/api/auth/sso/github/callback",
            params={"code": "gh-code", "state": s2.json()["state"]},
            follow_redirects=False,
        )
        assert c2.status_code == 303
        assert c2.headers["location"].startswith("/#sso_code=")

        # Numeric GitHub user ID match succeeds even with no verified emails.
        github_state["user"] = {"id": 777001, "login": "owner-gh"}
        github_state["emails"] = []
        s3 = await client.get("/api/auth/sso/github/authorize")
        c3 = await client.get(
            "/api/auth/sso/github/callback",
            params={"code": "gh-code", "state": s3.json()["state"]},
            follow_redirects=False,
        )
        assert c3.status_code == 303
        assert c3.headers["location"].startswith("/#sso_code=")

    @pytest.mark.asyncio
    async def test_callback_state_mismatch_cross_provider_and_login_csrf_never_call_provider(
        self, isolated_env, monkeypatch
    ):
        client, _db_path, _cfg_path, _database = isolated_env
        self._configure_google(allowed=["owner@example.com"])
        self._configure_github(allowed=["owner@example.com"])

        outbound_calls: list[str] = []
        original_send = httpx.AsyncClient.send

        async def mock_send(session, request, **kwargs):
            if request.url.host == "feeder.test":
                return await original_send(session, request, **kwargs)
            outbound_calls.append(str(request.url))
            return httpx.Response(500, request=request)

        monkeypatch.setattr(httpx.AsyncClient, "send", mock_send)

        start = await client.get("/api/auth/sso/google/authorize")
        state = start.json()["state"]

        # Forged state
        r_forged = await client.get(
            "/api/auth/sso/google/callback",
            params={"code": "c", "state": "forged-state"},
            follow_redirects=False,
        )
        assert r_forged.status_code == 303
        assert r_forged.headers["location"] == "/#sso_error=invalid_state"

        # Cross-provider state (Google state sent to GitHub callback)
        r_cross = await client.get(
            "/api/auth/sso/github/callback",
            params={"code": "c", "state": state},
            follow_redirects=False,
        )
        assert r_cross.status_code == 303
        assert r_cross.headers["location"] == "/#sso_error=invalid_state"

        # Login CSRF: valid Google state sent from a different browser without yawamf_sso_nonce cookie.
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://feeder.test") as victim:
            r_csrf = await victim.get(
                "/api/auth/sso/google/callback",
                params={"code": "c", "state": state},
                follow_redirects=False,
            )
            assert r_csrf.status_code == 303
            assert r_csrf.headers["location"] == "/#sso_error=invalid_state"

        assert outbound_calls == []


class TestAuthSettingsSecretsAndBoundaries:
    @pytest.mark.asyncio
    async def test_sso_secrets_redacted_preserved_on_partial_save_and_validated(self, isolated_env):
        client, _db_path, _cfg_path, _database = isolated_env
        settings.auth.enabled = True
        settings.auth.initial_setup_complete = True
        settings.auth.username = "owner"
        settings.auth.password_hash = hash_password("OwnerPass123")
        settings.public_access.enabled = True

        # Guest cannot access or modify auth/SSO settings.
        assert (await client.get("/api/settings")).status_code == 403
        assert (
            await client.post("/api/settings", json={"auth_recovery_email": "attacker@example.com"})
        ).status_code == 403

        owner_token = create_access_token("owner", AuthLevel.OWNER)
        headers = {"Authorization": f"Bearer {owner_token}"}

        # Enabling Google SSO without allow-list / credentials fails closed with 422.
        bad = await client.post("/api/settings", headers=headers, json={"auth_sso_google_enabled": True})
        assert bad.status_code == 422

        # Save valid Google SSO + recovery email.
        ok = await client.post(
            "/api/settings",
            headers=headers,
            json={
                "auth_recovery_email": "Owner@Example.com",
                "auth_sso_google_enabled": True,
                "auth_sso_google_client_id": "g-cid-123",
                "auth_sso_google_client_secret": "g-super-secret",
                "auth_sso_google_allowed_identities": ["owner@example.com", "sub:12345"],
            },
        )
        assert ok.status_code == 200, ok.text

        # GET /api/settings redacts secret, returns normalized recovery email and identities.
        fetched = (await client.get("/api/settings", headers=headers)).json()
        assert fetched["auth_recovery_email"] == "owner@example.com"
        assert fetched["auth_sso_google_enabled"] is True
        assert fetched["auth_sso_google_client_id"] == "g-cid-123"
        assert fetched["auth_sso_google_client_secret"] == "***REDACTED***"
        assert "g-super-secret" not in str(fetched)
        assert fetched["auth_sso_google_allowed_identities"] == ["owner@example.com", "sub:12345"]

        # Partial settings update and placeholder save preserve stored client secret.
        partial = await client.post(
            "/api/settings",
            headers=headers,
            json={"auth_sso_google_client_secret": "***REDACTED***", "telemetry_enabled": False},
        )
        assert partial.status_code == 200
        assert settings.auth.sso_google_client_secret == "g-super-secret"

        # Removing an allowed identity bumps session_version and revokes current session.
        revoke_resp = await client.post(
            "/api/settings",
            headers=headers,
            json={"auth_sso_google_allowed_identities": ["owner@example.com"]},
        )
        assert revoke_resp.status_code == 200
        # With public_access enabled, revoked token falls back to guest (403 on owner route, unauthenticated in status).
        assert (await client.get("/api/settings", headers=headers)).status_code == 403
        assert (await client.get("/api/auth/status", headers=headers)).json()["is_authenticated"] is False
        settings.public_access.enabled = False
        assert (await client.get("/api/settings", headers=headers)).status_code == 401
