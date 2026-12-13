"""Unit tests for the timelapse: layer detection, frame naming, and the park signal (no camera, no printer)."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
timelapse = pytest.importorskip("timelapse")  # needs cv2


def test_layer_counter_wins_when_the_duet_reports_one():
    assert timelapse.layer_changed(1, None, 0.35, None)
    assert timelapse.layer_changed(2, 1, 0.55, 0.35)
    assert not timelapse.layer_changed(2, 2, 0.75, 0.55)  # Z moved but the counter did not


def test_z_change_counts_as_a_layer_without_a_counter():
    assert timelapse.layer_changed(None, None, 5.0, None)  # first observation
    assert timelapse.layer_changed(None, None, 0.35, 5.0)  # down to the first layer
    assert timelapse.layer_changed(None, None, 0.55, 0.35)
    assert not timelapse.layer_changed(None, None, 0.55, 0.55)
    assert not timelapse.layer_changed(None, None, 0.551, 0.55)  # jitter
    assert not timelapse.layer_changed(None, None, None, 0.55)


def _axes(x, y):
    return [{"letter": "X", "machinePosition": x}, {"letter": "Y", "machinePosition": y},
            {"letter": "Z", "machinePosition": 21.55, "userPosition": 16.15}, None]


def test_the_park_signal_is_the_jobs_counter_going_up():
    signal = timelapse.park_signal
    assert signal({"frameAt": 5}, None) == (0, 5)       # the first poll: what an earlier job left sets nothing off
    assert signal({"frameAt": 5}, 5) == (0, 5)          # printing: nothing
    assert signal({"frameAt": 6}, 5) == (1, 6)          # the job has said the head is at the park
    assert signal({"frameAt": 6}, 6) == (0, 6)          # once: no second frame while it stands there
    assert signal({"frameAt": 8}, 6) == (2, 8)          # two parks between two polls: one frame, one missed
    assert signal({"frameAt": 0}, 8) == (0, 0)          # a new job has set the counter back
    assert signal({"frameAt": 1}, 0) == (1, 1)
    # a Duet without the counter yet (the job's first park makes it): 0, so that first park is seen
    assert signal({"SafeZ": 65.0}, None) == (0, 0) and signal({"frameAt": 1, "SafeZ": 65.0}, 0) == (1, 1)
    assert signal(None, 3) == (0, 3) and signal({}, 3) == (0, 3)


def test_frame_names_sort_in_sequence():
    names = [timelapse.frame_name(1, None, 5.0), timelapse.frame_name(2, None, 0.35),
             timelapse.frame_name(3, None, 10.15), timelapse.frame_name(4, None, 10.35, done=True)]
    assert names == ["layer_0001_z005.00.jpg", "layer_0002_z000.35.jpg", "layer_0003_z010.15.jpg",
                     "layer_9999_final.jpg"]
    assert sorted(names) == names
    assert timelapse.frame_name(7, 7, 1.55) == "layer_0007_L007.jpg"


def test_grab_retries_once():
    calls = []

    class Cam:
        def grab(self, led=None):
            calls.append(led)
            if len(calls) == 1:
                raise TimeoutError("frame never arrived")
            return "f", "img"

    assert timelapse.grab_with_retry(Cam(), {"lit": 12}) == ("f", "img")
    assert calls == [{"lit": 12}, {"lit": 12}]  # the ring block rides on every attempt

    class Dead:
        def grab(self, led=None):
            raise TimeoutError("still nothing")

    with pytest.raises(TimeoutError):
        timelapse.grab_with_retry(Dead())


def test_split_view_separates_the_led_block():
    view = {"crop_width_cam1": 1600, "exposure_cam1": 250000, "led": {"lit": 12, "level": 1.0}}
    params, led = timelapse.split_view(view)
    assert params == {"crop_width_cam1": 1600, "exposure_cam1": 250000} and led == {"lit": 12, "level": 1.0}
    assert timelapse.split_view({"exposure_cam1": 15000}) == ({"exposure_cam1": 15000}, None)


def test_next_seq_continues_after_existing_frames(tmp_path):
    assert timelapse.next_seq(str(tmp_path)) == 0
    for name in ("layer_0001_z005.00.jpg", "layer_0017_z003.55.jpg", "layer_9999_final.jpg", "layer_003.jpg"):
        (tmp_path / name).write_bytes(b"x")
    assert timelapse.next_seq(str(tmp_path)) == 17


AWAY, PARK = (95.9, 77.7), (-10.0, 150.0)   # machine X and Y: at the print, at the back-left park


def _run_park_mode(tmp_path, monkeypatch, script, slow_at=None, deaf=False):
    """timelapse.main() with --park against a scripted Duet and camera.

    One row of ``script`` per poll: (status, global.frameAt, global.frameLeft, the carriage's machine X and Y);
    a count of None is a Duet without that global. ``slow_at``: the capture asked for at that poll takes a
    poll's time before the Jetson answers. ``deaf``: the Duet cannot be told that the picture exists. Returns
    (the polls at which a picture was asked for, what was asked of the Duet at each poll: the object-model keys
    and "frameShot = N" where the job was told, the frame records, the log).
    """
    import json

    import numpy as np

    tick, shots, asked = [0], [], []

    def row():
        return script[min(tick[0], len(script) - 1)]

    class FakeDuet:
        def __init__(self, host, timeout=5.0):
            asked.append((tick[0], f"timeout {timeout:g}"))

        def connect(self):
            pass

        def disconnect(self):
            pass

        def set_existing_global(self, name, value, retries=None):
            if deaf:
                raise OSError("timed out")
            asked.append((tick[0], f"{name} = {value:g}"))

        def model(self, key, flags="", retries=None):
            status, at, left, (x, y) = row()
            asked.append((tick[0], key))
            counters = {k: v for k, v in (("frameAt", at), ("frameLeft", left)) if v is not None}
            return {"state.status": status, "move.axes": _axes(x, y), "move.currentMove": {"requestedSpeed": 0},
                    "job": {"layer": None}, "heat.heaters": [{"current": 60.0, "active": 60}],
                    "global": dict(counters, frameDwell=700, SafeZ=65.0)}[key]

    class FakeCam:
        def __init__(self, **kw):
            pass

        def update(self, params):
            return {"ok": True}

        def set_view(self, params, led=None, wait_s=None, say=None):
            # the print view, shown by a frame before anything is recorded (tests/test_view_guard.py); that
            # frame is not one of the shots counted here
            return {"frame": ("check", np.zeros((1200, 1600, 3), np.uint8)), "size": (1600, 1200), "tries": 1}

        def light(self, led):
            pass

        def grab(self, led=None, on_ack=None):
            shots.append(tick[0])
            if on_ack:
                if tick[0] == slow_at:
                    tick[0] += 1    # a slow capture: the job has moved on when the Jetson answers
                on_ack()
            return "f", np.zeros((1200, 1600, 3), np.uint8)   # a frame of the print view's size

        def close(self):
            pass

    monkeypatch.setattr(timelapse.duet, "Duet", FakeDuet)
    monkeypatch.setattr(timelapse.jetson_cam, "JetsonCam", FakeCam)
    monkeypatch.setattr(timelapse.time, "sleep", lambda s: tick.__setitem__(0, tick[0] + 1))
    monkeypatch.setattr(timelapse.time, "time", lambda: float(tick[0]))   # a second a poll: the status is asked each time
    monkeypatch.setattr(sys, "argv", ["timelapse.py", "host", str(tmp_path), "--park"])
    timelapse.main()
    records = [json.loads(ln) for ln in (tmp_path / "frames.jsonl").read_text().splitlines()]
    return shots, asked, records, (tmp_path / "timelapse.log").read_text()


def test_park_mode_takes_a_frame_each_time_the_job_says_the_head_has_arrived(tmp_path, monkeypatch):
    script = [("processing", 0, 0, AWAY),    # 0 printing
              ("processing", 0, 0, PARK),    # 1 the Duet gives the park's coordinates; the job has not said so
              ("processing", 1, 0, PARK),    # 2 the job says the head is there: a frame, the head held meanwhile
              ("processing", 1, 1, AWAY),    # 3 the stand is over, printing
              ("processing", 1, 1, PARK),    # 4 the park's coordinates again, and no signal: no frame
              ("processing", 2, 1, PARK),    # 5 the second park: a frame, but the capture is slow ...
              ("processing", 2, 2, AWAY),    # 6 ... and the job had released the head when the Jetson answered
              ("processing", 4, 4, AWAY),    # 7 two parks went by between two polls: one frame, one missed
              ("idle", 4, 4, AWAY)]          # 8 finished: the final frame
    shots, asked, records, log = _run_park_mode(tmp_path, monkeypatch, script, slow_at=5)
    assert shots == [2, 5, 7, 8]
    names = sorted(p.name for p in (tmp_path / "frames").iterdir())
    assert names == ["layer_0001_z016.15.jpg", "layer_0002_z016.15.jpg", "layer_0003_z016.15.jpg",
                     "layer_9999_final.jpg"]
    assert [r["file"] for r in records] == names
    # one record a frame: which park, and was the head still held there when the Jetson had the picture
    assert [r.get("park") for r in records] == [1, 2, 4, None]
    assert [r.get("parked_at_ack") for r in records] == [True, False, False, None]
    assert [r.get("missed") for r in records] == [None, None, 1, None]
    assert [r.get("dwell_ms") for r in records] == [700, 700, 700, None]
    assert "the head was still held at the park then" in log and "the head had been released by then" in log
    assert "head still parked then" not in log    # the old flag, read from the carriage's position, is gone
    # the carriage's position is not what sets a frame off: it is not even read until the job has signalled
    assert sorted({t for t, key in asked if key == "move.axes"}) == [2, 6, 7, 8]
    assert not any(key == "move.currentMove" for t, key in asked)
    # the job, which holds the head at the park for it, is told as soon as the Jetson has each park's picture
    # (the park's own number, never a later one), and not for the final frame
    assert [(t, key) for t, key in asked if key.startswith("frameShot")] == [
        (2, "frameShot = 1"), (6, "frameShot = 2"), (7, "frameShot = 4")]
    assert [r.get("told_s") for r in records] == [0.0, 1.0, 0.0, None]
    assert log.count("the job was told at") == 3
    # the globals are read (was the head still held?) before the job is told, never after
    for t, n in ((2, 1), (6, 2), (7, 4)):
        at_t = [key for tt, key in asked if tt == t]
        assert at_t.index(f"frameShot = {n}") == max(i for i, key in enumerate(at_t) if key == "global") + 1 \
            or at_t[at_t.index(f"frameShot = {n}") - 1] == "global"
    # a request to the Duet is not left hanging for five seconds while the head stands at the park
    assert asked[0] == (0, f"timeout {timelapse.PARK_TIMEOUT:g}") and timelapse.PARK_TIMEOUT <= 2


def test_a_duet_that_cannot_be_told_is_logged_and_the_frame_is_still_kept(tmp_path, monkeypatch):
    # the request that tells the job is lost for good: the job's own wait runs out and it prints on
    script = [("processing", 0, 0, AWAY), ("processing", 1, 0, PARK), ("idle", 1, 1, AWAY)]
    shots, asked, records, log = _run_park_mode(tmp_path, monkeypatch, script, deaf=True)
    assert shots == [1, 2] and records[0]["parked_at_ack"] is True and records[0]["told_s"] is None
    assert "the job could NOT be told (timed out): it stands until its wait runs out" in log


def test_the_parks_coordinates_alone_never_set_a_frame_off(tmp_path, monkeypatch):
    # teeth_collars, 2026-12-06: the Duet gave the park's coordinates while the head was still at the print,
    # and 15 frames show the head over the part. Here it gives them all through the print, with no signal.
    script = [("processing", None, None, PARK)] * 6 + [("idle", None, None, PARK)]
    shots, asked, records, log = _run_park_mode(tmp_path, monkeypatch, script)
    assert shots == [6]    # the final frame only
    assert [r["file"] for r in records] == ["layer_9999_final.jpg"] and "park" not in records[0]


def test_a_frame_whose_park_could_not_be_checked_says_so(tmp_path, monkeypatch):
    # the job signals, but the Duet has no frameLeft to read back (a file made by hand): the record does not vouch
    script = [("processing", 0, None, AWAY), ("processing", 1, None, PARK), ("idle", 1, None, AWAY)]
    shots, asked, records, log = _run_park_mode(tmp_path, monkeypatch, script)
    assert shots == [1, 2] and [r.get("parked_at_ack") for r in records] == [None, None]
    assert "whether the head was still at the park then is not known" in log


def _frames_folder(tmp_path, acks):
    """A timelapse folder of small frames, one for each entry of ``acks`` (its parked_at_ack), and their records."""
    import json

    import cv2
    import numpy as np

    frames = tmp_path / "frames"
    frames.mkdir()
    lines = []
    for i, ack in enumerate(acks, start=1):
        name = f"layer_{i:04d}_L{i:03d}.jpg"
        img = np.full((240, 320, 3), 40 + 10 * i, np.uint8)
        cv2.putText(img, str(i), (20, 200), cv2.FONT_HERSHEY_SIMPLEX, 4, (255, 255, 255), 6)
        cv2.imwrite(str(frames / name), img)
        lines.append(json.dumps({"seq": i, "file": name, "park": i, "parked_at_ack": ack}))
    lines.insert(1, "not json: a line cut short when the timelapse was killed")
    (tmp_path / "frames.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(frames), str(tmp_path / "frames.jsonl")


def test_a_frame_taken_after_the_head_was_released_is_left_out_of_the_movie(tmp_path):
    # teeth_collars' second print, 2026-12-06: four of 139 frames came 3 to 5 s late, after a request that timed
    # out and was sent again, and two of them show the head over the part. The record says which: false.
    frames, records = _frames_folder(tmp_path, [True, False, None, True, False])
    paths, left_out = timelapse.movie_frames(frames, records)
    assert [os.path.basename(p) for p in paths] == ["layer_0001_L001.jpg", "layer_0003_L003.jpg", "layer_0004_L004.jpg"]
    assert left_out == ["layer_0002_L002.jpg", "layer_0005_L005.jpg"]
    assert len(os.listdir(frames)) == 5    # the files themselves stay
    # with no records (a timelapse from before 2026-12-06) every frame goes in
    assert len(timelapse.movie_frames(frames)[0]) == 5
    assert len(timelapse.movie_frames(frames, str(tmp_path / "none.jsonl"))[0]) == 5


def _boxes(data):
    """The names of an MP4's top-level boxes, in the order they are in the file."""
    import struct

    names, at = [], 0
    while at + 8 <= len(data):
        size, name = struct.unpack(">I4s", data[at:at + 8])
        if size == 1:
            size = struct.unpack(">Q", data[at + 8:at + 16])[0]
        names.append(name.decode("latin1"))
        if size < 8:
            break
        at += size
    return names


def test_with_ffmpeg_the_movie_is_one_that_whatsapp_plays(tmp_path):
    if not timelapse.find_ffmpeg():
        pytest.skip("no ffmpeg on this machine")
    import cv2

    frames, records = _frames_folder(tmp_path, [True, False, True, True])
    out = str(tmp_path / "movie.mp4")
    video = timelapse.make_video(frames, out, 12, records)
    assert video == {"file": out, "codec": "h264", "frames": 3, "left_out": ["layer_0002_L002.jpg"]}
    data = open(out, "rb").read()
    assert b"avc1" in data and b"mp4a" in data      # H.264 picture, and a sound track (silent AAC)
    boxes = _boxes(data)
    assert boxes[0] == "ftyp" and boxes.index("moov") < boxes.index("mdat")    # the index first: it plays as it arrives
    cap = cv2.VideoCapture(out)
    try:
        assert int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) == 3 + 12 * 2    # the last frame held for two seconds
        assert int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)) == 320           # a small frame is not scaled up
    finally:
        cap.release()
    said = []
    timelapse.say_video(said.append, video)
    assert "plays on phones and WhatsApp" in said[0] and "layer_0002_L002.jpg" in said[1]


def test_a_wide_frame_is_scaled_down_to_the_movies_width(tmp_path):
    if not timelapse.find_ffmpeg():
        pytest.skip("no ffmpeg on this machine")
    import cv2
    import numpy as np

    frames = tmp_path / "frames"
    frames.mkdir()
    cv2.imwrite(str(frames / "layer_0001_L001.jpg"), np.full((1200, 1600, 3), 90, np.uint8))
    out = str(tmp_path / "movie.mp4")
    assert timelapse.make_video(str(frames), out, 12)["codec"] == "h264"
    cap = cv2.VideoCapture(out)
    try:
        assert (int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))) == (1280, 960)
    finally:
        cap.release()


def test_without_ffmpeg_the_movie_is_mpeg4_and_the_log_says_whatsapp_will_not_play_it(tmp_path):
    frames, records = _frames_folder(tmp_path, [True, True])
    out = str(tmp_path / "movie.mp4")
    video = timelapse.make_video(frames, out, 12, records, ffmpeg=None)
    assert video["codec"] == "mp4v" and video["frames"] == 2 and os.path.getsize(out) > 0
    said = []
    timelapse.say_video(said.append, video)
    assert "WhatsApp will NOT play it" in said[0] and len(said) == 1


def test_an_ffmpeg_that_fails_falls_back_to_mpeg4_and_says_why(tmp_path):
    frames, records = _frames_folder(tmp_path, [True, True])
    out = str(tmp_path / "movie.mp4")
    video = timelapse.make_video(frames, out, 12, records, ffmpeg=str(tmp_path / "no_such_ffmpeg.exe"))
    assert video["codec"] == "mp4v" and video["ffmpeg_error"] and os.path.getsize(out) > 0


def test_no_frames_no_movie(tmp_path):
    (tmp_path / "frames").mkdir()
    assert timelapse.make_video(str(tmp_path / "frames"), str(tmp_path / "movie.mp4"), 12) is None
    said = []
    timelapse.say_video(said.append, None)
    assert said == ["video: none (no frames)"]


def test_find_ffmpeg_takes_the_one_named_in_the_environment(tmp_path, monkeypatch):
    named = tmp_path / "ffmpeg.exe"
    named.write_bytes(b"")
    monkeypatch.setenv("EDWIN_FFMPEG", str(named))
    assert timelapse.find_ffmpeg() == str(named)
    monkeypatch.setenv("EDWIN_FFMPEG", str(tmp_path / "gone.exe"))    # named, and not there: none, not another one
    assert timelapse.find_ffmpeg() is None


def test_remake_makes_the_movie_again_from_the_frames_with_no_printer_and_no_camera(tmp_path, monkeypatch):
    frames, records = _frames_folder(tmp_path, [True, False, True])

    def never(*a, **kw):
        raise AssertionError("remake talks to nothing")

    monkeypatch.setattr(timelapse.duet, "Duet", never)
    monkeypatch.setattr(timelapse.jetson_cam, "JetsonCam", never)
    monkeypatch.setattr(sys, "argv", ["timelapse.py", "remake", str(tmp_path), "--movie", "share.mp4"])
    timelapse.main()
    assert (tmp_path / "share.mp4").stat().st_size > 0 and not (tmp_path / "timelapse.mp4").exists()
    log = (tmp_path / "timelapse.log").read_text()
    assert "share.mp4 (2 frames" in log and "left out of the video, 1 frame(s)" in log
