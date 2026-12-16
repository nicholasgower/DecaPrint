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

    test("autoscroll is a labelled checkbox that toggles with scroll to end", async ({
        page
    }) => {
        const autoscroll = page.getByRole("checkbox", {name: "Autoscroll"});
        const scrollToEnd = page.getByRole("link", {name: "Scroll to end"});
        const output = page.locator("#terminal-output");
        const scrollTop = () => output.evaluate((element) => element.scrollTop);

        await page.locator("#terminal-command").fill("M115");
        await page.locator("#terminal-send").click();
        await expect(output).toContainText("FIRMWARE_NAME", {timeout: 15_000});

        await expect(autoscroll).toBeChecked();
        await expect(scrollToEnd).toBeHidden();

        await autoscroll.uncheck();
        await expect(autoscroll).not.toBeChecked();
        await expect(scrollToEnd).toBeVisible();

        await output.evaluate((element) => {
            element.scrollTop = 0;
        });
        await page.waitForTimeout(400);
        await scrollToEnd.click();
        await expect.poll(scrollTop).toBeGreaterThan(0);

        await output.evaluate((element) => {
            element.scrollTop = 0;
        });
        await page.waitForTimeout(400);
        await autoscroll.check();
        await expect(autoscroll).toBeChecked();
        await expect(scrollToEnd).toBeHidden();
        await expect.poll(scrollTop).toBeGreaterThan(0);
    });
});
