QUnit.module("SlicingViewModel", {
    beforeEach: function () {
        const registration = OCTOPRINT_VIEWMODELS.find(
            (entry) => entry.construct.name === "SlicingViewModel"
        );

        this.allowed = true;
        this.printerProfiles = {currentProfile: () => "myprofile"};
        this.printerState = {
            isPrinting: ko.observable(false),
            isPaused: ko.observable(false)
        };
        this.loginState = {hasPermission: () => this.allowed};
        this.access = {permissions: {SLICE: "SLICE"}};

        this.vm = new registration.construct([
            this.loginState,
            this.printerProfiles,
            this.printerState,
            this.access
        ]);

        sliceCalls.length = 0;
        listCalls = 0;
        window.slicingData = {
            cura: {
                key: "cura",
                displayName: "Cura",
                configured: true,
                default: true,
                sameDevice: true,
                profiles: {
                    default: {key: "default", displayName: "Default", default: true},
                    fine: {key: "fine", displayName: "Fine", default: false}
                },
                extensions: {source: ["stl", "obj"], destination: ["gcode"]}
            },
            prusa: {
                key: "prusa",
                configured: false,
                default: false,
                sameDevice: false,
                profiles: {},
                extensions: {source: ["stl"], destination: ["gcode"]}
            }
        };
    }
});

function prepare(context) {
    context.vm.fromResponse(slicingData);
    return context.vm;
}

QUnit.test("a response lists every slicer and marks the default", function (assert) {
    const vm = prepare(this);

    assert.strictEqual(vm.slicers().length, 2);
    assert.strictEqual(vm.slicers()[0].name, "Cura");
    assert.strictEqual(vm.slicers()[1].name, "prusa", "the key is the fallback name");
    assert.strictEqual(vm.slicers()[1].configured, false);
    assert.strictEqual(vm.defaultSlicer, "cura");
});

QUnit.test("matching slicers follow the file extension", function (assert) {
    const vm = prepare(this);

    vm.file("MODEL.STL");
    assert.deepEqual(
        vm.matchingSlicers().map((slicer) => slicer.key),
        ["cura"],
        "only configured slicers match"
    );
    assert.strictEqual(vm.slicer(), "cura", "the default slicer is selected");
    assert.strictEqual(vm.profiles().length, 2);

    vm.file("part.3mf");
    assert.strictEqual(vm.matchingSlicers().length, 0);
    assert.strictEqual(vm.slicer(), undefined);
    assert.strictEqual(vm.profiles().length, 0);
});

QUnit.test("profiles are read per slicer and reset with no slicer", function (assert) {
    const vm = prepare(this);

    vm.profilesForSlicer("cura");
    assert.deepEqual(
        vm.profiles().map((profile) => profile.name),
        ["Default", "Fine"]
    );
    assert.strictEqual(vm.profile(), "default");
    assert.strictEqual(vm.defaultProfile, "default");

    vm.metadataForSlicer("prusa");
    assert.strictEqual(vm.slicerSameDevice(), false);

    vm.resetMetadata();
    assert.ok(vm.slicerSameDevice(), "the same device flag resets to true");

    vm.resetProfiles();
    assert.strictEqual(vm.profiles().length, 0);
});

QUnit.test("the dialog is only enabled with a configured slicer", function (assert) {
    const vm = this.vm;

    assert.notOk(vm.enableSlicingDialog());

    vm.fromResponse(slicingData);
    assert.ok(vm.enableSlicingDialog());
    assert.ok(vm.enableSlicingDialogForFile("model.stl"));
    assert.notOk(vm.enableSlicingDialogForFile("model.3mf"));

    vm.fromResponse({});
    assert.notOk(vm.enableSlicingDialog());
});

QUnit.test("the slice button needs a name, slicer and profile", function (assert) {
    const vm = prepare(this);

    vm.destinationFilename("model");
    vm.file("model.stl");
    vm.slicer("cura");
    vm.profile("default");
    assert.ok(vm.enableSliceButton());

    vm.destinationFilename(" ");
    assert.notOk(vm.enableSliceButton());
    assert.strictEqual(
        vm.sliceButtonTooltip(),
        "Cannot slice, not all parameters specified"
    );

    vm.destinationFilename("model");
    vm.profile(undefined);
    assert.notOk(vm.enableSliceButton());

    vm.profile("default");
    this.printerState.isPrinting(true);
    assert.notOk(vm.enableSliceButton(), "printing blocks the same device");
    assert.strictEqual(
        vm.sliceButtonTooltip(),
        "Cannot slice on the same device while printing"
    );

    vm.slicerSameDevice(false);
    assert.ok(vm.enableSliceButton(), "another device may slice while printing");
    assert.strictEqual(vm.sliceButtonTooltip(), "Start the slicing process");
});

QUnit.test("slicing sends the destination and after-slicing action", function (assert) {
    const vm = prepare(this);

    vm.file("folder/model.stl");
    vm.path = "folder";
    vm.destinationFilename("model");
    vm.slicer("cura");
    vm.profile("default");
    vm.printerProfile("myprofile");
    vm.afterSlicing("print");

    vm.slice();

    assert.deepEqual(sliceCalls, [
        [
            undefined,
            "folder/model.stl",
            {
                slicer: "cura",
                profile: "default",
                printerProfile: "myprofile",
                destination: "model.gcode",
                path: "folder",
                print: true
            }
        ]
    ]);
    assert.strictEqual(vm.destinationFilename(), undefined);
});

QUnit.test("an existing destination extension is not doubled", function (assert) {
    const vm = prepare(this);

    vm.destinationFilename("model.gcode");
    vm.file("model.stl");
    vm.slicer("cura");
    vm.profile("default");
    vm.printerProfile("myprofile");
    vm.afterSlicing("select");

    vm.slice();

    assert.strictEqual(sliceCalls[0][2].destination, "model.gcode");
    assert.strictEqual(sliceCalls[0][2].select, true);
    assert.notOk("print" in sliceCalls[0][2]);
});

QUnit.test("a disabled slice button sends nothing", function (assert) {
    const vm = prepare(this);

    vm.destinationFilename("");
    vm.slice();

    assert.strictEqual(sliceCalls.length, 0);
});

QUnit.test("the destination extension follows the slicer data", function (assert) {
    const vm = prepare(this);

    assert.strictEqual(vm.destinationExtension(), "???", "no slicer selected");

    vm.file("model.stl");
    vm.slicer("cura");
    assert.strictEqual(vm.destinationExtension(), "gcode");

    window.slicingData.cura.extensions = {source: ["stl"], destination: []};
    vm.fromResponse(window.slicingData);
    vm.slicer("cura");
    assert.strictEqual(vm.destinationExtension(), "???", "no destination extension");
});

QUnit.test("show prepares the dialog from the file path", function (assert) {
    const vm = prepare(this);

    vm.show("files", "folder/model.stl", true, "folder", {
        display: "friendly name.stl"
    });

    assert.strictEqual(vm.title(), "Slicing friendly name.stl");
    assert.strictEqual(vm.file(), "folder/model.stl");
    assert.strictEqual(vm.path, "folder");
    assert.strictEqual(vm.destinationFilename(), "friendly name");
    assert.strictEqual(vm.printerProfile(), "myprofile");
    assert.strictEqual(vm.afterSlicing(), "none");
    assert.strictEqual(listCalls, 1, "the slicer data is requested");
});

QUnit.test("showing is skipped without permission unless forced", function (assert) {
    const vm = this.vm;

    vm.show("files", "model.stl", false);
    assert.strictEqual(listCalls, 0);

    vm.show("files", "model.stl", true);
    assert.strictEqual(listCalls, 1);
    assert.strictEqual(vm.title(), "Slicing model.stl");
});
