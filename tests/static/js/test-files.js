QUnit.module("FilesViewModel", {
    beforeEach: function () {
        this.permissions = [
            "FILES_UPLOAD",
            "FILES_DELETE",
            "FILES_SELECT",
            "FILES_LIST",
            "PRINT",
            "SLICE",
            "CONTROL"
        ];
        this.vm = makeVm(this);
        fileCalls.length = 0;

        // the viewmodel would wire the dropzone and the upload button on the
        // real page; neither exists here and neither is under test
        this.vm.evaluateDropzone = () => {};
        this.vm.updateButton = () => {};
    }
});

function makeVm(context) {
    const registration = OCTOPRINT_VIEWMODELS.find(
        (entry) => entry.construct.name === "FilesViewModel"
    );

    const settings = {
        server_diskspace_warning: ko.observable(1000),
        server_diskspace_critical: ko.observable(100),
        feature_rememberFileFolder: ko.observable(false),
        feature_fileDeleteConfirmation: ko.observable(false),
        feature_printStartConfirmation: ko.observable(false),
        feature_modelSizeDetection: ko.observable(false),
        feature_uploadOverwriteConfirmation: ko.observable(false),
        feature_enableDragDropUpload: ko.observable(false),
        appearance_fuzzyTimes: ko.observable(false),
        settings: {
            appearance: {
                showInternalFilename: ko.observable(true),
                thumbnails: {
                    filelistEnabled: ko.observable(false),
                    filelistScale: ko.observable(33),
                    filelistAlignment: ko.observable("left"),
                    filelistPreview: ko.observable(false)
                }
            },
            feature: {enableDragDropUpload: ko.observable(false)}
        }
    };
    const loginState = {
        hasPermission: (permission) => context.permissions.indexOf(permission) >= 0,
        hasAllPermissions: function () {
            return Array.from(arguments).every(
                (permission) => context.permissions.indexOf(permission) >= 0
            );
        },
        currentUser: ko.observable("admin")
    };
    const printerState = {
        busyFiles: ko.observableArray([]),
        isSdReady: ko.observable(true),
        print: () => context.printCalls.push("print")
    };
    const slicing = {
        show: () => {},
        enableSlicingDialog: ko.observable(false)
    };
    const printerProfiles = {currentProfileData: ko.observable(undefined)};
    const access = {
        permissions: {
            FILES_UPLOAD: "FILES_UPLOAD",
            FILES_DELETE: "FILES_DELETE",
            FILES_SELECT: "FILES_SELECT",
            FILES_LIST: "FILES_LIST",
            PRINT: "PRINT",
            SLICE: "SLICE",
            CONTROL: "CONTROL"
        }
    };

    const vm = new registration.construct([
        settings,
        loginState,
        printerState,
        slicing,
        printerProfiles,
        access
    ]);

    // test-only handles
    vm._printerState = printerState;
    return vm;
}

function setStorage(vm, files, overrides) {
    const storage = Object.assign(
        {
            key: "local",
            name: "Local",
            files: files,
            capabilities: {},
            usage: {}
        },
        overrides || {}
    );
    vm.storageFiles({local: storage});
}

function file(name, extra) {
    return Object.assign(
        {
            origin: "local",
            path: name,
            display: name,
            name: name,
            type: "machinecode",
            size: 100,
            date: 1
        },
        extra || {}
    );
}

function folder(name, extra) {
    return Object.assign(
        {origin: "local", path: name, display: name, name: name, type: "folder"},
        extra || {}
    );
}

QUnit.test(
    "moveDestinationFullpath joins the destination and file name",
    function (assert) {
        const vm = this.vm;

        vm.moveSourceFilename("a.gcode");
        vm.moveDestinationFilename("b.gcode");
        vm.moveDestination("/folder/");
        assert.strictEqual(vm.moveDestinationFullpath(), "/folder/b.gcode");

        vm.moveDestination("/folder");
        assert.strictEqual(vm.moveDestinationFullpath(), "/folder/b.gcode");

        vm.moveDestinationFilename("a.gcode");
        vm.moveDestination("/folder/a.gcode");
        assert.strictEqual(
            vm.moveDestinationFullpath(),
            "/folder/a.gcode",
            "an unchanged name keeps the destination as is"
        );
    }
);

QUnit.test(
    "moveButtonText distinguishes rename, move and move & rename",
    function (assert) {
        const vm = this.vm;

        vm.moveSource("/a/");
        vm.moveDestination("/a/");
        vm.moveSourceFilename("a.gcode");
        vm.moveDestinationFilename("a.gcode");
        assert.strictEqual(vm.moveButtonText(), "Rename");

        vm.moveDestination("/b/");
        assert.strictEqual(vm.moveButtonText(), "Move");

        vm.moveDestinationFilename("a2.gcode");
        assert.strictEqual(vm.moveButtonText(), "Move & Rename");
    }
);

QUnit.test(
    "moveButtonEnabled requires a change and honours the destination",
    function (assert) {
        const vm = this.vm;
        vm.moveSource("/a/");
        vm.moveDestination("/a/");
        vm.moveSourceFilename("a.gcode");
        vm.moveDestinationFilename("a.gcode");
        vm.moveSourceFilenameInternal("a.gcode");
        vm.moveDestinationFilenameInternal("a.gcode");
        vm.moveDestinationExists(false);

        assert.notOk(vm.moveButtonEnabled(), "nothing changed");

        vm.moveDestinationFilename("b.gcode");
        vm.moveDestinationFilenameInternal("b.gcode");
        assert.ok(vm.moveButtonEnabled(), "a new name is a change");

        vm.moveDestinationExists(true);
        assert.notOk(
            vm.moveButtonEnabled(),
            "an existing different file blocks the move"
        );

        vm.moveDestinationFilenameInternal("a.gcode");
        assert.ok(
            vm.moveButtonEnabled(),
            "overwriting the same internal name is allowed"
        );

        vm.movingFileOrFolder(true);
        assert.notOk(vm.moveButtonEnabled(), "no move while one is running");
    }
);

QUnit.test("moveErrorText reports an existing destination", function (assert) {
    const vm = this.vm;

    vm.moveDestinationExists(true);
    vm.moveSourceFilenameInternal("a.gcode");
    vm.moveDestinationFilenameInternal("b.gcode");
    assert.strictEqual(vm.moveErrorText(), "Destination already exists!");

    vm.moveDestinationFilenameInternal("a.gcode");
    vm.moveError("boom");
    assert.strictEqual(vm.moveErrorText(), "boom", "same name falls back to the error");

    vm.moveDestinationExists(false);
    assert.strictEqual(vm.moveErrorText(), "boom");
});

QUnit.test("folderList flattens the folder tree", function (assert) {
    const vm = this.vm;

    setStorage(vm, [
        folder("a", {
            children: [
                folder("a/b"),
                file("a/c.gcode", {path: "a/c.gcode", display: "c.gcode"})
            ]
        }),
        folder("c")
    ]);
    assert.deepEqual(vm.folderList(), ["/", "/a/", "/a/b/", "/c/"]);

    vm.storageFiles({});
    assert.deepEqual(vm.folderList(), ["/"], "an unknown storage falls back to the root");
});

QUnit.test(
    "storage capabilities gate uploads and folders while printing",
    function (assert) {
        const vm = this.vm;

        setStorage(vm, [], {
            capabilities: {
                write_file: true,
                add_folder: true,
                thumbnails: true,
                concurrent_printing: true
            }
        });
        assert.ok(vm.storageCanUpload("local"));
        assert.ok(vm.storageCanAddFolder("local"));
        assert.ok(vm.storageHasThumbnails("local"));

        vm.isPrinting(true);
        assert.ok(
            vm.storageCanUpload("local"),
            "concurrent printing keeps the storage writable"
        );

        vm.storageFiles({
            local: {
                key: "local",
                name: "Local",
                files: [],
                capabilities: {write_file: true, add_folder: true},
                usage: {}
            }
        });
        assert.notOk(
            vm.storageCanUpload("local"),
            "no concurrent printing while printing"
        );

        assert.notOk(vm.storageCanUpload("printer"), "an unknown storage cannot upload");
    }
);

QUnit.test(
    "free and total space strings use the current storage usage",
    function (assert) {
        const vm = this.vm;

        setStorage(vm, [], {usage: {free: 1024, total: 2048}});
        assert.strictEqual(vm.freeSpaceString(), "1.0KB");
        assert.strictEqual(vm.totalSpaceString(), "2.0KB");

        setStorage(vm, [], {usage: {}});
        assert.strictEqual(vm.freeSpaceString(), "-");
    }
);

QUnit.test("disk usage warnings follow the configured thresholds", function (assert) {
    const vm = this.vm;

    setStorage(vm, [], {usage: {free: 500, total: 10000}});
    assert.ok(vm.diskusageWarning());
    assert.notOk(vm.diskusageCritical());
    assert.strictEqual(
        vm.diskusageString(),
        "Your available free disk space is starting to run low."
    );

    setStorage(vm, [], {usage: {free: 50, total: 10000}});
    assert.ok(vm.diskusageCritical());
    assert.strictEqual(
        vm.diskusageString(),
        "Your available free disk space is critically low."
    );

    setStorage(vm, [], {usage: {free: 5000, total: 10000}});
    assert.notOk(vm.diskusageWarning());
    assert.strictEqual(vm.diskusageString(), "Your current disk usage.");
});

QUnit.test(
    "itemsForStorage and changeStorage ignore unknown storages",
    function (assert) {
        const vm = this.vm;
        const gcode = file("a.gcode");

        setStorage(vm, [gcode]);
        assert.deepEqual(vm.itemsForStorage("local"), [gcode]);
        assert.deepEqual(vm.itemsForStorage("printer"), []);

        vm.changeStorage("printer");
        assert.strictEqual(vm.currentStorage(), "local");
    }
);

QUnit.test("download and thumbnail links come from the refs", function (assert) {
    const vm = this.vm;

    assert.strictEqual(
        vm.downloadLink({refs: {download: "/download/a.gcode"}}),
        "/download/a.gcode"
    );
    assert.strictEqual(vm.downloadLink({}), false);
    assert.strictEqual(vm.thumbnailLink({refs: {thumbnail: "/thumb.png"}}), "/thumb.png");
});

QUnit.test("folderDestinations lists only folders", function (assert) {
    const vm = this.vm;
    const aFolder = folder("a");
    setStorage(vm, [aFolder, file("a.gcode")]);

    assert.deepEqual(vm.folderDestinations(), [aFolder]);
});

QUnit.test("filesAndFolders orders by list style", function (assert) {
    const vm = this.vm;
    const aFolder = folder("A folder");
    const aFile = file("0.gcode");

    vm.listHelper.updateItems([aFolder, aFile]);

    vm.listStyle("folders_files");
    assert.deepEqual(
        vm.filesAndFolders().map((item) => item.type),
        ["folder", "machinecode"]
    );

    vm.listStyle("files_folders");
    assert.deepEqual(
        vm.filesAndFolders().map((item) => item.type),
        ["machinecode", "folder"]
    );

    vm.listStyle("mixed");
    assert.deepEqual(
        vm.filesAndFolders().map((item) => item.name),
        ["0.gcode", "A folder"],
        "any other style keeps the name sorting"
    );
});

QUnit.test("highlightFile selects the matching entry", function (assert) {
    const vm = this.vm;
    const aFile = file("a.gcode");
    const bFile = file("b.gcode");
    const aFolder = folder("folder");

    vm.listHelper.updateItems([aFile, aFolder]);
    vm.highlightFile({origin: "local", path: "b.gcode"});
    assert.strictEqual(
        vm.listHelper.selectedItem(),
        undefined,
        "unknown files select nothing"
    );

    vm.listHelper.updateItems([aFile, bFile]);
    vm.highlightFile({origin: "local", path: "b.gcode"});
    assert.strictEqual(vm.listHelper.selectedItem(), bFile);

    vm.listHelper.updateItems([aFolder]);
    vm.highlightFile({origin: "local", path: "folder/b.gcode"});
    assert.strictEqual(
        vm.listHelper.selectedItem(),
        aFolder,
        "a file selects its containing folder"
    );

    vm.highlightFile({});
    assert.strictEqual(vm.listHelper.selectedItem(), undefined);
});

QUnit.test(
    "enableRemove and enableMove respect capabilities and permissions",
    function (assert) {
        const vm = this.vm;
        const gcode = file("a.gcode");

        setStorage(vm, [gcode], {
            capabilities: {
                remove_file: true,
                move_file: true,
                remove_folder: true,
                move_folder: true
            }
        });

        assert.ok(vm.enableRemove(gcode));
        assert.ok(vm.enableMove(gcode));

        vm._printerState.busyFiles(["local:a.gcode"]);
        assert.notOk(vm.enableRemove(gcode), "a busy file cannot be removed");
        assert.notOk(vm.enableMove(gcode), "a busy file cannot be moved");

        this.permissions = ["FILES_UPLOAD"];
        assert.notOk(vm.enableRemove(gcode), "missing delete permission");
        assert.notOk(vm.enableMove(gcode), "moving needs delete permission");
    }
);

QUnit.test("mutating file operations send the expected payload", function (assert) {
    const vm = this.vm;
    setStorage(vm, []);
    vm.addFolderDialog = {modal: () => {}};
    vm.moveDialog = {modal: () => {}};
    vm.requestData = () => $.Deferred().resolve().promise();

    vm.addFolderName("newfolder");
    vm.addFolder();
    assert.deepEqual(fileCalls[0], ["createFolder", ["local", "newfolder", ""]]);
    assert.notOk(vm.addingFolder(), "the dialog is released after the request");

    vm.moveEntry({display: "a.gcode"});
    vm.moveFileOrFolder("a.gcode", "/folder/a.gcode");
    assert.deepEqual(fileCalls[1], ["move", ["local", "a.gcode", "/folder/a.gcode"]]);
    assert.notOk(vm.movingFileOrFolder());

    vm._removeEntry({origin: "local", path: "a.gcode"});
    assert.deepEqual(fileCalls[2], ["delete", ["local", "a.gcode"]]);
    assert.deepEqual(vm.activeRemovals(), []);
});
