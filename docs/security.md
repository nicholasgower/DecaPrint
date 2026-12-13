# Security

**Status:** complete for the first cycle, in force. The policy in §1 is in force. Every
risk-register row has a verdict, §6 records the findings and the no-findings surfaces,
and the automated floor runs in CI and weekly. A feature is still finished only when
its audit row is written; the record is the authority, not the scan.

**Companions:** [AGENTS.md](https://github.com/nicholasgower/DecaPrint/blob/dev/AGENTS.md)
for the non-negotiables an agent must not break,
[SECURITY.md](https://github.com/nicholasgower/DecaPrint/blob/dev/SECURITY.md) for the
incoming vulnerability-report policy,
[Security roadmap](development/security-roadmap.md) for the plan that fills this
record, [API authentication](api/authentication.rst) for API keys and app keys,
[Plugins](plugins/index.rst) for the contract an audit must not break,
`tests/security/` for the executable regressions, and the generated
[surface inventory](security-inventory.md) for the list of things there are to probe.

**Reviewed:** 2026-12-08 (first pass, completion, and the upstream-sync audit). The first pass covered register
rows 1-16 and 18-20; the completion pass covered physical safety (row 17), the
dependency advisories, and the CI floor. Sources are dated with the row that uses them;
§8 is the annotated reading list.

---

## 1. Scope and method

### 1.1 The standing rule: every new feature gets a security audit

Performance has a roadmap and a planned regression gate; security has this record and
the same kind of gate. A feature is not finished when the tests pass. It is finished
when the code written for it has been probed against the failure modes that apply to
it, the result is written in §6, and every finding has a fix and a regression test.

The audit belongs to the person or agent who wrote the feature, and it runs before the
change lands:

1. **List the surfaces the feature adds.** Routes, views, forms, parsers, services,
   sockets, uploads, subprocess calls, outbound requests, settings, storage, templates
   and partials, and any new dependency. A change that adds only copy or a static
   template still gets a short row; anything on the list above gets the full pass.
2. **Research the current guidance for those surfaces.** Do the online search at audit
   time and cite what was used: the current OWASP Top 10 and CWE Top 25, the OWASP
   cheat sheet for each surface, the Flask/Werkzeug/Tornado security notes, the Python
   advisory feed, and the documentation of any new dependency. §8 is the starting
   point, not the whole search. A source list that never changes is a sign nobody
   looked.
3. **Probe the feature's own code, not the framework defaults.** Read each new path
   end to end: where input enters, what validates it, which permission check runs
   before the object is fetched, what the value is interpolated into, and what it can
   cause to be fetched, written, executed, or returned. §3 is the catalogue of failure
   modes and §7 is how to reproduce the checks. Framework defaults are a floor, not an
   audit.
4. **Fix, then test.** The smallest fix, and a regression test that fails without it.
   An authorization finding also gets the boundary test the repository already
   expects: unauthenticated, wrong role, and cross-object.
5. **Record it in §6 in the same change.** One row per finding or hardening, with its
   CWE, fix, and test; or a `no findings` row naming the surfaces checked, the sources
   consulted, and the tests that now pin the behaviour. "Reviewed and clean" must be
   distinguishable from "not reviewed".
6. **Feed the document back.** If the research changes a verdict in §3, update that row
   and add the source to §8. If it finds a failure mode the table does not have, add a
   row to §3 as well as §6.

A guard or a fix that is not written here did not happen, and a finding without a
regression test is unfinished work. History is appended: a later audit adds a row or
supersedes one, and the superseded row keeps its reason.

Two constraints apply on top of the reference convention, because of what this
application is:

- **The plugin API is frozen.** A security fix must not remove, rename or
  incompatibly change anything a plugin can depend on. Add, shim, or keep the old name
  permanently. When a fix has to change plugin-visible behaviour, the record says how
  the contract is preserved, and `tests/plugin/test_api_compatibility.py` stays green.
- **Inherited code is triaged, not assumed.** An upstream sync is a change to this
  fork. Before its pull request is opened, `.github/workflows/upstream-sync.yml` runs
  the `upstream-auditor` OpenCode agent
  (`.opencode/agents/upstream-auditor.md`) over the incoming commits. The agent
  audits the new routes, parsers, uploads, sockets, subprocess calls, outbound
  requests, settings and dependencies, writes characterization tests under
  `tests/upstream_sync/`, and adds the rows in §6. A security finding opens the
  pull request as a draft and fails the sync run; performance and test-gap
  follow-ups are listed for review.

Automated checks do not replace this. A dependency scan and a static analyser know
advisories and known patterns; they do not know what the route that was just added is
allowed to do.

### 1.2 The first full review

This is the Phase 2 sweep in the roadmap. It covers the API surface, the SockJS layer,
access control and sessions, the plugin boundary, file storage and uploads, timelapse
and slicing, the system-command path, the software-update and plugin-install path, the
templates and first-party JavaScript, and the build.

The method:

1. Trace every route from `server/api/__init__.py` and `server/views.py` to its
   permission check, its parser, and the service it calls.
2. Do the same for every bundled plugin route and every `SimpleApiPlugin` command.
3. Walk the SockJS message path from `on_message` through the message receivers.
4. Look for the failure modes in §3 rather than for unknown bugs, one row at a time.
5. Try the risky paths directly: upload filenames, archive extraction, command
   strings, redirects, API keys, app keys, cross-origin requests, and the webcam proxy.
6. Add a regression test for every fix and for every guard that would be removed
   silently.

No real printer, cloud account, or third-party service is touched. Tests never need
the network.

This pass ran on 2026-12-08 on top of `dev`, and the completion pass added physical
safety, the dependency advisories and the CI floor; all results are in §6. No server was
started and no printer was driven, so the physical-safety verdict is a code review, not
a live test.

### 1.3 Security documents and where each lives

This file is the index and the log. Each companion is authoritative for its own
detail; when a change to one of them changes a control, update the matching row here
in the same change.

| Document | Authoritative for |
| --- | --- |
| `docs/security.md` (this file) | the audit convention, the risk register, the findings log, accepted risk, and the source list |
| `docs/development/security-roadmap.md` | the plan that fills this record, phase by phase |
| `docs/security-inventory.md` | the generated list of routes, sockets, shell calls, uploads, outbound requests and unescaped output |
| `AGENTS.md` | the non-negotiable rules; points at this record |
| `.github/workflows/security.yml` | the dependency audit and the high-severity static analysis, on pull requests and weekly |
| `.github/workflows/upstream-sync.yml` | the weekly merge, its automated audit, and the gate that keeps an unaudited merge out of the default branch |
| `.opencode/agents/upstream-auditor.md` | the inherited-code audit procedure, its report and its allowed edits |
| `tests/upstream_sync/` | characterization tests for behaviour the incoming upstream commits add |
| `SECURITY.md` | the incoming vulnerability-report policy; currently upstream's copy, so a fork-specific report has no declared home yet (see §4) |
| `.github/PULL_REQUEST_TEMPLATE.md` | the checklist item that makes an audit visible in review |
| `docs/api/authentication.rst` | API keys, app keys, and the bearer rule |
| `docs/plugins/` | the plugin contract an audit must not break |
| `tests/security/` | the executable regressions for the findings here |

---

## 2. Assets, actors and trust boundaries

### Assets

- **Physical actuation:** heater and motion commands, print start, pause and cancel,
  and the G-code that reaches the printer.
- **Files:** uploaded G-code, thumbnails, timelapse video, and the storage back ends
  that hold them.
- **The camera stream** and the credentials behind a protected webcam URL.
- **Credentials in `config.yaml`:** API keys, app keys, cloud slicer tokens, plugin
  secrets, and the webcam password.
- **The server secret** (`server.secretKey`) that signs sessions and app-key
  handshakes.
- **User accounts, groups and permissions** (admin, operator, user, guest, read-only).
- **Plugin install authority**, which is arbitrary code execution as the OctoPrint
  user.
- **System command subscriptions**, which are shell execution.
- **The update path**, which decides what code a running installation will install.
- **Logs, backups and the settings archive** used to move an installation.

### Actors and trust boundaries

| Actor | Credential | Can reach | Trust boundary |
| --- | --- | --- | --- |
| LAN client | none, unless login is forced | whatever the guest/read-only role exposes, the login page, recovery | Untrusted input on every field and URL. Network position is not a credential. |
| Trusted-network client (`server.trust` settings) | source address or HTTP Basic | the UI without an interactive login | The source address is the credential; a proxy that rewrites it changes who is inside. |
| Authenticated user | session cookie or API key | their role's permissions | Same input surface; the cookie and the key are separate credentials with separate revocation. |
| API client | `X-Api-Key` or an app key | the REST API and SockJS | Bearer only; must not silently fall back to a cookie session. |
| App-key holder | one-time key plus the user's session | a minted per-client key | The minting flow is a login-adjacent surface; the key must be scoped to the user who approved it. |
| Reverse-proxy authenticated client | proxy header, when configured | the UI as one user | Trusted only if the proxy overwrites the header and the app is not directly reachable. |
| Plugin code | none; in-process | everything the OctoPrint user can do | Trusted by installation, not by review. The plugin API is the boundary that can be hardened. |
| Plugin repository, PyPI, update servers | TLS | code that gets installed | External supply chain. Pinning, review and advisory tracking are the controls. |
| Webcam server | local process or configured URL | the MJPEG stream | Outside the app; the app proxies it and must not become an SSRF relay for it. |
| Printer firmware / serial | USB or network | the machine | Trusted for motion; it executes what the app sends, so the command path is a safety boundary. |
| Operator / host | shell on the device | `config.yaml`, the database, logs, backups | Outside the app. The app does not encrypt data at rest. |

The boundaries that matter most: LAN to actuation, guest to operator action, user to
admin, API key to session, plugin to core, internet to update path, and the
unauthenticated to authenticated transition (login, recovery, app-key approval).

---

## 3. Risk review

Verdicts: **Mitigated** means the project handles it and a test or a deploy check
enforces it; **Found, fixed** means a real hole was found and closed; **Accepted**
means the risk is real but deliberate, with the reason and the owner action; **Not
applicable** means the pattern does not exist here; **Under review** means the sweep
has not reached it yet.

Every row has a verdict at the depth the evidence records. The physical-safety row is a
code review of the command path, not a live printer test.

| # | Risk | Verdict | DecaPrint-specific pattern and evidence | Enforced by | Residual / owner action |
| --- | --- | --- | --- | --- | --- |
| 1 | Session and login | Mitigated | `REMEMBER_COOKIE_HTTPONLY=True`; the custom response class applies `server.cookies.secure` (or an HTTPS request) and `server.cookies.samesite` (default `Lax`) to every cookie; `/api/login` is limited to 3/minute, 5/10 minutes and 10/hour; `/recovery/` requires a fresh admin login; `server_side_logout` clears the identity; the secret is `secrets.token_hex()`. | `tests/access/test_login_failures.py`; `tests/server/util/test_flask_access.py`; `tests/server/api/test_access_api.py` | `Secure` and `SameSite` depend on configuration (plain HTTP on a LAN is the default); the limiter is per-process (`memory://`). |
| 2 | API authentication | Found, fixed (V1) | Keys are compared with `hmac.compare_digest`; an API-key request does not persist a session (`OctoPrintSessionInterface.save_session` returns for `APIKEY`); app keys use `secrets.token_urlsafe()`; `apikey` is accepted from the query, `X-Api-Key` and `Authorization: Bearer`; a failing plugin validator no longer logs the key (V1). | `tests/security/test_boundaries.py`; `tests/plugins/appkeys/test_appkeys.py` | A key in the query string can reach logs and history by design; there is no per-key rate limit. |
| 3 | Authorization coverage | Mitigated (first pass) | Every route the inventory reports without a recognised decorator, `Permissions.*.can()` or `has_permission(...)` is reviewed in `tests/security/route_exceptions.json` with a reason; the test fails when a new unguarded route appears or a listed route changes. | `tests/security/test_route_coverage.py`; `docs/security-inventory.md` | The inventory is a heuristic; `SimpleApiPlugin` and plugin blueprint protection stay opt-in (row 7). |
| 4 | CSRF and CORS | Mitigated | `devel.enableCsrfProtection` defaults to true; the double-submit cookie is compared with `X-CSRF-Token`; the API-key bypass cannot be reached because such sessions are not written; CORS is off (`api.allowCrossOrigin=False`), and the response never sends `Access-Control-Allow-Credentials`. | `tests/server/util/test_csrf.py`; `tests/server/api/test_permissions.py` | The CSRF cookie is readable by design (`httponly=False`); `SameSite` depends on `server.cookies.samesite`. |
| 5 | Clickjacking and headers | Mitigated | `server.allowFraming` defaults to false, so `X-Frame-Options: sameorigin` is sent; `X-Content-Type-Options: nosniff` and `X-Robots-Tag` are always sent; the `Server` header is removed. | `server/__init__.py::_get_header_transforms` | `sameorigin` permits same-origin framing; there is no Content-Security-Policy. |
| 6 | Template and DOM XSS | Mitigated (first pass) | Core templates autoescape (`app.jinja_options = {"autoescape": True}`); the `\|safe` rows in the inventory are translated, server-built fragments, not request data; announcements are sanitized with `html-sanitizer`; `getAdditionalData` escapes the uploader name; the gcode-viewer `innerHTML` strings are static. | `tests/plugins/gcodeviewer/test_gcodeviewer.py`; `src/octoprint/plugins/announcements/__init__.py` | Plugin templates keep autoescape opt-in (row 7); there is no CSP. |
| 7 | Plugin API boundary | Accepted | `SimpleApiPlugin.is_api_protected()` and template autoescape are opt-in until 2.1; the plugin API is frozen, so the default cannot change without breaking plugins. | `docs/plugins/deprecations.md`; `tests/plugin/test_api_compatibility.py` | A plugin that does not opt in exposes its SimpleApi commands and unescaped templates; plugin code is trusted in-process. |
| 8 | Upload handling | Found, fixed (V4) | Body caps: `server.uploads.maxSize` (1GB) for `/api/files`, `server.maxSize` (100KB) for other requests, 5MB for `/api/languages`, plus plugin `bodysize` hooks; non-file parts are capped at 500KB; the plugin archive name is reduced to its last path component (V4); backup restore and language-pack extraction check every member with `is_sub_path_of`. | `tests/security/test_boundaries.py`; `tests/plugins/pluginmanager/test_pluginmanager_install.py`; `tests/plugins/backup/test_restore.py` | An upload up to 1GB is written to a temp file before the permission check; plugins set their own body limits. |
| 9 | Path traversal and file serving | Found, fixed (V3) | `FileManager.sanitize_path` resolves and checks containment; `sanitize_name` rejects `/` and `\`; timelapse delete checks `is_sub_path_of`; the backup upload used `startswith` and now uses `is_sub_path_of` (V3). | `tests/security/test_boundaries.py`; `tests/timelapse/test_timelapse.py` | `DiskFileWrapper` and stored `path_on_disk` values are trusted after storage; plugin storage back ends own their containment. |
| 10 | Command execution | Mitigated | System commands come from admin configuration; `events.py` passes `shell=self.shell` only for those; pip, ffmpeg, analysis and update commands use argument lists; ffmpeg filter strings are `sarge.shell_quote`d; destructive plugin endpoints require recent credentials in addition to their permissions. | `tests/test_systemcommands.py`; `tests/util/test_commandline.py`; `tests/util/test_pip_parsing.py` | An admin-configured command is code execution by design. |
| 11 | SSRF and outbound requests | Accepted | Plugin install and update URLs are checked against allowed schemes; downloads use `requests`; update checks target configured hosts. Every one is admin-triggered. | `tests/plugins/pluginmanager/test_pluginmanager_install.py`; `tests/plugins/softwareupdate/` | `download_file` follows redirects and has an explicit size-cap FIXME; a malicious repository chosen by an admin can redirect inward or stream unbounded data. Owner action: refuse cross-host redirects and cap the download if this ever becomes user-triggered. |
| 12 | Supply chain | Mitigated (dependencies), Accepted (plugin sources) | The Security workflow runs `pip-audit` on the resolved environment; the 14 advisories it found on 2026-12-08 (tornado 6.5.10, zeroconf 0.148.0) were fixed by the 6.6.1 / 0.149.16 bump (V6). Dependabot covers pip, npm and actions, and the vendored front-end manifest is enforced by a test. | `.github/workflows/security.yml`; `tests/security/test_vendored.py`; `tests/plugins/pluginmanager/` | Plugin archives and repository entries are unsigned, and there is no hash-pinned lock file: the scan audits the environment CI resolves. Owner action: decide the signature policy (roadmap open questions). |
| 13 | Secrets at rest and in logs | Found, fixed (V1, V2) | The API key is no longer logged when a plugin validator raises (V1); SockJS no longer logs the auth token on an invalid or unknown session (V2); `/api/settings` returns an explicit allowlist, not `server.secretKey`; the boot secret is generated with `secrets.token_hex()`. | `tests/security/test_boundaries.py`; `tests/server/util/test_sockjs.py` | `config.yaml` is plaintext; a key can still arrive in the `apikey` query parameter; plugin authors must mark secret settings restricted. |
| 14 | Transport assumptions | Accepted | There is no TLS by default; `server.cookies.secure` and `samesite` are configurable; proxy-header support is opt-in; the intended deployment terminates TLS in a proxy or tunnel. | Settings documentation | Plain HTTP on a LAN is the default; a proxy must overwrite forwarding headers and the app must not be reachable directly. |
| 15 | Denial of service | Mitigated (partial) | Body caps (100KB default, 1GB uploads, 5MB languages, plugin hooks), the 500KB non-file part cap, a login rate limit, and upload temp-file tracking and cleanup. | `tests/server/util/test_tornado.py`; `tests/plugins/pluginmanager/test_pluginmanager_install.py` | The limiter is per-process (`memory://`); a 1GB upload is buffered before authorization; no global connection cap. |
| 16 | Error disclosure | Mitigated | `server.debug` is off unless the server is started with `--debug`; production renders no traceback; `HTTPException`s on API paths become JSON. | `server/__init__.py::_handle_api_error` | An unexpected non-HTTP exception on an API path returns Flask's generic HTML 500 (no traceback): a contract issue, not a leak. |
| 17 | Physical safety | Mitigated (application), Accepted (firmware) | Job control requires `Permissions.PRINT` before the printer state is read; tool, bed, chamber and G-code commands require `CONTROL`; resuming a job from a g-code line requires both `PRINT` and `CONTROL` because it sends a user-reviewable preamble before streaming. System commands require `SYSTEM` and are admin-configured. Heater names are regex-validated and targets must be >= 0; cancel goes through the cancelling state machine; the serial connector can send `M112` and does so on error when `sendM112OnError` is set. | `tests/server/api/test_job_api.py`; `tests/printer/test_jobs.py`; `tests/plugins/serial_connector/test_serial_comm_protocol.py`; `tests/server/api/test_job_permissions.py` | The app enforces no upper temperature bound, thermal runaway or motion limits; the firmware does. `CONTROL` is physical authority by design, and the app cannot replace a thermal fuse or watchdog (§4.5). |
| 18 | Inherited drift | Accepted | This pass started from the fork's `dev`; new surfaces are triaged by the sync process. | Roadmap Phase 4 | Upstream code is not independently re-audited. |
| 19 | Security fix vs plugin API | Mitigated | The fixes are internal to `server/util`, `server/util/sockjs.py`, `plugins/backup` and `plugins/pluginmanager`; no plugin-visible name or signature changed. | `tests/plugin/test_api_compatibility.py` | A later fix that changes behaviour needs a shim; the policy requires it. |
| 20 | Deserialization and parser trust | Mitigated | YAML uses `SafeLoader`; API and SockJS input is JSON; `pickle` is used only for an in-memory `fast_deepcopy`; archive extraction is guarded. | `tests/security/test_boundaries.py`; `tests/plugins/backup/test_restore.py` | Plugin code can deserialize its own input; that stays the plugin's responsibility. |

### 3.1 Sources for each risk

These are the primary references for the rows above. They are chosen to answer three
questions: what the weakness is (CWE and OWASP), how it is exploited (OWASP WSTG and
PortSwigger), and how the platform defends it (Flask, Werkzeug and Tornado
documentation, and the OWASP cheat sheets). §8 explains what each source is good for.

| # | Risk | Primary sources |
| --- | --- | --- |
| 1 | Session and login | [OWASP Session Management](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html) · [OWASP Authentication](https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html) · [Flask-Login](https://flask-login.readthedocs.io/) · [CWE-614](https://cwe.mitre.org/data/definitions/614.html) · [CWE-307](https://cwe.mitre.org/data/definitions/307.html) |
| 2 | API authentication | [OWASP Authentication](https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html) · [OWASP API Security: broken authentication](https://owasp.org/API-Security/editions/2023/en/0xa2-broken-authentication/) · [CWE-287](https://cwe.mitre.org/data/definitions/287.html) · [CWE-306](https://cwe.mitre.org/data/definitions/306.html) |
| 3 | Authorization coverage | [OWASP A01:2025 Broken Access Control](https://owasp.org/Top10/2025/A01_2025-Broken_Access_Control/) · [OWASP Authorization](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html) · [PortSwigger: Access control](https://portswigger.net/web-security/access-control) · [CWE-862](https://cwe.mitre.org/data/definitions/862.html) · [CWE-285](https://cwe.mitre.org/data/definitions/285.html) |
| 4 | CSRF and CORS | [OWASP CSRF Prevention](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html) · [MDN: CORS](https://developer.mozilla.org/en-US/docs/Web/HTTP/CORS) · [CWE-352](https://cwe.mitre.org/data/definitions/352.html) · [CWE-942](https://cwe.mitre.org/data/definitions/942.html) |
| 5 | Clickjacking and headers | [OWASP Clickjacking Defense](https://cheatsheetseries.owasp.org/cheatsheets/Clickjacking_Defense_Cheat_Sheet.html) · [OWASP Content Security Policy](https://cheatsheetseries.owasp.org/cheatsheets/Content_Security_Policy_Cheat_Sheet.html) · [CWE-1021](https://cwe.mitre.org/data/definitions/1021.html) · [CWE-693](https://cwe.mitre.org/data/definitions/693.html) |
| 6 | Template and DOM XSS | [OWASP XSS Prevention](https://cheatsheetseries.owasp.org/cheatsheets/Cross_Site_Scripting_Prevention_Cheat_Sheet.html) · [Jinja2 autoescaping](https://jinja.palletsprojects.com/en/stable/api/#autoescaping) · [MDN: innerHTML](https://developer.mozilla.org/en-US/docs/Web/API/Element/innerHTML) · [CWE-79](https://cwe.mitre.org/data/definitions/79.html) |
| 7 | Plugin API boundary | [OWASP Authorization](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html) · [OctoPrint plugin API](plugins/index.rst) · [CWE-829](https://cwe.mitre.org/data/definitions/829.html) · [CWE-862](https://cwe.mitre.org/data/definitions/862.html) |
| 8 | Upload handling | [OWASP File Upload](https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html) · [Werkzeug file uploads](https://werkzeug.palletsprojects.com/en/stable/patterns/fileuploads/) · [CWE-434](https://cwe.mitre.org/data/definitions/434.html) · [CWE-22](https://cwe.mitre.org/data/definitions/22.html) |
| 9 | Path traversal and file serving | [OWASP: Path Traversal](https://owasp.org/www-community/attacks/Path_Traversal) · [Python `pathlib`](https://docs.python.org/3/library/pathlib.html) · [CWE-22](https://cwe.mitre.org/data/definitions/22.html) · [CWE-73](https://cwe.mitre.org/data/definitions/73.html) |
| 10 | Command execution | [OWASP OS Command Injection Defense](https://cheatsheetseries.owasp.org/cheatsheets/OS_Command_Injection_Defense_Cheat_Sheet.html) · [Python `subprocess`](https://docs.python.org/3/library/subprocess.html#security-considerations) · [CWE-78](https://cwe.mitre.org/data/definitions/78.html) · [CWE-88](https://cwe.mitre.org/data/definitions/88.html) |
| 11 | SSRF and outbound requests | [OWASP SSRF Prevention](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html) · [PortSwigger: SSRF](https://portswigger.net/web-security/ssrf) · [CWE-918](https://cwe.mitre.org/data/definitions/918.html) |
| 12 | Supply chain | [OWASP A03:2025 Software Supply Chain Failures](https://owasp.org/Top10/2025/A03_2025-Software_Supply_Chain_Failures/) · [OWASP Vulnerable Dependency Management](https://cheatsheetseries.owasp.org/cheatsheets/Vulnerable_Dependency_Management_Cheat_Sheet.html) · [pip-audit](https://pypi.org/project/pip-audit/) · [CWE-1104](https://cwe.mitre.org/data/definitions/1104.html) |
| 13 | Secrets at rest and in logs | [OWASP Secrets Management](https://cheatsheetseries.owasp.org/cheatsheets/Secrets_Management_Cheat_Sheet.html) · [OWASP Logging](https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html) · [CWE-522](https://cwe.mitre.org/data/definitions/522.html) · [CWE-532](https://cwe.mitre.org/data/definitions/532.html) |
| 14 | Transport assumptions | [OWASP Transport Layer Security](https://cheatsheetseries.owasp.org/cheatsheets/Transport_Layer_Security_Cheat_Sheet.html) · [MDN: HSTS](https://developer.mozilla.org/en-US/docs/Web/HTTP/Headers/Strict-Transport-Security) · [CWE-319](https://cwe.mitre.org/data/definitions/319.html) |
| 15 | Denial of service and resource exhaustion | [OWASP Denial of Service](https://cheatsheetseries.owasp.org/cheatsheets/Denial_of_Service_Cheat_Sheet.html) · [Flask-Limiter](https://flask-limiter.readthedocs.io/) · [CWE-400](https://cwe.mitre.org/data/definitions/400.html) · [CWE-770](https://cwe.mitre.org/data/definitions/770.html) |
| 16 | Error disclosure | [OWASP Error Handling](https://cheatsheetseries.owasp.org/cheatsheets/Error_Handling_Cheat_Sheet.html) · [Flask: debug mode](https://flask.palletsprojects.com/en/stable/debugging/) · [CWE-209](https://cwe.mitre.org/data/definitions/209.html) · [CWE-489](https://cwe.mitre.org/data/definitions/489.html) |
| 17 | Physical safety | [OctoPrint printer control](api/printer.rst) · [Marlin: temperature safety](https://marlinfw.org/docs/configuration/temperature.html) · [CWE-20](https://cwe.mitre.org/data/definitions/20.html) |
| 18 | Inherited drift | [OctoPrint security advisories](https://github.com/OctoPrint/OctoPrint/security/advisories) · [OWASP A08:2025 Software and Data Integrity Failures](https://owasp.org/Top10/2025/A08_2025-Software_and_Data_Integrity_Failures/) · [CWE-1104](https://cwe.mitre.org/data/definitions/1104.html) |
| 19 | Security fix vs plugin API | [Plugin API compatibility](https://github.com/nicholasgower/DecaPrint/blob/dev/AGENTS.md) · [Python deprecation practice](https://docs.python.org/3/library/warnings.html) · [CWE-1104](https://cwe.mitre.org/data/definitions/1104.html) |
| 20 | Deserialization and parser trust | [OWASP Deserialization](https://cheatsheetseries.owasp.org/cheatsheets/Deserialization_Cheat_Sheet.html) · [PyYAML: safe load](https://pyyaml.org/wiki/PyYAMLDocumentation) · [CWE-502](https://cwe.mitre.org/data/definitions/502.html) |

---

## 4. Accepted risks and residual gaps

These are the assumptions the first pass starts from. Each is revisited by the sweep
and either confirmed, narrowed, or turned into a finding. None is a reason to skip a
check.

1. **Third-party plugins are trusted code.** They run in-process with the
   application's privileges, so no in-app control can sandbox one. The policy audits
   the API a plugin consumes and the surface a plugin install exposes; it does not
   claim to make a malicious plugin safe. Owner action: keep the install path explicit
   and auditable, and say this in the user documentation.
2. **The host and the network are the operator's responsibility.** Disk encryption,
   firewall rules, and whether the device is reachable from the internet are
   deployment decisions. The app can document the assumptions; it cannot enforce them.
3. **TLS is terminated outside the app.** The default install speaks plain HTTP on a
   LAN. A proxy or tunnel is the intended way to add TLS. The record must say what the
   app assumes about `X-Forwarded-*` and what it does when no proxy is present.
4. **There is no Content-Security-Policy.** `X-Frame-Options` is the only enforced
   framing control. A CSP across Knockout, inline templates and plugin assets is a
   larger change; it is a candidate for a later phase, not a hidden guarantee.
5. **Physical safety ultimately depends on the firmware.** The application checks
   permissions (`PRINT` for job control, `CONTROL` for heaters and G-code, `SYSTEM` for
   commands), validates heater names and non-negative targets, and offers both a normal
   cancel and an `M112` emergency stop (`sendM112OnError` sends it on a serial error). It
   does not enforce an upper temperature bound, thermal-runaway detection or motion
   limits; the firmware does. `CONTROL` is physical authority by design, so grant it as
   deliberately as `ADMIN`, and the app cannot replace a thermal fuse or a watchdog. The
   command-path audit is about integrity, not a safety certification.
6. **Inherited code is triaged, not re-audited.** Most of the tree came from upstream
   and has had upstream review. The fork audits what it changes and triages what a
   sync brings; it does not claim to have independently verified the whole history.
7. **Subprocesses run as the application user.** Timelapse rendering, system commands
   and update commands have the app's privileges. There is no per-command sandbox.
   Owner action: keep the command list explicit and admin-only, and prefer argument
   lists over a shell string.
8. **The disclosure policy is upstream's copy.** `SECURITY.md` is OctoPrint's policy
   copied for convenience: it sends reports to `security@octoprint.org`, refuses
   reports against forks, and assumes OctoPrint's deployment model. A
   DecaPrint-specific report therefore has no declared route. Owner action: decide the
   fork's disclosure contact and advisory process, then rewrite `SECURITY.md` to point
   at it while keeping the upstream credit.
9. **Medium-severity static analysis is advisory.** The blocking bandit gate is high
   severity (`-lll`). Medium findings are reported by an advisory CI job and reviewed,
   but do not block a merge: the SQL string checks (B608), calls without an explicit
   timeout (B113), `pickle` in the in-memory `fast_deepcopy` (B301), and `Markup` in the
   unused Markdown filter (B704). Owner action: add the missing request timeouts and
   re-review the SQL findings before suppressing any of them.
11. **Legacy SHA-512 password hashes are verify-only.** `UserManager.check_password` falls
    back to the pre-1.4 scheme for a stored hash that no current hasher accepts, then
    rewrites the password with Argon2 (or PBKDF2) on that successful login. New hashes
    never use SHA-512, and dropping the fallback would lock out every user who has not
    logged in since the migration. Owner action: remove it only when no supported upgrade
    path can carry a pre-migration hash, and record that as a new §6 row.
12. **SSDP discovery binds all network interfaces.** The discovery plugin's multicast
    listener has to bind `0.0.0.0` to receive the SSDP group; that is the protocol, not a
    choice about exposure. The plugin can be disabled in its settings, and the feature
    only answers discovery requests. Owner action: keep the listener limited to SSDP and
    the existing multicast group.
13. **MFA plugin error text is returned verbatim.** `POST /api/login` answers a
    `WrongMfaCredentials` with the message the MFA plugin raised, which the login dialog
    shows. Plugins are trusted code (§4.1) and the text is meant for the user; the app
    never adds a traceback or a path. A plugin that puts a secret in its own exception
    message is a plugin bug, not an application leak. Owner action: audit MFA plugins for
    what they put in that message when a plugin's message changes.

---

## 5. Using the record

- **Regenerate the surface list:** `task security-audit` (or
  `python tools/security/inventory.py`). The generated
  [inventory](security-inventory.md) is reviewed into §3; it is not a substitute for
  reading the code.
- **Run the automated floor:** `task security` (or the `security` job) runs `pip-audit`
  against the resolved environment and bandit's high-severity rules over
  `src/octoprint`, excluding vendored code. Bandit was chosen over ruff's `S` rules
  because `S` reported 127 findings across rules that include non-security `assert`
  usage, while the high-severity bandit gate is narrow and meaningful. The 26 SHA1/MD5
  uses are marked `usedforsecurity=False`; the one `shell=True` is the administrator's
  system-command opt-in and carries `# nosec B602` with the reason. Medium findings are
  reported by an advisory job (§4.9).
- **Add a finding:** append a row to §6 with the ID, date, kind, area, what was found,
  the CWE, the fix, and the test. Never delete or renumber an earlier row.
- **Add a `no findings` row:** name the surfaces, the sources consulted, and the tests
  that now pin the behaviour. "Reviewed and clean" must be distinguishable from "not
  reviewed".
- **Inherited code uses `Found, open`.** The weekly sync audit may record a real
  issue it did not fix in the same change, because the audit does not edit `src/`.
  Mark it `Found, open`, put the follow-up in the Fix column, and name the
  regression test that must be added. The sync pull request is opened as a draft
  and stays blocked until the row becomes `Found, fixed` or the risk is accepted in
  §4.
- **Put the regression test in `tests/security/`**, named after the risk, and make it
  fail without the fix.
- **Update this file in the same change as the code.** A later audit that supersedes a
  row adds its own and says why.

Review cadence: the roadmap's Phase 4. Dependency and workflow scans run weekly; the
register is re-read monthly against the current OWASP and CWE lists; every upstream
sync is triaged; every release gets one authorization sweep.

---

## 6. Patched vulnerabilities and audit records

This is the log. Every feature audit appends to it, newest last, whether or not it
found anything. A fixed finding is not removed.

`Kind` is one of **Found, fixed** (a real hole closed by the audit), **Hardened** (no
exploit was shown, but a guard was added), **No findings** (the surfaces were
checked and the code held), or **Found, open** (a real issue in inherited code,
recorded by the sync audit with a follow-up; the sync pull request is opened as a
draft and cannot be merged until it is fixed or accepted in §4). For a row that
maps to a §3 risk, the sources are that risk's list in §3.1; a `no findings` row
names its own sources in the finding cell.

Copy this shape for a new audit:

```
| V8 | YYYY-MM-DD | No findings | <feature> | Checked <surfaces>; no hole found. Sources: <pages>. | — | — | <tests that pin the behavior> |
```

| ID | Date | Kind | Area | Finding or hardening | CWE | Fix | Regression test |
| --- | --- | --- | --- | --- | --- | --- | --- |
| V1 | 2026-12-08 | Found, fixed | API key handling (`server/util/__init__.py`) | When a plugin's `octoprint.accesscontrol.keyvalidator` hook raised, the exception log included the full API key. | [CWE-532](https://cwe.mitre.org/data/definitions/532.html) | The message names the plugin only; the key is never interpolated. | `tests/security/test_boundaries.py::test_api_key_validator_error_does_not_log_the_key` |
| V2 | 2026-12-08 | Found, fixed | SockJS authentication (`server/util/sockjs.py`) | An invalid or unknown `auth` message logged `user_id:user_session`, i.e. the session token, at WARNING. A stale browser session is enough to trigger it. | [CWE-532](https://cwe.mitre.org/data/definitions/532.html) | The unknown-combo message logs the user id only; a malformed message is logged without its value. | `tests/server/util/test_sockjs.py::test_on_message_auth_invalid_session`; `::test_on_message_auth_malformed` |
| V3 | 2026-12-08 | Found, fixed | Backup restore upload (`plugins/backup/__init__.py`) | The uploaded backup name was checked with `target.startswith(backup_folder)`, so a sibling such as `../backups-evil/x.zip` passed and `shutil.move` wrote outside the backup folder. The JSON-path branch already used `is_sub_path_of`. | [CWE-22](https://cwe.mitre.org/data/definitions/22.html) | Resolve the target and require `is_sub_path_of`, matching the other branch. | `tests/security/test_boundaries.py::test_backup_upload_name_cannot_escape_the_backup_folder` |
| V4 | 2026-12-08 | Found, fixed | Plugin manager upload (`plugins/pluginmanager/__init__.py`) | The client-supplied filename was joined into the temporary folder, so `../../evil.zip` put the archive path outside it before `shutil.copy` and the pip install. The temporary folder was also cleaned with `shutil.rmtree(tmp_folder)`, which always raised because a `TemporaryDirectory` is not a path, leaving cleanup to the garbage collector. | [CWE-22](https://cwe.mitre.org/data/definitions/22.html) | Reduce the name to its last path component before joining, and clean the temporary folder through `TemporaryDirectory.cleanup()`. | `tests/security/test_boundaries.py::test_plugin_archive_name_is_reduced_to_a_basename`; `tests/plugins/pluginmanager/test_pluginmanager_install.py::test_upload_file_keeps_only_the_archive_basename` |
| V5 | 2026-12-08 | No findings | Sessions, CSRF, headers, API keys, secrets, YAML, uploads, extraction, timelapse, file manager, XSS sinks | Checked the session and remember-me flags, `/api/login` limits, recovery fresh-login, CSRF default and double-submit, framing and nosniff headers, `hmac.compare_digest`, `secrets.token_hex` / `token_urlsafe`, YAML `SafeLoader`, body-size caps, backup and language-pack zip containment, timelapse delete containment, file-manager `sanitize_path`, and the `\|safe` / `html:` / `innerHTML` rows the inventory reports; no hole found. Sources: OWASP Session Management, CSRF Prevention, Clickjacking Defense, XSS Prevention, File Upload, SSRF Prevention, Logging and Secrets Management cheat sheets; CWE-22, CWE-79, CWE-352, CWE-532, CWE-1021; Python `subprocess` and PyYAML documentation. | — | — | `tests/security/`; the suites cited in §3 |
| V6 | 2026-12-08 | Found, fixed | Dependencies (`pyproject.toml`) | `pip-audit` reported 14 advisories in the resolved environment: tornado 6.5.10 (CVE-2026-116577, -115927, -116578, -126347) and zeroconf 0.148.0 (PYSEC-2026-3435 to -3439). | [CWE-1104](https://cwe.mitre.org/data/definitions/1104.html), [CWE-937](https://cwe.mitre.org/data/definitions/937.html) | tornado `>=6.6.1,<6.7` and zeroconf `==0.149.16`; the full suite passes on the new pins, `header_line_to_dict` still parses as before, and `pip-audit` reports no known vulnerabilities. Tornado 6.6 now rejects obs-fold headers at the parser and closes the connection, so the HTTP upload test accepts a closed connection as a rejection and still checks that no file was stored. | `tests/server/util/test_tornado.py::test_header_line_to_dict`; `tests/http_api/test_upload_storage_fallback_handler_security.py`; `task security`; `.github/workflows/security.yml` |
| V7 | 2026-12-08 | No findings | Physical safety (`server/api/printer.py`, `server/api/job.py`, `printer/standard.py`, `plugins/serial_connector/`) | Checked job control and its permission-before-state ordering, the tool/bed/chamber and G-code endpoints, heater-name and non-negative target validation, the cancel path, the `M112` emergency stop and `sendM112OnError`, and the serial write path; no application-side hole found. The missing upper temperature bound, thermal runaway and motion limits are the firmware's responsibility (§4.5). Sources: OWASP A01:2025 Broken Access Control, CWE-20, CWE-862, Marlin thermal protection documentation. | — | — | `tests/server/api/test_job_api.py`; `tests/printer/test_jobs.py`; `tests/plugins/serial_connector/test_serial_comm_protocol.py` |
| V8 | 2026-12-08 | Hardened | File storage path canonicalization (`filemanager/storage/local.py`) | `sanitize_path` keeps resolving with `realpath`, but its containment check no longer re-runs `realpath` on the already resolved base and candidate; it compares the normalized canonical strings. `canonicalize` and `path_in_storage` only strip the base prefix for absolute inputs, so relative storage paths no longer depend on the process working directory. No escape was shown; the guard is retained and the repeated resolution removed. Sources: §3.1 row 9 (OWASP Path Traversal, CWE-22, CWE-73). | [CWE-22](https://cwe.mitre.org/data/definitions/22.html) | One `realpath` per path; containment via `normcase` prefix against `basefolder` plus separator; symlink escape still rejected. | `tests/filemanager/test_localstorage.py::test_sanitize_path_invalid`; `::test_sanitize_path_invalid_prefix`; `::test_sanitize_path_rejects_symlink_escape` |
| V9 | 2026-12-08 | No findings | Serial temperature parser (`plugins/serial_connector/serial_comm.py`) | Checked the temperature pattern call, float conversions, tool-number handling and canonicalization against untrusted serial lines; the change only calls the compiled pattern directly and replaces a per-call filter lambda with a comprehension. Sources: §3.1 row 20 (OWASP Deserialization, CWE-502); CWE-20 input validation; Python `re` documentation. | — | — | `tests/plugins/serial_connector/test_serial_comm_helpers.py` |
| V10 | 2026-12-08 | No findings | E2E CI split (`tests/playwright/playwright.config.js`, `.github/workflows/e2e-tests.yml`, `.github/workflows/build.yml`) | Checked the new `project` workflow input, the job-level `PLAYWRIGHT_PROJECT` env, the per-leg artifact suffix and the project filter: no new actions, secrets, permissions, network calls or untrusted input; the suite keeps the same unpinned `OctoPrint/actions/*` use `.github/zizmor.yml` already accepts. Sources: GitHub Actions workflow syntax (job env inheritance, matrix), Playwright configuration documentation, zizmor `unpinned-uses`. | — | — | `PLAYWRIGHT_PROJECT=bogus npx playwright test --list` fails; `task pre-commit` |
| V11 | 2026-12-08 | Hardened | Performance comparison report (`tools/ci/perf_compare.py`, `tools/ci/perf_summary.py`, `.github/workflows/performance.yml`) | The table printed the raw medians next to a calibration-normalized ratio, so the two could not be reconciled, and a benchmark id was interpolated into a Markdown row posted as a pull request comment and a step summary without escaping. A crafted `ids=` value containing a pipe, backtick or line break could spoof or break rows in a comment written by the workflow token; no script injection is possible because GitHub sanitizes comments. The report reads only the JSON artifact of the run and `thresholds.toml`, and adds no route, secret or outbound request. Sources: GitHub Secure use reference and "Keeping your GitHub Actions and workflows secure" (untrusted input); OWASP Cross Site Scripting Prevention cheat sheet; CWE-116. | [CWE-116](https://cwe.mitre.org/data/definitions/116.html) | The `Ratio` column is `Current / Baseline` of the printed medians, the calibration-adjusted ratio is a labelled `Normalized` column, and the run drift is printed under the table. `format_name` escapes `\`, backticks and pipes and flattens line breaks in both tables. | `tests/test_perf_compare.py::test_ratio_is_the_quotient_of_the_printed_medians_with_calibration_drift`; `::test_a_benchmark_name_cannot_break_the_table` |
| V12 | 2026-12-08 | Hardened | Upstream sync audit (`.github/workflows/upstream-sync.yml`, `.opencode/agents/upstream-auditor.md`) | The weekly sync now runs an OpenCode agent with edit access over untrusted upstream content before it opens a pull request. Risks checked: prompt injection in commit messages, code, docs and the diff; project OpenCode config or plugins loaded from the merged tree before the agent's permissions apply; the agent editing source, workflows or existing security tests; a rewritten or removed audit row; and a secret reaching the test or benchmark steps. Sources: OWASP Top 10 A01:2025, A03:2025 and A08:2025; OWASP LLM Top 10 LLM01 prompt injection and LLM06 excessive agency; CWE-77, CWE-78, CWE-94, CWE-284, CWE-532, CWE-829 and CWE-1104; GitHub Actions security hardening; OpenCode agent permission documentation. | [CWE-94](https://cwe.mitre.org/data/definitions/94.html), [CWE-532](https://cwe.mitre.org/data/definitions/532.html) | The merge is rejected if it changes `.opencode` or `opencode.json(c)`; the agent has no shell and may edit only `tests/upstream_sync/`, `docs/security.md` and the two `.upstream-audit` report files; every changed path is allowlisted, the security log is append-only and shape-checked, and a `Found, open` row opens a draft pull request and fails the run; `OPENCODE_API_KEY` is scoped to the agent step and the test and benchmark steps receive no secret; actions are pinned and the job's permissions are contents: write, pull-requests: write and actions: read. | `tests/test_upstream_sync_workflow.py`; `tests/test_check_security_log.py`; `python tools/ci/check_security_log.py` |
| V13 | 2026-12-09 | Hardened | Conditional GETs and file metadata (`server/util/flask.py`, `server/__init__.py`, `server/api/files.py`, `plugins/pluginmanager/`) | Checked the new weak/strong entity-tag comparison, the 304 response headers, the single-entry file lookup and the background notices refresh. Entity tags are compared only for GET and HEAD, matching stays behind the same permission decorators, the file lookup resolves the same sanitized storage path through `FileManager`, and the plugin manager route reads only `refresh` from the query. A 304 can update a stored response, so one without cache directives could in principle be reused by a shared cache for another user; no exploit was shown. Sources: RFC 9110 sections 13.1.2 and 15.4.5, OWASP HTTP Headers and Session Management cheat sheets, CWE-524, CWE-525. | [CWE-524](https://cwe.mitre.org/data/definitions/524.html) | Weak and strong validators are compared after normalising the `W/` prefix and quotes; every 304 repeats the ETag and sends `Cache-Control: private, max-age=0, must-revalidate`; notices refresh in a background thread and only `refresh=true` waits. | `tests/server/util/test_flask_decorators.py::test_with_revalidation_checking_not_modified_by_weak_etag`; `::test_with_revalidation_checking_skips_etag_factory_for_lastmodified`; `tests/server/api/test_files_api.py::test_file_metadata_does_not_build_the_folder_listing`; `tests/plugins/pluginmanager/test_pluginmanager_routes.py::test_retrieve_plugins_refreshes_stale_notices_in_the_background` |
| V14 | 2026-12-09 | No findings | Client request coalescing (`static/js/app/client/base.js`) | Checked the new sharing of identical in-flight GETs: only GET is eligible, only within one `OctoPrintClient` instance and therefore one set of credentials, callers with their own jQuery callbacks or `context`/`xhr` options are excluded, and the cache key includes the fully resolved URL, method parameters, headers, `dataType`, `contentType` and `processData`/`traditional`. Two callers can share one response object; that is the intended behaviour inside one page and cannot cross an origin boundary. No new route, input parser, storage or outbound request. Sources: jQuery Deferred and `$.ajax` documentation, OWASP Session Management cheat sheet (same-origin page state), CWE-524 checked and not applicable. | — | — | `tests/static/js/test-client-base.js` (the `ajax request coalescing` module) |
| V15 | 2026-12-09 | Hardened | Session cookie (`server/util/flask.py`) | `passive_login` runs on every permission check and called `flask_login.login_user` plus rewrote the `usersession` session keys on every request, which marked the session modified and rotated its cookie on every response. Checked that login, logout, reauthentication, remember-me and API-key sessions still behave (`save_session` returns before the cookie for an API key) and that the session id and signature still rotate on login and are cleared on logout. Sources: OWASP Session Management cheat sheet, RFC 6265, CWE-384 and CWE-613 checked. | — | `login_user` is skipped when the request already runs as the same user, the `usersession` keys are only written when their values change, and `should_set_cookie` writes only a modified session (never for static assets). | `tests/server/util/test_session_cookie.py`; `tests/server/util/test_flask_access.py`; `tests/server/api/test_access_api.py`; `tests/access/` |
| V16 | 2026-12-09 | No findings | Storage download (`server/util/tornado.py`) | `GET /downloads/files/<storage>/<path>` now sends a weak ETag derived from the storage entry's modification time and size and answers a matching `If-None-Match` with 304. Checked that access validation runs before the conditional answer, that a 304 carries no body and no `Set-Cookie`, and that the ETag carries no user identity, so a shared cache cannot turn it into a cross-user read (the 200 was already `private`). Sources: RFC 9110 sections 13.1.2 and 15.4.5, OWASP HTTP Headers cheat sheet, CWE-524 checked. | — | — | `tests/server/util/test_storage_download_handler.py` |
| V17 | 2026-12-09 | No findings | Outbound timing and deferred UI data (`server/__init__.py`, `server/util/flask.py`, `static/js/app/viewmodels/access.js`, `timelapse.js`) | `Server-Timing` gains a `net;dur` entry with the aggregate time a handler spent in outbound requests; it exposes a duration only, no URL, payload or credential, and it goes to the same client that already receives `app;dur`. Moving the access and timelapse fetches behind settings and tab visibility changes when a permission-checked GET is issued, not what it may return. No new route, parser, storage or outbound request. Sources: RFC 9110 section 10.2.1, OWASP Logging cheat sheet, CWE-200 checked. | — | `measure_outbound_request` catches the no-request-context case so background threads are unaffected. | `tests/server/util/test_flask_decorators.py::test_measure_outbound_request_accumulates`; `::test_measure_outbound_request_without_request_context` |
| V18 | 2026-12-09 | Hardened | Native G-code backend (`rust/`, `src/octoprint/util/_native.py`, `src/octoprint/util/gcodeInterpreter.py`, `setup.py`, `.github/workflows/build.yml`) | The change adds a compiled extension loaded in-process, an FFI boundary, a Rust dependency tree (PyO3 0.30, base64, miniz_oxide) and a source-install path that runs `cargo`. Probes: (1) the Cura profile comment is untrusted input that is base64-decoded and zlib-inflated, and an unbounded inflate is a decompression bomb, as in Python's `zlib.decompress` today; (2) a panic inside the analyzer would, under PyO3, surface as a `BaseException` subclass that a plain `except Exception` fallback misses; (3) an unsupported construct must not silently produce a different print time, bounds or filament figure; (4) the extension must not be importable at server startup or from anywhere but the boundary module. No memory-safety hole is reachable: `gcode-core` forbids `unsafe` and does not depend on PyO3, so the only `unsafe` is PyO3's generated glue. Sources: OWASP Deserialization and File Upload cheat sheets; CWE-409, CWE-787, CWE-20; Rust `catch_unwind` and PyO3 panic documentation; the manylinux/auditwheel model in the NumPy build documentation for the wheel check. | [CWE-409](https://cwe.mitre.org/data/definitions/409.html), [CWE-787](https://cwe.mitre.org/data/definitions/787.html) | The inflate is capped at 1 MiB (`decompress_to_vec_zlib_with_limit`); a panicking analyzer is caught at the FFI boundary and re-raised as `RuntimeError` so the facade falls back; the native path is compared against the Python interpreter on every fixture and on `bp_case.gcode`; the extension is imported lazily by one module only, and a test walks `src/octoprint` to keep it that way. | `rust/crates/gcode-core/src/cura.rs::decompression_bomb_is_rejected`; `tests/util/test_gcode_native.py::test_native_failure_falls_back_to_python`; `::test_large_file_results_match_the_python_interpreter`; `::test_only_the_boundary_module_mentions_the_extension`; `::test_importing_the_interpreter_does_not_load_the_extension` |
| V19 | 2026-12-09 | Hardened | Sanitization caches (`filemanager/storage/local.py`) and the scan cache (`util/files.py`) | The listing path resolved the same names and paths repeatedly, so `sanitize_name`, `sanitize_path` and `sanitize` are now memoized, and `search_through_file` remembers its result. Three probes: (1) a cached resolved path is a string that passed the containment check when it was cached; if a directory inside the storage is later replaced by a symlink pointing outside, an uncached call would reject it while a cached one would still be used and the OS would follow the new symlink at open time; (2) a cache keyed only by path would return a stale scan result after a file is rewritten in place; (3) an unbounded cache fed with user-supplied names or terms is a memory growth vector. No remote escape is enabled: only values that passed `_is_contained` are stored, and the key is the input the caller already had. Sources: CWE-367, CWE-22, CWE-400; OWASP Path Traversal and File Upload cheat sheets; Python `os.path.realpath` and `os.stat` documentation. | [CWE-367](https://cwe.mitre.org/data/definitions/367.html), [CWE-22](https://cwe.mitre.org/data/definitions/22.html), [CWE-400](https://cwe.mitre.org/data/definitions/400.html) | The path caches store only containment-checked results, are dropped on every mutation and after a 60 s TTL, and are bounded at 2,048 entries; their keys include the `really_universal` flag so a changed sanitization mode cannot reuse an old name. The scan cache key includes the file's `mtime_ns` and `size` and is bounded at 64 entries, so a rewritten file is scanned again. | `tests/filemanager/test_localstorage.py::LocalStorageTest::test_sanitize_path_still_rejects_a_symlink_escape_after_caching`; `::test_sanitize_path_cache_is_dropped_on_mutation`; `::test_sanitize_path_cache_expires`; `::test_sanitize_name_cache_respects_really_universal`; `tests/util/test_files.py::test_search_through_file_rescans_a_changed_file`; `::test_search_through_file_is_cached` |
| V20 | 2026-12-09 | Found, fixed | Settings value cache (`settings/__init__.py`) and extension tree cache (`filemanager/__init__.py`) | Caching resolved settings values and the file type tree adds three failure modes: a cached value that survives a write, a cached tree that survives a plugin reload, and unbounded growth. Probes found that a scalar `set_by_path` only invalidated the prefix cache when it deleted subkeys, so adding a new leaf under a previously empty parent left the parent cached as empty; `top_map` replacement (used by `load`) did not clear the prefix cache either. The tree cache is keyed by a weak reference to the plugin manager so a different manager (tests) or a reload rebuilds it. Sources: CWE-672 (operation after expiration), CWE-400 (uncontrolled resource consumption); Python `weakref` and `unittest.mock` documentation; the settings and filemanager test suites. | [CWE-672](https://cwe.mitre.org/data/definitions/672.html), [CWE-400](https://cwe.mitre.org/data/definitions/400.html) | `set_by_path` and `del_by_path` now invalidate the prefix cache and bump the generation on every mutation, including scalar sets and deletes; the `top_map` setter clears the prefix cache; only immutable leaves are cached, bounded at 4,096 entries; the extension tree is cached per plugin manager (weak reference) and dropped from `PluginManager.reload_plugins`. | `tests/settings/test_settings.py::SettingsTest::test_set_invalidates_the_value_cache`; `::test_remove_invalidates_the_value_cache`; `::test_top_map_change_invalidates_the_value_cache`; `::test_writing_under_a_cached_empty_prefix_invalidates_it`; `::test_generation_changes_on_map_changes`; `tests/filemanager/test_filemanager.py::test_full_extension_tree_is_cached`; `::test_invalidate_extension_tree` |
| V21 | 2026-12-09 | Hardened | Native wheel matrix (`setup.py`, `.github/workflows/build.yml`) | The native backend now ships `cp311-abi3` wheels for Linux x86-64, ARM64 and ARMv7 (glibc and musl) and Windows x86-64, x86 and ARM64. The build gate moved from `platform.machine()` to `sysconfig.get_platform()`, because 32-bit Python on 64-bit Windows reports AMD64 through `platform.machine()` and would have built the wrong artifact. Two jobs cross-compile and set `CARGO_BUILD_TARGET`; without it cargo builds for the runner architecture while the wheel tag claims the target one, so `tools/ci/check_native_wheels.py` compares the machine type in the executable header of every bundled `_gcode_core` with the wheel tag, and `abi3audit` runs on all eight. The import test runs on the five wheels whose dependencies resolve to wheels; the QEMU-built ARMv7 wheel, 32-bit Windows and the cross-compiled Windows ARM64 wheel are covered by the header check only. The distribution job built its wheel with the extension enabled, which produced an unrepaired `linux_x86_64` wheel that pip also installs on a system whose glibc is older than the runner's; it now sets `OCTOPRINT_BUILD_NATIVE=0`, and the release job runs the same check over the merged artifacts before attaching them. Checked the build path (cibuildwheel v4 with pinned images, rustup installed inside the container, the cross-compiled Windows ARM64 job), the merge of the new artifacts into the existing `dist*` publish pattern, and that no new runtime code path or input parser is introduced: every wheel contains the same crate and the same boundary module. Sources: CWE-1104, CWE-829, the supply-chain guidance in 3.1, the cibuildwheel and PyPI wheel documentation and the manylinux/musllinux image documentation. | — | The distribution job builds its wheel with `OCTOPRINT_BUILD_NATIVE=0`, so the universal wheel stays `py3-none-any`; the release job refuses to attach a wheel whose tag does not match the binary inside it. | `tests/test_check_native_wheels.py`; `tests/util/test_gcode_native.py`; the `native-wheels` job; `tests/test_setup_native_target.py`; the `publish-on-release` wheel check |
| V22 | 2026-12-09 | No findings | Nightly build (`.github/workflows/nightly-build.yml`) | New scheduled workflow that builds `dev` with `OctoPrint/actions/build-dist` and publishes the result as a rolling GitHub pre-release. Checked the triggers (schedule and manual dispatch only, no `pull_request_target` or `workflow_run`), the third-party build action that executes repository build code under the read-only default token with no secret, the artifact handoff, the `contents: write` token scoped to a publish job that checks out and executes nothing, the force-updated `nightly` tag and asset replacement, and the values passed to `gh` (workflow context and the build's hex SHA through `env`, never interpolated into `run`). The publisher requires exactly the four release filenames and verifies them against `sha512sums.txt` before upload; nothing is published to PyPI. Sources: GitHub Docs "Security hardening for GitHub Actions" and "Keeping your GitHub Actions and workflows secure"; GitHub REST documentation for releases and git refs; zizmor `unpinned-uses`, `excessive-permissions` and `template-injection`; OWASP Top 10 CI/CD Security Risks CICD-SEC-4 and CICD-SEC-7; CWE-250, CWE-494 and CWE-829; the `build-dist` action source read on 2026-12-09. | — | — | `tests/test_nightly_build_workflow.py` |
| V23 | 2026-12-09 | No findings | Nightly release with platform wheels (`.github/workflows/nightly-build.yml`, `.github/workflows/native-wheels.yml`) | The nightly now publishes the eight platform wheels next to the universal wheel, so its publish job downloads `pattern: dist*` from two jobs of the same run instead of a single artifact. Checked that the publish job still checks out nothing, holds no secret and executes nothing from the build: the layout check is inline in the publish step and validates the file names, the version read from the universal wheel's METADATA and the sha512 sums, so a wheel from another commit cannot be attached. The wheel builds are the ones audited in V21, moved into a reusable workflow that both callers share;. The publish job verifies the build's own sums and then recomputes `sha512sums.txt` over the merged set, so a wheel from another commit still cannot be attached and every published asset can be verified after download. No new input reaches a shell, and no new secret, write permission or outbound request is added. Sources: GitHub Actions security hardening (artifact trust, token scope), CWE-829 and CWE-1104. | — | — | `tests/test_nightly_build_workflow.py`; `tests/test_native_wheels_workflow.py`; the `nightly-build` workflow |
| V24 | 2026-12-09 | No findings | Nightly source check (`plugins/softwareupdate/version_checks/github_nightly.py`, `plugins/softwareupdate/sources.py`, `plugins/softwareupdate/__init__.py`) and wheel download names (`util/net.py`) | The new `nightly` source requests the rolling release from a fixed `api.github.com` endpoint with the configured GitHub token, reads the version from untrusted wheel filenames, and lets the update install the selected wheel asset. Probes: (1) malformed wheel names and mixed-version releases must not select an artifact; (2) a release asset must not redirect the download away from the configured repository; (3) the token must not reach a log or the release page; (4) the downloaded file name must stay a valid wheel name so pip does not reject the nightly's `+` local version; (5) the change adds no route, setting, shell call or file write, and the existing pip/download path still performs the install. Sources: GitHub REST releases documentation, PEP 427 and PEP 440, `packaging.utils.parse_wheel_filename` and Werkzeug `secure_filename` documentation, OWASP SSRF Prevention and Deserialization cheat sheets; CWE-20, CWE-22, CWE-494, CWE-829 and CWE-918 checked. | — | `InvalidWheelFilename` is ignored, exactly one version may appear among the wheels, the chosen asset URL must be `https://github.com/<user>/<repo>/releases/download/<tag>/`, drafts and 404s mean "no nightly", and the token is only an `Authorization` header. A valid wheel name keeps its `+` local version instead of being run through `secure_filename`; only the basename is kept and `parse_wheel_filename` validates it. | `tests/plugins/softwareupdate/test_github_nightly.py`; `tests/plugins/softwareupdate/test_source_switch.py::test_asset_override_is_used_for_the_update`; `tests/plugins/softwareupdate/test_sources.py`; `tests/util/test_net.py::test_sanitize_download_filename` |
| V25 | 2026-12-09 | Hardened | Settings webcam compatibility shim (`static/js/app/viewmodels/settings.js`) | The shim that maps the pre-1.9 webcam settings onto the new `webcam` section built a fresh `Error` and logged its full stack on every read of a deprecated key. Webcam views read these values on every render, so a normal page grew the browser console without bound and, with the developer tools open, stalled the UI. Checked that reads and writes still only touch the existing settings observables, that no new request, parser, storage or credential path is added, and that the fixed warning names the key but carries no call-site, URL or user data. Sources: CWE-400 (uncontrolled resource consumption), CWE-209 (generated error message containing sensitive information), OWASP Logging cheat sheet; browser console memory behaviour observed in the 2026-12-09 console capture. | [CWE-400](https://cwe.mitre.org/data/definitions/400.html) | The accessor warns once per deprecated key without constructing or logging a stack trace, and is installed once per view model so a settings refresh no longer replaces it or resets the warning state. The WebRTC alias now points at `streamWebrtcIceServers`, the key the webcam API actually returns. | `tests/static/js/test-settings.js` (the "deprecated webcam accessors warn once" and "deprecated webcam WebRTC accessor" tests) |
| V26 | 2026-12-09 | Hardened | Inherited behavior characterization (`util/gcodeInterpreter.py`, `server/__init__.py`) | The native G-code backend now steps aside when a caller passes a per-line throttle, so the analysis CLI keeps its host-friendly pacing on wheels that include the extension; the server constructor keeps the heartbeat timer it starts, so `stop()` can cancel it. Checked that neither change adds a route, parser, file write, outbound request or permission path: the throttle branch still reads the same file through the Python reference, and the heartbeat is the same local timer. The sanitization, settings, files API and session tests in this change pin existing surfaces and add no new ones. Sources: CWE-400 (resource consumption) and CWE-404 (improper resource shutdown) checked; the native boundary record is V18, the stop path V13/V20. | - | The native path is skipped when `throttle` is set; the heartbeat timer exists before `_setup_heartbeat_logging()` stores it. | `tests/util/test_gcode_native.py::test_a_throttle_keeps_the_python_reference`; `tests/server/test_server_shutdown.py::test_stop_cancels_the_heartbeat_timer`; `::test_register_shutdown_handlers_registers_stop` |
| V27 | 2026-12-09 | No findings | Performance comparison harness (`tools/perf/upstream_compare.py`, `PERFORMANCE.md`) | The harness starts a real server from a chosen source tree and measures it. Probes: (1) the server binds `127.0.0.1` only and every file it touches lives under a `tempfile.mkdtemp` basedir that is removed afterwards, so the user's real basedir and settings are never written; (2) the throwaway instance runs with CSRF protection and rate limiting off and a per-run admin account whose random password is passed as an argument to `user add`; that account exists only inside the disposable basedir, grants nothing outside it, and the password is never written to a report or log; argv exposure is limited to the same OS user while the command runs; (3) outbound fetches from announcements and update checks are pointed at a closed local proxy, so measurement time does not depend on a network service and nothing leaves the machine; (4) the report contains timings, versions and entry counts only, and no token, path or user data. No route, parser or dependency is added to the application. Sources: OWASP Top 10 A01:2025 and A04:2025, OWASP Session Management and Logging cheat sheets, CWE-214, CWE-306 and CWE-311 checked. | - | `127.0.0.1` bind, disposable `mkdtemp` basedir, random per-run password and a closed proxy for outbound calls. | `tests/test_upstream_compare.py` |
| V28 | 2026-12-09 | No findings | Webcam stream visibility (`static/js/app/viewmodels/control.js`, `plugins/classicwebcam/static/js/classicwebcam.js`) | The webcam is now unloaded when its main tab or the browser tab is not visible, and the classic webcam plugin tears down HLS and WebRTC as well as the MJPEG image. Checked that the change adds no route, parser, storage path, dependency or credential; the only outbound request is still the configured stream URL, with the same origin and credentials as before. The tab id read from the DOM is compared only and never interpolated into HTML, and `onWebcamVisibilityChange(visible)` keeps its documented signature so third-party webcam view models continue to work. Sources: OWASP Top 10 A01:2025 and A05:2025, OWASP XSS Prevention cheat sheet, CWE-79, CWE-200 and CWE-400 checked; MDN `IntersectionObserver`, `HTMLMediaElement.load()` and `RTCPeerConnection.close()` documentation. | - | The stream is gated on the visible webcam, the active main tab and the browser tab; HLS is destroyed and its video reset, the WebRTC peer connection is closed, and the MJPEG image is set to the transparent GIF. | `tests/static/js/test-control.js` ("webcam visibility follows the host tab and the browser tab"; "a relocated webcam still belongs to the control tab"); `tests/static/js/test-classicwebcam.js` ("stopping unloads every stream type"; "a hidden HLS stream is unloaded even on safari"; "safari still keeps an mjpeg stream loaded"; "scheduling an unload replaces the previous timer") |
| V29 | 2026-12-10 | Hardened | Settings payload cache (`server/api/settings.py`, `settings/__init__.py`) | `GET /api/settings` now caches the serialized payload, which is redacted per user and carries plugin settings, so the cache is a new confidentiality boundary. Probes: (1) a shared key would serve one user's redacted payload to another - restrictions are a function of the user's needs set, so that set is in the key; (2) a hit must not bypass authorization - the `SETTINGS_READ` gate still runs on every request before the cache is consulted, and the ETag includes needs, first-run access and the requested API version so a permission or shape change revalidates; (3) a cached payload surviving a write - the key carries the settings generation, which every mutation bumps, plus the serving SettingsPlugin implementations (identifier, version, instance) so enable/disable/reload rebuilds; (4) gcode script files change without a settings mutation (`saveScript` writes files), so their name/size/mtime signature is in the key and in the ETag, where it was previously a blind spot; (5) unbounded growth - the cache is capped at 64 entries. No plugin-visible API changes: `Settings.generation` is additive and `tests/plugin/test_api_compatibility.py` stays green. Dynamic values plugins compute outside the settings map and the legacy serial port list are frozen until a key component changes, as documented in the module. Sources: OWASP Web Cache Security cheat sheet ("Protect application-level caches": enforce authorization before returning cached data, include authorization-relevant dimensions in the key), RFC 9111 HTTP Caching, CWE-524, CWE-672 and CWE-400 checked. | [CWE-524](https://cwe.mitre.org/data/definitions/524.html), [CWE-672](https://cwe.mitre.org/data/definitions/672.html), [CWE-400](https://cwe.mitre.org/data/definitions/400.html) | Cache key = settings generation + SettingsPlugin fingerprint + user needs set + legacy-API flag + webcam-inclusion flag + gcode script file signature; permission gate precedes every cache lookup; ETag hashes the same dimensions instead of a repr of the effective config plus a full plugin-settings rebuild. | `tests/server/api/test_settings_api.py::test_settings_cache_does_not_bypass_the_permission_gate`; `::test_settings_cache_separates_permission_variants`; `::test_settings_cache_separates_api_shapes`; `::test_settings_payload_is_cached_until_settings_change`; `::test_settings_cache_picks_up_script_file_changes`; `::test_settings_post_with_only_scripts_returns_fresh_payload`; `tests/settings/test_settings.py::SettingsTest::test_settings_generation_property_tracks_the_map` |
| V30 | 2026-12-10 | Found, fixed | Plugin template collection (`server/views.py`) | When a plugin's template configs raised while `fetch_template_data` collected them, the exception was logged and the loop fell through with the per-plugin `includes` collection never assigned, so the page render died with `UnboundLocalError`. One broken plugin could take the UI down for every user, and the template lookup the upstream merge introduces can raise past `TemplateNotFound`. | [CWE-755](https://cwe.mitre.org/data/definitions/755.html) | Skip the plugin after logging, exactly as the template-data path above it already does; the other plugins' templates are still collected. | `tests/plugin/test_hook_failure_isolation.py::test_template_plugin_failure_does_not_stop_other_plugins`; `::test_template_type_hook_failure_does_not_stop_other_plugins` |
| V31 | 2026-12-10 | No findings | Upstream sync gate and incoming download behaviour (`.github/workflows/upstream-sync.yml`, `server/util/tornado.py`, `server/util/flask.py`) | The merged `StorageFileDownloadHandler` now honours `Range`: checked that the access validator and the storage, existence, capability and file-type checks all run before any byte is served, that an unsatisfiable range answers 416 with `bytes */<size>` and no body, that `Content-Range` and `X-Original-Content-Length` expose only the entry's size, and that the response stays `private` behind a weak per-entry ETag, so a range cannot become a cross-user read. `If-None-Match` now takes precedence over `If-Modified-Since` (RFC 9110 §13.2.2), which narrows freshness rather than widening it. The unit suite is now `continue-on-error`; checked the ordering that keeps that safe: the audit, the commit and the pull request still run, the pull request is left a draft, and a final step fails the run, so a red tree is never presented as ready and the job still pushes only a branch. No new route, parser, secret or plugin-visible API. Sources: RFC 9110 §§13.1.2, 13.2.2, 15.4.5; OWASP Web Cache Security and File Upload cheat sheets; CWE-22, CWE-200, CWE-400 and CWE-524 checked. | - | - | `tests/server/util/test_storage_download_handler.py`; `tests/server/util/test_flask_decorators.py::test_with_revalidation_checking_prefers_etag_over_lastmodified`; `tests/test_upstream_sync_workflow.py::test_a_failing_unit_suite_does_not_stop_the_rest_of_the_job` |
| V32 | 2026-12-10 | No findings | Benchmark sample counts (`tests/performance/policy.py`, `tests/performance/test_manifest.py`, `tests/performance/test_perf_*.py`) | The fixed-round benchmarks now take 200 samples (startup 5) from one module instead of literal calls. Checked the new surface: the counts are fixed integers with no environment, file or network input; the AST guard fails on a literal round count but executes no repository code beyond parsing it; and the extra time is bounded (under 0.1 s on the pull request job, about two seconds for the nightly startup benchmark), so a bad value cannot exhaust a runner. No route, parser, storage, secret or outbound request is added. Sources: pytest-benchmark documentation for `benchmark.pedantic` and `--benchmark-max-time`, GitHub Actions runner usage limits, CWE-400 checked and bounded. | - | `FIXED_ROUNDS = 200`, `STARTUP_ROUNDS = 5`; every `pedantic` call reads them from `policy.py`. | `tests/performance/test_manifest.py::test_fixed_round_benchmarks_use_the_sample_policy`; `task test-performance` |
| V33 | 2026-12-10 | No findings | Plugin timings (`plugin/timings.py`, `plugin/core.py`, `server/api/plugins.py`, `plugins/pluginmanager/`, `plugins/health_check/`) | Checked the new `GET /api/plugins/timings` route: it takes no input, reads only the in-memory recorder and returns plugin identifiers, hook or method names and durations inside the measurement window - no paths, user names, settings or secrets. It is gated behind `Permissions.PLUGIN_PLUGINMANAGER_MANAGE` (403 otherwise) and versioned like the rest of the API. The Plugin Manager table renders those fields through Knockout `text:` bindings; the health check only reads the same recorder and links to the table. Recorder memory is bounded per entry (500 samples or 24 h, whichever is smaller), so sustained printing cannot grow it without bound. Sources: OWASP Top 10 A01:2025 Broken Access Control, OWASP Authorization and Logging cheat sheets, CWE-200, CWE-400 and CWE-862 checked. | — | — | `tests/plugin/test_timings.py`; `tests/server/api/test_plugins_api.py` (403, shape, empty, API version 2); `tests/plugins/health_check/test_health_check.py` (plugin timings check) |
| V34 | 2026-12-10 | No findings | E2E runner image (`.github/workflows/e2e-tests.yml`) | The E2E job moved from `ubuntu-latest` to the pinned `ubuntu-24.04` image: E2E is the only job that installs packages from apt, and while the rolling label had just moved to 26.04 one runner came up with an apt index that held only the Microsoft repository, which failed the job before any test ran (run 48646128349; the other nine shards on the same commit passed and a re-run on the same image was green, so that failure was the VM rather than the image). Checked the surface: the change only selects the runner image and adds no step, script, secret, permission or network call; the job keeps `permissions: contents: read`, its checkout stays `persist-credentials: false`, and the pinned image is an older LTS rather than a newer one, so it adds no new package source to the job. A pinned label also stops an image rollover from silently changing the toolchain that runs untrusted pull-request code for E2E. Sources: GitHub Actions runner-images documentation on supported `ubuntu-*` labels, the `OctoPrint/actions/e2e` action definition, CWE-1104 and CWE-1357 checked. | — | `runs-on: ubuntu-24.04` in `.github/workflows/e2e-tests.yml` | — |
| V35 | 2026-12-10 | No findings | E2E runner image (`.github/workflows/e2e-tests.yml`) | The E2E job moved from `ubuntu-latest` to the pinned `ubuntu-24.04` image because a rolling `ubuntu-26.04` build reached it without the Ubuntu apt sources, which made the browser dependency install fail before any test ran. Checked the surface: the change only selects the runner image and adds no step, script, secret, permission or network call; the job keeps `permissions: contents: read`, its checkout stays `persist-credentials: false`, and the pinned image is an older LTS rather than a newer one, so it adds no new package source to the job. A pinned label also stops an image rollover from silently changing the toolchain that runs untrusted pull-request code for E2E. Sources: GitHub Actions runner-images documentation on supported `ubuntu-*` labels, the `OctoPrint/actions/e2e` action definition, CWE-1104 and CWE-1357 checked. | — | `runs-on: ubuntu-24.04` in `.github/workflows/e2e-tests.yml` | — |
| V36 | 2026-12-10 | Hardened | Plugin compatibility probes (`tools/ci/plugin_compat.py`, `tools/ci/plugin_compat_manifest.json`, `.github/workflows/plugin-compat.yml`) | The weekly workflow downloads a pinned third-party plugin archive, pip-installs it and runs it in-process on an ephemeral runner: code execution of repository-external code in CI, plus outbound downloads to plugins.octoprint.org, PyPI and github.com when the manifest is regenerated or a probe runs. Probes: (1) a manifest plugin id reaching a shell unquoted could inject commands into the probe step; (2) a spoofed archive URL could point pip at attacker-controlled code beyond the curated list; (3) probed code inherits the job token and network, so it could exfiltrate credentials or abuse the runner; (4) a plugin that hangs or loops forever could hold the runner until the platform kills it; (5) the throwaway basedir disables access control and carries a fixed dummy API key, which must never escape the disposable directory. Sources: GitHub Docs "Security hardening for GitHub Actions" and "Keeping your GitHub Actions and workflows secure"; OWASP Top 10 A03:2025 Software Supply Chain Failures and the Software Supply Chain cheat sheet; zizmor `template-injection`, `unpinned-uses` and `excessive-permissions`; CWE-78, CWE-400, CWE-494 and CWE-829 checked. | [CWE-829](https://cwe.mitre.org/data/definitions/829.html), [CWE-494](https://cwe.mitre.org/data/definitions/494.html) | Schedule and manual dispatch only, never `pull_request`; top-level `contents: read`, every checkout `persist-credentials: false`, no secret read anywhere in the workflow, and the matrix is advisory (`continue-on-error`) so a malicious or broken plugin cannot block merges. The plugin id reaches the shell only through `PLUGIN_ID` from the matrix environment, never interpolated into a `run` script. Archives are pinned to a release tag in the checked-in manifest and `validate_install_url` refuses anything but an https github.com URL before pip sees it. Job `timeout-minutes` (20) and the probe boot timeout bound a hanging plugin; the dummy API key and disabled access control exist only in the per-job temporary basedir on the ephemeral runner. Residual risk is the accepted row 12 position: plugin archives are unsigned, and tag pinning over https is the integrity control there is. | `tests/test_plugin_compat_workflow.py`; `tests/test_plugin_compat.py::test_validate_install_url_rejects_anything_but_https_github` |
| V37 | 2026-12-11 | No findings | Plugin wheel drag & drop (`plugins/pluginmanager/static/js/pluginmanager.js`, `tests/playwright/specs/plugin-manager.spec.js`) | A `.whl` dropped anywhere in the UI opens Settings → Plugin Manager → "Install new Plugins..." and asks for confirmation before installing. Probes: (1) authorization - the drop listener does nothing unless the user holds `PLUGIN_PLUGINMANAGER_INSTALL`, and the same permission, a recent-credentials check and the extension allowlist still gate `POST /plugin/pluginmanager/upload_file`; (2) the drop cannot skip the third-party plugin risk acknowledgement, because it opens the install dialog through `showRepository`; (3) the dropped file name is inserted with `.text()` into the confirmation, not as HTML, so a crafted name cannot inject markup; (4) nothing is installed until the user presses Install, and the handler stops propagation so the file manager does not also store the wheel as a printable file; (5) no new route, parser, storage path, dependency, subprocess or outbound request is added. Sources: OWASP File Upload, Cross Site Scripting Prevention and Authorization cheat sheets; CWE-434, CWE-79 and CWE-862 checked; jQuery event propagation and blueimp jQuery-File-Upload `add` API documentation. | — | — | `tests/playwright/specs/plugin-manager.spec.js` ("a dropped wheel opens the plugin manager and asks before installing", asserts no upload request before the confirmation) |
| V38 | 2026-12-09 | Found, fixed | Resume from g-code line (`server/api/job.py`, `printer/resume.py`, `printer/standard.py`, `plugins/serial_connector/`, `templates/dialogs/resume.jinja2`) | New `GET /api/job/resume` (STATUS) and `POST /api/job/resume` surfaces; the POST accepted a user-supplied g-code preamble but required only `PRINT`. A user with `PRINT` but without `CONTROL` could therefore send arbitrary g-code through the preamble (EEPROM writes, emergency stop, firmware update), bypassing the `CONTROL` requirement on `/api/printer/command`. Review also probed the file scan, line/offset validation, recovery YAML read, preamble length/comment handling, the UI gating and the absence of user-controlled paths or shell/outbound calls; the remaining surfaces held. Sources: OWASP A01:2025 Broken Access Control, OWASP Authorization Cheat Sheet, CWE-862, CWE-863, `docs/security.md` §3 row 17 (physical safety). | [CWE-862](https://cwe.mitre.org/data/definitions/862.html), [CWE-863](https://cwe.mitre.org/data/definitions/863.html) | Require both `PRINT` and `CONTROL` on the POST route, gate the sidebar entry point on both permissions, document the requirement, and keep `GET` on `STATUS` (it returns job metadata only). Preamble input is capped at 500 lines / 200 characters per line; the resume line must be a positive integer and the byte offset must fall on a line boundary; the g-code file is resolved through the file manager and never written. | `tests/server/api/test_job_permissions.py::test_post_requires_control`; `::test_post_allows_print_and_control`; `tests/printer/test_resume.py::TestRequestValidation`; `tests/printer/test_resume_info.py::test_resume_refuses_when_unsafe` |
| V39 | 2026-12-10 | No findings | Timelapse low-disk stop (`timelapse.py`, `events.py`, `schema/config/webcam.py`, `server/api/timelapse.py`, `static/js/app/viewmodels/timelapse.js`, `templates/tabs/timelapse.jinja2`) | Checked the new surfaces: the `webcam.timelapse.stopOnLowDisk` setting, parsed and validated on the existing `TIMELAPSE_ADMIN`-gated `POST /api/timelapse` (invalid values are a 400) and persisted through the existing settings path; a cached (5 s) `shutil.disk_usage` on the server-configured capture directory, whose path is never taken from request input, with a failing stat failing open at debug level instead of stopping capture; the new `CaptureDiskFull` event, whose payload carries only the GCODE basename, free/critical bytes and a frame count — no file paths — and which fires once per print, so neither the event log nor the toast can flood; and the tab template, which renders only static translated strings. No new route, upload, parser, subprocess, outbound request, storage path or dependency. Sources: Python `shutil.disk_usage` documentation; OWASP Logging cheat sheet; CWE-400 (uncontrolled resource consumption, the disk-exhaustion failure this guards against). | — | — | `tests/timelapse/test_timelapse.py` (the low-disk-space tests: stop at critical, warn once, disabled keeps capturing, cached check, failed stat); `tests/server/api/test_timelapse_api.py`; `tests/static/js/test-timelapse.js`; `python tools/ci/check_security_log.py` |
| V40 | 2026-12-12 | No findings | Settings dialog search (`templates/dialogs/settings.jinja2`, `static/js/app/viewmodels/settings.js`, `static/less/octoprint.less`, `tests/playwright/specs/settings-search.spec.js`) | A new client-side input, a keyboard handler and a scan of the rendered settings DOM. Probes: (1) the scan reads only the text of labels, headings and `.help-block` elements inside `#settings_dialog_content` that the current user already sees after the existing permission checks; it does not read form values, settings payloads, plugin storage or anything outside the dialog, so it cannot widen what the user may view; (2) result rows render with Knockout `text:` bindings, never `html:`, so a label or plugin-provided template text containing markup is displayed literally and cannot become a DOM XSS sink, and the query only reaches the input as its value, never as markup or an attribute; (3) matching is literal substring matching on normalized text, never a regular expression built from the query, so a query cannot cause runaway backtracking or inject syntax; (4) the `Ctrl/Cmd+F` handler and the Escape layering act only while the dialog is visible, and the Escape handler consumes its own `keyup` so a query-clearing Escape cannot also close the dialog; (5) no route, request, parser, storage, subprocess, dependency or outbound call is added; the index is rebuilt per query from the live DOM; (6) when a UI plugin hides the menu column, only the search's own elements move into the replacement toolbar, selected by the plugin's stable container, and no plugin content is copied, re-rendered or executed. Sources: OWASP Cross Site Scripting Prevention cheat sheet, OWASP Input Validation cheat sheet, W3C ARIA Authoring Practices combobox pattern, CWE-79, CWE-20, CWE-400 and CWE-1021 checked. | [CWE-79](https://cwe.mitre.org/data/definitions/79.html) checked | Text bindings for every result field; no HTML string is built from the query or from the DOM. | `tests/static/js/test-settings.js` (the `settings search` tests: folding, ranking, cap, literal matching, collection, breadcrumbs, hidden-target fallback, selected result); `tests/playwright/specs/settings-search.spec.js` (focus, jump, nested tabs, plugin result, no match, Escape layering, axe scan) |
| V41 | 2026-12-12 | No findings | Slow plugin health check removal (`plugins/health_check/__init__.py`, `plugins/health_check/checks/plugin_timings.py`, `plugins/health_check/static/js/health_check.js`) | The health check read the plugin timings recorder and rendered plugin and hook names into the health check dialog. Removing it takes only that view away: the `GET /api/plugins/timings` route keeps its `PLUGIN_PLUGINMANAGER_MANAGE` gate and versioning, the recorder and its bounds stay untouched, and the Plugin Manager table still renders the same fields with `text:` bindings. No route, parser, upload, storage, subprocess, outbound request or dependency is added or changed; the removed HTML string built from recorder data was escaped and no code that interpolates recorder data into HTML remains. Sources: row V33 of this log; OWASP Top 10 A01:2025 Broken Access Control and A03:2025 Cross Site Scripting Prevention cheat sheet; CWE-79 and CWE-862 checked. | — | — | `tests/plugins/health_check/test_health_check.py` (registered check set no longer contains `plugin_timings`); `tests/server/api/test_plugins_api.py`; `python tools/ci/check_security_log.py` |
| V42 | 2026-12-12 | No findings | Upstream link guard (`.github/workflows/upstream-link-guard.yml`, `tools/ci/upstream_links.py`, `tests/test_upstream_links.py`, `tests/test_upstream_link_guard_workflow.py`) | A workflow rewrites upstream issue and pull request references in untrusted issue and pull request bodies, comments, reviews and review comments, then posts a bot comment built from the rewritten addresses. Probes: (1) `pull_request_target` carries a write token, so the job must never check out or execute pull-request code; it checks out only the default branch with `persist-credentials: false` and runs the checked-in script there. (2) Untrusted text reaches only two fixed regular expressions: the full `https://github.com/OctoPrint/<repository>/(issues\|pull)/<number>` URL and the bare `OctoPrint/<repository>#<number>` cross-reference; the rewrite replaces only the matched span and keeps the surrounding text, and turns the bare form into `[<repository>#<number>](https://redirect.github.com/...)` so the visible text stays what GitHub rendered before while the hyperlink points at the redirect host. (3) The generated comment contains only the rewritten addresses or those visible-text links, never the raw URL or the bare reference, so the guard cannot create the backlink it reports. (4) The token comes from `secrets.GITHUB_TOKEN`, goes only to the fixed `api.github.com` origin, and no request target is derived from the text. (5) Permissions are the minimum the write path needs (`issues: write`, `pull-requests: write`, `contents: read` for the checkout); a per-item concurrency group, a five-minute job timeout and a page cap bound repeated edits and long threads, and a failed write fails the run instead of silently leaving a backlink. (6) The comment is identified by a fixed marker and the bot login, so it is updated in place or deleted when no links remain instead of accumulating. (7) The one-time migration on 2026-12-12 rewrote 24 open issue bodies and restored the visible shorthand text; a fresh scan finds no non-compliant open item. Sources: GitHub Docs "Security hardening for GitHub Actions" and "Keeping your GitHub Actions and workflows secure" (`pull_request_target`, untrusted input, least privilege), GitHub REST documentation for issue comments and pull request reviews, zizmor `dangerous-triggers`, `unpinned-uses`, `excessive-permissions` and `template-injection`, OWASP Top 10 A03:2025 and A08:2025, CWE-20, CWE-79, CWE-94, CWE-284, CWE-400 and CWE-770 checked. | — | — | `tests/test_upstream_links.py`; `tests/test_upstream_link_guard_workflow.py`; `python tools/ci/check_security_log.py` |
| V44 | 2026-12-12 | No findings | CodeQL alert triage (`docs/security/codeql-triage.md`) | The 95 open code scanning alerts were triaged one by one. Five were fixed and three hardened in #97, 36 are vendored third-party code excluded from the analysis in #98, and 54 are dismissed in the code scanning UI with a recorded reason. Each dismissal is backed by the guard that makes it a false positive and the test that pins the guard, or by an accepted risk in §4.11–§4.13. Probes: (1) a dismissal whose guard lives in another function was re-read against the guard's current code, not against the alert text; (2) the path-injection dismissals were checked for a guard that resolves the path (`realpath`, `is_sub_path_of`) or a whitelist (upload ids) or an admin-only endpoint, never for "the input looks safe"; (3) the accepted risks were checked against the runtime behaviour: the legacy hash is verify-only and rewrites on login, SSDP has to bind all interfaces, and the MFA text is plugin-authored; (4) the fixed alerts have a failing test without the fix (QUnit for the three JavaScript sinks, pytest for the log value). Sources: OWASP Top 10 A01:2025, A03:2025 and A09:2025, OWASP Path Traversal, Logging and Cross Site Scripting Prevention cheat sheets, CWE-22, CWE-79, CWE-532, CWE-1333 checked; GitHub Docs on code scanning alert dismissals. | — | — | `docs/security/codeql-triage.md` (the row per alert and its pinned test); `python tools/ci/check_security_log.py` |



---

## 7. How to reproduce the checks

These are the commands the audit uses, and the ones a reviewer can repeat. They grow
as the checks land.

```bash
# Dependency audit and high-severity static analysis (the same commands CI runs)
task security

# Surface inventory: routes, sockets, shell calls, uploads, outbound requests, unsafe output
task security-audit

# The parts of the existing suite that already pin security behaviour
pytest tests/server/api/test_permissions.py tests/server/util/test_csrf.py \
  tests/access/test_sessions.py tests/access/test_login_failures.py \
  tests/plugins/appkeys/test_appkeys.py -q

# The findings in section 6, the reviewed public-route exceptions, and the physical path
pytest tests/security/test_boundaries.py tests/security/test_route_coverage.py \
  tests/server/util/test_sockjs.py tests/server/api/test_job_api.py \
  tests/printer/test_jobs.py -q

# The weekly upstream sync audit: its characterization tests and the §6 shape
pytest tests/upstream_sync -q
python tools/ci/check_security_log.py

# Routes without a permission decorator (the inventory marks them NONE)
python tools/security/inventory.py --stdout | grep "| NONE |"

# The same searches the inventory runs, for a quick manual look
rg -n "shell=True|subprocess\.|sarge\." src/octoprint
rg -n "\|safe|html:|Markup\(" src/octoprint/templates src/octoprint/plugins
rg -n "innerHTML|document\.write|new Function\(|eval\(" src/octoprint/static/js/app
```

A finding is reproduced by the test in `tests/security/` that fails without the fix,
not by a screenshot or a memory of a manual request.

---

## 8. Annotated reading list

Each entry says what it is good for, so a reader can go from "this is our rule" to
"this is why the rule exists" without guessing. It is a starting point: the audit
adds what it actually used, dated by the row.

- **OWASP Top 10 (current edition)** — the taxonomy the register is grouped by.
  <https://owasp.org/Top10/>
- **CWE Top 25** — the weakness names and IDs used in §6. <https://cwe.mitre.org/top25/>
- **OWASP Cheat Sheet Series** — the per-surface control lists: authorization, CSRF,
  XSS, file upload, SSRF, secrets, logging, sessions, command injection,
  deserialization, dependency management. <https://cheatsheetseries.owasp.org/>
- **OWASP Web Security Testing Guide** — how to actually exercise a control, useful
  when writing the reproduction. <https://owasp.org/www-project-web-security-testing-guide/>
- **PortSwigger Web Security Academy** — clear explanations of the exploit classes
  behind §3: access control, CSRF, SSRF, XSS, host header, command injection.
  <https://portswigger.net/web-security>
- **Flask security considerations** — sessions, cookies, CSRF, host headers, and what
  Flask does not do for you. <https://flask.palletsprojects.com/en/stable/web-security/>
- **Werkzeug documentation** — request parsing, file uploads, and the WSGI boundary.
  <https://werkzeug.palletsprojects.com/>
- **Tornado security guide** — the HTTP/WebSocket layer, cookies, and XSRF.
  <https://www.tornadoweb.org/en/stable/guide/security.html>
- **Python security considerations** — `subprocess`, `pickle`, `ssl`, and the
  standard-library warnings page. <https://docs.python.org/3/library/security_warnings.html>
- **pip-audit** — the dependency scan the CI floor will run.
  <https://pypi.org/project/pip-audit/>
- **Bandit** — the static analyser candidate, or ruff's `S` rules as the alternative.
  <https://bandit.readthedocs.io/>
- **GitHub Actions security hardening** — what `zizmor` enforces for the workflows.
  <https://docs.github.com/en/actions/security-for-github-actions/security-guides/security-hardening-for-github-actions>
- **NIST SSDF (SP 800-218)** — the supply-chain posture the pinning and review rules
  approximate. <https://csrc.nist.gov/pubs/sp/800/218/final>
- **OWASP Top 10 for LLM Applications** — prompt injection and excessive agency for
  the upstream sync auditor. <https://genai.owasp.org/llm-top-10/>
- **OpenCode agent permissions** — the action/resource allowlist the sync auditor
  runs under. <https://opencode.ai/docs/agents/#permissions>

```{toctree}
:hidden:

security-inventory.md
```
