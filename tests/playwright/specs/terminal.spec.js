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

    test("timestamps are stored on the server and survive a reload", async ({
        page,
        context,
        baseURL
    }) => {
        const headers = {"X-OctoPrint-Api-Version": "2.0.0"};
        const settingsUrl = baseURL + "/api/settings";
        const response = await context.request.post(settingsUrl, {
            data: {terminal: {showTimestamps: true}},
            headers
        });
        await expect(response.ok()).toBeTruthy();

        try {
            const marker = `TIMESTAMP-SURVIVES-${Date.now()}`;
            await page.locator("#terminal-command").fill(`M117 ${marker}`);
            await page.locator("#terminal-send").click();

            const output = page.locator("#terminal-output");
            const stamped = output
                .locator("span")
                .filter({
                    hasText: new RegExp(
                        `^\\d{4}-\\d{2}-\\d{2} \\d{2}:\\d{2}:\\d{2} .*${marker}`
                    )
                })
                .last();
            await expect(stamped).toBeVisible({timeout: 15_000});
            const stampedLine = await stamped.innerText();

            await page.reload();
            await page.waitForFunction(
                () =>
                    window.OctoPrint &&
                    window.OctoPrint.coreui &&
                    window.OctoPrint.coreui.startedUp,
                {timeout: 15_000}
            );
            await page.getByRole("tab", {name: "Terminal", exact: true}).click();
            await expect(page.locator("#terminal-output")).toContainText(
                stampedLine.trim(),
                {timeout: 15_000}
            );
        } finally {
            await context.request.post(settingsUrl, {
                data: {terminal: {showTimestamps: false}},
                headers
            });
        }
    });

    test("scrolling to the bottom enables autoscroll", async ({page}) => {
        const output = page.locator("#terminal-output");
        const autoscroll = page.getByRole("checkbox", {name: "Autoscroll"});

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

        await expect(autoscroll).toBeChecked();

        await output.evaluate((element) => {
            element.scrollTop = 0;
            element.dispatchEvent(new Event("scroll"));
        });
        await expect(autoscroll).not.toBeChecked();

        await output.evaluate((element) => {
            element.scrollTop = element.scrollHeight;
            element.dispatchEvent(new Event("scroll"));
        });
        await expect(autoscroll).toBeChecked();
    });
});
