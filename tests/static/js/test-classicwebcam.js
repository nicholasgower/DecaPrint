const TRANSPARENT_GIF =
    "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7";

QUnit.module("ClassicWebcamViewModel", {
    beforeEach: function () {
        const registration = OCTOPRINT_VIEWMODELS.find(
            (entry) => entry.construct.name === "ClassicWebcamViewModel"
        );

        this.vm = new registration.construct([{}, {}, {}]);
        this.vm.settings = {streamTimeout: () => 0};
        OctoPrint.coreui.browser.safari = false;
    },
    afterEach: function () {
        OctoPrint.coreui.browser.safari = false;
    }
});

QUnit.test("stopping unloads every stream type", function (assert) {
    const vm = this.vm;

    $("#qunit-fixture").html(
        '<img id="webcam_image" src="http://example.com/stream">' +
            '<video id="webcam_hls" src="http://example.com/stream.m3u8"></video>' +
            '<video id="webcam_webrtc"></video>'
    );
    vm.syncWebcamElements();

    let hlsDestroyed = false;
    let peerConnectionClosed = false;
    let hlsPaused = false;
    let hlsLoaded = false;
    let webrtcPaused = false;

    vm.hls = {
        destroy: () => {
            hlsDestroyed = true;
        }
    };
    vm.webRTCPeerConnection = {
        close: () => {
            peerConnectionClosed = true;
        }
    };
    vm.webcamElementHls.pause = () => {
        hlsPaused = true;
    };
    vm.webcamElementHls.load = () => {
        hlsLoaded = true;
    };
    vm.webcamElementWebrtc.pause = () => {
        webrtcPaused = true;
    };
    vm.webcamMjpgEnabled(true);
    vm.webcamHlsEnabled(true);
    vm.webcamWebRTCEnabled(true);

    vm._stopWebcamStream();

    assert.strictEqual($("#webcam_image").attr("src"), TRANSPARENT_GIF);
    assert.notOk(vm.webcamMjpgEnabled(), "the MJPEG stream is unloaded");
    assert.notOk(vm.webcamHlsEnabled(), "the HLS stream is unloaded");
    assert.notOk(vm.webcamWebRTCEnabled(), "the WebRTC stream is unloaded");
    assert.ok(hlsDestroyed, "the HLS instance is destroyed");
    assert.strictEqual(vm.hls, null);
    assert.notOk(
        vm.webcamElementHls.hasAttribute("src"),
        "the HLS video source is removed"
    );
    assert.ok(hlsPaused, "the HLS video is paused");
    assert.ok(hlsLoaded, "the HLS video is reset");
    assert.ok(peerConnectionClosed, "the WebRTC peer connection is closed");
    assert.strictEqual(vm.webRTCPeerConnection, null);
    assert.strictEqual(
        vm.webcamElementWebrtc.srcObject,
        null,
        "the WebRTC stream is detached"
    );
    assert.ok(webrtcPaused, "the WebRTC video is paused");
});

QUnit.test("a hidden HLS stream is unloaded even on safari", function (assert) {
    const done = assert.async();
    const vm = this.vm;

    OctoPrint.coreui.browser.safari = true;
    vm.webcamHlsEnabled(true);
    vm.settings = {streamTimeout: () => 0.01};

    let stopped = false;
    vm._stopWebcamStream = () => {
        stopped = true;
    };

    vm._disableWebcam();
    assert.notStrictEqual(vm.webcamDisableTimeout, undefined, "an unload is scheduled");

    setTimeout(() => {
        assert.ok(stopped, "the HLS stream is unloaded");
        done();
    }, 50);
});

QUnit.test("safari still keeps an mjpeg stream loaded", function (assert) {
    const vm = this.vm;

    OctoPrint.coreui.browser.safari = true;
    vm.webcamHlsEnabled(false);
    vm.webcamWebRTCEnabled(false);
    vm.settings = {streamTimeout: () => 0.01};

    vm._disableWebcam();
    assert.strictEqual(
        vm.webcamDisableTimeout,
        undefined,
        "no unload is scheduled for the mjpeg workaround"
    );
});

QUnit.test("scheduling an unload replaces the previous timer", function (assert) {
    const vm = this.vm;

    vm.settings = {streamTimeout: () => 60};
    vm._disableWebcam();
    const first = vm.webcamDisableTimeout;
    vm._disableWebcam();

    assert.notStrictEqual(vm.webcamDisableTimeout, first);
    clearTimeout(vm.webcamDisableTimeout);
});
