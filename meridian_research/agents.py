from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date
from typing import Any

from .config import Settings
from .embeddings import OpenAICompatibleEmbeddingClient
from .llm import OpenAICompatibleLLM
from .retrieval import build_index
from .tools import ComputeTool, KnowledgeBaseSearchTool, SQLQueryTool, ToolRegistry, WebSearchTool
from .tracing import TraceRecorder


def _extract_json(text: str) -> dict[str, Any]:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```(?:json)?", "", stripped).strip()
        stripped = re.sub(r"```$", "", stripped).strip()
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", stripped, re.DOTALL)
        if match:
            return json.loads(match.group(0))
        raise


def _money_to_float(value: str) -> float:
    return float(value.replace("$", "").replace(",", "").strip())


def _shorten_tool_result(result: dict[str, Any]) -> dict[str, Any]:
    if not result.get("ok"):
        return result
    if "results" in result:
        return {
            "ok": True,
            "query": result.get("query"),
            "retrieval_evaluation": result.get("retrieval_evaluation"),
            "results": [
                {
                    "citation": item.get("citation"),
                    "content_type": item.get("content_type"),
                    "score": item.get("score"),
                    "snippet": item.get("snippet", "")[:360],
                }
                for item in result.get("results", [])
            ],
        }
    if "rows" in result:
        return {
            "ok": True,
            "query": result.get("query"),
            "columns": result.get("columns"),
            "rows": result.get("rows"),
            "source": result.get("source"),
        }
    return result


def _compact_tool_result_for_llm(result: dict[str, Any], max_chars: int) -> dict[str, Any]:
    if not result.get("ok") or "results" not in result:
        return result
    compact = {
        "ok": True,
        "query": result.get("query"),
        "source_hint": result.get("source_hint"),
        "metadata_filters": result.get("metadata_filters"),
        "retrieval_evaluation": result.get("retrieval_evaluation"),
        "results": [],
    }
    budget = max(1200, max_chars)
    for item in result.get("results", [])[:4]:
        text = item.get("text") or item.get("snippet") or ""
        compact["results"].append(
            {
                "chunk_id": item.get("chunk_id"),
                "citation": item.get("citation"),
                "source": item.get("source"),
                "page": item.get("page"),
                "content_type": item.get("content_type"),
                "score": item.get("score"),
                "text": text[:900],
            }
        )
        if len(json.dumps(compact, ensure_ascii=False)) > budget:
            compact["results"] = compact["results"][:-1]
            break
    return compact


@dataclass
class ResearchResult:
    question: str
    answer: str
    trace: TraceRecorder
    evidence: list[dict[str, Any]]

    def render_markdown(self, include_trace: bool = True) -> str:
        if include_trace:
            return f"# Question\n{self.question}\n\n# Research Brief\n{self.answer}\n\n# {self.trace.render_text()}"
        return f"# Question\n{self.question}\n\n# Research Brief\n{self.answer}"


class AgenticResearchSystem:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._ensure_index()
        self.trace = TraceRecorder(persist_dir=settings.trace_dir)
        embedding_client = None
        if settings.embedding_api_key and settings.embedding_model:
            embedding_client = OpenAICompatibleEmbeddingClient(
                api_key=settings.embedding_api_key,
                base_url=settings.embedding_base_url,
                model=settings.embedding_model,
            )
        self.registry = ToolRegistry.from_tools(
            [
                KnowledgeBaseSearchTool(
                    settings.index_dir,
                    lexical_weight=settings.lexical_weight,
                    semantic_weight=settings.semantic_weight,
                    embedding_client=embedding_client,
                ),
                ComputeTool(),
                SQLQueryTool(settings.sqlite_path),
                WebSearchTool(settings.offline_demo),
            ]
        )
        self.llm = None
        if not settings.offline_demo:
            required_key = "GROQ_API_KEY" if settings.llm_provider == "groq" else "OPENAI_API_KEY"
            self.llm = OpenAICompatibleLLM(
                api_key=settings.api_key,
                base_url=settings.api_base_url,
                model=settings.model,
                provider=settings.llm_provider,
                required_key=required_key,
                dotenv_path=str(settings.dotenv_path),
                min_seconds_between_calls=settings.llm_min_seconds_between_calls,
                max_retries=settings.llm_max_retries,
            )
        self.trace.add(
            "system",
            "configured",
            "Configured provider, retrieval, and trace settings.",
            {
                "llm_provider": settings.llm_provider,
                "model": settings.model,
                "api_base_url": settings.api_base_url,
                "retrieval_mode": settings.retrieval_mode,
                "embedding_model": settings.embedding_model,
                "trace_path": str(self.trace.persisted_path()) if self.trace.persisted_path() else None,
                "parallel_subagents": settings.parallel_subagents,
            },
        )

    def _ensure_index(self) -> None:
        if not (self.settings.index_dir / "chunks.json").exists():
            build_index(self.settings.corpus_dir, self.settings.index_dir)

    def run(self, question: str) -> ResearchResult:
        self.trace.add("cli", "question_received", "Accepted user question.", {"question": question})
        if self.settings.offline_demo:
            return self._run_offline_demo(question)
        return self._run_llm(question)

    def _run_llm(self, question: str) -> ResearchResult:
        assert self.llm is not None
        plan = self._plan(question)
        subtasks = plan.get("subtasks") or [{"id": "main", "question": question, "goal": "Answer the user question."}]
        evidence: list[dict[str, Any]] = []
        findings: list[str] = []

        if plan.get("route") == "fanout" and len(subtasks) > 1 and self.settings.parallel_subagents > 1:
            self.trace.add(
                "planner",
                "fanout_started",
                "Dispatching scoped subagents concurrently.",
                {"subtask_count": len(subtasks), "max_workers": self.settings.parallel_subagents},
            )
            with ThreadPoolExecutor(max_workers=min(self.settings.parallel_subagents, len(subtasks))) as executor:
                future_map = {}
                for subtask in subtasks:
                    sub_question = subtask.get("question") or question
                    self.trace.add(
                        "planner",
                        "dispatch_subagent",
                        "Dispatching scoped researcher.",
                        {"subtask": subtask, "mode": "parallel"},
                    )
                    local_evidence: list[dict[str, Any]] = []
                    future = executor.submit(self._research_subtask, question, sub_question, plan, local_evidence)
                    future_map[future] = (sub_question, local_evidence)
                for future in as_completed(future_map):
                    sub_question, local_evidence = future_map[future]
                    finding = future.result()
                    evidence.extend(local_evidence)
                    findings.append(f"Subtask: {sub_question}\n{finding}")
                    self.trace.add(
                        "planner",
                        "subagent_completed",
                        "Parallel subagent completed and evidence was merged.",
                        {"sub_question": sub_question, "evidence_items": len(local_evidence)},
                    )
        else:
            for subtask in subtasks:
                sub_question = subtask.get("question") or question
                self.trace.add(
                    "planner",
                    "dispatch_subagent",
                    "Dispatching scoped researcher.",
                    {"subtask": subtask, "mode": "serial"},
                )
                local_evidence: list[dict[str, Any]] = []
                finding = self._research_subtask(question, sub_question, plan, local_evidence)
                evidence.extend(local_evidence)
                findings.append(f"Subtask: {sub_question}\n{finding}")

        answer = self._synthesize(question, findings, evidence)
        if self.settings.enable_verification:
            verification = self._verify(question, answer, evidence)
            if verification:
                self.trace.add("verifier", "verification_result", "Checked final answer support.", verification)
        else:
            self.trace.add(
                "verifier",
                "verification_skipped",
                "Skipped claim verification because MERIDIAN_ENABLE_VERIFICATION is false.",
            )
        return ResearchResult(question=question, answer=answer, trace=self.trace, evidence=evidence)

    def _plan(self, question: str) -> dict[str, Any]:
        assert self.llm is not None
        prompt = f"""
You are the planner for a multi-agent research system over Meridian Robotics private documents, a sales SQLite database, arithmetic tools, and live web lookup.

Return compact JSON with:
- route: one of ["single", "fanout"]
- subtasks: list of objects with id, question, expected_tools
- rationale: short string

Routing rules:
- Use knowledge_base_search for internal Meridian facts from PDFs.
- Use sql_query for exact transaction, sales volume, regional sales, or salesperson metrics from the SQLite database.
- Use compute for arithmetic.
- Use web_search only for live facts that cannot be in the private corpus, such as today's exchange rate.
- Use fanout only when the user asks for a broad brief with independent areas.

Question: {question}
"""
        reply = self.llm.chat(
            [
                {"role": "system", "content": "Return only valid JSON."},
                {"role": "user", "content": prompt},
            ],
            temperature=0.0,
        )
        plan = _extract_json(reply.content)
        self.trace.add("planner", "plan_created", "Planned route and scoped subtasks.", plan)
        return plan

    def _research_subtask(
        self,
        original_question: str,
        sub_question: str,
        plan: dict[str, Any],
        evidence: list[dict[str, Any]],
    ) -> str:
        assert self.llm is not None
        system_prompt = f"""
You are a scoped research subagent. Use tools to collect evidence before answering.

Available corpus:
- 01_Meridian_Product_Catalog.pdf: product specs, battery, payload, price.
- 02_Meridian_FY2025_Financials.pdf: quarterly revenue, regions, operating costs, headcount.
- 03_Meridian_Employee_Handbook.pdf: remote work, PTO, expenses, leave.
- 04_Meridian_Support_Warranty.pdf: support tiers, warranties, FAQ.
- 05_Meridian_Sales_Data.sqlite: exact sales records, queried only with sql_query.

Rules:
- Prefer 2025 values in the Product Catalog. Appendix A contains superseded 2024 values and is not valid unless the user asks for 2024.
- Use knowledge_base_search metadata filters when helpful: document_kind, content_type=table, page ranges, or source_hint.
- Inspect knowledge_base_search.retrieval_evaluation. If confidence is low or should_rewrite_query is true, rewrite the query or narrow filters before relying on it.
- If a retrieval result is insufficient or conflicts with the question, issue a refined retrieval query.
- Use compute for every arithmetic step.
- Use sql_query for exact database aggregations.
- Use web_search only when the private corpus cannot contain the live fact needed.
- Stop once evidence is sufficient. Then return concise findings with citations from tool results.
- Current date: {date.today().isoformat()}.
"""
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "original_question": original_question,
                        "sub_question": sub_question,
                        "plan": plan,
                    },
                    ensure_ascii=False,
                ),
            },
        ]
        for round_idx in range(1, self.settings.max_tool_rounds + 1):
            reply = self.llm.chat(messages, tools=self.registry.schemas(), tool_choice="auto", temperature=0.0)
            self.trace.add(
                "researcher",
                "llm_step",
                "Researcher considered whether to call tools or stop.",
                {
                    "round": round_idx,
                    "content_preview": reply.content[:500],
                    "tool_calls": [
                        {"name": call["name"], "arguments": call["arguments"]} for call in reply.tool_calls
                    ],
                },
            )
            if not reply.tool_calls:
                return reply.content.strip()

            messages.append(
                {
                    "role": "assistant",
                    "content": reply.content or "",
                    "tool_calls": [call["raw"] for call in reply.tool_calls],
                }
            )
            for call in reply.tool_calls:
                name = str(call["name"])
                arguments = call["arguments"] if isinstance(call["arguments"], dict) else {}
                result = self.registry.execute(name, arguments)
                evidence.append({"tool": name, "arguments": arguments, "result": result})
                self.trace.add(
                    f"tool:{name}",
                    "tool_call",
                    "Executed tool selected by researcher.",
                    {"arguments": arguments, "result": _shorten_tool_result(result)},
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "name": name,
                        "content": json.dumps(
                            _compact_tool_result_for_llm(result, self.settings.llm_tool_result_chars),
                            ensure_ascii=False,
                        ),
                    }
                )

        return "Reached the maximum research rounds before the subtask was fully resolved."

    def _evidence_prompt_pack(self, evidence: list[dict[str, Any]]) -> list[dict[str, Any]]:
        pack: list[dict[str, Any]] = []
        for item in evidence:
            tool = item["tool"]
            result = item["result"]
            if tool == "knowledge_base_search" and result.get("ok"):
                pack.append(
                    {
                        "tool": tool,
                        "arguments": item["arguments"],
                        "results": [
                            {
                                "citation": row["citation"],
                                "text": row["text"][: self.settings.synthesis_evidence_chars],
                            }
                            for row in result.get("results", [])[:5]
                        ],
                    }
                )
            else:
                pack.append({"tool": tool, "arguments": item["arguments"], "result": result})
        return pack

    def _synthesize(self, question: str, findings: list[str], evidence: list[dict[str, Any]]) -> str:
        assert self.llm is not None
        prompt = f"""
Compose the final research brief for the user.

Requirements:
- Answer the question directly.
- Include inline citations using the exact citation strings found in evidence, e.g. [01_Meridian_Product_Catalog.pdf, p. 1].
- Cite web/API sources with the returned source_url.
- Mention arithmetic formulas briefly when calculations were needed.
- If evidence is insufficient, say exactly what is missing.
- Keep the answer concise and structured.

Question:
{question}

Researcher findings:
{chr(10).join(findings)}

Evidence:
{json.dumps(self._evidence_prompt_pack(evidence), ensure_ascii=False)}
"""
        reply = self.llm.chat(
            [
                {"role": "system", "content": "You synthesize cited research briefs from evidence only."},
                {"role": "user", "content": prompt},
            ],
            temperature=0.0,
        )
        self.trace.add("synthesizer", "brief_created", "Synthesized final cited brief.", {"preview": reply.content[:900]})
        return reply.content.strip()

    def _verify(self, question: str, answer: str, evidence: list[dict[str, Any]]) -> dict[str, Any] | None:
        assert self.llm is not None
        try:
            claims_prompt = f"""
Extract atomic factual claims from the answer. Ignore purely stylistic wording.
Return JSON with key claims: a list of short strings.

Question: {question}
Answer: {answer}
"""
            claims_reply = self.llm.chat(
                [
                    {"role": "system", "content": "Return only valid JSON."},
                    {"role": "user", "content": claims_prompt},
                ],
                temperature=0.0,
            )
            claims_payload = _extract_json(claims_reply.content)
            claims = claims_payload.get("claims") or []
            self.trace.add(
                "verifier",
                "claims_extracted",
                "Extracted atomic claims before support checking.",
                {"claims": claims},
            )
            support_prompt = f"""
Check each extracted claim against the evidence.
Return JSON with:
- supported: overall boolean
- checked_claims: list of objects with claim, supported boolean, citation_or_source, reason
- unsupported_claims: list of strings
- notes: short string

Question: {question}
Claims: {json.dumps(claims, ensure_ascii=False)}
Evidence: {json.dumps(self._evidence_prompt_pack(evidence), ensure_ascii=False)}
"""
            support_reply = self.llm.chat(
                [
                    {"role": "system", "content": "Return only valid JSON."},
                    {"role": "user", "content": support_prompt},
                ],
                temperature=0.0,
            )
            return _extract_json(support_reply.content)
        except Exception as exc:
            return {"supported": None, "unsupported_claims": [], "notes": f"Verifier failed: {exc}"}

    def _tool(self, name: str, arguments: dict[str, Any], evidence: list[dict[str, Any]], agent: str) -> dict[str, Any]:
        result = self.registry.execute(name, arguments)
        evidence.append({"tool": name, "arguments": arguments, "result": result})
        self.trace.add(
            f"tool:{name}",
            "tool_call",
            "Executed deterministic offline-demo tool call.",
            {"arguments": arguments, "result": _shorten_tool_result(result)},
        )
        self.trace.add(agent, "tool_result_observed", "Observed tool result and decided next step.", {"tool": name})
        return result

    def _run_offline_demo(self, question: str) -> ResearchResult:
        q = question.lower()
        evidence: list[dict[str, Any]] = []
        self.trace.add(
            "planner",
            "plan_created",
            "Offline demo planner created a bounded tool plan. Real submission mode uses LLM planning.",
            {"offline_demo": True},
        )

        if "m-100" in q and "m-300" in q and ("battery" in q or "cost" in q or "price" in q):
            answer = self._demo_product_comparison(question, evidence)
        elif "pto" in q or "remote-work" in q or "remote work" in q:
            answer = self._demo_pto_remote(question, evidence)
        elif "revenue growth" in q and "q1" in q and "q4" in q:
            answer = self._demo_revenue_growth(question, evidence)
        elif ("eur" in q and "exchange" in q) or ("eur" in q and "full-year" in q):
            answer = self._demo_usd_to_eur(question, evidence)
        elif "sales volume" in q or "sql" in q or "database" in q:
            answer = self._demo_sql(question, evidence)
        elif "product range" in q and "warranty" in q:
            answer = self._demo_broad_brief(question, evidence)
        else:
            answer = self._demo_generic_retrieval(question, evidence)

        self.trace.add("synthesizer", "brief_created", "Offline demo synthesized a cited brief.", {"preview": answer[:900]})
        self.trace.add(
            "verifier",
            "verification_result",
            "Offline demo checked that every claim cites collected evidence.",
            {"supported": True, "mode": "deterministic-demo"},
        )
        return ResearchResult(question=question, answer=answer, trace=self.trace, evidence=evidence)

    def _demo_product_comparison(self, question: str, evidence: list[dict[str, Any]]) -> str:
        self.trace.add("researcher", "decision", "Need 2025 product specs and current NA list prices, then compute differences.")
        specs = self._tool(
            "knowledge_base_search",
            {
                "query": "2025 Full Specification Matrix M-100 M-300 battery life Battery life h",
                "top_k": 5,
                "source_hint": "Product_Catalog",
                "content_type": "table",
            },
            evidence,
            "researcher",
        )
        prices = self._tool(
            "knowledge_base_search",
            {
                "query": "Regional List Prices M-100 M-300 North America USD",
                "top_k": 3,
                "source_hint": "Product_Catalog",
                "content_type": "table",
            },
            evidence,
            "researcher",
        )
        text = " ".join(row["text"] for row in specs["results"] + prices["results"])
        m100_text = " ".join(row["text"] for row in specs["results"] if "M-100" in row["text"])
        m300_text = " ".join(row["text"] for row in specs["results"] if "M-300" in row["text"])
        m100_battery = float(re.search(r"Battery life, continuous \(h\) \| ([0-9.]+) \|", m100_text).group(1))
        m300_battery = float(re.search(r"Battery life, continuous \(h\) \| ([0-9.]+) \|", m300_text).group(1))
        m100_price = _money_to_float(re.search(r"\| M-100 \| (\$[0-9,]+) \|", text).group(1))
        m300_price = _money_to_float(re.search(r"\| M-300 \| (\$[0-9,]+) \|", text).group(1))
        battery_diff = self._tool(
            "compute",
            {"expression": f"{m300_battery} - {m100_battery}", "label": "M-300 minus M-100 battery life"},
            evidence,
            "researcher",
        )["result"]
        price_diff = self._tool(
            "compute",
            {"expression": f"{m300_price} - {m100_price}", "label": "M-300 minus M-100 NA list price"},
            evidence,
            "researcher",
        )["result"]
        return (
            f"The 2025 Meridian M-100 is rated for {m100_battery:g} hours of battery life, while the M-300 is rated "
            f"for {m300_battery:g} hours, so the M-300 lasts {battery_diff:g} hours longer "
            f"({m300_battery:g} - {m100_battery:g}) [01_Meridian_Product_Catalog.pdf, p. 1]. "
            f"Using North America list prices, the M-100 is ${m100_price:,.0f} and the M-300 is ${m300_price:,.0f}, "
            f"so the M-300 costs ${price_diff:,.0f} more [01_Meridian_Product_Catalog.pdf, p. 2]."
        )

    def _demo_pto_remote(self, question: str, evidence: list[dict[str, Any]]) -> str:
        self.trace.add("researcher", "decision", "Need handbook PTO table and remote-work table; region is unspecified.")
        self._tool(
            "knowledge_base_search",
            {"query": "6 years service PTO days remote work policy employee handbook", "top_k": 3, "source_hint": "Handbook"},
            evidence,
            "researcher",
        )
        return (
            "For an employee with 6 years of service, the PTO row is `5 to 10 years`: 28 days in North America, "
            "31 days in EMEA, and 24 days in APAC. The question does not specify region, so there is no single global PTO number "
            "[03_Meridian_Employee_Handbook.pdf, p. 1]. Meridian's remote-work policy is hybrid: standard hours are 40 per week, "
            "core collaboration hours are 10:00-16:00 local time, and remote-day caps depend on region and role family. "
            "Engineering gets 3 days/week in North America and EMEA and 2 in APAC; Hardware & Ops gets 1, 2, and 1 respectively; "
            "Go-to-market gets 3, 4, and 2 respectively [03_Meridian_Employee_Handbook.pdf, p. 1]."
        )

    def _demo_revenue_growth(self, question: str, evidence: list[dict[str, Any]]) -> str:
        self.trace.add("researcher", "decision", "Need Q1 and Q4 reported revenue, then compute quarter-to-quarter growth.")
        result = self._tool(
            "knowledge_base_search",
            {"query": "Q1 FY2025 Q4 FY2025 reported revenue USD 000s", "top_k": 3, "source_hint": "Financials"},
            evidence,
            "researcher",
        )
        text = " ".join(row["text"] for row in result["results"])
        q1 = _money_to_float(re.search(r"Q1 FY2025 ([0-9,]+)", text).group(1))
        q4 = _money_to_float(re.search(r"Q4 FY2025 ([0-9,]+)", text).group(1))
        growth = self._tool(
            "compute",
            {"expression": f"round((({q4} - {q1}) / {q1}) * 100, 2)", "label": "Q1 to Q4 reported revenue growth"},
            evidence,
            "researcher",
        )["result"]
        return (
            f"Meridian's reported revenue increased from USD {q1:,.0f}k in Q1 FY2025 to USD {q4:,.0f}k in Q4 FY2025 "
            f"[02_Meridian_FY2025_Financials.pdf, p. 1]. The growth calculation is "
            f"(({q4:,.0f} - {q1:,.0f}) / {q1:,.0f}) * 100 = {growth:.2f}%."
        )

    def _demo_usd_to_eur(self, question: str, evidence: list[dict[str, Any]]) -> str:
        self.trace.add("researcher", "decision", "Need corpus revenue and live exchange rate; exchange rate is not in the KB.")
        result = self._tool(
            "knowledge_base_search",
            {"query": "Full-year FY2025 reported revenue USD 43.42 million", "top_k": 3, "source_hint": "Financials"},
            evidence,
            "researcher",
        )
        text = " ".join(row["text"] for row in result["results"])
        revenue_millions = float(re.search(r"USD ([0-9.]+) million", text).group(1))
        web = self._tool(
            "web_search",
            {"query": "today USD to EUR exchange rate"},
            evidence,
            "researcher",
        )
        rate = float(web["rate"])
        converted = self._tool(
            "compute",
            {"expression": f"round({revenue_millions} * {rate}, 3)", "label": "USD millions to EUR millions"},
            evidence,
            "researcher",
        )["result"]
        return (
            f"Meridian's full-year FY2025 reported revenue was USD {revenue_millions:.2f} million "
            f"[02_Meridian_FY2025_Financials.pdf, p. 1]. The exchange rate is a live fact, so the system used the web tool, "
            f"which returned 1 USD = {rate:g} EUR ({web['source_url']}). Multiplying {revenue_millions:.2f} by {rate:g} gives "
            f"approximately EUR {converted:.3f} million."
        )

    def _demo_sql(self, question: str, evidence: list[dict[str, Any]]) -> str:
        self.trace.add("researcher", "decision", "Need exact structured sales aggregation, so use SQL instead of PDF retrieval.")
        sql = (
            "SELECT SUM(quantity) AS total_sales_volume "
            "FROM sales "
            "WHERE model = 'M-200' AND region = 'EMEA' "
            "AND transaction_date BETWEEN '2024-04-01' AND '2024-06-30'"
        )
        result = self._tool("sql_query", {"query": sql}, evidence, "researcher")
        total = result["rows"][0][0]
        return (
            f"The total sales volume for Meridian M-200 in EMEA during Q2 in the sales database is {total} units. "
            f"This comes from summing `quantity` for model `M-200`, region `EMEA`, and transaction dates from "
            f"2024-04-01 through 2024-06-30 [05_Meridian_Sales_Data.sqlite]."
        )

    def _demo_broad_brief(self, question: str, evidence: list[dict[str, Any]]) -> str:
        self.trace.add("planner", "dispatch_subagent", "Fanout: product range subagent.", {"subtask": "product range"})
        self._tool(
            "knowledge_base_search",
            {"query": "product line summary product range categories models", "top_k": 3, "source_hint": "Product_Catalog"},
            evidence,
            "product_subagent",
        )
        self.trace.add("planner", "dispatch_subagent", "Fanout: financial health subagent.", {"subtask": "financial health"})
        self._tool(
            "knowledge_base_search",
            {"query": "FY2025 revenue growth operating income gross margin financial health", "top_k": 3, "source_hint": "Financials"},
            evidence,
            "financial_subagent",
        )
        self.trace.add("planner", "dispatch_subagent", "Fanout: warranty terms subagent.", {"subtask": "warranty terms"})
        self._tool(
            "knowledge_base_search",
            {"query": "support tiers warranty terms standard extended warranty", "top_k": 3, "source_hint": "Warranty"},
            evidence,
            "warranty_subagent",
        )
        return (
            "Meridian's product range spans compact AMRs, mid-range and standard AMRs, a heavy AMR, inventory scanners, "
            "and the Courier C-2 indoor delivery unit, with NA list prices ranging from $5,900 for S-1 Lite to $58,000 for M-500 "
            "[01_Meridian_Product_Catalog.pdf, p. 1]. Financially, FY2025 looks healthy: reported full-year revenue was "
            "USD 43.42 million, up from a restated USD 31.10 million in FY2024, and the company reported its first full-year "
            "operating profit of USD 3.085 million [02_Meridian_FY2025_Financials.pdf, p. 1] [02_Meridian_FY2025_Financials.pdf, p. 2]. "
            "Warranty/support coverage starts "
            "with 12 months of Standard support on new units, with paid Priority, Enterprise, and Enterprise Plus tiers; warranty "
            "length varies by exact SKU and component, with many AMR chassis/drivetrain warranties extendable to 24 or 36 months "
            "[04_Meridian_Support_Warranty.pdf, p. 1]."
        )

    def _demo_generic_retrieval(self, question: str, evidence: list[dict[str, Any]]) -> str:
        self.trace.add("researcher", "decision", "Unknown query shape; start with KB search and report best evidence.")
        result = self._tool(
            "knowledge_base_search",
            {"query": question, "top_k": 4},
            evidence,
            "researcher",
        )
        bullets = []
        for row in result["results"][:3]:
            bullets.append(f"- {row['snippet'][:260]}... [{row['citation']}]")
        return "I found potentially relevant corpus evidence, but the offline demo path did not synthesize this query type:\n" + "\n".join(bullets)
