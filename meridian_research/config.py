from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv(path: Path) -> bool:
    """Load simple KEY=VALUE pairs without adding a runtime dependency."""
    if not path.exists():
        return False
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)
    return True


def _load_first_dotenv(paths: list[Path]) -> Path:
    for path in paths:
        if _load_dotenv(path):
            return path
    return paths[0]


@dataclass(frozen=True)
class Settings:
    project_root: Path
    dotenv_path: Path
    corpus_dir: Path
    index_dir: Path
    sqlite_path: Path
    llm_provider: str
    model: str
    api_key: str | None
    api_base_url: str
    offline_demo: bool
    max_tool_rounds: int
    trace_dir: Path
    parallel_subagents: int
    retrieval_mode: str
    lexical_weight: float
    semantic_weight: float
    embedding_model: str | None
    embedding_api_key: str | None
    embedding_base_url: str
    enable_verification: bool
    llm_tool_result_chars: int
    synthesis_evidence_chars: int
    llm_min_seconds_between_calls: float
    llm_max_retries: int

    @classmethod
    def from_env(cls, project_root: Path | None = None, offline_demo: bool | None = None) -> "Settings":
        root = project_root or Path(__file__).resolve().parents[1]
        dotenv_path = _load_first_dotenv([root / ".env", Path.cwd() / ".env"])
        corpus_dir = Path(os.getenv("MERIDIAN_CORPUS_DIR", root / "data" / "corpus"))
        index_dir = Path(os.getenv("MERIDIAN_INDEX_DIR", root / "data" / "index"))
        sqlite_path = Path(
            os.getenv(
                "MERIDIAN_SQLITE_PATH",
                corpus_dir / "05_Meridian_Sales_Data.sqlite",
            )
        )
        provider = os.getenv("MERIDIAN_LLM_PROVIDER", "").strip().lower()
        if not provider:
            provider = "groq" if os.getenv("GROQ_API_KEY") else "openai"
        if provider == "groq":
            default_model = "llama-3.3-70b-versatile"
            default_base_url = "https://api.groq.com/openai/v1"
            api_key = os.getenv("GROQ_API_KEY") or os.getenv("OPENAI_API_KEY")
            api_base_url = os.getenv("GROQ_BASE_URL") or os.getenv("OPENAI_BASE_URL") or default_base_url
        else:
            default_model = "gpt-4o-mini"
            default_base_url = "https://api.openai.com/v1"
            api_key = os.getenv("OPENAI_API_KEY") or os.getenv("GROQ_API_KEY")
            api_base_url = os.getenv("OPENAI_BASE_URL") or os.getenv("GROQ_BASE_URL") or default_base_url
        env_offline = os.getenv("MERIDIAN_OFFLINE_DEMO", "").strip().lower() in {"1", "true", "yes"}
        return cls(
            project_root=root,
            dotenv_path=dotenv_path,
            corpus_dir=corpus_dir,
            index_dir=index_dir,
            sqlite_path=sqlite_path,
            llm_provider=provider,
            model=os.getenv("MERIDIAN_MODEL", default_model),
            api_key=api_key,
            api_base_url=api_base_url,
            offline_demo=env_offline if offline_demo is None else offline_demo,
            max_tool_rounds=int(os.getenv("MERIDIAN_MAX_TOOL_ROUNDS", "8")),
            trace_dir=Path(os.getenv("MERIDIAN_TRACE_DIR", root / "traces")),
            parallel_subagents=int(os.getenv("MERIDIAN_PARALLEL_SUBAGENTS", "3")),
            retrieval_mode=os.getenv("MERIDIAN_RETRIEVAL_MODE", "hybrid").strip().lower(),
            lexical_weight=float(os.getenv("MERIDIAN_LEXICAL_WEIGHT", "0.72")),
            semantic_weight=float(os.getenv("MERIDIAN_SEMANTIC_WEIGHT", "0.28")),
            embedding_model=os.getenv("MERIDIAN_EMBEDDING_MODEL"),
            embedding_api_key=os.getenv("MERIDIAN_EMBEDDING_API_KEY") or os.getenv("OPENAI_API_KEY"),
            embedding_base_url=os.getenv("MERIDIAN_EMBEDDING_BASE_URL", "https://api.openai.com/v1"),
            enable_verification=os.getenv("MERIDIAN_ENABLE_VERIFICATION", "true").strip().lower()
            not in {"0", "false", "no"},
            llm_tool_result_chars=int(os.getenv("MERIDIAN_LLM_TOOL_RESULT_CHARS", "4500")),
            synthesis_evidence_chars=int(os.getenv("MERIDIAN_SYNTHESIS_EVIDENCE_CHARS", "900")),
            llm_min_seconds_between_calls=float(os.getenv("MERIDIAN_LLM_MIN_SECONDS_BETWEEN_CALLS", "0")),
            llm_max_retries=int(os.getenv("MERIDIAN_LLM_MAX_RETRIES", "3")),
        )
