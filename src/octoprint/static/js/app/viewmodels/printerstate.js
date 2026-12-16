$(function () {
    function PrinterStateViewModel(parameters) {
        var self = this;

        self.loginState = parameters[0];
        self.settings = parameters[1];
        self.access = parameters[2];

        self.allViewModels = undefined;

        self.stateString = ko.observable(undefined);
        self.errorString = ko.observable(undefined);
        self.hasErrorString = ko.pureComputed(function () {
            return !!self.errorString();
        });

        self.healthErrorCount = ko.observable(0);
        self.healthTotalCount = ko.observable(0);
        self.healthRatio = ko.observable(0);
        self.healthRatioCritical = ko.observable(false);
        self.healthRatioNotification = undefined;
        self._diskspaceNotifications = {};

        self.isErrorOrClosed = ko.observable(undefined);
        self.isOperational = ko.observable(undefined);
        self.isPrinting = ko.observable(undefined);
        self.isCancelling = ko.observable(undefined);
        self.isPausing = ko.observable(undefined);
        self.isPaused = ko.observable(undefined);
        self.isError = ko.observable(undefined);
        self.isReady = ko.observable(undefined);
        self.isLoading = ko.observable(undefined);
        self.isSdReady = ko.observable(undefined);

        self.isBusy = ko.pureComputed(function () {
            return (
                self.isPrinting() ||
                self.isCancelling() ||
                self.isPausing() ||
                self.isPaused()
            );
        });

        self.enablePrint = ko.pureComputed(function () {
            return (
                self.isOperational() &&
                (self.isReady() || self.isPaused()) &&
                !self.isPrinting() &&
                !self.isCancelling() &&
                !self.isPausing() &&
                self.loginState.hasPermission(self.access.permissions.PRINT) &&
                self.filename()
            );
        });
        self.enablePause = ko.pureComputed(function () {
            return (
                self.isOperational() &&
                (self.isPrinting() || self.isPaused()) &&
                !self.isCancelling() &&
                !self.isPausing() &&
                self.loginState.hasPermission(self.access.permissions.PRINT)
            );
        });
        self.enableCancel = ko.pureComputed(function () {
            return (
                self.isOperational() &&
                (self.isPrinting() || self.isPaused()) &&
                !self.isCancelling() &&
                !self.isPausing() &&
                self.loginState.hasPermission(self.access.permissions.PRINT)
            );
        });

        self.resumeInfo = ko.observable(undefined);
        self.resumePreamble = ko.observable("");
        self.resumeLine = ko.observable(undefined);
        self.resumeConfirmed = ko.observable(false);
        self.resumeAvailable = ko.pureComputed(function () {
            const info = self.resumeInfo();
            const hasTarget =
                info && ((info.line !== null && info.line !== undefined) || info.job);
            return !!(
                hasTarget &&
                self.isOperational() &&
                !self.isPrinting() &&
                !self.isPaused() &&
                self.loginState.hasPermission(self.access.permissions.PRINT) &&
                self.loginState.hasPermission(self.access.permissions.CONTROL)
            );
        });
        self.resumeBlockers = ko.pureComputed(function () {
            const info = self.resumeInfo();
            return info ? info.blockers || [] : [];
        });
        self.resumeWarnings = ko.pureComputed(function () {
            const info = self.resumeInfo();
            return info ? info.warnings || [] : [];
        });
        self.resumeButtonText = ko.pureComputed(function () {
            const info = self.resumeInfo();
            if (!info || info.line === null || info.line === undefined) {
                return gettext("Resume last print from a line");
            }
            if (info.layer !== null && info.layer !== undefined) {
                return _.sprintf(gettext("Resume from line %(line)s (layer %(layer)s)"), {
                    line: info.line,
                    layer: info.layer
                });
            }
            return _.sprintf(gettext("Resume from line %(line)s"), {
                line: info.line
            });
        });
        self.enableResumeStart = ko.pureComputed(function () {
            const info = self.resumeInfo();
            return !!(info && info.available) && self.resumeConfirmed();
        });

        self.filedata = ko.observable(undefined);
        self.filepos = ko.observable(undefined);
        self.jobValidation = ko.observable(undefined);

        self.plate = ko.observable(undefined);

        self.filename = ko.pureComputed(() => {
            return self.filedata() ? self.filedata()["name"] : undefined;
        });
        self.filepath = ko.pureComputed(() => {
            return self.filedata() ? self.filedata()["path"] : undefined;
        });
        self.filedisplay = ko.pureComputed(() => {
            return self.filedata() ? self.filedata()["display"] : undefined;
        });
        self.filesize = ko.pureComputed(() => {
            return self.filedata() ? self.filedata()["size"] : undefined;
        });
        self.filedate = ko.pureComputed(() => {
            return self.filedata() ? self.filedata()["date"] : undefined;
        });
        self.sd = ko.pureComputed(() => {
            return self.filedata() ? self.filedata()["origin"] === "printer" : undefined;
        });
        self.fileid = ko.pureComputed(() => {
            if (!self.filedata()) return undefined;
            const data = self.filedata();
            return `${data.origin}:${data.path}`;
        });

        self.thumbnailLink = ko.pureComputed(() => {
            const data = self.filedata();
            if (data && data.refs && data.refs.thumbnail) {
                const plate = self.plate();
                const url = new URL(data.refs.thumbnail);
                url.searchParams.set("plate", plate || 1);
                return url.toString();
            } else {
                return false;
            }
        });

        self.thumbnailsEnabled = ko.pureComputed(() => {
            const settings = self.settings.settings;
            return (
                settings &&
                settings.appearance &&
                settings.appearance.thumbnails &&
                settings.appearance.thumbnails.stateEnabled &&
                settings.appearance.thumbnails.stateEnabled()
            );
        });
        self.thumbnailsWidth = ko.pureComputed(() => {
            const settings = self.settings.settings;

            let scale = 80;
            if (
                settings &&
                settings.appearance &&
                settings.appearance.thumbnails &&
                settings.appearance.thumbnails.stateScale
            ) {
                scale = settings.appearance.thumbnails.stateScale();
            }
            return `${scale}%`;
        });

        self.calcFileKey = (data) => {
            if (data === undefined) {
                data = self.filedata();
            }
            if (data === undefined) return "";

            const d = {origin: null, path: null, size: null, date: null, ...data};
            return `${d.origin}:${d.path}:${d.size}:${d.date}`.replace(
                /(null)?(:null)+$/,
                ""
            );
        };

        self.progress = ko.observable(undefined);
        self.progressSource = ko.observable(undefined);
        self.printTime = ko.observable(undefined);
        self.printTimeLeft = ko.observable(undefined);
        self.printTimeLeftOrigin = ko.observable(undefined);
        self.timelapse = ko.observable(undefined);
        self.user = ko.observable(undefined);

        self.busyFiles = ko.observableArray([]);

        self.filament = ko.observableArray([]);
        self.estimatedPrintTime = ko.observable(undefined);

        self.currentHeight = ko.observable(undefined);
        self.currentTool = ko.observable(undefined);
        self.layersPrinted = ko.observable(undefined);

        self.errorInfoAvailable = ko.observable(false);
        self.errorInfo = {};

        self.TITLE_PRINT_BUTTON_PAUSED = gettext(
            "Restarts the print job from the beginning"
        );
        self.TITLE_PRINT_BUTTON_UNPAUSED = gettext("Starts the print job");
        self.TITLE_PAUSE_BUTTON_PAUSED = gettext("Resumes the print job");
        self.TITLE_PAUSE_BUTTON_UNPAUSED = gettext("Pauses the print job");

        self.titlePrintButton = ko.observable(self.TITLE_PRINT_BUTTON_UNPAUSED);
        self.titlePauseButton = ko.observable(self.TITLE_PAUSE_BUTTON_UNPAUSED);

        var estimatedPrintTimeStringHlpr = function (fmt) {
            if (self.estimatedPrintTime()) return fmt(self.estimatedPrintTime());
            return "-";
        };
        self.estimatedPrintTimeString = ko.pureComputed(function () {
            return estimatedPrintTimeStringHlpr(
                self.settings.appearance_fuzzyTimes()
                    ? formatFuzzyPrintTime
                    : formatDuration
            );
        });
        self.estimatedPrintTimeExactString = ko.pureComputed(function () {
            return estimatedPrintTimeStringHlpr(formatDuration);
        });
        self.byteString = ko.pureComputed(function () {
            if (!self.filesize()) return "-";
            var filepos = self.filepos() ? formatSize(self.filepos()) : "-";
            return filepos + " / " + formatSize(self.filesize());
        });
        self.heightString = ko.pureComputed(function () {
            if (!self.currentHeight()) return "-";
            return _.sprintf("%.02fmm", self.currentHeight());
        });
        self.printTimeString = ko.pureComputed(function () {
            if (!self.printTime()) return "-";
            return formatDuration(self.printTime());
        });
        var printTimeLeftStringHlpr = function (fmt) {
            if (self.printTimeLeft() === undefined) {
                if (!self.printTime() || !(self.isPrinting() || self.isPaused())) {
                    return "-";
                } else {
                    return gettext("Still stabilizing...");
                }
            } else {
                return fmt(self.printTimeLeft());
            }
        };
        self.printTimeLeftString = ko.pureComputed(function () {
            return printTimeLeftStringHlpr(
                self.settings.appearance_fuzzyTimes()
                    ? formatFuzzyPrintTime
                    : formatDuration
            );
        });
        self.printTimeLeftExactString = ko.pureComputed(function () {
            return printTimeLeftStringHlpr(formatDuration);
        });
        self.printTimeLeftOriginString = ko.pureComputed(function () {
            var value = self.printTimeLeftOrigin();
            switch (value) {
                case "linear": {
                    return gettext(
                        "Based on a linear approximation (very low accuracy, especially at the beginning of the print)"
                    );
                }
                case "analysis": {
                    return gettext(
                        "Based on the estimate from analysis of file (medium accuracy)"
                    );
                }
                case "mixed-analysis": {
                    return gettext(
                        "Based on a mix of estimate from analysis and calculation (medium accuracy)"
                    );
                }
                case "average": {
                    return gettext(
                        "Based on the average total of past prints of this model with the same printer profile (usually good accuracy)"
                    );
                }
                case "mixed-average": {
                    return gettext(
                        "Based on a mix of average total from past prints and calculation (usually good accuracy)"
                    );
                }
                case "estimate": {
                    return gettext("Based on the calculated estimate (best accuracy)");
                }
                case "printer": {
                    return gettext(
                        "Based on information received from your printer (best accuracy)"
                    );
                }
                default: {
                    return "";
                }
            }
        });
        self.printTimeLeftOriginClass = ko.pureComputed(function () {
            var value = self.printTimeLeftOrigin();
            switch (value) {
                default:
                case "linear": {
                    return "text-error";
                }
                case "analysis":
                case "mixed-analysis": {
                    return "text-warning";
                }
                case "average":
                case "mixed-average":
                case "estimate":
                case "printer": {
                    return "text-success";
                }
            }
        });
        self.progressString = ko.pureComputed(function () {
            if (!self.progress()) return 0;
            return self.progress();
        });
        self.progressBarString = ko.pureComputed(function () {
            if (!self.progress()) {
                return "";
            }
            return _.sprintf("%d%%", self.progress());
        });
        self.progressSourceTitle = ko.pureComputed(function () {
            var source = self.progressSource();
            if (typeof source !== "string" || !source || source === "file") {
                return "";
            }
            if (source === "printer") {
                return gettext("Progress provided by the printer");
            }
            if (source.indexOf("plugin:") === 0) {
                return _.sprintf(gettext("Progress provided by plugin %(id)s"), {
                    id: source.substring("plugin:".length)
                });
            }
            return "";
        });
        self.pauseString = ko.pureComputed(function () {
            if (self.isPaused()) return gettext("Continue");
            else return gettext("Pause");
        });

        self.timelapseString = ko.pureComputed(function () {
            var timelapse = self.timelapse();

            if (!timelapse || !timelapse.hasOwnProperty("type")) return "-";

            var type = timelapse["type"];
            if (type === "zchange") {
                return gettext("On Z Change");
            } else if (type === "timed") {
                return (
                    gettext("Timed") +
                    " (" +
                    timelapse["options"]["interval"] +
                    " " +
                    gettext("sec") +
                    ")"
                );
            } else {
                return "-";
            }
        });

        self.userString = ko.pureComputed(function () {
            var user = self.user();
            if (user === "_internal") {
                user = "Internal client";
            }

            var file = self.filename();
            return user ? user : file ? "-" : "";
        });

        self.dateString = ko.pureComputed(function () {
            var date = self.filedate();
            if (!date) {
                return gettext("unknown");
            }

            return formatDate(date, {seconds: true});
        });

        self.iconClasses = ko.pureComputed(() => {
            const data = self.filedata();
            if (!data) return "";

            if (data.type == "folder") {
                return "fa-regular fa-folder";
            } else if (data.type == "machinecode") {
                return "fa-regular fa-file-lines";
            } else if (data.type == "model") {
                return "fa-regular fa-file-image";
            } else {
                return "fa-regular fa-file";
            }
        });

        self.fromCurrentData = function (data) {
            self._fromData(data);
        };

        self.fromHistoryData = function (data) {
            self._fromData(data);
        };

        self.fromTimelapseData = function (data) {
            self.timelapse(data);
        };

        self._fromData = function (data) {
            if (!data) return;

            self._processStateData(data.state);
            self._processJobData(data.job);
            self._processProgressData(data.progress);
            self._processToolData(data.currentTool);
            self._processZData(data.currentZ);
            self._processBusyFiles(data.busyFiles);
            self._processHealth(data.health);

            self._checkHealthRatioCriticality();
        };

        self._processStateData = function (data) {
            if (!data) return;

            var prevPaused = self.isPaused();

            self.stateString(gettext(data.text));
            self.errorString(data.error);
            self.isErrorOrClosed(data.flags.closedOrError);
            self.isOperational(data.flags.operational);
            self.isPaused(data.flags.paused);
            self.isPrinting(data.flags.printing);
            self.isCancelling(data.flags.cancelling);
            self.isPausing(data.flags.pausing);
            self.isError(data.flags.error);
            self.isReady(data.flags.ready);
            self.isSdReady(data.flags.sdReady);

            if (self.isPaused() !== prevPaused) {
                if (self.isPaused()) {
                    self.titlePrintButton(self.TITLE_PRINT_BUTTON_PAUSED);
                    self.titlePauseButton(self.TITLE_PAUSE_BUTTON_PAUSED);
                } else {
                    self.titlePrintButton(self.TITLE_PRINT_BUTTON_UNPAUSED);
                    self.titlePauseButton(self.TITLE_PAUSE_BUTTON_UNPAUSED);
                }
            }
        };

        self._cachedFileKey = undefined;
        self._syncMetadata = (data) => {
            if (
                data &&
                data.file &&
                data.file.origin &&
                data.file.path &&
                !data.file.upload
            ) {
                const futureFileKey = self.calcFileKey(data.file);
                if (futureFileKey !== self._cachedFileKey) {
                    const currentFileKey = self.calcFileKey();
                    if (
                        currentFileKey !== futureFileKey &&
                        !currentFileKey.startsWith(futureFileKey + ":") &&
                        !futureFileKey.startsWith(currentFileKey + ":")
                    ) {
                        self._loadFileData(
                            data.file.origin,
                            data.file.path,
                            data.file
                        ).always(() => {
                            self._cachedFileKey = futureFileKey;
                        });
                    }
                }
            } else {
                self.filedata(undefined);
                self._cachedFileKey = undefined;
            }
        };

        self._processJobData = (data) => {
            if (!data) return;

            self._syncMetadata(data);

            self.jobValidation(data.validation);
            self.estimatedPrintTime(data.estimatedPrintTime);

            const result = [];
            if (
                data.filament &&
                typeof data.filament === "object" &&
                _.keys(data.filament).length > 0
            ) {
                const keys = _.keys(data.filament);
                keys.sort();
                _.each(keys, (key) => {
                    if (
                        !_.startsWith(key, "tool") ||
                        !data.filament[key] ||
                        !data.filament[key].hasOwnProperty("length") ||
                        data.filament[key].length <= 0
                    )
                        return;

                    result.push({
                        name: ko.observable(
                            gettext("Tool") + " " + key.substr("tool".length)
                        ),
                        data: ko.observable(data.filament[key])
                    });
                });
            }
            self.filament(result);

            self.user(data.user);

            self.plate(data.plate);
        };

        self._processProgressData = function (data) {
            if (!data) return;

            if (data.completion) {
                self.progress(data.completion);
            } else {
                self.progress(undefined);
            }
            self.filepos(data.filepos);
            self.progressSource(data.source);
            self.printTime(data.printTime);
            self.printTimeLeft(data.printTimeLeft);
            self.printTimeLeftOrigin(data.printTimeLeftOrigin);

            if (data.layersPrinted !== undefined) {
                self.layersPrinted(data.layersPrinted);
            }
        };

        self._processZData = function (data) {
            self.currentHeight(data);
        };

        self._processToolData = function (data) {
            self.currentTool(data);
        };

        self._processBusyFiles = function (data) {
            if (!data) return;

            var busyFiles = [];
            _.each(data, function (entry) {
                if (entry.hasOwnProperty("path") && entry.hasOwnProperty("origin")) {
                    busyFiles.push(entry.origin + ":" + entry.path);
                }
            });
            self.busyFiles(busyFiles);
        };

        self._processHealth = function (data) {
            if (!data) return;

            self.healthErrorCount(data.count);
            self.healthTotalCount(data.transmitted);
            self.healthRatio(data.ratio);
            self.healthRatioCritical(data.critical);
        };

        self._loadFileData = (origin, path, fallback) => {
            return OctoPrint.files
                .get(origin, path)
                .then((data) => {
                    self.filedata(data);
                })
                .fail(() => {
                    self.filedata(fallback);
                });
        };

        self._checkHealthRatioCriticality = function () {
            if (self.healthRatioCritical()) {
                if (self.healthRatioNotification === undefined) {
                    var message = gettext(
                        "<p>%(ratio)d%% of transmitted lines have triggered errors. " +
                            "The communication with the printer is unreliable " +
                            "and this will likely cause print artefacts and failures.</p><p>Please " +
                            "see <a href='%(url)s' target='_blank'>this FAQ entry</a> " +
                            "on tips on how to solve this.</p>"
                    );
                    message = _.sprintf(message, {
                        ratio: self.healthRatio(),
                        url: "https://faq.octoprint.org/communication-errors"
                    });
                    self.healthRatioNotification = new PNotify({
                        title: gettext("Critical communication health!"),
                        text: message,
                        type: "error",
                        hide: false
                    });
                }
            } else if (self.healthRatioNotification !== undefined) {
                self.healthRatioNotification.remove();
                self.healthRatioNotification = undefined;
            }
        };

        self.refreshJobValidation = function () {
            return OctoPrint.job
                .get()
                .done((data) => {
                    const validation = data && data.job ? data.job.validation : undefined;
                    self.jobValidation(validation);
                })
                .fail(() => {
                    // never let a stale validation from the previously selected
                    // file decide whether the new file may start
                    self.jobValidation(undefined);
                });
        };

        self._lastLifecycleNotificationKey = undefined;

        self._lifecycleNotificationKey = function (kind, payload) {
            payload = payload || {};
            var parts = [
                kind,
                payload.origin || "",
                payload.path || payload.name || self.filepath() || "",
                payload.time,
                payload.progress,
                payload.fileposition
            ];
            return _.map(parts, function (part) {
                return part === undefined || part === null ? "" : String(part);
            }).join(":");
        };

        self._notifyPrintLifecycle = function (kind, payload) {
            // Always raise the in-app toast. Desktop mirroring is decoupled:
            // PNotify's desktop default is only enabled for toasts created
            // while the tab is hidden with the setting on and permission
            // granted, so this toast mirrors to the OS there and stays
            // in-app otherwise.
            payload = payload || {};

            // Cancelling a print fires PrintCancelled and then PrintFailed
            // with reason "cancelled" for the same job. Normalize the
            // second event onto the first so the pair raises one toast,
            // which also covers a duplicated delivery after a reconnect.
            var normalizedKind = kind;
            if (kind === "failed" && payload.reason === "cancelled") {
                normalizedKind = "cancelled";
            }

            var key = self._lifecycleNotificationKey(normalizedKind, payload);
            if (key === self._lastLifecycleNotificationKey) return;
            self._lastLifecycleNotificationKey = key;

            var titles = {
                started: [gettext("Print started"), "success"],
                done: [gettext("Print done"), "success"],
                failed: [gettext("Print failed"), "error"],
                cancelled: [gettext("Print cancelled"), "error"],
                paused: [gettext("Print paused"), "notice"]
            };
            var titleAndType = titles[normalizedKind] || titles.started;

            var details = [];

            var data = self.filedata();
            var displayName;
            if (
                data &&
                data.display &&
                (payload.path === undefined ||
                    data.path === payload.path ||
                    (payload.name && data.name === payload.name))
            ) {
                displayName = data.display;
            } else if (payload.name) {
                displayName = payload.name;
            } else if (data && data.display) {
                displayName = data.display;
            }
            if (displayName) {
                // Toast text is HTML; a file name is user-supplied input
                // and must never be interpolated unescaped.
                details.push(
                    _.sprintf(gettext("File: %(name)s"), {
                        name: _.escape(displayName)
                    })
                );
            }

            var elapsed = payload.time;
            if (!elapsed && normalizedKind === "paused") {
                elapsed = self.printTime();
            }
            if (elapsed) {
                details.push(
                    _.sprintf(gettext("Elapsed: %(time)s"), {
                        time: formatDuration(elapsed)
                    })
                );
            }

            if (normalizedKind === "started") {
                var filamentEntries = self.filament() || [];
                if (filamentEntries.length) {
                    details.push(
                        _.sprintf(gettext("Filament: %(filament)s"), {
                            filament: _.map(filamentEntries, function (entry) {
                                return formatFilament(entry.data());
                            }).join(", ")
                        })
                    );
                }
            }

            new PNotify({
                title: titleAndType[0],
                text: details.join("<br>"),
                type: titleAndType[1]
            });
        };

        self.print = function (fileData) {
            if (self.isPaused()) {
                showConfirmationDialog({
                    message: gettext(
                        "This will restart the print job from the beginning. Please ensure that the print bed is clear."
                    ),
                    onproceed: function () {
                        OctoPrint.job.restart().fail((xhr) => {
                            self.showJobCommandError(
                                xhr,
                                gettext("Could not restart print job")
                            );
                        });
                    }
                });
            } else {
                const proceed = function (force) {
                    const callback = function (params) {
                        const payload = {params: params};
                        if (force) {
                            payload.force = true;
                        }
                        OctoPrint.job.start(payload).fail((xhr) => {
                            self.showJobCommandError(
                                xhr,
                                gettext("Could not start print job")
                            );
                        });
                    };

                    let prevented = false;
                    callViewModels(self.allViewModels, "onBeforePrintStart", (method) => {
                        prevented =
                            prevented ||
                            method(callback, fileData || self.filedata()) === false;
                    });

                    if (!prevented) {
                        callback();
                    }
                };

                const validation = self.jobValidation();
                const incomplete =
                    validation !== undefined &&
                    validation !== null &&
                    validation.state === "incomplete";

                if (incomplete) {
                    showConfirmationDialog({
                        message: gettext(
                            "The selected file appears to be incomplete and may stop mid-print. " +
                                "It was most likely truncated during upload. Please check the file before printing."
                        ),
                        question: gettext("Do you want to start the print job anyway?"),
                        cancel: gettext("No"),
                        proceed: gettext("Yes, start anyway"),
                        onproceed: function () {
                            proceed(true);
                        },
                        nofade: true
                    });
                } else if (!self.settings.feature_printStartConfirmation()) {
                    proceed(false);
                } else {
                    showConfirmationDialog({
                        message: gettext(
                            "This will start a new print job. Please ensure that the print bed is clear."
                        ),
                        question: gettext("Do you want to start the print job now?"),
                        cancel: gettext("No"),
                        proceed: gettext("Yes"),
                        onproceed: function () {
                            proceed(false);
                        },
                        nofade: true
                    });
                }
            }
        };

        self.onlyPause = function () {
            OctoPrint.job.pause();
        };

        self.onlyResume = function () {
            OctoPrint.job.resume();
        };

        self.pause = function (action) {
            OctoPrint.job.togglePause();
        };

        self._getLayersPrinted = () => {
            const layers = Number(self.layersPrinted());
            if (Number.isFinite(layers) && layers >= 0) {
                return layers;
            }

            return undefined;
        };

        self._cancelConfirmationMessage = (decision, elapsedMinutes, layersPrinted) => {
            const parts = [gettext("This will cancel your print.")];

            const minutesThreshold = Number(
                self.settings.feature_printCancelConfirmationAfterMinutes()
            );
            const layersThreshold = Number(
                self.settings.feature_printCancelConfirmationAfterLayers()
            );

            if (decision.reason === "threshold") {
                const reached = [];

                if (
                    minutesThreshold > 0 &&
                    Number.isFinite(elapsedMinutes) &&
                    elapsedMinutes >= minutesThreshold
                ) {
                    reached.push(
                        _.sprintf(gettext("been running for %(duration)s"), {
                            duration: formatFuzzyPrintTime(elapsedMinutes * 60)
                        })
                    );
                }

                if (
                    layersThreshold > 0 &&
                    Number.isFinite(layersPrinted) &&
                    layersPrinted >= layersThreshold
                ) {
                    reached.push(
                        _.sprintf(gettext("printed %(layers)d layers"), {
                            layers: layersPrinted
                        })
                    );
                }

                if (reached.length > 0) {
                    parts.push(
                        _.sprintf(gettext("The print has %(reasons)s."), {
                            reasons: reached.join(gettext(" and "))
                        })
                    );
                }
            } else if (decision.reason === "unknown") {
                parts.push(
                    gettext(
                        "The progress of the print is unknown, so it cannot be cancelled without confirmation."
                    )
                );
            }

            return parts.join(" ");
        };

        self.cancel = function () {
            const elapsedMinutes = Number.isFinite(self.printTime())
                ? self.printTime() / 60
                : undefined;

            const decision = evaluateCancelPrintConfirmation({
                enabled: self.settings.feature_printCancelConfirmation(),
                minutes: self.settings.feature_printCancelConfirmationAfterMinutes(),
                layers: self.settings.feature_printCancelConfirmationAfterLayers(),
                elapsedMinutes: elapsedMinutes,
                layersPrinted: self._getLayersPrinted()
            });

            if (!decision.required) {
                OctoPrint.job.cancel();
                return;
            }

            showConfirmationDialog({
                message: self._cancelConfirmationMessage(
                    decision,
                    elapsedMinutes,
                    self._getLayersPrinted()
                ),
                cancel: gettext("No, continue the print"),
                proceed: gettext("Yes, cancel the print"),
                onproceed: function () {
                    OctoPrint.job.cancel();
                },
                nofade: true
            });
        };

        self._processResumeInfo = function (data) {
            self.resumeInfo(data || undefined);
            const preamble = (data && data.preamble) || [];
            self.resumePreamble(preamble.join("\n"));
            if (data) {
                self.resumeLine(data.line);
            }
            self.resumeConfirmed(false);
        };

        self.requestResumeInfo = function (line) {
            if (line !== undefined && line !== null) {
                OctoPrint.job
                    .previewResume(line)
                    .done((data) => self._processResumeInfo(data))
                    .fail(() => self._processResumeInfo(undefined));
            } else {
                OctoPrint.job
                    .getResumeInfo()
                    .done((data) => self._processResumeInfo(data))
                    .fail(() => self._processResumeInfo(undefined));
            }
        };

        self.showResumeDialog = function () {
            const info = self.resumeInfo();
            self.resumeConfirmed(false);
            self.requestResumeInfo(info ? info.line : undefined);
            $("#resumePrintDialog").modal("show");
        };

        self.previewResumeLine = function () {
            const line = parseInt(self.resumeLine(), 10);
            if (isNaN(line) || line < 1) {
                return;
            }
            self.requestResumeInfo(line);
        };

        self.resumeFromLine = function () {
            const info = self.resumeInfo();
            if (!info || !info.available) {
                return;
            }

            const line = parseInt(self.resumeLine(), 10);
            if (isNaN(line) || line < 1) {
                return;
            }

            const preamble = self.resumePreamble().split("\n");

            showConfirmationDialog({
                message: gettext(
                    "This will home the printer, move to the recorded position and then continue the print from the selected g-code line. The model may already be detached from the bed or the nozzle may collide with it. Make sure you have reviewed the preamble and the machine is safe to move."
                ),
                question: gettext("Do you want to resume the print job now?"),
                cancel: gettext("No"),
                proceed: gettext("Yes, resume the print"),
                nofade: true,
                onproceed: function () {
                    OctoPrint.job
                        .resumeFromLine({
                            line: line,
                            preamble: preamble,
                            confirm: true
                        })
                        .done(() => {
                            $("#resumePrintDialog").modal("hide");
                        })
                        .fail((xhr) => {
                            const message =
                                (xhr.responseJSON && xhr.responseJSON.error) ||
                                gettext(
                                    "The print job could not be resumed. Please check octoprint.log for details."
                                );
                            new PNotify({
                                title: gettext("Could not resume print job"),
                                text: _.escape(message),
                                type: "error",
                                hide: false
                            });
                        });
                }
            });
        };

        self.showFirmwareErrorModal = (data) => {
            if (!data) {
                data = self.errorInfo;
            }
            if (!data) return;

            const modal = $("#firmwareErrorModal");
            if (!modal.length) return;

            $("#firmwareErrorModalError", modal).text(data.error);

            switch (data.consequence) {
                case "emergency": {
                    $("#firmwareErrorModalM112", modal).show();
                    $("#firmwareErrorModalDisconnect", modal).hide();
                    $("#firmwareErrorModalCancel", modal).hide();
                    break;
                }
                case "disconnect": {
                    $("#firmwareErrorModalM112", modal).hide();
                    $("#firmwareErrorModalDisconnect", modal).show();
                    $("#firmwareErrorModalCancel", modal).hide();
                    break;
                }
                case "cancel": {
                    $("#firmwareErrorModalM112", modal).hide();
                    $("#firmwareErrorModalDisconnect", modal).hide();
                    $("#firmwareErrorModalCancel", modal).show();
                    break;
                }
                default: {
                    $("#firmwareErrorModalM112", modal).hide();
                    $("#firmwareErrorModalDisconnect", modal).hide();
                    $("#firmwareErrorModalCancel", modal).hide();
                    break;
                }
            }

            if (data.faq) {
                $("#firmwareErrorModalFaq a", modal).attr(
                    "href",
                    "https://faq.octoprint.org/" + data.faq
                );
                $("#firmwareErrorModalFaq", modal).show();
            } else {
                $("#firmwareErrorModalFaq", modal).hide();
            }

            const logs = $("#firmwareErrorModalLogs", modal);
            const logOutput = $("#firmwareErrorModalLogsOutput", logs);
            if (data.logs) {
                logOutput.empty();
                _.each(data.logs, (line) => {
                    logOutput.append(
                        '<span class="line">' + _.escape(line) + "\n" + "</span>"
                    );
                });
                logs.show();
            } else {
                logs.hide();
            }

            modal.modal("show");

            logOutput.scrollTop(logOutput.prop("scrollHeight"));
        };

        self.requestErrorInfo = () => {
            OctoPrint.printer.getErrorInfo().then((data) => {
                if (data && data.error && data.error !== "") {
                    self.errorInfoAvailable(true);
                    self.errorInfo = data;
                } else {
                    self.errorInfoAvailable(false);
                    self.errorInfo = {};
                }
            });
        };

        self.showJobCommandError = (xhr, title) => {
            const message =
                (xhr.responseJSON && xhr.responseJSON.error) ||
                gettext("Please check octoprint.log for details.");
            showMessageDialog({
                title: title,
                message: $("<p>").text(message).addClass("text-error")
            });
        };

        self._diskspaceAreaLabel = (payload) => {
            const labels = {
                uploads: gettext("upload storage"),
                configuration: gettext("configuration storage")
            };
            const areas = (payload && Array.isArray(payload.areas) ? payload.areas : [])
                .map((area) => labels[area])
                .filter((label) => label);
            if (areas.length === 0) return gettext("storage");
            if (areas.length === 1) return areas[0];
            return _.sprintf(gettext("%(first)s and %(second)s"), {
                first: areas.slice(0, -1).join(", "),
                second: areas[areas.length - 1]
            });
        };

        self._diskspaceNotificationKey = (payload) => {
            const areas = payload && Array.isArray(payload.areas) ? payload.areas : [];
            return areas.slice().sort().join(",") || "storage";
        };

        self.onEventDiskSpaceLow = (payload) => {
            payload = payload || {};
            const key = self._diskspaceNotificationKey(payload);
            const critical = payload.level === "critical";
            const area = self._diskspaceAreaLabel(payload);
            const free = formatSize(payload.free);
            const text = critical
                ? _.sprintf(
                      gettext(
                          "Free disk space on %(area)s is critically low: only %(free)s left. Uploads and configuration saves will fail until disk space is freed."
                      ),
                      {area: area, free: free}
                  )
                : _.sprintf(
                      gettext(
                          "Free disk space on %(area)s is running low: only %(free)s left. Free up disk space to avoid failed uploads or configuration saves."
                      ),
                      {area: area, free: free}
                  );

            const existing = self._diskspaceNotifications[key];
            if (existing !== undefined) {
                existing.remove();
            }
            self._diskspaceNotifications[key] = new PNotify({
                title: critical
                    ? gettext("Critically low disk space")
                    : gettext("Low disk space"),
                text: _.escape(text),
                type: critical ? "error" : "warning",
                hide: false
            });
        };

        self.onEventDiskSpaceRecovered = (payload) => {
            payload = payload || {};
            const key = self._diskspaceNotificationKey(payload);
            const existing = self._diskspaceNotifications[key];
            if (existing !== undefined) {
                existing.remove();
                delete self._diskspaceNotifications[key];
            }
        };

        self.onEventGcodeScriptError = (payload) => {
            payload = payload || {};
            const name = payload.name || gettext("unknown");
            let text = _.sprintf(
                gettext(
                    "The G-code script '%(name)s' could not be rendered and was not sent."
                ),
                {name: name}
            );
            if (payload.line !== null && payload.line !== undefined) {
                text += " " + _.sprintf(gettext("Line %(line)s."), {line: payload.line});
            }
            if (payload.error) {
                text += " " + payload.error;
            }

            new PNotify({
                title: gettext("G-code script error"),
                text: _.escape(text),
                type: "error",
                hide: false
            });
        };

        self.onEventError = (payload) => {
            if (payload.reason === "firmware") {
                self.errorInfo = payload;
                self.errorInfoAvailable(true);
                self.showFirmwareErrorModal();
            }
        };

        self.onEventConnecting = self.onEventPrintCancelling = () => {
            self.requestErrorInfo();
            self.requestResumeInfo();
        };

        self.onEventPrintStarted = (payload) => {
            self.layersPrinted(undefined);
            self.requestErrorInfo();
            self.requestResumeInfo();
            self._notifyPrintLifecycle("started", payload);
        };

        self.onEventPrintDone = (payload) => {
            self.requestResumeInfo();
            self._notifyPrintLifecycle("done", payload);
        };

        self.onEventPrintFailed = (payload) => {
            self.requestResumeInfo();
            self._notifyPrintLifecycle(
                payload && payload.reason === "cancelled" ? "cancelled" : "failed",
                payload
            );
        };

        self.onEventPrintCancelled = (payload) => {
            self.requestResumeInfo();
            self._notifyPrintLifecycle("cancelled", payload);
        };

        self.onEventPrintPaused = (payload) => {
            self._notifyPrintLifecycle("paused", payload);
        };

        self.onEventPrintResumed = () => {
            // A pause after a resume is a new lifecycle event, not a replay
            // of the pause before it.
            self._lastLifecycleNotificationKey = undefined;
        };

        self.onEventConnected = self.onEventDisconnected = () => {
            self.requestErrorInfo();
            self.requestResumeInfo();
        };

        self.onEventFileSelected = self.onEventFileDeselected = () => {
            self.requestResumeInfo();
        };

        self.onUserPermissionsChanged =
            self.onUserLoggedIn =
            self.onUserLoggedOut =
                () => {
                    self.requestErrorInfo();
                    self.requestResumeInfo();
                };

        self.onAllBound = (allViewModels) => {
            self.allViewModels = allViewModels;
            self.requestResumeInfo();
        };
    }

    OCTOPRINT_VIEWMODELS.push({
        construct: PrinterStateViewModel,
        dependencies: ["loginStateViewModel", "settingsViewModel", "accessViewModel"],
        elements: ["#state_wrapper", "#drop_overlay", "#resumePrintDialog"]
    });
});
