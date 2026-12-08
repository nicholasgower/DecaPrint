QUnit.module("SystemViewModel", {
    beforeEach: function () {
        const registration = OCTOPRINT_VIEWMODELS.find(
            (entry) => entry.construct.name === "SystemViewModel"
        );

        this.allowed = true;
        this.reauthCalls = 0;
        const self = this;
        this.loginState = {
            hasPermission: () => self.allowed,
            reauthenticateIfNecessary: (callback) => {
                self.reauthCalls++;
                callback();
                return $.Deferred().resolve().promise();
            }
        };
        this.access = {permissions: {SYSTEM: "SYSTEM"}};

        this.vm = new registration.construct([this.loginState, this.access]);

        systemCalls.length = 0;
        notices.length = 0;
        confirmations.length = 0;
        window.executeDeferred = undefined;
    }
});

QUnit.test("command responses are grouped with dividers", function (assert) {
    const vm = this.vm;
    const response = {
        core: [{action: "restart", name: "Restart"}],
        plugin: [{action: "reboot", name: "Reboot"}],
        custom: [{action: "custom", name: "Custom"}]
    };

    vm.fromCommandResponse(response);

    assert.deepEqual(
        vm.systemActions().map((action) => action.actionSource),
        ["core", undefined, "plugin", undefined, "custom"]
    );
    assert.strictEqual(vm.systemActions()[1].action, "divider");
    assert.strictEqual(vm.lastCommandResponse, response);
});

QUnit.test("plugins and custom commands are separated without core", function (assert) {
    const vm = this.vm;

    vm.fromCommandResponse({
        plugin: [{action: "one"}],
        custom: [{action: "two"}]
    });

    assert.strictEqual(vm.systemActions().length, 3);
    assert.strictEqual(vm.systemActions()[0].action, "one");
    assert.strictEqual(vm.systemActions()[1].action, "divider");
    assert.strictEqual(vm.systemActions()[2].action, "two");
});

QUnit.test("requesting command data needs the system permission", function (assert) {
    const vm = this.vm;
    let rejected = false;

    this.allowed = false;
    vm.requestCommandData().fail(() => (rejected = true));
    assert.ok(rejected, "a denied request is rejected");
    assert.strictEqual(systemCalls.length, 0);

    this.allowed = true;
    vm.requestCommandData();
    assert.deepEqual(systemCalls, [["getCommands"]]);
});

QUnit.test("a successful command reports success", function (assert) {
    const vm = this.vm;
    let result;

    vm.triggerCommand({
        actionSource: "core",
        action: "restart",
        name: "Restart"
    }).done((value) => (result = value));

    assert.deepEqual(systemCalls, [["core", "restart"]]);
    window.executeDeferred.resolve();

    assert.strictEqual(result[0], "success");
    assert.strictEqual(notices.length, 1);
    assert.strictEqual(notices[0].options.type, "success");
    assert.strictEqual(
        notices[0].options.text,
        'The command "Restart" executed successfully'
    );
});

QUnit.test("an async command is reported as triggered", function (assert) {
    const vm = this.vm;

    vm.triggerCommand({
        actionSource: "core",
        action: "restart",
        name: "Restart",
        async: true
    });
    window.executeDeferred.resolve();

    assert.strictEqual(
        notices[0].options.text,
        'The command "Restart" was triggered asynchronously'
    );
});

QUnit.test("a failed command rejects and notifies", function (assert) {
    const vm = this.vm;
    let result;

    vm.triggerCommand({
        actionSource: "core",
        action: "restart",
        name: "Restart"
    }).fail((value) => (result = value));
    window.executeDeferred.reject({responseText: "boom"});

    assert.strictEqual(result[0], "error");
    assert.strictEqual(notices.length, 1);
    assert.strictEqual(notices[0].options.type, "error");
    assert.strictEqual(notices[0].options.title, "Error");
});

QUnit.test("an ignored failure resolves without an error notice", function (assert) {
    const vm = this.vm;
    let result;

    vm.triggerCommand({
        actionSource: "plugin",
        action: "cleanup",
        name: "Cleanup",
        ignore: true
    }).done((value) => (result = value));
    window.executeDeferred.reject({responseText: "boom"});

    assert.strictEqual(result[0], "ignored");
    assert.strictEqual(notices.length, 0);
});

QUnit.test("a command with confirmation stops for the dialog", function (assert) {
    const vm = this.vm;

    vm.triggerCommand({
        actionSource: "core",
        action: "shutdown",
        name: "Shutdown",
        confirm: "Really shut down?"
    });

    assert.strictEqual(confirmations.length, 1);
    assert.strictEqual(confirmations[0].message, "Really shut down?");
    assert.deepEqual(systemCalls, [["core", "shutdown"]]);
});

QUnit.test(
    "a command with fresh credentials is denied when reauthentication fails",
    function (assert) {
        const vm = this.vm;
        let result;
        let reauthenticated = 0;

        this.loginState.reauthenticateIfNecessary = () => {
            reauthenticated++;
            return $.Deferred().reject().promise();
        };

        vm.triggerCommand({
            actionSource: "core",
            action: "restart",
            name: "Restart",
            fresh_credentials: true
        }).fail((value) => (result = value));

        assert.strictEqual(reauthenticated, 1);
        assert.strictEqual(result[0], "denied");
        assert.strictEqual(systemCalls.length, 0);
    }
);

QUnit.test("flagged startup folders produce a warning", function (assert) {
    const vm = this.vm;

    vm.fromStartupResponse({
        startup: {flagged_basefolders: {uploads: "/srv/uploads"}}
    });

    assert.strictEqual(notices.length, 1);
    assert.strictEqual(notices[0].options.title, "Warning");
    assert.ok(notices[0].options.text.includes("/srv/uploads"));
    const first = vm._flaggedFoldersNotification;

    vm.fromStartupResponse({
        startup: {flagged_basefolders: {timelapse: "/srv/timelapse"}}
    });

    assert.ok(first.removed, "the old warning is removed");
    assert.notStrictEqual(vm._flaggedFoldersNotification, first);
});

QUnit.test("logging out clears the commands of a non-admin", function (assert) {
    const vm = this.vm;

    vm.fromCommandResponse({core: [{action: "restart"}]});
    assert.strictEqual(vm.systemActions().length, 1);

    this.allowed = false;
    vm.onUserLoggedOut();

    assert.strictEqual(vm.systemActions().length, 0);
    assert.strictEqual(vm.lastCommandResponse, undefined);
});
