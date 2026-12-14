"""Tool cycle test of 2026-12-13: pick a tool up and drop it off N times, cold, and judge each with the corner camera.

    python cycle_test.py OUT_DIR TOOL N [FIRST]

Asked for by the owner after T2 fell from its dock: "pick up and drop off each tool ten times, and count how
many fail", with: no temperature set; T1 not homed from its wipe position (the Y home there drags its fan
along the belt), so the head is moved in X before T1's drop-off; the mill not started.

Before the first cycle the printer must be idle, homed, with no tool selected; the bare head goes to where the
tool's drop-off ends (the tool's dock column, Y150) and the camera must see the tool in its dock.

Each cycle:
  T<n>            the pick-up (tpre<n>.g, tpost<n>.g)
  look            toolcheck.judge_frame: "with_tool" is a pass. "empty" (the tool is still in its dock: a
                  missed pick-up) is a FAIL: T-1 P0 is sent, never T-1, and the test goes on. Anything else
                  STOPS the test: nothing more is sent.
  G53 G1 X150     T1 only: away from the wipe before the drop-off's Y home
  T-1             the drop-off (tfree<n>.g)
  look            toolcheck.judge_dropoff: "in_dock" is a pass. Anything else is a FAIL and STOPS the test:
                  the tool may hang on the head or have fallen, and nothing may move until someone has looked.

Every command sent is printed and appended to OUT_DIR/commands.log; every cycle is a line of
OUT_DIR/results.jsonl; every frame is kept in OUT_DIR. The camera server's own settings go back at the end.
"""
import json
import os
import sys
import time

import cv2

sys.path.insert(0, r"D:\Source\Edwin")
import duet  # noqa: E402
import jetson_cam  # noqa: E402
import toolcheck  # noqa: E402

HOST = "192.168.1.14"
out, tool, n = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
first = int(sys.argv[4]) if len(sys.argv) > 4 else 1
os.makedirs(out, exist_ok=True)
LOG = os.path.join(out, "commands.log")
RESULTS = os.path.join(out, "results.jsonl")
DOCK_X = {0: -10.5, 1: 75.0, 2: 212.5, 3: 304.5}       # where tfree<n>.g ends, at Y150 (machine)
T1_CLEAR_X = 150.0                                      # T1: away from the wipe before the drop-off homes Y


def say(msg):
    line = time.strftime("%H:%M:%S ") + msg
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


d = duet.Duet(HOST)
d.connect()
cam = None
with open(toolcheck.CAM_BASE) as f:
    BASE = json.load(f)
cfg = toolcheck.load_config()
FULL = dict(BASE, **dict(toolcheck.FULL_VIEW, **(cfg.get("view") or {})))


def machine():
    st = d.model("state", "d2vn")
    axes = d.model("move.axes", "d99vn")
    pos = {a["letter"]: a.get("machinePosition") for a in axes if a}
    homed = {a["letter"]: a.get("homed") for a in axes if a}
    return st.get("status"), st.get("currentTool"), pos, homed, axes


def wait_idle(timeout=300):
    t0, quiet = time.time(), 0
    time.sleep(1.0)
    while time.time() - t0 < timeout:
        if d.status_word() == "idle":
            quiet += 1
            if quiet >= 3:
                return True
        else:
            quiet = 0
        time.sleep(0.5)
    return False


def gcode(code):
    if d.status_word() != "idle":
        raise SystemExit(f"STOPPED: the printer is '{d.status_word()}', not idle: {code!r} not sent")
    say(f"SENT {code}")
    t0 = time.time()
    reply = d.gcode(code, wait_reply=1.0)
    if not wait_idle():
        raise SystemExit(f"STOPPED: the printer did not come back to idle after {code!r}")
    reply = (reply or "") + (d._request("/rr_reply") or "")
    if reply.strip():
        say(f"   reply: {reply.strip()[:300]}")
    return round(time.time() - t0, 1), reply.strip()


def look(tag):
    global cam
    if cam is None:
        cam = jetson_cam.JetsonCam()
        got = cam.set_view(FULL, wait_s=120.0, say=say, downscale=2)
        say(f"camera: whole-sensor view in force after {got['tries']} tr{'y' if got['tries'] == 1 else 'ies'}, "
            f"frames {got['size'][0]}x{got['size'][1]}")
    time.sleep(toolcheck.SETTLE_S)
    _, img = cam.grab(downscale=2)
    if (img.shape[1], img.shape[0]) != (1632, 1232):
        raise SystemExit(f"STOPPED: the frame is {img.shape[1]}x{img.shape[0]}, not 1632x1232")
    name = f"{time.strftime('%H%M%S')}_{tag}.jpg"
    cv2.imwrite(os.path.join(out, name), img, [cv2.IMWRITE_JPEG_QUALITY, 92])
    return name, img


def corr(details):
    return {k: [vote, round(a, 2), round(b, 2)] for k, (vote, a, b) in details.items()}


def record(rec):
    with open(RESULTS, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")


def stop(rec, why):
    rec["stopped"] = why
    record(rec)
    raise SystemExit(f"STOPPED at T{tool} cycle {rec['cycle']}: {why}. Nothing more is sent")


passes = fails = 0
try:
    status, fw, pos, homed, axes = machine()
    say(f"T{tool}, cycles {first} to {first + n - 1}: printer {status}, firmware tool {fw}, machine {pos}, homed {homed}")
    if status != "idle" or fw not in (None, -1) or not all(homed.get(a) for a in "XYZC"):
        raise SystemExit("STOPPED before the first cycle: the printer must be idle, homed in X, Y, Z and C, with no "
                         "tool selected")
    if not toolcheck.checked(cfg, tool):
        raise SystemExit(f"STOPPED before the first cycle: {toolcheck.why_unchecked(tool, cfg)}")
    park = toolcheck.tool_cfg(cfg, tool)["park"]
    gcode(f"G53 G1 X{DOCK_X[tool]:g} Y150 F6000")       # the bare head to where this tool's drop-off ends
    name, img = look(f"T{tool}_before")
    parked = toolcheck.at_park(d.model("move.axes", "d99vn"), park)[0]
    state, det = toolcheck.judge_dropoff(cfg, tool, img, parked)
    say(f"before: T{tool} reads {state} {corr(det)}; frame {name}")
    if state != "in_dock":
        raise SystemExit(f"STOPPED before the first cycle: the camera does not see T{tool} in its dock")
    for i in range(first, first + n):
        rec = {"tool": tool, "cycle": i, "time": time.strftime("%Y-%m-%d %H:%M:%S")}
        rec["pick_s"], rec["pick_reply"] = gcode(f"T{tool}")
        name, img = look(f"T{tool}_c{i:02d}_pick")
        _, fw, pos, _, axes = machine()
        state, det = toolcheck.judge_frame(cfg, tool, img)
        rec.update(pick_frame=name, pick=state, pick_corr=corr(det), pick_head=[pos.get("X"), pos.get("Y")],
                   pick_firmware=fw)
        say(f"cycle {i} pick-up: {state} {rec['pick_corr']}; head X{pos.get('X')} Y{pos.get('Y')}, firmware tool "
            f"{fw}; frame {name}")
        if fw != tool:
            stop(rec, f"after T{tool} the firmware has tool {fw}")
        if state == "empty":            # the tool is still in its dock: never T-1 (the locked pin would be driven into it)
            fails += 1
            rec["result"] = "FAIL: pick-up missed, the tool is still in its dock"
            gcode("T-1 P0")
            if machine()[1] not in (None, -1):
                stop(rec, "T-1 P0 was sent and the firmware still has a tool selected")
            record(rec)
            say(f"cycle {i}: FAIL (pick-up missed); T-1 P0 sent, the firmware has no tool; going on")
            continue
        if state != "with_tool":
            fails += 1
            rec["result"] = "FAIL: the camera cannot say the tool is on the head"
            stop(rec, "the tool is neither clearly on the head nor clearly in its dock after the pick-up")
        if tool == 1:
            rec["clear_s"], _ = gcode(f"G53 G1 X{T1_CLEAR_X:g} F6000")
        rec["drop_s"], rec["drop_reply"] = gcode("T-1")
        name, img = look(f"T{tool}_c{i:02d}_drop")
        _, fw, pos, homed, axes = machine()
        parked = toolcheck.at_park(axes, park)[0]
        state, det = toolcheck.judge_dropoff(cfg, tool, img, parked)
        rec.update(drop_frame=name, drop=state, drop_corr=corr(det), drop_head=[pos.get("X"), pos.get("Y")],
                   drop_firmware=fw, drop_homed=homed)
        say(f"cycle {i} drop-off: {state} {rec['drop_corr']}; head X{pos.get('X')} Y{pos.get('Y')}, firmware tool "
            f"{fw}; frame {name}")
        if state != "in_dock" or fw not in (None, -1):
            fails += 1
            rec["result"] = "FAIL: the tool is not seen in its dock after the drop-off"
            stop(rec, f"after the drop-off the camera reads '{state}' and the firmware has tool {fw}")
        passes += 1
        rec["result"] = "pass"
        record(rec)
        say(f"cycle {i}: pass ({passes} passed, {fails} failed so far)")
    say(f"T{tool}: done, {passes} passed, {fails} failed of {n}")
finally:
    say(f"T{tool}: {passes} passed, {fails} failed when this run ended")
    try:
        if cam is not None:
            cam.update(BASE)
            say("camera: the server's own settings sent back")
            cam.close()
    except Exception as e:
        say(f"camera: the server's own settings could not be put back ({e})")
    d.disconnect()
