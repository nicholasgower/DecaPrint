$(function () {
    function showStatus(message, type) {
        var status = $("#decaprint_switch_status");
        status.removeClass("alert-info alert-error alert-success");
        status.addClass(type === "error" ? "alert-error" : "alert-info");
        status.text(message).show();
    }

    $(document).on("click", "#decaprint_switch_button", function () {
        var button = $(this);

        if (
            !window.confirm(
                gettext(
                    "Switch this installation to DecaPrint? The installed application will be replaced and the server will restart."
                )
            )
        ) {
            return;
        }

        if (
            !OctoPrint.plugins ||
            !OctoPrint.plugins.softwareupdate ||
            !OctoPrint.plugins.softwareupdate.update
        ) {
            showStatus(
                gettext(
                    "The Software Update plugin is not available, so the switch cannot be started."
                ),
                "error"
            );
            return;
        }

        button.prop("disabled", true);
        showStatus(gettext("Starting the switch..."), "info");

        OctoPrint.plugins.softwareupdate
            .update(["decaprint"], true)
            .done(function (data) {
                if (data && data.queued) {
                    showStatus(
                        gettext(
                            "The switch has been queued until the current print finishes."
                        ),
                        "info"
                    );
                    return;
                }
                showStatus(
                    gettext(
                        "Switching to DecaPrint. The server will restart, please wait."
                    ),
                    "info"
                );
            })
            .fail(function (xhr) {
                var message = gettext("Could not start the switch.");
                if (xhr.responseJSON && xhr.responseJSON.error) {
                    message += " " + xhr.responseJSON.error;
                }
                showStatus(message, "error");
                button.prop("disabled", false);
            });
    });
});
