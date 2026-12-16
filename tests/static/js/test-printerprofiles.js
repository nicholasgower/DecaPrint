QUnit.module("PrinterProfilesViewModel", {
    beforeEach: function () {
        this.registration = OCTOPRINT_VIEWMODELS.find(
            (entry) => entry.construct.name === "PrinterProfilesViewModel"
        );

        this.listResponse = {profiles: [profileData()]};
        this.added = [];
        this.updated = [];
        this.deleted = [];

        window.OctoPrint = {
            printerprofiles: {
                list: () => $.Deferred().resolve(this.listResponse).promise(),
                add: (profile) => {
                    this.added.push(profile);
                    return $.Deferred().resolve().promise();
                },
                update: (id, profile) => {
                    this.updated.push({id: id, profile: profile});
                    return $.Deferred().resolve().promise();
                },
                delete: (id, options) => {
                    this.deleted.push({id: id, options: options});
                    return $.Deferred().resolve().promise();
                }
            }
        };

        const loginState = {hasPermission: () => true};
        const access = {permissions: {CONNECTION: "CONNECTION"}};

        this.vm = new this.registration.construct([loginState, access]);
    }
});

// a profile as the API returns it, with the fields the editor reads
function profileData(overrides) {
    const data = {
        id: "default",
        name: "Default",
        color: "default",
        model: "Generic",
        default: true,
        current: false,
        volume: {
            formFactor: "rectangular",
            width: 200,
            depth: 200,
            height: 200,
            origin: "lowerleft",
            custom_box: false
        },
        heatedBed: true,
        heatedChamber: false,
        axes: {
            x: {speed: 6000, inverted: false},
            y: {speed: 6000, inverted: false},
            z: {speed: 200, inverted: false},
            e: {speed: 300, inverted: false}
        },
        extruder: {
            count: 1,
            offsets: [[0, 0]],
            nozzleDiameter: 0.4,
            sharedNozzle: false,
            defaultExtrusionLength: 5
        }
    };

    return $.extend(true, data, overrides || {});
}

function vm(context) {
    return context.vm;
}

QUnit.test("the editor maps profile data onto its observables", function (assert) {
    const editor = vm(this).createProfileEditor(
        profileData({
            id: "dual",
            name: "Dual",
            volume: {
                formFactor: "circular",
                width: 220,
                depth: 300,
                height: 250,
                origin: "center"
            },
            extruder: {
                count: 2,
                offsets: [
                    [0, 0],
                    [10, -5]
                ]
            }
        })
    );

    assert.strictEqual(editor.identifier(), "dual");
    assert.strictEqual(editor.volumeFormFactor(), "circular");
    assert.strictEqual(editor.volumeOrigin(), "center");
    assert.strictEqual(editor.extruders(), 2);
    assert.strictEqual(editor.koExtruderOffsets().length, 1);
    assert.strictEqual(editor.koExtruderOffsets()[0].x(), 10);
    assert.strictEqual(editor.koExtruderOffsets()[0].y(), -5);
});

QUnit.test("a circular volume only offers a centered origin", function (assert) {
    const editor = vm(this).createProfileEditor(profileData());

    assert.deepEqual(
        editor.availableOrigins().map((origin) => origin.key),
        ["lowerleft", "center"]
    );

    editor.volumeFormFactor("circular");
    assert.strictEqual(editor.volumeOrigin(), "center");
    assert.deepEqual(
        editor.availableOrigins().map((origin) => origin.key),
        ["center"]
    );
});

QUnit.test("toProfileData mirrors a circular depth and keeps offsets", function (assert) {
    const editor = vm(this).createProfileEditor(
        profileData({
            id: "round",
            name: "Round",
            volume: {formFactor: "circular", width: 220, depth: 300, height: 250},
            extruder: {
                count: 2,
                offsets: [
                    [0, 0],
                    [12, 3]
                ]
            }
        })
    );

    const data = editor.toProfileData();
    assert.strictEqual(data.volume.width, 220);
    assert.strictEqual(data.volume.depth, 220, "depth follows width");
    assert.deepEqual(data.extruder.offsets, [
        [0, 0],
        [12, 3]
    ]);
});

QUnit.test("invalid numbers fall back to the profile defaults", function (assert) {
    const editor = vm(this).createProfileEditor(profileData());

    editor.volumeWidth("not a number");
    editor.axisXSpeed(0);
    editor.extruders(0);
    editor.defaultExtrusionLength("");

    const data = editor.toProfileData();
    assert.strictEqual(data.volume.width, 200);
    assert.strictEqual(data.axes.x.speed, 6000);
    assert.strictEqual(data.extruder.count, 1);
    assert.strictEqual(data.extruder.defaultExtrusionLength, 5);
});

QUnit.test("name and size validation drive editor validity", function (assert) {
    const editor = vm(this).createProfileEditor(profileData());

    editor.name("");
    assert.ok(editor.nameInvalid());
    assert.notOk(editor.valid());

    editor.name("Some Printer");
    assert.notOk(editor.nameInvalid());
    assert.ok(editor.valid());

    editor.volumeHeight(0);
    assert.ok(editor.sizeInvalid());
    assert.notOk(editor.valid());
});

QUnit.test("identifier placeholders are sanitized from the name", function (assert) {
    const editor = vm(this).createProfileEditor();

    editor.name("My Printer (v2)");
    assert.strictEqual(editor.identifierPlaceholder(), "my_printer_(v2)");
    assert.notOk(editor.identifierInvalid(), "no collision yet");

    editor.identifier("invalid identifier!");
    assert.ok(editor.identifierInvalid());
    assert.ok(/Invalid characters/.test(editor.identifierInvalidText()));
});

QUnit.test("a new editor cannot reuse an existing identifier", function (assert) {
    this.listResponse = {
        profiles: [profileData({id: "my_printer", name: "My Printer"})]
    };
    vm(this).fromResponse(this.listResponse);

    const editor = vm(this).createProfileEditor();
    editor.fromProfileData(undefined);
    editor.name("My Printer");

    assert.ok(editor.identifierInvalid());
    assert.ok(/already exists/.test(editor.identifierInvalidText()));

    editor.identifier("unique");
    assert.notOk(editor.identifierInvalid());
});

QUnit.test(
    "default and current profiles cannot be removed or promoted",
    function (assert) {
        vm(this).fromResponse({
            profiles: [
                profileData({id: "default", name: "A", default: true, current: false}),
                profileData({id: "current", name: "B", default: false, current: true}),
                profileData({id: "other", name: "C", default: false, current: false})
            ]
        });
        const data = vm(this).profiles.allItems;

        assert.notOk(vm(this).canMakeDefault(data[0]), "already the default");
        assert.ok(vm(this).canMakeDefault(data[2]));
        assert.notOk(vm(this).canRemove(data[0]), "default cannot be removed");
        assert.notOk(vm(this).canRemove(data[1]), "current cannot be removed");
        assert.ok(vm(this).canRemove(data[2]));
    }
);

QUnit.test("bounding boxes follow the origin", function (assert) {
    const editor = vm(this).createProfileEditor(profileData());

    assert.deepEqual(editor.defaultBoundingBox(200, 100, 50, "lowerleft"), {
        x_min: 0,
        y_min: 0,
        z_min: 0,
        x_max: 200,
        y_max: 100,
        z_max: 50
    });
    assert.deepEqual(editor.defaultBoundingBox(200, 100, 50, "center"), {
        x_min: -100,
        y_min: -50,
        z_min: 0,
        x_max: 100,
        y_max: 50,
        z_max: 50
    });
});

QUnit.test("a custom bounding box is widened against the default", function (assert) {
    const editor = vm(this).createProfileEditor(
        profileData({
            volume: {
                custom_box: {
                    x_min: -10,
                    y_min: -20,
                    z_min: 0,
                    x_max: 100,
                    y_max: 100,
                    z_max: 50
                }
            }
        })
    );

    assert.ok(editor.customBoundingBox());
    const data = editor.toProfileData();
    assert.deepEqual(data.volume.custom_box, {
        x_min: -10,
        y_min: -20,
        z_min: 0,
        x_max: 200,
        y_max: 200,
        z_max: 200
    });
});

QUnit.test("fromResponse identifies default and current profiles", function (assert) {
    vm(this).fromResponse({
        profiles: [
            profileData({id: "b", name: "B", default: false, current: true}),
            profileData({id: "a", name: "A", default: true, current: false})
        ]
    });

    assert.strictEqual(vm(this).defaultProfile(), "a");
    assert.strictEqual(vm(this).currentProfile(), "b");
    assert.strictEqual(vm(this).profiles.allSize(), 2);
    assert.strictEqual(vm(this).profiles.items()[0].id, "a", "sorted by name");

    const current = vm(this).currentProfileData();
    assert.strictEqual(current.id(), "b");
    assert.ok(vm(this).profiles.allItems[1].iscurrent());
});

QUnit.test("a missing current profile falls back to clean defaults", function (assert) {
    vm(this).fromResponse({
        profiles: [profileData({id: "a", name: "A", default: true, current: false})]
    });

    assert.strictEqual(vm(this).currentProfile(), "");
    assert.strictEqual(vm(this).currentProfileData().id(), "");
    assert.strictEqual(vm(this).currentProfileData().extruder.count(), 1);
});

QUnit.test("the submit button follows validity and request state", function (assert) {
    assert.notOk(vm(this).enableEditorSubmitButton(), "a blank name is invalid");

    vm(this).editor.name("Some Printer");
    assert.ok(vm(this).enableEditorSubmitButton());

    vm(this).requestInProgress(true);
    assert.notOk(vm(this).enableEditorSubmitButton());
});

QUnit.test("makeDefault sends an update with the default flag", function (assert) {
    vm(this).makeDefault({id: "custom"});

    assert.strictEqual(this.updated.length, 1);
    assert.deepEqual(this.updated[0].profile, {id: "custom", default: true});
    assert.notOk(vm(this).requestInProgress());
});

QUnit.test("addProfile posts the editor data and refreshes", function (assert) {
    const editor = vm(this).createProfileEditor(
        profileData({id: "new", name: "New Printer"})
    );
    editor.identifier("new");
    vm(this).editor = editor;

    vm(this).addProfile();
    assert.strictEqual(this.added.length, 1);
    assert.strictEqual(this.added[0].id, "new");
    assert.strictEqual(this.added[0].name, "New Printer");
    assert.notOk(vm(this).requestInProgress());
});

QUnit.test("updateProfile posts the editor data", function (assert) {
    const editor = vm(this).createProfileEditor(
        profileData({id: "existing", name: "Existing"})
    );
    editor.volumeWidth(300);
    vm(this).editor = editor;

    vm(this).updateProfile();
    assert.strictEqual(this.updated.length, 1);
    assert.strictEqual(this.updated[0].id, "existing");
    assert.strictEqual(this.updated[0].profile.volume.width, 300);
});

QUnit.test(
    "the editor maps the profile after-connection script override",
    function (assert) {
        const editor = vm(this).createProfileEditor(
            profileData({
                id: "scripted",
                name: "Scripted",
                scripts: {gcode: {afterPrinterConnected: "M117 profile\nG28"}}
            })
        );

        assert.strictEqual(
            editor.scriptsGcodeAfterPrinterConnected(),
            "M117 profile\nG28"
        );
        assert.deepEqual(editor.toProfileData().scripts, {
            gcode: {afterPrinterConnected: "M117 profile\nG28"}
        });
    }
);

QUnit.test("empty profile script overrides are sent as null", function (assert) {
    const editor = vm(this).createProfileEditor(profileData());
    assert.strictEqual(editor.scriptsGcodeAfterPrinterConnected(), "");

    editor.name("Blank Script");
    editor.scriptsGcodeAfterPrinterConnected("  \n ");
    assert.deepEqual(editor.toProfileData().scripts, {
        gcode: {afterPrinterConnected: null}
    });

    editor.scriptsGcodeAfterPrinterConnected("M117 profile");
    assert.deepEqual(editor.toProfileData().scripts, {
        gcode: {afterPrinterConnected: "M117 profile"}
    });
});
