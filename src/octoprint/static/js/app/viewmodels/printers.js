$(function () {
    function PrintersViewModel(parameters) {
        var self = this;

        // Marker used by DataUpdater to always deliver socket data to this VM
        // (it maintains per-printer contexts) while legacy VMs only receive
        // data for the selected printer.
        self._isPrintersViewModel = true;

        self._contexts = {};

        self.contextFor = function (printerId) {
            printerId = printerId || "default";
            if (!self._contexts[printerId]) {
                self._contexts[printerId] = {
                    id: printerId,
                    stateText: ko.observable(undefined),
                    isPrinting: ko.observable(false),
                    isPaused: ko.observable(false),
                    progress: ko.observable(undefined),
                    filename: ko.observable(undefined),
                    busyFiles: ko.observableArray([])
                };
            }
            return self._contexts[printerId];
        };

        self.printers = ko.observableArray([]);
        self.hasMultiplePrinters = ko.pureComputed(function () {
            return self.printers().length > 1;
        });

        var storedSelection = undefined;
        try {
            storedSelection = window.localStorage.getItem("selectedPrinterId");
        } catch (e) {
            storedSelection = undefined;
        }
        self.selectedPrinterId = ko.observable(storedSelection || "default");

        self.getSelectedPrinterId = function () {
            return self.selectedPrinterId() || "default";
        };

        self.selectedPrinter = ko.pureComputed(function () {
            var selectedId = self.getSelectedPrinterId();
            var found = _.find(self.printers(), function (entry) {
                return entry.id === selectedId;
            });
            return found || self.printers()[0] || undefined;
        });

        self.isSelected = function (entry) {
            return !!entry && entry.id === self.getSelectedPrinterId();
        };

        self._printerIds = function () {
            return _.map(self.printers(), function (entry) {
                return entry.id;
            });
        };

        self._sendSubscribe = function (resendNonce) {
            if (!self.hasMultiplePrinters()) {
                return;
            }
            if (typeof OctoPrint === "undefined" || !OctoPrint.socket) {
                return;
            }
            try {
                OctoPrint.socket.sendMessage("subscribe", {
                    state: {
                        logs: true,
                        messages: true,
                        printers: self._printerIds(),
                        resend: resendNonce || 0
                    },
                    plugins: true,
                    events: true
                });
            } catch (e) {
                // socket not connected yet; onServerConnect re-sends the
                // subscription once the connection is established
                log.debug("Could not send printers subscription yet: " + e);
            }
        };

        self._setPrinters = function (entries) {
            var mapped = _.map(entries || [], function (entry) {
                var printerId = entry.id || entry.printer_id || "default";
                return _.extend({}, entry, {
                    id: printerId,
                    name: entry.name || printerId,
                    context: self.contextFor(printerId)
                });
            });
            self.printers(mapped);

            // fall back to the default (or first) printer if the stored
            // selection no longer exists
            var selectedId = self.getSelectedPrinterId();
            var exists = _.find(mapped, function (entry) {
                return entry.id === selectedId;
            });
            if (!exists && mapped.length > 0) {
                var fallback = _.find(mapped, function (entry) {
                    return entry.default;
                });
                self.selectedPrinterId(fallback ? fallback.id : mapped[0].id);
            }
        };

        self.refreshPrinters = function () {
            if (typeof OctoPrint === "undefined" || !OctoPrint.printers) {
                return;
            }
            OctoPrint.printers
                .getPrinters()
                .done(function (response) {
                    self._setPrinters(response.printers);
                    self._sendSubscribe(0);
                })
                .fail(function () {
                    log.debug("Could not load printers list");
                });
        };

        self.selectPrinter = function (entryOrId) {
            var printerId =
                typeof entryOrId === "string"
                    ? entryOrId
                    : (entryOrId && (entryOrId.id || entryOrId.printer_id)) || "default";
            if (printerId === self.getSelectedPrinterId()) {
                return;
            }
            self.selectedPrinterId(printerId);
            try {
                window.localStorage.setItem("selectedPrinterId", printerId);
            } catch (e) {
                // localStorage unavailable, selection simply will not persist
            }
            // force the server to resend initial (history) data for the
            // newly selected printer by changing the subscription state
            self._sendSubscribe(new Date().getTime());
            // connection options are printer-specific
            self.requestConnectionData();
        };

        self.requestConnectionData = function () {
            var connectionVm =
                typeof OctoPrint !== "undefined" &&
                OctoPrint.coreui &&
                OctoPrint.coreui.viewmodels &&
                OctoPrint.coreui.viewmodels.connectionViewModel;
            if (connectionVm && connectionVm.requestData) {
                connectionVm.requestData();
            }
        };

        self.allBusyFiles = ko.pureComputed(function () {
            var busy = [];
            var seen = {};
            _.each(self._contexts, function (context) {
                _.each(context.busyFiles(), function (entry) {
                    var key = entry.origin + ":" + entry.path;
                    if (!seen[key]) {
                        seen[key] = true;
                        busy.push(entry);
                    }
                });
            });
            return busy;
        });

        self._fromData = function (data) {
            if (!data) return;
            var printerId = data.printer_id || "default";
            var context = self.contextFor(printerId);
            if (data.state) {
                context.stateText(data.state.text);
                if (data.state.flags) {
                    context.isPrinting(!!data.state.flags.printing);
                    context.isPaused(!!data.state.flags.paused);
                }
            }
            if (data.progress && data.progress.completion !== undefined) {
                context.progress(data.progress.completion);
            }
            if (data.job && data.job.file) {
                context.filename(
                    data.job.file.display || data.job.file.name || undefined
                );
            }
            if (data.busyFiles) {
                context.busyFiles(data.busyFiles);
            }
        };

        self.fromCurrentData = self._fromData;
        self.fromHistoryData = self._fromData;

        self.onServerConnect = function () {
            self.refreshPrinters();
        };

        self.onServerReconnect = function () {
            self.refreshPrinters();
        };

        self.onEventSettingsUpdated = function () {
            self.refreshPrinters();
        };

        // initial load (the UI is only bound after login, so the REST
        // printers list is available here; onServerConnect covers reconnects)
        self.refreshPrinters();
    }

    OCTOPRINT_VIEWMODELS.push({
        construct: PrintersViewModel,
        dependencies: [],
        elements: ["#printer_selector"]
    });
});
