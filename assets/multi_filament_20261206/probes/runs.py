"""Scratch probe (not Edwin code): can each tool's priming tower be moved to the front of that tool's run?

  python runs.py PATH x_pla x_tpu y0

A layer is cut at the tool-change line (T<n>) into runs, and each run at the slicer's retracts into blocks.
For every run after the first layer this says: which blocks print on which tower or on the part, whether the
tower's block stands alone (retract + G92 E0 at its end, or last in the layer), and how long each prime is.
"""
import re
import sys

path, xp, xt, y0 = sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4])
WALL = {2: ("wall_pla", xp), 1: ("wall_tpu", xt)}


def where(x, y):
    for name, wx in WALL.values():
        if wx - 3.6 <= x <= wx + 5.3 and y0 - 3.6 <= y <= y0 + 18.6:
            return name
    return "part"


lines = open(path, encoding="utf-8").read().splitlines()
tool, layer = None, 0
x = y = None
e = 0.0
runs = []          # (layer, tool, [blocks]); a block: dict(kinds=set, prime=mm, closed=bool, g92=bool)
cur_run, cur = None, None


def new_block():
    return {"on": set(), "prime": None, "closed": False, "g92": False, "moves": 0}


def close_run():
    global cur_run, cur
    if cur_run is not None:
        if cur and (cur["moves"] or cur["prime"] is not None):
            cur_run[2].append(cur)
        runs.append(cur_run)
    cur_run, cur = None, None


started = False
for i, line in enumerate(lines):
    if line.startswith(";LAYER_CHANGE"):
        close_run()
        layer += 1
        started = False
        continue
    code = line.split(";", 1)[0].strip()
    if not code:
        continue
    cmd = code.split()[0]
    if re.fullmatch(r"T-?\d+", cmd):
        close_run()
        tool = int(cmd[1:])
        if layer:
            cur_run, cur = (layer, tool, []), new_block()
            e = 0.0
        continue
    if cmd == "G92":
        m = re.search(r"E(-?\d*\.?\d+)", code)
        if m:
            e = float(m.group(1))
            if cur_run and cur_run[2] and not cur["moves"] and cur["prime"] is None:
                cur_run[2][-1]["g92"] = True
        continue
    if cmd not in ("G1", "G0"):
        continue
    w = dict((k, float(v)) for k, v in re.findall(r"([XYZEF])(-?\d*\.?\d+)", code))
    if layer and not started and "Z" in w and "E" not in w:
        started = True
        if cur_run is None:
            cur_run, cur = (layer, tool, []), new_block()
        continue
    x0, y0_ = x, y
    x, y = w.get("X", x), w.get("Y", y)
    if "E" not in w:
        continue
    de = w["E"] - e
    e = w["E"]
    if cur_run is None:
        continue
    if "X" in w or "Y" in w:
        if de > 0:
            cur["on"].add(where(x0, y0_))
            cur["on"].add(where(x, y))
            cur["moves"] += 1
    elif de < 0:
        cur["closed"] = True
        cur["retract"] = -de
        cur_run[2].append(cur)
        cur = new_block()
    elif de > 0:
        cur["prime"] = de
close_run()

tally = {}
shown = 0
for layer, tool, blocks in runs:
    if layer < 2 or tool not in WALL:
        continue
    blocks = [b for b in blocks if b["moves"]]
    own = WALL[tool][0]
    names = ["+".join(sorted(b["on"])) for b in blocks]
    towers = [b for b in blocks if b["on"] == {own}]
    mixed = [n for n in names if "+" in n]
    other = [n for n in names if n.startswith("wall") and n != own]
    last = blocks[-1] if blocks else None
    key = (f"T{tool}",
           f"own tower blocks {len(towers)}",
           "tower last" if last is not None and last["on"] == {own} else "tower not last",
           "mixed" if mixed else "no mixed",
           "other tower!" if other else "",
           "all closed+g92" if all(b["closed"] and b["g92"] for b in blocks[:-1]) else "an open block inside",
           "last closed" if last is not None and last["closed"] else "last open (retract is after the next line)")
    tally[key] = tally.get(key, 0) + 1
    primes = tuple(round(b["prime"], 3) if b["prime"] is not None else None for b in blocks)
    pk = (f"T{tool}", "primes", primes[:1], "then", tuple(sorted(set(primes[1:]))))
    tally[pk] = tally.get(pk, 0) + 1
    if shown < 4:
        shown += 1
        print("layer", layer, f"T{tool}", list(zip(names, primes)))
for k in sorted(tally, key=str):
    print(tally[k], k)
print("runs", len([r for r in runs if r[0] >= 2]), "layers", layer)
