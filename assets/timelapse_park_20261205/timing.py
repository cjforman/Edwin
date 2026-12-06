"""Measure what one timelapse frame costs: Duet polls and the Jetson capture, ring flash vs steady light."""
import json, sys, time
sys.path.insert(0, "D:/Source/Edwin")
import duet, jetson_cam
from timelapse import split_view

def t(f, n=1):
    out = []
    for _ in range(n):
        t0 = time.perf_counter(); f(); out.append(round((time.perf_counter() - t0) * 1000))
    return out

with duet.Duet("192.168.1.14") as d:
    print("duet state.status ms:", t(lambda: d.model("state.status", ""), 8))
    print("duet move.axes ms:", t(lambda: d.model("move.axes", "d99vn"), 8))
    print("duet move.currentMove ms:", t(lambda: d.model("move.currentMove", "d99vn"), 8))
    print("duet global:", d.model("global", "d99vn"))

base = json.load(open("D:/Source/Edwin/imagingParams_symbolictm.json"))
def stages(cam, led):
    rid = int(time.time() * 1000); r = {}
    t0 = time.perf_counter(); cam._send({"cmd": "ping", "id": rid}, 3000); r["ping"] = time.perf_counter() - t0
    cap = {"cmd": "capture", "cam": 1, "id": rid}
    if led: cap["led"] = led
    t0 = time.perf_counter(); ack = cam._send(cap); r["capture_ack"] = time.perf_counter() - t0
    name = ack["frame_name"]
    t0 = time.perf_counter(); cam._send({"cmd": "get_frame", "frame_name": name, "id": rid})
    got = False
    while time.perf_counter() - t0 < 20 and not got:
        if cam.pull.poll(1000):
            parts = cam.pull.recv_multipart(); got = json.loads(parts[0].decode()) == name
    r["frame_transfer"] = time.perf_counter() - t0
    cam._send({"cmd": "frame_received", "frame_name": name, "id": rid})
    if led:
        t0 = time.perf_counter(); cam.light({"off": True}); r["ring_off"] = time.perf_counter() - t0
    return {k: round(v * 1000) for k, v in r.items()}, got

cam = jetson_cam.JetsonCam(cam=1, timeout_s=30)
try:
    for label, path in (("ring view (100 ms, 8 fps)", "D:/Source/Edwin/cam1_print_view.json"), ("flood view (15 ms, 8 fps)", sys.argv[1] + "/cam1_flood_view.json")):
        params, led = split_view(json.load(open(path)))
        cam.update(dict(base, **params))
        for i in range(3):
            print(label, "flash" if led else "steady", stages(cam, led))
        if led:   # ring already lit: no change at the capture
            t0 = time.perf_counter(); cam.light(led); print("  ring on ms:", round((time.perf_counter() - t0) * 1000))
            for i in range(3):
                print(label, "ring pre-lit", stages(cam, None))
            cam.light({"off": True})
    fast = dict(json.load(open(sys.argv[1] + "/cam1_flood_view.json")), frame_rate_cam1=30)
    cam.update(dict(base, **fast))
    for i in range(3):
        print("flood view at 30 fps steady", stages(cam, None))
finally:
    try: cam.light({"off": True})
    except Exception as e: print("ring off failed", e)
    print("restore:", cam.update(base)); cam.close()
