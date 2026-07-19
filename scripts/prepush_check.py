from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".git", ".venv", "__pycache__", ".pytest_cache", "traces"}
SKIP_SUFFIXES = {".pdf", ".sqlite", ".npy", ".zip", ".png", ".jpg", ".jpeg", ".gif"}
SECRET_PATTERNS = [
    re.compile(r"gsk_[A-Za-z0-9_-]{20,}"),
    re.compile(r"sk-[A-Za-z0-9_-]{20,}"),
    re.compile(
        r"(GROQ_API_KEY|OPENAI_API_KEY|MERIDIAN_EMBEDDING_API_KEY)\s*=\s*[\"']?"
        r"(?!replace|your_|their_|\.\.\.|$)[^\"'\s#]+"
    ),
]


def tracked(path: Path) -> bool:
    try:
        subprocess.run(
            ["git", "ls-files", "--error-unmatch", str(path.relative_to(ROOT))],
            cwd=ROOT,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
        )
        return True
    except Exception:
        return False


def iter_text_files() -> list[Path]:
    files: list[Path] = []
    for path in ROOT.rglob("*"):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if not path.is_file() or path.suffix.lower() in SKIP_SUFFIXES:
            continue
        if path.name == ".env":
            continue
        files.append(path)
    return files


def main() -> int:
    failures: list[str] = []
    env_path = ROOT / ".env"
    if env_path.exists() and tracked(env_path):
        failures.append(".env is tracked by git. Remove it from the index before pushing.")

    for path in iter_text_files():
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for pattern in SECRET_PATTERNS:
            if pattern.search(text):
                failures.append(f"Possible secret found in {path.relative_to(ROOT)}")
                break

    if failures:
        print("Pre-push check failed:")
        for failure in failures:
            print(f"- {failure}")
        print("\nKeep real keys only in local .env, and commit .env.example instead.")
        return 1

    print("Pre-push check passed: no tracked .env or obvious API keys found.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
