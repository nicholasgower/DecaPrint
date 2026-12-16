QUnit.module("PrinterStateViewModel", {
    beforeEach: function () {
        const registration = OCTOPRINT_VIEWMODELS.find(
            (entry) => entry.construct.name === "PrinterStateViewModel"
        );
        this.canPrint = ko.observable(true);
        const canPrint = this.canPrint;
        this.loginState = {hasPermission: () => canPrint()};
        this.settings = {
            appearance_fuzzyTimes: () => false,
            settings: {}
        };
        this.access = {permissions: {PRINT: "PRINT"}};

        this.notifications = [];
        const notifications = this.notifications;
        this._originalPNotify = window.PNotify;
        window.PNotify = function (options) {
            this.options = options;
            this.remove = function () {};
            notifications.push(options);
        };

        window.OctoPrint.coreui = {isVisible: () => true};

        this.vm = new registration.construct([
            this.loginState,
            this.settings,
            this.access
        ]);
    },
    afterEach: function () {
        window.PNotify = this._originalPNotify;
    }
});

function lifecyclePayload(extra) {
    return Object.assign(
        {
            origin: "local",
            path: "folder/cube.gcode",
            name: "cube.gcode",
            time: 3661
        },
        extra || {}
    );
}

function flags(vm, values) {
    Object.entries(values).forEach(([key, value]) => vm[key](value));
}

function file(name, extra) {
    return Object.assign(
        {name: name, path: "folder/" + name, origin: "local", size: 100, date: 1},
        extra || {}
    );
}

QUnit.test(
    "GcodeScriptError shows a persistent notification with name and line",
    function (assert) {
        const calls = [];
        const original = window.PNotify;
        window.PNotify = function (options) {
            calls.push(options);
            this.remove = function () {};
        };

        try {
            this.vm.onEventGcodeScriptError({
                type: "gcode",
                name: "beforePrintStarted",
                error: "'gone' is undefined",
                line: 3
            });
        } finally {
            window.PNotify = original;
        }

        assert.strictEqual(calls.length, 1);
        assert.strictEqual(calls[0].type, "error");
        assert.notOk(calls[0].hide, "the notification stays until dismissed");
        assert.ok(calls[0].text.includes("beforePrintStarted"));
        assert.ok(calls[0].text.includes("3"));
        assert.ok(calls[0].text.includes("undefined"));
    }
);

QUnit.test(
    "disk space events show, replace and clear persistent notifications",
    function (assert) {
        const added = [];
        const removed = [];
        const original = window.PNotify;
        window.PNotify = function (options) {
            this.remove = function () {
                removed.push(options);
            };
            added.push(options);
        };

        try {
            const vm = this.vm;
            vm.onEventDiskSpaceLow({
                level: "warning",
                areas: ["uploads"],
                free: 1500
            });
            assert.strictEqual(added.length, 1);
            assert.strictEqual(added[0].title, "Low disk space");
            assert.strictEqual(added[0].type, "warning");
            assert.notOk(added[0].hide);
            assert.ok(added[0].text.includes("upload storage"));
            assert.ok(added[0].text.includes("1.5KB"));

            vm.onEventDiskSpaceLow({
                level: "warning",
                areas: ["configuration"],
                free: 1500
            });
            assert.strictEqual(added.length, 2);
            assert.ok(added[1].text.includes("configuration storage"));

            vm.onEventDiskSpaceLow({
                level: "critical",
                areas: ["uploads"],
                free: 1
            });
            assert.strictEqual(added.length, 3);
            assert.strictEqual(added[2].title, "Critically low disk space");
            assert.strictEqual(added[2].type, "error");
            assert.strictEqual(removed.length, 1, "the old upload warning was removed");

            vm.onEventDiskSpaceRecovered({areas: ["uploads"]});
            assert.strictEqual(removed.length, 2);
            vm.onEventDiskSpaceRecovered({areas: ["configuration"]});
            assert.strictEqual(removed.length, 3);
            assert.strictEqual(Object.keys(vm._diskspaceNotifications).length, 0);
        } finally {
            window.PNotify = original;
        }
    }
);

QUnit.test("isBusy covers all active states", function (assert) {
    const vm = this.vm;

    assert.notOk(vm.isBusy(), "idle");
    flags(vm, {isPrinting: true});
    assert.ok(vm.isBusy(), "printing");
    flags(vm, {isPrinting: false, isPaused: true});
    assert.ok(vm.isBusy(), "paused");
    flags(vm, {isPaused: false, isPausing: true});
    assert.ok(vm.isBusy(), "pausing");
    flags(vm, {isPausing: false, isCancelling: true});
    assert.ok(vm.isBusy(), "cancelling");
    flags(vm, {isCancelling: false});
    assert.notOk(vm.isBusy(), "idle again");
});

QUnit.test(
    "enablePrint requires an operational, ready or paused printer",
    function (assert) {
        const vm = this.vm;

        assert.notOk(vm.enablePrint(), "nothing set");

        flags(vm, {isOperational: true, isReady: true});
        assert.notOk(vm.enablePrint(), "no file selected");

        vm.filedata(file("cube.gcode"));
        assert.ok(vm.enablePrint(), "ready with a file");

        flags(vm, {isPrinting: true});
        assert.notOk(vm.enablePrint(), "already printing");

        flags(vm, {isPrinting: false, isReady: false, isPaused: true});
        assert.ok(vm.enablePrint(), "paused allows a restart");

        this.canPrint(false);
        assert.notOk(vm.enablePrint(), "missing print permission");
    }
);

QUnit.test(
    "enablePause and enableCancel need a running or paused print",
    function (assert) {
        const vm = this.vm;

        assert.notOk(vm.enablePause(), "nothing set");
        assert.notOk(vm.enableCancel(), "nothing set");

        flags(vm, {isOperational: true, isPrinting: true});
        assert.ok(vm.enablePause(), "printing can pause");
        assert.ok(vm.enableCancel(), "printing can cancel");

        flags(vm, {isPrinting: false, isPaused: true});
        assert.ok(vm.enablePause(), "paused can resume");
        assert.ok(vm.enableCancel(), "paused can cancel");

        flags(vm, {isCancelling: true});
        assert.notOk(vm.enablePause(), "cancelling blocks pause");
        assert.notOk(vm.enableCancel(), "cancelling blocks cancel");

        flags(vm, {isCancelling: false, isPausing: true});
        assert.notOk(vm.enablePause(), "pausing blocks pause");

        flags(vm, {isPausing: false, isPaused: false, isPrinting: true});
        this.canPrint(false);
        assert.notOk(vm.enablePause(), "missing print permission");
        assert.notOk(vm.enableCancel(), "missing print permission");
    }
);

QUnit.test("file computeds derive from filedata", function (assert) {
    const vm = this.vm;

    assert.strictEqual(vm.filename(), undefined);
    assert.strictEqual(vm.filepath(), undefined);
    assert.strictEqual(vm.fileid(), undefined);
    assert.strictEqual(vm.sd(), undefined);

    vm.filedata(file("cube.gcode"));

    assert.strictEqual(vm.filename(), "cube.gcode");
    assert.strictEqual(vm.filepath(), "folder/cube.gcode");
    assert.strictEqual(vm.fileid(), "local:folder/cube.gcode");
    assert.notOk(vm.sd(), "local file is not an SD file");

    vm.filedata(file("cube.gcode", {origin: "printer"}));
    assert.ok(vm.sd(), "printer origin is SD");
});

QUnit.test("calcFileKey trims empty trailing fields", function (assert) {
    const vm = this.vm;

    assert.strictEqual(vm.calcFileKey(), "", "no file");

    vm.filedata(file("cube.gcode"));
    assert.strictEqual(vm.calcFileKey(), "local:folder/cube.gcode:100:1");

    vm.filedata({origin: "local", path: "cube.gcode"});
    assert.strictEqual(vm.calcFileKey(), "local:cube.gcode");

    assert.strictEqual(
        vm.calcFileKey({origin: "sdcard", path: "other.gcode"}),
        "sdcard:other.gcode"
    );
});

QUnit.test("progress computeds format percent", function (assert) {
    const vm = this.vm;

    assert.strictEqual(vm.progressString(), 0);
    assert.strictEqual(vm.progressBarString(), "");

    vm.progress(0);
    assert.strictEqual(vm.progressString(), 0);
    assert.strictEqual(vm.progressBarString(), "");

    vm.progress(12.5);
    assert.strictEqual(vm.progressString(), 12.5);
    assert.strictEqual(vm.progressBarString(), "12%");
});

QUnit.test("fromCurrentData maps state flags and titles", function (assert) {
    const vm = this.vm;

    vm.fromCurrentData({
        state: {
            text: "Printing",
            error: "",
            flags: {
                closedOrError: false,
                operational: true,
                paused: false,
                printing: true,
                cancelling: false,
                pausing: false,
                error: false,
                ready: false,
                sdReady: true
            }
        }
    });

    assert.strictEqual(vm.stateString(), "Printing");
    assert.ok(vm.isOperational());
    assert.ok(vm.isPrinting());
    assert.ok(vm.isSdReady());
    assert.notOk(vm.isPaused());
    assert.strictEqual(vm.titlePrintButton(), vm.TITLE_PRINT_BUTTON_UNPAUSED);

    vm.fromCurrentData({
        state: {
            text: "Paused",
            error: "",
            flags: {
                closedOrError: false,
                operational: true,
                paused: true,
                printing: false,
                cancelling: false,
                pausing: false,
                error: false,
                ready: false,
                sdReady: true
            }
        }
    });

    assert.ok(vm.isPaused());
    assert.strictEqual(vm.titlePrintButton(), vm.TITLE_PRINT_BUTTON_PAUSED);
    assert.strictEqual(vm.titlePauseButton(), vm.TITLE_PAUSE_BUTTON_PAUSED);
});

QUnit.test("fromCurrentData maps job, progress and health data", function (assert) {
    const vm = this.vm;

    vm.fromCurrentData({
        state: {
            text: "Printing",
            error: "",
            flags: {
                closedOrError: false,
                operational: true,
                paused: false,
                printing: true,
                cancelling: false,
                pausing: false,
                error: false,
                ready: false,
                sdReady: false
            }
        },
        job: {
            estimatedPrintTime: 120,
            user: "alice",
            plate: 3,
            filament: {
                tool0: {length: 1000, volume: 2.4},
                tool9: {length: 0, volume: 0}
            }
        },
        progress: {
            completion: 12.5,
            filepos: 2048,
            printTime: 10,
            printTimeLeft: 50,
            printTimeLeftOrigin: "analysis"
        },
        currentTool: "tool0",
        currentZ: 1.5,
        busyFiles: [{origin: "local", path: "a.gcode"}, {noOrigin: true}],
        health: {count: 1, transmitted: 100, ratio: 1, critical: false}
    });

    assert.strictEqual(vm.progress(), 12.5);
    assert.strictEqual(vm.filepos(), 2048);
    assert.strictEqual(vm.printTime(), 10);
    assert.strictEqual(vm.printTimeLeft(), 50);
    assert.strictEqual(vm.printTimeLeftOrigin(), "analysis");
    assert.strictEqual(vm.user(), "alice");
    assert.strictEqual(vm.plate(), 3);
    assert.strictEqual(vm.currentTool(), "tool0");
    assert.strictEqual(vm.currentHeight(), 1.5);
    assert.deepEqual(vm.busyFiles(), ["local:a.gcode"]);
    assert.strictEqual(vm.filament().length, 1, "only tools with filament");
    assert.strictEqual(vm.filament()[0].data().length, 1000);
    assert.strictEqual(vm.healthErrorCount(), 1);
    assert.strictEqual(vm.healthTotalCount(), 100);
    assert.strictEqual(vm.healthRatio(), 1);
});

QUnit.test("progress source title names printer and plugin sources", function (assert) {
    const vm = this.vm;

    vm.fromCurrentData({
        progress: {completion: 10, filepos: 1, source: "file"}
    });
    assert.strictEqual(vm.progressSource(), "file");
    assert.strictEqual(vm.progressSourceTitle(), "", "no tooltip for file progress");

    vm.fromCurrentData({
        progress: {completion: 20, filepos: 2, source: "printer"}
    });
    assert.strictEqual(vm.progressSource(), "printer");
    assert.strictEqual(vm.progressSourceTitle(), "Progress provided by the printer");

    vm.fromCurrentData({
        progress: {completion: 30, filepos: 3, source: "plugin:acme-widgets"}
    });
    assert.strictEqual(vm.progressSource(), "plugin:acme-widgets");
    assert.strictEqual(
        vm.progressSourceTitle(),
        "Progress provided by plugin acme-widgets"
    );

    vm.fromCurrentData({
        progress: {completion: 40, filepos: 4, source: "something-else"}
    });
    assert.strictEqual(vm.progressSourceTitle(), "", "no tooltip for unknown sources");

    vm.fromCurrentData({
        progress: {completion: 45, filepos: 5, source: 42}
    });
    assert.strictEqual(vm.progressSourceTitle(), "", "no tooltip for non-string sources");

    vm.fromCurrentData({progress: {completion: null, filepos: null}});
    assert.strictEqual(vm.progressSourceTitle(), "", "no tooltip without a source");
});

QUnit.test("a job without progress clears the progress", function (assert) {
    const vm = this.vm;
    vm.progress(50);

    vm.fromCurrentData({
        progress: {completion: null, filepos: null}
    });

    assert.strictEqual(vm.progress(), undefined);
    assert.strictEqual(vm.filepos(), null);
});

QUnit.test("lifecycle events raise one toast each", function (assert) {
    const vm = this.vm;

    vm.filedata(file("cube.gcode", {display: "Cube"}));
    vm.filament([
        {
            name: ko.observable("Tool 0"),
            data: ko.observable({length: 1000, volume: 2.4})
        }
    ]);

    vm.onEventPrintStarted(lifecyclePayload());
    vm.onEventPrintPaused(lifecyclePayload({time: 60, progress: 10}));
    vm.onEventPrintDone(lifecyclePayload());
    vm.onEventPrintFailed(lifecyclePayload({reason: "error", time: 120}));
    vm.onEventPrintCancelled(lifecyclePayload({time: 180}));

    assert.deepEqual(
        this.notifications.map((n) => n.title),
        ["Print started", "Print paused", "Print done", "Print failed", "Print cancelled"]
    );
    assert.ok(
        this.notifications[0].text.includes("Cube"),
        "started toast carries the display name in-app"
    );
    assert.ok(
        this.notifications[0].text.includes("1.00m"),
        "started toast carries the filament estimate in-app"
    );
    assert.ok(
        this.notifications[2].text.includes("01:01:01"),
        "done toast carries the elapsed time"
    );
    assert.strictEqual(this.notifications[3].type, "error");
});

QUnit.test("lifecycle toasts are created while the tab is visible", function (assert) {
    const vm = this.vm;

    vm.onEventPrintStarted(lifecyclePayload());
    vm.onEventPrintDone(lifecyclePayload());
    vm.onEventPrintPaused(lifecyclePayload({progress: 10}));

    assert.deepEqual(
        this.notifications.map((n) => n.title),
        ["Print started", "Print done", "Print paused"],
        "in-app toasts are raised even while the user is looking at the UI"
    );
});

QUnit.test("lifecycle toasts are not duplicated on replay/reconnect", function (assert) {
    const vm = this.vm;
    const payload = lifecyclePayload();

    vm.onEventPrintDone(payload);
    vm.onEventPrintDone(payload);
    vm.onEventPrintDone(payload);
    assert.strictEqual(this.notifications.length, 1, "done raised once");

    // A cancel fires PrintCancelled and then PrintFailed(cancelled)
    // for the same job; that must still be a single toast.
    const cancelled = lifecyclePayload({time: 600});
    vm.onEventPrintCancelled(cancelled);
    vm.onEventPrintFailed(Object.assign({}, cancelled, {reason: "cancelled"}));
    assert.strictEqual(
        this.notifications.length,
        2,
        "cancelled/failed(cancelled) raised once"
    );
    assert.strictEqual(this.notifications[1].title, "Print cancelled");

    // A genuine failure is a different event and still toasts.
    vm.onEventPrintFailed(lifecyclePayload({reason: "error", time: 900}));
    assert.strictEqual(this.notifications.length, 3);
    assert.strictEqual(this.notifications[2].title, "Print failed");
});

QUnit.test(
    "a pause after a resume is a new notification, not a replay",
    function (assert) {
        const vm = this.vm;
        const payload = lifecyclePayload({time: 60, progress: 10});

        vm.onEventPrintPaused(payload);
        vm.onEventPrintPaused(payload);
        assert.strictEqual(this.notifications.length, 1);

        vm.onEventPrintResumed(payload);
        vm.onEventPrintPaused(payload);
        assert.strictEqual(this.notifications.length, 2);
    }
);

QUnit.test("lifecycle details escape file names", function (assert) {
    const vm = this.vm;

    vm.onEventPrintStarted({
        origin: "local",
        path: "folder/evil.gcode",
        name: "<img src=x onerror=alert(1)>.gcode"
    });
    vm.onEventPrintPaused();

    assert.strictEqual(this.notifications.length, 2);
    assert.ok(
        this.notifications[0].text.includes("&lt;img"),
        "file name is HTML-escaped in the toast text"
    );
    assert.notOk(
        this.notifications[0].text.includes("<img"),
        "no raw markup from the file name reaches the toast"
    );
    assert.strictEqual(
        this.notifications[1].title,
        "Print paused",
        "a payloadless event still toasts without throwing"
    );
});

QUnit.test("thumbnailLink uses the plate and needs thumbnail refs", function (assert) {
    const vm = this.vm;

    assert.strictEqual(vm.thumbnailLink(), false);

    vm.filedata(
        file("cube.gcode", {
            refs: {thumbnail: "http://example.com/thumb.png"}
        })
    );
    assert.strictEqual(vm.thumbnailLink(), "http://example.com/thumb.png?plate=1");

    vm.plate(2);
    assert.strictEqual(vm.thumbnailLink(), "http://example.com/thumb.png?plate=2");
});

QUnit.test("job data carries the completeness validation", function (assert) {
    const vm = this.vm;

    vm._processJobData({validation: {state: "incomplete", markers: []}});

    assert.deepEqual(vm.jobValidation(), {state: "incomplete", markers: []});
});

QUnit.test(
    "a failed validation refresh clears the previous validation",
    function (assert) {
        const vm = this.vm;
        const original = OctoPrint.job.get;
        vm.jobValidation({state: "incomplete", markers: []});

        OctoPrint.job.get = () => $.Deferred().reject().promise();
        try {
            vm.refreshJobValidation();
        } finally {
            OctoPrint.job.get = original;
        }

        assert.strictEqual(
            vm.jobValidation(),
            undefined,
            "stale validation from the previous file is cleared"
        );
    }
);

QUnit.test("print asks before forcing an incomplete file", function (assert) {
    const vm = this.vm;
    jobStarts.length = 0;
    vm.settings.feature_printStartConfirmation = () => false;
    vm.jobValidation({state: "incomplete", markers: []});

    const original = window.showConfirmationDialog;
    let options;
    window.showConfirmationDialog = (o) => {
        options = o;
    };
    try {
        vm.print();
    } finally {
        window.showConfirmationDialog = original;
    }

    assert.ok(options, "the warning dialog is shown");
    assert.strictEqual(jobStarts.length, 0, "nothing starts before the answer");

    options.onproceed();

    assert.strictEqual(jobStarts.length, 1);
    assert.strictEqual(jobStarts[0].force, true, "the start is forced");
});

QUnit.test("print starts a complete file without forcing", function (assert) {
    const vm = this.vm;
    jobStarts.length = 0;
    vm.settings.feature_printStartConfirmation = () => false;
    vm.jobValidation({state: "ok", markers: ["M84"]});

    vm.print();

    assert.strictEqual(jobStarts.length, 1);
    assert.notOk(jobStarts[0].force, "a complete file is not forced");
});

QUnit.test("print does not gate an unverifiable file", function (assert) {
    const vm = this.vm;
    jobStarts.length = 0;
    vm.settings.feature_printStartConfirmation = () => false;
    vm.jobValidation({state: "unverifiable", markers: []});

    vm.print();

    assert.strictEqual(jobStarts.length, 1);
    assert.notOk(jobStarts[0].force, "an unverifiable file starts normally");
});
