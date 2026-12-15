"""Sample-count policy for the performance benchmarks.

pytest-benchmark chooses the number of rounds for a normal ``benchmark(...)``
call from ``--benchmark-min-rounds`` and ``--benchmark-max-time``. A
``benchmark.pedantic(...)`` call fixes its own round count instead, so those
values live here: they are part of the measurement policy, not an incidental
detail of one test.

Three runs of one commit put the within-run standard error of the median at
0.6-1.0% for the fixed-round benchmarks with 20 rounds. At 200 rounds it is
0.2-0.3%. The extra time is a few milliseconds per benchmark, except startup,
which is measured in a child process and therefore gets five rounds instead of
three.

Run-to-run machine state remains the larger term: the same three runs moved the
calibration median by almost 2x and the normalized medians by 5-23%. More rounds
cannot remove that, which is why ``thresholds.toml`` uses a 2x threshold and an
absolute-delta floor.
"""

FIXED_ROUNDS = 200
STARTUP_ROUNDS = 5
