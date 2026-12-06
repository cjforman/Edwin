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
at each one the job sends the head to a park out of the picture (the back
left for a job with a priming wall, beyond the wire brush for one without)
and stands there, and the pictures show the part without the head over it.
The job itself says when the head has arrived: after the ``M400`` at the
park it adds one to the Duet's ``global.frameAt``, and after the stand it
sets ``global.frameLeft`` to the same number. The Duet's globals are polled
ten times a second, and the frame is asked for, before anything else, when
``frameAt`` has gone up. The Jetson answers the capture request once it has
the frame, and the globals are read again at that moment: if ``frameLeft``
is still behind, the head had not been released and the picture cannot show
it anywhere but at the park. OUT_DIR/frames.jsonl gets one line a frame:
"park" (the count), "parked_at_ack" (true: still held at the park when the
Jetson had the picture; false: released before the Jetson answered, so the
picture is very likely good but not certain), "ack_s" (from the poll that
saw the signal to the Jetson's answer), "dwell_ms" (global.frameDwell) and
"missed" when a signal went by between two polls. OUT_DIR/timelapse.log
has what is printed.

The carriage's position is not the trigger (it was until 2026-12-06). On
teeth_collars the Duet reported the park's coordinates in
``move.axes[].machinePosition`` on 15 of 138 layers while the head was
still at the print, and those frames show the head over the part.
RepRapFirmware 3.5 refreshes that field at most every 200 ms during a move.

A missed frame (the Jetson pushes frames round-robin to every connected
puller, including a client that died without closing, for some twenty
minutes) is retried once.

  python timelapse.py 192.168.1.14 OUT_DIR [--fps 12] [--park]
"""
import argparse
import glob
import json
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


PARK_POLL = 0.1  # s between polls with --park: the head stands at the park only for the dwell


def park_signal(globals_, last):
    """(parks signalled since the last poll, the count to remember) from the Duet's globals.

    The job adds one to global.frameAt each time the head has arrived at
    the park (toolchanger.frame_parks, after its M400). ``last`` is the
    count at the poll before, None at the first poll: whatever the global
    holds then is left over from an earlier job and sets nothing off, and a
    global that does not exist yet counts as 0, so the job's first park is
    seen. A count that has gone down (a new job set it to 0) is taken as it
    is.
    """
    at = (globals_ or {}).get(toolchanger.FRAME_AT_GLOBAL)
    if at is None:
        return 0, (0 if last is None else last)
    if last is None:
        return 0, at
    return max(at - last, 0), at


def grab_with_retry(cam, led=None, attempts=2, **kw):
    """One frame, the ring flashed on for it when `led` is given; a missed frame is retried."""
    err = None
    for _ in range(attempts):
        try:
            return cam.grab(led=led, **kw)
        except Exception as e:
            err = e
    raise err


def park_shot(cam, led, d, t_poll, count):
    """The frame for park number ``count``, asked for at once, and how it went.

    Returns {"frame": (name, image) or None, "error", "ack_s": seconds from
    the poll that saw the job's signal to the Jetson's answer that it has
    the frame, "parked_at_ack": True when the job had not yet released the
    head from this park at that answer (global.frameLeft still behind
    ``count``), so the picture was taken with the head at the park; False
    when it had; None when the Duet could not be asked or does not say}.
    """
    shot = {"frame": None, "error": None, "ack_s": None, "parked_at_ack": None}

    def on_ack():
        shot["ack_s"] = round(time.time() - t_poll, 2)
        try:
            left = (d.model("global", "d99vn") or {}).get(toolchanger.FRAME_LEFT_GLOBAL)
            shot["parked_at_ack"] = None if left is None else left < count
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
                         "take a frame each time the job says the head has arrived there (global.frameAt), "
                         "not on the layer change itself")
    a = ap.parse_args()
    poll = min(a.poll, PARK_POLL) if a.park else a.poll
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
    job, heaters, seen = {}, [], False
    status, status_at, z, last_at, arrived = None, 0.0, None, None, 0
    if seq:
        say(f"continuing after {seq} existing frames")
    if a.park:
        say(f"a frame each time the job says the head has arrived at the park "
            f"(global.{toolchanger.FRAME_AT_GLOBAL}); polling every {poll:g} s; the ring is "
            f"{'flashed for each frame' if led else 'not used'}")
    try:
        while True:
            t_poll = time.time()
            try:
                if a.park:  # the job's signal comes first; the status is asked once a second
                    arrived, last_at = park_signal(d.model("global", "d99vn"), last_at)
                if not a.park or status is None or t_poll - status_at >= 1.0:
                    status, status_at = d.model("state.status", ""), t_poll
                if not a.park:
                    z = z_of(d.model("move.axes", "d99vn"))
                processing = status == "processing"
                seen = seen or processing
                idle_since = None if processing else (idle_since or time.time())
                done = not processing and ((seen if a.park else last_z is not None)
                                           or time.time() - idle_since > a.idle_end)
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
                due = arrived > 0  # the job has said so, after its M400: never the carriage's position alone
                if due and not done:
                    shot = park_shot(cam, led, d, t_poll, last_at)  # first of all: the head is there only briefly
                if due or done:
                    try:  # the stamp's Z, layer and temperatures, and the dwell in force
                        z = z_of(d.model("move.axes", "d99vn"))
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
                    record.update(park=last_at, ack_s=shot["ack_s"], parked_at_ack=shot["parked_at_ack"],
                                  dwell_ms=dwell)
                    held = {True: "the head was still held at the park then, so it is not in the picture",
                            False: "the head had been released by then: the picture is very likely good, not certain "
                                   "(a longer dwell makes it certain)",
                            None: "whether the head was still at the park then is not known"}[shot["parked_at_ack"]]
                    say(f"  park {last_at}, frame {record.get('file')}: asked for when the job said the head had "
                        f"arrived; the Jetson had it {shot['ack_s']} s later; {held}; dwell "
                        f"{dwell if dwell is not None else f'{toolchanger.FRAME_DWELL_MS} (the file default)'} ms")
                    if arrived > 1:
                        record["missed"] = arrived - 1
                        say(f"  {arrived - 1} park(s) before this one went by between two polls: no frame of them")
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
