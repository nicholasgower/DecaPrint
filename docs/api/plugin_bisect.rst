.. _sec-api-plugin-bisect:

===================
Plugin bisect API
===================

**DecaPrint exclusive**

The bundled ``pluginbisect`` plugin exposes diagnostic session management under
``/plugin/pluginbisect/``. Every route requires the ``PLUGIN_PLUGINBISECT_MANAGE``
permission (admin only by default) and state-changing requests are CSRF protected.
Unauthenticated or unauthorized requests answer HTTP 403. The CLI equivalent is
documented in :ref:`sec-features-plugin-bisect-cli`.

.. _sec-api-plugin-bisect-session-get:

Get session state
-----------------

.. http:get:: /plugin/pluginbisect/session

   **DecaPrint exclusive**

   Returns the active session and current round, validity, candidates, print state, safe
   mode state, restart availability and the most recent report summary.

   :statuscode 200: Status payload.
   :statuscode 403: Missing ``PLUGIN_PLUGINBISECT_MANAGE`` permission or first-run access.
   :statuscode 409: The stored session state is corrupt.

   **Example**

   .. sourcecode:: http

      GET /plugin/pluginbisect/session HTTP/1.1
      Host: example.com
      X-Api-Key: abcdef...

   .. sourcecode:: http

      HTTP/1.1 200 OK
      Content-Type: application/json

      {
        "schema_version": 1,
        "active": false,
        "session": null,
        "current_round": null,
        "validity": null,
        "tainted": false,
        "taint_reason": null,
        "taint_details": null,
        "safe_mode_evidence": null,
        "safe_mode_active": false,
        "candidates": [
          {"id": "example", "name": "Example Plugin", "version": "1.0.0"}
        ],
        "candidate_count": 1,
        "printing": false,
        "paused": false,
        "print_active": false,
        "restart_command_configured": false,
        "last_report": null
      }

.. _sec-api-plugin-bisect-session-start:

Start a session
---------------

.. http:post:: /plugin/pluginbisect/session

   **DecaPrint exclusive**

   Start a new session and its first round. The configuration file is not modified.

   :statuscode 200: Session started; returns the status payload of ``GET /session``.
   :statuscode 403: Missing permission.
   :statuscode 409: A print is active or paused, safe mode is active or pending, a session
      already exists, the session file is corrupt, or no enabled third-party plugin is
      available.

.. _sec-api-plugin-bisect-session-result:

Record a round result
---------------------

.. http:post:: /plugin/pluginbisect/session/result

   **DecaPrint exclusive**

   Record ``good`` (problem gone) or ``bad`` (problem still occurs) for the current
   round. The request body must be a JSON object containing only the ``result`` field.

   :requestheader Content-Type: ``application/json``

   :<json string result: Required. ``good`` or ``bad``.

   :statuscode 200: Result recorded. Includes ``finished``, ``outcome``, ``culprit``,
      ``inconclusive_reason``, ``restored``, ``report_filename`` and ``status``.
   :statuscode 400: Body is not a JSON object or has missing, extra or invalid fields.
   :statuscode 403: Missing permission.
   :statuscode 409: No active session, the session is tainted, or the current round is
      invalid (not yet booted, booted in safe mode, incomplete startup, already recorded).

.. _sec-api-plugin-bisect-session-abort:

Abort a session
---------------

.. http:post:: /plugin/pluginbisect/session/abort

   **DecaPrint exclusive**

   End the active session. If the session was tainted by outside plugin configuration or
   inventory changes, the session-start ``plugins._disabled`` snapshot is restored to the
   configuration. An aborted report is written and the session file is cleared.

   :statuscode 200: Includes ``outcome`` (``aborted``), ``drifted``, ``restored``,
      ``report_filename`` and ``status``.
   :statuscode 403: Missing permission.
   :statuscode 409: No active session or the session file is corrupt.

.. _sec-api-plugin-bisect-report:

Latest report
-------------

.. http:get:: /plugin/pluginbisect/report

   **DecaPrint exclusive**

   Returns the most recent JSON report.

   :statuscode 200: Report JSON with ``schema_version``, ``outcome``, ``culprit``,
      ``suspects``, ``rounds``, ``original_disabled``, ``restored`` and
      ``octoprint_version``.
   :statuscode 403: Missing permission.
   :statuscode 404: No report exists.

.. http:get:: /plugin/pluginbisect/report/download

   **DecaPrint exclusive**

   Downloads the most recent report as an ``application/json`` attachment. The filename is
   derived on the server from the newest report file in the data folder; no client input
   selects the path.

   :statuscode 200: Report file bytes with ``Content-Disposition: attachment``.
   :statuscode 403: Missing permission.
   :statuscode 404: No report exists.
