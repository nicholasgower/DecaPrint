# Working in this repository

This is a fork of [OctoPrint](https://octoprint.org) (`upstream` remote) that is being
developed as **DecaPrint**. The rebrand is **not applied yet**: the Python package,
console script, config directory, plugin API and most docs still say
`octoprint` / `OctoPrint`. Keep it that way unless a rename is explicitly requested.

**The plugin API is frozen.** An OctoPrint plugin must run unmodified on DecaPrint;
never remove, rename or incompatibly change anything a plugin can depend on. See
[Plugin API compatibility](#plugin-api-compatibility).

DecaPrint is a server plus web UI for controlling consumer 3D printers. Back end is
Python (Flask for the app, Tornado for HTTP/WebSocket, SockJS for push), front end is
Knockout.js with jQuery on Bootstrap 2. Everything is driven by a plugin system.

## Never open a pull request against upstream

This repository has an `upstream` remote pointing at `OctoPrint/OctoPrint`. It exists for
fetching and diffing only. **Do not open, update or comment on pull requests in
`OctoPrint/OctoPrint`**, and never `git push` to `upstream`. All DecaPrint work lands in
this fork.

`gh` infers the target repository from the configured remotes and picks `upstream` when
both are present, so always name the repository explicitly:

```bash
gh pr create --repo nicholasgower/DecaPrint --base dev --head <branch> ...
```

Check that the URL `gh` prints points at `github.com/nicholasgower/DecaPrint` before
doing anything else. If a pull request was opened upstream by mistake, close it
immediately and reopen it against this fork.

## Link to upstream issues and pull requests through redirect.github.com

A link from a DecaPrint issue, pull request or comment to an OctoPrint issue or pull
request makes GitHub add a backlink to the upstream tracker. Upstream asked us to stop
doing that (issue #89). Write the link with the redirect host instead; it opens the same
page without creating the backlink:

```text
https://redirect.github.com/OctoPrint/OctoPrint/issues/1234
https://redirect.github.com/OctoPrint/OctoPrint/pull/5678
```

This applies when you open or edit an issue, a pull request, a review or a comment. A bare
cross-reference such as `OctoPrint/OctoPrint#1234` also creates a backlink and cannot
carry the redirect host, so write it as a full
`https://redirect.github.com/OctoPrint/OctoPrint/issues/1234` link. The `Upstream Link
Guard` workflow rewrites both forms in issue and pull request bodies and comments,
keeping the visible text for the shorthand (it becomes
`[OctoPrint#1234](https://redirect.github.com/...)`) and leaving a comment listing the
corrected addresses; `python3 tools/ci/upstream_links.py check FILE` finds the links
locally. For a one-time pass over every open issue and pull request, run `python3
tools/ci/upstream_links.py migrate` (dry run) and add `--apply` to write. Do not rewrite
links to code, commits, releases or a repository's home page: only references to one
upstream issue or pull request create backlinks.

## Before and after opening a pull request

CI is not a formatter. The `🧹 Pre-commit` job runs `prek run --all-files`, and every
rewriting hook (`ruff --fix`, `ruff-format`, `pyupgrade`, `prettier`, `djlint-reformat`,
`trailing-whitespace`, `end-of-file-fixer`) exits non-zero when it changes a file, even
when the change is purely cosmetic. A PR that was never run through the formatters
therefore fails on formatting alone.

**Before opening a PR, run the pinned formatters over the changed files:**

```bash
task pre-commit        # prek run --all-files: the exact hook set CI runs
```

If `prek` or its hook environments cannot be installed, run the same pinned tools CI
uses and commit their output before pushing:

| Tool | Version |
| --- | --- |
| `ruff check --fix` / `ruff format` | 0.12.0 |
| `pyupgrade --py311-plus` | 3.21.2 |
| `prettier` | 3.6.0 |
| `djlint --reformat` (Jinja) | 1.36.4 |
| `eslint` | 9.29.0 |
| `ty` | 0.0.84 |
| `codespell` | 2.4.1 |
| `zizmor` | 1.22.0 |
| `lessc` | 4.3.0 |

Hand-formatting is not a substitute. `djlint` collapses elements that fit on one line and
`prettier` wraps arguments its own way, so a file that "looks fine" can still be rewritten
by the hook and red the job.

**After opening a PR, wait for CI to finish:**

```bash
gh pr checks <number> --repo nicholasgower/DecaPrint --watch
```

If any check fails — a test, a hook, a build — push the correction as a follow-up commit
on the same branch and watch again. Do not leave a red PR open for review.

**If CI does not fire at all, suspect a merge conflict first.** GitHub does not run
`pull_request` workflows for a conflicted PR, so a PR with no Build/pre-commit checks is
usually `CONFLICTING`, not a runner or quota problem. Check before anything else:

```bash
gh pr view <number> --repo nicholasgower/DecaPrint --json mergeable,mergeStateStatus
```

`mergeable: "CONFLICTING"` / `mergeStateStatus: "DIRTY"` means resolve it: merge the base
branch (`dev`) into your branch (`git merge origin/dev`), resolve every conflict preserving
both sides' intent, re-run the formatters and the relevant tests, push, and confirm the PR
reports `MERGEABLE`/`CLEAN` and the checks actually appear. Only investigate other causes
(trigger rules, quotas, runner outages) once the PR is mergeable — and never treat a manual
`workflow_dispatch` run as a substitute for the PR checks, since it does not attach to the
PR and does not prove the PR can merge.

**When GitHub's testing reports a performance regression, investigate before changing
code.** The reported number is a hint, not a verdict. Establish two things first: whether
the regression comes from your change at all, and if it does, whether the cost is a
mistake you made or a price the change deliberately pays.

- **Find the path.** Read the benchmark and the code it exercises, then check whether any
  of your changed code runs on that path. If none of it does, the regression cannot be
  yours: say so with the evidence and leave the code alone.
- **Measure it yourself.** Run the same benchmark on your branch and on the parent commit,
  on one machine, with one interpreter. Check the run's calibration figure and whether
  unrelated benchmarks moved the same way; a shared runner is noisy, and a microbenchmark
  worth a microsecond is the first to show it. A spike that does not reproduce is not a
  regression.
- **Judge the cause.** A regression that reproduces is yours to fix only when it is
  demonstrable that you made a mistake — a redundant lookup, an accidental quadratic, a
  copy nobody needs, a cache that exists but is not consulted, work that moved onto a
  hot path by accident.

**Keep the cost when it is a design decision.** A feature may genuinely cost more: a
safety check, validation a bug taught you to add, a schema, an extra round trip that is
the point of the change. Keep it and pay it. Do not drop the check, weaken the feature or
trade correctness for a number to make the table green. Explain the trade-off and its
measured size in the pull request instead, and record before/after numbers in
[`docs/development/performance-audit.md`](docs/development/performance-audit.md) when the
change itself was made for performance.

Never answer a flagged regression by editing the benchmark, its tolerance, the thresholds
file or the work the benchmark measures. That hides a cost instead of accounting for it.

When the cause is not yours — noise, the runner, existing slowness — no code changes.
Record what you checked, with the numbers and the A/B comparison, in the pull request, so
the next person does not investigate it again.

## Security

Every feature gets a security audit before it lands. The rule, the risk register and the
findings log live in [`docs/security.md`](docs/security.md); read §1.1 before writing a
feature and add a row to §6 in the same change. A guard or a fix that is not written
there did not happen.

- List the surfaces the change adds: routes, parsers, uploads, sockets, subprocess
  calls, outbound requests, settings, dependencies, templates.
- Look up the current guidance for those surfaces at audit time and cite it.
- Probe the feature's own code, not only the framework defaults.
- Fix with the smallest change and add a regression test that fails without it.
- Add a finding row with its CWE, fix and test, or a `no findings` row naming the
  surfaces and sources. An empty log means nobody looked.
- A security fix may not break the plugin API: add, shim or alias, and keep
  `tests/plugin/test_api_compatibility.py` green.

`task security` runs the dependency audit and the high-severity static analysis;
`task security-audit` regenerates the surface inventory. Neither replaces the audit.

The weekly upstream sync is audited before its pull request is opened. The
`upstream-auditor` OpenCode agent writes characterization tests under
`tests/upstream_sync/`, records the security triage in `docs/security.md` §6, and
opens the sync pull request as a draft on a security finding, failing the run
until it is resolved. The gate is `.github/workflows/upstream-sync.yml`.

## UI design matches the existing interface

The web UI is OctoPrint's Bootstrap 2 front end, not a greenfield app. Before writing
markup or CSS, open the screen you are changing and the nearest existing screens, and
build with the pieces they already use.

- **Bootstrap 2, not 3/4/5.** Use the grid as it is used today: `row-fluid` with `span*`;
  `form-horizontal` with `control-group`, `control-label`, `controls` and `help-block`
  for settings and forms; `nav nav-list`, `nav nav-tabs` and `tabbable` for navigation;
  `table table-striped table-hover table-condensed` for lists. There is no `col-*`,
  `form-group` or `d-flex`, and no utility-class framework beyond Bootstrap 2's own helpers.
- **Font Awesome 6 icons.** Write `<i class="fas fa-print"></i>` (or `far` for the regular
  style), as the sidebar and dialog buttons do. Do not add new `icon-*` classes; the ones
  still in the tree are legacy and kept for compatibility.
- **Use the existing component vocabulary.** `btn-primary` for the one main action,
  `btn-danger` for destructive ones, and `btn-mini` / `btn-small` / `btn-block` for size
  and width; `text-error`, `text-warning`, `text-success` and `muted` for text states;
  `alert alert-error`, `label label-info` / `label-important`; `modal hide fade-in` with
  `modal-header` / `modal-body` / `modal-footer`; and `fas fa-spinner fa-spin` while work
  is running.
- **Author styles in LESS.** Change `src/octoprint/static/less/*.less` and its variables
  (`@octoLight`, `@octoDark`, the Bootstrap variables), then run `task update-assets`.
  Never edit a generated `static/css/*.css` by hand, and prefer an existing variable,
  semantic class or the navbar color from the appearance settings over a new hard-coded
  hex value.
- **Templates are Jinja2 plus Knockout.** Put behavior in a view model under
  `static/js/app/viewmodels/`, bind it with `data-bind`, and reuse the custom bindings in
  `static/js/app/bindings/`. Do not introduce React, Vue, Tailwind, Bootstrap 5, a second
  icon set or another CSS framework.
- **Keep strings translatable and testable.** Use `{{ _("…") }}` or `{% trans %}` in
  templates, `gettext` in JavaScript, and `|edq` / `|esq` when the text goes into an
  attribute. Add `data-test-id` to the controls a Playwright test has to find.
- **Keep it accessible.** Give each form control a matching `label for` and `id`, explain
  it with `help-block` or `title`, and keep the `role` / `aria-*` attributes on tabs and
  dialogs. CI runs axe over the login page, the core page and the settings dialog; a
  serious WCAG 2.1 A/AA violation fails the E2E suite.
- **Reuse the existing feedback helpers.** `showMessageDialog` and
  `showConfirmationDialog` from `static/js/app/helpers.js` for messages and decisions,
  and `PNotify` for transient notifications, rather than a new modal or toast library.
- **Change only the screen in front of you.** Match the surrounding spacing, wording and
  markup, and keep unrelated restyling out of the diff.

## UI changes must be looked at and shown

A diff does not show whether a template or view-model change actually renders correctly,
so a UI change is only done once someone has looked at it in a browser. Build it as
[UI design matches the existing interface](#ui-design-matches-the-existing-interface)
describes, then inspect and show it:

- Run the app and inspect the change yourself (`octoprint -b /tmp/basedir serve`), in the
  states it affects: default, empty/loading, error, permission-restricted, and on a narrow
  viewport if the layout is involved.
- `tools/dev/isolated-server.ps1` (or `.sh`) starts a throwaway instance, and
  `tools/dev/ui-shot.py` logs in, opens a named scenario and writes the PNG plus a JSON
  sidecar recording the URL, browser and viewport.
- Capture a screenshot **before** and **after** the change.
- **Repeat the inspection with the stock UI Customizer plugin enabled at its default
  settings**, as well as with the default UI. At its default `responsiveMode: true` it
  hides the original `#settings_dialog_menu`, rebuilds the tab list into its own dropdown
  menu and reparents `#settings_dialog_content`, so a change that only works in the
  default layout is not done. Include those screenshots and the result in the pull
  request as well.
- Include both screenshots in the pull request description as embedded images (upload them
  as GitHub user attachments per "Uploading screenshots to a pull request" below; do not
  commit image binaries to the repository unless the change is itself an image asset).
  Listing a local temp path does not count: reviewers cannot open it.
- State the browser and viewport used, and list any state you could not reach.
- If the UI could not be run at all, say so explicitly in the PR and do not describe the
  change as visually verified.

### Uploading screenshots to a pull request (user attachments)

GitHub has no documented REST or GraphQL endpoint for uploading images to an issue or PR,
and `gh pr create` cannot attach them, so screenshots used to be left as local paths in PR
bodies — invisible to reviewers. The endpoint behind drag-and-drop in the web UI accepts a
single authenticated request for images and video and returns a permanent
`https://github.com/user-attachments/assets/<uuid>` URL (verified against this repository
on 2026-12-10). It is undocumented and may change without notice; attachments follow the
repository's visibility. Use it directly rather than relying on `gh` alone:

1. **Authenticate as a user with push access.** `gh auth token` (an OAuth user token or a
   PAT) works; never print, echo or commit the token — read it into a variable inside the
   upload script/command only. GitHub App tokens and Actions' `GITHUB_TOKEN` are refused
   with 404. Only images and video are accepted (PNG, JPEG, GIF, WebP, SVG, MP4, MOV,
   WebM; images up to 10 MB).
2. **Get the numeric repository id:**
   `gh api repos/nicholasgower/DecaPrint --jq .id` (name the repository explicitly, as
   everywhere in this repo).
3. **POST the raw bytes** to
   `https://uploads.github.com/user-attachments/assets` with query parameters
   `name=<file name>`, `content_type=<mime type>` and `repository_id=<id>`, URL-encoded
   (e.g. `content_type=image%2Fpng`; an unencoded `+`, as in `image/svg+xml`, arrives as a
   space and is rejected). Headers: `Authorization: Bearer <token>`,
   `Accept: application/json`, and `Content-Type: <mime type>` — the last is mandatory,
   omitting it is a 400. For example:

   ```bash
   TOKEN=$(gh auth token)   # never echo it
   REPO_ID=$(gh api repos/nicholasgower/DecaPrint --jq .id)
   curl -s -X POST "https://uploads.github.com/user-attachments/assets?name=screenshot-before.png&content_type=image%2Fpng&repository_id=$REPO_ID" \
     -H "Authorization: Bearer $TOKEN" -H "Accept: application/json" \
     -H "Content-Type: image/png" --data-binary "@screenshot-before.png"
   ```

   On Windows, the equivalent is `curl.exe` with `$env:GH_TOKEN = gh auth token` set for
   the session only, or any HTTP client that sends the same request. Keep throwaway upload
   scripts outside the repository.
4. **Embed the result.** Success is `201` with
   `{"url": "https://github.com/user-attachments/assets/<uuid>"}`. A 404 means no push
   access, a wrong `repository_id`, or a non-user token; a 422 means the content type is
   not an accepted image/video type. Put `![before](<url>)` / `![after](<url>)` in the PR
   body (edit it with `gh pr edit --repo nicholasgower/DecaPrint --body-file <file>`) and
   verify with `gh pr view` that the URLs are in the stored body.
5. `gh` 2.99 and later wraps the same endpoint via `--attach` on `gh pr comment`,
   `gh pr edit` and `gh pr create`. That is fine for appending an attachment comment, but
   to place images inside an existing PR body at the right spot, use the steps above.
6. Anything that is not an image or video (PDFs, logs, archives) is rejected by this
   endpoint with 422. The only fallback is the web UI's three-step cookie flow: take the
   `user_session` cookie for github.com, extract `uploadToken` from the repository page
   HTML, `POST /upload/policies/assets`, upload the file to the returned presigned S3 URL
   (form fields in order, file last), then `PUT` the returned finalize URL. Screenshots
   never need this path.

If the endpoint stops working, say so explicitly in the PR (with the status code you got)
instead of silently falling back to local paths.

## Quick start

```bash
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -e ".[develop,plugins,docs]"
prek install                      # git hook, pre-commit compatible
octoprint serve                   # http://127.0.0.1:5000
```

`octoprint -b /tmp/basedir serve` keeps test data out of the real basedir
(`~/.octoprint`, `%APPDATA%\OctoPrint` on Windows, appdirs dir on macOS).
`octoprint serve --debug` (or `octoprint -v serve`) gives verbose logging.

When starting a test server, add `--disable-login` unless the test exercises login:
it disables all login and permission checks for anonymous clients (explicitly
authenticated clients such as API keys keep their permissions), and release builds
refuse it. The E2E suite is the exception because it tests the login flow.

[go-task](https://taskfile.dev) wraps the common commands (`task --list` for all):

| Command | Does |
| --- | --- |
| `task install-dev` | editable install with `develop,plugins,docs` extras |
| `task test-unit` | `pytest` |
| `task test-e2e` | Playwright suite (starts a server if needed) |
| `task test-qunit` | QUnit JS unit tests |
| `task pre-commit` | `prek run --all-files` (ruff, djlint, prettier, eslint, …) |
| `task docs-build` | Sphinx → `docs/_build` |
| `task babel-refresh` / `babel-compile` / `babel-bundle` | translations |
| `task update-assets` | rebuild `.css` from `.less` |
| `task hooks-offline` | run the pinned hooks without `prek` |

For a throwaway instance that keeps test data out of your real basedir:

```powershell
.\tools\dev\isolated-server.ps1 -Port 5101          # admin / test
.\tools\dev\isolated-server.ps1 -Port 5101 -Stop
```

`tools/dev/isolated-server.sh` is the equivalent on Linux/macOS.

## Layout

| Path | Contents |
| --- | --- |
| `src/octoprint/` | the application package (installed as `octoprint`, entry point `octoprint:main`) |
| `src/octoprint/server/` | Flask app, `Server` bootstrap, Tornado/SockJS, REST API, views |
| `src/octoprint/plugin/` | plugin manager, plugin info, mixin types |
| `src/octoprint/plugins/` | 22 bundled plugins (serial connector, virtual printer, benchmarker, softwareupdate, …) |
| `src/octoprint/printer/` | `PrinterInterface` and the standard printer implementation |
| `src/octoprint/filemanager/` | file manager and storage backends (`storage/common.py` = interface) |
| `src/octoprint/settings/` | `Settings` singleton, `config.yaml` handling, defaults |
| `src/octoprint/schema/` | pydantic models for config (`schema/config/`) and API payloads |
| `src/octoprint/access/` | users, groups, permissions |
| `src/octoprint/slicing/` | slicing manager; slicers are plugins |
| `src/octoprint/events.py` | event constants and the event manager |
| `src/octoprint/cli/` | Click commands (`serve`, `daemon`, `config`, `plugins`, `user`, `dev`, …) |
| `src/octoprint/static/` | LESS, JS SPA (`js/app`), JS client library (`js/app/client`), vendored libs |
| `src/octoprint/templates/` | Jinja2 templates |
| `src/octoprint/util/` | helpers; `util/comm.py` is only a deprecated shim |
| `src/octoprint_client/` | requests/websocket client for the API |
| `src/octoprint_setuptools/` | legacy plugin helpers (deprecated, ruff bans importing it) |
| `tests/` | pytest suite mirroring the package layout, plus `http_api`, `playwright`, `static/js` |
| `docs/` | Sphinx docs; `docs/api`, `docs/plugins`, `docs/development` are the useful ones |
| `translations/` | gettext sources (`.pot`, `de`) — compiled copies are bundled into the package |

## How a request is served

1. `octoprint.main()` → Click group `octoprint.cli.octo` → `serve` command.
2. `init_platform()` then `Server.run()` in `server/__init__.py`. `Server` is a large
   class whose `_setup_*` methods create the singletons (`settings`, `pluginManager`,
   `printer`, `fileManager`, `slicingManager`, `eventManager`, `userManager`, …). Those
   are module-level globals imported all over the codebase.
3. Flask `app` serves the UI (`server/views.py`, templates) and the REST API
   (`server/api/*.py`, blueprint `api` mounted at `/api`).
4. Tornado `Application` + `CustomHTTPServer` wrap the Flask WSGI app and serve SockJS
   at `/sockjs`.

REST endpoints live in `server/api/<area>.py`, are imported at the bottom of
`server/api/__init__.py`, and use `@api.route(...)` plus permission decorators from
`octoprint.access.permissions.Permissions`. API versioning uses the
`X-OctoPrint-Api-Version` header (`api_versioned` helper).

## Core source switching

`src/octoprint/__init__.py` carries `__decaprint__ = True`; upstream has no such
marker. The bundled software update plugin uses it to tell which source is running.
`src/octoprint/plugins/softwareupdate/sources.py` holds the `decaprint` and
`octoprint` profiles, selected by `checks.octoprint.source`.

Switching to OctoPrint also copies the standalone `decaprint_switch` plugin from
`src/octoprint/plugins/softwareupdate/switch_plugin/` into the basedir `plugins`
folder, so the way back survives the replacement of the `octoprint` distribution.
That plugin is not a bundled plugin: do not move it to a top-level module under
`src/octoprint/plugins/`, where it would be part of the distribution and replaced.
It is currently delivered this way because there is no published distribution yet;
`switch_plugin/README.md` documents the planned extraction into an
`OctoPrint-DecaPrintSwitch` package. Keep the plugin self-contained and on public
plugin APIs so that extraction stays mechanical.

## Native G-code backend

`rust/` holds an optional Rust implementation of the G-code analyzer, built as the
`octoprint.util._gcode_core` extension. It is an accelerator, never a requirement:

- `rust/crates/gcode-core` is the analyzer and has no Python dependency and no
  `unsafe`. `rust/crates/gcode-py` is the PyO3 binding and the only crate that knows
  about CPython.
- `src/octoprint/util/_native.py` is the **only** Python module allowed to import the
  extension; `tests/util/test_gcode_native.py` enforces that and compares both
  backends. Import it lazily — never at server startup.
- `GcodeInterpreter` stays the public API and the reference implementation. Change the
  Python interpreter first, port the change, then extend both test suites. A native
  result that differs is a bug in the native backend.
- `OCTOPRINT_GCODE_BACKEND=python|native|auto` selects the backend for debugging.
- Wheels are built by `.github/workflows/native-wheels.yml` (cibuildwheel,
  `cp311-abi3` for Linux x86-64/ARM64/ARMv7 on glibc and musl, and Windows
  x86-64/x86/ARM64). `build.yml` calls it for pull requests (four wheels), mainline and
  release (all eight); `nightly-build.yml` calls it for the nightly. macOS, armv6,
  Termux and FreeBSD stay source builds or the universal wheel.
  `python tools/ci/check_native_wheels.py wheelhouse` verifies that each wheel's tag
  matches the machine type of the binary inside it. `task native-test`,
  `task native-lint` and `task native-build` are the local commands.
- Changing the returned dict shape means bumping `API_VERSION` on both sides.
  `setup.py` builds the extension with `optional=True`, so a broken toolchain falls
  back to Python instead of failing the install.

## Settings

`settings()` is a process-wide singleton. Values are a layered chain map:
pydantic defaults → overlays → `config.yaml` in the basedir. **Defaults come from the
pydantic models**, not from a hand-written dict (`settings/__init__.py` builds them via
`Config().model_dump(by_alias=True)`), so adding a config option means adding a field
with an attribute docstring to `src/octoprint/schema/config/<section>.py`. The docs for
`config.yaml` are generated from those models (`docs/sphinxext/pydanticext.py`).

Read with `settings.get(["section", "key"])`; plugin-scoped settings go through
`PluginSettings` (`self._settings` in a `SettingsPlugin`).

## Plugins

A plugin is a module exposing `__plugin_implementation__`, `__plugin_hooks__` and
metadata (`__plugin_name__`, `__plugin_version__`, `__plugin_pythoncompat__`, …) —
see `src/octoprint/plugin/core.py` and `plugin/types.py` for the mixins
(`StartupPlugin`, `UiPlugin`, `AssetPlugin`, `TemplatePlugin`, `BlueprintPlugin`,
`SimpleApiPlugin`, `SettingsPlugin`, `EventHandlerPlugin`, `SlicerPlugin`, `MfaPlugin`,
…). Discovery is via the `octoprint.plugin` entry point, the `plugins` folder in the
basedir, and bundled modules under `octoprint.plugins.*`. Hooks are invoked with
`call_plugin(...)`.

Scaffold a plugin with `octoprint dev plugin:new`; migrate legacy packaging with
`octoprint dev plugin:migrate-to-pyproject`. Docs: `docs/plugins/`.

## Plugin API compatibility

**The OctoPrint plugin API is a hard compatibility contract.** DecaPrint is a drop-in
replacement, so a plugin written against OctoPrint must run unmodified. Never remove,
rename, reorder or incompatibly change anything a plugin can depend on. Additions are
welcome; breaking changes are not — not even with a deprecation period. The old name
stays, permanently.

The contract covers at least:

- every mixin in `octoprint.plugin` / `plugin/types.py`, its base classes, methods,
  properties and signatures (new parameters must be optional and appended);
- the public names in `octoprint.plugin` and `octoprint.plugin.core` (`Plugin`,
  `PluginInfo`, `PluginManager`, `PluginSettings`, `PluginFlags`, the exception
  types, `call_plugin`, …);
- `PluginSettings` accessors (`get`, `set_int`, `global_*`, the deprecated camelCase
  aliases, `add_overlay`, …);
- module level `__plugin_*` metadata in `ControlProperties` and the attributes of
  `PluginInfo`;
- hook names documented in `docs/plugins/hooks.rst`, including the dynamic
  `<phase>`/`<dialog>` forms, and the helper contracts plugins provide through
  `__plugin_helpers__`;
- event names in `octoprint.events.Events`, permission keys in
  `octoprint.access.permissions.Permissions`, and the `octoprint.plugin` entry point
  group;
- the JS client plugin API (`OctoPrintClient.registerPluginComponent`,
  `OctoPrint.plugins`, `getSimpleApiUrl`, `simpleApiGet`, `simpleApiCommand`,
  `getBlueprintUrl`).

Extend the frozen baseline whenever you add API. It lives in
`tests/plugin/_plugin_api_snapshot.json` and is checked by
`tests/plugin/test_api_compatibility.py`; `tests/plugin/_compat_plugins/` contains a
legacy plugin that must keep loading. The snapshot is append-only:

```bash
pytest tests/plugin/test_api_compatibility.py
python tests/plugin/test_api_compatibility.py --update   # additive only, refuses on breakage
```

`--update` refuses to run when an existing entry disappeared, changed shape or got an
incompatible signature, so a green run after `--update` proves the change was
additive. Never delete or rewrite existing snapshot entries, and never relax a test to
accept a break — fix the code or keep a compatibility shim/alias indefinitely instead.
The same guarantee applies to the JS client tests in `tests/static/js/test-client-base.js`.

## Tests

`pytest` runs `src` **and** `tests` with `--doctest-modules`, so `>>>` examples in
docstrings are executed. Outputs are compared with `octoprint.util.pp`, warnings are
errors (`filterwarnings = error`), and `src/octoprint/vendor` plus `util/comm.py` are
ignored.

- Unit tests: `tests/**/test_*.py`, mirroring the package. Fixtures live in
  `tests/util/_files/` and `tests/_fixtures/`; reusable doubles live in `tests/_fakes/`.
- Coverage: `pytest -n auto --cov=octoprint --cov-branch` locally. CI publishes
  `coverage.xml`, and `diff-cover` fails pull requests whose changed lines are not
  covered. The plan for the remaining coverage work is in
  [`docs/development/testing-roadmap.md`](docs/development/testing-roadmap.md).
- What CI runs is deliberately asymmetric. A pull request gets unit tests on
  3.11, 3.13, 3.14 and 3.15, one E2E job per browser, one HTTP/API job and the
  coverage gates on 3.11 (the interpreter OctoPi ships), and a sdist install at
  the newest end of the range; `push` only covers `dev`, `main`, `next`,
  `bugfix` and `release`, so a commit is tested once rather than once per
  event. The full five-version matrix runs on a merge to mainline, and
  docs-only changes skip CI entirely. Do not reintroduce the full matrix on
  pull requests.
- `http_api` tests are skipped by default (`-m "not http_api"`) and need a running
  server, e.g. `pytest -m http_api` against `http://127.0.0.1:5000` (see
  `tests/http_api/conftest.py` and `.github/ci/e2econfig`).
- E2E: Playwright in `tests/playwright` (`NO_SERVER` to reuse a server). The print
  job lifecycle and terminal specs run against the virtual printer. Set
  `PLAYWRIGHT_CHANNEL=chrome` to use a system Chrome when Playwright's browsers are
  not installed; `PLAYWRIGHT_PROJECT=firefox` limits a run to one browser, which is
  how CI splits the suite across two jobs.
- QUnit: `tests/static/js`, run through `node-qunit-puppeteer` locally
  (`task test-qunit`); CI runs the same pages inside the Playwright E2E job.
- Plugin API compatibility: `tests/plugin/test_api_compatibility.py` checks the frozen
  snapshot in `tests/plugin/_plugin_api_snapshot.json` and loads a legacy plugin from
  `tests/plugin/_compat_plugins/`; `tests/static/js/test-client-base.js` covers the JS
  client plugin helpers. Run it for anything touching `src/octoprint/plugin/`, hooks,
  events, permissions, plugin metadata or the JS client.

## Style and linting

`prek` (pre-commit runner) is the gate. Ruff formats and lints Python with
line length 90, double quotes, LF, `E/W/B/F/I/UP` and `TID251`; `pyupgrade` targets
3.11+; `ty` type-checks. Templates go through `djlint` (Jinja2 profile); JS/JSON/
CSS/LESS/Markdown/YAML through `prettier`; JS through `eslint`; LESS through `lessc`;
workflows through `zizmor`. Do not hand-format generated CSS or vendored code.

When `prek` cannot be installed, `python tools/ci/run-hooks.py --all-files` runs the same
pinned hook set with the pins read from `.pre-commit-config.yaml`. It exits non-zero when
a hook rewrites a file, mirroring CI, and reports `ty`, `lessc` and `zizmor` as skipped
when those tools are absent.

Python is supported on 3.11–3.15 (`requires-python = ">=3.11, <3.16"`); CI runs the
full matrix.

## Documentation for DecaPrint-exclusive API

DecaPrint adds API on top of OctoPrint's frozen API. Every documented API feature that
DecaPrint has and OctoPrint does not carries the bold label **DecaPrint exclusive**. The
rule and its examples live in
[`docs/development/documentation.rst`](docs/development/documentation.rst).

- The label covers REST endpoints, parameters, response fields and status codes, the JS
  client, events, plugin hooks, mixin methods and callbacks, and any addition to an
  existing OctoPrint API.
- A new endpoint, event, hook, callback, method or standalone section carries the label on
  its own line as the first paragraph of its description.
- A new parameter, data-model field or option added to an existing API carries the label
  at the start of its description.
- Configuration options, UI behaviour and anything OctoPrint also offers do not get the
  label. Use the label text exactly; synonyms such as "DecaPrint only" are not used.
- Add the label in the same change that adds the API. When the convention changes, bring
  the documentation of still-open pull requests in line with it as well.

## Common changes

| Change | Start at |
| --- | --- |
| New REST endpoint | `server/api/<area>.py`, import it in `server/api/__init__.py`, add a permission |
| New config option | field + docstring in `schema/config/<section>.py`, read with `settings.get` |
| New event | constant in `events.py`, fire with `eventManager().fire`, document in `docs/events/index.rst` |
| Plugin API / mixin / hook | additive only; extend the frozen snapshot and run the compatibility suite — see [Plugin API compatibility](#plugin-api-compatibility) |
| New bundled plugin | `src/octoprint/plugins/<name>/` with `__plugin_*` metadata |
| New CLI command | `src/octoprint/cli/<name>.py`, expose `cli`, register in `cli/__init__.py` |
| UI text | `{{ _("…") }}` / `gettext`, then `task babel-refresh` |
| UI change | start from the nearest existing template and view model; see [UI design matches the existing interface](#ui-design-matches-the-existing-interface) |
| JS client method | `static/js/app/client/<area>.js`, document in `docs/jsclientlib/` |
| New printer backend | implement `PrinterInterface` in `printer/`; serial comm lives in `plugins/serial_connector/serial_comm.py` |

## Gotchas

- `OctoPrint` is a **JavaScript global** (`window.OctoPrint`, `OctoPrintClient`) used
  throughout `static/js/app`. Renaming it in strings is safe; renaming the identifier
  breaks the UI. The same goes for Python API names such as `OctoPrintPlugin`.
- The UI is Bootstrap **2** markup (`span*`, `control-group`) with Font Awesome 6
  `fas` / `far` icons, not Bootstrap 4/5, and templates are server-rendered Jinja2 with
  Knockout bindings. Check the surrounding template before reaching for modern UI idioms;
  see [UI design matches the existing interface](#ui-design-matches-the-existing-interface).
- The import package and PyPI distribution are both `octoprint`/`OctoPrint`. Third-party
  plugins pin against that name, so renaming it breaks the plugin ecosystem.
- `tests/plugin/_plugin_api_snapshot.json` is a compatibility baseline, not a
  changelog. Deleting entries or regenerating it from scratch defeats the guarantee;
  `--update` never removes an entry or tightens a signature.
- Translations exist twice: sources in `translations/`, compiled runtime copies in
  `src/octoprint/translations/`. After changing strings run `babel-refresh`,
  `babel-compile` and `babel-bundle`.
- `src/octoprint/_version.py` derives the version from the git branch/tag; only release
  builds carry a generated `_static_version.py`. Branch names (`dev`, `bugfix`, `next`,
  `fix/...`) feed the version scheme — see `docs/development/versioning.rst`.
- Bundled plugins are part of the wheel but external ones (`OctoPrint-FileCheck`,
  `-FirmwareCheck`, `-PiSupport`) are PyPI dependencies in `pyproject.toml`.
- `docs/` is English prose that still points at `octoprint.org`; `README.md` is the
  project landing page and is also used as the package long description.
