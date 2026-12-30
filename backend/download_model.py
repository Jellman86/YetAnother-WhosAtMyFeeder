#!/usr/bin/env python3
"""
Download the checksum-pinned default bird classification model for local YA-WAMF development.

This downloads the Google Coral MobileNetV2 iNaturalist Bird Classifier weights
(964 bird species + background) and verifies its SHA-256 digest. Output labels
come from the versioned species catalogue (`species_catalog_seed.db`), not a
separate `labels.txt` file.

Usage:
    python download_model.py

The model will be saved to backend/app/assets/model.tflite.
"""

import hashlib
import subprocess
import sys
import urllib.request
from pathlib import Path

# Pinned Google Coral test_data revision and checksum (matches Dockerfile and model registry)
CORAL_REVISION = "104342d2d3480b3e66203073dac24f4e2dbb4c41"
MODEL_URL = (
    f"https://raw.githubusercontent.com/google-coral/test_data/{CORAL_REVISION}/"
    "mobilenet_v2_1.0_224_inat_bird_quant.tflite"
)
MODEL_SHA256 = "350fcd8cf1df1560060d464595dfed8b174b05792788052896004848d9ad04f9"

# Determine assets directory (works from project root or backend directory)
SCRIPT_DIR = Path(__file__).parent
ASSETS_DIR = SCRIPT_DIR / "app" / "assets"
SEED_BUILDER = SCRIPT_DIR / "scripts" / "build_species_catalog_seed.py"

# Ensure assets directory exists
ASSETS_DIR.mkdir(parents=True, exist_ok=True)

MODEL_PATH = ASSETS_DIR / "model.tflite"
SEED_PATH = ASSETS_DIR / "species_catalog_seed.db"


def download_file(url: str, dest: Path, desc: str, *, expected_sha256: str) -> bool:
    """Download a file with progress indication and verify its SHA-256 digest."""
    print(f"Downloading {desc}...")
    print(f"  From: {url}")
    print(f"  To: {dest}")

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36"
    }

    staged = dest.with_suffix(dest.suffix + ".partial")
    try:
        request = urllib.request.Request(url, headers=headers)
        digest = hashlib.sha256()
        with urllib.request.urlopen(request) as response:
            total_size = int(response.headers.get("Content-Length", 0))
            downloaded = 0
            chunk_size = 8192

            with open(staged, "wb") as f:
                while True:
                    chunk = response.read(chunk_size)
                    if not chunk:
                        break
                    f.write(chunk)
                    digest.update(chunk)
                    downloaded += len(chunk)

                    if total_size > 0:
                        percent = min(100, downloaded * 100 // total_size)
                        mb_downloaded = downloaded / (1024 * 1024)
                        mb_total = total_size / (1024 * 1024)
                        print(f"\r  Progress: {percent}% ({mb_downloaded:.1f}/{mb_total:.1f} MB)", end="", flush=True)

        print()
        actual = digest.hexdigest()
        if actual != expected_sha256:
            staged.unlink(missing_ok=True)
            print(f"  Checksum mismatch: expected {expected_sha256}, got {actual}")
            return False
        staged.replace(dest)
        return True
    except Exception as e:
        staged.unlink(missing_ok=True)
        print(f"\n  Error: {e}")
        return False


def main():
    print("=" * 60)
    print("YA-WAMF Bird Classification Model Downloader")
    print("=" * 60)
    print()
    print("This will download the Google Coral MobileNetV2 iNaturalist bird model")
    print("and build the local species catalogue seed database.")
    print()

    if MODEL_PATH.exists():
        response = input(f"Model already exists at {MODEL_PATH}. Overwrite? [y/N]: ")
        if response.lower() != "y":
            print("Skipping model download.")
        else:
            if not download_file(MODEL_URL, MODEL_PATH, "bird classifier model", expected_sha256=MODEL_SHA256):
                sys.exit(1)
    else:
        if not download_file(MODEL_URL, MODEL_PATH, "bird classifier model", expected_sha256=MODEL_SHA256):
            sys.exit(1)

    if SEED_BUILDER.is_file():
        print("Building local species catalogue seed database...")
        subprocess.run(
            [sys.executable, str(SEED_BUILDER), "--output", str(SEED_PATH)],
            check=True,
        )

    print()
    print("=" * 60)
    print("Download complete!")
    print("=" * 60)
    print()
    print(f"Model: {MODEL_PATH}")
    print(f"Catalogue seed: {SEED_PATH}")
    print()
    print("You can now start the backend to use the classifier.")


if __name__ == "__main__":
    main()
