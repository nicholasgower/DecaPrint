QUnit.module("ControlViewModel", {
    beforeEach: function () {
        const registration = OCTOPRINT_VIEWMODELS.find(
            (entry) => entry.construct.name === "ControlViewModel"
        );

        this.currentProfileData = ko.observable(undefined);
        this.context = {allowed: true, keyboard: true};
        this.settings = {
            feature_keyboardControl: ko.observable(true),
            printerProfiles: {currentProfileData: this.currentProfileData},
            settings: {
                controls: ko.observableArray([]),
                firstRequest: $.Deferred().resolve()
            }
        };
        this.loginState = {
            hasPermission: () => this.context.allowed
        };
        this.access = {permissions: {CONTROL: "CONTROL"}};

        this.vm = new registration.construct([
            this.loginState,
            this.settings,
            this.access
        ]);

        printerCommands.length = 0;
        customCommands.length = 0;
    }
});

function profile(opts) {
    opts = opts || {};
    const axes = {};
    ["x", "y", "z", "e"].forEach((axis) => {
        axes[axis] = {
            inverted: ko.observable(!!(opts.inverted || []).includes(axis))
        };
    });
    return {
        extruder: {
            count: ko.observable(opts.extruders === undefined ? 1 : opts.extruders),
            defaultExtrusionLength: ko.observable(
                opts.extrusion === undefined ? 5 : opts.extrusion
            )
        },
        axes: axes
    };
}

function prepare(context, opts) {
    context.currentProfileData(profile(opts));
    return context.vm;
}

QUnit.test("tool entries follow the extruder count", function (assert) {
    const vm = prepare(this, {extruders: 3, extrusion: 7});

    assert.strictEqual(vm.tools().length, 3);
    assert.strictEqual(vm.tools()[0].name(), "Tool 0");
    assert.strictEqual(vm.tools()[2].key(), "tool2");
    assert.strictEqual(vm.extrusionAmount(), 7);

    this.currentProfileData(profile({extruders: 1}));
    assert.strictEqual(vm.tools().length, 1);
    assert.strictEqual(vm.tools()[0].name(), "Hotend");
    assert.strictEqual(vm.tools()[0].key(), "tool0");

    this.currentProfileData(profile({extruders: 0}));
    assert.strictEqual(vm.tools().length, 0);
});

QUnit.test("jog commands carry distance and axis inversion", function (assert) {
    const vm = prepare(this, {inverted: ["x"]});

    vm.distance(10);
    vm.sendJogCommand("x", 1);
    vm.sendJogCommand("y", 1);
    vm.sendJogCommand("z", -1, 2);

    assert.deepEqual(printerCommands, [
        ["jog", {x: -10}],
        ["jog", {y: 10}],
        ["jog", {z: -2}]
    ]);
});

QUnit.test("home commands name the axis", function (assert) {
    const vm = this.vm;

    vm.sendHomeCommand("x");
    vm.sendHomeCommand("all");

    assert.deepEqual(printerCommands, [
        ["home", "x"],
        ["home", "all"]
    ]);
});

QUnit.test("feed rate and flow rate are parsed and cleared", function (assert) {
    const vm = this.vm;

    vm.feedRate("120");
    vm.sendFeedRateCommand();
    assert.deepEqual(printerCommands[0], ["feedrate", 120]);
    assert.strictEqual(vm.feedRate(), undefined, "the feed rate input is cleared");
    assert.notOk(vm.feedRateBusy(), "no longer busy");

    vm.feedRate(undefined);
    vm.sendFeedRateCommand();
    assert.strictEqual(printerCommands.length, 1, "an empty feed rate sends nothing");

    vm.flowRate("95");
    vm.sendFlowRateCommand();
    assert.deepEqual(printerCommands[1], ["flowrate", 95]);
    assert.strictEqual(vm.flowRate(), undefined);
});

QUnit.test("extrude and retract use the extrusion amount", function (assert) {
    const vm = prepare(this, {extrusion: 2.5});

    vm.sendExtrudeCommand();
    vm.sendRetractCommand();

    assert.deepEqual(printerCommands, [
        ["extrude", 2.5],
        ["extrude", -2.5]
    ]);
});

QUnit.test("selecting a tool needs a key", function (assert) {
    const vm = this.vm;

    vm.sendSelectToolCommand({key: () => "tool1"});
    vm.sendSelectToolCommand({key: () => undefined});
    vm.sendSelectToolCommand(undefined);

    assert.deepEqual(printerCommands, [["selectTool", "tool1"]]);
});

QUnit.test("custom commands send commands and inputs", function (assert) {
    const vm = this.vm;
    const value = ko.observable(42);

    vm.sendCustomCommand({
        command: "M117",
        input: [{parameter: "value", value: value}, {parameter: "ignored"}]
    });
    vm.sendCustomCommand({commands: ["G28", "G1"], input: []});

    assert.deepEqual(customCommands, [
        ["gcode", ["M117"], {value: 42}],
        ["gcode", ["G28", "G1"], {}]
    ]);
});

QUnit.test("custom scripts pass context and inputs", function (assert) {
    const vm = this.vm;

    vm.sendCustomCommand({
        script: "start",
        context: {printer: "test"},
        input: [{parameter: "speed", value: ko.observable(50)}]
    });

    assert.deepEqual(customCommands, [
        ["script", "start", {printer: "test"}, {speed: 50}]
    ]);
});

QUnit.test("display mode and row css follow the control shape", function (assert) {
    const vm = this.vm;

    assert.strictEqual(
        vm.displayMode({children: []}),
        "customControls_containerTemplate_nameless"
    );
    assert.strictEqual(
        vm.displayMode({children: [], name: "Group"}),
        "customControls_containerTemplate_collapsable"
    );
    assert.strictEqual(
        vm.displayMode({command: "M117"}),
        "customControls_controlTemplate"
    );
    assert.strictEqual(vm.rowCss({width: 4, offset: 2}), "span4 offset2");
    assert.strictEqual(vm.rowCss({}), "span2 ");
});

QUnit.test("processing a control normalises sliders and children", function (assert) {
    const vm = this.vm;

    const container = vm._processControl({
        children: [{command: "M117"}],
        input: [
            {slider: {min: "10", max: "20"}, default: "30"},
            {slider: {}, default: "7"},
            {default: "plain"}
        ]
    });

    assert.strictEqual(container.layout, "vertical", "the layout is defaulted");
    assert.strictEqual(container.collapsed, false, "collapsed is defaulted");
    assert.ok(ko.isObservable(container.children), "children become an observable");
    assert.strictEqual(container.input[0].slider.min, 10);
    assert.strictEqual(container.input[0].slider.max, 20);
    assert.strictEqual(
        container.input[0].value(),
        20,
        "an out of range default is clamped to the bound"
    );
    assert.strictEqual(container.input[1].slider.min, 0);
    assert.strictEqual(container.input[1].slider.max, 255);
    assert.strictEqual(container.input[1].value(), 7);
    assert.strictEqual(container.input[2].slider, false);
    assert.strictEqual(container.input[2].value(), "plain");
    assert.strictEqual(vm._processControl(container), container, "already processed");
});

QUnit.test("keyboard control needs permission and an idle printer", function (assert) {
    const vm = this.vm;

    assert.notOk(vm.keycontrolPossible(), "not operational yet");

    vm.isOperational(true);
    assert.ok(vm.keycontrolPossible(), "permission, setting and operational");
    assert.ok(vm.showKeycontrols(), "the help is shown with the key controls");

    vm.isPrinting(true);
    assert.notOk(vm.keycontrolPossible(), "printing disables key controls");

    vm.isPrinting(false);
    $.browser.mobile = true;
    assert.notOk(vm.keycontrolPossible(), "mobile devices have no key controls");
    $.browser.mobile = false;

    this.settings.feature_keyboardControl(false);
    assert.notOk(vm.keycontrolPossible(), "the feature can be switched off");

    this.settings.feature_keyboardControl(true);
    this.context.allowed = false;
    assert.notOk(vm.keycontrolPossible(), "the permission is required");
});

QUnit.test("stripDistanceDecimal removes the decimal separator", function (assert) {
    const vm = this.vm;

    assert.strictEqual(vm.stripDistanceDecimal(0.1), "01");
    assert.strictEqual(vm.stripDistanceDecimal(100), "100");
});

QUnit.test(
    "webcam visibility follows the host tab and the browser tab",
    function (assert) {
        const vm = this.vm;
        const events = [];

        const target = {
            id: "webcam",
            closest: (selector) =>
                selector === "#tabs_content > .tab-pane" ? {id: "control"} : null
        };

        vm._dispatchWebcamVisibilityChange = (webcam, visible) => {
            events.push([webcam.id, visible]);
        };
        vm._webcamTargets = [target];
        vm._webcamVisibility = new WeakMap();
        vm._visibleWebcam = target;
        vm._currentTab = "#control";
        vm._browserTabVisible = true;

        vm._updateWebcamVisibility();
        assert.deepEqual(events, [["webcam", true]], "the stream starts on its tab");

        vm.onTabChange("#temp");
        assert.deepEqual(events[1], ["webcam", false], "leaving the tab unloads it");

        vm.onTabChange("#control");
        assert.deepEqual(events[2], ["webcam", true], "returning reloads it");

        vm.onBrowserTabVisibilityChange(false);
        assert.deepEqual(events[3], ["webcam", false], "a hidden browser tab unloads it");

        vm.onBrowserTabVisibilityChange(true);
        assert.deepEqual(events[4], ["webcam", true], "a visible browser tab reloads it");

        vm.onTabChange("#control");
        vm.onBrowserTabVisibilityChange(true);
        assert.strictEqual(events.length, 5, "unchanged visibility is not re-dispatched");
    }
);

QUnit.test("a webcam outside of the main tabs ignores the active tab", function (assert) {
    const vm = this.vm;
    const events = [];
    const target = {id: "relocated", closest: () => null};

    vm._dispatchWebcamVisibilityChange = (webcam, visible) => {
        events.push([webcam.id, visible]);
    };
    vm._webcamTargets = [target];
    vm._webcamVisibility = new WeakMap();
    vm._visibleWebcam = target;
    vm._currentTab = "#temp";
    vm._browserTabVisible = true;

    vm._updateWebcamVisibility();
    assert.deepEqual(events, [["relocated", true]], "it streams on any tab");

    vm.onTabChange("#control");
    vm.onTabChange("#term");
    assert.strictEqual(events.length, 1, "switching tabs does not restart the stream");

    vm.onBrowserTabVisibilityChange(false);
    assert.deepEqual(events[1], ["relocated", false], "a hidden browser tab unloads it");

    vm.onBrowserTabVisibilityChange(true);
    assert.deepEqual(events[2], ["relocated", true], "a visible browser tab reloads it");
});
