# Captured slicer output

Real G-code written by a slicer, used by `tests/util/test_gcode_native.py` to
compare the native backend against the Python interpreter on output users
actually upload. Each file was generated from the same 10 x 10 x 2 mm ASCII STL
box (95-105 mm on X and Y), so the committed files contain no third-party model
or profile content.

| File | Slicer | Settings |
| --- | --- | --- |
| `cura_5.12_ender3_cube.gcode` | UltiMaker Cura 5.12.0 (CuraEngine) | Creality Ender-3, 0.4 mm nozzle, 0.3 mm layers, brim |
| `cura_5.12_ender3_firmware_retract.gcode` | UltiMaker Cura 5.12.0 (CuraEngine) | 0.2 mm layers, skirt, `machine_firmware_retract=true` (`G10`/`G11`) |

To reproduce on Windows:

```powershell
$defs = "C:\Program Files\UltiMaker Cura 5.12.0\share\cura\resources\definitions"
$ext = "C:\Program Files\UltiMaker Cura 5.12.0\share\cura\resources\extruders"
& "C:\Program Files\UltiMaker Cura 5.12.0\CuraEngine.exe" slice `
  -j "$defs\fdmprinter.def.json" -j "$defs\creality_base.def.json" `
  -j "$defs\creality_ender3.def.json" -e0 `
  -j "$ext\creality_base_extruder_0.def.json" `
  -s layer_height=0.3 -s roofing_layer_count=0 -s flooring_layer_count=0 `
  -l cube10.stl -o cura_5.12_ender3_cube.gcode
```

`roofing_layer_count` and `flooring_layer_count` are passed explicitly because
CuraEngine 5.12 has no default for them when it is driven from the definition
files instead of the Cura application.

Add a file here only when a slicer produced it, and record the slicer, version
and settings above. The parity test iterates this directory, so a new file is
covered without changing the test. For output from PrusaSlicer, OrcaSlicer or
BambuStudio, `OCTOPRINT_GCODE_CORPUS` points the same comparison at an
uncommitted directory of local files.
