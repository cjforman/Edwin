"""The pick-up rehearsal of 2026-12-13: send G-code lines one at a time and look with the corner camera.

    python rehearse.py OUT_DIR STEP [STEP ...]

STEP is one of
    g=<G-code>          send it (the printer must be idle), wait until the printer is idle again, print the reply
    look=<tag>[,<tool>] one frame of the whole sensor at downscale 2, saved as OUT_DIR/<n>_<tag>.png; with a tool,
                        judged by Edwin's check as it stands (toolcheck.judge_frame), whatever "enabled" says
    state               the firmware's tool, the axes, the endstops and the heaters
    restore             put the camera server's own settings back (SymbolicTM's)
Every command sent is printed and appended to OUT_DIR/commands.log. Nothing heats: no temperature is set here.
"""
import json
import os
import sys
import time

import cv2

sys.path.insert(0, r"D:\Source\Edwin")
import duet
import jetson_cam
import toolcheck
import numpy as np

R = 6
LAST = {"verdict": None}


def _grey(im):
    return cv2.cvtColor(im, cv2.COLOR_BGR2GRAY).astype(np.float32)


def _ncc(a, b, m):
    a, b = a[m], b[m]
    a, b = a - a.mean(), b - b.mean()
    return float((a * b).sum() / (np.sqrt((a * a).sum() * (b * b).sum()) + 1e-6))


def corr_verdict(cfg, tool, img, min_corr=0.5, margin=0.3):
    """Candidate judge: correlation with each reference on the 15 % of the window where they differ most."""
    t = toolcheck.tool_cfg(cfg, tool)
    E, T = (_grey(r) for r in toolcheck.load_refs(cfg, tool))
    x, y, w, h = [int(v) // 2 for v in t["window"]]
    d = cv2.GaussianBlur(np.abs(E - T), (0, 0), 3)
    mask = d > np.percentile(d, 85)
    cr = _grey(img)[y - R:y + h + R, x - R:x + w + R]
    ce = max(_ncc(cr[R + sy:R + sy + h, R + sx:R + sx + w], E, mask) for sy in range(-R, R + 1) for sx in range(-R, R + 1))
    ct = max(_ncc(cr[R + sy:R + sy + h, R + sx:R + sx + w], T, mask) for sy in range(-R, R + 1) for sx in range(-R, R + 1))
    v = "with_tool" if ct >= min_corr and ct - ce >= margin else "empty" if ce >= min_corr and ce - ct >= margin else "uncertain"
    return v, ce, ct

HOST = "192.168.1.14"
out = sys.argv[1]
os.makedirs(out, exist_ok=True)
LOG = os.path.join(out, "commands.log")


def say(msg):
    line = time.strftime("%H:%M:%S ") + msg
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def n_frames():
    return len([f for f in os.listdir(out) if f.endswith(".png")])


d = duet.Duet(HOST)
d.connect()
cam = None
with open(r"D:\Source\Edwin\imagingParams_symbolictm.json") as f:
    BASE = json.load(f)
FULL = dict(BASE, **toolcheck.FULL_VIEW)


def state():
    st = d.model("state", "d2vn")
    axes = d.model("move.axes", "d99vn")
    pos = {a["letter"]: a.get("machinePosition") for a in axes if a}
    homed = {a["letter"]: a.get("homed") for a in axes if a}
    ends = d.model("sensors.endstops", "d99vn")
    heat = [(h or {}).get("state") for h in d.model("heat.heaters", "d99vn")]
    cur = [(h or {}).get("current") for h in d.model("heat.heaters", "d99vn")]
    say(f"state: {st.get('status')}, tool {st.get('currentTool')}, machine {pos}, homed {homed}, "
        f"endstops {[(e or {}).get('triggered') for e in ends]}, heaters {heat} at {cur}")
    return st, pos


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
        raise SystemExit(f"the printer is '{d.status_word()}', not idle: {code!r} not sent")
    say(f"SENT {code}")
    reply = d.gcode(code, wait_reply=1.0)
    if not wait_idle():
        raise SystemExit(f"the printer did not come back to idle after {code!r}")
    reply = (reply or "") + (d._request("/rr_reply") or "")
    if reply.strip():
        say(f"   reply: {reply.strip()[:300]}")


def look(tag, tool=None):
    global cam
    if cam is None:
        cam = jetson_cam.JetsonCam()
        got = cam.set_view(FULL, wait_s=120.0, say=say, downscale=2)
        say(f"camera: whole-sensor view in force after {got['tries']} tr{'y' if got['tries'] == 1 else 'ies'}, "
            f"frames {got['size'][0]}x{got['size'][1]}")
    time.sleep(1.5)
    name, img = cam.grab(downscale=2)
    if (img.shape[1], img.shape[0]) != (1632, 1232):
        raise SystemExit(f"the frame is {img.shape[1]}x{img.shape[0]}, not 1632x1232")
    st, pos = state()
    p = os.path.join(out, f"{n_frames():03d}_{tag}.png")
    cv2.imwrite(p, img)
    msg = f"frame {os.path.basename(p)} with the head at X{pos.get('X')} Y{pos.get('Y')} Z{pos.get('Z')}, firmware tool {st.get('currentTool')}"
    if tool is not None:
        cfg = toolcheck.load_config()
        cfg["enabled"] = True
        if toolcheck.checked(cfg, tool):
            s, det = toolcheck.judge_frame(cfg, tool, img)
            msg += f"; Edwin's check as committed for T{tool}: {s} " + "; ".join(
                f"({k}: {v}, to head_empty {de:.1f}, to head_with_tool {dt:.1f})" for k, (v, de, dt) in det.items())
            v2, ce, ct = corr_verdict(cfg, tool, img)
            LAST["verdict"] = v2
            msg += f"; BY CORRELATION: {v2} (with head_empty {ce:+.2f}, with head_with_tool {ct:+.2f})"
        else:
            msg += f"; no references for T{tool}"
    say(msg)


try:
    for step in sys.argv[2:]:
        if step.startswith("g="):
            gcode(step[2:])
        elif step.startswith("look="):
            a = step[5:].split(",")
            look(a[0], int(a[1]) if len(a) > 1 else None)
        elif step.startswith("need="):
            if LAST["verdict"] != step[5:]:
                raise SystemExit(f"STOPPED: the camera says '{LAST['verdict']}', and '{step[5:]}' is needed before the next command; nothing more sent")
            say(f"the camera says '{LAST['verdict']}': going on")
        elif step == "state":
            state()
        elif step == "restore":
            if cam is None:
                cam = jetson_cam.JetsonCam()
            got = cam.set_view(BASE, wait_s=120.0, say=say)
            say(f"camera: the server's own settings are back, frames {got['size'][0]}x{got['size'][1]}")
        else:
            raise SystemExit(f"unknown step {step!r}")
finally:
    d.disconnect()
