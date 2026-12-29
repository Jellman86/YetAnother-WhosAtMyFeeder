import httpx
import structlog
import base64
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal, Optional
import tempfile
import cv2
import numpy as np
from app.config import settings

from app.database import get_db
from app.repositories.ai_usage_repository import AIUsageRepository
from app.utils.tasks import create_background_task

log = structlog.get_logger()


AIConnectionFailureStage = Literal["configuration", "provider", "vision", "multi_frame", "response"]


@dataclass(frozen=True)
class AIConnectionTestResult:
    ok: bool
    message: str
    http_status_hint: int
    failure_stage: AIConnectionFailureStage | None = None
    retryable: bool = False
    retry_after_seconds: int | None = None


class AIAnalysisError(str):
    """String-compatible provider failure that API routes must not persist as analysis content."""

    http_status_hint: int
    retryable: bool
    retry_after_seconds: int | None

    def __new__(
        cls,
        message: str,
        *,
        http_status_hint: int = 502,
        retryable: bool = False,
        retry_after_seconds: int | None = None,
    ) -> "AIAnalysisError":
        value = super().__new__(cls, message)
        value.http_status_hint = http_status_hint
        value.retryable = retryable
        value.retry_after_seconds = retry_after_seconds
        return value


class AIService:
    """Service to interact with LLMs for behavioral analysis."""

    async def _record_usage(self, provider: str, model: str, feature: str, input_tokens: int, output_tokens: int):
        """Record usage to database asynchronously via background task."""

        async def _save():
            try:
                async with get_db() as db:
                    repo = AIUsageRepository(db)
                    await repo.record_usage(provider, model, feature, input_tokens, output_tokens)
            except Exception as e:
                log.error("Failed to record AI usage in background", error=str(e))

        create_background_task(_save(), name=f"ai_usage_log:{provider}")

    def _render_prompt(self, template: str, context: dict) -> str:
        class _SafeDict(dict):
            def __missing__(self, key: str) -> str:
                return f"{{{key}}}"

        return template.format_map(_SafeDict(context))

    # Five repeated 1280x720 JPEGs mirror the default production frame count, dimensions, media
    # type, and approximate payload size. The deterministic frame is generated lazily so a large
    # binary fixture does not have to live in source control.
    TEST_PROBE_FRAME_COUNT = 5
    TEST_PROBE_FRAME_WIDTH = 1280
    TEST_PROBE_FRAME_HEIGHT = 720
    TEST_PROBE_JPEG_QUALITY = 90

    @staticmethod
    @lru_cache(maxsize=1)
    def _test_probe_frame_b64() -> str:
        """Build one deterministic, production-sized JPEG with a realistic compressed size."""
        rng = np.random.default_rng(42)
        frame = rng.integers(
            0,
            256,
            size=(AIService.TEST_PROBE_FRAME_HEIGHT, AIService.TEST_PROBE_FRAME_WIDTH, 3),
            dtype=np.uint8,
        )
        encoded_ok, encoded = cv2.imencode(
            ".jpg",
            frame,
            [cv2.IMWRITE_JPEG_QUALITY, AIService.TEST_PROBE_JPEG_QUALITY],
        )
        if not encoded_ok:
            raise RuntimeError("Could not create the AI diagnostic frame.")
        return base64.b64encode(encoded.tobytes()).decode("ascii")

    @staticmethod
    def _describe_http_error(status: int | None, model: str, detail: str) -> str:
        """Actionable, human-readable message for a provider HTTP error, shared by the connection
        test and a real analysis so both explain the same cause (rate limit, bad key, missing model)."""
        detail = (detail or "").strip()
        if status == 429:
            return (
                f"'{model}' is rate-limited by the provider. Free models share tight limits, so wait "
                "a minute and retry, choose a less busy model, or add your own provider API key."
            )
        if status == 503:
            return (
                f"No provider is currently available for '{model}'. This is usually temporary; "
                "retry shortly or choose another vision model."
            )
        if status in (408, 502, 504):
            return (
                f"The provider could not complete a request for '{model}'. Retry shortly; if it "
                "continues, choose another vision model."
            )
        if status in (401, 403):
            return "The AI API key was rejected. Check the key and that it can access this model."
        if status == 402:
            return "The AI account has insufficient credit for this model."
        if status == 404:
            return f"Model '{model}' was not found for this provider."
        suffix = f": {detail[:200]}" if detail else "."
        return f"AI provider error ({status or 'network'}){suffix}"

    @staticmethod
    def _failure_stage_for_http_error(status: int | None, detail: str) -> AIConnectionFailureStage:
        normalized = detail.lower()
        if any(marker in normalized for marker in ("too many images", "image count", "max_images", "max images")):
            return "multi_frame"
        if any(
            marker in normalized
            for marker in (
                "invalid_image",
                "image_too_large",
                "image_too_small",
                "unsupported_image",
                "image input",
                "vision",
            )
        ):
            return "vision"
        if status in (400, 413, 415, 422):
            return "vision"
        return "provider"

    @staticmethod
    def _retry_after_seconds(response: httpx.Response | None) -> int | None:
        if response is None:
            return None
        value = response.headers.get("Retry-After")
        if not value:
            return None
        try:
            seconds = int(value)
        except ValueError:
            return None
        return seconds if seconds > 0 else None

    @staticmethod
    def _redact_secret(message: str, secret: str | None) -> str:
        if not secret:
            return message
        return message.replace(secret, "***REDACTED***")

    @staticmethod
    def _response_text(value: object) -> str | AIAnalysisError:
        if isinstance(value, str) and value.strip():
            return value
        return AIAnalysisError("AI returned an empty or invalid response. Try again.", retryable=True)

    def _provider_failure(self, provider: str, error: Exception) -> AIAnalysisError:
        response = error.response if isinstance(error, httpx.HTTPStatusError) else None
        status = response.status_code if response is not None else None
        log.error("ai_provider_request_failed", provider=provider, status=status, error_type=type(error).__name__)
        if status is not None:
            hint = status if status in (429, 503) else (400 if status < 500 else 502)
            return AIAnalysisError(
                self._describe_http_error(status, settings.llm.model, ""),
                http_status_hint=hint,
                retryable=status in (408, 429, 500, 502, 503, 504),
                retry_after_seconds=self._retry_after_seconds(response),
            )
        message = (
            "The AI provider request failed. Try again."
            if isinstance(error, httpx.RequestError)
            else "AI analysis failed because the provider returned an invalid response. Try again."
        )
        return AIAnalysisError(message, retryable=True)

    async def test_connection(self, provider: str, model: str, api_key: str) -> AIConnectionTestResult:
        """Test LLM connectivity with a bounded multi-frame vision prompt.

        The generated 1280x720 JPEG matches the default five-image production request shape without
        depending on a live camera or detection event.
        """
        if not provider or not model or not api_key:
            return AIConnectionTestResult(
                ok=False,
                message="AI provider, model, or API key is missing.",
                http_status_hint=400,
                failure_stage="configuration",
            )

        prompt = "Reply with the single word OK."
        image_b64 = self._test_probe_frame_b64()
        provider = provider.lower()

        try:
            if provider == "gemini":
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
                payload = {
                    "contents": [
                        {
                            "parts": [
                                {"text": prompt},
                                *[
                                    {"inline_data": {"mime_type": "image/jpeg", "data": image_b64}}
                                    for _ in range(self.TEST_PROBE_FRAME_COUNT)
                                ],
                            ]
                        }
                    ],
                    "generationConfig": {"temperature": 0.1, "maxOutputTokens": 16},
                }
                async with httpx.AsyncClient(timeout=15.0) as client:
                    resp = await client.post(url, headers={"x-goog-api-key": api_key}, json=payload)
                    resp.raise_for_status()
                    candidates = resp.json().get("candidates", [])
                    if candidates:
                        content = candidates[0].get("content", {})
                        parts = content.get("parts", [])
                        if parts and parts[0].get("text"):
                            return AIConnectionTestResult(True, "AI test succeeded.", 200)
                return AIConnectionTestResult(False, "AI returned an empty response.", 502, "response", True)

            if provider == "openai":
                url = "https://api.openai.com/v1/chat/completions"
                headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
                vision_content = [
                    {"type": "text", "text": prompt},
                    *[
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}}
                        for _ in range(self.TEST_PROBE_FRAME_COUNT)
                    ],
                ]
                payload = {"model": model, "messages": [{"role": "user", "content": vision_content}], "max_tokens": 16}
                async with httpx.AsyncClient(timeout=15.0) as client:
                    resp = await client.post(url, headers=headers, json=payload)
                    resp.raise_for_status()
                    choices = resp.json().get("choices", [])
                    if choices:
                        content = choices[0].get("message", {}).get("content")
                        if content:
                            return AIConnectionTestResult(True, "AI test succeeded.", 200)
                return AIConnectionTestResult(False, "AI returned an empty response.", 502, "response", True)

            if provider == "claude":
                url = "https://api.anthropic.com/v1/messages"
                headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01", "Content-Type": "application/json"}
                payload = {
                    "model": model,
                    "max_tokens": 16,
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                *[
                                    {
                                        "type": "image",
                                        "source": {
                                            "type": "base64",
                                            "media_type": "image/jpeg",
                                            "data": image_b64,
                                        },
                                    }
                                    for _ in range(self.TEST_PROBE_FRAME_COUNT)
                                ],
                                {"type": "text", "text": prompt},
                            ],
                        }
                    ],
                }
                async with httpx.AsyncClient(timeout=15.0) as client:
                    resp = await client.post(url, headers=headers, json=payload)
                    resp.raise_for_status()
                    content = resp.json().get("content", [])
                    if content and content[0].get("text"):
                        return AIConnectionTestResult(True, "AI test succeeded.", 200)
                return AIConnectionTestResult(False, "AI returned an empty response.", 502, "response", True)

            if provider == "openrouter":
                url = "https://openrouter.ai/api/v1/chat/completions"
                headers = {
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder",
                    "X-Title": "YA-WAMF",
                }
                vision_content = [
                    {"type": "text", "text": prompt},
                    *[
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}}
                        for _ in range(self.TEST_PROBE_FRAME_COUNT)
                    ],
                ]
                payload = {"model": model, "messages": [{"role": "user", "content": vision_content}], "max_tokens": 16}
                async with httpx.AsyncClient(timeout=15.0) as client:
                    resp = await client.post(url, headers=headers, json=payload)
                    resp.raise_for_status()
                    choices = resp.json().get("choices", [])
                    if choices:
                        content = choices[0].get("message", {}).get("content")
                        if content:
                            return AIConnectionTestResult(True, "AI test succeeded.", 200)
                return AIConnectionTestResult(False, "AI returned an empty response.", 502, "response", True)

            return AIConnectionTestResult(False, "Unsupported AI provider.", 400, "configuration")
        except httpx.HTTPStatusError as e:
            detail = e.response.text if e.response is not None else str(e)
            status = e.response.status_code if e.response is not None else 502
            failure_stage = self._failure_stage_for_http_error(status, detail)
            log.error(
                "ai_connection_test_failed",
                provider=provider,
                status=status,
                error_type=type(e).__name__,
                failure_stage=failure_stage,
            )
            message = self._describe_http_error(status, model, "")
            if status in (400, 413, 415, 422):
                message = (
                    "The model could not accept the diagnostic images. Choose a vision model "
                    "that supports multiple images, or check the provider's image limits."
                )
            elif message.startswith("AI provider error"):
                message += " Check the provider and model settings, then try again."
            hint = status if status in (429, 503) else (400 if 400 <= status < 500 else 502)
            return AIConnectionTestResult(
                ok=False,
                message=message,
                http_status_hint=hint,
                failure_stage=failure_stage,
                retryable=status in (408, 429, 500, 502, 503, 504),
                retry_after_seconds=self._retry_after_seconds(e.response),
            )
        except Exception as e:
            log.error(
                "ai_connection_test_failed",
                provider=provider,
                status=None,
                error_type=type(e).__name__,
                failure_stage="provider",
            )
            return AIConnectionTestResult(
                ok=False,
                message=(
                    "The AI provider could not be reached. Check the connection and try again."
                    if isinstance(e, httpx.RequestError)
                    else "The AI provider returned an invalid response. Try again or choose another model."
                ),
                http_status_hint=502,
                failure_stage="provider",
                retryable=True,
            )

    async def analyze_detection(
        self,
        species: str,
        image_data: Optional[bytes],
        metadata: dict,
        image_list: Optional[list[bytes]] = None,
        language: Optional[str] = None,
        mime_type: str = "image/jpeg",
    ) -> Optional[str]:
        """Send image(s) and metadata to LLM for analysis."""
        if not settings.llm.enabled or not settings.llm.api_key:
            return AIAnalysisError("AI Analysis is disabled or API key is missing.", http_status_hint=400)

        images = [(img, mime_type) for img in (image_list or []) if img]
        if not images and image_data:
            images = [(image_data, mime_type)]
        if not images:
            return AIAnalysisError("No image data available for AI analysis.", http_status_hint=400)

        prompt = self._build_prompt(species, metadata, language)
        if settings.llm.provider == "gemini":
            return await self._analyze_gemini_prompt(prompt, images, feature="analysis")
        elif settings.llm.provider == "openai":
            return await self._analyze_openai_prompt(prompt, images, feature="analysis")
        elif settings.llm.provider == "claude":
            return await self._analyze_claude_prompt(prompt, images, feature="analysis")
        elif settings.llm.provider == "openrouter":
            return await self._analyze_openrouter_prompt(prompt, images, feature="analysis")

        return AIAnalysisError("Unsupported AI provider.", http_status_hint=400)

    async def analyze_chart(
        self, image_data: bytes, metadata: dict, language: Optional[str] = None, mime_type: str = "image/png"
    ) -> Optional[str]:
        """Analyze a leaderboard chart image for trends."""
        if not settings.llm.enabled or not settings.llm.api_key:
            return AIAnalysisError("AI Analysis is disabled or API key is missing.", http_status_hint=400)
        if not image_data:
            return AIAnalysisError("No image data available for AI analysis.", http_status_hint=400)

        prompt = self._build_chart_prompt(metadata, language)
        images = [(image_data, mime_type)]

        if settings.llm.provider == "gemini":
            return await self._analyze_gemini_prompt(prompt, images, feature="chart")
        elif settings.llm.provider == "openai":
            return await self._analyze_openai_prompt(prompt, images, feature="chart")
        elif settings.llm.provider == "claude":
            return await self._analyze_claude_prompt(prompt, images, feature="chart")
        elif settings.llm.provider == "openrouter":
            return await self._analyze_openrouter_prompt(prompt, images, feature="chart")

        return AIAnalysisError("Unsupported AI provider.", http_status_hint=400)

    async def analyze_images(
        self,
        prompt: str,
        images: list[tuple[bytes, str]],
        feature: str = "analysis",
    ) -> Optional[str] | AIAnalysisError:
        """Send a custom prompt and one or more (bytes, mime_type) images to the configured vision LLM."""
        if not settings.llm.enabled or not settings.llm.api_key:
            return AIAnalysisError("AI Analysis is disabled or API key is missing.", http_status_hint=400)
        valid_images = [(img, mime) for img, mime in images if img]
        if not valid_images:
            return AIAnalysisError("No image data available for AI analysis.", http_status_hint=400)

        if settings.llm.provider == "gemini":
            return await self._analyze_gemini_prompt(prompt, valid_images, feature=feature)
        if settings.llm.provider == "openai":
            return await self._analyze_openai_prompt(prompt, valid_images, feature=feature)
        if settings.llm.provider == "claude":
            return await self._analyze_claude_prompt(prompt, valid_images, feature=feature)
        if settings.llm.provider == "openrouter":
            return await self._analyze_openrouter_prompt(prompt, valid_images, feature=feature)
        return AIAnalysisError("Unsupported AI provider.", http_status_hint=400)

    async def chat_detection(self, prompt: str) -> Optional[str]:
        """Send a text-only prompt for follow-up conversation."""
        if not settings.llm.enabled or not settings.llm.api_key:
            return AIAnalysisError("AI Analysis is disabled or API key is missing.", http_status_hint=400)

        if settings.llm.provider == "gemini":
            return await self._generate_gemini_text(prompt, feature="chat")
        elif settings.llm.provider == "openai":
            return await self._generate_openai_text(prompt, feature="chat")
        elif settings.llm.provider == "claude":
            return await self._generate_claude_text(prompt, feature="chat")
        elif settings.llm.provider == "openrouter":
            return await self._generate_openrouter_text(prompt, feature="chat")

        return AIAnalysisError("Unsupported AI provider.", http_status_hint=400)

    async def _analyze_gemini_prompt(
        self, prompt: str, images: list[tuple[bytes, str]], feature: str = "analysis"
    ) -> Optional[str]:
        """Analyze using Google Gemini API."""
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.llm.model}:generateContent"

        parts = [{"text": prompt}]
        for image_data, mime_type in images:
            image_base64 = base64.b64encode(image_data).decode("utf-8")
            parts.append({"inline_data": {"mime_type": mime_type, "data": image_base64}})

        payload = {
            "contents": [{"parts": parts}],
            "generationConfig": {
                "temperature": 0.4,
                "topK": 32,
                "topP": 1,
                "maxOutputTokens": 1024,
            },
        }

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(url, headers={"x-goog-api-key": settings.llm.api_key}, json=payload)
                resp.raise_for_status()

                data = resp.json()
                # Extract text from response
                candidates = data.get("candidates", [])
                if candidates:
                    # Log usage
                    usage = data.get("usageMetadata", {})
                    if usage:
                        await self._record_usage(
                            provider="gemini",
                            model=settings.llm.model,
                            feature=feature,
                            input_tokens=usage.get("promptTokenCount", 0),
                            output_tokens=usage.get("candidatesTokenCount", 0),
                        )

                    content = candidates[0].get("content", {})
                    parts = content.get("parts", [])
                    if parts:
                        return self._response_text(parts[0].get("text"))

                log.warning("ai_provider_empty_response", provider="gemini")
                return self._response_text(None)
        except Exception as error:
            return self._provider_failure("gemini", error)

    async def _generate_gemini_text(self, prompt: str, feature: str = "chat") -> Optional[str]:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.llm.model}:generateContent"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.4,
                "topK": 32,
                "topP": 1,
                "maxOutputTokens": 1024,
            },
        }
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(url, headers={"x-goog-api-key": settings.llm.api_key}, json=payload)
                resp.raise_for_status()
                data = resp.json()
                candidates = data.get("candidates", [])
                if candidates:
                    # Log usage
                    usage = data.get("usageMetadata", {})
                    if usage:
                        await self._record_usage(
                            provider="gemini",
                            model=settings.llm.model,
                            feature=feature,
                            input_tokens=usage.get("promptTokenCount", 0),
                            output_tokens=usage.get("candidatesTokenCount", 0),
                        )

                    content = candidates[0].get("content", {})
                    parts = content.get("parts", [])
                    if parts:
                        return self._response_text(parts[0].get("text"))
                log.warning("ai_provider_empty_response", provider="gemini")
                return self._response_text(None)
        except Exception as error:
            return self._provider_failure("gemini", error)

    async def _analyze_openai_prompt(
        self, prompt: str, images: list[tuple[bytes, str]], feature: str = "analysis"
    ) -> Optional[str]:
        """Analyze using OpenAI API (GPT-4o)."""
        url = "https://api.openai.com/v1/chat/completions"

        content = [{"type": "text", "text": prompt}]
        for image_data, mime_type in images:
            image_base64 = base64.b64encode(image_data).decode("utf-8")
            content.append({"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{image_base64}"}})

        headers = {"Authorization": f"Bearer {settings.llm.api_key}", "Content-Type": "application/json"}

        payload = {"model": settings.llm.model, "messages": [{"role": "user", "content": content}], "max_tokens": 500}

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()

                # Log usage
                usage = data.get("usage", {})
                if usage:
                    await self._record_usage(
                        provider="openai",
                        model=settings.llm.model,
                        feature=feature,
                        input_tokens=usage.get("prompt_tokens", 0),
                        output_tokens=usage.get("completion_tokens", 0),
                    )

                choices = data.get("choices", [])
                if choices:
                    return self._response_text(choices[0].get("message", {}).get("content"))

                return self._response_text(None)
        except Exception as error:
            return self._provider_failure("openai", error)

    async def _generate_openai_text(self, prompt: str, feature: str = "chat") -> Optional[str]:
        url = "https://api.openai.com/v1/chat/completions"
        headers = {"Authorization": f"Bearer {settings.llm.api_key}", "Content-Type": "application/json"}
        payload = {"model": settings.llm.model, "messages": [{"role": "user", "content": prompt}], "max_tokens": 500}
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()

                # Log usage
                usage = data.get("usage", {})
                if usage:
                    await self._record_usage(
                        provider="openai",
                        model=settings.llm.model,
                        feature=feature,
                        input_tokens=usage.get("prompt_tokens", 0),
                        output_tokens=usage.get("completion_tokens", 0),
                    )

                choices = data.get("choices", [])
                if choices:
                    return self._response_text(choices[0].get("message", {}).get("content"))
                return self._response_text(None)
        except Exception as error:
            return self._provider_failure("openai", error)

    async def _analyze_claude_prompt(
        self, prompt: str, images: list[tuple[bytes, str]], feature: str = "analysis"
    ) -> Optional[str]:
        """Analyze using Anthropic Claude API."""
        url = "https://api.anthropic.com/v1/messages"

        content = []
        for image_data, mime_type in images:
            image_base64 = base64.b64encode(image_data).decode("utf-8")
            content.append(
                {"type": "image", "source": {"type": "base64", "media_type": mime_type, "data": image_base64}}
            )
        content.append({"type": "text", "text": prompt})

        headers = {
            "x-api-key": settings.llm.api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }

        payload = {"model": settings.llm.model, "max_tokens": 1024, "messages": [{"role": "user", "content": content}]}

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()

                # Log usage
                usage = data.get("usage", {})
                if usage:
                    await self._record_usage(
                        provider="claude",
                        model=settings.llm.model,
                        feature=feature,
                        input_tokens=usage.get("input_tokens", 0),
                        output_tokens=usage.get("output_tokens", 0),
                    )

                content = data.get("content", [])
                if content and len(content) > 0:
                    return self._response_text(content[0].get("text"))

                return self._response_text(None)
        except Exception as error:
            return self._provider_failure("claude", error)

    async def _generate_claude_text(self, prompt: str, feature: str = "chat") -> Optional[str]:
        url = "https://api.anthropic.com/v1/messages"
        headers = {
            "x-api-key": settings.llm.api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        payload = {
            "model": settings.llm.model,
            "max_tokens": 1024,
            "messages": [{"role": "user", "content": [{"type": "text", "text": prompt}]}],
        }
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()

                # Log usage
                usage = data.get("usage", {})
                if usage:
                    await self._record_usage(
                        provider="claude",
                        model=settings.llm.model,
                        feature=feature,
                        input_tokens=usage.get("input_tokens", 0),
                        output_tokens=usage.get("output_tokens", 0),
                    )

                content = data.get("content", [])
                if content and len(content) > 0:
                    return self._response_text(content[0].get("text"))
                return self._response_text(None)
        except Exception as error:
            return self._provider_failure("claude", error)

    async def _analyze_openrouter_prompt(
        self, prompt: str, images: list[tuple[bytes, str]], feature: str = "analysis"
    ) -> Optional[str]:
        """Analyze using OpenRouter (OpenAI-compatible API with vision support)."""
        url = "https://openrouter.ai/api/v1/chat/completions"

        content = [{"type": "text", "text": prompt}]
        for image_data, mime_type in images:
            image_base64 = base64.b64encode(image_data).decode("utf-8")
            content.append({"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{image_base64}"}})

        headers = {
            "Authorization": f"Bearer {settings.llm.api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder",
            "X-Title": "YA-WAMF",
        }

        payload = {
            "model": settings.llm.model,
            "messages": [{"role": "user", "content": content}],
            "max_tokens": 500,
        }

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()

                usage = data.get("usage", {})
                if usage:
                    await self._record_usage(
                        provider="openrouter",
                        model=settings.llm.model,
                        feature=feature,
                        input_tokens=usage.get("prompt_tokens", 0),
                        output_tokens=usage.get("completion_tokens", 0),
                    )

                choices = data.get("choices", [])
                if choices:
                    return self._response_text(choices[0].get("message", {}).get("content"))

                return self._response_text(None)
        except Exception as error:
            return self._provider_failure("openrouter", error)

    async def _generate_openrouter_text(self, prompt: str, feature: str = "chat") -> Optional[str]:
        """Generate text using OpenRouter (OpenAI-compatible API)."""
        url = "https://openrouter.ai/api/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {settings.llm.api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder",
            "X-Title": "YA-WAMF",
        }
        payload = {
            "model": settings.llm.model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 500,
        }
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()

                usage = data.get("usage", {})
                if usage:
                    await self._record_usage(
                        provider="openrouter",
                        model=settings.llm.model,
                        feature=feature,
                        input_tokens=usage.get("prompt_tokens", 0),
                        output_tokens=usage.get("completion_tokens", 0),
                    )

                choices = data.get("choices", [])
                if choices:
                    return self._response_text(choices[0].get("message", {}).get("content"))
                return self._response_text(None)
        except Exception as error:
            return self._provider_failure("openrouter", error)

    def _build_prompt(self, species: str, metadata: dict, language: Optional[str] = None) -> str:
        """Construct the prompt for the LLM."""
        temp = metadata.get("temperature")
        condition = metadata.get("weather_condition")
        time = metadata.get("time")
        frame_count = metadata.get("frame_count")
        frame_source = metadata.get("frame_source")
        frame_note = (
            f"I am showing you {frame_count} sequential frames sampled around the middle of a full-visit clip."
            if frame_count and frame_source == "recording"
            else (
                f"I am showing you {frame_count} sequential frames sampled around the middle of a short event clip."
                if frame_count
                else "I am showing you a snapshot of a bird detected at my feeder."
            )
        )

        if temp is not None:
            temp_unit = metadata.get("temp_unit", "celsius")
            if temp_unit == "fahrenheit":
                display_temp = round(temp * 9 / 5 + 32, 1)
                weather_str = f"The weather is currently {display_temp}°F and {condition or 'clear'}."
            else:
                weather_str = f"The weather is currently {temp}°C and {condition or 'clear'}."
        else:
            weather_str = ""

        language_note = f"Respond in {language}." if language else ""
        template = settings.llm.analysis_prompt_template
        return self._render_prompt(
            template,
            {
                "frame_note": frame_note,
                "species": species,
                "time": time or "Unknown",
                "weather_str": weather_str,
                "language_note": language_note,
            },
        )

    def build_conversation_prompt(
        self, species: str, analysis: Optional[str], history: list[dict], question: str, language: Optional[str] = None
    ) -> str:
        """Build a prompt for a follow-up conversation."""
        language_note = f"Respond in {language}." if language else ""
        history_lines = []
        for turn in history[-8:]:
            role = turn.get("role", "user")
            content = turn.get("content", "")
            history_lines.append(f"{role.title()}: {content}")
        history_block = "\n".join(history_lines) if history_lines else "No prior conversation."
        analysis_block = analysis or "No prior analysis available."
        template = settings.llm.conversation_prompt_template
        return self._render_prompt(
            template,
            {
                "species": species,
                "analysis": analysis_block,
                "history": history_block,
                "question": question,
                "language_note": language_note,
            },
        )

    def _build_chart_prompt(self, metadata: dict, language: Optional[str] = None) -> str:
        """Construct a prompt for leaderboard trend analysis."""
        timeframe = metadata.get("timeframe", "Unknown timeframe")
        total_count = metadata.get("total_count", "unknown")
        series = ", ".join(metadata.get("series", [])) or "Detections"
        weather_notes = metadata.get("weather_notes", "")
        sunrise_range = metadata.get("sunrise_range")
        sunset_range = metadata.get("sunset_range")
        sun_notes = ""
        if sunrise_range or sunset_range:
            sun_notes = f"Sunrise range: {sunrise_range or 'unknown'}; Sunset range: {sunset_range or 'unknown'}."
        notes = metadata.get("notes", "")
        language_note = f"Respond in {language}." if language else ""
        template = settings.llm.chart_prompt_template
        return self._render_prompt(
            template,
            {
                "timeframe": timeframe,
                "total_count": total_count,
                "series": series,
                "weather_notes": weather_notes,
                "sun_notes": sun_notes,
                "language_note": language_note,
                "notes": notes,
            },
        )

    def extract_frames_from_clip(
        self,
        clip_bytes: bytes,
        frame_count: int = 5,
        clip_variant: str = "event",
    ) -> list[bytes]:
        """Extract center-biased frames from a clip, widening the middle window for full visits."""
        if not clip_bytes:
            return []
        frames: list[bytes] = []
        with tempfile.NamedTemporaryFile(suffix=".mp4") as tmp:
            tmp.write(clip_bytes)
            tmp.flush()
            cap = cv2.VideoCapture(tmp.name)
            try:
                total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
                if total_frames <= 0:
                    return []
                frame_count = max(1, min(frame_count, total_frames))
                center = total_frames / 2
                normalized_variant = str(clip_variant or "event").strip().lower()
                window_fraction = 0.6 if normalized_variant == "recording" else 0.4
                window = max(frame_count, int(total_frames * window_fraction))
                start = max(0, int(center - window / 2))
                end = min(total_frames - 1, int(center + window / 2))
                indices = np.linspace(start, end, frame_count).astype(int)
                indices = np.clip(indices, 0, total_frames - 1)
                for idx in indices:
                    cap.set(cv2.CAP_PROP_POS_FRAMES, int(idx))
                    ok, frame = cap.read()
                    if not ok or frame is None:
                        continue
                    ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
                    if ok:
                        frames.append(buf.tobytes())
            finally:
                cap.release()
        return frames


ai_service = AIService()
