from __future__ import annotations

import argparse
from pathlib import Path

from .config import Settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the Meridian multi-agent deep research CLI.")
    parser.add_argument("question", nargs="*", help="Natural-language research question.")
    parser.add_argument("--offline-demo", action="store_true", help="Run deterministic smoke-test mode without LLM/API calls.")
    parser.add_argument("--reindex", action="store_true", help="Rebuild the local vector index before answering.")
    parser.add_argument("--no-trace", action="store_true", help="Print only the final research brief.")
    parser.add_argument("--transcript", type=Path, help="Write a Markdown transcript to this path.")
    parser.add_argument("--jsonl-trace", type=Path, help="Write machine-readable trace JSONL to this path.")
    parser.add_argument("--check-config", action="store_true", help="Print provider/env configuration and exit.")
    args = parser.parse_args(argv)

    question = " ".join(args.question).strip()
    settings = Settings.from_env(offline_demo=args.offline_demo or None)

    if args.check_config:
        print(f"project_root={settings.project_root}")
        print(f"dotenv_path={settings.dotenv_path}")
        print(f"dotenv_exists={settings.dotenv_path.exists()}")
        print(f"llm_provider={settings.llm_provider}")
        print(f"model={settings.model}")
        print(f"api_base_url={settings.api_base_url}")
        print(f"api_key_loaded={bool(settings.api_key)}")
        print(f"offline_demo={settings.offline_demo}")
        print(f"enable_verification={settings.enable_verification}")
        print(f"llm_tool_result_chars={settings.llm_tool_result_chars}")
        print(f"synthesis_evidence_chars={settings.synthesis_evidence_chars}")
        print(f"llm_min_seconds_between_calls={settings.llm_min_seconds_between_calls}")
        print(f"llm_max_retries={settings.llm_max_retries}")
        return 0

    if not question:
        parser.error("Please provide a research question.")

    from .agents import AgenticResearchSystem
    from .retrieval import build_index

    if args.reindex:
        stats = build_index(settings.corpus_dir, settings.index_dir)
        print(f"Rebuilt index: {stats['chunk_count']} chunks, {stats['vocab_size']} terms.")

    system = AgenticResearchSystem(settings)
    result = system.run(question)
    output = result.render_markdown(include_trace=not args.no_trace)
    print(output)

    if args.transcript:
        args.transcript.parent.mkdir(parents=True, exist_ok=True)
        args.transcript.write_text(output + "\n", encoding="utf-8")
    if args.jsonl_trace:
        result.trace.save(args.jsonl_trace)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
