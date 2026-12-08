function bind(html, viewModel) {
    const host = document.createElement("div");
    host.innerHTML = html;
    $("#qunit-fixture").append(host);
    ko.applyBindings(viewModel, host);
    return host;
}

QUnit.module("toggle binding");

QUnit.test("clicking toggles the observable and the active class", function (assert) {
    const active = ko.observable(false);
    bind('<button id="toggle" data-bind="toggle: active">toggle</button>', {active});

    const button = $("#qunit-fixture #toggle");
    assert.notOk(button.hasClass("active"));

    button.click();
    assert.ok(active());
    assert.ok(button.hasClass("active"));

    active(false);
    assert.notOk(button.hasClass("active"), "the binding follows the observable");
});

QUnit.test("the binding requires an observable", function (assert) {
    const host = document.createElement("div");
    host.innerHTML = '<button data-bind="toggle: value">toggle</button>';
    $("#qunit-fixture").append(host);

    assert.throws(
        () => ko.applyBindings({value: true}, host),
        /observable/,
        "a plain value is rejected"
    );
});

QUnit.module("toggleContent binding");

QUnit.test("clicking toggles the icon and slides the container", function (assert) {
    const done = assert.async();

    bind(
        '<div class="entry">' +
            "<a id=\"toggle-link\" data-bind=\"toggleContent: {class: 'fa-caret-right fa-caret-down', container: '.content', onComplete: onComplete}\">" +
            '<i class="fas fa-caret-down"></i> link</a>' +
            '<div class="content">content</div>' +
            "</div>",
        {
            onComplete: () => {
                assert.notOk(
                    $("#qunit-fixture .entry .content").is(":visible"),
                    "the container is hidden"
                );
                done();
            }
        }
    );

    const link = $("#qunit-fixture #toggle-link");
    const icon = link.children("i");
    const hiddenBefore = !$("#qunit-fixture .entry .content").is(":visible");

    assert.notOk(icon.hasClass("fa-caret-right"));
    assert.ok(icon.hasClass("fa-caret-down"));
    assert.notOk(hiddenBefore, "the container starts visible");

    link.click();

    assert.ok(icon.hasClass("fa-caret-right"), "the icon flipped right away");
    assert.notOk(icon.hasClass("fa-caret-down"));
});

QUnit.module("progressbar binding");

QUnit.test("the bar width, text and active state follow the options", function (assert) {
    const viewModel = {
        percentage: ko.observable(42),
        text: ko.observable("42%"),
        active: ko.observable(false),
        barClass: ko.observable("")
    };
    bind(
        '<div id="progress" data-bind="progressbar: {percentage: percentage, text: text, active: active, barClass: barClass}"></div>',
        viewModel
    );

    const progress = $("#qunit-fixture #progress");
    assert.ok(progress.hasClass("progress"));
    assert.strictEqual($(".bar", progress).get(0).style.width, "42%");
    assert.strictEqual($(".progress-text-front", progress).text(), "42%");
    assert.strictEqual($(".progress-text-back", progress).text(), "42%");
    const front = $(".progress-text-front", progress);
    const back = $(".progress-text-back", progress);
    assert.ok(front.attr("style").includes("clip-path"));
    assert.notStrictEqual(
        window.getComputedStyle(front.get(0)).clipPath,
        "none",
        "the front text is clipped"
    );
    assert.notStrictEqual(
        front.attr("style"),
        back.attr("style"),
        "front and back are clipped on opposite sides"
    );
    assert.notOk(progress.hasClass("progress-striped"));

    viewModel.active(true);
    assert.ok(progress.hasClass("progress-striped active"));

    viewModel.barClass("bar-danger");
    assert.ok($(".bar", progress).hasClass("bar-danger"));
    viewModel.barClass("bar-warning");
    assert.notOk($(".bar", progress).hasClass("bar-danger"));
    assert.ok($(".bar", progress).hasClass("bar-warning"));
});

QUnit.test("out of range percentages are clamped to zero", function (assert) {
    const viewModel = {
        percentage: ko.observable(150),
        text: ko.observable("150%"),
        active: ko.observable(false),
        barClass: ko.observable("")
    };
    bind(
        '<div id="bounded" data-bind="progressbar: {percentage: percentage, text: text}"></div>',
        viewModel
    );

    const progress = $("#qunit-fixture #bounded");
    assert.strictEqual($(".bar", progress).get(0).style.width, "0%");
    assert.strictEqual($(".progress-text-front", progress).text(), "150%");

    viewModel.percentage("nope");
    assert.strictEqual($(".bar", progress).get(0).style.width, "0%");
});

QUnit.module("slimScrolledForeach binding");

QUnit.test("an array renders the same items as foreach", function (assert) {
    const items = ko.observableArray(["one", "two", "three"]);
    bind(
        '<div id="list" data-bind="slimScrolledForeach: items"><span class="item" data-bind="text: $data"></span></div>',
        {items}
    );

    assert.strictEqual($("#qunit-fixture #list .item").length, 3);
    assert.strictEqual(
        $("#qunit-fixture #list").text().replace(/\s/g, ""),
        "onetwothree"
    );

    items.push("four");
    assert.strictEqual($("#qunit-fixture #list .item").length, 4);
});

QUnit.test("the object form forwards data and slimScroll options", function (assert) {
    const done = assert.async();
    window.slimScrollCalls.length = 0;
    const items = ko.observableArray(["a", "b"]);

    bind(
        '<div id="object-list" data-bind="slimScrolledForeach: {data: items, slimscroll: {height: \'100px\'}}"><span class="item" data-bind="text: $data"></span></div>',
        {items}
    );

    assert.strictEqual($("#qunit-fixture #object-list .item").length, 2);
    assert.ok(
        ko.virtualElements.allowedBindings.slimScrolledForeach,
        "the binding works on virtual elements"
    );

    const check = () => {
        const call = window.slimScrollCalls.find(
            (entry) => entry.element.id === "object-list"
        );
        if (!call) {
            setTimeout(check, 5);
            return;
        }
        assert.strictEqual(call.element.id, "object-list");
        assert.strictEqual(call.options.height, "100px");
        done();
    };
    check();
});
