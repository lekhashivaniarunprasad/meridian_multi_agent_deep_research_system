from __future__ import annotations

import argparse
import json
from pathlib import Path

from .config import Settings
from .embeddings import OpenAICompatibleEmbeddingClient, build_semantic_vectors
from .retrieval import build_index


def main(argv: list[str] | None = None) -> int:
    settings = Settings.from_env()
    parser = argparse.ArgumentParser(description="Ingest Meridian PDFs into the local vector index.")
    parser.add_argument("--corpus-dir", type=Path, default=settings.corpus_dir)
    parser.add_argument("--index-dir", type=Path, default=settings.index_dir)
    parser.add_argument("--max-features", type=int, default=30000)
    parser.add_argument(
        "--build-semantic-index",
        action="store_true",
        help="Also build dense semantic vectors using MERIDIAN_EMBEDDING_* settings.",
    )
    args = parser.parse_args(argv)

    stats = build_index(args.corpus_dir, args.index_dir, max_features=args.max_features)
    if args.build_semantic_index:
        if not settings.embedding_api_key or not settings.embedding_model:
            raise SystemExit(
                "Semantic indexing requires MERIDIAN_EMBEDDING_MODEL and MERIDIAN_EMBEDDING_API_KEY "
                "(or OPENAI_API_KEY)."
            )
        client = OpenAICompatibleEmbeddingClient(
            api_key=settings.embedding_api_key,
            base_url=settings.embedding_base_url,
            model=settings.embedding_model,
        )
        stats["semantic_index"] = build_semantic_vectors(args.index_dir, client)
    print(json.dumps(stats, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
