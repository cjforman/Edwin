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


def _run_park_mode(tmp_path, monkeypatch, script, slow_at=None):
    """timelapse.main() with --park against a scripted Duet and camera.

    One row of ``script`` per poll: (status, global.frameAt, global.frameLeft, the carriage's machine X and Y);
    a count of None is a Duet without that global. ``slow_at``: the capture asked for at that poll takes a
    poll's time before the Jetson answers. Returns (the polls at which a picture was asked for, the object-model
    keys asked for at each poll, the frame records, the log).
    """
    import json

    import numpy as np

    tick, shots, asked = [0], [], []

    def row():
        return script[min(tick[0], len(script) - 1)]

    class FakeDuet:
        def __init__(self, host):
            pass

        def connect(self):
            pass

        def disconnect(self):
            pass

        def model(self, key, flags=""):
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

        def light(self, led):
            pass

        def grab(self, led=None, on_ack=None):
            shots.append(tick[0])
            if on_ack:
                if tick[0] == slow_at:
                    tick[0] += 1    # a slow capture: the job has moved on when the Jetson answers
                on_ack()
            return "f", np.zeros((120, 160, 3), np.uint8)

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
