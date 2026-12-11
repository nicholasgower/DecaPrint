from . import CheckResult, HealthCheck, Result

DEFAULT_THRESHOLD_MS = 100


class PluginTimingsCheck(HealthCheck):
    key = "plugin_timings"

    def perform_check(self, force: bool = False) -> CheckResult:
        threshold = self._settings.get("threshold_ms", DEFAULT_THRESHOLD_MS)
        try:
            threshold = float(threshold)
        except (TypeError, ValueError):
            threshold = float(DEFAULT_THRESHOLD_MS)

        slow = [row for row in self._slow_timings() if row.get("p95_ms", 0) > threshold]
        if not slow:
            return CheckResult(result=Result.OK, context={})

        return CheckResult(
            result=Result.INFO,
            context={"threshold_ms": threshold, "plugins": slow},
        )

    def _slow_timings(self):
        try:
            from octoprint.plugin import plugin_manager

            manager = plugin_manager()
        except Exception:
            return []

        get_timings = getattr(manager, "get_plugin_timings", None)
        if callable(get_timings):
            try:
                return get_timings().get("timings", [])
            except Exception:
                return []

        recorder = getattr(manager, "plugin_timings_recorder", None)
        if recorder is not None:
            return recorder.snapshot().get("timings", [])
        return []
