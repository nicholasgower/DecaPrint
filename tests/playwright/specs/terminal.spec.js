// @ts-check
const {test, expect} = require("../fixtures");

test.describe("Terminal", {tag: "@isolated"}, () => {
    test.beforeEach(async ({page, ui, loginApi, connectionApi}) => {
        await loginApi.loginDefault();
        await connectionApi.ensureConnected("serial", {port: "VIRTUAL"});
        await ui.gotoLoggedInCore();
        await expect(page.getByTestId("state-string")).toHaveText("Operational", {
            timeout: 15_000
        });

        await page.getByRole("link", {name: "Terminal", exact: true}).click();
        await expect(page.locator("#terminal-command")).toBeVisible();
    });

    test("sends a command and shows the printer response", async ({page}) => {
        await page.locator("#terminal-command").fill("M115");
        await page.locator("#terminal-send").click();

        await expect(page.locator("#terminal-output")).toContainText(
            "FIRMWARE_NAME",
            {timeout: 15_000}
        );
    });
});
