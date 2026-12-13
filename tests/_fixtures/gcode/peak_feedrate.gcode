; Hand-written G-code fixture for the peak feedrate tests.
; F is mm/min; the analysis result reports axis components in mm/min.
G21 ; millimetres
G90 ; absolute positioning
M82 ; absolute extrusion
G1 X10 Y0 F6000 ; +X only: X peak 6000
G1 X10 Y10 F3000 ; +Y only: Y peak 3000
G0 X0 Y10 F12000 ; travel -X only: X peak 12000
G1 X0 Y0 E1 F1200 ; diagonal: X/Y 848.528, E 84.853
G92 X0 Y0 ; redefining the origin must not reset the peak
G91 ; relative positioning
G1 Z1 F600 ; +Z only: Z peak 600
G90 ; absolute positioning
G1 E-2 F1800 ; pure extruder move: E peak 1800
G2 X-6 Y0 I-3 J0 E2 F2400 ; half circle through -Y: X/Y peak 2400
