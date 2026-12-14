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
        this.vm = new registration.construct([
            this.loginState,
            this.settings,
            this.access
        ]);
    }
});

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

QUnit.test("a job without progress clears the progress", function (assert) {
    const vm = this.vm;
    vm.progress(50);

    vm.fromCurrentData({
        progress: {completion: null, filepos: null}
    });

    assert.strictEqual(vm.progress(), undefined);
    assert.strictEqual(vm.filepos(), null);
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
