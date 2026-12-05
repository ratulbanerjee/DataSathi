"""Grounded Knowledge Base loader reading knowledge/*.md with Scenario #1 fallbacks."""

from __future__ import annotations

from pathlib import Path

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
KNOWLEDGE_DIR = WORKSPACE_ROOT / "knowledge"

FALLBACK_DOCS: dict[str, str] = {
    "runbook_schema_drift.md": """# Runbook: POS Schema Drift (`orders_daily_pipeline`)
- **Owner:** Retail Data Platform Team
- **Trigger:** `schema_validation` DQ check fails when a regional CSV header changes (e.g., `store_id` renamed to `outlet_id`).
- **Triage Steps:**
  1. Inspect GCS header diff on `gs://datasathi-pos-data-<PROJECT_ID>/pos_raw/dt=YYYY-MM-DD/<feed>.csv`.
  2. Verify impact in `datasathi.dq_results` and `datasathi.mart_city_revenue`.
  3. Run a BigQuery Dry-Run cost check for the single-day partition rebuild.
  4. Get explicit engineer approval after reading back exact scope (date, alias mapping, dry-run bytes & INR cost).
  5. Execute scoped idempotent backfill (`mode='backfill'`, `column_aliases={'outlet_id': 'store_id'}`).
  6. Open an upstream schema-contract GitHub issue for the POS vendor feed and post recovery proof in Slack.
""",
    "runbook_partial_load.md": """# Runbook: Partial City Load & Stakeholder Trust Protection
- **Rule:** If `active_stores / expected_stores < 0.95` for any city, `trust_verdict` MUST be `PARTIAL` (or `BROKEN` if 0 stores).
- **Kolkata Split:** Kolkata's 100 stores come from two vendor feeds:
  - `kolkata_west_orders.csv` (62 stores, `KOL_W_001`..`KOL_W_062`)
  - `kolkata_east_orders.csv` (38 stores, `KOL_E_063`..`KOL_E_100` — 38% of Kolkata stores)
- **Business Protection:** Never report a `PARTIAL` revenue figure as final truth to regional heads. Issue the Trust Verdict caveat first and escalate active `P2` incidents to `P1` when business leadership queries affected numbers.
""",
    "metric_catalog.md": """# Metric Catalog: `datasathi.mart_city_revenue`
- **Grain:** `(order_date, city, category)`
- **Metrics:** `total_revenue_inr` (NUMERIC), `order_count` (INT64), `active_stores` (INT64), `expected_stores` (INT64)
- **Expected Stores by City:** Mumbai (80), Delhi (90), Bengaluru (85), Kolkata (100)
- **Categories:** Electronics, Apparel, Groceries, Home
- **Freshness SLA:** 7:00 PM IST daily
- **Downstream Dashboards:** Executive Revenue, East Zone Sales, City Margin, Store Ops
- **Owner:** Retail Data Platform Team (`#retail-data-oncall`)
""",
    "past_incidents.md": """# Past Incidents Ledger (Grounded Memory)

## INC-20261114-004 — Nov 14, 2026 (Kolkata East POS Schema Drift)
- **Feed:** `kolkata_east_orders.csv` (East-zone POS vendor v2.4 rollout)
- **Root Cause:** Upstream East-zone POS vendor silently renamed column `store_id` to `outlet_id`. 38 East Kolkata stores were skipped, causing a ~38% drop in reported Kolkata revenue.
- **Resolved By:** **Ananya Sen** (Senior Data Engineer, Retail Data Platform)
- **Resolution:** Executed single-partition scoped backfill with `column_aliases={"outlet_id": "store_id"}`, verified 100/100 Kolkata stores, and opened an upstream vendor contract GitHub issue.
- **Time to Resolve:** 42 minutes (manual triage).

## INC-20261028-002 — Oct 28, 2026 (Delhi Late File Arrival)
- **Feed:** `delhi_orders.csv`
- **Root Cause:** SFTP bridge delayed Delhi export by 35 minutes past SLA.
- **Resolved By:** **Rohan Mehta**
- **Resolution:** Auto-retried ingestion once file landed in GCS; zero schema drift.
""",
}


def load_all_knowledge_docs() -> dict[str, str]:
    docs = dict(FALLBACK_DOCS)
    if KNOWLEDGE_DIR.exists():
        for md_file in sorted(KNOWLEDGE_DIR.glob("*.md")):
            try:
                content = md_file.read_text(encoding="utf-8").strip()
                if content:
                    docs[md_file.name] = content
            except OSError:
                continue
    return docs


def search_knowledge_docs(query: str) -> dict:
    """Searches Vertex AI Agent Engine Memory Bank (semantic) + local knowledge/*.md docs."""
    docs = load_all_knowledge_docs()
    terms = [t.strip().lower() for t in query.replace(",", " ").split() if len(t.strip()) >= 2]
    scored: list[tuple[int, str, str]] = []
    for name, text in docs.items():
        low = text.lower()
        score = sum(low.count(t) for t in terms) if terms else 1
        if score > 0:
            scored.append((score, name, text))
    scored.sort(key=lambda x: x[0], reverse=True)
    if not scored:
        scored = [(1, name, text) for name, text in docs.items()]

    matches = [
        {"document": name, "relevance_score": score, "content": text}
        for score, name, text in scored[:4]
    ]

    source = "repo:knowledge/" if KNOWLEDGE_DIR.exists() else "builtin_fallback:knowledge/"
    memory_hits: list[dict] = []
    try:
        from app.tools.agent_engine_memory import is_agent_engine_configured, retrieve_team_memories

        if is_agent_engine_configured():
            mem_res = retrieve_team_memories(query, top_k=4)
            memory_hits = mem_res.get("memories") or []
            if memory_hits:
                formatted_facts = "\n".join(f"- {m['fact']}" for m in memory_hits)
                matches.insert(
                    0,
                    {
                        "document": "vertex_ai_memory_bank",
                        "relevance_score": 100,
                        "content": (
                            "# Vertex AI Agent Engine Memory Bank (Semantic Team Memory)\n"
                            f"{formatted_facts}"
                        ),
                    },
                )
                source = f"vertex_ai_memory_bank + {source}"
    except Exception:
        pass

    return {
        "query": query,
        "source": source,
        "memory_bank_hits": len(memory_hits),
        "matches": matches,
    }
