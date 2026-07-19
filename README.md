# Meridian Multi-Agent Deep Research System

This repo is a focused implementation of the Valiance take-home assignment: a CLI research agent that answers complex questions over a private Meridian Robotics corpus, a SQLite sales database, deterministic tools, and conditional live web lookup.

The default mode uses real LLM calls through OpenAI-compatible chat completions and function/tool calling. It works with Groq, OpenAI, or another compatible provider. The `--offline-demo` mode is included only so the project can be smoke-tested without network access or an API key.

## Framework Choice

This implementation does not use LangGraph, CrewAI, LlamaIndex, or another agent framework. The agent loop is implemented as small Python classes:

- `AgenticResearchSystem` orchestrates planning, subagent dispatch, research loops, synthesis, and verification.
- `ToolRegistry` exposes schema-based tools and executes selected tool calls.
- `TraceRecorder` persists an observable JSONL trace.
- `VectorStore` handles retrieval over the local index.

That choice is intentional for the take-home: the behavior is easy to inspect and explain. The code is organized around framework-like seams, so the planner/researcher/synthesizer/verifier nodes could be moved into LangGraph later without changing the tool contracts.

## Quick Start

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -e .

python -m meridian_research.ingest
```

If `pip install -e .` fails while creating an isolated build environment, run:

```bash
pip install -r requirements.txt
pip install -e . --no-build-isolation
```

Create a local `.env` file for your Groq key:

```bash
cp .env.example .env
```

Then edit `.env`:

```bash
GROQ_API_KEY=your_actual_groq_key_here
MERIDIAN_LLM_PROVIDER=groq
MERIDIAN_MODEL=llama-3.3-70b-versatile
GROQ_BASE_URL=https://api.groq.com/openai/v1
```

The app loads `.env` automatically. You can also set the same values with shell exports instead:

```bash
export GROQ_API_KEY="your_actual_groq_key_here"
export MERIDIAN_LLM_PROVIDER="groq"
export MERIDIAN_MODEL="llama-3.3-70b-versatile"
```

Run a live Groq-backed query:

```bash
python -m meridian_research "What is the difference in battery life between the Meridian M-100 and M-300, and how much more does the M-300 cost?"
```

If you see an API-key error, check which `.env` file the app is reading:

```bash
python -m meridian_research --check-config
```

The output should show `dotenv_exists=True`, `llm_provider=groq`, and `api_key_loaded=True`. If `dotenv_exists=False`, put `.env` in the exact project folder you are running from.

If Groq returns `403` with `error code: 1010`, Cloudflare is blocking the request based on the HTTP client signature. The built-in client sends a browser-like `User-Agent` to avoid Python `urllib`'s default signature. If the error still persists, try a different network/VPN setting or swap the tiny standard-library client for the official Groq SDK.

If Groq returns `429` for tokens per minute, the system is making real multi-step agent calls. A typical run uses planner, researcher, synthesis, and optional verification calls. For a live demo on a low TPM tier, add this to `.env`:

```bash
MERIDIAN_ENABLE_VERIFICATION=false
MERIDIAN_LLM_TOOL_RESULT_CHARS=3000
MERIDIAN_SYNTHESIS_EVIDENCE_CHARS=700
```

Then wait for the retry window shown by Groq and run again.

Optional configuration:

```bash
export GROQ_BASE_URL="https://api.groq.com/openai/v1"
export MERIDIAN_MAX_TOOL_ROUNDS=8
export MERIDIAN_PARALLEL_SUBAGENTS=3
export MERIDIAN_TRACE_DIR="traces"
```

OpenAI-compatible fallback:

```bash
export OPENAI_API_KEY="..."
export MERIDIAN_LLM_PROVIDER="openai"
export MERIDIAN_MODEL="gpt-4o-mini"
export OPENAI_BASE_URL="https://api.openai.com/v1"
```

Offline smoke test:

```bash
python -m meridian_research --offline-demo "What was Meridian's revenue growth from Q1 to Q4 FY2025, in percent?"
python scripts/run_examples.py
python scripts/run_regression.py
python -m unittest discover -s tests
```

Before pushing to a remote branch:

```bash
python scripts/prepush_check.py
git status --short
```

Commit `.env.example`, not `.env`. The real `.env` file is intentionally ignored because it contains personal API keys.

## Corpus

The provided assignment data is pinned under `data/corpus/`:

- `01_Meridian_Product_Catalog.pdf`
- `02_Meridian_FY2025_Financials.pdf`
- `03_Meridian_Employee_Handbook.pdf`
- `04_Meridian_Support_Warranty.pdf`
- `05_Meridian_Sales_Data.sqlite`

Ingestion uses `pdfplumber` to extract page text and tables. Each chunk keeps:

- source filename
- page number
- chunk id
- citation string
- text including rendered tables

The local retrieval index is persisted in `data/index/` as:

- `chunks.json`
- `index_meta.json`
- `vectors.npy`
- `document_metadata.json`
- `tables.json`

The index has separate text and table chunks. Table chunks keep table index, header text, row count, source, page, and citation. This matters because many assignment questions target numeric facts stored in tables.

The default local ranker is hybrid in structure:

- sparse lexical TF-IDF cosine
- table/entity metadata bonuses
- optional dense semantic vectors from an embeddings endpoint

To add dense semantic vectors:

```bash
export MERIDIAN_EMBEDDING_MODEL="text-embedding-3-small"
export MERIDIAN_EMBEDDING_API_KEY="..."
export MERIDIAN_EMBEDDING_BASE_URL="https://api.openai.com/v1"
python -m meridian_research.ingest --build-semantic-index
```

Groq is used for chat/tool-calling in this setup. If the chosen Groq account/model does not provide embeddings, use a separate OpenAI-compatible embeddings provider for the dense index.

## Architecture

```mermaid
flowchart TD
    A["CLI question"] --> B["Planner agent"]
    B --> C{"Single task or fanout?"}
    C --> D["Research subagent"]
    C --> E["Async scoped subagents"]
    D --> F["Tool registry"]
    E --> F
    F --> G["knowledge_base_search"]
    F --> H["sql_query"]
    F --> I["compute"]
    F --> J["web_search"]
    G --> K["Evidence store"]
    H --> K
    I --> K
    J --> K
    K --> L["Synthesis agent"]
    L --> M["Claim extraction verifier"]
    M --> N["Cited brief + readable trace"]
```

## Agent Flow

1. The CLI accepts one natural-language question.
2. The planner creates a compact JSON route:
   - `single` for normal questions
   - `fanout` for broad briefs with independent areas
3. A scoped researcher loops with tool calling enabled.
4. The model chooses tools and arguments.
5. Tool results are appended back into the loop.
6. The researcher stops when evidence is sufficient.
7. The synthesizer writes a cited brief from collected evidence only.
8. The verifier extracts atomic claims and checks those claims against evidence.
9. The CLI prints the answer plus a readable trace.

For fanout plans, subagents run concurrently with `ThreadPoolExecutor`, controlled by `MERIDIAN_PARALLEL_SUBAGENTS`.

## Tools

The model sees these real function/tool schemas:

- `knowledge_base_search(query, top_k, source_hint, document_kind, content_type, page_start, page_end)`
  - Searches the private PDF corpus.
  - Returns chunk text, page citation, score, and source.
  - Supports document-level and table/text metadata filters.
  - Returns a retrieval evaluation with top score, confidence, table hits, and a `should_rewrite_query` flag.

- `sql_query(query)`
  - Executes read-only SQL against `05_Meridian_Sales_Data.sqlite`.
  - Allows only single `SELECT` or `WITH` statements.
  - Rejects mutation and administrative SQL.

- `compute(expression, label)`
  - Runs deterministic arithmetic through a safe AST evaluator.
  - Used for differences, percent change, totals, and conversions.

- `web_search(query)`
  - Conditional live lookup for facts not present in the corpus.
  - Currently supports exchange-rate lookup through the Frankfurter API.
  - In offline demo mode, returns a clearly marked fixture result.

## Agentic RAG Design

This is intentionally not a single fixed lookup. The researcher may:

- decide whether to use the corpus at all
- choose retrieval queries dynamically
- use document filters and table-only retrieval when appropriate
- evaluate retrieval confidence and rewrite weak queries
- retry when an initial result is insufficient
- avoid superseded Appendix A product values unless the user asks for 2024
- call SQL for exact sales aggregation
- call compute after extracting numeric facts
- call web only when the KB cannot contain the needed live fact
- stop once the evidence is enough

The loop is bounded by `MERIDIAN_MAX_TOOL_ROUNDS` to keep it from spiraling.

## Scalability Notes

The project now addresses the 10k+ document concerns in concrete ways:

- Semantic embeddings and hybrid retrieval: optional dense vectors are supported through an OpenAI-compatible embeddings endpoint and fused with lexical/table-aware retrieval.
- Document-level metadata filters: KB search accepts source, document kind, content type, and page filters.
- Table-specific extraction and indexing: ingestion creates dedicated table chunks and a `tables.json` catalog.
- Query rewriting with retrieval evaluation: each KB result includes confidence and `should_rewrite_query`, and the researcher prompt tells the agent to refine weak searches.
- Persistent trace storage: every run writes a JSONL trace under `MERIDIAN_TRACE_DIR`.
- Async fanout for subagents: broad briefs can dispatch scoped subagents concurrently.
- Stronger verification: the verifier extracts atomic claims, then checks each against the evidence pack.
- Regression tests over a gold set: `tests/gold_queries.json`, `scripts/run_regression.py`, and `tests/test_gold_regression.py`.

## Retrieval vs Direct Answer

The system should not directly answer Meridian-specific facts from model memory. The prompt routes internal facts to `knowledge_base_search` or `sql_query`. It can answer directly only for generic framing, such as explaining that a missing region means the PTO answer is conditional.

The conditional web rule is explicit: use `web_search` only for live facts outside the private corpus, such as today's exchange rate.

## Keeping Subagents Scoped

The planner creates small subtasks with expected tools. For example, the broad brief query fans out into:

- product range
- FY2025 financial health
- warranty terms

Each subagent receives the original question, its own sub-question, and the shared tool policy. It does not receive permission to rewrite the user's goal or browse unrelated topics.

## Observability

Every run prints a trace showing:

- planner decisions
- subagent dispatches
- every tool selected
- tool arguments
- summarized tool results
- synthesis and verification events

Every run automatically writes a persistent machine-readable JSONL trace under `traces/` unless `MERIDIAN_TRACE_DIR` is changed. You can also write a copy to a specific path:

```bash
python -m meridian_research --jsonl-trace traces/run.jsonl "What was the total sales volume for the 'Meridian M-200' in the EMEA region during Q2?"
```

## Sample Transcripts

Generated transcripts are in `transcripts/`:

- `01_product_compute.md`
- `04_kb_insufficient_web.md`
- `05_broad_decomposable_brief.md`
- `06_structured_sql.md`

The checked-in transcripts were generated with `--offline-demo` because this build environment does not have an API key or network access. To produce submission transcripts with real Groq LLM calls, set `GROQ_API_KEY` and run:

```bash
export GROQ_API_KEY="..."
export MERIDIAN_LLM_PROVIDER="groq"
export MERIDIAN_MODEL="llama-3.3-70b-versatile"
python -m meridian_research --transcript transcripts/01_product_compute_live.md "What is the difference in battery life between the Meridian M-100 and M-300, and how much more does the M-300 cost?"
python -m meridian_research --transcript transcripts/04_kb_insufficient_web_live.md "Meridian's full-year FY2025 revenue was in USD. What is that amount in EUR at today's exchange rate?"
python -m meridian_research --transcript transcripts/05_broad_decomposable_brief_live.md "Give me a short brief on Meridian's product range, its FY2025 financial health, and its warranty terms."
```

## Design Tradeoffs

- Dependency-light vector store: easy to inspect and run, but a production 10k+ corpus should move vectors and metadata into a durable retrieval backend.
- Page/table chunks: good citations and table integrity for this corpus, but larger PDFs may need richer layout parsing and section hierarchy.
- Prompt-mediated tool calling: simple and transparent, but production systems should add stronger structured-output validation and retry policies.
- Web tool scope: exchange rates are implemented because the example needs them. A general web search connector would be the next extension.
- Offline demo path: useful for reproducibility in restricted environments, but not a substitute for the required real LLM mode.

## Next Production Steps

The code now has hooks for scale, but the next production upgrades would be:

- durable vector DB and document store instead of local NumPy/JSON files
- background ingestion jobs with checksums and incremental re-indexing
- better table structure extraction with cell coordinates
- retrieval benchmarks over a larger labeled question set
- async HTTP client for high-concurrency LLM/tool workloads
- authorization and data-access policies per corpus
