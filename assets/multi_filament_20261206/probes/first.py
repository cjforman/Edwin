"""For each layer change and each tool change: where the first extruding move lands (wall / tower / part)."""
import re, sys
path, xp, xt, y0 = sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4])
def where(x, y):
    for name, wx in (("wall_pla", xp), ("wall_tpu", xt)):
        if wx - 3.6 <= x <= wx + 5.3 and y0 - 3.6 <= y <= y0 + 18.6: return name
    if 108 <= x <= 192 and 76 <= y <= 124: return "part"
    return "other"
tool, layer, wait, x, y = None, 0, None, None, None
tower = False
res = {}
for line in open(path, encoding="utf-8"):
    line = line.rstrip()
    if line.startswith(";LAYER_CHANGE"): layer += 1; wait = "layer"; continue
    if line.startswith(";TYPE:"): tower = "Wipe tower" in line
    code = line.split(";", 1)[0].strip()
    if not code: continue
    m = re.fullmatch(r"T(-?\d+)", code.split()[0])
    if m: tool = int(m.group(1)); wait = "tool"; continue
    if code.split()[0] in ("G1", "G0"):
        w = dict((k, float(v)) for k, v in re.findall(r"([XYZEF])(-?\d*\.?\d+)", code))
        x0, y0_ = x, y
        x, y = w.get("X", x), w.get("Y", y)
        if wait and "E" in w and ("X" in w or "Y" in w) and x0 is not None:
            if layer > 1:
                key = (wait, f"T{tool}", "tower" if tower else where(x0, y0_))
                res[key] = res.get(key, 0) + 1
            wait = None
for k in sorted(res): print(k, res[k])
