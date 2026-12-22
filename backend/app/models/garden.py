"""Private garden model contracts, distinct from bird classification DTOs."""

from app.models.inference_execution import InferenceExecution, InferenceProvider
from app.models.garden_crop import GardenCropStorage
from app.services.garden_domestic_birds import DomesticBirdKey
from typing import Literal
import math
from pydantic import BaseModel, ConfigDict, Field, model_validator

GardenVariant = Literal["4.0.3a", "4.0.3b"]
GardenProvider = Literal["cpu", "intel_cpu", "intel_gpu", "intel_npu", "cuda"]


class GardenPresenceMass(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    bird: float = Field(ge=0, le=1, strict=True)
    animal: float = Field(ge=0, le=1, strict=True)
    human: float = Field(ge=0, le=1, strict=True)
    non_animal: float = Field(ge=0, le=1, strict=True)
    other: float = Field(ge=0, le=1, strict=True)

    @model_validator(mode="after")
    def complete_mass(self) -> "GardenPresenceMass":
        if not math.isclose(math.fsum(self.model_dump().values()), 1, rel_tol=0, abs_tol=0.000001):
            raise ValueError("Automatic checks require complete probability mass")
        return self


class GardenAutomaticCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: Literal["animal", "bird", "non_animal", "uncertain", "unavailable"]
    checked_at: str
    policy_version: int = Field(0, ge=0)
    decision_reason: (
        Literal[
            "below_threshold",
            "crop_too_small",
            "naming_disabled",
            "location_required",
            "identity_unavailable",
            # A bird SpeciesNet named that the owner does not keep: bird detection owns it on this
            # camera, or, on a Garden-only camera, nothing else records it.
            "bird_camera",
            "wild_bird",
        ]
        | None
    ) = None
    # A domestic bird the owner has not declared that SpeciesNet's top result stands for,
    # so the record can ask whether they keep it.
    domestic_candidate: DomesticBirdKey | None = None
    naming_score: float | None = Field(None, ge=0, le=1)
    naming_threshold: float | None = Field(None, ge=0.7, le=0.99)
    execution: InferenceExecution | None = None
    image_sha256: str | None = Field(None, pattern=r"^[a-f0-9]{64}$")
    variant: GardenVariant | None = None
    model_sha256: str | None = Field(None, pattern=r"^[a-f0-9]{64}$")
    package_sha256: str | None = Field(None, pattern=r"^[a-f0-9]{64}$")
    mass: GardenPresenceMass | None = None
    box_xywh: tuple[float, float, float, float] | None = None
    devices: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def evidence_required(self) -> "GardenAutomaticCheck":
        if self.outcome != "unavailable" and not all(
            [
                self.mass is not None,
                self.image_sha256,
                self.variant,
                self.model_sha256,
                self.package_sha256,
                self.devices,
            ]
        ):
            raise ValueError("Automatic decisions require model and photo evidence")
        return self


GardenDomesticOrigin = Literal["bird_detection", "garden_check", "moved_from_birds"]


class GardenDomesticRoute(BaseModel):
    """Why a Garden capture is a domestic bird the owner keeps, with the evidence that said so."""

    domestic_bird: DomesticBirdKey
    origin: GardenDomesticOrigin
    source_label: str = Field(min_length=1, max_length=256)
    source_scientific_name: str | None = Field(None, max_length=256)
    source_score: float | None = Field(None, ge=0, le=1)
    source_model: str | None = Field(None, max_length=256)
    detection_id: int | None = None
    routed_at: str


class GardenPhotoCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    image_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    provider: GardenProvider = "cpu"


class GardenPhotoMass(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    bird: float = Field(ge=0, le=1, strict=True)
    mammal: float = Field(ge=0, le=1, strict=True)
    human: float = Field(ge=0, le=1, strict=True)
    blank: float = Field(ge=0, le=1, strict=True)
    other: float = Field(ge=0, le=1, strict=True)

    @model_validator(mode="after")
    def complete_mass(self) -> "GardenPhotoMass":
        if not math.isclose(math.fsum(self.model_dump().values()), 1, rel_tol=0, abs_tol=0.000001):
            raise ValueError("Photo checks require complete probability mass")
        return self


class GardenPhotoCheck(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    capture_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    image_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    suggestion: Literal["bird", "mammal", "uncertain", "unavailable"]
    mass: GardenPhotoMass | None
    variant: Literal["4.0.3a"] = "4.0.3a"
    provider: GardenProvider
    devices: list[str] = Field(min_length=1, max_length=8)
    model_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    package_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    box_xywh: tuple[float, float, float, float]
    frame_size: tuple[int, int]


class GardenIdentifyRequest(BaseModel):
    variant: GardenVariant = "4.0.3b"
    provider: GardenProvider = "cpu"


class GardenIdentification(BaseModel):
    outcome: Literal["suggestion", "unknown"]
    reason: str
    review: Literal["unreviewed", "accepted", "dismissed"] = "unreviewed"
    # True when the automatic check confirmed and named the capture without an owner action.
    automatic: bool = False
    taxon_id: str | None = None
    species_id: int | None = None
    name: str | None = None
    rank: str | None = None
    score: float | None = Field(None, ge=0, le=1)
    geofenced: bool = False
    country: str
    variant: GardenVariant
    provider: GardenProvider
    devices: list[str]
    model_sha256: str
    package_sha256: str
    image_sha256: str
    output_index: int = Field(ge=0)
    input_kind: Literal["tracked_crop", "whole_image"]
    box_xywh: tuple[float, float, float, float] | None = None
    frame_size: tuple[int, int]
    identified_at: str


class GardenModelStatus(BaseModel):
    variant: GardenVariant
    installed: bool
    size_bytes: int


class GardenIdentificationStatus(BaseModel):
    country: str | None
    catalogue_ready: bool
    busy: bool
    error: str | None = None
    models: list[GardenModelStatus]
    preferred_provider: InferenceProvider = "cpu"
    last_execution: InferenceExecution | None = None
    saved_crops: GardenCropStorage | None = None
    automatic_message: str = "Automatic checks wait for an enabled Garden camera and idle bird inference."
    llm_ready: bool = False
    llm_label: str | None = None


GardenSecondOpinionSource = Literal["speciesnet_4.0.3a", "speciesnet_4.0.3b", "ai"]


class GardenSecondOpinionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: GardenSecondOpinionSource
    provider: GardenProvider = "cpu"


class GardenSecondOpinionCandidate(BaseModel):
    name: str
    scientific_name: str | None = None
    species_id: int | None = None
    score: float | None = Field(None, ge=0, le=1)
    rank: str | None = None


class GardenSecondOpinionResponse(BaseModel):
    capture_id: str
    source: GardenSecondOpinionSource
    model_label: str
    devices: list[str] = Field(default_factory=list)
    latency_ms: int = Field(ge=0)
    summary: str | None = None
    candidates: list[GardenSecondOpinionCandidate] = Field(default_factory=list)


GardenNotificationChannel = Literal["discord", "telegram", "pushover", "email"]


class GardenNotificationStatus(BaseModel):
    enabled: bool
    use_bird_channels: bool = Field(description="Whether alerts follow the bird channels instead of `channels`")
    channels: list[GardenNotificationChannel] = Field(description="The explicitly chosen Garden channels")
    delivery_channels: list[GardenNotificationChannel] = Field(
        description="Where an alert would go now, from the saved settings"
    )
    include_photo: bool
    configured: dict[str, bool]
    attempts: dict[str, int]


class GardenSpecies(BaseModel):
    model_config = ConfigDict(extra="forbid")
    species_id: int = Field(gt=0)
    name: str = Field(min_length=1, max_length=256)
    scientific_name: str = Field(min_length=1, max_length=256)


class GardenOwnerIdentification(GardenSpecies):
    changed_at: str


class GardenRenameRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    species_id: int = Field(gt=0)
    review_token: str = Field(pattern=r"^[a-f0-9]{64}$")
