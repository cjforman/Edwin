"""The timelapse park: the G-code that sends the head to the corner at each layer change (no printer)."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import agent  # noqa: E402
import duet  # noqa: E402
import part  # noqa: E402
import toolchanger  # noqa: E402

HEAD = """T-1
M190 S60
G10 P2 S220 R220
G28
T2
M116 P2
G1 X300 Y167.4 F10000
G29 S1
G1 Z5 F5000
G90
M82
G92 E0
"""
TAIL = """G91
G1 Z5 F600
G90
G10 P2 S0 R0
T-1
"""
# two layers the way PrusaSlicer writes them: retract, G92 E0, Z, travel, prime
SLICED = HEAD + """;LAYER_CHANGE
;Z:0.35
G1 E-.5 F1200
G92 E0
G1 Z.35 F10500
G1 X136.231 Y36.546
G1 E.5 F1200
G1 X140 Y36.546 E1.0 F1800
G1 X140 Y40 E1.5
;LAYER_CHANGE
;Z:0.55
G1 E1.0 F1200
G92 E0
G1 Z.55 F10500
G1 X150 Y45
G1 E.5 F1200
G1 X155 Y45 E1 F1800
""" + TAIL
STAGE = "G53 G1 X258.1 Y123.1 F10000"       # machine coordinates: level with the brush, over the bed
PARK = "G53 G1 X319.6 Y123.1 F5000"         # out along X through the brush to its far end
STAGE_BACK = "G53 G1 X258.1 Y123.1 F5000"   # and back through it
PRIME_F = "F{36000 / max(exists(global.frameDwell) ? global.frameDwell : %d, 30)}" % toolchanger.FRAME_DWELL_MS
DWELL = "G4 P{exists(global.frameDwell) ? global.frameDwell : %d}" % toolchanger.FRAME_DWELL_MS
# the job's signal to timelapse.py: the head has arrived (after the M400), the stand is over
AT = "set global.frameAt = global.frameAt + 1"
LEFT = "set global.frameLeft = global.frameAt"
MAKE = ["if !exists(global.frameAt)", "global frameAt = 0",     # the first park of a file makes the globals
        "if !exists(global.frameLeft)", "global frameLeft = 0",
        "if !exists(global.frameShot)", "global frameShot = 0",
        "if !exists(global.frameMiss)", "global frameMiss = 0",
        "if !exists(global.frameWait)", "global frameWait = %d" % toolchanger.FRAME_WAIT_MS,
        "if !exists(global.frameDwell)", "global frameDwell = %d" % toolchanger.FRAME_DWELL_MS]
# the head stands until timelapse.py says it has the picture (global.frameShot), or the wait runs out; after
# three parks with no answer it stands for the plain dwell instead; then the park is counted answered or not
WHILE = "while global.frameShot < global.frameAt && iterations * 50 < global.frameWait"
COUNT = ["if global.frameShot < global.frameAt", "set global.frameMiss = global.frameMiss + 1",
         "else", "set global.frameMiss = 0"]
WAIT = ["if global.frameMiss < 3", WHILE, "G4 P50", "else", "G4 P{global.frameDwell}"] + COUNT
WAIT_STOOD = ["if global.frameMiss < 3", WHILE, "G4 P50"] + COUNT    # after the slow prime: no dwell on top


def codes(text):
    return [c for c in (ln.split(";", 1)[0].strip() for ln in text.splitlines()) if c]


def test_a_park_follows_the_z_move_of_every_layer_change():
    out = codes(toolchanger.frame_parks(SLICED))
    for z, travel, make in (("G1 Z.35 F10500", "G1 X136.231 Y36.546", MAKE), ("G1 Z.55 F10500", "G1 X150 Y45", [])):
        i = out.index(z)
        # stage, through the brush, wait until it is there, say so, stand until the picture is taken, say it is
        # over, back through the brush, feed rate back, the slicer's own travel
        want = [STAGE, PARK, "M400"] + make + [AT] + WAIT + [LEFT, STAGE_BACK, "G1 F10500", travel]
        assert out[i + 1:i + 1 + len(want)] == want
    # nothing else added: the slicer had retracted and primes itself
    assert len(out) == len(codes(SLICED)) + 2 * (7 + len(WAIT)) + len(MAKE)


def test_the_job_says_it_has_arrived_only_after_the_moves_are_done_and_before_it_leaves():
    text = toolchanger.frame_parks(SLICED)
    lines = text.splitlines()
    for i, ln in enumerate(lines):
        if ln == AT:    # the M400 is the last command before it: the signal cannot run ahead of the trip
            before = [c for c in (b.split(";", 1)[0].strip() for b in lines[:i]) if c and c not in MAKE]
            assert before[-1] == "M400"
    assert text.count(AT) == text.count(LEFT) == toolchanger.frame_signal_count(text) == 2
    assert text.index(AT) < text.index(WHILE) < text.index(LEFT)
    # the lines that make the counters keep their indent, the body of the "if", through a USB upload (M28)
    kept = duet.m28_lines(text)
    assert "  global frameAt = 0" in kept and "  global frameLeft = 0" in kept
    assert all(len(ln) < 200 for ln in kept)
    # and so does the wait: the loop inside its "if", the short dwell inside the loop
    i = kept.index("if global.frameMiss < 3")
    assert kept[i + 1:i + 5] == ["  " + WHILE, "    G4 P50", "else", "  G4 P{global.frameDwell}"]
    assert kept[i + 5:i + 9] == [COUNT[0], "  " + COUNT[1], COUNT[2], "  " + COUNT[3]]
    assert max(len(ln) for ln in kept) < 100    # well inside the firmware's line length
    assert toolchanger._words(WHILE[5:]) == {}  # no word of the loop's test is read as an axis or a feed rate
    # a file with parks that do not signal (sliced before the signal) is refused: its frames could not be timed
    old = "\n".join(ln for ln in lines if "global" not in ln.split(";", 1)[0]) + "\n"
    assert toolchanger.frame_park_count(old) == 2 and toolchanger.frame_signal_count(old) == 0
    assert any("do not tell timelapse.py" in p for p in toolchanger.check(old, 2)[0])


def test_every_park_waits_for_the_picture_and_the_check_counts_them():
    # teeth_collars' second print, 2026-12-06: the head stood 0.8 s and four pictures came 3 to 5 s late
    text = toolchanger.frame_parks(SLICED)
    assert toolchanger.frame_wait_count(text) == toolchanger.frame_park_count(text) == 2
    problems, summary = toolchanger.check(text, 2)
    assert problems == [] and summary["frame_park_waits"] == 2
    # the release (timelapse.py sets frameShot) is looked for only between the signal and the leaving
    lines = [c for c in (ln.split(";", 1)[0].strip() for ln in text.splitlines()) if c]
    for i, ln in enumerate(lines):
        if ln == WHILE:
            assert lines[i - 2] == AT and lines[i + 1] == "G4 P50" and LEFT in lines[i:i + 9]
    # a file of this morning, whose parks signal and stand for a fixed time, still passes: it is not refused
    fixed = text
    for ln in text.splitlines():
        code = ln.split(";", 1)[0].strip()
        if code in WAIT and code != "G4 P{global.frameDwell}":
            fixed = fixed.replace(ln + "\n", "", 1)
    problems, summary = toolchanger.check(fixed, 2)
    assert problems == [] and summary["frame_parks"] == 2 and summary["frame_park_waits"] == 0
    # a file where only some parks wait was put together by hand: refused
    half = text.replace("  " + WHILE, "  while false", 1)
    assert any("wait for the picture and the others do not" in p for p in toolchanger.check(half, 2)[0])


def test_parked_gcode_passes_the_checks_and_is_counted():
    text = toolchanger.frame_parks(SLICED)
    problems, summary = toolchanger.check(text, 2)
    assert problems == [] and summary["frame_parks"] == 2
    assert toolchanger.check(SLICED, 2)[1]["frame_parks"] == 0
    assert toolchanger.frame_park_count(text) == 2
    # the parks are found without comments, as the Duet keeps the file after a USB upload
    assert toolchanger.frame_park_count("\n".join(duet.m28_lines(text))) == 2


def test_parks_are_added_once():
    text = toolchanger.frame_parks(SLICED)
    assert toolchanger.frame_parks(text) == text


def test_gcode_without_layer_markers_is_left_alone():
    plain = SLICED.replace(";LAYER_CHANGE\n", "")
    assert toolchanger.frame_parks(plain) == plain


def test_the_park_retracts_and_returns_when_the_slicer_did_neither():
    # no retract before the layer change, and the layer starts where the last one ended
    text = HEAD + """G1 X150 Y45 F10500
G1 X155 Y45 E1 F1800
;LAYER_CHANGE
G1 Z.55 F10500
G1 X160 Y45 E1.5 F1800
""" + TAIL
    out = codes(toolchanger.frame_parks(text))
    i = out.index("G1 Z.55 F10500")
    # retract at the print, prime at the park (slowly), wait for the picture, come back, print at once
    want = (["G1 E0.40000 F1200", STAGE, PARK, "M400"] + MAKE + [AT, "G1 E1.00000 " + PRIME_F, "M400"] + WAIT_STOOD
            + [LEFT, STAGE_BACK, "G1 X155 Y45 F10000", "G1 F10500", "G1 X160 Y45 E1.5 F1800"])
    assert out[i + 1:i + 1 + len(want)] == want
    assert toolchanger.check("\n".join(out), 2)[0] == []


def test_the_park_primes_beyond_the_brush_and_the_slicers_travel_brings_the_head_back():
    # the tube's case: no retract at the layer change, then the slicer's travel to the layer's start
    text = HEAD + """G1 X150 Y45 F10500
G1 X155 Y45 E1 F1800
;LAYER_CHANGE
G1 Z.55 F10500
G1 X156 Y46
G1 X160 Y46 E1.5 F1800
""" + TAIL
    out = codes(toolchanger.frame_parks(text))
    i = out.index("G1 Z.55 F10500")
    want = (["G1 E0.40000 F1200", STAGE, PARK, "M400"] + MAKE + [AT, "G1 E1.00000 " + PRIME_F, "M400"] + WAIT_STOOD
            + [LEFT, STAGE_BACK, "G1 F10500", "G1 X156 Y46"])    # no return to the old spot, no prime at the print
    assert out[i + 1:i + 1 + len(want)] == want
    assert toolchanger.check("\n".join(out), 2)[0] == []


def test_prepared_gcode_adds_the_parks_to_a_file_without_them(tmp_path):
    job = tmp_path / "widget"
    job.mkdir()
    p = job / "widget.T2.gcode"
    p.write_text(SLICED, newline="\n")
    out, summary = agent.prepared_gcode(str(p), 2, job=str(job))
    assert out == str(p) and summary["frame_parks"] == 2
    assert toolchanger.frame_park_count(p.read_text()) == 2
    assert agent.job_frame_park(str(job), "widget", 2) == toolchanger.FRAME_PARK
    assert agent.job_frame_park(str(job), "other", 2) is None
    # a second pass finds them there and rewrites nothing
    before = p.stat().st_mtime_ns
    assert agent.prepared_gcode(str(p), 2, job=str(job))[1]["frame_parks"] == 2 and p.stat().st_mtime_ns == before


def test_the_estimate_counts_the_time_the_parks_take(tmp_path):
    trailer = "; estimated printing time (normal mode) = 10m 0s\n"
    g = tmp_path / "widget.T2.gcode"
    g.write_text(toolchanger.frame_parks(SLICED) + trailer, newline="\n")
    est = part.estimate(str(g), write=False)
    park_s = round(2 * toolchanger.FRAME_PARK_S)
    assert est["frame_parks"] == 2 and est["park_s"] == park_s and est["time_s"] == 600 + park_s
    g.write_text(SLICED + trailer, newline="\n")
    est = part.estimate(str(g), write=False)
    assert est["frame_parks"] == 0 and "park_s" not in est and est["time_s"] == 600


def test_the_dwell_reads_the_duets_variable_and_the_checker_is_not_fooled_by_it():
    # no word of the expression may be read as an axis or a feed rate
    assert toolchanger._words(" P{exists(global.frameDwell) ? global.frameDwell : 3500} X1") == {"X": 1.0}
    assert toolchanger.frame_dwell_code(1200) == "G4 P{exists(global.frameDwell) ? global.frameDwell : 1200}"
    assert len(DWELL) < 200 and ";" not in DWELL    # survives the USB upload as it is
    # the prime's feed rate is an expression too: 0.6 mm in the stand's time, never faster than the retract
    prime = toolchanger.frame_prime_code("E1.00000", 0.6, toolchanger.FRAME_DWELL_MS)
    assert prime == "G1 E1.00000 " + PRIME_F
    assert toolchanger._words(prime[2:]) == {"E": 1.0} and len(prime) < 200 and ";" not in prime


def test_only_the_tool_whose_clearance_was_checked_gets_parks(tmp_path):
    job = tmp_path / "widget"
    job.mkdir()
    p = job / "widget.T1.gcode"
    p.write_text(SLICED.replace("P2", "P1").replace("T2", "T1"), newline="\n")
    out, summary = agent.prepared_gcode(str(p), 1, job=str(job))
    assert summary["frame_parks"] == 0 and toolchanger.frame_park_count(p.read_text()) == 0


def test_the_nozzle_parks_off_the_bed_so_no_print_is_under_it():
    text = toolchanger.frame_parks(SLICED)
    assert not toolchanger.check(text, 2)[1]["frame_park_over_print"]      # the sample prints mid-bed
    corner = toolchanger.frame_parks(SLICED.replace("G1 X155 Y45 E1 F1800", "G1 X299 Y167 E1 F1800"))
    problems, summary = toolchanger.check(corner, 2)
    assert problems == [] and not summary["frame_park_over_print"]         # nor one at the bed's edge by the brush


def test_set_global_makes_the_variable_or_changes_it():
    sent = []

    class D(duet.Duet):
        have = {"SafeZ": 65.0}

        def model(self, key, flags=""):
            return dict(self.have)

        def gcode(self, code, wait_reply=2.0):
            sent.append(code)
            name, value = code.replace("set global.", "").replace("global ", "").split(" = ")
            self.have[name] = float(value)

    d = D("nowhere")
    assert d.set_global("frameDwell", 1500) == 1500 and d.set_global("frameDwell", 900) == 900
    assert sent == ["global frameDwell = 1500", "set global.frameDwell = 900"]
    import pytest
    with pytest.raises(duet.DuetError):
        d.set_global("frame dwell; M112", 1)


def test_a_retract_of_zero_parks_with_no_retract_and_no_prime(monkeypatch):
    """Out and back: no E move of the park's own, and no return when the slicer's travel follows."""
    monkeypatch.setattr(toolchanger, "FRAME_RETRACT", (0.0, 1200))
    src = "\n".join(["G90", "M82", "G1 X100 Y100 E5 F1800", ";LAYER_CHANGE", "G1 Z0.4 F10500",
                     "G1 X101 Y101", "G1 X110 Y101 E6", ""])
    out = toolchanger.frame_parks(src)
    assert toolchanger.frame_park_count(out) == 1
    added = [ln for ln in out.splitlines() if "timelapse:" in ln]
    assert not any(ln.split(";")[0].split()[:2][1:] and " E" in ln.split(";")[0] for ln in added)
    assert not any("back to where it was" in ln or "prime" in ln or "retract" in ln for ln in added)
    # with no travel next, the head still comes back, unprimed
    src2 = src.replace("G1 X101 Y101\n", "")
    added2 = [ln for ln in toolchanger.frame_parks(src2).splitlines() if "timelapse:" in ln]
    assert any("back to where it was" in ln for ln in added2)
    assert not any("prime" in ln or "retract for the park" in ln for ln in added2)


# a walled job the way PrusaSlicer writes it: the layer ends on the part with a retract, the next starts on the wall
WALL = ((105.0, 131.0), (118.0, 122.0))    # outer end, inner end
WALL_SRC = HEAD + """;LAYER_CHANGE
G1 E-.5 F1200
G92 E0
G1 Z.35 F10500
G1 X130 Y80
G1 E.5 F1200
G1 X170 Y80 E2 F1800
G1 X117 Y122.5 F10500
G1 X106 Y130.5 E2.5 F1800
;LAYER_CHANGE
G1 E2 F1200
G92 E0
G1 Z.55 F10500
G1 X117 Y122.5
G1 E.5 F1200
G1 X106 Y130.5 E1 F1800
G1 E.5 F1200
G1 X130 Y80 F10500
G1 E1 F1200
G1 X170 Y80 E2 F1800
""" + TAIL + toolchanger.prime_wall_mark(WALL, 2.15) + "\n"
BACK = "G53 G1 X-10 Y150 F10000"


def test_a_job_with_a_priming_wall_parks_at_the_back_left_and_primes_on_the_wall():
    assert toolchanger.prime_wall_of(WALL_SRC) == (WALL, toolchanger.PRIME_WALL_WIDTH)
    out = toolchanger.frame_parks(WALL_SRC)
    problems, summary = toolchanger.check(out, 2)
    assert problems == [] and summary["frame_parks"] == 2
    assert summary["frame_park_at"] == toolchanger.FRAME_BACK_PARK == toolchanger.frame_park_point(out)
    assert summary["prime_wall_not_first"] == [] and summary["prime_wall_layers"] == 1
    kinds = [ln.split("timelapse:")[1].strip() for ln in out.splitlines() if "timelapse:" in ln]
    # the slicer had retracted: straight to the park, the signal, the wait for the picture, and nothing else
    one = ["park at the back left, out of the picture", "wait until it is there",
           "the head is at the park: the frame can be taken",
           "stand until timelapse.py says it has the picture, or the wait runs out",
           "the stand is over, the head leaves the park", "the feed rate as it was"]
    assert kinds == (one[:2] + ["the globals the job and timelapse.py signal with, made here if the Duet has none"]
                     + one[2:] + one)
    c = codes(out)
    i = c.index("G1 Z.55 F10500")
    assert c[i + 1:i + 8 + len(WAIT)] == ([BACK, "M400", AT] + WAIT
                                           + [LEFT, "G1 F10500", "G1 X117 Y122.5", "G1 E.5 F1200"])
    assert STAGE not in c and PARK not in c


def test_the_check_tells_when_a_layer_does_not_start_on_the_wall():
    swapped = WALL_SRC.replace("""G1 X117 Y122.5
G1 E.5 F1200
G1 X106 Y130.5 E1 F1800
G1 E.5 F1200
G1 X130 Y80 F10500
G1 E1 F1200
G1 X170 Y80 E2 F1800
""", """G1 X130 Y80
G1 E.5 F1200
G1 X170 Y80 E1.5 F1800
G1 E1 F1200
G1 X117 Y122.5 F10500
G1 E1.5 F1200
G1 X106 Y130.5 E2 F1800
""")
    assert swapped != WALL_SRC
    assert toolchanger.prime_wall_first(swapped) == ([2], 1)
    assert toolchanger.prime_wall_first(SLICED) is None    # no wall, nothing to check


def test_at_the_back_left_the_park_retracts_and_primes_where_it_left_off_when_the_slicer_did_not():
    src = WALL_SRC.replace("G1 E2 F1200\nG92 E0\nG1 Z.55 F10500\nG1 X117 Y122.5\nG1 E.5 F1200\nG1 X106 Y130.5 E1 F1800",
                           "G1 Z.55 F10500\nG1 X117 Y122.5\nG1 X106 Y130.5 E3 F1800")
    assert src != WALL_SRC
    c = codes(toolchanger.frame_parks(src))
    i = c.index("G1 Z.55 F10500")
    assert c[i + 1:i + 10 + len(WAIT)] == (["G1 E1.90000 F1200", BACK, "M400", AT] + WAIT
                                            + [LEFT, "G1 X106 Y130.5 F10000", "G1 E2.50000 F1200", "G1 F10500",
                                               "G1 X117 Y122.5"])
    # the layer below ended on the wall, so that prime lands on the wall: the rule holds, nothing to move
    assert toolchanger.prime_wall_first(src)[0] == [] and toolchanger.wall_first(src) == src


def test_the_priming_wall_lies_towards_the_back_left_park_clear_of_the_part():
    import math
    lo, hi = (130.0, 80.0), (170.0, 120.0)
    (ox, oy), (ix, iy) = toolchanger.prime_wall(lo, hi)
    gap = math.hypot(max(lo[0] - ix, 0.0), max(iy - hi[1], 0.0))
    assert abs(gap - toolchanger.PRIME_WALL_GAP) < 0.01                 # its inner end is that clear of the part
    assert abs(math.hypot(ox - ix, oy - iy) - toolchanger.PRIME_WALL_LEN) < 1e-6
    assert ox < ix < lo[0] and oy > iy and ox > 0 and oy < 200          # on the bed, on the park's side
    px, py = toolchanger.FRAME_BACK_PARK_NOZZLE                         # and on the line from the part to the park
    assert abs((ox - 150.0) * (py - 100.0) - (oy - 100.0) * (px - 150.0)) < 1e-6
    assert toolchanger.prime_wall((5.0, 150.0), (60.0, 198.0)) is None  # a part in that corner: no room
    # a tall part gets a wider wall
    assert toolchanger.prime_wall_width(10.0) == toolchanger.PRIME_WALL_WIDTH < toolchanger.prime_wall_width(80.0)
    scad = toolchanger.prime_wall_scad("D:/jobs/tube/tube.stl", (150.0, 100.0, 0.0), ((ox, oy), (ix, iy)), 10.0)
    assert 'import("D:/jobs/tube/tube.stl")' in scad and scad.count("cube(") == 2


def test_slicing_with_the_wall_puts_it_in_the_model_and_marks_the_file(tmp_path, monkeypatch):
    job = tmp_path / "tube"
    job.mkdir()
    stl = job / "tube.stl"
    stl.write_text("solid tube\nendsolid tube\n")
    seen = {}

    def fake_openscad(scad, out, extra=(), defines=()):
        seen["scad"] = open(scad).read()
        open(out, "w").write("solid walled\nendsolid walled\n")
        return []

    def fake_slice(model, out, loads=(), overrides=None, flags=()):
        seen.update(model=model, overrides=overrides, flags=flags)
        open(out, "w", newline="\n").write(WALL_SRC.split(toolchanger.PRIME_WALL_MARK)[0])
        return out

    info = {"size_x": 40.0, "size_y": 40.0, "size_z": 2.15, "min_x": -20.0, "max_x": 20.0,
            "min_y": -20.0, "max_y": 20.0, "min_z": 0.0}
    monkeypatch.setattr(part, "openscad", fake_openscad)
    monkeypatch.setattr(part, "info", lambda p: info)
    monkeypatch.setattr(agent.prusa, "slice_model", fake_slice)
    monkeypatch.setattr(agent, "default_profiles", lambda tool, job, name: ["p.ini"])
    out = agent.slice_model(str(stl), [], 2, job=str(job))    # the wall is the rule
    text = open(out).read()
    assert seen["model"].endswith("tube.walled.stl") and seen["flags"] == ("dont-arrange",)
    assert "translate([150.0000, 100.0000, 0.0000])" in seen["scad"]     # the part where the slicer would put it
    (ox, oy), (ix, iy) = toolchanger.prime_wall((130.0, 80.0), (170.0, 120.0))
    found, width = toolchanger.prime_wall_of(text)
    assert abs(found[0][0] - ox) < 0.001 and abs(found[1][1] - iy) < 0.001 and width == toolchanger.PRIME_WALL_WIDTH
    assert toolchanger.frame_park_point(text) == toolchanger.FRAME_BACK_PARK
    assert agent.job_frame_park(str(job), "tube", 2) == toolchanger.FRAME_BACK_PARK
    # without the wall: the brush park, the slicer left to place the part
    out = agent.slice_model(str(stl), [], 2, job=str(job), wall=False)
    assert seen["model"].endswith("tube.stl") and seen["flags"] == ()
    assert toolchanger.frame_park_point(open(out).read()) == toolchanger.FRAME_PARK
