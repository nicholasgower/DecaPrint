const {test, expect} = require("../fixtures");

// Advisory budget for a logged-in boot against the e2e fixture server, whose
// plugin set and storage are fixed. Raise a value only together with the change
// that needed it: an unexplained jump means something started fetching during
// startup, which is what the request-load roadmap is trying to prevent.
const REQUEST_BUDGET = 120;
const APP_MS_BUDGET = 3000;

test("logged-in boot stays within its request budget", async ({page, ui}) => {
    const requests = [];
    let appMs = 0;

    page.on("request", (request) => {
        requests.push(`${request.method()} ${request.url()}`);
    });
    page.on("response", (response) => {
        const headers = response.headers();
        const match = /app;dur=(\d+)/.exec(headers["server-timing"] || "");
        if (match) {
            appMs += Number(match[1]);
        }
    });

    await ui.gotoLoggedInCore();

    // let the view models finish the requests they start after the load event
    await page.waitForTimeout(5000);

    expect(requests.length, "requests during boot").toBeLessThanOrEqual(REQUEST_BUDGET);
    expect(appMs, "summed server handler time").toBeLessThanOrEqual(APP_MS_BUDGET);
});
