// @ts-check
const {test, expect} = require("../fixtures");

test.describe("Printer Benchmarker", {tag: "@isolated"}, () => {
    test("runs a two-printer benchmark and shows the result table", async ({
        page,
        ui
    }) => {
        await ui.gotoLoggedInCore();

        await page.getByTestId("settings-open").click();
        await expect(page.getByTestId("settings-dialog")).toBeVisible();
        await page.locator("#settings_plugin_benchmarker_link a").click();

        await expect(page.locator("#settings_plugin_benchmarker")).toBeVisible();
        await page.locator("#benchmarker-count").fill("2");
        await page.locator("#benchmarker-lines").fill("200");
        await page.locator("#benchmarker-maxseconds").fill("60");

        await page.getByTestId("benchmarker-start").click();

        const result = page.getByTestId("benchmarker-result");
        await expect(result).toBeVisible({timeout: 60_000});
        await expect(result).toContainText("bench-0");
        await expect(result).toContainText("bench-1");
        await expect(result).toContainText("VIRTUAL2");
        await expect(result).toContainText("Lines/sec per printer");
    });
});
