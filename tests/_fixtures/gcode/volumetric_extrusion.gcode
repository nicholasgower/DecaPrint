; Hand-written G-code fixture for the interpreter tests.
; Volumetric extrusion: M200 makes E a volume in mm3 until M200 D0.
; filament_diameter = 1.75
G21 ; millimetres
G90 ; absolute positioning
M82 ; absolute extrusion
M200 D1.75 ; volumetric, E is a volume for a 1.75 mm filament
G1 Z0.2 F600
G1 X10 Y0 E2.0 F1800
G1 X10 Y10 E5.0
M200 ; no D, the 1.75 mm diameter stays
G1 X0 Y10 E8.0
M200 D3.0 ; volumetric for a different filament
G1 X0 Y0 E10.0
M200 D0 ; back to linear extrusion, E is a length again
G1 X10 Y0 E12.0
