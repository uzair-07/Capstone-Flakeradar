"""Sprint 4: login rate limiting and the reset-password admin command."""

import pytest

from app.auth.ratelimit import LIMIT_PER_ACCOUNT, LoginLimiter, get_login_limiter
from app.cli import main as cli
from app.main import app
from tests.integration.conftest import OWNER

pytestmark = pytest.mark.integration

WRONG = {**OWNER, "password": "not-the-password"}


def test_repeated_failed_logins_are_locked_out(client):
    assert client.post("/api/v1/auth/register", json=OWNER).status_code == 201
    for _ in range(LIMIT_PER_ACCOUNT):
        assert client.post("/api/v1/auth/login", json=WRONG).status_code == 401

    locked = client.post("/api/v1/auth/login", json=OWNER)  # even the right password waits
    assert locked.status_code == 429
    assert int(locked.headers["Retry-After"]) > 0
    assert "Too many failed logins" in locked.json()["detail"]

    # The lockout is per account: another account from the same client still works.
    other = {"email": "other@example.com", "password": "another-long-password"}
    assert client.post("/api/v1/auth/register", json=other).status_code == 201
    assert client.post("/api/v1/auth/login", json=other).status_code == 200


def test_successful_login_clears_the_failure_count(client):
    assert client.post("/api/v1/auth/register", json=OWNER).status_code == 201
    for _ in range(LIMIT_PER_ACCOUNT - 1):
        assert client.post("/api/v1/auth/login", json=WRONG).status_code == 401
    assert client.post("/api/v1/auth/login", json=OWNER).status_code == 200
    for _ in range(LIMIT_PER_ACCOUNT - 1):
        assert client.post("/api/v1/auth/login", json=WRONG).status_code == 401
    assert client.post("/api/v1/auth/login", json=OWNER).status_code == 200


def test_login_still_works_when_redis_is_down(client):
    from redis import Redis

    unreachable = Redis(host="127.0.0.1", port=1, socket_connect_timeout=0.2)
    app.dependency_overrides[get_login_limiter] = lambda: LoginLimiter(unreachable)
    try:
        assert client.post("/api/v1/auth/register", json=OWNER).status_code == 201
        for _ in range(LIMIT_PER_ACCOUNT + 1):
            assert client.post("/api/v1/auth/login", json=WRONG).status_code == 401
        assert client.post("/api/v1/auth/login", json=OWNER).status_code == 200
    finally:
        app.dependency_overrides.pop(get_login_limiter, None)


def test_reset_password_command(client, monkeypatch, capsys):
    assert client.post("/api/v1/auth/register", json=OWNER).status_code == 201

    monkeypatch.setenv("FLAKERADAR_NEW_PASSWORD", "a-brand-new-password")
    assert cli(["reset-password", "--email", OWNER["email"].upper()]) == 0
    assert "Password changed" in capsys.readouterr().out

    assert client.post("/api/v1/auth/login", json=OWNER).status_code == 401
    new = {**OWNER, "password": "a-brand-new-password"}
    assert client.post("/api/v1/auth/login", json=new).status_code == 200


def test_reset_password_rejects_unknown_account_and_short_password(client, monkeypatch, capsys):
    monkeypatch.setenv("FLAKERADAR_NEW_PASSWORD", "long-enough-password")
    assert cli(["reset-password", "--email", "nobody@example.com"]) == 1
    assert "No account" in capsys.readouterr().err

    assert client.post("/api/v1/auth/register", json=OWNER).status_code == 201
    monkeypatch.setenv("FLAKERADAR_NEW_PASSWORD", "short")
    assert cli(["reset-password", "--email", OWNER["email"]]) == 1
    assert "at least" in capsys.readouterr().err
