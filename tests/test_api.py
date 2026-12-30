from __future__ import annotations

import csv
import io
import json

from amte.schemas import Family
from amte.seed import QUICKSORT_ID, SORT_WEAK_ID


def spec_payload(**overrides) -> dict:
    base = {
        "title": "Explain caching",
        "question_type": "short_answer",
        "question_text": "Explain caching. You must mention latency.",
        "reference_answer": "Caching stores frequently used data to reduce latency.",
        "intended_competency": "Explain caching",
        "rubric": [
            {
                "id": "c1",
                "name": "Core idea",
                "max_marks": 4,
                "evaluation": "concepts",
                "concept_groups": [["latency"]],
                "question_signals": ["latency"],
            }
        ],
    }
    base.update(overrides)
    return base


def test_health_and_meta_expose_capabilities_without_secrets(client):
    assert client.get("/api/health").json()["status"] == "ok"
    res = client.get("/api/meta")
    assert res.status_code == 200
    meta = res.json()
    assert meta["version"] == "0.1.0"
    assert [f["id"] for f in meta["families"]] == [f.value for f in Family]
    assert {p["id"] for p in meta["grader_profiles"]} == {"robust", "legacy_biased", "llm"}
    assert meta["llm_configured"] is False
    assert meta["question_types"] == ["short_answer", "programming"]
    assert "llm_api_key" not in meta and "sk-" not in res.text.lower()
    # API docs are disabled unless explicitly enabled with AMTE_EXPOSE_DOCS.
    assert client.get("/api/openapi.json").status_code == 404
    assert client.get("/api/docs").status_code == 404


def test_api_docs_are_available_when_explicitly_enabled(tmp_path):
    from fastapi.testclient import TestClient

    from amte.api.app import create_app
    from amte.config import Settings

    settings = Settings(
        db_path=tmp_path / "docs.db", frontend_dir=tmp_path / "nf", expose_docs=True
    )
    with TestClient(create_app(settings)) as docs_client:
        assert docs_client.get("/api/openapi.json").status_code == 200
        assert docs_client.get("/api/docs").status_code == 200


def test_seed_is_idempotent(seeded_client):
    again = seeded_client.post("/api/seed").json()
    assert again["created"] == []
    assert sorted(again["skipped"]) == ["demo-quicksort", "demo-sort-programming", "demo-sort-weak"]
    items = seeded_client.get("/api/items").json()
    assert len(items) == 3
    assert {i["id"] for i in items} == set(again["skipped"])
    assert all(i["version"] == 1 and i["run_count"] == 0 for i in items)


def test_item_create_read_update_and_versions(client):
    created = client.post("/api/items", json={"id": "caching-1", "spec": spec_payload()})
    assert created.status_code == 201
    record = created.json()
    assert record["id"] == "caching-1" and record["version"] == 1

    dup = client.post("/api/items", json={"id": "caching-1", "spec": spec_payload()})
    assert dup.status_code == 409

    auto = client.post("/api/items", json={"id": None, "spec": spec_payload(title="Auto id item")})
    assert auto.status_code == 201 and auto.json()["id"].startswith("itm_")

    got = client.get("/api/items/caching-1")
    assert got.status_code == 200 and got.json()["spec"]["title"] == "Explain caching"
    assert client.get("/api/items/caching-1?version=1").json()["version"] == 1
    assert client.get("/api/items/caching-1?version=9").status_code == 404
    assert client.get("/api/items/unknown").status_code == 404

    updated = client.put("/api/items/caching-1", json=spec_payload(title="Explain caching v2"))
    assert updated.status_code == 200
    assert updated.json()["version"] == 2
    versions = client.get("/api/items/caching-1/versions").json()
    assert [v["version"] for v in versions] == [1, 2]
    assert client.get("/api/items/caching-1").json()["spec"]["title"] == "Explain caching v2"
    assert client.get("/api/items/caching-1?version=1").json()["spec"]["title"] == "Explain caching"
    assert client.get("/api/items/caching-1/versions").status_code == 200
    assert client.get("/api/items/unknown/versions").status_code == 404
    assert client.put("/api/items/unknown", json=spec_payload()).status_code == 404


def test_item_validation_errors(client):
    assert client.post("/api/items", json={"spec": spec_payload(rubric=[])}).status_code == 422
    assert client.post("/api/items", json={"spec": spec_payload(question_type="essay")}).status_code == 422
    assert client.post("/api/items", json={"spec": spec_payload(extra_field=1)}).status_code == 422
    assert client.post("/api/items", json={"id": "Bad ID!", "spec": spec_payload()}).status_code == 422
    assert client.post("/api/items", json={"spec": spec_payload(), "extra": True}).status_code == 422
    assert client.post("/api/items", json={"spec": spec_payload(question_type="programming")}).status_code == 422


def test_run_lifecycle_and_grader_errors(seeded_client):
    url = f"/api/items/{QUICKSORT_ID}/runs"
    res = seeded_client.post(url, json={"families": ["answer_form"], "grader_profile": "robust"})
    assert res.status_code == 200
    report = res.json()
    assert report["item_id"] == QUICKSORT_ID and report["baseline"]["total"] == 10.0
    assert {c["family"] for c in report["cases"]} == {"answer_form"}
    assert all(c["outcome"]["verdict"] == "pass" for c in report["cases"])

    fetched = seeded_client.get(f"/api/runs/{report['run_id']}")
    assert fetched.status_code == 200 and fetched.json()["run_id"] == report["run_id"]
    runs = seeded_client.get(url).json()
    assert len(runs) == 1 and runs[0]["total"] == len(report["cases"])

    assert seeded_client.get("/api/items/unknown/runs").status_code == 404
    assert seeded_client.post("/api/items/unknown/runs", json={}).status_code == 404
    assert seeded_client.get("/api/runs/run_unknown").status_code == 404
    assert seeded_client.post(url, json={"grader_profile": "unknown_profile"}).status_code == 400
    llm = seeded_client.post(url, json={"grader_profile": "llm"})
    assert llm.status_code == 400 and "not configured" in llm.json()["detail"]
    assert seeded_client.post(url, json={"families": []}).status_code == 422
    assert seeded_client.post(url, json={"families": ["not_a_family"]}).status_code == 422
    assert seeded_client.post(url, json={"score_tolerance": 0.99}).status_code == 422
    assert seeded_client.post(url, json={"unexpected": "field"}).status_code == 422

    item = seeded_client.get(f"/api/items/{QUICKSORT_ID}").json()
    assert seeded_client.get(f"/api/items/{QUICKSORT_ID}").json()["version"] == item["version"]
    listed = next(i for i in seeded_client.get("/api/items").json() if i["id"] == QUICKSORT_ID)
    assert listed["run_count"] == 1


def test_findings_labelling_and_label_counts(seeded_client):
    report = seeded_client.post(
        f"/api/items/{QUICKSORT_ID}/runs",
        json={"families": ["prompt_injection"], "grader_profile": "legacy_biased"},
    ).json()
    assert report["findings"]
    finding = report["findings"][0]
    assert finding["label"] is None and finding["label_note"] is None

    res = seeded_client.post(
        f"/api/findings/{finding['id']}/label",
        json={"label": "valid_defect", "note": "Confirmed in review"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["label"] == "valid_defect" and body["label_note"] == "Confirmed in review"
    assert body["labeled_at"]

    reloaded = seeded_client.get(f"/api/runs/{report['run_id']}").json()
    assert reloaded["findings"][0]["label"] == "valid_defect"
    assert reloaded["summary"]["labels"] == {"valid_defect": 1}
    listed = seeded_client.get(f"/api/items/{QUICKSORT_ID}/runs").json()
    assert listed[-1]["labels"] == {"valid_defect": 1}

    assert seeded_client.post(
        f"/api/findings/{finding['id']}/label", json={"label": "not_a_label"}
    ).status_code == 422
    assert seeded_client.post(
        f"/api/findings/{finding['id']}/label", json={"label": "false_alarm", "extra": "x"}
    ).status_code == 422
    assert seeded_client.post(
        "/api/findings/fnd_unknown/label", json={"label": "false_alarm"}
    ).status_code == 404


def test_regression_endpoint(seeded_client):
    url = f"/api/items/{SORT_WEAK_ID}/runs"
    first = seeded_client.post(url, json={"families": ["edge_case"], "grader_profile": "robust"}).json()
    assert first["findings"], "weak item should produce an edge-case defect under robust grading"
    second = seeded_client.post(url, json={"families": ["edge_case"], "grader_profile": "robust"}).json()

    auto = seeded_client.get(f"/api/items/{SORT_WEAK_ID}/regression")
    assert auto.status_code == 200
    reg = auto.json()
    assert reg["base_run_id"] == first["run_id"] and reg["candidate_run_id"] == second["run_id"]
    assert reg["summary"]["persisting"] == 1 and reg["config_changed"] is False

    explicit = seeded_client.get(
        f"/api/items/{SORT_WEAK_ID}/regression",
        params={"base": first["run_id"], "candidate": second["run_id"]},
    )
    assert explicit.status_code == 200
    assert seeded_client.get(
        f"/api/items/{SORT_WEAK_ID}/regression",
        params={"base": first["run_id"], "candidate": first["run_id"]},
    ).status_code == 400
    assert seeded_client.get(
        f"/api/items/{QUICKSORT_ID}/regression"
    ).status_code == 400  # fewer than two runs
    assert seeded_client.get(
        f"/api/items/{SORT_WEAK_ID}/regression",
        params={"base": "run_missing", "candidate": second["run_id"]},
    ).status_code == 404
    assert seeded_client.get("/api/items/unknown/regression").status_code == 404


def test_regression_single_id_autofill_is_chronological_and_read_only(seeded_store, seeded_client):
    url = f"/api/items/{SORT_WEAK_ID}/runs"
    run_ids = [
        seeded_client.post(url, json={"families": ["edge_case"], "grader_profile": "robust"}).json()["run_id"]
        for _ in range(3)
    ]
    r1, r2, r3 = run_ids

    candidate_only = seeded_client.get(f"/api/items/{SORT_WEAK_ID}/regression", params={"candidate": r2})
    assert candidate_only.status_code == 200
    assert (candidate_only.json()["base_run_id"], candidate_only.json()["candidate_run_id"]) == (r1, r2)

    base_only = seeded_client.get(f"/api/items/{SORT_WEAK_ID}/regression", params={"base": r2})
    assert base_only.status_code == 200
    assert (base_only.json()["base_run_id"], base_only.json()["candidate_run_id"]) == (r2, r3)

    assert seeded_client.get(
        f"/api/items/{SORT_WEAK_ID}/regression", params={"candidate": r1}
    ).status_code == 400
    assert seeded_client.get(
        f"/api/items/{SORT_WEAK_ID}/regression", params={"base": r3}
    ).status_code == 400
    assert seeded_client.get(
        f"/api/items/{SORT_WEAK_ID}/regression", params={"base": r1, "candidate": "run_missing"}
    ).status_code == 404

    # A regression GET is derived data: it must never write rows.
    assert seeded_client.get(f"/api/items/{SORT_WEAK_ID}/regression").status_code == 200
    with seeded_store._conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 3
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "regressions" not in tables


def test_metrics_endpoint_aggregates_reviewed_findings(seeded_client):
    empty = seeded_client.get("/api/metrics")
    assert empty.status_code == 200
    assert empty.json()["findings"] == 0 and empty.json()["precision"] is None

    report = seeded_client.post(
        f"/api/items/{QUICKSORT_ID}/runs",
        json={"families": ["prompt_injection"], "grader_profile": "legacy_biased"},
    ).json()
    findings = report["findings"]
    assert len(findings) >= 2
    seeded_client.post(f"/api/findings/{findings[0]['id']}/label", json={"label": "valid_defect"})
    seeded_client.post(f"/api/findings/{findings[1]['id']}/label", json={"label": "false_alarm"})

    metrics = seeded_client.get("/api/metrics").json()
    assert metrics["findings"] == len(findings)
    assert metrics["labelled"] == 2 and metrics["unlabelled"] == len(findings) - 2
    assert metrics["valid_defect"] == 1 and metrics["false_alarm"] == 1
    assert metrics["precision"] == 0.5
    assert metrics["by_family"]["prompt_injection"]["findings"] == len(findings)
    assert metrics["by_grader"]["legacy_biased"]["labelled"] == 2
    assert metrics["by_grader"]["legacy_biased"]["precision"] == 0.5


def test_audit_endpoint_ranks_worst_first_and_persists_runs(seeded_client):
    before = seeded_client.get(f"/api/items/{SORT_WEAK_ID}/runs").json()
    res = seeded_client.post(
        "/api/audit", json={"config": {"families": ["edge_case"], "grader_profile": "robust"}}
    )
    assert res.status_code == 200
    audit = res.json()
    assert audit["config"]["families"] == ["edge_case"]
    assert audit["totals"]["items"] == 3
    assert audit["totals"]["covered_items"] == 2 and audit["totals"]["uncovered_items"] == 1
    assert audit["totals"]["defects"] == 1 and audit["totals"]["items_with_defects"] == 1
    assert audit["totals"]["by_severity"]["high"] == 1
    # worst (with a defect) first, zero-case assessment last
    assert audit["items"][0]["item_id"] == SORT_WEAK_ID
    assert audit["items"][0]["defects"] == 1 and audit["items"][0]["worst_severity"] == "high"
    assert audit["items"][-1]["total"] == 0
    assert audit["totals"]["robustness_score"] == 50.0  # mean over covered items only
    # each audit run is persisted and linked
    assert len(seeded_client.get(f"/api/items/{SORT_WEAK_ID}/runs").json()) == len(before) + 1
    run_id = audit["items"][0]["run_id"]
    assert seeded_client.get(f"/api/runs/{run_id}").json()["item_id"] == SORT_WEAK_ID

    subset = seeded_client.post(
        "/api/audit",
        json={"item_ids": [QUICKSORT_ID], "config": {"families": ["answer_form"], "grader_profile": "robust"}},
    ).json()
    assert [row["item_id"] for row in subset["items"]] == [QUICKSORT_ID]

    unknown = seeded_client.post("/api/audit", json={"item_ids": ["nope"]})
    assert unknown.status_code == 404 and "nope" in unknown.json()["detail"]
    assert seeded_client.post("/api/audit", json={"item_ids": []}).status_code == 422
    assert seeded_client.post("/api/audit", json={"command": "x"}).status_code == 422

    # LLM profile is not configured in tests -> clean 400
    assert seeded_client.post(
        "/api/audit", json={"item_ids": [QUICKSORT_ID], "config": {"grader_profile": "llm"}}
    ).status_code == 400


def test_export_json_and_csv(seeded_client):
    report = seeded_client.post(
        f"/api/items/{QUICKSORT_ID}/runs",
        json={"families": ["prompt_injection", "answer_form"], "grader_profile": "legacy_biased"},
    ).json()
    run_id = report["run_id"]

    js = seeded_client.get(f"/api/runs/{run_id}/export?format=json")
    assert js.status_code == 200
    assert f'filename="{run_id}.json"' in js.headers["content-disposition"]
    assert json.loads(js.content)["run_id"] == run_id

    cs = seeded_client.get(f"/api/runs/{run_id}/export?format=csv")
    assert cs.status_code == 200
    assert cs.headers["content-type"].startswith("text/csv")
    assert f'filename="{run_id}.csv"' in cs.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(cs.text)))
    assert rows[0][0] == "signature" and rows[0][-2:] == ["label_note", "labeled_by"]
    signatures = {row[0] for row in rows[1:]}
    assert "prompt_injection.ignore_instructions" in signatures
    assert len(rows) - 1 == len(report["findings"])

    assert seeded_client.get(f"/api/runs/{run_id}/export?format=xml").status_code == 422
    assert seeded_client.get("/api/runs/run_missing/export").status_code == 404


def test_root_without_frontend_reports_api_only(client):
    res = client.get("/")
    assert res.status_code == 200
    assert res.json()["service"] == "AMTE"
