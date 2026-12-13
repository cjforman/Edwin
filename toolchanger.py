"""Make PrusaSlicer G-code safe for the E3D ToolChanger (RepRapFirmware).

The E3D printer profile is a single-extruder profile with ``T2`` written into
its start G-code. PrusaSlicer still thinks it is driving extruder 0, so it
heats tool 0 (``G10 S220 P0``), waits on every heater (``M116``), and at the
end turns off "the current tool" and homes X with the tool still attached.
``prepare`` rewrites those lines for one real tool and adds the tool-changer
moves:

    T-1               drop off whatever is on the carriage (the camera tool)
    ...bed heat, G28 as sliced...
    G10 P<t> S R      heat the print tool (active and standby)
    T<t>              pick it up (RRF runs tfree/tpre/tpost)
    M116 P<t>         wait on that tool only
    brush wipe        four passes over the wire brush (brush_wipe)
    G29 S1            load the height map: AFTER the tool change, because
                      tpre/tfree run M561, which clears the mesh (found
                      2026-11-02 with a print running at type "none")
    ...print...
    lift Z 5          clear of the part
    G10 P<t> S0 R0    heater off
    T-1               park the print tool (tfree<t>.g: its move to SafeZ must
                      be guarded for parts taller than SafeZ, agent.park_check)

``check`` then proves the result is what we think it is before it goes near
the printer. ``frame_parks`` adds the timelapse's park at every layer change:
the head goes out through the wire brush to the far side of it, off the +X
edge of the bed, stands there for the frame while it primes, and comes back
through the brush.
"""
import math
import os
import re

BED_X = (0.0, 300.0)
BED_Y = (0.0, 200.0)
MAX_Z = 300.0
MIN_EXTRUDE_TEMP = 170.0

_HEAT_P0 = re.compile(r"^G10 S(\d+(?:\.\d+)?) P0\b.*$")

# The static wire brush, off the +X edge of the bed: the stroke that the
# Duet's macros/wipe.g makes (X300..341.5 at Y167.4, tool coordinates). The
# head moves in X and Y only, so the brush height needs no Z move; after a
# tool change the bed sits at SafeZ, well below it.
MESH_LOAD = "G29 S1 ; load the height map (after the tool change: tpre runs M561, which clears it)"

BRUSH_X = (300.0, 341.5)
BRUSH_Y = 167.4
BRUSH_PASSES = 4


def brush_wipe(passes=BRUSH_PASSES):
    """G-code for `passes` out-and-back strokes over the wire brush, hot nozzle, no purge."""
    x0, x1 = BRUSH_X
    lines = [f"G1 X{x0:g} Y{BRUSH_Y:g} F10000 ; to the wire brush ({passes} passes, from macros/wipe.g)"]
    for _ in range(passes):
        lines += [f"G1 X{x1:g} F5000", f"G1 X{x0:g} F5000"]
    lines.append("G1 X280 F10000 ; off the brush")
    return lines
_WORD = re.compile(r"([A-Z])(-?\d*\.?\d+)")

# The timelapse park, the official one since 2026-12-05 night (owner): the
# far end of the wire brush's stroke, off the +X edge of the bed. The head goes
# first to a staging point level with the brush and still over the bed, then
# out along X only through the brush to the park, stands there for the frame
# while it primes, and comes back along X only through the brush, which wipes
# the primed nozzle. Tried by hand that night with T2 cold and the bed 2 mm
# below the nozzle: the nozzle passed through the brush cleanly (owner, at the
# machine), and at the park the head is at the right edge of camera 1's frame
# with the whole plate clear. The stroke and its speed are the Duet's own
# macros/wipe.g (BRUSH_X, BRUSH_Y, F5000), which purges at the same X341.5. The
# X axis stops 8.9 mm beyond the park. The servo wiper beside it (M280 P4) is
# NOT used: with the bed at print height its arm would hit the stage (owner).
# Machine coordinates, for T2 only (its offsets are X21.9 Y44.3). It replaces
# the back-left park, machine X-10 Y150, used for two prints on 2026-12-05.
FRAME_STAGE = (258.1, 123.1)        # T2's nozzle at X280 Y167.4: level with the brush, over the bed
FRAME_PARK = (319.6, 123.1)         # T2's nozzle at X341.5 Y167.4: the far end of the brush stroke
FRAME_PARK_TOOLS = (2,)
FRAME_PARK_NOZZLE = (BRUSH_X[1], BRUSH_Y)   # where T2's nozzle is at the park, bed coordinates: off the bed
FRAME_PARK_NEAR = 10.0              # mm: a print area that comes this close has the nozzle parked on or beside it
# How the job tells timelapse.py that the head is at the park. After the M400
# at the park the job adds one to global.frameAt, and after the stand it sets
# global.frameLeft to the same number; timelapse.py takes the frame when
# frameAt goes up, and frameLeft tells it whether the head was still held
# there when the Jetson had the picture. The carriage's position is not used:
# on teeth_collars (2026-12-06) the Duet gave the park's coordinates in
# move.axes[].machinePosition on 15 of 138 layers while the head was still at
# the print, and those frames show the head over the part (RepRapFirmware 3.5
# refreshes that field at most every 200 ms during a move). The first park of
# a file makes the two globals if the Duet has none (a print started without
# Edwin); agent.py sets both to 0 before a print.
FRAME_AT_GLOBAL = "frameAt"
FRAME_LEFT_GLOBAL = "frameLeft"
# The head waits at the park for the picture (owner, 2026-12-06). On the
# second teeth_collars print the stand was a fixed 800 ms, and 4 of 139
# pictures came 3.4 to 5.7 s after the head arrived, behind a request to the
# Duet or the Jetson that timed out and was sent again: the head had left,
# and two of the four show it over the part. So the job now stands until
# timelapse.py says it has the picture, by setting global.frameShot to the
# park's number (frame_wait_code): a loop of short dwells, FRAME_WAIT_STEP_MS
# each, that ends when frameShot has caught up with frameAt or after
# global.frameWait milliseconds of dwells (FRAME_WAIT_MS; the firmware's own
# time for each turn of the loop comes on top). A park that got no answer
# adds one to global.frameMiss and an answered one sets it to 0; after
# FRAME_MISS_MAX parks in a row with no answer (timelapse.py has stopped, or
# was never started) the head no longer waits and stands for
# global.frameDwell, as it did before, and waits again as soon as one park
# is answered within that stand.
FRAME_SHOT_GLOBAL = "frameShot"
FRAME_MISS_GLOBAL = "frameMiss"
FRAME_WAIT_GLOBAL = "frameWait"
FRAME_WAIT_MS = 10000               # the longest wait for the picture: two lost requests and a slow Jetson fit in it
FRAME_WAIT_STEP_MS = 50
FRAME_MISS_MAX = 3
# How long the head stands at the park when it does not wait, in milliseconds
# (a park whose answers have stopped, and the slow prime at the brush park).
# Until 2026-12-06 this was the stand at every park. The job reads it at
# every park from the Duet's global.frameDwell when there is one, so it can be
# changed while a print runs (agent.py HOST frame-dwell MS); the number written
# into the file is what a print started without Edwin gets. Where the park
# primes, the prime lasts that long (frame_prime_code) and the head stands
# still for it, then waits for the picture like any other park. Why 800, when
# it was the stand at every park: the stand starts when the head arrives; the
# poll that sees the signal starts up to 0.19 s later (0.1 s between polls
# and two requests), the Jetson has the picture 0.23 to 0.49 s after that
# (138 frames of teeth_collars, median 0.33; 0.37 to 0.56 on brush_tube the
# day before), and the globals are read back in some 0.05 s: 0.45 s as a
# rule, 0.8 at the worst seen. With a stand of 800 ms nearly every frame's
# record can say the head was still held at the park (on brush_tube, with
# the same polling, 700 ms failed that test once in 45 and 800 did not).
# The owner found 200 ms enough for the pictures; at 200 ms the head has
# left before the Jetson answers and no record could vouch for its frame.
FRAME_DWELL_MS = 800
FRAME_DWELL_GLOBAL = "frameDwell"
FRAME_PRIME_MIN_MS = 30             # the prime is never asked to be faster than this (0.6 mm in 30 ms is 20 mm/s)
FRAME_FEED = 10000                  # mm/min: between the print and the staging point
FRAME_BRUSH_FEED = 5000             # mm/min: through the brush, as macros/wipe.g
FRAME_RETRACT = (0.6, 1200)    # mm, mm/min: only where the slicer has not retracted itself
# What one park adds to a print: the stand, and the trip out and back. By the
# distances (about 150 mm each way at F10000 and 61.5 mm each way at F5000)
# some 3.5 s; not yet measured on a print.
FRAME_PARK_S = FRAME_DWELL_MS / 1000 + 3.5

# The priming wall (owner, 2026-12-05; printed and adopted 2026-12-06: every
# slice gets one unless agent.py --no-prime-wall, or there is no room). A
# narrow wall beside the part, as tall as the part, that takes the first
# plastic after every park, so that the prime, and whatever the nozzle oozed
# on the trip, never lands on the part. It is a proper object in the slicer's
# job (prime_wall_scad puts it in the model that is sliced): it gets a first
# layer, the profile's brim and the slicer's own retracts and travels, like
# any second part on the plate. It lies on the line from the part towards the
# park, lengthways, so the nozzle arrives along it, the way it is stiff, and
# it stands on a foot wider than itself. It is printed first in every layer:
# PrusaSlicer mostly does that itself and wall_first moves the wall's G-code
# to the start of the layers where it does not (teeth_collars, 2026-12-06: 15
# of 138 layers had the first plastic after the park on the part). The layer
# before ends with a retract, so the park is a retracted trip and a plain
# dwell, and the slicer's own prime lands on the wall. prime_wall_first is
# the test, and check refuses a file with a layer that starts off the wall.
#
# A job with the wall parks at the back left (FRAME_BACK_PARK, the park of
# the first two prints on 2026-12-05), with the wall on that side of the part:
# nothing is primed at the park, so the brush has nothing to wipe, and the
# trip is shorter. The nozzle stands over the bed's back-left corner there.
#
# The wall the park printed itself, a line out and a line back at every layer
# change (the first --prime-wall, tried on wall_tube the same night): the part
# came out better, but the wall did not stick and was pulled off the plate.
FRAME_BACK_PARK = (-10.0, 150.0)            # machine; T2's nozzle at X11.9 Y194.3
FRAME_BACK_PARK_NOZZLE = (11.9, 194.3)
# What one park at the back left adds: the stand, and some 2.3 s for the trip (by the
# two prints of 2026-12-05: the brush park's 4.1 s with a 0.5 s stand was 1.8 s more).
FRAME_BACK_PARK_S = FRAME_DWELL_MS / 1000 + 2.3
PRIME_WALL_MARK = "; edwin_prime_wall ="    # in a sliced file: the wall's ends and width, bed coordinates
PRIME_WALL_GAP = 16.0            # mm from the part to the wall's inner end: two 5 mm brims, the foot, 3 to spare
PRIME_WALL_LEN = 15.0            # mm
PRIME_WALL_WIDTH = 1.67          # mm: four 0.45 mm lines, two loops (0.45 + 3 x 0.407)
PRIME_WALL_TALL = (30.0, 2.49)   # a part taller than this (mm) gets a wall this wide: six lines
PRIME_WALL_FOOT = (3.0, 0.75)    # the foot: this much wider all round, this thick (three layers)


def prime_wall(lo, hi, toward=FRAME_BACK_PARK_NOZZLE):
    """Where the priming wall goes for a part covering lo..hi on the bed: (outer end, inner end), or None.

    It lies on the line from the middle of the part to ``toward`` (where the
    nozzle leaves for), its inner end PRIME_WALL_GAP clear of the part's
    rectangle. None when there is no room for it on the bed.
    """
    cx, cy = (lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2
    dx, dy = toward[0] - cx, toward[1] - cy
    d = math.hypot(dx, dy)
    if d < 1.0:
        return None
    ux, uy = dx / d, dy / d

    def clear(t):    # how far the point at t along the line is from the part's rectangle
        px, py = cx + ux * t, cy + uy * t
        return math.hypot(max(lo[0] - px, 0.0, px - hi[0]), max(lo[1] - py, 0.0, py - hi[1]))

    a, b = 0.0, d
    if clear(b) < PRIME_WALL_GAP:
        return None
    for _ in range(50):    # the nearest point on the line that is PRIME_WALL_GAP clear of the part
        mid = (a + b) / 2
        a, b = (mid, b) if clear(mid) < PRIME_WALL_GAP else (a, mid)
    t_in = b
    t_out = t_in + PRIME_WALL_LEN
    if t_out > d:
        return None
    ends = (cx + ux * t_out, cy + uy * t_out), (cx + ux * t_in, cy + uy * t_in)
    m = PRIME_WALL_FOOT[0] + PRIME_WALL_TALL[1] / 2 + 6.0    # the foot and a brim, on the bed
    if not all(BED_X[0] + m <= x <= BED_X[1] - m and BED_Y[0] + m <= y <= BED_Y[1] - m for x, y in ends):
        return None
    return ends


def prime_wall_width(height):
    return PRIME_WALL_TALL[1] if height > PRIME_WALL_TALL[0] else PRIME_WALL_WIDTH


def prime_wall_scad(stl, shift, wall, height):
    """OpenSCAD for the part (``stl``, moved by ``shift``) with the priming wall beside it, in bed coordinates."""
    (ox, oy), (ix, iy) = wall
    length = math.hypot(ox - ix, oy - iy)
    angle = math.degrees(math.atan2(oy - iy, ox - ix))
    width = prime_wall_width(height)
    fw, fh = PRIME_WALL_FOOT
    fh = min(fh, height)
    return (f"// {os.path.basename(stl)} with Edwin's priming wall beside it (toolchanger.prime_wall_scad)\n"
            f"translate([{shift[0]:.4f}, {shift[1]:.4f}, {shift[2]:.4f}]) "
            f"import(\"{os.path.abspath(stl).replace(os.sep, '/')}\");\n"
            f"translate([{(ox + ix) / 2:.4f}, {(oy + iy) / 2:.4f}, 0]) rotate([0, 0, {angle:.4f}]) union() {{\n"
            f"    translate([{-length / 2:.4f}, {-width / 2:.4f}, 0]) cube([{length:.4f}, {width:.4f}, {height:.4f}]);\n"
            f"    translate([{-length / 2 - fw:.4f}, {-width / 2 - fw:.4f}, 0]) "
            f"cube([{length + 2 * fw:.4f}, {width + 2 * fw:.4f}, {fh:.4f}]);\n"
            f"}}\n")


def prime_wall_mark(wall, height):
    """The comment that records the wall in a sliced file."""
    (ox, oy), (ix, iy) = wall
    return f"{PRIME_WALL_MARK} {ox:.3f},{oy:.3f},{ix:.3f},{iy:.3f},{prime_wall_width(height):g}"


def prime_wall_of(text):
    """The priming wall a sliced file says it has: ((outer end, inner end), width), or None."""
    i = text.rfind(PRIME_WALL_MARK)
    if i < 0:
        return None
    try:
        ox, oy, ix, iy, width = (float(v) for v in text[i + len(PRIME_WALL_MARK):].split("\n", 1)[0].split(","))
    except ValueError:
        return None
    return ((ox, oy), (ix, iy)), width


def _on_wall(found):
    """A test for "this point is on the priming wall" (its foot included), for the wall prime_wall_of found."""
    ((ox, oy), (ix, iy)), width = found
    length = math.hypot(ox - ix, oy - iy)
    ux, uy = (ox - ix) / length, (oy - iy) / length    # along the wall, from its inner end
    margin = PRIME_WALL_FOOT[0] + 0.5                   # the foot is a rectangle this much bigger all round
    #                                                     (the part is PRIME_WALL_GAP away, four times as far)

    def on_wall(px, py):
        if px is None or py is None:
            return False
        along = (px - ix) * ux + (py - iy) * uy
        across = (py - iy) * ux - (px - ix) * uy
        return -margin <= along <= length + margin and abs(across) <= width / 2 + margin

    return on_wall


def prime_wall_first(text):
    """(layers whose first plastic is not on the priming wall, layers looked at), or None for a file without one.

    The first plastic of a layer is the first move after its ``;LAYER_CHANGE``
    that pushes filament out: an extruding move, or a prime made standing
    still (the slicer's after a travel, or the park's own). It must be on the
    wall. The first layer is left out: it starts with the skirt, which is the
    prime there.
    """
    found = prime_wall_of(text)
    if not found:
        return None
    on_wall = _on_wall(found)
    bad, layer, waiting = [], 0, False
    x = y = e = None
    abs_e = True
    for line in text.splitlines():
        if line.startswith(";LAYER_CHANGE"):
            layer, waiting = layer + 1, True
            continue
        code = line.split(";", 1)[0].strip()
        if not code:
            continue
        cmd = code.split()[0]
        if cmd in ("M82", "M83"):
            abs_e = cmd == "M82"
            continue
        if cmd not in ("G0", "G1", "G00", "G01", "G92"):
            continue
        w = _words(code[len(cmd):])
        if cmd == "G92":
            e = w.get("E", e)
            continue
        x0, y0 = x, y
        x, y = w.get("X", x), w.get("Y", y)
        if "E" not in w:
            continue
        de = w["E"] if not abs_e else (w["E"] - e if e is not None else 0.0)
        if abs_e:
            e = w["E"]
        if waiting and de > 0:
            waiting = False
            if layer > 1 and not (on_wall(x0, y0) and on_wall(x, y)):
                bad.append(layer)
    return bad, max(layer - 1, 0)


def _filament(text):
    """(mm of filament laid down by extruding moves, how many of them) and the faults a re-ordered file must not have."""
    total, moves, faults = 0.0, 0, []
    e = None
    abs_e, retracted, biggest = True, False, 0.0
    for n, line in enumerate(text.splitlines(), 1):
        code = line.split(";", 1)[0].strip()
        if not code:
            continue
        cmd = code.split()[0]
        if cmd in ("M82", "M83"):
            abs_e = cmd == "M82"
        if cmd not in ("G0", "G1", "G00", "G01", "G92"):
            continue
        w = _words(code[len(cmd):])
        if cmd == "G92":
            e = w.get("E", e)
            continue
        if "E" not in w:
            continue
        de = w["E"] if not abs_e else (w["E"] - e if e is not None else 0.0)
        if abs_e:
            e = w["E"]
        if "X" in w or "Y" in w:
            if de > 0:
                total, moves = total + de, moves + 1
                if retracted:
                    faults.append(f"line {n}: extrudes while retracted")
        elif de < 0:
            retracted, biggest = True, max(biggest, -de)
        elif de > 0:
            retracted, biggest = False, max(biggest, de)
    return total, moves, faults, biggest


def _filament_by_height(text):
    """{Z: mm of filament laid down by extruding moves at that height, to a micron}."""
    per = {}
    e = z = None
    abs_e = abs_xy = True
    for line in text.splitlines():
        code = line.split(";", 1)[0].strip()
        if not code:
            continue
        cmd = code.split()[0]
        if cmd in ("M82", "M83"):
            abs_e = cmd == "M82"
        elif cmd in ("G90", "G91"):
            abs_xy = cmd == "G90"
        if cmd not in ("G0", "G1", "G00", "G01", "G92"):
            continue
        w = _words(code[len(cmd):])
        if cmd == "G92":
            e = w.get("E", e)
            continue
        if abs_xy:
            z = w.get("Z", z)
        if "E" not in w:
            continue
        de = w["E"] if not abs_e else (w["E"] - e if e is not None else 0.0)
        if abs_e:
            e = w["E"]
        if de > 0 and ("X" in w or "Y" in w):
            per[z] = per.get(z, 0.0) + de
    return {z: round(v, 3) for z, v in per.items()}


HEIGHT_TOL_MM = 0.0015    # one step of _filament_by_height's rounding, and a little


def _same_filament_by_height(a, b, tol=HEIGHT_TOL_MM):
    """Whether two _filament_by_height tables say the same: the same heights, and at each the same filament
    to within one step of the table's rounding.

    Not ``a == b``. The slicer's E words have five decimals, so about one layer in a hundred has a total
    that ends exactly on a half micron (x.xxx50); adding its moves up in another order, which is what
    re-ordering a layer's blocks does, then rounds it the other way, and the tables differ by 0.001 mm
    where no filament has moved. recorder_v3p (2026-12-12, 378 of 871 layers re-ordered) was refused for
    24.365 against 24.364 mm at Z 65.35 with every other height and the total the same. Filament that
    really changed height shows as a missing height or as a move's worth of filament, far more than this.
    """
    return a.keys() == b.keys() and all(abs(a[z] - b[z]) <= tol for z in a)


def wall_first(text):
    """Return the G-code with the priming wall printed first in every layer after the first.

    The owner's rule: after every park for a timelapse frame the first plastic
    lands on the priming wall, never on the part. PrusaSlicer usually prints
    the wall first, but not always: on teeth_collars (2026-12-06) it printed
    the part first and the wall last on 15 of 138 layers (why at those
    heights is not known), and on one of them, which started within
    retract_before_travel of where the last had ended, it carried straight on
    at the part without a retract. This puts that right in the file as sliced,
    before the parks are added (frame_parks). A file without a wall, or with
    parks in it already, comes back unchanged.

    A layer's G-code, from the Z move after ``;LAYER_CHANGE`` to the next
    ``;LAYER_CHANGE``, is cut at the slicer's retracts into blocks. The slicer
    writes absolute E and ``G92 E0`` after every retract, so a block that
    starts with a travel and a prime and ends with a retract does not depend on
    what came before it and can be moved: the wall's blocks go to the front,
    the rest keep their order. Three things are made good:

    - a layer the slicer started without a retract gets one, before its Z
      move, and the block that carried on from the layer below is given what
      it took for granted: a travel to where the head was, a prime, the
      slicer's count of filament (``G92 E``) and the feed rate;
    - a block that was last in its layer and is moved keeps its retract: the
      one the slicer wrote after the next ``;LAYER_CHANGE`` is moved with it,
      or one is written where the slicer went on to the next layer without;
    - a travel that leads a block gets the feed rate it ran at.

    Z-hop (owner, 2026-12-06: the rule applies at the layer changes, where
    the parks are, not at the hops inside a layer). The slicer lifts for a
    travel and comes down again in absolute Z, so a block is still on its
    own and is moved with its lift; the travel back to where the layer below
    ended is lifted the same way.

    ValueError when a layer that needs it cannot be put right: relative E or
    relative moves, a retract without ``G92 E0``, plastic laid down off the
    layer's height or while Z moves, a block that prints on the wall and the
    part without a retract between. The result is checked: the same filament
    in the same number of moves, the same filament at every height, nothing
    extruded while retracted, and no layer left that starts off the wall.
    """
    found = prime_wall_of(text)
    if not found or frame_park_count(text):
        return text
    on_wall = _on_wall(found)
    lines = text.splitlines()
    n = len(lines)
    codes = [ln.split(";", 1)[0].strip() for ln in lines]
    state, kind, words = [], [], []    # before each line: (x, y, e, retracted, feed, z); what the line is; its words
    x = y = e = feed = zc = None
    retracted, abs_xy, abs_e, relative_seen = False, True, True, False
    r_len = r_feed = None
    for code in codes:
        state.append((x, y, e, retracted, feed, zc))
        k, w = "", {}
        if code:
            cmd = code.split()[0]
            w = _words(code[len(cmd):])
            if cmd == "G90":
                abs_xy = True
            elif cmd == "G91":
                abs_xy, k = False, "rel"
            elif cmd == "M82":
                abs_e = True
            elif cmd == "M83":
                abs_e, relative_seen, k = False, True, "rel"
            elif cmd == "G92" and "E" in w:
                e, k = w["E"], "g92"
            elif cmd in ("G0", "G1", "G00", "G01"):
                k = "move"
                feed = w.get("F", feed)
                moves = "X" in w or "Y" in w
                if abs_xy:
                    x, y, zc = w.get("X", x), w.get("Y", y), w.get("Z", zc)
                if "Z" in w:
                    k = "z"
                if "E" in w:
                    de = w["E"] if not abs_e else (w["E"] - e if e is not None else 0.0)
                    if abs_e:
                        e = w["E"]
                    if moves:
                        k = "extrude" if de > 0 else k
                    elif "Z" not in w and de < 0:
                        k, retracted = "retract", True
                        if r_len is None:
                            r_len, r_feed = -de, feed
                    elif "Z" not in w and de > 0:
                        k, retracted = "prime", False
                elif moves and k != "z":
                    k = "travel"
        kind.append(k)
        words.append(w)
    state.append((x, y, e, retracted, feed, zc))

    lc = [i for i, ln in enumerate(lines) if ln.startswith(";LAYER_CHANGE")]
    extruding = [i for i in range(n) if kind[i] == "extrude"]
    if len(lc) < 2 or not extruding:
        return text
    zs = [next((i for i in range(a, b) if kind[i] == "z"), None) for a, b in zip(lc, lc[1:] + [n])]
    end = extruding[-1] + 1    # the last layer runs on through its closing retract, to the end G-code
    while end < n and (not codes[end] or kind[end] in ("retract", "g92", "travel")
                       or codes[end].split()[0] in ("M106", "M107")):
        end += 1

    def after(j):
        return state[j + 1][0], state[j + 1][1]

    def fmt(v):
        return f"{v:.5f}"

    out = lines[:lc[1]]
    drop = set()        # lines moved elsewhere: the retract the slicer wrote after a ;LAYER_CHANGE
    forced = False      # the layer below now ends retracted where the slicer left it unretracted
    changed = []
    for k in range(1, len(lc)):
        z = zs[k]
        b1 = lc[k + 1] if k + 1 < len(lc) else end
        if z is None or z + 1 > b1:
            if forced:
                raise ValueError(f"layer {k + 1}: no Z move after its ;LAYER_CHANGE")
            out.extend(lines[j] for j in range(lc[k], b1) if j not in drop)
            continue
        b0 = z + 1
        sx, sy, se, start_retracted, sfeed, lz = state[b0]    # lz: the layer's height, where the Z move left it
        units, cur = [], []
        j = b0
        while j < b1:
            cur.append(j)
            if kind[j] == "retract":
                if j + 1 < b1 and kind[j + 1] == "g92":
                    cur.append(j + 1)
                    j += 1
                units.append(cur)
                cur = []
            j += 1
        final = cur if any(kind[j] == "extrude" for j in cur) else None    # the block with no retract of its own
        post = [] if final else cur
        while final and not kind[final[-1]]:    # what the slicer set for the next layer (the fan) stays at the end
            post.insert(0, final.pop())
        seq = units + ([final] if final else [])

        def unit_kind(u):
            on = [on_wall(state[j][0], state[j][1]) and on_wall(*after(j)) for j in u if kind[j] == "extrude"]
            return "none" if not on else "wall" if all(on) else "part" if not any(on) else "mixed"

        kinds = [unit_kind(u) for u in seq]
        first = next((kd for kd in kinds if kd != "none"), None)
        need = first is not None and (first != "wall" or (not start_retracted and (forced or not on_wall(sx, sy))))
        if not need:
            if forced and first is not None:
                raise ValueError(f"layer {k + 1}: left retracted by the layer below, and not put right")
            out.extend(lines[j] for j in range(lc[k], b1) if j not in drop)
            forced = False
            continue

        where = f"layer {k + 1} (Z{words[z].get('Z', 0):g})"
        if relative_seen:
            raise ValueError(f"{where} does not start on the priming wall, and the file uses relative E (M83)")
        if "mixed" in kinds:
            raise ValueError(f"{where}: the slicer prints on the wall and the part without a retract between")
        if any(kind[j] == "rel" for j in range(b0, b1)):
            raise ValueError(f"{where} does not start on the priming wall, and switches to relative moves inside it")
        if lz is None or any(kind[j] == "extrude" and ("Z" in words[j] or state[j][5] is None
                                                       or abs(state[j][5] - lz) > 1e-6) for j in range(b0, b1)):
            raise ValueError(f"{where} does not start on the priming wall, and prints at more than one height "
                             "(a Z move while extruding, or plastic laid down off the layer's height)")
        # Z-hop: the slicer lifts for a travel and comes down again, in absolute Z, so a block still stands on
        # its own; a travel of Edwin's own is lifted the same way
        hop = max((words[j]["Z"] for j in range(b0, b1) if kind[j] == "z" and abs_xy), default=lz)
        lifted = hop > lz + 1e-6
        if r_len is None or any(kind[u[-1]] != "g92" for u in units):
            raise ValueError(f"{where}: a retract without G92 E0 after it: the blocks cannot be moved")

        pre = []
        while seq and seq[0] and kind[seq[0][0]] not in ("move", "travel", "extrude", "retract", "prime", "z"):
            pre.append(seq[0].pop(0))
        body = {}
        for idx, u in enumerate(seq):
            got = [lines[j] for j in u]
            if idx == 0 and not start_retracted:
                if kinds[0] == "none":    # it only retracted and left: the layer starts retracted now
                    got = [lines[j] for j in u if kind[j] not in ("retract", "g92")]
                else:
                    if sx is None or sy is None or se is None:
                        raise ValueError(f"{where}: no known place to carry on from")
                    f0 = f"{sfeed:g}" if sfeed else f"{FRAME_FEED}"
                    back = [f"G1 X{sx:g} Y{sy:g} F{f0} ; edwin: back to where the layer below ended"]
                    if lifted:
                        back = ([f"G1 Z{hop:g} F{f0} ; edwin: lift for the travel, as the slicer does"] + back
                                + [f"G1 Z{lz:g} F{f0} ; edwin: down to the layer"])
                    got = back + [
                           f"G1 E{fmt(r_len)} F{r_feed:g} ; edwin: prime there",
                           f"G92 E{fmt(se)} ; edwin: the slicer's count of filament as it was",
                           f"G1 F{f0} ; edwin: the feed rate as it was"] + got
            else:
                lead = next((p for p, j in enumerate(u) if kind[j] in ("travel", "extrude", "move", "z")), None)
                if lead is not None and kind[u[lead]] in ("travel", "z") and "F" not in words[u[lead]] \
                        and state[u[lead]][4]:
                    head, _, comment = got[lead].partition(";")
                    got[lead] = f"{head.rstrip()} F{state[u[lead]][4]:g}" + (f" ;{comment}" if comment else "")
            body[idx] = got
        order = ([i for i, kd in enumerate(kinds) if kd == "wall"]
                 + [i for i, kd in enumerate(kinds) if kd != "wall"])
        was_forced, forced = forced, False
        if final is not None and order[-1] != len(seq) - 1:    # the block without a retract is no longer last
            head_next = range(lc[k + 1], zs[k + 1]) if k + 1 < len(lc) and zs[k + 1] is not None else range(0)
            rj = next((j for j in head_next if kind[j] == "retract"), None)
            if rj is not None:
                if kind[rj + 1] != "g92":
                    raise ValueError(f"{where}: a retract without G92 E0 after it: the blocks cannot be moved")
                body[len(seq) - 1] += [lines[rj], lines[rj + 1]]
                drop.update((rj, rj + 1))
            else:
                body[len(seq) - 1] += [f"G1 E{fmt(state[b1][2] - r_len)} F{r_feed:g} ; edwin: retract, the wall's "
                                       "block was moved to the start of the layer",
                                       "G92 E0"]
                forced = k + 1 < len(lc)
        for j in range(lc[k], z):
            if j not in drop:
                out.append(lines[j])
        if not start_retracted and not was_forced:
            out.append(f"G1 E{fmt(se - r_len)} F{r_feed:g} ; edwin: retract, the layer starts on the priming wall")
            out.append("G92 E0")
        out.append(lines[z])
        out.extend(lines[j] for j in pre)
        for idx in order:
            out.extend(body[idx])
        out.extend(lines[j] for j in post)
        changed.append(k + 1)
    out.extend(lines[end:] if len(lc) else [])
    new = "\n".join(out) + "\n"
    if not changed:
        return text
    before, after_ = _filament(text), _filament(new)
    if abs(before[0] - after_[0]) > 1e-3 or before[1] != after_[1]:
        raise ValueError(f"re-ordering changed the filament laid down ({before[0]:.3f} mm in {before[1]} moves "
                         f"to {after_[0]:.3f} mm in {after_[1]})")
    if after_[2]:
        raise ValueError("re-ordering left the file wrong: " + "; ".join(after_[2][:3]))
    if after_[3] > max(before[3], r_len) + 1e-6:
        raise ValueError(f"re-ordering left a retract or prime of {after_[3]:.3f} mm, more than the slicer's")
    if not _same_filament_by_height(_filament_by_height(text), _filament_by_height(new)):
        raise ValueError("re-ordering changed the height at which some filament is laid down")
    left = prime_wall_first(new)[0]
    if left:
        raise ValueError(f"{len(left)} layers still do not start on the priming wall (layers {left[:10]})")
    return new


def _print_area(text):
    """The X and Y the extruding moves cover, as (lo, hi), or None when there are none."""
    lo, hi = [float("inf")] * 2, [float("-inf")] * 2
    x = y = None
    absolute = True
    for line in text.splitlines():
        code = line.split(";", 1)[0].strip()
        if not code:
            continue
        cmd = code.split()[0]
        if cmd == "G90":
            absolute = True
        elif cmd == "G91":
            absolute = False
        elif cmd in ("G0", "G1", "G00", "G01"):
            w = _words(code[len(cmd):])
            if absolute:
                x, y = w.get("X", x), w.get("Y", y)
            if cmd in ("G1", "G01") and "E" in w and ("X" in w or "Y" in w) and x is not None and y is not None:
                lo, hi = [min(lo[0], x), min(lo[1], y)], [max(hi[0], x), max(hi[1], y)]
    return (tuple(lo), tuple(hi)) if hi[0] >= lo[0] else None


def frame_prime_code(e_word, length, dwell_ms=FRAME_DWELL_MS):
    """The prime at the park, slowed to last the stand: ``length`` mm in global.frameDwell ms, else ``dwell_ms``."""
    g = f"global.{FRAME_DWELL_GLOBAL}"
    return (f"G1 {e_word} F{{{length * 60000:g} / max(exists({g}) ? {g} : {dwell_ms:g}, "
            f"{FRAME_PRIME_MIN_MS})}}")


def frame_dwell_code(dwell_ms=FRAME_DWELL_MS):
    """The dwell at the park: global.frameDwell milliseconds when the Duet has it, else ``dwell_ms``."""
    g = f"global.{FRAME_DWELL_GLOBAL}"
    return f"G4 P{{exists({g}) ? {g} : {dwell_ms:g}}}"


def frame_signal_code(first=False, dwell_ms=FRAME_DWELL_MS):
    """The lines that tell timelapse.py the head has arrived at the park; ``first``: make the globals if missing."""
    lines = []
    if first:
        lines.append("; timelapse: the globals the job and timelapse.py signal with, made here if the Duet has none")
        for name, value in ((FRAME_AT_GLOBAL, 0), (FRAME_LEFT_GLOBAL, 0), (FRAME_SHOT_GLOBAL, 0),
                            (FRAME_MISS_GLOBAL, 0), (FRAME_WAIT_GLOBAL, FRAME_WAIT_MS),
                            (FRAME_DWELL_GLOBAL, dwell_ms)):
            lines += [f"if !exists(global.{name})", f"  global {name} = {value:g}"]
    return lines + ["; timelapse: the head is at the park: the frame can be taken",
                    f"set global.{FRAME_AT_GLOBAL} = global.{FRAME_AT_GLOBAL} + 1"]


def frame_wait_code(stood=False):
    """The lines that hold the head at the park until timelapse.py has the picture (see FRAME_SHOT_GLOBAL).

    They follow frame_signal_code. ``stood``: the head has already stood
    for global.frameDwell (the slow prime at the brush park), so a park whose
    answers have stopped adds no dwell of its own.
    """
    at, shot, miss = (f"global.{g}" for g in (FRAME_AT_GLOBAL, FRAME_SHOT_GLOBAL, FRAME_MISS_GLOBAL))
    lines = ["; timelapse: stand until timelapse.py says it has the picture, or the wait runs out",
             f"if {miss} < {FRAME_MISS_MAX}",
             f"  {frame_wait_line()}",
             f"    G4 P{FRAME_WAIT_STEP_MS}"]
    if not stood:
        lines += ["else", f"  G4 P{{global.{FRAME_DWELL_GLOBAL}}} ; no answer at the last {FRAME_MISS_MAX} parks: "
                          "the plain stand"]
    return lines + [f"if {shot} < {at}", f"  set {miss} = {miss} + 1", "else", f"  set {miss} = 0"]


def frame_wait_line():
    """The loop's own line: it is how a park that waits for the picture is told from one that does not."""
    return (f"while global.{FRAME_SHOT_GLOBAL} < global.{FRAME_AT_GLOBAL} "
            f"&& iterations * {FRAME_WAIT_STEP_MS} < global.{FRAME_WAIT_GLOBAL}")


def frame_wait_count(text):
    """How many of the G-code's parks wait for timelapse.py to say it has the picture."""
    return text.count(frame_wait_line())


def frame_left_code():
    """The lines that tell timelapse.py the stand is over and the head is leaving the park."""
    return ["; timelapse: the stand is over, the head leaves the park",
            f"set global.{FRAME_LEFT_GLOBAL} = global.{FRAME_AT_GLOBAL}"]


def frame_signal_count(text):
    """How many of the G-code's parks signal their arrival to timelapse.py."""
    return text.count(f"set global.{FRAME_AT_GLOBAL} = global.{FRAME_AT_GLOBAL} + 1")


def _is_frame_park(cmd, w):
    return cmd == "G53" and w.get("G") == 1 and (w.get("X"), w.get("Y")) in (FRAME_PARK, FRAME_BACK_PARK)


def frame_park_point(text):
    """The machine X and Y of the timelapse park the G-code uses, or None when it has no parks."""
    for line in text.splitlines():
        code = line.split(";", 1)[0].strip()
        if code.startswith("G53"):
            w = _words(code[3:])
            if _is_frame_park("G53", w):
                return w["X"], w["Y"]
    return None


def frame_park_count(text):
    """How many timelapse parks the G-code holds (they survive M28: no comment is needed to find them)."""
    n = 0
    for line in text.splitlines():
        code = line.split(";", 1)[0].strip()
        if code.startswith("G53"):
            n += _is_frame_park("G53", _words(code[3:]))
    return n


# The pick-up check (2026-12-12). The Duet's tpre<n>.g unlocks the coupler,
# drives into the dock, locks and drives out, and nothing tests the result:
# RepRapFirmware then reports the tool as selected whether or not it came
# away. recorder_v3p that day "printed" four layers in twenty minutes with T2
# still in its dock and nothing said so. So after every pick-up the job
# stands where the macro ends (the tool's park in front of its dock), adds
# one to global.toolAsk with the tool's number in global.toolWant, and waits
# until timelapse.py has looked with the corner camera (toolcheck.py,
# SymbolicTM's check of 2026-11-07) and answered: global.toolOk is set to the
# count when the tool is on the head, and then global.toolSeen to the count
# either way. An answer that is not "on the head", or no answer within
# global.toolWait milliseconds, ends the job there: the heaters go off,
# global.toolFault is set, and the file is aborted. Nothing moves: where the
# tool is, is not known (in its dock, half on the head), and the firmware's
# own idea of the tool is left as it is for the same reason. agent.py refuses
# to start another print while global.toolFault is set.
#
# The check is on only while global.toolCheck is above 0: agent.py sets it
# when it starts a print with timelapse.py running, and back to 0 after it.
# A print started from the Duet's own page, with nobody to answer, runs as
# it did before. The first check of a file makes the globals if the Duet
# has none.
TOOL_CHECK_GLOBAL = "toolCheck"     # above 0: the job waits for the answer (set by agent.py around a print)
TOOL_ASK_GLOBAL = "toolAsk"         # the job: one more pick-up to look at
TOOL_WANT_GLOBAL = "toolWant"       # the job: which tool should be on the head
TOOL_SEEN_GLOBAL = "toolSeen"       # timelapse.py: this pick-up has been looked at
TOOL_OK_GLOBAL = "toolOk"           # timelapse.py: ...and the tool is on the head
TOOL_WAIT_GLOBAL = "toolWait"       # ms the job waits for the answer
TOOL_FAULT_GLOBAL = "toolFault"     # the job: a pick-up was not confirmed; cleared by hand (agent.py HOST tool-ok)
TOOL_WAIT_MS = 180000               # a camera server that restarts (31 s) and a view that is sent twice fit in it
TOOL_WAIT_STEP_MS = 100
_PICKUP = re.compile(r"T(\d+)$")


def pickup_check_ask_line():
    """The line a check signals with: it is how a pick-up that is checked is told from one that is not."""
    return f"set global.{TOOL_ASK_GLOBAL} = global.{TOOL_ASK_GLOBAL} + 1"


def pickup_check_code(tool, first=False):
    """The lines that follow the pick-up of ``tool``: ask, wait for the answer, stop the job without it.

    ``first``: make the globals if the Duet has none. The heaters are turned
    off with M568 and M140, not G10: check() reads a file line by line and
    would take a G10 here for the print's own temperature.
    """
    g = {n: f"global.{n}" for n in (TOOL_CHECK_GLOBAL, TOOL_ASK_GLOBAL, TOOL_WANT_GLOBAL, TOOL_SEEN_GLOBAL,
                                    TOOL_OK_GLOBAL, TOOL_WAIT_GLOBAL, TOOL_FAULT_GLOBAL)}
    lines = [f"; toolcheck: T{tool} should now be on the head, which stands where tpre{tool}.g ends: "
             "timelapse.py looks with the corner camera",
             "M400"]
    if first:
        lines.append("; toolcheck: the globals the job and timelapse.py signal with, made here if the Duet has none")
        for name, value in ((TOOL_CHECK_GLOBAL, 0), (TOOL_ASK_GLOBAL, 0), (TOOL_WANT_GLOBAL, -1),
                            (TOOL_SEEN_GLOBAL, 0), (TOOL_OK_GLOBAL, 0), (TOOL_WAIT_GLOBAL, TOOL_WAIT_MS),
                            (TOOL_FAULT_GLOBAL, 0)):
            lines += [f"if !exists(global.{name})", f"  global {name} = {value:g}"]
    return lines + [
        f"if {g[TOOL_CHECK_GLOBAL]} > 0",
        f"  set {g[TOOL_WANT_GLOBAL]} = {tool}",
        f"  {pickup_check_ask_line()}",
        f"  while {g[TOOL_SEEN_GLOBAL]} < {g[TOOL_ASK_GLOBAL]} && iterations * {TOOL_WAIT_STEP_MS} < {g[TOOL_WAIT_GLOBAL]}",
        f"    G4 P{TOOL_WAIT_STEP_MS}",
        f"  if {g[TOOL_OK_GLOBAL]} < {g[TOOL_ASK_GLOBAL]}",
        f"    M568 P{tool} S0 R0 A0",
        "    M140 S0",
        f"    set {g[TOOL_FAULT_GLOBAL]} = 1",
        f'    abort "Edwin: T{tool} was not seen on the head after its pick-up. Job stopped, heaters off, nothing '
        f'moved. Look at the machine before anything else is sent"',
    ]


def pickup_count(text):
    """How many pick-ups the G-code holds: its ``T<n>`` lines, n 0 or more."""
    return sum(bool(_PICKUP.match(ln.split(";", 1)[0].strip())) for ln in text.splitlines())


def pickup_check_count(text):
    """How many of the G-code's pick-ups are followed by the check (it survives M28: no comment is needed)."""
    return sum(ln.split(";", 1)[0].strip() == pickup_check_ask_line() for ln in text.splitlines())


def pickup_checks(text):
    """Return the G-code with the check after every pick-up; a file that has any comes back unchanged."""
    if pickup_check_count(text):
        return text
    out, first = [], True
    for line in text.splitlines():
        out.append(line)
        m = _PICKUP.match(line.split(";", 1)[0].strip())
        if m:
            out += pickup_check_code(int(m.group(1)), first)
            first = False
    return "\n".join(out) + "\n" if not first else text


def frame_parks(text, dwell_ms=FRAME_DWELL_MS, brush=None):
    """Return the G-code with the head parked out of the picture for the timelapse at every layer change.

    The park goes after the Z move that follows PrusaSlicer's ``;LAYER_CHANGE``
    (so it needs the file as sliced, comments and all): by then the nozzle is
    at the new layer's height, one layer above the part, and it stays at that
    height: no Z move is added. The feed rate is put back. G-code that already
    has parks, or has no ``;LAYER_CHANGE``, comes back unchanged.

    A file without a priming wall parks beyond the brush. In machine
    coordinates (G53) the carriage goes to FRAME_STAGE, out along X through
    the brush to FRAME_PARK, stands for the frame, and comes back through the
    brush to FRAME_STAGE. From there the slicer's own travel takes it to the
    start of the layer (with Z-hop the slicer lifts first, and the lift is
    looked past: the head goes from the park to the start of the layer, not
    back over the part) or, when what follows is not a travel in X and Y, it
    goes back to where it was. Where the slicer did not retract, the park
    retracts before it leaves the print and primes at the park, slowly
    (frame_prime_code); nothing is primed at the print. Where the slicer did
    retract, it primes at the print itself. A FRAME_RETRACT length of 0 gives
    no retract and no prime. At every park the head then stands until
    timelapse.py says it has the picture (frame_wait_code).

    A file with a priming wall (prime_wall_of) parks at the back left,
    FRAME_BACK_PARK: straight there, the stand, and the slicer's travel to the
    wall, where the slicer primes. The slicer has retracted at such a layer
    change; at one where it has not, the park retracts, comes back to where it
    was and primes there.

    ``brush``: None parks by the rule above; False parks at the back left
    whatever the file says (a job in two tools, whose priming towers are not
    the one-tool wall: multitool.finish).
    """
    if frame_park_count(text):
        return text
    lines = text.splitlines()
    codes = [ln.split(";", 1)[0].strip() for ln in lines]
    out = []
    x = y = e = feed = None
    abs_xy = abs_e = True
    retracted = False
    pending = False    # a ;LAYER_CHANGE whose Z move has not come yet
    brush = prime_wall_of(text) is None if brush is None else bool(brush)
    n_park = 0
    for i, (line, code) in enumerate(zip(lines, codes)):
        out.append(line)
        if line.startswith(";LAYER_CHANGE"):
            pending = True
        if not code:
            continue
        cmd = code.split()[0]
        w = _words(code[len(cmd):])
        if cmd == "G90":
            abs_xy = True
        elif cmd == "G91":
            abs_xy = False
        elif cmd == "M82":
            abs_e = True
        elif cmd == "M83":
            abs_e = False
        elif cmd == "G92" and "E" in w:
            e = w["E"]
        if cmd not in ("G0", "G1", "G00", "G01"):
            continue
        feed = w.get("F", feed)
        if abs_xy:
            x, y = w.get("X", x), w.get("Y", y)
        if "E" in w:
            de = w["E"] if not abs_e else (w["E"] - e if e is not None else 0.0)
            if abs_e:
                e = w["E"]
            retracted = de < 0 and "X" not in w and "Y" not in w
        if not (pending and abs_xy and "Z" in w):
            continue
        pending = False
        nxt, nw = "", {}
        for c in codes[i + 1:]:    # the next command, looking past the lift of a Z-hop (a move in Z alone)
            if not c:
                continue
            cw = _words(c[len(c.split()[0]):])
            if c.split()[0] in ("G0", "G1") and "Z" in cw and not {"X", "Y", "E"} & set(cw):
                continue
            nxt, nw = c, cw
            break
        travel_next = nxt.split()[:1] in (["G0"], ["G1"]) and "X" in nw and "Y" in nw and "E" not in nw
        length, speed = FRAME_RETRACT    # a length of 0: no retract and no prime, out and back
        own_retract = length > 0 and not retracted and (e is not None or not abs_e)
        # the brush park primes at the park, so only this calls the head back; the
        # back-left park primes where the head was, so it goes back for that
        go_back = not travel_next or (own_retract and not brush)
        if go_back and (x is None or y is None):
            continue    # nowhere known to return to: no park at this layer
        e_back = f"E{e:.5f}" if abs_e else f"E{length:.5f}"
        if own_retract:
            out.append(f"G1 {f'E{e - length:.5f}' if abs_e else f'E{-length:.5f}'} F{speed} "
                       "; timelapse: retract before the trip")
        if brush:
            stage = f"G53 G1 X{FRAME_STAGE[0]:g} Y{FRAME_STAGE[1]:g}"
            out.append(f"{stage} F{FRAME_FEED} ; timelapse: to the staging point, level with the brush")
            out.append(f"G53 G1 X{FRAME_PARK[0]:g} Y{FRAME_PARK[1]:g} F{FRAME_BRUSH_FEED} "
                       "; timelapse: out through the brush to the park, out of the picture")
        else:
            out.append(f"G53 G1 X{FRAME_BACK_PARK[0]:g} Y{FRAME_BACK_PARK[1]:g} F{FRAME_FEED} "
                       "; timelapse: park at the back left, out of the picture")
        out.append("M400 ; timelapse: wait until it is there")
        out.extend(frame_signal_code(first=n_park == 0, dwell_ms=dwell_ms))
        n_park += 1
        if own_retract and brush:
            out.append(f"{frame_prime_code(e_back, length, dwell_ms)} "
                       "; timelapse: prime slowly, standing for the frame")
            out.append("M400 ; timelapse: wait until it has primed")
        out.extend(frame_wait_code(stood=own_retract and brush))
        out.extend(frame_left_code())
        if brush:
            out.append(f"{stage} F{FRAME_BRUSH_FEED} ; timelapse: back through the brush")
        if go_back:
            out.append(f"G1 X{x:g} Y{y:g} F{FRAME_FEED} ; timelapse: back to where it was")
        if own_retract and not brush:
            out.append(f"G1 {e_back} F{speed} ; timelapse: prime where it left off")
        if feed is not None:
            out.append(f"G1 F{feed:g} ; timelapse: the feed rate as it was")
    return "\n".join(out) + "\n"


def prepare(text, tool):
    """Return the G-code rewritten to print with tool ``tool``."""
    out = []
    started = False
    temp = None
    for line in text.splitlines():
        code = line.split(";", 1)[0].strip()
        if not started and code:
            out.append("T-1 ; drop off the tool on the carriage (camera) before anything moves")
            started = True
        m = _HEAT_P0.match(code)
        if m:
            temp = m.group(1)
            out.append(f"G10 P{tool} S{temp} R{temp} ; heat print tool T{tool}")
        elif code == "M116":
            out.append(f"M116 P{tool} ; wait for T{tool}")
            out.extend(brush_wipe())
            out.append(MESH_LOAD)
        elif code == "G29 S1":
            out.append(f"; {line} -- removed: the mesh is loaded after the tool change")
        elif code == "M104 S0":
            out.append("G91\nG1 Z5 F600 ; lift clear of the part\nG90")
            out.append(f"G10 P{tool} S0 R0 ; T{tool} heater off before the park")
            out.append("T-1 ; park the print tool")
        elif code == "G28 X0":
            out.append(f"; {line} -- removed: parking replaces it")
        else:
            out.append(line)
    if temp is None:
        raise ValueError("no 'G10 S<temp> P0' found: not the E3D profile's G-code?")
    return "\n".join(out) + "\n"


def _words(code):
    return {k: float(v) for k, v in _WORD.findall(re.sub(r"\{[^}]*\}", "", code))}  # not the letters of an expression


def check(text, tool):
    """Return a list of problems (empty means it passed) and a summary dict."""
    problems = []
    first = None
    current = None          # tool on the carriage, None = unknown
    heated = {}             # tool -> active temperature
    x = y = z = None
    absolute = True
    lo = [float("inf")] * 3
    hi = [float("-inf")] * 3
    extruding_moves = 0
    last_tool_cmd = None
    print_temp = None
    mesh = False            # height map loaded since the last tool change
    mesh_printing = None    # ...and was it, at the first extruding move
    parks = 0               # timelapse parks (frame_parks)
    park_at = None          # ...and where: machine X and Y
    for n, line in enumerate(text.splitlines(), 1):
        code = line.split(";", 1)[0].strip()
        if not code:
            continue
        if first is None:
            first = code
        cmd = code.split()[0]
        w = _words(code[len(cmd):])
        if re.fullmatch(r"T-?\d+", cmd):
            current = int(cmd[1:])
            last_tool_cmd = current
            mesh = False    # tpre/tfree run M561
        elif cmd == "G53":
            if _is_frame_park(cmd, w):
                parks, park_at = parks + 1, (w["X"], w["Y"])
        elif cmd == "G29":
            mesh = w.get("S") == 1
        elif cmd == "M561":
            mesh = False
            if current >= 0 and current != tool:
                problems.append(f"line {n}: selects T{current}, expected only T{tool}")
        elif cmd == "G10" and "P" in w and "S" in w:
            heated[int(w["P"])] = w["S"]
            if int(w["P"]) != tool and w["S"] > 0:
                problems.append(f"line {n}: heats T{int(w['P'])}, which this job never uses")
        elif cmd in ("M104", "M109") and "T" not in w:
            problems.append(f"line {n}: {cmd} without T applies to whichever tool is current")
        elif cmd in ("G2", "G3", "G02", "G03"):
            problems.append(f"line {n}: arc move, not expected from this profile")
        elif cmd == "G90":
            absolute = True
        elif cmd == "G91":
            absolute = False
        elif cmd in ("G0", "G1", "G00", "G01"):
            if absolute:
                x, y, z = w.get("X", x), w.get("Y", y), w.get("Z", z)
            if cmd in ("G1", "G01") and "E" in w and ("X" in w or "Y" in w):
                extruding_moves += 1
                print_temp = heated.get(tool) if print_temp is None else print_temp
                if current != tool:
                    problems.append(f"line {n}: extrudes with T{current} on the carriage")
                    break
                if heated.get(tool, 0) < MIN_EXTRUDE_TEMP:
                    problems.append(f"line {n}: extrudes before T{tool} is set above {MIN_EXTRUDE_TEMP:g}C")
                    break
                if mesh_printing is None:
                    mesh_printing = mesh
                if not mesh:
                    problems.append(f"line {n}: extrudes without the height map loaded after T{tool} (G29 S1)")
                    break
                for i, v in enumerate((x, y, z)):
                    if v is not None:
                        lo[i], hi[i] = min(lo[i], v), max(hi[i], v)
    if first != "T-1":
        problems.append(f"first command is '{first}', expected 'T-1' (drop off the camera)")
    if last_tool_cmd != -1:
        problems.append("job does not end by parking the tool (T-1)")
    if extruding_moves == 0:
        problems.append("no extruding moves")
    else:
        if lo[0] < BED_X[0] or hi[0] > BED_X[1] or lo[1] < BED_Y[0] or hi[1] > BED_Y[1]:
            problems.append(f"print area X {lo[0]:.1f}..{hi[0]:.1f} Y {lo[1]:.1f}..{hi[1]:.1f} leaves the bed")
        if hi[2] > MAX_Z:
            problems.append(f"print height {hi[2]:.1f} exceeds {MAX_Z:g}")
    near = FRAME_PARK_NEAR
    if parks and frame_signal_count(text) < parks:
        problems.append(f"{parks - frame_signal_count(text)} of the {parks} timelapse parks do not tell timelapse.py "
                        "that the head has arrived (sliced before 2026-12-06?): slice the model again")
    waits = frame_wait_count(text)
    if waits and waits != parks:
        problems.append(f"{waits} of the {parks} timelapse parks wait for the picture and the others do not: "
                        "slice the model again")
    checks = pickup_check_count(text)
    if checks and checks != pickup_count(text):
        problems.append(f"{checks} of the {pickup_count(text)} pick-ups are checked and the others are not: "
                        "slice the model again")
    nozzle = FRAME_BACK_PARK_NOZZLE if park_at == FRAME_BACK_PARK else FRAME_PARK_NOZZLE
    over = bool(parks and extruding_moves
                and lo[0] - near <= nozzle[0] <= hi[0] + near
                and lo[1] - near <= nozzle[1] <= hi[1] + near)
    not_first = prime_wall_first(text)
    summary = {
        "tool": tool,
        "mesh": mesh_printing,
        "extruding_moves": extruding_moves,
        "x": (lo[0], hi[0]), "y": (lo[1], hi[1]), "z": (lo[2], hi[2]),
        "tool_temp": print_temp,
        "frame_parks": parks,
        "frame_park_at": park_at,
        "frame_park_waits": frame_wait_count(text),   # the parks that stand until timelapse.py has the picture
        "pickups": pickup_count(text),                # T<n> lines, n 0 or more
        "pickup_checks": pickup_check_count(text),    # ...of which the job waits to be told the tool is on the head
        "frame_park_over_print": over,   # the print area reaches the spot where the nozzle stands at the park
    }
    if not_first is not None:            # a priming wall: the layers that do not start on it, of how many
        summary["prime_wall_not_first"], summary["prime_wall_layers"] = not_first
        if not_first[0]:
            problems.append(f"{len(not_first[0])} of {not_first[1]} layers do not put their first plastic on the "
                            f"priming wall (layers {', '.join(str(k) for k in not_first[0][:12])}"
                            f"{', ...' if len(not_first[0]) > 12 else ''}): slice the model again")
    return problems, summary
