"""Pydantic v2 data contracts shared by the Learning and Serving layers.

These models are the vocabulary spoken by the storage Protocols. Backend
adapters convert to/from their native representations internally.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# ---------------------------------------------------------------------------
# Timestamp helper
# ---------------------------------------------------------------------------


def utcnow() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Controlled vocabularies
# ---------------------------------------------------------------------------

DocType = Literal["act_document", "bare_act", "rules", "finance_act", "circulars"]
StatuteStatus = Literal["in_force", "repealed"]
SourceFormat = Literal["docling_json_raw", "docling_wrapped", "markdown"]
BlockKind = Literal["text", "table"]

TableClassification = Literal[
    "comparative_mapping_table",
    "rate_or_slab_table",
    "compliance_or_form_table",
    "statutory_prose",
    "proviso",
    "explanation",
    "toc",
    "index",
    "other",
    "degraded_unreadable",
]
TABLE_CLASSIFICATIONS: tuple[str, ...] = (
    "comparative_mapping_table",
    "rate_or_slab_table",
    "compliance_or_form_table",
    "statutory_prose",
    "proviso",
    "explanation",
    "toc",
    "index",
    "other",
    "degraded_unreadable",
)

MappingType = Literal["direct", "split", "merged", "new", "omitted"]
Method = Literal["deterministic", "llm"]
MemoryKind = Literal["summary", "mapping_explanation", "table_fact"]
SubSectionKind = Literal["sub_section", "proviso", "explanation", "clause"]
LearnMode = Literal["auto", "off", "full"]

# Supplementary learning tracks (statutory remains the existing hardcoded path).
PackTrack = Literal["mandatory", "developmental"]
LearningTrack = Literal["statutory", "mandatory", "developmental"]
PACK_TRACKS: tuple[str, ...] = ("mandatory", "developmental")
InfoUnitKind = Literal["text", "table", "fact"]
PackRelation = Literal[
    "supplements",
    "operationalizes",
    "elaborates",
    "references",
    "example",
    "deadline",
    "rate",
    "exception",
    "other",
]

EntityType = Literal[
    "section",
    "subsection",
    "proviso",
    "explanation",
    "rule",
    "form",
    "circular",
    "notification",
    "schedule",
    "table_fact",
    "memory_note",
    "info_unit",
]
ENTITY_TYPES: tuple[str, ...] = (
    "section",
    "subsection",
    "proviso",
    "explanation",
    "rule",
    "form",
    "circular",
    "notification",
    "schedule",
    "table_fact",
    "memory_note",
    "info_unit",
)

NodeLabel = Literal[
    "Statute",
    "Chapter",
    "Section",
    "SubSection",
    "Rule",
    "Form",
    "CircularOrNotification",
    "Schedule",
    "Concept",
    "MemoryNote",
    "InfoPack",
    "InfoUnit",
]
NODE_LABELS: tuple[str, ...] = (
    "Statute",
    "Chapter",
    "Section",
    "SubSection",
    "Rule",
    "Form",
    "CircularOrNotification",
    "Schedule",
    "Concept",
    "MemoryNote",
    "InfoPack",
    "InfoUnit",
)

EdgeLabel = Literal[
    "ENACTS",
    "CONTAINS",
    "MAPS_FROM",
    "IMPLEMENTED_BY",
    "PRESCRIBES",
    "CROSS_REFERENCES",
    "AMENDED_BY",
    "APPLIES_TO",
    "SUMMARIZES",
    "TAGGED_WITH",
    "RELATES_TO",
    "SUPPLEMENTS",
]
EDGE_LABELS: tuple[str, ...] = (
    "ENACTS",
    "CONTAINS",
    "MAPS_FROM",
    "IMPLEMENTED_BY",
    "PRESCRIBES",
    "CROSS_REFERENCES",
    "AMENDED_BY",
    "APPLIES_TO",
    "SUMMARIZES",
    "TAGGED_WITH",
    "RELATES_TO",
    "SUPPLEMENTS",
)

TaxpayerCategory = Literal[
    "Individual", "HUF", "Firm", "LLP", "Company", "Trust", "AOP/BOI", "Non-resident"
]
Regime = Literal["old", "new", "both", "unspecified"]
AssesseeType = Literal[
    "Individual", "HUF", "Firm", "LLP", "Company", "Trust", "AOP/BOI", "Non-resident", "Other"
]
TaxRegime = Literal["New", "Old", "Unspecified"]
ResidentialStatus = Literal["ROR", "RNOR", "NR"]

AuthorityTier = Literal[
    "current_act",
    "prior_act",
    "rules",
    "forms",
    "circulars",
    "schedules",
    "mandatory",
    "developmental",
    "memory",
]
AUTHORITY_ORDER: tuple[str, ...] = (
    "current_act",
    "prior_act",
    "rules",
    "forms",
    "circulars",
    "schedules",
    "mandatory",
    "developmental",
    "memory",
)

VerificationFailureCode = Literal[
    "unknown_citation",
    "unsupported_plaintext_mention",
    "missing_mapping_status",
    "missing_stub_disclosure",
    "unattributed_supplement",
    "no_citation",
    "reasoning_leakage",
]

LearningRunStatus = Literal["running", "completed", "failed", "partial", "budget_exhausted"]
LearningItemStatus = Literal["accepted", "rejected", "review"]
ReviewStatus = Literal["pending", "resolved", "dismissed"]

CATEGORY_FLAG_MAP: dict[str, str] = {
    "Individual": "applies_individual",
    "HUF": "applies_huf",
    "Firm": "applies_firm",
    "LLP": "applies_llp",
    "Company": "applies_company",
    "Trust": "applies_trust",
    "AOP/BOI": "applies_aop_boi",
    "Non-resident": "applies_non_resident",
}
APPLICABILITY_FLAG_NAMES: tuple[str, ...] = (
    "applies_individual",
    "applies_huf",
    "applies_firm",
    "applies_llp",
    "applies_company",
    "applies_trust",
    "applies_aop_boi",
    "applies_non_resident",
    "applies_unspecified",
    "applies_old_regime",
    "applies_new_regime",
    "applies_regime_both",
)

_SHA256_PATTERN = r"^[0-9a-f]{64}$"


class _Model(BaseModel):
    """Strict base model: unknown fields are rejected to catch typos early."""

    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------------
# Source documents (offline post-Docling bundles)
# ---------------------------------------------------------------------------

BBox = tuple[float, float, float, float]


class BundleMetadata(_Model):
    """Statute manifest from ``metadata.json`` (with inference fallback later)."""

    statute_code: str = Field(min_length=1)
    statute_name: str = ""
    year: int | None = None
    status: StatuteStatus = "in_force"
    effective_from: date | None = None
    doc_type: DocType = "act_document"
    mapping_direction: str | None = None
    statute_aliases: list[str] = Field(default_factory=list)
    extra: dict[str, Any] = Field(default_factory=dict)


class TableData(_Model):
    """Rectangular table grid (cells expanded across spans by the loader)."""

    grid: list[list[str]] = Field(default_factory=list)

    @property
    def n_rows(self) -> int:
        return len(self.grid)

    @property
    def n_cols(self) -> int:
        return max((len(row) for row in self.grid), default=0)


class TableManifest(_Model):
    """Deterministic table pre-parser summary used for classification/mapping."""

    table_id: str = Field(min_length=1)
    doc_id: str | None = None
    page_no: int | None = Field(default=None, ge=1)
    caption: str | None = None
    heading: str | None = None
    n_rows: int = Field(default=0, ge=0)
    n_cols: int = Field(default=0, ge=0)
    column_signature: str = ""
    header_rows: list[list[str]] = Field(default_factory=list)
    first_rows: list[list[str]] = Field(default_factory=list)
    classification: TableClassification | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    column_roles: dict[str, int] = Field(default_factory=dict)
    direction: str | None = None
    quality: Literal["ok", "degraded"] = "ok"
    notes: str | None = None


class SourceBlock(_Model):
    """One content block in canonical reading order."""

    block_id: str = Field(min_length=1)
    kind: BlockKind
    label: str = "text"
    text: str | None = None
    table: TableData | None = None
    page_no: int | None = Field(default=None, ge=1)
    bbox: BBox | None = None

    @model_validator(mode="after")
    def _check_payload(self) -> SourceBlock:
        if self.kind == "text" and self.text is None:
            raise ValueError("text blocks require 'text'")
        if self.kind == "table" and self.table is None:
            raise ValueError("table blocks require 'table'")
        return self


class SourceDocument(_Model):
    """Canonical offline document loaded from a post-Docling bundle."""

    doc_id: str = Field(min_length=1)
    sha256: str = Field(pattern=_SHA256_PATTERN)
    filename: str = ""
    source_path: str = ""
    source_format: SourceFormat = "docling_json_raw"
    metadata: BundleMetadata
    title: str = ""
    blocks: list[SourceBlock] = Field(default_factory=list)
    page_count: int | None = Field(default=None, ge=0)
    markdown: str | None = None
    warnings: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Applicability & retrieval units
# ---------------------------------------------------------------------------


class Applicability(_Model):
    """Controlled-vocabulary applicability metadata (ranking-only boost, never a hard filter)."""

    statute_year: str | None = None
    assessment_year: str | None = None
    tax_year: str | None = None
    taxpayer_categories: list[TaxpayerCategory] = Field(default_factory=list)
    regime: Regime = "unspecified"
    conditions: list[str] = Field(default_factory=list)

    @property
    def flags(self) -> dict[str, bool]:
        """Expand applicability into the 12 boolean flags stored in metadata."""
        categories = set(self.taxpayer_categories)
        result = dict.fromkeys(APPLICABILITY_FLAG_NAMES, False)
        for category, flag_name in CATEGORY_FLAG_MAP.items():
            if category in categories:
                result[flag_name] = True
        result["applies_unspecified"] = not categories
        if self.regime == "old":
            result["applies_old_regime"] = True
        elif self.regime == "new":
            result["applies_new_regime"] = True
        elif self.regime == "both":
            result["applies_regime_both"] = True
        return result


class ChunkMetadata(_Model):
    """Metadata for a unified retrieval unit (``statutory_chunks.metadata``)."""

    context_header: str = ""
    parent_uid: str | None = None
    hierarchy_path: list[str] = Field(default_factory=list)
    has_full_text: bool = True
    mapping_type: MappingType | None = None
    mapping_remarks: str | None = None
    source_uids: list[str] = Field(default_factory=list)
    memory_kind: MemoryKind | None = None
    applicability: Applicability = Field(default_factory=Applicability)
    applies_individual: bool = False
    applies_huf: bool = False
    applies_firm: bool = False
    applies_llp: bool = False
    applies_company: bool = False
    applies_trust: bool = False
    applies_aop_boi: bool = False
    applies_non_resident: bool = False
    applies_unspecified: bool = False
    applies_old_regime: bool = False
    applies_new_regime: bool = False
    applies_regime_both: bool = False
    method: Method = "deterministic"
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    model: str | None = None
    prompt_version: str | None = None
    track: LearningTrack = "statutory"
    pack_id: str | None = None
    revision: str | None = None
    issuer: str | None = None
    pack_title: str | None = None
    unit_kind: InfoUnitKind | None = None
    fact_key: str | None = None
    fact_value: Any = None
    fact_unit: str | None = None
    anchors: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _sync_applicability_flags(self) -> ChunkMetadata:
        for name, value in self.applicability.flags.items():
            setattr(self, name, value)
        return self


class Chunk(_Model):
    """Unified retrieval unit (statutory text, table facts, memory notes)."""

    uid: str = Field(min_length=1)
    doc_id: str = ""
    statute_code: str | None = Field(min_length=1)
    entity_type: EntityType
    section_number: str | None = None
    title: str = ""
    markdown_content: str
    page_range: tuple[int, int] | None = None
    metadata: ChunkMetadata = Field(default_factory=ChunkMetadata)

    @field_validator("page_range")
    @classmethod
    def _validate_page_range(cls, value: tuple[int, int] | None) -> tuple[int, int] | None:
        if value is None:
            return None
        start, end = value
        if start < 1 or end < 1 or start > end:
            raise ValueError("page_range must satisfy 1 <= start <= end")
        return value


class MemoryNote(_Model):
    """Long-term memory note (v1 kinds: summary, mapping_explanation, table_fact)."""

    uid: str = Field(min_length=1)
    kind: MemoryKind
    statute_code: str = Field(min_length=1)
    title: str = ""
    markdown_content: str
    source_uids: list[str] = Field(default_factory=list)
    doc_id: str = ""
    page_no: int | None = Field(default=None, ge=1)
    section_number: str | None = None
    applicability: Applicability | None = None
    method: Method = "llm"
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    model: str | None = None
    prompt_version: str | None = None
    learn_run_id: str | None = None
    evidence_quotes: list[str] = Field(default_factory=list)

    def to_chunk(self) -> Chunk:
        """Convert the note into its unified retrieval-unit representation."""
        entity_type: EntityType = "table_fact" if self.kind == "table_fact" else "memory_note"
        metadata = ChunkMetadata(
            context_header=self.title,
            source_uids=list(self.source_uids),
            memory_kind=self.kind,
            applicability=self.applicability or Applicability(),
            method=self.method,
            confidence=self.confidence,
            model=self.model,
            prompt_version=self.prompt_version,
        )
        page_range = (self.page_no, self.page_no) if self.page_no is not None else None
        return Chunk(
            uid=self.uid,
            doc_id=self.doc_id,
            statute_code=self.statute_code,
            entity_type=entity_type,
            section_number=self.section_number,
            title=self.title,
            markdown_content=self.markdown_content,
            page_range=page_range,
            metadata=metadata,
        )


# ---------------------------------------------------------------------------
# Knowledge graph
# ---------------------------------------------------------------------------


class GraphNode(_Model):
    """Graph vertex with a whitelisted label and provenance properties."""

    uid: str = Field(min_length=1)
    label: NodeLabel
    properties: dict[str, Any] = Field(default_factory=dict)


class GraphEdge(_Model):
    """Directed graph edge; identity is (source, target, edge_type, resolved key)."""

    source_uid: str = Field(min_length=1)
    target_uid: str = Field(min_length=1)
    edge_type: EdgeLabel
    key: str | None = None
    properties: dict[str, Any] = Field(default_factory=dict)

    def resolved_key(self) -> str:
        """Return the explicit key or the edge type as the default identity key.

        Edges with ``key=None`` share the identity ``(source, target,
        edge_type)``, so re-upserting the same edge type replaces its
        properties. An explicit ``key`` discriminates multiple parallel edges
        of the same type between the same nodes (e.g. several
        ``CROSS_REFERENCES`` with different ``reference_text``).
        """
        return self.key if self.key else self.edge_type


class GraphSubgraph(_Model):
    """Nodes and edges returned by a bounded neighborhood traversal."""

    nodes: list[GraphNode] = Field(default_factory=list)
    edges: list[GraphEdge] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Query / context / answer / verification
# ---------------------------------------------------------------------------

AttachmentKind = Literal["text", "image"]


class Attachment(_Model):
    """One user-supplied Ask-mode document attachment (ephemeral turn input).

    ``content`` is plain text for ``kind="text"`` and canonical base64 image
    bytes for ``kind="image"``. Attachments are validated against the shared
    limits in :mod:`virtual_ca.serving.attachments`; they are never persisted
    to session memory, traces, logs or exports.
    """

    name: str = Field(min_length=1, max_length=512)
    kind: AttachmentKind
    media_type: str = Field(min_length=1, max_length=64)
    content: str = Field(min_length=1)


class HardFilters(_Model):
    """Deterministic-only pre-filters (never LLM-derived applicability)."""

    statute_code: str | None = None
    entity_type: EntityType | None = None
    doc_id: str | None = None
    track: LearningTrack | None = None
    pack_id: str | None = None

    @property
    def is_empty(self) -> bool:
        return (
            self.statute_code is None
            and self.entity_type is None
            and self.doc_id is None
            and self.track is None
            and self.pack_id is None
        )

    def items(self) -> dict[str, str]:
        """Return the non-empty filter key/values."""
        result: dict[str, str] = {}
        if self.statute_code is not None:
            result["statute_code"] = self.statute_code
        if self.entity_type is not None:
            result["entity_type"] = self.entity_type
        if self.doc_id is not None:
            result["doc_id"] = self.doc_id
        if self.track is not None:
            result["track"] = self.track
        if self.pack_id is not None:
            result["pack_id"] = self.pack_id
        return result


class ContextBlock(_Model):
    """Provenance-rich retrieval block handed to the Serving Agent."""

    uid: str = Field(min_length=1)
    statute_code: str | None = Field(min_length=1)
    entity_type: EntityType
    title: str = ""
    markdown_content: str
    context_header: str = ""
    section_number: str | None = None
    page_range: tuple[int, int] | None = None
    has_full_text: bool = True
    stub: bool = False
    mapping_type: MappingType | None = None
    mapping_remarks: str | None = None
    authority_tier: AuthorityTier | None = None
    effective_date: date | None = None
    track: LearningTrack = "statutory"
    pack_id: str | None = None
    revision: str | None = None
    issuer: str | None = None
    unit_kind: InfoUnitKind | None = None
    fact_key: str | None = None
    anchors: list[str] = Field(default_factory=list)
    metadata: ChunkMetadata = Field(default_factory=ChunkMetadata)


class QueryRequest(_Model):
    """Request for context retrieval (no LLM answer)."""

    question: str = Field(min_length=1)
    top_k: int | None = Field(default=None, gt=0)
    statute_code: str | None = None
    session_id: str | None = None


class QueryResult(_Model):
    """Context-only retrieval result."""

    question: str
    blocks: list[ContextBlock] = Field(default_factory=list)
    trace: dict[str, Any] = Field(default_factory=dict)


class Citation(_Model):
    """A ``[uid]`` citation extracted from a grounded answer."""

    uid: str = Field(min_length=1)
    raw: str | None = None


class VerificationFailure(_Model):
    """One hard verification failure (deterministic, no LLM)."""

    code: VerificationFailureCode
    message: str
    detail: str | None = None


class VerificationReport(_Model):
    """Result of the deterministic verifier/critic post-generation gate."""

    passed: bool = True
    hard_failures: list[VerificationFailure] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    checks: dict[str, bool] = Field(default_factory=dict)


class Answer(_Model):
    """Grounded answer with citations, verification report and usage counters.

    ``trace`` carries optional execution details (retrieval seed, tool calls,
    verification/repair stages) surfaced by ``--show-trace``. ``stm_delta``
    summarizes the Short-Term Memory updates applied after the turn.
    ``pre_repair_answer`` is set only when initial verification triggered a
    repair attempt and holds the exact draft that preceded repair; the final
    ``answer``, citations, verification and STM remain authoritative.
    """

    question: str
    answer: str
    pre_repair_answer: str | None = None
    citations: list[Citation] = Field(default_factory=list)
    blocks: list[ContextBlock] = Field(default_factory=list)
    verification: VerificationReport = Field(default_factory=VerificationReport)
    llm_calls: int = Field(default=0, ge=0)
    warnings: list[str] = Field(default_factory=list)
    session_id: str | None = None
    trace: dict[str, Any] = Field(default_factory=dict)
    stm_delta: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Short-Term Memory (STM)
# ---------------------------------------------------------------------------


class SlotHistoryEntry(_Model):
    """A superseded value retained for audit/history."""

    value: str | None = None
    source_turn: int | None = None
    evidence_quote: str | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    updated_at: datetime = Field(default_factory=utcnow)
    superseded_at: datetime = Field(default_factory=utcnow)


class ProfileSlot(_Model):
    """A taxpayer profile slot value with provenance and override history."""

    value: str
    source_turn: int | None = None
    evidence_quote: str | None = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    updated_at: datetime = Field(default_factory=utcnow)
    superseded: list[SlotHistoryEntry] = Field(default_factory=list)


class TaxpayerProfile(_Model):
    """Session-scoped taxpayer profile slots."""

    assessee_type: ProfileSlot | None = None
    tax_regime: ProfileSlot | None = None
    assessment_year: ProfileSlot | None = None
    residential_status: ProfileSlot | None = None
    extras: dict[str, ProfileSlot] = Field(default_factory=dict)


class ActiveMapping(_Model):
    """Working-memory mapping context for the current conversation."""

    new_uid: str = Field(min_length=1)
    old_uids: list[str] = Field(default_factory=list)
    mapping_type: MappingType | None = None


class ActiveLegalContext(_Model):
    """Working memory: recently discussed/retrieved legal units."""

    active_uids: list[str] = Field(default_factory=list)
    active_section: str | None = None
    active_mapping: ActiveMapping | None = None
    last_provisos: list[str] = Field(default_factory=list)
    recent_topic: str | None = None
    updated_at: datetime = Field(default_factory=utcnow)


class ConversationTurn(_Model):
    """One verbatim conversation turn in the STM buffer."""

    turn_index: int = Field(default=0, ge=0)
    role: Literal["user", "assistant", "system"]
    content: str
    created_at: datetime = Field(default_factory=utcnow)
    cited_uids: list[str] = Field(default_factory=list)


class SessionState(_Model):
    """Full persisted state of one Serving session."""

    session_id: str = Field(min_length=1)
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    expires_at: datetime | None = None
    profile: TaxpayerProfile = Field(default_factory=TaxpayerProfile)
    active_context: ActiveLegalContext = Field(default_factory=ActiveLegalContext)
    turns: list[ConversationTurn] = Field(default_factory=list)
    rolling_summary: str | None = None
    summary_through_turn: int | None = None
    token_estimate: int = Field(default=0, ge=0)
    metadata: dict[str, Any] = Field(default_factory=dict)

    def is_expired(self, now: datetime | None = None) -> bool:
        """Return True when the session has an expiry at or before ``now``."""
        if self.expires_at is None:
            return False
        reference = now if now is not None else utcnow()
        return self.expires_at <= reference


# ---------------------------------------------------------------------------
# Document registry / learning ledger / LLM cache
# ---------------------------------------------------------------------------


class DocumentRecord(_Model):
    """Registry entry for one ingested offline bundle document."""

    doc_id: str = Field(min_length=1)
    sha256: str = Field(pattern=_SHA256_PATTERN)
    filename: str = ""
    statute_code: str = Field(min_length=1)
    effective_date: date | None = None
    source_path: str = ""
    source_format: SourceFormat = "docling_json_raw"
    metadata: dict[str, Any] = Field(default_factory=dict)
    learn_run_id: str | None = None
    ingested_at: datetime = Field(default_factory=utcnow)


class InfoPackRecord(_Model):
    """Registry entry for one learned mandatory/developmental information pack."""

    pack_id: str = Field(min_length=1)
    track: PackTrack
    title: str = Field(min_length=1)
    revision: str | None = None
    issuer: str | None = None
    summary: str | None = None
    fingerprint: str = Field(pattern=_SHA256_PATTERN)
    manifest_sha256: str = Field(pattern=_SHA256_PATTERN)
    statute_codes: list[str] = Field(default_factory=list)
    documents: list[dict[str, Any]] = Field(default_factory=list)
    unit_count: int = Field(default=0, ge=0)
    fact_count: int = Field(default=0, ge=0)
    anchor_count: int = Field(default=0, ge=0)
    chunk_uids: list[str] = Field(default_factory=list)
    node_uids: list[str] = Field(default_factory=list)
    learn_run_id: str | None = None
    learned_at: datetime = Field(default_factory=utcnow)
    metadata: dict[str, Any] = Field(default_factory=dict)


class TokenUsage(_Model):
    """LLM token/call usage counters for a learning run."""

    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    cached_tokens: int = Field(default=0, ge=0)
    llm_calls: int = Field(default=0, ge=0)


class LearningRun(_Model):
    """One learning run for a document (ledger header)."""

    run_id: str = Field(min_length=1)
    doc_id: str = Field(min_length=1)
    mode: LearnMode = "auto"
    model: str | None = None
    prompt_version: str | None = None
    status: LearningRunStatus = "running"
    counts: dict[str, int] = Field(default_factory=dict)
    token_usage: TokenUsage = Field(default_factory=TokenUsage)
    estimated_cost_usd: float = Field(default=0.0, ge=0.0)
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: datetime | None = None
    error: str | None = None


class LearningItem(_Model):
    """Audit record for one accepted/rejected/review proposal or fact."""

    run_id: str = Field(min_length=1)
    stage: str = Field(min_length=1)
    item_id: str = Field(min_length=1)
    status: LearningItemStatus
    reason: str | None = None
    evidence: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utcnow)


class ReviewItem(_Model):
    """Item queued for human review (low confidence / rejected gate)."""

    id: int | None = None
    run_id: str = Field(min_length=1)
    doc_id: str = ""
    stage: str = Field(min_length=1)
    item_id: str = Field(min_length=1)
    payload: dict[str, Any] = Field(default_factory=dict)
    reason: str | None = None
    status: ReviewStatus = "pending"
    created_at: datetime = Field(default_factory=utcnow)
    resolved_at: datetime | None = None
    resolution: str | None = None


class LLMCacheEntry(_Model):
    """Cached LLM response keyed by SHA-256(model + prompt_version + request)."""

    cache_key: str = Field(min_length=1)
    model: str = Field(min_length=1)
    prompt_version: str = Field(min_length=1)
    response: Any
    created_at: datetime = Field(default_factory=utcnow)
