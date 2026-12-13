"""Scratch: read the tool-change macros and the tools' offsets from the Duet. Read only: sends no G-code.

  python read_macros.py OUT_DIR
"""
import json
import os
import sys

sys.path.insert(0, "D:/Source/Edwin")
import duet  # noqa: E402

out = sys.argv[1]
os.makedirs(out, exist_ok=True)
d = duet.Duet("192.168.1.14")
d.connect()
try:
    st = d.model("state", "d99vn")
    print("state:", {k: st.get(k) for k in ("status", "currentTool", "nextTool", "previousTool")})
    z = d.model("move.axes[2]", "d99vn")
    print("Z axis:", {k: z.get(k) for k in ("min", "max", "machinePosition", "userPosition", "homed")})
    for t in d.model("tools", "d99vn"):
        if t:
            print(f"tool {t.get('number')}: name {t.get('name')!r} offsets {t.get('offsets')}")
    print("limits enforced (move.limitAxes):", d.model("move.limitAxes", ""))
    print("SafeZ:", (d.model("global", "d99vn") or {}).get("SafeZ"))
    for n in (0, 1, 2, 3):
        for kind in ("tpre", "tpost", "tfree"):
            name = f"{kind}{n}.g"
            info = d.fileinfo(f"0:/sys/{name}")
            if info.get("err") != 0:
                print(name, "not on the card")
                continue
            data = d.download(f"0:/sys/{name}")
            with open(os.path.join(out, name), "wb") as f:
                f.write(data)
            print(name, len(data), "bytes, last modified", info.get("lastModified"))
finally:
    d.disconnect()
print(json.dumps(d.stats))
