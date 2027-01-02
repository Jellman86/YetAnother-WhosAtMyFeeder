"""Authentication endpoints for YA-WAMF."""

import asyncio
from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, field_validator, model_validator
from typing import Literal, Optional
from datetime import datetime
from urllib.parse import urlsplit
import structlog
import secrets
import os
import re

from app.auth import (
    verify_password,
    create_access_token,
    hash_password,
    AuthContext,
    AuthLevel,
    verify_token,
    require_owner,
    get_auth_context,
    validate_password_policy,
    set_session_cookie,
    clear_session_cookie,
)
from app.config import Settings, settings
from app.services import avatar_service
from app.services.password_reset_service import (
    confirm_password_reset,
    dispatch_password_reset_request,
    is_password_reset_available,
    resolve_configured_public_base_url,
)
from app.services.settings_update import commit_settings_change
from app.services.sso_policy import (
    DEFAULT_OIDC_GROUP_CLAIM,
    DEFAULT_OIDC_SCOPES,
    SsoProvider,
    available_sso_providers,
    generate_pkce_pair,
    is_identity_in_provider_allowlist,
    is_sso_provider_ready,
    match_github_identity_entry,
    match_google_identity_entry,
    match_oidc_identity_entry,
    resolve_oidc_display_name,
)
from app.services.sso_service import (
    SsoProviderError,
    build_authorization_url,
    build_oidc_authorization_url,
    discover_oidc_provider,
    exchange_code_and_fetch_identity,
)
from app.services.sso_state import (
    SSO_EXCHANGE_COOKIE,
    SSO_EXCHANGE_TTL_SECONDS,
    SSO_NONCE_COOKIE,
    SSO_STATE_TTL_SECONDS,
    sso_auth_states,
    sso_exchange_codes,
)
from app.services.stream_tickets import STREAM_TICKET_TTL_SECONDS, stream_tickets
from app.models import MessageResponse, OAuthAuthorizeResponse
from app.utils.enrichment import get_effective_enrichment_settings, is_ebird_active
from app.ratelimit import (
    login_rate_limit,
    password_reset_confirm_rate_limit,
    password_reset_request_rate_limit,
)
from slowapi.util import get_remote_address

router = APIRouter()
log = structlog.get_logger()
_initial_setup_lock = asyncio.Lock()


class LoginRequest(BaseModel):
    """Login credentials."""

    username: str = Field(..., min_length=1, max_length=50)
    password: str = Field(..., min_length=1, max_length=128)

    @field_validator("username")
    @classmethod
    def validate_username(cls, v: str) -> str:
        """Validate username contains only safe characters."""
        # Allow alphanumeric, underscore, hyphen, period
        if not re.match(r"^[a-zA-Z0-9_.-]+$", v):
            raise ValueError("Username must contain only letters, numbers, underscore, hyphen, and period")
        return v.strip()


class LoginResponse(BaseModel):
    """Login response with access token."""

    access_token: str
    token_type: str = "bearer"
    username: str
    expires_in_hours: int


class StreamTicketResponse(BaseModel):
    """A single-use credential that opens the live stream once, briefly."""

    ticket: str
    expires_in_seconds: int


class AuthStatusResponse(BaseModel):
    """Current authentication status."""

    auth_required: bool
    public_access_enabled: bool
    public_access_rate_limit_per_minute: int = Field(default=30, ge=1, le=100)
    public_access_show_ai_conversation: bool = False
    public_access_allow_clip_downloads: bool = False
    public_access_show_audio: bool = True
    public_access_show_snapshots: bool = True
    public_access_show_clips: bool = True
    # Whether visitors may browse confirmed Garden animals beside bird detections.
    garden_animals_enabled: bool = False
    is_authenticated: bool
    birdnet_enabled: bool = False
    llm_enabled: bool = False
    llm_ready: bool = False
    ebird_enabled: bool = False
    ebird_default_radius_km: int = 25
    inaturalist_enabled: bool = False
    enrichment_mode: str = "per_enrichment"
    enrichment_single_provider: str = "wikipedia"
    enrichment_summary_source: str = "wikipedia"
    enrichment_sightings_source: str = "disabled"
    enrichment_seasonality_source: str = "disabled"
    enrichment_rarity_source: str = "disabled"
    enrichment_links_sources: list[str] = ["wikipedia", "inaturalist"]
    display_common_names: bool = True
    scientific_name_primary: bool = False
    # A guest never reads /api/settings, so a display choice that is meant to
    # apply to every device has to travel on the public status payload.
    accessibility_high_contrast: bool = False
    accessibility_dyslexia_font: bool = False
    accessibility_reduced_motion: bool = False
    accessibility_live_announcements: bool = True
    appearance_explorer_view: str = "cards"
    location_weather_unit_system: str = "metric"
    location_temperature_unit: str = "celsius"
    date_format: str = "locale"
    time_format: str = "locale"
    username: Optional[str] = None
    # The owner's profile picture version (changes when it is replaced), or None without one.
    avatar_version: Optional[int] = None
    needs_initial_setup: bool = False
    https_warning: bool = False  # True if auth enabled over HTTP
    password_reset_available: bool = False
    sso_providers: list[Literal["google", "github", "oidc"]] = Field(default_factory=list)
    sso_oidc_display_name: Optional[str] = None


class PasswordResetRequest(BaseModel):
    """Unauthenticated request for a self-service owner password reset link."""

    identifier: str = Field(..., min_length=1, max_length=254)


class PasswordResetConfirmRequest(BaseModel):
    """Complete a password reset using a single-use recovery token."""

    token: str = Field(..., min_length=16, max_length=256)
    new_password: str = Field(
        ...,
        min_length=8,
        max_length=128,
        description="New passwords must use 72 UTF-8 bytes or fewer",
    )

    @field_validator("token", mode="before")
    @classmethod
    def sanitize_token_surrogates(cls, value: object) -> object:
        # Lone UTF-16 surrogates from raw JSON escapes would otherwise raise a
        # UnicodeEncodeError when FastAPI serialises validation errors (500).
        # Replacing surrogates with U+FFFD keeps the value valid UTF-8 and can
        # never match an ASCII token_urlsafe digest, so confirm returns 400.
        if isinstance(value, str) and any(0xD800 <= ord(ch) <= 0xDFFF for ch in value):
            return value.encode("utf-8", errors="replace").decode("utf-8")
        return value

    @field_validator("new_password")
    @classmethod
    def validate_new_password(cls, value: str) -> str:
        return validate_password_policy(value)


class SsoExchangeRequest(BaseModel):
    """Exchange a single-use SSO callback code for an owner session."""

    code: str = Field(..., min_length=16, max_length=256)


class InitialPasswordRequest(BaseModel):
    """Initial password setup request."""

    username: str = Field(..., min_length=1, max_length=50)
    password: Optional[str] = Field(
        None,
        min_length=8,
        max_length=128,
        description="New passwords must use 72 UTF-8 bytes or fewer",
    )
    enable_auth: bool = True

    @field_validator("username")
    @classmethod
    def validate_username(cls, v: str) -> str:
        """Validate username contains only safe characters."""
        if not re.match(r"^[a-zA-Z0-9_.-]+$", v):
            raise ValueError("Username must contain only letters, numbers, underscore, hyphen, and period")
        return v.strip()

    @field_validator("password")
    @classmethod
    def validate_password(cls, v: Optional[str]) -> Optional[str]:
        """Validate password strength."""
        if v is None:
            return v
        return validate_password_policy(v)

    @model_validator(mode="after")
    def require_password_when_enabling_auth(self) -> "InitialPasswordRequest":
        if self.enable_auth and not self.password:
            raise ValueError("Password is required when enabling authentication")
        return self


class InitialSetupResponse(BaseModel):
    """Initial setup result, including the owner session created atomically with a password."""

    message: str
    access_token: Optional[str] = None
    token_type: Optional[str] = None
    username: Optional[str] = None
    expires_in_hours: Optional[int] = None


@router.post("/auth/login", response_model=LoginResponse)
@login_rate_limit()
async def login(request: Request, login_data: LoginRequest, response: Response):
    """Authenticate user and return JWT token.

    Rate limited to 5 attempts per minute, 20 per hour per IP.

    Returns:
        JWT access token for authenticated requests

    Raises:
        HTTPException: If credentials invalid or auth not configured
    """
    if not settings.auth.enabled:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Authentication is not enabled")

    if not settings.auth.password_hash:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Authentication not configured - please complete initial setup",
        )

    # Verify username
    if login_data.username != settings.auth.username:
        log.warning(
            "AUTH_AUDIT: Login failed - invalid username",
            username=login_data.username,
            event_type="login_failure",
            reason="invalid_username",
        )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

    # Verify password
    if not verify_password(login_data.password, settings.auth.password_hash):
        log.warning(
            "AUTH_AUDIT: Login failed - invalid password",
            username=login_data.username,
            event_type="login_failure",
            reason="invalid_password",
        )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

    # Create token
    token = create_access_token(login_data.username, AuthLevel.OWNER)

    log.info("AUTH_AUDIT: Login successful", username=login_data.username, event_type="login_success")
    set_session_cookie(response, token, request)

    return LoginResponse(
        access_token=token, username=login_data.username, expires_in_hours=settings.auth.session_expiry_hours
    )


@router.post("/auth/session-cookie", response_model=MessageResponse)
async def create_session_cookie(request: Request, response: Response, auth: AuthContext = Depends(get_auth_context)):
    """Attach the caller's existing session to the browser as the media cookie.

    Browsers that signed in before the cookie existed still hold a bearer token;
    the app calls this once on load so their images keep working without a new
    login. Only a Bearer session qualifies: the cookie is not accepted here, so
    a media-scoped cookie can never widen its own reach.
    """
    auth_header = request.headers.get("Authorization", "")
    if not auth.is_owner or not auth_header.startswith("Bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="A signed-in session is required")
    set_session_cookie(response, auth_header[7:], request)
    return MessageResponse(message="Session cookie set")


@router.post("/auth/stream-ticket", response_model=StreamTicketResponse)
async def create_stream_ticket(request: Request, auth: AuthContext = Depends(get_auth_context)):
    """Exchange a signed-in session for a single-use ticket that opens the live stream.

    ``EventSource`` cannot send a header, and the session token must never ride in
    a URL that nginx may log. The ticket carries the session's own expiry so the
    stream still ends when the session would have. Guests do not need one: with
    public access on, the bare stream URL already opens as a guest.
    """
    if not auth.is_owner:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Stream tickets are issued to signed-in sessions"
        )

    session_exp = None
    session_version = settings.auth.session_version
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        try:
            token_data = verify_token(auth_header[7:])
            session_exp = token_data.exp
            session_version = token_data.session_version
        except HTTPException:
            # Credentials can change after the dependency granted owner access.
            # An old login must not become a fresh ticket without an expiry.
            if settings.auth.enabled:
                raise

    ticket = stream_tickets.issue(auth.auth_level, auth.username, session_exp, session_version=session_version)
    return StreamTicketResponse(ticket=ticket, expires_in_seconds=STREAM_TICKET_TTL_SECONDS)


@router.get("/auth/status", response_model=AuthStatusResponse)
async def get_auth_status(request: Request):
    """Get current authentication status and public access settings.

    Used by frontend to determine if login is required.
    """
    auth_level: Optional[str] = None
    username: Optional[str] = None

    token = None
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:]

    if token:
        try:
            token_data = verify_token(token)
            auth_level = token_data.auth_level
            username = token_data.username
        except HTTPException:
            pass

    if not auth_level:
        legacy_key = settings.api_key
        if legacy_key:
            header_key = request.headers.get("X-API-Key")
            query_key = request.query_params.get("api_key")
            api_key = header_key or query_key
            if api_key and secrets.compare_digest(api_key.encode("utf-8"), legacy_key.encode("utf-8")):
                auth_level = AuthLevel.OWNER
                username = "legacy_api_key"

    needs_setup = not settings.auth.initial_setup_complete and settings.auth.password_hash is None

    # Optional proxy header debug logging (rate-limited)
    if os.getenv("DEBUG_PROXY_HEADERS", "").lower() == "true":
        now = datetime.now()
        last_logged = getattr(request.app.state, "_last_proxy_debug_detail", None)
        if not last_logged or (now - last_logged).total_seconds() > 60:
            request.app.state._last_proxy_debug_detail = now
            log.info(
                "Proxy header debug",
                scheme=request.url.scheme,
                x_forwarded_proto=request.headers.get("x-forwarded-proto"),
                x_forwarded_for=request.headers.get("x-forwarded-for"),
                x_forwarded_host=request.headers.get("x-forwarded-host"),
                cf_visitor=request.headers.get("cf-visitor"),
                host=request.headers.get("host"),
                client=request.client.host if request.client else None,
                trusted_proxy_hosts=settings.system.trusted_proxy_hosts,
            )

    # Check if using HTTP with auth enabled (security warning)
    https_warning = settings.auth.enabled and request.url.scheme != "https"
    if https_warning:
        now = datetime.now()
        last_logged = getattr(request.app.state, "_last_https_warning_detail", None)
        if not last_logged or (now - last_logged).total_seconds() > 60:
            request.app.state._last_https_warning_detail = now
            log.warning(
                "Auth over HTTP detected",
                scheme=request.url.scheme,
                x_forwarded_proto=request.headers.get("x-forwarded-proto"),
                x_forwarded_for=request.headers.get("x-forwarded-for"),
                x_forwarded_host=request.headers.get("x-forwarded-host"),
                host=request.headers.get("host"),
                client=request.client.host if request.client else None,
                trusted_proxy_hosts=settings.system.trusted_proxy_hosts,
            )

    effective_enrichment = get_effective_enrichment_settings()
    ebird_active = is_ebird_active()
    password_reset_ready = await is_password_reset_available()
    sso_ready_providers = available_sso_providers(settings.auth) if resolve_configured_public_base_url() else []
    sso_oidc_label = resolve_oidc_display_name(settings.auth) if "oidc" in sso_ready_providers else None

    return AuthStatusResponse(
        auth_required=settings.auth.enabled,
        public_access_enabled=settings.public_access.enabled,
        public_access_rate_limit_per_minute=settings.public_access.rate_limit_per_minute,
        public_access_show_ai_conversation=settings.public_access.show_ai_conversation,
        public_access_allow_clip_downloads=settings.public_access.allow_clip_downloads,
        public_access_show_audio=settings.public_access.show_audio,
        public_access_show_snapshots=settings.public_access.show_snapshots,
        public_access_show_clips=settings.public_access.show_clips,
        garden_animals_enabled=settings.system.beta_garden_animals,
        is_authenticated=auth_level == AuthLevel.OWNER,
        birdnet_enabled=settings.frigate.birdnet_enabled,
        llm_enabled=settings.llm.enabled,
        llm_ready=settings.llm.enabled and bool(settings.llm.api_key),
        ebird_enabled=ebird_active,
        ebird_default_radius_km=settings.ebird.default_radius_km,
        inaturalist_enabled=settings.inaturalist.enabled,
        enrichment_mode=effective_enrichment["mode"],
        enrichment_single_provider=effective_enrichment["single_provider"],
        enrichment_summary_source=effective_enrichment["summary_source"],
        enrichment_sightings_source=effective_enrichment["sightings_source"],
        enrichment_seasonality_source=effective_enrichment["seasonality_source"],
        enrichment_rarity_source=effective_enrichment["rarity_source"],
        enrichment_links_sources=effective_enrichment["links_sources"],
        display_common_names=settings.classification.display_common_names,
        scientific_name_primary=settings.classification.scientific_name_primary,
        accessibility_high_contrast=settings.accessibility.high_contrast,
        accessibility_dyslexia_font=settings.accessibility.dyslexia_font,
        accessibility_reduced_motion=settings.accessibility.reduced_motion,
        accessibility_live_announcements=settings.accessibility.live_announcements,
        appearance_explorer_view=settings.appearance.explorer_view,
        location_weather_unit_system=settings.location.weather_unit_system,
        location_temperature_unit=settings.location.temperature_unit,
        date_format=settings.date_format,
        time_format=settings.time_format,
        username=username if auth_level == AuthLevel.OWNER else None,
        avatar_version=avatar_service.avatar_version() if auth_level == AuthLevel.OWNER else None,
        needs_initial_setup=needs_setup,
        https_warning=https_warning,
        password_reset_available=password_reset_ready,
        sso_providers=sso_ready_providers,
        sso_oidc_display_name=sso_oidc_label,
    )


class AvatarResponse(BaseModel):
    avatar_version: Optional[int] = None


@router.get(
    "/auth/avatar",
    response_class=Response,
    responses={200: {"content": {"image/jpeg": {}}}, 404: {"description": "No profile picture"}},
)
async def get_avatar(_auth: AuthContext = Depends(require_owner)) -> Response:
    """The owner's profile picture, a 256 px square JPEG."""
    content = await avatar_service.read_avatar()
    if content is None:
        raise HTTPException(status_code=404, detail="No profile picture")
    return Response(content=content, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=0"})


@router.put("/auth/avatar", response_model=AvatarResponse)
async def put_avatar(image: UploadFile = File(...), _auth: AuthContext = Depends(require_owner)) -> AvatarResponse:
    """Replace the owner's profile picture. The upload is re-encoded; nothing of the original is kept."""
    data = await image.read(avatar_service.AVATAR_MAX_UPLOAD_BYTES + 1)
    try:
        version = await avatar_service.save_avatar(data)
    except avatar_service.AvatarError as exc:
        status_code = 413 if str(exc) in {"too_large", "too_many_pixels"} else 400
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    log.info("Profile picture replaced")
    return AvatarResponse(avatar_version=version)


@router.delete("/auth/avatar", response_model=AvatarResponse)
async def remove_avatar(_auth: AuthContext = Depends(require_owner)) -> AvatarResponse:
    """Remove the owner's profile picture; the account shows its initial again."""
    await avatar_service.delete_avatar()
    log.info("Profile picture removed")
    return AvatarResponse(avatar_version=None)


def _require_untouched_first_run(current: Settings) -> None:
    if current.auth.initial_setup_complete:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Initial setup already completed. Use Settings to change authentication.",
        )
    if current.auth.password_hash:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Password already configured. Use Settings to change password.",
        )


@router.post("/auth/initial-setup", response_model=InitialSetupResponse)
async def set_initial_password(
    request_obj: Request, request: InitialPasswordRequest, response: Response
) -> InitialSetupResponse:
    """Set initial password for first-run setup.

    Can only be called before initial setup is complete and while no password is
    set. This prevents unauthorized password changes or auth-disabled takeover.

    Args:
        request: Initial password setup request

    Returns:
        Success message

    Raises:
        HTTPException: If setup already completed or invalid request
    """
    async with _initial_setup_lock:
        # This unauthenticated endpoint exists only for the untouched first-run
        # state. Re-check inside the lock so two concurrent requests cannot both
        # claim the installation.
        _require_untouched_first_run(settings)
        password_hash = hash_password(request.password) if request.enable_auth and request.password else None

        def claim_installation(candidate: Settings) -> None:
            # A settings save may have published since the check above; refuse on the
            # candidate the writer will actually persist.
            _require_untouched_first_run(candidate)
            if password_hash:
                candidate.auth.username = request.username
                candidate.auth.password_hash = password_hash
                candidate.auth.enabled = True
            else:
                candidate.auth.enabled = False
            candidate.auth.initial_setup_complete = True

        await commit_settings_change(claim_installation)

    log.info(
        "AUTH_AUDIT: Initial setup completed",
        auth_enabled=settings.auth.enabled,
        username=request.username if request.enable_auth else None,
        event_type="initial_setup",
    )

    if not settings.auth.enabled:
        return InitialSetupResponse(message="Setup completed successfully")

    token = create_access_token(settings.auth.username, AuthLevel.OWNER)
    set_session_cookie(response, token, request_obj)
    return InitialSetupResponse(
        message="Setup completed successfully",
        access_token=token,
        token_type="bearer",
        username=settings.auth.username,
        expires_in_hours=settings.auth.session_expiry_hours,
    )


@router.post("/auth/logout", response_model=MessageResponse)
async def logout(response: Response, _auth: AuthContext = Depends(require_owner)) -> MessageResponse:
    """Logout endpoint (clears media session cookie; client deletes bearer token).

    Does not delete persisted email or iNaturalist integration OAuth tokens.
    """
    clear_session_cookie(response)
    return MessageResponse(message="Logged out successfully. Please clear your token.")


PASSWORD_RESET_UNIFORM_RESPONSE = (
    "If that account has a recovery email configured, a password reset link has been sent."
)
SSO_COOKIE_PATH = "/api/auth/sso"


@router.post("/auth/password-reset/request", response_model=MessageResponse)
@password_reset_request_rate_limit()
async def password_reset_request(request: Request, body: PasswordResetRequest) -> MessageResponse:
    """Request a self-service password reset email.

    Always responds uniformly and immediately so callers cannot determine
    whether an account or recovery email exists or whether SMTP delivery is
    configured.
    """
    dispatch_password_reset_request(
        body.identifier,
        client_ip=get_remote_address(request),
    )
    return MessageResponse(message=PASSWORD_RESET_UNIFORM_RESPONSE)


@router.post("/auth/password-reset/confirm", response_model=MessageResponse)
@password_reset_confirm_rate_limit()
async def password_reset_confirm(
    request: Request, body: PasswordResetConfirmRequest, response: Response
) -> MessageResponse:
    """Confirm a password reset token, update the owner password, and revoke existing sessions."""
    completed = await confirm_password_reset(
        body.token,
        body.new_password,
        client_ip=get_remote_address(request),
    )
    if not completed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Reset link is invalid or has expired. Request a new one.",
        )
    clear_session_cookie(response)
    return MessageResponse(message="Password updated. Sign in with your new password.")


def _sso_client_credentials(provider: SsoProvider) -> tuple[str, str, list[str]]:
    if provider == "google":
        return (
            (settings.auth.sso_google_client_id or "").strip(),
            (settings.auth.sso_google_client_secret or "").strip(),
            list(settings.auth.sso_google_allowed_identities or []),
        )
    if provider == "github":
        return (
            (settings.auth.sso_github_client_id or "").strip(),
            (settings.auth.sso_github_client_secret or "").strip(),
            list(settings.auth.sso_github_allowed_identities or []),
        )
    return (
        (settings.auth.sso_oidc_client_id or "").strip(),
        (settings.auth.sso_oidc_client_secret or "").strip(),
        list(settings.auth.sso_oidc_allowed_identities or []),
    )


def _configured_public_base_path() -> str:
    base_url = resolve_configured_public_base_url()
    if not base_url:
        return ""
    raw_path = urlsplit(base_url).path
    if "\\" in raw_path:
        return ""
    segments = [segment for segment in raw_path.split("/") if segment]
    return f"/{'/'.join(segments)}" if segments else ""


def _sso_return_path() -> str:
    prefix = _configured_public_base_path()
    return f"{prefix}/" if prefix else "/"


def _sso_cookie_path() -> str:
    prefix = _configured_public_base_path()
    return f"{prefix}{SSO_COOKIE_PATH}" if prefix else SSO_COOKIE_PATH


def _sso_error_redirect(slug: str) -> RedirectResponse:
    cookie_path = _sso_cookie_path()
    redirect = RedirectResponse(
        url=f"{_sso_return_path()}#sso_error={slug}",
        status_code=status.HTTP_303_SEE_OTHER,
        headers={"Cache-Control": "no-store"},
    )
    redirect.delete_cookie(SSO_NONCE_COOKIE, path=cookie_path)
    redirect.delete_cookie(SSO_EXCHANGE_COOKIE, path=cookie_path)
    return redirect


@router.get("/auth/sso/{provider}/authorize", response_model=OAuthAuthorizeResponse)
@login_rate_limit()
async def sso_authorize(provider: SsoProvider, request: Request, response: Response) -> OAuthAuthorizeResponse:
    """Start an opt-in Google, GitHub, or OpenID Connect owner sign-in flow with CSRF state and PKCE."""
    base_url = resolve_configured_public_base_url()
    if not base_url or not is_sso_provider_ready(settings.auth, provider):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Single sign-in is not enabled for this provider.",
        )

    client_id, _client_secret, _allowed = _sso_client_credentials(provider)
    redirect_uri = f"{base_url}/api/auth/sso/{provider}/callback"
    version_before_discovery = settings.auth.session_version
    oidc_metadata = None
    oidc_scopes = DEFAULT_OIDC_SCOPES
    if provider == "oidc":
        issuer_url = (settings.auth.sso_oidc_issuer_url or "").strip()
        oidc_scopes = (settings.auth.sso_oidc_scopes or "").strip() or DEFAULT_OIDC_SCOPES
        try:
            oidc_metadata = await discover_oidc_provider(issuer_url)
        except SsoProviderError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Could not reach the OpenID Connect provider.",
            ) from exc

        fresh_base_url = resolve_configured_public_base_url()
        fresh_client_id, _fresh_secret, _fresh_allowed = _sso_client_credentials("oidc")
        fresh_issuer = (settings.auth.sso_oidc_issuer_url or "").strip()
        fresh_scopes = (settings.auth.sso_oidc_scopes or "").strip() or DEFAULT_OIDC_SCOPES
        if (
            not fresh_base_url
            or fresh_base_url != base_url
            or not is_sso_provider_ready(settings.auth, "oidc")
            or settings.auth.session_version != version_before_discovery
            or fresh_issuer != issuer_url
            or fresh_client_id != client_id
            or fresh_scopes != oidc_scopes
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Single sign-in is not enabled for this provider.",
            )

    code_verifier, code_challenge = generate_pkce_pair()
    issued = sso_auth_states.issue(
        provider,
        code_verifier=code_verifier,
        redirect_uri=redirect_uri,
        session_version=version_before_discovery,
    )
    if provider == "oidc":
        assert oidc_metadata is not None and issued.oidc_nonce is not None
        authorization_url = build_oidc_authorization_url(
            oidc_metadata,
            client_id=client_id,
            redirect_uri=redirect_uri,
            state=issued.state,
            code_challenge=code_challenge,
            nonce=issued.oidc_nonce,
            scopes=oidc_scopes,
        )
    else:
        authorization_url = build_authorization_url(
            provider,
            client_id=client_id,
            redirect_uri=redirect_uri,
            state=issued.state,
            code_challenge=code_challenge,
        )
    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(
        SSO_NONCE_COOKIE,
        issued.browser_nonce,
        max_age=SSO_STATE_TTL_SECONDS,
        path=_sso_cookie_path(),
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
    )
    log.info("AUTH_AUDIT: SSO authorization initiated", event_type="sso_authorize", provider=provider)
    return OAuthAuthorizeResponse(authorization_url=authorization_url, state=issued.state)


@router.get("/auth/sso/{provider}/callback", response_class=RedirectResponse, status_code=303)
@login_rate_limit()
async def sso_callback(
    provider: SsoProvider,
    request: Request,
    code: Optional[str] = Query(default=None),
    state: Optional[str] = Query(default=None),
    error: Optional[str] = Query(default=None),
) -> RedirectResponse:
    """Handle Google, GitHub, or OpenID Connect callback, enforce verified owner allow-list, and issue exchange code."""
    browser_nonce = request.cookies.get(SSO_NONCE_COOKIE)
    client_ip = get_remote_address(request)

    if not resolve_configured_public_base_url() or not is_sso_provider_ready(settings.auth, provider):
        log.warning(
            "AUTH_AUDIT: SSO login rejected",
            event_type="sso_login_failure",
            provider=provider,
            reason="provider_disabled",
            client_ip=client_ip,
        )
        return _sso_error_redirect("disabled")

    if error:
        sso_auth_states.consume(provider, state, browser_nonce)
        log.info(
            "AUTH_AUDIT: SSO login cancelled",
            event_type="sso_login_cancelled",
            provider=provider,
            client_ip=client_ip,
        )
        return _sso_error_redirect("cancelled")

    pending = sso_auth_states.consume(provider, state, browser_nonce)
    if pending is None or not code or (provider == "oidc" and not pending.oidc_nonce):
        log.warning(
            "AUTH_AUDIT: SSO login rejected",
            event_type="sso_login_failure",
            provider=provider,
            reason="invalid_state",
            client_ip=client_ip,
        )
        return _sso_error_redirect("invalid_state")

    version_before_exchange = settings.auth.session_version
    if pending.session_version != version_before_exchange:
        log.warning(
            "AUTH_AUDIT: SSO login rejected",
            event_type="sso_login_failure",
            provider=provider,
            reason="session_version_changed",
            client_ip=client_ip,
        )
        return _sso_error_redirect("not_authorized")

    client_id, client_secret, _allowed_snapshot = _sso_client_credentials(provider)
    oidc_issuer_url = (settings.auth.sso_oidc_issuer_url or "").strip() if provider == "oidc" else None
    oidc_group_claim = (
        ((settings.auth.sso_oidc_group_claim or "").strip() or DEFAULT_OIDC_GROUP_CLAIM)
        if provider == "oidc"
        else DEFAULT_OIDC_GROUP_CLAIM
    )
    try:
        identity = await exchange_code_and_fetch_identity(
            provider,
            code=code,
            code_verifier=pending.code_verifier,
            redirect_uri=pending.redirect_uri,
            client_id=client_id,
            client_secret=client_secret,
            oidc_issuer_url=oidc_issuer_url,
            oidc_nonce=pending.oidc_nonce,
            oidc_group_claim=oidc_group_claim,
            oidc_allowed_identities=_allowed_snapshot if provider == "oidc" else None,
        )
    except SsoProviderError:
        log.warning(
            "AUTH_AUDIT: SSO login rejected",
            event_type="sso_login_failure",
            provider=provider,
            reason="provider_error",
            client_ip=client_ip,
        )
        return _sso_error_redirect("provider_error")

    # Re-check provider readiness, session_version, and allow-list AFTER the outbound provider
    # exchange so disabling SSO or removing an identity mid-login always fails closed.
    if not resolve_configured_public_base_url() or not is_sso_provider_ready(settings.auth, provider):
        log.warning(
            "AUTH_AUDIT: SSO login rejected",
            event_type="sso_login_failure",
            provider=provider,
            reason="provider_disabled_mid_login",
            client_ip=client_ip,
        )
        return _sso_error_redirect("disabled")

    if settings.auth.session_version != version_before_exchange:
        log.warning(
            "AUTH_AUDIT: SSO login rejected",
            event_type="sso_login_failure",
            provider=provider,
            reason="session_version_changed_mid_login",
            client_ip=client_ip,
        )
        return _sso_error_redirect("not_authorized")

    _fresh_client_id, _fresh_client_secret, allowed_identities = _sso_client_credentials(provider)
    if provider == "oidc":
        fresh_issuer = (settings.auth.sso_oidc_issuer_url or "").strip()
        fresh_group_claim = (settings.auth.sso_oidc_group_claim or "").strip() or DEFAULT_OIDC_GROUP_CLAIM
        if fresh_issuer != oidc_issuer_url or _fresh_client_id != client_id or fresh_group_claim != oidc_group_claim:
            log.warning(
                "AUTH_AUDIT: SSO login rejected",
                event_type="sso_login_failure",
                provider=provider,
                reason="oidc_config_changed_mid_login",
                client_ip=client_ip,
            )
            return _sso_error_redirect("not_authorized")
    if provider == "google":
        matched, reason, matched_entry = match_google_identity_entry(
            allowed_identities,
            subject=identity.subject,
            email=identity.email,
            email_verified=identity.email_verified,
        )
    elif provider == "github":
        matched, reason, matched_entry = match_github_identity_entry(
            allowed_identities,
            user_id=identity.user_id,
            verified_emails=identity.verified_emails,
        )
    else:
        matched, reason, matched_entry = match_oidc_identity_entry(
            allowed_identities,
            subject=identity.subject,
            email=identity.email,
            email_verified=identity.email_verified,
            groups=identity.groups,
        )

    if not matched or not matched_entry:
        log.warning(
            "AUTH_AUDIT: SSO login rejected",
            event_type="sso_login_failure",
            provider=provider,
            reason=reason,
            client_ip=client_ip,
        )
        return _sso_error_redirect("not_authorized")

    issued_exchange = sso_exchange_codes.issue(
        username=settings.auth.username,
        provider=provider,
        session_version=version_before_exchange,
        matched_identity=matched_entry,
    )
    redirect = RedirectResponse(
        url=f"{_sso_return_path()}#sso_code={issued_exchange.code}",
        status_code=status.HTTP_303_SEE_OTHER,
        headers={"Cache-Control": "no-store"},
    )
    cookie_path = _sso_cookie_path()
    redirect.delete_cookie(SSO_NONCE_COOKIE, path=cookie_path)
    redirect.set_cookie(
        SSO_EXCHANGE_COOKIE,
        issued_exchange.browser_nonce,
        max_age=SSO_EXCHANGE_TTL_SECONDS,
        path=cookie_path,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
    )
    log.info(
        "AUTH_AUDIT: SSO identity verified",
        event_type="sso_identity_verified",
        provider=provider,
        match_reason=reason,
        client_ip=client_ip,
    )
    return redirect


@router.post("/auth/sso/exchange", response_model=LoginResponse)
@login_rate_limit()
async def sso_exchange(request: Request, body: SsoExchangeRequest, response: Response) -> LoginResponse:
    """Redeem a single-use browser-bound SSO code for an owner JWT and session cookie."""
    response.delete_cookie(SSO_EXCHANGE_COOKIE, path=_sso_cookie_path())
    response.headers["Cache-Control"] = "no-store"

    if not settings.auth.enabled or not settings.auth.password_hash or not resolve_configured_public_base_url():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired sign-in code",
        )

    exchange_nonce = request.cookies.get(SSO_EXCHANGE_COOKIE)
    grant = sso_exchange_codes.redeem(
        body.code.strip(),
        exchange_nonce,
        current_session_version=settings.auth.session_version,
    )
    if grant is None or not is_identity_in_provider_allowlist(settings.auth, grant.provider, grant.matched_identity):
        log.warning(
            "AUTH_AUDIT: Login failed - invalid SSO exchange code",
            event_type="login_failure",
            auth_method="sso",
            reason="invalid_exchange_code",
            client_ip=get_remote_address(request),
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired sign-in code",
        )

    token = create_access_token(grant.username, AuthLevel.OWNER)
    set_session_cookie(response, token, request)
    log.info(
        "AUTH_AUDIT: Login successful",
        username=grant.username,
        event_type="login_success",
        auth_method="sso",
        provider=grant.provider,
    )
    return LoginResponse(
        access_token=token,
        username=grant.username,
        expires_in_hours=settings.auth.session_expiry_hours,
    )
