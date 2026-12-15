QUnit.module("FirstRunWizardViewModel", {
    beforeEach: function () {
        const context = this;
        this.registration = OCTOPRINT_VIEWMODELS.find(
            (entry) => entry.construct.name === "FirstRunWizardViewModel"
        );
        this.dialogs = [];
        this.originalShowMessageDialog = window.showMessageDialog;
        window.showMessageDialog = (options) => this.dialogs.push(options);

        this.vm = new this.registration.construct([]);
        this.context = context;
    },
    afterEach: function () {
        window.showMessageDialog = this.originalShowMessageDialog;
        $("#qunit-fixture #wizard_firstrun_end").remove();
    }
});

QUnit.test("allAcknowledged requires all three checkboxes", function (assert) {
    const vm = this.vm;

    assert.notOk(vm.allAcknowledged());

    vm.dontPrintUnattendedAcknowledged(true);
    assert.notOk(vm.allAcknowledged());

    vm.dontPortForwardAcknowledged(true);
    assert.notOk(vm.allAcknowledged());

    vm.fundingRequestAcknowledged(true);
    assert.ok(vm.allAcknowledged());

    vm.dontPortForwardAcknowledged(false);
    assert.notOk(vm.allAcknowledged());
});

QUnit.test("onAfterBinding detects the first run end page", function (assert) {
    const vm = this.vm;

    vm.onAfterBinding();
    assert.strictEqual(vm.acknowledgementNeeded, false);

    $('<div id="wizard_firstrun_end"></div>').appendTo("#qunit-fixture");
    vm.onAfterBinding();
    assert.strictEqual(vm.acknowledgementNeeded, true);

    $("#qunit-fixture #wizard_firstrun_end").remove();
    vm.onAfterBinding();
    assert.strictEqual(vm.acknowledgementNeeded, false);
});

QUnit.test(
    "without acknowledgements needed tab changes and finish are allowed",
    function (assert) {
        const vm = this.vm;
        vm.acknowledgementNeeded = false;

        assert.strictEqual(
            vm.onBeforeWizardTabChange("wizard_firstrun_end", "wizard_firstrun_end"),
            true
        );
        assert.strictEqual(vm.onBeforeWizardFinish(), true);
        assert.notOk(vm.error());
        assert.strictEqual(this.dialogs.length, 0);
    }
);

QUnit.test(
    "tab changes away from the end page do not require acknowledgements",
    function (assert) {
        const vm = this.vm;
        vm.acknowledgementNeeded = true;

        assert.strictEqual(
            vm.onBeforeWizardTabChange("other", "wizard_firstrun_start"),
            true
        );
        assert.strictEqual(vm.onBeforeWizardTabChange("other", undefined), true);
        assert.strictEqual(
            vm.onBeforeWizardTabChange("wizard_firstrun_end", undefined),
            true
        );
        assert.notOk(vm.error());
        assert.strictEqual(this.dialogs.length, 0);
    }
);

QUnit.test(
    "leaving the end page before acknowledging shows the dialog and blocks",
    function (assert) {
        const vm = this.vm;
        vm.acknowledgementNeeded = true;
        vm.dontPrintUnattendedAcknowledged(true);
        vm.dontPortForwardAcknowledged(true);

        assert.strictEqual(
            vm.onBeforeWizardTabChange("other", "wizard_firstrun_end"),
            false
        );
        assert.ok(vm.error());
        assert.strictEqual(this.dialogs.length, 1);
        assert.strictEqual(
            this.dialogs[0].title,
            "Please acknowledge the safety warnings and call for funding"
        );
        assert.ok(
            this.dialogs[0].message.includes(
                "You haven't yet acknowledged all safety warnings"
            )
        );

        vm.fundingRequestAcknowledged(true);
        assert.strictEqual(
            vm.onBeforeWizardTabChange("other", "wizard_firstrun_end"),
            true
        );
        assert.strictEqual(
            this.dialogs.length,
            1,
            "no second dialog once everything is acknowledged"
        );
    }
);

QUnit.test("finishing the wizard before acknowledging is blocked", function (assert) {
    const vm = this.vm;
    vm.acknowledgementNeeded = true;

    assert.strictEqual(vm.onBeforeWizardFinish(), false);
    assert.ok(vm.error());
    assert.strictEqual(this.dialogs.length, 1);

    vm.dontPrintUnattendedAcknowledged(true);
    vm.dontPortForwardAcknowledged(true);
    assert.strictEqual(vm.onBeforeWizardFinish(), false);
    assert.strictEqual(this.dialogs.length, 2);

    vm.fundingRequestAcknowledged(true);
    assert.strictEqual(vm.onBeforeWizardFinish(), true);
    assert.strictEqual(this.dialogs.length, 2);
});
