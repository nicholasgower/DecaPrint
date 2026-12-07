; Hand-written G-code fixture for the interpreter tests.
; Comments, progress/status reports, a tool offset and deliberately broken lines.
;filament_diameter: 1.75
M73 P0 R12
M117 Printing...
G21 ; millimetres
M82 ; absolute extrusion
G90 ; absolute positioning
T0
M218 T0 X0 Y0
G92 E0
G1 X5 Y5 Z0.3 F6000
G1 X15 Y5 E1.5
G1 X15 Y15 E3.0
G1 X ; malformed, no value
G1 Y Z ; malformed, no values
this is not gcode at all
M73 P50 R6
M117 Done
