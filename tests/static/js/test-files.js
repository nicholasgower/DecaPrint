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
        this.originalListForLocation = OctoPrint.files.listForLocation;
        this.originalClearStatistics = OctoPrint.files.clearStatistics;
        this.originalExists = OctoPrint.files.exists;
        this.originalCreateFolder = OctoPrint.files.createFolder;
        this.originalBaseUpload = OctoPrint.files.base.upload;
        this.originalSetFavourite = OctoPrint.files.setFavourite;
        fileCalls.length = 0;
        this.printCalls = [];
        confirmationDialogs.length = 0;
        notifications.length = 0;

        // the viewmodel would wire the dropzone and the upload button on the
        // real page; neither exists here and neither is under test
        this.vm.evaluateDropzone = () => {};
        this.vm.updateButton = () => {};
    },
    afterEach: function () {
        OctoPrint.files.listForLocation = this.originalListForLocation;
        OctoPrint.files.clearStatistics = this.originalClearStatistics;
        OctoPrint.files.setFavourite = this.originalSetFavourite;
        OctoPrint.files.exists = this.originalExists;
        OctoPrint.files.createFolder = this.originalCreateFolder;
        OctoPrint.files.base.upload = this.originalBaseUpload;
    }
});

QUnit.test("compressed uploads map to the decompressed storage name", function (assert) {
    const names = {
        "model.gcode.gz": "model.gcode",
        "model.gco.xz": "model.gco",
        "model.g.zip": "model.g",
        "model.zip": "model.gcode",
        "model.gcode.zip": "model.gcode",
        "model.gcode": "model.gcode",
        "model.stl.gz": "model.stl.gz",
        ".gz": ".gz",
        "model.stl.zip": "model.stl.gcode"
    };

    Object.keys(names).forEach((name) => {
        assert.equal(this.vm._decompressedUploadName(name), names[name], name);
    });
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
        refreshJobValidation: () => $.Deferred().resolve().promise(),
        print: (fileData) => context.printCalls.push(fileData)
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

QUnit.test("getAdditionalData shows the peak speed", function (assert) {
    const vm = this.vm;
    const gcode = file("a.gcode", {
        gcodeAnalysis: {
            estimatedPrintTime: 60,
            peakFeedrate: {
                x: 3000,
                y: 1500,
                z: 0,
                e: 1800,
                movesAboveReference: 0
            }
        }
    });

    vm.printerProfiles.currentProfileData(undefined);
    const output = vm.getAdditionalData(gcode);

    assert.ok(
        output.indexOf("Peak speed: 50.0 mm/s") >= 0,
        "the highest axis peak is shown in mm/s"
    );
    assert.notOk(
        output.indexOf("may not be able to keep up") >= 0,
        "without a profile there is nothing to exceed"
    );
});

QUnit.test("getAdditionalData flags a move above the profile speed", function (assert) {
    const vm = this.vm;
    const gcode = file("a.gcode", {
        gcodeAnalysis: {
            estimatedPrintTime: 60,
            peakFeedrate: {
                x: 12000,
                y: 3000,
                z: 0,
                e: 1800,
                reference: {x: 6000, y: 6000, z: 200},
                movesAboveReference: 1
            }
        }
    });

    vm.printerProfiles.currentProfileData({
        axes: {
            x: {speed: ko.observable(6000)},
            y: {speed: ko.observable(6000)},
            z: {speed: ko.observable(200)}
        }
    });
    const output = vm.getAdditionalData(gcode);

    assert.ok(output.indexOf("Peak speed: 200.0 mm/s") >= 0);
    assert.ok(
        output.indexOf("Above the printer profile speed on X at 200.0 mm/s") >= 0,
        "the exceeding axis and speed are named"
    );
    assert.ok(
        output.indexOf("The printer may not be able to keep up.") >= 0,
        "the advisory says what it means"
    );
    assert.notOk(
        output.indexOf("text-error") >= 0,
        "the advisory is not an error and carries no blocking styling"
    );

    const withoutPeak = file("b.gcode", {
        gcodeAnalysis: {estimatedPrintTime: 60}
    });
    assert.strictEqual(
        vm.enablePrint(gcode),
        vm.enablePrint(withoutPeak),
        "the advisory never gates printing"
    );
    assert.strictEqual(
        vm.enableSelect(gcode),
        vm.enableSelect(withoutPeak),
        "the advisory never gates selecting"
    );
});

QUnit.test(
    "last printed sorting uses successful completions in both directions",
    function (assert) {
        const vm = this.vm;
        const older = file("older.gcode", {
            lastPrinted: 100,
            prints: {last: {success: false, date: 999}}
        });
        const newer = file("newer.gcode", {lastPrinted: 300});
        const never = file("never.gcode");

        vm.listHelper.updateItems([never, older, newer]);

        vm.listHelper.changeSorting("last_printed");
        assert.deepEqual(
            vm.listHelper.items().map((item) => item.name),
            ["newer.gcode", "older.gcode", "never.gcode"],
            "newest successful print first, never printed entries last"
        );

        vm.listHelper.changeSorting("last_printed_oldest");
        assert.deepEqual(
            vm.listHelper.items().map((item) => item.name),
            ["older.gcode", "newer.gcode", "never.gcode"],
            "oldest successful print first, never printed entries still last"
        );
    }
);

QUnit.test("favourite filter keeps folders and only favourite files", function (assert) {
    const vm = this.vm;
    const favourite = file("favourite.gcode", {favourite: true});
    const other = file("other.gcode", {favourite: false});
    const folderEntry = folder("zz-folder");

    vm.listHelper.currentFilters([]);
    vm.listHelper.updateItems([favourite, other, folderEntry]);
    vm.listHelper.addFilter("favourite");

    assert.deepEqual(
        vm.listHelper.items().map((item) => item.name),
        ["zz-folder", "favourite.gcode"].sort()
    );

    vm.selectedFile = other;
    vm.listHelper.refresh();
    assert.ok(
        vm.listHelper.items().indexOf(other) >= 0,
        "the selected file stays visible"
    );

    vm.selectedFile = undefined;
    vm.listHelper.currentFilters([]);
});

QUnit.test("toggleFavourite sends the new value and refreshes", function (assert) {
    const vm = this.vm;
    const gcode = file("a.gcode", {favourite: false});
    setStorage(vm, [gcode], {capabilities: {metadata: true}});

    let refreshed = 0;
    vm.requestData = function () {
        refreshed++;
        return $.Deferred().resolve().promise();
    };

    vm.toggleFavourite(gcode);

    assert.deepEqual(fileCalls, [["setFavourite", ["local", "a.gcode", true]]]);
    assert.strictEqual(gcode.favourite, true);
    assert.equal(refreshed, 1);
    assert.ok(vm.isFavourite(gcode));
    assert.strictEqual(vm.favouriteIcon(gcode), "fas fa-star");
    assert.deepEqual(vm.activeFavourites(), []);

    fileCalls.length = 0;
    vm.toggleFavourite(gcode);

    assert.deepEqual(fileCalls, [["setFavourite", ["local", "a.gcode", false]]]);
    assert.strictEqual(gcode.favourite, false);
    assert.strictEqual(vm.favouriteIcon(gcode), "far fa-star");
    assert.equal(refreshed, 2);
});

QUnit.test(
    "favourite toggle respects permissions and storage metadata capability",
    function (assert) {
        const vm = this.vm;
        const gcode = file("a.gcode");
        setStorage(vm, [gcode], {capabilities: {metadata: false}});

        assert.notOk(vm.enableFavourite(gcode));
        vm.toggleFavourite(gcode);
        assert.deepEqual(fileCalls, [], "metadata-less storage is not called");

        setStorage(vm, [gcode], {capabilities: {metadata: true}});
        assert.ok(vm.enableFavourite(gcode));

        this.permissions = ["FILES_LIST"];
        assert.notOk(
            vm.canToggleFavourite(gcode),
            "changing a favourite needs the upload permission"
        );
    }
);

QUnit.test("a failed favourite update shows a notification", function (assert) {
    const vm = this.vm;
    const gcode = file("a.gcode");
    setStorage(vm, [gcode], {capabilities: {metadata: true}});
    vm.requestData = () => $.Deferred().resolve().promise();

    OctoPrint.files.setFavourite = function () {
        return $.Deferred()
            .reject({responseJSON: {error: "nope"}})
            .promise();
    };

    vm.toggleFavourite(gcode);

    assert.equal(notifications.length, 1, "one notification");
    assert.equal(notifications[0].title, "Failed to update favourite");
    assert.ok(notifications[0].text.indexOf("nope") >= 0);
    assert.equal(notifications[0].type, "error");
    assert.deepEqual(vm.activeFavourites(), []);
});

QUnit.test(
    "additional data uses the last successful print and shows failures",
    function (assert) {
        const vm = this.vm;
        const gcode = file("a.gcode", {
            lastPrinted: 100,
            prints: {
                success: 1,
                failure: 1,
                last: {success: false, date: 200}
            }
        });

        assert.strictEqual(vm.lastTimePrinted(gcode), 100);
        assert.strictEqual(vm.lastTimePrinted(file("b.gcode")), "-");

        const originalFormatTimeAgo = window.formatTimeAgo;
        window.formatTimeAgo = (timestamp) =>
            gettext("at %(time)s").replace("%(time)s", timestamp);
        try {
            const output = vm.getAdditionalData(gcode);
            assert.ok(
                output.indexOf("Last printed: at 100") >= 0,
                "last printed uses the successful completion timestamp"
            );
            assert.ok(
                output.indexOf("Last print failed: at 200") >= 0,
                "a failed last attempt is labelled separately"
            );
        } finally {
            window.formatTimeAgo = originalFormatTimeAgo;
        }
    }
);

QUnit.test("folderDestinations lists only folders", function (assert) {
    const vm = this.vm;
    const aFolder = folder("a");
    setStorage(vm, [aFolder, file("a.gcode")]);

    assert.deepEqual(vm.folderDestinations(), [aFolder]);
});

QUnit.test("filesAndFolders orders by list style", function (assert) {
    const vm = this.vm;
    const aFolder = folder("A folder");
    const fileA = file("0.gcode");

    vm.listHelper.updateItems([aFolder, fileA]);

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

QUnit.test(
    "hide successfully printed keeps folders and hides successful files",
    function (assert) {
        const vm = this.vm;
        const done = file("done.gcode", {prints: {success: 2}});
        const fresh = file("fresh.gcode", {prints: {success: 0}});
        const never = file("never.gcode");
        const allDone = folder("all-done", {children: [done]});
        const mixed = folder("mixed", {
            children: [done, fresh, folder("nested")]
        });

        vm.listHelper.currentFilters([]);
        vm.listHelper.updateItems([allDone, mixed, done, fresh, never]);
        vm.listHelper.addFilter("printed");

        assert.deepEqual(
            vm.listHelper.items().map((item) => item.name),
            ["all-done", "fresh.gcode", "mixed", "never.gcode"],
            "folders stay visible and only successful files are hidden"
        );

        vm.listHelper.updateItems(allDone.children);
        assert.deepEqual(
            vm.listHelper.items(),
            [],
            "an all-successful folder keeps no files"
        );

        vm.listHelper.updateItems(mixed.children);
        assert.deepEqual(
            vm.listHelper.items().map((item) => item.name),
            ["fresh.gcode", "nested"],
            "a mixed folder shows unprinted files and nested folders"
        );

        vm.listHelper.updateItems([folder("empty")]);
        assert.deepEqual(
            vm.listHelper.items().map((item) => item.name),
            ["empty"],
            "an empty folder stays visible"
        );

        vm.listHelper.currentFilters([]);
        vm.selectedFile = done;
        vm.listHelper.updateItems([done]);
        vm.listHelper.addFilter("printed");
        assert.deepEqual(
            vm.listHelper.items().map((item) => item.name),
            ["done.gcode"],
            "the selected file stays visible"
        );

        vm.selectedFile = undefined;
        vm.listHelper.changeSearchFunction((item) => item.name.startsWith("fresh"));
        vm.listHelper.updateItems([done, fresh]);
        assert.deepEqual(
            vm.listHelper.items().map((item) => item.name),
            ["fresh.gcode"],
            "search still applies on top of the filter"
        );
    }
);

QUnit.test("highlightFile selects the matching entry", function (assert) {
    const vm = this.vm;
    const fileA = file("a.gcode");
    const bFile = file("b.gcode");
    const aFolder = folder("folder");

    vm.listHelper.updateItems([fileA, aFolder]);
    vm.highlightFile({origin: "local", path: "b.gcode"});
    assert.strictEqual(
        vm.listHelper.selectedItem(),
        undefined,
        "unknown files select nothing"
    );

    vm.listHelper.updateItems([fileA, bFile]);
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

QUnit.test(
    "enableClearStatistics requires history, a capable storage and the permission",
    function (assert) {
        const vm = this.vm;
        const printed = file("a.gcode", {
            prints: {success: 1, failure: 0, last: {success: true, date: 1}}
        });

        setStorage(vm, [printed], {capabilities: {history: true}});
        assert.ok(vm.enableClearStatistics(printed));

        const failed = file("b.gcode", {
            prints: {success: 0, failure: 1, last: {success: false, date: 1}}
        });
        assert.ok(vm.enableClearStatistics(failed), "a failed print clears too");

        assert.notOk(
            vm.enableClearStatistics(file("c.gcode")),
            "a file without history has nothing to clear"
        );
        assert.notOk(vm.enableClearStatistics(folder("a")), "folders have no history");

        vm._printerState.busyFiles(["local:a.gcode"]);
        assert.notOk(vm.enableClearStatistics(printed), "a busy file is left alone");
        vm._printerState.busyFiles([]);

        setStorage(vm, [printed], {capabilities: {history: false}});
        assert.notOk(
            vm.enableClearStatistics(printed),
            "a storage without history cannot clear"
        );

        setStorage(vm, [printed], {capabilities: {history: true}});
        this.permissions = ["FILES_LIST"];
        assert.notOk(
            vm.enableClearStatistics(printed),
            "clearing needs the delete permission"
        );
    }
);

QUnit.test(
    "clearStatistics confirms, clears and leaves the refresh to the event",
    function (assert) {
        const vm = this.vm;
        const printed = file("a.gcode", {
            prints: {success: 1, failure: 0, last: {success: true, date: 1}}
        });
        setStorage(vm, [printed], {capabilities: {history: true}});

        let refreshed = 0;
        vm.requestData = function () {
            refreshed++;
            return $.Deferred().resolve().promise();
        };
        vm._requestDataDebounced = function () {
            vm.requestData();
        };

        vm.clearStatistics(printed);

        assert.equal(confirmationDialogs.length, 1, "one confirmation dialog");
        assert.ok(
            confirmationDialogs[0].indexOf("print history") >= 0,
            "the dialog says what is lost"
        );
        assert.ok(
            confirmationDialogs[0].indexOf("kept") >= 0,
            "the dialog says the file is kept"
        );
        assert.deepEqual(fileCalls, [["clearStatistics", ["local", "a.gcode"]]]);
        assert.equal(refreshed, 0, "clearing does not refresh the list itself");

        vm.onEventMetadataStatisticsUpdated({storage: "local", path: "a.gcode"});
        assert.equal(
            refreshed,
            1,
            "the statistics updated event refreshes the list once"
        );
    }
);

QUnit.test(
    "clearStatistics keeps the clicked icon when confirmation is delayed",
    function (assert) {
        const vm = this.vm;
        const printed = file("a.gcode", {
            prints: {success: 1, failure: 0, last: {success: true, date: 1}}
        });
        setStorage(vm, [printed], {capabilities: {history: true}});
        vm.requestData = () => $.Deferred().resolve().promise();

        const fixture = $("#qunit-fixture");
        fixture.html(
            '<div id="row-a"><i class="fas fa-eraser"></i></div>' +
                '<div id="row-b"><i class="fas fa-eraser"></i></div>'
        );
        const row = fixture.find("#row-a")[0];
        const otherIcon = fixture.find("#row-b i");
        const event = {currentTarget: row};

        const originalShowConfirmationDialog = window.showConfirmationDialog;
        let proceed;
        window.showConfirmationDialog = function (message, callback) {
            confirmationDialogs.push(message);
            proceed = callback;
        };
        const pending = $.Deferred();
        OctoPrint.files.clearStatistics = function (origin, path) {
            fileCalls.push(["clearStatistics", [origin, path]]);
            return pending.promise();
        };

        try {
            vm.clearStatistics(printed, event);
            event.currentTarget = null;

            assert.equal(confirmationDialogs.length, 1, "the dialog is shown");
            assert.ok(proceed, "the confirmation waits for an answer");
            proceed();

            const icon = $(row).find("i");
            assert.ok(icon.hasClass("fa-spinner"), "the clicked icon spins");
            assert.ok(icon.hasClass("fa-spin"), "the spinner animates");
            assert.notOk(icon.hasClass("fa-eraser"), "the eraser is replaced");
            assert.ok(
                otherIcon.hasClass("fa-eraser"),
                "another file's eraser is untouched"
            );
            assert.notOk(
                otherIcon.hasClass("fa-spinner"),
                "another file's icon does not spin"
            );

            pending.resolve();

            assert.ok(icon.hasClass("fa-eraser"), "the eraser returns");
            assert.notOk(icon.hasClass("fa-spinner"), "the spinner is removed");
        } finally {
            window.showConfirmationDialog = originalShowConfirmationDialog;
        }
    }
);

QUnit.test("clearStatisticsMessage escapes the file name", function (assert) {
    const vm = this.vm;

    const message = vm.clearStatisticsMessage({name: "<b>.gcode"});

    assert.notOk(message.indexOf("<b>") >= 0, "the name is not markup");
    assert.ok(message.indexOf("&lt;b&gt;") >= 0, "the name is escaped");
});

QUnit.test("a failed clear shows a notification", function (assert) {
    const vm = this.vm;
    const printed = file("a.gcode", {
        prints: {success: 1, failure: 0, last: {success: true, date: 1}}
    });
    setStorage(vm, [printed], {capabilities: {history: true}});
    notifications.length = 0;

    OctoPrint.files.clearStatistics = function (origin, path) {
        return $.Deferred()
            .reject({responseJSON: {error: "nope"}})
            .promise();
    };

    vm._clearStatistics(printed);

    assert.equal(notifications.length, 1, "one notification");
    assert.equal(notifications[0].title, "Failed to clear print statistics");
    assert.ok(notifications[0].text.indexOf("nope") >= 0, "the server's reason is shown");
    assert.equal(notifications[0].type, "error");
});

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

QUnit.test("_loadFolder requests one folder and reuses its cache", function (assert) {
    const vm = this.vm;
    const calls = [];

    OctoPrint.files.listForLocation = function (storage, recursive, opts) {
        calls.push({storage: storage, recursive: recursive, opts: opts});
        return $.Deferred()
            .resolve({files: [file("a.gcode")]})
            .promise();
    };

    let first;
    let second;
    vm._loadFolder("local", "prints", false).done(function (entries) {
        first = entries;
    });
    vm._loadFolder("local", "prints", false).done(function (entries) {
        second = entries;
    });

    assert.equal(calls.length, 1, "the second open does not request the folder again");
    assert.equal(calls[0].storage, "local");
    assert.notOk(calls[0].recursive, "a folder open is not a recursive request");
    assert.equal(calls[0].opts.path, "prints");
    assert.equal(first.length, 1);
    assert.strictEqual(second, first, "the cached entries are returned");
});

QUnit.test("_loadFullTree requests the recursive tree only once", function (assert) {
    const vm = this.vm;
    const calls = [];

    OctoPrint.files.listForLocation = function (storage, recursive, opts) {
        calls.push({storage: storage, recursive: recursive, opts: opts});
        return $.Deferred()
            .resolve({files: [folder("a")]})
            .promise();
    };

    let first;
    let second;
    vm._loadFullTree("local", "").done(function (entries) {
        first = entries;
    });
    vm._loadFullTree("local", "").done(function (entries) {
        second = entries;
    });

    assert.equal(calls.length, 1, "the tree is fetched once");
    assert.ok(calls[0].recursive, "the full tree is a recursive request");
    assert.ok(vm._fullTreeLoaded["local:"], "the tree is marked as loaded");
    assert.strictEqual(second, first, "the cached tree is returned");
});

QUnit.test("hover preload waits and a leave cancels it", function (assert) {
    const vm = this.vm;
    const done = assert.async();
    const calls = [];

    vm._loadFolder = function (storage, path) {
        calls.push(path);
        return $.Deferred().resolve([]).promise();
    };

    vm._preloadDelay = 0;
    vm._schedulePreload(folder("a"));

    setTimeout(function () {
        assert.deepEqual(calls, ["a"], "the delayed hover loads the folder");

        vm._preloadDelay = 50;
        vm._schedulePreload(folder("b"));
        vm._cancelPreload(folder("b"));

        setTimeout(function () {
            assert.deepEqual(calls, ["a"], "leaving before the delay cancels the load");
            done();
        }, 100);
    }, 20);
});

QUnit.test("_cancelAllPreloads clears pending timers", function (assert) {
    const vm = this.vm;
    const done = assert.async();
    let called = false;

    vm._preloadTimers["local:a"] = window.setTimeout(function () {
        called = true;
    }, 10);

    vm._cancelAllPreloads();

    assert.deepEqual(vm._preloadTimers, {});

    setTimeout(function () {
        assert.notOk(called, "the cancelled timer never fired");
        done();
    }, 30);
});

QUnit.test("loadFile without a print only selects the file", function (assert) {
    const vm = this.vm;
    const gcode = file("a.gcode");

    vm.loadFile(gcode, false);

    assert.deepEqual(fileCalls[0], [
        "select",
        ["local", "a.gcode", {print: false, params: undefined}]
    ]);
    assert.strictEqual(this.printCalls.length, 0, "no print was started");
});

QUnit.test("loadFile with a print selects first, then starts it", function (assert) {
    const vm = this.vm;
    const gcode = file("a.gcode");

    vm.loadFile(gcode, true);

    assert.deepEqual(fileCalls[0], [
        "select",
        ["local", "a.gcode", {print: false, params: undefined}]
    ]);
    assert.strictEqual(this.printCalls.length, 1, "the print starts after selection");
    assert.strictEqual(this.printCalls[0], gcode, "the clicked file data is used");
});

QUnit.test(
    "loadFile does not print when the validation refresh fails",
    function (assert) {
        const vm = this.vm;
        const gcode = file("a.gcode");

        vm._printerState.refreshJobValidation = () => $.Deferred().reject().promise();

        vm.loadFile(gcode, true);

        assert.deepEqual(fileCalls[0], [
            "select",
            ["local", "a.gcode", {print: false, params: undefined}]
        ]);
        assert.strictEqual(
            this.printCalls.length,
            0,
            "no print starts with stale validation state"
        );
    }
);

function uploadFailed(vm, jqXHR, name) {
    notifications.length = 0;
    vm._handleUploadFail(
        {target: {id: "files_upload"}},
        {files: [{name: name || "model.gcode"}], jqXHR: jqXHR}
    );
    return notifications[0];
}

QUnit.test("413 upload failures explain server and proxy size limits", function (assert) {
    const notification = uploadFailed(this.vm, {status: 413});

    assert.equal(notification.title, "Upload failed");
    assert.equal(notification.type, "error");
    assert.ok(
        notification.text.indexOf("server.uploads.maxSize") >= 0,
        "the OctoPrint upload limit setting is named"
    );
    assert.ok(
        notification.text.indexOf("client_max_body_size") >= 0,
        "the reverse-proxy limit is named"
    );
    assert.ok(
        notification.text.indexOf(
            "extensions: .g, .gco, .gcode, .gcode.gz, .stl, .zip"
        ) >= 0,
        "the supported extensions are still listed"
    );
});

QUnit.test("415 upload failures keep the extension guidance", function (assert) {
    const notification = uploadFailed(this.vm, {
        status: 415,
        responseJSON: {error: "Could not upload file, invalid type"}
    });

    assert.ok(
        notification.text.indexOf(
            "extensions: .g, .gco, .gcode, .gcode.gz, .stl, .zip"
        ) >= 0,
        "the supported extensions are listed"
    );
    assert.ok(
        notification.text.indexOf("Could not upload file, invalid type") >= 0,
        "the server's reason is preserved"
    );
    assert.notOk(
        notification.text.indexOf("client_max_body_size") >= 0,
        "a file type failure is not reported as a size failure"
    );
});

QUnit.test(
    "upload failure details are preserved but sanitized and limited",
    function (assert) {
        const notification = uploadFailed(this.vm, {
            status: 413,
            responseJSON: {
                error:
                    "decompressed upload exceeds the configured maximum size at " +
                    "/home/octoprint/uploads/secret.gcode (token=supersecret, " +
                    "Authorization: Bearer abc.def)"
            }
        });

        assert.ok(
            notification.text.indexOf(
                "decompressed upload exceeds the configured maximum size"
            ) >= 0,
            "the useful server detail is shown"
        );
        assert.notOk(
            notification.text.indexOf("/home/octoprint") >= 0,
            "internal paths are removed"
        );
        assert.notOk(
            notification.text.indexOf("supersecret") >= 0,
            "query secrets are removed"
        );
        assert.notOk(
            notification.text.indexOf("abc.def") >= 0,
            "bearer tokens are removed"
        );
        assert.ok(notification.text.indexOf("[redacted]") >= 0, "redaction is visible");

        const longNotification = uploadFailed(this.vm, {
            status: 413,
            responseJSON: {error: "x".repeat(600)}
        });
        assert.ok(
            longNotification.text.indexOf("x".repeat(301)) < 0,
            "overlong server details are truncated"
        );
        assert.ok(longNotification.text.indexOf("…") >= 0, "truncation is marked");
    }
);

QUnit.test(
    "HTML proxy error pages are not echoed into the notification",
    function (assert) {
        const notification = uploadFailed(this.vm, {
            status: 413,
            responseText:
                "<html><head><title>413 Request Entity Too Large</title></head>" +
                "<body><center><h1>413 Request Entity Too Large</h1></center>" +
                "<hr><center>nginx</center></body></html>"
        });

        assert.ok(
            notification.text.indexOf("server.uploads.maxSize") >= 0,
            "the upload size hint is shown"
        );
        assert.notOk(
            notification.text.indexOf("<html>") >= 0,
            "the proxy's markup is not echoed"
        );
        assert.notOk(
            notification.text.indexOf("nginx") >= 0,
            "the proxy's error page is not echoed"
        );
    }
);

QUnit.test("plain text proxy error details are preserved", function (assert) {
    const notification = uploadFailed(this.vm, {
        status: 413,
        responseText: "Request Entity Too Large"
    });

    assert.ok(
        notification.text.indexOf("Request Entity Too Large") >= 0,
        "a short text response is shown"
    );
});

QUnit.test(
    "drop path normalization rejects traversal and absolute paths",
    function (assert) {
        const vm = this.vm;

        assert.strictEqual(
            vm._normalizeDropPath("folder/sub/model.gcode"),
            "folder/sub/model.gcode"
        );
        assert.strictEqual(vm._normalizeDropPath("../evil.gcode"), null);
        assert.strictEqual(vm._normalizeDropPath("folder/../../evil.gcode"), null);
        assert.strictEqual(vm._normalizeDropPath("folder/./model.gcode"), null);
        assert.strictEqual(vm._normalizeDropPath("folder//model.gcode"), null);
        assert.strictEqual(vm._normalizeDropPath("/absolute/model.gcode"), null);
        assert.strictEqual(vm._normalizeDropPath("C:/absolute/model.gcode"), null);
        assert.strictEqual(vm._normalizeDropPath("folder\\model.gcode"), null);
        assert.strictEqual(vm._normalizeDropPath(""), null);
    }
);

QUnit.test("drop file filtering honours the supported extensions", function (assert) {
    const vm = this.vm;

    assert.ok(vm._isSupportedUploadFilename("model.gcode"));
    assert.ok(vm._isSupportedUploadFilename("MODEL.STL"));
    assert.ok(vm._isSupportedUploadFilename("model.gcode.gz"));
    assert.ok(vm._isSupportedUploadFilename("model.zip"));
    assert.notOk(vm._isSupportedUploadFilename("readme.txt"));
    assert.notOk(vm._isSupportedUploadFilename("model.stl.gz"));
    assert.notOk(vm._isSupportedUploadFilename("../model.gcode"));
});

QUnit.test(
    "dropped directories are traversed recursively including empty folders",
    function (assert) {
        const done = assert.async();
        const vm = this.vm;

        const fileEntry = function (name, size) {
            return {
                name: name,
                isFile: true,
                isDirectory: false,
                file: function (callback) {
                    callback({name: name, size: size || 12});
                }
            };
        };
        const dirEntry = function (name, children) {
            return {
                name: name,
                isFile: false,
                isDirectory: true,
                createReader: function () {
                    let read = false;
                    return {
                        readEntries: function (callback) {
                            if (read) {
                                callback([]);
                            } else {
                                read = true;
                                callback(children);
                            }
                        }
                    };
                }
            };
        };

        const root = dirEntry("Dropped", [
            fileEntry("a.gcode"),
            dirEntry("Sub", [fileEntry("b.gcode", 20)]),
            dirEntry("Empty", [])
        ]);

        vm._collectDroppedEntries([root]).done(function (collected) {
            assert.deepEqual(collected.folders, [
                "Dropped",
                "Dropped/Empty",
                "Dropped/Sub"
            ]);
            assert.deepEqual(
                collected.files.map((entry) => entry.relativePath),
                ["Dropped/a.gcode", "Dropped/Sub/b.gcode"]
            );
            assert.deepEqual(collected.invalid, []);
            done();
        });
    }
);

QUnit.test("dropped entries with traversing paths are rejected", function (assert) {
    const done = assert.async();
    const vm = this.vm;

    const evilEntry = {
        name: "../evil.gcode",
        isFile: true,
        isDirectory: false,
        file: function (callback) {
            callback({name: "evil.gcode", size: 1});
        }
    };

    vm._collectDroppedEntries([evilEntry]).done(function (collected) {
        assert.deepEqual(collected.files, []);
        assert.deepEqual(collected.invalid, ["../evil.gcode"]);
        done();
    });
});

QUnit.test(
    "folder upload preparation keeps structure and filters unsupported files",
    function (assert) {
        const vm = this.vm;
        const collected = {
            folders: ["Dropped", "Dropped/Sub"],
            files: [
                {
                    file: {name: "a.gcode", size: 10},
                    relativePath: "Dropped/a.gcode"
                },
                {
                    file: {name: "skip.txt", size: 5},
                    relativePath: "Dropped/skip.txt"
                },
                {
                    file: {name: "model.gcode.gz", size: 20},
                    relativePath: "Dropped/Sub/model.gcode.gz"
                },
                {
                    file: {name: "evil.gcode", size: 1},
                    relativePath: "../evil.gcode"
                }
            ],
            invalid: []
        };

        const batch = vm._prepareFolderUploadBatch("prints", collected);

        assert.deepEqual(
            batch.folders.map((folder) => folder.fullPath),
            ["prints/Dropped", "prints/Dropped/Sub"]
        );
        assert.deepEqual(
            batch.folders.map((folder) => folder.parentPath),
            ["prints", "prints/Dropped"]
        );
        assert.deepEqual(
            batch.files.map((entry) => entry.folderPath),
            ["prints/Dropped", "prints/Dropped/Sub"]
        );
        assert.strictEqual(batch.files[1].storedName, "model.gcode");
        assert.deepEqual(batch.skippedUnsupported, ["Dropped/skip.txt"]);
        assert.ok(batch.skippedInvalid.indexOf("../evil.gcode") >= 0);
    }
);

QUnit.test(
    "renaming a compressed drop keeps the original upload name",
    function (assert) {
        const vm = this.vm;
        let call = null;

        OctoPrint.files.base.upload = function (url, file, filename, additional) {
            call = {url: url, file: file, filename: filename, additional: additional};
            return $.Deferred().resolve({}).promise();
        };

        vm._uploadDroppedFile(
            "local",
            {
                file: {name: "model.gcode.gz", size: 5},
                folderPath: "Dropped",
                filename: "model.gcode.gz",
                storedName: "model.gcode"
            },
            {overwrite: false, filename: "model_1.gcode"}
        );

        assert.strictEqual(call.url, "api/files/local");
        assert.strictEqual(call.filename, "model.gcode.gz");
        assert.deepEqual(call.additional, {
            path: "Dropped",
            filename: "model_1.gcode",
            noOverwrite: "true"
        });
    }
);

QUnit.test(
    "folder batch conflicts offer overwrite, rename or skip without silent clobbering",
    function (assert) {
        const done = assert.async();
        const vm = this.vm;
        const uploads = [];
        const asked = [];
        const decisions = ["overwrite", "rename", "skip"];
        const existing = {
            "Dropped/a.gcode": true,
            "Dropped/b.gcode": true,
            "Dropped/c.gcode": true
        };

        OctoPrint.files.exists = function (storage, path, filename) {
            const fullPath = path ? path + "/" + filename : filename;
            return $.Deferred()
                .resolve({
                    exists: !!existing[fullPath],
                    suggestion: filename.replace(".gcode", "_1.gcode")
                })
                .promise();
        };

        OctoPrint.files.base.upload = function (url, file, filename, additional) {
            uploads.push({
                url: url,
                file: file,
                filename: filename,
                additional: Object.assign({}, additional)
            });
            const storedName = additional.filename || filename;
            const storedPath = additional.path
                ? additional.path + "/" + storedName
                : storedName;
            return $.Deferred()
                .resolve({file: {path: storedPath}})
                .promise();
        };

        vm._askFolderUploadConflict = function (storage, task, response) {
            asked.push(task.relativePath);
            const action = decisions.shift();
            if (action === "rename") {
                return $.Deferred()
                    .resolve({action: "rename", filename: "b_1.gcode"})
                    .promise();
            }
            return $.Deferred().resolve({action: action}).promise();
        };
        vm.requestData = () => $.Deferred().resolve().promise();

        const batch = {
            folders: [],
            files: [
                {
                    file: {name: "a.gcode", size: 10},
                    relativePath: "Dropped/a.gcode",
                    folderPath: "Dropped",
                    filename: "a.gcode",
                    storedName: "a.gcode",
                    size: 10
                },
                {
                    file: {name: "b.gcode", size: 10},
                    relativePath: "Dropped/b.gcode",
                    folderPath: "Dropped",
                    filename: "b.gcode",
                    storedName: "b.gcode",
                    size: 10
                },
                {
                    file: {name: "c.gcode", size: 10},
                    relativePath: "Dropped/c.gcode",
                    folderPath: "Dropped",
                    filename: "c.gcode",
                    storedName: "c.gcode",
                    size: 10
                },
                {
                    file: {name: "new.gcode", size: 10},
                    relativePath: "Dropped/new.gcode",
                    folderPath: "Dropped",
                    filename: "new.gcode",
                    storedName: "new.gcode",
                    size: 10
                }
            ],
            skippedInvalid: [],
            skippedUnsupported: []
        };

        vm._runFolderUploadBatch("local", batch).done(function (result) {
            assert.deepEqual(asked, [
                "Dropped/a.gcode",
                "Dropped/b.gcode",
                "Dropped/c.gcode"
            ]);
            assert.strictEqual(uploads.length, 3, "the skipped file is not uploaded");

            assert.notOk(
                uploads[0].additional.noOverwrite,
                "an explicit overwrite allows replacing the asked file"
            );
            assert.notOk(uploads[0].additional.filename);

            assert.strictEqual(uploads[1].additional.filename, "b_1.gcode");
            assert.strictEqual(
                uploads[1].additional.noOverwrite,
                "true",
                "rename refuses to overwrite a file created in the meantime"
            );

            assert.strictEqual(uploads[2].additional.noOverwrite, "true");
            assert.notOk(uploads[2].additional.filename);

            assert.deepEqual(result.skipped.conflicts, ["Dropped/c.gcode"]);
            assert.strictEqual(notifications.length, 1);
            assert.ok(notifications[0].text.indexOf("c.gcode") >= 0);
            done();
        });
    }
);

QUnit.test(
    "folder batch creation failure skips the folder contents and reports it",
    function (assert) {
        const done = assert.async();
        const vm = this.vm;
        let uploads = 0;

        OctoPrint.files.createFolder = function () {
            return $.Deferred()
                .reject({responseJSON: {error: "Folder blocked"}})
                .promise();
        };
        OctoPrint.files.base.upload = function () {
            uploads++;
            return $.Deferred().resolve({}).promise();
        };
        vm.requestData = () => $.Deferred().resolve().promise();

        const batch = {
            folders: [
                {
                    relativePath: "Dropped",
                    fullPath: "Dropped",
                    parentPath: "",
                    name: "Dropped"
                }
            ],
            files: [
                {
                    file: {name: "a.gcode", size: 10},
                    relativePath: "Dropped/a.gcode",
                    folderPath: "Dropped",
                    filename: "a.gcode",
                    storedName: "a.gcode",
                    size: 10
                }
            ],
            skippedInvalid: [],
            skippedUnsupported: []
        };

        vm._runFolderUploadBatch("local", batch).done(function (result) {
            assert.strictEqual(uploads, 0, "files under a failed folder are not sent");
            assert.strictEqual(result.skipped.failed.length, 2);
            assert.strictEqual(notifications.length, 1);
            assert.strictEqual(notifications[0].type, "error");
            assert.ok(notifications[0].text.indexOf("Folder blocked") >= 0);
            done();
        });
    }
);

QUnit.test(
    "folder batch reports unsupported and invalid files in an escaped summary",
    function (assert) {
        const done = assert.async();
        const vm = this.vm;
        vm.requestData = () => $.Deferred().resolve().promise();

        const batch = {
            folders: [],
            files: [],
            skippedInvalid: ["../evil.gcode"],
            skippedUnsupported: ["Dropped/<b>.txt", "Dropped/readme.txt"]
        };

        vm._runFolderUploadBatch("local", batch).done(function () {
            assert.strictEqual(notifications.length, 1);
            assert.strictEqual(notifications[0].type, "warning");
            assert.ok(notifications[0].text.indexOf("readme.txt") >= 0);
            assert.ok(notifications[0].text.indexOf("unsupported") >= 0);
            assert.ok(notifications[0].text.indexOf("&lt;b&gt;") >= 0);
            assert.notOk(notifications[0].text.indexOf("<b>") >= 0);
            assert.ok(notifications[0].text.indexOf("../evil.gcode") >= 0);
            done();
        });
    }
);

QUnit.test("folder batch shows progress across its files", function (assert) {
    const done = assert.async();
    const vm = this.vm;
    const bars = [];

    vm._setProgressBar = function (percentage, text, active) {
        bars.push({percentage: percentage, text: text, active: active});
    };
    OctoPrint.files.base.upload = function (url, file, filename, additional) {
        return $.Deferred()
            .resolve([{file: {path: "Dropped/" + filename}}, "success", {}])
            .promise();
    };
    vm.requestData = () => $.Deferred().resolve().promise();

    const batch = {
        folders: [],
        files: [
            {
                file: {name: "a.gcode", size: 10},
                relativePath: "Dropped/a.gcode",
                folderPath: "Dropped",
                filename: "a.gcode",
                storedName: "a.gcode",
                size: 10
            },
            {
                file: {name: "b.gcode", size: 10},
                relativePath: "Dropped/b.gcode",
                folderPath: "Dropped",
                filename: "b.gcode",
                storedName: "b.gcode",
                size: 10
            }
        ],
        skippedInvalid: [],
        skippedUnsupported: []
    };

    vm._runFolderUploadBatch("local", batch).done(function () {
        assert.ok(
            bars.some(
                (bar) =>
                    bar.active && bar.text && bar.text.indexOf("Uploading 1 of 2") >= 0
            ),
            "the batch progress names the current file"
        );
        assert.ok(
            bars.some((bar) => bar.percentage === 50),
            "progress reaches halfway after the first file"
        );
        assert.ok(
            bars.some(
                (bar) => bar.percentage === 100 && bar.text === "Refreshing list ..."
            ),
            "the batch finishes at 100 percent"
        );
        done();
    });
});
