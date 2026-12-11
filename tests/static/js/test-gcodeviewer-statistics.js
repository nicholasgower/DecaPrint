// Tests for the server side statistics support of the GCODE viewer.
//
// See OctoPrint/OctoPrint#5046: for files too large to be rendered, the viewer
// still shows the estimated print time, the layer count and per layer times,
// provided by the server so the file itself never has to be parsed in the
// browser.

(function () {
    var requests;

    var statisticsFor = function (layerCount) {
        var layers = [];
        var cumulative = 0;
        for (var i = 1; i <= layerCount; i++) {
            cumulative += i * 10;
            layers.push({
                number: i,
                z: i * 0.2,
                filepos: i * 100,
                printTime: i * 10,
                cumulativePrintTime: cumulative
            });
        }
        return {
            totalPrintTime: 3600,
            layerCount: layerCount,
            layers: layers
        };
    };

    var createViewModel = function () {
        var settings = {
            printerProfiles: {
                currentProfileData: ko.observable(undefined)
            },
            feature_g90InfluencesExtruder: ko.observable(false),
            settings: {
                plugins: {
                    gcodeviewer: {
                        sizeThreshold: ko.observable(1000),
                        mobileSizeThreshold: ko.observable(1000),
                        compressionSizeThreshold: ko.observable(0),
                        alwaysCompress: ko.observable(false),
                        skipUntilThis: ko.observable(undefined)
                    }
                },
                gcodeAnalysis: {
                    bedZ: ko.observable(0)
                }
            }
        };

        requests = [];
        OctoPrint.getWithQuery = function (url, data) {
            var deferred = $.Deferred();
            requests.push({url: url, data: data, deferred: deferred});
            return deferred.promise();
        };

        var Constructor = OCTOPRINT_VIEWMODELS[0].construct;
        return new Constructor([{}, settings, {}]);
    };

    QUnit.module("gcode viewer statistics");

    QUnit.test("statistics are requested from the server", function (assert) {
        var viewModel = createViewModel();

        viewModel._requestStatistics("local", "big.gcode");

        assert.equal(requests.length, 1, "one request was triggered");
        assert.equal(
            requests[0].url,
            "plugin/gcodeviewer/statistics",
            "the plugin's statistics endpoint is used"
        );
        assert.deepEqual(
            requests[0].data,
            {origin: "local", path: "big.gcode"},
            "origin and path are passed as query parameters"
        );
        assert.ok(viewModel.statisticsBusy(), "the statistics are marked as busy");

        viewModel._resetStatistics();
    });

    QUnit.test("the same file is only requested once", function (assert) {
        var viewModel = createViewModel();

        viewModel._requestStatistics("local", "big.gcode");
        viewModel._requestStatistics("local", "big.gcode");
        assert.equal(requests.length, 1, "no duplicate request for the same file");

        viewModel._requestStatistics("local", "other.gcode");
        assert.equal(requests.length, 2, "a different file triggers a new request");

        viewModel._resetStatistics();
    });

    QUnit.test("a pending computation is polled", function (assert) {
        var viewModel = createViewModel();

        viewModel._requestStatistics("local", "big.gcode");
        requests[0].deferred.resolve({pending: true});

        assert.ok(viewModel.statisticsBusy(), "still busy while pending");
        assert.strictEqual(viewModel.statistics(), undefined, "no statistics yet");

        viewModel._resetStatistics();
        assert.strictEqual(viewModel.statisticsBusy(), false, "reset clears busy state");
    });

    QUnit.test("received statistics are displayed", function (assert) {
        var viewModel = createViewModel();

        viewModel._requestStatistics("local", "big.gcode");
        requests[0].deferred.resolve(statisticsFor(3));

        assert.strictEqual(viewModel.statisticsBusy(), false, "no longer busy");
        assert.strictEqual(viewModel.statisticsError(), undefined, "no error");
        assert.equal(viewModel.statisticsLayerCount(), 3, "layer count is displayed");
        assert.equal(
            viewModel.statisticsTotalPrintTime(),
            formatFuzzyPrintTime(3600),
            "total print time is formatted"
        );
        assert.strictEqual(
            viewModel.statisticsLayers().length,
            3,
            "layer table contains the layers"
        );
        assert.equal(
            viewModel.statisticsLayers()[0].printTime,
            formatDuration(10),
            "layer duration is formatted"
        );

        viewModel._resetStatistics();
    });

    QUnit.test("the current layer is derived from the file position", function (assert) {
        var viewModel = createViewModel();
        viewModel.statistics(statisticsFor(3));
        viewModel.currentlyPrinting = true;

        viewModel._updateStatisticsProgress({progress: {filepos: 50}});
        assert.strictEqual(
            viewModel.statisticsCurrentLayer(),
            1,
            "before the first layer"
        );

        viewModel._updateStatisticsProgress({progress: {filepos: 100}});
        assert.strictEqual(
            viewModel.statisticsCurrentLayer(),
            1,
            "exactly at the layer start"
        );

        viewModel._updateStatisticsProgress({progress: {filepos: 250}});
        assert.strictEqual(
            viewModel.statisticsCurrentLayer(),
            2,
            "inside the second layer"
        );

        viewModel._updateStatisticsProgress({progress: {filepos: 300}});
        assert.strictEqual(viewModel.statisticsCurrentLayer(), 3, "at the third layer");

        viewModel._updateStatisticsProgress({progress: {filepos: 999}});
        assert.strictEqual(viewModel.statisticsCurrentLayer(), 3, "after the last layer");

        viewModel.currentlyPrinting = false;
        viewModel._updateStatisticsProgress({progress: {filepos: 999}});
        assert.strictEqual(
            viewModel.statisticsCurrentLayer(),
            undefined,
            "no current layer while not printing"
        );
    });

    QUnit.test("current and next layer are highlighted in the table", function (assert) {
        var viewModel = createViewModel();
        viewModel.statistics(statisticsFor(3));

        assert.strictEqual(
            viewModel.statisticsLayers()[0].current,
            false,
            "no layer highlighted without a current layer"
        );

        viewModel.statisticsCurrentLayer(2);

        var layers = viewModel.statisticsLayers();
        assert.strictEqual(layers.length, 3, "all layers are shown for small files");
        assert.strictEqual(layers[1].current, true, "current layer is marked");
        assert.strictEqual(layers[2].next, true, "next layer is marked");
        assert.strictEqual(
            viewModel.statisticsCurrentLayerInfo().number,
            2,
            "current layer info is available"
        );
        assert.strictEqual(
            viewModel.statisticsNextLayerInfo().number,
            3,
            "next layer info is available"
        );

        viewModel.statisticsCurrentLayer(3);
        assert.strictEqual(
            viewModel.statisticsNextLayerInfo(),
            undefined,
            "no next layer after the last layer"
        );
    });

    QUnit.test("only the layers around the current one are shown", function (assert) {
        var viewModel = createViewModel();
        viewModel.statistics(statisticsFor(100));
        viewModel.statisticsCurrentLayer(50);

        var layers = viewModel.statisticsLayers();
        assert.ok(layers.length < 100, "the table is windowed");
        assert.equal(layers[0].number, 45, "starts before the current layer");
        assert.equal(layers[layers.length - 1].number, 55, "ends after the next layer");
        assert.ok(viewModel.statisticsLayersTruncated(), "the table is truncated");
        assert.ok(
            viewModel.statisticsLayersRange().indexOf("100") !== -1,
            "the total layer count is mentioned"
        );
    });

    QUnit.test("errors are reported", function (assert) {
        var viewModel = createViewModel();

        viewModel._requestStatistics("local", "big.gcode");
        requests[0].deferred.reject({responseJSON: {error: "boom"}});

        assert.strictEqual(viewModel.statisticsBusy(), false, "no longer busy");
        assert.ok(
            viewModel.statisticsError().indexOf("boom") !== -1,
            "the server's error message is shown"
        );

        viewModel._resetStatistics();
        assert.strictEqual(
            viewModel.statisticsError(),
            undefined,
            "reset clears the error"
        );
    });

    QUnit.test("failed requests can be retried", function (assert) {
        var viewModel = createViewModel();

        viewModel._requestStatistics("local", "big.gcode");
        requests[0].deferred.reject({responseJSON: {error: "boom"}});

        viewModel.retryStatistics();

        assert.equal(requests.length, 2, "a new request was triggered");
        assert.ok(viewModel.statisticsBusy(), "busy again");
        assert.strictEqual(
            viewModel.statisticsError(),
            undefined,
            "the error was cleared"
        );

        requests[1].deferred.resolve(statisticsFor(2));
        assert.strictEqual(viewModel.statisticsLayerCount(), 2, "statistics arrive");

        viewModel._resetStatistics();
    });
})();
