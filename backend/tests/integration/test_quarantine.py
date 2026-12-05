"""Quarantine management, quarantine.json for CI, and server/offline score agreement."""

import sys
from datetime import datetime

import pytest

from app.analytics.scoring import ResultPoint, compute_stats
from app.ingest.junit import parse_junit_xml
from tests.integration.helpers import BACKEND, junit_report, run_worker

pytestmark = pytest.mark.integration

sys.path.insert(0, str(BACKEND.parent / "evaluation"))
import simulate  # noqa: E402


def upload(client, token, content, commit, attempt=1):
    response = client.post(
        "/api/v1/projects/demo/uploads",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": ("report.xml", content)},
        data={"commit_sha": commit, "branch": "main", "attempt": str(attempt)},
    )
    assert response.status_code == 202, response.text
    return response


def seed_flaky_history(client, token):
    hour = 0
    for commit in range(12):
        for attempt in range(1, (2 if commit % 3 == 0 else 1) + 1):
            flaky = "failed" if (commit % 3 == 0 and attempt == 1) else "passed"
            report = junit_report(
                {"test_flaky": flaky, "test_stable": "passed"},
                f"2026-11-{10 + hour // 24:02d}T{hour % 24:02d}:00:00",
            )
            upload(client, token, report, f"commit{commit}", attempt)
            hour += 1
    run_worker()


def scores_by_name(client):
    return {t["name"]: t for t in client.get("/api/v1/projects/demo/tests").json()["items"]}


def test_suggestion_quarantine_and_release(client, project_token):
    _, token = project_token
    seed_flaky_history(client, token)

    overview = client.get("/api/v1/projects/demo/quarantine").json()
    assert overview["active"] == []
    assert [t["name"] for t in overview["suggestions"]] == ["test_flaky"]
    flaky_id = overview["suggestions"][0]["id"]

    added = client.post(
        "/api/v1/projects/demo/quarantine", json={"test_id": flaky_id, "source": "suggestion"}
    )
    assert added.status_code == 201, added.text
    entry = added.json()
    assert entry["test"]["quarantined"] is True
    assert "same commit" in entry["reason"]  # the score's reason is used by default

    again = client.post("/api/v1/projects/demo/quarantine", json={"test_id": flaky_id})
    assert again.status_code == 409

    overview = client.get("/api/v1/projects/demo/quarantine").json()
    assert [item["test"]["name"] for item in overview["active"]] == ["test_flaky"]
    assert overview["suggestions"] == []
    assert scores_by_name(client)["test_flaky"]["quarantined"] is True
    assert scores_by_name(client)["test_stable"]["quarantined"] is False

    # CI reads the list with its project token
    ci = client.get(
        "/api/v1/projects/demo/quarantine.json", headers={"Authorization": f"Bearer {token}"}
    )
    assert ci.status_code == 200
    assert [(t["classname"], t["name"]) for t in ci.json()["tests"]] == [
        ("tests.test_demo", "test_flaky")
    ]

    released = client.delete(f"/api/v1/projects/demo/quarantine/{entry['entry_id']}")
    assert released.status_code == 204
    assert client.get(
        "/api/v1/projects/demo/quarantine.json", headers={"Authorization": f"Bearer {token}"}
    ).json()["tests"] == []
    assert client.delete(f"/api/v1/projects/demo/quarantine/{entry['entry_id']}").status_code == 404

    # quarantining again after a release is allowed
    manual = client.post(
        "/api/v1/projects/demo/quarantine",
        json={"test_id": flaky_id, "reason": "Times out on slow runners"},
    )
    assert manual.status_code == 201
    assert manual.json()["reason"] == "Times out on slow runners"


def test_quarantine_json_needs_a_valid_token(client, project_token):
    client.post("/api/v1/auth/logout")
    assert client.get("/api/v1/projects/demo/quarantine.json").status_code == 401
    wrong = client.get(
        "/api/v1/projects/demo/quarantine.json",
        headers={"Authorization": "Bearer fr_00000000_wrong"},
    )
    assert wrong.status_code == 401


def test_other_users_cannot_manage_quarantine(client, project_token):
    _, token = project_token
    seed_flaky_history(client, token)
    flaky_id = scores_by_name(client)["test_flaky"]["id"]

    client.post("/api/v1/auth/logout")
    other = {"email": "other@example.com", "password": "another-long-password"}
    client.post("/api/v1/auth/register", json=other)
    assert client.get("/api/v1/projects/demo/quarantine").status_code == 404
    assert (
        client.post("/api/v1/projects/demo/quarantine", json={"test_id": flaky_id}).status_code
        == 404
    )


def test_server_scores_match_offline_evaluation(client, project_token):
    """The deployed scorer and evaluation/evaluate.py must agree on the same history."""
    _, token = project_token
    runs = simulate.simulate(
        60, 0.7, 7, datetime.fromisoformat("2026-10-01T08:00:00+00:00")
    )
    offline: dict[str, list[ResultPoint]] = {}
    for i, run in enumerate(runs):
        content = simulate.to_junit(run)
        report = parse_junit_xml(content)
        for case in report.test_cases:
            offline.setdefault(case.name, []).append(
                ResultPoint(report.timestamp, case.status, run.commit, "main", case.retried)
            )
        response = client.post(
            "/api/v1/projects/demo/uploads",
            headers={"Authorization": f"Bearer {token}"},
            files={"file": (run.filename, content)},
            data={
                "commit_sha": run.commit,
                "branch": "main",
                "ci_run_id": f"sim-{i}",
                "attempt": str(run.attempt),
            },
        )
        assert response.status_code == 202, response.text
    run_worker()

    server = {
        t["name"]: t
        for t in client.get("/api/v1/projects/demo/tests", params={"limit": 200}).json()["items"]
    }
    assert len(server) == 60
    mismatches = []
    for name, points in offline.items():
        expected = compute_stats(points)
        got = server[name]
        if (got["runs"], got["failures"], got["score"], got["suggest_quarantine"]) != (
            expected.runs,
            expected.failures,
            expected.score,
            expected.suggest_quarantine,
        ):
            mismatches.append((name, got["score"], expected.score, got["failures"]))
    assert mismatches == []
    assert sum(t["suggest_quarantine"] for t in server.values()) == sum(
        compute_stats(p).suggest_quarantine for p in offline.values()
    )
