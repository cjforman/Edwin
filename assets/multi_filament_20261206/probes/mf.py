"""Scratch probe (not Edwin code): two STL bodies -> a PrusaSlicer-style 3MF with one extruder per volume,
plus a multi-extruder config, sliced with prusa-slicer-console. Nothing here talks to a printer.

  python mf.py OUT_STEM [--wall] [--tower] [--rel] [--ooze] [--idle] [--interlock] [--objects]
"""
import os
import re
import struct
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
EDWIN = "D:/Source/Edwin"
PRUSA = r"C:\Program Files\Prusa3D\PrusaSlicer\prusa-slicer-console.exe"


def read_stl(path):
    """(vertices, triangles) of an ASCII or binary STL, vertices merged."""
    with open(path, "rb") as f:
        data = f.read()
    tris = []
    if data[:5] == b"solid" and b"facet" in data[:400]:
        nums = re.findall(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)", data)
        pts = [tuple(float(v) for v in n) for n in nums]
        tris = [pts[i:i + 3] for i in range(0, len(pts), 3)]
    else:
        n = struct.unpack_from("<I", data, 80)[0]
        for i in range(n):
            v = struct.unpack_from("<12f", data, 84 + 50 * i)
            tris.append([v[3:6], v[6:9], v[9:12]])
    index, verts, faces = {}, [], []
    for t in tris:
        face = []
        for p in t:
            key = tuple(round(c, 6) for c in p)
            if key not in index:
                index[key] = len(verts)
                verts.append(key)
            face.append(index[key])
        faces.append(face)
    return verts, faces


def box(lo, hi):
    (x0, y0, z0), (x1, y1, z1) = lo, hi
    v = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    f = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5),
         (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    return v, [list(t) for t in f]


CONTENT_TYPES = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                 '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
                 ' <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
                 ' <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n'
                 '</Types>\n')
RELS = ('<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
        ' <Relationship Target="/3D/3dmodel.model" Id="rel-1" '
        'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n'
        '</Relationships>\n')


TOWER_XML = None


def write_3mf(path, objects):
    """objects: [(name, [(volume name, extruder, verts, faces), ...]), ...], all in bed coordinates."""
    model = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<model unit="millimeter" xml:lang="en-US" '
             'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
             'xmlns:slic3rpe="http://schemas.slic3r.org/3mf/2017/06">',
             ' <metadata name="slic3rpe:Version3mf">1</metadata>',
             ' <resources>']
    config = ['<?xml version="1.0" encoding="UTF-8"?>', '<config>']
    build = []
    for oid, (name, volumes) in enumerate(objects, 1):
        model.append(f'  <object id="{oid}" type="model">')
        model.append('   <mesh>')
        vs, ts, ranges = [], [], []
        for vname, extruder, verts, faces in volumes:
            base, first = len(vs), len(ts)
            vs += verts
            ts += [[a + base, b + base, c + base] for a, b, c in faces]
            ranges.append((vname, extruder, first, len(ts) - 1))
        model.append('    <vertices>')
        model += [f'     <vertex x="{x:.6f}" y="{y:.6f}" z="{z:.6f}"/>' for x, y, z in vs]
        model.append('    </vertices>')
        model.append('    <triangles>')
        model += [f'     <triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in ts]
        model.append('    </triangles>')
        model.append('   </mesh>')
        model.append('  </object>')
        build.append(f'  <item objectid="{oid}" transform="1 0 0 0 1 0 0 0 1 0 0 0" printable="1"/>')
        config.append(f' <object id="{oid}" instances_count="1">')
        config.append(f'  <metadata type="object" key="name" value="{name}"/>')
        for vname, extruder, first, last in ranges:
            config.append(f'  <volume firstid="{first}" lastid="{last}">')
            config.append(f'   <metadata type="volume" key="name" value="{vname}"/>')
            config.append('   <metadata type="volume" key="volume_type" value="ModelPart"/>')
            config.append('   <metadata type="volume" key="matrix" value="1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"/>')
            config.append(f'   <metadata type="volume" key="extruder" value="{extruder}"/>')
            config.append('  </volume>')
        config.append(' </object>')
    model.append(' </resources>')
    model.append(' <build>')
    model += build
    model.append(' </build>')
    model.append('</model>')
    config.append('</config>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CONTENT_TYPES)
        z.writestr("_rels/.rels", RELS)
        z.writestr("3D/3dmodel.model", "\n".join(model) + "\n")
        z.writestr("Metadata/Slic3r_PE_model.config", "\n".join(config) + "\n")
        if TOWER_XML:
            z.writestr("Metadata/Prusa_Slicer_wipe_tower_information.xml", TOWER_XML)


def g(lines):
    return "\\n".join(lines) + "\\n"


def multi_ini(path, flags):
    """Overrides on top of Edwin's three presets: three extruders (T0 camera unused, T1 TPU, T2 PLA+)."""
    start = [
        "T-1 ; drop off whatever is on the carriage (camera T0)",
        "M190 S[first_layer_bed_temperature] ; bed",
        "G10 P1 S{first_layer_temperature[1]} R{first_layer_temperature[1] - 40} ; T1 in its dock",
        "G10 P2 S{first_layer_temperature[2]} R{first_layer_temperature[2] - 40} ; T2 in its dock",
        "G28 ; home all axes, no tool attached",
        "T[initial_tool] ; pick up the first print tool",
        "G10 P[initial_tool] S{first_layer_temperature[initial_tool]} R{first_layer_temperature[initial_tool] - 40}",
        "M116 P[initial_tool] ; wait for it",
        "; EDWIN brush wipe here",
        "G29 S1 ; height map, after the tool change",
        "G1 Z5 F5000 ; lift nozzle",
    ]
    change = [
        "; EDWIN toolchange T[previous_extruder] -> T[next_extruder] at layer [layer_num] z [layer_z]",
        "T[next_extruder]",
        "G10 P[next_extruder] S{temperature[next_extruder]} R{temperature[next_extruder] - 40} ; tpre1 sets its own",
        "M116 P[next_extruder]",
        "G29 S1 ; height map, after the tool change",
    ]
    end = [
        "G91", "G1 Z5 F600 ; lift clear of the part", "G90",
        "G10 P1 S0 R0", "G10 P2 S0 R0",
        "T-1 ; park the print tool", "M140 S0 ; bed off", "M84 ; disable motors",
    ]
    cfg = {
        "nozzle_diameter": "0.4,0.4,0.4",
        "extruder_offset": "0x0,0x0,0x0",
        "extruder_colour": "#808080;#404040;#FF8000",
        "filament_colour": "#808080;#404040;#FF8000",
        "filament_type": "PLA;FLEX;PLA",
        "temperature": "215,230,215",
        "first_layer_temperature": "215,230,220",
        "bed_temperature": "60,50,60",
        "first_layer_bed_temperature": "60,50,60",
        "filament_density": "1.24,1.21,1.24",
        "filament_max_volumetric_speed": "0,2.5,0",
        "filament_retract_length": "0.5,0.8,0.5",
        "min_fan_speed": "35,20,35",
        "max_fan_speed": "100,50,100",
        "retract_length_toolchange": "0,0,0",
        "start_gcode": g(start),
        "toolchange_gcode": g(change),
        "end_gcode": g(end),
        "autoemit_temperature_commands": "0",
    }
    if "--rel" in flags:
        cfg["use_relative_e_distances"] = "1"
    if "--ooze" in flags:
        cfg["ooze_prevention"] = "1"
        cfg["standby_temperature_delta"] = "-40"
    if "--idle" in flags:
        cfg["idle_temperature"] = "nil,180,170"
    if "--tower" in flags:
        cfg.update({"wipe_tower": "1", "wipe_tower_width": "20", "wipe_tower_brim_width": "3",
                    "support_material_extruder": "0", "support_material_interface_extruder": "0"})
        if "--noprime" in flags:
            cfg["single_extruder_multi_material_priming"] = "0"
    cfg["gcode_label_objects"] = "octoprint"
    cfg.update(kv.split("=", 1) for kv in os.environ.get("MF_EXTRA", "").split(";") if "=" in kv)
    if "--rtc" in flags:
        cfg["retract_length_toolchange"] = "1,1,1"
        cfg["bed_temperature"] = "55,55,55"
        cfg["first_layer_bed_temperature"] = "55,55,55"
    if "--interlock" in flags:
        cfg["interlocking_beam"] = "1"
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("".join(f"{k} = {v}\n" for k, v in cfg.items()))


def main():
    stem, flags = sys.argv[1], sys.argv[2:]
    shift = (150.0, 90.0, 0.0)    # the joint line at X150, the part across Y90..110
    bodies = []
    for name, extruder in (("pla", 3), ("tpu", 2)):    # slicer extruder 3 -> "T2", 2 -> "T1"
        verts, faces = read_stl(os.path.join(HERE, f"coupon.{name}.stl"))
        bodies.append((name, extruder, [(x + shift[0], y + shift[1], z + shift[2]) for x, y, z in verts], faces))
    if "--base" in flags:    # a PLA slab under the TPU body: the first layers are PLA only
        name, extruder, verts, faces = bodies[1]
        bodies[1] = (name, extruder, [(x, y, z + 1.15) for x, y, z in verts], faces)
        v, f = box((150.0, 90.0, 0.0), (180.0, 110.0, 1.15))
        bodies.append(("pla_base", 3, v, f))
    pos = next((f.split("=")[1] for f in flags if f.startswith("--towerpos=")), None)
    if pos:
        global TOWER_XML
        tx, ty = pos.split(",")
        TOWER_XML = ('<?xml version="1.0" encoding="UTF-8"?>' + chr(10) + '<wipe_tower_information bed_idx="0" '
                     f'position_x="{tx}" position_y="{ty}" rotation_deg="0"/>' + chr(10))
    tall = max(v[2] for b in bodies for v in b[2])
    objects = []
    if "--wall" in flags:    # one priming wall per tool, each its own object, towards the back left, FIRST in the model
        pos = next((f.split("=")[1] for f in flags if f.startswith("--wallpos=")), "96,78,118")
        xp, xt, y0 = (float(v) for v in pos.split(","))
        for name, extruder, x in (("wall_pla", 3, xp), ("wall_tpu", 2, xt)):
            v1, f1 = box((x, y0, 0.0), (x + 1.67, y0 + 15.0, tall))
            v2, f2 = box((x - 3.0, y0 - 3.0, 0.0), (x + 4.67, y0 + 18.0, 0.75))
            objects.append((name, [(name, extruder, v1, f1), (name + "_foot", extruder, v2, f2)]))
    if "--objects" in flags:
        objects += [(b[0], [b]) for b in bodies]
    else:
        objects.append(("coupon", bodies))
    if "--wall-last" in flags:
        objects = objects[2:] + objects[:2]
    if "--wall-volumes" in flags:
        objects = [("coupon", [v for _, vols in objects for v in vols])]
    out3mf = os.path.join(HERE, stem + ".3mf")
    write_3mf(out3mf, objects)
    ini = os.path.join(HERE, stem + ".multi.ini")
    multi_ini(ini, flags)
    gcode = os.path.join(HERE, stem + ".gcode")
    if os.path.exists(gcode):
        os.remove(gcode)
    cmd = [PRUSA, "--dont-arrange"]
    for p in (f"{EDWIN}/profiles/printer.ini", f"{EDWIN}/profiles/print.ini", f"{EDWIN}/profiles/filament.ini", ini):
        cmd += ["--load", p]
    cmd += ["--export-gcode", "-o", gcode, out3mf]
    r = subprocess.run(cmd, capture_output=True, text=True)
    print("exit", r.returncode, "gcode", os.path.exists(gcode))
    print((r.stdout or "")[-1500:])
    print((r.stderr or "")[-1500:])


if __name__ == "__main__":
    main()
