# Virtual CA KB Lookup (`virtual-ca-kb-lookup`)

AnythingLLM custom agent skill for bulk follow-up lookups against the local Virtual CA MCP server. Use it after **Virtual CA Tax Research** in as many rounds as needed for specific missing conditions, rates, provisos, tables or deferred UIDs — batch multiple UIDs/sections into one call and stop when material gaps are closed or the host tool-call circuit breaker is reached.

## Configuration

- `setup_args.VIRTUAL_CA_MCP_URL` — MCP Streamable HTTP endpoint, default `http://127.0.0.1:8001/mcp`.

## Parameters

| Parameter | Type | Used by | Description |
|---|---|---|---|
| `action` | string | all | One of `chunk`, `mapping`, `neighborhood`, `search`, `ask`, `stats`. |
| `uid` | string | chunk, neighborhood | Exact UID(s) such as `ITA_2025:SEC:202` or `ITA_2025:SUB:196-1-b-i`. Comma/space-separated lists are batched in one call (max 8 for `chunk`, max 6 for `neighborhood`). |
| `full` | boolean | chunk | `true` (default) reads full untruncated parent-document-expanded text from `virtualca://chunks/{uid}`; `false` uses `get_chunk` (1,600-char block cap per MCP tool) for compact previews. |
| `section` | string | mapping | Section number or UID to resolve, e.g. `111A`, `80C`, `202`, `ITA_2025:SEC:196`. Comma/space-separated lists are batched in one call (max 8). |
| `from_act` | string | mapping | Source statute code (`ITA_2025`, `ITA_1961`, `ITR_2026`, `ITR_1962`). |
| `to_act` | string | mapping | Target statute code. Omit both for auto direction. |
| `include` | string | neighborhood | Comma-separated categories from `provisos`, `subsections`, `rules`, `forms`, `xrefs`, `notes`, `mapping`, `supplements`. Omit for all. |
| `hops` | number | neighborhood | 1 (default) or 2. |
| `query` | string | search, ask | Search query or full income-tax question. |
| `top_k` | number | search, ask | 1–20 (default 8). `search` returns full parent-document-expanded blocks for the ranked results. |
| `statute_code` | string | search, ask | Optional statute filter (`ITA_2025`, `ITR_2026`, ...). |
| `filters` | string | search | Deterministic filters as `key=value` pairs: `statute_code`, `entity_type`, `doc_id`, `track`, `pack_id` (e.g. `statute_code=ITA_2025,entity_type=rule,track=mandatory`). |
| `session_id` | string | ask | Optional STM session id (1–64 letters/digits/`_`/`-`) for multi-turn server session memory. |

## Actions

- **`chunk`** — reads `virtualca://chunks/{uid}` for full untruncated parent-document-expanded blocks (all requested UIDs returned first, then parent/siblings). Accepts up to 8 comma-separated UIDs per call and fetches them concurrently. Heading-only section blocks expand to their sub-sections when available. Falls back to `get_chunk` if the resource read is unavailable. **No per-block truncation**; output is bounded only by a 110,000-char transport safety ceiling, and any blocks deferred by that ceiling are listed as UIDs for another round.
- **`mapping`** — calls `resolve_mapping` for each of up to 8 comma-separated sections in one call (concurrent, ordered results). Auto-direction prefers old → new for letter-suffixed tokens (`111A`, `80C`, ...) and current → prior for numeric tokens (`202`, `196`, ...); tries the reverse direction if the preferred one has no mapping. Prints direction, `found`, status/statuses, mapped UIDs, `mapping_type`, `raw_reference`, `remarks`, source/target full-text flags and all mapped full-text target UIDs.
- **`neighborhood`** — calls `get_section_neighborhood` for up to 6 comma-separated UIDs in one call. Expands truncated blocks to full text and prints them with relation summaries and flags; output bounded only by the 110,000-char safety ceiling, with deferred UIDs listed.
- **`search`** — calls `hybrid_search` with strict deterministic filters only, then expands the ranked results to full block text. Prints scores, returned count, and `embedding_degraded` status; output bounded only by the 110,000-char safety ceiling, with deferred UIDs listed.
- **`ask`** — optional call to Virtual CA `ask` (server LLM; its own server-side context budget). Formats the verified answer, citations, verification, warnings, sources and token usage only — never trace/reasoning/STM internals. If the server LLM is disabled or fails, returns a clear fallback message recommending retrieval actions.
- **`stats`** — calls `get_stats` and prints compact KB counts, packs, LLM gate/model, transport and limits.

## Output guarantees

- Always returns a string; validation and network/tool errors are sanitized strings, never exceptions.
- No model reasoning/thinking content is requested or output.
- No per-block truncation: full chunks are returned in bulk; `mcp_truncated=true` appears only if a full-text resource read failed (for example on older servers), and the affected UID is flagged for follow-up.
- Strict parameter validation before MCP calls: UIDs, session ids, statute codes, filter keys/enums, neighborhood categories, action names.
- Read-only KB; only `ask` writes optional session memory when `session_id` is supplied.

## Examples

See `plugin.json` `examples`:

- `{"action":"chunk","uid":"ITA_2025:SEC:73,ITA_2025:SUB:196-1-b-i","full":true}`
- `{"action":"mapping","section":"111A,80C"}`
- `{"action":"neighborhood","uid":"ITA_2025:SEC:196","include":"subsections,xrefs"}`

## Files

`plugin.json`, `handler.js`, `mcp-client.js` (must stay together in the skill folder), `README.md`.
