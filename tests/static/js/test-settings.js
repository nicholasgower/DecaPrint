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
        feature: {autoUppercaseBlocklist: ["M117", "M118"]},
        temperature: {
            profiles: [{name: "PLA", extruder: 210, bed: 60, chamber: 0}]
        },
        terminalFilters: [{name: "Trigger ok", regex: "^ok$"}]
    });

    assert.strictEqual(vm.appearance_name(), "My Printer");
    assert.ok(vm.appearance_showFahrenheitAlso());
    assert.strictEqual(vm.appearance_defaultLanguage(), "de");
    assert.strictEqual(vm.feature_autoUppercaseBlocklist(), "M117, M118");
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
