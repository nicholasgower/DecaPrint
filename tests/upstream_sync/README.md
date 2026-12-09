# Upstream sync characterization tests

The weekly upstream sync audit writes tests here for behaviour the incoming
OctoPrint commits introduce. They are normal tests and run in the full suite;
they exist so a later change in this fork, or a later sync's conflict
resolution, has to be deliberate about that behaviour.

Each file is named after the area it covers, and each test after the behaviour.
The auditor is told to use the existing fakes and fixtures and never the
network, a printer or the wall clock. The audit report in the sync pull request
says which file pins which behaviour.

The agent that writes them is `.opencode/agents/upstream-auditor.md`; the gate
is `.github/workflows/upstream-sync.yml`.
