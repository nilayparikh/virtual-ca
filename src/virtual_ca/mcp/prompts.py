"""Static MCP prompt templates, server instructions and usage guide.

These are client-side prompt templates returned by ``prompts/get``; they never
call the internal answer LLM or tools server-side. They are not part of the
six-prompt gateway registry.
"""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

PROMPT_NAMES: tuple[str, ...] = (
    "grounded_answer",
    "research_question",
    "compare_section_mapping",
)

SERVER_INSTRUCTIONS = """\
Virtual CA is a local GraphRAG knowledge base for Indian Income Tax statutes
(Income-tax Act 2025 / Income Tax Rules 2026 plus prior-law Income-tax Act 1961 /
Income Tax Rules 1962 stubs) and supplemental mandatory/developmental Information
Packs.

Tool workflow:
- Use `ask` for a verified grounded answer with exact `[uid]` citations (calls the
  server answer LLM).
- Use `query_context` for context-only retrieval with no answer LLM and reason over
  the returned blocks yourself.
- Use `hybrid_search` for filtered lookup, `get_chunk` for parent-document-expanded unit text,
  `get_section_neighborhood` for related rules/forms/xrefs/memory/packs, and
  `resolve_mapping` for current-vs-prior Act comparisons.
- Use `get_stats` for KB status and `get_session` to inspect session memory.

Sessions: multi-turn memory requires a session. Call `create_session`, reuse its
`session_id` in `ask` and `query_context`, and use `reset_session` to clear it.

Grounding rules:
- Always cite exact `[uid]` values returned by tools; never invent UIDs or section
  numbers.
- `has_full_text=false` / `stub=true` means the full text is not loaded. Disclose
  that instead of filling prior-law text from memory.
- Blocks with `track` `mandatory` or `developmental` are supplemental Information
  Packs, not statute. Name the `pack_id` and prefer statutory text on conflict.
- For split, merged or omitted mappings, state the mapping status.
- Check a block's `effective_date` and loaded commencement text before applying it
  to a specified FY/AY/TY; never apply a provision to a year before its effective
  date or commencement.
- Tool block `content` is capped at 1600 characters and marked
  `content_truncated`; read `virtualca://chunks/{uid}` for full untruncated expanded text.

Read `virtualca://guide` for the full guide and `virtualca://capabilities` for
server limits. Virtual CA is an educational/reference implementation only, not
legal or tax advice.
"""


def build_guide_markdown() -> str:
    """Return the Markdown usage guide served at ``virtualca://guide``."""
    return f"""\
# Virtual CA MCP guide

{SERVER_INSTRUCTIONS}
## Tools (10)

| Tool | Purpose |
|---|---|
| `ask` | Grounded verified answer with `[uid]` citations (uses the server LLM). |
| `query_context` | Deterministic source-precedence-ordered retrieval context (no answer LLM). |
| `hybrid_search` | Vector + FTS5 hybrid lookup with deterministic filters only. |
| `get_chunk` | Parent-document-expanded unit fetch: requested UID plus parent, siblings and descendant sub-sections/clauses. |
| `get_section_neighborhood` | Related rules, forms, cross-references, notes, mappings, packs. |
| `resolve_mapping` | Deterministic bidirectional section mapping (`MAPS_FROM`). |
| `create_session` | Create a fresh STM session and return its `session_id`. |
| `get_session` | Read-only STM session lookup. |
| `reset_session` | Clear one STM session (idempotent). |
| `get_stats` | KB statistics, pack summaries, transport mode and limits. |

## Resources (8)

- `virtualca://guide` (text/markdown) — this guide.
- `virtualca://capabilities` — version, LLM gate, transport mode, limits, names.
- `virtualca://stats` — KB statistics.
- `virtualca://documents` — learned document summaries (no paths or hashes).
- `virtualca://packs` — learned Information Pack summaries.
- `virtualca://packs/{{pack_id}}` — one pack summary, documents and counts.
- `virtualca://sessions/{{session_id}}` — serialized STM session (read-only).
- `virtualca://chunks/{{uid}}` — full untruncated parent-document-expanded blocks for one UID.

## Prompts (3)

- `grounded_answer(question, session_id?)` — call `ask` and present the verified
  answer with citations, verification warnings and incomplete-source/pack disclosure.
- `research_question(question, statute_code?)` — research with `query_context`
  and follow-up retrieval tools, citing only returned `[uid]` values.
- `compare_section_mapping(section, from_act?, to_act?)` — compare mapped
  provisions with `resolve_mapping` and `get_chunk`, stating mapping status.

## Scope, sessions and limits

- This MCP server is Serving-only and read-only for the knowledge base: no
  learning, pack mutation, review resolution, export/import or other KB writes.
- Tool block `content` is capped at 1600 characters (`content_truncated=true`);
  use `virtualca://chunks/{{uid}}` for full text.
- Conversation state lives in the local STM SQLite store keyed by explicit
  `session_id` tool arguments; each session processes one `ask` turn at a time.
- Do not run `virtual-ca ui` and `virtual-ca mcp` simultaneously against the same
  `LOCAL_KB_DIR`.
- Educational/reference implementation only; not legal or tax advice.
"""


GUIDE_MARKDOWN = build_guide_markdown()


def grounded_answer_prompt(
    question: Annotated[str, Field(description="The user's income-tax question to answer.")],
    session_id: Annotated[
        str | None,
        Field(description="Optional STM session id to continue a conversation."),
    ] = None,
) -> str:
    """Call the Virtual CA ``ask`` tool and present the verified answer."""
    session_line = (
        f" Pass session_id={session_id!r} so the server continues that session."
        if session_id
        else " Omit session_id for a one-off answer (no session memory)."
    )
    return (
        "You are answering an Indian income-tax question using the Virtual CA MCP server.\n\n"
        f"Question: {question}\n\n"
        "Workflow:\n"
        f"1. Call the `ask` tool with this exact question.{session_line}\n"
        "2. Present the returned `answer` as your answer. Keep every exact `[uid]` citation "
        "inline as returned; do not invent, alter or drop citations, and do not add claims "
        "unsupported by the tool result.\n"
        "3. Report the `verification` status and any `warnings`. If `verification.passed` "
        "is false, say so clearly.\n"
        "4. For any source with `has_full_text=false` or `stub=true`, disclose that its full "
        "text is not loaded in the KB. For `track` mandatory/developmental sources, name the "
        "pack (`pack_id`) and label it as supplemental, not statute.\n"
        "5. If `ask` reports that the LLM is disabled or fails, call `query_context` with "
        "the same question and answer only from the returned blocks, citing exact `[uid]` "
        "values and disclosing stubs and gaps."
    )


def research_question_prompt(
    question: Annotated[str, Field(description="The income-tax research question to investigate.")],
    statute_code: Annotated[
        str | None,
        Field(description="Optional statute filter such as ITA_2025 or ITR_2026."),
    ] = None,
) -> str:
    """Research a question with deterministic retrieval tools and cite exact UIDs."""
    filter_line = f" Pass statute_code={statute_code!r} as a hard filter." if statute_code else ""
    return (
        "Research the following Indian income-tax question using the Virtual CA MCP "
        "retrieval tools.\n\n"
        f"Question: {question}\n\n"
        "Workflow:\n"
        f"1. Start with `query_context` for this question.{filter_line}\n"
        "2. Follow up as needed with `get_section_neighborhood` for related rules, forms, "
        "cross-references, notes and packs, `get_chunk` for parent-document-expanded unit text, and "
        "`resolve_mapping` for current-vs-prior Act comparisons. If a block is marked "
        "`content_truncated=true`, read `virtualca://chunks/{uid}` for the full text.\n"
        "3. Cite only exact `[uid]` values returned by tools; never invent UIDs or section "
        "numbers.\n"
        "4. State the mapping status (direct/split/merged/new/omitted) whenever mapping "
        "is discussed. Disclose sources with `has_full_text=false` or `stub=true` instead "
        "of filling prior-law text from memory.\n"
        "5. Label `track` mandatory/developmental blocks as supplemental Information Pack "
        "content and name the `pack_id`.\n"
        "6. Summarize what was found, cite the supporting `[uid]` values, and list any gaps "
        "or unresolved questions explicitly."
    )


def compare_section_mapping_prompt(
    section: Annotated[
        str,
        Field(description="Section number (e.g. 80C, 194J) or UID to compare."),
    ],
    from_act: Annotated[
        str, Field(description="Source statute code, e.g. ITA_2025 or ITA_1961.")
    ] = "ITA_2025",
    to_act: Annotated[
        str, Field(description="Target statute code, e.g. ITA_1961 or ITA_2025.")
    ] = "ITA_1961",
) -> str:
    """Compare a section across the current and prior Acts using resolve_mapping."""
    return (
        "Compare the mapped provisions for the following section using the Virtual CA "
        "MCP server.\n\n"
        f"Section: {section}\n"
        f"Direction: {from_act} -> {to_act}\n\n"
        "Workflow:\n"
        f"1. Call `resolve_mapping` with section={section!r}, from_act={from_act!r} and "
        f"to_act={to_act!r}.\n"
        "2. State the direction and the mapping status (`direct`, `split`, `merged`, `new` "
        "or `omitted`) and each mapping's `mapping_type`. If `found` is false or the call "
        "returns an error, report that without inventing a mapping.\n"
        "3. Fetch mapped units with `get_chunk` only for UIDs returned by the resolution, "
        "or read `virtualca://chunks/{uid}` for full untruncated text.\n"
        "4. Compare the current and prior provisions using exact `[uid]` citations from the "
        "returned tool results only.\n"
        "5. Explicitly disclose when mapped prior-law text is not loaded "
        "(`has_full_text=false` / `stub=true`); do not fill prior-law text from memory."
    )


def prompt_functions() -> list[tuple[str, str, str, Any]]:
    """Return ``(name, title, description, fn)`` tuples for server registration."""
    return [
        (
            "grounded_answer",
            "Grounded answer",
            "Ask Virtual CA for a verified, cited answer and present it safely.",
            grounded_answer_prompt,
        ),
        (
            "research_question",
            "Research question",
            "Research an income-tax question with deterministic retrieval tools.",
            research_question_prompt,
        ),
        (
            "compare_section_mapping",
            "Compare section mapping",
            "Compare current and prior Act provisions for one section.",
            compare_section_mapping_prompt,
        ),
    ]
