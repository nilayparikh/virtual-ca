# AnythingLLM custom agent skills for Virtual CA

Controlled AnythingLLM custom skills that connect to an already-running local **Virtual CA MCP server** (`http://127.0.0.1:8001/mcp`) and turn it into a citation-grounded Indian income-tax computation workbench.

This directory is self-contained and **does not modify Virtual CA** and **does not install anything into your AnythingLLM storage**. Copy the two skill folders yourself using [INSTALL.md](INSTALL.md).

## What is in this package

| Path | Purpose |
|---|---|
| `virtual-ca-tax-research/` | AnythingLLM custom skill `virtual-ca-tax-research` (primary research dossier tool). Contains `plugin.json`, `handler.js`, `mcp-client.js`, `README.md`. |
| `virtual-ca-kb-lookup/` | AnythingLLM custom skill `virtual-ca-kb-lookup` (targeted follow-up lookups: full chunk, mapping, neighborhood, search, optional ask, stats). Contains `plugin.json`, `handler.js`, `mcp-client.js`, `README.md`. |
| `SYSTEM_PROMPT.md` | Recommended system/agent prompt for the workspace where you run `@agent`, structured as Understand Query → Gaps + Assumptions → Plan → Execute → Grounding Loop with Circuit Breaker → Final Results. Paste it into AnythingLLM's agent/workspace system prompt. |
| `INSTALL.md` | Step-by-step copy-to-AnythingLLM instructions for Desktop, Docker and local development, plus configuration, testing and troubleshooting. |
| `tests/smoke.mjs` | Optional live smoke test harness for both handlers (run with Node 18+ against a running Virtual CA MCP server). Not needed inside AnythingLLM. |

Each skill follows the AnythingLLM custom skill contract: `<STORAGE_DIR>/plugins/agent-skills/<hubId>/plugin.json` + `handler.js`, `schema: "skill-1.0.0"`, `imported: true`, `active: true`, `setup_args`, 3 examples, handler always returns a string, all work wrapped in `try/catch`.

## Architecture

```text
AnythingLLM @agent (your LLM)
        │  chooses tools
        ├── Virtual CA Tax Research (custom skill, handler.js in Node)
        │       └── multi-query retrieval dossier (no server LLM)
        ├── Virtual CA KB Lookup (custom skill, handler.js in Node)
        │       └── exact follow-up lookups / optional ask
        └── (optional) your existing Virtual CA MCP tools
                         │  JSON-RPC 2.0 over MCP Streamable HTTP (stateless JSON)
                         ▼
             Virtual CA MCP server  http://127.0.0.1:8001/mcp
                         │
             Embedded KB: ChromaDB + NetworkX graph.json + SQLite fts.db
```

The skills use only Node's built-in `fetch` and standard library (no npm dependencies). They call the MCP endpoint configured in each skill's `VIRTUAL_CA_MCP_URL` setup argument. No model reasoning/thinking is requested, logged, returned or displayed.

## Skills at a glance

### `virtual-ca-tax-research` — primary tool

Call this **first** for any Indian income-tax question or computation. It is deterministic retrieval only (no server-side answer LLM), fast (typically 3–5 seconds locally), and returns a comprehensive Markdown **evidence dossier** with full chunk text:

1. Calls `get_stats` for KB status.
2. Detects topics (new-regime slabs, ESOP/sweat equity, salary/standard deduction, STCG/111A/196, LTCG/112A/198, dividend, interest, surcharge/marginal relief, rebate/87A/156, cess, rounding, holding period) and runs targeted `hybrid_search` queries plus one `query_context` on the full question.
3. Resolves section references with `resolve_mapping` (letter-suffixed tokens such as `111A`, `112A`, `80C`, `87A` default to old Act → new Act; numeric tokens default to current → prior; use `old:` / `new:` prefixes or UIDs for explicit control), fetches mapped section families with `get_section_neighborhood`, and reads `virtualca://chunks/{uid}` resources concurrently for every truncated candidate to replace MCP excerpts with full chunk text. No block is sliced or summarized.
4. Deduplicates, ranks blocks by query relevance/mapped membership/topic coverage/authority tier, omits only stubs and heading-only section lead blocks, and includes evidence **in bulk** up to generous context safety ceilings (`MAX_EVIDENCE_BLOCKS=150`, `MAX_EVIDENCE_CHARS=150000`, final safety slice `MAX_FINAL_CHARS=200000`). Any block deferred by a ceiling is listed by UID in warnings for a later lookup round. Runs topic coverage checks and emits:
   - **Section mappings** (direction, status, mapped UIDs, full-text flags);
   - **Coverage checks** (`[covered]` / `[GAP]` per triggered topic);
   - **Statutory evidence** blocks delimited by `[EVIDENCE uid=...]` with full chunk text, compact provenance and `has_full_text`/`stub`/`mcp_truncated`/`track`/`pack`/`mapping_type` flags;
   - **Warnings and gaps** (stubs excluded, heading-only leads omitted, failed full reads, deferred UID list when ceilings trigger, coverage gaps, supplemental pack attribution);
   - **How to use this dossier** instructions (read all full evidence; run iterative batched KB Lookup rounds for material gaps; stop at the host circuit breaker; cite exact UIDs and disclose stubs/mappings/packs).

Parameters: `question` (required), `statute_code` (optional hard filter such as `ITA_2025`), `sections` (optional comma-separated references), `top_k` (2–8, default 5).

### `virtual-ca-kb-lookup` — bulk iterative follow-up

Use after the initial dossier and in **as many additional rounds as needed** to close material gaps; batch requests in every call (up to 8 UIDs/sections for `chunk`/`mapping`, up to 6 for `neighborhood`), avoid duplicate lookups, and stop when the provisions are complete or the host tool-call circuit breaker is reached. One `action` per call:

| `action` | Required | Optional | What it returns |
|---|---|---|---|
| `chunk` | `uid` (comma-separated, max 8) | `full` (default `true`) | All requested UIDs returned first, then parent-document-expanded parent/siblings; `full=true` reads the untruncated `virtualca://chunks/{uid}` resources (falls back to `get_chunk`). Heading-only section blocks expand to their sub-sections. No per-block truncation; 110k-char transport ceiling with deferred UIDs listed. |
| `mapping` | `section` (comma-separated, max 8) | `from_act`, `to_act` | Section mapping(s); omit direction for auto-detection; supports `ITA_2025↔ITA_1961` and `ITR_2026↔ITR_1962`. Prints all mapped full-text target UIDs. |
| `neighborhood` | `uid` (comma-separated, max 6) | `include`, `hops` | Related subsections/rules/forms/xrefs/notes/mappings/pack units via `get_section_neighborhood`, with truncated blocks expanded to full text. |
| `search` | `query` | `top_k`, `filters`, `statute_code` | Filtered `hybrid_search` results with scores, expanded to full block text (up to 20 results; 110k-char ceiling). Filters accept only deterministic keys `statute_code`, `entity_type`, `doc_id`, `track`, `pack_id`. |
| `ask` | `query` | `top_k`, `statute_code`, `session_id` | Optional Virtual CA server-side verified answer with citations, verification, sources and usage (calls the server LLM; may take longer and fails cleanly if the server LLM is unavailable). Not needed for the normal research → answer workflow. |
| `stats` | — | — | KB counts, packs, LLM gate/model, transport and limits (no secrets). |

Parameters and examples are declared in `virtual-ca-kb-lookup/plugin.json`. Invalid UIDs, filters, include categories, actions, or blank inputs return a clear error string; nothing throws to AnythingLLM.

## Installation and use

See **[INSTALL.md](INSTALL.md)** for exact copy commands and UI steps. Short version:

1. Start Virtual CA MCP (`virtual-ca mcp`, default `http://127.0.0.1:8001/mcp`).
2. Copy `virtual-ca-tax-research/` and `virtual-ca-kb-lookup/` into `<AnythingLLM STORAGE_DIR>/plugins/agent-skills/` (copy the two folders directly, not this wrapper folder).
3. In AnythingLLM: **Settings → Agent Skills** → enable both skills, confirm `VIRTUAL_CA_MCP_URL` (default works for local Desktop; Docker may need `http://host.docker.internal:8001/mcp`), Save, reload the page (or `/exit` an active agent session).
4. Paste [SYSTEM_PROMPT.md](SYSTEM_PROMPT.md) into the workspace/agent system prompt and run an `@agent` chat.

## Controlled behavior / safety properties

- **Read-only KB:** the skills only call retrieval/mapping/session-read tools (plus optional `ask`); none of them valid skill calls learn, mutate packs, export/import or edit the KB. `ask` is optional and is the only action that calls the server LLM; it never exposes reasoning.
- **Exact citations:** outputs carry tool-returned UIDs and flags; the prompt forbids invented UIDs/section numbers.
- **No reasoning leakage:** skills never request or print `reasoning_content`, `thinking`, `trace`, or `stm_delta`.
- **Bulk evidence, then LLM reasoning:** retrieval tools return full chunk text in bulk rather than compressing evidence at the KB layer. They only defer blocks at generous transport safety ceilings (research: 150 blocks/150k evidence chars; lookup: 110k chars; final dossier slice 200k), and list deferred UIDs instead of slicing chunk text. The system prompt directs the agent to read all retrieved evidence, run additional batched lookup rounds for material gaps, and stop at the host circuit breaker (`AGENT_MAX_TOOL_CALLS`, recommended 8; soft cap 4 lookup rounds) before producing a concise, grounded answer (target ≤1,100 words, hard ceiling ~1,600 words / 10,000 chars, unless the user asks for exhaustive detail). Errors are short sanitized strings; no stack traces returned to the agent.
- **Honest gaps:** coverage checks flag missing evidence. In the current KB the Finance Act 2026 First Schedule surcharge rate tables are not present in chunk text, so the dossier reports a `[GAP]` for surcharge rate tiers/thresholds (the marginal-relief formula text and related clauses may still be retrieved). The prompt instructs the agent to treat unverified rates separately rather than invent them. If you later load a corrected Finance Act/First Schedule document into Virtual CA, the coverage check will pass automatically when rate text is present.
- **No external network calls beyond your configured Virtual CA MCP URL.** No CDN, no npm packages, no telemetry.

## Testing locally (optional)

With Virtual CA MCP running:

```powershell
node custom/agents/anythingllm/tests/smoke.mjs
```

The smoke test exercises validation errors, all lookup actions, the full FY 2026-27 / AY 2027-28 ESOP + STCG + LTCG + dividend/interest scenario, mapping controls, and output invariants (`string` return type, no reasoning fields, expected UIDs/flags). It is independent of AnythingLLM and does not modify anything.

Live handler measurement on the current local KB (full FY 2026-27 / AY 2027-28 ESOP + STCG + LTCG + dividend/interest scenario): 101 evidence blocks, 73,572 characters, ~4.0 s, 0 excerpted/deferred blocks; full section 73 table and section 19 standard-deduction rows are present. The recommended prompt handles LLM-side reasoning and can issue further KB Lookup rounds when `mcp_truncated=true` or deferred UIDs appear.

## Notes and limits

- Custom skills are supported in AnythingLLM Desktop (1.6.5+) and self-hosted Docker/local; they are **not available on AnythingLLM Cloud**.
- Virtual CA embedded storage is single-process: run only one serving transport (`virtual-ca mcp` **or** `virtual-ca ui`) against the same `LOCAL_KB_DIR`. The MCP server is loopback by default and has no authentication; only use remote binds on trusted networks.
- The `ask` action calls Virtual CA's internal LLM gateway; if that LLM is misconfigured or disabled, the action returns a clean fallback message. `virtual-ca-tax-research` and all other lookup actions do not need the server LLM and remain fully usable.
- AnythingLLM's `generic-openai` provider wraps any gateway `reasoning_content` into think-style tags inside its stored/streamed `textResponse` for its own reasoning UI. The skills never request or print reasoning, and the final answer after that wrapper is length-controlled by the prompt; to reduce raw reasoning latency/text, lower the reasoning budget in the gateway/model configuration (Virtual CA's own UI exposes `reasoning_budget_tokens`, but AnythingLLM's provider does not forward that field).
- These skills provide educational/reference research support from your loaded KB; they are not legal or tax advice.
