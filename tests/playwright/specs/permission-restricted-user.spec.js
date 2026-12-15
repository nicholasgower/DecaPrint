// @ts-check
const {test, expect} = require("../fixtures");

const headers = {"X-OctoPrint-Api-Version": "2.0.0"};

function uniqueName(prefix) {
    return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

test.describe("Permission restricted user", {tag: "@isolated"}, () => {
    let user;
    const password = "e2e-readonly-password";

    test.beforeEach(async ({context, baseURL, loginApi}) => {
        user = uniqueName("e2e-readonly");
        await loginApi.loginDefault();
        const response = await context.request.post(baseURL + "/api/access/users", {
            headers,
            data: {
                name: user,
                password,
                active: true,
                groups: ["readonly"],
                permissions: []
            }
        });
        expect(response.ok()).toBeTruthy();
    });

    test.afterEach(async ({context, baseURL, loginApi}) => {
        if (user) {
            await loginApi.loginDefault().catch(() => {});
            await context.request
                .delete(baseURL + "/api/access/users/" + encodeURIComponent(user), {
                    headers
                })
                .catch(() => {});
            user = undefined;
        }
    });

    test("control panels are hidden and the control API still refuses commands", async ({
        page,
        ui,
        loginApi,
        baseURL
    }) => {
        const errors = [];
        // The local UI may optimistically request admin-only plugins and the
        // browser logs those 403 responses as resource errors. Real page errors
        // are still collected, and the control API is asserted separately below.
        const expected = [
            /Permissions policy violation: unload is not allowed/,
            /Empty streamUrl\. Cannot determine stream type\./,
            /Failed to load resource: the server responded with a status of 403/
        ];
        page.on("pageerror", (error) => {
            errors.push(`[${error.name}] ${error.message}`);
        });
        page.on("console", (msg) => {
            if (
                msg.type() === "error" &&
                !expected.some((pattern) => pattern.test(msg.text()))
            ) {
                errors.push(`[${msg.type()}] ${msg.text()}`);
            }
        });

        await loginApi.logout();
        const loginResponse = await loginApi.login(user, password);
        expect(loginResponse.ok()).toBeTruthy();

        await page.goto(baseURL + "/?l10n=en");
        await ui.coreHasLoaded();
        await ui.loggedInCoreHasLoaded(user);

        const permissions = await page.evaluate(() => {
            const viewmodels = window.OctoPrint.coreui.viewmodels;
            const loginState = viewmodels.loginStateViewModel;
            const access = viewmodels.accessViewModel;
            return {
                control: loginState.hasPermission(access.permissions.CONTROL),
                admin: loginState.hasPermission(access.permissions.ADMIN)
            };
        });
        expect(permissions.control).toBe(false);
        expect(permissions.admin).toBe(false);

        // The read-only user still sees the control tab because of webcam
        // access, but none of the printer control panels are shown.
        const controlTab = page.locator("#control_link a");
        await expect(controlTab).toBeVisible();
        await controlTab.click();
        await expect(page.locator("#control")).toBeVisible();

        for (const selector of [
            "#control-jog-xy",
            "#control-jog-z",
            "#control-jog-extrusion",
            "#control-jog-general",
            "#control-jog-custom"
        ]) {
            await expect(page.locator(selector)).toBeHidden();
        }
        await expect(page.getByRole("button", {name: "Motors off"})).toBeHidden();

        const customControls = await page.request.get(
            baseURL + "/api/printer/command/custom",
            {headers}
        );
        expect(customControls.status()).toBe(403);

        const command = await page.request.post(baseURL + "/api/printer/command", {
            headers,
            data: {command: "M105"}
        });
        expect(command.status()).toBe(403);

        const printhead = await page.request.post(baseURL + "/api/printer/printhead", {
            headers,
            data: {command: "home", axes: ["x", "y"]}
        });
        expect(printhead.status()).toBe(403);

        await expect(errors).toStrictEqual([]);
    });
});
