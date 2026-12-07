"""Per layer: the order of (tool, where) runs in a sliced file. where: wall_pla, wall_tpu, tower, part."""
import re, sys
text = open(sys.argv[1], encoding="utf-8").read()
def where(x, y):
    if 92 <= x <= 101.7 and 114 <= y <= 137: return "wall_pla"
    if 74 <= x <= 83.7 and 114 <= y <= 137: return "wall_tpu"
    if x < 108 or x > 192 or y < 76 or y > 124: return "other"
    return "part_pla_side" if x < 150 else "part_tpu_side"
tool, layer, runs, x, y = None, 0, [], None, None
rel = False
out = []
for line in text.splitlines():
    if line.startswith(";LAYER_CHANGE"):
        if runs: out.append((layer, runs))
        layer, runs = layer + 1, []
        continue
    code = line.split(";", 1)[0].strip()
    if not code: continue
    m = re.fullmatch(r"T(-?\d+)", code.split()[0])
    if m:
        tool = int(m.group(1)); runs.append(f"[T{tool}]"); continue
    if code.split()[0] in ("G1", "G0"):
        w = dict((k, float(v)) for k, v in re.findall(r"([XYZEF])(-?\d*\.?\d+)", code))
        x, y = w.get("X", x), w.get("Y", y)
        if "E" in w and ("X" in w or "Y" in w) and x is not None:
            tag = f"T{tool}:{where(x, y)}"
            if not runs or runs[-1] != tag: runs.append(tag)
if runs: out.append((layer, runs))
for layer, runs in out[:int(sys.argv[2]) if len(sys.argv) > 2 else 6]:
    print(layer, " ".join(runs))
