# CodeQL alert triage

This is the per-alert record behind the CodeQL code scanning dismissals, kept next to
`docs/security.md` §6 (which records the audit itself). A dismissal is only valid here
with the guard that makes the alert a false positive, or with the accepted risk in §4
that covers it; a dismissal without one is a missing finding, not a closed one.

## Refresh and dismiss

```bash
# the open alerts, with rule and location
gh api "repos/nicholasgower/DecaPrint/code-scanning/alerts?state=open&per_page=100" \
  --jq '.[] | [.number, .rule.id, .most_recent_instance.location.path, .most_recent_instance.location.start_line] | @tsv'

# one alert, with its reason and the row below as the comment
gh api -X PATCH repos/nicholasgower/DecaPrint/code-scanning/alerts/<number> \
  -f state=dismissed -f dismissed_reason="false positive" \
  -f dismissed_comment="<why, guard and test from this table>"
```

`dismissed_reason` is one of `false positive`, `won't fix` or `used in tests`.
Alert numbers are a snapshot of one scan: a fix that moves the guarded line can close an
alert and open a new one at the new line, so match by rule, file and guard when
refreshing rather than by number alone.

## Snapshot

- 2026-12-13, `dev` at `80273ff`, CodeQL 2.27.6, GitHub default setup, 95 open alerts.
- Fixed in #97: 5. Hardened in #97: 3. Dismissed: 54. Removed from the scan as vendored
  code in #98: 36.

## Fixed in #97

| Alert | Rule | Location | Fix |
| --- | --- | --- | --- |
| #1 | `js/redos` | `static/js/app/viewmodels/settings.js` | `validURL` uses the URL parser instead of a nested-quantifier regex |
| #7 | `js/xss-through-dom` | `static/js/app/main.js` (`$.fn.lazyload`) | `data-src` is resolved and only `http:`/`https:` is loaded |
| #40 | `js/incomplete-sanitization` | `static/js/app/helpers.js` | every regex metacharacter is escaped |
| #41 | `js/incomplete-sanitization` | `static/js/login/login.js` | the MFA section is built with element creation, text and attrs |
| #43 | `py/clear-text-logging-sensitive-data` | `settings/__init__.py` | the rejected write logs the path, not the value |

## Hardened in #97

| Alerts | Rule | Location | Guard | Pinned by |
| --- | --- | --- | --- | --- |
| #92–#94 | `py/path-injection` | `server/views.py`, public `/i18n/<locale>/<domain>.js` | `locale` and `domain` must match anchored patterns (a dot is allowed inside the domain, never as a segment), the route answers 404 otherwise, and the etag/last-modified helpers return no files | `tests/server/test_views.py::test_i18n_route_rejects_path_segments`, `::test_i18n_args_reject_path_segments` |

CodeQL cannot see a guard that lives in another function, so these stay open as false
positives after the fix; the guard and the test are the reason they may be dismissed.

## Dismissed as false positive

| Alerts | Rule | Location | Why it is a false positive | Pinned by |
| --- | --- | --- | --- | --- |
| #54–#62 | `py/path-injection` | `settings/__init__.py` | `saveScript` resolves the target and requires `is_sub_path_of`; `_validate_folder` only receives the base folders from the configuration (`getBaseFolder`), which is admin-gated and never request input | `tests/settings/test_settings.py`, `tests/security/` |
| #63–#66 | `py/path-injection` | `plugins/backup/__init__.py` | the upload branch takes the path the server's upload staging wrote (`file.path`), not a client path; the JSON branch resolves and requires `is_sub_path_of`; restore is admin-only with fresh credentials | `tests/security/test_boundaries.py::test_backup_upload_name_cannot_escape_the_backup_folder` |
| #67–#72 | `py/path-injection` | `server/api/__init__.py` (`_test_path`) | `POST /api/util/test` is `ADMIN` + fresh credentials and exists to test a path the administrator chose; the result is a report about that path, not a file served to the caller | `tests/server/api/test_api_util_endpoints.py` |
| #73–#75 | `py/path-injection` | `util/__init__.py` (`atomic_write`) | a generic atomic writer; every caller validates the target it passes (settings save, script save with `is_sub_path_of`, plugin install into a temp dir) | `tests/settings/test_settings.py`, `tests/security/` |
| #76–#77 | `py/path-injection` | `plugins/pluginmanager/__init__.py` | the source is the server-staged upload (`file.path` from the upload handler); the route needs `PLUGIN_PLUGINMANAGER_INSTALL` and fresh credentials, and installing a plugin already means running its code (§4.1) | `tests/security/test_boundaries.py::test_plugin_archive_name_is_reduced_to_a_basename`, `tests/plugins/pluginmanager/` |
| #78–#79 | `py/path-injection` | `server/api/languages.py` | the locale is parsed with `babel.Locale`, the target is resolved and requires `is_sub_path_of`, and the route needs `SETTINGS` | `tests/server/api/test_languages_api.py` |
| #80–#83 | `py/path-injection` | `server/api/timelapse.py` | `realpath` plus `is_sub_path_of` plus `valid_timelapse`/`valid_timelapse_thumbnail` gate both the file and its thumbnail | `tests/server/api/test_timelapse_api.py` |
| #84 | `py/path-injection` | `server/util/tornado.py` (static file `.gz` probe) | the app's `path_validation` runs first and Tornado's `validate_absolute_path` runs before any body is served; the probe only tests a `.gz` sibling and sets `Content-Encoding` | `tests/server/util/`, `tests/playwright/specs/` |
| #85–#91 | `py/path-injection` | `server/upload.py` (chunked upload) | every path is built from an upload id that passed `UPLOAD_ID_PATTERN` (`^[A-Za-z0-9_-]{8,64}$`) in the calling method | `tests/server/test_upload.py` |
| #92–#94 | `py/path-injection` | `server/views.py` | hardened in #97, see above | `tests/server/test_views.py` |
| #51–#52 | `py/url-redirection` | `server/views.py` (login), `server/util/flask.py` (`redirect_to_tornado`) | the login target passes `validate_local_redirect` (no scheme, no netloc, path in an allowlist); the tornado target is an internal prefix appended to the app base URL | `tests/server/test_views.py`, `tests/server/util/` |
| #44–#45 | `py/clear-text-logging-sensitive-data` | `server/util/__init__.py` (`get_user_for_apikey`) | fixed as V1: the log names the plugin only, the key is never interpolated | `tests/security/test_boundaries.py::test_api_key_validator_error_does_not_log_the_key` |
| #46–#47 | `py/clear-text-logging-sensitive-data` | `util/net.py` | the log lines carry an interface address or the configured private subnet, never a credential | `tests/util/test_net.py` |
| #53 | `py/reflective-xss` | `server/util/tornado.py` (zip bundle) | the response is `application/zip` with an attachment disposition and a fixed file list; the bytes are not interpreted as markup | `tests/server/util/` |
| #18–#20 | `js/unsafe-jquery-plugin` | `static/js/app/main.js` (`$.fn.contextMenu`) | the selectors come from the binding value in the templates, which is a string literal, not user input | `tests/static/js/test-bindings.js` |

## Dismissed as won't fix (accepted risk)

| Alert | Rule | Location | Acceptance |
| --- | --- | --- | --- |
| #48 | `py/stack-trace-exposure` | `server/api/__init__.py` (MFA error text) | the value is the `WrongMfaCredentials` message an MFA plugin wrote for the user; plugins are trusted code (§4.1) and the app adds no traceback. §4.13 |
| #49 | `py/bind-socket-all-network-interfaces` | `plugins/discovery/__init__.py` | an SSDP multicast listener must bind all interfaces to receive the group. §4.12 |
| #95 | `py/weak-sensitive-data-hashing` | `access/users.py` (`create_legacy_password_hash`) | legacy SHA-512 is verify-only for hashes written before the Argon2/PBKDF2 migration and is replaced on the next successful login; new hashes never use it. §4.11 |

## Removed from the scan as vendored code (#98)

#2–#6, #8–#17, #21–#39 and #42, #50 are in `static/js/lib` (jQuery, Bootstrap 2, flot,
`jquery.bootstrap.wizard`), `static/vendor`, or the vendored SockJS server under
`src/octoprint/vendor`. They are tracked in `tools/security/vendored.json`, replaced only
by a new upstream release, and excluded by `.github/codeql/codeql-config.yml`; §4.10.
`tests/security/test_codeql_config.py` keeps the exclusion limited to those roots.
