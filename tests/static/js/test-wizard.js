function fakeWizardButton() {
    const button = {
        calls: [],
        hide() {
            button.calls.push("hide");
            return button;
        },
        show() {
            button.calls.push("show");
            return button;
        },
        removeClass(name) {
            button.calls.push(["removeClass", name]);
            return button;
        }
    };
    return button;
}

function fakeWizardDialog() {
    const dialog = {
        visible: false,
        modalCalls: [],
        cssCalls: [],
        options: undefined,
        navigationLength: 1,
        elements: {
            ".button-next": fakeWizardButton(),
            ".button-finish": fakeWizardButton()
        },
        is(selector) {
            return selector === ":visible" && dialog.visible;
        },
        modal(arg) {
            dialog.modalCalls.push(arg);
            if (arg === "show") dialog.visible = true;
            if (arg === "hide") dialog.visible = false;
            return dialog;
        },
        css(styles) {
            dialog.cssCalls.push(styles);
            return dialog;
        },
        on() {
            return dialog;
        },
        find(selector) {
            return dialog.elements[selector] || fakeWizardButton();
        },
        bootstrapWizard(arg) {
            if (typeof arg === "string") {
                if (arg === "navigationLength") return dialog.navigationLength;
                return undefined;
            }
            dialog.options = arg;
            return dialog;
        }
    };
    return dialog;
}

QUnit.module("WizardViewModel", {
    beforeEach: function () {
        const context = this;
        this.registration = OCTOPRINT_VIEWMODELS.find(
            (entry) => entry.construct.name === "WizardViewModel"
        );
        this.calls = [];
        this.isAdmin = true;
        this.wizardResponse = {
            corewizard: {required: true, ignored: false, details: {}, version: 1},
            optional: {required: false, ignored: false},
            ignored: {required: true, ignored: true},
            missing: null
        };
        this.saveDeferred = undefined;
        this.finishDeferred = undefined;

        window.CONFIG_WIZARD = true;
        window.CONFIG_FIRST_RUN = false;
        window.OctoPrint = {
            coreui: {wizardOpen: false},
            wizard: {
                get: () => {
                    context.calls.push(["wizardGet"]);
                    return $.Deferred().resolve(context.wizardResponse).promise();
                },
                finish: (wizards) => {
                    context.calls.push(["wizardFinish", wizards]);
                    context.finishDeferred = $.Deferred();
                    return context.finishDeferred.promise();
                }
            }
        };

        this.loginState = {isAdmin: () => context.isAdmin};
        this.settingsViewModel = {
            saveData: () => {
                context.calls.push(["saveData"]);
                context.saveDeferred = $.Deferred();
                return context.saveDeferred.promise();
            }
        };

        this.vm = new this.registration.construct([
            this.loginState,
            this.settingsViewModel
        ]);
        this.dialog = fakeWizardDialog();
        this.vm.wizardDialog = this.dialog;
        this.vm.reloadOverlay = {show: () => context.calls.push(["reloadShow"])};
    }
});

QUnit.test(
    "showDialog is disabled without wizard config and for non admins outside first run",
    function (assert) {
        const vm = this.vm;
        this.vm.allViewModels = [];

        window.CONFIG_WIZARD = false;
        window.CONFIG_FIRST_RUN = true;
        vm.showDialog();
        assert.deepEqual(this.calls, []);
        assert.strictEqual(this.dialog.modalCalls.length, 0);

        window.CONFIG_WIZARD = true;
        window.CONFIG_FIRST_RUN = false;
        this.isAdmin = false;
        vm.showDialog();
        assert.deepEqual(this.calls, []);
        assert.strictEqual(this.dialog.modalCalls.length, 0);

        this.isAdmin = true;
        vm.showDialog();
        assert.deepEqual(this.calls, [["wizardGet"]]);
        assert.strictEqual(this.dialog.modalCalls.length, 1);

        this.calls.length = 0;
        this.dialog.modalCalls.length = 0;
        this.isAdmin = false;
        window.CONFIG_FIRST_RUN = true;
        vm.showDialog();
        assert.deepEqual(this.calls, [["wizardGet"]]);
        assert.strictEqual(
            this.dialog.modalCalls.length,
            1,
            "first run opens the wizard even for non admins"
        );
    }
);

QUnit.test(
    "showDialog filters required wizards and notifies the viewmodels",
    function (assert) {
        const vm = this.vm;
        const events = [];
        const response = this.wizardResponse;
        vm.allViewModels = [
            {
                onWizardDetails: (data) => events.push(["details", data === response])
            },
            {onWizardShow: () => events.push(["show"])},
            {
                onBeforeWizardTabChange: (next, current) => {
                    events.push(["beforeTab", next, current]);
                    return true;
                }
            },
            {
                onAfterWizardTabChange: (current) => events.push(["afterTab", current])
            }
        ];

        vm.showDialog();

        assert.deepEqual(vm.wizards, ["corewizard"]);
        assert.strictEqual(this.dialog.modalCalls.length, 1);
        assert.strictEqual(typeof this.dialog.modalCalls[0].minHeight, "function");
        assert.strictEqual(this.dialog.cssCalls.length, 1);
        assert.deepEqual(events, [
            ["details", true],
            ["show"],
            ["beforeTab", "#wizard_firstrun_start", undefined],
            ["afterTab", "#wizard_firstrun_start"]
        ]);
    }
);

QUnit.test(
    "showDialog does not call modal again while the dialog is visible",
    function (assert) {
        const vm = this.vm;
        vm.allViewModels = [];
        this.dialog.visible = true;

        vm.showDialog();

        assert.deepEqual(this.calls, [["wizardGet"]]);
        assert.strictEqual(this.dialog.modalCalls.length, 0);
    }
);

QUnit.test("closeDialog hides the dialog", function (assert) {
    const vm = this.vm;
    this.dialog.visible = true;

    vm.closeDialog();

    assert.strictEqual(this.dialog.visible, false);
    assert.ok(this.dialog.modalCalls.includes("hide"));
});

QUnit.test("onSettingsPreventRefresh mirrors the dialog visibility", function (assert) {
    const vm = this.vm;

    this.dialog.visible = false;
    assert.notOk(vm.onSettingsPreventRefresh());

    this.dialog.visible = true;
    assert.ok(vm.onSettingsPreventRefresh());
});

QUnit.test("onStartup wires the dialog events to the core UI", function (assert) {
    const vm = this.vm;
    const dialogElement = $('<div id="wizard_dialog"></div>').appendTo("#qunit-fixture");
    const overlayElement = $('<div id="reloadui_overlay"></div>').appendTo(
        "#qunit-fixture"
    );

    vm.onStartup();

    assert.strictEqual(vm.wizardDialog[0], dialogElement[0]);
    assert.strictEqual(vm.reloadOverlay[0], overlayElement[0]);

    vm.wizardDialog.trigger("show");
    assert.strictEqual(window.OctoPrint.coreui.wizardOpen, true);
    vm.wizardDialog.trigger("hidden");
    assert.strictEqual(window.OctoPrint.coreui.wizardOpen, false);
});

QUnit.test(
    "onAllBound configures the wizard and leaves showDialog guarded",
    function (assert) {
        const vm = this.vm;
        const events = [];
        const allViewModels = [
            {
                onAfterWizardTabChange: (current) => events.push(["afterTab", current])
            }
        ];
        window.CONFIG_WIZARD = false;

        vm.onAllBound(allViewModels);

        assert.strictEqual(typeof this.dialog.options, "object");
        assert.strictEqual(this.dialog.options.tabClass, "nav nav-list");
        assert.strictEqual(this.dialog.options.nextSelector, ".button-next");
        assert.strictEqual(this.dialog.options.previousSelector, ".button-previous");
        assert.strictEqual(this.dialog.options.finishSelector, ".button-finish");
        assert.strictEqual(this.dialog.options.withVisible, false);
        assert.deepEqual(events, []);
        assert.deepEqual(this.calls, []);
    }
);

QUnit.test(
    "the wizard tab callbacks update buttons and enforce tab change vetoes",
    function (assert) {
        const vm = this.vm;
        const events = [];
        const allViewModels = [
            {
                onAfterWizardTabChange: (current) => events.push(["afterTab", current])
            },
            {
                onBeforeWizardTabChange: (next, current) => {
                    events.push(["before", 1, next, current]);
                    return false;
                }
            },
            {
                onBeforeWizardTabChange: (next, current) => {
                    events.push(["before", 2, next, current]);
                    return true;
                }
            }
        ];
        window.CONFIG_WIZARD = false;
        vm.onAllBound(allViewModels);
        const options = this.dialog.options;
        const nextButton = this.dialog.elements[".button-next"];
        const finishButton = this.dialog.elements[".button-finish"];

        assert.strictEqual(options.onTabClick(), false);

        this.dialog.navigationLength = 1;
        options.onTabShow([{id: "wizard_firstrun_end"}], [], 1);
        assert.deepEqual(nextButton.calls, ["hide"]);
        assert.deepEqual(finishButton.calls, ["show", ["removeClass", "disabled"]]);
        assert.deepEqual(events, [["afterTab", "wizard_firstrun_end"]]);

        events.length = 0;
        nextButton.calls.length = 0;
        finishButton.calls.length = 0;
        options.onTabShow([{id: "wizard_firstrun_start"}], [], 0);
        assert.deepEqual(finishButton.calls, ["hide"]);
        assert.deepEqual(nextButton.calls, ["show"]);
        assert.deepEqual(events, [["afterTab", "wizard_firstrun_start"]]);

        events.length = 0;
        assert.strictEqual(
            options.onTabChange([{id: "wizard_firstrun_start"}], [], -1, 1, [
                {id: "wizard_firstrun_end"}
            ]),
            undefined,
            "invalid tab indexes are ignored"
        );
        assert.deepEqual(events, []);

        const result = options.onTabChange([{id: "wizard_firstrun_start"}], [], 0, 1, [
            {id: "wizard_firstrun_end"}
        ]);
        assert.strictEqual(result, false);
        assert.deepEqual(events, [
            ["before", 1, "wizard_firstrun_end", "wizard_firstrun_start"],
            ["before", 2, "wizard_firstrun_end", "wizard_firstrun_start"]
        ]);
    }
);

QUnit.test(
    "onFinish stops at the first veto and does not call later checks",
    function (assert) {
        const vm = this.vm;
        const events = [];
        let finishCalls = 0;
        const allViewModels = [
            {
                onBeforeWizardFinish: () => {
                    events.push("before1");
                    return false;
                }
            },
            {
                onBeforeWizardFinish: () => {
                    events.push("before2");
                    return true;
                }
            }
        ];
        window.CONFIG_WIZARD = false;
        vm.onAllBound(allViewModels);
        this.dialog.visible = true;
        vm.finishWizard = () => {
            finishCalls++;
            return $.Deferred().resolve().promise();
        };

        this.dialog.options.onFinish();

        assert.deepEqual(events, ["before1"]);
        assert.strictEqual(finishCalls, 0);
        assert.strictEqual(
            this.dialog.visible,
            true,
            "the dialog stays open when a veto exists"
        );
        assert.notOk(this.dialog.modalCalls.includes("hide"));
    }
);

QUnit.test(
    "onFinish finishes the wizard, closes it and shows the reload overlay when requested",
    function (assert) {
        const vm = this.vm;
        const events = [];
        const allViewModels = [
            {onBeforeWizardFinish: () => true},
            {
                onWizardFinish: () => {
                    events.push("finish1");
                    return "reload";
                }
            },
            {
                onWizardFinish: () => {
                    events.push("finish2");
                    return undefined;
                }
            },
            {
                onAfterWizardFinish: () => {
                    events.push("after");
                }
            }
        ];
        window.CONFIG_WIZARD = false;
        vm.onAllBound(allViewModels);
        this.dialog.visible = true;
        this.calls.length = 0;
        vm.finishWizard = () => {
            events.push("finishWizard");
            return $.Deferred().resolve().promise();
        };

        this.dialog.options.onFinish();

        assert.deepEqual(events, ["finish1", "finish2", "finishWizard", "after"]);
        assert.strictEqual(this.dialog.visible, false);
        assert.ok(this.dialog.modalCalls.includes("hide"));
        assert.deepEqual(this.calls, [["reloadShow"]]);
    }
);

QUnit.test(
    "onFinish does not show the reload overlay when no reload is requested",
    function (assert) {
        const vm = this.vm;
        let afterCalled = false;
        window.CONFIG_WIZARD = false;
        vm.onAllBound([
            {onBeforeWizardFinish: () => true},
            {onWizardFinish: () => undefined},
            {onAfterWizardFinish: () => (afterCalled = true)}
        ]);
        this.dialog.visible = true;
        this.calls.length = 0;
        vm.finishWizard = () => $.Deferred().resolve().promise();

        this.dialog.options.onFinish();

        assert.strictEqual(afterCalled, true);
        assert.strictEqual(this.dialog.visible, false);
        assert.deepEqual(this.calls, []);
    }
);

QUnit.test("finishWizard saves settings before finishing the wizard", function (assert) {
    const vm = this.vm;
    let saved = false;
    let finished = false;
    let resolvedArgs;

    vm.wizards = ["corewizard"];
    vm.finishWizard()
        .done(function () {
            saved = true;
            resolvedArgs = arguments.length;
        })
        .fail(() => {
            finished = true;
        });

    assert.strictEqual(vm.finishing, true);
    assert.deepEqual(this.calls, [["saveData"]]);

    this.saveDeferred.resolve();
    assert.deepEqual(this.calls, [["saveData"], ["wizardFinish", ["corewizard"]]]);
    assert.strictEqual(vm.finishing, true, "still finishing while the POST runs");
    assert.notOk(saved);
    assert.notOk(finished);

    this.finishDeferred.resolve();
    assert.strictEqual(vm.finishing, false);
    assert.ok(saved);
    assert.notOk(finished);
    assert.strictEqual(resolvedArgs, 1);
});

QUnit.test(
    "finishWizard rejects without finishing the wizard when saving settings fails",
    function (assert) {
        const vm = this.vm;
        let rejected = false;
        let resolved = false;

        vm.finishWizard()
            .done(() => (resolved = true))
            .fail(() => (rejected = true));

        this.saveDeferred.reject();

        assert.ok(rejected);
        assert.notOk(resolved);
        assert.deepEqual(this.calls, [["saveData"]]);
    }
);

QUnit.test(
    "finishWizard rejects and clears the finishing flag when the wizard finish fails",
    function (assert) {
        const vm = this.vm;
        let rejected = false;
        let resolved = false;

        vm.finishWizard()
            .done(() => (resolved = true))
            .fail(() => (rejected = true));

        this.saveDeferred.resolve();
        assert.deepEqual(this.calls, [["saveData"], ["wizardFinish", vm.wizards]]);
        this.finishDeferred.reject();

        assert.ok(rejected);
        assert.notOk(resolved);
        assert.strictEqual(vm.finishing, false);
    }
);
