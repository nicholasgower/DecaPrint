const {test, expect} = require("../fixtures");

let pageErrors = [];

test.describe("Temperature", {tag: "@isolated"}, () => {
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

    test("set the tool target temperature", async ({page}) => {
        await page.locator("#temp_link a").click();

        const toolRow = page
            .locator("#temperature-table tr")
            .filter({has: page.locator("input[type=number]")})
            .first();
        const input = toolRow.locator("input[type=number]");
        await expect(input).toBeVisible();

        await input.fill("210");
        await toolRow.locator('button[type="submit"]').click();

        await expect
            .poll(
                async () => {
                    const response = await page.request.get("/api/printer");
                    const data = await response.json();
                    return data.temperature.tool0.target;
                },
                {timeout: 15_000}
            )
            .toBe(210);

        await expect(input).toHaveValue("");
        await expect(input).toHaveAttribute("placeholder", "210");
    });
});
