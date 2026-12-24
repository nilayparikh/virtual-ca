# Configuration

All settings are read from environment variables or `.env` (loaded automatically by
`virtual_ca.config` via pydantic-settings). See [`.env.example`](../.env.example) for the complete,
commented list, and [ARCHITECTURE.md §7](../ARCHITECTURE.md#7-configuration) for the grouped
reference.

Set the endpoints to your own OpenAI-compatible gateway:

| Variable | Default / placeholder | Notes |
|---|---|---|
| `LOCAL_KB_DIR` | `./.local_kb` | Local embedded storage: Chroma store, `graph.json`, `fts.db`, `sessions.db` |
| `DOCUMENTS_DIR` | `./data/examples` | Offline post-Docling bundles for the offline indexing pipeline (Learning Agent) |
| `EMBEDDING_API_URL` | `https://your-gateway.example/v1/embeddings` | Your OpenAI-compatible embeddings endpoint |
| `EMBEDDING_MODEL` | `local-embeddings` | Sent as `model` (Qwen3 Embedding 4B) |
| `EMBEDDING_DIM` | `2560` | Validated on every embedding response |
| `EMBEDDING_API_KEY` | _(secret)_ | Gateway key: `Authorization: Bearer <key>`; never commit |
| `LLM_BASE_URL` | `https://your-gateway.example/v1` | Your OpenAI-compatible chat base URL |
| `LLM_MODEL` | `local-llm` | Offline indexing + online serving reasoning model |
| `LLM_CONTEXT_WINDOW_TOKENS` | `262144` | Model context window (e.g. 64K–256K; prompt + completion incl. reasoning); independent of thinking depth, which is controlled only by `reasoning_effort` |
| `LLM_THINKING_LEVEL` | `low` | Default thinking level for Ask mode: `low`, `mid` or `high` |
| `LLM_THINKING_LOW_EFFORT` / `LLM_THINKING_MID_EFFORT` / `LLM_THINKING_HIGH_EFFORT` | `low` / `high` / `max` | Gateway `reasoning_effort` tier per thinking level (no token-count hard cap) |
| `LLM_REASONING_EFFORT` | `low` | Default `reasoning_effort` for calls without a level (learning, session updater); blank keeps the gateway/model default |
| `LLM_API_KEY` | _(blank)_ | Optional override; falls back to `EMBEDDING_API_KEY` |
| `LLM_MAX_CALLS_PER_DOC` | `1500` | Learning call budget guard (scales with sections + tables) |
| `SERVING_MAX_TOOL_CALLS` | `4` | Hard cap on tool calls in the bounded Ask tool loop (`0` disables tools); overridable per turn via Web UI / API / MCP `max_tool_calls` or CLI `--max-tool-calls` |
| `LEARN_LLM_MODE` | `auto` | Default offline indexing mode: `auto` / `off` / `full` |
| `STM_MAX_TURNS` / `STM_SUMMARY_TRIGGER` | `8` / `12` | Session/working-memory buffer size / rolling summary trigger |
| `STM_DB_PATH` / `STM_TTL_HOURS` | `./.local_kb/sessions.db` / `72` | SQLite session store / expiry |
| `WEB_HOST` / `WEB_PORT` | `127.0.0.1` / `8000` | Default bind address and port for `virtual-ca ui` |
| `WEB_ALLOW_THINKING` | `false` | Server gate for ephemeral model-thinking diagnostics in the UI (`--allow-thinking` overrides) |
| `MCP_HOST` / `MCP_PORT` | `127.0.0.1` / `8001` | Default bind address and port for `virtual-ca mcp` (`--host`/`--port` override) |
| `MCP_ALLOWED_HOSTS` / `MCP_ALLOWED_ORIGINS` | _(blank)_ | Optional comma-separated extra `Host`/`Origin` allowlist entries for non-loopback MCP binds |

> Replace the placeholder URLs with your actual gateway endpoint. Storage is always the local
> embedded stack; there is no `STORAGE_BACKEND`, `DATABASE_URL`, or `POSTGRES_*` configuration.
> The MCP server is Serving-only and never exposes model thinking/reasoning; see
> [MCP.md](MCP.md) for its transport security and allowlist rules.
