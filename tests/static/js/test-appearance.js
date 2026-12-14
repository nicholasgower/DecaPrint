QUnit.module("AppearanceViewModel", {
    beforeEach: function () {
        this.registration = OCTOPRINT_VIEWMODELS.find(
            (entry) => entry.construct.name === "AppearanceViewModel"
        );
        this.settings = {
            appearance_name: ko.observable(""),
            appearance_color: ko.observable("default"),
            appearance_colorTransparent: ko.observable(false),
            appearance_colorIcon: ko.observable(false)
        };
        this.vm = new this.registration.construct([this.settings]);
    }
});

QUnit.test("the viewmodel uses the settings observables", function (assert) {
    const vm = this.vm;

    assert.strictEqual(vm.name, this.settings.appearance_name);
    assert.strictEqual(vm.color, this.settings.appearance_color);
    assert.strictEqual(vm.colorTransparent, this.settings.appearance_colorTransparent);
    assert.strictEqual(vm.colorIcon, this.settings.appearance_colorIcon);
});

QUnit.test("brand, fullbrand and title follow the configured name", function (assert) {
    const vm = this.vm;

    assert.strictEqual(vm.brand(), "OctoPrint");
    assert.strictEqual(vm.fullbrand(), "OctoPrint");
    assert.strictEqual(vm.title(), "OctoPrint");

    this.settings.appearance_name("My Printer");
    assert.strictEqual(vm.brand(), "My Printer");
    assert.strictEqual(vm.fullbrand(), "OctoPrint: My Printer");
    assert.strictEqual(vm.title(), "My Printer [OctoPrint]");

    this.settings.appearance_name("");
    assert.strictEqual(vm.brand(), "OctoPrint");
    assert.strictEqual(vm.fullbrand(), "OctoPrint");
    assert.strictEqual(vm.title(), "OctoPrint");
});

QUnit.test("theme_color maps the configured color to a hex value", function (assert) {
    const vm = this.vm;
    const expected = {
        red: "#bb645f",
        orange: "#e39665",
        yellow: "#e3d765",
        green: "#98f064",
        blue: "#2e63cc",
        violet: "#9864f0",
        black: "#4f4f4f",
        white: "#e9e9e9",
        default: "#ebebeb",
        unknown: "#ebebeb"
    };

    Object.keys(expected).forEach((color) => {
        this.settings.appearance_color(color);
        assert.strictEqual(vm.theme_color(), expected[color], color);
    });
});

QUnit.test(
    "changing color and icon settings triggers the favicon update",
    function (assert) {
        const vm = this.vm;

        assert.strictEqual(vm.color(), "default");
        assert.notOk(vm.colorIcon());

        vm.color("red");
        vm.colorIcon(true);
        vm.colorIcon(false);
        vm.color("default");

        assert.strictEqual(vm.color(), "default");
        assert.notOk(vm.colorIcon());
    }
);
