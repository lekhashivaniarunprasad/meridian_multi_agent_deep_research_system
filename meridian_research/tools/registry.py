from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


class Tool(Protocol):
    name: str
    schema: dict[str, Any]

    def run(self, **kwargs: Any) -> dict[str, Any]:
        ...


@dataclass
class ToolRegistry:
    tools: dict[str, Tool]

    @classmethod
    def from_tools(cls, tools: list[Tool]) -> "ToolRegistry":
        return cls({tool.name: tool for tool in tools})

    def schemas(self) -> list[dict[str, Any]]:
        return [tool.schema for tool in self.tools.values()]

    def execute(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name not in self.tools:
            return {"ok": False, "error": f"Unknown tool: {name}"}
        try:
            return self.tools[name].run(**arguments)
        except Exception as exc:  # Tool errors are evidence for the agent, not process crashes.
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
