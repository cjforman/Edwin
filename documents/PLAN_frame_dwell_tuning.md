# Plan: tune the timelapse park dwell on the next print

Written 2026-12-05. Status: done the same day on `dwell_tune_tube` (a
40 mm square tube, 74 layers) under the flood light. Result: 700 ms held
ten frames in a row; the default is set to 800 ms for margin (see "The
result"). The corner fixes below are planned and not built.

## The aim

At every layer change the job parks the head at machine X-10 Y150 and
stands there while the camera takes the frame. The stand costs print time
on every layer, so it should be as short as it can be while the picture
still shows the head at the park and nothing blurred. A few frames with
the head out of place during the tuning print are accepted.

## What is already in place

- The dwell is not fixed in the file. Each park runs
  `G4 P{exists(global.frameDwell) ? global.frameDwell : 3500}`, so the
  Duet's `global.frameDwell` (milliseconds) is read at every park and a
  change takes effect at the next one.
- `python agent.py 192.168.1.14 frame-dwell MS` sets it while the job
  runs; with no number it shows it. `print --frame-dwell MS` sets the
  starting value.
- `timelapse.py --park` asks for the frame as soon as it sees the head
  standing at the park, and writes one line per frame to
  `<job>/timelapse/frames.jsonl`:
  - `ack_s`: seconds from the poll that found the head parked to the
    Jetson's answer that it has the frame;
  - `parked_at_ack`: whether the Duet still had the head at the park at
    that answer (`false` means the dwell was too short for that frame);
  - `dwell_ms`: the dwell in force; `file`, `layer`, `z`, `time`.
  The same is in words in `<job>/timelapse/timelapse.log`.
- `calib/cam1_parked_flood.jpg` is what a good frame looks like under the
  flood light: the head along the top edge at the top left, the plate
  clear, the speckle of the plate and the ruler numbers sharp.

## What the numbers say before the print

Measured on the hardware on 2026-12-05:

| Step | Time |
|---|---|
| Timelapse notices the head parked | up to 0.25 s (the poll) plus 0.17 s of requests |
| Jetson has the frame, steady light | 0.2 to 0.3 s after the request |
| Jetson has the frame, ring flashed for the shot | 2.65 s after the request |

So under steady light the dwell should come down to somewhere near
700 to 1000 ms. With the ring flashed for each shot it could not go below
about 3300 ms. The owner's ruling the same day settles it: Edwin does not
use the ring at all (it is on the camera tool and only backlights the
scene), and relies on the room or flood light. `cam1_print_view.json` is
now the flood-light view, with no ring.

## The print

Any part of 60 layers or more, kept out of the back-left corner of the bed
(the nozzle stands at about X12 Y194 at each park). Started only on an
explicit yes, as always:

```bash
python agent.py 192.168.1.14 print NAME --tool 2 --yes --timelapse \
    --frame-dwell 2000 --port none
```

Two things not yet seen on the printer, to watch at the start:

- the upload over USB of a file holding the `{...}` dwell line. The size
  check after the upload fails loudly if the Duet stored it differently;
  `--port none` sends it over Wi-Fi instead, as it is;
- the first park, at first-layer height, and the nozzle coming back to
  the part without a blob.

## The tuning loop

One agent runs the print and a sub-agent reviews every frame as it lands.
Per frame the sub-agent reads the new line of `frames.jsonl` and looks at
the picture, and calls the frame **good** when all three hold:

1. `parked_at_ack` is `true`;
2. the head is where it is in `calib/cam1_parked_flood.jpg` (top edge,
   top left) and not over the plate or part;
3. the plate's speckle, the part and the ruler numbers are sharp, with no
   smear from a frame still shaking after the head arrived.

The rule, on a ladder of 2000, 1500, 1200, 1000, 800, 700, 600, 500 ms:

- five good frames in a row at the current step: go down one step;
- a bad frame: go back up one step and hold there for ten frames;
- a bad frame during a hold: up one more step and hold again;
- ten good in a row during a hold: that value is the result, and the
  tuning stops. The dwell stays there for the rest of the print.

The whole ladder takes at most 40 frames on the way down and 10 for the
hold. Every change is made with `agent.py ... frame-dwell MS`, which logs
the command sent to the printer. The sub-agent keeps a table of frame,
dwell, `ack_s`, `parked_at_ack`, its own verdict and the reason, in
`<job>/timelapse/dwell_tuning.md`, and reports the result and any frame
that showed a blob or a mark where the nozzle came back.

## Next: the corner where the head leaves and comes back (planned, not built)

Seen by the owner during the tuning print: bits hang off the corner of the
tube where the head leaves for the park and returns. The file shows why.
The print profile has `retract_layer_change = 0`, so the slicer does not
retract at a layer change and the park does it all at one spot:

```
G1 X130.621 Y80.226 F10500      the layer ends at the corner
G1 Z2.15 F10500                 new layer height, nozzle 0.2 mm over the corner
G1 E127.30227 F1200             park's retract, 0.6 mm, standing on the corner
G53 G1 X-10 Y150 F10000         leave, dragging any thread off the corner
...dwell...
G1 X130.621 Y80.226 F10000      back to the same corner
G1 E127.90227 F1200             prime, standing on the corner: a blob
G1 X131.035 Y81.035             0.9 mm on to the layer's start, unretracted
```

Four changes, to be tried one at a time on a fresh tube so each can be
judged:

0. **No retract and no prime at the park at all** (the owner's suggestion,
   2026-12-05, with the 800 ms dwell confirmed). The park becomes a move
   and a stand and nothing else. Nothing is done standing on the corner,
   so the cause of the blob is gone, and the file is simpler. Where the
   next line is the slicer's travel to the layer's start, as on the tube,
   the head need not come back to the corner either: that travel takes it
   from the park to the start. What it risks: the nozzle is out of the
   print for about 3 s with the melt under pressure, so it may draw a
   thread off the corner, drip at the park (onto the bed at about X12
   Y194) and begin the layer a little short of plastic. A retract length
   of 0 switches the retract and the prime off.
1. **Lift.** `FRAME_LIFT_MM` (0 is off; first try 0.4 mm, two layers).
   After the retract the bed drops by the lift, the head parks, comes back,
   the bed rises by the lift, then the prime. The Z axis runs at 20 mm/s
   with 400 mm/s2, so 0.4 mm costs about 0.07 s each way. On hysteresis:
   every layer would end its Z move rising, where today it ends falling.
   That is the same on every layer, so layer spacing stays 0.2 mm and only
   the first layer's gap could shift by the backlash, which shows in the
   first layer if it matters.
2. **Come back to where the layer starts, not where the last one ended.**
   When the next line is the slicer's travel to the start of the layer,
   return straight there and prime there: one move less, and the prime
   lands where extrusion begins instead of on a finished corner.
3. **Retract more for the stand.** The nozzle stands hot for about a
   second. 0.6 mm matches a normal travel; try 1.0 to 1.5 mm, primed back
   in full.

Order of trial: 0 first (the simplest, and it costs nothing). If the
corner is clean, stop there. If it shows a thread or a short start, the
retract comes back with 2 (primed at the layer's start, not on the
corner), then 1, then 3 if threads remain. No second run goes on top of the first
tube: each trial is its own print on a clear bed, on the owner's yes.

## Trial 0, run 2026-12-05 night: out and back

`outback_tube`, printed on the owner's "go for a reprint" with
`--frame-dwell 0 --frame-retract 0 --park-near 60`. Built for it:
a retract length of 0 switches the park's retract and prime off
(`agent.py --frame-retract MM`), and `timelapse.py --park-near MM` takes
the frame as soon as the head is within MM of the park, moving or not,
once per change of Z, polling the Duet's position ten times a second.

| | |
|---|---|
| Print | completed, 41:51 (first run 42:40) |
| Frames | 74 of 74 taken with the head within 60 mm of the park |
| Head from the park at the poll that set the frame off | 6.4 to 59.6 mm |
| Head from the park when the Jetson had the frame | 0 to 34.5 mm; under 15 mm in 73 of 74 |
| Poll to the Jetson's answer | 0.24 to 0.49 s |
| Pictures looked at | 29, all with the tube clear and the plate sharp, the 34.5 mm one among them |

So a zero dwell gives good frames at the full trip. On the part, from the
pictures only: fine strings across the tube's opening at the end, and a
small nub at the left corner from about layer 30. The corner itself is
the owner's to judge on the part.

On a shorter trip (the owner's idea: go only far enough along the line
for the head to clear the picture): the head was up to 60 mm short of the
park when the frame was asked for and up to 34.5 mm from it at the
Jetson's answer, and the picture was good each time. The frame needs
about 0.5 s with the head clear. A trip that turns round where the head
first clears the part leaves no such time, so a shorter trip needs either
a turn-round point some way past the clear point or a short dwell there.
Not built.

## The brush park (owner's decision, 2026-12-05 night; not built)

After the out-and-back run the owner ruled: the head's position jitters
from frame to frame at a dwell of 0, so the head must stand for the
frame; the retract before the move is what stops the wisps, so it stays;
and the park moves to the far side of the wire brush, where the prime can
be made off the bed and wiped off on the way back. This replaces the
back-left park (machine X-10 Y150) and the idea of a park point chosen per
print.

Tried by hand the same night with T2 cold and the bed 2 mm below the
nozzle: the nozzle passed through the brush cleanly (owner, at the
machine), and at the park the head is at the right edge of the camera's
frame with the whole plate clear. At the staging point it covers the
back-right part of the plate.

| Point | T2 coordinates | Machine coordinates |
|---|---|---|
| Staging, level with the brush and over the bed | X280 Y167.4 | X258.1 Y123.1 |
| Park, the far end of the brush stroke | X341.5 Y167.4 | X319.6 Y123.1 |

The brush stroke (X300 to X341.5 at Y167.4) and its speed (F5000) are the
Duet's own `macros/wipe.g`, which also purges at X341.5. The X axis stops
8.9 mm beyond the park.

At every layer change, after the slicer's Z move to the new layer's
height, and with no Z move of the park's own:

1. Retract at the print, standing where the layer ended (0.6 mm at
   20 mm/s, as now).
2. Travel to the staging point (F10000).
3. Move out along X only, through the brush, to the park (F5000).
4. Stand for the frame: dwell 200 ms (`global.frameDwell`).
5. Prime at the park: push back what was retracted (0.6 mm at 20 mm/s).
6. Come back along X only, through the brush, to the staging point
   (F5000). The brush wipes the primed nozzle.
7. Without stopping there, travel straight to where the layer starts
   (F10000).
8. Print at once. No prime at the print.

The servo wiper is not used (owner, 2026-12-05 night). The Duet has it on
servo port 4 (`M280 P4`, "wiper pwm" in `config.g`) and `wipe.g` sweeps it
at X341.5, but with the bed at print height its arm would hit the stage.
It was never operated in this work. The brush alone takes the prime off.

Proposed, not yet agreed: let the prime be the stand. The prime as it is
(0.6 mm at 20 mm/s) takes about 0.04 s; at 1.2 mm/s it takes 0.5 s, the
head stands still for it, and steps 4 and 5 become one.

To settle when it is built and tried:

- The frame takes 0.24 to 0.49 s from the poll that sees the head to the
  Jetson's answer, longer than a 200 ms dwell. So the frame has to be
  asked for while the head is still coming through the brush, for the
  exposure to fall in the stand. The last 61.5 mm takes about 0.75 s at
  F5000, which gives the room. If frames still catch the head moving, it
  moves along X only at the frame's edge; the dwell is the thing to raise.
- From the prime to the print the nozzle is primed and unretracted for
  about 200 mm of travel. The brush takes the drop off the tip at the
  start of it; whether a thread forms on the way to the part is the thing
  to look for on the first print.
- The cost per layer: about 3.5 to 4 s by the distances, against 2.3 s for
  the trip to the back left. To be measured.
- T2 only, as before. A print in the back-right corner would be under the
  head at the staging point but not at the park.

## A priming point by the part (idea, 2026-12-05 night; not built)

Seen by the owner on the first brush-park print (`brush_tube`): the skirt
caught what the nozzle oozed on its way back, and a little pile grew there
that wipes the nozzle on each later return. The return path from the
staging point to the layer's start crosses the skirt at about X176 Y107
and then the tube's right wall at about X170 Y103.

The pile works by accident and only while it keeps up with the part: the
skirt is one layer high, and once the part is taller than the pile by more
than the drop hangs, the drop lands on the part instead. Making it
deliberate, in order of cost:

1. A skirt the full height of the part (PrusaSlicer `draft_shield =
   enabled`; the profile has `skirts = 1`, `skirt_distance = 6`,
   `skirt_height = 1`, `draft_shield = disabled`). Every return crosses
   it. No code: a profile override. For the tube it adds about 200 mm of
   line a layer, half as much again as the tube itself; for a solid part
   much less in proportion. To check in the sliced file: that the skirt is
   the first thing printed in each layer, so the first plastic after the
   park goes into it and not into the part.
2. A prime post: a small column of its own on the return line just
   outside the part, with the return routed over it. Less plastic, but
   new code, and a thin post can be knocked over.
3. With either in place, the prime could move from the brush to that
   point: the nozzle stays retracted for the whole trip, primes onto the
   skirt or post, and prints. Then nothing oozes over the 200 mm back and
   nothing is dripped at the brush every layer. The stand at the park
   goes back to a dwell.

Trial order if the brush-park print shows a defect: 1 alone, protocol
unchanged; then 3 on top of it.

The owner's version of 2, the same night: a partial priming skirt. A
piece of skirt on the side the head comes back from, offset outside the
part, as tall as the part, on a base of its own so that it stands up
beside a large print. How it could be made for any part, in OpenSCAD from
the part's own STL:

- the footprint: `hull() projection() import(part)`;
- the wall: the ring between `offset(r = 6)` and `offset(r = 6.9)` of it
  (two lines thick), cut to a sector of some 60 to 90 degrees that faces
  the staging point, extruded to the part's height;
- the base: the same sector of a wider ring (offset 3 to 10), three
  layers thick;
- a short rib at each end of the wall, pointing outwards, in case the
  sector comes out straight: the nozzle crosses the wall across its thin
  side, which is the way a straight thin wall bends.

The return is then routed staging point, across the middle of the wall,
on to the layer's start. (Started as `primeskirt.py` and dropped the same
hour for the owner's better version, below.)

## The priming wall (owner, 2026-12-05 late; built, not yet printed)

The owner's version: do not add an object to the slicer's job at all. The
park prints the wall itself, along the line the head leaves and comes back
on, a line going out and a line coming back for double thickness; the
nozzle is retracted for the whole trip and the stand is a genuine dwell
with no extrusion (200 ms asked for). Built as `toolchanger.FRAME_PRIME_WALL`
(`agent.py --prime-wall`), off by default:

| | |
|---|---|
| Where | on the line from the middle of the print's area to the staging point; inner end 3 mm clear of the area, skirt included; 15 mm long |
| For the tube | inner end X184.2 Y117.7, outer end X197.5 Y124.6 |
| Thickness | two lines of 0.5 mm side by side; six lines for the first three layers, as a base |
| Speed | 15 mm/s on the first layer, 30 mm/s after |

At every layer change, after the Z move:

1. Retract 0.6 mm at the print.
2. Go to the wall's inner end, prime, print a line outwards.
3. Retract at the outer end.
4. Staging point, through the brush to the park, dwell, back through the
   brush to the staging point.
5. Go to the wall's outer end, prime, print a second line inwards.
6. Straight on to the layer's start. No prime at the print.

Where the slicer retracts at a layer change itself (the first layer), the
park uses that retract and puts it back at the end, since the slicer primes
at the print. No room for the wall (a print at the staging point, or the
wall off the bed): the park falls back to priming at the brush.

To settle on the first print:

- The dwell. The frame is now asked for within 1 mm of the park (see the
  README: at 10 mm a third of the frames caught the head arriving). From
  there the Jetson's answer comes 0.2 to 0.4 s later and the exposure
  somewhat before it, so at 200 ms some frames may catch the head leaving.
  `head_shift.py` on the first frames tells; `frame-dwell MS` raises it
  while the print runs.
- The hop from the wall's inner end to the layer's start is made primed
  and unretracted (64 mm across the tube).
- Whether the park goes back to the back left (the owner: "we could"): the
  brush has no priming to do now, and that trip is 1.8 s a layer shorter;
  the brush park keeps the whole plate clear in the frame. The wall points
  at wherever the head leaves for. Left at the brush for the first trial,
  so that one thing changes.
- The estimate does not yet count the wall's lines (about 1 s a layer).

### First print of it: `wall_tube`, 10 layers, 2026-12-05 23:32

The tube cut to 2.15 mm, `--prime-wall --frame-dwell 200`. Completed.

- The dwell: 200 ms is enough. The head is in the same place in all ten
  frames (`head_shift.py`: 0 px between them), although it had left by the
  Jetson's answer every time (0.24 to 0.42 s after the request, the head
  0.1 to 17 mm away by then). The exposure falls inside the 200 ms.
- The part: the owner's verdict is that it looks much better and is
  protected by the method.
- The wall: it came away after a few lines. It did not stick on the
  outward lines and was pulled off the plate on an outward run; what is
  left in frame 10 is a ragged lump at the outer end with a thread to the
  tube's corner. Against it: its first lines are the first plastic of the
  whole job, laid before the skirt with a nozzle the start-up wipe has
  left empty; a 3 mm by 15 mm footprint; and the head leaves each fresh
  line's end at 10000 mm/min.

## The wall as a printed object (owner, 2026-12-05 late; built, printed and adopted 2026-12-06)

The owner's answer to the wall coming away: give it a raft, and let the
slicer print it as a proper object in the job, so that it gets a first
layer, a brim and travels like any second part on the plate.

Probed offline (the tube and a 15 x 2 mm wall on an 8 x 21 mm pad, in one
STL, sliced with `--dont-arrange`):

- The slicer prints the wall first in every layer from the second up, and
  retracts at the end of the layer before. So the park that exists already
  (no `--prime-wall`) does the right thing with no new code: slicer's
  retract, staging point, brush, park, plain dwell, back, straight to the
  wall, the slicer's own prime on the wall, the wall's layer, the slicer's
  retract, travel and prime at the part.
- The profile's 5 mm brim goes round the wall as well as the part: that is
  the raft.
- Two STLs on one command line do not work: the console slicer writes only
  the last one. It has to be one model (or `--merge`).

To build: the wall added to the model that is sliced (from the part's
footprint, as `prime_wall` places it now); a check in the sliced file that
the wall is the first thing extruded after every park, with a refusal or a
re-order if it is not, since "wall first" is what the slicer chose here and
not something it promises; the wall's width a whole number of lines (the
2 mm one sliced with gap fill and extra retracts); a wider wall for a tall
part. Then `FRAME_PRIME_WALL`'s line-printing code goes.

### Built and printed: `objwall_tube`, 10 layers, 2026-12-06 00:06

Built as probed, with the owner's two additions: the wall on the far
side of the part and the park back at the back left (machine X-10 Y150),
and 200 ms as the default dwell. `agent.slice_model` adds the wall
(`toolchanger.prime_wall`, `prime_wall_scad`; 1.67 mm wide, four lines,
no gap fill; 2.49 mm for a part over 30 mm tall; a foot 3 mm wider all
round and 0.75 mm thick; inner end 16 mm from the part), records it in
the file (`; edwin_prime_wall = ...`), and `frame_parks` gives a file
with that record the back-left park. `check` reports the layers that do
not start on the wall (none of the 9 here). The line-printing wall is
gone.

The print completed in about 11 minutes after heating; wall and tube both
whole in `bed_after.jpg`; the owner: "This is going to work ... lock it
in." So the wall is now added to every OpenSCAD or STL slice
(`--no-prime-wall` to leave it out).

No timelapse of it exists. `timelapse.py` stopped at once on
`--park-at -10,150` (argparse read the value as an option) and the agent
started the print anyway. Now `--park-at=-10,150`, and with `--timelapse`
the timelapse is started first and the print refused if it stops within
4 s.

Open: frames from the back-left park with the wall (none yet), so
`head_shift.py`'s box for that park is not set; a tall part; whether a
part's own brim and the wall's ever need more than the 16 mm.

## Two faults on teeth_collars (2026-12-06), fixed offline, not yet printed

`teeth_collars`, 139 layers, printed overnight at commit 79ee4b7 with the
wall and the back-left park. Its files are the evidence
(`D:\Source\Orthodontic\print\teeth_collars\`, not changed).

**The first plastic after the park went onto the part on 15 of 138
layers** (98 to 107, 110 to 114). The slicer printed the part first and
the wall last there. On layer 98 it did not even retract: the layer began
0.5 mm from where layer 97 ended, so the park retracted, went, came back
and primed on the part. On the others the slicer retracted and primed at
the part itself. Why PrusaSlicer changes its order at those heights is
not known. `toolchanger.wall_first` now moves the wall's G-code to the
start of such layers (after slicing, before the parks): the layer is cut
at the slicer's retracts, each of which is followed by `G92 E0`, so a
block stands on its own; the wall's blocks go first; a layer that began
without a retract gets one before its Z move and the part is picked up
where it was left (travel, prime, `G92 E<the slicer's count>`, the feed
rate); a wall block that was last in its layer takes the retract the
slicer wrote after the next `;LAYER_CHANGE`, or gets one where the slicer
ran on. The result is checked: the same filament in the same number of
extruding moves, nothing extruded while retracted. A fresh slice of
`teeth_collars`: 15 layers off the wall before, none after, 2422.192 mm
in 116058 moves both times, 18 lines added. `prime_wall_first` (the first
move after a layer change that pushes filament out must be on the wall)
is now a refusal in `check`, at slicing and at printing.

Other ways considered: asking the slicer for the order (PrusaSlicer has
no setting I know of that fixes the order of objects within a layer;
sequential printing finishes one object before the next); leaving the order alone
and having the park prime on the wall itself, a line of its own at every
layer (that is the wall the park printed on `wall_tube`, which came off
the plate, and where the slicer also prints the wall the two would
collide); a wipe tower (it is for tool changes, and PrusaSlicer does not
make one for a single tool). Moving the block keeps the slicer's own
wall, with its foot and brim, and adds nothing to print.

**The head is in 15 of 138 frames** (layers 4, 7, 11, 21, 43, 47, 50, 52,
53, 63, 65, 91, 95, 130, 133). `frames.jsonl` shows why: at those frames
`move.axes[].machinePosition` read 0.0 to 0.6 mm from the park when the
frame was asked for and 148 to 184 mm from it when the Jetson answered a
quarter to half a second later. The head cannot cover that in that time
(167 mm/s at most), so the first reading was not where the head was: it
was still at the print. The job now says when it has arrived: `M400`,
then `set global.frameAt = global.frameAt + 1`; after the stand,
`set global.frameLeft = global.frameAt`. `timelapse.py --park` fires on
`frameAt` going up and nothing else; `--park-near` and `--park-at` are
gone. At the Jetson's answer it reads `frameLeft`: still behind means the
head was held at the park from the request to the picture
(`parked_at_ack: true`). The stand is 800 ms by default so that this is
the normal case (the Jetson's answer came 0.23 to 0.49 s after the poll
on this print, median 0.33).

Still inference: what the Duet was reporting in those 15 readings (its
documentation says the field is refreshed at most every 200 ms during a
move, nothing about a move's target); that the Jetson's picture is
always exposed after the request (the server is not in this repo;
`jetson_cam.py` says it flushes stale frames when the ring is used, and
Edwin does not use the ring). A head in a frame recorded `true` would
show the second is wrong. The meta commands in the job (`if !exists`,
indented `global`, `set`) follow the RepRapFirmware 3.5 documentation and
have not run on the printer yet.

**Z-hop** (owner, 2026-12-06: "layer changes only"). The rule applies at
the layer changes, where the parks are; a hop inside a layer gets no
park, no frame and no trip to the wall. The profiles in use have no
Z-hop; this is for one that does. Two things were wrong with such a file
and are built: the park, finding the slicer's lift and not a travel
after the Z move, sent the retracted head back over the part before the
slicer took it to the wall (it now looks past the lift, and the head
goes from the park to the wall); and `wall_first` refused any layer with
a Z move in it (it now moves a block with its lift, lifts its own travel
back to the part, and refuses only plastic laid down off the layer's
height). Tried on `teeth_collars` sliced with `retract_lift = 0.4` into
scratch: 5 to 57 Z moves a layer, the same 15 layers off the wall as
sliced, none after, the same filament at each of the 139 heights, 139
parks and none of them going back over the part.

Not tried: a part with supports, where PrusaSlicer can make a layer
change at a height at which the wall has nothing to print; such a file
would be refused as it stands.

## The result

| Dwell (ms) | Frames | Head still parked when the Jetson had the frame |
|---|---|---|
| 2000 | 5 | 5 |
| 1500 | 5 | 5 |
| 1200 | 5 | 5 |
| 1000 | 5 | 5 |
| 800 | 5 | 5 |
| 700 | 45 | 44 |
| 600 | 4 | 3 |

The Jetson had each frame 0.37 to 0.56 s after the poll that found the
head parked. Every picture the sub-agent looked at (frames 1 to 45, then
50, 52, 60, 70 and the last) shows the head parked and the plate sharp,
including the two that failed the test: the exposure ends before the
Jetson answers. `toolchanger.FRAME_DWELL_MS` is 800: one step above the
value that failed once in 45.

## After the print

- Record the result in the README's status log.
- Set `toolchanger.FRAME_DWELL_MS` to the result.
- Look at the part where each layer starts, for blobs from the stand.
