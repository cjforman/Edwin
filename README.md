# Edwin: the print agent for the E3D ToolChanger

Named after Edwin Abbott, author of Flatland. Edwin takes a description,
a model or a G-code file to a finished print on the ToolChanger (Duet 2
WiFi, RepRapFirmware 3.5.4, DuetWiFiServer 2.2.0), with a per-layer
timelapse from the Jetson camera. A Claude Code session drives it through
the `/part` skill in `.claude/skills/part/`.

## How it works in practice

**Two places, two jobs.**

| Where | What lives there | Backed up by |
|---|---|---|
| `D:\Source\Edwin` (this repo) | Edwin's code, the slicing presets, the tests, the `/part` skill, the plan and the handover notes. Next door to `D:\Source\BlenderReality`, which renders the build pictures. | git, github.com/cjforman/Edwin |
| `D:\OneDrive\work\Org\Forman\3DParts` (the parts folder) | `StandardSizes.scad`, the older top-level `.scad` files, and one folder per job: `<name>/<name>.scad`, the STL, the previews, the G-code, the Blender pictures, the estimate, the timelapse and the log. | OneDrive. Never git: `.gitignore` here refuses `.gcode`, `.stl` and `.3mf`. |

Edwin finds the parts folder through `EDWIN_PARTS_DIR`; the default is the
OneDrive path above, so nothing needs setting on this machine. Every
command takes a bare part name and resolves it inside that folder:
`python part.py preview cube30_m3` means
`<parts>/cube30_m3/cube30_m3.scad`, `python agent.py 192.168.1.14 print cube30_m3 --yes`
means `<parts>/cube30_m3/cube30_m3.T2.gcode`. Paths work too, and
`--job-dir` sends a job's outputs somewhere else.

**Making a part, step by step.**

1. Open a Claude Code session in `D:\Source\Edwin` (a session in the parts
   folder works as well: its `CLAUDE.md` and a stub `/part` skill point
   here). Type `/part a 30 mm cube with an M3 hole through it`.
2. The session names the part (`cube30_m3`), creates
   `<parts>/cube30_m3/`, writes `cube30_m3.scad` there to the folder's
   conventions (parameters with units, `include <../StandardSizes.scad>`),
   runs `part.py preview` and shows you the two OpenSCAD pictures, from
   above and from below. You say what to change; it revises and shows
   again. It does not go on until you say the shape is right.
3. It runs `render` (STL, refused if not manifold), `fit` (against the
   300 x 200 x 300 mm bed), `slice` (the E3D presets in `profiles/`, tool
   2, PLA, 0.2 mm layers, supports on, ToolChanger start and end G-code
   patched in, checked), `render-blender` (the toolpath as it would print,
   and the first layer from above, about half a minute) and `estimate`.
   It shows you the OpenSCAD preview and the Blender build side by side,
   the first-layer picture, and one line: "1:46, 13.3 g, 149 layers,
   52 x 52 x 30 mm on the bed (skirt and brim included)". Then it stops.
4. You say yes, with the printer on and idle, the Jetson on,
   SymbolicTM's camera server running and no SymbolicTM session connected,
   and you in the room. The session runs
   `agent.py 192.168.1.14 print cube30_m3 --tool 2 --yes --timelapse`.
   Edwin homes the printer if it is not (refused with a tool on the
   carriage), pictures the bed with camera 1 and stops if the picture
   differs from the empty-bed reference (`--bed-clear` overrides when you
   have looked), refuses a part taller than the Duet's SafeZ unless the
   tool-park macro is the guarded one (see 2026-10-30 in the status log),
   uploads over USB if the cable is in (1.4 MB in
   11 s) or over Wi-Fi if not (2.3 MB in 16 s), starts the job from the SD
   card, watches it to the end, records a frame per layer from camera 1
   (the head parked beyond the wire brush, off the right-hand edge of the bed, for each one)
   into `<parts>/cube30_m3/timelapse/` and writes an MP4, and logs every
   command it sent to `<parts>/cube30_m3/agent_<stamp>.log`.
5. The session reports what happened, listing every command sent to the
   printer and the Jetson, and flags a reboot, heater fault or anything
   odd at once. It never commits anything.

**Without a session**, the same commands work by hand from this folder in
the `printagent` conda env (from MSYS bash prepend its folders to PATH
inline, see the user CLAUDE.md; the env keeps its old name):

```bash
python part.py preview NAME            # NAME.png and NAME_below.png in the job folder
python part.py render NAME             # NAME.stl, refused if not manifold
python part.py fit NAME [--host 192.168.1.14]   # bed check; --host adds the Duet's axis limits
python part.py slice NAME --tool 2     # NAME.T2.gcode with the E3D presets, no printer
python part.py render-blender NAME     # NAME.blender.png, NAME.blender_layer1.png
python part.py estimate NAME           # time, grams, layers, extents; NAME.estimate.json
python agent.py 192.168.1.14 status
python agent.py 192.168.1.14 link
python agent.py 192.168.1.14 upload NAME [--port none] [--verify full]
python agent.py 192.168.1.14 print NAME --tool 2 --yes --timelapse
python agent.py 192.168.1.14 print path/to/model.3mf --slice --tool 2 --yes --timelapse
python agent.py 192.168.1.14 watch NAME --timelapse
python agent.py 192.168.1.14 delete NAME
python -m pytest tests -q
```

`--slice` takes a `.scad` (rendered first), an STL (sliced with
`profiles/`, or the `--ini` files you name) or a `.3mf` (its own settings),
always with the ToolChanger start and end G-code for `--tool` patched in.
`print` refuses to start without `--yes`. Before starting it homes the
printer when an axis is unhomed (`G28`; refused while a tool is on the
carriage, because homeall.g turns the coupler), checks that the printer
is idle and has the tool, and pictures the bed with Jetson camera 1 into
`<job>/bed_before.jpg`, scored against `calib/cam1_bed_empty.jpg` by
`bed.py` (`--bed-clear` skips the check; without a reference or a camera
the check is logged and the print goes on). For the picture the head is
sent to the back-left park, machine X-10 Y150 (`agent.bed_pose`,
`bed.to_pose`): at the home park the gantry's rail crosses the camera's
view of the bed and hides a third of it. The bed is not moved for it.
The reference is taken with `python bed.py reference HOST`, bed empty,
printer homed and idle, no tool: the head goes to that park, the bed to
SafeZ, and the pose is written beside the picture
(`calib/cam1_bed_empty.json`). A picture taken with the machine anywhere
else is not compared (`bed.pose_differs`); a bed that stands lower than
it did for the reference has a tall part on it or was lowered by hand,
and Edwin does not raise it for a picture. The reference in the repo is
of 2026-12-13, and the first check against it scored 0.000 on an empty
bed. What it cannot see: a part the size of the 5 mm shim wedges is
under its threshold (3% of the bed's pixels).
The reference pictures of the tool docks are taken the same way, from
the machine as it stands and without moving it:
`python toolcheck.py reference HOST --tool N --state empty|with_tool|vacant`
cuts the tool's window out of one whole-sensor frame into
`calib/tool_check/dock<N>/`, and refuses unless the printer is idle, the
head is at the tool's park (for `vacant`: the tool on the head and the
head at least 60 mm from that park) and the firmware's tool agrees with
the state
(a reference of the wrong state would make the check pass what it should
stop); `python toolcheck.py look HOST --tool N` judges one frame now.
Whole frames go to `<parts>/tool_guard/`, never into the repo.
`python agent.py HOST home` homes on its own. A G-code file from the E3D
profile is rewritten as `<name>.T<tool>.gcode` (camera tool parked, print
tool heated, picked and wiped four passes over the wire brush, the height
map loaded after that, parked again at the end) and checked for tool,
heater, bed-area and height problems. Sliced G-code also gets the
timelapse parks (`toolchanger.frame_parks`, added when slicing and, to a
file without them, before the upload): after the Z move of every layer
change the head goes to the official timelapse park, beyond the wire
brush (checked for T2 only, so a job for another tool gets no parks). In
order: retract 0.6 mm at the print; travel to the staging point, level
with the brush and still over the bed (T2's nozzle at X280 Y167.4,
machine X258.1 Y123.1); out along X only through the brush to the park
(nozzle at X341.5 Y167.4, machine X319.6 Y123.1, off the bed); prime the
0.6 mm back there, slowly, so that the prime is the stand for the frame;
back along X only through the brush, which wipes the primed nozzle; then
straight to where the layer starts, printing at once with no prime at the
print. Z stays at the new layer's height throughout, and the servo wiper
beside the brush is not used (its arm would hit the stage). The stand is
the Duet's `global.frameDwell` in milliseconds (800 in a file printed
without it): the prime's feed rate is worked out from it at every park.
`print` sets it (`--frame-dwell MS`) and
`python agent.py HOST frame-dwell MS` changes it while a job runs.
About 4 s a layer, which the estimate adds to the slicer's time. Where the
slicer retracts at a layer change itself, it also primes at the print,
and the stand is a plain dwell. `--frame-retract 0` (written into the
file, so it needs a fresh slice) gives a park with no retract and no
prime.

That is the park of a job without a priming wall. Slicing an OpenSCAD or
STL part adds one (owner, 2026-12-06; `--no-prime-wall` leaves it out, and
so does a part with no room for it): a narrow wall 15 mm long and as tall
as the part, on a foot, beside the part on the line towards the back-left
park and 16 mm clear of it (`<name>.walled.scad` and `<name>.walled.stl`
in the job folder are the model that is sliced, with `--dont-arrange`).
The slicer prints it as a second part, with the profile's brim. A job
with the wall parks at the back left (machine X-10 Y150, T2's nozzle over
the bed's back-left corner), not at the brush: the layer ends with a
retract, the head goes straight to the park, stands for a plain dwell of
`global.frameDwell`, and comes back to the wall, where the slicer's own
prime lands. Nothing is primed at the park or on the part, and the wall
takes whatever the nozzle oozed on the trip. About 3 s a layer.

**The rule, and what is refused** (owner, 2026-12-06): after every park
for a timelapse frame the first plastic lands on the priming wall, never
on the part. PrusaSlicer prints the wall first in most layers but not in
all: on `teeth_collars` it printed the part first and the wall last on 15
of 138 layers, so the prime after the park landed on the part; on one of
them it carried straight on at the part with no retract at all, the layer
starting within 2 mm of where the last had ended. Why it changes its
order at those heights is not known. So after slicing, `toolchanger.wall_first` moves the
wall's G-code to the start of every layer where it is not already there:
the file is cut at the slicer's retracts (each is followed by `G92 E0`,
so a block does not depend on the one before it), the wall's blocks go
first, a layer that started without a retract gets one before its Z
move, and the part is picked up where it was left (travel, prime, the
slicer's count of filament put back). The filament laid down and the
number of extruding moves are checked to be the same before and after.
`toolchanger.prime_wall_first` is the test (the first move after each
layer change that pushes filament out, a prime standing still included,
must be on the wall; the first layer is left out, it starts with the
skirt), and it is a refusal, not a warning: slicing stops, and
`agent.py print` stops, on a file with any layer that starts off the
wall, and on one `wall_first` cannot put right (relative extrusion or
relative moves, a retract without `G92 E0`, plastic laid down off the
layer's height, the wall and the part printed without a retract between
them). A file sliced before 2026-12-06 is refused the same way: slice
the model again.

With Z-hop (`retract_lift`; the profiles here have none) the rule
applies at the layer changes, where the parks are, and not at the hops
inside a layer (owner, 2026-12-06): a hop gets no park, no frame and no
trip to the wall. At a layer change the park is still made at the
layer's height, before the slicer's lift, and the head then goes from
the park straight to the wall (lift, travel, down, prime), not back over
the part. `wall_first` moves a block with its lift, and lifts its own
travel back to the part the same way; it checks that the same filament
is laid down at every height.

**When the frame is taken.** The job itself says when the head has
arrived: at every park, after the `M400` that waits for the move to end,
it adds one to the Duet's `global.frameAt`, and after the stand it sets
`global.frameLeft` to the same number (the first park of a file makes the
two counters if the Duet has none; `print` sets both to 0).
`timelapse.py --park` polls the globals ten times a second and asks for
the frame when `frameAt` has gone up; it never goes by the carriage's
position (on `teeth_collars` the Duet gave the park's coordinates while
the head was still at the print, and 15 of 138 frames show the head over
the part). When the Jetson answers that it has the picture the globals
are read again, and the frame's line in `timelapse/frames.jsonl` says
what was found: `"parked_at_ack": true` means the job had not yet
released the head, so it was held at the park from the request to the
picture; `false` means it had been released before the Jetson answered
(the picture may still be good, the record does not vouch for it); `null`
means the Duet could not be asked. The stand is 800 ms so that `true` is
the normal case: the poll that sees the signal starts up to 0.19 s after
the head arrives, the Jetson has the picture 0.23 to 0.49 s after that
(the 138 frames of `teeth_collars`, median 0.33; up to 0.56 the day
before), and the read-back takes some 0.05 s, so 0.45 s as a rule and
0.8 s at the worst seen. That is 0.6 s a layer more than the 200 ms the
owner found enough for the pictures (83 s on 139 layers), counted in the
estimate; `frame-dwell MS` lowers it, at the price of records that say
`false`. A file whose parks do not signal
(sliced before 2026-12-06) is refused: slice the model again.

**The head waits for the picture** (since the afternoon of 2026-12-06;
the paragraph above is how the stand was timed until then, and what a
park falls back to). After its signal the job loops in 50 ms dwells until
`timelapse.py` has set `global.frameShot` to the park's number, which it
does the moment the Jetson answers that it has the picture, or until
`global.frameWait` ms have gone by (10 s; `print` sets it). So a request
to the Duet or the Jetson that times out and is sent again costs that
layer a few seconds at the park and no longer costs the frame. A park
that got no answer adds one to `global.frameMiss`; after three in a row
(the timelapse has stopped) the head stops waiting and stands for
`global.frameDwell` (800 ms) as before, and waits again once a park is
answered inside that stand. `timelapse.py --park` gives a request to the
Duet 2 s, not 5, before it is sent again, and each frame's record has
`told_s`: from the poll that saw the signal to the job having been told,
which is about how long the head stood. A file sliced this morning has
parks that signal and do not wait: it is still printed, with a note in
the log, and a late picture of it can show the head.

**The movie.** `<job>/timelapse/timelapse.mp4` is made with ffmpeg as
H.264 (main profile, yuv420p in the video colour range), 1280 wide, with
a silent sound track and the index at the front of the file: the form
phones and WhatsApp play. `timelapse.find_ffmpeg` takes the one named in
`EDWIN_FFMPEG`, then `ffmpeg` on the PATH, then the one in this conda
environment, then the first one in a conda environment beside it (the
`printagent` env has none of its own, so today it is another env's).
Without ffmpeg the movie is OpenCV's MPEG-4, which WhatsApp refuses, and
the log says so in as many words. A frame whose record says
`"parked_at_ack": false` is left out of the movie and named in the log;
the picture stays in `timelapse/frames/`. The movie can be made again
from the frames at any time, with no printer and no camera:

```
python timelapse.py remake <job>/timelapse [--fps 12] [--movie other_name.mp4]
```

`--movie` writes under another name, for when the old file is open in a
player and cannot be replaced.

With `--timelapse`, the timelapse is started
before the print and the print is not started if it stops at once, or
until a frame has shown that the camera gives the print view.
`--view FILE` names camera settings other than `cam1_print_view.json`
(the flood-light view). `--port none` forces the Wi-Fi path;
`--port COM6` names the cable. `--timelapse` with no argument records into
`<job>/timelapse/`.

**The print view is proved with a frame.** The camera server answers
"ok" to new settings before it reopens the cameras, and it runs under
systemd with `Restart=always` and its own `imagingParams.json`
(SymbolicTM's: camera 1 is 1500 x 500). On 2026-12-06 the bed check's
restore crashed `nvargus-daemon` on the Jetson; `timelapse.py`'s update
30 s later was answered "ok" and then killed the server, which came back
with its own settings, and all 433 frames of spool_holder's six-hour
print are that crop, the wall above the bed (the Jetson's journal has
it: `journalctl -u camserver`). Since then `jetson_cam.set_view` sends
the settings and waits for a frame of their size, sending them again
meanwhile (a server that died is back in about 30 s), and
`bed.snapshot` and `timelapse.py` use it. `timelapse.py` saves that
frame as `<job>/timelapse/view_check.jpg` and then writes
`view_ready.json`, which `agent.py` waits for (150 s at most) before
`M32`; if the view cannot be had `timelapse.py` records nothing and
exits 3, and the print is not started. During the print every frame's
size is checked (`"size"` in `frames.jsonl`): one of another size is
logged at once as `WRONG VIEW`, marked `"wrong_view": true`, left out of
the movie, and the view is set and checked again for the next frame.

**The pick-up is checked with a frame (built 2026-12-12; tried on the
printer and switched on 2026-12-13).** The Duet's `tpre<n>.g` drives
into the dock, locks the coupler and drives out, and nothing tests the
result; the firmware reports the tool as selected either way. On
2026-12-12 recorder_v3p ran four layers with T2 still in its dock, and
on 2026-12-13 fit_rings_v3 ran eight. After every pick-up the job stands
where the tool's macros end, adds one to `global.toolAsk` and waits
(`toolchanger.pickup_check_code`). `timelapse.py` sees the question,
checks that the head is at that place, takes one frame of the whole
sensor (half size, shrunk on the Jetson), and compares the tool's window
with two reference crops, the tool in its dock and the tool on the head
(`calib/tool_check.json`, `calib/tool_check/dock<n>/`). The comparison
(`toolcheck.judge_head`) is a correlation on the pixels where the two
references differ, which a brighter, dimmer or moved lamp does not
change. SymbolicTM's own judge, the mean grey-level distance over the
whole window, was tried first and called every frame of the printer
"uncertain" against its references of 2026-11-07, as it did SymbolicTM's
own frames of three hours before those references: it works within one
lighting session and not across them. Only "with tool" passes: the job
is told through `global.toolOk` and `global.toolSeen` and goes on to
heat and wipe. A tool still in its dock, a doubtful picture (a hand in
it, the lamp off, the tool askew), a head that is not at its place, no
frame, or no answer within 180 s (`global.toolWait`) ends the job there:
its own lines turn both heaters off, set `global.toolFault` and `abort`.
Nothing moves, because where the tool is, is not known, and the
firmware's idea of the tool is left as it is for the same reason.
`agent.py` then refuses every print until someone has looked and run
`python agent.py HOST tool-ok`. The frame of every check is kept in
`<job>/timelapse/toolcheck/`, with a line in `toolcheck.jsonl`. The look
changes the camera's view to the whole sensor and back, so the print
view is proved again with a frame afterwards; it costs the job about six
seconds at the park. The head's place is the end of `tpre<n>.g` for T2
(machine X212.5 Y150) and T3 (X304.5 Y150), and for T1 the end of the
wipe in `tpost1.g` (X319.6 Y123.1), where two rectangles vote, T1's dock
and the head. What the rehearsal of 2026-12-13 showed, cold: T1, T2 and
T3 each picked up and docked, every state judged right (T2 and T3
against SymbolicTM's references of 2026-11-07 in other light); a job
that asked with the head empty was stopped by its own `abort` three
seconds later, heaters off, head where it stood (this Duet has no
`cancel.g` or `stop.g`); a job that picked T2 up, asked and was answered
went on and docked it. What is not covered: T1's references are of the
day itself, so only T2 and T3 have been judged across a change of light,
and no T1 job has run with the check (its place is read from
`tpost1.g`); a job in two tools does not carry the check yet
(`multitool.check_multi` has its own rules for what follows a tool
change); and a print started from the Duet's own page is not checked
(the job waits only while `global.toolCheck` is 1, which `agent.py` sets
around a print whose timelapse is running).

**The drop-off is guarded before a print, because that is how one miss
becomes several (found and built 2026-12-13).** After a pick-up that missed, the firmware
still believes it holds the tool. The next `T-1` (every job opens with
one) then runs `tfree<n>.g` with a bare head and the coupler pin locked:
the pin is driven into the plate of the tool that sits in the dock, Y
stalls and is off until the next home, and the tool's locking plate is
pushed in, after which the pin cannot engage behind it and the next
pick-up misses or holds the tool unlocked. So after a job that stopped
itself, or whenever the firmware's tool is in doubt: never send `T-1`
while the tool is in its dock; send `T-1 P0`, which makes the firmware
forget the tool and runs no macro, then home. `agent.py` now looks
before a print (`dropoff_guard`, ahead of the home and of the job's
opening `T-1`), and only when the firmware has a tool selected: one
whole-sensor frame, judged by `toolcheck.judge_dropoff`. The tool seen
in its dock, wherever the head stands (a docked tool looks the same from
anywhere; T1's "dock" rectangle decides alone): `T-1 P0` is sent and the
print goes on to its home. The tool seen on the head with the head at
the tool's park, or its dock seen vacant (T1, whose dock has a rectangle
of its own: the tool is out of its dock, and a drop-off into a vacant
dock meets nothing): nothing is sent and the job's `T-1` docks it.
Anything else, or no frame: nothing is sent and no print starts; the
message says what to look for. A tool whose park is in front of its dock
(T0) is read differently, because on the head at its park it stands
where it stands in the dock, as the camera sees it: at the park the
whole window decides, by the head beside the tool; within 60 mm of the
park and not at it nothing is said; further away its dock is compared
with a third reference, `dock_vacant.png`, of the dock with the tool
gone. The frame and a line of `dropoff.jsonl` are kept in
the job folder. `python agent.py HOST tool-guard` runs the same look by
itself (frames in `<parts>/tool_guard/`). Tried on the printer without
motion: `T2 P0` made the firmware believe T2 selected while it sat in
its dock, the guard read "in its dock" (0.90 and -0.20) and sent
`T-1 P0`. On the 18 frames of the rehearsal, judged for each of the
three tools with the head at four places, a tool out of its dock was
never read as in it; T3 seen from afar reads "uncertain" about one time
in four, which stops the print and sends nothing. What is not guarded:
T0, the camera tool, which has no reference pictures here (said as
`DROP-OFF NOT GUARDED`, and the job's `T-1` runs as before); a tool on
the head anywhere but at its park (after a print cancelled from the
Duet's page the guard stops and the user sends `T-1`: Edwin does not
move a head it cannot place); the drop-offs inside a job in two tools,
where the tool was confirmed at its pick-up but is not looked at again;
and a job started from the Duet's own page.

**After a job that completed, the camera looks at the tool's dock (built
2026-12-13, not yet run on the printer).** A job ends by dropping its
tool off, and that day fit_rings_spool_ring was reported completed with
T2 fallen from its dock on that last drop-off. Once the job and its
timelapse have ended, `agent.docked_after` takes one whole-sensor frame
and asks the drop-off guard's question the other way round
(`toolcheck.check_dropoff(after_job=True)`): the firmware has no tool,
is the tool in its dock? The job's `M84` has switched the motors off by
then, so the axes say "not homed", but the head stands where the job
left it a moment before, and that position is used; "in its dock" still
needs the picture of the tool in its dock. Seen in its dock: one line,
"dock look after the job: T2 is in its dock". Anything else: `TOOL NOT
IN ITS DOCK` in the log, the job's last line says "completed; TOOL NOT
IN ITS DOCK", `agent.py` exits with 2, and `global.toolFault` is set to
2 on the Duet, so no print starts until the owner has looked, put the
tool back and run `python agent.py HOST tool-ok` (the refusal says the
tool "was not seen back in its dock"). Nothing that moves anything is
sent. No references for the tool, or no frame: `DOCK NOT CHECKED after
the job`, and no fault. The frame (`docked_<time>_T2_<state>.jpg`) and a
line of `dropoff.jsonl` are kept in the job folder. Judged offline on
the day's own frames: T2 after the wedge print reads "in its dock" (0.90
and -0.20), and the two frames of T2 fallen read "on the head" (-0.02
and 0.60; -0.01 and 0.61), which is not "in its dock" and would have
held the next print. Limits: the look is taken only after a job that
completed (after a cancel the tool may rightly be on the head, and the
guard before the next print looks then); only at the job's own tool; a
global does not outlive a restart of the Duet; and a tool that reads
"uncertain" though it is docked holds the next print until `tool-ok`.

**Changing Edwin.** Edit here, run `python -m pytest tests -q` (271 tests,
about two minutes; the OpenSCAD, PrusaSlicer and Blender ones skip where those
are missing), commit, push. The parts folder is never touched by git and
this repo never holds a part, a credential or the home network's name
(the Wi-Fi flash log has the SSID redacted).

## Files

| File | Role |
|---|---|
| `agent.py` | the pipeline: render, slice, prepare, check, upload, verify, start, watch, timelapse; everything into the job folder |
| `part.py` | the OpenSCAD side and the job folders: `render`, `preview`, `slice`, `fit`, `estimate`, `render-blender` (BlenderReality) |
| `duet.py` | Duet HTTP client: retries, reconnects, uploads (USB `M28` or Wi-Fi `rr_upload`), start |
| `duet_usb.py` | USB serial transport (`M28` stream) |
| `toolchanger.py` | rewrites PrusaSlicer output for one tool and checks it before it goes near the printer |
| `prusa.py` | PrusaSlicer console slicing and profile patching |
| `profiles/` | the E3D PrusaSlicer presets Edwin slices a bare STL with (see its README) |
| `timelapse.py`, `jetson_cam.py` | per-layer frames from Jetson camera 1 into an MP4; `python jetson_cam.py light off` if the ring is left on |
| `bed.py`, `calib/` | is the bed clear: a camera 1 picture scored against the empty-bed reference |
| `toolcheck.py`, `calib/tool_check.json`, `calib/tool_check/` | is the tool on the head after a pick-up: the corner camera's frame judged against two references, and the job told |
| `cam_preview.py`, `focus_map.py` | camera aiming and focus aids |
| `tests/` | offline tests against a fake Duet with fault injection; `test_part.py` also drives OpenSCAD, PrusaSlicer and Blender when installed |
| `firmware/` | DuetWiFiServer 2.2.0 (installed 2026-10-28) and the 1.23 release it replaced: Duet's binaries, no credentials |
| `runs/` | print logs, the launch script, the Wi-Fi flash and upload probes, and the Blender timing probe of 2026-10-28 |
| `documents/PLAN_part_front_end.md` | the plan: description to OpenSCAD to print, with the Blender render, and what each phase delivered |
| `documents/HANDOVER_2026-10-28.md` | what the SymbolicTM session did to the printer and measured |
| `.claude/skills/part/SKILL.md` | the `/part` skill: how a session designs, previews, slices and (on a yes) prints a part |
| `CLAUDE.md` | the rules for a session working in this repo |

## The link, measured

| When | RSSI | Loss PC to Duet, 64 B / 1200 B / 1400 B | Notes |
|---|---|---|---|
| 2026-10-27 evening | -70 dBm | 25% / 91% / - | tape over the antenna, charger beside the board, module firmware 1.23, 33 reconnections |
| 2026-10-28 morning | -70 dBm | 1% / 10% / 13% | tape off, still 1.23 |
| 2026-10-28 after the flash | -62 dBm | 1% / 1% / 1% | DuetWiFiServer 2.2.0, 802.11n, channel 8, 0 reconnections |

Loss was only ever in the PC-to-Duet direction (the ESP8266's receiver);
Duet-to-PC was always clean, and the board itself was always healthy. On
2026-10-28 the WiFi module was flashed from 1.23 (2019) to 2.2.0 over USB
(`M997 S1`, transcript in `runs/wifi_2026-10-28/flash_2026-10-28.log`; the
2.2.0 image and the 1.23 release are in `firmware/`). The Duet is 2.4 GHz
only; the PC's band never mattered. After the flash Edwin's 40 small
requests all succeed; their median latency rose from 23 ms to 81 ms
(tight spread, unexplained, harmless). Details in
`documents/HANDOVER_2026-10-28.md`.

### Uploads over HTTP: `rr_upload` works

Measured on 2026-10-28 with a raw-socket `POST /rr_upload?name=&time=&crc32=`
carrying `X-Session-Key` (`runs/wifi_2026-10-28/upload_probe2.py`,
`upload_probe3.py` and their logs):

* 13 of 13 uploads succeeded, 4 kB to 1.4 MB, verified by `rr_fileinfo`.
  1.4 MB took 31 to 37 s (about 40 kB/s); 300 kB took 6 to 28 s.
* `Connection: keep-alive` is required to get the `200 OK` back. With
  `Connection: close` the Duet writes the file but sends no status line.
* Why it failed before: each burst of lost frames stalls the send for
  0.3, 0.6, 1.2, 2.4 s (Windows TCP retransmission back-off). RRF closes
  an HTTP session idle for 8 s, so a few consecutive losses pushed the
  back-off past 8 s and the Duet dropped the connection with nothing
  written. That was the "fails at 8 s" of the 27th. With the better
  signal the stalls stay short; a retry covers the rare long one. Duet
  Web Control sends the same request with up to two automatic retries,
  which is why it "just works".
* Pacing the sends (small `SO_SNDBUF`, small writes) did not help
  consistently.

Consequences:

* USB `M28` stays the primary upload: lossless, about 150 kB/s.
* The cable-less fallback is `rr_upload` with keep-alive and up to three
  attempts, verified by `rr_fileinfo` size (`Duet.upload_wifi`). Through
  Edwin on the evening of the 28th: 2.26 MB in 16 s on the first attempt.
* The earlier note in `duet.py` blaming the command sandbox was wrong, and
  `paced_upload_probe.py` was the dead end that showed it.

## Design

| Job | Transport | Why |
|---|---|---|
| status, start, progress | Wi-Fi, small `rr_model`/`rr_gcode` requests, retried with backoff, session re-established on 401/403/503/resets | every request fits in one small frame |
| file upload | USB `M28` stream when the Duet is on a COM port | 1.4 MB in 11 s, lossless |
| file upload, no cable | Wi-Fi `rr_upload`, keep-alive, up to 3 attempts, `rr_fileinfo` size check | 2.26 MB in 16 s; a dropped connection is retried after the partial file is deleted |
| verification | `rr_fileinfo` size, or full `rr_download` compare (`--verify full`) | downloads are reliable |
| printing | from the SD card (`M32`) | the link can vanish mid-print without effect |

`M28` strips comments, trailing whitespace and blank lines, so a file
uploaded over USB is the stripped text on the card and verification
compares against that. `rr_upload` writes the bytes as sent, comments
included. The stripped file has no `;LAYER_CHANGE` markers and no
settings trailer, so for a USB-uploaded job RRF reports no layer number,
no layer count and no print-time estimate (`job.layer` stays null). The
watch loop and the timelapse therefore go by Z: the watch line shows
`z 18.35` instead of `layer 92/149`, and `timelapse.py` takes a frame at
every change of Z while printing (or, for a job with the timelapse parks,
each time the head stands at the park: those are moves, not comments, and
survive `M28`). `--port none` forces the Wi-Fi upload
when you want the Duet's own layer and time figures.

### The chunked Wi-Fi path, removed

`upload_wifi_chunked` (200 B `M28` writes into 8 kB chunk files joined by
`M98` calls, about 1.4 kB/s) was written on the 27th when nothing bigger
than a few hundred bytes got through. It was removed on the 28th with its
tests; its pause caveat (RRF 3.5 defers a pause until the running macro
ends) went with it.

### Commands never sent over USB

`M38`, `M587`, `M122` and `M30` over USB preceded the firmware crash of
2026-10-27 22:05 and are avoided on that transport. Files are deleted with
`rr_delete`. `M122` over Wi-Fi (`rr_gcode` then `rr_reply`) is fine and
was used on 2026-10-28. On opening the USB port Edwin sends `M29` first,
to close a file a crashed run may have left open, then `M115` to confirm
it is a Duet.

## Status

Done on the printer:

* 2026-10-27, scratch files, deleted afterwards: USB uploads of 24 kB,
  85 kB (real PrusaSlicer output, full verify) and 215 kB, all
  byte-exact, 1.3 s for 85 kB.
* 2026-10-27 23:27, the ball joint (`runs/ball_joint_20261027_232658.log`):
  `ball_joint.3mf` sliced through `--slice`, checked, uploaded over USB
  (1.41 MB in 11 s, size verified), started with `M32`, and watched for
  2 min 45 s until the printer was switched off while the bed was still
  heating. No layer was printed. Edwin reported that run as "completed";
  the handling of a printer that goes `off` or `halted` was corrected the
  same night and has only run against the fake Duet since.
* 2026-10-28: WiFi module flashed to 2.2.0; `rr_upload` measured by the
  probes, then through Edwin that evening: `ball_joint.T2.gcode` (2.26 MB,
  sliced from the STL) uploaded with `--port none` in 16 s on the first
  attempt, size verified, and deleted again.

Done without a printer on 2026-10-28 (phases 0 to 4 of the plan): the
ball joint sliced from a bare STL with the presets; `TinyAllenKeyHolder.scad`
previewed, rendered and fitted; the ball joint rendered in Blender in
33 s; a described part (`cube30_m3`, a 30 mm cube with an M3 hole) taken
from OpenSCAD source to checked G-code, two Blender pictures and an
estimate (1:46, 13.3 g) in its own folder.

* 2026-10-29 09:10 to 10:59, the first watched print (phase 5 of the
  plan, `cube30_m3/agent_20261029_090953.log`): `cube30_m3` uploaded over
  USB (876 kB in 4.8 s, size verified), started with `M32`, printed to
  completion in 1:48:39 and reported "completed; printer idle" (4148 link
  requests, no retries, no reconnects); timelapse MP4 of 138 frames in
  `cube30_m3/timelapse/`. The print showed that a USB-uploaded file gives
  the Duet no layer count (see "M28 strips comments" above), so the watch
  line and the timelapse now go by Z, and that a missed camera frame needs
  one retry.

* 2026-10-29 16:25 to 2026-10-30 07:53, `recorder_set` (179 mm tall, 15.5
  hours, 901 timelapse frames with the ring flashed per shot) printed
  perfectly and was then crushed by its own end-of-print park. `T-1` runs
  `sys/tfree2.g`, whose first move is `G53 G1 Z{global.SafeZ}` with SafeZ
  65 mm: at the end of a 179 mm print that raised the bed 120 mm into the
  nozzle, still at 220 C because the heater-off came after the park, and
  the fast X/Y moves to the dock knocked the part off. The Duet reported
  idle and nothing in the log looked wrong; the frame after the last layer
  shows the bed risen out of view. Every tool change (`tfree0-3.g`,
  `tpre0-3.g`) and `homeall.g`/`homez.g` make the same move. Fix in two
  places: the eight tool-change macros wrap the move in
  `if move.axes[2].machinePosition < global.SafeZ` (originals and guarded
  copies with a diff in `3DParts/duet_sys/`), and Edwin's end G-code turns
  the heater off before `T-1` while `agent.park_check` reads SafeZ and
  `tfree<tool>.g` from the Duet and refuses a part taller than SafeZ minus
  5 mm unless the guard is there. Homing with a tall part left on the bed
  is still unguarded: Edwin's bed check runs after homing, so clear the
  bed before a power cycle.

* 2026-11-02, two owner rules. A print that does not complete between
  23:00 and 08:00 (aborted, cancelled, or the agent itself failing) gets
  its tool heater and bed turned off (`agent.heat_off`, `NIGHT`); by day
  the heat is left as it is, and a print the firmware halted cannot be
  told anything. And the start G-code now wipes the hot nozzle four passes
  over the static wire brush before the first layer, using the stroke from
  the Duet's `macros/wipe.g` (X300..341.5 at Y167.4) without its purge,
  servo and fan steps (`toolchanger.brush_wipe`).

* 2026-11-02, mesh bed compensation. Found with a print running: the
  start G-code loaded the height map (`G29 S1`) before picking up the
  tool, and `tpre2.g` runs `M561`, which clears it, so every print so far
  ran with `move.compensation.type` "none". The map is now loaded after
  the tool change and the brush wipe, `toolchanger.check` refuses G-code
  that extrudes without a `G29 S1` after its last tool change, and
  `watch` reads the compensation type at the first layer and cancels the
  print (`M0`) if two polls say "none". Owner rule: a height map older
  than four months (`heightmap.csv` was from 2026-04-13) is probed again
  before the print (`G29` on the M557 grid, carriage with no tool, after
  the bed check; `agent.mesh_check`, `duet.probe_mesh`).

* 2026-11-02, the outcome line. A job cancelled with `M0` was logged as
  "completed", exit 0: RRF 3.5.4 has no `lastFileCancelled` or
  `lastFileAborted`, so that test never fired. `agent.job_outcome` now reads
  `job.lastDuration`, the print time after a normal finish and 0 after a
  cancel or abort (GCodes::StopPrint). The cancelled side was read off the
  printer; the completed side is from the 3.5.4 source and awaits a finished
  print.

* 2026-12-05, the head out of the picture. The timelapse shot each frame
  at the layer change with the tool wherever it was, over the part. Now
  the job parks the carriage at the axis minima (machine X-35 Y-49, read
  from the Duet that day; with T2 on, the nozzle is about 13 mm left of
  the bed and 5 mm in front of it) after the Z move of each layer change
  and holds it 3 s (`toolchanger.frame_parks`), and `timelapse.py --park`
  shoots when `move.axes` puts the carriage there and
  `move.currentMove.requestedSpeed` is 0. The slicer has retracted by
  then; where it has not, the park retracts and primes again. Written
  with a print running, so not yet seen on the printer: watch the first
  parks of the next print (the first is at first-layer height) and the
  timelapse log, which says when a frame arrived after the head had left.

* 2026-12-05, later: the official timelapse park is machine X-10 Y150.
  The corner above was the wrong one. Camera 1 looks from the front-right
  corner of the bed (its picture shows the bed rulers, X300 Y0 nearest the
  lens), so the axis minima put the gantry beam between the lens and the
  part. With the owner at the printer and the flood light on, T2 was
  picked up cold, put 2 mm above the plate and walked back and left in
  steps, a picture at each: at machine X-11.6 Y150.95 the head sits along
  the top edge of the frame and shadows only the back-left corner of the
  plate. X-10 Y150 is inside what was tried; Y150 is the line the
  tool-change macros run along in front of the docked tools. The nozzle is
  then over the bed at about X11.9 Y194.3, so a part in that corner has
  the nozzle standing on it (`prepared_gcode` warns). The clearance was
  judged by eye for T2 only.
  Timing, measured the same day: a poll of the Duet costs 0.17 s
  (`state.status` 77 ms, `move.axes` 25 ms, `move.currentMove` 64 ms). The
  Jetson answers a capture only once it has read the frame
  (`cam_server.do_capture`), so that answer is the acknowledgement: 0.2 to
  0.3 s after the request under steady light (flood, or the ring already
  lit), 2.65 s when the ring is flashed for the shot (0.6 s settle and ten
  frames flushed at 8 fps), then 0.53 s to send the picture and 1.4 s to
  switch the ring off. So 3000 ms was too short for the flash, and the
  file default is now 3500; under steady light about 1000 ms should do.
  The dwell reads `global.frameDwell` at each park
  (`G4 P{exists(global.frameDwell) ? global.frameDwell : 3500}`, tried on
  the Duet: 3500 gave 3.8 s, 1000 gave 1.2 s), `timelapse.py` asks for the
  frame before anything else and records, per frame, the time to the
  Jetson's answer and whether the head was still parked then
  (`<job>/timelapse/frames.jsonl`). The dwell is to be tuned on the next
  print: `documents/PLAN_frame_dwell_tuning.md`. Setting camera 1 to
  30 fps in the print crop left the camera server silent for some seconds;
  it came back and SymbolicTM's settings were restored. Do not try it
  during a print.

* 2026-12-05, evening: the park seen on a print and the dwell tuned.
  `dwell_tune_tube` (a 40 mm square tube, 74 layers, 3.7 g) printed under
  the flood light with no ring, 42:40 against the slicer's 35:36. All 74
  frames show the head parked at the top left and the plate clear. A
  sub-agent stepped `global.frameDwell` down while it ran: 2000, 1500,
  1200, 1000 and 800 ms each gave five frames of five with the head still
  parked when the Jetson had the picture; 600 failed that test on its
  fourth frame; 700 then held ten in a row and failed once in the 45
  frames it ran for. The pictures of both failures look right, since the
  exposure ends before the Jetson answers. The Jetson had each frame 0.37
  to 0.56 s after the poll that found the head parked. The default is now
  800 ms, and a park costs about 3.3 s a layer (2.3 s of it the trip).
  The record is `dwell_tune_tube/timelapse/dwell_tuning.md` in the parts
  folder. Seen on the part: bits hang off the corner where the head leaves
  and returns. The profile does not retract at a layer change, so the park
  retracts and primes standing on that corner; the fixes to try (return to
  the layer's start, a small Z lift, a longer retract) are planned in
  `documents/PLAN_frame_dwell_tuning.md` and not built.

* 2026-12-05, night: out and back, no dwell, no retract. `outback_tube`
  (the same tube on a cleared bed) printed with
  `--frame-dwell 0 --frame-retract 0 --park-near 60`, 41:51. The park is
  `G53 G1 X-10 Y150`, `M400`, `G4 P0` and the slicer's own travel to the
  layer's start. All 74 frames were taken with the head within 60 mm of
  the park; the Jetson had each 0.24 to 0.49 s after the poll that found
  it there, with the head then 0 to 34.5 mm from the park (under 15 mm in
  73 of 74). Of the 29 pictures looked at, including the 34.5 mm one,
  every one shows the tube clear and the plate sharp; the other 45 were
  judged on the numbers. The dwell was never raised. Seen in the
  pictures: fine strings across the tube's opening at the end and a small
  nub at its left corner from about layer 30. The record is
  `outback_tube/timelapse/dwell0_review.md` in the parts folder. The
  owner's verdict on the corner, and whether the trip can stop short of
  the park, are open.

* 2026-12-05, late: the brush park printed, and the priming wall built.
  `brush_tube` (the same tube) completed in 44:03 with the park beyond
  the wire brush and the prime made there as a 0.5 s stand: 1.8 s a layer
  more than the trip to the back left, 4.1 s a park in all. All 74 frames
  were taken with the head at the park by the Duet's account, and the
  whole plate is clear in them. But the head is out of place in 24 of the
  74, by up to 67 pixels (`assets/timelapse_park_20261205/head_shift.py`
  measures it): every one of those was asked for 2 mm or more before the
  head arrived, and the 25 asked for within 2 mm are all in place. The
  camera exposes soon after it is asked, so the frame is now asked for
  within 1 mm of the park (`toolchanger.FRAME_SHOT_NEAR`). On the part,
  from the pictures: no strings across the opening; thin threads lying on
  the plate at the front left and one at the back right; a small bump on
  the right wall near the back-right corner from about layer 65. The
  owner saw the skirt catch the nozzle's drop and grow a little pile that
  wiped it on later returns, and judged the print clean. From that came
  the priming wall (`--prime-wall`, above), built and tested offline, not
  yet printed. The servo wiper by the brush is not used. The record is
  `brush_tube/timelapse/brush_review.md` in the parts folder.

* 2026-12-06, after midnight: the priming wall, twice. First as lines the
  park printed itself, out and back at each layer change (`wall_tube`, 10
  layers, 200 ms dwell): the part came out better, the head stood in the
  same place in all ten frames at 200 ms (now the default), but the wall
  did not stick and was pulled off the plate. Then as a part of the
  sliced model, on a foot, with the slicer's brim, on the back-left side
  with the park back there (`objwall_tube`, 10 layers): completed, wall
  and tube both whole, and the owner adopted it ("lock it in"). That
  print has no timelapse: `timelapse.py` stopped on its new `--park-at`
  option (a value starting with "-" given as a separate word), and the
  agent printed on regardless. Fixed, and a print whose timelapse was
  asked for and stops at once is no longer started. `bed_before.jpg` and
  `bed_after.jpg` in the job folder are the only pictures of it. Still to
  see on a print: the frames from the back-left park with the wall, and a
  tall part.

* 2026-12-06, morning: two faults from `teeth_collars` (139 layers,
  printed overnight with the wall and the back-left park), fixed offline;
  nothing has been printed with the fixes yet. The first plastic after
  the park went onto the part on 15 of 138 layers (98 to 107 and 110 to
  114), where the slicer left the wall till last: `wall_first` now moves
  it, and a file with a layer that starts off the wall is refused. The
  head is in 15 of 138 frames, because the frame was set off by the
  carriage's reported position: the job now signals its arrival
  (`global.frameAt`), each frame's record says whether the head was still
  held at the park, and the default stand is 800 ms. A fresh slice of
  `teeth_collars` into a scratch folder has no layer starting off the
  wall and passes the checks; the file that was printed is now refused
  on both counts. Still inference, to be seen on a print: that the
  position reading was the cause of the 15 bad frames (the Duet's
  documentation says only that the field is refreshed at most every
  200 ms during a move), and that the Jetson's picture is always exposed
  after the request, which `parked_at_ack: true` relies on (a head in a
  frame recorded `true` would show it is not). The bed check was skipped
  on that print: `calib/cam1_bed_empty.jpg` does not exist.

* 2026-12-06, midday: `teeth_collars` printed again (09:20 to 10:48)
  with the fixes, and the signal held: of 139 park frames 135 are
  recorded `parked_at_ack: true`, and none of those stands out from its
  neighbours when the frames are compared
  (`assets/timelapse_movie_20261206/find_head.py`; `head_frames.jpg`
  beside it shows frames 63, 64, 71 and 40). Four
  are recorded `false` (layers 40, 64, 71 and 118), and two of the four
  (64 and 71) show the head over the part. Each of the four pictures came
  3.4 to 5.7 s after the head arrived, against a stand of 0.8 s: the
  agent's own log has a request to the Duet timing out and being sent
  again at 09:54:27 and 10:06:51 (the Duet client waits 5 s), and 3.4 s
  is the Jetson's 3 s wait and one more try. So the sequence in the file
  was right and the picture was late. Changed: the frame is asked for at
  once after the signal (the once-a-second status request had sat
  between the two), and a frame recorded `false` is left out of the
  movie. Not changed: a request that times out at the moment of a park
  still loses that frame, about three in a hundred here. To lose none
  the job would have to hold the head until the timelapse says it has
  the picture; that is the owner's decision and needs a test print. The
  movie was MPEG-4 part 2, which WhatsApp refuses; it is now H.264 by
  ffmpeg (above), and `timelapse_whatsapp.mp4` in that job's timelapse
  folder is the remake (136 frames, 4.3 MB). Not yet seen: that movie
  played in WhatsApp.

* 2026-12-06, evening: the head waits at the park for the picture (the
  owner's decision). Built, and tried dry on the Duet three times with a
  job that moves and heats nothing (`assets/handshake_20261206/`, with
  the figures in `results.txt`). With nobody answering, the head waited
  the whole of a 2 s limit at three parks (2.05 to 2.20 s) and from the
  fourth stood for the plain 800 ms. With `timelapse.py` answering it
  stood 0.39 to 0.68 s at eleven parks, all twelve frames recorded
  `parked_at_ack: true`. With an answer held back 4 s, as the late
  pictures were this morning, it stood 4.35 to 4.46 s and was still held
  when the answer came, four times of four. Not yet seen: a print with
  it, and a request really lost on the Wi-Fi.

* 2026-12-06, evening: the bed's clearance at a tool change. The macros
  take the bed to machine Z 65 (`global.SafeZ`), a height above the
  plate; the owner wants a clearance above the part. Read from the Duet
  today (`3DParts/duet_sys/live_20261206/`): `tfree2.g` is guarded, but
  since 2026-11-07 it homes Y with `G28 Y`, and `homey.g` takes the bed
  to SafeZ with no guard. A T2 print taller than about 59 mm would be
  raised into the nozzle at its end, the fault of 2026-10-30 again, and
  `park_check` passed such a part because it read only `tfree2.g`. It
  now follows the drop-off into the home macro and refuses a part taller
  than 60 mm on T2 until the Duet's macros are changed. Drafts, nothing
  uploaded: `3DParts/duet_sys/clearance_20261206/` and the diff in
  `assets/bed_clearance_20261206/`. `tfree1.g` and `tfree2.g` lower the
  bed from where it is by `global.toolClear` (10 mm) plus what the next
  tool reaches lower; `tpre1.g` and `tpre2.g` leave it there after a
  drop-off; `homex.g`, `homey.g` and `homec.g` get the guard. Not tried
  on the printer.

* 2026-12-12: the guarded `homey.g` is on the Duet (the owner: "fix the
  bug that knocks the objects off and crushes them at the end of a
  print"). It is the draft of 2026-12-06: the move to SafeZ only when
  the bed is closer than that. Written beside the old file, read back
  the same, then moved onto `0:/sys/homey.g`; the old file is on the
  card as `0:/sys/homey_before_20261212.g` and in
  `3DParts/duet_sys/live_20261206/`. `park_check` now passes a tall part
  on T2 again. Tried with motion the same day, cold, no tool on, the
  owner's yes ("Run the check"): `G28 Y` just after switch-on lowered the
  bed to 65 and homed Y; then `G90`, `G53 G1 H2 Z100 F1200`, and a second
  `G28 Y` homed Y with the bed read at 100 nine times through the home
  and at the end (the old file would have raised it to 65). The bed was
  left at 100, Z unhomed. Script and output:
  `assets/bed_clearance_20261206/check_homey.py`,
  `check_homey_20261212.txt`. Not tried: the end of a real print of a
  tall part on T2. Later the same day, on the owner's "Yes, guard
  both", `homex.g` and `homec.g` got the same guard the same way
  (`put_macro.py`; old files on the card as `homex_before_20261212.g`
  and `homec_before_20261212.g`); read back the same. Tried with motion
  on the owner's second "Run the check", the printer by then homed with
  the bed at 65 and no tool on: `G90`, `G53 G1 Z100 F1200`, then `G28 X`
  (which runs `homey.g` first) and `G28 C`, the bed read at 100 through
  both homes (18 and 32 reads), then `G53 G1 Z65 F1200` to put it back
  (`check_homex_homec.py`, `check_homex_homec_20261212.txt`). Not
  changed on the Duet: `homez.g`, `homeall.g`, and the
  clearance drafts.

* 2026-12-13: the pick-up check tried on the printer, cold, and switched
  on (the owner: "Test the head check and tool pick process"). Found
  first: the fit_rings_v3 print of 11:02 had run eight layers with T2 in
  its dock, the firmware saying T2 was on the head, and the check as
  built on the 12th called every frame "uncertain" (13 to 26 grey levels
  from both of SymbolicTM's references of 2026-11-07, tolerance 5; its
  own saved frames of three hours before those references read the same,
  23 of 32). The judge now correlates the frame with each reference on
  the pixels where the two differ; with it 25 of November's 26 cycle
  frames of T2 and T3 read right (the other shows a tool in neither
  place and reads "uncertain") and so did every frame taken today: T2
  four times in its dock and three on the head (0.88 to 0.93 with the
  right reference, -0.14 to -0.19 with the other), T3 once round, and T1
  twice round against references cut today at the end of its wipe
  (machine X319.6 Y123.1), picked up with `tpre1.g`'s moves sent one by
  one so that nothing heated. A frame with a hand at the tool read
  "uncertain". Two jobs of a few lines ran with `timelapse.py`
  answering: the head empty at T2's park, asked, answered "still in its
  dock" in 3 s, and the job's own `abort` stopped it with the bed heater
  off, the head where it stood and `global.toolFault` set; then T2
  picked up, asked, answered in 6 s, and docked. Sent to the printer
  besides those: `M140 S0`, `G90`, `G53 G1` moves to the parks, `T-1`,
  `T-1 P0`, `G28`, `T2`, `T3`, the two coupler macros, and whole-sensor
  frames from the Jetson, whose own settings were put back. One of those
  was a mistake: the first `T-1` was sent on the firmware's word with
  the head bare, and drove the locked pin into T2 in its dock (Y
  stalled; the owner reset the tool's locking plate and re-homed). That
  is the fault described above under the drop-off, and Edwin does not
  guard against it yet. Also seen and not Edwin's to mend: heater 3
  (T2's) is in fault on the Duet since the morning ("exceeded allowed
  temperature excursion: target 220 actual 194.8") and no print with T2
  will heat until it is looked at and reset; the owner saw the drop-off
  pull T2 a little way out of its dock as the head withdrew, which the
  frames, taken after it was pushed back, do not show. The same
  afternoon the first print with the check on (dock_shim_wedge, T2,
  after the owner had heater 3's fault reset with `M562 P3`): asked at
  the park, answered "T2 is on the head" (-0.16 and +0.92), the print
  view proved again four seconds later, and the first layer began at
  223 C (the owner: "Head pick up is good"); it finished in 17 minutes,
  24 of 24 parks pictured with the head held. Then the look before a
  drop-off was built (`agent.dropoff_guard`, `toolcheck.check_dropoff`,
  `agent.py HOST tool-guard`) and tried without motion: `T2 P0`, the
  guard's frame, `T-1 P0`. Then the reference tools (the owner: "Create
  camera reference tools in edwin for the guards"): `bed.py reference
  HOST` with its pose, taken at once on the owner's word that the bed
  was empty (after `G28`; the owner had lowered the bed by hand), and
  `toolcheck.py reference` and `look`. SymbolicTM's references for T0
  were tried offline and left out: on Edwin's judge they read today's 18
  frames, all with T0 in its dock, as "in its dock" 15 times with
  margins of 0.31 to 0.35 where 0.30 is the least allowed, and 10 of
  SymbolicTM's own 14 other T0 frames as "uncertain"; none was read as the
  wrong state. T0 needs a pair of its own, taken with the new command,
  which needs T0 picked up once with the bed empty. The owner answered
  the queue's four questions (`documents/PLAN_print_queue.md`). The
  afternoon's second print, fit_rings_spool_ring (Picardo's gauge and
  the spool ring merged on one plate, no priming wall, on the owner's
  "Merge them and print"), was the first to pass the drop-off guard and
  a scored bed check before it started. It completed in 2:09 (32
  frames, 31 with the head held at the park, the last one after the
  end, no wrong view). A minute after its end `python toolcheck.py look`
  read T2 as "on the head" (0.61; -0.01 with it in its dock) while the
  firmware had no tool: the frame shows the head at T2's park and T2's
  extruder in neither of the two places the references know. The owner
  looked that evening: T2 had fallen down and was not on its dock. The
  print-view frame taken two seconds after the job's end shows the plate
  with only the parts on it, so T2 came off during the job's last
  drop-off or straight after it, and not onto the plate. It was the
  first drop-off by the machine onto the shim wedges glued behind the
  docks that afternoon (the glue still drying when the print began);
  that morning, before the shims, the owner had seen the withdrawing
  head pull T2 a little way out of its dock. The owner then found the
  locking pin very loose: it can slide, fail to engage, or hook the tool
  as the head withdraws (axle grease had held it before), and trapped a
  piece of PTFE tape in it, which made it stiffer. Whether the pin, the
  shim or both made T2 fall is not known. Nothing was sent to the
  printer after the job. It showed two gaps: a position left by `M84`
  was taken for the head's place (closed: with X or Y not homed the head
  is not placed, and no reference is taken), and nothing looked at a
  dock after a job's last drop-off (closed that evening, offline:
  `agent.docked_after`, described above; not yet run on the printer).
  T0's three references are not taken: after a print the axes are not
  homed, and a home probes the bed. Not done: a T1 job with the
  check; a job in two tools; the guard for T0 and for a tool on the head
  away from its park; a guard seen to stop a real print.
  Records in `assets/toolcheck_rehearsal_20261213/` and
  `assets/dropoff_guard_20261213/`. That evening, on the owner's "Make
  the t1 and t2 pick ups and drop offs the same - using T2 as the
  model", "keeping anything that is specific to TPU in the T1", and
  "Yes, upload them" after seeing the drafts, T1's three macros on the
  Duet were replaced (the old ones are on the card as
  `tpre1_before_20261213.g`, `tpost1_before_20261213.g` and
  `tfree1_before_20261213.g`; no G-code was sent). `tpre1.g` no longer
  sets the bed and T1's temperatures and no longer runs `tpu.cfg`, which
  sets them too; that file's five other lines (retraction, pressure
  advance, jerk, speeds, accelerations) are now in `tpre1.g`.
  `tpost1.g` no longer runs `tpu.cfg`; it still waits for T1, switches
  its fan off, primes 2 mm and wipes, ending where it did, so T1's
  reference pictures stand. `tfree1.g` no longer sets T1's temperatures
  and docks as `tfree2.g` does: Y homed with the tool on, the seat at
  F2000, 0.75 s for the dock magnet, 0.5 s after the coupler opens, a
  creep out at F300; it keeps TPU's 2 mm retract, T1's dock position
  (X75, Y221.3) and T1's fan. So a T1 pick-up heats nothing and a job
  must set T1's and the bed's temperatures itself, as Edwin's jobs do;
  a cold pick-up's prime is refused by the firmware and its wipe still
  runs. Not run on the printer since the change. `tpu.cfg` itself is
  unchanged. Records in `assets/t1_macros_20261213/`. Then a cycle test
  on the owner's word, cold, each pick-up and drop-off judged by the
  corner camera: T2 ten of ten (on the head 0.89 to 0.90, in its dock
  0.87 to 0.89 every time), T1 two of two with its new macros, the head
  moved to machine X150 before each T1 drop-off because the Y home from
  the wipe position drags T1's fan along the belt; the owner stopped the test there, so T3 and T0
  were not run. T1 still held a standby of 180 C from the old macros and
  began to heat when it was dropped off; `G10 P1 R0 S0` zeroed it.
  Results and analysis in `assets/tool_cycles_20261213/RESULTS.md`.
  After the test, on the owner's "Yes, add it", `tfree1.g` got that
  move itself: before its Y home, when the head is right of machine
  X200, `G53 G1 X150 F6000` (the old file is on the card as
  `tfree1_before_20261213b.g`; the condition was tried on the Duet with
  an `echo`; the macro has not run since). Records in
  `assets/t1_macros_20261213/x_clear/`.

Offline: `python -m pytest tests` (271 tests, about two and a half minutes) covers resets,
expired sessions, Wi-Fi uploads with dropped connections, USB, the watch
loop, the job folders, fit and estimate, the timelapse's layer detection,
its parks and their signal, the movie (H.264 when ffmpeg is found, late
frames left out, the remake), the priming wall first in every layer,
the park check, the night heat-off, the brush wipe, the mesh rules, and, when the tools are installed, OpenSCAD rendering,
slicing with the presets and a Blender render.

Not yet done: the `/part` skill driven by a fresh session typing `/part`.
Lighting: Edwin does not use the Jetson's read ring (owner, 2026-12-05).
The ring is on the camera tool, so during a print it only backlights the
scene and throws a shadow, and flashing it cost 2.65 s a frame. The
timelapse and the bed check rely on the room light or the flood light,
which Edwin cannot switch: someone has to leave a light on for a
timelapse. `cam1_print_view.json` is set for the flood light (15 ms,
gain 1, no `led` block); `--view FILE` names other settings for a dimmer
room. From 2026-10-29 to 2026-12-05 the view flashed the ring for each
shot (100 ms, gain 2); the code still flashes it for a view that has a
`led` block, and `python jetson_cam.py light off` turns off a ring left
on. A timelapse
restarted into the same folder continues the frame numbering and makes
one MP4 of the whole set; stopping one by killing it leaves a dead
puller on the Jetson that steals alternate frames for twenty minutes. The `printagent` env needs
`pyzmq`, `opencv-python-headless` and `numpy` for the timelapse.
