.. _sec-api-plugins:

*******
Plugins
*******

.. _sec-api-plugins-timings:

Plugin timings
==============

**DecaPrint exclusive**

.. http:get:: /api/plugins/timings

   Retrieves bounded rolling timing statistics for plugin hooks and mixin
   methods. Timings are recorded whether or not ``devel.pluginTimings``
   logging is enabled; when it is enabled, the raw ``PLUGIN_TIMINGS`` log
   lines are also written as before. Only plugin identifiers, hook or method
   names and durations are returned.

   The statistics cover the last 500 calls per ``(plugin, name)`` entry or
   the last 24 hours, whichever is smaller. Durations are server-side hook
   and mixin method time in milliseconds, measured with a monotonic clock.

   Requires the ``PLUGIN_PLUGINMANAGER_MANAGE`` permission
   (``PLUGIN_MANAGER``).

   **Example**

   .. sourcecode:: http

      GET /api/plugins/timings HTTP/1.1
      Host: example.com
      X-Api-Key: abcdef...

   .. sourcecode:: http

      HTTP/1.1 200 OK
      Content-Type: application/json

      {
        "window": {
          "max_calls_per_entry": 500,
          "window_seconds": 86400
        },
        "timings": [
          {
            "plugin": "example",
            "name": "octoprint.printer.factory",
            "count": 3,
            "last_ms": 12.3,
            "p50_ms": 10.0,
            "p95_ms": 12.3,
            "max_ms": 12.3
          }
        ]
      }

   :statuscode 200: No error
   :statuscode 403: If the caller lacks the ``PLUGIN_MANAGER`` permission

.. _sec-api-plugins-timings-entry:

Entry definitions
-----------------

.. list-table::
   :widths: 15 5 10 30
   :header-rows: 1

   * - Name
     - Multiplicity
     - Type
     - Description
   * - ``plugin``
     - 1
     - string
     - The plugin identifier.
   * - ``name``
     - 1
     - string
     - The hook name, or the mixin method name.
   * - ``count``
     - 1
     - int
     - Number of calls in the current window.
   * - ``last_ms``
     - 1
     - float
     - Duration of the most recent call.
   * - ``p50_ms``
     - 1
     - float
     - Median (50th percentile) duration.
   * - ``p95_ms``
     - 1
     - float
     - 95th percentile duration (nearest-rank).
   * - ``max_ms``
     - 1
     - float
     - Maximum duration in the window.
