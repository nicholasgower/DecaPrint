.. _sec-performance:

Performance benchmarks
======================

The performance suite measures the paths that dominate runtime and guards them
against regressions. It is separate from the unit tests: benchmarks are excluded
from the default ``pytest`` run, and the suite is opt-in.

Layout
------

``tests/performance/``
    ``manifest.toml``
        Maps every major entry point to a benchmark or to a documented
        exclusion. ``test_manifest.py`` runs in the normal suite and fails when
        a benchmark is deleted, unlisted, or an exclusion has no reason.
    ``test_calibration.py``
        A fixed pure-Python loop used to normalize results across machines.
    ``test_perf_*.py``
        The benchmarks themselves.
    ``thresholds.toml``
        The comparison policy (``advisory`` or ``blocking``) and the regression
        percentage.

``tools/ci/perf_summary.py``
    Renders a benchmark JSON report as a Markdown table.

``tools/ci/perf_compare.py``
    Compares two reports, normalizes both with the calibration run, and applies
    the threshold policy.

``tools/perf/audit.py``
    Profiles the workloads with ``pyinstrument`` and ``cProfile`` and can write
    HTML reports. The first audit is published as
    :doc:`Performance audit: 2026-12-08 <performance-audit>`.

Markers
-------

``performance``
    Every benchmark. Excluded from the default run by ``pytest.ini``.

``perf_smoke``
    The subset that is fast enough for the pull request job. Smoke benchmarks
    also carry ``performance``.

Running locally
---------------

.. code-block:: bash

   task test-performance        # full suite
   task test-performance-smoke  # the CI subset
   task profile                 # pyinstrument over the workloads

The equivalent raw commands pass ``-o addopts=""`` so the doctest collection
and the default marker filter are skipped:

.. code-block:: bash

   pytest tests/performance -o addopts="" -m "performance" --benchmark-only
   pytest tests/performance -o addopts="" -m "perf_smoke" --benchmark-only

Absolute timings depend on the machine, so do not compare them between
computers. The median keeps a few CI stalls (disk, CPU steal) from turning into
a reported regression; the comparator does not use means.

The comparison table prints two ratios, both built from medians:

``Ratio``
    ``Current / Baseline`` of the medians in the same row. Divide the two
    columns and the ratio is what the table says.

``Normalized``
    Each median divided by the calibration median of its own run, then
    compared. This cancels runner speed differences between the two reports and
    is what the verdict uses. It is shown only when both reports carry the
    calibration benchmark, and the run-level drift is printed below the table.

A calibration loop measures CPU speed, so it cannot explain every workload: a
scheduler- or disk-bound benchmark can move against it. Read ``Normalized``
next to ``Ratio`` - a row that is faster in both columns is faster. The
calibration is also a single small loop, and its own median varies by a third
between runner generations; when ``Normalized`` and ``Ratio`` disagree by that
much, the drift line names the cause and the row deserves a second run before
it is treated as a regression.

Sample counts
-------------

pytest-benchmark chooses the rounds for a normal ``benchmark(...)`` call itself:
it keeps adding rounds until the run reaches ``--benchmark-max-time`` (1.5 s in
``performance.yml``, 1.0 s in the smoke job), with ``--benchmark-min-rounds`` as
a floor. The CPU-bound workloads therefore use hundreds or thousands of rounds
and have a within-run standard error of about 0.03-1.2%.

``benchmark.pedantic`` calls do not use those options. Their counts live in
``tests/performance/policy.py``: 200 rounds for the sub-millisecond dispatches,
and 5 rounds for startup, which costs about a second per round in a child
process. ``test_manifest.py`` fails if a pedantic call goes back to a literal
count.

The increase from 20 to 200 rounds lowers the within-run standard error of the
median from roughly 0.6-1.0% to 0.2-0.3% and adds under 0.1 s to the pull
request job; the nightly startup benchmark pays about two seconds. It does not
remove the larger run-to-run term: three runs of the same commit moved the
calibration median from 0.71 to 1.35 ms and the normalized medians by 5-23%.
That residual is machine state, not sample count, which is why
``thresholds.toml`` uses a 2x (100%) threshold and a 10 us absolute-delta floor.

Continuous integration
----------------------

``🧹 Pre-commit`` and the unit matrix are unchanged; the ``performance`` marker
keeps benchmarks out of them.

``⚡ Performance smoke`` (``build.yml``)
    Runs the ``perf_smoke`` subset on mainline pushes on Python 3.12. It is a
    blocking job (no ``continue-on-error``); the regression comparison and
    threshold verdict run in ``performance.yml``.

``📈 Benchmarks`` (``performance.yml``)
    Runs nightly on ``dev``, on ``workflow_dispatch``, and on pull requests that
    touch ``src/octoprint``, ``tests/performance``, ``tools/perf`` or
    ``pyproject.toml``. It runs the full suite, downloads the latest successful
    baseline from ``dev``, writes the comparison table to the job summary,
    updates the pull request comment, and uploads the JSON report. On nightly
    runs it also profiles the workloads and uploads the HTML reports.

The weekly upstream sync runs the ``perf_smoke`` subset against the latest
nightly ``dev`` baseline before it opens its pull request, and places the
advisory comparison in the pull request body (``upstream-sync.yml``). It does not
fail the sync on a regression; the comparison and the audit report are there for
the reviewer.

The startup benchmark measures a fresh child process (imports, ``init_platform``
and ``Server`` construction) and is skipped on pull-request runs. Run it locally
with ``task test-performance``.

Baseline and thresholds
-----------------------

The baseline is the ``performance-benchmark`` artifact of the most recent
successful ``Performance`` run on ``dev``. The workflow finds it with
``gh run list`` and downloads it with ``gh run download``. There is no baseline
file committed to the repository, so dependency updates and runner image
changes do not leave a stale baseline behind.

``tests/performance/thresholds.toml`` controls the policy:

.. code-block:: toml

   mode = "blocking"
   regression_pct = 100
   min_delta_us = 10

``advisory`` reports regressions without failing the run. ``blocking`` fails the
run when a normalized median regresses by more than ``regression_pct`` **and**
the raw median grows by more than ``min_delta_us``. The absolute floor ignores
tiny measurements moving by a few microseconds (a 30 -> 39 us step adds 9 us and
passes), while a millisecond-scale regression (1 -> 3 ms) exceeds both limits
and fails. The gate was switched to ``blocking`` after a week of successful
nightly baselines. To tune it, change ``regression_pct`` or ``min_delta_us`` in
``thresholds.toml`` in a reviewed pull request and record the reason in the file
comment. To reset the baseline, let the old artifact expire (90 days) or run
the workflow on ``dev`` again; the next run uses its own predecessor.

Adding a benchmark
------------------

1. Add a ``test_perf_*.py`` module under ``tests/performance/``.
2. Mark it with ``@pytest.mark.performance`` (and ``@pytest.mark.perf_smoke`` if
   it belongs in the pull request job).
3. Add or update its entry in ``manifest.toml``.
4. Run ``pytest tests/performance -o addopts="" -q``; the manifest test fails if
   the entry and the benchmark disagree.

Keep each benchmark under roughly two seconds and generate fixtures at test
time instead of committing large files.

Comparing against upstream
--------------------------

``PERFORMANCE.md`` in the repository root records a measured comparison with
upstream OctoPrint. It is produced with ``tools/perf/upstream_compare.py``,
which runs the same in-process workloads and HTTP requests against whichever
source tree ``PYTHONPATH`` points at, so both sides execute identical code.
