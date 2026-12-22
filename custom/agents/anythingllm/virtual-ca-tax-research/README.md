# Virtual CA Tax Research (`virtual-ca-tax-research`)

AnythingLLM custom agent skill that gathers a controlled, citation-rich statutory evidence dossier from the local Virtual CA MCP server. **Deterministic retrieval only — it does not call the server answer LLM.**

## Configuration

- `setup_args.VIRTUAL_CA_MCP_URL` — MCP Streamable HTTP endpoint, default `http://127.0.0.1:8001/mcp`. Docker → host default note: `http://host.docker.internal:8001/mcp` (see `../INSTALL.md`).

## Parameters

| Parameter | Type | Required | Description |
|---|---|---|---|
| `question` | string | yes | Full income-tax question/facts, including tax year/AY, regime, residential status, age, income heads/amounts and taxes paid. Max 8,000 chars (MCP limit). |
| `statute_code` | string | no | Hard filter such as `ITA_2025` or `ITR_2026`. Omit to search all loaded statutes. |
| `sections` | string | no | Comma-separated section refs to map/fetch, e.g. `111A,112A,196,198,202,156,19,73,93,516`. Letter-suffixed tokens (`111A`, `112A`, `80C`, `87A`, `115BAC`) default to old Act → new Act; numeric tokens default to current → prior; use `old:57` / `new:196` prefixes or a UID (`ITA_2025:SEC:196`) to force a direction. |
| `top_k` | number | no | Results per retrieval query, 2–8 (default 5). Topic queries use 5–6. |

## What it does

1. `get_stats` — verifies connectivity and records KB counts, packs and server LLM status (no secrets).
2. Runs targeted `hybrid_search` queries based on detected topics plus one `query_context` on the full question. Topics: new-regime slabs (202), ESOP/sweat-equity perquisite + cost of acquisition (17/73), salary/standard deduction (19), STCG listed equity (111A/196), LTCG listed equity (112A/198), dividend (92/93), interest/other sources, surcharge/marginal relief (First Schedule/536), rebate/marginal relief (87A/156), cess (536(15)/(16)), rounding (516), holding period (2(101)).
3. Resolves section references with `resolve_mapping` (explicit refs try reverse direction if the first fails), fetches current-Act section families with `get_section_neighborhood` (subsections/provisos), and reads `virtualca://chunks/{uid}` resources to replace MCP-truncated top blocks with full untruncated content (then caps each block to 2,000 chars for the dossier).
4. Ranks blocks by query relevance, mapped target/section membership, topic coverage and authority tier; excludes stub blocks (`has_full_text=false`) from evidence content (mapping lines still record them), omits heading-only section lead blocks (operative text lives in child sub-sections), and keeps output bounded (`MAX_EVIDENCE_BLOCKS=18`, `MAX_EVIDENCE_CHARS=13500`, final safety slice 30,000 chars).
5. Performs topic coverage checks on the emitted evidence (`[covered]` / `[GAP]`) and returns sections: **Section mappings**, **Coverage checks**, **Statutory evidence**, **Warnings and gaps**, **How to use this dossier**.

## Output guarantees

- Always returns a single string; all failures are returned as sanitized error strings (never throws).
- No model reasoning/thinking/trace content is requested or emitted.
- Every evidence block carries `uid`, entity type, statute, authority tier, `full_text`, `stub`, `mcp_truncated`, `excerpted`, `track`, `pack`, `mapping_type`, title, contributing sources, content and closing delimiter.
- Does not mutate the Virtual CA KB (only read tools and resource reads).

## Examples

See `plugin.json` `examples`; the first example is the FY 2026-27 / AY 2027-28 new-regime ESOP + STCG + LTCG + dividend/interest research scenario.

## Notes

- Current local KB does not include the First Schedule surcharge rate-table rows in chunk text; the surcharge topic is reported as a `[GAP]` while the marginal-relief formula/related clauses may still appear. The recommended system prompt instructs the agent to treat such inputs as unverified rather than invent them.
- If a block is marked `excerpted=true` or `mcp_truncated=true`, do not automatically expand it. Only when a specific condition or rate needed for the calculation is actually missing, make at most one batched `virtual-ca-kb-lookup` `action="chunk"` call with comma-separated UIDs (max 6) and `full=true`.
- `handler.js` requires `mcp-client.js` in the same folder; keep both files together when copying.
