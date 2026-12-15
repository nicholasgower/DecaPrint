QUnit.module("TemperatureViewModel", {
    beforeEach: function () {
        const registration = OCTOPRINT_VIEWMODELS.find(
            (entry) => entry.construct.name === "TemperatureViewModel"
        );

        this.currentProfileData = ko.observable(undefined);
        this.settings = {
            temperature_profiles: ko.observableArray([]),
            temperature_cutoff: ko.observable(undefined),
            temperature_sendAutomatically: ko.observable(false),
            temperature_sendAutomaticallyAfter: ko.observable(0),
            feature_fanSpeed: ko.observable(false),
            settings: {
                appearance: {showFahrenheitAlso: ko.observable(false)}
            },
            printerProfiles: {
                currentProfileData: this.currentProfileData
            }
        };
        this.connection = {
            currentConnectorCapabilities: ko.observable({})
        };

        this.vm = new registration.construct([
            {hasPermission: () => true},
            this.settings,
            {permissions: {}},
            {isOperational: ko.observable(false)},
            this.connection
        ]);

        printerCommands.length = 0;
    }
});

// printer profiles expose observables for the values the viewmodel subscribes to
function profile(opts) {
    opts = opts || {};
    return {
        extruder: {
            count: ko.observable(opts.extruders === undefined ? 1 : opts.extruders),
            sharedNozzle: ko.observable(!!opts.sharedNozzle)
        },
        heatedBed: ko.observable(opts.heatedBed === undefined ? true : opts.heatedBed),
        heatedChamber: ko.observable(!!opts.heatedChamber)
    };
}

function prepare(context, opts) {
    context.currentProfileData(profile(opts));
    return context.vm;
}

function state(opts) {
    return {
        text: "Operational",
        flags: Object.assign(
            {
                closedOrError: false,
                operational: true,
                paused: false,
                printing: false,
                cancelling: false,
                pausing: false,
                error: false,
                ready: true,
                loading: false,
                sdReady: true
            },
            opts || {}
        )
    };
}

QUnit.test("profileText renders heater and profile values", function (assert) {
    const vm = this.vm;
    const tool = {key: () => "tool0"};

    assert.strictEqual(
        vm.profileText(vm.bedTemp, {name: "PLA", bed: 60}),
        "Set PLA (60°C)"
    );
    assert.strictEqual(
        vm.profileText(vm.bedTemp, {name: "Off", bed: 0}),
        "Set Off (Off)"
    );
    assert.strictEqual(
        vm.profileText(tool, {name: "PETG", extruder: 230}),
        "Set PETG (230°C)"
    );
});

QUnit.test("profileText for all heaters follows the profile", function (assert) {
    const vm = this.vm;

    vm.hasChamber(false);
    assert.strictEqual(
        vm.profileText("all", {name: "PLA", extruder: 200, bed: 60}),
        "Set PLA (Tool: 200°C/Bed: 60°C)"
    );

    vm.hasChamber(true);
    assert.strictEqual(
        vm.profileText("all", {name: "PLA", extruder: 200, bed: 60, chamber: 40}),
        "Set PLA (Tool: 200°C/Bed: 60°C/Chamber: 40°C)"
    );
});

QUnit.test("tools and heater options follow the printer profile", function (assert) {
    const vm = prepare(this, {extruders: 2, heatedBed: true});

    assert.strictEqual(vm.tools().length, 2);
    assert.strictEqual(vm.tools()[1].key(), "tool1");
    assert.ok(vm.heaterOptions().tool1, "tool1 heater");
});

QUnit.test("a shared nozzle keeps a single unnamed tool", function (assert) {
    const vm = prepare(this, {
        extruders: 2,
        sharedNozzle: true,
        heatedBed: false
    });

    assert.strictEqual(vm.tools().length, 1);
    assert.notOk(vm.hasBed());
});

QUnit.test("visible follows tools and bed", function (assert) {
    const vm = prepare(this, {extruders: 0, heatedBed: false});
    assert.notOk(vm.visible(), "no tools and no bed");

    this.currentProfileData(profile({extruders: 1, heatedBed: false}));
    assert.ok(vm.visible(), "a tool makes the tab visible");
});

QUnit.test("temperature data updates tools, bed and chamber", function (assert) {
    const vm = prepare(this, {extruders: 1, heatedBed: true, heatedChamber: true});

    vm.fromCurrentData({
        state: state(),
        temps: [
            {
                time: 1,
                tool0: {actual: 200.5, target: 200},
                bed: {actual: 60, target: 60},
                chamber: {actual: 40, target: 45}
            }
        ],
        offsets: {tool0: 1, bed: 2, chamber: 3}
    });

    assert.strictEqual(vm.tools()[0].actual(), 200.5);
    assert.strictEqual(vm.tools()[0].target(), 200);
    assert.strictEqual(vm.bedTemp.actual(), 60);
    assert.strictEqual(vm.chamberTemp.actual(), 40);
});

QUnit.test("missing temperature and offset values are reset to zero", function (assert) {
    const vm = prepare(this, {extruders: 1, heatedBed: true, heatedChamber: true});

    vm.fromCurrentData({
        state: state(),
        temps: [{time: 1, tool0: {actual: 200, target: 200}}],
        offsets: {}
    });
    vm.fromCurrentData({
        state: state(),
        temps: [{time: 2, tool0: {actual: 201, target: 205}}],
        offsets: {}
    });

    assert.strictEqual(vm.tools()[0].actual(), 201);
    assert.strictEqual(vm.bedTemp.target(), 0);
    assert.strictEqual(vm.chamberTemp.offset(), 0);
});

QUnit.test("new target validation bounds", function (assert) {
    const tool = prepare(this, {}).tools()[0];

    tool.newTarget(999);
    assert.ok(tool.newTargetValid(), "999 is a valid target");
    tool.newTarget(1000);
    assert.notOk(tool.newTargetValid(), "1000 is out of range");
});

QUnit.test("new offset validation bounds", function (assert) {
    const tool = prepare(this, {}).tools()[0];

    tool.newOffset(50);
    assert.ok(tool.newOffsetValid(), "50 is a valid offset");
    tool.newOffset(-50);
    assert.ok(tool.newOffsetValid(), "-50 is a valid offset");
    tool.newOffset(60);
    assert.notOk(tool.newOffsetValid(), "60 is out of range");
    tool.newOffset(-60);
    assert.notOk(tool.newOffsetValid(), "-60 is out of range");
    tool.newOffset("nope");
    assert.notOk(tool.newOffsetValid(), "non-numeric input is invalid");
});

QUnit.test("setTarget sends the value to the right heater", function (assert) {
    const vm = prepare(this, {extruders: 1, heatedBed: true, heatedChamber: true});
    const tool = vm.tools()[0];

    tool.newTarget("215");
    vm.setTarget(tool);
    assert.deepEqual(printerCommands, [["tool", {tool0: 215}]]);
    assert.strictEqual(tool.target(), 215);
    assert.strictEqual(tool.newTarget(), "", "the input is cleared after success");

    vm.bedTemp.newTarget(60);
    vm.setTarget(vm.bedTemp);
    assert.deepEqual(printerCommands[1], ["bed", 60]);
});

QUnit.test("setTarget rejects empty and out of range values", function (assert) {
    const vm = prepare(this, {});
    let succeeded = false;

    vm.bedTemp.newTarget("");
    vm.setTarget(vm.bedTemp).done(() => (succeeded = true));
    assert.notOk(succeeded, "a blank target is rejected");

    vm.setTargetToValue(vm.bedTemp, 1000).done(() => (succeeded = true));
    assert.notOk(succeeded, "an out of range target is rejected");
    assert.deepEqual(printerCommands, [], "nothing was sent");
});

QUnit.test("increment and decrement keep the target in range", function (assert) {
    const vm = prepare(this, {});
    const tool = vm.tools()[0];

    tool.target(200);
    tool.newTarget("");
    vm.incrementTarget(tool);
    assert.strictEqual(tool.newTarget(), 201, "an empty input starts at the target");

    tool.newTarget(1000);
    vm.incrementTarget(tool);
    assert.strictEqual(tool.newTarget(), 1000, "does not go beyond 1000");

    tool.newTarget(0);
    vm.decrementTarget(tool);
    assert.strictEqual(tool.newTarget(), 0, "does not go below 0");
});

QUnit.test("offset increments stay within minus and plus 50", function (assert) {
    const vm = this.vm;

    vm.changingOffset.offset(10);
    vm.changingOffset.newOffset("");
    vm.incrementChangeOffset();
    assert.strictEqual(vm.changingOffset.newOffset(), 11);

    vm.changingOffset.newOffset(50);
    vm.incrementChangeOffset();
    assert.strictEqual(vm.changingOffset.newOffset(), 50);

    vm.changingOffset.newOffset(-50);
    vm.decrementChangeOffset();
    assert.strictEqual(vm.changingOffset.newOffset(), -50);

    vm.deleteChangeOffset();
    assert.strictEqual(vm.changingOffset.newOffset(), 0);
});

QUnit.test("setTargetFromProfile picks the heater's profile value", function (assert) {
    const vm = prepare(this, {extruders: 1, heatedBed: true, heatedChamber: true});
    const tool = vm.tools()[0];
    let succeeded = false;

    vm.setTargetFromProfile(vm.bedTemp, {bed: 60});
    vm.setTargetFromProfile(tool, {extruder: 210});
    vm.setTargetFromProfile(vm.chamberTemp, {chamber: 50});
    assert.deepEqual(printerCommands, [
        ["bed", 60],
        ["tool", {tool0: 210}],
        ["chamber", 50]
    ]);

    vm.setTargetFromProfile(tool, {bed: 60});
    assert.deepEqual(
        printerCommands[3],
        ["tool", {tool0: 0}],
        "a profile without an extruder value switches the tool off"
    );

    vm.setTargetFromProfile(vm.bedTemp, undefined).done(() => (succeeded = true));
    assert.notOk(succeeded, "no profile is rejected");
});

QUnit.test("setTargetsToZero switches off every heater", function (assert) {
    const vm = prepare(this, {extruders: 2, heatedBed: true, heatedChamber: true});

    vm.setTargetsToZero();

    assert.deepEqual(printerCommands, [
        ["bed", 0],
        ["chamber", 0],
        ["tool", {tool0: 0}],
        ["tool", {tool1: 0}]
    ]);
});

QUnit.test("offsets are sent for tool, bed and chamber", function (assert) {
    const vm = prepare(this, {extruders: 1, heatedBed: true, heatedChamber: true});
    const tool = vm.tools()[0];
    let succeeded = false;

    tool.newOffset(3);
    vm.setOffset(tool);
    assert.deepEqual(printerCommands[0], ["toolOffset", {tool0: 3}]);
    assert.strictEqual(tool.newOffset(), "", "the input is cleared after success");

    vm.bedTemp.newOffset(-2);
    vm.setOffset(vm.bedTemp);
    assert.deepEqual(printerCommands[1], ["bedOffset", -2]);

    vm.setOffsetToValue(vm.bedTemp, 51).done(() => (succeeded = true));
    assert.notOk(succeeded, "an out of range offset is rejected");
});

QUnit.test("enableOffsetSupport follows the connector capabilities", function (assert) {
    const vm = this.vm;

    assert.notOk(vm.enableOffsetSupport(), "no capabilities");

    this.connection.currentConnectorCapabilities({temperature_offsets: true});
    assert.ok(vm.enableOffsetSupport(), "offsets supported");
});

function enableFanSpeed(context) {
    context.settings.feature_fanSpeed(true);
}

function feedFanData(vm) {
    const fanState = state();
    fanState.fanSpeed = 80;
    vm._processStateData(fanState);
    vm.temperatures = vm._processTemperatureData(
        1000,
        [
            {
                time: 999,
                tool0: {actual: 200, target: 200},
                fanSpeed: 80
            },
            {
                time: 1000,
                tool0: {actual: 201, target: 200},
                fanSpeed: 0
            }
        ],
        vm.temperatures
    );
}

QUnit.test("fan speed feature is disabled by default", function (assert) {
    const vm = prepare(this, {extruders: 1, heatedBed: true});

    assert.notOk(vm.fanSpeedEnabled(), "feature is off by default");
    vm.showFanSpeed(true);

    feedFanData(vm);
    assert.strictEqual(vm.currentFanSpeed(), null, "state is ignored");
    assert.notOk(
        vm.temperatures.hasOwnProperty("fanSpeed"),
        "history points are ignored"
    );
    const plotInfo = vm._getPlotInfo();
    assert.notOk(plotInfo.fanAxis, "no fan axis while the feature is disabled");
    assert.notOk(
        plotInfo.data.some((series) => series.fanSpeed),
        "no fan series while the feature is disabled"
    );
});

QUnit.test("fan speed is off by default and hidden without data", function (assert) {
    enableFanSpeed(this);
    const vm = prepare(this, {extruders: 1, heatedBed: true});

    assert.notOk(vm.showFanSpeed(), "fan series is off by default");

    feedFanData(vm);
    assert.strictEqual(vm.currentFanSpeed(), 80, "current fan speed from state");

    let plotInfo = vm._getPlotInfo();
    assert.notOk(plotInfo.fanAxis, "no fan axis while disabled");
    assert.notOk(
        plotInfo.data.some((series) => series.fanSpeed),
        "no fan series while disabled"
    );

    vm.temperatures = vm._processTemperatureData(
        1000,
        [{time: 1000, tool0: {actual: 200, target: 200}}],
        {}
    );
    vm.toggleFanSpeed();
    plotInfo = vm._getPlotInfo();
    assert.ok(vm.showFanSpeed(), "toggle enables the fan series");
    assert.notOk(plotInfo.fanAxis, "no fan axis without fan data");
    assert.notOk(
        plotInfo.data.some((series) => series.fanSpeed),
        "empty fan data does not add a series"
    );
});

QUnit.test("fan series uses its own axis with percent values", function (assert) {
    enableFanSpeed(this);
    const vm = prepare(this, {extruders: 1, heatedBed: true});
    feedFanData(vm);
    vm.toggleFanSpeed();

    const plotInfo = vm._getPlotInfo();
    assert.ok(plotInfo.fanAxis, "fan axis requested");

    const fanSeries = plotInfo.data[plotInfo.data.length - 1];
    assert.ok(fanSeries.fanSpeed, "fan series flagged");
    assert.strictEqual(fanSeries.yaxis, 2, "fan series on the second y-axis");
    assert.ok(
        fanSeries.label.indexOf("Fan (set): 80%") === 0,
        "fan legend label: " + fanSeries.label
    );
    assert.deepEqual(
        fanSeries.data.map((point) => point[1]),
        [80, 0],
        "fan points converted"
    );
    assert.deepEqual(
        plotInfo.max,
        [310 / 1.1, 201, 0],
        "fan values do not raise the temperature maximum"
    );
});

QUnit.test(
    "fan speed state updates the current value and tolerates missing data",
    function (assert) {
        enableFanSpeed(this);
        const vm = prepare(this, {});

        const withFan = state();
        withFan.fanSpeed = 0;
        vm._processStateData(withFan);
        assert.strictEqual(vm.currentFanSpeed(), 0, "M107 state is 0 percent");

        vm._processStateData(state());
        assert.strictEqual(
            vm.currentFanSpeed(),
            0,
            "a state without fanSpeed leaves the value alone"
        );
    }
);

QUnit.test("fan preference loads from local storage", function (assert) {
    window.Modernizr.localstorage = true;
    try {
        localStorage.setItem("temperatureGraph.showFanSpeed", "true");
        const registration = OCTOPRINT_VIEWMODELS.find(
            (entry) => entry.construct.name === "TemperatureViewModel"
        );
        const vm = new registration.construct([
            {hasPermission: () => true},
            this.settings,
            {permissions: {}},
            {isOperational: ko.observable(false)},
            this.connection
        ]);
        assert.ok(vm.showFanSpeed(), "stored preference is loaded");
    } finally {
        localStorage.removeItem("temperatureGraph.showFanSpeed");
        window.Modernizr.localstorage = false;
    }
});

QUnit.test("fan legend label is formatted as a percent", function (assert) {
    const vm = prepare(this, {});
    const series = {fanSpeed: true, label: "Fan (set): -"};

    vm._replaceLegendLabel(4, series, 42);
    assert.strictEqual(series.label, "Fan (set): 42%");

    vm._replaceLegendLabel(4, series, undefined);
    assert.strictEqual(series.label, "Fan (set): -");
});

QUnit.test("getMaxTemp returns the highest actual or target", function (assert) {
    const vm = this.vm;

    assert.strictEqual(
        vm.getMaxTemp(
            [
                [0, 20],
                [1, 210]
            ],
            [[0, 200]]
        ),
        210
    );
    assert.strictEqual(vm.getMaxTemp([], []), 0);
});
