// Tests for the Page Visibility based resync behaviour of the socket client.
//
// See OctoPrint/OctoPrint#4698: a sleeping or backgrounded tab must not replay
// a stale backlog of websocket messages into the UI when it wakes up again.
// Instead the connection is discarded and reestablished so the client starts
// from fresh server state.

(function () {
    var instances;
    var hadOwnHidden;
    var originalHidden;

    var installSockJSStub = function () {
        window.__sockjsInstances.length = 0;
        instances = window.__sockjsInstances;
    };

    var setHidden = function (hidden) {
        Object.defineProperty(document, "hidden", {
            configurable: true,
            get: function () {
                return hidden;
            }
        });
    };

    var createClient = function (options) {
        var client = new OctoPrintClient({baseurl: "/"}).socket;
        if (options) {
            _.extend(client.options, options);
        }
        return client;
    };

    QUnit.module("socket visibility resync", {
        beforeEach: function () {
            hadOwnHidden = Object.prototype.hasOwnProperty.call(document, "hidden");
            originalHidden = hadOwnHidden ? document.hidden : undefined;
            installSockJSStub();
            setHidden(false);
        },
        afterEach: function () {
            if (hadOwnHidden) {
                setHidden(originalHidden);
            } else {
                delete document.hidden;
            }
        }
    });

    QUnit.test("hidden time is recorded", function (assert) {
        var client = createClient();
        client.connect();

        assert.strictEqual(client.hiddenSince, undefined, "not hidden initially");

        var before = new Date().getTime();
        client.handleVisibilityChange(true);

        assert.notStrictEqual(client.hiddenSince, undefined, "hidden since recorded");
        assert.ok(client.hiddenSince >= before, "recorded timestamp is current");

        client.disconnect();
    });

    QUnit.test("messages are delivered while the page is hidden", function (assert) {
        var client = createClient();
        client.connect();

        var received = [];
        client.onMessage("current", function (event) {
            received.push(event.data);
        });

        setHidden(true);
        client.handleVisibilityChange(true);

        instances[0].onmessage({data: {current: {state: "printing"}}});

        assert.deepEqual(
            received,
            [{state: "printing"}],
            "live messages keep being processed while hidden"
        );
        assert.strictEqual(instances.length, 1, "no reconnect for live messages");

        client.disconnect();
    });

    QUnit.test("a short hidden period does not resync", function (assert) {
        var client = createClient({visibilityResyncThreshold: 10000});
        client.connect();

        var resyncs = [];
        client.onResync = function (reason) {
            resyncs.push(reason);
        };

        setHidden(true);
        client.handleVisibilityChange(true);
        setHidden(false);
        client.handleVisibilityChange(false);

        assert.deepEqual(resyncs, [], "no resync triggered");
        assert.strictEqual(client.generation, 1, "connection generation unchanged");
        assert.strictEqual(instances.length, 1, "no new connection created");

        client.disconnect();
    });

    QUnit.test(
        "a long hidden period resyncs and discards the old backlog",
        function (assert) {
            var client = createClient({visibilityResyncThreshold: 1000});
            client.connect();
            var oldSocket = instances[0];

            var received = [];
            client.onMessage("current", function (event) {
                received.push(event.data);
            });

            var resyncs = [];
            client.onResync = function (reason) {
                resyncs.push(reason);
            };

            setHidden(true);
            client.handleVisibilityChange(true);
            client.hiddenSince = new Date().getTime() - 60000;
            setHidden(false);
            client.handleVisibilityChange(false);

            assert.strictEqual(resyncs.length, 1, "resync triggered once");
            assert.ok(
                resyncs[0].indexOf("hidden") !== -1,
                "reason mentions the hidden tab"
            );
            assert.strictEqual(instances.length, 2, "a new connection was established");
            assert.ok(oldSocket.closed, "the old connection was closed");
            assert.strictEqual(
                client.generation,
                2,
                "connection generation was incremented"
            );

            // Messages that were still queued for the old connection must not reach
            // the registered handlers anymore.
            oldSocket.onmessage({data: {current: {state: "stale"}}});
            assert.deepEqual(received, [], "stale backlog was discarded");

            // The new connection delivers fresh data.
            instances[1].onmessage({data: {current: {state: "fresh"}}});
            assert.deepEqual(received, [{state: "fresh"}], "fresh data is delivered");

            client.disconnect();
        }
    );

    QUnit.test(
        "a message arriving after a hidden period triggers a resync",
        function (assert) {
            // This covers the case where the visibilitychange event has not been
            // processed yet when the first queued message arrives after the tab
            // wakes up from being frozen/sleeping.
            var client = createClient({visibilityResyncThreshold: 1000});
            client.connect();
            var oldSocket = instances[0];

            var received = [];
            client.onMessage("current", function (event) {
                received.push(event.data);
            });

            var resyncs = [];
            client.onResync = function (reason) {
                resyncs.push(reason);
            };

            setHidden(true);
            client.handleVisibilityChange(true);
            client.hiddenSince = new Date().getTime() - 60000;

            // Tab is visible again, but the visibilitychange event is still
            // pending. The queued message is the first thing we see.
            setHidden(false);
            oldSocket.onmessage({data: {current: {state: "stale"}}});

            assert.strictEqual(resyncs.length, 1, "resync triggered by the message");
            assert.deepEqual(
                received,
                [],
                "the message of the stale backlog was dropped"
            );
            assert.strictEqual(instances.length, 2, "a new connection was established");

            client.disconnect();
        }
    );

    QUnit.test(
        "a normal reconnect discards frames of the old connection",
        function (assert) {
            var client = createClient();
            client.connect();
            var oldSocket = instances[0];

            var received = [];
            client.onMessage("current", function (event) {
                received.push(event.data);
            });

            client.reconnect();

            oldSocket.onmessage({data: {current: {state: "stale"}}});
            assert.deepEqual(
                received,
                [],
                "frames of the replaced connection are ignored"
            );

            instances[1].onmessage({data: {current: {state: "fresh"}}});
            assert.deepEqual(
                received,
                [{state: "fresh"}],
                "frames of the new connection work"
            );

            client.disconnect();
        }
    );

    QUnit.test(
        "stale close events do not tear down the new connection",
        function (assert) {
            var client = createClient();
            client.connect();
            var oldSocket = instances[0];

            var disconnected = [];
            client.onDisconnected = function (code) {
                disconnected.push(code);
            };

            client.reconnect();

            oldSocket.onclose({code: 1006});
            assert.deepEqual(disconnected, [], "the replaced connection is ignored");

            client.reconnectTrial = client.options.timeouts.length;
            instances[1].onclose({code: 1006});
            assert.deepEqual(
                disconnected,
                [1006],
                "the close of the current connection is still handled"
            );

            client.disconnect();
        }
    );
})();
