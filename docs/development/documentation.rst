.. _sec-development-documentation:

#############
Documentation
#############

This page describes the documentation conventions DecaPrint follows where it differs
from OctoPrint.

.. _sec-development-documentation-decaprint-exclusive:

DecaPrint-exclusive API features
================================

DecaPrint is a drop-in replacement for OctoPrint and keeps OctoPrint's API and plugin
API compatible. Features that exist only in DecaPrint are additions on top of that
contract, and a reader has to be able to tell them apart from what OctoPrint also
offers.

Every API feature that DecaPrint adds and OctoPrint does not have is labeled
**DecaPrint exclusive** in the documentation. The label is bold and always reads
exactly ``DecaPrint exclusive``.

The convention covers the documented API surface:

* REST API endpoints, parameters, response fields and status codes
  (``docs/api/``);
* the JavaScript client library (``docs/jsclientlib/``);
* events (``docs/events/``) as well as plugin hooks, mixin methods and control
  properties (``docs/plugins/``), including additions to existing OctoPrint APIs;
* plugin API methods and classes documented through autodoc or referenced from the
  feature pages in ``docs/features/``.

Configuration options, UI features and behaviour that no client or plugin calls do not
get the label, even when OctoPrint has no equivalent.

Placement
---------

* A new endpoint, section, event, hook, callback or method: the label on its own line
  as the first paragraph of its description.
* A new parameter, data-model field or option added to an existing OctoPrint API: the
  label at the start of its description.
* A new object added to a data model labels the object itself; its nested fields belong
  to that labeled object and do not repeat the label.
* A status code that only exists for a feature documented in its own labeled section
  does not repeat the label.

Use the one label everywhere. Variants such as "DecaPrint only", "non-standard" or
"extension" are not used, so that a search for ``DecaPrint exclusive`` finds every
addition.

.. rubric:: Examples

A new endpoint:

.. code-block:: rst

   .. http:get:: /api/example

      **DecaPrint exclusive**

      Returns ...

A new section of its own:

.. code-block:: rst

   Example uploads
   ---------------

   **DecaPrint exclusive**

   Example uploads store ...

A field added to an existing data model:

.. code-block:: rst

   * - ``example``
     - 0..1
     - Boolean
     - **DecaPrint exclusive**. Whether ...

A parameter added to an existing endpoint:

.. code-block:: rst

   :param bool example: **DecaPrint exclusive**. Whether ...

A new event or hook:

.. code-block:: rst

   ExampleEvent
      **DecaPrint exclusive**

      Fired when ...

Add the label in the same change that adds the API. A pull request that is still open
when the convention changes gets the label in its own documentation too, so the rule
holds for everything that has not merged yet.
