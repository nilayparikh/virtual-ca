# AnythingLLM custom agent skills for Virtual CA

Controlled AnythingLLM custom skills that connect to an already-running local **Virtual CA MCP server** (`http://127.0.0.1:8001/mcp`) and turn it into a citation-grounded Indian income-tax computation workbench.

This directory is self-contained and **does not modify Virtual CA** and **does not install anything into your AnythingLLM storage**. Copy the two skill folders yourself using [INSTALL.md](INSTALL.md).

## What is in this package

| Path | Purpose |
|---|---|
| `virtual-ca-tax-research/` | AnythingLLM custom skill `virtual-ca-tax-research` (primary research dossier tool). Contains `plugin.json`, `handler.js`, `mcp-client.js`, `README.md`. |
| `virtual-ca-kb-lookup/` | AnythingLLM custom skill `virtual-ca-kb-lookup` (targeted follow-up lookups: full chunk, mapping, neighborhood, search, optional ask, stats). Contains `plugin.json`, `handler.js`, `mcp-client.js`, `README.md`. |
| `SYSTEM_PROMPT.md` | Recommended system/agent prompt for the workspace where you run `@agent`. Paste it into AnythingLLM's agent/workspace system prompt. |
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

Call this **first** for any Indian income-tax question or computation. It is deterministic retrieval only (no server-side answer LLM), fast (typically 2–5 seconds locally), and returns a compact Markdown **evidence dossier**:

1. Calls `get_stats` for KB status.
2. Detects topics (new-regime slabs, ESOP/sweat equity, salary/standard deduction, STCG/111A/196, LTCG/112A/198, dividend, interest, surcharge/marginal relief, rebate/87A/156, cess, rounding, holding period) and runs targeted `hybrid_search` queries plus one `query_context` on the full question.
3. Resolves section references with `resolve_mapping` (letter-suffixed tokens such as `111A`, `112A`, `80C`, `87A` default to old Act → new Act; numeric tokens default to current → prior; use `old:` / `new:` prefixes or UIDs for explicit control), fetches mapped section families with `get_section_neighborhood`, and reads `virtualca://chunks/{uid}` resources to replace truncated top blocks with full untruncated text (then caps each block for output).
4. Deduplicates, ranks, caps output (`MAX_EVIDENCE_BLOCKS=18`, `MAX_EVIDENCE_CHARS=13500`, `MAX_BLOCK_CHARS=2000`, final safety slice `MAX_FINAL_CHARS=30000`), omits heading-only section lead blocks whose operative text lives in child sub-sections, runs topic coverage checks, and emits:
   - **Section mappings** (direction, status, mapped UIDs, full-text flags);
   - **Coverage checks** (`[covered]` / `[GAP]` per triggered topic);
   - **Statutory evidence** blocks delimited by `[EVIDENCE uid=...]` with compact provenance and `has_full_text`/`stub`/`mcp_truncated`/`excerpted`/`track`/`pack`/`mapping_type` flags (excerpted/truncated flags appear only when applicable);
   - **Warnings and gaps** (stubs excluded, heading-only leads omitted, excerpted UIDs, omitted lower-ranked blocks, coverage gaps, supplemental pack attribution);
   - **How to use this dossier** stop rules (answer from the dossier; at most one batched lookup for a specific missing condition; cite exact UIDs and disclose stubs/mappings/packs).

Parameters: `question` (required), `statute_code` (optional hard filter such as `ITA_2025`), `sections` (optional comma-separated references), `top_k` (2–8, default 5).

### `virtual-ca-kb-lookup` — controlled follow-up

Use after the dossier is retrieved, and only for a specific missing condition or rate. Prefer **one batched call** (up to 6 UIDs/sections for `chunk`/`mapping`, up to 4 for `neighborhood`), not one call per UID. One `action` per call:

| `action` | Required | Optional | What it returns |
|---|---|---|---|
| `chunk` | `uid` (comma-separated, max 6) | `full` (default `true`) | Each requested UID first, then hydrated parent/siblings; `full=true` reads the untruncated `virtualca://chunks/{uid}` resource (falls back to `get_chunk`). Heading-only section blocks expand to their sub-sections when available. |
| `mapping` | `section` (comma-separated, max 6) | `from_act`, `to_act` | Section mapping(s); omit direction for auto-detection; supports `ITA_2025↔ITA_1961` and `ITR_2026↔ITR_1962`. |
| `neighborhood` | `uid` (comma-separated, max 4) | `include`, `hops` | Related subsections/rules/forms/xrefs/notes/mappings/pack units via `get_section_neighborhood`. |
| `search` | `query` | `top_k`, `filters`, `statute_code` | Filtered `hybrid_search` results with scores; filters accept only deterministic keys `statute_code`, `entity_type`, `doc_id`, `track`, `pack_id`. |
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
- **Bounded I/O:** printing tools cap blocks/characters (research ≤30k chars with 13.5k evidence content and ≤18 blocks; lookup ≤20k chars with a 12k per-block cap); errors are short sanitized strings; no stack traces returned to the agent. The system prompt enforces a strict budget of one research call plus at most one batched lookup call per turn, and a concise final answer (target ≤1,100 words, hard ceiling ~1,600 words / 10,000 chars).
- **Honest gaps:** coverage checks flag missing evidence. In the current KB the Finance Act 2026 First Schedule surcharge rate tables are not present in chunk text, so the dossier reports a `[GAP]` for surcharge rate tiers/thresholds (the marginal-relief formula text and related clauses may still be retrieved). The prompt instructs the agent to treat unverified rates separately rather than invent them. If you later load a corrected Finance Act/First Schedule document into Virtual CA, the coverage check will pass automatically when rate text is present.
- **No external network calls beyond your configured Virtual CA MCP URL.** No CDN, no npm packages, no telemetry.

## Testing locally (optional)

With Virtual CA MCP running:

```powershell
node custom/agents/anythingllm/tests/smoke.mjs
```

The smoke test exercises validation errors, all lookup actions, the full FY 2026-27 / AY 2027-28 ESOP + STCG + LTCG + dividend/interest scenario, mapping controls, and output invariants (`string` return type, no reasoning fields, expected UIDs/flags). It is independent of AnythingLLM and does not modify anything.

Live reference run inside AnythingLLM (`@agent` on the full FY 2026-27 computation, with the recommended prompt and `AGENT_MAX_TOOL_CALLS=4`): 2 tool calls total (research + one batched 6-UID lookup), 473 s (down from 1,041 s and ~26 calls before), 24,843 completion tokens (down from 54,427), and a 4,175-character / 617-word final answer with conditional computation, `[GAP]` surcharge disclosure, mapping statuses and 14 verified `[uid]` citations.

## Notes and limits

- Custom skills are supported in AnythingLLM Desktop (1.6.5+) and self-hosted Docker/local; they are **not available on AnythingLLM Cloud**.
- Virtual CA embedded storage is single-process: run only one serving transport (`virtual-ca mcp` **or** `virtual-ca ui`) against the same `LOCAL_KB_DIR`. The MCP server is loopback by default and has no authentication; only use remote binds on trusted networks.
- The `ask` action calls Virtual CA's internal LLM gateway; if that LLM is misconfigured or disabled, the action returns a clean fallback message. `virtual-ca-tax-research` and all other lookup actions do not need the server LLM and remain fully usable.
- AnythingLLM's `generic-openai` provider wraps any gateway `reasoning_content` into think-style tags inside its stored/streamed `textResponse` for its own reasoning UI. The skills never request or print reasoning, and the final answer after that wrapper is length-controlled by the prompt; to reduce raw reasoning latency/text, lower the reasoning budget in the gateway/model configuration (Virtual CA's own UI exposes `reasoning_budget_tokens`, but AnythingLLM's provider does not forward that field).
- These skills provide educational/reference research support from your loaded KB; they are not legal or tax advice.
