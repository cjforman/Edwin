import re, sys
for path in sys.argv[1:]:
    tower = False; x = y = None; lo = [1e9, 1e9]; hi = [-1e9, -1e9]
    layer = 0
    for line in open(path, encoding="utf-8"):
        if line.startswith(';LAYER_CHANGE'): layer += 1
        if line.startswith(";TYPE:"): tower = "Wipe tower" in line
        code = line.split(";", 1)[0].strip()
        if code[:3] in ("G1 ", "G0 "):
            w = dict((k, float(v)) for k, v in re.findall(r"([XYZEF])(-?\d*\.?\d+)", code))
            x, y = w.get("X", x), w.get("Y", y)
            if tower and layer > 1 and "E" in w and w["E"] > 0 and ("X" in w or "Y" in w):
                lo = [min(lo[0], x), min(lo[1], y)]; hi = [max(hi[0], x), max(hi[1], y)]
    print(path, "tower X %.1f..%.1f Y %.1f..%.1f" % (lo[0], hi[0], lo[1], hi[1]))
