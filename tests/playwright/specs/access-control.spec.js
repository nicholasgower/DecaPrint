// @ts-check
const {test, expect} = require("../fixtures");

function uniqueName(prefix) {
    return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

async function openSettingsTab(page, div) {
    const link = page.locator(`#${div}_link a`);
    if (!(await link.isVisible())) {
        // third-party settings menu plugins move the list behind dropdowns
        const toggle = page
            .locator(`#${div}_link`)
            .locator('xpath=ancestor::li[contains(@class,"dropdown")][1]/a[1]');
        if (await toggle.count()) {
            await toggle.click();
        }
    }
    await link.click();
}

async function openAccessControl(page) {
    await page.getByTestId("settings-open").click();
    await expect(page.getByTestId("settings-dialog")).toBeVisible();
    await openSettingsTab(page, "settings_users");
    await expect(page.locator("#settings_accesscontrol_users")).toBeVisible();
}

async function grantPermission(page, dialog, tabSelector, name) {
    await dialog.locator(`${tabSelector}_link a`).click();
    const row = dialog
        .locator(`${tabSelector} .settings_accesscontrol_permissions_list tbody tr`)
        .filter({has: page.locator("span.name", {hasText: name})})
        .first();
    await expect(row).toBeVisible();
    await row.locator('input[type="checkbox"]').check();
    await expect(row.locator('input[type="checkbox"]')).toBeChecked();
    return row;
}

test.describe("Access control settings", {tag: "@isolated"}, () => {
    let user;
    let group;

    test.beforeEach(async ({ui}) => {
        user = undefined;
        group = undefined;
        await ui.gotoLoggedInCore();
    });

    test.afterEach(async ({context, baseURL}) => {
        if (user) {
            await context.request
                .delete(baseURL + "/api/access/users/" + encodeURIComponent(user))
                .catch(() => {});
        }
        if (group) {
            const key = group
                .toLowerCase()
                .replace(/[^a-z0-9_ ]/g, "")
                .replace(/ /g, "_");
            await context.request
                .delete(baseURL + "/api/access/groups/" + encodeURIComponent(key))
                .catch(() => {});
        }
    });

    test("create a user, grant and remove a permission, then delete it", async ({
        page
    }) => {
        user = uniqueName("e2e-user");
        await openAccessControl(page);

        await page
            .locator("#settings_accesscontrol_users")
            .getByRole("button", {name: /Add user/})
            .click();
        const dialog = page.locator("#settings-usersEditorDialog");
        await expect(dialog).toBeVisible();

        await dialog.locator("#settings-usersDialogAddUsername").fill(user);
        await dialog
            .locator("#settings-usersDialogAddUserPassword1")
            .fill("e2e-password");
        await dialog.locator("#settings-usersDialogAddUserPassword1").blur();
        await dialog
            .locator("#settings-usersDialogAddUserPassword2")
            .fill("e2e-password");
        await dialog.locator("#settings-usersDialogAddUserPassword2").blur();
        await expect(dialog.locator(".modal-footer .btn-primary")).toBeEnabled();

        await grantPermission(
            page,
            dialog,
            "#settings_accesscontrol_users_add_permissions",
            "Connection"
        );
        await dialog.locator(".modal-footer .btn-primary").click();
        await expect(dialog).toBeHidden();

        const userRow = page.locator("#system_users tbody tr").filter({hasText: user});
        await expect(userRow).toBeVisible();
        const userPermissions = userRow.locator(".settings_users_details_value").nth(1);
        await expect(userPermissions).toContainText("Connection");

        await userRow.locator("a.fa-pencil-alt").click();
        await expect(dialog).toBeVisible();
        await dialog
            .locator("#settings_accesscontrol_users_add_permissions_link a")
            .click();
        const permissionRow = dialog
            .locator(
                "#settings_accesscontrol_users_add_permissions .settings_accesscontrol_permissions_list tbody tr"
            )
            .filter({has: page.locator("span.name", {hasText: "Connection"})})
            .first();
        const permissionCheckbox = permissionRow.locator('input[type="checkbox"]');
        await expect(permissionCheckbox).toBeChecked();
        await permissionCheckbox.uncheck();
        await dialog.locator(".modal-footer .btn-primary").click();
        await expect(dialog).toBeHidden();

        const editedRow = page.locator("#system_users tbody tr").filter({hasText: user});
        await expect(
            editedRow.locator(".settings_users_details_value").nth(1)
        ).not.toContainText("Connection");

        await editedRow.locator("a.fa-trash-alt").click();
        const confirmation = page
            .locator(".modal.in")
            .filter({hasText: /You are about to delete/})
            .locator(".btn-danger");
        await expect(confirmation).toBeVisible();
        await confirmation.click();
        await expect(
            page.locator("#system_users tbody tr").filter({hasText: user})
        ).toBeHidden();
        user = undefined;
    });

    test("create a group, grant and remove a permission, then delete it", async ({
        page
    }) => {
        group = uniqueName("E2E Group");
        await openAccessControl(page);
        await page.locator("#settings_accesscontrol_groups_link a").click();
        await expect(page.locator("#settings_accesscontrol_groups")).toBeVisible();

        await page
            .locator("#settings_accesscontrol_groups")
            .getByRole("button", {name: /Add group/})
            .click();
        const dialog = page.locator("#settings-groupsEditorDialog");
        await expect(dialog).toBeVisible();

        await dialog.locator("#settings-groupsDialogAddGroupName").fill(group);
        await expect(dialog.locator(".modal-footer .btn-primary")).toBeEnabled();
        await grantPermission(
            page,
            dialog,
            "#settings_accesscontrol_groups_add_permissions",
            "Connection"
        );
        await dialog.locator(".modal-footer .btn-primary").click();
        await expect(dialog).toBeHidden();

        const groupRow = page.locator("#system_groups tbody tr").filter({hasText: group});
        await expect(groupRow).toBeVisible();
        const groupPermissions = groupRow
            .locator(".settings_groups_details_value")
            .first();
        await expect(groupPermissions).toContainText("Connection");

        await groupRow.locator("a.fa-pencil-alt").click();
        await expect(dialog).toBeVisible();
        await dialog
            .locator("#settings_accesscontrol_groups_add_permissions_link a")
            .click();
        const permissionRow = dialog
            .locator(
                "#settings_accesscontrol_groups_add_permissions .settings_accesscontrol_permissions_list tbody tr"
            )
            .filter({has: page.locator("span.name", {hasText: "Connection"})})
            .first();
        const permissionCheckbox = permissionRow.locator('input[type="checkbox"]');
        await expect(permissionCheckbox).toBeChecked();
        await permissionCheckbox.uncheck();
        await dialog.locator(".modal-footer .btn-primary").click();
        await expect(dialog).toBeHidden();

        const editedRow = page
            .locator("#system_groups tbody tr")
            .filter({hasText: group});
        await expect(
            editedRow.locator(".settings_groups_details_value").first()
        ).not.toContainText("Connection");

        await editedRow.locator("a.fa-trash-alt").click();
        const confirmation = page
            .locator(".modal.in")
            .filter({hasText: /You are about to delete/})
            .locator(".btn-danger");
        await expect(confirmation).toBeVisible();
        await confirmation.click();
        await expect(
            page.locator("#system_groups tbody tr").filter({hasText: group})
        ).toBeHidden();
        group = undefined;
    });
});
