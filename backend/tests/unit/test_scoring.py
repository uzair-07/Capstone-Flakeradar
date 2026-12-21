from datetime import UTC, datetime, timedelta

from app.analytics.scoring import ResultPoint, compute_stats, explain, is_suggested

T0 = datetime(2026, 11, 1, tzinfo=UTC)


def point(i, status, commit=None, branch="main", retried=False):
    return ResultPoint(
        started_at=T0 + timedelta(hours=i),
        status=status,
        commit_sha=commit if commit is not None else f"c{i}",
        branch=branch,
        retried=retried,
    )


def test_always_passing_test_scores_zero():
    stats = compute_stats([point(i, "passed") for i in range(20)])

    assert stats.score == 0
    assert stats.runs == 20 and stats.failures == 0
    assert not stats.suggest_quarantine
    assert explain(stats) == "Passed all 20 recent runs."


def test_consistently_broken_test_is_not_flaky():
    history = [point(i, "passed") for i in range(10)] + [point(i, "failed") for i in range(10, 20)]
    stats = compute_stats(history)

    assert stats.flips == 1
    assert stats.contradiction_commits == 0
    assert stats.score < 0.05  # one transition from a real regression
    assert not stats.suggest_quarantine


def test_same_commit_pass_and_fail_is_strong_evidence():
    history = []
    for i in range(10):  # every commit fails first, then passes on re-run
        history.append(point(2 * i, "failed", commit=f"c{i}"))
        history.append(point(2 * i + 1, "passed", commit=f"c{i}"))
    stats = compute_stats(history)

    assert stats.contradiction_commits == 10
    assert stats.commits == 10
    assert stats.score == 1.0
    assert stats.suggest_quarantine
    assert "same commit 10 times" in stats.reason


def test_alternating_results_raise_flip_rate():
    history = [point(i, "passed" if i % 2 else "failed") for i in range(12)]
    stats = compute_stats(history)

    assert stats.flips == 11
    assert stats.flip_rate == 1.0
    assert stats.score == 0.4  # flips only, every commit different
    assert stats.suggest_quarantine


def test_retried_pass_counts_as_contradiction():
    history = [point(i, "passed") for i in range(10)]
    history[4] = point(4, "passed", retried=True)
    stats = compute_stats(history)

    assert stats.retried_runs == 1
    assert stats.contradiction_commits == 1
    assert stats.score > 0
    assert "needed a retry in 1 run" in stats.reason


def test_skips_are_ignored_and_window_limits_history():
    history = [point(i, "failed") for i in range(5)]  # old failures fall outside the window
    history += [point(i, "skipped") for i in range(5, 10)]
    history += [point(i, "passed") for i in range(10, 40)]
    stats = compute_stats(history, window=30)

    assert stats.runs == 30
    assert stats.failures == 0
    assert stats.last_status == "passed"


def test_feature_branch_flips_do_not_count_toward_flip_rate():
    history = [point(i, "passed" if i % 2 else "failed", branch="feat/x") for i in range(10)]
    stats = compute_stats(history)

    assert stats.flips == 0
    assert stats.score == 0


def test_too_few_runs_are_not_suggested():
    history = [point(0, "failed", commit="a"), point(1, "passed", commit="a")]
    stats = compute_stats(history)

    assert stats.score > 0.15
    assert not stats.suggest_quarantine  # needs at least 10 runs


def test_empty_history():
    stats = compute_stats([])

    assert stats.runs == 0 and stats.score == 0
    assert stats.last_status is None
    assert explain(stats) == "No pass or fail results yet."


def test_rare_flake_with_same_commit_evidence_is_suggested():
    """Sprint 4 rule: a low score is enough when a same-commit contradiction backs it."""
    history = [point(i, "passed") for i in range(40)]
    history[20] = point(20, "failed", commit="c21")  # failed, then passed on re-run of c21
    stats = compute_stats(history)

    assert stats.contradiction_commits == 1
    assert 0.03 <= stats.score < 0.15
    assert stats.suggest_quarantine


def test_real_regression_fixed_twice_is_not_suggested():
    """Two real bugs, each fixed later: four flips, but never a contradiction on one commit."""
    statuses = ["passed"] * 10 + ["failed"] * 3 + ["passed"] * 15 + ["failed"] * 2 + ["passed"] * 10
    stats = compute_stats([point(i, s) for i, s in enumerate(statuses)])

    assert stats.flips == 4
    assert stats.contradiction_commits == 0
    assert stats.score >= 0.03
    assert not stats.suggest_quarantine


def test_suggestion_rule_boundaries():
    assert not is_suggested(runs=9, score=1.0, evidence=5)  # too few runs
    assert is_suggested(runs=10, score=0.15, evidence=0)  # high score alone
    assert not is_suggested(runs=10, score=0.14, evidence=0)  # no direct evidence
    assert is_suggested(runs=10, score=0.03, evidence=1)  # low score with evidence
    assert not is_suggested(runs=10, score=0.02, evidence=3)  # evidence but too weak


def test_average_duration_over_the_window():
    history = [
        ResultPoint(T0 + timedelta(hours=i), "passed", f"c{i}", "main", duration_ms=d)
        for i, d in enumerate([100, 200, 600])
    ]
    assert compute_stats(history).avg_duration_ms == 300
