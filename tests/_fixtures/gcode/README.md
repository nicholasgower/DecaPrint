# G-code fixtures

Small, hand-written G-code programs used by the interpreter and analysis queue
tests. They are not slicer output and contain no third-party content.

| File | Covers |
| --- | --- |
| `simple_cube.gcode` | absolute positioning/extrusion, three `;LAYER:` layers, a square wall, `G28`, `M104`/`M140` |
| `relative_arcs.gcode` | `M83` relative extrusion, `G3`/`G2` semicircles, `G92 E0`, switching back to `M82` |
| `comments_and_metadata.gcode` | slicer comments, `;filament_diameter:`, `M73`/`M117`, `M218` tool offset, malformed lines |
| `volumetric_extrusion.gcode` | `M200 D` volumetric extrusion, a bare `M200`, a diameter change and `M200 D0` back to linear |

`slicers/` holds captured Cura output with its provenance; the parity test runs
both backends over it as well. `OCTOPRINT_GCODE_CORPUS` adds an uncommitted
directory of real files to that comparison.
