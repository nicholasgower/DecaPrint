(function (global, factory) {
    if (typeof define === "function" && define.amd) {
        define(["OctoPrintClient"], factory);
    } else {
        factory(global.OctoPrintClient);
    }
})(this, function (OctoPrintClient) {
    var url = "api/job";

    var OctoPrintJobClient = function (base) {
        this.base = base;
    };

    OctoPrintJobClient.prototype.issueCommand = function (command, payload, opts) {
        if (arguments.length == 2) {
            opts = payload;
            payload = {};
        }

        // optional per-printer targeting via opts.printer_id / opts.printer_ids
        // or directly in the payload; omitted for the default printer
        if (opts && typeof opts === "object") {
            var cleanOpts = {...opts};
            if (cleanOpts.printer_id && cleanOpts.printer_id !== "default") {
                payload.printer_id = cleanOpts.printer_id;
            }
            if (cleanOpts.printer_ids) {
                payload.printer_ids = cleanOpts.printer_ids;
            }
            delete cleanOpts.printer_id;
            delete cleanOpts.printer_ids;
            if (Object.keys(cleanOpts).length > 0) {
                opts = cleanOpts;
            } else {
                opts = undefined;
            }
        }

        return this.base.issueCommand(url, command, payload, opts);
    };

    OctoPrintJobClient.prototype.get = function (opts, printerId) {
        var targetId = printerId;
        if (!targetId && opts && opts.printer_id) {
            targetId = opts.printer_id;
        }
        if (targetId && targetId !== "default") {
            var cleanOpts = {...(opts || {})};
            delete cleanOpts.printer_id;
            cleanOpts.data = {...(cleanOpts.data || {}), printer_id: targetId};
            opts = cleanOpts;
        }
        return OctoPrint.get(url, opts);
    };

    OctoPrintJobClient.prototype.start = function (parameters, opts) {
        parameters = _.isPlainObject(parameters) ? parameters : {};
        return this.issueCommand("start", parameters, opts);
    };

    OctoPrintJobClient.prototype.restart = function (parameters, opts) {
        parameters = _.isPlainObject(parameters) ? parameters : {};
        return this.issueCommand("restart", parameters, opts);
    };

    OctoPrintJobClient.prototype.pause = function (parameters, opts) {
        parameters = _.isPlainObject(parameters) ? parameters : {};
        return this.issueCommand("pause", {...parameters, action: "pause"}, opts);
    };

    OctoPrintJobClient.prototype.resume = function (parameters, opts) {
        parameters = _.isPlainObject(parameters) ? parameters : {};
        return this.issueCommand("pause", {...parameters, action: "resume"}, opts);
    };

    OctoPrintJobClient.prototype.togglePause = function (parameters, opts) {
        parameters = _.isPlainObject(parameters) ? parameters : {};
        return this.issueCommand("pause", {...parameters, action: "toggle"}, opts);
    };

    OctoPrintJobClient.prototype.cancel = function (parameters, opts) {
        parameters = _.isPlainObject(parameters) ? parameters : {};
        return this.issueCommand("cancel", parameters, opts);
    };

    OctoPrintJobClient.prototype.getResumeInfo = function (opts) {
        return this.base.get(url + "/resume", opts);
    };

    OctoPrintJobClient.prototype.previewResume = function (line, opts) {
        return this.base.getWithQuery(url + "/resume", {line: line}, opts);
    };

    OctoPrintJobClient.prototype.resumeFromLine = function (parameters, opts) {
        parameters = _.isPlainObject(parameters) ? parameters : {};
        return this.base.postJson(
            url + "/resume",
            {...parameters, command: "start"},
            opts
        );
    };

    OctoPrintClient.registerComponent("job", OctoPrintJobClient);
    return OctoPrintJobClient;
});
