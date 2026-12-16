# Agent and pull request workflows

`AGENTS.md` states the rules an agent must not break. This page holds the procedures and reference
behind those rules so they load only when needed.

## Layout

| Path                            | Contents                                                                                              |
| ------------------------------- | ----------------------------------------------------------------------------------------------------- |
| `src/octoprint/`                | the application package (installed as `octoprint`, entry point `octoprint:main`)                       |
| `src/octoprint/server/`         | Flask app, `Server` bootstrap, Tornado/SockJS, REST API, views                                         |
| `src/octoprint/plugin/`         | plugin manager, plugin info, mixin types                                                               |
| `src/octoprint/plugins/`        | 21 bundled plugins (serial connector, virtual printer, softwareupdate, …)                              |
| `src/octoprint/printer/`        | `PrinterInterface` and the standard printer implementation                                             |
| `src/octoprint/filemanager/`    | file manager and storage backends (`storage/common.py` = interface)                                    |
| `src/octoprint/settings/`       | `Settings` singleton, `config.yaml` handling, defaults                                                 |
| `src/octoprint/schema/`         | pydantic models for config (`schema/config/`) and API payloads                                         |
| `src/octoprint/access/`         | users, groups, permissions                                                                             |
| `src/octoprint/slicing/`        | slicing manager; slicers are plugins                                                                   |
| `src/octoprint/events.py`       | event constants and the event manager                                                                  |
| `src/octoprint/cli/`            | Click commands (`serve`, `daemon`, `config`, `plugins`, `user`, `dev`, …)                               |
| `src/octoprint/static/`         | LESS, JS SPA (`js/app`), JS client library (`js/app/client`), vendored libs                            |
| `src/octoprint/templates/`      | Jinja2 templates                                                                                       |
| `src/octoprint/util/`           | helpers; `util/comm.py` is only a deprecated shim                                                      |
| `src/octoprint_client/`         | requests/websocket client for the API                                                                  |
| `src/octoprint_setuptools/`     | legacy plugin helpers (deprecated, ruff bans importing it)                                             |
| `tests/`                        | pytest suite mirroring the package layout, plus `http_api`, `playwright`, `static/js`                  |
| `docs/`                         | Sphinx docs; `docs/api`, `docs/plugins`, `docs/development` are the useful ones                        |
| `translations/`                 | gettext sources (`.pot`, `de`) — compiled copies are bundled into the package                          |
| `tools/dev/`                    | local helpers: isolated server, UI screenshots, PR attachment upload and PR opening                    |
| `tools/ci/`                     | hook fallback, upstream link guard, performance comparison, plugin compatibility probes               |
| `tools/security/`               | security surface inventory generator and vendored-code list                                            |

Branch names feed the version scheme in `src/octoprint/_version.py`; see
[versioning.rst](versioning.rst). Bundled plugins ship in the `octoprint` wheel, while external ones
(`OctoPrint-FileCheck`, `-FirmwareCheck`, `-PiSupport`) are PyPI dependencies in `pyproject.toml`.
The import package and PyPI distribution stay `octoprint` / `OctoPrint` until a rename is requested.

## How a request is served

1. `octoprint.main()` → Click group `octoprint.cli.octo` → `serve` command.
2. `init_platform()` then `Server.run()` in `server/__init__.py`. `Server` is a large class whose
   `_setup_*` methods create the singletons (`settings`, `pluginManager`, `printer`, `fileManager`,
   `slicingManager`, `eventManager`, `userManager`, …). Those are module-level globals imported all
   over the codebase.
3. Flask `app` serves the UI (`server/views.py`, templates) and the REST API (`server/api/*.py`,
   blueprint `api` mounted at `/api`).
4. Tornado `Application` + `CustomHTTPServer` wrap the Flask WSGI app and serve SockJS at `/sockjs`.

REST endpoints live in `server/api/<area>.py`, are imported at the bottom of
`server/api/__init__.py`, and use `@api.route(...)` plus permission decorators from
`octoprint.access.permissions.Permissions`. API versioning uses the `X-OctoPrint-Api-Version`
header (`api_versioned` helper).

## Pre-commit and offline hooks

Open the PR against this fork with `python tools/dev/open_pr.py --title ... --body-file ...` (it
names the fork explicitly, rejects upstream issue/PR links in the body and verifies the returned
URL) or with `gh pr create --repo nicholasgower/DecaPrint --base dev ...`.

CI is not a formatter. The `🧹 Pre-commit` job runs `prek run --all-files`, and every rewriting hook
(`ruff --fix`, `ruff-format`, `pyupgrade`, `prettier`, `djlint-reformat`, `trailing-whitespace`,
`end-of-file-fixer`) exits non-zero when it changes a file, even when the change is purely
cosmetic. A PR that was never run through the formatters therefore fails on formatting alone.
Hand-formatting is not a substitute: `djlint` collapses elements that fit on one line and `prettier`
wraps arguments its own way.

Run the pinned hooks before opening a PR:

```bash
task pre-commit        # prek run --all-files: the exact hook set CI runs
```

If `prek` or its hook environments cannot be installed, run the same pinned hook set from
`.pre-commit-config.yaml`:

```bash
python tools/ci/run-hooks.py --all-files
```

It exits non-zero when a hook rewrites a file or fails, mirroring CI, and reports `ty`, `lessc` and
`zizmor` as skipped when those tools are absent. The pins live in `.pre-commit-config.yaml`; do not
copy versions into prose where they can drift.

After opening a PR, wait for CI and fix every failure in a follow-up commit on the same branch:

```bash
gh pr checks <number> --repo nicholasgower/DecaPrint --watch
```

## Workflow dependency caching

Every GitHub Actions job that downloads dependencies restores a cache for them before the
download step, so a transient registry, crates.io, npm or Docker Hub failure does not fail the
job. `tests/test_workflow_caches.py` enforces this for every file under `.github/workflows`,
including workflows added later; run the same check locally with
`python tools/ci/check_workflow_caches.py`.

The conventions it checks:

- Python jobs use `actions/setup-python` with `cache: pip` when they share a dependency set
  (`unit-tests`, `http-tests`, `hardware`, `pre-commit`), or a pinned `actions/cache` step for
  `~/.cache/pip` with a job-specific key and `restore-keys` prefix when they install extra tools or
  run an action that installs packages (build-dist, E2E, install, performance, security, mutation,
  upstream-sync, test-install).
- npm downloads cache `~/.npm`, keyed on the lock file (or the pinned tool version for the `npx`
  package in the HTTP tests).
- Cargo downloads cache `~/.cargo/registry` and `~/.cargo/git`, keyed on `rust/Cargo.lock`, and
  the pinned toolchain caches `~/.rustup`, keyed on `rust/rust-toolchain.toml`. Both are needed
  whenever a job installs the project from source on Linux and builds the native backend.
- `prek` caches `~/.cache/prek` (`PREK_HOME`) keyed on `.pre-commit-config.yaml`.
- cibuildwheel caches pip, Cargo and rustup under `${{ runner.temp }}/cibuildwheel-cache`; on Linux
  the container sees the same directory through cibuildwheel's `/host` mount.
- Docker builds use `cache-from` and `cache-to` with `type=gha`.

Keep the restore step before the command that downloads, and include `restore-keys` so changing a
lock file still restores the previous download cache. The Security workflow caches the pinned
`cargo-deny` binary and its RustSec advisory database instead of rebuilding a Docker action image
on every run.

## Compilation pull requests

A compilation pull request combines several smaller pull requests into one integration pull
request against `dev`. It lets a batch of already reviewed changes land together, and it tests
their combined state as a whole instead of testing each pull request in isolation.

Compilation pull requests run the **full mainline matrix**, not the reduced pull-request
matrix: unit, E2E (chromium and firefox), HTTP/API and installation tests on every supported
Python version (3.11-3.15), every native wheel platform, and the performance smoke job. CI
recognizes a branch whose name starts with `compilation/` (the aliases `compile/` and
`chore/merge-prs-`, and the `compilation` pull request label, also select the full matrix). The
label must be present when the pull request opens or a commit is pushed; adding it alone does not
start a workflow run. Ordinary pull requests keep the reduced matrix.

### Rules

- **Every constituent pull request is already reviewed and approved on its own.** A compilation
  pull request is not a shortcut around review. If a constituent still needs review, review it
  first.
- **Each constituent is complete and current.** It targets `dev`, has no unrelated changes, and
  merges cleanly or only needs mechanical conflict resolution. Update the constituent branch
  before adding it if it is behind `dev`.
- **Do not redesign in the merge commit.** Resolve conflicts only mechanically on the compilation
  branch (imports, adjacent lines, duplicate security audit ids, additive plugin API snapshot
  entries, regenerated catalogues). If a conflict needs a behaviour change, make and review that
  change in the constituent pull request first.
- **Keep the batch coherent.** Prefer several independent approved pull requests, or changes that
  must land together, over an arbitrary pile of unrelated work.
- **The merged history preserves each pull request.** Merge each constituent with a merge commit
  (never squash or rebase the compilation branch) so authorship and the individual pull request
  merge commits survive in `dev`.

### Procedure

1. Start a fresh branch from current `origin/dev`, named for the compilation:

   ```bash
   git fetch origin --prune
   git switch -c compilation/115-58-51-56 origin/dev
   ```

2. Check each constituent is approved, targets `dev`, and note its head owner and branch:

   ```bash
   for pr in 115 58 51 56; do
     gh pr view "$pr" --repo nicholasgower/DecaPrint \
       --json state,baseRefName,headRefName,headRepositoryOwner,reviewDecision
   done
   ```

3. Merge each constituent into the compilation branch with its own merge commit, in order:

   ```bash
   for pr in 115 58 51 56; do
     git fetch origin "refs/pull/$pr/head:refs/remotes/origin/pr-$pr"
     owner=$(gh pr view "$pr" --repo nicholasgower/DecaPrint \
       --json headRepositoryOwner --jq .headRepositoryOwner.login)
     branch=$(gh pr view "$pr" --repo nicholasgower/DecaPrint \
       --json headRefName --jq .headRefName)
     git merge --no-ff --no-edit \
       -m "Merge pull request #$pr from $owner/$branch" \
       "refs/remotes/origin/pr-$pr"
   done
   ```

   Resolve conflicts according to the rules above, then run the repository checks that catch
   cross-pull-request collisions before opening the pull request:

   ```bash
   python tools/ci/check_security_log.py   # unique audit ids and valid rows
   task pre-commit                         # or python tools/ci/run-hooks.py --all-files
   ```

   Also check the plugin API snapshot, translation catalogues and any generated files that two
   constituents both touched.

4. Push the branch and open the pull request against `dev` with the usual template. List every
   constituent pull request with its link and a one-line summary in the description, and call out
   every conflict resolution or integration change. Use `python tools/dev/open_pr.py` or
   `gh pr create --repo nicholasgower/DecaPrint --base dev --head compilation/...`.

5. CI selects the full matrix from the branch name. Wait for the complete run, not only the
   reduced PR checks:

   ```bash
   gh pr checks <number> --repo nicholasgower/DecaPrint --watch
   ```

   Fix a failure caused by one constituent on that constituent's branch (re-review if the fix
   changes behaviour), then merge the updated branch into the compilation branch. If the
   compilation branch itself needs a fix or `dev` has moved, fix or merge `origin/dev` into the
   compilation branch, push, and wait for the full matrix again. Do not merge while any job is
   red.

6. Merge the compilation pull request with a merge commit:

   ```bash
   gh pr merge <number> --repo nicholasgower/DecaPrint --merge
   ```

   Then close each constituent pull request with a comment pointing to the compilation pull
   request, since GitHub closes it rather than marking it merged. Delete the temporary
   compilation and fetched `pr-*` branches.

## Performance regression triage

When GitHub's testing reports a performance regression, investigate before changing code. The
reported number is a hint, not a verdict. Establish two things first: whether the regression comes
from your change at all, and if it does, whether the cost is a mistake you made or a price the
change deliberately pays.

- **Find the path.** Read the benchmark and the code it exercises, then check whether any of your
  changed code runs on that path. If none of it does, the regression cannot be yours: say so with
  the evidence and leave the code alone.
- **Measure it yourself.** Run the same benchmark on your branch and on the parent commit, on one
  machine, with one interpreter. Check the run's calibration figure and whether unrelated benchmarks
  moved the same way; a shared runner is noisy, and a microbenchmark worth a microsecond is the
  first to show it. A spike that does not reproduce is not a regression.
- **Judge the cause.** A regression that reproduces is yours to fix only when it is demonstrable that
  you made a mistake — a redundant lookup, an accidental quadratic, a copy nobody needs, a cache
  that exists but is not consulted, work that moved onto a hot path by accident.

**Keep the cost when it is a design decision.** A feature may genuinely cost more: a safety check,
validation a bug taught you to add, a schema, an extra round trip that is the point of the change.
Keep it and pay it. Do not drop the check, weaken the feature or trade correctness for a number to
make the table green. Explain the trade-off and its measured size in the pull request instead, and
record before/after numbers in [`performance-audit.md`](performance-audit.md) when the change itself
was made for performance. The benchmark harness and comparison policy are described in
[Performance benchmarks](performance.rst).

Never answer a flagged regression by editing the benchmark, its tolerance, the thresholds file or
the work the benchmark measures. That hides a cost instead of accounting for it. When the cause is
not yours — noise, the runner, existing slowness — make no code changes; record what you checked,
with the numbers and the A/B comparison, in the pull request so the next person does not investigate
it again.

## Screenshots and pull requests

A UI change is checked in a browser and shown in the PR description. `AGENTS.md` states what must be
captured (before/after, default UI and stock UI Customizer at its default settings, affected states,
browser and viewport); this section covers how.

A throwaway server keeps test data out of your real basedir:

```powershell
.\tools\dev\isolated-server.ps1 -Port 5101          # admin / test
.\tools\dev\isolated-server.ps1 -Port 5101 -Stop
```

`tools/dev/isolated-server.sh` is the equivalent on Linux/macOS. `tools/dev/ui-shot.py` logs in,
opens a named scenario and writes a PNG plus a JSON sidecar recording the URL, browser and viewport:

```bash
python tools/dev/ui-shot.py --url http://127.0.0.1:5101 --out .openchamber/screenshots \
    --label before --scenario settings-softwareupdate
# repeat with --label after after the change
```

### Uploading screenshots as user attachments

GitHub has no documented REST or GraphQL endpoint for attaching images to an issue or PR, and
`gh pr create` cannot attach them: local paths in the PR body are invisible to reviewers. The
endpoint behind drag-and-drop in the web UI accepts raw image bytes and returns a permanent
`https://github.com/user-attachments/assets/<uuid>` URL. It is undocumented and may change without
notice; attachments follow the repository's visibility.

`tools/dev/pr_attach.py` wraps it. It needs a user token with push access (from `GH_TOKEN`,
`GITHUB_TOKEN` or `gh auth token`), not a GitHub App token or Actions `GITHUB_TOKEN` (those get
404). It accepts PNG, JPEG, GIF, WebP and SVG files up to 10 MB, never prints the token, and prints
Markdown ready for a PR body:

```bash
# before opening the PR: capture Markdown for the body file or paste it into the body
python tools/dev/pr_attach.py shots/settings-before.png shots/settings-after.png

# after opening the PR: insert under the "#### Screenshots" heading and verify the stored body
python tools/dev/pr_attach.py --pr 123 shots/settings-before.png shots/settings-after.png
```

Insert the images as `![label](<url>)` in the PR template's Screenshots section. `--pr` inserts
under that heading, appends the heading when the body has none, edits the body through the GitHub
REST API, and verifies the returned body contains the URLs (edit with `gh pr edit --repo
nicholasgower/DecaPrint --body-file <file>` by hand if needed). `gh` 2.99 and later also provides
`--attach` on `gh pr comment`, `gh pr edit` and `gh pr create`, which is fine for an attachment
comment. A 404 means no push access, a wrong repository id or a non-user token; a 422 means the
content type is not an accepted image. If the endpoint stops working, say so explicitly in the PR
with the status code instead of silently falling back to local paths.

## Upstream links

A link from a DecaPrint issue, pull request or comment to an OctoPrint issue or pull request makes
GitHub add a backlink to the upstream tracker. Write the link with `redirect.github.com`; it opens
the same page without creating the backlink. A bare cross-reference such as
`OctoPrint/OctoPrint#1234` also creates a backlink and cannot carry the redirect host, so use a full
`https://redirect.github.com/OctoPrint/OctoPrint/issues/1234` link.

The `Upstream Link Guard` workflow rewrites both forms in issue and pull request bodies and comments,
keeping the visible text for shorthand references and leaving one comment listing the corrected
addresses. Check files locally with `python tools/ci/upstream_links.py check FILE`. For a one-time
pass over every open issue and pull request, run `python tools/ci/upstream_links.py migrate` (dry
run) and add `--apply` to write. Do not rewrite links to code, commits, releases or a repository's
home page: only references to one upstream issue or pull request create backlinks.
