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

        await page.getByRole("tab", {name: "Terminal", exact: true}).click();
        await expect(page.locator("#terminal-command")).toBeVisible();
    });

    test("sends a command and shows the printer response", async ({page}) => {
        await page.locator("#terminal-command").fill("M115");
        await page.locator("#terminal-send").click();

        await expect(page.locator("#terminal-output")).toContainText("FIRMWARE_NAME", {
            timeout: 15_000
        });
    });

    test("scrolling to the bottom enables autoscroll", async ({page}) => {
        const output = page.locator("#terminal-output");
        const autoscroll = page.locator(
            "#terminal-autoscroll-panel .terminal-autoscroll"
        );

        for (let i = 0; i < 6; i++) {
            await page.locator("#terminal-command").fill("M115");
            await page.locator("#terminal-send").click();
        }
        await expect(output).toContainText("FIRMWARE_NAME", {timeout: 15_000});
        await page.waitForFunction(
            () => {
                const element = document.querySelector("#terminal-output");
                return element.scrollHeight > element.clientHeight + 20;
            },
            null,
            {timeout: 15_000}
        );

        await expect(autoscroll).toHaveClass(/active/);

        await output.evaluate((element) => {
            element.scrollTop = 0;
            element.dispatchEvent(new Event("scroll"));
        });
        await expect(autoscroll).not.toHaveClass(/active/);

        await output.evaluate((element) => {
            element.scrollTop = element.scrollHeight;
            element.dispatchEvent(new Event("scroll"));
        });
        await expect(autoscroll).toHaveClass(/active/);
    });
});
