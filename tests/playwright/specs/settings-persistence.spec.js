// @ts-check
const {test, expect} = require("../fixtures");

async function openAppearance(page) {
    await page.getByTestId("settings-open").click();
    await expect(page.getByTestId("settings-dialog")).toBeVisible();
    const link = page.locator("#settings_appearance_link a");
    if (!(await link.isVisible())) {
        // third-party settings menu plugins move the list behind dropdowns
        const toggle = page
            .locator("#settings_appearance_link")
            .locator('xpath=ancestor::li[contains(@class,"dropdown")][1]/a[1]');
        if (await toggle.count()) {
            await toggle.click();
        }
    }
    await link.click();
    await expect(page.locator("#settings-appearanceShowInternalFilename")).toBeVisible();
}

async function readShowInternalFilename(page) {
    const response = await page.request.get("/api/settings");
    expect(response.ok()).toBeTruthy();
    const settings = await response.json();
    return settings.appearance.showInternalFilename;
}

test.describe("Settings persistence", {tag: "@isolated"}, () => {
    test("a changed setting survives a reload and can be restored", async ({
        page,
        ui
    }) => {
        await ui.gotoLoggedInCore();
        await openAppearance(page);

        const checkbox = page.locator("#settings-appearanceShowInternalFilename");
        const original = await checkbox.isChecked();
        const changed = !original;

        await checkbox.setChecked(changed);
        await page.getByTestId("settings-save").click();
        await expect(page.getByTestId("settings-dialog")).toBeHidden();

        await expect
            .poll(() => readShowInternalFilename(page), {timeout: 15_000})
            .toBe(changed);

        await page.reload();
        await ui.coreHasLoaded();
        await openAppearance(page);
        await expect(checkbox).toHaveJSProperty("checked", changed);

        // restore the original value so the instance is left untouched
        await checkbox.setChecked(original);
        await page.getByTestId("settings-save").click();
        await expect(page.getByTestId("settings-dialog")).toBeHidden();

        await expect
            .poll(() => readShowInternalFilename(page), {timeout: 15_000})
            .toBe(original);
    });
});
