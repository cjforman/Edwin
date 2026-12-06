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

The movie, OUT_DIR/timelapse.mp4, is made with ffmpeg (find_ffmpeg) as
H.264 with a silent sound track, 1280 wide, which phones and WhatsApp play;
without ffmpeg it is OpenCV's MPEG-4, which WhatsApp refuses, and the log
says so. A frame whose record says the head had been released before the
Jetson had the picture is left out of the movie (movie_frames): a request
to the Duet or the Jetson that times out and is sent again holds the
picture up for 3 to 5 s, the head stands for 0.8 s, and such a frame can
show the head over the part (two did on teeth_collars' second print). The
file stays in OUT_DIR/frames. ``remake`` in place of the printer's address
makes the movie again from the frames in OUT_DIR, with no printer and no
camera.

  python timelapse.py 192.168.1.14 OUT_DIR [--fps 12] [--park]
  python timelapse.py remake OUT_DIR [--fps 12] [--movie NAME.mp4]
"""
import argparse
import glob
import json
import os
import shutil
import subprocess
import sys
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


MOVIE_WIDTH = 1280  # px: the movie is scaled down to this width (the frames on disk stay as taken)


def find_ffmpeg():
    """The ffmpeg to encode the movie with, or None.

    In order: the EDWIN_FFMPEG environment variable, ffmpeg on the PATH, the
    one in this Python's own conda environment, and then the one in any
    conda environment beside it (the printagent env has none of its own;
    ``conda install -n printagent -c conda-forge ffmpeg`` would give it one).
    """
    named = os.environ.get("EDWIN_FFMPEG")
    if named:
        return named if os.path.exists(named) else None
    found = shutil.which("ffmpeg")
    if found:
        return found
    exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    sub = os.path.join("Library", "bin", exe) if os.name == "nt" else os.path.join("bin", exe)
    own = os.path.join(sys.prefix, sub)
    if os.path.exists(own):
        return own
    others = sorted(glob.glob(os.path.join(os.path.dirname(sys.prefix), "*", sub)))
    return others[0] if others else None


def movie_frames(frames_dir, records=None):
    """(the frames that go into the movie, in order; the names of those left out).

    A frame is left out when its record in frames.jsonl (``records``) says
    the head had been released from the park before the Jetson had the
    picture (``"parked_at_ack": false``): the request was held up, and the
    picture may show the head over the part (teeth_collars' second print,
    2026-12-06: four such frames of 139, two with the head in them, each
    after a request to the Duet or the Jetson that timed out and was sent
    again). The file stays in the frames folder.
    """
    late = set()
    if records and os.path.exists(records):
        with open(records, encoding="utf-8") as f:
            for ln in f:
                try:
                    r = json.loads(ln)
                except ValueError:
                    continue
                if r.get("parked_at_ack") is False and r.get("file"):
                    late.add(r["file"])
    paths = sorted(glob.glob(os.path.join(frames_dir, "layer_*.jpg")))
    return ([p for p in paths if os.path.basename(p) not in late],
            [os.path.basename(p) for p in paths if os.path.basename(p) in late])


def make_video(frames_dir, out, fps, records=None, ffmpeg="find"):
    """Write the movie of the frames to ``out``; returns {"file", "codec", "frames", "left_out"} or None.

    ``codec`` is "h264", "mp4v", or None when ``out`` could not be written
    (open in a player: ``--movie NAME`` writes beside it).

    With ffmpeg (find_ffmpeg) the movie is one that phones and WhatsApp
    play: H.264 (main profile, yuv420p), MOVIE_WIDTH wide with even sides,
    a silent AAC track, and the index at the front of the file. Without
    ffmpeg it is OpenCV's MPEG-4 ("mp4v"), which WhatsApp refuses; the
    result says which. The last frame is held for two seconds.
    """
    paths, left_out = movie_frames(frames_dir, records)
    if not paths:
        return None
    exe = find_ffmpeg() if ffmpeg == "find" else ffmpeg
    result = {"file": out, "frames": len(paths), "left_out": left_out}
    if exe:
        cmd = [exe, "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(fps), "-c:v", "mjpeg", "-i", "-",
               "-f", "lavfi", "-i", "anullsrc=channel_layout=mono:sample_rate=44100",
               # JPEG frames are full-range colour; phones expect the video range, so it is converted
               "-vf", f"scale='min({MOVIE_WIDTH},iw)':-2:in_range=full:out_range=tv,format=yuv420p",
               "-c:v", "libx264", "-profile:v", "main", "-pix_fmt", "yuv420p", "-color_range", "tv",
               "-crf", "23", "-preset", "medium", "-c:a", "aac", "-b:a", "32k",
               "-shortest", "-movflags", "+faststart", out]
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            try:
                for p in paths + [paths[-1]] * (fps * 2):  # hold the last frame for 2 s
                    with open(p, "rb") as f:
                        proc.stdin.write(f.read())
                proc.stdin.close()
            except OSError:
                pass  # ffmpeg stopped early: its own message says why
            err = proc.stderr.read().decode("utf-8", "replace").strip()
            if proc.wait() == 0 and os.path.exists(out) and os.path.getsize(out):
                return dict(result, codec="h264")
            result["ffmpeg_error"] = err[-300:]
        except OSError as e:
            result["ffmpeg_error"] = str(e)
    h, w = cv2.imread(paths[0]).shape[:2]
    vw = cv2.VideoWriter(out, cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
    if not vw.isOpened():  # the file cannot be written at all (open in a player, as a rule)
        return dict(result, codec=None)
    for p in paths:
        vw.write(cv2.imread(p))
    for _ in range(fps * 2):  # hold the last frame for 2 s
        vw.write(cv2.imread(paths[-1]))
    vw.release()
    return dict(result, codec="mp4v")


def say_video(say, video):
    """Tell what make_video made, in the log's words."""
    if not video:
        say("video: none (no frames)")
        return
    if video["codec"] is None:
        say(f"video: NOT written, {video['file']} could not be opened for writing (is it open in a player?); "
            f"`python timelapse.py remake OUT_DIR --movie other_name.mp4` makes it beside the old one"
            + (f"; ffmpeg said: {video['ffmpeg_error']}" if video.get("ffmpeg_error") else ""))
        return
    say(f"video: {video['file']} ({video['frames']} frames, "
        + ("H.264, plays on phones and WhatsApp" if video["codec"] == "h264" else
           "MPEG-4: WhatsApp will NOT play it; no ffmpeg was found (set EDWIN_FFMPEG, or install ffmpeg in "
           "this conda environment)" + (f"; ffmpeg said: {video['ffmpeg_error']}" if video.get("ffmpeg_error") else ""))
        + ")")
    if video["left_out"]:
        say(f"  left out of the video, {len(video['left_out'])} frame(s) taken after the head had been released "
            f"from the park (they may show the head; the files are in frames/): {', '.join(video['left_out'])}")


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
    ap.add_argument("--movie", default="timelapse.mp4", metavar="NAME",
                    help="the movie's file name in OUT_DIR (for a remake while the old one is open in a player)")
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
    if a.host == "remake":  # the movie again from the frames in OUT_DIR: no printer, no camera
        say_video(say, make_video(frames, os.path.join(a.out, a.movie), a.fps, os.path.join(a.out, "frames.jsonl")))
        return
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
            shot = None
            try:
                if a.park:
                    # the job's signal comes first, and the frame is asked for at once: the head is there only
                    # for the stand, so nothing else is asked of the Duet in between (the status, asked once a
                    # second, waits for the next poll: a request that is dropped costs five seconds)
                    arrived, last_at = park_signal(d.model("global", "d99vn"), last_at)
                    if arrived > 0:  # the job has said so, after its M400: never the carriage's position alone
                        shot = park_shot(cam, led, d, t_poll, last_at)
                if shot is None and (not a.park or status is None or t_poll - status_at >= 1.0):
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
            dwell = None
            if a.park:
                due = shot is not None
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
                            False: "the head had been released by then: the picture may show the head, and it is "
                                   "left out of the video",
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
        say_video(say, make_video(frames, os.path.join(a.out, a.movie), a.fps,
                                  os.path.join(a.out, "frames.jsonl")))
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
