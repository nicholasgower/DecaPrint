function bindExtra(html, viewModel) {
    const host = document.createElement("div");
    host.innerHTML = html;
    $("#qunit-fixture").append(host);
    ko.applyBindings(viewModel, host);
    return host;
}

QUnit.module("popover binding", {
    beforeEach: function () {
        const calls = (this.popoverCalls = []);
        this.originalPopover = $.fn.popover;
        $.fn.popover = function (options) {
            calls.push({element: this[0], options: $.extend({}, options)});
            this.data("popover", {options: $.extend({}, options)});
            return this;
        };
    },
    afterEach: function () {
        $.fn.popover = this.originalPopover;
    }
});

QUnit.test("initializes the popover and updates its data options", function (assert) {
    const viewModel = {
        title: ko.observable("Tip"),
        content: ko.observable("Body"),
        placement: ko.observable("top"),
        html: ko.observable(true),
        trigger: ko.observable("click"),
        animation: ko.observable(false),
        delay: ko.observable(100),
        container: ko.observable("body")
    };

    bindExtra(
        '<a id="pop" href="#" data-bind="popover: {title: title, content: content, placement: placement, html: html, trigger: trigger, animation: animation, delay: delay, container: container}"></a>',
        viewModel
    );

    assert.strictEqual(this.popoverCalls.length, 1, "plugin initialized once");
    assert.deepEqual(this.popoverCalls[0].options, {
        title: "Tip",
        animation: false,
        placement: "top",
        trigger: "click",
        delay: 100,
        content: "Body",
        html: true,
        container: "body"
    });

    viewModel.title("New title");
    viewModel.content("New body");
    viewModel.placement("bottom");

    assert.strictEqual(this.popoverCalls.length, 1, "update does not reinitialize");
    assert.deepEqual($("#qunit-fixture #pop").data("popover").options, {
        title: "New title",
        animation: false,
        placement: "bottom",
        trigger: "click",
        delay: 100,
        content: "New body",
        html: true,
        container: "body"
    });
});

QUnit.module("contextMenu binding", {
    beforeEach: function () {
        const calls = (this.contextMenuCalls = []);
        this.originalContextMenu = $.fn.contextMenu;
        $.fn.contextMenu = function (options) {
            calls.push({element: this[0], options});
            return this;
        };
    },
    afterEach: function () {
        $.fn.contextMenu = this.originalContextMenu;
    }
});

QUnit.test("passes the unwrapped options and updates them", function (assert) {
    const first = {items: ["a"]};
    const second = {items: ["b"]};
    const menu = ko.observable(first);

    bindExtra('<div id="ctx" data-bind="contextMenu: menu"></div>', {menu});

    assert.ok(this.contextMenuCalls.length >= 1);
    assert.strictEqual(this.contextMenuCalls[0].element.id, "ctx");
    assert.strictEqual(this.contextMenuCalls[0].options, first);
    this.contextMenuCalls.forEach((call) => {
        assert.strictEqual(call.options, first);
    });

    menu(second);
    const last = this.contextMenuCalls[this.contextMenuCalls.length - 1];
    assert.strictEqual(last.options, second);
    assert.ok(
        this.contextMenuCalls.length > 1,
        "changing the observable calls the plugin again"
    );
});

QUnit.module("qrcode binding", {
    beforeEach: function () {
        const calls = (this.qrcodeCalls = []);
        this.originalQrcode = $.fn.qrcode;
        $.fn.qrcode = function (options) {
            calls.push({element: this[0], options: $.extend({}, options)});
            return this;
        };
    },
    afterEach: function () {
        $.fn.qrcode = this.originalQrcode;
    }
});

QUnit.test("fills defaults and updates when options change", function (assert) {
    const text = ko.observable("hello");
    const size = ko.observable(120);
    const fill = ko.observable("#123456");
    const background = ko.observable("");

    bindExtra(
        '<div id="qr" data-bind="qrcode: {text: text, size: size, fill: fill, background: background}"><span class="old">old</span></div>',
        {text, size, fill, background}
    );

    assert.strictEqual($("#qunit-fixture #qr .old").length, 0, "element is emptied");
    assert.strictEqual(this.qrcodeCalls.length, 1);
    assert.strictEqual(this.qrcodeCalls[0].element.id, "qr");
    assert.deepEqual(this.qrcodeCalls[0].options, {
        text: "hello",
        size: 120,
        fill: "#123456",
        background: null,
        label: "",
        fontname: "sans",
        fontcolor: "#000",
        radius: 0,
        ecLevel: "L"
    });

    text("updated");
    size(0);
    fill("");

    assert.strictEqual(this.qrcodeCalls.length, 4);
    assert.deepEqual(this.qrcodeCalls[this.qrcodeCalls.length - 1].options, {
        text: "updated",
        size: 200,
        fill: "#000",
        background: null,
        label: "",
        fontname: "sans",
        fontcolor: "#000",
        radius: 0,
        ecLevel: "L"
    });
});

QUnit.module("valueWithInit binding");

QUnit.test("initializes the observable from the element value", function (assert) {
    const value = ko.observable("old");
    const host = document.createElement("div");
    host.innerHTML =
        '<input id="init-input" value="from-dom" data-bind="valueWithInit: value" />';
    $("#qunit-fixture").append(host);

    ko.applyBindings({value}, host);

    assert.strictEqual(value(), "from-dom");
    assert.strictEqual($("#qunit-fixture #init-input").val(), "from-dom");

    value("updated");
    assert.strictEqual($("#qunit-fixture #init-input").val(), "updated");

    $("#qunit-fixture #init-input").val("typed").trigger("change");
    assert.strictEqual(value(), "typed");
});

QUnit.module("gettext binding", {
    beforeEach: function () {
        this.originalGettext = window.gettext;
    },
    afterEach: function () {
        window.gettext = this.originalGettext;
    }
});

QUnit.test("translates text and falls back to the identity", function (assert) {
    const message = ko.observable("Hello");
    bindExtra('<span id="gt" data-bind="gettext: message()"></span>', {message});
    const element = $("#qunit-fixture #gt");

    assert.ok(ko.virtualElements.allowedBindings.gettext);
    assert.deepEqual(ko.bindingHandlers.gettext.init(), {
        controlsDescendantBindings: true
    });
    assert.strictEqual(element.text(), "Hallo");

    message("Untranslated");
    assert.strictEqual(element.text(), "Untranslated");

    message("<b>escaped</b>");
    assert.strictEqual(element.text(), "<b>escaped</b>");
    assert.strictEqual(element.find("b").length, 0, "content is set as text");

    window.gettext = undefined;
    try {
        message("Raw text");
        assert.strictEqual(element.text(), "Raw text");
    } finally {
        window.gettext = this.originalGettext;
    }
});

QUnit.module("invisible binding");

QUnit.test("toggles visibility following the observable", function (assert) {
    const hidden = ko.observable(true);
    bindExtra('<span id="invis" data-bind="invisible: hidden">content</span>', {hidden});
    const element = $("#qunit-fixture #invis");

    assert.strictEqual(element.css("visibility"), "hidden");

    hidden(false);
    assert.strictEqual(element.css("visibility"), "visible");

    hidden(true);
    assert.strictEqual(element.css("visibility"), "hidden");
});

QUnit.module("allowBindings binding");

QUnit.test("controls whether descendant bindings are applied", function (assert) {
    assert.ok(ko.virtualElements.allowedBindings.allowBindings);
    assert.deepEqual(
        ko.bindingHandlers.allowBindings.init(null, () => false),
        {controlsDescendantBindings: true}
    );
    assert.deepEqual(
        ko.bindingHandlers.allowBindings.init(null, () => true),
        {controlsDescendantBindings: false}
    );

    const host = document.createElement("div");
    host.innerHTML =
        '<!-- ko allowBindings: false --><span id="blocked" data-bind="text: name"></span><!-- /ko -->' +
        '<!-- ko allowBindings: true --><span id="allowed" data-bind="text: name"></span><!-- /ko -->';
    $("#qunit-fixture").append(host);

    ko.applyBindings({name: "value"}, host);

    assert.strictEqual(
        $("#qunit-fixture #blocked").text(),
        "",
        "false stops descendant bindings"
    );
    assert.strictEqual(
        $("#qunit-fixture #allowed").text(),
        "value",
        "true allows descendant bindings"
    );
});
