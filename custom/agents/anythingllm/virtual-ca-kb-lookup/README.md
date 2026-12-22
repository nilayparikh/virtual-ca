# Virtual CA KB Lookup (`virtual-ca-kb-lookup`)

AnythingLLM custom agent skill for targeted follow-up lookups against the local Virtual CA MCP server. Use it after **Virtual CA Tax Research** reports a gap/truncation, or when you need one exact lookup.

## Configuration

- `setup_args.VIRTUAL_CA_MCP_URL` — MCP Streamable HTTP endpoint, default `http://127.0.0.1:8001/mcp`.

## Parameters

| Parameter | Type | Used by | Description |
|---|---|---|---|
| `action` | string | all | One of `chunk`, `mapping`, `neighborhood`, `search`, `ask`, `stats`. |
| `uid` | string | chunk, neighborhood | Exact UID such as `ITA_2025:SEC:202` or `ITA_2025:SUB:196-1-b-i`. |
| `full` | boolean | chunk | `true` (default) reads untruncated hydrated text from `virtualca://chunks/{uid}`; `false` uses `get_chunk` (1,600-char block cap). |
| `section` | string | mapping | Section number or UID to resolve, e.g. `111A`, `80C`, `202`, `ITA_2025:SEC:196`. |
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

- **`chunk`** — reads `virtualca://chunks/{uid}` for full untruncated hydrated blocks (requested UID first, then parent/siblings). Falls back to `get_chunk` if the resource read is unavailable. Output capped around 24k chars; per-block cap 20k for `full=true`.
- **`mapping`** — calls `resolve_mapping`. Auto-direction prefers old → new for letter-suffixed tokens (`111A`, `80C`, ...) and current → prior for numeric tokens (`202`, `196`, ...); tries the reverse direction if the preferred one has no mapping. Prints direction, `found`, status/statuses, mapped UIDs, `mapping_type`, `raw_reference`, `remarks`, source/target full-text flags, and any non-stub mapped blocks (with a tip to use `neighborhood`/`chunk` when a mapped section block contains only the heading).
- **`neighborhood`** — calls `get_section_neighborhood` and prints blocks with relation summaries and flags (capped for output).
- **`search`** — calls `hybrid_search` with strict deterministic filters only; prints scores, returned count, and `embedding_degraded` status.
- **`ask`** — optional call to Virtual CA `ask` (server LLM). Formats the verified answer, citations, verification, warnings, sources and token usage only — never trace/reasoning/STM internals. If the server LLM is disabled or fails, returns a clear fallback message recommending retrieval actions.
- **`stats`** — calls `get_stats` and prints compact KB counts, packs, LLM gate/model, transport and limits.

## Output guarantees

- Always returns a string; validation and network/tool errors are sanitized strings, never exceptions.
- No model reasoning/thinking content is requested or output.
- Strict parameter validation before MCP calls: UIDs, session ids, statute codes, filter keys/enums, neighborhood categories, action names.
- Read-only KB; only `ask` writes optional session memory when `session_id` is supplied.

## Examples

See `plugin.json` `examples`:

- `{"action":"chunk","uid":"ITA_2025:SEC:73","full":true}`
- `{"action":"mapping","section":"111A"}`
- `{"action":"neighborhood","uid":"ITA_2025:SEC:196","include":"subsections,xrefs"}`

## Files

`plugin.json`, `handler.js`, `mcp-client.js` (must stay together in the skill folder), `README.md`.
