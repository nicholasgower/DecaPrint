# DecaPrint Switch plugin

A small basedir plugin that adds a way back to DecaPrint while OctoPrint is
running. It registers a `decaprint` target with the bundled Software Update
plugin and adds a settings panel with a **Switch to DecaPrint** button.

On DecaPrint itself the plugin stays dormant: it returns no update check, no
template and no assets when `octoprint.__decaprint__` is set. On Windows it is
also dormant, matching the software update plugin's platform guard. If the
Software Update plugin is disabled or unavailable, the plugin hides its
settings panel and assets so no button that cannot work is shown.

## Current delivery

This folder is shipped as package data with DecaPrint. The core's Software
Update plugin copies it into `<basedir>/plugins/decaprint_switch/` on startup
and before switching to OctoPrint. It is a basedir plugin, not part of the
`octoprint` distribution, so replacing that distribution keeps it. The installed
copy carries a `.decaprint-managed` marker.

## Planned standalone distribution

The plugin is deliberately self-contained so it can be extracted into a normal
pip-installable plugin later. It uses only public plugin APIs:

- `octoprint.plugin.AssetPlugin` and `TemplatePlugin`
- the `octoprint.plugin.softwareupdate.check_config` hook
- the JS client `OctoPrint.plugins.softwareupdate.update(targets, force)`
- `getattr(octoprint, "__decaprint__", False)` for the dormant-on-DecaPrint
  behaviour (the attribute is simply absent on upstream OctoPrint)

To publish it as `OctoPrint-DecaPrintSwitch`:

1. The publishable distribution lives in `standalone/decaprint_switch/` with
   this layout:

   ```
   standalone/decaprint_switch/pyproject.toml
   standalone/decaprint_switch/README.md
   standalone/decaprint_switch/src/octoprint_decaprintswitch/__init__.py
   standalone/decaprint_switch/src/octoprint_decaprintswitch/templates/decaprint_switch_settings.jinja2
   standalone/decaprint_switch/src/octoprint_decaprintswitch/static/js/decaprint_switch.js
   ```

   Its `pyproject.toml` is the packaging skeleton; build a wheel with
   `python -m pip wheel . --no-deps -w dist` from that directory, which writes
   `dist/octoprint_decaprintswitch-0.1.0-py3-none-any.whl` (setuptools
   normalizes the distribution name in the filename). The plugin code and
   assets duplicate this folder on purpose until the extraction is complete,
   so keep the two copies identical.

2. Publish it to PyPI.

3. Add `OctoPrint-DecaPrintSwitch>=0.1.0` to DecaPrint's `pyproject.toml`
   dependencies.

4. Teach `sources.ensure_switch_plugin()` to prefer the installed distribution:
   if `importlib.metadata.version("OctoPrint-DecaPrintSwitch")` resolves, skip
   the basedir copy and remove an existing `.decaprint-managed` copy so the pip
   package and the basedir copy cannot both load. Keep the copy as a fallback
   for installs where the dependency is unavailable.

5. Keep the fork URL, branch and `DECAPRINT_PIP` target in sync with
   `CORE_SOURCES["decaprint"]` in the software update plugin's `sources.py`.

The distribution must remain installable on stock upstream OctoPrint: the
absence of `__decaprint__` is what makes it active there. Its Python
requirement is `>=3.9,<4`, matching released stock OctoPrint 2.0.x releases,
and the plugin code avoids newer syntax so it runs across that range. Do not
import private core
modules from this plugin.
