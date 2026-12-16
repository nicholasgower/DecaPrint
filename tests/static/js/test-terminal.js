QUnit.module("TerminalViewModel", {
    beforeEach: function () {
        const registration = OCTOPRINT_VIEWMODELS.find(
            (entry) => entry.construct.name === "TerminalViewModel"
        );

        this.settings = {
            terminalFilters: ko.observableArray([]),
            terminal_showTimestamps: ko.observable(false),
            feature_autoUppercaseBlocklist: ko.observable(""),
            settings: {
                feature: {
                    notifySuppressedCommands: ko.observable("never")
                }
            }
        };
        this.vm = new registration.construct([{}, this.settings, {permissions: {}}]);

        // the viewmodel throttles both log observables for rendering; the
        // tests read them straight after a write, so use plain observables
        this.vm.log = ko.observableArray([]);
        this.vm.plainLogLines = ko.observableArray([]);

        sentCommands.length = 0;
        notices.length = 0;
    }
});

QUnit.test("log lines are typed and unprintable characters escaped", function (assert) {
    const vm = this.vm;

    const recv = vm._toInternalFormat("Recv: ok");
    assert.strictEqual(recv.type, "recv");
    assert.strictEqual(recv.display, "line");
    assert.strictEqual(vm._toInternalFormat("Send: M115").type, "send");
    assert.strictEqual(vm._toInternalFormat("Warn: hot").type, "warn");

    const filtered = vm._toInternalFormat("anything", "filtered");
    assert.strictEqual(filtered.type, undefined);
    assert.strictEqual(filtered.display, "filtered");

    assert.strictEqual(vm._toInternalFormat("a\u0000b").line, "a\\x00b");
});

QUnit.test("history data fills both the fancy and plain log", function (assert) {
    const vm = this.vm;

    vm._processHistoryLogData(["Recv: a", "Send: b", "plain"]);
    assert.strictEqual(vm.log().length, 3);
    assert.deepEqual(
        vm.log().map((entry) => entry.line),
        ["Recv: a", "Send: b", "plain"]
    );
    assert.deepEqual(vm.plainLogLines(), ["Recv: a", "Send: b", "plain"]);
    assert.strictEqual(vm.plainLogOutput(), undefined, "fancy output hides plain");

    vm.enableFancyFunctionality(false);
    assert.strictEqual(vm.plainLogOutput(), "Recv: a\nSend: b\nplain");
});

QUnit.test("filters replace runs with a placeholder", function (assert) {
    const vm = this.vm;

    vm._processHistoryLogData(["ok", "echo: busy", "echo: still busy", "done"]);
    vm.activeFilters(["echo"]);

    assert.ok(vm.filterRegex() instanceof RegExp);
    const displayed = vm.displayedLines();
    assert.strictEqual(displayed.length, 3);
    assert.strictEqual(displayed[1].display, "filtered");
    assert.strictEqual(displayed[1].line, "[...]");
    assert.strictEqual(vm.lineCount(), "showing 2 lines (2 of 4 total lines filtered)");
});

QUnit.test("line count reports an overfull buffer", function (assert) {
    const vm = this.vm;

    vm._processHistoryLogData(["a", "b"]);
    assert.strictEqual(vm.lineCount(), "showing 2 lines");

    vm.upperLimit(1);
    assert.strictEqual(vm.lineCount(), "showing 2 lines (buffer full)");

    vm.activeFilters(["a"]);
    assert.strictEqual(
        vm.lineCount(),
        "showing 1 lines (1 of 2 total lines filtered, buffer full)"
    );
});

QUnit.test("current log data respects the buffer and autoscroll", function (assert) {
    const vm = this.vm;

    vm.buffer(2);
    vm._processCurrentLogData(["1", "2", "3"]);
    assert.deepEqual(
        vm.log().map((entry) => entry.line),
        ["2", "3"]
    );

    vm.autoscrollEnabled(false);
    vm.log([]);
    vm._processCurrentLogData(["1", "2", "3"]);
    assert.strictEqual(vm.log().length, 3, "no trimming while scrolled up");
});

QUnit.test("too many lines are cut off with a marker", function (assert) {
    const vm = this.vm;

    vm.upperLimit(3);
    vm._processCurrentLogData(["1", "2", "3", "4"]);

    assert.strictEqual(vm.log().length, 4);
    assert.strictEqual(vm.log()[3].display, "cut");
    assert.strictEqual(vm.log()[3].line, "--- too many lines to buffer, cut off ---");

    vm._processCurrentLogData(["5"]);
    assert.strictEqual(vm.log().length, 4, "a full buffer takes no new lines");
});

QUnit.test("a slow client stops the log during printing", function (assert) {
    const vm = this.vm;

    vm._processHistoryLogData(["before"]);
    vm.disableTerminalLogDuringPrinting(true);
    vm.isPrinting(true);
    vm._processCurrentLogData(["after"]);

    assert.strictEqual(vm.log().length, 1, "the fancy log is frozen");
    assert.strictEqual(
        vm.plainLogLines()[1],
        "--- client too slow, log output disabled while printing ---"
    );
});

QUnit.test(
    "commands are normalised and blocked codes keep their case",
    function (assert) {
        const vm = this.vm;

        vm.command("g28");
        vm.sendCommand();
        assert.deepEqual(sentCommands, ["G28"]);
        assert.strictEqual(vm.command(), "");
        assert.deepEqual(vm.cmdHistory, ["g28"]);

        this.settings.feature_autoUppercaseBlocklist("M117");
        vm.command("m117 Hello");
        vm.sendCommand();
        assert.strictEqual(sentCommands[1], "M117 Hello", "parameters keep their case");

        vm.command("m118 hello");
        vm.sendCommand();
        assert.strictEqual(
            sentCommands[2],
            "M118 HELLO",
            "unblocked commands upper case"
        );

        vm.command("");
        vm.sendCommand();
        assert.strictEqual(sentCommands.length, 3, "an empty command is ignored");
    }
);

QUnit.test("the command history is walked with the arrow keys", function (assert) {
    const vm = this.vm;

    vm.command("M115");
    vm.sendCommand();
    vm.command("M117 test");
    vm.sendCommand();

    assert.strictEqual(vm.handleKeyDown({keyCode: 38}), false);
    assert.strictEqual(vm.command(), "M117 test");
    vm.handleKeyDown({keyCode: 38});
    assert.strictEqual(vm.command(), "M115");
    vm.handleKeyDown({keyCode: 40});
    assert.strictEqual(vm.command(), "M117 test");
    assert.strictEqual(vm.handleKeyDown({keyCode: 13}), true);
});

QUnit.test("clearing and autoscroll reset the log", function (assert) {
    const vm = this.vm;

    vm._processHistoryLogData(["a"]);
    vm.clearAllLogs();
    assert.strictEqual(vm.log().length, 0);
    assert.strictEqual(vm.plainLogLines().length, 0);

    assert.ok(vm.autoscrollEnabled());
    vm.toggleAutoscroll();
    assert.notOk(vm.autoscrollEnabled());
});

QUnit.test(
    "turning autoscroll back on trims the log and scrolls to the end",
    function (assert) {
        const vm = this.vm;

        vm.buffer(2);
        vm.autoscrollEnabled(false);
        vm._processCurrentLogData(["1", "2", "3"]);
        assert.strictEqual(vm.log().length, 3, "no trimming while scrolled up");

        let updates = 0;
        vm.updateOutput = function () {
            updates++;
        };
        vm.toggleAutoscroll();

        assert.ok(vm.autoscrollEnabled());
        assert.deepEqual(
            vm.log().map((entry) => entry.line),
            ["2", "3"]
        );
        assert.strictEqual(updates, 1, "re-enabling autoscroll scrolls to the end");

        vm.toggleAutoscroll();
        assert.notOk(vm.autoscrollEnabled());
        assert.strictEqual(updates, 1, "turning autoscroll off does not scroll");
    }
);

QUnit.test(
    "scrolling to the bottom of the terminal enables autoscroll",
    function (assert) {
        const vm = this.vm;
        const container = {
            0: {scrollHeight: 1000, offsetHeight: 400},
            _top: 600,
            scrollTop: function (value) {
                if (value === undefined) {
                    return this._top;
                }
                this._top = value;
                return this;
            }
        };

        assert.ok(vm.autoscrollEnabled(), "autoscroll is enabled by default");
        vm._handleTerminalScroll(container);
        assert.ok(vm.autoscrollEnabled(), "staying at the bottom keeps it enabled");

        container._top = 500;
        vm._handleTerminalScroll(container);
        assert.notOk(vm.autoscrollEnabled(), "scrolling up disables autoscroll");

        container._top = 550;
        vm._handleTerminalScroll(container);
        assert.notOk(
            vm.autoscrollEnabled(),
            "scrolling down without reaching the bottom keeps it disabled"
        );

        container._top = 599;
        vm._handleTerminalScroll(container);
        assert.ok(
            vm.autoscrollEnabled(),
            "scrolling to the bottom re-enables autoscroll"
        );

        vm.autoscrollEnabled(false);
        vm.previousScroll = undefined;
        vm._handleTerminalScroll(container);
        assert.ok(
            vm.autoscrollEnabled(),
            "scrolling to the bottom re-enables autoscroll without prior scroll state"
        );
    }
);

const STAMP = /^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) (.*)$/;

QUnit.test("timestamps are formatted like serial.log", function (assert) {
    const vm = this.vm;

    assert.strictEqual(
        vm._formatTimestamp(new Date(2026, 0, 2, 3, 4, 5)),
        "2026-01-02 03:04:05"
    );
    assert.strictEqual(
        vm._formatTimestamp(new Date(2026, 11, 31, 23, 59, 58)),
        "2026-12-31 23:59:58"
    );
});

QUnit.test("no timestamps are added while the setting is off", function (assert) {
    const vm = this.vm;

    vm._processCurrentLogData(["Recv: ok", "Send: M115"]);
    assert.deepEqual(
        vm.log().map((entry) => entry.line),
        ["Recv: ok", "Send: M115"]
    );

    vm.enableFancyFunctionality(false);
    vm._processCurrentLogData(["Recv: plain"]);
    assert.deepEqual(vm.plainLogLines(), ["Recv: plain"]);
    assert.strictEqual(vm.plainLogOutput(), "Recv: plain");
});

QUnit.test("new lines are stamped in fancy mode and stay typed", function (assert) {
    const vm = this.vm;

    this.settings.terminal_showTimestamps(true);
    vm._processCurrentLogData(["Recv: ok", "Send: M115", "Warn: hot", "plain"]);

    const lines = vm.log().map((entry) => entry.line);
    assert.strictEqual(lines.length, 4);
    assert.ok(STAMP.test(lines[0]), lines[0]);
    assert.ok(lines[0].endsWith(" Recv: ok"), lines[0]);
    assert.ok(lines[1].endsWith(" Send: M115"), lines[1]);
    assert.strictEqual(vm.log()[0].type, "recv");
    assert.strictEqual(vm.log()[1].type, "send");
    assert.strictEqual(vm.log()[2].type, "warn");
    assert.strictEqual(vm.log()[3].type, undefined);
});

QUnit.test("new lines are stamped in plain mode", function (assert) {
    const vm = this.vm;

    this.settings.terminal_showTimestamps(true);
    vm.enableFancyFunctionality(false);
    vm._processCurrentLogData(["Recv: ok"]);

    assert.strictEqual(vm.plainLogLines().length, 1);
    assert.ok(STAMP.test(vm.plainLogLines()[0]), vm.plainLogLines()[0]);
    assert.ok(vm.plainLogOutput().endsWith(" Recv: ok"), vm.plainLogOutput());
});

QUnit.test(
    "stamping respects the buffer and leaves the cut-off marker bare",
    function (assert) {
        const vm = this.vm;

        this.settings.terminal_showTimestamps(true);
        vm.buffer(2);
        vm._processCurrentLogData(["1", "2", "3"]);
        const lines = vm.log().map((entry) => entry.line);
        assert.strictEqual(lines.length, 2);
        assert.ok(STAMP.test(lines[0]) && lines[0].endsWith(" 2"), lines[0]);
        assert.ok(STAMP.test(lines[1]) && lines[1].endsWith(" 3"), lines[1]);

        vm.log([]);
        vm.buffer(300);
        vm.upperLimit(3);
        vm._processCurrentLogData(["1", "2", "3", "4"]);
        assert.strictEqual(vm.log()[3].line, "--- too many lines to buffer, cut off ---");
    }
);

QUnit.test(
    "server timestamps are kept without doubling in current and history data",
    function (assert) {
        const vm = this.vm;
        this.settings.terminal_showTimestamps(true);

        const current = "2026-01-02 03:04:05 Recv: ok";
        vm._processCurrentLogData([current]);
        assert.strictEqual(vm.log()[0].line, current);
        assert.strictEqual(vm.log()[0].type, "recv");

        const history = "2026-01-02 03:05:00 Send: M115";
        vm._processHistoryLogData([history]);
        assert.strictEqual(vm.log()[0].line, history);
        assert.strictEqual(vm.log()[0].type, "send");
        assert.deepEqual(vm.plainLogLines(), [history]);
    }
);

QUnit.test("history lines are not stamped", function (assert) {
    const vm = this.vm;

    this.settings.terminal_showTimestamps(true);
    vm._processHistoryLogData(["Recv: old"]);

    assert.strictEqual(vm.log()[0].line, "Recv: old");
    assert.deepEqual(vm.plainLogLines(), ["Recv: old"]);
});

QUnit.test(
    "toggling applies to new lines only and leaves buffered lines alone",
    function (assert) {
        const vm = this.vm;

        vm._processCurrentLogData(["before"]);
        this.settings.terminal_showTimestamps(true);
        vm._processCurrentLogData(["during"]);
        this.settings.terminal_showTimestamps(false);
        vm._processCurrentLogData(["after"]);

        const lines = vm.log().map((entry) => entry.line);
        assert.strictEqual(lines[0], "before");
        assert.ok(STAMP.test(lines[1]) && lines[1].endsWith(" during"), lines[1]);
        assert.strictEqual(lines[2], "after");
    }
);

QUnit.test("copy output matches what is displayed, stamps included", function (assert) {
    const vm = this.vm;
    const original = window.copyToClipboard;
    let copied = undefined;
    window.copyToClipboard = function (text) {
        copied = text;
    };

    try {
        this.settings.terminal_showTimestamps(true);
        vm._processCurrentLogData(["Recv: ok", "Send: M115"]);

        vm.copyAll();
        assert.strictEqual(
            copied,
            vm
                .log()
                .map((entry) => entry.line)
                .join("\n")
        );
        assert.ok(STAMP.test(copied.split("\n")[0]), copied);

        vm.enableFancyFunctionality(false);
        vm._processCurrentLogData(["Recv: plain"]);
        vm.copyAll();
        assert.strictEqual(copied, vm.plainLogLines().join("\n"));
        assert.ok(copied.split("\n")[0].endsWith(" Recv: plain"), copied);
    } finally {
        window.copyToClipboard = original;
    }
});

QUnit.test("suppressed commands notify according to the setting", function (assert) {
    const vm = this.vm;

    vm.onEventCommandSuppressed({
        severity: "warn",
        command: "M117",
        message: "not sent"
    });
    assert.strictEqual(notices.length, 0, "never notifies by default");

    this.settings.settings.feature.notifySuppressedCommands("warn");
    vm.onEventCommandSuppressed({
        severity: "info",
        command: "M117",
        message: "info"
    });
    assert.strictEqual(notices.length, 0, "info is ignored in warn mode");

    vm.onEventCommandSuppressed({
        severity: "warn",
        command: "M117",
        message: "blocked"
    });
    assert.strictEqual(notices.length, 1);
    assert.strictEqual(notices[0].type, "error");
    assert.strictEqual(notices[0].title, "Suppressed command");
});
