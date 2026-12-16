(function (global, factory) {
    if (typeof define === "function" && define.amd) {
        define(["OctoPrintClient"], factory);
    } else {
        factory(global.OctoPrintClient);
    }
})(this, function (OctoPrintClient) {
    var PluginBisectClient = function (base) {
        this.base = base;

        var url = this.base.getBlueprintUrl("pluginbisect");
        this.sessionUrl = url + "session";
        this.resultUrl = url + "session/result";
        this.abortUrl = url + "session/abort";
        this.reportUrl = url + "report";
        this.reportDownloadUrl = url + "report/download";
    };

    PluginBisectClient.prototype.getSession = function (opts) {
        return this.base.get(this.sessionUrl, opts);
    };

    PluginBisectClient.prototype.startSession = function (opts) {
        return this.base.postJson(this.sessionUrl, {}, opts);
    };

    PluginBisectClient.prototype.recordResult = function (result, opts) {
        return this.base.postJson(this.resultUrl, {result: result}, opts);
    };

    PluginBisectClient.prototype.abortSession = function (opts) {
        return this.base.postJson(this.abortUrl, {}, opts);
    };

    PluginBisectClient.prototype.getReport = function (opts) {
        return this.base.get(this.reportUrl, opts);
    };

    PluginBisectClient.prototype.getReportDownloadUrl = function () {
        return this.reportDownloadUrl;
    };

    OctoPrintClient.registerPluginComponent("pluginbisect", PluginBisectClient);
    return PluginBisectClient;
});
