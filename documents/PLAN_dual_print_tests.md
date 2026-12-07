# Test plan: printing in two filaments, TPU on T1 and PLA+ on T2

Written 2026-12-06. Status: the offline tests O1 to O6 are built and
pass (section 6, "The offline build, as delivered"); everything on the
printer is still to do. Nothing was sent to the printer or the Jetson
(the printer was in use). It follows `PLAN_multi_filament.md` and the owner's
answers to its thirteen questions, given the same day. Where the two
differ, the answers win and this document says so.

The owner's words: "Ok make a test plan for dual printing. The printer is
being used for something else right now, so no messing with the printer."

## The short of it

- **Three groups of tests, in order.** Offline tests (O1 to O7) need no
  printer and can be built and run now. One job is the owner's, away
  from the printer: dry the TPU (D1). The printer tests (P0 to P10)
  wait until the printer is free, and each runs on its own explicit yes
  with the owner in the room.
- **The answers change four things in the design.** The macros change,
  so that Edwin does not have to undo them in every job. Each material
  gets its own small priming tower, in place of the slicer's wipe
  tower. Each pick-up primes and wipes at the brush. The timelapse
  parks at the layer change only, as it does today.
- **Two towers work, on paper.** The slicer prints the towers last in
  each tool's turn, which is the wrong way round. A probe today showed
  that each tower's G-code stands on its own in every turn of three
  test slices and can be moved to the front, the way `wall_first`
  already does for one tool.
- **Standby: start at 150 C for both tools.** Prusa's own tool changer
  idles PLA and flexible filament at 70 C. Duet users report 140 to
  150 C for PLA. Nobody was found who holds an idle tool at 180 C by
  choice. Test P4 measures the reheating time on this machine and
  settles the figure.
- **The first plastic from T1 is not a print.** It is a cold touch on
  paper to find T1's height against T2's, then a row of small TPU pads
  at stepped heights.

## 1. What the answers settle

| # | The answer | What follows |
|---|---|---|
| 1 | Duramic PLA+ on T2, Hatchbox black TPU on T1 | The presets are written for these two (section 2) |
| 2 | Both Hemeras, both 0.4 mm; T1 is built for higher temperatures | One nozzle size in the profile; T1's limit of 505 C is the PT100's, not a setting to use |
| 3 | T1's X and Y are the same engineering as T2's; nobody remembers where Z -6.05 came from | X and Y are measured with the vernier (P8). Z is found first by a paper touch (P2), then by stepped pads (P6) |
| 4 | Spring steel plate; TPU has printed on it; glue stick is fine; a PLA base under TPU on a dual print | Two-material parts put PLA on the plate and TPU on PLA. The TPU tower stands on a PLA foot. TPU alone (P6) goes on glue stick |
| 5 | Change the macros. Nothing else uses T1. One sensible set for one-tool and two-tool jobs, no settings bounced back and forth | Section 4. `tpu.cfg` is retired; the machine keeps `config.g`'s limits for both tools |
| 6 | Prime and wipe at the brush at each pick-up; sensible standby; a PLA tower and a TPU tower | `tpost1.g` and `tpost2.g` prime at the far end of the brush and wipe. Two towers (section 5) |
| 7 | "I don't know what this code means" | Section 3 explains `M106 R1` and `R2`. Proposed: the macros leave the fan alone and the job sets it |
| 8 | "Why not look at the macros on the Duet directly?" | P0 reads them, once the printer is free. It is a read only |
| 9 | Two small blocks, one per material, quicker than the wipe tower; may differ per material; start with two towers and a wipe | Section 5. The slicer's wipe tower is dropped |
| 10 | The park at the Z layer change only; an extra image at the tool change is a nice extra | Parks stay where they are today. The extra image is a follow-up (P10) |
| 11 | No experience; pick a reasonable value for both; what does the internet say | Section 2: 150 C to start, P4 to settle |
| 12 | Unknown; it has sat in open air for ages | Treat it as wet. D1, before any TPU is judged |
| 13 | By hand | A five-step scale, section 7 |

Three recommendations of `PLAN_multi_filament.md` are overruled by
these answers: the slicer's wipe tower (now two towers), the frame taken
at the tool change (now at the layer change only), and Edwin setting the
bed, temperatures and speed limits again after every change (now the
macros stop changing them).

## 2. Starting figures

"Read" means a page was opened and the figure seen. "Snippet" means a
search summary only. Every figure here is a start, and the test that
tunes it is named.

| | T1, Hatchbox TPU | T2, Duramic PLA+ | From | Tuned by |
|---|---|---|---|---|
| Nozzle, printing | 225 C | 220 C (today's) | Hatchbox 190 to 235 C (snippet; their page refused to open). Duramic PLA+ 220 +/- 10 C (snippet) | P6 for TPU; T2 is not changed |
| Nozzle, standby in the dock | 150 C | 150 C | below | P4 |
| Bed, two-material job | 55 C | 55 C | Duramic bed 25 to 60 C (snippet); TPU needs none | P9 |
| Bed, one-material job | 50 C, on glue stick | 60 C (today's) | Polymaker: TPU clings hard to textured PEI at 40 to 50 C and wants a release layer (read) | P6 |
| Top speed | 25 mm/s, as PLA | 25 mm/s (today's) | Edwin's profile is already slow | P6 |
| Flow limit | 2 mm3/s, as PLA: about 22 mm/s at 0.2 mm layers | 2 mm3/s (today's) | the print preset's limit covers both | P6 |
| Retract | 0.8 mm | 0.5 mm; the same at a tool change | probes | P6, P9 |
| Fan | off for three layers, then 20 to 50 % | today's | the earlier plan | P6 |
| Prime at a pick-up | take up the dock retract, then 5 mm | take up the dock retract, then 3 mm | a guess | P4 |
| Tower | 15 x 2.5 mm, on a PLA foot | 15 x 1.67 mm, today's wall | the owner: they may differ | P8, P9 |
| Machine limits | `config.g`'s, both tools | `config.g`'s | the owner: no bouncing | P6 |

### Standby: what the internet says

- **Prusa XL, the nearest machine to this one.** Its profiles set
  `idle_temperature = 70` for PLA, for PETG and for every flexible
  filament (read, in Prusa's profile file, version 2.5.18). Generic PLA
  prints there at 215 to 220 C and generic flexible at 230 C, so the
  drop is 145 to 160 C. Prusa's guide says to leave it on: a tool held
  at printing temperature oozes, the plastic in the nozzle degrades and
  it can clog (read).
- **Duet users.** A Duet forum regular says PLA wants "a very low
  standby temperature" and uses 140 C in his example; a user there held
  PLA at 150 C (both read). His figure for where PLA starts to break
  down, about 140 C, is from his memory, not a data sheet. He purges 20
  to 30 mm after PLA has sat at printing temperature for half an hour.
- **Others.** Snapmaker's tool changer parks at about 70 C and Bambu's
  two-nozzle machine at about 60 C (snippets only).
- **Not found.** Any figure for TPU on a Duet tool changer. Any E3D
  sample macro with tuned values. A measured heating rate for a Hemera.

What it adds up to: everyone who publishes a figure idles well below
printing temperature, between 70 and 150 C. The cost is the wait to heat
back up at every pick-up, and here there is a pick-up every layer. 150 C
is the warm end of what people use, so it costs the least time. It is
below the 170 C at which the Duet allows extrusion, so a tool at standby
cannot push plastic by mistake. P4 measures the wait from 150, 110 and
70 C and looks at the nozzle after it has sat. The lowest standby whose
wait is acceptable wins. If the wait is long at any of them, the fix is
to warm the next tool a little before its turn (P10), not a hot standby.

## 3. `M106 R1` and `M106 R2`

`M106` sets the part cooling fan. `M106 S128` is half speed. With no `P`
it means the fan of whichever tool is on the carriage.

RepRapFirmware adds an `R` word that most lists of G-codes leave out,
because it belongs to this firmware. It means "put the fan back to a
speed you remembered":

- `M106 R1`: the speed the fan had when the print was last **paused**.
  It is meant for `resume.g`.
- `M106 R2`: the speed the fan had just before the most recent **tool
  change**. It is meant for `tpost`. The firmware's author: "M106 R2
  means restore the speed of the print cooling fan to what it was just
  before the most recent tool change" (Duet forum, read).

So `tpost2.g`, which has `M106 R1`, sets T2's fan at every pick-up to
whatever it was at the last pause. If the job never paused that is
probably nothing at all. It reads like a line carried over from an older
firmware, where a bare `R` did the tool-change job. It has done no harm
in one-tool jobs, because the slicer sets the fan itself a layer or two
later.

In a two-tool job the fan does matter, because RepRapFirmware does not
move the fan setting from one tool to the next, and the slicer writes
the new filament's fan speed just before the `T` line, where it lands on
the tool that is leaving.

**Proposed: one place sets the fan, and it is the job.** Each `tfree`
switches its own tool's fan off, as now. Neither `tpost` touches the
fan: the `M106 R1` comes out of `tpost2.g`. Edwin writes the fan speed
after every tool change, where a test can see it. `R2` in the macros
would also work, but it would lean on the order in which the slicer
happens to write its lines.

## 4. The macro changes

The owner's rule: one set of macros that is right for a one-tool job and
a two-tool job, with good figures set once.

The principle that gives: **a tool-change macro moves the tool and
nothing else.** It does not set a temperature, the bed, a speed limit or
the fan. The job sets temperatures once, at its start. The filament
preset carries what differs between materials. The machine's limits are
`config.g`'s for every tool.

The descriptions below are from the archive copy of the card
(`D:\Source\SymbolicTM\firmware\e3d_duet\`, 2026-11-28). The final files
are written from the Duet's own, read in P0, and shown as a diff before
anything is uploaded. Each old file is kept so that going back is one
upload.

| File | Now | Proposed | Why |
|---|---|---|---|
| `tpre1.g` | sets the bed to 50 C and T1 to 250 C, runs `tpu.cfg`, then sets T1 to 220 active and 180 standby | none of that: clear the mesh, go to the dock, as `tpre2.g` does; with the SafeZ guard if the Duet's copy lacks it | a pick-up must not change what the job set |
| `tpost1.g` | runs `tpu.cfg`, waits for T1, fan off, pushes 2 mm out over the back of the bed, wipes | if T1 is set hot: wait for it, go to the far end of the brush, prime, retract, wipe. If T1 is cold: nothing | the owner's answer 6. Cold pick-ups are needed for P2 and P3 |
| `tpost2.g` | `M106 R1` only | the same as `tpost1.g`, for T2 | one behaviour for both tools; section 3 for the fan |
| `tfree1.g` | retracts 2 mm, sets T1's active temperature to 0 and standby to 180, docks fast with no dwell | retract 2 mm, fan off, dock the way `tfree2.g` does (slow seat, dwells, the Y home). No temperatures | it was wiping out the job's temperature at every drop-off. Whether T1 needs the Y home that T2 has is a question for the owner (section 9) |
| `tfree2.g` | homes Y, seats slowly, fan off | add the 2 mm retract, so both tools wait in the dock the same way | less ooze in the dock; `tpost2.g` takes it up again |
| `tpu.cfg` | TPU temperatures, firmware retraction, pressure advance, and the machine's jerk, speed and acceleration, never put back | not run by anything; kept on the card, unused, until P6 has passed | temperatures and retraction come from the slicer; the limits were the bouncing |
| `config.g` | T1 standby not set; T1's Z -6.05 | only what the tests find: T1's Z (P2, P6), X and Y (P8) | offsets live only there; the owner edits it |

Left alone: `tpre0.g`, `tpost0.g`, `tfree0.g` (the camera), `tpre2.g`
(apart from the guard, if P0 shows it missing), `homeall.g`, `wipe.g`.

**What is given up.** `tpu.cfg` slowed the whole machine for TPU:
acceleration 1000 mm/s2 against 6000, and pressure advance 0.05 on T1's
extruder. Without it TPU prints at the machine's ordinary limits, at the
slow speed the preset gives it. P6 shows whether that is good enough.
If corners bulge or the extruder skips, the first remedy is a slower
TPU preset. The second is a print acceleration for the job (`M204`),
which the firmware provides for exactly this and which is not a machine
limit. Pressure advance for T1, if wanted, goes into `config.g` once.

**What changes for today's one-tool PLA jobs.** T2 primes 3 mm at the
far end of the brush and wipes at the start of every job, before
Edwin's own four wipe strokes. `M106 R1` goes. Nothing else. P5 is the
test that today's printing still works.

A draft of the new `tpost1.g`, for review. `tpost2.g` is the same with
T2's numbers.

```
; tpost1.g: after T1 is picked up
if tools[1].active[0] >= 170      ; set hot: a print. Cold: a hand test, nothing to do
  M116 P1                         ; wait for T1 only
  M83                             ; relative extrusion, inside this macro
  G1 X300 Y167.4 F10000           ; to the brush, bed still down at SafeZ
  G1 X341.5 F5000                 ; through it to its far end, off the bed
  G1 E7 F90                       ; take up tfree1's 2 mm and push 5 mm out
  G1 E-0.8 F1200                  ; the slicer's own retract: it primes this back at the tower
  G4 P500                         ; let the thread part
  G1 X300 F5000                   ; three strokes, ending on the bed side
  G1 X341.5 F5000
  G1 X300 F5000
  G1 X280 F10000                  ; clear of the brush
```

The first line reads the tool's set temperature from the firmware's
object model. That spelling is from memory and is checked on the Duet in
P1, with the tool cold, before anything depends on it.

## 5. What Edwin does differently from the first plan

These are the parts of `PLAN_multi_filament.md` section 3 that the
answers change. The rest of that section stands: the `material`
convention, the 3MF, `tools.json`, the three-extruder profile, the
estimate, the two-colour pictures, the file name.

### Two towers, and each tool starts on its own

Each material gets a tower, built like today's priming wall and placed
beside it, on the line from the part towards the back-left park. The
PLA tower is today's wall. The TPU tower is a little wider and stands on
a PLA foot three layers thick, so on a two-material job no TPU touches
the plate, and T1 is not needed until TPU starts.

The rule, the owner's rule for the wall carried over: **after every
park and after every tool change, the first plastic lands on the tower
of the tool that is printing.**

Today's probes (the two-material coupon, two walls, absolute E, sliced
with the console slicer in a scratch folder):

| Tried | Seen |
|---|---|
| Where each tool's first plastic lands, as sliced | on the part, after 13 of 13 layer changes and 13 of 13 tool changes. The slicer prints the towers last |
| Whether a tower's G-code can be moved | yes: in every turn of the three slices (27, 38 and 38 turns) the tool's own tower is one or two blocks, each ending in a retract and `G92 E0` (or last in the layer), never joined to the part and never the other tool's tower |
| The prime after a tool change | 1.0 mm, against 0.5 and 0.8 mm elsewhere, so a moved block would prime the wrong amount |
| The same with the tool-change retract set equal to each filament's own | no 1.0 mm prime in any of 38 turns; every prime is the filament's own (0.5 mm on T2, 0.8 mm on T1): the blocks can change places freely |
| A PLA base under the TPU, towers from the plate up | 21 tool changes in 20 layers: a TPU tower that starts at the plate costs a change in every base layer |

So `wall_first` grows into a step that works on a tool's turn inside a
layer, not on the whole layer: cut the layer at the `T` line, and in
each half put that tool's tower blocks first. Its own checks carry over
unchanged: the same filament in the same number of moves, the same
filament at every height, nothing pushed out while retracted.

Not tried: a TPU tower that starts on a PLA foot. The reordering itself
on a two-tool file. O2 is both.

### Absolute extrusion, with the count reset after each change

The first plan chose relative extrusion. `wall_first` (commit 5dd0762)
needs absolute, and so does this. The macros push and pull filament, so
Edwin writes `G92 E0` straight after every `T` line and the check
requires it.

### The tool change, as the job writes it

Shorter than in the first plan, because the macros now do their own
part and undo nothing.

```
G1 E-0.5 / G92 E0       slicer: the ordinary retract, at the part
T1                      tfree2: bed down, retract, home Y, dock, fan off. T2 falls to standby.
                        tpre1, tpost1: pick up, wait for T1, prime at the brush, wipe
G92 E0                  the macros moved the filament
M106 S<speed>           the fan for this filament, which nothing carried over
G29 S1                  the height map, cleared by the macros
G1 X.. Y.. F10000       slicer: the travel to T1's tower
G1 Z<z>                 the bed back up to the layer: the slicer does not write this
...T1's tower first, then T1's share of the layer
```

The job also writes `M116 P1` after the `T` line. With the new macros
it costs nothing, and it does not rest on which macros are on the Duet.

At the start of the job: both tools' temperatures (`G10 P1 S225 R150`,
`G10 P2 S220 R150`), the bed, and the waiting tool put to standby so it
is warm for its first turn. A tool that was never picked up does not
heat on its own. The command for that (`M568 P1 A1`) is checked in P4.

### The timelapse

Unchanged: one park at each layer change, at the back left, and the
continuing tool starts on its own tower when it comes back. The frame
shows the layer below complete in both materials. No frame at the tool
change for now.

### The checks, amended

`check_multi` as in the first plan, with these changes: absolute E and a
`G92 E0` after every `T`; the first plastic after every tool change and
every park on the printing tool's own tower; no `G10`, `M140`, `M201`,
`M203` or `M566` after the start block (the job sets them once); the
travel from the brush to the tower clear of the part.

## 6. The tests

Every test has a number, what it shows, how it is run, what passing
looks like, and what is written down. A test that fails stops the line:
the next one waits until it is understood.

### Offline: no printer, can start now

These are built in the order given. O1 to O6 are code and tests in this
repo; `python -m pytest tests -q` stays green throughout.

| # | Shows | How | Passes when | Record |
|---|---|---|---|---|
| O1 | TPU alone can be sliced for T1 | `profiles/filament_tpu.ini` from section 2; `part.py slice --tool 1` on a 20 mm cube | the file starts and ends on T1, heats only T1, has today's wall and parks, and `check` passes it | the summary line; time and grams |
| O2 | Two towers, each tool first on its own | `bond_strips` (O5) through the 3MF writer, the profile and the new reordering | first plastic on the printing tool's own tower after every tool change and every park, N of N; filament per height unchanged by the reordering; no tool change in the PLA base layers; changes counted equal the slicer's own count | the counts; the tool-change block as written |
| O3 | The checks refuse bad files | one test per rule of `check_multi`, each breaking that rule in a good file | every broken file is refused, and for the right reason | the list of rules and tests |
| O4 | A rehearsal file with no plastic on the bed | Edwin writes it: start, three changes each way, a park and frame after each, end. The only extrusion is the macros' prime at the brush | `check_multi` passes it with "no print area"; nothing extrudes over the bed | the file, read by eye |
| O5 | The test parts exist | `z_ladder` (five 20 mm single-layer pads, the height stepped -0.10 to +0.10 mm from pad to pad), `tool_vernier`, `bond_strips`, `peel_pad` (TPU on a PLA base, with a tab to pull) | each renders, fits the bed and slices; the ladder's five heights are in the G-code | the pictures |
| O6 | Estimate and pictures for two tools | `part.py estimate` and `render-blender` on `bond_strips` | grams per tool match the slicer's; the picture shows two colours and both towers | the estimate line; the picture |
| O7 | The macro drafts are right on paper | after P0: each new macro walked through by hand for four cases (one-tool job, two-tool job, cold pick-up by hand, a part taller than SafeZ) and shown as a diff against the Duet's file | the owner agrees the diff | the diffs |

### The owner's, away from the printer

**D1. Dry the TPU.** It has sat in open air for a long time, so assume
it is wet. Wet TPU pops and hisses at the nozzle, comes out with
bubbles, strings and leaves a rough surface (Prusa, Snapmaker; read).
Judging T1 or the bond with wet TPU would blame the wrong thing.

- Prusa: 60 C for 4 to 6 hours. Snapmaker, for 95A: 65 C for 8 hours.
  For a spool this long in the air take the long end: 60 to 65 C for 8
  hours, and keep it in a bag with desiccant afterwards.
- A filament dryer or a food dehydrator does it. A kitchen oven is a
  last resort: most cannot hold a temperature that low, so it needs a
  separate thermometer (both sources).
- Whether badly wet TPU comes all the way back, no source says. One
  forum report has a soaked spool still not dry after a day at 70 C.
  P4 looks at the thread before any part is printed.

What is there to dry it with? That is a question for the owner (section
9).

### On the printer: when it is free, each on its own yes

The standing rules apply to every one: no print without an explicit yes
in the conversation and without `--timelapse`; every command sent to the
printer or the Jetson is listed in the report; the owner is in the room.
The order matters. P0 to P5 make no part in TPU.

**P0. Read the Duet's files.** Read only.
- How: download `config.g`, the twelve `tpre`, `tpost` and `tfree`
  files, `tpu.cfg`, `homeall.g` and `macros/wipe.g`; compare with the
  archive. They go in the parts folder, not the repo (`config.g` names
  the network).
- Passes when: every difference from the archive is listed and
  understood. In particular whether `tpre1.g` and `tpre2.g` have the
  SafeZ guard.
- Then O7: the final macro diffs, for the owner's agreement.

**P1. The new macros, cold.** Nothing is heated.
- How: upload the agreed files (old ones kept). Read back the machine's
  limits (`M201`, `M203`, `M566`), the bed and tool temperatures. Then,
  cold: `T2`, `T-1`, `T1`, `T-1`, five times round. Read the limits and
  temperatures again.
- Passes when: every pick-up and drop-off seats cleanly; with the tools
  cold `tpost` goes nowhere near the brush and pushes no filament; the
  limits and temperatures are exactly as before. That last is the proof
  that the bouncing is gone.
- Record: the before and after readings; anything heard or seen at the
  docks.

**P2. T1's height by paper.** Cold, clean nozzles, the bed clear.
- How: with T2 on, bring the nozzle down over the middle of the bed in
  0.05 mm steps from Z2 until a sheet of paper just drags. Note the Z.
  The same with T1 at the same spot, from Z2 again.
- Reading it: if T1 grips at a higher Z than T2 by some amount, T1's
  nozzle is that much lower than `config.g` says, and T1's offset
  becomes that much more negative (-6.05 and 0.15 higher gives -6.20).
  Set it live first (`G10 P1 Z..`), touch again, and only then does the
  owner edit `config.g`.
- Passes when: after the change both tools grip the paper at the same
  Z, to within one step.
- Record: both readings, the new offset. Good to 0.05 mm, which is
  enough to start; P6 refines it.

**P3. T1 at the brush and the parks.** Cold, slowly, by hand.
- How: with T1 on, move it step by step along the brush stroke (X300 to
  X341.5 at Y167.4), to the back-left park and to the staging point,
  watching the tool, its cables and the dock side.
- Passes when: nothing touches and nothing is close. Then T1 is added
  to the tools Edwin may park (`FRAME_PARK_TOOLS`).
- Record: the nearest thing at each point, in millimetres by eye.

**P4. Hot pick-ups, the fan and the standby figure.** No part.
- The prime: set T2 to 215 C and pick it up. It should wait, go to the
  far end of the brush, drop its bead off the bed, wipe and come back
  with a clean tip. The same with T1 at 225 C. Listen and look at T1's
  thread: popping, bubbles or a rough thread mean the TPU is still wet,
  and D1 is repeated before P6.
- The fan: set a fan speed, change tool, read the fans. Expected: the
  old tool's fan off, the new tool's fan off until the job sets it.
- The waiting tool: check that `M568 P1 A1` puts an unpicked T1 to its
  standby temperature.
- The standby ladder, for each tool: from standby 150 C, pick up and
  time the wait to printing temperature. Again from 110 and from 70 C.
  Then leave the tool in its dock at each standby for 2 minutes and for
  5, and look at the nozzle: a drop, a thread, or clean.
- Passes when: the prime lands off the bed every time and the tip is
  clean; there is a standby at which the nozzle stays clean in the dock
  and the wait is acceptable. That figure goes into the job's start
  block. If 3 mm and 5 mm of prime are too much or too little, they
  change here.
- Record: a small table, standby against wait and ooze, for each tool.
  The wait is most of what a tool change costs.

**P5. Today's PLA printing still works.** T2 alone, the new macros.
- How: a part already printed well on T2 (a 20 mm cube with its wall),
  sliced fresh, printed with `--timelapse`.
- Passes when: it prints as before; the first layer is as before; the
  frames are taken; the job's start shows the new prime at the brush
  and no blob carried to the part.
- This is the gate for leaving the new macros on the Duet. If it fails,
  the old files go back.

**P6. TPU alone on T1.** The first TPU. Glue stick on the plate, bed
50 C.
- First `z_ladder`: five pads, 0.10 mm apart in height from too low to
  too high. The owner picks the best first layer by eye and by feel:
  lines just joined, not ploughed, not round. The offset moves by that
  pad's step, and the ladder is printed once more to confirm the middle
  pad is now the best.
- Then the 20 mm cube from O1, with its wall and `--timelapse`.
- Passes when: the cube completes; walls are closed; no skipped or
  ground filament; corners do not bulge; it comes off the plate without
  harm to either. Stringing and surface are noted, not failed.
- Record: T1's final Z offset; temperature, speed and retract as
  printed and what the cube says about each; how it left the plate.
  This is also the test of printing TPU at the machine's ordinary
  limits (section 4).

**P7. Tool changes, hot, no part.** The rehearsal file from O4.
- Passes when: three changes each way run without a fault; each
  pick-up primes and wipes; the frames at the layer-change parks show
  the head out of the picture with either tool on.
- Record: the time one change takes in each direction, split into the
  move and the wait to heat. That becomes `TOOL_CHANGE_S` in the
  estimate.

**P8. X and Y between the tools.** `tool_vernier`: the first job in two
materials, a single layer, and the first use of the two towers.
- Passes when: the pair of teeth that line up can be read along X and
  along Y; after the owner edits `config.g` a second print lines up at
  the middle tooth.
- Also looked at: did each tool's first plastic land on its own tower;
  did the TPU tower stay on its PLA foot; any thread carried from the
  brush to the part.
- Record: the two offsets, before and after.

**P9. The first two-material part.** `bond_strips` and `peel_pad` in
one job, bed 55 C, PLA on the plate.
- Passes when: the job completes with both towers standing and no tool
  change faulted. The joints are then graded (section 7); a weak flat
  joint is the expected result and is not a failure of the test.
- Record: the grade of each joint and where it parted; the step across
  each joint; the thickness of each half; the state of the towers;
  threads of one material on the other; the timelapse, and how many
  frames say the head was not held at the park.

**P10. After that, one at a time, each on its own yes.**
- An extra image at each tool change, while the tools are at the docks,
  kept apart from the timelapse frames.
- Warming the next tool shortly before its turn, if P4 showed a long
  wait.
- `interlocking_beam` in the slicer; hotter TPU; tower sizes; TPU
  straight on the plate; a real part.

### The offline build, as delivered 2026-12-06

O1 to O6 are built and pass. Nothing was sent to the printer or the
Jetson. `python -m pytest tests -q`: 170 passed. Edwin can slice and
check a two-material job; it refuses to upload or print one, before
anything is connected, until the checks for that are built (before P7).

| # | Result |
|---|---|
| O1 | `part.py slice NAME --tool 1` slices TPU alone with `profiles/filament_tpu.ini` (225 C, bed 50 C). Today it has no wall and no parks and says why: T1 is not yet allowed at the parks. A test shows the same job with the wall and the parks once T1 is added after P3 |
| O2 | `part.py slice` on a model with `material = "all";` renders one STL per material, writes the 3MF and `<name>.T1T2.multi.ini`, slices, and puts each tool's tower first. `bond_strips`: the slicer left 26 of 26 turns starting off the tower; all 26 now start on it; filament at every height unchanged; 14 tool changes, equal to the slicer's count |
| O3 | `multitool.check_multi`: one test for each rule, each breaking that rule alone in a good file |
| O4 | `part.py rehearsal NAME`: both tools heated, six changes, seven parks, no extruding move in the file |
| O5 | `standard_parts/`: `bond_strips`, `peel_pad`, `tool_vernier`, `z_ladder`. `peel_pad` and `tool_vernier` keep T1 in its dock until the PLA base is down (1 and 2 changes), and the TPU tower stands on a PLA column. `z_ladder` (`--z-steps 0.05`) prints five pads from -0.10 to +0.10 mm |
| O6 | `bond_strips`: "1:00, T1 tpu 2.2 g, T2 pla 3.3 g, 14 tool changes". The build picture shows both materials and both towers |

What turned out differently from this plan:

- **PLA goes down first.** The slicer starts with its lowest-numbered
  extruder and prints the skirt and brim with it, which was the TPU.
  `tools.json` now marks T2 `"first"`; the skirt, the brim and the
  first plastic on the plate are PLA.
- **`bond_strips` puts its TPU halves on the plate**, inside the PLA
  brim. A PLA base under them would hold every joint together. The
  other two parts keep TPU off the plate.
- **The job writes `G1 Z` after every change**, between the slicer's
  travel to the tower and the prime (section 5).
- **One tool change costs 60 s in the estimate.** A guess; P7 measures
  it.
- **The travel from the brush to the tower is not checked** against
  the part. The bed is down at SafeZ for that travel, so only a
  dripping nozzle could mark the part. Left out until a print shows it
  matters.

Not built yet: uploading and printing a two-material job (both tools'
preflight, a check that the new macros are on the Duet, both heaters at
night); T1 at the parks (after P3); `/part` and the README for two
materials.

## 7. Judging a joint by hand

The same person, the same way each time: hold the PLA half flat on the
table edge and pull the TPU half straight out, then peel it upward.

| Grade | What happens |
|---|---|
| 0 | comes apart in handling |
| 1 | parts cleanly at the joint with a light pull |
| 2 | takes a firm pull, then parts at the joint |
| 3 | the TPU stretches visibly before the joint lets go |
| 4 | one of the materials tears before the joint does |

Write the grade, and whether the break was clean or left one material
on the other. The earlier plan's sources lead one to expect grade 1 for
the flat joint and 3 or 4 for the locked ones.

## 8. Gates

Work stops for the owner's word at each of these:

1. This plan, and the questions below.
2. After the offline build (O1 to O6): the pictures, the estimate, the
   tool-change block, the test results.
3. After P0 and O7: the macro diffs, before anything is uploaded.
4. After P5: the new macros stay, or go back.
5. After P6: T1 prints TPU, with its offset and figures.
6. After P8: the offsets are in `config.g`.
7. After P9: the owner's verdict on the joints, the towers and the
   timelapse decides what comes next.

The offline build is well specified by this document and the first
plan: work for the ordinary model, not the expensive one. P1, P4 and P6
are where the machine can surprise.

## 9. Still to settle with the owner

1. **The plate's coating.** The Amazon page for it would not open and
   a search for its number found nothing. Is it smooth PEI, textured
   PEI or something else? It decides how careful P6 is with TPU on the
   plate.
2. **What is there to dry the TPU with**: a filament dryer, a food
   dehydrator, or only the oven?
3. **`tfree1.g` and the Y home.** `tfree2.g` homes Y before every
   drop-off; `tfree1.g` does not. Should T1 be brought into line, or
   was the Y home a fix for something particular to T2?
4. **Where the macro drafts are kept.** Proposed: a `duet_macros/`
   folder in this repo for the tool-change macros only, never
   `config.g`.
5. **The fan** (section 3): agreed that the job sets it and the macros
   leave it alone?

## What was checked, and what was not

Checked today, offline: three slices of the two-material coupon in
absolute E with two walls, and the tallies in section 5. The standby,
drying and `M106` facts marked "read" were read from the pages named.
`python -m pytest tests -q`: 98 passed, with this file added and no
code changed.

Not checked: anything on the printer. That the Duet's macros match the
archive. The `tools[1].active[0]` spelling and `M568 P1 A1` on this
firmware. A TPU tower on a PLA foot. The reordering on a real two-tool
file. Hatchbox's and Duramic's own pages (both refused to open; their
figures are from search summaries). What the plate is. How fast a
Hemera heats.

The probe scripts and slices are in the session's scratch folder,
`C:\Users\User\AppData\Local\Temp\claude\s\325315798630\scratchpad\mf\`
(`mf.py`, `runs.py`, `first.py`; slices `p_abs`, `p_base`, `p_eq`),
which a reboot may clear; the scripts are copied to the shared notes
folder of this group of sessions. None of it is in the repo.

## Sources

- Prusa's profile file, version 2.5.18 (`idle_temperature`, the XL
  sections): https://github.com/prusa3d/PrusaSlicer-settings-prusa-fff
- Prusa, combining materials on the XL:
  https://help.prusa3d.com/article/combining-materials-xl_498103
- Duet forum, standby temperatures for PLA:
  https://forum.duet3d.com/post/154726 and https://forum.duet3d.com/post/154196
- Duet forum, `M106 R2`: https://forum.duet3d.com/post/128245
- Prusa, drying filament: https://help.prusa3d.com/article/drying-filament_332086
- Snapmaker, drying TPU: https://www.snapmaker.com/blog/tpu-drying-temperature/
- Polymaker, prints that stick too well:
  https://wiki.polymaker.com/printing-tips/common-printing-issues/print-sticking-too-well-to-build-plate
- Hatchbox TPU and Duramic PLA+: the makers' product pages, seen only
  as search summaries.
