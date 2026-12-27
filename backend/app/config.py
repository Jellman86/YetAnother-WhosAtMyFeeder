import asyncio
import os
import sys
from pathlib import Path
from typing import Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from .config_loader import load_settings_instance
from .utils.private_files import write_private_text
from .config_models import (
    AuthSettings,
    AccessibilitySettings,
    AppearanceSettings,
    BirdWeatherSettings,
    HomeAssistantWeatherSettings,
    ClassificationSettings,
    EbirdSettings,
    EnrichmentSettings,
    FrigateSettings,
    InaturalistSettings,
    LLMSettings,
    LocationSettings,
    MaintenanceSettings,
    MediaCacheSettings,
    NotificationSettings,
    PublicAccessSettings,
    SystemSettings,
    TelemetrySettings,
    VisitSettings,
    _expand_trusted_hosts,
)

# Use /config directory for persistent config (matches Docker volume mount)
# Allow override via environment variable for testing
if "pytest" in sys.modules or os.getenv("YA_WAMF_TESTING") == "1":
    # Tests run in a sandbox where writing to /config may be blocked.
    # Default to a writable location unless explicitly overridden.
    CONFIG_PATH = Path(os.getenv("CONFIG_FILE", "/tmp/yawamf-test-config.json"))
else:
    CONFIG_PATH = Path(os.getenv("CONFIG_FILE", "/config/config.json"))


class Settings(BaseSettings):
    frigate: FrigateSettings
    classification: ClassificationSettings = ClassificationSettings()
    maintenance: MaintenanceSettings = MaintenanceSettings()
    media_cache: MediaCacheSettings = MediaCacheSettings()
    location: LocationSettings = LocationSettings()
    birdweather: BirdWeatherSettings = BirdWeatherSettings()
    ha_weather: HomeAssistantWeatherSettings = HomeAssistantWeatherSettings()
    ebird: EbirdSettings = EbirdSettings()
    inaturalist: InaturalistSettings = InaturalistSettings()
    enrichment: EnrichmentSettings = EnrichmentSettings()
    llm: LLMSettings = LLMSettings()
    telemetry: TelemetrySettings = TelemetrySettings()
    notifications: NotificationSettings = NotificationSettings()
    accessibility: AccessibilitySettings = AccessibilitySettings()
    appearance: AppearanceSettings = AppearanceSettings()
    system: SystemSettings = SystemSettings()
    visits: VisitSettings = VisitSettings()
    auth: AuthSettings = AuthSettings()
    public_access: PublicAccessSettings = PublicAccessSettings()
    species_info_source: str = Field(default="auto", description="Species info source: auto, inat, or wikipedia")
    date_format: str = Field(default="locale", description="Date format: locale, mdy, dmy, ymd")
    time_format: str = Field(default="locale", description="Time format: locale, 12h, 24h")

    # General app settings
    api_key: Optional[str] = None

    model_config = SettingsConfigDict(env_nested_delimiter="__", env_file=".env", extra="ignore")

    async def save(self) -> None:
        # Avoid aiofiles here: in this environment it can hang indefinitely.
        # asyncio.to_thread keeps the API async without relying on aiofiles.
        payload = self.model_dump_json(indent=2)
        await asyncio.to_thread(write_private_text, CONFIG_PATH, payload)

    @classmethod
    def load(cls):
        return load_settings_instance(cls, CONFIG_PATH)


settings = Settings.load()

# What this process started with, so Settings can say which later choices the environment undoes.
settings_at_start = settings.model_copy(deep=True)

__all__ = [
    "CONFIG_PATH",
    "Settings",
    "settings",
    "settings_at_start",
    "_expand_trusted_hosts",
    "FrigateSettings",
    "ClassificationSettings",
    "MaintenanceSettings",
    "MediaCacheSettings",
    "LocationSettings",
    "BirdWeatherSettings",
    "EbirdSettings",
    "InaturalistSettings",
    "EnrichmentSettings",
    "LLMSettings",
    "TelemetrySettings",
    "NotificationSettings",
    "AccessibilitySettings",
    "AppearanceSettings",
    "SystemSettings",
    "AuthSettings",
    "PublicAccessSettings",
]
