from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any


FORBIDDEN_SQL = re.compile(
    r"\b(insert|update|delete|drop|alter|create|replace|attach|detach|vacuum|pragma)\b",
    re.IGNORECASE,
)


class SQLQueryTool:
    name = "sql_query"
    schema = {
        "type": "function",
        "function": {
            "name": name,
            "description": (
                "Execute read-only SQL against Meridian's sales database. "
                "Table: sales(id INTEGER PRIMARY KEY, transaction_date TEXT YYYY-MM-DD, "
                "model TEXT, region TEXT, salesperson TEXT, quantity INTEGER, revenue REAL). "
                "Use SQL for exact sales volume, revenue, regional performance, and transaction metrics."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "A single SELECT or WITH query. Do not mutate data.",
                    }
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    }

    def __init__(self, sqlite_path: Path, row_limit: int = 50) -> None:
        self.sqlite_path = sqlite_path
        self.row_limit = row_limit

    def _validate(self, query: str) -> str:
        stripped = query.strip().rstrip(";")
        lowered = stripped.lower()
        if not (lowered.startswith("select") or lowered.startswith("with")):
            raise ValueError("Only SELECT or WITH queries are allowed.")
        if ";" in stripped:
            raise ValueError("Only a single SQL statement is allowed.")
        if FORBIDDEN_SQL.search(stripped):
            raise ValueError("Mutating or administrative SQL is not allowed.")
        return stripped

    def run(self, query: str) -> dict[str, Any]:
        safe_query = self._validate(query)
        uri = f"file:{self.sqlite_path}?mode=ro"
        con = sqlite3.connect(uri, uri=True)
        try:
            cur = con.execute(safe_query)
            columns = [desc[0] for desc in cur.description or []]
            rows = cur.fetchmany(self.row_limit + 1)
        finally:
            con.close()
        truncated = len(rows) > self.row_limit
        rows = rows[: self.row_limit]
        return {
            "ok": True,
            "query": safe_query,
            "columns": columns,
            "rows": rows,
            "row_count_returned": len(rows),
            "truncated": truncated,
            "source": self.sqlite_path.name,
        }
