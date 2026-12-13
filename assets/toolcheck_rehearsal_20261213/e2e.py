"""End to end on the printer, cold: a job asks after a pick-up, timelapse.py looks and answers, the job goes on or stops.

    python e2e.py pass|miss OUT_DIR [--tool N]

pass: the job picks T<n> up (the firmware's own T<n>), asks, and on "on the head" docks it again (T-1).
miss: the job only drives the EMPTY head to T<n>'s park (a pick-up that did not happen, with nothing rammed and the
      firmware's tool left at -1), asks, and must stop itself there: heaters off, global.toolFault set, nothing moved.
Neither job sets a temperature or extrudes. The check block is Edwin's own (toolchanger.pickup_check_code), the answer
comes from timelapse.py started as agent.py starts it, and the globals are set as agent.arm_tool_check sets them.
"""
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, r"D:\Source\Edwin")
import duet
import toolchanger
import toolcheck

HOST = "192.168.1.14"
kind, out = sys.argv[1], sys.argv[2]
tool = int(sys.argv[sys.argv.index("--tool") + 1]) if "--tool" in sys.argv else 2
os.makedirs(out, exist_ok=True)
LOG = os.path.join(out, "e2e.log")


def say(msg):
    line = time.strftime("%H:%M:%S ") + msg
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


cfg = toolcheck.load_config()
park = toolcheck.tool_cfg(cfg, tool)["park"]
if not toolcheck.checked(cfg, tool):
    raise SystemExit(f"T{tool} is not checked: {toolcheck.why_unchecked(tool, cfg)}")
check = toolchanger.pickup_check_code(tool, first=True)
if kind == "pass":
    lines = ["; Edwin pick-up check rehearsal, PASS: no heating, no extrusion", "G90", f"T{tool}"] + check + [
        "G4 S2", "T-1 ; the camera has said the tool is on the head", "M400"]
elif kind == "miss":
    lines = ["; Edwin pick-up check rehearsal, MISS: the empty head at the park, no heating, no extrusion", "G90",
             f"G53 G1 X{park[0]:g} Y{park[1]:g} F6000 ; a pick-up that did not happen"] + check + [
        "G53 G1 X150 Y100 F6000 ; must never run: the job has stopped itself", "M400"]
else:
    raise SystemExit("pass or miss")
name = f"edwin_toolcheck_{kind}_T{tool}.gcode"
path = os.path.join(out, name)
with open(path, "w", encoding="utf-8", newline="\n") as f:
    f.write("\n".join(lines) + "\n")
say(f"job {name}:")
for ln in lines:
    say("    " + ln)

d = duet.Duet(HOST, log=lambda m: say("  " + m))
d.connect()
st = d.status()
say(f"before: {st['status']}, tool {st['current_tool']}, homed {st['homed']}")
if st["status"] != "idle" or st["current_tool"] not in (None, -1):
    raise SystemExit("the printer must be idle with no tool selected")
say(f"uploaded: {json.dumps(d.upload(path, name))}")
for n in (toolchanger.TOOL_ASK_GLOBAL, toolchanger.TOOL_SEEN_GLOBAL, toolchanger.TOOL_OK_GLOBAL):
    d.set_global(n, 0)
d.set_global(toolchanger.TOOL_WANT_GLOBAL, -1)
d.set_global(toolchanger.TOOL_WAIT_GLOBAL, toolchanger.TOOL_WAIT_MS)
d.set_global(toolchanger.TOOL_FAULT_GLOBAL, 0)
d.set_global(toolchanger.TOOL_CHECK_GLOBAL, 1)
tl = os.path.join(out, "timelapse")
os.makedirs(tl, exist_ok=True)
ready = os.path.join(tl, "view_ready.json")
if os.path.exists(ready):
    os.remove(ready)
cmd = [sys.executable, r"D:\Source\Edwin\timelapse.py", HOST, tl, "--park"]
say("timelapse: " + " ".join(cmd))
proc = subprocess.Popen(cmd, stdout=open(os.path.join(out, "timelapse_stdout.txt"), "a"), stderr=subprocess.STDOUT)
t0 = time.time()
while not os.path.exists(ready):
    if proc.poll() is not None or time.time() - t0 > 150:
        d.set_global(toolchanger.TOOL_CHECK_GLOBAL, 0)
        raise SystemExit("the timelapse did not show the print view: job not started")
    time.sleep(1)
say(f"timelapse: the print view is in force after {time.time() - t0:.0f} s")
try:
    say("start: " + str(d.start(name)).strip()[:200])
    t0, last = time.time(), None
    while time.time() - t0 < 400:
        s = d.status_word()
        g = d.model("global", "d99vn") or {}
        now = (s, g.get("toolAsk"), g.get("toolSeen"), g.get("toolOk"), g.get("toolFault"))
        if now != last:
            say(f"  status {s}: toolAsk {g.get('toolAsk')}, toolSeen {g.get('toolSeen')}, toolOk {g.get('toolOk')}, "
                f"toolFault {g.get('toolFault')}, toolWant {g.get('toolWant')}")
            last = now
        r = d._request("/rr_reply")
        if r and r.strip():
            say("  DUET SAYS: " + r.strip()[:400])
        if s == "idle" and time.time() - t0 > 5:
            break
        time.sleep(1.0)
finally:
    d.set_global(toolchanger.TOOL_CHECK_GLOBAL, 0)
    say("global.toolCheck back to 0")
st = d.status()
axes = {a["letter"]: a.get("machinePosition") for a in d.model("move.axes", "d99vn") if a}
heat = [((h or {}).get("state"), (h or {}).get("active")) for h in d.model("heat.heaters", "d99vn")]
g = d.model("global", "d99vn") or {}
say(f"after: {st['status']}, firmware tool {st['current_tool']}, head at {axes}, heaters {heat}, "
    f"toolFault {g.get('toolFault')}, toolAsk {g.get('toolAsk')}, toolSeen {g.get('toolSeen')}, toolOk {g.get('toolOk')}")
try:
    proc.wait(timeout=200)
    say(f"timelapse ended with exit code {proc.returncode}")
except subprocess.TimeoutExpired:
    say("timelapse still running after 200 s: stopping it (it is this script's own process)")
    proc.terminate()
d.disconnect()
