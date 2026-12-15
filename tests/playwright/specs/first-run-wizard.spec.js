// @ts-check
const {test, expect} = require("../fixtures");

// The fixture server is already past first run, so the test rewrites the
// rendered setup wizard markup and client config in the document response.
// The wizard API is stubbed so finishing does not change the server state.
function injectFirstRunWizard(html) {
    let result = html;

    const configReplacements = [
        [/var CONFIG_FIRST_RUN =\s*(?:true|false);/, "var CONFIG_FIRST_RUN = true;"],
        [/var CONFIG_WIZARD =\s*(?:true|false);/, "var CONFIG_WIZARD = true;"],
        [
            /var OCTOPRINT_INITIAL_WIZARD = [^;]*;/,
            'var OCTOPRINT_INITIAL_WIZARD = "#wizard_firstrun_start";'
        ]
    ];
    for (const [pattern, replacement] of configReplacements) {
        if (!pattern.test(result)) {
            throw new Error(`Could not find ${pattern} in the page`);
        }
        result = result.replace(pattern, replacement);
    }

    if (result.includes('id="wizard_firstrun_start"')) {
        return result;
    }

    const tabsMarker = '<ul class="nav nav-list" id="wizardTabs">';
    if (!result.includes(tabsMarker)) {
        throw new Error("Could not find the wizard tab list");
    }
    result = result.replace(
        tabsMarker,
        `${tabsMarker}
<!-- ko allowBindings: false -->
<li id="wizard_firstrun_start_link" class="active"><a href="#wizard_firstrun_start" data-toggle="tab">Start</a></li>
<!-- /ko -->
<!-- ko allowBindings: false -->
<li id="wizard_firstrun_end_link"><a href="#wizard_firstrun_end" data-toggle="tab">Finish</a></li>
<!-- /ko -->`
    );

    const contentMarker =
        '<div class="tab-content span9 scrollable" id="wizard_dialog_content">';
    if (!result.includes(contentMarker)) {
        throw new Error("Could not find the wizard dialog content");
    }
    result = result.replace(
        contentMarker,
        `${contentMarker}
<!-- ko allowBindings: false -->
<div id="wizard_firstrun_start" class="tab-pane active">
    <h3>Hello!</h3>
    <p>This wizard will guide you through the final setup steps.</p>
</div>
<!-- /ko -->
<!-- ko allowBindings: false -->
<div id="wizard_firstrun_end" class="tab-pane">
    <h3>All Done!</h3>
    <label class="checkbox">
        <input type="checkbox" id="ack-dont-print-unattended" data-test-id="wizard-ack-unattended" data-bind="checked: dontPrintUnattendedAcknowledged">
        <strong>Never leave the printer unattended</strong>
    </label>
    <label class="checkbox">
        <input type="checkbox" id="ack-dont-port-forward" data-test-id="wizard-ack-port-forward" data-bind="checked: dontPortForwardAcknowledged">
        <strong>Never expose OctoPrint on the public internet</strong>
    </label>
    <label class="checkbox">
        <input type="checkbox" id="ack-funding" data-test-id="wizard-ack-funding" data-bind="checked: fundingRequestAcknowledged">
        <strong>Support OctoPrint's ongoing development</strong>
    </label>
</div>
<!-- /ko -->`
    );

    return result;
}

test("first run wizard requires acknowledging the warnings before finishing", async ({
    page,
    ui,
    loginApi,
    context,
    baseURL
}) => {
    const errors = [];
    const expected = [
        /Permissions policy violation: unload is not allowed/,
        /Empty streamUrl\. Cannot determine stream type\./,
        // Chrome's local-network-access check can reject the SockJS handshake
        // on localhost; this test covers the wizard, not that transport.
        /ERR_BLOCKED_BY_LOCAL_NETWORK_ACCESS_CHECKS/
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

    const wizardFinishes = [];
    await loginApi.loginDefault();
    const settingsResponse = await context.request.get(baseURL + "/api/settings", {
        headers: {"X-OctoPrint-Api-Version": "2.0.0"}
    });
    expect(settingsResponse.ok()).toBeTruthy();
    const settingsData = await settingsResponse.json();

    const documentPattern = new RegExp(
        "^" + baseURL.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "/\\?l10n=en$"
    );
    await page.route(documentPattern, async (route) => {
        const response = await route.fetch();
        const html = await response.text();
        await route.fulfill({
            response,
            body: injectFirstRunWizard(html)
        });
    });
    await page.route("**/api/setup/wizard*", async (route) => {
        const request = route.request();
        if (request.method() === "GET") {
            await route.fulfill({json: {}});
        } else if (request.method() === "POST") {
            wizardFinishes.push(request.postDataJSON());
            await route.fulfill({status: 204, body: ""});
        } else {
            await route.continue();
        }
    });
    await page.route("**/api/settings*", async (route) => {
        if (route.request().method() === "POST") {
            // keep the fixture server untouched when the wizard saves settings
            await route.fulfill({json: settingsData});
        } else {
            await route.continue();
        }
    });

    await page.goto(baseURL + "/?l10n=en");
    await ui.coreHasLoaded();

    const dialog = page.locator("#wizard_dialog");
    await expect(dialog).toBeVisible();
    await expect(page.locator("#wizard_firstrun_start")).toBeVisible();
    await expect(page.locator("#wizard_firstrun_start_link")).toHaveClass(/active/);

    // tab clicking is disabled by the wizard viewmodel
    await page.locator("#wizard_firstrun_end_link a").click();
    await expect(page.locator("#wizard_firstrun_start_link")).toHaveClass(/active/);

    await dialog.locator(".button-next").click();
    await expect(page.locator("#wizard_firstrun_end")).toBeVisible();
    await expect(page.locator("#wizard_firstrun_end_link")).toHaveClass(/active/);
    await expect(dialog.locator(".button-finish")).toBeVisible();
    await expect(dialog.locator(".button-next")).toBeHidden();

    // finishing fails until all three acknowledgements are checked
    await dialog.locator(".button-finish").click();
    const messageDialog = page
        .locator(".modal.in")
        .filter({hasText: "Please acknowledge the safety warnings"});
    await expect(messageDialog).toBeVisible();
    await expect(messageDialog).toContainText(
        "You haven't yet acknowledged all safety warnings"
    );
    expect(wizardFinishes).toHaveLength(0);
    await expect(dialog).toBeVisible();

    await messageDialog.locator(".modal-footer .btn").click();
    await expect(messageDialog).toBeHidden();

    await page.getByTestId("wizard-ack-unattended").check();
    await page.getByTestId("wizard-ack-port-forward").check();
    await dialog.locator(".button-finish").click();
    await expect(messageDialog).toBeVisible();
    expect(wizardFinishes).toHaveLength(0);

    await messageDialog.locator(".modal-footer .btn").click();
    await expect(messageDialog).toBeHidden();
    await page.getByTestId("wizard-ack-funding").check();

    await dialog.locator(".button-finish").click();
    await expect(dialog).toBeHidden();
    await expect.poll(() => wizardFinishes.length, {timeout: 10_000}).toBe(1);
    expect(wizardFinishes[0]).toEqual({handled: []});

    await expect(errors).toStrictEqual([]);
});
