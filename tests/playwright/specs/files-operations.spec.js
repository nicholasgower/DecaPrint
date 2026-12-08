const {test, expect} = require("../fixtures");

let pageErrors = [];

test.describe("File operations", {tag: "@isolated"}, () => {
    test.beforeEach(async ({ui, page, connectionApi, loginApi}) => {
        await loginApi.loginDefault();
        await connectionApi.ensureConnected("serial", {port: "VIRTUAL"});
        await ui.gotoLoggedInCore();
        await expect(page.getByTestId("state-string")).toHaveText("Operational", {
            timeout: 15_000
        });

        pageErrors = [];
        page.on("pageerror", (error) => {
            pageErrors.push(`[${error.name}] ${error.message}`);
        });
        page.on("console", (msg) => {
            if (msg.type() === "error") {
                pageErrors.push(`[${msg.type()}] ${msg.text()}`);
            }
        });
    });

    test.afterEach(async () => {
        await expect(pageErrors).toStrictEqual([]);
    });

    test("create, rename and delete a folder", async ({page}) => {
        const filesList = page.getByTestId("files-list");
        const original = `e2e-folder-${Date.now()}`;
        const renamed = `${original}-renamed`;

        await page.locator(".addfolder-button").click();
        const addDialog = page.locator("#add_folder_dialog");
        await expect(addDialog).toBeVisible();
        await addDialog.locator("input").fill(original);
        await addDialog.locator(".btn-primary").click();
        await expect(addDialog).toBeHidden();

        const folderEntry = filesList.locator(".entry.folder", {hasText: original});
        await expect(folderEntry).toBeVisible();

        await folderEntry.locator(".btn-files-move").click();
        const moveDialog = page.locator("#move_file_or_folder_dialog");
        await expect(moveDialog).toBeVisible();
        await moveDialog.locator("input.input-block-level").fill(renamed);

        const moveButton = moveDialog.locator(".btn-primary");
        await expect(moveButton).toHaveText("Rename");
        await expect(moveButton).toBeEnabled();
        await moveButton.click();
        await expect(moveDialog).toBeHidden();

        const renamedEntry = filesList.locator(".entry.folder", {hasText: renamed});
        await expect(renamedEntry).toBeVisible();

        await renamedEntry.locator(".btn-files-delete").click();
        const confirmation = page.locator(".modal.in .btn-danger");
        await expect(confirmation).toBeVisible();
        await confirmation.click();
        await expect(filesList.locator(".entry.folder", {hasText: renamed})).toBeHidden();
    });
});
