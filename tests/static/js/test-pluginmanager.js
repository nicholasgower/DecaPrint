function makeDialog() {
    return {
        length: 1,
        shown: false,
        showCount: 0,
        hideCount: 0,
        options: undefined,
        hiddenHandler: undefined,
        modal: function (arg) {
            if (arg === "hide") {
                this.hideCount++;
                this.shown = false;
                if (this.hiddenHandler) this.hiddenHandler();
            } else {
                this.showCount++;
                this.shown = true;
                this.options = arg;
            }
            return this;
        },
        on: function (event, handler) {
            if (event === "hidden") this.hiddenHandler = handler;
            return this;
        }
    };
}

function makeVm(context) {
    const registration = OCTOPRINT_VIEWMODELS.find(
        (entry) => entry.construct.name === "PluginManagerViewModel"
    );

    const acknowledged = ko.observable(false);
    const settingsViewModel = {
        settings: {
            plugins: {
                pluginmanager: {
                    plugin_install_warning_acknowledged: acknowledged,
                    repository_restricted: ko.observable(false),
                    ignore_throttled: ko.observable(true)
                }
            }
        },
        saveData: function (data, options) {
            context.savedSettings.push(data);
            if (context.saveState.fail) {
                if (options && options.error) {
                    options.error({}, "error", "save failed");
                }
                if (options && options.complete) options.complete();
                return $.Deferred().reject().promise();
            }
            acknowledged(true);
            if (options && options.success) options.success({});
            if (options && options.complete) options.complete();
            return $.Deferred().resolve({}).promise();
        }
    };
    const loginState = {
        hasPermission: () => true,
        reauthenticateIfNecessary: function (callback) {
            context.reauthCalls++;
            callback();
            return $.Deferred().resolve().promise();
        }
    };
    const printerState = {isBusy: ko.observable(false)};
    const systemViewModel = {systemActions: ko.observableArray([])};
    const access = {
        permissions: {
            PLUGIN_PLUGINMANAGER_INSTALL: "PLUGIN_PLUGINMANAGER_INSTALL",
            PLUGIN_PLUGINMANAGER_MANAGE: "PLUGIN_PLUGINMANAGER_MANAGE"
        }
    };

    const vm = new registration.construct([
        loginState,
        settingsViewModel,
        printerState,
        systemViewModel,
        access
    ]);
    vm.onBeforeBinding();
    vm.pluginInstallWarningDialog = context.dialog;
    context.dialog.on("hidden", vm._clearPendingPluginInstallAction);
    vm.workingDialog = {modal: function () {}};
    vm.workingOutput = $("<div></div>");
    vm.supportedJsonExtensions([".json"]);
    context.acknowledged = acknowledged;
    return vm;
}

function stageUpload(name, submitted) {
    const data = {
        files: [{name: name}],
        formData: {},
        submit: function () {
            submitted.push($.extend({}, this.formData));
        }
    };
    window.lastFileuploadOptions.add(null, data);
}

QUnit.module("PluginManagerViewModel install warning", {
    beforeEach: function () {
        const fixture = $("#qunit-fixture");
        fixture.append(
            '<input id="settings_plugin_pluginmanager_repositorydialog_upload" type="file" />'
        );
        fixture.append(
            '<button id="settings_plugin_pluginmanager_repositorydialog_upload_start" type="button"></button>'
        );

        this.installCalls = [];
        this.savedSettings = [];
        this.reauthCalls = 0;
        this.saveState = {fail: false};
        this.dialog = makeDialog();
        confirmationDialogs.length = 0;

        OctoPrint.plugins.pluginmanager.install = (url, dependencyLinks, fromRepo) => {
            this.installCalls.push({url, dependencyLinks, fromRepo});
            return $.Deferred().resolve({}).promise();
        };
        OctoPrint.plugins.pluginmanager.reinstall = () =>
            $.Deferred().resolve({}).promise();

        this.vm = makeVm(this);
    }
});

QUnit.test("cancelling the first URL install leaves it uninstalled", function (assert) {
    const vm = this.vm;
    vm.installUrl("https://example.com/plugin.zip");
    vm.installPlugin();

    assert.true(this.dialog.shown, "warning is shown");
    assert.strictEqual(this.dialog.options.keyboard, true, "Escape is enabled");
    assert.strictEqual(this.installCalls.length, 0, "no install request yet");
    assert.strictEqual(this.savedSettings.length, 0);

    this.dialog.modal("hide");

    assert.strictEqual(this.installCalls.length, 0, "cancel keeps plugin uninstalled");
    assert.strictEqual(this.savedSettings.length, 0, "cancel saves nothing");
    assert.false(vm._isPluginInstallWarningAcknowledged());
    assert.strictEqual(vm._pendingPluginInstallAction, undefined);

    vm.installPlugin();
    assert.strictEqual(this.dialog.showCount, 2, "the next attempt warns again");
});

QUnit.test(
    "acknowledging saves the setting and suppresses later warnings",
    function (assert) {
        const vm = this.vm;
        vm.installUrl("https://example.com/plugin.zip");
        vm.installPlugin();

        vm.acknowledgePluginInstallWarning();

        assert.deepEqual(this.savedSettings, [
            {
                plugins: {
                    pluginmanager: {
                        plugin_install_warning_acknowledged: true
                    }
                }
            }
        ]);
        assert.true(vm._isPluginInstallWarningAcknowledged());
        assert.false(this.dialog.shown, "warning is closed");
        assert.strictEqual(this.installCalls.length, 1, "install proceeds");
        assert.strictEqual(this.installCalls[0].url, "https://example.com/plugin.zip");

        vm.installUrl("https://example.com/other.zip");
        vm.installPlugin();

        assert.strictEqual(this.dialog.showCount, 1, "no second warning");
        assert.strictEqual(this.installCalls.length, 2);
        assert.strictEqual(this.installCalls[1].url, "https://example.com/other.zip");
    }
);

QUnit.test("already acknowledged installs are not interrupted", function (assert) {
    const vm = this.vm;
    vm.settings.plugins.pluginmanager.plugin_install_warning_acknowledged(true);
    vm.installUrl("https://example.com/plugin.zip");

    vm.installPlugin();

    assert.false(this.dialog.shown);
    assert.strictEqual(this.dialog.showCount, 0);
    assert.strictEqual(this.installCalls.length, 1);
    assert.strictEqual(this.savedSettings.length, 0);
});

QUnit.test("only a boolean acknowledgement suppresses the warning", function (assert) {
    const vm = this.vm;
    vm.settings.plugins.pluginmanager.plugin_install_warning_acknowledged("true");

    assert.false(vm._isPluginInstallWarningAcknowledged());
});

QUnit.test(
    "a failed settings save keeps the warning pending and does not install",
    function (assert) {
        const vm = this.vm;
        this.saveState.fail = true;
        vm.installUrl("https://example.com/plugin.zip");
        vm.installPlugin();

        vm.acknowledgePluginInstallWarning();

        assert.strictEqual(this.savedSettings.length, 1);
        assert.strictEqual(this.installCalls.length, 0);
        assert.true(this.dialog.shown, "warning stays open");
        assert.false(vm.acknowledgingPluginInstallWarning());
        assert.false(vm._isPluginInstallWarningAcknowledged());
        assert.ok(vm._pendingPluginInstallAction, "the install stays pending");

        this.saveState.fail = false;
        vm.acknowledgePluginInstallWarning();

        assert.strictEqual(this.installCalls.length, 1);
        assert.false(this.dialog.shown);
    }
);

QUnit.test(
    "first upload shows the warning before submitting and cancel sends nothing",
    function (assert) {
        const vm = this.vm;
        const submitted = [];

        stageUpload("Some_Plugin-1.0.0-py3-none-any.whl", submitted);
        vm.uploadButton.click();

        assert.true(this.dialog.shown, "warning is shown before upload");
        assert.strictEqual(submitted.length, 0, "nothing submitted yet");

        this.dialog.modal("hide");
        assert.strictEqual(submitted.length, 0, "cancel leaves nothing uploaded");
        assert.strictEqual(this.savedSettings.length, 0);

        vm.uploadButton.click();
        assert.true(this.dialog.shown);
        vm.acknowledgePluginInstallWarning();

        assert.strictEqual(submitted.length, 1, "upload proceeds after acknowledging");
        assert.deepEqual(submitted[0], {dependency_links: false});
        assert.false(this.dialog.shown);

        stageUpload("Another_Plugin-1.0.0-py3-none-any.whl", submitted);
        vm.uploadButton.click();

        assert.strictEqual(submitted.length, 2, "later uploads are not interrupted");
        assert.strictEqual(this.dialog.showCount, 2, "no warning on the second upload");
    }
);

QUnit.test(
    "json upload asks for confirmation and then shows the warning before uploading",
    function (assert) {
        const vm = this.vm;
        const submitted = [];

        stageUpload("plugins.json", submitted);
        vm.uploadButton.click();

        assert.strictEqual(
            confirmationDialogs.length,
            1,
            "multi-plugin confirmation shown"
        );
        assert.true(this.dialog.shown, "warning shown before uploading");
        assert.strictEqual(submitted.length, 0);

        this.dialog.modal("hide");
        assert.strictEqual(submitted.length, 0, "cancel sends no upload");

        vm.uploadButton.click();
        assert.strictEqual(confirmationDialogs.length, 2);
        vm.acknowledgePluginInstallWarning();

        assert.strictEqual(submitted.length, 1);
        assert.false(this.dialog.shown);
    }
);

QUnit.test(
    "multi-install shows the warning before starting the queue",
    function (assert) {
        const vm = this.vm;
        let started = 0;

        vm.multiInstallValid = () => true;
        vm.multiInstallQueue([
            {
                title: "Test",
                archive: "https://example.com/test.zip"
            }
        ]);
        vm._prepareMultiInstallJob = function (plugins) {
            vm.multiInstallJob = {size: () => plugins.length};
            return vm.multiInstallJob;
        };
        vm.performMultiInstallJob = function () {
            started++;
        };

        vm.startMultiInstall();

        assert.true(this.dialog.shown);
        assert.strictEqual(started, 0, "queue does not start before acknowledging");

        this.dialog.modal("hide");
        assert.strictEqual(started, 0, "cancel does not start the queue");

        vm.startMultiInstall();
        assert.strictEqual(this.dialog.showCount, 2);
        vm.acknowledgePluginInstallWarning();

        assert.strictEqual(started, 1);
        assert.strictEqual(this.savedSettings.length, 1);
        assert.false(this.dialog.shown);
    }
);
