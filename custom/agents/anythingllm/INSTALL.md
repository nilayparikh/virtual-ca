# Install the Virtual CA skills in AnythingLLM

The package is **copy-only**: nothing here writes to your AnythingLLM storage or Virtual CA repository. You copy two skill folders into AnythingLLM's `plugins/agent-skills` directory and paste one system prompt.

## 1. Prerequisites

1. **Virtual CA MCP server is running** and reachable from the machine/container running AnythingLLM:

   ```powershell
   # from the Virtual CA repository
   .\.venv\Scripts\virtual-ca.exe mcp
   # default endpoint: http://127.0.0.1:8001/mcp
   ```

   Quick check (PowerShell):

   ```powershell
   Invoke-RestMethod -Uri "http://127.0.0.1:8001/mcp" -Method Post -ContentType "application/json" -Headers @{ Accept = "application/json, text/event-stream" } -Body '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"get_stats","arguments":{}}}'
   ```

   If Virtual CA's `ask` tool is needed, the server LLM must be configured (`llm_enabled=true`); the `virtual-ca-tax-research` skill and `chunk`/`mapping`/`neighborhood`/`search`/`stats` actions work without it.

2. **AnythingLLM Desktop (v1.6.5+) or self-hosted** (Docker/local). Custom agent skills are **not available on AnythingLLM Cloud**.

3. **Node.js 18+** in the AnythingLLM runtime (AnythingLLM itself requires this; the skills use built-in `fetch` and `require`, no `npm install`).

> **Single-process reminder for Virtual CA:** do not run `virtual-ca ui` and `virtual-ca mcp` against the same `LOCAL_KB_DIR` at the same time. Stop the UI if you use MCP, and stop MCP before CLI learning/pack/export operations.

## 2. Find your AnythingLLM `STORAGE_DIR`

You need `<STORAGE_DIR>/plugins/agent-skills/`.

| Setup | Typical storage directory |
|---|---|
| **Desktop — Windows** | `C:\Users\<you>\AppData\Roaming\anythingllm-desktop\storage` |
| **Desktop — macOS** | `/Users/<you>/Library/Application Support/anythingllm-desktop/storage` |
| **Desktop — Linux** | `~/.config/anythingllm-desktop/storage` |
| **Desktop (moved storage)** | Whatever **Settings → Admin → General Settings → Storage Location** shows, or click the version number → **Open storage**. |
| **Docker** | The directory mounted as `/app/server/storage` (the host side of your `STORAGE_LOCATION` volume). Create `plugins/agent-skills/` inside it. |
| **Local development** | `<repo>/server/storage/plugins/agent-skills/` |

Create `plugins/agent-skills` if it does not exist.

## 3. Copy the two skill folders

Copy **`virtual-ca-tax-research`** and **`virtual-ca-kb-lookup`** directly into `plugins/agent-skills/`. Do **not** copy the outer `anythingllm` wrapper folder and do not nest the skills deeper: the folder name inside `agent-skills` must equal the `hubId` in `plugin.json`.

Expected result:

```text
<STORAGE_DIR>/plugins/agent-skills/
├── virtual-ca-tax-research/
│   ├── plugin.json
│   ├── handler.js
│   ├── mcp-client.js
│   └── README.md
└── virtual-ca-kb-lookup/
    ├── plugin.json
    ├── handler.js
    ├── mcp-client.js
    └── README.md
```

### Windows Desktop (PowerShell)

```powershell
$dest = "C:\Users\<you>\AppData\Roaming\anythingllm-desktop\storage\plugins\agent-skills"
New-Item -ItemType Directory -Force $dest | Out-Null

Copy-Item -Recurse -Force ".\custom\agents\anythingllm\virtual-ca-tax-research" $dest
Copy-Item -Recurse -Force ".\custom\agents\anythingllm\virtual-ca-kb-lookup" $dest

Get-ChildItem $dest | Select-Object Name
```

### macOS / Linux Desktop

```bash
DEST="$HOME/Library/Application Support/anythingllm-desktop/storage/plugins/agent-skills"
# Linux: DEST="$HOME/.config/anythingllm-desktop/storage/plugins/agent-skills"
mkdir -p "$DEST"
cp -R custom/agents/anythingllm/virtual-ca-tax-research "$DEST/"
cp -R custom/agents/anythingllm/virtual-ca-kb-lookup "$DEST/"
ls "$DEST"
```

### Docker

Copy into the host directory that is mounted as AnythingLLM's storage volume:

```bash
DEST="/path/to/your/storage/plugins/agent-skills"
mkdir -p "$DEST"
cp -R custom/agents/anythingllm/virtual-ca-tax-research "$DEST/"
cp -R custom/agents/anythingllm/virtual-ca-kb-lookup "$DEST/"
```

**Docker → host Virtual CA MCP networking:** inside the AnythingLLM container, `127.0.0.1:8001` is the container itself, not your host. Options:

- Point the skill setting `VIRTUAL_CA_MCP_URL` to `http://host.docker.internal:8001/mcp` (macOS/Windows Docker Desktop; on Linux add `--add-host=host.docker.internal:host-gateway` or use the host's LAN IP / host networking), **and**
- Make Virtual CA MCP listen on an interface reachable from the container. Default loopback bind (`127.0.0.1`) is not reachable from a container. For example, on a trusted local machine only (Virtual CA MCP has **no authentication**):

  ```powershell
  $env:MCP_ALLOWED_HOSTS = "host.docker.internal:*"
  .\.venv\Scripts\virtual-ca.exe mcp --host 0.0.0.0 --allow-remote
  ```

  (A non-loopback bind requires `--allow-remote`; `MCP_ALLOWED_HOSTS` keeps the DNS-rebinding allowlist active for the hostname the container uses. Do not expose this unauthenticated server to untrusted networks.)

If AnythingLLM Desktop runs natively on the same machine as Virtual CA MCP, the default `http://127.0.0.1:8001/mcp` needs no changes.

## 4. Load skills and configure the URL in AnythingLLM

1. Open AnythingLLM → **Settings → Agent Skills** (the skill settings panel). If you just copied the folders into a running instance, reload the page first.
2. You should see **Virtual CA Tax Research** and **Virtual CA KB Lookup** listed.
3. Click each skill and confirm:
   - **VIRTUAL_CA_MCP_URL** = `http://127.0.0.1:8001/mcp` (or your Docker/LAN URL ending in `/mcp`).
4. Enable both skills, click **Save**.
5. If an agent session was already active while you edited files, run `/exit` in that chat and start a new agent turn so the updated handler is reloaded (hot reload reloads handler code; new skills appear after a page reload).

Keep your existing Virtual CA MCP server configuration in AnythingLLM if you want the raw MCP tools available as a fallback. The recommended workflow uses the two custom skills first; you can also disable the raw Virtual CA MCP tools in the agent skill list if you want the agent to rely only on the controlled skills (the skills still call the MCP server themselves; do not delete the MCP server configuration).

## 5. Paste the system/agent prompt

Open [SYSTEM_PROMPT.md](SYSTEM_PROMPT.md), copy its full contents, and paste it into the system prompt used for the workspace where you run `@agent` (in AnythingLLM: workspace **Settings → Chat Settings / Agent Settings → System Prompt**; labels vary slightly by version). If your build has no separate agent prompt, use the workspace system prompt or prepend the prompt text to the first `@agent` message.

The prompt follows a clear six-stage loop — **Understand Query → Gaps + Assumptions → Plan → Execute → Grounding Loop with Circuit Breaker → Final Results** — and keeps the agent controlled: research once for a comprehensive full-text dossier, work through all evidence in bulk, cite exact `[uid]` values, use iterative batched KB Lookup rounds (up to 8 UIDs/sections per call; at most 4 lookup rounds after research) only for material gaps/truncated/deferred blocks, disclose stubs/mapping/pack flags and KB gaps, never expose reasoning, label missing statutory inputs as unverified, and end with explicit assumptions, limitations/gaps and a concise answer (target ≤1,100 words, hard ceiling ~1,600 words / 10,000 chars, unless exhaustive detail is requested).

## 6. Test inside AnythingLLM

Start an agent chat with `@agent` (or the tools menu) and try:

```text
@agent For FY 2026-27 (AY 2027-28), I am a resident individual aged 35 under the new tax regime. I have salary income, an ESOP perquisite from listed shares, short-term capital gains on listed equity, long-term capital gains on listed equity, dividend income and interest income. Gather the statutory evidence and show the computation framework, including rebate, surcharge marginal relief and cess.
```

Expected behavior:

1. The agent calls **Virtual CA Tax Research** with a question + sections; the skill returns a comprehensive dossier with full chunk text in bulk, mappings, coverage checks, evidence blocks and warnings (in the current KB the surcharge rate tiers appear as a `[GAP]` because the First Schedule rate table text is not in the loaded chunks).
2. The agent reads the full dossier and, if a specific condition/rate is missing, truncated (`mcp_truncated=true`), or listed as deferred, calls **Virtual CA KB Lookup** in additional rounds. Each call batches multiple UIDs/sections (up to 8 for `chunk`/`mapping`, 6 for `neighborhood`) and stops at the host circuit breaker.
3. Final answer is concise (target ≤1,100 words; hard ceiling ~1,600 words / 10,000 chars, unless exhaustive detail is requested), cites exact `[uid]` values, separates special-rate capital gains from slab income, shows steps, and explicitly flags unverified surcharge rates rather than inventing them.

Recommended AnythingLLM runtime limits: set `AGENT_MAX_TOOL_CALLS=8` in the AnythingLLM storage `.env` as the hard tool-call circuit breaker (allows the initial research plus up to ~4 targeted lookup rounds with headroom), keep `GENERIC_OPEN_AI_MODEL_TOKEN_LIMIT=262144` (large enough for full-text evidence across rounds), and keep `GENERIC_OPEN_AI_MAX_TOKENS` moderate (e.g. 32768). Restart AnythingLLM after `.env` changes. The prompt's soft cap of 4 lookup rounds and the env circuit breaker together prevent runaway loops while letting the LLM gather complete evidence in bulk.

Quick direct tool checks if the agent doesn't call the skills:

- Ask: `"Show the full untruncated text of ITA_2025:SEC:73."` → **Virtual CA KB Lookup** `action="chunk"`, `uid="ITA_2025:SEC:73"`, `full=true`.
- Ask: `"Map old section 111A to the Income-tax Act 2025."` → **Virtual CA KB Lookup** `action="mapping"`, `section="111A"`.

## 7. Run the offline/live handler smoke test (optional, outside AnythingLLM)

```powershell
node custom/agents/anythingllm/tests/smoke.mjs
```

This runs both `handler.js` files directly against your running Virtual CA MCP server (default `http://127.0.0.1:8001/mcp`; set `VIRTUAL_CA_MCP_URL` to override). It checks validation errors, all lookup actions, the full example scenario, mapping directions and string/return/no-reasoning invariants. It does not touch AnythingLLM.

## 8. Updating or removing

- **Update:** overwrite the two skill folders with the new copies; in an active agent chat run `/exit` and reload the page.
- **Remove:** delete `virtual-ca-tax-research/` and `virtual-ca-kb-lookup/` from `plugins/agent-skills/`; reload AnythingLLM. No AnythingLLM database or Virtual CA KB changes are made by these skills.
- **Updating the saved workspace prompt:** AnythingLLM stores the workspace prompt in its database, so editing `SYSTEM_PROMPT.md` on disk does not update an existing workspace. Re-paste the updated prompt into the workspace's Agent/Chat Settings (or update `workspaces.openAiPrompt` in `anythingllm.db` while AnythingLLM is stopped) and restart/reload.

## 9. Troubleshooting

| Symptom | Fix |
|---|---|
| Skills not listed in Agent Skills | Confirm exact folder names match `hubId` (`virtual-ca-tax-research`, `virtual-ca-kb-lookup`), each contains `plugin.json`, `handler.js`, `mcp-client.js`, `plugin.json` has `"active": true` and `"imported": true`; reload the page. |
| Skill returns `cannot reach Virtual CA MCP ...` | Start `virtual-ca mcp`; check port/host; confirm `VIRTUAL_CA_MCP_URL` ends with `/mcp`; Docker needs `host.docker.internal` + reachable bind as described above. |
| `HTTP 421` | Virtual CA rejected the `Host` header via its DNS-rebinding allowlist. Use `127.0.0.1`/`localhost`, or for Docker/remote set `MCP_ALLOWED_HOSTS` / `--allow-remote` on the Virtual CA MCP side. |
| `HTTP 403` | Origin/transport security rejected the request; the skill makes non-browser Node calls without an `Origin` header, so check any proxy/allowlist in front of MCP. |
| `HTTP 404` | `VIRTUAL_CA_MCP_URL` likely missing `/mcp` or wrong port. |
| Skill edits not taking effect | Run `/exit` in the active agent chat and reload the AnythingLLM page (handler.js is re-required on load; an active agent session holds the old module). |
| `ask` action says LLM unavailable/failed | Server LLM is disabled or gateway model is wrong. Use `virtual-ca-tax-research` or lookup `search`/`chunk`/`neighborhood`/`mapping` (no server LLM needed); check Virtual CA `LLM_ENABLED`/`LLM_MODEL`. |
| Dossier shows `[GAP]` for surcharge | The loaded KB chunks do not contain the First Schedule/Finance Act surcharge rate table rows. Do not invent them; confirm the rates from the official Finance Act or load a properly parsed Finance Act/First Schedule document into Virtual CA, then re-run. |
| Agent ignores skills / uses raw MCP / loops on one lookup per UID | Keep the system prompt from `SYSTEM_PROMPT.md`; disable extra unrelated tools or raw Virtual CA MCP tools in the agent skill list while keeping the MCP server configured; set `AGENT_MAX_TOOL_CALLS=8` in AnythingLLM storage `.env` and restart; check `Max Tool Calls` in AnythingLLM Agent Skills settings; re-paste the updated prompt into the workspace settings (prompt edits on disk are not auto-synced to the workspace). The prompt tells the agent to batch up to 8 UIDs/sections per call and avoid duplicate lookups. |
| Output too large or agent answers too long | Use `statute_code`/`sections` to narrow, ensure the updated `SYSTEM_PROMPT.md` is pasted into the workspace, and lower `GENERIC_OPEN_AI_MAX_TOKENS` in AnythingLLM storage `.env` (restart required). The skills intentionally return full chunk text in bulk up to transport safety ceilings (research 150k evidence chars / 150 blocks / 200k output; lookup 110k output) and list deferred UIDs rather than trimming chunks; if the host has a smaller context window, lower `MAX_EVIDENCE_BLOCKS`/`MAX_EVIDENCE_CHARS`/`MAX_FINAL_CHARS` in `virtual-ca-tax-research/handler.js` or `MAX_OUTPUT_CHARS` in `virtual-ca-kb-lookup/handler.js`. The final-answer concision limits live in the system prompt, separate from evidence retrieval. |
| Warnings list deferred UIDs or `mcp_truncated=true` | The safety ceiling was reached or a full-text resource read failed, so those blocks were not fully shown (no block is ever sliced mid-text). If they matter for the calculation, make another batched `action="chunk"` round for the listed UIDs, or narrow the research question/section refs; otherwise disclose the limitation and answer from the complete blocks already retrieved. |
| Stored/API response contains a huge hidden-reasoning block before the final answer | AnythingLLM's `generic-openai` provider wraps gateway `reasoning_content` in think-style tags inside `textResponse` for its reasoning UI; this is not skill/MCP output. The final answer after the block is still capped by the prompt. Lower the reasoning budget in the gateway/model configuration (Virtual CA's UI supports `reasoning_budget_tokens`, but AnythingLLM's provider does not forward it) or use a non-reasoning model. |
