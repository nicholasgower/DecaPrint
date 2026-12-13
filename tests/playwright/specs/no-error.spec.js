const {test, expect} = require("../fixtures");

test("Error free page load", async ({page, ui}) => {
    const errors = [];
    // Chrome blocks the deprecated unload event by default since 154 and logs
    // a permissions policy violation; the bundled SockJS client registers an
    // unload handler when it loads, so the message is not an OctoPrint error.
    const expected = [/Permissions policy violation: unload is not allowed/];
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

    await ui.gotoLoggedInCore();

    await expect(errors).toStrictEqual([]);
});
