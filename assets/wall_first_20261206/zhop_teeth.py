"""Scratch: teeth_collars sliced with Z-hop (retract_lift 0.4) from the walled STL already rendered; no printer.

  python zhop_teeth.py slice    slice into scratchpad/zhop_teeth/raw_marked.gcode
  python zhop_teeth.py check    wall_first, frame_parks and check on it
"""
import collections
import os
import sys

sys.path.insert(0, "D:/Source/Edwin")
import prusa  # noqa: E402
import toolchanger  # noqa: E402

S = os.path.dirname(os.path.abspath(__file__))
D = os.path.join(S, "zhop_teeth")
J = "D:/Source/Orthodontic/print/teeth_collars"
RAW = os.path.join(D, "raw_marked.gcode")
os.makedirs(D, exist_ok=True)

if sys.argv[1] == "slice":
    out = prusa.slice_model(os.path.join(S, "teeth_final", "teeth_collars.walled.stl"), os.path.join(D, "raw.gcode"),
                            loads=[J + "/teeth_collars.T2.printer.ini", J + "/print_no_support.ini",
                                   "D:/Source/Edwin/profiles/filament.ini"],
                            overrides={"retract_lift": 0.4}, flags=("dont-arrange",))
    mark = [ln for ln in open(os.path.join(S, "teeth_final", "teeth_collars.T2.gcode"), encoding="utf-8")
            if ln.startswith(toolchanger.PRIME_WALL_MARK)][-1]
    text = open(out, encoding="utf-8").read().rstrip("\n") + "\n" + mark
    open(RAW, "w", encoding="utf-8", newline="\n").write(text)
    print("sliced", RAW, mark.strip())


def heights(text):
    """mm of filament laid down at each Z."""
    per = collections.Counter()
    e = z = None
    for line in text.splitlines():
        code = line.split(";", 1)[0].strip()
        if not code or code.split()[0] not in ("G1", "G92"):
            continue
        w = toolchanger._words(code[len(code.split()[0]):])
        if code.startswith("G92"):
            e = w.get("E", e)
            continue
        z = w.get("Z", z)
        if "E" in w:
            if ("X" in w or "Y" in w) and e is not None and w["E"] > e:
                per[z] += w["E"] - e
            e = w["E"]
    return per


raw = open(RAW, encoding="utf-8").read()
lines = raw.splitlines()
lc = [i for i, ln in enumerate(lines) if ln.startswith(";LAYER_CHANGE")] + [len(lines)]
zmoves = [sum(1 for ln in lines[a:b] if ln.startswith("G1") and " Z" in ln.split(";")[0]) for a, b in zip(lc, lc[1:])]
print("layers", len(lc) - 1, "Z moves per layer: min", min(zmoves), "max", max(zmoves))
print("as sliced, off the wall:", toolchanger.prime_wall_first(raw))
if sys.argv[1] == "check":
    try:
        fixed = toolchanger.wall_first(raw)
    except ValueError as e:
        print("ValueError:", e)
        sys.exit(0)
    open(os.path.join(D, "wall_first.gcode"), "w", encoding="utf-8", newline="\n").write(fixed)
    a, b = toolchanger._filament(raw), toolchanger._filament(fixed)
    print("filament", round(a[0], 3), a[1], "->", round(b[0], 3), b[1], "faults", b[2][:3])
    ha, hb = heights(raw), heights(fixed)
    print("filament at each height the same:", set(ha) == set(hb) and all(abs(ha[k] - hb[k]) < 1e-3 for k in ha),
          "heights", len(ha))
    print("wall_first, off the wall:", toolchanger.prime_wall_first(fixed), "edwin lines", fixed.count("; edwin:"))
    parked = toolchanger.frame_parks(fixed)
    open(os.path.join(D, "parked.gcode"), "w", encoding="utf-8", newline="\n").write(parked)
    problems, summary = toolchanger.check(parked, 2)
    print("parks", summary["frame_parks"], "signals", toolchanger.frame_signal_count(parked), "back to where it was:",
          parked.count("timelapse: back to where it was"), "own retracts:", parked.count("retract before the trip"))
    print("check problems", problems, "off the wall", summary["prime_wall_not_first"])
