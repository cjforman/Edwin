"""The print view is proved with a frame, not taken from the camera server's "ok" (no camera, no printer).

spool_holder, 2026-12-06: the bed check's restore of SymbolicTM's settings crashed nvargus-daemon on the
Jetson; the timelapse's update, sent 30 s later, was answered "ok" and then killed the camera server, which
systemd started again with its own imagingParams.json (camera 1: 1500 x 500). All 433 frames of a six-hour
print are that crop: the wall above the bed. FakeServer plays that server.
"""
import json
import os
import sys
import time
import types

import cv2
import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import agent  # noqa: E402
import bed  # noqa: E402
import duet_usb  # noqa: E402
import jetson_cam  # noqa: E402
import timelapse  # noqa: E402
from test_printagent import client, fake, sample  # noqa: E402,F401

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(HERE, "imagingParams_symbolictm.json")) as _f:
    BASE = json.load(_f)
with open(os.path.join(HERE, "cam1_print_view.json")) as _f:
    VIEW = dict(BASE, **json.load(_f))
OWN, PRINT = (1500, 500), (1600, 1200)   # SymbolicTM's crop of camera 1, and Edwin's print view


class Clock:
    """Time that passes only when something sleeps or times out."""
    def __init__(self):
        self.now = 1000.0

    def time(self):
        return self.now

    def sleep(self, s):
        self.now += s


class FakeServer(jetson_cam.JetsonCam):
    """The Jetson's camera server as JetsonCam's callers see it, with no sockets.

    It starts with its own settings. An update is answered "ok" before it is applied, as the real one does;
    with ``dies_on_update`` the server then dies on it, answers nothing for ``down_s`` seconds, and is back
    with its own settings. ``deaf`` never takes an update. ``forgets_after`` grabs it loses the view once
    (a restart in the middle of a print).
    """
    def __init__(self, clock, dies_on_update=0, down_s=31.0, deaf=False, forgets_after=None):
        self.cam, self.timeout_s, self.clock = 1, 30, clock
        self.size, self.dies, self.down_s, self.deaf = OWN, dies_on_update, down_s, deaf
        self.forgets_after, self.down_until = forgets_after, 0.0
        self.updates, self.grabs, self.closed = [], 0, False

    def _ask(self, what, timeout_s):
        if self.clock.time() < self.down_until:
            if self.down_until - self.clock.time() > timeout_s:    # not back within the wait for the reply
                self.clock.sleep(timeout_s)
                raise TimeoutError(f"no reply to {what}")
            self.clock.now = self.down_until                        # the request waited in ZeroMQ until it was

    def update(self, params):
        self._ask("update", 15)
        self.updates.append(jetson_cam.view_size(params))
        if self.dies:                       # "ok" first, then the cameras are reopened: that is where it died
            self.dies -= 1
            self.size, self.down_until = OWN, self.clock.time() + self.down_s
        elif not self.deaf:
            self.size = jetson_cam.view_size(params)
        self.clock.sleep(3.0)
        return {"ok": True, "id": 1}

    def grab(self, led=None, off_after=True, on_ack=None):
        self._ask("ping", 3)
        self.grabs += 1
        if on_ack:
            on_ack()
        img = np.full((self.size[1], self.size[0], 3), 90, np.uint8)
        if self.forgets_after is not None and self.grabs == self.forgets_after:
            self.size, self.forgets_after = OWN, None
        return f"TuringMill_cam1_{self.grabs}.png", img

    def light(self, led):
        return led

    def close(self):
        self.closed = True


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(jetson_cam, "time", types.SimpleNamespace(time=c.time, sleep=c.sleep))
    return c


def test_the_size_of_a_view_and_of_a_frame():
    assert jetson_cam.view_size(BASE) == OWN and jetson_cam.view_size(VIEW) == PRINT
    assert jetson_cam.view_size(BASE, cam=0) == (1000, 1000)
    assert jetson_cam.frame_size(np.zeros((500, 1500, 3), np.uint8)) == OWN


def test_an_update_that_is_answered_ok_is_no_proof_of_the_view(clock):
    # the fault itself: "ok", and then every frame is SymbolicTM's crop
    cam = FakeServer(clock, dies_on_update=1, down_s=31.0)
    assert cam.update(VIEW)["ok"] is True
    clock.sleep(230)                                   # the first park of spool_holder came 3 min 50 s later
    assert jetson_cam.frame_size(cam.grab()[1]) == OWN


def test_set_view_gives_a_frame_of_the_view(clock):
    cam = FakeServer(clock)
    got = cam.set_view(VIEW)
    assert got["size"] == PRINT and got["tries"] == 1 and cam.updates == [PRINT]
    assert jetson_cam.frame_size(got["frame"][1]) == PRINT


def test_set_view_sends_the_view_again_to_a_server_that_died_on_it(clock):
    cam = FakeServer(clock, dies_on_update=1, down_s=31.0)
    said = []
    got = cam.set_view(VIEW, say=said.append)
    assert got["size"] == PRINT and got["tries"] > 1
    assert cam.size == PRINT and cam.updates[-1] == PRINT
    assert said and "not in force" in said[0] and "no frame after the update" in said[0]
    assert clock.time() - 1000.0 < jetson_cam.VIEW_WAIT_S     # well inside the wait


def test_set_view_raises_when_the_frames_stay_another_size(clock):
    cam = FakeServer(clock, deaf=True)
    said = []
    with pytest.raises(jetson_cam.WrongView, match="1600x1200.*the frame is 1500x500"):
        cam.set_view(VIEW, wait_s=30, say=said.append)
    assert 2 <= len(cam.updates) <= 6 and len(said) == len(cam.updates) - 1
    assert "the update was answered but the frame is 1500x500, not 1600x1200" in said[0]


def test_set_view_raises_when_the_server_does_not_answer(clock):
    cam = FakeServer(clock)
    cam.down_until = clock.time() + 10000
    with pytest.raises(jetson_cam.WrongView, match="the update was not answered"):
        cam.set_view(VIEW, wait_s=60)
    assert cam.updates == []


# --- timelapse.py -------------------------------------------------------------------------------------------

def test_the_keeper_reports_a_frame_of_another_size_and_sets_the_view_again(clock):
    cam = FakeServer(clock)
    said = []
    keeper = timelapse.ViewKeeper(cam, VIEW, said.append)
    assert keeper.want == PRINT
    good = keeper.start()["frame"][1]
    assert keeper.ok(good)
    cam.size = OWN                                      # the server restarted: its own settings again
    bad = cam.grab()[1]
    assert not keeper.ok(bad)
    assert keeper.lost("layer_0002_L002.jpg", bad) is True
    assert "WRONG VIEW" in said[0] and "layer_0002_L002.jpg is 1500x500" in said[0] and "1600x1200" in said[0]
    assert "set again" in said[-1] and keeper.ok(cam.grab()[1])


def test_the_keeper_gives_up_setting_the_view_after_three_failures_in_a_row(clock, monkeypatch):
    cam = FakeServer(clock)
    said = []
    keeper = timelapse.ViewKeeper(cam, VIEW, said.append)
    keeper.start()
    cam.size, cam.deaf = OWN, True
    bad = cam.grab()[1]
    for _ in range(timelapse.VIEW_AGAIN_TRIES):
        assert keeper.lost("f.jpg", bad) is False
    assert sum("FAILED" in s for s in said) == timelapse.VIEW_AGAIN_TRIES
    sent = len(cam.updates)
    assert keeper.lost("f.jpg", bad) is False and len(cam.updates) == sent     # the cameras are left alone now
    assert "NOT set again" in said[-1] and "WRONG VIEW" in said[-2]            # but every such frame is reported
    keeper.good()                                                             # a right frame: it may try again
    cam.deaf = False
    assert keeper.lost("f.jpg", bad) is True
    # the last frame of a timelapse is reported and nothing more is sent
    sent = len(cam.updates)
    assert keeper.lost("layer_9999_final.jpg", bad, again=False) is False and len(cam.updates) == sent


def test_start_view_writes_the_check_frame_and_then_the_ready_file(clock, tmp_path):
    (tmp_path / timelapse.VIEW_READY).write_text("{}")             # left by an earlier run
    said = []
    assert timelapse.start_view(timelapse.ViewKeeper(FakeServer(clock), VIEW, said.append), str(tmp_path), said.append)
    ready = json.loads((tmp_path / timelapse.VIEW_READY).read_text())
    assert ready["size"] == [1600, 1200] and ready["tries"] == 1 and ready["frame"] == timelapse.VIEW_CHECK
    assert cv2.imread(str(tmp_path / timelapse.VIEW_CHECK)).shape[:2] == (1200, 1600)
    assert "print view in force" in said[-1] and "1600x1200" in said[-1]


def test_start_view_says_no_and_leaves_no_ready_file_when_the_view_cannot_be_had(clock, tmp_path):
    (tmp_path / timelapse.VIEW_READY).write_text("{}")             # must not pass for this run's
    said = []
    keeper = timelapse.ViewKeeper(FakeServer(clock, deaf=True), VIEW, said.append)
    assert timelapse.start_view(keeper, str(tmp_path), said.append) is False
    assert not (tmp_path / timelapse.VIEW_READY).exists() and not (tmp_path / timelapse.VIEW_CHECK).exists()
    assert said[-1].startswith("NOT RECORDING") and "1500x500" in said[-1]


def _frames(tmp_path, sizes):
    frames = tmp_path / "frames"
    frames.mkdir()
    lines = []
    for i, (w, h) in enumerate(sizes, start=1):
        name = f"layer_{i:04d}_L{i:03d}.jpg"
        cv2.imwrite(str(frames / name), np.full((h // 5, w // 5, 3), 30 * i, np.uint8))
        rec = {"seq": i, "file": name, "size": [w, h]}
        if (w, h) != PRINT:
            rec["wrong_view"] = True
        lines.append(json.dumps(rec))
    (tmp_path / "frames.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(frames), str(tmp_path / "frames.jsonl")


def test_a_frame_that_is_not_the_print_view_is_left_out_of_the_movie(tmp_path):
    frames, records = _frames(tmp_path, [PRINT, OWN, PRINT, PRINT])
    assert timelapse.wrong_view_frames(records) == {"layer_0002_L002.jpg"}
    paths, late = timelapse.movie_frames(frames, records)
    assert [os.path.basename(p) for p in paths] == ["layer_0001_L001.jpg", "layer_0003_L003.jpg", "layer_0004_L004.jpg"]
    assert late == [] and len(os.listdir(frames)) == 4             # the file itself stays
    video = timelapse.make_video(frames, str(tmp_path / "movie.mp4"), 12, records, ffmpeg=None)
    assert video["frames"] == 3 and video["wrong_view"] == ["layer_0002_L002.jpg"]
    said = []
    timelapse.say_video(said.append, video)
    assert any("NOT the print view" in s and "layer_0002_L002.jpg" in s for s in said)
    # frames.jsonl from before this check (spool_holder's) has no such mark: the movie is made as it was
    assert timelapse.wrong_view_frames(None) == set()


class _Duet:
    """A print of three layers, then idle (no --park: the layer counter is the trigger)."""
    def __init__(self, host, timeout=None):
        self.polls = 0

    def connect(self):
        pass

    def disconnect(self):
        pass

    def model(self, key, flags="", **kw):
        if key == "state.status":
            self.polls += 1
            return "processing" if self.polls <= 3 else "idle"
        if key == "move.axes":
            return [{"letter": "Z", "userPosition": round(0.2 * min(self.polls, 3), 2)}]
        if key == "job":
            return {"layer": min(self.polls, 3)}
        if key == "heat.heaters":
            return [{"current": 60.0, "active": 60.0}]
        return {}


def _run_timelapse(monkeypatch, tmp_path, server):
    monkeypatch.setattr(timelapse.duet, "Duet", _Duet)
    monkeypatch.setattr(timelapse.jetson_cam, "JetsonCam", lambda cam=1, timeout_s=30: server)
    monkeypatch.setattr(timelapse, "find_ffmpeg", lambda: None)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    monkeypatch.setattr(sys, "argv", ["timelapse.py", "192.168.1.14", str(tmp_path), "--poll", "0"])
    return timelapse.main()


def test_a_timelapse_reports_the_frame_taken_after_the_server_lost_the_view_and_sets_it_again(clock, monkeypatch,
                                                                                               tmp_path, capsys):
    cam_ = FakeServer(clock, forgets_after=2)     # the check frame and layer 1 are right; then the server restarts
    assert _run_timelapse(monkeypatch, tmp_path, cam_) is None
    records = [json.loads(ln) for ln in (tmp_path / "frames.jsonl").read_text().splitlines()]
    assert [r["file"] for r in records] == ["layer_0001_L001.jpg", "layer_0002_L002.jpg", "layer_0003_L003.jpg",
                                            "layer_9999_final.jpg"]
    assert [r["size"] for r in records] == [[1600, 1200], [1500, 500], [1600, 1200], [1600, 1200]]
    assert [r.get("wrong_view", False) for r in records] == [False, True, False, False]
    log = (tmp_path / "timelapse.log").read_text()
    assert "print view in force: camera 1 gives 1600x1200 frames" in log
    assert "WRONG VIEW: frame layer_0002_L002.jpg is 1500x500, not the print view 1600x1200" in log
    assert "the print view is set again" in log
    assert "left out of the video, 1 frame(s) that are NOT the print view" in log
    assert (tmp_path / timelapse.VIEW_READY).exists() and (tmp_path / timelapse.VIEW_CHECK).exists()
    assert cam_.updates == [PRINT, PRINT, OWN] and cam_.closed      # set, set again, SymbolicTM's put back


def test_a_timelapse_records_nothing_and_exits_3_when_the_view_cannot_be_had(clock, monkeypatch, tmp_path, capsys):
    cam_ = FakeServer(clock, deaf=True)
    assert _run_timelapse(monkeypatch, tmp_path, cam_) == 3
    assert not (tmp_path / timelapse.VIEW_READY).exists() and not (tmp_path / "frames.jsonl").exists()
    assert os.listdir(tmp_path / "frames") == []
    log = (tmp_path / "timelapse.log").read_text()
    assert "NOT RECORDING" in log and "restore SymbolicTM camserver settings" in log
    assert cam_.updates[-1] == OWN and cam_.closed


def test_spool_holders_evening_now_ends_with_the_print_view(clock, monkeypatch, tmp_path, capsys):
    # the server dies on the timelapse's update, as it did at 18:59:47: the start waits, sends the view again
    # to the server that came back, and only then says it is ready; every frame is the print view
    cam_ = FakeServer(clock, dies_on_update=1, down_s=31.0)
    assert _run_timelapse(monkeypatch, tmp_path, cam_) is None
    records = [json.loads(ln) for ln in (tmp_path / "frames.jsonl").read_text().splitlines()]
    assert len(records) == 4 and all(r["size"] == [1600, 1200] and "wrong_view" not in r for r in records)
    assert json.loads((tmp_path / timelapse.VIEW_READY).read_text())["tries"] > 1
    assert "not in force at try 1" in (tmp_path / "timelapse.log").read_text()


# --- bed.py -------------------------------------------------------------------------------------------------

def test_the_bed_picture_is_a_frame_of_the_print_view_and_the_settings_are_put_back(clock, monkeypatch, tmp_path):
    server = FakeServer(clock, dies_on_update=1, down_s=31.0)       # even with a server that dies on the view
    monkeypatch.setattr(jetson_cam, "JetsonCam", lambda cam=1, timeout_s=30: server)
    out = bed.snapshot(str(tmp_path / "bed_before.jpg"))
    assert cv2.imread(out).shape[:2] == (1200, 1600)
    assert server.updates[-1] == OWN and server.closed


def test_the_bed_picture_is_not_written_when_the_frames_are_not_the_view(clock, monkeypatch, tmp_path):
    server = FakeServer(clock, deaf=True)
    monkeypatch.setattr(jetson_cam, "JetsonCam", lambda cam=1, timeout_s=30: server)
    with pytest.raises(jetson_cam.WrongView, match="the frame is 1500x500"):
        bed.snapshot(str(tmp_path / "bed_before.jpg"))
    assert not (tmp_path / "bed_before.jpg").exists() and server.closed


# --- agent.py -----------------------------------------------------------------------------------------------

class _Proc:
    """A timelapse process: running (None) or stopped with a code; ``on_poll`` is called at each look."""
    def __init__(self, code=None, on_poll=None):
        self.returncode, self.on_poll, self.polls = code, on_poll, 0

    def poll(self):
        self.polls += 1
        if self.on_poll:
            self.on_poll(self)
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode


def test_agent_and_timelapse_agree_on_the_ready_file():
    assert agent.VIEW_READY == timelapse.VIEW_READY
    assert agent.VIEW_READY_WAIT > timelapse.VIEW_WAIT     # timelapse.py gives up by itself first


def test_start_timelapse_removes_an_old_ready_file_and_marks_the_process(monkeypatch, tmp_path):
    (tmp_path / agent.VIEW_READY).write_text("{}")
    monkeypatch.setattr(agent.subprocess, "Popen", lambda cmd: _Proc())
    proc = agent.start_timelapse("host", str(tmp_path), park=True)
    assert proc.view_ready == str(tmp_path / agent.VIEW_READY) and not os.path.exists(proc.view_ready)


def test_the_timelapse_counts_as_running_only_once_the_ready_file_is_there(monkeypatch, tmp_path):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    ready = tmp_path / agent.VIEW_READY

    def write_at_third_look(proc):
        if proc.polls == 3:
            ready.write_text(json.dumps({"size": [1600, 1200], "tries": 2, "frame": "view_check.jpg"}))
    proc = _Proc(on_poll=write_at_third_look)
    proc.view_ready = str(ready)
    assert agent.timelapse_running(proc) is True and proc.polls == 3

    # it stops with exit 3 (the view could not be had): not running, and the reason names the view
    stopped = _Proc(3)
    stopped.view_ready = str(tmp_path / "none.json")
    assert agent.timelapse_running(stopped) is False
    assert "exit 3" in agent.timelapse_not_running(stopped) and "print view" in agent.timelapse_not_running(stopped)

    # it runs on but never shows the view: not running either
    monkeypatch.setattr(agent, "VIEW_READY_WAIT", 0.05)
    silent = _Proc()
    silent.view_ready = str(tmp_path / "none.json")
    assert agent.timelapse_running(silent) is False
    assert "has not shown the print view" in agent.timelapse_not_running(silent)


def test_print_job_does_not_start_a_print_whose_timelapse_does_not_show_the_print_view(fake, sample, monkeypatch,
                                                                                       tmp_path):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    monkeypatch.setattr(duet_usb, "find_port", lambda: None)
    monkeypatch.setattr(agent, "watch", lambda d, poll=3.0: "idle")
    monkeypatch.setattr(agent, "bed_check", lambda job, skip=False, view=None: {"clear": True})
    monkeypatch.setattr(agent.subprocess, "Popen", lambda cmd: _Proc(3))      # timelapse.py: no print view
    tl = tmp_path / "tl"
    tl.mkdir()
    with pytest.raises(SystemExit, match="does not give the print view.*not starting the print"):
        agent.print_job(client(fake), sample, 2, "auto", "size", True, str(tl), 0, job=str(tmp_path))
    assert not any(g.startswith("M32") for g in fake.gcode_log)

    # with the ready file written by the timelapse, the print starts
    def ready_at_once(proc):
        (tl / agent.VIEW_READY).write_text(json.dumps({"size": [1600, 1200], "tries": 1, "frame": "view_check.jpg"}))
    monkeypatch.setattr(agent.subprocess, "Popen", lambda cmd: _Proc(on_poll=ready_at_once))
    agent.print_job(client(fake), sample, 2, "auto", "size", True, str(tl), 0, job=str(tmp_path))
    assert any(g.startswith("M32") for g in fake.gcode_log)
