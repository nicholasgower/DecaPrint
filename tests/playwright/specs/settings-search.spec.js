// @ts-check
const {test, expect} = require("../fixtures");
const AxeBuilder = require("@axe-core/playwright").default;

const TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"];

function searchInput(page) {
    return page.getByTestId("settings-search");
}

function results(page) {
    return page.locator('#settings_dialog_search_results [role="option"]');
}

test.describe("Settings search", () => {
    test.beforeEach(async ({page, ui, util}) => {
        await util.setCookie("python_eol_notified", "true");
        await ui.gotoLoggedInCore();
        await page.getByTestId("settings-open").click();
        await expect(page.getByTestId("settings-dialog")).toBeVisible();
    });

    test("Ctrl+F focuses the box and typing replaces the tab list", async ({page}) => {
        const input = searchInput(page);

        await page.getByTestId("settings-dialog").press("Control+f");
        await expect(input).toBeFocused();

        await input.fill("webcam");
        await expect(results(page).first()).toBeVisible();
        await expect(page.locator("#settingsTabs")).toBeHidden();
        await expect(page.getByTestId("settings-search-back")).toBeVisible();
    });

    test("clicking a result activates the tab and highlights the target", async ({
        page
    }) => {
        await searchInput(page).fill("webcam");

        // "Webcam" is also the label of the webcam assignment on the printer
        // connection tab, so pick the webcam tab's own section by its title.
        await results(page).filter({hasText: "Webcam Streaming"}).first().click();

        await expect(page.locator("#settings_webcam")).toHaveClass(/active/);
        await expect(
            page.locator("#settings_webcam .settings-search-hit").first()
        ).toBeVisible();
    });

    test("a result in a nested tab activates both tab levels", async ({page}) => {
        await searchInput(page).fill("communication timeout");

        await results(page).filter({hasText: "Communication timeout"}).first().click();

        await expect(page.locator("#settings_plugin_serial_connector")).toHaveClass(
            /active/
        );
        await expect(page.locator("#settings_serial_timeouts")).toHaveClass(/active/);
    });

    test("a plugin settings result is found and jumped to", async ({page}) => {
        await searchInput(page).fill("installed plugins");

        const result = results(page).filter({hasText: "Installed Plugins"}).first();
        await expect(result).toContainText("Plugin Manager");

        await result.click();
        await expect(page.locator("#settings_plugin_pluginmanager_plugins")).toHaveClass(
            /active/
        );
    });

    test("arrow keys move the selection and Enter jumps", async ({page}) => {
        const input = searchInput(page);

        // Only the webcam tab has settings for this query, so which tab the
        // jump opens does not depend on the order of another tab's results.
        await input.fill("fallback webcam");
        await expect(results(page).first()).toBeVisible();

        await input.press("ArrowDown");
        await expect(results(page).nth(1)).toHaveAttribute("aria-selected", "true");

        await input.press("ArrowUp");
        await expect(results(page).first()).toHaveAttribute("aria-selected", "true");

        await input.press("Enter");
        await expect(page.locator("#settings_webcam")).toHaveClass(/active/);
    });

    test("the query survives a jump and the back link restores the tabs", async ({
        page
    }) => {
        const input = searchInput(page);
        await input.fill("webcam");
        await results(page).first().click();

        await expect(input).toHaveValue("webcam");
        await expect(page.locator("#settingsTabs")).toBeHidden();

        await page.getByTestId("settings-search-back").click();

        await expect(page.locator("#settingsTabs")).toBeVisible();
        await expect(input).toHaveValue("");
        await expect(input).toBeFocused();
    });

    test("no match is reported and Escape clears before closing", async ({page}) => {
        const input = searchInput(page);

        await input.fill("zzzznotasetting");
        await expect(page.getByTestId("settings-search-empty")).toBeVisible();
        await expect(page.getByTestId("settings-search-empty")).toHaveText(
            "No settings found"
        );
        await expect(results(page)).toHaveCount(0);

        await input.press("Escape");
        await expect(page.getByTestId("settings-search-empty")).not.toBeVisible();
        await expect(page.locator("#settingsTabs")).toBeVisible();
        await expect(input).toHaveValue("");
        await expect(page.getByTestId("settings-dialog")).toBeVisible();

        await page.getByTestId("settings-dialog").press("Escape");
        await expect(page.getByTestId("settings-dialog")).not.toBeVisible();
    });

    test("results open have no serious accessibility violations", async ({page}) => {
        await searchInput(page).fill("webcam");
        await expect(results(page).first()).toBeVisible();

        const analysis = await new AxeBuilder({page})
            .withTags(TAGS)
            .include('[data-test-id="settings-dialog"]')
            .analyze();

        const ids = analysis.violations
            .filter((violation) => ["serious", "critical"].includes(violation.impact))
            .map((violation) => violation.id);

        expect([...new Set(ids)].sort()).toEqual([]);
    });

    test("search field shares the standard search design and has no leading icon", async ({
        page
    }) => {
        const input = searchInput(page);
        await expect(input).toHaveClass(/search-query/);
        await expect(
            page.locator("#settings_dialog_search .settings-search-addon")
        ).toHaveCount(0);
        await expect(page.locator("#settings_dialog_search .fa-search")).toHaveCount(0);

        const radius = await input.evaluate(
            (element) => window.getComputedStyle(element).borderRadius
        );
        const installedRadius = await page
            .locator("#settings_plugin_pluginmanager input.search-query")
            .first()
            .evaluate((element) => window.getComputedStyle(element).borderRadius);
        expect(radius).toBe("15px");
        expect(installedRadius).toBe(radius);
    });
});
