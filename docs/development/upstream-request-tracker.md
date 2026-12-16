# Upstream request tracker

This internal working document tracks the open feature requests in OctoPrint's issue tracker and whether DecaPrint has implemented them. It is an inventory, not a roadmap or a promise to build everything listed here.

## Snapshot

- Last reviewed: 2026-12-16
- Scope: open issues in `OctoPrint/OctoPrint` carrying the `request` label, plus the two request-titled issues noted under [Outside the request label](#outside-the-request-label)
- Request-label issues: 221
- Implemented in DecaPrint: 30
- Not implemented: 191 (including four with partial coverage)

Issue links use `redirect.github.com` so that tracking an upstream request here does not add a backlink to OctoPrint's issue tracker. DecaPrint links point at the issue or pull request that delivered the change.

## Keeping this current

- When DecaPrint implements a request, move its row from the relevant category below to [Implemented in DecaPrint](#implemented-in-decaprint), add the DecaPrint issue or pull request and update the snapshot counts.
- When DecaPrint only covers part of a request, keep the row under Not implemented and update its note to say what is still missing.
- When upstream implements or closes a request without DecaPrint action, remove its row and update the snapshot counts.
- When refreshing the snapshot, re-read the upstream `request` label rather than assuming this document is complete, and update the review date.

## Implemented in DecaPrint

There are 30 implemented request-label issues in this snapshot.

| Upstream request | DecaPrint change |
| --- | --- |
| [#112](https://redirect.github.com/OctoPrint/OctoPrint/issues/112) Resume from a specific G-code line | DecaPrint [PR #6](https://github.com/nicholasgower/DecaPrint/pull/6) |
| [#771](https://redirect.github.com/OctoPrint/OctoPrint/issues/771) Add timestamp in terminal | DecaPrint [#31](https://github.com/nicholasgower/DecaPrint/issues/31) |
| [#969](https://redirect.github.com/OctoPrint/OctoPrint/issues/969) Support compressed file uploads | DecaPrint [#84](https://github.com/nicholasgower/DecaPrint/issues/84) |
| [#1281](https://redirect.github.com/OctoPrint/OctoPrint/issues/1281) Link temperature, serial speed and other specifics to the printer profile | DecaPrint [PR #4](https://github.com/nicholasgower/DecaPrint/pull/4) |
| [#1432](https://redirect.github.com/OctoPrint/OctoPrint/issues/1432) Support G-code for volumetric extrusion in analysis | DecaPrint [#73](https://github.com/nicholasgower/DecaPrint/issues/73) |
| [#2004](https://redirect.github.com/OctoPrint/OctoPrint/issues/2004) "Un-Green" the filenames that have already been printed | DecaPrint [#72](https://github.com/nicholasgower/DecaPrint/issues/72) |
| [#2209](https://redirect.github.com/OctoPrint/OctoPrint/issues/2209) Don't start printing if the G-code file isn't complete | DecaPrint [#34](https://github.com/nicholasgower/DecaPrint/issues/34) |
| [#2369](https://redirect.github.com/OctoPrint/OctoPrint/issues/2369) Per-profile "after connection" G-code scripts | DecaPrint [#138](https://github.com/nicholasgower/DecaPrint/issues/138) |
| [#2666](https://redirect.github.com/OctoPrint/OctoPrint/issues/2666) Hide files beginning with . from the web interface | DecaPrint [#70](https://github.com/nicholasgower/DecaPrint/issues/70) |
| [#2781](https://redirect.github.com/OctoPrint/OctoPrint/issues/2781) Time dependent print cancel confirmation | DecaPrint [PR #1](https://github.com/nicholasgower/DecaPrint/pull/1) |
| [#2964](https://redirect.github.com/OctoPrint/OctoPrint/issues/2964) Don't allow a running timelapse to fill up the disk completely | DecaPrint [#35](https://github.com/nicholasgower/DecaPrint/issues/35) |
| [#3046](https://redirect.github.com/OctoPrint/OctoPrint/issues/3046) System notifications | DecaPrint [#33](https://github.com/nicholasgower/DecaPrint/issues/33) |
| [#3145](https://redirect.github.com/OctoPrint/OctoPrint/issues/3145) Add support for chunked upload protocol to UploadStorageFallbackHandler | DecaPrint [#85](https://github.com/nicholasgower/DecaPrint/issues/85) |
| [#3316](https://redirect.github.com/OctoPrint/OctoPrint/issues/3316) Supply a Job UUID to plugins in get_current_job | DecaPrint [#69](https://github.com/nicholasgower/DecaPrint/issues/69) |
| [#3529](https://redirect.github.com/OctoPrint/OctoPrint/issues/3529) Compress all HTTP requests | DecaPrint [#75](https://github.com/nicholasgower/DecaPrint/issues/75) |
| [#3693](https://redirect.github.com/OctoPrint/OctoPrint/issues/3693) Report G-code too fast for printer to user | DecaPrint [#77](https://github.com/nicholasgower/DecaPrint/issues/77) |
| [#3985](https://redirect.github.com/OctoPrint/OctoPrint/issues/3985) Error reporting for broken G-code scripts | DecaPrint [#76](https://github.com/nicholasgower/DecaPrint/issues/76) |
| [#4023](https://redirect.github.com/OctoPrint/OctoPrint/issues/4023) Printer USB port re-connect by Vendor / Device ID | DecaPrint [PR #4](https://github.com/nicholasgower/DecaPrint/pull/4) |
| [#4220](https://redirect.github.com/OctoPrint/OctoPrint/issues/4220) secrets.yaml | DecaPrint [#80](https://github.com/nicholasgower/DecaPrint/issues/80) |
| [#4448](https://redirect.github.com/OctoPrint/OctoPrint/issues/4448) Show the part cooling fan speeds on the temperature graph | DecaPrint [#32](https://github.com/nicholasgower/DecaPrint/issues/32) |
| [#4663](https://redirect.github.com/OctoPrint/OctoPrint/issues/4663) Allow plugins to estimate print progress in percent | DecaPrint [#37](https://github.com/nicholasgower/DecaPrint/issues/37) |
| [#4666](https://redirect.github.com/OctoPrint/OctoPrint/issues/4666) Collect analytics about plugins blocking the main thread | DecaPrint [#36](https://github.com/nicholasgower/DecaPrint/issues/36) |
| [#4698](https://redirect.github.com/OctoPrint/OctoPrint/issues/4698) Improve integration with Edge's tab sleeping | DecaPrint [PR #5](https://github.com/nicholasgower/DecaPrint/pull/5) |
| [#4974](https://redirect.github.com/OctoPrint/OctoPrint/issues/4974) Allow selection of serial port by path or ID | DecaPrint [#67](https://github.com/nicholasgower/DecaPrint/issues/67) |
| [#5046](https://redirect.github.com/OctoPrint/OctoPrint/issues/5046) Enable some G-code viewer features when the print is too big | DecaPrint [PR #5](https://github.com/nicholasgower/DecaPrint/pull/5) |
| [#5108](https://redirect.github.com/OctoPrint/OctoPrint/issues/5108) Support parsing of M114 position reports lacking extruder information | DecaPrint [#68](https://github.com/nicholasgower/DecaPrint/issues/68) |
| [#5119](https://redirect.github.com/OctoPrint/OctoPrint/issues/5119) Prevent print cancellations due to slightly garbled printer messages | DecaPrint [#83](https://github.com/nicholasgower/DecaPrint/issues/83) |
| [#5130](https://redirect.github.com/OctoPrint/OctoPrint/issues/5130) Do not hide folders with only successful prints | DecaPrint [#71](https://github.com/nicholasgower/DecaPrint/issues/71) |
| [#5131](https://redirect.github.com/OctoPrint/OctoPrint/issues/5131) Add a sensors category to the REST data model | DecaPrint [#74](https://github.com/nicholasgower/DecaPrint/issues/74) |
| [#5414](https://redirect.github.com/OctoPrint/OctoPrint/issues/5414) Allow ignoring failing plugin installs during restore | DecaPrint [PR #3](https://github.com/nicholasgower/DecaPrint/pull/3) |

## Not implemented

There are 191 request-label issues in this snapshot that DecaPrint has not implemented. Rows marked partial have related work but do not yet satisfy the request.

### Print control, G-code and protocol (25)

| Upstream request | Notes |
| --- | --- |
| [#90](https://redirect.github.com/OctoPrint/OctoPrint/issues/90) Enforce soft endstops based on the printer profile envelope | Tracked in DecaPrint [#78](https://github.com/nicholasgower/DecaPrint/issues/78) |
| [#93](https://redirect.github.com/OctoPrint/OctoPrint/issues/93) Recognize in-line comments |  |
| [#154](https://redirect.github.com/OctoPrint/OctoPrint/issues/154) Configurable G-codes |  |
| [#162](https://redirect.github.com/OctoPrint/OctoPrint/issues/162) Separate distance for Z moves |  |
| [#172](https://redirect.github.com/OctoPrint/OctoPrint/issues/172) Allow separate X and Y homing |  |
| [#541](https://redirect.github.com/OctoPrint/OctoPrint/issues/541) Relative extrusion from the Control tab should use M82/M83 |  |
| [#653](https://redirect.github.com/OctoPrint/OctoPrint/issues/653) Show and change print settings before printing |  |
| [#668](https://redirect.github.com/OctoPrint/OctoPrint/issues/668) Home buttons send G92 for printers without endstops |  |
| [#1011](https://redirect.github.com/OctoPrint/OctoPrint/issues/1011) Multiple-objects printing |  |
| [#1153](https://redirect.github.com/OctoPrint/OctoPrint/issues/1153) System command type in the Controls structure |  |
| [#1277](https://redirect.github.com/OctoPrint/OctoPrint/issues/1277) On-the-fly G-code changes |  |
| [#1340](https://redirect.github.com/OctoPrint/OctoPrint/issues/1340) Toggle switch with feedback |  |
| [#1752](https://redirect.github.com/OctoPrint/OctoPrint/issues/1752) Slow head movement speed overnight |  |
| [#2261](https://redirect.github.com/OctoPrint/OctoPrint/issues/2261) XON/XOFF flow control for Marlin hosts |  |
| [#2447](https://redirect.github.com/OctoPrint/OctoPrint/issues/2447) Restart with M999 support |  |
| [#2469](https://redirect.github.com/OctoPrint/OctoPrint/issues/2469) Multiply timeout value based on feedrate |  |
| [#2475](https://redirect.github.com/OctoPrint/OctoPrint/issues/2475) Enable microstepping controls during a print |  |
| [#2561](https://redirect.github.com/OctoPrint/OctoPrint/issues/2561) Fast/slow extruder speed variants |  |
| [#2709](https://redirect.github.com/OctoPrint/OctoPrint/issues/2709) More than one set of start/end G-code scripts |  |
| [#2893](https://redirect.github.com/OctoPrint/OctoPrint/issues/2893) Configurable delay before the initial M110 |  |
| [#2984](https://redirect.github.com/OctoPrint/OctoPrint/issues/2984) Protect manual head moves after a print is started |  |
| [#3383](https://redirect.github.com/OctoPrint/OctoPrint/issues/3383) Anti-reboot command before connecting to the printer |  |
| [#3390](https://redirect.github.com/OctoPrint/OctoPrint/issues/3390) Comment tags around start/end G-code interpretation |  |
| [#4331](https://redirect.github.com/OctoPrint/OctoPrint/issues/4331) Keep steppers enabled on print pauses |  |
| [#5023](https://redirect.github.com/OctoPrint/OctoPrint/issues/5023) Update status when connecting mid-print |  |

### Files, uploads, storage and SD cards (25)

| Upstream request | Notes |
| --- | --- |
| [#7](https://redirect.github.com/OctoPrint/OctoPrint/issues/7) More functions for managing G-code files |  |
| [#557](https://redirect.github.com/OctoPrint/OctoPrint/issues/557) File load and print |  |
| [#599](https://redirect.github.com/OctoPrint/OctoPrint/issues/599) Faster file deletes |  |
| [#1030](https://redirect.github.com/OctoPrint/OctoPrint/issues/1030) Warn the user about disk space issues | Partial: timelapse capture stops before the disk fills; no general disk-space warning |
| [#1096](https://redirect.github.com/OctoPrint/OctoPrint/issues/1096) Post-processing icon for each uploaded G-code file |  |
| [#1106](https://redirect.github.com/OctoPrint/OctoPrint/issues/1106) Hide chosen files from the file list |  |
| [#1331](https://redirect.github.com/OctoPrint/OctoPrint/issues/1331) Check for an ongoing SD print before SD file upload |  |
| [#1488](https://redirect.github.com/OctoPrint/OctoPrint/issues/1488) Centralized uploads folder shared across multiple instances |  |
| [#1524](https://redirect.github.com/OctoPrint/OctoPrint/issues/1524) Archive prints |  |
| [#1632](https://redirect.github.com/OctoPrint/OctoPrint/issues/1632) Mirror the uploads folder in the watched folder |  |
| [#1717](https://redirect.github.com/OctoPrint/OctoPrint/issues/1717) Better SD-transfer status and cancel support |  |
| [#2043](https://redirect.github.com/OctoPrint/OctoPrint/issues/2043) Clean up files left in the temporary folder |  |
| [#2076](https://redirect.github.com/OctoPrint/OctoPrint/issues/2076) Multiple watched folders with different slicing profiles |  |
| [#2457](https://redirect.github.com/OctoPrint/OctoPrint/issues/2457) User metadata in files |  |
| [#2605](https://redirect.github.com/OctoPrint/OctoPrint/issues/2605) Disable uploads while printing |  |
| [#2995](https://redirect.github.com/OctoPrint/OctoPrint/issues/2995) Better disk-storage management and running out of space | Partial: timelapse low-space stop only; no broader storage policy |
| [#3086](https://redirect.github.com/OctoPrint/OctoPrint/issues/3086) Automatic backup of all print jobs |  |
| [#3356](https://redirect.github.com/OctoPrint/OctoPrint/issues/3356) Do not lock the current print file, or print from a copy |  |
| [#3433](https://redirect.github.com/OctoPrint/OctoPrint/issues/3433) Sort files by last printed and add a favourite flag |  |
| [#3451](https://redirect.github.com/OctoPrint/OctoPrint/issues/3451) Print from SD by copying to a mounted SD card |  |
| [#3522](https://redirect.github.com/OctoPrint/OctoPrint/issues/3522) Direct SD-card upload |  |
| [#3748](https://redirect.github.com/OctoPrint/OctoPrint/issues/3748) Synchronized local file copy for an SD-card print |  |
| [#3879](https://redirect.github.com/OctoPrint/OctoPrint/issues/3879) Better error message for failed uploads |  |
| [#3909](https://redirect.github.com/OctoPrint/OctoPrint/issues/3909) Drag and drop a folder to create it and upload its contents |  |
| [#4801](https://redirect.github.com/OctoPrint/OctoPrint/issues/4801) Bookmark the current location in the file explorer |  |

### G-code viewer and analysis (19)

| Upstream request | Notes |
| --- | --- |
| [#776](https://redirect.github.com/OctoPrint/OctoPrint/issues/776) Use the G-code Viewer tab without being connected to a printer |  |
| [#838](https://redirect.github.com/OctoPrint/OctoPrint/issues/838) Colour-coding layers in the G-code viewer |  |
| [#1113](https://redirect.github.com/OctoPrint/OctoPrint/issues/1113) Swap the Model info and Layer info panels |  |
| [#1470](https://redirect.github.com/OctoPrint/OctoPrint/issues/1470) Layer time bar graph |  |
| [#1514](https://redirect.github.com/OctoPrint/OctoPrint/issues/1514) Include temperature information in G-code analysis results |  |
| [#1515](https://redirect.github.com/OctoPrint/OctoPrint/issues/1515) Let plugins define the viewer colouring strategy |  |
| [#1828](https://redirect.github.com/OctoPrint/OctoPrint/issues/1828) Visualize firmware retract/restore |  |
| [#2281](https://redirect.github.com/OctoPrint/OctoPrint/issues/2281) Estimate print time starting from the second layer |  |
| [#3481](https://redirect.github.com/OctoPrint/OctoPrint/issues/3481) Show layer completion time in the G-code viewer |  |
| [#4140](https://redirect.github.com/OctoPrint/OctoPrint/issues/4140) Load only the current and nearby layers in the viewer |  |
| [#4239](https://redirect.github.com/OctoPrint/OctoPrint/issues/4239) Show estimated remaining filament usage |  |
| [#4327](https://redirect.github.com/OctoPrint/OctoPrint/issues/4327) Make layer-vs-model centring optional |  |
| [#4345](https://redirect.github.com/OctoPrint/OctoPrint/issues/4345) G-code preview legend |  |
| [#4674](https://redirect.github.com/OctoPrint/OctoPrint/issues/4674) Just-in-time G-code preview |  |
| [#4705](https://redirect.github.com/OctoPrint/OctoPrint/issues/4705) G-code viewer icons should scale with zoom |  |
| [#4817](https://redirect.github.com/OctoPrint/OctoPrint/issues/4817) Track relative/absolute positioning |  |
| [#4887](https://redirect.github.com/OctoPrint/OctoPrint/issues/4887) Estimated layer start time |  |
| [#5010](https://redirect.github.com/OctoPrint/OctoPrint/issues/5010) Clarify viewer values that are reset by G-code |  |
| [#5039](https://redirect.github.com/OctoPrint/OctoPrint/issues/5039) Preview scarf-joint seams |  |

### Timelapse, webcam and media (27)

| Upstream request | Notes |
| --- | --- |
| [#318](https://redirect.github.com/OctoPrint/OctoPrint/issues/318) Job queue for timelapse creation |  |
| [#368](https://redirect.github.com/OctoPrint/OctoPrint/issues/368) Toggle the webcam stream on the Control page | Partial: the stream unloads when its tab is hidden; no manual toggle |
| [#392](https://redirect.github.com/OctoPrint/OctoPrint/issues/392) Insert a timestamp into the timelapse video |  |
| [#440](https://redirect.github.com/OctoPrint/OctoPrint/issues/440) Timelapse video size limit |  |
| [#452](https://redirect.github.com/OctoPrint/OctoPrint/issues/452) Start a timelapse without printing |  |
| [#937](https://redirect.github.com/OctoPrint/OctoPrint/issues/937) RTSP support for IP cameras |  |
| [#1116](https://redirect.github.com/OctoPrint/OctoPrint/issues/1116) Enable timelapses during a print |  |
| [#1164](https://redirect.github.com/OctoPrint/OctoPrint/issues/1164) Configurable timelapse starting point |  |
| [#1171](https://redirect.github.com/OctoPrint/OctoPrint/issues/1171) Create an image sequence instead of a video |  |
| [#1266](https://redirect.github.com/OctoPrint/OctoPrint/issues/1266) G-code command to take a timelapse picture |  |
| [#1294](https://redirect.github.com/OctoPrint/OctoPrint/issues/1294) Timelapse calculator |  |
| [#1310](https://redirect.github.com/OctoPrint/OctoPrint/issues/1310) Unload the webcam after an inactivity timeout | Partial: hidden-tab unload exists; no inactivity timeout while the tab is visible |
| [#1311](https://redirect.github.com/OctoPrint/OctoPrint/issues/1311) M240 timelapse trigger |  |
| [#1371](https://redirect.github.com/OctoPrint/OctoPrint/issues/1371) Video overlay with printer statistics |  |
| [#1397](https://redirect.github.com/OctoPrint/OctoPrint/issues/1397) Show timelapse rendering status |  |
| [#1446](https://redirect.github.com/OctoPrint/OctoPrint/issues/1446) Estimated time remaining for timelapse rendering |  |
| [#1526](https://redirect.github.com/OctoPrint/OctoPrint/issues/1526) Optional render abort after cancelling a print |  |
| [#1844](https://redirect.github.com/OctoPrint/OctoPrint/issues/1844) Set CPU priority for timelapse creation |  |
| [#1913](https://redirect.github.com/OctoPrint/OctoPrint/issues/1913) Link a completed print job to its timelapse |  |
| [#2088](https://redirect.github.com/OctoPrint/OctoPrint/issues/2088) Save the full timelapse video |  |
| [#2528](https://redirect.github.com/OctoPrint/OctoPrint/issues/2528) Facebook Live streaming |  |
| [#2894](https://redirect.github.com/OctoPrint/OctoPrint/issues/2894) Match the Timelapse UI to the Files UI |  |
| [#3102](https://redirect.github.com/OctoPrint/OctoPrint/issues/3102) Timelapse tar/zip support |  |
| [#3533](https://redirect.github.com/OctoPrint/OctoPrint/issues/3533) Delete the oldest timelapse when SD space is low |  |
| [#3673](https://redirect.github.com/OctoPrint/OctoPrint/issues/3673) Button to set default webcam settings |  |
| [#4379](https://redirect.github.com/OctoPrint/OctoPrint/issues/4379) Zoom the camera |  |
| [#4564](https://redirect.github.com/OctoPrint/OctoPrint/issues/4564) WakeLock while viewing the webcam |  |

### Temperature, fans, sensors and printer setup (26)

| Upstream request | Notes |
| --- | --- |
| [#137](https://redirect.github.com/OctoPrint/OctoPrint/issues/137) LCD and click encoder support |  |
| [#469](https://redirect.github.com/OctoPrint/OctoPrint/issues/469) Estimated time for the bed to reach temperature |  |
| [#721](https://redirect.github.com/OctoPrint/OctoPrint/issues/721) Network-connected printer discovery |  |
| [#920](https://redirect.github.com/OctoPrint/OctoPrint/issues/920) Filament diameter in the slicer dialog |  |
| [#1333](https://redirect.github.com/OctoPrint/OctoPrint/issues/1333) Plugin for moving STL objects and similar operations |  |
| [#1525](https://redirect.github.com/OctoPrint/OctoPrint/issues/1525) Temperature logger |  |
| [#1569](https://redirect.github.com/OctoPrint/OctoPrint/issues/1569) Temperature upper limit/cutoff for input fields |  |
| [#1774](https://redirect.github.com/OctoPrint/OctoPrint/issues/1774) One GPIO setting for everything |  |
| [#2155](https://redirect.github.com/OctoPrint/OctoPrint/issues/2155) Multiple-extruder slicing |  |
| [#2273](https://redirect.github.com/OctoPrint/OctoPrint/issues/2273) Use M211 to set bed size automatically |  |
| [#2437](https://redirect.github.com/OctoPrint/OctoPrint/issues/2437) Actual temperatures hard to distinguish in the graph |  |
| [#2507](https://redirect.github.com/OctoPrint/OctoPrint/issues/2507) mm/s option instead of mm/min in the printer profile |  |
| [#2567](https://redirect.github.com/OctoPrint/OctoPrint/issues/2567) Let plugins extend temperature graph options |  |
| [#2645](https://redirect.github.com/OctoPrint/OctoPrint/issues/2645) Select a printer profile by printer UUID |  |
| [#3144](https://redirect.github.com/OctoPrint/OctoPrint/issues/3144) Per-extruder temperature offsets with a shared nozzle |  |
| [#3447](https://redirect.github.com/OctoPrint/OctoPrint/issues/3447) Separate temperature presets for tool and bed |  |
| [#3692](https://redirect.github.com/OctoPrint/OctoPrint/issues/3692) Fan-speed offset |  |
| [#3846](https://redirect.github.com/OctoPrint/OctoPrint/issues/3846) Poll whether a Prusa printer is powered on |  |
| [#4142](https://redirect.github.com/OctoPrint/OctoPrint/issues/4142) Parse heater power reported through M105 |  |
| [#4154](https://redirect.github.com/OctoPrint/OctoPrint/issues/4154) Support belt printers with an infinite axis |  |
| [#4706](https://redirect.github.com/OctoPrint/OctoPrint/issues/4706) Persist temperature offsets across restarts |  |
| [#4716](https://redirect.github.com/OctoPrint/OctoPrint/issues/4716) Remove fixed width from target and offset temperature fields |  |
| [#4912](https://redirect.github.com/OctoPrint/OctoPrint/issues/4912) KUSBA accelerometer input shaping on Marlin |  |
| [#4913](https://redirect.github.com/OctoPrint/OctoPrint/issues/4913) Support for multiple bed temperatures |  |
| [#5093](https://redirect.github.com/OctoPrint/OctoPrint/issues/5093) Populate the chamber-temperature dropdown |  |
| [#5529](https://redirect.github.com/OctoPrint/OctoPrint/issues/5529) Windows network discovery flickering |  |

### Jobs, events, notifications and automation (10)

| Upstream request | Notes |
| --- | --- |
| [#320](https://redirect.github.com/OctoPrint/OctoPrint/issues/320) first_layer and last_layer events |  |
| [#446](https://redirect.github.com/OctoPrint/OctoPrint/issues/446) Unique ID for past prints with a link to the G-code file |  |
| [#565](https://redirect.github.com/OctoPrint/OctoPrint/issues/565) Events when hotend or bed reaches target temperature |  |
| [#1944](https://redirect.github.com/OctoPrint/OctoPrint/issues/1944) G-code script: After Heated |  |
| [#1970](https://redirect.github.com/OctoPrint/OctoPrint/issues/1970) Queue jobs by colour or type |  |
| [#2966](https://redirect.github.com/OctoPrint/OctoPrint/issues/2966) More distinction between PrintCancelled and PrintFailed |  |
| [#3483](https://redirect.github.com/OctoPrint/OctoPrint/issues/3483) Startup and shutdown events |  |
| [#4598](https://redirect.github.com/OctoPrint/OctoPrint/issues/4598) Include who or what cancelled a print in cancel events |  |
| [#5159](https://redirect.github.com/OctoPrint/OctoPrint/issues/5159) Printing calendar |  |
| [#5506](https://redirect.github.com/OctoPrint/OctoPrint/issues/5506) Defer the update UI until no print is in progress |  |

### UI, terminal and mobile (17)

| Upstream request | Notes |
| --- | --- |
| [#531](https://redirect.github.com/OctoPrint/OctoPrint/issues/531) Choose between popup messages and the log window |  |
| [#1475](https://redirect.github.com/OctoPrint/OctoPrint/issues/1475) Submenus in the System menu |  |
| [#1668](https://redirect.github.com/OctoPrint/OctoPrint/issues/1668) Configurable terminal scrollback size |  |
| [#1929](https://redirect.github.com/OctoPrint/OctoPrint/issues/1929) Auto-dismiss unhandled communication error on reconnect |  |
| [#2042](https://redirect.github.com/OctoPrint/OctoPrint/issues/2042) Global PNotify timeout setting |  |
| [#2420](https://redirect.github.com/OctoPrint/OctoPrint/issues/2420) Bootstrap 4 migration |  |
| [#2602](https://redirect.github.com/OctoPrint/OctoPrint/issues/2602) Power relay on the front page |  |
| [#2887](https://redirect.github.com/OctoPrint/OctoPrint/issues/2887) Display JavaScript errors |  |
| [#2911](https://redirect.github.com/OctoPrint/OctoPrint/issues/2911) End the Feedrate/Flowrate confusion |  |
| [#3429](https://redirect.github.com/OctoPrint/OctoPrint/issues/3429) Terminal autoscroll checkbox instead of a button |  |
| [#3430](https://redirect.github.com/OctoPrint/OctoPrint/issues/3430) Terminal textbox scrolling and content filtering |  |
| [#3438](https://redirect.github.com/OctoPrint/OctoPrint/issues/3438) Delay newsfeed refresh after login |  |
| [#3527](https://redirect.github.com/OctoPrint/OctoPrint/issues/3527) Mobile interface improvements |  |
| [#4264](https://redirect.github.com/OctoPrint/OctoPrint/issues/4264) Error popup should show the last SEND command |  |
| [#4771](https://redirect.github.com/OctoPrint/OctoPrint/issues/4771) Terminal "All Of The Below" checkbox |  |
| [#4793](https://redirect.github.com/OctoPrint/OctoPrint/issues/4793) Explain why a reload is required |  |
| [#5135](https://redirect.github.com/OctoPrint/OctoPrint/issues/5135) Show pausing/resuming when pause is slow |  |

### Auth, security, config, plugins and server operations (42)

| Upstream request | Notes |
| --- | --- |
| [#297](https://redirect.github.com/OctoPrint/OctoPrint/issues/297) Diagram needed |  |
| [#404](https://redirect.github.com/OctoPrint/OctoPrint/issues/404) Data attribute attached to each API request |  |
| [#438](https://redirect.github.com/OctoPrint/OctoPrint/issues/438) Automate the Thingiverse "I made one" action |  |
| [#1119](https://redirect.github.com/OctoPrint/OctoPrint/issues/1119) Config reload |  |
| [#1319](https://redirect.github.com/OctoPrint/OctoPrint/issues/1319) Create a .deb package |  |
| [#1362](https://redirect.github.com/OctoPrint/OctoPrint/issues/1362) .ini modification |  |
| [#1606](https://redirect.github.com/OctoPrint/OctoPrint/issues/1606) Document the push endpoint, WebSocket and SockJS protocol |  |
| [#1763](https://redirect.github.com/OctoPrint/OctoPrint/issues/1763) WLAN/LAN configuration in Settings |  |
| [#1878](https://redirect.github.com/OctoPrint/OctoPrint/issues/1878) Hook to instantiate a different file type in comm.py |  |
| [#1912](https://redirect.github.com/OctoPrint/OctoPrint/issues/1912) Get the serial log when the Raspberry Pi goes offline |  |
| [#2015](https://redirect.github.com/OctoPrint/OctoPrint/issues/2015) Disable case matching on usernames |  |
| [#2301](https://redirect.github.com/OctoPrint/OctoPrint/issues/2301) Expose MQTT publish to the Custom Controls UI |  |
| [#2480](https://redirect.github.com/OctoPrint/OctoPrint/issues/2480) Microsoft compatibility |  |
| [#2563](https://redirect.github.com/OctoPrint/OctoPrint/issues/2563) Categories in Install New Plugins |  |
| [#2708](https://redirect.github.com/OctoPrint/OctoPrint/issues/2708) "Reset to default" option for intervals and timeouts |  |
| [#2725](https://redirect.github.com/OctoPrint/OctoPrint/issues/2725) Hierarchic configuration |  |
| [#2957](https://redirect.github.com/OctoPrint/OctoPrint/issues/2957) New PrinterPlugin mixin |  |
| [#3404](https://redirect.github.com/OctoPrint/OctoPrint/issues/3404) Allow server-side G-code rendering |  |
| [#3586](https://redirect.github.com/OctoPrint/OctoPrint/issues/3586) List and order G-code processing plugins | Tracked in DecaPrint [#82](https://github.com/nicholasgower/DecaPrint/issues/82) |
| [#3587](https://redirect.github.com/OctoPrint/OctoPrint/issues/3587) Use Swagger to document the REST API |  |
| [#3597](https://redirect.github.com/OctoPrint/OctoPrint/issues/3597) Ultimaker 3 plugin |  |
| [#3799](https://redirect.github.com/OctoPrint/OctoPrint/issues/3799) Include the full jQuery UI module for plugins |  |
| [#3854](https://redirect.github.com/OctoPrint/OctoPrint/issues/3854) HTTP Digest authentication based on RFC 2617 |  |
| [#3872](https://redirect.github.com/OctoPrint/OctoPrint/issues/3872) Login-less accounts and per-API-key permissions | Tracked in DecaPrint [#81](https://github.com/nicholasgower/DecaPrint/issues/81) |
| [#3908](https://redirect.github.com/OctoPrint/OctoPrint/issues/3908) Separate file views per user |  |
| [#3971](https://redirect.github.com/OctoPrint/OctoPrint/issues/3971) Improve plugin manager search dialog ergonomics |  |
| [#4083](https://redirect.github.com/OctoPrint/OctoPrint/issues/4083) api/job returns 409 when the printer is offline |  |
| [#4248](https://redirect.github.com/OctoPrint/OctoPrint/issues/4248) OctoPrint bisect for problematic plugins |  |
| [#4346](https://redirect.github.com/OctoPrint/OctoPrint/issues/4346) CLI for the web UI notification plugin |  |
| [#4355](https://redirect.github.com/OctoPrint/OctoPrint/issues/4355) OctoPrint uptime |  |
| [#4461](https://redirect.github.com/OctoPrint/OctoPrint/issues/4461) MetadataAnalysisFinished returns a JSON object |  |
| [#4506](https://redirect.github.com/OctoPrint/OctoPrint/issues/4506) Configurable logout URL |  |
| [#4527](https://redirect.github.com/OctoPrint/OctoPrint/issues/4527) Software Update helper to mark the version cache stale |  |
| [#4549](https://redirect.github.com/OctoPrint/OctoPrint/issues/4549) Bundle the System Command Editor plugin |  |
| [#4627](https://redirect.github.com/OctoPrint/OctoPrint/issues/4627) Skip restart confirmation after plugin install |  |
| [#4641](https://redirect.github.com/OctoPrint/OctoPrint/issues/4641) Drop the SETTINGS_ADMIN permission |  |
| [#4642](https://redirect.github.com/OctoPrint/OctoPrint/issues/4642) One-time warning about installing plugins |  |
| [#4644](https://redirect.github.com/OctoPrint/OctoPrint/issues/4644) Configurable socket timeout or external static file serving |  |
| [#4857](https://redirect.github.com/OctoPrint/OctoPrint/issues/4857) Timestamps in error messages |  |
| [#4956](https://redirect.github.com/OctoPrint/OctoPrint/issues/4956) Ability to disable all log files |  |
| [#5381](https://redirect.github.com/OctoPrint/OctoPrint/issues/5381) Allow plugins to send G-code starting with a semicolon |  |
| [#5457](https://redirect.github.com/OctoPrint/OctoPrint/issues/5457) OIDC support | Tracked in DecaPrint [#79](https://github.com/nicholasgower/DecaPrint/issues/79) |

## Outside the request label

These open upstream issues are titled `[Request]` but are not labelled `request`, so they are not included in the 221 count above.

| Upstream issue | Notes |
| --- | --- |
| [#5511](https://redirect.github.com/OctoPrint/OctoPrint/issues/5511) File/upload manager: option to sort by last modified | Labelled bug and approved; looks like an unimplemented request |
| [#5516](https://redirect.github.com/OctoPrint/OctoPrint/issues/5516) Web server optimizations | Labelled bug and done; a broad performance issue rather than a discrete feature request |
