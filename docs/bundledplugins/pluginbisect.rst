.. _sec-bundledplugins-pluginbisect:

=============
Plugin Bisect
=============

.. versionadded:: 2.0.4

The bundled Plugin Bisect plugin adds a :guilabel:`Plugin Bisect` tab to the Settings
dialog and the ``/plugin/pluginbisect/`` REST API used by the wizard. The diagnostic
session engine itself lives in the core package outside the plugin system, so the
``octoprint plugin-bisect`` CLI keeps working even when a broken third-party plugin
prevents the plugin system from starting.

The plugin stays loaded in safe mode, so the wizard and its report download remain
reachable for recovery. All routes require the admin-only
``PLUGIN_PLUGINBISECT_MANAGE`` permission and state-changing requests are CSRF protected.

See :ref:`sec-features-plugin-bisect` for the round semantics, CLI usage, recovery guide,
limitations and the full REST API description.
