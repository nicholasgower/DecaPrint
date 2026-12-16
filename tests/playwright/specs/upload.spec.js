const {test, expect} = require("../fixtures");

const gcodeName = "e2e-测试.gcode"; // non ascii name to protect against regressions like #5206
const gcodeContent =
    "M117 I'm just a test upload during E2E\nG28 X0 Y0\nM117 That is all folks!";

test("Successful upload", async ({page, ui, filesApi}) => {
    await ui.gotoLoggedInCore();
    await filesApi.ensureFileUnknown("local", gcodeName);

    await page.getByTestId("storage-selector-local").click();
    await expect(page.getByTestId("storage-selector-local")).toHaveClass(/active/);

    await page.getByTestId("upload").setInputFiles({
        name: gcodeName,
        mimeType: "text/plain",
        buffer: Buffer.from(gcodeContent)
    });

    await expect(page.getByTestId("files-list")).toContainText(gcodeName);
});

test("Oversized upload shows size limit guidance and hides sensitive details", async ({
    page,
    ui
}) => {
    await ui.gotoLoggedInCore();
    await page.getByTestId("storage-selector-local").click();
    await expect(page.getByTestId("storage-selector-local")).toHaveClass(/active/);

    await page.route("**/api/files/local", (route) => {
        if (route.request().method() !== "POST") {
            return route.continue();
        }
        return route.fulfill({
            status: 413,
            contentType: "application/json",
            body: JSON.stringify({
                error:
                    "upload larger than the configured maximum size at " +
                    "/home/octoprint/uploads/secret.gcode (token=supersecret)"
            })
        });
    });

    await page.getByTestId("upload").setInputFiles({
        name: "too-big.gcode",
        mimeType: "text/plain",
        buffer: Buffer.from(gcodeContent)
    });

    const notification = page.locator(".ui-pnotify", {hasText: "Upload failed"}).last();
    await expect(notification).toBeVisible();
    await expect(notification).toContainText("server.uploads.maxSize");
    await expect(notification).toContainText("client_max_body_size");
    await notification.locator(".pnotify_more a").click();
    await expect(notification).toContainText(
        "upload larger than the configured maximum size"
    );
    await expect(notification).not.toContainText("/home/octoprint");
    await expect(notification).not.toContainText("supersecret");
});
