# Run the online serving agent (Serving Agent)

The online serving agent (called the Serving Agent in this repository) queries the local knowledge
base. Check the knowledge base first:

```powershell
.\.venv\Scripts\virtual-ca.exe stats --json
```

**Context retrieval only (no LLM):**

```powershell
.\.venv\Scripts\virtual-ca.exe query "What does section 15 say?"
.\.venv\Scripts\virtual-ca.exe query "mapping for section 20" --statute ITA_2025 --top-k 8
.\.venv\Scripts\virtual-ca.exe query "What does section 15 say?" --json
```

**Grounded answer with citations and verification (LLM):**

```powershell
.\.venv\Scripts\virtual-ca.exe ask "What deduction applies under section 15?"
.\.venv\Scripts\virtual-ca.exe ask "What deduction applies under section 15?" --show-trace
.\.venv\Scripts\virtual-ca.exe ask "I am an individual. What about the second proviso?" --session-id client-1 --json
```

**Interactive multi-turn chat (persistent session with short-term memory):**

```powershell
.\.venv\Scripts\virtual-ca.exe chat --session-id client-1
.\.venv\Scripts\virtual-ca.exe chat --new-session
.\.venv\Scripts\virtual-ca.exe chat --session-id client-1 --reset-session
```

- `query` returns provenance-rich context blocks only and never calls the LLM.
- `ask` returns a grounded answer with `[uid]` citations and a verification report; it persists
  session state only when `--session-id` is supplied.
- `chat` keeps a persistent session (profile slots, working memory, conversation summary); type
  `exit` to quit or `reset` to clear the session.

**What happens on `ask` / `chat`:** deterministic citation extraction and hybrid retrieval seed
→ bounded agentic tool loop (`resolve_mapping`, `get_section_neighborhood`, `hybrid_search`,
`get_chunk`; typical 1–2 LLM calls; hard iteration cap from `SERVING_MAX_TOOL_CALLS`, default `4`,
overridable with `max_tool_calls` or `ask --max-tool-calls N`, `0` disables tools) → RRF (k=60)
+ ranking-only applicability boost + graph expansion + small-to-big (parent-document) context
expansion + domain-specific source-precedence ordering → deterministic post-generation verification
by a verifier/critic (strict `[uid]` citations, plain-text mentions, split/merged/omitted mapping
flags, incomplete-source `has_full_text=false` disclosure, supplement attribution, groundedness)
→ one-shot self-correction/repair (`answer_repair_v1`) only on hard failure → citation-grounded
answer with citations and `VerificationReport`. A single post-turn call updates taxpayer profile
slots and the rolling summary; working memory is updated deterministically.

**Mandatory/developmental information packs:** when packs are learned (`virtual-ca pack learn`),
`query`/`ask`/`chat` retrieve them automatically alongside statutory content. Supplemental pack
units can match hybrid search directly or be pulled in by statutory anchors via `SUPPLEMENTS`
edges. Context blocks and tool payloads carry `track`, `pack_id`, `revision`, `issuer`,
`unit_kind`, `fact_key` and `anchors`, and domain-specific source-precedence ordering (the
`authority_tier` field) is:

```text
current_act → prior_act → rules → forms → circulars → schedules
→ mandatory → developmental → memory
```

Pack blocks are supplementary, never statute: the online serving agent is instructed to present
them as supplemental, cite their exact `[uid]`, prefer statutory text on conflict, and prefer
mandatory over developmental guidance when both overlap. The deterministic verifier checks that
every cited supplemental block carries mandatory/developmental track + `pack_id` metadata. `virtual-ca stats`
reports `info_packs`, `mandatory_packs`, `developmental_packs`, `info_pack_units`,
`info_pack_facts` and `info_units`. `VirtualCA` exposes `.learn_pack()`, `.validate_pack()`,
`.list_packs()`, `.get_pack()`, `.remove_pack()` and `.reset_packs()`; after `pack
remove`/`pack reset`/replacement, stale pack UIDs are pruned from session working memory.

**Run the online serving agent from Python:**

```python
import asyncio
from virtual_ca.app import VirtualCA


async def main() -> None:
    async with VirtualCA() as app:
        result = await app.query("What does section 15 say?", top_k=8)
        print(f"{len(result.blocks)} context blocks")

        answer = await app.ask(
            "What deduction applies under section 15?",
            session_id="client-1",
        )
        print(answer.answer)
        print("verified:", answer.verification.passed)
        print("citations:", [citation.uid for citation in answer.citations])

        state = app.session("client-1")
        print("session turns:", len(state.turns))
        print(app.stats())


asyncio.run(main())
```

The `VirtualCA` facade exposes `.learn()`, `.query()`, `.ask()`, `.ask_stream()`, `.session()`,
`.reset_session()`, `.stats()`, `.export_kb()`, `.import_kb()` and `.close()` (or use
`async with VirtualCA() as app:`). `export_kb`/`import_kb` require `VirtualCA` to own its storage.
`ask()`/`ask_stream()` also accept optional `max_tool_calls` (non-negative; `0` disables tools;
omitted uses `SERVING_MAX_TOOL_CALLS`), optional `thinking_level`, and optional ephemeral
`attachments` (a list of `virtual_ca.models.Attachment` text or raw-base64 image items) for the
vision-capable `local-llm`; they use the same validation/limits as web Ask mode, bypass the LLM
cache, and are never persisted to STM, traces or exports.
For automation, `LearningAgent` (offline indexing pipeline) and `ServingAgent` (online serving
agent) are also available directly under `virtual_ca.learning.agent` and
`virtual_ca.serving.agent`.

**Other transports:** the optional local web UI (`virtual-ca ui`, [WEB_UI.md](WEB_UI.md)) and the
optional MCP Streamable HTTP server (`virtual-ca mcp`, [MCP.md](MCP.md)) are additive Serving-only
transports over the same embedded KB, `VirtualCA` facade, retrieval, verification and STM
semantics. Run only one of them at a time against a given `LOCAL_KB_DIR` (embedded storage is
single-process).
