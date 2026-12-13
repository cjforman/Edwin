"""The owner's rule: after every timelapse park the first plastic lands on the priming wall (no printer).

PrusaSlicer usually prints the wall first in a layer, but not always:
teeth_collars (2026-12-06) had 15 of 138 layers whose first plastic after the
park went onto the part. toolchanger.wall_first moves the wall's G-code to the
start of such layers; a file it cannot put right is refused, at slicing and at
printing.
"""
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import agent  # noqa: E402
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
TAIL = """M107
G91
G1 Z5 F600
G90
G10 P2 S0 R0
T-1
"""
WALL = ((105.0, 131.0), (118.0, 122.0))    # outer end, inner end
MARK = toolchanger.prime_wall_mark(WALL, 2.15) + "\n"
# one object's G-code in a layer, the way PrusaSlicer writes it after a retract: travel, prime, feed, extrusion
ON_WALL = ["G1 X117 Y122.5 F10500", "G1 E.5 F1200", "G1 F1800", "G1 X106 Y130.5 E1"]
ON_PART = ["G1 X130 Y80 F10500", "G1 E.5 F1200", "G1 F1800", "G1 X170 Y80 E2"]
END_WALL = ["G1 E.5 F1200", "G92 E0"]      # the retract after each: half a millimetre back, and the count set to 0
END_PART = ["G1 E1.5 F1200", "G92 E0"]


def layer(z, body, retract=None):
    """A layer as PrusaSlicer writes it: the retract of the layer below comes after ;LAYER_CHANGE, then the Z move;
    the first travel after the Z move carries no feed rate of its own."""
    first = body[0].replace(" F10500", "") if retract else body[0]
    return [";LAYER_CHANGE", f";Z:{z}"] + (retract or []) + [f"G1 Z{z} F10500", first] + body[1:]


def gcode(*layers, closing=END_PART):
    return HEAD + "\n".join(ln for la in layers for ln in la) + "\n" + "\n".join(closing) + "\n" + TAIL + MARK


FIRST = layer(".35", ON_WALL + END_WALL + ON_PART, ["G1 E-.5 F1200", "G92 E0"])
GOOD = gcode(FIRST, layer(".55", ON_WALL + END_WALL + ON_PART, END_PART),
             layer(".75", ON_WALL + END_WALL + ON_PART, END_PART))
# layer 2 the other way round, as on teeth_collars' layers 99 to 107: the part first, the wall last
WALL_LAST = gcode(FIRST, layer(".55", ON_PART + END_PART + ON_WALL, END_PART),
                  layer(".75", ON_WALL + END_WALL + ON_PART, END_WALL))
# layer 2 as teeth_collars' layer 98: it starts a short hop from where layer 1 ended, so the slicer does not
# retract and carries straight on at the part; the wall comes last
CARRIES_ON = gcode(FIRST, [";LAYER_CHANGE", ";Z:.55", "G1 Z.55 F10500", "G1 X170.5 Y80.5", "G1 F1800",
                           "G1 X130 Y80.5 E3", "G1 E2.5 F1200", "G92 E0"] + ON_WALL,
                   layer(".75", ON_WALL + END_WALL + ON_PART, END_WALL))
# layer 2 with the wall last, and layer 3 carrying straight on along the wall without a retract (teeth_collars'
# layers 107 to 108): moving layer 2's wall leaves layer 3 to be picked up after a retract the slicer never wrote
RUNS_ON = gcode(FIRST, layer(".55", ON_PART + END_PART + ON_WALL, END_PART),
                [";LAYER_CHANGE", ";Z:.75", "G1 Z.75 F10500", "G1 F1800", "G1 X117 Y122.5 E1.5", "G1 E1 F1200",
                 "G92 E0"] + ON_PART)


def hop(block, z, up):
    """The block with PrusaSlicer's Z-hop (retract_lift): lift, the travel, down again, and then as before."""
    return [f"G1 Z{up} F10500", block[0].replace(" F10500", ""), f"G1 Z{z}"] + block[1:]


# the same three files sliced with Z-hop: every travel after a retract is lifted 0.4 mm
HOP_FIRST = layer(".35", hop(ON_WALL, ".35", ".75") + END_WALL + hop(ON_PART, ".35", ".75"),
                  ["G1 E-.5 F1200", "G92 E0"])
HOP_THIRD = layer(".75", hop(ON_WALL, ".75", "1.15") + END_WALL + hop(ON_PART, ".75", "1.15"), END_WALL)
HOP_WALL_LAST = gcode(HOP_FIRST, layer(".55", hop(ON_PART, ".55", ".95") + END_PART + hop(ON_WALL, ".55", ".95"),
                                       END_PART), HOP_THIRD)
HOP_CARRIES_ON = gcode(HOP_FIRST, [";LAYER_CHANGE", ";Z:.55", "G1 Z.55 F10500", "G1 X170.5 Y80.5", "G1 F1800",
                                   "G1 X130 Y80.5 E3", "G1 E2.5 F1200", "G92 E0"] + hop(ON_WALL, ".55", ".95"),
                       HOP_THIRD)


def codes(text):
    return [c for c in (ln.split(";", 1)[0].strip() for ln in text.splitlines()) if c]


def moves(text):
    """The commands with the feed rate taken off the travels: what is printed, in what order."""
    return [c.replace(" F10500", "") if "E" not in c and "Z" not in c else c for c in codes(text)]


def first_plastic(text):
    """Where the first plastic of each layer after the first lands, by toolchanger's own reading."""
    return toolchanger.prime_wall_first(text)


def test_a_file_the_slicer_wrote_wall_first_is_left_as_it_is():
    assert first_plastic(GOOD) == ([], 2)
    assert toolchanger.wall_first(GOOD) is GOOD
    plain = GOOD.replace(MARK, "")
    assert toolchanger.wall_first(plain) is plain and first_plastic(plain) is None    # no wall: nothing to do


def test_a_layer_with_the_wall_last_comes_out_wall_first():
    assert first_plastic(WALL_LAST) == ([2], 2)
    out = toolchanger.wall_first(WALL_LAST)
    assert first_plastic(out) == ([], 2)
    # the same commands as the file the slicer would have written wall-first, and nothing else
    assert moves(out) == moves(GOOD)
    assert toolchanger._filament(out)[:3] == toolchanger._filament(WALL_LAST)[:3]
    c = codes(out)
    i = c.index("G1 Z.55 F10500")
    assert c[i + 1:i + 15] == (ON_WALL + END_WALL              # the wall, with the retract that followed it
                               + ON_PART + END_PART            # the part: its travel now says its feed rate
                               + ["G1 Z.75 F10500", "G1 X117 Y122.5"])    # layer 3 starts retracted, as before
    assert not any("edwin:" in ln for ln in out.splitlines())  # only moved: no line of Edwin's own
    assert toolchanger.wall_first(out) == out                  # and a second pass changes nothing


def test_a_layer_that_carries_on_at_the_part_without_a_retract_comes_out_wall_first():
    assert first_plastic(CARRIES_ON) == ([2], 2)
    out = toolchanger.wall_first(CARRIES_ON)
    assert first_plastic(out) == ([], 2)
    c = codes(out)
    i = c.index("G1 Z.55 F10500")
    # the layer now starts retracted, the count of filament at 0 ...
    assert c[i - 2:i] == ["G1 E1.50000 F1200", "G92 E0"]
    # ... the wall goes first, then the part is picked up where layer 1 left it: travel there, prime, the
    # slicer's count of filament put back, the feed rate put back, and the slicer's own lines as they were
    assert c[i + 1:i + 16] == (ON_WALL + END_WALL
                               + ["G1 X170 Y80 F10500", "G1 E0.50000 F1200", "G92 E2.00000", "G1 F10500",
                                  "G1 X170.5 Y80.5", "G1 F1800", "G1 X130 Y80.5 E3", "G1 E2.5 F1200", "G92 E0"])
    assert c[i + 16:i + 18] == ["G1 Z.75 F10500", "G1 X117 Y122.5"]
    before, after = toolchanger._filament(CARRIES_ON), toolchanger._filament(out)
    assert abs(before[0] - after[0]) < 1e-6 and before[1] == after[1] and after[2] == []


def test_a_layer_left_retracted_by_the_move_is_picked_up_where_the_slicer_ran_on():
    assert first_plastic(RUNS_ON) == ([2], 2)
    out = toolchanger.wall_first(RUNS_ON)
    assert first_plastic(out) == ([], 2)
    c = codes(out)
    i = c.index("G1 Z.55 F10500")
    # the wall's block gets a retract of its own: the slicer wrote none, it ran on into layer 3
    assert c[i + 1:i + 7] == ON_WALL + ["G1 E0.50000 F1200", "G92 E0"]
    j = c.index("G1 Z.75 F10500")
    assert c[j - 2:j] == END_PART    # layer 2 ends on the part, retracted
    assert c[j + 1:j + 7] == ["G1 X106 Y130.5 F10500", "G1 E0.50000 F1200", "G92 E1.00000", "G1 F10500",
                              "G1 F1800", "G1 X117 Y122.5 E1.5"]
    before, after = toolchanger._filament(RUNS_ON), toolchanger._filament(out)
    assert abs(before[0] - after[0]) < 1e-6 and before[1] == after[1] and after[2] == []


def test_with_z_hop_a_block_is_moved_with_its_lift():
    assert first_plastic(HOP_WALL_LAST) == ([2], 2)
    out = toolchanger.wall_first(HOP_WALL_LAST)
    assert first_plastic(out) == ([], 2)
    c = codes(out)
    i = c.index("G1 Z.55 F10500")
    wall = hop(ON_WALL, ".55", ".95")
    part_ = hop(ON_PART, ".55", ".95")    # it led the layer, its lift at the Z move's feed rate: now it says so
    assert c[i + 1:i + 19] == wall + END_WALL + part_ + END_PART + ["G1 Z.75 F10500", "G1 Z1.15"]
    assert toolchanger._filament_by_height(out) == toolchanger._filament_by_height(HOP_WALL_LAST) \
        == {0.35: 2.0, 0.55: 2.0, 0.75: 2.0}


def test_with_z_hop_the_travel_back_to_the_part_is_lifted_too():
    assert first_plastic(HOP_CARRIES_ON) == ([2], 2)
    out = toolchanger.wall_first(HOP_CARRIES_ON)
    assert first_plastic(out) == ([], 2)
    c = codes(out)
    i = c.index("G1 Z.55 F10500")
    assert c[i - 2:i] == ["G1 E1.50000 F1200", "G92 E0"]
    assert c[i + 1:i + 18] == (hop(ON_WALL, ".55", ".95") + END_WALL
                               + ["G1 Z0.95 F10500", "G1 X170 Y80 F10500", "G1 Z0.55 F10500",    # lifted, as the slicer
                                  "G1 E0.50000 F1200", "G92 E2.00000", "G1 F10500",
                                  "G1 X170.5 Y80.5", "G1 F1800", "G1 X130 Y80.5 E3"])
    assert toolchanger._filament_by_height(out) == toolchanger._filament_by_height(HOP_CARRIES_ON)


def test_the_height_check_allows_one_step_of_rounding_and_no_more():
    # recorder_v3p (2026-12-12): 378 of 871 layers re-ordered, and one height's total, which ended on a half
    # micron, rounded the other way when its moves were added up in the new order. Nothing had moved.
    same = toolchanger._same_filament_by_height
    before = {0.35: 30.118, 65.35: 24.365, 65.55: 24.402}
    assert same(before, dict(before))
    assert same(before, {**before, 65.35: 24.364})                      # the rounding step: the same file
    assert not same(before, {**before, 65.35: 24.363})                  # two steps: not rounding
    assert not same(before, {**before, 65.35: 23.165, 65.55: 25.602})   # a move's filament at another height
    assert not same(before, {0.35: 30.118, 65.35: 24.365})              # a height gone
    assert not same(before, {**before, 65.75: 0.001})                   # a height that was not there


def test_adding_a_layer_up_in_another_order_can_round_the_other_way():
    # why the check cannot be ``==``: the same five-decimal moves, a total that ends on a half micron
    steps = [0.03377, 0.01205, 1.08419, 0.25, 0.02112, 0.41337, 0.5]
    steps.append(round(2.3645 - sum(steps), 5))
    orders = {round(sum(steps[i:] + steps[:i]), 3) for i in range(len(steps))}
    orders |= {round(sum(reversed(steps)), 3), round(sum(sorted(steps)), 3)}
    assert orders <= {2.364, 2.365}                # never further apart than one step
    assert all(toolchanger._same_filament_by_height({1.0: a}, {1.0: b}) for a in orders for b in orders)


def test_with_z_hop_the_head_goes_from_the_park_to_the_wall_not_back_over_the_part():
    # the slicer lifts before its travel to the wall: the park looks past the lift, and does not send the head
    # back to where it was (over the part) first
    good = gcode(HOP_FIRST, layer(".55", hop(ON_WALL, ".55", ".95") + END_WALL + hop(ON_PART, ".55", ".95"), END_PART),
                 HOP_THIRD)
    out = toolchanger.frame_parks(good)
    assert toolchanger.frame_park_count(out) == 3 and "back to where it was" not in out
    c = codes(out)
    i = c.index("G1 Z.55 F10500")
    assert c[i + 1].startswith("G53 G1 X-10 Y150")           # the park is at the layer's height, before the lift
    j = c.index("set global.frameLeft = global.frameAt", i)
    assert c[j + 1:j + 6] == ["G1 F10500", "G1 Z.95", "G1 X117 Y122.5", "G1 Z.55", "G1 E.5 F1200"]
    assert toolchanger.check(out, 2)[0] == []
    # one park a layer: the hops inside a layer get none (owner, 2026-12-06: the rule is for the layer changes)
    assert out.count("set global.frameAt = global.frameAt + 1") == 3


@pytest.mark.parametrize("src", [WALL_LAST, CARRIES_ON, RUNS_ON, HOP_WALL_LAST, HOP_CARRIES_ON])
def test_after_every_park_the_first_plastic_is_on_the_wall(src):
    # as the slicer left it, with the parks added: the prime after the park lands on the part, and that is refused
    as_sliced = toolchanger.frame_parks(src)
    problems, summary = toolchanger.check(as_sliced, 2)
    assert summary["prime_wall_not_first"] == [2]
    assert any("do not put their first plastic on the priming wall" in p for p in problems)
    # put right: every park is a retracted trip, the park primes nothing, and the next plastic is on the wall
    out = toolchanger.frame_parks(toolchanger.wall_first(src))
    problems, summary = toolchanger.check(out, 2)
    assert problems == [] and summary["frame_parks"] == 3 and summary["prime_wall_not_first"] == []
    assert "timelapse: retract before the trip" not in out and "timelapse: prime" not in out
    on_wall = toolchanger._on_wall(toolchanger.prime_wall_of(out))
    lines = codes(out)
    for i, c in enumerate(lines):
        if c.startswith("G53 G1 X-10 Y150") and "Z.35" not in lines[i - 1]:
            rest = lines[i + 1:]
            to = toolchanger._words(next(r for r in rest if r.startswith("G1 X"))[2:])
            assert on_wall(to["X"], to["Y"])                                    # from the park straight to the wall
            k = next(n for n, r in enumerate(rest) if r.startswith("G1 E"))     # the first prime after the park
            w = toolchanger._words(next(r for r in reversed(rest[:k]) if "X" in r)[2:])
            assert on_wall(w["X"], w["Y"])                                      # is made standing on the wall


def test_a_layer_that_cannot_be_put_right_is_refused():
    # plastic laid down off the layer's height: a block is not on its own in Z, it cannot be moved
    high = WALL_LAST.replace("G1 X130 Y80\nG1 E.5 F1200", "G1 X130 Y80\nG1 Z.65\nG1 E.5 F1200")
    assert high != WALL_LAST
    with pytest.raises(ValueError, match="more than one height"):
        toolchanger.wall_first(high)
    # relative moves inside the layer
    with pytest.raises(ValueError, match="relative moves"):
        toolchanger.wall_first(WALL_LAST.replace("G1 X130 Y80\nG1 E.5 F1200", "G91\nG90\nG1 X130 Y80\nG1 E.5 F1200"))
    # relative extrusion: the blocks depend on each other
    with pytest.raises(ValueError, match="relative E"):
        toolchanger.wall_first(WALL_LAST.replace("M82\n", "M82\nM83\n", 1))
    # a retract that does not set the count of filament back to 0
    with pytest.raises(ValueError, match="without G92 E0"):
        toolchanger.wall_first(WALL_LAST.replace("G1 X170 Y80 E2\nG1 E1.5 F1200\nG92 E0\nG1 X117",
                                                 "G1 X170 Y80 E2\nG1 E1.5 F1200\nG1 X117"))
    # the wall and the part printed in one go, with no retract between them
    with pytest.raises(ValueError, match="without a retract between"):
        toolchanger.wall_first(WALL_LAST.replace("G1 X170 Y80 E2\nG1 E1.5 F1200\nG92 E0\nG1 X117 Y122.5 F10500\n"
                                                 "G1 E.5 F1200\nG1 F1800\nG1 X106 Y130.5 E1\n;LAYER_CHANGE",
                                                 "G1 X170 Y80 E2\nG1 X117 Y122.5 F10500\nG1 F1800\n"
                                                 "G1 X106 Y130.5 E2.5\n;LAYER_CHANGE"))
    # a file that already has its parks is not touched: the check is what refuses it
    parked = toolchanger.frame_parks(WALL_LAST)
    assert toolchanger.wall_first(parked) is parked


def _slicer(monkeypatch, tmp_path, sliced):
    """agent.slice_model with OpenSCAD and PrusaSlicer stood in for: the slicer writes ``sliced``."""
    job = tmp_path / "tube"
    job.mkdir()
    stl = job / "tube.stl"
    stl.write_text("solid tube\nendsolid tube\n")

    def fake_openscad(scad, out, extra=(), defines=()):
        open(out, "w").write("solid walled\nendsolid walled\n")
        return []

    def fake_slice(model, out, loads=(), overrides=None, flags=()):
        open(out, "w", newline="\n").write(sliced.replace(MARK, ""))
        return out

    info = {"size_x": 40.0, "size_y": 40.0, "size_z": 2.15, "min_x": -20.0, "max_x": 20.0,
            "min_y": -20.0, "max_y": 20.0, "min_z": 0.0}
    monkeypatch.setattr(part, "openscad", fake_openscad)
    monkeypatch.setattr(part, "info", lambda p: info)
    monkeypatch.setattr(agent.prusa, "slice_model", fake_slice)
    monkeypatch.setattr(agent, "default_profiles", lambda tool, job, name: ["p.ini"])
    # the wall these samples print on, whatever the part's box would give
    monkeypatch.setattr(toolchanger, "prime_wall", lambda lo, hi, toward=None: WALL)
    return str(stl), str(job)


def test_slicing_moves_the_wall_to_the_start_of_the_layers_that_need_it(monkeypatch, tmp_path):
    stl, job = _slicer(monkeypatch, tmp_path, CARRIES_ON)
    out = agent.slice_model(stl, [], 2, job=job)
    text = open(out, encoding="utf-8").read()
    assert first_plastic(text) == ([], 2) and toolchanger.frame_park_count(text) == 3
    assert toolchanger.check(text, 2)[0] == []
    assert agent.prepared_gcode(out, 2, job=job)[0] == out    # and it is fit to print as it is


def test_slicing_refuses_a_file_it_cannot_put_right_and_so_does_printing(monkeypatch, tmp_path):
    relative = WALL_LAST.replace("M82\n", "M82\nM83\n", 1)    # relative extrusion: the blocks cannot be moved
    stl, job = _slicer(monkeypatch, tmp_path, relative)
    with pytest.raises(SystemExit, match="cannot be put first in every layer"):
        agent.slice_model(stl, [], 2, job=job)
    # what the slicer wrote is still in the job folder; a print of it is refused for the same reason
    left = os.path.join(job, "tube.T2.gcode")
    assert toolchanger.prime_wall_of(open(left, encoding="utf-8").read())
    with pytest.raises(SystemExit, match="cannot be put first in every layer"):
        agent.prepared_gcode(left, 2, job=job)


def test_printing_refuses_a_parked_file_whose_layers_start_off_the_wall(tmp_path):
    # a file sliced before the rule was kept (teeth_collars as printed): the parks are in it, the wall comes last
    job = tmp_path / "old"
    job.mkdir()
    p = job / "old.T2.gcode"
    p.write_text(toolchanger.frame_parks(WALL_LAST), newline="\n")
    with pytest.raises(SystemExit, match="do not put their first plastic on the priming wall"):
        agent.prepared_gcode(str(p), 2, job=str(job))


def test_printing_puts_the_wall_first_in_a_walled_file_that_has_no_parks_yet(tmp_path):
    job = tmp_path / "raw"
    job.mkdir()
    p = job / "raw.T2.gcode"
    p.write_text(WALL_LAST, newline="\n")
    out, summary = agent.prepared_gcode(str(p), 2, job=str(job))
    assert summary["frame_parks"] == 3 and summary["prime_wall_not_first"] == []
    assert first_plastic(open(out, encoding="utf-8").read()) == ([], 2)
