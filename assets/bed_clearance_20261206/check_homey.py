"""Motion check of the guarded homey.g, 2026-12-12. The bed only ever moves down.

  python check_homey.py

Needs: printer idle, no tool on the carriage, Z not homed and taken for 0 (just switched on).
1. G28 Y from cold: the bed must go down to SafeZ (65) and Y must home.
2. G90, G53 G1 H2 Z100 F1200: the bed 35 mm further down.
3. G28 Y: the bed must stay at 100 the whole time (the old homey.g raised it to 65).
Every command sent is printed. Z is read about four times a second while each one runs.
"""
import sys
import time

sys.path.insert(0, "D:/Source/Edwin")
import duet  # noqa: E402


def axes(d):
    return {a["letter"]: (a["machinePosition"], a["homed"]) for a in d.model("move.axes", "d99vn")}


def run(d, code, limit=60.0):
    """Send ``code``, watch Z until the printer is idle again; return (reply, lowest Z seen, highest Z seen)."""
    print(f"SENT: {code}")
    reply = d.gcode(code, wait_reply=0.2)
    t0, seen, quiet = time.time(), [], 0
    while time.time() - t0 < limit:
        seen.append(d.model("move.axes[2].machinePosition", ""))
        quiet = quiet + 1 if d.status_word() == "idle" else 0
        if quiet >= 4 and time.time() - t0 > 1.5:
            break
        time.sleep(0.2)
    else:
        raise SystemExit(f"printer not idle {limit} s after {code}: stopped here, nothing more sent")
    more = d._request("/rr_reply")
    text = " | ".join(str(x).strip() for x in (reply, more) if str(x).strip())
    print(f"  took {time.time() - t0:.1f} s, Z seen {min(seen)} to {max(seen)} in {len(seen)} reads, reply: {text or '(none)'}")
    return text, min(seen), max(seen)


d = duet.Duet("192.168.1.14")
d.connect()
try:
    st = d.model("state", "d99vn")
    a = axes(d)
    print("before:", st.get("status"), "tool", st.get("currentTool"), a)
    if st.get("status") != "idle" or st.get("currentTool") != -1:
        raise SystemExit("not idle with an empty carriage: nothing sent")
    if a["Z"] != (0, False):
        raise SystemExit("Z is not the just-switched-on 0, unhomed: nothing sent")
    if duet.PARK_GUARD.encode() not in d.download("0:/sys/homey.g"):
        raise SystemExit("homey.g on the Duet is not the guarded one: nothing sent")
    safe = d.model("global.SafeZ", "")

    _, lo, hi = run(d, "G28 Y")
    a = axes(d)
    print("after the cold Y home:", a)
    cold = a["Z"][0] == safe and a["Y"][1]
    print("PART 1", "PASS" if cold else "FAIL", f"(bed went to {a['Z'][0]}, wanted {safe}; Y homed {a['Y'][1]})")
    if not cold:
        raise SystemExit("stopped after part 1")

    run(d, "G90")
    run(d, "G53 G1 H2 Z100 F1200")
    a = axes(d)
    print("after lowering:", a)
    if a["Z"][0] != 100:
        raise SystemExit("the bed is not at 100: stopped before part 2")

    _, lo, hi = run(d, "G28 Y")
    a = axes(d)
    print("after the second Y home:", a)
    stayed = lo == 100 and hi == 100 and a["Z"][0] == 100 and a["Y"][1]
    print("PART 2", "PASS" if stayed else "FAIL", f"(Z seen {lo} to {hi} during the home, ends at {a['Z'][0]}; Y homed {a['Y'][1]})")
    print("end:", d.status_word(), "tool", d.model("state.currentTool", ""))
finally:
    d.disconnect()
