"""Golden evaluation runner and metrics report.

Runs offline (no network) against the synthetic evaluation KB:
1. Retrieval gate — Hit@8, MRR, mapping-pair recall, query latency.
2. Scripted multi-turn dialogues — citation resolution, unsupported claim rate,
   mapping-flag completeness, stub disclosure, STM slot accuracy, follow-up
   resolution, repair count, hot-path LLM call budget.
3. Table-classification heuristic accuracy on labeled tables.
4. Learning Agent scripted job — token/cost/latency, proposal safety,
   accepted/rejected/review ledger counts.

Usage::

    python -m tests.eval.runner [--reference] [--json] [--report PATH]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tests.eval.corpus import build_eval_kb, make_eval_agent
from tests.eval.dialogue import DialogueMetrics, evaluate_scripts, load_scripts
from tests.eval.golden import EvalMetrics, evaluate_queries, load_golden_cases
from tests.eval.learning import (
    LearningMetrics,
    TableClassificationMetrics,
    evaluate_learning,
    evaluate_table_classification,
)
from tests.eval.reference import (
    GOV_ACT_BUNDLE,
    GOV_RULES_BUNDLE,
    REFERENCE_BUNDLE,
    build_gov_kb,
    build_reference_kb,
    evaluate_reference,
    load_gov_cases,
)


@dataclass
class EvaluationReport:
    generated_at: str
    retrieval: dict[str, Any]
    dialogue: dict[str, Any]
    table_classification: dict[str, Any]
    learning: dict[str, Any]
    gates: dict[str, bool]
    metadata: dict[str, Any]
    reference_retrieval: dict[str, Any] | None = None
    gov_retrieval: dict[str, Any] | None = None

    @property
    def overall_passed(self) -> bool:
        return all(self.gates.values())

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "generated_at": self.generated_at,
            "overall_passed": self.overall_passed,
            "gates": self.gates,
            "metadata": self.metadata,
            "retrieval": self.retrieval,
            "dialogue": self.dialogue,
            "table_classification": self.table_classification,
            "learning": self.learning,
        }
        if self.reference_retrieval is not None:
            payload["reference_retrieval"] = self.reference_retrieval
        if self.gov_retrieval is not None:
            payload["gov_retrieval"] = self.gov_retrieval
        return payload


def _gates(
    retrieval: EvalMetrics,
    dialogue: DialogueMetrics,
    tables: TableClassificationMetrics,
    learning: LearningMetrics,
    reference: EvalMetrics | None = None,
    gov: EvalMetrics | None = None,
) -> dict[str, bool]:
    gates = {
        "retrieval_hit_at_8": retrieval.hit_at_k >= 0.90,
        "retrieval_mapping_pair_recall": retrieval.mapping_pair_recall >= 0.90,
        "query_p50_under_1s": retrieval.query_p50_ms < 1000.0,
        "verification_pass_rate": dialogue.verification_pass_rate >= 1.0,
        "citation_resolution_rate": dialogue.citation_resolution_rate >= 1.0,
        "unsupported_claim_rate": dialogue.unsupported_claim_rate == 0.0,
        "mapping_flag_completeness": dialogue.mapping_flag_completeness >= 1.0,
        "stub_disclosure_accuracy": dialogue.stub_disclosure_accuracy >= 1.0,
        "stm_slot_accuracy": dialogue.stm_slot_accuracy >= 0.95,
        "follow_up_resolution": dialogue.follow_up_resolution_accuracy >= 0.95,
        "hot_path_call_budget": dialogue.hot_path_within_budget_rate >= 1.0,
        "table_classification_accuracy": tables.accuracy >= 0.90,
        "learning_proposal_safety": learning.proposal_safety_rate >= 1.0,
        "learning_no_rejects": learning.status == "completed" and learning.rejected_items == 0,
    }
    if reference is not None:
        gates["reference_hit_at_8"] = reference.hit_at_k >= 0.90
        gates["reference_mapping_pair_recall"] = reference.mapping_pair_recall >= 0.90
    if gov is not None:
        gates["gov_rule_form_schedule_hit_at_8"] = gov.hit_at_k >= 0.90
    return gates


async def run_evaluation(
    work_dir: Path | None = None,
    *,
    include_reference: bool = False,
) -> EvaluationReport:
    """Run the full offline golden evaluation and return the metrics report."""
    if work_dir is not None:
        target = Path(work_dir)
        await asyncio.to_thread(target.mkdir, parents=True, exist_ok=True)
        return await _run_in_dir(target, include_reference=include_reference)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp_dir:
        return await _run_in_dir(Path(temp_dir), include_reference=include_reference)


async def _run_in_dir(root: Path, *, include_reference: bool = False) -> EvaluationReport:
    storage, settings = await build_eval_kb(root / "kb")
    try:
        cases = load_golden_cases()
        retrieval_agent = make_eval_agent(storage, settings)
        try:
            retrieval = await evaluate_queries(retrieval_agent, cases, top_k=8)
        finally:
            await retrieval_agent.close()
        scripts = load_scripts()
        dialogue = await evaluate_scripts(storage, settings, scripts)
        table_metrics = evaluate_table_classification()
        learning = await evaluate_learning(root / "learning", table_accuracy=table_metrics.accuracy)
    finally:
        storage.close()

    reference_metrics: EvalMetrics | None = None
    if include_reference and REFERENCE_BUNDLE.is_file():
        ref_storage, ref_settings = await build_reference_kb(root)
        try:
            reference_metrics = await evaluate_reference(ref_storage, ref_settings)
        finally:
            ref_storage.close()

    gov_metrics: EvalMetrics | None = None
    if include_reference and GOV_ACT_BUNDLE.is_file() and GOV_RULES_BUNDLE.is_file():
        gov_storage, gov_settings = await build_gov_kb(root)
        try:
            gov_metrics = await evaluate_reference(
                gov_storage, gov_settings, cases=load_gov_cases()
            )
        finally:
            gov_storage.close()

    gates = _gates(retrieval, dialogue, table_metrics, learning, reference_metrics, gov_metrics)
    metadata = {
        "golden_queries": len(cases),
        "dialogue_scripts": len(scripts),
        "dialogue_turns": dialogue.turns,
        "evaluation": "offline synthetic corpus (deterministic lexical embeddings + scripted LLM)",
        "reference_bundle_evaluated": reference_metrics is not None,
        "gov_bundles_evaluated": gov_metrics is not None,
    }
    return EvaluationReport(
        generated_at=datetime.now(timezone.utc).isoformat(),
        retrieval=retrieval.to_dict(),
        dialogue=dialogue.to_dict(),
        table_classification=table_metrics.to_dict(),
        learning=learning.to_dict(),
        gates=gates,
        metadata=metadata,
        reference_retrieval=reference_metrics.to_dict() if reference_metrics is not None else None,
        gov_retrieval=gov_metrics.to_dict() if gov_metrics is not None else None,
    )


def format_report(report: EvaluationReport) -> str:
    """Format a concise human-readable metrics summary."""
    retrieval = report.retrieval
    dialogue = report.dialogue
    tables = report.table_classification
    learning = report.learning
    lines = [
        "Virtual CA — Golden Evaluation Report",
        f"overall: {'PASS' if report.overall_passed else 'FAIL'}",
        "",
        "Retrieval:",
        f"  Hit@8: {retrieval['hit_at_k']:.3f} ({retrieval['hits']}/{retrieval['total']})",
        f"  MRR: {retrieval['mrr']:.3f}",
        f"  mapping-pair recall: {retrieval['mapping_pair_recall']:.3f} "
        f"({retrieval['mapping_pairs_found']}/{retrieval['mapping_pairs_total']})",
        f"  query latency p50/p95: {retrieval['query_p50_ms']:.1f} / "
        f"{retrieval['query_p95_ms']:.1f} ms",
        "",
        "Scripted multi-turn dialogues:",
        f"  turns: {dialogue['turns']} across {dialogue['scripts']} scripts",
        f"  verification pass rate: {dialogue['verification_pass_rate']:.3f}",
        f"  citation resolution: {dialogue['citation_resolution_rate']:.3f} "
        f"({dialogue['citations_resolved']}/{dialogue['citations_total']})",
        f"  unsupported claim rate: {dialogue['unsupported_claim_rate']:.3f}",
        f"  mapping flag completeness: {dialogue['mapping_flag_completeness']:.3f} "
        f"({dialogue['mapping_flag_cases']} cases)",
        f"  stub disclosure accuracy: {dialogue['stub_disclosure_accuracy']:.3f} "
        f"({dialogue['stub_disclosure_cases']} cases)",
        f"  STM slot accuracy: {dialogue['stm_slot_accuracy']:.3f} "
        f"({dialogue['stm_slots_correct']}/{dialogue['stm_slot_checks']})",
        f"  follow-up resolution: {dialogue['follow_up_resolution_accuracy']:.3f} "
        f"({dialogue['follow_ups_resolved']}/{dialogue['follow_up_cases']})",
        f"  hot path within budget: {dialogue['hot_path_within_budget_rate']:.3f} "
        f"(max {dialogue['max_hot_path_llm_calls']} calls, repairs {dialogue['total_repairs']})",
        "",
        "Table classification (deterministic heuristic):",
        f"  accuracy: {tables['accuracy']:.3f} ({tables['correct']}/{tables['total']})",
        "",
        "Learning Agent (scripted offline run):",
        f"  status: {learning['status']} (sections {learning['sections']}, chunks {learning['chunks']})",
        f"  llm calls: {learning['llm_calls']} (cache hits {learning['cache_hits']}), "
        f"tokens {learning['prompt_tokens']} prompt / {learning['completion_tokens']} completion",
        f"  estimated cost: ${learning['estimated_cost_usd']:.6f}, latency: {learning['latency_ms']:.1f} ms",
        f"  accepted/rejected/review items: {learning['accepted_items']}/"
        f"{learning['rejected_items']}/{learning['review_items']}",
        f"  proposal safety rate: {learning['proposal_safety_rate']:.3f}",
    ]
    reference = report.reference_retrieval
    if reference is not None:
        lines.extend(
            [
                "",
                "Reference bundle retrieval (ITA_2025, deterministic learn):",
                f"  Hit@8: {reference['hit_at_k']:.3f} ({reference['hits']}/{reference['total']})",
                f"  MRR: {reference['mrr']:.3f}",
                f"  mapping-pair recall: {reference['mapping_pair_recall']:.3f} "
                f"({reference['mapping_pairs_found']}/{reference['mapping_pairs_total']})",
                f"  query latency p50/p95: {reference['query_p50_ms']:.1f} / "
                f"{reference['query_p95_ms']:.1f} ms",
            ]
        )
    gov = report.gov_retrieval
    if gov is not None:
        lines.extend(
            [
                "",
                "Gov act + rules retrieval (ITR_2026 rules/forms, ITA_2025 schedules):",
                f"  Hit@8: {gov['hit_at_k']:.3f} ({gov['hits']}/{gov['total']})",
                f"  MRR: {gov['mrr']:.3f}",
                f"  query latency p50/p95: {gov['query_p50_ms']:.1f} / "
                f"{gov['query_p95_ms']:.1f} ms",
            ]
        )
    lines.extend(["", "Gates:"])
    for name, passed in report.gates.items():
        lines.append(f"  [{'PASS' if passed else 'FAIL'}] {name}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Virtual CA golden evaluation")
    parser.add_argument("--json", action="store_true", help="print the JSON report")
    parser.add_argument("--report", type=Path, help="write the JSON report to this path")
    parser.add_argument(
        "--reference",
        action="store_true",
        help="also evaluate the reference bundle when present (slower)",
    )
    args = parser.parse_args(argv)
    report = asyncio.run(run_evaluation(include_reference=args.reference))
    payload = report.to_dict()
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(format_report(report))
    return 0 if report.overall_passed else 1


if __name__ == "__main__":
    sys.exit(main())
