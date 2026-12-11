(function (global, factory) {
    if (typeof define === "function" && define.amd) {
        define(["OctoPrintClient", "jquery", "lodash", "sockjs"], factory);
    } else {
        factory(global.OctoPrintClient, global.$, global._, global.SockJS);
    }
})(this, function (OctoPrintClient, $, _, SockJS) {
    var normalClose = 1000;

    var OctoPrintSocketClient = function (base) {
        var self = this;

        this.base = base;

        this.options = {
            timeouts: [0, 1, 1, 2, 3, 5, 8, 13, 20, 40, 100],
            connectTimeout: 5000,
            transportTimeout: 4000,
            rateSlidingWindowSize: 20,
            visibilityResyncThreshold: 15000
        };

        this.socket = undefined;
        this.reconnecting = false;
        this.reconnectTrial = 0;
        this.registeredHandlers = {};

        // Incremented on every connection attempt. Messages that belong to an
        // already replaced connection are discarded instead of being delivered,
        // so a stale backlog can never be replayed into the UI.
        this.generation = 0;

        // Timestamp of when the page became hidden, undefined while it is visible.
        this.hiddenSince = undefined;

        this.rateThrottleFactor = 1;
        this.rateBase = 500;
        this.rateLastMeasurements = [];

        this.connectTimeout = undefined;

        this.onMessage("connected", function () {
            // Make sure to clear connection timeout on connect
            if (self.connectTimeout) {
                clearTimeout(self.connectTimeout);
                self.connectTimeout = undefined;
            }
        });

        self._registerVisibilityListener();
    };

    OctoPrintSocketClient.prototype._registerVisibilityListener = function () {
        var self = this;

        if (
            typeof document === "undefined" ||
            typeof document.addEventListener !== "function" ||
            !("hidden" in document)
        ) {
            // Page Visibility API not supported, nothing we can do
            return;
        }

        document.addEventListener("visibilitychange", function () {
            self.handleVisibilityChange();
        });
    };

    OctoPrintSocketClient.prototype.isPageHidden = function () {
        return typeof document !== "undefined" && document.hidden === true;
    };

    /**
     * Handles a change of the page's visibility.
     *
     * While the page is hidden, the point in time is recorded. If it becomes
     * visible again after having been hidden for longer than
     * ``options.visibilityResyncThreshold``, the connection is re-established
     * instead of processing whatever messages piled up in the meantime. That
     * way the UI resynchronizes with the server instead of replaying a stale
     * backlog, which is especially relevant for sleeping background tabs.
     *
     * Returns ``true`` if a resync has been triggered.
     */
    OctoPrintSocketClient.prototype.handleVisibilityChange = function (hidden) {
        var self = this;

        if (hidden === undefined) {
            hidden = self.isPageHidden();
        }

        if (hidden) {
            if (self.hiddenSince === undefined) {
                self.hiddenSince = new Date().getTime();
            }
            return false;
        }

        var hiddenSince = self.hiddenSince;
        self.hiddenSince = undefined;

        if (hiddenSince === undefined || self.socket === undefined) {
            return false;
        }

        var hiddenFor = new Date().getTime() - hiddenSince;
        if (hiddenFor < self.options.visibilityResyncThreshold) {
            // Short switch, no need to resync, the regular message flow is fine.
            return false;
        }

        self.resync("tab was hidden for " + Math.round(hiddenFor / 1000) + " seconds");
        return true;
    };

    /**
     * Discards the current connection and establishes a new one.
     *
     * Messages which are still queued for the discarded connection are ignored,
     * the new connection starts with fresh state from the server. ``onResync``
     * is called beforehand so consumers can react to the fact that messages
     * might have been skipped.
     */
    OctoPrintSocketClient.prototype.resync = function (reason) {
        this.onResync(reason);
        this.reconnect();
    };

    OctoPrintSocketClient.prototype.propagateMessage = function (event, data) {
        var start = new Date().getTime();

        var eventObj = {event: event, data: data};

        var catchAllHandlers = this.registeredHandlers["*"];
        if (catchAllHandlers && catchAllHandlers.length) {
            _.each(catchAllHandlers, function (handler) {
                handler(eventObj);
            });
        }

        var handlers = this.registeredHandlers[event];
        if (handlers && handlers.length) {
            _.each(handlers, function (handler) {
                handler(eventObj);
            });
        }

        var end = new Date().getTime();
        this.analyzeTiming(end - start);
    };

    OctoPrintSocketClient.prototype.analyzeTiming = function (measurement) {
        while (this.rateLastMeasurements.length >= this.options.rateSlidingWindowSize) {
            this.rateLastMeasurements.shift();
        }
        this.rateLastMeasurements.push(measurement);

        var processingLimit = this.rateThrottleFactor * this.rateBase;
        if (measurement > processingLimit) {
            this.onRateTooHigh(measurement, processingLimit);
        } else if (this.rateThrottleFactor > 1) {
            var maxProcessingTime = Math.max.apply(null, this.rateLastMeasurements);
            var lowerProcessingLimit = (this.rateThrottleFactor - 1) * this.rateBase;
            if (maxProcessingTime < lowerProcessingLimit) {
                this.onRateTooLow(maxProcessingTime, lowerProcessingLimit);
            }
        }
    };

    OctoPrintSocketClient.prototype.increaseRate = function () {
        if (this.rateThrottleFactor <= 1) {
            this.rateThrottleFactor = 1;
            return;
        }
        this.rateThrottleFactor--;
        this.sendThrottleFactor();
    };

    OctoPrintSocketClient.prototype.decreaseRate = function () {
        this.rateThrottleFactor++;
        this.sendThrottleFactor();
    };

    OctoPrintSocketClient.prototype.sendThrottleFactor = function () {
        this.sendMessage("throttle", this.rateThrottleFactor);
    };

    OctoPrintSocketClient.prototype.sendAuth = function (userId, session) {
        this.sendMessage("auth", userId + ":" + session);
    };

    OctoPrintSocketClient.prototype.sendMessage = function (type, payload) {
        var data = {};
        data[type] = payload;
        this.socket.send(JSON.stringify(data));
    };

    OctoPrintSocketClient.prototype.connect = function (opts) {
        opts = opts || {};

        var self = this;

        self.disconnect();

        self.generation++;
        var generation = self.generation;

        var url = self.base.options.baseurl;
        if (!_.endsWith(url, "/")) {
            url += "/";
        }

        var timeout = self.options.connectTimeout;
        if (opts.hasOwnProperty("connectTimeout")) {
            timeout = opts.connectTimeout;
            delete opts.connectTimeout;
        }

        var onOpen = function () {
            if (generation !== self.generation) {
                // this connection has already been replaced
                return;
            }

            self.reconnecting = false;
            self.reconnectTrial = 0;
            self.onConnected();
        };

        var onClose = function (e) {
            if (generation !== self.generation) {
                // a connection that has already been replaced closed, ignore
                // this so it cannot tear down the connection that replaced it
                return;
            }

            if (e.code === normalClose) {
                return;
            }

            if (self.onReconnectAttempt(self.reconnectTrial)) {
                return;
            }

            self.onDisconnected(e.code);

            if (self.reconnectTrial < self.options.timeouts.length) {
                var timeout = self.options.timeouts[self.reconnectTrial];
                setTimeout(function () {
                    self.reconnect();
                }, timeout * 1000);
                self.reconnectTrial++;
            } else {
                self.onReconnectFailed();
            }
        };

        var onMessage = function (msg) {
            if (generation !== self.generation) {
                // This message belongs to a connection that has been replaced
                // in the meantime (e.g. after a resync), it is stale.
                return;
            }

            if (self.hiddenSince !== undefined && !self.isPageHidden()) {
                // The page became visible again but the visibilitychange event
                // has not been processed yet, e.g. because the tab has been
                // frozen and is now waking up with a backlog of messages.
                // Resync instead of replaying that backlog.
                if (self.handleVisibilityChange(false)) {
                    // The frame belongs to the connection we just discarded.
                    return;
                }
            }

            _.each(msg.data, function (data, key) {
                self.propagateMessage(key, data);
            });
        };

        if (self.connectTimeout) {
            clearTimeout(self.connectTimeout);
        }
        if (timeout > 0) {
            self.connectTimeout = setTimeout(function () {
                self.onConnectTimeout();
            }, timeout);
        }

        /*
         * We define both a connectTimeout and a transportTimeout because they do
         * different things:
         *
         * - connectTimeout defines how long this socket class abstraction will wait
         *   for sockjs to get to a connected state, regardless of which transport
         *   connects.
         * - transportTimeout defines how long sockjs will wait on the
         *   initial websocket to connect before falling back to a worse
         *   (but might work) transport.
         *
         * We need to define transportTimeout because the default in
         * sockjs is very low, around 200ms. This limit hinders the performance of
         * remote OctoPrint plugins and other remote OctoPrint connections and forces
         * them to fall back to the inferior http polling based sockjs transports.
         * This change will also help lower powered OctoPrint devices that might
         * need more time to process the influx of requests on OctoPrint initial load.
         */
        var transportTimeout = self.options.transportTimeout;
        if (opts.hasOwnProperty("transportTimeout")) {
            transportTimeout = opts.transportTimeout;
            delete opts.transportTimeout;
        }
        opts.timeout = transportTimeout;

        self.socket = new SockJS(url + "sockjs", undefined, opts);
        self.socket.onopen = onOpen;
        self.socket.onclose = onClose;
        self.socket.onmessage = onMessage;
    };

    OctoPrintSocketClient.prototype.reconnect = function () {
        this.disconnect();
        this.socket = undefined;
        this.connect();
    };

    OctoPrintSocketClient.prototype.disconnect = function () {
        if (this.socket !== undefined) {
            this.socket.close();
        }
    };

    OctoPrintSocketClient.prototype.onMessage = function (message, handler) {
        if (!this.registeredHandlers.hasOwnProperty(message)) {
            this.registeredHandlers[message] = [];
        }
        this.registeredHandlers[message].push(handler);
        return this;
    };

    OctoPrintSocketClient.prototype.removeMessage = function (message, handler) {
        if (!this.registeredHandlers.hasOwnProperty(message)) {
            // No handlers registered, do nothing
            return;
        }

        const index = OctoPrint.socket.registeredHandlers[message].indexOf(handler);
        if (index > -1) {
            OctoPrint.socket.registeredHandlers[message].splice(index, 1);
        }
    };

    OctoPrintSocketClient.prototype.onReconnectAttempt = function (trial) {};
    OctoPrintSocketClient.prototype.onReconnectFailed = function () {};
    OctoPrintSocketClient.prototype.onConnected = function () {};
    OctoPrintSocketClient.prototype.onDisconnected = function (code) {};
    OctoPrintSocketClient.prototype.onConnectTimeout = function () {};
    OctoPrintSocketClient.prototype.onResync = function (reason) {};

    OctoPrintSocketClient.prototype.onRateTooLow = function (measured, minimum) {
        this.increaseRate();
    };
    OctoPrintSocketClient.prototype.onRateTooHigh = function (measured, maximum) {
        this.decreaseRate();
    };

    OctoPrintClient.registerComponent("socket", OctoPrintSocketClient);
    return OctoPrintSocketClient;
});
