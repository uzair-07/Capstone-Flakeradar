"""pytest plugin: tests quarantined in FlakeRadar can no longer fail the build.

    pytest --flakeradar-quarantine          # reads FLAKERADAR_URL, _PROJECT and _TOKEN

Quarantined tests still run and are reported: a failure counts as an expected failure
(xfail) and a pass as a pass, so FlakeRadar keeps collecting their history and can show when
a fix worked. If the quarantine list cannot be loaded, a warning is printed and the tests run
normally: FlakeRadar being down never changes your build.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

import pytest

from flakeradar_uploader import __version__

USER_AGENT = f"flakeradar-pytest/{__version__}"


@dataclass(frozen=True)
class QuarantineList:
    tests: dict[tuple[str, str], str]  # (classname, name) -> reason
    error: str | None = None


def junit_address(nodeid: str) -> tuple[str, str]:
    """(classname, name) exactly as pytest's --junitxml writes them for this test."""
    parts = nodeid.split("::")
    parts[0] = re.sub(r"\.py$", "", parts[0].replace("/", "."))
    return ".".join(parts[:-1]), parts[-1]


def parse_quarantine(payload: dict) -> dict[tuple[str, str], str]:
    return {
        (entry.get("classname") or "", entry["name"]): entry.get("reason") or "quarantined"
        for entry in payload.get("tests", [])
        if entry.get("name")
    }


def fetch_quarantine(server: str, project: str, token: str, timeout: float = 10) -> dict:
    url = f"{server.rstrip('/')}/api/v1/projects/{project}/quarantine.json"
    request = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {token}", "User-Agent": USER_AGENT}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode())


def load_quarantine(config: pytest.Config) -> QuarantineList:
    path = config.getoption("flakeradar_quarantine_file")
    try:
        if path:
            with open(path, encoding="utf-8") as handle:
                return QuarantineList(parse_quarantine(json.load(handle)))
        server = os.environ.get("FLAKERADAR_URL")
        project = os.environ.get("FLAKERADAR_PROJECT")
        token = os.environ.get("FLAKERADAR_TOKEN")
        if not (server and project and token):
            return QuarantineList(
                {}, "set FLAKERADAR_URL, FLAKERADAR_PROJECT and FLAKERADAR_TOKEN"
            )
        return QuarantineList(parse_quarantine(fetch_quarantine(server, project, token)))
    except (OSError, urllib.error.URLError, ValueError, KeyError) as exc:
        return QuarantineList({}, str(exc))


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("flakeradar", "FlakeRadar quarantine")
    group.addoption(
        "--flakeradar-quarantine",
        action="store_true",
        default=False,
        help="Treat tests quarantined in FlakeRadar as expected failures.",
    )
    group.addoption(
        "--flakeradar-quarantine-file",
        default=None,
        help="Read the quarantine list from a quarantine.json file instead of the server.",
    )


def pytest_configure(config: pytest.Config) -> None:
    enabled = config.getoption("flakeradar_quarantine") or config.getoption(
        "flakeradar_quarantine_file"
    )
    config.stash[_KEY] = load_quarantine(config) if enabled else None


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    quarantine = config.stash.get(_KEY, None)
    if not quarantine or not quarantine.tests:
        return
    for item in items:
        reason = quarantine.tests.get(junit_address(item.nodeid))
        if reason is not None:
            item.add_marker(
                pytest.mark.xfail(reason=f"Quarantined by FlakeRadar: {reason}", strict=False)
            )


def pytest_report_header(config: pytest.Config) -> str | None:
    quarantine = config.stash.get(_KEY, None)
    if quarantine is None:
        return None
    if quarantine.error:
        return f"flakeradar: quarantine not applied ({quarantine.error})"
    return f"flakeradar: {len(quarantine.tests)} quarantined test(s) will not fail the build"


_KEY = pytest.StashKey[QuarantineList | None]()
