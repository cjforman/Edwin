"""The pick-up check: after every pick-up the job waits to be told the tool is on the head (no camera, no printer).

recorder_v3p, 2026-12-12: tpre2.g drove into the dock and out again without T2, RepRapFirmware reported T2 as
selected, and the job "printed" four layers in twenty minutes onto a bare plate. Nothing looked. Here the job's
own lines are run by a small reader of RepRapFirmware's if / while / set (Job), the corner camera is a fake
that shows the head with or without the tool, and the Duet is test_printagent's.
"""
import json
import os
import re
import sys
import time

import cv2
import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import agent  # noqa: E402
import duet_usb  # noqa: E402
import jetson_cam  # noqa: E402
import timelapse  # noqa: E402
import toolchanger  # noqa: E402
import toolcheck  # noqa: E402
from test_printagent import client, fake, sample  # noqa: E402,F401
from test_view_guard import _Proc  # noqa: E402

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(HERE, "imagingParams_symbolictm.json")) as _f:
    BASE = json.load(_f)
with open(os.path.join(HERE, "cam1_print_view.json")) as _f:
    VIEW = dict(BASE, **json.load(_f))
T = toolchanger

SLICED = """T-1 ; drop off whatever is on the carriage (camera T0)
M190 S60 ; bed
G10 P2 S220 R220 ; preheat T2 in its dock
G28 ; home all axes, no tool attached
T2 ; pick up the print tool
M116 P2 ; wait for T2
G29 S1 ; load the height map
G1 Z0.2 F5000
G1 X100 Y100 F9000
G1 X120 Y100 E1.0 F1800
G91
G1 Z5 F600 ; lift clear of the part
G90
G10 P2 S0 R0 ; T2 heater off before the park
T-1 ; park the print tool
M140 S0 ; bed off
"""


def codes(text):
    return [c for c in (ln.split(";", 1)[0].strip() for ln in text.splitlines()) if c]


# --- the job's lines ----------------------------------------------------------------------------------------

def test_the_check_follows_every_pick_up_and_no_drop_off():
    out = T.pickup_checks(SLICED)
    lines = out.splitlines()
    i = lines.index("T2 ; pick up the print tool")
    assert lines[i + 1].startswith("; toolcheck: T2") and lines[i + 2] == "M400"
    assert T.pickup_count(out) == 1 and T.pickup_check_count(out) == 1
    assert codes(out).index(T.pickup_check_ask_line()) < codes(out).index("M116 P2")    # before the wait for heat
    assert T.pickup_checks(out) == out                                                    # once only
    two = T.pickup_checks("T-1\nT1\nG1 X1\nT2\nG1 X2\nT-1\n")
    assert T.pickup_count(two) == 2 and T.pickup_check_count(two) == 2
    assert two.count("if !exists(global.toolCheck)") == 1      # the globals are made at the first check only
    assert "set global.toolWant = 1" in two and "set global.toolWant = 2" in two
    assert T.pickup_checks("T-1\nG1 X1\n") == "T-1\nG1 X1\n"   # no pick-up: the file is left alone


def test_no_line_of_the_check_is_too_long_for_the_firmware():
    assert max(len(c) for c in codes("\n".join(T.pickup_check_code(2, first=True)))) < 160   # RRF reads 200


def test_the_files_own_check_still_passes_and_counts_the_checked_pick_ups():
    problems, before = T.check(SLICED, 2)
    assert problems == [] and before["pickups"] == 1 and before["pickup_checks"] == 0
    problems, summary = T.check(T.pickup_checks(SLICED), 2)
    # the heaters-off lines of the failure branch are not taken for the print's own temperature
    assert problems == [] and summary["tool_temp"] == 220 and summary["pickup_checks"] == 1
    half = "T-1\nT2\n" + "\n".join(T.pickup_check_code(2, True)) + "\nT-1\nT2\nT-1\n"
    assert any("1 of the 2 pick-ups are checked" in p for p in T.check(half, 2)[0])


class Abort(Exception):
    pass


class Job:
    """RepRapFirmware's if / while / set / global / abort, enough to run the check's lines.

    ``on_dwell(job)`` is called at every G4, with the milliseconds waited so far in ``job.ms``: the place
    where timelapse.py answers. Everything else the block sends is kept in ``sent``.
    """
    def __init__(self, globals_=None, on_dwell=None):
        self.g, self.on_dwell, self.sent, self.ms = dict(globals_ or {}), on_dwell, [], 0

    def value(self, expr, iterations=0):
        e = re.sub(r"!\s*exists\(global\.(\w+)\)", r"('\1' not in G)", expr)
        e = re.sub(r"exists\(global\.(\w+)\)", r"('\1' in G)", e)
        e = re.sub(r"global\.(\w+)", r"G['\1']", e).replace("&&", " and ").replace("||", " or ")
        return eval(e, {"G": self.g, "iterations": iterations})

    def run(self, lines):
        rows = [(len(ln) - len(ln.lstrip()), ln.split(";", 1)[0].strip()) for ln in lines]
        self._block([r for r in rows if r[1]], 0)
        return self

    def _body(self, rows, i):
        j = i + 1
        while j < len(rows) and rows[j][0] > rows[i][0]:
            j += 1
        return rows[i + 1:j], j

    def _block(self, rows, _depth):
        i = 0
        while i < len(rows):
            _, code = rows[i]
            if code.startswith("if "):
                body, i = self._body(rows, i)
                if self.value(code[3:]):
                    self._block(body, _depth + 1)
                continue
            if code.startswith("while "):
                body, i = self._body(rows, i)
                n = 0
                while self.value(code[6:], n):
                    self._block(body, _depth + 1)
                    n += 1
                continue
            if code.startswith("set global."):
                name, expr = code[len("set global."):].split("=", 1)
                assert name.strip() in self.g, f"set of a global that does not exist: {code}"
                self.g[name.strip()] = self.value(expr)
            elif code.startswith("global "):
                name, expr = code[len("global "):].split("=", 1)
                assert name.strip() not in self.g, f"global made twice: {code}"
                self.g[name.strip()] = self.value(expr)
            elif code.startswith("abort"):
                raise Abort(code)
            elif code.startswith("G4 P"):
                self.ms += int(code[4:])
                if self.on_dwell:
                    self.on_dwell(self)
            else:
                self.sent.append(code)
            i += 1


CHECK = T.pickup_check_code(2, first=True)


def test_a_print_started_without_edwin_does_not_wait():
    job = Job().run(CHECK)                                   # a Duet with none of the globals: they are made
    assert job.g["toolCheck"] == 0 and job.g["toolAsk"] == 0 and job.ms == 0 and job.sent == ["M400"]
    assert Job({**job.g}).run(T.pickup_check_code(2)).ms == 0       # and a later check finds them there


def test_the_job_goes_on_when_it_is_told_the_tool_is_on_the_head():
    def answer_after_8_s(job):
        if job.ms == 8000:
            job.g["toolOk"] = job.g["toolAsk"]
            job.g["toolSeen"] = job.g["toolAsk"]
    job = Job({"toolCheck": 1}, answer_after_8_s).run(CHECK)
    assert job.ms == 8000 and job.g["toolAsk"] == 1 and job.g["toolWant"] == 2 and job.g["toolFault"] == 0
    assert job.sent == ["M400"]                              # no heater is touched


def test_the_job_stops_itself_when_the_tool_is_not_on_the_head():
    def seen_but_not_ok(job):
        if job.ms == 5000:
            job.g["toolSeen"] = job.g["toolAsk"]
    job = Job({"toolCheck": 1}, seen_but_not_ok)
    with pytest.raises(Abort, match="T2 was not seen on the head"):
        job.run(CHECK)
    assert job.ms == 5000 and job.g["toolFault"] == 1
    assert job.sent == ["M400", "M568 P2 S0 R0 A0", "M140 S0"]      # both heaters off, and not one move


def test_the_job_stops_itself_when_nobody_answers():
    job = Job({"toolCheck": 1})
    with pytest.raises(Abort):
        job.run(CHECK)
    assert job.ms == T.TOOL_WAIT_MS and job.g["toolFault"] == 1 and "M140 S0" in job.sent


def test_a_second_pick_up_needs_its_own_answer():
    job = Job({"toolCheck": 1}, lambda j: j.g.update(toolOk=j.g["toolAsk"], toolSeen=j.g["toolAsk"]))
    job.run(CHECK)                                           # the first: answered
    job.on_dwell = lambda j: j.g.update(toolSeen=j.g["toolAsk"])    # the second: looked at, not on the head
    with pytest.raises(Abort):
        job.run(T.pickup_check_code(1))
    assert job.g["toolAsk"] == 2 and job.g["toolOk"] == 1 and job.g["toolWant"] == 1


# --- the judge ----------------------------------------------------------------------------------------------

WINDOW = [2000, 1120, 700, 680]      # T2's, full-sensor pixels
DS = 2


def _scene(seed, tool):
    """A 350 x 340 picture of the window: a background of edges and texture, and a block where the tool hangs."""
    rng = np.random.default_rng(seed)
    img = cv2.GaussianBlur(rng.integers(40, 200, (340, 350, 3)).astype(np.uint8), (0, 0), 2)
    for _ in range(12):     # cables, brackets, the frame: hard edges, as the real window has
        x, y, w, h = (int(v) for v in (rng.integers(0, 300), rng.integers(0, 290), rng.integers(15, 80),
                                       rng.integers(15, 80)))
        img[y:y + h, x:x + w] = rng.integers(30, 230, 3)
    if tool:
        _tool(img, 60, 120)
    else:
        img[60:300, 240:340] = (190, 190, 190)       # the docked tool's plate, a gap beside the head
        img[130:200, 275:300] = (30, 30, 30)         # its keyhole
        img[230:250, 255:325] = (120, 120, 120)
    return img


def _tool(img, y, x):
    """The tool as it hangs on the head, 240 x 140 px with its top left at (y, x): a body with parts, not a flat block."""
    img[y:y + 240, x:x + 140] = (40, 200, 60)
    img[y + 20:y + 90, x + 20:x + 120] = (20, 60, 25)         # the fan
    cv2.circle(img, (x + 70, y + 160), 40, (220, 230, 220), -1)   # the heatsink's face
    img[y + 210:y + 230, x + 10:x + 130] = (90, 90, 200)      # the heater block
    for k in range(4, 240, 12):                               # the heatsink's fins: fine detail, as a real tool has
        img[y + k:y + k + 5, x + 4:x + 136:2] = (25, 90, 35)
    for k in range(6, 140, 14):
        img[y + 100:y + 205, x + k:x + k + 4] = (235, 240, 235)
    return img


def _askew():
    """The tool half on: out of its dock, hanging 90 px low and 30 px out of place on the head."""
    img = _scene(1, True)
    img[60:300, 120:260] = _scene(1, False)[60:300, 120:260]      # what is behind the tool's proper place
    _tool(img, 150, 150)
    return img[:340, :350]


EMPTY, WITH_TOOL = _scene(1, False), _scene(1, True)


def _frame(crop, shift=(0, 0), gain=1.0, size=(1632, 1232)):
    """A half-size frame of the whole sensor with ``crop`` where T2's window is."""
    frame = np.full((size[1], size[0], 3), 70, np.uint8)
    x, y = WINDOW[0] // DS + shift[0], WINDOW[1] // DS + shift[1]
    frame[y:y + crop.shape[0], x:x + crop.shape[1]] = np.clip(crop.astype(np.float32) * gain, 0, 255).astype(np.uint8)
    return frame


def judge(frame, **kw):
    return toolcheck.judge_head(frame, DS, WINDOW, (EMPTY, WITH_TOOL), **kw)[0]


def test_the_judge_tells_the_head_with_the_tool_from_the_head_without():
    assert judge(_frame(WITH_TOOL)) == "with_tool"
    assert judge(_frame(EMPTY)) == "empty"


RECTS = {"head_edge": [2240, 1240, 280, 480], "dock": [2480, 1240, 200, 480]}    # inside the window, both


def test_the_judge_allows_the_lamps_drift_and_with_rectangles_the_parks_jitter():
    assert judge(_frame(WITH_TOOL, gain=1.04)) == "with_tool"
    assert judge(_frame(EMPTY, gain=0.96)) == "empty"
    # every rectangle, and the whole window too, is compared at every offset up to 6 px: a head parked a millimetre off
    assert judge(_frame(WITH_TOOL, shift=(4, -3)), sub_rects=RECTS) == "with_tool"
    assert judge(_frame(EMPTY, shift=(-5, 5)), sub_rects=RECTS) == "empty"
    assert judge(_frame(WITH_TOOL, shift=(4, -3))) == "with_tool"
    assert judge(_frame(EMPTY, shift=(-5, 5))) == "empty"


def _lit(crop, gain, slope):
    """The same scene under another lamp: ``gain`` times as bright, and ``slope`` grey levels brighter from left to right."""
    ramp = np.linspace(-slope / 2.0, slope / 2.0, crop.shape[1], dtype=np.float32)[None, :, None]
    return np.clip(crop.astype(np.float32) * gain + ramp, 0, 255).astype(np.uint8)


def test_the_judge_holds_when_the_light_changes():
    # 2026-12-13: against references a month old every frame of the printer was "uncertain" by grey-level distance
    # (13 to 26 levels from both, tolerance 5), as were SymbolicTM's own frames of three hours before its references
    for gain, slope in ((0.6, 0), (1.5, 0), (0.8, 60), (1.2, -80)):
        assert judge(_frame(_lit(WITH_TOOL, gain, slope))) == "with_tool", (gain, slope)
        assert judge(_frame(_lit(EMPTY, gain, slope))) == "empty", (gain, slope)


def test_anything_else_is_uncertain_and_never_a_pass():
    assert judge(_frame(np.zeros_like(EMPTY))) == "uncertain"       # the lamp off
    assert judge(_frame(np.full_like(EMPTY, 255))) == "uncertain"   # the lamp in the lens
    assert judge(_frame(WITH_TOOL, shift=(40, 0))) == "uncertain"   # the head 8 mm off its park
    assert judge(_frame(_askew())) == "uncertain"                    # the tool hanging low and askew
    hand = WITH_TOOL.copy()
    cv2.ellipse(hand, (200, 150), (110, 70), 30, 0, 360, (150, 170, 220), -1)   # a hand at the tool (2026-12-13)
    assert judge(_frame(hand)) == "uncertain"
    assert judge(np.full((600, 800, 3), 70, np.uint8)) == "uncertain"   # the print view's size: no window in it


def test_each_rectangle_votes_and_one_dissent_is_uncertain():
    rects = RECTS
    assert judge(_frame(WITH_TOOL), sub_rects=rects) == "with_tool"
    assert judge(_frame(EMPTY), sub_rects=rects) == "empty"
    mixed = WITH_TOOL.copy()
    mixed[:, 240:] = EMPTY[:, 240:]                  # the tool on the head AND a plate in the dock
    state, details = toolcheck.judge_head(_frame(mixed), DS, WINDOW, (EMPTY, WITH_TOOL), sub_rects=rects)
    assert state == "uncertain" and {v[0] for v in details.values()} != {"with_tool"}


def test_edwins_own_references_are_there_and_tell_the_two_states():
    cfg = toolcheck.load_config()
    # on since the rehearsal on the printer of 2026-12-13, with references for the three tools that are picked up
    assert cfg["enabled"] is True and toolcheck.unchecked_tools([0, 1, 2, 3], cfg) == [0]
    assert toolcheck.why_unchecked(2, cfg) is None and "no reference pictures of T0" in toolcheck.why_unchecked(0, cfg)
    off = dict(cfg, enabled=False)
    assert toolcheck.unchecked_tools([1, 2], off) == [1, 2] and "switched off" in toolcheck.why_unchecked(2, off)
    assert toolcheck.tool_cfg(cfg, 2)["park"] == [212.5, 150.0]     # where the Duet's tpre2.g ends
    assert toolcheck.tool_cfg(cfg, 3)["park"] == [304.5, 150.0]     # tpre3.g
    assert toolcheck.tool_cfg(cfg, 1)["park"] == [319.6, 123.1]     # where tpost1.g ends its wipe, not tpre1.g's X75 Y150
    for tool in (1, 2, 3):
        x, y, w, h = (v // DS for v in toolcheck.tool_cfg(cfg, tool)["window"])
        for ref, state in zip(toolcheck.load_refs(cfg, tool), ("empty", "with_tool")):
            assert ref.shape[:2] == (h, w)
            frame = np.full((1232, 1632, 3), 70, np.uint8)
            frame[y:y + h, x:x + w] = ref
            assert toolcheck.judge_frame(cfg, tool, frame)[0] == state, (tool, state)
            dim = np.clip(frame.astype(np.float32) * 0.6, 0, 255).astype(np.uint8)      # the lamp turned down
            assert toolcheck.judge_frame(cfg, tool, dim)[0] == state, (tool, state, "dim")
    assert toolcheck.load_config(os.path.join(HERE, "no_such.json")) == {}
    assert toolcheck.unchecked_tools([2], {}) == [2]                 # no config: nothing is checked


# --- the look: toolcheck.check_pickup -------------------------------------------------------------------------

class Cam:
    """The camera server: a frame of whatever view it was last sent; the whole sensor shows ``scene``."""
    def __init__(self, scene=None, deaf=False):
        self.cam, self.size, self.scene, self.deaf = 1, (1600, 1200), scene, deaf
        self.updates, self.grabs = [], []

    def update(self, params):
        self.updates.append(jetson_cam.view_size(params))
        if not self.deaf:
            self.size = jetson_cam.view_size(params)
        return {"ok": True}

    def grab(self, led=None, off_after=True, on_ack=None, downscale=None):
        ds = int(downscale or 1)
        self.grabs.append((self.size, ds))
        if on_ack:
            on_ack()
        if self.size == (3264, 2464) and self.scene is not None:
            return "wide.png", _frame(self.scene, size=(3264 // ds, 2464 // ds))
        return "frame.png", np.full((self.size[1] // ds, self.size[0] // ds, 3), 90, np.uint8)

    set_view = jetson_cam.JetsonCam.set_view

    def light(self, led):
        return led

    def close(self):
        pass


class Printer:
    """The Duet as the look sees it: the head's place, and the globals it is told through."""
    def __init__(self, at=(212.5, 150.0)):
        self.at, self.told = at, []

    def model(self, key, flags="", **kw):
        if key == "move.axes":
            return [{"letter": "X", "machinePosition": self.at[0]}, {"letter": "Y", "machinePosition": self.at[1]},
                    {"letter": "Z", "machinePosition": 65.0}]
        return {}

    def set_existing_global(self, name, value, retries=None):
        self.told.append((name, value))


@pytest.fixture
def cfg(tmp_path):
    """A config with synthetic references for T2, as calib/tool_check.json is laid out."""
    d = tmp_path / "calib" / "tool_check" / "dock2"
    d.mkdir(parents=True)
    cv2.imwrite(str(d / "head_empty.png"), EMPTY)
    cv2.imwrite(str(d / "head_with_tool.png"), WITH_TOOL)
    path = tmp_path / "calib" / "tool_check.json"
    path.write_text(json.dumps({"downscale": 2, "view_wait_s": 12, "tools": {
        "2": {"park": [212.5, 150.0], "window": WINDOW}}}))
    return toolcheck.load_config(str(path))


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)


def look(cam, printer, cfg, tmp_path, tool=2, count=1):
    said = []
    v = toolcheck.check_pickup(cam, printer, cfg, BASE, tool, count, str(tmp_path), said.append)
    return v, " | ".join(said)


def test_a_tool_on_the_head_passes_and_the_frame_is_kept(cfg, tmp_path):
    cam = Cam(WITH_TOOL)
    v, said = look(cam, Printer(), cfg, tmp_path)
    assert v["ok"] and v["state"] == "with_tool" and "T2 is on the head" in said
    assert cam.updates == [(3264, 2464)] and cam.grabs == [((3264, 2464), 2)]   # the whole sensor, shrunk on the Jetson
    assert cv2.imread(str(tmp_path / v["frame"])).shape[:2] == (1232, 1632)
    assert v["frame"].replace("\\", "/") == "toolcheck/pickup_0001_T2_with_tool.jpg"


def test_a_tool_left_in_its_dock_fails(cfg, tmp_path):
    v, said = look(Cam(EMPTY), Printer(), cfg, tmp_path)           # recorder_v3p, 2026-12-12
    assert not v["ok"] and v["state"] == "empty"
    assert "TOOL CHECK FAILED" in said and "still in its dock" in said and "nothing moved" in said
    assert os.path.exists(tmp_path / "toolcheck" / "pickup_0001_T2_empty.jpg")


def test_a_tool_half_on_fails(cfg, tmp_path):
    v, said = look(Cam(_askew()), Printer(), cfg, tmp_path)
    assert not v["ok"] and v["state"] == "uncertain" and "TOOL CHECK FAILED" in said


def test_a_head_that_is_not_at_the_park_fails_without_a_look(cfg, tmp_path):
    cam = Cam(WITH_TOOL)
    v, said = look(cam, Printer(at=(100.9, 51.7)), cfg, tmp_path)
    assert not v["ok"] and v["state"] == "not_at_park" and "X100.9 Y51.7" in said
    assert cam.updates == [] and cam.grabs == []                    # the camera's view was left alone


def test_no_frame_of_the_whole_sensor_fails(cfg, tmp_path):
    v, said = look(Cam(WITH_TOOL, deaf=True), Printer(), cfg, tmp_path)    # the server never takes the view
    assert not v["ok"] and v["state"] == "no_frame" and "TOOL CHECK FAILED" in said


def test_a_tool_with_no_references_is_let_through_and_that_is_said_in_capitals(cfg, tmp_path):
    cam = Cam(EMPTY)
    v, said = look(cam, Printer(), cfg, tmp_path, tool=1)
    assert v["ok"] and v["state"] == "unchecked" and "T1: NOT CHECKED" in said
    assert cam.updates == []


def test_the_job_is_told_ok_first_and_seen_last():
    p = Printer()
    toolcheck.answer(p, 3, True)
    assert p.told == [("toolOk", 3), ("toolSeen", 3)]              # the job's wait ends on toolSeen
    p = Printer()
    toolcheck.answer(p, 4, False)
    assert p.told == [("toolSeen", 4)]


def test_the_question_is_seen_once_and_a_count_left_by_an_earlier_job_sets_nothing_off():
    assert toolcheck.ask_signal({"toolAsk": 3, "toolWant": 2}, None) == (0, 3, 2)     # the first poll
    assert toolcheck.ask_signal({"toolAsk": 4, "toolWant": 2}, 3) == (1, 4, 2)
    assert toolcheck.ask_signal({"toolAsk": 4, "toolWant": 2}, 4) == (0, 4, 2)
    assert toolcheck.ask_signal({}, None) == (0, 0, None)                             # no globals yet
    assert toolcheck.ask_signal({"toolAsk": 1, "toolWant": 1}, 0) == (1, 1, 1)
    assert toolcheck.ask_signal({"toolAsk": 0, "toolWant": -1}, 5) == (0, 0, -1)      # a new job counts from 0


# --- timelapse.py answers the job ------------------------------------------------------------------------------

class _Keeper:
    def __init__(self, cam):
        self.cam, self.starts = cam, 0

    def start(self, wait_s=None):
        self.starts += 1
        return self.cam.set_view(VIEW, wait_s=wait_s or 10)


def test_timelapse_looks_tells_the_job_and_puts_the_print_view_back(cfg, tmp_path):
    cam, printer, said = Cam(WITH_TOOL), Printer(), []
    v = timelapse.pickup_check(cam, printer, _Keeper(cam), cfg, BASE, 2, 1, str(tmp_path), said.append)
    assert v["ok"] and v["told"] and v["view_restored"]
    assert printer.told == [("toolOk", 1), ("toolSeen", 1)]
    assert cam.updates == [(3264, 2464), (1600, 1200)] and cam.size == (1600, 1200)
    rec = [json.loads(ln) for ln in (tmp_path / toolcheck.RECORD).read_text().splitlines()]
    assert rec[0]["state"] == "with_tool" and rec[0]["tool"] == 2 and rec[0]["count"] == 1


def test_timelapse_tells_the_job_of_a_failed_pick_up_at_once(cfg, tmp_path):
    cam, printer, said = Cam(EMPTY), Printer(), []
    v = timelapse.pickup_check(cam, printer, _Keeper(cam), cfg, BASE, 2, 1, str(tmp_path), said.append)
    assert not v["ok"] and printer.told == [("toolSeen", 1)]       # seen, not ok: the job stops itself now
    assert cam.size == (1600, 1200) and any("TOOL CHECK FAILED" in s for s in said)


def test_a_check_that_goes_wrong_itself_is_a_failure_not_a_pass(cfg, tmp_path, monkeypatch):
    def broken(*a, **kw):
        raise ValueError("boom")
    monkeypatch.setattr(toolcheck, "check_pickup", broken)
    cam, printer, said = Cam(WITH_TOOL), Printer(), []
    v = timelapse.pickup_check(cam, printer, _Keeper(cam), cfg, BASE, 2, 1, str(tmp_path), said.append)
    assert not v["ok"] and v["state"] == "error" and printer.told == [("toolSeen", 1)]


class _JobDuet:
    """A print whose job asks about its pick-up of T2 at the second poll, then prints three layers.

    The job as the Duet runs it: it waits at the park until global.toolSeen catches up, and when it is then
    not ok it aborts (the status goes idle and global.toolFault is set).
    """
    def __init__(self, host, timeout=None):
        self.polls, self.layer, self.aborted = 0, 0, False
        self.g = {"toolCheck": 1, "toolAsk": 0, "toolWant": -1, "toolSeen": 0, "toolOk": 0, "toolFault": 0}

    def connect(self):
        pass

    def disconnect(self):
        pass

    def set_existing_global(self, name, value, retries=None):
        self.g[name] = value
        if name == "toolSeen" and self.g["toolOk"] < self.g["toolAsk"]:
            self.aborted, self.g["toolFault"] = True, 1

    def model(self, key, flags="", **kw):
        if key == "global":
            self.polls += 1
            if self.polls == 2:
                self.g.update(toolAsk=1, toolWant=2)
            elif self.polls > 2 and self.g["toolSeen"] >= self.g["toolAsk"] and not self.aborted:
                self.layer += 1
            return dict(self.g)
        if key == "state.status":
            return "idle" if self.aborted or self.layer > 3 else "processing"
        if key == "move.axes":
            return [{"letter": "X", "machinePosition": 212.5}, {"letter": "Y", "machinePosition": 150.0},
                    {"letter": "Z", "userPosition": 0.2 * self.layer, "machinePosition": 65.0}]
        if key == "job":
            return {"layer": min(self.layer, 3) or None}
        if key == "heat.heaters":
            return [{"current": 60.0, "active": 60.0}]
        return {}


def _run(monkeypatch, tmp_path, cam, cfg):
    made = []

    def duet_(host, timeout=None):
        made.append(_JobDuet(host, timeout))
        return made[-1]
    monkeypatch.setattr(timelapse.duet, "Duet", duet_)
    monkeypatch.setattr(timelapse.jetson_cam, "JetsonCam", lambda cam=1, timeout_s=30: cam_)
    monkeypatch.setattr(timelapse.toolcheck, "load_config", lambda path=None: cfg)
    monkeypatch.setattr(timelapse, "find_ffmpeg", lambda: None)
    monkeypatch.setattr(sys, "argv", ["timelapse.py", "192.168.1.14", str(tmp_path), "--poll", "0"])
    cam_ = cam
    timelapse.main()
    return made[0]


def test_a_whole_timelapse_answers_the_pick_up_and_then_records_the_print(cfg, tmp_path, monkeypatch):
    cam = Cam(WITH_TOOL)
    d = _run(monkeypatch, tmp_path, cam, cfg)
    assert d.g["toolOk"] == 1 and d.g["toolSeen"] == 1 and not d.aborted
    records = [json.loads(ln) for ln in (tmp_path / "frames.jsonl").read_text().splitlines()]
    assert len(records) >= 3 and all(r["size"] == [1600, 1200] and "wrong_view" not in r for r in records)
    log = (tmp_path / "timelapse.log").read_text()
    assert "T2 is on the head" in log and "the print view is set again" in log
    # the print view, the whole sensor for the look, the print view again, and SymbolicTM's own at the end
    assert cam.updates == [(1600, 1200), (3264, 2464), (1600, 1200), (1500, 500)]


def test_a_whole_timelapse_of_recorder_v3p_ends_at_the_pick_up(cfg, tmp_path, monkeypatch):
    d = _run(monkeypatch, tmp_path, Cam(EMPTY), cfg)               # T2 stayed in its dock
    assert d.aborted and d.g["toolOk"] == 0 and d.g["toolFault"] == 1 and d.layer == 0     # not one layer "printed"
    log = (tmp_path / "timelapse.log").read_text()
    assert "TOOL CHECK FAILED" in log and "still in its dock" in log
    assert os.path.exists(tmp_path / "toolcheck" / "pickup_0001_T2_empty.jpg")


# --- agent.py ---------------------------------------------------------------------------------------------------

def test_agent_puts_the_check_into_a_file_sliced_before_it_existed(sample, tmp_path):
    with open(sample, encoding="utf-8") as f:
        assert T.pickup_check_count(f.read()) == 0
    path, summary = agent.prepared_gcode(sample, 2, job=str(tmp_path))
    assert summary["pickups"] == summary["pickup_checks"] >= 1
    with open(path, encoding="utf-8") as f:
        assert T.pickup_check_count(f.read()) == summary["pickups"]
    assert agent.prepared_gcode(path, 2, job=str(tmp_path))[0] == path      # and leaves a file that has it alone


@pytest.fixture
def switched_on(monkeypatch):
    """The check as it is once the rehearsal has confirmed T2's references: on for T2, T1 without references."""
    monkeypatch.setattr(toolcheck, "why_unchecked",
                        lambda tool, cfg=None: None if tool == 2 else f"there are no reference pictures of T{tool}")


def test_the_check_is_armed_only_with_a_timelapse_to_answer_it(fake, switched_on):
    d = client(fake)
    summary = {"pickup_checks": 1}
    assert agent.arm_tool_check(d, 2, summary, timelapse=True) is True
    assert fake.globals["toolCheck"] == 1 and fake.globals["toolAsk"] == 0 and fake.globals["toolSeen"] == 0
    assert fake.globals["toolWait"] == T.TOOL_WAIT_MS and fake.globals["toolFault"] == 0
    agent.disarm_tool_check(d)
    assert fake.globals["toolCheck"] == 0
    fake.globals["toolCheck"] = 1                                   # left on by a run that died
    assert agent.arm_tool_check(d, 2, summary, timelapse=False) is False and fake.globals["toolCheck"] == 0
    assert agent.arm_tool_check(d, 2, {"pickup_checks": 0}, timelapse=True) is False


def test_a_tool_that_cannot_be_judged_is_named_before_the_print_and_the_job_does_not_wait(fake, switched_on, capsys):
    assert agent.arm_tool_check(client(fake), 1, {"pickup_checks": 1}, timelapse=True) is False
    assert "the pick-up of T1 is NOT CHECKED" in capsys.readouterr().out
    assert not fake.globals.get("toolCheck")                         # the job runs as it did before the check


def test_as_shipped_the_check_is_on_for_the_tools_with_references(fake, capsys):
    for tool in (1, 2, 3):
        assert agent.arm_tool_check(client(fake), tool, {"pickup_checks": 1}, timelapse=True) is True
        assert fake.globals["toolCheck"] == 1 and "NOT CHECKED" not in capsys.readouterr().out


def test_switched_off_in_the_settings_every_print_says_so(fake, capsys, monkeypatch):
    shipped = toolcheck.load_config()
    monkeypatch.setattr(toolcheck, "load_config", lambda path=None: dict(shipped, enabled=False))
    assert agent.arm_tool_check(client(fake), 2, {"pickup_checks": 1}, timelapse=True) is False
    out = capsys.readouterr().out
    assert "the pick-up of T2 is NOT CHECKED" in out and "switched off" in out
    assert not fake.globals.get("toolCheck")


def _print(fake, sample, monkeypatch, tmp_path, watch):
    monkeypatch.setattr(duet_usb, "find_port", lambda: None)
    monkeypatch.setattr(agent, "watch", watch)
    monkeypatch.setattr(agent, "bed_check", lambda job, skip=False, view=None: {"clear": True})
    tl = tmp_path / "tl"
    tl.mkdir(exist_ok=True)

    def ready_at_once(proc):
        (tl / agent.VIEW_READY).write_text(json.dumps({"size": [1600, 1200], "tries": 1, "frame": "view_check.jpg"}))
    monkeypatch.setattr(agent.subprocess, "Popen", lambda cmd: _Proc(on_poll=ready_at_once))
    return agent.print_job(client(fake), sample, 2, "auto", "size", True, str(tl), 0, job=str(tmp_path))


def test_print_job_arms_the_check_for_the_print_and_takes_it_off_after(fake, sample, monkeypatch, tmp_path,
                                                                      switched_on):
    during = {}

    def watch(d, poll=3.0):
        during.update(fake.globals)
        return "idle"
    _print(fake, sample, monkeypatch, tmp_path, watch)
    assert during["toolCheck"] == 1 and fake.globals["toolCheck"] == 0
    started = next(i for i, g in enumerate(fake.gcode_log) if g.startswith("M32"))
    armed = next(i for i, g in enumerate(fake.gcode_log) if "toolCheck = 1" in g)
    assert armed < started


def test_print_job_says_so_when_the_job_stopped_itself_and_refuses_the_next_print(fake, sample, monkeypatch,
                                                                                  tmp_path, capsys, switched_on):
    def watch(d, poll=3.0):
        fake.globals["toolFault"] = 1                               # the job's own failure branch
        return "idle"
    _print(fake, sample, monkeypatch, tmp_path, watch)
    assert "TOOL CHECK FAILED" in capsys.readouterr().out and fake.globals["toolCheck"] == 0
    sent = len(fake.gcode_log)
    with pytest.raises(SystemExit, match="the last pick-up was not confirmed"):
        _print(fake, sample, monkeypatch, tmp_path, lambda d, poll=3.0: "idle")
    assert not any(g.startswith("M32") for g in fake.gcode_log[sent:])      # nothing was started
    agent.clear_tool_fault(client(fake))                                    # agent.py HOST tool-ok
    assert fake.globals["toolFault"] == 0
    fake.status = "idle"                                                    # the stopped job has ended
    _print(fake, sample, monkeypatch, tmp_path, lambda d, poll=3.0: "idle")
    assert any(g.startswith("M32") for g in fake.gcode_log[sent:])


# --- before a drop-off on the firmware's word ---------------------------------------------------------------
#
# 2026-12-13: after a pick-up that missed, the firmware still said T2 was selected; the next T-1 ran tfree2.g
# with a bare head and the pin locked, and drove it into T2 in its dock (Y stalled, the tool's locking plate
# was pushed in, and the pick-ups after that missed too).

def dropoff(cfg, tmp_path, crop, at=(212.5, 150.0), tool=2, frame=None):
    said, looks = [], []

    def see(cfg, say=print):
        looks.append(1)
        return _frame(crop) if frame is None else frame
    v = toolcheck.check_dropoff(Printer(at), cfg, tool, str(tmp_path / "job"), said.append, look=see)
    return v, looks


def test_a_tool_seen_in_its_dock_is_in_its_dock_wherever_the_head_stands(cfg, tmp_path):
    for at in ((212.5, 150.0), (100.0, 40.0), (319.6, 123.1)):
        v, _ = dropoff(cfg, tmp_path, EMPTY, at=at)
        assert v["state"] == "in_dock" and "T2 is in its dock, not on the head" in v["why"], at
    assert cv2.imread(str(tmp_path / "job" / v["frame"])).shape[:2] == (1232, 1632)     # the frame is kept,
    lines = (tmp_path / "job" / toolcheck.DROPOFF_RECORD).read_text().splitlines()      # and a line for each look
    assert len(lines) == 3 and json.loads(lines[-1])["state"] == "in_dock"


def test_a_tool_on_the_head_counts_only_with_the_head_at_its_park(cfg, tmp_path):
    v, _ = dropoff(cfg, tmp_path, WITH_TOOL)
    assert v["state"] == "on_head" and v["at_park"] is True
    v, _ = dropoff(cfg, tmp_path, WITH_TOOL, at=(100.0, 40.0))       # the same picture, the head said to be elsewhere
    assert v["state"] == "uncertain" and "the head is not at T2's park X212.5 Y150" in v["why"]


def test_a_doubtful_picture_or_none_is_never_in_dock_and_never_on_head(cfg, tmp_path):
    for crop in (_askew(), np.zeros_like(EMPTY), np.full_like(EMPTY, 255)):
        v, _ = dropoff(cfg, tmp_path, crop)
        assert v["state"] == "uncertain" and "neither clearly on the head nor clearly in its dock" in v["why"]

    def no_camera(cfg, say=print):
        raise TimeoutError("no frame within 30 s")
    v = toolcheck.check_dropoff(Printer(), cfg, 2, str(tmp_path / "job"), lambda s: None, look=no_camera)
    assert v["state"] == "no_frame" and "no frame from the corner camera" in v["why"] and v["frame"] is None


def test_a_tool_without_references_is_not_looked_at(cfg, tmp_path):
    v, looks = dropoff(cfg, tmp_path, EMPTY, tool=0)
    assert v["state"] == "unchecked" and "no reference pictures of T0" in v["why"] and looks == []


def test_t1s_dock_rectangle_alone_says_that_t1_is_in_its_dock():
    shipped = toolcheck.load_config()
    t = toolcheck.tool_cfg(shipped, 1)
    x, y, w, h = (v // DS for v in t["window"])
    hx, hy, hw, hh = (v // DS for v in t["sub_rects"]["head"])
    empty, with_tool = toolcheck.load_refs(shipped, 1)

    def frame(ref, head_elsewhere):
        f = np.full((1232, 1632, 3), 70, np.uint8)
        f[y:y + h, x:x + w] = ref
        if head_elsewhere:                                          # what stands where T1's wipe ends: not the head
            f[hy:hy + hh, hx:hx + hw] = np.random.default_rng(1).integers(40, 120, (hh, hw, 3), dtype=np.uint8)
        return f
    assert toolcheck.judge_frame(shipped, 1, frame(empty, True))[0] == "uncertain"      # the pick-up check's rule
    assert toolcheck.judge_dropoff(shipped, 1, frame(empty, True), parked=False)[0] == "in_dock"
    assert toolcheck.judge_dropoff(shipped, 1, frame(empty, False), parked=True)[0] == "in_dock"
    assert toolcheck.judge_dropoff(shipped, 1, frame(with_tool, False), parked=True)[0] == "on_head"
    # T1's dock seen vacant, the head not at its park: the tool is out of its dock, which is all a drop-off needs
    assert toolcheck.judge_dropoff(shipped, 1, frame(with_tool, False), parked=False)[0] == "out_of_dock"
    assert toolcheck.judge_dropoff(shipped, 1, frame(with_tool, True), parked=False)[0] == "out_of_dock"
    assert toolcheck.dock_state(shipped, 1, frame(empty, True))[0] == "docked"
    assert toolcheck.dock_state(shipped, 2, frame(empty, True))[0] is None           # T2 has no dock rectangle


def _seen(monkeypatch, state, why="said by the test", tool=2):
    """The camera's verdict for the guard, without a camera; the calls are counted."""
    calls = []

    def check_dropoff(d, cfg, tool_, out_dir, say, **kw):
        calls.append(tool_)
        return {"tool": tool_, "state": state, "why": why, "frame": None, "at_park": state == "on_head"}
    monkeypatch.setattr(toolcheck, "check_dropoff", check_dropoff)
    return calls


def test_with_no_tool_selected_the_guard_does_not_look_and_sends_nothing(fake, monkeypatch, capsys):
    calls = _seen(monkeypatch, "in_dock")
    assert agent.dropoff_guard(client(fake)) is None
    assert calls == [] and fake.gcode_log == [] and "moves nothing" in capsys.readouterr().out


def test_a_selected_tool_seen_in_its_dock_is_forgotten_with_t_minus_one_p0_and_never_dropped_off(fake, monkeypatch,
                                                                                               capsys):
    fake.current_tool = 2
    _seen(monkeypatch, "in_dock", "T2 is in its dock, not on the head")
    v = agent.dropoff_guard(client(fake))
    assert v["state"] == "in_dock" and fake.gcode_log == ["T-1 P0"] and fake.current_tool == -1
    out = capsys.readouterr().out
    assert "DROP-OFF GUARD" in out and "Sending T-1 P0" in out


def test_a_selected_tool_seen_on_the_head_is_left_to_the_jobs_own_drop_off(fake, monkeypatch, capsys):
    fake.current_tool = 2
    _seen(monkeypatch, "on_head", "T2 is on the head at its park")
    assert agent.dropoff_guard(client(fake))["state"] == "on_head"
    assert fake.gcode_log == [] and fake.current_tool == 2 and "The job's opening T-1 docks it" in capsys.readouterr().out


@pytest.mark.parametrize("state", ["uncertain", "no_frame"])
def test_a_selected_tool_the_camera_cannot_place_stops_everything_and_sends_nothing(fake, monkeypatch, state):
    fake.current_tool = 2
    _seen(monkeypatch, state)
    with pytest.raises(SystemExit, match="Nothing was sent and no print starts"):
        agent.dropoff_guard(client(fake))
    assert fake.gcode_log == [] and fake.current_tool == 2


def test_a_tool_the_camera_cannot_judge_is_said_in_capitals_and_goes_on_as_before(fake, monkeypatch, capsys):
    fake.current_tool = 0                                           # the camera tool: no reference pictures
    _seen(monkeypatch, "unchecked", "there are no reference pictures of T0")
    assert agent.dropoff_guard(client(fake))["state"] == "unchecked"
    assert fake.gcode_log == [] and "DROP-OFF NOT GUARDED" in capsys.readouterr().out


def test_if_the_firmware_keeps_the_tool_after_t_minus_one_p0_nothing_starts(fake, monkeypatch):
    fake.current_tool = 2
    _seen(monkeypatch, "in_dock")
    d = client(fake)
    monkeypatch.setattr(d, "gcode", lambda code, wait_reply=2.0: fake.gcode_log.append(code))   # sent, not obeyed
    with pytest.raises(SystemExit, match="still says T2 is selected"):
        agent.dropoff_guard(d)


def test_print_job_looks_before_it_homes_and_long_before_the_jobs_t_minus_one(fake, sample, monkeypatch, tmp_path,
                                                                             switched_on):
    fake.current_tool, fake.homed = 2, False        # as after the airborne print of 2026-12-13, then motors off
    calls = _seen(monkeypatch, "in_dock")
    _print(fake, sample, monkeypatch, tmp_path, lambda d, poll=3.0: "idle")
    log = fake.gcode_log
    p0, g28 = log.index("T-1 P0"), log.index("G28")
    m32 = next(i for i, g in enumerate(log) if g.startswith("M32"))
    assert calls == [2] and p0 < g28 < m32


def test_print_job_starts_nothing_when_the_camera_cannot_place_the_selected_tool(fake, sample, monkeypatch, tmp_path,
                                                                                switched_on):
    fake.current_tool, fake.homed = 2, False
    _seen(monkeypatch, "uncertain")
    with pytest.raises(SystemExit, match="drop-off guard"):
        _print(fake, sample, monkeypatch, tmp_path, lambda d, poll=3.0: "idle")
    assert not any(g.startswith(("M32", "G28", "T-1")) for g in fake.gcode_log)


# --- taking the reference pictures ----------------------------------------------------------------------------

class Standing(Printer):
    """The printer as take_reference asks about it: idle or not, the firmware's tool, the head's place."""
    def __init__(self, at=(212.5, 150.0), tool=-1, status="idle"):
        super().__init__(at)
        self.tool, self.state = tool, status

    def status(self):
        return {"status": self.state, "current_tool": self.tool, "homed": {a: True for a in "XYZ"}}


def reference(cfg, tmp_path, printer, state, crop, **kw):
    return toolcheck.take_reference(printer, cfg, 2, state, say=lambda s: None, look=lambda cfg, say=print: _frame(crop),
                                    frames_dir=str(tmp_path / "frames"), **kw)


def test_a_reference_is_cut_from_the_window_and_the_whole_frame_is_kept_outside_the_repo(cfg, tmp_path):
    os.remove(toolcheck.reference_path(cfg, 2, "with_tool"))        # T2 with one picture only: nothing to judge by yet
    r = reference(cfg, tmp_path, Standing(tool=2), "with_tool", WITH_TOOL)
    assert r["written"] == toolcheck.reference_path(cfg, 2, "with_tool") and r["was"] is None
    assert np.array_equal(cv2.imread(r["written"]), WITH_TOOL)       # the window's pixels, as the judge will cut them
    assert r["frame"].startswith(str(tmp_path / "frames")) and cv2.imread(r["frame"]).shape[:2] == (1232, 1632)
    assert toolcheck.judge_frame(cfg, 2, _frame(WITH_TOOL))[0] == "with_tool"            # and the pair works again


@pytest.mark.parametrize("printer, state, why", [
    (Standing(status="processing"), "empty", "not idle"),
    (Standing(tool=2), "empty", "needs no tool selected and the head bare"),
    (Standing(tool=-1), "with_tool", "needs T2 selected and on the head"),
    (Standing(at=(150.0, -49.0)), "empty", "not at T2's park X212.5 Y150"),
])
def test_no_reference_is_taken_of_a_machine_that_does_not_stand_as_the_state_says(cfg, tmp_path, printer, state, why):
    before = cv2.imread(toolcheck.reference_path(cfg, 2, state))
    with pytest.raises(ValueError, match=why):
        reference(cfg, tmp_path, printer, state, EMPTY)
    assert np.array_equal(cv2.imread(toolcheck.reference_path(cfg, 2, state)), before)
    assert not (tmp_path / "frames").exists()


def test_a_frame_the_present_references_read_as_the_other_state_is_not_written_unless_forced(cfg, tmp_path):
    with pytest.raises(ValueError, match="read this frame as 'with_tool', not 'empty'"):
        reference(cfg, tmp_path, Standing(), "empty", WITH_TOOL)     # the tool is on the head, whatever the firmware says
    assert np.array_equal(cv2.imread(toolcheck.reference_path(cfg, 2, "empty")), EMPTY)
    assert reference(cfg, tmp_path, Standing(), "empty", EMPTY)["was"] == "empty"
    assert reference(cfg, tmp_path, Standing(), "empty", WITH_TOOL, force=True)["was"] == "with_tool"


def test_a_tool_needs_its_park_and_window_before_a_reference_and_a_state_that_exists(cfg, tmp_path):
    with pytest.raises(ValueError, match='T0 has no "park" and "window"'):
        toolcheck.take_reference(Standing(), cfg, 0, "empty", say=lambda s: None, look=lambda cfg, say=print: _frame(EMPTY))
    with pytest.raises(ValueError, match="state is 'empty', 'with_tool' or 'vacant'"):
        reference(cfg, tmp_path, Standing(), "docked", EMPTY)


def _dock_in_front(cfg):
    """T2's config with a dock rectangle: a tool whose park is in front of its dock, as T0's is."""
    cfg["tools"]["2"]["dock_rect"] = [WINDOW[0] + 40, WINDOW[1] + 40, 300, 300]
    return cfg


def _gone():
    """T2's window with the dock empty and no head in front of it: neither reference."""
    crop = _scene(1, True)
    crop[:, crop.shape[1] // 2:] = 70                                # the head and the tool are elsewhere
    return crop


def test_a_vacant_dock_is_a_picture_of_its_own_for_a_tool_whose_park_is_in_front_of_its_dock(cfg, tmp_path):
    cfg = _dock_in_front(cfg)
    away, near = Standing(at=(150.0, 60.0), tool=2), Standing(at=(212.5, 110.0), tool=2)
    with pytest.raises(ValueError, match="within 60 mm of T2's park"):
        reference(cfg, tmp_path, near, "vacant", _gone())
    with pytest.raises(ValueError, match="needs T2 selected and on the head"):
        reference(cfg, tmp_path, Standing(at=(150.0, 60.0)), "vacant", _gone())
    with pytest.raises(ValueError, match="read its dock as occupied"):
        reference(cfg, tmp_path, away, "vacant", EMPTY)              # the tool is in its dock, whatever the firmware says
    assert not os.path.exists(toolcheck.reference_path(cfg, 2, "vacant"))
    r = reference(cfg, tmp_path, away, "vacant", _gone())
    assert r["written"].endswith("dock_vacant.png") and os.path.exists(r["written"])
    # and with it the guard tells the three: in its dock from anywhere, out of it from anywhere, on the head at the park
    assert toolcheck.judge_dropoff(cfg, 2, _frame(EMPTY), parked=False)[0] == "in_dock"
    assert toolcheck.judge_dropoff(cfg, 2, _frame(_gone()), parked=False)[0] == "out_of_dock"
    assert toolcheck.judge_dropoff(cfg, 2, _frame(WITH_TOOL), parked=True)[0] == "on_head"
    assert toolcheck.judge_dropoff(cfg, 2, _frame(np.zeros_like(EMPTY)), parked=False)[0] == "uncertain"
    # at the park the whole window decides; near the park and not at it, nothing can be said
    assert toolcheck.judge_dropoff(cfg, 2, _frame(EMPTY), parked=True)[0] == "in_dock"
    assert toolcheck.judge_dropoff(cfg, 2, _frame(EMPTY), parked=False, near=True)[0] == "uncertain"
    assert toolcheck.judge_dropoff(cfg, 2, _frame(_gone()), parked=False, near=True)[0] == "uncertain"
    # and the guard works out "near" from where the head is
    v, _ = dropoff(cfg, tmp_path, EMPTY, at=(212.5, 110.0))
    assert v["state"] == "uncertain" and v["near_park"] and not v["at_park"]
    v, _ = dropoff(cfg, tmp_path, EMPTY, at=(150.0, 60.0))
    assert v["state"] == "in_dock" and not v["near_park"]


def test_a_tool_out_of_its_dock_is_left_to_the_jobs_own_drop_off(fake, monkeypatch, capsys):
    fake.current_tool = 1
    _seen(monkeypatch, "out_of_dock", "T1's dock is vacant: the tool is out of it")
    assert agent.dropoff_guard(client(fake))["state"] == "out_of_dock"
    assert fake.gcode_log == [] and fake.current_tool == 1 and "The job's opening T-1 docks it" in capsys.readouterr().out


class MotorsOff(Standing):
    """As after a job's M84: the firmware still gives the last position, and says the axes are not homed."""

    def model(self, key, flags=""):
        axes = super().model(key, flags)
        return [dict(a, homed=False) for a in axes] if key == "move.axes" else axes


def test_a_position_from_motors_that_were_off_is_not_the_heads_place(cfg, tmp_path):
    # found 2026-12-13: after a print the head read "T2 on the head at its park" from a position M84 had left stale
    said = []
    v = toolcheck.check_dropoff(MotorsOff(tool=2), cfg, 2, str(tmp_path / "job"), said.append,
                                look=lambda cfg, say=print: _frame(WITH_TOOL))
    assert v["state"] == "uncertain" and v["at_park"] is False and any("not homed" in s for s in said)
    with pytest.raises(ValueError, match="X and Y not homed"):
        reference(cfg, tmp_path, MotorsOff(tool=2), "with_tool", WITH_TOOL)
    # a tool seen in its dock is still in its dock: that does not depend on the head
    v = toolcheck.check_dropoff(MotorsOff(tool=2), cfg, 2, str(tmp_path / "job"), said.append,
                                look=lambda cfg, say=print: _frame(EMPTY))
    assert v["state"] == "in_dock"



# --- after a job's last drop-off ------------------------------------------------------------------------------
#
# 2026-12-13: fit_rings_spool_ring completed and was reported so; T2 had come off its dock on the job's last
# drop-off and fallen. Nothing looked at the dock after a job.

def after(cfg, tmp_path, crop):
    said = []
    v = toolcheck.check_dropoff(MotorsOff(), cfg, 2, str(tmp_path / "job"), said.append,
                                look=lambda cfg, say=print: _frame(crop), after_job=True)
    return v, said


def test_after_a_job_the_head_is_where_the_job_left_it_though_the_motors_are_off(cfg, tmp_path):
    v, said = after(cfg, tmp_path, EMPTY)
    assert v["state"] == "in_dock" and v["after_job"] is True and v["at_park"] is True and said == []
    assert v["frame"].startswith("docked_") and v["frame"].endswith("_T2_in_dock.jpg")
    assert json.loads((tmp_path / "job" / toolcheck.DROPOFF_RECORD).read_text().splitlines()[-1])["after_job"] is True
    v, _ = after(cfg, tmp_path, WITH_TOOL)      # as the camera read T2 that day: nothing like the tool in its dock
    assert v["state"] == "on_head"
    for crop in (_askew(), np.zeros_like(EMPTY)):
        assert after(cfg, tmp_path, crop)[0]["state"] == "uncertain"


def test_a_tool_seen_back_in_its_dock_after_the_job_is_said_and_nothing_is_sent(fake, monkeypatch, capsys):
    asked = {}

    def check_dropoff(d, cfg, tool, out_dir, say, **kw):
        asked.update(kw, tool=tool)
        return {"tool": tool, "state": "in_dock", "why": "T2 is in its dock, not on the head", "frame": "docked_x.jpg"}
    monkeypatch.setattr(toolcheck, "check_dropoff", check_dropoff)
    v = agent.docked_after(client(fake), 2, "job")
    assert v["state"] == "in_dock" and asked["after_job"] is True and asked["tool"] == 2
    assert fake.gcode_log == [] and not fake.globals.get("toolFault")
    assert "dock look after the job: T2 is in its dock" in capsys.readouterr().out


@pytest.mark.parametrize("state", ["on_head", "out_of_dock", "uncertain"])
def test_a_tool_not_seen_in_its_dock_after_the_job_is_said_in_capitals_and_holds_the_next_print(fake, monkeypatch,
                                                                                               capsys, state):
    _seen(monkeypatch, state)
    v = agent.docked_after(client(fake), 2)
    assert v["state"] == state and fake.globals["toolFault"] == agent.DOCK_FAULT
    assert fake.gcode_log and all(g.startswith(("global ", "set global.")) for g in fake.gcode_log)   # nothing moves
    assert "TOOL NOT IN ITS DOCK" in capsys.readouterr().out
    assert "not seen back in its dock" in agent.tool_fault(client(fake))


@pytest.mark.parametrize("state", ["unchecked", "no_frame"])
def test_a_dock_that_cannot_be_looked_at_is_said_in_capitals_and_is_no_fault(fake, monkeypatch, capsys, state):
    _seen(monkeypatch, state)
    assert agent.docked_after(client(fake), 2)["state"] == state
    assert fake.gcode_log == [] and agent.tool_fault(client(fake)) is None
    assert "DOCK NOT CHECKED after the job" in capsys.readouterr().out


def test_the_look_after_a_job_never_raises_and_is_not_taken_with_a_tool_still_selected(fake, monkeypatch, capsys):
    def broken(*a, **kw):
        raise ValueError("boom")
    monkeypatch.setattr(toolcheck, "check_dropoff", broken)
    assert agent.docked_after(client(fake), 2) is None
    assert "DOCK NOT CHECKED after the job: the look itself went wrong (ValueError: boom)" in capsys.readouterr().out
    calls = _seen(monkeypatch, "on_head")
    fake.current_tool = 2                                   # a job whose end did not drop the tool off
    assert agent.docked_after(client(fake), 2) is None and calls == [] and fake.gcode_log == []


def ended(fake, aborted=False):
    """A watch that sees the job through to its end, as the Duet then tells it."""
    def watch(d, poll=3.0):
        fake.job_file, fake.status, fake.aborted = None, "idle", aborted
        return "idle"
    return watch


def test_print_job_looks_at_the_dock_after_a_job_that_completed_and_holds_the_next_print(fake, sample, monkeypatch,
                                                                                        tmp_path, capsys, switched_on):
    calls = _seen(monkeypatch, "on_head", "T2 is on the head at its park")
    assert _print(fake, sample, monkeypatch, tmp_path, ended(fake)) == 2
    assert calls == [2] and "completed; TOOL NOT IN ITS DOCK; printer idle" in capsys.readouterr().out
    sent = len(fake.gcode_log)
    with pytest.raises(SystemExit, match="not seen back in its dock"):
        _print(fake, sample, monkeypatch, tmp_path, ended(fake))
    assert not any(g.startswith("M32") for g in fake.gcode_log[sent:])      # nothing was started
    agent.clear_tool_fault(client(fake))                                    # agent.py HOST tool-ok
    _seen(monkeypatch, "in_dock", "T2 is in its dock, not on the head")
    assert _print(fake, sample, monkeypatch, tmp_path, ended(fake)) == 0
    assert "TOOL NOT IN ITS DOCK" not in capsys.readouterr().out


def test_a_job_that_did_not_complete_is_not_followed_by_a_look_at_the_dock(fake, sample, monkeypatch, tmp_path,
                                                                          switched_on):
    calls = _seen(monkeypatch, "on_head")
    assert _print(fake, sample, monkeypatch, tmp_path, ended(fake, aborted=True)) == 1 and calls == []


def test_without_a_camera_a_completed_job_is_still_completed_and_the_dock_is_said_not_checked(fake, sample, monkeypatch,
                                                                                             tmp_path, capsys,
                                                                                             switched_on):
    assert _print(fake, sample, monkeypatch, tmp_path, ended(fake)) == 0
    out = capsys.readouterr().out
    assert "DOCK NOT CHECKED after the job: no frame from the corner camera" in out
    assert not fake.globals.get("toolFault")
