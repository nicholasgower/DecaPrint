QUnit.module("ConnectionViewModel", {
    beforeEach: function () {
        this.hasConnectionPermission = true;
        this.vm = makeVm(this);
        connectionCalls.length = 0;
        confirmations.length = 0;
        connectionResponse = undefined;

        $("#qunit-fixture").append(
            '<div id="connection_options_serial">' +
                '<input type="text" data-connection-parameter="port" value="VIRTUAL">' +
                '<select data-connection-parameter="baudrate">' +
                '<option value="250000" selected>250000</option>' +
                "</select>" +
                "</div>"
        );
    }
});

function makeVm(context) {
    const registration = OCTOPRINT_VIEWMODELS.find(
        (entry) => entry.construct.name === "ConnectionViewModel"
    );

    context.settingsCalls = [];
    const settings = {
        requestData: () => context.settingsCalls.push(["settings"]),
        printerProfiles: {
            requestData: () => context.settingsCalls.push(["printerProfiles"])
        }
    };
    const printerProfiles = {
        profiles: {items: ko.observableArray([])},
        currentProfile: ko.observable(undefined)
    };

    return new registration.construct([
        {hasPermission: () => context.hasConnectionPermission},
        settings,
        printerProfiles,
        {permissions: {CONNECTION: "CONNECTION"}}
    ]);
}

function response(opts) {
    opts = opts || {};
    const connectors = opts.connectors || [
        {connector: "serial", name: "Serial", parameters: {port: "VIRTUAL"}}
    ];
    return {
        current: {
            connector: opts.currentConnector,
            capabilities: opts.capabilities || {},
            parameters: opts.currentParameters || {},
            profile: opts.currentProfile
        },
        options: {
            connectors: connectors,
            preferredConnector: {
                connector: opts.preferredConnector || "serial",
                parameters: opts.preferredParameters || {}
            },
            profiles: opts.profiles || [],
            preferredProfile: opts.preferredProfile
        }
    };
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

QUnit.test("buttonText follows the connection state", function (assert) {
    const vm = this.vm;

    assert.strictEqual(vm.buttonText(), "Disconnect");
    vm.isErrorOrClosed(true);
    assert.strictEqual(vm.buttonText(), "Connect");
});

QUnit.test("enableConnect needs validated or disconnected parameters", function (assert) {
    const vm = this.vm;

    vm.connectionParametersValidated(true);
    vm.isErrorOrClosed(true);
    assert.ok(vm.enableConnect());

    vm.connectionParametersValidated(false);
    assert.notOk(vm.enableConnect(), "validation failed while disconnected");

    vm.isErrorOrClosed(false);
    assert.ok(vm.enableConnect(), "a connection is always allowed to disconnect");
});

QUnit.test("save and autoconnect depend on a validated disconnection", function (assert) {
    const vm = this.vm;

    vm.connectionParametersValidated(true);
    vm.isErrorOrClosed(true);
    assert.ok(vm.enableSaveSettings());

    vm.saveSettings(true);
    assert.ok(vm.enableAutoConnect());
    vm.saveSettings(false);
    assert.notOk(vm.enableAutoConnect(), "autoconnect needs the save flag");

    vm.isErrorOrClosed(false);
    assert.notOk(vm.enableSaveSettings(), "settings cannot be saved while connected");
});

QUnit.test("fromResponse resolves the preferred connector name", function (assert) {
    const vm = this.vm;

    vm.fromResponse(response({preferredConnector: "serial"}));
    assert.strictEqual(vm.preferredConnectorName(), "Serial");

    vm.fromResponse(response({preferredConnector: "unknown"}));
    assert.strictEqual(vm.preferredConnectorName(), "<code>unknown</code>");
});

QUnit.test("fromResponse falls back to raw preferred parameters", function (assert) {
    const vm = this.vm;

    vm.fromResponse(
        response({
            preferredConnector: "serial",
            preferredParameters: {port: "VIRTUAL", baudrate: 250000}
        })
    );

    assert.deepEqual(vm.preferredConnectorParameters(), [
        '<code>port</code>: <code>"VIRTUAL"</code>',
        "<code>baudrate</code>: <code>250000</code>"
    ]);
});

QUnit.test("fromResponse prefers rendered connector parameters", function (assert) {
    const vm = this.vm;
    vm.allViewModels = [
        {
            onRenderParametersForConnector: () => [
                {name: "Port", value: "VIRTUAL"},
                {name: "Incomplete"}
            ]
        }
    ];

    vm.fromResponse(
        response({
            preferredConnector: "serial",
            preferredParameters: {port: "VIRTUAL"}
        })
    );

    assert.deepEqual(vm.preferredConnectorParameters(), ["Port: VIRTUAL"]);
});

QUnit.test("fromResponse selects the connector and its capabilities", function (assert) {
    const vm = this.vm;

    vm.fromResponse(
        response({
            currentConnector: "serial",
            capabilities: {temperature_offsets: true}
        })
    );
    assert.strictEqual(vm.selectedConnector(), "serial");
    assert.ok(vm.currentConnectorCapabilities().temperature_offsets);

    vm.fromResponse(response({currentConnector: "unknown"}));
    assert.strictEqual(
        vm.selectedConnector(),
        "serial",
        "falls back to the last connector"
    );
});

QUnit.test(
    "fromResponse falls back to the preferred or first connector",
    function (assert) {
        const connectors = [
            {connector: "serial", name: "Serial", parameters: {}},
            {connector: "other", name: "Other", parameters: {}}
        ];

        const preferredVm = makeVm(this);
        preferredVm.fromResponse(
            response({connectors: connectors, preferredConnector: "other"})
        );
        assert.strictEqual(preferredVm.selectedConnector(), "other");

        const firstVm = makeVm(this);
        firstVm.fromResponse(
            response({connectors: connectors, preferredConnector: "missing"})
        );
        assert.strictEqual(firstVm.selectedConnector(), "serial");
    }
);

QUnit.test(
    "fromResponse clears the save flags and updates the timestamp",
    function (assert) {
        const vm = this.vm;
        vm.saveSettings(true);
        vm.autoconnect(true);

        vm.fromResponse(response({}));

        assert.notOk(vm.saveSettings());
        assert.notOk(vm.autoconnect());
        assert.strictEqual(typeof vm.connectionOptionsLastUpdated(), "number");
    }
);

QUnit.test("fromResponse keeps a valid printer profile selection", function (assert) {
    const vm = this.vm;

    vm.fromResponse(response({profiles: ["default", "other"], currentProfile: "other"}));
    assert.strictEqual(vm.currentProfile(), "other");

    vm.fromResponse(
        response({profiles: ["default", "other"], currentProfile: "default"})
    );
    assert.strictEqual(
        vm.currentProfile(),
        "other",
        "does not override an existing selection"
    );

    const preferredVm = makeVm(this);
    preferredVm.fromResponse(
        response({
            profiles: ["default"],
            currentProfile: "unknown",
            preferredProfile: "default"
        })
    );
    assert.strictEqual(preferredVm.currentProfile(), "default");
});

QUnit.test(
    "_processStateData maps flags and reacts to operational changes",
    function (assert) {
        const vm = this.vm;
        let changes = 0;
        vm._startupComplete = true;
        vm.openOrCloseOnStateChange = () => changes++;

        vm.fromCurrentData({state: state({printing: true})});
        assert.ok(vm.isOperational());
        assert.ok(vm.isPrinting());
        assert.strictEqual(changes, 1, "opening on the first operational state");

        vm.fromCurrentData({state: state({printing: true})});
        assert.strictEqual(changes, 1, "no change, no toggle");

        vm.fromCurrentData({
            state: state({closedOrError: true, operational: false, ready: false})
        });
        assert.notOk(vm.isOperational());
        assert.ok(vm.isErrorOrClosed());
        assert.strictEqual(changes, 2);
    }
);

QUnit.test("connect sends the form parameters when disconnected", function (assert) {
    const vm = this.vm;
    vm.isErrorOrClosed(true);
    vm.selectedConnector("serial");
    vm.currentProfile("default");
    vm.autoconnect(true);
    vm.saveSettings(true);
    connectionCalls.length = 0;

    vm.connect();

    assert.deepEqual(connectionCalls[0], [
        "connect",
        {
            connector: "serial",
            parameters: {port: "VIRTUAL", baudrate: "250000"},
            printerProfile: "default",
            autoconnect: true,
            save: true
        }
    ]);
    assert.notOk(vm.autoconnect(), "autoconnect is consumed");
    assert.notOk(vm.saveSettings(), "save is consumed");
    assert.deepEqual(this.settingsCalls, [["settings"], ["printerProfiles"]]);
});

QUnit.test("connect disconnects without a confirmation when idle", function (assert) {
    const vm = this.vm;
    vm.isErrorOrClosed(false);
    vm.isPrinting(false);
    vm.isPaused(false);
    connectionCalls.length = 0;

    vm.connect();

    assert.deepEqual(
        connectionCalls.map((call) => call[0]),
        ["getSettings", "disconnect"]
    );
    assert.deepEqual(confirmations, []);
});

QUnit.test("connect asks before disconnecting during a print", function (assert) {
    const vm = this.vm;
    vm.isErrorOrClosed(false);
    vm.isPrinting(true);
    connectionCalls.length = 0;

    vm.connect();
    assert.deepEqual(connectionCalls, [], "nothing is sent before the confirmation");
    assert.strictEqual(confirmations.length, 1);

    confirmations[0].onproceed();
    assert.deepEqual(
        connectionCalls.map((call) => call[0]),
        ["getSettings", "disconnect"]
    );
});

QUnit.test("requestData needs the connection permission", function (assert) {
    const vm = this.vm;
    this.hasConnectionPermission = false;
    vm.requestData();
    assert.deepEqual(connectionCalls, []);

    this.hasConnectionPermission = true;
    connectionResponse = response({preferredConnector: "serial"});
    vm.requestData();

    assert.deepEqual(
        connectionCalls.map((call) => call[0]),
        ["getSettings"]
    );
    assert.strictEqual(vm.preferredConnectorName(), "Serial");
});
