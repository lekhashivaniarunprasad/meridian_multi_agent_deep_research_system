from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pdfplumber


TOKEN_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)?")


def tokenize(text: str) -> list[str]:
    return TOKEN_RE.findall(text.lower())


def table_to_markdown(rows: list[list[Any]]) -> str:
    clean_rows = [[str(cell or "").replace("\n", " ").strip() for cell in row] for row in rows if row]
    if not clean_rows:
        return ""
    width = max(len(row) for row in clean_rows)
    clean_rows = [row + [""] * (width - len(row)) for row in clean_rows]
    header = clean_rows[0]
    body = clean_rows[1:]
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(["---"] * width) + " |",
    ]
    for row in body:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def split_words(text: str, max_words: int = 650, overlap: int = 80) -> list[str]:
    words = text.split()
    if len(words) <= max_words:
        return [text.strip()]
    chunks: list[str] = []
    start = 0
    while start < len(words):
        end = min(start + max_words, len(words))
        chunks.append(" ".join(words[start:end]).strip())
        if end == len(words):
            break
        start = max(0, end - overlap)
    return chunks


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    source: str
    source_type: str
    page: int | None
    text: str
    citation: str
    content_type: str = "text"
    document_kind: str = "unknown"
    section: str | None = None
    metadata: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "source": self.source,
            "source_type": self.source_type,
            "page": self.page,
            "text": self.text,
            "citation": self.citation,
            "content_type": self.content_type,
            "document_kind": self.document_kind,
            "section": self.section,
            "metadata": self.metadata or {},
        }

    @classmethod
    def from_dict(cls, item: dict[str, Any]) -> "Chunk":
        return cls(
            chunk_id=item["chunk_id"],
            source=item["source"],
            source_type=item["source_type"],
            page=item.get("page"),
            text=item["text"],
            citation=item["citation"],
            content_type=item.get("content_type", "text"),
            document_kind=item.get("document_kind", "unknown"),
            section=item.get("section"),
            metadata=item.get("metadata") or {},
        )


def infer_document_kind(pdf_path: Path) -> str:
    name = pdf_path.name.lower()
    if "product_catalog" in name:
        return "product_catalog"
    if "financials" in name:
        return "financials"
    if "employee_handbook" in name:
        return "employee_handbook"
    if "support_warranty" in name:
        return "support_warranty"
    return "unknown"


def infer_section(text: str) -> str | None:
    for line in text.splitlines():
        stripped = line.strip()
        if re.match(r"^\d+\.\s+\S", stripped):
            return stripped[:120]
    first = " ".join(text.split()[:12])
    return first or None


def extract_pdf_chunks(pdf_path: Path) -> list[Chunk]:
    chunks: list[Chunk] = []
    document_kind = infer_document_kind(pdf_path)
    with pdfplumber.open(pdf_path) as pdf:
        for page_number, page in enumerate(pdf.pages, start=1):
            page_text = page.extract_text(x_tolerance=1, y_tolerance=3) or ""
            tables = page.extract_tables() or []
            section = infer_section(page_text)
            if page_text.strip():
                for local_idx, chunk_text in enumerate(split_words(page_text.strip()), start=1):
                    chunk_id = f"{pdf_path.stem}:p{page_number}:text{local_idx}"
                    chunks.append(
                        Chunk(
                            chunk_id=chunk_id,
                            source=pdf_path.name,
                            source_type="pdf",
                            page=page_number,
                            text=chunk_text,
                            citation=f"{pdf_path.name}, p. {page_number}",
                            content_type="text",
                            document_kind=document_kind,
                            section=section,
                            metadata={"has_tables_on_page": bool(tables)},
                        )
                    )
            for table_index, table in enumerate(tables, start=1):
                rendered = table_to_markdown(table)
                if rendered:
                    table_text = f"{section or pdf_path.stem}\nTable {table_index} on page {page_number}\n{rendered}"
                    chunk_id = f"{pdf_path.stem}:p{page_number}:table{table_index}"
                    header = table[0] if table else []
                    header_text = " ".join(str(cell or "").strip() for cell in header)
                    chunks.append(
                        Chunk(
                            chunk_id=chunk_id,
                            source=pdf_path.name,
                            source_type="pdf",
                            page=page_number,
                            text=table_text,
                            citation=f"{pdf_path.name}, p. {page_number}",
                            content_type="table",
                            document_kind=document_kind,
                            section=section,
                            metadata={
                                "table_index": table_index,
                                "table_header": header_text,
                                "row_count": max(0, len(table) - 1),
                            },
                        )
                    )
            if not page_text.strip() and not tables:
                chunk_id = f"{pdf_path.stem}:p{page_number}:empty"
                chunks.append(
                    Chunk(
                        chunk_id=chunk_id,
                        source=pdf_path.name,
                        source_type="pdf",
                        page=page_number,
                        text="",
                        citation=f"{pdf_path.name}, p. {page_number}",
                        content_type="empty",
                        document_kind=document_kind,
                        section=None,
                        metadata={},
                    )
                )
    return chunks


def build_index(corpus_dir: Path, index_dir: Path, max_features: int = 30000) -> dict[str, Any]:
    index_dir.mkdir(parents=True, exist_ok=True)
    pdf_paths = sorted(corpus_dir.glob("*.pdf"))
    if not pdf_paths:
        raise FileNotFoundError(f"No PDFs found in {corpus_dir}")

    chunks: list[Chunk] = []
    for pdf_path in pdf_paths:
        chunks.extend(extract_pdf_chunks(pdf_path))
    if not chunks:
        raise ValueError("No text chunks were extracted from the PDF corpus.")

    token_counts = [Counter(tokenize(chunk.text)) for chunk in chunks]
    doc_freq: Counter[str] = Counter()
    for counts in token_counts:
        doc_freq.update(counts.keys())

    ranked_vocab = sorted(doc_freq, key=lambda token: (-doc_freq[token], token))[:max_features]
    vocab = {token: idx for idx, token in enumerate(ranked_vocab)}
    idf = np.zeros(len(vocab), dtype=np.float32)
    n_docs = len(chunks)
    for token, idx in vocab.items():
        idf[idx] = math.log((1 + n_docs) / (1 + doc_freq[token])) + 1.0

    matrix = np.zeros((n_docs, len(vocab)), dtype=np.float32)
    for row_idx, counts in enumerate(token_counts):
        for token, count in counts.items():
            col_idx = vocab.get(token)
            if col_idx is not None:
                matrix[row_idx, col_idx] = math.log1p(count) * idf[col_idx]
        norm = float(np.linalg.norm(matrix[row_idx]))
        if norm > 0:
            matrix[row_idx] /= norm

    meta = {
        "version": 2,
        "chunk_count": len(chunks),
        "vocab_size": len(vocab),
        "corpus_dir": str(corpus_dir),
        "sources": [path.name for path in pdf_paths],
        "vocab": vocab,
        "idf": idf.tolist(),
        "retrieval": {
            "lexical": "tf-idf cosine",
            "semantic": "optional dense vectors can be added as semantic_vectors.npy",
            "ranking": "weighted hybrid score with table/entity metadata bonuses",
        },
    }
    document_metadata = []
    for path in pdf_paths:
        with pdfplumber.open(path) as pdf:
            page_count = len(pdf.pages)
        document_metadata.append(
            {
                "source": path.name,
                "document_kind": infer_document_kind(path),
                "page_count": page_count,
            }
        )
    table_metadata = [
        {
            "chunk_id": chunk.chunk_id,
            "source": chunk.source,
            "page": chunk.page,
            "citation": chunk.citation,
            **(chunk.metadata or {}),
        }
        for chunk in chunks
        if chunk.content_type == "table"
    ]
    (index_dir / "chunks.json").write_text(
        json.dumps([chunk.to_dict() for chunk in chunks], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (index_dir / "index_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    (index_dir / "document_metadata.json").write_text(json.dumps(document_metadata, indent=2), encoding="utf-8")
    (index_dir / "tables.json").write_text(json.dumps(table_metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    np.save(index_dir / "vectors.npy", matrix)
    return {
        "chunk_count": len(chunks),
        "vocab_size": len(vocab),
        "table_count": len(table_metadata),
        "sources": meta["sources"],
    }


class VectorStore:
    def __init__(self, index_dir: Path) -> None:
        self.index_dir = index_dir
        chunks_path = index_dir / "chunks.json"
        meta_path = index_dir / "index_meta.json"
        matrix_path = index_dir / "vectors.npy"
        if not chunks_path.exists() or not meta_path.exists() or not matrix_path.exists():
            raise FileNotFoundError(
                f"Index not found in {index_dir}. Run `python -m meridian_research.ingest` first."
            )
        self.chunks = [Chunk.from_dict(item) for item in json.loads(chunks_path.read_text(encoding="utf-8"))]
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        self.vocab: dict[str, int] = {str(k): int(v) for k, v in meta["vocab"].items()}
        self.idf = np.array(meta["idf"], dtype=np.float32)
        self.matrix = np.load(matrix_path)
        semantic_path = index_dir / "semantic_vectors.npy"
        self.semantic_matrix = np.load(semantic_path) if semantic_path.exists() else None

    def _query_vector(self, query: str) -> np.ndarray:
        counts = Counter(tokenize(query))
        vector = np.zeros(len(self.vocab), dtype=np.float32)
        for token, count in counts.items():
            idx = self.vocab.get(token)
            if idx is not None:
                vector[idx] = math.log1p(count) * self.idf[idx]
        norm = float(np.linalg.norm(vector))
        if norm > 0:
            vector /= norm
        return vector

    def _matches_filters(self, chunk: Chunk, filters: dict[str, Any] | None) -> bool:
        if not filters:
            return True
        if filters.get("source") and chunk.source != filters["source"]:
            return False
        if filters.get("source_contains") and str(filters["source_contains"]).lower() not in chunk.source.lower():
            return False
        if filters.get("document_kind") and chunk.document_kind != filters["document_kind"]:
            return False
        if filters.get("content_type") and chunk.content_type != filters["content_type"]:
            return False
        if filters.get("contains_table") is True and chunk.content_type != "table":
            return False
        if filters.get("page_start") is not None and (chunk.page is None or chunk.page < int(filters["page_start"])):
            return False
        if filters.get("page_end") is not None and (chunk.page is None or chunk.page > int(filters["page_end"])):
            return False
        return True

    def _semantic_scores(self, query_embedding: list[float] | None) -> np.ndarray | None:
        if self.semantic_matrix is None or query_embedding is None:
            return None
        vector = np.array(query_embedding, dtype=np.float32)
        norm = float(np.linalg.norm(vector))
        if norm > 0:
            vector /= norm
        return self.semantic_matrix @ vector

    def search(
        self,
        query: str,
        top_k: int = 5,
        source_hint: str | None = None,
        metadata_filters: dict[str, Any] | None = None,
        query_embedding: list[float] | None = None,
        lexical_weight: float = 0.72,
        semantic_weight: float = 0.28,
    ) -> list[dict[str, Any]]:
        query_vector = self._query_vector(query)
        if not np.any(query_vector):
            lexical_scores = np.zeros(len(self.chunks), dtype=np.float32)
        else:
            lexical_scores = self.matrix @ query_vector

        filters = dict(metadata_filters or {})
        if source_hint:
            hint = source_hint.lower()
            filters.setdefault("source_contains", hint)

        semantic_scores = self._semantic_scores(query_embedding)
        if semantic_scores is None:
            semantic_scores = np.zeros(len(self.chunks), dtype=np.float32)
            semantic_weight = 0.0
            lexical_weight = 1.0

        total_weight = max(lexical_weight + semantic_weight, 1e-9)
        lexical_weight = lexical_weight / total_weight
        semantic_weight = semantic_weight / total_weight

        query_terms = set(tokenize(query))
        results: list[tuple[float, int]] = []
        for idx, chunk in enumerate(self.chunks):
            if not self._matches_filters(chunk, filters):
                continue
            chunk_terms = set(tokenize(chunk.text))
            lexical_bonus = 0.015 * len(query_terms & chunk_terms)
            table_bonus = 0.04 if chunk.content_type == "table" and {"table", "revenue", "battery", "price", "pto", "warranty"} & query_terms else 0.0
            exact_entity_bonus = 0.02 * len({term for term in query_terms if "-" in term and term in chunk_terms})
            score = (
                lexical_weight * float(lexical_scores[idx])
                + semantic_weight * float(semantic_scores[idx])
                + lexical_bonus
                + table_bonus
                + exact_entity_bonus
            )
            results.append((score, idx))
        results.sort(reverse=True, key=lambda item: item[0])

        rendered: list[dict[str, Any]] = []
        for score, idx in results[:top_k]:
            chunk = self.chunks[idx]
            rendered.append(
                {
                    "chunk_id": chunk.chunk_id,
                    "source": chunk.source,
                    "document_kind": chunk.document_kind,
                    "content_type": chunk.content_type,
                    "section": chunk.section,
                    "page": chunk.page,
                    "citation": chunk.citation,
                    "score": round(score, 4),
                    "snippet": chunk.text[:900],
                    "text": chunk.text,
                    "metadata": chunk.metadata or {},
                }
            )
        return rendered
