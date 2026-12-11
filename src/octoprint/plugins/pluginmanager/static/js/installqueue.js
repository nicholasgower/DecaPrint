/*
 * Queue bookkeeping for installing multiple plugins from the plugin repository.
 *
 * This is intentionally free of Knockout/jQuery so that it can be unit tested
 * without a DOM. The plugin manager view model drives it: before every install
 * request it calls `next()` and when the install result comes in it calls
 * `finish()`. Installs that get queued server side (e.g. because a print is
 * running) are started by the server in FIFO order, so `finish()` falls back to
 * the first running entry if it can't match a source.
 */
(function (global) {
    "use strict";

    const PENDING = "pending";
    const RUNNING = "running";
    const SUCCESS = "success";
    const FAILURE = "failure";

    function title_of(plugin) {
        if (!plugin) return "?";
        return plugin.title || plugin.name || plugin.id || "?";
    }

    function id_of(plugin) {
        if (!plugin) return undefined;
        return plugin.id || plugin.name || plugin.key;
    }

    function archive_of(plugin) {
        if (!plugin) return undefined;
        return plugin.archive;
    }

    function matches(entry, source) {
        if (source === undefined || source === null) return false;
        return (
            archive_of(entry.plugin) === source ||
            id_of(entry.plugin) === source ||
            title_of(entry.plugin) === source
        );
    }

    function PluginInstallQueue(plugins) {
        this._entries = (plugins || []).map(function (plugin) {
            return {
                plugin: plugin,
                title: title_of(plugin),
                id: id_of(plugin),
                archive: archive_of(plugin),
                status: PENDING,
                reason: undefined
            };
        });
    }

    PluginInstallQueue.PENDING = PENDING;
    PluginInstallQueue.RUNNING = RUNNING;
    PluginInstallQueue.SUCCESS = SUCCESS;
    PluginInstallQueue.FAILURE = FAILURE;

    PluginInstallQueue.prototype = {
        entries: function () {
            return this._entries;
        },

        size: function () {
            return this._entries.length;
        },

        hasPending: function () {
            return this._entries.some(function (entry) {
                return entry.status === PENDING;
            });
        },

        hasRunning: function () {
            return this._entries.some(function (entry) {
                return entry.status === RUNNING;
            });
        },

        done: function () {
            return !this.hasPending() && !this.hasRunning();
        },

        /* Number of entries that already have a result. */
        progress: function () {
            return this._entries.filter(function (entry) {
                return entry.status === SUCCESS || entry.status === FAILURE;
            }).length;
        },

        /*
         * Marks the next pending entry as running and returns it, or returns
         * null if there is nothing left to install.
         */
        next: function () {
            for (let i = 0; i < this._entries.length; i++) {
                if (this._entries[i].status === PENDING) {
                    this._entries[i].status = RUNNING;
                    return this._entries[i];
                }
            }
            return null;
        },

        /*
         * Records the result for an entry and returns it. The entry is looked
         * up by source first (that's what the install result reports), then as
         * the first running entry in queue order, then as the first pending one.
         */
        finish: function (result, reason, source) {
            const first = (predicate) => this._entries.find(predicate) || null;

            let entry = null;
            if (source !== undefined && source !== null) {
                entry = first(function (candidate) {
                    return candidate.status === RUNNING && matches(candidate, source);
                });
            }
            if (entry === null) {
                entry = first(function (candidate) {
                    return candidate.status === RUNNING;
                });
            }
            if (entry === null) {
                entry = first(function (candidate) {
                    return candidate.status === PENDING;
                });
            }
            if (entry === null) return null;

            entry.status = result ? SUCCESS : FAILURE;
            entry.reason = result ? undefined : reason || "unknown error";
            return entry;
        },

        summary: function () {
            const summary = {
                total: this._entries.length,
                success: 0,
                failure: 0,
                succeeded: [],
                failed: []
            };

            this._entries.forEach(function (entry) {
                if (entry.status === SUCCESS) {
                    summary.success++;
                    summary.succeeded.push(entry.title);
                } else if (entry.status === FAILURE) {
                    summary.failure++;
                    summary.failed.push({
                        title: entry.title,
                        id: entry.id,
                        reason: entry.reason
                    });
                }
            });

            return summary;
        }
    };

    global.PluginInstallQueue = PluginInstallQueue;
})(typeof window !== "undefined" ? window : globalThis);
