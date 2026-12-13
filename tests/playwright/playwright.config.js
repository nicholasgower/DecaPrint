// @ts-check
const {devices} = require("@playwright/test");

const allProjects = [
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
];

// CI runs one browser per job so the two finish side by side instead of
// sharing two workers, see .github/workflows/e2e-tests.yml. An unset value
// keeps both projects, as for local runs.
const onlyProject = process.env.PLAYWRIGHT_PROJECT;
if (onlyProject && !allProjects.some((project) => project.name === onlyProject)) {
    throw new Error(
        `PLAYWRIGHT_PROJECT="${onlyProject}" is not one of: ` +
            allProjects.map((project) => project.name).join(", ")
    );
}

// CI splits one browser's suite between two jobs with PLAYWRIGHT_SHARD=<current>/<total>,
// and hands the split to Playwright, which shards whole test files: a spec file
// never runs in two shards at once. An unset value runs the whole suite, as for
// local runs.
function parseShard(value) {
    const match = /^([1-9]\d*)\/([1-9]\d*)$/.exec(value);
    const current = match ? Number(match[1]) : NaN;
    const total = match ? Number(match[2]) : NaN;
    if (!match || current > total) {
        throw new Error(
            `PLAYWRIGHT_SHARD="${value}" is not a shard of the form <current>/<total>, ` +
                `such as 1/2`
        );
    }
    return {current, total};
}

const shard = process.env.PLAYWRIGHT_SHARD
    ? parseShard(process.env.PLAYWRIGHT_SHARD)
    : undefined;

const config = {
    testDir: "./specs",
    timeout: 60_000,
    ...(shard ? {shard} : {}),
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

    projects: onlyProject
        ? allProjects.filter((project) => project.name === onlyProject)
        : allProjects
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
