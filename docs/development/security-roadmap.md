# Security audit policy and log

Status: complete; the cadence continues · Last reviewed: 2026-12-08

This document plans a standing security practice for DecaPrint: every feature is
probed for the failure modes that apply to it, the probe is recorded, and the
finding is fixed with a regression test before the change lands. It also plans the
record itself — a risk register, a findings log, the accepted risks, and the sources
behind each verdict — so that "reviewed and clean" is distinguishable from "never
looked at".

The model is the sibling Django project `contra-staffing-helper`, whose
`docs/security.md` runs exactly this convention and has been through several rounds
of it. This roadmap adapts that convention to a Flask/Tornado application that drives
physical hardware and loads third-party code in-process, and maps the surfaces that
are specific to this fork.

It is a plan, not a schedule. Each phase is a shippable series of pull requests.

All four phases landed on 2026-12-08:

- **Phase 0:** the record in [`docs/security.md`](../security.md), the generated
  surface inventory, and `task security-audit`.
- **Phase 1:** a blocking `pip-audit` and high-severity bandit gate in
  [`.github/workflows/security.yml`](../../.github/workflows/security.yml), a weekly
  schedule, Dependabot for pip/npm/actions, and the vendored front-end manifest. The
  scan found 14 advisories in tornado 6.5.10 and zeroconf 0.148.0; the pins moved to
  6.6.1 and 0.149.16 and the scan is clean.
- **Phase 2:** the first pass fixed V1-V4 and reviewed the unguarded routes; the
  completion pass added V6 (dependency advisories) and V7 (physical safety), so every
  register row has a verdict.
- **Phase 3:** the standing rule is in `AGENTS.md`, the PR template and
  `CONTRIBUTING.md`, with the record as the authority.
- **Phase 4:** the weekly scan and the cadence in `docs/security.md` §5 are the
  ongoing work.

## Why this exists

Before this roadmap, the project had no security document and no security step in the
workflow: no record of which failure modes were considered for a feature, no register
of accepted risk, and no CI job that ran a dependency or static-analysis scan. The
`🧹 Pre-commit` job ran formatters, linters and `zizmor`; nothing looked for a known
vulnerable dependency or a new `subprocess(..., shell=True)`.

That was a gap because this application is not a brochure site:

- It actuates heaters, motors and a tool head. Integrity of the command path is a
  physical-safety property, not only a data property.
- It loads third-party plugins as Python in the same process. A plugin install is
  arbitrary code execution as the OctoPrint user, by design.
- It accepts files (G-code, timelapse video, plugin archives, settings backups),
  streams a webcam, runs system commands from event subscriptions, and talks to
  cloud slicers and update servers.
- It is commonly reachable from a LAN with no TLS, and often exposed through a
  home router or a tunnel.

The code is inherited from upstream. That means most of these surfaces already
exist and have been reviewed by upstream, but this fork owns every change it makes
on top, and the fork also inherits a snapshot that ages with each upstream sync.
The policy below therefore has two jobs: audit what we write, and triage what we
inherit.

## What "done" means for a feature

A feature is not finished when the tests pass. It is finished when:

1. the surfaces it adds are listed (routes, forms, parsers, uploads, sockets,
   subprocess calls, outbound requests, settings, dependencies, templates);
2. the current guidance for those surfaces was looked up at audit time and cited;
3. the feature's own code was read end to end against that guidance, not only the
   framework defaults;
4. every finding has a fix and a regression test, and every authorization finding
   also has an unauthenticated / wrong-role / cross-object test;
5. a row is written in `docs/security.md` in the same change — a finding row, or a
   `no findings` row naming the surfaces and sources;
6. if the research changed a verdict in the risk register, that row and its source
   list were updated too.

CI cannot replace this. `pip-audit` and a static analyser know settings, advisories
and known patterns; they do not know what the route just added is allowed to do.

## Scope

In scope:

- `src/octoprint/` — the application, the REST API, the SockJS layer, the plugin
  manager, access control, file storage, timelapse, slicing, settings.
- `src/octoprint/plugins/` — the bundled plugins, which ship in the wheel and are
  part of the product.
- `src/octoprint/static/` and the templates — the first-party front end.
- The build, CI and release path — workflows, pinned actions, the wheel.
- This documentation set, including the plugin API contract.

Out of scope, and stated as such in the record:

- **Third-party plugin code.** It runs in-process with full privileges. The policy
  audits the API a plugin consumes (its default permissions, its template escape
  mode, its SimpleApiPlugin auth) but cannot sandbox the plugin. The record says this
  plainly instead of implying a guarantee.
- **The host and the network.** OS hardening, disk encryption, firewall, and whether
  the device is reachable from the internet are deployment decisions. The record can
  document the assumptions and the owner action, not enforce them.
- **Printer firmware and the serial protocol's own trust model.**

## Assets, actors and trust boundaries

This is the section that keeps an audit honest: it names what the attacker wants
before naming the bug. The first pass fills it in `docs/security.md`.

### Assets

- Physical actuation: heater and motion commands, print start/cancel, and the G-code
  that reaches the printer.
- Files: uploaded G-code, thumbnails, timelapse video, and the storage backends that
  hold them.
- The camera stream and the credentials behind a protected webcam URL.
- Credentials in `config.yaml`: API keys, app keys, cloud slicer tokens, plugin
  secrets, and the webcam password.
- User accounts, roles and permissions (admin, operator, user, guest, read-only).
- Plugin install authority, which is code execution.
- System command subscriptions, which are shell execution.
- The software-update and plugin-repository path, which decides what code ships.
- The audit-adjacent artefacts: logs, backups, and the settings archive used to move
  an installation.

### Actors and trust boundaries

| Actor | Credential | Can reach | Trust boundary |
| --- | --- | --- | --- |
| LAN client | none, unless the server forces login | whatever the guest/read-only role exposes, the login page, the recovery page | Untrusted input on every field and URL. Its network position is not a credential. |
| Yes/No and basic-auth covered client (`trust` settings) | source address or HTTP Basic | the UI without an interactive login | The source address is the credential; a reverse proxy that rewrites the address changes who is inside it. |
| Authenticated user | session cookie or API key | their role's permissions | Same input surface; the session cookie and the API key are separate credentials with separate revocation. |
| API client | `X-Api-Key` or an app key/session pair | the REST API and SockJS | Bearer only; must not fall back to a cookie session. App keys are minted for one client and one user. |
| Reverse-proxy authenticated client | proxy header, when configured | the UI as one user | Trusted only if the proxy strips the header from the outside and the app is bound to loopback. |
| Plugin code | none; in-process | everything the OctoPrint user can do | Trusted by installation, not by review. The plugin API is the boundary the policy can harden. |
| Plugin repository, PyPI, update servers | TLS | code that gets installed | External supply chain. Pinning, review and advisory tracking are the controls. |
| Webcam server | local process or a configured URL | the MJPEG stream | A local process outside the app; the app proxies it and must not become an SSRF relay for it. |
| Printer firmware / serial | USB or network | the machine | Trusted for motion; it executes what the app sends, so the command path is part of the safety story. |
| Operator / host | shell on the device | `config.yaml`, the database, logs, backups | Outside the app. The record states that the app does not encrypt at rest. |

The boundaries that matter most: LAN → actuation, guest → operator action, user →
admin, API key → session, plugin → core, internet → update path, and the
unauthenticated → authenticated transition (login, recovery, app-key minting).

## Risk catalogue

This is the starting list the first audit works through. It is deliberately
DecaPrint-shaped rather than a generic OWASP table: each row names the place in this
codebase where the failure would live. Verdicts (`Mitigated`, `Found, fixed`,
`Accepted`, `Not applicable`) are filled in `docs/security.md` by the audit, not
here.

| # | Risk | Where it lives here | First pass checks |
| --- | --- | --- | --- |
| 1 | Session and login | `server/__init__.py`, `server/util/flask.py`, `access/` | Cookie flags, session lifetime, login rate limiting, remember-me, recovery mode |
| 2 | API authentication | `server/api/__init__.py`, `server/util/flask.py` | API key comparison, app-key minting, no cookie fallback on bearer routes |
| 3 | Authorization coverage | every `@api.route`, `octoprint/access/permissions.py` | Every route has a permission decorator or a documented public reason; role boundaries per route |
| 4 | CSRF and CORS | `server/__init__.py`, `server/util/tornado.py`, templates | CSRF token on every mutation, CORS origin handling, `X-Frame-Options` |
| 5 | Plugin API boundary | `plugin/types.py`, `plugin/core.py`, `server/views/` | Blueprint auth, SimpleApiPlugin protection, plugin template autoescape, hook argument trust |
| 6 | Template and DOM XSS | `templates/`, `static/js/app/`, `html-sanitizer`, Markdown | Autoescape, `\|safe`, Knockout `html:` bindings, sanitizer configuration, plugin template escape mode |
| 7 | Upload handling | `server/api/files.py`, `plugins/pluginmanager/`, `plugins/softwareupdate/`, `server/views/` | Size caps, content-type checks, archive extraction (zip slip), temp-file handling |
| 8 | Path traversal and file serving | `filemanager/`, `server/api/files.py`, `timelapse.py`, `server/views/` | Path normalisation, storage back-end differences, generated filenames, range requests |
| 9 | Command execution | `events.py`, system command subscriptions, `plugins/softwareupdate/`, `util/` | `shell=True`, `sarge`, argument quoting, who may define a command, working directory |
| 10 | SSRF and outbound requests | `plugins/pluginmanager/`, `plugins/softwareupdate/`, `slicing/`, webcam proxy | Fixed hosts, redirect handling, timeouts, size caps, no user URL becomes a fetch |
| 11 | Supply chain | `pyproject.toml`, `plugins/pluginmanager/`, `static/js/lib/`, `.github/workflows/` | Advisory scans, pinned actions, plugin install sources, vendored JS versions |
| 12 | Secrets at rest and in logs | `settings/`, `config.yaml`, `server/`, logging setup | File permissions, secret masking in logs and API responses, backup contents |
| 13 | Transport assumptions | `server/__init__.py`, docs | TLS termination, proxy header trust, HSTS absent by default, mixed-content behaviour |
| 14 | Denial of service | upload paths, G-code analysis, SockJS, timelapse | Request caps, parser limits, message rate, worker exhaustion |
| 15 | Error disclosure | `server/views/`, `server/api/`, error handlers | Stack traces, debug mode, API errors as JSON, 404 vs 403 distinctions |
| 16 | Physical safety | `printer/`, `plugins/serial_connector/`, job control | Command injection into the G-code stream, heater/temperature bounds, cancel semantics, firmware error handling |
| 17 | Inherited drift | `upstream` syncs | Each sync is triaged; new upstream surfaces enter the register |
| 18 | Security fix vs plugin API | `plugin/`, `tests/plugin/_plugin_api_snapshot.json` | A fix may not break a plugin; add, shim or alias instead |

## Method: the standing rule

The audit belongs to whoever wrote the feature and runs before the change lands.

1. **List the surfaces.** Routes, views, forms, JSON endpoints, templates and
   partials, parsers, services, sockets, uploads, subprocess calls, outbound
   requests, settings, storage, and any new dependency. A change that adds only copy
   or a static template still gets a short `no findings` row.
2. **Research current guidance at audit time.** Cite what was used: the current OWASP
   Top 10 and CWE Top 25, the OWASP cheat sheet for each surface, Flask/Werkzeug and
   Tornado security notes, the Python security advisories, and the documentation of
   any new dependency. The reading list in the record is a starting point, not the
   whole search; a source list that never changes means nobody looked.
3. **Probe the feature's own code.** Read each new path end to end: where input
   enters, what validates it, which permission check runs before the object is
   fetched, what the value is interpolated into, and what it can cause to be
   fetched, written, executed, or returned.
4. **Fix, then test.** The smallest fix and a regression test that fails without it.
   An authorization finding also gets the boundary test: unauthenticated, wrong role,
   and cross-object.
5. **Record it in the same change.** One row per finding or hardening, with its CWE,
   fix and test, or a `no findings` row naming surfaces, sources and the tests that
   now pin the behaviour. History is appended, never rewritten; a later audit that
   supersedes a row adds its own and says why.
6. **Feed the document back.** If the research changes a verdict, update the risk
   row and add the source. If it finds a failure mode the catalogue lacks, add a row.

Two DecaPrint-specific constraints apply on top:

- **The plugin API is frozen.** A security fix must not remove, rename or
  incompatibly change anything a plugin can depend on. Compatibility shims and
  aliases stay indefinitely. When a fix has to change plugin-visible behaviour, the
  record says how the plugin contract is preserved, and the compatibility suite must
  stay green.
- **Inherited code is triaged, not assumed.** An upstream sync is a change to this
  fork. Its security surface is triaged in the sync pull request (or an immediate
  follow-up) and any new route, plugin boundary, or dependency gets a row.

## Where the record lives

`docs/security.md` is the definitive record. The other documents own their details;
when a change to one changes a control, the matching row is updated in the same
change.

| Document | Authoritative for |
| --- | --- |
| `docs/security.md` | the audit convention, the risk register, the findings log, accepted risk, and the source list |
| `AGENTS.md` | the non-negotiable rule an agent must not skip; points at the record |
| `CONTRIBUTING.md` | the human contributor's version of the same checklist |
| `.github/PULL_REQUEST_TEMPLATE.md` | the checklist item that makes the audit visible in review |
| `docs/api/authentication.rst` | API keys, app keys, and the bearer rule |
| `docs/plugins/` | the plugin contract the audit must not break |
| `tests/security/` | the executable regressions for the findings |

## Proposed record format

The record follows the shape proven in `contra-staffing-helper/docs/security.md`:
scope and method, assets and trust boundaries, a risk register with verdicts and
sources, accepted risk, operational notes, and an append-only findings log. A finding
row looks like this:

```markdown
| V7 | 2026-12-08 | Found, fixed | File upload (`server/api/files.py`) | A crafted filename reached the storage path before validation. | [CWE-22](https://cwe.mitre.org/data/definitions/22.html) | Normalise and reject traversal in the storage layer before the write. | `tests/security/test_uploads.py::test_a_traversal_filename_is_refused` |
| V8 | 2026-12-08 | No findings | Plugin repository cache (`plugins/pluginmanager/`) | Checked the cache read/write, the JSON parse, and the entry mapping. Sources: OWASP SSRF Prevention, CWE-918, CWE-502. | — | — | `tests/security/test_plugin_repo.py` |
```

`Kind` is `Found, fixed` (a real hole closed by the audit), `Hardened` (no exploit
shown, a guard added), or `No findings`. IDs are append-only. A fixed finding is
never deleted.

## Measurement: the baseline

Numbers from the tree at the time of writing, as the starting point for the
inventory. They are counts, not coverage.

| Measure | Value |
| --- | --- |
| REST API route declarations (`@api.route`) | 84 |
| Bundled plugins | 21 |
| `subprocess` / `sarge` call sites under `src/octoprint` | ~30 |
| Security jobs in CI | 1 (security, high-severity and dependency audit) |
| Security documents | 1 (`docs/security.md`) plus the generated inventory |
| Dependency scan (pip) | pip-audit in CI and weekly; Dependabot opens update PRs |
| Dependency scan (npm, dev only) | Dependabot opens weekly update PRs |
| Static-analysis security rules (ruff `S`, bandit) | not enabled |
| Vendored front-end libraries | 25 top-level entries in `tools/security/vendored.json` |
| Scheduled re-audit | none |

The target is not "zero findings"; it is that every one of these has a named owner,
a check that runs, or an accepted-risk row with a reason.

## Phases

### Phase 0 — skeleton, inventory, and the first register (2-3 days)

**Goal:** make the record exist and make the surface visible.

Work:

- Create `docs/security.md` with the sections described above: scope and method,
  assets and trust boundaries, the risk register (rows from the catalogue, verdicts
  marked `under review`), accepted risk, operational notes, an empty findings log,
  and the source reading list.
- Link this roadmap and the record from `docs/development/index.rst` and the docs
  index where appropriate.
- Add `tools/security/inventory.py`: a stdlib-only script that walks `src/octoprint`
  and reports, for review:
  - every `@api.route` / blueprint route with its permission decorator(s) or none;
  - every SockJS message handler;
  - every `subprocess`, `sarge`, `Popen` and `shell=True` site;
  - every `request.files` / upload site;
  - every outbound HTTP call site (requests, urllib, httpx);
  - every `|safe`, `Markup(`, and `html:` binding in templates and JS.
  It writes `docs/security-inventory.md`, and the output is reviewed into the register
  by hand.
- Add `task security-audit` that runs the inventory and prints the record's checklist.

Acceptance: `docs/security.md` exists and is linked; the inventory runs locally and in
CI without network; a route that no one has classified is visible in the report.

### Phase 1 — the automated floor (2-3 days)

**Goal:** catch what a machine can catch, so the human audit starts from a clean base.

Work:

- Add `.github/workflows/security.yml` as a reusable workflow called from `build.yml`
  alongside `unit-tests.yml`, on Python 3.12 only:
  - `pip-audit` against the installed environment, failing on a known
    vulnerability in a direct or transitive dependency;
  - `bandit -r src/octoprint` with a reviewed configuration, or ruff's `S` rules if
    that proves to cover the same ground with no second tool — decide once and
    record why;
  - `zizmor` already runs through pre-commit; keep the workflow check non-duplicated.
- Add a weekly schedule to that workflow (or a separate `security-schedule.yml`, as
  `mutation.yml` does for its quarterly baseline) that re-runs the same scans against
  the current dependency resolution and opens or updates an issue on failure.
- Extend `.github/dependabot.yml` with grouped `pip` and `npm` (the Playwright
  package) updates, alongside the existing `github-actions` entry.
- Evaluate `eslint-plugin-no-unsanitized` for `src/octoprint/static/js/app`; if it is
  too noisy against Knockout, record the decision and the alternative (a review
  checklist item).
- Pin or manifest the vendored front-end libraries (`static/js/lib`, `static/vendor`)
  with versions and upstream sources, so an audit can name what is shipped.
- Add `task security` that runs the local scans in one command.

Acceptance: the job reds on a deliberately vulnerable pin; a clean run finishes in
under three minutes; no scan output contains a secret; the decision on bandit vs
ruff `S` is written in the record.

### Phase 2 — the initial audit (10-15 days)

**Goal:** the equivalent of the reference project's first review: walk the whole
product surface once and leave a verdict for every catalogue row.

Work, in this order:

1. **Authorization sweep.** For every API route and blueprint route, record the
   permission decorator or the public reason; add a coverage test
   (`tests/security/test_route_coverage.py`) that fails when a route is added
   without an entry in the reviewed manifest. Then test the boundaries: anonymous,
   guest, user, operator, admin, and cross-object for every object route.
2. **Authentication and sessions.** API keys, app keys, session cookies, the
   trust/basic-auth path, login rate limiting, recovery mode.
3. **The plugin boundary.** Blueprint auth defaults, SimpleApiPlugin protection,
   template autoescape, hook argument trust, and the plugin repository install path
   (zip handling, pip arguments, source validation).
4. **Files and paths.** Uploads, downloads, range requests, timelapse, thumbnail
   generation, storage back ends, archive extraction.
5. **Command execution.** System command subscriptions, `shell=True`, argument
   quoting, who can define a command, the software-update path.
6. **Network and secrets.** Outbound requests, fixed hosts, redirects, timeouts,
   `config.yaml` permissions, secret masking in logs and API responses.
7. **Rendering.** Template autoescape, `|safe`, Knockout bindings, Markdown and the
   HTML sanitizer, plugin templates.
8. **Resilience.** Upload and parser limits, SockJS flooding, error pages, debug
   mode.
9. **Transport.** What the app assumes about TLS, the proxy headers it trusts, and
   what it exposes on a LAN.

Every fix lands as its own commit with its regression test, and every row is written
in the same change. Findings that are real but out of scope for a fix become
accepted-risk rows with an owner action.

Acceptance: every catalogue row has a verdict; every `Found, fixed` row has a test;
`tests/security/` runs in the normal suite and is fast; the route manifest cannot
silently lose an entry.

### Phase 3 — make it standing (2-3 days)

**Goal:** the policy survives the people who wrote it.

Work:

- Add a **Security** section to `AGENTS.md`: the six steps, the record location, the
  frozen-plugin-API constraint, and the rule that a finding without a test is
  unfinished. This is the file every agent and contributor reads first.
- Add the audit item to `.github/PULL_REQUEST_TEMPLATE.md`: "If this adds a route,
  parser, upload, subprocess call, outbound request, setting, or dependency, it has a
  row in `docs/security.md`."
- Add the human version to `CONTRIBUTING.md` with a link to the record.
- Add the record and the roadmap to the docs toctree and the docs landing page.
- Run the policy on the next few features for real, and fix the friction it exposes
  (for example: the inventory report too noisy, or the row format too heavy for a
  copy change).

Acceptance: a pull request that adds a route without a permission or a row is
visibly incomplete against the template; the plugin compatibility suite stays green;
the next feature's audit is a routine step, not a project.

### Phase 4 — cadence (ongoing)

**Goal:** the record ages well.

Work:

- Weekly: dependency and workflow scans (Phase 1).
- Monthly: re-read the risk register against the OWASP Top 10 / CWE Top 25 current
  release and the Python/Flask/Werkzeug/Tornado advisory feeds; update sources.
- Per upstream sync: triage new routes, plugin boundaries and dependencies; add rows.
- Per release: re-run the initial audit's authorization sweep at least once against
  the release tree, and publish the result in the record.
- On a disclosed vulnerability that affects us: a short incident note in the record
  (what, affected versions, fix, test) and a release note.

## Risks and mitigations

| Risk | Mitigation |
| --- | --- |
| The record becomes a stale document nobody reads | The standing rule puts a row in the same PR as the code; CI reports inventory drift |
| The audit is too heavy for a small change | The method scales: a copy change gets a short `no findings` row; only the surfaces listed in step 1 get the full pass |
| A security fix breaks a third-party plugin | The plugin API is frozen; fixes add, shim or alias, and the compatibility suite gates it |
| Upstream syncs silently widen the surface | Every sync PR is triaged; the route manifest makes a new route visible |
| Automated scans give false confidence | The record states what each scan does and does not cover; the human pass is still required |
| Dependency ranges make a scan unrepresentative | Decide the lock-file question once (open question below) and document the answer |
| Secrets appear in scan output | Scans run against metadata, not values; any tool that echoes environment values is configured or dropped |

## Open questions

- **Lock file or ranges?** Decided: keep ranges for now. The Security workflow runs
  `pip-audit` against the environment CI resolves, so the audit covers what actually
  installs there. Revisit if reproducibility across resolutions becomes a problem.
- **Bandit or ruff `S`?** Decided: bandit, high severity blocking. `ruff --select S`
  reported 127 findings across rules that include non-security `assert` usage; the
  bandit high-severity gate is narrow and meaningful, and medium findings are advisory
  (`docs/security.md` §4.9 and §5).
- **CSP for the SPA.** Upstream sends `X-Frame-Options` and no `Content-Security-Policy`.
  A CSP across Knockout, inline templates and plugin assets is a large change; it
  belongs in the record as an accepted risk or a later phase, not in Phase 2.
- **TLS by default on a LAN.** The app assumes a proxy or a tunnel for TLS. Whether to
  ship a self-signed default or a documented reverse-proxy recipe is a product
  decision with a security consequence; record it as an assumption either way.
- **How much plugin API to harden.** Autoescape enforcement and SimpleApiPlugin
  protection are opt-in today. Making them default is a compatibility break; the
  record should state the trade-off explicitly rather than leave it implicit.
- **One file or per-feature records?** Decided: one file for the first cycle. If the
  log grows past a comfortable read, split the findings log by year and keep the
  register in one place.
- **Where do DecaPrint security reports go?** `SECURITY.md` is upstream's policy
  copied into the fork, and it explicitly does not accept reports against forks.
  Decide the disclosure contact and the advisory process before the first public
  release; the record can document the decision but cannot invent a mailbox.
