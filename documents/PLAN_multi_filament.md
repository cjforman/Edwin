# Plan: one job in two filaments, TPU and PLA+

Written 2026-12-06. Status: a design for review. Nothing is built, nothing
was printed, and nothing was sent to the printer or the Jetson while it
was written (a print was running). The facts about the machine come from
files on this PC, not from the Duet. The slicing facts come from probes
run offline that morning with the console slicer.

The owner's words: "Think about multiple filament prints. We have the TPU
and PLA+. Are these compatible? We'd like to try. Figure out an approach
for Edwin to achieve this."

## The short answer

- **Compatible enough to try, but do not rely on the two sticking to
  each other.** Measured studies put a flat PLA to TPU joint at about a
  tenth of the strength of TPU itself. A joint that locks mechanically
  does much better. One bed temperature (55 C) suits both, and Edwin's
  present speeds are already slow enough for TPU.
- **The machine looks ready on paper.** The Duet's files (a copy of
  2026-11-28) say T1 is a Hemera set up for TPU and T2 is the PLA tool,
  both direct drive. T1's X and Y offsets are the same numbers as T2's,
  so they have probably never been measured against each other. The T1
  macros change the bed temperature and the machine's speed limits and
  leave them changed, which a two-tool job has to allow for.
- **The route for Edwin**, each step tried offline: the OpenSCAD model
  names its materials; Edwin renders one STL per material and writes them
  into a 3MF with one extruder per body; the console slicer, with a
  three-extruder profile, writes `T1` and `T2` itself, one tool change a
  layer. After each change the new tool's first plastic goes into the
  slicer's wipe tower. The tool change doubles as the timelapse park.
- **Edwin's own priming wall does not carry over.** In six two-tool
  probe slices the slicer printed the walls last, not first: after all 26
  layer changes and tool changes in each, the first plastic landed on the
  part. The slicer's tower took it after 13 of 13 tool changes.
- **Six phases**, each with a gate, the first of them TPU alone on T1.
  The first two-material part is a strip of three small joints to pull
  apart by hand.

## 1. Are TPU and PLA+ compatible in one part?

### What is established

Two measured studies and one vendor, read on 2026-12-06 (links at the
end):

| Source | What was measured | Result |
|---|---|---|
| Materials 2021 | shear, PLA printed with TPU on a two-nozzle printer, PLA 200 C, TPU 210 C, 0.2 mm layers | mean shear strength 0.39 MPa with TPU on PLA and 0.37 MPa with PLA on TPU |
| Rapid Prototyping Journal 2023 | tension across the joint, Tough PLA with TPU 95A, six joint shapes | flat face to face 3.2 MPa; U shape 3.8; dovetail 4.2; T shape 5.2; overlap 5.6; TPU wrapped round the PLA 19.9. The paper calls the pair one of "low chemical affinity" |
| UltiMaker support page | vendor guidance | TPU 95A is not officially supported with any second material; PLA with it is "experimental", and the page points to interlocking |

For scale: TPU 95A printed in one piece broke at some 25 to 30 MPa in
the second paper (worked out from its figures, not quoted from it). So a
flat joint holds, but at about a tenth of the material's strength, and
it peels.

The second paper's figures were read from the page by two separate
passes that agree; I did not check its table by eye.

### What is only likely, or not known

- **Order of printing.** The first paper says the order and the surface
  pattern influence the bond, but its two means differ by 5%. Treat
  the order as a small effect. Likely, from forum reports only: a stiff
  PLA part standing on a soft TPU base wobbles and warps, so PLA goes on
  the bed and TPU beside it or on top where there is a choice.
- **Hotter TPU, less fan.** No controlled study of either for this pair
  was found. Hotter and slower helped a PETG and TPU joint on a Prusa XL
  (one forum report). Worth one trial each, after the first part.
- **PLA+ against plain PLA.** Not known. PLA+ is PLA with a toughener
  the makers do not name; no source says how it bonds to TPU. The
  studies used plain and "tough" PLA. The owner's two spools are the
  only test of the owner's two spools.

### Joints that make up for the weak bond

In the order the second paper ranks them, with what it means for a
design:

1. **Wrap one material round the other** (19.9 MPa): a TPU foot that
   goes round a PLA lip, a TPU tyre in a groove. The joint cannot open
   without tearing TPU.
2. **Overlap in Z** (5.6 MPa): the two bodies reach into each other in
   alternate layers over 3 mm, like fingers. Each tool then prints onto
   its own material in half the layers.
3. **A T or mushroom head** (5.2 MPa): a head wider than its neck, so it
   has to shear off to come out.
4. **A dovetail** (4.2 MPa): the paper does not count it as a true lock;
   soft TPU pulls out of it.
5. **A flat face** (3.2 MPa): only where nothing pulls on it.

PrusaSlicer 2.9.1 and later (2.9.2 is installed) can do a version of 2
without any modelling: `interlocking_beam = 1` weaves beams 0.8 mm wide,
two layers high, across every surface where two filaments meet. Prusa's
note names PLA, PETG and flexibles as the reason for it. The console
slicer accepts it (probed: each material's moves cross the boundary
where they did not before). It is off by default, and the plan keeps it
off for the first part so that the modelled joints are judged on their
own.

Rules of thumb for a model, from the above: bodies touch with no gap
(their STL faces coincide); a lock feature is at least 2 mm in its
smallest direction, five lines of plastic; an overlap is 3 mm deep.

### What each filament needs

| | PLA+ | TPU 95A |
|---|---|---|
| Nozzle | 205 to 230 C by maker (Sunlu 205 to 215, eSUN 210 to 230). Edwin's preset: 220 | 190 to 240 C by maker (Sunlu 190 to 230, Prusament 220 to 240). The Duet's `tpu.cfg`: 220 |
| Bed | 50 to 60 C. Edwin's preset: 60 | Sunlu 50 to 60 C; Prusament 55 to 75. `tpu.cfg`: 55 |
| Speed | Edwin's preset caps flow at 2 mm3/s, about 22 mm/s | makers give 20 to 80 mm/s; one guide caps flow at about 3.2 mm3/s. The preset's 2 mm3/s is inside all of it |
| Retraction, direct drive | 0.5 mm (preset) | short: `tpu.cfg` has 0.8 mm at 20 mm/s |
| Fan | preset: 35 to 100%, off for three layers | sources disagree, from moderate to full; `tpost1.g` switches T1's fan off. Start at 20 to 50% |
| Dry before use | not usually | yes: every maker read says so, 60 to 70 C for 4 to 8 hours. Wet TPU strings |

**One bed temperature: 55 C.** It is what the Duet's own TPU macro sets,
and it is inside both ranges. No source gives a figure for the pair
together.

**The bed surface matters for TPU.** Every maker read warns that TPU
grips smooth PEI hard enough to damage it, and recommends a glue stick
as a release layer or a textured or satin sheet. What the ToolChanger's
plate is, and whether TPU has been on it, is a question below.

**A tool standing idle.** TPU oozes and softens in a hot idle nozzle;
PLA cooks if held hot for long. No source gives a tested standby
temperature for either. The Duet's macro holds T1 at 180 C in its dock,
40 below printing; the plan gives T2 the same drop. With a tool change
every layer neither tool waits more than a layer.

## 2. What the machine needs

### What the Duet's files say

Source: `D:\Source\SymbolicTM\firmware\e3d_duet\` (SymbolicTM's archive
of the SD card, credentials removed; `config.g` dated 2026-11-28, the
`tfree` macros 2026-11-07) and `3DParts\duet_sys\`. These are copies.
Whether the Duet still matches them is for the owner to say, or for one
read of the card once no print is running.

| Tool | Heater and sensor | Extruder | Fan | Offset X, Y, Z | Dock (machine X) |
|---|---|---|---|---|---|
| T0 camera | none | | F2 | 2.4, 43.7, -28.0 | -10.5 |
| T1 | heater 2, PT100, limit 505 C; "hardened nozzle" | drive 4 (E1) | F4 | 21.9, 44.3, -6.05 | 75 |
| T2 | heater 3, thermistor, limit 305 C | drive 3 (E0) | F6 | 21.9, 44.3, -5.4 | 212.5 |
| T3 | none | | F8 | 2, 37, -32.72 | not a print tool |

- `sys/tpu.cfg` is headed "Material profile for TPU on Tool 1 (Hemera)",
  and `tpre1.g` and `tpost1.g` both run it. So the card expects **TPU on
  T1 and PLA on T2**.
- All four extruders are set to 409 steps/mm, the Hemera's figure, and
  the load macros are "for Hemera". So both print tools appear to be
  **direct drive**, which is what TPU wants. The known trouble with TPU
  is a Bowden tube, and nothing here suggests one.
- T1's nozzle size is not in the files.

### What the T1 macros do that a two-tool job must allow for

Read from the files; the firmware behaviour is from the RepRapFirmware
3.5.4 source.

1. **`tpre1.g` sets the temperatures itself**: the bed to 55 C and T1 to
   220 C active, 180 C standby, at every pick-up, whatever the job had
   set. `tfree1.g` sets T1's active temperature to 0 as it docks. So the
   job must set the bed and T1 again after every `T1`, then wait.
2. **`tpu.cfg` changes the whole machine and nothing changes it back.**
   It sets X and Y acceleration to 1000 mm/s2 (config: 6000), the top
   speed to 300 mm/s (config: 583), Z to 10 mm/s (config: 20) and the
   extruder's limits. These are machine settings, not T1's: after the
   first T1 pick-up T2 prints with them too, and they stay until the
   Duet restarts. Either the job puts `config.g`'s values back after
   each `T2` and at its end, or the macros change. A question below.
3. **`tpost1.g` primes over the bed.** It waits for T1, switches T1's
   fan off, pushes out 2 mm of filament where `tpre1.g` left the head
   (machine X75 Y150: the nozzle over the bed at about X97 Y194, the bed
   down at SafeZ), then wipes three strokes on the wire brush and ends
   at its far end, tool X341.5 Y167.4. That end point is Edwin's brush
   park. The 2 mm is about 40 mm of thread dropped on the back of the
   bed at every T1 pick-up.
4. **The firmware does not bring Z back after a tool change** (3.4 and
   later). The bed stays at SafeZ. Corrected 2026-12-06: the slicer
   writes a `G1 Z` after the first pick-up at the start of the file,
   but none after a tool change in the middle of a layer (read in the
   probe slices). The job must bring the bed back up itself after every
   change, and the check must insist on it.
5. **Nothing carries the fan over.** RRF switches no fan at a tool
   change. `tfree1.g` and `tfree2.g` switch the old tool's fan off;
   `tpost2.g` restores the fan with `M106 R1`, which is the speed at the
   last pause, not at the tool change (that is `R2`). And the slicer
   writes the new filament's `M106` before the `T` line, so it lands on
   the old tool. The job must set the fan after every tool change.
6. **`tfree2.g` homes Y** with the tool on before every T2 drop-off.
   Each T2 to T1 change therefore re-finds Y. Harmless if the switch
   repeats well; it would show as a small step between the materials.
7. **The mesh is cleared** at every change (`M561` in all the macros),
   as today. `G29 S1` follows every `T`.
8. **A tool that was never selected does not heat** (G-code dictionary:
   tools "will not start heating until they are selected"). `G10 P1 S R`
   at the start sets numbers only. The second tool would heat from cold
   at its first pick-up unless the start G-code puts it to standby
   (`M568 P1 A1`; from memory, to be confirmed on the Duet). The same
   reading means today's start line "preheat T2 in its dock" heats T2
   only once it is picked up. Harmless, and not changed here.

### Tall parts

A two-tool job is refused above SafeZ less 5 mm (60 mm) for now. Below
SafeZ every change drops the bed to SafeZ and the tools pass well clear.
Above it the guarded macros skip that move, and the change is made with
the nozzle at print height; T1's nozzle hangs 0.65 mm lower than T2's
(Z -6.05 against -5.4), so it would come out of its dock below the top
of the part. The archive's `tpre1.g` and `tpre2.g` also lack the SafeZ
guard that the README says all eight macros have, and
`duet.park_guarded` reads only `tfree`. Both are reasons to leave tall
two-tool parts until the rest works.

### Offsets and their calibration

`config.g` gives T1 and T2 the same X and Y, 21.9 and 44.3. Two tool
plates are not alike to a tenth of a millimetre, so T1's are most likely
T2's numbers copied. Any error shows directly: a step at the joint, and
a gap or a ridge where the materials meet. T1's Z (-6.05) carries no
note of how it was found; T2's has a history of trims in its comment.

How to measure, in order of cost:

1. **Z, one tool at a time.** A single-layer pad 30 mm square with each
   tool, 0.35 mm nominal. Measure with calipers; the difference from
   0.35 is the Z correction. Done for T1 in phase 1.
2. **X and Y, a printed vernier.** T2 prints a comb of ten teeth at a
   2.0 mm pitch; T1 prints a comb at 2.1 mm facing it. The pair of teeth
   that line up reads the offset to 0.1 mm. One pair of combs along X
   and one along Y, single layer, two tool changes. Phase 4.
3. **The camera tool** could measure two printed crosses in one picture.
   That is SymbolicTM's kind of work and is left as an idea.

The corrections go into `config.g` (`G10 P1 X.. Y.. Z..`), which says
offsets live only there. Edwin reports the numbers; the owner edits the
file. Edwin does not compensate in the slicer, so there is one place for
the truth.

### Temperatures and ooze

| | T1, TPU | T2, PLA+ |
|---|---|---|
| Active | from the filament preset (first try 220, the macro's figure) | 220 first layer, 215 after |
| Standby in the dock | 180 (set by `tpre1.g` and `tfree1.g`) | 180 (proposed: the same 40 C drop) |
| Leaving the part | slicer retracts 1 mm; `tfree1.g` 2 mm more | slicer retracts 1 mm |
| Coming back | `tpost1.g` primes 2 mm and takes back 0.5; brush; then the tower | brush; then the tower |

Each change waits for the new tool to climb the 40 C back, some 15 to
30 s. A smaller drop is quicker and oozes more; that trade is tuned once
parts print.

## 3. What has to change in Edwin

Everything below is new code on a new path. A job with one material
goes through `prepare`, `check`, `frame_parks` and the priming wall
exactly as today. The probes ran against commit 79ee4b7. While this was
written another session committed 5dd0762: the timelapse now takes its
frame on a signal from the job (`global.frameAt` goes up after the
`M400` at the park, `global.frameLeft` follows after the stand) and no
longer on the carriage's position, and a new `toolchanger.wall_first`
moves the wall's G-code to the front of a layer where the slicer left it
till last. Both bear on this plan and are taken up where they matter.

### What the probes showed

A 60 x 20 x 3 mm strip, half PLA and half TPU with a dovetail between,
written in OpenSCAD and sliced some twenty ways with
`prusa-slicer-console` 2.9.2 and Edwin's three presets. The scripts and
files are in the scratch folder named at the end.

| Tried | Seen |
|---|---|
| Two STLs given to the console | no option assigns an extruder to a file; `--merge` keeps them separate objects (source read). A 3MF is the route |
| A 3MF written by a script: one object, two volumes, `extruder` 2 and 3 | sliced without complaint. With three extruders in the profile, extruder n is written as `T(n-1)`, so the file says `T1` and `T2`, the machine's own numbers, and `T0` never appears |
| Order of tools | each layer starts with the tool that ended the one before: one change a layer (14 layers, 14 changes) |
| `toolchange_gcode` holding `T[next_extruder]` | the slicer writes no `T` of its own. `[previous_extruder]`, `[next_extruder]` and `[layer_z]` are filled in. The block is also written once at the start, with previous -1 and Z 0 |
| Absolute E (today's setting) | no `G92 E0` follows the custom tool change, while `tfree1.g` and `tpost1.g` move the extruder inside the macros: the next absolute move would be wrong. Relative E is clean, and the tower demands it |
| Bed temperature | `M190` takes the first tool's figure, `M140` at layer 2 takes that of the tool then printing. Both filaments must carry the same bed figures |
| `ooze_prevention` | writes the standby figure into the tool's active temperature, then a bare `M116`. Not usable with RRF's own standby. Left off |
| Edwin's priming wall, one per tool: as two objects (first or last in the model, at three places) and as bodies of the part | in all six slices the walls are printed last in each tool's run: 26 of 26 first plastics, after layer changes and after tool changes, land on the part |
| The slicer's wipe tower (`wipe_tower = 1`) | first plastic on the tower after 13 of 13 tool changes. A layer with one tool starts on the tower (4 of 4). A layer with two starts on the part |
| What the tower needs | relative E; supports on "the current extruder" (`support_material_extruder = 0`, and the interface one); `single_extruder_multi_material_priming = 0`, or it draws priming lines along the front edge with an extra tool change. Its place comes from a small file in the 3MF (probed: asked for X60 Y150, built at X60..80 Y150..156); it cannot be set on the command line |
| The tower's cost | 20 x 6 mm on the bed, 0.46 g of 3.9 g, three minutes of 31 for the strip |
| `retract_length_toolchange` | the printer preset has 10 mm, an MMU figure. Set to 1: `G1 E-1` before the change, `G1 E1` on arrival at the tower |
| `interlocking_beam = 1` | accepted; moves of each material appear across the boundary |
| `toolchanger.check` on the result | refuses it: "heats T1, which this job never uses", "extrudes with T1 on the carriage" |
| `toolchanger.frame_parks` on the result | works as it is: 14 brush parks, one a layer |
| `part.estimate` | reads `filament used [g] = 0.00, 2.16, 1.74` as 0.0 g: it takes the first number, the camera's |
| BlenderReality's parser | reads every extruding move as one set of lines; it does not know tools |
| Two walls put by mistake in the same place | the console died with an access violation and still left a G-code file. `prusa.slice_model` already treats a non-zero exit as a failure |

### The model: which body is which filament

A two-material part is one `.scad` with a `material` parameter:

```
material = "all";            // "all", "pla" or "tpu"
module pla() { ... }
module tpu() { ... }
if (material == "pla") pla();
else if (material == "tpu") tpu();
else { color("orange") pla(); color("dimgray") tpu(); }
```

- `part.py preview` draws `"all"`, in two colours.
- `part.py render` writes `<name>.pla.stl` and `<name>.tpu.stl`
  (`-D material="pla"`, and so on). Each must be manifold. The two must
  not overlap: the volume of `"all"` must equal the sum of the two within
  a tenth of a percent, or the render is refused. The bodies keep the
  model's own coordinates, so they meet where the model says.
- Which tool holds which material is not the model's business. A small
  new file, `profiles/tools.json`, says what is loaded: tool 1 "tpu"
  with `filament_tpu.ini`, tool 2 "pla" with `filament.ini`. It is
  edited when a spool is changed, and the estimate line repeats it at
  every print ("T1 TPU 2.2 g, T2 PLA+ 1.7 g"), so a wrong entry is seen
  before the yes.
- A part with no `material` parameter is a one-material part, as now.

### The 3MF

`prusa.write_project(bodies, path, tower)`: about eighty lines, tried in
the probe. One object, one mesh, each body a run of triangles with its
extruder in `Metadata/Slic3r_PE_model.config`; the vertices already in
bed coordinates; sliced with `--dont-arrange`, like the walled model
today. The tower's place goes in
`Metadata/Prusa_Slicer_wipe_tower_information.xml`.

### The profile

The three presets load as today, then one more file written for the job,
`<name>.T1T2.multi.ini`, with what a two-tool job changes:

- three extruders (`nozzle_diameter = 0.4,0.4,0.4`; the first is the
  camera and is never used);
- the per-filament keys as lists, built from `tools.json`'s presets:
  temperatures, the one bed temperature, fan, retraction, density,
  maximum flow, filament type;
- `use_relative_e_distances = 1`; `retract_length_toolchange = 1`;
- `wipe_tower = 1`, `single_extruder_multi_material_priming = 0`,
  `support_material_extruder = 0`,
  `support_material_interface_extruder = 0`, `ooze_prevention = 0`;
- the start, end and tool-change G-code below.

New preset: `profiles/filament_tpu.ini`, a copy of `filament.ini` with
the TPU column of the table in section 1. `wipe_tower_extruder` stays
out of every file: loading it crashes the console (already known).

### The tool change, line by line

The slicer's `toolchange_gcode` is two lines: a comment Edwin can find,
with the tools and the layer height in it, and `T[next_extruder]`. A new
`toolchanger.prepare_multi` then writes each change out in full. Python
does it, not the slicer's template, because the fan speed is not
available to the template and because Python can be tested.

A change from T2 to T1 at layer height z:

```
G1 E-1                       slicer: draw back before leaving the part
T1                           tfree2 (bed to SafeZ, home Y, dock), tpre1, tpost1
M140 S55                     the bed, which tpre1 has just reset
G10 P1 S220 R180             T1's temperatures, which tpre1 has just reset
M116 P1                      wait for T1 only
G1 X300 Y167.4 F10000        the brush, bed still down at SafeZ
G1 X341.5 F5000 / G1 X300 F5000     four strokes, as at the start today
G1 X280 F10000               off the brush, to the staging point
G29 S1                       the height map, cleared by the macros
G1 Z<z> F1200                the bed back up to the layer
G1 X341.5 F5000              out through the brush to the park
M400
set global.frameAt = ...     the signal: the head is at the park
G4 P{global.frameDwell}      stand for the timelapse frame
set global.frameLeft = ...   the signal: the stand is over
G1 X280 F5000                back through the brush
M106 S<last fan speed>       the fan, which nothing carried over
...slicer: travel to the tower, prime 1 mm, purge, then the part
```

- The first block of the file (previous tool -1) becomes today's start:
  pick up, wait, four strokes, `G29 S1`, lift. No frame.
- The start G-code before it: `T-1`, bed, both tools' temperatures, the
  waiting tool put to standby, `G28`.
- The end: lift, both heaters off, `T-1`, bed off, motors off.
- If the owner chooses it (question 5): the machine's own speed limits
  written after each `T2` and at the end.

### Priming after a tool change: the three ways compared

| | For | Against |
|---|---|---|
| Edwin's priming wall, one per tool | each wall is one material, so it cannot come apart; it is the method adopted on 2026-12-06, with the park at the back left | the slicer prints the walls last in a two-tool job (26 of 26), so every layer needs its G-code reordered. `wall_first` (commit 5dd0762, not yet printed) does that for one tool and absolute E; it would have to learn a tool's run inside a layer, and each change would need a `G92 E0` after the macros |
| The brush alone: purge at its far end, wipe, go | no room taken on the bed | 150 to 300 mm from the brush to the part with a primed nozzle. `brush_tube` printed that way with one tool: threads on the plate and a bump, and the wall was adopted because it did better |
| The slicer's wipe tower | the slicer sends each new tool there first, by design, and did 13 of 13 times; a one-tool layer starts on it as well | with a change every layer the tower is a TPU layer on a PLA layer on a TPU layer: it stands on the very bond under test. It is low and wide, and the flat bond measured above is ample for a 20 x 6 mm block that nothing pulls on, but that is likely, not seen |

**Recommended for the first trial: the brush and the tower together.**
The brush wipes the tip, the tower takes the first plastic, and no
G-code is moved. The choice is close, and it is the owner's (question
9): the walls are the adopted method and each is one material, but they
lean on a reordering step that is itself new and not yet printed. If the
tower comes apart on the first part, the walls with `wall_first`
extended are the next thing to build.

Where the tower stands: Edwin places it as it places the wall, with
`toolchanger.prime_wall`'s arithmetic, on the line from the part towards
the brush staging point and 16 mm clear of the part. The head then
comes off the brush, reaches the tower, and only then the part. The
check keeps the tower and the part away from the spot where `tpost1.g`
drops its 2 mm (about X97 Y194) and from the staging point.

### The timelapse: the tool change is the park

At a tool change the head leaves the picture anyway, and the wipe ends
at the brush park that the timelapse already uses (machine X319.6
Y123.1). So:

- **A layer with a tool change** gets its frame there, as in the block
  above. The bed is brought back to the layer height first, so the
  picture matches every other frame. The frame is asked for the way
  every park asks for it since 5dd0762: the job raises `global.frameAt`
  after the `M400` and sets `global.frameLeft` after the stand
  (`toolchanger.frame_signal_code`, `frame_left_code`). `timelapse.py`
  needs no change. The layer change of such a layer gets no park.
- **A layer with one tool** gets today's brush park at its layer change
  (`frame_parks`, unchanged), and then starts on the tower.

One frame a layer either way, and the first plastic after every park is
on the tower. `frame_parks` gains one rule: no park at the start of a
layer that holds a tool change. The frame of a two-tool layer shows the
layer half done, one material ahead of the other.

Not known: that T1 clears the brush and the park as T2 does. `tpost1.g`
takes T1 along the same stroke at every pick-up, which says it does, but
Edwin's clearances were judged with T2 on (`FRAME_PARK_TOOLS = (2,)`).
A look by hand with T1 cold settles it (phase 1).

### The checks

`toolchanger.check_multi(text, tools)`, refusing a file unless:

- it starts with `T-1`, ends with `T-1`, and turns both heaters off;
- only the job's tools are selected or heated; T0 never;
- extrusion is relative (`M83`) from the first tool change on;
- after every `T<n>` and before any plastic: `G10 P<n>` with an active
  temperature of 170 C or more, `M116 P<n>`, `M140`, `G29 S1`, and an
  `M106` or `M107`;
- the first plastic after every tool change lands on the tower (Edwin
  writes the tower's rectangle into the file, as it does the wall's);
- the print area, tower included, is on the bed, off the staging point
  and off the `tpost1.g` prime spot;
- the part is no taller than SafeZ less 5 mm;
- there is one frame park for every layer;
- the count of tool changes equals the slicer's own `total toolchanges`;
- no arcs, no `M104` or `M109` without a tool (as today).

The summary gains, per tool: extruding moves, temperature, grams; and
the number of changes and where the tower is.

Before the print (`agent.print_job`): the preflight for both tools; the
park check on `tfree` and `tpre` of both; the night heat-off for both
heaters. `watch` reads the mesh at the first layer as now.

### The estimate

- Grams per tool from the slicer's lists, and the tower's share:
  "T1 TPU 2.2 g, T2 PLA+ 1.7 g, of which tower 0.5 g".
- Time: the slicer's, plus the changes, plus the parks of one-tool
  layers. The slicer knows nothing of a tool change. By the macros'
  moves one costs of the order of a minute: two Z trips of up to 65 mm,
  the Y home, the dock moves and their dwells, 40 C of reheating, the
  wipe. A constant, `TOOL_CHANGE_S`, is measured in phase 3. For the
  strip that is some 14 minutes on top of the slicer's 31.

### The Blender pictures

`part.render_blender` splits the G-code by tool (the other tool's
extruding moves turned into travels), parses each half with
BlenderReality's own parser and deposits them in two colours, PLA+ in
today's orange and TPU dark grey, tower included. BlenderReality is not
changed. The OpenSCAD preview is already in two colours from the model.

### Names and commands

- The job file is `<name>.T1T2.gcode`. `part.stem` and the three places
  that read the tool from the name learn the longer tag.
- `--tools 1,2` is worked out from the model and `tools.json`, not
  typed. `--tool` stays for one-material jobs.
- `/part` gains a section: the `material` convention, the joint rules of
  section 1, and the question at the yes, which names both filaments,
  their grams, the tower and the number of tool changes.

## 4. A first test part and the phases

### The part: `bond_strips`

Three strips side by side in one job, each 50 x 10 x 3 mm, half PLA+ and
half TPU, 5 mm apart. The slicer prints all of one material in a layer
before changing, so three strips cost no more changes than one: 14
layers, 14 changes, about 5 g, under an hour.

| Strip | Joint | What it tells |
|---|---|---|
| A | flat face | the bare bond of these two spools |
| B | a T head, 6 mm wide on a 3 mm neck | a mechanical lock in the plane |
| C | fingers 3 mm long, alternating every two layers | the overlap joint, and each tool printing onto the other's material |

Read off the part: pull each strip apart by hand and note where it
parts; the step across each joint (X and Y offset between the tools);
the thickness of each half with calipers (Z offset); the state of the
tower; whether either material left threads on the other.

### The phases

Each ends at a gate: what was built, what the tests show, and then the
owner's word before the next. Nothing is printed without an explicit yes
and `--timelapse`.

| Phase | Delivers | Verified offline by | Printer |
|---|---|---|---|
| 0. The owner's answers | the questions in section 5 settled; `profiles/tools.json` and `filament_tpu.ini` written from them | reading | none; one read of the Duet's macros if the owner wants the archive confirmed |
| 1. TPU alone on T1 | a one-material TPU job through today's code with `--tool 1`: the T1 lines the macros force (bed and temperature set again after the pick-up), T1 allowed at the parks once its clearance is seen | tests on the fake Duet; the sliced file read by eye | T1 cold at both park points by hand; then a 30 mm single-layer pad and a 20 mm cube in TPU. Shows that T1 prints, its Z offset, and how TPU leaves the plate |
| 2. Two materials, sliced | the `material` convention, the 3MF writer, the multi profile, `prepare_multi`, `check_multi`, the tower placement, the estimate, the two-colour pictures, the file name; `bond_strips` taken to checked G-code | new tests: the checks refuse a file with each rule broken in turn; the slicing test runs the strip end to end and counts changes, tower-first and parks; the existing tests pass | none. The gate shows the pictures, the estimate and the tool-change block |
| 3. Tool changes, no part | a rehearsal file: start, three changes each way with wipe, park and frame, end. Nothing is printed on the bed | the same checks | run on a yes with the owner there. Gives `TOOL_CHANGE_S`, the frames at the park with each tool, and a read of bed, fan, temperatures and speed limits after each change |
| 4. Offsets | `tool_vernier`, the two combs of section 2, as a standard part | sliced and checked like any part | printed on a yes; the owner reads the combs and edits `config.g`; printed again to confirm |
| 5. The first two-material print | `bond_strips` | already checked in phase 2; sliced again with the measured offsets | printed on a yes. The owner's verdict on the three joints, the tower and the timelapse decides what phase 6 is |
| 6. Into use | `/part` and the README updated; then, one at a time: `interlocking_beam`, hotter TPU, a real part | tests | each print on its own yes |

Phase 2 is the bulk of the code and is well specified by this
document: work for the ordinary model, not the expensive one. Phases 1
and 3 are where the machine can surprise.

## 5. Open questions for the owner

**Answered 2026-12-06.** The answers, and the test plan that follows
from them, are in `PLAN_dual_print_tests.md`. In short:

1. Duramic PLA+ on T2, Hatchbox black TPU on T1.
2. Both Hemeras, both 0.4 mm; T1 is built for higher temperatures.
3. X and Y: the same engineering as T2. Z -6.05: origin not remembered;
   find it by a paper touch, then an increment test.
4. Spring steel plate; TPU has printed on it; glue stick is fine; PLA
   as the base of a two-material print.
5. Change the macros: one sensible set for one-tool and two-tool jobs,
   no settings bounced back and forth. Nothing else uses T1.
6. Prime and wipe at the brush at each pick-up; sensible standby
   temperatures; a PLA tower and a TPU tower.
7. Explained in the test plan (`M106 R1` is the speed at the last
   pause, `R2` the speed before the tool change).
8. Not known: read the macros from the Duet, when it is free.
9. Two small blocks, one per material, not the wipe tower.
10. The park at the layer change only; an extra image at the tool
    change is a possible extra.
11. No experience: 150 C to start, from what others use; tested.
12. Not known; it has sat in open air. Dry it first.
13. By hand.

These overrule three recommendations above: the slicer's wipe tower
(section 3, "Priming after a tool change"), the frame at the tool
change ("The timelapse"), and the job setting the bed, temperatures and
speed limits again after each change ("The tool change, line by line").
Those sections are left as written, as the record of what was proposed.

The questions as asked:

1. **What is loaded where, today?** The card's files say TPU on T1 and
   PLA on T2. Is that so, is the PLA on T2 the PLA+, and which makes are
   they (for the temperatures and the drying)?
2. **Are T1 and T2 both Hemeras, and what nozzle is on T1?** The plan
   assumes direct drive on both and 0.4 mm on both.
3. **T1's offsets.** X21.9 Y44.3 are T2's numbers exactly. Measured, or
   copied? And how was Z -6.05 found?
4. **The plate.** What surface is it, has TPU been printed on it, and
   is a glue stick acceptable as a release layer?
5. **The T1 macros reset the bed to 55 C and T1 to 220/180, and
   `tpu.cfg` leaves the machine at TPU's speed limits** (X and Y
   acceleration 1000, Z 10 mm/s) for every tool until a restart. May
   Edwin's job file set its own temperatures after each change and put
   `config.g`'s limits back after each `T2` and at the end? Or would you
   sooner change the macros? Does SymbolicTM use T1 and count on them?
6. **`tpost1.g` pushes out 2 mm of TPU over the back of the bed** (about
   X97 Y194) at every pick-up. Leave it and keep parts clear of that
   spot, or move the prime to the far end of the brush, where `wipe.g`
   purges?
7. **`tpost2.g` has `M106 R1`.** `R2` is the tool-change value. Edwin
   sets the fan itself either way; is `R1` meant?
8. **Are the guarded `tpre` macros on the Duet?** The archive's
   `tpre1.g` and `tpre2.g` lack the SafeZ guard. Two-tool parts are held
   to 60 mm regardless.
9. **The wipe tower in place of the priming wall for two-tool jobs.** A
   second small block on the plate, in both materials. Acceptable? The
   wall stays for one-tool jobs.
10. **The frame at the tool change**, at the brush park with the bed
    brought back up, and no park at that layer's start. Acceptable, or
    do you want the park at every layer change kept as well?
11. **Standby 180 C for both tools**, a 40 C drop. Any experience that
    says otherwise?
12. **Is the TPU dry, and is there a way to dry it?**
13. **How should a joint be judged**: by hand, or is there a spring
    balance to put a number on it?

## What was checked, and what was not

Checked: Edwin's code and documents; the archived card files; the
console slicer's behaviour, by slicing (every row of the probe table);
the firmware and slicer behaviour marked as from source, read at the
3.5.4 and 2.9.2 tags by a research pass; the material sources marked as
read, with the three key figures read a second time.

The tests: `python -m pytest tests -q` gives 98 passed at commit 5dd0762
with this file added. This plan adds one file, this one.

Not checked: anything on the printer. That the Duet's files match the
archive. That T1 clears the brush and the parks. `M568 P1 A1` on this
firmware. The time a tool change takes. That TPU prints on T1 at all
through Edwin. The second paper's table by eye. Several makers' data
sheets would not open (eSUN, Polymaker, Bambu's wiki); their figures
above come from pages that did.

The probe scripts (the OpenSCAD strip, the 3MF writer, the slicing
variants and the small analysers) and the nineteen sliced files are
in the session's scratch folder,
`C:\Users\User\AppData\Local\Temp\claude\s\325315798630\scratchpad\mf\`,
which a reboot may clear; the scripts are copied to the shared notes
folder of this group of sessions. None of it is in the repo.

## Sources

- Materials 2021, 14(21), 6464, "The Influence of 3D Printing Parameters
  on Adhesion between Polylactic Acid (PLA) and Thermoplastic
  Polyurethane (TPU)": https://pmc.ncbi.nlm.nih.gov/articles/PMC8585249/
- Rapid Prototyping Journal 29(11), 2023, "Investigation on the
  mechanical performance of mono-material vs multi-material interface
  geometries using fused filament fabrication":
  https://www.emerald.com/insight/content/doi/10.1108/RPJ-07-2022-0221/full/html
- UltiMaker, material combinations:
  https://support.ultimaker.com/articles/Knowledge/1667337612195
- Prusa, PrusaSlicer 2.9.1 and beam interlocking:
  https://blog.prusa3d.com/prusaslicer-2-9-1-smarter-sequential-printing-stronger-multi-material-interlocking_111458/
- Prusa, combining materials on the XL:
  https://help.prusa3d.com/article/combining-materials-xl_498103
- Prusa, Prusament TPU 95A guide:
  https://help.prusa3d.com/article/prusament-tpu-95a-material-guide_899653
- Sunlu PLA+ and TPU 95A pages: https://sunlu.com/products/pla-plus-filament
  and https://sunlu.com/products/tpu-95a-flexible-filament
- eSUN PLA+ as listed by SimplyPrint:
  https://simplyprint.io/filaments/esun-3d/pla-plus
- MatterHackers, printing TPU:
  https://www.matterhackers.com/about/printing-with-tpu-and-flexible-filaments-a-modern-and-practical-guide
- Prusa forum, PETG with TPU and beam interlocking on an XL:
  https://forum.prusa3d.com/forum/original-prusa-xl-tool-changer-general-discussion-announcements-and-releases/beam-interlocking-with-petg-and-tpu
- RepRapFirmware 3.5.4 source (`GCodes4.cpp` tool-change states,
  `GCodes2.cpp` M106, M561, M207): https://github.com/Duet3D/RepRapFirmware/tree/3.5.4
- PrusaSlicer 2.9.2 source (`GCode.cpp`, `GCode/ToolOrdering.cpp`,
  `GCode/WipeTower*.cpp`, `Format/3mf.cpp`):
  https://github.com/prusa3d/PrusaSlicer/tree/version_2.9.2
