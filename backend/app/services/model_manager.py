import errno
import asyncio
import hashlib
import json
import os
import contextlib
import shutil
import threading
from pathlib import Path
import aiofiles
import httpx
import structlog
from datetime import datetime, UTC
from app.services.openvino_cache import clear_openvino_cache, resolve_openvino_cache_dir
from typing import Any, List, Optional, Dict
from app.models.ai_models import CropGeneratorConfig, ModelMetadata, InstalledModel, DownloadProgress
from app.config import Settings, settings
from app.config_models import normalize_crop_model_override, normalize_crop_source_override
from app.services.model_validation import (
    activation_provider_recommendation,
    host_eligible_providers,
    host_provider_preference_order,
    is_model_validated,
)
from app.services.bird_model_region_resolver import resolve_bird_model_region
from app.services.native_crash_quarantine import artifact_digest
from app.services.settings_update import commit_settings_change


def _directory_entries(path: str) -> list[tuple[str, str]]:
    """Return child directories without leaking synchronous DirEntry calls into async code."""
    with os.scandir(path) as entries:
        return [(entry.name, entry.path) for entry in entries if entry.is_dir()]


log = structlog.get_logger()

_PERSISTENT_MODELS_DIR = "/data/models"
_PACKAGED_DEFAULT_MODEL_DIR = "/app/data/models"


def _catalogue_labels_available(model_meta: dict[str, Any]) -> bool:
    if str(model_meta.get("artifact_kind") or "classifier") != "classifier":
        return False
    from app.services.catalogue_labels import catalogue_labels_for_model

    return bool(catalogue_labels_for_model(model_meta.get("sha256")))


# These classifier assets remain published for pre-3.0 applications, but current
# releases must not advertise, validate, download, or reactivate them. Installed
# files are deliberately left untouched so an operator can still roll back.
RETIRED_CLASSIFIER_MODEL_IDS = frozenset(
    {
        "moganet_s_eu_common",
        "convnext_v1_tiny_eu_common",
        "regnet_y_8g_eu_common",
        "uniformer_s_eu_common",
    }
)
_RETIRED_CLASSIFIER_REPLACEMENT_ID = "convnext_large_inat21"

DEFAULT_ACCURATE_CROP_DETECTOR_ID = "bird_crop_detector_accurate_yolox_tiny"
ACCURATE_CROP_DETECTOR_IDS = {
    "yolox_tiny": DEFAULT_ACCURATE_CROP_DETECTOR_ID,
    "rfdetr_nano": "bird_crop_detector_accurate_rfdetr_nano",
}

# Model Registry
# Supports both TFLite and ONNX runtimes
REMOTE_REGISTRY = [
    {
        "id": "bird_crop_detector",
        "name": "Bird Crop Detector",
        "description": "Fast bird-localization detector for generated thumbnail crops.",
        "architecture": "SSD-MobileNet V1 INT8",
        "artifact_kind": "crop_detector",
        "file_size_mb": 12.4,
        "accuracy_tier": "System",
        "inference_speed": "Fast",
        "runtime": "onnx",
        "supported_inference_providers": ["cpu"],
        "download_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/bird_crop_detector_ssd_mobilenet_v1_12_int8.onnx",
        "labels_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/bird_crop_detector_labels.txt",
        "model_config_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/bird_crop_detector_model_config.json",
        "sha256": "2b79e6a7fb1ec6a33f332b9b10d82d9de4b7b49dcd26b5946921bb356895c954",
        "labels_sha256": "a9d03262d23184d1a74b5b309fe85fcfc9ea7ad48a21fe1dd21372496f836fbc",
        "label_format": "detector_classes",
        "input_size": 300,
        "preprocessing": {
            "color_space": "RGB",
            "resize_mode": "direct_resize",
            "interpolation": "bilinear",
            "normalization": "uint8",
        },
        "tier": "fast",
        "taxonomy_scope": "system",
        "recommended_for": "CPU-friendly cropped thumbnails.",
        "estimated_ram_mb": 256,
        "advanced_only": True,
        "sort_order": 5,
        "status": "stable",
        "notes": "Safe fallback for generated thumbnail crops and for automatic classifier localization when the validated accurate detector is unavailable.",
    },
    {
        "id": "bird_crop_detector_accurate_yolox_tiny",
        "name": "Bird Crop Detector Accurate (YOLOX-Tiny)",
        "description": "Experimental higher-accuracy bird-localization detector for tighter generated thumbnail crops.",
        "architecture": "YOLOX-Tiny",
        "artifact_kind": "crop_detector",
        "file_size_mb": 19.3,
        "accuracy_tier": "Higher",
        "inference_speed": "Medium",
        "runtime": "onnx",
        "supported_inference_providers": ["cpu", "intel_cpu", "cuda", "intel_gpu", "intel_npu"],
        "download_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/bird_crop_detector_accurate_yolox_tiny.onnx",
        "labels_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/bird_crop_detector_accurate_yolox_tiny_labels.txt",
        "model_config_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/bird_crop_detector_accurate_yolox_tiny_model_config.json",
        "sha256": "427cc366d34e27ff7a03e2899b5e3671425c262ea2291f88bb942bc1cc70b0f7",
        "labels_sha256": "bd17f1ee35d5f3c862a4894605855abbb9dda4b0621fdb0ac4c2c8c7bb7e730a",
        "label_format": "detector_classes",
        "input_size": 416,
        "preprocessing": {
            "color_space": "BGR",
            "resize_mode": "letterbox",
            "interpolation": "bilinear",
            "normalization": "none",
            "pad_alignment": "top_left",
        },
        "detector": {
            "parser": "yolox",
            "box_format": "cxcywh",
            "target_class_id": 14,
            "confidence_mode": "object_times_class",
        },
        "tier": "accurate",
        "taxonomy_scope": "system",
        "recommended_for": "Tighter generated thumbnail crops when CPU budget allows.",
        "estimated_ram_mb": 512,
        "advanced_only": True,
        "sort_order": 6,
        "status": "experimental",
        "notes": "Experimental accurate tier for cropped thumbnails. CPU, CUDA, and OpenVINO CPU/GPU/NPU routes remain subject to the per-host validation gate. Automatic classifier localization uses this validated tier independently and falls back to the fast SSD detector when unavailable.",
    },
    {
        "id": "bird_crop_detector_accurate_rfdetr_nano",
        "name": "Bird Finder (RF-DETR Nano)",
        "description": "Finds small and distant birds in full camera frames by reading the whole frame and four overlapping tiles.",
        "architecture": "RF-DETR Nano",
        "artifact_kind": "crop_detector",
        "file_size_mb": 102.8,
        "accuracy_tier": "Higher",
        "inference_speed": "Slow",
        "runtime": "onnx",
        "supported_inference_providers": ["cpu", "intel_cpu", "intel_gpu", "intel_npu"],
        "candidate_inference_providers": ["cpu", "intel_cpu", "cuda", "intel_gpu", "intel_npu"],
        "download_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/bird_crop_detector_accurate_rfdetr_nano.onnx",
        "labels_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/bird_crop_detector_accurate_rfdetr_nano_labels.txt",
        "model_config_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/bird_crop_detector_accurate_rfdetr_nano_model_config.json",
        "sha256": "889453865bc1a776b93c6ec3292d2e06833f3907db99187e37cd01476fb47620",
        "labels_sha256": "4896d9e76fff04240339eedf66b220f4fdf8196b2597726116adbedbbcd60fd8",
        "label_format": "detector_classes",
        "input_size": 384,
        "preprocessing": {
            "color_space": "RGB",
            "resize_mode": "stretch",
            "interpolation": "bilinear",
            "normalization": "imagenet",
        },
        "detector": {
            "parser": "detr",
            "box_format": "cxcywh_normalized",
            "target_class_id": 16,
            "min_confidence": 0.3,
            "frame_scan": {"tile_grid": 2, "tile_overlap": 0.2},
        },
        "tier": "accurate",
        "taxonomy_scope": "system",
        "recommended_for": "Feeder cameras where birds are small in a wide, high-resolution frame.",
        "estimated_ram_mb": 900,
        "advanced_only": True,
        "sort_order": 7,
        "status": "experimental",
        "notes": "Apache-2.0 COCO weights from roboflow/rf-detr 7433d59, exported as a static 384x384 ONNX graph. Validated on Intel CPU, GPU and NPU. CUDA is a host-gated candidate after CPU-agreeing RTX 4070 container checks; run compatibility validation on this host before use. Its 0.3 floor was set on owner-reviewed feeder frames and confirmed on a separate set.",
    },
    {
        "id": "mobilenet_v2_birds",
        "name": "MobileNet V2 (Fast)",
        "description": "Lightweight iNat bird classifier (~960 species). Fast inference, good for real-time detection.",
        "architecture": "MobileNetV2",
        "file_size_mb": 3.4,
        "accuracy_tier": "Medium",
        "inference_speed": "Fast (~30ms)",
        "runtime": "tflite",
        "supported_inference_providers": ["cpu"],
        "download_url": "https://raw.githubusercontent.com/google-coral/test_data/104342d2d3480b3e66203073dac24f4e2dbb4c41/mobilenet_v2_1.0_224_inat_bird_quant.tflite",
        "labels_url": "https://raw.githubusercontent.com/google-coral/test_data/104342d2d3480b3e66203073dac24f4e2dbb4c41/inat_bird_labels.txt",
        "model_config_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/mobilenet_v2_birds_model_config.json",
        "sha256": "350fcd8cf1df1560060d464595dfed8b174b05792788052896004848d9ad04f9",
        "labels_sha256": "a16108dfe3f8daff015b87a97ab6a17e717b9b1bccd719f6d8f747746d7b9277",
        "label_format": "scientific_paired_common",
        "input_size": 224,
        "preprocessing": {
            "color_space": "RGB",
            "resize_mode": "letterbox",
            "interpolation": "bicubic",
            "padding_color": 128,
            "normalization": "uint8",
        },
        "crop_generator": {
            "enabled": True,
        },
        "tier": "cpu_only",
        "taxonomy_scope": "birds_only",
        "recommended_threshold": 0.70,
        "recommended_for": "Default bird-only inference on CPU and low-RAM devices.",
        "estimated_ram_mb": 128,
        "advanced_only": True,
        "sort_order": 10,
        "status": "stable",
        "notes": "Legacy TFLite model — lower accuracy than the ONNX models. Kept for CPU-only environments with very limited RAM.",
    },
    {
        "id": "small_birds",
        "name": "Small Birds",
        "description": "Regional birds-only small-tier family with automatic location-based selection.",
        "architecture": "Regional Birds Family",
        "file_size_mb": 0,
        "accuracy_tier": "High",
        "inference_speed": "Medium",
        "runtime": "onnx",
        "supported_inference_providers": ["cpu", "intel_cpu"],
        "candidate_inference_providers": ["cpu", "intel_cpu", "intel_gpu"],
        "download_url": "pending",
        "labels_url": "pending",
        "input_size": 224,
        "tier": "small",
        "taxonomy_scope": "birds_only",
        "recommended_threshold": 0.65,
        "recommended_for": "Regional birds-only small model for Europe or North America.",
        "estimated_ram_mb": 768,
        "advanced_only": False,
        "sort_order": 14,
        "status": "experimental",
        "family_id": "small_birds",
        "default_region": "na",
        "crop_generator": {
            "enabled": True,
            "source_preference": "high_quality",
            "input_context": {
                "is_cropped": True,
            },
        },
        "region_variants": {
            "eu": {
                "region_scope": "eu",
                "name": "Small Birds",
                "download_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/small_birds_eu_mobilenet_v4_l_candidate.onnx",
                "labels_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/small_birds_eu_mobilenet_v4_l_candidate_labels.txt",
                "model_config_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/small_birds_eu_mobilenet_v4_l_candidate_model_config.json",
                "sha256": "dccbb727fce3ed0eba460a857de5c2203e8858364de5093d45b9a8c364eb7786",
                "labels_sha256": "0946dccf33af161902a5e34e4ba73be7b1ad25d5a875f9bc7690d84830c2ecb0",
                "label_format": "common_name",
                "file_size_mb": 122.7,
                "input_size": 384,
                "supported_inference_providers": ["cpu", "intel_cpu"],
                # NPU is artifact-specific and host-gated. Two isolated
                # Quark/OpenVINO 2026.2.1 runs matched CPU top-1 and top-5 on
                # every real comparison image; it is not globally enabled.
                "candidate_inference_providers": ["cpu", "intel_cpu", "intel_gpu", "intel_npu"],
                "preprocessing": {
                    "color_space": "RGB",
                    "resize_mode": "center_crop",
                    "interpolation": "bicubic",
                    "crop_pct": 1.0,
                    "mean": [0.5248, 0.5372, 0.5086],
                    "std": [0.2135, 0.2103, 0.2622],
                    "normalization": "float32",
                },
                "crop_generator": {
                    "enabled": False,
                },
            },
            "na": {
                "region_scope": "na",
                "name": "Small Birds",
                "download_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/n2b8_efficientnet_b0_nabirds.onnx",
                "labels_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/n2b8_class_labels.txt",
                "model_config_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/small_birds_na_efficientnet_b0_candidate_model_config.json",
                "sha256": "2ffd557011229b1705750a4f38274379af0f28f61730bf41fe9b87b31e6d1821",
                "labels_sha256": "ca3a5500fd0aa02f3f969ee304733c76384a38b92da82b802b614246fcd2a57d",
                "label_format": "common_name",
                "file_size_mb": 18.0,
                "input_size": 224,
                "preprocessing": {
                    "color_space": "RGB",
                    "resize_mode": "direct_resize",
                    "interpolation": "bilinear",
                    "mean": [0.485, 0.456, 0.406],
                    "std": [0.229, 0.224, 0.225],
                    "normalization": "float32",
                },
                "supported_inference_providers": ["cpu", "intel_cpu"],
                "candidate_inference_providers": ["cpu", "intel_cpu", "intel_gpu"],
                "label_grouping": {
                    "strategy": "strip_trailing_parenthetical",
                },
                "crop_generator": {
                    "enabled": True,
                    "source_preference": "high_quality",
                    "input_context": {
                        "is_cropped": True,
                    },
                },
            },
        },
        "notes": "Regional birds-only family. Both regional artifacts keep Intel GPU host-gated because of historical conflicts. The EU MobileNetV4 artifact also exposes Intel NPU as a host-gated candidate after two isolated Quark / OpenVINO 2026.2.1 runs matched CPU on every real comparison image; the NA EfficientNet NPU route remains excluded after inconsistent runs.",
    },
    {
        "id": "convnext_large_inat21",
        "name": "ConvNeXt Large (High Accuracy)",
        "description": "State-of-the-art iNat21 classifier. 90%+ accuracy on 10,000 species including birds, mammals, insects. Slower but much more accurate.",
        "architecture": "ConvNeXt-Large-MLP",
        "file_size_mb": 760,
        "accuracy_tier": "Very High (90%+)",
        "inference_speed": "Slow (~500-800ms)",
        "runtime": "onnx",
        # Intel GPU is host-gated. OpenVINO 2025.4.1 produced systematically
        # wrong output, while Quark's OpenVINO 2026.2.1 matched CPU top-1 on
        # two independent real-image sweeps (12/12 and 24/24). It is therefore
        # a validation candidate, never a globally trusted provider.
        "supported_inference_providers": ["cpu", "cuda", "intel_cpu", "intel_npu"],
        "candidate_inference_providers": ["cpu", "cuda", "intel_cpu", "intel_gpu", "intel_npu"],
        "download_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/convnext_large_inat21.onnx",
        "weights_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/convnext_large_inat21.onnx.data",
        "labels_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/convnext_large_inat21_labels.txt",
        "model_config_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/convnext_large_inat21_model_config.json",
        "sha256": "4717dd31182c8bbcd1058f7dee1c6099feb604a44d6576315386c4d6d9f781f6",
        "weights_sha256": "b6157639e013433bb28deae7da5653144822dcaeebfec14fa743c86cd91907c2",
        "labels_sha256": "f2b1294bc0b3a943425655e8b74cd7489e623d0ec7fa6dc5ce57cc85a93f8ac5",
        "label_format": "scientific_binomial",
        "input_size": 384,
        "preprocessing": {
            "color_space": "RGB",
            "resize_mode": "center_crop",
            "interpolation": "bicubic",
            "crop_pct": 0.95,
            "mean": [0.48145466, 0.4578275, 0.40821073],
            "std": [0.26862954, 0.26130258, 0.27577711],
            "normalization": "float32",
        },
        "license": "CC-BY-NC-4.0",
        "tier": "large",
        "taxonomy_scope": "wildlife_wide",
        "recommended_threshold": 0.45,
        "recommended_for": "General-purpose wildlife classification with strong accuracy across birds, mammals, and insects.",
        "estimated_ram_mb": 2048,
        "advanced_only": False,
        "sort_order": 20,
        "status": "stable",
        "crop_generator": {
            "enabled": False,
        },
        "notes": "CPU, CUDA, Intel CPU, and Intel NPU are globally supported. Intel GPU is host-gated: OpenVINO 2025.4.1 produced wrong rankings, while Arrow Lake / OpenVINO 2026.2.1 matched CPU top-1 on two independent real-image sweeps (12/12 and 24/24). YA-WAMF exposes Intel GPU only after the exact installation passes the numerical-equivalence sweep. Higher-accuracy broad model. Uses a 10,000-class label space; lower confidence scores are normal — recommended threshold is 0.45.",
    },
    {
        "id": "eu_medium_focalnet_b",
        "name": "FocalNet-B EU Medium (Birds Only)",
        "description": "EU-focused birds-only FocalNet-B model from the Birder project. Covers 707 European species at 384px resolution with excellent regional accuracy.",
        "architecture": "FocalNet-B LRF Intermediate",
        "file_size_mb": 338,
        "accuracy_tier": "Very High (87%+)",
        "inference_speed": "Medium-Slow (~300-500ms)",
        "runtime": "onnx",
        "supported_inference_providers": ["cpu", "cuda", "intel_cpu", "intel_gpu", "intel_npu"],
        "download_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/eu_medium_focalnet_b.onnx",
        "labels_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/eu_medium_focalnet_b_labels.txt",
        "model_config_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/eu_medium_focalnet_b_model_config.json",
        "sha256": "2a639ad3c7324a7dbdd800b7ffaf5b42ed7e1297d7cc172e213ce731affcd76d",
        "labels_sha256": "0946dccf33af161902a5e34e4ba73be7b1ad25d5a875f9bc7690d84830c2ecb0",
        "label_format": "common_name",
        "input_size": 384,
        "preprocessing": {
            "color_space": "RGB",
            "resize_mode": "center_crop",
            "interpolation": "bicubic",
            "crop_pct": 1.0,
            "mean": [0.5, 0.5, 0.5],
            "std": [0.5, 0.5, 0.5],
            "normalization": "float32",
        },
        "license": "Apache-2.0",
        "tier": "medium",
        "taxonomy_scope": "birds_only",
        "recommended_threshold": 0.65,
        "recommended_for": "European feeder setups wanting a birds-only model with strong regional accuracy.",
        "estimated_ram_mb": 1024,
        "advanced_only": True,
        "sort_order": 19,
        "status": "experimental",
        "crop_generator": {
            "enabled": False,
        },
        "notes": "CPU, Intel CPU, Intel GPU, and Intel NPU are globally supported. Quark / OpenVINO 2026.2.1 matched CPU top-1 on 24/24 real images for every Intel provider; Intel GPU averaged 5/5 top-5 overlap and Intel NPU 4.96/5. CUDA unverified. Exported from Birder pretrained weights (focalnet_b_lrf_intermediate-eu-common). 707 European species, 384px input.",
    },
    {
        "id": "flexivit_il_all",
        "name": "FlexiViT Israel Birds (Birds Only)",
        "description": "Regional birds-only FlexiViT model with a 550-class Israel checklist, including rarities, at 240px. Compact and fast; check species coverage before using elsewhere.",
        "architecture": "FlexiViT-Reg1-S16-RMS + DINOv2",
        "file_size_mb": 84,
        "accuracy_tier": "High",
        "inference_speed": "Fast (~80-150ms)",
        "runtime": "onnx",
        "supported_inference_providers": ["cpu", "cuda", "intel_cpu", "intel_npu"],
        "candidate_inference_providers": ["cpu", "cuda", "intel_cpu", "intel_gpu", "intel_npu"],
        "download_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/flexivit_il_all.onnx",
        "weights_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/flexivit_il_all.onnx.data",
        "labels_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/flexivit_il_all_labels.txt",
        "model_config_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/flexivit_il_all_model_config.json",
        "sha256": "951c2cf3ca828db604bcd06a64d8eae46b757bb5f6535021675f1c4fe60963a4",
        "weights_sha256": "5b14d70b10086efe2530577fbe57b06cbf1fc01a897b73fd5c33028bb722db0b",
        "labels_sha256": "f65bff0e822832ba992c7a4ef60366ffe22f465d00747e163af07a8f139fc74c",
        "label_format": "common_name",
        "input_size": 240,
        "preprocessing": {
            "color_space": "RGB",
            "resize_mode": "center_crop",
            "interpolation": "bicubic",
            "crop_pct": 1.0,
            "mean": [0.5, 0.5, 0.5],
            "std": [0.5, 0.5, 0.5],
            "normalization": "float32",
        },
        "license": "Apache-2.0",
        "tier": "small",
        "taxonomy_scope": "birds_only",
        "recommended_threshold": 0.60,
        "recommended_for": "Feeders in Israel or comparison where the 550-species checklist covers the local birds. Compact and fast.",
        "estimated_ram_mb": 512,
        "advanced_only": True,
        "sort_order": 13,
        "status": "experimental",
        "crop_generator": {
            "enabled": True,
        },
        "notes": "CPU, Intel CPU, and Intel NPU are globally supported. Intel GPU is host-gated: older OpenVINO runs produced non-finite output, while Quark / OpenVINO 2026.2.1 matched CPU top-1 on 24/24 real images with 5/5 top-5 overlap. The exact installation must pass the isolated sweep before selection. CUDA unverified. 550 Israel-checklist bird classes, uses ONNX external data file.",
    },
    {
        "id": "medium_birds",
        "name": "Medium Birds",
        "description": "Regional birds-only medium-tier family with automatic location-based selection.",
        "architecture": "Regional Birds Family",
        "file_size_mb": 0,
        "accuracy_tier": "Very High",
        "inference_speed": "Medium-Slow",
        "runtime": "onnx",
        "supported_inference_providers": ["cpu", "intel_cpu"],
        "candidate_inference_providers": ["cpu", "intel_cpu", "intel_gpu"],
        "download_url": "pending",
        "labels_url": "pending",
        "input_size": 224,
        "tier": "medium",
        "taxonomy_scope": "birds_only",
        "recommended_threshold": 0.65,
        "recommended_for": "Regional birds-only medium model for Europe or North America.",
        "estimated_ram_mb": 1536,
        "advanced_only": False,
        "sort_order": 18,
        "status": "experimental",
        "family_id": "medium_birds",
        "default_region": "na",
        "crop_generator": {
            "enabled": True,
            "source_preference": "high_quality",
            "input_context": {
                "is_cropped": True,
            },
        },
        "region_variants": {
            "eu": {
                "region_scope": "eu",
                "name": "Medium Birds",
                "download_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/medium_birds_eu_convnext_v2_tiny_256_candidate.onnx",
                "labels_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/medium_birds_eu_convnext_v2_tiny_256_candidate_labels.txt",
                "model_config_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/medium_birds_eu_convnext_v2_tiny_256_candidate_model_config.json",
                "sha256": "3daeaa8069a927f9114ef576c31b72dc445416574e1914a61779f2fc83f00d11",
                "labels_sha256": "0946dccf33af161902a5e34e4ba73be7b1ad25d5a875f9bc7690d84830c2ecb0",
                "label_format": "common_name",
                "file_size_mb": 108.5,
                "input_size": 256,
                "supported_inference_providers": ["cpu", "intel_cpu", "intel_gpu"],
                "candidate_inference_providers": ["cpu", "intel_cpu", "intel_gpu"],
                "preprocessing": {
                    "color_space": "RGB",
                    "resize_mode": "center_crop",
                    "interpolation": "bicubic",
                    "crop_pct": 1.0,
                    "mean": [0.5191, 0.5306, 0.4877],
                    "std": [0.2316, 0.2304, 0.2588],
                    "normalization": "float32",
                },
                "crop_generator": {
                    "enabled": False,
                },
                "notes": "The EU ConvNeXt-V2 artifact supports CPU and Intel GPU. Intel NPU remains excluded after Quark / OpenVINO 2026.2.1 disagreed with CPU top-1 on one of 24 real comparison images.",
            },
            "na": {
                "region_scope": "na",
                "name": "Medium Birds",
                "download_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/medium_birds_na_binocular_candidate.onnx",
                "weights_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/medium_birds_na_binocular_candidate.onnx.data",
                "labels_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/medium_birds_na_binocular_candidate_labels.txt",
                "model_config_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/medium_birds_na_binocular_candidate_model_config.json",
                "sha256": "5c3e6b63f865dd94b1c283e551e892c2a45cb5499f06d87daf888c1d7266d015",
                "weights_sha256": "46d188c7baa1c917d23115d1d8f9e8a469796e50ae7e3dbdb45972320e55bcca",
                "labels_sha256": "040ef98617b146efe34fa8db4276d191226de69332a1219749dde991472beb11",
                "label_format": "common_name",
                "file_size_mb": 333.0,
                "input_size": 224,
                "preprocessing": {
                    "color_space": "RGB",
                    "resize_mode": "direct_resize",
                    "interpolation": "bilinear",
                    "mean": [0.485, 0.456, 0.406],
                    "std": [0.229, 0.224, 0.225],
                    "normalization": "float32",
                },
                "supported_inference_providers": ["cpu", "intel_cpu"],
                # The NA Binocular artifact has conflicting historical GPU
                # results, while two current isolated NPU runs matched CPU
                # top-1 on every real comparison image. Both accelerators stay
                # host-gated rather than becoming globally safe.
                "candidate_inference_providers": ["cpu", "intel_cpu", "intel_gpu", "intel_npu"],
                "label_grouping": {
                    "strategy": "strip_trailing_parenthetical",
                },
                "crop_generator": {
                    "enabled": True,
                    "source_preference": "high_quality",
                    "input_context": {
                        "is_cropped": True,
                    },
                },
            },
        },
        "notes": "Regional birds-only family. The EU ConvNeXt-V2 artifact supports Intel GPU but excludes NPU after a current CPU-equivalence failure. The NA Binocular artifact keeps Intel GPU and NPU host-gated behind an exact-installation sweep.",
    },
    {
        "id": "rope_vit_b14_inat21",
        "name": "RoPE ViT-B14 (Medium Accuracy)",
        "description": "Mid-tier iNat21 classifier intended to bridge the gap between the small wildlife model and ConvNeXt large.",
        "architecture": "RoPE-ViT-B14-CAPI",
        "file_size_mb": 375,
        "accuracy_tier": "Very High (87%+)",
        "inference_speed": "Medium-Slow (~220-400ms)",
        "runtime": "onnx",
        # Intel GPU and NPU are validated on Arrow Lake with OpenVINO 2026.2.1.
        # The 2026-07-28 full device sweep compiled both accelerators in isolated
        # subprocesses, produced finite output for 24 real images, and matched the
        # CPU top-1 on every image. Older Intel GPU / OpenVINO 2025.4 combinations
        # produced NaNs, so the per-host validation gate remains authoritative.
        "supported_inference_providers": ["cpu", "cuda", "intel_cpu", "intel_npu"],
        "candidate_inference_providers": ["cpu", "cuda", "intel_cpu", "intel_gpu", "intel_npu"],
        "download_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/rope_vit_b14_inat21.onnx",
        "labels_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/rope_vit_b14_inat21_labels.txt",
        "model_config_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/rope_vit_b14_inat21_model_config.json",
        "sha256": "59e80421d89d3018af817c09d1ab9da4b0e379830302d04d3c660dece5e3c0aa",
        "labels_sha256": "6ec358029cdad4cb9182e159f7eee44fba5a3842e2c81590e2b8a2f11cc0f188",
        "label_format": "scientific_hierarchy",
        "input_size": 224,
        "preprocessing": {
            "color_space": "RGB",
            "resize_mode": "center_crop",
            "interpolation": "bicubic",
            "crop_pct": 1.0,
            "mean": [0.5248, 0.5372, 0.5086],
            "std": [0.2135, 0.2103, 0.2622],
            "normalization": "float32",
        },
        "license": "Apache-2.0",
        "tier": "medium",
        "taxonomy_scope": "wildlife_wide",
        "recommended_threshold": 0.45,
        "recommended_for": "Best all-around wildlife model — strong accuracy across 10,000 species at moderate speed. Recommended default for most setups.",
        "estimated_ram_mb": 1536,
        "advanced_only": False,
        "sort_order": 17,
        "status": "experimental",
        "crop_generator": {
            "enabled": False,
        },
        "notes": "CPU, Intel CPU, and Intel NPU are globally supported. Intel GPU is host-gated: Quark / OpenVINO 2026.2.1 produced finite output and exact CPU top-1 agreement on 24/24 real images with 5/5 mean top-5 overlap, while older OpenVINO 2025.4 combinations produced NaNs. Validate Intel GPU on each host before selection; YA-WAMF falls back safely when validation fails. CUDA unverified. Uses a 10,000-class label space; recommended threshold is 0.45.",
    },
    {
        "id": "eva02_large_inat21",
        "name": "EVA-02 Large (Elite Accuracy)",
        "description": "State-of-the-art iNat21 classifier. 91%+ accuracy on 10,000 species. Requires ~2GB RAM. Slower but extremely precise.",
        "architecture": "EVA-02-Large",
        "file_size_mb": 1200,
        "accuracy_tier": "Elite (91%+)",
        "inference_speed": "Slow (~1s)",
        "runtime": "onnx",
        # Intel GPU remains host-gated. OpenVINO 2024.6.0 through 2025.4.1
        # could abort with CL_OUT_OF_RESOURCES, while Quark's isolated
        # OpenVINO 2026.2.1 sweep completed 24/24 real images with exact
        # CPU top-1 agreement. Never make it a globally safe default.
        "supported_inference_providers": ["cpu", "cuda", "intel_cpu", "intel_npu"],
        "candidate_inference_providers": ["cpu", "cuda", "intel_cpu", "intel_gpu", "intel_npu"],
        "download_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/eva02_large_inat21.onnx",
        "weights_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/eva02_large_inat21.onnx.data",
        "labels_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/eva02_large_inat21_labels.txt",
        "model_config_url": "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models/eva02_large_inat21_model_config.json",
        "sha256": "319d7a73a24444bcb698265a21aa0621527f94c67baf9a3cb62ae7b8e1104fbc",
        "weights_sha256": "371e73e5a430350dabac9790e6abc3977ac697ea5fcd1c04b0aee9aa130933da",
        "labels_sha256": "f2b1294bc0b3a943425655e8b74cd7489e623d0ec7fa6dc5ce57cc85a93f8ac5",
        "label_format": "scientific_binomial",
        "input_size": 336,
        "preprocessing": {
            "color_space": "RGB",
            "resize_mode": "center_crop",
            "interpolation": "bicubic",
            "crop_pct": 1.0,
            "mean": [0.48145466, 0.4578275, 0.40821073],
            "std": [0.26862954, 0.26130258, 0.27577711],
            "normalization": "float32",
        },
        "license": "CC-BY-NC-4.0",
        "tier": "advanced",
        "taxonomy_scope": "wildlife_wide",
        "recommended_threshold": 0.45,
        "recommended_for": "Highest-accuracy wildlife classification for advanced users with more compute and RAM.",
        "estimated_ram_mb": 3072,
        "advanced_only": True,
        "sort_order": 30,
        "status": "stable",
        "crop_generator": {
            "enabled": False,
        },
        "notes": "Elite accuracy model. CPU, Intel CPU, and Intel NPU are globally supported. Intel GPU is host-gated: OpenVINO 2024.6.0 through 2025.4.1 could abort with CL_OUT_OF_RESOURCES, while Quark / OpenVINO 2026.2.1 completed 24/24 real images with exact CPU top-1 agreement and 5/5 top-5 overlap. The exact installation must pass the isolated sweep before selection. CUDA unverified. Uses a 10,000-class label space; recommended threshold is 0.45.",
    },
]

# Reviewed, checksum-bound model additions share the same registry and catalogue
# gates as the established entries. Keeping their manifest in assets also lets
# the release tooling publish the exact install contract without re-creating it.
with (Path(__file__).resolve().parent.parent / "assets" / "model_registry_20261010.json").open() as _manifest:
    REMOTE_REGISTRY.extend(json.load(_manifest))


def registry_artifact_kind(model_id: str) -> str:
    """Return the registry artifact role, treating unknown legacy models as classifiers."""
    normalized = str(model_id or "").strip()
    metadata = next((model for model in REMOTE_REGISTRY if model["id"] == normalized), None)
    return str((metadata or {}).get("artifact_kind") or "classifier").strip().lower()


def registry_model_name(model_id: str) -> Optional[str]:
    """The name people know a model by, or None when the registry does not list it."""
    normalized = str(model_id or "").strip()
    metadata = next((model for model in REMOTE_REGISTRY if model["id"] == normalized), None)
    return str(metadata["name"]) if metadata else None


def is_retired_model(model_id: str) -> bool:
    """Return whether a legacy classifier is intentionally absent from the current catalog."""
    return str(model_id or "").strip() in RETIRED_CLASSIFIER_MODEL_IDS


def _configured_models_dir() -> str:
    return str(os.getenv("MODEL_DIR") or "").strip()


def _is_packaged_legacy_models_dir(path: str) -> bool:
    return os.path.abspath(path) == os.path.abspath(_PACKAGED_DEFAULT_MODEL_DIR)


def _should_prefer_persistent_models_dir(configured_dir: str) -> bool:
    return bool(configured_dir) and _is_packaged_legacy_models_dir(configured_dir) and os.path.isdir("/data")


def _resolve_models_dir() -> str:
    """Return a writable models directory for the current runtime."""
    configured_dir = _configured_models_dir()
    fallback_dir = os.path.join(os.path.dirname(__file__), "../../data/models")
    candidates = []

    if os.path.isdir("/data"):
        candidates.append(_PERSISTENT_MODELS_DIR)
    if configured_dir and not _should_prefer_persistent_models_dir(configured_dir):
        candidates.insert(0, configured_dir)
    elif configured_dir:
        # Older backend images set MODEL_DIR=/app/data/models, which writes into
        # the container filesystem instead of the mounted /data volume.
        candidates.append(configured_dir)
    candidates.append(fallback_dir)

    seen: set[str] = set()
    for candidate in candidates:
        normalized = os.path.abspath(candidate)
        if normalized in seen:
            continue
        seen.add(normalized)
        try:
            os.makedirs(normalized, exist_ok=True)
            return normalized
        except OSError:
            continue
    raise OSError("Unable to resolve a writable models directory")


def _dir_has_entries(path: str) -> bool:
    try:
        with os.scandir(path) as entries:
            return any(True for _ in entries)
    except FileNotFoundError:
        return False


def _maybe_migrate_legacy_models_dir(target_dir: str) -> None:
    configured_dir = _configured_models_dir()
    if not configured_dir or not _is_packaged_legacy_models_dir(configured_dir):
        return
    if not os.path.isdir("/data"):
        return

    legacy_dir = os.path.abspath(configured_dir)
    target_dir = os.path.abspath(target_dir)
    if legacy_dir == target_dir or not os.path.isdir(legacy_dir):
        return
    if not _dir_has_entries(legacy_dir):
        return

    os.makedirs(target_dir, exist_ok=True)

    migrated_entries: list[str] = []
    skipped_entries: list[str] = []
    try:
        with os.scandir(legacy_dir) as entries:
            for entry in entries:
                source_path = entry.path
                destination_path = os.path.join(target_dir, entry.name)
                if os.path.exists(destination_path):
                    skipped_entries.append(entry.name)
                    continue
                shutil.move(source_path, destination_path)
                migrated_entries.append(entry.name)
    except Exception:
        log.exception(
            "Failed migrating legacy model directory contents into persistent models dir",
            legacy_models_dir=legacy_dir,
            persistent_models_dir=target_dir,
            migrated_entries=migrated_entries,
            skipped_entries=skipped_entries,
        )
        raise

    if migrated_entries:
        log.warning(
            "Migrated legacy packaged model directory entries into persistent /data/models",
            legacy_models_dir=legacy_dir,
            persistent_models_dir=target_dir,
            migrated_entries=migrated_entries,
            skipped_entries=skipped_entries,
        )
    elif skipped_entries:
        log.warning(
            "Skipped legacy packaged model directory migration because all entries already exist in persistent /data/models",
            legacy_models_dir=legacy_dir,
            persistent_models_dir=target_dir,
            skipped_entries=skipped_entries,
        )


MODELS_DIR = _resolve_models_dir()
BUNDLED_MODELS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "../assets"))
_maybe_migrate_legacy_models_dir(MODELS_DIR)

_PERSISTENT_MODELS_PREFIX = _PERSISTENT_MODELS_DIR
if not MODELS_DIR.startswith(_PERSISTENT_MODELS_PREFIX):
    import warnings

    warnings.warn(
        f"Model directory resolved to '{MODELS_DIR}' which is inside the container "
        f"image filesystem. Downloaded models will be lost on container restart. "
        f"Mount a persistent volume at /data or set MODEL_DIR to a writable host path.",
        stacklevel=2,
    )


async def refresh_maps_after_install() -> None:
    """Rebuild the label maps once a model has landed.

    Never raises: this improves naming, and a naming improvement must not be
    able to report a successful download as a failure.
    """
    try:
        from app.services import label_enrichment

        await label_enrichment.refresh_model_maps()
    except Exception as error:
        log.warning("Could not refresh model maps after install", error=str(error))


class ModelDeletionError(Exception):
    """A model could not be deleted, with a reason fit to show the owner."""


class ModelManager:
    def __init__(self):
        # Ensure models directory exists
        os.makedirs(MODELS_DIR, exist_ok=True)
        self._active_model_lock = threading.Lock()
        self.active_model_id = self._load_active_model_id()
        self.active_downloads: Dict[str, tuple[DownloadProgress, datetime]] = {}
        # Crop policy is shipped with each model config. These in-memory maps
        # exist only so the owner diagnostic can compare candidate policies
        # without turning an evaluation mechanism into a persistent setting.
        self._diagnostic_crop_model_overrides: dict[str, str] = {}
        self._diagnostic_crop_source_overrides: dict[str, str] = {}
        self._activation_blocks: dict[str, dict[str, Any]] = {}
        # (model_dir, tuple(sorted(unsupported_providers))) → already-logged marker.
        # get_active_model_spec runs on every inference path; without deduping,
        # the same "unsupported inference providers" warning was emitted on
        # every detection, spamming logs and the diagnostic bundle.
        self._provider_config_warn_cache: set[tuple[str, tuple[str, ...], tuple[str, ...]]] = set()

    def _load_active_model_id(self) -> str:
        """Load the active model ID from a local config file."""
        config_path = os.path.join(MODELS_DIR, "active_model.json")
        if os.path.exists(config_path):
            try:
                with open(config_path, "r") as f:
                    data = json.load(f)
                    model_id = data.get("active_model_id", "")
                    result = str(model_id or "").strip()
                    if result:
                        return result
            except Exception:
                pass
        return self._configured_default_model_id()

    def _configured_default_model_id(self) -> str:
        """What runs when nobody has chosen a model."""
        config_default = str(getattr(settings.classification, "model", "") or "").strip()
        return config_default or "mobilenet_v2_birds"

    def _save_active_model_id(self, model_id: str):
        """Save the active model ID (thread-safe)."""
        config_path = os.path.join(MODELS_DIR, "active_model.json")
        temporary_path = f"{config_path}.tmp"
        with self._active_model_lock:
            with open(temporary_path, "w", encoding="utf-8") as handle:
                json.dump({"active_model_id": model_id}, handle)
            os.replace(temporary_path, config_path)
            self.active_model_id = model_id

    def _restore_active_model_sync(self, model_id: str) -> None:
        """Put back the selection a trial activation replaced.

        A restore returns to what was already running, so it skips the checks that guard a
        new selection. A fresh install's default is the bundled model's file name, which
        activation refuses, and going through it would leave the trial model live.
        """
        if model_id != self._configured_default_model_id():
            self._save_active_model_id(model_id)
            return
        # Nobody had chosen a model, so nothing should now claim that somebody did.
        with self._active_model_lock:
            try:
                os.remove(os.path.join(MODELS_DIR, "active_model.json"))
            except FileNotFoundError:
                pass
            self.active_model_id = model_id

    async def restore_active_model(self, model_id: str) -> None:
        await asyncio.to_thread(self._restore_active_model_sync, model_id)

    def _safe_registry_model_dir(self, model_meta: dict[str, Any]) -> Optional[str]:
        """Resolve an on-disk directory for a trusted registry model, bounded under MODELS_DIR."""
        registry_id = str(model_meta.get("id") or "").strip()
        if not registry_id or "/" in registry_id or "\\" in registry_id or registry_id in {".", ".."}:
            return None
        models_root = os.path.realpath(MODELS_DIR)
        target_dir = os.path.realpath(os.path.join(models_root, registry_id))
        try:
            if target_dir == models_root or os.path.commonpath([models_root, target_dir]) != models_root:
                return None
        except ValueError:
            return None
        return target_dir

    def is_classifier_installed(self, model_id: str) -> bool:
        """Return whether a current classifier has a complete runnable artifact on disk."""
        return self._is_classifier_installed(model_id)

    def _is_classifier_installed(self, model_id: str) -> bool:
        """Return whether a current classifier has a complete runnable artifact."""
        if is_retired_model(model_id):
            return False
        model_meta = self._get_registry_model_meta(model_id)
        if not model_meta or str(model_meta.get("artifact_kind") or "classifier") != "classifier":
            return False
        canonical_id = str(model_meta.get("id") or "").strip()
        target_dir = self._safe_registry_model_dir(model_meta)
        if target_dir is None:
            return False
        if os.path.isdir(target_dir):
            if self._is_family_model(model_meta):
                resolved = self._resolve_installed_family_variant(target_dir, model_meta)
                if not resolved:
                    return False
                complete, reason = self._family_variant_install_status(model_meta, resolved)
                if complete or reason == "catalogue_unavailable":
                    model_path = str(resolved.get("model_path") or "")
                    return not resolved.get("weights_url") or os.path.exists(f"{model_path}.data")
                return False
            complete, reason = self._model_install_status(model_meta, target_dir)
            if complete or reason == "catalogue_unavailable":
                runtime = str(model_meta.get("runtime") or "tflite")
                model_filename = self._model_filename_for_runtime(runtime)
                return not model_meta.get("weights_url") or os.path.exists(
                    os.path.join(target_dir, f"{model_filename}.data")
                )

        if canonical_id != "mobilenet_v2_birds":
            return False
        for base_dir in (MODELS_DIR, BUNDLED_MODELS_DIR):
            complete, reason = self._flat_bundled_install_status(model_meta, base_dir)
            if complete or reason == "catalogue_unavailable":
                return True
        return False

    async def reconcile_retired_model_selection(self) -> Optional[str]:
        """Move a retired saved selection to a current, installed classifier.

        ConvNeXt Large is the preferred compatibility replacement while it is
        installed. The bundled MobileNet remains the fail-safe for installations
        that never downloaded ConvNeXt. Retired model directories are preserved.
        """
        active_model_id = str(self.active_model_id or "").strip()
        configured_model_id = str(getattr(settings.classification, "model", "") or "").strip()
        if not is_retired_model(active_model_id) and not is_retired_model(configured_model_id):
            return None

        if active_model_id and not is_retired_model(active_model_id) and self._is_classifier_installed(active_model_id):
            replacement_id = active_model_id
            replacing_active_model = False
        else:
            current_config_candidate = (
                configured_model_id if configured_model_id and not is_retired_model(configured_model_id) else ""
            )
            replacement_id = next(
                (
                    candidate
                    for candidate in (
                        current_config_candidate,
                        _RETIRED_CLASSIFIER_REPLACEMENT_ID,
                        "mobilenet_v2_birds",
                    )
                    if candidate and self._is_classifier_installed(candidate)
                ),
                "mobilenet_v2_birds",
            )
            replacing_active_model = replacement_id != active_model_id

        artifact_meta = self._get_registry_model_meta(replacement_id) or {}
        recommended_provider = activation_provider_recommendation(
            replacement_id,
            artifact_sha256=artifact_meta.get("sha256"),
        )

        def select_replacement(candidate: Settings) -> None:
            candidate.classification.model = replacement_id
            if replacing_active_model:
                candidate.classification.inference_provider = recommended_provider or "auto"

        try:
            if replacing_active_model:
                await asyncio.to_thread(self._save_active_model_id, replacement_id)
            await commit_settings_change(select_replacement)
        except Exception:
            if replacing_active_model:
                try:
                    await asyncio.to_thread(self._save_active_model_id, active_model_id)
                except Exception as rollback_error:
                    log.error(
                        "Failed to restore active classifier selection after reconciliation error",
                        active_model_id=active_model_id,
                        rollback_error=str(rollback_error),
                    )
            raise

        log.warning(
            "Retired classifier selection replaced",
            active_model_id=active_model_id,
            configured_model_id=configured_model_id,
            replacement_model_id=replacement_id,
            retired_assets_preserved=True,
        )
        return replacement_id

    def _get_registry_model_meta(self, model_id: str) -> Optional[dict[str, Any]]:
        return next((m for m in REMOTE_REGISTRY if m["id"] == model_id), None)

    def _crop_detector_id_for_tier(self, tier: Optional[str] = None) -> str:
        normalized = (
            str(tier or getattr(settings.classification, "bird_crop_detector_tier", "fast") or "fast").strip().lower()
        )
        if normalized != "accurate":
            return "bird_crop_detector"
        choice = str(getattr(settings.classification, "bird_crop_accurate_detector", "") or "").strip().lower()
        return ACCURATE_CROP_DETECTOR_IDS.get(choice, DEFAULT_ACCURATE_CROP_DETECTOR_ID)

    def get_crop_detector_meta(self, tier: Optional[str] = None) -> Optional[dict[str, Any]]:
        return self._get_registry_model_meta(self._crop_detector_id_for_tier(tier))

    def _is_registry_classifier_meta(self, model_meta: dict[str, Any]) -> bool:
        if str(model_meta.get("artifact_kind") or "classifier") != "classifier":
            return False
        sha = str(model_meta.get("sha256") or "").strip()
        if not sha:
            return False
        model_id = str(model_meta.get("id") or model_meta.get("family_id") or "").strip()
        if model_id and self._get_registry_model_meta(model_id) is not None:
            return True
        from app.services.catalogue_labels import is_registry_classifier_sha256

        return is_registry_classifier_sha256(sha)

    def _model_install_status(self, model_meta: dict[str, Any], model_dir: str) -> tuple[bool, str]:
        """Return whether a classifier model directory is complete enough for runtime use."""
        runtime = str(model_meta.get("runtime") or "tflite")
        model_path = os.path.join(model_dir, self._model_filename_for_runtime(runtime))
        if not os.path.exists(model_path):
            return False, "model_missing"
        if model_meta.get("model_config_url") and not os.path.exists(os.path.join(model_dir, "model_config.json")):
            return False, "config_missing"
        if self._is_registry_classifier_meta(model_meta):
            if not _catalogue_labels_available(model_meta):
                return False, "catalogue_unavailable"
            return True, "ready"
        if not _catalogue_labels_available(model_meta) and not os.path.exists(os.path.join(model_dir, "labels.txt")):
            return False, "labels_missing"
        return True, "ready"

    def _family_variant_install_status(self, model_meta: dict[str, Any], resolved: dict[str, Any]) -> tuple[bool, str]:
        """Judge an installed family variant by the regional artifact that is on disk.

        Catalogue labels are found by artifact checksum, which only the variant carries. A
        missing sidecar does not count against it: startup repairs those in the background,
        and the registry covers loading until then.
        """
        variant_meta = self._merge_family_variant_meta(model_meta, region=str(resolved.get("resolved_region") or ""))
        return self._model_install_status(
            {**variant_meta, "model_config_url": None},
            str(Path(resolved["model_path"]).parent),
        )

    def _flat_bundled_install_status(self, model_meta: dict[str, Any], base_dir: str) -> tuple[bool, str]:
        """Judge a flat persistent or bundled `model.tflite` install without requiring a sidecar config."""
        return self._model_install_status({**model_meta, "model_config_url": None}, base_dir)

    def _is_model_install_complete(self, model_meta: dict[str, Any], model_dir: str) -> bool:
        complete, _reason = self._model_install_status(model_meta, model_dir)
        return complete

    def _build_crop_detector_spec(
        self, model_id: str, *, selected_tier: str, resolved_tier: str, reason_override: Optional[str] = None
    ) -> dict[str, Any]:
        meta = dict(self._get_registry_model_meta(model_id) or {})
        model_dir = os.path.join(MODELS_DIR, model_id)
        model_path = os.path.join(model_dir, "model.onnx")
        labels_path = os.path.join(model_dir, "labels.txt")
        config_path = os.path.join(model_dir, "model_config.json")
        installed = os.path.exists(model_path)
        healthy = installed and os.path.exists(config_path)
        # A tier fallback is only worth reporting when the artifact it fell back to
        # can actually run. Letting the override win over an unhealthy artifact
        # reports a working fallback while cropping is in fact off entirely.
        resolved_reason = "ready" if healthy else ("config_missing" if installed else "not_installed")
        return {
            "model_id": model_id,
            "artifact_kind": str(meta.get("artifact_kind") or "crop_detector"),
            "selected_tier": selected_tier,
            "resolved_tier": resolved_tier,
            "installed": installed,
            "healthy": healthy,
            "enabled_for_runtime": healthy,
            "reason": reason_override if (reason_override and healthy) else resolved_reason,
            "model_path": model_path,
            "labels_path": labels_path,
            "model_config_path": config_path,
            "metadata": meta,
        }

    def get_crop_detector_spec(self, selected_tier: Optional[str] = None) -> dict[str, Any]:
        normalized_selected_tier = (
            str(selected_tier or getattr(settings.classification, "bird_crop_detector_tier", "fast") or "fast")
            .strip()
            .lower()
        )
        if normalized_selected_tier not in {"fast", "accurate"}:
            normalized_selected_tier = "fast"

        requested_model_id = self._crop_detector_id_for_tier(normalized_selected_tier)
        requested_spec = self._build_crop_detector_spec(
            requested_model_id,
            selected_tier=normalized_selected_tier,
            resolved_tier=normalized_selected_tier,
        )
        requested_spec["chosen_model_id"] = requested_model_id
        # Whether the chosen detector's own files are here: a fallback spec reports its own
        # `installed`, which says nothing about the finder the owner chose.
        requested_spec["chosen_installed"] = requested_spec["installed"]
        if normalized_selected_tier != "accurate" or requested_spec["healthy"]:
            return requested_spec

        if requested_model_id != DEFAULT_ACCURATE_CROP_DETECTOR_ID:
            # A chosen accurate detector that is not installed yet must not drop the
            # scan to the fast detector while the default accurate one is available.
            default_spec = self._build_crop_detector_spec(
                DEFAULT_ACCURATE_CROP_DETECTOR_ID,
                selected_tier="accurate",
                resolved_tier="accurate",
                reason_override="fallback_default_accurate",
            )
            if default_spec["healthy"]:
                default_spec["chosen_model_id"] = requested_model_id
                default_spec["chosen_installed"] = requested_spec["installed"]
                return default_spec

        fallback_spec = self._build_crop_detector_spec(
            "bird_crop_detector",
            selected_tier="accurate",
            resolved_tier="fast",
            reason_override="fallback_fast",
        )
        fallback_spec["enabled_for_runtime"] = bool(fallback_spec["healthy"])
        fallback_spec["chosen_model_id"] = requested_model_id
        fallback_spec["chosen_installed"] = requested_spec["installed"]
        return fallback_spec

    def get_crop_detector_spec_by_model_id(self, model_id: str) -> dict[str, Any]:
        """Return one exact crop-detector artifact without tier fallback.

        Runtime crop generation intentionally falls from the accurate tier to the
        fast tier. Hardware validation must not: otherwise a missing or broken
        accurate model could be reported as a successful fast-model probe. This
        exact lookup is therefore the fail-closed boundary used by validation.
        """
        normalized_model_id = str(model_id or "").strip()
        meta = self._get_registry_model_meta(normalized_model_id)
        if not meta or str(meta.get("artifact_kind") or "classifier") != "crop_detector":
            raise ValueError(f"Unknown crop detector model: {normalized_model_id or '<empty>'}")
        tier = str(meta.get("tier") or "fast").strip().lower()
        if tier not in {"fast", "accurate"}:
            tier = "fast"
        return self._build_crop_detector_spec(
            normalized_model_id,
            selected_tier=tier,
            resolved_tier=tier,
        )

    def _is_family_model(self, model_meta: Optional[dict[str, Any]]) -> bool:
        return bool((model_meta or {}).get("region_variants"))

    def _resolve_region_inputs(
        self,
        *,
        country: Optional[str] = None,
        override: Optional[str] = None,
    ) -> tuple[Optional[str], Optional[str]]:
        resolved_country = settings.location.country if country is None else country
        resolved_override = settings.classification.bird_model_region_override if override is None else override
        return resolved_country, resolved_override

    def _model_filename_for_runtime(self, runtime: str) -> str:
        model_ext = ".onnx" if runtime == "onnx" else ".tflite"
        return f"model{model_ext}"

    def _normalize_crop_generator_block(self, raw_value: Any) -> dict[str, Any]:
        try:
            config = CropGeneratorConfig.model_validate(raw_value or {})
        except Exception:
            config = CropGeneratorConfig()
        return config.model_dump(exclude_none=True)

    def _get_crop_model_overrides(self) -> dict[str, str]:
        raw = self._diagnostic_crop_model_overrides
        if not isinstance(raw, dict):
            return {}
        normalized: dict[str, str] = {}
        for raw_key, raw_value in raw.items():
            key = str(raw_key or "").strip()
            if not key:
                continue
            normalized[key] = normalize_crop_model_override(raw_value)
        return normalized

    def _get_crop_source_overrides(self) -> dict[str, str]:
        raw = self._diagnostic_crop_source_overrides
        if not isinstance(raw, dict):
            return {}
        normalized: dict[str, str] = {}
        for raw_key, raw_value in raw.items():
            key = str(raw_key or "").strip()
            if not key:
                continue
            normalized[key] = normalize_crop_source_override(raw_value)
        return normalized

    def _apply_crop_overrides(self, spec: dict[str, Any]) -> dict[str, Any]:
        merged = dict(spec)
        crop_generator = self._normalize_crop_generator_block(merged.get("crop_generator"))

        model_id = str(merged.get("model_id") or merged.get("id") or "").strip()
        family_id = str(merged.get("family_id") or model_id or "").strip()
        resolved_region = str(merged.get("resolved_region") or merged.get("region_scope") or "").strip()
        variant_id = f"{family_id}.{resolved_region}" if family_id and resolved_region else ""

        model_overrides = self._get_crop_model_overrides()
        source_overrides = self._get_crop_source_overrides()

        family_crop_override = model_overrides.get(family_id) or model_overrides.get(model_id) or "default"
        variant_crop_override = model_overrides.get(variant_id, "default") if variant_id else "default"
        effective_crop_override = variant_crop_override if variant_crop_override != "default" else family_crop_override
        if effective_crop_override == "on":
            crop_generator["enabled"] = True
        elif effective_crop_override == "off":
            crop_generator["enabled"] = False

        family_source_override = source_overrides.get(family_id) or source_overrides.get(model_id) or "default"
        variant_source_override = source_overrides.get(variant_id, "default") if variant_id else "default"
        effective_source_override = (
            variant_source_override if variant_source_override != "default" else family_source_override
        )
        if effective_source_override != "default":
            crop_generator["source_preference"] = effective_source_override

        merged["crop_generator"] = self._normalize_crop_generator_block(crop_generator)
        return merged

    def _merge_family_variant_meta(
        self,
        model_meta: dict[str, Any],
        *,
        region: str,
    ) -> dict[str, Any]:
        variant = dict((model_meta.get("region_variants") or {}).get(region) or {})
        merged = dict(model_meta)
        merged.update(variant)
        merged["resolved_region"] = region
        merged["family_id"] = model_meta.get("family_id") or model_meta.get("id")
        merged["runtime"] = variant.get("runtime", model_meta.get("runtime", "tflite"))
        merged["file_size_mb"] = float(variant.get("file_size_mb", model_meta.get("file_size_mb", 0.0)) or 0.0)
        merged["input_size"] = int(variant.get("input_size", model_meta.get("input_size", 224)) or 224)
        merged["preprocessing"] = dict(variant.get("preprocessing") or model_meta.get("preprocessing") or {})
        merged["label_grouping"] = dict(variant.get("label_grouping") or model_meta.get("label_grouping") or {})
        merged["supported_inference_providers"] = list(
            variant.get("supported_inference_providers") or model_meta.get("supported_inference_providers") or []
        )
        merged["candidate_inference_providers"] = list(
            variant.get("candidate_inference_providers")
            or model_meta.get("candidate_inference_providers")
            or merged["supported_inference_providers"]
        )
        if "crop_generator" in variant:
            merged["crop_generator"] = self._normalize_crop_generator_block(variant.get("crop_generator"))
        else:
            merged["crop_generator"] = self._normalize_crop_generator_block(model_meta.get("crop_generator"))
        merged["download_url"] = variant.get("download_url", model_meta.get("download_url"))
        merged["weights_url"] = variant.get("weights_url", model_meta.get("weights_url"))
        merged["labels_url"] = variant.get("labels_url", model_meta.get("labels_url"))
        merged["model_config_url"] = variant.get("model_config_url", model_meta.get("model_config_url"))
        return merged

    def _build_model_config_payload(self, model_meta: dict[str, Any]) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model_id": str(model_meta.get("id") or model_meta.get("family_id") or ""),
            "runtime": str(model_meta.get("runtime") or "tflite"),
            "input_size": int(model_meta.get("input_size", 224) or 224),
            "preprocessing": dict(model_meta.get("preprocessing") or {}),
            "label_grouping": dict(model_meta.get("label_grouping") or {}),
            "supported_inference_providers": list(model_meta.get("supported_inference_providers") or []),
            "candidate_inference_providers": list(
                model_meta.get("candidate_inference_providers") or model_meta.get("supported_inference_providers") or []
            ),
            "crop_generator": self._normalize_crop_generator_block(model_meta.get("crop_generator")),
        }
        for checksum_key in ("sha256", "labels_sha256", "weights_sha256"):
            checksum_value = str(model_meta.get(checksum_key) or "").strip()
            if checksum_value:
                payload[checksum_key] = checksum_value
        detector = model_meta.get("detector")
        if isinstance(detector, dict) and detector:
            payload["detector"] = dict(detector)
        region_scope = str(model_meta.get("region_scope") or "").strip()
        if region_scope:
            payload["region_scope"] = region_scope
        return payload

    def _write_model_config_payload(self, staged_dir: str, payload: dict[str, Any]) -> None:
        config_path = os.path.join(staged_dir, "model_config.json")
        with open(config_path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, sort_keys=True)
            handle.write("\n")

    def _load_installed_model_config(self, model_dir: str) -> dict[str, Any]:
        config_path = os.path.join(model_dir, "model_config.json")
        if not os.path.exists(config_path):
            return {}
        try:
            with open(config_path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            return data if isinstance(data, dict) else {}
        except Exception as exc:
            log.warning("Failed to load installed model config", model_dir=model_dir, error=str(exc))
            return {}

    def _reconcile_installed_inference_providers(
        self,
        *,
        installed_providers: list[Any],
        registry_providers: list[Any],
        registry_candidate_providers: list[Any] | None = None,
        model_dir: str,
    ) -> tuple[list[str], list[str]]:
        """Apply the current registry's provider policy to an installed model.

        Release sidecars are copied into persistent storage and can outlive the
        application version that downloaded them.  They are useful artifact
        metadata, but they must neither re-enable a provider the current registry
        removed nor hide a provider validated by a newer release.  The registry is
        therefore authoritative whenever it declares a provider list; differences
        remain visible as one deduplicated operator warning until the sidecar is
        refreshed.
        """
        allowed_registry: list[str] = []
        allowed_registry_set: set[str] = set()
        for provider in registry_providers:
            normalized = str(provider or "").strip().lower()
            if not normalized or normalized in allowed_registry_set:
                continue
            allowed_registry.append(normalized)
            allowed_registry_set.add(normalized)

        installed_normalized: list[str] = []
        seen_installed: set[str] = set()
        for provider in installed_providers:
            normalized = str(provider or "").strip().lower()
            if not normalized or normalized in seen_installed:
                continue
            installed_normalized.append(normalized)
            seen_installed.add(normalized)

        if not allowed_registry:
            return installed_normalized, []

        candidate_set = {
            str(provider or "").strip().lower()
            for provider in (registry_candidate_providers or registry_providers)
            if str(provider or "").strip()
        }
        unsupported = [
            provider
            for provider in installed_normalized
            if provider not in allowed_registry_set and provider not in candidate_set
        ]
        missing = [provider for provider in allowed_registry if provider not in seen_installed]

        if not unsupported and not missing:
            return allowed_registry, []

        changes: list[str] = []
        if unsupported:
            changes.append(f"removed: {', '.join(unsupported)}")
        if missing:
            changes.append(f"added: {', '.join(missing)}")
        warning = (
            "Installed model_config.json provider metadata is stale; current registry policy was applied "
            f"({'; '.join(changes)})."
        )
        warn_key = (model_dir, tuple(sorted(unsupported)), tuple(sorted(missing)))
        already_warned = warn_key in self._provider_config_warn_cache
        if not already_warned:
            self._provider_config_warn_cache.add(warn_key)
            log.warning(
                "Installed model provider metadata differs from current registry; applying registry policy",
                model_dir=model_dir,
                unsupported_providers=unsupported,
                missing_providers=missing,
                registry_supported_providers=allowed_registry,
            )
        return allowed_registry, [warning]

    def _apply_installed_model_config(
        self,
        spec: dict[str, Any],
        *,
        model_dir: str,
    ) -> dict[str, Any]:
        config = self._load_installed_model_config(model_dir)
        if not config:
            return spec

        merged = dict(spec)
        merged["model_config_path"] = os.path.join(model_dir, "model_config.json")
        model_config_warnings = list(merged.get("model_config_warnings") or [])
        runtime = config.get("runtime")
        if isinstance(runtime, str) and runtime.strip():
            merged["runtime"] = runtime.strip()
        input_size = config.get("input_size")
        if input_size is not None:
            try:
                merged["input_size"] = int(input_size)
            except (TypeError, ValueError):
                log.warning(
                    "Ignoring invalid input_size in installed model config", model_dir=model_dir, value=input_size
                )
        preprocessing = dict(spec.get("preprocessing") or {})
        raw_preprocessing = config.get("preprocessing")
        if isinstance(raw_preprocessing, dict):
            preprocessing.update(raw_preprocessing)
        elif raw_preprocessing is not None:
            log.warning("Ignoring invalid preprocessing block in installed model config", model_dir=model_dir)
        merged["preprocessing"] = preprocessing
        label_grouping = dict(spec.get("label_grouping") or {})
        raw_label_grouping = config.get("label_grouping")
        if isinstance(raw_label_grouping, dict):
            label_grouping.update(raw_label_grouping)
        elif raw_label_grouping is not None:
            log.warning("Ignoring invalid label_grouping block in installed model config", model_dir=model_dir)
        merged["label_grouping"] = label_grouping
        # Crop policy is application-owned and empirically selected per model.
        # Installed sidecars may be stale after an application update, so they
        # must not override the current registry policy.
        crop_generator = self._normalize_crop_generator_block(spec.get("crop_generator"))
        raw_crop_generator = config.get("crop_generator")
        if raw_crop_generator is not None and not isinstance(raw_crop_generator, dict):
            log.warning("Ignoring invalid crop_generator block in installed model config", model_dir=model_dir)
        merged["crop_generator"] = self._normalize_crop_generator_block(crop_generator)
        providers = config.get("supported_inference_providers")
        if isinstance(providers, list) and providers:
            registry_provider_set = {
                str(provider or "").strip().lower()
                for provider in (spec.get("supported_inference_providers") or [])
                if str(provider or "").strip()
            }
            registry_candidate_set = {
                str(provider or "").strip().lower()
                for provider in (
                    spec.get("candidate_inference_providers") or spec.get("supported_inference_providers") or []
                )
                if str(provider or "").strip()
            }
            registry_unsupported_providers: list[str] = []
            seen_registry_unsupported: set[str] = set()
            for provider in providers:
                normalized = str(provider or "").strip().lower()
                if (
                    not normalized
                    or normalized in registry_provider_set
                    or normalized in registry_candidate_set
                    or normalized in seen_registry_unsupported
                ):
                    continue
                registry_unsupported_providers.append(normalized)
                seen_registry_unsupported.add(normalized)
            reconciled_providers, provider_warnings = self._reconcile_installed_inference_providers(
                installed_providers=providers,
                registry_providers=list(spec.get("supported_inference_providers") or []),
                registry_candidate_providers=list(
                    spec.get("candidate_inference_providers") or spec.get("supported_inference_providers") or []
                ),
                model_dir=model_dir,
            )
            if reconciled_providers:
                merged["supported_inference_providers"] = reconciled_providers
            if provider_warnings:
                registry_missing_providers = [
                    provider
                    for provider in reconciled_providers
                    if provider
                    not in {str(installed_provider or "").strip().lower() for installed_provider in providers}
                ]
                model_config_warnings.extend(provider_warnings)
                merged["model_config_provider_warnings"] = list(provider_warnings)
                merged["model_config_registry_unsupported_providers"] = registry_unsupported_providers
                merged["model_config_registry_missing_providers"] = registry_missing_providers
        if model_config_warnings:
            merged["model_config_warnings"] = model_config_warnings
        return merged

    def _resolve_family_variant_meta(
        self,
        model_meta: dict[str, Any],
        *,
        country: Optional[str] = None,
        override: Optional[str] = None,
    ) -> dict[str, Any]:
        country, override = self._resolve_region_inputs(country=country, override=override)
        variants = model_meta.get("region_variants") or {}
        effective_region = resolve_bird_model_region(country=country, override=override)
        selected_region = effective_region if effective_region in variants else None
        if selected_region is None:
            default_region = str(model_meta.get("default_region") or "").strip()
            if default_region in variants:
                selected_region = default_region
        if selected_region is None and variants:
            selected_region = next(iter(variants.keys()))
        if selected_region is None:
            return dict(model_meta)
        return self._merge_family_variant_meta(model_meta, region=selected_region)

    def _resolve_installed_family_variant(
        self,
        target_dir: str,
        model_meta: dict[str, Any],
        *,
        country: Optional[str] = None,
        override: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        variants = model_meta.get("region_variants") or {}
        preferred = self._resolve_family_variant_meta(model_meta, country=country, override=override)
        candidate_regions: list[str] = []
        preferred_region = str(preferred.get("resolved_region") or "").strip()
        if preferred_region:
            candidate_regions.append(preferred_region)
        default_region = str(model_meta.get("default_region") or "").strip()
        if default_region and default_region not in candidate_regions:
            candidate_regions.append(default_region)
        for region in variants.keys():
            if region not in candidate_regions:
                candidate_regions.append(region)

        for region in candidate_regions:
            merged = self._merge_family_variant_meta(model_meta, region=region)
            variant_dir = os.path.join(target_dir, region)
            model_path = os.path.join(
                variant_dir, self._model_filename_for_runtime(str(merged.get("runtime") or "tflite"))
            )
            labels_path = os.path.join(variant_dir, "labels.txt")
            if os.path.exists(model_path):
                spec = {
                    "model_id": str(model_meta.get("id") or model_meta.get("family_id") or ""),
                    "family_id": str(
                        merged.get("family_id") or model_meta.get("family_id") or model_meta.get("id") or ""
                    ),
                    "model_path": model_path,
                    "labels_path": labels_path,
                    "input_size": int(merged.get("input_size", 224) or 224),
                    "preprocessing": dict(merged.get("preprocessing") or {}),
                    "runtime": str(merged.get("runtime") or "tflite"),
                    "label_grouping": dict(merged.get("label_grouping") or {}),
                    "supported_inference_providers": list(merged.get("supported_inference_providers") or []),
                    "candidate_inference_providers": list(
                        merged.get("candidate_inference_providers") or merged.get("supported_inference_providers") or []
                    ),
                    "recommended_threshold": float(merged.get("recommended_threshold", 0.65) or 0.65),
                    "weights_url": merged.get("weights_url"),
                    "weights_sha256": merged.get("weights_sha256"),
                    "resolved_region": region,
                    "model_config_url": merged.get("model_config_url"),
                    "artifact_sha256": merged.get("sha256"),
                    "crop_generator": self._normalize_crop_generator_block(merged.get("crop_generator")),
                }
                return self._apply_crop_overrides(self._apply_installed_model_config(spec, model_dir=variant_dir))
        return None

    def get_model_spec(
        self,
        model_id: str,
        *,
        country: Optional[str] = None,
        override: Optional[str] = None,
    ) -> dict[str, Any] | None:
        """Resolve an installed model's runnable spec without mutating active_model_id.

        Returns None when the requested model is retired, not a classifier, or not
        completely installed on disk.
        """
        normalized_id = str(model_id or "").strip()
        if not normalized_id:
            return None
        if normalized_id.lower() == "model.tflite":
            normalized_id = "mobilenet_v2_birds"
        if is_retired_model(normalized_id):
            return None

        model_meta = self._get_registry_model_meta(normalized_id)
        if not model_meta:
            return None
        if str(model_meta.get("artifact_kind") or "classifier") != "classifier":
            return None

        canonical_id = str(model_meta.get("id") or "").strip()
        target_dir = self._safe_registry_model_dir(model_meta)
        if target_dir is None:
            return None

        if self._is_family_model(model_meta):
            resolved = self._resolve_installed_family_variant(
                target_dir,
                model_meta,
                country=country,
                override=override,
            )
            if resolved:
                resolved["model_id"] = canonical_id
                return resolved
            return None

        runtime = str(model_meta.get("runtime", "tflite") or "tflite")
        model_path = os.path.join(target_dir, self._model_filename_for_runtime(runtime))
        labels_path = os.path.join(target_dir, "labels.txt")
        complete, reason = self._model_install_status(model_meta, target_dir)
        if complete or reason == "catalogue_unavailable":
            spec = {
                "model_id": canonical_id,
                "model_path": model_path,
                "labels_path": labels_path,
                "input_size": int(model_meta.get("input_size", 224) or 224),
                "preprocessing": dict(model_meta.get("preprocessing") or {}),
                "runtime": runtime,
                "label_grouping": dict(model_meta.get("label_grouping") or {}),
                "supported_inference_providers": list(model_meta.get("supported_inference_providers") or []),
                "candidate_inference_providers": list(
                    model_meta.get("candidate_inference_providers")
                    or model_meta.get("supported_inference_providers")
                    or []
                ),
                "recommended_threshold": float(model_meta.get("recommended_threshold", 0.65) or 0.65),
                "weights_url": model_meta.get("weights_url"),
                "weights_sha256": model_meta.get("weights_sha256"),
                "model_config_url": model_meta.get("model_config_url"),
                "artifact_sha256": model_meta.get("sha256"),
                "crop_generator": self._normalize_crop_generator_block(model_meta.get("crop_generator")),
            }
            return self._apply_crop_overrides(self._apply_installed_model_config(spec, model_dir=target_dir))

        if canonical_id == "mobilenet_v2_birds":
            for base_dir in (MODELS_DIR, BUNDLED_MODELS_DIR):
                bundled_model_path = os.path.join(base_dir, "model.tflite")
                bundled_labels_path = os.path.join(base_dir, "labels.txt")
                complete, reason = self._flat_bundled_install_status(model_meta, base_dir)
                if complete or reason == "catalogue_unavailable":
                    bundled_spec = {
                        "model_id": "mobilenet_v2_birds",
                        "model_path": bundled_model_path,
                        "labels_path": bundled_labels_path,
                        "input_size": int(model_meta.get("input_size", 224) or 224),
                        "preprocessing": dict(model_meta.get("preprocessing") or {}),
                        "runtime": "tflite",
                        "label_grouping": dict(model_meta.get("label_grouping") or {}),
                        "supported_inference_providers": list(
                            model_meta.get("supported_inference_providers") or ["cpu"]
                        ),
                        "candidate_inference_providers": list(
                            model_meta.get("candidate_inference_providers")
                            or model_meta.get("supported_inference_providers")
                            or ["cpu"]
                        ),
                        "recommended_threshold": float(model_meta.get("recommended_threshold", 0.70) or 0.70),
                        "weights_url": None,
                        "model_config_url": model_meta.get("model_config_url"),
                        "artifact_sha256": model_meta.get("sha256"),
                        "crop_generator": self._normalize_crop_generator_block(model_meta.get("crop_generator")),
                    }
                    return self._apply_crop_overrides(
                        self._apply_installed_model_config(bundled_spec, model_dir=base_dir)
                    )

        return None

    def get_active_model_spec(
        self,
        *,
        country: Optional[str] = None,
        override: Optional[str] = None,
    ) -> dict[str, Any]:
        model_id = self.active_model_id
        model_meta = self._get_registry_model_meta(model_id)
        target_dir = os.path.join(MODELS_DIR, model_id)

        if model_meta and self._is_family_model(model_meta):
            resolved = self._resolve_installed_family_variant(
                target_dir,
                model_meta,
                country=country,
                override=override,
            )
            if resolved:
                resolved["model_id"] = model_id
                return resolved

        if model_meta:
            runtime = str(model_meta.get("runtime", "tflite") or "tflite")
            model_path = os.path.join(target_dir, self._model_filename_for_runtime(runtime))
            labels_path = os.path.join(target_dir, "labels.txt")
            complete, reason = self._model_install_status(model_meta, target_dir)
            if complete or reason == "catalogue_unavailable":
                spec = {
                    "model_id": model_id,
                    "model_path": model_path,
                    "labels_path": labels_path,
                    "input_size": int(model_meta.get("input_size", 224) or 224),
                    "preprocessing": dict(model_meta.get("preprocessing") or {}),
                    "runtime": runtime,
                    "label_grouping": dict(model_meta.get("label_grouping") or {}),
                    "supported_inference_providers": list(model_meta.get("supported_inference_providers") or []),
                    "candidate_inference_providers": list(
                        model_meta.get("candidate_inference_providers")
                        or model_meta.get("supported_inference_providers")
                        or []
                    ),
                    "recommended_threshold": float(model_meta.get("recommended_threshold", 0.65) or 0.65),
                    "weights_url": model_meta.get("weights_url"),
                    "weights_sha256": model_meta.get("weights_sha256"),
                    "model_config_url": model_meta.get("model_config_url"),
                    "artifact_sha256": model_meta.get("sha256"),
                    "crop_generator": self._normalize_crop_generator_block(model_meta.get("crop_generator")),
                }
                return self._apply_crop_overrides(self._apply_installed_model_config(spec, model_dir=target_dir))
            if os.path.exists(model_path):
                log.warning(
                    "Active model install is incomplete, falling back to bundled TFLite model",
                    active_model_id=model_id,
                    reason=reason,
                    model_dir=target_dir,
                )

        log.warning(
            "Active model not found in registry or on disk, falling back to bundled TFLite model",
            active_model_id=model_id,
        )
        fallback_meta = self._get_registry_model_meta("mobilenet_v2_birds") or {}
        fallback_spec = {
            "model_id": "mobilenet_v2_birds",
            "model_path": os.path.join(BUNDLED_MODELS_DIR, "model.tflite"),
            "labels_path": os.path.join(BUNDLED_MODELS_DIR, "labels.txt"),
            "input_size": int(fallback_meta.get("input_size", 224) or 224),
            "preprocessing": dict(fallback_meta.get("preprocessing") or {}),
            "runtime": "tflite",
            "label_grouping": dict(fallback_meta.get("label_grouping") or {}),
            "supported_inference_providers": list(fallback_meta.get("supported_inference_providers") or ["cpu"]),
            "candidate_inference_providers": list(
                fallback_meta.get("candidate_inference_providers")
                or fallback_meta.get("supported_inference_providers")
                or ["cpu"]
            ),
            "recommended_threshold": float(fallback_meta.get("recommended_threshold", 0.70) or 0.70),
            "weights_url": None,
            "model_config_url": fallback_meta.get("model_config_url"),
            "artifact_sha256": fallback_meta.get("sha256"),
            "crop_generator": self._normalize_crop_generator_block(fallback_meta.get("crop_generator")),
        }
        return self._apply_crop_overrides(
            self._apply_installed_model_config(fallback_spec, model_dir=BUNDLED_MODELS_DIR)
        )

    async def list_available_models(self) -> List[ModelMetadata]:
        """Fetch list of available models from remote registry."""
        resolved_models: list[ModelMetadata] = []
        for model in sorted(REMOTE_REGISTRY, key=lambda item: item.get("sort_order", 0)):
            payload = self._resolve_family_variant_meta(model) if self._is_family_model(model) else dict(model)
            payload = self._apply_crop_overrides(payload)
            resolved_models.append(ModelMetadata(**payload))
        return resolved_models

    async def get_resolved_bird_model_families(
        self,
        *,
        country: str | None,
        override: str | None,
    ) -> dict[str, dict]:
        available = await self.list_available_models()
        by_id = {model.id: model for model in available}
        effective_region = resolve_bird_model_region(country=country, override=override)
        selection_source = "manual" if (override or "auto").strip().lower() != "auto" else "auto"

        resolved: dict[str, dict] = {}
        for family_id in ("small_birds", "medium_birds"):
            family = by_id.get(family_id)
            if not family:
                continue
            region_variants = family.region_variants or {}
            variant = region_variants.get(effective_region) or region_variants.get(family.default_region or "") or {}
            resolved[family_id] = {
                "effective_region": effective_region,
                "selection_source": selection_source,
                "family_id": family.id,
                "variant": variant,
            }
        return resolved

    async def list_installed_models(self) -> List[InstalledModel]:
        """List models currently present in the models directory or bundled assets."""
        available = await self.list_available_models()
        return await asyncio.to_thread(self._list_installed_models_sync, available)

    def _list_installed_models_sync(self, available: List[ModelMetadata]) -> List[InstalledModel]:
        installed: List[InstalledModel] = []
        available_map = {m.id: m for m in available}

        # Paths to check
        paths_to_check = [MODELS_DIR]

        # Add bundled assets path
        # backend/app/services/model_manager.py -> backend/app/assets
        assets_dir = BUNDLED_MODELS_DIR
        if os.path.exists(assets_dir):
            paths_to_check.append(assets_dir)

        seen_ids = set()

        # Helper to check a directory for models
        def check_dir(base_dir, is_bundled=False):
            if not os.path.exists(base_dir):
                return

            # Check for directory-based models (e.g. /data/models/mobilenet_v2_birds/)
            for item in os.listdir(base_dir):
                if item in seen_ids:
                    continue
                if is_retired_model(item):
                    continue

                model_dir = os.path.join(base_dir, item)
                if os.path.isdir(model_dir):
                    metadata = available_map.get(item)
                    if metadata and self._is_family_model(metadata.model_dump()):
                        resolved = self._resolve_installed_family_variant(
                            model_dir,
                            metadata.model_dump(),
                        )
                        if resolved:
                            ready, reason = self._family_variant_install_status(metadata.model_dump(), resolved)
                            installed.append(
                                InstalledModel(
                                    id=item,
                                    path=str(resolved["model_path"]),
                                    labels_path=str(resolved["labels_path"]),
                                    is_active=(item == self.active_model_id),
                                    ready=ready,
                                    reason=reason,
                                    metadata=metadata,
                                )
                            )
                            seen_ids.add(item)
                            continue

                    tflite_path = os.path.join(model_dir, "model.tflite")
                    onnx_path = os.path.join(model_dir, "model.onnx")
                    labels_path = os.path.join(model_dir, "labels.txt")

                    if os.path.exists(tflite_path) or os.path.exists(onnx_path):
                        ready = True
                        reason = "ready"
                        if metadata:
                            ready, reason = self._model_install_status(metadata.model_dump(), model_dir)
                        installed.append(
                            InstalledModel(
                                id=item,
                                path=tflite_path if os.path.exists(tflite_path) else onnx_path,
                                labels_path=labels_path,
                                is_active=(item == self.active_model_id),
                                ready=ready,
                                reason=reason,
                                bundled=is_bundled,
                                metadata=metadata,
                            )
                        )
                        seen_ids.add(item)

            # Check for flat-file models (legacy/bundled structure: /assets/model.tflite)
            # We map "model.tflite" in root of assets to the default ID "mobilenet_v2_birds"
            default_id = "mobilenet_v2_birds"
            if default_id not in seen_ids:
                flat_model = os.path.join(base_dir, "model.tflite")
                flat_labels = os.path.join(base_dir, "labels.txt")

                if os.path.exists(flat_model):
                    metadata = available_map.get(default_id)
                    ready = True
                    reason = "ready"
                    if metadata:
                        ready, reason = self._flat_bundled_install_status(metadata.model_dump(), base_dir)
                    installed.append(
                        InstalledModel(
                            id=default_id,
                            path=flat_model,
                            labels_path=flat_labels,
                            is_active=(default_id == self.active_model_id),
                            ready=ready,
                            reason=reason,
                            bundled=is_bundled,
                            metadata=metadata,
                        )
                    )
                    seen_ids.add(default_id)

        # Check persistent storage first (overrides bundled)
        check_dir(MODELS_DIR)
        persistent_ids = set(seen_ids)

        # Check bundled assets. Anything discovered only here ships with the image
        # and is grandfathered past the selection gate — the default must always run.
        check_dir(assets_dir, is_bundled=True)
        bundled_ids = seen_ids - persistent_ids

        # Post-install selection gate: mark each model validated / unvalidated for
        # this host so the API and UI can block activation of never-validated models.
        for model in installed:
            validated, reason = is_model_validated(
                model.id,
                active_model_id=self.active_model_id,
                bundled_ids=bundled_ids,
                artifact_sha256=(model.metadata.sha256 if model.metadata else None),
            )
            model.validated = validated
            model.validation_reason = reason
            artifact_sha256 = model.metadata.sha256 if model.metadata else None
            model.validated_inference_providers = host_eligible_providers(
                model.id,
                artifact_sha256=artifact_sha256,
            )
            model.provider_preference_order = host_provider_preference_order(
                model.id,
                artifact_sha256=artifact_sha256,
            )
            model.preferred_inference_provider = (
                model.provider_preference_order[0]
                if model.provider_preference_order
                else activation_provider_recommendation(
                    model.id,
                    artifact_sha256=artifact_sha256,
                )
            )

        return installed

    def _cleanup_downloads(self):
        """Remove completed or error downloads older than 10 minutes."""
        now = datetime.now()
        to_remove = []
        for model_id, (_, timestamp) in self.active_downloads.items():
            if (now - timestamp).total_seconds() > 600:  # 10 minutes
                to_remove.append(model_id)

        for model_id in to_remove:
            del self.active_downloads[model_id]

    def delete_installed_model(self, model_id: str, *, active_model_id: Optional[str] = None) -> int:
        """Delete an installed model's files. Returns the bytes reclaimed.

        Irreversible: the model must be downloaded again to come back. The
        caller is responsible for saying so before calling.
        """
        candidate = str(model_id or "").strip().strip("/")
        if not candidate or candidate in {".", ".."}:
            raise ModelDeletionError("A model id is required.")

        models_root = os.path.realpath(MODELS_DIR)
        target = os.path.realpath(os.path.join(models_root, candidate))

        # `os.path.realpath` resolves `..` and symlinks, so this single check
        # covers traversal and a model directory that points somewhere else.
        if target == models_root or os.path.commonpath([models_root, target]) != models_root:
            raise ModelDeletionError("That model id is not inside the models directory.")
        if os.path.islink(os.path.join(models_root, candidate)):
            raise ModelDeletionError("That model is a link, so it was not followed.")
        if not os.path.isdir(target):
            raise ModelDeletionError(f"{candidate} is not installed.")

        active = active_model_id if active_model_id is not None else self.active_model_id
        if candidate == str(active or "").strip():
            raise ModelDeletionError("That model is active. Activate a different model before deleting this one.")
        if self.get_download_status(candidate) is not None:
            raise ModelDeletionError("That model is downloading. Wait for it to finish before deleting it.")

        freed = _directory_size_bytes(target)
        shutil.rmtree(target)
        _remove_empty_family_dir(os.path.dirname(target), models_root)
        # The compile cache keys blobs by opaque model hashes, so the deleted
        # model's kernels cannot be reclaimed individually — clear it all and
        # let the surviving models recompile once into a fresh cache.
        cache_freed = clear_openvino_cache(resolve_openvino_cache_dir())
        log.info(
            "Deleted installed model",
            model_id=candidate,
            bytes_freed=freed,
            compile_cache_bytes_freed=cache_freed,
        )
        return freed

    def get_download_status(self, model_id: str) -> Optional[DownloadProgress]:
        self._cleanup_downloads()
        status_tuple = self.active_downloads.get(model_id)
        return status_tuple[0] if status_tuple else None

    def _update_download_status(self, model_id: str, progress: DownloadProgress) -> None:
        self.active_downloads[model_id] = (progress, datetime.now())

    def _build_download_progress(self, phase: str, downloaded: int, total: int, *, has_weights: bool = True) -> float:
        if phase == "model":
            start, end = 0.0, (80.0 if has_weights else 98.0)
        elif phase == "weights":
            start, end = 80.0, 98.0
        elif phase == "labels":
            return 99.0
        else:
            raise ValueError(f"Unknown download phase: {phase}")

        if total <= 0:
            return start

        fraction = max(0.0, min(1.0, downloaded / total))
        return start + ((end - start) * fraction)

    def _create_staging_dir(self, model_id: str) -> str:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        staged_dir = os.path.join(MODELS_DIR, f".{model_id}.download-{stamp}")
        os.makedirs(staged_dir, exist_ok=False)
        return staged_dir

    @staticmethod
    def _verify_checksum(file_path: str, expected_sha256: str) -> None:
        """Verify a file's SHA-256 digest matches the expected value.

        Raises RuntimeError on mismatch. Uses 64 KB chunks to avoid loading
        large model files fully into memory.
        """
        h = hashlib.sha256()
        with open(file_path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        actual = h.hexdigest()
        if actual != expected_sha256.lower():
            raise RuntimeError(
                f"Checksum mismatch for {os.path.basename(file_path)}: expected {expected_sha256.lower()}, got {actual}"
            )

    def _validate_download_payload(self, model_meta: dict, staged_dir: str, model_filename: str) -> None:
        catalogue_backed = _catalogue_labels_available(model_meta)
        required_files = [model_filename]
        if not catalogue_backed:
            required_files.append("labels.txt")
        if model_meta.get("runtime") == "onnx" and model_meta.get("weights_url"):
            required_files.append(f"{model_filename}.data")
        if model_meta.get("model_config_url"):
            required_files.append("model_config.json")

        missing = [name for name in required_files if not os.path.exists(os.path.join(staged_dir, name))]
        if missing:
            missing_csv = ", ".join(missing)
            raise RuntimeError(f"Downloaded model payload is missing required files: {missing_csv}")

        # Build checksum map starting from registry values, then layer in values
        # from the downloaded model_config.json. Config-file values take precedence
        # so that model refreshes on the release page are reflected without a code deploy.
        checksums: dict[str, str | None] = {
            "sha256": model_meta.get("sha256"),
            "labels_sha256": model_meta.get("labels_sha256"),
            "weights_sha256": model_meta.get("weights_sha256"),
        }
        config_path = os.path.join(staged_dir, "model_config.json")
        if os.path.exists(config_path):
            try:
                with open(config_path) as f:
                    config_data = json.load(f)
                for key in ("sha256", "labels_sha256", "weights_sha256"):
                    if config_data.get(key) and not catalogue_backed:
                        checksums[key] = config_data[key]
            except Exception as exc:
                log.warning("Could not read checksums from model_config.json", error=str(exc))

        checksum_map = {
            model_filename: checksums["sha256"],
            "labels.txt": checksums["labels_sha256"],
            f"{model_filename}.data": checksums["weights_sha256"],
        }
        for filename, expected in checksum_map.items():
            file_path = os.path.join(staged_dir, filename)
            if not os.path.exists(file_path):
                continue
            if expected:
                log.info("Verifying checksum", filename=filename)
                self._verify_checksum(file_path, expected)
                log.info("Checksum verified", filename=filename)
            else:
                log.warning(
                    "No checksum configured for downloaded file — integrity not verified",
                    filename=filename,
                    model_id=model_meta.get("id"),
                )

    @staticmethod
    def _rename_or_move(src: str, dst: str) -> None:
        """Rename src to dst, falling back to copy+delete on cross-device (EXDEV) errors."""
        try:
            os.rename(src, dst)
        except OSError as exc:
            if exc.errno != errno.EXDEV:
                raise
            try:
                shutil.copytree(src, dst)
            except Exception:
                shutil.rmtree(dst, ignore_errors=True)  # remove partial copy so caller can roll back
                raise
            shutil.rmtree(src, ignore_errors=True)

    def _swap_model_dirs(self, staged_dir: str, target_dir: str) -> None:
        had_existing = os.path.isdir(target_dir)
        backup_dir = f"{target_dir}.backup-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ')}"

        if had_existing:
            self._rename_or_move(target_dir, backup_dir)

        try:
            self._rename_or_move(staged_dir, target_dir)
        except Exception:
            if had_existing and os.path.isdir(backup_dir) and not os.path.exists(target_dir):
                try:
                    self._rename_or_move(backup_dir, target_dir)
                except Exception as rollback_error:
                    log.error(
                        "Failed to rollback model directory after swap error",
                        target_dir=target_dir,
                        backup_dir=backup_dir,
                        rollback_error=str(rollback_error),
                    )
            raise
        else:
            if had_existing and os.path.isdir(backup_dir):
                shutil.rmtree(backup_dir, ignore_errors=True)

    def _scale_progress(self, value: float, *, start: float, end: float) -> float:
        clamped = max(0.0, min(100.0, float(value)))
        return start + ((end - start) * (clamped / 100.0))

    async def _download_payload_to_dir(
        self,
        *,
        client: httpx.AsyncClient,
        model_meta: dict[str, Any],
        staged_dir: str,
        progress: DownloadProgress,
        progress_model_id: str,
        progress_start: float,
        progress_end: float,
    ) -> None:
        runtime = str(model_meta.get("runtime", "tflite") or "tflite")
        model_filename = self._model_filename_for_runtime(runtime)
        has_weights = runtime == "onnx" and bool(model_meta.get("weights_url"))
        catalogue_backed = await asyncio.to_thread(_catalogue_labels_available, model_meta)
        if not catalogue_backed and not model_meta.get("labels_url"):
            raise RuntimeError(
                "Model output mapping is unavailable in the species catalogue; update the application first"
            )

        # 1. Download model file
        log.info("Downloading model", url=model_meta["download_url"], runtime=runtime, staged_dir=staged_dir)
        async with client.stream("GET", model_meta["download_url"], follow_redirects=True) as response:
            response.raise_for_status()
            total_header = response.headers.get("content-length")
            total = int(total_header) if total_header else 0
            downloaded = 0
            async with aiofiles.open(os.path.join(staged_dir, model_filename), "wb") as f:
                async for chunk in response.aiter_bytes():
                    await f.write(chunk)
                    downloaded += len(chunk)
                    if total > 0:
                        raw_progress = self._build_download_progress(
                            "model", downloaded, total, has_weights=has_weights
                        )
                        progress.progress = self._scale_progress(raw_progress, start=progress_start, end=progress_end)
                        self._update_download_status(progress_model_id, progress)
        progress.progress = self._scale_progress(
            self._build_download_progress("model", 1, 1, has_weights=has_weights),
            start=progress_start,
            end=progress_end,
        )
        self._update_download_status(progress_model_id, progress)

        # 2. Download weights (optional)
        weight_parts = model_meta.get("weights_parts")
        if has_weights and weight_parts:
            if not isinstance(weight_parts, list):
                raise RuntimeError("Invalid external weight parts")
            async with aiofiles.open(os.path.join(staged_dir, f"{model_filename}.data"), "wb") as handle:
                for index, part in enumerate(weight_parts):
                    if not isinstance(part, dict) or not part.get("url") or not part.get("sha256"):
                        raise RuntimeError("Every external weight part requires a URL and checksum")
                    digest = hashlib.sha256()
                    async with client.stream("GET", part["url"], follow_redirects=True) as response:
                        response.raise_for_status()
                        async for chunk in response.aiter_bytes():
                            digest.update(chunk)
                            await handle.write(chunk)
                    if digest.hexdigest() != str(part["sha256"]).lower():
                        raise RuntimeError(f"Checksum mismatch for external weight part {index + 1}")
                    progress.progress = self._scale_progress(
                        self._build_download_progress("weights", index + 1, len(weight_parts)),
                        start=progress_start,
                        end=progress_end,
                    )
                    self._update_download_status(progress_model_id, progress)
        elif has_weights:
            weights_filename = f"{model_filename}.data"
            log.info("Downloading model weights", url=model_meta["weights_url"], staged_dir=staged_dir)
            async with client.stream("GET", model_meta["weights_url"], follow_redirects=True) as response:
                response.raise_for_status()
                total_header = response.headers.get("content-length")
                total = int(total_header) if total_header else 0
                downloaded = 0
                async with aiofiles.open(os.path.join(staged_dir, weights_filename), "wb") as f:
                    async for chunk in response.aiter_bytes():
                        await f.write(chunk)
                        downloaded += len(chunk)
                        if total > 0:
                            raw_progress = self._build_download_progress("weights", downloaded, total)
                            progress.progress = self._scale_progress(
                                raw_progress, start=progress_start, end=progress_end
                            )
                            self._update_download_status(progress_model_id, progress)
            progress.progress = self._scale_progress(
                self._build_download_progress("weights", 1, 1),
                start=progress_start,
                end=progress_end,
            )
            self._update_download_status(progress_model_id, progress)

        # 3. Download labels
        if not catalogue_backed:
            log.info("Downloading labels", url=model_meta["labels_url"], staged_dir=staged_dir)
            resp = await client.get(model_meta["labels_url"], follow_redirects=True)
            resp.raise_for_status()
            async with aiofiles.open(os.path.join(staged_dir, "labels.txt"), "wb") as f:
                await f.write(resp.content)
        progress.progress = self._scale_progress(
            self._build_download_progress("labels", 1, 1, has_weights=has_weights),
            start=progress_start,
            end=progress_end,
        )
        self._update_download_status(progress_model_id, progress)

        # 4. Download sidecar model config (optional for backward compatibility, required when configured)
        model_config_url = str(model_meta.get("model_config_url") or "").strip()
        if model_config_url:
            try:
                log.info("Downloading model config", url=model_config_url, staged_dir=staged_dir)
                resp = await client.get(model_config_url, follow_redirects=True)
                resp.raise_for_status()
                parsed = json.loads(resp.content.decode("utf-8"))
                if not isinstance(parsed, dict):
                    raise ValueError("model_config.json did not contain a JSON object")
                self._write_model_config_payload(staged_dir, parsed)
            except Exception as exc:
                log.warning(
                    "Failed to download model config; synthesizing from registry metadata",
                    url=model_config_url,
                    staged_dir=staged_dir,
                    error=str(exc),
                )
                self._write_model_config_payload(staged_dir, self._build_model_config_payload(model_meta))

        await asyncio.to_thread(self._validate_download_payload, model_meta, staged_dir, model_filename)

    async def download_model(self, model_id: str) -> bool:
        """Download a model from the registry (supports TFLite and ONNX)."""
        model_meta = self._get_registry_model_meta(model_id)
        if not model_meta:
            log.error("Model ID not found in registry", model_id=model_id)
            return False

        existing_status = self.active_downloads.get(model_id)
        if existing_status and existing_status[0].status in {"pending", "downloading"}:
            log.warning("Model download already in progress", model_id=model_id)
            return False

        download_units: list[tuple[str, dict[str, Any]]] = []
        if self._is_family_model(model_meta):
            for region in (model_meta.get("region_variants") or {}).keys():
                variant_meta = self._merge_family_variant_meta(model_meta, region=region)
                if variant_meta.get("download_url") == "pending" or variant_meta.get("labels_url") == "pending":
                    log.error("Family variant download URL not configured yet", model_id=model_id, region=region)
                    progress = DownloadProgress(
                        model_id=model_id,
                        status="error",
                        progress=0.0,
                        error=f"Model download URL not configured yet for region {region}",
                    )
                    self._update_download_status(model_id, progress)
                    return False
                download_units.append((region, variant_meta))
        else:
            if model_meta.get("download_url") == "pending":
                log.error("Model download URL not configured yet", model_id=model_id)
                progress = DownloadProgress(
                    model_id=model_id, status="error", progress=0.0, error="Model download URL not configured yet"
                )
                self._update_download_status(model_id, progress)
                return False
            download_units.append(("", dict(model_meta)))

        # Initialize progress
        progress = DownloadProgress(model_id=model_id, status="downloading", progress=0.0)
        self._update_download_status(model_id, progress)

        target_dir = os.path.join(MODELS_DIR, model_id)
        staged_dir = self._create_staging_dir(model_id)

        try:
            max_runtime = (
                "onnx" if any(str(meta.get("runtime", "")) == "onnx" for _, meta in download_units) else "tflite"
            )
            timeout = httpx.Timeout(30.0, read=300.0) if max_runtime == "onnx" else httpx.Timeout(30.0)

            async with httpx.AsyncClient(timeout=timeout) as client:
                total_units = max(1, len(download_units))
                for idx, (region, unit_meta) in enumerate(download_units):
                    unit_start = (100.0 * idx) / total_units
                    unit_end = (100.0 * (idx + 1)) / total_units
                    unit_dir = os.path.join(staged_dir, region) if region else staged_dir
                    os.makedirs(unit_dir, exist_ok=True)
                    await self._download_payload_to_dir(
                        client=client,
                        model_meta=unit_meta,
                        staged_dir=unit_dir,
                        progress=progress,
                        progress_model_id=model_id,
                        progress_start=unit_start,
                        progress_end=unit_end,
                    )

                self._swap_model_dirs(staged_dir, target_dir)

                progress.progress = 100.0
                progress.status = "completed"
                self._update_download_status(model_id, progress)

            log.info("Model downloaded successfully", model_id=model_id, runtime=max_runtime)

            # The map refresh runs at startup, and on a new install there are no
            # models to map at that point. Without this a model downloaded from
            # the setup wizard would name nothing offline until the next restart.
            await refresh_maps_after_install()

            # If the downloaded model is the currently active selection, reload the
            # classifier immediately so the new model takes effect without a restart.
            if model_id == self.active_model_id:
                try:
                    from app.services.classifier_service import get_classifier

                    classifier = get_classifier()
                    log.info("Active model downloaded; reloading classifier", model_id=model_id)
                    await classifier.reload_bird_model()
                except Exception as reload_exc:
                    log.warning(
                        "Classifier reload after download failed",
                        model_id=model_id,
                        error=str(reload_exc),
                    )

            return True
        except Exception as e:
            log.error("Failed to download model", model_id=model_id, error=str(e))
            if model_id in self.active_downloads:
                progress.status = "error"
                progress.error = str(e)
                self._update_download_status(model_id, progress)
            await asyncio.to_thread(shutil.rmtree, staged_dir, ignore_errors=True)
            return False

    async def _fetch_and_write_model_config(
        self,
        model_meta: dict[str, Any],
        model_dir: str,
    ) -> None:
        """Download model_config.json from model_config_url, or synthesize from registry."""
        model_config_url = str(model_meta.get("model_config_url") or "").strip()
        if model_config_url:
            try:
                async with httpx.AsyncClient(timeout=30) as client:
                    resp = await client.get(model_config_url, follow_redirects=True)
                    resp.raise_for_status()
                    parsed = json.loads(resp.content.decode("utf-8"))
                    if not isinstance(parsed, dict):
                        raise ValueError("model_config.json response was not a JSON object")
                    await asyncio.to_thread(self._write_model_config_payload, model_dir, parsed)
                    log.info("Model config fetched and written", model_dir=model_dir)
                    return
            except Exception as exc:
                log.warning(
                    "Failed to fetch model config; synthesizing from registry",
                    model_dir=model_dir,
                    url=model_config_url,
                    error=str(exc),
                )
        await asyncio.to_thread(
            self._write_model_config_payload, model_dir, self._build_model_config_payload(model_meta)
        )
        log.info("Model config synthesized from registry", model_dir=model_dir)

    async def ensure_installed_model_configs(self) -> None:
        """Write model_config.json for every installed model that is missing one.

        Called once at startup to handle upgrades from versions that did not
        write the model_config.json sidecar during download.  Missing sidecars
        are fetched from model_config_url or synthesized from the in-code
        registry as a fallback.
        """
        if not await asyncio.to_thread(os.path.isdir, MODELS_DIR):
            return
        entries = await asyncio.to_thread(_directory_entries, MODELS_DIR)
        for entry_name, entry_path in entries:
            model_meta = self._get_registry_model_meta(entry_name)
            if not model_meta:
                continue  # Not in registry (backup dirs, active_model.json, etc.)
            if self._is_family_model(model_meta):
                variants = model_meta.get("region_variants") or {}
                for region in variants:
                    variant_dir = os.path.join(entry_path, region)
                    if not await asyncio.to_thread(os.path.isdir, variant_dir):
                        continue
                    # Only act on variants that have the model weights on disk
                    runtime = str((variants[region] or {}).get("runtime") or model_meta.get("runtime") or "tflite")
                    if not await asyncio.to_thread(
                        os.path.exists, os.path.join(variant_dir, self._model_filename_for_runtime(runtime))
                    ):
                        continue
                    if not await asyncio.to_thread(os.path.exists, os.path.join(variant_dir, "model_config.json")):
                        merged = self._merge_family_variant_meta(model_meta, region=region)
                        await self._fetch_and_write_model_config(merged, variant_dir)
            else:
                runtime = str(model_meta.get("runtime") or "tflite")
                if not await asyncio.to_thread(
                    os.path.exists, os.path.join(entry_path, self._model_filename_for_runtime(runtime))
                ):
                    continue
                if not await asyncio.to_thread(os.path.exists, os.path.join(entry_path, "model_config.json")):
                    await self._fetch_and_write_model_config(model_meta, entry_path)

    async def activate_model(self, model_id: str) -> bool:
        """Set a model active without blocking the async event loop on filesystem checks."""
        return await asyncio.to_thread(self._activate_model_sync, model_id)

    def consume_activation_block(self, model_id: str) -> Optional[dict[str, Any]]:
        """Return and clear the most recent catalogue activation failure for `model_id`, if any."""
        blocks = getattr(self, "_activation_blocks", None)
        if not isinstance(blocks, dict):
            return None
        return blocks.pop(str(model_id or "").strip(), None)

    def _enforce_catalogue_activation_check(
        self,
        model_id: str,
        artifact_sha256: Optional[str],
        *,
        model_path: Optional[str] = None,
        weights_sha256: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        """Enforce installed weight digest and structural catalogue integrity for supported registry classifiers.

        Returns the failing check dict if blocked, or None when activation may proceed.
        """
        checksum = str(artifact_sha256 or "").strip().lower()
        blocks = getattr(self, "_activation_blocks", None)
        if not isinstance(blocks, dict):
            blocks = {}
            self._activation_blocks = blocks
        blocks.pop(model_id, None)
        if not checksum:
            return None

        if model_path:
            actual_sha = artifact_digest(model_path)
            if not actual_sha or actual_sha.strip().lower() != checksum:
                block = {
                    "verdict": "checksum_mismatch",
                    "model_sha256": checksum,
                    "actual_model_sha256": actual_sha,
                    "structural_ready": False,
                    "reason": "installed_weights_checksum_mismatch",
                }
                blocks[model_id] = block
                log.warning(
                    "Activation blocked: installed model weights checksum mismatch",
                    model_id=model_id,
                    expected_sha256=checksum,
                    actual_sha256=actual_sha,
                    model_path=model_path,
                )
                return block
            expected_weights_sha = str(weights_sha256 or "").strip().lower()
            if expected_weights_sha:
                external_weights_path = f"{model_path}.data"
                actual_weights_sha = artifact_digest(external_weights_path)
                if not actual_weights_sha or actual_weights_sha.strip().lower() != expected_weights_sha:
                    block = {
                        "verdict": "checksum_mismatch",
                        "model_sha256": checksum,
                        "expected_weights_sha256": expected_weights_sha,
                        "actual_weights_sha256": actual_weights_sha,
                        "structural_ready": False,
                        "reason": "installed_weights_checksum_mismatch",
                    }
                    blocks[model_id] = block
                    log.warning(
                        "Activation blocked: installed external model weights checksum mismatch",
                        model_id=model_id,
                        expected_weights_sha256=expected_weights_sha,
                        actual_weights_sha256=actual_weights_sha,
                        weights_path=external_weights_path,
                    )
                    return block

        from app.services import species_catalog_status as catalog_status_module

        check = catalog_status_module.species_catalog_status.activation_check(checksum)
        if check.get("verdict") != "ready":
            blocks[model_id] = dict(check)
            log.warning(
                "Activation blocked by species catalogue structural check",
                model_id=model_id,
                model_sha256=checksum,
                verdict=check.get("verdict"),
            )
            return check
        return None

    def _activate_model_sync(self, model_id: str) -> bool:
        """Set a model as active."""
        if is_retired_model(model_id):
            log.warning("Activation rejected: classifier has been retired", model_id=model_id)
            return False
        if registry_artifact_kind(model_id) != "classifier":
            log.warning(
                "Activation rejected: artifact is not a classifier",
                model_id=model_id,
                artifact_kind=registry_artifact_kind(model_id),
            )
            return False

        # 1. Check if it's a directory-based model in persistent storage
        target_dir = os.path.join(MODELS_DIR, model_id)
        if os.path.exists(target_dir) and os.path.isdir(target_dir):
            model_meta = self._get_registry_model_meta(model_id)
            if model_meta:
                # Family models (e.g. medium_birds with eu/na variants) place
                # their model artifact inside a variant subdir, not at the parent.
                resolved = (
                    self._resolve_installed_family_variant(target_dir, model_meta)
                    if self._is_family_model(model_meta)
                    else None
                )
                complete, reason = (
                    self._family_variant_install_status(model_meta, resolved)
                    if resolved
                    else self._model_install_status(model_meta, target_dir)
                )
                if not complete and reason != "catalogue_unavailable":
                    log.warning(
                        "Activation failed: model install incomplete",
                        model_id=model_id,
                        reason=reason,
                        model_dir=str(Path(resolved["model_path"]).parent) if resolved else target_dir,
                    )
                    return False
                artifact_sha256 = resolved.get("artifact_sha256") if resolved is not None else model_meta.get("sha256")
                expected_weights_sha256 = (
                    resolved.get("weights_sha256") if resolved is not None else model_meta.get("weights_sha256")
                )
                if resolved is not None:
                    installed_model_path = str(resolved["model_path"])
                else:
                    runtime = str(model_meta.get("runtime") or "tflite")
                    installed_model_path = os.path.join(target_dir, self._model_filename_for_runtime(runtime))
                if (
                    self._enforce_catalogue_activation_check(
                        model_id,
                        artifact_sha256,
                        model_path=installed_model_path,
                        weights_sha256=expected_weights_sha256,
                    )
                    is not None
                ):
                    return False
            self._save_active_model_id(model_id)
            return True

        # 2. Special case for mobilenet_v2_birds (default model)
        if model_id == "mobilenet_v2_birds":
            model_meta = self._get_registry_model_meta(model_id) or {}
            persistent_path = os.path.join(MODELS_DIR, "model.tflite")
            bundled_path = os.path.join(BUNDLED_MODELS_DIR, "model.tflite")
            installed_model_path = (
                persistent_path
                if os.path.exists(persistent_path)
                else (bundled_path if os.path.exists(bundled_path) else None)
            )
            if installed_model_path is not None:
                if (
                    self._enforce_catalogue_activation_check(
                        model_id,
                        model_meta.get("sha256"),
                        model_path=installed_model_path,
                    )
                    is not None
                ):
                    return False
                self._save_active_model_id(model_id)
                return True

        log.warning("Activation failed: model not found", model_id=model_id)
        return False

    def get_active_model_paths(self) -> tuple[str, str, int]:
        """Get the paths and input size for the currently active model."""
        spec = self.get_active_model_spec()
        return (
            str(spec.get("model_path") or "model.tflite"),
            str(spec.get("labels_path") or "labels.txt"),
            int(spec.get("input_size") or 224),
        )


def _directory_size_bytes(path: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            with contextlib.suppress(OSError):
                total += os.path.getsize(os.path.join(root, name))
    return total


def _remove_empty_family_dir(parent: str, models_root: str) -> None:
    """Region variants live at `family/region`; drop the family once it empties."""
    if os.path.realpath(parent) == models_root:
        return
    with contextlib.suppress(OSError):
        if not os.listdir(parent):
            os.rmdir(parent)


model_manager = ModelManager()
