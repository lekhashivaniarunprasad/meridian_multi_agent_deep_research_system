from __future__ import annotations

import unittest
from pathlib import Path

from meridian_research.config import Settings
from meridian_research.retrieval import VectorStore, build_index
from meridian_research.tools.compute import ComputeTool
from meridian_research.tools.sql import SQLQueryTool


ROOT = Path(__file__).resolve().parents[1]


class ToolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.settings = Settings.from_env(project_root=ROOT, offline_demo=True)
        build_index(cls.settings.corpus_dir, cls.settings.index_dir)

    def test_retrieval_returns_page_citation(self) -> None:
        store = VectorStore(self.settings.index_dir)
        results = store.search("2025 Full Specification Matrix M-100 M-300 battery life", top_k=3)
        citations = {row["citation"] for row in results}
        self.assertIn("01_Meridian_Product_Catalog.pdf, p. 1", citations)

    def test_compute_safe_arithmetic(self) -> None:
        result = ComputeTool().run("round(((13900 - 8420) / 8420) * 100, 2)")
        self.assertEqual(result["result"], 65.08)

    def test_sql_sales_volume(self) -> None:
        tool = SQLQueryTool(self.settings.sqlite_path)
        result = tool.run(
            "SELECT SUM(quantity) AS total_sales_volume "
            "FROM sales "
            "WHERE model = 'M-200' AND region = 'EMEA' "
            "AND transaction_date BETWEEN '2024-04-01' AND '2024-06-30'"
        )
        self.assertEqual(result["rows"][0][0], 48)

    def test_sql_rejects_mutation(self) -> None:
        tool = SQLQueryTool(self.settings.sqlite_path)
        with self.assertRaises(ValueError):
            tool.run("DELETE FROM sales")


if __name__ == "__main__":
    unittest.main()
