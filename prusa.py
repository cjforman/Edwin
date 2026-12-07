"""PrusaSlicer profiles and projects for the E3D ToolChanger.

PrusaSlicer configs (``.ini`` presets, and ``Metadata/Slic3r_PE.config`` inside
a ``.3mf``) are ``key = value`` lines; the 3MF copy prefixes each with ``; ``.
G-code values keep their newlines escaped as ``\\n``.
"""
import os
import re
import shutil
import subprocess
import tempfile
import zipfile

import toolchanger

PRUSA = r"C:\Program Files\Prusa3D\PrusaSlicer\prusa-slicer-console.exe"
PROJECT_CONFIG = "Metadata/Slic3r_PE.config"

# Either one segfaults prusa-slicer-console 2.9 on load (the GUI is fine).
CLI_CRASH_KEYS = ("bed_temperature_extruder", "wipe_tower_extruder")


def toolchanger_gcode(tool):
    """Start/end G-code: drop off the camera, heat and pick ``tool``, wipe it on the brush, print, park it."""
    start = "\n".join([
        "T-1 ; drop off whatever is on the carriage (camera T0)",
        "M190 S[first_layer_bed_temperature] ; bed",
        f"G10 P{tool} S[first_layer_temperature] R[first_layer_temperature] ; preheat T{tool} in its dock",
        "G28 ; home all axes, no tool attached",
        f"T{tool} ; pick up the print tool",
        f"M116 P{tool} ; wait for T{tool}",
        *toolchanger.brush_wipe(),
        toolchanger.MESH_LOAD,
        "G1 Z5 F5000 ; lift nozzle",
    ])
    end = "\n".join([
        "G91",
        "G1 Z5 F600 ; lift clear of the part",
        "G90",
        f"G10 P{tool} S0 R0 ; T{tool} heater off before the park",
        "T-1 ; park the print tool (tfree moves the bed to SafeZ only if it is closer: see agent.park_check)",
        "M140 S0 ; bed off",
        "M84 ; disable motors",
    ])
    return {
        "start_gcode": start.replace("\n", "\\n") + "\\n",
        "end_gcode": end.replace("\n", "\\n") + "\\n",
        "autoemit_temperature_commands": "0",
    }


def patch(text, overrides=None, drop=(), prefix=""):
    """Set/replace ``overrides`` and remove ``drop`` keys in a config text."""
    overrides = dict(overrides or {})
    out = []
    for line in text.splitlines():
        m = re.match(re.escape(prefix) + r"(\w+) = ", line)
        key = m.group(1) if m else None
        if key in drop:
            continue
        if key in overrides:
            line = f"{prefix}{key} = {overrides.pop(key)}"
        out.append(line)
    out += [f"{prefix}{k} = {v}" for k, v in overrides.items()]
    return "\n".join(out) + "\n"


def patch_ini(src, dst, overrides=None, drop=()):
    with open(src, encoding="utf-8") as f:
        text = patch(f.read(), overrides, drop)
    with open(dst, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def patch_project(src, dst, overrides=None, drop=()):
    """Copy a .3mf, rewriting its embedded slicer config."""
    tmp = dst + ".tmp"
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == PROJECT_CONFIG:
                data = patch(data.decode("utf-8"), overrides, drop, prefix="; ").encode("utf-8")
            zout.writestr(item, data)
    os.replace(tmp, dst)


def project_config(path):
    with zipfile.ZipFile(path) as z:
        text = z.read(PROJECT_CONFIG).decode("utf-8")
    return dict(re.findall(r"^; (\w+) = (.*)$", text, re.M))


def read_stl(path):
    """(vertices, faces) of an ASCII or binary STL, the vertices merged (to a micron) and the faces indices into them."""
    import struct
    with open(path, "rb") as f:
        data = f.read()
    if data[:5] == b"solid" and b"facet" in data[:400]:
        pts = [tuple(float(v) for v in m) for m in re.findall(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)", data)]
        tris = [pts[i:i + 3] for i in range(0, len(pts) - 2, 3)]
    else:
        n = struct.unpack_from("<I", data, 80)[0]
        tris = []
        for i in range(n):
            v = struct.unpack_from("<12f", data, 84 + 50 * i)
            tris.append([v[3:6], v[6:9], v[9:12]])
    index, vertices, faces = {}, [], []
    for tri in tris:
        face = []
        for p in tri:
            key = tuple(round(c, 6) for c in p)
            if key not in index:
                index[key] = len(vertices)
                vertices.append(key)
            face.append(index[key])
        faces.append(face)
    return vertices, faces


_CONTENT_TYPES = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                  '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
                  ' <Default Extension="rels" '
                  'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
                  ' <Default Extension="model" '
                  'ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n'
                  '</Types>\n')
_RELS = ('<?xml version="1.0" encoding="UTF-8"?>\n'
         '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
         ' <Relationship Target="/3D/3dmodel.model" Id="rel-1" '
         'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n'
         '</Relationships>\n')


def _xml(s):
    return str(s).replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")


def write_project(path, objects):
    """Write a 3MF the console slicer accepts, with an extruder for every volume.

    ``objects`` is ``[(object name, [(volume name, extruder, vertices, faces), ...]), ...]``: the vertices
    already in bed coordinates (slice with ``--dont-arrange``), ``extruder`` the slicer's 1-based number
    (with the three-extruder profile of multi_profile, 2 prints as T1 and 3 as T2). The console has no
    option that gives a file an extruder; the per-volume ``extruder`` key in
    ``Metadata/Slic3r_PE_model.config`` is the one route (probed 2026-12-06, PrusaSlicer 2.9.2). Each
    object is one mesh, its volumes runs of its triangles.
    """
    model = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<model unit="millimeter" xml:lang="en-US" '
             'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
             'xmlns:slic3rpe="http://schemas.slic3r.org/3mf/2017/06">',
             ' <metadata name="slic3rpe:Version3mf">1</metadata>',
             ' <resources>']
    config = ['<?xml version="1.0" encoding="UTF-8"?>', '<config>']
    build = []
    for oid, (name, volumes) in enumerate(objects, 1):
        vs, ts, ranges = [], [], []
        for vname, extruder, verts, faces in volumes:
            base, first = len(vs), len(ts)
            vs += [tuple(v) for v in verts]
            ts += [[a + base, b + base, c + base] for a, b, c in faces]
            ranges.append((vname, extruder, first, len(ts) - 1))
        model += [f'  <object id="{oid}" type="model">', '   <mesh>', '    <vertices>']
        model += [f'     <vertex x="{x:.6f}" y="{y:.6f}" z="{z:.6f}"/>' for x, y, z in vs]
        model += ['    </vertices>', '    <triangles>']
        model += [f'     <triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in ts]
        model += ['    </triangles>', '   </mesh>', '  </object>']
        build.append(f'  <item objectid="{oid}" transform="1 0 0 0 1 0 0 0 1 0 0 0" printable="1"/>')
        config += [f' <object id="{oid}" instances_count="1">',
                   f'  <metadata type="object" key="name" value="{_xml(name)}"/>']
        for vname, extruder, first, last in ranges:
            config += [f'  <volume firstid="{first}" lastid="{last}">',
                       f'   <metadata type="volume" key="name" value="{_xml(vname)}"/>',
                       '   <metadata type="volume" key="volume_type" value="ModelPart"/>',
                       '   <metadata type="volume" key="matrix" value="1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"/>',
                       f'   <metadata type="volume" key="extruder" value="{int(extruder)}"/>',
                       '  </volume>']
        config.append(' </object>')
    model += [' </resources>', ' <build>'] + build + [' </build>', '</model>']
    config.append('</config>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", _CONTENT_TYPES)
        z.writestr("_rels/.rels", _RELS)
        z.writestr("3D/3dmodel.model", "\n".join(model) + "\n")
        z.writestr("Metadata/Slic3r_PE_model.config", "\n".join(config) + "\n")
    return path


TOOLCHANGE_MARK = "; edwin_toolchange"    # the first line of every tool change the slicer writes (multi_toolchanger_gcode)


def multi_order(tools):
    """The print tools of a two-tool job in the order of their slicer extruders: the tool marked ``"first"``
    (profiles/tools.json) leads, then by number. The slicer starts the first layer with the lowest-numbered
    extruder in use, and that one prints the skirt and the brim, so the order decides which material goes
    down first on the plate (the PLA: owner, 2026-12-06)."""
    return sorted((int(t) for t in tools), key=lambda t: (not tools[t].get("first", False), t))


def multi_extruder(tools, tool):
    """The slicer's 1-based extruder number for ``tool``. Extruder 1 is the camera's slot and is never used."""
    return multi_order(tools).index(int(tool)) + 2


def _slots_are_tools(tools):
    """Whether the slicer's extruder n is tool T(n-1) for every print tool, so that its T lines are right as written."""
    return all(multi_extruder(tools, t) - 1 == t for t in tools)


def multi_real_tools(text, tools):
    """The sliced G-code with the slicer's extruder numbers in its tool changes turned into tool numbers.

    The slicer writes ``T<n>`` with its own 0-based extruder number, and takes over if the template tries to
    map it (it then adds a T line of its own). So where multi_order puts the tools in another order than
    their numbers, the template marks each change ``slot=<n>``, and this rewrites the mark to ``next=<tool>``
    and the T line after it to that tool. A file with no ``slot=`` marks comes back unchanged."""
    tool_of = {multi_extruder(tools, t) - 1: int(t) for t in tools}
    out, pending = [], None
    for line in text.splitlines():
        m = re.match(re.escape(TOOLCHANGE_MARK) + r" slot=(-?\d+)(.*)$", line)
        code = line.split(";", 1)[0].strip()
        if m:
            pending = int(m.group(1))
            if pending not in tool_of:
                raise ValueError(f"a tool change to slicer extruder {pending + 1}, which is no print tool")
            line = f"{TOOLCHANGE_MARK} next={tool_of[pending]}{m.group(2)}"
        elif pending is not None and code:
            if code != f"T{pending}":
                raise ValueError(f"'{code}' follows a tool-change mark where 'T{pending}' was expected")
            line, pending = f"T{tool_of[pending]}" + line[len(code):], None
        out.append(line)
    return "\n".join(out) + "\n"


def multi_toolchanger_gcode(tools, bed):
    """Start, tool-change and end G-code for a job in two tools, as config overrides (cf. toolchanger_gcode).

    ``tools`` is ``{tool number: {"standby": C, ...}}``; ``bed`` the one bed temperature, C. The job sets
    every temperature once, at the start: each tool's active temperature (the slicer's first-layer figure)
    and standby, and the tools to standby so that the one waiting in its dock is warm for its turn (a tool
    never selected does not heat). The start ends with G28 and no T: the slicer then writes the
    tool-change block for the first tool. A tool change is a line Edwin can find and the T line, and no
    more: multitool.prepare_multi writes the rest out where a test can see it (the fan speed is not
    available to the slicer's template).
    """
    ts = sorted(int(t) for t in tools)
    start = ["T-1 ; drop off whatever is on the carriage (camera T0)",
             f"M190 S{bed:g} ; bed, one figure for both materials"]
    start += [f"G10 P{t} S{{first_layer_temperature[{multi_extruder(tools, t) - 1}]}} R{float(tools[t]['standby']):g} "
              f"; T{t}: printing and standby temperatures, set once for the job" for t in ts]
    start += [f"M568 P{t} A1 ; T{t} to standby: warm in its dock until its turn" for t in ts]
    start.append("G28 ; home all axes, no tool attached")
    key = "next" if _slots_are_tools(tools) else "slot"    # slot: to be renumbered by multi_real_tools
    change = [f"{TOOLCHANGE_MARK} {key}=[next_extruder] layer=[layer_num] z=[layer_z]",
              "T[next_extruder]"]
    end = ["G91", "G1 Z5 F600 ; lift clear of the part", "G90"]
    end += [f"G10 P{t} S0 R0 ; T{t} heater off" for t in ts]
    end += ["T-1 ; park the print tool", "M140 S0 ; bed off", "M84 ; disable motors"]

    def g(lines):
        return "\\n".join(lines) + "\\n"
    return {"start_gcode": g(start), "toolchange_gcode": g(change), "end_gcode": g(end),
            "autoemit_temperature_commands": "0"}


PROFILES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "profiles")


def read_ini(path):
    """The ``key = value`` lines of a preset, as a dict (comments left out)."""
    with open(path, encoding="utf-8") as f:
        return dict(m.groups() for m in (re.match(r"^(\w+) = ?(.*)$", ln.rstrip("\n")) for ln in f) if m)


def _numeric(v):
    return v == "nil" or re.fullmatch(r"-?\d*\.?\d+%?", v) is not None


def multi_profile(tools, bed, filament_inis, printer_ini=None):
    """Every override a job in two tools needs on top of printer.ini, print.ini and filament.ini.

    Three extruders: the first is the camera's slot and is never used; the others are the print tools in
    multi_order (the tool marked "first" in the lower slot, so that it prints first on the plate).
    ``filament_inis`` is ``{tool: preset path}``. Every filament key whose value differs between the
    tools' presets becomes a list, one entry an extruder (the camera's slot takes the PLA tool's values as
    filler); numbers are comma separated, strings semicolon separated. One bed temperature for all.
    Absolute E: the priming towers are moved to the front of each turn (multitool.tower_first), which
    needs it. The tool-change retract equals each filament's own retract, so that every prime in the file
    is that filament's own and the blocks between retracts can change places. No wipe tower, no ooze
    prevention; supports and their interface with the PLA tool.
    """
    ts = sorted(int(t) for t in tools)
    presets = {t: read_ini(filament_inis[t]) for t in ts}
    printer = read_ini(printer_ini or os.path.join(PROFILES, "printer.ini"))
    pla = next((t for t in reversed(ts) if presets[t].get("filament_type") == "PLA"), ts[-1])
    slots = [presets[pla]] + [presets[t] for t in multi_order(tools)]    # the camera's slot takes PLA's as filler
    cfg = {}
    for key in sorted(set().union(*presets.values())):
        values = [p.get(key, "") for p in slots]
        if len({presets[t].get(key, "") for t in ts}) > 1:
            cfg[key] = ("," if all(_numeric(v) for v in values) else ";").join(values)

    def retract(p):
        v = p.get("filament_retract_length", "nil")
        return v if v != "nil" else printer.get("retract_length", "0").split(",")[0]
    nozzle = printer.get("nozzle_diameter", "0.4").split(",")[0]
    colours = [p.get("filament_colour", "#808080") for p in slots]
    n = len(slots)
    cfg.update({
        "nozzle_diameter": ",".join([nozzle] * n),
        "extruder_offset": ",".join(["0x0"] * n),
        "extruder_colour": ";".join(colours),
        "filament_colour": ";".join(colours),
        "gcode_label_objects": "octoprint",
        "use_relative_e_distances": "0",
        "retract_length_toolchange": ",".join(["0"] + [retract(p) for p in slots[1:]]),
        "bed_temperature": ",".join([f"{bed:g}"] * n),
        "first_layer_bed_temperature": ",".join([f"{bed:g}"] * n),
        "wipe_tower": "0",
        "ooze_prevention": "0",
        "support_material_extruder": str(multi_extruder(tools, pla)),
        "support_material_interface_extruder": str(multi_extruder(tools, pla)),
    })
    cfg.update(multi_toolchanger_gcode(tools, bed))
    bad = [k for k in cfg if k in CLI_CRASH_KEYS]
    if bad:
        raise ValueError(f"{bad}: the console slicer crashes on these")
    return cfg


def write_ini(path, overrides):
    """Write ``overrides`` as a preset the slicer can --load after the others."""
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("".join(f"{k} = {v}\n" for k, v in overrides.items()))
    return path


def slice_model(model, gcode_out, loads=(), overrides=None, flags=()):
    """Slice an STL or 3MF with prusa-slicer-console; returns the G-code path.
    ``flags`` are options without a value, such as "dont-arrange"."""
    cmd = [PRUSA] + [f"--{f}" for f in flags]
    for ini in loads:
        cmd += ["--load", ini]
    for k, v in (overrides or {}).items():
        cmd += [f"--{k.replace('_', '-')}", str(v)]
    cmd += ["--export-gcode", "-o", gcode_out, model]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0 or not os.path.exists(gcode_out):
        raise RuntimeError(f"PrusaSlicer failed ({r.returncode}): {r.stdout[-500:]} {r.stderr[-500:]}")
    return gcode_out
