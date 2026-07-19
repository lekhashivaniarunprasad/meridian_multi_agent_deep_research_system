from __future__ import annotations

import subprocess
import sys
import os
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PYTHON = sys.executable
QUERIES = {
    "01_product_compute.md": "What is the difference in battery life between the Meridian M-100 and M-300, and how much more does the M-300 cost?",
    "04_kb_insufficient_web.md": "Meridian's full-year FY2025 revenue was in USD. What is that amount in EUR at today's exchange rate?",
    "05_broad_decomposable_brief.md": "Give me a short brief on Meridian's product range, its FY2025 financial health, and its warranty terms.",
    "06_structured_sql.md": "What was the total sales volume for the 'Meridian M-200' in the EMEA region during Q2?",
}


def main() -> int:
    transcript_dir = ROOT / "transcripts"
    transcript_dir.mkdir(exist_ok=True)
    for filename, query in QUERIES.items():
        transcript_path = transcript_dir / filename
        cmd = [
            PYTHON,
            "-m",
            "meridian_research",
            "--offline-demo",
            "--transcript",
            str(transcript_path),
            query,
        ]
        env = os.environ.copy()
        env.setdefault("MERIDIAN_LLM_PROVIDER", "groq")
        env.setdefault("MERIDIAN_MODEL", "llama-3.3-70b-versatile")
        subprocess.run(cmd, cwd=ROOT, check=True, env=env)
    print(f"Wrote {len(QUERIES)} transcripts to {transcript_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
