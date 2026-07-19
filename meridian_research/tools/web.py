from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from datetime import date
from typing import Any


PAIR_RE = re.compile(r"\b([A-Z]{3})\b.*\b([A-Z]{3})\b")


class WebSearchTool:
    name = "web_search"
    schema = {
        "type": "function",
        "function": {
            "name": name,
            "description": (
                "Use a live web/API lookup only when the private knowledge base is insufficient. "
                "Currently supports exchange-rate lookups and returns source URLs for citation."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "The live information needed, e.g. today's USD to EUR exchange rate.",
                    }
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    }

    def __init__(self, offline_demo: bool = False) -> None:
        self.offline_demo = offline_demo

    def _currencies(self, query: str) -> tuple[str, str]:
        upper = query.upper()
        if "USD" in upper and "EUR" in upper:
            return "USD", "EUR"
        match = PAIR_RE.search(upper)
        if match:
            return match.group(1), match.group(2)
        return "USD", "EUR"

    def run(self, query: str) -> dict[str, Any]:
        base, target = self._currencies(query)
        if self.offline_demo:
            return {
                "ok": True,
                "query": query,
                "result": f"Demo fixture: 1 {base} = 0.92 {target}",
                "rate": 0.92,
                "base": base,
                "target": target,
                "date": str(date.today()),
                "source_url": "offline-demo://exchange-rate",
                "note": "Offline demo mode. Real runs call the live Frankfurter exchange-rate API.",
            }

        params = urllib.parse.urlencode({"from": base, "to": target})
        url = f"https://api.frankfurter.app/latest?{params}"
        with urllib.request.urlopen(url, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8"))
        rate = payload["rates"][target]
        return {
            "ok": True,
            "query": query,
            "result": f"1 {base} = {rate} {target}",
            "rate": rate,
            "base": base,
            "target": target,
            "date": payload.get("date"),
            "source_url": url,
        }
