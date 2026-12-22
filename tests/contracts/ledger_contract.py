"""Backend-agnostic LearningLedger contract tests (every adapter must pass this suite)."""

from __future__ import annotations

from datetime import timedelta

import pytest

from virtual_ca.models import LearningItem, LearningRun, ReviewItem, TokenUsage, utcnow
from virtual_ca.storage.protocols import LearningLedger


def _run(run_id: str, doc_id: str = "doc-1") -> LearningRun:
    return LearningRun(
        run_id=run_id,
        doc_id=doc_id,
        mode="auto",
        model="local-llm",
        prompt_version="v3.1",
        status="running",
        counts={"sections": 2, "tables": 3},
        token_usage=TokenUsage(prompt_tokens=100, completion_tokens=50),
        estimated_cost_usd=0.001,
    )


def _item(run_id: str, item_id: str, status: str = "accepted") -> LearningItem:
    return LearningItem(
        run_id=run_id,
        stage="enrich",
        item_id=item_id,
        status=status,
        reason="reason" if status == "rejected" else None,
        evidence="quote",
        payload={"uid": item_id},
    )


class LearningLedgerContract:
    """Subclasses must provide :meth:`make_store` returning a fresh store."""

    def make_store(self) -> LearningLedger:
        raise NotImplementedError

    def test_run_lifecycle(self) -> None:
        store = self.make_store()
        run = _run("run-1")
        assert store.create_run(run).run_id == "run-1"
        loaded = store.get_run("run-1")
        assert loaded is not None
        assert loaded.status == "running"
        assert loaded.counts == {"sections": 2, "tables": 3}
        assert loaded.token_usage.prompt_tokens == 100

        finished_at = utcnow() + timedelta(minutes=5)
        finished = store.finish_run(
            "run-1",
            status="completed",
            counts={"sections": 5, "tables": 6},
            token_usage=TokenUsage(prompt_tokens=200, completion_tokens=80, llm_calls=3),
            estimated_cost_usd=0.002,
            finished_at=finished_at,
        )
        assert finished.status == "completed"
        assert finished.counts == {"sections": 5, "tables": 6}
        assert finished.token_usage.llm_calls == 3
        assert finished.finished_at == finished_at
        reloaded = store.get_run("run-1")
        assert reloaded is not None
        assert reloaded.status == "completed"
        assert reloaded.finished_at == finished_at

    def test_finish_run_error_state(self) -> None:
        store = self.make_store()
        store.create_run(_run("run-1"))
        finished = store.finish_run("run-1", status="failed", error="boom")
        assert finished.status == "failed"
        assert finished.error == "boom"
        assert store.get_run("run-1") is not None
        assert store.get_run("run-1").error == "boom"  # type: ignore[union-attr]

    def test_unknown_run_raises(self) -> None:
        store = self.make_store()
        with pytest.raises(KeyError):
            store.finish_run("ghost", status="completed")
        assert store.get_run("ghost") is None

    def test_duplicate_run_raises(self) -> None:
        store = self.make_store()
        store.create_run(_run("run-1"))
        with pytest.raises(ValueError, match="already exists"):
            store.create_run(_run("run-1"))

    def test_list_runs_filter_and_limit(self) -> None:
        store = self.make_store()
        store.create_run(_run("run-1", doc_id="doc-a"))
        store.create_run(_run("run-2", doc_id="doc-a"))
        store.create_run(_run("run-3", doc_id="doc-b"))
        assert [run.run_id for run in store.list_runs()] == ["run-1", "run-2", "run-3"]
        assert [run.run_id for run in store.list_runs(doc_id="doc-a")] == ["run-1", "run-2"]
        assert [run.run_id for run in store.list_runs(limit=2)] == ["run-1", "run-2"]

    def test_items_roundtrip_and_filters(self) -> None:
        store = self.make_store()
        store.create_run(_run("run-1"))
        store.record_item(_item("run-1", "i1", status="accepted"))
        store.record_item(_item("run-1", "i2", status="rejected"))
        store.record_item(_item("run-1", "i3", status="review"))
        items = store.list_items()
        assert [item.item_id for item in items] == ["i1", "i2", "i3"]
        rejected = store.list_items(status="rejected")
        assert [item.item_id for item in rejected] == ["i2"]
        assert rejected[0].reason == "reason"
        assert store.list_items(run_id="ghost") == []

    def test_review_queue_lifecycle(self) -> None:
        store = self.make_store()
        store.create_run(_run("run-1"))
        queued = store.add_review_item(
            ReviewItem(
                run_id="run-1",
                doc_id="doc-1",
                stage="enrich",
                item_id="i1",
                payload={"uid": "X"},
                reason="low confidence",
            )
        )
        assert queued.id is not None
        assert store.get_review_item(queued.id) is not None
        pending = store.list_review_items(status="pending")
        assert [item.item_id for item in pending] == ["i1"]

        resolved = store.resolve_review_item(queued.id, resolution="accepted manually")
        assert resolved.status == "resolved"
        assert resolved.resolution == "accepted manually"
        assert resolved.resolved_at is not None
        assert store.list_review_items(status="pending") == []
        assert [item.id for item in store.list_review_items(status="resolved")] == [queued.id]

    def test_review_resolution_validation(self) -> None:
        store = self.make_store()
        store.create_run(_run("run-1"))
        queued = store.add_review_item(ReviewItem(run_id="run-1", stage="enrich", item_id="i1"))
        with pytest.raises(KeyError):
            store.resolve_review_item(999, resolution="x")
        with pytest.raises(ValueError, match="resolution status"):
            store.resolve_review_item(queued.id, resolution="x", status="pending")
        dismissed = store.resolve_review_item(queued.id, resolution="ignored", status="dismissed")
        assert dismissed.status == "dismissed"
        assert store.get_review_item(999) is None
