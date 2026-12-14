"""Edwin, the print agent for the E3D ToolChanger: (render) -> (slice) ->
prepare -> check -> upload -> verify -> start -> watch, with everything a job
produces kept in its own folder in the parts folder, <parts>/<name>/ (see
part.py; EDWIN_PARTS_DIR, default D:/OneDrive/work/Org/Forman/3DParts).
A target may be a path or a bare part name: ``print cube30_m3 --yes`` prints
<parts>/cube30_m3/cube30_m3.T2.gcode.

  python agent.py HOST status
  python agent.py HOST link                              measure the Wi-Fi link with small requests
  python agent.py HOST home                              G28 if any axis is unhomed (refused with a tool on the carriage)
  python agent.py HOST upload FILE.gcode [--port auto|COMn|none] [--verify size|full]
  python agent.py HOST print FILE.gcode --tool 2 --yes [--port ...] [--timelapse [DIR]]
  python agent.py HOST print MODEL.stl|.3mf|.scad --slice [--center X,Y] [--ini PROFILE.ini ...] --tool 2 --yes
  python agent.py HOST watch [NAME] [--timelapse [DIR]]  follow a print already running
  python agent.py HOST delete NAME.gcode                 remove a job file from the printer
  python agent.py HOST tool-ok                           after a failed pick-up check, once the machine is put right
  python agent.py HOST tool-guard                        is the firmware's tool where it says? (T-1 P0 if it is in its dock)

Slicing: a .scad is rendered to STL first (part.py); an STL is sliced with
the E3D presets in profiles/ (printer, print, filament; --ini replaces them)
with the ToolChanger start and end G-code for --tool patched into the printer
profile; a .3mf keeps its embedded settings, patched the same way.

Where things run:
  * uploads go over USB when the Duet is on a COM port (fast, lossless), else
    over Wi-Fi with one rr_upload POST, retried;
  * everything else (status, start, progress) is small requests over Wi-Fi,
    retried and reconnected as needed; the print itself runs from the SD card,
    so losing the link never stops it.
Every command sent to the printer is printed as it goes, and logged to
<job>/agent_<stamp>.log.
"""
import argparse
import datetime
import json
import math
import os
import re
import statistics
import subprocess
import sys
import time

import duet
import part
import prusa
import toolchanger

HERE = os.path.dirname(os.path.abspath(__file__))
PROFILES = os.path.join(HERE, "profiles")
ACTIVE = ("processing", "paused", "pausing", "resuming", "starting", "cancelling", "simulating", "changingTool")

_log_file = None


def log(msg):
    line = time.strftime("%H:%M:%S") + " " + msg
    print(line, flush=True)
    if _log_file:
        _log_file.write(line + "\n")
        _log_file.flush()


def open_log(job):
    global _log_file
    path = os.path.join(job, time.strftime("agent_%Y%m%d_%H%M%S.log"))
    _log_file = open(path, "a", encoding="utf-8")
    return path


def fmt_secs(s):
    if s is None:
        return "?"
    s = int(s)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}"


# ---- offline steps -----------------------------------------------------------

def tools_config():
    """profiles/tools.json: what is loaded on each print tool, as {"tools": {tool number: {...}}, ...}."""
    with open(os.path.join(PROFILES, "tools.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    cfg["tools"] = {int(k): v for k, v in cfg["tools"].items()}
    return cfg


def filament_preset(tool):
    """The filament preset for what is loaded on ``tool`` (tools.json); a tool it does not list gets the PLA one."""
    name = tools_config()["tools"].get(tool, {}).get("filament", "filament.ini")
    return os.path.join(PROFILES, name)


def default_profiles(tool, job, name):
    """The three E3D presets, the printer one patched with the ToolChanger
    start/end G-code for ``tool`` (written next to the job's other files),
    the filament one that of the material loaded on ``tool``."""
    printer = os.path.join(job, f"{name}.T{tool}.printer.ini")
    prusa.patch_ini(os.path.join(PROFILES, "printer.ini"), printer, overrides=prusa.toolchanger_gcode(tool))
    return [printer, os.path.join(PROFILES, "print.ini"), filament_preset(tool)]


def with_prime_wall(stl, d, job, name, center=None):
    """The part with the priming wall beside it (toolchanger.prime_wall_scad): returns (the STL to slice in
    place of ``stl``, the comment that records the wall in the sliced file), or (None, None) when there is no
    room for the wall. ``d`` is the part's part.info; the part goes where the slicer would have put it, the
    middle of the bed or ``center``, and the result is sliced with --dont-arrange."""
    cx, cy = ((float(v) for v in center.split(",")) if center else
              (sum(toolchanger.BED_X) / 2, sum(toolchanger.BED_Y) / 2))
    lo, hi = (cx - d["size_x"] / 2, cy - d["size_y"] / 2), (cx + d["size_x"] / 2, cy + d["size_y"] / 2)
    wall = toolchanger.prime_wall(lo, hi)
    if not wall:
        log(f"no priming wall: no room for it on the bed between the part (X{lo[0]:.0f}..{hi[0]:.0f} "
            f"Y{lo[1]:.0f}..{hi[1]:.0f}) and the back-left park; the job parks at the brush and primes there")
        return None, None
    shift = (cx - (d["min_x"] + d["max_x"]) / 2, cy - (d["min_y"] + d["max_y"]) / 2, 0.0 - d["min_z"])
    scad = os.path.join(job, f"{name}.walled.scad")
    with open(scad, "w", encoding="utf-8", newline="\n") as f:
        f.write(toolchanger.prime_wall_scad(stl, shift, wall, d["size_z"]))
    out = os.path.join(job, f"{name}.walled.stl")
    for w in part.openscad(scad, out):
        log("openscad: " + w)
    (ox, oy), (ix, iy) = wall
    log(f"priming wall: X{ix:.1f} Y{iy:.1f} to X{ox:.1f} Y{oy:.1f}, {toolchanger.prime_wall_width(d['size_z']):g} mm "
        f"wide, {d['size_z']:g} mm tall, on a foot; the model sliced is {out}")
    return out, toolchanger.prime_wall_mark(wall, d["size_z"])


def slice_model(model, inis, tool, center=None, overrides=None, job=None, wall=True):
    """Render (.scad) and slice (.stl/.3mf) for ``tool`` into the job folder.
    A 3MF project is first copied to <name>.T<tool>.3mf with the ToolChanger
    start/end G-code written into its embedded config (and the keys that
    crash the console slicer removed); an STL is sliced with the profiles/
    presets unless ``inis`` names others.  ``center`` = "X,Y" places the part
    there on the bed.  Unless ``wall`` is False the priming wall is added
    beside an STL or OpenSCAD part (with_prime_wall), and the job then parks
    at the back left."""
    job = part.job_dir(model, job)
    name = part.stem(model)
    d = None
    if model.lower().endswith(".scad"):
        stl, d, warnings = part.render(model, job=job)
        for w in warnings:
            log("openscad: " + w)
        log(f"rendered {model} -> {stl} ({d['size_x']:.1f} x {d['size_y']:.1f} x {d['size_z']:.1f} mm, "
            f"{d['volume'] / 1000:.1f} cm3, manifold)")
        model = stl
    loads = list(inis or [])
    if model.lower().endswith(".3mf"):
        patched = os.path.join(job, f"{name}.T{tool}.3mf")
        prusa.patch_project(model, patched, overrides=prusa.toolchanger_gcode(tool), drop=prusa.CLI_CRASH_KEYS)
        log(f"patched {model} -> {patched} (T{tool} start/end G-code)")
        model = patched
    elif not loads:
        loads = default_profiles(tool, job, name)
        log("profiles: " + ", ".join(loads))
    out = os.path.join(job, f"{name}.T{tool}.gcode")
    opts = dict(overrides or {})
    mark = None
    if wall and model.lower().endswith(".stl") and tool in toolchanger.FRAME_PARK_TOOLS:
        walled, mark = with_prime_wall(model, d or part.info(model), job, name, center)
        model = walled or model
    elif wall:
        log("no priming wall: it is added to an STL or OpenSCAD part, for "
            f"T{', T'.join(str(t) for t in toolchanger.FRAME_PARK_TOOLS)}")
    if center and not mark:
        opts["center"] = center
    log(f"slicing {model} -> {out}" + (f" centred at {center}" if center else ""))
    out = prusa.slice_model(model, out, loads=loads, overrides=opts, flags=("dont-arrange",) if mark else ())
    with open(out, encoding="utf-8") as f:
        text = f.read()
    if mark:
        text = text.rstrip("\n") + "\n" + mark + "\n"
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)    # marked before anything can refuse it: a file refused here is refused again at a print
        fixed = wall_first(text, out)
        if fixed != text:
            text = fixed
            with open(out, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
    checked = toolchanger.pickup_checks(text)    # after every pick-up the job waits to be told the tool is on
    if checked != text:
        text = checked
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    if tool not in toolchanger.FRAME_PARK_TOOLS:
        log(NO_PARKS_FOR_TOOL.format(tool=tool))
        return out
    parked = toolchanger.frame_parks(text)
    if parked != text:
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            f.write(parked)
    off_wall = toolchanger.prime_wall_first(parked)
    if off_wall and off_wall[0]:    # the owner's rule: after every park the first plastic lands on the wall
        raise SystemExit(f"{out}: {len(off_wall[0])} of {off_wall[1]} layers do not put their first plastic on "
                         f"the priming wall (layers {off_wall[0][:12]}); the file is not fit to print")
    at = toolchanger.frame_park_point(parked)
    if at:
        log(f"timelapse parks: {toolchanger.frame_park_count(parked)} (the head goes "
            f"{'to the back left,' if at == toolchanger.FRAME_BACK_PARK else 'through the brush to'} machine "
            f"X{at[0]:g} Y{at[1]:g}, at each layer change)")
    return out


# ---- two materials, two tools ---------------------------------------------------

MATERIAL_VAR = re.compile(r'^\s*material\s*=\s*"all"\s*;', re.M)    # the model names its materials
TWO_TOOL_FILE = re.compile(r"\.T\d+(?:T\d+)+\.gcode$", re.I)          # <name>.T1T2.gcode
TOWER_PITCH = 12.0     # mm between the centre lines of the two priming towers: two feet, two brims' overlap, to spare
TOOL_CHANGE_S = 60.0   # seconds one tool change adds. A guess from the macros' moves; test P7 measures it.


def is_multi(model):
    """Whether an OpenSCAD model follows the material convention: a top-level ``material = "all";``."""
    if not model.lower().endswith(".scad") or not os.path.exists(model):
        return False
    with open(model, encoding="utf-8") as f:
        return bool(MATERIAL_VAR.search(f.read()))


def multi_tag(tools):
    """``T1T2`` for tools 1 and 2: what a two-tool job's files carry in place of ``T2``."""
    return "".join(f"T{t}" for t in sorted(tools))


def tower_walls(lo, hi, n=2):
    """Where the priming towers of an n-tool job stand for a part covering lo..hi: a list of (outer end,
    inner end), or None when there is no room. They lie side by side, TOWER_PITCH apart, either side of the
    line the one-tool wall lies on (toolchanger.prime_wall), moved out along it until every one is
    PRIME_WALL_GAP clear of the part."""
    wall = toolchanger.prime_wall(lo, hi)
    if not wall:
        return None
    (ox, oy), (ix, iy) = wall
    length = math.hypot(ox - ix, oy - iy)
    ux, uy = (ox - ix) / length, (oy - iy) / length    # along the wall, away from the part
    px, py = -uy, ux
    margin = toolchanger.PRIME_WALL_FOOT[0] + toolchanger.PRIME_WALL_TALL[1] / 2 + 6.0    # the foot and a brim

    def clear(x, y):
        return math.hypot(max(lo[0] - x, 0.0, x - hi[0]), max(lo[1] - y, 0.0, y - hi[1]))

    def on_bed(x, y):
        return (toolchanger.BED_X[0] + margin <= x <= toolchanger.BED_X[1] - margin
                and toolchanger.BED_Y[0] + margin <= y <= toolchanger.BED_Y[1] - margin)

    for out in (k * 0.5 for k in range(81)):    # up to 40 mm further out
        walls = []
        for k in range(n):
            off = (k - (n - 1) / 2) * TOWER_PITCH
            a = (ox + px * off + ux * out, oy + py * off + uy * out)
            b = (ix + px * off + ux * out, iy + py * off + uy * out)
            walls.append((a, b))
        ends = [p for w in walls for p in (w[0], w[1], ((w[0][0] + w[1][0]) / 2, (w[0][1] + w[1][1]) / 2))]
        if not all(on_bed(*p) for p in ends):
            return None
        if all(clear(*p) >= toolchanger.PRIME_WALL_GAP for p in ends):
            return walls
    return None


def _box(mid, angle, length, width, z0, z1):
    """A box of ``length`` along ``angle`` (radians) and ``width`` across it, centred at ``mid``, from z0 to z1:
    (vertices, triangles) for prusa.write_project."""
    c, s = math.cos(angle), math.sin(angle)
    corners = [(-length / 2, -width / 2), (length / 2, -width / 2), (length / 2, width / 2), (-length / 2, width / 2)]
    xy = [(mid[0] + a * c - b * s, mid[1] + a * s + b * c) for a, b in corners]
    verts = [(x, y, z0) for x, y in xy] + [(x, y, z1) for x, y in xy]
    faces = [[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5],
             [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]]
    return verts, faces


def tower_volumes(tool, wall, width, first_z, top_z, base_tool, extruder=lambda t: t + 1):
    """The volumes of one priming tower for prusa.write_project: a wall from the plate to ``top_z`` with a foot,
    like the one-tool priming wall. From ``first_z`` up it is ``tool``'s own material; below that (a material
    that starts above the plate) it is a column of ``base_tool``'s, so that nothing of ``tool``'s touches the
    plate and ``tool`` is not picked up before its material starts. ``extruder``: the slicer's extruder
    number for a tool (prusa.multi_extruder)."""
    (ox, oy), (ix, iy) = wall
    mid = ((ox + ix) / 2, (oy + iy) / 2)
    angle = math.atan2(oy - iy, ox - ix)
    length = math.hypot(ox - ix, oy - iy)
    fw, fh = toolchanger.PRIME_WALL_FOOT
    lower = base_tool if first_z > 0 else tool
    foot_top = min(fh, first_z if first_z > 0 else top_z)
    vols = [(f"tower_T{tool}_foot", extruder(lower)) + _box(mid, angle, length + 2 * fw, width + 2 * fw, 0.0, foot_top)]
    if first_z > 0:
        vols.append((f"tower_T{tool}_column", extruder(base_tool)) + _box(mid, angle, length, width, 0.0, first_z))
    vols.append((f"tower_T{tool}", extruder(tool)) + _box(mid, angle, length, width, first_z, top_z))
    return vols


def slice_multi(model, center=None, job=None):
    """Render a two-material OpenSCAD model once per material and slice it for the tools that hold them
    (profiles/tools.json) into <name>.T1T2.gcode: checked, each tool's priming tower beside the part and
    printed first in that tool's every turn, a timelapse park at each layer change. Nothing is sent anywhere.

    The model follows the material convention: a top-level ``material = "all";`` and geometry that depends on
    it, so that ``-D material="pla"`` gives the PLA alone. ``center`` = "X,Y" places the whole part there."""
    import multitool
    if not is_multi(model):
        raise SystemExit(f'{model}: not a two-material model (no top-level  material = "all";  line)')
    cfg = tools_config()
    job = part.job_dir(model, job)
    name = part.stem(model)
    bodies = {}    # tool -> (stl, info)
    for tool, t in sorted(cfg["tools"].items()):
        stl = os.path.join(job, f"{name}.{t['material']}.stl")
        if os.path.exists(stl):
            os.remove(stl)
        try:
            for w in part.openscad(model, stl, [], [f'material="{t["material"]}"']):
                log("openscad: " + w)
        except part.PartError as e:
            if "empty" in str(e).lower():
                log(f"{name}: no {t['material']} in the model")
                continue
            raise SystemExit(str(e))
        d = part.info(stl)
        if d.get("manifold") != "yes":
            raise SystemExit(f"{stl} is not manifold; fix the model before slicing")
        bodies[tool] = (stl, d)
        log(f"rendered {t['material']} for T{tool} -> {stl} ({d['size_x']:.1f} x {d['size_y']:.1f} x "
            f"{d['size_z']:.1f} mm, {d['volume'] / 1000:.2f} cm3)")
    if len(bodies) < 2:
        raise SystemExit(f"{model}: only one material has geometry; slice it as a one-tool job (--tool)")
    tools = {t: cfg["tools"][t] for t in bodies}
    lo3 = [min(d[f"min_{a}"] for _, d in bodies.values()) for a in "xyz"]
    hi3 = [max(d[f"max_{a}"] for _, d in bodies.values()) for a in "xyz"]
    cx, cy = ((float(v) for v in center.split(",")) if center else
              (sum(toolchanger.BED_X) / 2, sum(toolchanger.BED_Y) / 2))
    shift = (cx - (lo3[0] + hi3[0]) / 2, cy - (lo3[1] + hi3[1]) / 2, -lo3[2])
    lo, hi = (lo3[0] + shift[0], lo3[1] + shift[1]), (hi3[0] + shift[0], hi3[1] + shift[1])
    walls = tower_walls(lo, hi, len(tools))
    if not walls:
        raise SystemExit(f"{name}: no room on the bed for the priming towers beside the part (X{lo[0]:.0f}.."
                         f"{hi[0]:.0f} Y{lo[1]:.0f}..{hi[1]:.0f}); move it with --center")
    spans = {t: (max(d["min_z"] + shift[2], 0.0), d["max_z"] + shift[2]) for t, (_, d) in bodies.items()}
    spans = {t: (0.0 if z0 < 1e-6 else round(z0, 4), round(z1, 4)) for t, (z0, z1) in spans.items()}
    on_plate = [t for t in sorted(tools) if spans[t][0] == 0.0]
    if not on_plate:
        raise SystemExit(f"{name}: nothing in the model touches the plate")
    volumes = []
    for tool, (stl, _) in sorted(bodies.items()):
        verts, faces = prusa.read_stl(stl)
        volumes.append((tools[tool]["material"], prusa.multi_extruder(tools, tool),
                        [(x + shift[0], y + shift[1], z + shift[2]) for x, y, z in verts], faces))
    objects = [(name, volumes)]
    marks = []
    for (tool, t), wall in zip(sorted(tools.items()), walls):
        first_z, top_z = spans[tool]
        base = next(b for b in on_plate if b != tool) if first_z > 0 else tool
        objects.append((f"tower_T{tool}", tower_volumes(tool, wall, t["tower_width"], first_z, top_z, base,
                                                         lambda n: prusa.multi_extruder(tools, n))))
        marks.append(multitool.tower_mark(tool, wall, t["tower_width"], first_z))
        (ox, oy), (ix, iy) = wall
        log(f"priming tower for T{tool} ({t['material']}): X{ix:.1f} Y{iy:.1f} to X{ox:.1f} Y{oy:.1f}, "
            f"{t['tower_width']:g} mm wide, {top_z:g} mm tall"
            + (f", on a column of {tools[base]['material']} up to {first_z:g} mm" if first_z > 0 else ""))
    tag = multi_tag(tools)
    project = os.path.join(job, f"{name}.{tag}.3mf")
    prusa.write_project(project, objects)
    ini = os.path.join(job, f"{name}.{tag}.multi.ini")
    overrides = prusa.multi_profile(tools, cfg["bed_two_material"], {t: filament_preset(t) for t in tools})
    with open(ini, "w", encoding="utf-8", newline="\n") as f:
        f.write("".join(f"{k} = {v}\n" for k, v in overrides.items()))
    loads = [os.path.join(PROFILES, "printer.ini"), os.path.join(PROFILES, "print.ini"),
             os.path.join(PROFILES, "filament.ini"), ini]
    out = os.path.join(job, f"{name}.{tag}.gcode")
    log(f"slicing {project} -> {out} with {ini}")
    prusa.slice_model(project, out, loads=loads, flags=("dont-arrange",))
    with open(out, encoding="utf-8") as f:
        text = prusa.multi_real_tools(f.read(), tools).rstrip("\n") + "\n" + "\n".join(marks) + "\n"
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)    # marked before anything can refuse it
    before = multitool.tower_first_report(text)
    try:
        text = multitool.finish(text, tools)
    except ValueError as e:
        raise SystemExit(f"{out}: not fit to print: {e}")
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    problems, summary = multitool.check_multi(text, tools)
    log(f"priming towers: the slicer left {len(before[0])} of {before[1]} turns starting off the tool's own "
        f"tower; all {summary['turns']} now start on it")
    log(f"{summary['tool_changes']} tool changes, {summary['frame_parks']} timelapse parks at the back left; "
        + ", ".join(f"T{t} {tools[t]['material']} at {summary[t]['temp']:g} C" for t in sorted(tools)))
    return out


def slice_z_ladder(model, tool, step=0.05, center=None, job=None):
    """Slice the z_ladder part (standard_parts/z_ladder.scad: single-layer pads, ``pad`` = "all" or a number)
    for ``tool``, each pad its own object, and print pad k (k - middle) x ``step`` mm higher than the slicer
    said (multitool.z_steps): too low at one end of the row, too high at the other."""
    import multitool
    job = part.job_dir(model, job)
    name = part.stem(model)
    pads = []
    for k in range(20):
        stl = os.path.join(job, f"{name}.pad{k}.stl")
        if os.path.exists(stl):
            os.remove(stl)
        try:
            part.openscad(model, stl, [], [f"pad={k}"])
        except part.PartError as e:
            if "empty" in str(e).lower():
                break
            raise SystemExit(str(e))
        pads.append((stl, part.info(stl)))
    if len(pads) < 2:
        raise SystemExit(f"{model}: not a ladder (no geometry for pad=0 and pad=1)")
    lo3 = [min(d[f"min_{a}"] for _, d in pads) for a in "xyz"]
    hi3 = [max(d[f"max_{a}"] for _, d in pads) for a in "xyz"]
    cx, cy = ((float(v) for v in center.split(",")) if center else
              (sum(toolchanger.BED_X) / 2, sum(toolchanger.BED_Y) / 2))
    shift = (cx - (lo3[0] + hi3[0]) / 2, cy - (lo3[1] + hi3[1]) / 2, -lo3[2])
    objects, steps = [], {}
    for k, (stl, _) in enumerate(pads):
        verts, faces = prusa.read_stl(stl)
        objects.append((f"pad_{k}", [(f"pad_{k}", 1, [(x + shift[0], y + shift[1], z + shift[2])
                                                       for x, y, z in verts], faces)]))
        steps[f"pad_{k}"] = round((k - (len(pads) - 1) / 2) * step, 4)
    project = os.path.join(job, f"{name}.T{tool}.3mf")
    prusa.write_project(project, objects)
    out = os.path.join(job, f"{name}.T{tool}.gcode")
    log(f"slicing {project} -> {out}: {len(pads)} pads, heights stepped by {step:g} mm")
    prusa.slice_model(project, out, loads=default_profiles(tool, job, name),
                      overrides={"gcode_label_objects": "octoprint"}, flags=("dont-arrange",))
    with open(out, encoding="utf-8") as f:
        text = f.read()
    try:
        text = multitool.z_steps(text, steps)
    except ValueError as e:
        raise SystemExit(f"{out}: {e}")
    if tool in toolchanger.FRAME_PARK_TOOLS:
        text = toolchanger.frame_parks(text)
    else:
        log(NO_PARKS_FOR_TOOL.format(tool=tool))
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    problems, _ = toolchanger.check(text, tool)
    if problems:
        raise SystemExit(f"{out} fails the checks:\n  " + "\n  ".join(problems))
    log("pads, in the order they lie along X: " + ", ".join(f"{n} {s:+g} mm" for n, s in steps.items()))
    return out


NO_PARKS_FOR_TOOL = ("no timelapse parks: the park point's clearance is known only for "
                     f"T{', T'.join(str(t) for t in toolchanger.FRAME_PARK_TOOLS)}, not T{{tool}}; "
                     "the head will be in the frames")


def wall_first(text, path):
    """The sliced G-code with the priming wall first in every layer (toolchanger.wall_first), saying what was
    moved; a file that cannot be put right is refused."""
    before = toolchanger.prime_wall_first(text)
    try:
        new = toolchanger.wall_first(text)
    except ValueError as e:
        raise SystemExit(f"{path}: the priming wall cannot be put first in every layer: {e}")
    if before and before[0]:
        log(f"priming wall: the slicer left it till later on {len(before[0])} of {before[1]} layers "
            f"(layers {before[0][:12]}{', ...' if len(before[0]) > 12 else ''}); its G-code is moved to the "
            "start of those layers")
    return new


def prepared_gcode(path, tool, job=None):
    """Return (gcode_path, summary) of a file that passes toolchanger.check for
    ``tool``, rewriting the E3D profile's single-extruder output into the job
    folder if needed, and adding the timelapse parks (toolchanger.frame_parks)
    to a file that has none."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    changed = False
    if toolchanger.prime_wall_of(text) and not toolchanger.frame_park_count(text):
        fixed = wall_first(text, path)    # a walled file as the slicer left it: the wall goes first
        text, changed = fixed, fixed != text
    problems, summary = toolchanger.check(text, tool)
    if problems:
        try:
            text = toolchanger.prepare(text, tool)
        except ValueError as e:
            raise SystemExit(f"{path} fails the checks and cannot be prepared ({e}):\n  " + "\n  ".join(problems))
        problems, summary = toolchanger.check(text, tool)
        if problems:
            raise SystemExit(f"{path} still fails after prepare:\n  " + "\n  ".join(problems))
        changed = True
    if summary["pickups"] and not summary["pickup_checks"]:    # sliced before 2026-12-12: no pick-up check
        with_checks = toolchanger.pickup_checks(text)
        problems, checked = toolchanger.check(with_checks, tool)
        if problems:
            raise SystemExit(f"{path} fails the checks with the pick-up check added:\n  " + "\n  ".join(problems))
        text, summary, changed = with_checks, checked, True
        log(f"added the pick-up check after {summary['pickup_checks']} pick-up(s)")
    if not summary["frame_parks"] and tool not in toolchanger.FRAME_PARK_TOOLS:
        log(NO_PARKS_FOR_TOOL.format(tool=tool))
    elif not summary["frame_parks"]:
        parked = toolchanger.frame_parks(text)
        problems, with_parks = toolchanger.check(parked, tool)
        if problems:
            raise SystemExit(f"{path} fails the checks with the timelapse parks added:\n  " + "\n  ".join(problems))
        if with_parks["frame_parks"]:
            text, summary, changed = parked, with_parks, True
            log(f"added {summary['frame_parks']} timelapse parks")
        else:
            log("no timelapse parks: the file has no ;LAYER_CHANGE lines, so the head will be in the frames")
    if summary.get("frame_park_over_print"):
        nx, ny = (toolchanger.FRAME_BACK_PARK_NOZZLE if summary.get("frame_park_at") == toolchanger.FRAME_BACK_PARK
                  else toolchanger.FRAME_PARK_NOZZLE)
        log(f"WARNING: the print area reaches the spot where the nozzle stands at each timelapse "
            f"park (about X{nx:g} Y{ny:g}): it will rest over the part there; move the part if that matters")
    if not changed:
        return path, summary
    out = os.path.join(part.job_dir(path, job), f"{part.stem(path)}.T{tool}.gcode")
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    log(f"prepared {out} for T{tool}")
    return out, summary


# ---- online steps ------------------------------------------------------------

def link_test(d, n=40):
    """Loss and latency of small requests (no retries), the way the agent uses the link."""
    times, failures = [], 0
    for _ in range(n):
        t = time.time()
        try:
            d._raw("/rr_model", {"key": "state.status"})
            times.append(time.time() - t)
        except Exception:
            failures += 1
            try:
                d.connect()
            except Exception:
                pass
    r = {"requests": n, "failed": failures}
    if times:
        times.sort()
        r.update(median_ms=round(1000 * statistics.median(times)), p90_ms=round(1000 * times[int(0.9 * (len(times) - 1))]),
                 max_ms=round(1000 * times[-1]))
    return r


MESH_CHECK_Z = 1.0  # mm: by this Z the job is printing and the height map must be in use


def watch(d, poll=3.0, until_started=30.0, report_every=60.0, sleep=time.sleep):
    """Follow the job until it ends.  Returns the final status word.

    A Wi-Fi outage is logged and waited out; the print runs from the SD card.
    At the first layer the mesh compensation is checked once (two polls in a
    row reading "none" cancel the print with M0).
    """
    t0 = time.time()
    last_key, t_last, started, bad = None, 0.0, False, 0
    mesh_seen, mesh_off = False, 0
    while True:
        try:
            p = d.job_progress()
            bad = 0
        except duet.DuetError as e:
            bad += 1
            log(f"link: {str(e)[:100]} ({bad} in a row); the print continues from the SD card")
            sleep(min(30.0, poll * bad))
            continue
        st = p["status"]
        if st in ACTIVE:
            started = True
            if not mesh_seen and st == "processing" and (p.get("z") or 99) <= MESH_CHECK_Z:
                # first layer: the start G-code's G29 S1 has run by now
                m = d.mesh()
                if m["type"] == "mesh":
                    mesh_seen = True
                    log(f"mesh compensation on ({m['file'] or 'height map'})")
                else:
                    mesh_off += 1
                    if mesh_off >= 2:
                        log("MESH COMPENSATION OFF at the first layer: cancelling the print (M0)")
                        d.gcode("M0", wait_reply=2.0)
                        raise SystemExit("print cancelled: mesh bed compensation was off at the first layer "
                                         f"(move.compensation.type {m['type']!r}); the start G-code must load it "
                                         "after the tool change (G29 S1)")
        key = (st, p["layer"], int(100 * (p["fraction"] or 0)))
        if key != last_key or time.time() - t_last > report_every:
            # RRF counts layers only when the file kept its comments (Wi-Fi upload); after a USB upload report Z
            where = f"layer {p['layer']}/{p['layers']}" if p["layer"] is not None else f"z {p.get('z')}"
            log(f"{st:<11} {where}  {100 * (p['fraction'] or 0):5.1f}%  "
                f"elapsed {fmt_secs(p['duration'])}  left {fmt_secs(p['time_left'])}")
            last_key, t_last = key, time.time()
        if started and st not in ACTIVE:
            if st in ("off", "halted"):
                log(f"PRINTER {st.upper()}: the firmware stopped the job (heater fault, emergency stop or power); "
                    "check the printer's message log")
            return st
        if not started and st in ("idle", "off", "halted") and time.time() - t0 > until_started:
            log("no job running")
            return st
        sleep(poll)


VIEW_READY = "view_ready.json"  # timelapse.VIEW_READY: written in the timelapse folder once a frame shows the view
# s: how long a print waits for that file. timelapse.py gives up by itself after timelapse.VIEW_WAIT (120 s),
# long enough for a camera server that died on the new settings to come back and take them.
VIEW_READY_WAIT = 150.0


def start_timelapse(host, out_dir, park=False, view=None):
    """Run timelapse.py beside the print; with ``park`` it shoots each time the job says the head has arrived
    at its park (the job has frame parks, which signal through global.frameAt); ``view`` names camera settings
    other than cam1_print_view.json (the flood-light view).

    The process is marked with the file timelapse.py writes once a frame has shown the print view to be in
    force (``view_ready``; one left by an earlier run is removed): timelapse_running waits for it."""
    cmd = ([sys.executable, os.path.join(HERE, "timelapse.py"), host, out_dir] + (["--park"] if park else [])
           + (["--view", view] if view else []))
    ready = os.path.join(out_dir, VIEW_READY)
    try:
        os.remove(ready)
    except OSError:
        pass
    log("timelapse: " + " ".join(cmd))
    proc = subprocess.Popen(cmd)
    proc.view_ready = ready
    return proc


def job_frame_park(job, name, tool):
    """The machine X and Y of the timelapse park in the job folder's G-code for ``tool``, or None when it has
    no parks (for `watch`, which has no file in hand)."""
    if not job or not name:
        return None
    path = os.path.join(job, f"{part.stem(name)}.T{tool}.gcode")
    try:
        with open(path, encoding="utf-8") as f:
            return toolchanger.frame_park_point(f.read())
    except OSError:
        return None


def timelapse_running(proc, wait=4.0):
    """True once the timelapse is recording the print view; False when it is not.

    timelapse.py writes ``proc.view_ready`` when a frame of the view's size has come from the camera, and that
    is waited for, for at most VIEW_READY_WAIT seconds: the camera server's "ok" to the view is no proof
    (spool_holder, 2026-12-06: six hours of frames of SymbolicTM's crop, the wall above the bed). False when
    the process stops first (a bad option, no camera, exit 3 when the view cannot be had) or the file does not
    come. A process without the mark is only seen not to stop within ``wait`` seconds of its start.
    """
    ready = getattr(proc, "view_ready", None)
    t0 = time.time()
    while proc.poll() is None:
        if ready and os.path.exists(ready):
            try:
                with open(ready, encoding="utf-8") as f:
                    r = json.load(f)
                log(f"timelapse: the print view is in force, {r['size'][0]}x{r['size'][1]} frames; the frame "
                    f"that shows it is {os.path.join(os.path.dirname(ready), r['frame'])}")
            except (OSError, ValueError, KeyError, IndexError, TypeError):
                log(f"timelapse: the print view is in force ({ready})")
            return True
        if time.time() - t0 >= (VIEW_READY_WAIT if ready else wait):
            return not ready
        time.sleep(0.2)
    return False


def timelapse_not_running(proc):
    """Why timelapse_running said no, in the log's words."""
    code = proc.poll()
    if code is None:
        return (f"the timelapse has not shown the print view within {VIEW_READY_WAIT:g} s and is still trying "
                f"(it stops by itself; see timelapse.log in its folder)")
    return (f"the timelapse stopped as soon as it started (exit {code}"
            + (": the camera does not give the print view, see timelapse.log in its folder" if code == 3 else "")
            + ")")


def finish_timelapse(proc, timeout=300):
    if proc is None:
        return
    try:
        proc.wait(timeout=timeout)
        log(f"timelapse finished (exit {proc.returncode})")
    except subprocess.TimeoutExpired:
        log("timelapse still running; leaving it to finish on its own")


def ensure_homed(d):
    """Home the printer (G28) when any of X, Y, Z is unhomed; refused with a tool on the carriage."""
    st = d.status()
    if all(st["homed"].get(a) for a in "XYZ"):
        return st
    log(f"not homed ({st['homed']}): homing with G28")
    homed = d.home()
    log(f"homed: {homed}")
    return d.status()


def set_frame_dwell(d, ms):
    """Set how long the head stands at each timelapse park from now on (the Duet's global.frameDwell, in ms)."""
    if not 0 <= ms <= 10000:
        raise SystemExit(f"frame dwell {ms} ms: expected 0 to 10000")
    now = d.set_global(toolchanger.FRAME_DWELL_GLOBAL, int(ms))
    log(f"timelapse park dwell: global.{toolchanger.FRAME_DWELL_GLOBAL} = {now} ms on the Duet")
    return now


def bed_check(job, skip=False, view=None):
    """Picture the bed (camera 1) into <job>/bed_before.jpg and score it against the empty-bed reference.

    Stops the print when something is on the bed. Without a reference, or
    without the camera, it logs that and lets the print go on: the person
    who said --yes is the check then.
    """
    if skip:
        log("bed check skipped (--bed-clear)")
        return None
    import bed
    path = os.path.join(job or ".", "bed_before.jpg")
    try:
        bed.snapshot(path, **({"view_path": view} if view else {}))
        r = bed.check(path)
    except FileNotFoundError as e:
        log(f"bed check: {e}; the picture is {path}; continuing")
        return None
    except Exception as e:
        log(f"bed check failed ({type(e).__name__}: {str(e)[:120]}); continuing without it")
        return None
    log(f"bed: score {r['score']:.3f} against threshold {r['threshold']}, "
        f"{'clear' if r['clear'] else 'NOT CLEAR'}; picture {path}")
    if not r["clear"]:
        raise SystemExit(f"bed not clear (score {r['score']:.3f} > {r['threshold']}): look at {path}; "
                         "clear the bed, or pass --bed-clear if the picture shows it is")
    return r


def bed_pose(d):
    """Send the head to the bed picture's park; why the picture cannot be compared with the reference, or None.

    At the home park the gantry's rail crosses the camera's view of the bed
    (seen 2026-12-13), and the reference is taken with the head at the back
    left and the bed at SafeZ (bed.take_reference). The head is sent there;
    the bed is not moved: one that stands lower than it did for the
    reference has a tall part on it or was lowered by hand, and is not
    raised for a picture.
    """
    import bed
    try:
        pos = bed.to_pose(d, log)
    except Exception as e:
        return f"the head could not be sent to the bed picture's park ({type(e).__name__}: {str(e)[:120]})"
    return bed.pose_differs(pos)


PARK_MARGIN = 5.0  # mm of part top below SafeZ that still counts as clear


def park_check(d, tool, max_z):
    """Refuse a part that the end-of-print park (T-1) would crush.

    T-1 runs sys/tfree<tool>.g, which moves the bed to global.SafeZ before
    docking the tool. If the part is taller than SafeZ (65 mm) that move
    raises it into the nozzle, still hot: the 179 mm recorder_set was crushed
    and knocked off the bed that way on 2026-10-30. The guarded macros skip
    the move when the bed is already further away (duet.PARK_GUARD); without
    them, or when the firmware cannot be asked, only a part that stays
    PARK_MARGIN below SafeZ may print. Returns a dict for the log.
    """
    try:
        safe_z = d.safe_z()
    except Exception as e:
        log(f"SafeZ unknown ({e})")
        safe_z = None
    try:
        guarded = d.park_guarded(tool)
    except Exception as e:
        log(f"cannot read sys/tfree{tool}.g ({e})")
        guarded = None
    tall = safe_z is None or max_z > safe_z - PARK_MARGIN
    r = {"max_z": max_z, "safe_z": safe_z, "park_guarded": guarded, "tall": tall}
    if tall and not guarded:
        raise SystemExit(
            f"the part is {max_z:.1f} mm tall and the Duet parks the tool by moving the bed to "
            f"SafeZ {safe_z if safe_z is not None else '?'} mm: sys/tfree{tool}.g, or a home macro it runs "
            f"with G28, would raise the part into the nozzle (it {'has no' if guarded is False else 'could not be checked for the'} "
            f"guard '{duet.PARK_GUARD}'). Upload the guarded macros from 3DParts/duet_sys first.")
    return r


NIGHT = (23, 8)  # hours: a failed print between these turns the heaters off
MESH_MAX_AGE_DAYS = 122  # four months: older, and the bed is probed again before the print


def mesh_check(d, start, max_age_days=MESH_MAX_AGE_DAYS, now=None):
    """Probe the bed again (G29) if the height map is missing or older than four months.

    Owner rule 2026-11-02. The start G-code loads the map after the tool
    change (tpre runs M561, which clears it), and watch() cancels a print
    found running without it.
    """
    probed = d.heightmap_date()
    now = now or datetime.datetime.now()
    age = (now - probed).days if probed else None
    if probed and age <= max_age_days:
        log(f"height map probed {probed:%Y-%m-%d}, {age} days old: kept")
        return {"probed": probed.isoformat(), "age_days": age, "reprobed": False}
    why = "no height map" if probed is None else f"height map probed {probed:%Y-%m-%d}, {age} days old"
    if not start:
        log(f"{why}: the print would probe the bed again first (G29)")
        return {"probed": probed.isoformat() if probed else None, "age_days": age, "reprobed": False}
    log(f"{why}: probing the bed again (G29, the carriage with no tool, M557 grid)")
    r = d.probe_mesh()
    log(f"probed: {json.dumps(r)}")
    return {"probed": r["probed"], "age_days": 0, "reprobed": True}


def at_night(now=None):
    """True between NIGHT[0]:00 and NIGHT[1]:00 local time, when nobody is there to deal with a failed print."""
    hour = (now or time.localtime()).tm_hour
    start, end = NIGHT
    return hour >= start or hour < end


def heat_off(d, tool):
    """Tool heater and bed off (the end G-code does this itself after a completed print)."""
    d.gcode(f"G10 P{tool} S0 R0", wait_reply=0.5)
    d.gcode("M140 S0", wait_reply=0.5)
    log(f"heaters off: T{tool} and bed (print did not complete at night)")


def job_outcome(final, p):
    """What became of the job, from job_progress() read once the printer has stopped.

    RRF 3.5.4's object model has no lastFileCancelled or lastFileAborted. All
    it keeps is job.lastDuration: GCodes::StopPrint sets it to the print time
    on a normal finish and to 0 on a cancel or abort, which it does not tell
    apart. A Duet that restarted also says 0, but has no lastFileName. Only a
    positive record counts as "completed", so a missing one is never a success.
    """
    if final in ("off", "halted"):
        return f"stopped by the firmware (printer {final}: heater fault, emergency stop or power)"
    seconds = p.get("last_duration")
    if seconds is None or not p.get("last_file"):
        return "outcome unknown (the Duet has no record of how the job ended: restarted?)"
    return "completed" if seconds > 0 else "cancelled"


TOOL_OK = "python agent.py HOST tool-ok"


DOCK_FAULT = 2  # global.toolFault: 1 is the job's own (a pick-up not confirmed); 2 is Edwin's (not docked after a job)


def tool_fault(d):
    """Why no print may start, or None: a pick-up that was not confirmed (global.toolFault, set by the job), or a
    tool not seen back in its dock after a job (set to DOCK_FAULT by docked_after)."""
    have = (d.model("global", "d99vn") or {}).get(toolchanger.TOOL_FAULT_GLOBAL)
    if not have:
        return None
    if have == DOCK_FAULT:
        return (f"after the last job its tool was not seen back in its dock by the camera (global."
                f"{toolchanger.TOOL_FAULT_GLOBAL} is {DOCK_FAULT} on the Duet): it may hang on the head unlocked, "
                "stand part-way out of its dock, or have fallen. Look at the machine and put the tool in its dock "
                "by hand. The firmware had no tool selected when the job ended, so nothing needs to be dropped "
                f"off: send no T-1. Then: {TOOL_OK}")
    return (f"the last pick-up was not confirmed by the camera (global.{toolchanger.TOOL_FAULT_GLOBAL} is set on "
            "the Duet): the tool may be in its dock, on the head or between, and the firmware's idea of it may "
            "be wrong. Look at the machine. If the tool is in its dock, send T-1 P0 (the firmware forgets the tool, "
            "no macro runs) and never T-1, which would drive the locked pin into the docked tool; if it is on the "
            f"head and locked, T-1 docks it. Then home, and: {TOOL_OK}")


def clear_tool_fault(d):
    """The owner has put the machine right after a failed pick-up check: prints may start again."""
    have = (d.model("global", "d99vn") or {}).get(toolchanger.TOOL_FAULT_GLOBAL)
    if not have:
        log(f"global.{toolchanger.TOOL_FAULT_GLOBAL} is not set: nothing to clear")
        return
    d.set_global(toolchanger.TOOL_FAULT_GLOBAL, 0)
    log(f"global.{toolchanger.TOOL_FAULT_GLOBAL} = 0 on the Duet: prints may start again")


TOOL_GUARD = "python agent.py HOST tool-guard"


def dropoff_guard(d, out_dir=None, look=None):
    """Before anything sends T-1: does the firmware's tool stand where the firmware says? Returns the verdict or None.

    Every job opens with T-1, which runs tfree<n>.g for the tool the
    firmware believes selected. After a pick-up that missed, or a job
    cancelled while it printed air, that tool is in its dock: the drop-off
    then drives the locked coupler pin into it, Y stalls and the tool's
    locking plate is pushed in, after which pick-ups miss (found on the
    printer, 2026-12-13). So with a tool selected the corner camera looks
    first (toolcheck.check_dropoff), and:

      the tool is in its dock    T-1 P0 is sent: the firmware forgets the
                                 tool, no macro runs, nothing moves
      it is on the head (seen    nothing is sent: the job's T-1 docks it
      at its park), or its dock
      is seen vacant
      anything else              SystemExit: nothing is sent and no print
                                 starts until someone has looked

    A tool without reference pictures (T0, the camera) cannot be judged:
    that is said in capitals and the job's T-1 runs on the firmware's word,
    as it did before the guard.
    """
    import toolcheck
    n = d.status().get("current_tool")
    if n in (None, -1):
        log("drop-off guard: the firmware has no tool selected, so the job's opening T-1 moves nothing")
        return None
    cfg = toolcheck.load_config()
    v = toolcheck.check_dropoff(d, cfg, n, out_dir or ".", log, **({"look": look} if look else {}))
    where = f"frame {os.path.join(out_dir or '.', v['frame'])}" if v.get("frame") else "no frame kept"
    if v["state"] == "unchecked":
        log(f"DROP-OFF NOT GUARDED: the firmware says T{n} is on the head and the camera cannot judge it "
            f"({v['why']}); the job's opening T-1 runs tfree{n}.g on the firmware's word")
        return v
    if v["state"] == "in_dock":
        log(f"DROP-OFF GUARD: the firmware says T{n} is on the head, but {v['why']}; {where}. A drop-off would "
            "drive the locked pin into the docked tool. Sending T-1 P0: the firmware forgets the tool, no macro "
            "runs, nothing moves")
        d.gcode("T-1 P0")
        now = d.status().get("current_tool")
        if now not in (None, -1):
            raise SystemExit(f"drop-off guard: T-1 P0 was sent and the firmware still says T{now} is selected: "
                             "not starting; send nothing that drops a tool off until this is understood")
        log("drop-off guard: the firmware now has no tool selected; the head may have lost its place if a drop-off "
            "was already driven into the tool, and the job homes before its pick-up")
        return v
    if v["state"] in ("on_head", "out_of_dock"):
        log(f"drop-off guard: {v['why']}; {where}. The job's opening T-1 docks it")
        return v
    raise SystemExit(f"drop-off guard: the firmware says T{n} is on the head and the camera cannot confirm where it "
                     f"is: {v['why']}; {where}. Nothing was sent and no print starts. Look at the machine: if T{n} is "
                     f"on the head and locked, T-1 docks it; if it is in its dock, send T-1 P0 and never T-1; if it "
                     f"is neither, put it in its dock by hand and send T-1 P0. Then: {TOOL_GUARD}")


def docked_after(d, tool, out_dir=None, look=None):
    """After a job that completed: is its tool back in its dock? Returns the verdict, or None when nothing was looked at.

    A job ends by dropping its tool off, and until 2026-12-13 nothing
    looked afterwards: fit_rings_spool_ring completed, and T2 had come off
    its dock on that last drop-off and fallen. The corner camera now takes
    one frame once the job and its timelapse have ended
    (toolcheck.check_dropoff, after_job), and:

      the tool is seen in its dock    said, nothing else
      it is not                       TOOL NOT IN ITS DOCK in the log, and
                                      global.toolFault = DOCK_FAULT on the
                                      Duet: no print starts (tool_fault)
                                      until the owner has looked and said
                                      so (agent.py HOST tool-ok)
      no references, or no frame      DOCK NOT CHECKED in the log; no fault

    Nothing that moves anything is sent, and the look never turns a job
    that completed into an error of its own: whatever goes wrong in it is
    said and the job's outcome stands. Globals last until the Duet
    restarts, so the fault does not outlive a power cycle.
    """
    import toolcheck
    try:
        n = d.status().get("current_tool")
        if n not in (None, -1):
            log(f"dock look: the job ended with T{n} still selected, so nothing was dropped off; the drop-off guard "
                "looks before the next print")
            return None
        v = toolcheck.check_dropoff(d, toolcheck.load_config(), tool, out_dir or ".", log,
                                    look=look or toolcheck.look, after_job=True)
    except Exception as e:
        log(f"DOCK NOT CHECKED after the job: the look itself went wrong ({type(e).__name__}: {str(e)[:160]}). "
            f"Whether T{tool} is back in its dock is not known")
        return None
    where = f"frame {os.path.join(out_dir or '.', v['frame'])}" if v.get("frame") else "no frame kept"
    if v["state"] in ("unchecked", "no_frame"):
        log(f"DOCK NOT CHECKED after the job: {v['why']}. Whether T{tool} is back in its dock is not known")
        return v
    if v["state"] == "in_dock":
        log(f"dock look after the job: {v['why']}; {where}")
        return v
    log(f"TOOL NOT IN ITS DOCK: the job has ended and the firmware has no tool selected, but the camera does not "
        f"see T{tool} in its dock: {v['why']}; {where}. It may hang on the head unlocked, stand part-way out of "
        f"its dock, or have fallen. Nothing that moves anything was sent. Look at the machine before anything "
        f"moves and put T{tool} in its dock by hand; then: {TOOL_OK}")
    try:
        d.set_global(toolchanger.TOOL_FAULT_GLOBAL, DOCK_FAULT)
        log(f"global.{toolchanger.TOOL_FAULT_GLOBAL} = {DOCK_FAULT} on the Duet: no print starts until {TOOL_OK}")
    except Exception as e:
        log(f"could not set global.{toolchanger.TOOL_FAULT_GLOBAL} on the Duet ({e}): the next print is NOT held "
            "back by this")
    return v


def arm_tool_check(d, tool, summary, timelapse):
    """Turn the pick-up check on for the print about to start; returns True when the job will wait for an answer.

    The job waits after each pick-up only while global.toolCheck is above 0
    (toolchanger.pickup_check_code), and timelapse.py is what answers, so
    without it the check stays off. It stays off too for a tool that cannot
    be judged (no reference pictures, or the check switched off in
    calib/tool_check.json): the job then runs as it did before the check
    existed. Either way that is said in capitals, before the print. The
    counters start from 0, as the park counters do.
    """
    names = toolchanger
    import toolcheck
    why = ("the file has no pick-up check" if not summary.get("pickup_checks")
           else "timelapse.py answers the check and there is no timelapse" if not timelapse
           else toolcheck.why_unchecked(tool))
    if why:
        if (d.model("global", "d99vn") or {}).get(names.TOOL_CHECK_GLOBAL):
            d.set_global(names.TOOL_CHECK_GLOBAL, 0)
        log(f"WARNING: the pick-up of T{tool} is NOT CHECKED on this print: {why}. If the tool stays in its dock "
            "the job prints on without it")
        return False
    for counter in (names.TOOL_ASK_GLOBAL, names.TOOL_SEEN_GLOBAL, names.TOOL_OK_GLOBAL):
        d.set_global(counter, 0)
    d.set_global(names.TOOL_WANT_GLOBAL, -1)
    d.set_global(names.TOOL_WAIT_GLOBAL, names.TOOL_WAIT_MS)
    d.set_global(names.TOOL_FAULT_GLOBAL, 0)
    d.set_global(names.TOOL_CHECK_GLOBAL, 1)
    log(f"pick-up check on (global.{names.TOOL_CHECK_GLOBAL} = 1): after each of the "
        f"{summary['pickup_checks']} pick-up(s) the job stands at the tool's park until timelapse.py has seen "
        f"T{tool} on the head with the corner camera (at most {names.TOOL_WAIT_MS / 1000:g} s), and stops "
        "itself with the heaters off if it has not")
    return True


def disarm_tool_check(d):
    """After the print: a job started from the Duet's own page later does not wait for an answer nobody gives."""
    try:
        d.set_global(toolchanger.TOOL_CHECK_GLOBAL, 0)
    except Exception as e:
        log(f"could not set global.{toolchanger.TOOL_CHECK_GLOBAL} back to 0 ({e}): a print started without Edwin "
            "would wait for its pick-up to be confirmed and stop; set it to 0 by hand")


def toolchecks_of(timelapse_dir):
    """Where the frames of a print's pick-up checks are kept (toolcheck.FRAMES_DIR)."""
    return os.path.join(timelapse_dir or "", "toolcheck")


def print_job(d, path, tool, port, verify, start, timelapse_dir=None, poll=3.0, job=None, bed_clear=False,
              view=None, frame_dwell=None):
    path, summary = prepared_gcode(path, tool, job)
    log("checked: " + json.dumps(summary))
    fault = tool_fault(d)
    if fault:
        raise SystemExit(fault)
    if start:
        # before the home (refused with a tool selected) and long before the job's opening T-1
        dropoff_guard(d, job)
    st = ensure_homed(d) if start else d.status()
    problems = duet.preflight(st, tool)
    if problems:
        raise SystemExit("preflight:\n  " + "\n  ".join(problems))
    log("park check: " + json.dumps(park_check(d, tool, summary["z"][1])))
    if start and not bed_clear:
        why = bed_pose(d)
        if why:
            log(f"bed check: the picture cannot be compared with the empty-bed reference: {why}; continuing "
                "without it")
        else:
            bed_check(job, view=view)
    elif start:
        bed_check(job, skip=True, view=view)
    log("mesh: " + json.dumps(mesh_check(d, start)))
    name = os.path.basename(path)

    def progress(i, n, s):
        log(f"upload {100 * i // max(n, 1):3d}% ({i}/{n}, {s:.0f} s)")

    up = d.upload(path, port=port, verify=verify, progress=progress)
    log("uploaded: " + json.dumps(up))
    if not start:
        log("not starting (no --yes); the file is on the printer as " + up["remote"])
        return 0
    problems = duet.preflight(d.status(), tool)
    if problems:
        raise SystemExit("preflight before start:\n  " + "\n  ".join(problems))
    if summary["frame_parks"]:
        set_frame_dwell(d, toolchanger.FRAME_DWELL_MS if frame_dwell is None else frame_dwell)
        for counter in (toolchanger.FRAME_AT_GLOBAL, toolchanger.FRAME_LEFT_GLOBAL,    # the parks count up from 0,
                        toolchanger.FRAME_SHOT_GLOBAL, toolchanger.FRAME_MISS_GLOBAL):  # and none is unanswered yet
            d.set_global(counter, 0)
        d.set_global(toolchanger.FRAME_WAIT_GLOBAL, toolchanger.FRAME_WAIT_MS)
        log(f"timelapse park counters: global.{toolchanger.FRAME_AT_GLOBAL}, global.{toolchanger.FRAME_LEFT_GLOBAL}, "
            f"global.{toolchanger.FRAME_SHOT_GLOBAL} and global.{toolchanger.FRAME_MISS_GLOBAL} = 0 on the Duet; "
            f"global.{toolchanger.FRAME_WAIT_GLOBAL} = {toolchanger.FRAME_WAIT_MS} ms")
        if summary.get("frame_park_waits"):
            log(f"the head waits at each of the {summary['frame_parks']} parks until timelapse.py has the picture "
                f"(at most {toolchanger.FRAME_WAIT_MS / 1000:g} s)")
        else:
            log(f"NOTE: this file's {summary['frame_parks']} parks stand for a fixed time and do not wait for the "
                "picture (sliced before the afternoon of 2026-12-06): a picture that comes late can show the head. "
                "Slice the model again for parks that wait")
    # the timelapse first: a print is not started when its timelapse does not run (objwall_tube, 2026-12-06,
    # printed unrecorded because timelapse.py had stopped on a bad option) or its frames are not the print view
    # (spool_holder, the same evening: the camera server had restarted with SymbolicTM's settings)
    proc = (start_timelapse(d.host, timelapse_dir, park=bool(summary["frame_parks"]), view=view)
            if timelapse_dir else None)
    if proc is not None and not timelapse_running(proc):  # stopped, or the camera does not give the print view
        raise SystemExit(f"{timelapse_not_running(proc)}: not starting the "
                         f"print; the file is on the printer as {up['remote']}")
    # the pick-up check, armed only now: timelapse.py, which answers it, is running (recorder_v3p, 2026-12-12,
    # ran four layers with T2 still in its dock)
    armed = arm_tool_check(d, tool, summary, proc is not None)
    try:
        reply = d.start(name)
        log(f"started {name}: {str(reply).strip()[:120]!r}")
        try:
            final = watch(d, poll=poll)
        except BaseException:
            if at_night():
                try:
                    heat_off(d, tool)
                except Exception as e:
                    log(f"could not turn the heaters off: {e}")
            raise
        finally:
            finish_timelapse(proc)
    finally:
        if armed:
            disarm_tool_check(d)
    fault = tool_fault(d)
    if fault:
        log(f"TOOL CHECK FAILED: the job stopped itself after a pick-up, with the heaters off and nothing moved; "
            f"see timelapse.log and {toolchecks_of(timelapse_dir)} for the frame. {fault}")
    p = d.job_progress()
    outcome = job_outcome(final, p)
    heaters = d.model("heat.heaters", "d99vn")
    faults = [i for i, h in enumerate(heaters) if h and h.get("state") == "fault"]
    if faults:
        log(f"heater fault on heater(s) {faults}")
    if outcome != "completed" and final not in ("off", "halted") and at_night():
        heat_off(d, tool)
    # the job's last act was to drop its tool off: is the tool in its dock? (a job that stopped itself after a
    # pick-up has the owner looking at the machine already)
    seen = docked_after(d, tool, job) if outcome == "completed" and not fault else None
    not_docked = bool(seen) and seen["state"] not in ("in_dock", "unchecked", "no_frame")
    log(f"job {p.get('last_file') or name} {outcome}{'; TOOL NOT IN ITS DOCK' if not_docked else ''}; "
        f"printer {final}; link stats {d.stats}")
    if not_docked:
        return 2
    return 0 if outcome == "completed" else 1


def timelapse_dir(option, job):
    """--timelapse with no DIR means <job>/timelapse."""
    if option is None:
        return None
    if option == "auto":
        if job is None:
            job = os.path.join(HERE, "runs")
        return os.path.join(job, "timelapse")
    return option


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("host")
    ap.add_argument("action", choices=("status", "link", "home", "upload", "print", "watch", "delete", "frame-dwell",
                                      "tool-ok", "tool-guard"))
    ap.add_argument("target", nargs="?", help="G-code file, model (with --slice), or job name; "
                                              "for frame-dwell, milliseconds (none: show it)")
    ap.add_argument("--tool", type=int, default=2)
    ap.add_argument("--password", default=os.environ.get("DUET_PASSWORD", ""))
    ap.add_argument("--port", default="auto", help="USB port for uploads: auto, COMn, or none (Wi-Fi rr_upload)")
    ap.add_argument("--verify", choices=("size", "full"), default="size",
                    help="after upload: size check (default) or full download compare")
    ap.add_argument("--slice", action="store_true", help="target is a .scad/.stl/.3mf: render and slice it first")
    ap.add_argument("--ini", action="append", default=[], help="PrusaSlicer profile(s) to --load instead of profiles/")
    ap.add_argument("--center", metavar="X,Y", help="when slicing, centre the part at this bed position (mm)")
    ap.add_argument("--job-dir", help="the job folder (default 3DParts/<name>/)")
    ap.add_argument("--timelapse", nargs="?", const="auto", metavar="DIR",
                    help="run timelapse.py (Jetson camera 1) during the print, into DIR (default <job>/timelapse)")
    ap.add_argument("--view", help="camera 1 settings for the timelapse and the bed picture, instead of "
                                   "cam1_print_view.json (the flood-light view: 15 ms, gain 1, no ring)")
    ap.add_argument("--frame-dwell", type=int, metavar="MS",
                    help=f"how long the head stands at each timelapse park (default {toolchanger.FRAME_DWELL_MS}); "
                         "change it during a print with the frame-dwell action")
    ap.add_argument("--frame-retract", type=float, metavar="MM",
                    help=f"filament drawn back for each timelapse park where the slicer has not retracted "
                         f"(default {toolchanger.FRAME_RETRACT[0]:g}); 0: no retract and no prime. It is written "
                         "into the file when the parks are added, so it needs a fresh slice")
    ap.add_argument("--no-prime-wall", action="store_true",
                    help="with --slice: leave out the priming wall, the narrow wall Edwin adds beside an OpenSCAD "
                         "or STL part to take the first plastic after every timelapse park; the job then parks "
                         "beyond the brush and primes there, not at the back left")
    ap.add_argument("--poll", type=float, default=3.0)
    ap.add_argument("--yes", action="store_true", help="really start the print")
    ap.add_argument("--bed-clear", action="store_true",
                    help="skip the camera check of the bed before starting (you looked, it is clear)")
    a = ap.parse_args(argv)
    if a.frame_retract is not None:
        if not 0 <= a.frame_retract <= 5:
            ap.error("--frame-retract takes 0 to 5 mm")
        toolchanger.FRAME_RETRACT = (a.frame_retract, toolchanger.FRAME_RETRACT[1])  # read when the parks are added

    if a.target and a.action in ("upload", "print"):
        exts = (".scad", ".stl", ".3mf") if a.slice else (f".T{a.tool}.gcode", ".gcode")
        try:
            a.target = part.resolve(a.target, exts, a.tool)
        except part.PartError as e:
            ap.error(str(e))
    if a.target and a.action in ("upload", "print") and (TWO_TOOL_FILE.search(a.target) or is_multi(a.target)):
        # refused before anything is connected or sent: the checks before a two-tool print (both tools'
        # preflight and parks, the new macros on the Duet, both heaters at night) are not built yet
        ap.error(f"{a.target} is a job in two materials: Edwin can slice and check one (part.py slice), "
                 "but cannot upload or print one yet")
    if a.target and a.action == "delete" and "." not in a.target:
        a.target = f"{a.target}.T{a.tool}.gcode"
    job = None
    if a.action in ("upload", "print", "watch") and (a.target or a.job_dir):
        job = part.job_dir(a.target or "job", a.job_dir)
        log(f"job folder {job}, log {open_log(job)}")

    with duet.Duet(a.host, a.password, log=lambda m: log("  " + m)) as d:
        if a.action == "status":
            st = d.status()
            print(json.dumps(st, indent=1))
            for p in duet.preflight(st, a.tool):
                print("PREFLIGHT:", p)
            return 0
        if a.action == "link":
            print(json.dumps(link_test(d), indent=1))
            return 0
        if a.action == "home":
            log(f"homed: {json.dumps(ensure_homed(d)['homed'])}")
            return 0
        if a.action == "tool-ok":
            clear_tool_fault(d)
            return 0
        if a.action == "tool-guard":
            dropoff_guard(d, a.job_dir or os.path.join(part.PARTS_DIR, "tool_guard"))
            return 0
        if a.action == "frame-dwell":
            if a.target is None:
                have = (d.model("global", "d99vn") or {}).get(toolchanger.FRAME_DWELL_GLOBAL)
                print(f"global.{toolchanger.FRAME_DWELL_GLOBAL} = {have}" if have is not None else
                      f"global.{toolchanger.FRAME_DWELL_GLOBAL} is not set: a job dwells for the number in its file")
                return 0
            try:
                set_frame_dwell(d, int(a.target))
            except ValueError:
                ap.error(f"frame-dwell takes milliseconds, not {a.target!r}")
            return 0
        if a.action == "watch":
            proc = (start_timelapse(a.host, timelapse_dir(a.timelapse, job),
                                    park=bool(job_frame_park(job, a.target, a.tool)), view=a.view)
                    if a.timelapse else None)
            if proc is not None and not timelapse_running(proc):  # the print is running already: said, not stopped
                log(f"WARNING: {timelapse_not_running(proc)}: this print is NOT being recorded")
            try:
                final = watch(d, poll=a.poll)
            finally:
                finish_timelapse(proc)
            log(f"printer {final}; link stats {d.stats}")
            return 0
        if a.action == "delete":
            log(f"removed {d.delete_upload(a.target)} files")
            return 0
        if not a.target:
            ap.error(f"{a.action} needs a file")
        path = slice_model(a.target, a.ini, a.tool, a.center, job=job, wall=not a.no_prime_wall) if a.slice else a.target
        if a.action == "upload":
            path, summary = prepared_gcode(path, a.tool, job)
            log("checked: " + json.dumps(summary))
            up = d.upload(path, port=a.port, verify=a.verify,
                          progress=lambda i, n, s: log(f"upload {100 * i // max(n, 1):3d}% ({i}/{n}, {s:.0f} s)"))
            log("uploaded: " + json.dumps(up))
            return 0
        return print_job(d, path, a.tool, a.port, a.verify, a.yes, timelapse_dir(a.timelapse, job), a.poll, job,
                         bed_clear=a.bed_clear, view=a.view, frame_dwell=a.frame_dwell)


if __name__ == "__main__":
    sys.exit(main())
