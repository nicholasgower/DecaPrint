// @ts-check
const path = require("path");
const {pathToFileURL} = require("url");
const {test, expect} = require("@playwright/test");

// QUnit pages run in a real browser. Playwright is the runner so the pages do
// not depend on a puppeteer download being available.
const PAGES = [
    "test-helpers.html",
    "test-client-base.html",
    "test-printerstate.html",
    "test-temperature.html",
    "test-connection.html",
    "test-files.html",
    "test-settings.html",
    "test-printerprofiles.html",
    "test-access.html",
    "test-bindings.html",
    "test-control.html",
    "test-classicwebcam.html",
    "test-terminal.html",
    "test-timelapse.html",
    "test-slicing.html",
    "test-system.html",
    "test-loginstate.html",
    "test-login-mfa.html",
    "test-announcements.html",
    "test-usersettings.html",
    "test-firstrun-wizard.html",
    "test-wizard.html",
    "test-appearance.html",
    "test-navigation.html",
    "test-bindings-extra.html",
    "test-pluginmanager.html"
];

for (const pageName of PAGES) {
    test(`QUnit: ${pageName}`, async ({page}) => {
        const url = pathToFileURL(
            path.resolve(__dirname, "../../static/js", pageName)
        ).href;
        await page.goto(url);

        await page.waitForFunction(
            () =>
                document
                    .querySelector("#qunit-testresult")
                    ?.textContent.includes("completed"),
            null,
            {timeout: 30_000}
        );

        const result = page.locator("#qunit-testresult");
        const total = (await result.locator(".total").innerText()).trim();
        const failed = (await result.locator(".failed").innerText()).trim();

        if (failed !== "0") {
            const details = await page.locator("#qunit-tests .fail").allInnerTexts();
            expect(failed, details.join("\n\n")).toBe("0");
        }

        expect(Number(total)).toBeGreaterThan(0);
        expect(failed).toBe("0");
    });
}
