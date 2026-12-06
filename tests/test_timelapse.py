"""Unit tests for the timelapse's layer detection and frame naming (no camera, no printer)."""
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


def test_parked_means_the_carriage_is_at_the_park_point():
    assert timelapse.parked(_axes(319.6, 123.1))       # machine coordinates: beyond the brush
    assert timelapse.parked(_axes(319.8, 123.4))       # within half a millimetre
    assert not timelapse.parked(_axes(95.9, 77.7))     # printing
    assert not timelapse.parked(_axes(319.6, 10.0))    # at the park's X only
    assert not timelapse.parked(_axes(None, 123.1))
    assert not timelapse.parked([])


def test_standing_means_no_move_is_under_way():
    assert timelapse.standing({"requestedSpeed": 0, "topSpeed": 0})
    assert not timelapse.standing({"requestedSpeed": 166.7, "topSpeed": 150.0})
    assert timelapse.standing(None) and timelapse.standing({})  # a Duet that does not say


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


def test_park_mode_takes_one_frame_each_time_the_head_stands_at_the_park(tmp_path, monkeypatch):
    import numpy as np

    AWAY, PARK = (95.9, 77.7), (319.6, 123.1)
    # one row per poll: status, carriage, speed
    script = [("processing", AWAY, 100.0), ("processing", PARK, 60.0),   # printing; arriving at the park
              ("processing", PARK, 0), ("processing", PARK, 0),          # standing: one frame, not two
              ("processing", AWAY, 100.0), ("processing", PARK, 0),      # next layer: a second frame
              ("idle", AWAY, 0)]                                         # finished: the final frame
    tick = [0]

    class FakeDuet:
        def __init__(self, host):
            pass

        def connect(self):
            pass

        def disconnect(self):
            pass

        def model(self, key, flags=""):
            status, (x, y), speed = script[min(tick[0], len(script) - 1)]
            return {"state.status": status, "move.axes": _axes(x, y), "move.currentMove": {"requestedSpeed": speed},
                    "job": {"layer": None}, "heat.heaters": [{"current": 60.0, "active": 60}],
                    "global": {"frameDwell": 1500}}[key]

    class FakeCam:
        shots = []

        def __init__(self, **kw):
            pass

        def update(self, params):
            return {"ok": True}

        def light(self, led):
            pass

        def grab(self, led=None, on_ack=None):
            FakeCam.shots.append(tick[0])
            if on_ack:
                if tick[0] == 5:
                    tick[0] += 1    # the second capture is slow: the head has gone when the Jetson answers
                on_ack()
            return "f", np.zeros((120, 160, 3), np.uint8)

        def close(self):
            pass

    monkeypatch.setattr(timelapse.duet, "Duet", FakeDuet)
    monkeypatch.setattr(timelapse.jetson_cam, "JetsonCam", FakeCam)
    monkeypatch.setattr(timelapse.time, "sleep", lambda s: tick.__setitem__(0, tick[0] + 1))
    monkeypatch.setattr(sys, "argv", ["timelapse.py", "host", str(tmp_path), "--park", "--park-near", "0"])
    timelapse.main()
    assert FakeCam.shots == [2, 5, 7]   # the slow second capture took a tick of its own
    names = sorted(p.name for p in (tmp_path / "frames").iterdir())
    assert names == ["layer_0001_z016.15.jpg", "layer_0002_z016.15.jpg", "layer_9999_final.jpg"]
    # one record a frame: was the head still parked when the Jetson had the picture, and the dwell in force
    import json
    records = [json.loads(ln) for ln in (tmp_path / "frames.jsonl").read_text().splitlines()]
    assert [r["file"] for r in records] == names
    assert [r.get("parked_at_ack") for r in records] == [True, False, None]
    assert [r.get("dwell_ms") for r in records] == [1500, 1500, None]
    assert "head still parked then: NO" in (tmp_path / "timelapse.log").read_text()


def test_park_near_takes_the_frame_as_the_head_passes_once_a_layer(tmp_path, monkeypatch):
    """--park-near: no stand is needed, the head only has to come within the distance, once per change of Z."""
    import json

    import numpy as np

    AWAY, NEAR, PARK = (95.9, 77.7), (279.6, 123.1), (319.6, 123.1)   # NEAR is 40 mm from the park
    script = [("processing", PARK, 65.0),                             # the start-up wipe, bed at SafeZ: no frame
              ("processing", AWAY, 0.2), ("processing", NEAR, 0.4),   # printing; on the way out: the frame
              ("processing", PARK, 0.4), ("processing", NEAR, 0.4),   # the turn and the way back: no second frame
              ("processing", AWAY, 0.4), ("processing", NEAR, 0.4),   # the print itself passes near: no frame
              ("processing", AWAY, 0.4), ("processing", NEAR, 0.6),   # next layer: a second frame
              ("idle", AWAY, 0.6)]                                    # finished: the final frame
    tick = [0]

    def axes(x, y, z):
        return [{"letter": "X", "machinePosition": x}, {"letter": "Y", "machinePosition": y},
                {"letter": "Z", "machinePosition": z, "userPosition": z}]

    class FakeDuet:
        def __init__(self, host):
            pass

        def connect(self):
            pass

        def disconnect(self):
            pass

        def model(self, key, flags=""):
            status, (x, y), z = script[min(tick[0], len(script) - 1)]
            assert key != "move.currentMove"    # nobody asks whether it stands
            return {"state.status": status, "move.axes": axes(x, y, z), "job": {"layer": None},
                    "heat.heaters": [{"current": 60.0, "active": 60}],
                    "global": {"frameDwell": 0, "SafeZ": 65.0}}[key]

    class FakeCam:
        shots = []

        def __init__(self, **kw):
            pass

        def update(self, params):
            return {"ok": True}

        def light(self, led):
            pass

        def grab(self, led=None, on_ack=None):
            FakeCam.shots.append(tick[0])
            if on_ack:
                on_ack()
            return "f", np.zeros((120, 160, 3), np.uint8)

        def close(self):
            pass

    monkeypatch.setattr(timelapse.duet, "Duet", FakeDuet)
    monkeypatch.setattr(timelapse.jetson_cam, "JetsonCam", FakeCam)
    monkeypatch.setattr(timelapse.time, "sleep", lambda s: tick.__setitem__(0, tick[0] + 1))
    monkeypatch.setattr(timelapse.time, "time", lambda: float(tick[0]))   # a second a poll: the status is asked each time
    monkeypatch.setattr(sys, "argv", ["timelapse.py", "host", str(tmp_path), "--park", "--park-near", "60"])
    timelapse.main()
    assert FakeCam.shots == [2, 8, 9]
    records = [json.loads(ln) for ln in (tmp_path / "frames.jsonl").read_text().splitlines()]
    assert [r.get("park_mm") for r in records] == [40.0, 40.0, None]
    assert [r.get("park_mm_at_ack") for r in records] == [40.0, 40.0, None]
    assert [r.get("parked_at_ack") for r in records] == [True, True, None]
    assert [r.get("dwell_ms") for r in records] == [0, 0, None]
