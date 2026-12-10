QUnit.module("TimelapseViewModel", {
    beforeEach: function () {
        const registration = OCTOPRINT_VIEWMODELS.find(
            (entry) => entry.construct.name === "TimelapseViewModel"
        );

        this.allowed = true;
        this.settings = {
            webcam_snapshotWebcam: ko.observable("classic"),
            webcam_webcams: ko.observable([
                {
                    name: "classic",
                    canSnapshot: true,
                    snapshotDisplay: "Snapshot URL"
                },
                {name: "other", canSnapshot: false, snapshotDisplay: ""}
            ])
        };
        this.loginState = {hasPermission: () => this.allowed};
        this.access = {
            permissions: {
                TIMELAPSE_ADMIN: "TIMELAPSE_ADMIN",
                TIMELAPSE_LIST: "TIMELAPSE_LIST",
                TIMELAPSE_DOWNLOAD: "TIMELAPSE_DOWNLOAD",
                TIMELAPSE_DELETE: "TIMELAPSE_DELETE",
                TIMELAPSE_MANAGE_UNRENDERED: "TIMELAPSE_MANAGE_UNRENDERED"
            }
        };

        this.vm = new registration.construct([
            this.loginState,
            this.access,
            this.settings
        ]);

        timelapseCalls.length = 0;
        notices.length = 0;
        window.timelapseResponse = {config: {type: "off"}, files: [], unrendered: []};
    }
});

function timedConfig(overrides) {
    return Object.assign(
        {
            type: "timed",
            interval: 15,
            fps: 30,
            postRoll: 2,
            renderAfterPrint: "never"
        },
        overrides || {}
    );
}

QUnit.test("type selection drives the interval and dirty state", function (assert) {
    const vm = this.vm;

    vm.timelapseType("off");
    assert.notOk(vm.timelapseTypeSelected());
    assert.notOk(vm.intervalInputEnabled());

    vm.timelapseType("timed");
    assert.ok(vm.timelapseTypeSelected());
    assert.ok(vm.intervalInputEnabled(), "timed mode edits the interval");

    vm.timelapseType("zchange");
    assert.notOk(vm.intervalInputEnabled());

    vm.persist(false);
    assert.ok(vm.isTemporary(), "dirty and not persisted is temporary");
    vm.persist(true);
    assert.notOk(vm.isTemporary());

    vm.isPaused(true);
    assert.ok(vm.isBusy());
});

QUnit.test("a timed config fills the fields", function (assert) {
    const vm = this.vm;

    vm.fromConfig(timedConfig());

    assert.strictEqual(vm.timelapseType(), "timed");
    assert.strictEqual(vm.timelapseTimedInterval(), 15);
    assert.strictEqual(vm.timelapseFps(), 30);
    assert.strictEqual(vm.timelapsePostRoll(), 2);
    assert.strictEqual(vm.timelapseRenderAfterPrint(), "never");
    assert.notOk(vm.isDirty(), "loading a config is not a change");
    assert.notOk(vm.isTemporary());
});

QUnit.test("off and invalid values fall back to the defaults", function (assert) {
    const vm = this.vm;

    vm.fromConfig(timedConfig({retractionZHop: 3, minDelay: 7, interval: 12}));
    assert.strictEqual(vm.timelapseRetractionZHop(), 0, "timed config has no z-hop");

    vm.fromConfig({type: "off", interval: 0, fps: 0, postRoll: -1});
    assert.strictEqual(vm.timelapseType(), "off");
    assert.strictEqual(vm.timelapseTimedInterval(), 10);
    assert.strictEqual(vm.timelapseFps(), 25);
    assert.strictEqual(vm.timelapsePostRoll(), 0);
    assert.strictEqual(vm.timelapseMinDelay(), 5);
    assert.strictEqual(vm.timelapseRenderAfterPrint(), "always");
});

QUnit.test("a zchange config keeps its retraction and delay", function (assert) {
    const vm = this.vm;

    vm.fromConfig({
        type: "zchange",
        retractionZHop: 0.4,
        minDelay: 3,
        fps: 10
    });

    assert.strictEqual(vm.timelapseType(), "zchange");
    assert.strictEqual(vm.timelapseRetractionZHop(), 0.4);
    assert.strictEqual(vm.timelapseMinDelay(), 3);
    assert.strictEqual(vm.timelapseTimedInterval(), 10, "interval resets for zchange");
});

QUnit.test("a response fills the file lists and server config", function (assert) {
    const vm = this.vm;
    const config = timedConfig({interval: 12});
    const response = {
        config: config,
        files: [
            {name: "b.mp4", date: "2020-01-02", bytes: 200},
            {name: "a.mp4", date: "2020-01-01", bytes: 100}
        ],
        unrendered: [{name: "a_20200101", count: 3, bytes: 10, date: "2020-01-01"}]
    };

    vm.fromResponse(response);

    assert.strictEqual(vm.listHelper.allItems.length, 2);
    assert.strictEqual(vm.unrenderedListHelper.allItems.length, 1);
    assert.strictEqual(vm.serverConfig(), config);
    assert.strictEqual(vm.timelapseTimedInterval(), 12);
    assert.notOk(vm.isDirty());
});

QUnit.test("saving a timed timelapse sends the interval", function (assert) {
    const vm = this.vm;

    vm.timelapseType("timed");
    vm.timelapseTimedInterval(20);
    vm.timelapsePostRoll(1);
    vm.timelapseFps(30);
    vm.timelapseRenderAfterPrint("success");
    vm.persist(true);

    vm.save();

    const save = timelapseCalls.find((call) => call[0] === "saveConfig");
    assert.deepEqual(save[1], {
        type: "timed",
        postRoll: 1,
        fps: 30,
        renderAfterPrint: "success",
        stopOnLowDisk: true,
        save: true,
        interval: 20
    });
    assert.notOk(vm.isDirty(), "the response resets the dirty flag");
});

QUnit.test("saving a zchange timelapse sends the z-hop and delay", function (assert) {
    const vm = this.vm;

    vm.timelapseType("zchange");
    vm.timelapseRetractionZHop(0.2);
    vm.timelapseMinDelay(4);
    vm.save();

    const payload = timelapseCalls.find((call) => call[0] === "saveConfig")[1];
    assert.strictEqual(payload.retractionZHop, 0.2);
    assert.strictEqual(payload.minDelay, 4);
    assert.notOk("interval" in payload, "no interval for zchange");
});

QUnit.test("saving requires the admin permission", function (assert) {
    const vm = this.vm;
    this.allowed = false;

    vm.save();
    vm.reset();

    assert.strictEqual(
        timelapseCalls.filter((call) => call[0] === "saveConfig").length,
        0
    );
});

QUnit.test("reset restores the server configuration", function (assert) {
    const vm = this.vm;

    vm.fromResponse({config: timedConfig({interval: 12}), files: []});
    vm.timelapseTimedInterval(99);
    assert.ok(vm.isDirty());

    vm.reset();

    assert.strictEqual(vm.timelapseTimedInterval(), 12);
    assert.notOk(vm.isDirty());
});

QUnit.test(
    "render progress has strings for idle, animation and percent",
    function (assert) {
        const vm = this.vm;

        assert.strictEqual(vm.renderProgressString(), 0);
        assert.strictEqual(vm.renderProgressBarString(), "");

        vm.renderTarget("movie");
        vm.renderAnimation(true);
        assert.strictEqual(vm.renderProgressString(), 100);
        assert.strictEqual(vm.renderProgressBarString(), "Rendering movie...");

        vm.renderAnimation(false);
        vm.renderProgress(42);
        assert.strictEqual(vm.renderProgressString(), 42);
        assert.strictEqual(vm.renderProgressBarString(), "Rendering movie... (42%)");
    }
);

QUnit.test("the snapshot webcam decides whether snapping works", function (assert) {
    const vm = this.vm;

    assert.ok(vm.canSnapshot());
    assert.strictEqual(vm.snapshotDisplay(), "Snapshot URL");

    this.settings.webcam_snapshotWebcam("other");
    assert.notOk(vm.canSnapshot(), "a webcam without snapshot support cannot snap");

    this.settings.webcam_snapshotWebcam("missing");
    assert.notOk(vm.canSnapshot());
    assert.strictEqual(vm.snapshotDisplay(), "");
});

QUnit.test(
    "only mp4 files are previewable with the download permission",
    function (assert) {
        const vm = this.vm;

        assert.ok(vm.isTimelapseViewable({url: "downloads/a.mp4"}));
        assert.notOk(vm.isTimelapseViewable({url: "downloads/a.stl"}));

        this.allowed = false;
        assert.notOk(vm.isTimelapseViewable({url: "downloads/a.mp4"}));
    }
);

QUnit.test("marking files works for a page and for everything", function (assert) {
    const vm = this.vm;

    vm.fromResponse({
        config: timedConfig(),
        files: [
            {name: "a.mp4", date: "2020-01-01", bytes: 1},
            {name: "b.mp4", date: "2020-01-02", bytes: 2}
        ]
    });

    vm.markAllFiles();
    assert.deepEqual(vm.markedForFileDeletion().sort(), ["a.mp4", "b.mp4"]);

    vm.clearMarkedFiles();
    assert.strictEqual(vm.markedForFileDeletion().length, 0);

    vm.markFilesOnPage();
    assert.deepEqual(vm.markedForFileDeletion().sort(), ["a.mp4", "b.mp4"]);
});

QUnit.test("removing a file asks first and refreshes the list", function (assert) {
    const vm = this.vm;

    vm.removeFile("a.mp4");

    assert.deepEqual(timelapseCalls[0], ["delete", "a.mp4"]);
    assert.deepEqual(timelapseCalls[1], ["get"]);

    this.allowed = false;
    timelapseCalls.length = 0;
    vm.removeFile("b.mp4");
    assert.strictEqual(timelapseCalls.length, 0, "no permission, no delete");
});

QUnit.test(
    "stopOnLowDisk defaults on and survives a config round trip",
    function (assert) {
        const vm = this.vm;

        vm.fromConfig({type: "off"});
        assert.ok(vm.timelapseStopOnLowDisk(), "missing value defaults to stopping");

        vm.fromConfig(timedConfig({stopOnLowDisk: false}));
        assert.notOk(vm.timelapseStopOnLowDisk());
        assert.notOk(vm.isDirty(), "loading a config is not a change");
    }
);

QUnit.test(
    "a disk full capture shows the notice until the next print",
    function (assert) {
        const vm = this.vm;

        assert.notOk(vm.captureDiskFull());

        vm.onEventCaptureDiskFull({gcode: "benchy.gcode", free: 1, critical: 1000});

        assert.ok(vm.captureDiskFull(), "tab notice is visible");
        assert.strictEqual(notices.length, 1);
        assert.strictEqual(notices[0].title, "Timelapse capture stopped - disk full");
        assert.strictEqual(notices[0].type, "error");

        vm.onEventPrintStarted({});
        assert.notOk(vm.captureDiskFull(), "next print clears the notice");
    }
);

QUnit.test("a failed movie render clears the progress and notifies", function (assert) {
    const vm = this.vm;

    vm.renderTarget("movie");
    vm.renderAnimation(true);
    vm.onEventMovieFailed({reason: "no_frames", movie_prefix: "movie"});

    assert.strictEqual(vm.renderTarget(), undefined);
    assert.notOk(vm.renderAnimation());
    assert.strictEqual(notices.length, 1);
    assert.strictEqual(notices[0].title, "Cannot render timelapse");
    assert.strictEqual(notices[0].type, "error");
});
