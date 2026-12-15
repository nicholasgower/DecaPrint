QUnit.module("SettingsViewModel", {
    beforeEach: function () {
        this.registration = OCTOPRINT_VIEWMODELS.find(
            (entry) => entry.construct.name === "SettingsViewModel"
        );
        this.savedPayloads = [];
        this.saveDeferred = undefined;
        this.reauthCalls = 0;

        window.OctoPrint = {
            settings: {
                get: () =>
                    $.Deferred()
                        .resolve(this.getResponse || {})
                        .promise(),
                save: (data) => {
                    this.savedPayloads.push(data);
                    this.saveDeferred = $.Deferred();
                    return this.saveDeferred.promise();
                }
            }
        };

        const loginState = {
            reauthenticateIfNecessary: (callback) => {
                this.reauthCalls++;
                callback();
                return $.Deferred().resolve().promise();
            }
        };
        const access = {users: {requestData: () => {}}};
        const printerProfiles = {requestData: () => {}};
        const about = {};

        this.vm = new this.registration.construct([
            loginState,
            access,
            printerProfiles,
            about
        ]);
        this.vm.settingsDialog = $("<div></div>");
    }
});

function settingsVm(context) {
    return context.vm;
}

QUnit.test("appearance color names fall back to the raw value", function (assert) {
    const vm = settingsVm(this);

    assert.strictEqual(vm.appearance_colorName("red"), "red");
    assert.strictEqual(vm.appearance_colorName("default"), "default");
    assert.strictEqual(vm.appearance_colorName("#00ff00"), "#00ff00");
});

QUnit.test(
    "broken gcode scripts are listed and not sent back with a save",
    function (assert) {
        const vm = settingsVm(this);

        vm.fromResponse({
            scripts: {
                gcode: {afterPrintDone: "G28"},
                failOnBrokenBeforePrintStarted: true,
                validation: {
                    gcode: {
                        afterPrintDone: {
                            valid: false,
                            error: "'gone' is undefined",
                            line: 2
                        }
                    }
                }
            }
        });

        assert.strictEqual(vm.scripts_failOnBrokenBeforePrintStarted(), true);
        const errors = vm.scriptValidationErrors();
        assert.strictEqual(errors.length, 1);
        assert.strictEqual(errors[0].name, "afterPrintDone");
        assert.strictEqual(errors[0].line, 2);
        assert.strictEqual(errors[0].error, "'gone' is undefined");

        const data = vm.getLocalData();
        assert.notOk(data.scripts.validation, "derived validation is not saved back");
        assert.strictEqual(
            data.scripts.failOnBrokenBeforePrintStarted,
            true,
            "the setting is part of the save payload"
        );
    }
);

QUnit.test("translation uploads only accept zip archives", function (assert) {
    const vm = settingsVm(this);

    vm.translationUploadFilename(undefined);
    assert.notOk(vm.invalidTranslationArchive(), "no file selected is not invalid");
    assert.notOk(vm.enableTranslationUpload(), "nothing to upload yet");

    vm.translationUploadFilename("language-pack.zip");
    assert.notOk(vm.invalidTranslationArchive());
    assert.ok(vm.enableTranslationUpload());

    vm.translationUploadFilename("language-pack.tar.gz");
    assert.ok(vm.invalidTranslationArchive());
    assert.notOk(vm.enableTranslationUpload());
});

QUnit.test("validURL accepts http urls and bare host names", function (assert) {
    const vm = settingsVm(this);

    assert.ok(vm.validURL("https://octoprint.org/faq"));
    assert.ok(vm.validURL("http://192.168.0.10:5000/#settings"));
    assert.ok(vm.validURL("example.com"));
    assert.notOk(vm.validURL("not a url"));
    assert.notOk(vm.validURL("ftp://example.com"));
    assert.notOk(vm.validURL("javascript:alert(1)"));
    assert.notOk(vm.validURL(""));
    assert.notOk(vm.validURL(undefined));
});

QUnit.test("validURL does not backtrack exponentially", function (assert) {
    const vm = settingsVm(this);

    // A nested quantifier in the old pattern took exponential time on a long
    // run of zeros, which froze the settings dialog; parsing is linear now.
    const input = "0".repeat(20000);
    const start = performance.now();
    vm.validURL(input);
    vm.validURL("http://" + input);
    const elapsed = performance.now() - start;

    assert.ok(elapsed < 1000, `took ${elapsed} ms`);
});

QUnit.test("fromResponse maps nested settings onto observables", function (assert) {
    const vm = settingsVm(this);

    vm.fromResponse({
        webcam: {},
        appearance: {
            name: "My Printer",
            showFahrenheitAlso: true,
            defaultLanguage: "de"
        },
        feature: {
            autoUppercaseBlocklist: ["M117", "M118"],
            fanSpeed: true
        },
        temperature: {
            profiles: [{name: "PLA", extruder: 210, bed: 60, chamber: 0}]
        },
        terminalFilters: [{name: "Trigger ok", regex: "^ok$"}]
    });

    assert.strictEqual(vm.appearance_name(), "My Printer");
    assert.ok(vm.appearance_showFahrenheitAlso());
    assert.strictEqual(vm.appearance_defaultLanguage(), "de");
    assert.strictEqual(vm.feature_autoUppercaseBlocklist(), "M117, M118");
    assert.strictEqual(vm.feature_fanSpeed(), true);
    assert.deepEqual(vm.temperature_profiles(), [
        {name: "PLA", extruder: 210, bed: 60, chamber: 0}
    ]);
    assert.strictEqual(vm.terminalFilters().length, 1);
    assert.strictEqual(vm.terminalFilters()[0].regex(), "^ok$");
});

QUnit.test(
    "deprecated webcam accessors warn once and keep a single accessor",
    function (assert) {
        const vm = settingsVm(this);
        const originalWarn = window.log.warn;
        const warnings = [];
        window.log.warn = (...args) => warnings.push(args);

        try {
            vm.fromResponse({webcam: {streamUrl: "http://cam/stream"}});
            assert.strictEqual(
                warnings.length,
                0,
                "nothing is logged until the value is read"
            );

            const accessor = vm.webcam_streamUrl;
            assert.strictEqual(vm.webcam_streamUrl(), "http://cam/stream");
            assert.strictEqual(vm.webcam_streamUrl(), "http://cam/stream");
            vm.webcam_streamUrl("http://cam/other");
            assert.strictEqual(vm.settings.webcam.streamUrl(), "http://cam/other");

            // A refresh must neither rebuild the accessor nor warn again.
            vm.fromResponse({webcam: {streamUrl: "http://cam/third"}});
            assert.strictEqual(vm.webcam_streamUrl, accessor);
            assert.strictEqual(vm.webcam_streamUrl(), "http://cam/third");

            assert.strictEqual(warnings.length, 1, "one warning for one deprecated key");
            assert.strictEqual(
                warnings[0].length,
                1,
                "the warning carries no stack trace"
            );
            assert.ok(
                warnings[0][0].includes("webcam_streamUrl"),
                "the warning names the deprecated setting"
            );
        } finally {
            window.log.warn = originalWarn;
        }
    }
);

QUnit.test(
    "deprecated webcam WebRTC accessor maps to the streamWebrtcIceServers key",
    function (assert) {
        const vm = settingsVm(this);

        vm.fromResponse({webcam: {streamWebrtcIceServers: ["stun:example.org"]}});
        assert.deepEqual(vm.webcam_streamWebrtcIceServers(), ["stun:example.org"]);

        vm.webcam_streamWebrtcIceServers(["stun:other.org"]);
        assert.deepEqual(vm.settings.webcam.streamWebrtcIceServers(), ["stun:other.org"]);
    }
);

QUnit.test("an unknown default language falls back to autodetect", function (assert) {
    const vm = settingsVm(this);

    vm.fromResponse({webcam: {}, appearance: {defaultLanguage: "xx"}});
    assert.strictEqual(vm.appearance_defaultLanguage(), "_default");

    vm.fromResponse({webcam: {}, appearance: {defaultLanguage: "en"}});
    assert.strictEqual(vm.appearance_defaultLanguage(), "en");
});

QUnit.test("getLocalData sanitizes temperature profiles", function (assert) {
    const vm = settingsVm(this);

    vm.fromResponse({webcam: {}, temperature: {profiles: []}});
    vm.temperature_profiles([
        {name: "PLA", extruder: "210.9", bed: 0, chamber: ""},
        {name: "ABS", extruder: 250.2, bed: 100, chamber: "50"}
    ]);

    assert.deepEqual(vm.getLocalData().temperature.profiles, [
        {name: "PLA", extruder: 210, bed: 0, chamber: 0},
        {name: "ABS", extruder: 250, bed: 100, chamber: 50}
    ]);
});

QUnit.test("terminal filters know their defaults", function (assert) {
    const vm = settingsVm(this);

    vm.fromResponse({webcam: {}, terminalFilters: [{name: "Trigger ok", regex: "^ok$"}]});
    const filter = vm.terminalFilters()[0];

    assert.ok(vm.terminalFilterHasDefault(filter));
    assert.ok(vm.terminalFilterMatchesDefault(filter));
    assert.ok(vm.terminalFiltersMatchDefaults());

    filter.regex("changed");
    assert.notOk(vm.terminalFilterMatchesDefault(filter));
    assert.notOk(vm.terminalFiltersMatchDefaults());

    vm.resetTerminalFilter(filter);
    assert.strictEqual(filter.regex(), "^ok$");

    vm.addTerminalFilter();
    assert.strictEqual(vm.terminalFilters().length, 2);
    vm.removeTerminalFilter(vm.terminalFilters()[1]);
    assert.strictEqual(vm.terminalFilters().length, 1);
});

QUnit.test("duplicate folder paths are detected and kept apart", function (assert) {
    const vm = settingsVm(this);

    vm.folder_uploads("/tmp/uploads");
    vm.folder_timelapse("/tmp/uploads");
    assert.ok(vm.testFoldersDuplicate());
    assert.ok(vm.testFolderConfigDuplicate.uploads());
    assert.ok(vm.testFolderConfigDuplicate.timelapse());
    assert.notOk(vm.testFolderConfigDuplicate.watched());

    vm.folder_watched("/tmp/watched");
    vm.folder_timelapse("/tmp/timelapse");
    assert.notOk(vm.testFoldersDuplicate());
    assert.notOk(vm.testFolderConfigDuplicate.uploads());
});

QUnit.test(
    "folder test indicators combine broken and duplicate state",
    function (assert) {
        const vm = settingsVm(this);

        vm.testFolderConfigOk.uploads(true);
        assert.ok(vm.testFolderConfigSuccess.uploads());
        assert.notOk(vm.testFolderConfigError.uploads());

        vm.folder_timelapse("/tmp/uploads");
        assert.notOk(vm.testFolderConfigSuccess.uploads());
        assert.ok(vm.testFolderConfigError.uploads());

        vm.testFolderConfigReset();
        assert.notOk(vm.testFolderConfigOk.uploads());
        assert.strictEqual(vm.testFolderConfigText.uploads(), "");
    }
);

QUnit.test("changesRequireReauth matches the configured leaves", function (assert) {
    const vm = settingsVm(this);

    assert.notOk(vm.changesRequireReauth({appearance: {name: "x"}}));

    vm.reauthReqs = {appearance: {name: true}};
    assert.ok(vm.changesRequireReauth({appearance: {name: "x"}}));
    assert.notOk(vm.changesRequireReauth({appearance: {fuzzyTimes: true}}));
    assert.notOk(vm.changesRequireReauth({}));
});

QUnit.test("desktopNotifications round-trips through settings", function (assert) {
    const vm = settingsVm(this);

    vm.fromResponse({webcam: {}, appearance: {desktopNotifications: false}});
    assert.strictEqual(vm.appearance_desktopNotifications(), false);

    vm.appearance_desktopNotifications(true);
    assert.strictEqual(
        vm.getLocalData().appearance.desktopNotifications,
        true,
        "the observable maps back onto appearance.desktopNotifications"
    );

    vm.fromResponse({webcam: {}, appearance: {desktopNotifications: true}});
    assert.strictEqual(vm.appearance_desktopNotifications(), true);

    vm.appearance_desktopNotifications(false);
    vm.saveData();
    assert.deepEqual(this.savedPayloads[0], {
        appearance: {desktopNotifications: false}
    });
});

QUnit.test("saveData only sends changed values", function (assert) {
    const vm = settingsVm(this);

    vm.fromResponse({
        webcam: {},
        appearance: {name: "Old name", showFahrenheitAlso: false},
        folder: {uploads: "/a", timelapse: "/b", watched: "/c"}
    });

    vm.appearance_name("New name");
    vm.saveData();

    assert.deepEqual(this.savedPayloads[0], {appearance: {name: "New name"}});
    assert.strictEqual(this.reauthCalls, 0);
});

QUnit.test("saveData does not send folder paths when they collide", function (assert) {
    const vm = settingsVm(this);

    vm.fromResponse({
        webcam: {},
        folder: {uploads: "/a", timelapse: "/b", watched: "/c"}
    });
    vm.folder_timelapse("/a");

    vm.saveData();
    assert.notOk("folder" in this.savedPayloads[0]);
});

QUnit.test("saveData tracks the sending state and success callback", function (assert) {
    const vm = settingsVm(this);
    let succeededWith;

    vm.saveData(
        {appearance: {name: "New name"}},
        {
            sending: true,
            success: (data) => (succeededWith = data)
        }
    );
    assert.ok(vm.sending(), "sending while the request is outstanding");

    this.saveDeferred.resolve({webcam: {}, appearance: {name: "New name"}});

    assert.notOk(vm.sending(), "sending is cleared after success");
    assert.notOk(vm.active);
    assert.strictEqual(succeededWith.appearance.name, "New name");
});

QUnit.test("saveData reports a failed save", function (assert) {
    const vm = settingsVm(this);
    let failed = false;

    vm.saveData(
        {appearance: {name: "New name"}},
        {
            sending: true,
            error: () => (failed = true)
        }
    );
    this.saveDeferred.reject({status: 500}, "error", "boom");

    assert.ok(failed);
    assert.notOk(vm.sending());
    assert.notOk(vm.active);
});

QUnit.test("saveData reauthenticates before saving protected changes", function (assert) {
    const vm = settingsVm(this);
    let savedAfterReauth = false;

    vm.reauthReqs = {appearance: {name: true}};
    vm.saveData({appearance: {name: "New name"}}, {success: () => {}});
    savedAfterReauth = this.savedPayloads.length === 1;

    assert.strictEqual(this.reauthCalls, 1);
    assert.ok(savedAfterReauth);
});

QUnit.test(
    "settings search folds case and diacritics and splits tokens",
    function (assert) {
        const vm = settingsVm(this);

        assert.deepEqual(vm.settingsSearchTokenize("  Cafe\u0301   Stream "), [
            "cafe",
            "stream"
        ]);
        assert.deepEqual(vm.settingsSearchTokenize("WEBCAM"), ["webcam"]);
        assert.deepEqual(vm.settingsSearchTokenize("   "), []);
        assert.strictEqual(
            vm.settingsSearchNormalize("Grüße"),
            "gruße",
            "only combining marks are stripped"
        );
    }
);

QUnit.test(
    "settings search ranks title matches before breadcrumb and help",
    function (assert) {
        const vm = settingsVm(this);
        const entries = [
            {
                title: "Help only",
                breadcrumb: "Tab",
                help: "Nothing to see here, no webcam mention",
                target: null
            },
            {title: "Other", breadcrumb: "Webcam", help: "", target: null},
            {
                title: "The webcam",
                breadcrumb: "Webcam",
                help: "A webcam setting",
                target: null
            },
            {
                title: "Webcam settings",
                breadcrumb: "Webcam",
                help: "Pick a webcam",
                target: null
            }
        ];

        const result = vm.settingsSearchRank(entries, "webcam");
        assert.deepEqual(
            result.matches.map((match) => match.title),
            ["Webcam settings", "The webcam", "Other", "Help only"]
        );
        assert.deepEqual(
            result.matches.map((match) => match.rank),
            [0, 1, 2, 3]
        );
        assert.notOk(result.matches[0].showHelp, "title match carries no help snippet");
        assert.ok(result.matches[3].showHelp, "help-only match carries a help snippet");
        assert.strictEqual(
            result.matches[3].helpSnippet,
            "Nothing to see here, no webcam mention"
        );
        assert.strictEqual(result.moreCount, 0);
    }
);

QUnit.test("settings search requires every token in one entry", function (assert) {
    const vm = settingsVm(this);
    const entries = [
        {title: "Webcam stream URL", help: "", breadcrumb: "", target: null},
        {title: "Webcam snapshot URL", help: "", breadcrumb: "", target: null},
        {title: "Stream timeout", help: "", breadcrumb: "", target: null}
    ];

    const result = vm.settingsSearchRank(entries, "webcam stream");
    assert.deepEqual(
        result.matches.map((match) => match.title),
        ["Webcam stream URL"],
        "a token missing from an entry excludes it"
    );
});

QUnit.test("settings search caps results and reports the rest", function (assert) {
    const vm = settingsVm(this);
    const entries = [];
    for (let i = 0; i < 55; i++) {
        entries.push({title: "Webcam " + i, help: "", breadcrumb: "", target: null});
    }

    const result = vm.settingsSearchRank(entries, "webcam");
    assert.strictEqual(result.matches.length, 50);
    assert.strictEqual(result.moreCount, 5);
    assert.strictEqual(result.matches[0].title, "Webcam 0");
    assert.strictEqual(result.matches[49].title, "Webcam 49");

    vm.settingsSearchMoreCount(result.moreCount);
    assert.ok(vm.settingsSearchMoreText().includes("5 more matches"));
});

QUnit.test(
    "settings search matches literally, never as a regular expression",
    function (assert) {
        const vm = settingsVm(this);
        const entries = [
            {title: "Timeout (seconds)", help: "", breadcrumb: "", target: null},
            {title: "Timeout seconds", help: "", breadcrumb: "", target: null}
        ];

        const result = vm.settingsSearchRank(entries, "(seconds)");
        assert.deepEqual(
            result.matches.map((match) => match.title),
            ["Timeout (seconds)"]
        );
    }
);

QUnit.test(
    "settings search collects control groups, headings and bare labels",
    function (assert) {
        const vm = settingsVm(this);
        $("#qunit-fixture").html(`
        <div id="settings_dialog_content">
            <div class="control-group">
                <label class="control-label">Serial port</label>
                <div class="controls"><input type="text" /></div>
                <span class="help-block">Port to connect to</span>
            </div>
            <h3>Connection</h3>
            <label class="checkbox">Auto connect</label>
            <table><tbody><tr><td><label>Table label</label></td></tr></tbody></table>
            <ul><li><label>List label</label></li></ul>
        </div>
    `);

        const entries = vm.settingsSearchCollect($("#settings_dialog_content"));
        const titles = entries.map((entry) => entry.title);

        assert.deepEqual(titles, ["Serial port", "Connection", "Auto connect"]);
        assert.strictEqual(entries[0].help, "Port to connect to");
        assert.ok(!titles.includes("Table label"), "table rows are not indexed");
        assert.ok(!titles.includes("List label"), "list items are not indexed");
    }
);

QUnit.test("settings search keeps help text out of a label title", function (assert) {
    const vm = settingsVm(this);
    $("#qunit-fixture").html(`
        <div id="settings_dialog_content">
            <div class="control-group">
                <div class="controls">
                    <label class="checkbox">
                        <input type="checkbox" />
                        Enable cache buster
                        <span class="help-block">This may cause unpredictable behaviour.</span>
                    </label>
                </div>
            </div>
        </div>
    `);

    const entries = vm.settingsSearchCollect($("#settings_dialog_content"));
    assert.strictEqual(entries.length, 1);
    assert.strictEqual(entries[0].title, "Enable cache buster");
    assert.strictEqual(entries[0].help, "This may cause unpredictable behaviour.");
});

QUnit.test(
    "settings search moves into a replacement menu toolbar and back",
    function (assert) {
        const vm = settingsVm(this);
        $("#qunit-fixture").html(`
            <div id="settings_dialog">
                <div id="settings_dialog_menu">
                    <div id="settings_dialog_search"></div>
                    <div class="settings-search-results-wrapper"></div>
                    <ul id="settingsTabs" style="display: none"></ul>
                </div>
                <div id="UICsettingsMenuNav">
                    <div class="navbar-inner"><div class="container"></div></div>
                </div>
                <div id="settings_dialog_content"></div>
            </div>
        `);
        vm.settingsDialog = $("#qunit-fixture");

        vm.settingsSearchAdaptLayout();

        const host = $("#qunit-fixture .settings-search-detached");
        assert.strictEqual(host.length, 1, "a host is added to the toolbar");
        assert.ok(
            host.closest("#UICsettingsMenuNav .navbar-inner .container").length,
            "the host lives in the replacement toolbar"
        );
        assert.ok(
            $("#settings_dialog_search").parent().is(host),
            "the search moved into the host"
        );
        assert.ok(
            $(".settings-search-results-wrapper").parent().is(host),
            "the results moved into the host"
        );

        $("#settingsTabs").show();
        vm.settingsSearchAdaptLayout();

        assert.strictEqual(
            $("#qunit-fixture .settings-search-detached").length,
            0,
            "the host is removed when the default menu returns"
        );
        assert.ok(
            $("#settings_dialog_search").next().is(".settings-search-results-wrapper"),
            "the search sits above the results again"
        );
        assert.ok(
            $(".settings-search-results-wrapper").next().is("#settingsTabs"),
            "the results sit above the tab list again"
        );
    }
);

QUnit.test("settings search finds the scrolling ancestor", function (assert) {
    const vm = settingsVm(this);
    $("#qunit-fixture").html(`
        <div id="scroller" style="height: 50px; overflow-y: auto">
            <div style="height: 200px"><span id="scroll-target"></span></div>
        </div>
    `);

    assert.strictEqual(
        vm.settingsSearchScrollParent($("#scroll-target")[0]).id,
        "scroller"
    );
});

QUnit.test("settings search ignores nested editor dialogs", function (assert) {
    const vm = settingsVm(this);
    $("#qunit-fixture").html(`
        <div id="settings_dialog" class="modal">
            <div id="settings_dialog_content">
                <div class="control-group">
                    <label class="control-label">Visible setting</label>
                </div>
                <div class="modal hide">
                    <div class="control-group">
                        <label class="control-label">Editor field</label>
                    </div>
                </div>
            </div>
        </div>
    `);
    vm.settingsDialog = $("#qunit-fixture");

    const entries = vm.settingsSearchCollect($("#settings_dialog_content"));
    assert.deepEqual(
        entries.map((entry) => entry.title),
        ["Visible setting"]
    );
});

QUnit.test("settings search breadcrumbs include nested tab labels", function (assert) {
    const vm = settingsVm(this);
    $("#qunit-fixture").html(`
        <div id="settings_dialog">
            <ul class="nav nav-list" id="settingsTabs">
                <li><a href="#settings_users" data-toggle="tab">Access Control</a></li>
            </ul>
            <div id="settings_dialog_content">
                <div class="tab-pane active" id="settings_users">
                    <ul class="nav nav-pills">
                        <li><a href="#settings_accesscontrol_users" data-toggle="tab">Users</a></li>
                        <li><a href="#settings_accesscontrol_groups" data-toggle="tab">Groups</a></li>
                    </ul>
                    <div class="tab-content">
                        <div class="tab-pane active" id="settings_accesscontrol_users"></div>
                        <div class="tab-pane" id="settings_accesscontrol_groups">
                            <div class="control-group">
                                <label class="control-label">Group name</label>
                            </div>
                        </div>
                    </div>
                </div>
            </div>
        </div>
    `);
    vm.settingsDialog = $("#qunit-fixture");

    const entries = vm.settingsSearchCollect($("#settings_dialog_content"));
    assert.strictEqual(entries.length, 1);
    assert.strictEqual(entries[0].breadcrumb, "Access Control › Groups");
});

QUnit.test(
    "settings search falls back to the nearest visible ancestor",
    function (assert) {
        const vm = settingsVm(this);
        $("#qunit-fixture").html(`
        <div id="settings_dialog">
            <div id="settings_dialog_content">
                <div id="visible-parent">
                    <div id="hidden-parent" style="display: none">
                        <span id="hidden-target">hidden</span>
                    </div>
                </div>
                <span id="visible-target">visible</span>
            </div>
        </div>
    `);
        vm.settingsDialog = $("#qunit-fixture");

        assert.strictEqual(
            vm.settingsSearchFindVisibleTarget($("#hidden-target")[0]).id,
            "visible-parent"
        );
        assert.strictEqual(
            vm.settingsSearchFindVisibleTarget($("#visible-target")[0]).id,
            "visible-target"
        );
    }
);

QUnit.test(
    "settings search scans the dialog and selects the first result",
    function (assert) {
        const vm = settingsVm(this);
        $("#qunit-fixture").html(`
        <div id="settings_dialog">
            <ul class="nav nav-list" id="settingsTabs">
                <li><a href="#settings_webcam" data-toggle="tab">Webcam</a></li>
            </ul>
            <div id="settings_dialog_content">
                <div class="tab-pane active" id="settings_webcam">
                    <div class="control-group">
                        <label class="control-label">Webcam stream URL</label>
                    </div>
                </div>
            </div>
        </div>
    `);
        vm.settingsDialog = $("#qunit-fixture");
        vm.settingsSearchQuery("webcam");

        try {
            vm._runSettingsSearch();
            assert.strictEqual(vm.settingsSearchResults().length, 1);
            assert.strictEqual(vm.settingsSearchResults()[0].title, "Webcam stream URL");
            assert.strictEqual(vm.settingsSearchSelectedIndex(), 0);
            assert.strictEqual(
                vm.settingsSearchActiveDescendant(),
                "settings_dialog_search_result_0"
            );
            assert.notOk(vm.settingsSearchEmpty());
        } finally {
            vm.clearSettingsSearch();
        }
    }
);

QUnit.test("settings search truncates result strings with ...", function (assert) {
    const vm = settingsVm(this);

    assert.strictEqual(vm.settingsSearchTruncate("short", 100, false), "short");
    assert.strictEqual(vm.settingsSearchTruncate("abcdef", 5, false), "ab...");
    assert.strictEqual(vm.settingsSearchTruncate("abc", 100, true), "abc...");
    assert.strictEqual(
        vm.settingsSearchTruncate("a".repeat(300), 100, false).length,
        100
    );

    const longTitle = Array(20).fill("webcam").join(" ");
    const entries = [
        {title: longTitle, help: "", breadcrumb: "", target: null},
        {title: "Other", help: longTitle, breadcrumb: "", target: null}
    ];
    const titleResult = vm.settingsSearchRank(entries, "webcam");
    assert.ok(titleResult.matches[0].title.endsWith("..."));
    assert.ok(titleResult.matches[0].title.length <= 100);
    const helpResult = vm.settingsSearchRank([entries[1]], "webcam");
    assert.ok(helpResult.matches[0].helpSnippet.endsWith("..."));
    assert.ok(helpResult.matches[0].helpSnippet.length <= 100);
});

QUnit.test(
    "settings search stops at formatting changes and cuts result strings",
    function (assert) {
        const vm = settingsVm(this);
        const longLabel = "Webcam " + "very long setting name ".repeat(8);
        $("#qunit-fixture").html(`
        <div id="settings_dialog">
            <ul class="nav nav-list" id="settingsTabs">
                <li><a href="#settings_serial" data-toggle="tab">Serial Connection</a></li>
            </ul>
            <div id="settings_dialog_content">
                <div class="tab-pane active" id="settings_serial">
                    <div class="control-group">
                        <label class="control-label">${longLabel}</label>
                    </div>
                    <label class="checkbox">
                        <input type="checkbox" />
                        Enable the <code>shutdown</code> action command
                        <span class="help-block">If enabled and the <strong>system</strong> shutdown command is configured.</span>
                    </label>
                    <label class="checkbox">
                        Sanity check tool commands <span class="label label-important">Warning</span>
                        <span class="help-block">Long description that should never run into the title.</span>
                    </label>
                    <label class="checkbox">
                        First line
                        Second line
                    </label>
                </div>
            </div>
        </div>
    `);
        vm.settingsDialog = $("#qunit-fixture");

        const entries = vm.settingsSearchCollect($("#settings_dialog_content"));
        assert.deepEqual(
            entries.map((entry) => entry.title),
            [
                longLabel.trim(),
                "Enable the shutdown action command",
                "Sanity check tool commands Warning",
                "First line Second line"
            ],
            "the full title is kept for matching without the help text"
        );
        assert.ok(
            entries[1].help.includes("system"),
            "the full help text is kept for matching"
        );

        let result = vm.settingsSearchRank(entries, "webcam");
        assert.ok(result.matches[0].title.endsWith("..."));
        assert.ok(result.matches[0].title.length <= 100);

        result = vm.settingsSearchRank(entries, "shutdown");
        const shutdown = result.matches.find((match) => match.title.startsWith("Enable"));
        assert.strictEqual(shutdown.title, "Enable the...");
        assert.notOk(shutdown.title.includes("shutdown"));

        result = vm.settingsSearchRank(entries, "sanity");
        assert.strictEqual(result.matches[0].title, "Sanity check tool commands...");

        result = vm.settingsSearchRank(entries, "second");
        assert.strictEqual(result.matches[0].title, "First line...");

        result = vm.settingsSearchRank(entries, "configured");
        const helpMatch = result.matches.find((match) =>
            match.title.startsWith("Enable")
        );
        assert.strictEqual(helpMatch.helpSnippet, "If enabled and the...");
    }
);
