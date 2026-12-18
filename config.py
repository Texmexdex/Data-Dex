"""Shared configuration for the distributable Conversation Archive.

Holds no personal data. All user-specific values live in config.json,
which is created by the setup wizard.
"""
from __future__ import annotations

import json
from pathlib import Path

BASE = Path(__file__).resolve().parent
CONFIG_PATH = BASE / "config.json"

# Files/folders produced locally at runtime (never shipped).
DB_PATH = BASE / "conversation_archive.db"
TEMP_DB = BASE / "conversation_archive.building.db"
CHROMA_DIR = BASE / "conversation_chroma"
BUILD_DIR = BASE / "conversation_chroma.building"

# Default place to drop Facebook/Instagram export folders.
DEFAULT_EXPORT_DIR = BASE / "exports"

# Local ONNX embedding model (via fastembed). 384-dim, cosine, ~small download.
EMBED_MODEL_NAME = "BAAI/bge-small-en-v1.5"
MODELS_DIR = BASE / "models"
COLLECTION_NAME = "conversation_windows"

DEFAULTS = {
    "configured": False,
    "owner_display_name": "You",
    "owner_names": [],
    "export_dir": str(DEFAULT_EXPORT_DIR),
    "llm_base_url": "http://127.0.0.1:1234/v1",
    "llm_provider": "lmstudio",
}


def load_config() -> dict:
    data = dict(DEFAULTS)
    if CONFIG_PATH.exists():
        try:
            data.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
        except (json.JSONDecodeError, OSError) as e:
            # Quietly using defaults would forget the owner names and export
            # folder (and could send setup back to square one), so stop here.
            raise RuntimeError(
                f"{CONFIG_PATH} could not be read: {e}. Fix the file (it must be valid JSON), "
                f"or delete it and run run.bat again to redo setup.") from e
    return data


def save_config(config: dict) -> None:
    merged = dict(DEFAULTS)
    merged.update(config)
    CONFIG_PATH.write_text(json.dumps(merged, indent=2), encoding="utf-8")


def owner_names() -> set[str]:
    return {name.strip().casefold() for name in load_config().get("owner_names", []) if name.strip()}


def export_dir() -> Path:
    return Path(load_config().get("export_dir") or DEFAULT_EXPORT_DIR)
