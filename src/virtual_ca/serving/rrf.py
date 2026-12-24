"""Reciprocal Rank Fusion (RRF) and ranking-only applicability boosting.

Hard filters stay strictly deterministic (``statute_code``, ``entity_type``,
``doc_id`` via :class:`~virtual_ca.models.HardFilters`). LLM-derived
applicability (taxpayer category, regime, assessment year) is applied here as
a **ranking-only multiplicative boost** on the fused score — never as a filter — so
recall is preserved while matching provisions rank slightly higher.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from virtual_ca.models import Applicability, ChunkMetadata, TaxpayerProfile

CATEGORY_BOOST = 0.15
REGIME_BOOST = 0.10
ASSESSMENT_YEAR_BOOST = 0.05
UNSPECIFIED_CATEGORY_BOOST = 0.02

_CATEGORY_BY_ASSESSEE: dict[str, str] = {
    "Individual": "applies_individual",
    "HUF": "applies_huf",
    "Firm": "applies_firm",
    "LLP": "applies_llp",
    "Company": "applies_company",
    "Trust": "applies_trust",
    "AOP/BOI": "applies_aop_boi",
    "Non-resident": "applies_non_resident",
}


@dataclass
class FusedCandidate:
    """One fused retrieval candidate with component scores."""

    uid: str
    score: float
    rrf_score: float
    boost: float = 0.0
    ranks: dict[str, int] = field(default_factory=dict)


def rrf_fuse(
    rankings: Mapping[str, Sequence[str]] | Sequence[Sequence[str]],
    *,
    k: int = 60,
    weights: Mapping[str, float] | None = None,
) -> dict[str, float]:
    """Fuse ranked UID lists with Reciprocal Rank Fusion: ``sum(w / (k + rank))``.

    ``rank`` is 1-based. Duplicate UIDs within a single ranking only count at
    their first (best) position. Returns a dict of ``uid -> score`` sorted by
    descending score (ties by uid for determinism).
    """
    if k <= 0:
        raise ValueError("RRF k must be positive")
    if isinstance(rankings, Mapping):
        named: list[tuple[str, Sequence[str]]] = list(rankings.items())
    else:
        named = [(str(index), ranking) for index, ranking in enumerate(rankings)]
    scores: dict[str, float] = {}
    for name, ranking in named:
        weight = float(weights.get(name, 1.0)) if weights is not None else 1.0
        seen: set[str] = set()
        for uid in ranking:
            if uid in seen:
                continue
            seen.add(uid)
            rank = len(seen)
            scores[uid] = scores.get(uid, 0.0) + weight / (k + rank)
    return dict(sorted(scores.items(), key=lambda item: (-item[1], item[0])))


def _profile_value(slot: object) -> str | None:
    value = getattr(slot, "value", None)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def applicability_boost(
    metadata: ChunkMetadata | Applicability,
    profile: TaxpayerProfile | None,
) -> float:
    """Return the multiplicative soft boost factor (``0.0`` = no boost).

    Final score is ``rrf_score * (1 + boost)``. The function never returns a
    negative factor and never filters anything.
    """
    if profile is None:
        return 0.0
    if isinstance(metadata, ChunkMetadata):
        applicability = metadata.applicability
        category_flags = {
            "applies_individual": metadata.applies_individual,
            "applies_huf": metadata.applies_huf,
            "applies_firm": metadata.applies_firm,
            "applies_llp": metadata.applies_llp,
            "applies_company": metadata.applies_company,
            "applies_trust": metadata.applies_trust,
            "applies_aop_boi": metadata.applies_aop_boi,
            "applies_non_resident": metadata.applies_non_resident,
            "applies_unspecified": metadata.applies_unspecified,
            "applies_old_regime": metadata.applies_old_regime,
            "applies_new_regime": metadata.applies_new_regime,
            "applies_regime_both": metadata.applies_regime_both,
        }
    else:
        applicability = metadata
        category_flags = applicability.flags

    boost = 0.0
    assessee = _profile_value(profile.assessee_type)
    if assessee is not None:
        flag_name = _CATEGORY_BY_ASSESSEE.get(assessee)
        if flag_name is not None and category_flags.get(flag_name, False):
            boost += CATEGORY_BOOST
        elif category_flags.get("applies_unspecified", False):
            boost += UNSPECIFIED_CATEGORY_BOOST
    regime = _profile_value(profile.tax_regime)
    if regime in ("New", "Old"):
        flag = "applies_new_regime" if regime == "New" else "applies_old_regime"
        if category_flags.get(flag, False) or category_flags.get("applies_regime_both", False):
            boost += REGIME_BOOST
    assessment_year = _profile_value(profile.assessment_year)
    if (
        assessment_year is not None
        and applicability.assessment_year is not None
        and _normalize_year(assessment_year) == _normalize_year(applicability.assessment_year)
    ):
        boost += ASSESSMENT_YEAR_BOOST
    return boost


def _normalize_year(value: str) -> str:
    return " ".join(value.strip().upper().split())


def boosted_score(rrf_score: float, boost: float) -> float:
    """Apply a multiplicative soft boost to an RRF score."""
    return rrf_score * (1.0 + max(0.0, boost))


def soft_boost_candidates(
    candidates: Sequence[FusedCandidate],
    metadata_by_uid: Mapping[str, ChunkMetadata],
    profile: TaxpayerProfile | None,
) -> list[FusedCandidate]:
    """Apply ranking-only applicability boosts and re-sort candidates by total score.

    Candidates without metadata stay in the result unchanged (recall-safe).
    """
    boosted: list[FusedCandidate] = []
    for candidate in candidates:
        metadata = metadata_by_uid.get(candidate.uid)
        boost = applicability_boost(metadata, profile) if metadata is not None else 0.0
        updated = FusedCandidate(
            uid=candidate.uid,
            score=boosted_score(candidate.rrf_score, boost),
            rrf_score=candidate.rrf_score,
            boost=boost,
            ranks=dict(candidate.ranks),
        )
        boosted.append(updated)
    boosted.sort(key=lambda item: (-item.score, item.uid))
    return boosted
