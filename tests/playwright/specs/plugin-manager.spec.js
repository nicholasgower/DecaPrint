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

async function readRepositoryRestricted(request, headers) {
    const response = await request.get("/api/settings", {headers: headers});
    expect(response.ok()).toBeTruthy();
    const settings = await response.json();
    return settings.plugins.pluginmanager.repository_restricted;
}

async function writeRepositoryRestricted(request, headers, value) {
    const response = await request.post("/api/settings", {
        headers: headers,
        data: {plugins: {pluginmanager: {repository_restricted: value}}}
    });
    expect(response.ok()).toBeTruthy();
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
});
