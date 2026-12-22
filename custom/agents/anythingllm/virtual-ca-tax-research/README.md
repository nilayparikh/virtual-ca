# Virtual CA Tax Research (`virtual-ca-tax-research`)

AnythingLLM custom agent skill that gathers a comprehensive, citation-rich statutory evidence dossier from the local Virtual CA MCP server. **Deterministic retrieval only — it does not call the server answer LLM.**

## Configuration

- `setup_args.VIRTUAL_CA_MCP_URL` — MCP Streamable HTTP endpoint, default `http://127.0.0.1:8001/mcp`. Docker → host default note: `http://host.docker.internal:8001/mcp` (see `../INSTALL.md`).

## Parameters

| Parameter | Type | Required | Description |
|---|---|---|---|
| `question` | string | yes | Full income-tax question/facts, including tax year/AY, regime, residential status, age, income heads/amounts and taxes paid. Max 8,000 chars (MCP limit). |
| `statute_code` | string | no | Hard filter such as `ITA_2025` or `ITR_2026`. Omit to search all loaded statutes. |
| `sections` | string | no | Comma-separated section refs to map/fetch, e.g. `111A,112A,196,198,202,156,19,73,93,516`. Letter-suffixed tokens (`111A`, `112A`, `80C`, `87A`, `115BAC`) default to old Act → new Act; numeric tokens default to current → prior; use `old:57` / `new:196` prefixes or a UID (`ITA_2025:SEC:196`) to force a direction. Up to 32 refs per call. |
| `top_k` | number | no | Results per retrieval query, 2–8 (default 5). Topic queries use 6–8. |

## What it does

1. `get_stats` — verifies connectivity and records KB counts, packs and server LLM status (no secrets).
2. Runs targeted `hybrid_search` queries based on detected topics plus `query_context` on the full question. Topics: new-regime slabs (202), ESOP/sweat-equity perquisite + cost of acquisition (17/73), salary/standard deduction (19), STCG listed equity (111A/196), LTCG listed equity (112A/198), dividend (92/93), interest/other sources, surcharge/marginal relief (First Schedule/536), rebate/marginal relief (87A/156), cess (536(15)/(16)), rounding (516), holding period (2(101)).
3. Resolves section references with `resolve_mapping` (explicit refs try reverse direction if the first fails), fetches current-Act section families with `get_section_neighborhood` (subsections/provisos), and reads `virtualca://chunks/{uid}` resources in parallel for every truncated candidate. It returns **full untruncated block text** — no per-block slicing.
4. Deduplicates, ranks blocks by query relevance, mapped target/section membership, topic coverage and authority tier; excludes stub blocks (`has_full_text=false`) from evidence content (mapping lines still record them); omits heading-only section lead blocks (operative text lives in child sub-sections); and includes evidence **in bulk** up to generous context safety ceilings (`MAX_EVIDENCE_BLOCKS=150`, `MAX_EVIDENCE_CHARS=150000`, final safety slice `MAX_FINAL_CHARS=200000`). If a ceiling defers any block, its UID is listed in the warnings for a later KB Lookup round; no chunk is truncated mid-text.
5. Performs topic coverage checks on the emitted evidence (`[covered]` / `[GAP]`) and returns sections: **Section mappings**, **Coverage checks**, **Statutory evidence**, **Warnings and gaps**, **How to use this dossier**.

## Output guarantees

- Always returns a single string; all failures are returned as sanitized error strings (never throws).
- No model reasoning/thinking/trace content is requested or emitted.
- Every evidence block carries `uid`, entity type, statute, authority tier, `full_text`, `stub`, `mcp_truncated` (only if the full resource read failed), `track`, `pack`, `mapping_type`, title, contributing sources, full content and closing delimiter.
- Does not mutate the Virtual CA KB (only read tools and resource reads).

## Examples

See `plugin.json` `examples`; the first example is the FY 2026-27 / AY 2027-28 new-regime ESOP + STCG + LTCG + dividend/interest research scenario.

## Notes

- Current local KB does not include the First Schedule surcharge rate-table rows in chunk text; the surcharge topic is reported as a `[GAP]` while the marginal-relief formula/related clauses may still appear. The recommended system prompt instructs the agent to treat such inputs as unverified rather than invent them.
- This dossier is the bulk first round; the agent may run additional `virtual-ca-kb-lookup` rounds for specific missing conditions, `mcp_truncated=true` blocks, or deferred UIDs listed in warnings. Batch multiple UIDs/sections per call (up to 8 for `chunk`/`mapping`, 6 for `neighborhood`), avoid duplicate lookups, and stop at the host circuit breaker (`AGENT_MAX_TOOL_CALLS`, recommended 8).
- If no blocks are deferred and the dossier is large, that is expected: it is providing full provisions for the host LLM to read, not a compressed summary.
- `handler.js` requires `mcp-client.js` in the same folder; keep both files together when copying.
