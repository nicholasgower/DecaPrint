"""Plugin manager double."""

from __future__ import annotations


class RecordingPluginManager:
    """Minimal stand-in for :class:`octoprint.plugin.PluginManager`.

    Only the parts the application touches during a request or a print job are
    implemented; everything else raises ``AttributeError`` so a test notices
    when the contract grows.
    """

    def __init__(self, hooks=None, implementations=None) -> None:
        self.hooks = hooks or {}
        self.implementations = implementations or {}
        self.messages: list[tuple[str, object]] = []

    def get_hooks(self, hook, *args, **kwargs):
        return self.hooks.get(hook, {})

    def get_implementations(self, *types, **kwargs):
        return self.implementations.get(types, [])

    def send_plugin_message(self, plugin, data, *args, **kwargs):
        self.messages.append((plugin, data))
