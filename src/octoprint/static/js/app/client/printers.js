(function (global, factory) {
    if (typeof define === "function" && define.amd) {
        define(["OctoPrintClient"], factory);
    } else {
        factory(global.OctoPrintClient);
    }
})(this, function (OctoPrintClient) {
    var url = "api/printers";

    var OctoPrintPrintersClient = function (base) {
        this.base = base;
    };

    OctoPrintPrintersClient.prototype.getPrinters = function (opts) {
        return this.base.get(url, opts);
    };

    OctoPrintPrintersClient.prototype.getPrinter = function (printerId, opts) {
        return this.base.get(url + "/" + encodeURIComponent(printerId), opts);
    };

    OctoPrintClient.registerComponent("printers", OctoPrintPrintersClient);
    return OctoPrintPrintersClient;
});
