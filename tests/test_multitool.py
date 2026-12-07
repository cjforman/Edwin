"""Jobs in two tools, T1 TPU and T2 PLA+: towers first, tool changes written out, the check (no printer).

The owner's rule, carried over from the priming wall: after every park and every tool change the first
plastic lands on the tower of the tool that is printing. PrusaSlicer prints each tool's tower LAST in its
turn; multitool.tower_first moves it to the front, prepare_multi writes each change out in full, and
check_multi refuses a file that is not right. The end-to-end tests run the slicer and skip without it.
"""
import os
import re
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import multitool  # noqa: E402
import prusa  # noqa: E402
import toolchanger  # noqa: E402

needs_prusa = pytest.mark.skipif(not os.path.exists(prusa.PRUSA), reason="PrusaSlicer not installed")
TOOLS = {1: {"standby": 150}, 2: {"standby": 150}}

HEAD = """T-1
M190 S55
G10 P1 S225 R150
G10 P2 S220 R150
M568 P1 A1
M568 P2 A1
G28
G90
M82
G92 E0
; edwin_toolchange next=2 layer=-1 z=0
T2
"""
TAIL = """M107
G91
G1 Z5 F600
G90
G10 P1 S0 R0
G10 P2 S0 R0
T-1
M140 S0
M84
"""
WALL2 = ((105.0, 131.0), (118.0, 122.0))    # T2's tower: outer end, inner end
WALL1 = ((100.0, 160.0), (115.0, 160.0))    # T1's
MARKS = multitool.tower_mark(2, WALL2, 1.67) + "\n" + multitool.tower_mark(1, WALL1, 2.49) + "\n"
# each tool's blocks, the way PrusaSlicer writes them after a retract: travel, prime, feed, extrusion; and the
# retract after each (absolute E, the count set to 0 after it). T2 retracts 0.5 mm, T1 0.8 mm.
TOWER2 = ["G1 X117 Y122.5 F10500", "G1 E.5 F1200", "G1 F1800", "G1 X106 Y130.5 E1"]
PART2 = ["G1 X130 Y80 F10500", "G1 E.5 F1200", "G1 F1800", "G1 X170 Y80 E2"]
TOWER1 = ["G1 X114 Y160 F10500", "G1 E.8 F1200", "G1 F900", "G1 X101 Y160 E1.3"]
PART1 = ["G1 X175 Y80 F10500", "G1 E.8 F1200", "G1 F900", "G1 X175 Y100 E2.8"]
END_TOWER2, END_PART2 = ["G1 E.5 F1200", "G92 E0"], ["G1 E1.5 F1200", "G92 E0"]
END_TOWER1, END_PART1 = ["G1 E.5 F1200", "G92 E0"], ["G1 E2 F1200", "G92 E0"]


def change(tool, z, fan=None):
    """A tool change as the slicer writes it with prusa.multi_toolchanger_gcode: its fan line, if any, before T."""
    return ([";END gcode for filament", f"; edwin_toolchange next={tool} layer=1 z={z}"] + ([fan] if fan else [])
            + [f"T{tool}", "; Filament gcode"])


def layer(z, *turns, retract=None):
    """A layer: the retract of the layer below after ;LAYER_CHANGE, the Z move, then each turn; a turn after the
    first is preceded by its tool change (a (tool, fan) pair). The first travel after a retract has no feed."""
    out = [";LAYER_CHANGE", f";Z:{z}"] + (retract or []) + [f"G1 Z{z} F10500"]
    for i, (tc, body) in enumerate(turns):
        if i:
            out += change(tc[0], z, tc[1])
        elif retract:
            body = [body[0].replace(" F10500", "")] + body[1:]
        out += body
    return out


def gcode(*layers, closing=END_PART1, marks=MARKS):
    return HEAD + "\n".join(ln for la in layers for ln in la) + "\n" + "\n".join(closing) + "\n" + TAIL + marks


FIRST = layer(".35", ((2, None), TOWER2 + END_TOWER2 + PART2 + END_PART2), ((1, None), TOWER1 + END_TOWER1 + PART1))
# as the slicer writes it: in every turn the tower comes last; the last block of each layer is open, its retract
# after the next ;LAYER_CHANGE
LAST = gcode(FIRST,
             layer(".55", ((1, None), PART1 + END_PART1 + TOWER1 + END_TOWER1),
                   ((2, "M106 S66"), PART2 + END_PART2 + TOWER2), retract=END_PART1),
             layer(".75", ((2, None), PART2 + END_PART2 + TOWER2 + END_TOWER2),
                   ((1, None), PART1 + END_PART1 + TOWER1), retract=END_TOWER2),
             closing=END_TOWER1)
# the same, the towers first, as it should be
GOOD = gcode(FIRST,
             layer(".55", ((1, None), TOWER1 + END_TOWER1 + PART1 + END_PART1),
                   ((2, "M106 S66"), TOWER2 + END_TOWER2 + PART2), retract=END_PART1),
             layer(".75", ((2, None), TOWER2 + END_TOWER2 + PART2 + END_PART2),
                   ((1, None), TOWER1 + END_TOWER1 + PART1), retract=END_PART2))


def codes(text):
    return [c for c in (ln.split(";", 1)[0].strip() for ln in text.splitlines()) if c]


def moves(text):
    """The commands with the feed rate taken off the travels: what is printed, in what order."""
    return [c.replace(" F10500", "") if "E" not in c and "Z" not in c else c for c in codes(text)]


# ---- the marks ------------------------------------------------------------------------

def test_tower_marks_read_back():
    assert multitool.towers_of(MARKS) == {2: (WALL2, 1.67, 0.0), 1: (WALL1, 2.49, 0.0)}
    mark = multitool.tower_mark(1, WALL1, 2.49, from_z=0.75)
    assert mark.endswith(",2.49,0.75") and multitool.towers_of(mark) == {1: (WALL1, 2.49, 0.75)}


def test_turns_say_where_each_turns_first_plastic_lands():
    ts = multitool.turns(LAST)
    assert [(t["layer"], t["tool"], t["start"]) for t in ts] == [(2, 1, "layer"), (2, 2, "tool"),
                                                                 (3, 2, "layer"), (3, 1, "tool")]
    assert ts[0]["at"] == ((175.0, 80.0), (175.0, 80.0)) and ts[0]["z"] == 0.55    # T1's prime, on the part
    assert multitool.tower_first_report(LAST) == ([(2, 1), (2, 2), (3, 2), (3, 1)], 4)
    assert multitool.tower_first_report(GOOD) == ([], 4)
    # a tool with no tower mark: its turns count as bad
    only2 = GOOD.replace(multitool.tower_mark(1, WALL1, 2.49) + "\n", "")
    assert multitool.tower_first_report(only2) == ([(2, 1), (3, 1)], 4)


# ---- tower_first --------------------------------------------------------------------------

def test_a_file_the_slicer_wrote_towers_first_is_left_as_it_is():
    assert multitool.tower_first(GOOD) is GOOD
    plain = GOOD.replace(MARKS, "")
    assert multitool.tower_first(plain) is plain                  # no towers: nothing to do
    parked = toolchanger.frame_parks(LAST, brush=False)
    assert multitool.tower_first(parked) is parked                # parks already in: the check refuses it


def test_towers_last_come_out_towers_first_in_both_turns():
    out = multitool.tower_first(LAST)
    assert multitool.tower_first_report(out) == ([], 4)
    assert moves(out) == moves(GOOD)        # the same commands as the file written towers first, nothing else
    before, after = toolchanger._filament(LAST), toolchanger._filament(out)
    assert abs(before[0] - after[0]) < 1e-9 and before[1] == after[1] and after[2] == []
    assert toolchanger._filament_by_height(out) == toolchanger._filament_by_height(LAST)
    c = codes(out)
    i = c.index("G1 Z.55 F10500")
    # T1's tower first, its travel now with its feed rate; then the part, its travel given the feed rate it ran at
    assert c[i + 1:i + 13] == TOWER1 + END_TOWER1 + PART1 + END_PART1
    j = c.index("T2", i)
    # T2's tower was the open last block of the layer: the retract the slicer wrote after the next
    # ;LAYER_CHANGE goes with it, and layer 3 starts retracted, as before
    assert c[j + 1:j + 13] == TOWER2 + END_TOWER2 + PART2 + END_PART2
    assert c[j + 13:j + 15] == ["G1 Z.75 F10500", "G1 X117 Y122.5 F10500"]
    assert not any("edwin:" in ln for ln in out.splitlines())    # only moved: no line of Edwin's own
    assert multitool.tower_first(out) == out


def test_the_fan_for_the_next_layer_stays_at_the_end_of_the_turn():
    src = LAST.replace("G1 X106 Y130.5 E1\n;LAYER_CHANGE\n;Z:.75", "G1 X106 Y130.5 E1\nM106 S99\n;LAYER_CHANGE\n;Z:.75")
    assert src != LAST
    c = codes(multitool.tower_first(src))
    k = c.index("G1 Z.75 F10500")
    assert c[k - 3:k] == END_PART2 + ["M106 S99"]


def test_a_layer_that_carries_on_without_a_retract_starts_retracted_on_the_tower():
    # layer 3 starts a short hop from where layer 2 ended: the slicer carries straight on at the part
    carries = gcode(FIRST,
                    layer(".55", ((1, None), TOWER1 + END_TOWER1 + PART1 + END_PART1),
                          ((2, None), TOWER2 + END_TOWER2 + PART2), retract=END_PART1),
                    [";LAYER_CHANGE", ";Z:.75", "G1 Z.75 F10500", "G1 X170.5 Y80.5", "G1 F1800", "G1 X130 Y80.5 E3",
                     "G1 E2.5 F1200", "G92 E0"] + TOWER2 + END_TOWER2 + change(1, ".75") + TOWER1,
                    closing=END_TOWER1)
    assert multitool.tower_first_report(carries)[0] == [(3, 2)]
    out = multitool.tower_first(carries)
    assert multitool.tower_first_report(out) == ([], 4)
    c = codes(out)
    i = c.index("G1 Z.75 F10500")
    assert c[i - 2:i] == ["G1 E1.50000 F1200", "G92 E0"]           # the layer now starts retracted
    assert c[i + 1:i + 7] == TOWER2 + END_TOWER2
    assert c[i + 7:i + 11] == ["G1 X170 Y80 F10500", "G1 E0.50000 F1200", "G92 E2.00000", "G1 F10500"]
    before, after = toolchanger._filament(carries), toolchanger._filament(out)
    assert abs(before[0] - after[0]) < 1e-9 and before[1] == after[1] and after[2] == []


def test_a_tools_first_turn_starts_with_a_retract_the_slicer_does_not_zero():
    # as PrusaSlicer 2.9.2 wrote peel_pad: T2 changes layer and hands over at once; T1, never used before, is
    # taken to be primed, so its turn opens with a retract and no G92 E0, and its first prime counts from there
    first_turn = ["G1 E-.8 F1200", "G1 Z.75 F10500", "G1 X175 Y80", "G1 E.00001 F1200", "G92 E0", "G1 F900",
                  "G1 X175 Y100 E2", "G1 E1.2 F1200", "G92 E0"] + TOWER1
    src = gcode(layer(".35", ((2, None), TOWER2 + END_TOWER2 + PART2)),
                layer(".55", ((2, None), PART2 + END_PART2 + TOWER2), retract=END_PART2),
                [";LAYER_CHANGE", ";Z:.75"] + END_TOWER2 + ["G1 Z.75 F10500"] + change(1, ".75") + first_turn,
                closing=END_TOWER1)
    assert multitool.tower_first_report(src) == ([(2, 2), (3, 1)], 2)
    out = multitool.tower_first(src)
    assert multitool.tower_first_report(out) == ([], 2)
    c = codes(out)
    i = c.index("T1")
    # the retract stays first; T1's tower gets the count it was written for, and so does the part after it
    assert c[i + 1:i + 9] == ["G1 E-.8 F1200", "G92 E0.00000"] + TOWER1 + END_TOWER1
    assert c[i + 9:i + 12] == ["G92 E-0.80000", "G1 Z.75 F10500", "G1 X175 Y80"]
    before, after = toolchanger._filament(src), toolchanger._filament(out)
    assert abs(before[0] - after[0]) < 1e-9 and before[1] == after[1] and after[2] == [] and after[3] == before[3]
    assert multitool.check_multi(multitool.finish(src, TOOLS), TOOLS)[0] == []


def test_below_its_from_z_a_towers_footprint_is_ordinary_plastic():
    # TPU on a PLA base: T1 starts at 0.6 mm, and below that its tower's footprint is a PLA column printed by T2
    column = ["G1 X113 Y160 F10500", "G1 E.5 F1200", "G1 F1800", "G1 X102 Y160 E1"]
    marks = multitool.tower_mark(2, WALL2, 1.67) + "\n" + multitool.tower_mark(1, WALL1, 2.49, 0.6) + "\n"
    based = gcode(layer(".35", ((2, None), TOWER2 + END_TOWER2 + column + END_TOWER2 + PART2)),
                  layer(".55", ((2, None), PART2 + END_PART2 + column + END_TOWER2 + TOWER2), retract=END_PART2),
                  layer(".75", ((2, None), PART2 + END_PART2 + TOWER2 + END_TOWER2),
                        ((1, None), PART1 + END_PART1 + TOWER1), retract=END_TOWER2),
                  closing=END_TOWER1, marks=marks)
    assert multitool.tower_first_report(based)[0] == [(2, 2), (3, 2), (3, 1)]
    out = multitool.tower_first(based)
    assert multitool.tower_first_report(out) == ([], 3)    # T1 has no turn in layer 2: nothing is asked of it
    c = codes(out)
    i = c.index("G1 Z.55 F10500")
    # T2's tower first; the column stays in its place among the part's blocks
    assert c[i + 1:i + 7] == TOWER2 + END_TOWER2
    assert c[i + 7:i + 19] == PART2 + END_PART2 + column + END_TOWER2
    # the same footprint taken as T1's from the plate up: T2 prints on the other tool's tower
    with pytest.raises(ValueError, match="other tool's tower"):
        multitool.tower_first(based.replace(",2.49,0.6", ",2.49"))


def _bad(old, new, src=LAST):
    out = src.replace(old, new)
    assert out != src
    return out


@pytest.mark.parametrize("src, match", [
    # relative extrusion: the blocks depend on each other
    (_bad("M82\n", "M82\nM83\n"), "relative E"),
    # relative moves inside a turn
    (_bad("G1 Z.55 F10500\nG1 X175 Y80\n", "G1 Z.55 F10500\nG91\nG90\nG1 X175 Y80\n"), "relative moves"),
    # plastic laid down off the layer's height
    (_bad("G1 X175 Y80\nG1 E.8 F1200", "G1 X175 Y80\nG1 Z.65\nG1 E.8 F1200"), "more than one height"),
    # a retract that does not set the count of filament back to 0
    (_bad("G1 X175 Y100 E2.8\nG1 E2 F1200\nG92 E0\nG1 X114", "G1 X175 Y100 E2.8\nG1 E2 F1200\nG1 X114"),
     "without G92 E0"),
    # the tower and the part printed in one go, with no retract between them
    (_bad("G1 X175 Y100 E2.8\nG1 E2 F1200\nG92 E0\nG1 X114 Y160 F10500\nG1 E.8 F1200\nG1 F900\nG1 X101 Y160 E1.3\n"
          "G1 E.5 F1200\nG92 E0\n;END",
          "G1 X175 Y100 E2.8\nG1 X114 Y160 F10500\nG1 F900\nG1 X101 Y160 E3.3\nG1 E2.8 F1200\nG92 E0\n;END"),
     "without a retract between"),
    # T1 lays a line on T2's tower
    (_bad("G1 X175 Y80\nG1 E.8 F1200\nG1 F900\nG1 X175 Y100 E2.8", "G1 X117 Y122.5\nG1 E.8 F1200\nG1 F900\n"
          "G1 X106 Y130.5 E2.8"), "other tool's tower"),
    # T1 goes to the tool change without retracting: its tower, last, cannot be moved from there
    (_bad("G1 X101 Y160 E1.3\nG1 E.5 F1200\nG92 E0\n;END gcode for filament\n; edwin_toolchange next=2",
          "G1 X101 Y160 E1.3\nG92 E0\n;END gcode for filament\n; edwin_toolchange next=2"),
     "changed tool without a retract"),
])
def test_a_turn_that_cannot_be_put_right_is_refused(src, match):
    with pytest.raises(ValueError, match=match):
        multitool.tower_first(src)


# ---- prepare_multi ---------------------------------------------------------------------------------

def test_every_tool_change_is_written_out_in_full():
    out = multitool.prepare_multi(multitool.tower_first(LAST), TOOLS)
    lines = out.splitlines()
    c = codes(out)
    # the first pick-up: the count, the wait, the fan, the brush wipe, the height map; the slicer's layer change,
    # and the bed up to the layer before the first prime
    i = c.index("T2")
    wipe = [ln.split(";")[0].strip() for ln in toolchanger.brush_wipe()]
    assert c[i + 1:i + 4] == ["G92 E0", "M116 P2", "M107"]
    assert c[i + 4:i + 4 + len(wipe)] == wipe and c[i + 4 + len(wipe)] == "G29 S1"
    j = c.index("G1 Z.35 F10500")
    assert c[j + 1:j + 4] == ["G1 X117 Y122.5 F10500", "G1 Z0.35 F1200", "G1 E.5 F1200"]
    # the change to T2 in layer 2: the fan the slicer wrote before the T line is written again after it
    k = c.index("T2", j)
    assert c[k - 1] == "M106 S66"
    assert c[k + 1:k + 5] == ["G92 E0", "M116 P2", "M106 S66", "G29 S1"]
    # the slicer's travel, then the bed back up to the layer, then its prime
    assert c[k + 5:k + 8] == ["G1 X117 Y122.5 F10500", "G1 Z0.55 F1200", "G1 E.5 F1200"]
    # in layer 3 no fan comes before T1: the fan then in force is written again
    m = c.index("T1", c.index("G1 Z.75 F10500"))
    assert c[m + 1:m + 5] == ["G92 E0", "M116 P1", "M106 S66", "G29 S1"]
    assert c[m + 5:m + 7] == ["G1 X114 Y160 F10500", "G1 Z0.75 F1200"]
    # every added line says why
    assert all(multitool.PREPARED in ln or ln.startswith("G29 S1 ;") or "wire brush" in ln or "off the brush" in ln
               for ln in lines if ln not in LAST.splitlines() and ln.strip())
    assert c.count("G1 Z0.55 F1200") == 1 and c.count("G1 Z0.75 F1200") == 1
    assert multitool.prepare_multi(out, TOOLS) is out    # idempotent


# ---- check_multi -------------------------------------------------------------------------------------

def finished():
    return multitool.finish(LAST, TOOLS)


def test_a_good_file_passes_the_check():
    out = finished()
    problems, summary = multitool.check_multi(out, TOOLS)
    assert problems == []
    assert summary[1]["extruding_moves"] == 6 and summary[2]["extruding_moves"] == 6
    assert summary[1]["temp"] == 225 and summary[2]["temp"] == 220
    assert summary["tool_changes"] == 3 and summary["turns"] == 4 and summary["first_tool"] == 2
    assert summary["frame_parks"] == 3 and summary["frame_park_at"] == toolchanger.FRAME_BACK_PARK
    assert summary["towers"] == multitool.towers_of(MARKS)
    assert summary["z"] == (0.35, 0.75)


def _first_after(text, anchor, old, new):
    """``text`` with the first ``old`` after ``anchor`` made ``new``."""
    i = text.index(anchor)
    j = text.index(old, i)
    return text[:j] + new + text[j + len(old):]


MID = "; edwin_toolchange next=2 layer=1 z=.55"    # the change to T2 in layer 2


@pytest.mark.parametrize("breaks, match", [
    (lambda t: t.replace("T-1\n", "", 1), "first command"),
    (lambda t: t[::-1].replace("\n1-T\n", "\n", 1)[::-1], "does not end by parking"),
    (lambda t: t.replace("G10 P1 S0 R0\n", ""), "not set to 0 before the last T-1"),
    (lambda t: t.replace("M568 P1 A1\n", "M568 P1 A1\nT0\nT-1\n"), "selects T0"),
    (lambda t: t.replace("M568 P1 A1\n", "M568 P1 A1\nG10 P0 S200 R150\n"), "heats T0"),
    (lambda t: t.replace("M82\n", "M82\nM83\nM82\n"), "relative extrusion"),
    (lambda t: _first_after(t, MID, "G92 E0 ; edwin_multi", "; G92 E0"), "without G92 E0"),
    (lambda t: _first_after(t, MID, "M116 P2 ;", "; M116 P2 ;"), "without M116 P2"),
    (lambda t: _first_after(t, MID, "G29 S1 ;", "; G29 S1 ;"), "without G29 S1"),
    (lambda t: _first_after(t, MID, "M106 S66 ; edwin_multi", "; M106"), "without M106 or M107"),
    (lambda t: _first_after(t, MID, "G1 Z0.55 F1200", "; G1 Z0.55"), "a Z move back to the layer"),
    (lambda t: _first_after(t, MID, "G1 Z0.55 F1200", "G1 Z0.65 F1200"), "a Z move to the layer's 0.55"),
    (lambda t: t.replace("G10 P1 S225 R150", "G10 P1 S160 R150"), "extrudes before T1 is set"),
    (lambda t: _first_after(t, MID, "G29 S1 ;", "G10 P2 R170\nG29 S1 ;"), "changes T2's temperatures"),
    (lambda t: _first_after(t, MID, "G29 S1 ;", "M140 S60\nG29 S1 ;"), "sets the bed during the print"),
    (lambda t: t.replace("M568 P1 A1\n", "M568 P1 A1\nM203 X1000\n"), "machine's limits"),
    (lambda t: t.replace("G1 X175 Y100 E2.8", "G1 X310 Y100 E2.8"), "leaves the bed"),
    (lambda t: t.replace(";Z:.75", ";Z:61").replace("G1 Z.75 F10500", "G1 Z61 F10500")
     .replace("G1 Z0.75 F1200", "G1 Z61 F1200"), "exceeds 60 mm"),
    (lambda t: t.replace("set global.frameAt = global.frameAt + 1\n", "", 1), "do not tell timelapse.py"),
    (lambda t: _first_after(t, ";Z:.55", "G53 G1 X-10 Y150", "; G53 G1 X-10 Y150"), "there must be one a layer"),
    (lambda t: t.replace("M568 P1 A1\n", "M568 P1 A1\nG2 X1 Y1 I1 J1\n"), "arc move"),
    (lambda t: t.replace("M568 P1 A1\n", "M568 P1 A1\nM104 S200\n"), "without T applies"),
])
def test_the_check_refuses_each_broken_rule(breaks, match):
    out = finished()
    broken = breaks(out)
    assert broken != out
    problems, _ = multitool.check_multi(broken, TOOLS)
    assert any(match in p for p in problems), problems


def test_the_check_refuses_turns_that_start_off_their_tower():
    # the parks added to the file as the slicer wrote it, the towers last: refused, after the parks too
    as_sliced = toolchanger.frame_parks(multitool.prepare_multi(LAST, TOOLS), brush=False)
    problems, summary = multitool.check_multi(as_sliced, TOOLS)
    assert any("do not put their first plastic on the printing tool's tower" in p for p in problems)
    assert any("first plastic after a park is not on T1's tower" in p for p in problems)


def test_finish_refuses_what_it_cannot_put_right():
    with pytest.raises(ValueError, match="relative E"):
        multitool.finish(LAST.replace("M82\n", "M82\nM83\n"), TOOLS)
    with pytest.raises(ValueError, match="no priming tower marks"):
        multitool.finish(LAST.replace(MARKS, ""), TOOLS)


# ---- rehearsal and Z steps ----------------------------------------------------------------------------

def test_the_rehearsal_changes_tools_and_parks_and_prints_nothing():
    text = multitool.rehearsal(TOOLS, {1: 225, 2: 220})
    problems, summary = multitool.check_multi(text, TOOLS, rehearsal=True)
    assert problems == []
    assert summary[1]["extruding_moves"] == summary[2]["extruding_moves"] == 0
    assert summary["tool_changes"] == 6 and summary["frame_parks"] == 7 and summary["first_tool"] == 1
    assert [c for c in codes(text) if re.fullmatch(r"T-?\d+", c)] == ["T-1", "T1", "T2", "T1", "T2", "T1", "T2",
                                                                      "T1", "T-1"]
    assert "G10 P1 S225 R150" in text and "G10 P2 S220 R150" in text
    assert not any(re.search(r"\bE\d*\.?\d", c) and not c.startswith("G92") for c in codes(text))
    # not a rehearsal: it prints nothing, and that is refused
    assert any("no extruding moves" in p for p in multitool.check_multi(text, TOOLS)[0])


PADS = """T-1
G90
M82
G92 E0
;LAYER_CHANGE
;Z:0.35
G1 Z.35 F10500
G1 X10 Y10
G1 E.5 F1200
; printing object pad_a id:0 copy 0
G92 E0
G1 F900
G1 X30 Y10 E1
G1 E.5 F1200
G92 E0
; stop printing object pad_a id:0 copy 0
; printing object pad_b id:1 copy 0
G1 X50 Y10 F10500
G1 E.5 F1200
G1 F900
G1 X70 Y10 E1
; stop printing object pad_b id:1 copy 0
G1 E.5 F1200
G92 E0
T-1
"""


def test_z_steps_print_each_named_object_at_its_own_height():
    out = multitool.z_steps(PADS, {"pad_a": 0.1, "pad_b": -0.05})
    c = codes(out)
    # pad_a: the slicer primed before its label, so the step comes before its first extruding move
    i = c.index("G1 X30 Y10 E1")
    assert c[i - 2:i] == ["G1 F900", "G1 Z0.45"]
    assert c[c.index("G1 X50 Y10 F10500") - 1] == "G1 Z0.35"    # back to the layer after its stop
    # pad_b: after its travel, before its prime
    j = c.index("G1 X50 Y10 F10500")
    assert c[j + 1:j + 3] == ["G1 Z0.3", "G1 E.5 F1200"]
    assert c[c.index("G1 X70 Y10 E1") + 1] == "G1 Z0.35"
    assert out.rstrip().endswith("; edwin_z_steps = pad_a:0.1,pad_b:-0.05")
    with pytest.raises(ValueError, match="single-layer"):
        multitool.z_steps(LAST, {"pad_a": 0.1})


# ---- end to end, with the slicer -------------------------------------------------------------------------

def _box(lo, hi):
    (x0, y0, z0), (x1, y1, z1) = lo, hi
    v = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1),
         (x0, y1, z1)]
    f = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5),
         (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    return v, [list(t) for t in f]


def _tower(wall, width, height, extruder, from_z=0.0, below=3):
    """A tower built as toolchanger.prime_wall_scad builds the wall (straight in X here): the wall and its foot,
    each a volume; below ``from_z`` both are the other material (``below``, the slicer's extruder)."""
    (ox, y), (ix, _) = wall
    fw, fh = toolchanger.PRIME_WALL_FOOT
    x0, x1 = min(ox, ix), max(ox, ix)
    foot = _box((x0 - fw, y - width / 2 - fw, 0), (x1 + fw, y + width / 2 + fw, min(fh, height)))
    vols = [("foot", below if from_z >= fh else extruder, *foot)]
    if from_z:
        vols.append(("column", below, *_box((x0, y - width / 2, 0), (x1, y + width / 2, from_z))))
    vols.append(("wall", extruder, *_box((x0, y - width / 2, from_z), (x1, y + width / 2, height))))
    return vols


def test_stl_in_and_project_out(tmp_path):
    import struct
    import zipfile
    v, f = _box((0, 0, 0), (2, 3, 4))
    tris = [[v[i] for i in face] for face in f]
    ascii_ = tmp_path / "a.stl"
    ascii_.write_text("solid a\n" + "".join("facet normal 0 0 0\nouter loop\n" + "".join(
        f"vertex {x} {y} {z}\n" for x, y, z in t) + "endloop\nendfacet\n" for t in tris) + "endsolid a\n")
    binary = tmp_path / "b.stl"
    binary.write_bytes(b"\0" * 80 + struct.pack("<I", len(tris)) + b"".join(
        struct.pack("<12fH", 0, 0, 0, *[c for p in t for c in p], 0) for t in tris))
    for p in (ascii_, binary):
        verts, faces = prusa.read_stl(str(p))
        assert len(verts) == 8 and len(faces) == 12 and sorted(verts) == sorted(map(tuple, map(
            lambda q: tuple(float(c) for c in q), v)))
    path = prusa.write_project(str(tmp_path / "m.3mf"), [("thing", [("pla", 3, *_box((0, 0, 0), (1, 1, 1))),
                                                                      ("tpu", 2, *_box((1, 0, 0), (2, 1, 1)))])])
    with zipfile.ZipFile(path) as z:
        config = z.read("Metadata/Slic3r_PE_model.config").decode()
        assert z.read("3D/3dmodel.model").decode().count("<triangle ") == 24
    assert '<volume firstid="0" lastid="11">' in config and '<volume firstid="12" lastid="23">' in config
    assert config.count('key="extruder" value="3"') == 1 and config.count('key="extruder" value="2"') == 1


def test_the_two_tool_profile():
    cfg = prusa.multi_profile(TOOLS, 55, {1: os.path.join(prusa.PROFILES, "filament_tpu.ini"),
                                          2: os.path.join(prusa.PROFILES, "filament.ini")})
    assert cfg["retract_length_toolchange"] == "0,0.8,0.5"            # each filament's own retract
    assert cfg["filament_retract_length"] == "0.5,0.8,0.5"            # the camera's slot: PLA's as filler
    assert cfg["temperature"] == "220,225,220" and cfg["filament_type"] == "PLA;FLEX;PLA"
    assert cfg["bed_temperature"] == cfg["first_layer_bed_temperature"] == "55,55,55"
    assert cfg["support_material_extruder"] == cfg["support_material_interface_extruder"] == "3"
    assert cfg["use_relative_e_distances"] == "0" and cfg["wipe_tower"] == "0" and cfg["ooze_prevention"] == "0"
    assert not set(cfg) & set(prusa.CLI_CRASH_KEYS)
    start = cfg["start_gcode"].split("\\n")
    assert [ln.split(";")[0].strip() for ln in start if ln] == [
        "T-1", "M190 S55", "G10 P1 S{first_layer_temperature[1]} R150", "G10 P2 S{first_layer_temperature[2]} R150",
        "M568 P1 A1", "M568 P2 A1", "G28"]
    assert cfg["toolchange_gcode"] == ("; edwin_toolchange next=[next_extruder] layer=[layer_num] z=[layer_z]\\n"
                                       "T[next_extruder]\\n")


@needs_prusa
@pytest.mark.parametrize("base", [0.0, 0.75], ids=["side_by_side", "tpu_on_a_pla_slab"])
def test_end_to_end_a_two_tool_slice_comes_out_towers_first_and_passes(tmp_path, base):
    h = 0.35 + 7 * 0.2    # eight layers
    wall2, wall1 = ((95.0, 140.0), (110.0, 140.0)), ((95.0, 155.0), (110.0, 155.0))
    body = [("pla", 3, *_box((130, 90, 0), (150, 110, h))), ("tpu", 2, *_box((150, 90, base), (170, 110, h)))]
    if base:
        body.append(("slab", 3, *_box((150, 90, 0), (170, 110, base))))
    objects = [("tower_pla", [(f"tower_pla_{n}", e, v, f) for n, e, v, f in _tower(wall2, 1.67, h, 3)]),
               ("tower_tpu", [(f"tower_tpu_{n}", e, v, f) for n, e, v, f in _tower(wall1, 2.49, h, 2, base)]),
               ("coupon", body)]
    model = prusa.write_project(str(tmp_path / "coupon.3mf"), objects)
    ini = prusa.write_ini(str(tmp_path / "coupon.T1T2.multi.ini"), prusa.multi_profile(
        TOOLS, 55, {1: os.path.join(prusa.PROFILES, "filament_tpu.ini"),
                    2: os.path.join(prusa.PROFILES, "filament.ini")}))
    out = prusa.slice_model(model, str(tmp_path / "coupon.T1T2.gcode"),
                            loads=[os.path.join(prusa.PROFILES, p) for p in ("printer.ini", "print.ini", "filament.ini")]
                            + [ini], flags=("dont-arrange",))
    with open(out, encoding="utf-8") as f:
        sliced = f.read()
    assert "T0" not in codes(sliced) and set(re.findall(r"^T(\d)", sliced, re.M)) == {"1", "2"}
    sliced += multitool.tower_mark(2, wall2, 1.67) + "\n" + multitool.tower_mark(1, wall1, 2.49, base) + "\n"
    bad, n = multitool.tower_first_report(sliced)
    assert bad and n > 0                         # as sliced, the towers come last: the reordering has work to do
    moved = multitool.tower_first(sliced)
    assert toolchanger._filament_by_height(moved) == toolchanger._filament_by_height(sliced)
    done = multitool.finish(sliced, TOOLS)
    assert multitool.tower_first_report(done) == ([], n)
    problems, summary = multitool.check_multi(done, TOOLS)
    assert problems == []
    total = int(re.search(r"^; total toolchanges = (\d+)", sliced, re.M).group(1))
    assert summary["tool_changes"] == total > 0
    assert summary["frame_parks"] == sliced.count(";LAYER_CHANGE") == 8
    assert summary["first_tool"] == (2 if base else 1)
