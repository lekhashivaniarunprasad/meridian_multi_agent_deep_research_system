from __future__ import annotations

import json
import unittest
from pathlib import Path

from meridian_research.agents import AgenticResearchSystem
from meridian_research.config import Settings


ROOT = Path(__file__).resolve().parents[1]
GOLD_PATH = Path(__file__).with_name("gold_queries.json")


class GoldRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.settings = Settings.from_env(project_root=ROOT, offline_demo=True)
        cls.gold = json.loads(GOLD_PATH.read_text(encoding="utf-8"))

    def test_gold_queries_offline_demo(self) -> None:
        for case in self.gold:
            with self.subTest(case=case["id"]):
                system = AgenticResearchSystem(self.settings)
                result = system.run(case["question"])
                for expected in case["expected_substrings"]:
                    self.assertIn(expected, result.answer)
                tools_used = {
                    event.data.get("tool")
                    for event in result.trace.events
                    if event.event == "tool_result_observed"
                }
                for tool in case["expected_tools"]:
                    self.assertIn(tool, tools_used)


if __name__ == "__main__":
    unittest.main()
