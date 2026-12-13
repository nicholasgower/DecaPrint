/*
 * Will get included into the login dialog, NOT into the regular OctoPrint
 * web application.
 *
 * Builds one section of the MFA login form. The title is the (already
 * translated) label a plugin gave its MFA form template; it is set as text and
 * as an attribute instead of being interpolated into a markup string, because
 * the template's data-title attribute is the only HTML escaping involved.
 */
(function (global) {
    var buildMfaSection = function (mfa, title, form) {
        var container = $('<div class="accordion-group"></div>');
        var heading = $('<div class="accordion-heading"></div>');
        var link = $("<a></a>")
            .attr("role", "heading")
            .attr("aria-level", "2")
            .attr("aria-label", title)
            .attr("data-toggle", "collapse")
            .attr("data-parent", "#mfa-options")
            .attr("href", "#mfa-form-" + mfa)
            .addClass("accordion-toggle")
            .text(title);
        heading.append(link);

        var body = $('<div class="accordion-body collapse in"></div>')
            .attr("id", "mfa-form-" + mfa)
            .html(form);

        container.append(heading).append(body);
        return container;
    };

    global.OctoPrintMfa = {
        buildMfaSection: buildMfaSection
    };
})(window);
