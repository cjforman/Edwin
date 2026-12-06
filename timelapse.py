"""Per-layer timelapse of a running print: one Jetson frame per layer.

Polls the Duet's object model and grabs a frame from Jetson camera 1
(read-only capture) at every layer change, stamped with the layer or Z,
the time and the temperatures. When the printer leaves "processing" it
takes a final frame, writes an MP4 and restores SymbolicTM's camserver
settings (imagingParams_symbolictm.json), since camera 1's crop, exposure,
gain and frame rate were changed for this (cam1_print_view.json). The
view is for the flood light: 15 ms, gain 1, 8 fps. Edwin does not use the
read ring (owner, 2026-12-05: it is on the camera tool and only backlights
the scene), so the room or flood light has to be on; a view with a "led"
block would still flash the ring for each shot, which costs 2.65 s a frame.

Layer changes come from RRF's ``job.layer`` when the Duet reports one,
which it does only for a file that kept its slicer comments (a Wi-Fi
upload). After a USB upload ``M28`` has stripped the comments, RRF counts
no layers and ``job.layer`` stays null, so a change of Z while printing
counts as a layer instead (the E3D profiles have no z-hop; with z-hop you
get two frames per layer). The first poll takes a frame too.

With ``--park`` (agent.py passes it when the job's G-code has the parks
that toolchanger.frame_parks adds) the layer change is not the trigger:
at each one the job sends the head out through the wire brush to the park
beyond it (machine X319.6 Y123.1, off the +X edge of the bed), where it
stands for 200 ms while it primes, and the pictures show the part without
the head over it. A job with a priming wall parks at the back left instead
(machine X-10 Y150; agent.py passes ``--park-at``). The frame is asked for as soon as the
carriage is within ``--park-near`` mm of the park (1 by default: the
camera exposes soon after it is asked, so 10 mm caught the head still
arriving in a third of the frames), once per change of Z, and not while the bed is down at SafeZ (the
start-up wipe goes to the same point). The Duet is polled ten times a
second for its position, and the frame is asked for before anything else.
The Jetson answers the capture request once it has the frame, and the
Duet is asked at that moment where the head is. OUT_DIR/frames.jsonl gets
one line a frame: "park_mm" and "park_mm_at_ack" (how far the head was
from the park at the poll and at the Jetson's answer; the picture is
exposed between the two), "parked_at_ack" (still within the distance),
"ack_s" (the time between them) and "dwell_ms" (global.frameDwell).
OUT_DIR/timelapse.log has what is printed.

``--park-near 0`` is the older rule: a frame only once the carriage
stands at the park itself (no move under way), polled four times a second.

A missed frame (the Jetson pushes frames round-robin to every connected
puller, including a client that died without closing, for some twenty
minutes) is retried once.

  python timelapse.py 192.168.1.14 OUT_DIR [--fps 12] [--park]
"""
import argparse
import glob
import json
import math
import os
import time

import cv2

import duet
import jetson_cam
import toolchanger

HERE = os.path.dirname(os.path.abspath(__file__))


def stamp(img, text):
    cv2.rectangle(img, (0, 0), (img.shape[1], 44), (0, 0, 0), -1)
    cv2.putText(img, text, (12, 31), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2)
    return img


def make_video(frames_dir, out, fps):
    paths = sorted(glob.glob(os.path.join(frames_dir, "layer_*.jpg")))
    if not paths:
        return None
    h, w = cv2.imread(paths[0]).shape[:2]
    vw = cv2.VideoWriter(out, cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
    for p in paths:
        vw.write(cv2.imread(p))
    for _ in range(fps * 2):  # hold the last frame for 2 s
        vw.write(cv2.imread(paths[-1]))
    vw.release()
    return out


def layer_changed(layer, last_layer, z, last_z, min_dz=0.02):
    """True when a new frame is due: RRF's layer counter moved, or, with no
    counter, Z moved (either way; the first observation counts)."""
    if layer is not None:
        return layer != last_layer
    if z is None:
        return False
    return last_z is None or abs(z - last_z) > min_dz


def frame_name(seq, layer, z, done=False):
    """layer_0012_L012.jpg or layer_0012_z02.55.jpg, sorted by sequence; the last one is layer_9999_final.jpg."""
    if done:
        return "layer_9999_final.jpg"
    where = f"L{layer:03d}" if layer is not None else f"z{z or 0:06.2f}"  # a park frame may have neither
    return f"layer_{seq:04d}_{where}.jpg"


def split_view(view):
    """cam1_print_view.json -> (camera parameters to merge over SymbolicTM's, led block or None)."""
    params = {k: v for k, v in view.items() if k != "led"}
    return params, view.get("led")


def next_seq(frames_dir):
    """Continue numbering after the frames already there, so a restarted timelapse adds to the set."""
    seqs = []
    for p in glob.glob(os.path.join(frames_dir, "layer_*.jpg")):
        try:
            seqs.append(int(os.path.basename(p).split("_")[1]))
        except ValueError:
            pass
    seqs = [s for s in seqs if s < 9999]
    return max(seqs) if seqs else 0


def z_of(axes):
    return next((a.get("userPosition") for a in axes if a and a.get("letter") == "Z"), None)


PARK_POLL = 0.25  # s between polls with --park: the head stands at the park only for the dwell
PARK_NEAR_POLL = 0.1  # s between polls with --park-near: the head only passes through


def park_distance(axes, park=toolchanger.FRAME_PARK):
    """How far the carriage is from the timelapse park in machine X and Y (mm); None when the Duet does not say."""
    pos = {a.get("letter"): a.get("machinePosition") for a in axes if a}
    if pos.get("X") is None or pos.get("Y") is None:
        return None
    return math.hypot(pos["X"] - park[0], pos["Y"] - park[1])


def parked(axes, park=toolchanger.FRAME_PARK, tol=0.5):
    """True when the carriage is at the timelapse park (machine X and Y within `tol` mm)."""
    pos = {a.get("letter"): a.get("machinePosition") for a in axes if a}
    return all(pos.get(k) is not None and abs(pos[k] - v) <= tol for k, v in zip("XY", park))


def standing(current_move):
    """True when no move is under way (move.currentMove.requestedSpeed is 0), or the Duet does not say."""
    return not (current_move or {}).get("requestedSpeed")


def grab_with_retry(cam, led=None, attempts=2, **kw):
    """One frame, the ring flashed on for it when `led` is given; a missed frame is retried."""
    err = None
    for _ in range(attempts):
        try:
            return cam.grab(led=led, **kw)
        except Exception as e:
            err = e
    raise err


def park_shot(cam, led, d, t_poll, near=None, park=toolchanger.FRAME_PARK):
    """The frame for a park, asked for at once, and how it went.

    Returns {"frame": (name, image) or None, "error", "ack_s": seconds from
    the poll that found the head parked to the Jetson's answer that it has
    the frame, "parked_at_ack": whether the Duet still had the head at the
    park at that answer (None when it could not be asked)}. With `near`
    (mm) "at the park" means within that distance of it, moving or not, and
    "park_mm_at_ack" is the distance at the Jetson's answer.
    """
    shot = {"frame": None, "error": None, "ack_s": None, "parked_at_ack": None, "park_mm_at_ack": None}

    def on_ack():
        shot["ack_s"] = round(time.time() - t_poll, 2)
        try:
            axes = d.model("move.axes", "d99vn")
            if near:
                dist = park_distance(axes, park)
                shot["park_mm_at_ack"] = None if dist is None else round(dist, 1)
                shot["parked_at_ack"] = dist is not None and dist <= near
            else:
                shot["parked_at_ack"] = parked(axes, park)
        except Exception:
            shot["parked_at_ack"] = None

    try:
        shot["frame"] = grab_with_retry(cam, led, on_ack=on_ack)
    except Exception as e:
        shot["error"] = e
    return shot


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("host")
    ap.add_argument("out")
    ap.add_argument("--fps", type=int, default=12)
    ap.add_argument("--poll", type=float, default=2.0)
    ap.add_argument("--view", default=os.path.join(HERE, "cam1_print_view.json"),
                    help="camera 1 settings for the print view (crop, exposure, gain, frame rate), merged over SymbolicTM's")
    ap.add_argument("--idle-end", type=float, default=120.0,
                    help="seconds out of 'processing' after which to stop even if no layer was seen")
    ap.add_argument("--park", action="store_true",
                    help="the job parks the head at every layer change (toolchanger.frame_parks): "
                         "take a frame each time it stands there, not on the layer change itself")
    ap.add_argument("--park-at", metavar="X,Y", default=None,
                    help="with --park: the park's machine X and Y, when it is not the brush park "
                         f"(X{toolchanger.FRAME_PARK[0]:g} Y{toolchanger.FRAME_PARK[1]:g})")
    ap.add_argument("--park-near", type=float, default=toolchanger.FRAME_SHOT_NEAR, metavar="MM",
                    help="with --park: take the frame as soon as the head is within MM of the park, moving or "
                         "not, once per change of Z (for a short or zero dwell); 0: only once it stands there")
    a = ap.parse_args()
    near = a.park_near if a.park and a.park_near > 0 else None
    park_at = tuple(float(v) for v in a.park_at.split(",")) if a.park_at else toolchanger.FRAME_PARK
    poll = min(a.poll, PARK_NEAR_POLL if near else PARK_POLL) if a.park else a.poll
    frames = os.path.join(a.out, "frames")
    os.makedirs(frames, exist_ok=True)

    def say(*words):
        text = " ".join(str(w) for w in words)
        print(text, flush=True)
        with open(os.path.join(a.out, "timelapse.log"), "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%H:%M:%S')} {text}\n")
    with open(os.path.join(HERE, "imagingParams_symbolictm.json")) as f:
        base = json.load(f)
    with open(a.view) as f:
        view = json.load(f)

    d = duet.Duet(a.host)
    d.connect()
    cam = jetson_cam.JetsonCam(cam=1, timeout_s=30)
    params, led = split_view(view)
    cam.update(dict(base, **params))
    if led:
        cam.light({"off": True})  # lit only around each shot, from here on
    last_layer, last_z, seq, failures, idle_since = None, None, next_seq(frames), 0, None
    job, heaters, seen, was_parked = {}, [], False, False
    status, status_at, dist, shot_z, safe_z = None, 0.0, None, None, None
    if near:
        try:  # the start-up wipe goes to the park too, with the bed down at SafeZ: no frame then
            safe_z = (d.model("global", "d99vn") or {}).get("SafeZ")
        except Exception as e:
            say("could not read global.SafeZ:", e)
    if seq:
        say(f"continuing after {seq} existing frames")
    if a.park:
        say(f"a frame each time the head {f'comes within {near:g} mm of' if near else 'stands at'} "
            f"machine X{park_at[0]:g} "
            f"Y{park_at[1]:g}; polling every {poll:g} s; the ring is "
            f"{'flashed for each frame' if led else 'not used'}")
    try:
        while True:
            t_poll = time.time()
            try:
                if not near or status is None or t_poll - status_at >= 1.0:  # near: the position comes first
                    status, status_at = d.model("state.status", ""), t_poll
                axes = d.model("move.axes", "d99vn")
                z = z_of(axes)
                processing = status == "processing"
                seen = seen or processing
                idle_since = None if processing else (idle_since or time.time())
                done = not processing and ((seen if a.park else last_z is not None)
                                           or time.time() - idle_since > a.idle_end)
                # parked: at the park point and no longer moving (asked only once it is there)
                if near:  # or near enough to the park, moving or not
                    dist = park_distance(axes, park_at)
                    zm = next((x.get("machinePosition") for x in axes if x and x.get("letter") == "Z"), None)
                    bed_down = safe_z is not None and zm is not None and zm >= safe_z - 0.5
                    at_park = processing and dist is not None and dist <= near and not bed_down
                else:
                    at_park = (a.park and processing and parked(axes, park_at)
                               and standing(d.model("move.currentMove", "d99vn")))
                if not a.park:  # the stamp's layer and temperatures
                    job = d.model("job", "d99vn")
                    heaters = d.model("heat.heaters", "d99vn")
                failures = 0
            except Exception as e:  # dropped Wi-Fi request: retry, and reconnect after a run of them
                failures += 1
                say(f"duet poll failed ({failures}):", e)
                if failures % 5 == 0:
                    try:
                        try:  # free the old session first: the Duet answers 503 once its sessions run out
                            d.disconnect()
                        except Exception:
                            pass
                        d.connect()
                        say("reconnected to duet")
                    except Exception as e2:
                        say("reconnect failed:", e2)
                time.sleep(poll)
                continue
            shot, dwell = None, None
            if a.park:
                # near: one frame a layer, so a print that passes near the park does not set it off
                due, was_parked = at_park and not was_parked and not (near and z == shot_z), at_park
                if due and not done:
                    shot_z = z
                    shot = park_shot(cam, led, d, t_poll, near, park_at)  # first of all: the head is there only briefly
                if due or done:
                    try:  # the stamp's layer and temperatures, and the dwell in force
                        job = d.model("job", "d99vn")
                        heaters = d.model("heat.heaters", "d99vn")
                        dwell = (d.model("global", "d99vn") or {}).get(toolchanger.FRAME_DWELL_GLOBAL)
                    except Exception as e:
                        say("duet poll failed (stamp):", e)
            layer = job.get("layer")
            if done:
                layer, z = last_layer, (z if z is not None else last_z)
            if not a.park:
                due = processing and layer_changed(layer, last_layer, z, last_z)
            if done or due:
                temps = " ".join(f"{hh['current']:.0f}C" for hh in heaters if hh and hh.get("active"))
                where = f"layer {layer}" if layer is not None else f"z {z}"
                record = {"time": time.strftime("%H:%M:%S"), "layer": layer, "z": z, "status": status}
                try:
                    if shot and shot["error"]:
                        raise shot["error"]
                    name, img = shot["frame"] if shot else grab_with_retry(cam, led)
                    seq += 1
                    text = f"{where}  {time.strftime('%H:%M:%S')}  {temps}  {status}"
                    record.update(seq=seq, file=frame_name(seq, layer, z, done))
                    cv2.imwrite(os.path.join(frames, record["file"]), stamp(img.copy(), text))
                    say(text)
                except Exception as e:
                    record["error"] = str(e)[:200]
                    say(f"{where}: capture failed twice: {e}")
                if shot:
                    record.update(ack_s=shot["ack_s"], parked_at_ack=shot["parked_at_ack"], dwell_ms=dwell)
                    still = {True: "yes", False: "NO", None: "unknown"}[shot["parked_at_ack"]]
                    if near:
                        record.update(park_mm=None if dist is None else round(dist, 1),
                                      park_mm_at_ack=shot["park_mm_at_ack"])
                        say(f"  the head was {record['park_mm']} mm from the park at that poll and "
                            f"{shot['park_mm_at_ack']} mm at the Jetson's answer")
                    say(f"  park frame {record.get('file')}: the Jetson had it {shot['ack_s']} s after the poll that "
                        f"found the head parked; head still parked then: {still}; dwell "
                        f"{dwell if dwell is not None else f'{toolchanger.FRAME_DWELL_MS} (the file default)'} ms")
                with open(os.path.join(a.out, "frames.jsonl"), "a", encoding="utf-8") as f:
                    f.write(json.dumps(record) + "\n")
                last_layer, last_z = layer, z
            if done:
                break
            time.sleep(poll)
    finally:
        video = make_video(frames, os.path.join(a.out, "timelapse.mp4"), a.fps)
        say("video:", video)
        if led:
            try:
                cam.light({"off": True})
                say("ring off")
            except Exception as e:
                say("ring off failed:", e)
        say("restore SymbolicTM camserver settings:", cam.update(base))
        cam.close()
        try:
            d.disconnect()
        except Exception as e:
            say("duet disconnect failed:", e)


if __name__ == "__main__":
    main()
