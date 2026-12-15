function fakeUserSettingsDialog() {
    const dialog = {
        modalCalls: [],
        cssCalls: [],
        triggers: [],
        handlers: {},
        modal(arg) {
            dialog.modalCalls.push(arg);
            return dialog;
        },
        css(styles) {
            dialog.cssCalls.push(styles);
            return dialog;
        },
        trigger(name) {
            dialog.triggers.push(name);
            return dialog;
        },
        on(name, callback) {
            dialog.handlers[name] = callback;
            return dialog;
        }
    };
    return dialog;
}

QUnit.module("UserSettingsViewModel", {
    beforeEach: function () {
        const context = this;
        this.registration = OCTOPRINT_VIEWMODELS.find(
            (entry) => entry.construct.name === "UserSettingsViewModel"
        );
        this.calls = [];
        this.warnings = [];
        this.confirmations = [];
        this.reauthCalls = 0;
        this.userResponse = {
            name: "alice",
            apikey: "fresh-key",
            has_password: true,
            settings: {interface: {language: "de"}}
        };

        this.loginState = {
            currentUser: ko.observable({
                name: "alice",
                apikey: "client-key",
                has_password: true,
                settings: {interface: {language: "de"}}
            }),
            reloadUser: () => context.calls.push(["reloadUser"]),
            reauthenticateIfNecessary: (callback) => {
                context.reauthCalls++;
                callback();
                return $.Deferred().resolve().promise();
            }
        };

        this.client = {
            get: (name) => {
                context.calls.push(["get", name]);
                return $.Deferred().resolve(context.userResponse).promise();
            },
            updatePassword: (name, password, current) => {
                context.calls.push(["updatePassword", name, password, current]);
                return $.Deferred().resolve().promise();
            },
            generateApikey: (name) => {
                context.calls.push(["generateApikey", name]);
                return $.Deferred().resolve({apikey: "new-key"}).promise();
            },
            deleteApikey: (name) => {
                context.calls.push(["deleteApikey", name]);
                return $.Deferred().resolve().promise();
            },
            saveSettings: (name, settings) => {
                context.calls.push(["saveSettings", name, settings]);
                return $.Deferred().resolve().promise();
            }
        };
        this.access = {users: this.client};
        window.OctoPrint.access = this.access;

        this.originalLogWarn = window.log.warn;
        this.originalCopyToClipboard = window.copyToClipboard;
        this.originalShowConfirmationDialog = window.showConfirmationDialog;
        this.originalShowMessageDialog = window.showMessageDialog;

        window.log.warn = (...args) => this.warnings.push(args);
        window.copyToClipboard = (text) => context.calls.push(["copyToClipboard", text]);
        window.showConfirmationDialog = (message, onacknowledge) => {
            context.confirmations.push({message, onacknowledge});
        };
        window.showMessageDialog = () => {
            context.calls.push(["showMessageDialog"]);
        };

        this.vm = new this.registration.construct([this.loginState, this.access]);
        this.dialog = fakeUserSettingsDialog();
        this.vm.userSettingsDialog = this.dialog;
    },
    afterEach: function () {
        window.log.warn = this.originalLogWarn;
        window.copyToClipboard = this.originalCopyToClipboard;
        window.showConfirmationDialog = this.originalShowConfirmationDialog;
        window.showMessageDialog = this.originalShowMessageDialog;
    }
});

QUnit.test(
    "locales list starts with site default and sorts available locales",
    function (assert) {
        const vm = this.vm;

        assert.deepEqual(vm.locale_languages, ["de", "en"]);
        assert.deepEqual(
            vm.locales().map((locale) => locale.language),
            ["_default", "de", "en"]
        );
        assert.strictEqual(vm.locales()[0].display, "Site default");
        assert.strictEqual(vm.locales()[1].display, "Deutsch");
    }
);

QUnit.test(
    "changing the current user populates and resets the profile fields",
    function (assert) {
        const vm = this.vm;

        vm.fromResponse(this.userResponse);
        assert.strictEqual(vm.currentUser().name, "alice");
        assert.strictEqual(vm.access_apikey(), "fresh-key");
        assert.strictEqual(vm.interface_language(), "de");
        assert.strictEqual(vm.access_currentPasswordRequired(), true);
        assert.notOk(vm.apiKeyVisible());

        vm.access_password("new-password");
        vm.access_repeatedPassword("other-password");
        vm.access_currentPassword("old-password");
        vm.access_currentPasswordMismatch(true);

        vm.currentUser(undefined);
        assert.strictEqual(vm.access_password(), undefined);
        assert.strictEqual(vm.access_repeatedPassword(), undefined);
        assert.strictEqual(vm.access_currentPassword(), undefined);
        assert.notOk(vm.access_currentPasswordMismatch());
        assert.strictEqual(vm.access_currentPasswordRequired(), true);
        assert.strictEqual(vm.access_apikey(), undefined);
        assert.strictEqual(vm.interface_language(), "_default");

        vm.fromResponse({
            name: "bob",
            apikey: "bob-key",
            has_password: false,
            settings: {}
        });
        assert.strictEqual(vm.access_currentPasswordRequired(), false);
        assert.strictEqual(vm.access_apikey(), "bob-key");
        assert.strictEqual(vm.interface_language(), "_default");
    }
);

QUnit.test(
    "passwordMismatch and saveEnabled follow the password fields",
    function (assert) {
        const vm = this.vm;

        assert.notOk(vm.passwordMismatch());
        assert.ok(vm.saveEnabled());

        vm.access_password("secret");
        vm.access_repeatedPassword("different");
        assert.ok(vm.passwordMismatch());
        assert.notOk(vm.saveEnabled());

        vm.access_repeatedPassword("secret");
        assert.notOk(vm.passwordMismatch());
        assert.ok(vm.saveEnabled());

        vm.access_currentPasswordMismatch(true);
        assert.ok(vm.access_currentPasswordMismatch());
        vm.access_currentPassword("current");
        assert.notOk(
            vm.access_currentPasswordMismatch(),
            "typing the current password clears the wrong-password hint"
        );
    }
);

QUnit.test(
    "requestData needs a user name and refreshes the current user",
    function (assert) {
        const context = this;
        const vm = this.vm;
        const getCalls = [];
        this.client.get = (name) => {
            getCalls.push(name);
            return $.Deferred().resolve(context.userResponse).promise();
        };

        assert.strictEqual(vm.requestData(), undefined);
        assert.deepEqual(getCalls, []);

        vm.requestData("alice");
        assert.deepEqual(getCalls, ["alice"]);
        assert.strictEqual(vm.currentUser().name, "alice");
        assert.strictEqual(vm.access_apikey(), "fresh-key");

        vm.requestData();
        assert.deepEqual(getCalls, ["alice", "alice"]);

        vm.onUserCredentialsOutdated();
        assert.deepEqual(getCalls, ["alice", "alice", "alice"]);
    }
);

QUnit.test(
    "fromResponse only reveals the API key while it is being revealed",
    function (assert) {
        const vm = this.vm;

        vm.fromResponse(this.userResponse);
        assert.notOk(vm.apiKeyVisible());

        vm.revealingApiKey(true);
        vm.fromResponse(this.userResponse);
        assert.ok(vm.apiKeyVisible());

        vm.revealingApiKey(false);
        vm.fromResponse(this.userResponse);
        assert.notOk(vm.apiKeyVisible());

        vm.apiKeyVisible(true);
        vm.onUserCredentialsOutdated();
        assert.notOk(vm.apiKeyVisible(), "credentials becoming outdated hides the key");
    }
);

QUnit.test("revealApiKey reauthenticates and resets the busy flag", function (assert) {
    const context = this;
    const vm = this.vm;
    let pending;

    vm.fromResponse(this.userResponse);
    vm.revealingApiKey(false);
    vm.apiKeyVisible(false);

    this.client.get = (name) => {
        context.calls.push(["get", name]);
        pending = $.Deferred();
        return pending.promise();
    };

    vm.revealApiKey();
    assert.strictEqual(this.reauthCalls, 1);
    assert.ok(vm.revealingApiKey(), "the spinner state is set while requesting");
    assert.deepEqual(this.calls, [["get", "alice"]]);

    pending.resolve({
        name: "alice",
        apikey: "revealed-key",
        has_password: true,
        settings: {interface: {language: "de"}}
    });
    assert.strictEqual(vm.access_apikey(), "revealed-key");
    assert.ok(vm.apiKeyVisible(), "the fetched key is visible after revealing");
    assert.notOk(
        vm.revealingApiKey(),
        "the spinning state clears once the request finished"
    );
});

QUnit.test("show fetches fresh data and opens the dialog", function (assert) {
    const vm = this.vm;

    vm.show();
    assert.deepEqual(this.calls, [["get", "alice"]]);
    assert.strictEqual(vm.currentUser().name, "alice");
    assert.strictEqual(vm.currentUser().apikey, "fresh-key");
    assert.strictEqual(this.dialog.modalCalls.length, 1);
    assert.strictEqual(typeof this.dialog.modalCalls[0].minHeight, "function");
    assert.strictEqual(this.dialog.cssCalls.length, 1);

    this.calls.length = 0;
    const explicit = {
        name: "bob",
        apikey: "bob-key",
        has_password: true,
        settings: {}
    };
    this.userResponse = explicit;
    vm.show(explicit);
    assert.deepEqual(this.calls, [["get", "bob"]]);
    assert.strictEqual(vm.currentUser().name, "bob");
});

QUnit.test(
    "show falls back to the client side user data when fetching fails",
    function (assert) {
        const vm = this.vm;
        const fallback = {
            name: "alice",
            apikey: "client-key",
            has_password: false,
            settings: {interface: {language: "fr"}}
        };
        this.client.get = () => $.Deferred().reject().promise();

        vm.show(fallback);

        assert.strictEqual(this.warnings.length, 1);
        assert.ok(this.warnings[0][0].includes("Could not fetch current user data"));
        assert.strictEqual(vm.currentUser(), fallback);
        assert.strictEqual(vm.access_apikey(), "client-key");
        assert.strictEqual(vm.interface_language(), "fr");
        assert.strictEqual(vm.access_currentPasswordRequired(), false);
        assert.strictEqual(this.dialog.modalCalls.length, 1);
    }
);

QUnit.test(
    "save without a new password only updates the interface settings",
    function (assert) {
        const vm = this.vm;
        vm.fromResponse(this.userResponse);
        vm.interface_language("fr");
        this.calls.length = 0;

        vm.save();

        assert.deepEqual(this.dialog.triggers, ["beforeSave"]);
        assert.deepEqual(this.calls, [
            ["saveSettings", "alice", {interface: {language: "fr"}}],
            ["reloadUser"]
        ]);
        assert.strictEqual(vm.currentUser(), undefined);
        assert.ok(this.dialog.modalCalls.includes("hide"));
    }
);

QUnit.test("save updates a new password before saving settings", function (assert) {
    const context = this;
    const vm = this.vm;
    let passwordDeferred;

    vm.fromResponse(this.userResponse);
    vm.access_password("new-password");
    vm.access_repeatedPassword("new-password");
    vm.access_currentPassword("old-password");
    this.client.updatePassword = (name, password, current) => {
        context.calls.push(["updatePassword", name, password, current]);
        passwordDeferred = $.Deferred();
        return passwordDeferred.promise();
    };
    this.calls.length = 0;

    vm.save();
    assert.deepEqual(this.calls, [
        ["updatePassword", "alice", "new-password", "old-password"]
    ]);

    passwordDeferred.resolve();
    assert.deepEqual(this.calls, [
        ["updatePassword", "alice", "new-password", "old-password"],
        ["saveSettings", "alice", {interface: {language: "de"}}],
        ["reloadUser"]
    ]);
});

QUnit.test(
    "a rejected password change with status 403 flags the current password",
    function (assert) {
        const vm = this.vm;
        vm.fromResponse(this.userResponse);
        vm.access_password("new-password");
        vm.access_repeatedPassword("new-password");
        vm.access_currentPassword("wrong-password");
        this.client.updatePassword = () => $.Deferred().reject({status: 403}).promise();
        this.calls.length = 0;

        vm.save();

        assert.ok(vm.access_currentPasswordMismatch());
        assert.deepEqual(this.calls, []);
        assert.strictEqual(vm.currentUser().name, "alice");
    }
);

QUnit.test(
    "a rejected password change without status 403 does not flag the password",
    function (assert) {
        const vm = this.vm;
        vm.fromResponse(this.userResponse);
        vm.access_password("new-password");
        vm.access_repeatedPassword("new-password");
        vm.access_currentPassword("old-password");
        this.client.updatePassword = () => $.Deferred().reject({status: 500}).promise();
        this.calls.length = 0;

        vm.save();

        assert.notOk(vm.access_currentPasswordMismatch());
        assert.deepEqual(this.calls, []);
    }
);

QUnit.test(
    "save skips the password update when the repeated password differs",
    function (assert) {
        const vm = this.vm;
        vm.fromResponse(this.userResponse);
        vm.access_password("new-password");
        vm.access_repeatedPassword("other-password");
        this.calls.length = 0;

        vm.save();

        assert.deepEqual(this.calls, [
            ["saveSettings", "alice", {interface: {language: "de"}}],
            ["reloadUser"]
        ]);
    }
);

QUnit.test(
    "generateApikey asks first when a key exists and directly otherwise",
    function (assert) {
        const vm = this.vm;
        vm.fromResponse(this.userResponse);
        this.calls.length = 0;

        vm.generateApikey();
        assert.strictEqual(this.confirmations.length, 1);
        assert.strictEqual(this.reauthCalls, 0);
        assert.deepEqual(this.calls, []);

        this.confirmations[0].onacknowledge();
        assert.strictEqual(this.reauthCalls, 1);
        assert.deepEqual(this.calls, [["generateApikey", "alice"]]);
        assert.strictEqual(vm.access_apikey(), "new-key");

        vm.access_apikey(undefined);
        this.confirmations.length = 0;
        this.calls.length = 0;
        this.reauthCalls = 0;

        vm.generateApikey();
        assert.strictEqual(
            this.confirmations.length,
            0,
            "no confirmation without an existing key"
        );
        assert.strictEqual(this.reauthCalls, 1);
        assert.deepEqual(this.calls, [["generateApikey", "alice"]]);
        assert.strictEqual(vm.access_apikey(), "new-key");
    }
);

QUnit.test(
    "deleteApikey only runs after confirmation and clears the key",
    function (assert) {
        const vm = this.vm;
        vm.fromResponse(this.userResponse);

        vm.access_apikey(undefined);
        this.calls.length = 0;
        vm.deleteApikey();
        assert.strictEqual(this.confirmations.length, 0);
        assert.deepEqual(this.calls, []);

        vm.access_apikey("fresh-key");
        vm.deleteApikey();
        assert.strictEqual(this.confirmations.length, 1);
        assert.deepEqual(this.calls, []);

        this.confirmations[0].onacknowledge();
        assert.strictEqual(this.reauthCalls, 1);
        assert.deepEqual(this.calls, [["deleteApikey", "alice"]]);
        assert.strictEqual(vm.access_apikey(), undefined);
    }
);

QUnit.test("copyApikey copies the current key", function (assert) {
    const vm = this.vm;
    vm.fromResponse(this.userResponse);
    this.calls.length = 0;

    vm.copyApikey();

    assert.deepEqual(this.calls, [["copyToClipboard", "fresh-key"]]);
});

QUnit.test("onAllBound forwards user settings dialog events", function (assert) {
    const vm = this.vm;
    const events = [];
    vm.onAllBound([
        {
            onUserSettingsShown: () => events.push("shown"),
            onUserSettingsHidden: () => events.push("hidden"),
            onUserSettingsBeforeSave: () => events.push("beforeSave")
        }
    ]);

    assert.deepEqual(Object.keys(this.dialog.handlers), ["show", "hidden", "beforeSave"]);

    this.dialog.handlers.show();
    this.dialog.handlers.hidden();
    this.dialog.handlers.beforeSave();
    assert.deepEqual(events, ["shown", "hidden", "beforeSave"]);
});

QUnit.test("onStartup looks up the dialog element", function (assert) {
    const vm = this.vm;
    const element = $('<div id="usersettings_dialog"></div>').appendTo("#qunit-fixture");
    vm.userSettingsDialog = undefined;

    vm.onStartup();

    assert.strictEqual(vm.userSettingsDialog[0], element[0]);
});
