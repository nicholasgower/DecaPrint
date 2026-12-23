.. _sec-api-jobs:

**************
Job operations
**************

.. versionchanged:: 2.0.0

   API versioning

Use these operations to query the currently selected file and start/cancel/restart/pause the
actual print job.

.. _sec-api-jobs-command:

Issue a job command
===================

.. http:post:: /api/job

   Job commands allow starting, pausing and cancelling print jobs. Available commands are:

   start
     Starts the print of the currently selected file. For selecting a file, see :ref:`Issue a file command <sec-api-fileops-filecommand>`.
     If a print job is already active, a :http:statuscode:`409` will be returned.

     **DecaPrint exclusive**. If the selected file failed the completeness check (its tail contains none of
     the configured end-of-file markers and no known slicer footer, see
     :ref:`the files configuration <sec-configuration-config_yaml-files>`),
     a :http:statuscode:`409` with the incomplete-file description is returned and
     nothing is started. Pass ``"force": true`` along with the command to start it
     anyway. An ``unverifiable`` file never blocks.

     The error description is the stable string
     ``The selected file appears to be incomplete and may stop mid-print. Start it anyway with force=true.``

     .. note::

        **DecaPrint exclusive**. The completeness check is enabled by default
        (``files.completenessCheck: true`` with ``files.endOfFileMarkers: ["M2", "M30", "M84"]``).
        This is a behavior change for existing API clients and test fixtures that start
        G-code files without one of those markers or a PrusaSlicer, SuperSlicer or OrcaSlicer footer: they now receive the :http:statuscode:`409`
        above instead of a :http:statuscode:`204`. To migrate, either emit one of the
        configured markers at the end of the file (for example ``M84`` in the slicer's end
        script), configure ``files.endOfFileMarkers`` to match the commands your slicer
        actually emits, or disable the gate with ``files.completenessCheck: false``.
        Selecting a file without printing it is never blocked.

   cancel
     Cancels the current print job.  If no print job is active (either paused or printing), a :http:statuscode:`409`
     will be returned.

   restart
     Restart the print of the currently selected file from the beginning. There must be an active print job for this to work
     and the print job must currently be paused. If either is not the case, a :http:statuscode:`409` will be returned.

     Equivalent to issuing a ``cancel`` command while paused, directly followed by a ``start`` command.

   pause
     Pauses/resumes/toggles the current print job. Accepts one optional additional parameter ``action``
     specifying which action to take. Valid values for this parameter are:

     pause
         Pauses the current job if it's printing, does nothing if it's already paused.
     resume
         Resumes the current job if it's paused, does nothing if it's printing.
     toggle
         Toggles the pause state of the job, pausing it if it's printing and resuming it if it's currently paused.

     In order to stay backwards compatible to earlier iterations of this API, the default
     action to take if no ``action`` parameter is supplied is to toggle the print job status.

     If no print job is active (either paused or printing), a :http:statuscode:`409` will be returned.

     .. note::

        While the approach to implement pause/resume/toggle behaviour through sub commands via the ``action``
        parameter instead of having dedicated ``pause``, ``resume`` and ``toggle`` commands seems clumsy, this path
        was chosen to have the API stay backwards compatible to prior versions which only offered the toggle
        behaviour under the ``pause`` command.

   Upon success, a status code of :http:statuscode:`204` and an empty body is returned.

   Requires the ``PRINT`` permission.

   **Example Start Request**

   .. sourcecode:: http

      POST /api/job HTTP/1.1
      Host: example.com
      Content-Type: application/json
      Authorization: Bearer abcdef...

      {
        "command": "start"
      }

   .. sourcecode:: http

      HTTP/1.1 204 No Content

   **Example Cancel Request**

   .. sourcecode:: http

      POST /api/job HTTP/1.1
      Host: example.com
      Content-Type: application/json
      Authorization: Bearer abcdef...

      {
        "command": "cancel"
      }

   .. sourcecode:: http

      HTTP/1.1 204 No Content

   **Example Restart Request**

   .. sourcecode:: http

      POST /api/job HTTP/1.1
      Host: example.com
      Content-Type: application/json
      Authorization: Bearer abcdef...

      {
        "command": "restart"
      }

   .. sourcecode:: http

      HTTP/1.1 204 No Content

   **Example Pause Request**

   .. sourcecode:: http

      POST /api/job HTTP/1.1
      Host: example.com
      Content-Type: application/json
      Authorization: Bearer abcdef...

      {
        "command": "pause",
        "action": "pause"
      }

   .. sourcecode:: http

      HTTP/1.1 204 No Content

   **Example Resume Request**

   .. sourcecode:: http

      POST /api/job HTTP/1.1
      Host: example.com
      Content-Type: application/json
      Authorization: Bearer abcdef...

      {
        "command": "pause",
        "action": "resume"
      }

   .. sourcecode:: http

      HTTP/1.1 204 No Content

   **Example Pause Toggle Request**

   .. sourcecode:: http

      POST /api/job HTTP/1.1
      Host: example.com
      Content-Type: application/json
      Authorization: Bearer abcdef...

      {
        "command": "pause",
        "action": "toggle"
      }

   .. sourcecode:: http

      HTTP/1.1 204 No Content

   :json string command: The command to issue, either ``start``, ``restart``, ``pause`` or ``cancel``
   :json boolean force:  **DecaPrint exclusive**. Only for ``start``: start the file even if the completeness check reported it as incomplete
   :statuscode 204:      No error
   :statuscode 409:      If the printer is not operational or the current print job state does not match the preconditions
                         for the command.

.. _sec-api-job-information:

Retrieve information about the current job
==========================================

**DecaPrint exclusive**. ``progress.completion`` is the percentage clients should display to users. It may be
derived from the position in the file (``progress.source`` is ``file``), supplied by the
printer/connector (``printer``) or supplied by a plugin
(``plugin:<identifier>``). Connectors that do not report a source are treated as
``file`` unless they explicitly report ``printer``. ``source`` is ``null`` when no
source is known, including when the server sets completion itself (for example to 100
on job done). ``progress.filepos`` always remains the raw position in the printed file
and is only suitable for file-relative work (such as positioning the G-code viewer); it
may not agree with ``completion`` when the source is not ``file``. See also
:ref:`Job progress <sec-api-datamodel-printer-progress>`.

.. note::

   **DecaPrint exclusive**. The ``job.id`` field is a random UUID4 that identifies the
   selected job within this server session. It is created when the job is selected,
   kept for the lifetime of that job (across pause, resume, reconnect and ``restart``)
   and replaced when the next job is selected, so two prints of the same file have
   different ids. It is session-scoped and not persisted across a server restart; a
   job selected or recovered after a restart gets a fresh id.

.. md-tab-set::

   .. md-tab-item:: API version 2.0.0+

      .. http:get:: /api/job

         Retrieve information about the current job (if there is one).
 
         Returns a :http:statuscode:`200` with a :ref:`sec-api-job-datamodel-response-pre-1_12` in the body.
 
         Requires the ``STATUS`` permission.
 
         **Example**
 
         .. sourcecode:: http
 
             GET /api/job HTTP/1.1
             Host: example.com
             Authorization: Bearer abcdef...
 
         .. sourcecode:: http
 
             HTTP/1.1 200 OK
             Content-Type: application/json
 
             {
               "job": {
                 "id": "6f1c3a1e-6a2e-4f7f-9d1e-2b8f9c0a4d61",
                 "file": {
                   "name": "whistle_v2.gcode",
                   "origin": "local",
                   "size": 1468987,
                   "date": 1378847754
                 },
                 "estimatedPrintTime": 8811,
                 "filament": {
                   "tool0": {
                     "length": 810,
                     "volume": 5.36
                   }
                 },
                 "user": "someone",
                 "validation": {"state": "ok", "markers": ["M84"]}
               },
               "progress": {
                 "completion": 0.2298468264184775,
                 "filepos": 337942,
                 "printTime": 276,
                 "printTimeLeft": 912,
                 "printTimeLeftOrigin": "linear",
                 "source": "file"
               },
               "state": "Printing"
             }

         :statuscode 200: No error

   .. md-tab-item:: API version pre 2.0.0

      .. http:get:: /api/job

         Retrieve information about the current job (if there is one).
 
         Returns a :http:statuscode:`200` with a :ref:`sec-api-job-datamodel-response-pre-1_12` in the body.
 
         Requires the ``STATUS`` permission.
 
         **Example**
 
         .. sourcecode:: http
 
             GET /api/job HTTP/1.1
             Host: example.com
             Authorization: Bearer abcdef...
 
         .. sourcecode:: http
 
             HTTP/1.1 200 OK
             Content-Type: application/json
 
             {
               "job": {
                 "id": "6f1c3a1e-6a2e-4f7f-9d1e-2b8f9c0a4d61",
                 "file": {
                   "name": "whistle_v2.gcode",
                   "origin": "local",
                   "size": 1468987,
                   "date": 1378847754
                 },
                 "estimatedPrintTime": 8811,
                 "lastPrintTime": null,
                 "filament": {
                   "tool0": {
                     "length": 810,
                     "volume": 5.36
                   }
                 },
                 "user": "someone"
               },
               "progress": {
                 "completion": 0.2298468264184775,
                 "filepos": 337942,
                 "printTime": 276,
                 "printTimeLeft": 912,
                 "printTimeLeftOrigin": "linear",
                 "source": "file"
               },
               "state": "Printing"
             }
 
         :statuscode 200: No error

.. _sec-api-job-resume:

Resume a job from a g-code line
===============================

**DecaPrint exclusive**

.. versionadded:: 2.0.0

   Resume information and the resume preamble

OctoPrint remembers the g-code line and machine state of the last interrupted job
(cancelled, failed or disconnected while printing). The resume information stays
available after the job left the ``printing`` state.

This feature is inherently unsafe: reading a g-code file from the middle skips all
previous moves, and the model may already be detached from the bed. It is therefore
split into a read-only preview endpoint and an explicit start endpoint that requires
``confirm: true``.

.. _sec-api-job-resume-info:

Retrieve resume information
---------------------------

.. http:get:: /api/job/resume

   Returns the resume information of the last interrupted job, including a generated
   (but not yet sent) resume preamble. Nothing is sent to the printer.

   The optional ``line`` query parameter previews resuming from a different g-code
   line. The recorded byte position is then recalculated for that line.

   :query line: Optional 1-based g-code line number to preview
   :statuscode 200: No error
   :statuscode 400: The ``line`` parameter is not a positive integer

   Requires the ``STATUS`` permission.

   The response contains ``available`` (whether resuming is currently safe),
   ``blockers`` (reasons why resuming is refused), ``warnings``, the ``job`` that was
   interrupted, ``line``, ``pos``, ``layer``, ``position``, temperatures, rates and the
   generated ``preamble``.

.. _sec-api-job-resume-start:

Resume the job from a g-code line
---------------------------------

.. http:post:: /api/job/resume

   Sends a reviewed resume preamble and continues the interrupted job from the given
   line. The job file is selected again if necessary.

   Requires the ``PRINT`` and ``CONTROL`` permissions and an operational printer that
   is neither printing nor paused. Resuming sends a user reviewable g-code preamble
   (homing, moves, temperature and extrusion commands), which is why ``CONTROL`` is
   required in addition to ``PRINT``. The printer must be homed and the machine position
   must be known, otherwise a :http:statuscode:`409` is returned. OctoPrint only knows
   about homing commands that it sent itself, so after reconnecting the printer must be
   homed through OctoPrint (or a homing command such as ``G28`` must have been sent
   through it) before resuming.

   :json string command: Must be ``start``
   :json boolean confirm: Must be ``true`` to acknowledge the resume limitations
   :json integer line: Optional 1-based g-code line to resume from, defaults to the recorded line
   :json array preamble: Optional list of g-code commands to send before resuming. When omitted, the generated preamble is used.
   :statuscode 200: The job was resumed, the used line, byte position and preamble are returned
   :statuscode 400: The request body is invalid
   :statuscode 409: The printer is not operational, busy, not homed, the position is unknown, the file changed or another safety check failed

   **Example Request**

   .. sourcecode:: http

      POST /api/job/resume HTTP/1.1
      Host: example.com
      Content-Type: application/json
      Authorization: Bearer abcdef...

      {
        "command": "start",
        "confirm": true,
        "line": 4210
      }

   .. sourcecode:: http

      HTTP/1.1 200 OK
      Content-Type: application/json

      {
        "line": 4210,
        "pos": 382110,
        "preamble": [ ... ]
      }

   .. warning::

      Resuming from a g-code line is inherently unsafe. The model may already be
      detached from the bed, the nozzle may collide with it, absolute extrusion or
      firmware offsets might not match, and OctoPrint cannot restore machine state that
      it never tracked (e.g. firmware home/probe offsets). The generated preamble is
      only a best effort and must be reviewed.

.. _sec-api-job-datamodel:

Data model
==========

.. _sec-api-job-datamodel-response:

Job information response
------------------------

.. pydantic-table:: octoprint.schema.api.job.ApiJobResponse

.. _sec-api-job-datamodel-response-pre-1_12:

Job information response (pre 2.0.0)
-------------------------------------

.. pydantic-table:: octoprint.schema.api.job.ApiJobResponse_pre_2_0_0
