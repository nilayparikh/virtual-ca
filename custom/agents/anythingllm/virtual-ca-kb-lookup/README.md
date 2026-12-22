# Virtual CA KB Lookup (`virtual-ca-kb-lookup`)

AnythingLLM custom agent skill for targeted follow-up lookups against the local Virtual CA MCP server. Use it after **Virtual CA Tax Research** only when a specific condition or rate needed for the calculation is missing — and batch multiple UIDs/sections into one call instead of issuing one call per UID.

## Configuration

- `setup_args.VIRTUAL_CA_MCP_URL` — MCP Streamable HTTP endpoint, default `http://127.0.0.1:8001/mcp`.

## Parameters

| Parameter | Type | Used by | Description |
|---|---|---|---|
| `action` | string | all | One of `chunk`, `mapping`, `neighborhood`, `search`, `ask`, `stats`. |
| `uid` | string | chunk, neighborhood | Exact UID(s) such as `ITA_2025:SEC:202` or `ITA_2025:SUB:196-1-b-i`. Comma/space-separated lists are batched in one call (max 6 for `chunk`, max 4 for `neighborhood`). |
| `full` | boolean | chunk | `true` (default) reads untruncated hydrated text from `virtualca://chunks/{uid}`; `false` uses `get_chunk` (1,600-char block cap). |
| `section` | string | mapping | Section number or UID to resolve, e.g. `111A`, `80C`, `202`, `ITA_2025:SEC:196`. Comma/space-separated lists are batched in one call (max 6). |
| `from_act` | string | mapping | Source statute code (`ITA_2025`, `ITA_1961`, `ITR_2026`, `ITR_1962`). |
| `to_act` | string | mapping | Target statute code. Omit both for auto direction. |
| `include` | string | neighborhood | Comma-separated categories from `provisos`, `subsections`, `rules`, `forms`, `xrefs`, `notes`, `mapping`, `supplements`. Omit for all. |
| `hops` | number | neighborhood | 1 (default) or 2. |
| `query` | string | search, ask | Search query or full income-tax question. |
| `top_k` | number | search, ask | 1–20 (default 8). |
| `statute_code` | string | search, ask | Optional statute filter (`ITA_2025`, `ITR_2026`, ...). |
| `filters` | string | search | Deterministic filters as `key=value` pairs: `statute_code`, `entity_type`, `doc_id`, `track`, `pack_id` (e.g. `statute_code=ITA_2025,entity_type=rule,track=mandatory`). |
| `session_id` | string | ask | Optional STM session id (1–64 letters/digits/`_`/`-`) for multi-turn server session memory. |

## Actions

- **`chunk`** — reads `virtualca://chunks/{uid}` for full untruncated hydrated blocks (requested UIDs first, then parent/siblings). Accepts up to 6 comma-separated UIDs per call and fetches them concurrently. Heading-only section blocks expand to their sub-sections when available. Falls back to `get_chunk` if the resource read is unavailable. Output capped at 20k chars; per-block cap 12k for `full=true`.
- **`mapping`** — calls `resolve_mapping` for each of up to 6 comma-separated sections in one call (concurrent, ordered results). Auto-direction prefers old → new for letter-suffixed tokens (`111A`, `80C`, ...) and current → prior for numeric tokens (`202`, `196`, ...); tries the reverse direction if the preferred one has no mapping. Prints direction, `found`, status/statuses, mapped UIDs, `mapping_type`, `raw_reference`, `remarks`, source/target full-text flags and mapped full-text target UIDs.
- **`neighborhood`** — calls `get_section_neighborhood` for up to 4 comma-separated UIDs in one call and prints blocks with relation summaries and flags (capped at 20k chars).
- **`search`** — calls `hybrid_search` with strict deterministic filters only; prints scores, returned count, and `embedding_degraded` status (capped at 20k chars).
- **`ask`** — optional call to Virtual CA `ask` (server LLM). Formats the verified answer, citations, verification, warnings, sources and token usage only — never trace/reasoning/STM internals. If the server LLM is disabled or fails, returns a clear fallback message recommending retrieval actions.
- **`stats`** — calls `get_stats` and prints compact KB counts, packs, LLM gate/model, transport and limits.

## Output guarantees

- Always returns a string; validation and network/tool errors are sanitized strings, never exceptions.
- No model reasoning/thinking content is requested or output.
- Strict parameter validation before MCP calls: UIDs, session ids, statute codes, filter keys/enums, neighborhood categories, action names.
- Read-only KB; only `ask` writes optional session memory when `session_id` is supplied.

## Examples

See `plugin.json` `examples`:

- `{"action":"chunk","uid":"ITA_2025:SEC:73,ITA_2025:SUB:196-1-b-i","full":true}`
- `{"action":"mapping","section":"111A,80C"}`
- `{"action":"neighborhood","uid":"ITA_2025:SEC:196","include":"subsections,xrefs"}`

## Files

`plugin.json`, `handler.js`, `mcp-client.js` (must stay together in the skill folder), `README.md`.
