"""Lightweight local embedding backend (ONNX via fastembed, no PyTorch).

Produces sentence embeddings entirely offline once the small model is cached.
Used for both index building and query-time retrieval.
"""
from __future__ import annotations

import os

os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

from config import EMBED_MODEL_NAME, MODELS_DIR

_MODEL = None


def get_embedder():
    global _MODEL
    if _MODEL is None:
        from fastembed import TextEmbedding
        MODELS_DIR.mkdir(parents=True, exist_ok=True)
        _MODEL = TextEmbedding(model_name=EMBED_MODEL_NAME, cache_dir=str(MODELS_DIR))
    return _MODEL


def embed_texts(texts) -> list[list[float]]:
    """Return one embedding vector (list of floats) per input text."""
    model = get_embedder()
    return [vector.tolist() for vector in model.embed(list(texts))]
