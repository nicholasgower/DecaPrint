// @ts-check
const AxeBuilder = require("@axe-core/playwright").default;
const {test, expect} = require("../fixtures");

const TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"];

const suspects = [
    {id: "plugin_a", name: "Plugin A", version: "1.0.0"},
    {id: "plugin_b", name: "Plugin B", version: "2.0.0"}
];

function idleStatus(overrides) {
    return {
        schema_version: 1,
        active: false,
        session: null,
        current_round: null,
        validity: null,
        tainted: false,
        taint_reason: null,
        taint_details: null,
        safe_mode_evidence: null,
        safe_mode_active: false,
        candidates: suspects,
        candidate_count: suspects.length,
        printing: false,
        paused: false,
        print_active: false,
        restart_command_configured: false,
        last_report: null,
        ...(overrides || {})
    };
}

function activeStatus({boot, validity, tainted, taintDetails, sessionOverrides} = {}) {
    const round = {
        id: 1,
        kind: "split",
        candidates: ["plugin_a", "plugin_b"],
        disabled: ["plugin_a"],
        enabled: ["plugin_b"],
        result: null,
        recorded_at: null,
        boot: boot || {
            round_id: 1,
            started_at: "2026-01-01T00:00:00+00:00",
            completed: true,
            safe_mode: false,
            safe_mode_reason: null
        }
    };
    return {
        ...idleStatus(),
        active: true,
        session: {
            session_id: "test-session",
            status: "active",
            created_at: "2026-01-01T00:00:00+00:00",
            original_disabled: [],
            suspects,
            remaining: ["plugin_a", "plugin_b"],
            rounds: [round],
            current_round_index: 0,
            tainted: !!tainted,
            taint_reason: tainted ? "outside_changes" : null,
            taint_details: taintDetails || null,
            ...(sessionOverrides || {})
        },
        current_round: round,
        validity: validity || {valid: true, reasons: [], invalid_reason: null},
        tainted: !!tainted,
        taint_reason: tainted ? "outside_changes" : null,
        taint_details: taintDetails || null,
        candidate_count: 0,
        candidates: []
    };
}

async function openPluginBisectSettings(page, ui) {
    await ui.gotoLoggedInCore();
    await page.getByTestId("settings-open").click();
    await expect(page.getByTestId("settings-dialog")).toBeVisible();

    const link = page.locator("#settings_plugin_pluginbisect_link a");
    if (!(await link.isVisible())) {
        // UI Customizer and other full settings menus hide links behind dropdowns.
        const toggle = page
            .locator("#settings_plugin_pluginbisect_link")
            .locator('xpath=ancestor::li[contains(@class,"dropdown")][1]/a[1]');
        if (await toggle.count()) {
            await toggle.click();
        }
    }
    await link.click();
    await expect(page.locator("#settings_plugin_pluginbisect")).toBeVisible();
}

async function seriousViolations(page, selector) {
    let builder = new AxeBuilder({page}).withTags(TAGS);
    if (selector) {
        builder = builder.include(selector);
    }
    const results = await builder.analyze();
    return [
        ...new Set(
            results.violations
                .filter((violation) => ["serious", "critical"].includes(violation.impact))
                .map((violation) => violation.id)
        )
    ].sort();
}

async function abortIfActive(request, baseURL) {
    const response = await request.get(baseURL + "/plugin/pluginbisect/session");
    if (!response.ok()) return;
    const status = await response.json();
    if (status.active) {
        await request.post(baseURL + "/plugin/pluginbisect/session/abort");
    }
}

test.describe("Plugin bisect", () => {
    test("settings tab starts a session and aborts it into a verdict", async ({
        page,
        ui,
        loginApi,
        context,
        baseURL
    }) => {
        await loginApi.loginDefault();
        await abortIfActive(context.request, baseURL);
        try {
            await openPluginBisectSettings(page, ui);
            await expect(page.getByTestId("pluginbisect-idle")).toBeVisible();
            await expect(page.getByTestId("pluginbisect-start")).toBeEnabled();

            expect(
                await seriousViolations(page, "#settings_plugin_pluginbisect")
            ).toEqual([]);

            await page.getByTestId("pluginbisect-start").click();
            await expect(page.getByTestId("pluginbisect-active")).toBeVisible();
            await expect(page.locator("#settings_plugin_pluginbisect")).toContainText(
                "Round 1"
            );
            await expect(page.getByTestId("pluginbisect-disabled-list")).toBeVisible();
            await expect(page.getByTestId("pluginbisect-enabled-list")).toBeVisible();
            // The round was created while the server is already running, so it needs
            // a restart before a result can be recorded.
            await expect(page.getByTestId("pluginbisect-result-good")).toBeDisabled();
            await expect(page.getByTestId("pluginbisect-result-bad")).toBeDisabled();
            await expect(page.getByTestId("pluginbisect-invalid-alert")).toBeVisible();

            expect(
                await seriousViolations(page, "#settings_plugin_pluginbisect")
            ).toEqual([]);

            await page.getByTestId("pluginbisect-abort").click();
            const confirmation = page.locator(".modal.in").filter({
                hasText: "Abort the plugin bisect session?"
            });
            await expect(confirmation).toBeVisible();
            await confirmation.getByRole("link", {name: "Proceed"}).click();

            await expect(page.getByTestId("pluginbisect-verdict")).toBeVisible();
            await expect(page.getByTestId("pluginbisect-verdict")).toContainText(
                "Session aborted"
            );
            await expect(
                page.getByTestId("pluginbisect-report-download")
            ).toHaveAttribute("href", "/plugin/pluginbisect/report/download");

            const download = await context.request.get(
                baseURL + "/plugin/pluginbisect/report/download"
            );
            expect(download.ok()).toBeTruthy();
            expect(download.headers()["content-disposition"]).toContain("attachment;");
            const report = await download.json();
            expect(report.outcome).toBe("aborted");

            expect(
                await seriousViolations(page, "#settings_plugin_pluginbisect")
            ).toEqual([]);
        } finally {
            await abortIfActive(context.request, baseURL);
        }
    });

    test("results drive a culprit verdict and the report summary", async ({
        page,
        ui,
        loginApi
    }) => {
        let settled = false;
        const posted = [];

        await page.route("**/plugin/pluginbisect/session", async (route) => {
            if (route.request().method() === "POST") {
                await route.fulfill({json: activeStatus()});
            } else {
                await route.fulfill({
                    json: settled
                        ? idleStatus({
                              last_report: {
                                  outcome: "culprit",
                                  culprit: suspects[0],
                                  finished_at: "2026-01-01T00:05:00+00:00",
                                  rounds_count: 1,
                                  suspects_count: 2,
                                  restored: true,
                                  filename: "report-20260101-000500.json"
                              }
                          })
                        : activeStatus()
                });
            }
        });
        await page.route("**/plugin/pluginbisect/session/result", async (route) => {
            posted.push(route.request().postDataJSON());
            settled = true;
            await route.fulfill({
                json: {
                    finished: true,
                    outcome: "culprit",
                    culprit: suspects[0],
                    restored: true,
                    report_filename: "report-20260101-000500.json",
                    status: idleStatus({
                        last_report: {
                            outcome: "culprit",
                            culprit: suspects[0],
                            finished_at: "2026-01-01T00:05:00+00:00",
                            rounds_count: 1,
                            suspects_count: 2,
                            restored: true,
                            filename: "report-20260101-000500.json"
                        }
                    })
                }
            });
        });

        await loginApi.loginDefault();
        await openPluginBisectSettings(page, ui);
        await expect(page.getByTestId("pluginbisect-active")).toBeVisible();
        await expect(page.getByTestId("pluginbisect-result-good")).toBeEnabled();
        await expect(page.getByTestId("pluginbisect-result-bad")).toBeEnabled();

        expect(await seriousViolations(page, "#settings_plugin_pluginbisect")).toEqual(
            []
        );

        await page.getByTestId("pluginbisect-result-good").click();
        await expect(page.getByTestId("pluginbisect-verdict")).toBeVisible();
        await expect(page.getByTestId("pluginbisect-verdict")).toContainText(
            "Culprit found"
        );
        await expect(page.getByTestId("pluginbisect-verdict")).toContainText("plugin_a");
        expect(posted).toEqual([{result: "good"}]);

        await page.getByTestId("pluginbisect-dismiss-verdict").click();
        await expect(page.getByTestId("pluginbisect-idle")).toBeVisible();
        await expect(page.getByTestId("pluginbisect-last-report")).toContainText(
            "culprit"
        );
        await expect(
            page.getByTestId("pluginbisect-last-report-download")
        ).toHaveAttribute("href", "/plugin/pluginbisect/report/download");
    });

    test("safe mode boot disables result recording with an alert", async ({
        page,
        ui,
        loginApi
    }) => {
        await page.route("**/plugin/pluginbisect/session", (route) =>
            route.fulfill({
                json: activeStatus({
                    boot: {
                        round_id: 1,
                        started_at: "2026-01-01T00:00:00+00:00",
                        completed: true,
                        safe_mode: true,
                        safe_mode_reason: "incomplete_startup"
                    },
                    validity: {
                        valid: false,
                        reasons: ["safe_mode"],
                        invalid_reason: "safe_mode"
                    }
                })
            })
        );

        await loginApi.loginDefault();
        await openPluginBisectSettings(page, ui);
        await expect(page.getByTestId("pluginbisect-safemode-alert")).toBeVisible();
        await expect(page.getByTestId("pluginbisect-safemode-alert")).toContainText(
            "previous startup did not complete"
        );
        await expect(page.getByTestId("pluginbisect-result-good")).toBeDisabled();
        await expect(page.getByTestId("pluginbisect-result-bad")).toBeDisabled();
        expect(await seriousViolations(page, "#settings_plugin_pluginbisect")).toEqual(
            []
        );
    });

    test("tainted sessions show the drift alert and block results", async ({
        page,
        ui,
        loginApi
    }) => {
        await page.route("**/plugin/pluginbisect/session", (route) =>
            route.fulfill({
                json: activeStatus({
                    tainted: true,
                    taintDetails: {
                        config_disabled_changed: true,
                        inventory_changed: true,
                        inventory_added: ["new_plugin"],
                        inventory_removed: [],
                        inventory_versions_changed: []
                    },
                    validity: {
                        valid: false,
                        reasons: ["tainted"],
                        invalid_reason: "tainted"
                    }
                })
            })
        );

        await loginApi.loginDefault();
        await openPluginBisectSettings(page, ui);
        await expect(page.getByTestId("pluginbisect-tainted-alert")).toBeVisible();
        await expect(page.getByTestId("pluginbisect-tainted-alert")).toContainText(
            "new_plugin"
        );
        await expect(page.getByTestId("pluginbisect-result-good")).toBeDisabled();
        await expect(page.getByTestId("pluginbisect-abort")).toBeEnabled();
        expect(await seriousViolations(page, "#settings_plugin_pluginbisect")).toEqual(
            []
        );
    });
});

test.describe("Plugin bisect API permissions", () => {
    test("anonymous and non-admin callers are refused", async ({
        browser,
        baseURL,
        loginApi,
        credentials
    }) => {
        const anonymous = await browser.newContext();
        try {
            const response = await anonymous.request.get(
                baseURL + "/plugin/pluginbisect/session"
            );
            expect([401, 403]).toContain(response.status());
        } finally {
            await anonymous.close();
        }

        const readOnly = await browser.newContext();
        const username = `e2e-bisect-${Date.now()}`;
        const password = "e2e-bisect-password";
        try {
            await loginApi.loginDefault();
            const created = await readOnly.request.post(baseURL + "/api/login", {
                data: {user: credentials.username, pass: credentials.password}
            });
            expect(created.ok()).toBeTruthy();
            const userResponse = await readOnly.request.post(
                baseURL + "/api/access/users",
                {
                    headers: {"X-OctoPrint-Api-Version": "2.0.0"},
                    data: {
                        name: username,
                        password,
                        active: true,
                        groups: ["readonly"],
                        permissions: []
                    }
                }
            );
            expect(userResponse.ok()).toBeTruthy();

            await readOnly.request.post(baseURL + "/api/logout");
            const login = await readOnly.request.post(baseURL + "/api/login", {
                data: {user: username, pass: password}
            });
            expect(login.ok()).toBeTruthy();
            const refused = await readOnly.request.get(
                baseURL + "/plugin/pluginbisect/session"
            );
            expect([401, 403]).toContain(refused.status());
            const refusedPost = await readOnly.request.post(
                baseURL + "/plugin/pluginbisect/session"
            );
            expect([401, 403]).toContain(refusedPost.status());
        } finally {
            const relog = await readOnly.request
                .post(baseURL + "/api/login", {
                    data: {user: credentials.username, pass: credentials.password}
                })
                .catch(() => null);
            if (relog && relog.ok()) {
                await readOnly.request
                    .delete(
                        baseURL + "/api/access/users/" + encodeURIComponent(username),
                        {headers: {"X-OctoPrint-Api-Version": "2.0.0"}}
                    )
                    .catch(() => {});
            }
            await readOnly.close();
        }
    });
});
