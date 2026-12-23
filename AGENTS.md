# Working in this repository

DecaPrint is a fork of [OctoPrint](https://octoprint.org) (`upstream` remote), not yet renamed:
the Python package, console script, config directory, plugin API and most docs still say
`octoprint` / `OctoPrint`. Keep it that way unless a rename is explicitly requested; third-party
plugins pin that name.

The back end is Python (Flask app, Tornado/SockJS, REST API); the front end is Knockout.js with
jQuery on Bootstrap 2. Everything is driven by a plugin system.

**The plugin API is frozen.** An OctoPrint plugin must run unmodified on DecaPrint; never remove,
rename or incompatibly change anything a plugin can depend on. See
[Plugin API compatibility](#plugin-api-compatibility).

## Pull requests

- Target this fork only: `gh pr create --repo nicholasgower/DecaPrint --base dev ...` or
  `python tools/dev/open_pr.py --title ... --body-file ...`. Never open, update or comment on pull
  requests in `OctoPrint/OctoPrint`, and never `git push` to `upstream`. Check that the URL `gh`
  prints points at `github.com/nicholasgower/DecaPrint`.
- Link OctoPrint issues and pull requests through `redirect.github.com`; a bare
  `OctoPrint/OctoPrint#1234` creates an upstream backlink. Check files with
  `python tools/ci/upstream_links.py check FILE`. The rule and guard workflow are described in
  [CONTRIBUTING.md](CONTRIBUTING.md#linking-to-octoprint-issues-and-pull-requests).
- Before opening a PR run `task pre-commit` (CI runs `prek run --all-files`; rewriting hooks exit
  non-zero when they change a file). If `prek` cannot install, run
  `python tools/ci/run-hooks.py --all-files`; the pinned tool versions live in
  `.pre-commit-config.yaml`. Never hand-format generated CSS or vendored code.
- After opening a PR, run `gh pr checks <number> --repo nicholasgower/DecaPrint --watch`. Fix
  failures in follow-up commits on the same branch and watch again; do not leave a red PR.
- A compilation PR combines several approved PRs into one integration PR. Name its branch
  `compilation/...` (CI then runs the full mainline matrix instead of the reduced PR matrix) and
  follow [Compilation pull requests](docs/development/agent-workflows.md#compilation-pull-requests).
- A reported performance regression is a hint, not a verdict. Check whether your changed code is
  on the benchmark path, measure branch against parent yourself, fix real mistakes, and keep
  deliberate costs (record numbers in `docs/development/performance-audit.md`; never edit the
  benchmark or its tolerance). Full procedure:
  [Performance regression triage](docs/development/agent-workflows.md#performance-regression-triage).

## Security

Every feature gets a security audit before it lands. Read §1.1 of [docs/security.md](docs/security.md)
for the policy, risk register and findings log, and append a row to §6 in the same change.

- List the surfaces the change adds: routes, parsers, uploads, sockets, subprocess calls, outbound
  requests, settings, dependencies, templates.
- Look up current guidance for those surfaces at audit time and cite it; probe the feature's own
  code, not only framework defaults.
- Fix with the smallest change and add a regression test that fails without it. A `no findings` row
  must name the surfaces checked and the sources consulted; an empty log means nobody looked.
- A security fix may not break the plugin API: add, shim or alias, and keep
  `tests/plugin/test_api_compatibility.py` green.
- `task security` runs the dependency audit and high-severity static analysis; `task security-audit`
  regenerates the surface inventory. Neither replaces the audit.

The weekly upstream sync is audited before its pull request opens
(`.github/workflows/upstream-sync.yml`): the `upstream-auditor` agent writes characterization tests
under `tests/upstream_sync/`, records the triage in `docs/security.md` §6, and opens the sync PR as
a draft on a security finding.

## UI design matches the existing interface

The web UI is OctoPrint's Bootstrap 2 front end, not a greenfield app. Before writing markup or CSS,
open the screen you are changing and the nearest existing screens, and build with the pieces they
already use.

- **Bootstrap 2 markup.** Use `row-fluid` with `span*`; `form-horizontal` with `control-group`,
  `control-label`, `controls` and `help-block`; `nav nav-list`, `nav nav-tabs` and `tabbable`;
  `table table-striped table-hover table-condensed`. Do not use `col-*`, `form-group` or `d-flex`.
- **Font Awesome 6 icons.** Write `<i class="fas fa-print"></i>` (`far` for regular style). Do not
  add new legacy `icon-*` classes.
- **Existing component vocabulary.** `btn-primary` for the one main action, `btn-danger` for
  destructive actions, `btn-mini` / `btn-small` / `btn-block`; `text-error`, `text-warning`,
  `text-success`, `muted`; `alert alert-error`, `label label-info` / `label-important`;
  `modal hide fade-in` with `modal-header` / `modal-body` / `modal-footer`; `fas fa-spinner fa-spin`
  while work runs.
- **Author styles in LESS.** Edit `src/octoprint/static/less/*.less` (variables `@octoLight`,
  `@octoDark`, Bootstrap variables), then run `task update-assets`. Never edit generated
  `static/css/*.css` by hand; prefer existing variables, semantic classes and appearance colors over
  new hex values.
- **Templates are Jinja2 plus Knockout.** Put behavior in a view model under
  `static/js/app/viewmodels/`, bind it with `data-bind`, and reuse custom bindings in
  `static/js/app/bindings/`. Do not introduce React, Vue, Tailwind, Bootstrap 5 or another CSS or
  icon framework.
- **Keep strings translatable and testable.** Use `{{ _("…") }}` or `{% trans %}` in templates,
  `gettext` in JavaScript, and `|edq` / `|esq` in attributes. Add `data-test-id` to controls a
  Playwright test must find. After changing strings run `task babel-refresh`, `task babel-compile`
  and `task babel-bundle`: sources live in `translations/`, compiled runtime copies in
  `src/octoprint/translations/`.
- **Keep it accessible.** Give each form control a matching `label for` and `id`, explain it with
  `help-block` or `title`, and keep `role` / `aria-*` attributes on tabs and dialogs. CI runs axe
  over the login page, the core page and the settings dialog; a serious WCAG 2.1 A/AA violation
  fails the E2E suite.
- **Reuse feedback helpers.** Use `showMessageDialog` and `showConfirmationDialog` from
  `static/js/app/helpers.js`, and `PNotify` for transient notifications, rather than a new modal or
  toast library.
- **Change only the screen in front of you.** Match surrounding spacing, wording and markup; keep
  unrelated restyling out of the diff.

## UI changes must be looked at and shown

A diff does not show whether a template or view-model change renders correctly, so a UI change is
only done once someone has looked at it in a browser.

- Start a throwaway instance with `tools/dev/isolated-server.ps1 -Port 5101` (`.sh` on Linux/macOS)
  or `octoprint -b /tmp/basedir serve`, and inspect the states affected: default, empty/loading,
  error, permission-restricted, and a narrow viewport if layout changes. `tools/dev/ui-shot.py`
  captures a named scenario as PNG plus a JSON sidecar (URL, browser, viewport).
- Capture screenshots **before** and **after** the change. Repeat with the stock UI Customizer
  plugin enabled at its default settings: `responsiveMode: true` hides the original
  `#settings_dialog_menu`, rebuilds the tab list into its own dropdown and reparents
  `#settings_dialog_content`, so a default-UI-only check is not enough.
- Put the screenshots in the pull request description as embedded images, not local paths. Upload
  them with `python tools/dev/pr_attach.py before.png after.png` and paste the Markdown it prints,
  or add `--pr <number>` to insert them into an existing PR. Do not commit image binaries unless the
  change is itself an image asset. Details:
  [Screenshots and pull requests](docs/development/agent-workflows.md#screenshots-and-pull-requests).
- State the browser and viewport used and list any state you could not reach. If the UI could not be
  run at all, say so explicitly and do not describe the change as visually verified.

## Quick start

```bash
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -e ".[develop,plugins,docs]"
prek install                      # git hook, pre-commit compatible
octoprint serve                   # http://127.0.0.1:5000
```

`octoprint -b /tmp/basedir serve` (any temp path) keeps test data out of the real basedir;
`--debug` or `-v` gives verbose logging. Add `--disable-login` when starting a test server unless
the test exercises login: it disables login and permission checks for anonymous clients (release
builds refuse it); E2E is the exception because it tests the login flow. Run `task --list` for all
tasks. More setup detail is in [docs/development/environment.md](docs/development/environment.md).

## Orientation

`docs/development/agent-workflows.md` maps the package layout and request flow. Common starting
points:

| Change | Start at |
| --- | --- |
| New REST endpoint | `server/api/<area>.py`, import it in `server/api/__init__.py`, add a permission |
| New config option | field + docstring in `schema/config/<section>.py`, read with `settings.get` |
| New event | constant in `events.py`, fire with `eventManager().fire`, document in `docs/events/index.rst` |
| Plugin API / mixin / hook | additive only; extend the frozen snapshot and run the compatibility suite — see [Plugin API compatibility](#plugin-api-compatibility) |
| New bundled plugin | `src/octoprint/plugins/<name>/` with `__plugin_*` metadata |
| New CLI command | `src/octoprint/cli/<name>.py`, expose `cli`, register in `cli/__init__.py` |
| UI text | `{{ _("…") }}` / `gettext`, then `task babel-refresh` |
| UI change | start from the nearest existing template and view model — see [UI design matches the existing interface](#ui-design-matches-the-existing-interface) |
| JS client method | `static/js/app/client/<area>.js`, document in `docs/jsclientlib/` |
| New printer backend | implement `PrinterInterface` in `printer/`; serial comm lives in `plugins/serial_connector/serial_comm.py` |

## Core source switching

`src/octoprint/__init__.py` sets `__decaprint__ = True` (upstream has no such marker);
`src/octoprint/plugins/softwareupdate/sources.py` holds the `decaprint` and `octoprint` profiles,
selected by `checks.octoprint.source`. Switching to OctoPrint also copies the standalone
`decaprint_switch` plugin from `plugins/softwareupdate/switch_plugin/` into the basedir `plugins`
folder. It is deliberately not a bundled plugin: do not move it under top-level
`src/octoprint/plugins/`, where the distribution would replace it. Keep it self-contained and on
public plugin APIs so it can be extracted; see its `README.md`.

The publishable `OctoPrint-DecaPrintSwitch` distribution lives in
`standalone/decaprint_switch/` with its own `pyproject.toml`, `src/` layout and assets. It
duplicates the plugin sources on purpose until that extraction is done, so keep the two copies
identical.

## Native G-code backend

`blood/` holds the optional accelerator (`octoprint.util._gcode_blood`), written in Blood and never
a requirement. It replaces the Rust analyzer on this experimental branch. Build, wheel and platform
details are in [docs/development/native-gcode.md](docs/development/native-gcode.md).

- `blood/gcode_core` is the analyzer (no FFI, no capabilities); `blood/gcode_ffi` is its C ABI, and
  `src/octoprint/util/_gcode_blood.py` the `ctypes` binding.
- `src/octoprint/util/_native.py` is the **only** Python module allowed to import the binding,
  and it imports lazily, never at server startup. `tests/util/test_gcode_native.py` enforces that
  and compares both backends.
- `GcodeInterpreter` stays the public API and reference implementation: change the Python
  interpreter first, port the change, extend both suites. A native result that differs is a bug in
  the native backend.
- Changing the returned dict shape requires bumping `API_VERSION` on both sides. A missing Blood
  toolchain falls back to the Python backend instead of failing the install.
- `OCTOPRINT_GCODE_BACKEND=python|native|auto` selects the backend for debugging; `task native-test`,
  `task native-lint` and `task native-build` are the local commands.

## Settings

`settings()` is a process-wide singleton layered pydantic defaults → overlays → `config.yaml` in
the basedir. **Defaults come from the pydantic models**, not a hand-written dict: add a config
option as a field with an attribute docstring in `src/octoprint/schema/config/<section>.py`. The
config documentation is generated from those models (`docs/sphinxext/pydanticext.py`). Read with
`settings.get(["section", "key"])`; plugin-scoped settings go through `PluginSettings`
(`self._settings` in a `SettingsPlugin`).

## Plugins

A plugin is a module exposing `__plugin_implementation__`, `__plugin_hooks__` and metadata
(`__plugin_name__`, `__plugin_version__`, `__plugin_pythoncompat__`, …); see
`src/octoprint/plugin/core.py` and `plugin/types.py` for the mixins. Discovery uses the
`octoprint.plugin` entry point, the basedir `plugins` folder, and bundled modules under
`octoprint.plugins.*`. Hooks are invoked with `call_plugin(...)`. Scaffold a plugin with
`octoprint dev plugin:new`; migrate legacy packaging with
`octoprint dev plugin:migrate-to-pyproject`. Docs: `docs/plugins/`.

## Plugin API compatibility

The OctoPrint plugin API is a hard compatibility contract: a plugin written against OctoPrint must
run unmodified on DecaPrint. Never remove, rename, reorder or incompatibly change anything a plugin
can depend on. Additions are welcome; breaking changes are not, even with a deprecation period —
keep the old name permanently.

The contract covers `octoprint.plugin`, `plugin/core.py` and `plugin/types.py`: mixins, base
classes, methods, properties and signatures (new parameters optional and appended), public names,
`PluginSettings` accessors (including deprecated camelCase aliases), `__plugin_*` metadata and
`PluginInfo` attributes, hooks in `docs/plugins/hooks.rst` (including dynamic `<phase>` /
`<dialog>` forms and `__plugin_helpers__`), `Events`, `Permissions`, the `octoprint.plugin` entry
point group, and the JS client plugin API (`OctoPrintClient.registerPluginComponent`,
`OctoPrint.plugins`, `getSimpleApiUrl`, `simpleApiGet`, `simpleApiCommand`, `getBlueprintUrl`).

The frozen baseline is `tests/plugin/_plugin_api_snapshot.json`, checked by
`tests/plugin/test_api_compatibility.py`; `tests/plugin/_compat_plugins/` holds a legacy plugin
that must keep loading. Extend the snapshot whenever you add API:

```bash
pytest tests/plugin/test_api_compatibility.py
python tests/plugin/test_api_compatibility.py --update   # additive only; refuses breakage
```

Never delete or rewrite snapshot entries or relax a test to accept a break; fix the code or keep a
shim/alias indefinitely. The JS client contract is covered by
`tests/static/js/test-client-base.js`.

## Tests

`pytest` runs `src` **and** `tests` with `--doctest-modules`, so `>>>` examples in docstrings are
executed. Compare outputs with `octoprint.util.pp`; warnings are errors
(`filterwarnings = error`); `src/octoprint/vendor` and `util/comm.py` are ignored.

- Unit tests live under `tests/**/test_*.py` and mirror the package. Fixtures are in
  `tests/util/_files/` and `tests/_fixtures/`; reusable doubles are in `tests/_fakes/`.
- Coverage locally: `pytest -n auto --cov=octoprint --cov-branch`. CI's `diff-cover` fails PRs
  whose changed lines are uncovered; remaining plan: `docs/development/testing-roadmap.md`.
- The PR suite is deliberately asymmetric: unit tests run on 3.11, 3.13, 3.14 and 3.15, with two
  E2E shards per browser, HTTP/API and coverage on 3.11 and a sdist install on the newest
  interpreter; the full matrix runs on mainline merges and compilation PRs (`compilation/...`
  branches). Do not reintroduce the full matrix on ordinary pull requests.
- `http_api` tests are skipped by default; run `pytest -m http_api` against a running server (see
  `tests/http_api/conftest.py` and `.github/ci/e2econfig`).
- Hardware tests live in `tests/hardware/` and are excluded by default (`hardware` marker). Run
  `pytest -m hardware` only on the configured bench; setup, environment variables and safety rules
  are in `docs/development/hardware-bench.md`. Recorded serial traces and their sanitization rules
  are in `tests/_fixtures/serial/README.md`; the bench schedule and release gate are described in
  `docs/development/hardware-testing-roadmap.md`.
- E2E: Playwright in `tests/playwright` (`NO_SERVER` reuses a server); print lifecycle and terminal
  specs run against the virtual printer. `PLAYWRIGHT_CHANNEL=chrome` uses system Chrome;
  `PLAYWRIGHT_PROJECT=firefox` limits a run to one browser. `PLAYWRIGHT_SHARD=1/2` runs one half of
  the suite; Playwright shards whole spec files, so a spec never runs in both halves.
- QUnit: `task test-qunit` runs `tests/static/js`; CI runs the same pages in the Playwright E2E job.
- Anything touching `src/octoprint/plugin/`, hooks, events, permissions, plugin metadata or the JS
  client requires the compatibility suite under [Plugin API compatibility](#plugin-api-compatibility).

## Style and linting

`prek` (`.pre-commit-config.yaml`) is the gate; CI runs `prek run --all-files`. Ruff uses line
length 90, double quotes, LF, rules `E/W/B/F/I/UP` and `TID251`; `pyupgrade` targets 3.11+; `ty`
type-checks. Templates go through `djlint` (Jinja2 profile); JS/JSON/CSS/LESS/Markdown/YAML
through `prettier`; JS through `eslint`; LESS through `lessc`; workflows through `zizmor`. Do not
hand-format generated CSS or vendored code. Offline fallback:
`python tools/ci/run-hooks.py --all-files` uses the same pins from `.pre-commit-config.yaml`, exits
non-zero when a hook rewrites a file, and reports absent `ty`, `lessc` and `zizmor` as skipped.
Python 3.11–3.15 is supported (`requires-python = ">=3.11, <3.16"`).

## Documentation for DecaPrint-exclusive API

Every documented API feature that DecaPrint has and OctoPrint does not carries the bold label
**DecaPrint exclusive**. The rule and examples live in
[docs/development/documentation.rst](docs/development/documentation.rst).

- A new endpoint, event, hook, callback, method or standalone section carries the label on its own
  line as the first paragraph of its description.
- A new parameter, data-model field or option added to an existing API carries the label at the
  start of its description.
- The label covers REST endpoints, parameters, response fields and status codes, the JS client,
  events, plugin hooks, mixin methods and callbacks, and additions to existing OctoPrint APIs.
  Configuration options, UI behaviour and anything OctoPrint also offers do not get the label.
- Add the label in the same change that adds the API, and use the exact text; synonyms such as
  "DecaPrint only" are not used.

## Gotchas

- `OctoPrint` is a **JavaScript global** (`window.OctoPrint`, `OctoPrintClient`) used throughout
  `static/js/app`. Renaming it in strings is safe; renaming the identifier breaks the UI. The same
  applies to Python API names such as `OctoPrintPlugin`.
