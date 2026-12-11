QUnit.test.each(
    "getParsedBaseUrl",
    [
        {
            title: "fully qualified baseurl",
            baseurl: "https://example.com",
            location: undefined,
            expected: "https://example.com/"
        },
        {
            title: "fully qualified baseurl with http",
            baseurl: "http://example.com",
            location: undefined,
            expected: "http://example.com/"
        },
        {
            title: "fully qualified baseurl with custom port",
            baseurl: "https://example.com:5000",
            location: undefined,
            expected: "https://example.com:5000/"
        },
        {
            title: "website root",
            baseurl: "/",
            location: "https://example.com",
            expected: "https://example.com/"
        },
        {
            title: "website root with custom port",
            baseurl: "/",
            location: "https://example.com:5000",
            expected: "https://example.com:5000/"
        },
        {
            title: "single level prefix",
            baseurl: "/octoprint/",
            location: "https://example.com",
            expected: "https://example.com/octoprint/"
        },
        {
            title: "multi level prefix",
            baseurl: "/path/to/octoprint/",
            location: "https://example.com",
            expected: "https://example.com/path/to/octoprint/"
        },
        {
            title: "multi level prefix with http and custom port",
            baseurl: "/path/to/octoprint/",
            location: "http://example.com:5000",
            expected: "http://example.com:5000/path/to/octoprint/"
        },
        {
            title: "multi level prefix with https, custom port, no trailing slash",
            baseurl: "/path/to/octoprint",
            location: "https://example.com:5001",
            expected: "https://example.com:5001/path/to/octoprint"
        }
    ],
    (assert, params) => {
        OctoPrint.options.baseurl = params.baseurl;
        assert.equal(
            OctoPrint.getParsedBaseUrl(params.location).toString(),
            params.expected,
            "Expected: " + String(params.expected)
        );
    }
);

QUnit.test.each(
    "getCookieSuffix",
    [
        {
            title: "http with default port",
            baseurl: "http://example.com",
            expected: "_P80"
        },
        {
            title: "https with default port",
            baseurl: "https://example.com",
            expected: "_P443"
        },
        {
            title: "custom port",
            baseurl: "http://example.com:5000",
            expected: "_P5000"
        },
        {
            title: "single level prefix",
            baseurl: "https://example.com/octoprint/",
            expected: "_P443_R|octoprint"
        },
        {
            title: "multi level prefix",
            baseurl: "https://example.com/path/to/octoprint",
            expected: "_P443_R|path|to|octoprint"
        }
    ],
    (assert, params) => {
        OctoPrint.options.baseurl = params.baseurl;
        assert.equal(
            OctoPrint.getCookieSuffix(),
            params.expected,
            "Expected: " + String(params.expected)
        );
    }
);

QUnit.module("plugin API compatibility", function () {
    QUnit.test("plugin client API is available", function (assert) {
        assert.equal(
            typeof OctoPrintClient.registerPluginComponent,
            "function",
            "OctoPrintClient.registerPluginComponent is available"
        );
        assert.equal(
            typeof OctoPrintClient.registerComponent,
            "function",
            "OctoPrintClient.registerComponent is available"
        );
        assert.equal(
            typeof OctoPrintClient.prototype.getSimpleApiUrl,
            "function",
            "OctoPrintClient.getSimpleApiUrl is available"
        );
        assert.equal(
            typeof OctoPrintClient.prototype.simpleApiGet,
            "function",
            "OctoPrintClient.simpleApiGet is available"
        );
        assert.equal(
            typeof OctoPrintClient.prototype.simpleApiCommand,
            "function",
            "OctoPrintClient.simpleApiCommand is available"
        );
        assert.equal(
            typeof OctoPrintClient.prototype.getBlueprintUrl,
            "function",
            "OctoPrintClient.getBlueprintUrl is available"
        );
        assert.ok(OctoPrint.plugins, "OctoPrint.plugins registry is available");
    });

    QUnit.test("plugin components can be registered", function (assert) {
        function CompatPluginClient(base) {
            this.base = base;
        }

        OctoPrintClient.registerPluginComponent("compat_plugin", CompatPluginClient);

        const client = new OctoPrintClient({baseurl: "/"});
        assert.ok(
            client.plugins.compat_plugin instanceof CompatPluginClient,
            "registered plugin component is instantiated"
        );
        assert.strictEqual(
            client.plugins.compat_plugin.base,
            client,
            "plugin component receives the client instance"
        );
    });

    QUnit.test("plugin URLs are built as documented", function (assert) {
        assert.equal(
            OctoPrint.getSimpleApiUrl("myplugin"),
            "api/plugin/myplugin",
            "SimpleApiPlugin URL"
        );
        assert.equal(
            OctoPrint.getBlueprintUrl("myplugin"),
            "plugin/myplugin/",
            "BlueprintPlugin URL"
        );
    });
});

QUnit.module("ajax request coalescing");

var withFakeAjax = function (callback) {
    var original = $.ajax;
    var calls = [];
    $.ajax = function (url, params) {
        calls.push({url: url, params: params});
        return $.Deferred().promise();
    };

    try {
        callback(calls);
    } finally {
        $.ajax = original;
    }
};

QUnit.test("identical in-flight GETs share one request", function (assert) {
    withFakeAjax(function (calls) {
        OctoPrint.get("api/files/coalesce-identical");
        OctoPrint.get("api/files/coalesce-identical");

        assert.equal(calls.length, 1, "one network request");
        assert.equal(calls[0].params.type, "GET", "still a GET");
    });
});

QUnit.test("different query data is not coalesced", function (assert) {
    withFakeAjax(function (calls) {
        OctoPrint.getWithQuery("api/files/coalesce-query", {foo: 1});
        OctoPrint.getWithQuery("api/files/coalesce-query", {foo: 2});

        assert.equal(calls.length, 2, "two network requests");
    });
});

QUnit.test("non-GET requests are not coalesced", function (assert) {
    withFakeAjax(function (calls) {
        OctoPrint.post("api/files/coalesce-post", {});
        OctoPrint.post("api/files/coalesce-post", {});

        assert.equal(calls.length, 2, "two network requests");
    });
});

QUnit.test("a caller with callbacks is not coalesced", function (assert) {
    withFakeAjax(function (calls) {
        OctoPrint.get("api/files/coalesce-callback");
        OctoPrint.get("api/files/coalesce-callback", {success: function () {}});

        assert.equal(calls.length, 2, "two network requests");
    });
});

QUnit.test("a completed request is not reused", function (assert) {
    var original = $.ajax;
    var deferred = $.Deferred();
    var calls = 0;
    var done = assert.async();

    $.ajax = function () {
        calls += 1;
        return deferred.promise();
    };

    try {
        OctoPrint.get("api/files/coalesce-completed");
        deferred.resolve();

        setTimeout(function () {
            try {
                OctoPrint.get("api/files/coalesce-completed");
                assert.equal(calls, 2, "the completed request is not reused");
            } finally {
                $.ajax = original;
                done();
            }
        }, 0);
    } catch (e) {
        $.ajax = original;
        done();
        throw e;
    }
});

QUnit.test("a GET cached within its ttl is reused", function (assert) {
    var original = $.ajax;
    var calls = 0;
    var done = assert.async();

    $.ajax = function () {
        calls += 1;
        return $.Deferred().resolve({ok: true}).promise();
    };

    try {
        OctoPrint.get("api/files/cached-hit", {cache: 10000});
        setTimeout(function () {
            try {
                OctoPrint.get("api/files/cached-hit", {cache: 10000});
                assert.equal(calls, 1, "one network request");
            } finally {
                $.ajax = original;
                done();
            }
        }, 0);
    } catch (e) {
        $.ajax = original;
        done();
        throw e;
    }
});

QUnit.test("a GET is fetched again after its ttl", function (assert) {
    var original = $.ajax;
    var calls = 0;
    var done = assert.async();

    $.ajax = function () {
        calls += 1;
        return $.Deferred().resolve({ok: true}).promise();
    };

    try {
        OctoPrint.get("api/files/cached-expired", {cache: 1});
        setTimeout(function () {
            try {
                OctoPrint.get("api/files/cached-expired", {cache: 1});
                assert.equal(calls, 2, "two network requests");
            } finally {
                $.ajax = original;
                done();
            }
        }, 20);
    } catch (e) {
        $.ajax = original;
        done();
        throw e;
    }
});

QUnit.test("a numeric cache is not forwarded to jQuery", function (assert) {
    withFakeAjax(function (calls) {
        OctoPrint.get("api/files/cached-options", {cache: 5000});

        assert.equal(calls[0].params.cache, undefined, "cache removed from options");
    });
});
