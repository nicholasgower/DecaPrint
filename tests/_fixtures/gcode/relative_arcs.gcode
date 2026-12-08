; Hand-written G-code fixture for the interpreter tests.
; Relative extrusion plus G3/G2 semicircles through +Y and -Y, then G92.
G21 ; millimetres
G90 ; absolute positioning
M83 ; relative extrusion
G1 X10 Y0 F3000
G3 X-10 Y0 I-10 J0 E2.0 F1200 ; counter clockwise half circle through +Y
G1 X10 Y0 ; travel back to the start of the lower half circle
G2 X-10 Y0 I-10 J0 E4.0 ; clockwise half circle through -Y
M82 ; absolute extrusion
G92 E0
G1 X0 Y10 E1.0 F1200
