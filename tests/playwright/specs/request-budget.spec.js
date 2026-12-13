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

// The announcements plugin must not fetch its channel data while the interface
// is still starting up (#40). Both timestamps are recorded inside the page, so
// the assertion does not depend on how fast the runner relays network events.
test("the announcements request starts after the interface is up", async ({page, ui}) => {
    await page.addInitScript(() => {
        window.__startedUpAt = undefined;
        window.__announcementRequests = [];

        let octoprint;
        Object.defineProperty(window, "OctoPrint", {
            configurable: true,
            get: () => octoprint,
            set: (value) => {
                octoprint = value;
                if (!value) return;

                let coreui;
                Object.defineProperty(value, "coreui", {
                    configurable: true,
                    get: () => coreui,
                    set: (value) => {
                        coreui = value;
                        let startedUp = false;
                        Object.defineProperty(value, "startedUp", {
                            configurable: true,
                            get: () => startedUp,
                            set: (newValue) => {
                                startedUp = newValue;
                                if (newValue && window.__startedUpAt === undefined) {
                                    window.__startedUpAt = performance.now();
                                }
                            }
                        });
                    }
                });
            }
        });

        const open = XMLHttpRequest.prototype.open;
        XMLHttpRequest.prototype.open = function (method, url) {
            this.__requestUrl = String(url);
            return open.apply(this, arguments);
        };
        const send = XMLHttpRequest.prototype.send;
        XMLHttpRequest.prototype.send = function () {
            if (this.__requestUrl.includes("announcements/channels")) {
                window.__announcementRequests.push(performance.now());
            }
            return send.apply(this, arguments);
        };
    });

    await ui.gotoLoggedInCore();
    await page.waitForFunction(() => window.__announcementRequests.length > 0, {
        timeout: 20_000
    });

    const timing = await page.evaluate(() => ({
        startedUpAt: window.__startedUpAt,
        requestAt: window.__announcementRequests[0]
    }));

    expect(timing.startedUpAt).toEqual(expect.any(Number));
    expect(timing.requestAt).toBeGreaterThan(timing.startedUpAt);
});
