(function (global, factory) {
    if (typeof define === "function" && define.amd) {
        define(["OctoPrintClient"], factory);
    } else {
        factory(global.OctoPrintClient);
    }
})(this, function (OctoPrintClient) {
    var url = "api/connection";

    var OctoPrintConnectionClient = function (base) {
        this.base = base;
    };

    function extractPrinterId(opts) {
        if (opts && typeof opts === "object" && opts.printer_id) {
            var cleanOpts = {...opts};
            var printerId = cleanOpts.printer_id;
            delete cleanOpts.printer_id;
            return {
                opts: Object.keys(cleanOpts).length ? cleanOpts : undefined,
                printerId: printerId
            };
        }
        return {opts: opts, printerId: undefined};
    }

    function withPrinterQuery(opts, printerId) {
        if (!printerId || printerId === "default") {
            return opts;
        }
        var cleanOpts = {...(opts || {})};
        cleanOpts.data = {...(cleanOpts.data || {}), printer_id: printerId};
        return cleanOpts;
    }

    OctoPrintConnectionClient.prototype.getSettings = function (opts) {
        var extracted = extractPrinterId(opts);
        return this.base.get(url, withPrinterQuery(extracted.opts, extracted.printerId));
    };

    OctoPrintConnectionClient.prototype.connect = function (data, opts) {
        data = data || {};
        var extracted = extractPrinterId(opts);
        if (extracted.printerId && extracted.printerId !== "default") {
            data = {...data, printer_id: extracted.printerId};
        }
        return this.base.issueCommand(url, "connect", data, extracted.opts);
    };

    OctoPrintConnectionClient.prototype.disconnect = function (opts) {
        var extracted = extractPrinterId(opts);
        var payload = {};
        if (extracted.printerId && extracted.printerId !== "default") {
            payload.printer_id = extracted.printerId;
        }
        return this.base.issueCommand(url, "disconnect", payload, extracted.opts);
    };

    OctoPrintConnectionClient.prototype.fakeAck =
        OctoPrintConnectionClient.prototype.repair = function (opts) {
            var extracted = extractPrinterId(opts);
            var payload = {};
            if (extracted.printerId && extracted.printerId !== "default") {
                payload.printer_id = extracted.printerId;
            }
            return this.base.issueCommand(url, "repair", payload, extracted.opts);
        };

    OctoPrintClient.registerComponent("connection", OctoPrintConnectionClient);
    return OctoPrintConnectionClient;
});
