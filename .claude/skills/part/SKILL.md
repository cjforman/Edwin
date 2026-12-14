---
name: part
description: Make a 3D-printed part from a description on the E3D ToolChanger with Edwin. Writes OpenSCAD into the parts folder, previews it, slices it, renders the build in Blender, estimates time and filament, and prints only on an explicit yes. Use for "/part ...", "design a part", "print me a ...", or any request to model or print something.
---

# /part: from a description to a printed part

Edwin's code is `D:\Source\Edwin` (this repo). Parts live in the parts
folder, `EDWIN_PARTS_DIR` (default `D:\OneDrive\work\Org\Forman\3DParts`),
one folder per job, `<parts>/<name>/`. Nothing a job produces is written
anywhere else, and nothing in the parts folder goes into git.

## Before anything

Run every command from `D:\Source\Edwin` with the `printagent` conda env.
From bash, prepend its folders to PATH for each command (a bare `python`
exits 127 with no output otherwise):

```bash
cd /d/Source/Edwin && _ENV=/c/Users/User/.conda/envs/printagent && export PATH="$_ENV:$_ENV/Library/bin:$_ENV/Scripts:$PATH" && python part.py preview NAME
```

A bare `NAME` means `<parts>/NAME/NAME.scad` (or `.stl`, `.T2.gcode`,
whichever the command wants); a path works too.

## The loop

1. **Name the part** in snake_case, short, specific (`cube30_m3`,
   `psu_jack_bracket`). Create `<parts>/<name>/`.
2. **Write `<parts>/<name>/<name>.scad`.** Conventions of the parts folder:
   - a comment at the top saying what it is and which face goes on the bed;
   - parameters at the top, units in the names (`cube_mm`, `wall_mm`,
     `hole_d_mm`), nothing magic inside the geometry;
   - `include <../StandardSizes.scad>` for hole and nut sizes and
     tolerances (`M3HoleDiameter`, `M3NutDiameter`, `looseTol`, `firmTol`,
     ...); read that file before inventing a number;
   - `$fn = 64` for ordinary holes, more only for large round parts;
   - design for the printer: the part sits on z = 0 on its largest flat
     face, holes vertical where you can, overhangs under 45 degrees, walls
     at least 1.2 mm (three 0.45 mm perimeters), fillets only where they
     matter;
   - `difference()` cutters must poke through both faces (`-1` below, `+2`
     long), or the mesh is not manifold and `render` refuses it.
3. **Preview**: `python part.py preview NAME` writes `NAME.png` (from
   above) and `NAME_below.png` (from below, for overhangs) in the job
   folder. Look at both with the Read tool and **show them to the user**.
   Ask whether it is what they meant. Revise and preview again until they
   say so. Do not go further on your own.
4. **Render and fit**: `python part.py render NAME` writes the STL and
   fails on an OpenSCAD error or a non-manifold mesh;
   `python part.py fit NAME` checks it against the 300 x 200 x 300 mm bed
   and warns about thin footprints. Fix problems in the scad, not by hand.
5. **Slice**: `python part.py slice NAME` renders, slices with the E3D
   presets in `profiles/` for tool 2 (PLA, 0.2 mm layers, supports on) and
   writes `NAME.T2.gcode`, checked for the ToolChanger, with a one-line
   estimate. `--center X,Y` places it on the bed; the default is the bed
   centre.
6. **Render the build**: `python part.py render-blender NAME` writes
   `NAME.blender.png` (the toolpath as it would print, with layer lines
   and the skirt) and `NAME.blender_layer1.png` (the first layer, from
   above). About half a minute.
7. **Estimate**: `python part.py estimate NAME` prints time, grams, layers
   and extents (skirt and brim included) and writes `NAME.estimate.json`.
8. **Show and ask**: show the OpenSCAD preview and the Blender build side
   by side, the first-layer picture, and the estimate line. Ask: "Print it?
   About H:MM and N g." Then stop and wait.
9. **Print** only after an explicit yes in this conversation, with someone
   in the room and the printer on and idle:

   ```bash
   python agent.py 192.168.1.14 print NAME --tool 2 --yes --timelapse
   ```

   `--timelapse` with no argument records Jetson camera 1 into
   `<parts>/NAME/timelapse/` (Jetson on, SymbolicTM's camera server
   running, no SymbolicTM session connected; camera 0 belongs to
   SymbolicTM). At every layer change the job sends the head out
   through the wire brush to a park beyond it, off the right-hand edge
   of the bed, where it primes for 0.8 s while the frame
   is taken, and back through the brush, so the head is not in the
   pictures; the estimate includes that time. That is a job without a
   priming wall. Slicing an OpenSCAD or STL part adds one by default: a
   narrow wall beside the part, towards the back left, printed with it
   (say so when you show the build: it is in the pictures and the
   filament). That job parks at the back left instead. `--no-prime-wall`
   leaves it out. The owner's rule for a job with the wall: after every
   park the first plastic lands on the wall, never on the part. Slicing
   moves the wall's G-code to the start of any layer where the slicer
   put it later, and both slicing and `print` refuse a file in which a
   layer still starts off the wall, or one that cannot be put right (a
   profile with relative extrusion, say), and a file sliced before
   2026-12-06. When that happens, say what was refused and why, slice
   again if the file is an old one, and otherwise stop: do not print it
   with `--no-prime-wall` to get round the refusal unless the user asks
   for a print without the wall. The frame is taken when the job itself
   says the head has reached the park (`global.frameAt`), and each line
   of `timelapse/frames.jsonl` says whether the head was still held
   there when the picture was taken (`parked_at_ack`); after a print,
   report how many frames say `false` or `null`. The head waits at each
   park until `timelapse.py` has the picture (at most 10 s), so `false`
   should now be rare: say so if there are any. The movie,
   `timelapse/timelapse.mp4`, is H.264 that phones and WhatsApp play, and
   leaves out the frames that say `false`; if the log says the movie is
   MPEG-4 (no ffmpeg found), say so, because WhatsApp will not play it.
   `python timelapse.py remake <job>/timelapse` makes it again. With `--timelapse` the
   print is not started if the timelapse does not run, or until a frame
   has shown that the camera gives the print view (the agent log says
   "the print view is in force"; look at `timelapse/view_check.jpg`, which
   must show the bed). If `timelapse.log` says `WRONG VIEW` during a
   print, say so at once: that frame is not of the bed, and the log says
   whether the view was set again. The pick-up check is on since
   2026-12-13 (`calib/tool_check.json`): the job waits after the
   pick-up until
   `timelapse.py` has seen the tool on the head with the corner camera
   (`timelapse.log`: "T2 is on the head"; the frame is in
   `timelapse/toolcheck/`). If the agent log says the pick-up is
   `NOT CHECKED`, say that before asking for the yes, and watch the
   first layer's frame for plastic. If the log says `TOOL CHECK FAILED`
   the job has stopped itself with the heaters off and nothing moved:
   say so at once, show the frame, send nothing to the printer, and
   leave `python agent.py HOST tool-ok` to the user, who runs it after
   looking at the machine. Never send `T-1` when the tool may be in its
   dock while the firmware believes it is on the head (after a stopped
   or cancelled job, look at a frame first): the drop-off macro would
   drive the locked pin into the docked tool, stall Y and push the
   tool's locking plate in. `T-1 P0` makes the firmware forget the tool
   without a macro. Before a print `agent.py` looks for itself when the
   firmware has a tool selected: the log says `DROP-OFF GUARD` and sends
   `T-1 P0` when the tool is seen in its dock, and stops with
   "drop-off guard: ... Nothing was sent and no print starts" when the
   camera cannot place the tool. Then say so, show the frame it names,
   send nothing, and leave the machine to the user;
   `python agent.py HOST tool-guard` looks again. `DROP-OFF NOT GUARDED`
   (T0, the camera tool) means the job's `T-1` runs on the firmware's
   word: say that before asking for the yes. After a job that completed
   `agent.py` looks at the tool's dock: "dock look after the job: T2 is
   in its dock" is the good line. `TOOL NOT IN ITS DOCK` (exit code 2,
   the last line says "completed; TOOL NOT IN ITS DOCK") means the tool
   may hang on the head, stand part-way out or have fallen: say so at
   once, show the frame the log names, send nothing, and leave the
   machine and `python agent.py HOST tool-ok` to the user; no print
   starts until then. `DOCK NOT CHECKED after the job` means nobody
   looked: say that in the report. Edwin does not
   use the ring light: the room or flood light must be on for the
   pictures. Edwin homes the printer if it is not (refused with a tool
   on the carriage: say so and stop), pictures the bed and stops if it
   differs from the empty-bed reference (look at `<parts>/NAME/bed_before.jpg`,
   show it, and rerun with `--bed-clear` only if the user agrees it is
   clear), checks it has T2, refuses a part taller than the Duet's SafeZ
   (65 mm) unless the guarded tool-park macro is on the Duet (the park
   would crush it: say so, do not work around it), uploads over USB when
   the cable is in (else
   Wi-Fi; plug the cable in for anything over a megabyte), starts from the
   SD card (the start G-code wipes the hot nozzle four passes over the
   wire brush, then loads the height map, before the first layer; a map
   older than four months is probed again first, which takes a few
   minutes; a print found running without the mesh is cancelled), watches
   to the end and logs to
   `<parts>/NAME/agent_<stamp>.log`. A print that fails between 23:00 and
   08:00 gets its heaters turned off; by day Edwin leaves the heat on and
   says so.

## Rules

- Never run `agent.py ... --yes` without having shown both pictures and the
  estimate in this conversation and received a yes for this exact file.
- Never skip `--timelapse` on a print.
- List every command sent to the printer or the Jetson in your report, and
  flag a reboot, a heater fault or anything odd at once.
- Tool 0 is the camera, tool 2 prints PLA at 220 C on a 60 C bed with a
  0.4 mm nozzle; the bed is 300 x 200 mm, 300 mm high. Nothing is sent to
  the printer by any `part.py` command except `fit --host`.
- Do not edit `StandardSizes.scad` for one part; add a parameter to the
  part instead.
- Do not commit; the owner commits. Parts are never committed anywhere.
