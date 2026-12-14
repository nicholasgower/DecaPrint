QUnit.module("NavigationViewModel", {
    beforeEach: function () {
        this.registration = OCTOPRINT_VIEWMODELS.find(
            (entry) => entry.construct.name === "NavigationViewModel"
        );
        window.ONLINE = true;
        this.loginState = {};
        this.appearance = {
            color: ko.observable("blue"),
            colorTransparent: ko.observable(false)
        };
        this.settings = {};
        this.usersettings = {};
        this.system = {};
        this.access = {};
        this.build = () => {
            return new this.registration.construct([
                this.loginState,
                this.appearance,
                this.settings,
                this.usersettings,
                this.system,
                this.access
            ]);
        };
        this.vm = this.build();
    }
});

QUnit.test(
    "the viewmodel keeps its dependencies and initial online state",
    function (assert) {
        const vm = this.vm;

        assert.strictEqual(vm.loginState, this.loginState);
        assert.strictEqual(vm.appearance, this.appearance);
        assert.strictEqual(vm.settings, this.settings);
        assert.strictEqual(vm.usersettings, this.usersettings);
        assert.strictEqual(vm.system, this.system);
        assert.strictEqual(vm.access, this.access);
        assert.notOk(vm.offline());

        window.ONLINE = false;
        const offlineVm = this.build();
        assert.ok(offlineVm.offline());
    }
);

QUnit.test("connection callbacks follow the global online flag", function (assert) {
    const vm = this.vm;

    assert.strictEqual(vm.onServerConnect, vm.onServerReconnect);
    assert.strictEqual(vm.onServerReconnect, vm.onEventConnectivityChanged);

    window.ONLINE = false;
    vm.onEventConnectivityChanged();
    assert.ok(vm.offline());

    window.ONLINE = true;
    vm.onServerReconnect();
    assert.notOk(vm.offline());

    window.ONLINE = false;
    vm.onServerConnect();
    assert.ok(vm.offline());
});

QUnit.test(
    "appearanceClasses combines the theme color and transparency",
    function (assert) {
        const vm = this.vm;

        assert.strictEqual(vm.appearanceClasses(), "blue");

        this.appearance.colorTransparent(true);
        assert.strictEqual(vm.appearanceClasses(), "blue transparent");

        this.appearance.color("red");
        assert.strictEqual(vm.appearanceClasses(), "red transparent");

        this.appearance.colorTransparent(false);
        assert.strictEqual(vm.appearanceClasses(), "red");
    }
);

QUnit.test("offlinePopoverContent wraps the translated explanation", function (assert) {
    const vm = this.vm;
    const text =
        "OctoPrint cannot reach the internet. If this is not intentional, " +
        "please check OctoPrint's network settings and the connectivity check " +
        "configuration. Updates, plugin repository and anything else requiring " +
        "access to the public internet will not work.";

    assert.strictEqual(vm.offlinePopoverContent(), "<p>" + text + "</p>");
});
