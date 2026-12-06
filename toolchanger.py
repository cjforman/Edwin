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
# How near the park the carriage must be before timelapse.py asks for the frame.
# 10 mm was too soon: on brush_tube (2026-12-05, 74 frames, a 0.5 s stand) the
# head was out of place in 24 frames, by up to 67 pixels, every one of them
# asked for 2 mm or more before it arrived; the 25 asked for within 2 mm are
# all in place. The camera exposes soon after it is asked, not at its answer.
FRAME_SHOT_NEAR = 1.0
# How long the head stands at the park, in milliseconds. The job reads it at
# every park from the Duet's global.frameDwell when there is one, so it can be
# changed while a print runs (agent.py HOST frame-dwell MS); the number written
# into the file is what a print started without Edwin gets. Where the park
# primes, the prime IS the stand: its feed rate is set so that it lasts that
# long (frame_prime_code), and the head stands still for it. Where the slicer
# had retracted itself and will prime at the print, the stand is a dwell
# (frame_dwell_code). Why 200 (owner, 2026-12-05): on wall_tube the head was
# in the same place in all ten frames at 200 ms, although it had left by the
# Jetson's answer every time (0.24 to 0.42 s after the request): the camera
# exposes inside the 200 ms. At a stand of 0 the head's place jittered.
FRAME_DWELL_MS = 200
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
# it stands on a foot wider than itself. PrusaSlicer prints it first in every
# layer (seen, not promised: prime_wall_first checks each sliced file) and
# retracts at the end of the layer before, so the park is a retracted trip
# and a plain dwell, and the slicer's own prime lands on the wall.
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


def prime_wall_first(text):
    """(layers whose first plastic is not on the priming wall, layers looked at), or None for a file without one.

    The first layer is left out: it starts with the skirt, which is the prime
    there. A layer counts from its ``;LAYER_CHANGE``.
    """
    found = prime_wall_of(text)
    if not found:
        return None
    ((ox, oy), (ix, iy)), width = found
    reach = width / 2 + PRIME_WALL_FOOT[0] + 0.5
    length2 = (ox - ix) ** 2 + (oy - iy) ** 2

    def on_wall(px, py):
        t = max(0.0, min(1.0, ((px - ix) * (ox - ix) + (py - iy) * (oy - iy)) / length2))
        return math.hypot(px - (ix + t * (ox - ix)), py - (iy + t * (oy - iy))) <= reach

    bad, layer, waiting = [], 0, False
    x = y = None
    for line in text.splitlines():
        if line.startswith(";LAYER_CHANGE"):
            layer, waiting = layer + 1, True
            continue
        code = line.split(";", 1)[0].strip()
        if not code or code.split()[0] not in ("G0", "G1", "G00", "G01"):
            continue
        w = _words(code[len(code.split()[0]):])
        x0, y0 = x, y
        x, y = w.get("X", x), w.get("Y", y)
        if waiting and "E" in w and ("X" in w or "Y" in w) and x0 is not None and y0 is not None:
            waiting = False
            if layer > 1 and not (on_wall(x0, y0) and on_wall(x, y)):
                bad.append(layer)
    return bad, max(layer - 1, 0)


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


def frame_parks(text, dwell_ms=FRAME_DWELL_MS):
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
    start of the layer or, when the next line is not a travel in X and Y, it
    goes back to where it was. Where the slicer did not retract, the park
    retracts before it leaves the print and primes at the park, slowly, so
    that the prime is the stand (frame_prime_code); nothing is primed at the
    print. Where the slicer did retract, it primes at the print itself and the
    stand is a dwell (frame_dwell_code). A FRAME_RETRACT length of 0 also
    gives the dwell, with no retract and no prime.

    A file with a priming wall (prime_wall_of) parks at the back left,
    FRAME_BACK_PARK: straight there, a dwell, and the slicer's travel to the
    wall, where the slicer primes. The slicer has retracted at such a layer
    change; at one where it has not, the park retracts, comes back to where it
    was and primes there.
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
    brush = prime_wall_of(text) is None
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
        nxt = next((c for c in codes[i + 1:] if c), "")
        nw = _words(nxt[len(nxt.split()[0]):]) if nxt else {}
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
        if own_retract and brush:
            out.append(f"{frame_prime_code(e_back, length, dwell_ms)} "
                       "; timelapse: prime slowly, standing for the frame")
        else:
            out.append("M400 ; timelapse: wait until it is there")
            out.append(f"{frame_dwell_code(dwell_ms)} ; timelapse: stand still for the frame")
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
    nozzle = FRAME_BACK_PARK_NOZZLE if park_at == FRAME_BACK_PARK else FRAME_PARK_NOZZLE
    over = bool(parks and extruding_moves
                and lo[0] - near <= nozzle[0] <= hi[0] + near
                and lo[1] - near <= nozzle[1] <= hi[1] + near)
    wall_first = prime_wall_first(text)
    summary = {
        "tool": tool,
        "mesh": mesh_printing,
        "extruding_moves": extruding_moves,
        "x": (lo[0], hi[0]), "y": (lo[1], hi[1]), "z": (lo[2], hi[2]),
        "tool_temp": print_temp,
        "frame_parks": parks,
        "frame_park_at": park_at,
        "frame_park_over_print": over,   # the print area reaches the spot where the nozzle stands at the park
    }
    if wall_first is not None:           # a priming wall: the layers that do not start on it, of how many
        summary["prime_wall_not_first"], summary["prime_wall_layers"] = wall_first
    return problems, summary
