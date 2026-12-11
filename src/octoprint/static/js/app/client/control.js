(function (global, factory) {
    if (typeof define === "function" && define.amd) {
        define(["OctoPrintClient"], factory);
    } else {
        factory(global.OctoPrintClient);
    }
})(this, function (OctoPrintClient) {
    var customUrl = "api/printer/command/custom";
    var commandUrl = "api/printer/command";

    var OctoPrintControlClient = function (base) {
        this.base = base;
    };

    function extractPrinterTarget(opts) {
        if (opts && typeof opts === "object") {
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

    OctoPrintControlClient.prototype.getCustomControls = function (opts) {
        var extracted = extractPrinterTarget(opts);
        var getUrl = customUrl;
        if (extracted.printerId && extracted.printerId !== "default") {
            getUrl += "?printer_id=" + encodeURIComponent(extracted.printerId);
        }
        return this.base.get(getUrl, extracted.opts);
    };

    OctoPrintControlClient.prototype.sendGcodeWithParameters = function (
        commands,
        parameters,
        opts
    ) {
        commands = commands || [];
        parameters = parameters || {};

        if (typeof commands === "string") {
            commands = [commands];
        }

        var extracted = extractPrinterTarget(opts);
        var payload = {
            commands: commands,
            parameters: parameters
        };
        if (extracted.printerId && extracted.printerId !== "default") {
            payload.printer_id = extracted.printerId;
        }
        return this.base.postJson(commandUrl, payload, extracted.opts);
    };

    OctoPrintControlClient.prototype.sendGcodeScriptWithParameters = function (
        script,
        context,
        parameters,
        opts
    ) {
        script = script || "";
        context = context || {};
        parameters = parameters || {};

        var extractedScript = extractPrinterTarget(opts);
        var scriptPayload = {
            script: script,
            context: context,
            parameters: parameters
        };
        if (extractedScript.printerId && extractedScript.printerId !== "default") {
            scriptPayload.printer_id = extractedScript.printerId;
        }
        return this.base.postJson(commandUrl, scriptPayload, extractedScript.opts);
    };

    OctoPrintControlClient.prototype.sendGcode = function (commands, opts) {
        return this.sendGcodeWithParameters(commands, undefined, opts);
    };

    OctoPrintControlClient.prototype.sendGcodeScript = function (script, context, opts) {
        return this.sendGcodeScriptWithParameters(script, context, undefined, opts);
    };

    OctoPrintClient.registerComponent("control", OctoPrintControlClient);
    return OctoPrintControlClient;
});
