$(function () {
    function PluginBisectViewModel(parameters) {
        var self = this;

        self.loginState = parameters[0];
        self.settingsViewModel = parameters[1];
        self.printerState = parameters[2];
        self.systemViewModel = parameters[3];
        self.access = parameters[4];

        self.loading = ko.observable(false);
        self.busy = ko.observable(false);
        self.error = ko.observable("");
        self.status = ko.observable(null);
        self.verdict = ko.observable(null);

        self.restartCommandSpec = ko.observable(undefined);

        self.canManage = ko.pureComputed(function () {
            var permissions = self.access && self.access.permissions;
            return (
                self.loginState &&
                permissions &&
                permissions.PLUGIN_PLUGINBISECT_MANAGE &&
                self.loginState.hasPermission(permissions.PLUGIN_PLUGINBISECT_MANAGE)
            );
        });

        self.active = ko.pureComputed(function () {
            return !!(self.status() && self.status().active);
        });

        self.session = ko.pureComputed(function () {
            return self.status() ? self.status().session : null;
        });

        self.currentRound = ko.pureComputed(function () {
            return self.status() ? self.status().current_round : null;
        });

        self.currentRoundKindLabel = ko.pureComputed(function () {
            var round = self.currentRound();
            if (round && round.kind === "confirmation") {
                return gettext("Confirmation round");
            }
            return gettext("Split round");
        });

        self.suspectsById = ko.pureComputed(function () {
            var result = {};
            var session = self.session();
            if (session && session.suspects) {
                _.each(session.suspects, function (entry) {
                    result[entry.id] = entry;
                });
            }
            return result;
        });

        self._roundEntries = function (ids) {
            var lookup = self.suspectsById();
            return _.map(ids || [], function (id) {
                var entry = lookup[id];
                return entry || {id: id, name: id, version: null};
            });
        };

        self.currentDisabled = ko.pureComputed(function () {
            var round = self.currentRound();
            return self._roundEntries(round ? round.disabled : []);
        });

        self.currentEnabled = ko.pureComputed(function () {
            var round = self.currentRound();
            return self._roundEntries(round ? round.enabled : []);
        });

        self.validity = ko.pureComputed(function () {
            return (
                (self.status() && self.status().validity) || {valid: false, reasons: []}
            );
        });

        self.valid = ko.pureComputed(function () {
            return self.active() && self.validity().valid;
        });

        self.invalidReason = ko.pureComputed(function () {
            return self.validity().invalid_reason || "";
        });

        self.tainted = ko.pureComputed(function () {
            return !!(self.status() && self.status().tainted);
        });

        self.taintDetails = ko.pureComputed(function () {
            return self.status() && self.status().taint_details;
        });

        self.taintInventoryChanges = ko.pureComputed(function () {
            var details = self.taintDetails();
            if (!details) return [];
            return [].concat(
                details.inventory_added || [],
                details.inventory_removed || [],
                details.inventory_versions_changed || []
            );
        });

        self.boot = ko.pureComputed(function () {
            var round = self.currentRound();
            return (round && round.boot) || null;
        });

        self.safeModeBoot = ko.pureComputed(function () {
            return !!(self.boot() && self.boot().safe_mode);
        });

        self.safeModeReason = ko.pureComputed(function () {
            return (self.boot() && self.boot().safe_mode_reason) || "";
        });

        self.incompleteStartupBoot = ko.pureComputed(function () {
            return (
                self.safeModeReason() === "incomplete_startup" ||
                (!self.tainted() && self.invalidReason() === "incomplete_startup")
            );
        });

        self.safeModeActive = ko.pureComputed(function () {
            return !!(self.status() && self.status().safe_mode_active);
        });

        self.candidates = ko.pureComputed(function () {
            return (self.status() && self.status().candidates) || [];
        });

        self.candidateCount = ko.pureComputed(function () {
            return self.candidates().length;
        });

        self.lastReport = ko.pureComputed(function () {
            return self.status() ? self.status().last_report : null;
        });

        self.printActive = ko.pureComputed(function () {
            var printerActive = false;
            if (self.printerState) {
                printerActive = !!(
                    self.printerState.isPrinting() || self.printerState.isPaused()
                );
            }
            var serverActive = !!(self.status() && self.status().print_active);
            return printerActive || serverActive;
        });

        self.startBlockedReason = ko.pureComputed(function () {
            if (!self.canManage()) {
                return gettext(
                    "You do not have permission to manage plugin bisect sessions."
                );
            }
            if (self.printActive()) {
                return gettext(
                    "Plugin bisect cannot be started while a print is active or paused."
                );
            }
            if (self.safeModeActive()) {
                return gettext(
                    "Plugin bisect cannot be started while OctoPrint is running in safe mode."
                );
            }
            if (self.status() && self.status().safe_mode_evidence) {
                return gettext(
                    "Plugin bisect cannot be started because OctoPrint is configured to start in safe mode."
                );
            }
            if (self.candidateCount() < 1) {
                return gettext(
                    "No enabled third-party plugins are available for a bisect session."
                );
            }
            return "";
        });

        self.canStart = ko.pureComputed(function () {
            return (
                self.canManage() &&
                !self.busy() &&
                !self.loading() &&
                !self.startBlockedReason()
            );
        });

        self.resultBlockedReason = ko.pureComputed(function () {
            if (!self.active()) {
                return gettext("There is no active plugin bisect session.");
            }
            if (self.busy()) {
                return gettext("Please wait for the current action to finish.");
            }
            if (self.tainted()) {
                return gettext(
                    "Results cannot be recorded because outside plugin changes tainted the session. Abort the session to restore the original plugin configuration."
                );
            }
            switch (self.invalidReason()) {
                case "not_started":
                    return gettext(
                        "Restart OctoPrint first so the current round's plugin selection is loaded."
                    );
                case "safe_mode":
                    return gettext(
                        "This round was started in safe mode and is invalid. Restart OctoPrint normally or abort the session."
                    );
                case "incomplete_startup":
                    return gettext(
                        "The last startup did not complete normally. Restart OctoPrint or abort the session."
                    );
                case "already_recorded":
                    return gettext("This round already has a result.");
                default:
                    return "";
            }
        });

        self.canSubmitResult = ko.pureComputed(function () {
            return self.valid() && !self.busy() && !self.loading();
        });

        self.canAbort = ko.pureComputed(function () {
            return self.active() && !self.busy() && !self.loading();
        });

        self.reportDownloadUrl = ko.pureComputed(function () {
            if (!self.lastReport() && !self.verdict()) {
                return "";
            }
            return "/" + OctoPrint.plugins.pluginbisect.getReportDownloadUrl();
        });

        self.translatedInvalidState = ko.pureComputed(function () {
            switch (self.invalidReason()) {
                case "not_started":
                    return gettext(
                        "This round has not been started yet. Restart OctoPrint to load its plugin selection."
                    );
                case "safe_mode":
                    return gettext(
                        "This round was started in safe mode. All third-party plugins are off in safe mode, so any result would be invalid. Restart OctoPrint normally or abort the session."
                    );
                case "incomplete_startup":
                    return gettext(
                        "The last startup did not complete normally. The current round is invalid; restart OctoPrint or abort the session."
                    );
                case "tainted":
                    return gettext(
                        "Outside plugin changes were detected while this session was active. The session is tainted and results are blocked; abort it to restore the original plugin configuration snapshot."
                    );
                case "already_recorded":
                    return gettext("This round already has a recorded result.");
                default:
                    return "";
            }
        });

        self.translatedVerdictOutcome = ko.pureComputed(function () {
            var verdict = self.verdict();
            if (!verdict) return "";
            switch (verdict.outcome) {
                case "culprit":
                    return gettext("Culprit found");
                case "inconclusive":
                    return gettext("Inconclusive");
                case "aborted":
                    return gettext("Session aborted");
                default:
                    return verdict.outcome || "";
            }
        });

        self.verdictCulpritLabel = ko.pureComputed(function () {
            var verdict = self.verdict();
            if (!verdict || !verdict.culprit) return "";
            var culprit = verdict.culprit;
            var label = culprit.id;
            if (culprit.name && culprit.name !== culprit.id) {
                label += " (" + culprit.name + ")";
            }
            if (culprit.version) {
                label += " " + culprit.version;
            }
            return label;
        });

        self._findRestartSpec = function () {
            var response =
                self.systemViewModel && self.systemViewModel.lastCommandResponse;
            if (!response || !response.core) return undefined;
            return _.find(response.core, function (spec) {
                return spec.action === "restart";
            });
        };

        self._syncRestartSpec = function () {
            self.restartCommandSpec(self._findRestartSpec());
        };

        if (self.systemViewModel && self.systemViewModel.systemActions) {
            self.systemViewModel.systemActions.subscribe(function () {
                self._syncRestartSpec();
            });
        }

        self.canRestartServer = ko.pureComputed(function () {
            return !!(
                self.restartCommandSpec() &&
                self.access &&
                self.access.permissions &&
                self.loginState.hasPermission(self.access.permissions.SYSTEM) &&
                !self.printActive() &&
                !self.busy()
            );
        });

        self.restartBlockedReason = ko.pureComputed(function () {
            if (!self.access || !self.access.permissions) return "";
            if (!self.loginState.hasPermission(self.access.permissions.SYSTEM)) {
                return gettext(
                    "Your user does not have the system permission to restart OctoPrint; restart it manually."
                );
            }
            if (!self.restartCommandSpec()) {
                return gettext(
                    "No OctoPrint server restart command is configured; restart OctoPrint manually."
                );
            }
            if (self.printActive()) {
                return gettext(
                    "The printer is printing or paused; restarting OctoPrint is disabled until it is idle."
                );
            }
            return "";
        });

        self.restartServer = function () {
            if (!self.canRestartServer()) return;
            self.systemViewModel.triggerCommand(self.restartCommandSpec());
        };

        self._errorText = function (jqXHR, fallback) {
            if (jqXHR) {
                if (jqXHR.responseJSON) {
                    if (jqXHR.responseJSON.error) return jqXHR.responseJSON.error;
                    if (jqXHR.responseJSON.description) {
                        return jqXHR.responseJSON.description;
                    }
                }
                if (jqXHR.responseText) {
                    return $("<div>").text(jqXHR.responseText).text();
                }
                if (jqXHR.statusText) return jqXHR.statusText;
            }
            return fallback || gettext("Unknown error");
        };

        self.fromResponse = function (response) {
            self.status(response || null);
            self.error("");
            self._syncRestartSpec();
        };

        self.requestData = function () {
            if (!self.canManage()) return $.Deferred().resolve().promise();
            self.loading(true);
            var request = OctoPrint.plugins.pluginbisect
                .getSession()
                .done(function (response) {
                    self.fromResponse(response);
                })
                .fail(function (jqXHR) {
                    self.error(
                        _.sprintf(
                            gettext("Could not load plugin bisect status: %(error)s"),
                            {
                                error: self._errorText(jqXHR)
                            }
                        )
                    );
                })
                .always(function () {
                    self.loading(false);
                });
            return request;
        };

        self.startSession = function () {
            if (!self.canStart()) return;
            self.busy(true);
            self.error("");
            OctoPrint.plugins.pluginbisect
                .startSession()
                .done(function (response) {
                    self.verdict(null);
                    self.fromResponse(response);
                    new PNotify({
                        title: gettext("Plugin bisect started"),
                        text: gettext(
                            "Restart OctoPrint so the first round's plugin selection is loaded."
                        ),
                        type: "success"
                    });
                })
                .fail(function (jqXHR) {
                    self.error(
                        _.sprintf(gettext("Could not start plugin bisect: %(error)s"), {
                            error: self._errorText(jqXHR)
                        })
                    );
                })
                .always(function () {
                    self.busy(false);
                });
        };

        self.submitResult = function (result) {
            if (!self.canSubmitResult()) return;
            self.busy(true);
            self.error("");
            OctoPrint.plugins.pluginbisect
                .recordResult(result)
                .done(function (response) {
                    if (response.finished) {
                        self.verdict(response);
                        self.fromResponse(response.status);
                    } else {
                        self.verdict(null);
                        self.fromResponse(response.status);
                    }
                })
                .fail(function (jqXHR) {
                    self.error(
                        _.sprintf(gettext("Could not record result: %(error)s"), {
                            error: self._errorText(jqXHR)
                        })
                    );
                })
                .always(function () {
                    self.busy(false);
                });
        };

        self.doAbort = function () {
            if (!self.canAbort()) return;
            self.busy(true);
            self.error("");
            OctoPrint.plugins.pluginbisect
                .abortSession()
                .done(function (response) {
                    self.verdict(response);
                    self.fromResponse(response.status);
                })
                .fail(function (jqXHR) {
                    self.error(
                        _.sprintf(gettext("Could not abort plugin bisect: %(error)s"), {
                            error: self._errorText(jqXHR)
                        })
                    );
                })
                .always(function () {
                    self.busy(false);
                });
        };

        self.abortSession = function () {
            if (!self.canAbort()) return;
            showConfirmationDialog({
                message: gettext(
                    "Abort the plugin bisect session? The original plugins._disabled snapshot will be restored and a report will be saved."
                ),
                onproceed: self.doAbort
            });
        };

        self.dismissVerdict = function () {
            self.verdict(null);
            self.requestData();
        };

        self.onSettingsShown = function () {
            if (self.systemViewModel && self.systemViewModel.requestCommandData) {
                if (!self.systemViewModel.lastCommandResponse) {
                    self.systemViewModel.requestCommandData();
                }
            }
            self._syncRestartSpec();
            self.requestData();
        };

        self.onEventSettingsUpdated = function () {
            self.requestData();
        };
    }

    OCTOPRINT_VIEWMODELS.push({
        construct: PluginBisectViewModel,
        dependencies: [
            "loginStateViewModel",
            "settingsViewModel",
            "printerStateViewModel",
            "systemViewModel",
            "accessViewModel"
        ],
        elements: ["#settings_plugin_pluginbisect"]
    });
});
