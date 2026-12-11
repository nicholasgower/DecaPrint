QUnit.module("PrintersViewModel", {
    beforeEach: function () {
        window.localStorage.removeItem("selectedPrinterId");
        window.sentMessages = [];
        const registration = OCTOPRINT_VIEWMODELS.find(
            (entry) => entry.construct.name === "PrintersViewModel"
        );
        this.vm = new registration.construct([]);
    }
});

QUnit.test("loads printers and selects the default", function (assert) {
    const vm = this.vm;

    assert.strictEqual(vm.printers().length, 2);
    assert.ok(vm.hasMultiplePrinters());
    assert.strictEqual(vm.getSelectedPrinterId(), "default");
});

QUnit.test("subscribes to state for all printers", function (assert) {
    const last = window.sentMessages[window.sentMessages.length - 1];

    assert.strictEqual(last.type, "subscribe");
    assert.deepEqual(last.payload.state.printers, ["default", "prusa-1"]);
    assert.strictEqual(last.payload.plugins, true);
    assert.strictEqual(last.payload.events, true);
});

QUnit.test("tracks per-printer contexts independently", function (assert) {
    const vm = this.vm;

    vm.fromCurrentData({
        printer_id: "prusa-1",
        state: {text: "Printing", flags: {printing: true, paused: false}},
        progress: {completion: 42},
        job: {file: {display: "benchy.gcode"}},
        busyFiles: [{origin: "local", path: "benchy.gcode"}]
    });
    vm.fromCurrentData({
        state: {text: "Operational", flags: {printing: false, paused: false}},
        progress: {completion: undefined},
        job: {file: {}}
    });

    assert.strictEqual(vm.contextFor("prusa-1").stateText(), "Printing");
    assert.strictEqual(vm.contextFor("prusa-1").progress(), 42);
    assert.strictEqual(vm.contextFor("prusa-1").filename(), "benchy.gcode");
    assert.strictEqual(vm.contextFor("default").stateText(), "Operational");
    assert.deepEqual(vm.allBusyFiles(), [
        {origin: "local", path: "benchy.gcode"}
    ]);
});

QUnit.test("selecting a printer persists and forces a resend", function (assert) {
    const vm = this.vm;
    const before = window.sentMessages.length;

    vm.selectPrinter("prusa-1");

    assert.strictEqual(vm.getSelectedPrinterId(), "prusa-1");
    assert.strictEqual(
        window.localStorage.getItem("selectedPrinterId"),
        "prusa-1"
    );
    assert.ok(window.sentMessages.length > before);
    const last = window.sentMessages[window.sentMessages.length - 1];
    assert.ok(last.payload.state.resend > 0);
});
