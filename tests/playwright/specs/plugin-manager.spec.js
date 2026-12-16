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
const wheelName = "Test_Plugin-1.0.0-py3-none-any.whl";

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
            archive: [".zip", ".tar.gz", ".tgz", ".tar", ".gz", ".whl"],
            json: [".json"],
            python: [".py"]
        },
        safe_mode: false,
        octoprint: "2.0.0",
        online: true,
        os: "linux"
    };
}

async function stubPluginManager(page) {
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
}

async function readPluginManagerSettings(request, headers) {
    const response = await request.get("/api/settings", {headers: headers});
    expect(response.ok()).toBeTruthy();
    const settings = await response.json();
    return settings.plugins.pluginmanager;
}

async function writePluginManagerSettings(request, headers, values) {
    const response = await request.post("/api/settings", {
        headers: headers,
        data: {plugins: {pluginmanager: values}}
    });
    expect(response.ok()).toBeTruthy();
}

async function readRepositoryRestricted(request, headers) {
    return (await readPluginManagerSettings(request, headers)).repository_restricted;
}

async function writeRepositoryRestricted(request, headers, value) {
    await writePluginManagerSettings(request, headers, {repository_restricted: value});
}

async function openPluginManager(page) {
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
    await expect(page.locator("#settings_plugin_pluginmanager_pluginlist")).toBeVisible();
}

async function dropWheel(page, name) {
    const prevented = await page.evaluate((name) => {
        const transfer = new DataTransfer();
        transfer.items.add(new File(["PK"], name, {type: "application/octet-stream"}));
        const event = new DragEvent("drop", {
            bubbles: true,
            cancelable: true,
            dataTransfer: transfer
        });
        document.body.dispatchEvent(event);
        return event.defaultPrevented;
    }, name);
    // the drop handler claims the event so it is not also handled as a regular
    // file upload
    expect(prevented).toBe(true);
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

        await stubPluginManager(page);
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
        await openPluginManager(page);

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

    test("a dropped wheel opens the plugin manager and asks before installing", async ({
        page,
        ui,
        request,
        credentials
    }) => {
        const headers = {"X-Api-Key": credentials.apikey};
        const original = await readRepositoryRestricted(request, headers);

        let uploads = 0;
        await stubPluginManager(page);
        await page.route("**/plugin/pluginmanager/upload_file", (route) => {
            uploads++;
            return route.fulfill({status: 500});
        });

        try {
            // a first-time visitor gets the third-party plugin warning before
            // the install dialog, which is not what this test is about
            await writeRepositoryRestricted(request, headers, false);
            await ui.gotoLoggedInCore();

            await dropWheel(page, wheelName);

            // the plugin manager tab is opened for the user
            await expect(page.getByTestId("settings-dialog")).toBeVisible();
            await expect(
                page.locator("#settings_plugin_pluginmanager_pluginlist")
            ).toBeVisible();

            // together with the install dialog, with the wheel staged for
            // uploading exactly as if it had been selected via "Browse..."
            const repository = page.locator(
                "#settings_plugin_pluginmanager_repositorydialog"
            );
            await expect(repository).toBeVisible();
            await expect(repository.locator(".add-on-limited")).toHaveText(wheelName);

            // and the user is asked whether the wheel should be installed
            const confirmation = page.locator(".modal.in").filter({
                has: page.getByRole("heading", {name: "Install plugin from wheel"})
            });
            await expect(confirmation).toBeVisible();
            await expect(confirmation).toContainText(wheelName);
            await expect(
                confirmation.getByRole("link", {name: "Install", exact: true})
            ).toBeVisible();

            // declining leaves the wheel staged but does not install anything.
            // The cancel button carries aria-hidden, so it is matched by text.
            await confirmation.getByText("Cancel", {exact: true}).click();
            await expect(confirmation).toBeHidden();
            await expect(repository).toBeVisible();
            expect(uploads).toBe(0);
        } finally {
            await writeRepositoryRestricted(request, headers, original);
        }
    });

    test("first URL install warns once, cancels safely and remembers acknowledgement", async ({
        page,
        ui,
        loginApi,
        request,
        credentials
    }) => {
        const headers = {"X-Api-Key": credentials.apikey};
        const original = await readPluginManagerSettings(request, headers);
        const originalFlags = {
            repository_restricted: original.repository_restricted,
            plugin_install_warning_acknowledged:
                original.plugin_install_warning_acknowledged
        };
        const installs = [];

        await stubPluginManager(page);
        await page.route("**/api/plugin/pluginmanager", async (route) => {
            const payload = route.request().postDataJSON();
            installs.push(payload);
            await route.fulfill({json: {queued_installs: []}});
        });

        try {
            await writePluginManagerSettings(request, headers, {
                repository_restricted: false,
                plugin_install_warning_acknowledged: false
            });
            await loginApi.loginDefault();
            await ui.gotoLoggedInCore();
            await openPluginManager(page);

            await page.getByRole("button", {name: "Get More"}).click();
            const repository = page.locator(
                "#settings_plugin_pluginmanager_repositorydialog"
            );
            await expect(repository).toBeVisible();
            const urlInput = repository.locator('input[placeholder="Enter URL..."]');
            const installButton = urlInput
                .locator("xpath=ancestor::form[1]")
                .getByRole("button", {name: "Install", exact: true});

            await urlInput.fill("https://example.com/plugin.zip");
            await installButton.click();

            const warning = page.getByTestId("plugin-install-warning");
            await expect(warning).toBeVisible();
            await expect(warning).toHaveAttribute("role", "dialog");
            await expect(warning).toHaveAttribute("aria-modal", "true");
            await expect(warning).toHaveAttribute(
                "aria-labelledby",
                "settings_plugin_pluginmanager_install_warning_title"
            );
            await expect(
                warning.getByRole("heading", {name: "Before installing a plugin"})
            ).toBeVisible();
            await expect(warning).toContainText("third-party code");
            await expect(warning).toContainText(
                "Only install plugins from sources you trust"
            );
            const cancel = warning.getByTestId("plugin-install-warning-cancel");
            const acknowledge = warning.getByTestId("plugin-install-warning-acknowledge");
            await expect(cancel).toBeFocused();

            // Tab stays inside the dialog and wraps around
            await page.keyboard.press("Tab");
            await expect(acknowledge).toBeFocused();
            await page.keyboard.press("Tab");
            await expect(warning.locator(".close")).toBeFocused();
            await page.keyboard.press("Shift+Tab");
            await expect(acknowledge).toBeFocused();
            await page.keyboard.press("Shift+Tab");
            await expect(cancel).toBeFocused();

            // cancelling with Escape leaves the plugin uninstalled
            await page.keyboard.press("Escape");
            await expect(warning).toBeHidden();
            expect(installs).toHaveLength(0);

            // the warning is not remembered until it is acknowledged
            await installButton.click();
            await expect(warning).toBeVisible();
            expect(installs).toHaveLength(0);

            await warning.getByTestId("plugin-install-warning-acknowledge").click();
            await expect(warning).toBeHidden();
            await expect.poll(() => installs.length, {timeout: 10_000}).toBe(1);
            expect(installs[0].command).toBe("install");
            expect(installs[0].url).toBe("https://example.com/plugin.zip");

            await expect
                .poll(
                    async () =>
                        (await readPluginManagerSettings(request, headers))
                            .plugin_install_warning_acknowledged
                )
                .toBe(true);

            // later installs are not interrupted
            await urlInput.fill("https://example.com/other.zip");
            await installButton.click();
            await expect.poll(() => installs.length, {timeout: 10_000}).toBe(2);
            await expect(warning).toBeHidden();

            // the acknowledgement survives a full reload
            await ui.gotoLoggedInCore();
            await openPluginManager(page);
            await page.getByRole("button", {name: "Get More"}).click();
            await expect(repository).toBeVisible();
            await urlInput.fill("https://example.com/third.zip");
            await installButton.click();
            await expect.poll(() => installs.length, {timeout: 10_000}).toBe(3);
            await expect(warning).toBeHidden();
        } finally {
            await writePluginManagerSettings(request, headers, originalFlags);
        }
    });

    test("first plugin upload warns before uploading and cancel sends nothing", async ({
        page,
        ui,
        loginApi,
        request,
        credentials
    }) => {
        const headers = {"X-Api-Key": credentials.apikey};
        const original = await readPluginManagerSettings(request, headers);
        const originalFlags = {
            repository_restricted: original.repository_restricted,
            plugin_install_warning_acknowledged:
                original.plugin_install_warning_acknowledged
        };
        let uploads = 0;

        await stubPluginManager(page);
        await page.route("**/plugin/pluginmanager/upload_file", async (route) => {
            uploads++;
            await route.fulfill({json: {in_progress: false, result: true}});
        });

        try {
            await writePluginManagerSettings(request, headers, {
                repository_restricted: false,
                plugin_install_warning_acknowledged: false
            });
            await loginApi.loginDefault();
            await ui.gotoLoggedInCore();
            await openPluginManager(page);

            await page.getByRole("button", {name: "Get More"}).click();
            const repository = page.locator(
                "#settings_plugin_pluginmanager_repositorydialog"
            );
            await expect(repository).toBeVisible();
            await page
                .locator("#settings_plugin_pluginmanager_repositorydialog_upload")
                .setInputFiles({
                    name: wheelName,
                    mimeType: "application/octet-stream",
                    buffer: Buffer.from("PK")
                });
            await expect(repository.locator(".add-on-limited")).toHaveText(wheelName);

            const uploadStart = page.locator(
                "#settings_plugin_pluginmanager_repositorydialog_upload_start"
            );
            await uploadStart.click();

            const warning = page.getByTestId("plugin-install-warning");
            await expect(warning).toBeVisible();
            expect(uploads).toBe(0);

            await warning.getByTestId("plugin-install-warning-cancel").click();
            await expect(warning).toBeHidden();
            expect(uploads).toBe(0);

            await uploadStart.click();
            await expect(warning).toBeVisible();
            await warning.getByTestId("plugin-install-warning-acknowledge").click();
            await expect(warning).toBeHidden();
            await expect.poll(() => uploads, {timeout: 10_000}).toBe(1);
            await expect
                .poll(
                    async () =>
                        (await readPluginManagerSettings(request, headers))
                            .plugin_install_warning_acknowledged
                )
                .toBe(true);
        } finally {
            await writePluginManagerSettings(request, headers, originalFlags);
        }
    });
});
