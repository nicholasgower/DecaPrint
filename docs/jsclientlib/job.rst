.. _sec-jsclientlib-job:

.. js:module:: OctoPrintClient.job

``OctoPrintClient.job``
-----------------------

.. js:function:: get(opts)

   Retrieves information about the current job.

   See :ref:`Retrieve information about the current job <sec-api-job-information>` for details.

   :param object opts: Additional options for the request
   :returns Promise: A `jQuery Promise <http://api.jquery.com/Types/#Promise>`_ for the request's response

.. js:function:: start(opts)

   Starts the current job.

   See :ref:`Issue a job command <sec-api-jobs-command>` for details.

   :param object opts: Additional options for the request
   :returns Promise: A `jQuery Promise <http://api.jquery.com/Types/#Promise>`_ for the request's response

.. js:function:: cancel(opts)

   Cancels the current job.

   See :ref:`Issue a job command <sec-api-jobs-command>` for details.

   :param object opts: Additional options for the request
   :returns Promise: A `jQuery Promise <http://api.jquery.com/Types/#Promise>`_ for the request's response

.. js:function:: restart(opts)

   Restarts the current job. This is equivalent to cancelling and immediately restarting
   the job.

   **Example:**

   .. code-block:: javascript

      OctoPrint.job.restart();

      // the above is a shorthand for:

      OctoPrint.job.cancel()
          .done(function(response) {
              OctoPrint.job.start();
          });

   See :ref:`Issue a job command <sec-api-jobs-command>` for details.

   :param object opts: Additional options for the request
   :returns Promise: A `jQuery Promise <http://api.jquery.com/Types/#Promise>`_ for the request's response

.. js:function:: pause(opts)

   Pauses the current job if it's running, does nothing if it's already paused.

   See :ref:`Issue a job command <sec-api-jobs-command>` for details.

   :param object opts: Additional options for the request
   :returns Promise: A `jQuery Promise <http://api.jquery.com/Types/#Promise>`_ for the request's response

.. js:function:: resume(opts)

   Resumes the current job if it's currently paused, does nothing if it's running.

   See :ref:`Issue a job command <sec-api-jobs-command>` for details.

   :param object opts: Additional options for the request
   :returns Promise: A `jQuery Promise <http://api.jquery.com/Types/#Promise>`_ for the request's response

.. js:function:: togglePause(opts)

   Resumes a paused and pauses a running job.

   See :ref:`Issue a job command <sec-api-jobs-command>` for details.

   :param object opts: Additional options for the request
   :returns Promise: A `jQuery Promise <http://api.jquery.com/Types/#Promise>`_ for the request's response

.. js:function:: getResumeInfo(opts)

   **DecaPrint exclusive**

   Retrieves the resume information of the last interrupted job, including a generated
   but not yet sent resume preamble.

   See :ref:`Retrieve resume information <sec-api-job-resume-info>` for details.

   :param object opts: Additional options for the request
   :returns Promise: A `jQuery Promise <http://api.jquery.com/Types/#Promise>`_ for the request's response

.. js:function:: previewResume(line, opts)

   **DecaPrint exclusive**

   Retrieves the resume information for a different g-code line.

   See :ref:`Retrieve resume information <sec-api-job-resume-info>` for details.

   :param integer line: The 1-based g-code line to preview
   :param object opts: Additional options for the request
   :returns Promise: A `jQuery Promise <http://api.jquery.com/Types/#Promise>`_ for the request's response

.. js:function:: resumeFromLine(parameters, opts)

   **DecaPrint exclusive**

   Resumes the last interrupted job from a g-code line. ``parameters`` has to contain
   ``confirm: true`` and may contain ``line`` and a reviewed ``preamble``.

   Resuming sends g-code (homing, moves, temperature and extrusion commands) and
   therefore requires the ``PRINT`` **and** ``CONTROL`` permissions.

   See :ref:`Resume the job from a g-code line <sec-api-job-resume-start>` for details.

   :param object parameters: The resume parameters
   :param object opts: Additional options for the request
   :returns Promise: A `jQuery Promise <http://api.jquery.com/Types/#Promise>`_ for the request's response
