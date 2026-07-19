from __future__ import annotations

from pathlib import Path
from typing import Any

from ..retrieval import VectorStore


class KnowledgeBaseSearchTool:
    name = "knowledge_base_search"
    schema = {
        "type": "function",
        "function": {
            "name": name,
            "description": (
                "Search the private Meridian Robotics PDF corpus. Use this for product specs, "
                "financials, employee policies, support tiers, warranty terms, and other internal facts."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Focused retrieval query. Include exact model names, quarters, policy names, or metrics.",
                    },
                    "top_k": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 8,
                        "description": "Number of chunks to retrieve.",
                    },
                    "source_hint": {
                        "type": "string",
                        "description": "Optional filename or partial filename to bias retrieval, e.g. Product_Catalog or Financials.",
                    },
                    "document_kind": {
                        "type": "string",
                        "enum": ["product_catalog", "financials", "employee_handbook", "support_warranty"],
                        "description": "Optional document family filter.",
                    },
                    "content_type": {
                        "type": "string",
                        "enum": ["text", "table"],
                        "description": "Optional filter. Use table for exact values from tables.",
                    },
                    "page_start": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "Optional inclusive start page filter.",
                    },
                    "page_end": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "Optional inclusive end page filter.",
                    },
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    }

    def __init__(
        self,
        index_dir: Path,
        lexical_weight: float = 0.72,
        semantic_weight: float = 0.28,
        embedding_client: Any | None = None,
    ) -> None:
        self.store = VectorStore(index_dir)
        self.lexical_weight = lexical_weight
        self.semantic_weight = semantic_weight
        self.embedding_client = embedding_client

    def run(
        self,
        query: str,
        top_k: int = 5,
        source_hint: str | None = None,
        document_kind: str | None = None,
        content_type: str | None = None,
        page_start: int | None = None,
        page_end: int | None = None,
    ) -> dict[str, Any]:
        top_k = max(1, min(int(top_k or 5), 8))
        metadata_filters: dict[str, Any] = {}
        if document_kind:
            metadata_filters["document_kind"] = document_kind
        if content_type:
            metadata_filters["content_type"] = content_type
        if page_start is not None:
            metadata_filters["page_start"] = page_start
        if page_end is not None:
            metadata_filters["page_end"] = page_end
        query_embedding = None
        if self.store.semantic_matrix is not None and self.embedding_client is not None:
            query_embedding = self.embedding_client.embed([query])[0]
        results = self.store.search(
            query=query,
            top_k=top_k,
            source_hint=source_hint,
            metadata_filters=metadata_filters,
            query_embedding=query_embedding,
            lexical_weight=self.lexical_weight,
            semantic_weight=self.semantic_weight,
        )
        top_score = results[0]["score"] if results else 0.0
        unique_sources = sorted({row["source"] for row in results})
        confidence = "high" if top_score >= 0.28 else "medium" if top_score >= 0.16 else "low"
        return {
            "ok": True,
            "query": query,
            "top_k": top_k,
            "source_hint": source_hint,
            "metadata_filters": metadata_filters,
            "retrieval_evaluation": {
                "top_score": top_score,
                "confidence": confidence,
                "unique_sources": unique_sources,
                "table_hits": sum(1 for row in results if row.get("content_type") == "table"),
                "should_rewrite_query": confidence == "low",
            },
            "results": results,
        }
