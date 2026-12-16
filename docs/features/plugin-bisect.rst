.. _sec-features-plugin-bisect:

===================
Plugin bisect mode
===================

.. versionadded:: 2.0.4

Plugin bisect is a diagnostic mode that narrows down a problem caused by third-party
plugins. Each round disables roughly half of the currently enabled non-bundled plugins,
you restart OctoPrint and check whether the problem is gone, and the suspect set shrinks
until one plugin is confirmed as the culprit or the result is inconclusive.

Normal rounds never edit ``plugins._disabled``. The active round's disabled suspect list
is applied in memory at startup from a session file in the data folder, so the original
configuration remains intact even if OctoPrint is interrupted or loses power. Deleting or
finishing the session restores the original plugin set at the next start.

.. note::

   Plugin bisect only disables third-party plugins that are currently enabled, compatible,
   not blocklisted and not already disabled. Bundled plugins are never part of a session.

How a session works
===================

1. Start a session with the wizard in :guilabel:`Settings` → :guilabel:`Plugin Bisect` or
   with the command line (OctoPrint must be stopped for the CLI).
2. Restart OctoPrint so the test plugin selection is loaded.
3. Reproduce the problem and answer whether it is **gone** (``good``) or **still occurs**
   (``bad``).
4. Continue with the next round, or read the verdict when the session finishes.

Before a session starts, OctoPrint records the exact original ``plugins._disabled`` list
and the inventory of installed third-party plugins. A round is only valid after a normal
startup with completed initialization. A round booted in :ref:`safe mode
<sec-features-safemode>`, after an incomplete startup, or while a print is active outside
the wizard is refused.

Round algorithm
===============

Suspects are sorted by plugin identifier. In a split round the first half is disabled and
the other half stays enabled; all other originally enabled third-party plugins stay
enabled as well.

* **Problem gone** (``good``): the culprit is in the disabled half, so that half becomes
  the new suspect set. If the disabled half contained only one plugin, that round already
  tested disabling only that plugin and confirms it as the culprit immediately.
* **Problem still occurs** (``bad``): the culprit is in the enabled half, which becomes
  the new suspect set.
* When one suspect remains after a bad result, or there was only one suspect from the
  start, a **confirmation round** disables only that suspect with every other originally
  enabled third-party plugin re-enabled. A good result confirms it as the culprit; a bad
  result ends inconclusive.

With ``n`` enabled third-party plugins the worst case is about
``ceil(log2(n)) + 1`` rounds. Zero eligible third-party plugins cannot start a session.

.. note::

   The algorithm assumes a single culprit. Multiple interacting plugins, a problem not
   caused by any third-party plugin, or inconsistent answers end in an **inconclusive**
   verdict with no culprit named.

Safe mode, failed startups and outside changes
==============================================

* Starting a session while OctoPrint is in safe mode, is configured to start in safe mode
  (``server.startOnceInSafeMode``) or has a pending incomplete-startup safe mode flag
  (``.incomplete_startup``) is refused.
* A round that boots in safe mode or whose startup did not complete normally is invalid.
  Its result cannot be recorded. Restart OctoPrint normally or abort the session.
* If ``plugins._disabled`` differs from the session snapshot or the installed third-party
  plugin inventory changes while a session is active, the session is marked **tainted**.
  Result recording is blocked. Abort the session to restore the session-start
  ``plugins._disabled`` snapshot and write an aborted report; newly installed plugins stay
  installed. No silent rebase is attempted.

Restart and reporting
=====================

A verdict or abort writes a timestamped JSON report to ``<data>/plugin_bisect/``
(``report-YYYYMMDD-HHMMSS.json`` in UTC, with a numeric suffix if needed) and prunes older
matching reports so the newest 10 are kept. Reports contain the schema version, outcome,
culprit, suspect inventory, rounds with boot and result validity, the original
``plugins._disabled`` snapshot, the restored flag and the OctoPrint version. They contain
no secrets and no absolute filesystem paths. The report of a finished or aborted session
is downloadable as an attachment from the wizard or ``GET /plugin/pluginbisect/report/download``.

The session file is cleared at verdict or abort. The running server may still have the
last round's plugin overlay loaded in memory until it is restarted, so the wizard and CLI
tell you to restart OctoPrint to return to the original plugin set.

The wizard shows a restart button only when ``server.commands.serverRestartCommand`` is
configured and the user holds the ``SYSTEM`` permission. Otherwise it shows manual restart
instructions. The restart action reuses the existing core system command endpoint.

Print guard
===========

The wizard refuses to start a session while a print is active or paused (HTTP 409) and
disables its Start and restart actions while the printer is busy. The CLI only operates
while OctoPrint is stopped, which also guarantees no print is active.

.. _sec-features-plugin-bisect-cli:

Command line usage
==================

**DecaPrint exclusive**

The top-level command group ``octoprint plugin-bisect`` lives outside ``octoprint plugins``
and initializes only settings. It never imports third-party plugin code, so it also works
when a broken plugin prevents the server or the plugin subsystem from starting.

The CLI refuses to operate while OctoPrint appears to be running. It checks the server's
runtime lock (``<data>/plugin_bisect/server.lock``, independent of the configured host and
port) and probes the configured server address as a fallback. Stop OctoPrint first.

Subcommands:

``octoprint plugin-bisect start``
   Check that OctoPrint is stopped, that no session is active and that at least one
   eligible third-party plugin exists, then create the session and first round. Prints the
   plugins disabled and kept enabled for the test and the next steps.

``octoprint plugin-bisect status``
   Show the active session and current round, the boot record and validity, safe mode
   evidence, drift/taint state and the most recent report summary, plus the recommended
   next step.

``octoprint plugin-bisect result good|bad``
   Record the answer for the current round (``good`` means the problem is gone). Refused
   with a non-zero exit code when there is no session, the round has not been booted with
   its overlay, it booted in safe mode or did not complete startup, or the session is
   tainted. Prints the verdict and report on the final round, otherwise the next round and
   restart instructions.

``octoprint plugin-bisect abort``
   End the active session, restore the session-start ``plugins._disabled`` snapshot if it
   drifted, write an aborted report, clear the session and print restart instructions.

Exit codes are ``0`` on success and non-zero for refusals, invalid states or a missing
session; bad arguments use Click's usual exit code ``2``. Example offline flow:

.. code-block:: none

   $ octoprint plugin-bisect start
   $ # start OctoPrint, reproduce the problem, stop OctoPrint
   $ octoprint plugin-bisect result bad
   $ # start OctoPrint, reproduce again, stop OctoPrint
   $ octoprint plugin-bisect result good

Recovery if OctoPrint fails to come back
========================================

A bad third-party plugin can prevent the server from starting. A failed startup leaves
the ``.incomplete_startup`` flag, which makes the next start enter safe mode and makes the
current bisect round invalid. Normal bisect rounds never changed your configuration, so
you can always recover from the command line:

1. Stop the OctoPrint service or process if it is still starting. The runtime lock is
   released when the process exits.
2. Run ``octoprint plugin-bisect status`` to inspect the active session and its boot
   record.
3. Run ``octoprint plugin-bisect abort``. This restores the session-start
   ``plugins._disabled`` snapshot (if it drifted), writes an aborted report and clears the
   session file.
4. Start OctoPrint normally. It will load the original plugin set and you can disable the
   suspect plugin in the Plugin Manager or from safe mode.

If the session file itself is corrupt, ``octoprint plugin-bisect abort`` discards it after
printing a warning (and ``status`` reports the corruption with a non-zero exit code).
Because normal rounds never write ``plugins._disabled``, the original configuration stays
intact; check it manually if the session had previously been tainted by outside changes.
After an incomplete startup, OctoPrint also starts in safe mode, where the Plugin Manager
remains available to disable or uninstall the culprit.

.. _sec-features-plugin-bisect-api:

REST API (bundled ``pluginbisect`` plugin)
==========================================

**DecaPrint exclusive**

The bundled ``pluginbisect`` plugin stays loaded in safe mode, so the wizard and API
remain reachable for recovery. All routes require the admin-only
``PLUGIN_PLUGINBISECT_MANAGE`` permission (key ``PLUGIN_PLUGINBISECT_MANAGE``, role
``plugin_pluginbisect_manage``, default group ``admins``) and are CSRF protected for
state-changing methods (POST). Unauthenticated or non-authorized callers receive HTTP 403.

``GET /plugin/pluginbisect/session``
   Returns the active session and current round, validity flags (safe mode, incomplete
   boot, taint, not yet booted), candidate count and candidate list, current print flags,
   safe mode state, whether a restart command is configured and the most recent report
   summary.

``POST /plugin/pluginbisect/session``
   Start a session. Returns HTTP 409 when a print is active or paused, safe mode is active
   or pending, a session already exists, the session state is corrupt, or fewer than one
   candidate exists. Returns 200 with the same status payload as ``GET /session``.

``POST /plugin/pluginbisect/session/result``
   Body must be a JSON object with only a ``result`` field whose value is ``"good"`` or
   ``"bad"``; anything else returns HTTP 400. Returns HTTP 409 when there is no active
   session, the session is tainted, or the current round is not valid (not booted, booted
   in safe mode, incomplete startup, already recorded). A non-final result returns the
   next round and status; a final result includes ``finished``, ``outcome``
   (``culprit``/``inconclusive``), ``culprit``, ``inconclusive_reason``, ``restored``,
   ``report_filename`` and the updated status.

``POST /plugin/pluginbisect/session/abort``
   Abort and restore the original ``plugins._disabled`` snapshot when the session drifted,
   write an aborted report and clear the session. Returns HTTP 409 when there is no active
   session.

``GET /plugin/pluginbisect/report``
   Returns the full latest report JSON, or HTTP 404 when no report exists.

``GET /plugin/pluginbisect/report/download``
   Returns the latest report as an authenticated ``application/json`` attachment. The
   filename is derived on the server from the newest report in the data folder; no
   user-supplied filename is accepted and traversal paths cannot select another file.
   Returns HTTP 404 when no report exists.

See :ref:`sec-bundledplugins-pluginbisect` for the plugin summary and
:ref:`sec-api-plugin-bisect` for the endpoint reference.
