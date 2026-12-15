$(function () {
    function SettingsViewModel(parameters) {
        var self = this;

        self.loginState = parameters[0];
        self.access = parameters[1];
        self.printerProfiles = parameters[2];
        self.about = parameters[3];

        // TODO remove in 2.1.0, this is only for backwards compatibility
        self.users = self.access.users;

        // use this promise to do certain things once the SettingsViewModel has processed
        // its first request
        var firstRequest = $.Deferred();
        self.firstRequest = firstRequest.promise();

        self.allViewModels = [];

        self.receiving = ko.observable(false);
        self.sending = ko.observable(false);
        self.exchanging = ko.pureComputed(function () {
            return self.receiving() || self.sending();
        });
        self.outstanding = [];

        self.active = false;
        self.sawUpdateEventWhileActive = false;
        self.ignoreNextUpdateEvent = false;

        self.settingsDialog = undefined;
        self.settings_dialog_update_detected = undefined;
        self.translationManagerDialog = undefined;
        self.translationUploadElement = $(
            "#settings_appearance_managelanguagesdialog_upload"
        );
        self.translationUploadButton = $(
            "#settings_appearance_managelanguagesdialog_upload_start"
        );

        self.translationUploadFilename = ko.observable();
        self.invalidTranslationArchive = ko.pureComputed(function () {
            var name = self.translationUploadFilename();
            return name !== undefined && !_.endsWith(name.toLocaleLowerCase(), ".zip");
        });
        self.enableTranslationUpload = ko.pureComputed(function () {
            var name = self.translationUploadFilename();
            return (
                name !== undefined &&
                name.trim() != "" &&
                !self.invalidTranslationArchive()
            );
        });

        self.translations = new ItemListHelper(
            "settings.translations",
            {
                locale: function (a, b) {
                    // sorts ascending
                    if (a["locale"].toLocaleLowerCase() < b["locale"].toLocaleLowerCase())
                        return -1;
                    if (a["locale"].toLocaleLowerCase() > b["locale"].toLocaleLowerCase())
                        return 1;
                    return 0;
                }
            },
            {},
            "locale",
            [],
            [],
            0
        );

        self.appearance_available_colors = ko.observable([
            {key: "default", name: gettext("default")},
            {key: "red", name: gettext("red")},
            {key: "orange", name: gettext("orange")},
            {key: "yellow", name: gettext("yellow")},
            {key: "green", name: gettext("green")},
            {key: "blue", name: gettext("blue")},
            {key: "violet", name: gettext("violet")},
            {key: "black", name: gettext("black")},
            {key: "white", name: gettext("white")}
        ]);

        self.appearance_colorName = function (color) {
            switch (color) {
                case "red":
                    return gettext("red");
                case "orange":
                    return gettext("orange");
                case "yellow":
                    return gettext("yellow");
                case "green":
                    return gettext("green");
                case "blue":
                    return gettext("blue");
                case "violet":
                    return gettext("violet");
                case "black":
                    return gettext("black");
                case "white":
                    return gettext("white");
                case "default":
                    return gettext("default");
                default:
                    return color;
            }
        };

        self.webcam_available_videocodecs = ["libx264", "mpeg2video"];

        var auto_locale = {
            language: "_default",
            display: gettext("Autodetect from browser"),
            english: undefined
        };
        self.locales = ko.observableArray(
            [auto_locale].concat(
                _.sortBy(_.values(AVAILABLE_LOCALES), function (n) {
                    return n.display;
                })
            )
        );
        self.locale_languages = _.keys(AVAILABLE_LOCALES);

        self.api_allowCrossOrigin = ko.observable(undefined);

        self.reauthReqs = undefined;
        self.accessControl_defaultReauthenticationTimeout = ko.observable(undefined);

        self.appearance_name = ko.observable(undefined);
        self.appearance_color = ko.observable(undefined);
        self.appearance_colorTransparent = ko.observable();
        self.appearance_colorIcon = ko.observable();
        self.appearance_defaultLanguage = ko.observable();
        self.appearance_showFahrenheitAlso = ko.observable(undefined);
        self.appearance_fuzzyTimes = ko.observable(undefined);
        self.appearance_closeModalsWithClick = ko.observable(undefined);
        self.appearance_showInternalFilename = ko.observable(undefined);
        self.appearance_desktopNotifications = ko.observable(undefined);

        self.printer_defaultExtrusionLength = ko.observable(undefined);

        self.webcam_webcamEnabled = ko.observable(undefined);
        self.webcam_timelapseEnabled = ko.observable(undefined);
        self.webcam_snapshotTimeout = ko.observable(undefined);
        self.webcam_snapshotSslValidation = ko.observable(undefined);
        self.webcam_ffmpegPath = ko.observable(undefined);
        self.webcam_ffmpegPathConfigured = ko.observable(undefined);
        self.webcam_ffmpegCommandline = ko.observable(undefined);
        self.webcam_bitrate = ko.observable(undefined);
        self.webcam_ffmpegThreads = ko.observable(undefined);
        self.webcam_ffmpegVideoCodec = ko.observable(undefined);
        self.webcam_watermark = ko.observable(undefined);
        self.webcam_renderAfterPrintDelay = ko.observable(undefined);
        self.webcam_defaultWebcam = ko.observable(undefined);
        self.webcam_snapshotWebcam = ko.observable(undefined);
        self.webcam_webcams = ko.observableArray([]);

        self.feature_temperatureGraph = ko.observable(undefined);
        self.feature_fanSpeed = ko.observable(undefined);
        self.feature_sdSupport = ko.observable(undefined);
        self.feature_keyboardControl = ko.observable(undefined);
        self.feature_pollWatched = ko.observable(undefined);
        self.feature_modelSizeDetection = ko.observable(undefined);
        self.feature_rememberFileFolder = ko.observable(undefined);
        self.feature_printStartConfirmation = ko.observable(undefined);
        self.feature_printCancelConfirmation = ko.observable(undefined);
        self.feature_printCancelConfirmationAfterMinutes = ko.observable(undefined);
        self.feature_printCancelConfirmationAfterLayers = ko.observable(undefined);
        self.feature_printCancelConfirmationMode = ko.pureComputed({
            read: function () {
                if (!self.feature_printCancelConfirmation()) {
                    return "never";
                }

                const minutes = Number(
                    self.feature_printCancelConfirmationAfterMinutes()
                );
                const layers = Number(self.feature_printCancelConfirmationAfterLayers());
                if (minutes > 0 || layers > 0) {
                    return "threshold";
                }

                return "always";
            },
            write: function (value) {
                if (value === "never") {
                    self.feature_printCancelConfirmation(false);
                } else if (value === "always") {
                    self.feature_printCancelConfirmation(true);
                    self.feature_printCancelConfirmationAfterMinutes(0);
                    self.feature_printCancelConfirmationAfterLayers(0);
                } else if (value === "threshold") {
                    self.feature_printCancelConfirmation(true);
                    const minutes = Number(
                        self.feature_printCancelConfirmationAfterMinutes()
                    );
                    const layers = Number(
                        self.feature_printCancelConfirmationAfterLayers()
                    );
                    if (!(minutes > 0) && !(layers > 0)) {
                        self.feature_printCancelConfirmationAfterMinutes(10);
                    }
                }
            },
            owner: self
        });
        self.feature_uploadOverwriteConfirmation = ko.observable(undefined);
        self.feature_fileDeleteConfirmation = ko.observable(undefined);
        self.feature_g90InfluencesExtruder = ko.observable(undefined);
        self.feature_autoUppercaseBlocklist = ko.observable(undefined);
        self.feature_enableDragDropUpload = ko.observable(undefined);

        self.gcodeAnalysis_runAt = ko.observable(undefined);

        self.folder_uploads = ko.observable(undefined);
        self.folder_timelapse = ko.observable(undefined);
        self.folder_watched = ko.observable(undefined);

        self.scripts_gcode_beforePrintStarted = ko.observable(undefined);
        self.scripts_gcode_afterPrintDone = ko.observable(undefined);
        self.scripts_gcode_afterPrintCancelled = ko.observable(undefined);
        self.scripts_gcode_afterPrintPaused = ko.observable(undefined);
        self.scripts_gcode_beforePrintResumed = ko.observable(undefined);
        self.scripts_gcode_afterPrinterConnected = ko.observable(undefined);
        self.scripts_gcode_beforePrinterDisconnected = ko.observable(undefined);
        self.scripts_gcode_afterToolChange = ko.observable(undefined);
        self.scripts_gcode_beforeToolChange = ko.observable(undefined);
        self.scripts_failOnBrokenBeforePrintStarted = ko.observable(undefined);
        self.scriptValidation = ko.observable({});
        self.scriptValidationErrors = ko.pureComputed(function () {
            const result = [];
            const validation = self.scriptValidation();
            _.forOwn((validation && validation.gcode) || {}, function (entry, name) {
                if (entry && !entry.valid) {
                    result.push({name: name, error: entry.error, line: entry.line});
                }
            });
            return result;
        });

        self.temperature_profiles = ko.observableArray(undefined);
        self.temperature_cutoff = ko.observable(undefined);
        self.temperature_sendAutomatically = ko.observable(undefined);
        self.temperature_sendAutomaticallyAfter = ko.observable(undefined);

        self.system_actions = ko.observableArray([]);

        self.terminalFilters = ko.observableArray([]);
        self.terminal_showTimestamps = ko.observable(false);

        self.server_commands_systemShutdownCommand = ko.observable(undefined);
        self.server_commands_systemRestartCommand = ko.observable(undefined);
        self.server_commands_serverRestartCommand = ko.observable(undefined);

        self.server_diskspace_warning = ko.observable();
        self.server_diskspace_critical = ko.observable();
        self.server_diskspace_warning_str = sizeObservable(self.server_diskspace_warning);
        self.server_diskspace_critical_str = sizeObservable(
            self.server_diskspace_critical
        );

        self.server_onlineCheck_enabled = ko.observable();
        self.server_onlineCheck_interval = ko.observable();
        self.server_onlineCheck_host = ko.observable();
        self.server_onlineCheck_port = ko.observable();
        self.server_onlineCheck_name = ko.observable();

        self.server_pluginBlocklist_enabled = ko.observable();
        self.server_pluginBlocklist_url = ko.observable();
        self.server_pluginBlocklist_ttl = ko.observable();

        self.server_allowFraming = ko.observable();

        self.settings = undefined;
        self.lastReceivedSettings = undefined;

        self.webcam_ffmpegPathText = ko.observable();
        self.webcam_ffmpegPathOk = ko.observable(false);
        self.webcam_ffmpegPathBroken = ko.observable(false);
        self.webcam_ffmpegPathReset = function () {
            self.webcam_ffmpegPathText("");
            self.webcam_ffmpegPathOk(false);
            self.webcam_ffmpegPathBroken(false);
        };

        self.server_onlineCheckText = ko.observable();
        self.server_onlineCheckOk = ko.observable(false);
        self.server_onlineCheckBroken = ko.observable(false);
        self.server_onlineCheckReset = function () {
            self.server_onlineCheckText("");
            self.server_onlineCheckOk(false);
            self.server_onlineCheckBroken(false);
        };
        self.server_onlineCheckResolutionText = ko.observable();
        self.server_onlineCheckResolutionOk = ko.observable(false);
        self.server_onlineCheckResolutionBroken = ko.observable(false);
        self.server_onlineCheckResolutionReset = function () {
            self.server_onlineCheckResolutionText("");
            self.server_onlineCheckResolutionOk(false);
            self.server_onlineCheckResolutionBroken(false);
        };

        var folderTypes = ["uploads", "timelapse", "watched"];

        var checkForDuplicateFolders = function () {
            _.each(folderTypes, function (folderType) {
                var path = self["folder_" + folderType]();
                var duplicate = false;
                _.each(folderTypes, function (otherFolderType) {
                    if (folderType !== otherFolderType) {
                        duplicate =
                            duplicate || path === self["folder_" + otherFolderType]();
                    }
                });
                self.testFolderConfigDuplicate[folderType](duplicate);
            });
        };

        self.testFolderConfigText = {};
        self.testFolderConfigOk = {};
        self.testFolderConfigBroken = {};
        self.testFolderConfigDuplicate = {};
        self.testFolderConfigError = {};
        self.testFolderConfigSuccess = {};
        _.each(folderTypes, function (folderType) {
            self.testFolderConfigText[folderType] = ko.observable("");
            self.testFolderConfigOk[folderType] = ko.observable(false);
            self.testFolderConfigBroken[folderType] = ko.observable(false);
            self.testFolderConfigDuplicate[folderType] = ko.observable(false);
            self.testFolderConfigError[folderType] = ko.pureComputed(function () {
                return (
                    self.testFolderConfigBroken[folderType]() ||
                    self.testFolderConfigDuplicate[folderType]()
                );
            });
            self.testFolderConfigSuccess[folderType] = ko.pureComputed(function () {
                return (
                    self.testFolderConfigOk[folderType]() &&
                    !self.testFolderConfigDuplicate[folderType]()
                );
            });
            self["folder_" + folderType].subscribe(checkForDuplicateFolders);
        });
        self.testFolderConfigReset = function () {
            _.each(folderTypes, function (folderType) {
                self.testFolderConfigText[folderType]("");
                self.testFolderConfigOk[folderType](false);
                self.testFolderConfigBroken[folderType](false);
            });
        };
        self.testFoldersDuplicate = ko.pureComputed(function () {
            var foundDupe = false;
            _.each(folderTypes, function (folderType) {
                foundDupe = foundDupe || self.testFolderConfigDuplicate[folderType]();
            });
            return foundDupe;
        });

        self.observableCopies = {};
        _.each(self.observableCopies, function (value, key) {
            if (self.hasOwnProperty(value)) {
                self[key] = self[value];
            }
        });

        self.webcamCompat = {
            webcam_streamUrl: "streamUrl",
            webcam_streamRatio: "streamRatio",
            webcam_streamTimeout: "streamTimeout",
            webcam_streamWebrtcIceServers: "streamWebrtcIceServers",
            webcam_snapshotUrl: "snapshotUrl",
            webcam_flipH: "flipH",
            webcam_flipV: "flipV",
            webcam_rotate90: "rotate90",
            webcam_cacheBuster: "cacheBuster"
        };
        self._webcamCompatWarned = {};

        self.addTemperatureProfile = function () {
            self.temperature_profiles.push({
                name: "New",
                extruder: 0,
                bed: 0,
                chamber: 0
            });
        };

        self.removeTemperatureProfile = function (profile) {
            self.temperature_profiles.remove(profile);
        };

        self.defaultTerminalFilters =
            typeof DEFAULT_TERMINAL_FILTERS !== "undefined"
                ? DEFAULT_TERMINAL_FILTERS
                : [];

        self.terminalFilterHasDefault = function (filter) {
            return !!_.find(self.defaultTerminalFilters, {name: filter.name()});
        };

        self.terminalFilterMatchesDefault = function (filter) {
            var def = _.find(self.defaultTerminalFilters, {name: filter.name()});
            return !!def && filter.regex() === def.regex;
        };

        self.terminalFiltersMatchDefaults = ko.pureComputed(function () {
            return _.isEqual(
                _.map(self.terminalFilters(), function (f) {
                    return {name: f.name(), regex: f.regex()};
                }),
                self.defaultTerminalFilters
            );
        });

        self._wrapTerminalFilter = function (filter) {
            return {
                name: ko.observable(filter.name),
                regex: ko.observable(filter.regex)
            };
        };

        self.addTerminalFilter = function () {
            self.terminalFilters.push(
                self._wrapTerminalFilter({
                    name: "New",
                    regex: "(>>>\\s+(N\\d+\\s+)?M105)|(<<<\\s+(ok\\s+([PBN]\\d+\\s+)*)?.*([BCLPR]|T\\d*):-?\\d+)"
                })
            );
        };

        self.removeTerminalFilter = function (filter) {
            self.terminalFilters.remove(filter);
        };

        self.resetTerminalFilter = function (filter) {
            var def = _.find(self.defaultTerminalFilters, {name: filter.name()});
            if (def) {
                filter.regex(def.regex);
            }
        };

        self.resetAllTerminalFilters = function () {
            showConfirmationDialog(
                gettext(
                    "This will reset all terminal filters to their defaults. Any custom filters will be lost."
                ),
                function () {
                    self.terminalFilters(
                        _.map(self.defaultTerminalFilters, self._wrapTerminalFilter)
                    );
                }
            );
        };

        self.testWebcamFfmpegPathBusy = ko.observable(false);
        self.testWebcamFfmpegPath = function () {
            if (!self.webcam_ffmpegPath()) {
                return;
            }

            if (self.testWebcamFfmpegPathBusy()) {
                return;
            }

            self.loginState.reauthenticateIfNecessary(() => {
                self.testWebcamFfmpegPathBusy(true);
                OctoPrint.util
                    .testExecutable(self.webcam_ffmpegPath())
                    .done(function (response) {
                        if (!response.result) {
                            if (!response.exists) {
                                self.webcam_ffmpegPathText(
                                    gettext("The path doesn't exist")
                                );
                            } else if (!response.typeok) {
                                self.webcam_ffmpegPathText(
                                    gettext("The path is not a file")
                                );
                            } else if (!response.access) {
                                self.webcam_ffmpegPathText(
                                    gettext("The path is not an executable")
                                );
                            }
                        } else {
                            self.webcam_ffmpegPathText(gettext("The path is valid"));
                        }
                        self.webcam_ffmpegPathOk(response.result);
                        self.webcam_ffmpegPathBroken(!response.result);
                    })
                    .always(function () {
                        self.testWebcamFfmpegPathBusy(false);
                    });
            });
        };

        self.testOnlineConnectivityConfigBusy = ko.observable(false);
        self.testOnlineConnectivityConfig = function () {
            if (!self.server_onlineCheck_host()) return;
            if (!self.server_onlineCheck_port()) return;
            if (self.testOnlineConnectivityConfigBusy()) return;

            self.loginState.reauthenticateIfNecessary(() => {
                self.testOnlineConnectivityConfigBusy(true);
                OctoPrint.util
                    .testServer(
                        self.server_onlineCheck_host(),
                        self.server_onlineCheck_port()
                    )
                    .done(function (response) {
                        if (!response.result) {
                            self.server_onlineCheckText(
                                gettext("The server is not reachable")
                            );
                        } else {
                            self.server_onlineCheckText(
                                gettext("The server is reachable")
                            );
                        }
                        self.server_onlineCheckOk(response.result);
                        self.server_onlineCheckBroken(!response.result);
                    })
                    .always(function () {
                        self.testOnlineConnectivityConfigBusy(false);
                    });
            });
        };

        self.testOnlineConnectivityResolutionConfigBusy = ko.observable(false);
        self.testOnlineConnectivityResolutionConfig = function () {
            if (!self.server_onlineCheck_name()) return;
            if (self.testOnlineConnectivityResolutionConfigBusy()) return;

            self.loginState.reauthenticateIfNecessary(() => {
                self.testOnlineConnectivityResolutionConfigBusy(true);
                OctoPrint.util
                    .testResolution(self.server_onlineCheck_name())
                    .done(function (response) {
                        if (!response.result) {
                            self.server_onlineCheckResolutionText(
                                gettext("Name cannot be resolved")
                            );
                        } else {
                            self.server_onlineCheckResolutionText(
                                gettext("Name can be resolved")
                            );
                        }
                        self.server_onlineCheckResolutionOk(response.result);
                        self.server_onlineCheckResolutionBroken(!response.result);
                    })
                    .always(function () {
                        self.testOnlineConnectivityResolutionConfigBusy(false);
                    });
            });
        };

        self.testFolderConfigBusy = ko.observable(false);
        self.testFolderConfig = function (folder) {
            var observable = "folder_" + folder;
            if (!self.hasOwnProperty(observable)) return;
            if (self.testFolderConfigBusy()) return;

            var opts = {
                check_type: "dir",
                check_access: "w",
                allow_create_dir: true,
                check_writable_dir: true
            };
            var path = self[observable]();

            self.loginState.reauthenticateIfNecessary(() => {
                self.testFolderConfigBusy(true);

                OctoPrint.util
                    .testPath(path, opts)
                    .done(function (response) {
                        if (!response.result) {
                            if (response.broken_symlink) {
                                self.testFolderConfigText[folder](
                                    gettext("The path is a broken symlink.")
                                );
                            } else if (!response.exists) {
                                self.testFolderConfigText[folder](
                                    gettext(
                                        "The path does not exist and cannot be created."
                                    )
                                );
                            } else if (!response.typeok) {
                                self.testFolderConfigText[folder](
                                    gettext("The path is not a folder.")
                                );
                            } else if (!response.access) {
                                self.testFolderConfigText[folder](
                                    gettext("The path is not writable.")
                                );
                            }
                        } else {
                            self.testFolderConfigText[folder](
                                gettext("The path is valid")
                            );
                        }
                        self.testFolderConfigOk[folder](response.result);
                        self.testFolderConfigBroken[folder](!response.result);
                    })
                    .always(function () {
                        self.testFolderConfigBusy(false);
                    });
            });
        };

        // settings search

        self.settingsSearchQuery = ko.observable("");
        self.settingsSearchResults = ko.observableArray([]);
        self.settingsSearchSelectedIndex = ko.observable(-1);
        self.settingsSearchMoreCount = ko.observable(0);
        self.settingsSearchPending = ko.observable(false);

        var settingsSearchTimer = undefined;
        var settingsSearchHighlightTimer = undefined;
        self._settingsSearchSwallowEscape = false;

        var SETTINGS_SEARCH_TEXT_LIMIT = 100;
        var SETTINGS_SEARCH_ELLIPSIS = "...";
        var SETTINGS_SEARCH_BLOCK_TAGS = {
            ADDRESS: true,
            ARTICLE: true,
            ASIDE: true,
            BLOCKQUOTE: true,
            DD: true,
            DIV: true,
            DL: true,
            DT: true,
            FIELDSET: true,
            FIGCAPTION: true,
            FIGURE: true,
            FOOTER: true,
            FORM: true,
            H1: true,
            H2: true,
            H3: true,
            H4: true,
            H5: true,
            H6: true,
            HEADER: true,
            LI: true,
            MAIN: true,
            NAV: true,
            OL: true,
            P: true,
            PRE: true,
            SECTION: true,
            TABLE: true,
            TBODY: true,
            TD: true,
            TFOOT: true,
            TH: true,
            THEAD: true,
            TR: true,
            UL: true
        };
        var SETTINGS_SEARCH_SKIP_TAGS = {
            BUTTON: true,
            IMG: true,
            INPUT: true,
            OPTION: true,
            SCRIPT: true,
            SELECT: true,
            STYLE: true,
            SVG: true,
            TEXTAREA: true
        };
        var SETTINGS_SEARCH_FORMAT_TAGS = {
            A: true,
            B: true,
            BIG: true,
            CODE: true,
            EM: true,
            I: true,
            KBD: true,
            MARK: true,
            PRE: true,
            S: true,
            SAMP: true,
            SMALL: true,
            STRONG: true,
            SUB: true,
            SUP: true,
            TT: true,
            U: true
        };

        self.settingsSearchActive = ko.pureComputed(function () {
            return self.settingsSearchQuery().trim().length > 0;
        });

        self.settingsSearchEmpty = ko.pureComputed(function () {
            return (
                self.settingsSearchActive() &&
                !self.settingsSearchPending() &&
                self.settingsSearchResults().length === 0
            );
        });

        self.settingsSearchActiveDescendant = ko.pureComputed(function () {
            var results = self.settingsSearchResults();
            var index = self.settingsSearchSelectedIndex();
            if (!self.settingsSearchActive() || index < 0 || index >= results.length) {
                return undefined;
            }
            return results[index].id;
        });

        self.settingsSearchMoreText = ko.pureComputed(function () {
            var count = self.settingsSearchMoreCount();
            if (!count) return "";
            return _.sprintf(gettext("%(count)s more matches — keep typing"), {
                count: count
            });
        });

        self.settingsSearchNormalize = function (value) {
            var text = value === undefined || value === null ? "" : String(value);
            if (text.normalize) {
                text = text.normalize("NFD");
            }
            return text
                .replace(/[\u0300-\u036f]/g, "")
                .toLowerCase()
                .replace(/\s+/g, " ")
                .trim();
        };

        self.settingsSearchTokenize = function (query) {
            var normalized = self.settingsSearchNormalize(query);
            if (!normalized) return [];
            return normalized.split(" ");
        };

        self.settingsSearchTruncate = function (value, limit, truncated) {
            var text = String(value === undefined || value === null ? "" : value)
                .replace(/\s+/g, " ")
                .trim();
            limit = limit || SETTINGS_SEARCH_TEXT_LIMIT;

            if (text.length > limit) truncated = true;
            if (truncated) {
                var max = Math.max(0, limit - SETTINGS_SEARCH_ELLIPSIS.length);
                if (text.length > max) {
                    text = text.slice(0, max).replace(/\s+$/, "");
                }
                if (limit >= SETTINGS_SEARCH_ELLIPSIS.length) {
                    text += SETTINGS_SEARCH_ELLIPSIS;
                }
            }
            return text;
        };

        self.settingsSearchReadText = function (element, options) {
            options = options || {};
            var root = element && element.jquery ? element[0] : element;
            if (!root) return {text: "", truncated: false};

            var skipHelp = options.skipHelp === true;
            var stopAtFormat = options.stopAtFormat === true;
            var parts = [];
            var baseline = null;
            var started = false;
            var stopped = false;
            var truncated = false;

            var styleSignature = function (el) {
                if (!el || el.nodeType !== 1 || !window.getComputedStyle) return "";
                var style = window.getComputedStyle(el);
                return [
                    style.fontFamily,
                    style.fontSize,
                    style.fontWeight,
                    style.fontStyle,
                    style.fontVariant,
                    style.textTransform,
                    style.letterSpacing,
                    style.textDecorationLine || style.textDecoration || ""
                ].join("|");
            };

            var isHidden = function (el) {
                if (!el || el.nodeType !== 1) return false;
                if (el.hidden) return true;
                if (el.className && /(^|\s)hide(\s|$)/.test(el.className)) return true;
                if (
                    el.style &&
                    (el.style.display === "none" || el.style.visibility === "hidden")
                ) {
                    return true;
                }
                if (window.getComputedStyle) {
                    var style = window.getComputedStyle(el);
                    if (style.display === "none" || style.visibility === "hidden") {
                        return true;
                    }
                }
                return false;
            };

            var hasText = function (el) {
                return !!(el && el.textContent && /\S/.test(el.textContent));
            };

            var isFormattedElement = function (el) {
                if (SETTINGS_SEARCH_FORMAT_TAGS[el.tagName]) return true;
                var className = el.className || "";
                return /(^|\s)(label|badge)(\s|$)/.test(className);
            };

            var append = function (text) {
                if (!text) return;
                if (!parts.length) {
                    text = text.replace(/^\s+/, "");
                    if (!text) return;
                }
                var previous = parts.length ? parts[parts.length - 1] : "";
                if (/\s$/.test(previous)) {
                    text = text.replace(/^\s+/, "");
                }
                if (!text) return;
                parts.push(text);
                started = true;
            };

            var walk = function (node, parentElement) {
                if (stopped) return;

                if (node.nodeType === 3) {
                    if (stopAtFormat && started && baseline !== null && parentElement) {
                        if (styleSignature(parentElement) !== baseline) {
                            truncated = true;
                            stopped = true;
                            return;
                        }
                    }
                    if (baseline === null && parentElement) {
                        baseline = styleSignature(parentElement);
                    }

                    var text = String(node.nodeValue || "").replace(/\r\n?/g, "\n");
                    if (!started) text = text.replace(/^\s+/, "");
                    if (!text) return;

                    var stopAfter = false;
                    if (stopAtFormat) {
                        var newlineIndex = text.indexOf("\n");
                        if (newlineIndex !== -1) {
                            var afterNewline = text.slice(newlineIndex + 1);
                            text = text.slice(0, newlineIndex);
                            if (/\S/.test(afterNewline)) {
                                truncated = true;
                                stopAfter = true;
                            }
                        }
                    }
                    append(text.replace(/\s+/g, " "));
                    if (stopAfter) stopped = true;
                    return;
                }

                if (node.nodeType !== 1) return;
                var el = node;

                if (el !== root) {
                    if (isHidden(el)) return;
                    if (SETTINGS_SEARCH_SKIP_TAGS[el.tagName]) return;
                    if (skipHelp && $(el).is(".help-block, .help-inline")) return;
                    if (!hasText(el)) return;

                    if (stopAtFormat && started) {
                        if (
                            el.tagName === "BR" ||
                            SETTINGS_SEARCH_BLOCK_TAGS[el.tagName] ||
                            isFormattedElement(el) ||
                            (baseline !== null && styleSignature(el) !== baseline)
                        ) {
                            truncated = true;
                            stopped = true;
                            return;
                        }
                    }
                }

                if (el.tagName === "BR") {
                    if (started && stopAtFormat) {
                        truncated = true;
                        stopped = true;
                    }
                    return;
                }

                for (var i = 0; i < el.childNodes.length && !stopped; i++) {
                    walk(el.childNodes[i], el);
                }
            };

            walk(root, root);
            return {
                text: parts.join("").replace(/\s+/g, " ").trim(),
                truncated: truncated
            };
        };

        self.settingsSearchDescribeElement = function (element, skipHelp) {
            var full = self.settingsSearchReadText(element, {
                skipHelp: skipHelp,
                stopAtFormat: false
            });
            var display = self.settingsSearchReadText(element, {
                skipHelp: skipHelp,
                stopAtFormat: true
            });
            return {
                text: full.text,
                display: self.settingsSearchTruncate(
                    display.text,
                    SETTINGS_SEARCH_TEXT_LIMIT,
                    display.truncated
                )
            };
        };

        self.settingsSearchDescribeHelp = function ($element) {
            var fullParts = [];
            var displayParts = [];
            var truncated = false;
            var stopped = false;

            $element.find(".help-block").each(function () {
                var full = self.settingsSearchReadText(this, {
                    skipHelp: false,
                    stopAtFormat: false
                });
                if (full.text) fullParts.push(full.text);

                if (!stopped) {
                    var display = self.settingsSearchReadText(this, {
                        skipHelp: false,
                        stopAtFormat: true
                    });
                    if (display.text) displayParts.push(display.text);
                    if (display.truncated) {
                        truncated = true;
                        stopped = true;
                    }
                }
            });

            return {
                text: fullParts.join(" "),
                display: displayParts.join(" "),
                truncated: truncated
            };
        };

        self.settingsSearchHelpSnippet = function (help, tokens, truncated) {
            var text = String(help || "")
                .replace(/\s+/g, " ")
                .trim();
            var limit = SETTINGS_SEARCH_TEXT_LIMIT;
            var ellipsis = SETTINGS_SEARCH_ELLIPSIS;
            var max = Math.max(0, limit - ellipsis.length);

            if (truncated) {
                if (text.length > max) {
                    text = text.slice(0, max).replace(/\s+$/, "");
                }
                return text ? text + ellipsis : "";
            }
            if (text.length <= limit) return text;

            var normalized = self.settingsSearchNormalize(text);
            var index = -1;
            _.each(tokens || [], function (token) {
                var found = normalized.indexOf(token);
                if (found !== -1 && (index === -1 || found < index)) {
                    index = found;
                }
            });

            var windowSize = Math.max(1, limit - ellipsis.length * 2);
            var start = index > 40 ? index - 40 : 0;
            if (start + windowSize > text.length) {
                start = Math.max(0, text.length - windowSize);
            }
            var snippet = text.substring(start, start + windowSize);
            if (start > 0) snippet = ellipsis + snippet;
            if (start + windowSize < text.length) snippet += ellipsis;
            return snippet;
        };

        self.settingsSearchTabLabels = function () {
            var labels = {};
            if (!self.settingsDialog || !self.settingsDialog.length) return labels;

            self.settingsDialog.find('a[data-toggle="tab"]').each(function () {
                var href = $(this).attr("href");
                if (!href || href.charAt(0) !== "#") return;
                var target = href.substring(1);
                if (labels[target] !== undefined) return;
                labels[target] = $.trim($(this).text());
            });

            return labels;
        };

        self.settingsSearchBreadcrumb = function (element, labelsByTarget) {
            labelsByTarget = labelsByTarget || self.settingsSearchTabLabels();

            var labels = [];
            $(element)
                .parents(".tab-pane")
                .toArray()
                .reverse()
                .forEach(function (pane) {
                    var label = labelsByTarget[pane.id];
                    if (label && !_.includes(labels, label)) {
                        labels.push(label);
                    }
                });
            return labels.join(" › ");
        };

        self.settingsSearchCollect = function (root) {
            var $root = root
                ? $(root)
                : $("#settings_dialog_content", self.settingsDialog);
            if (!$root.length) return [];

            var labelsByTarget = self.settingsSearchTabLabels();
            var entries = [];
            var seen = [];
            var emptyDescription = {text: "", display: "", truncated: false};

            $root.find(".control-group, h3, h4, h5, legend, label").each(function () {
                if (_.includes(seen, this)) return;

                // Editors and other dialogs are rendered inside a settings pane
                // but are not settings; only the settings dialog itself counts.
                var modal = $(this).closest(".modal");
                if (modal.length && !modal.is("#settings_dialog")) return;

                var $element = $(this);
                var $titleSource = $();
                var described = {text: "", display: ""};
                var describedHelp = emptyDescription;

                if ($element.is(".control-group")) {
                    $titleSource = $element.find(".control-label").first();
                    if (!$titleSource.length) {
                        $titleSource = $element.find("label").first();
                    }
                    if (!$titleSource.length) {
                        $titleSource = $element.find("legend, h3, h4, h5").first();
                    }
                    described = self.settingsSearchDescribeElement($titleSource, true);
                    describedHelp = self.settingsSearchDescribeHelp($element);
                } else if ($element.is("label")) {
                    // only labels that are not already part of a control group
                    // and not part of a table row or list item
                    if ($element.parents(".control-group").length) return;
                    if ($element.closest("table, li").length) return;
                    described = self.settingsSearchDescribeElement($element, true);
                    describedHelp = self.settingsSearchDescribeHelp($element);
                } else {
                    if ($element.parents(".control-group").length) return;
                    described = self.settingsSearchDescribeElement($element, true);
                    describedHelp = self.settingsSearchDescribeHelp($element);
                }

                if (!described.text && !describedHelp.text) return;

                seen.push(this);
                entries.push({
                    target: this,
                    title: described.text,
                    titleDisplay: described.display,
                    help: describedHelp.text,
                    helpDisplay: describedHelp.display,
                    helpTruncated: describedHelp.truncated,
                    breadcrumb: self.settingsSearchBreadcrumb(this, labelsByTarget)
                });
            });

            return entries;
        };

        self.settingsSearchRank = function (entries, query, limit) {
            limit = limit || 50;

            var tokens = self.settingsSearchTokenize(query);
            if (!entries || !entries.length || !tokens.length) {
                return {matches: [], moreCount: 0};
            }

            var ranked = [];
            _.each(entries, function (entry, order) {
                var title = self.settingsSearchNormalize(entry.title);
                var breadcrumb = self.settingsSearchNormalize(entry.breadcrumb);
                var help = self.settingsSearchNormalize(entry.help);
                var titleAndBreadcrumb = title + " " + breadcrumb;
                var haystack = titleAndBreadcrumb + " " + help;

                var matches = _.every(tokens, function (token) {
                    return haystack.indexOf(token) !== -1;
                });
                if (!matches) return;

                var inTitle = _.every(tokens, function (token) {
                    return title.indexOf(token) !== -1;
                });
                var inTitleAndBreadcrumb = _.every(tokens, function (token) {
                    return titleAndBreadcrumb.indexOf(token) !== -1;
                });

                var rank;
                if (inTitle && title.indexOf(tokens[0]) === 0) {
                    rank = 0;
                } else if (inTitle) {
                    rank = 1;
                } else if (inTitleAndBreadcrumb) {
                    rank = 2;
                } else {
                    rank = 3;
                }

                ranked.push({entry: entry, rank: rank, order: order});
            });

            ranked.sort(function (a, b) {
                return a.rank - b.rank || a.order - b.order;
            });

            var total = ranked.length;
            var matches = _.map(ranked.slice(0, limit), function (item, index) {
                var entry = item.entry;
                var title =
                    entry.titleDisplay !== undefined
                        ? entry.titleDisplay
                        : self.settingsSearchTruncate(
                              entry.title,
                              SETTINGS_SEARCH_TEXT_LIMIT,
                              false
                          );
                var help =
                    entry.helpDisplay !== undefined ? entry.helpDisplay : entry.help;
                return {
                    id: "settings_dialog_search_result_" + index,
                    title: title,
                    breadcrumb: self.settingsSearchTruncate(
                        entry.breadcrumb,
                        SETTINGS_SEARCH_TEXT_LIMIT,
                        false
                    ),
                    helpSnippet:
                        item.rank === 3
                            ? self.settingsSearchHelpSnippet(
                                  help,
                                  tokens,
                                  entry.helpTruncated === true
                              )
                            : "",
                    showHelp: item.rank === 3,
                    target: entry.target,
                    rank: item.rank
                };
            });

            return {matches: matches, moreCount: Math.max(0, total - limit)};
        };

        self.settingsSearchIsVisible = function (element) {
            if (!element || element.nodeType !== 1) return false;
            if (!$.contains(document.documentElement, element)) return false;

            var node = element;
            while (node && node.nodeType === 1) {
                if (window.getComputedStyle) {
                    var style = window.getComputedStyle(node);
                    if (style.display === "none" || style.visibility === "hidden") {
                        return false;
                    }
                }
                node = node.parentElement;
            }
            return true;
        };

        self.settingsSearchFindVisibleTarget = function (element, container) {
            if (!element) return null;
            container =
                container || $("#settings_dialog_content", self.settingsDialog)[0];

            var node = element;
            while (node && node.nodeType === 1) {
                if (self.settingsSearchIsVisible(node)) return node;
                if (container && node === container) break;
                node = node.parentElement;
            }
            return null;
        };

        self.settingsSearchAdaptLayout = function () {
            var $tabs = $("#settingsTabs", self.settingsDialog);
            var $search = $("#settings_dialog_search", self.settingsDialog);
            var $results = $(".settings-search-results-wrapper", self.settingsDialog);
            var $content = $("#settings_dialog_content", self.settingsDialog);
            if (!$tabs.length || !$search.length || !$results.length) return;
            if (!$content.length) return;

            var $detached = $(".settings-search-detached", self.settingsDialog);

            if ($tabs.is(":visible")) {
                // default layout: keep the search in the menu column
                if ($detached.length) {
                    $search.insertBefore($tabs);
                    $results.insertBefore($tabs);
                    $detached.remove();
                }
                return;
            }

            // A UI plugin replaced the menu column (UI Customizer at its default
            // responsiveMode): keep the search visible in the replacement toolbar.
            var $toolbar = $(
                "#UICsettingsMenuNav .navbar-inner .container",
                self.settingsDialog
            );
            if (!$toolbar.length) return;

            if (!$detached.length) {
                $detached = $('<div class="settings-search-detached pull-right"></div>');
                $toolbar.append($detached);
            }
            if (!$search.parent().is($detached)) {
                $detached.append($search);
            }
            if (!$results.parent().is($detached)) {
                $detached.append($results);
            }
        };

        self.settingsSearchScrollParent = function (element) {
            var node = element.parentElement;
            while (node) {
                var style = window.getComputedStyle(node);
                if (
                    /(auto|scroll)/.test(style.overflowY) &&
                    node.scrollHeight > node.clientHeight
                ) {
                    return node;
                }
                node = node.parentElement;
            }
            return undefined;
        };

        self.settingsSearchTabLink = function (pane) {
            if (!pane || !pane.id || !self.settingsDialog) return $();
            return self.settingsDialog
                .find('a[data-toggle="tab"]')
                .filter(function () {
                    return $(this).attr("href") === "#" + pane.id;
                })
                .first();
        };

        self.settingsSearchHighlight = function (element) {
            if (settingsSearchHighlightTimer) {
                clearTimeout(settingsSearchHighlightTimer);
                settingsSearchHighlightTimer = undefined;
            }
            $(".settings-search-hit", self.settingsDialog).removeClass(
                "settings-search-hit"
            );
            $(element).addClass("settings-search-hit");
            settingsSearchHighlightTimer = setTimeout(function () {
                $(element).removeClass("settings-search-hit");
                settingsSearchHighlightTimer = undefined;
            }, 2000);
        };

        self.settingsSearchJump = function (result) {
            if (!result || !result.target) return false;
            if (!self.settingsDialog || !self.settingsDialog.length) return false;
            if (!$.contains(self.settingsDialog[0], result.target)) return false;

            // outermost pane first: showing a top-level tab resets nested tabs
            var panes = $(result.target).parents(".tab-pane").toArray().reverse();
            _.each(panes, function (pane) {
                var link = self.settingsSearchTabLink(pane);
                if (link.length) {
                    link.tab("show");
                }
            });

            var visibleTarget = self.settingsSearchFindVisibleTarget(result.target);
            if (!visibleTarget) return false;

            var scroller = self.settingsSearchScrollParent(visibleTarget);
            if (scroller) {
                var targetRect = visibleTarget.getBoundingClientRect();
                var scrollerRect = scroller.getBoundingClientRect();
                scroller.scrollTop = Math.max(
                    0,
                    scroller.scrollTop + targetRect.top - scrollerRect.top - 24
                );
            }

            self.settingsSearchHighlight(visibleTarget);
            return false;
        };

        self.settingsSearchMoveSelection = function (delta) {
            var results = self.settingsSearchResults();
            if (!results.length) return;

            var index = self.settingsSearchSelectedIndex();
            if (index < 0) {
                index = delta > 0 ? -1 : 0;
            }
            index = (index + delta + results.length) % results.length;
            self.settingsSearchSelectedIndex(index);

            var element = document.getElementById(results[index].id);
            if (element && element.scrollIntoView) {
                element.scrollIntoView({block: "nearest"});
            }
        };

        self.settingsSearchKeydown = function (data, event) {
            var key = event.key;
            var which = event.which;

            if (key === "ArrowDown" || which === 40) {
                event.preventDefault();
                event.stopPropagation();
                self.settingsSearchMoveSelection(1);
                return false;
            }
            if (key === "ArrowUp" || which === 38) {
                event.preventDefault();
                event.stopPropagation();
                self.settingsSearchMoveSelection(-1);
                return false;
            }
            if (key === "Enter" || which === 13) {
                if (self.settingsSearchActive()) {
                    event.preventDefault();
                    event.stopPropagation();

                    var results = self.settingsSearchResults();
                    if (!results.length) return false;

                    var index = self.settingsSearchSelectedIndex();
                    if (index < 0 || index >= results.length) index = 0;
                    return self.settingsSearchJump(results[index]);
                }
            }
            if (key === "Escape" || key === "Esc" || which === 27) {
                if (self.settingsSearchQuery()) {
                    event.preventDefault();
                    event.stopPropagation();
                    self.clearSettingsSearch();
                    self._settingsSearchSwallowEscape = true;
                    return false;
                }
            }
            return true;
        };

        self.settingsSearchKeyup = function (data, event) {
            if (!self._settingsSearchSwallowEscape) return true;
            self._settingsSearchSwallowEscape = false;
            if (event.key === "Escape" || event.key === "Esc" || event.which === 27) {
                event.preventDefault();
                event.stopPropagation();
                return false;
            }
            return true;
        };

        self.focusSettingsSearch = function () {
            var input = $("#settings_dialog_search_input", self.settingsDialog);
            if (!input.length) return;
            input.trigger("focus");
            if (input[0].select) {
                input[0].select();
            }
        };

        self.settingsSearchBack = function () {
            self.clearSettingsSearch();
            self.focusSettingsSearch();
            return false;
        };

        self.clearSettingsSearch = function () {
            if (settingsSearchTimer) {
                clearTimeout(settingsSearchTimer);
                settingsSearchTimer = undefined;
            }
            if (settingsSearchHighlightTimer) {
                clearTimeout(settingsSearchHighlightTimer);
                settingsSearchHighlightTimer = undefined;
            }
            $(".settings-search-hit", self.settingsDialog).removeClass(
                "settings-search-hit"
            );

            self.settingsSearchQuery("");
            self.settingsSearchResults([]);
            self.settingsSearchMoreCount(0);
            self.settingsSearchSelectedIndex(-1);
            self.settingsSearchPending(false);
        };

        self._runSettingsSearch = function () {
            var root = $("#settings_dialog_content", self.settingsDialog);
            if (!root.length) {
                self.settingsSearchResults([]);
                self.settingsSearchMoreCount(0);
                self.settingsSearchSelectedIndex(-1);
                self.settingsSearchPending(false);
                return;
            }

            var entries = self.settingsSearchCollect(root);
            var ranked = self.settingsSearchRank(entries, self.settingsSearchQuery());

            self.settingsSearchResults(ranked.matches);
            self.settingsSearchMoreCount(ranked.moreCount);
            self.settingsSearchSelectedIndex(ranked.matches.length ? 0 : -1);
            self.settingsSearchPending(false);
        };

        self.settingsSearchQuery.subscribe(function (query) {
            if (settingsSearchTimer) {
                clearTimeout(settingsSearchTimer);
                settingsSearchTimer = undefined;
            }

            if (!query || !query.trim()) {
                self.settingsSearchResults([]);
                self.settingsSearchMoreCount(0);
                self.settingsSearchSelectedIndex(-1);
                self.settingsSearchPending(false);
                return;
            }

            self.settingsSearchPending(true);
            settingsSearchTimer = setTimeout(function () {
                settingsSearchTimer = undefined;
                self._runSettingsSearch();
            }, 120);
        });

        self.onSettingsHidden = function () {
            self.webcam_ffmpegPathReset();
            self.server_onlineCheckReset();
            self.server_onlineCheckResolutionReset();
            self.testFolderConfigReset();
            self.clearSettingsSearch();
        };

        self.isDialogActive = function () {
            return self.settingsDialog.is(":visible");
        };

        self.onStartup = function () {
            self.settingsDialog = $("#settings_dialog");
            self.settingsUpdatedDialog = $("#settings_dialog_update_detected");
            self.translationManagerDialog = $(
                "#settings_appearance_managelanguagesdialog"
            );
            self.translationUploadElement = $(
                "#settings_appearance_managelanguagesdialog_upload"
            );
            self.translationUploadButton = $(
                "#settings_appearance_managelanguagesdialog_upload_start"
            );

            self.translationUploadElement.fileupload({
                dataType: "json",
                maxNumberOfFiles: 1,
                autoUpload: false,
                add: function (e, data) {
                    if (data.files.length == 0) {
                        return false;
                    }

                    self.translationUploadFilename(data.files[0].name);

                    self.translationUploadButton.unbind("click");
                    self.translationUploadButton.bind("click", function () {
                        data.submit();
                        return false;
                    });
                },
                done: function (e, data) {
                    self.translationUploadButton.unbind("click");
                    self.translationUploadFilename(undefined);
                    self.fromTranslationResponse(data.result);
                },
                fail: function (e, data) {
                    self.translationUploadButton.unbind("click");
                    self.translationUploadFilename(undefined);
                }
            });

            self.requestReauthReqData();
        };

        self.onAllBound = function (allViewModels) {
            self.allViewModels = allViewModels;

            self.settingsDialog.on("show", function (event) {
                OctoPrint.coreui.settingsOpen = true;
                if (event.target.id == "settings_dialog") {
                    self.requestTranslationData();
                    callViewModels(allViewModels, "onSettingsShown");
                }
            });
            self.settingsDialog.on("shown", function (event) {
                if (event.target.id == "settings_dialog") {
                    self.settingsSearchAdaptLayout();
                }
            });
            self.settingsDialog.on("hidden", function (event) {
                OctoPrint.coreui.settingsOpen = false;
                if (event.target.id == "settings_dialog") {
                    callViewModels(allViewModels, "onSettingsHidden");
                }
            });
            self.settingsDialog.on("beforeSave", function () {
                callViewModels(allViewModels, "onSettingsBeforeSave");
            });

            $(".reload_all", self.settingsUpdatedDialog).click(function (e) {
                e.preventDefault();
                self.settingsUpdatedDialog.modal("hide");
                self.requestData();
                return false;
            });
            $(".reload_nonconflicts", self.settingsUpdatedDialog).click(function (e) {
                e.preventDefault();
                self.settingsUpdatedDialog.modal("hide");
                self.requestData(true);
                return false;
            });

            // reset scroll position on tab change
            $('ul.nav-list a[data-toggle="tab"]', self.settingsDialog).on(
                "show",
                function () {
                    self._resetScrollPosition();
                }
            );

            // Ctrl/Cmd+F focuses the settings search while the dialog is open
            $(document)
                .off("keydown.settingsSearch")
                .on("keydown.settingsSearch", function (event) {
                    var key = event.key || String.fromCharCode(event.which);
                    if (!event.ctrlKey && !event.metaKey) return;
                    if (String(key).toLowerCase() !== "f") return;
                    if (!self.isDialogActive()) return;

                    event.preventDefault();
                    self.focusSettingsSearch();
                });
        };

        self.show = function (tab) {
            // select first or specified tab
            self.selectTab(tab);

            // reset scroll position
            self._resetScrollPosition();

            // show settings, ensure centered position
            self.settingsDialog
                .modal({
                    minHeight: function () {
                        return Math.max($.fn.modal.defaults.maxHeight() - 80, 250);
                    }
                })
                .css({
                    "margin-left": function () {
                        return -($(this).width() / 2);
                    }
                });

            return false;
        };

        self.hide = function () {
            self.settingsDialog.modal("hide");
        };

        self.showTranslationManager = function () {
            self.translationManagerDialog.modal();
            return false;
        };

        self.requestData = function (local) {
            // if a request is already active, create a new deferred and return
            // its promise, it will be resolved in the response handler of the
            // current request
            if (self.receiving()) {
                var deferred = $.Deferred();
                self.outstanding.push(deferred);
                return deferred.promise();
            }

            // perform the request
            self.receiving(true);
            return OctoPrint.settings
                .get()
                .always(function () {
                    self.receiving(false);
                })
                .done(function (response) {
                    self.fromResponse(response, local);

                    // resolve all promises
                    var args = arguments;
                    _.each(self.outstanding, function (deferred) {
                        deferred.resolve(args);
                    });
                    self.outstanding = [];
                })
                .fail(function () {
                    // reject all promises
                    var args = arguments;
                    _.each(self.outstanding, function (deferred) {
                        deferred.reject(args);
                    });
                    self.outstanding = [];
                });
        };

        self.requestTranslationData = function () {
            return OctoPrint.languages.list().done(self.fromTranslationResponse);
        };

        self.fromTranslationResponse = function (response) {
            var translationsByLocale = {};
            _.each(response.language_packs, function (item, key) {
                _.each(item.languages, function (pack) {
                    var locale = pack.locale;
                    if (!_.has(translationsByLocale, locale)) {
                        translationsByLocale[locale] = {
                            locale: locale,
                            display: pack.locale_display,
                            english: pack.locale_english,
                            packs: []
                        };
                    }

                    translationsByLocale[locale]["packs"].push({
                        identifier: key,
                        display: item.display,
                        pack: pack
                    });
                });
            });

            var translations = [];
            _.each(translationsByLocale, function (item) {
                item["packs"].sort(function (a, b) {
                    if (a.identifier == "_core") return -1;
                    if (b.identifier == "_core") return 1;

                    if (a.display < b.display) return -1;
                    if (a.display > b.display) return 1;
                    return 0;
                });
                translations.push(item);
            });

            self.translations.updateItems(translations);
        };

        self.languagePackDisplay = function (item) {
            return (
                item.display +
                (item.english != undefined ? " (" + item.english + ")" : "")
            );
        };

        self.languagePacksAvailable = ko.pureComputed(function () {
            return self.translations.allSize() > 0;
        });

        self.deleteLanguagePack = function (locale, pack) {
            OctoPrint.languages.delete(locale, pack).done(self.fromTranslationResponse);
        };

        self.requestReauthReqData = () => {
            return OctoPrint.settings
                .getReauthRequirements()
                .done(self.fromReauthReqsResponse);
        };

        self.fromReauthReqsResponse = (response) => {
            self.reauthReqs = response.requirements;
        };

        /**
         * Fetches the settings as currently stored in this client instance.
         */
        self.getLocalData = function () {
            var data = {};
            if (self.settings != undefined) {
                data = ko.mapping.toJS(self.settings);
            }

            // some special read functions for various observables
            var specialMappings = {
                feature: {
                    autoUppercaseBlocklist: function () {
                        return splitTextToArray(
                            self.feature_autoUppercaseBlocklist(),
                            ",",
                            true
                        );
                    }
                },
                scripts: {
                    gcode: function () {
                        // we have a special handler function for the gcode scripts since the
                        // server will always send us those that have been set already, so we
                        // can't depend on all keys that we support to be present in the
                        // original request we iterate through in mapFromObservables to
                        // generate our response - hence we use our observables instead
                        //
                        // Note: If we ever introduce sub categories in the gcode scripts
                        // here (more _ after the prefix), we'll need to adjust this code
                        // to be able to cope with that, right now it only strips the prefix
                        // and uses the rest as key in the result, no recursive translation
                        // is done!
                        var result = {};
                        var prefix = "scripts_gcode_";
                        var observables = _.filter(_.keys(self), function (key) {
                            return _.startsWith(key, prefix);
                        });
                        _.each(observables, function (observable) {
                            var script = observable.substring(prefix.length);
                            result[script] = self[observable]();
                        });
                        return result;
                    }
                },
                terminalFilters: function () {
                    return _.map(self.terminalFilters(), function (filter) {
                        return {name: filter.name(), regex: filter.regex()};
                    });
                },
                temperature: {
                    profiles: function () {
                        var result = [];
                        _.each(self.temperature_profiles(), function (profile) {
                            const sanitize = (val) => {
                                if (!val) return 0;

                                if (!_.isNumber(val)) {
                                    try {
                                        // try parsing it
                                        val = parseInt(val);
                                    } catch (exc) {
                                        // failure to parse -> 0
                                        return 0;
                                    }
                                }

                                return Math.floor(val);
                            };

                            result.push({
                                name: profile.name,
                                extruder: sanitize(profile.extruder),
                                bed: sanitize(profile.bed),
                                chamber: sanitize(profile.chamber)
                            });
                        });
                        return result;
                    }
                }
            };

            var mapFromObservables = function (data, mapping, keyPrefix) {
                var flag = false;
                var result = {};

                // process all key-value-pairs here
                _.forOwn(data, function (value, key) {
                    var observable = key;
                    if (keyPrefix !== undefined) {
                        observable = keyPrefix + "_" + observable;
                    }

                    if (self.observableCopies.hasOwnProperty(observable)) {
                        // only a copy, skip
                        return;
                    }

                    if (self.webcamCompat.hasOwnProperty(observable)) {
                        // webcam compat layer, skip
                        return;
                    }

                    if (mapping && mapping[key] && _.isFunction(mapping[key])) {
                        result[key] = mapping[key]();
                        flag = true;
                    } else if (_.isPlainObject(value)) {
                        // value is another object, we'll dive deeper
                        var subresult = mapFromObservables(
                            value,
                            mapping && mapping[key] ? mapping[key] : undefined,
                            observable
                        );
                        if (subresult !== undefined) {
                            // we only set something on our result if we got something back
                            result[key] = subresult;
                            flag = true;
                        }
                    } else if (self.hasOwnProperty(observable)) {
                        result[key] = self[observable]();
                        flag = true;
                    }
                });

                // if we set something on our result (flag is true), we return result, else we return undefined
                return flag ? result : undefined;
            };

            // map local observables based on our existing data
            var dataFromObservables = mapFromObservables(data, specialMappings);

            data = deepMerge(data, dataFromObservables);
            if (data.scripts) {
                // Validation results are derived from the stored scripts and must
                // not be sent back with a save.
                delete data.scripts.validation;
                data.scripts.failOnBrokenBeforePrintStarted =
                    self.scripts_failOnBrokenBeforePrintStarted();
            }
            return data;
        };

        self.fromResponse = function (response, local) {
            // server side changes to set
            var serverChangedData;

            // client side changes to keep
            var clientChangedData;

            if (local) {
                // local is true, so we'll keep all local changes and only update what's been updated server side
                serverChangedData = getOnlyChangedData(
                    response,
                    self.lastReceivedSettings
                );
                clientChangedData = getOnlyChangedData(
                    self.getLocalData(),
                    self.lastReceivedSettings
                );
            } else {
                // local is false or unset, so we'll forcefully update with the settings from the server
                serverChangedData = response;
                clientChangedData = undefined;
            }

            // last received settings reset to response
            self.lastReceivedSettings = response;

            if (self.settings === undefined) {
                self.settings = ko.mapping.fromJS(serverChangedData);
            } else {
                ko.mapping.fromJS(serverChangedData, self.settings);
            }

            if (response.scripts) {
                self.scripts_failOnBrokenBeforePrintStarted(
                    !!response.scripts.failOnBrokenBeforePrintStarted
                );
                self.scriptValidation(response.scripts.validation || {});
            }

            // some special apply functions for various observables
            var specialMappings = {
                appearance: {
                    defaultLanguage: function (value) {
                        self.appearance_defaultLanguage("_default");
                        if (_.includes(self.locale_languages, value)) {
                            self.appearance_defaultLanguage(value);
                        }
                    }
                },
                feature: {
                    autoUppercaseBlocklist: function (value) {
                        self.feature_autoUppercaseBlocklist(value.join(", "));
                    }
                },
                terminalFilters: function (value) {
                    self.terminalFilters(_.map(value, self._wrapTerminalFilter));
                },
                temperature: {
                    profiles: function (value) {
                        self.temperature_profiles($.extend(true, [], value));
                    }
                }
            };

            // set up webcam compat layer if not yet done
            //
            // TODO remove in 2.2.0
            _.each(self.webcamCompat, (mapped, key) => {
                if (self.settings.hasOwnProperty(key)) return;
                if (!self.settings.webcam || !self.settings.webcam.hasOwnProperty(mapped))
                    return;

                // The accessor has to survive settings refreshes: replacing it
                // would drop every existing subscription.
                if (self.hasOwnProperty(key)) return;

                const message =
                    "Please use the webcam system introduced with 1.9.0, the " +
                    key +
                    " config setting is deprecated and will be removed in 2.2.0.";

                // This is read on every render of the webcam views. Logging a
                // fresh stack trace per access floods the console and, with the
                // developer tools open, freezes the UI, so warn once per key.
                const warnOnce = () => {
                    if (self._webcamCompatWarned[key]) return;
                    self._webcamCompatWarned[key] = true;
                    log.warn(message);
                };

                self[key] = ko.pureComputed({
                    read: () => {
                        warnOnce();
                        return self.settings.webcam[mapped]();
                    },
                    write: (value) => {
                        warnOnce();
                        self.settings.webcam[mapped](value);
                    },
                    owner: self
                });
            });

            var mapToObservables = function (data, mapping, local, keyPrefix) {
                if (!_.isPlainObject(data)) {
                    return;
                }

                // process all key-value-pairs here
                _.forOwn(data, function (value, key) {
                    var observable = key;
                    if (keyPrefix != undefined) {
                        observable = keyPrefix + "_" + observable;
                    }

                    if (self.observableCopies.hasOwnProperty(observable)) {
                        // only a copy, skip
                        return;
                    }

                    if (self.webcamCompat.hasOwnProperty(observable)) {
                        // webcam compat layer, skip
                        return;
                    }

                    var haveLocalVersion = local && local.hasOwnProperty(key);

                    if (
                        mapping &&
                        mapping[key] &&
                        _.isFunction(mapping[key]) &&
                        !haveLocalVersion
                    ) {
                        // if we have a custom apply function for this, we'll use it
                        mapping[key](value);
                    } else if (_.isPlainObject(value)) {
                        // value is another object, we'll dive deeper
                        mapToObservables(
                            value,
                            mapping && mapping[key] ? mapping[key] : undefined,
                            local && local[key] ? local[key] : undefined,
                            observable
                        );
                    } else if (!haveLocalVersion && self.hasOwnProperty(observable)) {
                        // if we have a matching observable, we'll use that
                        self[observable](value);
                    }
                });
            };

            mapToObservables(serverChangedData, specialMappings, clientChangedData);

            firstRequest.resolve();

            // if autologinLocal is enabled and the heads-up not yet acknowledged, show it now
            if (
                self.settings.accessControl &&
                self.settings.accessControl.autologinLocal() &&
                !self.settings.accessControl.autologinHeadsupAcknowledged()
            ) {
                const text = gettext(
                    "<p>You have Autologin enabled. This means that you will be automatically logged in when accessing OctoPrint from a local IP.</p>" +
                        "<p>By default, OctoPrint is configured in such a way this should not pose a security risk. However, <strong>if you yourself have " +
                        "any additional reverse proxies configured</strong> in front of OctoPrint, make sure those are configured correctly.</p>" +
                        "<p><a href='%(url)s' target='_blank' rel='noopener noreferrer'>Read more in the FAQ</a>.</p>"
                );

                new PNotify.singleButtonNotify({
                    title: gettext("Autologin Heads-up"),
                    text: _.sprintf(text, {
                        url: "https://faq.octoprint.org/reverse-proxy"
                    }),
                    hide: false,
                    confirm: {
                        confirm: true,
                        buttons: [
                            {
                                text: gettext("Got it!"),
                                addClass: "btn-primary",
                                click: function (notice) {
                                    notice.remove();
                                    self.settings.accessControl.autologinHeadsupAcknowledged(
                                        true
                                    );
                                    self.saveData();
                                }
                            }
                        ]
                    }
                });
            }
        };

        self.cancelData = function () {
            // revert unsaved changes
            self.fromResponse(self.lastReceivedSettings);

            self.hide();
        };

        self.changesRequireReauth = (data) => {
            if (!self.reauthReqs) return false;
            const requiresReauth = self.reauthReqs;
            return recursiveMatch(requiresReauth, data);
        };

        self.saveData = function (data, successCallback, setAsSending) {
            var options;
            if (_.isPlainObject(successCallback)) {
                options = successCallback;
            } else {
                options = {
                    success: successCallback,
                    sending: setAsSending === true
                };
            }

            self.settingsDialog.trigger("beforeSave");

            self.sawUpdateEventWhileSending = false;
            self.sending(data === undefined || options.sending || false);

            if (data === undefined) {
                // we also only send data that actually changed when no data is specified
                var localData = self.getLocalData();
                data = getOnlyChangedData(localData, self.lastReceivedSettings);
            }

            // final validation
            if (self.testFoldersDuplicate()) {
                // duplicate folders configured, we refuse to send any folder config
                // to the server
                delete data.folder;
            }

            const perform = () => {
                self.active = true;
                return OctoPrint.settings
                    .save(data)
                    .done(function (data, status, xhr) {
                        self.ignoreNextUpdateEvent = !self.sawUpdateEventWhileSending;
                        self.active = false;

                        self.receiving(true);
                        self.sending(false);

                        try {
                            self.fromResponse(data);
                            if (options.success) options.success(data, status, xhr);
                        } finally {
                            self.receiving(false);
                        }
                    })
                    .fail(function (xhr, status, error) {
                        self.sending(false);
                        self.active = false;
                        if (options.error) {
                            options.error(xhr, status, error);
                        } else if (xhr.responseJSON && xhr.responseJSON.error) {
                            showMessageDialog({
                                title: gettext("Could not save settings"),
                                message: $("<p>")
                                    .text(xhr.responseJSON.error)
                                    .addClass("text-error")
                            });
                        }

                        // The server rejected the save; refresh the validation
                        // results so a broken stored script is still visible.
                        OctoPrint.settings.get().done(function (data) {
                            if (data && data.scripts) {
                                self.scriptValidation(data.scripts.validation || {});
                            }
                        });
                    })
                    .always(function (xhr, status) {
                        if (options.complete) options.complete(xhr, status);
                    });
            };

            // do we need to reauthenticate?
            if (self.changesRequireReauth(data)) {
                const deferred = $.Deferred();
                self.loginState
                    .reauthenticateIfNecessary(() => {
                        perform()
                            .done(() => {
                                deferred.resolveWith(arguments);
                            })
                            .fail(() => {
                                deferred.rejectWith(arguments);
                            });
                    })
                    .fail(() => {
                        self.sending(false);
                        deferred.reject();
                    });
                return deferred.promise();
            } else {
                return perform();
            }
        };

        self.onEventSettingsUpdated = function () {
            if (self.active) {
                self.sawUpdateEventWhileActive = true;
            }

            var preventSettingsRefresh = _.any(self.allViewModels, function (viewModel) {
                if (viewModel.hasOwnProperty("onSettingsPreventRefresh")) {
                    try {
                        return viewModel["onSettingsPreventRefresh"]();
                    } catch (e) {
                        log.warn(
                            "Error while calling onSettingsPreventRefresh on",
                            viewModel,
                            ":",
                            e
                        );
                        return false;
                    }
                } else {
                    return false;
                }
            });

            if (preventSettingsRefresh) {
                // if any of our viewmodels prevented this refresh, we'll just return now
                return;
            }

            if (self.isDialogActive()) {
                // dialog is open and not currently busy...
                if (
                    self.sending() ||
                    self.receiving() ||
                    self.active ||
                    self.ignoreNextUpdateEvent
                ) {
                    self.ignoreNextUpdateEvent = false;
                    return;
                }

                if (!hasDataChanged(self.getLocalData(), self.lastReceivedSettings)) {
                    // we don't have local changes, so just fetch new data
                    self.requestData();
                } else {
                    // we have local changes, show update dialog
                    self.settingsUpdatedDialog.modal("show");
                }
            } else {
                // dialog is not open, just fetch new data
                self.requestData();
            }
        };

        self.onEventPluginPluginmanagerEnabledPlugin =
            self.onEventPluginPluginmanagerDisabledPlugin = () => {
                self.requestReauthReqData();
            };

        self._resetScrollPosition = function () {
            $("#settings_dialog_content", self.settingsDialog).scrollTop(0);

            // also reset any contained tabs/pills/lists to first pane
            $(
                '#settings_dialog_content ul.nav-pills a[data-toggle="tab"]:first',
                self.settingsDialog
            ).tab("show");
            $(
                '#settings_dialog_content ul.nav-list a[data-toggle="tab"]:first',
                self.settingsDialog
            ).tab("show");
            $(
                '#settings_dialog_content ul.nav-tabs a[data-toggle="tab"]:first',
                self.settingsDialog
            ).tab("show");
        };

        self.selectTab = function (tab) {
            if (tab != undefined) {
                if (!_.startsWith(tab, "#")) {
                    tab = "#" + tab;
                }
                $('ul.nav-list a[href="' + tab + '"]', self.settingsDialog).tab("show");
            } else {
                $('ul.nav-list a[data-toggle="tab"]:first', self.settingsDialog).tab(
                    "show"
                );
            }
        };

        self.onServerReconnect = function () {
            // the settings might have changed if the server was just restarted,
            // better refresh them now
            self.requestData();
            self.requestReauthReqData();
        };

        self.onUserPermissionsChanged =
            self.onUserLoggedIn =
            self.onUserLoggedOut =
                function () {
                    // we might have other user rights now, refresh (but only if startup has fully completed)
                    if (!self._startupComplete) return;
                    self.requestData();
                    self.requestReauthReqData();
                };

        self.onUserCredentialsOutdated = () => {
            self.requestData();
        };

        self.validURL = function (str) {
            if (typeof str !== "string") return false;

            var candidate = str.trim();
            if (!candidate || /\s/.test(candidate)) return false;

            if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(candidate)) {
                // no scheme given, assume http so that a bare host name is accepted
                candidate = "http://" + candidate;
            }

            var url;
            try {
                url = new URL(candidate);
            } catch (e) {
                return false;
            }

            return (
                (url.protocol === "http:" || url.protocol === "https:") &&
                url.hostname.length > 0
            );
        };
    }

    OCTOPRINT_VIEWMODELS.push({
        construct: SettingsViewModel,
        dependencies: [
            "loginStateViewModel",
            "accessViewModel",
            "printerProfilesViewModel",
            "aboutViewModel"
        ],
        elements: ["#settings_dialog", "#navbar_settings"]
    });
});
