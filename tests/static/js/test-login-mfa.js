QUnit.module("login mfa section");

QUnit.test("the plugin title is set as text, never as markup", function (assert) {
    const title = 'x" onmouseover="alert(1)';
    const $section = OctoPrintMfa.buildMfaSection(
        "totp",
        title,
        '<input type="text" data-mfa="code">'
    );
    $("#qunit-fixture").append($section);

    const $heading = $section.find(".accordion-heading");
    const $link = $heading.find("a");

    assert.strictEqual(
        $heading.find("[onmouseover]").length,
        0,
        "no attribute was injected into the heading"
    );
    assert.strictEqual($link.text(), title, "the title is shown as text");
    assert.strictEqual(
        $link.attr("aria-label"),
        title,
        "the accessible label carries the same text"
    );
    assert.strictEqual($link.attr("href"), "#mfa-form-totp");
    assert.strictEqual(
        $section.find("#mfa-form-totp input[data-mfa='code']").length,
        1,
        "the plugin form is rendered inside the section"
    );
    assert.ok($section.find("#mfa-form-totp").hasClass("in"));
});
