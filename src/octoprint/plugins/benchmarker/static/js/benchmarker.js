$(function () {
    function BenchmarkerViewModel(parameters) {
        var self = this;

        self.loginState = parameters[0];
        self.settings = parameters[1];
        self.access = parameters[2];

        self.count = ko.observable(10);
        self.lines = ko.observable(20000);
        self.maxSeconds = ko.observable(60);

        self.running = ko.observable(false);
        self.result = ko.observable(undefined);
        self.error = ko.observable(undefined);

        self._pollTimer = undefined;

        self.formatNumber = function (value, digits) {
            if (value === undefined || value === null) return "—";
            return Number(value).toLocaleString(undefined, {
                minimumFractionDigits: digits || 0,
                maximumFractionDigits: digits || 0
            });
        };

        self.formatDuration = function (value) {
            if (value === undefined || value === null) return "—";
            return Number(value).toFixed(1) + " s";
        };

        self.formatPercent = function (value) {
            if (value === undefined || value === null) return "—";
            return Number(value).toFixed(0) + " %";
        };

        self.formatMB = function (value) {
            if (value === undefined || value === null) return "—";
            return Number(value).toFixed(1) + " MB";
        };

        self.formatEstimate = function (value) {
            if (value === undefined || value === null) return "—";
            return Number(value).toLocaleString();
        };

        self._applyStatus = function (status) {
            self.running(!!status.running);
            if (status.result) {
                self.result(status.result);
            }
            if (status.error) {
                self.error(status.error);
            }
            if (!self.running()) {
                self._stopPolling();
            }
        };

        self._startPolling = function () {
            self._stopPolling();
            self._pollTimer = window.setInterval(function () {
                self.refresh();
            }, 2000);
        };

        self._stopPolling = function () {
            if (self._pollTimer !== undefined) {
                window.clearInterval(self._pollTimer);
                self._pollTimer = undefined;
            }
        };

        self.refresh = function () {
            OctoPrint.simpleApiGet("benchmarker")
                .done(self._applyStatus)
                .fail(function () {
                    self._stopPolling();
                });
        };

        self.start = function () {
            self.error(undefined);
            OctoPrint.simpleApiCommand("benchmarker", "start", {
                count: parseInt(self.count(), 10),
                lines: parseInt(self.lines(), 10),
                max_seconds: parseInt(self.maxSeconds(), 10)
            })
                .done(function (status) {
                    self._applyStatus(status);
                    self._startPolling();
                })
                .fail(function (response) {
                    self.error(
                        (response &&
                            response.responseJSON &&
                            response.responseJSON.error) ||
                            gettext("Could not start the benchmark")
                    );
                });
        };

        self.stop = function () {
            OctoPrint.simpleApiCommand("benchmarker", "stop", {}).done(function () {
                window.setTimeout(function () {
                    self.refresh();
                }, 500);
            });
        };

        self.onStartup = function () {
            self.refresh();
        };

        self.onUserLoggedIn = function () {
            self.refresh();
        };
    }

    OCTOPRINT_VIEWMODELS.push({
        construct: BenchmarkerViewModel,
        dependencies: ["loginStateViewModel", "settingsViewModel", "accessViewModel"],
        elements: ["#settings_plugin_benchmarker"]
    });
});
