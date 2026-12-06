"""One step of the park experiment: send G-code lines, wait until idle, report where the head is, take a picture.

  python step.py SCRATCH NAME [--home] [--no-picture] ["GCODE" ...]
"""
import json
import os
import sys
import time

sys.path.insert(0, "D:/Source/Edwin")
import bed  # noqa: E402
import duet  # noqa: E402

HOST = "192.168.1.14"


def where(d):
    st = d.status()
    axes = d.model("move.axes", "d99vn")
    pos = {a["letter"]: (a.get("machinePosition"), a.get("userPosition")) for a in axes if a}
    heat = [(round(h.get("current", 0), 1), h.get("active"), h.get("state")) for h in d.model("heat.heaters", "d99vn") if h]
    return {"status": st["status"], "tool": st["current_tool"], "homed": st["homed"],
            "machine_user": pos, "heaters": heat}


def main():
    scratch, name, rest = sys.argv[1], sys.argv[2], sys.argv[3:]
    home = "--home" in rest
    picture = "--no-picture" not in rest
    codes = [c for c in rest if not c.startswith("--")]
    with duet.Duet(HOST, log=lambda m: print("  " + m, flush=True)) as d:
        if home:
            print("homed:", d.home(), flush=True)
        for c in codes:
            reply = d.gcode(c, wait_reply=1.5)
            if not d.wait_idle(timeout=180, poll=1.0):
                print("NOT IDLE after", c, flush=True)
            time.sleep(0.5)
            print(f"   reply: {str(reply).strip()!r}", flush=True)
        print(json.dumps(where(d)), flush=True)
    if picture:
        out = os.path.join(scratch, f"park_{name}.jpg")
        print("picture:", bed.snapshot(out, view_path=os.path.join(scratch, "cam1_flood_view.json")), flush=True)


if __name__ == "__main__":
    main()
