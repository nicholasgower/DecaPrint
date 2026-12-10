// @ts-check
const {test, expect} = require("../fixtures");

const gcodeName = "print-flow-test.gcode";
const gcodeContent = [
    "G28 X0 Y0",
    ...Array.from({length: 40}, (_, index) => `M117 print flow line ${index}`),
    "G1 X10 Y10",
    "M117 print flow done",
    "M84 X0 Y0"
].join("\n");

const headers = {"X-OctoPrint-Api-Version": "2.0.0"};

async function sendCommand(context, baseURL, command) {
    const response = await context.request.post(baseURL + "/api/printer/command", {
        data: {command: `!!DEBUG:${command}`},
        headers
    });
    // a debug command can be rejected while the printer is switching states,
    // that must not fail the cleanup
    return response.ok();
}

async function printCommand(context, baseURL, command) {
    return await context.request.post(baseURL + "/api/job", {
        data: {command},
        headers
    });
}

test.describe("Print job lifecycle", {tag: "@isolated"}, () => {
    test.beforeEach(
        async ({page, ui, loginApi, connectionApi, context, baseURL, filesApi}) => {
            await loginApi.loginDefault();
            await connectionApi.ensureConnected("serial", {port: "VIRTUAL"});
            await filesApi.ensureFileUnknown("local", gcodeName);

            await ui.gotoLoggedInCore();
            await expect(page.getByTestId("state-string")).toHaveText("Operational", {
                timeout: 15_000
            });
            await sendCommand(context, baseURL, "sleep_after M117 0");

            // upload through the UI so the files list, not just the API, is covered
            await page.getByTestId("upload").setInputFiles({
                name: gcodeName,
                mimeType: "text/plain",
                buffer: Buffer.from(gcodeContent)
            });
            await expect(page.getByTestId("files-list")).toContainText(gcodeName);
        }
    );

    test.afterEach(async ({context, baseURL}) => {
        await sendCommand(context, baseURL, "sleep_after M117 0");
        await printCommand(context, baseURL, "cancel");
        await context.request.delete(baseURL + `/api/files/local/${gcodeName}`, {
            headers
        });
    });

    test("start, pause, resume and cancel", async ({
        page,
        context,
        baseURL,
        filesApi
    }) => {
        // slow down the print so the test has time to pause it
        await sendCommand(context, baseURL, "sleep_after M117 1");

        // select the file through the UI
        await page.getByTestId("storage-selector-local").click();
        await expect(page.getByTestId("storage-selector-local")).toHaveClass(/active/);

        const fileId = filesApi.getEntryId("local", gcodeName);
        const fileEntry = page.locator(`#gcode_file_${fileId}`);
        await fileEntry.locator(".btn-files-select").click();
        await expect(page.getByTestId("selected-file-string")).toHaveText(gcodeName);

        // start
        await page.locator("#job_print").click();
        await expect(page.getByTestId("state-string")).toHaveText(/Printing|Starting/, {
            timeout: 20_000
        });

        // pause, then acknowledge the pause action like a printer would
        await page.locator("#job_pause").click();
        await expect(page.getByTestId("state-string")).toHaveText(/Pausing|Paused/, {
            timeout: 15_000
        });
        await sendCommand(context, baseURL, "action_pause");
        await expect(page.getByTestId("state-string")).toHaveText("Paused", {
            timeout: 20_000
        });

        // resume
        await page.locator("#job_pause").click();
        await sendCommand(context, baseURL, "action_resume");
        await expect(page.getByTestId("state-string")).toHaveText("Printing", {
            timeout: 20_000
        });

        // cancel, confirming the dialog the default settings show
        await page.locator("#job_cancel").click();
        const confirmCancel = page.getByRole("link", {
            name: "Yes, cancel the print"
        });
        if (await confirmCancel.isVisible().catch(() => false)) {
            await confirmCancel.click();
        }
        await expect(page.getByTestId("state-string")).toHaveText(
            /Cancelling|Operational/,
            {timeout: 20_000}
        );
        await expect(page.getByTestId("state-string")).toHaveText("Operational", {
            timeout: 30_000
        });
    });
});
