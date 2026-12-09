// @ts-check
const {test, expect} = require("../fixtures");

const config = {
    type: "off",
    fps: 25,
    postRoll: 0,
    renderAfterPrint: "always"
};
const saved = [];

function timelapseData() {
    return {config: config, files: [], unrendered: []};
}

test.describe("Timelapse", {tag: "@isolated"}, () => {
    test("capture is started and stopped through the configuration", async ({
        page,
        ui,
        loginApi
    }) => {
        const errors = [];
        // the test instance has no webcam, so the classic webcam viewmodel
        // reports the empty stream URL and Chrome reports its unload policy
        const expected = [
            /Permissions policy violation: unload is not allowed/,
            /Empty streamUrl\. Cannot determine stream type\./
        ];
        page.on("pageerror", (error) => {
            errors.push(`[${error.name}] ${error.message}`);
        });
        page.on("console", (message) => {
            if (
                message.type() === "error" &&
                !expected.some((pattern) => pattern.test(message.text()))
            ) {
                errors.push(`[${message.type()}] ${message.text()}`);
            }
        });

        // the test instance has no snapshot webcam or ffmpeg, so the timelapse
        // endpoints are answered with the configuration the UI just saved and
        // the settings claim both prerequisites are configured
        await page.route("**/api/settings", async (route) => {
            const response = await route.fetch();
            const settings = await response.json();
            settings.webcam.ffmpegPathConfigured = true;
            if (settings.webcam.webcams && settings.webcam.webcams.length) {
                settings.webcam.webcams[0].canSnapshot = true;
                settings.webcam.webcams[0].snapshotDisplay =
                    "http://127.0.0.1:5123/snapshot";
            }
            await route.fulfill({response, json: settings});
        });
        await page.route("**/api/timelapse*", async (route) => {
            const request = route.request();
            if (request.method() === "POST") {
                const payload = request.postDataJSON();
                saved.push(payload);
                delete config.interval;
                delete config.retractionZHop;
                delete config.minDelay;
                Object.assign(config, payload);
            }
            await route.fulfill({json: timelapseData()});
        });
        saved.length = 0;
        Object.assign(config, {
            type: "off",
            fps: 25,
            postRoll: 0,
            renderAfterPrint: "always"
        });
        delete config.interval;

        await loginApi.loginDefault();
        await ui.gotoLoggedInCore();

        await page.locator("#timelapse_link a").click();
        await expect(page.locator("#webcam_timelapse_mode")).toBeVisible();
        await expect(page.locator("#webcam_timelapse_mode")).toHaveValue("off");

        await page.locator("#webcam_timelapse_mode").selectOption("timed");
        await page.locator("#webcam_timelapse_interval").fill("5");
        const save = page
            .locator("#timelapse")
            .getByRole("button", {name: "Save changes"});
        await expect(save).toBeEnabled();
        await save.click();

        await expect.poll(() => saved.length, {timeout: 10_000}).toBeGreaterThan(0);
        expect(saved[0].type).toBe("timed");
        expect(String(saved[0].interval)).toBe("5");
        await expect(page.locator("#webcam_timelapse_mode")).toHaveValue("timed");
        await expect(save).toBeDisabled();

        await page.locator("#webcam_timelapse_mode").selectOption("off");
        await expect(save).toBeEnabled();
        await save.click();

        await expect.poll(() => saved.length, {timeout: 10_000}).toBeGreaterThan(1);
        expect(saved[1].type).toBe("off");
        await expect(page.locator("#webcam_timelapse_mode")).toHaveValue("off");
        await expect(save).toBeDisabled();

        expect(errors).toStrictEqual([]);
    });
});
