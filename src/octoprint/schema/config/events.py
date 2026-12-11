__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2022 The OctoPrint Project - Released under terms of the AGPLv3 License"

from enum import Enum

from octoprint.schema import BaseModel


class SubscriptionTypeEnum(str, Enum):
    system = "system"
    gcode = "gcode"


class EventSubscription(BaseModel):
    event: str
    """The event to subscribe to."""

    name: str | None = None
    """The event name to show on the UI."""

    command: str
    """The command to execute when the event is triggered, either a GCODE or a system command."""

    type: SubscriptionTypeEnum
    """The type of the command."""

    enabled: bool = True
    """Whether the event subscription should be enabled."""

    debug: bool = False
    """If set to ``true``, OctoPrint will log the command after performing all placeholder replacements."""

    printer_id: str | None = None
    """
    Id of the printer this subscription applies to. ``null`` means the default printer for
    ``gcode`` subscriptions bound to it, and all printers' triggers are de-duplicated for
    ``system`` subscriptions (see ``octoprint.events.CommandTrigger``).
    """


class EventsConfig(BaseModel):
    enabled: bool = True
    """Whether event subscriptions should be enabled or not."""

    subscriptions: list[EventSubscription] = []
    """A list of event subscriptions."""
