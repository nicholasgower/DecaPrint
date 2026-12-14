.. _sec-plugins-compatibility:

OctoPrint and DecaPrint
=======================

OctoPrint and DecaPrint are distributed as the same Python distribution, use the same
``octoprint`` import package and the same ``octoprint.plugin`` entry point, and share one
plugin API. A plugin written for OctoPrint runs unmodified on DecaPrint, and a plugin
written for DecaPrint keeps running when the installation is switched back to OctoPrint.
DecaPrint only adds to that API: nothing a plugin can depend on is removed, renamed or
changed incompatibly, not even with a deprecation period.

Most plugins need nothing from this page. It matters when a plugin should offer a feature
that only one of the two has, or should present itself differently depending on which one
it runs on.

.. _sec-plugins-compatibility-detecting:

Detecting DecaPrint
-------------------

**DecaPrint exclusive**

DecaPrint sets ``octoprint.__decaprint__`` to ``True``. Upstream OctoPrint does not define
the attribute at all, so read it with a default instead of importing it:

.. code-block:: python

   import octoprint

   def is_decaprint():
       return bool(getattr(octoprint, "__decaprint__", False))

Never write ``from octoprint import __decaprint__``: that import fails on upstream
OctoPrint and takes the plugin module down with it.

.. note::

   Do not derive the fork from ``octoprint.__version__`` or ``octoprint.__display_version__``,
   and do not parse the ``text`` field of :ref:`/api/version <sec-api-version>`. Both
   installations answer ``OctoPrint <version>`` there, so that clients and scripts which
   probe for OctoPrint keep working against DecaPrint. ``__decaprint__`` is the only
   server-side marker.

.. _sec-plugins-compatibility-feature-detection:

Checking for the feature, not the fork
--------------------------------------

The marker answers a coarse question. When the difference is a single API that DecaPrint
added, test for that API and leave ``__decaprint__`` alone. The plugin then reads as what
it actually depends on, and keeps working if the feature is ever backported.

For example, :meth:`octoprint.settings.Settings.validateScript` exists only in DecaPrint:

.. code-block:: python

   import octoprint.settings

   def validate_snippet(name, script, context):
       settings = octoprint.settings.settings()
       validate = getattr(settings, "validateScript", None)
       if validate is None:
           # upstream OctoPrint, which has no such check
           return None
       return validate("snippets", name, script=script, context=context)

Use ``__decaprint__`` when the fork as a whole decides what the plugin offers, such as a
button that switches the installation to the other source, or a notice that only makes
sense on one of them.

.. _sec-plugins-compatibility-frontend:

The web interface is not told which fork it talks to
----------------------------------------------------

The browser receives no fork marker. The ``connected`` payload of the
:ref:`push socket <sec-api-push-datamodel-connected>` carries the version, branch and
plugin list, and :ref:`/api/version <sec-api-version>` answers with an
``OctoPrint``-prefixed text, but neither identifies the fork.

Decide on the server and hand the result to the frontend. The usual ways are to return no
template or asset on the fork where it does not apply, since :func:`~octoprint.plugin.TemplatePlugin.get_template_configs`
and :func:`~octoprint.plugin.AssetPlugin.get_assets` may return nothing; to render a flag
into the template through :func:`~octoprint.plugin.TemplatePlugin.get_template_vars`; or to
answer it from a :ref:`Simple API <sec-plugins-mixins-simpleapiplugin>` endpoint.

.. _sec-plugins-compatibility-packaging:

Packaging one distribution for both
-----------------------------------

- Keep the ``octoprint.plugin`` entry point and the basedir ``plugins`` folder. Both forks
  discover plugins the same way.
- Do not require a distribution called DecaPrint. Both forks install as ``octoprint``, so a
  dependency on it cannot distinguish them.
- Publish one package with one plugin identifier. Two distributions carrying the same
  identifier collide in the Plugin Manager.
- Stay on the documented plugin API. Private modules such as ``octoprint.server`` are
  internal on both forks and may change without notice.

.. _sec-plugins-compatibility-testing:

Testing both directions
-----------------------

Load the plugin once on each fork and check that the fork-specific parts appear and
disappear as intended: a plugin that works on OctoPrint must still enable after switching
to DecaPrint, and the DecaPrint-only path has to go away again after switching back.

The bundled :ref:`Software Update plugin <sec-bundledplugins-softwareupdate-switching>` can
switch an installation between the two sources. The switch replaces the installed
distribution and keeps the configuration, plugins and printer profiles.

.. _sec-plugins-compatibility-documenting:

Documenting a DecaPrint-only feature
------------------------------------

If the plugin uses or offers something only DecaPrint has, label it **DecaPrint exclusive**
in the plugin's own documentation, as described in
:ref:`sec-development-documentation-decaprint-exclusive`. Readers have to be able to tell
what also works on OctoPrint, and the label is what makes that searchable.
