__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2022 The OctoPrint Project - Released under terms of the AGPLv3 License"

from octoprint.schema import BaseModel

from .access_control import AccessControlConfig
from .api import ApiConfig
from .appearance import AppearanceConfig
from .controls import CustomControl, CustomControlContainer
from .devel import DevelConfig
from .estimation import EstimationConfig
from .events import EventsConfig
from .feature import FeatureConfig
from .files import FilesConfig
from .folder import FolderConfig
from .gcode_analysis import GcodeAnalysisConfig
from .plugins import PluginsConfig
from .printer_connection import PrinterConnectionConfig
from .printer_parameters import PrinterParametersConfig
from .printer_profiles import PrinterProfilesConfig
from .scripts import ScriptsConfig
from .secrets import SecretsConfig
from .server import ServerConfig
from .slicing import SlicingConfig
from .system import SystemConfig
from .temperature import TemperatureConfig
from .terminal import TerminalConfig
from .terminalfilters import DEFAULT_TERMINAL_FILTERS, TerminalFilterEntry
from .webcam import WebcamConfig


class Config(BaseModel):
    """The core configuration, read from ``config.yaml``.

    Any string value may be a secret reference instead of a literal:
    ``${secret:NAME}`` is always recognised, while a bare ``${NAME}`` is only
    resolved when ``secrets.implicitReferences`` is enabled. The name is looked up
    in the environment first and in ``secrets.yaml`` next to ``config.yaml`` second.
    A reference is resolved whenever the value is read, so the file keeps the
    reference and the resolved value never reaches the settings API. A reference
    that does not resolve is a startup error.

    See :ref:`sec-configuration-config_yaml-secrets`. Plugin settings may use the
    same syntax; the resolution happens in the settings chain, not per section.
    """

    accessControl: AccessControlConfig = AccessControlConfig()
    api: ApiConfig = ApiConfig()
    appearance: AppearanceConfig = AppearanceConfig()
    controls: list[CustomControl | CustomControlContainer] = []
    devel: DevelConfig = DevelConfig()
    estimation: EstimationConfig = EstimationConfig()
    events: EventsConfig = EventsConfig()
    feature: FeatureConfig = FeatureConfig()
    files: FilesConfig = FilesConfig()
    folder: FolderConfig = FolderConfig()
    gcodeAnalysis: GcodeAnalysisConfig = GcodeAnalysisConfig()
    plugins: PluginsConfig = PluginsConfig()
    printerConnection: PrinterConnectionConfig = PrinterConnectionConfig()
    printerParameters: PrinterParametersConfig = PrinterParametersConfig()
    printerProfiles: PrinterProfilesConfig = PrinterProfilesConfig()
    scripts: ScriptsConfig = ScriptsConfig()
    secrets: SecretsConfig = SecretsConfig()
    server: ServerConfig = ServerConfig()
    slicing: SlicingConfig = SlicingConfig()
    system: SystemConfig = SystemConfig()
    temperature: TemperatureConfig = TemperatureConfig()
    terminal: TerminalConfig = TerminalConfig()
    terminalFilters: list[TerminalFilterEntry] = DEFAULT_TERMINAL_FILTERS
    webcam: WebcamConfig = WebcamConfig()
