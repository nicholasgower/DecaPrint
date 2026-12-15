# OctoPrint-DecaPrintSwitch

A small OctoPrint plugin that adds a way back to DecaPrint while OctoPrint is
running. It registers a `decaprint` target with the bundled Software Update
plugin and adds a settings panel with a **Switch to DecaPrint** button.

On DecaPrint itself the plugin stays dormant: it returns no update check, no
template and no assets when `octoprint.__decaprint__` is set. On Windows it is
also dormant, matching the software update plugin's platform guard. If the
Software Update plugin is disabled or unavailable, the plugin hides its
settings panel and assets so no button that cannot work is shown.

## Install

Build the wheel from this directory with:

```
python -m pip wheel . --no-deps -w dist
```

Setuptools normalizes the distribution name in the filename, so this writes
`dist/octoprint_decaprintswitch-0.1.0-py3-none-any.whl`. Through OctoPrint's
Plugin Manager, upload that wheel, or install it directly on the host:

```
pip install dist/octoprint_decaprintswitch-0.1.0-py3-none-any.whl
```

OctoPrint must restart once, then the panel appears under Settings > DecaPrint.

Requires Python 3.9 or newer on the OctoPrint host, matching released stock
OctoPrint 2.0.x releases. The plugin code uses no 3.10+ or 3.11+ language
features.

## Requirements

The host must run the bundled **Software Update** plugin, because the switch is
performed through it. When that plugin is disabled or missing, the settings
panel and button are hidden. The switch itself is only offered on non-Windows
systems.

## License

AGPL-3.0-or-later.
