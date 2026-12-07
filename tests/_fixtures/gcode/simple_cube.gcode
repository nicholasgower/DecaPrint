; Hand-written G-code fixture for the interpreter tests.
; Not slicer output: a three layer square wall with absolute extrusion.
; filament_diameter = 1.75
G21 ; millimetres
G90 ; absolute positioning
M82 ; absolute extrusion
G28 ; home
;LAYER:0
G1 Z0.2 F600
G1 X0 Y0 F9000
G1 X10 Y0 E1.0 F1500
G1 X10 Y10 E2.0
G1 X0 Y10 E3.0
G1 X0 Y0 E4.0
;LAYER:1
G1 Z0.4 F600
G1 X10 Y0 E5.0 F1500
G1 X10 Y10 E6.0
G1 X0 Y10 E7.0
G1 X0 Y0 E8.0
;LAYER:2
G1 Z0.6 F600
G1 X10 Y0 E9.0 F1500
G1 X10 Y10 E10.0
G1 X0 Y10 E11.0
G1 X0 Y0 E12.0
M104 S0
M140 S0
