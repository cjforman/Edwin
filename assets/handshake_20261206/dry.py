"""Scratch: the handshake at the timelapse park, tried on the Duet with no motion, no heat and no tool.

  python dry.py RUN_NAME CYCLES MISS0 WAIT_MS [--timelapse]

Writes a job of CYCLES "parks" that move nothing: each is the M400, the signal, the wait for the picture and
the leaving, exactly as toolchanger.frame_parks writes them, and the job notes how long it stood at each
(global.hsLog, in ms, from the Duet's own clock). MISS0 is what global.frameMiss starts at (3: the job
starts in the state "timelapse.py has not been answering"). WAIT_MS is global.frameWait for the run. With
--timelapse, timelapse.py --park runs against it into RUN_NAME/ beside this script.
Everything sent to the printer is printed.
"""
import json
import os
import subprocess
import sys
import time

REPO = "D:/Source/Edwin"
sys.path.insert(0, REPO)
import duet  # noqa: E402
import toolchanger as tc  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
HOST = "192.168.1.14"
run, cycles, miss0, wait_ms = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
with_tl = "--timelapse" in sys.argv
out_dir = os.path.join(HERE, run)
os.makedirs(out_dir, exist_ok=True)
name = "edwin_handshake_dry.gcode"

sig = tc.frame_signal_code(first=True)
make, at = sig[:-2], sig[-2:]
now = "state.upTime * 1000 + state.msUpTime"
lines = ["; edwin: the handshake at the timelapse park, tried dry: no motion, no heat, no tool",
         "if !exists(global.hsLog)", '  global hsLog = ""', "if !exists(global.hsT0)", "  global hsT0 = 0"]
lines += make
lines += ['set global.hsLog = ""', "set global.frameAt = 0", "set global.frameLeft = 0", "set global.frameShot = 0",
          f"set global.frameMiss = {miss0}", f"set global.frameWait = {wait_ms}", "set global.frameDwell = 800",
          "G4 P2000"]
for _ in range(cycles):
    lines += ["M400 ; timelapse: wait until it is there", f"set global.hsT0 = {now}"]
    lines += at + tc.frame_wait_code() + tc.frame_left_code()
    lines += [f'set global.hsLog = global.hsLog ^ " " ^ ({now} - global.hsT0)', "G4 P1500"]
lines += [f"set global.frameWait = {tc.FRAME_WAIT_MS}", "set global.frameMiss = 0"]
path = os.path.join(out_dir, name)
with open(path, "w", newline="\n") as f:
    f.write("\n".join(lines) + "\n")
print("job written:", path, f"({len(lines)} lines, longest {max(len(ln) for ln in lines)} characters)")

sent = []
d = duet.Duet(HOST, log=lambda m: (sent.append(m), print("  duet:", m)))
d.connect()
proc = None
try:
    st = d.model("state", "d99vn")
    if st.get("status") != "idle":
        raise SystemExit(f"printer is {st.get('status')}, not idle: nothing sent")
    for sysfile in ("stop.g", "cancel.g"):
        try:
            info = d.fileinfo(f"0:/sys/{sysfile}")
        except Exception as e:
            info = {"err": str(e)[:80]}
        print(f"0:/sys/{sysfile}:", json.dumps(info)[:160])
        if isinstance(info, dict) and info.get("err") == 0:
            raise SystemExit(f"0:/sys/{sysfile} exists: read it before any job is run dry")
    up = d.upload_wifi(path, name)
    print("uploaded:", json.dumps(up))
    if with_tl:
        log = os.path.join(out_dir, "timelapse.log")
        proc = subprocess.Popen([sys.executable, os.path.join(REPO, "timelapse.py"), HOST, out_dir, "--park"],
                                cwd=REPO, stdout=open(os.path.join(out_dir, "timelapse.out"), "w"),
                                stderr=subprocess.STDOUT)
        t0 = time.time()
        while time.time() - t0 < 60:
            if proc.poll() is not None:
                raise SystemExit(f"timelapse.py stopped at once (exit {proc.returncode}): nothing started")
            if os.path.exists(log) and "polling every" in open(log, encoding="utf-8").read():
                break
            time.sleep(0.5)
        else:
            raise SystemExit("timelapse.py did not come up in 60 s: nothing started")
        time.sleep(1.0)
        print("timelapse.py is polling")
    t_start = time.time()
    print("reply:", d.gcode(f'M32 "0:/gcodes/{name}"'))
    seen = False
    while time.time() - t_start < 180:
        time.sleep(1.0)
        status = d.model("state.status", "")
        seen = seen or status == "processing"
        if seen and status == "idle":
            break
    print(f"job over after {time.time() - t_start:.0f} s, status {status}")
    g = d.model("global", "d99vn")
    print("globals after:", json.dumps(g))
    stands = [int(float(v)) for v in str(g.get("hsLog", "")).split()]
    print("the job's own stand at each park, ms:", stands)
    print("delete:", d.delete(f"0:/gcodes/{name}"))
finally:
    d.disconnect()
    if proc:
        try:
            proc.wait(timeout=120)
        except subprocess.TimeoutExpired:
            print("timelapse.py still running after 120 s: left to end on its own (never killed: a dead puller "
                  "steals frames on the Jetson)")
    print("G-code sent to the printer:", [m for m in sent if m.startswith("->")])
    print("duet stats:", d.stats)
