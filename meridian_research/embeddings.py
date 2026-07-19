from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import numpy as np


class OpenAICompatibleEmbeddingClient:
    """Small embeddings client for OpenAI-compatible `/embeddings` endpoints."""

    def __init__(self, api_key: str, base_url: str, model: str, timeout: int = 120) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    def embed(self, texts: list[str]) -> list[list[float]]:
        payload = {"model": self.model, "input": texts}
        request = urllib.request.Request(
            f"{self.base_url}/embeddings",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Embedding API error {exc.code}: {body}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Embedding API connection failed: {exc}") from exc
        ordered = sorted(raw["data"], key=lambda item: item["index"])
        return [item["embedding"] for item in ordered]


def build_semantic_vectors(
    index_dir: Path,
    client: OpenAICompatibleEmbeddingClient,
    batch_size: int = 64,
) -> dict[str, Any]:
    chunks = json.loads((index_dir / "chunks.json").read_text(encoding="utf-8"))
    texts = [item["text"][:7000] for item in chunks]
    vectors: list[list[float]] = []
    for start in range(0, len(texts), batch_size):
        vectors.extend(client.embed(texts[start : start + batch_size]))
    matrix = np.array(vectors, dtype=np.float32)
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    matrix = np.divide(matrix, np.maximum(norms, 1e-9))
    np.save(index_dir / "semantic_vectors.npy", matrix)
    meta_path = index_dir / "index_meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["semantic_index"] = {
        "model": client.model,
        "base_url": client.base_url,
        "vector_count": int(matrix.shape[0]),
        "dimensions": int(matrix.shape[1]),
    }
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta["semantic_index"]
