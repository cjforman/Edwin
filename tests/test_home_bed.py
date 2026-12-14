"""Homing before a print and the bed check (fake Duet; the camera is stubbed)."""
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import agent  # noqa: E402
import duet  # noqa: E402
import duet_usb  # noqa: E402
from test_printagent import client, fake, sample  # noqa: E402,F401


def test_home_sends_g28_and_waits_for_homed(fake, monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    fake.homed = False
    d = client(fake)
    assert d.home() == {"X": True, "Y": True, "Z": True}
    assert "G28" in fake.gcode_log


def test_home_refuses_with_a_tool_on_the_carriage(fake):
    fake.homed = False
    fake.current_tool = 2
    d = client(fake)
    with pytest.raises(duet.DuetError, match="T2 is on the carriage"):
        d.home()
    assert "G28" not in fake.gcode_log


def test_print_job_homes_then_checks_the_bed_then_starts(fake, sample, monkeypatch, tmp_path):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    monkeypatch.setattr(duet_usb, "find_port", lambda: None)
    monkeypatch.setattr(agent, "watch", lambda d, poll=3.0: "idle")
    order = []
    monkeypatch.setattr(agent, "bed_check", lambda job, skip=False, view=None: order.append("bed") or {"clear": True})
    fake.homed = False
    d = client(fake)
    agent.print_job(d, sample, 2, "auto", "size", True, None, 0, job=str(tmp_path))
    g28 = next(i for i, g in enumerate(fake.gcode_log) if g == "G28")
    m32 = next(i for i, g in enumerate(fake.gcode_log) if g.startswith("M32"))
    assert g28 < m32 and order == ["bed"]


def test_upload_without_start_does_not_home(fake, sample, monkeypatch, tmp_path):
    monkeypatch.setattr(duet_usb, "find_port", lambda: None)
    fake.homed = False
    d = client(fake)
    with pytest.raises(SystemExit, match="not homed"):
        agent.print_job(d, sample, 2, "auto", "size", False, None, 0, job=str(tmp_path))
    assert "G28" not in fake.gcode_log


def test_bed_check_stops_the_print_when_something_is_on_the_bed(monkeypatch, tmp_path):
    bed = pytest.importorskip("bed")
    monkeypatch.setattr(bed, "snapshot", lambda out: out)
    monkeypatch.setattr(bed, "check", lambda p: {"score": 0.31, "threshold": 0.08, "clear": False})
    with pytest.raises(SystemExit, match="bed not clear"):
        agent.bed_check(str(tmp_path))
    monkeypatch.setattr(bed, "check", lambda p: {"score": 0.02, "threshold": 0.08, "clear": True})
    assert agent.bed_check(str(tmp_path))["clear"]
    assert agent.bed_check(str(tmp_path), skip=True) is None


def test_bed_check_continues_without_a_reference_or_camera(monkeypatch, tmp_path):
    bed = pytest.importorskip("bed")
    monkeypatch.setattr(bed, "snapshot", lambda out: out)
    monkeypatch.setattr(bed, "check", lambda p: (_ for _ in ()).throw(FileNotFoundError("no reference")))
    assert agent.bed_check(str(tmp_path)) is None
    monkeypatch.setattr(bed, "snapshot", lambda out: (_ for _ in ()).throw(TimeoutError("no reply to ping")))
    assert agent.bed_check(str(tmp_path)) is None


def test_bed_score_sees_an_object_but_not_a_change_of_light():
    bed = pytest.importorskip("bed")
    np = pytest.importorskip("numpy")
    rng = np.random.default_rng(1)
    empty = (90 + 20 * rng.random((1200, 1600, 3))).astype(np.uint8)
    empty[:500] = 40  # the back of the printer, darker
    darker = (empty * 0.5).astype(np.uint8)  # same scene, half the light
    with_cube = empty.copy()
    with_cube[700:950, 650:900] = 200  # a bright block on the bed
    assert bed.score(darker, empty) < 0.01
    assert bed.score(with_cube, empty) > bed.THRESHOLD


UNGUARDED_TFREE = ";Drop the bed\nM561\nG90\nG53 G1 Z{global.SafeZ} F1200\n;Move In\nG53 G1 X212.5 Y100 F50000\n"
GUARDED_TFREE = UNGUARDED_TFREE.replace("G53 G1 Z{global.SafeZ} F1200",
                                        duet.PARK_GUARD + "\n  G53 G1 Z{global.SafeZ} F1200")


def test_park_check_refuses_a_tall_part_with_the_unguarded_macro(fake):
    fake.files["0:/sys/tfree2.g"] = UNGUARDED_TFREE.encode()
    d = client(fake)
    with pytest.raises(SystemExit, match="179.2 mm tall .* SafeZ 65.0 mm"):
        agent.park_check(d, 2, 179.15)
    assert "echo global.SafeZ" in fake.gcode_log


def test_park_check_passes_a_short_part_or_a_guarded_macro(fake):
    fake.files["0:/sys/tfree2.g"] = UNGUARDED_TFREE.encode()
    d = client(fake)
    r = agent.park_check(d, 2, 30.0)
    assert r == {"max_z": 30.0, "safe_z": 65.0, "park_guarded": False, "tall": False}
    assert agent.park_check(d, 2, 59.0)["tall"] is False
    fake.files["0:/sys/tfree2.g"] = GUARDED_TFREE.encode()
    assert agent.park_check(d, 2, 179.15) == {"max_z": 179.15, "safe_z": 65.0, "park_guarded": True, "tall": True}


def test_park_check_follows_the_drop_off_into_the_home_macro_it_runs(fake):
    # the Duet on 2026-12-06: tfree2.g guarded, but it homes Y, and homey.g took the bed to SafeZ with no guard
    homey = "M400\nM561\nG90\nG53 G1 H2 Z{global.SafeZ} F1200 ; h2\nG91\nG53 G1 H1 Y-400 F4000\nG90\n"
    fake.files["0:/sys/tfree2.g"] = GUARDED_TFREE.replace(";Move In", "G28 Y\n;Move In").encode()
    fake.files["0:/sys/homey.g"] = homey.encode()
    d = client(fake)
    with pytest.raises(SystemExit, match="or a home macro it runs with G28"):
        agent.park_check(d, 2, 179.15)
    assert agent.park_check(d, 2, 30.0)["tall"] is False        # a short part is not held up by it
    fake.files["0:/sys/homey.g"] = homey.replace("G53 G1 H2 Z", duet.PARK_GUARD + "\n  G53 G1 H2 Z").encode()
    assert agent.park_check(d, 2, 179.15)["park_guarded"] is True
    # a Y home written out in the macro itself, with no move of the bed, is as good
    fake.files["0:/sys/tfree2.g"] = GUARDED_TFREE.replace(";Move In", "G91\nG53 G1 H1 Y-400 F4000\nG90\n;Move In").encode()
    fake.files["0:/sys/homey.g"] = homey.encode()
    assert agent.park_check(d, 2, 179.15)["park_guarded"] is True
    # and a home macro that cannot be read is not trusted
    fake.files["0:/sys/tfree2.g"] = GUARDED_TFREE.replace(";Move In", "G28 Y\n;Move In").encode()
    del fake.files["0:/sys/homey.g"]
    with pytest.raises(SystemExit, match="could not be checked"):
        agent.park_check(d, 2, 179.15)


def test_park_check_refuses_a_tall_part_when_the_macro_cannot_be_read(fake):
    d = client(fake)  # no sys/tfree2.g on the fake
    with pytest.raises(SystemExit, match="could not be checked"):
        agent.park_check(d, 2, 100.0)
    assert agent.park_check(d, 2, 30.0)["park_guarded"] is None


def test_end_gcode_turns_the_heater_off_before_parking():
    import toolchanger
    raw = "G10 S220 P0" + chr(10) + "T2" + chr(10) + "M116" + chr(10) + "G1 X1 Y1 E1" + chr(10) + "M104 S0" + chr(10) + "G28 X0"
    lines = [ln.split(";")[0].strip() for ln in toolchanger.prepare(raw, 2).splitlines()]
    assert lines.index("G10 P2 S0 R0") < lines.index("T-1", 1)
    assert toolchanger.check(toolchanger.prepare(raw, 2), 2)[0] == []


def test_at_night_is_eleven_to_eight():
    def at(h):
        return agent.at_night(time.struct_time((2026, 11, 2, h, 30, 0, 0, 306, 0)))
    assert at(23) and at(0) and at(7) and not at(8) and not at(22) and not at(12)


def _run_print(fake, sample, monkeypatch, tmp_path):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    monkeypatch.setattr(duet_usb, "find_port", lambda: None)
    def finished(d, poll=3.0):  # the job ends while we "watch"
        fake.job_file, fake.status = None, "idle"
        return "idle"
    monkeypatch.setattr(agent, "watch", finished)
    monkeypatch.setattr(agent, "bed_check", lambda job, skip=False, view=None: {"clear": True})
    return agent.print_job(client(fake), sample, 2, "auto", "size", True, None, 0, job=str(tmp_path))


def test_a_print_that_fails_at_night_gets_the_heaters_turned_off(fake, sample, monkeypatch, tmp_path):
    monkeypatch.setattr(agent, "at_night", lambda now=None: True)
    fake.aborted = True
    assert _run_print(fake, sample, monkeypatch, tmp_path) == 1
    after = fake.gcode_log[fake.gcode_log.index(next(g for g in fake.gcode_log if g.startswith("M32"))):]
    assert "G10 P2 S0 R0" in after and "M140 S0" in after


def test_a_print_that_fails_by_day_keeps_its_heat(fake, sample, monkeypatch, tmp_path):
    monkeypatch.setattr(agent, "at_night", lambda now=None: False)
    fake.aborted = True
    assert _run_print(fake, sample, monkeypatch, tmp_path) == 1
    assert "M140 S0" not in fake.gcode_log


def test_a_completed_print_sends_no_extra_heat_off(fake, sample, monkeypatch, tmp_path):
    monkeypatch.setattr(agent, "at_night", lambda now=None: True)
    assert _run_print(fake, sample, monkeypatch, tmp_path) == 0
    assert "M140 S0" not in fake.gcode_log


def test_start_gcode_wipes_the_brush_after_the_tool_is_hot():
    import prusa
    import toolchanger
    raw = "G10 S220 P0" + chr(10) + "T2" + chr(10) + "M116" + chr(10) + "G1 X1 Y1 E1" + chr(10) + "M104 S0"
    lines = [ln.split(";")[0].strip() for ln in toolchanger.prepare(raw, 2).splitlines()]
    i = lines.index("M116 P2")
    assert lines[i + 1] == "G1 X300 Y167.4 F10000"
    assert lines[i + 2:i + 10].count("G1 X341.5 F5000") == 4 and lines[i + 10] == "G1 X280 F10000"
    assert toolchanger.check(toolchanger.prepare(raw, 2), 2)[0] == []
    start = prusa.toolchanger_gcode(2)["start_gcode"]
    assert start.index("M116 P2") < start.index("G1 X341.5") < start.index("G1 Z5 F5000")


def test_check_wants_the_mesh_loaded_after_the_tool_change():
    import toolchanger
    raw = "G10 S220 P0" + chr(10) + "G29 S1" + chr(10) + "T2" + chr(10) + "M116" + chr(10) + "G1 X1 Y1 E1" + chr(10) + "M104 S0"
    text = toolchanger.prepare(raw, 2)
    lines = [ln.split(";")[0].strip() for ln in text.splitlines()]
    assert lines.index("T2") < lines.index("G29 S1") < lines.index("G1 X1 Y1 E1")
    assert lines.count("G29 S1") == 1  # the sliced one is removed
    problems, summary = toolchanger.check(text, 2)
    assert problems == [] and summary["mesh"] is True
    early = text.replace("G29 S1 ;", "; G29 S1").replace("G10 P2 S220 R220 ;", "G29 S1" + chr(10) + "G10 P2 S220 R220 ;")
    problems, _ = toolchanger.check(early, 2)
    assert any("without the height map loaded after T2" in p for p in problems)


def test_mesh_check_probes_again_when_the_map_is_four_months_old(fake, monkeypatch):
    import datetime
    monkeypatch.setattr(time, "sleep", lambda s: None)
    fake.files["0:/sys/heightmap.csv"] = b"old"
    fake.dates = {"0:/sys/heightmap.csv": "2026-04-13T00:41:00"}
    now = datetime.datetime(2026, 11, 2, 12, 0)
    d = client(fake)
    r = agent.mesh_check(d, start=False, now=now)
    assert r["reprobed"] is False and r["age_days"] == 203 and "G29" not in fake.gcode_log
    r = agent.mesh_check(d, start=True, now=now)
    assert r["reprobed"] is True and "G29" in fake.gcode_log and r["probed"].startswith("2026-11-02")
    fake.gcode_log.clear()
    assert agent.mesh_check(d, start=True, now=now)["reprobed"] is False and "G29" not in fake.gcode_log


def test_mesh_check_refuses_to_probe_with_a_tool_on_the_carriage(fake):
    fake.current_tool = 2
    with pytest.raises(duet.DuetError, match="T2 is on the carriage"):
        agent.mesh_check(client(fake), start=True)
    assert "G29" not in fake.gcode_log


def test_watch_cancels_a_print_running_without_the_mesh(fake, sample, monkeypatch):
    monkeypatch.setattr(duet_usb, "find_port", lambda: None)
    d = client(fake)
    d.upload(sample, port="none")
    d.start("part.gcode")
    fake.mesh = "none"
    with pytest.raises(SystemExit, match="mesh bed compensation was off"):
        agent.watch(d, poll=0, sleep=lambda s: None)
    assert "M0" in fake.gcode_log


def test_watch_is_content_with_the_mesh_on(fake, sample, monkeypatch):
    monkeypatch.setattr(duet_usb, "find_port", lambda: None)
    d = client(fake)
    d.upload(sample, port="none")
    d.start("part.gcode")
    polls = []

    def tick(s):
        polls.append(1)
        if len(polls) > 3:
            fake.job_file, fake.status = None, "idle"
    assert agent.watch(d, poll=0, sleep=tick) == "idle"
    assert "M0" not in fake.gcode_log


class _Proc:
    """A timelapse process that has, or has not, stopped already."""
    def __init__(self, code):
        self.returncode = code

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode


def test_the_timelapse_command_names_no_park_position(monkeypatch):
    seen = {}
    monkeypatch.setattr(agent.subprocess, "Popen", lambda cmd: seen.update(cmd=cmd) or _Proc(None))
    agent.start_timelapse("host", "out", park=True)
    # the job says when the head has arrived (global.frameAt): timelapse.py is told nothing about where the park is
    # ("--park-at -10,150" was once read by argparse as an option and stopped timelapse.py at once)
    assert seen["cmd"][-3:] == ["host", "out", "--park"]
    agent.start_timelapse("host", "out", park=False, view="v.json")
    assert seen["cmd"][-4:] == ["host", "out", "--view", "v.json"]


def test_print_job_does_not_start_a_print_whose_timelapse_has_stopped(fake, sample, monkeypatch, tmp_path):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    monkeypatch.setattr(duet_usb, "find_port", lambda: None)
    monkeypatch.setattr(agent, "watch", lambda d, poll=3.0: "idle")
    monkeypatch.setattr(agent, "bed_check", lambda job, skip=False, view=None: {"clear": True})
    monkeypatch.setattr(agent, "start_timelapse", lambda *a, **k: _Proc(2))
    with pytest.raises(SystemExit, match="timelapse stopped as soon as it started"):
        agent.print_job(client(fake), sample, 2, "auto", "size", True, str(tmp_path / "tl"), 0, job=str(tmp_path))
    assert not any(g.startswith("M32") for g in fake.gcode_log)
    # one that runs: the print starts
    monkeypatch.setattr(agent, "timelapse_running", lambda proc, wait=4.0: True)
    monkeypatch.setattr(agent, "start_timelapse", lambda *a, **k: _Proc(0))
    agent.print_job(client(fake), sample, 2, "auto", "size", True, str(tmp_path / "tl"), 0, job=str(tmp_path))
    assert any(g.startswith("M32") for g in fake.gcode_log)


def test_print_job_sets_the_park_counters_to_zero_before_the_print(fake, monkeypatch, tmp_path):
    from test_frame_parks import SLICED
    monkeypatch.setattr(time, "sleep", lambda s: None)
    monkeypatch.setattr(duet_usb, "find_port", lambda: None)
    monkeypatch.setattr(agent, "watch", lambda d, poll=3.0: "idle")
    monkeypatch.setattr(agent, "bed_check", lambda job, skip=False, view=None: {"clear": True})
    monkeypatch.setattr(agent, "timelapse_running", lambda proc, wait=4.0: True)
    started = {}
    monkeypatch.setattr(agent, "start_timelapse",
                        lambda host, out, park=False, view=None: started.update(park=park, at=dict(fake.globals))
                        or _Proc(None))
    p = tmp_path / "widget.T2.gcode"
    p.write_text(SLICED, newline="\n")              # a sliced file: the parks, and their signal, are added to it
    fake.globals.update(frameAt=17.0, frameLeft=17.0)   # left on the Duet by the job before
    agent.print_job(client(fake), str(p), 2, "auto", "size", True, str(tmp_path / "tl"), 0, job=str(tmp_path))
    start = next(i for i, g in enumerate(fake.gcode_log) if g.startswith("M32"))
    assert {"set global.frameAt = 0", "set global.frameLeft = 0"} <= set(fake.gcode_log[:start])
    # and what the wait for the picture goes by: no picture yet, no park unanswered, the longest wait
    assert {"global frameShot = 0", "global frameMiss = 0",
            f"global frameWait = {agent.toolchanger.FRAME_WAIT_MS}"} <= set(fake.gcode_log[:start])
    # the timelapse is told the job signals its parks, and finds both counters at 0 when it starts
    assert started["park"] and started["at"]["frameAt"] == 0 and started["at"]["frameLeft"] == 0


# --- where the machine stands for a picture of the bed ------------------------------------------------------
#
# 2026-12-13: at the home park (X150 Y-49) the gantry's rail crosses the camera's view of the bed, and a bed
# that the owner had lowered 50 mm for some gluing looked nothing like the bed at SafeZ. The reference is taken
# with the head at the back left and the bed at SafeZ, its pose is written beside it, and a picture taken
# anywhere else is not compared.

class Machine:
    """A Duet for bed.to_pose: where the head and bed are, and what was sent."""
    def __init__(self, x=150.0, y=-49.0, z=65.0, status="idle", homed=True, tool=-1):
        self.pos, self.state, self.homed, self.tool, self.sent = {"X": x, "Y": y, "Z": z}, status, homed, tool, []

    def status(self):
        return {"status": self.state, "homed": {a: self.homed for a in "XYZ"}, "current_tool": self.tool}

    def model(self, key, flags=""):
        if key == "move.axes":
            return [{"letter": a, "machinePosition": v} for a, v in self.pos.items()]
        return {"SafeZ": 65.0} if key == "global" else {}

    def gcode(self, code, wait_reply=2.0):
        self.sent.append(code)
        for w in code.split():
            if code.startswith("G53 G1") and w[0] in "XYZ":
                self.pos[w[0]] = float(w[1:])


def test_the_head_goes_to_the_back_left_for_the_picture_and_the_bed_is_not_moved():
    import bed
    m = Machine()
    assert bed.to_pose(m, say=lambda s: None, sleep=lambda s: None) == {"X": -10.0, "Y": 150.0, "Z": 65.0}
    assert m.sent == ["G90", "G53 G1 X-10 Y150 F6000"]
    m.sent.clear()
    bed.to_pose(m, say=lambda s: None)                          # already there: nothing is sent
    assert m.sent == []
    low = Machine(z=115.0)
    assert bed.to_pose(low, say=lambda s: None, sleep=lambda s: None)["Z"] == 115.0 and not any("Z" in g for g in low.sent)


@pytest.mark.parametrize("machine, why", [(Machine(homed=False), "not homed"), (Machine(status="processing"), "not idle")])
def test_nothing_is_sent_for_the_picture_on_a_printer_that_is_busy_or_not_homed(machine, why):
    import bed
    with pytest.raises(ValueError, match=why):
        bed.to_pose(machine, say=lambda s: None)
    assert machine.sent == []


def test_a_picture_taken_elsewhere_is_not_compared_with_the_reference():
    import bed
    ref = {"X": -10.0, "Y": 150.0, "Z": 65.0}
    assert bed.pose_differs({"X": -10.0, "Y": 150.0, "Z": 65.0}, ref) is None
    assert bed.pose_differs({"X": -10.4, "Y": 150.3, "Z": 65.0}, ref) is None          # within a millimetre
    low = bed.pose_differs({"X": -10.0, "Y": 150.0, "Z": 115.0}, ref)
    assert "Z115" in low and "Z65" in low and "does not raise a bed it has not seen empty" in low
    assert "X150" in bed.pose_differs({"X": 150.0, "Y": -49.0, "Z": 65.0}, ref)        # the home park: the rail
    assert bed.pose_differs({"X": 150.0, "Y": -49.0, "Z": 115.0}, {}) is None          # a reference with no pose
    assert bed.pose_differs({"X": None, "Y": None, "Z": None}, ref) is None            # a Duet that gives no place


def test_the_reference_is_taken_at_the_pose_and_the_pose_is_written_beside_it(monkeypatch, tmp_path):
    import bed
    monkeypatch.setattr(time, "sleep", lambda s: None)
    shots = []
    monkeypatch.setattr(bed, "snapshot", lambda out: shots.append(out) or out)
    m = Machine(z=115.0)                                         # as the owner left it on 2026-12-13
    out, pos = bed.take_reference(m, say=lambda s: None, out=str(tmp_path / "empty.jpg"),
                                  pose_file=str(tmp_path / "empty.json"))
    assert m.sent == ["G90", "G53 G1 X-10 Y150 F6000", "G53 G1 Z65 F1200"] and shots == [out]
    assert bed.reference_pose(str(tmp_path / "empty.json")) == {"X": -10.0, "Y": 150.0, "Z": 65.0} == pos
    assert bed.reference_pose(str(tmp_path / "none.json")) is None


def test_print_job_goes_to_the_pose_before_the_bed_picture(fake, sample, monkeypatch, tmp_path):
    monkeypatch.setattr(duet_usb, "find_port", lambda: None)
    monkeypatch.setattr(agent, "watch", lambda d, poll=3.0: "idle")
    seen = []
    monkeypatch.setattr(agent, "bed_check", lambda job, skip=False, view=None:
                        seen.append(list(fake.gcode_log)) or {"clear": True})
    agent.print_job(client(fake), sample, 2, "auto", "size", True, None, 0, job=str(tmp_path))
    assert len(seen) == 1 and "G53 G1 X-10 Y150 F6000" in seen[0]          # sent before the picture was taken


def test_print_job_does_not_compare_a_picture_of_a_bed_that_stands_lower_than_the_reference(fake, sample, monkeypatch,
                                                                                         tmp_path, capsys):
    monkeypatch.setattr(duet_usb, "find_port", lambda: None)
    monkeypatch.setattr(agent, "watch", lambda d, poll=3.0: "idle")
    monkeypatch.setattr(agent, "bed_pose", lambda d: "the machine is at Z115 and the empty-bed reference was taken at Z65")
    checked = []
    monkeypatch.setattr(agent, "bed_check", lambda job, skip=False, view=None: checked.append(skip))
    agent.print_job(client(fake), sample, 2, "auto", "size", True, None, 0, job=str(tmp_path))
    assert checked == [] and "cannot be compared with the empty-bed reference" in capsys.readouterr().out
    assert any(g.startswith("M32") for g in fake.gcode_log)                 # as without a reference: it goes on
    fake.status = "idle"                                                    # that job has ended
    agent.print_job(client(fake), sample, 2, "auto", "size", True, None, 0, job=str(tmp_path), bed_clear=True)
    assert checked == [True]                                                # --bed-clear: no pose, no picture
