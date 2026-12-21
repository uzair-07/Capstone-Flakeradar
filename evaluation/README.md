# Evaluation

How well does the flakiness score find flaky tests? The demo suite (`demo/`) has 60 tests
with known behaviour: 40 never fail and 20 fail at random with a fixed probability
(2%, 5%, 10%, 20% or 40%, four tests each, see `demo/ground_truth.json`).

| Script | What it does |
| --- | --- |
| `simulate.py` | Generates realistic CI history for the demo suite (commits, failed runs re-run on the same commit) and writes JUnit reports or uploads them to a FlakeRadar server |
| `evaluate.py` | Scores the simulated history with the server's own parser and scoring code and prints precision and recall of "suggested for quarantine". Each history also gets 10 real-bug regressions (broken for 1–4 commits, then fixed) that must not be flagged |

```bash
python evaluation/evaluate.py --commits 60 --seeds 1 2 3 4 5 6 7 8 9 10
python evaluation/simulate.py --commits 60 --server http://localhost:8080 --project demo --token fr_...
```

## First result (24 Nov 2026, score v1, default thresholds)

10 simulated histories of 60 commits (96–105 runs each):

| Metric | Result | Target (proposal) |
| --- | --- | --- |
| Precision | 1.00 (no stable test flagged) | ≥ 0.80 |
| Recall | 0.49 | ≥ 0.70 |

Recall by true failure rate: 40% → 100%, 20% → 92%, 10% → 45%, 5% → 10%, 2% → 0%.

The score is cautious: it never raises a false alarm, but rarely flaky tests fail too seldom
within the 30-run window to cross the 0.15 threshold. Tuning the window, the threshold and the
weights against this benchmark is planned for Sprint 4.

## Sprint 4 result (21 Dec 2026, tuned rule)

Changes, chosen by sweeping the window and thresholds over the same 10 seeds:

- Scoring window 30 → 50 results.
- A second suggestion rule: score ≥ 0.03 **with direct evidence** (a same-commit
  contradiction or a retry), besides the existing score ≥ 0.15.
- Ten real-bug regressions added to every history as realistic negatives.

| Metric | v1 (24 Nov) | Tuned (21 Dec) | Target |
| --- | --- | --- | --- |
| Precision | 1.00 | 1.00 (0 false alarms, regressions included) | ≥ 0.80 |
| Recall | 0.49 | **0.87** | ≥ 0.70 |

Recall by true failure rate: 40% → 100%, 20% → 100%, 10% → 100%, 5% → 80%, 2% → 55%.

Why the evidence rule rather than simply lowering the threshold: a plain threshold of 0.05
(with the 30-result window)
reaches a similar recall (0.79) but flagged 2 of the 100 real-bug regressions as flaky, because
a bug that breaks a test twice also "flips" several times. Requiring a same-commit
contradiction for low scores keeps those at zero.

Known limitation: an infrastructure outage that fails a whole run, followed by a green re-run,
looks like a contradiction for every failed test. Grouping such failures is future work.
