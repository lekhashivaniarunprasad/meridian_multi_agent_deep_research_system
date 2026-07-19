from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from meridian_research.agents import AgenticResearchSystem
from meridian_research.config import Settings


GOLD_PATH = ROOT / "tests" / "gold_queries.json"


def main() -> int:
    settings = Settings.from_env(project_root=ROOT, offline_demo=True)
    cases = json.loads(GOLD_PATH.read_text(encoding="utf-8"))
    failures: list[str] = []
    for case in cases:
        system = AgenticResearchSystem(settings)
        result = system.run(case["question"])
        missing = [text for text in case["expected_substrings"] if text not in result.answer]
        tools_used = {
            event.data.get("tool")
            for event in result.trace.events
            if event.event == "tool_result_observed"
        }
        missing_tools = [tool for tool in case["expected_tools"] if tool not in tools_used]
        if missing or missing_tools:
            failures.append(
                f"{case['id']}: missing_text={missing or []}, missing_tools={missing_tools or []}"
            )
    if failures:
        print("Regression failures:")
        for failure in failures:
            print("-", failure)
        return 1
    print(f"All {len(cases)} gold regression cases passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
