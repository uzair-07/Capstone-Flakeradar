import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from flakeradar_uploader.pytest_plugin import junit_address, parse_quarantine

TEST_MODULE = """
import pytest

def test_ok():
    assert True

def test_flaky():
    assert False, "intermittent"

@pytest.mark.parametrize("n", [1, 2])
def test_param(n):
    assert n == 1

class TestGroup:
    def test_inside(self):
        assert False
"""

QUARANTINE = {
    "project": "demo",
    "tests": [
        {"classname": "test_suite", "name": "test_flaky", "reason": "times out"},
        {"classname": "test_suite", "name": "test_param[2]", "reason": None},
        {"classname": "test_suite.TestGroup", "name": "test_inside", "reason": "race"},
        {"classname": "other", "name": "test_unknown", "reason": "not in this run"},
    ],
}


def test_junit_address_matches_pytest_junitxml():
    assert junit_address("tests/test_a.py::test_x") == ("tests.test_a", "test_x")
    assert junit_address("tests/test_a.py::TestB::test_y[1-2]") == (
        "tests.test_a.TestB",
        "test_y[1-2]",
    )


def test_parse_quarantine_defaults_reason():
    parsed = parse_quarantine(QUARANTINE)
    assert parsed[("test_suite", "test_param[2]")] == "quarantined"
    assert len(parsed) == 4


def test_quarantined_failures_do_not_fail_the_build(pytester):
    pytester.makepyfile(test_suite=TEST_MODULE)
    quarantine_file = pytester.path / "quarantine.json"
    quarantine_file.write_text(json.dumps(QUARANTINE))

    result = pytester.runpytest(f"--flakeradar-quarantine-file={quarantine_file}", "-rx")

    result.assert_outcomes(passed=2, xfailed=3)
    result.stdout.fnmatch_lines(["*Quarantined by FlakeRadar: times out*"])
    assert result.ret == 0


def test_without_the_flag_nothing_changes(pytester):
    pytester.makepyfile(test_suite=TEST_MODULE)
    result = pytester.runpytest()
    result.assert_outcomes(passed=2, failed=3)


def test_list_is_fetched_from_the_server(pytester, monkeypatch):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            requests.append((self.path, self.headers["Authorization"]))
            body = json.dumps(QUARANTINE).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("FLAKERADAR_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("FLAKERADAR_PROJECT", "demo")
    monkeypatch.setenv("FLAKERADAR_TOKEN", "fr_12345678_secret")
    try:
        pytester.makepyfile(test_suite=TEST_MODULE)
        result = pytester.runpytest_inprocess("--flakeradar-quarantine")
    finally:
        server.shutdown()

    result.assert_outcomes(passed=2, xfailed=3)
    assert requests == [
        ("/api/v1/projects/demo/quarantine.json", "Bearer fr_12345678_secret")
    ]
    result.stdout.fnmatch_lines(["*4 quarantined test(s)*"])


def test_unreachable_server_runs_tests_normally(pytester, monkeypatch):
    monkeypatch.setenv("FLAKERADAR_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("FLAKERADAR_PROJECT", "demo")
    monkeypatch.setenv("FLAKERADAR_TOKEN", "fr_12345678_secret")
    pytester.makepyfile(test_suite=TEST_MODULE)

    result = pytester.runpytest_inprocess("--flakeradar-quarantine")

    result.assert_outcomes(passed=2, failed=3)
    result.stdout.fnmatch_lines(["*quarantine not applied*"])
