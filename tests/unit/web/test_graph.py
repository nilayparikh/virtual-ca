"""Read-only Graph Explorer web page, assets and bounded API endpoints."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.unit.serving.helpers import (
    build_serving_kb,
    make_lexical_embeddings,
    make_settings,
)
from virtual_ca.app import VirtualCA
from virtual_ca.web import server as server_module
from virtual_ca.web.server import create_app


@pytest.fixture(scope="module")
def graph_kb(tmp_path_factory: pytest.TempPathFactory) -> Any:
    tmp_path = tmp_path_factory.mktemp("web_graph")
    storage, settings, _doc = asyncio.run(build_serving_kb(tmp_path, name="graphwebkb"))
    yield storage, settings
    storage.close()


def _make_app(
    graph_kb: Any,
    *,
    settings: Any = None,
) -> tuple[FastAPI, VirtualCA]:
    storage, base_settings = graph_kb
    effective = settings if settings is not None else base_settings
    virtual_ca = VirtualCA(
        effective,
        storage=storage,
        embeddings=make_lexical_embeddings(effective),
    )
    app = create_app(virtual_ca, heartbeat_seconds=0.0, max_body_bytes=64 * 1024)
    return app, virtual_ca


def _assert_security_headers(response: Any) -> None:
    csp = response.headers["content-security-policy"]
    assert "default-src 'self'" in csp
    assert "script-src 'self'" in csp
    assert "style-src 'self'" in csp
    assert "unsafe-inline" not in csp
    assert "unsafe-eval" not in csp
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"


def test_graph_page_and_assets(graph_kb: Any) -> None:
    app, _virtual_ca = _make_app(graph_kb)
    with TestClient(app) as client:
        page = client.get("/graph")
        assert page.status_code == 200
        assert page.headers["content-type"].startswith("text/html")
        assert page.headers["cache-control"] == "no-cache"
        _assert_security_headers(page)
        html = page.text
        assert 'id="graph-canvas"' in html
        assert 'id="graph-search-input"' in html
        assert 'id="graph-detail-body"' in html
        assert 'href="/"' in html
        assert re.search(r'<script[^>]*\bsrc="/static/graph\.js\?v=[^"]+"', html)
        assert re.search(r'<link[^>]*\bhref="/static/graph\.css\?v=[^"]+"', html)
        assert re.search(r'<link[^>]*\bhref="/static/styles\.css\?v=[^"]+"', html)
        assert not re.search(r"<script(?![^>]*\bsrc=)", html)
        assert not re.search(r"\son[a-z]+\s*=", html)
        assert not re.search(r"\sstyle\s*=", html)
        assert "cdn" not in html.lower()

        script = client.get("/static/graph.js")
        assert script.status_code == 200
        assert "javascript" in script.headers["content-type"]
        assert script.headers["cache-control"] == "no-cache"
        _assert_security_headers(script)
        for marker in (
            "loadNeighborhood",
            "renderDetail",
            "hitTestNode",
            "requestAnimationFrame",
            "fetchJSON",
            "graph/neighborhood",
            "graph/search",
            "graph/chunk",
            "graph/overview",
        ):
            assert marker in script.text, marker
        for unsafe in (
            "innerHTML",
            "outerHTML",
            "insertAdjacentHTML",
            "document.write",
            "eval(",
            "new Function",
        ):
            assert unsafe not in script.text, unsafe
        assert not re.search(r"\.style\.", script.text)
        assert "cdn" not in script.text.lower()

        styles = client.get("/static/graph.css")
        assert styles.status_code == 200
        assert styles.headers["content-type"].startswith("text/css")
        assert styles.headers["cache-control"] == "no-cache"
        _assert_security_headers(styles)
        assert ".graph-workspace" in styles.text
        assert '.graph-swatch[data-label="Section"]' in styles.text

        index = client.get("/")
        assert index.status_code == 200
        assert 'href="/graph"' in index.text
        assert "Graph" in index.text


def test_missing_graph_page_returns_500(
    graph_kb: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, _virtual_ca = _make_app(graph_kb)
    monkeypatch.setattr(server_module, "STATIC_DIR", tmp_path)
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/graph")
    assert response.status_code == 500
    assert response.json() == {"detail": "graph UI assets are missing"}
    _assert_security_headers(response)


def test_graph_overview_and_search(graph_kb: Any) -> None:
    storage, _base_settings = graph_kb
    secret_settings = make_settings(llm_api_key="super-secret-token")
    app, virtual_ca = _make_app(graph_kb, settings=secret_settings)
    before = virtual_ca.stats()
    with TestClient(app) as client:
        overview = client.get("/api/graph/overview")
        assert overview.status_code == 200
        assert overview.headers["cache-control"] == "no-store"
        _assert_security_headers(overview)
        data = overview.json()
        graph_stats = storage.graph.stats()
        assert data["nodes"] == graph_stats["nodes"]
        assert data["edges"] == graph_stats["edges"]
        assert data["node_labels"]["Section"] >= 5
        assert data["node_labels"]["Statute"] >= 1
        assert data["edge_types"]["MAPS_FROM"] >= 1
        assert data["edge_types"]["CONTAINS"] >= 1
        assert data["documents"] == [
            {
                "doc_id": "doc-serving",
                "statute_code": "ITA_2025",
                "filename": "doc-serving.json",
                "effective_date": "2026-04-01",
            }
        ]
        for key in (
            "default_search_limit",
            "max_search_limit",
            "default_neighborhood_nodes",
            "max_neighborhood_nodes",
            "max_neighborhood_edges",
            "chunk_blocks",
            "chunk_content_chars",
            "property_string_chars",
        ):
            assert isinstance(data["limits"][key], int)
        serialized = overview.text
        assert "super-secret-token" not in serialized
        assert "source_path" not in serialized
        assert "sha256" not in serialized

        exact = client.get("/api/graph/search", params={"q": "ITA_2025:SEC:15"})
        assert exact.status_code == 200
        assert exact.headers["cache-control"] == "no-store"
        _assert_security_headers(exact)
        payload = exact.json()
        assert payload["query"] == "ITA_2025:SEC:15"
        assert payload["total"] == 1
        assert payload["truncated"] is False
        assert payload["results"][0]["uid"] == "ITA_2025:SEC:15"
        assert payload["results"][0]["label"] == "Section"
        assert payload["results"][0]["statute_code"] == "ITA_2025"
        assert payload["results"][0]["title"] == "Deductions."
        assert "source_path" not in payload["results"][0]["properties"]

        filtered = client.get(
            "/api/graph/search", params={"q": "15", "label": "Section", "limit": 1}
        )
        assert filtered.status_code == 200
        filtered_payload = filtered.json()
        assert filtered_payload["label"] == "Section"
        assert len(filtered_payload["results"]) == 1
        assert all(item["label"] == "Section" for item in filtered_payload["results"])
        assert filtered_payload["truncated"] == (filtered_payload["total"] > 1)

        bad_label = client.get("/api/graph/search", params={"label": "Bogus"})
        assert bad_label.status_code == 400
        assert "unknown node label" in bad_label.json()["detail"]
        too_long_query = client.get("/api/graph/search", params={"q": "x" * 201})
        assert too_long_query.status_code == 422
        bad_limit = client.get("/api/graph/search", params={"limit": 0})
        assert bad_limit.status_code == 422
        too_large_limit = client.get("/api/graph/search", params={"limit": 51})
        assert too_large_limit.status_code == 422
    assert virtual_ca.stats() == before


def test_graph_neighborhood_and_chunk(graph_kb: Any) -> None:
    storage, _base_settings = graph_kb
    secret_settings = make_settings(llm_api_key="super-secret-token")
    app, virtual_ca = _make_app(graph_kb, settings=secret_settings)
    before = virtual_ca.stats()
    with TestClient(app) as client:
        response = client.get(
            "/api/graph/neighborhood",
            params={"uid": "ITA_2025:SEC:15", "hops": 1},
        )
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        _assert_security_headers(response)
        payload = response.json()
        assert payload["uid"] == "ITA_2025:SEC:15"
        assert payload["hops"] == 1
        assert payload["direction"] == "both"
        assert payload["nodes"][0]["uid"] == "ITA_2025:SEC:15"
        node_uids = {node["uid"] for node in payload["nodes"]}
        assert "ITA_1961:SEC:15" in node_uids  # mapping target stub
        assert len(payload["edges"]) >= 1
        assert all(
            edge["source_uid"] in node_uids and edge["target_uid"] in node_uids
            for edge in payload["edges"]
        )
        by_uid = {node["uid"]: node for node in payload["nodes"]}
        assert by_uid["ITA_2025:SEC:15"]["title"] == "Deductions."
        old_stub = by_uid["ITA_1961:SEC:15"]
        assert old_stub["stub"] is True
        assert old_stub["has_full_text"] is False
        mapping_edges = [edge for edge in payload["edges"] if edge["edge_type"] == "MAPS_FROM"]
        assert mapping_edges
        assert mapping_edges[0]["mapping_type"] in {
            "direct",
            "split",
            "merged",
            "new",
            "omitted",
        }
        assert "super-secret-token" not in response.text
        assert "source_path" not in response.text

        # Edge-type filter and node-label filter.
        mapped = client.get(
            "/api/graph/neighborhood",
            params={"uid": "ITA_2025:SEC:15", "edge_types": "MAPS_FROM"},
        )
        assert mapped.status_code == 200
        mapped_payload = mapped.json()
        assert {edge["edge_type"] for edge in mapped_payload["edges"]} == {"MAPS_FROM"}
        assert {node["uid"] for node in mapped_payload["nodes"]} == {
            "ITA_1961:SEC:15",
            "ITA_2025:SEC:15",
        }

        concepts = client.get(
            "/api/graph/neighborhood",
            params={"uid": "ITA_2025:SEC:10", "labels": "Concept"},
        )
        assert concepts.status_code == 200
        concept_payload = concepts.json()
        assert concept_payload["nodes"][0]["uid"] == "ITA_2025:SEC:10"
        assert {node["label"] for node in concept_payload["nodes"]} == {"Section", "Concept"}
        assert {node["uid"] for node in concept_payload["nodes"]} == {
            "CONCEPT:exempt-income",
            "ITA_2025:SEC:10",
        }
        assert {edge["edge_type"] for edge in concept_payload["edges"]} == {"TAGGED_WITH"}

        # Tiny limit truncates coherently.
        limited = client.get(
            "/api/graph/neighborhood",
            params={"uid": "ITA_2025:SEC:15", "limit": 1},
        )
        assert limited.status_code == 200
        limited_payload = limited.json()
        assert limited_payload["truncated"] is True
        assert len(limited_payload["nodes"]) == 1
        assert limited_payload["edges"] == []

        assert (
            client.get("/api/graph/neighborhood", params={"uid": "no-such-node"}).status_code == 404
        )
        assert (
            client.get(
                "/api/graph/neighborhood", params={"uid": "ITA_2025:SEC:15", "hops": 3}
            ).status_code
            == 422
        )
        assert (
            client.get(
                "/api/graph/neighborhood",
                params={"uid": "ITA_2025:SEC:15", "direction": "sideways"},
            ).status_code
            == 422
        )
        assert (
            client.get(
                "/api/graph/neighborhood",
                params={"uid": "ITA_2025:SEC:15", "edge_types": "NOPE"},
            ).status_code
            == 400
        )
        assert (
            client.get(
                "/api/graph/neighborhood",
                params={"uid": "ITA_2025:SEC:15", "labels": "Nope"},
            ).status_code
            == 400
        )
        assert (
            client.get(
                "/api/graph/neighborhood", params={"uid": "ITA_2025:SEC:15", "limit": 251}
            ).status_code
            == 422
        )

        chunk = client.get("/api/graph/chunk", params={"uid": "ITA_2025:SEC:15"})
        assert chunk.status_code == 200
        assert chunk.headers["cache-control"] == "no-store"
        _assert_security_headers(chunk)
        chunk_payload = chunk.json()
        assert chunk_payload["uid"] == "ITA_2025:SEC:15"
        assert chunk_payload["blocks"]
        assert chunk_payload["total_blocks"] == len(chunk_payload["blocks"])
        assert chunk_payload["blocks_truncated"] is False
        requested = [
            block for block in chunk_payload["blocks"] if block["uid"] == "ITA_2025:SEC:15"
        ]
        assert requested
        assert requested[0]["entity_type"] == "section"
        assert requested[0]["title"] == "Deductions."
        assert "super-secret-token" not in chunk.text
        assert "source_path" not in chunk.text

        missing_chunk = client.get("/api/graph/chunk", params={"uid": "no-such-chunk"})
        assert missing_chunk.status_code == 404
        blank_chunk = client.get("/api/graph/chunk", params={"uid": "   "})
        assert blank_chunk.status_code == 400
        assert client.get("/api/graph/chunk", params={"uid": ""}).status_code == 422
    assert virtual_ca.stats() == before
    assert storage.graph.stats()["nodes"] >= 1
