.. _sec-configuration-cli:

CLI
===

.. versionadded:: 1.3.0

OctoPrint provides a basic command line interface for manipulation of :ref:`config.yaml <sec-configuration-config_yaml>`:

.. code-block::

   $ octoprint config --help
   Usage: octoprint config [OPTIONS] COMMAND [ARGS]...

     Basic config manipulation.

   Options:
     --help  Show this message and exit.

   Commands:
     append_value  Appends value to list behind config path.
     effective     Retrieves the full effective config.
     get           Retrieves value from config path.
     insert_value  Inserts value at index of list behind config key.
     remove        Removes a config path.
     remove_value  Removes value from list at config path.
     secrets       Reports secret references and whether they resolve.
     set           Sets a config path to the provided value.

.. code-block::

   $ octoprint config append_value --help
   Usage: octoprint config append_value [OPTIONS] PATH VALUE

     Appends value to list behind config path.

   Options:
     --json
     --help  Show this message and exit.

.. code-block::

   $ octoprint config effective --help
   Usage: octoprint config effective [OPTIONS]

     Retrieves the full effective config.

   Options:
     --json  Output value formatted as JSON
     --yaml  Output value formatted as YAML
     --raw   Output value as raw string representation
     --help  Show this message and exit.

.. code-block::

   $ octoprint config get --help
   Usage: octoprint config get [OPTIONS] PATH

     Retrieves value from config path.

   Options:
     --json  Output value formatted as JSON
     --yaml  Output value formatted as YAML
     --raw   Output value as raw string representation
     --help  Show this message and exit.

.. code-block::

   $ octoprint config insert_value --help
   Usage: octoprint config insert_value [OPTIONS] PATH INDEX VALUE

     Inserts value at index of list behind config key.

   Options:
     --json
     --help  Show this message and exit.

.. code-block::

   $ octoprint config remove --help
   Usage: octoprint config remove [OPTIONS] PATH

     Removes a config path.

   Options:
     --help  Show this message and exit.

.. code-block::

   $ octoprint config remove_value --help
   Usage: octoprint config remove_value [OPTIONS] PATH VALUE

     Removes value from list at config path.

   Options:
     --json
     --help  Show this message and exit.

.. code-block::

   $ octoprint config secrets --help
   Usage: octoprint config secrets [OPTIONS] [PATH]

     Reports secret references and whether they resolve, without printing a value.

     Scans config.yaml and any configured overlay for ${secret:NAME} references,
     plus ${NAME} when secrets.implicitReferences is enabled. A PATH argument limits
     the report to that settings subtree. The command exits with a non-zero status
     when a reference cannot be resolved.

   Options:
     --help  Show this message and exit.

Plugin bisect commands
----------------------

**DecaPrint exclusive**

``octoprint plugin-bisect`` provides offline diagnostic commands that work without
importing third-party plugin code: ``start``, ``status``, ``result good|bad`` and
``abort``. They refuse to operate while OctoPrint is running. See
:ref:`sec-features-plugin-bisect-cli` for the round semantics, exit codes and recovery
procedure.

The ``get`` command prints a value that resolves from a
:ref:`secret reference <sec-configuration-config_yaml-secrets>` as ``<secret>``, never
as the resolved value. ``effective`` shows the layered configuration as stored, with
each reference as written, so it contains no resolved value either. ``append_value``,
``insert_value`` and ``remove_value`` edit the stored list layer, so they keep a
``${secret:NAME}`` reference in ``config.yaml`` instead of writing its resolved value.
Bare ``${NAME}`` references are only resolved and reported when
``secrets.implicitReferences`` is enabled; otherwise they stay literal.

.. code-block::

   $ octoprint config set --help
   Usage: octoprint config set [OPTIONS] PATH VALUE

     Sets a config path to the provided value.

   Options:
     --bool   Interpret value as bool
     --float  Interpret value as float
     --int    Interpret value as int
     --json   Parse value from json
     --help   Show this message and exit.
