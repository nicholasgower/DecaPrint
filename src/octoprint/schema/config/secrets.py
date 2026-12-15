__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2026 The DecaPrint Project - Released under terms of the AGPLv3 License"

from octoprint.schema import BaseModel


class SecretsConfig(BaseModel):
    implicitReferences: bool = False
    """Whether a bare ``${NAME}`` without the ``secret:`` prefix is resolved as a
    secret reference.

    Off by default: configuration values such as system commands, G-code scripts and
    plugin settings can legitimately contain shell-style ``${NAME}`` text, and
    resolving it would change their meaning or fail startup when the variable does
    not exist. Use ``${secret:NAME}`` to reference a secret unambiguously. Enable this
    only if your configuration contains no literal ``${NAME}`` values, or escape a
    literal reference as ``$${NAME}``.
    """
