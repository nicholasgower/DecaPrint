// @ts-check
const {test, expect} = require("../fixtures");
const AxeBuilder = require("@axe-core/playwright").default;

const TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"];

// The UI currently has serious accessibility violations. They are recorded
// here so the suite notices when a new one appears; a rule outside the
// baseline fails the test. A rule that stops firing is an improvement, so it
// does not fail. Remove it from the baseline when it is fixed.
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

function unexpected(found, baseline) {
    return found.filter((id) => !baseline.includes(id));
}

test.describe("Accessibility", () => {
    test("login page has no new violations", async ({page, ui}) => {
        await ui.gotoLogin();

        expect(unexpected(await ruleIds(page), KNOWN_LOGIN)).toEqual([]);
    });

    test("core page has no new violations", async ({page, ui}) => {
        await ui.gotoLoggedInCore();

        expect(unexpected(await ruleIds(page), KNOWN_CORE)).toEqual([]);
    });

    test("settings dialog has no new violations", async ({page, ui, util}) => {
        await util.setCookie("python_eol_notified", "true");
        await ui.gotoLoggedInCore();
        await page.getByTestId("settings-open").click();
        await expect(page.getByTestId("settings-dialog")).toBeVisible();

        expect(
            unexpected(
                await ruleIds(page, '[data-test-id="settings-dialog"]'),
                KNOWN_SETTINGS
            )
        ).toEqual([]);
    });
});
