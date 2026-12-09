QUnit.module("LoginStateViewModel", {
    beforeEach: function () {
        const registration = OCTOPRINT_VIEWMODELS.find(
            (entry) => entry.construct.name === "LoginStateViewModel"
        );

        this.vm = new registration.construct([]);
        // resolve the startup deferred so responses are processed immediately
        this.vm.onAllBound([]);

        loginCalls.length = 0;
        logoutCalls = 0;
        authPayloads.length = 0;
        notices.length = 0;
        window.requestDeferred = undefined;
        window.loginResponse = undefined;
    }
});

function loggedInUser(overrides) {
    return Object.assign(
        {
            name: "admin",
            groups: ["users", "admins"],
            needs: {permissions: ["CONTROL"]},
            session: "session-token"
        },
        overrides || {}
    );
}

QUnit.test("the menu shows the user or a login label", function (assert) {
    const vm = this.vm;

    vm.loggedIn(false);
    assert.strictEqual(vm.userMenuText(), "Login");
    assert.strictEqual(vm.userMenuTitle(), "Login");

    vm.loggedIn(true);
    vm.username("admin");
    assert.strictEqual(vm.userMenuText(), "admin");

    vm.username("<admin>");
    assert.strictEqual(vm.userMenuTitle(), "Logged in as &lt;admin&gt;");
});

QUnit.test("current user data fills and clears the user fields", function (assert) {
    const vm = this.vm;

    vm.updateCurrentUserData({
        name: "admin",
        groups: ["users", "admins"],
        needs: {permissions: ["CONTROL"]}
    });
    assert.strictEqual(vm.username(), "admin");
    assert.strictEqual(vm.currentUser().name, "admin");
    assert.ok(vm.isUser());
    assert.ok(vm.isAdmin());
    assert.deepEqual(vm.userneeds(), {permissions: ["CONTROL"]});

    vm.updateCurrentUserData(undefined);
    assert.strictEqual(vm.username(), undefined);
    assert.strictEqual(vm.currentUser(), undefined);
    assert.notOk(vm.isUser());
    assert.notOk(vm.isAdmin());
    assert.deepEqual(vm.userneeds(), {});
});

QUnit.test("permissions are checked against the stored needs", function (assert) {
    const vm = this.vm;
    const control = [{method: "permissions", value: ["CONTROL"]}];
    const system = [{method: "permissions", value: ["SYSTEM"]}];

    vm.userneeds({permissions: ["CONTROL", "SETTINGS"], groups: ["users"]});

    assert.ok(vm.hasPermission(control));
    assert.notOk(vm.hasPermission(system));
    assert.ok(vm.hasAnyPermission(system, control));
    assert.notOk(vm.hasAllPermissions(control, system));
    assert.ok(vm.hasPermissionKo(control)());
    assert.ok(vm.hasAllPermissionsKo(control)());
    assert.ok(vm.hasAnyPermissionKo(system, control)());

    vm.userneeds(undefined);
    assert.notOk(vm.hasPermission(control), "no needs means no permission");
    vm.userneeds({});
    assert.notOk(vm.hasPermission(control), "empty needs means no permission");
});

QUnit.test("logout support depends on the login mechanism", function (assert) {
    const vm = this.vm;

    vm.currentLoginMechanism("session");
    assert.ok(vm.logoutSupported());
    assert.strictEqual(vm.logoutTooltip(), "Logout of OctoPrint");

    vm.currentLoginMechanism("apikey");
    assert.notOk(vm.logoutSupported());
    assert.ok(vm.logoutTooltip().includes("API key based login"));

    vm.currentLoginMechanism("authheader");
    assert.notOk(vm.logoutSupported());

    vm.currentLoginMechanism("remote_user");
    assert.notOk(vm.logoutSupported());
    assert.ok(vm.logoutTooltip().includes("remote user based login"));
});

QUnit.test("logging in sends the credentials and clears the form", function (assert) {
    const vm = this.vm;
    window.loginResponse = loggedInUser();

    vm.loginUser("admin");
    vm.loginPass("secret");
    vm.loginRemember(true);
    vm.login();

    assert.deepEqual(loginCalls, [["admin", "secret", true]]);
    assert.ok(vm.loggedIn());
    assert.strictEqual(vm.username(), "admin");
    assert.strictEqual(vm.loginUser(), "");
    assert.strictEqual(vm.loginPass(), "");
    assert.notOk(vm.loginRemember());
    assert.strictEqual(typeof PNotify, "function", "debug pnotify");
    assert.strictEqual(notices.length, 1, "debug notices");
    assert.strictEqual(notices[0].type, "success");
    assert.deepEqual(authPayloads, [["admin", "session-token"]]);
});

QUnit.test("explicit login arguments skip notifications", function (assert) {
    const vm = this.vm;
    window.loginResponse = loggedInUser({name: "other"});

    vm.login("other", "pass", false, false);

    assert.deepEqual(loginCalls, [["other", "pass", false]]);
    assert.strictEqual(notices.length, 0);
    assert.strictEqual(vm.username(), "other");
});

QUnit.test("a login response carries groups and the mechanism", function (assert) {
    const vm = this.vm;
    window.loginResponse = loggedInUser({
        name: "root",
        groups: ["users", "admins"],
        _login_mechanism: "apikey",
        _credentials_recheck_supported: false
    });

    vm.login("root", "pass");

    assert.ok(vm.isAdmin());
    assert.strictEqual(vm.currentLoginMechanism(), "apikey");
    assert.strictEqual(vm.credentialsRecheckSupported(), false);
});

QUnit.test("a guest response logs the user out", function (assert) {
    const vm = this.vm;

    vm.fromResponse(loggedInUser());
    assert.ok(vm.loggedIn());

    vm.fromResponse(undefined);
    assert.notOk(vm.loggedIn());
    assert.strictEqual(vm.currentLoginMechanism(), undefined);
    assert.strictEqual(vm.username(), undefined);
    assert.notOk(vm.isAdmin());
});

QUnit.test("credentials are only fresh within the timeout", function (assert) {
    const vm = this.vm;

    vm.credentialsRecheckSupported(false);
    assert.ok(vm.checkCredentialsSeen(), "no recheck support means fresh");

    vm.credentialsRecheckSupported(true);
    assert.notOk(vm.checkCredentialsSeen(), "no credentials seen yet");

    vm.credentialsSeen(new Date(Date.now() - 60_000).toISOString());
    assert.ok(vm.checkCredentialsSeen(), "one minute old is fresh");

    vm.credentialsSeen(new Date(Date.now() - 10 * 60_000).toISOString());
    assert.notOk(vm.checkCredentialsSeen(), "ten minutes old is stale");
});

QUnit.test(
    "reauthentication only runs when the credentials are stale",
    function (assert) {
        const vm = this.vm;
        let calls = 0;
        const callback = () => calls++;

        vm.credentialsRecheckSupported(true);
        vm.credentialsSeen(new Date().toISOString());
        vm.reauthenticateIfNecessary(callback);
        assert.strictEqual(calls, 1, "fresh credentials pass straight through");

        vm.credentialsRecheckSupported(false);
        vm.reauthenticateIfNecessary(callback);
        assert.strictEqual(calls, 2, "unsupported recheck passes through");
    }
);

QUnit.test("requestData resolves into the current user", function (assert) {
    const vm = this.vm;

    vm.requestData();
    window.requestDeferred.resolve(loggedInUser());

    assert.ok(vm.loggedIn());
    assert.strictEqual(vm.username(), "admin");
});

QUnit.test("logout is skipped for unsupported mechanisms", function (assert) {
    const vm = this.vm;
    let stopped = false;

    vm.currentLoginMechanism("apikey");
    vm.logout(undefined, {stopPropagation: () => (stopped = true)});
    assert.ok(stopped);
    assert.strictEqual(logoutCalls, 0);

    vm.currentLoginMechanism("session");
    vm.logout();
    assert.strictEqual(logoutCalls, 1);
    assert.notOk(vm.loggedIn());
    assert.strictEqual(notices[0].title, "Logout successful");
});
