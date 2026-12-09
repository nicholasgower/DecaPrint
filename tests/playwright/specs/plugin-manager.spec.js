// @ts-check
const {test, expect} = require("../fixtures");

const plugin = {
    key: "testplugin",
    name: "Test Plugin",
    version: "1.0.0",
    enabled: true,
    bundled: false,
    managable: true,
    origin: "entry_point",
    description: "A plugin served by the test route",
    author: "Test Author",
    url: "https://example.com/testplugin",
    license: "MIT",
    python: ">=3.7,<4",
    attributes: [],
    blocklisted: false,
    incompatible: false,
    safe_mode_victim: false,
    forced_disabled: false,
    disabling_discouraged: false,
    notifications: null,
    privacypolicy: null,
    pending_disable: false,
    pending_enable: false,
    pending_install: false,
    pending_uninstall: false
};

const commands = [];

function pluginsResponse() {
    return {
        plugins: [plugin],
        pip: {
            available: true,
            version: "23.0",
            install_dir: "/tmp",
            use_user: false,
            virtual_env: false,
            additional_args: null
        },
        supported_extensions: {
            archive: [".zip"],
            json: [".json"],
            python: [".py"]
        },
        safe_mode: false,
        octoprint: "2.0.0",
        online: true,
        os: "linux"
    };
}

test.describe("Plugin manager", {tag: "@isolated"}, () => {
    test("a stubbed plugin can be disabled and enabled", async ({page, ui, loginApi}) => {
        const errors = [];
        // the test instance has no webcam; the classic webcam viewmodel reports
        // the empty stream URL and Chrome reports its unload policy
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

        plugin.enabled = true;
        commands.length = 0;

        await page.route("**/plugin/pluginmanager/plugins*", (route) =>
            route.fulfill({json: pluginsResponse()})
        );
        await page.route("**/plugin/pluginmanager/repository*", (route) =>
            route.fulfill({
                json: {repository: {available: false, plugins: []}, online: true}
            })
        );
        await page.route("**/plugin/pluginmanager/orphans*", (route) =>
            route.fulfill({json: {orphans: []}})
        );
        await page.route("**/api/plugin/pluginmanager", async (route) => {
            const payload = route.request().postDataJSON();
            commands.push(payload);
            if (payload.plugin === plugin.key) {
                if (payload.command === "disable") plugin.enabled = false;
                if (payload.command === "enable") plugin.enabled = true;
            }
            await route.fulfill({json: {result: true}});
        });

        await loginApi.loginDefault();
        await ui.gotoLoggedInCore();

        await page.getByTestId("settings-open").click();
        await expect(page.getByTestId("settings-dialog")).toBeVisible();
        const pluginManagerLink = page.locator("#settings_plugin_pluginmanager_link a");
        if (!(await pluginManagerLink.isVisible())) {
            // a full settings menu hides some links behind dropdowns
            const toggle = page
                .locator("#settings_plugin_pluginmanager_link")
                .locator('xpath=ancestor::li[contains(@class,"dropdown")][1]/a[1]');
            if (await toggle.count()) {
                await toggle.click();
            }
        }
        await pluginManagerLink.click();
        await expect(
            page.locator("#settings_plugin_pluginmanager_pluginlist")
        ).toBeVisible();

        const row = page
            .locator("#settings_plugin_pluginmanager_pluginlist tbody tr")
            .filter({hasText: plugin.name});
        await expect(row).toBeVisible();
        const toggle = row
            .locator("td.settings_plugin_plugin_manager_plugins_actions a")
            .first();
        await expect(toggle).toHaveAttribute("title", "Disable Plugin");

        await toggle.click();

        await expect.poll(() => commands.length, {timeout: 10_000}).toBeGreaterThan(0);
        expect(commands[0].command).toBe("disable");
        expect(commands[0].plugin).toBe(plugin.key);
        await expect(toggle).toHaveAttribute("title", "Enable Plugin");

        await toggle.click();

        await expect.poll(() => commands.length, {timeout: 10_000}).toBeGreaterThan(1);
        expect(commands[1].command).toBe("enable");
        expect(commands[1].plugin).toBe(plugin.key);
        await expect(toggle).toHaveAttribute("title", "Disable Plugin");

        expect(errors).toStrictEqual([]);
    });
});
