# Plugin compatibility probes

`tools/ci/plugin_compat.py` and `tools/ci/plugin_compat_manifest.json` track whether
real OctoPrint plugins keep working unmodified on DecaPrint. The weekly
`Plugin compatibility` workflow (`.github/workflows/plugin-compat.yml`) runs the
probe; this document is the maintainer runbook.

## What is in the manifest

Two tiers, generated from <https://plugins.octoprint.org/plugins.json> by
`task plugin-compat-generate`:

| Tier | Rule |
| --- | --- |
| `org` | Every plugin whose repository homepage is under `github.com/OctoPrint/OctoPrint-` |
| `popular` | Third-party, not abandoned, at least 2,000 reporting instances per month (`stats.instances_month`) |

Entries that fail the metadata rules are recorded as `excluded` with a reason
instead of being dropped silently: abandoned, a repository `pythoncompat` that
excludes the CI interpreter (3.11), or an OctoPrint compatibility range whose
upper bound excludes the latest upstream release. Each entry pins the plugin to
its latest release tag (`pinned_ref` + `install_url`); there is deliberately no
`master.zip` fallback in the checked-in manifest.

## What a probe does

For one plugin, in the current environment (`task test-plugin-compat -- <id>`):

1. Downloads the pinned archive through `octoprint.util.plugins.prepare_install`
   — the same path the Plugin Manager uses, including `--no-build-isolation`
   for legacy `octoprint_setuptools` plugins — and pip-installs it.
2. Writes a throwaway basedir config (discovery disabled, virtual printer on,
   update/tracking/health network checks off) and merges the entry's `config`
   overrides.
3. In a fresh interpreter, initialises settings and the plugin system the
   way the server does (same inject factories, with probe components for
   the printer/slicing manager/file manager a headless probe does not run;
   the plugin manager and event bus are the real objects), asserts the
   plugin is enabled with an implementation, then calls the read-only mixin
   getters (`get_settings_defaults`, `get_template_configs`, `get_assets`,
   `get_blueprint`, `get_api_commands`, `is_wizard_required`).
4. Boots a real server on `127.0.0.1` (this is what covers `on_startup` and
   full initialization under a real server), waits for `/online.txt`, stops
   it, and scans the logs for this plugin's core load/enable/init failures
   and tracebacks through its module. A server that merely comes up is not
   a pass: OctoPrint logs plugin failures and carries on. Operational
   errors a plugin logs about its own state (an unconfigured MQTT broker,
   say) are not failures — the plugin loaded and enabled.

The result JSON records per-stage outcomes plus the detected target
(`decaprint` when `octoprint.__decaprint__` is set, else `upstream`).

## The baseline rule

A plugin is `included` only after passing a probe against the latest upstream
OctoPrint release recorded in the manifest. That separates the two failure
kinds in a weekly run:

- fail on upstream **and** DecaPrint → the plugin is already broken; `record`
  marks it `excluded` with the failing stage as the reason;
- pass on upstream, fail on DecaPrint → a DecaPrint regression. The entry
  stays `included`; the DecaPrint failure is the bug to fix.

To re-baseline (initially, quarterly, or after an upstream major release):
dispatch the workflow with `target=upstream`, download the
`plugin-compat-upstream-*` artifacts, and merge them:

```bash
mkdir results && # unpack the artifacts' result-*.json files here
python tools/ci/plugin_compat.py record results/result-*.json
```

Commit the manifest change with the workflow run link in the commit message.

## Refreshing the selection

Quarterly (or when a plugin drops out of the top tier): run
`task plugin-compat-generate`, review the diff — new popular entries arrive as
`candidate`, entries that stopped meeting the metadata rules arrive as
`excluded` — then re-run the baseline above so new candidates pass upstream
before the weekly DecaPrint probe means anything for them. Regeneration
preserves baseline records and per-plugin `config` overrides for plugins that
stay in the manifest, and a plugin previously excluded for failing the
upstream baseline becomes a `candidate` again so the refresh retries it.

Plugins that need a system binary or hardware to even install or import
(camera/ffmpeg stacks are the usual suspects) belong in `excluded` with that
reason rather than growing harness special cases.

## Status of the gate

Advisory. The weekly and dispatched runs are `continue-on-error`, results land
in the step summary and as artifacts, and no pull request is blocked by them.
The merge-blocking compatibility gate remains
`tests/plugin/test_api_compatibility.py`. Promoting the `org` tier to a
required check on pull requests that touch `src/octoprint/plugin/**` is the
planned next step once the baseline is clean.
