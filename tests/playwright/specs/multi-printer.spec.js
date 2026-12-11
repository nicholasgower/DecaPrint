// @ts-check
const {test, expect} = require("../fixtures");

const headers = {"X-OctoPrint-Api-Version": "2.0.0"};
const gcodeName = "multiprinter-flow-test.gcode";
const gcodeContent = [
    "G28 X0 Y0",
    ...Array.from({length: 40}, (_, index) => `M117 multi ${index}`),
    "G1 X10 Y10",
    "M117 multi done"
].join("\n");

const SECOND_PRINTER_ID = "e2e-printer";
const SECOND_PRINTER_NAME = "E2E Printer";

async function apiCommand(context, baseURL, path, data) {
    const response = await context.request.post(baseURL + path, {data, headers});
    return response;
}

async function disconnectAll(context, baseURL) {
    await apiCommand(context, baseURL, "/api/connection", {
        command: "disconnect",
        printer_id: SECOND_PRINTER_ID
    }).catch(() => {});
    await apiCommand(context, baseURL, "/api/job", {
        command: "cancel",
        printer_id: SECOND_PRINTER_ID
    }).catch(() => {});
    await apiCommand(context, baseURL, "/api/job", {command: "cancel"}).catch(() => {});
    await apiCommand(context, baseURL, "/api/connection", {
        command: "disconnect"
    }).catch(() => {});
}

async function selectPrinter(page, name) {
    await page.getByTestId("printer-selector-button").filter({hasText: name}).click();
}

async function connectSelectedViaUi(page) {
    const state = page.getByTestId("state-string");
    if ((await state.innerText()).trim() === "Offline") {
        await page.getByTestId("connection-connect").click();
    }
    await expect(state).toHaveText("Operational", {timeout: 20_000});
    await expect(page.getByTestId("connection-connect")).toHaveText("Disconnect");
}

test.describe("Multi-printer support", {tag: "@isolated"}, () => {
    test.describe.configure({mode: "serial"});

    test.afterEach(async ({context, baseURL}) => {
        await disconnectAll(context, baseURL);
        await context.request
            .delete(baseURL + `/api/files/local/${gcodeName}`, {headers})
            .catch(() => {});
    });

    test("add a printer through the settings UI", async ({
        page,
        ui,
        context,
        baseURL
    }) => {
        await ui.gotoLoggedInCore();

        // idempotent on retries: the printer may already have been added
        const printersResponse = await context.request.get(baseURL + "/api/printers", {
            headers
        });
        const printers = (await printersResponse.json()).printers || [];
        if (printers.some((entry) => entry.id === SECOND_PRINTER_ID)) {
            await expect(
                page
                    .getByTestId("printer-selector-button")
                    .filter({hasText: SECOND_PRINTER_NAME})
            ).toBeVisible({timeout: 15_000});
            return;
        }

        await page.getByTestId("settings-open").click();
        await expect(page.getByTestId("settings-dialog")).toBeVisible();
        await page.locator("#settings_printerconnection_link a").click();

        await expect(page.getByTestId("add-printer-name")).toBeVisible();
        await page.getByTestId("add-printer-name").fill(SECOND_PRINTER_NAME);
        await page.getByTestId("add-printer-port").selectOption("VIRTUAL2");
        await page.getByTestId("add-printer-baudrate").selectOption("115200");
        await page.getByTestId("add-printer-button").click();

        await page.getByTestId("settings-close-button").click();

        // the selector appears with both printers once the settings save
        // has been applied and broadcast
        await expect(
            page
                .getByTestId("printer-selector-button")
                .filter({hasText: SECOND_PRINTER_NAME})
        ).toBeVisible({timeout: 15_000});
        await expect(page.getByTestId("connection-target-printer")).toBeVisible();
    });

    test("connection buttons follow the selected printer state", async ({
        page,
        ui,
        context,
        baseURL
    }) => {
        await ui.gotoLoggedInCore();

        // neither printer is connected at this point: both show Connect
        await selectPrinter(page, SECOND_PRINTER_NAME);
        await expect(page.getByTestId("connection-connect")).toHaveText("Connect");
        await expect(page.getByTestId("connection-connect")).toBeEnabled();
        await expect(page.getByTestId("connection-connector")).toBeEnabled();

        // connect only the second printer, through the API
        const connectResponse = await apiCommand(context, baseURL, "/api/connection", {
            command: "connect",
            connector: "serial",
            parameters: {port: "VIRTUAL2", baudrate: 115200},
            printer_id: SECOND_PRINTER_ID
        });
        expect(connectResponse.ok()).toBeTruthy();

        // UI follows without a reload: Disconnect shown, inputs disabled
        await expect(page.getByTestId("connection-connect")).toHaveText("Disconnect", {
            timeout: 15_000
        });
        await expect(page.getByTestId("connection-connector")).toBeDisabled();
        await expect(page.getByTestId("state-string")).toHaveText("Operational");

        // switching to the (still disconnected) default printer flips back
        await selectPrinter(page, "Default printer");
        await expect(page.getByTestId("connection-connect")).toHaveText("Connect");
        await expect(page.getByTestId("connection-connector")).toBeEnabled();
        await expect(page.getByTestId("state-string")).toHaveText("Offline");

        // and back again
        await selectPrinter(page, SECOND_PRINTER_NAME);
        await expect(page.getByTestId("connection-connect")).toHaveText("Disconnect");
    });

    test("print simultaneously on two printers", async ({
        page,
        ui,
        context,
        baseURL,
        filesApi
    }) => {
        await filesApi.ensureFileUnknown("local", gcodeName);
        await ui.gotoLoggedInCore();

        // both printers connected & operational
        await selectPrinter(page, SECOND_PRINTER_NAME);
        await connectSelectedViaUi(page);

        await selectPrinter(page, "Default printer");
        await page.getByTestId("connection-ports").selectOption("VIRTUAL");
        await connectSelectedViaUi(page);

        // slow the virtual printers down so both prints overlap in time
        for (const printerId of [undefined, SECOND_PRINTER_ID]) {
            const data = {command: "!!DEBUG:sleep_after M117 1"};
            if (printerId) {
                data.printer_id = printerId;
            }
            await apiCommand(context, baseURL, "/api/printer/command", data);
        }

        // upload the job through the UI
        await page.getByTestId("upload").setInputFiles({
            name: gcodeName,
            mimeType: "text/plain",
            buffer: Buffer.from(gcodeContent)
        });
        await expect(page.getByTestId("files-list")).toContainText(gcodeName);

        const fileId = filesApi.getEntryId("local", gcodeName);
        const loadAndPrint = async () => {
            const entry = page.locator(`#gcode_file_${fileId}`);
            await entry.locator(".btn-files-select").click();
            await page.locator("#job_print").click();
            await expect(page.getByTestId("state-string")).toHaveText(
                /Printing|Starting/,
                {timeout: 20_000}
            );
        };

        // start on the default printer
        await loadAndPrint();

        // switch to the second printer: its own (idle) state is shown
        await selectPrinter(page, SECOND_PRINTER_NAME);
        await expect(page.getByTestId("state-string")).toHaveText("Operational");

        // start the same file there as well
        await loadAndPrint();

        // both are printing at once; the selector badges show it too
        await expect(
            page
                .getByTestId("printer-selector-button")
                .filter({hasText: "Default printer"})
        ).toContainText("Printing");
        await expect(
            page
                .getByTestId("printer-selector-button")
                .filter({hasText: SECOND_PRINTER_NAME})
        ).toContainText("Printing");

        // pausing the default printer must not affect the second one
        await selectPrinter(page, "Default printer");
        await expect(page.getByTestId("state-string")).toHaveText(/Printing/);
        await page.locator("#job_pause").click();
        await expect(page.getByTestId("state-string")).toHaveText(/Pausing|Paused/, {
            timeout: 15_000
        });

        await selectPrinter(page, SECOND_PRINTER_NAME);
        await expect(page.getByTestId("state-string")).toHaveText(/Printing/);
        await expect(
            page
                .getByTestId("printer-selector-button")
                .filter({hasText: "Default printer"})
        ).toContainText("Paused");
    });
});
