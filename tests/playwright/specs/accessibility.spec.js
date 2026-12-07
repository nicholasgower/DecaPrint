// @ts-check
const {test, expect} = require("../fixtures");
const AxeBuilder = require("@axe-core/playwright").default;

const TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"];

// The UI currently has serious accessibility violations. They are recorded
// here so the suite notices when the set changes: remove a rule once it is
// fixed, add one only together with the fix that introduces it.
const KNOWN_LOGIN = ["color-contrast", "html-has-lang"];
const KNOWN_CORE = [
    "aria-hidden-focus",
    "button-name",
    "color-contrast",
    "html-has-lang",
    "label",
    "label-content-name-mismatch",
    "link-name",
    "nested-interactive"
];
const KNOWN_SETTINGS = ["color-contrast"];

async function ruleIds(page, selector) {
    let builder = new AxeBuilder({page}).withTags(TAGS);
    if (selector) {
        builder = builder.include(selector);
    }

    const results = await builder.analyze();
    const ids = results.violations
        .filter((violation) => ["serious", "critical"].includes(violation.impact))
        .map((violation) => violation.id);

    return [...new Set(ids)].sort();
}

test.describe("Accessibility", () => {
    test("login page matches the known violations", async ({page, ui}) => {
        await ui.gotoLogin();

        expect(await ruleIds(page)).toEqual(KNOWN_LOGIN);
    });

    test("core page matches the known violations", async ({page, ui}) => {
        await ui.gotoLoggedInCore();

        expect(await ruleIds(page)).toEqual(KNOWN_CORE);
    });

    test("settings dialog matches the known violations", async ({page, ui, util}) => {
        await util.setCookie("python_eol_notified", "true");
        await ui.gotoLoggedInCore();
        await page.getByTestId("settings-open").click();
        await expect(page.getByTestId("settings-dialog")).toBeVisible();

        expect(await ruleIds(page, '[data-test-id="settings-dialog"]')).toEqual(
            KNOWN_SETTINGS
        );
    });
});
