QUnit.module("AnnouncementsViewModel", {
    beforeEach: function () {
        const registration = OCTOPRINT_VIEWMODELS.find(
            (entry) => entry.construct.name === "AnnouncementsViewModel"
        );

        this.allowed = true;
        this.loginState = {hasPermission: () => this.allowed};
        this.access = {
            permissions: {PLUGIN_ANNOUNCEMENTS_READ: "PLUGIN_ANNOUNCEMENTS_READ"}
        };

        this.ajax = $.ajax;
        $.ajax = (options) => {
            requests.push({url: options.url, type: options.type});
        };

        this.vm = new registration.construct([this.loginState, {}, this.access]);
    },
    afterEach: function () {
        if (this.vm._cancelQueuedRetrieve) this.vm._cancelQueuedRetrieve();
        $.ajax = this.ajax;
        requests.length = 0;
    }
});

// The initial channel fetch must not happen while the main interface is still
// loading, see #40. All the startup callbacks below fire during the binding
// phase and used to issue a request right away.
function afterStartup(callback) {
    window.setTimeout(callback, 20);
}

function channelUrl(force) {
    return PLUGIN_BASEURL + "announcements/channels" + (force ? "?force=true" : "");
}

QUnit.test(
    "startup callbacks defer the first channel request until the interface is up",
    function (assert) {
        const done = assert.async();
        const vm = this.vm;

        vm.onUserLoggedIn();
        vm.onEventConnectivityChanged({new: true});

        assert.strictEqual(requests.length, 0, "nothing is fetched while loading");

        vm.onStartupComplete();
        assert.strictEqual(
            requests.length,
            0,
            "startup complete still defers out of its own task"
        );

        afterStartup(() => {
            assert.strictEqual(requests.length, 1, "exactly one request after startup");
            assert.deepEqual(requests[0], {
                url: channelUrl(false),
                type: "GET"
            });
            done();
        });
    }
);

QUnit.test(
    "a permitted user gets the initial fetch even without a login callback",
    function (assert) {
        const done = assert.async();
        const vm = this.vm;

        vm.onStartupComplete();

        afterStartup(() => {
            assert.strictEqual(requests.length, 1);
            assert.strictEqual(requests[0].url, channelUrl(false));
            done();
        });
    }
);

QUnit.test(
    "requests queued during startup are coalesced into one, keeping force",
    function (assert) {
        const done = assert.async();
        const vm = this.vm;

        vm.retrieveData(true);
        vm.retrieveData();
        vm.retrieveData(true);

        assert.strictEqual(requests.length, 0, "queued, not sent");

        vm.onStartupComplete();

        afterStartup(() => {
            assert.strictEqual(requests.length, 1, "one request, no duplicate");
            assert.strictEqual(requests[0].url, channelUrl(true));
            done();
        });
    }
);

QUnit.test("a user without read permission never fetches", function (assert) {
    const done = assert.async();
    const vm = this.vm;

    this.allowed = false;

    vm.onUserLoggedOut();
    vm.onStartupComplete();

    afterStartup(() => {
        assert.strictEqual(requests.length, 0);
        done();
    });
});

QUnit.test("logging out cancels a queued fetch", function (assert) {
    const done = assert.async();
    const vm = this.vm;

    vm.onUserLoggedIn();
    this.allowed = false;
    vm.onUserLoggedOut();
    vm.onStartupComplete();

    afterStartup(() => {
        assert.strictEqual(requests.length, 0);
        done();
    });
});

QUnit.test(
    "a manual refresh after startup fetches immediately with force",
    function (assert) {
        const done = assert.async();
        const vm = this.vm;

        vm.onStartupComplete();

        afterStartup(() => {
            requests.length = 0;

            vm.refreshAnnouncements();

            assert.strictEqual(requests.length, 1);
            assert.strictEqual(requests[0].url, channelUrl(true));
            done();
        });
    }
);

QUnit.test("a fetch after startup replaces a queued one", function (assert) {
    const done = assert.async();
    const vm = this.vm;

    vm.onUserLoggedIn();
    vm.onStartupComplete();

    // the queued fetch has not run yet, a manual refresh supersedes it
    vm.refreshAnnouncements();

    assert.strictEqual(requests.length, 1);
    assert.strictEqual(requests[0].url, channelUrl(true));

    afterStartup(() => {
        assert.strictEqual(requests.length, 1, "the queued fetch was cancelled");
        done();
    });
});

QUnit.test("connectivity changes after startup fetch again", function (assert) {
    const vm = this.vm;

    vm.onStartupComplete();
    vm._cancelQueuedRetrieve();
    requests.length = 0;

    vm.onEventConnectivityChanged({new: true});
    vm.onEventConnectivityChanged({new: false});

    assert.strictEqual(requests.length, 1);
    assert.strictEqual(requests[0].url, channelUrl(false));
});
