from __future__ import annotations

import json
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class TraceEvent:
    run_id: str
    timestamp: str
    agent: str
    event: str
    message: str
    data: dict[str, Any] = field(default_factory=dict)


class TraceRecorder:
    def __init__(self, run_id: str | None = None, persist_dir: Path | None = None) -> None:
        self.run_id = run_id or uuid.uuid4().hex[:12]
        self.persist_dir = persist_dir
        self.path = persist_dir / f"{self.run_id}.jsonl" if persist_dir else None
        self._lock = threading.Lock()
        self.events: list[TraceEvent] = []
        if self.persist_dir:
            self.persist_dir.mkdir(parents=True, exist_ok=True)

    def add(self, agent: str, event: str, message: str, data: dict[str, Any] | None = None) -> None:
        item = TraceEvent(
            run_id=self.run_id,
            timestamp=_now_iso(),
            agent=agent,
            event=event,
            message=message,
            data=data or {},
        )
        with self._lock:
            self.events.append(item)
            if self.path:
                with self.path.open("a", encoding="utf-8") as handle:
                    handle.write(
                        json.dumps(
                            {
                                "run_id": item.run_id,
                                "timestamp": item.timestamp,
                                "agent": item.agent,
                                "event": item.event,
                                "message": item.message,
                                "data": item.data,
                            },
                            ensure_ascii=False,
                        )
                        + "\n"
                    )

    def merge(self, other: "TraceRecorder") -> None:
        with self._lock:
            self.events.extend(other.events)
            if self.path:
                with self.path.open("a", encoding="utf-8") as handle:
                    for item in other.events:
                        handle.write(
                            json.dumps(
                                {
                                    "run_id": self.run_id,
                                    "timestamp": item.timestamp,
                                    "agent": item.agent,
                                    "event": item.event,
                                    "message": item.message,
                                    "data": item.data,
                                },
                                ensure_ascii=False,
                            )
                            + "\n"
                        )

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.to_jsonl() + "\n", encoding="utf-8")

    def persisted_path(self) -> Path | None:
        return self.path

    def as_dicts(self) -> list[dict[str, Any]]:
        with self._lock:
            events = list(self.events)
        return [
            {
                "run_id": item.run_id,
                "timestamp": item.timestamp,
                "agent": item.agent,
                "event": item.event,
                "message": item.message,
                "data": item.data,
            }
            for item in events
        ]

    def to_jsonl(self) -> str:
        return "\n".join(json.dumps(item, ensure_ascii=False) for item in self.as_dicts())

    def render_text(self) -> str:
        lines = [f"TRACE run_id={self.run_id}"]
        with self._lock:
            events = list(self.events)
        for idx, item in enumerate(events, start=1):
            lines.append(f"{idx:02d}. [{item.agent}] {item.event}: {item.message}")
            if item.data:
                lines.append("    " + json.dumps(item.data, ensure_ascii=False)[:1600])
        if self.path:
            try:
                display_path = self.path.relative_to(Path.cwd())
            except ValueError:
                display_path = self.path
            lines.append(f"persisted_trace: {display_path}")
        return "\n".join(lines)
