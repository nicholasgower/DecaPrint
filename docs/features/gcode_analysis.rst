.. _sec-features-gcode-analysis:

***************
G-code analysis
***************

DecaPrint analyses a G-code file when it is added to the file list. The result is
stored as the file's analysis metadata: the print and travel bounding boxes, the
filament use per tool, the estimated print time and, since this change, the peak
commanded feedrate.

Volumetric extrusion
====================

**DecaPrint exclusive**

Files sliced with volumetric extrusion carry ``M200 D<diameter>`` in their start
G-code. Until ``M200 D0``, ``E`` is a volume in mm³ rather than a length in
millimetres of filament, so the analysis credits that value as volume directly
instead of multiplying it by the filament cross-section a second time. The
filament length is derived from the diameter the file selected, which makes
``filament.length`` and ``filament.volume`` describe the same amount of plastic
instead of disagreeing by the cross-section.

``M200 D0`` returns to linear extrusion, a positive ``D`` selects the diameter
for the moves that follow, and an ``M200`` without ``D`` keeps the diameter that
is already selected. One diameter applies to the whole file and every tool:
per-tool ``M200`` variants (a tool selector such as ``T1`` on ``M200``, or
firmware that keeps a separate diameter per extruder) are not modeled, and a
tool parameter is ignored. A diameter outside 0.1 to 25.4 mm is ignored. The
filament diameter from a slicer comment or the printer profile still applies to
linear extrusion; ``M200`` does not change it.

Each ``E`` delta contributes at most ±1,000,000 units to the extrusion totals
(millimetres of filament in linear mode, cubic millimetres in volumetric mode),
and retractions are bounded the same way, so a malformed or hostile command
cannot reach an infinite estimate. The bound applies to linear extrusion too: a
linear move whose ``E`` advances by more than 1,000,000 mm is under-counted
compared with earlier DecaPrint and OctoPrint versions. Ordinary linear files,
whose per-move deltas stay well below the bound, keep their existing numbers.
The tracked ``E`` coordinate itself is not bounded, so absolute extrusion keeps
following the commanded coordinate and repeating a huge ``M82`` coordinate does
not add extrusion again.

An analysis that was stored before this behaviour existed keeps its numbers.
The corrected values appear when the file is analysed again, for example after
removing and re-uploading it.

The native G-code backend implements the same state machine; the parity test in
``tests/util/test_gcode_native.py`` compares both backends on
``tests/_fixtures/gcode/volumetric_extrusion.gcode``.

Peak feedrate
=============

**DecaPrint exclusive**

``peakFeedrate`` reports the highest commanded speed per axis and for the
extruder, in mm/min — the unit of ``F`` and of ``printerProfile.axes.*.speed``.
A move at ``F`` that only travels X commands ``F`` on X; a diagonal move splits
``F`` between the axes, so ``x``/``y``/``z`` are the axis velocity components of
the move, not the toolhead speed. Arcs use the largest component along the swept
angle. A pure extruder move (``G1 E5 F1800``) runs at ``F`` on E.

``G0`` and ``G1`` contribute alike, relative and absolute positioning are both
resolved to the same axis deltas, and ``G92`` changes the coordinate system
without touching the recorded peak.

Next to the peaks, the analysis stores the reference speeds it compared against
(the printer profile's X/Y/Z speeds at analysis time, ``speedx``/``speedy``/
``speedz`` of ``GcodeInterpreter.load``) and ``movesAboveReference``, the number
of moves whose axis component exceeded its reference. A reference of ``0`` means
"no limit" and is not compared.

The file details show ``Peak speed: X mm/s``. When the current printer profile's
axis speed is lower than a recorded axis peak, they add an advisory that the
printer may not be able to keep up, naming the axis and both speeds.

The advisory is advisory only. Profile speeds are the values the user configured,
not a physical limit: acceleration, jerk, stealthChop and the firmware's own
limits all decide what the printer can actually do. A flagged file can still be
selected, loaded and printed, and an unflagged file can still underrun its
planner buffer.

The native G-code backend reports the same values with the same keys and units;
``tests/util/test_gcode_native.py`` compares the two backends on the fixture
corpus. See ``docs/development/native-gcode.md``.
