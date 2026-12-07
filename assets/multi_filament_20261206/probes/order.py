"""Per layer, the order of tools and labelled objects."""
import re, sys
layer, runs, out = 0, [], []
for line in open(sys.argv[1], encoding="utf-8"):
    line = line.rstrip()
    if line.startswith(";LAYER_CHANGE"):
        out.append((layer, runs)); layer, runs = layer + 1, []
    elif re.fullmatch(r"T-?\d+", line.split(";")[0].strip() or "x"):
        runs.append("[" + line.split(";")[0].strip() + "]")
    elif line.startswith("; printing object"):
        runs.append(line.split()[3])
    elif line.startswith(";TYPE:Wipe tower") and (not runs or runs[-1] != "TOWER"):
        runs.append("TOWER")
out.append((layer, runs))
for layer, runs in out[:int(sys.argv[2]) if len(sys.argv) > 2 else 6]:
    print(layer, " ".join(runs))
