# Security

**Status:** skeleton, in progress. The policy in §1 is in force. The risk register
in §3 has no verdicts yet: every row is marked **under review** until the first full
sweep in [the roadmap](development/security-roadmap.md) probes it. No finding has been
recorded, because none has been searched for yet. This file becomes the definitive
record when that sweep lands, and from then on it is appended to, never rewritten.

**Companions:** [AGENTS.md](https://github.com/nicholasgower/DecaPrint/blob/dev/AGENTS.md)
for the non-negotiables an agent must not break,
[SECURITY.md](https://github.com/nicholasgower/DecaPrint/blob/dev/SECURITY.md) for the
incoming vulnerability-report policy,
[Security roadmap](development/security-roadmap.md) for the plan that fills this
record, [API authentication](api/authentication.rst) for API keys and app keys,
[Plugins](plugins/index.rst) for the contract an audit must not break,
`tests/security/` for the executable regressions, and the generated
[surface inventory](security-inventory.md) for the list of things there are to probe.

**Reviewed:** 2026-12-08, when the record was created. The first full review is
planned in the roadmap and is not yet recorded here. Sources are dated with the row
that uses them; §8 is the annotated reading list.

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
  fork. Its new routes, plugin boundaries and dependencies are triaged in the sync
  pull request or an immediate follow-up, and they get a row here.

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
applicable** means the pattern does not exist here; **Under review** means the first
sweep has not reached it yet.

Every row starts as **Under review**. The pattern column says what the sweep must
probe and where; it is a plan, not evidence.

| # | Risk | Verdict | DecaPrint-specific pattern and what the sweep checks | Enforced by | Residual / owner action |
| --- | --- | --- | --- | --- | --- |
| 1 | Session and login | Under review | The session and remember-me cookies and their flags (`server.cookies.secure`, `server.cookies.samesite`), session lifetime, login rate limiting, the recovery mode entry point, session fixation and logout. Files: `server/__init__.py`, `server/util/flask.py`, `access/`. | To be recorded | To be recorded |
| 2 | API authentication | Under review | `X-Api-Key` comparison, app-key minting and approval, and whether a bearer route can borrow a cookie session. Files: `server/api/__init__.py`, `server/util/flask.py`, `plugins/appkeys/`. | To be recorded | To be recorded |
| 3 | Authorization coverage | Under review | Every `@api.route` and blueprint route has a permission check or a documented public reason; role boundaries hold on each route. Files: `server/api/`, `server/views.py`, `access/permissions.py`, bundled plugins. | To be recorded | To be recorded |
| 4 | CSRF and CORS | Under review | Every mutation is a POST with a token or an explicit bearer exemption; `api.allowCrossOrigin` and the Tornado CORS handler; no state change on GET. Files: `server/__init__.py`, `server/util/tornado.py`, templates. | To be recorded | To be recorded |
| 5 | Clickjacking and headers | Under review | `X-Frame-Options` and the rest of the response headers; there is no Content-Security-Policy today, so framing is the only enforced control. File: `server/__init__.py`. | To be recorded | To be recorded |
| 6 | Template and DOM XSS | Under review | Jinja autoescape in core and plugin templates, `\|safe`, Knockout `html:` bindings, `innerHTML` in first-party JS, the Markdown/HTML sanitizer. | To be recorded | To be recorded |
| 7 | Plugin API boundary | Under review | Blueprint auth defaults, `SimpleApiPlugin` protection (opt-in today), template escape mode (opt-in today), hook argument trust, plugin-supplied URLs and static assets. Files: `plugin/`, `server/views.py`, `docs/plugins/`. | To be recorded | To be recorded |
| 8 | Upload handling | Under review | G-code upload, timelapse upload, plugin archive install, backup restore; size and type checks, temp files, archive extraction. Files: `server/api/files.py`, `plugins/pluginmanager/`, `plugins/backup/`, `plugins/softwareupdate/`. | To be recorded | To be recorded |
| 9 | Path traversal and file serving | Under review | Uploaded names, download paths, thumbnails, timelapse output, storage-backend differences, range requests. Files: `filemanager/`, `server/api/files.py`, `timelapse.py`. | To be recorded | To be recorded |
| 10 | Command execution | Under review | System command subscriptions and `shell=True`, `sarge` calls, software-update commands, plugin-manager `pip` arguments, argument quoting and working directory. Files: `events.py`, `util/`, `plugins/softwareupdate/`, `plugins/pluginmanager/`. | To be recorded | To be recorded |
| 11 | SSRF and outbound requests | Under review | Update checks, plugin repository, webcam proxy, slicer profiles, connectivity checks; fixed hosts, redirects, timeouts, size caps, and whether a user value can become a URL. Files: `plugins/softwareupdate/`, `plugins/pluginmanager/`, `slicing/`, `util/`. | To be recorded | To be recorded |
| 12 | Supply chain | Under review | Plugin installs from repository, zip and URL; PyPI resolution; vendored front-end libraries; GitHub Actions pinning; advisory response. Files: `pyproject.toml`, `plugins/pluginmanager/`, `static/js/lib/`, `.github/`. | To be recorded | To be recorded |
| 13 | Secrets at rest and in logs | Under review | `config.yaml` permissions and contents, `server.secretKey` generation, masking in `/api/settings` and logs, what a backup archive contains. Files: `settings/`, `server/`, `plugins/backup/`. | To be recorded | To be recorded |
| 14 | Transport assumptions | Under review | There is no TLS by default; the app trusts a proxy when configured. Proxy-header handling, mixed content, HSTS absence, and what is exposed on a LAN. Files: `server/__init__.py`, deployment docs. | To be recorded | To be recorded |
| 15 | Denial of service and resource exhaustion | Under review | Upload size, G-code analysis, SockJS message flood, websocket connections, timelapse rendering, zip extraction; request and message caps and rate limits. | To be recorded | To be recorded |
| 16 | Error disclosure | Under review | Debug mode, 500 pages, API error bodies, exception text in logs, the error-tracking plugin's payload. Files: `server/views.py`, `server/api/`, `plugins/errortracking/`. | To be recorded | To be recorded |
| 17 | Physical safety | Under review | The command path from a request to the serial line: who can send G-code, whether temperatures and motion are bounded, what a cancel does, and how a firmware error is surfaced. Files: `printer/`, `plugins/serial_connector/`. | To be recorded | To be recorded |
| 18 | Inherited drift | Under review | Each `upstream` sync is a change to this fork; new routes, plugin boundaries and dependencies are triaged and recorded. File: `.github/workflows/upstream-sync.yml`. | To be recorded | To be recorded |
| 19 | Security fix vs plugin API | Under review | A fix may not break a plugin: additions are appended with optional parameters, aliases and shims stay indefinitely, and the frozen snapshot only grows. Files: `plugin/`, `tests/plugin/_plugin_api_snapshot.json`. | To be recorded | To be recorded |
| 20 | Deserialization and parser trust | Under review | YAML loading of configuration and events, JSON parsing of API and SockJS payloads, pickle or similar in migrations, plugin data, and archive/manifest parsing. Files: `settings/`, `events.py`, `server/api/`, `plugins/`. | To be recorded | To be recorded |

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
5. **Physical safety ultimately depends on the firmware.** The application can bound
   what it sends and refuse obvious nonsense; it cannot replace a thermal fuse or a
   firmware watchdog. The command-path audit is about integrity, not a safety
   certification.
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

---

## 5. Using the record

- **Regenerate the surface list:** `task security-audit` (or
  `python tools/security/inventory.py`). The generated
  [inventory](security-inventory.md) is reviewed into §3; it is not a substitute for
  reading the code.
- **Add a finding:** append a row to §6 with the ID, date, kind, area, what was found,
  the CWE, the fix, and the test. Never delete or renumber an earlier row.
- **Add a `no findings` row:** name the surfaces, the sources consulted, and the tests
  that now pin the behaviour. "Reviewed and clean" must be distinguishable from "not
  reviewed".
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
exploit was shown, but a guard was added), or **No findings** (the surfaces were
checked and the code held). For a row that maps to a §3 risk, the sources are that
risk's list in §3.1; a `no findings` row names its own sources in the finding cell.

Copy this shape for a new audit:

```
| V1 | YYYY-MM-DD | No findings | <feature> | Checked <surfaces>; no hole found. Sources: <pages>. | — | — | <tests that pin the behavior> |
```

| ID | Date | Kind | Area | Finding or hardening | CWE | Fix | Regression test |
| --- | --- | --- | --- | --- | --- | --- | --- |
| — | — | — | — | The log starts with the first full sweep. It must not be opened with a placeholder row: an empty log means "no feature has been audited yet", which is the truth today. | — | — | — |

---

## 7. How to reproduce the checks

These are the commands the audit uses, and the ones a reviewer can repeat. They grow
as the checks land.

```bash
# Surface inventory: routes, sockets, shell calls, uploads, outbound requests, unsafe output
task security-audit

# The parts of the existing suite that already pin security behaviour
pytest tests/server/api/test_permissions.py tests/server/util/test_csrf.py \
  tests/access/test_sessions.py tests/access/test_login_failures.py \
  tests/plugins/appkeys/test_appkeys.py -q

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

```{toctree}
:hidden:

security-inventory.md
```
