"""Motion check of the guarded homex.g and homec.g, 2026-12-12. No tool on the carriage.

  python check_homex_homec.py

Needs: printer idle, no tool on the carriage, Z homed and no further away than 100.
1. G90, G53 G1 Z100 F1200: the bed down to 100.
2. G28 X (homex.g, which runs homey.g first): the bed must stay at 100 the whole time.
3. G28 C (homec.g): the bed must stay at 100 the whole time.
4. G53 G1 Z<where it was> F1200: the bed back where it was found.
Every command sent is printed. Z is read about four times a second while each one runs.
"""
import sys
import time

sys.path.insert(0, "D:/Source/Edwin")
import duet  # noqa: E402


def axes(d):
    return {a["letter"]: (a["machinePosition"], a["homed"]) for a in d.model("move.axes", "d99vn")}


def run(d, code, limit=90.0):
    """Send ``code``, watch Z until the printer is idle again; return (lowest Z seen, highest Z seen)."""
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
    return min(seen), max(seen)


d = duet.Duet("192.168.1.14")
d.connect()
try:
    st = d.model("state", "d99vn")
    a = axes(d)
    print("before:", st.get("status"), "tool", st.get("currentTool"), a)
    if st.get("status") != "idle" or st.get("currentTool") != -1:
        raise SystemExit("not idle with an empty carriage: nothing sent")
    z0, z_homed = a["Z"]
    if not z_homed or z0 > 100:
        raise SystemExit("Z is not homed, or the bed is further away than 100: nothing sent")
    for name in ("homex.g", "homey.g", "homec.g"):
        if duet.PARK_GUARD.encode() not in d.download("0:/sys/" + name):
            raise SystemExit(f"{name} on the Duet is not the guarded one: nothing sent")

    run(d, "G90")
    run(d, "G53 G1 Z100 F1200")
    a = axes(d)
    print("after lowering:", a)
    if a["Z"][0] != 100:
        raise SystemExit("the bed is not at 100: stopped before the homes")

    lo, hi = run(d, "G28 X")
    a = axes(d)
    print("after the X home:", a)
    ok_x = lo == 100 and hi == 100 and a["Z"][0] == 100 and a["X"][1] and a["Y"][1]
    print("X HOME", "PASS" if ok_x else "FAIL", f"(Z seen {lo} to {hi}, ends at {a['Z'][0]}; X homed {a['X'][1]}, Y homed {a['Y'][1]})")
    if not ok_x:
        raise SystemExit("stopped after the X home; the bed is left where it is")

    lo, hi = run(d, "G28 C")
    a = axes(d)
    print("after the coupler home:", a)
    ok_c = lo == 100 and hi == 100 and a["Z"][0] == 100 and a["C"][1]
    print("COUPLER HOME", "PASS" if ok_c else "FAIL", f"(Z seen {lo} to {hi}, ends at {a['Z'][0]}; C homed {a['C'][1]})")
    if not ok_c:
        raise SystemExit("stopped after the coupler home; the bed is left where it is")

    run(d, f"G53 G1 Z{z0:g} F1200")
    print("end:", d.status_word(), "tool", d.model("state.currentTool", ""), axes(d))
finally:
    d.disconnect()
