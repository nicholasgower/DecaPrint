$(function () {
    function ConnectionViewModel(parameters) {
        var self = this;

        self.loginState = parameters[0];
        self.settings = parameters[1];
        self.printerProfiles = parameters[2];
        self.access = parameters[3];
        self.printersViewModel = parameters[4];

        self._targetPrinterId = function () {
            if (self.printersViewModel && self.printersViewModel.getSelectedPrinterId) {
                return self.printersViewModel.getSelectedPrinterId();
            }
            return "default";
        };

        self.targetPrinters = self.printersViewModel
            ? self.printersViewModel.printers
            : ko.observableArray([]);
        self.hasMultiplePrinters = ko.pureComputed(function () {
            return self.targetPrinters().length > 1;
        });
        self.selectedTargetPrinterId = ko.pureComputed({
            read: function () {
                return self._targetPrinterId();
            },
            write: function (value) {
                if (self.printersViewModel) {
                    self.printersViewModel.selectPrinter(value);
                }
            },
            owner: self
        });

        self.assignDefaultWebcam = ko.observable(undefined);
        self.assignSnapshotWebcam = ko.observable(undefined);
        self.webcamOptions = ko.pureComputed(function () {
            var webcams =
                self.settings && self.settings.webcam_webcams
                    ? self.settings.webcam_webcams()
                    : [];
            return _.map(webcams, function (webcam) {
                return webcam.name;
            });
        });

        self._loadWebcamAssignment = function () {
            var printerId = self._targetPrinterId();
            if (printerId === "default" || typeof OctoPrint.printers === "undefined") {
                self.assignDefaultWebcam(undefined);
                self.assignSnapshotWebcam(undefined);
                return;
            }
            OctoPrint.printers
                .getPrinter(printerId)
                .done(function (response) {
                    var webcam = response.webcam || {};
                    self.assignDefaultWebcam(webcam.defaultWebcam || "");
                    self.assignSnapshotWebcam(webcam.snapshotWebcam || "");
                })
                .fail(function () {
                    self.assignDefaultWebcam(undefined);
                    self.assignSnapshotWebcam(undefined);
                });
        };

        self._saveWebcamAssignment = function () {
            var printerId = self._targetPrinterId();
            if (printerId === "default") {
                return;
            }
            OctoPrint.settings.get().done(function (settingsData) {
                var printersConfig = settingsData.printers || {};
                var existing = printersConfig[printerId] || {};
                existing.webcam = {
                    defaultWebcam: self.assignDefaultWebcam() || null,
                    snapshotWebcam: self.assignSnapshotWebcam() || null
                };
                printersConfig[printerId] = existing;
                OctoPrint.settings.save({printers: printersConfig}).done(function () {
                    if (self.printersViewModel) {
                        self.printersViewModel.refreshPrinters();
                    }
                });
            });
        };

        self.selectedAutoconnect = ko.observable(false);

        self.saveSelectedAutoconnect = function () {
            var value = !!self.selectedAutoconnect();
            var printerId = self._targetPrinterId();
            if (printerId === "default") {
                OctoPrint.settings.save({
                    printerConnection: {autoconnect: value}
                });
                return;
            }
            OctoPrint.settings.get().done(function (settingsData) {
                var printersConfig = settingsData.printers || {};
                var existing = printersConfig[printerId] || {};
                existing.autoconnect = value;
                printersConfig[printerId] = existing;
                OctoPrint.settings.save({printers: printersConfig});
            });
        };

        self.newPrinterName = ko.observable("");
        self.newPrinterConnector = ko.observable("serial");
        self.newPrinterPort = ko.observable(undefined);
        self.newPrinterBaudrate = ko.observable(undefined);
        self.newPrinterProfile = ko.observable(undefined);
        self.newPrinterAutoconnect = ko.observable(false);
        self.newPrinterError = ko.observable(undefined);

        self.newPrinterPortOptions = ko.pureComputed(function () {
            self.connectionOptionsLastUpdated();
            var parameters = self.connectorParametersFor(
                self.newPrinterConnector() || "serial"
            );
            return parameters.port || [];
        });

        self.newPrinterBaudrateOptions = ko.pureComputed(function () {
            self.connectionOptionsLastUpdated();
            var parameters = self.connectorParametersFor(
                self.newPrinterConnector() || "serial"
            );
            return parameters.baudrate || [];
        });

        self._slugifyPrinterName = function (name) {
            var slug = (name || "")
                .toLowerCase()
                .replace(/[^a-z0-9]+/g, "-")
                .replace(/^-+|-+$/g, "");
            return slug || "printer";
        };

        self.addPrinter = function () {
            self.newPrinterError(undefined);
            var name = (self.newPrinterName() || "").trim();
            if (!name) {
                self.newPrinterError(gettext("Please enter a name for the new printer"));
                return;
            }

            var printerId = self._slugifyPrinterName(name);
            var existingIds = _.map(self.targetPrinters(), function (entry) {
                return entry.id;
            });
            var candidate = printerId;
            var counter = 2;
            while (_.contains(existingIds, candidate) || candidate === "default") {
                candidate = printerId + "-" + counter;
                counter += 1;
            }
            printerId = candidate;

            var port = self.newPrinterPort() || self.newPrinterPortOptions()[0] || "AUTO";
            var baudrate =
                self.newPrinterBaudrate() !== undefined &&
                self.newPrinterBaudrate() !== null
                    ? self.newPrinterBaudrate()
                    : self.newPrinterBaudrateOptions()[0] || 0;
            var connector = self.newPrinterConnector() || "serial";
            var profile = self.newPrinterProfile() || null;

            OctoPrint.settings
                .get()
                .done(function (settingsData) {
                    var printersConfig = settingsData.printers || {};
                    printersConfig[printerId] = {
                        name: name,
                        connection: {
                            preferred: {
                                connector: connector,
                                parameters: {port: port, baudrate: baudrate}
                            }
                        },
                        printerProfile: profile,
                        autoconnect: !!self.newPrinterAutoconnect(),
                        webcam: {defaultWebcam: null, snapshotWebcam: null}
                    };
                    OctoPrint.settings
                        .save({printers: printersConfig})
                        .done(function () {
                            self.newPrinterName("");
                            if (self.printersViewModel) {
                                self.printersViewModel.refreshPrinters();
                            }
                            self.requestData();
                        })
                        .fail(function (response) {
                            self.newPrinterError(
                                (response &&
                                    response.responseJSON &&
                                    response.responseJSON.error) ||
                                    gettext("Could not add the printer")
                            );
                        });
                })
                .fail(function () {
                    self.newPrinterError(gettext("Could not load the current settings"));
                });
        };

        self.removeSelectedPrinter = function () {
            var printerId = self._targetPrinterId();
            if (!printerId || printerId === "default") {
                return;
            }
            showConfirmationDialog({
                title: gettext("Are you sure?"),
                message: gettext(
                    "<p>Remove this printer? Its configuration will be deleted and it will be disconnected.</p>"
                ),
                question: gettext("Are you sure you want to remove this printer?"),
                cancel: gettext("Cancel"),
                proceed: gettext("Remove"),
                onproceed: function () {
                    OctoPrint.settings.get().done(function (settingsData) {
                        var printersConfig = settingsData.printers || {};
                        delete printersConfig[printerId];
                        OctoPrint.settings
                            .save({printers: printersConfig})
                            .done(function () {
                                if (self.printersViewModel) {
                                    self.printersViewModel.selectPrinter("default");
                                    self.printersViewModel.refreshPrinters();
                                }
                                self.requestData();
                            });
                    });
                }
            });
        };

        if (self.printersViewModel && self.printersViewModel.selectedPrinterId) {
            self.printersViewModel.selectedPrinterId.subscribe(function () {
                self._loadWebcamAssignment();
                self.requestData();
            });
        }

        self.allViewModels = undefined;

        self.printerProfiles.profiles.items.subscribe(function () {
            var allProfiles = self.printerProfiles.profiles.items();

            var printerOptions = [];
            _.each(allProfiles, function (profile) {
                printerOptions.push({id: profile.id, name: profile.name});
            });
            self.profileOptions(printerOptions);
        });

        self.printerProfiles.currentProfile.subscribe(function () {
            self.currentProfile(self.printerProfiles.currentProfile());
        });

        self.connectionOptionsLastUpdated = ko.observable(false);
        self.selectedConnector = ko.observable(undefined);
        self.connectorOptions = ko.observableArray([]);
        self.connectorParameters = {};

        self.connectorParametersFor = (connector) => {
            if (!self.connectorParameters[connector]) return {};
            return self.connectorParameters[connector];
        };
        self.connectorParamOptionsFor = (connector, parameter) => {
            return ko.pureComputed(() => {
                self.connectionOptionsLastUpdated();
                const parameters = self.connectorParametersFor(connector);
                return parameters[parameter] !== undefined ? parameters[parameter] : [];
            });
        };

        self.currentConnectorCapabilities = ko.observable({});

        self.preferredConnectorName = ko.observable("-");
        self.preferredConnectorParameters = ko.observableArray([]);

        self.lastConnector = undefined;
        self.lastConnectorParameters = {};
        self.lastProfile = undefined;

        self.profileOptions = ko.observableArray(undefined);
        self.currentProfile = ko.observable(undefined);

        self.saveSettings = ko.observable(undefined);
        self.autoconnect = ko.observable(undefined);

        self.isErrorOrClosed = ko.observable(undefined);
        self.isOperational = ko.observable(undefined);
        self.isPrinting = ko.observable(undefined);
        self.isPaused = ko.observable(undefined);
        self.isError = ko.observable(undefined);
        self.isReady = ko.observable(undefined);
        self.isLoading = ko.observable(undefined);

        self.octoKlipperCompatWarning = undefined;

        self.connectionParametersValidated = ko.observable(true);
        self.enableConnect = ko.pureComputed(function () {
            return self.connectionParametersValidated() || !self.isErrorOrClosed();
        });
        self.reevaluateConnectionParameters = (connector) => {
            window.setTimeout(() => {
                log.debug(`Reevaluating connection parameters for ${connector}...`);
                let reevaluateResult = undefined;
                callViewModels(
                    self.allViewModels,
                    "onReevaluateConnectionParameters",
                    (method) => {
                        if (reevaluateResult !== undefined) return;

                        const result = method(connector);
                        if (result === undefined || result === null) return;

                        reevaluateResult = result;
                    }
                );
                if (reevaluateResult !== undefined) {
                    // some VM considered itself responsible, let's use the result
                    self.connectionParametersValidated(reevaluateResult);
                } else {
                    // no specific check for this connector found, default to "valid"
                    self.connectionParametersValidated(true);
                }
            }, 10);
        };
        self.setConnectionInputsEnabled = (enabled) => {
            self.doOnAllInputs((element) => {
                if (enabled) {
                    $(element).removeClass("disabled").attr("disabled", false);
                } else {
                    $(element).addClass("disabled").attr("disabled", true);
                }
            });
        };

        self.selectedConnector.subscribe(self.reevaluateConnectionParameters);

        self.isErrorOrClosed.subscribe((disconnected) => {
            self.setConnectionInputsEnabled(disconnected);
        });

        self.buttonText = ko.pureComputed(function () {
            if (self.isErrorOrClosed()) return gettext("Connect");
            else return gettext("Disconnect");
        });

        self.enableSaveSettings = ko.pureComputed(function () {
            return self.enableConnect() && self.isErrorOrClosed();
        });

        self.enableAutoConnect = ko.pureComputed(function () {
            return self.enableSaveSettings() && self.saveSettings();
        });

        self.previousIsOperational = undefined;

        self.refreshVisible = ko.observable(true);

        self.doOnAllInputsForConnector = (connector, callback) => {
            const container = $(`#connection_options_${connector}`);
            ["input", "select", "textarea"].forEach((tag) => {
                $(`${tag}[data-connection-parameter]`, container).each(
                    (index, element) => {
                        callback(element, connector);
                    }
                );
            });
        };
        self.doOnAllInputs = (callback) => {
            self.connectorOptions().forEach((c) => {
                const connector = c.connector;
                self.doOnAllInputsForConnector(connector, callback);
            });
        };

        self._setConnectionInputValue = function (jqueryElement, value) {
            if (jqueryElement.is("select")) {
                const stringValue = String(value);
                const hasOption =
                    jqueryElement.find("option").filter(function () {
                        return $(this).val() === stringValue;
                    }).length > 0;
                if (!hasOption) return false;
            }
            jqueryElement.val(value);
            return true;
        };

        self.applyProfileConnectionDefaults = function (profileId) {
            if (!profileId || !self.isErrorOrClosed()) return;

            const profile = _.find(
                self.printerProfiles.profiles.items(),
                (item) => item.id === profileId
            );
            if (!profile || !profile.connection) return;

            const connector = profile.connection.connector;
            if (connector && connector !== self.selectedConnector()) return;

            const parameters = profile.connection.parameters || {};
            let changed = false;
            self.doOnAllInputsForConnector(self.selectedConnector(), (element) => {
                const jqueryElement = $(element);
                const parameter = jqueryElement.data("connection-parameter");
                const value = parameters[parameter];
                if (value === undefined || value === null || value === "") return;
                if (self._setConnectionInputValue(jqueryElement, value)) {
                    jqueryElement.trigger("change");
                    changed = true;
                }
            });

            if (changed) self.reevaluateConnectionParameters(self.selectedConnector());
        };

        self.currentProfile.subscribe(function (profile) {
            self.applyProfileConnectionDefaults(profile);
        });

        self.requestData = function () {
            if (!self.loginState.hasPermission(self.access.permissions.CONNECTION)) {
                return;
            }

            var printerId = self._targetPrinterId();
            var opts =
                printerId && printerId !== "default"
                    ? {printer_id: printerId}
                    : undefined;
            OctoPrint.connection.getSettings(opts).done(self.fromResponse);
        };

        self.fromResponse = function (response) {
            const connectors = response.options.connectors;
            const currentConnector = response.current.connector;

            // preferred connection

            const preferredConnector = response.options.preferredConnector.connector;
            const preferredConnectorParameters =
                response.options.preferredConnector.parameters;
            const preferredConnectorData = connectors.find(
                (c) => c.connector === preferredConnector
            );

            if (preferredConnectorData) {
                self.preferredConnectorName(preferredConnectorData.name);
            } else {
                // fallback
                self.preferredConnectorName(`<code>${preferredConnector}</code>`);
            }

            let preferredConnectorParametersRendered = false;
            callViewModels(
                self.allViewModels,
                "onRenderParametersForConnector",
                (method) => {
                    if (preferredConnectorParametersRendered) return;

                    const result = method(
                        preferredConnector,
                        preferredConnectorParameters
                    );
                    if (result === false || !Array.isArray(result)) return;

                    preferredConnectorParametersRendered = true;
                    self.preferredConnectorParameters(
                        result
                            .filter(
                                // make sure everything has name & value
                                (item) =>
                                    item.name !== undefined && item.value !== undefined
                            )
                            .map((item) => `${item.name}: ${item.value}`)
                    );
                }
            );

            if (!preferredConnectorParametersRendered) {
                // fallback
                const params = [];
                for (const key in preferredConnectorParameters) {
                    params.push(
                        `<code>${key}</code>: <code>${JSON.stringify(preferredConnectorParameters[key])}</code>`
                    );
                }
                self.preferredConnectorParameters(params);
            }

            // available connectors, parameters & capabilities

            self.connectorOptions(connectors);

            const connectorParameters = {};
            connectors.forEach((item) => {
                connectorParameters[item.connector] = item.parameters;
            });
            self.connectorParameters = connectorParameters;

            self.currentConnectorCapabilities(response.current.capabilities);

            // determine active parameters

            let selectedConnector;
            let activeParameters;
            if (currentConnector && connectorParameters[currentConnector]) {
                selectedConnector = currentConnector;
                activeParameters = response.current.parameters;

                // also set last connector here
                self.lastConnector = currentConnector;
                self.lastConnectorParameters = response.current.parameters;
            } else if (self.lastConnector && connectorParameters[self.lastConnector]) {
                selectedConnector = self.lastConnector;
                activeParameters = self.lastConnectorParameters;
            } else if (preferredConnector && connectorParameters[preferredConnector]) {
                selectedConnector = preferredConnector;
                activeParameters = preferredConnectorParameters;
            } else {
                selectedConnector = connectors[0].connector;
                activeParameters = undefined;
            }

            // set parameters on connection form & inform viewmodels of received data

            if (activeParameters) {
                self.doOnAllInputsForConnector(selectedConnector, (element) => {
                    const jqueryElement = $(element);
                    const parameter = jqueryElement.data("connection-parameter");
                    const value = activeParameters[parameter];
                    if (value !== undefined) {
                        self._setConnectionInputValue(jqueryElement, value);
                    }
                });
            }

            callViewModels(self.allViewModels, "onConnectionDataReceived", [
                connectorParameters,
                response.current,
                {connector: self.lastConnector, parameters: self.lastConnectorParameters},
                response.options.preferredConnector
            ]);

            // add listeners to inputs to detect changes & reevaluate connection availability

            const event = "input.revalidate";
            self.doOnAllInputs((element, connector) => {
                $(element)
                    .off(event)
                    .on(event, () => {
                        log.debug(
                            `Change detected on ${element}, associated connector ${connector} vs ${self.selectedConnector()}`
                        );
                        if (self.selectedConnector() === connector) {
                            self.reevaluateConnectionParameters(connector);
                        }
                    });
            });

            self.selectedConnector(selectedConnector);

            self.setConnectionInputsEnabled(self.isErrorOrClosed());

            // printer profile

            const printerProfiles = response.options.profiles;
            const preferredProfile = response.options.preferredProfile;
            const currentProfile = response.current.profile;

            if (!self.currentProfile() && printerProfiles) {
                if (printerProfiles.indexOf(currentProfile) >= 0) {
                    self.currentProfile(currentProfile);
                    self.lastProfile = currentProfile;
                } else if (printerProfiles.indexOf(self.lastProfile) >= 0) {
                    self.currentProfile(self.lastProfile);
                } else if (printerProfiles.indexOf(preferredProfile) >= 0) {
                    self.currentProfile(preferredProfile);
                }
            }

            self.saveSettings(false);
            self.autoconnect(false);
            self.selectedAutoconnect(
                !!(response.options && response.options.autoconnect)
            );
            self.connectionOptionsLastUpdated(new Date().getTime());

            if (
                connectors.filter((c) => c.connector !== "serial").length &&
                document.getElementById("sidebar_plugin_klipper_wrapper") &&
                self.octoKlipperCompatWarning === undefined
            ) {
                self.octoKlipperCompatWarning = new PNotify({
                    title: gettext(
                        "Your Connector plugins are incompatible to OctoKlipper"
                    ),
                    text: gettext(
                        "<p>It looks like you have OctoKlipper installed and active. Be advised that OctoKlipper is incompatible to any Connector plugins (such as Moonraker or Bambu Connector), as it replaces the connection dialog, which Connector plugins need to function.</p><p>Disable OctoKlipper to use any Connector plugins.</p>"
                    ),
                    hide: false,
                    type: "error",
                    icon: "fa fa-triangle-exclamation"
                });
            }
        };

        self.fromHistoryData = function (data) {
            self._processStateData(data.state);
        };

        self.fromCurrentData = function (data) {
            self._processStateData(data.state);
        };

        self.openOrCloseOnStateChange = function (force) {
            if (!self._startupComplete && !force) return;

            var connectionTab = $("#connection");
            if (self.isOperational() && connectionTab.hasClass("in")) {
                connectionTab.collapse("hide");
                self.refreshVisible(false);
            } else if (!self.isOperational() && !connectionTab.hasClass("in")) {
                connectionTab.collapse("show");
                self.refreshVisible(true);
            }
        };

        self._processStateData = function (data) {
            self.previousIsOperational = self.isOperational();

            self.isErrorOrClosed(data.flags.closedOrError);
            self.isOperational(data.flags.operational);
            self.isPaused(data.flags.paused);
            self.isPrinting(data.flags.printing);
            self.isError(data.flags.error);
            self.isReady(data.flags.ready);
            self.isLoading(data.flags.loading);

            if (self.previousIsOperational !== self.isOperational()) {
                // only open or close if the panel is visible (for admins) and
                // the state just changed to avoid thwarting manual open/close
                self.openOrCloseOnStateChange();
            }
        };

        self.connect = function () {
            if (self.isErrorOrClosed()) {
                const connector = self.selectedConnector();
                const profile = self.currentProfile();

                const parameters = {};
                self.doOnAllInputsForConnector(connector, (element) => {
                    const jqueryElement = $(element);
                    const parameter = jqueryElement.data("connection-parameter");
                    parameters[parameter] = jqueryElement.val();
                });

                const data = {
                    connector: connector,
                    parameters: parameters,
                    printerProfile: profile,
                    autoconnect: self.autoconnect()
                };

                var targetPrinterId = self._targetPrinterId();
                if (targetPrinterId && targetPrinterId !== "default") {
                    data.printer_id = targetPrinterId;
                }

                if (self.saveSettings()) data["save"] = true;

                self.autoconnect(false);
                self.saveSettings(false);

                OctoPrint.connection.connect(data).done(function () {
                    self.settings.requestData();
                    self.settings.printerProfiles.requestData();
                });
            } else {
                if (!self.isPrinting() && !self.isPaused()) {
                    self.requestData();
                    OctoPrint.connection.disconnect(
                        self._targetPrinterId() !== "default"
                            ? {printer_id: self._targetPrinterId()}
                            : undefined
                    );
                } else {
                    showConfirmationDialog({
                        title: gettext("Are you sure?"),
                        message: gettext(
                            "<p><strong>You are about to disconnect from the printer while a print " +
                                "is in progress.</strong></p>" +
                                "<p>Disconnecting while a print is in progress will prevent OctoPrint from " +
                                "completing the print. If you're printing from an SD card attached directly " +
                                "to the printer, any attempt to restart OctoPrint or reconnect to the printer " +
                                "could interrupt the print.</p>"
                        ),
                        question: gettext(
                            "Are you sure you want to disconnect from the printer?"
                        ),
                        cancel: gettext("Stay Connected"),
                        proceed: gettext("Disconnect"),
                        onproceed: function () {
                            self.requestData();
                            OctoPrint.connection.disconnect(
                                self._targetPrinterId() !== "default"
                                    ? {printer_id: self._targetPrinterId()}
                                    : undefined
                            );
                        }
                    });
                }
            }
        };

        self.onEventSettingsUpdated =
            self.onEventConnected =
            self.onEventDisconnected =
            self.onEventConnectionsAutorefreshed =
                function () {
                    self.requestData();
                };

        self.onAllBound = function (allViewModels) {
            self.allViewModels = allViewModels;
        };

        self.onStartup = function () {
            var connectionTab = $("#connection");
            connectionTab.on("show", function () {
                self.refreshVisible(true);
            });
            connectionTab.on("hide", function () {
                self.refreshVisible(false);
            });
        };

        self.onStartupComplete = function () {
            self.openOrCloseOnStateChange(true);
        };

        self.onUserPermissionsChanged =
            self.onUserLoggedIn =
            self.onUserLoggedOut =
                function () {
                    self.requestData();
                };
    }

    OCTOPRINT_VIEWMODELS.push({
        construct: ConnectionViewModel,
        dependencies: [
            "loginStateViewModel",
            "settingsViewModel",
            "printerProfilesViewModel",
            "accessViewModel",
            "printersViewModel"
        ],
        elements: ["#connection_wrapper", "#settings_printerconnection"]
    });
});
