"""NFR1 performance check: big reports are processed quickly and pages stay fast.

Budgets are generous so CI machines never flake; the measured times are printed and, when
FLAKERADAR_BENCHMARK_OUT is set, written there as a Markdown table for the CI summary.
"""

import os
import time
from pathlib import Path

import pytest

from tests.integration.helpers import run_worker

pytestmark = pytest.mark.integration

BIG_REPORT_TESTS = 2000
HISTORY_RUNS = 20
HISTORY_TESTS = 500


def report(n: int, run: int, timestamp: str) -> bytes:
    cases = []
    for i in range(n):
        failed = i % 50 == 0 and (run + i) % 3 == 0  # some flaky-looking tests
        body = '<failure message="boom"/>' if failed else ""
        cases.append(
            f'<testcase classname="tests.test_mod{i % 40}" name="test_{i}" time="0.05">'
            f"{body}</testcase>"
        )
    return f'<testsuite name="perf" timestamp="{timestamp}">{"".join(cases)}</testsuite>'.encode()


def upload(client, token, content: bytes, commit: str) -> None:
    response = client.post(
        "/api/v1/projects/demo/uploads",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": ("report.xml", content)},
        data={"commit_sha": commit, "branch": "main"},
    )
    assert response.status_code == 202, response.text


def timed(fn) -> float:
    start = time.perf_counter()
    fn()
    return (time.perf_counter() - start) * 1000


def test_performance_budgets(client, project_token):
    _, token = project_token
    results: list[tuple[str, float, float]] = []

    big = report(BIG_REPORT_TESTS, 0, "2026-12-01T10:00:00")
    accept_ms = timed(lambda: upload(client, token, big, "big"))
    results.append((f"Accept a {BIG_REPORT_TESTS}-test upload (API answer)", accept_ms, 1000))
    process_ms = timed(run_worker)
    label = f"Parse, store and score {BIG_REPORT_TESTS} results (worker)"
    results.append((label, process_ms, 15000))

    for run in range(1, HISTORY_RUNS + 1):
        upload(client, token, report(HISTORY_TESTS, run, f"2026-12-02T{run:02d}:00:00"), f"c{run}")
    run_worker()

    pages = {
        "Tests page, 50 tests by score": "/api/v1/projects/demo/tests",
        "Tests page, flaky only": "/api/v1/projects/demo/tests?flaky_only=true",
        "Runs page": "/api/v1/projects/demo/runs",
        "Quarantine overview": "/api/v1/projects/demo/quarantine",
    }
    stored = HISTORY_RUNS * HISTORY_TESTS + BIG_REPORT_TESTS
    for page, url in pages.items():
        client.get(url)  # warm up
        ms = min(timed(lambda url=url: client.get(url).raise_for_status()) for _ in range(5))
        results.append((f"{page} ({stored} results stored)", ms, 500))

    table = ["| Measurement | Time | Budget |", "| --- | --- | --- |"]
    table += [f"| {label} | {ms:.0f} ms | {budget:.0f} ms |" for label, ms, budget in results]
    print("\n" + "\n".join(table))
    if out := os.environ.get("FLAKERADAR_BENCHMARK_OUT"):
        Path(out).write_text("### Performance (NFR1)\n\n" + "\n".join(table) + "\n")

    over = [(label, round(ms)) for label, ms, budget in results if ms > budget]
    assert not over, f"over budget: {over}"
