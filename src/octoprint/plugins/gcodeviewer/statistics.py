"""
Server side layer statistics for the GCODE viewer.

The viewer itself has to parse and keep the whole file in memory in order to
render it, which is why it refuses to do so for files above a configurable
size threshold. The statistics shown for such files (total print time, layer
count, per layer print times and the current layer) are calculated here
instead, by doing a single streaming pass over the file without retaining any
geometry data.
"""

__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2026 The OctoPrint Project - Released under terms of the AGPLv3 License"

from octoprint.util.gcodeInterpreter import GcodeInterpreter


def compute_layer_statistics(
    path,
    speedx=6000,
    speedy=6000,
    offsets=None,
    max_extruders=10,
    g90_extruder=False,
    bed_z=0.0,
):
    """
    Calculates layer statistics for the GCODE file at ``path``.

    Arguments:
        path (str): Path to the GCODE file on disk.
        speedx (float): Speed of the X axis in mm/min, used for the time estimation.
        speedy (float): Speed of the Y axis in mm/min, used for the time estimation.
        offsets (list): Per tool offsets as ``(x, y)`` tuples.
        max_extruders (int): Maximum number of extruders to consider.
        g90_extruder (bool): Whether ``G90``/``G91`` also influence the extruder mode.
        bed_z (float): The bed's Z offset.

    Returns:
        dict: A dictionary with ``totalPrintTime`` (in seconds), ``layerCount``
            and ``layers``. Each layer entry contains its 1-based ``number``,
            its ``z`` height, the estimated ``printTime`` in seconds, the
            ``cumulativePrintTime`` up to and including this layer and the
            ``filepos`` (byte offset) at which the layer starts in the file.
    """

    interpreter = GcodeInterpreter(incl_layers=True)
    interpreter.load(
        path,
        speedx=speedx,
        speedy=speedy,
        offsets=offsets,
        max_extruders=max_extruders,
        g90_extruder=g90_extruder,
        bed_z=bed_z,
    )

    layers = []
    cumulative_print_time = 0.0
    for layer in interpreter.layers:
        # the interpreter tracks layer times in minutes, like total_time
        print_time = round(layer["time"] * 60.0, 3)
        cumulative_print_time = round(cumulative_print_time + print_time, 3)
        layers.append(
            {
                "number": layer["num"],
                "z": layer["z"],
                "printTime": print_time,
                "cumulativePrintTime": cumulative_print_time,
                "filepos": layer["filepos"],
            }
        )

    return {
        "totalPrintTime": round(interpreter.totalMoveTimeMinute * 60.0, 3),
        "layerCount": len(layers),
        "layers": layers,
    }
