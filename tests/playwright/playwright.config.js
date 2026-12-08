// @ts-check
const {devices} = require("@playwright/test");

const config = {
    testDir: "./specs",
    timeout: 60_000,
    expect: {
        timeout: 10_000
    },
    forbidOnly: !!process.env.CI,
    retries: process.env.CI ? 2 : 0,
    workers: process.env.CI ? 2 : undefined,
    reportSlowTests: {
        max: 30_000,
        threshold: 50_000
    },
    reporter: [["list"], ["html"], ...(process.env.CI ? [["github"]] : [])],
    use: {
        actionTimeout: 0,
        baseURL: process.env.PLAYWRIGHT_BASEURL || "http://localhost:5000",
        testIdAttribute: "data-test-id",
        trace: "on",
        video: "on",
        viewport: {width: 1280, height: 720}
    },

    projects: [
        {
            name: "chromium",
            use: {
                ...devices["Desktop Chrome"],
                // set PLAYWRIGHT_CHANNEL=chrome to use a system Chrome instead
                // of Playwright's bundled Chromium (useful when browsers are
                // not downloaded on this machine)
                ...(process.env.PLAYWRIGHT_CHANNEL
                    ? {channel: process.env.PLAYWRIGHT_CHANNEL}
                    : {})
            }
        },
        {
            name: "firefox",
            use: {
                ...devices["Desktop Firefox"]
            }
        }
    ]
};

if (!process.env.NO_SERVER) {
    const octoprintServerOpts = process.env.OCTOPRINT_SERVER_BASE
        ? `-b ${process.env.OCTOPRINT_SERVER_BASE}`
        : "";

    // This suite tests the login flow, so it must not start the server with
    // --disable-login. Servers that don't test login should use that flag.
    config.webServer = {
        command: `octoprint ${octoprintServerOpts} serve --host 127.0.0.1 --port 5000`,
        url: "http://127.0.0.1:5000/online.txt",
        reuseExistingServer: !process.env.CI
    };
}

module.exports = config;
