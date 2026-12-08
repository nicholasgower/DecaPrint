"""Event manager double."""

from __future__ import annotations


class RecordingEventManager:
    """Records fired events instead of dispatching them.

    ``octoprint.events.eventManager()`` returns a process wide singleton, so
    tests that exercise code which fires events patch the module level name in
    the module under test with an instance of this class.
    """

    def __init__(self) -> None:
        self.fired: list[tuple[str, object]] = []
        self.registrations: list[tuple[str, object]] = []

    def fire(self, event, payload=None):
        self.fired.append((event, payload))

    def register(self, event, callback, *args, **kwargs):
        self.registrations.append((event, callback))

    def subscribe(self, event, callback, *args, **kwargs):
        self.register(event, callback, *args, **kwargs)

    def unregister(self, event, callback, *args, **kwargs):
        self.registrations = [
            entry for entry in self.registrations if entry != (event, callback)
        ]

    # -- assertions -----------------------------------------------------

    def names(self) -> list[str]:
        return [event for event, _ in self.fired]

    def payloads(self, event) -> list[object]:
        return [payload for name, payload in self.fired if name == event]

    def clear(self) -> None:
        self.fired.clear()

    def __len__(self) -> int:
        return len(self.fired)
